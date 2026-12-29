#!/usr/bin/env python3
"""Read the Linux and Android end-turn gates. Original binaries stay local.

Runs only the two indicated ranges per image. Calls to get_alive_teams and
get_alive are replaced by their supplied return values, not counted as evidence.
Input turn counts are *after* the increment. Run from the repository root.
"""

import argparse
from collections import Counter
import hashlib
import itertools
from pathlib import Path
import struct

from unicorn import UC_ARCH_ARM64, UC_ARCH_X86, UC_MODE_64, UC_MODE_ARM, Uc
from unicorn.arm64_const import (
    UC_ARM64_REG_PC,
    UC_ARM64_REG_X0,
    UC_ARM64_REG_X1,
    UC_ARM64_REG_X19,
    UC_ARM64_REG_X20,
    UC_ARM64_REG_X23,
    UC_ARM64_REG_X26,
)
from unicorn.x86_const import (
    UC_X86_REG_RAX,
    UC_X86_REG_RBX,
    UC_X86_REG_RDX,
    UC_X86_REG_R15,
    UC_X86_REG_RIP,
)

GSM, CELL = 0x800000, 0x801000
VALUES = (0, 1, 2, 3, 4, 5, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFE, 0xFFFFFFFF)
LINUX = ("game", "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187")
ANDROID = (
    "steam/android-2.0.60",
    "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
)
BOOL = (0, 1)


def check(ok, data):
    if not ok:
        raise ValueError(data)


def machine(arm):
    subdir, expected = ANDROID if arm else LINUX
    data = (Path(".reference") / subdir / "libgraphwarrust.so").read_bytes()
    check(hashlib.sha256(data).hexdigest() == expected, subdir)
    arch, mode, base, delta = (
        (UC_ARCH_ARM64, UC_MODE_ARM, 0x4AB000, 0x4000)
        if arm
        else (UC_ARCH_X86, UC_MODE_64, 0x475000, 0x1000)
    )
    u = Uc(arch, mode)
    u.mem_map(base, 0x1000)
    u.mem_write(base, data[base - delta : base - delta + 0x1000])
    u.mem_map(GSM, 0x2000)
    return u


def branch(u, pc, start, ends):
    u.reg_write(pc, start)
    for _ in range(15):
        at = u.reg_read(pc)
        if at in ends:
            return ends[at]
        u.emu_start(at, 0, count=1)
    raise ValueError(f"no expected exit from {start:#x}")


def run(arm):
    u = machine(arm)
    if arm:
        pc, first, second = UC_ARM64_REG_PC, UC_ARM64_REG_X0, UC_ARM64_REG_X1
        state, count, cell = UC_ARM64_REG_X19, UC_ARM64_REG_X23, UC_ARM64_REG_X26
        start, stop, resume = 0x4ABC60, 0x4ABC7C, 0x4ABC80
        exits = {0x4ABD94: "ending", 0x4ABF5C: "advance", 0x4ABC98: "scan"}
        after_alive, ticks = 0x4ABD4C, {0x4ABE5C: "revive", 0x4ABD60: "next"}
        u.reg_write(UC_ARM64_REG_X20, CELL)
    else:
        pc, first, second = UC_X86_REG_RIP, UC_X86_REG_RAX, UC_X86_REG_RDX
        state, count, cell = UC_X86_REG_RBX, UC_X86_REG_R15, UC_X86_REG_R15
        start, stop, resume = 0x475A5E, 0x475A72, 0x475A77
        exits = {0x475BAC: "ending", 0x475D7E: "advance", 0x475A9E: "scan"}
        after_alive, ticks = 0x475B88, {0x475C79: "revive", 0x475B94: "next"}

    totals = Counter()
    u.reg_write(state, GSM)
    for row in itertools.product(VALUES, VALUES, BOOL, BOOL, BOOL, BOOL):
        n, limit, has_limit, a, b, flag = row
        u.mem_write(GSM + 0xC8, struct.pack("<II", has_limit, limit))
        u.mem_write(GSM + 0x11D, bytes([flag]))
        u.mem_write(CELL + 16, struct.pack("<Q", (1 << 64) - 1))
        u.reg_write(count, n)
        u.emu_start(start, stop, count=10)
        check(u.reg_read(pc) == stop, row)
        limit_hit = bool(has_limit and n >= limit)
        if arm:
            check(u.reg_read(count) == limit_hit, row)
            check(u.mem_read(CELL + 16, 8) == bytes(8), row)
        u.reg_write(first, a)
        u.reg_write(second, b)
        got = branch(u, pc, resume, exits)
        expected = (
            "ending" if limit_hit or not (a and b) else ("scan" if flag else "advance")
        )
        check(got == expected, (row, got, expected))
        totals[got] += 1
        if a and b and flag and bool(n & 1) != limit_hit:
            totals["parity_wrong"] += 1

    # Exercise the earlier projection's noncanonical bit patterns on the real
    # instructions only. Neither field can be 2 in a valid Rust object.
    for raw_limit, flag, wanted in ((2, 1, "scan"), (0, 2, "advance")):
        u.mem_write(GSM + 0xC8, struct.pack("<II", raw_limit, 1))
        u.mem_write(GSM + 0x11D, bytes([flag]))
        u.mem_write(CELL + 16, struct.pack("<Q", (1 << 64) - 1))
        u.reg_write(count, 2)
        u.emu_start(start, stop, count=10)
        check(u.reg_read(pc) == stop, raw_limit)
        u.reg_write(first, 1)
        u.reg_write(second, 1)
        got = branch(u, pc, resume, exits)
        check(got == wanted, (raw_limit, flag, got, wanted))
        totals["noncanonical"] += 1

    for value, alive in enumerate(("next", "revive", "next")):
        u.mem_write(CELL + 16, struct.pack("<Q", 1))
        u.reg_write(cell, CELL)
        u.reg_write(first, value)
        got = branch(u, pc, after_alive, ticks)
        check(got == alive and u.mem_read(CELL + 16, 8) == bytes(8), (value, got))
        totals["alive_cases"] += 1
    check(
        totals == Counter(
            ending=1310, advance=145, scan=145, parity_wrong=97, alive_cases=3, noncanonical=2,
        ),
        totals,
    )
    return totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    x86, a64 = run(False), run(True)
    check(x86 == a64, (x86, a64))
    print("Linux and Android per image", dict(x86))
