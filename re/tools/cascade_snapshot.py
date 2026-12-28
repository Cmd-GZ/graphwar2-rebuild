#!/usr/bin/env python3
"""Check queued removals interleaved with snapshots on the shipped and player clients.

Use the existing 22-module emulator harness. The four compared event types are
synthetic inputs, not a transcript of a game. Never assume an absolute hash order.
"""

import argparse
import gc
import hashlib
import struct
from pathlib import Path

from unicorn import UC_HOOK_MEM_WRITE

from history_recording_pair import LinuxRoom, arm_targets
from linux_oracle import LinuxOracle
from macos_history import tsv
from player_machine import player_elf_machines
from team_ingress import Android, Room, HIGH, MASK

TRACK = (5, 14, 15, 23)
INITIAL = [
    (15, 210, 20),
    (15, 211, 20),
    (15, 212, 21),
    (23, 17),
    (23, 1),
    (23, 0),
    (23, 17),
    (23, 42),
]
BURST = [(5, 11), (14, 20), (14, 20), (14, 17), (14, 17), (5, 12)]
STALE = [(14, 210), (14, 17)]
REUSE = [(15, 210, 21), (23, 17), (5, 13)]


def verify(got, expected):
    assert got == expected, (got, expected)


def reject_changes(got, wanted, n):
    # Force differences even when the two hash-table orders happen to agree.
    i, j = [i for i, r in enumerate(got) if r == (14, 210) or r == (14, 211)]
    first = [idx for idx, r in enumerate(got[:i]) if r[0] == 23]
    assert len(first) == 4 and i == n + 7 and j == i + 1

    def swapped(a, b):
        seq = got.copy()
        seq[a], seq[b] = seq[b], seq[a]
        return seq

    bad = [
        swapped(i, j),
        swapped(first[0], first[1]),
        swapped(n - 1, n),
        got[:j] + got[j + 1 :],
        got + [got[i]],
        got + [(23, 17)],
        got[1:],
    ]
    for altered in bad:
        try:
            verify(altered, wanted)
        except AssertionError:
            continue
        raise AssertionError("accepted a modified snapshot/cascade")
    return len(bad)


