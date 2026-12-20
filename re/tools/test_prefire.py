"""Input isolation and ordering controls for the prefire experiment."""
import json
import unittest

from prefire_corpus import project


def requests(*rows):
    return [r for _, r in project((i, k, v) for i, (k, v) in enumerate(rows))]


COUNT = "TurnCountInfo", {"turn_count": 7}
CALC = "GameStateInfo", {"game_state": "CalculatingResults"}


def turn(sid):
    return "TurnInfo", {"player_id": sid + 9, "soldier_id": sid}


def text(sid, raw, corrected=None):
    return "FunctionInfo", {"owner_id": sid, "function": raw, "corrected_function": corrected}


class Projection(unittest.TestCase):
    def test_announcement_order_and_pending_text(self):
        setup, shot = requests(
            COUNT, turn(8), turn(0), turn(7), turn(2),
            text(7, "old"), text(8, ""), text(7, "2x"),
            ("FunctionFire", {"soldier_id": 7}), ("EntityRemoved", {"entity_id": 2}), CALC,
        )
        self.assertEqual(shot, {"turn": {"removed": [], "shots": [[8, ""], [7, "2x"]]}})
        self.assertEqual(json.loads(setup["open"][-1]), {"EntityRemoved": {"entity_id": 2}})

    def test_only_raw_input_survives(self):
        one = (COUNT, turn(2), text(2, "cos(x)"), CALC)
        two = (COUNT, turn(2), text(2, "x"), CALC)
        before = requests(*one, *two)
        altered = [
            ("NameInfo", {"name": "unrelated"}), COUNT, turn(2), text(2, "cos(x)", "result"), CALC,
            ("FunctionFire", {"soldier_id": 2}), text(2, "replacement", "bad"),
            ("FunctionPoints", {"owner_id": 123, "end_x": 24}),
            ("FunctionActive", {"owner_id": 999, "active_tick": 0}),
            ("EffectInfo", {"effect_type": "ExplosionEffect"}),
            ("LifeInfo", {"entity_id": 2, "alive": False}), ("DestroyObstacle", {}),
            *two,
        ]
        actual = [r for _, r in project((2**32-1, k, v) for k, v in altered)]
        self.assertEqual(before, actual)
        self.assertNotEqual(before, requests(*one, *one))

    def test_field_filter(self):
        mode = {"function_mode": "NormalFunction", "active_tick": 42}
        opening, _ = requests(("FunctionModeInfo", mode), COUNT, CALC)
        self.assertEqual(json.loads(opening["open"][0]),
                         {"FunctionModeInfo": {"function_mode": "NormalFunction"}})

    def test_no_previous_turn_fallback(self):
        with self.assertRaises(KeyError):
            requests(COUNT, turn(8), text(8, "x"), CALC, COUNT, turn(8), CALC)
        with self.assertRaises(ValueError):
            requests(CALC)
        with self.assertRaises(ValueError):
            requests(COUNT, CALC, ("FunctionModeInfo", {"function_mode": "DiffEqFunction"}))

    def test_empty_and_truncated(self):
        rows = requests(COUNT, turn(8), text(8, "x"), CALC, COUNT, turn(7),
                        ("EntityRemoved", {"entity_id": 7}), CALC, COUNT, turn(8),
                        text(8, "y"), CALC)
        self.assertEqual(rows[-2:], [
            {"turn": {"removed": [7], "shots": []}},
            {"turn": {"removed": [], "shots": [[8, "y"]]}},
        ])


if __name__ == "__main__":
    unittest.main()
