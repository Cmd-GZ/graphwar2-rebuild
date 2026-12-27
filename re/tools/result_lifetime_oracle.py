#!/usr/bin/env python3
"""Compare solver-to-room ownership, copies, events, locks and scheduled effects.

The original runs in the same 22-module offline configuration as room_cycle_oracle.
Here all RandomState constructors use one seeded TLS cell per emulated thread.
This is a separate control: legacy fixtures deliberately varied table keys.
"""

import argparse
import gc
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import (
    UC_X86_REG_RDI as DI,
    UC_X86_REG_RIP as IP,
    UC_X86_REG_RSI as SI,
    UC_X86_REG_RSP as SP,
    UC_X86_REG_R14 as R14,
)
from id_maker_oracle import LINUX
from linux_oracle import LinuxOracle, _require
from player_client_machine import PlayerRoom
from result_scope_oracle import Probe, EXECUTE, FIRE, HIGH, words
from room_cycle_oracle import RoomSnapshot

# Manager numbers in client registration order. #7 is the caller.
RC = (1, 6, 8, 10, 11, 12, 13, 14, 15, 17)
TABLES = {"M": (12, 24), "P": (6, 16), "L": (11, 16), "R": (13, 24), "F": (8, 24), "T": (10, 24)}


class Original(Probe):
    ident = LINUX

    def __init__(self, seed, wall, omit):
        self.history = []
        super().__init__(False, False, float(wall), 0.0, 120, omit, both=not omit, seed=seed)

    def invoke(self, addr, *args, max_steps=None):
        if addr == 0x517690:
            # Restore the original RandomState::KEYS helpers, including the
            # shared ELF TLS slot 0x9ba778. Only emulate the system resolver.
            for fn in (0x3E6260, 0x47B5B0, 0x45E360):
                del self.hook_funcs[fn]
            tls = self.alloc(65536)

            def resolve(u):
                slot = u.reg_read(DI)
                offset = self.rq(slot + 8)
                _require(offset < 65536, ("TLS offset", hex(slot), offset))
                return tls + offset

            self.hook(0x94ECD0, resolve)
        return self.invoke_sparse(addr, *args)

    def step(self, *args, **kwargs):
        result = super().step(*args, **kwargs)
        self.history.append([self.serialize(r) for r in self.delivered])
        return result

    def serialize(self, row):
        raw = self.alloc(72)
        self.wr(raw, row)
        out = self.alloc(24)
        self.invoke(0x504500, out, raw)
        cap, ptr, n = vec(self, out)
        _require(0 < n <= cap < 1 << 23, "original event size")
        return self.rd(ptr, n)


def vec(m, p):
    return struct.unpack("<3Q", m.rd(p, 24))


def triggers(m):
    return sorted((m.u32(b), m.rq(b + 24)) for b in LinuxOracle.buckets(m, m.gsm + 232, 32))


def ids(m, offset):
    cap, ptr, n = vec(m, m.gsm + offset)
    _require(n <= cap and n <= 4, "room vector length")
    return [m.u32(ptr + 4 * i) for i in range(n)]


def phase(m):
    return m.rd(m.gsm + 288, 1)[0]


SETTER_EVENTS = {"set_function": 35, "set_function_active_tick": 36, "set_function_points": 37}


