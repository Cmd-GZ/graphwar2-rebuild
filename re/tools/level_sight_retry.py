#!/usr/bin/env python3
"""Check real Linux level_12 callback boundaries without a saved match.

Set synthetic words just before extraction. Let the room retry on its own.
Keep the real grid, position table, queue, client writes and subscriber order.
"""

import argparse
import gc
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
from struct import unpack

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_RSI as SI,
    UC_X86_REG_RDI as DI,
    UC_X86_REG_RBX as BX,
)
from campaign_roundtrip import (
    V4,
    OriginalRoom,
    RecorderRoom,
    frames,
    setup,
    open_client,
    FD,
)
from campaign_crater import observe_writes
from campaign_open_oracle import HIGH, POS
from replay_level_witness import placement_sequence
from replay_hole_delivery import bitmap
from linux_oracle import REF_DIR, SHA256, emu, LinuxOracle
from player_machine import player_elf_machines
from replay_crater_inputs import radius_sites

HALF = 1 << 63
TOP = 7 << 61
LOW = 1 << 61
FLAT = HALF, HALF
X_MATCH = 0x8000000000011000
Y_NEXT = 0x9BE2BE2BE2BE3000
SIGHT = {
    "third": [500, 500, 190],
    "fifth": [500] * 4 + [190],
    "sixth": [500] * 5 + [140],
    "last": [190],
    "partial": [76],
    "equal": [501, 190],
    "before": [500, 190],
    "above": [500, 190],
    "edge": [240],
    "cap": [1000, 190],
}


def plan(case):
    if case in ("last", "partial"):
        # Last and partial differ at a single word in their shared prefix.
        yield 92, FLAT
        for _ in range(99):
            yield 93, (0, HALF)
        if case == "partial":
            yield 93, (0, HALF)
            yield 92, (HALF >> 1, HALF)
        yield 93, FLAT
        return
    if case in ("above", "edge"):
        y = Y_NEXT - ((case == "edge") << 11)
        yield 92, (HALF, y)
        yield 93, (HALF, y)
        if case == "edge":
            return
    elif case in ("equal", "before"):
        yield 92, (HALF, TOP)
        yield 93, (X_MATCH - ((case == "before") << 11), TOP)
    elif case == "cap":
        yield 92, (63 << 58, 5 << 60)
        yield 93, (63 << 58, 63 << 58)
    else:
        for i in range({"third": 2, "fifth": 4, "sixth": 5}[case]):
            y = LOW if i % 2 else TOP
            yield 92, (HALF, y)
            yield 93, (HALF, y)
    yield 92, FLAT
    yield 93, FLAT


