#!/usr/bin/env python3
"""Compare the first simultaneous turn in two Linux rooms with two peers each.

Run fresh joins, a switch after both joins, and a switch plus start in one
server tick. Each side moves its own wire bytes in memory. Inject only the
listener and connection boundary, time, entropy, local requests and Godot
calls. Observe the live turn selection, draw operations and argument bits.
"""

import argparse
import gc
import json
import math
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

if not __debug__:
    raise SystemExit("ring_room_opening requires assertions. Run without -O or -OO.")

from unicorn import UC_HOOK_CODE

from bot_setup_delivery import install
from game_client_oracle import ALLOCATION, HIGH, START
from linux_oracle import LinuxOracle, REF_DIR, SHA256, emu
from player_machine import DI, DX, SI, client_process_entry
from result_authority import CLIENTS, FD, GUEST, LEADER, V6, frames, get
from result_authority_player import (
    BuiltPeer,
    BuiltRoom,
    OriginalPeer,
    OriginalRoom,
    PEER_KEYS,
    TCP,
    subscriber_maps,
)
from ring_draw_lifetime import (
    ARC_OPS,
    POLY_OPS,
    Mirror,
    Original,
    TICK,
    fl,
    observe_clock,
    timers,
)

HELLO = {"NewConnectionRequest": {"major_version": "2.0", "minor_version": "60"}}
MODE = {"TurnModeChangeRequest": {}}
GO = {"GameStartRequest": {}}
SETUP = {"GameStateInfo": {"game_state": "Setup"}}
WAIT = {"GameStateInfo": {"game_state": "WaitingForFunctions"}}
BOTH = {"TurnModeInfo": {"turn_mode": "SimultaneousTurns"}}
SEQUENTIAL = {"TurnModeInfo": {"turn_mode": "SequentialTurns"}}
REST = 4_000_000  # ns after each client tick
SEEDS = ((4, 78901), (4, 45678), (77, 78901), (77, 45678))
# Guest accept, mode request at server, start request at server.
CASES = {"fresh": (6, 4, 10), "switch": (1, 6, 8), "same": (1, 6, 6)}


class OriginalLink(OriginalPeer):
    # Ring normally builds a disconnected client. Insert a connected peer
    # at the same point in its cooperative constructor chain.
    def __init__(self, seed, level, profile, *, trace_queue):
        super().__init__(self.key)


class Reference(Original, OriginalLink):
    def __init__(self, key):
        self.key = key
        super().__init__()
        assert self.rd(self.owner + 0x1F8, 72) == self.rd(self.client, 72)
        self.client = self.owner + 0x1F8
        self.handler = self.client + 8
        self.turn = self.registry[12][3] + ALLOCATION
        self.decode, self.qadd = self.rq(0x9BAFB0), 0x3D3530
        self.process, self.args = 0x518400, (self.client,)
        observe_clock(self)
        observe_client(self)
        install(self)


class PlayerLink(BuiltPeer):
    def __init__(self, path, seed):
        super().__init__(path, self.key)


class Player(Mirror, PlayerLink):
    def __init__(self, path, key):
        self.key = key
        super().__init__(path)
        assert not self.legacy, "expected the dynamic two-array polygon API"
        self.timer, self.turn = START, self.managers[13]
        self.process, receiver = client_process_entry(self)
        self.args = (self.client,) if receiver == DI else (self.alloc(12), self.client)
        observe_clock(self)
        observe_client(self)
        self.uc.ctl_flush_tb()


class Server(OriginalRoom):
    def __init__(self, first, second):
        super().__init__(second, first=first)
        install(self)

    def process_events(self):
        self.invoke(0x3D3630, self.handler)


def pending(m):
    p, n = unpack("<2Q", m.rd(m.gsm + 80, 16))
    assert n <= 2, n
    return m.rd(m.gsm + 288, 1)[0], tuple(sorted(m.u32(p + 4 * i) for i in range(n)))


def state(m):
    data = m.rq(m.turn + 24) + ALLOCATION
    mode = m.rd(data + 88, 1)[0]
    selected = []
    for p in LinuxOracle.buckets(m, data + 40, 40):
        base, n, index = unpack("<3Q", m.rd(p + 16, 24))
        assert index < n <= 4
        selected.append((m.u32(p), m.u32(base + 4 * index)))
    return mode, tuple(sorted(selected)), *pending(m)