class Case:
    queued = Room.queued

    def __init__(self, arm, path, seed):
        g = self.g = (Android if arm else LinuxRoom)(path)
        if not arm:
            g.seed = seed
        if path:
            self.add = g.pick("::GraphwarEventQueue>::add_event")
        else:
            self.add = 0x3D7A40 if arm else 0x3D3530
        g.open_client()
        self.event = g.alloc(72)
        self.tables = {}
        pairs = list(LinuxOracle.buckets(g, g.handler + 8, 56))
        assert sum(g.rq(p + 32) for p in pairs) == 69
        (send,) = [p for p in pairs if g.rq(p) == 5]
        registered = [
            (g.rq(g.rq(v + 16) + 32), g.rq(g.rq(v + 8)))
            for v in LinuxOracle.buckets(g, send + 8, 24)
        ]
        tags = {}
        for tag, name in [
            (15, "GraphwarSoldierManager"),
            (23, "GraphwarTargetManager"),
        ]:
            if path:
                pcs = arm_targets(
                    g.names,
                    f"::{name}>::subscribe_to_events_event_handler::{{closure#0}}",
                )
            else:
                (row,) = [
                    x
                    for x in tsv("manager_callbacks.tsv")
                    if x["owner"] == name and x["consumer"] == "new_connection_event"
                ]
                pcs = {int(row["android_body" if arm else "linux_body"], 16)}
            (hit,) = [(pc, rc) for pc, rc in registered if pc in pcs]
            pc, rc = hit
            assert g.rq(rc + 24) == rc and g.rq(rc + 32) == g.queue
            assert g.rq(rc + 40) == g.rq(g.modules)
            assert g.rq(rc) == 1 and not g.rq(rc + 16)
            self.tables[tag] = rc + 48
            tags[pc] = tag
        self.order = [tags[pc] for pc, _ in registered if pc in tags]
        assert sorted(self.order) == [15, 23] and len(set(self.tables.values())) == 2
        self.batches = []
        self.before = None
        self.pops = []
        self.pushes = []
        g.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.changed, begin=g.queue + 16, end=g.queue + 16
        )
        g.uc.ctl_flush_tb()
        assert self.rows() == [] and not self.queued()

    def rows(self):
        g = self.g
        result = []
        for tag in self.order:
            t = self.tables[tag]
            assert not g.rq(t - 32)
            entries = list(LinuxOracle.buckets(g, t, 8 if tag == 15 else 4))
            assert len(entries) == g.rq(t + 24)
            for b in entries:
                result.append(
                    (tag, g.u32(b), g.u32(b + 4)) if tag == 15 else (tag, g.u32(b))
                )
        return result

    def payload(self, p):
        g = self.g
        tag = g.rq(p) - HIGH
        if tag == 15:
            return (tag, g.u32(p + 8), g.u32(p + 12))
        if tag in TRACK:
            return (tag, g.u32(p + 8))
        return (tag,)

    def changed(self, uc, op, p, size, v, data):
        # A snapshot at each borrow boundary still observes an inlined push.
        assert size == 8 and p == self.g.queue + 16
        if (v & MASK) == MASK:
            assert self.before is None
            self.before = self.queued()
            return
        assert not v and self.before is not None
        old, self.before = self.before, None
        now = self.queued()
        if len(now) == len(old) + 1:
            assert old == now[:-1]
            self.pushes.append(now[-1])
        elif old:
            assert now == old[1:]
            self.pops.append(old[0])
        else:
            assert not now

    def stage(self, inputs):
        g = self.g
        for row in inputs:
            tag, key, *values = row
            g.wr(
                self.event,
                struct.pack("<QII56x", HIGH + tag, key, values[0] if values else 0),
            )
            if tag == 5:
                # Local notification (same entry as Sync.step), not a remote packet.
                g.invoke(self.add, g.queue + 24, self.event)
                self.pushes.append(row)
            else:
                g.invoke(g.remote, self.event, g.client, g.modules)
        assert self.before is None and not self.pops
        verify(self.queued(), self.pushes)
        verify([r for r in self.pushes if r[0] in TRACK], inputs)

    def pump(self):
        g = self.g
        g.invoke(g.pump, g.handler)
        assert not self.queued() and self.before is None
        verify(self.pops, self.pushes)
        got = [r for r in self.pops if r[0] in TRACK]
        self.batches.append(got.copy())
        self.pushes.clear()
        self.pops.clear()
        return got

    def exercise(self, negative):
        # Both 5s are already queued before the first callback runs. Their
        # snapshots bracket two copies each of the owner and target removals.
        self.stage(INITIAL)
        verify(self.pump(), INITIAL)
        before = self.rows()
        assert sorted(before) == sorted(set(INITIAL))
        children = [(14, r[1]) for r in before if r[0] == 15 and r[2] == 20]
        assert len(children) == 2
        after = [r for r in before if r not in ((15, 210, 20), (15, 211, 20), (23, 17))]
        self.stage(BURST)
        verify(self.rows(), before)
        actual = self.pump()
        verify(self.rows(), after)
        wanted = BURST + before + children + after
        verify(actual, wanted)
        rejected = reject_changes(actual, wanted, len(BURST)) if negative else 0
        # Both setters update the tables immediately. An older queued removal
        # can still delete that new entry before this connection's snapshot.
        self.stage(STALE + REUSE)
        restored = self.rows()
        assert sorted(restored) == sorted(after + REUSE[:2])
        pending = self.pump()
        verify(pending, STALE + REUSE + after)
        verify(self.rows(), after)
        self.stage(STALE)
        verify(self.pump(), STALE)
        self.stage(REUSE)
        restored = self.rows()
        assert sorted(restored) == sorted(after + REUSE[:2])
        readded = self.pump()
        verify(readded, REUSE + restored)
        verify(self.rows(), restored)
        if negative:
            for bad in [STALE + REUSE + restored, REUSE + after]:
                try:
                    verify(bad, pending if bad[0] == STALE[0] else readded)
                except AssertionError:
                    rejected += 1
                else:
                    raise AssertionError("accepted stale ID reuse")
        return (
            self.order,
            children,
            [len(INITIAL), len(actual), len(pending), len(STALE), len(readded)],
            rejected,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player", action="append", default=[], type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    machines = player_elf_machines(args.player)
    if not machines:
        print("Reference-only check. Player comparison not run.")
    guests = [(False, None), (True, None)]
    guests.extend((arch == 183, path) for path, arch in machines.items())
    reference = {}
    for arm, path in guests:
        label = hashlib.sha256(path.read_bytes()).hexdigest() if path else "original"
        for seed in [None] if arm else [1, 77, 123, 12345]:
            case = Case(arm, path, seed)
            order, children, sizes, rejected = case.exercise(args.negative)
            assert sizes == [8, 19, 9, 2, 9] and rejected == (9 if args.negative else 0)
            if path:
                verify(case.batches, reference[arm, seed])
            else:
                reference[arm, seed] = case.batches
            print(
                "Android" if arm else "Linux",
                label,
                "seed",
                seed,
                "subscribers",
                order,
                "cascade",
                children,
                "projected",
                sizes,
                "rejected",
                rejected,
                flush=True,
            )
            del case
            gc.collect()


if __name__ == "__main__":
    main()
