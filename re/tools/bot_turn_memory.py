#!/usr/bin/env python3
"""Observe soldier lookup at bot turn start, before a worker can run.

Linux dispatches nine turns, using bot_result_memory's native mailbox and
synthetic results. Android runs just the lookup and capture instructions,
with a seeded table. Compare population moves separately from lookup order.
"""

import argparse
import gc
from pathlib import Path
import re
import struct
import subprocess

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn import arm64_const as a

from player_machine import DI, SI, IP, SP, player_elf_machines
from bot_result_memory import CASES, Receipt, check, pack, rows
from crossarch_emu import A64, STACK
from linux_oracle import LinuxOracle
from manager_callbacks import seed_map
from module_container_oracle import AndroidOracle


class Lookup:
    def __init__(self, m, arm=False):
        self.m = m
        self.arm = arm
        self.active = False
        m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.observe)
        m.uc.ctl_flush_tb()

    def begin(self, bot, soldier, entry):
        self.log = []
        self.seed = bot + 88
        self.key = soldier
        self.entry = entry
        self.ctrl = self.m.rq(bot + 56) if self.m.rq(bot + 80) else None
        if self.ctrl:
            self.limit = self.ctrl + self.m.rq(bot + 64) + 1 + (8 if self.arm else 16)
        self.fields = {bot + 80: "N", bot + 104: "P", bot + 112: "p"}
        if entry:
            self.fields.update({entry: "K", entry + 80: "F"})
            for i, role in enumerate("abc"):
                self.fields[entry + 56 + 8 * i] = role
        self.active = True

    def hash(self, seed, ptr, ret):
        if self.active and seed == self.seed:
            check(self.m.rd(ptr, 4) == struct.pack("<I", self.key), "wrong key")
            self.log.append(("H", ret))

    def observe(self, u, op, addr, size, val, _):
        if not self.active:
            return
        role = self.fields.get(addr)
        if self.ctrl and self.ctrl <= addr < self.limit:
            role = "D"
        if role:
            check(size == {"F": 1, "K": 4}.get(role, 8), (role, size))
            if op == UC_MEM_WRITE:
                check(role in "abc", ("unexpected write", role))
                role = role.upper()
            self.log.append((role, u.reg_read(a.UC_ARM64_REG_PC if self.arm else IP)))

    def finish(self, old, original, trace):
        self.active = False
        if self.entry:
            check(
                self.m.rd(self.entry + 56, 24) == pack(0, 8, 0), "population not taken"
            )
        case = "hit" if self.entry else "miss" if self.ctrl else "empty"
        sites = " ".join(f"{kind}@{pc:x}" for kind, pc in self.log)
        if trace:
            print(case, sites)
        seen = "".join(kind for kind, pc in self.log)
        expect = expected(case, old, self.arm)
        lookups = "".join(k for k in seen if k not in "NPp")
        wanted = "".join(k for k in expect if k not in "NPp")
        check(lookups == wanted, ("lookup or transfer", case, lookups, wanted, sites))
        check(seen == expect, ("settings or length", case, seen, expect, sites))
        if original and self.entry:
            check(
                [(k, p) for k, p in self.log if k in "HKF"]
                == (
                    [
                        ("H", 0x4AF788),
                        ("K", 0x4AF7D4),
                        ("F", 0x4AF820),
                        ("H", 0x4AF850),
                        ("K", 0x4AF8A0),
                    ]
                    if self.arm
                    else [
                        ("H", 0x479B39),
                        ("K", 0x479B8A),
                        ("F", 0x479BBA),
                        ("H", 0x479BE6),
                        ("K", 0x479C3B),
                    ]
                ),
                sites,
            )
        return case, seen


def expected(case, old, arm):
    # Pp = 16 bytes of settings, N = count, H = hash return, D = control bytes,
    # K = matching key, F = carving flag, abc / ABC = vector reads / writes.
    step = "HD" if arm else "HDD"
    if old:
        hit = "KabABcFC" if arm else "KabcABCF"
        return "N" + {"empty": "", "miss": step, "hit": step + hit}[case] + "Pp"
    return ("NPp" if arm else "PpN") + {
        "empty": "",
        "miss": step * 2,
        "hit": step + "KF" + step + "KabcABC",
    }[case]


class Linux(Receipt):
    def hasher(self, u, pc, size, data):
        if not self.tracking and self.probe.active:
            self.probe.hash(u.reg_read(DI), u.reg_read(SI), self.m.rq(u.reg_read(SP)))
        super().hasher(u, pc, size, data)

    def turn(self, soldier):
        m = self.m
        found = [p for p in rows(m, self.bot + 56, 88) if m.u32(p) == soldier]
        check(len(found) == int(soldier in self.remember))
        self.probe.begin(self.bot, soldier, found[0] if found else None)
        super().turn(soldier)
        self.results.append(self.probe.finish(self.old, not self.player, self.trace))

    def run(self, old, trace):
        self.results, self.old, self.trace = [], old, trace
        self.probe = Lookup(self.m)
        for row in CASES:
            self.case(row)
        return self.results


