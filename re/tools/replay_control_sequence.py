#!/usr/bin/env python3
"""Compare successive replay commands on a single live object per Linux test case."""

import argparse
from dataclasses import replace
import gc
from pathlib import Path
import struct
from typing import NamedTuple

from checkpoint_build import project
from player_machine import player_elf_machines
from replay_injection_scope import Case, DI, DX, HIGH, Run, SI, pack


class Operation(NamedTuple):
    command: str
    state: tuple
    edges: str
    injections: tuple
    dispatches: tuple
    tick_writes: tuple
    pending: tuple


class Seq(Run):
    def __init__(self, path, rows, step):
        self.raw = rows
        self.video = bool(path) and step
        # The single replay step is inlined in the video export path.
        super().__init__(
            path,
            Case("sequence", "x", tuple(rows), op="step" if step else "first"),
            video=self.video,
        )
        self.saved = self.m.uc.context_save()
        if path:
            for op in ("first", "previous", "next", "process", "toggle_pause"):
                name = (
                    "go_to_" + op + "_checkpoint"
                    if op in ("first", "previous", "next")
                    else op
                )
                self.entry[op] = self.m.pick("::GraphwarReplayPlayer>::" + name)
            self.direct_player = True
        # Start in Setup without sending an initial notification.
        assert self.m.u32(self.h + 88) == 0 and self.m.rq(self.q + 48) == 0
        self.m.wr(self.s + 312, b"\x01")

    def make_player(self):
        data, m = self.data, self.m
        n = len(data.rows)
        blob, _, tables, _ = project(data.rows, 1)
        raw = bytearray(blob)
        for i, (tag, tick) in enumerate(self.raw):
            if tag == "b":
                # A blast at 3 gives a checkpoint at 12. It was recorded at 1.
                struct.pack_into("<I", raw, 80 * i + 72, 1)
            elif tag == "i":
                # TurnCountInfo is a recorded event that leaves the clock and phase alone.
                struct.pack_into("<QI", raw, 80 * i, HIGH + 58, tick)
        buf = m.alloc(max(n * 80, 16))
        if raw:
            m.wr(buf, bytes(raw))
        self.rawbuf = buf
        incoming = m.alloc(24)
        m.wr(incoming, pack(n, buf, n))
        if self.player:
            m.invoke(m.pick("::GraphwarReplayPlayer>::new"), self.obj, incoming)
        else:
            m.invoke_sparse(0x3D6D70, self.obj, incoming)
        assert m.rq(self.obj) == 0 and m.u32(self.obj + 88) == 0
        for i, t in enumerate(tables):
            off = self.obj + 40 + 24 * i
            assert m.rq(off + 16) == len(set(t))
            assert [
                m.u32(m.rq(off + 8) + j * 4) for j in range(m.rq(off + 16))
            ] == sorted(set(t))

    def dispatch(self, u, pc, *_):
        m = self.m
        assert u.reg_read(SI) == self.client and m.rq(u.reg_read(DX)) == self.modules
        t = u.reg_read(DI)
        pos = m.rq(self.obj + 8)
        assert m.rq(self.obj) == 1 and pos < len(self.data.rows)
        expected = self.rawbuf + 80 * pos
        tag, tick = self.raw[pos]
        assert m.rq(t) == m.rq(expected)
        if tag in ("e", "w"):
            assert m.rd(t + 8, 1) == m.rd(expected + 8, 1)
        elif tag == "i":
            assert m.u32(t + 8) == tick
        else:
            assert tag == "b" and m.u32(t + 28) == tick and m.rd(t + 32, 1) == bytes(1)
        assert m.rq(self.modules + 8) == self.weak + 1
        self.edges.append("D")
        self.dispatches.append(
            (
                pos,
                m.rq(t) - HIGH,
                m.u32(self.obj + 88),
                m.u32(self.h + 88),
                self.snapshot(),
            )
        )

    def pending(self):
        # FIFO entries, including those not yet pumped. Inspect only active fields.
        m = self.m
        cap, base, head, n = struct.unpack("<4Q", m.rd(self.q + 24, 32))
        assert n <= cap and (not n or head < cap)
        rows = []
        for i in range(n):
            slot = base + 72 * ((head + i) % cap)
            tag = m.rq(slot) - HIGH
            if tag == 30:
                value = m.rd(slot + 8, 1)[0]
            else:
                assert tag in (0, 58)
                value = m.u32(slot + 8)
            rows.append((tag, value))
        return tuple(rows)

    def action(self, op):
        self.data = replace(self.data, op=op)
        self.inline_step = self.video and op == "step"
        for label in (
            "trace",
            "edges",
            "injections",
            "backend_borrows",
            "dispatches",
            "changes",
            "lookups",
        ):
            getattr(self, label).clear()
        # Restore registers only. Keep the client, queue, clocks and replay cursor.
        self.m.uc.context_restore(self.saved)
        if op == "tick":
            m = self.m
            if self.player:
                m.invoke(m.pick("::GraphwarGameClient>::tick"), self.client)
            else:
                m.invoke_sparse(0x518240, self.client)
            return Operation(
                op,
                (m.u32(self.obj + 88), m.u32(self.h + 88)),
                "",
                (),
                (),
                (),
                self.pending(),
            )
        r = self.run()
        assert not r["panic"], r
        return Operation(
            op,
            r["result"],
            r["edges"],
            tuple(r["injections"]),
            tuple(r["dispatches"]),
            tuple(r["changes"]),
            self.pending(),
        )


