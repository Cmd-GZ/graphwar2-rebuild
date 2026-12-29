"""Integrity controls for C-34 counters and selftest completion, without a debugger."""

import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from audio_mix_scene import check_cleanup, read_counts, read_selftest, replay_text, run_scene
from godot_audio_watch import (
    ENTER, STEP, HIGH, HZ16, HZ44, ONE, category, route, skip_arithmetic, special, stopped,
)


def sample(**changes):
    stats = dict(matched=4, pending=0, set=1, skip_enter=3, skip_step=3, stored_matched=4)
    if type(changes.get("other")) is int and changes["other"] > 0:
        stats["mode0_other"] = changes["other"]
    stats.update(changes)
    for group, source in (("matched", "stored"), ("other", "mode0")):
        output = stats.get("output_" + group, 0)
        zero = stats.get("zero_rate_" + group, 0)
        small = stats.get("zero_" + group, 0) - zero
        custom = stats.get(source + "_" + group, 0) - output - zero - small
        for name, count in (("output", output), ("zero", zero), ("small", small), ("custom", custom)):
            if count:
                stats.setdefault(f"pair_{group}_{source}_{name}", count)
    for source in ("mode1", "changed"):
        if n := stats.get(source + "_matched"):
            stats.setdefault(f"pair_matched_{source}_custom", n)
    stats.setdefault("stops", 3 * (stats["matched"] + stats.get("other", 0)) + 7)
    return "MIX " + json.dumps(stats) + "\n"


REPORT = """@@SELFTEST_GROUP one checks=1 fails=0 skips=0 total=1
@@SELFTEST_GROUP two checks=2 fails=0 skips=0 total=3
@@SELFTEST_COVERAGE groups=2 checks=3 expected=3 missing=0(claimed 0 / degraded 0 / silent 0)
SELFTEST 3 passed, 0 failed
@@SELFTEST_DONE code=0
"""


