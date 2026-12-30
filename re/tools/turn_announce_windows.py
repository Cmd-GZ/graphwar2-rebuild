#!/usr/bin/env python3
"""Check GNU Windows x64 turn announcements in the original and paired builds.

Only the three weak lookups, external memory routines, and failure endpoints
are supplied by the harness. The LifeManager and event deque run guest code.
Changing a roster length during a lookup is a machine probe, not live play.
"""

import gc
import subprocess
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from struct import iter_unpack, pack, unpack

from capstone import CS_GRP_JUMP, CS_OP_IMM
from entity_setup_platforms import buckets
from linux_history_contracts import CS, normalized
from linux_oracle import LinuxOracle
from manager_callbacks import seed_map
from turn_timer_edges import DURATIONS
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RSP as SP
from windows_machine import WindowsMachine
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256, load_dll


class Image(WindowsMachine):
    def __init__(self, path):
        self.path = path
        super().__init__()
        self.symbols = {}
        for line in subprocess.check_output(
            ["nm", "-C", "--defined-only", path], text=True
        ).splitlines():
            cols = line.split(None, 2)
            if len(cols) == 3 and cols[1] in ("T", "t"):
                self.symbols[int(cols[0], 16)] = cols[2]
        self.pdata = {
            self.pe.image_base + a: b - a
            for a, b, c in iter_unpack("<III", self.pe.read(*self.pe.data_dirs[3]))
        }
        assert self.pe.data == path.read_bytes() and (
            self.pe.sha256 == ORIGINAL_SHA256
        ) == (path == DEFAULT_DLL)
        self.next_turn = self.symbol("::GraphwarTurnManager::next_turn")

    def symbol(self, suffix):
        [a] = [a for a, name in self.symbols.items() if name.endswith(suffix)]
        return a

    def specimen(self):
        return load_dll(self.path, expect_sha=self.path == DEFAULT_DLL)

    def ops(self, where):
        return list(CS.disasm(self.rd(where, self.pdata[where]), where))


U64 = (1 << 64) - 1
WORD = (1 << 32) - 1
GAME = 1 << 63


def position(m, where):
    file, n, line, col = unpack("<QQII", m.rd(where, 24))
    assert m.rd(file, n) == b"src/graphwar_turn_manager.rs"
    return line, col


def event(m, addr):
    tag = m.rq(addr) - GAME
    assert tag in (43, 49), tag
    return (tag,) + unpack(
        "<II" if tag == 43 else "<IB", m.rd(addr + 8, 8 if tag == 43 else 5)
    )


class Busy(Exception):
    pass


class Fault(Exception):
    pass