class Words:
    """Provide each draw in order, including a second pass on the same IDs."""

    def __init__(self, case):
        self.values = list(plan(case))
        self.i = 0

    def draw(self, key, axis, index):
        assert index == self.i and index % 2 == axis
        expected, xy = self.values[self.i // 2]
        assert key == expected
        self.i += 1
        return xy[axis]


def staged(m, q):
    cap, p, n = unpack("<QQQ", m.rd(q + 56, 24))
    assert n <= cap and n <= 12
    result = []
    for i in range(n):
        addr = p + i * 72
        tag = m.rq(addr) - HIGH
        if i == 0:
            assert tag == 39
            result.append(("clear",))
        elif i == 1:
            assert tag == 40
            result.append(("center", *unpack("<ddd", m.rd(addr + 8, 24))))
        else:
            assert tag == POS
            result.append((m.u32(addr + 32), *unpack("<ddd", m.rd(addr + 8, 24))))
    return result


def run(path, name):
    c, _ = open_client(path, 40)
    r = RecorderRoom(path, 78901, first=77) if path else OriginalRoom(78901, first=77)
    if path:
        observe_writes(r)
    else:
        assert r.rq(0x9BAC98) == 0x3C2530

    def hook(pc, fn):
        r.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)

    def select(klass, method, addr):
        return r.pick(f"::Graphwar{klass}>::{method}") if path else addr

    def obj(k, i):
        return r.manager(k + "_manager") if path else r.managers[i]

    soldier = obj("soldier", 5)
    pos = obj("plane_pos", 6)
    target = obj("target", 9)
    team = obj("team", 10)
    grid = obj("obstacle", 12)
    mode = obj("mode", 15)
    gsm = r.gsm
    queue = r.queue
    words = Words(name)
    used = placement_sequence(r, path, words.draw)
    radii = [0, HALF] if name == "sixth" else [0]
    at, _ = radius_sites(r, path)
    raw = []

    def radius(u, *_):
        idx = len(raw)
        raw.append(u.reg_read(BX))
        u.reg_write(BX, radii[idx])

    hook(at, radius)
    samples = []
    board = []
    log = []
    masks = []
    active = []

    def history(k):
        tbl = r.rq(pos + 16) + 24
        players = sorted(
            (r.u32(a), *unpack("<3d", r.rd(a + 8, 24)))
            for a in LinuxOracle.buckets(r, tbl, 32)
        )
        assert len(players) == r.rq(tbl + 24)
        q = (r.rq(queue + 48), r.rq(queue + 72), r.rd(queue + 80, 1)[0])
        objects = (soldier, pos, target, team, grid, mode, gsm, queue + 24)
        refs = [
            (
                r.rq(o - 24),
                r.rq(o - 16),
                int.from_bytes(r.rd(o - 8, 8), "little", signed=True),
            )
            for o in objects
        ]
        log.append((k, words.i, players, q, refs, staged(r, queue)))

    def enter(k):
        def f(u, *_):
            name = k
            if k == "place":
                name = str(u.reg_read(SI) & 0xFFFFFFFF)
            active[:] = [name]
            if name == "accept":
                samples.append([])
                masks.append(bitmap(r, grid))
            elif name in ("92", "93"):
                board.append([])
            history(name)

        return f

    def sample(u, *_):
        if not active or active[0] not in ("accept", "92", "93"):
            return
        assert u.reg_read(DI) == grid
        b = r.rd(u.reg_read(SI), 16)
        readings = (samples if active[0] == "accept" else board)[-1]
        if not readings:
            history("sample." + active[0])
        assert r.rq(grid - 8) == 1
        readings.append(b)

    for tag, klass, method, address in [
        ("gen", "LevelGenerator", "generate_level_custom", 0x466D20),
        ("terrain", "LevelManager", "setup_level_12::{closure#0}", 0x4A5E80),
        ("place", "LevelGenerator", "place_entity", 0x465A70),
        ("write", "PlanePosManager", "set_position", 0x3C64C0),
        ("accept", "LevelManager", "setup_level_12::{closure#1}", 0x4A6020),
        ("send", "EventQueue", "send_buffer", 0x3D3410),
        ("start", "GameStateManager", "start_game", 0x46F690),
    ]:
        hook(select(klass, method, address), enter(tag))
    hook(select("ObstacleManager", "is_obstacle", 0x3F15B0), sample)
    wire = []
    r.uc.ctl_flush_tb()
    for t in range(1, 5):
        accept = [(8, V4)] if t == 1 else []
        up = c.writes.get(FD, b"")
        if path:
            r.attempts.clear()
            r.step_wire(t, accept, {8: up})
        else:
            r.step(t, accept=accept, receive=[(8, up)] if up else ())
        if t == 2:
            setup(r, path, "level_12")
            history("done")
        down = r.writes.get(8, b"")
        wire.append((up, down))
        c.step_wire(down, None) if path else c.step(data=down)
    assert len(used) == words.i == len(words.values) * 2
    assert len(radii) == len(raw)
    assert used == [(key, axis) for key, _ in words.values for axis in (0, 1)]
    return log, board, samples, wire, raw, masks


