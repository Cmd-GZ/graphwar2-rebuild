#!/usr/bin/env python3
"""Trace next_turn timer inputs, handles, guard and the independent deadline setter.

Run the x64 Linux/Windows originals and corresponding GNU players. Supply three weak
lookups and an empty roster. The event queue is real, preallocated and unpumped.
Markers and busy paths are synthetic. Stop at error helpers before unwinding.
"""

import argparse
import gc
from hashlib import sha256
from itertools import product
from pathlib import Path
from struct import iter_unpack, pack, unpack
import subprocess

from capstone import CS_OP_IMM, CS_OP_REG
from linux_history_contracts import CS
from linux_oracle import LinuxOracle
from player_machine import Machine, player_elf_machines
from turn_timer_edges import DURATIONS
from turn_timer_inbound import EXCLUSIVE, WORD, flags, header
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn import x86_const as x86
from unicorn.x86_const import (
    UC_X86_REG_R8 as R8,
    UC_X86_REG_RDI as DI,
    UC_X86_REG_RSI as SI,
    UC_X86_REG_RSP as SP,
)
from windows_machine import WindowsMachine
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256, load_dll

OLD = 0xDEADC0DE
OTHER = 0x332211
LIMIT = (1 << 63) - 1
FAILURES = (
    "missing-tick",
    "busy-tick",
    "missing-mode",
    "busy-mode",
    "poison",
    "busy-queue",
)
FAULTS = ("missing", "busy", "poison", "occupied")
FAIL_NAMES = (
    "core::option::unwrap_failed",
    "core::cell::panic_already_mutably_borrowed",
    "core::result::unwrap_failed",
    "core::cell::panic_already_borrowed",
)
ORIGINS = [
    (344, 105),
    (345, 41),
    (347, 105),
    (350, 38),
    (351, 41),
    (362, 26),
    (366, 41),
    (374, 26),
]


class Halt(Exception):
    pass


class PE(WindowsMachine):
    def __init__(self, path):
        self.path = path
        super().__init__()
        assert self.pe.data == path.read_bytes()
        assert (self.pe.sha256 == ORIGINAL_SHA256) == (path == DEFAULT_DLL)
        self.symbols = {}
        listing = subprocess.check_output(
            ["nm", "-C", "--defined-only", path], text=True
        )
        for line in listing.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[1] in ("t", "T"):
                self.symbols[int(parts[0], 16)] = parts[2]

    def specimen(self):
        return load_dll(self.path, expect_sha=self.path == DEFAULT_DLL)

    def find(self, suffix):
        [a] = [a for a, label in self.symbols.items() if label.endswith(suffix)]
        return a


def entries(m):
    if isinstance(m, LinuxOracle):
        assert m.rq(0x9BAC98) == 0x3C2530 and m.rq(0x9BAC80) == 0x3D3530
        lookup = [0x46D6A0, 0x46D040, 0x46E140]
        fail = [m.rq(slot) for slot in (0x9BA870, 0x9BA878, 0x9BA678, 0x9BA6D0)]
        assert fail == [0x925410, 0x925320, 0x925430, 0x9252F0]
        return 0x463DA0, 0xC36, 0x463170, 0x3D3530, lookup, fail
    if isinstance(m, Machine):
        entry = m.pick("::GraphwarTurnManager>::next_turn")
        span = min(pc for pc, _ in m.symbols if pc > entry) - entry
        lookup = []
        for name in (
            "GraphwarLifeManager",
            "GraphwarTickHandler",
            "GraphwarModeManager",
        ):
            [pc] = [
                p
                for p, label in m.symbols
                if "::get_module_wk::<" in label and label.endswith("::" + name + ">")
            ]
            lookup.append(pc)
        fail = [m.one(s) for s in FAIL_NAMES]
        return (
            entry,
            span,
            m.pick("::GraphwarTurnManager>::set_end_of_turn_tick"),
            m.pick("::GraphwarEventQueue>::add_event"),
            lookup,
            fail,
        )
    entry = m.find("::GraphwarTurnManager::next_turn")
    [n] = [
        b - a
        for a, b, _ in iter_unpack("<III", m.pe.read(*m.pe.data_dirs[3]))
        if m.pe.image_base + a == entry
    ]
    lookup = [
        ins.operands[0].imm
        for ins in CS.disasm(m.rd(entry, n), entry)
        if ins.mnemonic == "call"
        and ins.operands[0].type == CS_OP_IMM
        and m.symbols[ins.operands[0].imm].endswith(
            "::GraphwarModuleContainer::get_module_wk"
        )
    ]
    assert len(set(lookup)) == len(lookup) == 3
    fail = [m.find(s) for s in FAIL_NAMES]
    return (
        entry,
        n,
        m.find("::GraphwarTurnManager::set_end_of_turn_tick"),
        m.find("::GraphwarEventQueue::add_event"),
        lookup,
        fail,
    )


