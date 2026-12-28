#!/usr/bin/env python3
"""Compare Linux ring draws across event drains, checkpoints and rewinds.

Use three frozen replay slices. Only the navigation case advances the guest
replay clock. The other draws use scheduled times and explicit event drains.
The engine boundary, entropy and host clock are controlled as in ring_draw_lifetime.
"""
import argparse
import gc
import gzip
import hashlib
import json
from bisect import bisect_right
from functools import cache
from io import BytesIO
from math import tau
from pathlib import Path
from struct import pack, unpack
from typing import NamedTuple

if not __debug__:
    raise SystemExit("ring_replay_cadence requires assertions. Run without -O or -OO.")

from unicorn import UC_HOOK_CODE

from bot_setup_delivery import unified_tls
from entity_ring_oracle import initial
from eval_oracle import linux_math_symbol
from event_codec_oracle import replay
from game_client_oracle import HIGH, START
from linux_oracle import REF_DIR, SHA256, emu
from player_machine import DI, XMM0, client_process_entry
from replay_player_oracle import tables
from ring_draw_lifetime import ARC_OPS, Mirror, Original, Q, TICK, draw, fl, observe_clock, timers

SYNC, SEEK, REVOKE = "1782642582", "1783413812", "1782927882"
DIGEST = {
    SYNC: "fbed66caf5dbc2610a28776176366da0a22816f67d47c3e218c722f408d598e9",
    SEEK: "f6d6f9ad3325dd1f8ec16cefca37759486b8657fc3987d24ce9eb0760ed73962",
    REVOKE: "d59cd94b7aef0ca5cb7b86e23044988fe43f693a1aeb2b241266ab2a01ac195b",
}
REPLAY = dict(
    new=0x3D6D70,
    go_to_next_checkpoint=0x3D68B0,
    go_to_previous_checkpoint=0x3D6BB0,
    process=0x3D7380,
    toggle_pause=0x3D6080,
)


