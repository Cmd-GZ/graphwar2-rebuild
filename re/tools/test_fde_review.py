"""Regression checks for address coverage, superseded evidence and live labels."""

import unittest

import fde_review as review


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = (review.FIX / review.TSV).read_bytes()
        cls.entries = review.classify(cls.raw)

    def project(self, previous, starts=None, coverage=(), manual=()):
        return review.entries(review.FIX.parent, self.entries if starts is None else starts,
                              coverage, previous, manual)

    def test_replacement_requires_the_exact_previous_verdict(self):
        self.assertEqual(self.project(review.PRIOR), self.entries)
        for pc, original in review.PRIOR.items():
            previous = dict(review.PRIOR)
            del previous[pc]
            with self.assertRaisesRegex(ValueError, "prior L6"):
                self.project(previous)
            for key in original:
                with self.subTest(pc=hex(pc), field=key):
                    previous[pc] = {**original, key: "changed"}
                    with self.assertRaisesRegex(ValueError, "v3 attribution"):
                        self.project(previous)

    def test_only_observed_overlaps_are_allowed(self):
        pc = min(self.entries.keys() - review.PRIOR.keys())
        with self.assertRaisesRegex(ValueError, "prior L6"):
            self.project({**review.PRIOR, pc: self.entries[pc]})
        with self.assertRaisesRegex(ValueError, "denominator"):
            self.project(review.PRIOR, self.entries.keys() - {pc})
        for key in ("coverage", "manual"):
            with self.assertRaisesRegex(ValueError, "collides"):
                self.project(review.PRIOR, **{key: [pc]})

    def test_source_classes_and_every_projected_field(self):
        review.check_projection(self.entries, self.entries)
        for pc, hit in self.entries.items():
            if pc not in review.PRIOR:
                old = review.before(pc, hit["layer"].removeprefix(review.PREFIX))
                keys = ("layer", "cls", "sub")
                row = dict(zip(keys, old), addr=hex(pc))
                review.check_initial(row, hit)
                for key in keys:
                    with self.assertRaisesRegex(ValueError, "initial classification"):
                        review.check_initial({**row, key: ""}, hit)
            for key in hit:
                with self.subTest(pc=hex(pc), field=key):
                    changed = {**self.entries, pc: {**hit, key: ""}}
                    with self.assertRaisesRegex(ValueError, "FDE review"):
                        review.check_projection(changed, self.entries)

    def test_ledger_must_match_the_pinned_source(self):
        header, first, second, *rest = self.raw.splitlines(keepends=True)
        for raw in (self.raw + first, self.raw[:-1], header + second + first + b"".join(rest),
                    self.raw.replace(b"mid-insn(", b"entry(", 1),
                    self.raw.replace(b"na:other", b"implemented", 1)):
            self.assertNotEqual(raw, self.raw)
            with self.assertRaises(ValueError):
                review.classify(raw)


if __name__ == "__main__":
    unittest.main()
