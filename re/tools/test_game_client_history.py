"""Counterexamples for client lookup, waiting and setup-button checks."""

from unittest import TestCase
from unittest.mock import Mock

from game_client_history import (
    FILE,
    GENERIC,
    RELEASE,
    U64,
    check_mangling,
    check_sites,
    clock_check,
    shift,
    state_check,
)
from method_boundaries import Entry, client_requests, overlapping_lines
from setup_button_slots import request_site


class ClientLocations(TestCase):
    def test_distinct_clock_sites(self):
        check_sites(RELEASE)
        for point in [(130, 41), (130, 86), (139, 41), (139, 86)]:
            with self.assertRaises(ValueError):
                check_sites(RELEASE - {point})
        early = set(shift(RELEASE, True)) | {(121, 53)}
        check_sites(early, win=True, early=True)
        self.assertIn((101, 48), early)
        self.assertIn((115, 57), early)
        for stale in (
            early - {(121, 53)} | {(124, 53)},
            early - {(101, 48)} | {(100, 48)},
        ):
            with self.assertRaises(ValueError):
                check_sites(stale, win=True, early=True)

    def test_mixed_generics(self):
        client = "gw2_rebuild::graphwar_game_client::GraphwarGameClient"
        legacy = f"{client}::new"
        v0 = f"<{client}>::new"
        check_mangling("linux96", [legacy])
        check_mangling("linux96v0", [v0])
        for bad in ([], [legacy], [legacy, v0], [v0, v0]):
            with self.assertRaises(ValueError):
                check_mangling("linux96v0", bad)

    def test_nested_missing_keeps_outer_clock(self):
        trace = dict(
            actions=[(s, None) for s in ("get", "poll", "client_tick", "get", "panic")],
            tick=0,
            queues=(0, 0),
            events=[],
            base=(),
            after=((2, 3, 0), (1, 20, 1)),
            panic=("unwrap", FILE.decode(), 139, 86),
        )
        clock_check(trace, "nested", "missing")
        for line, col in [(130, 86), (152, 49), (337, 49)]:
            with self.assertRaises(ValueError):
                clock_check(
                    dict(trace, panic=("unwrap", FILE.decode(), line, col)),
                    "nested",
                    "missing",
                )
        with self.assertRaises(ValueError):
            clock_check(dict(trace, after=((1, 3, 0), (1, 20, 1))), "nested", "missing")
        old = dict(trace, panic=("unwrap", FILE.decode(), 337, 49))
        clock_check(old, "nested", "missing", old=True)

    def test_windows_shared_read(self):
        sites = (*GENERIC, (124, 53))
        log = [("lookup", 3, 2, 1), ("state", 2, 3, 2, False)]

        def run(events, returned):
            state_check(
                (1, 2, 1, False), sites, False, None, (2, 2, 1), events, returned
            )

        run(log, 1)
        for bad in [
            log[:1],
            [log[0], ("state", 3, 3, 2, False)],
            [log[0], ("state", 2, 3, 2, True)],
        ]:
            with self.assertRaises(ValueError):
                run(bad, 1)
        with self.assertRaises(ValueError):
            run(log, 0)
        bad = (0, 0, U64, False)
        args = ((0, 3, U64), [("lookup", 1, 2, U64)], 0)
        state_check(bad, sites, False, sites[2], *args)
        with self.assertRaises(ValueError):
            state_check(bad, sites, False, sites[0], *args)

    def test_ties_do_not_impose_link_order(self):
        lookup = Mock()
        own = {
            0x517490: ("request_lock_change", 227, 40, 26),
            0x516970: ("request_add_bot", 234, 57, 30),
            0x5172D0: ("send_chat_message", 241, 57, 30),
        }
        locs = {}
        entries = []
        for pc, (name, line, col, push) in own.items():
            locs[pc] = [
                (FILE.decode(), r, c)
                for r, c in (*GENERIC, (line, col), (line + 1, push))
            ]
            entries.append(
                Entry(
                    "graphwar_game_client",
                    "GraphwarGameClient::" + name,
                    pc,
                    frozenset({152, line, line + 1}),
                    line - 2,
                    "S",
                )
            )
        lookup.locs_of_func.side_effect = locs.__getitem__
        client_requests(entries[::-1], lookup)
        self.assertEqual(overlapping_lines(0x516970, 0x517490), {152})
        self.assertEqual(overlapping_lines(0x5172D0, 0x517490), {152})
        self.assertFalse(overlapping_lines(0x517490, 0x5172D0))
        locs[0x517490][1] = (FILE.decode(), 152, 50)
        with self.assertRaises(AssertionError):
            client_requests(entries, lookup)

    def test_button_type_and_payload(self):
        prefix = "self.event_queue.borrow_mut().add_event("
        event = "GraphwarEvent::RemovePlayerRequest(ge::RemovePlayerRequestEvent { player_id })"
        for parts in ([prefix, event + ",", ");", "}"], [prefix + event + ");", "}"]):
            request_site(parts, 0, "remove_player")
            for old, new in [
                ("player_id", "other"),
                ("RemovePlayerRequestEvent", "AddSoldierRequestEvent"),
                ("borrow_mut", "borrow"),
            ]:
                with self.assertRaises(AssertionError):
                    request_site(
                        [p.replace(old, new) for p in parts], 0, "remove_player"
                    )
