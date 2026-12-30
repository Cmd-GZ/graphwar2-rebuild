"""Constructor coverage and storage controls. No original images needed."""

from struct import pack
from unittest import TestCase
from unittest.mock import patch

import windows_turn_history as history
from desktop_history import releases
from turn_init_windows_player import Frame, Paint


class WindowsTurnStorage(TestCase):
    def test_layers_are_distinct(self):
        for fill, source, guard in ((0xA5, 0x96, 0xAA), (0x5A, 0x69, 0x55)):
            sample = Paint(fill, None, 0)
            sret, temp, heap = sample.expected(0x1234, bytes(range(16)), False)
            self.assertEqual((len(sret), len(temp), len(heap)), (128, 120, 152))
            self.assertEqual(sret[16 + 32 : 16 + 40], bytes(4) + bytes([fill]) * 4)
            self.assertEqual(temp[56:64], bytes(4) + bytes([source]) * 4)
            self.assertEqual(heap[16:-16], temp)
            self.assertEqual(heap[:16] + heap[-16:], bytes([guard]) * 32)
            self.assertEqual(sret[56:105], temp[64:113])
            self.assertEqual(len(set(temp[18:24] + temp[113:])), 13)

    def test_only_exact_marker_replaces_both_words(self):
        for shift in (-4, 0, 4):
            mark = 0x98ABCDEF
            sample = Paint(0xA5, mark, shift)
            if not shift:
                self.assertEqual(sample.words(False), (pack("<I", mark),) * 2)
            else:
                self.assertEqual(sample.words(False), (b"\xa5" * 4, b"\x96" * 4))
            self.assertEqual(sample.words(True), (bytes(4), bytes(4)))

    def test_early_and_late_agree_only_after_adjusting_the_frame(self):
        for early, size, offset in ((True, 0xE8, 0x28), (False, 0xF8, 0x38)):
            f = Frame.select(early, False)
            self.assertEqual((f.size, f.temp), (size, offset))
            self.assertEqual(0x60 + f.size - f.temp - 124, 0xA4)
            self.assertEqual(len(set(f.sites)), 6)
        control = Frame.select(False, True)
        self.assertIsNone(control.sites[1])
        self.assertEqual(control.sites[0], control.sites[2])
        with self.assertRaises(AssertionError):
            Frame.select(True, True)

    def test_reject_mixed_and_changed_bodies(self):
        old = tuple(map(bytes, (94, 250, 390)))
        new = tuple(map(bytes, (101, 241, 406)))
        groups = {}
        history.check_bodies("w45", old, groups)
        history.check_bodies("w53a", new, groups)
        for i in range(3):
            changed = list(new)
            changed[i] = b"\xff" + changed[i][1:]
            with self.assertRaisesRegex(ValueError, "normalized"):
                history.check_bodies("w60", tuple(changed), groups)
        with self.assertRaisesRegex(ValueError, "lengths"):
            history.check_bodies("w50", new, groups)

    def test_reject_incomplete_or_repeated_samples_before_execution(self):
        rows = {k: v for k, v in releases().items() if v["os"] == "windows"}
        with patch.object(
            history, "verify", side_effect=RuntimeError("should not run")
        ):
            for bad in ({**rows, "w53b": rows["w53a"]}, dict(list(rows.items())[:-1])):
                with self.assertRaises(AssertionError):
                    history.check(bad, "")
