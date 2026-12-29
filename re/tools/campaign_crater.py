"""Linux level_2: normal shots, drilled terrain, target kill, save, replay.

Drive independent Linux rooms and clients. As in campaign_roundtrip, inject timing,
transport boundaries, input text, level selection, entropy and file storage.
Use actual client and room events, including both acknowledgments and victory.
"""

import argparse
from collections import Counter
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path
from typing import NamedTuple
from math import dist
from struct import iter_unpack, pack, unpack
from campaign_clipping import RX, TX, Watch, compare, d64, uncut
from unicorn.x86_const import UC_X86_REG_XMM0 as XMM0, UC_X86_REG_XMM1 as XMM1
from eval_oracle import linux_math_symbol

from unicorn import UC_HOOK_CODE

from campaign_contacts import vectors
from campaign_open_oracle import OWNER
from legacy_room import WRITE
from room_recorder_pair import RecorderRoom
from campaign_readback import CampaignPlayback, T, schedule
from campaign_roundtrip import DEAD, client_state, events, setup, requests, submit
from campaign_transport import FD, open_client
from life_delivery_matrix import state
from linux_oracle import REF_DIR, SHA256, emu
from player_machine import player_elf_machines
from prefire_life import watch
from replay_hole_delivery import Changes, collision_site, pending, queries, shape
from replay_window_playback import Reader
from result_authority import frames
from result_authority_player import OriginalRoom, subscriber_maps
from room_cycle_oracle import digest, RoomSnapshot
from server_connection_oracle import Server, V4

ORDERS = {40: "TLO", 75: "OLT", 5: "OTL", 15: "LTO", 4: "TOL", 2: "LOT"}


class Drill(NamedTuple):
    due: int
    sent: bytes
    received: bytes


class Course(NamedTuple):
    shots: dict
    points: tuple
    drills: tuple
    death: int
    checkpoints: tuple
    transfers: tuple
    base_rows: int

    def drilling(self):
        return zip(list(self.shots)[:-1], self.drills, strict=True)

    @property
    def end(self):
        return self.checkpoints[-1]


FIRST = bytes.fromhex("6092a40881f713c0249c8586cf660ec0000000000000e03f")
STRAIGHT, CURVE = "0.33139*x", "0.025*x^2+0.396*x"
SINGLE = Course(
    {2: STRAIGHT, 173: CURVE},
    (1478, 5462),
    (Drill(113, FIRST, FIRST),),
    365,
    (4, 122, 175, 426, 477),
    ((16, 556), (93, 5369)),
    81,
)
TRIPLE = Course(
    {2: STRAIGHT, 173: STRAIGHT, 346: STRAIGHT, 521: CURVE},
    (1478, 1535, 1592, 5462),
    (
        *SINGLE.drills,
        Drill(
            286,
            bytes.fromhex("3f0db9b6c8f811c0aad818ce50140dc0000000000000e03f"),
            bytes.fromhex("3f0db9b6c8f811c0abd818ce50140dc0000000000000e03f"),
        ),
        Drill(
            461,
            bytes.fromhex("3c109bc920f40fc03215ac15d2c10bc0000000000000e03f"),
            bytes.fromhex("3d109bc920f40fc03215ac15d2c10bc0000000000000e03f"),
        ),
    ),
    713,
    (4, 122, 175, 295, 348, 470, 523, 774, 825),
    ((28, 950), (129, 7783)),
    107,
)
GRIDS = ["61a076305884f06a", "3d0a7a0003552eff", "08d2c7f53a8ab057"]


class Round(NamedTuple):
    wire: list
    vectors: list
    blob: bytes
    grids: list
    masks: list
    circles: list
    holes: int
    deaths: int
    connection: list
    maps: tuple
    dispatch: list
    room: list
    full: list

    @property
    def lines(self):
        return gzip.decompress(self.blob).splitlines(keepends=True)


def observe_writes(room):
    """Install once on a built RecorderRoom. Clear attempts before each room step."""
    assert not hasattr(room, "attempts")
    room.attempts = []
    pc = room.pick(WRITE)

    def capture(u, address, *_):
        Server.attempt(room, u, address)

    room.uc.hook_add(UC_HOOK_CODE, capture, begin=pc, end=pc)
    room.uc.ctl_flush_tb()


