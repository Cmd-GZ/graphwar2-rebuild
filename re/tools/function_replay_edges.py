#!/usr/bin/env python3
"""Measure the last Line2D append in one original room and a reloaded replay.

Collect f64 points at the setter. Give those same bytes to the real setter
on two isolated draw clients. Clock and engine calls use function_draw_reveal.
The server points are an artificial control only, not an observed rendering.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import iter_unpack, pack

import function_draw_reveal as d
import function_replay_active as replay
from function_draw_reveal import f32, fl, ops_named

START = 71
TAILS = {
    (94, 534): (0xBF6F3F89, 0x41543958),
    (94, 535): (0xBF71A5EF, 0x41543958),
    (94, 536): (0xBF740C56, 0x41543958),
    (92, 3983): (0x41C7EFFD, 0x3F483127),
}


def install(pair, sid, raw, events):
    """Replay only the owner, mode and function context needed by this line."""
    ids = {94: (88, 78, 84, 90, 100, 105), 92: (86, 77, 83, 90, 101, 107)}
    soldier, team, color, mode, function, active = (events[i] for i in ids[sid])
    assert (
        soldier[1]["soldier_id"]
        == team[1]["entity_id"]
        == function[1]["owner_id"]
        == sid
    )
    assert color[1]["entity_id"] == soldier[1]["player_id"]
    assert active == ("FunctionActive", {"owner_id": sid, "active_tick": START})
    # Reset the dummy 210 entry that Shot used to initialize the original.
    reset = (
        "FunctionInfo",
        {"owner_id": 210, "function": "0", "corrected_function": "0"},
    )
    pair.feed(
        10,
        [
            reset,
            ("GameStateInfo", {"game_state": "Setup"}),
            soldier,
            team,
            color,
            mode,
            function,
        ],
    )
    n = len(raw) // 16
    for runner in pair.runners:
        m = runner.m
        manager = m.fm if runner.original else m.managers[8]
        method = (
            0x456810
            if runner.original
            else m.pick("::GraphwarFunctionManager>::set_function_points")
        )
        data = m.alloc(len(raw)) if runner.original else m.new(len(raw), 8)
        vec = m.alloc(24)
        m.wr(vec, pack("<QQQ", n, data, n))
        m.wr(data, raw)
        assert m.rq(m.queue + 48) == 0
        m.invoke(method, manager, sid, vec)
        assert m.rq(m.queue + 48) == 1
    pair.feed(11, [active, events[109]])
    rgb = color[1]["color"]
    return rgb["r"] | (rgb["g"] << 8) | (rgb["b"] << 16)


def last(n):
    t, extra = divmod(n, 30)
    assert extra
    return START + t, (extra * d.TICK + 29) // 30


def draw(player, sid, raw, events, frozen, *, axis=None):
    pair = d.Pair(player, frozen, False)
    for runner in pair.runners:
        runner.include_border = axis is not None
    rgb = install(pair, sid, raw, events)
    points = [(f32(x), f32(y)) for x, y in iter_unpack("<dd", raw)]
    n = len(points)
    assert points[-1] == TAILS[sid, n]
    end = START + n // 30 + 61
    ns = {(t, 0) for t in range(START, end + 1)}
    for total in (534, 535, 536) if sid == 94 else (3983,):
        t, q = last(total)
        ns.update(((t, q - 1), (t, q)))
    visible, written, summary = [], 0, {}
    for t, q in sorted(ns):
        bits, ops, vs, rows = pair.draw(t, q)
        if axis is not None:
            for runner in pair.runners:
                m = runner.m
                assert m.rd(m.axis + 24, 1) == bytes([axis])
        added = ops_named(ops, "add")
        reads = ops_named(ops, "read")
        heads = ops_named(ops, "head")
        cap = min(n, (t - START) * 30 + q * 30 // d.TICK)
        if t in (START, end):
            assert not (rows or vs or added or reads or heads)
            assert ops_named(ops, "free") == ([(1, n)] if t == end else [])
            continue
        assert vs == [raw]
        assert ops_named(ops, "update") == [(sid, n, cap, rgb)]
        assert cap == min(n, int((fl(bits) - START) * 30))
        assert added == [(1, *p) for p in points[written:cap]]
        assert len(rows) == 1 and rows[0][:3] == (sid, 1, cap)
        assert reads == [(1, i) for i in range(cap - 1, cap - 26, -5)]
        assert [h[:2] for h in heads] == [points[i] for _, i in reads]
        assert [h[2] for h in heads] == [f32(r) for r in (0.13, 0.12, 0.11, 0.10, 0.09)]
        alpha = max(0.0, 1.0 - max(0, t - START - n // 30) / 60.0)
        assert rows[0][-1] == f32(alpha) and all(h[-1] == f32(alpha) for h in heads)
        assert ops_named(ops, "rgba")[-1][-1] == f32(alpha)
        visible.extend(added)
        if sid == 94 and t == 88 and q in (last(535)[1] - 1, last(535)[1]):
            print(
                "boundary",
                sid,
                n,
                t,
                q,
                "written",
                cap,
                "add",
                len(added),
                "head indices",
                [i for _, i in reads],
            )
        if cap == n and written < n:
            assert (t, q) == last(n)
        written = cap
        summary[t, q] = [op for op in ops if op[0] != "update"]
    assert written == pair.points == n and visible == [(1, *p) for p in points]
    assert pair.freed == 1
    print(
        "line",
        sid,
        n,
        "frames",
        len(ns),
        "final",
        *last(n),
        "f32",
        *(hex(v) for v in points[-1]),
        "transparent",
        end - 1,
        "freed",
        end,
        "sha256",
        pair.trace.hexdigest(),
    )
    return summary


def compare(small, big, n):
    def keep(ops):
        return [op for op in ops if op[0] not in {"add", "count", "read", "head"}]

    assert small.keys() == big.keys()
    for k, a in small.items():
        b = big[k]
        if k < last(n):
            assert a == b
            continue
        assert ops_named(a, "add") == [] and len(ops_named(b, "add")) == int(
            k == last(n)
        )
        assert ops_named(a, "count") == [(1, n - 1)] and ops_named(b, "count") == [
            (1, n)
        ]
        assert ops_named(a, "read") == [
            (line, i - 1) for line, i in ops_named(b, "read")
        ]
        for h1, h2 in zip(ops_named(a, "head"), ops_named(b, "head"), strict=True):
            assert h1[0] != h2[0] and h1[1:] == h2[1:]
        assert keep(a) == keep(b)


def main():
    p = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, required=True)
    p.add_argument("--frozen", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if not args.player.is_file():
        p.error("missing player")
    if set(replay.player_elf_machines([args.player]).values()) != {62}:
        p.error("expected a Linux x86-64 player")
    d.emu.SO = str(replay.storage.REF)
    assert sha256(replay.storage.REF.read_bytes()).hexdigest() == replay.f.SHA256
    events, server, old, loaded = replay.observed_vectors()

    def sample(sid, v):
        gc.collect()
        return draw(args.player, sid, v[sid], events, args.frozen)

    small, medium, large = (sample(94, v) for v in (loaded, old, server))
    compare(small, medium, 535)
    compare(medium, large, 536)
    assert sample(92, server) == sample(92, old)
    print(
        "Matched draw calls, variable final append and all five head positions; frozen",
        args.frozen,
    )


if __name__ == "__main__":
    main()
