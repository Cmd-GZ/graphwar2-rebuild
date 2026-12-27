#!/usr/bin/env python3
"""Compare Linux room admission, spectator state and pre-fire ring draws.

Each hash input exercises five cases: mid-match handshake, reconnect, an
admitted spectator, and a stream accepted at start with a handshake on the
same or the next server tick. Each room and visitor runs in its own Unicorn
guest. Delivery boundaries and time are scripted, including a 40-tick delay.
The scene and graphics calls are stubs. No assertion concerns screen pixels.
All visitor requests come from the actual client. The host supplies protocol
inputs. No guest imports are allowed to touch sockets or create OS threads.
"""

import argparse
import gc
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from unittest.mock import patch

if not __debug__:
    raise SystemExit("ring_join_timing requires assertions. Run without -O or -OO.")

from unicorn import UC_HOOK_CODE

import result_authority_player as transport
from client_connection_oracle import Connection, FD, assigned_id
from game_client_oracle import HIGH, START
from id_maker_oracle import LINUX
from linux_oracle import LinuxOracle, REF_DIR, SHA256, emu
from player_machine import DI, DX, SI, client_process_entry
from result_authority import frames
from result_authority_player import (
    BuiltPeer,
    BuiltRoom,
    OriginalRoom,
    subscriber_maps,
    unified,
)
from ring_draw_lifetime import ARC_OPS, Original, TICK, fl, observe_clock, timers
from ring_replay_cadence import Player
from server_connection_oracle import V4, V6, frame

HELLO = frame("NewConnectionRequest", major_version="2.0", minor_version="60")
START_GAME = frame("GameStartRequest")
HOST, VISITOR, EXTRA = 8, 9, 10
# SHA-256 of the *per-recipient* opening stream emitted at server tick 6,
# including each two-byte length. Only delayed_join and crossed(False)
# share this stream. Event order depends on the server hash input.
OPENINGS = {
    4: (
        [94, 92],
        40,
        "e140e372c669241996342c323f30588cc0676664c64ea9dd51f89f5b77c16652",
    ),
    77: (
        [91, 94],
        60,
        "09b934e153684792da3340b94cae66c5050238596a1e972f7393ea12c9b5f95a",
    ),
}


def tags(packet):
    return [next(iter(row)) for row in frames(packet)]


def summary(label, packet):
    names = tags(packet)
    keys = {
        "NewConnection",
        "TurnInfo",
        "GameStateInfo",
        "TurnModeInfo",
        "ConnectionRemoved",
    }
    picked = [(i, name) for i, name in enumerate(names) if name in keys]
    print(
        label,
        len(names),
        "frames",
        len(packet),
        "bytes",
        sha256(packet).hexdigest(),
        picked,
    )


def state(m):
    p, n = m.rq(m.gsm + 80), m.rq(m.gsm + 88)
    assert n < 20
    return m.rd(m.gsm + 288, 1)[0], sorted(m.u32(p + 4 * i) for i in range(n))


class Server(BuiltRoom):
    def host(self, u, name):
        if name in ("shutdown", "close"):
            fd = u.reg_read(DI)
            assert fd in (VISITOR, EXTRA)
            if name == "shutdown":
                assert u.reg_read(SI) == 2
            self.closed.append((name, fd))
            return 0
        return super().host(u, name)