def seq(path, rows, ops, trace=False):
    s = Seq(path, rows, "step" in ops.split())
    result = []
    for op in ops.split():
        r = s.action(op)
        if trace:
            print(r, flush=True)
        result.append(r)
    del s
    gc.collect()
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--trace", action="store_true")
    p.add_argument("--video", type=Path, action="append", required=True)
    p.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="check prefixes before the first video-only step",
    )
    args = p.parse_args()
    images = player_elf_machines(args.video, args.player)
    if not __debug__ or set(images.values()) != {62}:
        p.error("requires assertions and Linux x86-64 video players")
    count = direct = 0
    # The second value is a recording tick except for the blast. Its
    # sequence tests a checkpoint crossing an event recorded at tick 11.
    for rows, ops in (
        ([("e", 5), ("i", 2), ("i", 4)], "first next step previous step"),
        ([("b", 3), ("w", 11), ("i", 11)], "first process"),
        ([("b", 3), ("i", 11), ("w", 11)], "first process process next"),
        ([("b", 3), ("w", 11), ("i", 12)], "first process next step"),
        ([("b", 3), ("w", 11), ("i", 11)], "first next first"),
        ([], "first toggle_pause tick tick tick tick tick process"),
        (
            [],
            "step step previous next first first toggle_pause tick tick tick tick tick step process",
        ),
    ):
        reference = seq(None, rows, ops, args.trace)
        count += len(reference)
        if ops == "first process":
            assert reference[-1].state == (2, 11, 11, 2, True, 2, 0, [])
            assert reference[-1].pending == ((30, 2), (58, 11))
        elif ops == "first process process next":
            assert reference[1].pending == ((58, 11), (30, 2))
            assert (
                reference[1].state == reference[2].state and not reference[2].dispatches
            )
            assert reference[1].pending == reference[2].pending
            assert not reference[3].pending and reference[3].state[-1] == [58, 30, 0]
        elif ops == "first process next step":
            assert reference[0].state[:4] == (1, 12, 12, 2)
            assert reference[1].pending == reference[2].pending == ((58, 12),)
            assert not reference[3].pending and reference[3].state[-1] == [58, 0]
        elif ops == "first next first":
            assert (
                len(reference[0].tick_writes) == 12
                and len(reference[-1].tick_writes) == 1
            )
            assert reference[-1].state == (0, 11, 11, 2, True, 0, 0, [44])
        elif rows:
            assert reference[-2].state == (2, 5, 5, 5, True, 0, 0, [0])
            assert (
                reference[-1].injections[0][:2] == (3, 6)
                and not reference[-1].dispatches
            )
        elif ops.startswith("step"):
            assert reference[-2].state[:4] == (None, 1, 5, 1)
            assert reference[-1].state[:4] == (None, 5, 5, 1)
        else:
            assert reference[-1].state == (None, 5, 5, 1, False, 5, 0, [])
            assert reference[-1].pending == tuple((0, i) for i in range(1, 6))
        prefix = ops.partition("step")[0].strip()
        n = len(prefix.split())
        direct += n
        for paths, commands, expected in [
            (args.video, ops, reference),
            (args.player, prefix, reference[:n]),
        ]:
            if commands:
                for path in paths:
                    observed = seq(path, rows, commands)
                    for left, right in zip(expected, observed, strict=True):
                        assert left == right, (path, commands, left, right)
    assert (count, direct) == (40, 22)
    print(
        "reference",
        count,
        "operations,",
        len(args.video),
        "video x",
        count,
        "and",
        len(args.player),
        "ordinary x",
        direct,
    )


if __name__ == "__main__":
    main()
