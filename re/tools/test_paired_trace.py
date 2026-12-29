"""Synthetic captures. Compare paired turn diagnostics without launching a game."""

from contextlib import nullcontext, redirect_stdout
from io import StringIO
import json
import unittest
from unittest.mock import patch

import paired_turn_scene as p


def capture(order, *, tick=10, radius=1, seed="draw"):
    wire = []

    def emit(outgoing, name, **payload):
        sender, receiver = ("server#1", "main") if outgoing else ("main", "server#1")
        for role, direction in ((sender, "tx"), (receiver, "rx")):
            wire.append(
                dict(
                    role=role,
                    dir=direction,
                    fd=7 if role == "main" else 8,
                    fd_epoch=0,
                    raw=json.dumps({name: payload}),
                    phase="m1_play",
                    seq=len(wire),
                    last_tick=tick,
                )
            )

    emit(True, "NewConnection", connection_id=tick)
    emit(True, "TickReply", tick=tick)
    emit(True, "FunctionActive", owner_id=99, active_tick=tick)
    emit(True, "Position", data=[dict(radius=radius)])
    for player in order:
        emit(False, "FunctionUpdateRequest", player_id=player, function=str(player))
        emit(True, "FunctionInfo", owner_id=player, function=str(player))
    draw = dict(kind="search_input", index=0, test_input=seed, phase="m1_play")
    return dict(
        driver_cfg={}, pin_hash="h", pin_chacha="c", trace=dict(lifecycle=[draw], wire_frames=wire)
    )


class TestPairedTrace(unittest.TestCase):
    def test_allocations(self):
        a = [[1, "join", "main"], [2, "sub", "server"], [3, "local", "main"]]
        b = [[1, "join", "main"], [2, "local", "main"], [3, "sub", "server"]]
        self.assertIsNone(p.allocation_diff(a, a))
        diff = p.allocation_diff(a, b)
        self.assertEqual((diff["index"], diff["last"], diff["different"]), (1, 2, 2))
        self.assertTrue(diff["same_categories_by_role"])
        tail = p.allocation_diff(a, a[:2])
        self.assertEqual((tail["index"], tail["different"]), (2, 1))
        self.assertFalse(tail["same_categories_by_role"])
        self.assertFalse(p.allocation_diff(a, [a[2], a[1], a[0]])["same_categories_by_role"])

    def test_interleaving(self):
        left, right = capture([1, 2]), capture([2, 1], tick=20)
        diff = p.diagnose(left, right, 1)
        self.assertTrue(diff["same_driver_pins_and_draws"])
        self.assertTrue(diff["commands"]["same_order_per_player"])
        for name, index, tx in [("commands", 0, 8), ("notifications", 3, 10)]:
            part = diff[name]
            self.assertEqual((part["index"], part["field"]), (index, ["payload", "function"]))
            self.assertTrue(part["same_multiset"])
            self.assertEqual(part["original"][0]["tx"]["seq"], tx)
            self.assertEqual(part["original"][0]["rx"]["seq"], tx + 1)
            self.assertEqual(part["rebuilt"][0]["rx"]["last_tick"], 20)

    def test_numeric_type_and_draw(self):
        diff = p.diagnose(capture([]), capture([], radius=1.0, seed="other"), 1)
        self.assertNotIn("commands", diff)
        self.assertFalse(diff["same_driver_pins_and_draws"])
        self.assertEqual(diff["notifications"]["field"], ["payload", "data", 0, "radius"])
        self.assertFalse(diff["notifications"]["same_multiset"])

    def test_missing_and_unmatched(self):
        a, b = capture([1]), capture([1, 2])
        diff = p.diagnose(a, b, 1)
        self.assertEqual(diff["commands"]["original"], [])
        self.assertEqual(diff["commands"]["field"], ["missing_event"])
        b["trace"]["wire_frames"][-1]["raw"] = "{}"
        with self.assertRaisesRegex(ValueError, "unmatched send and receive"):
            p.diagnose(a, b, 1)


