#!/usr/bin/env python3
"""Observe a bot key read in the real handle_tick body on Linux and Android.

Use a single synthetic bot bucket and intercept one try_recv. The formatter,
first-soldier insert and both queue writes are real. Stop on taking the handle
or entering the conflicting queue borrow panic. No native thread is created.
"""

import argparse
import gc
import hashlib
import struct
import subprocess
from pathlib import Path

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_HOOK_CODE, arm64_const as a

from bot_exit_receiver import pack, rows
from crossarch_emu import A64
from linux_oracle import REF_DIR, _require as check
from module_container_oracle import AndroidOracle
from player_machine import Machine, IP, SP, SI, DI, AX, rustc_196, player_elf_machines

LINUX = REF_DIR / "game/libgraphwarrust.so"
ANDROID = REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"
HIGH = 1 << 63
MAX = (1 << 64) - 1
KEY = 0xA1B2C3D4


class Stop(Exception):
    pass


def sites(path, original, arm):
    if original and not arm:
        return 0x4785F0, {0x3F99E0: False}, 0x3D3530, 0x9252F0
    table = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
    entries = {(int(pc, 16), n) for pc, _, n in (line.split(" ", 2) for line in table.splitlines())}

    def one(owner, method):
        [pc] = {p for p, n in entries if n.endswith((owner + "::" + method, owner + ">::" + method))}
        return pc

    polls = {
        pc: "mpmc::list::Channel<" in n
        for pc, n in entries
        if ("mpmc::Receiver<" in n or "mpmc::list::Channel<" in n) and n.endswith("::try_recv")
    }
    check(polls, "no try_recv")
    return (
        one("GraphwarComputerPlayerManager", "handle_tick"),
        polls,
        one("GraphwarEventQueue", "add_event"),
        one("core::cell", "panic_already_borrowed"),
    )


