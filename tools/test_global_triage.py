"""Run with .reference/venv/bin/python tools/test_global_triage.py."""
import argparse
import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import global_triage as gt


class GlobalEntryChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx, cls.starts, _ = gt.build_index(verbose=False)
        cls.rows = gt.checked_rows(gt.OUT, cls.starts)
        cls.cov = {int(r["addr"], 16): r for r in gt.read_cov()}
        cls.bnd = gt.read_boundary()

    def test_snapshot(self):
        args = argparse.Namespace(out=None, baseline=None, entries_baseline=None)
        self.assertEqual(gt.cmd_self_check(args), 0)

    def test_set_and_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "part.tsv"
            r = self.rows[self.starts[0]]
            for values in ([r], [r, r], [r, {**r, "addr": "0xabcdef"}]):
                gt.write_tsv(values, path)
                with self.assertRaises(ValueError):
                    gt.checked_rows(path, self.starts[:2])
            gt.write_tsv([r], path)
            path.write_text(path.read_text().rstrip("\n") + "\tbogus\n")
            with self.assertRaisesRegex(ValueError, "列数"):
                gt.checked_rows(path, self.starts[:1])

    def test_ledger(self):
        for address, invalid in (
                (0x4eb86a, {"name": "math_function::MathFunction::add_offset"}),
                (0x4ebbe0, {"sub": "F2"}),
                (0x4ebb68, {"cls": gt.CLS_UNK}),
                (0x4eb94b, {"layer": "L4-prop"}),
                (0x4eb920, {"attributed": "hard"})):
            rows = {**self.rows, address: {**self.rows[address], **invalid}}
            with self.subTest(address=hex(address)), self.assertRaises(ValueError):
                gt.check_hard(rows, self.cov, self.bnd)

    def test_trait_method_owner(self):
        def draw(header):
            lines = [header + " {", "    fn draw(&mut self) {}", "}"]
            path = Path(gt.ROOT) / "src/function_drawer.rs"
            index = {"function_drawer": [(str(path), 2, lines[1])]}
            with mock.patch.object(gt, "_denom_read_src", return_value=lines):
                return gt._denom_typed_lookup("function_drawer", "FunctionDrawer", "draw", index, index)

        for header in ("impl FunctionDrawer", "impl godot::classes::IControl for FunctionDrawer"):
            self.assertEqual(draw(header), ("own-module", "src/function_drawer.rs:2"))
        for header in ("impl FunctionDrawerCore", "impl IControl for Other", "impl Other for FunctionDrawer"):
            self.assertEqual(draw(header), ("missing", ""))

    def test_fde_and_symbol(self):
        source = gt.read_tsv(gt.ENTRIES)
        read = gt.read_tsv
        for field, value, reason in (
                ("linux", "0x3c2531", "FDE"), ("end", "0x3c2bb8", "FDE"),
                ("hard", "0x3c2530", "交集"), ("owner", "X", "Android"),
                ("android", source[1]["android"], "重复"),
                ("probe", "tools/missing_probe.py", "执行证据")):
            entries = copy.deepcopy(source)
            entries[0][field] = value

            def changed(path, *args):
                return entries if path == gt.ENTRIES else read(path, *args)

            with self.subTest(field=field), mock.patch.object(gt, "read_tsv", changed):
                with self.assertRaisesRegex(ValueError, reason):
                    gt.observed_entries(self.ctx, self.starts, self.cov)

    def test_independent_entry_and_positive_control(self):
        with mock.patch.dict(self.ctx.rel, {0x9bac98: 0}):
            with self.assertRaisesRegex(ValueError, "正对照"):
                gt.observed_entries(self.ctx, self.starts, self.cov)
        with mock.patch.dict(self.ctx.rel, {0xdead: 0x4eb94b}):
            with self.assertRaisesRegex(ValueError, "重定位"):
                gt.observed_entries(self.ctx, self.starts, self.cov)

    def test_count_once(self):
        for a, cls in ((0x4ec160, gt.CLS_IMPL), (0x4eb9d0, gt.CLS_OTHER)):
            altered = {**self.rows, a: {**self.rows[a], "cls": cls}}
            with self.assertRaisesRegex(ValueError, "代表"):
                gt.check_representatives(altered)

    def test_no_control_spill(self):
        a = self.starts[0]
        old = {**self.rows, a: {**self.rows[a], "evid": "unrelated"}}
        with self.assertRaisesRegex(ValueError, "差集"):
            gt.check_control(self.rows, old, set())
        with self.assertRaisesRegex(ValueError, "差集"):
            gt.check_control(self.rows, self.rows, {a})


if __name__ == "__main__":
    unittest.main()
