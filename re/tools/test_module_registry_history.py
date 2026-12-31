"""Counterexamples for weak registry and player-symbol attribution."""

from collections import Counter
from unittest import TestCase

from pending_pair import prediction
from module_registry_history import MAX, check_reference, check_symbols, check_writes


class RegistryWitness(TestCase):
    def test_same_total_cannot_hide_an_outlined_call(self):
        counts = Counter({(20, 0): 25, (19, 0): 16})
        check_reference(counts)
        counts[(20, 0)] -= 1
        counts[(20, 1)] += 1
        with self.assertRaises(ValueError):
            check_reference(counts)

    def test_same_number_of_queries_different_coverage(self):
        # 804 entries in 41 files can also be obtained by dropping a 20
        # and a 19 and substituting 21 and 18.
        with self.assertRaises(ValueError):
            check_reference(Counter({(20, 0): 24, (19, 0): 15, (21, 0): 1, (18, 0): 1}))

    def test_no_writes_to_expired_owners(self):
        check_writes([], 0, MAX, True, "expired")
        with self.assertRaisesRegex(ValueError, "expired"):
            check_writes([(0, 1)], 0, MAX, True, "expired")

    def test_borrow_and_release_order(self):
        events = [(0, 2), (16, MAX), (16, MAX - 1), (0, 1)]
        check_writes(events, 1, MAX - 1, False, "full")
        check_writes(events[:1], 1, MAX, False, "busy")
        for bad in [events[:1], events[:-1], [*events[:2], *events[3:], events[2]]]:
            with self.assertRaisesRegex(ValueError, "order"):
                check_writes(bad, 1, MAX - 1, False, "order")

    def test_old_and_v0_are_not_interchangeable(self):
        rows = [
            f"t _RN23GraphwarModuleContainer13get_module_wk{index}"
            for index in range(20)
        ]
        full = "\n".join(rows)
        check_symbols("linux96v0", full)
        check_symbols("linux96", full.replace("_RN", "_ZN"))
        for bad in (
            full,
            full.replace("_RN", "_ZN", 19),
            "\n".join(rows[:-1] + rows[:1]).replace("_RN", "_ZN"),
        ):
            with self.assertRaisesRegex(ValueError, "weak lookup symbols"):
                check_symbols("linux96", bad)

    def test_listener_build_profiles(self):
        for profile in ("arm96", "arm99"):
            sig, report, early = prediction(profile, "listener")
            self.assertEqual(
                sig, ("input", "two", "Q", "reference", "CPLRD", "held", "joined")
            )
            self.assertEqual((report, early), ("preload", True))
        self.assertEqual(prediction("arm96", "candidate")[1], "report")
        for profile in ("arm96c", "arm99b"):
            with self.assertRaises(ValueError):
                prediction(profile, "listener")

    def test_independent_write_read_and_drop(self):
        want = {
            "arm96": [
                ("CPRLD", "preload"),
                ("CPRLD", "report"),
                ("CPLRD", "preload"),
                ("CPLRD", "report"),
            ],
            "arm99": [
                ("LCPRD", "preload"),
                ("LCPRD", "preload"),
                ("CPLRD", "preload"),
                ("CPLRD", "preload"),
            ],
        }
        for profile in ("arm96", "arm96c", "arm99", "arm99b"):
            for role, expected in zip(
                ("baseline", "draw_only", "registry_only", "candidate"),
                want[profile[:5]],
                strict=True,
            ):
                sig, report, early_drop_read = prediction(profile, role)
                self.assertEqual((sig[4], report), expected)
                self.assertTrue(early_drop_read)
        sig, report, early_drop_read = prediction("android", "reference")
        self.assertEqual((sig[4], report, early_drop_read), ("CPRLD", "report", False))
        for wrong in [
            ("android", "baseline"),
            ("arm99", "other"),
            ("linux99", "candidate"),
        ]:
            with self.assertRaises(ValueError):
                prediction(*wrong)
