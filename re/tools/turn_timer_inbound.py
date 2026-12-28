#!/usr/bin/env python3
"""Trace original EndOfTurnInfo receivers with real weak lookup and real deque publication.

Input is an already decoded event. No game assets, connection or network
services are used. The Mac paths have the timer setter folded into dispatch.
"""

import argparse
from dataclasses import dataclass
from itertools import product
from struct import pack

from linux_oracle import LinuxOracle, _require as check
from macos_machine import mac_imports
from macos_module_check import Modules, specializations
from macos_symbols import images
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn import arm64_const as arm
from unicorn import x86_const as x86


@dataclass(frozen=True)
class Sites:
    entry: int
    get_weak: int
    add: int
    read_tick: int
    read_mode: int
    set_on: int
    set_tick: int
    reserve: int
    test_on: int
    load_tick: int
    release: int
    offset: int


LINUX = Sites(
    0x3E2830,
    0x46CE20,
    0x3D3530,
    0x3E3558,
    0x3E355E,
    0x4631BE,
    0x4631C2,
    0x4631EE,
    0x4631FE,
    0x463205,
    0x463223,
    56,
)
INTEL = Sites(
    0x18C970,
    0x72090,
    0x4C520,
    0x18D803,
    0x18D80C,
    0x18D8B4,
    0x18D8BE,
    0x18D8D3,
    0x18D8E3,
    0x18D8F4,
    0x18D91B,
    64,
)
ARM = Sites(
    0x91BBC,
    0x26320,
    0xEDB20,
    0x927B4,
    0x927B8,
    0x92824,
    0x92824,
    0x9283C,
    0x92840,
    0x92848,
    0x935B4,
    64,
)
WORD = (1 << 32) - 1
EXCLUSIVE = (1 << 64) - 1


def header(tick, mode):
    return pack("<QIB", (1 << 63) + 49, tick, mode)


def flags(flag, tick):
    return pack("<II", flag, tick)


def mac_modules(machine, path):
    image = machine.image
    owner = "graphwar_module_container::GraphwarModuleContainer"
    turn = "GraphwarTurnManager"
    remote = "<graphwarrust::graphwar_remote_event_handler::GraphwarRemoteEventHandler>"
    queue = "<graphwarrust::graphwar_event_queue::GraphwarEventQueue>"
    check(image.one(remote + "::handle_server_remote_event") == path.entry, image.arch)
    check(image.one(queue + "::add_event") == path.add, image.arch)
    check(
        specializations(image, owner, "get_module_wk")[turn] == path.get_weak,
        image.arch,
    )
    return specializations(image, owner, "add_module")[turn]


