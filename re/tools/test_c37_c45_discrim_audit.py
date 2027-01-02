#!/usr/bin/env python3
"""Unit and adversarial regression tests for re/tools/c37_c45_discrim_audit.py.

Runnable under both `python3 -B -m unittest` and `python3 -O -B -m unittest`.
"""

from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import c37_c45_discrim_audit as mod
from ref_paths import resolve_reference_dir

AUDIT_SCRIPT = HERE / "c37_c45_discrim_audit.py"
TSV_PATH = REPO_ROOT / "re/fixtures/c37_c45_discrimination.tsv"


class HygieneAndOFlagSafetyTest(unittest.TestCase):
    def test_zero_bare_asserts_in_audit_tool(self) -> None:
        tree = ast.parse(AUDIT_SCRIPT.read_text(encoding="utf-8"), filename=str(AUDIT_SCRIPT))
        asserts = [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Assert)]
        self.assertEqual(asserts, [], f"bare assert statements break python -O: lines {asserts}")

    def test_zero_forbidden_path_literals(self) -> None:
        for path in (AUDIT_SCRIPT, TSV_PATH, Path(__file__)):
            text = path.read_text(encoding="utf-8")
            for bad in mod.FORBIDDEN_LITERALS:
                self.assertNotIn(bad, text, f"forbidden literal {bad!r} in {path.name}")


class TsvSchemaTests(unittest.TestCase):
    def test_real_tsv_passes(self) -> None:
        rows = mod.audit_tsv(TSV_PATH, repo_root=REPO_ROOT)
        self.assertEqual([r["conflict_id"] for r in rows], list(mod.EXPECTED_CONFLICTS))

    def test_tsv_rejects_missing_row(self) -> None:
        raw = TSV_PATH.read_text(encoding="utf-8")
        trimmed = "\n".join(raw.splitlines()[:-1]) + "\n"
        with self.assertRaises(ValueError):
            mod.audit_tsv_text(trimmed, repo_root=REPO_ROOT)

    def test_tsv_rejects_duplicate_conflict(self) -> None:
        lines = TSV_PATH.read_text(encoding="utf-8").splitlines()
        dup = "\n".join(lines + [lines[1]]) + "\n"
        with self.assertRaises(ValueError):
            mod.audit_tsv_text(dup, repo_root=REPO_ROOT)

    def test_tsv_rejects_invalid_grade(self) -> None:
        bad = TSV_PATH.read_text(encoding="utf-8").replace("\t观测\t", "\t已通过\t", 1)
        with self.assertRaises(ValueError):
            mod.audit_tsv_text(bad, repo_root=REPO_ROOT)

    def test_tsv_rejects_c38_grade_inflation(self) -> None:
        bad = TSV_PATH.read_text(encoding="utf-8").replace("\t推断\t", "\t逐位\t", 1)
        with self.assertRaises(ValueError):
            mod.audit_tsv_text(bad, repo_root=REPO_ROOT)

    def test_tsv_rejects_bogus_src_change_verdict(self) -> None:
        bad = TSV_PATH.read_text(encoding="utf-8").replace("none_already_aligned", "REWRITE_SRC_IMMEDIATELY", 1)
        with self.assertRaises(ValueError):
            mod.audit_tsv_text(bad, repo_root=REPO_ROOT)

    def test_tsv_rejects_falsified_originals_summary(self) -> None:
        bad = TSV_PATH.read_text(encoding="utf-8").replace(
            "All 5 2.0.60 originals tailcall", "FAKE_ALL_5_CALL_NOT_TAILCALL", 1
        )
        with self.assertRaises(ValueError):
            mod.audit_tsv_text(bad, repo_root=REPO_ROOT)

    def test_tsv_rejects_bad_module_path(self) -> None:
        bad = TSV_PATH.read_text(encoding="utf-8").replace(
            "src/graphwar_backend.rs", "src/nonexistent_module.rs", 1
        )
        with self.assertRaises(ValueError):
            mod.audit_tsv_text(bad, repo_root=REPO_ROOT)

    def test_tsv_rejects_forbidden_path_leak(self) -> None:
        bad = TSV_PATH.read_text(encoding="utf-8") + "\n" + mod.FORBIDDEN_LITERALS[1] + "tmp\n"
        with self.assertRaises(ValueError):
            mod.audit_tsv_text(bad, repo_root=REPO_ROOT)


