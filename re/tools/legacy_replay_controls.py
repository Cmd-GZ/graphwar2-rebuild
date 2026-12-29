"""Check recording and playback lookups on a legacy Linux rustc 1.96 player.

Use the supplied ELF without modifying its bytes. Perturb one symbol, call or
recorded observation at a time and require a specific failure.
"""

from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import argparse
from unittest.mock import patch

import room_recorder_pair as pair
import replay_window_playback as p
from replay_seek_tail import Player
from replay_injection_scope import ReplayRoom, legacy_getters, REGISTRY
from player_client_machine import PLAYER_CLIENT_CTOR
import legacy_room
from history_recording_pair import RoomSymbols, arm_owner
from player_machine import client_process_receiver, player_elf_machines, rustc_196
from replay_storage_pair import player_sites

outcomes = []


@contextmanager
def reject(label, contains="", exc=AssertionError):
    try:
        yield
    except exc as e:
        if contains not in str(e):
            raise
        outcomes.append(label)
        print("rejected", label)
        return
    raise AssertionError(("unexpected acceptance", label))


def check_inlined(m):
    """Perturb identified calls without changing the player's executable bytes."""
    getter = pair.REGISTRY + "::get_module"
    add = pair.REGISTRY + "::add_module"
    owner = arm_owner("GraphwarGameClient") + "::"
    connect = m.one(owner + "connect")
    lookup = legacy_room.called(m, connect, getter, 1)
    install = m.recorder_add_module()
    assert install is not None, "expected inlined recorder installation"
    new = m.pick("::GraphwarGameRecorder>::new")
    calls = pair.calls
    root = m.rq(m.modules)

    @contextmanager
    def perturb(pc, target, kind, label, why):
        def altered(vm, site):
            rows = list(calls(vm, site))
            if site != pc:
                return rows
            hits = [r for r in rows if r[2] == target]
            assert len(hits) == 1, ("bad control", hex(pc), hex(target))
            if kind == "duplicate":
                return rows + hits
            if kind == "reverse":
                return rows[::-1]
            return [r for r in rows if r[2] != target]

        with (
            patch.object(pair, "calls", altered),
            patch.object(legacy_room, "calls", altered),
            reject(f"{label}: {kind} {target:x}", why),
        ):
            yield
        assert (m.rq(root + 16), m.rq(m.conn - 24), m.rq(root + 48)) == (0, 1, 22)

    for op in ("connect", "disconnect"):
        for kind in ("remove", "duplicate"):
            with perturb(m.one(owner + op), lookup, kind, op, "connection getter"):
                m.registered_module(pair.TCP_HANDLER, m.client)
    with (
        patch.object(m, "symbols", [*m.symbols, (lookup, owner + "get_module")]),
        reject("ambiguous TCP receiver", "connection getter"),
    ):
        m.registered_module(pair.TCP_HANDLER, m.client)
    for side in ("local", "remote"):
        pc = m.pick(f"::GraphwarBackend>::start_client_to_{side}_server")
        for target, kind, why in (
            (install, "remove", add),
            (install, "duplicate", add),
            (new, "remove", "recorder calls"),
            (connect, "remove", "recorder calls"),
            (install, "reverse", "recorder route"),
        ):
            with perturb(pc, target, kind, side, why):
                m.recorder_add_module()
    assert m.registered_module(pair.TCP_HANDLER, m.client) == m.conn
    assert m.recorder_add_module() == install