class Probe:
    def __init__(self, image=None):
        self.linux = image is None
        if self.linux:
            m = self.m = LinuxOracle()
            path = self.path = LINUX
            self.ip = x86.UC_X86_REG_RIP
            self.args = [x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX]
            self.arm = False
            install = 0x46A030
            check(m.rq(0x9BAC80) == path.add, "add_event GOT")
        else:
            m = self.m = Modules(image, lse=True)
            self.arm, self.ip, self.args = m.arm, m.pc, m.args[:3]
            path = self.path = ARM if self.arm else INTEL
            self.locks = {}
            mac_imports(m, mutexes=self.locks)
            install = mac_modules(m, path)

        self.module, self.weak, self.turn = m.module_container(), m.alloc(8), m.rc(32)
        m.add_module(self.module, install, self.turn)
        m.wq(self.weak, self.module)
        self.queue, self.arc = m.rc(64), m.rc(128)
        self.incoming, self.slot = m.alloc(72), m.alloc(72)
        m.wq(self.turn + 32, self.queue)
        m.wq(self.turn + 48, self.arc)
        self.base = self.arc + path.offset
        m.wr(self.queue + 24, pack("<7Q", 1, self.slot, 0, 0, 0, 8, 0))
        self.counts = [m.rd(ptr, 24) for ptr in (self.turn, self.module, self.queue)]
        check(
            self.counts == [pack("<3Q", k, 1, 0) for k in (9, 8, 8)],
            "initial ownership",
        )
        for ptr, length, hook, access in (
            (self.incoming + 8, 5, self.source, UC_HOOK_MEM_READ),
            (self.base, 8, self.timer, UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE),
            (self.queue + 16, 8, self.borrow, UC_HOOK_MEM_WRITE),
        ):
            m.uc.hook_add(access, hook, begin=ptr, end=ptr + length - 1)
        for pc, hook in ((path.get_weak, self.lookup), (path.add, self.publish)):
            m.uc.hook_add(UC_HOOK_CODE, hook, begin=pc, end=pc)
        m.uc.hook_add(UC_HOOK_CODE, self.inbound, begin=path.read_tick, end=path.read_tick)
        if self.linux:
            m.uc.hook_add(UC_HOOK_CODE, self.setter, begin=0x463170, end=0x463170)
        m.uc.ctl_flush_tb()

    def inbound(self, u, *_):
        reg = arm.UC_ARM64_REG_X22 if self.arm else x86.UC_X86_REG_R14
        check(
            u.reg_read(reg) == self.seed,
            ("seed", hex(self.path.entry), hex(u.reg_read(reg))),
        )
        self.in_branch = True

    def locked(self):
        held = self.m.rq(self.arc + 16)
        if self.linux:
            check(held == 1, ("mutex", held))
        else:
            check(self.locks == {held: True}, ("mutex", self.locks))
        check(self.m.rq(self.turn + 16) == EXCLUSIVE, "turn borrow")
        check(self.m.rq(self.turn) == 10, "turn owner")

    def lookup(self, u, *_):
        check(u.reg_read(self.args[0]) == self.weak, "lookup owner")
        self.trace.append("lookup")
        if self.swap:
            self.m.wr(self.incoming, header(*self.swap))

    def setter(self, u, *_):
        ptr, flag, tick = (u.reg_read(r) for r in self.args)
        check(ptr == self.turn + 24, "setter receiver")
        self.trace.append(("setter", flag, tick))

    def source(self, u, _access, address, width, _value, _):
        self.trace.append(("argument", u.reg_read(self.ip), address - self.incoming, width))

    def timer(self, u, access, address, width, value, _):
        self.locked()
        args = (u.reg_read(self.ip), address - self.base, width)
        if access == UC_MEM_WRITE:
            check(self.m.rq(self.queue + 16) == 0, "queue borrowed too early")
            self.trace.append(("store", *args, value & WORD))
        else:
            check(self.m.rq(self.queue + 16) == EXCLUSIVE, "queue not borrowed")
            self.trace.append(("read", *args))

    def borrow(self, u, _access, address, width, value, _):
        self.locked()
        check((address, width) == (self.queue + 16, 8), "queue borrow width")
        self.trace.append(("borrow", u.reg_read(self.ip), value & EXCLUSIVE))
        if value & EXCLUSIVE == EXCLUSIVE:
            check(self.m.rd(self.base, 8) == flags(*self.received), "prior fields")
            if self.replace is not None:
                self.m.wr(self.base, flags(*self.replace))

    def publish(self, u, *_):
        self.locked()
        check(self.m.rq(self.queue + 16) == EXCLUSIVE, "queue already released")
        receiver, event = (u.reg_read(reg) for reg in self.args[:2])
        check(receiver == self.queue + 24, "add_event receiver")
        self.trace.append(("publish", self.m.rd(event, 13)))

    def run(self, mode, tick, *, replace=None, seed=0, tail=0, swap=None):
        m, p = self.m, self.path
        self.in_branch, self.seed, self.swap, self.trace = False, seed, swap, []
        on = int(mode != 5)
        self.received, self.replace = (on, tick), replace
        m.wq(self.queue + 48, 0)
        m.wr(self.slot, b"\xcc" * 72)
        m.wr(self.incoming, header(tick, mode) + bytes([tail]) * 59)
        m.wr(self.base, flags(on ^ WORD, tick ^ WORD))
        reg = arm.UC_ARM64_REG_X22 if self.arm else x86.UC_X86_REG_R14
        m.uc.reg_write(reg, seed)
        m.invoke(p.entry, self.incoming, 0, self.weak)
        now, deadline = replace or self.received
        active = now & (1 if self.arm else 255)
        result = header(deadline if active else 0, 1 if on else 5)
        expected = [
            ("argument", p.read_tick, 8, 4),
            ("argument", p.read_mode, 12, 1),
            "lookup",
        ]
        if self.linux:
            expected.append(("setter", on, tick))
        expected.extend(
            [
                ("store", p.set_on, 0, 4, on),
                ("store", p.set_tick, 4, 4, tick),
                ("borrow", p.reserve, EXCLUSIVE),
                ("read", p.test_on, 0, 4 if self.arm else 1),
            ]
        )
        if active:
            expected.append(("read", p.load_tick, 4, 4))
        expected.extend([("publish", result), ("borrow", p.release, 0)])
        check(
            self.in_branch and self.trace == expected,
            (hex(p.entry), mode, tick, replace, self.trace, expected),
        )
        check(
            self.counts == [m.rd(ptr, 24) for ptr in (self.turn, self.module, self.queue)],
            "ownership",
        )
        check(m.rd(self.base, 8) == flags(now, deadline), "timer storage")
        check(m.rq(self.queue + 48) == 1 and m.rd(self.slot, 13) == result, "deque")
        held = m.rq(self.arc + 16)
        if self.linux:
            check(held == 0, "Linux release")
        else:
            check(self.locks == {held: False}, "Darwin release")
        if swap:
            check(m.rd(self.incoming, 13) == header(*swap), "incoming control")
        return m.rd(self.slot, 13)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    tests = list(product(range(6), (0, 1, WORD)))
    ref = None
    alternate = {}
    machs = images()
    check(list(machs) == ["x86_64", "arm64"], "missing slice")
    for label, image in (("Linux", None), *machs.items()):
        machine = Probe(image)
        observed = [machine.run(mode, tick) for mode, tick in tests]
        if ref is None:
            ref = observed
        check(observed == ref, "mismatched inbound")
        print(label, "18 inbound", [x[8:].hex() for x in observed[1::3]])
        if args.negative:
            for arg, value in (("seed", EXCLUSIVE), ("tail", 255)):
                noisy = [machine.run(mode, tick, **{arg: value}) for mode, tick in tests]
                check(noisy == observed, arg)
            print(label, "18 dirty register, 18 dirty padding")

            if image is not None:
                for mode in range(6):
                    stale = (200, 0 if mode == 5 else 5)
                    machine.run(mode, 100, swap=stale)
                print(label, "6 input substitutions at real module lookup")
                alternate[label] = {}
                for mode, after in ((0, 0), (5, 1), (0, 2), (0, 256), (0, 1)):
                    result = machine.run(mode, 100, replace=(after, 200))
                    check(
                        result != header(100 if mode == 0 else 0, 1 if mode == 0 else 5),
                        "weak substitution",
                    )
                    alternate[label][mode, after] = result
                print(label, "5 field substitutions at queue borrow")
    if args.negative:
        left, right = alternate.values()
        check(left.keys() == right.keys(), "substitutions")
        differences = [key for key in left if left[key] != right[key]]
        check(differences == [(0, 2)], differences)
        print(
            "mode 0, stored flag 2, stored tick 200:",
            left[0, 2][8:].hex(),
            right[0, 2][8:].hex(),
        )


if __name__ == "__main__":
    main()
