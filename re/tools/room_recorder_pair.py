#!/usr/bin/env python3
"""Follow two Linux room openings into the same history and replay writer.

Server inputs are framed requests with deterministic entropy. The second
connection's real downstream bytes are fed to a persistent TCP client.
No client writes are looped back. Godot files and clocks are in-memory.
"""

import argparse
import gc
import gzip
from functools import cached_property
from hashlib import sha256
import json
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from function_fire_batches import install
from game_client_oracle import HIGH
from history_recording_pair import History, REGISTRY, RoomSymbols, arm_owner
from legacy_manager_sites import legacy_manager
from legacy_room import HANDLER, RequestRoom, called
from linux_oracle import LinuxOracle, REF_DIR, SHA256, emu
from match_late_input import FD, PLAYERS, edit, phase, submit, values
from module_registration import INSERT, RECORDER
from remote_route import decode
from player_machine import DI, SI, IP, DX, TCP_HANDLER, player_elf_machines, rustc_196
from player_transport_names import client_impl
from replay_storage_pair import linux_sites, player_sites
from result_authority import frames
from result_authority_player import BuiltPeer, BuiltRoom, OriginalPeer, OriginalRoom
from server_connection_oracle import V4, V6, frame
from turn_missing_team import HELLO, HOME, GUEST, GO

NORMAL = ("0.08*x*x+0.189*x", "0.08*x-0.708")
SKIPPED = ("0", "0.04*x*x-0.708*x")
GZIP = {
    False: [
        "245c6a99bc9018f875542dc5d45dbfcf53b113f0ec208ede2e09be8df1da17e2",
        "3e1ae5260f2508030cb2f5c6c6c3c01208eaa0d0b3d20c7b98a35d98f6614d1a",
    ],
    True: ["2928d9b9d1928cb45e5bbfb78a09b88e9c3efaa125182a747176facf0cc1545a"],
}


def requests(skip):
    remove = b"".join(frame("RemoveSoldierRequest", player_id=p) for p in (91, 94))
    script = {
        1: {c: HELLO for c in FD},
        2: {c: frame("NewPlayerRequest", connection_id=c) for c in FD},
        3: {89: frame("TurnModeChangeRequest") + remove},
        4: {89: GO},
    }
    if skip:
        script.update({259: {89: HOME}, 260: {90: GUEST}})
    else:
        script.update({560: {89: frame("FunctionModeChangeRequest")}, 561: {89: GO}})
    for t, txt in zip(
        (5, 261 if skip else 562), SKIPPED if skip else NORMAL, strict=True
    ):
        script[t] = {c: edit(c, txt if c == 90 else "0") + submit(c) for c in FD}
        script[t + 1] = {c: frame("FunctionsCalculated") for c in FD}
    return script


class RecorderRoom(RequestRoom):
    # Use the existing legacy resolver without permitting extra socket operations.
    host = BuiltRoom.host


def calls(m, entry):
    """Keep unresolved call sites and check the live GOT before using relative slots."""
    insns, targets = decode(m, entry)
    for i, target in targets.items():
        ins = insns[i]
        yield ins.address, ins.address + ins.size, target


def legacy_connection_getter(m, registry, client):
    owner = arm_owner("GraphwarGameClient") + "::"
    # Inlining can leave only the registry getter. Both client operations
    # must use exactly one matching call and agree on its receiver.
    receivers = {
        owner + "get_module": client,
        REGISTRY + "::get_module": registry + 24,
    }
    getters = [(pc, receivers[n]) for pc, n in m.symbols if n in receivers]

    def getter(op):
        sites = calls(m, m.one(owner + op))
        hits = [
            (pc, arg) for _, _, target in sites for pc, arg in getters if pc == target
        ]
        assert len(hits) == 1, ("connection getter", op, hits)
        return hits[0]

    get, receiver = getter("connect")
    assert (get, receiver) == getter("disconnect"), "different connection getters"
    return get, receiver


