#!/usr/bin/env python3
"""Trace NewConnection from one Linux room to all three client subscribers.

The two guests run on independent ID counters and hash streams. Only OS
services, timing and byte delivery are scripted. A second, synthetic input
reassigns IDs twice to distinguish queued payloads from mutable client state.
"""

import argparse
import gc
import contextlib
import io
import json
import struct
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from linux_oracle import LinuxOracle, _require as check
from player_machine import AX, DI, IP, SI, SP, player_elf_machines
from result_authority_player import (
    BuiltRoom,
    OriginalRoom,
    LEADER,
    frames,
    subscriber_maps,
)
from server_connection_oracle import V4, frame
from stream_lifetime_oracle import Game, Rebuilt, Probe, HIGH

MAX = 0xFFFFFFFF
HELLO = frame("NewConnectionRequest", major_version="2.0", minor_version="60")
CLOCK = frame("TickRequest")
# Subscriptions 1 (clock), 2 (connection), 28 (local player).
ORDERS = {
    77: (2, 1, 28),
    12345: (2, 28, 1),
    1: (1, 2, 28),
    2: (28, 2, 1),
    4: (28, 1, 2),
    5: (1, 28, 2),
}
OPEN = [
    "NewConnection",
    "TurnModeInfo",
    "AxisModeInfo",
    "FunctionModeInfo",
    "TimeModeInfo",
    "GameStateInfo",
    "GameNameInfo",
]
ROSTER = ["PlayerInfo", "TeamInfo", "ColorInfo"] + [
    "SoldierInfo",
    "TeamInfo",
    "EntityEffectInfo",
] * 2


def requests(order, cid):
    return [CLOCK if i == 1 else frame("NewPlayerRequest", connection_id=cid) for i in order if i != 2]


def expected(order, cid, old_len):
    events = [("read", cid), ("append", 7, cid)]
    for role in order:
        events.append(("callback", role, cid))
        if role == 1:
            events.append(("append", 1, None))
        if role == 2:
            events.extend([("tcp", 1), ("tcp.id", cid)])
        if role == 28:
            events.extend(
                [
                    ("local", 1),
                    ("local.id", cid),
                    ("append", 8, cid),
                    ("length", old_len, 0),
                ]
            )
    return events


