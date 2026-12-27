"""Local fixtures required. All negative controls mutate private memory only."""

import argparse
import struct
import unittest
from pathlib import Path

from crossarch_emu import elf_sections
from gdext_layout import TABLES, player_layout


def edit(data, where, value):
    return data[:where] + value + data[where + len(value) :]


def target(data, sec, kind, addr, size):
    section = sec[kind]
    positions = [
        p
        for p in range(section["off"], section["off"] + section["size"], 24)
        if struct.unpack_from("<QQ", data, p + 8) == (addr, size)
    ]
    [position] = positions
    return position


class Guard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = cls.linux["eager"].read_bytes()
        cls.sec = {s["name"]: s for s in elf_sections(cls.data)}
        cls.r = player_layout(cls.data)
        cls.row = target(cls.data, cls.sec, ".symtab", cls.r.binding, cls.r.size)

    def bad(self, data, msg):
        with self.assertRaisesRegex(ValueError, msg):
            player_layout(data)

    def test_matrix_without_paths(self):
        for file, arch, mode in [
            (self.linux["eager"], "x86_64", "eager"),
            (self.linux["lazy"], "x86_64", "lazy"),
            (self.android, "aarch64", "eager"),
        ]:
            with self.subTest(file=file):
                r = player_layout(file.read_bytes(), arch=arch, mode=mode)
                addr = r.binding
                if mode == "eager":
                    self.assertEqual((r.size, r.live, r.stride), (0x12F0, 0x12E8, 24))
                    self.assertEqual(r.eager_ptr_slot("scene"), addr + 0x12A0)
                    offsets = [0x1268, 0x1280, 0x1298, 0x12B0]
                else:
                    self.assertEqual((r.size, r.live, r.stride), (0x14F8, 0x14F0, 128))
                    with self.assertRaisesRegex(ValueError, "indexed"):
                        r.eager_ptr_slot("scene")
                    offsets = [0x1268, 0x12E8, 0x1368, 0x13E8]
                self.assertEqual([r.table(k) - addr for k in TABLES], offsets)

    def test_unexpected_mode_or_arch(self):
        for v, mode in [("eager", "lazy"), ("lazy", "eager")]:
            with self.assertRaisesRegex(ValueError, "expected .*found"):
                player_layout(self.linux[v], mode=mode)
        with self.assertRaisesRegex(ValueError, "expected aarch64"):
            player_layout(self.data, arch="aarch64")

    def test_wrong_elf(self):
        self.bad(self.data[:30], "ELF64")
        self.bad(edit(self.data, 18, b"\x03\x00"), "shared object")

    def test_missing_local_table(self):
        names = self.sec[".shstrtab"]
        pos = self.data.index(b".symtab\0", names["off"], names["off"] + names["size"])
        self.bad(edit(self.data, pos, b".notab\0"), "stripped")

    def test_duplicate_binding(self):
        self.bad(
            edit(self.data, self.row - 24, self.data[self.row : self.row + 24]),
            "duplicate symbol",
        )

    def test_wrong_binding_size(self):
        self.bad(
            edit(self.data, self.row + 16, struct.pack("<Q", 0x1300)), "unknown BINDING"
        )
        self.bad(
            edit(self.data, self.row + 16, struct.pack("<Q", 0x14F8)),
            "GOT or live read",
        )

    def test_wrong_relocation(self):
        pos = target(self.data, self.sec, ".rela.dyn", 8, self.r.binding)
        self.bad(
            edit(self.data, pos + 16, struct.pack("<Q", self.r.binding + 8)),
            "GOT relocation",
        )

    def test_x86_live_and_stores(self):
        s = self.sec[".text"]
        for index, table in enumerate(TABLES):
            base = self.r.initializers[index] - s["va"] + s["off"]
            live = self.data.index(b"\x0f\xb6\x88\xe8\x12\0\0", base, base + 64)
            store = self.data.index(b"\x0f\x11\x80", base, base + 64)
            self.bad(edit(self.data, live + 3, b"\xe9"), f"{table} .*GOT or live read")
            self.bad(edit(self.data, store + 3, b"\x00"), f"wrong {table} writes")

    def test_wrong_guard_direction(self):
        s = self.sec[".text"]
        p = self.r.initializers[0] - s["va"] + s["off"]
        guard = self.data.index(b"\x84\xc9\x74", p, p + 64)
        self.bad(edit(self.data, guard + 2, b"\x75"), "unexpected live guard")

    def test_lazy_discriminant(self):
        data = self.linux["lazy"].read_bytes()
        r = player_layout(data)
        s = next(s for s in elf_sections(data) if s["name"] == ".text")
        p = r.initializers[2] - s["va"] + s["off"]
        # Same write ranges and BINDING size, but a different Option discriminant.
        pos = data.index(b"\x48\xc7\x80\x68\x13\0\0\1\0\0\0", p, p + 64)
        self.bad(edit(data, pos + 7, b"\x02"), "unexpected scene contents")

    def test_android_register_offset(self):
        data = self.android.read_bytes()
        r = player_layout(data)
        s = next(s for s in elf_sections(data) if s["name"] == ".text")
        p = r.initializers[0] - s["va"] + s["off"]

        def mov(value):
            return struct.pack("<I", 0x52800009 | value << 5)

        pos = data.index(mov(0x12E8), p, p + 64)
        self.bad(edit(data, pos, mov(0x12E9)), "GOT or live read")
        pos = data.index(mov(0x1268), p, p + 64)
        self.bad(edit(data, pos, mov(0x1260)), "wrong core writes")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for flag in ("eager", "lazy", "android"):
        p.add_argument("--" + flag, type=Path, required=True)
    args = p.parse_args()
    Guard.linux = {"eager": args.eager, "lazy": args.lazy}
    Guard.android = args.android
    unittest.main(argv=[p.prog], verbosity=2)
