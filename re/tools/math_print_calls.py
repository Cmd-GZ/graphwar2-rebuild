#!/usr/bin/env python3
"""Exercise to_string_recursive across user-supplied desktop and ARM64 samples."""

import argparse
import re
import struct
import subprocess
from hashlib import sha256
from pathlib import Path
from collections import defaultdict, Counter
from unicorn import UC_HOOK_MEM_WRITE, arm64_const as arm, x86_const as x86
from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from macos_symbols import MAC, DYLIB, Mach, slices, normalize_path
from macos_machine import load_segments
from parser_boundaries import REF, ANDROID, WIN, Side, machine, q, check
from constant_arguments import ConstantPrinter, samples
from function_string import watch, raw_tokens
from player_machine import DI, SI, DX, CX, SP, IP
from win_names import PE
from windows_pe_check import PE as Imports

MEM = {"memcpy", "memmove", "memset", "memcmp", "bcmp", "bzero", "__bzero"}
PTR = 0x10000000


def symbols(raw):
    rst = [
        (n, a)
        for n, a in raw
        if any(
            v in n
            for v in (
                "to_string_recursive",
                "rust_alloc",
                "rust_realloc",
                "rust_dealloc",
                "panic_fmt",
                "format_inner",
                "Display",
            )
        )
    ]
    lines = "\n".join(n for n, _ in rst) + "\n"
    names = subprocess.check_output(["c++filt", "--format", "rust"], text=True, input=lines).splitlines()
    result = defaultdict(set)
    for (_, addr), name in zip(rst, names, strict=True):
        result[re.sub(r"::h[0-9a-f]{16}$", "", normalize_path(name))].add(addr)
    return result


def externals(u, pairs):
    u.mem_map(PTR - 0x1000, 0x1000)
    dest = {}
    for pc, name in pairs:
        if name in MEM:
            run = PTR - 0x1000 + len(dest) * 16
            check(run < PTR, (pc, name))
            u.mem_write(pc, q(run))
            dest[run] = name
    return dest


def android(path, orig):
    image = Side(path, "android")
    e = image.elf
    digest = sha256(e.data).hexdigest()
    check(e.em == 183 and (not orig or digest == ANDROID), path)
    names = symbols((s["name"], s["value"]) for s in e.symtab() if s["type"] == 2)
    u = machine(True)
    end = max(s["addr"] + s["size"] for s in e.mapped)
    check(end < PTR - 0x2000)
    u.mem_map(0, (end + 4095) & -4096)
    for s in e.mapped:
        u.mem_write(s["addr"], e.data[s["offset"] : s["offset"] + s["size"]])
    for slot, (kind, addr) in image.rel.items():
        if kind == image.relk and slot + 8 <= end:
            u.mem_write(slot, q(addr))
    external = externals(u, image.gotmap.items())
    return "arm", u, names, external, digest


def windows(path, orig):
    dll = PE(path)
    digest = sha256(dll.data).hexdigest()
    check(dll.machine == 0x8664 and (not orig or digest == WIN["2.0.60"]), path)
    sec = dll.sec(".text")
    base = dll.image_base
    names = symbols(
        (name, base + sec["vaddr"] + off) for name, off, j, *_ in dll.symbols() if j == sec["idx"]
    )
    u = machine(False)
    pe = Imports(path)
    u.mem_map(base, (pe.size_of_image + 4095) & -4096)
    for s in dll.sections:
        if s["rawsize"]:
            u.mem_write(base + s["vaddr"], dll.data[s["rawptr"] : s["rawptr"] + s["rawsize"]])
    external = externals(u, ((base + slot, name) for _, name, slot in pe.imports()))
    return "win", u, names, external, digest


def darwin(arch, data):
    image = Mach(
        arch,
        data,
        extra_crates=(
            b"rust_alloc",
            b"rust_realloc",
            b"rust_dealloc",
            b"panic_fmt",
            b"format_inner",
            b"Display",
        ),
    )
    u = machine(arch == "arm64")
    load_segments(u, data)
    stubs = subprocess.check_output(
        ["llvm-objdump", "--macho", "--indirect-symbols", "-"], input=data
    ).decode()
    stubs = stubs.split("(__TEXT,__stubs)")[1].split("Indirect symbols")[0]
    external = {}
    for line in stubs.splitlines():
        cols = line.split()
        if len(cols) >= 3 and cols[-1][1:] in MEM:
            external[int(cols[0], 16)] = cols[-1][1:]
    return arch, u, image.names, external, sha256(data).hexdigest()


def images():
    yield "android", android(REF / "steam/android-2.0.60/libgraphwarrust.so", True)
    yield "windows", windows(REF / "windows/graphwarrust-2.0.60.dll", True)
    for arch, data in slices(MAC / DYLIB).items():
        yield "mac-" + arch, darwin(arch, data)


