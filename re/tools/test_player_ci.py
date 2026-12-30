"""Boundaries between research checks and a standalone player checkout."""

import os
import re
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_player_build_isolation as iso
from check_player_export import _expected, WORKFLOW
import client_toolchain
import build_client
import native_ci
import player_checks
import player_ci
import player_smoke
from player_workflow import standalone


class VideoVariantChecks(unittest.TestCase):
    # The 47-byte message uses six stores. The last byte of the fifth
    # word is also the first byte of the sixth.
    plain = (
        b"\x48\xb9o-codecs\x48\x89\x48\x27"
        b"\x48\xb9th video\x48\x89\x48\x20"
        b"\x48\xb9build wi\x48\x89\x48\x18"
        b"\x48\xb9uires a \x48\x89\x48\x10"
        b"\x48\xb9port req\x48\x89\x48\x08"
        b"\x48\xb9Video ex\x48\x89\x08"
    )
    track = b"\x48\xb9war Clip\x48\x89\x48\x05\x48\xb9Graphwar\x48\x89\x08"
    intel = struct.pack("<8I", 0xFEEDFACF, 0x01000007, 3, 6, 0, 0, 0, 0)

    def test_intel_dylib_inline_strings(self):
        for marker, video in ((self.plain, False), (self.track, True)):
            image = self.intel + marker
            player_checks.check_video_variant(image, video=video)
            with self.assertRaisesRegex(ValueError, "video-codecs variant"):
                player_checks.check_video_variant(image, video=not video)
            for pos in range(len(marker)):
                damaged = bytearray(image)
                damaged[len(self.intel) + pos] ^= 1
                with self.subTest(video=video, pos=pos), self.assertRaises(ValueError):
                    player_checks.check_video_variant(bytes(damaged), video=video)

    def test_inline_signatures_require_an_intel_dylib_and_one_variant(self):
        for video in (False, True):
            marker = self.track if video else self.plain
            for image in (
                marker,
                b"\x7fELF" + self.intel[4:] + marker,
                self.intel[:4] + b"\x0c" + self.intel[5:] + marker,
                self.intel[:12] + b"\x01" + self.intel[13:] + marker,
                self.intel + self.plain[14:28] + self.plain[:14] + self.plain[28:],
                self.intel + self.plain + self.track,
                self.intel + self.plain + b"Graphwar Clip",
                self.intel + b"Video export requires a build with video-codecs" + self.track,
            ):
                with self.subTest(video=video, size=len(image)), self.assertRaises(ValueError):
                    player_checks.check_video_variant(image, video=video)