class Room:
    """Capture real queue delivery, request order, bytes and stream disposal."""

    def __init__(self, path, seed, counts):
        self.path, self.seed, self.counts = path, seed, counts
        self.tick = 0
        a = self.ref = OriginalRoom(78901, first=seed)
        b = self.player = Server(path, 78901, first=seed)
        assert subscriber_maps(a) == subscriber_maps(b)
        print("room seed", seed, "NewConnection subscribers", subscriber_maps(a)[5])
        assert a.rq(0x9BAC80) == 0x3D3530
        assert a.rq(0x9BAC98) == 0x3C2530
        for pc in (0x477140, 0x4771F1, 0x477294, 0x46306A):
            a.trace(pc, self.on_callback)
        pc = b.pick(
            "::GraphwarRemoteEventHandler>::handle_client_remote_event::<std::net::tcp::TcpStream>"
        )
        b.uc.hook_add(UC_HOOK_CODE, self.dispatch, begin=pc, end=pc)
        b.uc.ctl_flush_tb()
        add_player = frame("NewPlayerRequest", connection_id=89)
        for packet in (HELLO, add_player, add_player, frame("TurnModeChangeRequest")):
            self.step(host=packet)
        assert self.host == frame("TurnModeInfo", turn_mode="SimultaneousTurns")
        assert state(a) == (1, [])

    def visitor(self):
        return Visitor(self.path, self.counts)

    def on_callback(self, u, pc):
        m = self.ref
        p = u.reg_read(SI)
        tag = m.rq(p) - HIGH
        if pc == 0x477140:
            assert u.reg_read(DI) == m.gsm and tag == 5
            self.callback.append((m.u32(p + 8), state(m)[0]))
        else:
            assert u.reg_read(DI) == m.queue + 24
            assert tag == {0x4771F1: 6, 0x477294: 30, 0x46306A: 47}[pc]
            if tag == 6:
                assert self.callback[-1] == (m.u32(p + 32), 2)
                assert m.rq(p + 8) == HIGH
            if tag == 30:
                assert self.callback[-1][1] == 1
            self.published.append(tag)

    def dispatch(self, u, *_):
        self.calls.append([u.reg_read(DI), self.player.rq(u.reg_read(SI)) - HIGH])

    def step(self, *, host=b"", visit=b"", accept=False, extra=b""):
        a, b = self.ref, self.player
        self.tick += 1
        self.callback, self.published, self.calls, b.closed = [], [], [], []
        accepted = [(HOST, V4)] if self.tick == 1 else [(VISITOR, V6)] if accept else []
        if extra:
            accepted.append((EXTRA, "2001:db8::3"))
        up = {k: v for k, v in ((HOST, host), (VISITOR, visit), (EXTRA, extra)) if v}
        r = a.step(self.tick, accept=accepted, receive=list(up.items()))
        # Only widen the simulated FD allow-list for the third socket.
        with patch.object(transport, "CLIENTS", (HOST, VISITOR, EXTRA)):
            ev = b.step_wire(self.tick, accepted, up)
        assert ev == r["stream"] and self.calls == r["dispatch"]
        self.events = ev
        assert (
            a.writes == b.writes
            and not any(a.bufs.values())
            and not any(b.bufs.values())
        )
        assert a.closed in ([], [VISITOR], [EXTRA])
        assert b.closed == [(op, fd) for fd in a.closed for op in ("shutdown", "close")]
        assert state(a) == state(b)
        assert not any("FunctionFire" in e for e in ev)
        assert len(self.callback) == sum("NewConnection" in e for e in ev)
        assert self.published.count(47) == len(self.callback)
        assert self.published.count(6) == sum(s == 2 for _, s in self.callback)
        assert self.published.count(30) == sum(s == 1 for _, s in self.callback)
        streams = sorted(
            [b.u32(k), b.u32(k + 36)] for k in LinuxOracle.buckets(b, b.base + 8, 40)
        )
        assert streams == r["connections"], (streams, r["connections"])
        self.live = {fd: cid for cid, fd in streams}
        self.host, packet = (a.writes.get(fd, b"") for fd in (HOST, VISITOR))
        assert a.u32(LINUX) == b.u32(b.ident) == r["ids"]
        self.counts.update(
            server_steps=1,
            server_events=len(ev),
            server_bytes=sum(map(len, a.writes.values())),
            server_frames=sum(len(frames(v)) for v in a.writes.values()),
        )
        if self.tick >= 5 and (self.calls or accepted or a.closed):
            print(
                "server",
                self.tick,
                self.calls,
                "GSM callbacks",
                self.callback,
                "phase/pending",
                state(a),
                "live",
                self.live,
                "closed",
                a.closed,
            )
        return packet


# Ring's scene adapter and Connection's scripted socket share the same real
# 22-module client. Use one TLS cell as in result_authority_player.
class Transport(Connection):
    def __init__(self, seed, level, with_profile, trace_queue):
        assert level is None and not with_profile and not trace_queue
        super().__init__(seed)

    def invoke(self, addr, *args, **kwargs):
        if addr == 0x517690:
            unified(self)
        return self.invoke_sparse(addr, *args)


