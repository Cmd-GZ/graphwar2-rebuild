"""Check guest ELF page grouping with overlapping and disjoint sections."""

import struct
from types import SimpleNamespace
import unittest

from unicorn import UcError, UC_PROT_ALL
from v2_task_d12_calls import MiniEmu


class TestGuestMap(unittest.TestCase):
    def test_page_union_preserves_file_order_holes_and_zero_fill(self):
        # The last section overlaps the one at 0x9008 but starts earlier.
        image = SimpleNamespace(
            data=bytes(range(128)),
            segs=[
                (0x9008, 0x9014, 1, 0x3008),
                (0x1000, 0x1011, 32, 0x1001),
                (0x300A, 0x3024, 99, 50),
                (0x9005, 0x900D, 60, 32),
                (0x10000, 0x10000, 0, 0x1000),
            ],
            rel={0x2000: 0x123456},
        )
        guest = MiniEmu(image, dispatch_all=False)
        regions = sorted(r for r in guest.uc.mem_regions() if r[0] < 0x20000)
        self.assertEqual(
            regions,
            [
                (0x1000, 0x3FFF, UC_PROT_ALL),
                (0x9000, 0xCFFF, UC_PROT_ALL),
                (0x10000, 0x10FFF, UC_PROT_ALL),
            ],
        )
        self.assertEqual(guest.uc.mem_read(0x1000, 17), image.data[32:49])
        self.assertEqual(guest.uc.mem_read(0x2000, 8), struct.pack("<Q", image.rel[0x2000]))
        self.assertEqual(guest.uc.mem_read(0x300A, 26), image.data[99:125])
        self.assertEqual(guest.uc.mem_read(0x9005, 15), image.data[60:68] + image.data[6:13])
        self.assertEqual(guest.uc.mem_read(0x10000, 4096), bytes(4096))
        for hole in (0, 0x4000, 0x8FFF, 0xD000, 0x11000):
            with self.subTest(hole=hex(hole)), self.assertRaises(UcError):
                guest.uc.mem_read(hole, 1)


if __name__ == "__main__":
    unittest.main()
