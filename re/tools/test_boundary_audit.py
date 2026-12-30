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

    def names(self, identity=None, candidates=None):
        identity = identity or [
            ["module", "type", "method", "x86_addr", "join_kind", "role", "inline_alias"],
            ["poly", "Point", "new", "0x10", "唯一锚", "outer", "inlined; other"],
            ["grid.rs", "", "reset", "0x20", "跨版本锚", "outer", ""],
            ["grid", "", "next", "", "歧义", "—", ""],
        ]
        candidates = candidates or [
            ["x86_addr", "mode", "name", "confidence"],
            ["0x10", "fp", "misleading", "fp:高置信同源:score=0.9000:margin=0.7000"],
            ["0x20", "none", "", ""],
            ["0x30", "order", "step", "order_tier=A"],
            ["0x40", "fp", "emit", "fp:推断同源:score=0.5900:margin=0.2500"],
        ]
        with patch.object(self.audit, "read_tsv", side_effect=[identity, candidates]):
            return self.audit.load_names([0x10, 0x20, 0x30, 0x40])

    def test_names_keep_outer_aliases_and_hybrid_tiers_separate(self):
        names, aliases = self.names()
        self.assertEqual(aliases, {0x10: ["inlined", "other"]})
        self.assertEqual(names, {
            0x10: ("poly.rs::Point::new", "v2唯一锚"),
            0x20: ("grid.rs::reset", "v2跨版本"),
            0x30: ("step", "hyb:顺序A"),
            0x40: ("emit", "hyb:推断"),
        })

    def test_an_alias_never_becomes_an_outer_name_by_default(self):
        header = ["module", "type", "method", "x86_addr", "join_kind", "role", "inline_alias"]
        row = ["poly", "", "step", "0x10", "唯一锚", "outer", ""]
        for table in (
            [header[:-1], row[:-1]],
            [header[:5] + header[6:], row[:5] + row[6:]],
            [header + ["role"], row + ["outer"]],
            [header, row[:-1]],
            [header, row, row],
            [header, [*row[:4], "待复核", "outer", ""]],
            [header, [*row[:4], "未知", "—", ""]],
            [header, [*row[:5], "outer ", ""]],
            [header, [*row[:5], "inline-alias", ""]],
            [header, [*row[:3], "", *row[4:]]],
        ):
            with self.subTest(table=table), self.assertRaises(SystemExit):
                self.names(identity=table)

    def test_hybrid_is_validated_even_under_an_outer_name(self):
        header = ["x86_addr", "mode", "name", "confidence"]
        row = ["0x10", "fp", "step", "fp:高置信同源:score=0.9000:margin=0.7000"]
        for data, error in (
            ([row, row], "duplicate hybrid"),
            ([row], "differ from the function starts"),
            ([[*row[:3], row[3].replace("高置信同源", "非高置信")]], "unknown hybrid"),
            ([[*row[:3], "order_tier=A"]], "unknown hybrid"),
            ([[row[0], "none", "step", ""]], "unexpected name"),
            ([[row[0], "order", "step", "order_tier=X"]], "unknown hybrid"),
        ):
            with self.subTest(data=data), self.assertRaisesRegex(SystemExit, error):
                self.names(candidates=[header, *data])

    def test_missing_or_repeated_module_path_is_not_a_split(self):
        path = "src/math_function.rs"
        for paths in ((path, path), ("src/missing_test_module.rs",)):
            record = {"math_function.rs": {"ours": paths}}
            with self.subTest(paths=paths), patch.dict(self.audit.CM.M, record):
                with self.assertRaisesRegex(SystemExit, "module path"):
                    self.audit.build_rows({0x10: {("math_function.rs", 1): 1}}, {})

    def test_unordered_or_duplicate_text_starts_cannot_change_the_votes(self):
        elf = SimpleNamespace(data=bytes(32), sec=lambda _: dict(offset=0, size=32, addr=0x10))
        for starts in ([0x10, 0x20, 0x18], [0x10, 0x10]):
            with self.subTest(starts=starts), self.assertRaisesRegex(SystemExit, "strictly increasing"):
                self.audit.scan_votes(elf, {}, starts)

    def test_same_count_at_the_wrong_instruction_is_not_a_match(self):
        # Keep the counts and slot but displace the site in the independent sweep.
        fake = SimpleNamespace(
            address=0x10, size=2, operands=[SimpleNamespace(type=self.audit.X86_OP_IMM, imm=0x30)]
        )
        elf = SimpleNamespace(data=bytes(2), sec=lambda _: dict(offset=0, size=2, addr=0x10))
        with (patch.object(self.audit, "Cs") as disassembler,
              patch.object(self.audit.CM, "sweep_references", return_value={0x30: [0x11]})):
            disassembler.return_value.disasm.return_value = [fake]
            with self.assertRaisesRegex(SystemExit, "different references to 0x30"):
                self.audit.scan_votes(elf, {0x30: ("poly.rs", 1, 1)}, [0x10])

    def test_linear_sweep_must_consume_the_section(self):
        elf = SimpleNamespace(data=bytes(2), sec=lambda _: dict(offset=0, size=2, addr=0x10))
        with patch.object(self.audit.CM, "Cs") as disassembler:
            disassembler.return_value.disasm.return_value = []
            with self.assertRaisesRegex(SystemExit, "before end"):
                self.audit.CM.sweep_references(elf, {})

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