class OriginalVisitor(Original, Transport):
    def __init__(self):
        super().__init__()
        self.client = self.owner + 0x1F8
        self.handler = self.client + 8
        self.bind_function_math()
        for op in ("tick", "start", "success", "tick"):
            self.step(op)
        self.pc, self.args = 0x518400, (self.client,)
        self.turn = self.registry[12][3] + 24
        self.remote_pc = 0x3E2830


class PlayerVisitor(Player, BuiltPeer):
    def __init__(self, path):
        super().__init__(path)
        self.pc, reg = client_process_entry(self)
        self.args = (self.client,) if reg == DI else (self.alloc(12), self.client)
        self.turn = self.managers[13]
        self.remote_pc = self.remote

    def host(self, u, name):
        if name == "write":
            assert u.reg_read(DI) == 1
            return u.reg_read(DX)
        if name == "close":
            assert u.reg_read(DI) == FD
            return 0
        return super().host(u, name)


def mode(m):
    return m.rd(m.rq(m.turn + 24) + 112, 1)[0]


def locals_of(m):
    p, n = m.rq(m.local + 8), m.rq(m.local + 16)
    assert n < 11
    return [m.u32(p + 4 * i) for i in range(n)]


def before_event(u, pc, size, m):
    assert m.u32(m.stream + 16) == 1 and m.rq(m.conn - 8) == (1 << 64) - 1
    assert u.reg_read(SI) == m.conn + 56 and u.reg_read(DX) == m.conn + 64
    m.seen.append((m.rq(u.reg_read(DI)) - HIGH, *state(m), mode(m)))
    if isinstance(m, PlayerVisitor):
        m.incoming.append(m.rd(u.reg_read(DI), 72))


def advance(m, packet, ticks):
    assert not m.bufs[FD]
    m.bufs[FD], m.seen = packet, []
    m.writes.clear()
    m.delivered.clear()
    ref = isinstance(m, OriginalVisitor)
    remote = m.remote if ref else m.incoming
    remote.clear()
    m.timer = START + ticks * TICK + 10_000
    m.invoke(m.pc, *m.args)
    assert m.rq(m.queue + 48) == m.rq(m.queue + 72) == m.u32(m.stream + 16) == 0
    assert not m.bufs[FD]
    assert m.rq(m.tick + 16) * 10**9 + m.u32(m.tick + 24) == ticks * TICK
    wire = m.wire if ref else lambda row: json.loads(m.serialize(row))
    received = [wire(e) for e in remote]
    # The guest decimal decoder can change the final f64 bit relative to
    # Python. Check message order against the wire, and compare the complete
    # decoded data from the two guests in Visitor.frame().
    assert [next(iter(e)) for e in received] == tags(packet)
    assert len(received) == len(m.seen) and not any(
        "FunctionFire" in e for e in received
    )
    return (
        m.seen,
        received,
        [wire(e) for e in m.delivered],
        state(m),
        mode(m),
        *assigned_id(m),
        locals_of(m),
        m.writes.get(FD, b""),
    )


def draw(m, positions):
    m.clock_calls.clear()
    m.ops.clear()
    m.views, m.fractional, m.trig = [], [], []
    snap = m.render(None)
    assert m.clock_calls == [m.timer] and len(m.views) == len(m.fractional) == 1
    assert not snap["arrows"] and not m.trig and not locals_of(m)
    arcs = snap["arcs"]
    assert len(arcs) % 3 == 0 and m.ops == [("end", 0)] + len(arcs) * ARC_OPS
    rings = {}
    for i in range(0, len(arcs), 3):
        group = arcs[i : i + 3]
        xy = tuple(group[0][:2])
        assert all(tuple(arc[:2]) == xy for arc in group)
        sid = positions[xy]
        assert sid not in rings
        rings[sid] = group
    return m.views, m.fractional[0], dict(timers(m)), rings


def widths(group):
    def f(bits):
        return unpack("<f", pack("<I", bits))[0]

    return [f(arc[4]) - f(arc[3]) for arc in group]