def turn(late=False, chat="", *, ticks=None):
    result = capture([])
    trace = result["trace"]
    wire = trace["wire_frames"]
    trace["lifecycle"] = []
    phase = "m1_play"

    def emit(outgoing, tag, **body):
        roles = ("server#1", "main") if outgoing else ("main", "server#1")
        for role, direction in zip(roles, ("tx", "rx")):
            seq = len(wire) + len(trace["lifecycle"])
            wire.append(dict(role=role, dir=direction, raw=json.dumps({tag: body}), phase=phase,
                             fd=7 if role == "main" else 8, fd_epoch=0,
                             seq=seq, tid=2 if role == "main" else 3, t_ms=seq // 2, last_tick=30))

    emit(False, "FunctionsCalculated")
    if ticks:
        emit(True, "TurnCountInfo", turn_count=2)
    emit(True, "TurnInfo", player_id=1, soldier_id=11)
    emit(True, "TurnInfo", player_id=2, soldier_id=22)
    if ticks:
        emit(True, "EndOfTurnInfo", end_of_turn_tick=3600)
        emit(True, "GameStateInfo", game_state="WaitingForFunctions")
    for kind in ("search_enter", "search_input", "search_leave"):
        seq = len(wire) + len(trace["lifecycle"])
        trace["lifecycle"].append(dict(kind=kind, phase=phase, seq=seq, t_ms=seq // 2,
                                       role="search", tid=4, index=1, test_input="test"))
    for who in ([2, 1] if late else [1, 2]):
        value = "x" if who == 2 else ""
        emit(False, "FunctionUpdateRequest", player_id=who, function=value)
        emit(True, "FunctionInfo", owner_id=who * 11, function=value)
        if who == 2:
            emit(False, "FunctionFireRequest", player_id=who)
            emit(True, "FunctionFire", soldier_id=22)
    if chat:
        emit(True, "ChatMessage", entity_id=1, message=chat)
    if ticks:
        # The same clock value may recur after a resync. Keep both last_tick values at 30.
        split = next(e["seq"] for e in wire if "GameStateInfo" in e["raw"])
        for e in wire:
            e["tick_call"] = 42 + int(e["seq"] >= split and e["role"] == ticks)
    return result


class TestBoundary(unittest.TestCase):
    def test_clock_groups_use_tick_calls_on_one_thread(self):
        diff = p.diagnose(turn(ticks="main"), turn(ticks="server#1"), 1)
        self.assertNotIn("commands", diff)
        self.assertNotIn("notifications", diff)
        for target, split, same in (("original", "main", "server"), ("rebuilt", "server", "main")):
            window = diff["after_confirmation"][target]
            runs = p.observed_ticks(window)
            self.assertEqual(len(runs[same]), 1)
            first, second = runs[split]
            self.assertEqual((first["last_tick"], second["last_tick"]), (30, 30))
            self.assertEqual((first["tick_call"], second["tick_call"]), (42, 43))
            self.assertEqual([e["tag"] for e in first["events"]],
                             ["TurnCountInfo", "TurnInfo", "TurnInfo", "EndOfTurnInfo"])
            self.assertNotIn("end_of_turn_tick", first["events"][-1])
            self.assertEqual(first["events"][0]["turn_count"], 2)
            self.assertEqual(second["events"][0]["game_state"], "WaitingForFunctions")
            self.assertTrue(second["events"][1]["empty"])

    def test_explanation_rejects_missing_series_and_duplicate_sequence(self):
        window = p.diagnose(turn(ticks="main"), turn(), 1)["after_confirmation"]
        original = window["original"]
        for frames in ({}, window["rebuilt"], {"tick_runs": {"server": [], "main": [1]}}):
            with self.assertRaisesRegex(ValueError, "incomplete tick observations"):
                p.observed_ticks(frames)
        original["notifications"][-1]["rx"]["seq"] = original["commands"][0]["tx"]["seq"]
        self.assertIsNone(p.tick_runs(original, "main", "tx", "rx"))

    def test_no_inferred_tick_from_incomplete_or_inconsistent_observations(self):
        for edit in (dict(tick_call=None), dict(tick_call=True), dict(tick_call=41),
                     dict(last_tick=0), dict(tid=77)):
            capture = turn(ticks="server#1")
            notice = next(e for e in capture["trace"]["wire_frames"]
                          if "TurnInfo" in e["raw"] and e["role"] == "main")
            notice.update(edit)
            window = p.diagnose(capture, turn(), 1)["after_confirmation"]
            self.assertIsNone(window["original"]["tick_runs"]["main"])
            self.assertEqual(len(window["original"]["tick_runs"]["server"]), 2)
            self.assertEqual(window["rebuilt"]["tick_runs"], dict(main=None, server=None))

    def test_late_ack_send_callback_keeps_earlier_server_reply(self):
        capture = turn(ticks="main")
        wire = capture["trace"]["wire_frames"]
        i = next(i for i, e in enumerate(wire) if "FunctionsCalculated" in e["raw"])
        wire.insert(i + 2, wire.pop(i))
        for j in range(i, i + 3):
            wire[j]["seq"] = j
        window = p.diagnose(capture, turn(ticks="main"), 1)["after_confirmation"]
        self.assertEqual(window["original"]["tick_runs"], window["rebuilt"]["tick_runs"])

    def test_chat_changes_are_compared_without_echoing_text(self):
        diff = p.diagnose(turn(chat="synthetic-a"), turn(chat="synthetic-b"), 1)
        self.assertEqual(diff["notifications"]["field"], ["payload", "message"])
        self.assertFalse(diff["notifications"]["same_multiset"])
        self.assertNotIn("synthetic-", json.dumps(diff))

    def check_pair(self, rebuilt_late, error, *flags):
        def summary(result, case, wire):
            _, streams = p.diagnostic_streams(result, 1)
            room = dict(room=1, commands=p.digest(streams["commands"][0]),
                        sha256=p.digest(streams["notifications"][0]), notifications=8)
            row = dict(case=case, rooms=[room])
            if not wire:
                row["allocations"] = {}
            return row, []

        output = StringIO()
        with patch.object(p, "CASES", (2,)), patch.object(p, "OUT") as out, \
                patch.object(p, "pair", return_value=nullcontext((None, None, [None]))), \
                patch.object(p, "play", side_effect=[turn(True), turn(rebuilt_late)]) as play, \
                patch.object(p, "summarize", side_effect=summary), \
                patch("sys.argv", ["probe", "--check", *flags]), redirect_stdout(output):
            out.read_text.return_value = json.dumps(summary(turn(), 2, False)[0], separators=(",", ":")) + "\n"
            with self.assertRaisesRegex(ValueError, error):
                p.main()
            self.assertEqual(play.call_count, 2)
            out.write_text.assert_not_called()
        detail, = [json.loads(s) for s in output.getvalue().splitlines() if s.startswith("{")]
        return detail

    def test_explanation_does_not_preempt_paired_diagnostics(self):
        diff = self.check_pair(False, "case 2: original", "--explain-order", "--wire-only")
        self.assertTrue(diff["commands"]["same_order_per_player"])
        for key in ("commands", "notifications"):
            self.assertTrue(diff[key]["same_multiset"])
            hashes = diff["digests"][key]
            self.assertEqual(hashes["reference"], hashes["rebuilt"])
            self.assertNotEqual(hashes["reference"], hashes["original"])
        a = diff["after_confirmation"]["original"]
        self.assertEqual([e["kind"] for e in a["workers"]], ["search_enter", "search_input", "search_leave"])
        self.assertEqual([e["tag"] for e in a["notifications"][:2]], ["TurnInfo", "TurnInfo"])
        self.assertEqual([e["index"] for e in a["commands"]], [1, 2, 3])
        self.assertTrue(a["commands"][-1]["empty"])
        self.assertEqual(a["workers"][-1]["tid"], 4)
        self.assertEqual(a["commands"][-1]["tx"]["tid"], 2)
        self.assertEqual(a["commands"][-1]["rx"]["tid"], 3)
        self.assertTrue(diff["after_confirmation"]["rebuilt"]["commands"][0]["empty"])

    def test_shared_drift_still_fails_exact_archive(self):
        diff = self.check_pair(True, "observations differ from the reference")
        self.assertNotIn("commands", diff)
        hashes = diff["digests"]["commands"]
        self.assertEqual(hashes["original"], hashes["rebuilt"])
        self.assertNotEqual(hashes["reference"], hashes["original"])
        self.assertEqual(diff["after_confirmation"]["original"], diff["after_confirmation"]["rebuilt"])


class RecordedTurn(unittest.TestCase):
    def test_case_specific_command_rotation_does_not_admit_it_as_the_base(self):
        from room_order_cases import check_turn, observations

        def update(player, text):
            return ["FunctionUpdateRequest", dict(player_id=player, function=text)]

        def fire(player):
            return ["FunctionFireRequest", dict(player_id=player)]

        for case, key in ((1, "turn_case1_rebuilt"), (2, "turn")):
            room = json.loads(p.OUT.read_text().splitlines()[case - 1])["rooms"][0]
            first, second = room["functions"]
            start = [update(229, ""), update(232, first), fire(232), update(229, "0"),
                     update(229, "0"), fire(229), update(229, "0"), ["FunctionsCalculated", {}]]
            tail = [update(229, ""), update(232, second), fire(232)]
            normal, late = start + tail, start + tail[1:] + tail[:1]
            self.assertEqual(p.digest(normal), room["commands"])
            self.assertEqual(p.digest(late), observations()[key]["commands"])
            with self.assertRaisesRegex(ValueError, "unexpected base commands"):
                check_turn(late, [], case=case)
            with self.assertRaisesRegex(ValueError, "unexpected base commands"):
                check_turn(normal, [], case=3 - case)
            # Matching the command permutation never excuses missing notifications.
            with redirect_stdout(StringIO()), self.assertRaisesRegex(ValueError, "unexpected base sha256"):
                check_turn(normal, [], case=case)


class RecordedOpening(unittest.TestCase):
    def test_reference_and_observed_orders(self):
        from room_order_cases import check_opening

        check_opening()

    def test_accept_scenarios_are_not_interchangeable(self):
        from room_order_cases import check_allocation_pair, check_order, observations

        obs = observations()
        first, error = obs["opening_third"]
        with self.assertRaisesRegex(ValueError, "unexpected matches"):
            check_order(first.replace("217, 449", "218, 449"), error, (11, 0), case=3)
        paired = obs["paired_allocations"]
        with self.assertRaisesRegex(ValueError, "rebuilt schedule mismatch"):
            check_allocation_pair(dict(paired, rebuilt=paired["original"]), opening=False)
        opening = obs["opening_allocation_pair"]
        with self.assertRaisesRegex(ValueError, "rebuilt schedule mismatch"):
            check_allocation_pair(dict(opening, rebuilt=paired["rebuilt"]), opening=True)

    def test_first_room_variant_keeps_both_order_and_log_window(self):
        from room_order_cases import check_order, observations

        first, error = observations()["opening_first_room_prefixes"]
        with self.assertRaisesRegex(ValueError, "unexpected matches"):
            check_order(first.replace("224, 449", "225, 449"), error, (4, 0), prefix=219)
        with self.assertRaisesRegex(ValueError, "wrong mismatch window"):
            check_order(first, error.replace("offset 831", "offset 832"), (4, 0), prefix=219)
        with self.assertRaisesRegex(ValueError, "incomplete output"):
            check_order(first, error[:-1], (4, 0), prefix=219)


if __name__ == "__main__":
    unittest.main()