def bind_pow(m):
    """The second shot uses x^2. Use the same versioned host symbol as the original."""
    native = linux_math_symbol(m.libm, "pow", 2)
    host = m.host

    def dispatch(u, name):
        if name != "pow":
            return host(u, name)
        args = [
            unpack("<d", pack("<Q", u.reg_read(reg) & ((1 << 64) - 1)))[0]
            for reg in (XMM0, XMM1)
        ]
        u.reg_write(XMM0, unpack("<Q", pack("<d", native(*args)))[0])

    m.host = dispatch


def client_grid(m, path):
    obstacle = m.manager("obstacle_manager") if path else m.registry[11][3] + 24
    return RoomSnapshot.grid(m, m.rq(obstacle + 24))


def points(m, path, room=False):
    sizes = (1478, 1535, 1591, 1592, 5462)
    return vectors(m, path, room=room, sizes=sizes)


def collision(m, path, obs, paths):
    xy = m.alloc(16)
    site = collision_site(m, path)
    hits = []
    for vec in paths:
        m.wr(xy, vec[-16:])
        hits.append(m.invoke(site, obs, xy) & 255)
    return hits


def verify_grid(path, r, c, trace, copies, grids, masks, ro, co, plan):
    scheduled = [(h.due, h.received) for h in plan.drills]
    assert trace.scheduled == scheduled
    assert trace.acks == [
        (t, circle, {t: [circle]} if copies == 1 else {}) for t, circle in scheduled
    ]
    if not path:
        assert trace.suppressed == (list(range(len(scheduled))) if copies == 1 else [])
    assert [(t, src, raw) for t, src, raw, *_ in trace.paints] == [
        (t, src, circle) for t, circle in scheduled for src in "OT"[:copies]
    ]
    for i in range(len(scheduled)):
        group = trace.paints[i * copies : (i + 1) * copies]
        assert group[0][-2] == masks[i] and group[-1][-1] == masks[i + 1]
        if copies == 2:
            assert group[0][-1] == group[1][-2]
    terrain, cleared = grids[:2]
    assert digest(terrain) == GRIDS[0] and digest(cleared) == GRIDS[1]
    assert (
        trace.paints[0][3:] == (terrain, cleared) and digest(masks[1]) == GRIDS[copies]
    )
    if copies == 2:
        delta = Counter(
            (x, y) for x, y in zip(cleared, masks[1], strict=True) if x != y
        )
        assert delta == {
            (46, 84): 4,
            (58, 103): 4,
            (94, 153): 4,
            (142, 205): 4,
            (179, 232): 4,
            (204, 244): 4,
            (242, 254): 4,
        }
    for i, (rm, cm) in enumerate(zip(grids, masks, strict=True)):
        diff = sum(a != b for a, b in zip(rm, cm, strict=True))
        assert diff == ((0, 28, 46, 64)[i] if copies == 2 else 0)
        assert rm.translate(SOLID) == cm.translate(SOLID)
    if plan == SINGLE:
        left = queries(r, path, ro, scheduled, cleared)
        right = queries(c, path, co, scheduled, masks[-1])
        assert left == right and Counter(left.values()) == {0: 30, 1: 29}
        assert all(
            left[i] == 1
            for i, (a, b) in enumerate(zip(cleared, masks[-1], strict=True))
            if a != b
        )


# Only 255 is open. Still ask the guest at each actual endpoint.
SOLID = bytes([1] * 255 + [0])


def changes(plan):
    # Tick-local frame number, event, field, byte offset, emitted and decoded bits.
    target = (0x400779A374AA4678, 0x400779A374AA4677)
    first = (0xC00D1450CE18D8AA, 0xC00D1450CE18D8AB)
    last = (TX, RX)
    initial = [(i, "PosInfo", "pos_y", 16, *target) for i in (24, 34)]
    expected = {
        2: (50, initial),
        list(plan.shots)[-1] + 2: (5, [(2, "EffectInfo", "pos_y", 16, *target)]),
    }
    if plan == TRIPLE:
        for t, due, field, offset, pair in [
            (175, 286, "pos_y", 16, first),
            (348, 461, "pos_x", 8, last),
        ]:
            expected[t] = (
                4,
                [
                    (1, "QueueDestroyObstacle", field, offset, *pair),
                    (3, "EffectInfo", field, offset, *pair),
                ],
            )
            expected[due] = (1, [(1, "DestroyObstacle", field, offset, *pair)])
        expected[347] = (6, [(5, "FunctionPoints", "end_x", 24, *last)])
    return expected


