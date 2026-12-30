#!/usr/bin/env python3
"""Run a two-shot Level 0 input script through the client, room, recorder and reader.

Read both shots and the intervening edits before simulating either room.
Compare immediate delivery with timing chosen from the saved events. No
historical path, impact, death, or score is fed to the room.
"""

import argparse
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re

from unicorn import UC_HOOK_CODE, x86_const as x86

from campaign_contacts import vectors
from campaign_crater import observe_writes
from campaign_readback import CampaignPlayback, T
from campaign_roundtrip import (
    DEAD,
    FD,
    OWNER,
    V4,
    OriginalRoom,
    RecorderRoom,
    events,
    frames,
    open_client,
    pump,
    requests,
    setup,
    submit,
)
from linux_oracle import REF_DIR, SHA256, emu
from player_machine import SI, player_elf_machines
from replay_catchup import math_bind
from replay_hole_census import snapshot
from replay_level_witness import placement
from replay_window_playback import Reader


def choose(root):
    """Stop at the first fire, then read only the edit stream up to fire two."""
    first = []
    for f in snapshot(root):
        pos, level, owner = {}, False, None
        with gzip.open(f) as fp:
            past = None
            for i, line in enumerate(fp):
                row = json.loads(line)
                [(name, value)] = row["event"].items()
                if name == "GameNameInfo":
                    level = value["game_name"] == "Level 0"
                elif name == "EntityRemoved":
                    pos.pop(value["entity_id"], None)
                elif name == "PosInfo":
                    pos[value["entity_id"]] = (value["pos_x"], value["pos_y"])
                elif name == "TurnInfo":
                    owner = value["player_id"]
                elif name == "FunctionFire":
                    if level and row["tick"] == 550:
                        assert i == 76 and past["tick"] == 550
                        info = past["event"]["FunctionInfo"]
                        assert (
                            info["owner_id"] == value["soldier_id"]
                            and info["corrected_function"] is None
                        )
                        first.append((f, owner, pos, info))
                    break
                past = row
    [(f, owner, pos, info)] = first
    assert owner is not None and len(pos) == 2
    words, mapping = {}, {90: owner}
    d = 1 << 53
    for recorded, (x, y) in pos.items():
        entity = 92 if x < 0 else 93
        mapping[entity] = recorded
        a = round((abs(x) - 1) / 23 * d)
        b = round((y + 14) / 28 * d)
        assert a / d * 23 + 1 == abs(x) and b / d * 28 - 14 == y
        assert 0 <= a < d and 0 <= b < d
        words[entity] = a << 11, b << 11
    assert set(words) == {92, 93} and info["owner_id"] == mapping[92]
    with gzip.open(f) as fp:
        edits = []
        past_line = None
        for i, line in enumerate(fp):
            if i <= 76:
                continue
            row = json.loads(line)
            [(name, value)] = row["event"].items()
            if name == "FunctionInfo" and value["corrected_function"] is None:
                assert value["owner_id"] == mapping[92]
                edits.append((row["tick"], value["function"]))
            if name == "FunctionFire":
                assert (
                    i == 92
                    and row["tick"] == 1485
                    and value["soldier_id"] == mapping[92]
                )
                assert past_line is not None
                assert json.loads(past_line)["tick"] == 1485
                assert "FunctionInfo" in json.loads(past_line)["event"]
                break
            past_line = line
        else:
            raise AssertionError("missing second fire")
    assert [t for t, _ in edits] == [1348, 1397, 1432, 1485]
    assert edits[2][1] == edits[3][1]
    return (
        f,
        mapping,
        (words, {550: info["function"], 1485: edits[-1][1]}, dict(edits[:-1])),
    )


def enter(c, path, due, row, shots, edits):
    if due in shots or due in edits:
        assert row["game"] == 2 and not c.writes
        if due in shots:
            submit(c, path, shots[due])
            req = requests(shots[due])
        else:
            data = edits[due].encode("ascii")
            ptr = c.alloc(len(data) + 1)
            c.wr(ptr, data + b"\0")
            pc = c.pick("::GraphwarGameClient>::update_function") if path else 0x516AD0
            c.invoke(pc, c.client, ptr, len(data))
            pump(c, path)
            req = requests(edits[due])[:1]
        assert events(c, path) == row["events"] + req and frames(c.writes[FD]) == req