class MixCounts(unittest.TestCase):
    def test_filter_only_unrelated_playbacks(self):
        key = (3, 11, 9)
        others = {(4, 11, 9), (3, 12, 9), (3, 11, 10)}
        for pc, before, after in ((ENTER, {key}, set()), (STEP, set(), {key})):
            self.assertTrue(skip_arithmetic(pc, key, False, others, set()))
            with self.assertRaises(RuntimeError):
                skip_arithmetic(pc, key, True, others, set())
            for tagged in (True, False):
                self.assertFalse(skip_arithmetic(pc, key, tagged, before, after))
                with self.assertRaises(RuntimeError):
                    skip_arithmetic(pc, key, tagged, after, before)
                with self.assertRaises(RuntimeError):
                    skip_arithmetic(pc, key, tagged, {key}, {key})
        with self.assertRaises(RuntimeError):
            skip_arithmetic(0, key, False, set(), set())

    def test_stopped_conversion_inputs_survive_the_child_summary(self):
        args = HZ16, False, 0x7FC01234, ONE, ONE, HZ44, 2, 0x7FC01234
        report = stopped("oversized", 1 << 63, args, 0x9C2000)
        self.assertEqual(report, (
            "MIX stopped oversized step=8000000000000000 tag=0 rate=7fc01234 "
            "pitch=3f800000 speed=3f800000 out=472c4400 cfg=467a0000 mode=00000002 stored=7fc01234 rem=1c2000"
        ))
        for rc in (0, 255):
            proc = subprocess.CompletedProcess([], rc, REPORT + report + "\n")
            with patch("audio_mix_scene.subprocess.run", return_value=proc), self.assertRaises(RuntimeError) as err:
                run_scene(Path("child"), [], [], {}, 1)
            self.assertIn(report, str(err.exception))

    def test_unretained_counts_and_hold_control(self):
        for options in ({"zero_other": 1}, {"output_other": 1}, {}):
            log = sample(other=1, **options)
            self.assertEqual(read_counts(log, False)["other"], 1)
            with self.assertRaises(ValueError):
                read_counts(log, True)
        self.assertEqual(read_counts(sample(), True)["matched"], 4)

    def test_coincident_pairs_and_blocks_must_match_the_totals(self):
        log = sample(other=1, zero_other=1, block512=5, residue=1)
        self.assertEqual(read_counts(log, False)["pair_other_mode0_small"], 1)
        for bad in (
            log.replace("mode0_small", "mode1_small"),
            log.replace("mode0_small", "mode0_zero"),
            log.replace("mode0_small", "mode0_output"),
            log.replace("mode0_small", "mode0_unknown"),
            log.replace('"pair_other_mode0_small": 1', '"pair_other_mode0_small": false'),
            sample(pair_matched_stored_custom=5),
            sample(block512=5), sample(residue=5),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                read_counts(bad, False)

    def test_rate_classes_require_the_corresponding_step(self):
        for rate, result in (
            (0, "zero"), (1 << 31, "zero"),
            (1, "small"), (0xBF2C43FF, "small"),
            (0x5F2C4400, "overflow"), (0x7F800000, "overflow"),
        ):
            self.assertEqual(category(rate, 0), result)
            self.assertIsNone(category(rate, 23777))
        for rate in (0x3F2C4400, 0xBF2C4400, 0x5F2C43FF, 0xDEAC43FF):
            self.assertEqual(special(rate), (None, None))
            self.assertIsNone(category(rate, 0))
        for rate in (0x5EAC4400, 0xDEAC4400, 0xFF800000, 0x7F800001, 0xFFC01234):
            self.assertEqual(special(rate)[1], HIGH)
            self.assertIsNone(category(rate, 0))
            self.assertIsNone(category(rate, HIGH))
        self.assertEqual(category(HZ16, 23777), "custom")
        self.assertEqual(category(HZ44, 65536), "output")
        self.assertIsNone(category(HZ44, 23777))
        self.assertIsNone(category(HZ16, 65536))

    def test_zero_steps_preserve_both_tag_and_zero_rate_observations(self):
        log = sample(other=1, zero_other=1, zero_matched=2, zero_rate_matched=1)
        stats = read_counts(log, False)
        self.assertEqual((stats["zero_matched"], stats["zero_rate_matched"]), (2, 1))
        self.assertEqual(stats["zero_other"], 1)
        self.assertNotIn("zero_rate_other", stats)
        for extra in ({"zero_matched": 1}, {"output_matched": 1}):
            self.assertTrue(read_counts(sample(**extra), False))
            with self.assertRaises(ValueError):
                read_counts(sample(**extra), True)

    def test_route_distinguishes_bits_from_output_mode(self):
        self.assertEqual(route(0, 0, HZ44), "mode0")
        self.assertEqual(route(1, HZ16, HZ16), "mode1")
        self.assertEqual(route(2, 0x7FC01234, 0x7FC01234), "stored")
        self.assertEqual(route(0xFFFFFFFF, 0x80000000, 0), "changed")
        self.assertTrue(read_counts(sample(stored_matched=2, mode1_matched=1, changed_matched=1), False))
        self.assertTrue(read_counts(sample(skip_enter=3, skip_step=1, stops=17), False))
        for log in (
            sample(stops=18), sample(stops=20), sample(skip_enter=4), sample(skip_step=4),
            sample(skip_step=32768, stops=32784), sample(stored_matched=3),
            sample(other=1, changed_other=1), sample(mode0_other=1),
            sample().replace('"skip_step": 3, ', ""),
        ):
            with self.subTest(log=log), self.assertRaises(ValueError):
                read_counts(log, False)

    def test_missing_or_incomplete_capture_fails(self):
        for log in (
            "",
            sample() * 2,
            sample().replace('"pending": 0', '"pending": 3, "pending": 0'),
            "MIX []",
            sample(stops=12),
            sample(matched=0),
            sample(pending=1),
            sample(set=0),
            sample(other=-1),
            sample(other=True),
            sample(unknown=1),
            sample(zero_other=1),
            sample(zero_rate_matched=1),
            sample(zero_rate_other=1, other=1),
            sample(zero_matched=3, output_matched=2),
            sample(other=1, output_other=1, zero_other=1),
            sample() + "MIX stopped before an oversized step",
            "Python Exception\n" + sample(),
        ):
            with self.subTest(log=log), self.assertRaises(ValueError):
                read_counts(log, False)

    def test_cleanup_requires_a_standalone_done(self):
        for held in (False, True):
            prefix = "RETAINED 1\n" if held else ""
            check_cleanup(prefix + "DONE\n", held)
            for bad in ("", "TRACE: DONE\n", "NOT_DONE\n", "DONE\nDONE\n", "DONE\nDONE pending\n"):
                with self.subTest(held=held, bad=bad), self.assertRaises(ValueError):
                    check_cleanup(prefix + bad, held)

    def test_coverage_requires_all_groups_and_successful_exit(self):
        log = REPORT + sample()
        self.assertEqual(read_selftest(log, False)[0]["checks"], 3)
        self.assertEqual(read_selftest(log + "RETAINED 1\n", True)[-1], 1)
        for old, new in (
            ("code=0", "code=1"),
            ("code=0", "code="),
            ("passed, 0", "passed, 1"),
            ("missing=0", "missing=1"),
            ("groups=2", "groups=3"),
            ("expected=3", "expected=4"),
            ("checks=2", "checks=1"),
            ("skips=0", "skips=1"),
            ("fails=0", "fails=1"),
            ("total=1", "total=2"),
            ("GROUP two", "GROUP one"),
            ("SELFTEST_COVERAGE", "ABSENT"),
            ("@@SELFTEST_DONE", "  SKIP failed\n@@SELFTEST_DONE"),
            ("@@SELFTEST_DONE", "ERROR: unexpected\n@@SELFTEST_DONE"),
            ("@@SELFTEST_DONE", "ERROR: Parse JSON failed. Error at line 0: got 'not'\n@@SELFTEST_DONE"),
            ("@@SELFTEST_DONE", "@@SELFTEST_DONE\nthread 'mix' panicked"),
            ("@@SELFTEST_DONE", "Program crashed with signal 11\n@@SELFTEST_DONE"),
        ):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                read_selftest(log.replace(old, new), False)
        for held, marker in ((True, ""), (False, "RETAINED 1\n"), (True, "RETAINED 0\n")):
            with self.assertRaises(ValueError):
                read_selftest(log + marker, held)

    def test_retention_is_confined_to_control_script(self):
        normal = replay_text(False)
        self.assertIn("held_streams.append(n.stream)", replay_text(True))
        self.assertNotIn("held_streams", normal)
        self.assertEqual(replay_text(False), normal)


if __name__ == "__main__":
    unittest.main()