class Probe:
    def __init__(self, path, role, arm):
        orig = self.orig = role == "original"
        self.role, self.arm = role, arm
        m = self.m = (AndroidOracle() if orig else A64(path)) if arm else Machine(path, reference=orig)
        self.ip = a.UC_ARM64_REG_PC if arm else IP
        self.first = a.UC_ARM64_REG_X0 if arm else DI
        self.second = a.UC_ARM64_REG_X1 if arm else SI
        self.rust196 = orig or rustc_196(path)
        self.tick, polls, push, panic = sites(path, orig, arm)
        if orig:
            if arm:
                check((self.tick, push, panic) == (0x4AE624, 0x3D7A40, 0x836C70) and 0x42E87C in polls)
            else:
                check(m.rq(0x9BAC98) == 0x3C2530 and m.rq(0x9BAC80) == push and m.rq(0x9BA6D0) == panic)
        print(role, path.parent.name, hex(self.tick), hashlib.sha256(path.read_bytes()).hexdigest())
        self.manager = m.alloc(72)
        self.queue = m.alloc(88)
        self.storage = m.alloc(2 * 72)
        self.channel = m.alloc(16)
        self.empty = m.alloc(32)
        m.wr(self.empty, b"\xff" * 32)
        ctrl = m.alloc(16 * 120 + 32) + 16 * 120
        m.wr(ctrl, (b"\x01" + b"\xff" * 15) * 2)
        self.bot = ctrl - 120
        self.hold = self.queue + 16
        m.wr(self.manager, pack(0, self.queue, 0, ctrl, 15, 13, 1, 42, 24))
        self.tokens, self.result = m.alloc(16), m.alloc(48)
        m.wr(self.tokens, struct.pack("<Qd", 17, 3.0))
        m.wr(self.result, pack(1, self.tokens, 1) + struct.pack("<ddiI", 12.5, 10.0, 1, 0))
        self.ev = m.alloc(72)
        m.wr(self.ev, pack(HIGH, 1))
        for pc, direct in polls.items():
            m.uc.hook_add(UC_HOOK_CODE, self.poll, direct, begin=pc, end=pc)
        for pc, cb in ((push, self.push), (panic, self.panic)):
            m.uc.hook_add(UC_HOOK_CODE, cb, begin=pc, end=pc)
        m.uc.hook_add(UC_HOOK_MEM_READ, self.key, begin=self.bot, end=self.bot + 3)
        for addr in (self.hold, self.bot + 24):
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=addr, end=addr)
        m.uc.ctl_flush_tb()

    def record(self, u, name):
        self.trace.append((name, u.reg_read(self.ip)))

    def key(self, u, _, addr, n, value, data):
        check((addr, n) == (self.bot, 4), (addr - self.bot, n))
        self.record(u, "key")
        check(
            self.m.rq(self.hold) == (int(self.case == "busy") if self.role == "previous" else MAX),
            self.trace,
        )

    def poll(self, u, pc, size, direct):
        self.record(u, "poll")
        m = self.m
        check(u.reg_read(self.first if self.arm else SI) == (self.channel if direct else self.bot + 8))
        out = u.reg_read(a.UC_ARM64_REG_X8 if self.arm else DI)
        if self.case == "pending":
            m.wr(out, pack(HIGH if self.rust196 else MAX, 0, 0))
        else:
            m.wr(out, pack(1, self.result, 1))
        if self.arm:
            u.reg_write(self.ip, u.reg_read(a.UC_ARM64_REG_LR))
        else:
            sp = u.reg_read(SP)
            u.reg_write(AX, out)
            u.reg_write(SP, sp + 8)
            u.reg_write(IP, m.rq(sp))

    def push(self, u, pc, size, data):
        m = self.m
        r = u.reg_read(self.second)
        check(u.reg_read(self.first) == self.queue + 24 and m.rq(self.hold) == MAX)
        tag = m.rq(r) - HIGH
        check(tag in (34, 32))
        check(m.rd(r + (32 if tag == 34 else 8), 4) == struct.pack("<I", KEY))
        self.record(u, str(tag))

    def write(self, u, _, addr, n, value, data):
        m = self.m
        check(n == 8)
        if addr == self.bot + 24:
            check(m.rq(addr) == 7 and value == 0 and m.rq(self.hold) == 0)
            self.record(u, "take")
            raise Stop
        check((m.rq(addr), value & MAX) in [(0, MAX), (MAX, 0)])
        self.record(u, "lock" if value else "unlock")

    def panic(self, u, pc, n, data):
        self.record(u, "panic")
        location = u.reg_read(self.first)
        m = self.m
        if self.orig:
            check(m.rq(location + 8) == len(b"src/graphwar_computer_player_manager.rs"))
            check(m.rd(m.rq(location), m.rq(location + 8)) == b"src/graphwar_computer_player_manager.rs")
            check(struct.unpack("<II", m.rd(location + 16, 8)) == (245, 42))
        check(m.rq(self.hold) == 1)
        raise Stop

    def test(self, case):
        m = self.m
        self.case = case
        self.trace = []
        idle = 3 if self.rust196 else MAX
        slot = pack(idle if case == "idle" else 1, self.channel, 7, 0, 0, 101)
        soldiers = pack(self.empty, 0, 0, 0, 11, 22)
        m.wr(self.bot, pack(KEY) + slot + soldiers + pack(3, 0))
        m.wr(self.queue, pack(2, 1, int(case == "busy"), 2, self.storage, 0, 0, 0, 8, 0, 0))
        try:
            if self.arm:
                AndroidOracle.invoke(m, self.tick, self.manager, self.ev)
            else:
                m.invoke(self.tick, self.manager, self.ev)
        except Stop:
            pass
        print(case, " ".join(f"{k}:{p:x}" for k, p in self.trace))
        ready = case in ("busy", "ok")
        prev = self.role == "previous"
        order = [] if case == "idle" else ["key", "poll"] if prev else ["poll"]
        if case == "ok":
            order += (
                ["lock"] + ([] if prev else ["key"]) + ["34", "unlock", "lock", "32", "unlock", "take"]
            )
        elif case == "busy":
            order += ["panic"]
        check([k for k, p in self.trace] == order, (case, order, self.trace))
        if self.orig and case == "ok":
            sites = [pc for k, pc in self.trace if k in ("poll", "lock", "key", "take")]
            expected = (
                [0x42E87C, 0x4AEAFC, 0x4AEB04, 0x4AEB48, 0x4AEB7C]
                if self.arm
                else [0x3F99E0, 0x478CAB, 0x478CB3, 0x478D08, 0x478D44]
            )
            check(sites == expected, (sites, expected))
        found = rows(m, self.bot + 56, 88)
        check(len(found) == int(ready))
        if ready:
            check(m.rd(found[0], 4) == struct.pack("<I", 101))
            check(m.rd(m.rq(found[0] + 16), 16) == m.rd(self.tokens, 16))
        check(m.rq(self.queue + 48) == 2 * int(case == "ok"))
        check(m.rq(self.hold) == int(case == "busy"))
        if case == "ok":
            p = self.storage
            check(m.rq(p) == HIGH + 34 and m.rq(p + 72) == HIGH + 32)
            check(m.rq(p + 24) == 4 and m.rd(m.rq(p + 16), 4) == b"3.00")
            check(m.rd(p + 32, 4) == m.rd(p + 80, 4) == struct.pack("<I", KEY))


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    for g in ("previous", "player"):
        cli.add_argument("--" + g, action="extend", nargs="+", type=Path, default=[])
    args = cli.parse_args()
    if not __debug__:
        cli.error("machine checks require assertions")
    libs = player_elf_machines(args.player, args.previous)
    if not libs:
        cli.error("provide --player or --previous for comparison")
    for machine, platform in ((62, "Linux"), (183, "Android")):
        if not any(libs[p] == machine for p in args.player):
            print("SKIP current", platform, "player comparison")
    images = [(LINUX, "original", False), (ANDROID, "original", True)]
    images.extend(
        (p, "previous" if p in args.previous else "player", machine == 183)
        for p, machine in libs.items()
    )
    for path, role, arm in images:
        probe = Probe(path, role, arm)
        for c in ["idle", "pending", "busy", "ok"]:
            probe.test(c)
        del probe
        gc.collect()


if __name__ == "__main__":
    main()
