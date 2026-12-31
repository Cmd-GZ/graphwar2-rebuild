#!/usr/bin/env python3
"""Run real Linux replay frames and Tick subscriptions under one TLS seed.

Populate effects through the client receiver. Hold the clock either on
entry to the replay operation, or only during EffectManager::tick. Trap
borrow errors at the panic entry without unwinding. All input is synthetic.
Use --strict-clock to require the Linux order and values of guest loads
and borrow stores, including their positions among callbacks and erasures.
"""

import argparse
import gc
import struct
from collections import Counter
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

import replay_injection_scope as replay
from linux_oracle import LinuxOracle, _require as check
from player_machine import DI, IP, SP
from replay_injection_scope import Client, MASK, TESTS, U32, writeq

MAX_READERS = (1 << 63) - 1
# Values in the Tick subscription map, with the effect callback first, fifth or last.
ORDERS = {
    4: (54, 3, 37, 51, 60, 50),
    77: (3, 50, 37, 51, 54, 60),
    1: (60, 3, 37, 50, 51, 54),
}
FRAME = next(t for t in TESTS if t.name == "frame")
CATCH = next(t for t in TESTS if t.name == "empty-catch-up")
LATE = replace(CATCH, name="late", clock=3599, until=3602)
DRAIN = replace(CATCH, name="drain")
# Expirations at 1 through 5 after u32 addition, or ordinary 3600..3622 and one wrap.
WRAPPED = tuple((i - 3599) & U32 for i in range(5))
NORMAL = (*range(23), U32)
INSIDE = {"reader": 1, "writer": MASK, "near-limit": MAX_READERS - 1, "limit": MAX_READERS}


class SingleTLS(Client):
    def invoke(self, addr, *args, **kwargs):
        if addr == 0x517690:
            # See result_lifetime_oracle. Retain the original RandomState helpers.
            for pc in (0x3E6260, 0x47B5B0, 0x45E360):
                del self.hook_funcs[pc]
            tls = self.alloc(65536)

            def resolve(u):
                off = self.rq(u.reg_read(DI) + 8)
                check(off < 65536, "TLS offset")
                return tls + off

            self.hook(0x94ECD0, resolve)
        return self.invoke_sparse(addr, *args)


