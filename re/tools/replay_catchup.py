#!/usr/bin/env python3
"""Replay all archived backwards-tick pairs in file order through both Linux guests.

The simulated FileAccess supplies the complete gzip member from memory. No
replay names, free text or other event payloads are output. Clock, entropy
and player profile are controlled, as in replay_packet_clock.
"""

import argparse
import gzip
import gc
import hashlib
import io
import json
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from struct import pack, unpack
from unittest.mock import patch

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_XMM0 as X0, UC_X86_REG_XMM1 as X1
from player_machine import AX, DI, player_elf_machines
from game_client_oracle import HIGH
from linux_oracle import REF_DIR, SHA256, emu
from eval_oracle import linux_math_symbol
from replay_packet_clock import Clock, TICK
from replay_reader_oracle import SNAPSHOT, require_snapshot
from replay_seek_tail import Player, tables
from replay_corpus_pair import TAGS, Reader
from function_replay_loaded import Load


def input_rows(root):
    require_snapshot(root)
    seen = events = 0
    result = []
    for f in sorted(root.iterdir()):
        if not f.name.isdecimal():
            continue
        seen += 1
        raw = f.read_bytes()
        rows = [json.loads(r) for r in gzip.decompress(raw).splitlines()]
        events += len(rows)
        sig = [(TAGS[next(iter(r["event"]))], r["tick"]) for r in rows]
        desc = [j for j in range(1, len(sig)) if sig[j][1] < sig[j - 1][1]]
        if not desc:
            continue
        result.append((raw, sig, desc))
    assert (seen, events, len(result), sum(len(d) for _, _, d in result)) == (401, 103183, 7, 8)
    rows = sum(len(sig) for _, sig, _ in result)
    print(
        f"archive {seen} files {events} events, {rows} rows in {len(result)} files with inversions"
    )
    return result


def math_bind(m, rebuilt):
    if not rebuilt:
        m.bind_function_math()
        return
    for name in ("sin", "cos", "tan", "exp", "log", "log10"):
        m.rounding[name] = linux_math_symbol(m.libm, name)
    old = m.host
    power = linux_math_symbol(m.libm, "pow", 2)

    def host(u, name):
        if name != "pow":
            return old(u, name)

        def read(r):
            return unpack("<d", pack("<Q", u.reg_read(r) & ((1 << 64) - 1)))[0]

        u.reg_write(X0, unpack("<Q", pack("<d", power(read(X0), read(X1))))[0])

    m.host = host


