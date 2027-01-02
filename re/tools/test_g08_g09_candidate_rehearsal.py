"""Unit and negative-tamper tests for G08 + G09 candidate delivery rehearsal (-O -B safe)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import g08_g09_candidate_rehearsal as mod
import g09_delivery_audit as g09


class G08G09CandidateRehearsalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.check_res = mod.run_check(mod.REPO_ROOT, commit="HEAD")

    def test_positive_export_staging_hygiene_and_gates(self) -> None:
        res = self.check_res
        self.assertEqual(len(res["commit"]), 40)
        self.assertEqual(res["export_counts"]["files"], 479)
        self.assertEqual(res["export_counts"]["symlinks"], 45)
        self.assertEqual(res["export_counts"]["posix_modes"], 479)

        staged = res["staged_client_audit"]
        self.assertGreater(staged["staged_file_count"], 200)
        self.assertEqual(staged["staged_helper_leaks"], 0)
        self.assertEqual(staged["staged_scratch_hits"], 0)
        self.assertEqual(staged["staged_home_hits"], 0)

        player = res["g09_player"]
        self.assertEqual(player["files"], 479)
        self.assertEqual(player["symlinks"], 45)
        self.assertEqual(player["legacy_home_files"], 0)
        self.assertEqual(
            frozenset(player["scratch_helper_files"]),
            mod.EXPECTED_CLEAN_SCRATCH_HELPERS,
        )

        gates = res["acceptance_gates"]
        self.assertEqual(gates["total_items"], 13)
        self.assertEqual(gates["inventory_rc"], 0)
        self.assertEqual(gates["require_ready_no_review_rc"], 1)
        self.assertEqual(gates["unfilled_review_error"], "G01: decision")
        self.assertEqual(gates["open_conflicts"], 15)
        self.assertEqual(gates["partial_conflicts"], 5)
        self.assertEqual(gates["open_source_gaps"], 5)

        targets = res["toolchains"]["targets"]
        self.assertEqual(
            set(targets),
            {
                "x86_64-unknown-linux-gnu",
                "x86_64-pc-windows-gnu",
                "aarch64-linux-android",
                "x86_64-pc-windows-msvc",
                "x86_64-apple-darwin",
                "aarch64-apple-darwin",
                "aarch64-apple-ios",
            },
        )
        for ext_target in (
            "x86_64-pc-windows-msvc",
            "x86_64-apple-darwin",
            "aarch64-apple-darwin",
            "aarch64-apple-ios",
        ):
            self.assertEqual(targets[ext_target]["local_status"], "external_host_required")

    def test_all_negative_controls_rejected(self) -> None:
        neg = mod.run_negative_controls(mod.REPO_ROOT, commit="HEAD")
        self.assertEqual(neg["rehearsal_negative_controls"], 9)
        self.assertEqual(neg["g09_negative_controls"], 18)
        self.assertEqual(neg["total_negative_controls"], 27)

    def test_clean_player_line_parser_positive_and_negative(self) -> None:
        sample = (
            "Checked abc against Git objects: {}\n"
            "x86_64-unknown-linux-gnu/libgw2_rebuild.so "
            "sha256=" + "a" * 64 + " inputs={'src': 82, 'compat': 4, 're': 0} GW2_CLIENT_READY\n"
        )
        parsed = mod._parse_clean_player_line(sample)
        self.assertEqual(parsed["artifact"], "x86_64-unknown-linux-gnu/libgw2_rebuild.so")
        self.assertEqual(parsed["sha256"], "a" * 64)
        self.assertEqual(parsed["inputs"], {"src": 82, "compat": 4, "re": 0})
        self.assertEqual(parsed["ready_marker"], "GW2_CLIENT_READY")

        with self.assertRaisesRegex(ValueError, "missing verified clean_player"):
            mod._parse_clean_player_line("no ready line here\n")

    def test_source_files_have_zero_bare_asserts_and_zero_forbidden_paths(self) -> None:
        for fname in ("g08_g09_candidate_rehearsal.py", "test_g08_g09_candidate_rehearsal.py"):
            raw = (HERE / fname).read_bytes()
            self.assertIsNone(g09.LOCAL_HOME_BARE_RE.search(raw), f"bare local home in {fname}")
            self.assertIsNone(g09.LOCAL_HOME_RE.search(raw), f"linux home in {fname}")
            self.assertIsNone(g09.AGENT_WORK_RE.search(raw), f"scratch dir literal in {fname}")
            text = raw.decode("utf-8")
            for idx, line in enumerate(text.splitlines(), 1):
                stripped = line.lstrip()
                self.assertFalse(
                    stripped.startswith("assert ") or stripped.startswith("assert("),
                    f"bare assert in {fname}:{idx}",
                )

    def test_verify_rehearsal_result_rejects_tampered_fields(self) -> None:
        mod.verify_rehearsal_result(self.check_res)

        bad_staged = dict(
            self.check_res,
            staged_client_audit={**self.check_res["staged_client_audit"], "staged_scratch_hits": 1},
        )
        with self.assertRaisesRegex(ValueError, "staged client audit failed"):
            mod.verify_rehearsal_result(bad_staged)

        bad_blockers = dict(
            self.check_res,
            acceptance_gates={**self.check_res["acceptance_gates"], "open_conflicts": 0},
        )
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            mod.verify_rehearsal_result(bad_blockers)

        bad_rc = dict(
            self.check_res,
            acceptance_gates={**self.check_res["acceptance_gates"], "require_ready_no_review_rc": 0},
        )
        with self.assertRaisesRegex(ValueError, "must exit 1"):
            mod.verify_rehearsal_result(bad_rc)

    def test_verify_dryrun_review_summary_positive_and_negative(self) -> None:
        buckets = mod.live_blocker_buckets(mod.REPO_ROOT)
        gates = {}
        for gid in sorted({f"G{i:02d}" for i in range(1, 10)} | {f"R{i:02d}" for i in range(1, 5)}):
            gates[gid] = {
                "status": "rehearsed_pass_scoped" if gid == "G08" else "partial_open_blockers",
                "evidence_grade": "观测",
                "commands": ["python3 re/tools/g08_g09_candidate_rehearsal.py --check"],
                "evidence_summary": f"scoped evidence for {gid}",
                "remaining_blockers": ["external macOS/Windows/iOS hosts"] if gid == "G08" else [],
            }
        valid = {
            "schema": "gw2-candidate-dryrun-v1",
            "candidate_commit": self.check_res["commit"],
            "overall_ready": False,
            "honest_blockers": {
                "open_conflicts": len(buckets["open_conflict_ids"]),
                "open_conflict_ids": list(buckets["open_conflict_ids"]),
                "partial_conflicts": len(buckets["partial_conflict_ids"]),
                "partial_conflict_ids": list(buckets["partial_conflict_ids"]),
                "open_source_gaps": len(buckets["open_source_gap_ids"]),
                "open_source_gap_ids": list(buckets["open_source_gap_ids"]),
                "external_hosts_required": ["x86_64-pc-windows-msvc", "x86_64-apple-darwin"],
            },
            "gates": gates,
        }
        mod.verify_dryrun_review_summary(
            valid,
            repo_root=mod.REPO_ROOT,
            expected_commit=self.check_res["commit"],
            expected_buckets=buckets,
        )

        # Bogus overall_ready=True while blockers exist must fail.
        with self.assertRaisesRegex(ValueError, "bogus overall_ready=True"):
            mod.verify_dryrun_review_summary(dict(valid, overall_ready=True), repo_root=mod.REPO_ROOT)

        # Swapped conflict IDs (C-12 <-> C-13) keeping counts 15/5 identical must fail.
        swapped_open = ["C-13" if x == "C-12" else x for x in buckets["open_conflict_ids"]]
        swapped_part = ["C-12" if x == "C-13" else x for x in buckets["partial_conflict_ids"]]
        swapped_ids = dict(
            valid,
            honest_blockers={
                **valid["honest_blockers"],
                "open_conflict_ids": swapped_open,
                "partial_conflict_ids": swapped_part,
            },
        )
        with self.assertRaisesRegex(ValueError, "differs from live repository"):
            mod.verify_dryrun_review_summary(swapped_ids, repo_root=mod.REPO_ROOT)

        # Bogus candidate_commit that does not exist in git must fail even without expected_commit.
        bogus_sha = dict(valid, candidate_commit="deadbeef" * 5)
        with self.assertRaisesRegex(ValueError, "not found in repo"):
            mod.verify_dryrun_review_summary(bogus_sha, repo_root=mod.REPO_ROOT)

        # Negative and bool counts must fail even without expected_buckets.
        for bad_val in (-1, True):
            bad_cnt = dict(
                valid,
                honest_blockers={**valid["honest_blockers"], "open_conflicts": bad_val},
            )
            with self.assertRaisesRegex(ValueError, "malformed honest_blockers"):
                mod.verify_dryrun_review_summary(bad_cnt)

        # Zeroed blockers + overall_ready=True must fail against live repo inventory.
        zeroed = dict(
            valid,
            overall_ready=True,
            honest_blockers={
                "open_conflicts": 0,
                "open_conflict_ids": [],
                "partial_conflicts": 0,
                "partial_conflict_ids": [],
                "open_source_gaps": 0,
                "open_source_gap_ids": [],
                "external_hosts_required": [],
            },
        )
        with self.assertRaisesRegex(ValueError, "differs from live repository"):
            mod.verify_dryrun_review_summary(zeroed, repo_root=mod.REPO_ROOT)

        # Missing gate key must fail.
        missing_gate = dict(valid, gates={k: v for k, v in gates.items() if k != "R04"})
        with self.assertRaisesRegex(ValueError, "gates keys mismatch"):
            mod.verify_dryrun_review_summary(missing_gate, repo_root=mod.REPO_ROOT)

        # Standalone CLI --check-dryrun-json (without --check) must reject swapped IDs & bogus SHA.
        with tempfile.TemporaryDirectory(prefix="gw2-g08-dryrun-neg-") as td:
            for tag, payload in (("swapped", swapped_ids), ("bogus_sha", bogus_sha), ("zeroed", zeroed)):
                p = Path(td) / f"{tag}.json"
                p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                proc = subprocess.run(
                    [sys.executable, "-O", "-B", str(HERE / "g08_g09_candidate_rehearsal.py"), "--check-dryrun-json", str(p)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(proc.returncode, 0, f"CLI unexpectedly accepted {tag}")

    def test_cli_check_negative_and_write_json_under_dash_O_B(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gw2-g08-g09-cli-") as td:
            out_json = Path(td) / "summary.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    "-O",
                    "-B",
                    str(HERE / "g08_g09_candidate_rehearsal.py"),
                    "--check",
                    "--negative",
                    "--write-json",
                    str(out_json),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("PASS G08/G09 check", proc.stdout)
            self.assertIn("PASS 27 negative tamper controls rejected", proc.stdout)
            loaded = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(loaded["check"]["export_counts"]["files"], 479)
            self.assertEqual(loaded["negative"]["total_negative_controls"], 27)


if __name__ == "__main__":
    unittest.main()
