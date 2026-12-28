#!/usr/bin/env python3
"""Synthetic FunctionPoints overwrite, directed rounding and queue ownership checks.

Use a new 22-module Linux client per image and each binary's real decoder,
remote handler, sampler, storage and event pump. Do not use player data.
"""

import argparse
import gc
import json
import math
from typing import NamedTuple
from collections import Counter, defaultdict
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, x86_const as x

from history_recording_pair import HIGH, LinuxRoom, arm_targets
from linux_oracle import LinuxOracle
from macos_history import tsv
from player_machine import DI, DX, SI, SP, IP, CX, player_elf_machines, rustc_196

MASK = 2 * HIGH - 1
SID = 210


def clip(points, start, stop, reverse):
    low, high = (stop, start) if reverse else (start, stop)
    return b"".join(
        points[i : i + 16]
        for i in range(0, len(points), 16)
        if low <= unpack("<d", points[i : i + 8])[0] <= high
    )


def published(key, kept):
    return kept[:16] + kept[-16:-8] + pack("<I", key)


class Checkpoint(NamedTuple):
    key: int
    decoded: bytes
    flip: bool
    before: bytes | None
    raw: bytes | None
    stored: bytes | None
    queue: list[bytes]
    other: bool
    owner: bool | None
    publish: bool
    replaced: bool


def validate(row):
    key, decoded, flip, state, raw, stored, queue, other, owner, publish, replaced = row
    start, y, stop, k = unpack("<dddI", decoded)
    assert k == key and other
    if raw is None:
        assert (
            not queue
            and stored == state
            and owner is None
            and not publish
            and not replaced
        )
        return
    assert len(raw) % 16 == 0 and raw[:16] == decoded[:16] and owner
    assert clip(raw, start, stop, flip) == stored
    assert queue == ([published(key, stored)] if stored else [])
    assert publish == bool(stored) and replaced


def negative_controls(rows):
    """Mutate one observation at a time; do not change guest state."""
    count = 0
    for label, row in rows:
        edits = [
            dict(other=False),
            dict(key=row.key + 1),
            dict(replaced=not row.replaced),
            dict(publish=not row.publish),
        ]
        if row.raw is None:
            edits.append(dict(stored=b"" if row.before is None else None))
        else:
            edits.extend(
                [
                    dict(owner=False),
                    dict(stored=row.stored[:-16] if row.stored else None),
                ]
            )
            if row.queue:
                bad = bytearray(row.queue[0])
                bad[16] ^= 1
                edits.extend([dict(queue=[]), dict(queue=[bytes(bad)])])
                if row.queue[0] != row.decoded:
                    edits.append(dict(queue=[row.decoded]))
            else:
                edits.append(dict(queue=[row.decoded]))
        for edit in edits:
            try:
                validate(row._replace(**edit))
            except AssertionError:
                count += 1
            else:
                raise AssertionError(("missed changed observation", label, edit))
    return count


