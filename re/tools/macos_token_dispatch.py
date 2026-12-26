#!/usr/bin/env python3
"""Check the Darwin token dispatch against both pinned 2.0.60 Mach-O slices.
With --check, no Apple libm is executed. Its seven imported functions are intercepted at
the actual stubs with a sentinel return value. The panic path stops at
panic_fmt before unwinding. Requires GNU c++filt, llvm-objdump and Unicorn.
Use --host-libm on a Mac to measure those math calls separately.
"""

from __future__ import annotations
import argparse
import collections
import ctypes
import math
import sys
import json
import re
import struct
import subprocess
from pathlib import Path

IMPORTS = {
    8: "_pow",
    10: "_log10",
    11: "_log",
    12: "_exp",
    14: "_sin",
    15: "_cos",
    16: "_tan",
}


def check(value, why):
    if not value:
        raise ValueError(why)


def run(image, rows):
    from unicorn import UC_HOOK_CODE
    from unicorn import arm64_const as arm, x86_const as x86
    from macos_machine import MachMachine, END, STACK

    vm = MachMachine(image)
    entry = image.one("<graphwarrust::math_function::MathFunction>::evaluate_token")
    imports = subprocess.check_output(
        ["llvm-objdump", "--macho", "--indirect-symbols", "-"], input=image.data
    ).decode()
    stubs = imports.split("(__TEXT,__stubs)")[1].split("Indirect symbols")[0]
    hits = []
    d0 = arm.UC_ARM64_REG_D0 if vm.arm else x86.UC_X86_REG_XMM0
    d1 = arm.UC_ARM64_REG_D1 if vm.arm else x86.UC_X86_REG_XMM1

    def bits(reg):
        return vm.uc.reg_read(reg) & 0xFFFFFFFFFFFFFFFF

    def inspect(uc, pc, size, name):
        hits.append((pc, name, bits(d0), bits(d1)))
        if vm.arm:
            check(uc.reg_read(arm.UC_ARM64_REG_LR) == END, "no tail branch")
        else:
            loc = uc.reg_read(vm.sp)
            check(vm.rq(loc) == END, "no tail jump")
            uc.reg_write(vm.sp, loc + 8)
        uc.reg_write(d0, 0x40080000ABCDEF01)
        uc.reg_write(vm.pc, END)

    for addr, name in re.findall(r"^(0x\w+)\s+\d+\s+(\S+)$", stubs, re.M):
        if name in IMPORTS.values():
            pc = int(addr, 16)
            vm.uc.hook_add(UC_HOOK_CODE, inspect, name, begin=pc, end=pc)
    # These are slice addresses. images() rejects other binaries.
    panic, fmt = (0x4E2CC8, 0xC806C) if vm.arm else (0x5B1E70, 0xE4BC0)
    panic_tags = []

    def inspect_panic(uc, pc, size, unused):
        template, args, loc = [uc.reg_read(r) for r in vm.args[:3]]
        check(vm.rd(template, 17) == b"\x0eInvalid token \xc0\x00", "panic template")
        check(vm.rq(vm.rq(args)) == tok and vm.rq(args + 8) == fmt, "panic argument")
        check(
            vm.rd(vm.rq(loc), vm.rq(loc + 8)) == b"src/math_function.rs", "panic source"
        )
        check(struct.unpack("<II", vm.rd(loc + 16, 8)) == (184, 24), "panic location")
        panic_tags.append(vm.rq(tok))
        uc.emu_stop()

    vm.uc.hook_add(UC_HOOK_CODE, inspect_panic, begin=panic, end=panic)
    counts = collections.Counter()
    n = 0
    for i, row in enumerate(rows, 1):
        tag = row["tag"]
        a, b = (int(row[x], 16) for x in ("a", "b"))
        tok = vm.alloc(16)
        vm.wr(tok, struct.pack("<QQ", tag, int(row["payload"], 16)))
        hits.clear()
        vm.uc.reg_write(d0, a)
        vm.uc.reg_write(d1, b)
        if tag >= 18:
            vm.uc.reg_write(vm.args[0], tok)
            if vm.arm:
                vm.uc.reg_write(vm.sp, STACK)
                vm.uc.reg_write(arm.UC_ARM64_REG_LR, END)
            else:
                vm.wq(STACK - 8, END)
                vm.uc.reg_write(vm.sp, STACK - 8)
            vm.uc.emu_start(entry, END, count=80)
            check(
                not hits and row["value"] == "panic" and vm.uc.reg_read(vm.pc) == panic,
                "panic branch",
            )
            continue
        vm.invoke(entry, tok, max_steps=80)
        if tag in IMPORTS:
            check(len(hits) == 1, str((i, tag, hits)))
            pc, name, x, y = hits[0]
            check(name == IMPORTS[tag] and x == a and (tag != 8 or y == b), (i, hits))
            check(bits(d0) == 0x40080000ABCDEF01, "result changed")
            counts[tag, hex(pc), name] += 1
        else:
            check(not hits, (i, tag, hits))
            expected = int(row["value"], 16)
            if expected & 0x7FFFFFFFFFFFFFFF > 0x7FF0000000000000:
                check(
                    bits(d0) & 0x7FFFFFFFFFFFFFFF > 0x7FF0000000000000,
                    (i, tag, "NaN expected"),
                )
            else:
                check(expected == bits(d0), (i, tag, hex(expected), hex(bits(d0))))
            n += 1
    check(
        len(counts) == 7 and all(k == 4 for k in counts.values()) and n == 52,
        "incomplete fixture",
    )
    check(panic_tags == [18, 19], "missing panic paths")
    print(
        image.arch,
        hex(entry),
        n,
        "non-external rows",
        sum(counts.values()),
        "stub calls",
        len(panic_tags),
        "panic rows",
    )
    for key in sorted(counts):
        print(*key, counts[key])


