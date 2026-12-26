"""Independent selection, provenance and corruption checks for the late review."""
import csv
import io
import unittest

import entry_review as review


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = (review.FIX / review.TSV).read_bytes()
        cls.entries = review.classify(cls.data)

    def test_historical_selectors_and_live_values(self):
        groups = review.selectors()
        self.assertEqual({key: len(value) for key, value in groups.items()}, review.SIZES)
        remaining = set(self.entries)
        for key, selected in groups.items():
            for a, (lo, hi) in selected.items():
                remaining.remove(a)
                self.assertLessEqual(lo, a)
                self.assertLess(a, hi)
                self.assertEqual(self.entries[a]["layer"], review.PREFIX + key)
                self.assertEqual(self.entries[a]["attributed"], "fragment" if a != lo else "entry")
        self.assertFalse(remaining)
        self.assertEqual(self.entries[0x890228]["sub"], "dup:ghidra-split")
        self.assertIn("formatted", self.entries[0x860020]["name"])
        self.assertIn("Receiver", self.entries[0x6d3f60]["name"])
        self.assertIn("trim_start_matches", self.entries[0x6dae20]["name"])
        self.assertTrue({0x6b4480, 0x6b8700}.isdisjoint(self.entries))
        self.assertIn("assert_failed", self.entries[0x6a7bd6]["name"])
        self.assertEqual(self.entries[0x6785a0]["name"], self.entries[0x543460]["name"])
        self.assertNotEqual(self.entries[0x6785a0]["layer"], self.entries[0x543460]["layer"])
        review.check_live(self.entries)

    def test_corrupted_observations(self):
        lines = self.data.splitlines(keepends=True)
        for corrupted in (lines[:-1], lines + lines[-1:], [lines[0], lines[2], lines[1], *lines[3:]]):
            with self.assertRaises(ValueError):
                review.classify(b"".join(corrupted))
        for old, new in [
                ("0x890228\tgdext\t0x890220", "0x890228\tgdext\t0x890228"),
                ("0x860020\tclap\t0x860020\t0x860060", "0x860020\tclap\t0x860020\t0x860061"),
                ("region:gdext", "region:other"), ("L-none", "L5-region"),
                ("na:std-mono", "implemented"), ("观测\t推断", "观测\t逐位"),
                ("trim_start_matches", "trim_matches"), ("clap_calls", "headers_6b")]:
            with self.subTest(old=old):
                bad = self.data.replace(old.encode(), new.encode(), 1)
                self.assertNotEqual(self.data, bad)
                with self.assertRaises(ValueError):
                    review.classify(bad)

    def test_collisions(self):
        starts = set(self.entries)
        chosen = {0x860020}
        for args in [(starts - chosen, (), (), ()), (starts, chosen, (), ()),
                     (starts, (), chosen, ()), (starts, (), (), chosen)]:
            with self.assertRaisesRegex(ValueError, "collision"):
                review.entries(review.FIX.parent, *args)

    def test_live_duplicate_missing_or_changed(self):
        def encode(items):
            out = io.StringIO()
            writer = csv.DictWriter(out, ["addr", *next(iter(self.entries.values()))], delimiter="\t")
            writer.writeheader()
            writer.writerows(items)
            return out.getvalue().encode()

        live = [dict(addr=hex(a), **fields) for a, fields in self.entries.items()]
        review.check_live(self.entries, encode(live))
        for change in ([], [live[0], live[0]], [dict(live[0], layer="L-none")],
                       [dict(live[0], name="incorrect")], [dict(live[0], evid="unverified")],
                       [live[0], dict(live[0], addr="0x1")]):
            with self.assertRaises(ValueError):
                review.check_live(self.entries, encode([*change, *live[1:]]))


if __name__ == "__main__":
    unittest.main()
