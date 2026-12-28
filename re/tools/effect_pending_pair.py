#!/usr/bin/env python3
"""Track EffectInfo from the registry into the drawer across expiry and ID reuse.

Use the real Linux event pump, manager, and process callbacks. Clocks, scene
handles, Tick payloads and random words are controlled. No GPU calls.
"""

import argparse
import gc
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_CODE

from effect_group_lifetime import Session, REFERENCE, uint
from linux_oracle import SHA256, LinuxOracle, emu
from player_machine import DI, player_elf_machines
from setup_pair import eq, q

MAX = 2**32 - 1


class Run(Session):
    def __init__(self, path):
        super().__init__(path)
        self.fx = self.m.registry[-9][-1] + 24 if self.original else self.m.managers[14]
        pc = 0x519D80 if self.original else self.m.pick("::GraphwarEffectManager>::tick")
        self.m.uc.hook_add(UC_HOOK_CODE, self.check_tick, begin=pc, end=pc)
        self.m.uc.ctl_flush_tb()
        print("manager tick", hex(pc))

    def check_tick(self, u, pc, size, ud):
        eq(u.reg_read(DI), self.fx)
        self.checks.append(self.m.u32(self.clock + 64))

    def step_begin(self, u):
        self.starts.append(self.group(u.reg_read(DI)))
        super().step_begin(u)

    def group(self, addr):
        m = self.m
        n, buf = m.rq(addr + 16), m.rq(addr + 8)
        assert n in (64, 80, 96), n
        return m.rd(addr + 16, 36), b"".join(m.rd(buf + 48 * i, 41) for i in range(n))

    def sample(self):
        m = self.m
        managers = {m.u32(r): m.rd(r + 8, 21) for r in LinuxOracle.buckets(m, self.fx + 24, 32)}
        eq(len(managers), m.rq(self.fx + 48))
        pending = tuple(m.u32(m.rq(self.scene + 8) + 4 * i) for i in range(m.rq(self.scene + 16)))
        groups = {m.u32(r): self.group(r + 8) for r in LinuxOracle.buckets(m, self.scene + 48, 64)}
        eq(len(groups), m.rq(self.scene + 72))
        return managers, pending, groups

    def go(self, t, action, *args):
        self.calls, self.steps, self.starts, self.checks = [], [], [], []
        m = self.m
        m.wr(self.clock + 32, q(0) + uint(self.running))
        m.wr(self.clock + 64, uint(t))
        words = self.draws
        if action == "info":
            typ, eid, start = args
            self.deliver(44, pack("<ddIIB", typ - 2.5, 4.0 - typ, eid, start, typ))
        elif action == "tick":
            self.deliver(0, uint(args[0]))
        else:
            assert action == "process"
            events = self.run("process", "client")
            eq(events.count(("redraw", 1, 1)), 1)
        eq(self.checks, [t] if action == "tick" else [])
        eq(m.u32(self.clock + 64), t)
        self.consumed()
        return self.sample(), self.calls, self.steps, self.starts, self.draws - words


