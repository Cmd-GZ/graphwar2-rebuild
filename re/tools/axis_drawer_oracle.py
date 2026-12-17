#!/usr/bin/env python3
"""Run the four original AxisDrawer::draw entries. Capture calls, not pixels.

Replace only the gdext base borrow, cast, drop, get_size and canvas calls.
No OS services, assets or Godot process. Darwin runs individual functions
with the original __TEXT at slide 0. This is not an application loader.
"""
import struct

from unicorn import Uc, UC_ARCH_ARM64, UC_ARCH_X86, UC_MODE_ARM, UC_MODE_64, UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from macos_symbols import images
from module_container_oracle import AndroidOracle

OUT = ROOT / "fixtures/axis_drawer_truth.jsonl"
NAME = ("<graphwarrust::axis_drawer::AxisDrawer as "
        "godot_core::gen::classes::control::re_export::IControl>::draw")
# Entry, borrow, cast, drop, size, transform, rect, line.
TARGETS = {
    "linux": (0x4e05b0, 0x4dd7e0, 0x4066c0, 0x47fb90, 0x8925f0, 0x8ad940, 0x8ac350, 0x8abff0),
    "android": (0x43b400, 0x439094, 0x383138, 0x4b490c, 0x7d7994, 0x7e8aa0, 0x7e77f0, 0x7e7528),
    "x86_64": (0x128650, 0x132fc0, 0x69ac0, 0x196080, 0x4f11e0, 0x4f7e40, 0x4f66d0, 0x4f6340),
    "arm64": (0x16ab6c, 0x1738f0, 0x5a90c, 0x378d0, 0x454c78, 0x43d030, 0x43bd70, 0x43baac),
}
STACK = 0x38000000
NODE = STACK + 0x1000
STOP = STACK + 0x2000
TOP = STACK + 0xf000


class Drawer:
    def __init__(self, system, image):
        self.arm = system in ("arm64", "android")
        self.entry, *calls = TARGETS[system]
        if system in ("linux", "android"):
            self.uc = image.uc
            if system == "linux":
                assert [image.rq(slot) for slot in (0x9bb000, 0x9bc018, 0x9bc028, 0x9bc228)] == calls[3:]
        else:
            assert image.one(NAME) == self.entry and all(addr in image.starts for addr in calls)
            self.uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM) if self.arm else Uc(UC_ARCH_X86, UC_MODE_64)
            self.uc.mem_map(0, (len(image.data) + 4095) & ~4095)
            self.uc.mem_write(0, image.data)
        self.uc.mem_map(STACK, 0x10000)
        self.pc = arm.UC_ARM64_REG_PC if self.arm else x86.UC_X86_REG_RIP
        self.fp = arm.UC_ARM64_REG_S0 if self.arm else x86.UC_X86_REG_XMM0
        self.args = ([arm.UC_ARM64_REG_X0 + i for i in range(5)] if self.arm else
                     [x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX,
                      x86.UC_X86_REG_RCX, x86.UC_X86_REG_R8])
        for pc, name in zip(calls, ("borrow", "cast", "drop", "size", "transform", "rect", "line")):
            self.uc.hook_add(UC_HOOK_CODE, self.record, name, begin=pc, end=pc)

    def record(self, uc, address, length, name):
        def fp(count):
            return [uc.reg_read(self.fp + i) & 0xffffffff for i in range(count)]

        def words(ptr):
            return list(struct.unpack("<4I", uc.mem_read(ptr, 16)))

        a = [uc.reg_read(reg) for reg in self.args]
        if name == "size":
            for i, value in enumerate(self.size):
                uc.reg_write(self.fp + i, value)
        elif name == "transform":
            self.ops.append([name, *fp(5)])
        elif name == "rect":
            self.ops.append([name, *words(a[1]), *words(a[2]), a[3] & 1, *fp(1), a[4] & 1])
        elif name == "line":
            self.ops.append([name, *fp(4), *words(a[1]), *fp(5)[4:], a[2] & 1])
        if self.arm:
            uc.reg_write(self.pc, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            uc.reg_write(self.pc, int.from_bytes(uc.mem_read(sp, 8), "little"))

    def draw(self, mode, size):
        self.ops = []
        self.size = list(struct.unpack("<II", struct.pack("<ff", *size)))
        u = self.uc
        u.mem_write(NODE, bytes(24) + bytes([mode]))
        u.reg_write(self.args[0], NODE)
        if self.arm:
            u.reg_write(arm.UC_ARM64_REG_SP, TOP)
            u.reg_write(arm.UC_ARM64_REG_LR, STOP)
        else:
            u.reg_write(x86.UC_X86_REG_RSP, TOP - 8)
            u.mem_write(TOP - 8, struct.pack("<Q", STOP))
        u.emu_start(self.entry, STOP, count=100_000)
        assert u.reg_read(self.pc) == STOP
        assert [row[0] for row in self.ops[:2]] == ["transform", "rect"]
        assert all(row[0] == "line" for row in self.ops[2:])
        return self.ops


def rows():
    sources = {"linux": LinuxOracle(), "android": AndroidOracle(), **images()}
    drawers = {name: Drawer(name, image) for name, image in sources.items()}
    result = []
    for mode, size in [(i, (1702, 914)) for i in (0, 1, 2, 3, 4, 255)] + [
            (0, (0, 0)), (1, (781.25, 612.5))]:
        ops = drawers["linux"].draw(mode, size)
        for name, drawer in drawers.items():
            if name != "linux":
                other = drawer.draw(mode, size)
                assert other == ops, (mode, size, name, len(ops), len(other),
                                     next(((a, b) for a, b in zip(ops, other) if a != b), None))
        result.append(dict(mode=mode, size=size, ops=ops))
    return result


if __name__ == "__main__":
    write = fixture_mode(__doc__)
    jsonl(OUT, rows(), write)
