#!/usr/bin/env python3
"""Exercise duplicate life and obstacle deliveries in a continuous Linux client.

Select synthetic packets for recorded ordering patterns and boundary controls.
Compare the guest scheduler, state tables and gzip writes. Clock, hash entropy,
OS I/O and Godot files are scripted. No historical packet times are inferred.
"""

import argparse
import gc
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path

from unicorn import UC_HOOK_CODE

from function_fire_batches import install
from game_client_oracle import DI
from linux_oracle import LinuxOracle
from player_machine import player_elf_machines
from prefire_life import setup, watch
from result_authority import frames
from room_recorder_pair import RecorderPeer
from result_authority_player import OriginalPeer, subscriber_maps
from room_recorder_pair import files
from server_connection_oracle import frame

# Six permutations of life, obstacle and TCP within the Tick subscriber table.
ORDERS = {2: "LOT", 77: "TLO", 4: "TOL", 5: "OTL", 9: "OLT", 15: "LTO"}
IDS = dict(A=71, B=72, C=74)
CIRCLE = dict(pos_x=0.5, pos_y=0.5, radius=1.0)
END = frame("GameStateInfo", game_state="EndingGame")
START = frame("GameStateInfo", game_state="Setup")
GONE = frame("EntityRemoved", entity_id=71)


def ack(tag, alive=False):
    if tag == "O":
        return frame("DestroyObstacle", **CIRCLE)
    return frame("LifeInfo", entity_id=IDS[tag], alive=alive)


def book(tag, due):
    if tag == "O":
        return frame("QueueDestroyObstacle", tick=due, **CIRCLE)
    return frame("LifeQueuedDeath", entity_id=IDS[tag], tick=due)


def plans():
    # Confirm on the previous Tick, on the deadline or 1..33 ticks afterwards.
    a, b, c = map(ack, "ABC")
    t = 0  # The deadline is rebased by wire().
    q = book("A", t)
    for delay in range(-1, 34):
        yield f"offset {delay}", {-3: q, delay: a}

    # Relative times of all mixed four-event shapes found by the replay census.
    for tag, d, r in [
        ("AB", 10, 10),
        ("AB", 3, 6),
        ("AB", 2, 14),
        ("AB", 8, 18),
        ("AB", 2, 3),
        ("AB", 3, 4),
        ("AB", 0, 1),
        ("AO", 13, 14),
        ("AO", 6, 19),
        ("AO", 6, 17),
        ("AO", 6, 6),
        ("AO", 7, 8),
        ("OA", 1, 3),
        ("OA", 2, 3),
        # Local A, followed by remote A and local B at the same tick.
        ("AB", 2, 2),
    ]:
        left, right = tag
        yield f"{tag} {d} {r}", {-3: book(left, t) + book(right, t + d), r: ack(left) + ack(right)}
    yield "triple", {-3: book("C", t) + book("B", t) + q, 0: a + b + c, 1: c + a}
    yield "all", {-3: q + book("O", t), 0: a + ack("O")}
    yield "repeated", {-3: q, 0: a + a, 1: a}
    yield "same", {-3: q + q, 0: a}
    yield "twice", {-3: q + book("A", t + 1), 0: a, 1: a}
    yield "alive", {-3: q, -1: ack("A", True), 1: a, 2: ack("A", True)}
    yield "remove early", {-3: q, -1: GONE + a}
    yield "remove due", {-3: q, 0: GONE + a}
    yield "remove later", {-3: q, -1: GONE, 0: a}
    yield "after", {-3: q, 0: a + END}
    yield "before", {-3: q, 0: END + a}
    yield "cut", {-3: q, -1: END, 1: a}
    yield "missed", {0: q + a, 1: a, 2: ack("A", True)}


def wire(blob, at):
    events = frames(blob)
    for event in events:
        ((tag, data),) = event.items()
        if "tick" in data:
            assert tag in {"LifeQueuedDeath", "QueueDestroyObstacle"}
            data["tick"] += at
    return b"".join(frame(tag, **row) for event in events for tag, row in event.items())


def schedules():
    t = 7
    for idx, (name, packets) in enumerate(plans()):
        if idx == 0:
            packets[-4] = setup([])
        else:
            packets[-4] = START + b"".join(ack(tag, True) for tag in IDS)
        if not any(END in data for data in packets.values()):
            packets[max(0, max(packets)) + 1] = END
        yield name, t, {k: wire(data, t) for k, data in packets.items()}
        t += max(packets) + 5


def project(t, events):
    for e in events:
        if "LifeInfo" in e and not e["LifeInfo"]["alive"]:
            serial = e["LifeInfo"]["entity_id"]
            yield t, next(k for k, sid in IDS.items() if sid == serial)
        elif "DestroyObstacle" in e:
            assert e["DestroyObstacle"] == CIRCLE
            yield t, "O"


