#!/usr/bin/env python3
"""Observe pending ID loads and exclusive queue borrows in fire_functions.

Use synthetic pending entries. Stop at the length reset. The optional change
at the borrow store discriminates two instruction orders without asserting
that a live queue could modify its caller's vector.
"""

import argparse
import struct
import subprocess
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm, x86_const as x86

from crossarch_emu import A64
from game_state_platforms import GSM, NAME
from linux_oracle import LinuxOracle, _require as check
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from player_machine import Machine
from windows_machine import WindowsMachine
from windows_pe_check import load_dll

HIGH = 1 << 63
MASK = 2 * HIGH - 1
U32 = (1 << 32) - 1
PUSH = "<graphwarrust::graphwar_event_queue::GraphwarEventQueue>::add_event"


def originals(history):
    linux = LinuxOracle()
    check(linux.rq(0x9BAC80) == 0x3D3530)
    yield "Linux", linux, 0x470EB0, 0x3D3530
    yield "Android", AndroidOracle(), 0x4A7160, 0x3D7A40
    win = WindowsMachine()
    yield (
        "Windows",
        win,
        win.method(GSM, "fire_functions", 0x564E0),
        win.pe.image_base + 0x18C9C0,
    )
    if history:
        from macos_history import load

        versions, _ = load()
    else:
        versions = {"2.0.60": images()}
    for version, slices in versions.items():
        for image in slices.values():
            yield (
                f"macOS {image.arch} {version}",
                MachMachine(image),
                image.one(NAME + "fire_functions"),
                image.one(PUSH),
            )


def player(path):
    with path.open("rb") as f:
        header = f.read(20)
    if header[:2] == b"MZ":

        class PlayerDLL(WindowsMachine):
            @staticmethod
            def specimen():
                return load_dll(path, expect_sha=False)

        m = PlayerDLL()
        data = m.pe.data
    elif header[:4] == b"\x7fELF" and header[18:] == b"\xb7\0":
        m = A64(path)
        data = m.data
    else:
        m = Machine(path)
        data = None
    if data is None:
        symbols = m.symbols
    else:
        raw = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
        check(path.read_bytes() == data, "file changed during inspection")
        symbols = [
            (int(row[0], 16), row[2])
            for line in raw.splitlines()
            if len(row := line.split(maxsplit=2)) == 3 and row[1] in ("t", "T")
        ]

    def one(owner, name):
        matches = {
            pc
            for pc, sym in symbols
            if sym.endswith((owner + ">::" + name, owner + "::" + name))
        }
        check(len(matches) == 1, (owner, name, matches))
        return matches.pop()

    return (
        str(path),
        m,
        one("GraphwarGameStateManager", "fire_functions"),
        one("GraphwarEventQueue", "add_event"),
    )


def run(name, m, entry, push, trace, early=False):
    uc = m.uc
    a64 = isinstance(m, A64) or isinstance(m, MachMachine) and m.arm
    if a64:
        pc, sp = arm.UC_ARM64_REG_PC, arm.UC_ARM64_REG_SP
        args = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1)
    else:
        pc, sp = x86.UC_X86_REG_RIP, x86.UC_X86_REG_RSP
        args = (
            m.ARGS[:2]
            if isinstance(m, WindowsMachine)
            else (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI)
        )
    gsm, queue, buf = m.alloc(296), m.alloc(128), m.alloc(64)
    stack = 0x7000000000
    uc.mem_map(stack, 0x10000)

    def bits(ptr):
        return int.from_bytes(m.rd(ptr, 4), "little")

    def add(*event):
        if trace:
            print(f"{uc.reg_read(pc):#x}", event)
        log.append(event)

    def sent(u, *unused):
        target, event = (u.reg_read(a) for a in args)
        check(target == queue + 24 and m.rq(queue + 16) == MASK)
        check(m.rd(gsm + 288, 1) == b"\x03")
        check(m.rq(gsm + 88) == len(ids))
        tag = m.rq(event) - HIGH
        check(tag in (30, 33), ("unexpected event", tag))
        payload = m.rd(event + 8, 1)[0] if tag == 30 else bits(event + 8)
        add("send", tag, payload)
        if a64:
            u.reg_write(pc, u.reg_read(arm.UC_ARM64_REG_LR))
        else:
            top = u.reg_read(sp)
            u.reg_write(pc, m.rq(top))
            u.reg_write(sp, top + 8)

    def read(u, kind, p, n, value, extra):
        check(n == 4 and (p - buf) % 4 == 0)
        add("read", (p - buf) // 4, bits(p), m.rq(queue + 16))

    def borrow(u, kind, p, n, value, extra):
        check(p == queue + 16 and n == 8)
        value &= MASK
        check(value in (MASK, 0) and m.rq(p) == MASK - value)
        add("borrow" if value else "release")
        if value and change and len(log) > 1:
            i = sum(op == ("borrow",) for op in log) - 2
            m.wr(buf + 4 * i, struct.pack("<I", ids[i] ^ U32))

    def clear(u, kind, p, n, value, extra):
        check(p == gsm + 88 and n == 8 and value == 0)
        check(m.rq(queue + 16) == 0 and m.rq(gsm + 88) == len(ids))
        add("clear")
        u.emu_stop()

    uc.hook_add(UC_HOOK_CODE, sent, begin=push, end=push)
    uc.hook_add(UC_HOOK_MEM_READ, read, begin=buf, end=buf + 63)
    uc.hook_add(UC_HOOK_MEM_WRITE, borrow, begin=queue + 16, end=queue + 23)
    uc.hook_add(UC_HOOK_MEM_WRITE, clear, begin=gsm + 88, end=gsm + 95)
    steps = 0
    for ids, change in [
        ([], False),
        ([0], False),
        ([1, 7, 1, U32], False),
        ([2, 0, 2, U32], True),
    ]:
        log = []
        m.wr(gsm, bytes(296))
        m.wr(gsm + 216, struct.pack("<Q", queue))
        m.wr(gsm + 288, b"\x02")
        m.wr(queue, struct.pack("<3Q", 2, 1, 0))
        m.wr(gsm + 72, struct.pack("<3Q", 16, buf, len(ids)))
        m.wr(buf, struct.pack("<16I", *ids, *([0] * (16 - len(ids)))))
        uc.reg_write(args[0], gsm)
        uc.reg_write(sp, stack + 0xF000 if a64 else stack + 0xEFF8)
        uc.emu_start(entry, 0, count=4096)
        check(log and log[-1] == ("clear",), (name, hex(uc.reg_read(pc)), log))
        expected = [("borrow",), ("send", 30, 3), ("release",)]
        for i, soldier in enumerate(ids):
            value = soldier ^ (U32 if change and not early else 0)
            first = [("borrow",), ("read", i, value, 0 if early else MASK)]
            expected.extend(first[::-1] if early else first)
            expected.extend([("send", 33, value), ("release",)])
        expected.append(("clear",))
        check(log == expected, (name, log, expected))
        check(m.rq(gsm + 88) == 0 and m.rq(gsm + 80) == buf)
        steps += len(log)
    print(
        name,
        hex(entry),
        "4 cases",
        steps,
        "steps",
        "early load" if early else "borrow first",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--player", action="append", default=[], type=Path)
    parser.add_argument("--previous", action="append", default=[], type=Path)
    if not __debug__:
        parser.error("run with assertions enabled")
    args = parser.parse_args()
    for item in originals(args.history):
        run(*item, args.trace)
    for role, paths in ((False, args.player), (True, args.previous)):
        for path in paths:
            run(*player(path), args.trace, role)


if __name__ == "__main__":
    main()
