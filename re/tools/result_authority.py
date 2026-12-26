#!/usr/bin/env python3
"""One Linux room and two independent client event loops connected by memory.

Drive the shipped constructors, queue pumps and wire codecs. Input actions only
request start, edit and fire. Compare a client-key swap and a delayed delivery
without inventing, dropping or reordering any bytes within a stream.
"""

import argparse
import gc
from hashlib import sha256
import json
import struct

from client_connection_oracle import ALLOCATION, Connection, DI, FD, SI, SP
from unicorn.x86_const import UC_X86_REG_RAX as AX, UC_X86_REG_XMM0 as XMM0
from level_generator_oracle import Oracle
from linux_oracle import _require as check
from server_connection_oracle import HIGH, V6, Server

LEADER, GUEST = 8, 9  # simulated server file descriptors, verified below
CLIENTS = (LEADER, GUEST)
CRATER, QUEUE, EFFECT = "DestroyObstacle", "QueueDestroyObstacle", "EffectInfo"
ACK = "FunctionsCalculated"
SITES = {
    0x470EB0: "fire",
    0x3C2BC0: "solve",
    0x3C2530: "sample",
    0x456810: "store",
    0x4758B0: "points",
    0x472470: "execute",
    0x3F20F0: "schedule",
    0x3F1B30: "dig",
}
RETURNS = {
    0x475903: "points",
    0x47597C: "points",
    0x3F1C2F: "dig",
    0x3E16DA: "up",
    0x472FAF: "execute",
}
LENGTHS = {38: 0, 41: 24, 42: 28, 44: 25}


class Room(Server):
    def __init__(self):
        super().__init__(seed=4)
        self.bind_function_math()
        site = self.rq(0x9BBED0)
        check(self.imports.pop(site).split("@")[0] == "sincos")
        self.hook(site, Oracle.sincos.__get__(self))

    def process_events(self):
        self.invoke_sparse(0x3D3630, self.handler)

    def waiting(self):
        data, n = struct.unpack("<QQ", self.rd(self.gsm + 104, 16))
        check(n <= 2)
        return sorted(self.u32(data + 4 * i) for i in range(n))


class Peer(Connection):
    process_events = Room.process_events

    def __init__(self, key):
        super().__init__(key)
        self.bind_function_math()
        for op in ("tick", "start", "success", "tick"):
            self.step(op)
        check(self.u32(self.tick + 64) == 2 and self.rd(self.gsm + 284, 1) == b"\0")


def grid(vm):
    arc = vm.rq(vm.registry[11][3] + ALLOCATION + 24)
    check(vm.rq(arc + 40) == 600_000 and vm.u32(arc + 16) == 0)
    return vm.rd(vm.rq(arc + 32), 600_000)


def frames(data):
    out = []
    while data:
        n = int.from_bytes(data[:2], "big")
        check(0 < n <= len(data) - 2)
        out.append(json.loads(data[2 : n + 2]))
        data = data[2 + n :]
    return out


def get(events, name):
    (value,) = (e[name] for e in events if name in e)
    return value


def check_batch(data, now, execute, due):
    seen = frames(data)
    check(not any(ACK in e for e in seen))
    for key, clock in (
        ("FunctionPoints", 8),
        (QUEUE, execute),
        ("FunctionActive", execute),
        (EFFECT, execute),
        (CRATER, due),
    ):
        check(sum(key in e for e in seen) == int(now == clock), (key, now))


def check_uplink(data, now):
    sent = frames(data)
    if now == 8:
        check(sent == [{ACK: {}}], sent)
    else:
        check(not any(ACK in e for e in sent), (now, sent))
    check(not any(k in e for e in sent for k in (QUEUE, EFFECT, CRATER)))


def check_settlement(packets, execute, due):
    shot, batch, impact = map(frames, packets)
    check(get(shot, "FunctionPoints")["owner_id"] == 96)
    check(
        [next(iter(e)) for e in batch]
        == [QUEUE, "FunctionActive", EFFECT, "GameStateInfo"]
    )
    check(get(batch, "GameStateInfo") == dict(game_state="ExecutingResults"))
    area = get(impact, CRATER)
    check(len(impact) == 1 and get(batch, QUEUE) == dict(area, tick=due))
    check(get(batch, "FunctionActive") == dict(owner_id=96, active_tick=execute + 60))
    check(
        get(batch, EFFECT)
        == dict(
            effect_id=98,
            effect_type="ExplosionEffect",
            pos_x=area["pos_x"],
            pos_y=area["pos_y"],
            start_tick=due,
        )
    )


