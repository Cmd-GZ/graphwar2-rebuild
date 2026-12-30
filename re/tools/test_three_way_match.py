"""Checks on synthetic PE layouts. These tests require no DLL or external tools."""

from contextlib import redirect_stderr
from io import StringIO
from itertools import permutations
import unittest

import three_way_match as m


class Image:
    path = "sample.dll"
    sec = {".text": {"addr": 0x100, "vsize": 0x100}}

    def __init__(self, spans=(), symbols=()):
        self.spans = spans
        self.symbols = symbols

    def pdata(self):
        return [(a, b, 0) for a, b in self.spans]

    def coff_symbols(self):
        return list(self.symbols)


def observed(pe):
    result = m.pe_universe(pe)
    return [(r["va"], r["end"], r["name"]) for r in result.values()]


class PeUniverseTests(unittest.TestCase):
    def test_successive_leaves_before_pdata(self):
        # Same geometry as Cursor then TransferEncoding at +0x10 in 2.0.60.
        symbols = [
            ("Cursor", 0x120, True),
            ("TransferEncoding", 0x130, True),
            ("alias", 0x130, True),
        ]
        for order in permutations(symbols):
            with self.subTest(order=order):
                self.assertEqual(
                    observed(Image([(0x180, 0x195)], order)),
                    [
                        (0x120, 0x130, ["Cursor"]),
                        (0x130, 0x180, ["TransferEncoding", "alias"]),
                        (0x180, 0x195, []),
                    ],
                )

    def test_real_half_open_ranges_gaps_and_interior(self):
        image = Image(
            [(0x180, 0x190), (0x100, 0x110), (0x110, 0x120)],
            [
                ("second", 0x110, True),
                ("first", 0x100, True),
                ("alias", 0x100, True),
                ("inner", 0x10F, True),
                ("leaf", 0x120, True),
                ("data", 0x160, False),
                ("end", 0x1FF, True),
            ],
        )
        err = StringIO()
        with redirect_stderr(err):
            u = m.pe_universe(image)
        self.assertIn(": 1 ", err.getvalue())
        self.assertEqual(list(u), [0x100, 0x110, 0x120, 0x180, 0x1FF])
        self.assertEqual(u[0x100]["name"], ["alias", "first", "inner"])
        self.assertEqual(u[0x110]["name"], ["second"])
        self.assertEqual(u[0x120]["end"], 0x180)
        self.assertEqual(u[0x180]["end"], 0x190)
        self.assertEqual(u[0x1FF]["end"], 0x200)
        for va, owner in [
            (0xFF, None),
            (0x100, 0x100),
            (0x10F, 0x100),
            (0x110, 0x110),
            (0x120, 0x120),
            (0x180, 0x180),
            (0x18F, 0x180),
            (0x190, None),
            (0x1FE, None),
            (0x1FF, 0x1FF),
            (0x200, None),
        ]:
            self.assertEqual(m.owner_of(list(u), u, va), owner, hex(va))

    def test_no_pdata_and_no_symbols(self):
        self.assertEqual(observed(Image()), [])
        self.assertEqual(observed(Image([(0x110, 0x115)])), [(0x110, 0x115, [])])
        self.assertEqual(
            observed(Image(symbols=[("a", 0x100, True), ("b", 0x101, True)])),
            [(0x100, 0x101, ["a"]), (0x101, 0x200, ["b"])],
        )

    def test_invalid_ranges_do_not_create_bogus_owners(self):
        for spans in (
            [(0xFF, 0x101)],
            [(0x1F0, 0x201)],
            [(0x100, 0x100)],
            [(0x100, 0x130), (0x120, 0x131)],
        ):
            with self.subTest(spans=spans), self.assertRaises(ValueError):
                m.pe_universe(Image(spans))
        for va in (0xFF, 0x200, 0x210):
            with self.subTest(va=va), self.assertRaises(ValueError):
                m.pe_universe(Image(symbols=[("oob", va, True)]))


if __name__ == "__main__":
    unittest.main()
