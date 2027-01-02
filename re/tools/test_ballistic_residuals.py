"""Small counterexamples for the C-13 score join. No recorded inputs."""

import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import ballistic_residuals as b

NAME = "1783000000"
SKIP = "1783000010"
X = "FunctionPoints.end_x"
YES = [True] * 4
NO = [False] * 4


def record(j, match):
    return dict(
        file=NAME,
        batch=j,
        tick=7,
        owners=[41],
        shots=1,
        content_ok=match,
        order_ok=match,
        counter_ok=True,
        kind_seq_ok=True,
        invalid=0,
        missing=0,
        extra=0,
        collapsed=0,
        diffs=[] if match else [dict(path=X)],
    )


def issues():
    return [
        dict(file=SKIP, error="没有结算批"),
        dict(file="MANIFEST.tsv", error="第 1 行: json: invalid"),
        dict(file="SHA256SUMS", error="第 1 行: json: invalid"),
    ]


def sample():
    one, two = (NAME, 0), (NAME, 2)
    raw = {one: {X}, two: set()}
    e = dict(file=NAME, batch=[0, 2], shots=2, variants=2, counts=[[1, 1], [1, 1]], joint=[1, 1])
    trials = {one: ([YES, NO], 0, 1), two: ([YES, NO], 1, 1)}
    return [Path(NAME)], raw, [e], trials


class TestResiduals(unittest.TestCase):
    def test_export_private_verdicts(self):
        trials = sample()[-1]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "votes.jsonl"
            b.write_verdicts(path, trials)
            expected = b"".join(b.ph.line([k, v]) for k, v in trials.items())
            self.assertEqual(path.read_bytes(), expected)
            if sys.platform.startswith("linux"):
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            with self.assertRaises(FileExistsError):
                b.write_verdicts(path, {})
            self.assertEqual(path.read_bytes(), expected)

    def test_export_requires_a_verified_run(self):
        cmd = [sys.executable, "-B", b.__file__, "--bins", "absent", "--libm231", "absent"]
        run = subprocess.run(cmd + ["--variant-output", "unused"], capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("--variant-output requires --check", run.stderr)

    def test_metadata_and_input_order(self):
        required = {(NAME, 0): (7, [41]), (NAME, 2): (7, [41])}
        rows = [record(0, False), record(2, True), *issues()]
        self.assertEqual(b.read_axis(rows, required, {SKIP}), sample()[1])
        for corrupt in [
            rows[:-1],
            rows[1:],
            [rows[1], rows[0], *rows[2:]],
            rows + [rows[0]],
            rows + [rows[-1]],
            [*rows[:2], *rows[3:]],
        ]:
            with self.subTest(corrupt=corrupt), self.assertRaises(ValueError):
                b.read_axis(corrupt, required, {SKIP})
        for key, value in [
            ("batch", False),
            ("tick", 8),
            ("shots", True),
            ("owners", [42]),
            ("counter_ok", 0),
            ("invalid", 1),
            ("content_ok", True),
            ("diffs", []),
            ("diffs", [dict(path="EffectInfo.tick")]),
        ]:
            with self.subTest(field=key), self.assertRaises(ValueError):
                b.read_axis([{**rows[0], key: value}, *rows[1:]], required, {SKIP})

    def test_do_not_change_the_trial_number_between_windows(self):
        a, batch = [YES, NO], [NO, YES]
        self.assertFalse(any(b.joint_counts([a, batch]).values()))
        for matrix in [[], [[]], [a, [YES]], [[[1] * 4]], [[[True, False, True]]]]:
            with self.subTest(matrix=matrix), self.assertRaises(ValueError):
                b.joint_counts(matrix)

    def test_do_not_change_environment_between_windows(self):
        left = [[True, False, True, False]]
        right = [[False, True, False, True]]
        self.assertFalse(any(b.joint_counts([left, right]).values()))
        self.assertEqual(
            b.joint_counts([left, left]),
            dict(host_host=1, host_steam=1, steam_host=0, steam_steam=0),
        )

    def test_keep_losses_and_gains_separate(self):
        result = b.summarize(*sample())
        self.assertEqual(result["raw_to_history_forced"], dict(miss_hit=1, hit_miss=1))
        self.assertEqual(result["raw_miss_by_host_opening"], dict(some=1))

    def test_refuse_deleted_keys_malformed_counts_and_dead_intersection(self):
        values = sample()
        for field, value in [
            ("counts", [[1, 1]]),
            ("joint", [0, 0]),
            ("joint", [True, True]),
            ("batch", [2, 0]),
            ("variants", 1),
            ("shots", 1),
            ("file", SKIP),
        ]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                bad = deepcopy(values)
                bad[2][0][field] = value
                b.summarize(*bad)
        files, raw, env, trials = values
        with self.assertRaises(ValueError):
            b.summarize(files, raw, env, dict(list(trials.items())[:1]))
        env[0]["joint"] = [0, 0]
        trials[NAME, 2] = ([NO, YES], 1, 1)
        with self.assertRaisesRegex(ValueError, "cannot be combined"):
            b.summarize(files, raw, env, trials)

    def test_refuse_optimized_python_before_loading_evidence(self):
        cmd = [sys.executable, "-O", "-B", b.__file__, "--bins", "missing", "--libm231", "missing"]
        run = subprocess.run(cmd, capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("assertions", run.stderr)

    def test_counter_diag_validation_in_read_axis(self):
        required = {(NAME, 0): (7, [41]), (NAME, 2): (7, [41])}
        good_side = dict(
            effect_slots=2,
            readable_count=2,
            valid_adjacent_pairs=1,
            contiguous_pairs=1,
            skip_count=0,
            skips=[],
            non_monotonic_count=0,
            non_monotonic_pairs=[],
            gap_skips=[],
            gap_non_monotonic=[],
            unreadable_fields=0,
            unreadable_indices=[],
        )
        rows = [
            {**record(0, False), "counter_diag": {"ours": good_side, "observed": good_side}},
            {**record(2, True), "counter_diag": {"ours": good_side, "observed": good_side}},
            *issues(),
        ]
        self.assertEqual(b.read_axis(rows, required, {SKIP}), sample()[1])
        bad_unreadable = {
            **good_side,
            "effect_slots": 3,
            "readable_count": 2,
            "valid_adjacent_pairs": 0,
            "contiguous_pairs": 0,
            "gap_skips": [[10, 13]],
            "unreadable_fields": 1,
            "unreadable_indices": [1],
        }
        with self.assertRaises(ValueError):
            b.read_axis(
                [{**rows[0], "counter_diag": {"ours": good_side, "observed": bad_unreadable}}, *rows[1:]],
                required,
                {SKIP},
            )


if __name__ == "__main__":
    unittest.main()
