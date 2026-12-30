"""Exercise the iOS metadata checks without an IPA or Mac reference."""

from io import BytesIO
import plistlib
from struct import pack
import unittest
from unittest.mock import patch
import warnings
from zipfile import ZipFile

import ios_reference as ios


class PublicInputs(unittest.TestCase):
    @staticmethod
    def package(members):
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            for name in members:
                archive.writestr(name, b"data")
        data.seek(0)
        return data

    def test_only_opens_named_members(self):
        class Watch(ZipFile):
            def open(self, name, *args, **kwargs):
                seen.append(name)
                return super().open(name, *args, **kwargs)

        names = (
            "Payload/Graphwar.app/Info.plist",
            "Payload/Graphwar.app/Graphwar",
            "Payload/Graphwar.app/Graphwar.pck",
            "Payload/Graphwar.app/Frameworks/libgraphwarrust.framework/Info.plist",
            "Payload/Graphwar.app/Frameworks/libgraphwarrust.framework/libgraphwarrust",
        )
        seen = []
        with Watch(
            self.package([*names, "iTunesMetadata.plist", "other/Graphwar.pck"])
        ) as z:
            with patch.object(ios, "read_image", return_value=b"header") as reader:
                self.assertEqual(set(ios.payload(z)), set(names))
                self.assertEqual(reader.call_count, 2)
        self.assertCountEqual(seen, names)

    def test_metadata_reads_skip_code(self):
        prefix = bytes(20) + pack("<I", 8) + bytes(16)
        blocks = [(100, 3), (70, 5)]
        source = BytesIO(prefix + bytes([99]) * 100)
        with (
            patch.object(ios, "headers", return_value={}),
            patch.object(ios, "metadata_ranges", return_value=blocks),
        ):
            view = ios.read_image(source, 140, 6, 0x0C0000, tables=True)
            expected = bytearray(140)
            expected[: len(prefix)] = prefix
            for start, n in blocks:
                expected[start : start + n] = bytes([99]) * n
            self.assertEqual(view, expected)
            blocks.append((71, 2))
            source.seek(0)
            with self.assertRaisesRegex(ValueError, "overlapping"):
                ios.read_image(source, 140, 6, 0x0C0000, tables=True)

    def test_no_ambiguous_or_partial_bundle(self):
        names = list(ios.MEMBERS)
        for bad in (names[:-1], names + [names[-1]]):
            with self.subTest(count=len(bad)), warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with (
                    ZipFile(self.package(bad)) as z,
                    self.assertRaisesRegex(ValueError, "app member"),
                ):
                    ios.payload(z)

    def test_distinct_bundle_and_library_minima(self):
        app = dict(
            CFBundleIdentifier="com.graphwar.graphwar2",
            CFBundlePackageType="APPL",
            CFBundleExecutable="Graphwar",
            MinimumOSVersion="14.0",
            CFBundleSupportedPlatforms=["iPhoneOS"],
            CFBundleShortVersionString="2.0.60",
        )
        framework = dict(
            CFBundleIdentifier="com.graphwar.graphwar2.framework.libgraphwarrust",
            CFBundlePackageType="FMWK",
            CFBundleExecutable="libgraphwarrust",
            MinimumOSVersion="14.0",
        )

        def check():
            ios.bundle(
                {
                    ios.APP + "Info.plist": plistlib.dumps(app),
                    ios.RUST + "Info.plist": plistlib.dumps(framework),
                }
            )

        check()
        framework["MinimumOSVersion"] = "12.0"
        with self.assertRaisesRegex(ValueError, "bundle metadata"):
            check()
        framework["MinimumOSVersion"] = "14.0"
        app["CFBundleSupportedPlatforms"] = ["iPhoneSimulator"]
        with self.assertRaisesRegex(ValueError, "app version or platform"):
            check()

    def test_dyld_export_independent_of_nlist(self):
        addr = 0x112DD0
        export = b"\0\1_gdext_rust_init\0\x18" + bytes(4) + b"\4\0\xd0\xdb\x44" + bytes(3)
        names = b"_gdext_rust_init\0"
        commands = {
            2: pack("<4I", 0, 1, 16, len(names)),
            0x80000022: bytes(32) + pack("<2I", 16 + len(names), len(export)),
        }
        good = pack("<IBBHQ", 0, 15, 1, 0, addr) + names + export
        ios.exports(good, commands, {addr})
        for offset in (4, 5, 8, len(good) - 6, len(good) - 7):
            bad = bytearray(good)
            bad[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                ios.exports(bad, commands, {addr})
