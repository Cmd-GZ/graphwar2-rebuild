#!/usr/bin/env python3
"""Observe next_turn's temporary removal list and deferred erasure in both x64 ABIs.

Supply synthetic rosters and fixed order, then observe without replacing the
growth, life lookup, event queue or table removal. Windows gets three synthetic
module lookup results, Linux uses installed modules. Stop before panic unwinds.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from capstone import CS_OP_IMM
from capstone.x86_const import X86_REG_RIP
from entity_setup_platforms import buckets
from linux_history_contracts import CS
from linux_history_names import LINUX, WIN60, pinned
from linux_oracle import LinuxOracle
from manager_callbacks import seed_map
from player_machine import CX, DI, DX, IP, SI
from turn_announce_windows import U64, Bench, Busy, Image, event, position
from turn_lifetime_oracle import EmptyClient, fn, turn_room
from turn_removal_oracle import removal_sites
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from version_diff import fde_ranges


def ids(m, values, allocations):
    if not values:
        return (0, 4, 0, 0)
    n = len(values)
    ptr = m.alloc(4 * n)
    allocations[ptr] = 4 * n, 4
    m.wr(ptr, pack(f"<{n}I", *values))
    return (n, ptr, n, n - 1)


def target(m, ins):
    op = ins.operands[0]
    if op.type == CS_OP_IMM:
        return op.imm
    assert op.mem.base == X86_REG_RIP
    return m.rq(ins.address + ins.size + op.mem.disp)


class Trial:
    """Watch just this manager frame. Heap operations run in the shared emulator."""

    def __init__(self, linux, path):
        self.linux = linux
        self.win = path.suffix == ".dll"
        self.ref = path in (WIN60, LINUX)
        if self.win:
            m = Image(path)
            b = self.b = Bench(m, linux)
            self.turn, self.arc, self.life, self.q = (
                b.turn + 24,
                b.arc,
                b.life + 24,
                b.queue,
            )
            self.tick, self.mode = b.tick + 24, b.cfg + 24
            self.entry = b.entry
            self.allocations = b.allocations
            self.args = m.ARGS
            ops = m.ops(b.entry)
            assert sum(op.size for op in ops) == m.pdata[b.entry]
            targets = {
                p: name
                for p, name in m.symbols.items()
                if name.endswith(
                    (
                        "::grow_one",
                        "::remove_entry",
                        "::__rust_dealloc",
                        "::GraphwarEventQueue::add_event",
                        "::GraphwarLifeManager::get_alive",
                    )
                )
            }
            labels = {
                "grow_one": "grow",
                "remove_entry": "erase",
                "__rust_dealloc": "free",
                "add_event": "add",
                "get_alive": "alive",
            }
            roles = {p: labels[name.rsplit("::", 1)[-1]] for p, name in targets.items()}
        else:
            m = EmptyClient(12281) if self.ref else turn_room(path, 12281)
            self.turn, self.life, self.q = m.managers[13], m.managers[11], m.queue
            self.tick, self.mode = m.tick, m.managers[15]
            self.arc = m.rq(self.turn + 24)
            self.entry = fn(m, 0x463DA0, "TurnManager", "next_turn")
            self.allocations = getattr(m, "blocks", {})
            self.args = DI, SI, DX, CX
            [end] = [b for a, b in fde_ranges(path) if a == self.entry]
            ops = list(CS.disasm(m.rd(self.entry, end - self.entry), self.entry))
            assert sum(op.size for op in ops) == end - self.entry
            if self.ref:
                assert m.rq(0x9BAF48) == 0x82FE80 and m.rq(0x9BAC80) == 0x3D3530
                roles = {
                    0x82FE80: "grow",
                    0x486F20: "erase",
                    0x528070: "free",
                    0x3D3530: "add",
                    0x454950: "alive",
                }
                busy = 0x9252F0
            else:
                roles = {
                    p: "grow"
                    for p, name in m.symbols
                    if "RawVec" in name and name.endswith("::grow_one")
                }
                roles.update(
                    {
                        removal_sites(m)[2]: "erase",
                        m.one("__rustc::__rust_dealloc"): "free",
                        m.qadd: "add",
                        fn(m, 0x454950, "LifeManager", "get_alive"): "alive",
                    }
                )
                busy = m.one("core::cell::panic_already_borrowed")
            m.uc.hook_add(UC_HOOK_CODE, self.busy, begin=busy, end=busy)
        self.m = m
        self.span = set(op.address for op in ops)
        self.points = {
            name: set()
            for name in (
                "grow",
                "write",
                "length",
                "acquire",
                "restore",
                "add",
                "read",
                "erase",
                "free",
                "release",
                "key",
                "alive",
            )
        }
        covered = []
        for ins in ops:
            if (
                ins.mnemonic == "call"
                and (role := roles.get(target(m, ins))) is not None
            ):
                m.uc.hook_add(
                    UC_HOOK_CODE, self.call, role, begin=ins.address, end=ins.address
                )
                covered.append(role)
        assert (
            covered.count("grow") == covered.count("erase") == 1
            and covered.count("add") == 4
            and covered.count("alive") == 2
            and covered.count("free") >= 2
        ), covered
        self.buf = m.alloc(64 * 72)
        m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.access)
        m.uc.ctl_flush_tb()

    def busy(self, u, pc, *_):
        self.failed = position(self.m, u.reg_read(DI))
        raise Busy

    def append(self, pc, role, *values):
        self.points[role].add(pc)
        self.rows.append((role, *values))

    def call(self, u, pc, n, role):
        m = self.m
        a, b, c, d = [u.reg_read(r) for r in self.args]
        assert m.rd(self.arc + 16, 1) == b"\x01"
        q = m.rq(self.q + 16)
        if role == "alive":
            assert a == self.life and q in (0, 1)
            self.append(pc, "alive", b & 0xFFFFFFFF)
            if self.mark:
                # Change one synthetic key at the first lookup only. Restore it before queue code.
                assert self.before == [101]
                m.wr(self.keys[101], pack("<I", 203))
                self.restore = True
        elif role == "add":
            assert a == self.q + 24 and q == U64
            if self.restore:
                m.wr(self.keys[101], pack("<I", 101))
                self.restore = False
            ev = event(m, b)
            if ev[0] == 43:
                assert list(buckets(m, self.arc + 64, 40)) == self.before
            self.events.append(ev)
            self.append(pc, "add", *ev)
        elif role == "grow":
            assert q in (0, 1)
            assert self.vector in (None, a)
            self.vector = a
            cap, ptr, n = unpack("<QQQ", m.rd(a, 24))
            assert cap == n == len(self.pushed)
            assert (cap == 0 and ptr == 4) or m.rd(ptr, cap * 4) == pack(
                f"<{cap}I", *self.pushed
            )
            self.append(pc, "grow", n)
        elif role == "erase":
            assert b == self.arc + 64 and q == 0
            pid = unpack("<I", m.rd(d, 4))[0]
            assert pid in buckets(m, b, 40) or (self.mark and pid == 203)
            self.append(pc, "erase", pid)
        elif role == "free":
            assert q == 0 and c == 4
            if a in self.members:
                pid, size = self.members[a]
                assert size == b and pid not in buckets(m, self.arc + 64, 40)
                self.append(pc, "free", pid)
            else:
                assert (
                    self.vector
                    and a == m.rq(self.vector + 8)
                    and b == m.rq(self.vector) * 4
                )
                self.append(pc, "release", b // 4)
                self.vector = None

    def access(self, u, kind, p, n, value, _):
        pc = u.reg_read(IP)
        if pc not in self.span:
            return
        m = self.m
        if kind == UC_MEM_READ and p in self.keys.values():
            assert n == 4
            self.append(pc, "key", unpack("<I", m.rd(p, 4))[0])
        if p == self.q + 16 and kind != UC_MEM_READ and value & U64 == U64:
            assert n == 8 and m.rq(p) == 0
            self.append(pc, "acquire")
        elif p == self.q + 16 and kind != UC_MEM_READ:
            assert n == 8 and not value and m.rq(p) == U64
            self.append(pc, "restore")
        if self.vector is None:
            return
        cap, ptr, length = unpack("<3Q", m.rd(self.vector, 24))
        if p == self.vector + 16 and kind != UC_MEM_READ and value == length + 1:
            assert n == 8 and value == len(self.pushed)
            assert m.rd(ptr, value * 4) == pack(f"<{value}I", *self.pushed)
            self.append(pc, "length", value)
        if ptr <= p < ptr + 4 * cap:
            assert n == 4 and (p - ptr) % 4 == 0, (
                hex(pc),
                hex(p),
                n,
                cap,
                hex(ptr),
                length,
                self.rows[-3:],
            )
            i = (p - ptr) // 4
            if kind == UC_MEM_READ:
                if self.swap and i == 0:
                    # The list has just been collected. Swap only the first two keys.
                    assert length >= 2
                    m.wr(ptr, m.rd(ptr + 4, 4) + m.rd(ptr, 4))
                    self.swap = False
                pid = unpack("<I", m.rd(p, 4))[0]
                self.append(pc, "read", i, pid)
            else:
                assert i == length == len(self.pushed)
                self.pushed.append(value & 0xFFFFFFFF)
                self.append(pc, "write", self.pushed[-1])

    def run(self, roster, alive, *, busy=False, swap=False, mark=False):
        m = self.m
        self.vector = None
        self.swap = swap
        self.mark, self.restore = mark, False
        self.pushed, self.rows, self.events = [], [], []
        self.members = {}
        self.failed = None
        if self.win:
            b = self.b
            b.events, b.trace, b.busy_mode = [], [], "first" if busy else None
            for rc in (b.tick, b.cfg, b.life):
                m.wr(rc, pack("<3Q", 8, 1, 0))
        m.wr(self.q + 16, pack("<5Q", int(busy), 64, self.buf, 62, 0))
        m.wr(self.mode + 24, b"\1")
        m.wr(self.tick + 64, pack("<I", 27))
        m.wr(
            self.arc + 16,
            pack("<5QII", 0, *ids(m, list(roster), self.allocations), 0, 0),
        )
        m.wr(self.arc + 112, b"\1")
        entries = {}
        for key, v in roster.items():
            fields = ids(m, v, self.allocations)
            if v:
                self.members[fields[1]] = key, len(v) * 4
            entries[key] = pack("<II4Q", key, 0, *fields)
        seed_map(self.linux, m, self.arc + 64, 40, entries)
        seed_map(
            self.linux,
            m,
            m.rq(self.life + 16) + 24,
            8,
            {k: pack("<IB3x", k, v) for k, v in alive.items()},
        )
        self.keys = buckets(m, self.arc + 64, 40)
        self.before = list(self.keys)
        assert set(self.before) == set(roster)
        order = m.rd(self.arc + 24, 32)
        try:
            m.invoke(self.entry, self.turn)
        except Busy:
            assert busy and m.rq(self.q + 16) == 1 and m.rd(self.arc + 16, 1) == b"\1"
            if self.win:
                self.failed = self.b.failures[-1][1]
            if self.ref:
                assert self.failed == ((287, 50) if any(alive.values()) else (294, 46))
            self.rows.append(("busy",))
        else:
            assert not busy and not self.swap and not self.restore
            assert m.rq(self.q + 16) == m.rq(self.life - 8) == m.rq(self.arc + 16) == 0
        assert m.rd(self.arc + 24, 32) == order
        assert not roster or m.rd(m.rq(self.arc + 32), 4 * len(roster)) == pack(
            f"<{len(roster)}I", *roster
        )
        self.after = list(buckets(m, self.arc + 64, 40))
        assert m.rq(self.arc + 88) == len(self.after)
        assert m.rq(self.q + 48) == len(self.events)
        assert [
            event(m, self.buf + 72 * ((62 + i) % 64)) for i in range(len(self.events))
        ] == self.events
        return self.rows


# The queued zero precedes the list store only in the deliberately late controls.
ROLES = {"player": (False, False), "early": (True, False), "late": (True, True)}


def expected(role, before, roster, alive, *, busy=False, mark=False, swap=False):
    early, late = ROLES[role]
    out = []
    erase = []
    cap = 0
    for pid in before:
        key = 203 if mark and not early else pid
        if early:
            out.append(("key", pid))
        selected = 0
        for sid in roster[pid]:
            out.append(("alive", sid))
            if alive.get(sid):
                selected = sid
                break
        if not early and not selected:
            out.append(("key", key))
        push = []
        if not selected:
            if len(erase) == cap:
                push.append(("grow", cap))
                cap = max(4, 2 * cap)
            erase.append(key)
            push.extend([("write", key), ("length", len(erase))])
        if not late:
            out.extend(push)
        if busy:
            return out + [("busy",)], before
        out.append(("acquire",))
        if not early and selected:
            out.append(("key", key))
        out.extend([("add", 43, key, selected), ("restore",)])
        if late:
            out.extend(push)
    if swap:
        erase[:2] = erase[1::-1]
    for i, key in enumerate(erase):
        out.extend([("read", i, key), ("erase", key)])
        if roster.get(key):
            out.append(("free", key))
    if cap:
        out.append(("release", cap))
    out.extend([("acquire",), ("add", 49, 3627, 1), ("restore",)])
    return out, [p for p in before if p not in erase]


def cases():
    yield "empty", {}, {}
    yield "noids", {101: []}, {}
    yield "alive", {101: [1010]}, {1010: True}
    for n in (1, 4, 5, 8, 9, 16, 17, 28):
        yield (
            f"dead{n}",
            {p: [10 * p] for p in range(101, 101 + n)},
            {10 * p: False for p in range(101, 101 + n)},
        )
    yield (
        "mixed",
        {p: ([] if p % 4 == 0 else [p * 10, p * 10 + 1]) for p in range(101, 121)},
        {p * 10 + 1: p % 3 != 0 for p in range(101, 121)},
    )


def verify(record, want):
    data, names = record
    assert data == want[0], next(
        ((i, a, b) for i, (a, b) in enumerate(zip(data, want[0])) if a != b),
        (len(data), len(want[0])),
    )
    assert names == want[1], (names, want[1])


def reject(record, want):
    try:
        verify(record, want)
    except AssertionError:
        return
    raise AssertionError("wrong order accepted")


def suite(t, role, negative):
    normal = []
    for label, roster, alive in cases():
        rows = t.run(roster, alive)
        record = rows, t.after
        verify(record, expected(role, t.before, roster, alive))
        normal.append(
            (
                t.before,
                t.events,
                t.after,
                [x for x in rows if x[0] in ("erase", "release")],
            )
        )
        if label == "dead28":
            assert t.before != list(roster)
            print(
                label,
                "grow",
                [x[1] for x in rows if x[0] == "grow"],
                "write",
                [x[1] for x in rows if x[0] == "write"],
            )
        if label == "dead9":
            swap_record = record
        if label == "mixed":
            assert 0 < len(t.after) < len(roster)
    if t.ref:
        site = (
            {
                "restore": [0x463EB0, 0x464096, 0x464580],
                "key": [0x463FD0, 0x46406B],
                "grow": [0x463FE4],
                "write": [0x463FEF],
                "length": [0x463FF6],
                "read": [0x464309],
                "erase": [0x464330],
                "free": [0x464352],
                "release": [0x464379],
                "alive": [0x463FB6],
                "add": [0x46403C, 0x464090, 0x46457A],
                "acquire": [0x46400E, 0x464063, 0x464539],
            },
            {
                "restore": [0x18004BAA0, 0x18004BC68, 0x18004C110],
                "key": [0x18004BBA0, 0x18004BC38],
                "grow": [0x18004BBB4],
                "write": [0x18004BBBE],
                "length": [0x18004BBC4],
                "read": [0x18004BEA9],
                "erase": [0x18004BECE],
                "free": [0x18004BEF7],
                "release": [0x18004BF1C],
                "alive": [0x18004BB86],
                "add": [0x18004BC0D, 0x18004BC63, 0x18004C10B],
                "acquire": [0x18004BBD9, 0x18004BC30, 0x18004C0CB],
            },
        )[t.win]
        assert {k: sorted(v) for k, v in t.points.items()} == site
    print("sites", {k: [hex(x) for x in sorted(v)] for k, v in t.points.items()})
    if negative:
        roster = {i: [10 * i] for i in range(101, 110)}
        alive = {10 * i: False for i in roster}
        rows = t.run(roster, alive, swap=True)
        verify((rows, t.after), expected(role, t.before, roster, alive, swap=True))
        assert t.after == swap_record[1] and t.events == [
            x[1:] for x in swap_record[0] if x[0] == "add"
        ]
        reject((rows, t.after), swap_record)
        print(
            "swap",
            [x[1] for x in rows if x[0] == "write"],
            [x[1] for x in rows if x[0] == "erase"],
        )
        roster = {101: [1010]}
        for options in (dict(mark=True), dict(busy=True)):
            for v in (False, True):
                alive = {1010: v}
                rows = t.run(roster, alive, **options)
                record = rows, t.after
                verify(record, expected(role, t.before, roster, alive, **options))
                if v is False:
                    for wrong in ROLES:
                        if role != wrong:
                            reject(
                                record,
                                expected(wrong, t.before, roster, alive, **options),
                            )
                print(options, v, t.failed, rows, t.after)
    return normal


def main():
    a = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    a.add_argument("--check", action="store_true", required=True)
    a.add_argument("--negative", action="store_true")
    for role in ROLES:
        a.add_argument("--" + role, type=Path, action="append", default=[])
    opt = a.parse_args()
    if not __debug__:
        a.error("assertions required")
    samples = [("player", LINUX), ("player", WIN60)] + [
        (r, p.resolve(strict=True)) for r in ROLES for p in getattr(opt, r)
    ]
    if len({p.resolve() for r, p in samples}) != len(samples):
        a.error("distinct inputs required")
    for _, p in samples[:2]:
        pinned(p)
    linux = LinuxOracle()
    for role, p in samples:
        if p.suffix not in (".dll", ".so"):
            a.error("use x64 ELF .so or GNU Windows .dll")
        digest = sha256(p.read_bytes()).hexdigest()
        print(role, p.name, digest, flush=True)
        t = Trial(linux, p)
        rows = suite(t, role, opt.negative)
        if p == LINUX:
            ref = rows
        assert rows == ref and len(rows) == 12
        assert digest == sha256(p.read_bytes()).hexdigest()
        print(
            "PASS",
            len(rows),
            "normal",
            5 if opt.negative else 0,
            "markers/occupied",
            5 if opt.negative else 0,
            "negative",
        )
        del t
        gc.collect()


if __name__ == "__main__":
    main()