def expected(name, order):
    # Projection times are relative to the first deadline.
    first = order.index("L") < order.index("T")
    if name.startswith("offset"):
        d = int(name.split()[1])
        return [(0, "A")] + ([(d, "A")] if d > 0 or (first and d == 0) else [])
    if " " in name and name[:2] in {"AB", "AO", "OA"}:
        labels, d, r = name.split()
        d, r = int(d), int(r)
        u, v = labels
        if r == d and order.index("T") < order.index("O" if v == "O" else "L"):
            return [(0, u), (r, u), (d, v)]
        return [(0, u), (d, v), (r, u), (r, v)]
    paired = "AA" if first else "A"
    cases = {
        "triple": ("CBAABC" if first else "CBA", "CA"),
        "all": (
            {"LOT": "AOAO", "TLO": "AO", "TOL": "OA", "OTL": "OOA", "OLT": "OAAO", "LTO": "AAO"}[
                order
            ],
        ),
        "repeated": ("AAA" if first else "A", "A"),
        "same": ("AAA" if first else "AA",),
        "twice": ("A", paired),
        "alive": ("A", "A"),
        "remove early": (),
        "remove due": (paired,),
        "remove later": ("A",),
        "after": (paired,),
        "before": (paired,),
        "cut": ("A", "A"),
        "missed": () if first else ("A", "A"),
    }
    return [(d, tag) for d, tags in enumerate(cases[name]) for tag in tags]


def state(m, life):
    buckets = LinuxOracle.buckets
    data = m.rq(life + 16) + 24
    assert m.rq(life - 8) == m.u32(data - 8) == 0
    alive = {m.u32(b): m.rd(b + 4, 1)[0] for b in buckets(m, data, 8)}
    stamp = {m.u32(b): m.u32(b + 4) for b in buckets(m, data + 48, 8)}
    pending = {}
    for b in buckets(m, life + 24, 32):
        assert m.rq(b + 24) <= 3
        pending[m.u32(b)] = [m.u32(m.rq(b + 16) + 4 * i) for i in range(m.rq(b + 24))]
    return alive, stamp, pending


def connect(path, seed):
    if path:
        m = RecorderPeer(path, seed)
        m.pc, m.remote_pc = m.next_tick, m.remote

        def observe(u, *_):
            m.incoming.append(m.rd(u.reg_read(DI), 72))

        m.uc.hook_add(UC_HOOK_CODE, observe, begin=m.remote, end=m.remote)
    else:
        m = OriginalPeer(seed)
        m.pc, m.remote_pc = 0x518240, 0x3E2830
        m.invoke = m.invoke_sparse
    rec, cb, _ = install(m, path)
    if not path:
        assert cb == 0x3D4FA0
    life, terrain = (
        (m.managers[11], m.managers[12])
        if path
        else (m.registry[10][3] + 24, m.registry[11][3] + 24)
    )
    owners = {life: (50, "L"), terrain: (51, "O"), m.conn: (3, "T")}
    (tick,) = [e for e in LinuxOracle.buckets(m, m.handler + 8, 56) if m.rq(e) == 0]
    ids = []
    for v in LinuxOracle.buckets(m, tick + 8, 24):
        p = m.rq(m.rq(v + 8)) + 24
        if p in owners:
            label, alias = owners[p]
            assert m.u32(v) == label
            ids.append(alias)
    assert "".join(ids) == ORDERS[seed]
    return m, rec, life


