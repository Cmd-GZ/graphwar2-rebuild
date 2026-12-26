"""Small, synthetic controls for the C-13 history probe. No private inputs."""

from collections import Counter
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from prefire_corpus import as_u64, grade
from prefire_residuals import check_owners, completed, score
from prefire_history_groups import compare, labels, parts
from prefire_history import Opening, arrivals, controls, cuts, explosion, select, walk

COUNT = "TurnCountInfo", {"turn_count": 0}, None
START = "GameStateInfo", {"game_state": "CalculatingResults"}, None
END = "GameStateInfo", {"game_state": "ExecutingResults"}, None
A = ("1.00", "0.5")
B = ("2.00", "0.5")


def impact(pair):
    return "EffectInfo", {}, pair


def fixture(rows, forecasts):
    tokens = list(cuts(rows))
    opening = SimpleNamespace(rank=(0, 1), weighted=0)
    game = [
        (key, SimpleNamespace(opening=opening, origins=("x", "y"), messages=("a", "b"), impacts=pairs))
        for (_, key, _), pairs in zip(tokens, forecasts, strict=True)
    ]
    return tokens, game


class Residuals(unittest.TestCase):
    def test_only_last_calculation_can_be_incomplete(self):
        rows = [(None, i, at, SimpleNamespace(shots=1), None) for i, at in enumerate((8, 16))]
        req = [(8, {"open": []})] + [(at, {"turn": {"shots": [[7, "x"]]}}) for at in (8, 16)]
        spans = [(8, 11, 16), (16, 23, 27)]
        full = list(completed(rows, req, spans))
        self.assertEqual([x[:3] for x in full], [(0, 8, 11), (1, 16, 23)])
        self.assertEqual(list(completed(rows, req, spans[:1])), full[:1])
        for bad in ([], spans[1:], spans[::-1], spans + spans):
            with self.assertRaises(AssertionError):
                list(completed(rows, req, bad))

    def test_owner_order_and_one_explosion_per_activation(self):
        shots = [[2, "a"], [9, "b"]]
        events = [{"FunctionPoints": {"owner_id": owner}} for owner, _ in shots]
        for owner, _ in shots:
            events += [
                {"FunctionActive": {"owner_id": owner}},
                {"EffectInfo": {"effect_type": "ExplosionEffect"}},
            ]

        for recorded in (False, True):
            lines = [json.dumps({"event": e} if recorded else e) for e in events]
            check_owners(lines, recorded, shots)
            for order in ((1, 0, 2, 3, 4, 5), (0, 1, 4, 3, 2, 5), (0, 1, 2, 4, 3, 5),
                          (0, 1, 2, 3, 4), (0, 1, 2, 3, 3, 4, 5)):
                with self.assertRaises(AssertionError):
                    check_owners([lines[i] for i in order], recorded, shots)

    @patch("prefire_corpus.invoke")
    def test_partial_grades_and_invalid_fields(self, call):
        hit = [True, True, True]
        for bad in ([], [[hit]], [[hit, hit], [hit, hit]], [[hit, hit[:2]]],
                    [[hit, [True, 1, True]]], [[hit, [True, None, True]]]):
            call.return_value = bad
            with self.assertRaises(AssertionError):
                grade(None, [{}])
        last = SimpleNamespace(game="sample", j=0, raw=[], f=SimpleNamespace(trials=[["a"]]))
        call.return_value = [[hit, hit]]
        self.assertEqual(score(None, [last]), {("sample", 0): frozenset([0])})
        call.return_value = [[hit, [True, False, False]]]
        with self.assertRaises(AssertionError):
            score(None, [last])


class BranchGroups(unittest.TestCase):
    def test_spellings_and_tick_are_separate_from_geometry(self):
        def build(x, tick):
            return parts(
                [
                    f'{{"QueueDestroyObstacle":{{"pos_x":{x},"pos_y":0.5,"radius":0.5,"tick":{tick}}}}}',
                    f'{{"LifeQueuedDeath":{{"entity_id":42,"tick":{tick}}}}}',
                ]
            )

        first, same, later = build("1.0", 2), build("1.000", 2), build("1.000", 3)
        self.assertNotEqual(first[0], same[0])
        self.assertEqual(first[1:], same[1:])
        self.assertEqual(first[1], ((2, (520, 310, 10)),))
        self.assertNotEqual(later[1], same[1])
        self.assertNotEqual(later[2], same[2])
        self.assertNotEqual(first[1], build("1.05", 2)[1])

    def test_fixed_group_can_detect_a_different_non_shooter(self):
        earlier = dict(full=labels(["A", "B", "A", "B"]))
        now = dict(
            origin=labels([(1, 2), (1, 2), (1, 4), (1, 4)]), full=labels(["live", "hit", "live", "hit"])
        )
        counts = Counter()
        self.assertEqual(compare(counts, range(4), now["origin"], now, earlier, True), 2)
        self.assertEqual(counts["comparable"], 2)
        self.assertEqual(counts["current_full_groups"], 2)
        self.assertEqual(counts["earlier_full_groups"], 2)
        self.assertEqual(counts["current_full_batches"], 1)
        pool = Counter()
        self.assertEqual(compare(pool, [1, 3], now["origin"], now, earlier, True), 2)
        self.assertEqual(pool["comparable"], 0)
        self.assertEqual(compare(pool, [], now["origin"], now, earlier, True), 0)


