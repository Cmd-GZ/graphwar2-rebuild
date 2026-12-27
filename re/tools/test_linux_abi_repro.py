"""Synthetic readelf controls for linux_abi_repro. No reference binaries required."""

import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import linux_abi_repro as abi


class LinuxAbiRepro(unittest.TestCase):
    def setUp(self):
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def test_variants(self):
        rows = list(abi.variants(True))
        self.assertEqual(rows[:3], list(abi.variants(False)))
        self.assertEqual(rows[0], ("plain-native.so", None, False))
        self.assertEqual(len(set(name for name, *_ in rows)), 9)
        self.assertEqual([row[1:] for row in rows[1:]],
                         [(v, video) for v in ("2.17", "2.28", "2.29", "2.31") for video in (False, True)])

    def test_compiler_wrappers(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            for target in ("2.17", "2.28", "2.29", "2.31"):
                dest = work / target
                dest.mkdir()
                env = abi.zig_env(dest, work / "zig", target)
                self.assertEqual(env["CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER"], str(dest / "cc"))
                for tool in ("cc", "cxx"):
                    text = (dest / tool).read_text("ascii")
                    self.assertIn(f"-target x86_64-linux-gnu.{target} ", text)
            with self.assertRaises(ValueError):
                abi.zig_env(work, work / "zig", "2.30")

    def test_version_index_distinguishes_providers(self):
        listing = """(NEEDED) Shared library: [libm.so.6]
(NEEDED) Shared library: [libc.so.6]
UND log@GLIBC_2.2.5 (4)
UND free@GLIBC_2.2.5 (3)
File: libc.so.6
Name: GLIBC_2.2.5 Flags: none Version: 3
File: libm.so.6
Name: GLIBC_2.2.5 Flags: none Version: 4
Name: GLIBC_2.9 Flags: none Version: 5
Name: GLIBC_2.17 Flags: none Version: 6
"""
        with patch.object(abi.subprocess, "check_output", return_value=listing) as cmd:
            self.assertEqual(abi.inspect(Path(__file__)), (["log@GLIBC_2.2.5"], ["libm.so.6", "libc.so.6"], "2.17"))
            for altered in (listing.replace("(4)", "(3)"), listing.replace("free@", "fmodf@"),
                            listing.replace("libc.so.6]", "libm.so.6]")):
                cmd.return_value = altered
                with self.assertRaises(ValueError):
                    abi.inspect(Path(__file__))

    @patch.object(abi, "inspect")
    def test_profiles(self, inspect):
        original = ([], ["libm.so.6", "libc.so.6"], "2.17")
        controls = {
            None: ("2.34", "2.29", "2.27"),
            "2.17": ("2.17", "2.2.5", "2.2.5"),
            "2.28": ("2.28", "2.2.5", "2.27"),
            "2.29": ("2.29", "2.29", "2.27"),
            "2.31": ("2.30", "2.29", "2.27"),
        }
        for name, target, video in abi.variants(True):
            ceiling, double, single = controls[target]
            imports = sorted([f"{op}@GLIBC_{double}" for op in ("log", "exp", "pow")]
                             + [f"expf@GLIBC_{single}"] + ([f"logf@GLIBC_{single}"] if video else [])
                             + [f"{op}@GLIBC_2.2.5" for op in ("sin", "cos", "tan", "sincos", "log10")])
            with self.subTest(name=name):
                inspect.return_value = (imports, original[1][::-1], ceiling)
                abi.check(name, original, target, video)
                with self.assertRaises(ValueError):
                    abi.check(name, original, target, not video)
                for broken in ([s.replace("log@", "log@BAD") for s in imports], imports[1:]):
                    inspect.return_value = (broken, original[1], ceiling)
                    with self.assertRaises(ValueError):
                        abi.check(name, original, target, video)
                if target:
                    for needed, wrong in ((original[1], "2.32"), (original[1] + ["extra.so"], ceiling)):
                        inspect.return_value = (imports, needed, wrong)
                        with self.assertRaises(ValueError):
                            abi.check(name, original, target, video)


if __name__ == "__main__":
    unittest.main()
