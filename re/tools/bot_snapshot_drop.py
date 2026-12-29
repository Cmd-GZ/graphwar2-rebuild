#!/usr/bin/env python3
"""Compare Linux Arc release order in the AI worker and the live room solver.

Supply the ordinary worker test's fixed entropy and synthetic board. Vary
the captured through-obstacles byte before executing the worker. Observe the
actual send, both drop bodies and the allocator, without replacing the solver.
Independently run the one-turn campaign room and check the shared-data path.
"""

import argparse
import gc
from pathlib import Path
from struct import unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP as IP

from bot_search_inputs import REF_CLOCK
from bot_worker_entropy import AI, Case, DI, DX, FOLD, Original, Player, SI, SP, Symbols
from campaign_late_input import Pair
from legacy_bot_sites import resolve_bot
from linux_oracle import SHA256, _require as check
from player_machine import player_elf_machines

NAMES = "MPLRFT"
KINDS = ("Obstacle", "PlanePos", "Life", "Turn", "Function", "Team")
SIZES = dict(zip(NAMES, (48, 72, 120, 120, 72, 72)))
SOLVER = "graphwar_shot_calculator::GraphwarShotCalculator"
ENGINE = "graphwar_function_evolutionator::GraphwarFunctionEvolutionator"
DROP = ("drop_glue::", "drop_in_place::", "drop_in_place")


def drop(s, owner):
    if s is None:
        return {ENGINE: 0x47D9F0, SOLVER: 0x47D6A0}[owner]
    names = {f"core::ptr::{op}<gw2_rebuild::{owner}>" for op in DROP}
    hits = [pc for pc, name in s.symbols if name in names]
    check(len(hits) == 1, ("drop", owner, hits))
    return hits[0]


def calc(m, p, counts, flags):
    check(m.rd(p + 56, 4) == bytes(flags), "calculator flags")
    arcs = unpack("<6Q", m.rd(p + 8, 48))
    check(len(set(arcs)) == 6 and all(arcs), "calculator handles")
    check([m.rq(q) for q in arcs] == counts, "calculator owner counts")
    return dict(zip(NAMES, arcs))


