"""Negative controls for the standalone delayed replay diagnostic."""

from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import prefire_delayed as p


def hole(x, radius=0.5):
    return p.event_key("DestroyObstacle", dict(pos_x=x, pos_y=0.0, radius=radius))


class Tests(unittest.TestCase):
    def test_order_duplicates_tick_and_sides(self):
        x, y = (16, hole(1)), (16, hole(2))
        self.assertTrue(p.compare([x, y], [x, y])["exact"])
        self.assertTrue(p.compare([x, y], [y, x])["order_only"])
        self.assertFalse(p.compare([x, y], [y, x])["exact"])
        self.assertFalse(p.compare([x], [(17, x[1])])["exact"])
        self.assertEqual(p.compare([x], [])["expected_only"], [x])
        self.assertEqual(p.compare([], [y])["observed_only"], [y])
        self.assertEqual(p.compare([x], [x, x])["observed_only"], [x])
        self.assertEqual(p.compare([x, x], [x])["expected_only"], [x])

    def test_queue_join_keeps_repeats_and_pair_direction(self):
        h = hole(-0.0)
        pos = [1 << 63, 0]
        life = ("LifeInfo", 10, False)
        control = [(15, life), (18, hole(0.0))]
        weighted = [(15, life), (18, h)]
        rows = [dict(
            scope="nonempty", key=("f", 0, 1001, 8), origin=11,
            observed=[(1020, 15, life), (1021, 18, h), (1022, 19, h)],
            control=dict(joint=dict(status="different"), raw=control, receiver=control),
            weighted=dict(joint=dict(status="different"), raw=control, receiver=weighted),
        )]
        items = [
            [["life", 10], 4, [4], None],
            [["hole", 0], 7, [7, 8], 8, [0, 0], pos],
        ]
        details = [["f", 0, 11, 19, items]]
        counts = p.queue_comparison(rows, details)
        self.assertEqual(counts["with_repeats"], 1)
        self.assertEqual(counts["receiver_neither"], 1)
        self.assertEqual(counts["receiver_first_weighted_only"], 1)
        self.assertEqual(counts["queue_first"], 0)
        for i, value in enumerate(("other", 1, 12)):
            bad = deepcopy(details)
            bad[0][i] = value
            with self.assertRaises(ValueError):
                p.queue_comparison(rows, bad)
        for i, field, value in (
            (1, 2, [7]),
            (1, 1, 8),
            (1, 5, [0, 0]),
            (0, 0, ["life", 11]),
            (0, 0, ["other", 10]),
        ):
            bad = deepcopy(details)
            bad[0][-1][i][field] = value
            with self.assertRaises(ValueError):
                p.queue_comparison(rows, bad)
        for mismatch in ([], details * 2):
            with self.assertRaises(ValueError):
                p.queue_comparison(rows, mismatch)

    def test_wire_rejects_duplicate_fields(self):
        for pair in (
            '{"LifeInfo":{"entity_id":2,"entity_id":2,"alive":false}}',
            '{"LifeInfo":null,"LifeInfo":{"entity_id":2,"alive":false}}',
        ):
            with self.assertRaisesRegex(ValueError, "duplicate"):
                p.event_wire(pair)

    def test_coordinates(self):
        self.assertNotEqual(hole(-0.0), hole(0.0))
        self.assertEqual(
            p.event_wire('{"DestroyObstacle":{"pos_x":-0,"pos_y":0,"radius":0.5}}'),
            hole(-0.0),
        )
        self.assertNotEqual(hole(1), hole(1 + 2.0**-52))
        self.assertNotEqual(hole(1), hole(1, 0.75))
        with self.assertRaises(ValueError):
            p.event_key("DestroyObstacle", dict(pos_x=1.0, pos_y=1.0))

    def test_not_matches(self):
        x = (12, hole(1))
        self.assertEqual(p.classify([x], [x], False, [])["status"], "truncated")
        self.assertEqual(p.classify([x], [], True, [1])["status"], "interleaved")
        self.assertEqual(p.classify([], [], True, [])["status"], "empty")
        for a, b in (([x], []), ([], [x]), ([x], [x, x])):
            self.assertEqual(p.classify(a, b, True, [])["status"], "different")

    def test_context_and_boundaries(self):
        def mark(t, g):
            return (t, "GameStateInfo", {"game_state": g})

        events = [
            mark(7, "CalculatingResults"),
            mark(8, "ExecutingResults"),
            (9, "EntityRemoved", {"entity_id": 1}),
            (10, "LifeInfo", {"entity_id": 1, "alive": False}),
            (12, "TurnCountInfo", {"turn_count": 1}),
            mark(12, "WaitingForFunctions"),
            (15, "ClearObstacles", {}),
        ]
        out = p.observed(events, 0, 1, 7)
        self.assertEqual(out["exit_index"], 5)
        self.assertEqual([v[0] for v in out["context"]], ["executing", "after"])
        self.assertEqual(out["observed"], [(3, 10, ("LifeInfo", 1, False))])
        self.assertIsNone(p.observed(events[:4], 0, 1, 4)["exit_state"])
        with self.assertRaises(ValueError):
            p.observed(events + [events[3]], 0, 1, 8)

    def test_execution_is_closed_by_known_states(self):
        window = [
            (1, "GameStateInfo", {"game_state": "CalculatingResults"}),
            (2, "GameStateInfo", {"game_state": "ExecutingResults"}),
            (3, "GameStateInfo", {"game_state": "Disconnected"}),
        ]
        with self.assertRaises(ValueError):
            p.observed(window, 0, 1, 3)
        window[-1] = (3.0, "GameStateInfo", {"game_state": "EndingGame"})
        with self.assertRaises(ValueError):
            p.observed(window, 0, 1, 3)

    def test_execution_origin_is_tied_to_shot_order(self):
        shots = [[2, "x"], [3, "y"]]
        w = [
            (17, "FunctionInfo", {"owner_id": 2, "function": "x"}),
            (17, "FunctionPoints", {"owner_id": 2}),
            (17, "FunctionInfo", {"owner_id": 3, "function": "y"}),
            (17, "FunctionPoints", {"owner_id": 3}),
            (53, "FunctionActive", {"owner_id": 2, "active_tick": 30}),
            (53, "FunctionActive", {"owner_id": 3, "active_tick": 30}),
        ]
        self.assertEqual(p.execution_origin(w, shots), 2**32 - 30)
        self.assertIsNone(p.execution_origin([], []))
        for index, field, value in [
            (0, "function", "a"),
            (1, "owner_id", 3),
            (5, "owner_id", 2),
            (4, "active_tick", 31),
            (4, "active_tick", 30.0),
        ]:
            altered = deepcopy(w)
            altered[index][2][field] = value
            with self.assertRaises(ValueError):
                p.execution_origin(altered, shots)
        with self.assertRaises(ValueError):
            p.execution_origin(w, shots[::-1])

    def test_immutable_closed_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rows.jsonl"
            p.write(path, [1])
            if sys.platform.startswith("linux"):
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            with self.assertRaises(FileExistsError):
                p.write(path, [2])
            self.assertEqual(path.read_bytes(), b"1\n")

    def test_key_input_and_output_validation(self):
        req = {"turn": {"shots": [[2, "x"]], "removed": []}}
        jobs = [(None, {"open": ["seed"]})] + [
            (("123", i, 4 + i * 10, 41), deepcopy(req)) for i in range(2)
        ]
        wire = '{"LifeInfo":{"entity_id":13,"alive":false}}'
        pair = {
            b: {"events": [[1, wire, wire]], "wires": [], "end": 9} for b in p.BRANCHES
        }
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(p, "requests", return_value=jobs),
        ):
            path = Path(directory) / "rows.jsonl"

            def load(records):
                path.write_bytes("".join(p.compact(r) + "\n" for r in records).encode())
                return p.load([], path)

            def seal():
                return [
                    p.sealed(key, prefix, deepcopy(pair))
                    for key, _, prefix in p.indexed([])
                    if key is not None
                ]

            rows = seal()
            self.assertEqual(list(load(rows)), [key for key, _ in jobs[1:]])
            expected = {"predictions_sha256": p.sha256(path.read_bytes()).hexdigest()}
            self.assertEqual(p.load([], path, expected), p.load([], path))
            forged = deepcopy(rows)
            pair2 = forged[0]["pair"]
            pair2["weighted"]["events"][0][2] = wire.replace("13", "12")
            forged[0] = p.sealed(forged[0]["key"], forged[0]["request"], pair2)
            self.assertEqual(len(load(forged)), 2)  # Local row digests are consistent.
            with self.assertRaisesRegex(ValueError, "frozen run"):
                p.load([], path, expected)
            changed = deepcopy(rows)
            changed[0]["pair"]["weighted"]["events"][0][2] = wire.replace("13", "12")
            for wrong in (
                rows[:1],
                rows[::-1],
                rows + rows[:1],
                [rows[0], rows[0]],
                changed,
            ):
                with self.assertRaises(ValueError):
                    load(wrong)
            jobs[0][1]["open"][0] = "another"
            with self.assertRaises(ValueError):
                load(rows)
            # A prior removal changes a later input even for an identical turn.
            rows = seal()
            jobs[1][1]["turn"]["removed"].append(8)
            rows[0] = seal()[0]
            with self.assertRaises(ValueError):
                load(rows)

    def test_check_before_writing_any_scores(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "scores.jsonl"
            expected = {"report_sha256": "0" * 64}
            with self.assertRaisesRegex(ValueError, "private scores"):
                p.grade([], {}, out, expected)
            self.assertFalse(out.exists())
            expected.update(report_sha256=p.sha256(b"").hexdigest(), summary={})
            with self.assertRaisesRegex(ValueError, "summary"):
                p.grade([], {}, out, expected)
            self.assertFalse(out.exists())

    def test_relative_end_tick_is_not_shift_invariant(self):
        # windows_execution_timing_truth.json, arithmetic_controls[0].
        # T = MAX-1 with one empty path ends at MAX, not at 118.
        row = dict(observed=[], exit_state="EndingGame", context=[], origin=p.MASK - 1)
        with self.assertRaisesRegex(ValueError, "deadline across"):
            p.summarize(row, {"events": [], "end": 120}, {})

    def test_origin_wrap_and_invalid_ticks(self):
        wire = '{"LifeInfo":{"entity_id":13,"alive":false}}'

        def forecast(ticks):
            return p.predict_stream(
                {"events": [(t, wire, wire) for t in ticks], "end": 9}, 2**32 - 1
            )

        self.assertEqual(forecast([3])[0], [(2, ("LifeInfo", 13, False))])
        for ticks in ([0], [3, 2], [10], [True], [1.0]):
            with self.assertRaises(ValueError):
                forecast(ticks)
        with self.assertRaises(ValueError):
            p.predict_stream(
                {"events": [(1, wire, wire.replace("13", "14"))], "end": 9}, 0
            )
        with self.assertRaises(ValueError):
            p.predict_stream({"events": [], "end": 0}, 0)


if __name__ == "__main__":
    unittest.main()