def register(ins, index):
    op = ins.operands[index]
    assert op.type == CS_OP_REG and op.size == 4
    return getattr(x86, "UC_X86_REG_" + ins.reg_name(op.reg).upper())


class Probe:
    def __init__(self, path, form):
        self.linux = path is None or path.suffix == ".so"
        self.m = m = (
            LinuxOracle()
            if path is None
            else (Machine(path) if self.linux else PE(path))
        )
        self.a, self.b = (DI, SI) if self.linux else m.ARGS[:2]
        self.locksize = 4 if self.linux else 1
        self.next, span, self.setter, publish, lookup, fail = entries(m)
        self.form = form

        (
            self.turn,
            self.arc,
            self.q,
            self.slot,
            self.life,
            self.tick,
            self.mode,
            self.empty,
        ) = (m.alloc(n) for n in (56, 120, 88, 72, 136, 104, 96, 16))
        m.wr(self.empty, b"\xff" * 16)
        m.wr(self.turn, pack("<7Q", 8, 1, EXCLUSIVE, self.turn, self.q, 0, self.arc))
        for name, pc in zip(("life", "tick", "mode"), lookup, strict=True):
            m.uc.hook_add(UC_HOOK_CODE, self.resolve, user_data=name, begin=pc, end=pc)
        for fault, pc in zip(FAULTS, fail, strict=True):
            m.uc.hook_add(UC_HOOK_CODE, self.fail, user_data=fault, begin=pc, end=pc)
        m.uc.hook_add(UC_HOOK_CODE, self.publish, begin=publish, end=publish)
        # Track the active case rather than just finding constants in cold code.
        self.arms = {}
        ops = {i.address: i for i in CS.disasm(m.rd(self.next, span), self.next)}
        for ins in ops.values():
            if ins.mnemonic not in ("add", "mov") or ins.operands[-1].type != CS_OP_IMM:
                continue
            dt = ins.operands[-1].imm
            if dt in DURATIONS:
                assert dt not in self.arms and ins.mnemonic == form, (
                    hex(ins.address),
                    ins.mnemonic,
                    dt,
                    form,
                )
                self.arms[dt] = ins.address
                m.uc.hook_add(
                    UC_HOOK_CODE,
                    self.arm,
                    user_data=(dt, register(ins, 0)),
                    begin=ins.address,
                    end=ins.address,
                )
        assert set(self.arms) == set(DURATIONS[:-1])
        last = ops[max(self.arms.values())]
        if form == "mov":
            finish = ops[last.address + last.size]
            assert finish.mnemonic == "add"
            regs = (register(finish, 0), register(finish, 1))
            assert all(register(ops[pc], 0) == regs[0] for pc in self.arms.values())
            m.uc.hook_add(
                UC_HOOK_CODE,
                self.sum,
                user_data=regs,
                begin=finish.address,
                end=finish.address,
            )
            last = finish
        first = min(self.arms.values())
        self.block = m.rd(first, last.address + last.size - first)
        for p, n, read in (
            (self.arc + 16, self.locksize, False),
            (self.arc + 56, 8, True),
            (self.tick + 88, 4, True),
            (self.mode + 48, 1, True),
            (self.q + 16, 8, False),
            (self.life, 8, False),
            (self.tick, 8, False),
            (self.mode, 8, False),
            (self.tick + 16, 8, True),
            (self.mode + 16, 8, True),
        ):
            m.uc.hook_add(
                UC_HOOK_MEM_WRITE | (UC_HOOK_MEM_READ if read else 0),
                self.watch,
                begin=p,
                end=p + n - 1,
            )
        m.uc.ctl_flush_tb()
        print(
            path.name if path else "linux",
            hex(self.next),
            hex(self.setter),
            form,
            " ".join(hex(self.arms[d]) for d in DURATIONS[:-1]),
        )

    def resolve(self, u, pc, n, name):
        result = self.lookup(name, u.reg_read(self.a))
        sp = u.reg_read(SP)
        u.reg_write(x86.UC_X86_REG_RAX, result)
        u.reg_write(SP, sp + 8)
        u.reg_write(x86.UC_X86_REG_RIP, self.m.rq(sp))

    def lookup(self, name, receiver):
        m = self.m
        assert receiver == self.turn + 40 and m.rq(self.arc + 16) == 0
        self.trace.append(name)
        if self.stop == "missing-" + name:
            return 0
        addr = getattr(self, name)
        assert m.rq(addr) == 8
        m.wr(addr, pack("<Q", 9))
        if name == "mode":
            if self.mark == "inputs":
                m.wr(self.tick + 88, pack("<I", self.now ^ WORD))
            if self.stop == "poison":
                m.wr(self.arc + 16 + self.locksize, b"\1")
        return addr

    def arm(self, u, pc, size, data):
        dt, reg = data
        if self.form == "add":
            assert u.reg_read(reg) == self.now
            self.sums += 1
        assert self.m.rq(self.arc + 16) == 1
        self.trace.append(("case", dt))

    def sum(self, u, pc, size, regs):
        assert self.trace[-1] == ("case", DURATIONS[self.clock])
        assert [u.reg_read(r) for r in regs] == [DURATIONS[self.clock], self.now]
        self.sums += 1

    def fail(self, u, pc, size, fault):
        m = self.m
        loc = u.reg_read(self.a)
        if fault == "poison":
            loc = u.reg_read(R8) if self.linux else m.rq(u.reg_read(SP) + 40)
        file, n, line, col = unpack("<QQII", m.rd(loc, 24))
        assert (
            n == len(b"src/graphwar_turn_manager.rs")
            and m.rd(file, n) == b"src/graphwar_turn_manager.rs"
        )
        self.trace.append(fault)
        raise Halt(line, col)

    def publish(self, u, *_):
        m = self.m
        assert u.reg_read(self.a) == self.q + 24
        assert m.rq(self.arc + 16) == 1 and m.rq(self.q + 16) == EXCLUSIVE
        assert m.rq(self.life) == 8
        for obj in (self.tick, self.mode):
            assert (
                m.rq(obj) == (8 if self.direct else 9) and m.rq(obj + 16) == self.shared
            )
        self.trace.append(m.rd(u.reg_read(self.b), 13))

    def watch(self, u, kind, p, n, value, _):
        m = self.m
        write = kind == UC_MEM_WRITE
        if write:
            value &= (1 << (8 * n)) - 1
        if p == self.arc + 16:
            assert n == self.locksize and value in (0, 1)
            if self.mark == "inputs" and value == 1 and "mode" in self.trace:
                m.wr(self.mode + 48, bytes([(self.clock + 1) % 6]))
            mark = ("lock", value)
        elif p == self.q + 16:
            assert n == 8 and value in (0, EXCLUSIVE) and m.rq(self.arc + 16) == 1
            mark = ("queue", value)
            if value == EXCLUSIVE:
                assert m.rd(self.arc + 56, 8) == flags(*self.pair)
                if self.mark == "deadline":
                    m.wr(self.arc + 56, flags(*self.current))
        elif self.arc + 56 <= p < self.arc + 64:
            assert m.rq(self.arc + 16) == 1 and m.rq(self.q + 16) == (
                int(self.stop == "busy-queue") if write else EXCLUSIVE
            )
            mark = (
                "put" if write else "get",
                p - self.arc,
                n,
                value if write else None,
            )
        elif p in (self.life, self.tick, self.mode):
            assert write and n == 8 and value == 8 and m.rq(self.arc + 16) == 0
            mark = {
                self.life: "drop-life",
                self.tick: "drop-tick",
                self.mode: "drop-mode",
            }[p]
        else:
            assert not write and m.rd(self.arc + 16, self.locksize) == bytes(
                self.locksize
            ), (
                p,
                n,
                write,
                self.trace,
            )
            t = self.tick
            s = self.mode
            mark = {
                (t + 16, 8): "check-tick",
                (s + 16, 8): "check-mode",
                (t + 88, 4): "now",
                (s + 48, 1): "clock",
            }[p, n]
        self.trace.append(mark)

    def run(self, mode, clock, now, *, shared=0, direct=False, stop=None, mark=None):
        m = self.m
        self.trace = []
        self.sums = 0
        self.stop, self.mark, self.direct = stop, mark, direct
        self.clock, self.now, self.shared = clock, now, shared
        for key in ("life", "tick", "mode"):
            val = (
                EXCLUSIVE if stop == "busy-" + key else (0 if key == "life" else shared)
            )
            m.wr(getattr(self, key), pack("<3Q", 8, 1, val))
        m.wr(self.tick + 88, pack("<I", now))
        m.wr(self.mode + 48, bytes([clock]))
        m.wr(
            self.q,
            pack(
                "<11Q", 8, 1, int(stop == "busy-queue"), 1, self.slot, 0, 0, 0, 8, 0, 0
            ),
        )
        m.wr(self.slot, b"\x55" * 72)
        m.wr(
            self.arc,
            pack(
                "<7QII7Q", 8, 1, 0, 0, 4, 0, 0, 1, OLD, self.empty, 0, 0, 0, 0, 0, mode
            ),
        )
        if direct and stop == "poison":
            m.wr(self.arc + 16 + self.locksize, b"\1")
        delta = DURATIONS[clock]
        active = int(delta is not None)
        val = now if direct else (OLD if not active else (now + delta) & WORD)
        self.pair = active, val
        self.current = (1 - active, OTHER) if mark == "deadline" else self.pair
        mode_out = (1 if active else 5) if direct else clock
        packet = header(self.current[1] if self.current[0] else 0, mode_out)
        try:
            if direct:
                m.invoke(self.setter, self.turn + 24, *self.pair)
            else:
                m.invoke(self.next, self.turn + 24)
        except Halt as e:
            assert stop
            location = e.args
        else:
            assert not stop
            location = None
        # The timer follows the separate lock and module release used by rotation.
        expected = (
            []
            if direct
            else [
                "life",
                ("lock", 1),
                ("lock", 0),
                "drop-life",
                "tick",
                "check-tick",
                "now",
                "mode",
                "check-mode",
                "clock",
            ]
        )
        expected.append(("lock", 1))
        if not direct and active:
            expected.append(("case", delta))
        expected.append(("put", 56, 4, active))
        if direct or active:
            expected.append(("put", 60, 4, val))
        if stop:
            # Compare through the failing operation only.
            if stop in ("poison", "busy-queue"):
                cutoff = (1 if direct else 11) if stop == "poison" else len(expected)
                fault = "poison" if stop == "poison" else "occupied"
            else:
                cutoff = [5, 6, 8, 9][FAILURES.index(stop)]
                fault = stop.split("-")[0]
            expected = expected[:cutoff] + [fault]
            assert m.rd(self.arc + 56, 8) == (
                flags(*self.pair) if stop == "busy-queue" else flags(1, OLD)
            )
            assert m.rq(self.q + 48) == 0
        else:
            expected += [("queue", EXCLUSIVE), ("get", 56, 1, None)]
            if self.current[0]:
                expected.append(("get", 60, 4, None))
            expected += [packet, ("queue", 0), ("lock", 0)]
            if not direct:
                expected += ["drop-mode", "drop-tick"]
            assert m.rd(self.arc + 56, 8) == flags(*self.current)
            assert m.rq(self.q + 48) == 1 and m.rd(self.slot, 13) == packet
            for obj in (self.life, self.mode, self.tick, self.q, self.arc):
                assert m.rd(obj, 24) == pack(
                    "<3Q", 8, 1, shared if obj in (self.tick, self.mode) else 0
                )
            if mark == "deadline":
                assert packet != header(val if active else 0, mode_out)
            if mark == "inputs":
                assert m.rd(self.tick + 88, 4) == pack("<I", now ^ WORD)
                assert m.rd(self.mode + 48, 1) == bytes([(clock + 1) % 6])
                if active:
                    assert val != ((now ^ WORD) + delta) & WORD
        assert self.trace == expected, (clock, direct, stop, self.trace, expected)
        assert self.sums == int(("case", delta) in expected)
        return tuple(self.trace), location


