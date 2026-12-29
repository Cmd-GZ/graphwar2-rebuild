#!/usr/bin/env python3
"""Bound the three execution windows with entity removals on the frozen corpus.

Inject positions, life, deadlines, game state, clocks and process IDs. Run a
scripted Linux TCP room at the selected instants and feed its framed output
to a continuous client. This is a witness built after inspecting the records,
not a reconstruction of the historical socket stream or a prefire score.
"""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_CODE

from bot_setup_delivery import install as persistent
from id_maker_oracle import LINUX
from legacy_room import HANDLER
from linux_oracle import LinuxOracle
import removal_replays as raw_replays
import replay_confirmation_guest as guest
import replay_confirmation_order as model
from player_machine import DI, SI, SP, player_elf_machines
from result_authority import frames
from result_authority_player import OriginalRoom
from room_recorder_pair import RecorderRoom, calls, files
from server_connection_oracle import frame
from turn_missing_team import HELLO, V4, V6


BEFORE = {"PlayerInfo", "TeamInfo", "SoldierInfo", "LifeInfo", "PosInfo"}
AFTER = {"EntityRemoved", "RemoveTeam", "LifeInfo", "EffectInfo"}
PING = frame("TickRequest")


@dataclass
class Case:
    win: model.Window
    player: int
    soldiers: list
    fields: dict
    rows: list
    effects: dict
    tick: int


def same_record(a, b):
    """Require the same JSON field types, including booleans and signed zeros."""
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(
        b, sort_keys=True, allow_nan=False
    )


def selected(blob, start, end, *, synthetic=False):
    """Require the actual exit. Only the controlled recorder saves at end + 1."""
    previous = None
    result = []
    lines = gzip.decompress(blob).splitlines(keepends=True)
    for index, line in enumerate(lines):
        row = json.loads(line)
        ((tag, value),) = row["event"].items()
        t = row["tick"]
        assert type(t) is int
        if previous is None:
            if (
                t == start
                and tag == "GameStateInfo"
                and value["game_state"] == "ExecutingResults"
            ):
                previous = t
            continue
        if tag == "GameStateInfo":
            # The last event can share the exit tick on the frozen recording.
            state = value.get("game_state")
            assert state and state != "ExecutingResults" and t == end + int(synthetic)
            if synthetic:
                assert state == "EndingGame" and index == len(lines) - 1
            return result
        assert previous <= t <= end
        previous = t
        if tag in AFTER:
            result.append(line)
        else:
            # The recordings also contain a turn counter. These controlled
            # clients never receive it or any other unrelated event here.
            assert not synthetic and tag == "TurnCountInfo", "unexpected execution row"
    raise AssertionError("missing execution window or exit")


def recorded(blob, start, end, setup):
    """Check the controlled recorder's full envelope before taking the projection."""
    rows = selected(blob, start, end, synthetic=True)
    expected = [
        {"tick": start - 1, "event": event}
        for event in frames(guest.matrix.START + setup)
    ]
    expected.append({"tick": start, "event": frames(guest.EXEC)[0]})
    lines = gzip.decompress(blob).splitlines()
    assert len(lines) == len(expected) + len(rows) + 1
    assert same_record([json.loads(x) for x in lines[: len(expected)]], expected)
    return rows


def phases(events):
    """Include windows without activations and split equal-clock exits by file order."""
    for a, b, c in raw_replays.windows(events):
        stop = next((i for i in range(b + 1, c) if events[i][1] == "GameStateInfo"), c)
        active = any(k == "FunctionActive" for _, k, _ in events[a:b])
        body = Counter(k for _, k, _ in events[b + 1 : stop])
        tail = any(k == "EntityRemoved" for _, k, _ in events[stop:c])
        state = None if stop == c else events[stop][2]["game_state"]
        yield events[b][0], active, body, tail, state