def room(path, inputs, held):
    words, shots, edits = inputs
    c, _ = open_client(path, 40)
    r = RecorderRoom(path, 78901, first=77) if path else OriginalRoom(78901, first=77)
    if path:
        observe_writes(r)
    used = placement(r, path, words)
    rp = vectors(r, path, room=True, sizes=(20001,))
    cp = vectors(c, path, sizes=(20001,))
    delayed_up = delayed_down = b""
    wire, states = [], []
    for t in range(1, 2401):
        assert c.writes.keys() <= {FD}
        delayed_up += c.writes.get(FD, b"")
        up = b"" if held and (551 <= t < 555 or 1486 <= t < 1490) else delayed_up
        delayed_up = delayed_up[len(up) :]
        accept = [(8, V4)] if t == 1 else []
        if path:
            r.attempts.clear()
            r.step_wire(t, accept, {8: up})
        else:
            r.step(t, accept=accept, receive=[(8, up)] if up else ())
        if t == 2:
            setup(r, path)
        assert r.writes.keys() <= {8}
        sent = r.writes.get(8, b"")
        assert [(fd, len(e)) for fd, e in r.attempts] == [(8, 72)] * len(frames(sent))
        delayed_down += sent
        down = b"" if held and (555 <= t < 558 or 1490 <= t < 1492) else delayed_down
        delayed_down = delayed_down[len(down) :]
        row = c.step_wire(down, None) if path else c.step(data=down)
        assert row["connected"] and row["id"] == OWNER and row["tick"] == max(2, t)
        assert not any(c.bufs.values()) and not any(r.bufs.values())
        wire.append((up, sent, down))
        states.append(row["game"])
        enter(c, path, t + 1, row, shots, edits)
        if c.saved:
            break
    [blob] = c.saved
    assert not (delayed_up or delayed_down or c.writes)
    assert c.counts == [83] and used == [(92, 0), (92, 1), (93, 0), (93, 1)]
    assert rp == cp and len(rp) == 2 and rp[0] != rp[1]
    delta = 4 if held else 0
    begin, again = (558, 1492) if held else (551, 1486)
    assert [
        (i, v) for i, v in enumerate(states, 1) if i == 1 or states[i - 2] != v
    ] == [
        (1, 1),
        (2, 2),
        (550, 4),
        (begin, 5),
        (1337 + delta, 2),
        (1485, 4),
        (again, 5),
        (2272 + delta, 6),
    ]
    for i, j in ((551 + delta, begin), (1486 + delta, again)):
        assert frames(wire[i - 1][0]) == [{"FunctionsCalculated": {}}]
        for at, side in ((i, 1), (j, 2)):
            [active] = [
                e["FunctionActive"]["active_tick"]
                for e in frames(wire[at - 1][side])
                if "FunctionActive" in e
            ]
            assert active == i + 60
    assert [i for i, w in enumerate(wire, 1) for e in frames(w[1]) if e == DEAD] == [
        2165 + delta
    ]
    print(
        "held" if held else "immediate",
        len(wire),
        len(blob),
        [len(v) // 16 for v in rp],
        flush=True,
    )
    return blob, rp, wire, states


def remap(rows, mapping, expected):
    ids = {**mapping, **{i: i - 95 + mapping[92] + 4 for i in (95, 96, 97)}}
    assert len(set(ids.values())) == len(ids) == 6
    used = []

    def rename(m):
        n = int(m[2])
        used.append(n)
        return m[1] + str(ids[n]).encode()

    rg = rb'("(?:soldier_id|owner_id|entity_id|effect_id|player_id)":)([0-9]+)(?=[},])'
    fixed = [re.sub(rg, rename, row) for row in rows]
    assert len(used) == expected and set(used) == ids.keys()
    return fixed


def suffix(blob, mapping):
    rows = gzip.decompress(blob).splitlines(keepends=True)
    assert len(rows) == 83 and "FunctionFire" in json.loads(rows[55])["event"]
    return remap(rows[54:], mapping, 19)


def immediate_suffix(tape):
    """Derive exact bytes for this one retrospectively timed control."""
    out = []
    for i, row in enumerate(tape):
        if 6 <= i <= 12 or 22 <= i <= 28:
            delay = 7 if i <= 8 else 6 if 22 <= i <= 25 else 4

            def shift(m):
                d = delay if m[1] == b'"tick":' else 4
                return m[1] + str(int(m[2]) - d).encode()

            row, n = re.subn(
                rb'("(?:tick|active_tick|start_tick)":)([0-9]+)(?=[},])', shift, row
            )
            assert n == 1 + (i in (6, 7, 22, 23, 24))
        out.append(row)
    return out


def compare(blob, other, frozen, mapping):
    source = gzip.decompress(frozen).splitlines(keepends=True)
    assert len(source) == 104
    tape = source[75:]
    same = suffix(blob, mapping)
    assert len(same) == 29 and sum(map(len, tape)) == 2736 and same == tape
    off = suffix(other, mapping)
    assert off == immediate_suffix(tape), (
        "immediate control differs beyond transport timing"
    )
    changed = [i for i, (a, b) in enumerate(zip(tape, off, strict=True)) if a != b]
    print(
        "same suffix", len(tape), "changed with immediate delivery", changed, flush=True
    )
    assert changed == list(range(6, 13)) + list(range(22, 29))


def play_pair(
    path, packed, shooter, target, clocks, expected, seek, *, hole=None, observe=None
):
    p = CampaignPlayback(path)
    p.shots, p.opening_clocks, p.clock_writes, p.decoded = 2, [], [], []
    for line in gzip.decompress(packed).splitlines():
        row = json.loads(line)
        life = row["event"].get("LifeInfo")
        label = ["life", life["entity_id"], life["alive"]] if life else ["other"]
        if hole and "DestroyObstacle" in row["event"]:
            label = hole(row["event"]["DestroyObstacle"])
        p.decoded.append((row["tick"], label))
    points = []
    m = p.m
    math_bind(m, p.rebuilt)

    def store(u, *_):
        assert u.reg_read(SI) & 0xFFFFFFFF == shooter
        if not path:
            assert m.rq(u.reg_read(x86.UC_X86_REG_RSP)) == 0x3E44D9
        vec = u.reg_read(x86.UC_X86_REG_RDX)
        n = m.rq(vec + 16)
        assert 0 < n <= m.rq(vec) and n * 16 == len(expected[len(points)])
        points.append(m.rd(m.rq(vec + 8), n * 16))

    pc = m.pick("::GraphwarFunctionManager>::set_function_points") if path else 0x456810
    m.uc.hook_add(UC_HOOK_CODE, store, begin=pc, end=pc)
    m.uc.ctl_flush_tb()
    count, checkpoints, clips = clocks
    p.load_expected(Reader(path), packed, count, checkpoints, clips)
    p.observe()

    def step(op, delta):
        p.step(op, delta)
        if observe is not None:
            observe(m, p.logs[-1]["clock"])

    step("frame", 0)
    if seek:
        for _ in checkpoints[1:]:
            step("next", 0)
            step("frame", 0)
    else:
        p.step("toggle", 0)
        for _ in range(checkpoints[0], checkpoints[-1]):
            step("frame", T + 1)
        step("frame", 0)
    step("frame", 0)
    final = p.logs[-1]
    assert len(points) == 2 and (expected == points)
    assert final["cursor"] == count - 1
    assert (final["state"], final["clock"], final["winner"], final["turn"]) == (
        6,
        checkpoints[-1],
        0,
        2,
    )
    assert final["life"] == [(shooter, 1), (target, 0)]
    assert [i for row in p.logs for i, _, _ in row["events"]] == list(range(count))
    return p.logs, p.applied


def play(path, packed, shooter, target, clocks, expected, seek):
    assert [len(p) for p in expected] == [20001 * 16] * 2
    logs, applied = play_pair(path, packed, shooter, target, clocks, expected, seek)
    count = clocks[0]
    final = logs[-1]
    assert len(logs) == (11 if seek else 1723)
    stamp = 1492 if seek else 2169
    assert final["death"] == {target: stamp}
    assert applied == [(stamp, ["life", target, False])]
    print("seek" if seek else "clock", count, len(logs), stamp, flush=True)
    return logs


def trial(path, f, mapping, inputs):
    immediate = room(path, inputs, False)
    gc.collect()
    held = room(path, inputs, True)
    assert held[1] == immediate[1]
    assert immediate[2][:550] == held[2][:550]
    frozen = f.read_bytes()
    compare(held[0], immediate[0], frozen, mapping)
    logs = {}
    for natural, blob in [(False, held[0]), (True, frozen)]:
        shooter, target = (mapping[92], mapping[93]) if natural else (92, 93)
        clocks = (
            104 if natural else 83,
            [558, 1290, 1492, 2225, 2276],
            [6 if natural else 2, 1341, 2276],
        )
        for seek in (True, False):
            gc.collect()
            logs[natural, seek] = play(
                path, blob, shooter, target, clocks, held[1], seek
            )
    return immediate, held, logs


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    opt = p.parse_args()
    if not __debug__:
        p.error("requires assertions")
    assert all(v == 62 for v in player_elf_machines(opt.player).values())
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    data = choose(opt.snapshot)
    ref = trial(None, *data)
    for path in opt.player:
        gc.collect()
        assert trial(path, *data) == ref
    print("PASS", 1 + len(opt.player), "libraries, each 2 rooms and 4 playbacks")


if __name__ == "__main__":
    main()
