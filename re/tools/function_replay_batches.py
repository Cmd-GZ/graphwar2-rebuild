#!/usr/bin/env python3
"""Play the synthetic spectator stream from function_fire_batches in memory.

Capture a new recorder vector in each Linux build. Compare seeking and
three controlled playback schedules with that build's live draw arguments.
This never goes through disk storage or a Godot scene.
"""

from pathlib import Path
import argparse
import contextlib
import gc
import io
import json
from struct import pack, unpack

import function_fire_batches as f
import ring_replay_cadence as c
from manager_sync_oracle import Sync
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RSI


def record(data, path, cuts, *, observe=None):
    with contextlib.redirect_stdout(io.StringIO()):
        rows, raw = f.run(data, path, cuts, False, observe=observe)
    n = len(raw)
    values = [item for row in rows for item in row[4]]
    assert n == len(values) == 105
    stop = cuts[0] if cuts else 8
    assert [t for t, _ in values] == [3] * 24 + [4] * 70 + [8, 8, 9] + [10] * stop + [
        11
    ] * (8 - stop)
    assert [int.from_bytes(b[:8], "little") - f.HIGH for b in raw[-8:]] == f.FINAL
    return rows, values, raw


def player(path, values, raw, *, load=None, observe=None, expected_tables=None):
    # name=None avoids every file-backed source in ring_replay_cadence.
    with contextlib.redirect_stdout(io.StringIO()):
        r = c.Run(path, None)
    m = r.m
    n = len(values)
    if load is None:
        vec, data = m.alloc(24), m.alloc(n * 80)
        m.wr(vec, c.Q(n, data, n))
        assert len(raw) == n
    else:
        assert raw is None
        vec = load(r)
        data = m.rq(vec + 8)
        assert m.rq(vec + 16) == n
        incoming = m.rd(data, 80 * n)
    for i, (tick, event) in enumerate(values):
        ((key, body),) = event.items()
        dst = data + 80 * i
        if load is None:
            m.wr(dst, raw[i])
        assert tick == m.u32(dst + 72)
        r.rows.append(
            (tick, json.dumps(event, separators=(",", ":")).encode(), key, body)
        )
        # Recreate owned text only when moving between guests. A loader
        # already produced a valid Vec with all of its original allocations.
        if key in ("GameNameInfo", "FunctionInfo"):
            if load is None:
                r.message(i, dst)
        else:
            assert key in (
                "TurnModeInfo",
                "EntityEffectInfo",
                "TeamInfo",
                "GameStateInfo",
                "ColorInfo",
                "SoldierInfo",
                "AxisModeInfo",
                "FunctionModeInfo",
                "TimeModeInfo",
                "PlayerInfo",
                "ClearObstacles",
                "AddObstacle",
                "PosInfo",
                "LifeInfo",
                "TurnCountInfo",
                "TurnInfo",
                "EndOfTurnInfo",
                "FunctionFire",
                "FunctionPoints",
                "FunctionActive",
                "EffectInfo",
                "DestroyObstacle",
            ), key
        guest = m.rd(dst, 72)
        assert (
            json.loads(m.serialize(guest)) if path else Sync.wire(m, guest)
        ) == event, i
        if key == "PosInfo":
            xy = unpack("<II", pack("<ff", body["pos_x"], body["pos_y"]))
            assert (
                r.positions.setdefault(xy, (body["entity_id"], i))[0]
                == body["entity_id"]
            )
    p = m.owner + 24
    if path:
        pc = {name: m.pick("::GraphwarReplayPlayer>::" + name) for name in c.REPLAY}
        process, reg = c.client_process_entry(m)
        args = (m.client,) if reg == c.DI else (m.alloc(12), m.client)
    else:
        pc, process, args = c.REPLAY, 0x518400, (m.client,)
    if load is not None:
        assert m.rd(data, 80 * n) == incoming
    before = m.rd(vec, 24)
    r.call(pc["new"], p, vec)
    assert m.rd(p + 16, 24) == before
    last = values[-1][0]
    assert c.tables(m, p) == (
        expected_tables or dict(checkpoints=[last], clips=[4, last])
    ), c.tables(m, p)

    def remote(u, *_):
        i = m.rq(p + 8)
        assert m.rq(p) == 1 and i < n
        tag = m.rq(u.reg_read(c.DI))
        assert tag == m.rq(data + 80 * i)
        r.dispatch.append((i, m.u32(m.tick + 64), *r.state(), tag - f.HIGH))

    [(state, consume)] = [
        (m.rq(m.rq(v + 8)) + 24, m.rq(m.rq(v + 16) + 32))
        for b in f.LinuxOracle.buckets(m, m.handler + 8, 56)
        if m.rq(b) == 37
        for v in f.LinuxOracle.buckets(m, b + 8, 24)
    ]
    assert state == m.gsm and (path or consume == 0x477B20)
    r.calls = []

    def points(u, *_):
        assert m.rq(u.reg_read(UC_X86_REG_RSI)) == f.HIGH + 37
        r.calls.append((m.u32(m.tick + 64), *r.state()))

    m.uc.hook_add(UC_HOOK_CODE, remote, begin=r.remote, end=r.remote)
    m.uc.hook_add(UC_HOOK_CODE, points, begin=consume, end=consume)
    if observe is not None:
        observe(r, consume)
    m.uc.ctl_flush_tb()

    def play(delta, label=None):
        m.timer += delta
        r.call(pc["process"], p, m.client)
        r.call(process, *args)
        if label is not None:
            r.snap(label)

    return r, play, lambda op: r.call(pc[op], p, m.client)


def arcs(frame):
    return {s: v[0] for s, v in frame.rings.items()}