def census(root):
    totals, tags, hits = Counter(), Counter(), set()
    files = model.hc.snapshot(root)
    for path in files:
        for start, active, body, tail, state in phases(list(raw_replays.read(path))):
            hit = bool(body["EntityRemoved"])
            totals[active, hit, tail, state is None] += 1
            if hit:
                assert state == "EndingGame" and body["TurnCountInfo"] == 1
                assert (path.name, start) not in hits
                hits.add((path.name, start))
                tags.update(body)
    assert len(files) == 401 and totals == {
        (True, False, False, False): 1041,
        (True, False, True, False): 18,
        (True, False, False, True): 18,
        (False, False, False, False): 8,
        (True, True, False, False): 3,
    }
    assert tags == dict(
        EntityRemoved=16, RemoveTeam=9, EffectInfo=6, LifeInfo=3, TurnCountInfo=3
    )
    print(
        "all windows",
        totals.total(),
        "execution removals",
        len(hits),
        "rows",
        dict(tags),
    )
    return hits


def samples(root, joined):
    cases = {}
    games = model.load(root, joined)
    hits = census(root)
    for name, group in games.items():
        for w in group:
            if not w.removals:
                continue
            hits.remove((name, w.start))
            r, p = w.removals[0]
            assert (
                not w.cut
                and w.start <= r < w.end
                and all(t == r for t, _ in w.removals)
            )
            ids = {i for _, i in w.removals}
            kids = sorted(ids - {p})
            assert kids == [p + 1, p + 2] and all(
                s.kind == "L" and s.key in kids for s in w.slots
            )
            assert r - w.start not in cases
            path = root / name
            data = {}
            for t, k, v in model.pc.read(path):
                if t >= w.start:
                    break
                eid = v.get("entity_id", v.get("soldier_id", v.get("player_id")))
                if eid in ids and k in BEFORE:
                    data[k, eid] = v
            assert len(data) == 10 and data["PlayerInfo", p]["connection_id"] == p - 1
            for i in kids:
                assert (
                    data["SoldierInfo", i]["player_id"] == p
                    and data["LifeInfo", i]["alive"] is True
                )
            raw = selected(path.read_bytes(), w.start, w.end)
            effects = defaultdict(list)
            for line in raw:
                value = json.loads(line)["event"].get("EffectInfo")
                if value:
                    assert value["effect_type"] == "DeathEffect"
                    effects[value["start_tick"] - r].append(value["effect_id"])
            for a, b in effects.values():
                assert a + 1 == b
            cases[r - w.start] = Case(w, p, kids, data, raw, dict(effects), r)
    assert not hits and set(cases) == {0, 91, 579}
    for offset, due, effects, n in [
        (91, [397, 475], {0}, 11),
        (579, [242, 335], set(), 11),
        (0, [238], {0, 14}, 12),
    ]:
        c = cases[offset]
        assert [s.due - c.win.start for s in c.win.slots] == due
        assert set(c.effects) == effects and len(c.rows) == n
    return cases


def pieces(blob):
    for event in frames(blob):
        ((tag, value),) = event.items()
        size = 2 + int.from_bytes(blob[:2], "big")
        yield tag, value, blob[:size]
        blob = blob[size:]
    assert not blob


class Ref(OriginalRoom):
    eof = False

    def read(self, u, peek):
        if self.eof and self.u32(u.reg_read(DI)) == 9 and not self.bufs.get(9):
            self.bufs[9] = None
            self.ends += 1
        return super().read(u, peek)


class Player(RecorderRoom):
    eof = False

    def host(self, u, name):
        if name in ("shutdown", "close"):
            assert u.reg_read(DI) == 9
            if name == "shutdown":
                assert u.reg_read(SI) == 2
            self.actions.append(name)
            return 0
        if name == "recv" and self.eof and u.reg_read(DI) == 9 and not self.bufs.get(9):
            self.ends += 1
            return 0
        return super().host(u, name)


@dataclass
class Transfer:
    setup: bytes
    start: bytes
    replies: list
    leave: bytes
    snapshots: list


