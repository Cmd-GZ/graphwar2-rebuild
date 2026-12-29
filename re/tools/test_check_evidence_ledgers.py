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

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_evidence_ledgers as cel  # noqa: E402
import unknown_b_std as ubs  # noqa: E402

LINUX_SO = cel.default_reference_dir(REPO_ROOT) / "game" / "libgraphwarrust.so"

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
    "v2_task_b_review.tsv",
    "v2_task_c1_intersect.tsv",
    "v2_task_c23_parents.tsv",
    "v2_task_c48_offdenom.tsv",
    "v2_task_d12_calls.tsv",
    "v2_task_d34_calls_lea.tsv",
    "v2_task_e13_short.tsv",
    "v2_task_e2_short.tsv",
    "v2_task_f_c5missed.tsv",
    "v2_task_g13_preclass.tsv",
    "v2_task_g46_preclass.tsv",
    "v2_task_h_missing_fdes.tsv",
    "v3_task_a2_offdenom_overlap.tsv",
    "v3_task_a3_970_audit.tsv",
    "v3_task_b1_43c3c0.tsv",
    "v3_task_c134_splits_sort_gu.tsv",
    "v3_task_c2_reexposed.tsv",
    "v3_task_d_short14.tsv",
    "v3_task_e_openh264.tsv",
    "v3_task_e_cppabi.tsv",
    "v3_task_e_ruststd.tsv",
    "v3_task_e_gdext.tsv",
    "v3_task_e_net.tsv",
    "v3_task_e_ring.tsv",
    "v3_task_e_clap_regex.tsv",
    "v3_task_e_other.tsv",
    "v3_task_f1_hrest_2hop.tsv",
    "v3_task_f2_hrest_rest.tsv",
    "teamwork_followup.tsv",
    "entry_review.tsv",
    "fde_review.tsv",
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
    ubs_elf = None
    ubs_callers = None
    ubs_xp = None
    ubs_by_addr = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.elf_index = cel.load_elf_index(LINUX_SO, TOOLS_DIR)
        cls.ubs_elf = ubs.ElfImage(LINUX_SO)
        cls.ubs_callers = cls.ubs_elf.scan_callers({s.addr for s in ubs.SPECS})
        cls.ubs_xp = ubs._get_default_xp()
        cls.ubs_by_addr = {s.addr: s for s in ubs.SPECS}

    def test_positive_real_fixtures_pass(self) -> None:
        errors, summary = cel.validate_ledgers(FIXTURES_DIR, self.elf_index)
        self.assertEqual(errors, [], f"unexpected errors: {errors}")
        self.assertEqual(summary["fdes"], 13430)
        self.assertEqual(summary["c08_rows"], 261)
        self.assertEqual(summary["t248_rows"], 248)
        self.assertEqual(summary["gte_rows"], 133)
        self.assertEqual(summary["gt_real_missing"], 0)
        self.assertEqual(summary["audit194_rows"], 194)
        self.assertEqual(summary["unknown_b_rows"], 115)
        self.assertEqual(summary["unknown_c_rows"], 264)
        self.assertEqual(summary["v2_in_denom_rows"], 970)
        self.assertEqual(summary["v2_off_denom_rows"], 1557)
        self.assertEqual(summary["v2_off_denom_unique_rows"], 1545)
        self.assertEqual(summary["v2_off_denom_overlap_rows"], 12)
        self.assertEqual(summary["v2_src_gaps"], 5)
        self.assertEqual(summary["v3_in_denom_rows"], 1666)
        self.assertEqual(summary["v3_live_rows"], 1654)
        self.assertEqual(summary["fde_review_rows"], 219)
        self.assertEqual(summary["v3_off_denom_rows"], 1322)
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

    def test_get_data_calls_must_match_the_manager(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = copy_ledgers(Path(tmp)) / "cross_platform_helpers.tsv"
            _, rows = cel.read_tsv_rows(path)
            sites = {r["owner"]: r["rebuild_call_sites"] for _, r in rows if r["method"] == "get_data"}
            self.assertEqual(len(set(sites.values())), 6)
            for left, right in [("Function", "Team"), ("PlanePos", "Turn"), ("Obstacle", "Life")]:
                mutate_tsv_row(path, "owner", f"Graphwar{left}Manager", "rebuild_call_sites",
                               sites[f"Graphwar{right}Manager"])
            errors = []
            cel.validate_cross_platform_helpers(path, errors, root=REPO_ROOT)
            self.assertEqual(sum("wrong get_data receiver" in e for e in errors), 3, errors)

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

    def test_v2_missing_verdict_cannot_replace_live_effect_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x4eb2c0", "cls", "real-missing")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("L6-v2-d12 entry at 0x4eb2c0" in e for e in errors), errors)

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
            self.assertTrue(any("L6-v2-task-b entry at 0x438220" in e for e in errors), errors)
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

    def test_a2_case1_swap_concrete_symbol_only_fails_layer1_and_layer2(self) -> None:
        """A2 Case 1: Swapping ONLY concrete_symbol (0x3b76c0 <-> 0x3b7920, plus other groups)
        MUST fail BOTH Layer 1 (cross-table linkage) AND Layer 2 (original-binary verifier)."""
        srv_sym = "core::ptr::drop_in_place<core::option::Option<graphwarrust::graphwar_game_server::GraphwarGameServer>>"
        rep_sym = "core::ptr::drop_in_place<core::option::Option<graphwarrust::graphwar_replay_player::GraphwarReplayPlayer>>"

        # Layer 1: swap ONLY concrete_symbol in unknown_b_std.tsv
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "unknown_b_std.tsv", "addr", "0x3b76c0", "concrete_symbol", rep_sym)
            mutate_tsv_row(fx / "unknown_b_std.tsv", "addr", "0x3b7920", "concrete_symbol", srv_sym)
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("unknown_bc entry at 0x3b76c0" in e for e in errors), errors)
            self.assertTrue(any("unknown_bc entry at 0x3b7920" in e for e in errors), errors)

        # Layer 1: swap ONLY concrete_symbol in unknown_b_weak.tsv and audit194_g2_mgrdrop.tsv
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(
                fx / "unknown_b_weak.tsv", "addr", "0x8dbdd0", "concrete_symbol",
                "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&&str> (godot-ffi CGU)",
            )
            mutate_tsv_row(
                fx / "audit194_g2_mgrdrop.tsv", "addr", "0x5215a0", "concrete_symbol",
                "core::ptr::drop_in_place<graphwarrust::graphwar_game_server::GraphwarGameServer>",
            )
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("unknown_bc entry at 0x8dbdd0" in e for e in errors), errors)
            self.assertTrue(any("audit194 entry at 0x5215a0" in e for e in errors), errors)

        # Layer 2: swap ONLY concrete_symbol on 0x3b76c0 / 0x3b7920 in unknown_b_std.verify_one
        import dataclasses
        bad_srv = dataclasses.replace(self.ubs_by_addr[0x3B76C0], concrete_symbol=rep_sym)
        bad_rep = dataclasses.replace(self.ubs_by_addr[0x3B7920], concrete_symbol=srv_sym)
        with self.assertRaises(AssertionError):
            ubs.verify_one(self.ubs_elf, bad_srv, self.ubs_callers, self.ubs_xp)
        with self.assertRaises(AssertionError):
            ubs.verify_one(self.ubs_elf, bad_rep, self.ubs_callers, self.ubs_xp)

    def test_a2_case2_swap_global_triage_name_only_fails_layer1(self) -> None:
        """A2 Case 2: Swapping ONLY global_triage.tsv `name` (across Task B std/core/weak,
        Task C mid/edge, and Audit-194) MUST fail Layer 1 (validate_three_table_linkage)."""
        srv_sym = "core::ptr::drop_in_place<core::option::Option<graphwarrust::graphwar_game_server::GraphwarGameServer>>"
        rep_sym = "core::ptr::drop_in_place<core::option::Option<graphwarrust::graphwar_replay_player::GraphwarReplayPlayer>>"
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            gt = fx / "global_triage.tsv"
            mutate_tsv_row(gt, "addr", "0x3b76c0", "name", rep_sym)
            mutate_tsv_row(gt, "addr", "0x3b7920", "name", srv_sym)
            mutate_tsv_row(gt, "addr", "0x461ef0", "name",
                           "<godot_cell::guards::InaccessibleGuard<graphwarrust::graphwar_button::GraphwarButton>>::new")
            mutate_tsv_row(gt, "addr", "0x4801ad", "name", "mid-insn(0x4801a0..0x4801b8, +2@0x4801ab)")
            mutate_tsv_row(gt, "addr", "0x94eb50", "name",
                           "glibc libc_nonshared.a::fstat64 wrapper (edi=1 -> jmp __fxstat64@plt)")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            for addr_s in ("0x3b76c0", "0x3b7920", "0x461ef0", "0x4801ad", "0x94eb50"):
                self.assertTrue(any(f"unknown_bc entry at {addr_s}" in e for e in errors), (addr_s, errors))

    def test_a2_case3_synchronized_wrong_name_distinguishes_layer1_vs_layer2(self) -> None:
        """A2 Case 3: Synchronously swapping BOTH unknown_b_std.tsv concrete_symbol AND
        global_triage.tsv name (0x3b76c0 <-> 0x3b7920):
          - Layer 1 (cross-table consistency: check_evidence_ledgers) sees consistent tables;
          - Layer 2 (original-binary truth: unknown_b_std.verify_one) MUST reject the wrong names!"""
        srv_sym = "core::ptr::drop_in_place<core::option::Option<graphwarrust::graphwar_game_server::GraphwarGameServer>>"
        rep_sym = "core::ptr::drop_in_place<core::option::Option<graphwarrust::graphwar_replay_player::GraphwarReplayPlayer>>"
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "unknown_b_std.tsv", "addr", "0x3b76c0", "concrete_symbol", rep_sym)
            mutate_tsv_row(fx / "unknown_b_std.tsv", "addr", "0x3b7920", "concrete_symbol", srv_sym)
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x3b76c0", "name", rep_sym)
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x3b7920", "name", srv_sym)
            # Layer 1 checks cross-table consistency ONLY -> 0 cross-table errors
            l1_errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertEqual(l1_errors, [], f"Layer 1 should accept consistent synchronized tables, got: {l1_errors}")

            # Layer 2 checks original binary + cross-platform witnesses -> MUST REJECT!
            import dataclasses
            for a, wrong_sym in ((0x3B76C0, rep_sym), (0x3B7920, srv_sym)):
                with self.assertRaises(AssertionError):
                    ubs.verify_one(
                        self.ubs_elf,
                        dataclasses.replace(self.ubs_by_addr[a], concrete_symbol=wrong_sym),
                        self.ubs_callers,
                        self.ubs_xp,
                    )

    def test_a2_case4_wrong_parent_module_grade_and_generic_arg(self) -> None:
        """A2 Case 4: Wrong parent FDE, wrong module, wrong evidence grade, and wrong generic arg
        MUST be rejected at Layer 1 and/or Layer 2."""
        # 4a. Wrong parent FDE in unknown_c_mid.tsv and unknown_c_edge.tsv
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "unknown_c_mid.tsv", "addr", "0x4801ad", "parent_fde_lo", "0x480190")
            mutate_tsv_row(fx / "unknown_c_edge.tsv", "addr", "0x485c10", "parent_fde", "0x485b00..0x485d1b")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("0x4801ad" in e and "parent FDE" in e for e in errors), errors)
            self.assertTrue(any("0x485c10" in e and "parent_fde" in e for e in errors), errors)

        # 4b. Wrong module on closure:recovered (0x438220, now owned by L6-v2-task-b) in global_triage.tsv
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x438220", "module", "src/graphwar_game_server.rs")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("L6-v2-task-b entry at 0x438220" in e for e in errors), errors)

        # 4c. Wrong evidence grade (mismatching grade in evid AND forbidden '推断' in resolved ledger)
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "unknown_b_std.tsv", "addr", "0x3b76c0", "evidence_grade", "逐位")
            mutate_tsv_row(fx / "unknown_b_weak.tsv", "addr", "0x3d09f0", "evidence_grade", "推断")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("unknown_bc entry at 0x3b76c0" in e for e in errors), errors)
            self.assertTrue(any("0x3d09f0" in e and "invalid grade='推断'" in e for e in errors), errors)

        # 4d. Wrong generic argument, wrong owner_or_caller, grade overclaim, & partial tamper in Layer 2
        import dataclasses
        wrong_gen_srv = dataclasses.replace(
            self.ubs_by_addr[0x3B76C0],
            concrete_symbol="core::ptr::drop_in_place<core::option::Option<graphwarrust::graphwar_game_client::GraphwarGameClient>>",
        )
        wrong_gen_rehash = dataclasses.replace(
            self.ubs_by_addr[0x4872E0],
            concrete_symbol=self.ubs_by_addr[0x488BE0].concrete_symbol,
        )
        wrong_owner_rehash = dataclasses.replace(
            self.ubs_by_addr[0x48A990],
            owner_or_caller="0x43e500 <- 0x4785f0 (src/wrong_module.rs:221)",
        )
        wrong_grade_srv = dataclasses.replace(
            self.ubs_by_addr[0x3B76C0],
            evidence_grade="逐位",
        )
        wrong_partial_arc = dataclasses.replace(
            self.ubs_by_addr[0x43D1C0],
            concrete_symbol=self.ubs_by_addr[0x43D1C0].concrete_symbol.replace("<=8B no-drop", "<=999B bogus"),
        )
        for bad_spec in (wrong_gen_srv, wrong_gen_rehash, wrong_owner_rehash, wrong_grade_srv, wrong_partial_arc):
            with self.assertRaises(AssertionError):
                ubs.verify_one(self.ubs_elf, bad_spec, self.ubs_callers, self.ubs_xp)

    def test_a2_case5_positive_controls_icf_multitype_and_partial_inner_types(self) -> None:
        """A2 Case 5: Legitimate closed-ICF multi-type sets AND partial/undetermined inner types
        MUST pass BOTH Layer 1 (check_evidence_ledgers) AND Layer 2 (unknown_b_std.verify_one)."""
        # Layer 1: real committed fixtures pass with closed-ICF and partial rows present
        errors, _ = cel.validate_ledgers(FIXTURES_DIR, self.elf_index)
        self.assertEqual(errors, [])

        # Layer 2: verify closed-ICF (0x460ad0, 0x4846d0) and partial/undetermined (0x43d1c0, 0x460c20) pass
        for icf_addr in (0x460AD0, 0x4846D0):
            self.assertEqual(self.ubs_by_addr[icf_addr].inner_certainty, "closed-icf")
            ubs.verify_one(self.ubs_elf, self.ubs_by_addr[icf_addr], self.ubs_callers, self.ubs_xp)
        for partial_addr in (0x43D1C0, 0x460C20):
            self.assertEqual(self.ubs_by_addr[partial_addr].inner_certainty, "partial")
            ubs.verify_one(self.ubs_elf, self.ubs_by_addr[partial_addr], self.ubs_callers, self.ubs_xp)

    def test_a4_trailing_tab_and_empty_ledger_rejected(self) -> None:
        """A4: Trailing tab (git diff --check violation) and empty/truncated ledgers MUST be rejected."""
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            # Inject trailing tab on unknown_b_weak.tsv (reproducing historical empty trailing column bug)
            p = fx / "unknown_b_weak.tsv"
            lines = p.read_text(encoding="utf-8").splitlines()
            lines[1] = lines[1][:-1]  # remove '-' leaving trailing '\t'
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("trailing whitespace/tab" in e for e in errors), errors)

        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            # Non-dash unresolved_reason on a resolved row MUST fail Layer 1
            mutate_tsv_row(fx / "unknown_b_weak.tsv", "addr", "0x3d09f0", "unresolved_reason", "bogus_reason")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("0x3d09f0" in e and "unresolved_reason" in e for e in errors), errors)

        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            # Empty data ledger (header only) MUST fail, never silent-pass!
            p = fx / "unknown_b_std.tsv"
            header = p.read_text(encoding="utf-8").splitlines()[0]
            p.write_text(header + "\n", encoding="utf-8")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("unknown_b_std.tsv expected 66 rows, got 0" in e for e in errors), errors)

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

    def test_v2_ledger_tamper_preclass_and_offdenom_leakage_rejected(self) -> None:
        """Campaign v2 negative tests: tampering a resolved v2 row, leaking a preclass row
        into global_triage.tsv, or leaking an off-denom FDE address MUST be rejected."""
        # 1. Tamper resolved v2_task_d12_calls.tsv cls (0x4eb2c0 real-missing -> na:other)
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "v2_task_d12_calls.tsv", "addr", "0x4eb2c0", "cls", "na:other")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("L6-v2-d12 entry at 0x4eb2c0" in e for e in errors), errors)

        # 2. Leak a preclass row from v2_task_g13_preclass.tsv (0x3b7460) into L6-v2-g13
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x3b7460", "cls", "na:gdext-glue")
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x3b7460", "layer", "L6-v2-g13")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("v2 preclass/unknown leakage" in e and "0x3b7460" in e for e in errors), errors)

        # 3. Leak an in-denominator Ghidra address into off-denom ledger v2_task_c1_intersect.tsv
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            p = fx / "v2_task_c1_intersect.tsv"
            lines = p.read_text(encoding="utf-8").splitlines()
            cells = lines[1].split("\t")
            cells[0] = "0x3a22f0"  # in-denominator Ghidra start
            lines[1] = "\t".join(cells)
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("v2 off-denom leakage" in e and "0x3a22f0" in e for e in errors), errors)

        # 4. Undo the post-v3 promotion while leaving the historical row intact.
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x4b9490", "cls", "real-missing")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("non-248 real-missing set" in e for e in errors), errors)
            self.assertTrue(any("L6-v2-d34 entry at 0x4b9490" in e for e in errors), errors)

    def test_v2_signal_name_stays_historical_only(self) -> None:
        for file, field, before, after in (
            ("global_triage.tsv", "name", "handle_interrupt", "signal_handler"),
            ("v2_task_d34_calls_lea.tsv", "concrete_symbol", "signal_handler", "handle_interrupt"),
        ):
            with self.subTest(file=file), tempfile.TemporaryDirectory() as tmp:
                fx = copy_ledgers(Path(tmp))
                path = fx / file
                _, rows = cel.read_tsv_rows(path)
                symbol, = (r[field] for _, r in rows if r["addr"] == "0x4b9490")
                self.assertIn(before, symbol)
                mutate_tsv_row(path, "addr", "0x4b9490", field, symbol.replace(before, after))
                errors, _ = cel.validate_ledgers(fx, self.elf_index)
                self.assertTrue(any("0x4b9490" in e and "L6-v2-d34" in e for e in errors), errors)

    def test_v3_a2_unexpected_cross_table_offdenom_duplicate_rejected(self) -> None:
        """Task A2 Neg 1: Re-using an off-denom FDE from C1 inside C48 (replacing a distinct
        C48 row so per-table counts stay unchanged) MUST be caught by global cross-table seen_off."""
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            c48 = fx / "v2_task_c48_offdenom.tsv"
            # Replace 0x37cbf0 with 0x4dad50 (which already lives in v2_task_c1_intersect.tsv)
            mutate_tsv_row(c48, "addr", "0x37cbf0", "fde_end", "0x4dae5a")
            mutate_tsv_row(c48, "addr", "0x37cbf0", "fde_size", "266")
            mutate_tsv_row(c48, "addr", "0x37cbf0", "addr", "0x4dad50")
            errors, summary = cel.validate_ledgers(fx, self.elf_index)
            self.assertEqual(summary["v2_off_denom_rows"], 1557)
            self.assertEqual(summary["v2_off_denom_unique_rows"], 1544)
            self.assertTrue(any("cross-table duplicate" in e and "0x4dad50" in e for e in errors), errors)
            self.assertTrue(any("unique addrs 1544 != 1545" in e for e in errors), errors)

    def test_v3_a2_contradictory_attribution_on_overlap_rejected(self) -> None:
        """Task A2 Neg 2: Contradictory attribution between Task F and Task H on an overlapping
        address (both unsynchronized and synchronized with the overlap ledger) MUST be rejected."""
        # 2a. Unsynchronized: mutate Task H struct_family on 0x39ef10 (F says fmt::Error Debug)
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "v2_task_h_missing_fdes.tsv", "fde_start", "0x39ef10", "struct_family", "weak_caller_vtable_fn")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("contradictory attribution" in e and "0x39ef10" in e for e in errors), errors)

        # 2b. Synchronized: mutate BOTH Task H AND v3_task_a2_offdenom_overlap.tsv -> semantic check catches it
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "v2_task_h_missing_fdes.tsv", "fde_start", "0x39ef10", "struct_family", "weak_caller_vtable_fn")
            mutate_tsv_row(fx / "v3_task_a2_offdenom_overlap.tsv", "addr", "0x39ef10", "task_h_struct_family", "weak_caller_vtable_fn")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("contradictory attribution" in e and "0x39ef10" in e and "conflicts with" in e for e in errors), errors)

        # 2c. Marking identity_agreement=conflict in overlap ledger MUST be rejected
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "v3_task_a2_offdenom_overlap.tsv", "addr", "0x3e6170", "identity_agreement", "conflict")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("contradictory attribution" in e and "0x3e6170" in e for e in errors), errors)

        # 2d. Downgrading effective_verdict or masking verdict_strength_status on 0x3e6170 MUST be rejected
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "v3_task_a2_offdenom_overlap.tsv", "addr", "0x3e6170", "verdict_strength_status", "both-resolved")
            mutate_tsv_row(fx / "v3_task_a2_offdenom_overlap.tsv", "addr", "0x91e1d0", "effective_verdict", "preclass")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("contradictory attribution" in e and "0x3e6170" in e for e in errors), errors)
            self.assertTrue(any("contradictory attribution" in e and "0x91e1d0" in e for e in errors), errors)

    def test_v3_a2_forged_non_fde_address_and_wrong_boundary_rejected(self) -> None:
        """Task A2 Neg 3 & 4: Forged non-FDE address and off-by-1 FDE boundary in off-denom ledgers MUST fail."""
        # Neg 3: Forged non-FDE interior address (0x4dad51 inside 0x4dad50..0x4dae5a)
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "v2_task_c1_intersect.tsv", "fde_start", "0x4dad50", "fde_start", "0x4dad51")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("0x4dad51" in e and "not an ELF FDE start" in e for e in errors), errors)

        # Neg 4: Wrong FDE end / size boundary on 0x3b7dd0 in C48 AND on 0x3e6170 in overlap ledger
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "v2_task_c48_offdenom.tsv", "addr", "0x3b7dd0", "fde_end", "0x3b80aa")
            mutate_tsv_row(fx / "v2_task_c48_offdenom.tsv", "addr", "0x3b7dd0", "fde_size", "730")
            mutate_tsv_row(fx / "v3_task_a2_offdenom_overlap.tsv", "addr", "0x3e6170", "fde_end", "0x3e6184")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("0x3b7dd0" in e and "fde_end" in e for e in errors), errors)
            self.assertTrue(any("0x3b7dd0" in e and "fde_size" in e for e in errors), errors)
            self.assertTrue(any("v3_task_a2_offdenom_overlap.tsv:0x3e6170" in e and "fde_end" in e for e in errors), errors)

    def test_v3_a1_omitted_src_gap_and_doc_sync_rejected(self) -> None:
        """Task A1 Neg 5: Any unregistered non-empty src_gap in any v2 ledger, stale gap registry,
        or permanent-doc omission of 0x3b7dd0 MUST be rejected."""
        # 5a. Inject an unrecorded src_gap in v2_task_c48_offdenom.tsv
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "v2_task_c48_offdenom.tsv", "addr", "0x3b7ca0", "src_gap", "synthetic_unrecorded_gap")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("v2 src_gap omission" in e and "0x3b7ca0" in e for e in errors), errors)

        # 5b. Inject an unrecorded has_missing_src_behavior in v2_task_f_c5missed.tsv
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "v2_task_f_c5missed.tsv", "fde_start", "0x39ef10", "has_missing_src_behavior", "true")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("v2 src_gap omission" in e and "0x39ef10" in e for e in errors), errors)

        # 5c. Silently clearing 0x3b7dd0 src_gap to none MUST trigger stale-registry error
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "v2_task_c48_offdenom.tsv", "addr", "0x3b7dd0", "src_gap", "none")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("v2 src_gap registry stale" in e and "0x3b7dd0" in e for e in errors), errors)

        # 5d. validate_v2_doc_sync passes on synced live REPO_ROOT docs,
        #     rejects §228 omission masked by a later §229 section or missing 00-status.md 1,545,
        #     and passes when all four permanent docs are synced.
        doc_errs: list[str] = []
        cel.validate_v2_doc_sync(REPO_ROOT, doc_errs)
        self.assertEqual(doc_errs, [], f"synced REPO_ROOT docs should pass validate_v2_doc_sync, got {doc_errs}")
        with tempfile.TemporaryDirectory() as tmp:
            docs_dir = Path(tmp) / "re" / "docs"
            docs_dir.mkdir(parents=True)
            (docs_dir / "06-verification.md").write_text(
                "## 228. Campaign v2\n0x438220 0x438830 0x4b9490 0x4eb2c0\n"
                "\n## 229. Later section\n0x3b7dd0 1,545\n",
                encoding="utf-8",
            )
            (docs_dir / "00-status.md").write_text("1,557 raw only\n", encoding="utf-8")
            (docs_dir / "HANDOVER.md").write_text("5 gaps incl. 0x3b7dd0\n", encoding="utf-8")
            (docs_dir / "CONFLICTS.md").write_text("5 gaps incl. 0x3b7dd0; 0x52da20 Connection::into_parts\n", encoding="utf-8")
            bleed_errs: list[str] = []
            cel.validate_v2_doc_sync(Path(tmp), bleed_errs)
            self.assertTrue(any("§228 omits source gap 0x3b7dd0" in e for e in bleed_errs), bleed_errs)
            self.assertTrue(any("00-status.md omits 1,545" in e for e in bleed_errs), bleed_errs)
            self.assertTrue(any("HANDOVER.md omits 1,545" in e for e in bleed_errs), bleed_errs)

            (docs_dir / "06-verification.md").write_text(
                "## 228. Campaign v2\n1,545 unique off-denom; 5 gaps: 0x3b7dd0 0x438220 0x438830 0x4b9490 0x4eb2c0\n",
                encoding="utf-8",
            )
            (docs_dir / "00-status.md").write_text("1,557 raw / 1,545 unique off-denom\n", encoding="utf-8")
            (docs_dir / "HANDOVER.md").write_text("1,545 unique off-denom; 5 gaps incl. 0x3b7dd0\n", encoding="utf-8")
            ok_errs: list[str] = []
            cel.validate_v2_doc_sync(Path(tmp), ok_errs)
            self.assertEqual(ok_errs, [], f"fixed docs should pass validate_v2_doc_sync, got {ok_errs}")

    def test_verified_m6_and_frozen_v3_must_agree(self) -> None:
        for file, addr, col, value, expected in (
            ("global_triage.tsv", "0x6b4480", "name", "wrong", "M6 ledger mismatch"),
            ("global_triage.tsv", "0x6b8700", "cls", "unknown", "M6 ledger mismatch"),
            ("global_triage.tsv", "0x860060", "layer", "L6-m6-extra", "v3 unknown leakage"),
            ("teamwork_followup.tsv", "0x9302b0", "role", "trunc", "M6 projection rejected"),
            ("global_triage.tsv", "0x884a40", "sub", "third-party", "Review ledger mismatch"),
            ("global_triage.tsv", "0x860020", "name", "Message::format", "v3 unknown leakage"),
            ("global_triage.tsv", "0x890228", "attributed", "entry", "Review ledger mismatch"),
            ("global_triage.tsv", "0x890228", "size_fde", "0x47", "Review FDE size mismatch"),
            ("global_triage.tsv", "0x6785a0", "size_fde", "0x1d6", "Review FDE size mismatch"),
            ("global_triage.tsv", "0x6a7bd6", "layer", "L6-review-io", "Review ledger mismatch"),
            ("global_triage.tsv", "0x543460", "cls", "na:other", "Review ledger mismatch"),
            ("global_triage.tsv", "0x3c9e20", "name", "Arg", "FDE review mismatch"),
            ("global_triage.tsv", "0x3edf30", "layer", "L6-v3-e-ruststd", "FDE review address mismatch"),
            ("global_triage.tsv", "0x5db922", "attributed", "entry", "FDE review mismatch"),
            ("fde_review.tsv", "0x3c9d10", "role", "GString::drop", "FDE review rejected"),
            ("global_triage.tsv", "0x5293d0", "sub", "tokio-sync", "FDE review mismatch"),
            ("v3_task_e_ruststd.tsv", "0x529e90", "concrete_symbol", "Sender::drop", "entry at 0x529e90"),
            ("v3_task_e_ruststd.tsv", "0x52a200", "inner_certainty", "exact", "channel certainty mismatch"),
            ("v3_task_e_clap_regex.tsv", "0x8623f0", "concrete_symbol", "Arc::drop_slow", "entry at 0x8623f0"),
            ("entry_review.tsv", "0x8a8d47", "fde_start", "0x8a8d47", "Review projection rejected"),
        ):
            with self.subTest(file=file, addr=addr), tempfile.TemporaryDirectory() as tmp:
                fx = copy_ledgers(Path(tmp))
                mutate_tsv_row(fx / file, "addr", addr, col, value)
                errors, _ = cel.validate_ledgers(fx, self.elf_index)
                self.assertTrue(any(expected in e for e in errors), errors)

    def test_v3_ledger_tamper_unknown_leakage_errata_and_offdenom_rejected(self) -> None:
        """Campaign v3 negative tests: tampering L6-v3-b1, leaking a v3 unknown entry without
        subsequent evidence, forging an unauthorized L6-v3-a3-errata override, or leaking an
        in-denominator address into F1/F2 MUST be rejected."""
        # 1. Tamper L6-v3-b1 (0x43c3c0) cls in global_triage.tsv
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x43c3c0", "cls", "na:std-mono")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("L6-v3-b1 entry at 0x43c3c0" in e for e in errors), errors)

        # 2. A later review may not retroactively promote 0x860020 in L6-v3-e-clap.
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x860020", "cls", "na:std-mono")
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x860020", "layer", "L6-v3-e-clap")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("v3 unknown leakage" in e and "0x860020" in e for e in errors), errors)

        # 3. Forge an unauthorized L6-v3-a3-errata override on a non-errata L6-v2 row (0x39f260)
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "global_triage.tsv", "addr", "0x39f260", "layer", "L6-v3-a3-errata")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("0x39f260" in e for e in errors), errors)

        # 4. Leak an in-denominator Ghidra address into off-denom v3_task_f1_hrest_2hop.tsv
        with tempfile.TemporaryDirectory() as tmp:
            fx = copy_ledgers(Path(tmp))
            mutate_tsv_row(fx / "v3_task_f1_hrest_2hop.tsv", "fde_start", "0x43cc10", "fde_start", "0x3a22f0")
            errors, _ = cel.validate_ledgers(fx, self.elf_index)
            self.assertTrue(any("v3 off-denom leakage" in e and "0x3a22f0" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
