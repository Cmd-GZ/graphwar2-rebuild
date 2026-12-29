#!/usr/bin/env python3
"""Unit and end-to-end checks for GW2 Asset Pack v1 (re/tools/asset_pack.py)."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asset_pack
import build_client
import client_assets
import extract_assets
import pck_extract


def _make_pcm_wav(samples, rate=44100, channels=2, bits=16):
    if bits == 16:
        pcm = struct.pack(f"<{len(samples)}h", *samples)
    elif bits == 8:
        pcm = bytes(samples)
    elif bits == 24:
        buf = bytearray()
        for v in samples:
            if v < 0:
                v += 0x1000000
            buf.extend((v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF))
        pcm = bytes(buf)
    else:
        raise ValueError(bits)
    block_align = channels * (bits // 8)
    hdr = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE"
    hdr += b"fmt " + struct.pack("<IHHIIHH", 16, 1, channels, rate, rate * block_align, block_align, bits)
    hdr += b"data" + struct.pack("<I", len(pcm))
    return hdr + pcm


class AssetPackUnitTests(unittest.TestCase):
    def test_checked_mode_reports_the_verified_assets(self):
        for marker, expected, flags in (
            (None, "original\n", ["--strict-original"]),
            ({"mode": "placeholder"}, "placeholder\n", []),
            ({"mode": "custom"}, "custom\n", []),
        ):
            with patch.object(extract_assets, "verify_client", return_value=marker) as check, \
                    redirect_stdout(StringIO()) as out:
                args = ["--check", "--out", str(self.tmp), "--checked-mode", *flags]
                self.assertEqual(extract_assets.main(args), 0)
                check.assert_called_once_with(self.tmp, strict_original=bool(flags))
                self.assertEqual(out.getvalue(), expected)

    def test_import_errors_fail_even_if_a_product_exists_and_the_exit_code_is_zero(self):
        import subprocess

        def run(cmd, **kwargs):
            work = Path(cmd[cmd.index("--path") + 1])
            (work / "tex/icon.svg.import").write_text('path="res://icon.ctex"\n')
            (work / "icon.ctex").write_bytes(b"GST2")
            return subprocess.CompletedProcess(cmd, 0, result)

        with (patch.object(asset_pack, "discover_godot", return_value="fake"),
              patch.object(asset_pack.subprocess, "run", side_effect=run)):
            textures = {"icon": (".svg", b"<svg/>")}
            result = b"Editor import complete\n"
            self.assertEqual(asset_pack.compile_with_godot(None, textures, {}), ({"icon": b"GST2"}, {}))
            for result in (
                b"", b"\x1b[0m  \n", b"GW2_CLIENT_READY\n",
                b"\x1b[31mERROR\x1b[0m: late import failure\n" + b"progress\n" * 18,
            ):
                reason = "late import failure" if b"ERROR" in result else "Godot --import"
                with self.subTest(result=result), self.assertRaisesRegex(asset_pack.PackError, reason):
                    asset_pack.compile_with_godot(None, textures, {})

    def setUp(self):
        td = TemporaryDirectory(prefix="gw2-pack-test-")
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)

    def _stage(self, directory):
        def compile_stub(_engine, textures, fonts):
            return ({name: b"GST2" for name in textures}, {name: b"RSCC" for name in fonts})

        with patch.object(asset_pack, "compile_with_godot", compile_stub), \
                patch.object(asset_pack, "find_system_font", return_value=(".ttf", "test.ttf", b"font")):
            return asset_pack.stage_asset_pack(directory, fill_missing=True)

    def test_pack_output_preserves_existing_work_and_temp_files(self):
        archive = self.tmp / "source.zip"
        unrelated = self.tmp / "source.zip.tmp"
        unrelated.write_bytes(b"other")
        asset_pack.init_starter_pack(archive, empty=True)
        self.assertEqual(unrelated.read_bytes(), b"other")
        data = archive.read_bytes()
        with self.assertRaises(pck_extract.PackError):
            asset_pack.init_starter_pack(archive)
        self.assertEqual(archive.read_bytes(), data)

        pack = self.tmp / "starter"
        pack.mkdir()
        asset_pack.init_starter_pack(pack, empty=True)
        self.assertEqual(asset_pack.read_pack(pack).meta["license"], "Unspecified")
        (pack / "pack.json").write_bytes(b"work")
        with self.assertRaises(pck_extract.PackError):
            asset_pack.init_starter_pack(pack)
        self.assertEqual((pack / "pack.json").read_bytes(), b"work")
        with self.assertRaises(pck_extract.PackError):
            asset_pack.stage_asset_pack(pack, pack_source=pack, fill_missing=True)

    def test_directory_and_zip_member_limits(self):
        root = self.tmp / "pack"
        (root / "textures").mkdir(parents=True)
        (root / "textures/return.svg").write_bytes(b"<svg/>")
        archive = self.tmp / "pack.zip"
        with ZipFile(archive, "w") as z:
            z.write(root / "textures/return.svg", "textures/return.svg")
        for path in (archive, root):
            with self.subTest(path=path), patch.object(asset_pack, "MAX_FILE_BYTES", 5), \
                    self.assertRaises(pck_extract.PackError):
                asset_pack.read_pack(path)
        link = ZipInfo("textures/return.svg")
        link.external_attr = 0o120777 << 16
        for entry in ("/textures/return.svg", link):
            with ZipFile(archive, "w") as z:
                z.writestr(entry, b"<svg/>")
            with self.assertRaises(pck_extract.PackError):
                asset_pack.read_pack(archive)
        font = self.tmp / "test.gd"
        font.write_bytes(b"OTTO" + bytes(16))
        with self.assertRaises(pck_extract.PackError):
            asset_pack.init_starter_pack(self.tmp / "new", fallback_font=font)

    def test_staged_copy_checks_manifest_slots_and_metadata_before_writing(self):
        stage, copy = self.tmp / "stage", self.tmp / "copy"
        marker = self._stage(stage)
        meta = stage / asset_pack.STAGED_MARKER_NAME
        manifest = stage / "MANIFEST.tsv"
        original = manifest.read_bytes()
        (stage / "unused.gd").write_bytes(b"GST2")
        extra = f"source\tunused.gd\t4\t{client_assets.sha(b'GST2')}\n".encode()
        for row in (extra, original.splitlines(keepends=True)[1]):
            manifest.write_bytes(original + row)
            changed = dict(marker, graphics_manifest_sha256=client_assets.sha(original + row))
            meta.write_text(json.dumps(changed))
            with self.assertRaisesRegex(pck_extract.PackError, "槽位"):
                client_assets.verify_client(stage, copy_to=copy)
            self.assertFalse(copy.exists())
        manifest.write_bytes(original)
        for bad in ([], dict(marker, mode=None), dict(marker, counts={}),
                    dict(marker, counts=dict(marker["counts"], resources=True)),
                    dict(marker, settings_sha256="0" * 64)):
            meta.write_text(json.dumps(bad))
            with self.assertRaises(pck_extract.PackError):
                client_assets.verify_client(stage, copy_to=copy)
            self.assertFalse(copy.exists())
        meta.write_text(json.dumps(marker))
        client_assets.verify_client(stage, copy_to=copy)
        self.assertFalse((copy / "unused.gd").exists())

    def test_sound_directory_link_blocks_cleanup_read_and_copy(self):
        src, dst = self.tmp / "source", self.tmp / "dest"
        self._stage(src)
        dst.mkdir()
        (dst / "MANIFEST.tsv").write_bytes(b"original")
        outside = self.tmp / "other"
        outside.mkdir()
        (outside / "tear.mp3").write_bytes(b"keep")
        try:
            (dst / "sounds").symlink_to(outside, target_is_directory=True)
        except OSError as error:
            self.skipTest(f"symlinks unavailable: {error}")
        with self.assertRaises(pck_extract.PackError):
            self._stage(dst)
        with self.assertRaises(pck_extract.PackError):
            client_assets.verify_client(src, copy_to=dst)
        with self.assertRaises(pck_extract.PackError):
            asset_pack.read_pack(dst)
        self.assertEqual((dst / "MANIFEST.tsv").read_bytes(), b"original")
        self.assertEqual(list(outside.iterdir()), [outside / "tear.mp3"])
        self.assertEqual((outside / "tear.mp3").read_bytes(), b"keep")

    def test_cached_custom_build_keeps_its_mode_and_stages_sounds(self):
        work = self.tmp / "build"
        client = work / "client"
        self._stage(client / "assets")
        marker = client / build_client.MARKER
        marker.write_text("asset-pack-v1\n")
        lib = self.tmp / "stub.so"
        lib.write_bytes(b"Video export requires a build with video-codecs")
        with patch.dict(os.environ, {"GW2_PCK": ""}), \
                patch.multiple(build_client, WORK=work, CLIENT=client, WINDOWS=False), \
                patch.object(build_client.platform, "machine", return_value="x86_64"), \
                patch.object(build_client.sys, "platform", "linux"), \
                patch.object(build_client, "godot_path", return_value=("godot", "godot")), \
                patch.object(build_client, "compile_library", return_value=lib), \
                patch.object(build_client, "check_engine") as check, redirect_stdout(StringIO()):
            with self.assertRaisesRegex(ValueError, "video-codecs variant"):
                build_client.main(["--offline", "--build-only", "--video-codecs"])
            check.assert_not_called()
            self.assertEqual(marker.read_text(), "asset-pack-v1\n")
            self.assertEqual(build_client.main(["--offline", "--build-only"]), 0)
        self.assertEqual(marker.read_text(), "asset-pack-v1\nsounds-v1\n")
        client_assets.verify_sounds(client)
        self.assertEqual(client_assets.verify_client(client / "assets")["mode"], "placeholder")

    def test_humm_rejects_invalid_headers_and_excessive_resample(self):
        wrong_rate = bytearray(asset_pack.make_placeholder_humm_wav())
        struct.pack_into("<I", wrong_rate, 28, 0)
        for blob in (wrong_rate, _make_pcm_wav([0] * 2100, rate=1, channels=1)):
            with self.assertRaises(pck_extract.PackError):
                asset_pack.normalize_humm_wav(blob, ".wav")
            sounds = self.tmp / "sounds"
            sounds.mkdir(exist_ok=True)
            (sounds / "humm.wav").write_bytes(blob)
            self.assertFalse(asset_pack.validate_pack(self.tmp, partial=True)["ok"])

    def test_check_does_not_silently_ignore_a_pack(self):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            extract_assets.main(["--check", "--pack", str(self.tmp)])
        self.assertEqual(error.exception.code, 2)

    def test_slot_catalog_matches_tracked_client_imports(self):
        client = pck_extract.ROOT / "client"
        tracked_svg = {
            p.relative_to(client).as_posix().removesuffix(".svg.import")
            for p in client.rglob("*.svg.import")
            if "assets" not in p.parts and ".godot" not in p.parts
        }
        self.assertEqual(set(asset_pack.TEXTURE_SLOTS.keys()), tracked_svg)
        self.assertEqual(len(asset_pack.TEXTURE_SLOTS), 142)
        self.assertEqual(len(asset_pack.REQUIRED_TEXTURE_SLOTS), 140)
        self.assertEqual(asset_pack.REQUIRED_FONT_SLOTS, {"ComicRelief-Bold", "EraserRegular"})
        self.assertEqual(
            asset_pack.REQUIRED_AUDIO_SLOTS,
            {"explosion", "squash", "spark", "pop", "unpop", "humm"},
        )

    def test_init_starter_pack_and_validate(self):
        pack_dir = self.tmp / "starter"
        counts = asset_pack.init_starter_pack(pack_dir)
        self.assertEqual(counts["textures"], 140)
        self.assertEqual(counts["fonts"], 0)
        self.assertEqual(counts["sounds"], 6)
        report = asset_pack.validate_pack(pack_dir)
        self.assertFalse(report["ok"])
        self.assertEqual(report["missing"]["textures"], [])
        self.assertEqual(report["missing"]["sounds"], [])
        self.assertEqual(report["missing"]["fonts"], ["ComicRelief-Bold", "EraserRegular"])

        # ZIP variant with single top-level wrapper folder
        zip_path = self.tmp / "wrapped.zip"
        with ZipFile(zip_path, "w") as zf:
            for p in pack_dir.rglob("*"):
                if p.is_file():
                    zf.write(p, "my-wrapper/" + p.relative_to(pack_dir).as_posix())
        self.assertTrue(asset_pack.is_asset_pack_source(zip_path))
        partial = asset_pack.validate_pack(zip_path, partial=True)
        self.assertTrue(partial["ok"], partial["errors"])
        self.assertEqual(partial["counts"]["textures"], 140)

    def test_is_asset_pack_source_distinguishes_original_pck_zip(self):
        orig_zip = self.tmp / "orig.zip"
        with ZipFile(orig_zip, "w") as zf:
            zf.writestr("Graphwar II/Graphwar.pck", b"GDPC")
        self.assertFalse(asset_pack.is_asset_pack_source(orig_zip))

        pack_zip = self.tmp / "custom.zip"
        with ZipFile(pack_zip, "w") as zf:
            zf.writestr("pack/textures/return.svg", b"<svg/>")
        self.assertTrue(asset_pack.is_asset_pack_source(pack_zip))

    def test_reject_duplicate_stems_and_traversal_and_bad_magic(self):
        dup = self.tmp / "dup"
        (dup / "textures").mkdir(parents=True)
        (dup / "textures/return.svg").write_bytes(b"<svg/>")
        (dup / "textures/return.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
        with self.assertRaisesRegex(pck_extract.PackError, "多个文件"):
            asset_pack.read_pack(dup)

        bad_zip = self.tmp / "evil.zip"
        with ZipFile(bad_zip, "w") as zf:
            zf.writestr("../escape.svg", b"<svg/>")
        with self.assertRaises(pck_extract.PackError):
            asset_pack.read_pack(bad_zip)

        bad_png = self.tmp / "bad_png"
        (bad_png / "textures").mkdir(parents=True)
        (bad_png / "textures/return.png").write_bytes(b"not a png at all")
        rep = asset_pack.validate_pack(bad_png, partial=True)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("PNG" in e for e in rep["errors"]))

    def test_normalize_humm_wav_resamples_stereo_and_24bit_pcm(self):
        # 44.1 kHz stereo 16-bit PCM WAV -> 16 kHz mono 16-bit PCM WAV (pure stdlib)
        stereo = [1000, -1000, 2000, 2000] * 2205
        wav_44k = _make_pcm_wav(stereo, rate=44100, channels=2, bits=16)
        out = asset_pack.normalize_humm_wav(wav_44k, ".wav")
        asset_pack.validate_humm_wav(out)
        fmt_tag, ch, rate, bits, pcm = asset_pack.parse_wav_chunks(out)
        self.assertEqual((fmt_tag, ch, rate, bits), (1, 1, 16000, 16))
        self.assertGreater(len(pcm), 1000)

        # 24-bit mono 32 kHz PCM WAV -> 16 kHz mono 16-bit PCM WAV
        wav_24 = _make_pcm_wav([100000, -100000] * 800, rate=32000, channels=1, bits=24)
        out24 = asset_pack.normalize_humm_wav(wav_24, ".wav")
        asset_pack.validate_humm_wav(out24)

    def test_build_client_cli_accepts_new_pack_flags(self):
        with patch.object(build_client, "build", return_value="godot") as mk, \
                patch.object(build_client, "WINDOWS", False), \
                patch.object(build_client.platform, "machine", return_value="x86_64"), \
                patch.object(build_client.sys, "platform", "linux"):
            rc = build_client.main(["--pack", str(self.tmp), "--fill-missing", "--build-only"])
            self.assertEqual(rc, 0)
            args = mk.call_args.args[0]
            self.assertEqual(args.pack, self.tmp)
            self.assertTrue(args.fill_missing)

    def test_explicit_relative_godot_cannot_select_its_path_namesake(self):
        here = self.tmp / "godot"
        other = self.tmp / "bin" / "godot"
        other.parent.mkdir()
        here.touch()
        other.touch()
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.tmp)
        good = b"4.7.2.stable.local"
        bad = b"4.8.0.stable.other"

        # subprocess would search PATH for a bare "godot", even for an
        # original argument of "./godot". These two binaries disagree.
        for from_env in (True, False):
            for local, namesake in ((bad, good), (good, bad)):
                def version(cmd, **kwargs):
                    return local if cmd[0] == str(here.resolve()) else namesake

                with self.subTest(env=from_env, local=local), \
                        patch.dict(os.environ, GODOT="./godot" if from_env else "godot"), \
                        patch("shutil.which", side_effect=lambda name: str(other) if name == "godot" else name), \
                        patch("subprocess.check_output", side_effect=version) as check:
                    explicit = None if from_env else "./godot"
                    if local == good:
                        self.assertEqual(asset_pack.discover_godot(explicit), str(here.resolve()))
                    else:
                        with self.assertRaisesRegex(pck_extract.PackError, r"4\.8\.0\.stable"):
                            asset_pack.discover_godot(explicit)
                    self.assertEqual(check.call_count, 1)
                    self.assertEqual(check.call_args.args[0][0], str(here.resolve()))

    def test_empty_godot_argument_cannot_use_environment_or_cache(self):
        other = self.tmp / "other"
        other.touch()
        for override in ("", str(other)):
            with self.subTest(env=override), patch.dict(os.environ, GODOT=override), \
                    patch("client_toolchain.download") as download, patch("subprocess.check_output") as version:
                with self.assertRaisesRegex(pck_extract.PackError, "--godot"):
                    asset_pack.discover_godot("")
                with self.assertRaisesRegex(ValueError, "--godot"):
                    build_client.godot_path("", True)
                download.assert_not_called()
                version.assert_not_called()

    def test_godot_path_argument_is_already_local(self):
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.tmp)
        local = Path("./godot")
        local.touch()
        other = self.tmp / "other"
        other.touch()
        with patch("shutil.which", return_value=str(other)) as which, \
                patch("subprocess.check_output", return_value=b"4.7.2.stable.local"):
            self.assertEqual(asset_pack.discover_godot(local), str(local.resolve()))
            self.assertEqual(build_client.godot_path(local, True)[0], local.resolve())
            which.assert_not_called()

    def test_mac_bundle_link_need_not_share_its_target_suffix(self):
        bundle = self.tmp / "Godot.app"
        binary = self.tmp / "store/Contents/MacOS/Godot"
        binary.parent.mkdir(parents=True)
        binary.touch()
        try:
            bundle.symlink_to(binary.parents[2], target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        with patch("sys.platform", "darwin"), patch("subprocess.check_output", return_value=b"4.7.2.stable.local"):
            self.assertEqual(asset_pack.discover_godot(str(bundle)), str(binary.resolve()))
            self.assertEqual(build_client.godot_path(bundle, True)[0], binary.resolve())

    def test_godot_command_bundle_and_cached_macos_app(self):
        folder = "Godot_v4.7.2-stable_macos.universal"
        bundle = self.tmp / ".gw2-build/tools" / folder / "Godot.app"
        binary = bundle / "Contents/MacOS/Godot"
        binary.parent.mkdir(parents=True)
        binary.touch()
        with patch.object(asset_pack, "ROOT", self.tmp), patch("client_toolchain.ENGINE", folder), \
                patch.dict(os.environ, GODOT=""), patch("sys.platform", "darwin"), \
                patch("client_toolchain.WINDOWS", False), \
                patch("shutil.which", side_effect=lambda cmd: str(binary) if cmd == "godot4" else None), \
                patch("subprocess.check_output", return_value=b"4.7.2.stable.local") as check:
            for explicit in ("godot4", bundle, None):
                self.assertEqual(Path(asset_pack.discover_godot(explicit)).resolve(), binary.resolve())
                self.assertEqual(Path(check.call_args.args[0][0]).resolve(), binary.resolve())

    def test_windows_toolchain_and_pack_share_the_reference_exe(self):
        exe = "Godot_v4.7.2-stable_win64.exe"
        reference = self.tmp / ".reference/godot" / exe
        reference.parent.mkdir(parents=True)
        reference.touch()
        other = self.tmp / "godot.exe"
        other.touch()
        with (
            patch.object(asset_pack, "ROOT", self.tmp),
            patch("client_toolchain.ROOT", self.tmp),
            patch("client_toolchain.WINDOWS", True),
            patch("client_toolchain.ENGINE", exe),
            patch.dict(os.environ, GODOT=""),
            patch("shutil.which", return_value=str(other)),
            patch("subprocess.check_output", return_value=b"4.7.2.stable.local"),
        ):
            self.assertEqual(Path(asset_pack.discover_godot()), reference)
            self.assertEqual(build_client.godot_path(None, True, work=self.tmp)[0], reference)

    def test_missing_explicit_exe_cannot_use_a_second_extension(self):
        name = self.tmp / "missing.exe"
        alternate = name.with_suffix(".exe.exe")
        alternate.touch()
        with (
            patch("client_toolchain.WINDOWS", True),
            patch("shutil.which", return_value=str(alternate)) as which,
            patch("subprocess.check_output") as version,
        ):
            with self.assertRaisesRegex(pck_extract.PackError, "missing.exe"):
                asset_pack.discover_godot(str(name))
            with self.assertRaisesRegex(ValueError, "missing.exe"):
                build_client.godot_path(str(name), True)
            which.assert_not_called()
            version.assert_not_called()

    def test_godot_explicit_startup_failure_does_not_fall_back(self):
        path = self.tmp / "unusable"
        path.touch()
        for error in (OSError("not executable"), subprocess.TimeoutExpired("godot", 20)):
            with self.subTest(error=error), patch("subprocess.check_output", side_effect=error) as check:
                with self.assertRaisesRegex(pck_extract.PackError, "unusable"):
                    asset_pack.discover_godot(path)
                self.assertEqual(check.call_count, 1)

    def test_discover_godot_rejects_explicit_mismatch_and_reports_skipped_versions(self):
        wrong = self.tmp / "godot-4.8"
        wrong.touch()
        cached_root = self.tmp / "repo"
        cached_bin = cached_root / ".gw2-build/tools/Godot_v4.7.2-stable_linux.x86_64/Godot_v4.7.2-stable_linux.x86_64"
        cached_bin.parent.mkdir(parents=True)
        cached_bin.touch()

        def fake_version(cmd, **_kwargs):
            return b"4.7.2.stable.official\n" if Path(cmd[0]) == cached_bin else b"4.8.stable.arch_linux\n"

        with patch.object(asset_pack, "ROOT", cached_root), \
                patch("client_toolchain.ENGINE", "Godot_v4.7.2-stable_linux.x86_64"), \
                patch("subprocess.check_output", side_effect=fake_version):
            # Explicit --godot or GODOT env with an incompatible version must fail instead of falling back.
            with patch.dict(os.environ, GODOT=""), \
                    self.assertRaisesRegex(pck_extract.PackError, r"4\.8\.stable\.arch_linux"):
                asset_pack.discover_godot(wrong)
            with patch.dict(os.environ, GODOT=str(wrong)), \
                    self.assertRaisesRegex(pck_extract.PackError, r"4\.8\.stable\.arch_linux"):
                asset_pack.discover_godot()
            with patch.dict(os.environ, GODOT=""), \
                    self.assertRaisesRegex(pck_extract.PackError, "找不到指定的 Godot 4.7"):
                asset_pack.discover_godot(self.tmp / "nonexistent-godot")

        # Auto-discovery with only an incompatible PATH binary reports the skipped version.
        empty_root = self.tmp / "empty-repo"
        empty_root.mkdir()
        with patch.object(asset_pack, "ROOT", empty_root), \
                patch("client_toolchain.ENGINE", "Godot_v4.7.2-stable_linux.x86_64"), \
                patch.dict(os.environ, GODOT=""), \
                patch("shutil.which", side_effect=lambda n: str(wrong) if n == "godot" else None), \
                patch("subprocess.check_output", return_value=b"4.8.stable.arch_linux\n"), \
                self.assertRaisesRegex(pck_extract.PackError, r"4\.8\.stable\.arch_linux"):
            asset_pack.discover_godot()


class AssetPackIntegrationTests(unittest.TestCase):
    def setUp(self):
        td = TemporaryDirectory(prefix="gw2-pack-int-")
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        try:
            self.godot = asset_pack.discover_godot()
        except pck_extract.PackError:
            self.godot = None
        self.pck = Path(pck_extract.DEFAULT_PCK)

    def test_fill_missing_standalone_stages_and_verifies(self):
        if not self.godot:
            self.skipTest("Godot 4.7 not found locally")
        out = self.tmp / "placeholder-assets"
        marker = asset_pack.stage_asset_pack(out, fill_missing=True, godot=self.godot)
        self.assertEqual(marker["mode"], "placeholder")
        self.assertEqual(marker["counts"]["textures"], 142)
        self.assertEqual(marker["counts"]["fonts"], 2)
        self.assertEqual(marker["counts"]["sounds"], 6)
        self.assertEqual(marker["counts"]["placeholders"], 148)  # 140 req tex + 2 req fonts + 6 req sounds

        # verify_client accepts custom pack by default, rejects under strict_original=True
        copy_dir = self.tmp / "copy"
        self.assertIsNotNone(client_assets.verify_client(out, copy_to=copy_dir))
        self.assertIsNotNone(client_assets.verify_client(copy_dir))
        with self.assertRaises(pck_extract.PackError):
            client_assets.verify_client(out, strict_original=True)

        # Tampering with a staged texture or ASSET_PACK.json must fail verification
        tex = copy_dir / "basic_soldier.ctex"
        orig = tex.read_bytes()
        tex.write_bytes(b"!" + orig[1:])
        with self.assertRaises(pck_extract.PackError):
            client_assets.verify_client(copy_dir)
        tex.write_bytes(orig)

    def test_export_original_pack_round_trip_and_overlay(self):
        if not self.godot or not self.pck.is_file():
            self.skipTest("Requires local Godot 4.7 and original Graphwar.pck")

        # 1) Full export (default: includes 142 textures, 5 fonts, 10 sounds)
        exported_zip = self.tmp / "ref-full.zip"
        meta = asset_pack.export_original_as_pack(self.pck, exported_zip, required_only=False)
        self.assertEqual(meta["counts"], {"textures": 142, "fonts": 5, "sounds": 10})
        rep = asset_pack.validate_pack(exported_zip)
        self.assertTrue(rep["ok"], rep["errors"])

        # 2) Required-only export (140 textures, 2 fonts, 6 sounds)
        exported_min = self.tmp / "ref-min"
        meta_min = asset_pack.export_original_as_pack(self.pck, exported_min, required_only=True)
        self.assertEqual(meta_min["counts"], {"textures": 140, "fonts": 2, "sounds": 6})
        rep_min = asset_pack.validate_pack(exported_min)
        self.assertTrue(rep_min["ok"], rep_min["errors"])

        # 3) Round-trip Route B build from exported required-only pack
        staged_b = self.tmp / "staged-b"
        marker_b = asset_pack.stage_asset_pack(staged_b, pack_source=exported_min, godot=self.godot)
        self.assertEqual(marker_b["mode"], "custom")
        self.assertEqual(marker_b["counts"]["placeholders"], 0)
        self.assertIsNotNone(client_assets.verify_client(staged_b))

        # 4) Overlay test: override 1 skin + 1 sound on top of original PCK
        ov = self.tmp / "my-overlay"
        (ov / "textures/skins").mkdir(parents=True)
        (ov / "sounds").mkdir(parents=True)
        (ov / "textures/skins/red.svg").write_bytes(asset_pack.make_placeholder_svg("skins/red"))
        (ov / "sounds/pop.mp3").write_bytes(asset_pack.make_placeholder_mp3())
        staged_ov = self.tmp / "staged-ov"
        marker_ov = asset_pack.stage_asset_pack(
            staged_ov, pck_source=self.pck, overlays=[ov], godot=self.godot
        )
        self.assertEqual(marker_ov["mode"], "overlay")
        self.assertEqual((staged_ov / "sounds/pop.mp3").read_bytes(), asset_pack.make_placeholder_mp3())
        # Verify an untouched texture kept exact original passthrough bytes
        orig_staged = self.tmp / "orig-staged"
        extract_assets.prepare_assets(self.pck, orig_staged)
        self.assertEqual(
            (staged_ov / "skins/blue.ctex").read_bytes(),
            (orig_staged / "skins/blue.ctex").read_bytes(),
        )
        self.assertNotEqual(
            (staged_ov / "skins/red.ctex").read_bytes(),
            (orig_staged / "skins/red.ctex").read_bytes(),
        )

        # 5) Switching a directory back from Route B to Route A clears stale ASSET_PACK.json
        extract_assets.prepare_assets(self.pck, staged_ov)
        self.assertFalse((staged_ov / asset_pack.STAGED_MARKER_NAME).exists())
        self.assertIsNone(client_assets.verify_client(staged_ov, strict_original=True))


if __name__ == "__main__":
    unittest.main()
