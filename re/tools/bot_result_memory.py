#!/usr/bin/env python3
"""Trace Linux bot winner insertion, comparison lifetimes, and movement between turns.

Run the client's real TurnInfo dispatch, native channel and Tick. Intercept spawn
and join and submit a pair of synthetic candidates, keeping the sender alive.
The second candidate always has a higher score. The two unequal inputs 3.0
and 3.0001 render identically and must enable obstacle carving.
"""

import argparse
import gc
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE

from bot_result_order import HIGH, Run, SHA256, check, pack, rows
from player_machine import DI, DX, SI, SP


# Name, soldier, value, hits, obstacle count, expected carving mode.
CASES = (
    ("empty", 101, 3.0, 1, 0, 0),
    ("miss", 102, 4.0, 1, 0, 0),
    ("rounded", 101, 3.0001, 1, 0, 1),
    ("obstacle", 101, 4.0, 1, 1, 1),
    ("no-hit", 101, 5.0, 0, 0, 1),
    ("negative", 101, 6.0, -1, 0, 1),
    ("clear", 101, 7.0, 1, 0, 0),
    ("identical", 101, 7.0, 0, 1, 1),
    ("other", 102, 5.0, 0, 0, 0),
)
TEXTS = ("request", "previous", "current")


class Receipt(Run):
    def __init__(self, path):
        super().__init__(path)
        m = self.m
        self.remember = {}
        self.fail = self.no_handle = False
        if self.player:
            formatter = m.pick("::MathFunction>::to_string_recursive")
            hasher = m.pick("::hash_one::<&u32>")
            site = m.one("__rustc::__rust_alloc")
            alloc = m.hooks[site]

            def observe(uc):
                ptr = alloc(uc)
                self.observe_alloc(uc, ptr, uc.reg_read(DI), uc.reg_read(SI))
                return ptr

            m.hooks[site] = observe
        else:
            formatter, hasher = 0x4EC160, 0x47DEC0
            check(m.rq(0x9BA630) == 0x528060)
            alloc = m.alloc

            def observe(n, align=16):
                ptr = alloc(n, align)
                if self.tracking and self.pending is not None:
                    size, alignment, ret = self.pending
                    self.pending = None
                    check(size == n or (alignment == 16 and n == size + alignment), ("alloc", size, alignment, n))
                    self.observe_alloc(m.uc, ptr, size, alignment, ret)
                return ptr

            m.alloc = observe
            m.trace(0x528060, self.before_alloc)
        for pc, fn in [(formatter, self.formatter), (hasher, self.hasher)]:
            m.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)
        m.uc.ctl_flush_tb()

    def before_alloc(self, u, pc):
        if self.tracking:
            check(self.pending is None, "nested allocation")
            self.pending = (u.reg_read(DI), u.reg_read(SI), self.m.rq(u.reg_read(SP)))

    def observe_alloc(self, u, ptr, size, align, ret=None):
        if not self.tracking:
            return
        pc = ret if ret is not None else self.m.rq(u.reg_read(SP))
        if (size, align) == (16, 8):
            check(not self.clone, "duplicate winner")
            if self.occupied:
                check(self.m.rq(self.slot_addr + 16) == self.prior, "prior winner was overwritten early")
                check(self.m.rd(self.slot_addr + 80, 1)[0] == self.flag, "late carving mode")
            self.clone = ptr
            self.record("clone", pc)
        elif (size, align) == (372, 16):
            self.record("reserve", pc)
        elif (size, align) == (8, 1):
            check(len(self.out) == len(self.text) + 1, ("string", self.out, self.text))
            self.text.append(ptr)
        else:
            raise AssertionError(("unexpected allocation", size, align, hex(pc)))

    def free(self, u):
        if self.tracking:
            m = self.m
            ptr, size, align = (u.reg_read(r) for r in (DI, SI, DX))
            ret = m.rq(u.reg_read(SP))
            if ptr in self.text:
                i = self.text.index(ptr)
                check((size, align) == (8, 1) and i > 0)
                check(m.rd(ptr, 4) == self.strings[i], (i, self.strings))
                flag = self.flag if self.legacy else self.remember[self.soldier][1]
                check(m.rd(self.slot_addr + 80, 1)[0] == flag, "carving toggle vs string release")
                self.record("free-" + TEXTS[i], ret)
            elif ptr == self.prior:
                check((size, align) == (16, 8))
                self.record("free-winner", ret)
            elif ptr == self.clone:
                raise AssertionError("retained winner was freed")
        super().free(u)

    def hasher(self, u, pc, n, data):
        if self.tracking:
            m = self.m
            check(u.reg_read(DI) == self.bot + 88, ("hasher", hex(u.reg_read(DI))))
            check(m.u32(u.reg_read(SI)) == self.soldier, "soldier key")
            self.record("hash", m.rq(u.reg_read(SP)))

    def formatter(self, u, pc, n, data):
        if self.tracking:
            m = self.m
            i = len(self.out)
            check(i < len(self.strings) and m.rq(u.reg_read(DX)) == 0, "top-level format")
            source = u.reg_read(SI)
            check(source == (self.slot_addr + 8 if i == 1 else self.payload),
                  (i, hex(source), hex(self.payload), self.slot_addr))
            check(m.rq(source + 8) == (self.prior if i == 1 else self.first), i)
            self.out.append(u.reg_read(DI))
            self.record(TEXTS[i], m.rq(u.reg_read(SP)))

    def spawn(self, u):
        m = self.m
        job = self.launcher.job(m, u) if self.player else m.rq(u.reg_read(SP) + 8)
        check(struct.unpack("<6I", m.rd(job + 104, 24)) == (7, self.soldier, 3, 10, 5, 5))
        check(m.rq(job + 32) == 600000)
        prior = self.remember.get(self.soldier)
        vector, flag = prior[:2] if prior else (pack(0, 8, 0), 0)
        check(m.rd(job + 40, 24) == vector, "population not moved to next turn")
        check(m.rd(job + 129, 1)[0] == flag, "stale carving mode")
        check(self.sender is None and m.rq(job) == 1)
        self.sender = m.alloc(16)
        m.wr(self.sender, m.rd(job, 16))
        self.channel = m.rq(job + 8)
        m.wr(u.reg_read(DI), pack(7, 0, 0))
        return u.reg_read(DI)

    def offer(self, value, hits, obstacles):
        m = self.m
        self.sent = {}

        def block(name, data):
            p = m.new(len(data), 8) if self.player else m.alloc(len(data))
            m.wr(p, data)
            self.sent[p] = (name, len(data))
            return p

        self.token = struct.pack("<Qd", 17, value)
        self.first = block("tokens0", self.token)
        second = block("tokens1", struct.pack("<Qd", 0, 0.0))
        self.data = (
            pack(1, self.first, 1) + struct.pack("<ddiI", 12.5, 10.0, hits, obstacles)
            + pack(1, second, 1) + struct.pack("<ddII", 500.0, 3.0, 0, 0)
        )
        self.payload = block("population", self.data)
        self.vec = pack(2, self.payload, 2)
        arg = m.alloc(24)
        m.wr(arg, self.vec)
        if self.player:
            self.send.inject(m, self.sender, self.channel, arg)
        else:
            out = m.alloc(24)
            self.invoke(self.send, out, self.sender, arg)
            check(m.rq(out) == HIGH, "channel send")

    def visit(self, u, pc, size, label):
        if self.tracking and label == "push":
            event = u.reg_read(SI)
            if self.m.rq(event) == HIGH + 34:
                check(self.m.rd(event + 8, 24) == pack(8, self.text[0], 4), "request text not moved")
            self.memory()
        super().visit(u, pc, size, label)

    def memory(self):
        m = self.m
        self.saved(self.occupied)
        found = rows(m, self.bot + 56, 88)
        check(len(found) == len(self.remember) + int(not self.occupied), "soldier count")
        [s] = [p for p in found if m.u32(p) == self.soldier]
        check(m.rd(s + 8, 24) == pack(1, self.clone, 1), "winner is not the retained clone")
        check(m.rd(s + 80, 1)[0] == self.flag, "carving mode")
        return s

    def case(self, row, previous=False, trace=False):
        name, soldier, value, hits, obstacles, self.flag = row
        self.legacy = previous
        m = self.m
        self.turn(soldier)
        self.occupied = soldier in self.remember
        self.pending, self.prior, self.clone, self.slot_addr = None, None, None, None
        request = f"{value:.2f}".encode()
        self.strings = [request]
        if self.occupied:
            [s] = [p for p in rows(m, self.bot + 56, 88) if m.u32(p) == soldier]
            self.slot_addr, self.prior = s, m.rq(s + 16)
            check(self.prior == self.remember[soldier][3], "winner was not retained")
            check(m.rd(s + 56, 24) == pack(0, 8, 0), "old population not empty")
            self.strings += [self.remember[soldier][2], request]
        self.offer(value, hits, obstacles)
        self.events, self.out, self.text = [], [], []
        m.wr(self.ev, pack(HIGH, 1))
        self.tracking = True
        try:
            self.invoke(self.tick, self.manager, self.ev)
        finally:
            self.tracking = False
        if trace:
            print(name, " ".join(f"{s}:{p:x}" for s, p, _ in self.events))
        check(self.pending is None and len(self.text) == len(self.strings), name)
        check(self.requests() == [(34, 7, request.decode()), (32, 7)], "queue")
        check(m.rq(self.slot) == self.idle and m.rq(self.rx) == 0, "worker not cleared")
        saved = self.memory()
        names = [s for s, _, _ in self.events if s != "reset-empty"]
        validate(names, name, self.occupied, previous)
        if not self.player:
            reference_sites(self.events, name)
        self.remember[soldier] = (m.rd(saved + 56, 24), self.flag, request, self.clone)
        self.invoke(self.pump, m.handler)
        return names


