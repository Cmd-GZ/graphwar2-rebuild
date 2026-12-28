#!/usr/bin/env python3
"""Observe Count staging in the Windows x64 2.0.60 shot solver, offline."""

import argparse
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, x86_const as x86

from evolutionator_oracle import ScoringCases, HIGH
from shot_count_transfer import (
    CASES,
    count_write,
    count_bytes,
    setup,
    linux_results,
    result as shot_result,
)
from windows_machine import WindowsMachine, _require as check
from windows_pe_check import IMAGE_BASE as B


class Solver(ScoringCases, WindowsMachine):
    hash_key = B + 0x664F0

    def __init__(self):
        super().__init__()
        check(self.pe.image_base == B)
        self.solve = self.method(
            ("graphwar_shot_calculator", "GraphwarShotCalculator"),
            "calculate_shot_results",
            0x11D640,
        )
        check(any("hash_one" in n for n in self.text[self.hash_key]))
        self.blocks = self.memory_imports()
        keys = self.alloc(16)
        self.wr(keys, pack("<QQ", 12345, 67890))
        check(any("thread_local2os20Storage" in n for n in self.text[B + 0xE2700]))
        self.hook(B + 0xE2700, lambda *_: keys)
        ctrl = self.alloc(32)
        self.wr(ctrl, b"\xff" * 32)
        self.empty = pack("<4Q", ctrl, 0, 0, 0)
        self.obj, self.ret = self.alloc(96), self.alloc(24)

    def invoke(self, pc, *args):
        return super().invoke(pc, *args)[0]


def verify(name, trace, stores, copied, destination, result):
    expected = CASES[name]
    check(result == expected, "count values")
    order = ["hit lock", "hit unlock"] if name == "both" else []
    if name != "off":
        order += ["count lock"]
        for i in range(len(expected)):
            if i in (0, 4, 8):
                order.append("grow")
            order.append("write")
        order += ["count unlock"]
    if expected:
        order += ["copy", "free"]
    check(trace == order, "operation order")
    check(len(stores) == len(expected) == len(destination), "count length")
    if expected:
        check(
            stores == [stores[0] + i * 32 for i in range(len(expected))],
            "source stride",
        )
        check(not set(stores).intersection(destination), "alias")
        check(
            destination == [destination[0] + i * 32 for i in range(len(expected))],
            "destination stride",
        )
    check(copied == destination[:1], "copy destination")


def observe(name, expected):
    m = Solver()
    lock = setup(m, name)
    trace, stores, copied = [], [], []
    expect = CASES[name]
    size = len(expect) * 32

    def locked():
        return m.rd(lock, 1) == b"\x01"

    def watch(u, access, addr, width, value, _):
        rva = u.reg_read(x86.UC_X86_REG_RIP) - B
        if addr == lock:
            stage, state = {
                0x11E15B: ("hit lock", 1),
                0x11E520: ("hit unlock", 0),
                0x11F50B: ("count lock", 1),
                0x11F775: ("count unlock", 0),
            }[rva]
            check((width, value, locked()) == (1, state, not state), stage)
            if stage == "count lock":
                sp = u.reg_read(x86.UC_X86_REG_RSP)
                check(
                    unpack("<3Q", m.rd(sp + 0xC0, 24)) == (0, 8, 0),
                    "initial count list",
                )
            if stage == "count unlock":
                check(
                    [unpack("<II", m.rd(p + 8, 8)) for p in stores] == expect,
                    "before unlock",
                )
            trace.append(stage)
        elif width == 8 and value % (1 << 64) == HIGH + 3:
            check(locked() and rva == 0x11F5C3, "count store")
            count_write(m, stores, addr, expect)
            check(
                m.blocks.get(stores[0]) == (count_bytes(len(stores)), 8), "count block"
            )
            trace.append("write")

    def call(u, pc, *_):
        a, b, c = (u.reg_read(r) for r in m.ARGS[:3])
        sp = u.reg_read(x86.UC_X86_REG_RSP)
        if pc == B + 0x11F725:
            check(locked() and a == sp + 0xC0, "grow")
            trace.append("grow")
        elif pc == B + 0x11F7C3:
            cap, base, length = unpack("<QQQ", m.rd(sp + 0xA0, 24))
            check(not locked() and cap >= length + len(stores), "copy timing")
            check((a, b, c) == (base + 32 * length, stores[0], size), "copy arguments")
            check(
                b + count_bytes(len(stores)) <= base or base + cap * 32 <= b,
                "independent lists",
            )
            copied.append(a)
            trace.append("copy")
        else:
            check(
                not locked() and (a, b, c) == (stores[0], count_bytes(len(stores)), 8),
                "dealloc",
            )
            check(m.rd(copied[0], size) == m.rd(a, size), "copied bytes")
            trace.append("free")

    m.uc.hook_add(UC_HOOK_MEM_WRITE, watch, begin=m.HEAP, end=m.END + m.ARENA - 1)
    for rva, target, symbol in (
        (0x11F725, 0x1A3B60, "grow_one"),
        (0x11F7C3, 0x1374B98, "memcpy"),
        (0x11F7F2, 0x1E3160, "___rust_dealloc"),
    ):
        op, disp = unpack("<Bi", m.rd(B + rva, 5))
        check(
            op == 0xE8
            and rva + 5 + disp == target
            and any(symbol in n for n in m.text[B + target]),
            symbol,
        )
        m.uc.hook_add(UC_HOOK_CODE, call, begin=B + rva, end=B + rva)
    m.invoke(m.solve, m.ret, m.obj + 24)
    m.read_results(m.ret)
    base = m.rq(m.ret + 8)
    dst = [base + 32 * i for i, event in enumerate(m.events) if event[0] == "count"]
    result = [tuple(ev[1:]) for ev in m.events if ev[0] == "count"]
    check(not locked() and (not stores or stores[0] not in m.blocks), "release")
    verify(name, trace, stores, copied, dst, result)
    check(shot_result(m, base) == expected, ("result mismatch", name))
    print(name, trace, result, size)
    return trace, stores, copied, dst, result


def negative(row):
    trace, stores, copied, dst, result = row
    swap = trace.copy()
    swap[-3], swap[-2] = swap[-2], swap[-3]
    for error, sample in (
        ("operation order", (swap, stores, copied, dst, result)),
        ("alias", (trace, dst, copied, dst, result)),
        ("copy destination", (trace, stores, [], dst, result)),
        ("count values", (trace, stores, copied, dst, result[::-1])),
    ):
        try:
            verify("two", *sample)
        except AssertionError as exc:
            check(str(exc) == error, exc)
        else:
            raise AssertionError(f"accepted {error}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    check(
        set(CASES)
        == {
            "empty",
            "one",
            "first",
            "two",
            "off",
            "both",
            "four",
            "five",
            "eight",
            "nine",
            "at_two",
            "at_four",
            "at_eight",
        }
    )
    truth = linux_results()
    rows = {name: observe(name, truth[name]) for name in CASES}
    if args.negative:
        negative(rows["two"])
        print("Rejected early copy, alias, missing destination and swapped counts")
    print("PASS", len(rows), "Windows x64 boards")