class Monitor:
    def __init__(self, m):
        self.m = m
        self.original = isinstance(m, Original)
        self.rc = {m.managers[i] - 24: i for i in RC}
        self.base = {p: m.rq(p) for p in self.rc}
        self.tables = {k: m.rq(m.managers[i] + o) for k, (i, o) in TABLES.items()}
        self.scope = None
        self.events, self.changes, self.arcs, self.locks = [], [], [], []
        self.copy_at_lookup = {}
        self.queue = []
        self.publications = []
        self.on_event = None
        self.pending_event = None
        self.first_release = None
        self.freed = [] if self.original else m.frees
        if self.original:
            m.trace(0x471A30, self.before_lookup)
            m.trace(0x528070, lambda u, _: self.freed.append(u.reg_read(DI)))
        for p in self.rc:
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.rcwrite, begin=p, end=p)
        for p in self.tables.values():
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.arcwrite, begin=p, end=p + 16)
        for pc, name in [(FIRE, "fire_functions"), (EXECUTE, "execute_results")]:
            c = pc if self.original else m.pick("::GraphwarGameStateManager>::" + name)
            m.uc.hook_add(UC_HOOK_CODE, self.enter, user_data=name, begin=c, end=c)
        c = 0x3D3530 if self.original else m.qadd
        m.uc.hook_add(UC_HOOK_CODE, self.enqueue, begin=c, end=c)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.qwrite, begin=m.queue + 48, end=m.queue + 48)
        if not self.original:
            word = m.queue + 16
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.queue_release, begin=word, end=word)
        m.uc.ctl_flush_tb()

    def enter(self, u, pc, size, name):
        _require(u.reg_read(DI) == self.m.gsm and not self.live(), ("entry", name, self.live()))
        self.scope = name

    def live(self):
        return tuple(i for p, i in self.rc.items() if self.m.rq(p) > self.base[p])

    def borrowed(self):
        v = [(i, self.m.rq(p + 16)) for p, i in self.rc.items()]
        return tuple((i, -1 if n > HIGH else n) for i, n in v if n)

    def paths(self):
        m = self.m
        cap, vec_ptr, n = vec(m, m.gsm + 48)
        _require(n <= cap and n <= 16, "outcome count")
        result = {}
        for addr in range(vec_ptr, vec_ptr + 32 * n, 32):
            k, ptr, num = vec(m, addr)
            if k < HIGH:
                owner = m.u32(addr + 24)
                _require(num <= k and k < 100000 and owner not in result, ("path", owner, k, num))
                result[owner] = (ptr, num)
        return result

    def before_lookup(self, u, pc):
        # The original copies a Path before taking the next reference to #8.
        m = self.m
        owner = m.u32(u.reg_read(SP))
        ptr, num = self.paths()[owner]
        other = u.reg_read(R14)
        _require(not self.live() and not m.rq(m.managers[8] - 8), "early manager lookup")
        _require(other != ptr and m.rd(other, num * 16) == m.rd(ptr, num * 16), "point bytes")
        self.copy_at_lookup[owner] = other

    def rcwrite(self, u, access, p, n, v, _):
        if not self.scope:
            return
        m = self.m
        i = self.rc[p]
        delta = v - m.rq(p)
        _require(n == 8 and abs(delta) == 1, ("manager count", i, delta))
        self.changes.append((i, delta))
        if self.scope == "execute_results" and i == 1 and delta == -1 and self.first_release is None:
            self.first_release = triggers(m)
        if not self.original and self.scope == "fire_functions" and i == 8 and delta == 1:
            # Identify the already-complete clone while get_module_wk is
            # incrementing the manager count. Check identity again at sync.
            for owner, (src, num) in self.paths().items():
                if owner in self.copy_at_lookup:
                    continue
                size = num * 16
                candidates = [
                    q
                    for q, b in m.blocks.items()
                    if b == (size, 8) and q != src and m.rd(q, size) == m.rd(src, size)
                ]
                _require(len(candidates) <= 1, ("ambiguous copy", owner, candidates))
                self.copy_at_lookup[owner] = next(iter(candidates), None)
                break

    def arcwrite(self, u, access, p, n, v, _):
        for k, x in self.tables.items():
            if p == x:
                _require(n == 8 and v in (1, 2), ("Arc", k, v))
                self.arcs.append((k, v))
            if p == x + 16:
                _require(n == 4 and v in (0, 1), ("mutex", k, v))
                self.locks.append((k, v))

    def slot(self, owner):
        m = self.m
        return next(
            b + 8 for b in LinuxOracle.buckets(m, self.tables["F"] + 24, 120) if m.u32(b) == owner
        )

    def enqueue(self, u, pc, size, _):
        m = self.m
        _require(u.reg_read(DI) == m.queue + 24 and m.rd(m.queue + 80, 1) == b"\0", "staged event")
        _require(len(self.queue) == m.rq(m.queue + 48), "unseen enqueue")
        self.record_event(u.reg_read(SI))

    def record_event(self, addr):
        m = self.m
        tag = m.rq(addr) - HIGH
        self.queue.append(tag)
        target = m.rd(addr + 8, 1)[0] if tag == 30 else None
        held = "".join(k for k, x in self.tables.items() if m.u32(x + 16))
        locks = {35: "F", 36: "F", 37: "F", 43: "R", 49: "R"}
        _require(held == locks.get(tag, ""), ("held at enqueue", tag, held))
        self.publications.append((tag, held))
        if tag == 37:
            # The old points are still absent when FunctionPoints is published.
            owner = m.u32(addr + 32)
            _require(m.rq(self.slot(owner) + 72) in (HIGH, 2 * HIGH - 1), "points prematurely replaced")
        if tag == 36:
            owner, tick = struct.unpack("<II", m.rd(addr + 8, 8))
            _require(m.rd(self.slot(owner) + 104, 8) == words(1, tick), "active tick missing")
        if self.scope:
            self.events.append((tag, target, held, self.live(), self.borrowed()))
            if target in (4, 5):
                self.scope = None

        if self.on_event is not None:
            self.on_event(addr)

    def queue_release(self, u, access, p, n, v, _):
        if self.pending_event is None:
            return
        m = self.m
        start, end, tag, snapshot = self.pending_event
        _require(start <= u.reg_read(IP) < end, "event borrow escaped the setter")
        _require(n == 8 and v == 0 and m.rq(p) == 2 * HIGH - 1, "event queue borrow")
        cap, base, head, count = snapshot
        _require(m.rd(m.queue + 24, 32) == struct.pack("<4Q", *snapshot), "changed queue")
        _require(m.rd(m.queue + 80, 1) == b"\0" and count == len(self.queue) + 1, "setter FIFO")
        addr = base + 72 * ((head + count - 1) % cap)
        _require(m.rq(addr) == HIGH + tag, ("inlined setter event", tag, m.rq(addr) - HIGH))
        self.pending_event = None
        self.record_event(addr)

    def qwrite(self, u, access, p, n, v, _):
        m = self.m
        _require(self.pending_event is None, "queue changed before setter committed")
        cap, base, head, count = struct.unpack("<4Q", m.rd(m.queue + 24, 32))
        if not self.original and v == count + 1 and len(self.queue) == count:
            # Some builds inline add_event here. The length write precedes
            # the payload copy, so read the slot at the end of this borrow.
            pc = u.reg_read(IP)
            start = max(addr for addr, _ in m.symbols if addr <= pc)
            end = min(addr for addr, _ in m.symbols if addr > pc)
            tags = [
                tag for method, tag in SETTER_EVENTS.items()
                if any(addr == start and name.endswith("::GraphwarFunctionManager>::" + method)
                       for addr, name in m.symbols)
            ]
            _require(len(tags) == 1, ("unexpected inlined queue writer", hex(pc)))
            _require(n == 8 and head < cap and v <= cap and base != 0, "invalid setter append")
            _require(m.rq(m.queue + 16) == 2 * HIGH - 1, "missing event queue borrow")
            self.pending_event = start, end, tags[0], (cap, base, head, v)
            return
        if v == count - 1:
            addr = base + 72 * ((head - 1) % cap)
            _require(self.queue.pop(0) == m.rq(addr) - HIGH, "FIFO event mismatch")
        _require(v == len(self.queue), "unexpected queue length")


