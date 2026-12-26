#!/usr/bin/env python3
"""Observe the Linux 2.0.60 AI's Arc, lock and buffer lifetimes.

Run with --check. Add --trace for the exact instruction sequence.
Lower case denotes the managers' source handles, upper case their snapshots.
M = mask, F = functions, P = positions, L = life, R = turn, T = teams.
"""

import struct
import argparse

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.x86_const import (
    UC_X86_REG_RAX as AX,
    UC_X86_REG_RDI as DI,
    UC_X86_REG_RDX as DX,
    UC_X86_REG_RIP as IP,
    UC_X86_REG_RSI as SI,
    UC_X86_REG_RSP as SP,
)

from evolution_search_oracle import Search
from evolutionator_oracle import Evolutionator, cases

ALLOC_RET = dict(zip((0x51EBE8, 0x51ED11, 0x51EE67, 0x51F068, 0x51F25F, 0x51F3F2), "MFPLRT"))
CALLS = {
    0x3C3107: "releaseSample",
    0x3C3229: "releaseSkip",
    0x479845: "copyCells",
    0x479DFA: "writeTask",
    0x51A8C7: "copyFormula",
    0x438D20: "spawn",
    0x51EB90: "new",
    0x51EC71: "copyF",
    0x51EDC7: "copyP",
    0x51EF16: "copyL1",
    0x51EF41: "copyL2",
    0x51F1C9: "copyR",
    0x51F352: "copyT",
    0x51B440: "normal",
    0x51D080: "ode",
    0x51A750: "score",
    0x497410: "clear",
    0x51A93D: "insert",
    0x3C2BC0: "solve",
    0x3C2530: "sample",
    0x3C2D89: "push",
    0x3C472E: "append",
    0x3C475C: "discard",
    0x51A9A7: "consume",
    0x3F27D0: "send",
    0x47D9F0: "dropAI",
    0x47D6A0: "dropCalc",
    0x402C20: "dropTx",
}


def same(got, expected):
    if got != expected:
        raise ValueError(f"{got!r} != {expected!r}")


class Lifetime:
    def observe(self, job):
        self.log, self.peers, self.pointers, self.events_log = [], {}, {}, []
        self.holds = []
        if job:
            for name, key in zip("mplrft", ("Obstacle", "PlanePos", "Life", "Turn", "Function", "Team")):
                self.watch(self.arcs["Graphwar" + key + "Manager"], name)
        for pc in (*ALLOC_RET, *CALLS, 0x528070, 0x51F51F):
            self.trace(pc, self.record)

    def watch(self, ptr, name):
        same(ptr in self.peers, False)
        self.peers[ptr] = name
        self.pointers[name] = ptr
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.change, user_data=(ptr, name), begin=ptr, end=ptr + 19)

    def change(self, uc, op, addr, width, value, src):
        p, name = src
        if addr == p:
            self.log.append((uc.reg_read(IP), f"{name}:{value}"))
        # Ignore initialization stores of a newly-allocated Mutex and its padding.
        if addr == p + 16 and not (name.isupper() and 0x51EB90 <= uc.reg_read(IP) < 0x51F455):
            same(width, 4)
            same(value in (0, 1), True)
            if value:
                same(name in self.holds, False)
                self.holds.append(name)
            else:
                same(self.holds.pop(), name)
            self.log.append((uc.reg_read(IP), name + ("+" if value else "-")))

    def record(self, uc, pc):
        if pc in ALLOC_RET:
            ptr, name = uc.reg_read(AX), ALLOC_RET[pc]
            same(self.holds, [] if name == "M" else [name.lower()])
            self.watch(ptr, name)
            self.log.append((pc, f"alloc{name}:{self.sizes[ptr]}"))
        elif pc == 0x51F51F:
            obj = self.ai
            offsets = (0, 8, 16, 32, 40, 48, 56, 64, 72)
            same("".join(self.peers[self.rq(obj + i)] for i in offsets), "FTPMPLRFT")
            same(self.rd_f64(obj + 24), 0.01)
            same(self.rd(obj + 80, 4), bytes([0, self.mode0, not self.through, self.through]))
            same(struct.unpack("<IBB", self.rd(obj + 88, 6)), (self.limit, self.mode0, self.through))
            same(self.rd(self.pointers["M"] + 24, 24), self.moved)
        elif pc == 0x528070:
            arg = uc.reg_read(DI)
            if arg in self.peers:
                same(uc.reg_read(SI), self.sizes[arg])
                self.log.append((pc, "free" + self.peers[arg]))
            elif hasattr(self, "moved") and arg == struct.unpack("<3Q", self.moved)[1]:
                same(uc.reg_read(SI), 600000)
                self.log.append((pc, "freeCells"))
        else:
            self.log.append((pc, CALLS[pc]))
            if pc == 0x51EB90:
                self.ai, self.moved = uc.reg_read(DI), self.rd(uc.reg_read(SI), 24)
                stack = uc.reg_read(SP)
                self.mode0, self.limit, self.through = [self.u32(stack + i) for i in (16, 24, 32)]
                if "m" in self.pointers:
                    same(self.moved, self.rd(self.closure + 16, 24))
                    same(self.rq(self.closure + 24), self.cells_copy)
                    same(self.cells_copy != self.mask_ptr, True)
            elif pc == 0x479845:
                same(uc.reg_read(SI), self.mask_ptr)
                same(uc.reg_read(DX), 600000)
                self.cells_copy = uc.reg_read(DI)
            elif pc == 0x3C2BC0:
                same(uc.reg_read(SI), self.ai + 24)
            elif pc == 0x3C2530:
                same(self.holds, ["F", "P", "T"])
                self.formula = self.rq(uc.reg_read(SI) + 8)
            elif pc == 0x3C3107:
                same(uc.reg_read(DI), self.formula)
            elif pc == 0x3C472E:
                same(uc.reg_read(DX) % 32, 0)
                same(uc.reg_read(DX) > 0, True)
                self.contacts = uc.reg_read(SI)
            elif pc == 0x3C475C:
                same(uc.reg_read(DI), self.contacts)
            elif pc == 0x51A9A7:
                self.events_log.append([row[0] for row in self.events])
            elif pc in (0x47D9F0, 0x47D6A0):
                same(uc.reg_read(DI), self.ai + (24 if pc == 0x47D6A0 else 0))

    def check(self, wanted):
        same(self.holds, [])
        got = [label for _, label in self.log]
        if got != wanted.split():
            raise ValueError(f"Observed {self.log}\nWanted {wanted}")
        return len(got)


