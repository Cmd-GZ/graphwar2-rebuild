#!/usr/bin/env python3
import json
from collections import Counter
from pathlib import Path
import tempfile
import unittest

import replay_queue_trace as tr


def shot(owner, x, y, at):
    return [
        (94, "FunctionActive", {"active_tick": 160, "owner_id": owner}),
        (94, "EffectInfo", dict(effect_type="ExplosionEffect", pos_x=x, pos_y=y, start_tick=at)),
    ]


def hit(x, y):
    return dict(pos_x=x, pos_y=y, radius=0.5)


def fixture():
    row = dict(
        owners=[22, 18],
        diffs=[
            dict(
                path="EffectInfo.pos_x", kind="EffectInfo", observed="1", ours="1.0000000000000002"
            )
        ],
        obs_destroy=[[3, 4], [3, 4], [1, 2]],
    )
    holes = [(tr.hc.pair((1.0000000000000002, 2)), 180), (tr.hc.pair((3, 4)), 170)]
    death = dict(pos_x=5, pos_y=6, start_tick=175, effect_type="DeathEffect")
    window = [
        (70, "GameStateInfo", {}),
        (94, "EffectInfo", death),
        *shot(22, 1, 2, 181),
        *shot(18, 3, 4, 170),
        (95, "GameStateInfo", {}),
    ]
    tail = [
        (170, "DestroyObstacle", hit(3, 4)),
        (175, "LifeInfo", dict(entity_id=25, alive=False)),
        (176, "LifeInfo", dict(entity_id=25, alive=False)),
        (176, "DestroyObstacle", hit(3, 4)),
        (180, "DestroyObstacle", hit(1, 2)),
    ]
    return (row, [[25, 175]], holes), window, tail, {25: tr.rr.point(death)}


class TestQueueTrace(unittest.TestCase):
    def test_trace_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            body = b'["42",0,130,[]]\n'
            for name, axis in tr.br.AXES.items():
                paths.append(Path(tmp) / name)
                paths[-1].write_bytes(json.dumps(axis).encode() + b"\n" + body)
            self.assertEqual(tr.trace_rows(paths), body)
            a, b, c = paths
            for bad in ([b, a, c], [a, a, c], [a, b]):
                with self.assertRaises(ValueError):
                    tr.trace_rows(bad)
            c.write_bytes(c.read_bytes() + body)
            with self.assertRaises(ValueError):
                tr.trace_rows(paths)

    def test_packet_types_order_and_precision(self):
        d = '{"LifeQueuedDeath":{"entity_id":6,"tick":232}}'
        h = '{"QueueDestroyObstacle":{"pos_x":-0,"pos_y":2,"tick":9,"radius":0.5}}'
        self.assertEqual(tr.unpack([d, h]), ([[6, 232]], [(tr.hc.pair((-0.0, 2)), 9)]))
        cases = [
            [h, d],
            [d.replace("6", "true")],
            [d.replace("232", "4294967296")],
            [h.replace("0.5", "0.25")],
            [h.replace("pos_x", "pos_y")],
            [h.replace("Obstacle", "Other")],
            [h.replace("-0", "1e3000")],
        ]
        for messages in cases:
            with self.assertRaises(ValueError):
                tr.unpack(messages)

    def test_relative_delivery_and_crossed_order(self):
        counts = Counter()
        detail = tr.compare(("42", 0), *fixture(), False, counts)
        self.assertEqual(detail[2], 100)  # A - 60, independent of the 70 and 95 envelopes.
        self.assertEqual(detail[-1][0][2], [75, 76])
        self.assertEqual(detail[-1][2][2], [70, 76])
        self.assertEqual(counts["first_deliveries"], 3)
        self.assertEqual(counts["hole_order_changed"], 1)
        self.assertEqual(counts["hole_before_explosion"], 1)
        self.assertEqual(counts["hole_mismatch"], 1)

    def test_swap_drop_repeat_and_clock(self):
        for label in ("swap", "drop", "extra", "clock", "point", "life", "target", "ambiguous"):
            (row, deaths, holes), window, tail, positions = fixture()
            if label == "swap":
                holes.reverse()
            elif label == "drop":
                holes.pop(0)
            elif label == "extra":
                holes.append(holes[-1])
            elif label == "clock":
                holes[0] = (holes[0][0], 181)
            elif label == "point":
                holes[0] = (tr.hc.pair((1, 2)), 180)
            elif label == "life":
                deaths.clear()
            elif label == "target":
                deaths[0][0] += 1
            else:
                window[2][2]["active_tick"] += 1
            with self.subTest(label=label), self.assertRaises(ValueError):
                tr.compare(
                    ("42", 0), (row, deaths, holes), window, tail, positions, False, Counter()
                )

    def test_cut_and_wrapped_origin(self):
        row = dict(owners=[18], diffs=[], obs_destroy=[])
        batch = row, [], [(tr.hc.pair((3, 4)), 28)]
        window = shot(18, 3, 4, 29)
        window[0][2]["active_tick"] = 20
        tail = [(27, "TurnCountInfo", {})]
        counts = Counter()
        result = tr.compare(("42", 0), batch, window, tail, {}, True, counts)
        self.assertEqual(result[2], 2**32 - 40)
        self.assertEqual(result[-1][0][1], 68)
        self.assertEqual(counts["hole_cut"], 1)
        for closing, final in (
            (tail, False),
            ([(28, "TurnCountInfo", {})], True),
            ([(27, "GameStateInfo", {})], True),
        ):
            with self.assertRaises(ValueError):
                tr.compare(("42", 0), batch, window, closing, {}, final, Counter())


if __name__ == "__main__":
    unittest.main()
