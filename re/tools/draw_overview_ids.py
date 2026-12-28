#!/usr/bin/env python3
"""Compare local ID loads, manager borrows and orientation flags on Linux and Android.

Use the full client registry. Construct teams and active players through guest
methods. Only local IDs and the bot key table are supplied, as in draw_util_oracle.
A separate synthetic substitution exposes data flow, never a legal runtime write.
"""

import argparse
import gc
import hashlib
import json
from pathlib import Path
import struct

import capstone as cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, arm64_const as arm
from history_recording_pair import REGISTRY, ArmRoom, LinuxRoom
from linux_oracle import ROOT, _require as check
from player_machine import player_elf_machines
from player_machine import DI, IP, SI

NAMES = ("LocalPlayer", "ComputerPlayer", "Team", "Turn")
U32 = 2**32 - 1


def check_handles(types, handles):
    check(
        [types[h] for h in handles] == [f"Graphwar{owner}Manager" for owner in NAMES],
        "legacy getter order",
    )


def locate(g, entry, is_arm, player, legacy):
    md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM) if is_arm else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md.detail = True
    calls = []
    for ins in md.disasm(g.rd(entry, 0x520), entry):
        if ins.mnemonic not in ("bl", "call"):
            continue
        a = ins.operands[0]
        if is_arm or a.type == X86_OP_IMM:
            target = a.imm
        else:
            check(a.type == X86_OP_MEM and a.mem.base == X86_REG_RIP)
            target = g.rq(ins.address + ins.size + a.mem.disp)
        calls.append(target)
        if len(calls) == 7:
            break
    check(len(set(calls)) == 7)
    if player:
        names = g.names if is_arm else g.symbols
        for pc, owner in zip(calls[:4], NAMES):
            if legacy:
                check(
                    (pc, REGISTRY + "::get_module") in names, ("legacy getter", hex(pc))
                )
                continue
            check(
                any(
                    p == pc and "::get_module::<" in n and n.endswith(f"::Graphwar{owner}Manager>")
                    for p, n in names
                )
            )
        check(calls[4] == g.pick("::GraphwarTurnManager>::get_current_turn_players"))
        check(calls[5] == g.pick("::GraphwarTeamManager>::get_team"))
        check(any(p == calls[6] and "::hash_one" in n for p, n in names))
    elif is_arm:
        check(calls == [0x4A0C64, 0x4A0E14, 0x4A0FC4, 0x49FD34, 0x49A918, 0x499798, 0x3EC7F0])
    else:
        check(g.rq(0x9BAC98) == 0x3C2530)
        check(calls == [0x46C430, 0x46B460, 0x46B8B0, 0x46B740, 0x463340, 0x3C2120, 0x47DEC0])
    return calls


class Overview:
    def __init__(self, is_arm, path=None):
        self.arm = is_arm
        self.g = g = ArmRoom(path) if is_arm else LinuxRoom(path)
        self.pc, self.arg, self.arg2 = (
            (arm.UC_ARM64_REG_PC, arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1)
            if is_arm
            else (IP, DI, SI)
        )
        if is_arm:
            print("Android", hashlib.sha256(g.data).hexdigest())
        if path:
            self.entry = g.pick("::GraphwarDrawUtil>::get_team_overview")
            self.add = g.pick("::GraphwarTeamManager>::add_to_team")
            self.turn = g.pick("::GraphwarTurnManager>::set_turn")
            self.mode = g.pick("::GraphwarTurnManager>::set_turn_mode")
        elif is_arm:
            self.entry, self.add, self.turn, self.mode = 0x4C3B38, 0x498F8C, 0x49AF84, 0x49A1F4
        else:
            self.entry, self.add, self.turn, self.mode = 0x4BE6E0, 0x3C17D0, 0x4638F0, 0x462D20
        self.legacy = (
            is_arm
            and path is not None
            and any(name == REGISTRY + "::get_module" for _, name in g.names)
        )
        self.calls = locate(g, self.entry, is_arm, path is not None, self.legacy)
        check(g.invoke(self.entry, 0) & U32 == 0)
        self.current = None
        self.trace = None
        self.data = g.alloc(128)
        self.ctrl = g.alloc(120 * 16 + 32) + 120 * 16
        self.key = g.alloc(4)
        self.sites = set()
        g.uc.hook_add(UC_HOOK_MEM_READ, self.read, begin=self.data, end=self.data + 127)
        for addr in self.calls:
            g.uc.hook_add(UC_HOOK_CODE, self.enter, begin=addr, end=addr)
        g.uc.ctl_flush_tb()

    def borrows(self):
        return tuple(self.g.rq(rc + 16) for rc in self.registered)

    def read(self, u, op, address, n, *_):
        if self.trace is not None:
            check(n == 4 and not (address - self.data) % 4)
            j = (address - self.data) // 4
            self.trace.append(("id", j, self.g.u32(address), self.borrows()))
            self.sites.add((u.reg_read(self.pc), self.borrows()[3]))

    def enter(self, u, pc, *_):
        if self.trace is None:
            return
        g = self.g
        j = self.calls.index(pc)
        arg, arg2 = u.reg_read(self.arg), u.reg_read(self.arg2)
        if j < 4:
            check(arg == self.table + 24)
            self.trace.append(("lookup", NAMES[j], self.borrows()))
        elif j == 4:
            check((arg if self.arm else arg2) == self.turns + 24)
            self.trace.append(("turn", self.borrows()))
        elif j == 5:
            check(arg == self.teams + 24)
            self.trace.append(("team", arg2 & U32, self.borrows()))
            if self.swap:
                check(self.g.u32(self.data) == 7)
                g.wr(self.data, struct.pack("<I", 8))
        elif arg == self.bots + 80:
            self.trace.append(("bot", self.g.u32(arg2), self.borrows()))

    def open(self, data):
        state = (data["teams"], data["turn"], data["mode"])
        if self.current == state:
            return
        self.current = state
        g = self.g
        g.open_client()
        self.table = g.rq(g.modules)
        handles = []
        for get in self.calls[:4]:
            rc = g.invoke(get, self.table + 24)
            check(rc and g.rq(rc) >= 2)
            g.wr(rc, struct.pack("<Q", g.rq(rc) - 1))
            handles.append(rc)
        if self.legacy:
            check_handles(g.legacy_module_types(), handles)
        self.registered = (self.table, *handles)
        self.local, self.bots, self.teams, self.turns = handles
        check(g.rq(self.local + 56) == self.local and g.rq(self.bots + 24) == self.bots)
        for pid, team in data["teams"]:
            g.invoke(self.add, self.teams + 24, pid, team)
        for j, pid in enumerate(data["turn"]):
            g.invoke(self.turn, self.turns + 24, pid, j + 1000)
        g.invoke(self.mode, self.turns + 24, data["mode"])
        check(self.borrows() == (0,) * 5)

    def inputs(self, ids, bots):
        g = self.g
        check(len(ids) <= 32 and len(bots) <= 14)
        if ids:
            g.wr(self.data, struct.pack(f"<{len(ids)}I", *ids))
        g.wr(self.local + 24, struct.pack("<3Q", len(ids), self.data, len(ids)))
        group = bytearray([255] * 16)
        for key in bots:
            g.wr(self.key, struct.pack("<I", key))
            h = g.invoke(self.calls[6], self.bots + 80, self.key)
            j = h & 15
            while group[j] != 255:
                j = (j + 1) & 15
            group[j] = h >> 57
            g.wr(self.ctrl - (j + 1) * 120, g.rd(self.key, 4))
        g.wr(self.ctrl, bytes(group) * 2)
        g.wr(self.bots + 48, struct.pack("<4Q", self.ctrl, 15, 14 - len(bots), len(bots)))

    def run(self, data, swap=False):
        self.open(data)
        self.inputs(data["local"], data["bots"])
        g = self.g
        before = [g.rd(rc, 24) for rc in self.registered]
        self.swap = swap
        self.trace = []
        result = g.invoke(self.entry, g.client) & U32
        trace, self.trace = self.trace, None
        check(before == [g.rd(rc, 24) for rc in self.registered])
        return result, trace