class SourceAuditTests(unittest.TestCase):
    def test_all_six_sources_pass(self) -> None:
        res = mod.audit_all_sources(REPO_ROOT)
        self.assertEqual(sorted(res.keys()), sorted(mod.EXPECTED_CONFLICTS))
        self.assertTrue(res["C-37"]["tail_position"])
        self.assertEqual(res["C-38"]["player_field_order"], ["rotation", "players", "mode", "end_of_turn_tick"])
        self.assertTrue(res["C-45"]["pre_loop_binding_absent"])

    def test_c37_rejects_post_broker_statement(self) -> None:
        src = (REPO_ROOT / "src/graphwar_backend.rs").read_text(encoding="utf-8")
        m = mod.re.search(r"\bpub\s+fn\s+process\s*\(", src)
        self.assertIsNotNone(m)
        blk = mod._extract_brace_block(src, m.start())
        mut = src.replace(blk, blk[:-1] + "\n        self.room_name.clear();\n    }", 1)
        with self.assertRaises(ValueError):
            mod.audit_c37_source(mut)

    def test_c37_rejects_post_broker_statement_inside_broker_block(self) -> None:
        src = (REPO_ROOT / "src/graphwar_backend.rs").read_text(encoding="utf-8")
        mut = src.replace(
            '            #[cfg(not(feature = "player-build"))]\n            self.record_broker_diagnostics(&tick);',
            '            self.room_name.clear();\n            #[cfg(not(feature = "player-build"))]\n            self.record_broker_diagnostics(&tick);',
            1,
        )
        self.assertNotEqual(mut, src)
        with self.assertRaises(ValueError):
            mod.audit_c37_source(mut)

    def test_c38_rejects_reordered_turn_data(self) -> None:
        src = (REPO_ROOT / "src/graphwar_turn_manager.rs").read_text(encoding="utf-8")
        mut = src.replace("pub mode: TurnMode,\n    #[cfg(feature = \"player-build\")]\n    pub end_of_turn_tick: Deadline,", "#[cfg(feature = \"player-build\")]\n    pub end_of_turn_tick: Deadline,\n    pub mode: TurnMode,", 1)
        with self.assertRaises(ValueError):
            mod.audit_c38_source(mut)

    def test_c39_rejects_borrowed_event_signature(self) -> None:
        src = (REPO_ROOT / "src/graphwar_remote_event_handler.rs").read_text(encoding="utf-8")
        mut = src.replace("event: ge::NameInfoEvent", "event: &ge::NameInfoEvent", 1)
        with self.assertRaises(ValueError):
            mod.audit_c39_source(mut)

    def test_c40_rejects_lookup_before_destructure(self) -> None:
        remote = (REPO_ROOT / "src/graphwar_remote_event_handler.rs").read_text(encoding="utf-8")
        effect = (REPO_ROOT / "src/graphwar_effect_manager.rs").read_text(encoding="utf-8")
        mut = remote.replace(
            "let ge::EffectInfoEvent {",
            "let _early = GraphwarModuleContainer::get_module_wk::<GraphwarEffectManager>(modules);\n        let ge::EffectInfoEvent {",
            1,
        )
        with self.assertRaises(ValueError):
            mod.audit_c40_source(mut, effect)

    def test_c41_rejects_missing_pending_fire_refresh(self) -> None:
        gsm = (REPO_ROOT / "src/graphwar_game_state_manager.rs").read_text(encoding="utf-8")
        remote = (REPO_ROOT / "src/graphwar_remote_event_handler.rs").read_text(encoding="utf-8")
        mut = gsm.replace("self.pending_fire = turn_manager.borrow().get_current_turn_soldiers();", "", 1)
        with self.assertRaises(ValueError):
            mod.audit_c41_source(mut, remote)

    def test_c45_rejects_preloop_queue_binding(self) -> None:
        turn = (REPO_ROOT / "src/graphwar_turn_manager.rs").read_text(encoding="utf-8")
        life = (REPO_ROOT / "src/graphwar_life_manager.rs").read_text(encoding="utf-8")
        mut = turn.replace(
            "TurnMode::SimultaneousTurns => {\n                    let mut removed = Vec::new();",
            "TurnMode::SimultaneousTurns => {\n                    let event_queue: &RefCell<GraphwarEventQueue> = &self.event_queue;\n                    let mut removed = Vec::new();",
            1,
        )
        with self.assertRaises(ValueError):
            mod.audit_c45_source(mut, life)


