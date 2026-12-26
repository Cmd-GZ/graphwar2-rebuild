"""Run both Linux offline clients through nested roster changes, overlapping deaths and restarts.

Use the 22-manager client registry, with #7's server role enabled, fixed hash
keys from a shared TLS slot, replacement libc and a manually supplied clock.
Only the roster, phase changes, death scheduling and Tick inputs are driven.
This is a queue-order control, not evidence of natural network timing.
"""

import argparse
import gc
import struct
from pathlib import Path

from linux_oracle import LinuxOracle
from player_machine import DI, SI
from turn_lifetime_oracle import EmptyClient, PlayerRoom, fn, words
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

calls = {
    "start": (0x46F690, "start_game"),
    "count": (0x476320, "set_player_num_soldiers"),
    "add": (0x474A10, "add_soldier_to_player"),
    "remove": (0x476830, "remove_soldier_from_player"),
    "target": (0x46F310, "add_target"),
    "reset": (0x470B70, "set_all_alive"),
    "phase": (0x4780C0, "set_state"),
}
watch = (1, 4, 5, 7, 8, 9, 10, 11, 13, 14, 15, 16, 17)


def exercise(m, order):
    vm = isinstance(m, PlayerRoom)
    if vm:
        for i, name in (
            (4, "player_manager"),
            (5, "soldier_manager"),
            (9, "target_manager"),
            (16, "graphics_manager"),
        ):
            m.managers[i] = m.manager(name)
    g = m.gsm
    mgr = m.managers
    m.wr(g + 284, b"\1")
    m.step(30, words(1))
    for owner, team in [(47, 0), (48, 1)]:
        m.step(13, words(owner, owner + 100))
        m.step(24, words(owner, team))
        for tag, text in [(51, "bot_3" if owner == 47 else "plain"), (53, "face"), (55, "hat")]:
            m.step(tag, m.string(text) + words(owner))
    q = fn(m, 0x3D3530, "EventQueue", "add_event")
    life = mgr[11]
    queue_death = fn(m, 0x453DE0, "LifeManager", "set_queued_death")
    live = m.rq(life + 16) + 24
    teams = m.rq(mgr[10] + 24) + 24
    addresses = {k: fn(m, pc, "GameStateManager", name) for k, (pc, name) in calls.items()}

    def buckets(table, stride=8):
        return LinuxOracle.buckets(m, table, stride)

    def table(t):
        return [[m.u32(b), m.rd(b + 4, 1)[0]] for b in buckets(t)]

    def soldiers():
        return [[m.u32(b), m.u32(b + 4)] for b in buckets(mgr[5] + 24)]

    def pending():
        return [
            [m.u32(b), [m.u32(m.rq(b + 16) + i * 4) for i in range(m.rq(b + 24))]]
            for b in buckets(life + 24, 32)
        ]

    def state():
        return dict(
            owners=soldiers(),
            targets=[m.u32(b) for b in buckets(mgr[9] + 24, 4)],
            teams=table(teams),
            alive=table(live),
            dead=[[m.u32(b), m.u32(b + 4)] for b in buckets(live + 48)],
            pending=pending(),
            removed=[m.u32(m.rq(g + 152) + i * 4) for i in range(m.rq(g + 160))],
            cursor=m.u32(m.ident),
            effects=table(mgr[17] + 24),
            styles=[[m.u32(b) for b in buckets(mgr[16] + 24 + j * 48, 32)] for j in range(3)],
        )

    base = {i: m.rq(mgr[i] - 24) for i in watch}

    def handles():
        return [[i, n] for i in watch if (n := m.rq(mgr[i] - 24) - base[i])]

    def borrowed():
        return [[i, n] for i in watch if (n := struct.unpack("<q", m.rd(mgr[i] - 8, 8))[0])]

    events = []
    changes = []
    rows = []

    def change(u, kind, p, size, v, label):
        old = struct.unpack("<q", m.rd(p, size))[0]
        if old != v:
            changes.append([*label, v])

    def observe(u, pc, n, _):
        p = u.reg_read(SI)
        t = m.rq(p) - (1 << 63)
        assert u.reg_read(DI) == m.queue + 24 and m.rq(m.queue + 16) == 2**64 - 1
        key = (
            m.u32(p + (32 if t in (51, 53, 55) else 8))
            if t in (14, 15, 23, 24, 25, 27, 28, 51, 53, 55, 56)
            else None
        )
        val = m.rd(p + 12, 1)[0] if t in (24, 27, 56) else m.u32(p + 12) if t in (15, 28) else None
        events.append(
            dict(
                tag=t,
                key=key,
                val=val,
                rc=handles(),
                borrow=borrowed(),
                locks=[m.u32(teams - 8), m.u32(live - 8)],
                at=state(),
            )
        )
        changes.append(["push", t])

    m.uc.hook_add(UC_HOOK_CODE, observe, begin=q, end=q)
    for i in watch:
        for offset, label in [(24, "rc"), (8, "borrow")]:
            p = mgr[i] - offset
            m.uc.hook_add(UC_HOOK_MEM_WRITE, change, user_data=(label, i), begin=p, end=p)
    m.uc.ctl_flush_tb()

    def point(label, stream=None):
        rows.append(
            dict(label=label, events=events[:], changes=changes[:], after=state(), stream=stream)
        )
        events.clear()
        changes.clear()

    def invoke(label, *args):
        assert not handles() and not borrowed()
        m.wr(g - 8, b"\xff" * 8)
        m.invoke(addresses[label], g, *args)
        m.wr(g - 8, bytes(8))
        assert not handles() and not borrowed()
        point(label + str(args))

    def drain():
        m.step()
        point("drain", [b.decode() for b in m.history[-1]])

    def deaths(t, *ids):
        for sid in ids:
            m.wr(life - 8, b"\xff" * 8)
            m.invoke(queue_death, life, sid, t)
            m.wr(life - 8, bytes(8))
        point("deaths" + str((t, ids)))

    def tick(t):
        p = m.alloc(72)
        m.wr(p, struct.pack("<QI60x", 1 << 63, t))
        m.wr(m.tick + 64, words(t))
        m.wr(m.queue + 16, bytes([255]) * 8)
        m.invoke(q, m.queue + 24, p)
        m.wr(m.queue + 16, bytes(8))
        point("tick" + str(t))

    invoke("count", 47, 3)
    invoke("add", 48)
    invoke("target", 1)
    drain()
    invoke("start")
    drain()
    owned = [i for i, owner in soldiers() if owner == 47]
    a, b, c = owned
    deaths(8, c, a, c, 74)
    deaths(9, c, b, c, 73, 74)
    drain()
    tick(8)
    drain()
    invoke("phase", 1)
    drain()
    if order == "tick-first":
        tick(9)
    invoke("count", 47, 1)
    if order == "remove-first":
        tick(9)
    invoke("add", 48)
    drain()
    invoke("start")
    drain()
    tick(9)
    drain()
    tick(9)
    drain()
    invoke("reset")
    drain()
    assert [e["tag"] for e in rows[0]["events"]] == [15, 24, 51, 53, 55, 56] * 3
    assert [e["key"] for e in rows[10]["events"] if e["tag"] == 27] == [c, a, c, 74]
    rem = next(r for r in rows if r["label"] == "count(47, 1)")
    assert [(e["tag"], e["key"], e["at"]["removed"]) for e in rem["events"]] == [
        (14, c, [c]),
        (14, c, [c, c]),
    ]
    assert all(e["rc"] == [[5, 2]] and e["borrow"] == [[7, -1]] for e in rem["events"])
    restarts = [i for i, r in enumerate(rows) if r["label"] == "start()"]
    assert len(restarts) == 2
    restart = rows[restarts[-1]]
    assert restart["after"]["dead"] == []
    assert restart["after"]["pending"] == ([[9, [b, 73, 74]]] if order == "reset-first" else [])
    for i in restarts:
        es = rows[i]["events"]
        assert [e["tag"] for e in es[:7]] == [5, 6, 27, 27, 27, 27, 27]
        assert [e["key"] for e in es[2:7]] == [key for key, _ in es[0]["at"]["owners"]] + [74]
        assert es[6]["rc"] == [[5, 1], [9, 1], [11, 1]] and es[6]["borrow"] == [
            [7, -1],
            [9, 1],
            [11, -1],
        ]
        assert sum(e["tag"] == 27 for e in rows[i + 1]["events"]) == 5
    deaths9 = []
    for r in rows[11:]:
        for e in r["events"]:
            if e["tag"] != 27:
                continue
            assert (
                e["locks"] == [0, int(r is rows[restarts[-1] + 1])]
                and dict(e["at"]["alive"])[e["key"]] == e["val"]
            )
            if not e["val"]:
                assert dict(e["at"]["dead"])[e["key"]] == 9 and e["at"]["pending"] == []
                deaths9.append(e["key"])
    assert deaths9 == ([c, b, c, 73, 74] if order == "tick-first" else [b, 73, 74])
    assert sum(len(r["events"]) for r in rows) == sum(len(r["stream"] or []) for r in rows)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path, required=True)
    player = parser.parse_args().player
    if not __debug__:
        parser.error("run without -O")
    for order in ["reset-first", "tick-first", "remove-first"]:
        sides = []
        for label in ["orig", "player"]:
            m = EmptyClient(77) if label == "orig" else PlayerRoom(player, 77)
            data = exercise(m, order)
            sides.append(data)
            del m
            gc.collect()
        a, b = sides
        assert len(a) == len(b)
        for j, (x, y) in enumerate(zip(a, b, strict=True)):
            assert x == y, (order, j, x["label"], [k for k in x if x[k] != y[k]])
        steps, pushes = len(a), sum(len(x["events"]) for x in a)
        assert (steps, pushes) == {
            "reset-first": (24, 195),
            "tick-first": (25, 198),
            "remove-first": (25, 196),
        }[order]
        print(order, "steps", steps, "pushes", pushes)


if __name__ == "__main__":
    main()
