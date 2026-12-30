"""Check the clean-source entry, workspace selection and published outputs."""

from contextlib import redirect_stdout
from io import StringIO
import json
import hashlib
from pathlib import Path
import os
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clean_player as clean
import asset_pack
import build_client
import client_assets
import client_toolchain as tools


PLAIN = b"Video export requires a build with video-codecs"
TRACK = b"\xffGraphwar Clip\x80"


class CleanPlayer(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="干净源码 & ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / ".gw2-build"

    def make_sounds(self, client):
        cache = client / "assets/sounds"
        cache.mkdir(parents=True, exist_ok=True)
        root = client.parents[1]
        build_client.stage_views(tools.ROOT / "client", client)
        source = root / "client"
        for folder, pattern in (("scenes", "*.tscn"), ("scenes", "*.tres"), ("src/views", "*.gd")):
            for path in (tools.ROOT / "client" / folder).rglob(pattern):
                target = source / path.relative_to(tools.ROOT / "client")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(path.read_bytes())
        for pattern in ("*.remap", "*.ttf.import", "**/*.svg.import"):
            for path in (tools.ROOT / "client").glob(pattern):
                target = source / path.relative_to(tools.ROOT / "client")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(path.read_bytes())
        for name in ("name_label.tscn", "tools/recovered_ad_holder_stub.gd"):
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((tools.ROOT / "client" / name).read_bytes())
        for path in (client / "smoke.gd", root / "build_support/client_smoke.gd"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((tools.ROOT / "build_support/client_smoke.gd").read_bytes())
        imported = client / ".godot/imported"
        imported.mkdir(parents=True)
        (imported.parent / "extension_list.cfg").write_text("res://gw2rebuild.gdextension\n")
        (client.parent / "import.log").write_text("Editor import complete\n")
        for stem in asset_pack.REQUIRED_AUDIO_SLOTS:
            name = asset_pack.AUDIO_SLOTS[stem]["staged"]
            if not (cache / name).exists():
                (cache / name).write_bytes(name.encode())
        client_assets.stage_sounds(client)
        for sound in (client / "sounds").glob("*.mp3"):
            target = f"{sound.name}-1234.mp3str"
            (imported / target).write_bytes(b"RSRC")
            sound.with_suffix(".mp3.import").write_text(
                f'path="res://.godot/imported/{target}"\n'
                f'source_file="res://sounds/{sound.name}"\n'
            )

    def test_wrong_cache_path_duplicate_and_invalid_sound_imports(self):
        client = self.work / "client"
        self.make_sounds(client)
        clean.verify_imported_audio(client)
        cached = client / ".godot/imported/pop.mp3-1234.mp3str"
        meta = client / "sounds/pop.mp3.import"
        duplicate = cached.with_name("pop.mp3-4567.mp3str")
        duplicate.write_bytes(cached.read_bytes())
        with self.assertRaisesRegex(ValueError, "duplicate audio"):
            clean.verify_imported_audio(client)
        duplicate.unlink()
        for file, damaged in (
            (cached, b"junk"),
            (meta, meta.read_bytes().replace(b"res://sounds", b"res://assets/sounds")),
            (meta, meta.read_bytes().replace(b"-1234", b"-4567")),
        ):
            good = file.read_bytes()
            file.write_bytes(damaged)
            with self.assertRaisesRegex(ValueError, "audio"):
                clean.verify_imported_audio(client)
            file.write_bytes(good)
        cached.unlink()
        with self.assertRaisesRegex(ValueError, "audio"):
            clean.verify_imported_audio(client)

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

    def test_projected_cargo_uses_player_defaults_and_preserves_third_party_pins(self):
        import tomllib

        for name in ("Cargo.toml", "Cargo.lock"):
            text = (tools.ROOT / name).read_text(encoding="utf-8")
            (self.root / name).write_bytes(text.encode("utf-8"))
        manifest, lock = self.root / "Cargo.toml", self.root / "Cargo.lock"
        source = tomllib.loads(manifest.read_text(encoding="utf-8"))
        pins = tomllib.loads(lock.read_text(encoding="utf-8"))
        self.assertEqual(source["workspace"]["members"], [".", "re"])
        self.assertEqual(source["features"]["default"], ["video-codecs"])
        self.assertEqual(source["features"]["player-build"], ["gdext-bindings"])
        self.assertNotIn("standalone", source["features"])
        source["workspace"] = {}
        source["features"].update({
            "default": ["player-build"],
            "player-build": ["gdext-bindings", "standalone"],
            "standalone": [],
        })
        removed, = [p for p in pins["package"] if p["name"] == "gw2-re"]
        self.assertNotIn("source", removed)
        pins["package"].remove(removed)
        clean.project_cargo(self.root)
        self.assertEqual(tomllib.loads(manifest.read_text(encoding="utf-8")), source)
        self.assertEqual(tomllib.loads(lock.read_text(encoding="utf-8")), pins)
        with tools.cargo_workspace(self.root, self.work) as stage:
            self.assertIsNone(stage)
        self.assertFalse(self.work.exists())

        # Exercise Cargo itself even without a populated registry or any assets.
        (self.root / "src").mkdir()
        (self.root / "src/lib.rs").touch()
        frozen = lock.read_bytes()
        meta = json.loads(subprocess.check_output([
            "cargo", "metadata", "--offline", "--locked", "--no-deps", "--format-version", "1"
        ], cwd=self.root))
        package, = meta["packages"]
        self.assertEqual(package["name"], "gw2-rebuild")
        self.assertEqual(meta["workspace_members"], [package["id"]])
        self.assertEqual(package["features"], source["features"])
        self.assertEqual(lock.read_bytes(), frozen)

    def test_cargo_projection_rejects_ambiguous_inputs_before_writing(self):
        manifest, lock = self.root / "Cargo.toml", self.root / "Cargo.lock"
        source = (tools.ROOT / manifest.name).read_text(encoding="utf-8")
        pins = (tools.ROOT / lock.name).read_text(encoding="utf-8")
        for raw, raw_lock in (
            (source.replace('default = ["video-codecs"]', 'default = []'), pins),
            (source + '\nplayer-build = ["gdext-bindings"]\n', pins),
            (source, pins.replace('name = "gw2-re"', 'name = "other"')),
            (source, pins + '\n[[package]]\nname = "gw2-re"\n'),
            (source, pins.replace('name = "gw2-rebuild"', 'name = "other"')),
        ):
            manifest.write_bytes(raw.encode())
            lock.write_bytes(raw_lock.encode())
            with self.assertRaisesRegex(ValueError, "unexpected workspace"):
                clean.project_cargo(self.root)
            self.assertEqual(manifest.read_bytes(), raw.encode())
            self.assertEqual(lock.read_bytes(), raw_lock.encode())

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
            "client/sounds",
            "client/libgw2_rebuild.dylib",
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
        (client / ".gw2-ready").write_text("2.0.60\nsounds-v1\n")
        self.make_sounds(client)
        name = "libgw2_rebuild.so"
        lib = self.work / "target/x86_64-unknown-linux-gnu/release" / name
        lib.parent.mkdir(parents=True)
        header = bytearray(64)
        header[:6] = b"\x7fELF\x02\x01"
        struct.pack_into("<HH", header, 16, 3, 62)
        header.extend(TRACK)
        lib.write_bytes(header)
        installed = client / name
        installed.write_bytes(header)
        info = lib.with_suffix(".d")
        inputs = ["src/" + p.name for p in (tools.ROOT / "src").glob("*.rs")]
        inputs += [
            "compat/runtime/linux_signals.rs",
            "compat/runtime/bot_workers.rs",
            "compat/math/mod.rs",
            "compat/math/elf_math.rs",
        ]
        stage = self.root.resolve()
        for name in inputs:
            (stage / name).parent.mkdir(parents=True, exist_ok=True)
            (stage / name).touch()
        paths = [str(stage / p).replace(" ", "\\ ") for p in inputs]
        output = str(lib).replace(" ", "\\ ") + ": "
        info.write_text(output + " ".join(paths), encoding="utf-8")
        smoke = self.work / "smoke.log"
        smoke.write_text("GW2_CLIENT_READY\n")
        with redirect_stdout(StringIO()):
            counts = clean.verify_build(self.root, windows=False, video=True)
        self.assertEqual(counts, {"src": 83, "compat": 4, "re": 0})
        # A matching installed copy, dep-info and smoke log cannot prove
        # which of two release libraries actually occupies that filename.
        for marker in (PLAIN, PLAIN + TRACK, b"", b"[OpenH264] this = 0x%p"):
            changed = header[:64] + marker
            lib.write_bytes(changed)
            installed.write_bytes(changed)
            with self.assertRaisesRegex(ValueError, "video-codecs variant"):
                clean.verify_build(self.root, windows=False, video=True)
        lib.write_bytes(header)
        installed.write_bytes(header)
        with self.assertRaisesRegex(ValueError, "asset-pack-v1"):
            clean.verify_build(self.root, windows=False, video=True, placeholder=True)
        foreign = output + " ".join(str(stage.parent / "another" / p).replace(" ", "\\ ") for p in inputs)
        foreign = foreign.encode("utf-8")
        import_log = self.work / "import.log"
        import_log.unlink()
        with self.assertRaisesRegex(ValueError, "missing Godot import log"):
            clean.verify_build(self.root, windows=False, video=True)
        import_log.write_text("Editor import complete\n")
        for path, bad in [
            (import_log, b""),
            (import_log, b"GW2_CLIENT_READY\n"),
            (import_log, b"CrashHandlerException: Program crashed with signal 11\n"),
            (client / ".godot/extension_list.cfg", b"res://other.gdextension\n"),
            (info, b""),
            (info, foreign),
            (info, info.read_bytes() + b" re/test.rs"),
            (client / "smoke.gd", b'extends SceneTree\nfunc _initialize():\n\tprint("GW2_CLIENT_READY")\n'),
            (smoke, b"no GW2_CLIENT_READY"),
            (smoke, b"GW2_CLIENT_READY\nthread 'worker' panicked at src/example.rs:1:1\n"),
            (smoke, b"GW2_CLIENT_READY\nERROR: failed at exit\n"),
            (smoke, b"GW2_CLIENT_READY\n" * 2),
            (installed, b"old"),
            (lib, b"NOT-ELF"),
        ]:
            data = path.read_bytes()
            path.write_bytes(bad)
            with self.assertRaises(ValueError):
                clean.verify_build(self.root, windows=False, video=True)
            path.write_bytes(data)

    @staticmethod
    def placeholder_data(assets):
        def compile_stub(_engine, textures, fonts):
            return ({name: b"GST2" for name in textures}, {name: b"RSCC" for name in fonts})

        with patch.object(asset_pack, "compile_with_godot", compile_stub), patch.object(
            asset_pack, "find_system_font", return_value=(".ttf", "CIBoxes.ttf", b"font")
        ):
            return asset_pack.stage_asset_pack(assets, fill_missing=True)

    def test_synthetic_check_rejects_original_overlay_or_system_font(self):
        marker = self.placeholder_data(self.root)
        path = self.root / "ASSET_PACK.json"
        for key, value in (
            ("mode", "custom"),
            ("base", "original-2.0.60"),
            ("overlays", ["custom"]),
            ("fill_missing", False),
            ("counts", dict(marker["counts"], placeholders=147)),
        ):
            path.write_text(json.dumps({**marker, key: value}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "purely synthetic"):
                clean.verify_placeholders(self.root)
        path.write_text(json.dumps(marker), encoding="utf-8")
        clean.verify_placeholders(self.root)
        for filename, key, old, new in (
            ("MANIFEST.tsv", "graphics", b"CIBoxes", b"system"),
            ("MANIFEST.tsv", "graphics", b"placeholder:transparent", b"pack:other"),
            ("MANIFEST.tsv", "graphics", b"placeholder:system-font:CIBoxes.ttf (button_font)", b"pack:other"),
            ("sounds/AUDIO_MANIFEST.tsv", "audio", b"placeholder:silent-mp3", b"placeholder:svg"),
        ):
            manifest = self.root / filename
            original = manifest.read_bytes()
            changed = original.replace(old, new, 1)
            self.assertNotEqual(changed, original)
            manifest.write_bytes(changed)
            updates = {key + "_manifest_sha256": hashlib.sha256(changed).hexdigest()}
            path.write_text(json.dumps({**marker, **updates}), encoding="utf-8")
            self.assertEqual(client_assets.verify_client(self.root)["mode"], "placeholder")
            with self.assertRaisesRegex(ValueError, "generated CI"):
                clean.verify_placeholders(self.root)
            manifest.write_bytes(original)
        path.write_text(json.dumps(marker), encoding="utf-8")
        (self.root / "button_font.res").write_bytes(b"RSCC changed")
        with self.assertRaisesRegex(ValueError, "generated CI button font"):
            clean.verify_placeholders(self.root)

    def mac_build(self, root, arch="arm64", *, video=False, placeholder=False):
        work = root / ".gw2-build"
        client = work / "client"
        assets = client / "assets"
        assets.mkdir(parents=True)
        if placeholder:
            self.placeholder_data(assets)
        mode = "asset-pack-v1" if placeholder else "2.0.60"
        (client / ".gw2-ready").write_text(mode + "\nsounds-v1\n")
        self.make_sounds(client)
        (work / "smoke.log").write_text("GW2_CLIENT_READY\n")
        target, cpu = {
            "arm64": ("aarch64-apple-darwin", 0x0100000C),
            "x86_64": ("x86_64-apple-darwin", 0x01000007),
        }[arch]
        lib = work / "target" / target / "release/libgw2_rebuild.dylib"
        lib.parent.mkdir(parents=True)
        image = struct.pack("<4I", 0xFEEDFACF, cpu, 0, 6).ljust(64, b"\0")
        lib.write_bytes(image + (TRACK if video else PLAIN))
        (client / lib.name).write_bytes(lib.read_bytes())
        files = [
            "src/" + p.name
            for p in (tools.ROOT / "src").glob("*.rs")
            if video or p.name != "graphwar_video_writer.rs"
        ]
        files.append("compat/runtime/bot_workers.rs")
        stage = root.resolve()
        for name in set(files) | {"src/graphwar_video_writer.rs"}:
            (stage / name).parent.mkdir(parents=True, exist_ok=True)
            (stage / name).touch()
        paths = [str(stage / p).replace(" ", "\\ ") for p in files]
        lib.with_suffix(".d").write_text(
            str(lib).replace(" ", "\\ ") + ": " + " ".join(paths), encoding="utf-8"
        )
        return lib

    def test_mac_checks_use_isolated_homes_and_explicit_inputs(self):
        godot = self.root / "Godot"
        package = self.root / "Graphwar.pck"
        godot.touch()
        package.touch()
        private = self.root / "private"

        def export(root):
            root.mkdir()
            (root / "Cargo.toml").touch()
            (root / "Cargo.lock").touch()
            return "test"

        def run(cmd, *, cwd, env, check, stdout=None):
            self.assertTrue(check)
            self.assertFalse((cwd / "re").exists())
            for key in (
                "HOME",
                "CFFIXED_USER_HOME",
                "USERPROFILE",
                "XDG_DATA_HOME",
                "XDG_CACHE_HOME",
                "XDG_CONFIG_HOME",
                "APPDATA",
                "LOCALAPPDATA",
            ):
                self.assertTrue(Path(env[key]).is_relative_to(cwd.parent))
                self.assertTrue(Path(env[key]).is_dir())
            self.assertEqual(env["CFFIXED_USER_HOME"], env["HOME"])
            self.assertEqual(env["CARGO_NET_OFFLINE"], "true")
            self.assertEqual(env["CARGO_HOME"], str(private / "cargo-cache"))
            self.assertEqual(env["RUSTUP_HOME"], str(private / ".rustup"))
            for key in (
                "GW2_REFERENCE",
                "GW2_REPLAY_DIR",
                "CARGO_TARGET_DIR",
                "BASH_ENV",
            ):
                self.assertNotIn(key, env)
            self.assertEqual(env["GODOT"], str(godot.resolve()))
            if "--check" in cmd:
                self.assertEqual("--strict-original" in cmd, not placeholder)
                self.assertIn("--checked-mode", cmd)
                self.assertEqual(stdout, subprocess.PIPE)
                return subprocess.CompletedProcess(cmd, 0, receipt)
            self.assertIn("--build-only", cmd)
            self.assertIn("--offline", cmd)
            self.assertEqual("--video-codecs" in cmd, video)
            if placeholder:
                self.assertIn("--fill-missing", cmd)
                self.assertIn("--fallback-font", cmd)
                self.assertEqual(Path(env["GW2_PCK"]), cwd.parent / "disabled.pck")
                self.assertNotIn(str(package.resolve()), cmd)
            else:
                self.assertEqual(env["GW2_PCK"], str(package.resolve()))
                self.assertIn(str(package.resolve()), cmd)
                self.assertNotIn("--fill-missing", cmd)
            self.mac_build(cwd, arch, video=video, placeholder=placeholder)

        overrides = dict.fromkeys(
            (
                "HOME",
                "USERPROFILE",
                "CFFIXED_USER_HOME",
                "GW2_PCK",
                "GW2_REFERENCE",
                "GW2_REPLAY_DIR",
                "CARGO_TARGET_DIR",
                "GODOT",
                "BASH_ENV",
            ),
            str(private),
        )
        overrides.update(CARGO_HOME=str(private / "cargo-cache"), RUSTUP_HOME="")
        for arch in ("arm64", "x86_64"):
            for placeholder, video in ((True, False), (False, True)):
                with (
                    self.subTest(arch=arch, placeholder=placeholder),
                    patch.dict(os.environ, overrides),
                    patch.object(clean.player_smoke.sys, "platform", "darwin"),
                    patch.object(clean.player_smoke.platform, "machine", return_value=arch),
                    patch.object(clean, "export_player", side_effect=export),
                    patch.object(clean.player_smoke, "make_test_font") as font,
                    patch.object(clean.subprocess, "run", side_effect=run) as runner,
                    redirect_stdout(StringIO()) as output,
                ):
                    receipt = b"placeholder\r\n" if placeholder else b"original\n"
                    clean.check_player(None if placeholder else package, godot, video)
                    self.assertEqual(runner.call_count, 2)
                    self.assertEqual(font.call_count, int(placeholder))
                    self.assertIn(
                        f"'src': {82 + video}, 'compat': 1, 're': 0", output.getvalue()
                    )

                    wrong = b"original\n" if placeholder else b"placeholder\n"
                    for receipt in (receipt * 2, wrong, b""):
                        with self.assertRaisesRegex(ValueError, "asset check result"):
                            clean.check_player(None if placeholder else package, godot, video)

    def test_mac_rejects_wrong_architecture_and_foreign_inputs(self):
        lib = self.mac_build(self.root)
        installed = self.work / "client" / lib.name
        info = lib.with_suffix(".d")

        def verify():
            clean.verify_build(self.root, windows=False, macos=True, video=False)

        with self.assertRaisesRegex(ValueError, "expected smoke target"):
            clean.verify_build(
                self.root, windows=False, macos=True, video=False,
                expected_target="x86_64-apple-darwin",
            )
        with patch.object(clean.player_smoke.platform, "machine", return_value="x86_64"):
            with self.assertRaisesRegex(ValueError, "native macOS"):
                verify()
        with patch.object(clean.player_smoke.platform, "machine", return_value="arm64"):
            binary = lib.read_bytes()
            lib.write_bytes(binary[:64] + TRACK)
            installed.write_bytes(lib.read_bytes())
            with self.assertRaisesRegex(ValueError, "video-codecs variant"):
                verify()
            for bad in (
                binary[:8],
                binary[:4] + b"\x07" + binary[5:],
                binary[:12] + b"\x02" + binary[13:],
            ):
                lib.write_bytes(bad)
                installed.write_bytes(bad)
                with self.assertRaisesRegex(ValueError, "dylib|truncated"):
                    verify()
            lib.write_bytes(binary)
            with self.assertRaisesRegex(ValueError, "newly built"):
                verify()
            installed.write_bytes(binary)
            original = info.read_bytes()
            lhs, rhs = original.split(b": ", 1)
            for bad in (
                b"unrelated: " + rhs,
                lhs + b": " + rhs + b"\nunrelated: " + rhs,
                lhs + b": " + rhs.partition(b"lib.rs")[0] + b"lib.rs\nunrelated: " + rhs,
            ):
                info.write_bytes(bad)
                with self.assertRaisesRegex(ValueError, "dep-info"):
                    verify()
            for extra in (
                b" compat/math/mod.rs", b" compat/math/elf_math.rs", b" compat/math/windows_math.rs",
                b" compat/runtime/linux_signals.rs", b" re/scaffold/mod.rs",
            ):
                info.write_bytes(original + extra)
                with self.assertRaisesRegex(ValueError, "unexpected player-build"):
                    verify()
            info.write_bytes(original)
            (self.root / "re").mkdir()
            with self.assertRaisesRegex(ValueError, "research member"):
                verify()

    @unittest.skipIf(os.name == "nt", "requires POSIX symlinks")
    def test_mac_does_not_follow_build_links(self):
        lib = self.mac_build(self.root)
        with patch.object(clean.player_smoke.platform, "machine", return_value="arm64"):
            for path in (
                lib,
                lib.with_suffix(".d"),
                self.work / "client" / lib.name,
                self.work / "client/scenes",
                self.work / "client/scenes/main.tscn",
                lib.parent,
                lib.parent.parent,
                self.work / "target",
                self.work / "client",
                self.work,
            ):
                external = self.root / "private"
                path.rename(external)
                path.symlink_to(external)
                with self.assertRaisesRegex(ValueError, "unexpected build link"):
                    clean.verify_build(
                        self.root, windows=False, macos=True, video=False
                    )
                path.unlink()
                external.rename(path)


if __name__ == "__main__":
    unittest.main()
