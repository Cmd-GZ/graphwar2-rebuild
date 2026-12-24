#!/usr/bin/env python3
"""Unit tests for `re/tools/check_evidence_ledgers.py`, including 1-byte negative controls."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent.parent
FIXTURES_DIR = REPO_ROOT / "re" / "fixtures"
LINUX_SO = REPO_ROOT / ".reference" / "game" / "libgraphwarrust.so"

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_evidence_ledgers as cel  # noqa: E402

LEDGER_FILES = (
    "c08_adjudications.tsv",
    "triage_248_audit.tsv",
    "global_triage_entries.tsv",
    "global_triage.tsv",
    "level_shims.tsv",
    "campaign_callbacks.tsv",
    "cross_platform_helpers.tsv",
    "audit194_g1_typeid.tsv",
    "audit194_g2_mgrdrop.tsv",
    "audit194_g3_fdesplit.tsv",
    "audit194_g4_dropmutex.tsv",
    "audit194_g5_hashbrown.tsv",
    "audit194_g6_libs.tsv",
    "unknown_b_core.tsv",
    "unknown_b_std.tsv",
    "unknown_b_weak.tsv",
    "unknown_c_mid.tsv",
    "unknown_c_edge.tsv",
)


def copy_ledgers(dst: Path) -> Path:
    for name in LEDGER_FILES:
        shutil.copy2(FIXTURES_DIR / name, dst / name)
    return dst


def mutate_tsv_row(path: Path, key_col: str, key_val: str, col: str, new_val: str) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    headers = None
    out = []
    changed = False
    for line in lines:
        if not line.strip() or line.startswith("#"):
            out.append(line)
            continue
        cells = line.split("\t")
        if headers is None:
            headers = cells
            out.append(line)
            continue
        if cells[headers.index(key_col)] == key_val:
            cells[headers.index(col)] = new_val
            changed = True
            out.append("\t".join(cells))
        else:
            out.append(line)
    if not changed:
        raise AssertionError(f"row {key_col}={key_val} not found in {path}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


class TestCheckEvidenceLedgers(unittest.TestCase):
    elf_index = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.elf_index = cel.load_elf_index(LINUX_SO, TOOLS_DIR)

    def test_positive_real_fixtures_pass(self) -> None:
        errors, summary = cel.validate_ledgers(FIXTURES_DIR, self.elf_index)
        self.assertEqual(errors, [], f"unexpected errors: {errors}")
        self.assertEqual(summary["fdes"], 13430)
        self.assertEqual(summary["c08_rows"], 261)
        self.assertEqual(summary["t248_rows"], 248)
        self.assertEqual(summary["gte_rows"], 132)
        self.assertEqual(summary["gt_real_missing"], 0)
        self.assertEqual(summary["audit194_rows"], 194)
        self.assertEqual(summary["unknown_b_rows"], 121)
        self.assertEqual(summary["unknown_c_rows"], 264)
        self.assertEqual(summary["cph_rows"], 24)

    def test_helper_locations_must_point_to_the_named_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = copy_ledgers(Path(tmp)) / "cross_platform_helpers.tsv"
            mutate_tsv_row(path, "method", "get_texture_loader", "rebuild_call_sites",
                           "src/graphwar_root_node.rs:1, src/graphwar_setup_control.rs:999999")
            mutate_tsv_row(path, "method", "get_player_config", "notes",
                           "Defined at src/graphwar_root_node.rs:1")
            mutate_tsv_row(path, "method", "get_graphwar_backend", "rebuild_status", "stale")
            errors = []
            cel.validate_cross_platform_helpers(path, errors, root=REPO_ROOT)
            self.assertEqual(sum("stale call to get_texture_loader" in e for e in errors), 2)
            self.assertTrue(any("stale definition for get_player_config" in e for e in errors))
            self.assertTrue(any("rebuild_status=kept-wired" in e for e in errors))

    def test_negative_c08_fde_end_off_by_one_byte(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            # 0x478010 true FDE is 0x478010..0x4780be (sz=0xae); corrupt end by +1 byte
            mutate_tsv_row(fx / "c08_adjudications.tsv", "x86_addr", "0x478010", "fde_end", "0x4780bf")
            mutate_tsv_row(fx / "c08_adjudications.tsv", "x86_addr", "0x478010", "fde_size", "0xaf")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("0x478010" in e and "structured FDE" in e for e in errors), errors)

    def test_negative_c08_prose_fde_off_by_one_byte(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            p = fx / "c08_adjudications.tsv"
            txt = p.read_text(encoding="utf-8")
            self.assertIn("FDE=0x477fa0..0x478008(0x68)", txt)
            p.write_text(
                txt.replace("FDE=0x477fa0..0x478008(0x68)", "FDE=0x477fa0..0x478007(0x67)", 1),
                encoding="utf-8",
            )
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("0x477fa0" in e and "machine_evidence FDE" in e for e in errors), errors)

    def test_negative_c08_structured_location_line_off_by_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            # 0x478010 true Location is src/graphwar_game_state_manager.rs:203:26 -> corrupt to 204:26
            mutate_tsv_row(
                fx / "c08_adjudications.tsv",
                "x86_addr",
                "0x478010",
                "locations",
                "src/graphwar_game_state_manager.rs:204:26",
            )
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("0x478010" in e and "structured locations" in e for e in errors), errors)

    def test_negative_c08_prose_location_line_off_by_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            p = fx / "c08_adjudications.tsv"
            txt = p.read_text(encoding="utf-8")
            self.assertIn("src/graphwar_texture_loader.rs:145:47 (@0x4c1d41)", txt)
            p.write_text(
                txt.replace(
                    "src/graphwar_texture_loader.rs:145:47 (@0x4c1d41)",
                    "src/graphwar_texture_loader.rs:146:47 (@0x4c1d41)",
                    1,
                ),
                encoding="utf-8",
            )
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("0x4c1ae0" in e and "prose Location" in e for e in errors), errors)

    def test_negative_c08_got_slot_and_caller_corrupted_by_one_byte(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "c08_adjudications.tsv", "x86_addr", "0x477fa0", "got_slots", "0x9bb059")
            mutate_tsv_row(fx / "c08_adjudications.tsv", "x86_addr", "0x3caa20", "callers", "0x4754c1")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("0x477fa0" in e and "got_slots" in e for e in errors), errors)
            self.assertTrue(any("0x3caa20" in e and "callers" in e for e in errors), errors)

    def test_negative_triage_248_fde_end_off_by_one_byte(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "triage_248_audit.tsv", "addr", "0x37f7f0", "fde_end", "0x37f902")
            mutate_tsv_row(fx / "triage_248_audit.tsv", "addr", "0x37f7f0", "fde_size", "0x112")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("triage_248_audit.tsv" in e and "0x37f7f0" in e for e in errors), errors)

    def test_negative_global_triage_entries_fde_end_off_by_one_byte(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "global_triage_entries.tsv", "linux", "0x3a22f0", "end", "0x3a2e0d")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(
                any("global_triage_entries.tsv" in e and "0x3a22f0" in e for e in errors), errors
            )

    def test_negative_three_table_linkage_broken(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            # Remove one member of the historical candidate set from L6-audit194-*.
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x37f7f0", "cls", "unknown")
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x37f7f0", "layer", "L-none")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("3-table linkage mismatch" in e for e in errors), errors)

    def test_same_count_swap_with_library(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x37f7f0", "cls", "unknown")
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x37f7f0", "layer", "L-none")
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x47e180", "cls", "real-missing")
            errors, summary = cel.validate_ledgers(fx, self.elf_index)
            self.assertEqual(summary["gt_real_missing"], 1)
            self.assertTrue(any("missing_in_gt=['0x37f7f0']" in e for e in errors), errors)
            self.assertTrue(any("library addresses still" in e for e in errors), errors)

    def test_audit194_cls_sub_and_tsv_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x47aae0", "sub", "spec-hash")
            mutate_tsv_row(fx / "audit194_g3_fdesplit.tsv", "addr", "0x47b940", "proposed_cls", "na:std-mono")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("audit194 entry at 0x47aae0" in e for e in errors), errors)
            self.assertTrue(any("audit194 entry at 0x47b940" in e for e in errors), errors)

    def test_unknown_bc_cls_sub_and_missing_row_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x438220", "sub", "entry:no-loc")
            mutate_tsv_row(fx / "unknown_b_std.tsv", "addr", "0x39ef30", "cls", "na:other")
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x4801ad", "layer", "L-none")
            # Drop one row from unknown_c_edge.tsv to verify exact-count guard
            edge_path = fx / "unknown_c_edge.tsv"
            edge_lines = edge_path.read_text(encoding="utf-8").splitlines()
            dropped = [ln for ln in edge_lines if not ln.startswith("0x485c10\t")]
            self.assertEqual(len(dropped), len(edge_lines) - 1)
            edge_path.write_text("\n".join(dropped) + "\n", encoding="utf-8")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("unknown_bc entry at 0x438220" in e for e in errors), errors)
            self.assertTrue(any("unknown_bc entry at 0x39ef30" in e for e in errors), errors)
            self.assertTrue(any("Unexpected" in e or "unexpected L6-unknown-c starts" in e for e in errors), errors)
            self.assertTrue(any("unknown_c_edge.tsv expected 97 rows" in e for e in errors), errors)

    def test_drain_does_not_identify_a_splice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            path = fx / "global_triage.tsv"
            for addr in ("0x3be7d0", "0x3c7630"):
                mutate_tsv_row(path, "addr", addr, "name", "Drain<FunctionToken>")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertEqual(sum("incorrect mutation specialization" in e for e in errors), 2, errors)

    def test_clap_parser_type_and_recursive_command_drop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            path = fx / "global_triage.tsv"
            mutate_tsv_row(path, "addr", "0x3c0b00", "name", cel.argument_helpers.NAMES[0x3C0BE0])
            mutate_tsv_row(path, "addr", "0x3c9280", "sub", "struct:sortmono")
            mutate_tsv_row(path, "addr", "0x3cca90", "evid", "unknown Command field")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            for addr in (0x3c0b00, 0x3c9280, 0x3cca90):
                self.assertTrue(any(f"clap helper at {addr:#x}" in e for e in errors), errors)

    def test_level_adapters_keep_identity_and_shared_terrain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            path = fx / "global_triage.tsv"
            mutate_tsv_row(path, "addr", "0x4af550", "name",
                           cel.level_shims.identities(fx)[0x4af600]["name"])
            mutate_tsv_row(path, "addr", "0x4af5b0", "evid", "terrain 6")
            mutate_tsv_row(path, "addr", "0x47b4b0", "sub", "closure-in-fn")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            for pc in (0x4af550, 0x4af5b0, 0x47b4b0):
                self.assertTrue(any(f"level adapter at {pc:#x}" in e for e in errors), errors)

    def test_swapped_process_and_user_argument_collectors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            path = fx / "global_triage.tsv"
            mutate_tsv_row(path, "addr", "0x3c0030", "name", cel.ARG_COLLECTORS[0x3BFB50])
            mutate_tsv_row(path, "addr", "0x3bfb50", "name", cel.ARG_COLLECTORS[0x3C0030])
            errors, summary = cel.validate_ledgers(fx, self.elf_index)
            self.assertEqual(summary["gt_real_missing"], 0)
            for addr in cel.ARG_COLLECTORS:
                self.assertTrue(any(f"startup collector at {addr:#x}" in e for e in errors), errors)

    def test_swapped_trajectory_and_owner_collectors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            path = fx / "global_triage.tsv"
            mutate_tsv_row(path, "addr", "0x3be540", "evid",
                           "GraphwarFunctionManager::get_active_functions_on_tick_no_fade 的 tools/function_collectors.py")
            mutate_tsv_row(path, "addr", "0x3bf620", "layer", "L4-prop")
            mutate_tsv_row(path, "addr", "0x3bf010", "evid", "FunctionDrawer::get_all_functions 的 tools/function_collectors.py")
            mutate_tsv_row(path, "addr", "0x3bf230", "sub", "spec-hash")
            mutate_tsv_row(path, "addr", "0x3c03b0", "evid",
                           "GraphwarTurnData::get_current_turn_soldiers 的 tools/turn_lists.py")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            for fragment in ("collector identity at 0x3be540", "Unexpected L6-collect starts",
                             "collector identity at 0x3bf230", "collector identity at 0x3bf010",
                             "collector identity at 0x3c03b0"):
                self.assertTrue(any(fragment in e for e in errors), errors)

    def test_ban_lookup_and_helper_identities(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "global_triage_entries.tsv", "linux", "0x44e820", "android", "0x408464")
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x44e820", "name", "get_chat_texture")
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x43de50", "name", "contains")
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x47e180", "layer", "L6-entry")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            for fragment in ("wrong ban lookup", "wrong game identity", "library identity at 0x43de50",
                             "Unexpected L6-ban starts"):
                self.assertTrue(any(fragment in e for e in errors), errors)

    def test_cli_help_and_negative_exit_code(self) -> None:
        help_res = subprocess.run(
            [sys.executable, str(TOOLS_DIR / "check_evidence_ledgers.py"), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        self.assertIn("--check", help_res.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            # 1-byte corruption via full CLI subprocess MUST return exit code 1
            mutate_tsv_row(fx / "c08_adjudications.tsv", "x86_addr", "0x4c1ae0", "fde_end", "0x4c1e3c")
            res = subprocess.run(
                [
                    sys.executable,
                    str(TOOLS_DIR / "check_evidence_ledgers.py"),
                    "--check",
                    "--fixtures-dir",
                    str(fx),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 1, f"expected exit 1, got {res.returncode}: {res.stdout}\n{res.stderr}")
            self.assertIn("0x4c1ae0", res.stderr)


if __name__ == "__main__":
    unittest.main()