def room(path, case, mode):
    """Keep the original frames. Exclude the time replies and unrelated appearance."""
    gc.collect()
    w, p = case.win, case.player
    offset = case.tick - w.start
    key = 19 if offset == 0 else 1
    m = Ref(78901, first=key) if path is None else Player(path, 78901, first=key)
    m.actions = []
    m.ends = 0
    ident = LINUX if not path else m.ident
    # Count actual dispatches, not just the number of explicit frames.
    dispatched = []
    handler = m.pick(HANDLER) if path else 0x3DEE00

    def received(u, *_):
        if m.rq(u.reg_read(SI)) == (1 << 63) + 6:
            dispatched.append(u.reg_read(DI) & 0xFFFFFFFF)

    m.uc.hook_add(UC_HOOK_CODE, received, begin=handler, end=handler)
    m.uc.ctl_flush_tb()
    if path:
        m.managers[6] = m.manager("plane_pos_manager")
        m.managers[11] = m.manager("life_manager")
    life = m.managers[11]
    snapshots = []

    def call(pc, suffix, *args):
        if path and m._legacy:
            suffix = suffix.replace(">::", "::")
        return m.invoke(pc if not path else m.pick("::Graphwar" + suffix), *args)

    def step(t, up=None, accept=()):
        up = {} if up is None else up
        if path:
            m.step_wire(t, list(accept), up)
        else:
            m.step(t, accept=accept, receive=list(up.items()))
        assert not any(m.bufs.values())
        return [
            (k, v, b) for k, v, b in pieces(m.writes.get(8, b"")) if k != "TickReply"
        ]

    step(1, {8: HELLO}, [(8, V4)])
    if case.fields["TeamInfo", p]["team"] == "Team2":
        step(2, {8: frame("NewPlayerRequest", connection_id=89)})
    cid = p - 1
    m.wr(ident, pack("<I", cid))
    step(3, {9: HELLO}, [(9, V6)])
    pre = step(4, {9: frame("NewPlayerRequest", connection_id=cid)})
    assert m.u32(ident) == p + 3
    for child in case.soldiers:
        pos = case.fields["PosInfo", child]
        ptr = m.alloc(24)
        m.wr(ptr, pack("<ddd", pos["pos_x"], pos["pos_y"], pos["radius"]))
        call(0x3C64C0, "PlanePosManager>::set_position", m.managers[6], child, ptr)
        call(0x454B40, "LifeManager>::set_alive", life, child, 1, 0)
    for s in w.slots:
        call(0x453DE0, "LifeManager>::set_queued_death", life, s.key, s.due)
    call(0x4780C0, "GameStateManager>::set_state", m.gsm, 5)
    pre += step(w.start, {8: PING, 9: PING})
    fields = [(k, v) for k, v, b in pre if k in BEFORE]
    assert len(fields) == 10 and all(
        any(k == key and same_record(v, value) for key, value in fields)
        for (k, _), v in case.fields.items()
    )
    roster = b"".join(b for k, v, b in pre if k in BEFORE)
    start = b"".join(b for k, v, b in pre if k in ("LifeQueuedDeath", "GameStateInfo"))
    assert same_record(
        frames(start),
        [{"LifeQueuedDeath": dict(entity_id=s.key, tick=s.due)} for s in w.slots]
        + frames(guest.EXEC),
    )
    snapshots.append(guest.matrix.state(m, life))
    assert snapshots[-1] == states(case, w.start, [])
    when = case.tick + (14 if offset == 0 else 0)
    before = [s for s in w.slots if s.due < when]
    after = [s for s in w.slots if s.due > when]
    assert len(before + after) == len(w.slots)
    replies = []
    for s in before:
        [(k, v, b)] = step(s.due, {8: PING, 9: PING})
        assert k == "LifeInfo" and same_record(v, dict(entity_id=s.key, alive=False))
        replies.append(b)
        snapshots.append(guest.matrix.state(m, life))
        assert snapshots[-1] == states(case, s.due, [])
    # In the same-tick removal window, only the first pair of effects starts
    # 14 ticks later. We select that host clock and seed its next ID.
    if 14 in case.effects:
        m.wr(ident, pack("<I", case.effects[14][0]))
    leave = frame("ConnectionRemoved", connection_id=cid, reason=None)
    m.eof = mode == "eof"
    out = step(when, {8: PING, 9: leave * (2 if mode == "double" else 1)})
    assert dispatched == [cid] * (2 if mode != "single" else 1)
    assert m.ends == int(m.eof)
    if path:
        assert m.actions == ["shutdown", "close"]
    else:
        assert m.closed == m.shutdowns == [9]
    assert all(k in ("EntityRemoved", "RemoveTeam", "EffectInfo") for k, v, b in out)
    assert Counter(
        v["entity_id"] for k, v, b in out if k == "EntityRemoved"
    ) == Counter([p, *case.soldiers] + ([p] if mode != "single" else []))
    snapshots.append(guest.matrix.state(m, life))
    empty = {s.due: [] for s in after}
    assert snapshots[-1] == ({}, {}, empty.copy())
    for s in after:
        assert step(s.due, {8: PING}) == []
        del empty[s.due]
        snapshots.append(guest.matrix.state(m, life))
        assert snapshots[-1] == ({}, {}, empty.copy())
    return Transfer(roster, start, replies, b"".join(b for _, _, b in out), snapshots)


