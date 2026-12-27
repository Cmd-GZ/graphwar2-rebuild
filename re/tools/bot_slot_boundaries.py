#!/usr/bin/env python3
"""Check both Linux worker loops at zero and small slot counts.

The BotAdded level checks stop at registration. The synthetic low-count
searches enter directly at bot registration and stop at the send call.
No empty result is consumed by Tick. Use --previous for the historical
worker that first collapsed slots and per-slot into a single population.
"""

import argparse
import gc
import struct
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64

from add_bot_oracle import SITES
from bot_worker_entropy import BOT, FOLD, HIGH, LIMIT, X, Case, Original, Player, Symbols, check
from linux_oracle import SHA256
from player_machine import CX, DI, DX, R8, R9, SI, SP


# Inclusive level ranges and (elite slots, expression length limit).
TIERS = ((0, 3, 10, 5), (4, 10, 20, 5), (11, 25, 30, 10),
         (26, 100, 40, 15), (101, 250, 50, 25), (251, 0xFFFFFFFF, 50, 200))


def instructions(m):
    levels = []
    for pc in SITES:
        check(m.rd(pc - 12, 8) == bytes.fromhex("498dbff8010000be") and m.rd(pc, 2) == b"\xff\x15")
        slot = pc + 6 + struct.unpack("<i", m.rd(pc + 2, 4))[0]
        check(slot == 0x9BAAA0 and m.rq(slot) == 0x516970)
        levels.append(m.u32(pc - 4))
    check(levels == [3, 10, 25, 100, 250, 1000], levels)
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    for addr, size in ((0x51B440, 0x1C37), (0x51D080, 0x1B06)):
        code = list(md.disasm_lite(m.rd(addr, size), addr))
        check(sum(n for _, n, _, _ in code) == size, "incomplete FDE decode")
        # ODE uses a reciprocal multiply when dropping the tail of a
        # 48-byte array. Normal mode has neither instruction.
        sites = [(pc, op) for pc, _, op, _ in code if op in ("imul", "mul", "idiv", "div")]
        check(sites == ([] if addr == 0x51B440 else [(0x51DD8F, "mul")]), sites)
    print("UI levels", levels, "two Linux search FDEs decoded")


def registration(sym):
    vm = Player(sym) if sym else Original()
    if sym is None:
        instructions(vm)
    rows = []

    def capture(uc):
        check(uc.reg_read(DI) == vm.manager, "manager")
        if not sym:
            check(vm.rq(uc.reg_read(SP)) == 0x3E45D2, "BotAdded call")
        rows.append(tuple(uc.reg_read(reg) & 0xFFFFFFFF for reg in (SI, DX, CX, R8, R9)))

    vm.module(0x46C5A0, "ComputerPlayerManager", vm.manager - 24)
    vm.hook(vm.site(0x478FC0, BOT + "add_computer_player"), capture)
    broadcast = vm.site(0x3E2830, "::GraphwarRemoteEventHandler>::handle_server_remote_event")
    mods, queue = vm.rc(96), vm.alloc(8)
    vm.wq(queue, vm.queue)
    for lo, hi, slots, limit in TIERS:
        for level in (lo, hi):
            event = vm.alloc(72)
            vm.wr(event, struct.pack("<QIII", HIGH + 10, 10, 7, level))
            vm.invoke_sparse(broadcast, event, queue, mods)
            check(rows == [(7, level, slots, 5, limit)], (level, rows))
            rows.clear()


class Edge(Case):
    @property
    def schedule(self):
        # Two generations run only in the level-3 case.
        return (0, 0, LIMIT, LIMIT + 1) if self.level == 3 else super().schedule


def cases():
    seed = bytes(range(32))
    for name, level, slots, per, parent in (
        ("zero_both", 2, 0, 0, None),
        ("zero_slots", 2, 0, 1, X),
        ("zero_per_two", 2, 2, 0, None),
        ("zero_per_missing", 2, 2, 0, X),
        ("zero_per_full", 2, 1, 0, X),
        ("zero_per_lost", 3, 1, 0, X),
        ("single", 2, 1, 1, X),
        ("two", 2, 2, 1, None),
        ("four", 2, 4, 2, X),
        ("zero_level_empty", 0, 2, 2, None),
        ("zero_level_old", 0, 2, 2, X),
        ("timeout", 1, 2, 0, None),
    ):
        for mode in (0, 1):
            initial = (FOLD if level == 0 else X) if mode else None
            yield Edge(f"{mode}/{name}", mode, level, initial, slots, per, parent, seed=seed)