class Visitor:
    def __init__(self, path, counts):
        self.counts = counts
        a, b = self.ref, self.player = OriginalVisitor(), PlayerVisitor(path)
        assert subscriber_maps(a) == subscriber_maps(b)
        assert state(a) == state(b) == (0, []) and mode(a) == mode(b) == 0
        assert a.writes == b.writes == {FD: HELLO}
        self.uplink = a.writes[FD]
        self.ticks = 2
        self.positions = {}
        for m in (a, b):
            observe_clock(m)
            m.uc.hook_add(
                UC_HOOK_CODE,
                before_event,
                user_data=m,
                begin=m.remote_pc,
                end=m.remote_pc,
            )
            m.uc.ctl_flush_tb()
        print(
            "process",
            hex(a.pc),
            hex(b.pc),
            "dispatch",
            hex(a.remote_pc),
            hex(b.remote_pc),
        )

    def frame(self, packet=b"", ticks=1):
        self.ticks += ticks
        a = advance(self.ref, packet, self.ticks)
        b = advance(self.player, packet, self.ticks)
        assert a == b, [(i, x, y) for i, (x, y) in enumerate(zip(a, b)) if x != y]
        (
            self.seen,
            _,
            _,
            self.status,
            self.mode,
            self.has_id,
            self.cid,
            self.local,
            self.uplink,
        ) = a
        for ev in frames(packet):
            if "PosInfo" in ev:
                pos = ev["PosInfo"]
                xy = unpack("<II", pack("<ff", pos["pos_x"], pos["pos_y"]))
                assert (
                    self.positions.setdefault(xy, pos["entity_id"]) == pos["entity_id"]
                )
        self.counts.update(
            client_process=1, remote_dispatch=len(a[0]), queue_events=len(a[2])
        )
        print(
            "client",
            self.status,
            "mode",
            self.mode,
            "id",
            self.cid,
            "local",
            self.local,
            "sent",
            tags(self.uplink),
        )
        return self.uplink

    def rings(self, visible, closing=(), first=None):
        r = draw(self.ref, self.positions)
        assert r == draw(self.player, self.positions)
        view, now, timers_by_id, rings = r
        self.last_draw = view, now, rings
        assert sorted(rings) == sorted(visible)
        starts = {i: t for i, t in timers_by_id.items() if i in rings}
        assert sorted(starts) == sorted(closing)
        assert not set(timers_by_id).intersection(self.status[1])
        for sid, arcs in rings.items():
            expected = 1.0471975512
            if sid in starts:
                assert starts[sid] == (now if first is None else first)
                if first is not None:
                    elapsed = fl(now) - fl(first)
                    assert elapsed > 0
                    expected = min(expected + elapsed / 30, 2.146754979953025)
            assert all(abs(w - expected) < 1e-6 for w in widths(arcs))
        self.counts.update(draws=1, arcs=3 * len(rings))
        print(
            "draw",
            fl(now),
            "visible starts",
            {i: fl(t) for i, t in starts.items()},
            "first arc widths",
            {i: round(widths(g)[0], 6) for i, g in rings.items()},
        )
        return now

    def leave(self):
        a, b = self.ref, self.player
        a.writes.clear()
        b.writes.clear()
        a.invoke(0x516370, a.client)
        b.invoke(b.pick("::GraphwarGameClient>::disconnect"), b.client)
        assert a.writes == b.writes
        assert a.u32(a.stream + 24) == b.u32(b.stream + 24) == 0xFFFFFFFF
        return a.writes[FD]


def split_notice(packet, cid):
    end = frame("ConnectionRemoved", connection_id=cid, reason=None)
    assert packet.endswith(end) and "ConnectionRemoved" not in tags(packet[: -len(end)])
    return packet[: -len(end)], end


def opening(packet):
    order = [e["TurnInfo"]["soldier_id"] for e in frames(packet) if "TurnInfo" in e]
    names = tags(packet)
    assert len(order) >= 2 and names.count("GameStateInfo") == 1
    assert max(i for i, k in enumerate(names) if k == "TurnInfo") < names.index(
        "GameStateInfo"
    )
    assert all(
        e["GameStateInfo"]["game_state"] == "WaitingForFunctions"
        for e in frames(packet)
        if "GameStateInfo" in e
    )
    return order