def probe(path, captured, mode, *, load=None, observe=None):
    gc.collect()
    rows, values, raw = captured
    last = values[-1][0]
    r, play, command = player(path, values, raw, load=load, observe=observe)
    pre = ()
    if mode == "seek":
        command("go_to_next_checkpoint")
        pre = (len(r.dispatch), *r.state(), *r.queues())
        assert pre[0] == sum(t < last for t, _ in values)
        play(0, "paused")
        play(f.TICK * 4, "hold")
        assert r.frames["paused"] == r.frames["hold"]
        command("toggle_pause")
        play(f.TICK + 10000, "after")
    else:
        # Ordinary process from tick 0, with startup seek deliberately omitted.
        play(10000)
        for t in range(1, last + 2):
            if mode == "catchup" and t == last - 1:
                continue
            dt = 2 if mode == "catchup" and t == last else 1
            play(dt * f.TICK, t if t >= 4 else None)
            if mode == "same" and t <= last:
                # An extra frame dispatches new records before the next tick/pump.
                play(0, ("same", t) if t >= 4 else None)
    assert [i for i, *_ in r.dispatch] == list(range(105))
    assert len(r.calls) == 2
    end = r.frames["after" if mode == "seek" else last + 1]
    live, empty = rows[-2], rows[-1]
    assert end.phase == 4 and end.pending == ([] if mode == "catchup" else live[1][1])
    assert end.clock[:5] == (104, last, last + 1, 0, 0)
    assert end.fraction == empty[-1][1] and end.view == empty[-1][0][0]
    matched = [s for s in f.READY if arcs(end)[s] == empty[-1][3][s]]
    group = sum(t == last for t, _ in values)
    assert matched == ([94] if mode == "catchup" and last == 11 else live[1][1]), (
        mode,
        last,
        matched,
    )
    assert all(
        a == b
        for s in f.READY
        for a, b in zip(
            [v[:3] + v[5:] for v in arcs(end)[s]],
            [v[:3] + v[5:] for v in empty[-1][3][s]],
            strict=True,
        )
    )
    if mode in ("seek", "same"):
        paused = mode == "seek"
        mid = r.frames["paused" if paused else ("same", last)]
        assert mid.clock[:5] == (104, last, last, group, 0)
        assert (mid.phase, mid.pending) == (4, f.READY)
        assert (mid.fraction == live[-1][1]) == (not paused)
        assert (arcs(mid) == live[-1][3]) == (not paused and group == 1)
        assert not set(f.READY).intersection(mid.starts)
        assert all(
            start == end.fraction for s, start in end.starts.items() if s in f.READY
        )
    if mode == "normal":
        assert [t for i, t, *_ in r.dispatch] == [t for t, _ in values]
        assert arcs(end) != live[-1][3]
        for s in f.READY:
            assert all(
                abs(a - b) < 1e-6
                for a, b in zip(
                    f.widths(arcs(end)[s]), f.widths(live[-1][3][s]), strict=True
                )
            )
    if mode == "catchup":
        assert {t for i, t, *_ in r.dispatch[-8:]} == {last}
    if mode == "seek":
        assert pre == (
            (97, 2, [94], 0, 0) if group == 8 else (105 - group, 3, [], 0, 0)
        )
    early = (10 if mode == "seek" else 11, 3, [])
    late = (last + 1, 4, f.READY)
    assert r.calls == (
        [late, (last + 1, 4, [92])]
        if mode == "catchup" or group == 8
        else [early, late]
        if group == 2
        else [early, early]
    )
    print(mode, "pre", pre, "tag37", r.calls, "matched@empty", matched)
    for key in (
        ("paused", "after")
        if mode == "seek"
        else (("same", last), last + 1)
        if mode == "same"
        else (last + 1,)
    ):
        frame = r.frames[key]
        bases = [
            round(f.fl(frame.starts[s]), 5) if s in frame.starts else None
            for s in f.READY
        ]
        widths = [round(f.widths(arcs(frame)[s])[0], 7) for s in f.READY]
        print(
            " ",
            key,
            frame.clock[:5],
            frame.phase,
            frame.pending,
            round(f.fl(frame.fraction), 6),
            bases,
            widths,
            "arcs equal live sync",
            arcs(frame) == live[-1][3],
        )
    return r.frames, r.dispatch, r.calls, pre


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    players = f.player_elf_machines(parser.parse_args().player)
    assert set(players.values()) == {62}
    f.emu.SO = str(f.REF_DIR / "game/libgraphwarrust.so")
    assert f.sha256(Path(f.emu.SO).read_bytes()).hexdigest() == f.SHA256
    print("Linux original", f.SHA256)
    for path in players:
        print("Linux player", path.name, f.sha256(path.read_bytes()).hexdigest())
    data = f.server()
    common = None
    for cuts in ((), (6,), (7,)):
        control = {}
        for binary in (None, *players):
            gc.collect()
            captured = record(data, binary, cuts)
            rows, values, _ = captured
            if common is None:
                common = [event for _, event in values]
            assert [event for _, event in values] == common
            if not binary:
                original = rows
            else:
                assert original == rows
            print(
                "case",
                cuts,
                binary.parent.name if binary else "reference",
                "ticks",
                [t for t, _ in values[-8:]],
                "live",
                rows[-2][1],
                "arcs",
                [round(f.widths(rows[-2][-1][3][s])[0], 7) for s in f.READY],
            )
            for mode in ("seek", "normal", "same", "catchup"):
                result = probe(binary, captured, mode)
                if not binary:
                    control[mode] = result
                else:
                    assert control[mode] == result, (cuts, mode)
            print("ok")
    print("matched 3 partitions x 4 replay cadences on", len(players), "Linux players")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    main()
