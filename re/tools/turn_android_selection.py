#!/usr/bin/env python3
"""Inspect simultaneous turn selection, removal order and deadline math on ARM64.

Supply only the three weak lookups, imports and synthetic state. Run the real
life query, growth, removal and queue operations. The key replacement is only
a marker in a private emulation, not a possible concurrent change in the game.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from itertools import product

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.arm64_const import (
    UC_ARM64_REG_X0 as X,
    UC_ARM64_REG_PC as PC,
    UC_ARM64_REG_X30 as LR,
    UC_ARM64_REG_W0 as W,
)
from crossarch_emu import A64
from module_container_oracle import AndroidOracle, targets
from linux_history_names import ANDROID, pinned
from linux_oracle import LinuxOracle
from entity_setup_platforms import buckets
from manager_callbacks import seed_map
from player_machine import player_elf_machines
from turn_timer_edges import DURATIONS
from turn_timer_inbound import header
from turn_init_android_player import symbols

MODULES = ("GraphwarLifeManager", "GraphwarTickHandler", "GraphwarModeManager")
OLD, NEW, SOLDIER = 101, 203, 1010
MASK = (1 << 32) - 1
BORROW = (1 << 64) - 1


def q43(pid, sid):
    return pack("<QII", (1 << 63) + 43, pid, sid)


def role(target, symbols, lookups):
    if target in lookups:
        return MODULES[lookups.index(target)]
    names = [s.replace(">::", "::") for s, _ in symbols[target]]
    if any("drop_in_place" in s and "::GraphwarTurnData" in s for s in names):
        return "guard_error" if any("::PoisonError" in s for s in names) else "guard"
    for token in (
        "GraphwarLifeManager::get_alive",
        "GraphwarEventQueue::add_event",
        "::hash_one",
        "::remove_entry",
        "::grow_one",
        "::drop_slow",
    ):
        if any(token in s for s in names):
            return token
    [name] = names
    return name


def normalized(m, ops, names, lookups):
    """Keep every branch inside the function. Also compare callee roles and alias groups."""
    out = bytearray()
    calls, refs = {}, {}
    groups = {}
    locations = []

    def group(address):
        return groups.setdefault(address, len(groups))

    for j, inst in enumerate(ops):
        value = int.from_bytes(inst.bytes, "little")
        if inst.mnemonic == "bl":
            target = int(inst.op_str[1:], 16)
            calls[4 * j] = role(target, names, lookups), group(target)
            value &= 0xFC000000
        if inst.mnemonic == "adrp":
            page, imm = inst.op_str.split(", ")
            nxt = ops[j + 1]
            assert nxt.mnemonic == "add"
            dest, src, low = nxt.op_str.split(", ")
            assert dest == src == page and low.startswith("#")
            address = int(imm[1:], 16) + int(low[1:], 0)
            assert int.from_bytes(nxt.bytes, "little") & 0xFFC00000 == 0x91000000
            refs[4 * j] = group(address)
            file, n, line, col = unpack("<QQII", m.rd(address, 24))
            if (
                n == len(b"src/graphwar_turn_manager.rs")
                and m.rd(file, n) == b"src/graphwar_turn_manager.rs"
            ):
                locations.append((4 * j, line, col))
            value &= 0x9F00001F
        if j and ops[j - 1].mnemonic == "adrp":
            value &= ~(4095 << 10)
        out.extend(value.to_bytes(4, "little"))
    assert len(groups) == 42
    assert len(out) == 2604 and len(calls) == 56 and len(refs) == 24
    print(
        "normalized",
        len(out),
        sha256(out).hexdigest(),
        "BL",
        len(calls),
        "ADRP+ADD",
        len(refs),
        "distinct",
        len(groups),
    )
    print("locations", locations)
    assert len({(line, col) for _, line, col in locations}) == len(locations) == 15
    return bytes(out), calls, refs, [off for off, _, _ in locations]


class Conflict(Exception):
    pass


class Probe:
    def __init__(self, linux, path, full):
        self.linux = linux
        self.original = path == ANDROID
        if self.original:
            pinned(path)
        self.m = m = AndroidOracle() if self.original else A64(path)
        names = symbols(path)

        def pick(name):
            [(p, n)] = [
                (p, n)
                for p, fs in names.items()
                for s, n in fs
                if s.replace(">::", "::").endswith("::" + name)
            ]
            return p, n

        self.entry, n = pick("GraphwarTurnManager::next_turn")
        self.end = self.entry + n
        life, _ = pick("GraphwarLifeManager::get_alive")
        queue, _ = pick("GraphwarEventQueue::add_event")
        busy, _ = pick("cell::panic_already_borrowed")
        if self.original:
            assert (self.entry, n, life, queue, busy) == (
                0x49B3E8,
                2604,
                0x4979A8,
                0x3D7A40,
                0x836C70,
            )
            getters = {key: wk for key, _, _, _, wk in targets("arm64")}
            lookup = [getters[k] for k in MODULES]
        else:
            lookup = []
            for key in MODULES:
                [address] = [
                    p
                    for p, fs in names.items()
                    for s, n in fs
                    if "::get_module_wk::<" in s and s.endswith("::" + key + ">")
                ]
                lookup.append(address)
        ops = list(
            Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(m.rd(self.entry, n), self.entry)
        )
        assert len(ops) * 4 == n
        if full:
            assert n == 2604, ("next_turn size", n)
        self.normal = normalized(m, ops, names, lookup) if full else None
        refs = [int(i.op_str[1:], 16) for i in ops if i.mnemonic == "bl"]
        assert refs.count(life) == 2 and refs.count(queue) == 4
        assert [p for p in refs if p in lookup] == lookup
        [grow] = [
            p
            for p in refs
            if any(s.endswith("::grow_one") for s, n in names.get(p, ()))
        ]
        self.adds = {
            i.address: i.op_str
            for i in ops
            if i.mnemonic == "add" and i.op_str.startswith("w")
        }
        self.getters = dict(zip(lookup, ("life", "tick", "cfg"), strict=True))
        (
            self.turn,
            self.arc,
            self.q,
            self.life,
            self.inner,
            self.tick,
            self.cfg,
            self.buf,
        ) = [m.alloc(k) for k in (56, 120, 88, 136, 120, 104, 96, 72 * 4)]
        m.wr(self.turn, pack("<7Q", 8, 1, BORROW, self.turn, self.q, 0, self.arc))
        m.wq(self.life + 40, self.inner)

        def hook(p, fn):
            m.uc.hook_add(UC_HOOK_CODE, fn, begin=p, end=p)

        for p in self.getters:
            hook(p, self.lookup)
        for p in self.adds:
            hook(p, self.math)
        hook(life, self.life_call)
        hook(queue, self.enqueue)
        hook(busy, self.conflict)
        hook(grow, self.grow)
        m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.memory)
        m.uc.ctl_flush_tb()
        print(
            ("original" if self.original else "candidate"),
            sha256(m.data).hexdigest(),
            hex(self.entry),
            n,
            "adds",
            [(hex(p), operands) for p, operands in self.adds.items()],
        )

    def note(self, name, pc, number):
        self.trace.append((name, pc, number))

    def lookup(self, u, p, *_):
        obj = getattr(self, self.getters[p])
        assert (
            u.reg_read(X) == self.turn + 40
            and self.m.rq(obj) == 8
            and self.m.rq(self.arc + 16) == 0
        )
        self.lookups.append(self.getters[p])
        self.m.wq(obj, 9)
        u.reg_write(X, obj)
        u.reg_write(PC, u.reg_read(LR))

    def life_call(self, u, *_):
        assert u.reg_read(X) == self.life + 24 and self.m.rq(self.life + 16) == 1
        assert u.reg_read(W + 1) == SOLDIER
        self.note("life", u.reg_read(LR) - 4, SOLDIER)
        if self.swap:
            self.m.wr(self.key, pack("<I", NEW))

    def grow(self, u, *_):
        assert self.pending is None
        self.pending = u.reg_read(X)
        assert self.m.rq(self.pending) == self.m.rq(self.pending + 16) == 0
        self.note("grow", u.reg_read(LR) - 4, 0)

    def memory(self, u, kind, p, n, value, _):
        pc = u.reg_read(PC)
        if not self.entry <= pc < self.end:
            return
        if kind == UC_MEM_READ:
            if p <= self.key < p + n:
                self.note("key", pc, unpack("<I", self.m.rd(self.key, 4))[0])
            if p == self.q + 16 and self.m.rq(p) != BORROW:
                self.note("test", pc, self.m.rq(p))
            return
        if p == self.q + 16 and (value & BORROW) == BORROW:
            self.note("borrow", pc, 0)
        if self.pending is not None:
            if p == self.m.rq(self.pending + 8):
                assert n == 4
                self.note("save", pc, value & MASK)
            elif p == self.pending + 16:
                self.note("len", pc, value)

    def enqueue(self, u, *_):
        m = self.m
        assert (
            u.reg_read(X) == self.q + 24
            and m.rq(self.q + 16) == BORROW
            and m.rq(self.arc + 16) == 1
        )
        slot = u.reg_read(X + 1)
        tag = m.rq(slot) - (1 << 63)
        assert tag in (43, 49)
        self.note("queue", u.reg_read(LR) - 4, tag)
        self.events.append(m.rd(slot, 16 if tag == 43 else 13))
        if tag == 43:
            assert m.rq(self.life + 16) == int(self.alive)
            if self.swap:
                m.wr(self.key, pack("<I", OLD))

    def conflict(self, u, *_):
        p = u.reg_read(X)
        file, n, line, col = unpack("<QQII", self.m.rd(p, 24))
        assert self.m.rd(file, n) == b"src/graphwar_turn_manager.rs"
        self.note("conflict", u.reg_read(LR) - 4, (line, col))
        raise Conflict

    def math(self, u, p, *_):
        _, a, b = self.adds[p].split(", ")

        def reg(x):
            return u.reg_read(W + int(x[1:]))

        vals = [reg(a), int(b[1:], 0) if b[0] == "#" else reg(b)]
        assert sorted(vals) == sorted([self.now, DURATIONS[self.mode]])
        self.note("add", p, "imm" if b.startswith("#") else "reg")

    def run(self, alive, mode=0, now=17, swap=False, busy=False):
        m = self.m
        self.alive, self.swap, self.mode, self.now = alive, swap, mode, now
        self.pending = None
        self.trace = []
        self.lookups = []
        self.events = []
        for rc in (self.life, self.inner, self.tick, self.cfg):
            m.wr(rc, pack("<QQQ", 8, 1, 0))
        m.wr(self.tick + 88, pack("<I", now))
        m.wr(self.cfg + 48, bytes([mode]))
        m.wr(self.q, pack("<11Q", 8, 1, int(busy), 4, self.buf, 3, 0, 0, 8, 0, 0))
        m.wr(self.buf, b"\x55" * 288)
        rot = m.alloc(4)
        m.wr(rot, pack("<I", OLD))
        m.wr(self.arc, pack("<7QII", 8, 1, 0, 1, rot, 1, 0, 1, 0xCAFEBABE))
        m.wr(self.arc + 112, b"\x01")
        ids = m.alloc(4)
        m.wr(ids, pack("<I", SOLDIER))
        seed_map(
            self.linux, m, self.arc + 64, 40, {OLD: pack("<II4Q", OLD, 0, 1, ids, 1, 0)}
        )
        seed_map(
            self.linux,
            m,
            self.inner + 24,
            8,
            {SOLDIER: pack("<IB3x", SOLDIER, int(alive))},
        )
        self.key = buckets(m, self.arc + 64, 40)[OLD]
        try:
            m.call(self.entry, [self.turn + 24], max_steps=200000)
        except Conflict:
            assert busy and not self.events and self.lookups == ["life"]
            assert (
                m.rq(self.q + 16) == 1
                and m.rq(self.arc + 16) == 1
                and m.rq(self.life + 16) == int(alive)
            )
        else:
            assert not busy and self.lookups == ["life", "tick", "cfg"]
            assert m.rq(self.q + 48) == len(self.events) == 2
            assert all(
                m.rq(obj) == 8 and m.rq(obj + 16) == 0
                for obj in [self.life, self.q, self.tick, self.cfg, self.arc]
            )
            assert [m.rd(self.buf + 3 * 72, 16), m.rd(self.buf, 13)] == self.events
            dur = DURATIONS[mode]
            result = ((now + dur) & MASK) if dur else 0
            assert self.events[-1] == header(result, mode)
            assert m.rd(self.arc + 56, 8) == pack(
                "<II", int(bool(dur)), result if dur else 0xCAFEBABE
            )
        return list(self.trace)


def signature(alive, early, busy, swap, mode):
    pid = NEW if swap and not early else OLD
    key = ("key", pid)
    trace = ([key] if early else []) + [("life", SOLDIER)]
    if not alive:
        if not early:
            trace.append(key)
        trace.extend([("grow", 0), ("save", pid), ("len", 1)])
    trace.append(("test", int(busy)))
    if busy:
        return trace
    trace.append(("borrow", 0))
    if alive and not early:
        trace.append(key)
    trace.append(("queue", 43))
    if mode < 5:
        trace.append(("add", "reg" if mode >= 2 or early else "imm"))
    return trace + [("test", 0), ("borrow", 0), ("queue", 49)]


def validate(probe, early, actual, busy=False):
    want = signature(probe.alive, early, busy, probe.swap, probe.mode)
    items = [(k, v) for k, p, v in actual]
    if busy:
        assert items[-1][0] == "conflict"
        items = items[:-1]
    else:
        marker = probe.swap and not early
        assert probe.events[0] == q43(
            NEW if marker else OLD, SOLDIER if probe.alive else 0
        )
        remaining = buckets(probe.m, probe.arc + 64, 40)
        assert list(remaining) == ([OLD] if probe.alive or marker else [])
    assert items == want, (want, items)


def wrong(fn, *args):
    try:
        fn(*args)
    except AssertionError:
        return
    raise AssertionError("negative case accepted")


def exercise(linux, path, early, negative, full=False):
    probe = Probe(linux, path, full)
    rows = []
    adds = {}
    for alive, mode, now in product((True, False), range(6), (0, MASK - 17, MASK)):
        timeline = probe.run(alive, mode=mode, now=now)
        validate(probe, early, timeline)
        rows.append(tuple(probe.events))
        for k, p, v in timeline:
            if k == "add":
                assert adds.setdefault(mode, p) == p
        if mode == now == 0:
            print("alive", alive, [(k, hex(p)) for k, p, v in timeline])
            if negative:
                wrong(validate, probe, not early, timeline)
                for k in (
                    ("key", "borrow", "queue", "add")
                    if alive
                    else ("key", "save", "len", "add")
                ):
                    wrong(validate, probe, early, [op for op in timeline if op[0] != k])
    assert list(adds) == list(range(5))
    assert (
        (len(set(adds.values())) == 1)
        if early
        else (len(set(adds.values())) == 3 and adds[2] == adds[3] == adds[4])
    )
    if probe.original:
        assert list(adds.values()) == [0x49B968, 0x49B944, 0x49B9A0, 0x49B9A0, 0x49B9A0]
    print("addition sites", list(map(hex, adds.values())))
    conflicts = []
    for alive in (True, False):
        timeline = probe.run(alive, swap=True)
        validate(probe, early, timeline)
        print(
            "marker",
            alive,
            "pid",
            unpack("<I", probe.events[0][8:12])[0],
            "remaining",
            list(buckets(probe.m, probe.arc + 64, 40)),
        )
        if negative:
            wrong(validate, probe, not early, timeline)
        timeline = probe.run(alive, busy=True)
        validate(probe, early, timeline, busy=True)
        conflicts.append(timeline[-1][-1])
        print("busy", alive, [(k, hex(p), v) for k, p, v in timeline])
        if negative:
            wrong(validate, probe, not early, timeline, True)
    if probe.original:
        assert conflicts == [(287, 50), (294, 46)]
    assert (conflicts[0] == conflicts[1]) == early
    print(
        "steady",
        len(rows),
        "markers 2 conflicts 2 altered traces",
        14 if negative else 0,
    )
    return rows, probe.normal


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    ap.add_argument(
        "--full",
        action="append",
        type=Path,
        default=[],
        help="require the matching player build with the same 2604-byte normalized range",
    )
    ap.add_argument("--player", action="append", type=Path, default=[])
    ap.add_argument("--previous", action="append", type=Path, default=[])
    args = ap.parse_args()
    if not __debug__:
        ap.error("checks require assertions")
    assert all(
        arch == 183
        for arch in player_elf_machines(args.previous, args.player, args.full).values()
    )
    linux = LinuxOracle()
    ref, body = exercise(linux, ANDROID, False, args.negative, True)
    assert body
    for early, paths in ((True, args.previous), (False, args.player + args.full)):
        for p in paths:
            gc.collect()
            rows, code = exercise(linux, p, early, args.negative, p in args.full)
            assert rows == ref
            if p in args.full:
                assert code == body
    print(
        "PASS Android 2.0.60, previous",
        len(args.previous),
        "players",
        len(args.player) + len(args.full),
        "full",
        len(args.full),
    )


if __name__ == "__main__":
    main()
