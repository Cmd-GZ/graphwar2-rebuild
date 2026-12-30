"""Negative controls for state selection, loan order, and compiled source variants."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from pending_state_history import (
    CASES,
    check_matrix,
    check_producer,
    check_variant,
    compare_bodies,
    expect_paths,
    original_signature,
    variant_signature,
)


class StatePaths(TestCase):
    def test_argument_and_reload_diverge_even_between_two_waiting_states(self):
        paths = {2: (11, 21), 3: (), 4: (14, 24)}
        for before, after in ((2, 4), (4, 2), (2, 3), (3, 4)):
            for reload in (False, True):
                got = paths[after if reload else before]
                expect_paths(got, paths, reload, before, after)
                with self.assertRaisesRegex(ValueError, "selection"):
                    expect_paths(got, paths, not reload, before, after)

    def test_shared_loan_and_two_sources(self):
        expected = original_signature("a60", "arm64")
        check_variant("arm96", "argument", expected)
        check_variant("arm96c", "held", expected)
        for profile, role in (
            ("arm96", "combined"),
            ("arm96", "delayed"),
            ("arm96", "field-single"),
            ("arm99", "argument"),
        ):
            with self.subTest(profile=profile, role=role):
                with self.assertRaises(ValueError):
                    check_variant(profile, role, expected)
        self.assertNotEqual(original_signature("m60", "arm64"), expected)
        self.assertNotEqual(
            original_signature("l50", "x86_64"), original_signature("l53a", "x86_64")
        )
        self.assertEqual(
            variant_signature("arm99b", "argument"),
            variant_signature("arm99", "argument"),
        )

    def test_body_checks_compare_both_positive_and_negative_variants(self):
        bodies = {k: b"a" for k in CASES}
        bodies.update(combined=b"b", delayed=b"c")
        compare_bodies(bodies)
        for k in CASES:
            with self.subTest(case=k):
                with self.assertRaises(ValueError):
                    compare_bodies(
                        dict(
                            bodies,
                            **{k: b"a" if k in ("combined", "delayed") else b"d"},
                        )
                    )

    def test_missing_player_cannot_count_as_a_profile(self):
        with TemporaryDirectory() as path:
            with self.assertRaisesRegex(ValueError, "missing player"):
                check_matrix("win96", Path(path))

    def test_compiler_identity_must_be_present_and_unique(self):
        old = rb"rustc/ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96/a.rs"
        new = rb"rustc\58cf8f9c35b355199727627d07ae34a4e2846d67\b.rs"
        check_producer("win96", old)
        check_producer("linux99", new)
        for data in (b"", new, old + new):
            with self.assertRaisesRegex(ValueError, "rustc"):
                check_producer("linux96", data)
