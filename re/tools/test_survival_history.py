"""Negative controls for the survival loop and its player comparison."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from survival_history import CASES, PINS, expected, expected_failure, check
from survival_player import CANDIDATE, TUPLE, compare_loop, products, EXTRA


class SurvivalTests(TestCase):
    def test_no_early_exit_or_disjoint_loans(self):
        live = ("+L", "life", "+T", "team", "-T", "-L")
        dead = ("+L", "life", "-L")
        self.assertIn("ABXNb", CASES)
        trace = (
            ("getT", "getL", "+L0", "ids", "-L0")
            + live * 2
            + dead
            + live
            + dead
            + ("free", "dropL", "dropT")
        )
        self.assertEqual(expected("ABXNb"), trace)
        self.assertEqual(
            expected(""), ("getT", "getL", "+L0", "ids", "-L0", "dropL", "dropT")
        )
        for wrong in [
            trace[:17] + trace[-3:],
            trace[:7] + ("-L", "+T", "team", "-T") + trace[11:],
        ]:
            m = Mock()
            m.run.side_effect = (
                lambda s, n: wrong if s == "ABXNb" and n else expected(s)
            )
            with self.assertRaises(ValueError):
                check(m, PINS)

    def test_error_prefix_and_column(self):
        self.assertEqual(
            expected_failure(3), ("getT", "getL", "+L0", "ids", "injected", "fail3")
        )
        self.assertEqual(
            expected_failure(4),
            ("getT", "getL", "+L0", "ids", "-L0", "+L", "life", "fail4"),
        )
        m = Mock()
        m.run.side_effect = (
            lambda s, n, i=None: expected(s) if i is None else expected_failure(i)
        )
        m.notes = {i: (1, 2, *v) for i, v in enumerate(PINS)}
        self.assertEqual(check(m, PINS)["team"], 142)
        m.notes[2] = (1, 2, 869, 37)
        with self.assertRaisesRegex(ValueError, "location"):
            check(m, PINS)

    def test_locations_and_calls_must_not_be_interchangeable(self):
        def notes(pins):
            return [(i, "file", *p) for i, p in enumerate(pins)]

        def links(start):
            return [(i, start + (i % 12), "method") for i in range(18)]

        code = list(range(170))
        a = code, links(10), notes(PINS)
        b = code, links(70), notes(CANDIDATE)
        self.assertEqual(compare_loop(a, b, "only7"), 170)
        with self.assertRaisesRegex(ValueError, "locations"):
            compare_loop(a, (*b[:2], notes(TUPLE)), "only7")
        with self.assertRaisesRegex(ValueError, "preparation"):
            compare_loop(a, b, "candidate")
        c = code.copy()
        c[22:26] = [-1] * 4
        self.assertEqual(compare_loop(a, (c, *b[1:]), "candidate"), 166)
        for i, d in [(17, 500), (11, 71)]:
            wrong = b[1].copy()
            wrong[i] = (i, d, "method")
            with self.assertRaises(ValueError):
                compare_loop(a, (code, wrong, b[2]), "only7")

    def test_missing_control_cannot_count_as_a_run(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            for name in ("baseline", "candidate", *EXTRA[:-1]):
                (root / (name + ".so")).touch()
            with self.assertRaisesRegex(ValueError, "missing survival control"):
                products("arm96", root)
            with self.assertRaisesRegex(ValueError, "profile"):
                products("arm", root)
