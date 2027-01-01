#!/usr/bin/env python3
"""Unit and negative tests for re/tools/v3_source_gap_audit.py (Campaign v3 Task G3).

Proves:
  - Live repository passes all 7 invariants (including under `python -O`).
  - Zero ast.Assert statements in both verifier and test module.
  - Omitting ANY recorded src_gap / behavioral_parity / src_parity / real-missing FAILS --check.
  - Classifying an address as `na:*` or `drop-glue` (e.g. 0x3b7dd0, 0x438830, or newly
    injected na:* rows) NEVER suppresses a recorded game-behavior gap.
  - Cross-ledger contradictions (cross_platform_helpers.tsv vs v2_task_d12_calls.tsv)
    and 5-axis logical violations FAIL --check.

Usage:
  .reference/venv/bin/python -m unittest discover -s re/tools -p test_v3_source_gap_audit.py -v
  .reference/venv/bin/python -O -m unittest discover -s re/tools -p test_v3_source_gap_audit.py -v
"""

from __future__ import annotations

import ast
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Tuple

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent.parent
FIXTURES_DIR = REPO_ROOT / "re" / "fixtures"

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import v3_source_gap_audit as sga  # noqa: E402


def copy_sandbox(dst: Path) -> Tuple[Path, Path]:
    fx = dst / "fixtures"
    fx.mkdir(parents=True, exist_ok=True)
    for name in sga.SCANNED_LEDGERS:
        shutil.copy2(FIXTURES_DIR / name, fx / name)
    reg = fx / "v3_source_gaps.tsv"
    shutil.copy2(FIXTURES_DIR / "v3_source_gaps.tsv", reg)
    return fx, reg


