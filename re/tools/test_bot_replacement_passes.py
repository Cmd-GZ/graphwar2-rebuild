"""Exercise the pass reader with short, deliberately incomplete IR fragments."""

import unittest
from bot_replacement_passes import classify, history, shared_read

LENGTH = """
  %4 = getelementptr inbounds nuw i8, ptr %1, i64 16

10:
  %11 = load i64, ptr %4, align 8
  %12 = icmp eq i64 %11, 0
  br i1 %12, label %40, label %13

20:
  %21 = load i64, ptr %4, align 8
  %22 = icmp ugt i64 %21, 1
  br i1 %22, label %23, label %40

30:
  %31 = load i64, ptr %4, align 8
  %32 = icmp ugt i64 %31, 2
  br i1 %32, label %33, label %40

40: ; preds = %10, %30, %20
  invoke void @option13unwrap_failed()
}
"""
FOLDED = """
10:
  br i1 false, label %40, label %13

20:
  br i1 true, label %23, label %40

30:
  br i1 true, label %33, label %40

40: ; preds = %10, %30, %20
  invoke void @option13unwrap_failed()
}
"""


class ReplacementPassTests(unittest.TestCase):
    def test_branch_direction_rank_and_same_slot(self):
        self.assertEqual(classify(LENGTH), "L")
        for wrong in (
            LENGTH.replace("label %40, label %13", "label %13, label %40"),
            LENGTH.replace(", 2\n", ", 1\n"),
            LENGTH.replace("ptr %4,", "ptr %9,", 1),
            LENGTH.replace("i64 16", "i64 8"),
            LENGTH.replace(" %30, %20", " %20, %20"),
            LENGTH.replace("30:\n", "50:\n  br label %40\n\n30:\n"),
        ):
            with self.assertRaises(AssertionError):
                classify(wrong)

    def test_constant_edge_cannot_reach_failure(self):
        self.assertEqual(classify(FOLDED), "C")
        with self.assertRaises(AssertionError):
            classify(FOLDED.replace("br i1 false", "br i1 true"))

    def test_three_original_guards_must_survive(self):
        body = LENGTH.replace("i64 %21,", "i64 %11,").replace("i64 %31,", "i64 %11,")
        shared_read(body)
        with self.assertRaises(AssertionError):
            shared_read(LENGTH)
        with self.assertRaises(AssertionError):
            shared_read(body.replace("label %40", "label %41", 1))

    def test_missing_pass_is_not_elision(self):
        with self.assertRaisesRegex(AssertionError, "pass history"):
            history("; *** IR Dump After EarlyCSEPass on foo ***\n", "foo", True)