class Trial(replay.Run):
    def __init__(self, path, seed, case, starts, hold):
        self.hold = hold
        self.starts = starts
        self.seed = seed
        self.initial = {
            100 + i: struct.pack("<ddIB", 1.5 + i, -2.125, start, i % 4)
            for i, start in enumerate(starts)
        }
        # Only change guest initialization. Use unmodified replay entry points, queues and traps.
        with patch.object(replay, "Client", SingleTLS):
            data = replace(case, busy=hold if hold.startswith("tick-") else "")
            super().__init__(path, data, seed=seed)

        m = self.m
        [row] = [a for a in LinuxOracle.buckets(m, m.handler + 8, 56) if m.rq(a) == 0]
        check((m.rq(row + 40), m.rq(row + 48)) == (seed + 4, 45678), "Tick map seed")
        callbacks = {}
        for a in LinuxOracle.buckets(m, row + 8, 24):
            index = m.u32(a)
            owner = {37: self.s, 54: self.fx - 24}.get(index)
            if owner:
                check(m.rq(m.rq(a + 8)) == owner, ("weak callback", index))
            callbacks[m.rq(m.rq(a + 16) + 32)] = index
        self.order = tuple(callbacks.values())
        check(self.order == ORDERS[seed], ("Tick map order", seed, self.order))
        if self.player and m.legacy:
            clock, state = self.weak_targets["T"], self.weak_targets["S"]
            effect = m.one(replay.arm_owner("GraphwarEffectManager") + "::tick")
        elif self.player:
            weak = "::GraphwarModuleContainer>::get_module_wk::<gw2_rebuild::graphwar_"
            clock = m.pick(weak + "tick_handler::GraphwarTickHandler>")
            state = m.pick(weak + "game_state_manager::GraphwarGameStateManager>")
            effect = m.pick("::GraphwarEffectManager>::tick")
        else:
            clock, state, effect = 0x46D040, 0x46C7C0, 0x519D80
        code = Cs(CS_ARCH_X86, CS_MODE_64).disasm(m.rd(effect, 1024), effect)
        ret = next(i.address for i in code if i.mnemonic == "ret")

        self.events = []
        self.active = None
        self.reads = []
        self.transitions = []
        self.accesses = []
        self.tables = []
        for pc, label in {**callbacks, effect: "enter", ret: "leave", clock: "Tw", state: "Sw"}.items():
            m.uc.hook_add(UC_HOOK_CODE, self.entry_hook, user_data=label, begin=pc, end=pc)
        for p, label in ((self.h, "T"), (self.s, "S"), (self.fx - 24, "F")):
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.strong, user_data=label, begin=p, end=p)
        for p, label in ((self.h + 16, "borrow"), (self.h + 88, "clock"), (self.fx + 48, "len")):
            m.uc.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.observe, user_data=label, begin=p, end=p
            )
        # retain never moves or adds entries. Track start_tick by the original bucket.
        for a in LinuxOracle.buckets(m, self.fx + 24, 32):
            m.uc.hook_add(UC_HOOK_MEM_READ, self.start, user_data=m.u32(a), begin=a + 24, end=a + 24)
        m.uc.ctl_flush_tb()

    def make_player(self):
        # Run setup before the replay-specific remote delivery hooks are attached.
        m = self.m
        self.fx = m.managers[14]
        if self.player:
            m.modules = self.client + 64
            if m.legacy:
                targets = replay.legacy_getters(m, self.modules, self.h, self.s, weak_at=m.modules)
                self.weak_targets = {role: pc for pc, role in targets.items()}
        for eid, value in self.initial.items():
            m.step(44, value[:16] + struct.pack("<I", eid) + value[16:])
        self.initial_order = self.rows()
        check(dict(self.initial_order) == self.initial, "remote EffectInfo data")
        super().make_player()

    def rows(self):
        m = self.m
        items = tuple((m.u32(a), m.rd(a + 8, 21)) for a in LinuxOracle.buckets(m, self.fx + 24, 32))
        check(len(items) == m.rq(self.fx + 48) == len(dict(items)), "effect map length")
        return items

    def entry_hook(self, u, pc, size, label):
        m = self.m
        if label == "enter":
            check(self.active is None and u.reg_read(DI) == self.fx)
            check(m.rq(self.fx - 24) == 2 and m.rq(self.fx - 8) == MASK, "effect owner")
            check(m.rq(self.h + 16) == 0, "caller kept the clock borrowed")
            self.active = u.reg_read(SP)
            self.transitions.append([])
            self.reads.append([])
            self.accesses.append([])
            # A controlled extra holder, removed just before the callee returns.
            if self.hold in INSIDE:
                writeq(m, self.h + 16, INSIDE[self.hold])
        elif label == "leave":
            check(self.active == u.reg_read(SP), "callback return")
            check(self.snapshot() == (2, 2, 0, INSIDE.get(self.hold, 0), 0), "clock not restored")
            tick = m.u32(self.h + 88)
            want = tuple(
                (k, v) for k, v in self.initial_order if ((self.starts[k - 100] + 3600) & U32) > tick
            )
            check(self.rows() == want, ("effect retention", tick))
            self.tables.append(tuple(k for k, _ in want))
            if self.hold in INSIDE:
                writeq(m, self.h + 16, 0)
            self.active = None
        elif label in ("Sw", "Tw"):
            check(m.rq(u.reg_read(DI)) == self.modules, "weak registry")
            check((label == "Tw") == (self.active is not None), "lookup outside callback")
        self.events.append(label)

    def strong(self, u, access, p, size, value, label):
        check(size == 8 and abs(self.m.rq(p) - value) == 1, "Rc transition")
        self.events.append((label, value))

    def write(self, u, kind, loc, width, value, label):
        super().write(u, kind, loc, width, value, label)
        if label in ("clock", "tick", "q", "Y", "Z"):
            self.events.append((label, value))

    def start(self, u, access, p, size, value, eid):
        if self.active is not None:
            check(size == 4 and self.m.u32(p) == self.starts[eid - 100], "bucket start_tick")
            self.accesses[-1].append((len(self.events), "start", eid, self.m.u32(p)))

    def observe(self, u, access, p, size, value, label):
        if self.active is None:
            return
        check(size == (4 if label == "clock" else 8), ("access width", label, size))
        if access == UC_MEM_READ:
            self.reads[-1].append((label, u.reg_read(IP)))
            field = self.m.u32(p) if size == 4 else self.m.rq(p)
            self.accesses[-1].append((len(self.events), label, field))
        elif label == "borrow":
            self.transitions[-1].append(value & MASK)
            self.accesses[-1].append((len(self.events), "store", value & MASK))
        elif label == "len":
            self.events.append(("len", value))
        else:
            check(False, "clock modified by effect listener")

    def evaluate(self, trace):
        x = self.run()
        panic = x["panic"]
        t, hold = self.data, self.hold
        frame = t.op == "process"
        trigger = hold in ("writer", "limit")
        blocked = hold == "tick-w" or (hold == "tick-r" and not frame)
        expected = None
        if hold == "tick-w":
            expected = ("shared", replay.PLAYER, 78, 40) if frame else ("shared", replay.PLAYER, 234, 28)
        elif blocked:
            expected = replay.BORROW
        elif trigger:
            expected = ("shared", "src/graphwar_effect_manager.rs", 104, 41)
        check((panic and panic[:2]) == (expected and expected[:2]), ("panic class", t, hold, panic))
        if not self.player and panic:
            check(panic[:4] == expected, ("Linux Location", panic))
        calls = () if frame or blocked else self.order * 3
        if trigger:
            calls = self.order[: self.order.index(54) + 1]
        check(tuple(e for e in self.events if type(e) is int) == calls, "Tick subscriber order")
        check(self.events.count("Tw") == calls.count(54) == len(self.reads), "effect clock lookups")
        check(self.events.count("Sw") == (2 if frame and not blocked else 0), "state lookups")
        check((self.active is not None) == trigger, "unexpected callback termination")
        if frame or panic:
            check(self.rows() == self.initial_order, "mutated effect table")
        if not panic:
            check(x["end"] == (1, 1, 0, int(hold == "tick-r"), 0), "held at exit")
            if frame:
                replay.verify(t, x)
            else:
                check(x["result"][:3] == (None, t.until, t.until) and len(self.tables) == 3)
        for j, reads in enumerate(self.reads):
            fields = [f for f, _ in reads]
            keys = self.tables[j - 1] if j else tuple(k for k, _ in self.initial_order)
            n = len(keys)
            tick = (t.clock + j + 1) & U32
            io = self.accesses[j]
            check(io[0][1:] == ("borrow", INSIDE.get(hold, 0)), ("borrow word", io))
            check(self.events[io[0][0] - 1] == ("T", 3), "missing temporary clock Rc")
            if trigger:
                check(fields == ["borrow"] and len(io) == 1, "failed borrow accessed table")
            else:
                check(fields[:2] == ["borrow", "len"], "borrow before effect table")
                check([a[2] for a in io if a[1] == "len"] == [n], ("map length", io))
                ticks = [a[2] for a in io if a[1] == "clock"]
                check(bool(ticks) == bool(n) and all(v == tick for v in ticks), ("clock", tick, io))
                check(tuple(a[2] for a in io if a[1] == "start") == keys, ("bucket order", io))
            if not self.player:
                expected_reads = [("borrow", 0x519DB5)]
                if not trigger:
                    expected_reads.append(("len", 0x519DC3))
                    if n:
                        expected_reads.append(("clock", 0x519DD4))
                        check([a[1] for a in io[:3]] == ["borrow", "len", "clock"], "late clock")
                check(reads == expected_reads and not self.transitions[j], ("original reads", reads))
        raw = ([sum(k == "clock" for k, _ in r) for r in self.reads], self.transitions, self.accesses)
        if trace:
            print(
                "player" if self.player else "Linux",
                t.name,
                self.seed,
                self.order,
                len(self.starts),
                hold,
                "panic",
                panic,
                "calls",
                calls,
                "remaining",
                list(map(len, self.tables)),
                "clock",
                raw[:2],
            )
            print("  named lookups", x["lookups"], "sequence", self.events)
            if self.reads:
                print("  reads", [(n, hex(pc)) for n, pc in self.reads[0]])
                print("  accesses (event index, field, values)", self.accesses)
        normalized = (
            self.initial_order,
            self.events,
            self.tables,
            self.rows(),
            x["result"],
            x["times"],
            x["end"],
            x["dispatches"],
            x["changes"],
            x["edges"],
            panic and (panic[:2], panic[-1]),
        )
        return normalized, raw