def exercise(path, with_stale):
    a, b = Run(None), Run(path)
    counts = Counter()

    def pair(t, act, *args):
        left = a.go(t, act, *args)
        right = b.go(t, act, *args)
        assert left == right, (
            t,
            act,
            args,
            [x == y for x, y in zip(left, right, strict=True)],
        )
        (m, p, g), calls, steps, before, words = left
        eq(len(before), calls.count("step"))
        counts.update(calls)
        counts.update(operations=1, words=words)
        print(
            f"clock={t} {act}",
            *args,
            "registry",
            sorted(m),
            "pending",
            p,
            "groups",
            sorted(g),
            "build",
            calls.count("build"),
            "words",
            words,
        )
        if act == "info":
            kind, eid, start = args
            eq(m[eid], pack("<ddIB", kind - 2.5, 4.0 - kind, start, kind))
            eq(p[-1], eid)
        return m, p, g, before

    # First compare stale IDs with a clean queue using the same RNG prefix.
    t = 0xFFFFFFF0
    ids = (31, 32, 33, 34)
    if with_stale:
        for i, key in enumerate(ids):
            pair(t - 1, "info", i, key, t)
        reg, p, g, _ = pair(t - 1, "process")
        eq((sorted(reg), p, g), (list(ids), ids, {}))
        eq(pair(t - 1, "tick", 0)[:3], ({}, ids, {}))
        for now in (t - 1, t, MAX, 0):
            eq(pair(now, "process")[:3], ({}, ids, {}))
    for i, key in enumerate(ids):
        pair(0, "info", 3 - i, key, 3)
    pending = ids * 2 if with_stale else ids
    m, p, g, first = pair(2, "process")
    eq((sorted(m), p, g, first), (list(ids), pending, {}, []))
    m, p, g, starts = pair(3, "process")
    eq((p, len(starts), a.draws), ((), len(pending), 928 * (len(pending) // 4)))
    for key, (header, _) in zip(pending, starts, strict=True):
        eq(header[8:28], m[key][:20])
    assert g == dict(zip(ids, starts[-4:], strict=True))
    if not with_stale:
        return g, counts
    reg, pending, groups, _ = pair(3603, "tick", 0)
    eq((reg, pending, set(groups)), ({}, (), set(ids)))
    eq(pair(3603, "process")[:3], ({}, (), {}))

    # On a normal clock each group expires before the registry entry.
    for i in range(4):
        pair(99, "info", i, 21 + i, 100)
    all_ids = {21, 22, 23, 24}
    for now, want in (
        (99, set()),
        (100, all_ids),
        (124, all_ids),
        (125, {22, 23, 24}),
        (144, {22, 23, 24}),
        (145, {22, 24}),
        (769, {22, 24}),
        (770, set()),
    ):
        reg, _, groups, _ = pair(now, "process")
        eq((set(reg), set(groups)), (all_ids, want))
    eq(set(pair(3699, "tick", 1)[0]), all_ids)
    eq(pair(3700, "tick", 0)[0], {})

    # At t+25 / t+45 the short groups still have high unsigned deadlines.
    # The registry and the two longer groups have already wrapped.
    t = 0xFFFFFFD0
    for i in range(4):
        pair(t, "info", i, 51 + i, t)
    reg, p, groups, before = pair(t, "process")
    eq((len(reg), p, set(groups), len(before)), (4, (), {51, 53}, 4))
    reg, _, groups, _ = pair(t, "tick", 0)
    eq((reg, set(groups)), ({}, {51, 53}))
    for dt, want in (
        (0, {51, 53}),
        (24, {51, 53}),
        (25, {53}),
        (44, {53}),
        (45, set()),
    ):
        eq(set(pair(t + dt, "process")[2]), want)

    # A future replacement changes the registry immediately, not the old group.
    pair(40, "info", 0, 80, 40)
    old = pair(40, "process")[2][80]
    m, p, groups, _ = pair(41, "info", 2, 80, 44)
    assert p == (80,) and groups[80] == old
    for now in (41, 43):
        assert pair(now, "process")[:3] == (m, (80,), groups)
    replaced = pair(44, "process")[2][80]
    eq(replaced[0][8:28], m[80][:20])
    for now in (65, 88):
        assert pair(now, "process")[2][80] == replaced
    eq(pair(89, "process")[2], {})
    for now in (3640, 3643):
        eq(pair(now, "tick", MAX)[0], m)
    eq(pair(3644, "tick", MAX)[0], {})

    # Observe both sides of exactly the wrapped deadline.
    for i in range(4):
        pair(0, "info", i, 61 + i, 0xFFFFFFF0)
    for now, remaining in ((3583, 4), (3584, 0)):
        for action in (("tick", MAX), ("process",)):
            reg, p, groups, _ = pair(now, *action)
            eq((len(reg), p, groups), (remaining, (61, 62, 63, 64), {}))
    return (dict(zip(ids, starts[:4], strict=True)), g), counts


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--player", type=Path, action="append", required=True)
    ap.add_argument("--check", action="store_true", required=True)
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    if set(player_elf_machines(args.player).values()) != {62}:
        ap.error("expected a Linux x86-64 player")
    emu.SO = str(REFERENCE.resolve())
    eq(sha256(REFERENCE.read_bytes()).hexdigest(), SHA256)
    for path in args.player:
        compare(path)
        gc.collect()


def compare(path):
    fresh, ctl = exercise(path, False)
    gc.collect()
    (first, last), trace = exercise(path, True)
    assert first == fresh
    for key in fresh:
        assert first[key][0] == last[key][0] and first[key][1] != last[key][1]
    eq(ctl, Counter(info=4, operations=6, words=928, prune=2, build=4, step=4))
    eq(
        trace,
        Counter(info=22, operations=63, words=4256, prune=31, tick=10, build=18, step=24),
    )
    print("PASS clean", dict(ctl), "stale and lifecycle", dict(trace))


if __name__ == "__main__":
    main()