def remote_queue_edges(m):
    """Resolve only queue calls in the remote owner, even with erased generics."""
    pushes = {
        addr
        for addr, name in m.symbols
        if "alloc::collections::vec_deque::VecDeque" in name
        and name.endswith("::push_back_mut")
    }
    assert m.qadd not in pushes
    edges = {}
    for _, ret, target in calls(m, m.remote):
        if target == m.qadd or target in pushes:
            assert ret not in edges, "duplicate remote return"
            edges[ret] = target
    assert edges and len(set(edges.values()) - {m.qadd}) <= 1, "ambiguous remote queue"
    return edges


def trace_removal(m, path, life):
    """Snapshot the life maps and queue on actual removal callback entry."""
    visits = []
    pc = (
        m.pick("::GraphwarLifeManager>::handle_entity_removed_event")
        if path
        else 0x454420
    )

    def entry(u, *_):
        assert u.reg_read(DI) == life
        event = u.reg_read(SI)
        assert m.rq(event) == (1 << 63) + 14
        base = m.rq(life + 16) + 24
        assert m.u32(base - 8) == 0
        buckets = LinuxOracle.buckets
        live = {m.u32(b): m.rd(b + 4, 1)[0] for b in buckets(m, base, 8)}
        deaths = {m.u32(b): m.u32(b + 4) for b in buckets(m, base + 48, 8)}
        pending = {}
        for b in buckets(m, life + 24, 32):
            count = m.rq(b + 24)
            assert count <= 1
            pending[m.u32(b)] = [m.u32(m.rq(b + 16) + 4 * i) for i in range(count)]
        visits.append((m.u32(m.tick + 64), m.u32(event + 8), live, deaths, pending))

    m.uc.hook_add(UC_HOOK_CODE, entry, begin=pc, end=pc)

    # On these non-buffered windows, the original remote path calls push_back.
    # Its soldier-retain closure instead uses GraphwarEventQueue::add_event.
    # Some builds inline only the remote enqueue and call VecDeque directly.
    # A push inside add_event must not count as a second submission.
    edges = remote_queue_edges(m) if path else {}
    queued = []

    def submit(u, where, *_):
        ret = m.rq(u.reg_read(SP))
        if path and where != m.qadd and ret not in edges:
            return
        ptr = u.reg_read(SI)
        if m.rq(ptr) != (1 << 63) + 14:
            return
        assert u.reg_read(DI) == m.queue + 24 and m.rq(m.queue + 16) == (1 << 64) - 1
        assert m.rd(m.queue + 24 + 56, 1) == b"\0", "buffered removal"
        if not path:
            owner = {(0x509760, 0x3E438C): "wire", (0x3D3530, 0x4450EA): "local"}[
                where, ret
            ]
        else:
            address = max(a for a, _ in m.symbols if a <= ret)
            if address == m.remote:
                assert edges[ret] == where
                owner = "wire"
            else:
                assert where == m.qadd and ret not in edges
                assert any(
                    a == address
                    and "GraphwarSoldierManager" in name
                    and "handle_entity_removed_event" in name
                    for a, name in m.symbols
                )
                owner = "local"
        queued.append((owner, m.u32(ptr + 8)))

    for addr in {m.qadd, *edges.values()} if path else [0x509760, 0x3D3530]:
        m.uc.hook_add(UC_HOOK_CODE, submit, begin=addr, end=addr)

    m.uc.ctl_flush_tb()
    return visits, queued


def states(case, t, erased):
    w = case.win
    stamps = {s.key: s.due for s in w.slots if s.due <= t and s.key not in erased}
    live = {i: int(i not in stamps) for i in case.soldiers if i not in erased}
    pending = {
        s.due: ([s.key] if s.key not in erased else [])
        for s in w.slots
        if w.start <= t < s.due
    }
    return live, stamps, pending


