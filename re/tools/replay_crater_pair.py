#!/usr/bin/env python3
"""Run a two-shot Level 12 recording under independently controlled tick orders.

Hold complete frames. Let each room calculate both paths, collisions, effects
and results. Compare absolute ticks and event bytes from the first submission
onward. The order and delivery schedule are post-hoc conditions.
"""

import argparse
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path
from struct import unpack
from typing import NamedTuple

from campaign_contacts import vectors
from campaign_crater import ORDERS, client_grid, observe_writes
from campaign_roundtrip import (
    DEAD,
    FD,
    OWNER,
    V4,
    OriginalRoom,
    RecorderRoom,
    frames,
    open_client,
    setup,
)
from life_delivery_matrix import state
from linux_oracle import REF_DIR, SHA256, emu
from player_machine import player_elf_machines
from prefire_life import watch
from replay_catchup import math_bind
from replay_crater_inputs import choose, radius_word
from replay_hole_delivery import Changes, bitmap, pending, shape
from replay_level_pair import enter, play_pair, remap
from replay_level_witness import placement_sequence
from result_authority_player import subscriber_maps


class Outcome(NamedTuple):
    saved: bytes
    vectors: list
    wire: list
    grids: list
    holes: int
    deaths: int


def split(buf):
    """Keep the points frame and everything after it for a later receive."""
    at = 0
    assert [next(iter(e)) for e in frames(buf)] == [
        "FunctionInfo",
        "FunctionFire",
        "GameStateInfo",
        "FunctionInfo",
        "FunctionPoints",
        "GameStateInfo",
    ]
    for _ in range(4):
        at += 2 + int.from_bytes(buf[at : at + 2], "big")
    assert len(frames(buf[:at])) == 4 and len(frames(buf[at:])) == 2
    return buf[:at]


def check_wire(wire):
    assert len(wire) == 1938
    assert b"".join(w[1] for w in wire) == b"".join(w[2] for w in wire)
    for t in (1161, 1546):
        assert frames(wire[t - 1][0]) == [{"FunctionsCalculated": {}}]
        for idx, at in ((1, t), (2, t + 2)):
            [active] = [
                e["FunctionActive"]["active_tick"]
                for e in frames(wire[at - 1][idx])
                if "FunctionActive" in e
            ]
            assert active == t + 60
    stream = [(t, e) for t, w in enumerate(wire, 1) for e in frames(w[1])]
    assert [t for t, e in stream if e == DEAD] == [1727]
    assert [(t, e["LifeQueuedDeath"]) for t, e in stream if "LifeQueuedDeath" in e] == [
        (1546, {"entity_id": 93, "tick": 1727})
    ]
    [(t, q)] = [
        (t, e["QueueDestroyObstacle"]) for t, e in stream if "QueueDestroyObstacle" in e
    ]
    assert (t, q["tick"]) == (1161, 1326)
    assert [
        (t, shape(e["DestroyObstacle"])) for t, e in stream if "DestroyObstacle" in e
    ] == [(1326, shape(q))]


def check_grids(path, taps, holes, initial, after, final):
    [(due, circle)] = taps.scheduled
    assert due == 1326
    assert taps.acks == [(1326, circle, {1326: [circle]} if holes == 1 else {})]
    if not path:
        assert taps.suppressed == ([0] if holes == 1 else [])
    assert [paint[:3] for paint in taps.paints] == [
        (1326, s, circle) for s in "OT"[:holes]
    ]
    stages = [initial]
    for i, (_, _, _, before, painted) in enumerate(taps.paints):
        assert stages[-1] == before and len(before) == len(painted) == 600000
        changes = [(a, b) for a, b in zip(before, painted) if a != b]
        assert not any(a == 255 for a, b in changes)
        assert (len(changes), sum(b == 255 for a, b in changes)) == [
            (187, 160),
            (27, 0),
        ][i]
        stages.append(painted)
    assert initial.count(255) == 559211 and after.count(255) == 559371
    assert stages[1] == after and stages[-1] == final
    return stages


