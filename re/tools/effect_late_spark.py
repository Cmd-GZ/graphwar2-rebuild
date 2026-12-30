#!/usr/bin/env python3
"""Compare expired-on-arrival Spark groups, pause, and the next group's RNG stream.

Advance the clock by hand without sending intervening Tick events. Use guest
EffectInfo handling, process and draw with controlled scene handles, clock and
random words. Compare line calls, not rendered pixels.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE

from effect_group_lifetime import REFERENCE, uint
from effect_pending_pair import Run
from linux_oracle import SHA256, emu
from player_machine import DI, player_elf_machines
from setup_pair import eq, q


class Spark(Run):
    def __init__(self, path):
        super().__init__(path)
        at = self.entries["prune"]
        self.m.uc.hook_add(UC_HOOK_CODE, self.before_prune, begin=at, end=at)
        self.m.uc.ctl_flush_tb()
        self.pruning = []

    def before_prune(self, u, *_):
        eq(u.reg_read(DI), self.scene + 48)
        self.pruning.append(self.sample()[2])

    def frame(self, t, paused):
        m = self.m
        m.wr(self.clock + 32, q(0) + uint(0 if paused else self.running))
        m.wr(self.clock + 64, uint(t))
        self.calls, self.steps, self.starts = [], [], []
        self.prims, self.pruning = [], []
        events = self.run("process", "client")
        eq(events.count(("redraw", 1, 1)), 1)
        self.run("draw", "client")
        self.consumed()
        eq(m.u32(self.clock + 64), t)
        eq(m.rd(self.scene + 96, 16), self.cache)
        eq(self.prims[0][0], "transform")
        assert all(k == "line" for k, _ in self.prims[1:])
        return (
            self.sample(),
            self.calls,
            self.starts,
            self.steps,
            self.prims,
            self.draws,
            tuple(self.pruning),
        )


def lines(prims):
    n = positive = same = 0
    for name, raw in prims[1:]:
        eq(name, "line")
        x, y, u, v, _, _, _, _, alpha = unpack("<9f", raw)
        assert 0.0 <= alpha <= 1.0
        n += 1
        positive += alpha > 0
        same += (x, y) == (u, v)
    return n, positive, same


def exercise(path, t, paused=False, solid=False):
    s = Spark(path)
    m = s.m
    arc = m.rq(m.rq(s.scene + 96) + 24 + 24)
    eq(m.rq(arc + 40), 600000)
    grid = m.rq(arc + 32)
    eq(m.rd(grid, 600000), b"\xff" * 600000)
    if solid:
        m.wr(grid, bytes(600000))
    rows = []
    if t is not None:
        rows.append(s.go(100, "info", 2, 31, 100))
        entry = rows[0][0][0]
        eq(entry, {31: pack("<ddIB", -0.5, 2.0, 100, 2)})
        eq(rows[0][0][1:], ((31,), {}))
        eq(rows[0][-1], 0)
        first = s.frame(t, paused)
        rows.append(first)
        (table, pending, groups), calls, starts, steps, prims, words, pruning = first
        eq((table, pending), (entry, ()))
        retained = paused or t < 145
        eq(sorted(groups), [31] if retained else [])
        eq(calls, ["build", "step"] + ([] if paused else ["prune"]))
        eq(words, 384)
        if paused:
            eq(pruning, ())
        else:
            eq([sorted(g) for g in pruning], [[31]])
        [(_, particles)] = starts
        eq(particles[40::41], bytes([4]) * 96)
        eq(steps, [(100, t, unpack("<Q", pack("<d", (t - 100) / 60.0))[0])])
        if retained:
            eq(groups[31][1][40::41], bytes([4]) * 96)
        n, positive, same = lines(prims)
        eq(n, 96 if retained and t <= 150 else 0)
        eq(same, n if solid else 0)
        if n:
            # Positive alphas on the supplied word stream, not a general law.
            eq(positive, 96 if solid else (5, 5, 4, 1, 0, 0, 0)[t - 144])
        print(
            "spark",
            t,
            "paused",
            paused,
            "solid",
            solid,
            "lines/positive/zero-length",
            n,
            positive,
            same,
        )
        if paused:
            again = s.frame(t, True)
            rows.append(again)
            eq(again[0], first[0])
            eq(again[1:4], ([], [], []))
            eq(again[4:], first[4:])
            resume = s.frame(t, False)
            rows.append(resume)
            eq(resume[:4], ((entry, (), {}), ["prune"], [], []))
            eq(lines(resume[4]), (0, 0, 0))
            eq(resume[5:], (384, (groups,)))
        if t == 144:
            rows.append(s.frame(145, False))
            eq(rows[-1][0], (entry, (), {}))
            eq(lines(rows[-1][4]), (0, 0, 0))
        if t > 145:
            return rows, None

    # Keep this group's start and position fixed. Do not draw its polygons.
    rows.append(s.go(146, "info", 0, 32, 146))
    rows.append(s.go(146, "process"))
    (_, pending, groups), calls, _, starts, words = rows[-1]
    eq((pending, sorted(groups)), ((), [32]))
    eq((calls, starts, words), (["build", "step", "prune"], [groups[32]], 160))
    eq(s.draws, 160 if t is None else 544)
    return rows, groups[32]


def pair(path, previous, last, first_id):
    """Keep the second event fixed. Change the previous kind or use a distinct ID."""
    s = Spark(path)
    rows = []
    ids = (first_id, 31)
    for i, (eid, kind) in enumerate(zip(ids, (previous, last), strict=True)):
        start = 100 if kind == 2 else 145
        item = s.go(145, "info", kind, eid, start)
        rows.append(item)
        (registered, pending, groups), calls, steps, starts, words = item
        eq(set(registered), set(ids[: i + 1]))
        eq(registered[eid], pack("<ddIB", kind - 2.5, 4.0 - kind, start, kind))
        eq(
            (pending, groups, calls, steps, starts, words),
            (ids[: i + 1], {}, ["info"], [], [], 0),
        )
    if last == 2:
        item = s.frame(145, True)
        (table, pending, groups), calls, starts, steps, prims, words, pruning = item
        eq((len(prims), pruning), (1 + len(groups) * 96, ()))
        eq(steps, [(100, 145, 0x3FE8000000000000)] * 2)
        eq((calls, words), (["build", "step"] * 2, 768))
        if first_id == 31:
            eq(lines(prims), (96, 1, 0))
    else:
        item = s.go(145, "process")
        (table, pending, groups), calls, steps, starts, words = item
        eq(steps, [(145, 145, 0)] * 2)
        eq((calls, words), (["build", "step"] * 2 + ["prune"], 320))
    rows.append(item)
    eq((table, pending, set(groups)), (registered, (), set(ids)))
    eq([len(x) for _, x in starts], [41 * (96 if last == 2 else 80)] * 2)
    assert starts[0][1] != starts[1][1]
    return rows, starts, groups


def duplicates(path, traces):
    for last in (0, 2):
        rows, starts, groups = pair(path, last, last, 32)
        traces[("control", last)] = rows
        assert groups[31][1] != groups[32][1]
        gc.collect()
        for previous in (0, 2):
            rows, actual, kept = pair(path, previous, last, 31)
            eq(actual, starts)
            eq(kept[31], groups[31])
            traces[("twice", previous, last)] = rows
            gc.collect()
        print(
            "last type",
            last,
            "second group retained",
            sha256(groups[31][1]).hexdigest(),
        )


def suite(path):
    traces, explosions = {}, []
    for case in [
        (None,),
        (144,),
        (145,),
        (145, True),
        (145, True, True),
        (146, True),
        (147, True),
        (148, True),
        (149, True),
        (150, True),
        (151, True),
    ]:
        rows, group = exercise(path, *case)
        traces[case] = rows
        if group is not None:
            explosions.append(group)
        gc.collect()
    # The paused group is byte-identical to the one discarded when running.
    [doomed] = traces[(145,)][1][-1]
    eq(doomed, traces[(145, True)][1][0][2])
    frames = [row for rows in traces.values() for row in rows if len(row) == 7]
    eq(len(frames), 27)
    metrics = [lines(row[4]) for row in frames]
    eq(tuple(map(sum, zip(*metrics, strict=True))), (1440, 217, 192))
    eq(sum(len(row[4][0][1]) for row in frames), 540)
    clean, *late = explosions
    eq(len(late), 4)
    assert all(g == late[0] for g in late)
    eq(clean[0], late[0][0])
    n = sum(
        clean[1][i : i + 41] != late[0][1][i : i + 41] for i in range(0, 80 * 41, 41)
    )
    eq(n, 80)
    print(
        "next Explosion",
        n,
        "changed particles",
        *(sha256(g[1]).hexdigest() for g in (clean, late[0])),
    )
    duplicates(path, traces)
    return traces


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, nargs="+", required=True)
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    if set(player_elf_machines(args.player).values()) != {62}:
        ap.error("expected Linux x86-64 players")
    emu.SO = str(REFERENCE.resolve())
    eq(sha256(REFERENCE.read_bytes()).hexdigest(), SHA256)
    print("reference", SHA256)
    expected = suite(None)
    for path in args.player:
        actual = suite(path)
        eq(actual.keys(), expected.keys())
        for case, left in expected.items():
            right = actual[case]
            for j, (a, b) in enumerate(zip(left, right, strict=True)):
                assert a == b, (
                    path,
                    case,
                    j,
                    [x == y for x, y in zip(a, b, strict=True)],
                )
        print(
            "PASS",
            len(actual),
            "cases",
            sum(map(len, actual.values())),
            "samples",
            sha256(path.read_bytes()).hexdigest(),
        )


if __name__ == "__main__":
    main()