def observe_client(m):
    ref = isinstance(m, Reference)
    remote = 0x3E2830 if ref else m.remote
    change = 0x4780C0 if ref else m.pick("::GraphwarGameStateManager>::set_state")
    select = (
        0x4628D0 if ref else m.pick("::GraphwarTurnData>::get_current_turn_soldiers")
    )
    m.seen, m.waiting, m.current = [], [], []

    def capture(u, pc, *_):
        if pc == remote:
            assert m.u32(m.stream + 16) == 1
            assert u.reg_read(SI) == m.conn + 56 and u.reg_read(DX) == m.conn + 64
            m.seen.append((m.rq(u.reg_read(DI)) - HIGH, state(m)))
        elif pc == change and u.reg_read(SI) & 255 == 2:
            assert u.reg_read(DI) == m.gsm
            m.waiting.append((len(m.seen) - 1, state(m)))
        elif pc == select:
            assert u.reg_read(SI) == m.rq(m.turn + 24) + ALLOCATION
            if m.waiting and not m.current:
                m.current.append((len(m.seen) - 1, state(m)))

    for pc in (remote, change, select):
        m.uc.hook_add(UC_HOOK_CODE, capture, begin=pc, end=pc)


def observe_server(m):
    ref = isinstance(m, OriginalRoom)
    m.turn = m.managers[13] if ref else m.manager("turn_manager")
    m.effects = []

    def capture(u, pc, size, method):
        receiver = m.turn if method in ("next_turn", "send_all_info_events") else m.gsm
        assert u.reg_read(DI) == receiver, method
        arg = None
        if method == "handle_new_connection_event":
            event = u.reg_read(SI)
            assert m.rq(event) == HIGH + 5
            arg = m.u32(event + 8)
        elif method == "set_state":
            arg = u.reg_read(SI) & 255
        m.effects.append((method, arg, state(m)))

    for addr, owner, method in (
        (0x476730, "GraphwarGameStateManager", "request_turn_mode_change"),
        (0x46F690, "GraphwarGameStateManager", "start_game"),
        (0x463DA0, "GraphwarTurnManager", "next_turn"),
        (0x4780C0, "GraphwarGameStateManager", "set_state"),
        (0x462FE0, "GraphwarTurnManager", "send_all_info_events"),
        (0x477140, "GraphwarGameStateManager", "handle_new_connection_event"),
    ):
        pc = addr if ref else m.pick(f"::{owner}>::{method}")
        m.uc.hook_add(UC_HOOK_CODE, capture, method, begin=pc, end=pc)

    if not ref:
        # The reference Server already records both hooks. Keep the global
        # write order across recipients in addition to per-socket bytes.
        m.calls, m.attempts = [], []

        def inbound(u, *_):
            m.calls.append([u.reg_read(DI), m.rq(u.reg_read(SI)) - HIGH])

        def outbound(u, *_):
            m.attempts.append((m.u32(u.reg_read(DI)), m.rd(u.reg_read(SI), 72)))

        write = m.pick(f"::GraphwarStreamBuffer>::write_event::<{TCP}>")
        request = m.pick(
            f"::GraphwarRemoteEventHandler>::handle_client_remote_event::<{TCP}>"
        )
        for pc, callback in ((request, inbound), (write, outbound)):
            m.uc.hook_add(UC_HOOK_CODE, callback, begin=pc, end=pc)
    m.uc.ctl_flush_tb()


def tag(event):
    return int.from_bytes(event[:8], "little") - HIGH