def cases():
    fixture = (
        Path(__file__).resolve().parents[1] / "fixtures/function_token_truth.jsonl"
    )
    rows = [
        json.loads(line) for line in fixture.read_text(encoding="utf-8").splitlines()
    ]
    expected = {tag: 4 for tag in range(17)}
    expected.update({17: 12, 18: 1, 19: 1})
    check(
        collections.Counter(r["tag"] for r in rows) == expected,
        "unexpected token cases",
    )
    check(
        len({(r["tag"], r["a"], r["b"], r["payload"]) for r in rows}) == 82,
        "repeated token cases",
    )
    return rows


def host_math(rows, library):
    """Measure the exact 28 calls. Keep Linux bits and NaN classification separate."""
    differences = []
    for index, row in enumerate(rows, 1):
        tag = row["tag"]
        if tag not in IMPORTS:
            continue
        name = IMPORTS[tag][1:]
        call = getattr(library, name)
        keys = ("a", "b") if tag == 8 else ("a",)
        call.argtypes = [ctypes.c_double] * len(keys)
        call.restype = ctypes.c_double
        args = [struct.unpack(">d", bytes.fromhex(row[key]))[0] for key in keys]
        value = call(*args)
        actual = struct.pack(">d", value).hex()
        expected = struct.unpack(">d", bytes.fromhex(row["value"]))[0]
        if actual != row["value"]:
            detail = (
                "NaN bits"
                if math.isnan(value) and math.isnan(expected)
                else "different"
            )
            differences.append(
                f"row {index} {name} {detail} {actual} vs {row['value']}"
            )
    return differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--check", action="store_true", help="verify both supplied Mach-O slices"
    )
    action.add_argument(
        "--host-libm", action="store_true", help="measure host math on macOS only"
    )
    args = parser.parse_args()
    check(__debug__, "run without -O to retain loader checks")
    rows = cases()
    if args.host_libm:
        check(sys.platform == "darwin", "requires a macOS host")
        from native_ci import annotate, summary

        diff = host_math(rows, ctypes.CDLL("/usr/lib/libSystem.B.dylib"))
        note = (
            f"Darwin math compared to Linux fixture, {len(diff)} of 28 results differ"
        )
        if diff:
            note += ". " + ", ".join(diff)
        annotate("notice", note)
        summary(note + ". Host measurement only. No original game loaded.")
        return
    from macos_symbols import images

    libraries = images()
    check(set(libraries) == {"x86_64", "arm64"}, "missing architecture")
    for image in libraries.values():
        run(image, rows)


if __name__ == "__main__":
    main()
