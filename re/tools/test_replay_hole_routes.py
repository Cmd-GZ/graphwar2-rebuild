#!/usr/bin/env python3
from collections import Counter
from pathlib import Path
import json
import unittest
from unittest.mock import patch

import replay_hole_routes as hr


def activation(owner, x, y, t):
    return [
        {"FunctionActive": {"owner_id": owner, "active_tick": 60}},
        {"EffectInfo": dict(effect_type="ExplosionEffect", pos_x=x, pos_y=y, start_tick=t)},
    ]


def circle(x, y):
    return dict(pos_x=x, pos_y=y, radius=0.5)


def trial():
    first = circle(-0.0, 2)
    second = circle(3, 4)
    holes = [
        {"QueueDestroyObstacle": dict(first, tick=80)},
        {"QueueDestroyObstacle": dict(second, tick=70)},
    ]
    events = [*activation(6, -0.0, 2, 81), *activation(3, 3, 4, 70)]
    room = {
        "mode": "Normal",
        "teams": [[6, False], [3, True]],
        "wires": list(map(json.dumps, holes + events)),
    }
    window = [(0, *next(iter(e.items()))) for e in events]
    tail = [
        (70, "DestroyObstacle", second),
        (71, "DestroyObstacle", second),
        (80, "DestroyObstacle", first),
        (82, "GameStateInfo", {"game_state": "WaitingForFunctions"}),
    ]
    notices = [json.dumps({"tick": t, "event": {k: v}}) for t, k, v in (tail[0], tail[2])]
    return room, window, tail, notices


