#!/usr/bin/env python3
"""Exercise real state changes, queue appends and turn-data queries together.

Supply only the turn handle at get_module_wk and synthetic manager data.
Start with a wrapped two-slot FIFO holding an older scalar event. Re-enter
the same state, change modes and clear the old length before one transition.
Re-use the actual pending Vec as the next call's input in each guest.
Stop four separate guests at the borrow-conflict panic entries before unwind.
"""

import argparse
from collections import Counter
import gc
import json
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm

from crossarch_emu import A64
from game_state_platforms import HIGH, MAX, platforms
from linux_oracle import LinuxOracle, ROOT, _require as check
from macos_machine import MachMachine, mac_imports
from manager_callbacks import seed_map
from module_container_oracle import AndroidOracle
from player_machine import AX, DI, SI, DX, IP, SP, player_elf_machines
from target_turn_handles import load, q
from turn_lists import cases, vector
from windows_machine import WindowsMachine

THIRTY = HIGH + 30
OLD = q(THIRTY) + bytes([1]) + bytes(63)


def builds(players):
    for name, m, state, _, sites in platforms(False, lse=True):
        push, _, get, turn, free = sites
        if isinstance(m, MachMachine):
            data = m.image.one(
                "<graphwarrust::graphwar_turn_manager::GraphwarTurnData>::get_current_turn_soldiers"
            )
        elif isinstance(m, WindowsMachine):
            data = m.method(
                ("graphwar_turn_manager", "GraphwarTurnData"),
                "get_current_turn_soldiers",
                0x4A470,
            )
        else:
            data = 0x499D7C if isinstance(m, A64) else 0x4628D0
        yield name, m, state, (push, get, turn, data, free)
    for path, machine in players.items():
        m, s = load(path, machine == 183)
        d = [
            p
            for p, name in m.symbols
            if name.endswith(
                (
                    "GraphwarTurnData>::get_current_turn_soldiers",
                    "GraphwarTurnData::get_current_turn_soldiers",
                )
            )
        ]
        [data] = d
        yield (
            str(path),
            m,
            s["state"],
            (
                s["count"],
                s["turn"],
                s["pending"],
                data,
                m.pick("__rustc::__rust_dealloc"),
            ),
        )


