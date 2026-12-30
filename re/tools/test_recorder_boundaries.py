"""Small controls for the legacy recorder and execution-window selectors."""

import gzip
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from history_recording_pair import REGISTRY, arm_owner
from recorder_previous import check_clock, check_trace
from replay_removal_chain import (
    frame,
    phases,
    recorded,
    remote_queue_edges,
    same_record,
    selected,
)
from room_recorder_pair import RecorderSymbols, legacy_connection_getter


class ClockTests(unittest.TestCase):
    def test_only_the_called_getter(self):
        owner = "gw2_rebuild::graphwar_module_container::GraphwarModuleContainer"
        legacy = owner + "::get_module_wk"
        typed = f"<{owner}>::get_module_wk::<gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler>"
        symbols = [(1, legacy), (2, typed), (3, typed.replace("TickHandler", "Client"))]
        for address in (1, 2):
            check_clock(symbols, address)
        for wrong in (3, 4):
            with self.assertRaises(AssertionError):
                check_clock(symbols, wrong)

    def test_save_precedes_release_and_follows_state_write(self):
        start = ["clock", "guard", "tick"]
        event = ["payload", ("length", 2), "prior", ("write", 6)]
        end = ["strong", "release"]
        trace = start + event + ["save"] + end
        check_trace("case", trace, 1, 6, False)
        for bad in (
            start + end + event + ["save"],
            start + event + end + ["save"],
            start + event[:-1] + ["save", event[-1]] + end,
            *(trace[:i] + trace[i + 1:] for i in range(len(trace))),
        ):
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                check_trace("case", bad, 1, 6, False)

    def test_ordinary_transition_distinguishes_previous_build(self):
        start = ["clock", "guard", "tick", "payload", ("length", 2)]
        end = [("write", 3), "strong", "release"]
        for old, middle in ((False, []), (True, ["prior"])):
            check_trace("case", start + middle + end, 6, 3, old)
            with self.assertRaises(AssertionError):
                check_trace("case", start + middle + end, 6, 3, not old)


