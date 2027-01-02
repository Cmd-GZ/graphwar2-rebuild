#!/usr/bin/env python3
"""Unit and negative-control test suite for R02 platform & protection tools.

Runs cleanly under both normal Python and `python -O -B` (zero bare `assert`s).
"""

from __future__ import annotations

import ast
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import r02_bot_unload_probe as p2
import r02_linux_math_matrix as p3
import r02_win_chat_audit as p1


def _ref_available() -> bool:
    ref = p1.resolve_ref_dir()
    return (ref / "game/libgraphwarrust.so").is_file()


class TestR02Hygiene(unittest.TestCase):
    """Guarantee -O safety (zero bare assert statements) and zero scratch-dir references."""

    FILES = (
        "r02_win_chat_audit.py",
        "r02_bot_unload_probe.py",
        "r02_linux_math_matrix.py",
        "test_r02_platform.py",
    )

    def test_zero_bare_asserts_and_no_scratch_paths(self) -> None:
        scratch_marker = "." + "agent-work"
        for name in self.FILES:
            path = HERE / name
            src = path.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(path))
            asserts = [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Assert)]
            self.assertEqual(asserts, [], f"{name} contains bare assert at lines {asserts}")
            self.assertNotIn(scratch_marker, src, f"{name} references scratch directory")


class TestR02WinChatAudit(unittest.TestCase):
    """Pillar 1: Windows chat length read (§621) 41-slice audit & negative controls."""

    @unittest.skipUnless(_ref_available(), "reference corpus unavailable")
    def test_history_41_slices_and_negatives(self) -> None:
        ref = p1.resolve_ref_dir()
        records, summary = p1.check_history(ref)
        self.assertEqual(summary["total_slices"], 41)
        self.assertEqual(summary["before_lock_count"], 38)
        self.assertEqual(summary["after_lock_count"], 3)
        self.assertEqual(summary["after_lock_slices"], ["w56", "w57", "w60"])
        self.assertEqual(summary["win_196_invariant_locations"], 171)
        # Linux 1.96 add_event toggled three times while keeping before_lock
        self.assertFalse(records["l53a"]["add_event_inlined"])
        self.assertTrue(records["l53b"]["add_event_inlined"])
        self.assertTrue(records["l54"]["add_event_inlined"])
        self.assertFalse(records["l56"]["add_event_inlined"])
        self.assertTrue(records["l57"]["add_event_inlined"])
        self.assertTrue(records["l60"]["add_event_inlined"])
        # Negative tamper controls must all reject cleanly
        p1.run_negative_controls(records)


class TestR02BotUnloadProbe(unittest.TestCase):
    """Pillar 2: 5-platform original parity + 4-mode live dlopen/dlclose unload protection."""

    @unittest.skipUnless(_ref_available(), "reference corpus unavailable")
    def test_originals_and_static_negatives(self) -> None:
        ref = p2.resolve_ref_dir()
        report = p2.check_originals(ref)
        platforms = ("linux", "windows", "android", "macos_x86_64", "macos_arm64")
        self.assertEqual(set(report.keys()), set(platforms) | {"rebuilt_source"})
        for plat in platforms:
            rec = report[plat]
            self.assertTrue(rec["handle_before_receiver"], f"{plat}: handle must drop before rx")
            self.assertFalse(rec["deinit_has_worker_wait"], f"{plat}: unexpected original deinit wait")
        p2.run_negative_controls()

    def test_live_dlclose_four_modes(self) -> None:
        results = p2.run_live_dlclose_experiments()
        p_early = results["protected_early_stop"]
        p_full = results["protected_no_early_stop"]
        u_crash = results["unprotected_without_wait"]
        u_pin = results["unprotected_tls_pinned"]

        self.assertEqual(p_early["returncode"], 0)
        self.assertEqual(p_early["alive_after_deinit"], 0)
        self.assertEqual(p_early["before_mapped"], 1)
        self.assertEqual(p_early["after_mapped"], 0)
        self.assertLessEqual(p_early["gens_at_deinit"], 3)
        self.assertEqual(p_early["drop_seq"], "1,3")

        self.assertEqual(p_full["returncode"], 0)
        self.assertEqual(p_full["alive_after_deinit"], 0)
        self.assertEqual(p_full["gens_at_deinit"], 25)
        self.assertGreater(p_full["deinit_ms"], p_early["deinit_ms"] * 5.0)

        self.assertEqual(u_crash["returncode"], -11)
        self.assertIsNotNone(u_crash["fault"])
        self.assertEqual(u_crash["fault"]["in_unmapped_text"], "1")
        self.assertEqual(u_crash["after_mapped"], 0)
        self.assertEqual(u_crash["drop_seq"], "2,3")

        self.assertEqual(u_pin["returncode"], 0)
        self.assertEqual(u_pin["before_mapped"], 1)
        self.assertEqual(u_pin["after_mapped"], 1)
        self.assertEqual(u_pin["alive_after_deinit"], 1)
        self.assertGreater(u_pin["gens_after_wait"], u_pin["gens_at_deinit"])


class TestR02LinuxMathMatrix(unittest.TestCase):
    """Pillar 3: Direct 2x2 dlvsym + Ziggurat + live original Linux math separation."""

    @unittest.skipUnless(_ref_available(), "reference corpus unavailable")
    def test_direct_2x2_and_negatives(self) -> None:
        ref = p3.resolve_ref_dir()
        metrics = p3.check_direct(ref)
        self.assertEqual(metrics["scalar_count"], 30106)
        self.assertEqual(metrics["link_on_host"]["total"], 1432)
        self.assertEqual(metrics["link_on_sniper"]["total"], 1432)
        self.assertTrue(metrics["link_on_host"]["nan_sign_only"])
        self.assertEqual(metrics["orig_vs_dlvsym_host"], 0)
        self.assertEqual(metrics["orig_vs_dlvsym_sniper"], 0)
        if metrics["host_matches_pinned_244"]:
            self.assertEqual(metrics["runtime_on_225"]["total"], 10)
            self.assertEqual(metrics["runtime_on_229"]["total"], 10)
            self.assertEqual(metrics["diagonal_sniper229_vs_host225"]["total"], 1442)
            self.assertEqual(metrics["ziggurat"]["tail_log"]["link_diff_host"], 0)
            self.assertEqual(metrics["ziggurat"]["tail_log"]["runtime_diff_225"], 1)
            self.assertEqual(metrics["ziggurat"]["wedge_exp"]["link_diff_host"], 0)
            self.assertEqual(metrics["ziggurat"]["wedge_exp"]["runtime_diff_225"], 1)
        p3.run_negative_controls(metrics)


if __name__ == "__main__":
    unittest.main()
