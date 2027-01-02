#!/usr/bin/env python3
"""Unit and negative-tamper test suite for G02 and G03 acceptance audits.

Strictly `python -O -B`-safe: zero bare `assert` statements; all checks use
`unittest.TestCase` methods so optimized bytecode execution never silently
elides any check.
"""

from __future__ import annotations

import ast
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import g02_reverse_wrapper_audit as g02  # noqa: E402
import g03_type_lifetime_audit as g03  # noqa: E402


def _make_temp_repo_copy(dst: Path) -> Path:
    """Copy `src/` and required fixtures/ledgers into a temporary repository root."""
    shutil.copytree(REPO_ROOT / "src", dst / "src")
    (dst / "re" / "docs").mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        REPO_ROOT / "re" / "docs" / "coverage-matrix.tsv",
        dst / "re" / "docs" / "coverage-matrix.tsv",
    )
    (dst / "re" / "fixtures").mkdir(parents=True, exist_ok=True)
    for fname in (
        "manager_constructor_truth.jsonl",
        "game_client_truth.jsonl",
        "server_connection_truth.jsonl",
    ):
        shutil.copy2(REPO_ROOT / "re" / "fixtures" / fname, dst / "re" / "fixtures" / fname)
    return dst


class TestG02ReverseWrapperAudit(unittest.TestCase):
    def test_full_audit_positive(self) -> None:
        report = g02.run_audit(negative=True)
        sb = report["src_boundaries"]
        self.assertEqual(sb["module_count"], 82)
        self.assertEqual(sb["src_file_count"], 83)
        self.assertEqual(sb["subdirs"], [])
        self.assertEqual(sb["re_meta_hits"], [])
        self.assertEqual(sb["scope_counts"], {"graphwar": 66, "other": 16})

        rv = report["reverse_inventory"]
        self.assertEqual(rv["unexplained_player_wrappers"], [])

        asm = report["assembly_closures"]
        self.assertEqual(asm["client_managers"], 22)
        self.assertEqual(asm["client_subscriptions"], 69)
        self.assertEqual(asm["server_managers"], 20)
        self.assertEqual(asm["server_manager_subscriptions"], 79)
        self.assertEqual(asm["server_room_subscriptions"], 9)
        self.assertEqual(asm["server_total_subscriptions"], 88)

        c44 = report["c44_macro_offsets"]
        self.assertEqual(c44["total_residual_keys"], 24)
        self.assertEqual(len(report["negative_controls_rejected"]), 9)

    def test_cli_check_negative_with_dash_O(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-O",
                "-B",
                str(TOOLS_DIR / "g02_reverse_wrapper_audit.py"),
                "--check",
                "--negative",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
        self.assertIn("unexplained_player_wrappers=0", proc.stdout)
        self.assertIn("Negative controls rejected: 9/9", proc.stdout)

    def test_lexer_preserves_br_identifiers_and_rejects_fabric_broker_wrapper(self) -> None:
        sample = (
            "pub fn local_broadcast_address() {}\n"
            "pub fn start_broker() {}\n"
            'const RAW: &str = br#"kept"#;\n'
            "pub struct FabricBrokerWrapper { pub x: u32 }\n"
        )
        masked = g02.mask_comments_and_strings(sample)
        self.assertIn("local_broadcast_address", masked)
        self.assertIn("start_broker", masked)
        self.assertIn("FabricBrokerWrapper", masked)
        self.assertNotIn("kept", masked)

        ref_dir = g02.resolve_reference_dir()
        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            mods = g02.audit_src_boundaries(tmp)["modules"]
            p = tmp / "src" / "graphwar_logger.rs"
            p.write_text(
                p.read_text(encoding="utf-8") + "\npub struct FabricBrokerWrapper { pub x: u32 }\n",
                encoding="utf-8",
            )
            with self.assertRaises(g02.AuditError):
                g02.audit_reverse_inventory(tmp, ref_dir, mods)

    def test_rejects_unexplained_player_pub_fn(self) -> None:
        ref_dir = g02.resolve_reference_dir()
        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            mods = g02.audit_src_boundaries(tmp)["modules"]
            p = tmp / "src" / "graphwar_logger.rs"
            p.write_text(
                p.read_text(encoding="utf-8")
                + "\npub fn totally_unexplained_player_wrapper() -> u32 { 42 }\n",
                encoding="utf-8",
            )
            with self.assertRaises(g02.AuditError):
                g02.audit_reverse_inventory(tmp, ref_dir, mods)

    def test_rejects_unexplained_player_include(self) -> None:
        ref_dir = g02.resolve_reference_dir()
        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            mods = g02.audit_src_boundaries(tmp)["modules"]
            p = tmp / "src" / "graphwar_logger.rs"
            p.write_text(
                p.read_text(encoding="utf-8") + '\ninclude!("sneaky_wrapper.rs");\n',
                encoding="utf-8",
            )
            with self.assertRaises(g02.AuditError):
                g02.audit_reverse_inventory(tmp, ref_dir, mods)

    def test_rejects_extra_rs_file_in_src(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            (tmp / "src" / "invented_helper.rs").write_text("pub fn x() {}\n", encoding="utf-8")
            with self.assertRaises(g02.AuditError):
                g02.audit_src_boundaries(tmp)

    def test_rejects_subdir_in_src(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            sub = tmp / "src" / "nested"
            sub.mkdir()
            (sub / "mod.rs").write_text("", encoding="utf-8")
            with self.assertRaises(g02.AuditError):
                g02.audit_src_boundaries(tmp)

    def test_rejects_re_meta_leak(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            p = tmp / "src" / "graphwar_logger.rs"
            p.write_text(p.read_text(encoding="utf-8") + "\n// re_meta: forbidden\n", encoding="utf-8")
            with self.assertRaises(g02.AuditError):
                g02.audit_src_boundaries(tmp)

    def test_rejects_unexplained_player_wrapper_and_accepts_research_gated(self) -> None:
        ref_dir = g02.resolve_reference_dir()
        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            mods = g02.audit_src_boundaries(tmp)["modules"]
            p = tmp / "src" / "graphwar_logger.rs"
            base = p.read_text(encoding="utf-8")

            # A research-only item gated out of player-build is classified cleanly.
            p.write_text(
                base + '\n#[cfg(not(feature = "player-build"))]\npub struct ResearchOnlyScratch { pub x: u32 }\n',
                encoding="utf-8",
            )
            ok = g02.audit_reverse_inventory(tmp, ref_dir, mods)
            self.assertEqual(ok["unexplained_player_wrappers"], [])

            # An ungated (player-visible) invented pub struct MUST be rejected.
            p.write_text(
                base + "\npub struct UnexplainedPlayerWrapper { pub x: u32 }\n",
                encoding="utf-8",
            )
            with self.assertRaises(g02.AuditError):
                g02.audit_reverse_inventory(tmp, ref_dir, mods)

    def test_rejects_swapped_client_assembly_order(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            p = tmp / "src" / "graphwar_game_client.rs"
            lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
            idx_player = next(i for i, ln in enumerate(lines) if "add_module(GraphwarPlayerManager::new(" in ln)
            idx_plane = next(i for i, ln in enumerate(lines) if "add_module(GraphwarPlanePosManager::new(" in ln)
            lines[idx_player], lines[idx_plane] = lines[idx_plane], lines[idx_player]
            p.write_text("".join(lines), encoding="utf-8")
            with self.assertRaises(g02.AuditError):
                g02.audit_assembly_closures(tmp)

    def test_rejects_missing_server_room_info_event(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            p = tmp / "src" / "graphwar_game_server.rs"
            txt = p.read_text(encoding="utf-8")
            self.assertIn('"lock_info_event",', txt)
            tampered = txt.replace('"lock_info_event",', "", 1)
            p.write_text(tampered, encoding="utf-8")
            with self.assertRaises(g02.AuditError):
                g02.audit_assembly_closures(tmp)

    def test_rejects_c44_derive_count_tamper(self) -> None:
        ref_dir = g02.resolve_reference_dir()
        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            p = tmp / "src" / "entity_drawer.rs"
            txt = p.read_text(encoding="utf-8")
            marker = "#[derive(GodotClass)]"
            self.assertIn(marker, txt)
            tampered = txt.replace(
                marker,
                "#[derive(Debug)]\nstruct TamperExtraBeforeClass;\n\n" + marker,
                1,
            )
            p.write_text(tampered, encoding="utf-8")
            before = g02.audit_c44_macro_offsets(REPO_ROOT, ref_dir)
            after = g02.audit_c44_macro_offsets(tmp, ref_dir)
            self.assertNotEqual(
                before["modules"]["entity_drawer"]["predicted_player_class_id_ord"],
                after["modules"]["entity_drawer"]["predicted_player_class_id_ord"],
            )


class TestG03TypeLifetimeAudit(unittest.TestCase):
    def test_full_audit_positive(self) -> None:
        report = g03.run_audit(compiler_proof=True, negative=True)
        reg = report["registry_summary"]
        self.assertEqual(reg["total_structs"], 53)
        self.assertEqual(reg["core_runtime_structs"], 45)
        self.assertEqual(reg["payload_data_structs"], 8)
        self.assertEqual(reg["size_only_count"], 0)
        self.assertEqual(reg["parasitic_player_build_fields"], [])
        self.assertEqual(reg["drop_mismatches"], [])
        self.assertEqual(reg["drop_tiers"]["verified_match"], 52)
        self.assertEqual(reg["drop_tiers"].get("verified_mismatch", 0), 0)
        self.assertEqual(reg["drop_tiers"]["trivial_no_drop"], 1)

        sub = report["substitute_type_discrimination"]
        self.assertGreaterEqual(len(sub["compilers"]), 1)
        for info in sub["compilers"].values():
            self.assertEqual(info["pairs_verified"], 9)
            self.assertEqual(info["status"], "pass")
        self.assertEqual(len(report["negative_controls_rejected"]), 10)

    def test_cli_check_negative_with_dash_O(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-O",
                "-B",
                str(TOOLS_DIR / "g03_type_lifetime_audit.py"),
                "--check",
                "--negative",
                "--no-compiler-proof",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
        self.assertIn("size_only=0", proc.stdout)
        self.assertIn("Negative controls rejected: 10/10", proc.stdout)

    def test_rejects_reversed_logger_drop_order_all_abis_and_rsp_false_positive(self) -> None:
        sysv_reversed = "  movq 0x28(%rbx), %rax\n  addq $0x30, %rdi\n"
        win64_reversed = "  movq 0x28(%rsi), %rdi\n  addq $0x30, %rcx\n"
        arm64_reversed = "  ldr x8, [x19, #0x28]\n  add x0, x19, #0x30\n"
        rsp_decoy = "  subq $0x30, %rsp\n  movq 0x28(%rbx), %rax\n"
        with self.assertRaises(g03.AuditError):
            g03._verify_logger_drop_order_x64(sysv_reversed, "sysv-neg")
        with self.assertRaises(g03.AuditError):
            g03._verify_logger_drop_order_x64(win64_reversed, "win64-neg")
        with self.assertRaises(g03.AuditError):
            g03._verify_logger_drop_order_arm64(arm64_reversed, "arm64-neg")
        with self.assertRaises(g03.AuditError):
            g03._verify_logger_drop_order_x64(rsp_decoy, "rsp-decoy")

    def test_rejects_comment_phantomvar_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            p = tmp / "src" / "graphwar_logger.rs"
            base = p.read_text(encoding="utf-8")
            line_comment_tamper = base.replace(
                "    lines: Vec<String>,",
                '    lines: Vec<String>,\n    #[cfg(feature = "player-build")]\n    // not PhantomVar<u8>\n    sneaky_pad: u64,',
                1,
            )
            p.write_text(line_comment_tamper, encoding="utf-8")
            with self.assertRaises(g03.AuditError):
                g03.audit_registry_and_source_invariants(tmp)

            block_comment_tamper = base.replace(
                "    lines: Vec<String>,",
                '    lines: Vec<String>,\n    #[cfg(feature = "player-build")]\n    /* PhantomVar<u8> */\n    sneaky_pad2: u64,',
                1,
            )
            p.write_text(block_comment_tamper, encoding="utf-8")
            with self.assertRaises(g03.AuditError):
                g03.audit_registry_and_source_invariants(tmp)

    def test_rejects_parasitic_single_sided_player_field(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            p = tmp / "src" / "graphwar_logger.rs"
            txt = p.read_text(encoding="utf-8")
            tampered = txt.replace(
                "    lines: Vec<String>,",
                '    lines: Vec<String>,\n    #[cfg(feature = "player-build")]\n    parasitic_pad: u64,',
                1,
            )
            p.write_text(tampered, encoding="utf-8")
            with self.assertRaises(g03.AuditError):
                g03.audit_registry_and_source_invariants(tmp)

    def test_rejects_unpaired_turn_data_cfg_field(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            p = tmp / "src" / "graphwar_turn_manager.rs"
            txt = p.read_text(encoding="utf-8")
            needle = '    #[cfg(not(feature = "player-build"))]\n    pub end_of_turn_tick: Deadline,\n'
            self.assertIn(needle, txt)
            p.write_text(txt.replace(needle, "", 1), encoding="utf-8")
            with self.assertRaises(g03.AuditError):
                g03.audit_registry_and_source_invariants(tmp)

    def test_graphwar_logger_is_repr_rust_with_server_first(self) -> None:
        src = (REPO_ROOT / "src" / "graphwar_logger.rs").read_text(encoding="utf-8")
        self.assertNotIn("#[repr(C)]", src)
        body = g03._extract_struct_body(src, "GraphwarLogger")
        self.assertLess(body.index("server:"), body.index("lines:"))

    def test_graphwar_plane_is_repr_rust_with_original_drop_order(self) -> None:
        src = (REPO_ROOT / "src" / "graphwar_plane.rs").read_text(encoding="utf-8")
        self.assertNotIn("#[repr(C)]", src)
        body = g03._extract_struct_body(src, "GraphwarPlane")
        self.assertLess(body.index("base:"), body.index("function_drawer:"))
        self.assertLess(body.index("function_drawer:"), body.index("obstacle_drawer:"))
        self.assertLess(body.index("obstacle_drawer:"), body.index("partial_updates:"))
        self.assertLess(body.index("axis_drawer:"), body.index("entity_drawer:"))
        self.assertLess(body.index("entity_drawer:"), body.index("effect_drawer:"))

    def test_rejects_reversed_plane_drop_order_all_abis_and_source_tamper(self) -> None:
        repr_c_sysv = (
            "  movq 0x8(%rbx), %rdi\n"
            "  movq 0x50(%rbx), %rsi\n"
            "  movq 0x68(%rbx), %rax\n"
            "  movq 0x88(%rbx), %rdx\n"
        )
        repr_c_win64 = (
            "  movq 0x8(%rsi), %rcx\n"
            "  movq 0x50(%rsi), %rdx\n"
            "  movq 0x68(%rcx), %rax\n"
            "  movq 0x88(%rsi), %r8\n"
        )
        repr_c_arm64 = (
            "  ldr x8, [x19, #0x8]\n"
            "  ldr x9, [x19, #0x50]\n"
            "  ldr x10, [x19, #0x68]\n"
            "  ldr x11, [x19, #0x88]\n"
        )
        with self.assertRaises(g03.AuditError):
            g03._verify_plane_drop_order_x64(repr_c_sysv, "plane-sysv-neg")
        with self.assertRaises(g03.AuditError):
            g03._verify_plane_drop_order_x64(repr_c_win64, "plane-win64-neg")
        with self.assertRaises(g03.AuditError):
            g03._verify_plane_drop_order_arm64(repr_c_arm64, "plane-arm64-neg")

        with tempfile.TemporaryDirectory() as td:
            tmp = _make_temp_repo_copy(Path(td))
            p = tmp / "src" / "graphwar_plane.rs"
            base = p.read_text(encoding="utf-8")
            # Re-introducing #[repr(C)] must be rejected by audit_registry_and_source_invariants.
            p.write_text(base.replace("#[derive(GodotClass)]", "#[repr(C)]\n#[derive(GodotClass)]", 1), encoding="utf-8")
            with self.assertRaises(g03.AuditError):
                g03.audit_registry_and_source_invariants(tmp)

            # Reversing obstacle_drawer before base must also be rejected.
            reordered = base.replace(
                "    base: Base<Control>,\n",
                "    pub(crate) obstacle_drawer: ObstacleDrawer,\n    base: Base<Control>,\n",
                1,
            )
            idx_first = reordered.index("    pub(crate) obstacle_drawer: ObstacleDrawer,\n")
            idx_second = reordered.index("    pub(crate) obstacle_drawer: ObstacleDrawer,\n", idx_first + 1)
            reordered = reordered[:idx_second] + reordered[idx_second + len("    pub(crate) obstacle_drawer: ObstacleDrawer,\n"):]
            p.write_text(reordered, encoding="utf-8")
            with self.assertRaises(g03.AuditError):
                g03.audit_registry_and_source_invariants(tmp)


class TestToolHygiene(unittest.TestCase):
    def test_zero_bare_asserts_and_zero_scratch_path_refs(self) -> None:
        forbidden_sub = "." + "agent-work"
        forbidden_home = "/" + "home/"
        for fname in (
            "g02_reverse_wrapper_audit.py",
            "g03_type_lifetime_audit.py",
            "test_g02_g03_audits.py",
        ):
            path = TOOLS_DIR / fname
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(forbidden_sub, text, msg=f"forbidden path reference in {fname}")
            self.assertNotIn(forbidden_home, text, msg=f"hardcoded home path in {fname}")
            tree = ast.parse(text, filename=str(path))
            assert_lines = [
                node.lineno for node in ast.walk(tree) if isinstance(node, ast.Assert)
            ]
            self.assertEqual(assert_lines, [], msg=f"bare assert found in {fname} at lines {assert_lines}")


if __name__ == "__main__":
    unittest.main()