def client(path, case, transfer, seed, *, move=None, extra=False):
    w = case.win
    when = move if move is not None else case.tick
    gc.collect()
    m, rec, life = guest.matrix.connect(path, seed)
    saved, counts = files(m, path, rec)
    obs = m.managers[12] if path else m.registry[11][3] + 24
    taps = guest.Taps(m, path, life, obs)
    visits, queued = trace_removal(m, path, life)
    if not path:
        persistent(m)
        m.invoke_sparse = m.invoke
    order = guest.matrix.ORDERS[seed]
    before = w.start - 1
    wire = defaultdict(bytes)
    wire[before] = (
        frame("NewConnection", connection_id=89)
        + guest.matrix.START
        + frame("TickReply", current_tick=before)
        + transfer.setup
    )
    wire[w.start] = transfer.start
    for packet, (at, slot) in zip(
        transfer.replies, model.schedule(w, order), strict=True
    ):
        assert same_record(frames(packet), frames(guest.packet(slot, False)))
        wire[at] += packet
    wire[when] += transfer.leave
    if extra:
        for _, i in w.removals[-2:]:
            wire[when] += frame("EntityRemoved", entity_id=i)
    wire[w.end + 1] = guest.matrix.END
    ident = m.pick("::GraphwarIdMaker>::get_unique_id::CURRENT_ID") if path else LINUX
    start_map = guest.subscriber_maps(m)[0]
    trace = []
    for t in range(before, w.end + 2):
        if t == when and 0 in case.effects:
            m.wr(ident, pack("<I", case.effects[0][0]))
        payload = wire.get(t, b"")
        taps.order.clear()
        row = m.step_wire(payload, None) if path else m.step(data=payload)
        assert row["tick"] == t and row["connected"] and row["id"] == 89
        assert row["game"] == (1 if t < w.start else 5 if t <= w.end else 6)
        assert same_record(row["remote"], frames(payload)), "received fields"
        assert "".join(taps.order) == order and m.rq(rec - 8) == 0
        live = guest.matrix.state(m, life)
        assert live == states(
            case, t, [] if t < when else [case.player, *case.soldiers]
        )
        trace.append((row["events"], row["writes"], m.rq(rec + 16), live))
    assert guest.subscriber_maps(m)[0] == start_map
    assert len(saved) == len(counts) == 1 and counts[0] == len(
        gzip.decompress(saved[0]).splitlines()
    )
    calls = [(s.due, "L", s.key, "L") for s in w.slots if s.due <= when]
    if case.tick - w.start == 579:
        first, last = w.slots
        calls.append((last.due, "L", last.key, "T"))
        if not path:
            assert taps.silent == [(first.due - 1, "L", first.key)]
    elif not path:
        assert not taps.silent
    assert taps.calls == calls
    wire_ids = [
        v["entity_id"] for k, v, b in pieces(wire[when]) if k == "EntityRemoved"
    ]
    wanted = [("wire", i) for i in wire_ids] + [
        ("local", i) for t, i, *_ in visits[-2:]
    ]
    assert queued == wanted, (queued, wanted)
    assert [i for _, i in queued] == [i for t, i, *_ in visits]
    assert {i for origin, i in queued if origin == "local"} == set(case.soldiers)
    erased = set()
    for t, i, live, stamp, pending in visits:
        assert t == when and (live, stamp, pending) == states(case, t, erased)
        erased.add(i)
    assert erased == {case.player, *case.soldiers}
    rows = recorded(saved[0], w.start, w.end, transfer.setup)
    assert [(t, i) for t, i, *_ in visits] == [
        (r["tick"], r["event"]["EntityRemoved"]["entity_id"])
        for r in map(json.loads, rows)
        if "EntityRemoved" in r["event"]
    ]
    return rows, saved[0], visits, taps.calls, trace


