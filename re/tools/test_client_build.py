#!/usr/bin/env python3
"""Local build checks. Set GW2_PCK, GW2_TEST_EXE and GW2_TEST_ZIP for byte comparisons."""
from contextlib import redirect_stderr
import hashlib
from io import BytesIO, StringIO
import os
from pathlib import Path, PureWindowsPath
import struct
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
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


def sound_cache(directory):
    folder = directory / "sounds"
    folder.mkdir(parents=True)
    for name in ("explosion.mp3", "squash.mp3", "spark.mp3", "pop.mp3", "unpop.mp3", "humm.wav"):
        (folder / name).write_bytes(name.encode())
    return folder


def check_staged_client(work):
    with TemporaryDirectory(dir=work) as scratch:
        stage = Path(scratch)
        sound_cache(stage / "assets")
        assets.stage_sounds(stage)
        build.check_engine("godot", stage)


def editor_outputs(stage):
    imported = stage / ".godot/imported"
    imported.mkdir(parents=True)
    (imported.parent / "extension_list.cfg").write_bytes(b"res://gw2rebuild.gdextension\r\n")
    for sound in (stage / "sounds").glob("*.mp3"):
        target = f"{sound.name}-1234.mp3str"
        (imported / target).write_bytes(b"RSRC")
        sound.with_suffix(".mp3.import").write_text(
            f'path="res://.godot/imported/{target}"\n'
            f'source_file="res://sounds/{sound.name}"\n'
        )


class SoundLayout(TempCase):
    def setUp(self):
        super().setUp()
        self.cache = sound_cache(self.tmp / "assets")
        self.runtime = self.tmp / "sounds"

    def test_only_required_slots_and_keep_wav(self):
        expected = {file.name: file.read_bytes() for file in self.cache.iterdir()}
        for name in ("tear.mp3", "cached.gd", "pop.mp3.import", "humm.wav.import", "AUDIO_MANIFEST.tsv"):
            (self.cache / name).write_bytes(b"cache only")
        assets.stage_sounds(self.tmp)
        assets.verify_sounds(self.tmp)
        self.assertTrue((self.cache / ".gdignore").is_file())
        expected["humm.wav.import"] = b'[remap]\n\nimporter="keep"\n'
        self.assertEqual({p.name: p.read_bytes() for p in self.runtime.iterdir()}, expected)
        self.assertEqual((self.cache / "humm.wav.import").read_bytes(), b"cache only")
        for path in (self.runtime / "pop.mp3", self.runtime / "humm.wav", self.runtime / "humm.wav.import",
                     self.cache / ".gdignore"):
            data = path.read_bytes()
            path.unlink()
            with self.assertRaises(pck.PackError):
                assets.verify_sounds(self.tmp)
            if data:
                path.write_bytes(b"x" * len(data))
                with self.assertRaises(pck.PackError):
                    assets.verify_sounds(self.tmp)
            path.write_bytes(data)
        assets.verify_sounds(self.tmp)

    def test_runtime_checks_beyond_first_audio_block(self):
        track = self.cache / "humm.wav"
        track.write_bytes(bytes(2 << 20) + b"left")
        assets.stage_sounds(self.tmp)
        assets.verify_sounds(self.tmp)
        with (self.runtime / track.name).open("r+b") as edited:
            edited.seek(-1, 2)
            edited.write(b"X")
        with self.assertRaises(pck.PackError):
            assets.verify_sounds(self.tmp)

    def test_missing_source_or_preexisting_target(self):
        pop = self.cache / "pop.mp3"
        pop.unlink()
        with self.assertRaises(pck.PackError):
            assets.stage_sounds(self.tmp)
        self.assertFalse(self.runtime.exists())
        pop.write_bytes(b"replacement")
        self.runtime.mkdir()
        (self.runtime / "pop.mp3").write_bytes(b"mine")
        with self.assertRaises(FileExistsError):
            assets.stage_sounds(self.tmp)
        self.assertEqual((self.runtime / "pop.mp3").read_bytes(), b"mine")
        self.assertFalse((self.cache / ".gdignore").exists())

    @unittest.skipIf(os.name == "nt", "symlink privilege not assumed")
    def test_links_cannot_redirect_sound_staging(self):
        outside = self.tmp / "unrelated"
        outside.mkdir()
        self.runtime.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(pck.PackError):
            assets.stage_sounds(self.tmp)
        self.assertEqual(list(outside.iterdir()), [])
        self.runtime.unlink()
        pop = self.cache / "pop.mp3"
        pop.unlink()
        pop.symlink_to(self.cache / "unpop.mp3")
        with self.assertRaises(pck.PackError):
            assets.stage_sounds(self.tmp)
        self.assertFalse(self.runtime.exists())

    def test_play_checks_new_copies_before_launch(self):
        marker = self.tmp / build.MARKER
        marker.write_text("2.0.60\nsounds-v1\n")
        assets.stage_sounds(self.tmp)
        with patch.object(build, "CLIENT", self.tmp), patch.object(build, "WINDOWS", True), \
                patch.object(build, "verify_client", return_value=None), \
                patch.object(build, "godot_path", return_value=("godot", None)), \
                patch.object(build.subprocess, "Popen") as launch:
            self.assertEqual(build.main(["--play"]), 0)
            (self.runtime / "unpop.mp3").unlink()
            with self.assertRaises(pck.PackError):
                build.main(["--play"])
            marker.write_text("2.0.60\n")
            with self.assertRaises(ValueError):
                build.main(["--play"])
            launch.assert_called_once()


