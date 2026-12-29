"""Negative controls for the public native build and test report."""

from pathlib import Path
import platform
import struct
import subprocess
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

    def test_iphoneos_device_and_export(self):
        header = struct.pack("<4I", 0xFEEDFACF, 0x0100000C, 0, 6)
        ios = "cmd LC_BUILD_VERSION\n  platform 2\n  minos 15.0\n"
        symbol = "0000000000004000 T _gdext_rust_init\n"
        export = "0x00004000  _gdext_rust_init\n"
        with tempfile.TemporaryDirectory() as work:
            path = Path(work, "libgw2_rebuild.dylib")

            def check(
                head=header, commands=ios, nm=symbol, trie=export, fallback=False
            ):
                path.write_bytes(head)
                results = [commands, nm]
                if fallback:
                    results.append(subprocess.CalledProcessError(1, ["objdump"]))
                with patch.object(
                    ci.subprocess, "check_output", side_effect=[*results, trie]
                ) as run:
                    ci.check_ios_library(path)
                    tool = "llvm-objdump" if fallback else "objdump"
                    run.assert_called_with(
                        [
                            "xcrun",
                            "--sdk",
                            "iphoneos",
                            tool,
                            "--macho",
                            "--exports-trie",
                            str(path),
                        ],
                        text=True,
                    )

            check()
            check(commands=ios.replace("2", "iOS"))
            check(commands=ios.replace("15.0", "15.0.0"), fallback=True)
            for wrong in ("1", "6", "7", "iossimulator", "macos"):
                with self.subTest(platform=wrong), self.assertRaises(ValueError):
                    check(commands=ios.replace("2", wrong))
            for case in (
                {"head": header[:8]},
                {"head": header[:12] + b"\0" * 4},
                {"commands": ios * 2},
                {"commands": ios + "cmd LC_VERSION_MIN_MACOSX\n"},
                {"commands": ios.replace("minos 15.0", "sdk 15.0")},
                {"commands": ios.replace("15.0", "13.1")},
                {"commands": ios.replace("15.0", "17.1")},
                {"commands": ios + "minos 15.0\n"},
                {"nm": symbol.replace(" T ", " D ")},
                {"nm": symbol.replace(" T ", " U ")},
                {"trie": ""},
                {"trie": "", "fallback": True},
                {"trie": export.replace("4000", "4004")},
                {"trie": export.replace("_init", "_init_stub")},
                {"trie": export * 2},
            ):
                with self.subTest(case=case), self.assertRaises(ValueError):
                    check(**case)

    def test_iphoneos_build_still_checks_the_native_mac_compiler(self):
        for arch, host in (
            ("x86_64", "x86_64-apple-darwin"),
            ("arm64", "aarch64-apple-darwin"),
        ):
            with (
                self.subTest(arch=arch),
                patch.object(platform, "system", return_value="Darwin") as system,
                patch.object(platform, "machine", return_value=arch),
                patch.object(
                    ci.subprocess, "check_output", return_value=f"host: {host}\n"
                ) as rustc,
            ):
                ci.native_host(ci.IOS)
                rustc.return_value = "host: aarch64-apple-ios\n"
                with self.assertRaisesRegex(ValueError, "Rust host"):
                    ci.native_host(ci.IOS)
                rustc.return_value = f"host: {host}\n"
                system.return_value = "Linux"
                with self.assertRaisesRegex(ValueError, "wrong host"):
                    ci.native_host(ci.IOS)

    def test_iphoneos_is_compile_only(self):
        with (
            patch.object(ci, "native_host") as host,
            patch.object(ci, "build_player") as build,
            patch.object(sys, "argv", ["native_ci.py", "player", ci.IOS]),
        ):
            ci.main()
            host.assert_called_once_with(ci.IOS)
            build.assert_called_once_with("aarch64-apple-ios")
        for stage in ("tests", "smoke"):
            with (
                patch.object(sys, "argv", ["native_ci.py", stage, ci.IOS]),
                patch.object(sys, "stderr"),
                self.assertRaises(SystemExit) as err,
            ):
                ci.main()
            self.assertEqual(err.exception.code, 2)

    def test_mac_dep_info_excludes_linux_signal_code(self):
        sources = {"src/" + f.name for f in (ci.ROOT / "src").glob("*.rs")}
        sources.remove("src/graphwar_video_writer.rs")
        sources.add("compat/runtime/bot_workers.rs")
        self.assertEqual(ci.check_player_dep_info(sources, macos=True), [])
        self.assertTrue(ci.check_player_dep_info(sources))
        for extra in (
            "compat/math/mod.rs", "compat/math/elf_math.rs", "compat/math/windows_math.rs",
            "compat/runtime/linux_signals.rs", "re/scaffold/mod.rs",
        ):
            self.assertTrue(ci.check_player_dep_info(sources | {extra}, macos=True))
        with self.assertRaises(ValueError):
            ci.check_player_dep_info(sources, windows=True, macos=True)

    def test_failed_checks_are_bounded_and_exclude_arbitrary_output(self):
        text = (
            "test inputs::preserve_log ... FAILED\n"
            "test inputs::ok ... ok\n"
            "test x %0A::extra:: ... FAILED\n"
            "thread 't' panicked at re\\tests\\inputs.rs:71:5:\n"
            "thread 't' panicked at /private/replays/test.rs:8:9:\n"
            "error[E0422]: private details\n --> src/helper.rs:77:9\n"
            "error: linking with cc failed\n"
        )
        self.assertEqual(
            ci.failed_checks(text * 4),
            [
                "inputs::preserve_log",
                "re/tests/inputs.rs:71:5",
                "src/helper.rs:77:9",
                "E0422",
                "linker error",
            ],
        )
        self.assertEqual(
            len(
                ci.failed_checks(
                    "".join(f"test foo{x} ... FAILED\n" for x in range(40))
                )
            ),
            10,
        )
        with (
            patch.dict(ci.os.environ, GITHUB_ACTIONS="true"),
            patch("builtins.print") as log,
        ):
            ci.annotate("error", "example%\r\n::extra::")
            log.assert_called_once_with(
                "::error title=Native player::example%25%0D%0A::extra::", flush=True
            )

    def test_report_rejects_missing_suites_and_false_passes(self):
        report = (
            "     Running tests/a.rs (target/debug/deps/a-a12b3)\n"
            "\nrunning 2 tests\n"
            "test fixture ... ok\n"
            "test negative - should panic ... ok\n"
            "test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s\n"
            "     Running tests/b.rs (target/debug/deps/b-a12b3)\n"
            "\nrunning 1 test\n"
            "test private ... ignored, requires local data\n"
            "test result: ok. 0 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out; finished in 0.00s\n"
        )

        def cases(suite, windows):
            if suite == "a":
                return {"fixture", "negative"}
            return {"private", ci.WINDOWS_ORACLE} if windows else {"private"}

        with (
            patch.object(ci, "declared_cases", side_effect=cases),
            patch.object(ci, "SUITES", ("a", "b")),
            patch.object(ci, "PRIVATE", {"private"}),
        ):
            parsed = ci.results(report)
            self.assertEqual(ci.totals(parsed[0]), (2, 0, 1))
            ci.validate(*parsed)
            with self.assertRaises(ValueError):
                ci.validate(*parsed, windows=True)
            self.assertEqual(
                ci.suite_rows(parsed[3], windows=False),
                {"a": ("ran", (2, 0, 0)), "b": ("ignored only", (0, 0, 1))},
            )
            windows = report.replace("/", "\\").replace("a12b3)", "a12b3.exe)")
            windows = windows.replace("running 1 test", "running 2 tests")
            windows = windows.replace("1 ignored;", "2 ignored;").replace(
                "test private",
                "test windows_function::original_windows_function_entries ... ignored\ntest private",
            )
            ci.validate(*ci.results(windows), windows=True)
            with self.assertRaises(ValueError):
                ci.validate(*ci.results(windows))
            for bad in (
                report.split("test private")[0],
                report.replace("tests/b.rs", "tests/a.rs").replace("deps/b-", "deps/a-"),
                report.replace("deps/b-", "deps/a-"),
                report.replace("tests/b.rs", "tests/unknown.rs"),
                report.replace("running 1 test", "running 2 tests"),
                report.replace("test fixture", "test negative"),
                report.replace("test fixture", "test unrelated"),
                report.replace("2 passed", "1 passed").replace("0 passed", "1 passed"),
                report.replace("test fixture ... ok\n", "").replace(
                    "test private ...", "test fixture ... ok\ntest private ..."
                ),
                report.replace("test negative - should panic ... ok\n", "").replace(
                    "running 2 tests", "running 1 test"
                ).replace("2 passed", "1 passed"),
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

    def test_capture_from_failed_cases_is_not_a_second_test_run(self):
        fixture = (
            "     Running tests/fail.rs (target/debug/deps/fail-123a)\n"
            "\nrunning 4 tests\n"
            "test good ... ok\n"
            "test missed - should panic ... FAILED\n"
            "test omitted ... ignored, local data\n"
            "test replay ... FAILED\n"
            "\nfailures:\n\n---- missed stdout ----\n"
            "note: test did not panic as expected at tests/fail.rs:21:5\n"
            "---- replay stdout ----\n"
            "     Running tests/nested.rs (target/debug/deps/nested-a6)\n"
            "\nrunning 1 test\ntest captured ... ok\n"
            "test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out;\n"
            "test echoed ... FAILED\ntest other ... ignored, reason\n"
            "failures:\n    echoed\n\n"
            "test result: FAILED. 0 passed; 1 failed; 1 ignored; 0 measured; 0 filtered out;\n"
            "test trailing ... FAILED\n"
            "thread 'replay' panicked at tests/fail.rs:31:5:\n"
            "mismatch\n\nfailures:\n    missed\n    replay\n\n"
            "test result: FAILED. 1 passed; 2 failed; 1 ignored; 0 measured; 0 filtered out;\n"
        )
        following = (
            "     Running tests/after.rs (target/debug/deps/after-9a)\n"
            "\nrunning 1 test\ntest last ... ok\n"
            "test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out;\n"
        )
        cases = {"fail": {"good", "missed", "omitted", "replay"}, "after": {"last"}}
        with (
            patch.object(ci, "SUITES", tuple(cases)),
            patch.object(ci, "declared_cases", side_effect=lambda name, _: cases[name]),
            patch.object(ci, "PRIVATE", {"omitted"}),
        ):
            for sep in ("\n", "\r\n"):
                output = (fixture + following).replace("\n", sep)
                counts, ignored, passed, blocks = ci.results(output)
                self.assertEqual(ci.totals(counts), (2, 2, 1))
                self.assertEqual(ignored, ["omitted"])
                self.assertEqual(passed, ["good", "last"])
                self.assertEqual(ci.failed_checks(output), ["missed", "replay", "tests/fail.rs:31:5"])
                self.assertEqual(
                    ci.suite_rows(blocks, False),
                    {"fail": ("failed", (1, 2, 1)), "after": ("ran", (1, 0, 0))},
                )
                with self.assertRaises(ValueError):
                    ci.validate(counts, ignored, passed, blocks)
            interrupted = fixture.split("\nfailures:\n    missed")[0]
            with self.assertRaises(ValueError):
                ci.validate(*ci.results(interrupted + following))
            self.assertEqual(len(ci.results(fixture * 2)[3]), 2)

    def test_report_stale_declared_inputs_and_aborted_suites(self):
        valid = "     Running tests/events.rs (target/debug/deps/events-801b70a)\n"
        failed = valid + (
            "running 1 test\n"
            "test one ... FAILED\n"
            "test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out;\n"
        )
        with (
            patch.object(ci, "SUITES", ("events", "diff_conv")),
            patch.object(ci, "declared_cases", return_value={"one"}),
        ):
            rows = ci.suite_rows(ci.results(failed)[3], False)
            self.assertEqual(rows["events"], ("failed", (0, 1, 0)))
            self.assertEqual(rows["diff_conv"], ("not reported", None))
            rows = ci.suite_rows(ci.results(valid)[3], False)
            self.assertEqual(rows["events"], ("incomplete", None))
            self.assertIn("| — | — | — | incomplete |", ci.suite_table(rows))
            rows = ci.suite_rows(ci.results(failed * 2)[3], False)
            self.assertEqual(rows["events"], ("duplicate", None))

    def test_ignored_cases_are_reviewed_by_suite(self):
        for windows in (False, True):
            with self.subTest(windows=windows):
                cases = {name: ci.declared_cases(name, windows) for name in ci.SUITES}
                private = ci.PRIVATE | ({ci.WINDOWS_ORACLE} if windows else set())
                for case in private:
                    self.assertEqual(sum(case in names for names in cases.values()), 1)
                self.assertEqual(
                    {name for name, names in cases.items() if names <= private},
                    {"replay_player_truth", "replay_function_truth", "diffconv_parity"},
                )

    def test_public_command_does_not_fall_back_to_local_evidence(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ci, "ROOT", Path(tmp)),
            patch.object(ci, "cargo_run") as run,
            patch.dict(ci.os.environ, clear=True),
        ):
            for name in (
                "GW2_REPLAY_DIR", "GW2_PARITY_FULL", "GW2_REQUIRE_REPLAY_SNAPSHOT",
                "GW2_ORACLE_PYTHON", "GW2_T126_PRINT_CHILD",
            ):
                with self.subTest(name=name), patch.dict(ci.os.environ, {name: "1"}):
                    with self.assertRaisesRegex(ValueError, "local replay or child-process overrides"):
                        ci.regressions()
            (Path(tmp) / ".reference").mkdir()
            with self.assertRaisesRegex(ValueError, "clean checkout"):
                ci.regressions()
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