class Trace(Probe):
    def __init__(self, path, seed):
        m = Rebuilt(path, seed) if path else Game(seed)
        super().__init__(m)
        self.order = ORDERS[seed]
        check(
            subscriber_maps(m)[7] == ((seed + 2, 45678), list(self.order)),
            "subscriber map",
        )
        (entry,) = [b for b in LinuxOracle.buckets(m, m.handler + 8, 56) if m.rq(b) == 7]
        pc_by_id = {}
        self.callbacks = {}
        addrs = {}
        for slot in LinuxOracle.buckets(m, entry + 8, 24):
            idx, env, vt = m.u32(slot), m.rq(slot + 8), m.rq(slot + 16)
            check(m.rq(vt + 8) == 8, "weak capture")
            addrs[idx] = m.rq(env) + 24
            pc_by_id[idx] = m.rq(vt + 32)
            self.callbacks[(env, vt)] = idx
        self.local = addrs[28]
        check(addrs[1] == m.tick and addrs[2] == self.conn, "owner")
        check(
            m.rq(self.local + 40) == m.queue and not m.rq(self.local + 56),
            "local queue and no profile",
        )
        check(m.u32(self.conn) == m.u32(self.local + 24) == 0, "unassigned")
        self.sites_seen = {idx: hex(pc) for idx, pc in pc_by_id.items()}
        for pc in set(pc_by_id.values()):
            m.uc.hook_add(UC_HOOK_CODE, self.callback, begin=pc, end=pc)
        self.assignments = {
            self.conn: "tcp",
            self.conn + 4: "tcp.id",
            self.local + 24: "local",
            self.local + 28: "local.id",
        }
        for a in [*self.assignments, self.local + 16, m.queue + 16, m.queue + 48]:
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.observe, begin=a, end=a)
        self.pending = False
        self.log = []
        m.uc.ctl_flush_tb()

    def dispatch(self, u):
        super().dispatch(u)
        p = u.reg_read(DI)
        if self.m.rq(p) == HIGH + 5:
            self.log.append(("read", self.m.u32(p + 8)))

    def callback(self, u, pc, *_):
        m = self.m
        env, vt, p = (u.reg_read(reg) for reg in (DI, AX, SI))
        if m.rq(p) != HIGH + 7:
            return
        idx = self.callbacks[(env, vt)]
        check(m.rq(vt + 32) == pc and not m.rq(m.queue + 16), "callback slot")
        check(not m.u32(self.stream + 16) and not m.rq(m.rq(env) + 16), "callback locks")
        ret = hex(m.rq(u.reg_read(SP)))
        check(self.sites_seen.setdefault("return", ret) == ret, "callback caller")
        self.log.append(("callback", idx, m.u32(p + 8)))

    def observe(self, u, _, addr, n, v, __):
        m, q = self.m, self.m.queue
        if addr == q + 48:
            check(n == 8 and not self.pending, "queue length")
            self.pending = v == m.rq(addr) + 1
        elif addr == q + 16:
            if v != 0 or not self.pending:
                return
            self.pending = False
            # Read the committed tail before queue release, including inlined pushes.
            cap, base, head, length = struct.unpack("<4Q", m.rd(q + 24, 32))
            check(m.rq(addr) == 2**64 - 1 and head < cap and 0 < length <= cap, "append")
            p = base + 72 * ((head + length - 1) % cap)
            tag = m.rq(p) - HIGH
            if tag in (1, 7, 8):
                check(m.u32(self.stream + 16) == int(tag == 7), "stream lock at append")
                self.log.append(("append", tag, None if tag == 1 else m.u32(p + 8)))
                self.sites_seen[f"unlock{tag}"] = hex(u.reg_read(IP))
        elif addr == self.local + 16:
            check(n == 8 and self.m.rq(self.local - 8) == 2**64 - 1, "local borrow")
            self.log.append(("length", m.rq(addr), v))
        else:
            owner = self.conn if self.conn <= addr < self.conn + 8 else self.local
            check(n == 4 and m.rq(owner - 8) == 2**64 - 1, "id write")
            self.log.append((self.assignments[addr], v))
            self.sites_seen[self.assignments[addr]] = hex(u.reg_read(IP))

    def forward(self, u):
        super().forward(u)
        p = u.reg_read(SI)
        if self.m.rq(p) == HIGH + 8:
            self.log.append(
                (
                    "forward",
                    self.m.u32(p + 8),
                    self.m.u32(self.conn + 4),
                    self.m.u32(self.local + 28),
                )
            )

    def pump(self, tick, down, events, up):
        self.log.clear()
        self.step("poll", down)
        check(not self.pending and self.log == events, (tick, self.log, events))
        check(self.m.u32(self.m.tick + 64) == tick, "clock")
        check(self.out == up, (tick, self.out, up))
        delivered = [json.loads(x) for x in self.m.history[-1]]
        normal = []
        for event in frames(down):
            if "NewConnection" in event:
                normal.append({"ConnectedToServer": event["NewConnection"]})
            elif "TickReply" not in event:
                normal.append(event)
        check(
            delivered == [{"Tick": {"current_tick": tick}}, *normal, *frames(up)],
            (tick, delivered),
        )
        return self.out

    def assigned(self, cid, players):
        m = self.m
        for p in [self.conn, self.local + 24]:
            check((m.u32(p), m.u32(p + 4)) == (1, cid), "assigned connection")
        base, n = (m.rq(self.local + off) for off in (8, 16))
        check(
            n == len(players) and [m.u32(base + 4 * i) for i in range(n)] == players,
            "local IDs",
        )


