"""Negative controls for the Windows path probe's token adapter."""
import unittest

from windows_path_probe import exported_tokens


class TokenExport(unittest.TestCase):
    def test_only_const_has_a_payload(self):
        raw = (4, [(5, 0), (8, 4), (0, 4), (17, 0x4000000000000000)])
        self.assertEqual(exported_tokens(raw), (4, [(5, 0), (8, 0), (0, 0), (17, 0x4000000000000000)]))
        self.assertEqual(raw[1][1], (8, 4))

    def test_discriminants_length_cursor_and_payloads_are_observable(self):
        for bits in (0, 1 << 63, 0x7ff8000000000001, 0xbfe52ec076f4df9b):
            expected = exported_tokens((2, [(14, 7), (17, bits)]))
            self.assertEqual(expected, (2, [(14, 0), (17, bits)]))
            self.assertNotEqual(expected, (2, [(14, 0), (17, bits ^ 1)]))
            self.assertNotEqual(expected, (2, [(14, 0), (17, bits ^ (1 << 63))]))
            self.assertNotEqual(expected, (2, [(15, 0), (17, bits)]))
            self.assertNotEqual(expected, (2, [(14, 7), (17, bits)]))
            self.assertNotEqual(expected, (1, expected[1]))
            self.assertNotEqual(expected, (2, expected[1][1:]))

    def test_invalid_tag_is_rejected(self):
        with self.assertRaises(ValueError):
            exported_tokens((1, [(20, 123)]))


if __name__ == '__main__':
    unittest.main()