class Transitions:
    def __init__(self, m, state, sites):
        self.m = m
        self.state = state
        self.mac = isinstance(m, MachMachine)
        self.a64 = isinstance(m, A64) or (self.mac and m.arm)
        self.regs = (
            (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2)
            if self.a64
            else (m.ARGS[:3] if isinstance(m, WindowsMachine) else (DI, SI, DX))
        )
        self.g, self.queue, self.turn, self.arc, self.buf = (
            m.alloc(n) for n in (296, 88, 56, 128, 144)
        )
        self.table = self.arc + (32 if self.mac else 24)
        self.locks = {}
        self.stats = Counter()
        self.stores = set()
        self.arm_writes = {}
        self.calls = {2: set(), 4: set()}
        m.wr(self.g, bytes(296))
        m.wr(self.g + 72, q(0, 4, 0))
        m.wr(self.g + 216, q(self.queue))
        m.wr(self.g + 288, b"\1")
        m.wr(self.turn, q(1, 1, 0, self.turn, self.queue, 0, self.arc))
        m.wr(self.arc, q(1, 1, 0, 0))
        for name, pc in zip(
            ("push", "get", "turn", "data", "free"), sites, strict=True
        ):
            m.uc.hook_add(UC_HOOK_CODE, self.at, name, begin=pc, end=pc)
        for name, addr, width in (
            ("state", self.g + 288, 1),
            ("pending", self.g + 72, 24),
            ("release", self.turn + 16, 8),
            ("drop", self.turn, 8),
        ):
            m.uc.hook_add(
                UC_HOOK_MEM_WRITE, self.write, name, begin=addr, end=addr + width - 1
            )
        if self.mac:
            mac_imports(m, mutexes=self.locks)
        if isinstance(m, WindowsMachine):
            m.memory_imports()
        m.uc.ctl_flush_tb()

    def locked(self):
        val = self.m.rq(self.arc + 16)
        if self.mac:
            if not self.locks:
                check(val == 0)
                return False
            check(list(self.locks) == [val], self.locks)
            return self.locks[val]
        check(val in (0, 1), val)
        return bool(val)

    def loan(self, reading, held):
        m = self.m
        check(m.rq(self.turn + 16) == self.prior + reading, "borrow")
        check(m.rq(self.turn) == 1 + held, "strong")

    def record_write(self, name):
        self.writes.append(name)
        if self.a64 and not self.mac:
            pc = self.m.uc.reg_read(arm.UC_ARM64_REG_PC)
            self.arm_writes.setdefault(name, set()).add(pc)

    def write(self, u, access, addr, width, value, name):
        if name == "state":
            check(value == self.phase and width == 1)
        elif name == "pending":
            self.loan(int("release" not in self.trace), 1)
            check(not self.locked(), "mutex on replacement")
            check(width in (8, 16) and (addr - self.g - 72) % 8 == 0)
            for i in range(0, width, 8):
                self.record_write(("cap", "ptr", "len")[(addr - self.g - 72 + i) // 8])
            return
        elif name == "release":
            if value == self.prior + 1:
                name = "borrow"
            else:
                check(value == self.prior)
                self.loan(1, 1)
                self.record_write("release")
        else:
            self.result()
            check(value == 1)
            self.loan(0, 1)
        self.trace.append(name)

    def at(self, u, pc, size, name):
        m = self.m
        x, y, z = [u.reg_read(r) for r in self.regs]
        if name == "free" and x != self.oldptr:
            return
        self.trace.append(name)
        check(m.rd(self.g + 288, 1) == bytes([self.phase]))
        check(m.rd(self.g + 72, 24) == self.old, "early replacement")
        check(self.locked() == (name == "data"), (name, "lock"))
        if name == "push":
            self.loan(0, 0)
            check(x == self.queue + 24 and m.rq(self.queue + 16) == MAX)
            check(m.rq(y) == THIRTY and m.rd(y + 8, 1) == bytes([self.phase]))
            check(m.rq(self.queue + 48) == 1)
            return
        self.queued()
        if name == "get":
            self.loan(0, 0)
            check(x == self.g + 224)
            m.wr(self.turn, q(2))
            if self.a64:
                ret = u.reg_read(arm.UC_ARM64_REG_LR)
                u.reg_write(self.regs[0], self.turn)
                u.reg_write(arm.UC_ARM64_REG_PC, ret)
            else:
                sp = u.reg_read(SP)
                ret = m.rq(sp)
                u.reg_write(SP, sp + 8)
                u.reg_write(AX, self.turn)
                u.reg_write(IP, ret)
            self.calls[self.phase].add(ret)
            return
        self.loan(1, 1)
        if name == "free":
            check((y, z) == (self.cap * 4, 4), (name, self.cap, y, z))
        else:
            address = self.turn + 24 if name == "turn" else self.table
            check((x if self.a64 else y) == address, name)

    def queued(self):
        m = self.m
        check(m.rd(self.queue + 16, 40) == q(0, 2, self.buf, 1, 2), "FIFO")
        check(m.rd(self.buf + 72, 72) == OLD, "overwrote prior event")
        check(m.rd(self.buf, 9) == q(THIRTY) + bytes([self.phase]), "GameStateInfo")

    def result(self):
        m = self.m
        cap, ptr, length = unpack("<3Q", m.rd(self.g + 72, 24))
        wanted, ids = self.expected
        check((cap, length) == (wanted, len(ids)), ("shape", cap, length, wanted, ids))
        if cap:
            check(ptr != self.oldptr, "old storage reused")
        if ids:
            check(m.rd(ptr, 4 * length) == pack(f"<{length}I", *ids), ("soldiers", ids))

    def run(self, linux, row, inputs, flag):
        m = self.m
        data = self.table
        order, current, roster = inputs
        m.wr(data, vector(m, order) + q(current, 0))
        entries = {
            pid: pack("<II", pid, 0) + vector(m, ids) + q(i)
            for pid, (ids, i) in roster.items()
        }
        seed_map(linux, m, data + 40, 40, entries)
        keys = [
            unpack("<I", m.rd(p, 4))[0] for p in LinuxOracle.buckets(m, data + 40, 40)
        ]
        check(
            row["state"]
            == dict(
                order=order, current=current, entries=[[k, *roster[k]] for k in keys]
            )
        )
        m.wr(self.g + 284, bytes([flag]))
        for i, phase in enumerate((2, 2, 4, 4, 3)):
            self.phase = phase
            self.prior = i & 1
            previous = m.rd(self.g + 288, 1)[0]
            check((previous == phase) == (i in (1, 3)))
            m.wr(self.turn + 16, q(self.prior))
            mode = (i ^ flag) & 1
            m.wr(data + 88, q(mode))
            before = m.rd(data, 96)
            if i == 2:
                m.wr(self.g + 88, q(0))
            self.old = m.rd(self.g + 72, 24)
            self.cap, self.oldptr, count = unpack("<3Q", self.old)
            self.trace = []
            self.writes = []
            self.expected = row["results"][mode]["soldiers"]
            m.wr(self.buf, b"\xcc" * 72 + OLD)
            m.wr(self.queue, q(2, 1, 0, 2, self.buf, 1, 1, 0, 8, 0, 0))
            if isinstance(m, A64):
                AndroidOracle.invoke(m, self.state, self.g, phase)
            else:
                m.invoke(self.state, self.g, phase)
            self.loan(0, 0)
            check(not self.locked())
            check(m.rd(data, 96) == before)
            self.queued()
            expected = ["state", "push"]
            if phase != 3:
                expected += ["get", "borrow", "turn", "data"]
                if self.cap:
                    expected.append("free")
                    self.stats["old_free"] += 1
                    self.stats["empty_free"] += int(count == 0)
                expected += ["release", "drop"]
                check(
                    sorted(self.writes) == ["cap", "len", "ptr", "release"], self.writes
                )
                self.stores.add(tuple(self.writes))
                self.result()
                self.stats["empty_output"] += int(not self.expected[1])
                self.stats["repeat"] += int(previous == phase)
            else:
                check(not self.writes and self.old == m.rd(self.g + 72, 24))
            check(self.trace == expected, (self.trace, expected))
            self.stats[phase] += 1


def errors(m):
    if isinstance(m, LinuxOracle):
        return (m.rq(0x9BA6D0), m.rq(0x9BA878))
    if isinstance(m, AndroidOracle):
        return 0x836C70, 0x836CA0
    if isinstance(m, MachMachine):
        return (0x4E2A2C, 0x4E2A5C) if m.arm else (0x5B1B60, 0x5B1B90)
    keys = ("panic_already_borrowed", "panic_already_mutably_borrowed")
    if isinstance(m, WindowsMachine):

        def one(key):
            [p] = [p for p, ns in m.text.items() if any(n.endswith(key) for n in ns)]
            return p

        return [one(k) for k in keys]
    return [m.pick("core::cell::" + k) for k in keys]


class Stop(Exception):
    """Stop prior to panic handling."""


def check_failure(m, state, sites, queue_failure, phase):
    t = Transitions(m, state, sites)
    t.prior, t.phase = (0 if queue_failure else MAX), phase
    m.wr(t.turn + 16, q(t.prior))
    t.trace = []
    t.writes = []
    m.wr(t.buf, b"\xcc" * 72 + OLD)
    m.wr(t.queue, q(2, 1, int(queue_failure), 2, t.buf, 1, 1, 0, 8, 0, 0))
    t.cap = 2
    t.oldptr = m.alloc(8)
    content = bytes(range(8))
    m.wr(t.oldptr, content)
    t.old = q(t.cap, t.oldptr, 2)
    m.wr(t.g + 72, t.old)

    def stop(u, pc, width, index):
        check(index == (not queue_failure))
        a = u.reg_read(t.regs[0])
        b, n, line, col = unpack("<QQII", m.rd(a, 24))
        check(
            0 < n < 1024 and m.rd(b, n).endswith(b"src/graphwar_game_state_manager.rs"),
            (hex(pc), hex(a), hex(b), n),
        )
        raise Stop(line, col)

    for i, p in enumerate(errors(m)):
        m.uc.hook_add(UC_HOOK_CODE, stop, i, begin=p, end=p)
    m.uc.ctl_flush_tb()
    try:
        if isinstance(m, A64):
            AndroidOracle.invoke(m, state, t.g, phase)
        else:
            m.invoke(state, t.g, phase)
    except Stop as e:
        where = e.args
    else:
        raise AssertionError("no borrow conflict")
    check(m.rd(t.g + 288, 1) == bytes([phase]))
    check(m.rd(t.g + 72, 24) == t.old and m.rd(t.oldptr, 8) == content)
    if queue_failure:
        check(t.trace == ["state"])
        check(m.rq(t.queue + 48) == 1 and m.rq(t.queue + 16) == 1)
        check(m.rd(t.buf, 144) == b"\xcc" * 72 + OLD)
        t.loan(0, 0)
    else:
        check(t.trace == ["state", "push", "get"])
        t.queued()
        t.loan(0, 1)
    check(not t.writes and not t.locked())
    return where


def main():
    if not __debug__:
        raise SystemExit("run without -O")
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument(
        "--length-first-arm",
        action="append",
        default=[],
        type=Path,
        metavar="SO",
        help="require a rebuilt Android library to differ by writing length before the pair",
    )
    args = parser.parse_args()
    players = player_elf_machines(args.player, args.length_first_arm)
    if any(players[path] != 183 for path in args.length_first_arm):
        parser.error("--length-first-arm requires a rebuilt Android ARM64 ELF")
    length_first = {str(path) for path in args.length_first_arm}
    linux = LinuxOracle()
    rows = [
        json.loads(line)
        for line in (ROOT / "fixtures/turn_lists_truth.jsonl").read_text().splitlines()
    ]
    check(len(rows) == 28)
    for name, m, state, sites in builds(players):
        t = Transitions(m, state, sites)
        for row, inputs in zip(rows, cases(), strict=True):
            for flag in (0, 1):
                t.run(linux, row, inputs, flag)
        check(len(t.calls[2]) == len(t.calls[4]) == 1)
        check(t.calls[2] != t.calls[4], "merged source branch")
        # Keep the original Android order strict, including for --player.
        if name in length_first:
            fields = "len cap ptr release"
        elif t.mac:
            fields = "cap ptr len release" if t.a64 else "len ptr cap release"
        else:
            fields = "cap ptr release len" if t.a64 else "len cap ptr release"
        check(t.stores == {tuple(fields.split())}, (name, "store order", fields, t.stores))
        if t.a64 and not t.mac:
            # A single vector store accounts for two adjacent hook events.
            sites = t.arm_writes
            check(set(sites) == {"cap", "ptr", "len", "release"}, sites)
            check(sites["cap"] == sites["ptr"] and all(len(s) == 1 for s in sites.values()), sites)
            check(len(set.union(*sites.values())) == 3, sites)
            print("ARM64 stores", {k: hex(next(iter(v))) for k, v in sites.items()})
            if name in length_first:
                print("DISTINCT Android order: length first", name)
        check(
            t.stats
            == {
                2: 112,
                4: 112,
                3: 56,
                "empty_output": 84,
                "repeat": 112,
                "old_free": 140,
                "empty_free": 35,
            },
            t.stats,
        )
        print(
            name,
            hex(state),
            "lookup return sites",
            [hex(next(iter(v))) for v in t.calls.values()],
            dict(t.stats),
            fields,
            flush=True,
        )
        del t, m
        gc.collect()
    found = {}
    for queue in (True, False):
        for phase in (2, 4):
            for name, m, state, sites in builds(players):
                where = check_failure(m, state, sites, queue, phase)
                found.setdefault(name, []).append(where)
                del m
                gc.collect()
    check(len(found) == 5 + len(players))
    for name, seq in found.items():
        check(
            len(seq) == 4
            and seq[0] == seq[1]
            and len(set(seq)) == 3
            and seq[2][0] < seq[3][0],
            (name, seq),
        )
        if name not in {str(p) for p in players}:
            check(seq == [(256, 26)] * 2 + [(224, 54), (231, 54)], (name, seq))
        print(name, "queue/turn conflicts in states 2,4:", seq)


if __name__ == "__main__":
    main()
