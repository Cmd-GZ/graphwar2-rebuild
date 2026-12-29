"""Integrity controls for C-34 counters and selftest completion, without a debugger."""

import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from audio_mix_scene import check_cleanup, read_counts, read_selftest, replay_text, run_scene
from godot_audio_watch import HZ16, HZ44, ONE, route, stopped


def sample(**changes):
    stats = dict(matched=4, pending=0, set=1, skip_enter=3, skip_step=3, stored_matched=4)
    if type(changes.get("other")) is int and changes["other"] > 0:
        stats["mode0_other"] = changes["other"]
    stats.update(changes)
    stats.setdefault("stops", 3 * (stats["matched"] + stats.get("other", 0)) + 7)
    return "MIX " + json.dumps(stats) + "\n"


REPORT = """@@SELFTEST_GROUP one checks=1 fails=0 skips=0 total=1
@@SELFTEST_GROUP two checks=2 fails=0 skips=0 total=3
@@SELFTEST_COVERAGE groups=2 checks=3 expected=3 missing=0(claimed 0 / degraded 0 / silent 0)
SELFTEST 3 passed, 0 failed
@@SELFTEST_DONE code=0
"""


class MixCounts(unittest.TestCase):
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