def keys(m, tables):
    # Validate the actual SipHash key pairs, not an assumed iteration order.
    return {k: vec_pair(m, t + (64 if k == "R" else 24) + 32) for k, t in tables.items() if k != "M"}


def vec_pair(m, p):
    return struct.unpack("<2Q", m.rd(p, 16))


def mask(m, tables):
    size, ptr, n = vec(m, tables["M"] + 24)
    _require(size >= n == 600000, ("mask size", size, n))
    return m.rd(ptr, n)


def life(m, tables):
    table = tables["L"]
    active = {m.u32(p): m.rd(p + 4, 1)[0] for p in LinuxOracle.buckets(m, table + 24, 8)}
    dead = {m.u32(p): m.u32(p + 4) for p in LinuxOracle.buckets(m, table + 72, 8)}
    return active, dead


def inject_empty(m):
    # Keep this synthetic path distinct from an empty result list.
    elem = m.alloc(32) if isinstance(m, Original) else m.new(32, 8)
    m.wr(elem, struct.pack("<3QIB3x", 0, 8, 0, 71, 0))
    m.wr(m.gsm + 48, struct.pack("<3Q", 1, elem, 1))
    monitor = Monitor(m)
    entry = EXECUTE if monitor.original else m.pick("::GraphwarGameStateManager>::execute_results")
    m.wr(m.gsm - 8, struct.pack("<q", -1))
    m.invoke(entry, m.gsm)
    m.wr(m.gsm - 8, bytes(8))
    m.step()
    _require([r[0] for r in monitor.events] == [36, 30], "empty path should activate without explosion")
    _require(monitor.freed.count(elem) == 1, "empty path outer vector")
    return monitor