def verify(name, trace):
    log, board, samples, wire, raw, masks = trace
    assert [len(row) for row in samples] == SIGHT[name]
    assert [len(row) for row in board] == (
        [48, 100, 48, 48]
        if name == "partial"
        else [48, 147]
        if name == "last"
        else [48, 48] * len(samples)
    )
    rounds = [row for row in log if row[0] == "accept"]
    assert len(rounds) == len(samples)
    # The position table resets on each pass, the queue only on a terrain reset.
    expected = [("clear",), ("center", 0.0, 0.0, 3.0)]
    assert [t for t, *_ in log].count("sample.accept") == len(samples)
    for tag, i, players, q, refs, entries in log:
        if tag == "sample.accept":
            # Soldier, position, target, team, obstacle, mode, state, queue.
            assert [r[2] for r in refs] == [1, 1, 1, 0, 1, 0, 0, 0]
        if tag in ("sample.92", "sample.93"):
            assert [r[2] for r in refs] == [
                int(tag == "sample.92"),
                0,
                int(tag == "sample.93"),
                1,
                1,
                0,
                0,
                0,
            ]
        if tag == "write":
            assert refs[1][2] == -1 and refs[3][2] == 1
            assert refs[4][2] == 0
        if tag == "92":
            assert players == []
        if tag == "93":
            assert [k for k, *_ in players] == [92]
            expected.extend(players)
        if tag == "terrain":
            assert entries == []
            if i:
                assert i == 20 and name == "sixth" and len(players) == 2
                expected = [("clear",), ("center", 0.0, 0.0, 5.5)]
        if tag == "accept":
            assert [k for k, *_ in players] == [92, 93]
            expected.append(players[-1])
            assert entries == expected and q == (3, len(entries), 1)
    (send, start, done) = log[-3:]
    assert (
        send[0] == "send" and send[5] == expected and send[3] == (3, len(expected), 1)
    )
    assert start[0] == "start" and start[3] == (3 + len(expected), 0, 0)
    assert done[0] == "done" and done[3] == (0, 0, 0)
    assert send[2] == start[2] == done[2] == expected[-2:]
    assert send[4][-1][2] == -1 and start[4][-2][2] == -1
    observed = []
    for _, packet in wire:
        for row in frames(packet):
            [(tag, e)] = row.items()
            if tag == "ClearObstacles":
                observed.append(("clear",))
            if tag in ("AddObstacle", "PosInfo"):
                observed.append(
                    (e.get("entity_id", "center"), e["pos_x"], e["pos_y"], e["radius"])
                )
    assert expected + expected[-2:] == observed
    if name in ("equal", "before"):
        target = rounds[0][2][-1][1]
        x, y = unpack("<dd", samples[0][499])
        assert y == 10.5 and (x == target if name == "equal" else x > target)
    if name in ("above", "edge"):
        x, y = unpack("<dd", samples[0][239])
        ix = int(x * 1000 / 50 + 500)
        iy = int(y * 1000 / 50 + 300)
        pixel = masks[0][iy * 1000 + ix]
        assert ix == 490
        assert (iy, pixel) == ((360, 211) if name == "edge" else (361, 255))
    if name == "partial":
        assert [p[0] for p in expected[2:]] == [92, 92, 93]
        assert [p[1] for p in expected[2:]] == [-12.5, -6.75, 12.5]
    if name == "cap":
        assert unpack("<dd", samples[0][-1])[0] < rounds[0][2][-1][1]
    return (
        len(log),
        len(raw),
        send[1],
        sum(map(len, board)),
        sum(map(len, samples)),
        len(expected),
        len(observed),
        sum(len(s) for _, s in wire),
    )


def negative(name, trace):
    # Perturb copied observations only. Require the expected mismatch,
    # without swallowing loading failures or guest execution errors.
    from copy import deepcopy

    changed = deepcopy(trace)
    log, board, samples, wire, raw, masks = changed
    if name == "sixth":
        [a, b] = [r for r in log if r[0] == "terrain"]
        assert a[5] == b[5] == []
        b[5].append(("clear",))
    elif name == "partial":
        assert log[-3][5].pop(2)[0] == 92
    elif name == "equal":
        assert len(samples[0]) == 501
        samples[0].pop()
    elif name == "edge":
        assert masks[0][360490] == 211
        masks[0] = masks[0][:360490] + b"\xff" + masks[0][360491:]
    elif name == "cap":
        assert len(samples[0]) == 1000
        samples[0].append(samples[0][-1])
    else:
        return 0
    try:
        verify(name, changed)
    except AssertionError:
        return 1
    raise AssertionError(("accepted mutation", name))


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", action="append", default=[], type=Path)
    p.add_argument("--negative", action="store_true")
    opt = p.parse_args()
    if not __debug__:
        p.error("requires assertions")
    assert all(k == 62 for k in player_elf_machines(opt.player).values())
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    for lib in [Path(emu.SO), *opt.player]:
        print("sha256", sha256(lib.read_bytes()).hexdigest())
    print("case states radii draws placement sight staged wire_geometry down_bytes")
    bad = 0
    for name in SIGHT:
        with redirect_stdout(StringIO()):
            gc.collect()
            ref = run(None, name)
        print(name, *verify(name, ref), flush=True)
        for path in opt.player:
            with redirect_stdout(StringIO()):
                gc.collect()
                player = run(path, name)
            verify(name, player)
            assert ref == player, name
        if opt.negative:
            bad += negative(name, ref)
    if opt.negative:
        assert bad == 5
        print("rejected", bad, "synthetic observations")
    print("PASS", len(SIGHT), "cases per image,", 1 + len(opt.player), "images")


if __name__ == "__main__":
    main()
