#!/usr/bin/env python3
"""Observe the owned input up to Regex::new. Keep both real Rust replacements."""

import argparse
import hashlib
import re
import struct
import subprocess
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_X0
from unicorn.x86_const import UC_X86_REG_RCX, UC_X86_REG_RDI, UC_X86_REG_RDX, UC_X86_REG_RIP, UC_X86_REG_RSI

import crossarch_emu as ce
from linux_oracle import emu

PATTERN = rb"[0-9]*\.?[0-9]+|\(|\)|x|y'|y|\+|-|\*|/|\^|sqrt|log|abs|sin|cos|tan|ln|n|exp|e"
CASES = (
    "x", "PI", "π", "X+Y", "PI+π", "Sin(PI)", "2PI+3π+X", "Y'+Pi/2+Cos(π)",
    "PI+π+Sin(X)+Cos(X)+Y'+.125+Abs(Y)-TAN(X)",
    *(("X+" * 14) + name for name in ("X+X", "X+PI", "X+2PI")),
    "ln(PI)*exp(X)+sqrt(X)+X^2+1234.625 / 3.125",
)
ORIG = {
    False: ("9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187", 0x4ED670, 0x4ED898),
    True: ("8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df", 0x446C4C, 0x446E14),
}


def check(ok, detail):
    if not ok:
        raise AssertionError(detail)


def sites(path, original, arm):
    if original:
        sha, new, stop = ORIG[arm]
        check(hashlib.sha256(path.read_bytes()).hexdigest() == sha, path)
        return new, {new}, stop
    nm = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
    functions = {}
    for line in nm.splitlines():
        address, _, name = line.split(" ", 2)
        name = re.sub(r"::h[0-9a-f]+$", "", name.replace("<", "").replace(">", ""))
        owner = "gw2_rebuild::math_function::"
        if name.startswith(owner):
            short = name[len(owner):]
            if short in ("MathFunction::new", "MathFunction::create_regular_notation_tokens", "normalize"):
                check(short not in functions, short)
                functions[short] = int(address, 16)
    return functions["MathFunction::new"], set(functions.values()), None


def calls(vm, starts, arm):
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    # Only consider the caller and its normalization helpers up to Regex::new.
    hits = []
    regex = []
    for start in starts:
        has_len = False
        for pc, size, op, arg in md.disasm_lite(vm.rd(start, 0x400), start):
            if op in ("mov", "movz") and arg in ("edx, 0x4d", "w1, #0x4d"):
                has_len = True
            elif op in ("bl", "blr", "call"):
                if has_len:
                    regex.append(pc)
                    break
                hits.append((pc, size))
            elif op == "ret":
                break
    check(len(regex) == 1, regex)
    return hits, regex[0]


def run(path, *, original=False, previous=False):
    path = Path(path)
    arch = struct.unpack_from("<H", path.read_bytes(), 18)[0]
    check(arch in (62, 183), path)
    arm = arch == 183
    new, starts, known = sites(path, original, arm)
    if arm:
        vm = ce.A64(str(path))
    else:
        original_path = emu.SO
        try:
            emu.SO = str(path)
            vm = emu.Emu()
        finally:
            emu.SO = original_path
    hits, stop = calls(vm, starts, arm)
    check(not original or stop == known, (stop, known))
    reg = tuple(UC_ARM64_REG_X0 + i for i in range(4)) if arm else (
        UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX, UC_X86_REG_RCX
    )
    pc_reg = UC_ARM64_REG_PC if arm else UC_X86_REG_RIP
    active = {}
    args = {}
    seen = []
    slots = []
    header = vm.alloc(24)
    output = vm.alloc(24)

    def descriptor(p):
        return struct.unpack("<QQQ", vm.rd(p, 24))

    def before(uc, pc, size, _):
        dest, data, n, needle = map(uc.reg_read, reg)
        if data != buffers[-1][1] or n != buffers[-1][2]:
            return
        step = len(buffers) - 1
        check(step in (0, 1) and not active, (pc, step))
        check(vm.rd(needle, 2) == (b"pi", "π".encode())[step], (pc, needle))
        check(vm.rd(data, n) == expected[step], (pc, data, n))
        active[pc + size] = dest
        args[pc] = step
        seen.append("pi" if step == 0 else "π")
        if step == 1:
            slots.append(descriptor(header) == buffers[-1])

    def after(uc, pc, *_):
        if pc not in active:
            return
        h = descriptor(active.pop(pc))
        cap, p, n = h
        check(0 < n <= cap and vm.rd(p, n) == expected[len(buffers)], (pc, h))
        check(p not in [b[1] for b in buffers], (pc, h))
        buffers.append(h)

    # Observe calls to free. The emulator does not recycle these blocks.
    imported = vm._do_import

    def record(name):
        if (name if arm else vm.imports[name]) == "free":
            data = vm.uc.reg_read(reg[0])
            freed = [i for i, b in enumerate(buffers) if b[1] == data]
            check(len(freed) == 1, (name, data, buffers))
            seen.append(f"free{freed[0]}")
        return imported(name)

    vm._do_import = record
    for pc, n in hits:
        vm.uc.hook_add(UC_HOOK_CODE, before, begin=pc, end=pc)
        vm.uc.hook_add(UC_HOOK_CODE, after, begin=pc + n, end=pc + n)
    def regex_call(uc, pc, *_):
        seen.append("regex")
        if not arm:
            uc.emu_stop()

    vm.uc.hook_add(UC_HOOK_CODE, regex_call, begin=stop, end=stop)

    rewrites = 0
    for i, case in enumerate(CASES):
        src = case.encode()
        lower = src.lower()
        first = lower.replace(b"pi", b"n")
        expected = [lower, first, first.replace("π".encode(), b"n")]
        cap = len(src) + (i % 3) * 11
        p = vm.alloc(cap)
        vm.wr(p, src)
        buffers = [(cap, p, len(src))]
        vm.wr(header, struct.pack("<QQQ", *buffers[0]))
        seen.clear()
        slots.clear()
        if arm:
            vm.call(new, (header,), sret=output, max_steps=300_000, stop_at=stop)
        else:
            vm.call(new, [output, header], max_steps=300_000)
        check(vm.uc.reg_read(pc_reg) == stop, (case, stop))
        argp, n = map(vm.uc.reg_read, reg[:2] if arm else reg[1:3])
        check(n == len(PATTERN) and vm.rd(argp, n) == PATTERN, "regex pattern")
        check(len(buffers) == 3 and not active, case)
        slots.append(descriptor(header) == buffers[2])
        desired = ["pi", "π", "free1", "free0"] if previous else ["pi", "free0", "π", "free1"]
        desired.append("regex")
        check(seen == desired, (case, seen, desired))
        check(len(slots) == 2, slots)
        if previous:
            check(slots == [False, False], (case, slots))
        else:
            check(slots == [True, True], (case, slots))
        rewrites += sum(slots)
    check(list(args.values()) == [0, 1], path)
    print(path, f"new={new:#x}", "replace", *(hex(p) for p in args), f"regex={stop:#x}",
          len(CASES), "cases", seen, f"slot={rewrites}/{len(CASES) * 2}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--player", type=Path, action="append", default=[])
    opts = parser.parse_args()
    for img in (ce.SO_LINUX, ce.SO_ANDROID):
        run(img, original=True)
    for img in opts.previous:
        run(img, previous=True)
    for img in opts.player:
        run(img)


if __name__ == "__main__":
    main()
