"""Watch the same hat insertion under two 2.0.60 macOS architectures."""

import struct
from unittest.mock import patch

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm
from unicorn import x86_const as x86
import argparse
from macos_machine import MachMachine
from resource_oracle import construct
from macos_resource_check import mach_construct
from macos_symbols import images
from texture_storage import SEEDS, ENTRIES, snapshot, eq, texture_records, Original


class Observed(MachMachine):
    def __init__(self, image):
        super().__init__(image)
        self.entries = {}
        self.active = None

        def add(pc, fn):
            self.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)

        if self.arm:
            start, ret, groups, end = 0xAADC4, 0xAAE08, [0xAAE38, 0xAAF0C], 0xAAF88
            base, name, handle = self.args[:3]
            off, slot = arm.UC_ARM64_REG_X26, arm.UC_ARM64_REG_X12
        else:
            start, ret, groups, end = 0x10A2C0, 0x10A301, [0x10A34E], 0x10A4FB
            base, name, handle = self.args[1:4]
            off, slot = x86.UC_X86_REG_R14, x86.UC_X86_REG_R11

        def begin(u, *_):
            i = u.reg_read(handle) - 0x1000
            key = u.reg_read(name)
            eq(self.rd(self.rq(key + 8), self.rq(key + 16)).decode(), ENTRIES[i - 1]["key"])
            table = u.reg_read(base)
            ctrl, mask = struct.unpack("<2Q", self.rd(table, 16))
            before = self.rd(ctrl, mask + 1) if mask else b""
            self.active = self.entries[i] = [before, [], None, None]

        def hashed(u, *_):
            self.active[2] = u.reg_read(self.result)

        def group(u, *_):
            self.active[1].append(u.reg_read(off))

        def inserted(u, *_):
            self.active[3] = u.reg_read(slot)

        add(start, begin)
        add(ret, hashed)
        for p in groups:
            add(p, group)
        add(end, inserted)


def compare():
    o = Original()
    parts = images()
    for seed in SEEDS:
        main = snapshot(o.vm, o.run(seed))[0]
        all_entries = {}
        for name, image in parts.items():
            with patch("macos_resource_check.MachMachine", Observed):
                v, obj, paths = mach_construct(image, False, seed)
            eq(texture_records(v, obj, paths, seed), ENTRIES)
            tables = snapshot(v, obj - 24)[0]
            differences = {k for k in tables if tables[k] != main[k]}
            want = {432} if name == "arm64" and seed == SEEDS[-1] else set()
            eq(differences, want)
            if want:
                eq(
                    [
                        i
                        for i, (a, b) in enumerate(
                            zip(main[432][0][-1], tables[432][0][-1], strict=True)
                        )
                        if a != b
                    ],
                    [24, 25, 28, 31],
                )
            if name == "arm64":
                android, other, paths = construct(True, False, seed)
                eq(texture_records(android, other, paths, seed), ENTRIES)
                eq(snapshot(android, other - 24)[0], tables)
            print(
                f"{seed:#x}",
                name,
                "matches Android" if name == "arm64" else "matches Linux",
                "physical differences vs Linux",
                sorted(differences),
            )
            eq(sorted(v.entries), list(range(21, 89)))
            all_entries[name] = v.entries
        x, a = all_entries["x86_64"], all_entries["arm64"]
        eq([x[i][2] for i in x], [a[i][2] for i in x])
        changed = [i for i in x if x[i][3] != a[i][3]]
        if seed != SEEDS[-1]:
            eq(changed, [])
            continue
        eq(changed, [85, 86, 87, 88])
        eq(ENTRIES[84]["key"], "mad_hair")
        before = x[85][0]
        eq(a[85][0], before)
        eq([i for i, b in enumerate(before) if b >= 128], [0, 1, 2, 3, 24, 25, 28, 31])
        eq(x[85][1:], [[7, 23], 0x1D2725A87B7EC607, 24])
        eq(a[85][1:], [[7, 15, 31], 0x1D2725A87B7EC607, 31])
        print("mad_hair", x[85][1:], a[85][1:])
    print("OK")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.parse_args()
    if not __debug__:
        raise RuntimeError("resource_oracle requires Python assertions")
    compare()
