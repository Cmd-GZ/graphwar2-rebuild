"""The BSS tail of a player shared library may cross the last file-backed page."""

from types import SimpleNamespace
from unittest import TestCase
from parser_boundaries import map_elf
from unicorn import UcError


def library(machine, end=0x2070):
    elf = SimpleNamespace(
        em=machine,
        data=b"DATA" + b"F" * 1024,
        secs=[
            dict(flags=2, type=1, size=4, addr=0x1E00, offset=0),
            dict(flags=2, type=8, size=end - 0x1E04, addr=0x1E04, offset=4),
            dict(flags=0, type=1, size=7, addr=0x5000, offset=0),
        ],
    )
    return SimpleNamespace(elf=elf, rel={0x2010: (8, 0x1E00)}, relk=8)


class TestElfZeroFill(TestCase):
    def test_tail_is_mapped_not_copied(self):
        for machine in (62, 183):
            u = map_elf(library(machine))
            self.assertEqual(u.mem_read(0x1E00, 4), b"DATA")
            self.assertEqual(u.mem_read(0x1E04, 0x20C), bytes(0x20C))
            self.assertEqual(u.mem_read(0x2010, 8), (0x1E00).to_bytes(8, "little"))
            self.assertEqual(u.mem_read(0x2068, 8), bytes(8))
            with self.assertRaises(UcError):
                u.mem_read(0x3000, 1)

    def test_size_limit_includes_zero_fill(self):
        with self.assertRaises(AssertionError):
            map_elf(library(62, 0x8000000))