class View:
    """Present the observer with the same logical arguments for each ABI."""

    def __init__(self, guest, shifted=False):
        self.g = guest
        a = guest.args
        self.regs = dict(
            zip((DI, SI, DX, CX), (arm.UC_ARM64_REG_X8, *a[:3]) if shifted else a[:4], strict=True)
        )
        self.regs[IP] = guest.ip
        self.regs[SP] = guest.sp

    def reg_read(self, reg):
        g = self.g
        if reg == SP and g.arm:
            # The Linux hook reads the return address from this scratch slot.
            g.wr(PTR + 8, q(g.uc_native.reg_read(arm.UC_ARM64_REG_LR)))
            return PTR + 8
        return g.uc_native.reg_read(self.regs[reg])

    def reg_write(self, reg, val):
        self.g.uc_native.reg_write(self.regs[reg], val)

    def emu_start(self, start, stop, timeout):
        g = self.g
        if g.arm:
            g.uc_native.reg_write(arm.UC_ARM64_REG_LR, stop)
        g.uc_native.emu_start(start, stop, count=2_000_000)


class Guest:
    def __init__(self, u, arch, hidden):
        self.uc_native = u
        self.arm = arch in ("arm64", "arm")
        if self.arm:
            self.args = tuple(arm.UC_ARM64_REG_X0 + i for i in range(4))
            self.result = self.args[0]
            self.ip = arm.UC_ARM64_REG_PC
            self.sp = arm.UC_ARM64_REG_SP
        else:
            self.args = (
                (x86.UC_X86_REG_RCX, x86.UC_X86_REG_RDX, x86.UC_X86_REG_R8, x86.UC_X86_REG_R9)
                if arch == "win"
                else (DI, SI, DX, CX)
            )
            self.result = x86.UC_X86_REG_RAX
            self.ip = IP
            self.sp = SP
        self.uc = View(self, hidden)
        self.call = View(self)
        self.fmt_call = View(self, self.arm)
        self.base = PTR + 0x1000
        u.mem_map(PTR, 0x100000)

    def alloc(self, n):
        p = self.base
        self.base += (n + 15) & -16
        check(self.base < PTR + 0xC0000)
        return p

    def rd(self, p, n):
        return bytes(self.uc_native.mem_read(p, n))

    def wr(self, p, data):
        self.uc_native.mem_write(p, data)

    def rq(self, p):
        return struct.unpack("<Q", self.rd(p, 8))[0]

    def returned(self, value):
        u = self.uc_native
        u.reg_write(self.result, value & ((1 << 64) - 1))
        if self.arm:
            ret = u.reg_read(arm.UC_ARM64_REG_LR)
        else:
            sp = u.reg_read(SP)
            ret = self.rq(sp)
            u.reg_write(SP, sp + 8)
        u.reg_write(self.ip, ret)

    def memop(self, name):
        u = self.uc_native
        a, b, c = (u.reg_read(r) for r in self.args[:3])
        if name in ("bzero", "__bzero"):
            check(b < 65536)
            self.wr(a, bytes(b))
            return 0
        check(c < 65536)
        if name in ("memcpy", "memmove"):
            self.wr(a, self.rd(b, c))
        elif name == "memset":
            self.wr(a, bytes([b & 255]) * c)
        elif name in ("memcmp", "bcmp"):
            x, y = self.rd(a, c), self.rd(b, c)
            return (x > y) - (x < y)
        else:
            raise ValueError(name)
        return a


