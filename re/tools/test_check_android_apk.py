"""Synthetic, unsigned ZIPs for the content checker only. No SDK or devices."""

from hashlib import sha256
from io import BytesIO
from struct import pack
import unittest
import warnings
from zipfile import ZIP_DEFLATED, ZipFile

import check_android_apk as m

ABSENT = 0xFFFFFFFF
IDS = {
    "icon": 0x01010002,
    "versionCode": 0x0101021B,
    "versionName": 0x0101021C,
    "debuggable": 0x0101000F,
    "enabled": 0x0101000E,
    "exported": 0x01010010,
    "name": 0x01010003,
    "protectionLevel": 0x01010009,
    "permission": 0x01010006,
    "targetActivity": 0x01010202,
}
LIB = "lib/arm64-v8a/libgw2_rebuild.so"
ENGINE = "lib/arm64-v8a/libgodot_android.so"
APP = "org.gw2rebuild.smoke"
INTERNET = "android.permission.INTERNET"
PRIVATE = APP + ".DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION"
ELF = (b"\x7fELF\x02\x01\x01".ljust(16, b"\0") + pack("<HH", 3, 183)).ljust(64, b"\0")
EXT = ELF + b"extension"
DIGEST = sha256(EXT).hexdigest()


def chunk(kind, payload, header=16):
    return pack("<HHI", kind, header, 8 + len(payload)) + payload


