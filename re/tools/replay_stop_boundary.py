"""Observe interrupted recording in the supplied Linux guest.

The game server is driven by scripted requests from the existing two-room tests.
The actual client receives the second peer's downlink with a two-tick offset.
Transport, the command, the old phase, UI, and filesystem are host inputs.
"""

import argparse
from collections import Counter
from hashlib import sha256
import gc
import json
from pathlib import Path
from struct import pack
import zlib

from unicorn.x86_const import UC_X86_REG_RBX as BX

from exit_play_oracle import SCREENS
from game_client_oracle import HIGH
from life_delivery_matrix import connect, state
from linux_oracle import SHA256
from player_machine import DI, DX, IP, SI, SP
from replay_hole_delivery import pending
from replay_queue_trace import OUT as TRACE
from replay_window_edges import windows, read, require_snapshot, X, S
from replay_window_pair import requests as early
from result_authority import frames
from room_recorder_pair import FD, GZIP, OriginalRoom, V4, V6, files, requests
from server_connection_oracle import frame

CIRCLE = bytes.fromhex("e54938bb8a81eebfba490c022b872a40000000000000e03f")
DEAD = {"LifeInfo": {"entity_id": 95, "alive": False}}
LOST = {"GameStateInfo": {"game_state": "Disconnected"}}
REMOVE = frame("ConnectionRemoved", connection_id=90, reason="test")
SYNC = {"GameStateInfo": {"game_state": S}}
EXEC = {"GameStateInfo": {"game_state": X}}
END = {"GameStateInfo": {"game_state": "EndingGame"}}


def unpack(blob):
    z = zlib.decompressobj(wbits=31)
    plain = z.decompress(blob)
    assert z.eof and not z.unused_data and plain.endswith(b"\n")
    return plain


def census(d, joined):
    """Treat the last visible tick as a row field, never the time of exit."""
    require_snapshot(d)
    paths = sorted(p for p in d.iterdir() if p.name.isdigit())
    assert len(paths) == 401
    raw = joined.read_bytes()
    assert sha256(raw).hexdigest() == json.loads(TRACE.read_bytes())["joined_sha256"]
    index = {(k, j): (o, t, a) for k, j, o, t, a in map(json.loads, raw.splitlines())}
    assert len(index) == 1080
    shapes, classes, missing = Counter(), Counter(), Counter()
    gaps = []
    total = n = size = levels = seen = 0
    for path in paths:
        ev = list(read(path))
        spans = list(windows(ev))
        total += len(spans)
        if not spans:
            continue
        _, start, end, closed = spans[-1]
        tail = ev[end:]
        if any(k == "GameStateInfo" for _, k, _ in tail):
            continue
        assert ev[end - 1][2]["game_state"] == (X if closed else S)
        assert [k for _, k, _ in ev[start:end]].count("FunctionPoints") == 1
        assert all(k == "LifeInfo" and not value["alive"] for _, k, value in tail)
        assert not any(
            k == "GameStateInfo" and b["game_state"] in ("EndingGame", "Disconnected")
            for _, k, b in ev
        )
        shapes[closed, len(tail)] += 1
        levels += any(
            k == "GameNameInfo" and any(str(v).startswith("Level ") for v in b.values())
            for _, k, b in ev
        )
        data = unpack(path.read_bytes())
        assert len(data.splitlines()) == len(ev)
        n += len(ev)
        size += len(data)
        key = path.name, len(spans) - 1
        if not closed:
            assert key not in index
            continue
        origin, last, entries = index[key]
        assert origin + last == ev[-1][0]
        visible, absent = [], []
        for (kind, sid), due, times, extra, *_ in entries:
            if times:
                assert kind == "life" and times[0] == due
                visible.extend((origin + t, sid) for t in times)
                seen += 1
            else:
                assert kind == "hole" or (kind == "life" and extra is None)
                assert due > last
                missing[kind] += 1
                absent.append(due - last)
        assert visible == [(t, v["entity_id"]) for t, _, v in tail]
        classes[bool(visible), bool(absent)] += 1
        if absent:
            gaps.append(min(absent))
    assert shapes == {(True, 0): 13, (True, 1): 2, (True, 2): 3, (False, 0): 1}
    assert (total, n, size, levels) == (1089, 4787, 418907, 17)
    assert classes == {
        (False, True): 11,
        (True, True): 2,
        (True, False): 3,
        (False, False): 2,
    }
    assert seen == 7 and missing == {"life": 15, "hole": 7}
    assert sorted(gaps) == [
        23,
        87,
        96,
        123,
        133,
        136,
        156,
        166,
        168,
        174,
        178,
        216,
        257,
    ]
    print("frozen", total, dict(shapes), n, size, levels)
    print("schedules", dict(classes), seen, dict(missing), sorted(gaps))