def play(m, scenario):
    wall = scenario == "wall"
    omit = scenario in ("missing", "empty")
    cid, pid = (11, 70) if omit else (12, 73)
    if not omit:
        m.client_request(11, 34, m.string("0") + words(70))
        m.client_request(11, 32, words(70))
    m.client_request(cid, 34, m.string("0") + words(pid))
    if scenario == "empty":
        a = inject_empty(m)
    else:
        a = Monitor(m)
        m.client_request(cid, 32, words(pid))
    room_keys = keys(m, a.tables)
    shots = RoomSnapshot.results(m)
    before = mask(m, a.tables)
    copies = {}
    paths = a.paths()
    end = {"missing": 121, "empty": 240, "wall": 250, "hits": 343}[scenario]
    if omit:
        _require(not shots and phase(m) == 5, ("immediate execution", shots))
    else:
        _require(len(paths) == 2 and phase(m) == 4 and ids(m, 96) == [11, 12], "not synchronizing")
        _require(list(a.copy_at_lookup) == list(paths), "missing point lookup")
        header = vec(m, m.gsm + 48)
        for owner, (ptr, n) in paths.items():
            cap, copy, count = vec(m, a.slot(owner) + 72)
            _require(0 < count == n == cap and copy != ptr, "function table copy")
            raw = m.rd(ptr, n * 16)
            _require(raw == m.rd(copy, n * 16), "copied points differ")
            copies[owner] = (copy, raw)
        order = [p for p, n in paths.values()] + [header[1]]
        for _ in range(2):
            m.client_request(12, 38)
            _require(not m.history[-1] and ids(m, 96) == [11], "duplicate acknowledgement")
            _require(
                phase(m) == 4 and vec(m, m.gsm + 48) == header,
                "result moved before final acknowledgement",
            )
            _require(not set(order).intersection(a.freed), "early drop")
        m.client_request(11, 38)
        _require([p for p in a.freed if p in order] == order, "destruction order")
        due = 190 if wall else 207
        m.advance(due - 1)
        alive = ({71: 1, 74: 1}, {})
        _require(mask(m, a.tables) == before and life(m, a.tables) == alive, "premature settlement")
        m.advance(due)
        _require((mask(m, a.tables) != before) == wall, "wrong wall update")
        _require(
            life(m, a.tables) == (alive if wall else ({71: 0, 74: 0}, {71: due, 74: due})), "death ticks"
        )
        for owner, (p, raw) in copies.items():
            _require(
                m.rq(a.slot(owner) + 80) == p and p not in a.freed and raw == m.rd(p, len(raw)),
                ("function copy released or changed", owner),
            )

    _require(
        phase(m) == 5 and vec(m, m.gsm + 48) == (0, 8, 0) and triggers(m) == [(end, 1)],
        "end trigger or results",
    )
    _require(a.pending_event is None, "unfinished event borrow")
    _require(not a.scope and not a.live() and not a.queue and not a.borrowed(), "unbalanced room")
    marker = [a.copy_at_lookup[k] == p for k, (p, _) in copies.items()]
    _require(a.first_release is not None, "clock not observed")
    if a.original:
        _require(a.first_release == [(end, 1)] and all(marker), "original order changed")
    if end > 121:
        m.advance(end - 1)
        _require(phase(m) == 5 and triggers(m) == [(end, 1)], "early trigger")
    event_cut, rc_cut = len(a.events), len(a.changes)
    a.scope = "end_turn"
    m.advance(end)
    a.scope = None
    end_events = a.events[event_cut:]
    if a.original:
        step = [x for x in end_events if x[0] in (43, 49, 30)]
        if scenario == "hits":
            _require(step == [(30, 6, "", (), ())], "expected match end")
        else:
            _require(
                step
                == [(43, None, "R", (11, 13), ((11, 1), (13, -1)))] * (2 if wall else 1)
                + [(49, None, "R", (1, 13, 15), ((13, -1),)), (30, 2, "", (13,), ())],
                ("rotation publication", step),
            )
    _require(phase(m) == (6 if scenario == "hits" else 2), "next phase")
    _require(a.pending_event is None, "unfinished event borrow")
    _require(not triggers(m) and not a.live() and not a.borrowed() and not a.queue, "end of turn")
    return dict(
        history=m.history,
        publications=a.publications,
        keys=room_keys,
        shots=shots,
        points=[v[1] for v in copies.values()],
        before=before,
        after=mask(m, a.tables),
        ids=m.u32(m.ident),
        events=a.events[:event_cut],
        changes=a.changes[:rc_cut],
        end_events=end_events,
        end_changes=a.changes[rc_cut:],
        locks=a.locks,
        arcs=a.arcs,
        copy_ready=marker,
        trigger=a.first_release,
    )


