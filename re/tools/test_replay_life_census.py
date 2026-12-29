"""Synthetic inputs for the LifeInfo census. No local recordings required."""

from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

import replay_life_census as c


def life(tick, who=4, alive=False):
    return tick, "LifeInfo", dict(entity_id=who, alive=alive)


def state(tick, name):
    return tick, "GameStateInfo", dict(game_state=name)


def hole(tick, x=0.0):
    return tick, "DestroyObstacle", dict(pos_x=x, pos_y=2.0, radius=0.75)


def example(name="a", batch=0, ok=True):
    # A setup snapshot can report death before an actual life starts.
    events = [
        state(0, "Setup"),
        life(1),
        life(2),
        life(3, alive=True),
        (3, "ClearObstacles", {}),
        (3, "TurnCountInfo", dict(turn_count=0)),
        (4, "PosInfo", dict(entity_id=4, pos_x=-0.0, pos_y=2.0)),
        state(5, c.CALC),
        (6, "FunctionPoints", dict(owner_id=99)),
        (6, "EffectInfo", dict(effect_type="DeathEffect", start_tick=10, pos_x=-0.0, pos_y=2.0)),
        state(7, c.EXEC),
        life(10),
        life(10),
        state(14, "EndingGame"),
    ]
    row = dict(
        tick=5,
        owners=[99],
        shots=1,
        content_ok=ok,
        killed=[4],
        obs_deaths=[4],
        queued_deaths=[[4, 10]],
    )
    return events, {k: {(name, batch): deepcopy(row)} for k in c.AXES}


class LifeCensusTest(unittest.TestCase):
    def setUp(self):
        self.counts = defaultdict(Counter)

    def test_reactivation_and_namespaces(self):
        for name in ("a", "b"):
            events, axes = example(name, ok=name == "a")
            self.assertEqual(c.scan(name, events, axes, self.counts), {4})
        self.assertEqual(self.counts["before"]["shared_ids"], 2)
        self.assertEqual(self.counts["before"]["rows"], 4)
        self.assertEqual(self.counts["lag"], {"0": 2})
        self.assertEqual(self.counts["hit"]["same"], 1)
        self.assertEqual(self.counts["miss"]["same"], 1)

    def test_empty_window_uses_its_index(self):
        events, axes = example(batch=1)
        events[7:7] = [state(4, c.CALC), state(4, c.EXEC)]
        c.scan("a", events, axes, self.counts)
        self.assertEqual(self.counts["corpus"]["empty"], 1)
        with self.assertRaisesRegex(ValueError, "axis row"):
            c.scan("a", events, example()[1], self.counts)

    def test_borrowing_another_axis_or_suppressing_deaths(self):
        for key, value in [
            ("queued_deaths", [[4, 9]]),
            ("queued_deaths", [[4, 10], [4, 10]]),
            ("obs_deaths", []),
            ("content_ok", False),
            ("owners", [88]),
        ]:
            events, axes = example()
            axes["batch"]["a", 0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                c.scan("a", events, axes, self.counts)

    def test_extra_shot_is_not_an_extra_notice(self):
        events, axes = example()
        axes["batch_conv"]["a", 0]["killed"].append(4)
        del events[-2]
        c.scan("a", events, axes, self.counts)
        self.assertEqual(self.counts["batch_conv"]["extra_hits"], 1)
        self.assertEqual(self.counts["batch_conv"]["also_repeat_keys"], 0)
        self.assertEqual(self.counts["hit"]["repeat_windows"], 0)

    def test_reject_restart_early_and_multiple_repeats(self):
        for suffix in [
            [state(13, "Setup")],
            [life(12)],
            [life(13, alive=True)],
            [(12, "ClearObstacles", {})],
            [(12, "TurnCountInfo", dict(turn_count=0))],
        ]:
            events, axes = example()
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                c.scan("a", events[:-1] + suffix, axes, self.counts)
        events, axes = example()
        events[-3] = life(9)
        with self.assertRaisesRegex(ValueError, "off schedule"):
            c.scan("a", events, axes, self.counts)

    def test_truncated_and_removed_are_separate(self):
        for reason, tail in (("cutoff", []), ("removed", [(8, "EntityRemoved", {"entity_id": 4})])):
            events, axes = example()
            for table in axes.values():
                table["a", 0]["obs_deaths"] = []
            c.scan("a", events[:-3] + tail, axes, self.counts)
            self.assertEqual(self.counts["corpus"][reason], 1)
        with self.assertRaisesRegex(ValueError, "missing death"):
            c.scan("a", events[:-3] + [state(11, "EndingGame")], axes, self.counts)

    def test_exact_signed_zero_and_ambiguity(self):
        effect = example()[0][9]
        minus = struct.pack("<dd", -0.0, 2.0)
        for pos in [{4: struct.pack("<dd", 0.0, 2.0)}, {4: minus, 5: minus}]:
            with self.assertRaises(ValueError):
                c.schedule([effect], pos)
        self.assertEqual(c.schedule([effect], {4: minus}), {4: 10})

    def test_alternation_is_counted_once(self):
        events = [life(1), life(5, 5), life(5), life(5, 5)]
        self.assertEqual(c.pattern({4: [0, 2], 5: [1, 3]}, events, self.counts), {"same", "late"})
        self.assertEqual(self.counts["interleavings"], {"ABAB 0,4,4,4": 1})
        self.assertEqual(self.counts["intervening"], {"LifeInfo": 2})
        self.assertEqual(self.counts["tick_groups"], {"A 1": 1, "ABA 122": 1})

    def test_holes_on_either_side(self):
        c.pattern({4: [0, 2]}, [life(0), hole(1), life(2), hole(2)], self.counts)
        c.pattern({4: [1, 3]}, [hole(0), life(1), hole(3), life(3)], self.counts)
        self.assertEqual(self.counts["interleavings"], {"AHAH 0,1,2,2": 1, "HAHA -1,0,2,2": 1})
        with self.assertRaisesRegex(ValueError, "ambiguous hole"):
            c.pattern({4: [0, 2]}, [life(2), hole(4), life(5), hole(5, x=-0.0)], self.counts)

    def test_axis_fingerprint_and_uniqueness(self):
        with TemporaryDirectory() as directory:
            paths = [Path(directory) / label for label in c.AXES]
            row = b'{"file":"a","batch":0}\n'
            for path in paths:
                path.write_bytes(row)
            gold = dict.fromkeys(c.AXES, sha256(row).hexdigest())
            self.assertEqual(list(c.axes(paths, gold)), list(c.AXES))
            with self.assertRaisesRegex(ValueError, "separate outputs"):
                c.axes([paths[0], paths[0], paths[2]], gold)
            paths[1].write_bytes(row * 2)
            with self.assertRaisesRegex(ValueError, "batch: changed dump"):
                c.axes(paths, gold)
            gold["batch"] = sha256(row * 2).hexdigest()
            with self.assertRaisesRegex(ValueError, "duplicate axis row"):
                c.axes(paths, gold)


if __name__ == "__main__":
    unittest.main()
