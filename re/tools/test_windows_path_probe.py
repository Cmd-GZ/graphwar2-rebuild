"""Controls for the Windows path probe's token adapter and Cargo paths."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from windows_path_probe import cargo_search_paths, exported_tokens


class CargoPaths(unittest.TestCase):
    def test_explicit_target_also_needs_host_proc_macros(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "test build"
            profile = root / "x86_64-pc-windows-gnu/release"
            build = profile / "build/windows_x86_64_gnu-1234"
            build.mkdir(parents=True)
            lib = profile / "libgw2_rebuild.rlib"
            deps = f"dependency={profile / 'deps'}"
            self.assertEqual(list(cargo_search_paths(lib)), [deps])
            host = root / "release/deps"
            host.mkdir(parents=True)
            imports = root / "cargo home/lib"
            imports.mkdir(parents=True)
            (build / "output").write_text(
                f"cargo:rustc-link-search=native={imports}\n"
                f"cargo::rustc-link-search=native={imports}\n"
                f"cargo:rustc-link-search=native={root / 'missing'}\n"
                "cargo:rustc-link-search=native=.\ncargo:rerun-if-changed=file\n",
                encoding="utf-8")
            self.assertEqual(list(cargo_search_paths(lib)), [deps, f"dependency={host}", f"native={imports}"])
            self.assertEqual(list(cargo_search_paths(root / "release/libgw2_rebuild.rlib")),
                             [f"dependency={host}"])


class TokenExport(unittest.TestCase):
    def test_only_const_has_a_payload(self):
        raw = (4, [(5, 0), (8, 4), (0, 4), (17, 0x4000000000000000)])
        self.assertEqual(exported_tokens(raw), (4, [(5, 0), (8, 0), (0, 0), (17, 0x4000000000000000)]))
        self.assertEqual(raw[1][1], (8, 4))

    def test_discriminants_length_cursor_and_payloads_are_observable(self):
        for bits in (0, 1 << 63, 0x7ff8000000000001, 0xbfe52ec076f4df9b):
            expected = exported_tokens((2, [(14, 7), (17, bits)]))
            self.assertEqual(expected, (2, [(14, 0), (17, bits)]))
            self.assertNotEqual(expected, (2, [(14, 0), (17, bits ^ 1)]))
            self.assertNotEqual(expected, (2, [(14, 0), (17, bits ^ (1 << 63))]))
            self.assertNotEqual(expected, (2, [(15, 0), (17, bits)]))
            self.assertNotEqual(expected, (2, [(14, 7), (17, bits)]))
            self.assertNotEqual(expected, (1, expected[1]))
            self.assertNotEqual(expected, (2, expected[1][1:]))

    def test_invalid_tag_is_rejected(self):
        with self.assertRaises(ValueError):
            exported_tokens((1, [(20, 123)]))


if __name__ == '__main__':
    unittest.main()