def check_strokes(watch, before, once, twice):
    # Snapshots at destroy_obstacle entry and ret, even for two calls in one tick.
    n = len(watch.events[41])
    check(n in (1, 2))
    check(
        watch.strokes == [before, once] + [once, twice] * (n - 1),
        "crater write sequence",
    )


class Observations:
    """Read the actual game state inside each callback, between event-pump steps."""

    def __init__(self, m, obstacle, mask):
        self.m, self.obstacle, self.mask = m, obstacle, mask
        self.calls = []
        self.ticks = {}
        self.events = {}
        self.queued = []
        self.pending = []
        self.confirmations = []
        self.strokes = []
        self.active = {}

    def confirmation(self, tick, step):
        m = self.m
        cid = self.active["up"][2]
        self.confirmations.append(
            (tick, cid, step, m.waiting(), m.rd(m.gsm + 288, 1)[0])
        )

    def enter(self, u, tick, what):
        m = self.m
        a, b, sp = (u.reg_read(r) for r in (DI, SI, SP))
        check(what not in self.active)
        value = None
        if what == "up":
            if m.rq(b) != HIGH + 38:
                return
            value = a
        elif what == "execute":
            check(
                a == m.gsm and "up" in self.active,
                "execute outside a peer confirmation",
            )
            self.confirmation(tick, "execute")
        elif what == "points":
            check(a == m.gsm and m.rq(b) == HIGH + 37 and m.rd(a + 288, 1)[0] == 4)
            check(m.rq(a + 88) == 1 and m.u32(m.rq(a + 80)) == m.u32(b + 32) == 96)
        else:
            check(what == "dig" and a == self.obstacle)
            radius = u.reg_read(XMM0) & ((1 << 64) - 1)
            value = m.rd(b, 16) + struct.pack("<Q", radius)
            self.strokes.append(self.mask())
        self.active[what] = (sp, m.rq(sp), value, len(self.queued))
        if what == "up":
            self.confirmation(tick, "enter")

    def publish(self, tick, tag, pc, event):
        data = self.m.rd(event + 8, LENGTHS[tag])
        if tag == 38:
            check("points" in self.active and self.m.rq(self.m.gsm + 88) == 0)
        if tag == 41:
            check(
                "dig" in self.active and data == self.active["dig"][2],
                "crater arguments",
            )
            self.at_publish = self.mask()
        self.queued.append((tick, tag, pc))
        self.events.setdefault(tag, []).append(data)

    def leave(self, u, tick, what):
        if what == "up" and what not in self.active:
            return  # other remote events return at this site too
        sp, ret, _, start = self.active[what]
        check(u.reg_read(SP) == sp and self.m.rq(sp) == ret, ("return address", what))
        if what == "up":
            check("execute" not in self.active)
            self.confirmation(tick, "return")
        elif what == "execute":
            check([row[:2] for row in self.queued[start:]] == [(tick, 42), (tick, 44)])
            self.confirmation(tick, "executed")
        else:
            check(
                len(self.queued) == start + 1
                and self.queued[start][:2] == (tick, 41 if what == "dig" else 38)
            )
            if what == "dig":
                after = self.mask()
                check(self.at_publish == after != self.strokes[-1], "mask at 41 vs ret")
                self.strokes.append(after)
        del self.active[what]


