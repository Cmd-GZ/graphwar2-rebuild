"""Schedule order, cut-aware centers, and separate wire and decoded projections."""

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import replay_joint_schedule as joint
from replay_schedule_codec import WireCodec

ALL = [True] * 4
NONE = [False] * 4


def mixed():
    details = [
        [["life", 11], 62, [62]],
        [["life", 12], 62, [62]],
        [["hole", 0], 70, [], None, [1, 2], [3, 4]],
    ]
    pair = [[[11, 62], [12, 62]], [[0, 70, [1, 4], [3, 4]]]]
    return details, pair


class TestSchedule(unittest.TestCase):
    def test_fixed_candidate(self):
        for grids in (
            [[ALL, NONE], [NONE, ALL]],
            [[[True, False, False, False]], [[False, True, False, False]]],
        ):
            with self.assertRaisesRegex(ValueError, "consistent"):
                joint.survivors(grids)
        self.assertEqual(
            joint.survivors([[ALL], [[True, False, False, False]]]), [(0, 0)]
        )

    def test_cut_and_queue_order(self):
        details, pair = mixed()
        stats = Counter()
        entries = joint.bind(80, pair, details, stats)
        self.assertEqual([s.due for s, _ in entries], [142, 142, 150])
        self.assertEqual([r for _, r in entries], [None, None, (1, 4)])
        self.assertEqual(entries[-1][0].key, (3, 4))
        self.assertEqual(entries[-1][0].times, ())
        self.assertEqual(stats["room_vs_decoded"], 1)
        self.assertEqual(stats["room_vs_decoded_visible"], 0)
        self.assertEqual(stats["hole_after_cut"], 1)
        # A matching key and an invisible hole do not excuse a flipped bit.
        wrong = deepcopy(pair)
        wrong[1][0][3][0] ^= 1
        with self.assertRaisesRegex(ValueError, "decoded center"):
            joint.bind(80, wrong, details, Counter())

    def test_check_losers_and_all_survivors(self):
        details, pair = mixed()
        for change in ("tied", "life", "slot", "due", "missing", "raw", "decoded"):
            with self.subTest(change=change):
                other = deepcopy(pair)
                if change == "tied":
                    other[0].reverse()
                elif change == "life":
                    other[0][0][1] += 1
                elif change == "slot":
                    other[1][0][0] += 1
                elif change == "due":
                    other[1][0][1] += 1
                elif change == "missing":
                    other[1].pop()
                else:
                    other[1][0][2 if change == "raw" else 3][0] ^= 1
                table = [[pair, pair, other, pair]]
                if change in ("raw", "decoded"):
                    with self.assertRaisesRegex(ValueError, "surviving"):
                        joint.select(table, [ALL], [(0, 0), (0, 2)], details)
                    self.assertEqual(
                        joint.select(table, [ALL], [(0, 0)], details), (pair, 1)
                    )
                else:
                    with self.assertRaisesRegex(ValueError, "relative tick"):
                        joint.select(table, [ALL], [(0, 0)], details)


def wire(event):
    raw = json.dumps(event, separators=(",", ":")).encode()
    return len(raw).to_bytes(2, "big") + raw


class TestScheduleFrames(unittest.TestCase):
    def test_life_frames_are_typed_and_required(self):
        s = joint.model.Slot("L", 8, 61, (61,))
        q = {"LifeQueuedDeath": {"entity_id": 8, "tick": 61}}
        d = {"LifeInfo": {"entity_id": 8, "alive": False}}
        data = [[list(wire(x)), x] for x in (q, d)]
        with patch.object(joint.br, "call", return_value=[data]):
            codec = WireCodec(Path("fixture"), [(s, None)])
        codec.check_remote(wire(q) + wire(d), [q, d])
        with self.assertRaises(AssertionError):
            codec.check_remote(wire(d), [{"LifeInfo": {"entity_id": 8, "alive": 0}}])
        with self.assertRaises(AssertionError):
            codec.check_remote(wire(d), [])
        bad = deepcopy(data)
        bad[0][0][1] += 1
        with (
            patch.object(joint.br, "call", return_value=[bad]),
            self.assertRaises(AssertionError),
        ):
            WireCodec(Path("fixture"), [(s, None)])

    def test_equal_numbers_with_wrong_field_types(self):
        for s, raw, events in (
            (
                joint.model.Slot("L", 8, 61, (61,)),
                None,
                [
                    {"LifeQueuedDeath": {"entity_id": 8, "tick": 61}},
                    {"LifeInfo": {"entity_id": 8, "alive": False}},
                ],
            ),
            (
                joint.model.Slot("O", (0, 0), 61, (61,)),
                (0, 0),
                [
                    {
                        "QueueDestroyObstacle": dict(
                            pos_x=0.0, pos_y=0.0, radius=0.5, tick=61
                        )
                    },
                    {"DestroyObstacle": dict(pos_x=0.0, pos_y=0.0, radius=0.5)},
                ],
            ),
        ):
            data = [[list(wire(e)), e] for e in events]
            with patch.object(joint.br, "call", return_value=[data]):
                codec = WireCodec(Path("fixture"), [(s, raw)])
            for i, event in enumerate(events):
                ((tag, fields),) = event.items()
                for k in fields.keys() - {"radius"}:
                    wrong = deepcopy(event)
                    if k == "alive":
                        wrong[tag][k] = 0
                    elif k.startswith("pos_"):
                        wrong[tag][k] = False
                    else:
                        wrong[tag][k] = float(fields[k])
                    with (
                        self.subTest(tag=tag, field=k),
                        self.assertRaises(AssertionError),
                    ):
                        codec.check_remote(wire(event), [wrong])
                    for j, value in enumerate((list(wire(wrong)), wrong)):
                        bad = deepcopy(data)
                        bad[i][j] = value
                        with (
                            self.subTest(tag=tag, field=k, projection=j),
                            patch.object(joint.br, "call", return_value=[bad]),
                            self.assertRaises(AssertionError),
                        ):
                            WireCodec(Path("fixture"), [(s, raw)])

    def test_changed_last_bit_and_signed_zero(self):
        raw, decoded, entries = [], [], []
        for k in ("QueueDestroyObstacle", "DestroyObstacle"):
            fields = dict(pos_x=-0.0, pos_y=2.0, radius=0.5)
            if k.startswith("Queue"):
                fields.update(tick=71)
            raw.append({k: fields})
            decoded.append({k: dict(fields, pos_y=2.0000000000000004)})
            entries.append([list(wire(raw[-1])), decoded[-1]])
        key = joint.hr.hc.xy(decoded[1]["DestroyObstacle"])
        original = joint.hr.hc.xy(raw[1]["DestroyObstacle"])
        s = joint.model.Slot("O", key, 71, (71,))
        with patch.object(joint.br, "call", return_value=[entries]) as call:
            codec = WireCodec(Path("fixture"), [(s, original)])
        call.assert_called_once_with(
            Path("fixture"), "--frames", [{"O": [*original, 71]}], None
        )
        self.assertEqual(codec.packet(s, True), wire(raw[0]))
        payload = codec.packet(s, True) + codec.packet(s, False)
        codec.check_remote(payload, decoded)
        flipped = deepcopy(decoded)
        flipped[0]["QueueDestroyObstacle"]["pos_x"] = 0.0
        for wrong in (raw, flipped, decoded[::-1], decoded[:1], decoded * 2):
            with self.assertRaises(AssertionError):
                codec.check_remote(payload, wrong)
        with self.assertRaises(AssertionError):
            codec.check_remote(payload[:-1], decoded)


if __name__ == "__main__":
    unittest.main()