class Package(TempCase):
    def test_other_exports_cannot_replace_the_tracked_manifest(self):
        input_file = self.tmp / "other.pck"
        input_file.write_bytes(sample())
        tracked = self.tmp / "rsc/MANIFEST.tsv"
        tracked.parent.mkdir()
        tracked.write_bytes(b"preserve this inventory")
        with patch.object(pck, "ROOT", self.tmp):
            entries = list(pck.iter_pck(input_file))
            with self.assertRaisesRegex(pck.PackError, "--out"):
                pck.dump_raw_rsc(entries)
            self.assertFalse((tracked.parent / "example.txt").exists())
            self.assertEqual(tracked.read_bytes(), b"preserve this inventory")
            count, output = pck.dump_raw_rsc(entries, self.tmp / "independent")
            self.assertEqual(count, 1)
            self.assertEqual(output.read_text(), pck.pack_manifest(entries))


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
    def godot_pair(self):
        engine = self.tmp.resolve() / "Godot.exe"
        console = engine.with_name("Godot_console.exe")
        engine.touch()
        console.touch()
        return engine, console

    def test_console_timeout_rechecks_engine_and_uses_it_for_import(self):
        engine, console = self.godot_pair()
        timeout = subprocess.TimeoutExpired(str(console), 15, output=b"4.7.2.stable.partial")
        out = StringIO()
        with patch.object(toolchain, "WINDOWS", True), patch.object(
            subprocess, "check_output", side_effect=[timeout, b"4.7.2.stable.official\r\n"]
        ) as run, patch("sys.stdout", out):
            self.assertEqual(toolchain.godot_path(engine, True), (engine, engine))
        self.assertIn("超时", out.getvalue())
        self.assertEqual([c.args[0] for c in run.call_args_list],
                         [[path, "--headless", "--version"] for path in (console, engine)])
        self.assertEqual([c.kwargs["timeout"] for c in run.call_args_list], [15, 45])

    def test_console_fallback_cannot_accept_wrong_version_or_another_timeout(self):
        engine, console = self.godot_pair()
        first = subprocess.TimeoutExpired(str(console), 15, output=b"4.7.2.stable.partial")
        for reply, error in [(b"4.6.stable.other", ValueError), (b"", ValueError),
                             (subprocess.TimeoutExpired(str(engine), 45), subprocess.TimeoutExpired)]:
            with self.subTest(reply=reply), patch.object(toolchain, "WINDOWS", True), patch.object(
                subprocess, "check_output", side_effect=[first, reply]
            ) as run, patch("sys.stdout", StringIO()), self.assertRaises(error):
                toolchain.godot_path(engine, True)
            self.assertEqual(run.call_count, 2)

    def test_working_console_stays_selected_and_non_timeout_errors_are_not_retried(self):
        engine, console = self.godot_pair()
        with patch.object(toolchain, "WINDOWS", True), patch.object(
            subprocess, "check_output", return_value=b"4.7.2.stable.official"
        ) as run:
            self.assertEqual(toolchain.godot_path(engine, True), (engine, console))
        self.assertEqual(run.call_count, 1)
        for reply, error in [(b"4.6.stable.other", ValueError),
                             (subprocess.CalledProcessError(1, str(console)), subprocess.CalledProcessError)]:
            with self.subTest(reply=reply), patch.object(toolchain, "WINDOWS", True), patch.object(
                subprocess, "check_output", side_effect=[reply]
            ) as run, self.assertRaises(error):
                toolchain.godot_path(engine, True)
            self.assertEqual(run.call_count, 1)

    def test_engine_without_console_keeps_single_timeout(self):
        engine, console = self.godot_pair()
        console.unlink()
        with patch.object(toolchain, "WINDOWS", True), patch.object(
            subprocess, "check_output", side_effect=subprocess.TimeoutExpired(str(engine), 60)
        ) as run, self.assertRaises(subprocess.TimeoutExpired):
            toolchain.godot_path(engine, True)
        run.assert_called_once_with([engine, "--headless", "--version"], timeout=60)

    def test_portable_rust_falls_back_and_reuses_verified_server(self):
        # Minimal archives with the same five component prefixes as rust-dist.
        files = {
            "llvm-tools": ("llvm-tools-preview", f"lib/rustlib/{toolchain.TRIPLE}/bin/llvm-ar.exe"),
            "cargo": ("cargo", "bin/cargo.exe"),
            "rustc": ("rustc", "bin/rustc.exe"),
            "rust-std": (f"rust-std-{toolchain.TRIPLE}", "lib/standard.rlib"),
            "rust-mingw": ("rust-mingw", "lib/mingw.a"),
        }
        archives, pins, paths = [], {}, []
        self.assertEqual(files.keys(), toolchain.RUST_COMPONENTS.keys())
        for name, (component, rel) in files.items():
            base = f"{name}-{toolchain.RUST}-{toolchain.TRIPLE}"
            paths.append(f"/dist/2026-10-01/{base}.tar.xz")
            out = BytesIO()
            with tarfile.open(fileobj=out, mode="w:xz") as archive:
                entry = tarfile.TarInfo(f"{base}/{component}/{rel}")
                entry.size = len(name)
                archive.addfile(entry, BytesIO(name.encode()))
            pins[name] = hashlib.sha256(out.getvalue()).hexdigest()
            archives.append(BytesIO(out.getvalue()))
        cache = self.tmp / "cache"
        installed = {
            ("bin/dlltool.exe" if name == "llvm-tools" else rel): hashlib.sha256(name.encode()).hexdigest()
            for name, (_, rel) in files.items()
        }
        tree = "".join(f"{installed[name]}  {name}\n" for name in sorted(installed))
        with patch.dict(os.environ, GW2_RUST="auto"), patch.object(toolchain, "CACHE", cache), \
                patch.object(toolchain, "RUST_TREE_SHA256", hashlib.sha256(tree.encode()).hexdigest()), \
                patch.object(toolchain, "RUST_COMPONENTS", pins), \
                patch.object(toolchain, "TOOLS", self.tmp / "tools"), \
                patch.object(toolchain, "urlopen", side_effect=[
                    TimeoutError("origin"), BytesIO(b"bad mirror"), *archives]) as fetch:
            tools = toolchain.install_rust(False)
            expected = ["https://static.rust-lang.org" + paths[0],
                        "https://rsproxy.cn" + paths[0]]
            expected.extend("https://mirrors.ustc.edu.cn/rust-static" + path for path in paths)
            self.assertEqual([c.args[0] for c in fetch.call_args_list], expected)
            self.assertTrue(all(c.kwargs["timeout"] == 15 for c in fetch.call_args_list))
            self.assertEqual((tools / "dlltool.exe").read_bytes(), b"llvm-tools")
            self.assertEqual((tools.parent / "lib/standard.rlib").read_bytes(), b"rust-std")
            self.assertEqual(len(list(cache.iterdir())), 5)
            with patch.object(toolchain, "TOOLS", self.tmp / "offline"), \
                    patch.dict(os.environ, GW2_RUST="direct"):
                self.assertEqual((toolchain.install_rust(True) / "cargo.exe").read_bytes(), b"cargo")
            self.assertEqual(fetch.call_count, 7)
            self.assertEqual(toolchain.install_rust(True), tools)
            for extra in ("lib/other.a", "bin/rustc.exe", "lib/mingw.a"):
                path = tools.parent / extra
                was = path.read_bytes() if path.exists() else None
                path.write_bytes(b"changed")
                with self.subTest(path=extra), self.assertRaisesRegex(ValueError, "校验"):
                    toolchain.install_rust(True)
                if was is None:
                    path.unlink()
                else:
                    path.write_bytes(was)
            (tools / "cargo.exe").unlink()
            with self.assertRaisesRegex(ValueError, "校验"):
                toolchain.install_rust(True)
            self.assertEqual(fetch.call_count, 7)

    def test_rust_modes_stalls_and_invalid_cache(self):
        with patch.dict(os.environ, GW2_RUST="mirror"):
            choices = toolchain.rust_sources()
            self.assertEqual(choices, ["rsproxy", "ustc", "sjtu"])
        for mode in ("direct", *choices):
            with patch.dict(os.environ, GW2_RUST=mode.upper()):
                self.assertEqual(toolchain.rust_sources(), [mode])
        with patch.dict(os.environ, GW2_RUST="https://unknown.invalid"), self.assertRaisesRegex(ValueError, "GW2_RUST"):
            toolchain.rust_sources()
        servers = [toolchain.RUST_SOURCES[k][0] for k in choices]
        stale = self.tmp / "test.tar.xz"
        stale.write_bytes(b"stale")
        digest = hashlib.sha256(b"ok").hexdigest()
        with patch.object(toolchain, "CACHE", self.tmp), patch.object(toolchain, "urlopen") as fetch, \
                patch.object(toolchain, "monotonic", side_effect=[0, 601, 602, 603, 604, 605]):
            with self.assertRaisesRegex(ValueError, "离线缓存"):
                toolchain.download("dist/test.tar.xz", digest, True, rust_servers=servers)
            fetch.assert_not_called()
            fetch.side_effect = [BytesIO(b"ok"), BytesIO(b"bad"), BytesIO(b"truncated")]
            with self.assertRaisesRegex(ValueError, "10 分钟"):
                toolchain.download("dist/test.tar.xz", digest, False, rust_servers=servers)
            self.assertEqual([c.args[0] for c in fetch.call_args_list],
                             [s + "/dist/test.tar.xz" for s in servers])
            self.assertEqual(list(self.tmp.iterdir()), [stale])
            self.assertEqual(stale.read_bytes(), b"stale")

    def test_local_rustup_timeout_does_not_block_portable_rust(self):
        with patch.object(toolchain.shutil, "which", return_value="rustup"), \
                patch.object(toolchain.subprocess, "check_output",
                             side_effect=subprocess.TimeoutExpired("rustc", 15)) as run:
            self.assertIsNone(toolchain.local_rust())
            self.assertEqual(run.call_args.kwargs["timeout"], 15)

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

    def test_player_tool_paths_and_legacy_imports(self):
        root = Path(__file__).resolve().parents[2]
        support = root / "build_support"
        self.assertEqual(toolchain.ROOT, root)
        self.assertEqual(toolchain.WORK, root / ".gw2-build")
        self.assertEqual(toolchain.CARGO_PROXY, support / "cargo-github-proxy.toml")
        self.assertTrue((support / "client_smoke.gd").is_file())
        for module in (build, toolchain, assets, extract_assets, pck, build.asset_pack):
            self.assertEqual(Path(module.__file__).resolve().parent, support)
        self.assertIs(build.compile_library, toolchain.compile_library)
        self.assertIs(assets.PackError, pck.PackError)
        self.assertIs(build.asset_pack.PackError, pck.PackError)
        self.assertIs(build.prepare_assets, extract_assets.prepare_assets)

    def test_cargo_player_manifests_and_locked_family(self):
        import tomllib
        gd = "477501f5318e9a46535dd5a187a9dd7eb1fc9d36"
        api = "3a0f8c3db2157974b18e14acb1d082ea4b6dcf5c"
        codec = "f528d5dba523f926b575c1f1f60274233890d0c7"
        url = "https://github.com/godot-rust/gdext"
        root = (toolchain.ROOT / "Cargo.toml").read_text(encoding="utf-8")
        standalone = tomllib.loads(toolchain.player_manifest(root))
        self.assertEqual(standalone, {**tomllib.loads(root), "workspace": {}})
        for name in ("Cargo.toml", "re/Cargo.toml"):
            with self.subTest(manifest=name):
                manifest = tomllib.loads((toolchain.ROOT / name).read_text(encoding="utf-8"))
                self.assertEqual(manifest["dependencies"]["godot"], {
                    "git": url, "rev": gd, "version": "=0.5.4", "optional": True,
                    "features": ["lazy-function-tables"],
                })
                self.assertIn("dep:godot", manifest["features"]["gdext-bindings"])
                self.assertIn("gdext-bindings", manifest["features"]["player-build"])

        family = ("godot", "godot-bindings", "godot-cell", "godot-codegen",
                  "godot-core", "godot-ffi", "godot-macros")
        expected = {name: ("0.5.4", f"git+{url}?rev={gd}#{gd}") for name in family}
        expected["gdextension-api"] = (
            "0.5.1", f"git+https://github.com/godot-rust/godot4-prebuilt?branch=release-v0.5#{api}")
        for name, version in (("minimp4", "0.1.2"), ("minimp4-sys", "0.1.1")):
            expected[name] = version, f"git+https://github.com/darkskygit/minimp4.rs?rev={codec}#{codec}"
        packages = tomllib.loads((toolchain.ROOT / "Cargo.lock").read_text(encoding="utf-8"))["package"]
        for name, pin in expected.items():
            with self.subTest(package=name):
                entries = [p for p in packages if p["name"] == name]
                self.assertEqual(len(entries), 1)
                entry = entries[0]
                self.assertNotIn("checksum", entry)
                self.assertEqual((entry["version"], entry["source"]), pin)
        for name, dependency in (("gw2-re", "godot"), ("gw2-rebuild", "godot"),
                                 ("godot-bindings", "gdextension-api")):
            entry, = (p for p in packages if p["name"] == name)
            self.assertIn(dependency, entry["dependencies"])

    def test_cargo_offline_blocks_rustup_before_the_host_probe(self):
        for windows, host in ((True, "x86_64-pc-windows-msvc"), (False, "x86_64-unknown-linux-gnu")):
            library = "gw2_rebuild.dll" if windows else "libgw2_rebuild.so"
            output = self.tmp / "target" / host / "release" / library
            output.parent.mkdir(parents=True)
            output.touch()
            info = f"host: {host}\nrelease: 1.99.0"
            for offline in (False, True):
                expected = "0" if offline else "1"

                def probe(command, *, env, **kwargs):
                    self.assertEqual(command, ["rustc", "-vV"])
                    self.assertEqual(env["RUSTUP_AUTO_INSTALL"], expected)
                    return info

                with self.subTest(host=host, offline=offline), \
                        patch.dict(os.environ, clear=True, RUSTUP_AUTO_INSTALL="1",
                                   GW2_RUST="direct", GW2_GITHUB="direct"), \
                        patch.multiple(toolchain, WINDOWS=windows, WORK=self.tmp), \
                        patch.object(sys, "platform", "win32" if windows else "linux"), \
                        patch.object(toolchain.shutil, "which", return_value="rustup"), \
                        patch.object(subprocess, "check_output", side_effect=probe) as rustc, \
                        patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
                    self.assertEqual(toolchain.compile_library(offline, portable=False), output)
                    rustc.assert_called_once()
                    self.assertEqual(run.call_args.args[0][:2], ["cargo", "build"])
                    self.assertEqual("--offline" in run.call_args.args[0], offline)
                    self.assertEqual(run.call_args.kwargs["env"]["RUSTUP_AUTO_INSTALL"], expected)
                    self.assertEqual(os.environ["RUSTUP_AUTO_INSTALL"], "1")

    def test_cargo_portable_modes_keep_user_configuration(self):
        root, home = self.tmp / "player", self.tmp / "home"
        work, cargo = root / ".gw2-build", home / ".cargo"
        dll = work / "target" / toolchain.TRIPLE / "release" / "gw2_rebuild.dll"
        dll.parent.mkdir(parents=True)
        dll.touch()
        cargo.mkdir(parents=True)
        original = {home / ".gitconfig": b"[core]\n", cargo / "config.toml": b"[net]\nretry = 2\n"}
        for path, content in original.items():
            path.write_bytes(content)
        for name in ("Cargo.toml", "Cargo.lock"):
            (root / name).write_bytes((toolchain.ROOT / name).read_bytes())

        env = {"PATH": "", "HOME": str(home), "USERPROFILE": str(home), "CARGO_HOME": str(cargo),
               "GW2_RUST": "direct"}
        for mode in ("direct", "proxy"):
            for offline in (False, True):
                with self.subTest(mode=mode, offline=offline), \
                        patch.dict(os.environ, env, GW2_GITHUB=mode, clear=True), \
                        patch.multiple(toolchain, ROOT=root, WORK=work, WINDOWS=True), \
                        patch.object(toolchain, "install_rust", return_value=work / "bin"), \
                        patch.object(subprocess, "run") as run, patch.object(subprocess, "Popen") as popen:
                    run.return_value.returncode = 0
                    self.assertEqual(toolchain.compile_library(offline, portable=True), dll)
                    popen.assert_not_called()
                    run.assert_called_once()
                    command, = run.call_args.args
                    self.assertEqual(command[:2], [work / "bin/cargo.exe", "build"])
                    self.assertEqual(command.count("--config"), int(mode == "proxy"))
                    self.assertEqual(toolchain.CARGO_PROXY in command, mode == "proxy")
                    self.assertEqual("--offline" in command, offline)
                    self.assertIn("--locked", command)
                    self.assertIn("--manifest-path", command)
                    self.assertFalse(list(work.glob("player-*")))
                    child = run.call_args.kwargs["env"]
                    self.assertEqual(child["CARGO_HOME"], str(cargo))
                    self.assertNotIn("CARGO_NET_GIT_FETCH_WITH_CLI", child)
                    self.assertEqual(dict(os.environ), {**env, "GW2_GITHUB": mode})
                    self.assertEqual({p: p.read_bytes() for p in home.rglob("*") if p.is_file()}, original)
                    self.assertFalse((root / ".cargo").exists())

    def test_private_compiler_selection_and_source_flags(self):
        root = self.tmp / "project"
        work = root / ".gw2-build"
        tools = work / "tools" / "private" / "bin"
        triple = toolchain.TRIPLE
        linker = tools.parent / "lib" / "rustlib" / triple / "bin" / "rust-lld.exe"
        dll = work / "target" / triple / "release" / "gw2_rebuild.dll"
        dll.parent.mkdir(parents=True)
        for name in ("Cargo.toml", "Cargo.lock"):
            (root / name).write_bytes((toolchain.ROOT / name).read_bytes())
        env = {"PATH": "", "CARGO_BUILD_JOBS": "2", "GW2_RUST": "direct", "GW2_GITHUB": "proxy"}
        for explicit, local, complete, private in (
            (True, triple, True, True),
            (False, None, False, True),
            (False, triple, False, True),
            (False, triple, True, False),
        ):
            with self.subTest(explicit=explicit, host=local, tools=complete), \
                    patch.dict(os.environ, env, clear=True), \
                    patch.multiple(toolchain, ROOT=root, WORK=work, WINDOWS=True), \
                    patch.object(toolchain, "local_rust", return_value=local), \
                    patch.object(toolchain.shutil, "which", return_value="ok" if complete else None), \
                    patch.object(toolchain, "install_rust", return_value=tools) as install, \
                    patch.object(subprocess, "run") as run:
                dll.write_bytes(b"release")
                run.return_value.returncode = 0
                self.assertEqual(toolchain.compile_library(True, explicit), dll)
                command, = run.call_args.args
                self.assertEqual(install.called, private)
                if private:
                    self.assertEqual(command[:2], [tools / "cargo.exe", "rustc"])
                    self.assertEqual(run.call_args.kwargs["env"]["CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER"],
                                     str(linker))
                    self.assertEqual(command[command.index("--"):],
                                     ["--", "--cfg", "gw2_portable_mingw", "-Clink-self-contained=yes"])
                    for token in ("--offline", "--locked", "--manifest-path", toolchain.CARGO_PROXY):
                        self.assertLess(command.index(token), command.index("--"))
                else:
                    self.assertEqual(command[:2], ["cargo", "build"])
                    self.assertNotIn("gw2_portable_mingw", command)
            self.assertNotIn("CARGO_HOME", env)

    def test_cargo_home_follows_the_cargo_working_directory(self):
        root, caller = self.tmp / "project", self.tmp / "caller"
        for base in (root, caller):
            (base / "cache").mkdir(parents=True)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(caller)
        env = {"CARGO_HOME": "cache"}
        with patch.object(toolchain, "ROOT", root):
            self.assertTrue(toolchain.default_mingw_link(env))
            config = caller / "cache" / "config.toml"
            config.touch()
            self.assertTrue(toolchain.default_mingw_link(env))
            self.assertFalse(toolchain.default_mingw_link({"CARGO_HOME": str(config.parent)}))
            config.rename(root / "cache" / "config.toml")
            self.assertFalse(toolchain.default_mingw_link(env))
            self.assertTrue(toolchain.default_mingw_link({"CARGO_HOME": str(config.parent)}))
            self.assertEqual(env["CARGO_HOME"], "cache")

    def test_ambiguous_cargo_home_keeps_the_adapter(self):
        for env in ({}, {"CARGO_HOME": ""}):
            self.assertFalse(toolchain.default_mingw_link(env))
        with patch.object(toolchain, "Path", PureWindowsPath):
            self.assertFalse(toolchain.default_mingw_link({"CARGO_HOME": "Z:cache"}))

    def test_private_math_stays_off_with_local_overrides(self):
        root = self.tmp / "parent" / "project"
        home = self.tmp / "cargo-home"
        env = {"CARGO_HOME": str(home), "CARGO_BUILD_JOBS": "2"}
        with patch.object(toolchain, "ROOT", root):
            self.assertTrue(toolchain.default_mingw_link(env))
            for key in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER",
                        "CARGO_BUILD_RUSTC", "CARGO_PROFILE_RELEASE_LTO", "CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER",
                        "LIBRARY_PATH", "LIB", "libpath", "ldflags"):
                with self.subTest(key=key):
                    self.assertFalse(toolchain.default_mingw_link({**env, key: "test"}))
            for base in (home, root / ".cargo", root.parent / ".cargo"):
                base.mkdir(parents=True)
                for name in ("config", "config.toml"):
                    path = base / name
                    path.write_text("[build]\n", encoding="utf-8")
                    self.assertFalse(toolchain.default_mingw_link(env))
                    path.unlink()
                    self.assertTrue(toolchain.default_mingw_link(env))

    def test_private_math_retries_keep_rustc_options_on_final_crate(self):
        with patch.dict(os.environ, GW2_GITHUB="direct", GW2_RUST="auto"), \
                patch.object(toolchain, "WINDOWS", True), \
                patch.object(toolchain, "cargo_attempt", side_effect=[(101, "registry"), (0, None)]) as attempt, \
                patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 101, stderr="")) as run:
            self.assertEqual(toolchain.run_cargo("cargo", toolchain.TRIPLE, {}, False, portable_mingw=True), 0)
            self.assertTrue(run.call_count)
            for call in run.call_args_list:
                command = call.args[0]
                self.assertEqual(command[1], "tree")
                self.assertNotIn("gw2_portable_mingw", command)
            self.assertEqual(attempt.call_count, 2)
            for call in attempt.call_args_list:
                command = call.args[0]
                self.assertEqual(command[1], "rustc")
                self.assertEqual(command[command.index("--"):],
                                 ["--", "--cfg", "gw2_portable_mingw", "-Clink-self-contained=yes"])
            for target, video in [(toolchain.TRIPLE, True), ("x86_64-pc-windows-msvc", False)]:
                with self.assertRaises(ValueError):
                    toolchain.run_cargo("cargo", target, {}, True, video, portable_mingw=True)

    def git_replacements(self, command):
        """Read the actual Git source declarations passed to Cargo."""
        import tomllib
        configs = {}
        for i, flag in enumerate(command):
            if flag != "--config":
                continue
            setting = command[i + 1]
            text = setting.read_text(encoding="utf-8") if setting == toolchain.CARGO_PROXY else setting
            for name, values in tomllib.loads(text)["source"].items():
                configs.setdefault(name, {}).update(values)
        git = {name: values for name, values in configs.items() if "git" in values}
        seen, replacements = set(), {}
        for name, direct in git.items():
            if "replace-with" not in direct:
                continue
            proxy = direct["replace-with"]
            kind, = set(direct) - {"git", "replace-with"}
            self.assertIn(kind, ("rev", "branch"))
            source = direct["git"] + "?" + kind + "=" + direct[kind]
            rev = git[proxy]["rev"]
            if kind == "rev":
                self.assertEqual(rev, direct[kind])
            self.assertEqual(git[proxy], {"git": toolchain.GITHUB_PROXY + direct["git"], "rev": rev})
            self.assertNotIn(source, replacements)
            replacements[source] = rev
            seen.update((name, proxy))
        self.assertEqual(seen, git.keys())
        return replacements

    def test_cargo_proxy_matches_all_locked_repositories(self):
        import tomllib
        lock = tomllib.loads((toolchain.ROOT / "Cargo.lock").read_text(encoding="utf-8"))
        sources = {}
        for package in lock["package"]:
            source = package.get("source", "")
            if source.startswith("git+"):
                key, commit = source[4:].split("#")
                self.assertRegex(commit, "^[0-9a-f]{40}$")
                self.assertEqual(sources.setdefault(key, commit), commit)
        self.assertCountEqual(sources.keys(), toolchain.GIT_SOURCES)
        for mask in range(1 << len(sources)):
            expected = {s: v for i, (s, v) in enumerate(sources.items()) if mask & (1 << i)}
            with self.subTest(mask=mask):
                flags = toolchain.cargo_sources("direct", set(expected))
                self.assertEqual(self.git_replacements(flags), expected)

    def test_cargo_mixed_git_caches_are_usable_offline(self):
        sources = toolchain.GIT_SOURCES
        for mask in range(1 << len(sources)):
            cached = {s for i, s in enumerate(sources) if mask & (1 << i)}
            probes = []

            def invoke(command, **kwargs):
                self.assertIn("--offline", command)
                self.assertIn("--locked", command)
                selected = self.git_replacements(command).keys()
                if command[1] == "build":
                    self.assertEqual(selected, cached)
                    return subprocess.CompletedProcess(command, 0)
                self.assertEqual(command[1], "tree")
                self.assertNotIn(selected, probes)
                probes.append(selected)
                for source in sources:
                    if (source in cached) != (source in selected):
                        message = f"  unable to update {source}"
                        return subprocess.CompletedProcess(command, 101, stderr=message)
                return subprocess.CompletedProcess(command, 0)

            with self.subTest(mask=mask), patch.dict(os.environ, GW2_GITHUB="auto", GW2_RUST="direct"), \
                    patch.object(subprocess, "run", side_effect=invoke) as run, patch.object(subprocess, "Popen") as popen:
                self.assertEqual(toolchain.run_cargo("cargo", "host", {}, True), 0)
                self.assertEqual(run.call_args.args[0][1], "build")
                self.assertLessEqual(len(probes), len(sources) + 1)
                popen.assert_not_called()

    def test_cargo_retries_only_the_pinned_git_failure(self):
        locked = self.git_replacements(["--config", toolchain.CARGO_PROXY])
        errors = [f"  unable to update {s}#{locked[s][:8]}" for s in toolchain.GIT_SOURCES]
        for message in (*errors, f"unable to update {toolchain.GIT_SOURCES[-1]}#ffffffff",
                        "unable to update https://github.com/godot-rust/gdext?rev=other",
                        "unable to update https://github.com/godot-rust/godot4-prebuilt?branch=other",
                        "failed to download reqwest", "could not compile gw2-rebuild"):
            with self.subTest(message=message), patch.dict(os.environ, GW2_GITHUB="auto", GW2_RUST="direct"), \
                    patch.object(toolchain.subprocess, "run") as run, \
                    patch.object(toolchain.subprocess, "Popen") as popen, redirect_stderr(StringIO()):
                run.return_value.returncode = 1  # No complete offline cache.
                proc = popen.return_value.__enter__.return_value
                proc.stderr = [message]
                proc.returncode = 101
                result = toolchain.run_cargo("cargo", "host", {}, False)
                self.assertEqual(result, 101)
                self.assertEqual([c.args[0][1] for c in run.call_args_list], ["tree", "tree"])
                expected = [set()]
                if message in errors:
                    expected.append({toolchain.GIT_SOURCES[errors.index(message)]})
                self.assertEqual([set(self.git_replacements(c.args[0])) for c in popen.call_args_list], expected)

    def test_cargo_accumulates_missing_git_repositories(self):
        sources = toolchain.GIT_SOURCES
        with patch.dict(os.environ, GW2_GITHUB="auto", GW2_RUST="direct"), \
                patch.object(subprocess, "run") as run, patch.object(subprocess, "Popen") as popen, \
                redirect_stderr(StringIO()):
            run.side_effect = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0 if cmd[1] == "build" else 101)
            popen.return_value.__enter__.side_effect = [
                MagicMock(stderr=[f"  unable to update {s}"], returncode=101) for s in sources]
            self.assertEqual(toolchain.run_cargo("cargo", "host", {}, False), 0)
            steps = [c.args[0] for c in popen.call_args_list] + [run.call_args.args[0]]
            self.assertEqual([set(self.git_replacements(cmd)) for cmd in steps],
                             [set(sources[:n]) for n in range(len(sources) + 1)])
            self.assertIn(toolchain.CARGO_PROXY, steps[-1])

    def test_cargo_cached_proxy_and_explicit_modes(self):
        for mode in ("auto", "direct", "proxy"):
            with self.subTest(mode=mode), patch.dict(os.environ, GW2_GITHUB=mode, GW2_RUST="direct"), \
                    patch.object(toolchain.subprocess, "run") as run:
                run.return_value.returncode = 0
                self.assertEqual(toolchain.run_cargo("cargo", "host", {}, True), 0)
                commands = [call.args[0] for call in run.call_args_list]
                self.assertEqual([c[1] for c in commands], ["tree", "build"] if mode == "auto" else ["build"])
                for cmd in commands:
                    self.assertIn("--locked", cmd)
                    self.assertIn("--offline", cmd)
                    self.assertEqual(toolchain.CARGO_PROXY in cmd, mode != "direct")

    def test_cargo_switches_only_the_failed_source_in_either_order(self):
        git = "unable to update " + toolchain.GIT_SOURCES[-1]
        index = "unable to update registry `crates-io`"
        crate = "failed to download from `https://static.crates.io/crates/foo/1/download`"
        for first, second in ((git, index), (crate, git)):
            with self.subTest(first=first), patch.dict(os.environ, GW2_GITHUB="auto", GW2_RUST="auto"), \
                    patch.object(toolchain.subprocess, "run") as run, \
                    patch.object(toolchain.subprocess, "Popen") as popen, redirect_stderr(StringIO()):
                run.return_value.returncode = 1
                popen.return_value.__enter__.side_effect = [
                    MagicMock(stderr=[first], returncode=101),
                    MagicMock(stderr=[second], returncode=101),
                    MagicMock(stderr=[], returncode=0),
                ]
                env = {"CARGO_NET_RETRY": "2"}
                self.assertEqual(toolchain.run_cargo("cargo", "host", env, False, True), 0)
                self.assertEqual(env, {"CARGO_NET_RETRY": "2"})
                steps = [call.args[0] for call in popen.call_args_list]
                self.assertEqual(len(steps), 3)
                self.assertNotIn("--config", steps[0])
                self.assertEqual(bool(self.git_replacements(steps[1])), first == git)
                self.assertEqual(any("sparse+" in str(v) for v in steps[1]), first != git)
                self.assertEqual(set(self.git_replacements(steps[2])), {toolchain.GIT_SOURCES[-1]})
                self.assertIn('source.crates-io.replace-with="gw2-rsproxy"', steps[2])
                self.assertIn('source.gw2-rsproxy.registry="sparse+https://rsproxy.cn/index/"',
                              steps[2])
                for call in popen.call_args_list:
                    self.assertEqual(call.kwargs["env"]["CARGO_NET_RETRY"], "2")
                    self.assertEqual(call.kwargs["env"]["CARGO_HTTP_TIMEOUT"], "15")
                    self.assertIn("--locked", call.args[0])
                    self.assertIn("player-build,video-codecs", call.args[0])

    def test_cargo_reuses_existing_mirror_alias_offline(self):
        for key, first, second, user in (
            ("rsproxy", "gw2-rsproxy", "rsproxy", "rsproxy"),
            ("sjtu", "mirror", "gw2-sjtu", "mirror"),
        ):
            message = (f"error: source `{first}` defines source registry `{second}`, "
                       f"but that source is already defined by `{second}`\n")
            with self.subTest(key=key), patch.dict(os.environ, GW2_GITHUB="direct", GW2_RUST=key), \
                    patch.object(toolchain.subprocess, "run") as run:
                run.side_effect = [MagicMock(returncode=101, stderr=message),
                                   MagicMock(returncode=0), MagicMock(returncode=0)]
                self.assertEqual(toolchain.run_cargo("cargo", "host", {}, True), 0)
                checks = [c.args[0] for c in run.call_args_list]
                self.assertEqual([cmd[1] for cmd in checks], ["tree", "tree", "build"])
                for cmd in checks[1:]:
                    self.assertIn("--offline", cmd)
                    self.assertIn("--locked", cmd)
                    self.assertIn(f'source.crates-io.replace-with="{user}"', cmd)
                    self.assertFalse(any(".registry=" in str(item) for item in cmd))
            self.assertIsNone(toolchain.configured_registry(message, "direct"))
            self.assertIsNone(toolchain.configured_registry(message, "ustc"))
            self.assertIsNone(toolchain.configured_registry(message.replace(user, 'a"b'), key))

    def test_cargo_reuses_alias_after_other_sources_fail(self):
        conflict = ("error: source `gw2-rsproxy` defines source registry `rsproxy`, "
                    "but that source is already defined by `rsproxy`")

        def probe(cmd, **kwargs):
            self.assertEqual(cmd[1], "tree")
            self.assertIn("--offline", cmd)
            duplicated = any("source.gw2-rsproxy.registry=" in str(v) for v in cmd)
            return MagicMock(returncode=101, stderr=conflict if duplicated else "")

        with patch.dict(os.environ, GW2_RUST="auto", GW2_GITHUB="auto"), \
                patch.object(toolchain.subprocess, "run", side_effect=probe), \
                patch.object(toolchain.subprocess, "Popen") as popen, redirect_stderr(StringIO()):
            git = toolchain.GIT_SOURCES[0]
            popen.return_value.__enter__.side_effect = [
                MagicMock(stderr=["unable to update " + git], returncode=101),
                MagicMock(stderr=["download of config.json failed"], returncode=101),
                MagicMock(stderr=["failed to query replaced source registry `crates-io`"], returncode=101),
                MagicMock(stderr=[], returncode=0),
            ]
            self.assertEqual(toolchain.run_cargo("cargo", "host", {}, False), 0)
            builds = [c.args[0] for c in popen.call_args_list]
            self.assertEqual(len(builds), 4)
            self.assertIn('source.crates-io.replace-with="rsproxy"', builds[2])
            self.assertIn('source.crates-io.replace-with="gw2-ustc"', builds[3])
            for command in builds[1:]:
                self.assertEqual(set(self.git_replacements(command)), {git})
                self.assertIn("--locked", command)
                self.assertFalse(any("source.gw2-rsproxy.registry=" in str(v) for v in command))

    def test_cargo_uses_cached_mirror_and_git_proxy_offline(self):
        def cached(command, **kwargs):
            self.assertIn("--locked", command)
            self.assertIn("--offline", command)
            self.assertIn("player-build", command)
            found = (toolchain.CARGO_PROXY in command and
                     'source.gw2-ustc.registry="sparse+https://mirrors.ustc.edu.cn/crates.io-index/"' in command)
            return subprocess.CompletedProcess(command, 0 if found else 1)

        with patch.dict(os.environ, GW2_RUST="auto", GW2_GITHUB="auto"), \
                patch.object(toolchain.subprocess, "run", side_effect=cached) as run, \
                patch.object(toolchain.subprocess, "Popen") as popen:
            self.assertEqual(toolchain.run_cargo("cargo", "host", {}, True), 0)
            popen.assert_not_called()
            self.assertEqual(run.call_args.args[0][1], "build")

    def test_cargo_mirror_mode_has_no_origin_and_stops_at_last_mirror(self):
        with patch.dict(os.environ, GW2_RUST="mirror", GW2_GITHUB="direct"), \
                patch.object(toolchain.subprocess, "run") as run, \
                patch.object(toolchain.subprocess, "Popen") as popen, redirect_stderr(StringIO()):
            run.return_value.returncode = 1
            popen.return_value.__enter__.return_value = MagicMock(
                stderr=["download of config.json failed"], returncode=101)
            self.assertEqual(toolchain.run_cargo("cargo", "host", {}, False), 1)
            builds = [call.args[0] for call in popen.call_args_list] + [run.call_args.args[0]]
            self.assertEqual(len(builds), 3)
            for cmd, mirror in zip(builds, ("rsproxy", "ustc", "sjtu")):
                self.assertIn(f'source.crates-io.replace-with="gw2-{mirror}"', cmd)
                self.assertNotIn(toolchain.CARGO_PROXY, cmd)

    def test_cargo_does_not_retry_compilation_or_checksum_errors(self):
        for lines in (["warning: download of config.json failed", "error: could not compile foo"],
                      ["unable to update registry `crates-io`", "checksum for `foo` changed"],
                      ["error: failed to run custom build command for `foo`"]):
            with self.subTest(lines=lines), patch.dict(os.environ, GW2_RUST="auto", GW2_GITHUB="auto"), \
                    patch.object(toolchain.subprocess, "run") as run, \
                    patch.object(toolchain.subprocess, "Popen") as popen, redirect_stderr(StringIO()):
                run.return_value.returncode = 1
                popen.return_value.__enter__.return_value = MagicMock(stderr=lines, returncode=101)
                self.assertEqual(toolchain.run_cargo("cargo", "host", {}, False), 101)
                self.assertEqual(popen.call_count, 1)
                self.assertTrue(all(c.args[0][1] == "tree" for c in run.call_args_list))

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

    def test_stage_texture_remaps(self):
        stage = self.tmp / "client-stage"
        build.stage_views(build.ROOT / "client", stage)
        manifest = (build.ROOT / "rsc/MANIFEST.tsv").read_text(encoding="utf-8")
        files = {line.split("\t", 1)[0] for line in manifest.splitlines()[1:]}
        expected = {name for name in files if name.endswith(".svg.import") and not name.startswith("addons/")}
        self.assertEqual(len(expected), 142)
        self.assertEqual({p.relative_to(stage).as_posix() for p in stage.rglob("*.svg.import")}, expected)
        for name in sorted(expected):
            asset = name.removesuffix(".svg.import") + ".ctex"
            content = (stage / name).read_text(encoding="utf-8").splitlines()
            self.assertIn('type="CompressedTexture2D"', content, name)
            self.assertEqual([line for line in content if line.startswith("path=")],
                             [f'path="res://assets/{asset}"'], name)
        self.assertFalse(list(stage.rglob("*.ctex")) or list(stage.rglob("*.svg")))

    def test_scene_referencing_a_missing_desktop_view(self):
        source = self.tmp / "client"
        (source / "src/views").mkdir(parents=True)
        (source / "tools").mkdir()
        for file in ("project.godot", "gw2rebuild.gdextension", "gw2rebuild.gdextension.uid",
                     "tools/recovered_ad_holder_stub.gd", "Ad_holder.gd"):
            (source / file).touch()
        # Deleting both the source and alias leaves the two file lists equal.
        (source / "name_label.tscn").write_text(
            '[ext_resource type="Script" path="res://missing.gd" id="1"]\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "missing desktop script.*missing.gd"):
            build.stage_views(source, self.tmp / "client-stage")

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
        font = "button_font.tres.remap"
        (source / font).write_bytes((build.ROOT / "client" / font).read_bytes())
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
        marker.write_text("asset-pack-v1\n")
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
        (self.tmp / build.MARKER).write_text("2.0.60\n")
        extra = ["--server-port", "65535"]
        with patch.object(build, "CLIENT", self.tmp), patch.object(build, "WINDOWS", False), \
                patch.object(build, "verify_client", return_value=None), patch.object(build, "godot_path", return_value=("godot", None)), \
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

    def test_incomplete_import_prevents_smoke_even_on_exit_zero(self):
        def run(args, stdout, **kwargs):
            self.assertIn("--import", args)
            stdout.write(result)
            if result != b"Editor started\n":
                editor_outputs(args[3])
            if result == b"Partial":
                (args[3] / ".godot/imported/pop.mp3-1234.mp3str").unlink()
            return subprocess.CompletedProcess(args, 0)

        with patch.object(build, "WORK", self.tmp), patch.object(subprocess, "run", run):
            result = b"Editor started\n"
            editor_outputs(self.tmp)
            with self.assertRaisesRegex(ValueError, "fresh Godot import"):
                build.check_engine("godot", self.tmp)
            for result in (b"", b"  \r\n", b"\x1b[0m\r\n", b"GW2_CLIENT_READY\n"):
                with self.subTest(result=result), self.assertRaisesRegex(ValueError, "Godot import"):
                    check_staged_client(self.tmp)
            result = b"Editor started\n"
            with self.assertRaisesRegex(ValueError, "import registration"):
                check_staged_client(self.tmp)
            result = b"Partial"
            with self.assertRaisesRegex(ValueError, "audio import"):
                check_staged_client(self.tmp)

    def test_smoke_requires_marker_and_no_errors_even_on_exit_zero(self):
        def run(args, stdout, **kwargs):
            if "--script" in args:
                stdout.write(result)
            else:
                editor_outputs(args[3])
                stdout.write(b"Editor import complete\n")
            return build.subprocess.CompletedProcess(args, 0)

        with patch.object(build, "WORK", self.tmp), patch.object(build.subprocess, "run", run):
            for result in (b"", b"NOT_GW2_CLIENT_READY\n", b"GW2_CLIENT_READY_BUT_FAILED\n",
                           b"ERROR: missing texture\nGW2_CLIENT_READY\n",
                           b"GW2_CLIENT_READY\n  handle_crash: fatal\n",
                           b"GW2_CLIENT_READY\nfatal runtime error: aborting\n",
                           b"GW2_CLIENT_READY\nFATAL: engine aborted\n",
                           b"GW2_CLIENT_READY\nterminate called after throwing\n",
                           b"GW2_CLIENT_READY\nStack overflow\n",
                           b"GW2_CLIENT_READY\n\x1b[31mERROR\x1b[0m: failed\n",
                           b"GW2_CLIENT_READY\n" * 2,
                           b"GW2_CLIENT_READY\nthread 'worker' panicked at src/example.rs:1:1\n",
                           b"GW2_CLIENT_READY\nCrashHandlerException: Program crashed with signal 11\n"):
                with self.assertRaisesRegex(ValueError, "smoke"):
                    check_staged_client(self.tmp)
            for result in (b"GW2_CLIENT_READY\n", b"\x1b[0mGW2_CLIENT_READY\x1b[0m\r\n"):
                check_staged_client(self.tmp)


class MacPlayer(TempCase):
    """Use a local ZIP and mock every external command, including macOS ditto."""

    def setUp(self):
        super().setUp()
        self.tmp = self.tmp.resolve()
        self.work = self.tmp / ".gw2-build"
        self.client = self.work / "client"
        suffix, _ = toolchain.GODOT_BUILDS["darwin"]
        self.name = f"Godot_v{toolchain.GODOT}-stable_{suffix}"
        self.assertEqual(self.name, "Godot_v4.7.2-stable_macos.universal")
        for change in (
            patch.object(sys, "platform", "darwin"),
            patch.dict(os.environ, GODOT="", GW2_RUST="direct", GW2_GITHUB="direct", RUSTC="rustc"),
            patch.multiple(build, CLIENT=self.client, WORK=self.work, WINDOWS=False),
            patch.multiple(toolchain, ENGINE=self.name, CACHE=self.tmp, WORK=self.work,
                           ROOT=self.tmp, TOOLS=self.work / "tools", WINDOWS=False),
            patch.object(toolchain, "urlopen", side_effect=AssertionError("unexpected download")),
        ):
            change.start()
            self.addCleanup(change.stop)

    def test_offline_bundle_install_and_reuse(self):
        package = self.tmp / (self.name + ".zip")
        binary = "Godot.app/Contents/MacOS/Godot"
        engine = toolchain.TOOLS / self.name / binary

        def unpack(command, check):
            self.assertEqual(command[:4], ["/usr/bin/ditto", "-x", "-k", package])
            self.assertTrue(check)
            with ZipFile(package) as archive:
                archive.extractall(command[4])

        with patch.object(subprocess, "run", side_effect=unpack) as ditto, \
                patch.object(subprocess, "check_output", return_value=b"4.7.2.stable.official") as version:
            package.write_bytes(b"invalid")
            with self.assertRaisesRegex(ValueError, "离线缓存"):
                toolchain.godot_path(None, True)
            ditto.assert_not_called()
            for complete in (False, True):
                with ZipFile(package, "w") as archive:
                    archive.writestr(binary, b"mock")
                    if complete:
                        archive.writestr("Godot.app/Contents/Info.plist", b"plist")
                        archive.writestr("Godot.app/Contents/Resources/icon.icns", b"icon")
                with patch.object(toolchain, "ENGINE_SHA", hashlib.sha512(package.read_bytes()).hexdigest()):
                    if not complete:
                        with self.assertRaisesRegex(ValueError, "Godot.app"):
                            toolchain.godot_path(None, True)
                        self.assertFalse(engine.exists())
                        continue
                    self.assertEqual(toolchain.godot_path(None, True), (engine, engine))
            package.unlink()
            self.assertEqual(toolchain.godot_path(None, True), (engine, engine))
            self.assertEqual(ditto.call_count, 2)
            version.assert_called_with([engine, "--headless", "--version"], timeout=60)
        self.assertEqual((engine.parents[1] / "Resources/icon.icns").read_bytes(), b"icon")
        if os.name != "nt":
            self.assertTrue(engine.stat().st_mode & 0o111)

    def test_require_stable_native_toolchain(self):
        for machine, host, release in (
            ("arm64", "x86_64-apple-darwin", "1.99.0"),
            ("x86_64", "aarch64-apple-darwin", "1.99.0"),
            ("x86_64", "x86_64-apple-darwin-extra", "1.99.0"),
            ("arm64", "aarch64-apple-darwin", "1.93.0"),
            ("arm64", "aarch64-apple-darwin", "1.99.0-nightly"),
        ):
            info = f"host: {host}\nrelease: {release}\n"
            with self.subTest(machine=machine, host=host, release=release), \
                    patch.object(build.platform, "machine", return_value=machine), \
                    patch.object(toolchain.shutil, "which", return_value="tool"), \
                    patch.object(subprocess, "check_output", return_value=info), \
                    self.assertRaisesRegex(ValueError, "macOS.*stable"):
                toolchain.compile_library(True, False)
        with patch.object(build.platform, "machine", return_value="i386"), \
                redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            build.main(["--build-only"])

    def test_build_only_with_app_or_executable_without_re(self):
        app = self.tmp / "Godot 4.7.2.app"
        engine = app / "Contents/MacOS/Godot"
        engine.parent.mkdir(parents=True)
        engine.touch()
        game = self.tmp / "Graphwar.app"
        game.mkdir()
        (self.tmp / "Cargo.toml").write_text(
            '[workspace]\nmembers=[".", "re"]\ndefault-members=[".", "re"]\n[package]\n'
        )
        (self.tmp / "Cargo.lock").touch()

        def run(command, **kwargs):
            if command[0] == "cargo":
                self.assertIn("--offline", command)
                self.assertIn("--manifest-path", command)
                self.assertEqual(kwargs["env"]["RUSTUP_AUTO_INSTALL"], "0")
                self.assertEqual(command[command.index("--target") + 1], host)
                out = self.work / "target" / host / "release/libgw2_rebuild.dylib"
                out.parent.mkdir(parents=True)
                out.write_bytes(image)
            else:
                self.assertEqual(command[:3], [engine, "--headless", "--path"])
                self.assertTrue(Path(kwargs["env"]["HOME"]).is_relative_to(self.work))
                if "--script" in command:
                    kwargs["stdout"].write(b"GW2_CLIENT_READY\n")
                else:
                    self.assertIn("--import", command)
                    editor_outputs(command[3])
                    kwargs["stdout"].write("导入完成\r\n".encode("utf-8"))
            return subprocess.CompletedProcess(command, 0)

        for machine, host, supplied in (
            ("arm64", "aarch64-apple-darwin", app),
            ("x86_64", "x86_64-apple-darwin", engine),
        ):
            image = host.encode() + b"\0Video export requires a build with video-codecs"
            info = f"host: {host}\nrelease: 1.94.0\n"
            with self.subTest(machine=machine), patch.object(build.platform, "machine", return_value=machine), \
                    patch.object(build, "prepare_assets", side_effect=lambda _, out, **kw: sound_cache(out)) as assets, \
                    patch.object(build.os, "execv") as launch, \
                    patch.object(toolchain.shutil, "which", side_effect=lambda p: p), \
                    patch.object(subprocess, "check_output", side_effect=[b"4.7.2.stable.official", info]) as probe, \
                    patch.object(subprocess, "run", side_effect=run) as commands:
                self.assertEqual(build.main([str(game), "--godot", str(supplied), "--offline", "--build-only"]), 0)
                self.assertEqual(assets.call_args.args[0], game / "Contents/Resources/Graphwar.pck")
                self.assertEqual(probe.call_args.kwargs["env"]["RUSTUP_AUTO_INSTALL"], "0")
                self.assertEqual(commands.call_count, 3)
                self.assertEqual((self.client / "libgw2_rebuild.dylib").read_bytes(), image)
                launch.assert_not_called()


class MacPackage(TempCase):
    def setUp(self):
        super().setUp()
        self.archive = Path(os.getenv("GW2_TEST_MAC_ZIP", pck.ROOT / ".reference/macos/Graphwar_II_macos.zip"))
        if not self.archive.is_file() and "GW2_TEST_MAC_ZIP" not in os.environ:
            self.skipTest("set GW2_TEST_MAC_ZIP to check the 2.0.60 Mac package")

    def test_mac_graphics_audio_and_raw_output(self):
        out = self.tmp / "assets"
        tracked = self.tmp / "rsc/MANIFEST.tsv"
        tracked.parent.mkdir()
        tracked.write_bytes((pck.ROOT / "rsc/MANIFEST.tsv").read_bytes())
        with patch.object(pck, "ROOT", self.tmp):
            extract_assets.prepare_assets(self.archive, out, also_dump_rsc=True)
        assets.verify_client(out, strict_original=True)
        self.assertEqual(assets.sha(tracked.read_bytes()), pck.DESKTOP_MANIFEST)
        raw = tracked.parent / "macos/MANIFEST.tsv"
        self.assertEqual(assets.sha(raw.read_bytes()), pck.MACOS_MANIFEST)
        self.assertEqual(assets.sha((out / "MANIFEST.tsv").read_bytes()), assets.MACOS_GRAPHICS_SHA)
        self.assertEqual(assets.sha((out / "sounds/AUDIO_MANIFEST.tsv").read_bytes()), assets.SOUNDS[3])
        for file in (out / "button_font.res", out / "sounds/humm.wav", out / "MANIFEST.tsv"):
            with self.subTest(file=file.name):
                data = file.read_bytes()
                file.write_bytes(bytes([data[0] ^ 1]) + data[1:])
                with self.assertRaises(pck.PackError):
                    assets.verify_client(out, strict_original=True)
                file.write_bytes(data)

    def test_reject_mixed_desktop_packs(self):
        reference = pck.ROOT / ".reference/game/Graphwar.pck"
        if not reference.is_file():
            self.skipTest("requires the Linux 2.0.60 reference pack")
        desktop = {r[0]: r for r in assets.verified_pack(reference)}
        mac = {r[0]: r for r in assets.verified_pack(self.archive)}
        self.assertEqual(desktop.keys(), mac.keys())
        changed = [k for k in mac if pck.read_entry(mac[k]) != pck.read_entry(desktop[k])]
        self.assertEqual(len(changed), 63)
        for base, other in ((desktop, mac), (mac, desktop)):
            mixed = dict(base)
            mixed[changed[0]] = other[changed[0]]
            # Every entry has its original size, data and MD5.
            with patch.object(assets, "iter_pck", return_value=mixed.values()):
                with self.assertRaisesRegex(pck.PackError, "2.0.60"):
                    assets.verified_pack(self.archive)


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
