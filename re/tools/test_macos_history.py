#!/usr/bin/env python3
"""Independent checks for the four-version macOS reference table."""
import re
import struct
import subprocess
import unittest

from itch_reference import DYLIB
from macos_history import TARGET, load, method_key, project_paths
from macos_symbols import normalize_path, slices


class History(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.versions, cls.archives = load()

    def test_keep_target_strict(self):
        for version, archive in self.archives.items():
            if version != TARGET:
                with self.assertRaisesRegex(ValueError, "unexpected macOS Rust library"):
                    slices(archive.parent / DYLIB)

    def test_paths_and_aliases(self):
        self.assertEqual(normalize_path("core[318a34b566a36fe]::a::b"), "core::a::b")
        self.assertEqual(normalize_path("godot_core[99ae7e1bc02d601]::x"), "godot_core::x")
        self.assertEqual(normalize_path("a[0]::b[1122334455667788]::c"), "a::b::c")
        for s in ("f[0123]", "f[ab] + 1", "[u8; 16]", "x[123456789abcdef00]::a", "{closure#0}"):
            self.assertEqual(normalize_path(s), s)
        self.assertEqual(method_key("<graphwarrust::m::T as Trait>::f"), "m::T::f")
        self.assertEqual(method_key("<graphwarrust::m::T>::f::<u32>"), "m::T::f")
        self.assertEqual(method_key("graphwarrust::m::f"), "m::_::f")
        self.assertIsNone(method_key("<graphwarrust::m::T>::f::{closure#0}"))
        self.assertIsNone(method_key("std::thread::spawn::<<graphwarrust::m::T>::f>"))
        paths = [project_paths(m) for m in self.versions.values()]
        self.assertEqual([len(p) for p in paths], [833, 830, 796, 800])
        self.assertEqual(paths[0] - paths[3], paths[1] - paths[3])
        self.assertEqual(len(set.union(*paths) - set.intersection(*paths)), 78)

    def test_historical_starts_and_named_addresses(self):
        # Optional independent check of the unpacked local copies against LLVM.
        for version, machs in self.versions.items():
            if version == TARGET:
                continue  # test_macos_symbols.py checks the target.
            path = self.archives[version].parent / DYLIB
            if not path.exists():
                self.skipTest("unpack the reference dylibs for the LLVM cross-check")
            for arch, image in machs.items():
                def lines(*args):
                    return subprocess.check_output([*args, f"--arch={arch}", path],
                                                   text=True).splitlines()

                expected = [int(s, 16) for s in lines("llvm-objdump", "--macho", "--function-starts")
                            if re.fullmatch(r"[0-9a-fA-F]{16}", s)]
                self.assertEqual(image.starts, expected)
                named = [int(s[:16], 16) for s in lines("llvm-nm")
                         if re.match(r"^[0-9a-fA-F]{16} [tT] __R.*graphwarrust", s)]
                self.assertEqual(image.symbol_count, len(named))
                self.assertEqual(set.union(*image.names.values()), set(named))

    def direct(self, version, arch, caller, site, callee):
        image = self.versions[version][arch]
        start = image.one(caller)
        self.assertTrue(start <= site < start + len(image.span(start)))
        if arch == "arm64":
            word, = struct.unpack_from("<I", image.data, site)
            self.assertEqual(word >> 26, 0b100101)
            address = site + (((word & 0x3ffffff) ^ 0x2000000) - 0x2000000) * 4
        else:
            self.assertEqual(image.data[site], 0xe8)
            address = site + 5 + struct.unpack_from("<i", image.data, site + 1)[0]
        self.assertEqual(image.one(callee), address)

    def test_closure_owners(self):
        removal = "<graphwarrust::graphwar_soldier_manager::GraphwarSoldierManager>::handle_entity_removed_event"
        retain = ("<hashbrown::map::HashMap<u32, u32, std::hash::random::RandomState>>::retain::<"
                  + removal + "::{closure#0}>")
        for version, x86, arm in (("2.0.53", 0xc8bf9, 0xcca28), ("2.0.54", 0x3b6a9, 0x39efc)):
            self.direct(version, "x86_64", removal, x86, retain)
            self.direct(version, "arm64", removal, arm, retain)
        connect = "<graphwarrust::graphwar_client_connection_handler::GraphwarClientConnectionHandler>::connect"
        spawn = "std::thread::lifecycle::spawn_unchecked::<" + connect + "::{closure#0}, ()>"
        for arch, site, entry in (("x86_64", 0x378de, 0x1071e0), ("arm64", 0x14db20, 0xa8f80)):
            self.direct(TARGET, arch, connect, site, spawn)
            self.assertEqual(self.versions[TARGET][arch].one(retain), entry)


if __name__ == "__main__":
    unittest.main()