class Bench:
    def __init__(self, m, linux):
        self.m = m
        self.linux = linux
        self.allocations = m.memory_imports()
        self.entry = m.next_turn
        self.calls = {}
        for op in m.ops(self.entry):
            if op.mnemonic == "call" and op.operands[0].type == CS_OP_IMM:
                pc = op.operands[0].imm
                self.calls.setdefault(m.symbols[pc], []).append((op.address, pc))
        m.hook(m.symbol("core::cell::panic_already_borrowed"), self.busy)
        self.sites = []
        self.replace = None
        m.hook(m.symbol("core::panicking::panic_bounds_check"), self.bounds)
        m.hook(
            m.symbol("core::panicking::panic_const::panic_const_rem_by_zero"), self.zero
        )
        self.failures = []
        for suffix, fn in (
            ("::GraphwarLifeManager::get_alive", self.get),
            ("::GraphwarEventQueue::add_event", self.add),
        ):
            pc = m.symbol(suffix)
            m.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)
        [calls] = [
            xs
            for name, xs in self.calls.items()
            if name.endswith("::GraphwarModuleContainer::get_module_wk")
        ]
        assert len(calls) == len({p for a, p in calls}) == 3
        for obj, (_, pc) in zip(("life", "tick", "cfg"), calls, strict=True):
            m.hook(pc, lambda p, *_, obj=obj: self.lookup(obj, p))
        (
            self.turn,
            self.arc,
            self.queue,
            self.life,
            self.life_arc,
            self.tick,
            self.cfg,
            self.slot,
        ) = [m.alloc(n) for n in (56, 120, 88, 136, 120, 104, 96, 16 * 72)]
        m.wr(self.queue, pack("<11Q", 8, 1, 0, 16, self.slot, 14, 0, 0, 8, 0, 0))
        m.wr(self.turn, pack("<7Q", 8, 1, U64, self.turn, self.queue, 0, self.arc))
        m.wq(self.life + 40, self.life_arc)
        m.wr(self.life_arc, pack("<3Q", 8, 1, 0))
        for p in (self.queue + 16, self.arc + 16, self.life + 16, self.arc + 56):
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=p, end=p + 7)
        m.uc.ctl_flush_tb()

    def call(self):
        m = self.m
        return m.rq(m.uc.reg_read(SP)) - 5

    def lookup(self, obj, p):
        m = self.m
        assert p == self.turn + 40 and m.rq(self.arc + 16) == 0
        r = getattr(self, obj)
        assert m.rq(r) == 8
        m.wq(r, 9)
        self.trace.append(obj)
        if self.busy_mode == "end" and obj == "tick":
            m.wq(self.queue + 16, 1)
        return r

    def get(self, u, *_):
        m = self.m
        assert (
            m.rq(self.life + 16) == 1
            and m.rq(self.arc + 16) == 1
            and u.reg_read(m.ARGS[0]) == self.life + 24
        )
        self.trace.append(("alive", u.reg_read(m.ARGS[1]) & WORD))

        if self.replace is not None:
            # The third soldier's storage is present from the outset.
            row = buckets(m, self.arc + 64, 40)[101]
            assert m.rq(row + 24) == 2
            m.wq(row + 24, self.replace)
            self.replace = None

    def bounds(self, index, length, site, _):
        raise Fault("bounds", self.call(), position(self.m, site), index, length)

    def zero(self, site, *_):
        raise Fault("zero", self.call(), position(self.m, site))

    def add(self, u, *_):
        m = self.m
        q = self.queue + 16
        assert (
            m.rq(q) == U64
            and m.rq(self.arc + 16) == 1
            and u.reg_read(m.ARGS[0]) == self.queue + 24
        )
        ev = event(m, u.reg_read(m.ARGS[1]))
        self.events.append(ev)
        self.sites.append(self.call())
        self.trace.append(("publish", ev, m.rq(self.life + 16)))

    def busy(self, where, *_):
        m = self.m
        assert m.rq(self.queue + 16) == 1 and m.rq(self.arc + 16) == 1
        self.failures.append((self.call(), position(m, where)))
        self.trace.append(("busy", m.rq(self.life + 16)))
        raise Busy

    def write(self, u, kind, p, size, value, _):
        data = {
            self.arc + 16: "lock",
            self.life + 16: "borrow",
            self.queue + 16: "queue",
            self.arc + 56: "flag",
            self.arc + 60: "end",
        }
        assert p in data, (hex(p), size, value)
        v = value & ((1 << (8 * size)) - 1)
        self.trace.append((data[p], size, v))

    def put(self, mode, pids, soldiers, alive, now=0, clock=1, busy=None, marker=None):
        m = self.m
        self.events = []
        self.trace = []
        self.busy_mode = busy
        self.replace = marker
        for rc in self.life, self.tick, self.cfg:
            m.wr(rc, pack("<3Q", 8, 1, 0))
        m.wr(self.tick + 88, pack("<I", now))
        m.wr(self.cfg + 48, bytes([clock]))
        m.wr(self.queue + 16, pack("<5Q", int(busy == "first"), 16, self.slot, 14, 0))
        m.wr(self.slot, b"\x55" * (16 * 72))

        def ids(data):
            if not data:
                return (0, 4, 0, 0)
            sz = len(data) * 4
            ptr = m.alloc(sz)
            self.allocations[ptr] = (sz, 4)
            m.wr(ptr, pack("<" + "I" * len(data), *data))
            return len(data), ptr, len(data), len(data) - 1

        m.wr(self.arc, pack("<7QII", 8, 1, 0, *ids(pids), 1, 0xCAFEBABE))
        m.wr(self.arc + 112, bytes([mode]))
        items = {k: pack("<II4Q", k, 0, *ids(v)) for k, v in soldiers.items()}
        seed_map(self.linux, m, self.arc + 64, 40, items)
        life = {k: pack("<IB3x", k, v) for k, v in alive.items()}
        seed_map(self.linux, m, self.life_arc + 24, 8, life)
        self.before = list(buckets(m, self.arc + 64, 40))
        if marker is not None:
            row = buckets(m, self.arc + 64, 40)[101]
            m.wq(row + 24, 2)
            m.wq(row + 32, 0 if marker == 3 else 1)
        try:
            m.invoke(self.entry, self.turn + 24)
        except Busy:
            assert busy
        else:
            assert not busy
        self.after = buckets(m, self.arc + 64, 40)
        assert m.rq(self.queue + 48) == len(self.events)
        for i, e in enumerate(self.events):
            assert event(m, self.slot + ((14 + i) % 16) * 72) == e
        # Check ownership on the paths that returned, not when stopped at an error helper.
        if not busy:
            assert all(
                m.rq(o) == 8 and m.rq(o + 16) == 0
                for o in (self.life, self.tick, self.cfg, self.queue, self.arc)
            )
        return self.events, self.trace