class StandaloneChecks(unittest.TestCase):
    # Minimal PE32+ DLL header for input and variant checks.
    dll_header = (b"MZ".ljust(60, b"\0") + b"\x40\0\0\0"
                  + b"PE\0\0\x64\x86".ljust(23, b"\0") + b"\x20\x0b\x02")

    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name).resolve()
        self.root = self.work / "checkout"
        for name in player_checks.INPUTS:
            path = self.root / name
            if name in ("src", "compat", "build_support", "client"):
                path.mkdir(parents=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
        for name in iso.audited_modules() | {"src/lib.rs"}:
            (self.root / name).touch()
        (self.root / ".git").mkdir()

    def test_source_set_and_platforms_match_the_ledger(self):
        modules = player_checks.source_modules(self.root)
        self.assertEqual(modules, iso.audited_modules())
        for video in (False, True):
            for flags, compat in (
                ({}, iso.REQUIRED_COMPAT_LINUX),
                ({"windows": True}, iso.REQUIRED_COMPAT_WINDOWS),
                ({"macos": True}, iso.REQUIRED_COMPAT_MACOS),
                ({"android": True}, iso.REQUIRED_COMPAT_ANDROID),
            ):
                selected = modules | compat | {"src/lib.rs"}
                if not video:
                    selected.remove(iso.VIDEO_WRITER)
                for files in (selected, selected | {"foreign.rs"}, selected - {"src/lib.rs"}):
                    expected = iso.check_player_dep_info(files, video_codecs=video, **flags)
                    self.assertEqual(
                        player_checks.player_input_errors(files, modules, video_codecs=video, **flags),
                        expected,
                    )
                    self.assertEqual(bool(expected), files != selected)
        self.assertIn(iso.VIDEO_WRITER, modules)
        extra = self.root / "src/extra.rs"
        extra.touch()
        with self.assertRaisesRegex(ValueError, "82 player modules"):
            player_checks.source_modules(self.root)
        extra.unlink()
        (self.root / "src/lib.rs").unlink()
        with self.assertRaisesRegex(ValueError, "lib.rs"):
            player_checks.source_modules(self.root)

    def test_build_is_direct_locked_and_requires_a_fresh_checkout(self):
        triple = "x86_64-unknown-linux-gnu"
        with patch.object(player_ci, "ROOT", self.root), patch.object(
            player_ci, "cargo_run", side_effect=RuntimeError("probe")
        ) as run:
            for forbidden in ("re", ".reference", ".gw2-build", "client/assets", "target"):
                path = self.root / forbidden
                path.mkdir()
                with self.assertRaisesRegex(ValueError, "unexpected input"):
                    player_ci.build_player(triple)
                path.rmdir()
            run.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, "probe"):
                player_ci.build_player(triple)
            self.assertEqual(run.call_args.args[0], [
                "cargo", "build", "--release", "--locked", "--lib", "--target", triple,
            ])
            self.assertEqual(run.call_args.kwargs["cwd"], self.root)
            target = Path(run.call_args.kwargs["env"]["CARGO_TARGET_DIR"])
            self.assertFalse(target.is_relative_to(self.root))
            self.assertFalse(target.exists())

    def test_direct_build_rejects_a_video_dll_before_loading(self):
        target = "x86_64-pc-windows-msvc"
        inputs = (iso.audited_modules() - {iso.VIDEO_WRITER}) | {"src/lib.rs"} | iso.REQUIRED_COMPAT_WINDOWS

        def build(cmd, *, cwd, env):
            dll = Path(env["CARGO_TARGET_DIR"]) / target / "release/gw2_rebuild.dll"
            dll.parent.mkdir(parents=True)
            dll.write_bytes(self.dll_header + marker)
            return subprocess.CompletedProcess(cmd, 0)

        with (
            patch.object(player_ci, "ROOT", self.root),
            patch.object(player_ci, "cargo_run", side_effect=build),
            patch.object(player_ci, "direct_player_inputs", return_value=inputs),
            patch.object(player_ci, "load_entry") as load,
        ):
            marker = b"Graphwar Clip"
            with self.assertRaisesRegex(ValueError, "video-codecs variant"):
                player_ci.build_player(target)
            load.assert_not_called()
            marker = b"Video export requires a build with video-codecs"
            player_ci.build_player(target)
            load.assert_called_once()

    def test_portable_mingw_requires_explicit_matching_inputs(self):
        modules = iso.audited_modules()
        portable = (modules - {iso.VIDEO_WRITER}) | {"src/lib.rs", "compat/runtime/bot_workers.rs"}
        ordinary = portable | {"compat/math/mod.rs", "compat/math/windows_math.rs"}
        for flags in ({}, {"macos": True}, {"android": True}, {"windows": True, "video_codecs": True}):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                player_checks.player_input_errors(portable, modules, portable_mingw=True, **flags)
        for wrong in (portable | {"re/probe.rs"}, portable - {"compat/runtime/bot_workers.rs"}):
            self.assertTrue(player_checks.player_input_errors(wrong, modules, windows=True, portable_mingw=True))

        for path in iso.REQUIRED_COMPAT_WINDOWS:
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            (self.root / path).touch()
        work = self.root / ".gw2-build"
        client = work / "client"
        client.mkdir(parents=True)
        (client / ".gw2-ready").write_bytes(b"2.0.60\nsounds-v1\n")
        (work / "import.log").write_bytes(b"imported\n")
        (work / "smoke.log").write_bytes(b"GW2_CLIENT_READY\n")
        dll = work / "target" / client_toolchain.TRIPLE / "release/gw2_rebuild.dll"
        dll.parent.mkdir(parents=True)
        dll.write_bytes(self.dll_header + b"Video export requires a build with video-codecs")
        (client / dll.name).write_bytes(dll.read_bytes())

        def verify(**kwargs):
            return player_smoke.verify_build(self.root, windows=True, video=False, **kwargs)

        with (
            patch.object(player_smoke, "verify_import"),
            patch.object(player_smoke, "verify_launch_files"),
            patch("builtins.print"),
        ):
            for files, flag, count in ((ordinary, False, 3), (portable, True, 1)):
                rule = str(dll).replace(" ", r"\ ") + ": "
                rule += " ".join(str(self.root / p).replace(" ", r"\ ") for p in sorted(files))
                dll.with_suffix(".d").write_text(rule, encoding="utf-8")
                self.assertEqual(verify(portable_mingw=flag), {"src": 82, "compat": count, "re": 0})
                with self.assertRaisesRegex(ValueError, "dep-info inputs"):
                    verify(portable_mingw=not flag)
            with self.assertRaisesRegex(ValueError, "missing player-build"):
                verify()
            dll.parents[1].rename(work / "target/x86_64-pc-windows-msvc")
            with self.assertRaisesRegex(ValueError, "expected smoke target"):
                verify(portable_mingw=True)

    def test_portable_mingw_smoke_checks_before_invoking_cargo(self):
        args = (self.root, self.work, self.root / "Cargo.lock", Path(sys.executable))
        with patch.object(subprocess, "run") as run:
            for system, video, target in (("linux", False, None), ("win32", True, None),
                                          ("win32", False, "x86_64-pc-windows-msvc")):
                with patch.object(sys, "platform", system), self.assertRaisesRegex(ValueError, "portable MinGW"):
                    player_smoke.run_smoke(*args, video, expected_target=target, portable_mingw=True)
                with self.assertRaisesRegex(ValueError, "portable MinGW"):
                    player_smoke.verify_build(self.root, windows=system == "win32", video=video,
                                              expected_target=target, portable_mingw=True)
            run.assert_not_called()
            run.return_value = subprocess.CompletedProcess([], 0, b"original\n")
            with patch.object(sys, "platform", "win32"), patch.object(player_smoke, "verify_build") as verified:
                player_smoke.run_smoke(*args, False, portable_mingw=True)
            command = run.call_args_list[0].args[0]
            self.assertEqual(command[0], str(self.root / "build.cmd"))
            self.assertEqual(command.count("--portable"), 1)
            self.assertNotIn("--video-codecs", command)
            self.assertTrue(verified.call_args.kwargs["portable_mingw"])
            self.assertEqual(verified.call_args.kwargs["expected_target"], client_toolchain.TRIPLE)

    def test_entry_receipt_must_follow_symbol_lookup(self):
        library = self.root / "test library"

        token = "ab" * 16
        reply = token.encode("ascii") + b"\r\n"
        with patch.object(os, "urandom", return_value=b"\xab" * 16), patch.object(subprocess, "run") as run:
            for invalid in (None, b"", b"stale\n", reply * 2):
                run.return_value = subprocess.CompletedProcess([], 0, invalid)
                with self.assertRaisesRegex(ValueError, "load receipt"):
                    player_ci.load_entry(self.root, library)
            run.return_value = subprocess.CompletedProcess([], 0, reply)
            player_ci.load_entry(self.root, library)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:3], [sys.executable, "-I", "-c"])
        self.assertLess(cmd[3].index(".gdext_rust_init"), cmd[3].index("print("))
        self.assertEqual(cmd[4:], [str(library), token])
        self.assertTrue(run.call_args.kwargs["check"])
        self.assertEqual(run.call_args.kwargs["stdout"], subprocess.PIPE)

    def test_staged_player_must_use_the_checked_scene_and_library(self):
        client = self.root / "client"
        script = client / "smoke.gd"
        script.write_bytes((player_checks.ROOT / "build_support/client_smoke.gd").read_bytes())
        scene = client / "scenes/main.tscn"
        build_client.stage_views(player_checks.ROOT / "client", client)
        project = client / "project.godot"
        descriptor = client / "gw2rebuild.gdextension"
        player_smoke.verify_launch_files(client, source=player_checks.ROOT)
        config = descriptor.read_bytes()
        for file, bad in [
            (script, b'print("GW2_CLIENT_READY")\n'),
            (scene, scene.read_bytes() + b"\n"),
            (client / "ButtonGrid.gd", (client / "AdContainer.gd").read_bytes()),
            (client / "play_screen.tscn.remap", (client / "player_screen.tscn.remap").read_bytes()),
            (client / "Ad_holder.gd", b"extends Node\n# changed\n"),
            (client / "scenes/screens/play_screen.tscn", scene.read_bytes()),
            (project, project.read_bytes().replace(b"scenes/main.tscn", b"empty.tscn")),
            (descriptor, config + b'macos.debug.arm64 = "res://old.dylib"\n'),
            (descriptor, config.replace(b"gdext_rust_init", b"other")),
            *((descriptor, config.replace(name.encode(), b"old", 1))
              for name in ("libgw2_rebuild.so", "gw2_rebuild.dll", "libgw2_rebuild.dylib")),
        ]:
            good = file.read_bytes()
            self.assertNotEqual(good, bad)
            file.write_bytes(bad)
            with self.assertRaises(ValueError):
                player_smoke.verify_launch_files(client, source=player_checks.ROOT)
            file.write_bytes(good)
        original = scene.read_bytes()
        scene.unlink()
        with self.assertRaisesRegex(ValueError, "main.tscn"):
            player_smoke.verify_launch_files(client, source=player_checks.ROOT)
        scene.write_bytes(original)
        descriptor.unlink()
        with self.assertRaisesRegex(ValueError, "missing Godot"):
            player_smoke.verify_launch_files(client, source=player_checks.ROOT)

    @unittest.skipIf(os.name == "nt", "POSIX launcher")
    def test_smoke_requires_the_documented_executable(self):
        script = self.root / "build.sh"
        script.write_bytes(b"#!/bin/sh\nexit 29\n")
        script.chmod(0o644)
        with self.assertRaises(PermissionError):
            player_smoke.run_smoke(
                self.root, self.work, self.root / "Cargo.lock", Path(sys.executable), False
            )

    def test_smoke_uses_a_fresh_copy_and_separate_downloads(self):
        def run(root, scratch, package, engine, video, *, expected_target):
            self.assertEqual(expected_target, "x86_64-unknown-linux-gnu")
            self.assertFalse(root.is_relative_to(self.root))
            self.assertFalse((root / ".git").exists())
            self.assertIsNone(package)
            self.assertFalse(video)
            self.assertEqual(engine, scratch / "engine/Godot")
            (root / ".gw2-build").mkdir()
            return {"src": 82, "compat": 4, "re": 0}

        def godot(explicit, offline, *, work):
            self.assertIsNone(explicit)
            self.assertFalse(offline)
            self.assertFalse(work.is_relative_to(self.root))
            return work / "Godot", None

        with (
            patch.object(player_ci, "ROOT", self.root),
            patch.object(client_toolchain, "godot_path", side_effect=godot),
            patch.object(player_smoke, "run_smoke", side_effect=run) as mock,
            patch.object(player_ci, "summary"),
        ):
            player_ci.smoke("x86_64-unknown-linux-gnu")
            mock.assert_called_once()
            self.assertFalse(mock.call_args.args[0].exists())
            player_checks.check_tree(self.root, checkout=True)

    def test_no_smoke_outputs_cannot_pass_either_entry(self):
        import clean_player

        with (patch.object(player_ci, "ROOT", self.root),
              patch.object(clean_player, "export_player", return_value="f" * 40),
              patch.object(client_toolchain, "godot_path", return_value=(self.work / "godot", None)),
              patch.object(player_smoke, "run_smoke", return_value=None)):
            with self.assertRaisesRegex(ValueError, "missing verified smoke"):
                player_ci.smoke("x86_64-unknown-linux-gnu")
            with self.assertRaisesRegex(ValueError, "missing verified smoke"):
                clean_player.check_player(None, self.work / "godot", False)

    def test_download_cache_is_independent_of_the_checkout(self):
        private = self.work / "private"
        default = self.work / "default"
        with (
            patch.object(client_toolchain, "CACHE", default),
            patch.object(client_toolchain, "ROOT", self.root),
            patch.dict(os.environ, GODOT=""),
            patch.object(client_toolchain, "urlopen") as online,
        ):
            with self.assertRaises(ValueError):
                client_toolchain.godot_path(None, True, work=private)
            self.assertTrue((private / "downloads").is_dir())
            self.assertFalse(default.exists())
            online.assert_not_called()

    def test_research_wrapper_checks_the_same_commit_after_the_child_exits(self):
        def export(root):
            root.mkdir()
            return "f" * 40

        def finish(cmd, **kwargs):
            path = Path(cmd[-1])
            self.assertEqual(cmd[-2], "--receipt")
            self.assertFalse(path.is_relative_to(kwargs["cwd"]))
            self.assertFalse(path.exists())
            path.write_bytes(f"{stage} {target}\n".encode("ascii"))

        for stage in ("player", "smoke"):
            target = "aarch64-apple-darwin"
            with (
                patch.object(native_ci, "export_player", side_effect=export),
                patch.object(native_ci, "check_export") as audit,
                patch.object(native_ci, "summary"),
                patch.object(subprocess, "run", side_effect=finish) as child,
            ):
                native_ci.player_stage(stage, target)
                child.assert_called_once()
                cmd = child.call_args.args[0]
                self.assertEqual(cmd[:6], [sys.executable, "-E", "-s", "-B", "-X", "utf8"])
                self.assertEqual(cmd[6:-2], ["build_support/player_ci.py", stage, target])
                self.assertTrue(child.call_args.kwargs["check"])
                audit.assert_called_once_with(iso.REPO_ROOT, "f" * 40, child.call_args.kwargs["cwd"])

    def test_research_wrapper_keeps_the_callers_godot_across_chdir(self):
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.work)
        selected = self.work / "relative tools/godot.exe"
        other = self.work / "other/godot.exe"
        for tool in (selected, other):
            tool.parent.mkdir()
            tool.touch(mode=0o755)
        search = os.pathsep.join(("relative tools", str(other.parent)))
        for supplied in ("./relative tools/godot.exe", "godot.exe", ""):
            with (
                self.subTest(godot=supplied),
                patch.dict(os.environ, GODOT=supplied, PATH=search),
                patch.object(native_ci, "export_player", return_value="f" * 40),
                patch.object(subprocess, "run", side_effect=RuntimeError("stop")) as child,
                self.assertRaisesRegex(RuntimeError, "stop"),
            ):
                native_ci.player_stage("smoke", "x86_64-unknown-linux-gnu")
            env = child.call_args.kwargs.get("env", {})
            self.assertEqual(env.get("GODOT"), str(selected) if supplied else "")
            self.assertEqual(env.get("PATH"), search)

    def test_research_wrapper_rejects_empty_or_misdirected_success(self):
        target = "x86_64-unknown-linux-gnu"
        for record in (None, b"", b"player aarch64-apple-ios\n", f"smoke {target}\n".encode()):
            def export(root):
                folder = root / "build_support"
                folder.mkdir(parents=True)
                (folder / "player_ci.py").write_text(
                    "from pathlib import Path\nimport sys\n"
                    + ("" if record is None else f"Path(sys.argv[-1]).write_bytes({record!r})\n")
                )
                return "f" * 40

            with (self.subTest(record=record), patch.object(native_ci, "export_player", export),
                  patch.object(native_ci, "check_export"), patch.object(native_ci, "summary"),
                  self.assertRaisesRegex(ValueError, "completion record")):
                native_ci.player_stage("player", target)

    def test_standalone_requires_a_completed_stage_before_issuing_a_receipt(self):
        for stage, method, target in (
            ("player", "build_player", "x86_64-unknown-linux-gnu"),
            ("player", "build_player", player_ci.IOS),
            ("smoke", "smoke", "x86_64-pc-windows-msvc"),
        ):
            receipt = self.work / f"{stage}-{target}"
            with (patch.object(player_ci, "native_host"), patch.object(player_ci, "summary"),
                  patch.object(player_ci, "annotate"), patch.object(player_ci, method) as run,
                  patch.object(sys, "argv", ["player_ci.py", stage, target, "--receipt", str(receipt)])):
                run.return_value = None
                with self.assertRaisesRegex(ValueError, "did not finish"):
                    player_ci.main()
                self.assertFalse(receipt.exists())
                run.return_value = "completed"
                player_ci.main()
                self.assertEqual(receipt.read_bytes(), f"{stage} {target}\n".encode("ascii"))
                with self.assertRaises(FileExistsError):
                    player_ci.main()

    def test_direct_inputs_keep_non_ascii_space_and_line_separators(self):
        root = self.work / "checkout \u3000\u00a0\u2028\u2029"
        root.mkdir()
        library = root / "gw2_rebuild.dll"
        library.touch()
        src = root / "src" / "lib.rs"
        src.parent.mkdir()
        src.touch()
        dep = library.with_suffix(".d")
        lhs, rhs = (str(p).replace(" ", r"\ ") for p in (library, src))
        line = f"{lhs}: {rhs}\r\n".encode("utf-8")
        dep.write_bytes(line)
        self.assertEqual(player_checks.direct_player_inputs(root, library), ["src/lib.rs"])
        dep.write_bytes(line * 2)
        with self.assertRaisesRegex(ValueError, "single Cargo"):
            player_checks.direct_player_inputs(root, library)

    def test_windows_unicode_checkout_names_stay_distinct(self):
        root = Path("C:/Users/Straße/project")
        prefix = r"C:\build\gw2_rebuild.dll: C:\USERS\Straße\project\src\lib.rs"
        parsed = player_checks.parse_dep_info_files(prefix, root, require_direct=True)
        self.assertEqual(parsed, ["src/lib.rs"])
        foreign = prefix.replace("Straße", "Strasse")
        with self.assertRaisesRegex(ValueError, "directly from the exported"):
            player_checks.parse_dep_info_files(foreign, root, require_direct=True)

    def assert_native_steps(self, source, *, standalone):
        # A target name can survive in an if-expression after its runner disappears.
        header, steps = source.split("    steps:\n")
        self.assertIn("    runs-on: ${{ matrix.os }}\n", header)
        self.assertNotIn("    if:", header)
        self.assertNotIn("continue-on-error:", source)
        self.assertNotIn("        exclude:", header)
        self.assertCountEqual(
            re.findall(r"^          - os: (\S+)\n            target: (\S+)$", header, re.M),
            [("ubuntu-24.04", "x86_64-unknown-linux-gnu"),
             ("windows-2025", "x86_64-pc-windows-msvc"),
             ("macos-15-intel", "x86_64-apple-darwin"),
             ("macos-26", "aarch64-apple-darwin")],
        )

        def step(line, condition=None, step_id=None):
            matches = [s for s in steps.split("      - ") if "        " + line in s.splitlines()]
            self.assertEqual(len(matches), 1, line)
            ids = re.findall(r"^        id: (.+)$", matches[0], re.M)
            gates = re.findall(r"^        if: (.+)$", matches[0], re.M)
            self.assertEqual(ids, [step_id] if step_id else [], line)
            self.assertEqual(gates, [condition] if condition else [], line)

        def success(name):
            return "${{ !cancelled() && steps." + name + ".outcome == 'success' }}"

        command = ("run: python -E -s -B -X utf8 build_support/player_ci.py "
                   if standalone else "run: python re/tools/native_ci.py ")
        step("run: rustup toolchain install stable --profile minimal --no-self-update", step_id="rust")
        if not standalone:
            step("run: python re/tools/macos_token_dispatch.py --host-libm", "runner.os == 'macOS'")
            step(command + "tests ${{ matrix.target }}", success("rust"))
        step(command + "player ${{ matrix.target }}", success("rust"), "player")
        step("id: font", success("player"), "font")
        step(command + "smoke ${{ matrix.target }}", success("font"))
        step("id: iphone_sdk", "${{ !cancelled() && matrix.target == 'x86_64-apple-darwin' "
             "&& steps.rust.outcome == 'success' }}", "iphone_sdk")
        step("id: iphone_rust", success("iphone_sdk"), "iphone_rust")
        step(command + "player aarch64-apple-ios", success("iphone_rust"))

    def test_workflow_keeps_every_platform_and_player_condition(self):
        raw = (iso.REPO_ROOT / WORKFLOW).read_text(encoding="utf-8")
        actual = standalone(raw)
        self.assertEqual(actual.encode(), _expected(WORKFLOW, raw.encode()))
        self.assertNotIn("re/", actual)
        self.assertNotIn("native_ci.py", actual)
        self.assertEqual(actual.count("build_support/player_ci.py "), 3)
        self.assert_native_steps(raw, standalone=False)
        self.assert_native_steps(actual, standalone=True)
        self.assertIn("persist-credentials: false", actual)
        for bad in (
            raw.replace("test accounting", "result accounting"),
            raw.replace("      - name: Measure", "      - uses: extra\n      - name: Measure"),
            raw.replace("Select native Rust", "Use re/tools"),
            raw.replace("player aarch64-apple-ios", "smoke aarch64-apple-ios"),
            raw.replace("native_ci.py player", "other.py player", 1),
            raw + raw,
        ):
            with self.assertRaises(ValueError):
                standalone(bad)


if __name__ == "__main__":
    unittest.main()
