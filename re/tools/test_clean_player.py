"""Check the clean-source entry, workspace selection and published outputs."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asset_pack
import clean_player as clean
import client_toolchain as tools


class CleanPlayer(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="干净源码 & ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / ".gw2-build"

    def test_use_real_manifest_for_both_cargo_steps_and_clean_on_exit(self):
        manifest = (tools.ROOT / "Cargo.toml").read_bytes()
        lock = (tools.ROOT / "Cargo.lock").read_bytes()
        (self.root / "Cargo.toml").write_bytes(manifest)
        (self.root / "Cargo.lock").write_bytes(lock)
        for name in (
            "src/lib.rs",
            "compat/math/mod.rs",
            "compat/runtime/linux_signals.rs",
        ):
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(name)
        calls = []

        def run(cmd, **kwargs):
            calls.append(cmd[1])
            path = Path(cmd[cmd.index("--manifest-path") + 1])
            self.assertEqual(path.parent.parent, self.work)
            self.assertEqual(kwargs["cwd"], self.root)
            self.assertIn("--locked", cmd)
            self.assertIn("--offline", cmd)
            self.assertEqual(cmd[cmd.index("--features") + 1], features)
            self.assertEqual(
                path.read_text().split("[package]")[0].strip(), "[workspace]"
            )
            self.assertEqual(
                path.read_text().split("[package]")[1],
                manifest.decode().split("[package]")[1],
            )
            self.assertEqual((path.parent / "Cargo.lock").read_bytes(), lock)
            self.assertFalse((path.parent / "re").exists())
            self.assertEqual(
                (path.parent / "compat/math/mod.rs").read_text(), "compat/math/mod.rs"
            )
            self.assertEqual((path.parent / "src/lib.rs").read_text(), "src/lib.rs")
            if cmd[1] == "tree":
                self.manifest = path
            else:
                self.assertEqual(self.manifest, path)
            return subprocess.CompletedProcess(cmd, result if cmd[1] == "build" else 0)

        with (
            patch.object(tools, "ROOT", self.root),
            patch.object(tools, "WORK", self.work),
            patch.object(tools.subprocess, "run", side_effect=run),
            patch.dict(os.environ, GW2_GITHUB="auto", GW2_RUST="auto"),
        ):
            for video, result in [(False, 0), (True, 101)]:
                features = "player-build,video-codecs" if video else "player-build"
                self.assertEqual(
                    tools.run_cargo("cargo", "host", {}, True, video), result
                )
                self.assertFalse(self.manifest.parent.exists())
        self.assertEqual(calls, ["tree", "build"] * 2)
        self.assertEqual((self.root / "Cargo.toml").read_bytes(), manifest)
        self.assertEqual((self.root / "Cargo.lock").read_bytes(), lock)

    def test_preserve_package_and_reject_unrecognized_workspace_settings(self):
        header = "[workspace]\n default-members= ['.', 're',] # check\nmembers = [\n \".\", \"re\"]\n"
        package = '[package]\nname = "gw2-rebuild"\n'
        standalone = "[workspace]\n\n" + package
        self.assertEqual(tools.player_manifest(header + package), standalone)
        self.assertEqual(tools.player_manifest(standalone), standalone)
        for invalid in (
            header + 'resolver = "2"\n',
            header.replace("re'", "other'"),
            header.replace("default-members", "members"),
            header.replace("workspace", "other"),
        ):
            with self.assertRaises(ValueError):
                tools.player_manifest(invalid + package)

    def test_original_and_current_entry(self):
        for folder in (tools.ROOT / "re/tools", tools.ROOT / "build_support"):
            script = str(folder / "extract_assets.py")
            cmd = [script] if os.name != "nt" else [sys.executable, script]
            subprocess.run(
                [*cmd, "--help"], check=True, capture_output=True, cwd=self.root
            )

    def test_custom_resource_tools_reuse_the_downloaded_engine(self):
        for name in (
            "Godot_v4.7.2-stable_win64.exe",
            "Godot_v4.7.2-stable_linux.x86_64",
        ):
            engine = self.work / "tools" / name / name
            engine.parent.mkdir(parents=True)
            engine.touch()
            with (
                patch.object(tools, "ENGINE", name),
                patch.object(asset_pack, "ROOT", self.root),
                patch.dict(os.environ, GODOT=""),
                patch("shutil.which", return_value=None),
                patch("subprocess.check_output", return_value=b"4.7.2.stable.official"),
            ):
                self.assertEqual(asset_pack.discover_godot(), str(engine))

    def test_reject_dirty_inputs(self):
        for name in clean.INPUTS:
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            if name in ("client", "src", "build_support", "compat"):
                path.mkdir()
            else:
                path.touch()
        clean.check_tree(self.root)
        for name in (
            "re",
            ".gw2-build",
            ".reference",
            "target",
            "client/assets",
            "client/gw2_rebuild.dll",
        ):
            path = self.root / name
            path.touch()
            with self.assertRaisesRegex(ValueError, "unexpected input"):
                clean.check_tree(self.root)
            path.unlink()

    def test_installed_library_and_smoke_are_required_even_with_valid_dep_info(self):
        client = self.work / "client"
        client.mkdir(parents=True)
        (client / ".gw2-ready").write_text("2.0.60\n")
        name = "libgw2_rebuild.so"
        lib = self.work / "target/host/release" / name
        lib.parent.mkdir(parents=True)
        lib.write_bytes(b"new")
        installed = client / name
        installed.write_bytes(b"new")
        info = lib.with_suffix(".d")
        inputs = ["src/" + p.name for p in (tools.ROOT / "src").glob("*.rs")]
        inputs += [
            "compat/runtime/linux_signals.rs",
            "compat/runtime/bot_workers.rs",
            "compat/math/mod.rs",
            "compat/math/elf_math.rs",
        ]
        stage = self.work.resolve() / "player-fresh"
        paths = [str(stage / p).replace(" ", "\\ ") for p in inputs]
        info.write_text("library: " + " ".join(paths), encoding="utf-8")
        smoke = self.work / "smoke.log"
        smoke.write_text("GW2_CLIENT_READY\n")
        with redirect_stdout(StringIO()):
            counts = clean.verify_build(self.root, windows=False, video=True)
        self.assertEqual(counts, {"src": 83, "compat": 4, "re": 0})
        foreign = info.read_bytes().replace(b".gw2-build", b"external")
        for path, bad in [
            (info, b""),
            (info, foreign),
            (info, info.read_bytes() + b" re/test.rs"),
            (smoke, b"no GW2_CLIENT_READY"),
            (installed, b"old"),
        ]:
            data = path.read_bytes()
            path.write_bytes(bad)
            with self.assertRaises(ValueError):
                clean.verify_build(self.root, windows=False, video=True)
            path.write_bytes(data)


if __name__ == "__main__":
    unittest.main()