# The four announcement sites in order of the branch that reaches them.
REF_SITES = ((269, 46), (287, 50), (294, 46), (362, 26))
# Single closure, then fixed entry counts for sequential and simultaneous.
ROLES = {
    "previous": (True, False, False),
    "split": (False, False, False),
    "seq": (False, True, False),
    "sim": (False, False, True),
    "player": (False, True, True),
}
ROSTERS = (
    ({}, {}),
    ({101: []}, {}),
    ({101: [1010]}, {1010: True}),
    ({101: [1010]}, {1010: False}),
    ({101: [1010]}, {}),
    ({101: [1010], 102: [1020]}, {1010: True, 1020: True}),
    (
        {
            101: [1010, 1011],
            103: [1030],
            104: [1040, 1041, 1042],
            105: [1050],
            106: [],
            107: [1070],
            108: [1080],
        },
        {1010: False, 1011: False, 1030: False, 1040: False, 1041: True, 1042: True},
    ),
)


def operations(b):
    rows = []
    for mode in (0, 1):
        for clock, duration in enumerate(DURATIONS):
            for now in (0, WORD):
                end = ((now + duration) & WORD) if duration else 0
                for soldiers, alive in ROSTERS:
                    # The order list intentionally contains a missing player.
                    ids = [999, *soldiers] if soldiers else []
                    events, trace = b.put(mode, ids, soldiers, alive, now, clock)
                    replies = []
                    survivors = []
                    for pid in b.before if mode else ids:
                        sid = next(
                            (x for x in soldiers.get(pid, ()) if alive.get(x)), 0
                        )
                        if sid:
                            survivors.append(pid)
                        if mode or sid:
                            replies.append((43, pid, sid))
                        if not mode and sid:
                            break
                    assert events == replies + [(49, end, clock)], events
                    assert list(b.after) == (survivors if mode else b.before)
                    last = trace.index("tick")
                    assert trace[:2] == ["life", ("lock", 1, 1)] and trace[
                        last - 1
                    ] == ("lock", 1, 0)
                    fields = [("flag", 4, int(bool(duration)))]
                    if duration:
                        fields.append(("end", 4, end))
                    assert trace[last:] == [
                        "tick",
                        "cfg",
                        ("lock", 1, 1),
                        *fields,
                        ("queue", 8, U64),
                        ("publish", events[-1], 0),
                        ("queue", 8, 0),
                        ("lock", 1, 0),
                    ]
                    assert b.m.rd(b.arc + 56, 8) == pack(
                        "<II", int(bool(duration)), end if duration else 0xCAFEBABE
                    )
                    rows.append(
                        (
                            events,
                            trace,
                            list(b.after),
                            b.m.rq(b.arc + 48),
                            [b.m.rq(p + 32) for p in b.after.values()],
                        )
                    )
    return rows


