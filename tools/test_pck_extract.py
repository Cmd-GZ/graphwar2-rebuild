"""PCK container compatibility; run with python -I tools/test_pck_extract.py."""
import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pck_extract import iter_pck, parse_pck


class PckTests(unittest.TestCase):
    def make_pack(self, version=4, prefix=b"", flags=2, name="res://sounds/test.wav"):
        payload = b"RIFF\x00\x00\x00\x00WAVE"
        raw_name = name.encode() + b"\x00"
        raw_name += b"\x00" * (-len(raw_name) % 4)
        entry_size = 4 + len(raw_name) + 36
        payload_offset = 112 if version >= 3 else 100 + entry_size
        stored_base = payload_offset
        if version == 2 and not flags & 2:
            stored_base += len(prefix)
        header = struct.pack("<6IQ", 0x43504447, version, 4, 7, 0, flags, stored_base)
        if version >= 3:
            header += struct.pack("<Q", payload_offset + len(payload))
        header = header.ljust(96, b"\x00")
        directory = (struct.pack("<II", 1, len(raw_name)) + raw_name
                     + struct.pack("<QQ", 0, len(payload))
                     + hashlib.md5(payload).digest() + struct.pack("<I", 0))
        if version >= 3:
            pack = header.ljust(payload_offset, b"\x00") + payload + directory
        else:
            pack = header + directory + payload
        data = prefix + pack
        if prefix:
            data += struct.pack("<Q", len(pack)) + b"GDPC"
        return data, payload

    def read(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.bin"
            path.write_bytes(data)
            return list(iter_pck(path)), parse_pck(path)[2]

    def test_standalone_and_embedded_versions(self):
        for version in (2, 3, 4):
            for prefix in (b"", b"MZ" + bytes(62)):
                with self.subTest(version=version, embedded=bool(prefix)):
                    data, payload = self.make_pack(version, prefix)
                    entries, meta = self.read(data)
                    name, offset, size, _, source = entries[0]
                    self.assertEqual(name, "sounds/test.wav")
                    self.assertEqual(source[offset:offset + size], payload)
                    self.assertEqual(meta["pack_start"], len(prefix))

    def test_v2_absolute_filebase(self):
        data, payload = self.make_pack(2, b"MZ" + bytes(30), flags=0)
        entries, _ = self.read(data)
        _, offset, size, _, source = entries[0]
        self.assertEqual(source[offset:offset + size], payload)

    def test_checksum_error_is_reported(self):
        data, _ = self.make_pack()
        data = data[:112] + b"BROK" + data[116:]
        with self.assertRaisesRegex(ValueError, "MD5 mismatch"):
            self.read(data)

    def test_traversal_is_rejected_before_extraction(self):
        for name in ("res://../escape", "res:///absolute", "res://C:/escape", "res://a\\b"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "resource path"):
                self.read(self.make_pack(name=name)[0])

    def test_truncated_directory_and_footer(self):
        data, _ = self.make_pack()
        with self.assertRaisesRegex(ValueError, "Truncated PCK entry"):
            self.read(data[:-8])
        data, _ = self.make_pack(prefix=b"MZ" + bytes(14))
        broken = data[:-12] + struct.pack("<Q", len(data) + 100) + b"GDPC"
        with self.assertRaisesRegex(ValueError, "PCK header"):
            self.read(broken)

    def test_missing_header(self):
        with self.assertRaisesRegex(ValueError, "header"):
            self.read(b"not a resource pack")


if __name__ == "__main__":
    unittest.main()
