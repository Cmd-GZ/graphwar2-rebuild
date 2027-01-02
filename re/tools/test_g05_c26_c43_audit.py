#!/usr/bin/env python3
"""Unit tests for re/tools/g05_c26_c43_audit.py (safe under `python3 -O -B`)."""

from __future__ import annotations

from copy import deepcopy
import io
from contextlib import redirect_stdout
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import g05_c26_c43_audit as audit  # noqa: E402


class TestG05C26C43Audit(unittest.TestCase):
    def test_c26_source_formula_and_threshold(self) -> None:
        res = audit.verify_c26_source_formula(audit.REPO_ROOT)
        self.assertTrue(res["fits_53"])
        self.assertFalse(res["fits_54"])
        self.assertEqual(res["natural_bar_width"], 56)
        self.assertFalse(res["fits_natural"])
        self.assertTrue(res["oscillation_possible"])

    def test_c26_positive_and_negative_controls(self) -> None:
        base = audit.sample_valid_c26_report()
        self.assertTrue(audit.verify_c26_results(base)["ok"])
        neg = audit.run_c26_negative_controls()
        self.assertTrue(neg["ok"])
        self.assertEqual(len(neg["rejected"]), 6)

    def test_c26_rejects_bt_address_divergence(self) -> None:
        cand = audit.sample_valid_c26_report()
        cand["rebuilt"]["gdb"]["bt_addrs"][1] = 0x490DDDD
        with self.assertRaises(ValueError):
            audit.verify_c26_results(cand)

    def test_c43_positive_and_negative_controls(self) -> None:
        base = audit.sample_valid_c43_report()
        res = audit.verify_c43_results(base)
        self.assertTrue(res["ok"])
        self.assertEqual(res["summary"]["original"]["warm"]["level_10"]["timeouts"], 0)
        neg = audit.run_c43_negative_controls()
        self.assertTrue(neg["ok"])
        self.assertEqual(len(neg["rejected"]), 6)

    def test_s120_comparator_negative_controls(self) -> None:
        res = audit.audit_s120_negative_controls()
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(res["cases_checked"], 15)
        self.assertEqual(res["exit_codes"]["baseline_identical_pass"], 0)
        self.assertEqual(res["exit_codes"]["missing_frame_1_mine"], 2)
        self.assertEqual(res["exit_codes"]["wrong_dimensions_mine"], 2)
        self.assertEqual(res["exit_codes"]["swapped_screen_files_raw"], 2)
        self.assertEqual(res["exit_codes"]["swapped_screen_content_rehashed"], 1)
        self.assertEqual(res["exit_codes"]["swapped_screen_manifest_order"], 2)
        self.assertEqual(res["exit_codes"]["l3_boundary_2227px_ch1_pass"], 0)
        self.assertEqual(res["exit_codes"]["l3_boundary_2228px_ch1_fail"], 1)
        self.assertEqual(res["exit_codes"]["nonzero_1px_ch9_inside_mask_fail"], 1)
        self.assertEqual(res["exit_codes"]["nonzero_l2_single_block_fail"], 1)
        self.assertEqual(res["exit_codes"]["full_screen_exclude_mask_rejected"], 2)

    def test_s121_positive_and_negative_controls(self) -> None:
        base = audit.sample_valid_s121_report()
        self.assertTrue(audit.verify_s121_results(base)["ok"])
        neg = audit.run_s121_negative_controls()
        self.assertTrue(neg["ok"])
        self.assertEqual(len(neg["rejected"]), 6)

    def test_s121_rejects_cross_side_tie_divergence(self) -> None:
        cand = audit.sample_valid_s121_report()
        cand["rebuilt"]["endgame_cases"]["tie"]["slots"][0][1] = "res://skins/blue.svg"
        with self.assertRaises(ValueError):
            audit.verify_s121_results(cand)

    def test_c43_rejects_bool_as_int_fields(self) -> None:
        for field in ("play_ms", "play_f", "final_ents", "final_occ"):
            cand = audit.sample_valid_c43_report()
            cand["rebuilt"]["warm"][1][field] = True
            with self.assertRaises(ValueError, msg=f"bool accepted for {field}"):
                audit.verify_c43_results(cand)

    def test_s121_tightened_tie_and_ten_winners_checks(self) -> None:
        # Valid HashMap slot permutation on ten_winners must still pass
        perm = audit.sample_valid_s121_report()
        perm["rebuilt"]["endgame_cases"]["ten_winners"]["slots"].reverse()
        self.assertTrue(audit.verify_s121_results(perm)["ok"])

        mutations = (
            ("tie_frame_matches_next_false", lambda d: d["rebuilt"]["endgame_cases"]["tie"].__setitem__("frame_matches_next", False)),
            ("tie_vis_signal_count_2", lambda d: d["rebuilt"]["endgame_cases"]["tie"].__setitem__("vis_signal_count", 2)),
            ("ten_winners_wrong_team", lambda d: d["rebuilt"]["endgame_cases"]["ten_winners"].__setitem__("team", "WRONG")),
            ("ten_winners_wrong_self", lambda d: d["rebuilt"]["endgame_cases"]["ten_winners"].__setitem__("self", "YOU WON")),
            ("ten_winners_vis_signal_count_2", lambda d: d["rebuilt"]["endgame_cases"]["ten_winners"].__setitem__("vis_signal_count", 2)),
            ("ten_winners_cross_side_slot_diff", lambda d: d["rebuilt"]["endgame_cases"]["ten_winners"]["slots"][1].__setitem__(1, "res://skins/blue.svg")),
        )
        for label, fn in mutations:
            cand = audit.sample_valid_s121_report()
            fn(cand)
            with self.assertRaises(ValueError, msg=f"{label} falsely passed"):
                audit.verify_s121_results(cand)

    def test_cli_check_negative_under_dash_o(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = audit.main(["--check", "--negative"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["c26_source_formula"]["oscillation_possible"])
        self.assertTrue(payload["s120_negative_controls"]["ok"])
        self.assertTrue(payload["c26_negative"]["ok"])
        self.assertTrue(payload["c43_negative"]["ok"])
        self.assertTrue(payload["s121_negative"]["ok"])

    def test_no_bare_asserts_or_host_paths_in_tool(self) -> None:
        for fname in ("g05_c26_c43_audit.py", "test_g05_c26_c43_audit.py"):
            src = (HERE / fname).read_text(encoding="utf-8")
            self.assertNotIn("/home/" + "CG", src)
            self.assertNotIn(".agent" + "-work", src)
            for idx, line in enumerate(src.splitlines(), 1):
                stripped = line.lstrip()
                self.assertFalse(
                    stripped.startswith("assert ") or stripped.startswith("assert("),
                    f"bare assert found at {fname}:{idx}",
                )


if __name__ == "__main__":
    unittest.main()