def pump(m, raw, actions):
    assert not m.bufs.get(FD)
    m.delivered.clear()
    m.writes.clear()
    m.seen.clear()
    m.bufs[FD] = raw
    for action in actions:
        data = json.dumps(action, separators=(",", ":")).encode()
        src, dest = m.alloc(len(data)), m.alloc(72)
        m.wr(src, data)
        m.invoke(m.decode, dest, src, len(data))
        assert HIGH <= m.rq(dest) < HIGH + 74
        m.invoke(m.qadd, m.queue + ALLOCATION, dest)

    def elapsed():
        return m.rq(m.tick + 16) * 10**9 + m.u32(m.tick + 24)

    due = elapsed() + TICK
    m.timer = START + due + REST
    m.invoke(m.process, *m.args)
    assert elapsed() == due
    assert not m.bufs.get(FD) and m.rq(m.queue + 48) == m.rq(m.queue + 72) == 0
    assert m.rq(m.gsm - 8) == m.rq(m.conn - 8) == m.u32(m.stream + 16) == 0
    assert m.u32(m.stream + 24) == FD and len(m.seen) == len(frames(raw))
    local, n = unpack("<2Q", m.rd(m.local + 8, 16))
    assert n <= 4
    ids = [m.u32(local + 4 * i) for i in range(n)]
    return dict(
        up=m.writes.get(FD, b""),
        dispatch=m.seen,
        waiting=m.waiting,
        current=m.current,
        state=state(m),
        tick=m.u32(m.tick + 64),
        local=ids,
        queue=list(map(tag, m.delivered)),
    )


def draw(m, pos, turns, local, fired, begin):
    m.clock_calls.clear()
    m.ops.clear()
    m.views, m.fractional, m.trig = [], [], []
    snap = m.render(None)
    [view], [f] = m.views, m.fractional
    assert m.clock_calls == [m.timer]
    assert math.isclose(
        fl(f), m.u32(m.tick + 64) + REST / TICK, rel_tol=0, abs_tol=1e-12
    )
    active = set(turns.values())
    assert pending(m)[1] == tuple(sorted(snap["pending"]))
    assert set(snap["pending"]) == active - fired.keys()
    table = dict(timers(m))
    assert table.keys() == (set(pos.values()) - active) | fired.keys()
    assert all(value == fired.get(sid, begin or f) for sid, value in table.items())

    order, arcs = snap["order"], snap["arcs"]
    assert order in ("aaapppaaa", "aaaaaappp")
    assert len(arcs) == 6 and len(snap["arrows"]) == 3 and len(m.trig) == 9
    assert m.ops == [("end", 0)] + sum(
        (ARC_OPS if op == "a" else POLY_OPS for op in order), []
    )
    visible = []
    for i in (0, 3):
        sid = pos[tuple(arcs[i][:2])]
        visible.append(sid)
        assert (local == sid) == (order[i + 3 : i + 6] == "ppp")
        for arc in arcs[i : i + 3]:
            assert pos[tuple(arc[:2])] == sid
            lo, hi = unpack("<ff", pack("<II", *arc[3:5]))
            age = fl(f) - fl(fired[sid]) if sid in fired else 0
            expected = min(math.pi / 6 + age / 60, 1.0733774899765125)
            assert abs((hi - lo) / 2 - expected) < 1e-6, (sid, lo, hi, expected)
            # At this cadence the first full coverage is the 32nd tick
            # after submission. Use the angle threshold, as the difference
            # between two fractional ticks need not be an exact integer.
            assert (hi - lo >= math.tau / 3) == (age >= 10 * math.pi), (
                sid,
                lo,
                hi,
                age,
            )
    assert set(visible) == active
    # Keep actual draw order. Only normalize the three sincos evaluations
    # within one arrow, which can be scheduled differently by the compiler.
    arrows = []
    for i, poly in enumerate(snap["arrows"]):
        trig = m.trig[3 * i : 3 * i + 3]
        assert len(set(trig)) == 3
        if isinstance(m, Reference):
            assert poly["args"][3] == trig[0]
        arrows.append((poly["points"], poly["rgba"], sorted(trig)))
    return dict(
        fraction=f,
        view=view,
        starts=table,
        order=order,
        ops=m.ops,
        arcs=arcs,
        arrows=arrows,
    )


def compare(label, a, b):
    assert a.keys() == b.keys(), label
    for key, value in a.items():
        assert value == b[key], (label, key, value, b[key])
    return a


