#!/usr/bin/env python3
"""Check the eight adjacent backwards tick pairs in the frozen corpus.

Keep states, event kinds, file order and ticks. Substitute names, formulas
and identifiers. Linux runs full clients. ARM runs clock queue pushes but
supplies module handles, time, remote delivery and queue draining.
"""

import argparse
import contextlib
import gc
import io
from collections import Counter
from pathlib import Path
import gzip
import json
import struct
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ, arm64_const as a
from replay_reader_oracle import SNAPSHOT, require_snapshot
from replay_injection_scope import Run, Case, HIGH, DI, SI, DX, pack
from replay_empty_scope import Replay, ANDROID
from replay_seek_pair import rebuilt
from module_container_oracle import AndroidOracle
from player_machine import player_elf_machines, rustc_196

TAGS = {
    "SoldierInfo": 15,
    "GameStateInfo": 30,
    "FunctionInfo": 35,
    "EntityEffectInfo": 56,
    "NameInfo": 60,
}
STATES = {"Setup": 1, "WaitingForFunctions": 2, "ExecutingResults": 5}
U32 = (1 << 32) - 1


def windows():
    """Pair the states just before the left and right records with their tags."""
    require_snapshot(SNAPSHOT)
    count = events = files = 0
    patterns = Counter()
    out = []
    for path in sorted(SNAPSHOT.iterdir()):
        if path.name in ("SHA256SUMS", "MANIFEST.tsv"):
            continue
        count += 1
        before = state = left = None
        found = False
        for line in gzip.decompress(path.read_bytes()).splitlines():
            events += 1
            right = json.loads(line)
            if left is not None and left["tick"] > right["tick"]:
                hi, lo = left["tick"], right["tick"]
                tags = []
                owners = []
                for e in (left, right):
                    ((name, attrs),) = e["event"].items()
                    tags.append(TAGS[name])
                    if name == "GameStateInfo":
                        assert attrs["game_state"] == "WaitingForFunctions"
                    if name == "FunctionInfo":
                        assert attrs.get("corrected_function") is None
                        owners.append(attrs["owner_id"])
                    if name == "EntityEffectInfo":
                        assert attrs["effect_type"] == "DeathEffect"
                patterns[tuple(tags)] += 1
                found = True
                out.append(
                    (
                        hi,
                        lo,
                        STATES[before],
                        STATES[state],
                        *tags,
                        len(owners) == 2 and owners[0] == owners[1],
                    )
                )
            before = state
            if "GameStateInfo" in right["event"]:
                state = right["event"]["GameStateInfo"]["game_state"]
            left = right
        files += found
    assert (count, events, len(out), files) == (401, 103183, 8, 7)
    assert patterns == {(35, 35): 5, (30, 35): 1, (15, 15): 1, (56, 60): 1}
    assert sum(x[-1] for x in out) == 3
    assert Counter((x[2], x[3]) for x in out) == {(2, 2): 5, (1, 1): 2, (5, 2): 1}
    print(
        f"{count} files, {events} records, {files} files with {len(out)} falls",
        patterns,
    )
    return out


def project(m, buf, window):
    """Start after a consumed prefix. Use a future name to stop the loop."""
    hi, lo, before, _, left, right, same = window

    def string(b):
        p = m.alloc(len(b))
        m.wr(p, b)
        return pack(len(b), p, len(b))

    m.wr(buf, pack(HIGH + 30, before, 0, 0, 0, 0, 0, 0, 0, hi - 2))
    for i, (tag, tick) in enumerate(((left, hi), (right, lo), (60, hi + 1))):
        if tag == 35:
            payload = string([b"x+1", b"x-1"][i]) + pack(HIGH, 0, 0, 107 if same else 107 + i)
        elif tag == 30:
            payload = pack(2)
        elif tag == 60:
            payload = string("雪".encode()) + pack(108)
        elif tag == 56:
            payload = struct.pack("<II", 107, 1)
        elif tag == 15:
            payload = struct.pack("<II", 107 + i, 99)
        else:
            raise ValueError(tag)
        m.wr(
            buf + (i + 1) * 80,
            (pack(HIGH + tag) + payload).ljust(72, b"\0") + pack(tick),
        )


