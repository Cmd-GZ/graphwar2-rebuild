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
from struct import pack, unpack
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
from replay_hole_delivery import Changes, pending, queries, shape
from replay_window_playback import Reader
from result_authority import frames
from result_authority_player import OriginalRoom, subscriber_maps
from room_cycle_oracle import digest, RoomSnapshot
from server_connection_oracle import Server, V4

ORDERS = {40: "TLO", 75: "OLT", 5: "OTL", 15: "LTO", 4: "TOL", 2: "LOT"}
SHOTS = {2: "0.33139*x", 173: "0.025*x^2+0.396*x"}
HOLE = bytes.fromhex("6092a40881f713c0249c8586cf660ec0000000000000e03f")
POINTS = [(1478, "2409979438a81005"), (5462, "0e949bb6e9896510")]
GRIDS = ["61a076305884f06a", "3d0a7a0003552eff", "08d2c7f53a8ab057"]


class Round(NamedTuple):
    wire: list
    vectors: list
    blob: bytes
    terrain: bytes
    mask: bytes
    holes: int
    deaths: int
    connection: list
    maps: tuple
    dispatch: list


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
    return vectors(m, path, room=room, sizes=tuple(n for n, _ in POINTS))


def verify_grid(path, r, c, trace, copies, terrain, cleared, ro, co):
    assert trace.scheduled == [(113, HOLE)]
    assert trace.acks == [(113, HOLE, {113: [HOLE]} if copies == 1 else {})]
    if not path:
        assert trace.suppressed == ([0] if copies == 1 else [])
    assert [(t, src, raw) for t, src, raw, *_ in trace.paints] == [
        (113, src, HOLE) for src in "OT"[:copies]
    ]
    assert trace.paints[0][3:] == (terrain, cleared)
    last = trace.paints[-1][-1]
    assert client_grid(c, path) == last and digest(last) == GRIDS[copies]
    if copies == 2:
        assert trace.paints[1][-2] == cleared
        delta = Counter((x, y) for x, y in zip(cleared, last, strict=True) if x != y)
        assert delta == {
            (46, 84): 4,
            (58, 103): 4,
            (94, 153): 4,
            (142, 205): 4,
            (179, 232): 4,
            (204, 244): 4,
            (242, 254): 4,
        }
    left = queries(r, path, ro, trace.scheduled, cleared)
    right = queries(c, path, co, trace.scheduled, last)
    assert left == right and Counter(left.values()) == {0: 30, 1: 29}
    assert all(
        left[i] == 1
        for i, (a, b) in enumerate(zip(cleared, last, strict=True))
        if a != b
    )
    return last


def verify_remote(t, room, raw_in, data, remote):
    # 1-based frame indices within each room tick. Compare the in-memory
    # payloads as well as the decimal value between the two guests.
    if t in (2, 175):
        assert len(remote) == (50 if t == 2 else 5)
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
        assert isinstance(sent, dict) and len(sent) == 1
        [(kind, payload)] = sent.items()
        assert isinstance(payload, dict)
        assert (t, kind, payload.get("entity_id", payload.get("effect_id"))) in (
            (2, "PosInfo", 93),
            (175, "EffectInfo", 96),
        )
        assert payload["pos_y"] == 2.9343937983001602 and got == {
            kind: {**payload, "pos_y": 2.93439379830016}
        }
        assert (
            tx[16:24].hex() == "7846aa74a3790740"
            and rx[16:24].hex() == "7746aa74a3790740"
        )
        differences.append(i)
    assert differences == {2: [24, 34], 175: [2]}.get(t, []), (t, differences)