class History(unittest.TestCase):
    def test_reject_non_sample_order_before_reading_replays(self):
        command = [
            sys.executable,
            str(Path(__file__).with_name("prefire_history.py")),
            "--baseline",
            "missing-program",
        ]
        env = dict(os.environ, GW2_SETTLE_ORDER="s1")
        env.pop("LD_PRELOAD", None)
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("requires the sample settlement order", result.stderr)

    def test_file_order_survives_tied_and_inverted_envelopes(self):
        rows = [
            (0, "TurnCountInfo", {}),
            (1, "FunctionInfo", {"owner_id": 7, "function": "2"}),
            (2, "FunctionInfo", {"owner_id": 8, "function": "3"}),
            (4, "FunctionInfo", {"owner_id": 7, "function": "2"}),
            (3, "FunctionInfo", {"owner_id": 9, "function": ""}),
            (3, "GameStateInfo", {"game_state": "CalculatingResults"}),
            (2, "FunctionInfo", {"owner_id": 7, "function": "future"}),
        ]
        result = arrivals(rows, 5, [(7, "2"), (8, "3"), (9, "")])
        self.assertEqual(
            result, dict(earlier_tick=1, same_tick=1, later_tick=1, later_with_earlier_copy=1)
        )

    def test_trial_order_and_support_ranking(self):
        a, b, c = map(as_u64, (1.0, 2.0, 3.0))
        x = [a, [(a, 1), (b, 3)], (a, b)]
        y = [c, [(b, 1), (c, 1)], (c, c)]
        opening = Opening([(7, [x, y])])
        self.assertEqual(opening.positions, [(a, b), (b, b), (a, c), (b, c)])
        self.assertEqual(opening.rank, (3, 1, 2, 0))
        self.assertEqual(opening.control, 2)
        self.assertEqual(opening.weighted, 3)

    def test_decimal_projection(self):
        raw = '{"EffectInfo":{"effect_type":"ExplosionEffect","pos_x":1.00,"pos_y":0.5}}'
        self.assertEqual(explosion(raw), A)
        self.assertEqual(explosion('{"event":' + raw + "}"), A)
        self.assertIsNone(explosion(raw.replace("ExplosionEffect", "DeathEffect")))
        self.assertNotEqual(explosion(raw.replace("1.00", "1.0")), A)

    def test_closed_window_only(self):
        rows = [COUNT, START, impact(A), impact(B), END, COUNT, START, END, COUNT, START, impact(B)]
        self.assertEqual([xy for _, _, xy in cuts(rows)], [None, (A, B), ()])
        with self.assertRaises(AssertionError):
            list(cuts([COUNT, START, impact(A), COUNT, START]))
        with self.assertRaises(AssertionError):
            list(cuts([COUNT, START, END, impact(A)]))

    def test_intersection_empty_is_absorbing(self):
        rows = [
            COUNT,
            START,
            impact(B),
            END,
            COUNT,
            START,
            END,
            COUNT,
            START,
            impact(A),
            END,
            COUNT,
            START,
            impact(B),
            END,
            COUNT,
            START,
        ]
        pairs = [(A,), (B,)]
        tokens, game = fixture(rows, [pairs, [(), ()], pairs, pairs, pairs])
        actual = list(walk(tokens, game))
        self.assertEqual([c.pool for c in actual], [(0, 1), (1,), (1,), (), ()])
        self.assertEqual([c.forced for c in actual], [0, 1, 1, 0, 0])
        _, other = fixture([COUNT, START], [pairs])
        self.assertEqual(list(walk(cuts([COUNT, START]), other))[0].pool, (0, 1))

    def test_corrupting_current_output_cannot_change_current_choice(self):
        rows = [COUNT, START, impact(B), END, COUNT, START, impact(A), END, COUNT, START]
        pairs = [(A,), (B,)]
        _, game = fixture(rows, [pairs] * 3)
        stats = Counter()
        _, decisions = controls(rows, game, stats)
        self.assertEqual([c.forced for c in decisions], [0, 1, 0])
        altered = rows[:6] + [impact(B)] + rows[7:]
        alt = list(walk(cuts(altered), game))
        self.assertEqual(alt[:2], decisions[:2])
        self.assertEqual(alt[2].forced, 1)
        self.assertEqual(stats["physical_cut"], 3)
        self.assertEqual(stats["weighted_revert_to_baseline"], 1)
        self.assertEqual(stats["poisoned_past_empty"], 2)

    def test_event_order_and_numeric_spelling_are_independent_controls(self):
        rows = [COUNT, START, impact(B), impact(A), END, COUNT, START]
        first = [(A, B), (B, ("1.0", "0.5"))]
        tokens, game = fixture(rows, [first, [(), ()]])
        self.assertEqual(list(walk(tokens, game))[-1].pool, ())
        self.assertEqual(list(walk(tokens, game, "bag"))[-1].pool, (0,))
        self.assertEqual(list(walk(tokens, game, "f64"))[-1].pool, (1,))

    def test_all_shooters_must_agree_to_override(self):
        origins = [(1, 2), (3, 2), (1, 2)]
        self.assertEqual(select((1, 2, 0), origins, (2, 0)).forced, 2)
        self.assertEqual(select((0, 1, 2), origins, (1, 2)).forced, 0)
        self.assertEqual(select((0, 1, 2), origins, (1, 2)).survivor, 1)


if __name__ == "__main__":
    unittest.main()
