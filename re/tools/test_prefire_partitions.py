"""Small controls for the C-13 output partition and closed-window feed."""

import json
from types import SimpleNamespace
import unittest

from prefire_history import Choice
from prefire_partitions import choose, content, decide, feedback, support
from prefire_residuals import project


def wire(kind, **body):
    return json.dumps({kind: body}, separators=(",", ":"))


def recorded(row, tick):
    return '{"tick":' + str(tick) + ',"event":' + row + "}"


START = wire("GameStateInfo", game_state="CalculatingResults")
END = wire("GameStateInfo", game_state="ExecutingResults")
A = wire("FunctionPoints", owner_id=7, start_x=1.0)
B = wire("FunctionPoints", owner_id=9, start_x=1.0)
X = wire(
    "EffectInfo",
    effect_type="ExplosionEffect",
    effect_id=12,
    start_tick=4,
    pos_x=1.0,
    pos_y=2.0,
)


class Partitions(unittest.TestCase):
    def test_duplicates_need_the_same_tick_after_filtering(self):
        hidden = wire("NameInfo", entity_id=8, name="P")
        lines = [
            recorded(row, t)
            for row, t in [(A, 1), (hidden, 1), (A, 1), (A, 2), (B, 2), (A, 2)]
        ]
        self.assertEqual(project(lines, True), project([A, A, B, A], False))
        self.assertNotEqual(content([A, A]), content([A]))
        self.assertNotEqual(
            content([recorded(A, 1), recorded(A, 2)], True), content([A])
        )

    def test_comparison_preserves_blocks_and_scalar_spelling(self):
        self.assertEqual(content([A, B, END]), content([B, A, END]))
        self.assertNotEqual(content([A, END, B]), content([B, END, A]))
        self.assertNotEqual(content([A]), content([A.replace("1.0", "1.00")]))
        self.assertEqual(
            content([A, X]),
            content([A, X.replace(":12,", ":19,").replace(":4,", ":8,")]),
        )
        self.assertEqual(content([wire("LifeQueuedDeath", tick=9), A]), content([A]))
        self.assertNotEqual(content([X]), content([X.replace("Explosion", "Spark")]))

    def test_first_cut_is_blind_and_exposes_only_closed_windows(self):
        def source():
            yield recorded(START, 1)
            yield recorded(A, 1)
            yield recorded(END, 1)
            yield recorded(B, 1)
            yield recorded(START, 2)
            raise AssertionError("read the second result too early")

        it = feedback(source())
        self.assertEqual(next(it), (0, None))
        self.assertEqual(next(it), (4, content([START, A, END])))
        self.assertNotEqual(content([START, A, END]), content([START, B, END]))
        with self.assertRaises(AssertionError):
            list(feedback([recorded(START, t) for t in (1, 2)]))

    def test_output_mass_ties_and_pruning(self):
        cols = ("A", "B", "B", "C")
        rank = (0, 1, 2, 3)
        self.assertEqual(choose(cols, rank, (5, 3, 3, 1), 0), 1)
        self.assertEqual(choose(cols, rank, (6, 3, 3, 1), 0), 0)
        self.assertEqual(choose(cols, rank, None, 0), 1)
        self.assertEqual(choose(cols, (3, 1), None, 0), 3)
        self.assertEqual(choose(cols, (1, 2, 3), (99, 1, 1, 3), 0), 3)
        self.assertEqual(choose(cols, (), None, 0), 0)

    def test_no_substitution_of_origin_for_prediction(self):
        op = SimpleNamespace(
            rank=(0, 1),
            weighted=0,
            axes=[(0, [(0, 3), (1, 2)], None), (2, [(2, 5)], None)],
            positions=[(0, 2), (1, 2)],
        )
        self.assertEqual(support(op), [15, 10])
        f = SimpleNamespace(
            opening=op,
            origins=[(0, 2), (1, 2)],
            impacts=[((1, 2),), ((1, 2),)],
            trials=[[A, X], [A, X]],
            messages=[(A, X), (A, X)],
        )
        plan = decide(f, Choice((0, 1), 2, 0, 0), (1,))
        self.assertEqual(plan.sizes, (2, 1, 1, 1))
        self.assertEqual(plan.picks["previous_full"], 1)
        f.origins = [(0, 2), (0, 2)]
        f.trials[1] = [B, X]
        f.messages[1] = (B, X)
        self.assertEqual(decide(f, Choice((0, 1), 1, 0, 0), (0, 1)).sizes, (1, 1, 2, 2))
        # Two classes in each column, with different members.
        f.opening.rank = (0, 1, 2, 3)
        f.opening.positions *= 2
        f.opening.positions.sort()
        f.trials, f.messages = f.trials * 2, f.messages * 2
        f.origins, f.impacts = [0, 0, 1, 1], [1, 0, 1, 0]
        plan = decide(f, Choice(f.opening.rank, 2, 0, 0), f.opening.rank)
        self.assertEqual(plan.sizes, (2, 2, 2, 2))
        self.assertEqual(
            plan.contrasts, dict(origin=True, impact=False, predicted_messages=False)
        )
        empty = decide(f, Choice((), 0, 0, 0), ())
        self.assertEqual(empty.sizes, (0, 0, 0, 0))
        self.assertEqual(set(empty.picks.values()), {0})


if __name__ == "__main__":
    unittest.main()