class TestHoleRoutes(unittest.TestCase):
    def test_first_arrival_not_insertion_and_one_tick_early(self):
        room, window, tail, notices = trial()
        queues = hr.schedule(room, [6, 3])
        self.assertEqual([i for i, _, _ in queues[1]], [0, 1])
        capture = hr.observe({"owners": [6, 3]}, window, tail)
        forecast = hr.deliver(queues, notices, room["wires"], [6, 3])
        self.assertEqual([(i, t) for i, t, _, _ in forecast[2]], [(1, 70), (0, 80)])
        self.assertTrue(hr.compare(capture, forecast)["first"])
        self.assertTrue(hr.compare(capture, forecast)["explosions"])

    def test_joint_deaths_and_holes_stay_in_room_order(self):
        room, _, _, notices = trial()
        q = json.dumps({"LifeQueuedDeath": {"entity_id": 9, "tick": 72}})
        room["wires"].insert(0, q)
        queues = hr.schedule(room, [6, 3])
        forecast = hr.deliver(queues, notices, room["wires"], [6, 3])
        life, holes = hr.room_order(queues, forecast[2])
        self.assertEqual(life, [[9, 72]])
        self.assertEqual([(i, t) for i, t, _, _ in holes], [(0, 80), (1, 70)])
        with self.assertRaisesRegex(ValueError, "changed queue"):
            hr.deliver(queues, notices, room["wires"][1:], [6, 3])
        room["wires"].append(room["wires"].pop(0))
        with self.assertRaisesRegex(ValueError, "death block"):
            hr.schedule(room, [6, 3])

    def test_drop_clock_slot_bits_and_effect(self):
        for fault in ("drop", "clock", "slot", "bits", "order", "effect"):
            room, window, tail, notices = trial()
            queues = hr.schedule(room, [6, 3])
            capture = hr.observe({"owners": [6, 3]}, window, tail)
            result = hr.deliver(queues, notices, room["wires"], [6, 3])
            if fault == "effect":
                result[1][0] += 1
            elif fault == "order":
                result[2].reverse()
            elif fault == "drop":
                result[2].pop()
            else:
                i, t, point, observed = result[2][-1]
                if fault == "slot":
                    i = 1
                elif fault == "clock":
                    t += 1
                else:
                    observed = hr.hc.pair((0, 2))
                result[2][-1] = (i, t, point, observed)
            with self.subTest(fault=fault):
                score = hr.compare(capture, result)
                self.assertFalse(score["explosions" if fault == "effect" else "first"])

    def test_ambiguous_duplicate_wrong_owner_and_wrong_delay(self):
        for fault in ("duplicate", "wrong_owner", "partial", "extra", "due", "recorded"):
            room, window, tail, notices = trial()
            if fault == "duplicate":
                room["wires"][1] = room["wires"][0]
            elif fault == "wrong_owner":
                room["teams"].reverse()
            elif fault == "partial":
                notices.pop()
            elif fault == "extra":
                notices.append(notices[-1])
            elif fault == "due":
                room["wires"][0] = room["wires"][0].replace("80", "82")
            else:
                notices.reverse()
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                hr.deliver(hr.schedule(room, [6, 3]), notices, room["wires"], [6, 3])

    def test_cut_only_excuses_strictly_future_notice(self):
        room, window, tail, notices = trial()
        forecast = hr.deliver(hr.schedule(room, [6, 3]), notices, room["wires"], [6, 3])
        for time, kind, success in (
            (79, "TurnCountInfo", True),
            (80, "TurnCountInfo", False),
            (79, "GameStateInfo", False),
        ):
            capture = hr.observe({"owners": [6, 3]}, window, tail[:2] + [(time, kind, {})])
            score = hr.compare(capture, forecast)
            self.assertEqual(score["first"], success)
            self.assertEqual(score["unseen"], int(success))

    def test_classifies_only_assignments_surviving_the_entire_game(self):
        # Second route matches the first turn but loses the second. Its room
        # coordinates differ and must not influence the decomposition.
        old, middle, end = [hr.hc.pair([v, 3]) for v in (1, 2, 4)]
        before = [(0, 84, old, end)]
        first = ([], [], [(0, 84, middle, end)])
        other = ([], [], [(0, 84, old, end)])
        grids = [(before, [[first, other]]), ([], [[([], [], []), ([], [], [])]])]
        tally = Counter()
        hr.classify_centers([[[True, True]], [[True, False]]], grids, tally)
        self.assertEqual(tally, {"both_points": 1, "both_batches": 1})
        with self.assertRaisesRegex(ValueError, "different queues"):
            hr.classify_centers([[[True, True]], [[True, True]]], grids, Counter())

    def test_receiver_can_restore_the_initial_center(self):
        original = hr.hc.pair((1, 0))
        adjacent = hr.hc.pair((1.0000000000000002, 0))
        initial = [(0, 80, original, original)]
        prediction = ([], [], [(0, 80, adjacent, original)])
        tally = Counter()
        hr.classify_centers([[[True]]], [(initial, [[prediction]])], tally)
        self.assertEqual(tally, {"restored_points": 1, "restored_batches": 1})

    def test_future_not_observed_and_raw_clock_is_a_separate_control(self):
        point = hr.hc.pair([1, 3])
        initial = [(0, 70, point, None)]
        predicted = [([], [], [(0, 70, point, point)])]
        tally = Counter()
        hr.classify_centers([[[True]]], [(initial, [predicted])], tally)
        self.assertEqual(tally, {"past_cut": 1})
        with self.assertRaisesRegex(ValueError, "raw control"):
            hr.classify_centers(
                [[[True]]], [([(0, 71, point, None)], [predicted])], Counter()
            )

    def test_cannot_combine_different_openings_across_turns(self):
        room, window, tail, notices = trial()
        forecast = hr.deliver(hr.schedule(room, [6, 3]), notices, room["wires"], [6, 3])
        bad = (*forecast[:2], forecast[2][:-1])
        path = Path("42")
        begin = [(0, "GameStateInfo", dict(game_state="CalculatingResults"))]
        block = (
            begin + window + [(0, "GameStateInfo", dict(game_state="ExecutingResults"))] + tail
        )
        raw = {("42", i): {"owners": [6, 3]} for i in range(2)}
        verdicts = {k: ([[True] * 4, [True] * 4], 0, 2) for k in raw}
        results = {
            ("42", 0): [[forecast] * 4, [bad] * 4],
            ("42", 1): [[bad] * 4, [forecast] * 4],
        }
        with (
            patch.object(hr.pc, "read", return_value=block * 2),
            patch.object(
                hr.pc,
                "project",
                return_value=[
                    (i * len(block), dict(turn=dict(shots=[[6, "x"], [3, "y"]])))
                    for i in range(2)
                ],
            ),
            patch.object(hr.hc, "classify", return_value=None),
        ):
            report = hr.grade([path], results, raw, verdicts, {k: [] for k in raw})
        self.assertEqual(report["fixed"]["games"], 1)
        self.assertEqual(report["fixed"]["any_pair"], 0)
        for route in report["routes"].values():
            self.assertEqual((route["checked"], route["openings"]), (2, 0))


if __name__ == "__main__":
    unittest.main()
