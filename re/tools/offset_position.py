#!/usr/bin/env python3
"""Trace the supplied offset arguments in four 2.0.60 images.

Run the caller blocks from the missing-team check and follow their actual
calls. Keep the text empty, replace MathFunction::new with a one-token X,
and stop immediately after subtraction, before suffix formatting. Windows
also retains a standalone numeric path; its input size is not inferred.
"""

import argparse
import struct
from typing import NamedTuple

from unicorn import (
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UcError,
    arm64_const as a,
    x86_const as x,
)

from android_grid import symbols
from linux_oracle import _require as check
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from windows_machine import WindowsMachine


class Site(NamedTuple):
    start: int
    skip: int
    team: int
    option: int  # relative to the caller stack pointer, or RBP on macOS
    dest: int
    frame: int = 0  # X29 relative to SP for options in the caller frame


class Callee(NamedTuple):
    correct: int
    offset: int
    parse: int
    resume: int
    evaluate: int
    y: int
    done: int


def originals():
    win = WindowsMachine()
    calc = ("graphwar_shot_calculator", "GraphwarShotCalculator")
    math = ("math_function", "MathFunction")
    check(win.pe.image_base == 0x180000000)
    yield (
        "Windows",
        win,
        Callee(
            win.method(calc, "calculate_corrected_function", 0x120460),
            win.method(calc, "calculate_function_offset_str", 0x120770),
            win.method(math, "new", 0x2EAD0),
            0x18012080F,
            win.method(math, "evaluate_recursive", 0x2CBD0),
            0x180120840,
            0x180120849,
        ),
        (
            Site(0x180056860, 0x180056935, x.UC_X86_REG_R14, 0x78, 0xC0),
            Site(0x1800366DF, 0x1800368B1, x.UC_X86_REG_RDI, 0xA0, 0x190),
        ),
    )
    arm = AndroidOracle()
    names = {n: pc for pc, _, n in symbols(arm)}

    def android(owner, method):
        return names["::".join(("graphwarrust", *owner, method))]

    yield (
        "Android",
        arm,
        Callee(
            android(calc, "calculate_corrected_function"),
            android(calc, "calculate_function_offset_str"),
            android(math, "new"),
            0x3B7CFC,
            android(math, "evaluate_recursive"),
            0x3B7D24,
            0x3B7D2C,
        ),
        (
            Site(0x4A7418, 0x4A74B0, a.UC_ARM64_REG_X24, 0xA0, 0x70, 0xF0),
            Site(0x44B184, 0x44B2B8, a.UC_ARM64_REG_X26, 0x20, 0x80),
        ),
    )
    for arch, image in images().items():

        def method(owner, name):
            return image.one("<graphwarrust::" + "::".join(owner) + ">::" + name)

        if arch == "x86_64":
            sites = (
                Site(0x181B50, 0x181C1C, x.UC_X86_REG_R13, -0xC8, -0xE8),
                Site(0x9CED8, 0x9D08C, x.UC_X86_REG_R13, -0xA8, -0x190),
            )
            resume, y, done = 0xE205B, 0xE208C, 0xE2096
        else:
            check(arch == "arm64")
            sites = (
                Site(0x88394, 0x8842C, a.UC_ARM64_REG_X25, 0xA0, 0x70),
                Site(0xC4764, 0xC4898, a.UC_ARM64_REG_X27, 0x30, 0x90),
            )
            resume, y, done = 0xA0088, 0xA00B0, 0xA00B8
        yield (
            f"Mac {arch}",
            MachMachine(image),
            Callee(
                method(calc, "calculate_corrected_function"),
                method(calc, "calculate_function_offset_str"),
                method(math, "new"),
                resume,
                method(math, "evaluate_recursive"),
                y,
                done,
            ),
            sites,
        )


def bits(f):
    return struct.unpack("<Q", struct.pack("<d", f))[0]