class Capture(Clock):
    """Trace E (dispatch) and W (player tick write), including queue pump counts."""

    def record(self, u, pc, *args):
        label = args[-1]
        m, b = self.m, self.backend
        if label == "I":
            self.active = True
            if not self.rebuilt:
                assert len(m.registry) == 22 and len(m.subscriptions) == 69
                self.tick, self.gsm = [m.registry[i][-1] + 24 for i in (0, 6)]
        if label == "P":
            self.active = True
        if label == "E":
            i = m.rq(b + 8)
            assert m.rq(b) == 1
            tag = m.rq(u.reg_read(DI)) - HIGH
            assert 0 <= tag < 74
            assert (tag, m.u32(self.buf + 80 * i + 72)) == self.sig[i]
            self.stream.append(
                (
                    "E",
                    i,
                    tag,
                    m.u32(b + 88),
                    m.u32(self.tick + 64),
                    m.rd(self.gsm + 288, 1)[0],
                    self.pumps,
                )
            )
        super().record(u, pc, *args)

    def attach(self):
        m, b = self.m, self.backend
        self.stream = []
        self.pumps = 0
        self.active = False
        # Observe the values returned by registry lookups; independently check
        # them with a weak lookup after the call. Do not invoke guest code from a hook.
        if self.rebuilt:

            def result(u, pc, size, attr):
                if not self.active:
                    return
                p = u.reg_read(AX) + 24
                assert getattr(self, attr, p) == p and p > 24
                setattr(self, attr, p)

            for attr, suffix in (
                ("tick", "graphwar_tick_handler::GraphwarTickHandler"),
                ("gsm", "graphwar_game_state_manager::GraphwarGameStateManager"),
            ):
                start = m.pick("::get_module::<gw2_rebuild::" + suffix + ">")
                end = min(p for p, _ in m.symbols if p > start)
                rets = [
                    a
                    for a, _, op, _ in Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(
                        m.rd(start, end - start), start
                    )
                    if op == "ret"
                ]
                assert rets
                for a in rets:
                    m.uc.hook_add(UC_HOOK_CODE, result, begin=a, end=a, user_data=attr)

        def wrote(u, access, loc, n, v, _):
            if not self.active:
                return
            assert loc == b + 88 and n == 4
            self.stream.append(
                ("W", m.rq(b + 8), v, m.u32(self.tick + 64), m.rd(self.gsm + 288, 1)[0], self.pumps)
            )

        def pump(u, *_):
            assert u.reg_read(DI) == self.client + 8
            self.pumps += 1

        def stepped(u, *_):
            if not self.active:
                return
            assert u.reg_read(DI) == self.tick
            self.steps += 1

        self.steps = 0
        m.uc.hook_add(UC_HOOK_MEM_WRITE, wrote, begin=b + 88, end=b + 88)
        for pc, fn in [
            (m.pick("::GraphwarEventHandler>::process_events") if self.rebuilt else 0x3D3630, pump),
            (m.pick("::GraphwarTickHandler>::tick") if self.rebuilt else 0x519840, stepped),
        ]:
            m.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)
        m.uc.ctl_flush_tb()

    def snapshot(self, op):
        row = super().snapshot(op)
        row.update(trace=self.stream, pumps=self.pumps, steps=self.steps)
        self.stream = []
        self.pumps = self.steps = 0
        return row

    def open(self, ref, case):
        raw, sig, _ = case
        self.sig = sig
        m, b = self.m, self.backend
        math_bind(m, self.rebuilt)
        invoke = self.call

        def budget(pc, *args, **kwargs):
            kwargs.setdefault("timeout_us", 300_000_000)
            return invoke(pc, *args, **kwargs)

        self.call = budget
        ref.loaded = sig
        incoming = Load(self.rebuilt, ref, raw)(self)
        self.buf = m.rq(incoming + 8)
        self.attach()
        self.call(self.start, b, incoming)
        assert m.rq(b + 24) == self.buf and m.rq(b + 32) == len(sig)
        self.checkpoints = tables(m, b)["checkpoints"]
        dest = self.checkpoints[0]
        self.queue = m.rq(self.client)
        m.modules = self.client + 64
        assert m.rq(m.rq(m.modules) + 48) == 22
        if self.rebuilt:
            assert (self.tick, self.gsm) == (
                m.manager("tick_handler"),
                m.manager("game_state_manager"),
            )
        r = self.snapshot("open")
        assert r["clock"] == r["tick"] == dest
        assert r["calls"] == ["next", "I"] and r["ranges"] == [(0, dest)]
        assert r["frozen"] == 0
        assert r["cursor"] + 1 == next(j for j, (_, t) in enumerate(sig) if t >= dest)
        return self.logs

    def frames(self, hi):
        self.step("toggle")
        self.step("frame")
        start = self.logs[-1]["clock"]
        assert start <= hi - 1 and self.logs[-1]["frozen"] is None
        # Catch up to H-1, flush its prefix, reach H, then call again at
        # unchanged guest time. Also run one more frame at the same time.
        self.step("frame", (hi - 1 - start) * TICK + 1)
        self.step("frame")
        self.step("frame", TICK - 1)
        self.step("frame", 1)
        self.step("frame")
        self.step("frame")


def nested():
    """Artificial nested fall: H=25 and L=20 follow a pending tick of 30."""
    states = (
        (10, "Setup"),
        (12, "ExecutingResults"),
        (30, "ExecutingResults"),
        (25, "ExecutingResults"),
        (20, "ExecutingResults"),
        (24, "WaitingForFunctions"),
        (31, "EndingGame"),
    )
    raw = b"".join(
        json.dumps(dict(event={"GameStateInfo": {"game_state": s}}, tick=t)).encode() + b"\n"
        for t, s in states
    )
    return gzip.compress(raw, mtime=0), [(30, t) for t, _ in states], [3, 4]


