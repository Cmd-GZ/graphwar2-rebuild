#!/usr/bin/env python3
"""Compare MathFunction::to_string_recursive lifetimes in two Linux images."""

import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from function_token_oracle import text_cases
from linux_oracle import LinuxOracle, ROOT, _require as check, emu
from player_machine import AX, CX, DI, DX, IP, SI, SP, Machine

PREVIOUS = {
    "20669af2f361a0c0d38b20863ac561893c1c38b0505d5129b4fc60fcac884827",
    "186ddb093d88be0fa1ac870a6c3e26f2223ec3ac45ef459ccedfdef4eac9d870",
}
BINARY = (3, 4, 6, 7, 8)


@dataclass
class Frame:
    out: int
    start: int
    tag: int
    serial: int
    mask: int = 0
    children: int = 0


def words(*values):
    return struct.pack(f"<{len(values)}Q", *values)


def watch(uc, pc, fn):
    uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)


def header(m, out):
    cap, buf, size = struct.unpack("<3Q", m.rd(out, 24))
    check(0 <= size <= cap < 65536)
    return cap, buf, size, m.rd(buf, size) if size else b""


class Printer:
    def __init__(self, player=None):
        self.orig = player is None
        self.sites = {}
        if self.orig:
            m = self.m = LinuxOracle()
            self.entry, self.panic, self.ret, self.stop = 0x4EC160, 0x4ECE9B, 0x4ECE6C, 0xDEADBEEF
            self.sp = emu.STACK + emu.STACK_SZ - 0x2008
            check((m.rq(0x9BA630), m.rq(0x9BA5A0)) == (0x528060, 0x528070))
            m.uc.hook_add(
                UC_HOOK_CODE,
                lambda u, pc, *_: m._do_import(pc),
                begin=emu.TRAP,
                end=emu.TRAP + emu.TRAP_SZ - 1,
            )
            # Intercept the Rust allocator boundary only. In particular, the
            # growth policy and String implementation still execute in the guest.
            for pc, action in zip(range(0x528060, 0x5280A0, 16), self.allocators(), strict=True):

                def intercept(u, _pc, *_, run=action):
                    sp = u.reg_read(SP)
                    u.reg_write(AX, run(u))
                    u.reg_write(IP, m.rq(sp))
                    u.reg_write(SP, sp + 8)

                watch(m.uc, pc, intercept)
        else:
            m = self.m = Machine(player)
            self.entry = m.pick((
                "math_function::MathFunction>::to_string_recursive",
                "math_function::MathFunction::to_string_recursive",
            ))
            self.panic = m.one("core::panicking::panic_fmt")
            self.sp = m.STACK_BASE + m.STACK_SIZE - 0x2008
            self.stop = m.RET_SENTINEL
            size = min(x for x, _ in m.symbols if x > self.entry) - self.entry
            dis = Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(m.rd(self.entry, size), self.entry)
            (self.ret,) = (pc for pc, _, op, _ in dis if op == "ret")
            names = ("alloc", "dealloc", "realloc", "alloc_zeroed")
            for name, action in zip(names, self.allocators(), strict=True):
                pc = m.one(f"__rustc::__rust_{name}")
                check(pc in m.hooks)
                m.hooks[pc] = action
        watch(m.uc, self.entry, self.enter)
        watch(m.uc, self.ret, self.leave)
        watch(m.uc, self.panic, lambda u, *_: u.emu_stop())
        self.out = m.alloc(24)
        self.vec = m.alloc(24)
        self.cursor = m.alloc(8)
        for lo, hi in ((self.sp - 0x17000, self.sp), (self.out, self.out + 23)):
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=lo, end=hi)

    def write(self, _uc, _access, addr, size, *_):
        if self.stack:
            top = self.stack[-1]
            delta = addr - top.out
            if 0 <= delta and delta + size <= 24:
                top.mask |= ((1 << size) - 1) << delta

    def enter(self, u, pc, *_):
        m = self.m
        out, vec, cursor = (u.reg_read(r) for r in (DI, SI, DX))
        start = m.rq(cursor)
        check((vec, cursor) == (self.vec, self.cursor))
        if self.stack:
            self.stack[-1].children += 1
            edge = (self.stack[-1].tag, self.stack[-1].children)
            ret = m.rq(u.reg_read(SP))
            check(self.sites.setdefault(edge, ret) == ret, ("return site", edge))
        else:
            check(out == self.out)
        token = m.rq(self.data + start * 16) if start < self.n else -1
        fr = Frame(out, start, token, len(self.entries))
        self.entries.append((len(self.stack), start, token))
        self.stack.append(fr)
        self.ops.append(("enter", fr.serial, start))

    def leave(self, u, pc, *_):
        m = self.m
        fr = self.stack.pop()
        value = header(m, fr.out)
        cap, buf, _, data = value
        check(self.published.pop(fr.serial, value) == value, ("changed after release", fr.serial))
        check(fr.mask == 0xFFFFFF, (hex(pc), fr))
        if cap:
            number, layout, owner = self.active[buf]
            check(layout == (cap, 1) and owner == fr.serial)
            self.returned[buf] = fr.serial
        else:
            check(buf == 1 and not data)
            number = None
        text = data.decode()
        end = m.rq(self.cursor)
        self.frames.append([fr.start, end, cap, text])
        self.ops.append(("return", fr.serial, number, end))

    def allocators(self):
        def new(n, align, label):
            check(align == 1 and 0 < n < 65536)
            p = self.m.alloc(n)
            self.m.wr(p, bytes([0 if label == "zero" else 0xA5]) * n)
            fr = self.stack[-1].serial
            self.active[p] = (self.next, (n, align), fr)
            self.ops.append((label, fr, self.next, n))
            self.next += 1
            return p

        def malloc(u):
            return new(u.reg_read(DI), u.reg_read(SI), "new")

        def zero(u):
            return new(u.reg_read(DI), u.reg_read(SI), "zero")

        def free(u):
            p, n, align = (u.reg_read(r) for r in (DI, SI, DX))
            number, layout, owner = self.active.pop(p)
            check(layout == (n, align))
            fr = self.stack[-1]
            check(self.returned.get(p) == owner)
            self.ops.append(("free", fr.serial, number, n, owner))
            self.drops.append((fr.serial, owner, fr.mask))
            # Confirm an already-written parent slot contains the actual final bytes.
            check(fr.mask in (0, 0xFFFFFF))
            if fr.mask:
                value = header(self.m, fr.out)
                check(self.published.setdefault(fr.serial, value) == value)
            return 0

        def grow(u):
            p, n, align, k = (u.reg_read(r) for r in (DI, SI, DX, CX))
            number, layout, owner = self.active.pop(p)
            check(layout == (n, align) and k > n and k < 65536)
            check(owner == self.stack[-1].serial)
            self.ops.append(("grow", owner, number, n, k))
            q = self.m.alloc(k)
            self.m.wr(q, self.m.rd(p, n) + bytes([0xA5]) * (k - n))
            self.active[q] = (number, (k, align), owner)
            return q

        return malloc, free, grow, zero

    def run(self, raw, start):
        m = self.m
        self.n = len(raw) // 16
        self.data = m.alloc(len(raw) + 16)
        m.wr(self.data, raw + bytes([0xA5]) * 16)
        m.wr(self.vec, words(self.n, self.data, self.n))
        m.wr(self.cursor, words(start))
        m.wr(self.out, bytes([0xA5]) * 24)
        self.stack, self.entries, self.frames = [], [], []
        self.ops, self.drops, self.published = [], [], {}
        self.active, self.returned, self.next = {}, {}, 1
        m.wr(self.sp, words(self.stop))
        for reg, value in zip((DI, SI, DX, SP), (self.out, self.vec, self.cursor, self.sp)):
            m.uc.reg_write(reg, value)
        m.uc.emu_start(self.entry, self.stop, timeout=5_000_000)
        pc = m.uc.reg_read(IP)
        end = m.rq(self.cursor)
        self.borrow = None
        if pc == self.panic:
            self.panic_arg(end)
        else:
            check(pc == self.stop and not self.stack and self.frames)
            check(not self.published and len(self.active) == int(self.frames[-1][2] > 0))
        check(m.rd(self.vec, 24) == words(self.n, self.data, self.n))
        check(m.rd(self.data, len(raw) + 16) == raw + bytes([0xA5]) * 16)
        return self.entries, self.frames, end, self.borrow is not None

    def panic_arg(self, end):
        m = self.m
        template, arg, loc = (m.uc.reg_read(reg) for reg in (DI, SI, DX))
        name, n, line, col = struct.unpack("<QQII", m.rd(loc, 24))
        check(m.rd(name, n) == b"src/math_function.rs")
        if self.orig:
            check((template, loc, m.rq(arg + 8), line, col) == (0x1A24A2, 0x95FEA8, 0x47FFB0, 285, 28))
        index = self.data + (end - 1) * 16
        check(m.rq(index) in (18, 19))
        addr = m.rq(arg)
        if addr == index:
            self.borrow = "token"
        elif self.sp - 0x17000 <= addr < self.sp and m.rq(addr) == index:
            self.borrow = "reference"
        elif self.sp - 0x17000 <= addr < self.sp and m.rq(addr) == m.rq(index):
            self.borrow = "copy"
        else:
            raise AssertionError((hex(index), hex(addr), hex(m.rq(addr))))