def mutate_tsv_cell(path: Path, key_col: str, key_val: str, col: str, new_val: str) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    hdr = None
    out = []
    changed = False
    for ln in lines:
        if not ln.strip() or ln.startswith("#"):
            out.append(ln)
            continue
        cells = ln.split("\t")
        if hdr is None:
            hdr = cells
            out.append(ln)
            continue
        if cells[hdr.index(key_col)] == key_val:
            cells[hdr.index(col)] = new_val
            changed = True
            out.append("\t".join(cells))
        else:
            out.append(ln)
    if not changed:
        raise RuntimeError(f"row {key_col}={key_val} not found in {path}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def drop_tsv_row(path: Path, key_col: str, key_val: str) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    hdr = None
    out = []
    dropped = False
    for ln in lines:
        if not ln.strip() or ln.startswith("#"):
            out.append(ln)
            continue
        cells = ln.split("\t")
        if hdr is None:
            hdr = cells
            out.append(ln)
            continue
        if cells[hdr.index(key_col)] == key_val:
            dropped = True
            continue
        out.append(ln)
    if not dropped:
        raise RuntimeError(f"row {key_col}={key_val} not found in {path}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


class TestV3SourceGapAudit(unittest.TestCase):
    def test_zero_ast_assert_in_tool_and_test(self) -> None:
        for path in (
            TOOLS_DIR / "v3_task_g1_callgraph_bias.py",
            TOOLS_DIR / "v3_task_g2_disasm_match.py",
            TOOLS_DIR / "v3_source_gap_audit.py",
            Path(__file__).resolve(),
        ):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            found = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Assert)]
            self.assertEqual(found, [], f"{path.name} contains ast.Assert at lines {found}")

    def test_request_server_scope_survives_a_reworded_counterexample(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx, reg = copy_sandbox(Path(tmp))
            mutate_tsv_cell(
                fx / "cross_platform_helpers.tsv", "owner", "ServerBrokerRequestConnectionServer",
                "target_2060_counter_evidence", "Direct-call search only. Inlining unresolved.",
            )
            rows, _, _ = sga.validate_registry(
                fixtures_dir=fx, registry_path=reg, repo_root=REPO_ROOT, check_live_src=False,
            )
            self.assertEqual(
                {r["gap_id"] for r in rows if r["status"] == "open-platform-limited"},
                {"SG-09", "SG-10", "SG-11"},
            )

    def test_live_repo_passes_check(self) -> None:
        rows, sigs, counts = sga.validate_registry(
            fixtures_dir=FIXTURES_DIR,
            registry_path=FIXTURES_DIR / "v3_source_gaps.tsv",
            repo_root=REPO_ROOT,
            check_live_src=True,
        )
        self.assertEqual(len(rows), 11)
        self.assertEqual(len(sigs), 11)
        self.assertEqual(counts["v2_task_c48_offdenom.tsv"], 177)
        self.assertEqual(counts["global_triage.tsv"], 13263)
        self.assertEqual(counts["v2_task_h_game_connected_unresolved"], 0)
        self.assertEqual(counts["v2_task_h_stale_preclass_resolved_by_f"], 5)
        # Verify both NA-suppressed-risk items are explicitly guarded and SG-09 keeps 推断
        by_id = {r["gap_id"]: r for r in rows}
        self.assertEqual(by_id["SG-01"]["na_suppress_guard"], "true")
        self.assertEqual(by_id["SG-01"]["status"], "closed-after-v3")
        self.assertEqual(by_id["SG-05"]["na_suppress_guard"], "true")
        self.assertEqual(by_id["SG-05"]["status"], "closed-after-v3")
        self.assertEqual(by_id["SG-09"]["evidence_grade"], "推断")

    def test_ledger_with_no_registered_gaps_must_still_be_present_and_nonempty(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            path = fx / "v3_task_e_net.tsv"
            header, _ = sga.read_tsv(path)
            path.unlink()
            with self.assertRaisesRegex(sga.GapAuditError, path.name):
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            path.write_text("\t".join(header) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(sga.GapAuditError, path.name):
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)

    def test_negative_omit_na_drop_glue_0x3b7dd0_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            drop_tsv_row(reg, "addr", "0x3b7dd0")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("0x3b7dd0", str(ctx.exception))

    def test_negative_omit_na_std_thunk_0x438830_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            drop_tsv_row(reg, "addr", "0x438830")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("0x438830", str(ctx.exception))

    def test_negative_suppress_na_guard_flag_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            mutate_tsv_cell(reg, "addr", "0x3b7dd0", "na_suppress_guard", "false")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("na_suppress_guard", str(ctx.exception))

    def test_negative_silently_close_na_gap_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            mutate_tsv_cell(reg, "addr", "0x438830", "status", "closed-in-3b9e203c")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("silently closed", str(ctx.exception))

    def test_negative_injected_src_gap_on_other_drop_glue_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            # Pick a benign drop-glue row in v2_task_c48_offdenom.tsv and inject a src_gap
            _, rows_c48 = sga.read_tsv(fx / "v2_task_c48_offdenom.tsv")
            benign = next(
                r["addr"] for r in rows_c48 if r["kind"] == "drop-glue" and r["src_gap"] == "none"
            )
            mutate_tsv_cell(
                fx / "v2_task_c48_offdenom.tsv",
                "addr",
                benign,
                "src_gap",
                "src/example.rs:inlined Drop skips cleanup",
            )
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn(benign, str(ctx.exception))

    def test_negative_injected_c1_na_missing_behavior_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            _, rows_c1 = sga.read_tsv(fx / "v2_task_c1_intersect.tsv")
            target = rows_c1[0]["fde_start"]
            mutate_tsv_cell(
                fx / "v2_task_c1_intersect.tsv",
                "fde_start",
                target,
                "src_missing_behavior",
                "inlined game side-effect omitted",
            )
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn(target, str(ctx.exception))

    def test_negative_injected_f_missing_behavior_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            _, rows_f = sga.read_tsv(fx / "v2_task_f_c5missed.tsv")
            target = rows_f[0]["fde_start"]
            mutate_tsv_cell(
                fx / "v2_task_f_c5missed.tsv",
                "fde_start",
                target,
                "has_missing_src_behavior",
                "true",
            )
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn(target, str(ctx.exception))

    def test_negative_injected_d34_na_src_parity_gap_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            _, rows_d34 = sga.read_tsv(fx / "v2_task_d34_calls_lea.tsv")
            na_addr = next(
                r["addr"] for r in rows_d34 if r["proposed_cls"].startswith("na:")
            )
            mutate_tsv_cell(
                fx / "v2_task_d34_calls_lea.tsv",
                "addr",
                na_addr,
                "src_parity",
                "GAP: na-wrapped game callback diverged",
            )
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn(na_addr, str(ctx.exception))

    def test_reverting_effect_drawer_to_historical_reopens_contradiction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            mutate_tsv_cell(fx / "cross_platform_helpers.tsv", "method", "clear_state",
                            "classification", "historical-standalone")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("SG-02", str(ctx.exception))
            self.assertIn("cross_platform_helpers.tsv", str(ctx.exception))

    def test_effect_drawer_reset_is_not_clear_or_queue_purge(self) -> None:
        drawer = (REPO_ROOT / "src/effect_drawer.rs").read_text(encoding="utf-8")
        plane = (REPO_ROOT / "src/graphwar_plane.rs").read_text(encoding="utf-8")
        reset = "self.groups = Groups::new();"
        self.assertEqual(drawer.count(reset), 1)
        sga.verify_effect_clear_source(drawer, plane)
        with self.assertRaises(sga.GapAuditError):
            sga.verify_effect_clear_source(drawer.replace("type Groups =", "type OldMap ="), plane)
        call = "self.effect_drawer.bind_mut().clear_state();"
        for wrong in ("self.groups.clear();", reset + " self.pending_effects.clear();",
                      "/* " + reset + " */"):
            with self.subTest(reset=wrong), self.assertRaisesRegex(sga.GapAuditError, "SG-02"):
                sga.verify_effect_clear_source(drawer.replace(reset, wrong), plane)
        for wrong in ("", call + call, "self.effect_drawer.bind_mut().groups = Groups::new();"):
            with self.subTest(call=wrong), self.assertRaisesRegex(sga.GapAuditError, "SG-02"):
                sga.verify_effect_clear_source(drawer, plane.replace(call, wrong))

    def test_negative_5axis_contradiction_and_ghost_row_fail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            # Open-src-fix with all 3 source axes set to true must fail
            mutate_tsv_cell(reg, "gap_id", "SG-04", "behavior_aligned", "true")
            with self.assertRaises(sga.GapAuditError):
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)

        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            # Platform-limited status with all_5_platforms must fail
            mutate_tsv_cell(reg, "gap_id", "SG-10", "platform_evidence_scope", "all_5_platforms")
            with self.assertRaises(sga.GapAuditError):
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)

        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            # Appending an unbacked ghost row must fail
            with reg.open("a", encoding="utf-8") as fh:
                fh.write(
                    "SG-99\t0xdeadbeef\treal-missing\tentry:no-loc\tfalse\tv2_task_d12_calls.tsv\t"
                    "cls=real-missing\tsrc-behavior-missing\topen-src-fix\ttrue\tfalse\tfalse\tfalse\t"
                    "linux_only\tsrc/lib.rs\tgraphwarrust::ghost\t观测\tghost\n"
                )
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("GHOST", str(ctx.exception))

    def test_negative_injected_gap_in_every_zero_gap_v2_ledger_fails(self) -> None:
        # Prove EVERY previously 0-gap v2 ledger rejects an unregistered real-missing entry
        cases = [
            ("v2_task_c23_parents.tsv", "addr", "proposed_cls", "real-missing"),
            ("v2_task_e13_short.tsv", "addr", "proposed_cls", "real-missing"),
            ("v2_task_e2_short.tsv", "addr", "proposed_cls", "real-missing"),
            ("v2_task_g13_preclass.tsv", "addr", "proposed_cls", "real-missing"),
            ("v2_task_g46_preclass.tsv", "addr", "proposed_cls", "real-missing"),
            ("v2_task_h_missing_fdes.tsv", "fde_start", "verdict", "real-missing"),
        ]
        for fname, key_col, col, val in cases:
            with self.subTest(ledger=fname):
                with tempfile.TemporaryDirectory() as td:
                    fx, reg = copy_sandbox(Path(td))
                    _, lrows = sga.read_tsv(fx / fname)
                    target = lrows[0][key_col]
                    mutate_tsv_cell(fx / fname, key_col, target, col, val)
                    with self.assertRaises(sga.GapAuditError) as ctx:
                        sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
                    self.assertIn(sga.norm_addr(target), str(ctx.exception))

    def test_v2_task_f_game_closure_icf_not_misclassified_as_na(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, _reg = copy_sandbox(Path(td))
            # 0x3dcb90 has identity_kind=game_closure_icf (underscores); must NOT be marked is_na_surface
            mutate_tsv_cell(
                fx / "v2_task_f_c5missed.tsv",
                "fde_start",
                "0x3dcb90",
                "has_missing_src_behavior",
                "true",
            )
            sigs, _ = sga.scan_all_ledgers(fx)
            self.assertIn("0x3dcb90", sigs)
            sig = sigs["0x3dcb90"][0]
            self.assertFalse(sig.is_na_surface)
            self.assertEqual(sig.triage_cls, "off-denom:real-missing")

    def test_negative_global_triage_cls_sub_drift_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            # Drifting SG-05 (0x438830) triage_sub against live global_triage.tsv must fail
            mutate_tsv_cell(reg, "gap_id", "SG-05", "triage_sub", "wrong-sub")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("global_triage.tsv drift", str(ctx.exception))

        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            # Marking in-denom SG-02 as off-denom must fail
            mutate_tsv_cell(reg, "gap_id", "SG-02", "triage_cls", "off-denom:real-missing")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("present in global_triage.tsv", str(ctx.exception))

    def test_negative_evidence_grade_upgrade_fails(self) -> None:
        for gid, bad_grade in (("SG-01", "逐位"), ("SG-06", "逐位"), ("SG-09", "观测")):
            with self.subTest(gap_id=gid, bad_grade=bad_grade):
                with tempfile.TemporaryDirectory() as td:
                    fx, reg = copy_sandbox(Path(td))
                    mutate_tsv_cell(reg, "gap_id", gid, "evidence_grade", bad_grade)
                    with self.assertRaises(sga.GapAuditError) as ctx:
                        sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
                    self.assertIn("evidence_grade", str(ctx.exception))

    def test_negative_concrete_symbol_swap_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            mutate_tsv_cell(reg, "gap_id", "SG-01", "concrete_symbol", "graphwarrust::bogus::Symbol")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("concrete_symbol drift", str(ctx.exception))

    def test_negative_non_linux_triage_sub_drift_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            mutate_tsv_cell(reg, "gap_id", "SG-09", "triage_sub", "target-2.0.60-standalone")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("non-linux triage_sub drift", str(ctx.exception))

    def test_negative_silently_close_non_na_src_gap_fails(self) -> None:
        # 1. Flipping status to closed-* without fixing 5-axis columns fails even with check_live_src=False
        for gid in ("SG-03", "SG-04"):
            with self.subTest(axis_close=gid):
                with tempfile.TemporaryDirectory() as td:
                    fx, reg = copy_sandbox(Path(td))
                    mutate_tsv_cell(reg, "gap_id", gid, "status", "closed-in-3b9e203c")
                    with self.assertRaises(sga.GapAuditError) as ctx:
                        sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
                    self.assertIn("silently closed", str(ctx.exception))

        # 2. Even if all 3 src axes are forged to true, live src/*.rs verification STILL rejects fake closure!
        for gid in ("SG-01", "SG-02", "SG-03", "SG-04", "SG-05"):
            with self.subTest(live_close=gid):
                with tempfile.TemporaryDirectory() as td:
                    fx, reg = copy_sandbox(Path(td))
                    mutate_tsv_cell(reg, "gap_id", gid, "status", "closed-in-3b9e203c")
                    mutate_tsv_cell(reg, "gap_id", gid, "source_boundary_recovered", "true")
                    mutate_tsv_cell(reg, "gap_id", gid, "behavior_aligned", "true")
                    mutate_tsv_cell(reg, "gap_id", gid, "prod_callchain_wired", "true")
                    with self.assertRaises(sga.GapAuditError) as ctx:
                        sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=True)
                    self.assertIn(gid, str(ctx.exception))

    def test_negative_trigger_field_and_gap_kind_tamper_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            mutate_tsv_cell(reg, "gap_id", "SG-01", "trigger_field", "fabricated=bogus")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("trigger_field drift", str(ctx.exception))

        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            mutate_tsv_cell(reg, "gap_id", "SG-01", "gap_kind", "ledger-false-real-missing")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("gap_kind", str(ctx.exception))

    def test_negative_evidence_grade_downgrade_fails(self) -> None:
        for gid, bad_grade in (("SG-01", "未知"), ("SG-02", "推断"), ("SG-06", "推断")):
            with self.subTest(gap_id=gid, bad_grade=bad_grade):
                with tempfile.TemporaryDirectory() as td:
                    fx, reg = copy_sandbox(Path(td))
                    mutate_tsv_cell(reg, "gap_id", gid, "evidence_grade", bad_grade)
                    with self.assertRaises(sga.GapAuditError) as ctx:
                        sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
                    self.assertIn("evidence_grade", str(ctx.exception))

    def test_negative_sg06_entry_attributed_and_symbol_drift_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            mutate_tsv_cell(reg, "gap_id", "SG-06", "concrete_symbol", "bogus::FakeSymbol")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("concrete_symbol drift", str(ctx.exception))

        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            mutate_tsv_cell(fx / "global_triage.tsv", "addr", "0x43c3c0", "cls", "real-missing")
            mutate_tsv_cell(fx / "global_triage.tsv", "addr", "0x43c3c0", "layer", "L4-prop")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("SG-06", str(ctx.exception))

        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            mutate_tsv_cell(fx / "v3_task_f1_hrest_2hop.tsv", "fde_start", "0x43cc10", "src_gap", "injected-v3-f1-gap")
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("0x43cc10", str(ctx.exception))

    def test_negative_cross_platform_helpers_missing_rebuild_status_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            mutate_tsv_cell(
                fx / "cross_platform_helpers.tsv",
                "method",
                "initialize_turns",
                "rebuild_status",
                "missing-in-src",
            )
            with self.assertRaises(sga.GapAuditError) as ctx:
                sga.validate_registry(fx, reg, REPO_ROOT, check_live_src=False)
            self.assertIn("initialize_turns", str(ctx.exception))

    def test_backend_drop_partial_fixes_fail(self) -> None:
        txt = (REPO_ROOT / "src" / "graphwar_backend.rs").read_text(encoding="utf-8")
        before, marker, body = txt.partition("impl Drop for GraphwarBackend")
        self.assertTrue(marker)
        for original, replacement in (
            ("client.disconnect();", ""),
            ("server.stop();", "// server.stop();"),
            ("client.disconnect();", "self.stop_client();"),
            ("client.disconnect();", "/* client.disconnect(); */"),
            ("server.stop();", "server.stop(); server.stop();"),
            ("server.stop();", "server.stop(); self.client = None;"),
            ('feature = "player-build"', 'feature = "other"'),
            ("let _diagnostics = self.diagnostics_cleanup();", ""),
            ("let _diagnostics =", "let _ ="),
            ("self.diagnostics_cleanup();", "self.stop_server_broker_handler();"),
            ("if let Some(server)", '#[cfg(not(feature = "player-build"))] if let Some(server)'),
            ('#[cfg(not(feature = "player-build"))]', ""),
        ):
            with self.subTest(replacement=replacement):
                self.assertIn(original, body)
                with self.assertRaises(sga.GapAuditError):
                    sga.verify_backend_drop_source(before + marker + body.replace(original, replacement, 1))

    def test_server_listener_dispatch_and_lookups(self) -> None:
        server, connection, backend = (
            (REPO_ROOT / "src" / f"graphwar_{name}.rs").read_text(encoding="utf-8")
            for name in ("game_server", "server_connection_handler", "backend")
        )
        sga.verify_server_source(server, connection, backend)
        player = '#[cfg(feature = "player-build")]'
        research = '#[cfg(not(feature = "player-build"))]'
        generic = f"<{research} L: ServerListener>"
        drain = f"{player} self.process_commands(&inbound);"
        injected = f"{research} self.process_commands::<L>(&inbound, probe.as_deref_mut());"
        for name in ("run_server", "assemble", "subscribe_to_room_info_updates", "process_commands"):
            old, new = f"fn {name}{generic}", f"fn {name}<L: ServerListener>"
            with self.subTest(signature=old):
                self.assertEqual(server.count(old), 1)
                with self.assertRaisesRegex(sga.GapAuditError, "SG-05: wrong signature"):
                    sga.verify_server_source(server.replace(old, new), connection, backend)

        # Losing <L> still works for TcpListener. Mutate one site at a time
        # so no other lookup can satisfy the check on its behalf.
        lookup = "get_module::<GraphwarServerConnectionHandler<L>>()"
        for name in ("subscribe_to_room_info_updates", "dispatch_tick", "process_commands", "run_server"):
            with self.subTest(lookup=name):
                before, marker, tail = server.partition(f"fn {name}<")
                self.assertTrue(marker)
                self.assertIn(lookup, tail.partition("\n    }" if name != "run_server" else "\n}")[0])
                changed = tail.replace(lookup, "get_module::<GraphwarServerConnectionHandler>()", 1)
                with self.assertRaisesRegex(sga.GapAuditError, "SG-05: missing or reordered"):
                    sga.verify_server_source(before + marker + changed, connection, backend)

        pair = f"{drain}\n                {injected}"
        room_lookup = f"let server_connection_handler = modules.borrow().{lookup}.unwrap();"
        for old, new in (
            (drain, drain.replace(player, research)),
            (injected, injected.replace(research, player)),
            (injected, injected.replace("::<L>", "::<TcpListener>")),
            (injected, injected.replace("probe.as_deref_mut()", "None")),
            (injected, injected + " " + drain),
            (pair, f"{injected}\n                {drain}"),
            (room_lookup, f"{research} " + room_lookup.replace("<L>", "") + f" {player} {room_lookup}"),
            ("self.subscribe_to_room_info_updates::<L>();", "self.subscribe_to_room_info_updates::<TcpListener>();"),
            ("server_connection_handler.borrow().get_client_id()", "Some(0)"),
            ("GraphwarLevelManager::setup_level(&command, id,", "GraphwarLevelManager::setup_level(&command, 0,"),
        ):
            with self.subTest(server_change=new):
                self.assertEqual(server.count(old), 1)
                with self.assertRaisesRegex(sga.GapAuditError, "SG-05:"):
                    sga.verify_server_source(server.replace(old, new), connection, backend)

        for old, new in (
            ("type L = TcpListener;", "type L = Other;"),
            (f"{player}\ntype L =", f"{research}\ntype L ="),
            (f"impl{generic}", "impl<L: ServerListener>"),
            ("ConnectionInfo<L::Stream>>,", "ConnectionInfo>,"),
            ("pub fn get_client_id(", f"{research} pub fn get_client_id("),
            ("self.connections.keys().next().copied()", "self.connections.keys().min().copied()"),
        ):
            with self.subTest(connection_change=new):
                self.assertEqual(connection.count(old), 1)
                with self.assertRaisesRegex(sga.GapAuditError, "SG-05:"):
                    sga.verify_server_source(server, connection.replace(old, new), backend)

    def test_live_source_drift_triggers_registry_alert(self) -> None:
        # Regress closed items or fix open items in a sandboxed copy.
        fix_cases = [
            ("SG-01", "src/graphwar_backend.rs", "impl Drop for GraphwarBackend", '#[cfg(not(feature = "player-build"))]\nimpl Drop for GraphwarBackend'),
            ("SG-02", "src/effect_drawer.rs", "fn clear_state(", "fn stale_clear_state("),
            ("SG-03", "src/backtracer.rs", "force_capture()", "capture() /* force_capture() */"),
            ("SG-03", "src/backtracer.rs", 'println!("Signal {signal}")', 'eprintln!("Signal {signal}")'),
            ("SG-03", "src/backtracer.rs", 'extern "C" fn handle_interrupt', 'fn handle_interrupt'),
            ("SG-03", "src/backtracer.rs", "fn handle_interrupt(", "fn signal_handler("),
            ("SG-03", "src/graphwar_root_node.rs", "backtracer::handle_interrupt", "backtracer::signal_handler"),
            ("SG-03", "src/graphwar_root_node.rs", "crate::linux_signals::install();",
             '// crate::linux_signals::install();'),
            ("SG-03", "src/graphwar_root_node.rs", "linux_signals::dispatch", "other::dispatch"),
            ("SG-03", "src/lib.rs", "linux_signals::restore()", "other::restore()"),
            ("SG-03", "src/lib.rs", "../compat/runtime/linux_signals.rs", "../missing.rs"),
            ("SG-03", "compat/runtime/linux_signals.rs", "[SIGUSR1, SIGUSR2]", "[SIGUSR2, SIGUSR1]"),
            ("SG-03", "compat/runtime/linux_signals.rs", "old.sa_sigaction != handler", "old.sa_sigaction == handler"),
            ("SG-03", "compat/runtime/linux_signals.rs", "a.sa_sigaction == handler", "a.sa_sigaction != handler"),
            ("SG-03", "compat/runtime/linux_signals.rs", "PENDING.store(1, Relaxed);", "// PENDING.store(1, Relaxed);"),
            ("SG-03", "compat/runtime/linux_signals.rs", "PENDING.store(1, Relaxed);", "PENDING.store(0, Relaxed);"),
            ("SG-03", "compat/runtime/linux_signals.rs", "AtomicUsize::new(1)", "AtomicUsize::new(0)"),
            ("SG-03", "compat/runtime/linux_signals.rs", "slot.take()", "*slot"),
            ("SG-03", "compat/runtime/linux_signals.rs", "!= libc::SIG_ERR", "== libc::SIG_ERR"),
            ("SG-03", "compat/runtime/linux_signals.rs", "(0..len).rev()", "0..len"),
            ("SG-03", "compat/runtime/linux_signals.rs", "current.as_mut_ptr()) != 0", "current.as_mut_ptr()) == 0"),
            ("SG-03", "compat/runtime/linux_signals.rs", "let bit = match signal", 'println!("signal"); let bit = match signal'),
            ("SG-04", "src/graphwar_root_node.rs", "self.crash_report_address,", "self.broker_address,"),
            ("SG-04", "src/graphwar_root_node.rs", 'prefix + "Root node ready"', '"Root node ready".to_owned()'),
            ("SG-04", "src/backtracer.rs", "pub fn install_panic_log_hook()", "pub fn install_panic_log_hook(x: u32)"),
            ("SG-04", "src/backtracer.rs", "let _ = OS_NAME.set(Os::singleton().get_name().to_string());",
             "let name = Os::singleton().get_name(); let _ = OS_NAME.set(name.to_string());"),
            ("SG-04", "src/backtracer.rs", "previous(info);", "/* previous(info); */"),
            ("SG-04", "src/graphwar_crash_reporter.rs", "impl ReportHost for", "/* impl ReportHost for */ impl Other for"),
            ("SG-04", "src/graphwar_crash_reporter.rs", 'Ok("direct") if address.is_some()', 'Ok("direct")'),
            ("SG-04", "src/graphwar_crash_reporter.rs", "_ => return,", "_ => (),"),
            ("SG-04", "src/graphwar_crash_reporter.rs", "socket.write_all(", "socket.write("),
            ("SG-04", "src/graphwar_crash_reporter.rs", "WORKERS.retire(handle)", "WORKERS.shutdown()"),
            ("SG-05", "src/graphwar_game_server.rs", 'Utc::now(), $message', '$message, Utc::now()'),
            ("SG-05", "src/graphwar_game_server.rs", 'println!(concat!', 'eprintln!(concat!'),
            ("SG-05", "src/graphwar_game_server.rs", 'SERVER_JOIN_FAILED_MSG.to_owned()', 'SERVER_JOIN_FAILED_MSG'),
            ("SG-05", "src/graphwar_game_server.rs", 'SERVER_STOP_LOG_MSG.to_owned()', 'SERVER_STOP_LOG_MSG'),
            ("SG-05", "src/graphwar_game_server.rs", 'room_log!(SERVER_STOP_LOG_MSG', '\nroom_log!(SERVER_STOP_LOG_MSG'),
            ("SG-05", "src/graphwar_game_server.rs", 'src/graphwar_game_server.rs:', 'src/server.rs:'),
            ("SG-05", "src/graphwar_game_server.rs", 'Game server thread stopping normally', 'Server ended'),
            ("SG-05", "src/graphwar_game_server.rs", 'self.running = false,', 'self.running = false, _ => break,'),
            ("SG-05", "src/graphwar_game_server.rs", 's.strip_prefix(SERVER_NAME_PREFIX).unwrap()', 's.strip_prefix(SERVER_NAME_PREFIX).unwrap_or_default()'),
            ("SG-05", "src/graphwar_game_server.rs", 'Err(_) => break,', 'Err(_) => return,'),
            ("SG-05", "src/graphwar_game_server.rs", 'tick_handler.borrow_mut().get_time_to_tick()', 'tick_handler.borrow().get_time_to_tick()'),
            ("SG-05", "src/graphwar_game_server.rs", 'drop(channels.outbound);', 'drop(channels.inbound);'),
            ("SG-05", "src/graphwar_game_server.rs", 'inbound: mpsc::Receiver<RxTxData>,', 'inbound: &mpsc::Receiver<RxTxData>,'),
            ("SG-05", "src/graphwar_game_server.rs", 'game_state_manager.borrow_mut().remove_all_players()', 'game_state_manager.borrow().all_players()'),
            ("SG-05", "src/graphwar_game_server.rs", 'let (server, addr) = listen(handler)?', 'let (server, addr) = other(handler)?'),
            ("SG-05", "src/graphwar_game_server.rs", 'let periodic = current_tick % SERVER_PERIODIC_TICK_MODULO == 0', 'let periodic = true'),
            ("SG-05", "src/graphwar_game_server.rs", 'SERVER_THREAD_DIED.to_owned()', 'SERVER_THREAD_DIED'),
            ("SG-05", "src/graphwar_game_server.rs", 'room_log!(format!(', 'room_log!(format_args!('),
            ("SG-05", "src/graphwar_game_server.rs", 'self.cached_port = None;', '// self.cached_port = None;'),
            ("SG-05", "src/graphwar_game_server.rs", 'run_server(channels)', 'run_server::<Other>(channels)'),
            ("SG-05", "src/graphwar_game_server.rs", 'type L = TcpListener;', 'type L = Other;'),
            ("SG-05", "src/graphwar_game_server.rs", 'self.subscribe_to_room_info_updates();', 'self.other();'),
            ("SG-05", "src/graphwar_game_server.rs", 'game_server_data.assemble(', 'game_server_data.other('),
            ("SG-05", "src/graphwar_game_server.rs", 'SERVER_DEFAULT_BIND_ADDR: &str = "[::]:0"', 'SERVER_DEFAULT_BIND_ADDR: &str = "[::]:1"'),
            ("SG-05", "src/graphwar_game_server.rs", '.map_err(|error| error.to_string())?', '.map_err(|_| String::new())?'),
            ("SG-05", "src/graphwar_server_connection_handler.rs", 'L::bind("[::]:".to_owned()', 'L::bind("127.0.0.1:".to_owned()'),
            ("SG-05", "src/graphwar_server_connection_handler.rs", 'let tcp_listener = bind()?;', 'let tcp_listener = bind().map_err(|e| e.to_string())?;'),
            ("SG-05", "src/graphwar_server_connection_handler.rs", 'let listening_address = tcp_listener.local_addr()', 'let listening_address = bogus.local_addr()'),
            ("SG-05", "src/graphwar_backend.rs", 'println!(', 'eprintln!('),
        ]
        for gid, rel_src, old_snip, new_snip in fix_cases:
            with self.subTest(gap_id=gid):
                with tempfile.TemporaryDirectory() as td:
                    root = Path(td)
                    fx, reg = copy_sandbox(root)
                    # Mirror target files referenced by registry into sandbox root
                    (root / "re" / "fixtures").mkdir(parents=True, exist_ok=True)
                    (root / "re" / "docs").mkdir(parents=True, exist_ok=True)
                    (root / "re" / "scaffold").mkdir(parents=True, exist_ok=True)
                    (root / "src").mkdir(parents=True, exist_ok=True)
                    for fname in ("cross_platform_helpers.tsv", "global_triage.tsv", "v3_task_b1_43c3c0.tsv"):
                        shutil.copy2(FIXTURES_DIR / fname, root / "re" / "fixtures" / fname)
                    shutil.copy2(REPO_ROOT / "re" / "docs" / "CONFLICTS.md", root / "re" / "docs" / "CONFLICTS.md")
                    shutil.copy2(
                        REPO_ROOT / "re" / "scaffold" / "server_broker_room_request_handler.rs",
                        root / "re" / "scaffold" / "server_broker_room_request_handler.rs",
                    )
                    (root / "compat/runtime").mkdir(parents=True)
                    shutil.copy2(REPO_ROOT / "compat/runtime/linux_signals.rs", root / "compat/runtime")
                    for rs in (
                        "lib.rs",
                        "graphwar_backend.rs",
                        "effect_drawer.rs",
                        "graphwar_plane.rs",
                        "backtracer.rs",
                        "graphwar_root_node.rs",
                        "graphwar_crash_reporter.rs",
                        "graphwar_game_server.rs",
                        "graphwar_server_connection_handler.rs",
                        "server_broker_request_connection.rs",
                    ):
                        shutil.copy2(REPO_ROOT / "src" / rs, root / "src" / rs)
                    target_p = root / rel_src
                    orig_txt = target_p.read_text(encoding="utf-8")
                    self.assertIn(old_snip, orig_txt)
                    target_p.write_text(orig_txt.replace(old_snip, new_snip, 1), encoding="utf-8")
                    with self.assertRaises(sga.GapAuditError) as ctx:
                        sga.validate_registry(fx, reg, root, check_live_src=True)
                    self.assertIn(gid, str(ctx.exception))

    def test_g1_and_g2_tsv_parsers_reject_header_and_column_tamper(self) -> None:
        import v3_task_g1_callgraph_bias as g1
        import v3_task_g2_disasm_match as g2

        for label, mod, path, err_cls in (
            ("G1", g1, FIXTURES_DIR / "v3_task_g1_holdout.tsv", g1.BiasBenchError),
            ("G2", g2, FIXTURES_DIR / "v3_task_g2_match_bench.tsv", g2.DisasmBenchError),
        ):
            txt = path.read_text(encoding="utf-8")
            lines = txt.splitlines()
            hdr_idx = next(i for i, ln in enumerate(lines) if ln.strip() and not ln.startswith("#"))
            # Header rename
            l_hdr = list(lines)
            hc = l_hdr[hdr_idx].split("\t")
            hc[0] = "bogus_header"
            l_hdr[hdr_idx] = "\t".join(hc)
            with self.subTest(tool=label, mode="header_rename"):
                with self.assertRaises(err_cls):
                    mod.parse_tsv_text("\n".join(l_hdr) + "\n", expected_cols=mod.TSV_COLS)
            # Extra column
            l_ex = list(lines)
            for i in range(hdr_idx, len(l_ex)):
                if l_ex[i].strip() and not l_ex[i].startswith("#"):
                    l_ex[i] += "\textra"
            with self.subTest(tool=label, mode="extra_column"):
                with self.assertRaises(err_cls):
                    mod.parse_tsv_text("\n".join(l_ex) + "\n", expected_cols=mod.TSV_COLS)
            # Reordered columns
            l_ro = list(lines)
            for i in range(hdr_idx, len(l_ro)):
                if l_ro[i].strip() and not l_ro[i].startswith("#"):
                    cs = l_ro[i].split("\t")
                    cs[0], cs[1] = cs[1], cs[0]
                    l_ro[i] = "\t".join(cs)
            with self.subTest(tool=label, mode="reordered_columns"):
                with self.assertRaises(err_cls):
                    mod.parse_tsv_text("\n".join(l_ro) + "\n", expected_cols=mod.TSV_COLS)
            # Trailing tab on row
            l_tb = list(lines)
            l_tb[hdr_idx + 1] += "\tgarbage"
            with self.subTest(tool=label, mode="trailing_tab"):
                with self.assertRaises(err_cls):
                    mod.parse_tsv_text("\n".join(l_tb) + "\n", expected_cols=mod.TSV_COLS)

    def test_subprocess_under_python_O_pass_and_fail(self) -> None:
        # 1. Real repo passes under python -O
        res_ok = subprocess.run(
            [sys.executable, "-O", str(TOOLS_DIR / "v3_source_gap_audit.py"), "--check"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
        self.assertIn("OK v3_source_gap_audit", res_ok.stdout)

        # 2. Mutated copy omitting 0x3b7dd0 FAILS under python -O
        with tempfile.TemporaryDirectory() as td:
            fx, reg = copy_sandbox(Path(td))
            drop_tsv_row(reg, "addr", "0x3b7dd0")
            res_fail = subprocess.run(
                [
                    sys.executable,
                    "-O",
                    str(TOOLS_DIR / "v3_source_gap_audit.py"),
                    "--check",
                    "--skip-live-src",
                    "--fixtures-dir",
                    str(fx),
                    "--registry",
                    str(reg),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(res_fail.returncode, 0)
            self.assertIn("0x3b7dd0", res_fail.stderr)


if __name__ == "__main__":
    unittest.main()
