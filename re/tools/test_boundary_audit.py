"""Fault injection for the boundary ledger. No original images needed."""

import importlib.util
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch


@unittest.skipUnless(
    importlib.util.find_spec("capstone"), "boundary tools require capstone"
)
class BoundaryTests(unittest.TestCase):
    def setUp(self):
        import boundary_audit as audit

        self.audit = audit
        self.rows = [{"addr": hex(a)} for a in (*audit.KNOWN_NON_FDE_STARTS, 0x101)]
        self.frames = [(s, a - s + 1) for a, s in audit.KNOWN_NON_FDE_STARTS.items()]
        self.frames += [(0x101 + 4 * i, 2) for i in range(13430 - len(self.frames))]
        self.elf = SimpleNamespace(
            data=b"", sec=lambda _: dict(offset=0, size=0, addr=0)
        )

    def inspect(self, frames):
        loc = SimpleNamespace(
            Elf=lambda _: self.elf, parse_eh_frame=lambda *args: frames
        )
        with patch.dict(sys.modules, {"loc_xrefs": loc}):
            return self.audit.check_fde_starts(self.rows)

    def test_fde_set_and_interiors(self):
        self.assertIsNone(self.inspect(self.frames))
        for fault in (
            [],
            self.frames[1:],
            self.frames[:-1] + self.frames[:1],
            self.frames[:-1] + [(0x102, 1)],
            self.frames[:-1] + [(1, 0)],
        ):
            with self.subTest(n=len(fault)):
                self.assertIsNotNone(self.inspect(fault))
        a, length = self.frames[0]
        self.assertIsNotNone(self.inspect([(a, length - 1), *self.frames[1:]]))
        self.assertIsNotNone(self.inspect([(a + 1, length - 1), *self.frames[1:]]))
        self.assertIsNotNone(self.inspect([(a + length - 1, 1), *self.frames[1:]]))
        self.rows.append({"addr": "0x80"})
        self.assertIsNotNone(self.inspect(self.frames))

    def test_missing_frame_parser_is_not_a_pass(self):
        with patch.dict(sys.modules, {"loc_xrefs": None}):
            self.assertIsNotNone(self.audit.check_fde_starts(self.rows))

    def test_conflicting_modes_never_run_a_reduced_check(self):
        with patch.object(self.audit, "build", side_effect=AssertionError):
            for flag in ("--control", "--citations", "--check", "--typo"):
                with self.subTest(flag=flag), self.assertRaises(SystemExit):
                    self.audit.main(["--check", flag])


if __name__ == "__main__":
    unittest.main()