def axml(
    *,
    utf8=True,
    app_id=APP,
    perm=INTERNET,
    use="uses-permission",
    private=False,
    signature=2,
    bad_id=False,
    components=None,
    max_sdk=None,
    nested=False,
    repeat=1,
    version=1,
    name="1.0",
    split=False,
    enabled=True,
    debug=True,
    raw=None,
    icon=None,
):
    strings = list(IDS)

    def idx(value):
        if value not in strings:
            strings.append(value)
        return strings.index(value)

    ns = idx("http://schemas.android.com/apk/res/android")
    ns_header = pack("<IIII", 1, ABSENT, idx("android"), ns)

    def tag(kind, attrs=None, children=b""):
        node = pack("<IIII", 1, ABSENT, ABSENT, idx(kind))
        block = b""
        for key, value in (attrs or {}).items():
            attrns = ABSENT if key == "package" else ns
            if type(value) is bool:
                t, val = 0x12, ABSENT if value else 0
            elif key == "icon":
                t, val = 1, value
            elif type(value) is int:
                t, val = 0x10, value
            else:
                t, val = 3, idx(value)
            raw_index = idx(raw) if raw and key == "name" and kind == use else ABSENT
            block += pack("<IIIHBBI", attrns, idx(key), raw_index, 8, 0, t, val)
        start = node + pack("<6H", 20, 20, len(block) // 20, 0, 0, 0) + block
        return chunk(0x102, start) + children + chunk(0x103, node)

    action = tag("action", {"name": "android.intent.action.MAIN"})
    category = tag("category", {"name": "android.intent.category.LAUNCHER"})
    filters = (
        tag("intent-filter", children=action) + tag("intent-filter", children=category)
        if split
        else tag("intent-filter", children=action + category)
    )
    if components is None:
        components = [TARGET, ALIAS]
    activity = b"".join(
        tag(kind, attrs, filters if main else b"") for kind, attrs, main in components
    )
    requested = b""
    if perm is not None:
        attrs = {"name": perm}
        if max_sdk is not None:
            attrs["maxSdkVersion"] = max_sdk
        requested += tag(use, attrs) * repeat
    if private:
        requested += tag("uses-permission", {"name": PRIVATE})
        if signature is not None:
            requested += tag(
                "permission", {"name": PRIVATE, "protectionLevel": signature}
            )
    body = tag(
        "application",
        {
            "debuggable": debug,
            "enabled": enabled,
            **({"icon": icon} if icon is not None else {}),
        },
        activity + (requested if nested else b""),
    )
    if not nested:
        body += requested
    doc = tag(
        "manifest",
        {"package": app_id, "versionCode": version, "versionName": name},
        body,
    )
    offsets = b""
    data = b""
    for s in strings:
        offsets += pack("<I", len(data))
        units = len(s.encode("utf-16-le")) // 2
        if utf8:

            def count(n):
                return bytes([n]) if n < 128 else bytes([0x80 | (n >> 8), n & 255])

            data += count(units) + count(len(s.encode())) + s.encode() + b"\0"
        else:
            data += pack("<H", units) + s.encode("utf-16-le") + b"\0\0"
    data += bytes((-len(data)) % 4)
    prefix = pack("<5I", len(strings), 0, 0x100 if utf8 else 0, 28 + len(offsets), 0)
    mapping = b"".join(pack("<I", v + int(bad_id)) for v in IDS.values())
    body = chunk(1, prefix + offsets + data, 28) + chunk(0x180, mapping, 8)
    return chunk(3, body + chunk(0x100, ns_header) + doc + chunk(0x101, ns_header), 8)


def apk(*, manifest=None, entries=None, skip=None, **opts):
    items = [
        ("AndroidManifest.xml", axml(**opts) if manifest is None else manifest),
        ("classes.dex", b"dex\n038\0"),
        (LIB, EXT),
        (ENGINE, ELF + b"engine"),
    ]
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as z:
        for key, value in items:
            if key != skip:
                z.writestr(key, value)
        for key, value in entries or []:
            z.writestr(key, value)
    output.seek(0)
    return output


class ContentTests(unittest.TestCase):
    def test_unsigned_content(self):
        for utf8 in (True, False):
            doc = m.inspect(apk(utf8=utf8), DIGEST, 1, "1.0", tree=TREE)
            self.assertEqual(doc["activity"], GODOT + "Launcher")
            self.assertEqual(doc["target_activity"], GODOT)
            self.assertEqual(doc["permissions"], [INTERNET])
            self.assertEqual(doc["aapt2"], "matched")
            self.assertEqual(doc["signature"], "unchecked")
            self.assertEqual(doc["launch"], "not run")
            self.assertEqual(doc["original_comparison"], "not run")
            label = "试" * 135 + "😀"
            doc = m.inspect_manifest(
                m.manifest(axml(private=True, name=label, utf8=utf8)), 1, label
            )
            self.assertEqual(doc["permissions"], [INTERNET, PRIVATE])

    def test_no_internet_control_must_be_explicit(self):
        bare = m.inspect(apk(perm=None), DIGEST, 1, "1.0", tree=BARE, internet=False)
        self.assertEqual(bare["permissions"], [])
        with self.assertRaisesRegex(ValueError, "INTERNET"):
            m.inspect(apk(perm=None), DIGEST, 1, "1.0", tree=BARE)
        with self.assertRaisesRegex(ValueError, "INTERNET"):
            m.inspect(apk(), DIGEST, 1, "1.0", tree=TREE, internet=False)

    def test_manifest(self):
        for opts in (
            dict(app_id="org.godotengine.graphwar"),
            dict(version=8),
            dict(name="2.0"),
            dict(enabled=False),
            dict(debug=False),
            dict(split=True),
            dict(bad_id=True),
            dict(private=True, signature=None),
            dict(private=True, signature=0),
            dict(perm="android.permission.RECORD_AUDIO"),
            dict(raw=PRIVATE),
            dict(nested=True),
            dict(max_sdk=23),
            dict(repeat=2),
            dict(perm=PRIVATE),
            dict(perm=""),
            dict(use="uses-permission-sdk-23"),
            dict(use="uses-permission-sdk-m"),
            dict(use="uses-permission-extra"),
            dict(use="meta-data"),
            dict(use="permission"),
        ):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                m.inspect_manifest(m.manifest(axml(**opts)), 1, "1.0")
        for broken in (b"<manifest/>", axml()[:-1]):
            with self.assertRaises(ValueError):
                m.inspect(apk(manifest=broken), DIGEST, 1, "1.0", tree=TREE)

    def test_alias_and_target(self):
        relative = [
            ("activity", {"name": ".Smoke"}, False),
            alias(name="Start", targetActivity=APP + ".Smoke"),
        ]
        doc = m.inspect_manifest(m.manifest(axml(components=relative)), 1, "1.0")
        self.assertEqual(
            (doc["activity"], doc["target_activity"]), (APP + ".Start", APP + ".Smoke")
        )
        direct = [("activity", {"name": GODOT, "exported": True}, True)]
        doc = m.inspect_manifest(m.manifest(axml(components=direct)), 1, "1.0")
        self.assertEqual(doc["activity"], doc["target_activity"])
        with self.assertRaisesRegex(ValueError, "unexpected launcher"):
            m.inspect(apk(components=relative), DIGEST, 1, "1.0", tree=TREE)

    def test_invalid_aliases(self):
        for parts in (
            [ALIAS],
            [ALIAS, TARGET],
            [TARGET, TARGET, ALIAS],
            [TARGET, alias(name=GODOT)],
            [TARGET, alias(targetActivity="other.Gate")],
            [TARGET, alias(enabled=False)],
            [TARGET, alias(exported=False)],
            [TARGET, alias(exported=1)],
            [TARGET, alias(permission="local.Permission")],
            [TARGET, ("activity-alias", {"name": ".Gate", "exported": True}, True)],
            [TARGET, ALIAS, alias(name=".Also")],
            [TARGET, ALIAS, alias(name=".More", targetActivity=GODOT + "Launcher")],
            [("activity", {"name": GODOT, "enabled": False}, False), ALIAS],
            [
                ("activity", {"name": GODOT, "permission": "local.Permission"}, False),
                ALIAS,
            ],
            [("activity", {"name": GODOT, "exported": True}, True), ALIAS],
        ):
            with self.subTest(parts=parts), self.assertRaises(ValueError):
                m.inspect_manifest(m.manifest(axml(components=parts)), 1, "1.0")

    def test_xmltree_mismatch(self):
        for tree in (None, "", BARE):
            with self.assertRaises(ValueError):
                m.inspect(apk(), DIGEST, 1, "1.0", tree=tree)
        for src, dst in [
            ("GodotAppLauncher", "OtherName"),
            ("0x01010202", "0x01010203"),
            ('(Raw: "1.0")', '(Raw: "2.0")'),
            ("0x01010010)=true", "0x01010010)=1"),
            ("0x01010010)=true", "0x01010010)=false"),
        ]:
            with self.subTest(src=src, dst=dst), self.assertRaises(ValueError):
                m.inspect(apk(), DIGEST, 1, "1.0", tree=TREE.replace(src, dst))

    def test_packaging(self):
        for skip in (LIB, ENGINE, "AndroidManifest.xml", "classes.dex"):
            with self.subTest(skip=skip), self.assertRaises(ValueError):
                m.inspect(apk(skip=skip), DIGEST, 1, "1.0", tree=TREE)
        for path in (
            "lib/x86_64/libgw2_rebuild.so",
            "assets/libgw2_rebuild.so",
            "lib/arm64-v8a/libother.so",
            "lib/../libgw2_rebuild.so",
            LIB,
        ):
            with (
                self.subTest(path=path),
                warnings.catch_warnings(),
                self.assertRaises(ValueError),
            ):
                warnings.simplefilter("ignore", UserWarning)
                m.inspect(apk(entries=[(path, EXT)]), DIGEST, 1, "1.0", tree=TREE)
        for path, payload in (
            ("lib/arm64-v8a/libc++_shared.so", EXT),
            ("lib/arm64-v8a/libother.so", ELF),
            ("LIB/ARM64-V8A/libgw2_rebuild.so", ELF),
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                m.inspect(apk(entries=[(path, payload)]), DIGEST, 1, "1.0", tree=TREE)
        with self.assertRaises(ValueError):
            m.inspect(apk(), "0" * 64, 1, "1.0", tree=TREE)
        other = EXT[:18] + pack("<H", 62) + EXT[20:]
        with self.assertRaises(ValueError):
            m.inspect(
                apk(skip=LIB, entries=[(LIB, other)]),
                sha256(other).hexdigest(),
                1,
                "1.0",
                tree=TREE,
            )


def alias(**attrs):
    base = {"name": GODOT + "Launcher", "exported": True, "targetActivity": GODOT}
    return "activity-alias", base | attrs, True


GODOT = "com.godot.game.GodotApp"
TARGET = "activity", {"name": GODOT, "exported": False}, False
ALIAS = alias()
TREE = """
N: android=http://schemas.android.com/apk/res/android (line=1)
  E: manifest (line=1)
    A: package="org.gw2rebuild.smoke"
    A: android:versionCode(0x0101021b)=1
    A: android:versionName(0x0101021c)="1.0" (Raw: "1.0")
      E: application
        A: android:debuggable(0x0101000f)=true
        A: android:enabled(0x0101000e)=true
          E: activity
            A: android:name(0x01010003)="com.godot.game.GodotApp"
            A: android:exported(0x01010010)=false
          E: activity-alias
            A: android:name(0x01010003)="com.godot.game.GodotAppLauncher"
            A: android:targetActivity(0x01010202)="com.godot.game.GodotApp"
            A: android:exported(0x01010010)=true
              E: intent-filter
                  E: action
                    A: android:name(0x01010003)="android.intent.action.MAIN"
                  E: category
                    A: android:name(0x01010003)="android.intent.category.LAUNCHER"
      E: uses-permission
        A: android:name(0x01010003)="android.permission.INTERNET"
""".replace("A: android:", "A: http://schemas.android.com/apk/res/android:")


BARE = TREE.partition("      E: uses-permission")[0]


if __name__ == "__main__":
    unittest.main()