def game(key, path=None):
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
        **{t: [sync] for t in range(61, 478, 60)},
        **{t + 1: requests(text) for t, text in SHOTS.items()},
        **{t + 2: [{"FunctionsCalculated": {}}] for t in SHOTS},
    }
    wire, notices, dispatch = [], [], []
    for t in range(1, 478):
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
        row = c.step_wire(down, None) if path else c.step(data=down)
        assert "".join(taps.frames) == taps.order
        assert not any(c.bufs.values()) and not any(r.bufs.values())
        assert row["connected"] and row["id"] == OWNER
        verify_remote(t, r, c.incoming if path else c.remote, down, row["remote"])
        assert row["tick"] == (2 if t == 1 else t)
        if t in SHOTS:
            assert row["game"] == 2 and not c.writes
            submit(c, path, SHOTS[t])
            assert events(c, path) == row["events"] + requests(SHOTS[t])
            assert frames(c.writes[FD]) == requests(SHOTS[t])
        dispatch.append(
            (events(r, path), events(c, path), client_state(c, row), c.rq(c.rec + 16))
        )
        notices.extend(
            (t, e) for e in row["events"] if "DestroyObstacle" in e or e == DEAD
        )
        assert len(c.saved) == len(c.counts) == int(t == 477)
        waiting = {113: [HOLE]} if 4 <= t < 113 else {}
        assert pending(r, ro) == pending(c, co) == waiting
        alive = {92: 1, 93: int(t < 365)} if t > 1 else {}
        life = (
            alive,
            {93: 365} if t >= 365 else {},
            {365: [93]} if 175 <= t < 365 else {},
        )
        assert state(r, rl) == state(c, cl) == life
        if t in (2, 112, 113, 173, 477):
            mask = RoomSnapshot.grid(r, r.rq(ro + 24))
            if t == 2:
                terrain = mask
            if t == 113:
                cleared = mask
            assert digest(mask) == GRIDS[int(t >= 113)]
            assert mask == (terrain if t < 113 else cleared)
            assert client_grid(c, path) == (terrain if t < 113 else taps.paints[-1][-1])
    assert not c.writes
    assert not c.rq(c.rec + 16)
    assert r.rd(r.gsm + 287, 1) == b"\0" and c.rd(c.gsm + 288, 1) == b"\6"
    assert rp == cp and [(len(b) // 16, digest(b)) for b in rp] == POINTS
    final = verify_grid(path, r, c, taps, holes, terrain, cleared, ro, co)
    assert [(t, entity) for t, entity, _ in calls] == [(365, 93)] * deaths
    assert len({pc for _, _, pc in calls}) == deaths
    if not path:
        assert calls == [(365, 93, pc) for pc in [0x4540AF, 0x3E443A][:deaths]]
        assert skipped == ([(365, 93)] if deaths == 1 else [])
    down = [(i, e) for i, (_, buf) in enumerate(wire, 1) for e in frames(buf)]
    assert [
        (t, d["tick"], shape(d))
        for t, e in down
        if (d := e.get("QueueDestroyObstacle"))
    ] == [(4, 113, HOLE)]
    assert [(t, d) for t, e in down if (d := e.get("LifeQueuedDeath"))] == [
        (175, {"entity_id": 93, "tick": 365})
    ]
    assert [
        (t, e["FunctionActive"]["active_tick"])
        for t, e in down
        if "FunctionActive" in e
    ] == [(4, 64), (175, 235)]
    [(at, dig)] = [(t, e) for t, e in down if "DestroyObstacle" in e]
    assert (
        at == 113
        and shape(dig["DestroyObstacle"]) == HOLE
        and [t for t, e in down if e == DEAD] == [365]
    )
    assert notices == [(113, dig)] * holes + [(365, DEAD)] * deaths
    [blob] = c.saved
    lines = gzip.decompress(blob).splitlines()
    rows = [json.loads(b) for b in lines]
    assert c.counts == [len(rows)] == [81 + holes + deaths]
    assert not any(
        "QueueDestroyObstacle" in z["event"] or "LifeQueuedDeath" in z["event"]
        for z in rows
    )
    assert [
        (z["tick"], z["event"])
        for z in rows
        if "DestroyObstacle" in z["event"] or z["event"] == DEAD
    ] == notices
    assert rows[-1] == {
        "tick": 477,
        "event": {"GameStateInfo": {"game_state": "EndingGame"}},
    }
    assert [
        sum(len(frames(buf)) for buf in side) for side in zip(*wire, strict=True)
    ] == [16, 93]
    totals = [sum(map(len, parts)) for parts in zip(*wire, strict=True)]
    assert totals == [556, 5369]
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
    return Round(wire, rp, blob, terrain, final, holes, deaths, trace, maps, dispatch)


def replay(game, seek, path=None):
    blob, holes, deaths = game.blob, game.holes, game.deaths
    run = CampaignPlayback(path)
    if path:
        bind_pow(run.m)
    run.shots, run.opening_clocks, run.decoded = 2, [], []
    hole = ["hole", *unpack("<QQQ", HOLE)]
    death = ["life", 93, False]
    for line in gzip.decompress(blob).splitlines():
        entry = json.loads(line)
        event = entry["event"]
        label = (
            hole
            if "DestroyObstacle" in event
            else death
            if event == DEAD
            else ["other"]
        )
        run.decoded.append((entry["tick"], label))
    actual = points(run.m, path)
    checkpoints = [4, 122, 175, 426, 477]
    run.load_expected(
        Reader(path), blob, 81 + holes + deaths, checkpoints, [2, 173, 477]
    )
    run.observe()
    for op, _, clock in schedule(checkpoints, seek):
        if op != "open":
            delta = clock - run.logs[-1]["clock"] if not seek else 0
            run.step(op, delta * (T + 1))
        if clock in (4, 113, 114, 122, 175, 365, 366, 426, 477):
            assert client_grid(run.m, path) == (
                game.terrain if clock <= 113 else game.mask
            )
    assert game.vectors == actual
    stamps = (
        [4 if seek else 113]
        + [113] * (holes - 1)
        + [175 if seek else 365]
        + [365] * (deaths - 1)
    )
    assert run.applied == list(
        zip(stamps, [hole] * holes + [death] * deaths, strict=True)
    )
    assert [z["winner"] for z in run.logs] == [None] * (len(run.logs) - 2) + [0, 0]
    assert run.logs[-1]["death"] == {93: stamps[-1]}
    assert len(run.logs) == (11 if seek else 478)
    print("seek" if seek else "linear", len(run.logs), stamps, flush=True)
    return run.logs, run.applied


def trial(path, reference=None):
    baseline = None
    runs, playback = {}, {}
    for key in ORDERS:
        current = game(key, path)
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
            assert baseline.vectors == current.vectors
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
            playback[counts].append(replay(current, seek, path))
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
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    assert set(player_elf_machines(args.player).values()) == {62}
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux", SHA256)
    reference = trial(None)
    for path in args.player:
        trial(path, reference)
        gc.collect()


if __name__ == "__main__":
    main()