class Observe:
    def observe(self):
        super().observe()
        self.log, self.sites, self.frees = [], [], []
        self.sources = {
            label: self.arcs["Graphwar" + kind + "Manager"]
            for label, kind in zip(NAMES.lower(), KINDS)
        }
        for label, addr in self.sources.items():
            self.watch(addr, label, 0)
        self.trace(self.site(0x51EB90, AI + "new"), self.new_entry)
        self.trace(drop(self.sym, ENGINE), self.drop_worker)
        self.trace(drop(self.sym, SOLVER), self.drop_solver)
        self.trace(
            self.sym.one("__rustc::__rust_dealloc") if self.sym else 0x528070, self.free
        )

    def watch(self, addr, label, end):
        def change(uc, op, p, n, value, _):
            check(n == 8 and p - addr in (0, 8), ("count", p, addr, n))
            self.log.append(f"{label}{'w' if p != addr else ''}{value}")
            self.sites.append((self.log[-1], uc.reg_read(IP)))

        self.uc.hook_add(UC_HOOK_MEM_WRITE, change, begin=addr, end=addr + end)

    def new_entry(self, uc, pc):
        self.ai = uc.reg_read(DI)
        check(self.rd(uc.reg_read(SI), 24) == self.rd(self.job + 16, 24), "mask move")
        self.mask_copy = self.rq(self.job + 24)
        check(self.mask_copy != self.rq(self.sources["m"] + 32), "shared mask")
        self.log.append("new")

    def search(self, uc, pc):
        super().search(uc, pc)
        self.log.append("search")
        check(uc.reg_read(SI) == self.ai, "search receiver")
        a = self.ai + 24
        check(unpack("<d", self.rd(a, 8)) == (0.01,), "initial fine step")
        check(
            unpack("<IBB", self.rd(self.ai + 88, 6))
            == (5, self.case.mode, self.through)
        )
        flags = [0, self.case.mode, not self.through, self.through]
        arcs = calc(self, a, [1, 2, 1, 1, 2, 2], flags)
        check(
            set(arcs.values()).isdisjoint(self.sources.values()), "shared with manager"
        )
        check(self.rq(arcs["M"] + 32) == self.mask_copy)
        check(unpack("<3Q", self.rd(self.ai, 24)) == tuple(arcs[k] for k in "FTP"))
        for label, addr in arcs.items():
            check(self.sizes[addr] == SIZES[label] and self.rq(addr + 8) == 1, label)
            self.watch(addr, label, 8)
        self.private = arcs

    def sent_result(self, uc, pc):
        super().sent_result(uc, pc)
        self.log.append("delivered")

    def allocations(self):
        # Identify blocks before dropping. The two turn vectors are both
        # four-byte allocations but hold different kinds of identifiers.
        a = self.private
        order = self.rq(a["R"] + 32)
        (owner,) = self.buckets(a["R"] + 64, 40)
        soldiers = self.rq(owner + 16)
        check(self.u32(order) == 7 and self.u32(soldiers) == 101)
        (state,) = self.buckets(a["F"] + 24, 120)
        check(self.u32(state) == 101)
        tokens = self.rq(state + 16)

        def table(slot, stride):
            ctrl, mask = unpack("<QQ", self.rd(slot, 16))
            check(mask == 15, "worker table")
            return ctrl - (mask + 1) * stride

        inner = {
            "M": [(self.mask_copy, "cells", 1)],
            "P": [(table(a["P"] + 24, 32), "positions", 16)],
            "L": [(table(a["L"] + 24, 8), "life", 16)],
            "R": [
                (order, "order", 4),
                (soldiers, "soldiers", 4),
                (table(a["R"] + 64, 40), "players", 16),
            ],
            "F": [(tokens, "tokens", 8), (table(a["F"] + 24, 120), "functions", 16)],
            "T": [(table(a["T"] + 24, 8), "teams", 16)],
        }
        result = []
        for label in NAMES:
            for p, name, align in inner[label]:
                result.append((p, name, align, label + "0"))
            result.append((a[label], "free" + label, 8, label + "w0"))
        check(len(set(v[0] for v in result)) == len(result) == 15)
        return result

    def drop_worker(self, uc, pc):
        check(uc.reg_read(DI) == self.ai and self.delivered, "drop before send")
        self.ret = self.rq(uc.reg_read(SP))
        self.expected = self.allocations()
        self.log.append("worker")

    def drop_solver(self, uc, pc):
        check(uc.reg_read(DI) == self.ai + 24, "solver receiver")
        check(self.rq(uc.reg_read(SP)) == self.ret, "solver tail call")
        self.log.append("solver")

    def free(self, uc, pc):
        if not self.delivered:
            return
        p, n, align = (uc.reg_read(reg) for reg in (DI, SI, DX))
        check(self.sizes.get(p) == n and p % align == 0, ("layout", p, n, align))
        check(p not in self.sources.values(), "released a manager")
        index = len(self.frees)
        check(index < len(self.expected), "unexpected free")
        want, name, alignment, phase = self.expected[index]
        check(
            (p, align, self.log[-1]) == (want, alignment, phase),
            ("wrong free", name, phase, self.log[-1], p, want, align, alignment),
        )
        if name == "cells":
            check(n == 600000)
            self.log.append("mask")
        elif name.startswith("free"):
            check(n == SIZES[name[-1]])
            self.log.append(name)
        self.frees.append((name, n, align))


class Reference(Observe, Original):
    pass


class Candidate(Observe, Player):
    pass


