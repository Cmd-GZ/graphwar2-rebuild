#!/usr/bin/env python3
"""Execute GraphwarPlane::init on the Linux and Android exports.
Only the Godot calls and the thread-local hash seed provider are stubbed.
"""
import struct
import subprocess

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

from unicorn.x86_const import UC_X86_REG_RCX as CX, UC_X86_REG_R8 as R8, UC_X86_REG_RDX as DX

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, MAGIC, a64c
from plane_state_oracle import GodotCalls


CONSTRUCTORS = (
    (0x449fa0, 0x47ed1c, "AxisDrawer"),
    (0x44a2d0, 0x47e9f4, "EntityDrawer"),
    (0x44a930, 0x47f35c, "EffectDrawer"),
)


def verify_classes(android):
    symbols = subprocess.check_output(["nm", "-C", android.so], text=True).splitlines()
    for _, pc, name in CONSTRUCTORS:
        page, offset = Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(android.rd(pc + 24, 8), pc + 24)
        assert page.mnemonic == "adrp" and offset.mnemonic == "add"
        address = sum(int(i.op_str.split("#")[-1], 0) for i in (page, offset))
        assert any(line.startswith(f"{address:016x} ") and f"::{name} as " in line
                   and line.endswith("::class_id::CLASS_ID") for line in symbols)


class Init(GodotCalls):
    def __init__(self, emu):
        super().__init__(emu)
        self.scene = emu.alloc(0x110)
        self.base = emu.alloc(24)
        self.seed = emu.alloc(16)
        emu.wr(self.base, struct.pack('<3Q', emu.alloc(24), 10, 11))
        emu.wr(self.seed, struct.pack('<2Q', 808, 17))
        self.hook(0x420740, 0x4b8810, self.create_line)
        self.hook(0x407840, 0x382d10, lambda: None)
        self.hook(0x45c1a0, 0x47af2c, self.line_args)
        self.hook(0x4af7e0, 0x393b74, lambda: self.seed)
        for i, (lx, arm, _) in enumerate(CONSTRUCTORS):
            self.hook(lx, arm, lambda i=i: self.create(i))
        for lx, arm in [(0x4066c0, 0x383138), (0x406d20, 0x382634), (0x407030, 0x38283c), (0x406520, 0x382ba4)]:
            self.hook(lx, arm, lambda: None)
        for lx, arm in [(0x45c3c0, 0x47b848), (0x45bf30, 0x47b164), (0x45bcc0, 0x47babc)]:
            self.hook(lx, arm, self.child_args)
        for slot, arm, fn in (
            (0x9bbf90, 0x7b76c4, lambda: None),
            (0x9bbf98, 0x7b6f68, lambda: self.row['points'].append(self.e.rq(self.arg(0)))),
            (0x9bb260, 0x7c980c, self.child),
            (0x9bc030, 0x7d7018, self.clip),
            (0x9bc038, 0x7e6664, self.get_z),
            (0x9bb028, 0x7e6b40, self.set_z),
            (0x9bb220, 0x7b8230, self.packed),
            (0x9bb228, 0x7bb5ec, self.image),
        ):
            self.hook(None if self.arm else emu.rq(slot), arm, fn)

    def create(self, index):
        key = 21 + index
        self.e.wr(self.out(), struct.pack('<3Q', key, key + 100, key + 200))
        self.row['created'].append(CONSTRUCTORS[index][2])

    def child_args(self):
        self.add_args(24)

    def create_line(self):
        self.uc.reg_write(a64c.UC_ARM64_REG_X1 if self.arm else DX, 124)
        return 24

    def line_args(self):
        self.add_args(16)

    def add_args(self, size):
        self.e.wr(self.out(), self.e.rd(self.arg(1), size))
        if self.arm:
            self.e.wr(self.out() + 24, struct.pack('<QIB', self.arg(0), 0, 0))

    def child(self):
        assert self.arg(2) == 0
        self.row['children'].append([self.e.rq(self.arg(0)), self.e.rq(self.arg(1))])

    def clip(self):
        self.row['clip'] = [self.e.rq(self.arg(0)), self.arg(1) & 255]

    def get_z(self):
        self.row['reads'].append(self.e.rq(self.arg(0)))
        return self.z & 0xffffffff

    def set_z(self):
        self.row['z'].append([self.e.rq(self.arg(0)), signed(self.arg(1))])

    def packed(self):
        self.e.wr(self.arg(0), struct.pack('<2Q', 333, 444))

    def image(self):
        self.row['image'] = ([self.arg(i) for i in range(4)] if self.arm else
                             [self.arg(1), self.arg(2), self.uc.reg_read(CX), self.uc.reg_read(R8)])
        self.e.wr(self.out(), struct.pack('<3Q', 1, 777, 888))

    def run(self, z):
        e = self.e
        self.z = z
        e.wr(self.scene, b"\xa5" * 0x110)
        self.row = dict(plane_z=z, created=[], children=[], reads=[], z=[])
        if self.arm:
            e.call(0x4bd73c, [self.base], sret=self.scene, max_steps=100_000)
            assert self.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC
        else:
            e.invoke(0x4b7380, self.scene, self.base)
        plane = e.rd(self.scene, 0x110)
        assert plane[0x68:0x80] == e.rd(self.base, 24)
        # Before any update, both optional Gd handles are empty and the
        # FunctionDrawer map has no entries (RawTableInner::items).
        assert all(e.rq(self.scene + off) == 0 for off in (0, 0x18, 0x98))
        assert plane[0x30:0x50] == struct.pack('<4Q', 333, 444, 777, 888)
        assert plane[0xb0:0xc0] == e.rd(self.base + 8, 16)
        assert e.rq(self.scene + 0x60) == 1
        self.row['rect'] = list(struct.unpack('<4i', e.rd(e.rq(self.scene + 0x58), 16)))
        self.row['fields'] = [e.rq(self.scene + offs) for offs in (0xc8, 0xe0, 0xf8)]
        self.row['line_z'] = signed(e.rq(self.scene + 0xc0))
        self.row['points'] = []
        data = e.alloc(16)
        e.wr(data, struct.pack('<2d', 1.0, -3.0))
        self.row["line_stages"] = []
        for n in (0, 1):
            e.invoke(0x390b40 if self.arm else 0x498c70, self.scene + 0x80, 210, data, 1, n, 0xff00ff)
            self.row["line_stages"].append([len(self.row["children"]), len(self.row["points"])])
        return self.row


def signed(n):
    return ((n + 0x80000000) & 0xffffffff) - 0x80000000


def main():
    write = fixture_mode(__doc__)
    linux = Init(LinuxOracle())
    android = Init(AndroidOracle())
    verify_classes(android.e)
    rows = []
    for z in (0, -1, 10, -5):
        row = linux.run(z)
        assert row == android.run(z)
        rows.append(row)
    jsonl(ROOT / 'fixtures/plane_init_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