def run(path, seed):
    gc.collect()
    m, rec, life = connect(path, seed)
    saved, counts = files(m, path, rec)
    calls, suppressed = watch(m, path)
    order = ORDERS[seed]
    order_probe = []
    if not path:
        for pc, tag in [(0x454020, "L"), (0x3F1D30, "O"), (0x459F20, "T")]:
            assert pc not in m.hook_funcs
            m.trace(pc, lambda u, pc, name=tag: order_probe.append(name))
    m.uc.ctl_flush_tb()
    before = subscriber_maps(m)[0]
    assert before[0] == (seed + 4, 45678)
    snapshots, emitted, incoming = [], [], []
    wire_hash = sha256()
    scheduled = list(schedules())
    for idx, (name, t, plan) in enumerate(scheduled):
        events = []
        for d in range(-4, max(plan) + 1):
            data = plan.get(d, b"")
            wire_hash.update(len(data).to_bytes(4, "big") + data)
            order_probe.clear()
            row = m.step_wire(data, None) if path else m.step(data=data)
            assert row["tick"] == t + d and row["connected"] and row["id"] == 90
            assert row["remote"] == frames(data)
            assert path or "".join(order_probe) == order, (order, order_probe)
            assert m.rq(rec - 8) == 0
            incoming.extend(
                (t + d, v["LifeInfo"]["entity_id"])
                for v in row["remote"]
                if "LifeInfo" in v and not v["LifeInfo"]["alive"]
            )
            if (name == "alive" and d == -1) or (
                name == "missed" and d == 2 and order.index("L") < order.index("T")
            ):
                # These two live-flag controls hit the same pending-entity guard.
                assert frames(data) == frames(ack("A", True))
                assert not any("LifeInfo" in e for e in row["events"])
                incoming.append((t + d, 71))
            emitted.extend(project(t + d, row["events"]))
            events.extend(project(d, row["events"]))
            alive, stamp, pending = state(m, life)
            snapshots.append((alive, stamp, pending, m.rq(rec + 16)))
            if d == -4:
                assert not pending and not stamp and all(alive[k] == 1 for k in IDS.values())
            if name == "triple" and d == 1:
                assert stamp == {71: t + 1, 72: t, 74: t + 1}
            if name == "twice" and d == 0:
                assert pending == {t + 1: [71]} and stamp == {71: t}
            if name == "remove early" and d == -1:
                assert pending == {t: []} and 71 not in alive
            if name == "remove due" and d == 0:
                assert 71 not in alive and 71 not in stamp and not pending
            if name == "remove later" and d == 0:
                assert stamp == {71: t} and alive[71] == 0
            if name == "alive" and d == 2:
                assert not stamp and alive[71] == 1
            if name == "missed" and d == 2:
                assert alive[71] == 1 and not stamp
                assert pending == ({t: [71]} if order.index("L") < order.index("T") else {})
        want = expected(name, order)
        assert events == want, (order, name, events, want)
        assert len(saved) == idx + 1
        lines = [json.loads(r) for r in gzip.decompress(saved[idx]).splitlines()]
        assert len(lines) == counts[idx]
        assert lines[-1]["event"] == {"GameStateInfo": {"game_state": "EndingGame"}}
        assert not any(
            "LifeQueuedDeath" in r["event"] or "QueueDestroyObstacle" in r["event"] for r in lines
        )
        persisted = [e for row in lines for e in project(row["tick"] - t, [row["event"]])]
        if name == "cut":
            want = []
        if name == "before" or (name == "after" and order.index("T") < order.index("L")):
            want = want[:-1]
        assert persisted == want, (name, persisted, want)
        assert m.rq(rec + 16) == len(events) - len(want)
        if (
            not path
            and seed in (2, 77)
            and (name in ("offset 0", "offset 33") or not name.startswith("offset"))
        ):
            print(name, events, "recorded", persisted)
    assert len(scheduled) == len(saved) == 63 and before == subscriber_maps(m)[0]
    label = {v: k for k, v in IDS.items()}
    assert [(t, label[sid]) for t, sid, _ in calls] == [ev for ev in emitted if ev[1] != "O"]
    if not path:
        assert {pc for _, _, pc in calls} == {0x4540AF, 0x3E443A}
        remote = [(t, sid) for t, sid, pc in calls if pc == 0x3E443A]
        assert sorted(remote + suppressed) == sorted(incoming)
    # Identify the two return sites independently of the contested same-tick cases.
    # An early confirmation only leaves the timer call. A late one follows it.
    local = calls[0][2]
    (remote,) = [pc for t, _, pc in calls if t == scheduled[2][1] + 1]
    assert local != remote and {pc for _, _, pc in calls} == {local, remote}
    if not path:
        assert (local, remote) == (0x4540AF, 0x3E443A)
    origins = "".join("L" if pc == local else "T" for _, _, pc in calls)
    assert len(snapshots) == 1072
    print(
        order,
        len(snapshots),
        "ticks",
        origins.count("L"),
        "local",
        origins.count("T"),
        "remote",
        len(saved),
        "saves",
        sum(counts),
        "lines",
        sha256(b"".join(saved)).hexdigest(),
        "observed guards",
        "-" if path else len(suppressed),
    )
    return wire_hash.hexdigest(), snapshots, emitted, origins, saved


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--player", type=Path, action="append", required=True)
    args = p.parse_args()
    if not __debug__ or os.environ.get("LD_PRELOAD"):
        p.error("need assertions and unset LD_PRELOAD")
    assert set(player_elf_machines(args.player).values()) == {62}
    inputs, outputs = set(), set()
    for seed in ORDERS:
        ref = run(None, seed)
        inputs.add(ref[0])
        outputs.add(sha256(b"".join(ref[-1])).digest())
        for path in args.player:
            assert run(path, seed) == ref
    assert len(inputs) == 1 and len(outputs) == len(ORDERS) == 6
    print("PASS", len(ORDERS), "orders,", len(args.player), "players, input", inputs.pop())


if __name__ == "__main__":
    main()
