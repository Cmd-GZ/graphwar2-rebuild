"""Discovery and diagnostics without using installed copies of the game."""
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

import wire_enums


class WireEnums(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def image(self, folder, machine):
        path = self.root / folder / 'libgraphwarrust.so'
        path.parent.mkdir(parents=True, exist_ok=True)
        header = bytearray(64)
        header[:6] = b'\x7fELF\x02\x01'
        struct.pack_into('<H', header, 18, machine)
        path.write_bytes(header)
        return path

    def test_linux_is_selected_even_when_android_sorts_last(self):
        expected = self.image('.reference/steam/2026-08-28', 62)
        self.image('.reference/steam/2026-08-29', 183)
        self.image('.reference/steam/android-2.0.60', 183)
        self.assertEqual(wire_enums.find_in_root(self.root), str(expected))

    def test_fallback_and_explicit_rejection(self):
        mobile = self.image('.reference/steam/android-2.0.60', 183)
        self.assertIsNone(wire_enums.find_in_root(self.root))
        game = self.image('.reference/game', 62)
        self.assertEqual(wire_enums.find_in_root(self.root), str(game))
        with self.assertRaisesRegex(SystemExit, 'x86-64'):
            wire_enums.collect(wire_enums.find_so(str(mobile)))

    def test_bad_or_short_header_is_skipped(self):
        path = self.image('.', 62)
        self.assertEqual(wire_enums.find_in_root(self.root), str(path))
        path.write_bytes(path.read_bytes()[:20])
        self.assertIsNone(wire_enums.find_in_root(self.root))

    def test_no_tables_cannot_report_value_enums_as_verified(self):
        failures, notes = wire_enums.verify({'arrays': []})
        self.assertTrue(any(line.startswith('⑤') for line in failures))
        self.assertFalse(any(line.startswith('⑤') for line in notes))


if __name__ == '__main__':
    unittest.main()