class Boundaries(unittest.TestCase):
    def test_only_remote_queue_call_sites_are_accepted(self):
        name = "alloc::collections::vec_deque::VecDeque<T,A>::push_back_mut"
        guest = SimpleNamespace(
            remote=10,
            qadd=20,
            symbols=[(30, name), (40, name), (50, "unrelated::push_back_mut")],
        )
        sites = [(11, 12, 20), (13, 14, 30), (15, 16, 30), (17, 18, 50)]
        with patch("replay_removal_chain.calls", return_value=sites) as lookup:
            self.assertEqual(remote_queue_edges(guest), {12: 20, 14: 30, 16: 30})
            lookup.assert_called_once_with(guest, guest.remote)
        for bad in (
            [],
            [(15, 16, None)],
            sites + [(18, 19, 40)],
            sites + [(11, 12, 30)],
        ):
            with (
                self.subTest(bad=bad),
                patch("replay_removal_chain.calls", return_value=bad),
                self.assertRaises(AssertionError),
            ):
                remote_queue_edges(guest)

    def test_no_activation_exit_tail_and_cut_are_distinct(self):
        def state(t, name):
            return t, "GameStateInfo", {"game_state": name}

        window = [state(1, "CalculatingResults"), state(2, "ExecutingResults")]
        removed = (2, "EntityRemoved", {})
        end = state(2, "EndingGame")
        events = [*window, removed, end, *window, end, removed, *window, removed]
        rows = list(phases(events))
        self.assertEqual(
            [
                (t, active, body["EntityRemoved"], tail, s)
                for t, active, body, tail, s in rows
            ],
            [
                (2, False, 1, False, "EndingGame"),
                (2, False, 0, True, "EndingGame"),
                (2, False, 1, False, None),
            ],
        )

    def test_exit_at_same_tick_as_last_event(self):
        start = (
            b'{"tick":12,"event":{"GameStateInfo":{"game_state":"ExecutingResults"}}}\n'
        )
        end = b'{"tick":13,"event":{"GameStateInfo":{"game_state":"WaitingForFunctions"}}}\n'
        gone = b'{"tick":13,"event":{"EntityRemoved":{"entity_id":7}}}\n'
        self.assertEqual(selected(gzip.compress(start + gone + end), 12, 13), [gone])
        self.assertEqual(selected(gzip.compress(start + end + gone), 12, 13), [])

    def test_execution_exit_is_required_and_clocked(self):
        start = (
            b'{"tick":12,"event":{"GameStateInfo":{"game_state":"ExecutingResults"}}}\n'
        )
        gone = b'{"tick":13,"event":{"EntityRemoved":{"entity_id":7}}}\n'
        end = b'{"tick":13,"event":{"GameStateInfo":{"game_state":"EndingGame"}}}\n'
        late = end.replace(b"13", b"14")
        base = start + gone
        self.assertEqual(
            selected(gzip.compress(base + late), 12, 13, synthetic=True), [gone]
        )
        for synthetic, exit_row in ((False, end), (True, late)):
            for data in (
                base,
                base + exit_row.replace(b'"game_state":"EndingGame"', b""),
                base + exit_row.replace(b"EndingGame", b"ExecutingResults"),
                base + (end if synthetic else late),
                base + gone.replace(b"13", b"12") + exit_row,
            ):
                with (
                    self.subTest(data=data, synthetic=synthetic),
                    self.assertRaises(AssertionError),
                ):
                    selected(gzip.compress(data), 12, 13, synthetic=synthetic)
        for data in (base + late + gone, base + late.replace(b"EndingGame", b"Setup")):
            with self.assertRaises(AssertionError):
                selected(gzip.compress(data), 12, 13, synthetic=True)

    def test_record_field_types(self):
        alive = {"LifeInfo": {"entity_id": 7, "alive": True}}
        reordered = {"LifeInfo": {"alive": True, "entity_id": 7}}
        self.assertTrue(same_record([alive], [reordered]))
        for key, value, bad in (
            ("entity_id", 7, 7.0),
            ("tick", 12, 12.0),
            ("alive", True, 1),
            ("alive", False, 0),
            ("pos_x", -0.0, 0.0),
        ):
            with self.subTest(key=key, value=value):
                self.assertEqual(value, bad)
                self.assertFalse(same_record([{key: value}], [{key: bad}]))

    def test_controlled_recorder_has_no_turn_counter(self):
        start = (
            b'{"tick":12,"event":{"GameStateInfo":{"game_state":"ExecutingResults"}}}\n'
        )
        count = b'{"tick":13,"event":{"TurnCountInfo":{"turn_count":1}}}\n'
        end = b'{"tick":14,"event":{"GameStateInfo":{"game_state":"EndingGame"}}}\n'
        blob = gzip.compress(start + count + end)
        self.assertEqual(selected(blob, 12, 14), [])
        with self.assertRaisesRegex(AssertionError, "unexpected execution row"):
            selected(blob, 12, 13, synthetic=True)

    def test_saved_setup_cannot_drift_outside_projection(self):
        setup = b'{"tick":11,"event":{"GameStateInfo":{"game_state":"Setup"}}}\n'
        life = b'{"tick":11,"event":{"LifeInfo":{"entity_id":7,"alive":true}}}\n'
        execution = (
            b'{"tick":12,"event":{"GameStateInfo":{"game_state":"ExecutingResults"}}}\n'
            b'{"tick":14,"event":{"GameStateInfo":{"game_state":"EndingGame"}}}\n'
        )
        roster = frame("LifeInfo", entity_id=7, alive=True)
        blob = gzip.compress(setup + life + execution)
        self.assertEqual(recorded(blob, 12, 13, roster), [])
        for prefix in (
            setup,
            setup + life * 2,
            life + setup,
            setup + life.replace(b"true", b"1"),
            setup + life.replace(b"11", b"12"),
        ):
            with self.subTest(prefix=prefix), self.assertRaises(AssertionError):
                recorded(gzip.compress(prefix + execution), 12, 13, roster)

    def test_erased_tcp_getter(self):
        name = arm_owner("GraphwarGameClient") + "::"
        names = [(3, name + "get_module"), (4, REGISTRY + "::get_module")]
        m = SimpleNamespace(
            symbols=names, one={name + "connect": 1, name + "disconnect": 2}.__getitem__
        )

        def lookup(a, b):
            routes = {1: a, 2: b}
            with patch(
                "room_recorder_pair.calls",
                lambda _, pc: [(0, 0, t) for t in routes[pc]],
            ):
                return legacy_connection_getter(m, 100, 200)

        self.assertEqual(lookup([3], [3]), (3, 200))
        self.assertEqual(lookup([4], [4]), (4, 124))
        for a, b in (([3], [4]), ([4], []), ([4, 4], [4]), ([3, 4], [3])):
            with self.subTest(a=a, b=b), self.assertRaises(AssertionError):
                lookup(a, b)
        names.append((4, name + "get_module"))
        with self.assertRaises(AssertionError):
            lookup([4], [4])

    def test_recorder_between_constructor_and_connect(self):
        c = arm_owner("GraphwarGameClient") + "::"
        b = arm_owner("GraphwarBackend") + "::start_client_to_"
        symbols = {
            c + "new": 3,
            c + "connect": 6,
            b + "local_server": 1,
            b + "remote_server": 2,
        }
        m = SimpleNamespace(
            legacy=True,
            symbols=[(v, k) for k, v in symbols.items()],
            one=symbols.__getitem__,
            pick={
                "::GraphwarGameRecorder>::new": 4,
                "::GraphwarBackend>::start_client_to_local_server": 1,
                "::GraphwarBackend>::start_client_to_remote_server": 2,
            }.__getitem__,
            sites={REGISTRY + "::add_module": [5, 7]}.__getitem__,
        )

        def lookup(other):
            routes = {1: [3, 4, 5, 6], 2: other}

            def calls(_, pc):
                return [(0, 0, t) for t in routes[pc]]

            with (
                patch("room_recorder_pair.calls", calls),
                patch("legacy_room.calls", calls),
            ):
                return RecorderSymbols.recorder_add_module(m)

        self.assertEqual(lookup([3, 4, 5, 6]), 5)
        for other in (
            [3, 4, 7, 6],
            [3, 4, 9, 6],
            [3, 4, 5, 5, 6],
            [3, 5, 4, 6],
            [3, 4, 4, 5, 6],
            [3, 4, 5],
            [3, 4, 5, 6, 7],
            [3, 4, None, 5, 6],
        ):
            with self.subTest(other=other), self.assertRaises(AssertionError):
                lookup(other)
        m.symbols.append((9, c + "start_game_recorder"))
        self.assertIsNone(lookup([]))

    def test_live_got_matches_relocation(self):
        from room_recorder_pair import calls

        # RIP-relative, unresolved (rax), then a direct call.
        code = bytes.fromhex("ff150a000000 ffd0 e803000000")
        m = SimpleNamespace(
            symbols=[(0x100 + len(code), "next")],
            relative_slots={0x110: 0x200},
            rd=lambda start, size: code[start - 0x100 : start - 0x100 + size],
            rq={0x110: 0x200}.__getitem__,
        )
        self.assertEqual(
            list(calls(m, 0x100)),
            [(0x100, 0x106, 0x200), (0x106, 0x108, None), (0x108, 0x10D, 0x110)],
        )
        m.relative_slots[0x110] = 0x300
        with self.assertRaisesRegex(AssertionError, "changed relocation"):
            list(calls(m, 0x100))