def check_recording(p, inlined):
    assert pair.RecorderRoom.host is pair.BuiltRoom.host
    with patch("legacy_manager_sites.rustc_196", return_value=False):
        with reject("unverified compiler", "unverified legacy manager compiler"):
            pair.RecorderPeer(p, 77)
    m = pair.RecorderPeer(p, 77)
    assert m.legacy and len(m.owners) == 22 and len(m.weak) == 19
    if inlined:
        check_inlined(m)
    insert = m.one(pair.INSERT)
    reversed_symbols = list(reversed(m.symbols))
    with (
        patch.object(m, "symbols", reversed_symbols),
        patch.object(m, "names", reversed_symbols),
    ):
        assert pair.RoomSymbols.legacy_module_types(m) == m.owners
        assert m.pick(PLAYER_CLIENT_CTOR) == m.one(
            pair.arm_owner("GraphwarGameClient") + "::new"
        )
        assert m.registered_module(pair.TCP_HANDLER, m.client) == m.conn
        assert m.one(pair.INSERT) == insert
    print(
        "PASS reversed symbol order, 22 registry owners, 19 weak getters, TCP, recorder insert"
    )
    mixed = (m.next_tick, "<" + pair.arm_owner("GraphwarGameClient") + ">::new")
    with patch.object(m, "names", [*m.names, mixed]):
        with reject("mixed constructors", "missing or mixed room names"):
            m.pick(PLAYER_CLIENT_CTOR)
    key = "hashbrown::map::HashMap<K,V,S,A>::insert"
    # The recorder constructor can be outside the function calling insert.
    # Alias a second live target in the same caller in either layout.
    caller = m.recorder_add_module() or m.pick(pair.RECORDER)
    others = {t for _, _, t in legacy_room.calls(m, caller) if t and t != insert}
    assert (insert, key) in m.symbols and others
    missing = [s for s in m.symbols if s != (insert, key)]
    with patch.object(m, "symbols", missing):
        with reject("missing recorder insertion", key):
            m.one(pair.INSERT)
    with patch.object(m, "symbols", m.symbols + [(t, key) for t in others]):
        with reject("ambiguous recorder insertion", key):
            m.one(pair.INSERT)
    rc1, rc2 = [v - 24 for v in list(m.weak.values())[:2]]
    with patch.dict(m.owners, {rc2: m.owners[rc1]}):
        with reject("duplicate weak owner", "weak lookup"):
            pair.RecorderPeer.weak.func(m)
    with patch.dict(m.owners, {m.conn - 24: "GraphwarNameManager"}):
        with reject("wrong TCP owner", "wrong TCP owner"):
            m.registered_module(pair.TCP_HANDLER, m.client)


