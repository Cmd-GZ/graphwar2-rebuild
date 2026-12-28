#!/usr/bin/env python3
"""Observe the Count list before and after the obstacle lock is released.

The fixed synthetic boards run through both 2.0.60 solvers unmodified.
Use --previous and --player for x86-64 Linux and ARM64 Android players with v0 symbols.
No engine, network or recorded game is needed.
"""

import argparse
import subprocess
from pathlib import Path
from struct import iter_unpack, pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm64_const import (
    UC_ARM64_REG_PC,
    UC_ARM64_REG_X0,
    UC_ARM64_REG_X1,
    UC_ARM64_REG_X2,
)
from unicorn.x86_const import UC_X86_REG_RIP

import crossarch_emu
from evolutionator_oracle import (
    ZERO,
    AndroidEvolutionator,
    Evolutionator,
    HIGH,
    ScoringCases,
)
from linux_oracle import LinuxOracle, _require as check, emu
from player_machine import DI, SI, DX, player_elf_machines, rustc_196
from shot_player_oracle import Solver
from shot_state_oracle import board


CASES = {
    "empty": [],
    "one": [(101, 1)],
    "first": [(101, 0)],
    "two": [(101, 1), (102, 2)],
    "off": [],
    "both": [(101, 1), (102, 1)],
    "at_two": [(101, 0), (102, 0)],
    "at_four": [(101, 0), (102, 0)],
    "at_eight": [(101, 1), (102, 1)],
}


# Synthetic parallel rays in fixed hash-table order, across two capacity changes.
WIDE = {
    "four": [104, 103, 101, 102],
    "five": [104, 103, 105, 101, 102],
    "eight": [104, 103, 105, 101, 107, 106, 102, 108],
    "nine": [104, 103, 105, 101, 107, 109, 106, 102, 108],
}
for case, owners in WIDE.items():
    CASES[case] = [(owner, int(owner == 101)) for owner in owners]


def count_bytes(n):
    check(0 < n <= 9, "unexpected list size")
    return 32 * (4 if n <= 4 else 8 if n <= 8 else 16)


def count_write(vm, stores, address, expected, previous=False):
    # Reallocation may move the buffer. Check the live prefix, never the freed block.
    i = len(stores)
    check(i < len(expected), "too many counts")
    if i and address != stores[-1] + 32:
        check(not previous and i in (4, 8), "unexpected count relocation")
        base = address - 32 * i
        moved = [base + 32 * j for j in range(i)]
        for pos, (owner, count) in zip(moved, expected[:i], strict=True):
            check(
                unpack("<QII", vm.rd(pos, 16)) == (HIGH + 3, owner, count),
                "moved count",
            )
        stores[:] = moved
    stores.append(address)


def setup(g, name, header=24):
    mask, pos, life, turn, fun, team = board(
        g, (0, 0, int(name == "both"), int(name != "off"))
    )
    if name.startswith("at_"):
        # Each ray first crosses this two-pixel wall at sample 4.
        row = bytearray([255]) * 1000
        row[499:501] = bytes(2)
        g.wr(g.rq(mask + header + 8) + 300000, bytes(row))
        if name == "at_eight":
            g.table(
                life + header, [pack("<II", k, int(k != 103)) for k in range(101, 105)]
            )
        if name == "at_four":
            units = [
                (101, -2.0, 0.0, 0.45),
                (102, 2.0, 0.0, 0.45),
                (103, 0.0, 0.02, 0.45),
                (104, 0.0, 2.0, 0.4),
            ]
            g.table(pos + header, [pack("<I4xddd", *unit) for unit in units])
    if name in WIDE:
        n = len(WIDE[name])
        units, players = range(101, 101 + n), range(7, 7 + n)
        g.table(
            pos + header,
            [pack("<I4xddd", k, -2.0, float(i), 0.45) for i, k in enumerate(units)],
        )
        g.table(life + header, [pack("<II", k, 1) for k in units])
        g.wr(turn + header, g.ids(players))
        g.table(
            turn + header + 40,
            [
                pack("<I4x", p) + g.ids([k]) + bytes(8)
                for p, k in zip(players, units, strict=True)
            ],
        )
        empty = b"".join(pack("<3Q", 0, a, 0) for a in (1, 1, 8))
        g.table(
            fun + header, [g.state(k, ZERO)[:32] + empty + bytes(16) for k in units]
        )
        g.table(team + header, [pack("<II", k, 0) for k in units])
    if name in ("empty", "one", "first"):
        count = int(name != "empty")
        g.wr(turn + header, g.ids([7][:count]))
        g.table(
            turn + header + 40,
            [pack("<I4x", 7) + g.ids([101]) + bytes(8)] if count else [],
        )
    if name == "one":
        g.table(life + header, [pack("<II", 101, 1)])
    if name == "first":
        g.table(pos + header, [pack("<I4xddd", key, -2, 0, 0.45) for key in (101, 102)])
    return mask + 16