DECIMAL_CHANGES = {tuple(p.shots): changes(p) for p in (SINGLE, TRIPLE)}


def verify_remote(t, room, raw_in, data, remote, plan=SINGLE):
    # Compare the in-memory payloads as well as the decimal on the wire.
    count, expected = DECIMAL_CHANGES[tuple(plan.shots)].get(t, (len(remote), []))
    assert len(remote) == count
    differences = []
    batch = zip(room.attempts, raw_in, frames(data), remote, strict=True)
    for i, ((fd, tx), rx, sent, got) in enumerate(batch, 1):
        assert fd == 8 and len(tx) == len(rx) == 72
        assert (
            json.loads(room.serialize(tx))
            if hasattr(room, "serialize")
            else room.wire(tx)
        ) == sent
        if sent == got:
            continue
        assert len(differences) < len(expected), (t, i, sent, got)
        index, kind, field, offset, a, b = expected[len(differences)]
        assert i == index and isinstance(sent, dict) and list(sent) == [kind]
        payload = sent[kind]
        if kind == "PosInfo":
            assert payload["entity_id"] == 93
        elif kind == "EffectInfo":
            assert payload["effect_id"] == 96 + list(plan.shots)[1:].index(t - 2)
        elif kind == "FunctionPoints":
            assert payload["owner_id"] == 92
        assert got == {kind: {**payload, field: d64(b)}}
        assert tx[offset : offset + 8] == pack("<Q", a) == pack("<d", payload[field])
        assert rx[offset : offset + 8] == pack("<Q", b)
        differences.append(i)
    assert differences == [x[0] for x in expected], (t, differences)