def expected(data, previous, swap=False):
    trace = [("lookup", label, (1, 0, 0, 0, 0)) for label in NAMES]
    trace.append(("turn", (0, 0, 0, 0, 1)))
    for j, pid in enumerate(data["local"]):
        trace.append(("id", j, pid, (0, 1, 0, int(not previous), 0)))
        trace.append(("team", pid, (0, 1, 0, 1, 0)))
        if not previous:
            trace.append(("id", j, 8 if swap else pid, (0, 1, 0, 0, 0)))
        if data["bots"]:
            trace.append(("bot", pid, (0, 1, 1, 0, 0)))
    return trace


def exercise(path, is_arm, previous, negative):
    vm = Overview(is_arm, path)
    rows = [
        json.loads(s) for s in (ROOT / "fixtures/draw_util_truth.jsonl").read_text().splitlines()
    ]
    check(len(rows) == 170)
    rows.sort(key=lambda d: (d["teams"], d["turn"], d["mode"]))
    for i, d in enumerate(rows):
        flags, trace = vm.run(d)
        check(flags == d["packed"], (i, d, flags))
        check(trace == expected(d, previous), (i, d, trace))
    print(hex(vm.entry), "loads", [(hex(pc), b) for pc, b in sorted(vm.sites)])
    check(sum(len(d["local"]) for d in rows) == 191)
    print("170 packed flags, 191 local IDs in 22-module clients")
    if negative:
        if vm.legacy:
            types = vm.g.legacy_module_types()
            for i in range(3):
                bad = list(vm.registered[1:])
                bad[i], bad[i + 1] = bad[i + 1], bad[i]
                try:
                    check_handles(types, bad)
                except AssertionError as error:
                    check(error.args == ("legacy getter order",), error)
                else:
                    raise AssertionError(("accepted swapped getters", i))
            print("rejected 3 legacy getter swaps")
        for turn, selected in [([7], previous), ([8], not previous)]:
            d = dict(teams=[[7, 0], [8, 1]], turn=turn, local=[7], bots=[8], mode=1)
            flags, trace = vm.run(d, swap=True)
            check(trace == expected(d, previous, True), trace)
            check(trace != expected(d, not previous, True))
            check(flags == 1 + int(selected) * 65536, (turn, flags, trace))
            print("synthetic local 7 to 8", turn, hex(flags))
    del vm
    gc.collect()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--previous", type=Path, action="append", default=[])
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    machines = player_elf_machines(args.previous, args.player)
    for is_arm in (False, True):
        exercise(None, is_arm, False, args.negative)
    for previous, paths in [(True, args.previous), (False, args.player)]:
        for path in paths:
            exercise(path, machines[path] == 183, previous, args.negative)
    if not args.player:
        print("SKIP updated player: no library supplied")


if __name__ == "__main__":
    main()