class ClassifierUnitTests(unittest.TestCase):
    def test_arm64_c39_pre_order_classifier(self) -> None:
        self.assertEqual(
            mod.classify_arm64_c39_pre_order([
                ("ldr", "w20, [x19, #0x20]"),
                ("ldp", "x21, x22, [x26, #8]!"),
            ]),
            "32_8_16_two_phase",
        )
        self.assertEqual(
            mod.classify_arm64_c39_pre_order([
                ("ldr", "x21, [x26, #8]!"),
                ("ldr", "w20, [x26, #0x18]"),
                ("ldr", "x22, [x26, #8]"),
            ]),
            "8_32_16_two_phase",
        )
        self.assertEqual(
            mod.classify_arm64_c39_pre_order([
                ("ldp", "x21, x22, [x19, #8]"),
                ("ldr", "x24, [x19, #0x18]"),
                ("ldr", "w20, [x19, #0x20]"),
            ]),
            "single_phase_full_preread",
        )

    def test_arm64_tag44_order_classifier(self) -> None:
        self.assertEqual(
            mod.classify_arm64_tag44_order([
                ("ldp", "w22, w20, [x19, #0x18]"),
                ("ldur", "q0, [x19, #8]"),
                ("ldrb", "w23, [x19, #0x20]"),
            ]),
            "34125",
        )
        self.assertEqual(
            mod.classify_arm64_tag44_order([
                ("ldp", "d8, d9, [x19, #8]"),
                ("ldrb", "w23, [x19, #0x20]"),
                ("ldp", "w22, w20, [x19, #0x18]"),
            ]),
            "12534",
        )

    def test_win_ctor_tail_matcher(self) -> None:
        good = [
            "movq\t$0, (%rcx)",
            "movb\t$0, 88(%rcx)",
            "movl\t$0, 32(%rcx)",
            "retq",
        ]
        bad_order = [
            "movl\t$0, 32(%rcx)",
            "movb\t$0, 88(%rcx)",
            "retq",
        ]
        self.assertTrue(mod._win_ctor_tail_matches(good))
        self.assertFalse(mod._win_ctor_tail_matches(bad_order))


class CliEndToEndTests(unittest.TestCase):
    def test_cli_check_negative_under_dash_O_B(self) -> None:
        ref = resolve_reference_dir(REPO_ROOT)
        has_originals = (ref / "game/libgraphwarrust.so").is_file()
        has_capstone = True
        try:
            import capstone  # noqa: F401
        except ImportError:
            has_capstone = False

        cmd = [sys.executable, "-O", "-B", str(AUDIT_SCRIPT), "--check", "--negative"]
        if not (has_originals and has_capstone):
            cmd.extend(["--skip-originals", "--skip-compiler-proof"])
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
        self.assertIn("PASS c37_c45_discrim_audit --check:", proc.stdout)
        self.assertIn("PASS c37_c45_discrim_audit --negative:", proc.stdout)


if __name__ == "__main__":
    unittest.main()
