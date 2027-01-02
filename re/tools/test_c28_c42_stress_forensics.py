#!/usr/bin/env python3
"""Deterministic unit & negative-control tests for c28_c42_stress_forensics.py.

Runs cleanly under `python3 -O -B -m unittest` with zero bare asserts and no
Godot, Frida, or network dependencies.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import c28_c42_stress_forensics as harness  # noqa: E402


class StressForensicsContractTests(unittest.TestCase):
    def test_zero_bare_asserts_and_forbidden_literals(self) -> None:
        forbidden = (
            "/" + "home" + "/" + "CG" + "/",
            "." + "agent" + "-" + "work" + "/",
        )
        for path in (HERE / "c28_c42_stress_forensics.py", Path(__file__).resolve()):
            text = path.read_text(encoding="utf-8")
            tree = ast.parse(text)
            assert_nodes = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Assert)]
            self.assertEqual(assert_nodes, [], f"{path.name} contains bare assert at {assert_nodes}")
            for literal in forbidden:
                self.assertNotIn(literal, text, f"{path.name} contains forbidden literal {literal!r}")

    def test_cli_check_contract_negative_under_dash_O_B(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-O", "-B", str(HERE / "c28_c42_stress_forensics.py"), "--check-contract", "--negative"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout.strip())
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["negative"])
        self.assertGreaterEqual(payload["checks_passed"], 25)

    def test_isolation_mode_and_command_wrapping(self) -> None:
        self.assertEqual(
            harness.resolve_isolation_mode("auto", ifaces=["lo", "eth0"], unshare_ok=True),
            "unshare-net",
        )
        self.assertEqual(
            harness.resolve_isolation_mode("auto", ifaces=["lo"], unshare_ok=False),
            "pre-isolated-loopback-only",
        )
        with self.assertRaises(RuntimeError):
            harness.resolve_isolation_mode("auto", ifaces=["lo", "eth0"], unshare_ok=False)
        with self.assertRaises(RuntimeError):
            harness.resolve_isolation_mode("unshare", ifaces=["lo"], unshare_ok=False)

        wrapped = harness.wrap_isolated_command(["python3", "probe.py"], "unshare-net")
        self.assertEqual(wrapped[:4], ["unshare", "--user", "--map-root-user", "--net"])
        self.assertEqual(wrapped[-2:], ["python3", "probe.py"])

    def test_bot_opening_accept_id_and_pair_mismatch_capture(self) -> None:
        dig = "c" * 64
        out = "\n".join(
            [
                f"1 x hit [230] next soldier 451 reference accept ids [224, 449] reference allocation digest {dig} deaths in replay []",
                "ValueError: case 2: accept ids [[228, 449], [224, 449]], first allocation difference ('a', 'b'), original {'case': 2}, rebuilt {'case': 2}",
            ]
        )
        passed, reasons, parsed = harness.parse_bot_opening_result(
            out, rc=1, timed_out=False, wire_only=False, expected_accept_ids=[228, 449]
        )
        self.assertFalse(passed)
        self.assertTrue(any("accept_ids" in r for r in reasons))
        self.assertIsNotNone(parsed["first_divergence"])
        self.assertEqual(parsed["first_divergence"]["kind"], "pair_mismatch")
        self.assertEqual(parsed["first_divergence"]["case"], 2)

    def test_hashmap_order_strict_main_and_tail_capture(self) -> None:
        out = "\n".join(
            [
                "p1_mid               servers=[server#1=137, server#2=140] searches=[] main_biz=402/402 non_rx=399 gdext=32/32 dev_diag=1",
                "1 scenarios matched hashmap_order_truth.jsonl with 0 conservation gaps and 0 server/search/business diffs",
            ]
        )
        passed, reasons, _ = harness.parse_hashmap_order_result(
            out, rc=0, timed_out=False, expected_scenarios=["p1_mid"], strict_main=True
        )
        self.assertFalse(passed)
        self.assertTrue(any("strict_main" in r for r in reasons))

        crash = "p1_mid mismatch: regex::GroupInfo vs ShotCalculator::seen\nTraceFailure: signal 11 at offset 0x3a10"
        passed, reasons, parsed = harness.parse_hashmap_order_result(
            crash, rc=1, timed_out=False, expected_scenarios=["p1_mid"], strict_main=False
        )
        self.assertFalse(passed)
        self.assertEqual(parsed["missing_scenarios"], ["p1_mid"])
        self.assertGreaterEqual(len(parsed["tail_diagnostics"]), 1)
        self.assertGreaterEqual(len(parsed["signal_or_offset_lines"]), 1)

    def test_audio_frame_missed_root_frame_and_callback_count_rejection(self) -> None:
        bad = "\n".join(
            [
                "flat original ['pop.mp3', 'explosion.mp3', 'humm', 'spark.mp3', 'unpop.mp3']",
                "flat original 23 direct weak callbacks matched to root frames",
                "Timed out installing audio hooks",
            ]
        )
        passed, reasons, parsed = harness.parse_audio_frame_result(
            bad, rc=6, timed_out=False, ui_only=False, negative=True
        )
        self.assertFalse(passed)
        self.assertTrue(parsed["missed_root_frame"])
        self.assertTrue(any("24 direct weak callbacks" in r for r in reasons))

    def test_selftest_watched_polygon_rejection_never_swallowed(self) -> None:
        watch_report = {
            "rc": 0,
            "watched": True,
            "errors": {"count": 2, "first": [{"previous_group_end": "audio", "next_group_end": "level_rules"}]},
            "observed_rejects": {"count": 2, "first": [{"row": 7, "kind": "effect", "actual": [1, 2, 3, 4, 5, 6]}]},
            "coverage": {"groups": 34, "checks": 783, "expected": 783, "missing": 0},
        }
        passed, reasons, parsed = harness.parse_selftest_result(
            "Private files /tmp/example\n",
            rc=0,
            timed_out=False,
            watched=True,
            watch_report=watch_report,
        )
        self.assertFalse(passed)
        self.assertEqual(parsed["polygon_error_count"], 2)
        self.assertTrue(any("rejected triangle" in r for r in reasons))

        # Reject bool masquerading as int in watched report
        bool_report = {
            "rc": False,
            "watched": True,
            "errors": {},
            "observed_rejects": {"count": False},
            "coverage": {"groups": 34, "checks": True, "expected": True, "missing": False},
        }
        passed2, reasons2, _ = harness.parse_selftest_result(
            "Private files /tmp/example\n", rc=0, timed_out=False, watched=True, watch_report=bool_report
        )
        self.assertFalse(passed2)
        self.assertGreaterEqual(len(reasons2), 2)

    def test_report_validator_and_cli_check_report(self) -> None:
        report = harness.summarize_report(
            [
                {
                    "trial_id": "t1",
                    "campaign": "c35_selftest_uninstrumented",
                    "conflicts": ["C-35"],
                    "target_build": "dev-debug",
                    "trial_index": 1,
                    "rc": 0,
                    "timed_out": False,
                    "passed": False,
                    "failure_reasons": ["polygon triangulation error(s) detected: count=1"],
                    "parsed": {"polygon_error_count": 1},
                }
            ],
            {
                "timestamp_utc": "2027-01-02T00:00:00Z",
                "git_head": "HEAD",
                "isolation_mode": "unshare-net",
                "ifaces": ["lo"],
            },
        )
        harness.validate_forensic_report(report, repo_root=harness.REPO_ROOT)

        with tempfile.TemporaryDirectory() as tmp:
            rep_path = Path(tmp) / "rep.json"
            rep_path.write_text(json.dumps(report), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-O", "-B", str(HERE / "c28_c42_stress_forensics.py"), "--check-report", str(rep_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertTrue(json.loads(proc.stdout.strip())["ok"])

            # Mutate to swallow the failure -> must fail validation
            bad = json.loads(json.dumps(report))
            bad["totals"]["failed"] = 0
            bad["totals"]["passed"] = 1
            bad["totals"]["all_passed"] = True
            rep_path.write_text(json.dumps(bad), encoding="utf-8")
            proc2 = subprocess.run(
                [sys.executable, "-O", "-B", str(HERE / "c28_c42_stress_forensics.py"), "--check-report", str(rep_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc2.returncode, 0)

            # Mutate forensics rollup (int tamper and bool masquerading as int) -> must fail
            bad_f1 = json.loads(json.dumps(report))
            bad_f1["forensics"]["c35_polygon_incidence"]["watched_polygon_errors"] = 999
            rep_path.write_text(json.dumps(bad_f1), encoding="utf-8")
            proc3 = subprocess.run(
                [sys.executable, "-O", "-B", str(HERE / "c28_c42_stress_forensics.py"), "--check-report", str(rep_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc3.returncode, 0)

            bad_f2 = json.loads(json.dumps(report))
            bad_f2["forensics"]["c35_polygon_incidence"]["uninstrumented_polygon_errors"] = True
            with self.assertRaises(ValueError):
                harness.validate_forensic_report(bad_f2, repo_root=harness.REPO_ROOT)

    def test_markdown_renderer_and_temporary_reference_link(self) -> None:
        report = harness.summarize_report(
            [
                {
                    "trial_id": "t1",
                    "campaign": "c35_selftest_uninstrumented",
                    "conflicts": ["C-35"],
                    "target_build": "dev-debug",
                    "trial_index": 1,
                    "rc": 0,
                    "timed_out": False,
                    "passed": False,
                    "failure_reasons": ["polygon triangulation error(s) detected: count=1"],
                    "parsed": {"polygon_error_count": 1},
                }
            ],
            {"timestamp_utc": "2027-01-02T00:00:00Z", "git_head": "6e2246f6", "isolation_mode": "unshare-net"},
        )
        md = harness.render_markdown_summary(report)
        self.assertIn("0/1 passed", md)
        self.assertIn("1 failed", md)
        self.assertIn("polygon triangulation error(s) detected: count=1", md)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "worktree"
            ref = Path(tmp) / "real-ref"
            root.mkdir()
            ref.mkdir()
            with harness.temporary_reference_link(root, ref) as created:
                self.assertTrue(created)
                self.assertTrue((root / ".reference").is_symlink())
            self.assertFalse((root / ".reference").exists())


if __name__ == "__main__":
    unittest.main()