def synthetic():
    for op in BINARY:
        for tags in ([op, 2, 17], [op, 0, 17], [op, 0, 5, 17], [op, 14, 0, 0], [17, op, 2, 17]):
            yield tags, int(tags[0] == 17)


def raw_tokens(tags):
    return b"".join(struct.pack("<Qd", tag, 2.0) for tag in tags)


def validate(a, b, raw, start, stats, old, row=None):
    left = a.run(raw, start)
    right = b.run(raw, start)
    check(left == right, ("subtree", left, right))
    entries, frames, end, error = left
    if row is not None:
        check(
            (start, frames, end, error)
            == (row["start"], row["frames"], row["end"], row["error"] is not None)
        )
    stats["cases"] += 1
    stats["enters"] += len(entries)
    stats["returns"] += len(frames)
    stats["errors"] += error
    if error:
        check(
            (a.borrow, b.borrow) == ("reference", "copy" if old else "reference"),
            ("panic token", a.borrow, b.borrow),
        )

    # In the old build only the right child's String is dropped before
    # the parent writes its return slot. This can precede a final growth.
    for left_drop, right_drop in zip(a.drops, b.drops, strict=True):
        parent, child, mask = left_drop
        rhs = entries[parent][2] in BINARY and child > parent + 1
        stats["right" if rhs else "left_or_unary"] += 1
        check(
            mask == 0xFFFFFF and right_drop == (parent, child, 0 if old and rhs else mask),
            ("drop", left_drop, right_drop, entries[parent]),
        )
    check(len(a.ops) == len(b.ops))
    stats["alloc"] += sum(op[0] in ("new", "zero") for op in a.ops)
    stats["grow"] += sum(op[0] == "grow" for op in a.ops)
    stats["different"] += a.ops != b.ops
    if a.ops == b.ops:
        return
    check(old, ("allocation", a.ops, b.ops))
    expected = list(a.ops)
    for i, (op, following) in enumerate(zip(a.ops, a.ops[1:])):
        if expected[i] == b.ops[i]:
            continue
        check(
            op[0] == "grow"
            and following[0] == "free"
            and op[1] == following[1]
            and following[4] > op[1] + 1
            and entries[op[1]][2] in BINARY,
            ("unexpected swap", op, following),
        )
        expected[i], expected[i + 1] = following, op
        stats["swaps"] += 1
    check(expected == b.ops, (expected, b.ops))


