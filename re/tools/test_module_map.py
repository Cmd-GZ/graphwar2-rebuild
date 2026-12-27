"""Controls for the literal and Location grouping rules. Requires Capstone."""

import struct
import unittest

import module_map as mapping


class Sample:
    literal = b"src/borrow_state.rs"
    strings = literal + b"\0print_error_with_message\0"

    def __init__(self, length=None, col=1):
        self.length = len(self.literal) if length is None else length
        self.column = col
        self.data = b""

    def reference(self, target):
        # LEA rdi, [rip + disp32].
        disp = target - (0x1000 + len(self.data) + 7)
        self.data += b"\x48\x8d\x3d" + struct.pack("<i", disp)

    def sec(self, name):
        return {
            ".text": dict(addr=0x1000, offset=0, size=len(self.data)),
            ".rodata": dict(addr=0x2000, size=len(self.strings)),
            ".data.rel.ro": dict(addr=0x3000, size=24),
        }[name]

    def read(self, addr, size):
        return {(0x2000, len(self.strings)): self.strings}[addr, size]

    def relative_relocs(self):
        return {0x3000: 0x2000}

    def u64(self, addr):
        return {0x3008: self.length}[addr]

    def u32(self, addr):
        return {0x3010: 3, 0x3014: self.column}[addr]


class ModuleMap(unittest.TestCase):
    def test_adjacent_string_and_coincident_integer(self):
        elf = Sample()
        elf.reference(0x2014)
        elf.data += b"\xb8" + struct.pack("<I", 0x2000)
        self.assertEqual(mapping.collect(elf, [0x1000]), {})

    def test_exact_references_preserve_overlap(self):
        elf = Sample()
        for addr in (0x2000, 0x3000, 0x3000, 0x2014):
            elf.reference(addr)
        row = mapping.collect(elf, [0x1000, 0x100E])["borrow_state.rs"]
        self.assertEqual(row["funcs"], {0x1000, 0x100E})
        self.assertEqual(row["refs"], 3)

    def test_wrong_length_or_column(self):
        for elf in (Sample(length=20), Sample(col=0)):
            elf.reference(0x3000)
            self.assertEqual(mapping.collect(elf, [0x1000]), {})

    def test_instruction_straddles_chunk(self):
        elf = Sample()
        elf.data = b"\x90" * (65536 - 2)
        elf.reference(0x3000)
        refs = mapping.text_refs(elf, {0x3000})
        self.assertEqual(dict(refs), {0x3000: [0x1000 + 65536 - 2]})

    def test_truncated_instruction(self):
        elf = Sample()
        elf.data = b"\x90\x48\x8d"
        with self.assertRaisesRegex(ValueError, "incomplete instruction"):
            mapping.text_refs(elf, {0x2000})

    def test_check_addresses_and_duplicates(self):
        rows = "# example\naddr\n0xa\n0xb\n"
        mapping.check_starts({10, 11}, rows)
        for altered in (rows.replace("0xa", "0xc"), rows + "0xb\n"):
            with self.assertRaises(ValueError):
                mapping.check_starts({10, 11}, altered)


if __name__ == "__main__":
    unittest.main()