class RecorderSymbols:
    """Resolve erased type arguments against the actual client and call sites."""

    @cached_property
    def legacy(self):
        self.names = self.symbols
        return legacy_manager(self, "graphwar_game_client::GraphwarGameClient")

    def pick(self, key):
        if not self.legacy:
            return super().pick(key)
        if key == "::GraphwarClientConnectionHandler<std::net::tcp::TcpStream>>::tick":
            return self.one(client_impl(self.symbols, legacy=True) + "::tick")
        if key == (HANDLER, HANDLER.replace("<std::", "<&mut std::")):
            key = HANDLER
        return RoomSymbols.pick(self, key)

    def recorder_add_module(self):
        """Find add_module<Recorder> when both backends inlined start_game_recorder."""
        client = arm_owner("GraphwarGameClient") + "::"
        if not self.legacy or any(
            n == client + "start_game_recorder" for _, n in self.symbols
        ):
            return None
        ctor, connect = self.one(client + "new"), self.one(client + "connect")
        new = self.pick("::GraphwarGameRecorder>::new")

        def route(kind):
            entry = self.pick(f"::GraphwarBackend>::start_client_to_{kind}_server")
            add = called(self, entry, REGISTRY + "::add_module", 1)
            targets = [t for _, _, t in calls(self, entry)]
            assert (
                targets.count(ctor) == targets.count(new) == targets.count(connect) == 1
            ), ("recorder calls", kind)
            i = targets.index(ctor)
            assert targets[i + 1 : i + 4] == [new, add, connect], (
                "recorder route",
                kind,
            )
            return add

        add = route("local")
        assert add == route("remote"), "different recorder registrations"
        return add

    def one(self, key):
        if self.legacy and key == INSERT:
            site = self.recorder_add_module() or self.pick(RECORDER)
            return called(self, site, "hashbrown::map::HashMap<K,V,S,A>::insert", 1)
        return super().one(key)

    @cached_property
    def owners(self):
        return RoomSymbols.legacy_module_types(self)

    @cached_property
    def weak(self):
        # The server and client share getter symbols. Only installed Rc values
        # can satisfy a lookup. Release just the probe's temporary clone.
        found = {}
        registry = self.rq(self.modules)
        assert self.rq(registry + 16) == 0
        for pc in self.sites(REGISTRY + "::get_module_wk"):
            rc = self.invoke(pc, self.modules)
            assert self.rq(registry + 16) == 0
            if rc:
                owner = self.owners[rc]
                assert owner not in found and self.rq(rc) == 2, ("weak lookup", owner)
                found[owner] = rc + 24
                self.wr(rc, pack("<Q", 1))
        return found

    def manager(self, slug):
        if not self.legacy:
            return super().manager(slug)
        return self.weak["Graphwar" + "".join(w.title() for w in slug.split("_"))]

    def registered_module(self, module, client=None):
        if not self.legacy:
            return super().registered_module(module, client)
        assert module == TCP_HANDLER and client == self.client
        registry = self.rq(self.modules)
        get, receiver = legacy_connection_getter(self, registry, client)
        assert self.rq(registry + 16) == 0
        rc = self.invoke(get, receiver)
        assert self.rq(registry + 16) == 0 and rc and self.rq(rc) == 2
        assert self.owners[rc] == "GraphwarClientConnectionHandler", "wrong TCP owner"
        self.wr(rc, pack("<Q", 1))
        return rc + 24


class RecorderPeer(RecorderSymbols, BuiltPeer):
    """Preserve the TCP receiver and the synthetic input stream."""


def room(path, skip):
    m = RecorderRoom(path, 78901) if path else OriginalRoom(78901)
    script = requests(skip)
    traces = []
    if not path:
        for pc in (0x473D00, 0x473E22, 0x474490, 0x46F690):
            m.trace(pc, lambda u, pc: traces.append((pc, t, phase(m))))
    rows = []
    for t in range(1, 518 if skip else 819):
        accept = [(8, V4), (9, V6)] if t == 1 else []
        up = {FD[c]: packet for c, packet in script.get(t, {}).items()}
        if path:
            events = m.step_wire(t, accept, up)
        else:
            result = m.step(t, accept=accept, receive=list(up.items()))
            assert result["connections"] == [[89, 8], [90, 9]] and not result["closed"]
            events = result["stream"]
        assert not any(m.bufs.values()) and set(m.writes) <= set(FD.values())
        if t == 2:
            assert {
                e["connection_id"]: e["player_id"] for e in values(events, "PlayerInfo")
            } == PLAYERS
        if t in (4, 260 if skip else 561):
            assert phase(m) == 2 and values(events, "TurnCountInfo") == [
                {"turn_count": 0}
            ]
            assert len(values(events, "ClearObstacles")) >= 1
        if t == 258:
            assert phase(m) == (2 if skip else 6)
        if skip and t == 259:
            assert phase(m) == 2 and not values(events, "ClearObstacles")
        if not skip and t == 559:
            assert phase(m) == 1
        if not skip and t == 560:
            assert values(events, "FunctionModeInfo") == [
                {"function_mode": "DiffEqFunction"}
            ]
        rows.append((phase(m), events, m.writes.copy()))
    assert phase(m) == 6
    if not path:
        second, prior = (260, 2) if skip else (561, 1)
        vote = (
            [(0x473D00, 259, 2), (0x473D00, 260, 2), (0x473E22, 260, 2)] if skip else []
        )
        assert traces == [
            (0x474490, 4, 1),
            (0x46F690, 4, 1),
            *vote,
            (0x474490, second, prior),
            (0x46F690, second, prior),
        ]
        print(
            "skip" if skip else "normal",
            len(rows),
            "server ticks",
            sum(len(b) for _, _, w in rows for b in w.values()),
            "bytes (both recipients)",
        )
    return rows