def positions(rows):
    # A soldier can move repeatedly during setup. Use its last position.
    out = {}
    for row in rows:
        if "PosInfo" in row:
            p = row["PosInfo"]
            out[p["entity_id"]] = unpack("<II", pack("<ff", p["pos_x"], p["pos_y"]))
    assert len(out) == len(set(out.values())) == 4
    return {xy: sid for sid, xy in out.items()}


def indices(rows, key):
    return [i for i, row in enumerate(rows) if key in row]


def check_opening(ref, events, players, soldiers, channels, case, trace):
    assert ref.writes[LEADER] == ref.writes[GUEST]
    rows = frames(ref.writes[LEADER])
    order = tuple(fd for fd, event in ref.attempts)
    assert set(order[:2]) == set(CLIENTS) and order == order[:2] * len(rows)
    wait = rows.index(WAIT)
    assert indices(rows, "GameStateInfo") == [wait]
    assert indices(rows, "TurnInfo") == [wait - 3, wait - 2]
    assert indices(rows, "EndOfTurnInfo") == [wait - 1]
    modes = indices(rows, "TurnModeInfo")
    assert modes[:-1] == ([0] if case == "same" else []) and modes[-1] > wait
    assert all(rows[i] == BOTH for i in modes)
    assert not any(indices(rows, k) for k in ("ConnectionRemoved", "NewConnection"))
    for key, n in (("SoldierInfo", 4), ("PlayerInfo", 2)):
        loc = indices(rows, key)
        assert len(loc) == n and min(loc) > wait
    turns = {
        a["player_id"]: a["soldier_id"]
        for a in (e["TurnInfo"] for e in rows if "TurnInfo" in e)
    }
    assert len(set(turns.values())) == 2 and set(turns) == set(players.values())
    assert all(soldiers[sid] == pid for pid, sid in turns.items())
    pos = positions(rows[:wait])
    assert pos == positions(rows) and set(pos.values()) == set(soldiers)

    # One temporary connection, an immediate removal, and another removal
    # after the state change. Neither removal reaches a real connection.
    [sync] = indices(events, "NewConnection")
    first, second = indices(events, "ConnectionRemoved")
    ident = get(events, "NewConnection")["connection_id"]
    assert ident not in channels.values() and first == sync + 1
    assert first < indices(events, "TurnInfo")[0] < events.index(WAIT) < second
    assert all(
        events[i]["ConnectionRemoved"]["connection_id"] == ident
        for i in (first, second)
    )
    assert [
        e
        for e in events
        if not e.keys() & {"Tick", "NewConnection", "ConnectionRemoved"}
    ] == rows
    methods = [e[0] for e in ref.effects]
    expected = ["start_game", "next_turn", "set_state"]
    if case == "same":
        expected.insert(0, "request_turn_mode_change")
    assert methods[:-2] == expected and ref.effects[-3][1] == 2
    assert sorted(methods[-2:]) == [
        "handle_new_connection_event",
        "send_all_info_events",
    ]
    selected = tuple(sorted(turns.items()))
    for method, arg, snapshot in ref.effects[-2:]:
        if method == "handle_new_connection_event":
            assert arg == ident
        assert snapshot == (1, selected, 2, tuple(sorted(turns.values())))
    if trace:
        print("server calls", ref.effects)
        print("server queue", sync, first, events.index(WAIT), second)
        print("players", players, "turns", turns)
    print(
        "opening recipients",
        order[:2],
        "wire",
        {
            name: indices(rows, name)
            for name in (
                "TurnInfo",
                "EndOfTurnInfo",
                "GameStateInfo",
                "TurnModeInfo",
                "SoldierInfo",
                "PlayerInfo",
            )
        },
    )
    return wait, turns, pos


def split_after_wait(raw, wait):
    offset = 0
    for _ in range(wait + 1):
        offset += 2 + int.from_bytes(raw[offset : offset + 2], "big")
    prefix, tail = raw[:offset], raw[offset:]
    assert frames(prefix)[-1] == WAIT and BOTH in frames(tail)
    return prefix, tail


