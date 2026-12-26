"""Paired Linux Unicorn runs, one real constructor + its registered callbacks per case."""

import argparse
import json
import struct
from pathlib import Path
from hashlib import sha256
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from player_machine import Machine, DI, SI, DX, IP, SP
from linux_oracle import LinuxOracle
from manager_callbacks import handler_inputs, seed_map, sync_pair

TOP = 1 << 63
BUSY = (1 << 64) - 1
REF = Path(".reference/game/libgraphwarrust.so")
FIX = Path("re/fixtures")
ANCHORS = {"Name": (0x519100, 0x519350, 60, 32), "Rank": (0x454F30, 0x455090, 67, 8)}


def wq(m, a, v):
    m.wr(a, struct.pack("<Q", v))


def location(m, a):
    ptr, n, row, col = struct.unpack("<QQII", m.rd(a, 24))
    assert 0 < n < 200
    return f"{m.rd(ptr, n).decode()}:{row}:{col}"


class Probe:
    def __init__(self, path, reference):
        m = self.m = Machine(path, reference=reference)
        self.reference = reference
        if reference:
            assert m.rq(0x9BAC98) == 0x3C2530
            self.borrow, self.panic, self.fmt = 0x9252F0, 0x925660, None
            qadd = 0x3D3530
        else:
            self.borrow = m.one("core::cell::panic_already_borrowed")
            self.panic, self.fmt = [
                m.one("core::panicking::" + name) for name in ("panic", "panic_fmt")
            ]
            qadd = m.pick("::GraphwarEventQueue>::add_event")
        for pc in (self.borrow, self.panic, self.fmt):
            if pc:
                m.uc.hook_add(UC_HOOK_CODE, self.trap, begin=pc, end=pc)
        m.uc.hook_add(UC_HOOK_CODE, self.add, begin=qadd, end=qadd)
        self.events = []
        self.container_hook = None

    def trap(self, u, pc, *_):
        m = self.m
        a, b, c, sp = [u.reg_read(r) for r in (DI, SI, DX, SP)]
        if pc == self.borrow:
            label, loc = "borrow", location(m, a)
        else:
            if pc == self.fmt:
                assert b & 1
                b >>= 1
            assert 0 < b < 100
            label, loc = m.rd(a, b).decode(), location(m, c)
        self.stop = label, loc, hex(m.rq(sp) - 6)
        u.reg_write(IP, m.RET_SENTINEL)  # no guest unwind, inspect at panic entry

    def add(self, u, pc, *_):
        m = self.m
        assert u.reg_read(DI) == self.q + 24 and m.rq(self.q + 16) == BUSY
        assert m.rq(self.rc + 16) == BUSY
        assert m.rq(u.reg_read(SI)) == TOP + self.tag
        self.adds += 1

    def build(self, owner, state=BUSY):
        m = self.m
        if self.container_hook is not None:
            m.uc.hook_del(self.container_hook)
        new, setter, self.tag, self.width = ANCHORS[owner]
        full = f"Graphwar{owner}Manager"
        if not self.reference:
            new, setter = [m.pick(f"::{full}>::{s}") for s in ("new", "set_" + owner.lower())]
        self.setter = setter
        h, q, c = handler_inputs(m)
        # Explicitly register the wrapped ring allocation, so real VecDeque growth is checked.
        wq(m, q + 32, m.new(16 * 72, 8))
        wq(m, c + 16, state if state is not None else 0)
        if state is None:
            wq(m, c, 0)
            wq(m, c + 8, 1)
        self.ctouches = []
        self.container_hook = m.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
            lambda u, access, addr, sz, value, data: self.ctouches.append((access, addr - c, sz)),
            begin=c,
            end=c + 71,
        )
        rc = self.rc = m.invoke(new, h, q, c)
        self.t, self.q = rc + 48, q
        assert m.rd(rc, 48) == struct.pack("<6Q", 1, 4, 0, rc, q, c)
        assert m.rq(rc + 72) == 0 and not self.ctouches
        self.calls = {}
        for e in LinuxOracle.buckets(m, h + 8, 56):
            key = {5: "send", 14: "remove"}[m.rq(e)]
            (p,) = LinuxOracle.buckets(m, e + 8, 24)
            env, vt = m.rq(p + 8), m.rq(p + 16)
            assert m.rq(env) == rc
            self.calls[key] = (m.rq(vt + 32), env)
        assert len(self.calls) == 2
        if self.reference:
            assert {k: v[0] for k, v in self.calls.items()} == sync_pair(full, "linux")
        self.buf = m.alloc(72)
        self.stop = None
        if owner not in self.events:
            self.events.append(owner)
            print(
                owner,
                "ctor,set,send,remove",
                *(hex(p) for p in [new, setter, self.calls["send"][0], self.calls["remove"][0]]),
            )

    def string(self, p):
        m = self.m
        cap, ptr, n = struct.unpack("<3Q", m.rd(p, 24))
        assert ptr and n <= cap and (not cap or m.blocks.get(ptr) == (cap, 1))
        return m.rd(ptr, n).decode(), cap, ptr

    def table(self):
        m = self.m
        rows = []
        for p in LinuxOracle.buckets(m, self.t, self.width):
            rows.append(
                (m.u32(p), *self.string(p + 8)) if self.tag == 60 else (m.u32(p), m.u32(p + 4))
            )
        assert len(rows) == m.rq(self.t + 24)
        return rows

    def step(
        self, op, k=0, value=None, *, wrong=False, expected=None, staged=False, spare=17, dead=False
    ):
        m, q, rc = self.m, self.q, self.rc
        wq(m, q + 80, int(staged))
        before = self.table()
        flags = m.rd(rc, 24) + m.rd(q, 24)
        self.stop, self.adds = None, 0
        if op == "set":
            if self.tag == 60:
                s = value.encode()
                cap = len(s) + spare
                ptr = m.new(cap, 1) if cap else 1
                m.wr(ptr, s)
                m.wr(self.buf, struct.pack("<3Q", cap, ptr, len(s)))
                args = self.setter, rc + 24, k, self.buf
            else:
                args = (
                    self.setter,
                    rc + 24,
                    k,
                    int(value is not None),
                    value if value is not None else 0xDEADBEEF,
                )
            wq(m, rc + 16, BUSY)  # &mut self held by caller
        else:
            tag = 5 if (op == "send") != wrong else 14
            m.wr(self.buf, struct.pack("<QI", TOP + tag, k).ljust(72, b"\0"))
            args = (*self.calls[op], self.buf)
        m.invoke(*args)
        after = self.table()
        assert not self.ctouches
        if expected:
            assert self.stop and self.stop[0] in expected, (args, self.stop, expected)
            assert self.adds == 0 and m.rq(q + 48) == m.rq(q + 72) == 0
            assert m.rd(q, 24) == flags[24:]
            if op != "set":
                assert before == after
            if op == "set" and self.tag == 60:
                (stored,) = [p for p in after if p[0] == k]
                assert stored[:3] == (k, value, len(s)) and stored[3] != ptr
                assert ptr in m.blocks
                assert all(p[3] not in m.blocks for p in before if p[0] == k and p[2])
            return self.stop
        assert self.stop is None, self.stop
        if op == "set":
            wq(m, rc + 16, 0)
        assert flags == m.rd(rc, 24) + m.rd(q, 24)
        assert m.rq(q + (48 if staged else 72)) == 0
        src = q + 56 if staged else q + 24
        nfield = q + 72 if staged else q + 48
        n = m.rq(nfield)
        assert n == self.adds and n <= m.rq(src)
        emitted = []
        for i in range(n):
            pos = i if staged else (m.rq(q + 40) + i) % m.rq(src)
            p = m.rq(src + 8) + pos * 72
            assert m.rq(p) == TOP + self.tag, (self.tag, hex(m.rq(p)))
            if self.tag == 60:
                emitted.append((m.u32(p + 32), *self.string(p + 8)))
            else:
                flag, rank, key = struct.unpack("<III", m.rd(p + 8, 12))
                assert flag in (0, 1)
                emitted.append((key, rank if flag else None))
        if dead:
            assert before == after and not emitted
        elif op == "set":
            assert emitted == ([(k, value, cap, ptr)] if self.tag == 60 else [(k, value)])
            assert [r[:2] for r in after if r[0] == k] == (
                [(k, value)] if value is not None else []
            )
            if self.tag == 60:
                (row,) = [r for r in after if r[0] == k]
                assert row[2] == len(s) and (not cap or row[3] != ptr)
        elif op == "send":
            assert before == after
            if self.tag == 60:
                assert [r[:3] for r in before] == [r[:3] for r in emitted]
                assert all(not a[2] or a[3] != b[3] for a, b in zip(before, emitted, strict=True))
            else:
                assert before == emitted
        else:
            assert not emitted and [r for r in before if r[0] != k] == after
        if self.tag == 60:
            if op in ("set", "remove") and not dead:
                assert all(p[3] not in m.blocks for p in before if p[0] == k and p[2])
            for _, _, cap, ptr in emitted:
                if cap:
                    m.discard(ptr, cap, 1)
            emitted, after = [[r[:3] for r in data] for data in (emitted, after)]
        wq(m, nfield, 0)
        return after, emitted

    def run(self, owner):
        m = self.m
        self.build(owner)
        names = owner == "Name"
        if not names:
            seed_map(m, m, self.t, 8, {})
        trace = []
        if names:
            fixture = [
                json.loads(r) for r in (FIX / "name_manager_truth.jsonl").read_text().splitlines()
            ]
            for r in fixture:
                op = "send" if r["op"] == "replay" else r["op"]
                tab, events = self.step(op, r["player"] or 0, r["name"])
                assert [list(p) for p in sorted(tab)] == r["table"]
                assert [list(p) for p in sorted(events)] == r["queued"]
                trace.append((tab, events))
        else:
            (fixture,) = [
                r["steps"]
                for r in map(
                    json.loads, (FIX / "appearance_sync_truth.jsonl").read_text().splitlines()
                )
                if r["owner"] == "GraphwarRankManager"
            ]
            for r in fixture:
                op = "set" if r["op"] == "rank" else r["op"]
                tab, events = self.step(op, r["key"], r["value"])
                assert [[67, *e] for e in events] == r["emitted"]
                assert [len(tab)] == r["sizes"]
                trace.append((tab, events))
        assert not self.table()
        init = "甲\0乙" if names else 0
        change = "" if names else 0xFFFFFFFF
        self.build(owner, None)
        for stage in (False, True):
            for alt in (init, init, change, change, init):
                trace.append(self.step("set", 7, alt, staged=stage, spare=0))
            for k in range(35):
                trace.append(self.step("set", k, f"{k}名" if names else k, staged=stage))
            trace.append(self.step("send", wrong=True, staged=stage))
            trace.append(self.step("send", staged=stage))
            for k in range(35):
                trace.append(self.step("remove", k, staged=stage))
            if not names:
                trace += [self.step("set", 0, None, staged=stage) for _ in range(2)]
        self.build(owner)
        for op in ("send", "remove"):
            wq(m, self.rc, 0)
            wq(m, self.rc + 8, 2)
            trace.append(self.step(op, wrong=True, dead=True))
        errors = []
        for busy in (1, BUSY):
            self.build(owner, 1)
            wq(m, self.q + 16, busy)
            trace.append(self.step("send"))
            self.build(owner, 1)
            self.step("set", 7, init)
            wq(m, self.q + 16, busy)
            trace.append(self.step("remove", 7))
            for what in ("send", "set", "clear", "manager-send", "manager-remove"):
                if names and what == "clear":
                    continue
                self.build(owner, 1)
                self.step("set", 7, init)
                wq(m, (self.rc if what.startswith("manager") else self.q) + 16, busy)
                op = "set" if what == "clear" else what.split("-")[-1]
                err = self.step(op, 7, change if what != "clear" else None, expected=["borrow"])
                if op == "set":
                    assert [e[:2] for e in self.table()] == (
                        [(7, change)] if what != "clear" else []
                    )
                errors.append((what, err))
        self.build(owner)
        self.step("set", 7, init)
        bad = self.step(
            "remove", 7, wrong=True, expected=["explicit panic", "expected EntityRemoved"]
        )
        print(
            "cases",
            len(trace),
            "fixture",
            len(fixture),
            "emissions",
            sum(len(e) for _, e in trace),
            "sha256",
            sha256(
                json.dumps(trace, ensure_ascii=False, separators=(",", ":")).encode()
            ).hexdigest(),
        )
        print("borrow trap", len(errors), errors[: len(errors) // 2])
        print("wrong tag", bad)
        return trace, [(kind, r[0]) for kind, r in errors], bad[0]


if __name__ == "__main__":
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--check", action="store_true", required=True)
    compare = arg.add_mutually_exclusive_group(required=True)
    compare.add_argument("--player", type=Path)
    compare.add_argument("--previous", type=Path, help="Expect the former NameInfo diagnostic")
    opts = arg.parse_args()
    if not __debug__:
        arg.error("do not disable Python asserts")
    runs = []
    for original, path in [(True, REF), (False, opts.player or opts.previous)]:
        p = Probe(path, original)
        runs.append({o: p.run(o) for o in ANCHORS})
    for o in ANCHORS:
        a, b = [r[o] for r in runs]
        assert a[:2] == b[:2], o
        assert a[2] == "explicit panic"
        expected = "expected EntityRemoved" if o == "Name" and opts.previous else a[2]
        assert b[2] == expected, (o, b[2], expected)
        print(o, "semantic rows, replay order and borrow outcomes match")