def synthetic(c):
    # The first request is forwarded after both reassignments have finished.
    down = b"".join(
        (
            frame("PlayerInfo", player_id=93, connection_id=89),
            frame("NewConnection", connection_id=0),
            frame("PlayerInfo", player_id=94, connection_id=0),
            frame("NewConnection", connection_id=MAX),
            frame("PlayerInfo", player_id=95, connection_id=0),
            frame("PlayerInfo", player_id=96, connection_id=MAX),
        )
    )
    a, b = expected(c.order, 0, 2), expected(c.order, MAX, 1)
    log = (
        a[:2]
        + b[:2]
        + [("length", 1, 2)]
        + a[2:]
        + [("length", 0, 1)]
        + b[2:]
        + [("length", 0, 1), ("forward", 0, MAX, MAX), ("forward", MAX, MAX, MAX)]
    )
    up = b"".join(requests(c.order, 0) + requests(c.order, MAX))
    c.pump(5, down, log, up)
    c.assigned(MAX, [96])
    c.step("disconnect")
    check(
        c.out == frame("ConnectionRemoved", connection_id=MAX, reason=None),
        "disconnect",
    )


def run(path, seed, split, trace):
    with contextlib.redirect_stdout(io.StringIO()):
        room = BuiltRoom(path, 45678, first=77) if path else OriginalRoom(45678, first=77)
        c = Trace(path, seed)
    c.step("start")
    c.step("worker")
    packets = []

    def poll(tick, data=b""):
        accept = [(LEADER, V4)] if tick == 1 else []
        sent = {LEADER: data} if data else {}
        if path:
            room.step_wire(tick, accept, sent)
        else:
            room.step(tick, accept=accept, receive=list(sent.items()))
        down = room.writes.get(LEADER, b"")
        packets.append((data, down))
        return down

    h = c.pump(1, poll(1), [], HELLO)
    opening = poll(2, h)
    check(
        [next(iter(e)) for e in frames(opening)] == OPEN and len(opening) == 323,
        "opening",
    )
    up = requests(c.order, 89)
    both = c.pump(2, opening, expected(c.order, 89, 0) + [("forward", 89, 89, 89)], b"".join(up))
    c.assigned(89, [])
    cut = len(up[0]) if split else len(both)
    for tick, data in [(3, both[:cut]), (4, both[cut:])]:
        down = poll(tick, data)
        uplink = frames(data)
        clocks = {"TickRequest": {}} in uplink
        players = {"NewPlayerRequest": {"connection_id": 89}} in uplink
        check(len(down) == 34 * clocks + 488 * players, "reply length")
        check(
            [next(iter(e)) for e in frames(down)]
            == (["TickReply"] if clocks else []) + (ROSTER if players else []),
            "return order",
        )
        if clocks:
            check(down.startswith(frame("TickReply", current_tick=tick)), "clock reply")
        if players:
            check(
                frames(down)[int(clocks)] == {"PlayerInfo": {"player_id": 90, "connection_id": 89}},
                "player owner",
            )
        c.pump(tick, down, [("length", 0, 1)] if players else [], b"")
    c.assigned(89, [90])
    synthetic(c)
    if trace:
        print("sites", c.sites_seen)
    return packets


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", required=True)
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    for path, arch in player_elf_machines(args.player).items():
        check(arch == 62, "Linux x86-64 only")
        print("player", sha256(path.read_bytes()).hexdigest())
    results = {}
    for seed, order in ORDERS.items():
        for split in (False, True):
            reference = run(None, seed, split, args.trace and seed == 77)
            gc.collect()
            for player in args.player:
                check(
                    run(player, seed, split, args.trace and seed == 77) == reference,
                    "wire",
                )
                gc.collect()
            key = (order.index(1) < order.index(28), split)
            check(results.setdefault(key, reference) == reference, "TCP callback position affected wire")
            print(
                seed,
                order,
                "split" if split else "joined",
                [(len(u), len(d)) for u, d in reference],
                sha256(b"".join(u + d for u, d in reference)).hexdigest(),
            )
    check(len({tuple(rows) for rows in results.values()}) == 4, "two uplink orders per schedule")
    print(
        "PASS",
        len(args.player),
        "players, six orders, two schedules, synthetic reassignment",
    )


if __name__ == "__main__":
    main()
