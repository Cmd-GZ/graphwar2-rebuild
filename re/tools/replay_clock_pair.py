#!/usr/bin/env python3
"""Check Linux replay clock reads, Instant operators and the overflow site.

Drive real replay owners with an empty recording. Only the monotonic samples
are scripted. Stop before unwinding. The older player has identical clock
values and error text but uses different call sites and operation order.
"""

import argparse
import gc
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
import tick_platforms as ticks
from game_client_oracle import START
from linux_oracle import REPO_ROOT, _require as check
from player_machine import DI, SI, DX, Machine, player_elf_machines, rustc_196
from replay_injection_scope import Case, MASK, Run, Stopped

SEC = 1_000_000_000
ELAPSED = SEC + 16_666_666
BOUNDARY = SEC - START % SEC
TEXT = b"overflow when subtracting duration from instant"
# Operation, freeze and clock offsets in ns, final base and freeze offsets, owner trace.
TESTS = (
    ("toggle_pause", None, [7], 0, 7, "TZt"),
    ("toggle_pause", 7, [9], 2, None, "TYZt"),
    ("toggle_pause", 9, [7], 0, None, "TYZt"),
    # Crossing a whole second in the subtraction, the reverse, then in the addition.
    ("toggle_pause", BOUNDARY - 1, [BOUNDARY], 1, None, "TYZt"),
    ("toggle_pause", BOUNDARY, [BOUNDARY - 1], 0, None, "TYZt"),
    ("toggle_pause", 7, [7 + BOUNDARY], BOUNDARY, None, "TYZt"),
    # This exact duration cannot be represented by a u64 nanosecond counter.
    ("toggle_pause", 7, [7 + 2**64], 2**64, None, "TYZt"),
    ("inject", None, [10 * SEC], 10 * SEC - ELAPSED, None, "ITSPYst"),
    (
        "inject",
        11 * SEC,
        [13 * SEC, 13 * SEC + 37],
        13 * SEC - ELAPSED,
        13 * SEC + 37,
        "ITSPYZst",
    ),
    ("overflow", 11 * SEC, [13 * SEC], 0, 11 * SEC, "ITSP"),
)


def subtraction(m, previous):
    return m.one(
        "<std::time::Instant>::saturating_duration_since"
        if previous
        else "<std::time::Instant as core::ops::arith::Sub>::sub"
    )


