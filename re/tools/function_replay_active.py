#!/usr/bin/env python3
"""Play the first 116 spectator events before and after one real gzip read.

Each spectator owns its vector at the end of the first turn. Force save_game
there and play both the live records and that build's first gzip. Only process
advances time. There is no seek.
"""

import argparse
from collections import Counter
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE

from function_active_room import V, capture
from function_replay_batches import f, player
from function_replay_loaded import Load, Trace
from function_replay_storage import Player, Save, compare_points, storage
from linux_oracle import LinuxOracle
from player_machine import SP, player_elf_machines
from replay_corpus_pair import read_scope

TABLES = dict(checkpoints=[11, 97, 212, 263], clips=[4, 263])


def reader(path):
    ref = Player(path)
    ref.new_player = ref.pick("::GraphwarReplayPlayer>::new") if path else 0x3D6D70
    return ref


def spectator(ref, path=None, *, server=None):
    save = Save(ref.s)
    game, values, raw = capture(observe=save.observe, player=path)
    if server is not None:
        assert not server
        server.update(game.paths)
    vectors = game.peers[V].paths
    masks = [game.masks[t][0] for t in (87, 88)]
    payload = save.save(raw, phase=2)
    text = gzip.decompress(payload)
    assert [json.loads(x) for x in text.splitlines()] == [
        dict(tick=t, event=e) for t, e in values
    ]
    assert len(raw) == len(values) == 116
    assert (len(text), len(payload), sha256(payload).hexdigest()) == (
        9893,
        1810,
        "0eaa7a357a8650d5422133848abc3174a93612077d88cd29bb1e2741697d6d80",
    )
    print("wire masks", *(sha256(x).hexdigest() for x in masks))
    return payload, text, raw, values, vectors, masks


def read(ref, payload, text, raw, *_):
    info = ref.run(str(storage.SECOND), payload, True)
    assert info["inflated"] == text and info["parsed"] == text.split(b"\n")
    assert info["log"] == read_scope("gzip", payload, text)
    assert info["visits"] == Counter(
        load=1,
        inflate=1,
        lines=1,
        parse=117,
        serialized=116,
        save=1,
        encoder_ready=1,
        finish=1,
    )
    assert ref.tables == TABLES and info["tags"] == ref.loaded
    compare_points(raw, ref.points, text, info["plain"])
    # Use re-encoded text to check the reader, never to seed the file run.
    assert (
        len(info["packed"]) == 1808
        and sha256(info["packed"]).hexdigest()
        == "1a47162512e86f5cecd9b794c94636853378f0eca57ce28cf13a2e5984f73163"
    )
    print(
        "load",
        ref.tables,
        "gzip bytes",
        len(payload),
        len(info["packed"]),
        sha256(info["packed"]).hexdigest(),
    )
    return info["plain"], info["packed"]


def collector(m, invoke, manager, result, pc, tick):
    invoke(pc, result, manager, tick)
    cap, base, n = unpack("<3Q", m.rd(result, 24))
    assert 0 <= n <= cap <= 32
    ids = tuple(m.u32(base + i * 4) for i in range(n))
    if cap and hasattr(m, "discard"):
        m.discard(base, cap * 4, 4)
    return ids


