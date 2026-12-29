"""Small in-memory controls for the two archive-only PCK v2 layouts."""

import struct
import unittest
from hashlib import md5, sha256
from pathlib import Path
from unittest.mock import patch

import depot_history as dh


def u32(n):
    return struct.pack("<I", n)


def u64(n):
    return struct.pack("<Q", n)


class HistoricalReaders(unittest.TestCase):
    @staticmethod
    def read(start, base=160, offset=0, payload=b"abc"):
        entry = (
            u32(8)
            + b"res://a\0"
            + dh.RECORD.pack(offset, 3, md5(b"abc", usedforsecurity=False).digest(), 0)
        )
        body = (
            struct.pack("<4s5IQ", b"GDPC", 2, 4, 2, 2, 0, start + base) + bytes(64) + u32(1) + entry
        )
        body = body.ljust(160, b"\0") + payload
        suffix = "exe" if start else "pck"
        with (
            patch.object(dh, "_read_pack", return_value=(body, start)),
            patch.object(dh, "EMBEDDED", sha256(body).hexdigest()),
        ):
            return dh.legacy_pack(Path("example." + suffix), 1)

    def test_absolute_base(self):
        for start in (0, 1048576):
            self.assertEqual(self.read(start), {"a": b"abc"})
            with self.assertRaisesRegex(ValueError, "range"):
                self.read(start, offset=1)
            with self.assertRaisesRegex(ValueError, "digest"):
                self.read(start, payload=b"abd")
            with self.assertRaisesRegex(ValueError, "base"):
                self.read(start, base=99)
        with self.assertRaisesRegex(ValueError, "base"):
            self.read(1048576, base=160 - 1048576)

    def test_only_the_internal_name_is_masked(self):
        def string(raw):
            return u32(len(raw) + 1) + raw + b"\0"

        def make(inside, outside):
            data = (
                b"RSRC"
                + struct.pack("<5I", 0, 0, 4, 2, 5)
                + string(b"Foo")
                + bytes(56)
                + u32(0)
                + u32(0)
                + u32(1)
            )
            data += string(b"local://Foo_" + inside)
            return dh.local_tags(
                data + u64(len(data) + 8) + string(b"local://Foo_" + outside) + b"RSRC"
            )[1]

        self.assertEqual(make(b"12345", b"abcde"), make(b"xyz12", b"abcde"))
        self.assertNotEqual(make(b"12345", b"abcde"), make(b"12345", b"zyxwv"))
        with self.assertRaisesRegex(ValueError, "local resource"):
            make(b"123456", b"abcde")

    def test_duplicate_uid(self):
        key = ".godot/uid_cache.bin"
        a = u64(1) + u32(1) + b"a"
        b = u64(1) + u32(1) + b"b"
        self.assertEqual(dh.uids({key: u32(1) + a}), {b"a": 1})
        for other in (a, b):
            with self.assertRaises(ValueError):
                dh.uids({key: u32(2) + a + other})


if __name__ == "__main__":
    unittest.main()
