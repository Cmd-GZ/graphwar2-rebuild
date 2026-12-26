#!/usr/bin/env python3
"""Observe the registry DURING a last-owner replacement using the real recorder.

Extends game_recorder_oracle.replace_recorder by inspecting both strong
references as the old value is being destroyed, with optional player comparison.
Re-enter only the recorder registration code on each side. No assertion of
reachability through a normal player action.
"""

import argparse
from pathlib import Path
from unicorn import UC_HOOK_MEM_WRITE
from game_recorder_oracle import Recorder
from linux_oracle import _require as check, LinuxOracle, emu
from player_machine import IP
from module_registration import MASK, Player, start_recorder


def run(path=None, baseline=False):
    if path:
        m = Player(path, False)
        m.watch.finish("player client")
        old = m.watch.insertions[-1][1]
    else:
        m = Recorder()
        old = m.me
    c = m.rq(m.client + 64)

    def counts(ptr):
        return (m.rq(ptr), m.rq(ptr + 8))

    def subs():
        return sum(
            1
            for header in LinuxOracle.buckets(m, m.client + 16, 56)
            for _ in LinuxOracle.buckets(m, header + 8, 24)
        )

    initial = (counts(c), counts(m.rq(m.client)))
    check(
        subs() == 101 and counts(old) == (1, 34) and m.rq(c + 48) == 23,
        ("start", subs(), counts(old)),
    )
    (slot,) = (
        p + 16 for p in LinuxOracle.buckets(m, c + 24, 32) if m.rq(p + 16) == old
    )
    writes = []

    def dying(u, op, p, n, v, _):
        if p == old:
            q = m.rq(slot)
            check(n == 8 and v == 0 and q != old, ("old strong write", n, v, q))
            writes.append(
                (hex(u.reg_read(IP)), q, counts(q), m.rq(c + 16), m.rq(c + 48))
            )

    m.uc.hook_add(UC_HOOK_MEM_WRITE, dying)
    m.uc.ctl_flush_tb()
    if path:
        start_recorder(m)
    else:
        stack = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
        m.wr(stack + 0x48, m.rd(m.client, 72))
        m.invoke_sparse(0x515611, stack=stack)
        m.wr(m.client, m.rd(stack + 0x48, 72))
    new = m.rq(slot)
    print(
        "player" if path else "original",
        "old zero write (PC, slot, counts, borrow, entries)",
        writes,
        "final",
        counts(old),
        counts(new),
        subs(),
        "callbacks",
    )
    check(
        len(writes) == 1
        and writes[0][1:] == (new, (1 if baseline else 2, 34), MASK, 23),
        writes,
    )
    check(
        counts(old) == (0, 32) and counts(new) == (1, 34) and subs() == 133,
        "destroy and replace",
    )
    check(
        initial == (counts(c), counts(m.rq(m.client)))
        and m.rq(c + 16) == 0
        and m.rq(c + 48) == 23,
        "registry",
    )


def main():
    if not __debug__:
        raise RuntimeError("run without -O")
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--baseline", type=Path)
    group.add_argument("--player", type=Path)
    args = ap.parse_args()
    run()
    if path := args.player or args.baseline:
        run(path, baseline=bool(args.baseline))
    print("PASS duplicate recorder")


if __name__ == "__main__":
    main()
