"""Small, synthetic controls for the C-13 history probe. No private inputs."""

from collections import Counter
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

from prefire_corpus import as_u64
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
        self.assertEqual(result, dict(earlier_tick=1, same_tick=1, later_tick=1, later_with_earlier_copy=1))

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
