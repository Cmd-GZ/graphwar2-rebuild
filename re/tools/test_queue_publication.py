"""Reject publication and branch mutations that leave the final queue intact."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from queue_publication import publication, validate, MAIN, QUEUE
from queue_player import variants, compare


class QueueTests(TestCase):
    def test_every_byte_exactly_once(self):
        words = [(j, MAIN + j, 8, 7) for j in reversed(range(0, 72, 8))]
        length = (80, QUEUE + 24, 8, 3)

        def inspect(seq):
            return publication(seq, MAIN, QUEUE + 24, 3)

        self.assertEqual(inspect([length, *words]), ("length-first", 80, 64, 0))
        self.assertEqual(inspect([*words, length]), ("length-last", 80, 64, 0))
        for wrong in (
            [*words[:4], length, *words[4:]],
            [length, *words[1:]],
            [length, *words[1:], words[1]],
            [length, *words, length],
            [(80, QUEUE + 24, 4, 3), *words],
            [(80, QUEUE + 24, 8, 4), *words],
        ):
            with self.assertRaises(ValueError):
                inspect(wrong)

    def test_direct_and_flush_change_together(self):
        last = ("length-last",)
        first = ("length-first",)
        for early, order in ((True, last), (False, first)):
            marks = {0: order, 1: last, "flush": order}
            validate(marks, early, early)
            with self.assertRaises(ValueError):
                validate(marks, not early, early)
            for key in marks:
                wrong = marks.copy()
                wrong[key] = last if wrong[key] == first else first
                with self.assertRaises(ValueError):
                    validate(wrong, early, early)

    def test_boolean_branch_must_target_the_same_slot(self):
        a = list(range(69))
        a[7:9] = [0x7100051F, 0x54000301]
        b = a[:7] + [0x36000308] + a[9:]
        calls = [(i, 1 + i % 4, {"a"}) for i in range(10, 16)]
        shifted = [(i - 1, d, n) for i, d, n in calls]
        flush = (list(range(65)), [(i, 1 + i, {"a"}) for i in range(5)], [])
        ref = ((a, calls, []), flush)
        compare(ref, ref, True)
        compare(ref, ((b, shifted, []), flush), False)
        for index, mask in ((7, 1), (7, 32), (7, 1 << 19), (7, 1 << 24), (25, 1)):
            bad = b.copy()
            bad[index] ^= mask
            with self.assertRaises(ValueError):
                compare(ref, ((bad, shifted, []), flush), False)
        with self.assertRaises(ValueError):
            compare(
                ref, ((b, [(i, d + 50, n) for i, d, n in shifted], []), flush), False
            )

    def test_missing_compiler_control_not_accepted(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            (root / "regular.so").touch()
            self.assertEqual(len(variants("arm99", root)), 1)
            for name in ("arm96", "linux96", "win96", "missing"):
                with self.assertRaises(ValueError):
                    variants(name, root)