def playback(ref, path, case, plain, file, *, kept=None):
    payload, _, raw, values, vectors, masks = case
    trace = Trace(path)
    if file:
        values = [
            (row["tick"], row["event"]) for row in map(json.loads, plain.splitlines())
        ]
    r, play, _ = player(
        path,
        values,
        None if file else raw,
        expected_tables=TABLES,
        observe=trace,
        load=Load(path, ref, payload) if file else None,
    )
    m = r.m
    fm, ob, ef = (
        m.managers[i] if path else m.registry[i - 1][3] + 24 for i in (8, 12, 14)
    )
    output = m.alloc(24)
    method = "::GraphwarFunctionManager>::get_active_functions_on_tick"
    queries = (
        (m.pick(method + "_no_fade"), m.pick(method)) if path else (0x456F80, 0x456DF0)
    )
    dig = m.pick("::GraphwarObstacleManager>::destroy_obstacle") if path else 0x3F1B30
    dug = []

    def crater(u, pc, *_):
        dug.append((m.u32(m.tick + 64), m.rq(u.reg_read(SP))))

    m.uc.hook_add(UC_HOOK_CODE, crater, begin=dig, end=dig)
    m.uc.ctl_flush_tb()
    effects = {}
    for i in (106, 108):
        e = values[i][1]["EffectInfo"]
        assert e["effect_type"] == "ExplosionEffect"
        effects[e["effect_id"]] = pack(
            "<ddIB", e["pos_x"], e["pos_y"], e["start_tick"], 0
        )
    assert [
        x[1]["FunctionActive"]["active_tick"] for x in (values[105], values[107])
    ] == [71, 71]
    assert {key: unpack("<I", v[16:20])[0] for key, v in effects.items()} == {
        98: 88,
        99: 203,
    }
    paths = {94: vectors[94][:-16] if file else vectors[94], 92: vectors[92]}
    log = []
    play(10000)
    # Process recorded entries at the current tick, then the client advances.
    for t in range(1, 265):
        play(f.TICK)
        assert m.u32(m.tick + 64) == t and r.queues() == (0, 0)
        if t < 11:
            continue
        assert r.state() == (
            (4, []) if t == 11 else (5, []) if t < 264 else (2, [91, 95])
        )
        active = {}
        arc = m.rq(fm + 24)
        assert arc == trace.arc and m.u32(arc + 16) == 0
        for p in LinuxOracle.buckets(m, arc + 24, 120):
            key = m.u32(p)
            if key in paths:
                cap, ptr, n = unpack("<3Q", m.rd(p + 80, 24))
                assert (
                    n <= cap
                    and n * 16 == len(paths[key])
                    and m.rd(ptr, n * 16) == paths[key]
                )
                active[key] = m.u32(p + 116) if m.u32(p + 112) else None
        assert active == {k: (71 if t >= 12 else None) for k in paths}
        table = {m.u32(p): m.rd(p + 8, 21) for p in LinuxOracle.buckets(m, ef + 24, 32)}
        assert table == (effects if t >= 12 else {})
        grid = m.rq(ob + 24)
        assert m.u32(grid + 16) == 0 and m.rq(grid + 40) == 600000
        assert m.rd(m.rq(grid + 32), 600000) == masks[1 if t > 88 else 0]
        actual = tuple(collector(m, r.call, fm, output, pc, t) for pc in queries)
        for items, extra in zip(actual, (0, 60), strict=True):
            assert sorted(items) == [
                k for k, last in ((92, 203), (94, 88)) if 71 < t <= last + extra
            ]
        log.append((t, active, table, actual))
    assert len(dug) == 1 and dug[0][0] == 88 and (path or dug[0][1] == 0x3E43B6)
    assert [(i, t) for i, t, *_ in r.dispatch] == [
        (i, row[0]) for i, row in enumerate(values)
    ]
    assert trace.inbound == (ref.points if file else [b[8:36] for b in raw[102:104]])
    stored = {key: points for key, (_, points) in trace.points.items()}
    assert stored == paths
    if kept is not None:
        assert not kept
        kept.update(stored)
    assert trace.outbound[0][16:24] == paths[94][-16:-8]
    assert {k: len(x[0]) // 16 for k, x in trace.points.items()} == {94: 3100, 92: 3983}
    assert trace.outbound[1] == trace.inbound[1]
    print(
        "file" if file else "memory",
        "dig",
        hex(dig),
        dug[0][0],
        hex(dug[0][1]),
        "collectors",
        *map(hex, queries),
        "ticks",
        len(log),
    )
    for key, xy in paths.items():
        print(
            "path", key, len(xy) // 16, unpack("<dd", xy[-16:]), sha256(xy).hexdigest()
        )
    return (
        r.dispatch,
        r.calls,
        trace.log,
        log,
        {k: v[0] for k, v in trace.points.items()},
    ), trace.outbound


def exercise(path):
    ref = reader(path)
    server, memory_paths, loaded_paths = {}, {}, {}
    case = spectator(ref, path, server=server)
    info = read(ref, *case)
    memory = playback(ref, path, case, info[0], False, kept=memory_paths)
    gc.collect()
    loaded = playback(ref, path, case, info[0], True, kept=loaded_paths)
    assert memory[0] == loaded[0]
    assert memory[1][0][16:24] == pack("<Q", 0xBFEE34BDEE6B7D19)
    assert loaded[1][0][16:24] == pack("<Q", 0xBFEDE7F1219EB04C)
    assert (
        server[94][:-16] == memory_paths[94]
        and memory_paths[94][:-16] == loaded_paths[94]
    )
    assert (
        server[92][:8] != memory_paths[92][:8]
        and server[92][8:] == memory_paths[92][8:]
    )
    assert memory_paths[92] == loaded_paths[92]
    events = [next(iter(e.items())) for _, e in case[3]]
    # Raw 80-byte records can carry guest-local pointers. Compare wire values,
    # the actual first save, both playback traces and the sampled coordinates.
    return (events, server, memory_paths, loaded_paths), (case[0], info, memory, loaded)


def observed_vectors():
    """Supply measured coordinates to separate drawing and audio experiments."""
    f.emu.SO = str(storage.REF)
    assert sha256(storage.REF.read_bytes()).hexdigest() == f.SHA256
    return exercise(None)[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", action="append", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    images = player_elf_machines(args.player)
    assert set(images.values()) == {62}
    f.emu.SO = str(storage.REF)
    assert sha256(storage.REF.read_bytes()).hexdigest() == f.SHA256
    baseline = exercise(None)
    for path in images:
        gc.collect()
        assert exercise(path) == baseline
    print(
        "matched ticks 11..264, memory and gzip, original vs",
        len(images),
        "Linux players",
    )


if __name__ == "__main__":
    main()