class Slots:
    def __init__(self, m):
        self.relative_slots = self
        self.m = m

    def __getitem__(self, pc):
        return self.m.rq(pc)


def files(m, path, rec):
    """Run the actual save, serialization, gzip, pack and cleanup in the guest."""
    s = player_sites(m, path) if path else linux_sites(Slots(m))
    assert s.owned and s.string_path
    output = []
    counts = []
    gd = m.alloc(32)
    addr = size = array = None

    def saving(u, *_):
        assert u.reg_read(DI) == rec and m.rq(rec - 8) == 2**64 - 1
        counts.append(m.rq(rec + 16))

    def now(u):
        u.reg_write(DX, 0)
        return 1735689600 + len(output)

    def mkdir(u):
        assert m.rd(u.reg_read(DI), u.reg_read(SI)) == b"user://replays/"
        return 0

    def op(u):
        out, p = u.reg_read(DI), u.reg_read(SI)
        assert (
            m.rd(m.rq(p + 8), m.rq(p + 16))
            == f"user://replays/{1735689600 + len(output)}".encode()
        )
        assert u.reg_read(DX) == 2
        m.wr(out, pack("<3Q", 1, gd, 0x123))
        return out

    def pack_entry(u, *_):
        nonlocal array
        array = u.reg_read(DI)

    def empty(u):
        nonlocal size
        size = 0
        m.wr(u.reg_read(DI), bytes(16))
        return u.reg_read(DI)

    def resize(u):
        nonlocal addr, size
        size = u.reg_read(SI)
        assert 0 < size < 100000
        addr = m.alloc(size)
        return 0

    def store(u):
        assert m.rq(u.reg_read(DI)) == gd and u.reg_read(SI) == array and size
        payload = m.rd(addr, size)
        assert (
            len(counts) == len(output) + 1
            and len(gzip.decompress(payload).splitlines()) == counts[-1]
        )
        output.append(payload)
        return 1

    m.uc.hook_add(UC_HOOK_CODE, saving, begin=s.save, end=s.save)
    m.uc.hook_add(UC_HOOK_CODE, pack_entry, begin=s.pack, end=s.pack)
    for site, fn in [
        (s.now, now),
        (s.mkdir, mkdir),
        (s.open, op),
        (s.default, empty),
        (s.resize, resize),
        (s.index, lambda _: addr),
        (s.size, lambda _: size),
        (s.empty, lambda _: int(size == 0)),
        (s.store, store),
        *(
            (pc, lambda _: 0)
            for pc in (
                s.destroy,
                s.close,
                s.rtti,
                s.unref,
                s.ref_rtti if path else 0x405D20,
            )
            if pc
        ),
    ]:
        if path:
            assert site not in m.hooks
            m.hooks[site] = fn
            m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=site, end=site)
        else:
            assert site not in m.hook_funcs
            m.hook(site, fn)
    return output, counts


class Tap(History):
    """Watch the existing listener before installing the 32 replay subscriptions."""

    def __init__(self, m, path):
        self.g = m
        self.sent, self.pub = [], []
        self.pc, self.arg = IP, SI
        self.none = HIGH if not path or rustc_196(path) else 2 * HIGH - 1
        [(self.h, cb)] = [
            (m.rq(m.rq(i + 8)) + 24, m.rq(m.rq(i + 16) + 32))
            for b in LinuxOracle.buckets(m, m.handler + 8, 56)
            if m.rq(b) == 35
            for i in LinuxOracle.buckets(m, b + 8, 24)
        ]
        if not path:
            assert cb == 0x3F1080
        m.uc.hook_add(UC_HOOK_CODE, self.delivered, begin=cb, end=cb)
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.commit, begin=self.h + 16, end=self.h + 16
        )

    def entries(self):
        m, p = self.g, self.h
        assert m.rq(p + 16) == len(self.pub) <= 4 and m.rq(p - 8) == 0
        return [self.entry(m.rq(p + 8) + i * 32) for i in range(len(self.pub))]