class Player(Solver):
    def host(self, u, name):
        if self.copy_hook and name in ("memcpy", "memmove"):
            self.copy_hook(u)
        return super().host(u, name)

    copy_hook = None


class ArmSolver(ScoringCases, crossarch_emu.A64):
    HEAP_BASE, HEAP_SIZE = crossarch_emu.HEAP, crossarch_emu.HEAP_SZ
    u32 = LinuxOracle.u32
    copy_hook = None

    def __init__(self, path):
        super().__init__(path)
        self.hash_source = AndroidEvolutionator()
        self.hash_key = self.hash_source.hash_key
        ctrl = self.alloc(32)
        self.wr(ctrl, b"\xff" * 32)
        self.empty = pack("<4Q", ctrl, 0, 0, 0)
        self.obj, self.ret = self.alloc(96), self.alloc(24)
        self.blocks = {}
        self.seed = None
        self.symbols = [
            (int(a, 16), n)
            for a, _, n in (
                line.split(None, 2)
                for line in subprocess.check_output(
                    ["nm", "-nC", "--defined-only", path], text=True
                ).splitlines()
            )
        ]
        base = "gw2_rebuild::graphwar_shot_calculator::"
        self.solve = self.one(f"<{base}GraphwarShotCalculator>::calculate_shot_results")
        drop = "drop_in_place" if rustc_196(path) else "drop_glue"
        target = f"core::ptr::{drop}::<alloc::vec::Vec<{base}GraphwarShotResult>>"
        self.drop_result = [p for p, n in self.symbols if n == target]
        check(self.drop_result, "missing shot result Vec drop")

    def one(self, name):
        (p,) = {p for p, n in self.symbols if n == name}
        return p

    def invoke(self, pc, *args):
        if pc == self.hash_key:
            table, key = args
            h = self.hash_source
            loc = h.alloc(32)
            h.wr(loc, self.rd(table, 16) + self.rd(key, 4))
            return h.invoke(pc, loc, loc + 16)
        return self.call(pc, args, max_steps=30_000_000)

    def calculate(self):
        self.call(self.solve, (self.obj + 24,), sret=self.ret, max_steps=30_000_000)

    def _do_import(self, name):
        p = self.uc.reg_read(UC_ARM64_REG_X0)
        if self.copy_hook and name in ("memcpy", "memmove"):
            self.copy_hook(self.uc)
        if p and name in ("realloc", "free"):
            check(p in self.blocks, ("unknown allocation", name, hex(p)))
            del self.blocks[p]
        result = super()._do_import(name)
        if name in ("malloc", "calloc", "realloc"):
            check(result and result not in self.blocks, ("duplicate allocation", name))
            self.blocks[result] = self.sizes[result]
        if name == "getrandom":
            check(self.seed is None and result == 16, "unexpected random request")
            self.seed = unpack("<QQ", self.rd(p, 16))
        return result

    def check_after_drop(self):
        # One RandomState seed is owned by the thread, independently of the shot.
        check(
            self.seed is not None
            and len(self.tls) == 1
            and self.call_counts.get("pthread_setspecific") == 1
        )
        ((key, ptr),) = self.tls.items()
        check(self.blocks == {ptr: 24}, ("live allocations", self.blocks))
        lo, hi = self.seed
        self.seed = ((lo + 1) % (1 << 64), hi)
        check(self.rd(ptr, 24) == pack("<3Q", *self.seed, key), "TLS seed")


def result(g, base):
    paths = [
        g.rd(g.rq(base + 32 * i + 8), 16 * ev[2])
        for i, ev in enumerate(g.events)
        if ev[0] == "path"
    ]
    return g.events, g.flips, paths


