"""Synthetic Godot directories only. Real packages are checked separately."""

from hashlib import md5
from struct import pack
import unittest

from historical_pack import unpack_files


def sample(old, offset=0, paths=("entry",), offsets=None):
    names = []
    data = b"abc"
    for i, path in enumerate(paths):
        raw = (("res://" if old else "") + path).encode()
        raw += b"\0" * (-len(raw) % 4)
        off = i * 16 if offsets is None else offsets[i]
        record = pack("<QQ16sI", off, 3, md5(data, usedforsecurity=False).digest(), 0)
        names.append(pack("<I", len(raw)) + raw + record)
    directory = pack("<I", len(paths)) + b"".join(names)
    contents = (data + b"\0" * 13) * len(paths)
    if old:
        base = (96 + len(directory) + 15) // 16 * 16
        header = pack("<4s5IQ", b"GDPC", 2, 4, 2, 2, 0, base + offset)
        return (header.ljust(96, b"\0") + directory).ljust(base, b"\0") + contents
    header = pack("<4s5I2Q", b"GDPC", 4, 4, 7, 0, 2, 112, 112 + len(contents))
    return header.ljust(112, b"\0") + contents + directory


class HistoricalPack(unittest.TestCase):
    def test_embedded_base(self):
        for old, version in ((True, (4, 2, 2)), (False, (4, 7, 0))):
            data = sample(old, 4096)
            self.assertEqual(unpack_files(data, version, 1, 4096), {"entry": b"abc"})
            if old:
                with self.assertRaisesRegex(ValueError, "payload base"):
                    unpack_files(data, version, 1)
            else:
                self.assertEqual(unpack_files(data, version, 1), {"entry": b"abc"})

    def test_overlap_and_duplicate(self):
        for old, version in ((True, (4, 2, 2)), (False, (4, 7, 0))):
            with self.assertRaisesRegex(ValueError, "pack entry"):
                unpack_files(sample(old, paths=("one", "One")), version, 2)
            with self.assertRaisesRegex(ValueError, "overlap"):
                unpack_files(sample(old, paths=("a", "b"), offsets=(0, 0)), version, 2)

    def test_integrity_and_padding(self):
        data = bytearray(sample(False))
        for pos, message in ((112, "checksum"), (115, "padding")):
            changed = data.copy()
            changed[pos] ^= 1
            with self.assertRaisesRegex(ValueError, message):
                unpack_files(changed, (4, 7, 0), 1)
        with self.assertRaisesRegex(ValueError, "directory end"):
            unpack_files(data + b"\0", (4, 7, 0), 1)
        with self.assertRaisesRegex(ValueError, "short entry"):
            unpack_files(data[:-1], (4, 7, 0), 1)


if __name__ == "__main__":
    unittest.main()