class Paths:
    def __init__(self, path):
        self.g = g = LinuxRoom(path)
        self.none = HIGH if path is None or rustc_196(path) else MASK
        self.summary = Counter()
        self.sites = defaultdict(set)
        self.rows = []
        self.path = path
        g.open_client()
        ms = [g.rq(h + 16) for h in LinuxOracle.buckets(g, g.rq(g.modules) + 24, 32)]
        assert len(ms) == 22
        (self.f,) = [
            p
            for p in ms
            if g.blocks[p][0] == 56
            and self.words(p, 6) == (1, 2, 0, p, g.queue, g.rq(g.modules))
        ]
        self.arc = g.rq(self.f + 48)
        assert self.arc in g.blocks and not self.table()
        self.team = self.listener("Team")
        self.mode = self.listener("Mode")
        assert len({self.f, self.team, self.mode}) == 3
        self.dispatching = False
        self.sampler = (
            g.pick("::GraphwarShotCalculator>::calculate_function")
            if path
            else 0x3C2530
        )
        self.writer = (
            g.pick("::GraphwarFunctionManager>::set_function_points")
            if path
            else 0x456810
        )
        self.sites["remote"].add(g.remote)
        self.sites["sample"].add(self.sampler)
        self.sites["store"].add(self.writer)
        self.sites["deserialize"].add(g.decoder)
        for pc, hook in [(self.sampler, self.sample), (self.writer, self.store)]:
            assert pc not in g.hooks
            g.uc.hook_add(UC_HOOK_CODE, hook, begin=pc, end=pc)
        for p, name in [
            (self.f, "F"),
            (self.team, "T"),
            (self.mode, "M"),
            (g.queue + 48, "Q"),
        ]:
            g.uc.hook_add(UC_HOOK_MEM_WRITE, self.transition, name, begin=p, end=p + 7)
        self.returns = set()
        g.uc.ctl_flush_tb()

    def words(self, p, n):
        return unpack(f"<{n}Q", self.g.rd(p, n * 8))

    def listener(self, s):
        g = self.g
        if self.path:
            pcs = arm_targets(
                g.names,
                f"::Graphwar{s}Manager>::subscribe_to_events_event_handler::"
                + "{closure#0}",
            )
        else:
            (pc,) = [
                r["linux_body"]
                for r in tsv("manager_callbacks.tsv")
                if r["owner"] == f"Graphwar{s}Manager"
                and r["consumer"] == "new_connection_event"
            ]
            pcs = {int(pc, 16)}
        (rc,) = [
            g.rq(g.rq(v + 8))
            for b in LinuxOracle.buckets(g, g.handler + 8, 56)
            if g.rq(b) == 5
            for v in LinuxOracle.buckets(g, b + 8, 24)
            if g.rq(g.rq(v + 16) + 32) in pcs
        ]
        return rc

    def table(self):
        g = self.g
        t = {g.u32(b): b for b in LinuxOracle.buckets(g, self.arc + 24, 120)}
        assert len(t) == g.rq(self.arc + 48)
        return t

    def vector(self, p):
        g = self.g
        cap, b, n = self.words(p, 3)
        if cap == self.none:
            return None
        assert 0 <= n <= cap <= 32768 and g.blocks[b] == (cap * 16, 8)
        return cap, b, g.rd(b, n * 16) if n else b""

    def status(self, locked=False, queue=False):
        g = self.g
        assert self.words(self.f, 3) == (2, 2, MASK)
        assert self.words(self.team, 3)[::2] == (2, 0)
        assert self.words(self.mode, 3)[::2] == (1, 0)
        assert g.u32(self.arc + 16) == int(locked)
        assert g.rq(g.queue + 16) == (MASK if queue else 0)

    def sample(self, u, pc, n, user):
        g = self.g
        assert self.dispatching and not self.visits
        self.status()
        assert (u.reg_read(DX) & 1, u.reg_read(CX) & 1) == (self.flip, self.ode)
        args = pack(
            "<3Q", *(u.reg_read(x.UC_X86_REG_XMM0 + i) & MASK for i in range(3))
        )
        assert args == self.decoded[:16] + pack("<d", 0.01)
        self.visits.append("sample")
        self.rawptr = u.reg_read(DI)
        back = g.rq(u.reg_read(SP))
        if back not in self.returns:
            u.hook_add(UC_HOOK_CODE, self.returned, begin=back, end=back)
            self.returns.add(back)
        self.sites["sample-return"].add(back)

    def returned(self, u, pc, n, user):
        assert self.dispatching and self.visits == ["sample"]
        self.status()
        self.raw = self.vector(self.rawptr)
        self.visits.append("raw")

    def store(self, u, pc, n, user):
        g = self.g
        assert self.dispatching and self.visits == ["sample", "raw"]
        self.status()
        assert (u.reg_read(DI), u.reg_read(SI) & 0xFFFFFFFF) == (self.f + 24, self.key)
        self.kept = self.vector(u.reg_read(DX))
        assert self.raw[:2] == self.kept[:2] and self.before == self.vector(self.cell)
        self.sites["store-return"].add(g.rq(u.reg_read(SP)))
        self.visits.append("write")

    def transition(self, u, op, p, n, value, name):
        if not self.dispatching:
            return
        if name == "Q":
            assert self.visits == ["sample", "raw", "write"] and n == 8
            assert value == self.queue_before + 1 and self.before == self.vector(
                self.cell
            )
            self.status(True, True)
            self.sites["append"].add(u.reg_read(IP))
            self.visits.append("queue")
        else:
            assert n == 8
            self.borrow.append((name, value))

    def replace(self, u, op, p, n, value, data):
        g = self.g
        self.status(True, False)
        assert self.visits[:3] == ["sample", "raw", "write"]
        if self.before:
            assert self.before[1] not in g.blocks, (
                "old storage still alive",
                hex(u.reg_read(IP)),
            )
        if "replace" not in self.visits:
            self.visits.append("replace")
        self.sites["overwrite"].add(u.reg_read(IP))
        self.mask.update(range(p - self.cell, p - self.cell + n))

    def decode(self, tag, obj):
        g = self.g
        wire = json.dumps(obj, separators=(",", ":"), allow_nan=False).encode()
        e = g.alloc(72)
        b = g.alloc(len(wire))
        g.wr(b, wire)
        g.invoke(g.decoder, e, b, len(wire))
        assert g.rq(e) == HIGH + tag
        return e

    def queue(self):
        g = self.g
        cap, b, h, n = self.words(g.queue + 24, 4)
        assert n <= cap and not g.rq(g.queue + 72)
        rows = []
        for i in range(n):
            p = b + ((h + i) % cap) * 72
            assert g.rq(p) == HIGH + 37
            rows.append(g.rd(p + 8, 28))
        return rows

    def drain(self):
        g = self.g
        g.invoke(g.pump, g.handler)
        assert not self.queue()

    def setup(self, tag, kind, **fields):
        g = self.g
        assert not self.queue()
        e = self.decode(tag, {kind: fields})
        g.invoke(g.remote, e, g.client, g.modules)
        self.drain()
        self.summary["setup"] += 1

    def points(
        self,
        label,
        start,
        y,
        end,
        *,
        key=SID,
        flip=False,
        ode=False,
        missing=None,
        drain=True,
    ):
        g = self.g
        self.key, self.flip, self.ode = key, flip, ode
        e = self.decode(
            37,
            dict(
                FunctionPoints=dict(owner_id=key, start_x=start, start_y=y, end_x=end)
            ),
        )
        self.decoded = g.rd(e + 8, 28)
        assert self.decoded[:16] == pack("<dd", start, y) and g.u32(e + 32) == key
        self.visits, self.borrow = [], []
        self.mask = set()
        self.raw = self.kept = self.before = None
        cells = self.table()
        self.cell = cells[key] + 80 if key in cells else None
        rest = {sid: g.rd(p, 120) for sid, p in cells.items() if sid != key}
        if self.cell:
            self.before = self.vector(self.cell)
            prefix = g.rd(self.cell - 80, 80)
            stamps = g.rd(self.cell + 24, 16)
            hook = g.uc.hook_add(
                UC_HOOK_MEM_WRITE, self.replace, begin=self.cell, end=self.cell + 23
            )
        if missing:
            if missing == "team":
                assert self.before and self.before[2]
            else:
                assert not self.cell
        old = self.queue()
        self.queue_before = len(old)
        nfrees = len(g.frees)
        self.dispatching = True
        g.uc.ctl_flush_tb()
        g.invoke(g.remote, e, g.client, g.modules)
        self.dispatching = False
        now = self.queue()
        assert now[: len(old)] == old and self.table() == cells
        assert self.borrow == (
            [("F", 2), ("T", 2)]
            + ([] if missing else [("M", 2), ("M", 1)])
            + [("T", 1), ("F", 1)]
        ), (label, self.borrow)
        assert (
            g.rq(self.f + 16)
            == g.rq(self.team + 16)
            == g.rq(self.mode + 16)
            == g.u32(self.arc + 16)
            == 0
        )
        if self.cell:
            g.uc.hook_del(hook)
            assert prefix == g.rd(self.cell - 80, 80) and stamps == g.rd(
                self.cell + 24, 16
            )
        after = self.vector(self.cell) if self.cell else None
        if missing:
            assert not self.visits and not self.mask and after == self.before
            self.summary["missing"] += 1
        else:
            assert self.mask == set(range(24)) and self.kept == after
            assert self.visits == ["sample", "raw", "write"] + (
                ["queue"] if self.kept[2] else []
            ) + ["replace"]
            if self.before:
                assert (
                    self.before[1] != after[1]
                    and g.frees[nfrees:].count(self.before[1]) == 1
                )
                self.summary["overwrites"] += 1
            self.summary["samples"] += 1
            self.summary["raw"] += len(self.raw[2]) // 16
            self.summary["kept"] += len(after[2]) // 16
            self.summary["empty"] += int(not after[2])
            self.summary["published"] += len(now) - len(old)
        row = Checkpoint(
            key,
            self.decoded,
            flip,
            self.before and self.before[2],
            self.raw and self.raw[2],
            after and after[2],
            now[len(old) :],
            all(g.rd(cells[sid], 120) == tail for sid, tail in rest.items()),
            self.kept and self.kept[:2] == self.raw[:2],
            "queue" in self.visits,
            "replace" in self.visits,
        )
        validate(row)
        self.rows.append((label, row))
        if drain:
            self.drain()
        return row

    def suite(self):
        s = self.setup
        p = self.points
        p("missing-both", 24.0, 0.0, 25.0, missing="both")
        s(24, "TeamInfo", entity_id=SID, team="Team1")
        p("missing-function", 24.0, 0.0, 25.0, missing="function")
        s(35, "FunctionInfo", owner_id=SID, function="0", corrected_function="0")
        s(36, "FunctionActive", owner_id=SID, active_tick=100)
        s(35, "FunctionInfo", owner_id=SID + 1, function="0", corrected_function="0")
        s(24, "TeamInfo", entity_id=SID + 1, team="Team2")
        p("other-owner", -24.75, 0.0, -24.79, key=SID + 1, flip=True)
        for sign in [1, -1]:
            rev = sign == -1
            prefix = "right" if rev else "left"
            x = sign * 24.75
            full = p(prefix + "-to-edge", x, 0.0, sign * 25.0, flip=rev)
            raw = full.raw
            assert raw == full.stored and len(raw) > 9 * 16
            chosen = sign * float.fromhex("0x1.8d33333333330p+4")
            assert raw[8 * 16 : 8 * 16 + 8] == pack("<d", chosen)
            for label, end in (
                ("exact", chosen),
                ("inside", math.nextafter(chosen, x)),
                ("outside", math.nextafter(chosen, sign * 25.0)),
            ):
                row = p(prefix + "-" + label, x, 0.0, end, flip=rev, drain=False)
                actual = unpack("<d", row.decoded[16:24])[0]
                assert (
                    actual == end
                    and len(row.stored) == (8 if label == "inside" else 9) * 16
                )
                if self.path is None:
                    print(
                        prefix,
                        label,
                        end.hex(),
                        "decoded",
                        actual.hex(),
                        "len",
                        len(row.stored) // 16,
                    )
            p(prefix + "-inverted", x, 0.0, x - sign * 0.125, flip=rev, drain=False)
            row = p(prefix + "-single", x, 0.0, x, flip=rev, drain=False)
            assert row.stored == pack("<dd", x, 0.0)
            row = p(prefix + "-after-single", x, 0.0, x + sign * 0.03125, flip=rev)
            assert row.queue[0] != row.decoded
            s(25, "RemoveTeam", entity_id=SID)
            p(prefix + "-lost-team", x, 0.0, x - sign * 0.125, flip=rev, missing="team")
            s(24, "TeamInfo", entity_id=SID, team="Team2" if not rev else "Team1")
        for ode in (False, True):
            if ode:
                s(46, "FunctionModeInfo", function_mode="DiffEqFunction")
            expr = "1" if ode else "x+14.875"
            s(35, "FunctionInfo", owner_id=SID, function=expr, corrected_function=expr)
            s(36, "FunctionActive", owner_id=SID, active_tick=111)
            for rev in [False, True]:
                s(24, "TeamInfo", entity_id=SID, team="Team2" if rev else "Team1")
                for neg in [False, True]:
                    x = -0.0 if neg else 0.0
                    name = f"{'ode' if ode else 'normal'}-team{1 + int(rev)}-start{'-' if neg else '+'}0"
                    row = p(name, x, 14.875, -x, flip=rev, ode=ode)
                    assert row.stored == pack("<dd", x, 14.875)
                row = p(
                    name + "-full", x, 14.875, -1.0 if rev else 1.0, flip=rev, ode=ode
                )
                assert len(row.stored) > 16
        assert self.summary == dict(
            missing=4,
            setup=18,
            samples=27,
            raw=609,
            kept=197,
            empty=2,
            published=25,
            overwrites=23,
        )
        assert not self.queue()
        return self.rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True, action="append")
    args = parser.parse_args()
    machines = player_elf_machines(args.player)
    assert set(machines.values()) == {62}
    ref = None
    for path in [None, *args.player]:
        p = Paths(path)
        rows = p.suite()
        if ref is None:
            ref = rows
        else:
            assert len(ref) == len(rows)
            for orig, new in zip(ref, rows):
                assert orig == new, (
                    path,
                    orig[0],
                    new[0],
                    [
                        (
                            i,
                            len(a) if isinstance(a, bytes) else str(a)[:72],
                            len(b) if isinstance(b, bytes) else str(b)[:72],
                        )
                        for i, (a, b) in enumerate(zip(orig[1], new[1]))
                        if a != b
                    ],
                )
        rejected = negative_controls(rows)
        print(
            "OK",
            len(rows),
            dict(p.summary),
            "rejected",
            rejected,
            {k: sorted(map(hex, v)) for k, v in p.sites.items()},
        )
        del p
        gc.collect()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Verification requires Python assertions")
    main()