class Watch(Observations):
    def __init__(self, m):
        super().__init__(m, m.registry[11][3] + ALLOCATION, lambda: grid(m))
        if isinstance(m, Room):
            m.trace(0x3DEE00, self.observe)
        for pc in (*SITES, *RETURNS, 0x3D3530, 0x3E2ECD, 0x3E2F95, 0x3F1D30, 0x459F20):
            check(pc not in m.hook_funcs)
            m.trace(pc, self.observe)

    def observe(self, u, pc):
        m = self.m
        tick = m.u32(m.tick + 64)
        ret = m.rq(u.reg_read(SP))
        if pc == 0x3DEE00:
            self.enter(u, tick, "up")
        elif pc in RETURNS:
            self.leave(u, tick, RETURNS[pc])
        elif pc in SITES:
            if SITES[pc] in ("points", "execute", "dig"):
                self.enter(u, tick, SITES[pc])
            self.calls.append((tick, SITES[pc], ret))
        elif pc == 0x3E2ECD:
            # DestroyObstacle reads the number of pending ticks, before the equality scan.
            count = u.reg_read(AX)
            check(count == m.rq(m.registry[11][3] + 80))
            self.pending.append((tick, count))
        elif pc == 0x3D3530:
            event = u.reg_read(SI)
            tag = m.rq(event) - HIGH
            if tag in LENGTHS:
                check(u.reg_read(DI) == m.queue + ALLOCATION)
                self.publish(tick, tag, ret, event)
        else:
            what = {0x3F1D30: "tick", 0x459F20: "tcp", 0x3E2F95: "skip"}[pc]
            self.ticks.setdefault(tick, []).append(what)

    def verify(self, execute, due, key=None, lag=0):
        check(not self.active, "unclosed callback")
        server = key is None
        arrival = execute + lag
        # No input or intermediate event is taken from the expected list.
        common = [
            (8, "sample", 0x3C30C7 if server else 0x3E2D3B),
            (8, "store", 0x471A8D if server else 0x3E44D9),
            (8, "points", 0x3D1A75),
        ]
        expected = [(8, "fire", 0x475531), (8, "solve", 0x47182B)] if server else []
        expected.extend(common)
        if server:
            expected.append((execute, "execute", 0x3E168D))
        expected += [
            (arrival, "schedule", 0x472D1E if server else 0x3E36BF),
            (due, "dig", 0x3F1DD5),
        ]
        writes = [
            (8, 38, 0x475973),
            (arrival, 42, 0x3F22CC),
            (arrival, 44, 0x4729DC if server else 0x3E3C11),
            (due, 41, 0x3F1C1D),
        ]
        second = not server and (key == 77 or lag != 0)
        if second:
            expected.append((due + lag, "dig", 0x3E43B6))
            writes.append((due + lag, 41, 0x3F1C1D))
        check(self.calls == expected, self.calls)
        check(self.queued == writes, self.queued)
        order = self.ticks[due]
        if server:
            check(order == ["tick"] and not self.pending)
            check(len(self.confirmations) == 6, self.confirmations)
            first, last = self.confirmations[0][1], self.confirmations[2][1]
            check(sorted((first, last)) == [89, 90])
            check(
                self.confirmations
                == [
                    (9, first, "enter", [89, 90], 4),
                    (9, first, "return", [last], 4),
                    (execute, last, "enter", [last], 4),
                    (execute, last, "execute", [], 4),
                    (execute, last, "executed", [], 5),
                    (execute, last, "return", [], 5),
                ],
                self.confirmations,
            )
        else:
            check(self.pending == [(due + lag, int(not second))], self.pending)
            expected_order = (
                ["tick", "tcp"]
                if key == 77
                else ["tcp", "tick"]
                if lag
                else ["tcp", "skip", "tick"]
            )
            check(order == expected_order, order)
        check(
            sum(v.count("skip") for v in self.ticks.values())
            == int(not server and not second)
        )
        (q,) = self.events[42]
        (fx,) = self.events[44]
        check(all(d == q[:24] for d in self.events[41]) and q[:16] == fx[:16])
        check(q[24:] == fx[20:24] == struct.pack("<I", due))
        check(fx[16:20] == struct.pack("<I", 98) and fx[24] == 0)
        return q[:24]


def request(now, fd, player):
    if fd == LEADER:
        if now == 3:
            return {"GameStartRequest": {}}
        if now == 5:
            return {"FunctionUpdateRequest": {"player_id": player, "function": "0"}}
        if now == 7:
            return {"FunctionFireRequest": {"player_id": player}}
    return None