def drive(path, ref, case, mode):
    with redirect_stdout(io.StringIO()):
        run = Capture(path)
    if path:
        m = run.m
        assert (m.HEAP_BASE, m.HEAP_BASE + m.HEAP_SIZE - 1, 7) in m.uc.mem_regions()
    out = run.open(ref, case)
    ticks = [t for _, t in case[1]]
    if mode == "seek":
        assert run.checkpoints == [12, 20, 25, 30, 31]
        run.step("frame")
        for dest in (20, 25, 30, 31):
            run.step("next")
            row = out[-1]
            assert row["ranges"] == [(2, dest)]
            assert row["tick"] == row["clock"] == dest
            assert row["cursor"] == (5 if dest == 31 else 1)
    else:
        # A later pair may be blocked by a still higher record before it.
        targets = {max(ticks[:i]) for i in case[2]}
        remaining = [t for t in targets if t >= out[0]["clock"]]
        assert len(remaining) <= 1
        if remaining:
            run.frames(remaining[0])
    if path:
        used = m.heap_ptr - m.HEAP_BASE
        assert 0 < used <= m.HEAP_SIZE
        live = sum(n for n, _ in m.blocks.values())
        print(f"arena {used}/{m.HEAP_SIZE} bytes, live blocks {live} bytes")
    return out


def validate(rows, case):
    """Check file-order decisions independently of comparisons between images."""
    _, sig, falls = case
    ts = [t for _, t in sig]
    cur = -1
    for step, r in enumerate(rows):
        before = cur
        phase = r["op"]
        if phase == "frame":
            assert r["calls"] == ["P", "C"]
            limit = rows[step - 1]["clock"]
            assert r["tick"] == limit
            while cur + 1 < len(ts) and ts[cur + 1] <= limit:
                cur += 1
        elif phase == "toggle":
            assert r["calls"] == ["toggle"] and not r["events"] and not r["trace"]
            continue
        else:
            assert phase in ("open", "next")
            [(start, limit)] = r["ranges"]
            assert start == cur + 1
            while cur + 1 < len(ts) and ts[cur + 1] < limit:
                cur += 1
        assert r["cursor"] == cur, "cursor"
        events = [item for item in r["trace"] if item[0] == "E"]
        assert [(i, tag) for _, i, tag, *_ in events] == [
            (i, sig[i][0]) for i in range(before + 1, cur + 1)
        ], "ordered dispatch"
        assert r["events"] == [(i, tag, p) for _, i, tag, p, *_ in events]
        events_n = len(events)
        if phase == "frame":
            assert [item[0] for item in r["trace"]] == ["E"] * events_n + ["W"]
            assert all(item[4] == limit and item[6] == 0 for item in events)
        else:
            assert [item[0] for item in r["trace"]] == ["E", "W"] * events_n + ["W"]
            for e, w in zip(events, r["trace"][1::2], strict=True):
                i = e[1]
                assert w[1:3] == (i, ts[i]) and w[5] > e[6]
                if i in falls:
                    assert e[3] == ts[i - 1] and w[2] == ts[i]
                    assert w[3] == (ts[i] if w[4] < 2 else max(ts[:i])), "clock after fall"
        assert r["trace"][-1][1:3] == (cur, limit), "final player clock"

    if len(rows) == 9:
        start = rows[0]["clock"]
        pre, exact, advance, release, repeat = rows[4:]
        hi = max(ts[: max(falls)])
        assert release["clock"] == repeat["clock"] == hi
        assert pre["clock"] == exact["clock"] == hi - 1
        assert exact["ns"] == (hi - start) * TICK
        assert exact["steps"] == 0 and advance["steps"] == 1
        assert advance["clock"] == hi and advance["tick"] == hi - 1
        assert advance["cursor"] == exact["cursor"] and not advance["events"]
        assert advance["ns"] == release["ns"] == repeat["ns"] == exact["ns"] + 1
        assert release["tick"] == repeat["tick"] == hi
        assert release["steps"] == release["pumps"] == 0
        assert release["events"] and not repeat["events"]
        assert release["queues"] == repeat["queues"] == [len(release["events"]), 0]