# (missing slots, random u32 words, RNG handle lookups) with the fixed seed.
MISSING = {"0/zero_per_two": (2, 32, 22),
           "0/zero_per_missing": (1, 22, 16),
           "0/zero_per_lost": (1, 22, 16)}
# Source selection, per-slot guard and final increment in normal mode.
SLOT = (0x51B829, 0x51B832, 0x51B900, 0x51B961, 0x51BDA1)
# Slot-count check, first incumbent and subsequent iterations in ODE mode.
ODE = (0x51D713, 0x51D71E, 0x51DF0C)


class AtSend(Exception):
    pass


def observe(sym, case):
    vm = Player(sym) if sym else Original()
    hits = []
    vm.setup(case)
    if sym is None:
        for pc in SLOT + ODE:
            vm.trace(pc, lambda _, site: hits.append(site))

    def stop(uc, pc):
        check(vm.return_ptr is None and vm.sent is not None, "unfinished score or missing send")
        raise AtSend

    vm.trace(vm.send.entry if sym else 0x3F27D0, stop)
    try:
        vm.execute()
    except AtSend:
        pass
    else:
        raise AssertionError("send entry missed")
    if sym is None:
        n = len([t for t in case.schedule[1:] if t <= LIMIT])
        if case.mode:
            expected = [ODE[0]] + (list(ODE[1:2]) + [ODE[2]] * (case.slots - 1) if case.slots else [])
            check(hits == expected * n, (case.name, hits))
        else:
            prior = int(case.parent is not None)
            expected = []
            for _ in range(n):
                for slot in range(case.slots):
                    expected.extend([SLOT[0], SLOT[1 if slot < prior else 2], *SLOT[3:]])
                prior = case.slots if case.per else 0
            check(hits == expected, (case.name, hits, expected))
            if not case.per:
                check(hits.count(SLOT[2]) == MISSING.get(case.name, (0,))[0])
    return dict(times=vm.times, scores=vm.scores, sent=vm.sent, words=vm.words, lookups=vm.lookups)


def validate(case, row):
    n = sum(t <= LIMIT for t in case.schedule[1:])
    check(row["times"] == list(case.schedule), (case.name, row["times"]))
    q = case.slots * (1 if case.mode else case.per)
    coarse = sum(score[0] == 0.5 for score in row["scores"])
    fine = sum(score[0] == 0.01 for score in row["scores"])
    check(coarse == n * q and coarse + fine == len(row["scores"]), (case.name, coarse, fine))
    if case.mode:
        check(len(row["sent"]) == 1 and fine == n * int(q > 0), case.name)
        if not q or not n:
            expected = ["4018000000000000"] if case.initial == FOLD else [0]
            check(row["sent"][0][0] == expected, ("initial formula", case.name))
            check(row["words"] == row["lookups"] == 0, case.name)
    else:
        length = (case.slots if case.per else 0) if n else int(case.parent is not None)
        check(len(row["sent"]) == length and fine == n * min(3, length), case.name)
        if not q or not n:
            _, words, lookups = MISSING.get(case.name, (0, 0, 0))
            check((row["words"], row["lookups"]) == (words, lookups), (case.name, row))


def suite(sym=None, previous=False, reference=None):
    registration(sym)
    rows = {}
    for case in cases():
        row = observe(sym, case)
        gc.collect()
        if previous and case.name in MISSING:
            check(row == dict(reference[case.name], words=0, lookups=0), ("old worker", case.name, row))
        else:
            validate(case, row)
            if sym:
                check(row == reference[case.name], (case.name, row))
        rows[case.name] = row
    expected = set(MISSING) if previous else set()
    if sym:
        check({k for k in rows if rows[k] != reference[k]} == expected, "divergence set")
    print("previous" if previous else "player" if sym else "reference", sym.sha if sym else SHA256,
          "12 BotAdded dispatches,", len(rows), "worker cases, differing cases", sorted(expected))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    for key in ("player", "previous"):
        parser.add_argument("--" + key, type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O, required by shared oracle guards")
    baseline = suite()
    for previous, paths in ((True, args.previous), (False, args.player)):
        for path in paths:
            suite(Symbols(path), previous, baseline)


if __name__ == "__main__":
    main()