def probe(path, case, previous):
    op, frozen, samples, base_end, frozen_end, edges = case
    overflow = op == "overflow"
    r = Run(path, Case(op, edges, op="inject" if overflow else op))
    m, h = r.m, r.h
    taken, events, panic = [], [], []
    if frozen is not None:
        m.wr(h + 56, struct.pack("<QI", *divmod(START + frozen, SEC)))
    duration = (MASK, SEC - 1) if overflow else divmod(ELAPSED, SEC)
    m.wr(h + 40, struct.pack("<QI", *duration))

    def sample():
        check(m.rq(h + 16) == MASK, "clock not borrowed exclusively")
        events.append("N")
        current = START + samples[len(taken)]
        taken.append(current - START)
        return divmod(current, SEC)

    def watch(u, access, p, size, *_):
        if p <= h + 64 < p + size:
            events.append("F")

    def stop(u, pc, *_):
        check(m.rq(h + 16) == MASK)
        check(m.rd(u.reg_read(DI), u.reg_read(SI)) == TEXT)
        file, length, line, col = struct.unpack("<QQII", m.rd(u.reg_read(DX), 24))
        panic.append((m.rd(file, length).decode(), line, col))
        events.append("!")
        raise Stopped()

    if path:
        expect = m.one("core::option::expect_failed")
        sub = subtraction(m, previous)
        sync = m.one(
            "<std::time::Instant>::checked_sub"
            if previous
            else "<std::time::Instant as core::ops::arith::Sub<core::time::Duration>>::sub"
        )
        host = m.host

        def clock(u, name):
            if name != "clock_gettime":
                return host(u, name)
            check(u.reg_read(DI) == 1)
            m.wr(u.reg_read(SI), struct.pack("<QQ", *sample()))
            return 0

        m.host = clock
    else:
        expect, sub, sync = (m.rq(addr) for addr in (0x9BA700, 0x9BAF28, 0x9BAF40))
        check((expect, sub, sync) == (0x9253D0, 0x90CDD0, 0x90C740))

        def now(u):
            sec, ns = sample()
            u.reg_write(DX, ns)
            return sec

        m.hook(m.rq(0x9BA8F8), now)
    m.uc.hook_add(UC_HOOK_MEM_READ, watch, begin=h + 56, end=h + 67)
    m.uc.hook_add(UC_HOOK_CODE, stop, begin=expect, end=expect)
    for target, tag in ((sub, "S"), (sync, "D")):
        m.uc.hook_add(
            UC_HOOK_CODE, lambda *_, t=tag: events.append(t), begin=target, end=target
        )
    m.uc.ctl_flush_tb()
    out = r.run()
    check(taken == samples and len(panic) == int(overflow), (op, taken, panic))
    check(m.rd(h + 40, 12) == struct.pack("<QI", *duration))
    check(out["times"][0] == base_end, (op, out["times"]))
    check(m.rd(h + 24, 12) == struct.pack("<QI", *divmod(START + base_end, SEC)))
    check(out["times"][2] == (None if frozen_end is None else START + frozen_end))
    check(out["edges"] == edges, (op, out["edges"]))
    if overflow:
        ((file, line, col),) = panic
        # The 1.96 operator reports its own expect. Newer standard
        # libraries report the left operand at the call site.
        owner = "src/graphwar_tick_handler.rs"
        if previous:
            check(file == owner and col == 14, panic)
        elif path is None or rustc_196(path):
            check(file.endswith("/library/std/src/time.rs") and (line, col) == (445, 33), panic)
        else:
            source = (REPO_ROOT / owner).read_text(encoding="utf-8").splitlines()
            [site] = [
                (i, text.index("read_clock()") + 1)
                for i, text in enumerate(source, 1)
                if "self.base = read_clock() - self.elapsed;" in text
            ]
            check(file == owner and (line, col) == site, panic)
        expected = "ND!"
    elif op == "inject":
        expected = "NDF" if frozen is None else "NDFN"
    else:
        expected = ("NF" if previous else "FN") + ("S" if frozen is not None else "")
    check("".join(events) == expected, (op, events, expected))
    print(op, frozen, expected, taken, edges, panic)
    return r.unset


def getters(path, previous, unset):
    if path:
        vm = Machine(path)
        sub = subtraction(vm, previous)
        methods = [vm.pick("::GraphwarTickHandler>::" + name) for name in ticks.METHODS]
        now = vm.one("<std::time::Instant>::now")
        panic = vm.one("core::option::expect_failed")
        name = "Previous" if previous else "Player"
    else:
        name, vm, methods, now, panic = next(ticks.platforms(False))
        sub = vm.rq(0x9BAF28)
    visits = []
    vm.uc.hook_add(UC_HOOK_CODE, lambda *_: visits.append(1), begin=sub, end=sub)
    rows = ticks.run(name, vm, methods, now, panic, empty=unset)
    check(
        len(rows) == 53 and len(visits) == 4 * len(rows),
        ("getter sites", len(rows), len(visits)),
    )
    return rows


def exercise(path=None, previous=False):
    print(path or "Original")
    markers = set()
    for case in TESTS:
        markers.add(probe(path, case, previous))
        gc.collect()
    [unset] = markers
    return getters(path, previous, unset)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--player", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("machine checks require Python assertions")
    if not (args.previous or args.player):
        parser.error("supply at least one unstripped optimized Linux player")
    machines = player_elf_machines(args.player, args.previous)
    check(set(machines.values()) == {62}, "Linux x86-64 players required")
    original = exercise()
    for previous, paths in ((True, args.previous), (False, args.player)):
        for path in paths:
            gc.collect()
            check(
                exercise(path, previous) == original,
                ("clock getter values differ", path),
            )
            print("PASS", "previous controls" if previous else "player", path)
    if not args.player:
        print("SKIP current Linux player comparison: no current build supplied")


if __name__ == "__main__":
    main()