def direct(vm, targets):
    """Only direct E8/E9 rel32 byte candidates, not all possible edges."""
    (sec,) = [s for s in vm.pe.sections if s["name"] == ".text"]
    base = vm.pe.image_base + sec["vaddr"]
    data = vm.rd(base, sec["rawsize"])
    hits = {k: [] for k in targets}
    for op in (b"\xe8", b"\xe9"):
        i = 0
        while (i := data.find(op, i)) != -1 and i + 5 <= len(data):
            dst = base + i + 5 + struct.unpack_from("<i", data, i + 1)[0]
            if dst in hits:
                hits[dst].append((op[0], base + i))
            i += 1
    return tuple(hits[k] for k in targets)


def exercise(name, m, c, sites, trace, negative=False):
    win = isinstance(m, WindowsMachine)
    arm = isinstance(m, AndroidOracle) or (isinstance(m, MachMachine) and m.arm)
    u = m.uc
    pc = a.UC_ARM64_REG_PC if arm else x.UC_X86_REG_RIP
    sp = a.UC_ARM64_REG_SP if arm else x.UC_X86_REG_RSP
    fp = a.UC_ARM64_REG_X29 if arm else x.UC_X86_REG_RBP
    pos = a.UC_ARM64_REG_X2 if arm else x.UC_X86_REG_R9 if win else x.UC_X86_REG_RCX
    out = a.UC_ARM64_REG_X8 if arm else x.UC_X86_REG_RCX if win else x.UC_X86_REG_RDI
    arg = a.UC_ARM64_REG_D0 if arm else x.UC_X86_REG_XMM1 if win else x.UC_X86_REG_XMM0
    result = a.UC_ARM64_REG_D0 if arm else x.UC_X86_REG_XMM1
    stack = 0x7000010000
    u.mem_map(stack - 0x10000, 0x20000)
    token = m.alloc(16)
    m.wr(token, bytes(16))  # VAR_X
    vec = m.alloc(24)
    m.wr(vec, struct.pack("<QQQ", 1, token, 1))

    def run(start, end):
        # Stop addresses change between calls that share translated blocks.
        u.ctl_flush_tb()
        try:
            u.emu_start(start, end, count=256)
        except UcError as exc:
            raise AssertionError((name, hex(start), hex(u.reg_read(pc)))) from exc
        check(u.reg_read(pc) == end, (name, hex(start), hex(end), hex(u.reg_read(pc))))

    def ret():
        return u.reg_read(a.UC_ARM64_REG_LR) if arm else m.rq(u.reg_read(sp))

    def memory(uc, kind, p, n, value, items):
        items.append((uc.reg_read(pc), p - dest, n))

    direct_entry = None
    if win:
        direct_entry = m.method(
            ("graphwar_shot_calculator", "GraphwarShotCalculator"),
            "calculate_function_offset",
            0x120410,
        )
        edges = direct(m, (c.correct, c.offset, direct_entry))
        check(
            edges
            == ([(0xE8, 0x1800568BF)], [(0xE8, 0x180036734), (0xE8, 0x1801205A7)], []),
            edges,
        )
        print(
            "Windows direct rel32 candidates, corrected / suffix / numeric: 1 / 2 / 0"
        )

    def check_math(start, first, return_pc, stop, register):
        run(start, c.evaluate)
        check(ret() == return_pc)
        check(u.reg_read(arg) & ((1 << 64) - 1) == bits(-px if team else px))
        run(c.evaluate, stop)
        check(
            u.reg_read(register) & ((1 << 64) - 1) == bits(py - (-px if team else px))
        )
        check(reads == [(first, 0, 8), (return_pc, 8, 8)], (name, reads))

    for flow, s in zip(("fire", "input"), sites, strict=True):
        frame = stack + s.frame if arm else stack + 0x300
        base = stack if win or arm else frame
        src, dest = base + s.option, base + s.dest
        reads, writes = [], []
        load = u.hook_add(UC_HOOK_MEM_READ, memory, reads, begin=dest, end=dest + 23)
        store = u.hook_add(UC_HOOK_MEM_WRITE, memory, writes, begin=dest, end=dest + 23)
        callers = set()

        def setup(team, exists):
            u.reg_write(sp, stack)
            u.reg_write(fp, frame)
            m.wr(stack, bytes(0x400))
            m.wr(dest, b"\xcc" * 24)
            m.wr(src, struct.pack("<Q", exists) + position)
            # Empty text uses a non-null pointer and a zero length.
            if flow == "fire":
                fields = {
                    "Android": stack + 0x60,
                    "Mac arm64": stack + 0x60,
                    "Windows": stack + 0x120,
                    "Mac x86_64": frame - 0x128,
                }
                m.wq(fields[name], 1)
            elif arm:
                u.reg_write(a.UC_ARM64_REG_X23, 1)
                u.reg_write(a.UC_ARM64_REG_X25, 0)
                u.reg_write(a.UC_ARM64_REG_X26, 0)
            elif win:
                u.reg_write(x.UC_X86_REG_R14, 1)
                u.reg_write(x.UC_X86_REG_RBP, 0)
            else:
                m.wq(frame - 0xD8, 1)
            u.reg_write(s.team, team)
            reads.clear()
            writes.clear()

        def verify_position():
            check(u.reg_read(pos) == dest, (name, flow, "position pointer"))
            check(m.rd(dest, 24) == position, (name, flow, "position bytes"))

        def argument():
            verify_position()
            if negative and not callers:
                m.wq(dest + 16, 0)
                try:
                    verify_position()
                except AssertionError as exc:
                    check(exc.args == ((name, flow, "position bytes"),), exc)
                else:
                    raise AssertionError((name, flow, "accepted a missing radius"))
                finally:
                    m.wr(dest + 16, position[16:])
                print(name, flow, "rejected a missing radius")
            callers.add(ret() - (4 if arm else 5))

        position = bytes(24)
        for team, exists in ((2, 1), (0, 0)):
            setup(team, exists)
            run(s.start, s.skip)
            check(not reads and not writes and m.rd(dest, 24) == b"\xcc" * 24)
        for team in (0, 1):
            for px, py, radius in (
                (2.25, -7.0, 0.5),
                (2.25, -7.0, 8.5),
                (5.25, -7.0, 0.5),
                (2.25, 0.75, 0.5),
            ):
                position = struct.pack("<ddd", px, py, radius)
                setup(team, 1)
                start = s.start
                if flow == "fire":
                    run(start, c.correct)
                    argument()
                    start = c.correct
                run(start, c.offset)
                argument()
                copied = sorted(i for _, off, n in writes for i in range(off, off + n))
                check(copied == list(range(24)), (name, flow, "copy width", writes))
                run(c.offset, c.parse)
                check(ret() == c.resume)
                m.wr(u.reg_read(out), m.rd(vec, 24))
                u.reg_write(sp, u.reg_read(sp) + (0 if arm else 8))
                check_math(c.resume, c.resume, c.y, c.done, result)
                if trace:
                    print(
                        name, flow, team, px, py, radius, [hex(p) for p, _, _ in reads]
                    )
                if direct_entry and flow == "fire":
                    reads.clear()
                    u.reg_write(sp, stack - 8)
                    for reg, value in zip(m.ARGS, (vec, dest, team)):
                        u.reg_write(reg, value)
                    check_math(
                        direct_entry,
                        0x180120418,
                        0x180120446,
                        0x180120453,
                        x.UC_X86_REG_XMM0,
                    )
        u.hook_del(load)
        u.hook_del(store)
        check(len(callers) == 1 + int(flow == "fire"), callers)
        print(
            name,
            flow,
            *map(hex, sorted(callers)),
            "2 missing, 8 cases, copied x/y/radius; suffix reads",
            hex(c.resume),
            hex(c.y),
        )
    if direct_entry:
        print("Windows numeric 8 cases, reads 0x180120418 0x180120446")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run with assertions enabled")
    for item in originals():
        exercise(*item, args.trace, args.negative)