def server_step(ref, player, now, accept, up):
    ref.effects.clear()
    player.effects.clear()
    player.calls.clear()
    player.attempts.clear()
    origin = ref.step(now, accept=accept, receive=list(up[0].items()))
    events = player.step_wire(now, accept, up[1])
    assert (
        not origin["closed"]
        and not any(ref.bufs.values())
        and not any(player.bufs.values())
    )
    assert origin["ids"] == player.u32(player.ident)
    assert origin["dispatch"] == player.calls and origin["stream"] == events, now
    assert ref.effects == player.effects and state(ref) == state(player), now
    assert ref.writes == player.writes, now
    writes = [(fd, tag(e)) for fd, e in ref.attempts]
    assert writes == [(fd, tag(e)) for fd, e in player.attempts], now
    assert len(writes) == sum(len(frames(data)) for data in ref.writes.values())
    return events


def match(path, seed, case, trace):
    a, b = seed
    print("Case", case, "server keys", a, b)
    rooms = ref, player = Server(a, b), BuiltRoom(path, b, first=a)
    for m in rooms:
        observe_server(m)
    assert subscriber_maps(ref) == subscriber_maps(player)
    peers = {}
    for fd, key in zip(CLIENTS, PEER_KEYS.values(), strict=True):
        peer, mirror = Reference(key), Player(path, key)
        assert subscriber_maps(peer) == subscriber_maps(mirror)
        assert peer.writes == mirror.writes and frames(peer.writes[FD]) == [HELLO]
        peers[fd] = (peer, mirror)

    guest, mode, opening = CASES[case]
    join = {LEADER: 1, GUEST: guest}
    fire = opening + 45
    channels, players, soldiers, starts = {}, {}, {}, {}
    fired = {fd: {} for fd in CLIENTS}
    held = [b"", b""]
    count = Counter()
    digest = sha256()
    for now in range(1, fire + 36):
        accept = [
            (fd, "127.0.0.1" if fd == LEADER else V6)
            for fd in CLIENTS
            if now == join[fd]
        ]
        up = [
            {
                fd: pair[i].writes[FD]
                for fd, pair in peers.items()
                if now >= join[fd] and pair[i].writes
            }
            for i in range(2)
        ]
        assert up[0] == up[1]
        events = server_step(ref, player, now, accept, up)
        for kind, group in (("up", up[0]), ("down", ref.writes)):
            for fd, raw in sorted(group.items()):
                count[kind] += len(frames(raw))
                count[kind + "_bytes"] += len(raw)
                digest.update(pack("<4I", now, kind == "up", fd, len(raw)) + raw)
        if now == mode:
            assert frames(up[0][LEADER]) == ([MODE, GO] if case == "same" else [MODE])
            assert ref.effects[0] == ("request_turn_mode_change", None, (0, (), 1, ()))
            if case != "same":
                assert set(ref.writes) == {fd for fd in CLIENTS if now >= join[fd]}
                assert all(frames(raw) == [BOTH] for raw in ref.writes.values())
        if now == opening:
            assert frames(up[0][LEADER])[-1] == GO
            wait, turns, pos = check_opening(
                ref, events, players, soldiers, channels, case, trace
            )
            shooter = turns[players[LEADER]]
        if now in (fire - 2, fire):
            update = {
                "FunctionInfo": {
                    "owner_id": shooter,
                    "function": "0",
                    "corrected_function": None,
                }
            }
            shot = {"FunctionFire": {"soldier_id": shooter}}
            assert (
                frames(ref.writes[LEADER])
                == frames(ref.writes[GUEST])
                == [shot if now == fire else update]
            )
        for fd, pair in peers.items():
            if now < join[fd]:
                continue
            data = [room.writes.get(fd, b"") for room in rooms]
            if fd == GUEST and case == "same":
                # Withhold the suffix after the waiting frame for exactly one tick.
                if now == opening:
                    for i, raw in enumerate(data):
                        data[i], held[i] = split_after_wait(raw, wait)
                elif now == opening + 1:
                    data = [tail + raw for tail, raw in zip(held, data, strict=True)]
                    held = [b"", b""]
            assert data[0] == data[1]
            rows = frames(data[0])
            assert len(indices(rows, "FunctionFire")) == int(now == fire)
            assert not indices(rows, "FunctionPoints")
            if now == join[fd]:
                channels[fd] = get(rows, "NewConnection")["connection_id"]
                expected = BOTH if case == "fresh" and fd == GUEST else SEQUENTIAL
                assert SETUP in rows and expected in rows
            for row in rows:
                if "PlayerInfo" in row:
                    p = row["PlayerInfo"]
                    if p["connection_id"] == channels[fd]:
                        assert players.setdefault(fd, p["player_id"]) == p["player_id"]
                if "SoldierInfo" in row:
                    p = row["SoldierInfo"]
                    assert (
                        soldiers.setdefault(p["soldier_id"], p["player_id"])
                        == p["player_id"]
                    )
            actions = []
            if fd == LEADER:
                if now == mode - 1:
                    actions.append(MODE)
                if now == opening - 1:
                    actions.append(GO)
                if now == fire - 3:
                    actions.append(
                        {
                            "FunctionUpdateRequest": {
                                "player_id": players[fd],
                                "function": "0",
                            }
                        }
                    )
                if now == fire - 1:
                    actions.append({"FunctionFireRequest": {"player_id": players[fd]}})
            label = (case, seed, now, fd)
            step = compare(
                label,
                *(pump(m, raw, actions) for m, raw in zip(pair, data, strict=True)),
            )
            count["dispatch"] += len(step["dispatch"])
            count["client_queue"] += len(step["queue"])
            s = step["state"]
            assert s[2:] == pending(ref), (label, s)
            assert s[0] == int(now >= mode)
            if now == opening:
                selected = tuple(sorted(turns.items()))
                assert step["waiting"] == [(wait, (1, selected, 1, ()))]
                assert step["current"] == [(wait, (1, selected, 2, ()))]
                assert step["dispatch"][wait] == (30, step["waiting"][0][1])
                assert s == (1, selected, 2, tuple(sorted(turns.values())))
                if case == "same" and fd == GUEST:
                    assert len(step["dispatch"]) == wait + 1
                else:
                    assert step["dispatch"][wait + 1][1] == s
                if trace:
                    print("client", fd, step["waiting"], step["current"], "after", s)
            if now < opening:
                continue
            assert set(step["local"]) == {players[fd]}
            if now == fire:
                fired[fd][shooter] = unpack(
                    "<Q", pack("<d", step["tick"] + REST / TICK)
                )[0]
            args = pos, turns, turns[players[fd]], fired[fd], starts.get(fd)
            frame = compare(label, *(draw(m, *args) for m in pair))
            starts.setdefault(fd, frame["fraction"])
            count.update(
                draws=1,
                idle=int(now < fire),
                arcs=len(frame["arcs"]),
                arrows=len(frame["arrows"]),
            )
            if trace and now in (opening, fire - 1, fire, fire + 16, fire + 35):
                print(
                    "draw",
                    now,
                    fd,
                    fl(frame["fraction"]),
                    "pending",
                    s[-1],
                    "starts",
                    frame["starts"],
                )
    assert not any(held) and count["dispatch"] == count["down"]
    assert count["draws"] == 162 and count["idle"] == 90
    print("Matched", dict(count), "stream sha256", digest.hexdigest())
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--player",
        type=Path,
        required=True,
        help="Unstripped Linux x86-64 player library",
    )
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    player = args.player.resolve()
    if not player.is_file():
        parser.error(f"Player library not found: {player}")
    data = player.read_bytes()
    if (
        data[:7] != b"\x7fELF\x02\x01\x01"
        or data[16:20] != pack("<HH", 3, 62)
        or b".symtab\0" not in data
    ):
        parser.error("Expected an unstripped Linux x86-64 shared library")
    digest = sha256(data).hexdigest()
    del data
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux reference", SHA256, "player", digest)
    total = Counter()
    for seed in SEEDS:
        for case in CASES:
            total.update(match(player, seed, case, args.trace))
            gc.collect()
    assert sha256(player.read_bytes()).hexdigest() == digest, (
        "player changed during run"
    )
    assert total == Counter(
        up=144,
        up_bytes=5568,
        down=2600,
        down_bytes=168004,
        dispatch=2600,
        client_queue=4764,
        draws=1944,
        idle=1080,
        arcs=11664,
        arrows=5832,
    ), total
    print("Matched 12 room pairs", dict(total))


if __name__ == "__main__":
    main()