def reference_sites(events, name):
    """Pin caller return addresses, including the two comparison branches."""
    sites = [(event, pc) for event, pc, _ in events]
    expected = [("poll", 0x3F99E0), ("request", 0x47872C)]
    if name != "empty":
        expected.append(("hash", 0x47875B))
    if name in ("empty", "miss"):
        expected.extend([("clone", 0x478856), ("hash", 0x43E52B)])
        if name == "empty":
            expected.append(("reserve", 0x48AAF5))
    else:
        equal = name in ("rounded", "identical")
        expected.extend([
            ("previous", 0x4789B8), ("current", 0x4789E1),
            ("free-current", 0x478AED if equal else 0x478A2B),
            ("free-previous", 0x478B08 if equal else 0x478A55),
            ("clone", 0x478B7C), ("free-winner", 0x478BEC),
        ])
    check(sites[:len(expected)] == expected, (name, sites, expected))
    check([pc for label, pc in sites if label.startswith("push")] == [0x478CFE, 0x478D37])


def validate(names, name, occupied, previous):
    expected = ["poll", "request"]
    duplicate = ["clone", "free-winner"]
    release = ["free-current", "free-previous"]
    if occupied:
        expected += ["hash", "previous", "current"]
        expected += duplicate + release if previous else release + duplicate
    elif name == "empty":
        expected += ["hash", "reserve", "clone"] if previous else ["clone", "hash", "reserve"]
    else:
        expected += ["hash", "clone"] if previous else ["hash", "clone", "hash"]
    expected += ["borrow", "push34", "release", "borrow", "push32", "release", "take", "join"]
    if not occupied:
        expected += ["tokens0", "tokens1", "population"]
    expected += ["rx", "clear"]
    check(names == expected, (name, names, expected))


def suite(path=None, previous=False, trace=False):
    run = Receipt(path)
    result = [run.case(case, previous, trace) for case in CASES]
    print("previous" if previous else "player" if path else "reference " + SHA256, len(result))
    del run
    gc.collect()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    baseline = suite(trace=args.trace)
    for path in args.previous:
        legacy = suite(path, previous=True, trace=args.trace)
        check(all(new != old for new, old in zip(baseline, legacy)), "missing historical difference")
    for path in args.player:
        check(suite(path, trace=args.trace) == baseline, "changed event order")


if __name__ == "__main__":
    main()
