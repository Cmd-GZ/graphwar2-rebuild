"""Negative and boundary cases for the soldier table projections."""

from csv import DictReader
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import soldier_table_history as s


class TableTest(unittest.TestCase):
    def test_owner_hit_precedes_removal_even_on_key_hit(self):
        case = False, s.SELF, s.UNIT, 0, False, False
        reason, (trace, visits, packets, removed) = s.expected(*case)
        self.assertIsNone(reason)
        self.assertEqual(
            trace,
            (
                "tag",
                "id",
                "size",
                "get",
                "key",
                "owner",
                "check",
                "+",
                "emit",
                "length",
                "-",
                "erase",
                "count",
            ),
        )
        self.assertEqual(visits, (15, 15))
        self.assertEqual(packets, (s.packet(14, s.UNIT),))
        self.assertEqual(removed, (15,))
        self.assertFalse(s.expected(*case, skip=True)[1][2])

    def test_empty_and_wrong_tag(self):
        case = False, {}, 0, 1, False
        self.assertEqual(s.expected(*case, False)[1][0], ("tag", "id", "size"))
        self.assertEqual(s.expected(*case, False, defer=True)[1][0], ("tag", "size"))
        self.assertEqual(s.expected(*case, True)[1][0], ("tag", "fail"))
        self.assertEqual(
            s.expected(*case, True, closure=True)[1][0], ("tag", "id", "fail")
        )

    def test_deletion_without_matching_owner_never_borrows_the_queue(self):
        r, (trace, _, packets, removed) = s.expected(
            False, s.KEY, s.UNIT, s.MASK, False, False
        )
        self.assertIsNone(r)
        self.assertEqual((packets, removed), ((), (2,)))
        self.assertNotIn("check", trace)

    def test_second_borrow_keeps_only_the_completed_prefix(self):
        reason, (trace, _, packets, removed) = s.expected(
            False, s.MANY, s.UNIT, 0, True, False
        )
        self.assertEqual(reason, "remove")
        self.assertEqual(trace[-4:], ("key", "owner", "check", "fail"))
        self.assertEqual((packets, removed), ((s.packet(14, 71),), (3,)))

    def test_value_copy_cannot_hide_behind_identical_packets(self):
        case = True, s.MANY, 0, 0, True, False
        a = s.expected(*case)[1]
        b = s.expected(*case, copy=True)[1]
        self.assertEqual(a[1:], b[1:])
        self.assertNotEqual(a[0], b[0])
        self.assertLess(a[0].index("+"), a[0].index("row"))
        self.assertLess(b[0].index("row"), b[0].index("+"))

    def test_control_bytes_wrap_at_the_end_of_the_table(self):
        for length in (7, 8, 15, 16):
            rows = {(60 + i) % 64 for i in range(length)}
            for width in (8, 16):
                self.assertEqual(
                    list(s.erase_codes(rows, [63], width)),
                    [(63, 128 if length >= width else 255)],
                )
        self.assertEqual(
            list(s.erase_codes(set(range(8)), [1, 2], 8)), [(1, 128), (2, 128)]
        )

    def test_original_entry_inventory(self):
        with s.TABLE.open(encoding="ascii") as f:
            rows = list(DictReader(f, delimiter="\t"))
        self.assertEqual(len(rows), 41)
        self.assertEqual(len({(r["build"], r["arch"]) for r in rows}), 41)
        self.assertEqual(
            {r["build"] for r in rows if r["dispatch"] == "closure"},
            {"m56", "m57", "m60"},
        )
        self.assertEqual(len({r["logical_sha256"] for r in rows}), 1)
        self.assertEqual(len({r["trace_sha256"] for r in rows}), 2)
        for r in rows:
            self.assertEqual((r["returns"], r["stops"]), ("72", "30"))
            self.assertEqual(
                (r["deleted"], r["empty"]),
                ("38", "46") if r["arch"] == "arm64" else ("30", "54"),
            )


if __name__ == "__main__":
    unittest.main()
