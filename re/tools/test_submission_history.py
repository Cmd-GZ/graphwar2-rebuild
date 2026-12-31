"""Negative controls for local requests, remote reports and solver handoff."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pending_fire_history import expected as report
from submission_history import Case, MASK, expected, counter_reads
from submission_flow import (
    Step,
    REQ,
    FIRE,
    release_early,
    compare_flow,
    expectation,
    CASES,
)
from submission_dispatch import expected_locations
from submission_player import libraries, report_route, remote_positions
from submission_layout import ASK, RETAIN, REPORT, COUNTS, compare_code, location_table


class SubmissionTest(TestCase):
    def test_keep_order_and_repeat_each_owned_id(self):
        events, kept, ids = expected(
            Case((42, 10, 42, 10, 0, 0, 20), shared=2, staged=True)
        )
        self.assertEqual(kept, (42, 42, 0, 0, 20))
        self.assertEqual(ids, [10, 10])
        self.assertEqual(
            [v for k, v in events if k == "enqueue"], [(10, 7, 3, MASK, 2)] * 2
        )
        self.assertEqual([v for k, v in events if k == "staged"], [1, 2])
        self.assertNotIn("solve", dict(events))
        i = events.index(("staged", 1))
        self.assertEqual(events[i + 1 : i + 3], [("queue", 0), ("loan", 2)])

    def test_empty_server_request_still_checks_the_module(self):
        for server in (False, True):
            e, _, _ = expected(Case((), server=server))
            self.assertEqual(e[1], ("get", None))
            self.assertEqual("solve" in dict(e), server)
            if server:
                self.assertEqual(e[-2:], [("solve", (0, 0, 0, 2)), ("drop", 1)])
        self.assertEqual(expected(Case((), phase=4))[0], [("phase", 4)])

    def test_length_during_retain_is_not_the_final_length(self):
        e, kept, ids = expected(Case((10, 20)), early=True)
        self.assertEqual([v for k, v in e if k == "write"], [0, 1])
        self.assertEqual(dict(e)["enqueue"][1], 0)
        modern = expected(Case((10, 20)))
        self.assertEqual((kept, ids), modern[1:])
        self.assertEqual(dict(modern[0])["enqueue"][1], 2)
        for early in (False, True):
            no_hit = expected(Case((20,)), early=early)[0]
            self.assertEqual("write" in dict(no_hit), early)

    def test_distinguish_first_access_and_reloads(self):
        case = Case((10,), busy="soldier")
        self.assertEqual(expected(case)[0][-2:], [("len", 1), ("panic", (658, 60))])
        self.assertEqual(
            expected(case, outlined=True)[0][-3:],
            [("read", (0, 10)), ("closure", 10), ("panic", (658, 60))],
        )
        busy = expected(Case((10,), busy="queue"))[0]
        self.assertEqual(busy[-2:], [("owner", 10), ("panic", (660, 38))])
        self.assertNotIn("enqueue", dict(busy))

    def test_counter_modes(self):
        mixed, _, _ = expected(Case((20, 10, 30, 42, 10), shared=2))
        self.assertEqual(counter_reads(mixed, "always"), [2, 3] * 5)
        self.assertEqual(counter_reads(mixed, "notified"), [2, 2, 3, 2, 3, 2, 2, 3])
        no_owner = expected(Case((10,), empty=True))[0]
        self.assertEqual(counter_reads(no_owner, "lookup"), [0])
        self.assertEqual(counter_reads(no_owner, "always"), [0, 1])
        self.assertEqual(counter_reads(mixed, "cached"), [2] * 5)
        with self.assertRaises(ValueError):
            counter_reads(mixed, "unknown")

    def test_release_delta_does_not_widen_packet_comparison(self):
        sample = Step(
            REQ,
            47,
            2,
            (58,),
            (b"packet",),
            (
                ("enqueue", 33),
                ("notify", 57, 1, 2),
                ("released", 1),
                ("SoldierManager", "loan", 0),
            ),
        )
        wrong = release_early(sample)
        reference = {"both": (sample,)}
        self.assertEqual(compare_flow(reference, {"both": (wrong,)}, True), 1)
        with self.assertRaises(ValueError):
            compare_flow(reference, {"both": (wrong,)})
        for change in (
            dict(packets=(b"other",)),
            dict(call=FIRE),
            dict(pending=()),
            dict(phase=4),
            dict(events=wrong.events[:-1]),
        ):
            with self.assertRaises(ValueError):
                compare_flow(reference, {"both": (replace(wrong, **change),)}, True)
        with self.assertRaises(ValueError):
            compare_flow(reference, {})
        with self.assertRaises(ValueError):
            compare_flow(reference, {"both": ()})

    def test_calling_the_solver_with_one_left_is_distinct(self):
        order = expectation(CASES["flush"])[-1]
        self.assertEqual(order[2][:2], ("GameStateInfo", "FunctionFire"))
        self.assertEqual(order[3], (("solve", 1, 0, 1), ("notify", 58, 0, 1)))
        both = expectation(CASES["both"])[-1]
        self.assertEqual(both[2][:2], ("FunctionFire", "GameStateInfo"))
        self.assertEqual(both[3], (("notify", 58, 1, 1), ("solve", 2, 0, 0)))

    def test_dispatch_and_last_load_are_independent(self):
        self.assertIn("XRL", report("report", preload_drop=True))
        self.assertTrue(report("report", preload_drop=True).endswith("udUD"))
        self.assertTrue(report("report").endswith("uUdD"))
        self.assertEqual(report("report", busy="game", preload_drop=True), "Igc!")
        self.assertEqual(report_route("arm96", "outline"), ("report", True))
        self.assertEqual(report_route("arm96", "seven"), ("preload", False))
        self.assertEqual(report_route("arm96", "threshold"), ("report", True))
        self.assertEqual(report_route("arm96", "both"), ("report", False))
        self.assertEqual(
            remote_positions("candidate"),
            ((532, 105), (533, 23), (539, 105), (540, 23)),
        )
        self.assertNotEqual(remote_positions("baseline"), expected_locations(530))

    def test_missing_profile_or_file_is_not_a_pass(self):
        with TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                libraries("linux96", Path(d))
            with self.assertRaises(ValueError):
                libraries("android", Path(d))

    def test_normalization_rejects_new_operands_calls_and_columns(self):
        def part(role, delta):
            n, edges = COUNTS[role]
            # Exercise cross-function sharing on synthetic call targets.
            calls = [(j, j % 12, {str(j % 12)}) for j in range(edges)]
            return [0] * n, calls, location_table(role, delta)

        ref = {k: part(k, 0) for k in (ASK, RETAIN, REPORT)}

        def compare(now):
            return compare_code(ref, now, seven=True, outline=True)

        def fixture():
            return {k: part(k, 560) for k in ref}

        self.assertEqual(compare(fixture()), (341, 12))
        for field, value in (
            (0, 1),
            (1, (0, 999, {"0"})),
            (1, (0, 0, {"other"})),
            (2, (179, "src/graphwar_game_state_manager.rs", 1218, 59)),
        ):
            now = fixture()
            now[RETAIN][field][0] = value
            with self.assertRaises(ValueError):
                compare(now)
        now = fixture()
        del now[REPORT]
        with self.assertRaises(ValueError):
            compare(now)
