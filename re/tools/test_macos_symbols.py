#!/usr/bin/env python3
"""Check the in-tree Mach-O parser against the installed LLVM tools."""
from collections import defaultdict
import re
import subprocess
import unittest

from itch_reference import DYLIB, MAC
from macos_symbols import demangle, function_starts, images, slices


def output(*args):
    return subprocess.check_output([*args, MAC / DYLIB], text=True).splitlines()


class MacSymbols(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.images = images()

    def test_function_starts(self):
        for arch, image in self.images.items():
            lines = output("llvm-objdump", "--macho", f"--arch={arch}", "--function-starts")
            starts = [int(s, 16) for s in lines if re.fullmatch(r"[0-9a-fA-F]{16}", s)]
            self.assertEqual(starts, image.starts, arch)

    def test_llvm_names_preserve_aliases(self):
        for arch, image in self.images.items():
            addresses, raw = [], []
            for line in output("llvm-nm", f"--arch={arch}"):
                m = re.fullmatch(r"([0-9a-fA-F]+) [tT] _(_R.*graphwarrust.*)", line)
                if m:
                    addresses.append(int(m[1], 16))
                    raw.append(m[2])
            groups = defaultdict(set)
            for name, address in zip(demangle(raw), addresses):
                groups[name].add(address)
            self.assertEqual(len(raw), image.symbol_count)
            self.assertEqual(dict(groups), dict(image.names))
            ambiguous = next(name for name, values in groups.items() if len(values) > 1)
            with self.assertRaises(ValueError):
                image.one(ambiguous)

    def test_function_start_stream_rejects_truncation(self):
        self.assertEqual(list(function_starts(b"\x80\x01\x20\x00\x00")), [128, 160])
        for stream in (b"\x80", b"\x14\x00\x01"):
            with self.assertRaises(ValueError):
                list(function_starts(stream))

    def test_unpacked_slice_contents(self):
        for arch, data in slices().items():
            path = MAC / f"libgraphwarrust-{arch}.dylib"
            if not path.exists():
                self.skipTest(f"requires unpacked {arch} dylib")
            self.assertEqual(data, path.read_bytes())

    def test_architecture_signatures(self):
        signatures = {
            "<graphwarrust::graphwar_level_manager::GraphwarLevelManager>::new": (0x176ac0, 0x71e90),
            "<graphwarrust::graphwar_root_node::GraphwarRootNode>::user_args": (0x120ff0, 0x16515c),
        }
        for name, (intel, apple) in signatures.items():
            self.assertEqual(self.images["x86_64"].one(name), intel)
            self.assertEqual(self.images["arm64"].one(name), apple)


if __name__ == "__main__":
    unittest.main()
