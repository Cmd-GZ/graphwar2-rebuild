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

from linux_oracle import LinuxOracle, emu
from player_machine import DI, IP, SI, SP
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
MASK = (1 << 64) - 1
EVENT_SIZE = 72


class QueueWrites:
    """Verify direct and inlined pushes against the live FIFO and each drain."""

    def __init__(self, m, add, record):
        self.m, self.record = m, record
        self.direct = self.slot = None
        self.batch = []
        self.inline = 0
        self.owners = {}
        if isinstance(m, PlayerRoom):
            heap, size = m.HEAP_BASE, m.HEAP_SIZE
            self.add = range(add, min(pc for pc, _ in m.symbols if pc > add))
        else:
            heap, size = emu.HEAP, emu.HEAP_SZ
            self.add = range(0x3D3530, 0x3D3630)
        assert self.add.start == add
        m.uc.hook_add(UC_HOOK_CODE, self.enter, begin=add, end=add)
        # Growth and wraparound both change the address of the next slot.
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=heap, end=heap + size - 1)

    def enter(self, u, pc, size, _):
        m = self.m
        assert self.direct is self.slot is None
        assert u.reg_read(DI) == m.queue + 24 and m.rq(m.queue + 16) == MASK
        event = u.reg_read(SI)
        self.direct = m.rd(event, EVENT_SIZE)
        self.record(event)

    def store(self, u, _, addr, size, val, __):
        m, q = self.m, self.m.queue
        in_slot = self.slot is not None and self.slot <= addr < self.slot + EVENT_SIZE
        if not in_slot and addr not in (q + 16, q + 48, q + 72, q + 80):
            return
        assert size == 8 and addr % 8 == 0 and addr not in (q + 72, q + 80)
        if addr == q + 16:
            if val == 0 and self.slot is not None:
                self.commit(u.reg_read(IP))
            assert self.direct is self.slot is None
            return
        assert m.rq(q + 16) == MASK and m.rd(q + 80, 1) == b"\0"
        pc = u.reg_read(IP)
        if addr == q + 48:
            cap, base, head, n = struct.unpack("<4Q", m.rd(q + 24, 32))
            assert self.slot is None and head < cap
            if val == n - 1:
                assert self.direct is None and n > 0
                return
            assert val == n + 1 <= cap
            self.slot = base + ((head + n) % cap) * EVENT_SIZE
            self.length, self.sp, self.sites, self.writes = val, u.reg_read(SP), {pc}, {}
        else:
            assert u.reg_read(SP) == self.sp and addr not in self.writes
            self.sites.add(pc)
            self.writes[addr] = val & MASK
        assert (pc in self.add) == (self.direct is not None), "unexpected add_event path"

    def commit(self, release):
        m, q = self.m, self.m.queue
        assert m.rq(q + 16) == MASK and self.slot is not None
        cap, base, head, n = struct.unpack("<4Q", m.rd(q + 24, 32))
        assert head < cap and n == self.length <= cap
        assert self.slot == base + ((head + n - 1) % cap) * EVENT_SIZE
        # A recycled slot can already contain the same tag or even the same ID.
        assert len(self.writes) == EVENT_SIZE // 8, "incomplete queue slot write"
        assert all(m.rq(p) == v for p, v in self.writes.items()), "queue slot readback"
        raw = m.rd(self.slot, EVENT_SIZE)
        if self.direct is not None:
            assert raw == self.direct, "add_event payload mismatch"
        else:
            assert isinstance(m, PlayerRoom) and self.sp == m.uc.reg_read(SP)
            tag = m.rq(self.slot) - (1 << 63)
            if release not in self.owners:
                start = max(pc for pc, _ in m.symbols if pc <= release)
                end = min(pc for pc, _ in m.symbols if pc > release)
                self.owners[release] = range(start, end), {
                    name for pc, name in m.symbols if pc == start
                }
            body, names = self.owners[release]
            allowed = {
                5: {"start_game"},
                6: {"start_game", "handle_new_connection_event"},
                14: {"remove_soldier_from_player"},
                29: {"send_game_name_info"},
                30: {"send_game_state_info"},
                58: {"set_turn_count"},
            }
            owner = "<gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager>::"
            methods = allowed.get(tag, set())
            if tag == 15:
                owner = "<gw2_rebuild::graphwar_soldier_manager::GraphwarSoldierManager>::"
                methods = {"add_soldier", "send_all_info_events"}
            expected = {owner + method for method in methods}
            assert names & expected and all(pc in body for pc in self.sites), (
                "inline owner", hex(release), tag, names,
            )
            self.inline += 1
            self.record(self.slot)
        self.batch.append(raw)
        self.direct = self.slot = None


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

    def observe(p):
        t = m.rq(p) - (1 << 63)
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

    fifo = QueueWrites(m, q, observe)
    for i in watch:
        for offset, label in [(24, "rc"), (8, "borrow")]:
            p = mgr[i] - offset
            m.uc.hook_add(UC_HOOK_MEM_WRITE, change, user_data=(label, i), begin=p, end=p)
    m.uc.ctl_flush_tb()

    def point(label, stream=None):
        assert fifo.direct is fifo.slot is None and m.rq(m.queue + 16) == 0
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
        assert fifo.batch == m.delivered, "FIFO delivery order or bytes differ"
        fifo.batch.clear()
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
        # This injected Tick releases the queue from Python, outside guest hooks.
        assert fifo.direct == m.rd(p, EVENT_SIZE)
        fifo.commit(None)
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
    if vm:
        print(order, "inlined pushes", fifo.inline)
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
