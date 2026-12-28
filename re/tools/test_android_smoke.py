"""No SDK, signing keys or original resources are required for these controls."""

import os
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import android_cold_start as cold
import android_smoke as smoke
from check_player_build_isolation import EXPECTED_PLAYER_EXPORTS, REQUIRED_COMPAT_LINUX
from test_android_player import VIDEO_DEPS, ndk, seed_tree
from test_check_android_apk import apk


class ColdStartTests(unittest.TestCase):
    line = "01-01 00:00:00.000  123  124 I godot   : "

    def test_markers_belong_to_one_process(self):
        flag = self.line + cold.FLAG + "\n"
        ok = self.line + cold.READY + "\n"
        control = self.line + cold.PLACEHOLDER + "\n" + self.line + cold.FAILED
        cold.check_log(flag + ok, True)
        cold.check_log(self.line.replace("godot", "other") + "other tag\n" + flag + control, False)
        for text in (
            "",
            ok,
            ok + flag,
            flag + ok + ok,
            flag + control,
            flag + ok.replace("123", "456"),
            flag + ok.replace("godot", "other"),
            flag + ok.replace("arm64", "x86_64"),
            flag + ok.replace("frame=4", "frame=5"),
            flag + self.line + cold.PLACEHOLDER + "\n" + ok,
            flag + ok + self.line + "panicked at",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                cold.check_log(text, True)
        for text in (flag + self.line + cold.FAILED, flag + ok, flag + control + "\n" + ok):
            with self.subTest(text=text), self.assertRaises(ValueError):
                cold.check_log(text, False)

    def test_cold_start_requires_every_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            inputs = {
                "install": "Performing Streamed Install\nSuccess\n",
                "installed": "b" * 64,
                "launch": "Status: ok\nLaunchState: COLD\n" + cold.ACTIVITY,
                "log": self.line + cold.FLAG + "\n" + self.line + cold.READY,
                "uninstall": "Success\n",
            }
            for name, data in inputs.items():
                (root / (name + "-1")).write_text(data, encoding="utf-8")
            digest = inputs["installed"]
            cold.receipt(root, "1", digest, True)
            with self.assertRaisesRegex(ValueError, "APK mismatch"):
                cold.receipt(root, "1", "c" * 64, True)
            for name, data in inputs.items():
                path = root / (name + "-1")
                path.unlink()
                with self.subTest(missing=name), self.assertRaises(FileNotFoundError):
                    cold.receipt(root, "1", digest, True)
                if name == "launch":
                    path.write_text(data.replace("COLD", "WARM"), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "COLD"):
                        cold.receipt(root, "1", digest, True)
                path.write_text(data, encoding="utf-8")


class SmokeTests(unittest.TestCase):
    def test_only_permission_and_signatures_may_differ(self):
        left = apk(entries=[("META-INF/ANDROIDD.SF", b"debug")])
        right = apk(perm=None, entries=[("META-INF/ANDROIDD.SF", b"control")])
        self.assertEqual(
            smoke.compare(left, right), ["AndroidManifest.xml", "META-INF/ANDROIDD.SF"]
        )
        for bad in (
            apk(),
            apk(perm=None, debug=False),
            apk(perm=None, version=2),
            apk(perm="android.permission.RECORD_AUDIO"),
            apk(perm=None, entries=[("assets/other", b"")]),
        ):
            with self.assertRaises(ValueError):
                smoke.compare(apk(), bad)
        for name in ("assets/project.binary", "META-INF/other", "META-INF/key.RSA"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                smoke.compare(
                    apk(entries=[(name, b"one")]),
                    apk(perm=None, entries=[(name, b"two")]),
                )

    def test_control_compares_resource_ids(self):
        first, second = 0x7F0A0000, 0x7F0A0004
        smoke.compare(apk(icon=first), apk(perm=None, icon=first))
        with self.assertRaisesRegex(ValueError, "beyond INTERNET"):
            smoke.compare(apk(icon=first), apk(perm=None, icon=second))
        text = "E: manifest\n  A: http://schemas.android.com/apk/res/android:icon(0x01010002)=@0x7f0a0000"
        self.assertEqual(
            smoke.manifest.xmltree(text).get("android:icon"), ("resource", first)
        )

    def test_extension_registration(self):
        with tempfile.TemporaryDirectory() as tmp:
            scene = Path(tmp)
            name = "gw2rebuild.gdextension"
            (scene / name).write_bytes(b"staged")
            correct = f"res://{name}\n"
            for entry, config in [
                (correct, b"staged"),
                (correct, b"wrong"),
                ("", b"staged"),
            ]:
                with ZipFile(BytesIO(), "w") as apk:
                    apk.writestr("assets/.godot/extension_list.cfg", entry)
                    apk.writestr("assets/" + name, config)
                    if entry == correct and config == b"staged":
                        smoke.check_registration(apk, scene)
                    else:
                        with self.assertRaisesRegex(ValueError, "registration"):
                            smoke.check_registration(apk, scene)

    def test_packaged_libraries_and_template(self):
        ext, godot = smoke.manifest.EXTENSION, smoke.manifest.ENGINE
        runtime = f"lib/{smoke.manifest.ABI}/libc++_shared.so"
        template = {godot: ndk() + b"Godot", runtime: ndk() + b"C++"}
        with ZipFile(BytesIO(), "w") as tpz:
            for name, data in template.items():
                tpz.writestr(name, data)

            def check(*, video=True, edited=None):
                with ZipFile(BytesIO(), "w") as apk:
                    for name, data in (
                        template | {ext: ndk(*VIDEO_DEPS)} | (edited or {})
                    ).items():
                        if data is not None:
                            apk.writestr(name, data)
                    return smoke.packed_libraries(
                        apk, tpz, apk.namelist(), video_codecs=video
                    )

            self.assertEqual(check()[ext], (16384, 16384))
            self.assertEqual(
                check(video=False, edited={ext: ndk()})[ext], (16384, 16384)
            )
            with self.assertRaisesRegex(ValueError, "DT_NEEDED"):
                check(video=False)
            with self.assertRaisesRegex(ValueError, "DT_NEEDED"):
                check(edited={ext: ndk()})
            for name in template:
                with (
                    self.subTest(name=name),
                    self.assertRaisesRegex(ValueError, "template library"),
                ):
                    check(edited={name: ndk()})
                with self.assertRaisesRegex(ValueError, "unexpected libraries"):
                    check(edited={name: None})

    def test_two_video_profiles_and_binary_markers(self):
        player = smoke.android_player
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp).resolve()
            root = build / "src"
            modules = player.audited_modules() | {"src/lib.rs"}
            full = modules | REQUIRED_COMPAT_LINUX
            seed_tree(root, [root / name for name in full])

            def library(target, files, blob):
                so = build / "target" / target / "release" / smoke.LIB
                so.parent.mkdir(parents=True, exist_ok=True)
                so.write_bytes(blob)

                def escaped(path):
                    return str(path).replace(" ", r"\ ")

                dep = (
                    escaped(so)
                    + ": "
                    + " ".join(escaped(root / name) for name in sorted(files))
                )
                so.with_suffix(".d").write_text(dep + "\n", encoding="utf-8")
                return so

            host = bytearray(ndk())
            host[18:20] = b"\x3e\x00"
            arm = library(
                player.ANDROID,
                modules | {"compat/runtime/bot_workers.rs"},
                ndk(*VIDEO_DEPS),
            )
            symbols = "1 t WelsCreateSVCEncoder\n2 t mp4_h26x_write_nal\n"
            with (
                patch.object(
                    player,
                    "read_nm_defined_symbols",
                    return_value=EXPECTED_PLAYER_EXPORTS,
                ),
                patch.object(
                    player.subprocess, "check_output", return_value=symbols
                ) as nm,
            ):
                linux = library(smoke.LINUX, full, host)
                self.assertEqual(
                    smoke.libraries(build, video_codecs=True), (linux, arm)
                )
                self.assertEqual(
                    [call.args[0][-1] for call in nm.call_args_list], [arm, linux]
                )
                with self.assertRaisesRegex(ValueError, "unexpected player-build"):
                    smoke.libraries(build)
                library(smoke.LINUX, full - {player.VIDEO_WRITER}, host)
                with self.assertRaisesRegex(ValueError, "missing player-build"):
                    smoke.libraries(build, video_codecs=True)
                with self.assertRaisesRegex(ValueError, "unexpected codec functions"):
                    player.verify_host(root, build / "target")
                library(smoke.LINUX, full, host)
                for index, marker in enumerate(
                    ("WelsCreateSVCEncoder", "mp4_h26x_write_nal")
                ):
                    table = symbols.replace(f"t {marker}", f"U {marker}")
                    nm.side_effect = [symbols] * index + [table]
                    with self.assertRaisesRegex(ValueError, marker):
                        smoke.libraries(build, video_codecs=True)

    def test_environment_is_private(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                {
                    "ANDROID_USER_HOME": "/elsewhere",
                    "GODOT_ANDROID_KEYSTORE_DEBUG_PATH": "other",
                    "GW2_PACK": "/pack",
                    "GW2_REFERENCE": "/reference",
                    "JAVA_TOOL_OPTIONS": "-Dexample",
                },
            ),
        ):
            root = Path(tmp)
            env = smoke.environment(root, root / "sdk", root / "jdk")
            for key in (
                "HOME",
                "TMPDIR",
                "XDG_DATA_HOME",
                "XDG_CONFIG_HOME",
                "XDG_CACHE_HOME",
            ):
                path = Path(env[key])
                self.assertTrue(path.is_dir() and path.parent == root)
            for key in (
                "ANDROID_USER_HOME",
                "GODOT_ANDROID_KEYSTORE_DEBUG_PATH",
                "GW2_REFERENCE",
                "GW2_PACK",
                "JAVA_TOOL_OPTIONS",
            ):
                self.assertNotIn(key, env)
            self.assertEqual(env["GW2_BROKER_ADDR"], "off")
            self.assertEqual(env["GW2_CRASH_REPORTS"], "off")

    def test_reject_connected_host(self):
        with patch.object(
            smoke.socket, "if_nameindex", return_value=[(1, "lo"), (2, "eth0")]
        ):
            with self.assertRaisesRegex(ValueError, "loopback"):
                smoke.smoke(None)


if __name__ == "__main__":
    unittest.main()