def compare(path, *, old=False):
    a, b = Printer(), Printer(path)
    stats = Counter()
    lines = (ROOT / "fixtures/function_string_truth.jsonl").read_text().splitlines()
    for (_, raw, start, expected), line in zip(text_cases(), lines, strict=True):
        row = json.loads(line)
        validate(a, b, raw, start, stats, old, row)
        if expected is not None:
            check(a.frames[-1][-1] == expected)
    print("fixture", dict(stats))
    check((stats["cases"], stats["enters"], stats["returns"], stats["errors"]) == (1049, 5071, 5065, 4))
    check((stats["left_or_unary"], stats["right"]) == (2551, 860))
    check((stats["alloc"], stats["grow"]) == (4455, 4540))
    check((stats["different"], stats["swaps"]) == ((154, 175) if old else (0, 0)))
    edges = {(tag, 1) for tag in range(3, 17)} | {(tag, 2) for tag in BINARY}
    check(a.sites.keys() == b.sites.keys() == edges and len(set(a.sites.values())) == 19)
    print(
        "recursive edges",
        len(a.sites),
        "distinct return PCs",
        len(set(a.sites.values())),
        len(set(b.sites.values())),
    )
    check(len(set(b.sites.values())) == (3 if old else 19), b.sites)
    stats = Counter()
    for tags, start in synthetic():
        validate(a, b, raw_tokens(tags), start, stats, old)
    print("binary boundaries", dict(stats))
    check((stats["cases"], stats["right"]) == (25, 25))
    check((stats["different"], stats["swaps"]) == ((15, 15) if old else (0, 0)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--player", type=Path)
    group.add_argument("--previous", type=Path)
    args = parser.parse_args()
    if args.previous:
        check(
            hashlib.sha256(args.previous.read_bytes()).hexdigest() in PREVIOUS,
            "unexpected previous player",
        )
        compare(args.previous, old=True)
    else:
        compare(args.player)


if __name__ == "__main__":
    main()
