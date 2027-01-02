"""Unit tests and negative controls for R03 §878 clock-sync write-interval audit (-O -B safe)."""

import unittest

import r03_sync_interval_audit as sa


class TestR03SyncIntervalAudit(unittest.TestCase):
    def test_verify_model_and_paired_counterexamples(self):
        rep = sa.verify_model()
        self.assertGreaterEqual(rep["equivalence_family_size"], 2)
        self.assertIn(373_916_666, rep["distinct_write_intervals_ns"])
        self.assertIn(142_444_444, rep["distinct_write_intervals_ns"])
        self.assertFalse(rep["drain_only_assessment"]["identifiable"])
        self.assertIsNone(rep["drain_only_assessment"]["observed_write_interval_ns"])
        self.assertEqual(rep["drain_only_assessment"]["drain_interval_ns"], sa.GAP)
        self.assertTrue(rep["direct_hook_a"]["identifiable"])
        self.assertTrue(rep["direct_hook_b"]["identifiable"])
        self.assertNotEqual(
            rep["direct_hook_a"]["observed_write_interval_ns"],
            rep["direct_hook_b"]["observed_write_interval_ns"],
        )

    def test_single_write_counterexample_preserves_replay_stamps(self):
        two_writes = sa.simulate_catchup(14, 187, 84, 100)
        one_write = sa.simulate_catchup(14, 187, 83, 99)
        self.assertEqual(two_writes["stamps"], one_write["stamps"])
        self.assertEqual(len(two_writes["writes"]), 2)
        self.assertEqual(len(one_write["writes"]), 1)
        self.assertEqual(one_write["drains"], [[0, 20], [sa.GAP, 0]])

    def test_negative_controls_reject_invalid_inputs_and_drain_misattribution(self):
        # Historical §715 drain-only data (641 ms apart, identical 7 stamps) must NOT be identifiable.
        hist_drains = [[0, 20], [sa.GAP, 20]]
        hist_stamps = [1, 8, 8, 50, 61, 61, 77]
        verdict = sa.WriteDrainObserver.assess(hist_drains, hist_stamps, direct_writes=None)
        self.assertFalse(verdict["identifiable"])
        self.assertGreater(len(verdict["competing_write_intervals_ns"]), 1)
        self.assertNotIn(sa.GAP, verdict["competing_write_intervals_ns"])

        # Non-monotonic direct write timestamps must be rejected.
        with self.assertRaises(ValueError):
            sa.WriteDrainObserver.assess(
                hist_drains,
                hist_stamps,
                direct_writes=[[60, 50, 200_000_000], [70, 60, 100_000_000]],
            )

        # Invalid cut or out-of-window sync_step must be rejected.
        with self.assertRaises(ValueError):
            sa.simulate_catchup(14, 100, 84, 100)
        with self.assertRaises(ValueError):
            sa.simulate_catchup(10, 187, 84, 100)


if __name__ == "__main__":
    unittest.main()
