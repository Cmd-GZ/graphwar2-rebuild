"""Static Rust source coordinates and Mach-O rebase attribution, no files required."""

from struct import pack_into
from unittest import TestCase

from desktop_history_vm import (
    Image,
    LocalImage,
    file_address,
    file_slots,
    location_rows,
    read_location,
    source_locations,
)

FILE = b"src/example.rs"
CHAIN = "__DATA_CONST __const 0x100 0x0050000000000010 rebase 0x10"
BIND = "__DATA_CONST __const 0x180 0x8000000000000010 bind 0x0 demo x"
CLASSIC = "__DATA __const 0x100 pointer"


class Bytes:
    def __init__(self):
        self.data = bytearray(1024)
        self.data[16 : 16 + len(FILE)] = FILE

    def place(self, slot, raw):
        pack_into("<QQII", self.data, slot, raw, len(FILE), 12, 7)

    def mem_regions(self):
        return [(0, len(self.data) - 1, 0)]

    def mem_read(self, slot, size):
        return self.data[slot : slot + size]


class DesktopSourceSlots(TestCase):
    def make(self, listing):
        image = Image("m45", "x86_64", Bytes(), None, 0, None, 0, "")
        image.mac_file_slots = file_slots(listing)
        return image

    def test_different_next_offsets(self):
        for prefix in (0, 0x30, 0x50, 0x78):
            with self.subTest(prefix=prefix):
                img = self.make(CHAIN.replace("0050", f"{prefix:04x}"))
                img.vm.place(256, (prefix << 48) | 16)
                self.assertEqual(read_location(img, 256), (16, len(FILE), 12, 7))
                self.assertEqual(source_locations(img, {FILE: 1}), {1: {(12, 7): 256}})

    def test_classic_pointer(self):
        img = self.make(CLASSIC)
        img.vm.place(256, 16)
        img.vm.place(512, 16)
        self.assertEqual(source_locations(img, {FILE: 1}), {1: {(12, 7): 256}})

    def test_integers_and_imported_symbols_are_not_local_rebases(self):
        img = self.make(CHAIN + "\n" + BIND)
        img.vm.place(384, (1 << 63) | 16)
        img.vm.place(512, (0x30 << 48) | 16)
        img.vm.place(768, (0x50 << 48) | 16)
        self.assertEqual(source_locations(img, {FILE: 1}), {1: {}})
        for slot in (384, 512, 768):
            with self.assertRaisesRegex(ValueError, "unrelocated"):
                read_location(img, slot)

    def test_different_bits_at_known_slot(self):
        img = self.make(CHAIN)
        img.vm.place(256, (0x30 << 48) | 16)
        with self.assertRaisesRegex(ValueError, "changed Mach-O slot"):
            source_locations(img, {FILE: 1})

    def test_separate_copies_do_not_prove_a_unique_site(self):
        img = self.make(CLASSIC + "\n" + CLASSIC.replace("100", "200"))
        img.vm.place(256, 16)
        img.vm.place(512, 16)
        self.assertEqual([r[3] for r in location_rows(img, {FILE})], [256, 512])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            source_locations(img, {FILE: 1})

    def test_missing_or_bad_rebase_list(self):
        for listing in ("", BIND, CHAIN + "\n" + CHAIN, CLASSIC + " extra"):
            with self.subTest(listing=listing), self.assertRaises(ValueError):
                file_slots(listing)

    def test_non_mach_images(self):
        for img in [
            Image("l60", "x86_64", Bytes(), None, 0, None, 0, ""),
            LocalImage("mock.so", "x86_64", Bytes(), {}, False),
        ]:
            self.assertEqual(
                file_address(img, 256, 0x0050000000000010), 0x0050000000000010
            )
            img.vm.place(256, 16)
            self.assertEqual(source_locations(img, {FILE: 1}), {1: {(12, 7): 256}})