def cases(drain=False):
    matrix = [(FRAME, ()), (FRAME, WRAPPED), (CATCH, ()), (CATCH, WRAPPED), (LATE, NORMAL)]
    if drain:
        matrix.append((DRAIN, WRAPPED[:1]))
    for case, starts in matrix:
        for hold in ("free", "tick-r", "tick-w"):
            yield case, starts, hold
        if case != FRAME:
            for hold in INSIDE:
                yield case, starts, hold


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, help="Unstripped release player")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--strict-clock", action="store_true", help="Reject clock access differences")
    parser.add_argument("--drain", action="store_true", help="Also expire the last item on tick one")
    args = parser.parse_args()
    if args.strict_clock and not args.player:
        parser.error("--strict-clock requires --player")
    if not __debug__:
        raise SystemExit("Run without -O for upstream machine checks")
    stats = Counter()
    for seed in ORDERS:
        for case, starts, hold in cases(args.drain):
            ref, raw = Trial(None, seed, case, starts, hold).evaluate(args.trace)
            stats[case.name] += 1
            stats["trapped"] += int(bool(ref[-1]))
            stats["listeners"] += len(raw[0])
            stats["Linux tick reads"] += sum(raw[0])
            stats["bucket reads"] += sum(a[1] == "start" for io in raw[2] for a in io)
            gc.collect()
            if args.player:
                other, instructions = Trial(args.player, seed, case, starts, hold).evaluate(args.trace)
                check(ref == other, (case.name, seed, hold, "semantics", ref, other))
                stats["matched"] += 1
                stats["clock read counts differ"] += raw[0] != instructions[0]
                stats["borrow writes differ"] += raw[1] != instructions[1]
                stats["player tick reads"] += sum(instructions[0])
                stats["player borrow writes"] += sum(map(len, instructions[1]))
                stats["access traces differ"] += raw[2] != instructions[2]
                gc.collect()
    check(
        (stats["frame"], stats["empty-catch-up"], stats["late"], stats["drain"], stats["trapped"])
        == (18, 42, 21, 21 if args.drain else 0, 54 if args.drain else 42),
        "test matrix",
    )
    check(not args.player or stats["matched"] == (102 if args.drain else 81), "paired checks")
    print(dict(stats))
    check(not args.strict_clock or not stats["access traces differ"], "clock access traces differ")


if __name__ == "__main__":
    main()
