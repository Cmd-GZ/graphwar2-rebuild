"""No SDK, signing keys or original resources are required for these controls."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import android_smoke as smoke
from test_check_android_apk import apk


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