def downstream(hole):
    m = OriginalRoom(78901)
    script = dict(early("early")) if hole else requests(False)
    stream = []
    for t in range(1, 84 if hole else 259):
        packets = {FD[c]: data for c, data in script.get(t, {}).items()}
        accepted = [(8, V4), (9, V6)] if t == 1 else []
        row = m.step(t, accept=accepted, receive=list(packets.items()))
        assert (
            row["connections"] == [[89, 8], [90, 9]]
            and not row["closed"]
            and not any(m.bufs.values())
        )
        stream.append(m.writes.get(9, b""))
    assert [i for i, b in enumerate(stream, 1) if b] == (
        [1, 2, 4, 5, 6, 83] if hole else [1, 2, 3, 4, 5, 6, 144, 258]
    )
    key = "QueueDestroyObstacle" if hole else "LifeQueuedDeath"
    [msg] = [e[key] for e in frames(stream[5]) if key in e]
    assert msg["tick"] == (83 if hole else 144)
    if hole:
        assert "DestroyObstacle" in frames(stream[-1])[0]
    else:
        assert frames(stream[143]) == [DEAD] and frames(stream[-1])[-1] == END
    return stream


def finish(m, rec, mode, previous, button, queued):
    # Move the live client into a backend with no local services or replay.
    r, b = m.alloc(0x1710), m.alloc(24 + 608)
    m.wr(r, bytes(0x1710))
    m.wr(b, pack("<3Q", 1, 1, 0) + bytes(608))
    m.wq(r + 0x1668, b)
    m.wq(r + 0xB0, HIGH)
    m.wq(r + 0xC8, HIGH)
    m.wr(r + 0x1704, bytes([mode, previous]))
    m.wq(b + 24, 2)
    m.wq(b + 0x78, 4)
    m.wq(b + 0x128, HIGH + 1)
    m.wq(b + 0x1E0, 0xFFFFFFFF)
    m.wr(b + 0x1F8, m.rd(m.client, 72))
    m.wr(m.client, bytes(72))
    in_game = mode in (1, 2)
    count = m.rq(rec + 16)
    assert count > 0
    order = []
    before = queued()

    def hear(u, pc):
        assert m.rq(b + 16) == 2**64 - 1 and before == queued()
        order.append(pc)
        if pc == 0x3D5740:
            assert m.rq(u.reg_read(SP)) == (0x3B3F9B if button else 0x3A70A6)
            assert (
                u.reg_read(DI) == rec
                and m.rq(rec - 8) == 2**64 - 1
                and m.rq(rec - 24) == 2
            )
            assert m.rq(rec + 16) == count
        else:
            assert m.rq(rec - 8) == 0 and m.rq(rec - 24) == 1
            assert m.rq(rec + 16) == (count if pc == 0x5164B0 or not in_game else 0)
            assert u.reg_read(DI) == b + 0x1F8

    def show(u):
        assert m.rd(u.reg_read(SI), u.reg_read(DX)).decode() == SCREENS[mode]
        return 0

    for pc in (0x5164B0, 0x3D5740, 0x516370, 0x5215A0):
        assert pc not in m.hook_funcs
        m.trace(pc, hear)
    for pc, f in [(0x514EA0, lambda _: 0), (0x515500, lambda _: 0), (0x3AF850, show)]:
        assert pc not in m.hook_funcs
        m.hook(pc, f)
    if button:
        cmd = m.alloc(9)
        m.wr(cmd, b"exit_play")
        m.invoke_sparse(0x3B0830, r, cmd, 9)
    else:
        m.uc.reg_write(BX, r)
        stack = (m.alloc(0x20000) + 0x18000) & -16
        m.wq(stack + 0xA8, r)
        m.trace(0x3A73D2, lambda u, _: u.reg_write(IP, 0xDEADBEEF))
        m.invoke_sparse(0x3A6B74, stack=stack)
    assert m.rq(b + 16) == m.rq(b + 0x1F8) == 0
    assert order == ([0x5164B0, 0x3D5740] if in_game else []) + [0x516370, 0x5215A0], (
        order
    )
    return count


def verify_cut(hole, now, life, digs):
    """Compare the state immediately before saving, including a late confirmation."""
    live, stamp, queue = life
    if hole:
        assert live == {92: 1, 93: 1, 95: 1, 96: 1} and not stamp and not queue
        assert digs == ({83: [CIRCLE]} if 8 <= now < 83 else {})
    else:
        assert not digs and live == {93: 1, 95: int(now < 144)}
        assert stamp == ({} if now < 144 else {95: 144 if now < 146 else 146})
        assert queue == ({144: [95]} if 8 <= now < 144 else {})