class Probe(ConstantPrinter):
    def __init__(self, label, image, hidden=False):
        arch, u, names, extra, digest = image
        self.label = label
        self.arm = arch in ("arm64", "arm")
        # The inherited observer checks absolute Linux addresses only for orig.
        self.orig = False
        self.original = label in TRUTH
        self.previous = False
        self.sites = {}
        self.sites_fmt = set()
        self.stats = Counter()
        m = self.m = Guest(u, arch, hidden)
        self.stop = PTR
        self.sp = PTR + 0xFF000 - (0 if self.arm else 8)
        [self.entry] = {
            pc
            for n, pcs in names.items()
            for pc in pcs
            if "math_function::MathFunction" in n and n.endswith("::to_string_recursive")
        }
        [self.panic] = names["core::panicking::panic_fmt"]
        [self.fmt] = names["alloc::fmt::format::format_inner"]
        [self.display] = names["<f64 as core::fmt::Display>::fmt"]
        dis = Cs(CS_ARCH_ARM64 if self.arm else CS_ARCH_X86, CS_MODE_ARM if self.arm else CS_MODE_64)
        if self.arm:
            # Match the cursor and length loads before following guest pointers.
            cursor, vector = ("x1", "x0") if hidden else ("x2", "x1")
            reads = []
            for _, _, op, operands in dis.disasm_lite(m.rd(self.entry, 128), self.entry):
                if op.startswith("b"):
                    break
                if op == "ldr":
                    reads.append(operands.split(", ", 1)[-1])
            check(
                reads == [f"[{cursor}]", f"[{vector}, #0x10]"],
                (label, "ARM output ABI", cursor, vector, reads),
            )
        self.ret = next(
            pc for pc, _, op, _ in dis.disasm_lite(m.rd(self.entry, 0x1600), self.entry) if op == "ret"
        )
        print(
            label,
            digest,
            "x8" if hidden else "out-first",
            "entry/ret/format/display",
            *map(hex, (self.entry, self.ret, self.fmt, self.display)),
        )
        for n, fn in zip(
            ("alloc", "dealloc", "realloc", "alloc_zeroed"), self.allocators(), strict=True
        ):
            [pc] = names[f"__rustc::__rust_{n}"]
            watch(u, pc, lambda _u, _pc, _sz, _arg, f=fn: m.returned(f(m.call)))
        for pc, name in extra.items():
            watch(u, pc, lambda _u, _pc, _sz, _arg, n=name: m.returned(m.memop(n)))
        watch(u, self.entry, lambda _u, *args: self.enter(m.uc, *args))
        watch(u, self.ret, self.leave)
        watch(u, self.panic, lambda _u, *_: u.emu_stop())
        self.out, self.vec, self.cursor = m.alloc(24), m.alloc(24), m.alloc(8)
        for lo, hi in ((self.sp - 0x17000, self.sp), (self.out, self.out + 23)):
            u.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=lo, end=hi)
        u.hook_add(UC_HOOK_MEM_WRITE, self.advance, begin=self.cursor, end=self.cursor + 7)
        watch(u, self.fmt, lambda _u, *args: self.format_inner(m.fmt_call, *args))
        watch(u, self.display, lambda _u, *args: self.format_value(m.call, *args))

    def panic_arg(self, end):
        m = self.m
        loc = m.call.reg_read(DX)
        line, col = struct.unpack("<II", m.rd(loc + 16, 8))
        if self.original:
            check((line, col) == (285, 28))
        view = m.uc
        try:
            m.uc = m.call
            super().panic_arg(end)
        finally:
            m.uc = view

    def trial(self, raw, start, modify=False):
        m = self.m
        base = m.base
        try:
            return super().trial(raw, start, modify)
        except Exception:
            print(
                "ERROR",
                self.label,
                hex(m.uc_native.reg_read(m.ip)),
                hex(m.uc_native.reg_read(m.sp)),
                self.ops[-5:],
            )
            raise
        finally:
            m.base = base


TRUTH = {
    "android": (0x445A38, 0x446150, 0x179488, 0x46D850),
    "windows": (0x18002D420, 0x18002DD42, 0x1814C90B5, 0x1800EA7D0),
    "mac-x86_64": (0x8DC60, 0x8E530, 0x5FE278, 0xD91E0),
    "mac-arm64": (0xB6C34, 0xB734C, 0x52FF18, 0xB1FB0),
}
EXPECTED = {
    "cases": 1082,
    "enter": 5164,
    "advance": 4552,
    "format": 581,
    "display": 581,
    "formatted": 581,
    "return": 5158,
    "new": 4548,
    "grow": 4596,
    "free": 3471,
}


def compare(label, probe, truth=None):
    results = []
    for i, (raw, start) in enumerate(samples()):
        got = probe.trial(raw, start)
        if truth is None:
            results.append(got)
        else:
            for name, left, right in zip(
                ("subtrees", "calls", "drops", "panic"), truth[i], got, strict=True
            ):
                check(left == right, (label, i, name, left, right))
    check(dict(probe.stats) == EXPECTED, (label, probe.stats))
    check(len(probe.sites) == len(set(probe.sites.values())) == 19, probe.sites)
    [site] = probe.sites_fmt
    if label in TRUTH:
        check((probe.entry, *site) == TRUTH[label], (label, site))
    print(label, "format return/template/callback", *map(hex, site))
    print(label, "recursive return PCs", *(hex(v) for v in sorted(probe.sites.values())))
    print(label, "before intervention", dict(probe.stats))
    probe.trial(raw_tokens([3, 0, 17]), 0, True)
    check(probe.frames[-1] == [0, 3, 16, "(x+42.25)"], probe.frames[-1])
    print(label, "intervention", probe.frames[-1])
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument(
        "--arm-x0", type=Path, action="append", default=[], help="Require x0=result, x1=Vec, x2=cursor"
    )
    p.add_argument(
        "--arm-x8", type=Path, action="append", default=[], help="Require x8=result, x0=Vec, x1=cursor"
    )
    p.add_argument("--win", type=Path, action="append", default=[], help="Unstripped x64 GNU player DLL")
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O for the image parsers")
    players = args.arm_x0 + args.arm_x8 + args.win
    check(len({x.resolve(strict=True) for x in players}) == len(players), "duplicate image")
    truth = compare("linux", ConstantPrinter(None, False))
    originals = set()
    for name, image in images():
        compare(name, Probe(name, image), truth)
        originals.add(name)
    check(originals == set(TRUTH), originals)
    for paths, loader, x8 in (
        (args.arm_x0, android, False),
        (args.arm_x8, android, True),
        (args.win, windows, False),
    ):
        for path in paths:
            image = loader(path, False)
            name = f"player {path}"
            compare(name, Probe(name, image, x8), truth)


if __name__ == "__main__":
    main()