def check_opening(r, packet):
    # Compare the actual bytes from both recipients on both VMs. The
    # pre-handshake and spectator schedules must each satisfy this anchor.
    turns, mode_at, digest = OPENINGS[r.seed]
    assert r.tick == 6 and r.calls == [[89, 31]] and r.callback == [(97, 2)]
    assert r.live == {HOST: 89, VISITOR: 96}
    assert packet == r.host
    # The temporary sync connection is ID 97, not the visitor (96).
    # Neither of its removals appears on the host or visitor stream.
    internal = {"Tick", "NewConnection", "ConnectionRemoved"}
    removed = {"ConnectionRemoved": {"connection_id": 97, "reason": None}}
    assert len(r.events) == 74
    assert [e for e in r.events if internal.intersection(e)] == [
        {"Tick": {"current_tick": 6}},
        {"NewConnection": {"connection_id": 97}},
        removed,
        removed,
    ]
    assert [e for e in r.events if not internal.intersection(e)] == frames(packet)
    names = tags(packet)
    assert len(names) == 70 and len(packet) == 4965
    assert sha256(packet).hexdigest() == digest
    assert len(frames(packet[:3232])) == 40 and len(frames(packet[3232:])) == 30
    assert opening(packet) == turns
    assert [i for i, k in enumerate(names) if k == "TurnInfo"] == [36, 37]
    assert names.index("GameStateInfo") == 39
    assert [i for i, k in enumerate(names) if k == "TurnModeInfo"] == [mode_at]
    assert frames(packet)[mode_at] == {
        "TurnModeInfo": {"turn_mode": "SimultaneousTurns"}
    }
    print(
        "opening tick",
        r.tick,
        "per recipient",
        len(packet),
        "bytes, turns",
        turns,
        "mode at",
        mode_at,
    )
    return turns


def delayed_join(r):
    """Accepted in Setup. Automatic player request reaches the room after start."""
    v = r.visitor()
    setup = r.step(visit=v.uplink, accept=True)
    summary("setup", setup)
    assert r.live[VISITOR] == 96 and r.callback == [(96, 1)]
    assert len(tags(setup)) == 25 and len(setup) == 1301
    ask = v.frame(setup)
    assert v.status == (1, []) and v.mode == 1 and v.cid == 96 and not v.local
    assert ask == frame("TickRequest") + frame("NewPlayerRequest", connection_id=96)
    packet = r.step(host=START_GAME)
    order = check_opening(r, packet)
    summary("opening to spectator", packet)
    assert not v.frame(packet)
    assert v.status == state(r.ref) == (2, sorted(order)) and v.mode == 1
    assert [row[3] for row in v.seen if row[0] == 30] == [1]
    v.rings(order)
    opening_draw = v.last_draw
    reply = r.step(visit=ask)
    assert r.calls == [[96, 1], [96, 8]] and r.live[VISITOR] == 96
    assert reply == frame("TickReply", current_tick=r.tick)
    assert not v.frame(reply) and not v.local
    # While this spectator is already watching, a different peer joins mid-match.
    # Inspect both the rejected peer's prefix and the spectator's complete resend.
    other = r.visitor()
    resend = r.step(extra=other.uplink)
    assert r.live == {HOST: 89, VISITOR: 96} and r.callback == [(98, 2)]
    # The complete resend is also the final 30 frames of tick 6.
    assert r.tick == 8 and len(resend) == 1733
    assert resend == r.host == packet[3232:] and "TurnModeInfo" in tags(resend)
    assert not {"GameStateInfo", "TurnInfo", "FunctionFire"}.intersection(tags(resend))
    summary("full resend to spectator", resend)
    partial = r.ref.writes[EXTRA]
    summary("partial resend to new peer", partial)
    body, _ = split_notice(partial, 98)
    assert body.startswith(frame("NewConnection", connection_id=98))
    assert resend.startswith(body[len(frame("NewConnection", connection_id=98)) :])
    other.frame(partial)
    assert other.status == (7, []) and not other.local
    assert not v.frame(resend) and v.status == (2, sorted(order)) and not v.local
    v.rings(order)
    for _ in range(40):
        assert not r.step() and r.live == {HOST: 89, VISITOR: 96}
        assert state(r.ref) == (2, sorted(order))
    assert not v.frame(ticks=40) and v.status == (2, sorted(order))
    v.rings(order)
    return packet, opening_draw


