"""Exercise the full x86 location scanner on tiny, in-memory sections."""

from functools import partial
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import capstone as cs

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loc_xrefs as lx


class BoundedLocationScanTest(unittest.TestCase):
    def test_window_must_advance(self):
        for limit in (0, -1):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                list(lx._x86_instructions(None, b"\x90", 0, limit=limit))

    def test_complete_instructions_and_first_invalid_byte(self):
        md = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        md.detail = True
        longest = b"\x66" * 14 + b"\x90"
        blob = longest * 2 + bytes.fromhex("90 48 8b 4b 08 06 90")
        expected = [(i.address, bytes(i.bytes)) for i in md.disasm(blob, 0x1000)]
        self.assertEqual([a for a, _ in expected], [0x1000, 0x100F, 0x101E, 0x101F])
        for limit in (1, 2, 3, 4, 8):
            with (
                self.subTest(limit=limit),
                patch.object(md, "disasm", wraps=md.disasm) as run,
            ):
                got = lx._x86_instructions(md, blob, 0x1000, limit=limit)
                self.assertEqual([(i.address, bytes(i.bytes)) for i in got], expected)
                for args, kw in run.call_args_list:
                    self.assertEqual(kw["count"], limit)
                    self.assertLessEqual(len(args[0]), 15 * limit)

    def test_xrefs_and_register_state_across_instructions(self):
        code = bytes.fromhex(
            "48 8d 05 f9 0f 00 00 48 8b 48 08 "  # lea rax, [rip+...]; mov rcx, [rax+8]
            "48 8b 1d ee 10 00 00 48 8b 53 10 "  # load a relocated pointer, then [rbx+16]
            "48 c7 c1 00 20 00 00 e8 00 00 00 00 "  # mov rcx, 0x2000; call next
            "48 8b 48 08 c3"  # rax is unknown after call
        )
        ix = lx.LocXrefs.__new__(lx.LocXrefs)
        ix.cs, ix.cx, ix.data = cs, cs.x86, code
        section = dict(addr=0x1000, name=".text", offset=0, size=len(code))
        ix.elf = SimpleNamespace(exec_sections=lambda: [section])
        ix.exec_ranges = [(0x1000, 0x1000 + len(code))]
        ix.data_ranges = [(0x2000, 0x2200, ".data.rel.ro")]
        ix.locs, ix.relocs = {0x2000: ("src/a.rs", 7, 1)}, {0x2100: 0x2000}
        with patch.object(
            lx, "_x86_instructions", partial(lx._x86_instructions, limit=1)
        ):
            ix._scan(verbose=False)
        self.assertEqual(ix.n_insns, 8)
        self.assertEqual(ix.calls, {0x1022: [0x101D]})
        self.assertEqual(ix.branch_targets, {0x1022})
        self.assertEqual(
            {a: [(r[0], r[1]) for r in hits] for a, hits in ix.refs.items()},
            {
                0x2000: [(0x1000, "R"), (0x100B, "D"), (0x1016, "I")],
                0x2008: [(0x1007, "G")],
                0x2100: [(0x100B, "R")],
                0x2010: [(0x1012, "G")],
            },
        )


if __name__ == "__main__":
    unittest.main()