def guest(stream, hole, cut, action="exit", key=77, mode=2, fail=False):
    gc.collect()
    m, rec, life = connect(None, key)
    saved, counts = files(m, None, rec)
    if fail:
        op = m.hook_funcs[0x3EAFF0]

        def cannot_open(u):
            out = op(u)
            m.wr(out, bytes(24))
            return out

        m.hook_funcs[0x3EAFF0] = cannot_open
    terr = m.registry[11][3] + 24

    def queues():
        return state(m, life)[2], pending(m, terr)

    for t, data in enumerate(stream[:cut], 1):
        row = m.step(data=data)
        assert row["connected"] and row["id"] == 90
        assert [next(iter(e)) for e in row["remote"]] == [
            next(iter(e)) for e in frames(data)
        ]
        assert row["tick"] == t + 2
        assert m.rq(rec - 8) == 0 and not m.bufs[42]
        assert not saved or (not hole and t == 258)
    if action == "auto":
        assert (
            cut == 258 and row["game"] == 6 and len(saved) == 1 and m.rq(rec + 16) == 0
        )
        (n,) = counts
    else:
        old = row["game"]
        assert not saved and not counts and old == (4 if cut == 5 else 5)
        if action in ("eof", "removed"):
            row = m.step(data=None if action == "eof" else REMOVE)
            assert row["game"] == 7 and not saved and not counts
            assert row["reason"] == (None if action == "eof" else "test")
            assert [e for e in row["events"] if e == LOST] == [LOST]
        verify_cut(hole, row["tick"], state(m, life), pending(m, terr))
        n = finish(m, rec, mode, old, action == "exit", queues)
        assert counts == ([n] if mode in (1, 2) else [])
    assert len(saved) == int(mode in (1, 2) and not fail)
    if not saved:
        print("not written", hole, cut, action, mode, fail, n)
        return None
    (payload,) = saved
    lines = [json.loads(b) for b in unpack(payload).splitlines()]
    assert len(lines) == n
    observed = [r["event"] for r in lines]
    assert SYNC in observed and not any(
        "LifeQueuedDeath" in e or "QueueDestroyObstacle" in e for e in observed
    )
    print(
        "HOLE" if hole else "LIFE",
        cut,
        action,
        key,
        mode,
        n,
        len(payload),
        sha256(payload).hexdigest()[:12],
        [(r["tick"], next(iter(r["event"]))) for r in lines[-3:]],
    )
    return payload, lines


def projections(due):
    # Client tick = number of delivered room frames + 2, plus one more for EOF.
    return [
        *((cut, 77, False) for cut in (5, 6, due - 3, due - 2, due)),
        (6, 77, True),
        (due - 3, 77, True),
        (due - 3, 2, True),
    ]


def verify_projection(rows, hole, due):
    """Compare the entire suffix, including order, duplicate times and file bytes."""
    sync, early, last, local, confirmed, eof, boundary, reverse = rows
    assert early == last
    base = early[1]
    assert sync[1] == base[: len(sync[1])] and sync[1][-1] == {"tick": 7, "event": SYNC}
    assert base[-1] == {"tick": 8, "event": EXEC}
    assert (len(sync[1]), len(base), len(early[0])) == (
        (105, 108, 1700) if hole else (99, 105, 1748)
    )
    assert len(local[1]) == len(base) + 1
    item = local[1][-1]["event"]
    if hole:
        assert item["DestroyObstacle"]["radius"] == 0.5
    else:
        assert item == DEAD
    first = {"tick": due, "event": item}
    assert local[1] == base + [first]
    assert confirmed[1] == local[1] + [{"tick": due + 2, "event": item}]
    assert eof[1] == base + [{"tick": 9, "event": LOST}]
    lost = {"tick": due, "event": LOST}
    assert boundary[1] == base + [lost, first]
    assert reverse[1][-2:] == [first, lost] and len(reverse[1]) == len(base) + 2


def verify(rows, hole, due):
    verify_projection(rows[:8], hole, due)
    assert rows[1] == rows[9] and rows[5] == rows[8]
    assert rows[10:12] == [None, None]
    if not hole:
        confirmed = rows[4]
        (auto,) = rows[12:]
        assert auto[1][:-2] == confirmed[1]
        assert auto[1][-1] == {"tick": 260, "event": END}
        assert sha256(auto[0]).hexdigest() == GZIP[False][0]


def rejects(rows, hole, due):
    def reject(fn, *args):
        try:
            fn(*args)
        except AssertionError:
            return
        raise AssertionError("missed mutation")

    data = rows[1][0]
    reject(unpack, data[:-1])
    reject(unpack, data + data)
    for i in (1, 3, 4, 5, 6, 7):
        clone = rows.copy()
        blob, lines = clone[i]
        clone[i] = blob, lines[:-1]
        reject(verify, clone, hole, due)


def trial():
    cases = 0
    for hole in (False, True):
        stream = downstream(hole)
        due = 83 if hole else 144
        rows = [
            guest(stream, hole, cut, "eof" if eof else "exit", key)
            for cut, key, eof in projections(due)
        ]
        rows.append(guest(stream, hole, 6, "removed"))
        rows.append(guest(stream, hole, 6, mode=1))
        rows.append(guest(stream, hole, 6, mode=4))
        rows.append(guest(stream, hole, 6, fail=True))
        if not hole:
            rows.append(guest(stream, hole, 258, "auto"))
        verify(rows, hole, due)
        rejects(rows, hole, due)
        cases += len(rows)
    print("PASS", cases, "guest recordings, 16 mutations rejected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--joined", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    print("Linux", SHA256)
    census(args.snapshot, args.joined)
    trial()


if __name__ == "__main__":
    main()