def watch(m, player, clock, state, modules, client, buf, clone, remote, pump, regs):
    # R = file tick read, C = clone, D = remote handler, P = queue pump,
    # T = step, S = setup clock assignment, W = player tick assignment.
    trace = []
    uc = m.uc
    weak = None

    def snapshot(key):
        cur = m.rq(player + 8) if m.rq(player) else -1
        trace.append((key, cur, m.rq(player + 88) & U32, m.rq(clock + 88) & U32))

    def record(u, pc, *_):
        nonlocal weak
        p, q, h = (u.reg_read(reg) for reg in regs[:3])
        if pc == clone and not buf <= q < buf + 4 * 80:
            return
        assert m.rq(modules + 16) == m.rq(clock + 16) == m.rq(state + 16) == 0
        if pc == pump:
            assert p == client + 8
            snapshot("P")
            return
        idx = m.rq(player + 8)
        src = buf + idx * 80
        assert m.rq(player) == 1 and idx in (0, 1, 2, 3)
        if pc == clone:
            assert q == src and not (buf <= p < buf + 4 * 80)
            weak = m.rq(modules + 8)
            snapshot("C")
        else:
            assert weak is not None and m.rq(modules + 8) == weak + 1
            weak = None
            assert q == client and m.rq(h) == modules and m.rq(p) == m.rq(src)
            if m.rq(p) in (HIGH + 35, HIGH + 60):
                assert m.rq(p + 16) != m.rq(src + 16)
                length = m.rq(p + 24)
                assert length == m.rq(src + 24) == 3
                assert m.rd(m.rq(p + 16), length) == m.rd(m.rq(src + 16), length)
            snapshot("D")

    def read(u, kind, loc, n, v, _):
        if (loc - buf) % 80 == 72:
            assert n == 4
            snapshot("R" + str((loc - buf) // 80))

    def write(u, kind, loc, n, v, _):
        assert n == 4
        kind = "W"
        borrow = m.rq(clock + 16)
        if loc == clock + 88:
            assert borrow in (0, 2**64 - 1), (borrow, v, trace)
            kind = "S" if borrow == 0 else "T"
        else:
            assert borrow == 0
        snapshot(kind + str(v))

    for pc in (clone, remote, pump):
        uc.hook_add(UC_HOOK_CODE, record, begin=pc, end=pc)
    uc.hook_add(UC_HOOK_MEM_READ, read, begin=buf, end=buf + 319)
    for p in (player + 88, clock + 88):
        uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=p, end=p)
    uc.ctl_flush_tb()
    return trace


class Linux(Run):
    def __init__(self, path, w, mode, sort=False):
        self.sort = sort
        self.window = w
        hi, lo, pre, state, *_ = w
        d = Case(
            mode,
            "probe",
            ((hi - 2, pre), (hi, pre), (lo, state), (hi + 1, state)),
            until=hi + int(mode == "seek"),
            op="inject" if mode in ("seek", "cut") else "process",
            index=1,
            clock=hi - int(mode != "frame"),
        )
        super().__init__(path, d)
        m = self.m
        self.trace2 = watch(
            m,
            self.obj,
            self.h,
            self.s,
            self.modules,
            self.client,
            self.buf,
            m.one("<gw2_rebuild::graphwar_event::GraphwarEvent as core::clone::Clone>::clone")
            if path
            else 0x3E8A60,
            m.remote if path else 0x3E2830,
            m.pump if path else 0x3D3630,
            (DI, SI, DX),
        )

    def make_player(self):
        # Only process/inject use this fixture. Neither consumes the navigation tables.
        super().make_player()
        self.buf = self.m.rq(self.obj + 24)
        project(self.m, self.buf, self.window)
        if self.sort:
            swap(self.m, self.buf)
        self.m.wr(self.s + 312, bytes([self.window[2]]))

    def dispatch(self, u, pc, *_):
        assert self.m.rq(self.modules + 8) == self.weak + 1

    def verify(self):
        result = super().run()
        assert result["panic"] is None
        assert result["end"] == (1, 1, 0, 0, 0)
        return self.trace2, result["result"][:4]


class Arm(Replay):
    def __init__(self, path):
        if path is None:
            super().__init__("Android", AndroidOracle(), True, ANDROID)
            clone, remote, pump = 0x3EE82C, 0x3E6DF0, 0x486970
        else:
            name, m, arm, table = rebuilt(path)
            assert arm
            super().__init__(name, m, True, table)
            self.unset = 10**9 if rustc_196(path) else U32

            def one(suffix):
                (p,) = {p for p, s in m.symbols if s.endswith(suffix)}
                return p

            self.entry["process"] = one("::GraphwarReplayPlayer>::process")
            clone = one("::GraphwarEvent as core::clone::Clone>::clone")
            remote = one("::GraphwarRemoteEventHandler>::handle_server_remote_event")
            pump = one("::GraphwarEventHandler>::process_events")
        m = self.vm
        self.q = m.alloc(96)
        self.qbase = m.alloc(4 * 72)
        self.buf = m.alloc(320)
        self.trace2 = watch(
            m,
            self.player,
            self.tick,
            self.state,
            self.modules,
            self.client,
            self.buf,
            clone,
            remote,
            pump,
            self.regs,
        )
        for pc, f in ((remote, self.dispatch), (pump, self.pump)):
            m.uc.hook_add(UC_HOOK_CODE, f, begin=pc, end=pc)
        m.uc.ctl_flush_tb()

    def dispatch(self, u, *_):
        p = u.reg_read(self.regs[0])
        assert self.vm.rq(self.modules + 8) == 2
        if self.vm.rq(p) == HIGH + 30:
            self.vm.wr(self.state + 312, self.vm.rd(p + 8, 1))
        u.reg_write(a.UC_ARM64_REG_PC, u.reg_read(a.UC_ARM64_REG_LR))

    def pump(self, u, *_):
        m = self.vm
        assert m.rq(self.modules + 8) == 1
        n = m.rq(self.q + 48)
        if n:
            assert n in (1, 2)
            assert m.rq(self.qbase) == HIGH
            assert m.rq(self.qbase + 8) & U32 == m.rq(self.tick + 88) & U32
            if n == 2:
                assert m.rq(self.qbase + 72) == HIGH + 1
            m.wr(self.q + 48, pack(0))
        u.reg_write(a.UC_ARM64_REG_PC, u.reg_read(a.UC_ARM64_REG_LR))

    def interval(self, u, *_):
        assert u.reg_read(self.regs[0]) == self.player

    def run_window(self, w, mode, sort=False):
        hi, _, pre, *_ = w
        clock = hi - int(mode != "frame")
        m = self.vm
        self.log = ""
        self.trace2.clear()
        for addr in (self.modules, self.tick, self.state):
            m.wr(addr, pack(1, 1, 0))
        m.wr(self.client, pack(self.q, self.q, 0, 0, 0, 0, 0, 0, self.modules))
        m.wr(self.q, pack(3, 1, 0, 4, self.qbase, 0, 0, 0, 8, 0, 0, 0))
        m.wr(self.tick + 24, pack(0, 0, 0, 0, 0, self.unset, 0, self.q, clock))
        m.wr(self.state + 312, bytes([pre]))
        m.wr(self.player, pack(1, 0, 4, self.buf, 4, 0, 4, 0, 0, 4, 0, clock))
        project(m, self.buf, w)
        if sort:
            swap(m, self.buf)
        if mode in ("seek", "cut"):
            m.invoke(
                self.entry["inject_events"],
                self.player,
                1,
                hi + int(mode == "seek"),
                self.client,
            )
        else:
            m.invoke(self.entry["process"], self.player, self.client)
        for p in (self.tick, self.modules, self.state):
            assert m.rd(p, 24) == pack(1, 1, 0)
        return self.trace2.copy(), (
            m.rq(self.player + 8) if m.rq(self.player) else None,
            m.rq(self.player + 88) & U32,
            m.rq(self.tick + 88) & U32,
            m.rd(self.state + 312, 1)[0],
        )


def swap(m, buf):
    m.wr(buf + 80, m.rd(buf + 160, 80) + m.rd(buf + 80, 80))


def verify(w, mode, result):
    trace, final = result
    hi, lo, pre, state, _, _, _ = w
    target = hi + int(mode == "seek") - int(mode == "before")
    consumed = mode in ("frame", "seek")
    assert final == (
        2 if consumed else 0,
        target,
        target,
        state if consumed else pre,
    ), (mode, w, final)
    reads = [r[0] for r in trace if r[0].startswith("R")]
    assert reads == (["R1", "R2", "R3"] if consumed else ["R1"])
    assert [(e, i) for e, i, _, _ in trace if e in ("C", "D")] == (
        [("C", 1), ("D", 1), ("C", 2), ("D", 2)] if consumed else []
    )
    player = [int(e[1:]) for e, *_ in trace if e.startswith("W")]
    assert player == ([hi, lo, target] if mode == "seek" else [target])
    ticks = [int(e[1:]) for e, *_ in trace if e.startswith(("T", "S"))]
    direct = [int(e[1:]) for e, *_ in trace if e.startswith("S")]
    assert direct == ([hi, lo] if mode == "seek" and state == 1 else [])
    if mode == "seek":
        expect = [hi, lo, *range(lo + 1, target + 1)] if state == 1 else [hi, target]
        assert ticks == expect
        assert ("R3", 2, lo, lo if state == 1 else hi) in trace
    else:
        assert ticks == ([hi] if mode == "cut" else [])
    return Counter(e[0] for e, *_ in trace)


def collect(label, call, inputs, ref=None, negative=False):
    sequences = []
    counts = Counter()
    # before/frame run one tick before/at the first record. cut/seek inject
    # from the same cursor until that record or the tick immediately after it.
    for w in inputs:
        for mode in ("frame", "before", "cut", "seek"):
            row = call(w, mode)
            counts.update(verify(w, mode, row))
            if ref is not None:
                assert row == ref[len(sequences)], (label, w, mode, row)
            sequences.append(row)
    assert counts == Counter({"R": 64, "C": 32, "D": 32, "P": 58, "T": 42, "S": 4, "W": 48})
    print(label, len(sequences), "traces", sum(counts.values()), dict(counts))
    if negative:
        for mode in ("before", "cut"):
            row = call(inputs[0], mode, True)
            assert row[1][0] == 1
            try:
                verify(inputs[0], mode, row)
            except AssertionError:
                pass
            else:
                raise AssertionError((label, "sorted accepted"))
            print(label, "rejected sorted pair", mode)
    return sequences


def linux(path):
    def run(*args):
        with contextlib.redirect_stdout(io.StringIO()):
            row = Linux(path, *args).verify()
        gc.collect()
        return row

    return run


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--negative", action="store_true")
    a = p.parse_args()
    machines = player_elf_machines(a.player)
    inputs = windows()
    ref = collect("Linux", linux(None), inputs, negative=a.negative)
    collect("Android", Arm(None).run_window, inputs, ref, a.negative)
    if not a.player:
        print("SKIP no rebuilt images")
    for path, machine in machines.items():
        call = Arm(path).run_window if machine == 183 else linux(path)
        collect("rebuilt/" + path.parent.name, call, inputs, ref, a.negative)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("run without -O")
    main()
