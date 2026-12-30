"""Synthetic counterexamples to the desktop string handoff rules."""

from dataclasses import replace
from unittest import TestCase

from desktop_history_vm import Image
from desktop_string_history import KEY, A, B, check_trace

OLD = Image("m50", "x86_64", None, None, 0, None, 0, "")
NEW = replace(OLD, tag="m60")
ARM = replace(NEW, arch="arm64")


def feed(image, reads, result, when="lookup", busy=False):
    check_trace(
        image, when, busy, list(zip(reads, range(len(reads)), strict=True)), result
    )


class StringTrace(TestCase):
    prefix = [0, "case", 32, 8, 16, "get"]
    old = [0, "case", 8, 16, 24, 32, "get", "lock", "set"]
    intel = prefix + ["lock", 24, 8, 16, "set"]
    arm = prefix + ["lock", 8, 16, 24, "set"]

    def test_full_replacement_preserves_the_number(self):
        for when in ("lookup", "lock"):
            for image, trace, words in (
                (OLD, self.old, A),
                (NEW, self.intel, B),
                (ARM, self.arm, B),
            ):
                with self.subTest(tag=image.tag, arch=image.arch, when=when):
                    feed(image, trace, (KEY, words), when)
                    with self.assertRaises(ValueError):
                        feed(image, trace, (KEY ^ 1, words), when)
                    with self.assertRaises(ValueError):
                        feed(image, trace, (KEY, B if words == A else A), when)
                    feed(image, trace, (KEY ^ 1, B), "entry")

    def test_order_changes_which_word_survives(self):
        ab = (*A[:2], B[2])
        ba = (*B[:2], A[2])
        feed(OLD, self.old, (KEY ^ 1, ab), "between")
        feed(NEW, self.intel, (KEY, ba), "between")
        feed(ARM, self.arm, (KEY, ab), "between")
        with self.assertRaises(ValueError):
            feed(ARM, self.arm, (KEY, ba), "between")
        with self.assertRaises(ValueError):
            feed(NEW, self.arm, (KEY, ba), "between")

    def test_busy_stops_before_late_fields(self):
        for image in (NEW, ARM):
            feed(image, self.prefix + ["busy"], None, busy=True)
            for extra in (["lock"], [24], [8, 16], [24, 8, 16], ["set"]):
                with self.assertRaises(ValueError):
                    feed(image, self.prefix + extra + ["busy"], None, busy=True)
            with self.assertRaises(ValueError):
                feed(image, self.prefix + ["busy"], (KEY, A), busy=True)

    def test_missing_preload_or_reread(self):
        for image, trace in ((OLD, self.old), (NEW, self.intel), (ARM, self.arm)):
            for i in range(len(trace)):
                with self.assertRaises(ValueError):
                    feed(image, trace[:i] + trace[i + 1 :], (KEY, A), when=None)