class Task(Lifetime, Search):
    pass


class Direct(Lifetime, Evolutionator):
    def construct(self, plane, *args):
        for key, ptr in zip("plrft", args[:5]):
            self.watch(ptr, key)
        super().construct(plane, *args)


def score_trace(events, through, active=1, direct=False, skipped=False):
    count = events.count("path")
    shape = "" if direct else "score F+ clear F- F+ copyFormula insert F- "
    shape += "solve R+ R- "
    sampled = "F+ P+ T+ sample releaseSample T- P- F- push "
    skip = "F+ P+ T+ " + ("releaseSkip " if skipped else "") + "T- P- F- "
    shape += sampled * count + skip * (active - count)
    if not through:
        shape += "M+ M- "
    shape += "P+ L+ L- P- append discard " * count
    if through:
        shape += "M+ M- "
    if not direct:
        shape += "consume T+ T- " + "T+ T- " * (events.count("hit") + events.count("miss"))
    return shape


def worker(mode, through):
    h = Task()
    h.observe(True)
    job = h.search("tiny", mode=mode, initial=[(17, 0.0)], slots=1, per=1, air=True, through=through)
    same((mode, through), (h.mode0, h.through))
    same(h.limit, job["limit"])
    same(len(h.events_log), len(job["scores"]))
    same(len(h.events_log), 2)
    same([row.count("hit") for row in h.events_log], [1, 1])
    wanted = """m:9 m+ copyCells m- p:9 l:9 r:9 f:9 t:9 spawn writeTask m:8 new allocM:48 M:1
        f+ copyF allocF:72 F:1 f- p+ copyP allocP:72 P:1 p-
        l+ copyL1 copyL2 allocL:120 L:1 l- r+ copyR allocR:120 R:1 r-
        t+ copyT allocT:72 T:1 t- P:2 F:2 T:2 t:8 f:8 r:8 l:8 p:8 """
    wanted += ("normal ", "ode F+ F- ")[mode] + "P+ P- T+ T- "
    for events in h.events_log:
        wanted += score_trace(events, through)
    wanted += """send dropAI F:1 T:1 P:1 dropCalc M:0 freeCells freeM P:0 freeP
                  L:0 freeL R:0 freeR F:0 freeF T:0 freeT dropTx"""
    print("worker", mode, through, len(h.events_log), h.check(wanted))
    return h


def exercise(name, args):
    h = Direct()
    h.observe(False)
    row = h.run(name, **args)
    events = [e[0] for e in row["events"]]
    head = "solve" if row["simultaneous"] else "score"
    h.log = h.log[[tag for _, tag in h.log].index(head) :]
    shape = score_trace(
        events, row["through"], len(row["active"]), row["simultaneous"], name in ("no_pos", "no_team")
    )
    print(name, h.check(shape), ",".join(events) or "-")
    return h


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Run all checks (default)")
    parser.add_argument(
        "--trace", action="store_true", help="Show observed instructions and transitions"
    )
    args = parser.parse_args()
    selected = (
        "turn_empty",
        "wrong_owner_key",
        "no_pos",
        "no_team",
        "one_miss",
        "through_two",
        "many",
        "sim",
        "sim_count",
        "sim_wall",
    )
    byname = dict(cases())
    for mode in (0, 1):
        for through in (False, True):
            h = worker(mode, through)
            if args.trace:
                print(" ".join(f"{pc:x}:{tag}" for pc, tag in h.log))
    for name in selected:
        h = exercise(name, byname[name])
        if args.trace:
            print(" ".join(f"{pc:x}:{tag}" for pc, tag in h.log))


if __name__ == "__main__":
    main()