def refused(r, v, packet, cid, *, split):
    summary("mid-match handshake", packet)
    assert r.callback == [(cid, 2)] and r.live == {HOST: 89}
    assert frames(packet)[0] == {"NewConnection": {"connection_id": cid}}
    assert not ({"TurnInfo", "GameStateInfo", "FunctionFire"} & set(tags(packet)))
    assert tags(packet).count("TurnModeInfo") == int(r.seed == 4)
    assert "TurnModeInfo" in tags(r.host) and "TurnInfo" not in tags(r.host)
    prefix, notice = split_notice(packet, cid)
    if split:
        v.frame(prefix)
        assert v.status == (0, []) and not v.local
        v.rings([])  # diagnostic only, outside a playable state
        assert not v.frame(notice)
    else:
        v.frame(packet)
    assert v.status == (7, []) and not v.local and v.cid == cid


def mid_match(r):
    v = r.visitor()
    assert not r.step(host=START_GAME)
    order = opening(r.host)
    assert not r.step(accept=True) and r.live[VISITOR] == 97
    packet = r.step(visit=v.uplink)
    assert state(r.ref) == (2, sorted(order))
    refused(r, v, packet, 97, split=True)
    other = r.visitor()
    refused(r, other, packet, 97, split=False)


def reconnect(r):
    """Real visitor assigned to a team, then a clean reconnect from the same IP."""
    v = r.visitor()
    ask = v.frame(r.step(accept=True, visit=v.uplink))
    assert r.live[VISITOR] == 96 and v.mode == 1
    assert not v.frame(r.step(visit=ask)) and v.local == [97]
    packet = r.step(host=START_GAME)
    turns = opening(packet)
    assert len(turns) == 3
    assert not v.frame(packet) and v.status == (2, sorted(turns))
    owned = [
        e["TurnInfo"]["soldier_id"]
        for e in frames(packet)
        if e.get("TurnInfo", {}).get("player_id") == 97
    ]
    assert owned == [99]
    leave = v.leave()
    assert leave == frame("ConnectionRemoved", connection_id=96, reason=None)
    assert r.step(visit=leave) == leave
    summary("departure seen by host", r.host)
    assert state(r.ref) == (2, sorted(set(turns) - set(owned))) and r.live == {HOST: 89}
    new = r.visitor()
    fresh_id = r.ref.u32(LINUX)
    assert fresh_id == {4: 101, 77: 103}[r.seed]
    packet = r.step(accept=True, visit=new.uplink)
    refused(r, new, packet, fresh_id, split=False)


def crossed(r, same_tick):
    """The stream enters the broadcast set at start, before admission."""
    v = r.visitor()
    hello = v.uplink
    assert not r.step() and not v.frame()
    packet = r.step(accept=True, host=START_GAME, visit=hello if same_tick else b"")
    assert state(r.ref)[0] == 2
    if same_tick:
        assert r.live == {HOST: 89} and r.tick == 6
        expected_calls = [[89, 31], [96, 4]]
        expected_callbacks = [(97, 2), (96, 2)]
        assert r.calls == (expected_calls if r.seed == 4 else expected_calls[::-1])
        assert r.callback == (
            expected_callbacks if r.seed == 4 else expected_callbacks[::-1]
        )
        prefix, notice = split_notice(packet, 96)
        assert tags(prefix).count("TurnModeInfo") == {4: 2, 77: 0}[r.seed]
        assert (len(tags(prefix)), len(prefix)) == {4: (86, 5987), 77: (61, 4414)}[
            r.seed
        ]
    else:
        check_opening(r, packet)
        prefix, notice = packet, r.step(visit=hello)
        assert r.live == {HOST: 89} and r.callback == [(96, 2)]
        assert r.tick == 7 and r.calls == [[96, 4]]
        split_notice(notice, 96)
        assert not ({"GameStateInfo", "TurnInfo"} & set(tags(notice)))
    summary("before removal", prefix)
    summary("deferred bytes", notice)
    order = opening(prefix)
    assert len(order) == 2 and state(r.ref) == (2, sorted(order))
    assert v.mode == 0 and not v.has_id and not v.local
    v.frame(prefix)
    assert v.status == (2, [order[-1]]) and v.has_id == int(same_tick)
    assert not v.local and (not same_tick or v.cid == 96)
    assert [row[3] for row in v.seen if row[0] == 30] == [0]
    assert [row[2] for row in v.seen if row[0] == 47] == [[order[-1]]] * tags(
        prefix
    ).count("TurnModeInfo")
    assert v.mode == int("TurnModeInfo" in tags(prefix))
    both = v.mode == 1
    visible = order if both else order[-1:]
    closing = order[:1] if both else []
    first = v.rings(visible, closing)
    opening_draw = v.last_draw
    assert not v.frame()
    v.rings(visible, closing, first)
    # Artificial time gap before delivery, not 40 ticks of server acceptance.
    assert not v.frame(ticks=39)
    v.rings(visible, closing, first)
    v.frame(notice)
    assert v.status == (7, [order[-1]]) and v.cid == 96 and not v.local
    # Counterfactual delivery of the exact same stream in one process() call.
    joined = r.visitor()
    assert joined.uplink == hello and not joined.frame()
    joined.frame(prefix + notice)
    assert joined.status == v.status and joined.mode == v.mode and joined.cid == 96
    assert any(row[0] == 6 and row[1] == 2 for row in joined.seen)
    assert not joined.local
    return prefix, opening_draw