def play(label, host_key, guest_key, delayed=False):
    s = Room()
    keys = {LEADER: host_key, GUEST: guest_key}
    clients = {fd: Peer(k) for fd, k in keys.items()}
    monitors = {fd: Watch(c) for fd, c in clients.items()}
    server = Watch(s)
    now_fire, execute = 8, (11 if delayed else 9)
    due = execute + 77
    uplink = {fd: c.writes[FD] for fd, c in clients.items()}
    for data in uplink.values():
        check_uplink(data, 0)
    player, pending = None, {}
    messages, snapshots = {}, {}
    # Hold entire frames in flight, never the client or server event loop.
    acks = []
    order = []
    for now in range(1, due + 2):
        if delayed and now == 9:
            pending["ack"] = uplink.pop(GUEST)
        if delayed and now == 11:
            check(GUEST not in uplink)
            uplink[GUEST] = pending.pop("ack")
        accept = [(LEADER, "127.0.0.1"), (GUEST, V6)] if now == 1 else ()
        r = s.step(now, accept=accept, receive=list(uplink.items()))
        check(r["connections"] == [[89, 8], [90, 9]] and not r["closed"])
        check(not any(s.bufs.values()))
        check(all(tag not in (41, 42, 44) for _, tag in r["dispatch"]))
        acks.extend((now, cid) for cid, tag in r["dispatch"] if tag == 38)
        if now == 3:
            check(
                [s.invoke(0x3E5910, s.base + 112, cid) & 1 for cid in (89, 90)]
                == [1, 0]
            )
        if now == 4:
            turn = get(r["stream"], "TurnInfo")
            player = turn["player_id"]
            owners = {s.u32(p): s.u32(p + 4) for p in s.buckets(s.managers[4] + 24, 8)}
            check(owners[player] == 89 and turn["soldier_id"] == 96)
        if now_fire <= now <= execute:
            waiting = s.waiting()
            check(
                waiting
                == ([89, 90] if now == now_fire else [90] if now < execute else [])
            )
            order.append(waiting)
            if now_fire < now < execute:
                check(not s.writes and not any(x[1] == "execute" for x in server.calls))
        if now in (now_fire, execute, due):
            check(s.writes[LEADER] == s.writes[GUEST])
            messages[now] = s.writes[LEADER]
        for fd in CLIENTS:
            check_batch(s.writes.get(fd, b""), now, execute, due)
        uplink = {}
        for fd, c in clients.items():
            packet = s.writes.get(fd, b"")
            if delayed and fd == GUEST:
                if now in (execute, due):
                    pending["down"], packet = packet, b""
                elif now in (execute + 1, due + 1):
                    check(not packet)
                    packet = pending.pop("down")
            result = c.step(data=packet, local=request(now, fd, player))
            check(
                result["id"] == 81 + fd
                and not result["pending"]
                and not result["closed"]
            )
            if now >= 2:
                check(result["tick"] == now)
            check(
                [next(iter(e)) for e in result["remote"]]
                == [next(iter(e)) for e in frames(packet)]
            )
            if result["writes"]:
                uplink[fd] = bytes.fromhex(result["writes"])
            check_uplink(uplink.get(fd, b""), now)
            if now == now_fire:
                check(result["game"] == 4)
            if now == execute:
                pause = delayed and fd == GUEST
                check(result["game"] == (4 if pause else 5))
                check(bool(monitors[fd].events.get(44)) != pause)
        if now in (due - 1, due, due + 1):
            snapshots[now] = (grid(s), grid(clients[LEADER]), grid(clients[GUEST]))
    check(not pending and not uplink)
    # The server consumes peer sockets in its own hash traversal order.
    check(acks == ([(9, 89), (11, 90)] if delayed else [(9, 90), (9, 89)]), acks)
    server_x = server.verify(execute, due)
    for fd, m in monitors.items():
        client_x = m.verify(execute, due, keys[fd], int(delayed and fd == GUEST))
        check(client_x[8:] == server_x[8:])
        # Both incoming messages undergo the same one-ulp x round trip.
        check(
            int.from_bytes(server_x[:8], "little")
            == int.from_bytes(client_x[:8], "little") + 1
        )
    check_settlement(messages.values(), execute, due)
    before, at, after = snapshots.values()
    check(before[0] == before[1] == before[2] and before[0] != at[0] == after[0])
    check(at[0] == at[1 if host_key == 12345 else 2])
    twice = at[1 if host_key == 77 else 2]
    check(after[1:] == ((twice, twice) if delayed else at[1:]))
    for watcher in (server, *monitors.values()):
        check_strokes(watcher, before[0], at[0], twice)
    diff = [
        (i, x, y) for i, (x, y) in enumerate(zip(at[0], twice, strict=True)) if x != y
    ]
    check(len(diff) == 22 and all(x < y < 255 for i, x, y in diff))
    print(label, "acks", acks, "waiting", order, "execute", execute, "due", due)
    print(
        "38 and execution (tick, connection, boundary, waiting, state)",
        server.confirmations,
    )
    print(
        "client tick order",
        [m.ticks[due] for m in monitors.values()],
        "pending on 41",
        [m.pending for m in monitors.values()],
    )
    print(
        "changed bytes",
        len(diff),
        "occupancy changes",
        sum((x == 255) != (y == 255) for i, x, y in diff),
        "first",
        diff[0],
    )
    return list(messages.values()), (before[0], at[0], twice)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O for upstream checks")
    packets, bitmaps = play("initial", 77, 12345)
    gc.collect()
    check(play("swap", 12345, 77) == (packets, bitmaps))
    gc.collect()
    later, other = play("late", 77, 12345, True)
    check(packets[0] == later[0] and packets[2] == later[2] and other == bitmaps)
    for raw in packets[1:]:
        print(frames(raw))
    print("initial, once, twice", [sha256(b).hexdigest() for b in bitmaps])


if __name__ == "__main__":
    main()