def busy_paths(b, reference):
    points = []
    reports = []
    failures = []
    for mode, alive in ((0, 1), (1, 1), (1, 0), (0, 0)):
        table = ([101], {101: [1010]}, {1010: alive})
        args = (mode, *table)
        _, trace = b.put(*args)
        count = 2 if mode or alive else 1
        points.append(b.sites[-count])
        for when in ("first", "end"):
            before = len(b.failures)
            events, blocked = b.put(*args, busy=when)
            assert len(b.failures) == before + 1
            site, where = b.failures[-1]
            cut = trace.index(("queue", 8, U64)) if when == "first" else len(trace) - 4
            assert blocked == trace[:cut] + [("busy", alive if when == "first" else 0)]
            reports.append((events, blocked))
            if when == "first":
                failures.append((site, where))
            elif reference:
                assert where == REF_SITES[-1]
    assert len(set(points)) == 4 and len({q for q, _ in failures}) == 4
    assert len(set(b.sites)) == 4 and len({q for q, _ in b.failures}) == 4
    sites = tuple(s for q, s in failures)
    assert all(p and q for p, q in sites)
    assert all(s == sites[-1] for q, s in b.failures[1::2])
    if reference:
        assert sites == REF_SITES
        assert points == [0x18004BF74, 0x18004BC63, 0x18004BC0D, 0x18004C10B], points
        assert [q for q, s in failures] == [
            0x18004C34B,
            0x18004C1DC,
            0x18004C1CB,
            0x18004C1A9,
        ]
    print(
        "add", *(hex(p) for p in points), "busy", *(hex(a) for a, s in failures), sites
    )
    return sites, reports


def markers(b, reference):
    observations = []
    for mode in (0, 1):
        found = []
        loc = []
        for n in (0, 1, 3):
            try:
                events, t = b.put(
                    mode,
                    [101],
                    {101: [1010, 1020, 1030]},
                    {1010: n == 3, 1020: False, 1030: True},
                    marker=n,
                )
                assert n
                reads = [x[1] for x in t if x[0] == "alive"]
                if n == 1:
                    assert reads == [1010, 1010]
                    assert events == ([(43, 101, 0)] if mode else []) + [(49, 3600, 1)]
                    found.append("repeat")
                else:
                    assert reads[0] == 1020 and len(reads) == 2
                    assert events == [(43, 101, reads[1]), (49, 3600, 1)]
                    found.append(reads[1])
            except Fault as exc:
                kind, call, where, *index = exc.args
                assert not b.events and b.replace is None
                assert all(where)
                if kind == "bounds":
                    assert index == [1, n] and n in (0, 1)
                    if reference:
                        assert where == ((320, 70), (283, 78))[mode]
                        assert call == (0x18004C373, 0x18004C35F)[mode]
                else:
                    assert n == 0 and kind == "zero"
                loc.append((hex(call), where))
                found.append(kind)
        assert len(set(loc)) == 1
        print("soldier length", mode, found, loc[0])
        observations.append(tuple(found))
    return observations


def classify(group, sites, observations):
    closure, *cached = ROLES[group]
    assert len(set(sites[:3])) == (1 if closure else 3) and sites[3] not in sites[:3]
    assert observations == [
        ("bounds", "bounds", 1010) if old else ("zero", "repeat", 1030)
        for old in cached
    ], (group, observations)


