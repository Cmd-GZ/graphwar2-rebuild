"""Controls for the raw-window reader. No originals or personal recordings."""

import unittest

from replay_window_edges import ASH, C, E, FIRE, S, X, classify, windows


def ev(kind, tick=7, **data):
    return tick, kind, data


def phase(name):
    return ev("GameStateInfo", game_state=name)


def opening(*roster, due=8):
    return [
        ev("TurnCountInfo"),
        ev("EndOfTurnInfo", end_of_turn_tick=due, time_mode="Timer1m"),
        *(ev("TurnInfo", soldier_id=sid) for sid in roster),
    ]


def shot(*owners):
    return [ev(kind, owner_id=sid) for sid in owners for kind in ("FunctionInfo", "FunctionPoints")]


def fire(sid):
    return ev(FIRE, soldier_id=sid)


def ash(sid):
    return ev(ASH, entity_id=sid, effect_type="AshEffect")


def classify_one(seq):
    (span,) = windows(seq)
    return classify(seq, *span)


class RawWindows(unittest.TestCase):
    def test_state_edges(self):
        for bad in (
            [phase(C)],
            [phase(X)],
            [*opening(1), phase(C), phase(C)],
            [*opening(1), phase(C), ev("TurnCountInfo")],
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                list(windows(bad))

    def test_cut(self):
        seq = [*opening(1), fire(1), phase(C), *shot(1), phase(S)]
        self.assertEqual(classify_one(seq)[0], "cut")
        for bad in (seq[:-1], [*seq, ev("FunctionActive", owner_id=1)], [*seq, phase(X)]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                classify_one(bad)

    def test_empty(self):
        seq = [
            *opening(1),
            ev("EntityRemoved", entity_id=1),
            phase(C),
            phase(X),
            ev("TurnCountInfo"),
            phase(E),
        ]
        self.assertEqual(classify_one(seq)[0], "empty")
        for i, replacement in (
            (3, ev("EntityRemoved", entity_id=2)),
            (3, ev("EntityRemoved", tick=6, entity_id=1)),
            (-1, phase(X)),
            (-1, (8, *phase(E)[1:])),
        ):
            with self.subTest(i=i), self.assertRaises(ValueError):
                bad = seq.copy()
                bad[i] = replacement
                classify_one(bad)

    def test_pending(self):
        seq = [
            *opening(2, 1, due=7),
            phase(C),
            fire(2),
            fire(1),
            *shot(2, 1),
            phase(S),
            ev("FunctionActive", owner_id=2),
            ev("FunctionActive", owner_id=1),
            phase(X),
        ]
        self.assertEqual(classify_one(seq)[0], "pending")
        for bad in (
            [*opening(2, 1), *seq[4:]],
            [*seq[:5], fire(1), fire(2), *seq[7:]],
            [*seq[:5], ev(FIRE, tick=8, soldier_id=2), *seq[6:]],
            [*seq[:5], *seq[6:]],
            [*seq[:5], ev("Other"), *seq[5:]],
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                classify_one(bad)

    def test_retired(self):
        seq = [
            *opening(2, 1),
            fire(2),
            ev("EntityRemoved", entity_id=2),
            fire(1),
            phase(C),
            *shot(1),
            phase(S),
            ev("FunctionActive", owner_id=1),
            phase(X),
        ]
        self.assertEqual(classify_one(seq)[-1], 1)
        seq[4], seq[5] = seq[5], seq[4]
        with self.assertRaisesRegex(ValueError, "submitted after removal"):
            classify_one(seq)

    def test_ash(self):
        head = [
            *opening(1),
            fire(1),
            *(ev("SkinGraphicsInfo", entity_id=i, graphics_str="bot_1") for i in (1, 2)),
            phase(C),
            *shot(1),
        ]
        tail = [ev("FunctionActive", owner_id=1), phase(X)]
        ab = [ash(1), ash(2)]
        self.assertEqual(classify_one([*head, phase(S), *ab, *ab, *tail])[0], "ash")
        for effects in (
            [phase(S), *ab, *ab[::-1]],
            [phase(S), *ab],
            [*ab, phase(S), *ab],
            [phase(S), *ab, ev("Other"), *ab],
            [*ab, *ab, phase(S)],
        ):
            with self.subTest(effects=effects), self.assertRaises(ValueError):
                classify_one([*head, *effects, *tail])


if __name__ == "__main__":
    unittest.main()
