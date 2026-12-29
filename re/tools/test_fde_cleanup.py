"""Counterexamples that require no local originals, network or generated ledgers."""

from struct import pack
from types import SimpleNamespace
import importlib.util
import unittest

import fde_cleanup as f
import fde_dependencies as deps
from acceptance import table


def image(data):
    return SimpleNamespace(
        fde_ranges=[(0x100, len(data))],
        rel={0x200: 0x501},
        read=lambda p, n: data[p - 0x100 : p - 0x100 + n],
    )


class Tables(unittest.TestCase):
    def test_coverage_of_historical_intervals(self):
        cleanup = f.validate()
        families = deps.validate()
        pending = {
            int(a, 16): int(row["fde_end"], 16)
            for a, row in table(f.ROOT, "v3_task_f2_hrest_rest", "fde_start").items()
            if row["verdict"] == "preclass" and row["risk_tier"] in {"high", "medium"}
        }
        self.assertEqual((len(cleanup), len(families), len(pending)), (75, 117, 192))
        actual = {a: int(row["fde_end"], 16) for a, row in cleanup.items()}
        actual.update({a: int(row["end"], 16) for a, row in families.items()})
        self.assertEqual(actual, pending)
        keys = sorted(actual)
        self.assertTrue(all(actual[a] <= b for a, b in zip(keys, keys[1:])))
        for name in ("global_triage", "fde_review"):
            self.assertFalse(actual.keys() & {int(a, 16) for a in table(f.ROOT, name)})

    def test_reviewed_dependency_notes_and_endings(self):
        chosen = deps.selection(f.ROOT)[2]
        raw = deps.TSV.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(
            deps.classify(raw, chosen),
            deps.classify(raw.replace(b"\n", b"\r\n"), chosen),
        )
        with self.assertRaisesRegex(ValueError, "grade"):
            deps.classify(
                raw.replace("〔推断〕".encode(), "〔观测〕".encode(), 1), chosen
            )
        with self.assertRaisesRegex(ValueError, "pinned observations"):
            deps.classify(raw.replace(b"HeaderMap", b"PoolClient", 1), chosen)


class Synthetic(unittest.TestCase):
    def test_cohort_and_ceiling(self):
        row = dict.fromkeys(f.FIELDS, "-")
        row.update(
            fde_start="0x100",
            fde_end="0x110",
            grade="推断",
            scope="library",
            risk="high",
        )
        source = {0x100: dict(row, fde_size="16", risk_tier="high")}
        self.assertEqual(f.structure([row], source), {0x100: row})
        for rows in (
            [],
            [row, row],
            [dict(row, risk="medium")],
            [dict(row, fde_end="0x111")],
            [dict(row, fde_start="0x101")],
            [dict(row, grade="观测")],
            [dict(row, scope="unknown")],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                f.structure(rows, source)

    @unittest.skipUnless(
        importlib.util.find_spec("capstone"), "instruction tests require capstone"
    )
    def test_direct_indirect_and_non_instruction(self):
        # One fake E8 is part of a mov immediate. The indirect call reads a slot.
        data = (
            b"\xb8\xe8\0\0\0\xe8"
            + pack("<i", 0x500 - 0x10A)
            + b"\x48\x8d\x05"
            + pack("<i", 0x502 - 0x111)
            + b"\xff\x15"
            + pack("<i", 0x200 - 0x117)
            + b"\xc3"
        )
        self.assertEqual(
            f.incoming(image(data), range(0x100, 0x503)),
            {0x500: "call:0x105", 0x501: "slot:0x200", 0x502: "lea:0x10a"},
        )
        _, refs, starts = f.body(image(data), 0x100, 0x100 + len(data))
        self.assertIn("0x111>@0x200>0x501", refs)
        self.assertNotIn(0x101, starts)
        with self.assertRaisesRegex(ValueError, "partial"):
            f.incoming(image(data + b"\xe8"), {0x500})

    @unittest.skipUnless(
        importlib.util.find_spec("capstone"), "instruction tests require capstone"
    )
    def test_normalization_preserves_identity_and_constants(self):
        def shape(a, b, imm=8, skip=1):
            code = (
                b"\xe8"
                + pack("<i", a - 0x105)
                + b"\xe8"
                + pack("<i", b - 0x10A)
                + bytes([0x6A, imm, 0x74, skip, 0x90, 0xC3])
            )
            return f.body(image(code), 0x100, 0x100 + len(code))

        x = shape(0x800, 0x800)
        y = shape(0x900, 0x900)
        self.assertEqual(x[0], y[0])
        self.assertNotEqual(x[1], y[1])
        for bad in (
            shape(0x800, 0x900),
            shape(0x800, 0x800, 9),
            shape(0x800, 0x800, 8, 0),
        ):
            self.assertNotEqual(x[0], bad[0])


if __name__ == "__main__":
    unittest.main()