def check_getters(path):
    m = ReplayRoom(path, 77)
    registry, clock, game = m.rq(m.modules), m.tick - 24, m.gsm - 24
    pcs = sorted(m.sites(REGISTRY + "::get_module"))
    expected = {rc: (m.rq(rc), m.rq(rc + 16)) for rc in m.owners}

    def read(sites):
        with patch.object(m, "sites", return_value=sites):
            try:
                return legacy_getters(m, registry, clock, game)
            finally:
                assert m.rq(registry + 16) == 0
                assert expected == {rc: (m.rq(rc), m.rq(rc + 16)) for rc in m.owners}

    observed = read(pcs)
    assert read(pcs[::-1]) == observed
    print("paired replay getters", {tag: hex(pc) for pc, tag in observed.items()})
    for pc, tag in observed.items():
        with reject("missing " + tag, "missing replay getter"):
            read([site for site in pcs if site != pc])
        with reject("duplicate " + tag, "duplicate replay getter"):
            read([*pcs, pc])
    with patch.dict(m.owners, {clock: m.owners[game], game: m.owners[clock]}):
        with reject("swapped clock and state", "wrong replay module owner"):
            read(pcs)


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--player", required=True, type=Path)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--require-inlined", action="store_true", help="require direct registry lookup and recorder registration in both backends")
    args = ap.parse_args()
    path = args.player
    if not __debug__:
        ap.error("run without -O")
    assert player_elf_machines([path]) == {path: 62}

    assert rustc_196(path), "requires a rustc 1.96 build"
    outcomes.clear()
    check_recording(path, args.require_inlined)
    check_getters(path)
    with reject("duplicate image", "duplicate or original"):
        player_elf_machines([path, path])
    with reject("unexpected compiler", "legacy manager compiler"):
        with patch("legacy_manager_sites.rustc_196", return_value=False):
            Player(path)

    g = p.Playback(path)
    m = g.m
    assert m.legacy
    assert m.host.__func__ is Player.host and m.invoke.__func__ is Player.invoke
    with reject("socket call outside offline host", "send", ValueError):
        m.host(m.uc, "send")

    backend = arm_owner("GraphwarBackend")
    ctor = backend + "::new"
    k = "::GraphwarBackend>::new"
    address = m.pick(k)
    rev = list(reversed(m.names))
    with patch.object(m, "names", rev):
        assert m.pick(k) == address
    print("positive unique backend", hex(address), "reversed symbol order")
    with patch.object(
        m, "names", [(a, n if n != ctor else "decoy::" + n) for a, n in rev]
    ):
        with reject("wrong namespace", "missing or mixed room names"):
            m.pick(k)
    with patch.object(m, "names", rev + [(g.start, ctor)]):
        with reject("two backend constructor addresses", "ambiguous room method"):
            m.pick(k)
    with patch.object(m, "names", rev + [(address, "<" + backend + ">::new")]):
        with reject("mixed spellings at one address", "missing or mixed room names"):
            m.pick(k)

    replay = m.pick("::GraphwarReplayPlayer>::process")
    client, reg = m.client_entry(g.frame, replay)
    frame_calls = list(legacy_room.calls(m, g.frame))
    selected = [edge for edge in frame_calls if edge[2] in {client, replay}]
    assert [t for _, _, t in selected] == [replay, client] and reg == p.DI
    print(
        "positive backend",
        hex(g.frame),
        "calls",
        [(hex(a), hex(t)) for a, _, t in selected],
        "client RDI",
    )
    for _, _, target in selected:
        only = [e for e in frame_calls if e[2] == target]
        missing = [e for e in frame_calls if e[2] != target]
        key = "replay" if target == replay else "client"
        for mutation, calls in [
            ("missing", missing),
            ("duplicate", frame_calls + only),
        ]:
            with patch.object(legacy_room, "calls", return_value=calls):
                with reject(mutation + " " + key + " call", "::process"):
                    m.client_entry(g.frame, replay)
    # MOV RAX, [RDX+64] reads the right displacement through the wrong argument.
    wrong = bytes.fromhex("48 8b 42 40 c3")
    with reject("modules load via RDX", "unrecognized client process", ValueError):
        client_process_receiver(SimpleNamespace(rd=lambda a, n: wrong), client)

    source = p.Reader(path)
    sites = source.s
    assert sites.legacy_196
    load_calls = list(legacy_room.calls(source, sites.load))
    for name in ("read_open", "read", "read_index"):
        pc = getattr(sites, name)
        hits = [a for a, _, t in load_calls if t == pc]
        assert len(hits) == 1
        print("positive reader", name, hex(hits[0]), "->", hex(pc))
    missing = [(a, n) for a, n in source.symbols if a != sites.read]
    with patch.object(source, "symbols", missing):
        with reject("missing FileAccess getter", "get_buffer"):
            player_sites(source, path)

    rows = p.room(path, "empty")
    record = p.replay(path, "empty", rows)
    data = record[1][0]
    g.load(source, data, "empty")
    assert len(m.owners) == 22 and len(m.weak) == 19
    for owner, value in m.weak.items():
        assert m.owners[value - 24] == owner and m.rq(value - 24) == 1
    assert m.rq(m.rq(m.modules) + 16) == 0 and m.rq(m.handler) == g.queue
    print(
        "positive registry",
        len(m.owners),
        "owners",
        len(m.weak),
        "weak clones released",
    )
    old = arm_owner("GraphwarLifeManager")
    new = arm_owner("GraphwarTeamManager")
    changed = [(a, n.replace(old, new)) for a, n in rev]
    with patch.object(m, "names", changed):
        with reject("two managers classified as one", "registry"):
            RoomSymbols.legacy_module_types(m)

    log = p.play(path, source, "empty", data)
    assert len(log) == 16
    print("positive synthetic empty recording", len(log), "boundaries")
    corrupt = [dict(row) for row in log]
    corrupt[5]["winner"] = 1
    with reject("corrupted winner after playback"):
        p.verify("empty", corrupt, source.loaded)
    assert len(outcomes) == (40 if args.require_inlined else 25)
    print("PASS", len(outcomes), "negative controls")


if __name__ == "__main__":
    main()