def exercise(path, form, negative):
    b = Probe(path, form)
    rows = []
    positions = {}
    for turn, clock in product(range(2), range(6)):
        d = DURATIONS[clock] or 3600
        for now in (0, 57, WORD, WORD - d, WORD + 1 - d, WORD + 2 - d):
            rows.append(b.run(turn, clock, now)[0])
        for shared in (1, LIMIT - 1):
            rows.append(b.run(turn, clock, 57, shared=shared)[0])
    assert len(rows) == 96
    for flag, tick in product((0, 1), (0, 57, WORD)):
        rows.append(b.run(0, 1 if flag else 5, tick, direct=True)[0])
    assert len(rows) == 102
    for direct in (False, True):
        for stop in FAILURES[-2:] if direct else FAILURES:
            for clock in (4, 5):
                trace, loc = b.run(0, clock, 130, direct=direct, stop=stop)
                rows.append(trace)
                assert positions.setdefault((direct, stop), loc) == loc
    sites = list(positions.values())
    assert len(rows) == 118 and len(set(sites)) == len(sites) == 8
    if path in (None, DEFAULT_DLL):
        assert sites == ORIGINS
    if negative:
        for clock in range(6):
            for mark in ("inputs", "deadline"):
                rows.append(b.run(1, clock, 57, mark=mark)[0])
        for flag in (1, 0):
            rows.append(b.run(0, 1 if flag else 5, 57, direct=True, mark="deadline")[0])
        assert len(rows) == 132
    print("sites", " ".join(f"{line}:{c}" for line, c in sites), "rows", len(rows))
    print("arithmetic block", len(b.block), sha256(b.block).hexdigest())
    return rows, b.block


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument(
        "--per-arm",
        type=Path,
        action="append",
        default=[],
        help="x64 .so or .dll with five separate additions",
    )
    p.add_argument(
        "--require-block",
        action="store_true",
        help="also require byte equality of the five finite branches for each --per-arm image",
    )
    p.add_argument(
        "--shared-add",
        type=Path,
        action="append",
        default=[],
        help="x64 .so or .dll with a single addition after loading the duration",
    )
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if args.require_block and not args.per_arm:
        p.error("choose at least one --per-arm image")
    candidates = [(path, "add") for path in args.per_arm] + [
        (path, "mov") for path in args.shared_add
    ]
    assert len({p.resolve() for p, _ in candidates}) == len(candidates)
    elf = [p for p, _ in candidates if p.suffix == ".so"]
    if elf:
        assert set(player_elf_machines(elf).values()) == {62}
    ref, linux = exercise(None, "add", args.negative)
    winref, win = exercise(DEFAULT_DLL, "add", args.negative)
    assert winref == ref
    for path, form in candidates:
        gc.collect()
        rows, block = exercise(path, form, args.negative)
        assert rows == ref
        equal = block == (linux if path.suffix == ".so" else win)
        print("arithmetic bytes equal to same-platform original:", equal)
        if form == "mov":
            assert not equal
        elif args.require_block:
            assert equal, path
    print(
        "PASS 2 originals and",
        len(elf),
        "Linux,",
        len(candidates) - len(elf),
        "Windows players",
    )


if __name__ == "__main__":
    main()