def compare(actual, expected, previous=False):
    if previous:
        # Before the fix, events still agree. Detect the three earlier releases
        # as well as the late copies without relaxing any other output check.
        _require(
            actual["changes"] != expected["changes"] and not actual["trigger"], "old clock lifetime"
        )
        _require(actual["copy_ready"] == [False, False], "old copy timing")
        _require(len(actual["events"]) == len(expected["events"]), "old events")
        for old, ref in zip(actual["events"], expected["events"]):
            tag, target, held, live, borrowed = ref
            early = {35: {10}, 28: {1}, 36: {1}, 44: {1, 8, 11}}.get(tag, set())
            _require(
                old == (tag, target, held, tuple(k for k in live if k not in early), borrowed),
                ("unexpected old handles", old, ref),
            )
    for field, v in expected.items():
        if previous and field in ("events", "changes", "trigger", "copy_ready"):
            continue
        if field == "history":
            _require(len(actual[field]) == len(v), "pump count")
            for i, (a, b) in enumerate(zip(actual[field], v)):
                _require(a == b, ("serialized events at pump", i, len(a), len(b)))
        _require(actual[field] == v, ("mismatch", field))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check all cases (default)")
    parser.add_argument("--player", type=Path, help="Unstripped Linux player library")
    parser.add_argument("--previous", type=Path, help="Pre-fix library from 0ea169e4")
    args = parser.parse_args()
    if args.previous and not args.player:
        parser.error("--previous requires --player")
    orders = set()
    for seed, case in ((77, "hits"), (5, "hits"), (77, "wall"), (77, "missing"), (77, "empty")):
        wall = case == "wall"
        omit = case in ("missing", "empty")
        expected = play(Original(seed, wall, omit), case)
        order = tuple(x[1] for x in expected["shots"] if x[0] == "path")
        if case == "hits":
            orders.add(order)
        gc.collect()
        for path, previous in [(args.player, False), (args.previous, True)]:
            if not path or (previous and (seed, case) != (77, "hits")):
                continue
            p = PlayerRoom(path, seed)
            p.setup(wall, omit)
            compare(play(p, case), expected, previous)
            if previous:
                print("previous player rejected for late point copies and short manager lifetimes")
            del p
            gc.collect()
        print(
            seed,
            case,
            order,
            "pumps",
            len(expected["history"]),
            "events",
            sum(map(len, expected["history"])),
            "fire/execute count writes",
            len(expected["changes"]),
            "last pump count writes",
            len(expected["end_changes"]),
            "end",
            expected["trigger"][0][0],
        )
    _require(orders == {(71, 74), (74, 71)}, "expected both shooter orders")


if __name__ == "__main__":
    main()