def worker(sym, mode, through, trace):
    m = Candidate(sym) if sym else Reference()
    m.through = through
    m.setup(Case("one", mode, 2, initial=FOLD, slots=1, per=1))
    m.wr(m.job + 129, bytes([through]))
    m.execute()
    expected = """m9 p9 l9 r9 f9 t9 m8 new t8 f8 r8 l8 p8 search delivered worker F1 T1 P1
                  solver M0 mask Mw0 freeM P0 Pw0 freeP L0 Lw0 freeL R0 Rw0 freeR
                  F0 Fw0 freeF T0 Tw0 freeT"""
    check(m.log == expected.split(), ("worker drop", m.log))
    check(m.words == (29, 0)[mode], "worker cursor")
    check(len(m.sent) == 1 and len(m.scores) == 2 and len(m.frees) == 15)
    check(all(m.rq(addr) == 8 for addr in m.sources.values()))
    print("worker", mode, through, "words", m.words, "frees", len(m.frees))
    if trace:
        print(" ".join(f"{label}@{pc:#x}" for label, pc in m.sites), m.frees)
    return m.scores, m.sent, m.words, m.lookups, m.frees


class Room:
    def __init__(self, vm, solve, entry, player=False):
        self.m, self.log, self.sites = vm, [], []
        self.arcs, self.cells = {}, None
        if player:
            free = vm.one("__rustc::__rust_dealloc")
            original = vm.hooks[free]

            def observed(uc):
                self.free(uc, free)
                return original(uc)

            vm.hooks[free] = observed
        else:
            vm.trace(0x528070, self.free)
        for pc, fn in ((solve, self.solve), (entry, self.release)):
            vm.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)
        vm.uc.ctl_flush_tb()

    def solve(self, uc, pc, size, _):
        self.base = uc.reg_read(SI)
        self.log.append("solve")
        self.sites.append(self.m.rq(uc.reg_read(SP)))
        arcs = calc(self.m, self.base, [1, 2, 2, 2, 2, 2], [1, 0, 1, 0])
        self.arcs = {p: k for k, p in arcs.items()}
        cap, self.cells, n = unpack("<3Q", self.m.rd(arcs["M"] + 24, 24))
        check(cap == n == 600000, "mask length")
        for key, p in arcs.items():
            uc.hook_add(UC_HOOK_MEM_WRITE, self.count, user_data=key, begin=p, end=p)

    def count(self, uc, op, addr, n, value, key):
        check(n == 8)
        self.log.append(f"{key}{value}")
        self.sites.append(uc.reg_read(IP))

    def free(self, uc, pc):
        p = uc.reg_read(DI)
        if p not in self.arcs and p != self.cells:
            return
        name = self.arcs.get(p, "cells")
        check(name in ("M", "cells"), "shared table released")
        expected = (48, 8) if name == "M" else (600000, 1)
        check((uc.reg_read(SI), uc.reg_read(DX)) == expected, "room free layout")
        self.log.append("free" + name)

    def release(self, uc, pc, size, _):
        check(uc.reg_read(DI) == self.base, "room receiver")
        self.log.append("drop")
        self.sites.append(self.m.rq(uc.reg_read(SP)))


def room(path, trace):
    pair = Pair(path, 7)
    a = Room(pair.r, 0x3C2BC0, drop(None, SOLVER))
    b = Room(pair.b, pair.sites["solve"], drop(pair.b, SOLVER), player=True)
    result = pair.play()
    check(
        a.log == b.log == "solve drop M0 freecells freeM P1 L1 R1 F1 T1".split(),
        (a.log, b.log),
    )
    check(a.sites[:2] == [0x47182B, 0x471ADB], "original room calls")
    print(
        "room",
        result["events"],
        result["frames"],
        result["bytes"],
        result["wire_sha256"],
    )
    if trace:
        print("room sites", [hex(q) for q in a.sites], [hex(q) for q in b.sites])


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", required=True)
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    check(
        __debug__ and set(player_elf_machines(args.player).values()) == {62},
        "requires Linux x64",
    )
    print("Linux original", SHA256)
    baseline = {}
    for path in [None, *args.player]:
        sym = resolve_bot(Symbols(path), REF_CLOCK, False) if path else None
        if sym:
            print("Linux player", sym.sha)
        for mode in (0, 1):
            for through in (False, True):
                sample = worker(sym, mode, through, args.trace)
                if sym:
                    check(sample == baseline[mode, through], ("worker", mode, through))
                else:
                    baseline[mode, through] = sample
                gc.collect()
        if sym:
            room(path, args.trace)
            gc.collect()
    print("PASS 4 workers per image and one paired room per player")


if __name__ == "__main__":
    main()