def peer(path, skip, wire):
    if path:
        m = RecorderPeer(path, 77)
        m.pc, m.remote_pc = m.next_tick, m.remote

        def observe(u, *_):
            m.incoming.append(m.rd(u.reg_read(DI), 72))

        m.uc.hook_add(UC_HOOK_CODE, observe, begin=m.remote, end=m.remote)
    else:
        m = OriginalPeer(77)
        m.pc, m.remote_pc = 0x518240, 0x3E2830
        m.invoke = m.invoke_sparse
    history = Tap(m, path)
    rec, callback, _ = install(m, path)
    output, counts = files(m, path, rec)
    m.uc.ctl_flush_tb()
    if not path:
        assert callback == 0x3D4FA0
    registry = m.rq(m.client + 64)
    marks = {
        258: (0, 2),
        559: (0, 2),
        560: (1, 2),
        561: (56, 2),
        562: (66, 4),
        818: (0, 4),
    }
    if skip:
        marks = {
            258: (111, 2),
            259: (111, 2),
            260: (166, 2),
            261: (176, 4),
            517: (0, 4),
        }
    expected = []
    snapshots = []
    for t, (_, _, out) in enumerate(wire, 1):
        buf = out.get(FD[90], b"")
        row = m.step_wire(buf, None) if path else m.step(data=buf)
        assert row["connected"] and row["id"] == 90 and row["tick"] == t + 2
        assert [next(iter(e)) for e in row["remote"]] == [
            next(iter(e)) for e in frames(buf)
        ]
        assert m.rq(m.client + 64) == registry and m.rq(registry + 48) == 23
        assert m.rq(rec - 8) == 0 and m.rq(rec - 24) == 1 and m.rq(history.h - 24) == 1
        for item in values(row["remote"], "FunctionInfo"):
            if item["corrected_function"] is not None:
                sid = item["owner_id"]
                expected.append(
                    (item["corrected_function"], {93: 91, 95: 94}[sid], sid)
                )
        entries = history.entries()
        assert entries == expected
        n = m.rq(rec + 16)
        if t in marks:
            assert (n, len(entries)) == marks[t], (t, n, entries)
        snapshots.append(
            (row["game"], row["remote"], row["events"], row["writes"], n, len(entries))
        )
    assert [entry for _, entry in history.pub] == expected and len(expected) == 4
    assert (
        len(history.sent) == 12 and sum(row[2] is not None for row in history.sent) == 4
    )
    if not path:
        assert {pc for pc, _ in history.pub} == {0x3F0FC2}
    assert counts == ([188] if skip else [109, 78]) and len(output) == len(counts)
    saved = [
        [json.loads(line)["event"] for line in gzip.decompress(payload).splitlines()]
        for payload in output
    ]
    assert [len(values(game, "ClearObstacles")) for game in saved] == (
        [2] if skip else [1, 1]
    )
    assert [len(values(game, "FunctionPoints")) for game in saved] == (
        [4] if skip else [2, 2]
    )
    assert [
        e["corrected_function"]
        for game in saved
        for e in values(game, "FunctionInfo")
        if e["corrected_function"] is not None
    ] == [s for s, _, _ in expected]
    boundaries = [
        (t, row["game_state"])
        for t, snap in enumerate(snapshots, 1)
        for row in values(snap[1], "GameStateInfo")
        if t >= 258
        and row["game_state"] in ("EndingGame", "Setup", "WaitingForFunctions")
    ]
    assert boundaries == (
        [
            (258, "WaitingForFunctions"),
            (260, "WaitingForFunctions"),
            (517, "EndingGame"),
        ]
        if skip
        else [
            (258, "EndingGame"),
            (559, "Setup"),
            (561, "WaitingForFunctions"),
            (818, "EndingGame"),
        ]
    )
    assert [sha256(b).hexdigest() for b in output] == GZIP[skip]
    print("history", expected, "files", counts, "gzip bytes", [len(b) for b in output])
    return snapshots, expected, output


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", required=True)
    a = ap.parse_args()
    if not __debug__:
        ap.error("requires assertions")
    assert set(player_elf_machines(a.player).values()) == {62}
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux", SHA256)
    for skip in (False, True):
        wire = room(None, skip)
        ref = peer(None, skip, wire)
        gc.collect()
        for path in a.player:
            assert room(path, skip) == wire, ("room", skip, path)
            assert peer(path, skip, wire) == ref, ("client", skip, path)
            gc.collect()
        print(
            "PASS", "skip" if skip else "normal", "players", len(a.player), flush=True
        )


if __name__ == "__main__":
    main()