def room(path, inputs, key):
    words, shots, edits = inputs
    c, _ = open_client(path, key)
    if path:
        r = RecorderRoom(path, 78901, first=77)
        observe_writes(r)
        for m in (c, r):
            math_bind(m, True)
        co, ro = c.manager("obstacle_manager"), r.manager("obstacle_manager")
        cl, rl = c.manager("life_manager"), r.manager("life_manager")
    else:
        r = OriginalRoom(78901, first=77)
        co, ro = c.registry[11][3] + 24, r.managers[12]
        cl, rl = c.registry[10][3] + 24, r.managers[11]
    used = placement_sequence(r, path, lambda who, axis, index: words[index + 1])
    center = radius_word(r, path, words[0])
    rp = vectors(r, path, room=True, sizes=range(1, 20002))
    cp = vectors(c, path, sizes=range(1, 20002))
    taps = Changes(c, co, path, collect_incoming=False)
    calls, skipped = watch(c, path)
    pair, ids = subscriber_maps(c)[0]
    labels = {50: "L", 51: "O", 3: "T"}
    order = "".join(labels[i] for i in ids if i in labels)
    assert pair == (key + 4, 45678) and order == ORDERS[key]
    assert taps.order == order.replace("L", "")
    holes = 1 + (order.index("O") < order.index("T"))
    deaths = 1 + (order.index("L") < order.index("T"))
    upbuf = downbuf = b""
    wire, states = [], []
    for t in range(1, 1939):
        assert c.writes.keys() <= {FD}
        upbuf += c.writes.get(FD, b"")
        up = b"" if 1156 <= t < 1161 or 1542 <= t < 1546 else upbuf
        upbuf = upbuf[len(up) :]
        accept = [(8, V4)] if t == 1 else []
        if path:
            r.attempts.clear()
            r.step_wire(t, accept, {8: up})
        else:
            r.step(t, accept=accept, receive=[(8, up)] if up else ())
        if t == 2:
            setup(r, path, "level_12")
        assert r.writes.keys() <= {8}
        sent = r.writes.get(8, b"")
        assert [(fd, len(e)) for fd, e in r.attempts] == [(8, 72)] * len(frames(sent))
        downbuf += sent
        if t == 1155:
            down = split(downbuf)
        elif t == 1156 or 1161 <= t < 1163 or 1546 <= t < 1548:
            down = b""
        else:
            down = downbuf
        downbuf = downbuf[len(down) :]
        taps.frames.clear()
        row = c.step_wire(down, None) if path else c.step(data=down)
        assert "".join(taps.frames) == taps.order
        assert row["connected"] and row["id"] == OWNER and row["tick"] == max(2, t)
        assert not any(c.bufs.values()) and not any(r.bufs.values())
        wire.append((up, sent, down))
        if not states or row["game"] != states[-1][1]:
            states.append((t, row["game"]))
        for m, obs, life, begin, kill in [
            (r, ro, rl, 1161, 1546),
            (c, co, cl, 1163, 1548),
        ]:
            assert list(pending(m, obs)) == ([1326] if begin <= t < 1326 else [])
            expected = (
                {92: 1, 93: int(t < 1727)} if t > 1 else {},
                {93: 1727} if t >= 1727 else {},
                {1727: [93]} if kill <= t < 1727 else {},
            )
            assert state(m, life) == expected, (t, m is r)
        if t == 1325:
            initial = bitmap(r, ro)
            assert initial == taps.mask()
        if t == 1326:
            after = bitmap(r, ro)
        enter(c, path, t + 1, row, shots, edits)
        assert len(c.saved) == len(c.counts) == int(t == 1938)
    assert not (upbuf or downbuf or c.writes)
    assert states == [
        (1, 1),
        (2, 2),
        (1155, 3),
        (1157, 4),
        (1163, 5),
        (1386, 2),
        (1541, 4),
        (1548, 5),
        (1938, 6),
    ]
    assert len(center) == 1 and used == [(92, 0), (92, 1), (93, 0), (93, 1)] * 3
    assert rp == cp and [len(p) for p in rp] == [3154 * 16, 8170 * 16]
    assert [(t, s) for t, s, pc in calls] == [(1727, 93)] * deaths
    assert len({pc for t, s, pc in calls}) == deaths
    if not path:
        assert [pc for t, s, pc in calls] == [0x4540AF, 0x3E443A][:deaths]
        assert skipped == ([(1727, 93)] if deaths == 1 else [])
    assert c.counts == [88 + holes + deaths]
    check_wire(wire)
    grids = check_grids(path, taps, holes, initial, after, taps.mask())
    assert bitmap(r, ro) == after
    print(order, "holes", holes, "deaths", deaths, "lines", c.counts[0], flush=True)
    return Outcome(c.saved[0], rp, wire, grids, holes, deaths)


def suffix(rows, ref, mapping, holes, deaths):
    assert len(rows) == 88 + holes + deaths and len(ref) == 112
    assert "FunctionFire" in json.loads(rows[62])["event"]
    assert "FunctionFire" in json.loads(ref[82])["event"]
    # The retained line for each singleton must still have the same absolute tick.
    tail = ref[81:]
    assert tail[9] == tail[10] and b'"DestroyObstacle"' in tail[9]
    assert tail[27] == tail[28] and b'"LifeInfo"' in tail[27]
    assert len(tail) == 31 and sum(map(len, tail)) == 3264
    wanted = [
        row
        for i, row in enumerate(tail)
        if not ((i == 10 and holes == 1) or (i == 28 and deaths == 1))
    ]
    assert remap(rows[61:], mapping, 17 + deaths) == wanted