def arm_sites(m, path):
    # Start immediately after the last module is released. Stop at the
    # lifecycle call; the captured job is in x5.
    if not path:
        return 0x4AF76C, 0x4AF978, 0x3EC7F0, 21
    symbols = subprocess.check_output(["nm", "-SC", "--defined-only", path], text=True)
    lines = [s.split(maxsplit=3) for s in symbols.splitlines()]
    [turn] = [
        row
        for row in lines
        if row[-1].endswith("::GraphwarComputerPlayerManager>::handle_turn_info_event")
    ]
    [hasher] = [
        int(row[0], 16) for row in lines if row[-1].endswith("::hash_one::<&u32>")
    ]
    [spawn] = [
        int(row[0], 16)
        for row in lines
        if row[-1].startswith("std::thread::lifecycle::spawn_unchecked::<")
        and turn[-1] + "::{closure#2}" in row[-1]
    ]
    addr, n = [int(v, 16) for v in turn[:2]]
    body = list(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(m.rd(addr, n), addr))
    [end] = [
        i.address for i in body if i.mnemonic == "bl" and int(i.op_str[1:], 0) == spawn
    ]
    release = max(
        i.address
        for i in body
        if i.address < end and i.mnemonic == "bl" and int(i.op_str[1:], 0) != hasher
    )
    loads = {
        int(match[1])
        for i in body
        if release < i.address < end
        and i.mnemonic == "ldur"
        and (match := re.fullmatch(r"x\d+, \[x(\d+), #-0x28\]", i.op_str))
    }
    [reg] = loads
    return release + 4, end, hasher, reg


def arm_run(path, old, trace):
    vm = A64(path) if path else AndroidOracle()
    start, stop, hasher, base = arm_sites(vm, path)
    print("Android lookup slice", hex(start), hex(stop), "x" + str(base))
    linux = LinuxOracle()
    probe = Lookup(vm, True)
    u = vm.uc

    def hashed(u, pc, size, data):
        probe.hash(
            u.reg_read(a.UC_ARM64_REG_X0),
            u.reg_read(a.UC_ARM64_REG_X1),
            u.reg_read(a.UC_ARM64_REG_LR),
        )

    u.hook_add(UC_HOOK_CODE, hashed, begin=hasher, end=hasher)
    u.ctl_flush_tb()
    results = []
    params = struct.pack("<4I", 3, 10, 5, 5)
    sp = STACK + 0x80000
    for key, flag in ((None, 0), (102, 1), (101, 0), (101, 1)):
        bot = vm.alloc(120)
        payload = pack(4, vm.alloc(4 * 48), 2)
        entries = {}
        if key:
            entries[key] = pack(key) + bytes(48) + payload + pack(flag)
        seed_map(linux, vm, bot + 56, 88, entries)
        vm.wr(bot + 104, params)
        hit = key == 101
        entry = next(LinuxOracle.buckets(vm, bot + 56, 88)) if hit else None
        # Seed the live-in key and its spill slots; no pointees such as
        # the mask or module Arcs are followed in this slice.
        vm.wr(sp, struct.pack("<I", 101) * 256)
        u.reg_write(a.UC_ARM64_REG_SP, sp)
        for i in range(19, 29):
            reg = getattr(a, f"UC_ARM64_REG_X{i}")
            u.reg_write(reg, bot + 120 if i == base else 101)
        probe.begin(bot, 101, entry)
        u.emu_start(start, stop, count=5000)
        check(u.reg_read(a.UC_ARM64_REG_PC) == stop, "unexpected Android call path")
        job = u.reg_read(a.UC_ARM64_REG_X5)
        check(sp <= job <= sp + 1024 - 136, "job outside synthetic stack")
        check(vm.rd(job + 108, 20) == struct.pack("<I", 101) + params, "job params")
        check(
            vm.rd(job + 40, 24) == (payload if hit else pack(0, 8, 0)), "job population"
        )
        check(vm.rd(job + 129, 1) == bytes([flag if hit else 0]), "job carving")
        results.append(probe.finish(old, not path, trace))
    return results


def exercise(path, old, arm, trace):
    label = "reference" if path is None else ("previous" if old else "player")
    result = arm_run(path, old, trace) if arm else Linux(path).run(old, trace)
    check([key for key, _ in result] == ["empty", "miss"] + ["hit"] * (2 if arm else 7))
    for key, observed in result:
        check(
            (observed == expected(key, not old, arm)) == (arm and key == "empty"),
            "opposite role",
        )
    print(
        label,
        "Android slice" if arm else "Linux",
        len(result),
        dict(result),
        "hashes",
        sum(s.count("H") for _, s in result),
    )
    gc.collect()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    for name in ("player", "previous"):
        parser.add_argument(
            "--" + name, type=Path, nargs="+", action="extend", default=[]
        )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    machines = player_elf_machines(args.player, args.previous)
    if not machines:
        parser.error("supply a current or previous player")
    for arm in (False, True):
        exercise(None, False, arm, args.trace)
    for path, machine in machines.items():
        exercise(path, path in args.previous, machine == 183, args.trace)
    for machine, platform in ((62, "Linux"), (183, "Android")):
        if not any(machines[p] == machine for p in args.player):
            print("SKIP current", platform, "player comparison")


if __name__ == "__main__":
    main()
