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

    def test_channel_drops_are_partial_sender_identities(self):
        bounded = {0x5293D0, 0x5934C0, 0x593880}
        optional = {0x529E90, 0x52A200, 0x52B450}
        self.assertEqual({pc for pc, r in self.entries.items() if r["layer"] == "L6-sites-channels"},
                         bounded | optional)
        for pc in bounded | optional:
            with self.subTest(pc=hex(pc)):
                hit = self.entries[pc]
                self.assertEqual(hit["cls"], "na:other")
                self.assertIn("partial", hit["evid"])
                self.assertEqual(hit["sub"], "drop-glue" if pc in bounded else "tokio-sync")
                inner = ("futures_channel::mpsc::Sender<T>" if pc in bounded else
                         "core::option::Option<tokio::sync::oneshot::Sender<T>>")
                self.assertEqual(hit["name"], f"core::ptr::drop_in_place::<{inner}>")
                wrong = {**hit, "name": review.PRIOR[pc]["name"]}
                with self.assertRaisesRegex(ValueError, "FDE review mismatch"):
                    review.check_projection({**self.entries, pc: wrong}, self.entries)
                prefix = (hex(pc) + "\t").encode()
                with self.assertRaisesRegex(ValueError, "channel coverage"):
                    review.classify(self.raw.replace(prefix + b"channels\t", prefix + b"high\t"))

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

    def test_expected_formatters_are_entries_but_the_visitors_are_outside_the_denominator(self):
        names = {pc: row["name"] for pc, row in self.entries.items() if row["layer"] == "L6-sites-expected"}
        self.assertEqual(names, {
            0x74E8F0: "<&dyn serde::de::Expected as core::fmt::Display>::fmt",
            0x74FAC0: "<dyn serde::de::Expected as core::fmt::Display>::fmt",
        })
        self.assertTrue(all(self.entries[pc]["cls"] == "na:other" for pc in names))
        self.assertTrue({0x3E5DB0, 0x47A910, 0x506AE0, 0x506B20, 0x506B40}.isdisjoint(self.entries))
        wrong = self.raw.replace(b"<&dyn serde::de::Expected", b"<dyn serde::de::Expected")
        self.assertNotEqual(wrong, self.raw)
        with self.assertRaisesRegex(ValueError, "pinned FDE"):
            review.classify(wrong)

    def test_replay_cleanup_instances_are_distinct_from_main_entries(self):
        names = {pc: row["name"] for pc, row in self.entries.items() if row["layer"] == "L6-sites-replay"}
        self.assertEqual(set(names), {0x37BC10, 0x396DE0, 0x37D0F0})
        self.assertNotIn(0x37CFF0, self.entries)
        self.assertNotIn(0x3E62A0, self.entries)
        self.assertIn("graphwar_game_recorder::EventInfo>", names[0x37BC10])
        self.assertIn("graphwar_game_recorder::EventInfo as serde::de::Deserialize", names[0x396DE0])
        self.assertEqual(names[0x37D0F0], "core::ptr::drop_in_place::<serde_json::error::ErrorCode>")
        wrong = self.raw.replace(b"error::ErrorCode>", b"error::ErrorImpl>")
        self.assertNotEqual(wrong, self.raw)
        with self.assertRaisesRegex(ValueError, "pinned FDE"):
            review.classify(wrong)

    def test_block_edges_and_instruction_offsets_are_checked_before_the_digest(self):
        self.assertEqual(len(self.entries), 219)
        self.assertEqual(sum(r["attributed"] == "entry" for r in self.entries.values()), 67)
        self.assertEqual(sum(r["name"].startswith("block(") for r in self.entries.values()), 4)
        self.assertEqual(sum(r["name"].startswith("mid-insn(") for r in self.entries.values()), 148)
        for pc, role, reason in (
            (0x8A84A0, "block(0x8a8450..0x8a8552, 0x8a849f→0x8a84a0)", "block edge"),
            (0x780562, "block(0x780060..0x7805d3, 0x78044f→0x780277)", "block edge"),
            (0x8A84A0, "mid-insn(0x8a8450..0x8a8552, +1@0x8a849f)", "block edge"),
            (0x8A84E5, "block(0x8a8450..0x8a8552, 0x8a84f0→0x8a84e5)", "instruction"),
            (0x5C6507, "mid-insn(0x5c64f0..0x5c6529, +3@0x5c6505)", "instruction offset"),
        ):
            old = self.entries[pc]["name"].encode()
            self.assertEqual(self.raw.count(old), 1)
            with self.subTest(pc=hex(pc), role=role), self.assertRaisesRegex(ValueError, reason):
                review.classify(self.raw.replace(old, role.encode()))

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
