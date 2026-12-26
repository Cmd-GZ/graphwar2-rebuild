"""Negative controls for the public native build and test report."""

from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_ci as ci  # noqa: E402


class NativeCI(unittest.TestCase):
    def test_architecture_and_shared_image_type(self):
        elf = bytearray(64)
        elf[:6] = b"\x7fELF\x02\x01"
        struct.pack_into("<HH", elf, 16, 3, 62)
        dll = bytearray(90)
        dll[:2] = b"MZ"
        struct.pack_into("<I", dll, 60, 64)
        dll[64:70] = b"PE\0\0\x64\x86"
        dll[87:] = b"\x20\x0b\x02"

        def dylib(cpu):
            return struct.pack("<4I", 0xFEEDFACF, cpu, 0, 6).ljust(64, b"\0")

        images = {
            "x86_64-unknown-linux-gnu": (elf, 16),
            "x86_64-pc-windows-msvc": (dll, 87),
            "x86_64-apple-darwin": (dylib(0x01000007), 12),
            "aarch64-apple-darwin": (dylib(0x0100000C), 12),
        }
        self.assertEqual(images.keys(), ci.TARGETS.keys())
        with tempfile.TemporaryDirectory() as work:
            path = Path(work, "library")
            for target, (data, flag) in images.items():
                with self.subTest(target):
                    path.write_bytes(data)
                    ci.check_binary(path, target)
                    for other in images.keys() - {target}:
                        with self.assertRaises(ValueError):
                            ci.check_binary(path, other)
                    for bad in (data[:8], data[:flag] + b"\0" + data[flag + 1 :]):
                        path.write_bytes(bad)
                        with self.assertRaises(ValueError):
                            ci.check_binary(path, target)

    def test_mac_dep_info_excludes_linux_signal_code(self):
        sources = {"src/" + f.name for f in (ci.ROOT / "src").glob("*.rs")}
        sources.remove("src/graphwar_video_writer.rs")
        sources.update(
            {
                "compat/math/mod.rs",
                "compat/math/elf_math.rs",
                "compat/runtime/bot_workers.rs",
            }
        )
        self.assertEqual(ci.check_player_dep_info(sources, macos=True), [])
        self.assertTrue(ci.check_player_dep_info(sources))
        for extra in ("compat/runtime/linux_signals.rs", "re/scaffold/mod.rs"):
            self.assertTrue(ci.check_player_dep_info(sources | {extra}, macos=True))
        with self.assertRaises(ValueError):
            ci.check_player_dep_info(sources, windows=True, macos=True)

    def test_report_rejects_missing_suites_and_false_passes(self):
        report = (
            "test fixture ... ok\n"
            "test negative - should panic ... ok\n"
            "test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s\n"
            "test private ... ignored, requires local data\n"
            "test result: ok. 0 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out; finished in 0.00s\n"
        )
        with (
            patch.object(ci, "SUITES", ("a", "b")),
            patch.object(ci, "PRIVATE", {"private"}),
        ):
            parsed = ci.results(report)
            self.assertEqual(ci.totals(parsed[0]), (2, 0, 1))
            ci.validate(*parsed)
            with self.assertRaises(ValueError):
                ci.validate(*parsed, windows=True)
            windows = report.replace("1 ignored;", "2 ignored;").replace(
                "test private",
                "test windows_function::original_windows_function_entries ... ignored\ntest private",
            )
            ci.validate(*ci.results(windows), windows=True)
            with self.assertRaises(ValueError):
                ci.validate(*ci.results(windows))
            for bad in (
                report.split("test private")[0],
                report.replace("test fixture", "test private"),
                report.replace("test private", "test unrelated"),
                report.replace("ignored, requires local data", "ok"),
                report.replace("0 filtered", "1 filtered"),
                report.replace("0 failed", "1 failed"),
                report.replace("2 passed", "3 passed"),
                report.replace("result: ok", "result: FAILED"),
            ):
                with self.subTest(bad), self.assertRaises(ValueError):
                    ci.validate(*ci.results(bad))


if __name__ == "__main__":
    unittest.main()