def rejected(group, sites, observations):
    try:
        classify(group, sites, observations)
    except AssertionError:
        return
    raise AssertionError("wrong marker or role accepted")


def compare_prefix(m):
    ops = m.ops(m.next_turn)
    size = m.pdata[m.next_turn]
    assert sum(op.size for op in ops) == size
    j = next(i for i, op in enumerate(ops) if op.mnemonic == "ret")
    assert [op.mnemonic for op in ops[j + 1 : j + 6]] == [
        "mov",
        "mov",
        "mov",
        "cmp",
        "je",
    ]
    prefix = ops[: j + 6]
    end = ops[j + 6].address
    data = bytearray(normalized(prefix))
    targets = []
    for op in prefix:
        if (
            op.group(CS_GRP_JUMP)
            and op.operands[0].type == CS_OP_IMM
            and op.operands[0].imm >= end
        ):
            off = op.address - m.next_turn + op.imm_offset
            assert op.imm_size == 4
            data[off : off + 4] = bytes(4)
            targets.append(op.address - m.next_turn)
    assert (
        sha256(data).hexdigest()
        == "1f7a2b261eaf39f4da2d781e4ac377deea581a03793cf9f919e0d063d7ef4627"
    )
    print(
        "RuntimeFunction",
        size,
        "prefix",
        len(data),
        "suffix",
        size - len(data),
        "outgoing",
        len(targets),
        "prefix digest",
        sha256(data).hexdigest(),
    )
    return size, data, targets


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--negative", action="store_true")
    p.add_argument(
        "--pair-196",
        action="store_true",
        help="check the first two isolated 1.96 builds",
    )
    for key in ROLES:
        p.add_argument(
            "--" + key,
            type=Path,
            action="append",
            default=[],
            help=f"Single shared origin and two cached divisors: {ROLES[key]}",
        )
    args = p.parse_args()
    if not __debug__:
        p.error("assertions disabled")
    if args.pair_196 and (len(args.previous) != 1 or len(args.split) != 1):
        p.error("--pair-196 needs one previous and one split DLL")
    samples = [("reference", DEFAULT_DLL)] + [
        (k, path.resolve(strict=True)) for k in ROLES for path in getattr(args, k)
    ]
    if len(samples) != len({p.resolve() for _, p in samples}):
        p.error("images must be distinct")
    linux = LinuxOracle()
    print("roles", {k: len(getattr(args, k)) for k in ROLES})
    for group, path in samples:
        original = group == "reference"
        m = Image(path)
        print(group, path.name, m.pe.sha256, hex(m.next_turn), flush=True)
        if original:
            assert (m.next_turn, m.pdata[m.next_turn]) == (0x18004B990, 2937)
        if args.pair_196 and group in ("previous", "split"):
            size, prefix, targets = compare_prefix(m)
            if group == "previous":
                assert (size, len(prefix), len(targets)) == (2985, 2047, 24)
                other = prefix, targets
            else:
                assert size == 3047 and other == (prefix, targets)
        b = Bench(m, linux)
        rows = operations(b)
        sites, pressed = busy_paths(b, original)
        if original:
            ref = rows, pressed
        assert (rows, pressed) == ref and len(rows) == 168 and len(pressed) == 8
        obs = markers(b, original)
        role = "player" if original else group
        classify(role, sites, obs)
        if args.negative:
            for k in ROLES:
                if k != role:
                    rejected(k, sites, obs)
            rejected(role, sites[:3] + sites[:1], obs)
            rejected(role, sites, [obs[0][:-1] + (0,), obs[1]])
        print(
            "normal",
            len(rows),
            "busy",
            len(pressed),
            "markers",
            6,
            "negative",
            6 if args.negative else 0,
        )
        assert sha256(path.read_bytes()).hexdigest() == m.pe.sha256
        del b, m
        gc.collect()


if __name__ == "__main__":
    main()