def verify_points(plan, wire, room, received, full, tap):
    starts = list(plan.shots)
    assert tuple(len(vec) // 16 for vec in room) == plan.points
    assert all(vec == full[0] for vec in full[:-1]) and len(full[0]) == 4905 * 16
    assert full[-1] == room[-1]
    for i, (t, r, c, raw) in enumerate(zip(starts, room, received, full, strict=True)):
        down = wire[t][1]  # request sent on t, received on t+1
        [fields] = [e["FunctionPoints"] for e in frames(down) if "FunctionPoints" in e]
        assert pack("<dd", fields["start_x"], fields["start_y"]) == r[:16]
        assert pack("<d", fields["end_x"]) == r[-16:-8]
        assert raw.startswith(r)
        if i < len(plan.drills):
            assert r[-16:] == plan.drills[i].sent[:16]
        end = fields["end_x"]
        if t + 1 == 347:
            assert down.count(b'"end_x":-3.9942031622358893}') == 1
            end = d64(tap.bound if tap else RX)
            if tap:
                tap.check(raw, c)
            assert c == (r if end >= fields["end_x"] else r[:-16])
        else:
            assert r == c
        kept = b"".join(
            pack("<dd", x, y)
            for x, y in iter_unpack("<dd", raw)
            if fields["start_x"] <= x <= end
        )
        assert kept == c, (t, len(kept) // 16, len(c) // 16)
    if plan == SINGLE:
        assert [digest(v) for v in room] == ["2409979438a81005", "0e949bb6e9896510"]
    for a, b in zip(room[:-2], room[1:-1], strict=True):
        assert (
            b.startswith(a)
            and 0.5 < dist(unpack("<dd", a[-16:]), unpack("<dd", b[-16:])) < 1
        )


def game(key, path=None, plan=SINGLE, moves=0):
    assert not moves or (plan == TRIPLE and not path and key == 75)
    shots, death = plan.shots, plan.death
    due = [d.due for d in plan.drills]
    start_kill = list(shots)[-1] + 2
    order = ORDERS[key]
    holes = 1 + (order.index("O") < order.index("T"))
    deaths = 1 + (order.index("L") < order.index("T"))
    c, trace = open_client(path, key)
    if path:
        r = RecorderRoom(path, 78901, first=77)
        observe_writes(r)
        bind_pow(r)
        bind_pow(c)
        co, ro = c.manager("obstacle_manager"), r.manager("obstacle_manager")
        cl, rl = c.manager("life_manager"), r.manager("life_manager")
    else:
        r = OriginalRoom(78901, first=77)
        co, ro = c.registry[11][3] + 24, r.managers[12]
        cl, rl = c.registry[10][3] + 24, r.managers[11]
    taps = Changes(c, co, path, collect_incoming=False)
    calls, skipped = watch(c, path)
    rp, cp = points(r, path, True), points(c, path)
    full = uncut(c, path)
    tap = Watch(c, moves) if plan == TRIPLE and not path else None
    maps = subscriber_maps(r), subscriber_maps(c)
    assert maps[0][0] == ((84, 78901), [2, 65, 64, 68, 51])
    pair, ids = maps[1][0]
    labels = {50: "L", 51: "O", 3: "T"}
    assert (
        pair == (key + 4, 45678)
        and "".join(labels[i] for i in ids if i in labels) == order
    )
    sync = {"TickRequest": {}}
    joins = [sync, {"NewPlayerRequest": {"connection_id": OWNER}}]
    uplink = {
        1: [{"NewConnectionRequest": {"major_version": "2.0", "minor_version": "60"}}],
        2: joins[::-1] if key in (15, 2, 4) else joins,
        **{t: [sync] for t in range(61, plan.end + 1, 60)},
        **{t + 1: requests(text) for t, text in shots.items()},
        **{t + 2: [{"FunctionsCalculated": {}}] for t in shots},
    }
    grids, masks = [], []
    wire, notices, dispatch = [], [], []
    for t in range(1, plan.end + 1):
        assert c.writes.keys() <= {FD}
        up = c.writes.get(FD, b"")
        assert frames(up) == uplink.get(t, [])
        accept = [(8, V4)] if t == 1 else []
        if path:
            r.attempts.clear()
            r.step_wire(t, accept, {8: up})
        else:
            r.step(t, accept=accept, receive=[(8, up)] if up else ())
        if t == 2:
            setup(r, path, "level_2")
        assert r.writes.keys() <= {8}
        down = r.writes.get(8, b"")
        wire.append((up, down))
        taps.frames.clear()
        if tap:
            tap.t = t
        row = c.step_wire(down, None) if path else c.step(data=down)
        assert "".join(taps.frames) == taps.order
        assert not any(c.bufs.values()) and not any(r.bufs.values())
        assert row["connected"] and row["id"] == OWNER
        verify_remote(t, r, c.incoming if path else c.remote, down, row["remote"], plan)
        assert row["tick"] == (2 if t == 1 else t)
        if t in shots:
            assert row["game"] == 2 and not c.writes
            submit(c, path, shots[t])
            assert events(c, path) == row["events"] + requests(shots[t])
            assert frames(c.writes[FD]) == requests(shots[t])
        dispatch.append(
            (events(r, path), events(c, path), client_state(c, row), c.rq(c.rec + 16))
        )
        notices.extend(
            (t, e) for e in row["events"] if "DestroyObstacle" in e or e == DEAD
        )
        assert len(c.saved) == len(c.counts) == int(t == plan.end)
        armed = [
            drill for start, drill in plan.drilling() if start + 2 <= t < drill.due
        ]
        assert pending(r, ro) == {h.due: [h.sent] for h in armed}
        assert pending(c, co) == {h.due: [h.received] for h in armed}
        alive = {92: 1, 93: int(t < death)} if t > 1 else {}
        life = (
            alive,
            {93: death} if t >= death else {},
            {death: [93]} if start_kill <= t < death else {},
        )
        assert state(r, rl) == state(c, cl) == life
        if t in (2, *due):
            grids.append(RoomSnapshot.grid(r, r.rq(ro + 24)))
            masks.append(client_grid(c, path))
        if t in due or t + 1 in due:
            index = due.index(t if t in due else t + 1)
            hits = collision(r, path, ro, rp)
            assert (
                hits == collision(c, path, co, rp) == [0] * index + [int(t not in due)]
            )
        if t in shots or t == plan.end or t + 1 in due:
            assert grids[-1] == RoomSnapshot.grid(r, r.rq(ro + 24))
            assert masks[-1] == client_grid(c, path)
    assert not c.writes and not c.rq(c.rec + 16)
    assert r.rd(r.gsm + 287, 1) == bytes([0]) and c.rd(c.gsm + 288, 1) == bytes([6])
    verify_points(plan, wire, rp, cp, full, tap)
    verify_grid(path, r, c, taps, holes, grids, masks, ro, co, plan)
    assert [(t, entity) for t, entity, _ in calls] == [(death, 93)] * deaths
    assert len({pc for _, _, pc in calls}) == deaths
    if not path:
        assert calls == [(death, 93, pc) for pc in [0x4540AF, 0x3E443A][:deaths]]
        assert skipped == ([(death, 93)] if deaths == 1 else [])
    down = [(i, e) for i, (_, buf) in enumerate(wire, 1) for e in frames(buf)]
    assert [
        (t, d["tick"], shape(d))
        for t, e in down
        if (d := e.get("QueueDestroyObstacle"))
    ] == [(start + 2, h.due, h.sent) for start, h in plan.drilling()]
    assert [
        (t, shape(e["DestroyObstacle"])) for t, e in down if "DestroyObstacle" in e
    ] == [(h.due, h.sent) for h in plan.drills]
    assert [(t, e["LifeQueuedDeath"]) for t, e in down if "LifeQueuedDeath" in e] == [
        (start_kill, {"entity_id": 93, "tick": death})
    ]
    assert [
        (t, e["FunctionActive"]["active_tick"])
        for t, e in down
        if "FunctionActive" in e
    ] == [(t + 2, t + 62) for t in shots]
    assert [t for t, e in down if e == DEAD] == [death]
    [blob] = c.saved
    lines = gzip.decompress(blob).splitlines()
    rows = [json.loads(b) for b in lines]
    assert c.counts == [len(rows)] == [plan.base_rows + len(due) * holes + deaths]
    assert not any(
        "QueueDestroyObstacle" in z["event"] or "LifeQueuedDeath" in z["event"]
        for z in rows
    )
    assert [
        (z["tick"], z["event"])
        for z in rows
        if "DestroyObstacle" in z["event"] or z["event"] == DEAD
    ] == notices
    assert [
        (t, shape(e["DestroyObstacle"])) for t, e in notices if "DestroyObstacle" in e
    ] == [entry for entry in taps.scheduled for _ in range(holes)]
    assert [t for t, e in notices if e == DEAD] == [death] * deaths
    assert [
        (z["tick"], pack("<d", p["end_x"]))
        for z in rows
        if (p := z["event"].get("FunctionPoints"))
    ] == [(t + 1, v[-16:-8]) for t, v in zip(shots, cp, strict=True)]
    assert rows[-1] == {
        "tick": plan.end,
        "event": {"GameStateInfo": {"game_state": "EndingGame"}},
    }
    transfers = tuple(
        (sum(len(frames(b)) for b in side), sum(map(len, side)))
        for side in zip(*wire, strict=True)
    )
    assert transfers == plan.transfers, transfers
    totals = [n for _, n in transfers]
    if plan == TRIPLE and key == 75:
        assert len(blob) == (1320 if moves > 0 else 1323)
        if not moves:
            assert (
                sha256(blob).hexdigest()
                == "ac6a1d65f24681d2a96da73becc1547a4e0218617ba1ce84044374afab4d50e1"
            )
    print(
        "room",
        key,
        order,
        holes,
        deaths,
        *totals,
        len(lines),
        len(blob),
        sha256(blob).hexdigest(),
        flush=True,
    )
    return Round(
        wire,
        cp,
        blob,
        grids,
        masks,
        taps.scheduled,
        holes,
        deaths,
        trace,
        maps,
        dispatch,
        rp,
        full,
    )


def replay(game, seek, path=None, plan=SINGLE):
    blob, holes, deaths = game.blob, game.holes, game.deaths
    run = CampaignPlayback(path)
    if path:
        bind_pow(run.m)
    run.shots, run.opening_clocks, run.decoded = len(plan.shots), [], []
    for line in game.lines:
        entry = json.loads(line)
        event = entry["event"]
        if "DestroyObstacle" in event:
            label = ["hole", *unpack("<QQQ", shape(event["DestroyObstacle"]))]
        elif event == DEAD:
            label = ["life", 93, False]
        else:
            label = ["other"]
        run.decoded.append((entry["tick"], label))
    actual = points(run.m, path)
    raw = uncut(run.m, path)
    checkpoints = list(plan.checkpoints)
    run.load_expected(
        Reader(path),
        blob,
        plan.base_rows + len(plan.drills) * holes + deaths,
        checkpoints,
        [*plan.shots, plan.end],
    )
    run.observe()
    due = [h.due for h in plan.drills]
    samples = set(
        checkpoints + due + [d + 1 for d in due] + [plan.death, plan.death + 1]
    )
    for op, _, clock in schedule(checkpoints, seek):
        if op != "open":
            delta = clock - run.logs[-1]["clock"] if not seek else 0
            run.step(op, delta * (T + 1))
        if clock in samples:
            assert (
                client_grid(run.m, path) == game.masks[sum(t < clock for t in due)]
            ), clock
    assert game.vectors == actual
    assert game.full == raw
    expected = []
    for start, h in plan.drilling():
        label = ["hole", *unpack("<QQQ", h.received)]
        expected.append((start + 2 if seek else h.due, label))
        if holes == 2:
            expected.append((h.due, label))
    label = ["life", 93, False]
    expected.append((list(plan.shots)[-1] + 2 if seek else plan.death, label))
    if deaths == 2:
        expected.append((plan.death, label))
    assert run.applied == expected
    stamps = [t for t, _ in expected]
    assert [z["winner"] for z in run.logs] == [None] * (len(run.logs) - 2) + [0, 0]
    assert run.logs[-1]["death"] == {93: stamps[-1]}
    assert len(run.logs) == (2 * len(checkpoints) + 1 if seek else plan.end + 1)
    print("seek" if seek else "linear", len(run.logs), stamps, flush=True)
    return run.logs, run.applied


def trial(path, reference=None, plan=SINGLE):
    baseline = None
    runs, playback = {}, {}
    for key in ORDERS:
        current = game(key, path, plan)
        gc.collect()
        runs[key] = current
        if reference is not None:
            for name in Round._fields:
                assert getattr(current, name) == getattr(reference[0][key], name), (
                    key,
                    name,
                )
        if baseline is None:
            baseline = current
        else:
            assert baseline.room == current.room and baseline.grids == current.grids
            assert baseline.full == current.full and baseline.vectors == current.vectors
            for t, ((old_up, old_down), (up, down)) in enumerate(
                zip(baseline.wire, current.wire, strict=True), 1
            ):
                assert old_down == down, (key, t)
                if t == 2 and key in (15, 2, 4):
                    n = int.from_bytes(old_up[:2], "big") + 2
                    assert up == old_up[n:] + old_up[:n]
                else:
                    assert up == old_up, (key, t)
        counts = current.holes, current.deaths
        if counts in playback:
            assert playback[counts][0] == current.blob
            continue
        playback[counts] = [current.blob]
        for seek in (False, True):
            playback[counts].append(replay(current, seek, path, plan))
            if reference is not None:
                assert playback[counts][-1] == reference[1][counts][1 + int(seek)], (
                    key,
                    seek,
                )
            gc.collect()
    assert len(playback) == len({g.blob for g in runs.values()}) == 4
    print("PASS 6 callback orders, 4 distinct saves, 8 playback sessions")
    return runs, playback


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    parser.add_argument(
        "--overlap",
        action="store_true",
        help="Drill three overlapping holes, then hit the target.",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    assert set(player_elf_machines(args.player).values()) == {62}
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux", SHA256)
    plan = TRIPLE if args.overlap else SINGLE
    reference = trial(None, plan=plan)
    if args.overlap:
        natural = reference[0][75]
        saved = []
        for moves in (1, 2, -1, -2):
            gc.collect()
            current = game(75, None, TRIPLE, moves)
            compare(natural, current, moves)
            saved.append(current.blob)
        assert saved[0] == saved[1] and saved[2] == saved[3] == natural.blob
        print("PASS 4 original end_x controls")
    for path in args.player:
        trial(path, reference, plan)
        gc.collect()


if __name__ == "__main__":
    main()