def opening(rows, ref, mapping):
    def values(data):
        events = []
        for row in data:
            event = json.loads(row)["event"]
            if "PosInfo" in event or "AddObstacle" in event:
                part, tick = row.rsplit(b',"tick":', 1)
                assert tick == str(json.loads(row)["tick"]).encode() + b"}\n"
                events.append(part)
        assert len(events) == 9
        return events

    actual = values(rows[:61])
    assert actual[0] == values(ref[:81])[0]
    for i, data in enumerate(actual[1:]):
        who = 92 + i % 2
        tag = b'"entity_id":' + str(who).encode() + b","
        assert data.count(tag) == 1
        actual[i + 1] = data.replace(
            tag, b'"entity_id":' + str(mapping[who]).encode() + b","
        )
    assert actual == values(ref[:81])


def reject_changes(rows, ref, mapping):
    assert b'"FunctionActive"' in rows[61 + 6]
    for i in (6, 10, 28):
        broken = list(rows)
        line = broken[61 + i]
        head, stamp = line.rsplit(b',"tick":', 1)
        changed = head + b',"tick":' + str(int(stamp[:-2]) + 1).encode() + b"}\n"
        assert changed != line
        broken[61 + i] = changed
        try:
            suffix(broken, ref, mapping, 2, 2)
        except AssertionError:
            continue
        raise AssertionError("accepted a shifted event")


def playback(path, packed, ids, run, seek):
    shooter, target = ids
    rows = gzip.decompress(packed).splitlines()
    circle = [
        shape(e["DestroyObstacle"])
        for line in rows
        if "DestroyObstacle" in (e := json.loads(line)["event"])
    ]
    assert circle == [circle[0]] * run.holes
    clocks = (
        len(rows),
        [1163, 1335, 1548, 1887, 1938],
        [15 if len(rows) == 112 else 2, 1386, 1938],
    )

    def label(value):
        return ["hole", *unpack("<QQQ", shape(value))]

    seen = set()

    def terrain(m, clock):
        if clock in (1163, 1326, 1327, 1335, 1548, 1887, 1938):
            seen.add(clock)
            assert client_grid(m, path) == run.grids[-1 if clock > 1326 else 0], clock

    logs, applied = play_pair(
        path,
        packed,
        shooter,
        target,
        clocks,
        run.vectors,
        seek,
        hole=label,
        observe=terrain,
    )
    assert len(logs) == (11 if seek else 780)
    assert seen == set(clocks[1]) | (set() if seek else {1326, 1327})
    holes = [(1163 if seek else 1326, ["hole", *unpack("<QQQ", circle[0])])]
    if run.holes == 2:
        holes.append((1326, holes[0][1]))
    deaths = [(1548 if seek else 1727, ["life", target, False])]
    if run.deaths == 2:
        deaths.append((1727, deaths[0][1]))
    assert applied == holes + deaths and logs[-1]["death"] == {target: deaths[-1][0]}
    return logs


def trial(path, frozen, mapping, inputs):
    ref = gzip.decompress(frozen).splitlines(keepends=True)
    runs, logs = {}, {}
    primary = None
    saves = {}
    for key in (75, 40, 5, 15, 2, 4):
        gc.collect()
        run = room(path, inputs, key)
        rows = gzip.decompress(run.saved).splitlines(keepends=True)
        opening(rows, ref, mapping)
        suffix(rows, ref, mapping, run.holes, run.deaths)
        if key == 75:
            primary = run
            reject_changes(rows, ref, mapping)
        assert run.vectors == primary.vectors
        # These three seeds also permute the two complete requests at join.
        for t, (actual, base) in enumerate(zip(run.wire, primary.wire, strict=True), 1):
            if t == 2 and key in (15, 2, 4):
                up, sent, received = base
                assert frames(up) == [
                    {"TickRequest": {}},
                    {"NewPlayerRequest": {"connection_id": OWNER}},
                ]
                first = 2 + int.from_bytes(up[:2], "big")
                assert actual == (up[first:] + up[:first], sent, received)
            else:
                assert actual == base, (key, t)
        assert run.grids == primary.grids[: run.holes + 1]
        runs[key] = run
        outcome = run.holes, run.deaths
        if outcome in saves:
            assert run.saved == saves[outcome]
            continue
        saves[outcome] = run.saved
        for seek in (True, False):
            gc.collect()
            logs[key, seek] = playback(path, run.saved, (92, 93), run, seek)
    assert {(r.holes, r.deaths) for r in runs.values()} == {
        (1, 1),
        (1, 2),
        (2, 1),
        (2, 2),
    }
    for seek in (True, False):
        gc.collect()
        logs["original", seek] = playback(
            path, frozen, (mapping[92], mapping[93]), primary, seek
        )
    return runs, logs


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    opt = p.parse_args()
    if not __debug__:
        p.error("requires assertions")
    assert all(cpu == 62 for cpu in player_elf_machines(opt.player).values())
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    data = choose(opt.snapshot)
    ref = trial(None, *data)
    for path in opt.player:
        gc.collect()
        assert trial(path, *data) == ref
    print(
        "PASS",
        1 + len(opt.player),
        "libraries, each 6 rooms, 4 different recordings, 10 playbacks, 3 altered suffixes rejected",
    )


if __name__ == "__main__":
    main()
