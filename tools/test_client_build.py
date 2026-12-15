#!/usr/bin/env python3
"""Local build checks. Set GW2_PCK, GW2_TEST_EXE and GW2_TEST_ZIP for byte comparisons."""
from contextlib import redirect_stderr
import hashlib
from io import BytesIO, StringIO
import os
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_client as build
import client_assets as assets
import client_toolchain as toolchain
import extract_assets
import pck_extract as pck


def sample(name=b"res://example.txt", data=b"sample", version=4, flags=2, entry_flags=0):
    """One non-media file, with offsets relative to the pack even in an EXE."""
    base = 112
    record = pck.RECORD.pack(0, len(data), hashlib.md5(data, usedforsecurity=False).digest(), entry_flags)
    header = pck.HEADER.pack(b"GDPC", version, 4, 7, 0, flags, base, base + len(data))
    return (header.ljust(base, b"\0") + data + struct.pack("<II", 1, len(name))
            + name.ljust((len(name) + 3) & ~3, b"\0") + record)


class TempCase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="测试 & build-")
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)


class Package(TempCase):
    def test_offset_and_zip(self):
        data = sample()
        exe = b"MZ" + bytes(128) + data + pck.FOOTER.pack(len(data), b"GDPC")
        raw, win, archive = (self.tmp / f"Graphwar.{ext}" for ext in ("pck", "exe", "zip"))
        raw.write_bytes(data)
        win.write_bytes(exe)
        with ZipFile(archive, "w") as z:
            z.writestr("game/Graphwar.exe", exe)
            z.writestr("../unrelated", b"ignored")
        for path in (raw, win, archive):
            with self.subTest(path=path.name):
                buf, _, meta = pck.parse_pck(path)
                self.assertEqual(buf, data)
                self.assertEqual(meta["embedded_offset"], 0 if path == raw else 130)
                entry, = pck.iter_pck(path)
                self.assertEqual(entry[:3], ("example.txt", 112, 6))
                self.assertEqual(pck.read_entry(entry), b"sample")
        self.assertEqual(set(self.tmp.iterdir()), {raw, win, archive})

    def test_invalid_pack(self):
        path = self.tmp / "Graphwar.exe"
        for label, data in [
            ("empty", b""), ("footer", b"MZ" + pck.FOOTER.pack(2**63, b"GDPC")),
            ("tag", b"MZ" + sample() + pck.FOOTER.pack(len(sample()), b"bad!")),
            ("truncated", sample()[:-1]), ("directory", sample()[:32] + bytes(8) + sample()[40:]),
            ("version", sample(version=3)), ("encrypted", sample(flags=3)),
            ("entry", sample(entry_flags=1)), ("MD5", sample().replace(b"sample", b"samplE")),
            ("traversal", sample(name=b"res://../out")), ("empty path", sample(name=b"")),
            ("too large", sample()[:-36] + bytes([255]) * 8 + sample()[-28:]),
        ]:
            with self.subTest(label=label), self.assertRaises(pck.PackError):
                path.write_bytes(data)
                list(pck.iter_pck(path))

    def test_wrong_game_leaves_output_untouched(self):
        path = self.tmp / "wrong.pck"
        path.write_bytes(sample())
        with self.assertRaisesRegex(pck.PackError, "2.0.60"):
            extract_assets.prepare_assets(path, self.tmp / "assets")
        self.assertEqual(list(self.tmp.iterdir()), [path])

    def test_ambiguous_zip(self):
        path = self.tmp / "input.zip"
        with ZipFile(path, "w") as z:
            z.writestr("game/Graphwar.exe", b"MZ")
            z.writestr("other/Graphwar.pck", sample())
        with self.assertRaisesRegex(pck.PackError, "ZIP"):
            pck.parse_pck(path)

    def test_reject_paths_on_both_platforms(self):
        for name in ("..", "/x", "a//b", "a/../b", "a/.", r"x\y", "d:x", "aux.txt",
                     "x/con", "x/a ", "x.", "x/stream:b", "x\tb", "x\x00y"):
            with self.subTest(name=name), self.assertRaises(pck.PackError):
                pck.output_file(self.tmp, name)

    def test_link_does_not_redirect_writes(self):
        link = self.tmp / "linked"
        try:
            link.symlink_to(self.tmp.parent, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable on this checkout")
        with self.assertRaises(pck.PackError):
            pck.output_file(self.tmp, "linked/unexpected")


class Installation(TempCase):
    def test_github_release_fallback_and_shared_cache(self):
        url = "https://github.com/godotengine/godot-builds/releases/download/test/godot.zip"
        data = b"verified archive"
        digest = hashlib.sha512(data).hexdigest()
        for failure in (TimeoutError("no response"), BytesIO(b"bad mirror page")):
            with self.subTest(failure=failure), TemporaryDirectory() as tmp, \
                    patch.object(toolchain, "CACHE", Path(tmp)), \
                    patch.dict(os.environ, GW2_GITHUB="auto"), \
                    patch.object(toolchain, "urlopen", side_effect=[failure, BytesIO(data)]) as fetch:
                cached = toolchain.download(url, digest, False, github_release=True)
                self.assertEqual(cached.read_bytes(), data)
                self.assertEqual([c.args[0] for c in fetch.call_args_list], [url, toolchain.GITHUB_PROXY + url])
                self.assertEqual(toolchain.download(url, digest, True, github_release=True), cached)
                self.assertEqual(list(Path(tmp).iterdir()), [cached])

    def test_github_modes_and_checksum_failure(self):
        url = "https://github.com/godotengine/godot-builds/releases/download/test/godot.zip"
        digest = hashlib.sha512(b"trusted").hexdigest()
        for mode, expected in (("direct", url), ("proxy", toolchain.GITHUB_PROXY + url)):
            with self.subTest(mode=mode), patch.dict(os.environ, GW2_GITHUB=mode), \
                    patch.object(toolchain, "CACHE", self.tmp), \
                    patch.object(toolchain, "urlopen", return_value=BytesIO(b"bad")) as fetch:
                with self.assertRaisesRegex(ValueError, "校验失败"):
                    toolchain.download(url, digest, False, github_release=True)
                fetch.assert_called_once_with(expected, timeout=15)
                self.assertEqual(list(self.tmp.iterdir()), [])

    def test_cargo_proxy_pins_only_the_locked_repository(self):
        config = toolchain.CARGO_PROXY.read_text(encoding="utf-8")
        lock = (toolchain.ROOT / "Cargo.lock").read_text(encoding="utf-8")
        source, = {line for line in lock.splitlines() if line.startswith('source = "git+')}
        url, locked = source.removeprefix('source = "git+').rstrip('"').split("?rev=")
        rev, resolved = locked.split("#")
        self.assertEqual(url, toolchain.GIT_DEPENDENCY)
        self.assertEqual(rev, resolved)
        self.assertEqual(config.count(f'rev = "{rev}"'), 2)
        self.assertIn(f'git = "{url}"', config)
        self.assertIn(f'git = "{toolchain.GITHUB_PROXY}{url}"', config)
        self.assertNotIn("crates-io", config)

    def test_cargo_retries_only_the_pinned_git_failure(self):
        git_error = f"  unable to update {toolchain.GIT_DEPENDENCY}?rev=test"
        for message in (git_error, "failed to download reqwest", "could not compile gw2-rebuild"):
            with self.subTest(message=message), patch.dict(os.environ, GW2_GITHUB="auto"), \
                    patch.object(toolchain.subprocess, "run") as run, \
                    patch.object(toolchain.subprocess, "Popen") as popen, redirect_stderr(StringIO()):
                run.return_value.returncode = 1  # No usable offline proxy cache.
                proc = popen.return_value.__enter__.return_value
                proc.stderr = [message]
                proc.returncode = 101
                result = toolchain.run_cargo("cargo", "host", {}, False)
                self.assertNotIn("--config", popen.call_args.args[0])
                if message == git_error:
                    self.assertEqual(result, 1)
                    self.assertEqual(run.call_count, 2)
                    self.assertEqual(run.call_args.args[0][-2:], ["--config", toolchain.CARGO_PROXY])
                else:
                    self.assertEqual(result, 101)
                    self.assertEqual(run.call_count, 1)

    def test_cargo_cached_proxy_and_explicit_modes(self):
        for mode in ("auto", "direct", "proxy"):
            with self.subTest(mode=mode), patch.dict(os.environ, GW2_GITHUB=mode), \
                    patch.object(toolchain.subprocess, "run") as run:
                run.return_value.returncode = 0
                self.assertEqual(toolchain.run_cargo("cargo", "host", {}, True), 0)
                commands = [call.args[0] for call in run.call_args_list]
                self.assertEqual([c[1] for c in commands], ["tree", "build"] if mode == "auto" else ["build"])
                for cmd in commands:
                    self.assertIn("--locked", cmd)
                    self.assertIn("--offline", cmd)
                    self.assertEqual(toolchain.CARGO_PROXY in cmd, mode != "direct")

    def test_video_codecs_are_explicit_on_cache_probe_and_build(self):
        for video in (False, True):
            with self.subTest(video=video), patch.dict(os.environ, GW2_GITHUB="auto"), \
                    patch.object(toolchain.subprocess, "run") as run:
                run.return_value.returncode = 0
                self.assertEqual(toolchain.run_cargo("cargo", "host", {}, True, video), 0)
                commands = [call.args[0] for call in run.call_args_list]
                self.assertEqual([cmd[1] for cmd in commands], ["tree", "build"])
                for cmd in commands:
                    self.assertIn("--no-default-features", cmd)
                    features = cmd[cmd.index("--features") + 1]
                    self.assertEqual(features, "player-build,video-codecs" if video else "player-build")

    def test_video_codecs_require_local_tools(self):
        with patch.object(toolchain, "WINDOWS", True), patch.object(toolchain, "local_rust", return_value=None), \
                patch.object(toolchain, "install_rust") as install, self.assertRaisesRegex(ValueError, "libclang"):
            toolchain.compile_library(True, False, True)
        install.assert_not_called()
        for option in ("--portable", "--play"):
            with self.subTest(option=option), patch.object(build, "WINDOWS", True), \
                    redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                build.main(["--video-codecs", option])

    def test_windows_text_checkout(self):
        source, stage = self.tmp / "client", self.tmp / "build"
        (source / "src/views").mkdir(parents=True)
        (source / "tools").mkdir()
        for name in ("project.godot", "gw2rebuild.gdextension", "gw2rebuild.gdextension.uid", "name_label.tscn"):
            (source / name).touch()
        for file in (build.ROOT / "client/src/views").glob("*.gd"):
            (source / file.name).write_text(f"src/views/{file.name}", encoding="utf-8")
            (source / "src/views" / file.name).write_bytes(file.read_bytes())
        (source / "Ad_holder.gd").write_bytes(b"tools/recovered_ad_holder_stub.gd")
        (source / "tools/recovered_ad_holder_stub.gd").write_bytes(b"extends Node\n")
        build.stage_views(source, stage)
        self.assertEqual(len(list(stage.glob("*.gd"))), 45)
        for alias in source.glob("*.gd"):
            path = alias.read_text(encoding="utf-8")
            self.assertEqual((stage / alias.name).read_bytes(), (source / path).read_bytes())
            self.assertFalse((stage / alias.name).is_symlink())
        (source / "missing.gd").touch()
        with self.assertRaisesRegex(ValueError, "src/views"):
            build.stage_views(source, stage)

    def test_preserve_other_directory_and_previous_client(self):
        client = self.tmp / "client"
        client.mkdir()
        with patch.object(build, "CLIENT", client):
            stage = self.tmp / "staging/client"
            stage.parent.mkdir()
            with self.assertRaises(ValueError):
                build.publish(stage)
            (client / build.MARKER).write_bytes(b"previous")
            with self.assertRaises(OSError):
                build.publish(stage)  # Second rename fails. Restore the first.
            self.assertEqual((client / build.MARKER).read_bytes(), b"previous")
            self.assertFalse((stage.parent / "previous").exists())

    def test_download_cache_and_checksum(self):
        url = "https://example.invalid/test.zip"
        data = b"expected"
        digest = hashlib.sha256(data).hexdigest()
        with patch.object(toolchain, "CACHE", self.tmp), patch.object(toolchain, "urlopen") as fetch:
            (self.tmp / "test.zip").write_bytes(b"stale")
            with self.assertRaisesRegex(ValueError, "离线"):
                toolchain.download(url, digest, True)
            fetch.assert_not_called()
            fetch.return_value = BytesIO(b"bad")
            with self.assertRaisesRegex(ValueError, "校验失败"):
                toolchain.download(url, digest, False)
            self.assertEqual((self.tmp / "test.zip").read_bytes(), b"stale")
            fetch.return_value = BytesIO(data)
            self.assertEqual(toolchain.download(url, digest, False).read_bytes(), data)
            self.assertEqual(toolchain.download(url, digest, True).read_bytes(), data)
            self.assertEqual(fetch.call_count, 2)

    def test_engine_separator_for_play_and_first_launch(self):
        marker = self.tmp / build.MARKER
        marker.touch()
        engine = self.tmp / "Godot 4.7.exe"
        extra = ["--server-port=0", "--broker-address", "[::1]:42970", "--broadcast-port", "45000"]
        with patch.object(build, "CLIENT", self.tmp), patch.object(build, "WINDOWS", True), \
                patch.object(build, "verify_client"), patch.object(build, "godot_path", return_value=(engine, None)), \
                patch.object(build.subprocess, "Popen") as launch, patch.object(build, "build", return_value=engine) as make:
            self.assertEqual(build.main(["--play"]), 0)
            launch.assert_called_once_with([engine, "--path", self.tmp], cwd=self.tmp)
            self.assertEqual(build.main(["--play", "--", *extra]), 0)
            make.assert_not_called()
            command = [engine, "--path", self.tmp, "--", *extra]
            launch.assert_called_with(command, cwd=self.tmp)
            self.assertEqual(build.main(["source.zip", "--", *extra]), 0)
            self.assertEqual(make.call_args.args[0].source, Path("source.zip"))
            launch.assert_called_with(command, cwd=self.tmp)
            with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                build.main(["--build-only", "--", *extra])
            self.assertEqual(launch.call_count, 3)

    def test_linux_play_forwards_user_arguments_after_separator(self):
        (self.tmp / build.MARKER).touch()
        extra = ["--server-port", "65535"]
        with patch.object(build, "CLIENT", self.tmp), patch.object(build, "WINDOWS", False), \
                patch.object(build, "verify_client"), patch.object(build, "godot_path", return_value=("godot", None)), \
                patch.object(build.platform, "machine", return_value="x86_64"), patch.object(build.sys, "platform", "linux"), \
                patch.object(build.os, "execv") as launch:
            build.main(["--play", "--", *extra])
            launch.assert_called_once_with("godot", ["godot", "--path", self.tmp, "--", *extra])

    def test_import_crash_on_exit_zero_prevents_smoke(self):
        def run(args, stdout, **kwargs):
            self.assertIn("--import", args)
            stdout.write(b"CrashHandlerException: Program crashed with signal 11\r\n")
            return build.subprocess.CompletedProcess(args, 0)

        stage = self.tmp / "client"
        stage.mkdir()
        with patch.object(build, "WORK", self.tmp), patch.object(build.subprocess, "run", run):
            with self.assertRaisesRegex(ValueError, "CrashHandlerException"):
                build.check_engine("godot", stage)

    def test_smoke_requires_marker_and_no_errors_even_on_exit_zero(self):
        def run(args, stdout, **kwargs):
            if "--script" in args:
                stdout.write(result)
            return build.subprocess.CompletedProcess(args, 0)

        stage = self.tmp / "client"
        stage.mkdir()
        with patch.object(build, "WORK", self.tmp), patch.object(build.subprocess, "run", run):
            for result in (b"", b"ERROR: missing texture\nGW2_CLIENT_READY\n",
                           b"GW2_CLIENT_READY\nCrashHandlerException: Program crashed with signal 11\n"):
                with self.assertRaisesRegex(ValueError, "smoke"):
                    build.check_engine("godot", stage)
            result = b"GW2_CLIENT_READY\n"
            build.check_engine("godot", stage)


class PlayerPackage(TempCase):
    def setUp(self):
        super().setUp()
        self.pack = Path(pck.DEFAULT_PCK)
        if not self.pack.is_file() and not os.getenv("GW2_PCK"):
            self.skipTest("set GW2_PCK to run local package checks")

    def test_missing_audio_is_an_error(self):
        entries = assets.verified_pack(self.pack)
        sys.path.insert(0, str(pck.ROOT / "client/src/audio"))
        self.addCleanup(sys.path.pop, 0)
        import extract_audio
        with self.assertRaisesRegex(pck.PackError, "缺少音频"):
            extract_audio.decode([e for e in entries if not e[0].endswith("humm.wav")])

    def test_verify_both_manifests_and_file_contents(self):
        out = self.tmp / "assets"
        extract_assets.prepare_assets(self.pack, out)
        (out / "extra.gd").write_bytes(b"not an asset")
        copy = self.tmp / "copy"
        assets.verify_client(out, copy)
        assets.verify_client(copy)
        self.assertFalse((copy / "extra.gd").exists())
        for name in ("MANIFEST.tsv", "sounds/AUDIO_MANIFEST.tsv", "basic_soldier.ctex",
                     "sounds/humm.wav", "original_project_settings.json"):
            with self.subTest(name=name):
                path = copy / name
                data = path.read_bytes()
                path.write_bytes(b"!" + data[1:])
                with self.assertRaises(pck.PackError):
                    assets.verify_client(copy)
                path.write_bytes(data)
        (copy / "sounds/pop.mp3").unlink()
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            extract_assets.main(["--out", str(copy), "--check"])
        self.assertNotEqual(error.exception.code, 0)

    def test_player_packages_match(self):
        inputs = [Path(os.environ[k]) for k in ("GW2_TEST_EXE", "GW2_TEST_ZIP") if k in os.environ]
        if not inputs:
            self.skipTest("set GW2_TEST_EXE or GW2_TEST_ZIP for the Windows comparison")
        reference = pck.parse_pck(self.pack)[0]
        self.assertEqual(assets.sha(reference), "24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a")
        for index, path in enumerate(inputs):
            with self.subTest(file=path.name):
                data, files, meta = pck.parse_pck(path)
                self.assertEqual((meta["embedded_offset"], len(files)), (109041152, 692))
                self.assertTrue(data == reference)
                extract_assets.prepare_assets(path, self.tmp / str(index))


if __name__ == "__main__":
    unittest.main()