def verify(path, cases):
    # Keys below are offsets from execution, never file names. A hash seed
    # chooses order only in this guest. These seeds are post hoc witnesses.
    results = []
    baselines = {}
    digest = sha256()
    client_ticks = 0
    for offset, seed in [(91, 9), (579, 15), (0, 9)]:
        c = cases[offset]
        w = c.win
        transfer = room(path, c, "eof" if offset == 91 else "single")
        if offset == 91:
            assert room(path, c, "double") == transfer
            single = room(path, c, "single")
            assert single.snapshots == transfer.snapshots
            assert (
                transfer.leave
                == frame("EntityRemoved", entity_id=c.player) + single.leave
            )
            trial = client(path, c, single, seed)
            assert trial[0] == c.rows[1:] and guest.excerpt(trial[1]) == w.raw
            results.append((single, trial))
        for extra in (False, True):
            result = client(path, c, transfer, seed, extra=extra)
            rows, blob, visits, calls, _ = result
            wire_ids = [
                v["entity_id"]
                for k, v, b in pieces(transfer.leave)
                if k == "EntityRemoved"
            ]
            assert wire_ids == [i for _, i in w.removals[:-2]]
            assert set(case_id for _, case_id in w.removals[-2:]) == set(c.soldiers)
            if not extra:
                baselines[offset] = (transfer, visits)
                assert rows == c.rows
                digest.update(pack("<I", len(blob)) + blob)
                client_ticks += len(result[-1])
                print(
                    "at",
                    offset,
                    "wire / callbacks / death / matching rows:",
                    len(wire_ids),
                    len(visits),
                    len(calls),
                    len(rows),
                )
                assert [(t, i) for t, i, *_ in visits] == w.removals
            else:
                assert (
                    len(rows) == len(c.rows) + 2 and len(visits) == len(w.removals) + 2
                )
                # Naively forwarding both locally produced child entries gives
                # the same LifeInfo projection but two extra recorded rows.
                index = {91: 7, 579: 11, 0: 8}[offset]
                assert rows[:index] == c.rows[:index]
                assert "EntityRemoved" in json.loads(rows[index])["event"]
                if offset == 579:
                    assert len(c.rows) == index
                else:
                    assert "EffectInfo" in json.loads(c.rows[index])["event"]
                print("extra deliveries, first change at zero-based row", index)
                assert visits[:-2] == baselines[offset][1]
                assert [v[1] for v in visits][-4:] == [
                    i for _, i in w.removals[-2:]
                ] * 2
                assert [v[2:] for v in visits[-4:]] == [
                    states(c, c.tick, {c.player, *c.soldiers})
                ] * 4
            assert guest.excerpt(blob) == w.raw
            results.append((transfer, result))
    print(
        "baseline aggregate",
        client_ticks,
        "ticks, length-prefixed gzip",
        digest.hexdigest(),
    )
    assert client_ticks == 1840
    c = cases[91]
    due = c.win.slots[0].due
    transfer = baselines[91][0]
    for seed in (9, 77):
        for arrival in (due - 1, due):
            result = client(path, c, transfer, seed, move=arrival)
            rows, blob, visits, calls, _ = result
            tags = [next(iter(json.loads(line)["event"])) for line in rows]
            # Delivery before the life callback does not imply the removal
            # subscriber has run yet. It is queued behind the current Tick.
            assert len(visits) == 6 and len(rows) == 11
            # Irrespective of Tick callback order the first removal observes
            # the death already applied at D and still pending at D-1.
            first = c.win.slots[0]
            assert visits[0][3] == ({first.key: due} if arrival == due else {})
            assert (due in visits[0][4]) == (arrival < due)
            projected = guest.excerpt(blob)
            if arrival < due:
                assert not projected and tags.count("EffectInfo") == 2
            else:
                assert len(projected) == 1 and tags.count("EffectInfo") == 1
                assert tags.index("LifeInfo") == (0 if seed == 9 else 7)
            print(
                "arrival",
                guest.matrix.ORDERS[seed],
                arrival - due,
                "".join(
                    {
                        "EntityRemoved": "E",
                        "LifeInfo": "L",
                        "EffectInfo": "X",
                        "RemoveTeam": "R",
                    }[k]
                    for k in tags
                ),
            )
            results.append((transfer, result))
    assert len(results) == 11 and sum(len(r[-1]) for _, r in results) == 7045
    print(
        "including controls",
        len(results),
        "trials",
        sum(len(r[-1]) for _, r in results),
        "ticks",
    )
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument("--joined", type=Path, required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("requires assertions")
    if not args.player:
        p.error("provide at least one Linux player library")
    assert set(player_elf_machines(args.player).values()) == {62}
    cases = samples(args.snapshot, args.joined)
    expected = verify(None, cases)
    for path in args.player:
        print("player", sha256(path.read_bytes()).hexdigest()[:16])
        assert verify(path, cases) == expected
    print(
        "PASS original and",
        len(args.player),
        "players, 3 removal windows and 8 controls each",
    )


if __name__ == "__main__":
    main()
