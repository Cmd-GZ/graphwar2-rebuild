#!/usr/bin/env python3
"""Unit and negative-tamper test suite for c44_impl_export_audit.py.

Strictly `python3 -O -B`-safe: zero bare `assert` statements; all checks use
`unittest.TestCase` methods so optimized bytecode never elides any verification.
"""

from __future__ import annotations

import ast
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import c44_impl_export_audit as audit  # noqa: E402
from ref_paths import resolve_reference_dir  # noqa: E402


class TestC44ImplExportAudit(unittest.TestCase):
    def test_full_audit_positive_with_negative_controls(self) -> None:
        report = audit.run_audit(negative=True)
        c44 = report["c44_impl_blocks"]
        self.assertEqual(c44["closed_keys_in_wave4"], 8)
        self.assertEqual(c44["remaining_bounded_keys"], 16)

        eff = c44["modules"]["effect_drawer"]
        self.assertEqual(eff["status"], "aligned")
        self.assertEqual(eff["class_shift_vs_mac"], 0)
        self.assertEqual(eff["method_shift_vs_mac"], 0)
        self.assertEqual(eff["effect_data_plain_ord"], 2)

        ent = c44["modules"]["entity_drawer"]
        self.assertEqual(ent["status"], "aligned")
        self.assertEqual(ent["class_shift_vs_mac"], 0)
        self.assertEqual(ent["method_shift_vs_mac"], 0)
        self.assertEqual(ent["between_class_and_api_derive_impls"], 0)

        btn = c44["modules"]["graphwar_button"]
        self.assertEqual(btn["status"], "aligned")
        self.assertEqual(btn["class_shift_vs_mac"], 0)

        setup = c44["modules"]["graphwar_setup_control"]
        self.assertEqual(setup["status"], "bounded-foreign-impls")
        self.assertEqual(setup["class_shift_vs_mac"], 12)

        root = c44["modules"]["graphwar_root_node"]
        self.assertEqual(root["status"], "bounded-dual-mode-seam")
        self.assertEqual(root["class_shift_vs_mac"], 56)

        bounds = c44["structural_boundaries"]
        self.assertEqual(bounds["setup_control_foreign_impl_floor"], 5)
        self.assertEqual(bounds["root_node_mac_args_clap_ordinals"]["FromArgMatches"]["ord"], 2)
        self.assertEqual(bounds["root_node_mac_args_clap_ordinals"]["Args"]["ord"], 3)

        exp = report["exported_method_order"]
        five = exp["five_platform_classdb_order"]
        self.assertEqual(
            set(five.keys()),
            {"linux", "windows", "android", "macos-x86_64", "macos-arm64"},
        )
        for plat in ("windows", "android", "macos-x86_64", "macos-arm64"):
            self.assertEqual(
                five[plat]["GraphwarSetupControl"],
                ["on_text_change", "on_visibility_change", "force_title_update", "on_chat_submitted"],
            )
            self.assertEqual(
                five[plat]["GraphwarRootNode"],
                ["request_permissions_result", "purchase_confirmed", "purchase_pending", "purchase_denied", "log"],
            )
            self.assertEqual(
                five[plat]["GraphwarButton"],
                ["pressed", "button_up", "button_down"],
            )
        self.assertEqual(len(report["negative_controls_rejected"]), 11)

    def test_cli_check_negative_with_dash_O(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-O",
                "-B",
                str(TOOLS_DIR / "c44_impl_export_audit.py"),
                "--check",
                "--negative",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
        self.assertIn("Closed=8/24", proc.stdout)
        self.assertIn("Remaining bounded=16/24", proc.stdout)
        self.assertIn("Negative controls rejected: 11/11", proc.stdout)

    def test_rejects_between_class_and_api_derive_in_entity_drawer(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = audit._make_shadow_repo(REPO_ROOT, Path(td))
            txt = (REPO_ROOT / "src/entity_drawer.rs").read_text(encoding="utf-8")
            tampered = txt.replace(
                "#[godot_api]\nimpl EntityDrawer {",
                "#[derive(Clone, Copy)]\nstruct MidDerive;\n\n#[godot_api]\nimpl EntityDrawer {",
                1,
            )
            audit._replace_shadow(sh, "src/entity_drawer.rs", tampered)
            with self.assertRaises(audit.AuditError):
                audit.analyze_c44_module_source(
                    sh, "entity_drawer", audit.C44_MODULE_SPECS["entity_drawer"]
                )

    def test_rejects_swapped_export_order_on_all_three_controllers(self) -> None:
        cases = (
            ("graphwar_setup_control", "fn on_text_change(", "fn on_chat_submitted("),
            ("graphwar_root_node", "fn request_permissions_result(", "fn log("),
            ("graphwar_button", "fn button_up(", "fn button_down("),
        )
        for mod, fn_a, fn_b in cases:
            with tempfile.TemporaryDirectory() as td:
                sh = audit._make_shadow_repo(REPO_ROOT, Path(td))
                rel = f"src/{mod}.rs"
                txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
                tampered = txt.replace(fn_a, "fn __SWAP_TMP(", 1)
                tampered = tampered.replace(fn_b, fn_a, 1)
                tampered = tampered.replace("fn __SWAP_TMP(", fn_b, 1)
                audit._replace_shadow(sh, rel, tampered)
                with self.assertRaises(audit.AuditError, msg=f"failed to reject swap in {mod}"):
                    audit.parse_source_export_order(sh, mod, audit.EXPORT_SPECS[mod])

    def test_rejects_missing_foreign_impl_callsite_boundary(self) -> None:
        ref = resolve_reference_dir(REPO_ROOT)
        mac_listing = audit._nm_defined(audit._mac_slice_path(ref, "x86_64"))
        for replacement in (
            ("TimeMode::ALL", "[]"),
            ("ChatTextures::ALL", "/* ChatTextures::ALL */ []"),
            ("ChatTextures::ALL", '"ChatTextures::ALL"'),
        ):
            old_tok, new_tok = replacement
            with tempfile.TemporaryDirectory() as td:
                sh = audit._make_shadow_repo(REPO_ROOT, Path(td))
                txt = (REPO_ROOT / "src/graphwar_texture_loader.rs").read_text(encoding="utf-8")
                tampered = txt.replace(old_tok, new_tok)
                self.assertNotEqual(tampered, txt)
                audit._replace_shadow(sh, "src/graphwar_texture_loader.rs", tampered)
                with self.assertRaises(audit.AuditError, msg=f"failed to reject {replacement}"):
                    audit.audit_c44_structural_boundaries(sh, mac_listing)

    def test_rejects_commented_out_button_export_and_extra_plain_impl(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = audit._make_shadow_repo(REPO_ROOT, Path(td))
            txt = (REPO_ROOT / "src/graphwar_button.rs").read_text(encoding="utf-8")
            tampered = txt.replace("#[export]\n    input_text:", "/* #[export] */\n    input_text:", 1)
            self.assertNotEqual(tampered, txt)
            audit._replace_shadow(sh, "src/graphwar_button.rs", tampered)
            with self.assertRaises(audit.AuditError):
                audit.parse_source_export_order(
                    sh, "graphwar_button", audit.EXPORT_SPECS["graphwar_button"]
                )

        with tempfile.TemporaryDirectory() as td:
            sh = audit._make_shadow_repo(REPO_ROOT, Path(td))
            txt = (REPO_ROOT / "src/graphwar_button.rs").read_text(encoding="utf-8")
            audit._replace_shadow(
                sh,
                "src/graphwar_button.rs",
                txt + "\nstruct ExtraPlain;\nimpl ExtraPlain {}\n",
            )
            with self.assertRaises(audit.AuditError):
                audit.analyze_c44_module_source(
                    sh, "graphwar_button", audit.C44_MODULE_SPECS["graphwar_button"]
                )

    def test_tool_hygiene_zero_bare_asserts_and_zero_forbidden_paths(self) -> None:
        forbidden = (
            "/" + "home" + "/" + "CG" + "/",
            "." + "agent" + "-" + "work" + "/",
        )
        for fname in ("c44_impl_export_audit.py", "test_c44_impl_export_audit.py"):
            path = TOOLS_DIR / fname
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            bare_asserts = [
                node.lineno for node in ast.walk(tree) if isinstance(node, ast.Assert)
            ]
            self.assertEqual(
                bare_asserts,
                [],
                msg=f"{fname} contains bare assert statement(s) at lines {bare_asserts}",
            )
            for token in forbidden:
                self.assertNotIn(token, source, msg=f"{fname} contains forbidden literal {token!r}")


if __name__ == "__main__":
    unittest.main()