def observe(g, name, previous):
    lock = setup(g, name)
    player = isinstance(g, (Player, ArmSolver))
    arm = isinstance(g, crossarch_emu.A64)
    pc = UC_ARM64_REG_PC if arm else UC_X86_REG_RIP
    regs = (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2) if arm else (DI, SI, DX)
    if player:
        heap, size = g.HEAP_BASE, g.HEAP_SIZE
        free_pc = g.one("__rustc::__rust_dealloc")
    else:
        image = crossarch_emu if arm else emu
        heap, size = image.HEAP, image.HEAP_SZ
        free_pc = 0x3B7008 if arm else 0x3C5069
    trace, stores, copied, on_release, sites = [], [], [], [], []
    expected = CASES[name]

    def write(u, access, addr, width, value, _):
        if addr == lock:
            check(width == 4 and value in (0, 1), "invalid mask lock")
            sites.append(u.reg_read(pc))
            trace.append("lock" if value else "unlock")
            if value == 0:
                on_release.extend(unpack("<II", g.rd(p + 8, 8)) for p in stores)
        elif width == 8 and value % (1 << 64) == HIGH + 3:
            check(g.u32(lock) == 1, "count written without mask lock")
            sites.append(u.reg_read(pc))
            count_write(g, stores, addr, expected, previous)
            trace.append("write")

    def copy(u, *_):
        dst, src, n = (u.reg_read(r) for r in regs)
        if stores and src == stores[0]:
            check(g.u32(lock) == 0, "count merged before unlock")
            check(n == len(stores) * 32, ("count transfer size", n))
            if player and arm:
                sites.append(u.reg_read(crossarch_emu.a64c.UC_ARM64_REG_X30) - 4)
            copied.append(dst)
            trace.append("copy")

    def release(u, *_):
        ptr, n, align = (u.reg_read(r) for r in regs)
        if stores and ptr == stores[0]:
            check(g.u32(lock) == 0, "count freed before unlock")
            check(
                (n, align) == (count_bytes(len(stores)), 8),
                ("count allocation", n, align),
            )
            if player and arm:
                sites.append(u.reg_read(crossarch_emu.a64c.UC_ARM64_REG_X30) - 4)
            trace.append("free")

    watch = g.uc.hook_add
    hooks = [
        watch(UC_HOOK_MEM_WRITE, write, begin=heap, end=heap + size - 1),
        watch(UC_HOOK_CODE, release, begin=free_pc, end=free_pc),
    ]
    try:
        if player:
            g.copy_hook = copy
            if arm:
                g.calculate()
            else:
                g.invoke(g.solve, g.ret, g.obj + 24)
        else:
            copy_pc = 0x3B6FE4 if arm else 0x3C5040
            hooks.append(watch(UC_HOOK_CODE, copy, begin=copy_pc, end=copy_pc))
            g.calculate()
    finally:
        for hook in hooks:
            g.uc.hook_del(hook)
        if player:
            g.copy_hook = None

    g.read_results(g.ret)
    cap, base, n = unpack("<QQQ", g.rd(g.ret, 24))
    check(n <= cap and g.u32(lock) == 0, "solver exit")
    counts = [base + 32 * i for i, ev in enumerate(g.events) if ev[0] == "count"]
    check(on_release == expected, (name, "counts on release", on_release))
    check([tuple(ev[1:]) for ev in g.events if ev[0] == "count"] == expected, g.events)
    wanted = ["lock", "unlock"] if name == "both" else []
    if name != "off":
        wanted += ["lock"] + ["write"] * len(expected) + ["unlock"]
    if expected:
        check(
            stores == [stores[0] + 32 * i for i in range(len(expected))],
            "source stride",
        )
        if previous:
            check(
                stores == counts,
                (name, "previous must write directly into output", stores, counts),
            )
        else:
            check(
                not any(base <= p < base + cap * 32 for p in stores),
                "source aliases output",
            )
            check(
                counts == [counts[0] + 32 * i for i in range(len(expected))],
                "destination stride",
            )
            check(copied == counts[:1], ("copy destination", copied, counts))
            wanted += ["copy", "free"]
    check(trace == wanted, (name, "sequence", trace, wanted))
    print(name, *trace, expected, *(hex(p) for p in sites))
    data = result(g, base)
    if player:
        g.invoke(g.drop_result[0], g.ret)
        if arm:
            g.check_after_drop()
        else:
            check(not g.blocks, ("live allocations", g.blocks))
    return data


def linux_results():
    linux = Evolutionator()
    print("Linux reference")
    rows = {k: observe(linux, k, False) for k in CASES}
    for name, first in (("at_two", 2), ("at_four", 4), ("at_eight", 8)):
        events, flips, paths = rows[name]
        check((flips, paths) == rows["at_two"][1:], "cutoff changed a trajectory")
        check(flips == [False, True] and [len(p) for p in paths] == [55 * 16] * 2)
        hits = [(target, index) for kind, target, index, *_ in events if kind == "hit"]
        check(
            hits == ([] if first == 8 else [(103, first)]) + [(102, 8), (101, 8)], hits
        )
        for path in paths:
            wall = [
                i
                for i, (x, y) in enumerate(iter_unpack("<dd", path))
                if int(1000 * x / 50 + 500) in (499, 500)
                and int(1000 * y / 50 + 300) == 300
            ]
            check(wall == [4], wall)
        print(name, "hits", hits, "counts", CASES[name], "wall sample 4")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--player", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    machines = player_elf_machines(args.previous, args.player)
    truth = linux_results()
    for user in [None, *machines]:
        print(user or "Android reference")
        if user is None:
            g = AndroidEvolutionator()
        else:
            g = ArmSolver(user) if machines[user] == 183 else Player(user)
        for name in CASES:
            check(
                observe(g, name, user in args.previous) == truth[name],
                ("result mismatch", name),
            )
    print("PASS", len(CASES), "boards;", 2 + len(machines), "images")


if __name__ == "__main__":
    main()
