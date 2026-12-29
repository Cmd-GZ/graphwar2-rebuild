"""Reject undefined ELF function symbols by section index, regardless of value."""

import importlib.util
import io
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock

import name_bridge
import name_crate_audit as census
import sym_match
import symtab_dump


def load_seq_align():
    # This module resolves its three inputs on import, before parsing any row.
    path = Path(name_bridge.__file__).with_name("seq_align.py")
    spec = importlib.util.spec_from_file_location("seq_align", path)
    module = importlib.util.module_from_spec(spec)
    with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, GW2_REFERENCE=root):
        for target in ("2026-08-28", "android-2.0.60"):
            library = Path(root, ".reference", "steam", target, "libgraphwarrust.so")
            library.parent.mkdir(parents=True)
            library.touch()
        with mock.patch.dict(os.environ, GW2_FUNCSTARTS="unused"):
            spec.loader.exec_module(module)
    return module


class DefinedElfFuncsTest(unittest.TestCase):
    def test_only_defined_func_rows(self):
        listing = """Num: Value Size Type Bind Vis Ndx Name
        1: 00000000 0 FUNC GLOBAL DEFAULT UND imported@LIBC (2)
        2: 00001000 4 FUNC WEAK DEFAULT UND nonzero_import
        3: 00001004 8 OBJECT LOCAL DEFAULT 12 data
        4: 00000000 0 FUNC LOCAL DEFAULT 12 defined_at_zero
        5: 00001008 0 FUNC GLOBAL DEFAULT 12 size_unknown
        6: 00001010 4 FUNC LOCAL HIDDEN 12 local
        """
        expected = [("defined_at_zero", 0, 0), ("size_unknown", 0x1008, 0), ("local", 0x1010, 4)]
        elf = SimpleNamespace(path="unused", sec={".symtab": True})
        seq_align = load_seq_align()
        with mock.patch("subprocess.run", return_value=SimpleNamespace(stdout=listing)):
            for module in (name_bridge, sym_match, symtab_dump, seq_align):
                with self.subTest(reader=module.__name__):
                    if module is seq_align:
                        rows = module.func_symbols(elf.path)
                    else:
                        rows = module.Elf.func_symbols(elf)
                    self.assertEqual(rows, expected)
            with mock.patch("subprocess.run", return_value=SimpleNamespace(stdout=listing * 2)):
                self.assertEqual(
                    census.elf_symbols(elf.path), [name for name, _, _ in sorted(expected)]
                )

    def test_alias_resolution_does_not_fall_back_to_a_different_version(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(census, "GW2", tmp):
            base = Path(tmp, ".reference")
            default = base / "windows/graphwarrust-early2026.dll"
            depot = base / "steam/2024-07-30-windows/graphwarrust.dll"
            depot.parent.mkdir(parents=True)
            depot.touch()
            resolve = census._windows_path
            self.assertEqual(Path(resolve("early2026", "2024-07-30-windows")), depot)
            self.assertFalse(Path(resolve("2.0.60")).exists())
            default.parent.mkdir(parents=True)
            default.touch()
            self.assertEqual(Path(resolve("early2026", "2024-07-30-windows")), default)

    def test_missing_or_changed_binary_cannot_replace_a_good_ledger(self):
        with tempfile.TemporaryDirectory() as home:
            out = Path(home, "saved.tsv")
            out.write_bytes(b"existing")
            sample = Path(home, "input")
            builds = [("linux-2026-08-28", "elf-x86_64", str(sample), "")]
            for exists in (False, True):
                if exists:
                    sample.write_bytes(b"wrong")
                with self.subTest(exists=exists), mock.patch.object(census, "BUILDS", builds):
                    with (
                        mock.patch("sys.stderr", new_callable=io.StringIO),
                        self.assertRaises(SystemExit) as exc,
                    ):
                        census.main(["--out", str(out)])
                    self.assertEqual(exc.exception.code, 2)
                    self.assertEqual(out.read_bytes(), b"existing")


if __name__ == "__main__":
    unittest.main()