def run(path, seed):
    counts = Counter()

    def room(case, *args):
        gc.collect()
        print("CASE", case.__name__, seed, *args)
        counts.update(rooms=1)
        return case(Room(path, seed, counts), *args)

    room(mid_match)
    room(reconnect)
    control, control_draw = room(delayed_join)
    race, race_draw = room(crossed, False)
    assert race == control, "opening streams must match byte for byte"
    # The first draw's clock, transform and arcs agree. The timer maps
    # intentionally differ and are checked separately by Visitor.rings().
    assert race_draw == control_draw, "first draw must still be identical"
    print("identical opening bytes and first draw", sha256(race).hexdigest())
    room(crossed, True)
    assert (counts["rooms"], counts["server_steps"], counts["client_process"]) == (
        5,
        77,
        27,
    )
    assert (counts["draws"], counts["arcs"]) == (10, 54 if seed == 4 else 45)
    print("seed", seed, "pairs", dict(counts))
    return counts


def check_absent_id(path):
    v = Visitor(path, Counter())
    a, b = v.ref, v.player
    assert assigned_id(a) == assigned_id(b) == (0, None)
    print("unassigned words", a.u32(a.conn + 4), b.u32(b.conn + 4))
    for guest, unused in ((a, 0x9BAD1234), (b, 0xEEF87654)):
        guest.wr(guest.conn + 4, pack("<I", unused))
    assert not v.frame() and not v.has_id and v.cid is None

    # The original ConnectedToServer handler sets the tag even for id zero.
    event = a.alloc(72)
    a.wr(event, pack("<QI", (1 << 63) | 7, 0))
    a.invoke(0x459950, a.conn, event)
    assert assigned_id(a) == (1, 0)
    assert assigned_id(a) != assigned_id(b)
    b.wr(b.conn, pack("<II", 1, 0))
    assert not v.frame() and v.has_id and v.cid == 0
    b.wr(b.conn + 4, pack("<I", 1))
    try:
        v.frame()
    except AssertionError as exc:
        assert exc.args == ([(6, 0, 1)],), exc
    else:
        raise AssertionError("ignored a changed assigned ID")
    b.wr(b.conn, pack("<I", 2))
    try:
        assigned_id(b)
    except AssertionError as exc:
        assert exc.args == (("connection id tag", 2),), exc
    else:
        raise AssertionError("accepted an invalid ID discriminant")
    print("unassigned payload ignored, assigned change and invalid tag rejected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument(
        "--player",
        type=Path,
        required=True,
        help="Unstripped Linux x86-64 player library",
    )
    parser.add_argument(
        "--seed", type=int, choices=OPENINGS, help="Run one of the two hash inputs only"
    )
    args = parser.parse_args()
    if not args.player.is_file():
        parser.error(f"Player library not found: {args.player}")
    path = args.player.resolve()
    player_sha = sha256(path.read_bytes()).hexdigest()
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux reference", SHA256, "player", player_sha)
    if args.negative:
        check_absent_id(path)
    total = Counter()
    for seed in OPENINGS if args.seed is None else [args.seed]:
        total.update(run(path, seed))
    assert sha256(path.read_bytes()).hexdigest() == player_sha, (
        "Player library changed during the run"
    )
    print("MATCHED pairs", dict(total))


if __name__ == "__main__":
    main()