def controls(rows, case):
    """Reject cursor drift, simulated event reordering and a changed final write."""
    for i in case[2]:
        candidates = [
            j for j, r in enumerate(rows) if any(t[0] == "E" and t[1] == i for t in r["trace"])
        ]
        [j] = candidates
        for key in ("cursor", "ordered dispatch", "final player clock"):
            alt = rows.copy()
            r = alt[j] = deepcopy(rows[j])
            if key == "cursor":
                r["cursor"] += 1
            elif key == "final player clock":
                w = r["trace"][-1]
                r["trace"][-1] = (*w[:2], w[2] ^ 1, *w[3:])
            else:
                left, right = [
                    n for n, t in enumerate(r["trace"]) if t[0] == "E" and t[1] in (i - 1, i)
                ]
                r["trace"][left], r["trace"][right] = r["trace"][right], r["trace"][left]
            try:
                validate(alt, case)
            except AssertionError as exc:
                assert str(exc) == key
            else:
                raise AssertionError("mutated trace was accepted")
    return len(case[2]) * 3


def summary(rows, case):
    first = rows[0]
    ts = [t for _, t in case[1]]
    sent = sum(len(r["events"]) for r in rows)
    print(f"open {first['clock']} cursor0 {first['cursor']} dispatches {sent}")
    for i in case[2]:
        [r] = [r for r in rows if any(x[0] == i for x in r["events"])]
        trace = [t for t in r["trace"] if t[1] in (i - 1, i)]
        print(f"rows1 {i}/{i + 1} ticks {ts[i - 1]}->{ts[i]} high {max(ts[:i])} {r['op']}", trace)
    if len(rows) == 9:
        keys = "clock tick cursor steps".split()
        print(
            "boundary", *keys, "queue", [(*(r[k] for k in keys), r["queues"][0]) for r in rows[4:]]
        )
    if len(rows) == 6:
        print(
            "seek (target,cursor0,dispatches)",
            [(r["tick"], r["cursor"], len(r["events"])) for r in rows[2:]],
        )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--snapshot", type=Path, default=SNAPSHOT)
    ap.add_argument("--player", type=Path, required=True, action="append")
    ap.add_argument(
        "--only",
        nargs="+",
        type=int,
        choices=range(1, 8),
        help="partial check by archive ordinal (sorted by file name)",
    )
    args = ap.parse_args()
    # Load, Clock and the real guest callbacks all depend on assertions.
    if not __debug__ or set(player_elf_machines(args.player).values()) != {62}:
        ap.error("use assertions and distinct x86-64 Linux players")
    if args.only and len(set(args.only)) != len(args.only):
        ap.error("duplicate case number")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert hashlib.sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    data = input_rows(args.snapshot)
    selected = [(n, "frame", data[n - 1]) for n in args.only or range(1, 8)]
    refs = {p: Reader(p) for p in [None, *args.player]}
    opened = total = early = 0
    for num, mode, case in [
        ("synthetic", "frame", nested()),
        ("synthetic", "seek", nested()),
        *selected,
    ]:
        print("case", num, mode, len(case[1]), flush=True)
        baseline = None
        for path, ref in refs.items():
            # The bump allocator never reuses released blocks. The longest
            # archived prefix crosses 32 MiB. Change only this probe's arena.
            with patch.object(Player, "HEAP_SIZE", 64 << 20):
                rows = drive(path, ref, case, mode)
            validate(rows, case)
            rejected = controls(rows, case)
            if path:
                assert rows == baseline, (num, path)
            else:
                baseline = rows
                summary(rows, case)
                if isinstance(num, int):
                    opened += len(rows[0]["events"])
                    total += sum(len(r["events"]) for r in rows)
                    early += sum(i <= rows[0]["cursor"] for i in case[2])
            gc.collect()
        print("matched", num, len(rows), "snapshots", rejected, "controls per image", flush=True)
    if len(selected) == 7:
        assert (opened, total, early) == (3118, 3390, 5)
    count = len(selected)
    falls = sum(len(case[2]) for _, _, case in selected)
    print(
        "FULL" if count == 7 else "PARTIAL",
        f"{count} files, {falls} inversions ({early} open, {falls - early} frame),",
        f"{opened} dispatched at open, {total} including frames, plus two synthetic runs",
    )


if __name__ == "__main__":
    main()