@cache
def source(name):
    data = (REF_DIR / "replays/gw2-replays-snapshot/replays" / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == DIGEST[name], name
    lines = gzip.decompress(data).splitlines()
    rows, positions = [], {}
    for line, raw in zip(lines, replay(BytesIO(data)), strict=True):
        event = json.loads(line)
        ((key, body),) = event["event"].items()
        rows.append((event["tick"], raw, key, body))
        if key == "PosInfo":
            xy = unpack("<II", pack("<ff", body["pos_x"], body["pos_y"]))
            sid = body["entity_id"]
            assert positions.setdefault(xy, (sid, len(rows) - 1))[0] == sid, xy
    assert all(a[0] <= b[0] for a, b in zip(rows, rows[1:])), name
    return rows, positions


class ReplayReference(Original):
    def invoke(self, pc, *args, **kwargs):
        if pc == 0x517690:
            # Handler, registry and position table share one guest thread.
            unified_tls(self)
            return self.invoke_sparse(pc, *args)
        return super().invoke(pc, *args, **kwargs)


class Player(Mirror):
    def __init__(self, path):
        super().__init__(path)
        for name in ("sin", "cos", "tan", "exp", "log", "log10"):
            self.rounding[name] = linux_math_symbol(self.libm, name)
        self.power = linux_math_symbol(self.libm, "pow", 2)

    def host(self, u, name):
        if name == "pow":
            value = self.power(self.xmm_get(0), self.xmm_get(1))
            u.reg_write(XMM0, unpack("<Q", pack("<d", value))[0])
            return
        return super().host(u, name)


class Frame(NamedTuple):
    phase: int
    fraction: int
    view: tuple
    starts: dict
    pending: list
    rings: dict
    clock: tuple


class Run:
    def __init__(self, path, name):
        self.rows, self.positions = source(name) if name else ([], {})
        self.cursor = 0
        self.frames, self.dispatch = {}, []
        m = self.m = Player(path) if path else ReplayReference()
        if path:
            self.call = m.invoke
            self.decode, self.remote, self.pump = m.decode, m.remote, m.pump
        else:
            m.bind_function_math()
            self.call = m.invoke_sparse
            self.decode, self.remote, self.pump = 0x5041B0, 0x3E2830, 0x3D3630
        # Replay and draw must read the same embedded client. PlayerRoom
        # already drained the Connecting event during construction.
        assert m.rd(m.owner + 0x1F8, 72) == m.rd(m.client, 72)
        m.client = m.owner + 0x1F8
        m.handler = m.client + 8
        if not path:
            self.call(self.pump, m.handler)
        assert self.queues() == (0, 0)
        m.timer, m.trig_orders = START, set()
        observe_clock(m)
        m.uc.ctl_flush_tb()

    def queues(self):
        m = self.m
        return m.rq(m.queue + 48), m.rq(m.queue + 72)

    def state(self):
        m = self.m
        p, n = m.rq(m.gsm + 80), m.rq(m.gsm + 88)
        assert n < 20, n
        return m.rd(m.gsm + 288, 1)[0], sorted(m.u32(p + 4 * i) for i in range(n))

    def message(self, i, dst):
        m = self.m
        _, raw, key, _ = self.rows[i]
        buf = m.alloc(len(raw))
        m.wr(buf, raw)
        m.invoke(self.decode, dst, buf, len(raw))
        assert HIGH <= m.rq(dst) < HIGH + 74, (i, key)

    def through(self, tick, each=False):
        # Include the whole equal-tick group, never a future PosInfo.
        stop = bisect_right(self.rows, tick, key=lambda row: row[0])
        assert stop >= self.cursor
        m = self.m
        for i in range(self.cursor, stop):
            ptr = m.alloc(72)
            self.message(i, ptr)
            self.call(self.remote, ptr, m.client, m.client + 64)
            if each or i + 1 == stop:
                self.call(self.pump, m.handler)
        self.cursor = stop
        assert self.queues() == (0, 0), tick

    def snap(self, label, tick=None, ns=0):
        m = self.m
        if tick is not None:
            f, view, starts, pending, rings = draw(m, tick, ns, False)
            clock = ()
        else:
            # Leave the replay's own tick, pause and fractional state intact.
            m.clock_calls.clear()
            m.ops.clear()
            m.views, m.fractional, m.trig = [], [], []
            snap = m.render(None)
            [f], [view] = m.fractional, m.views
            arcs = snap["arcs"]
            assert not snap["arrows"] and not m.trig and len(arcs) % 3 == 0
            assert m.ops == [("end", 0)] + len(arcs) * ARC_OPS
            rings = [(arcs[i : i + 3], []) for i in range(0, len(arcs), 3)]
            starts, pending = timers(m), sorted(snap["pending"])
            p = m.owner + 24
            clock = (m.rq(p + 8), m.u32(p + 88), m.u32(m.tick + 64), *self.queues(), tuple(m.clock_calls))
        phase, actual = self.state()
        assert actual == pending and not set(dict(starts)).intersection(pending), label
        visible = {}
        for arcs, arrows in rings:
            xy = tuple(arcs[0][:2])
            assert all(tuple(a[:2]) == xy for a in arcs)
            soldier, first = self.positions[xy]
            assert first < (self.cursor if tick is not None else clock[0] + 1), (label, first)
            assert soldier not in visible
            visible[soldier] = (arcs, arrows)
        self.frames[label] = Frame(phase, f, view, dict(starts), pending, visible, clock)


def cadence(run, each):
    run.m.players([153654], [])
    stages = [
        ("start", 26820), ("fire", 26879), ("partial", 26894), ("closed", 26914),
        ("erase", 27102), ("sync", 27565), ("later", 27595), ("exec", 27602), ("rotate", 27833),
    ]
    for label, tick in stages:
        run.through(tick, each)
        if label == "start":
            assert run.cursor == 109 and run.rows[109][0] == 26839
        run.snap(label, tick, 4_000_000)
    r = run.frames
    assert r["start"].pending == [153430, 153655]
    for label in ("fire", "partial", "closed", "erase"):
        assert r[label].pending == [153430] and r[label].starts[153655] == r["fire"].fraction
    for label in ("sync", "later", "exec"):
        assert r[label].pending == ([153430, 153655] if each else [])
    assert r["rotate"].pending == sorted(r["rotate"].rings) == [153431, 153656]


def adapter(run):
    # A short synthetic path also exercises the shared feed helper. Its old
    # per-message drain left both soldiers pending after the final state.
    m = run.m
    m.feed(list(initial()))
    events = []
    for sid in (107, 111):
        events.append(("FunctionInfo", dict(owner_id=sid, function="0", corrected_function=None)))
        events.append(("FunctionFire", dict(soldier_id=sid)))
    events.append(("GameStateInfo", dict(game_state="CalculatingResults")))
    for sid in (107, 111):
        events.append(("FunctionInfo", dict(owner_id=sid, function="0", corrected_function="0")))
    for sid, x, y, end in [(107, -6.125, 12.25, -5.875), (111, 1.5, 2.0, 1.25)]:
        events.append(("FunctionPoints", dict(owner_id=sid, start_x=x, start_y=y, end_x=end)))
    m.feed(events + [("GameStateInfo", dict(game_state="SynchronizingResults"))])
    assert run.state() == (4, []), ("feed must drain once per batch", run.state())
    assert run.queues() == (0, 0)


def opening(run, preseed):
    assert run.rows[42][2:] == ("GameStateInfo", {"game_state": "WaitingForFunctions"})
    assert run.rows[47][2:] == ("TurnModeInfo", {"turn_mode": "SimultaneousTurns"})
    assert next(i for i, (_, _, key, _) in enumerate(run.rows) if key == "FunctionFire") == 100
    assert (run.rows[100][0], run.rows[100][3]) == (511913, {"soldier_id": 180469})
    if preseed:
        run.m.feed([run.rows[47][2:]])
    for label, tick in [("opening", 511540), ("before", 511580), ("submitted", 511913)]:
        run.through(tick)
        run.snap(label, tick)
    r = run.frames
    both = [180454, 180469]
    for label in ("opening", "before"):
        assert r[label].pending == (both if preseed else [180454]) and sorted(r[label].rings) == both
    # The ring has three evenly spaced arcs. Compare their emitted f32
    # endpoints, not just the host's cached start tick.
    for label, frame in r.items():
        arcs, _ = frame.rings[180469]
        closed = not preseed and label != "opening"
        assert len(arcs) == 3
        for arc in arcs:
            lo, hi = unpack("<ff", pack("<II", *arc[3:5]))
            assert (hi - lo >= tau / 3) == closed, (label, preseed, lo, hi)
    assert r["submitted"].pending == [180454]
    assert r["submitted"].starts[180469] == r["submitted" if preseed else "opening"].fraction


def revoke(run):
    assert run.rows[329][2:] == ("TurnInfo", {"player_id": 83239, "soldier_id": 0})
    run.m.players([83239], [])
    for label, tick in [("active", 62854), ("dead", 63129), ("last", 63153), ("rotate", 63323)]:
        run.through(tick, each=True)
        run.snap(label, tick)
    r = run.frames
    assert sorted(r["active"].rings) == r["active"].pending == [83241, 83336, 83463]
    assert len(r["active"].rings[83241][1]) == 3
    assert r["dead"].pending == r["active"].pending
    assert sorted(r["dead"].rings) == sorted(r["last"].rings) == [83336, 83463]
    assert r["rotate"].pending == sorted(r["rotate"].rings) == [83335, 83464]
    assert r["rotate"].starts[83241] == r["rotate"].fraction and 0 not in r["rotate"].starts


def navigate(run):
    m = run.m
    p = m.owner + 24
    if isinstance(m, Original):
        pc, process, args = REPLAY, 0x518400, (m.client,)
    else:
        pc = {name: m.pick("::GraphwarReplayPlayer>::" + name) for name in REPLAY}
        process, receiver = client_process_entry(m)
        args = (m.client,) if receiver == DI else (m.alloc(12), m.client)
    n = len(run.rows)
    vec, data = m.alloc(24), m.alloc(80 * n)
    m.wr(vec, Q(n, data, n))
    for i, (tick, *_) in enumerate(run.rows):
        dst = data + 80 * i
        run.message(i, dst)
        m.wr(dst + 72, pack("<II", tick, 0))
    run.call(pc["new"], p, vec)
    assert tables(m, p) == dict(
        checkpoints=[512633, 512872, 513150, 515118, 515205, 515445, 515503],
        clips=[511504, 513198, 515503],
    )

    def at_remote(u, *_):
        # The cursor already names this event. Observe the roster before it runs.
        i = m.rq(p + 8)
        assert m.rq(p) == 1 and i < n
        tag = m.rq(u.reg_read(DI))
        assert tag == m.rq(data + 80 * i), i
        run.dispatch.append((i, m.u32(m.tick + 64), *run.state(), tag - HIGH))

    m.uc.hook_add(UC_HOOK_CODE, at_remote, begin=run.remote, end=run.remote)
    m.uc.ctl_flush_tb()

    def play(name):
        # A seek can reconstruct hundreds of events in a single guest call.
        if name in ("go_to_next_checkpoint", "go_to_previous_checkpoint"):
            run.call(pc[name], p, m.client, timeout_us=90_000_000)
        else:
            run.call(pc[name], p, m.client)

    def frame(label, ticks=0, ns=0):
        m.timer += ticks * TICK + ns
        play("process")
        run.call(process, *args)
        run.snap(label)

    play("go_to_next_checkpoint")
    run.snap("seek")
    frame("enter")
    frame("pause", 4)
    play("toggle_pause")
    frame("to-death", 157, 3)
    frame("death")
    frame("to-rotation", 408)
    frame("rotation")
    frame("to-fire", 309)
    frame("fire")
    frame("closing", 16)
    frame("closed", 20)
    play("go_to_next_checkpoint")
    frame("skip")
    for step in range(1, 4):
        play("go_to_previous_checkpoint")
        frame(f"back{step}")

    r = run.frames
    assert r["seek"].phase == 4 and r["enter"].phase == 5 and r["enter"] == r["pause"]
    assert r["seek"].clock[:3] == (111, 512633, 512633)
    transitions = [("death", 119, 512790), ("rotation", 129, 513198), ("fire", 139, 513507)]
    for label, cursor, tick in transitions:
        before, after = r["to-" + label], r[label]
        assert before.clock[0] < cursor and before.clock[1] < before.clock[2] == tick
        assert after.clock[:3] == (cursor, tick, tick) and before.fraction == after.fraction
    assert sorted(r["to-death"].rings) == r["death"].pending == [180454, 180469]
    assert sorted(r["death"].rings) == [180454]
    assert r["rotation"].pending == sorted(r["rotation"].rings) == [180454, 180468]
    assert r["rotation"].starts[180469] == r["rotation"].fraction
    assert r["fire"].pending == [180454] and r["closed"].starts[180468] == r["fire"].fraction
    assert r["skip"].pending == [180454, 180468] and r["back3"].rings == r["enter"].rings
    checkpoints = [r[k].clock[2] for k in ("skip", "back1", "back2", "back3")]
    assert checkpoints == [515118, 513150, 512872, 512633]
    for i in (43, 48, 100):
        seen = [row[1:4] for row in run.dispatch if row[0] == i]
        first = (511913 if i == 100 else 511504, 2, [180454])
        assert seen == [first] + [(512633, 2, [180454, 180469])] * 3, (i, seen)
    assert len(run.dispatch) == 544


def counts(rows):
    return [sum(len(pair[j]) for row in rows for pair in row.rings.values()) for j in (0, 1)]


def compare(path, name, case, *args):
    def trial(player):
        gc.collect()
        run = Run(player, name)
        case(run, *args)
        return run.frames, run.dispatch

    ref, events = trial(None)
    actual, deliveries = trial(path)
    assert ref.keys() == actual.keys()
    for label, frame in ref.items():
        for field in Frame._fields:
            a, b = getattr(frame, field), getattr(actual[label], field)
            assert a == b, (name, label, field, a, b)
    for i, (a, b) in enumerate(zip(events, deliveries, strict=True)):
        assert a == b, (name, "dispatch", i, a, b)
    if name:
        print(name, case.__name__, *args, "draws/arcs/arrows", len(ref), *counts(ref.values()))
    else:
        print("Synthetic feed drained after the full batch")
    if events:
        print("Matched", len(events), "replay dispatches, including first load and three rewinds")
    return ref


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True, help="Unstripped Linux player library")
    player = parser.parse_args().player
    if not player.is_file():
        parser.error(f"Player library not found: {player}")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux reference", SHA256)
    compare(player, None, adapter)
    batch = compare(player, SYNC, cadence, False)
    each = compare(player, SYNC, cadence, True)
    changes = ["sync", "later", "exec"]
    assert [k for k in batch if batch[k] != each[k]] == changes + ["rotate"]
    assert [k for k in batch if batch[k].rings != each[k].rings] == changes
    print("First close after fire", fl(batch["fire"].fraction))
    print("Sync pending after batch / each", batch["sync"].pending, each["sync"].pending)
    fresh = compare(player, SEEK, opening, False)
    seeded = compare(player, SEEK, opening, True)
    assert fresh["opening"].rings == seeded["opening"].rings
    a, b = fresh["before"], seeded["before"]
    assert [i for i in a.rings if a.rings[i] != b.rings[i]] == [180469]
    print("Opening pending before fire, fresh / preseeded", a.pending, b.pending)
    cancelled = compare(player, REVOKE, revoke)
    replayed = compare(player, SEEK, navigate)
    trials = (batch, each, fresh, seeded, cancelled, replayed)
    rows = [row for frames in trials for row in frames.values()]
    arcs, arrows = counts(rows)
    assert (len(rows), arcs, arrows) == (43, 249, 57)
    print("Matched", len(rows), "draws,", arcs, "arcs,", arrows, "arrows and 544 replay dispatches")


if __name__ == "__main__":
    main()
