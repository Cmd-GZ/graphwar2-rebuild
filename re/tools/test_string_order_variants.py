"""Checks for the isolated Linux string build experiment."""

from unittest import TestCase

from string_info_unwind import Compare, K
from string_order_variants import KINDS, METHODS, alternatives, branch


class AlternativeTest(TestCase):
    def test_independent_templates(self):
        sample = "\n".join(branch(event, "plain") for event in METHODS)
        source = "first\n" + sample + "\nlast"
        items = alternatives(source)
        self.assertEqual(items["plain"], source)
        self.assertEqual(set(items), {"plain", *KINDS})
        self.assertEqual(len(set(items.values())), 10)
        for name, text in items.items():
            self.assertTrue(text.startswith("first\n") and text.endswith("\nlast"))
            for event, (_, _, method) in METHODS.items():
                self.assertIn(branch(event, name), text)
                self.assertEqual(text.count(f".{method}("), 1)
        for bad in (sample + sample, sample.replace("NameInfo", "Other"), ""):
            with self.assertRaisesRegex(ValueError, "unmodified"):
                alternatives(bad)

    def test_lock_release_extra_read(self):
        c = Compare.__new__(Compare)
        c.tag, c.conflict, c.unwind, c.swap, c.arm = 60, None, False, "own.take", False
        c.first, c.second = (b"ABCDEF", 13, 0x1234), (b"xyz", 19, 0x2222)
        copy = (b"ABCDEF", 6, 0x5678)
        fields = [0, 32, 8, 16, 24, "own.take"]
        ops = fields + [
            "own.lock",
            "set",
            "queue.lock",
            "queue.give",
            "own.give",
            "own.drop",
        ]
        normal = ((K, c.first), {K: copy}, (K, c.first), [])
        c.check("early", ops, *normal)
        with self.assertRaises(AssertionError):
            c.check("early", ops + [0], *normal)
        with self.assertRaises(AssertionError):
            c.check("split", ops + [0], *normal)
        for role in ("early-tag", "early-tag-call"):
            c.check(role, ops + [0], *normal)
            for changed in (
                ops,
                ops + [0, 0],
                ops[:-1] + [0, ops[-1]],
                ops + [8],
                ops + [32],
            ):
                with self.assertRaises(AssertionError):
                    c.check(role, changed, *normal)
        c.conflict, c.unwind = "own", True
        tail = fields + ["stop", "own.drop", "free.A"]
        busy = (None, {}, None, [(c.first[2], 13, 1, 1, 1)])
        c.check("early", tail + ["resume"], *busy)
        for role in ("early-tag", "early-tag-call"):
            c.check(role, tail + [0, "resume"], *busy)
            for wrong in ([0], ["resume"], ["resume", 0], [8, 16, 0, "resume"]):
                with self.assertRaises(AssertionError):
                    c.check(role, tail + wrong, *busy)
