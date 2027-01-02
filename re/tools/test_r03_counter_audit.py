"""Positive and negative unit tests for R03 counter_ok diagnostics (-O -B safe)."""

import unittest

import r03_counter_audit as ca


def eff(value):
    body = {"pos_x": 0.0, "pos_y": 0.0, "effect_type": "ExplosionEffect", "start_tick": 1}
    if value is not None:
        body["effect_id"] = value
    return {"event": {"EffectInfo": body}, "tick": 1}


def other(kind="GameStateInfo"):
    return {"event": {kind: {"game_state": "CalculatingResults"}}, "tick": 1}


class TestR03CounterAudit(unittest.TestCase):
    def test_single_readable_id_reports_zero_adjacent_pairs(self):
        diag = ca.analyze_projected_events([other(), eff(7)])
        self.assertEqual(diag["effect_slots"], 1)
        self.assertEqual(diag["readable_count"], 1)
        self.assertEqual(diag["valid_adjacent_pairs"], 0)
        self.assertEqual(diag["contiguous_pairs"], 0)
        self.assertEqual(diag["skip_count"], 0)
        self.assertEqual(diag["unreadable_fields"], 0)
        ca.validate_counter_diag({"ours": diag, "observed": diag}, True, require_ok=True)
        summary = ca.summarize_jsonl_rows(
            [{"file": "100", "batch": 0, "counter_ok": True, "counter_diag": {"ours": diag, "observed": diag}}],
            require_diag=True,
            require_ok=True,
        )
        self.assertEqual(summary["ours_zero_pair_batches"], 1)
        self.assertEqual(summary["observed_zero_pair_batches"], 1)
        self.assertEqual(summary["either_zero_pair_batches"], 1)

    def test_contiguous_and_skipped_ids(self):
        diag = ca.analyze_projected_events([eff(10), eff(11), eff(14), eff(15)])
        self.assertEqual(diag["valid_adjacent_pairs"], 3)
        self.assertEqual(diag["contiguous_pairs"], 2)
        self.assertEqual(diag["skip_count"], 1)
        self.assertEqual(diag["skips"], [[11, 14]])
        self.assertEqual(diag["non_monotonic_count"], 0)
        self.assertEqual(diag["unreadable_fields"], 0)
        ca.validate_counter_diag({"ours": diag, "observed": diag}, True, require_ok=True)

    def test_unreadable_gap_hiding_jump_is_caught_and_fails_counter_ok(self):
        diag = ca.analyze_projected_events([other(), eff(10), eff("bad"), eff(13)])
        self.assertEqual(diag["effect_slots"], 3)
        self.assertEqual(diag["readable_count"], 2)
        self.assertEqual(diag["valid_adjacent_pairs"], 0)
        self.assertEqual(diag["unreadable_fields"], 1)
        self.assertEqual(diag["unreadable_indices"], [2])
        self.assertEqual(diag["gap_skips"], [[10, 13]])
        self.assertEqual(diag["gap_non_monotonic"], [])
        # Passing counter_ok=True must be rejected!
        with self.assertRaises(ValueError):
            ca.validate_counter_diag({"ours": diag, "observed": diag}, True)
        # counter_ok=False is consistent with the failed diagnostic.
        ca.validate_counter_diag({"ours": diag, "observed": diag}, False)
        with self.assertRaises(ValueError):
            ca.validate_counter_diag({"ours": diag, "observed": diag}, False, require_ok=True)

    def test_missing_effect_id_and_bool_or_float_unreadable(self):
        diag = ca.analyze_projected_events([eff(None), eff(True), eff(1.5), eff(2)])
        self.assertEqual(diag["effect_slots"], 4)
        self.assertEqual(diag["readable_count"], 1)
        self.assertEqual(diag["unreadable_fields"], 3)
        self.assertEqual(diag["unreadable_indices"], [0, 1, 2])
        with self.assertRaises(ValueError):
            ca.validate_counter_diag({"ours": diag, "observed": diag}, True)

    def test_negative_zero_json_token_is_flagged_unreadable(self):
        raw_line = (
            '{"event":{"EffectInfo":{"effect_id":-0,"pos_x":0.0,"pos_y":0.0,'
            '"effect_type":"ExplosionEffect","start_tick":1}},"tick":1}'
        )
        parsed = ca.parse_json_line(raw_line)
        diag = ca.analyze_projected_events([parsed])
        self.assertEqual(diag["effect_slots"], 1)
        self.assertEqual(diag["readable_count"], 0)
        self.assertEqual(diag["unreadable_fields"], 1)
        self.assertEqual(diag["unreadable_indices"], [0])
        with self.assertRaises(ValueError):
            ca.validate_counter_diag({"ours": diag, "observed": diag}, True)
        ca.validate_counter_diag({"ours": diag, "observed": diag}, False)

    def test_unreadable_gap_hiding_non_monotonic_drop(self):
        diag = ca.analyze_projected_events([eff(10), eff(None), eff(9)])
        self.assertEqual(diag["unreadable_fields"], 1)
        self.assertEqual(diag["gap_non_monotonic"], [[10, 9]])
        with self.assertRaises(ValueError):
            ca.validate_counter_diag({"ours": diag, "observed": diag}, True)

    def test_non_monotonic_adjacent_equal_and_decreasing(self):
        diag = ca.analyze_projected_events([eff(10), eff(10), eff(8)])
        self.assertEqual(diag["valid_adjacent_pairs"], 2)
        self.assertEqual(diag["non_monotonic_count"], 2)
        self.assertEqual(diag["non_monotonic_pairs"], [[10, 10], [10, 8]])
        with self.assertRaises(ValueError):
            ca.validate_counter_diag({"ours": diag, "observed": diag}, True)
        ca.validate_counter_diag({"ours": diag, "observed": diag}, False)

    def test_tampered_diag_invariants_rejected(self):
        good = ca.analyze_projected_events([eff(1), eff(2)])
        for mut in (
            {**good, "valid_adjacent_pairs": 0},
            {**good, "contiguous_pairs": 0},
            {**good, "skip_count": 1},
            {**good, "skips": [[1, 2]]},
            {**good, "unreadable_indices": [0]},
            {**good, "gap_skips": [[1, 3]]},
            {**good, "effect_slots": True},
        ):
            with self.subTest(mut=mut), self.assertRaises(ValueError):
                ca.validate_side_diag(mut, "ours")


if __name__ == "__main__":
    unittest.main()
