#!/usr/bin/env python3
"""A frozen Level 0 opening, client fire, room, recorder and two playbacks.

Only the four placement words and final input come from the prefix. The timing
and ID mapping are a post-hoc witness, not a prediction or historical capture.
The in-memory connection, entropy, transport clock and storage use §759.
"""

import argparse
import gc
import gzip
from hashlib import sha256
import json
from math import ulp
from pathlib import Path
import re
from struct import pack

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, x86_const as x86

from campaign_contacts import vectors
from campaign_crater import observe_writes
from campaign_readback import CampaignPlayback, T
from campaign_roundtrip import (
    DEAD,
    FD,
    OWNER,
    V4,
    OriginalRoom,
    RecorderRoom,
    client_state,
    events,
    frames,
    open_client,
    requests,
    setup,
    submit,
)
from life_delivery_matrix import state
from linux_oracle import REF_DIR, SHA256, emu
from player_machine import SI, player_elf_machines
from replay_hole_census import snapshot
from replay_window_playback import Reader


def choose(root):
    """Select a unique opening without testing the outcome of its shot."""
    hit = []
    for path in snapshot(root):
        with gzip.open(path) as f:
            titles, pos = [], {}
            previous = None
            for i, line in enumerate(f):
                row = json.loads(line)
                [(name, value)] = row["event"].items()
                if name == "FunctionFire":
                    if row["tick"] == 120 and titles[-1:] == ["Level 0"]:
                        assert i == 65 and previous["tick"] == 120
                        info = previous["event"]["FunctionInfo"]
                        assert info["owner_id"] == value["soldier_id"] == 230
                        assert (
                            not info["corrected_function"]
                            and len(info["function"]) == 2
                        )
                        hit.append((path, i - 1, info["function"], pos))
                    break
                if name == "GameNameInfo":
                    titles.append(value["game_name"])
                elif name == "EntityRemoved":
                    pos.pop(value["entity_id"], None)
                elif name == "PosInfo":
                    assert value["radius"] == 0.5
                    pos[value["entity_id"]] = value["pos_x"], value["pos_y"]
                previous = row
    [(path, first, text, pos)] = hit
    assert set(pos) == {230, 232}
    # Nearest lattice point, not an attempt to identify the original seed.
    words = {}
    for n, recorded in ((92, 230), (93, 232)):
        x, y = pos[recorded]
        assert (x < 0) == (n == 92)
        d = 1 << 53
        a = round((abs(x) - 1) / 23 * d)
        b = round((y + 14) / 28 * d)
        assert 0 <= min(a, b) <= max(a, b) < d
        assert (a / d * 23 + 1) - abs(x) == (0 if n == 92 else ulp(x))
        assert b / d * 28 - 14 == y
        words[n] = (a << 11, b << 11)
    return (text, words, pos[232][0]), (path, first)


def placement(room, path, words):
    return placement_sequence(room, path, lambda who, axis, index: words[who][axis])


def placement_sequence(room, path, word):
    """Allow real RNG calls, then substitute their results at coordinate extraction."""
    base = room.pick("::GraphwarLevelGenerator>::place_entity") if path else 0x465A70
    end = min(a for a, _ in room.symbols if a > base) if path else 0x4661A0
    insns = list(Cs(CS_ARCH_X86, CS_MODE_64).disasm(room.rd(base, end - base), base))
    sites = {}
    for i, ins in enumerate(insns):
        if ins.mnemonic != "shr" or not ins.op_str.endswith(", 0xb"):
            continue
        reg = ins.op_str.split(",")[0]
        if any(
            op.mnemonic == "cvtsi2sd" and op.op_str.endswith(", " + reg)
            for op in insns[i + 1 : i + 4]
        ):
            sites[ins.address] = (len(sites), getattr(x86, "UC_X86_REG_" + reg.upper()))
    assert len(sites) == 2
    assert path or list(sites) == [0x465B4B, 0x465BA2]
    order, used = [], []

    def draw(uc, pc, *_):
        if pc == base:
            order.append(uc.reg_read(SI) & 0xFFFFFFFF)
        else:
            axis, reg = sites[pc]
            used.append((order[-1], axis))
            uc.reg_write(reg, word(order[-1], axis, len(used) - 1))

    for address in [base, *sites]:
        room.uc.hook_add(UC_HOOK_CODE, draw, begin=address, end=address)
    room.uc.ctl_flush_tb()
    return used


def compare_decoded(sent, received, raw, prior_x):
    """The target abscissa loses one ULP on the actual receive path."""
    changes = []
    for wire, payload, packet in zip(sent, received, raw, strict=True):
        if wire == payload:
            continue
        [(tag, value)] = wire.items()
        assert tag in {"PosInfo", "EffectInfo"}
        if tag == "PosInfo":
            assert value["entity_id"] == 93
        else:
            assert value["effect_type"] == "SparkEffect"
        assert value["pos_x"] == prior_x + ulp(prior_x)
        assert packet[8:16] == pack("<d", prior_x)
        assert payload == {tag: {**value, "pos_x": prior_x}}
        changes.append(tag)
    return changes


def run(path, inputs, mode):
    text, words, prior_x = inputs
    c, _ = open_client(path, 40)
    room = (
        RecorderRoom(path, 78901, first=77) if path else OriginalRoom(78901, first=77)
    )
    if path:
        observe_writes(room)
    used = placement(room, path, words)
    rp = vectors(room, path, room=True, sizes=range(1, 12000))
    cp = vectors(c, path, sizes=range(1, 12000))
    rl = room.manager("life_manager") if path else room.managers[11]
    cl = c.manager("life_manager") if path else c.registry[10][3] + 24
    wire, states, changes, writes, deaths = [], [], [], [], []
    queued_up = queued_down = b""
    # Both timing variants release the execution batch to the client at tick 126.
    release = 123 if mode == "earlier" else 124
    for t in range(1, 420):
        assert c.writes.keys() <= {FD}
        queued_up += c.writes.get(FD, b"")
        up = b"" if 121 <= t < release else queued_up
        queued_up = queued_up[len(up) :]
        accept = [(8, V4)] if t == 1 else []
        if path:
            room.attempts.clear()
            room.step_wire(t, accept, {8: up})
        else:
            room.step(t, accept=accept, receive=[(8, up)] if up else ())
        if t == 2:
            setup(room, path)
        assert room.writes.keys() <= {8}
        sent = room.writes.get(8, b"")
        staged = [(fd, len(event)) for fd, event in room.attempts]
        assert staged == [(8, 72)] * len(frames(sent))
        queued_down += sent
        down = b"" if release <= t < 126 else queued_down
        queued_down = queued_down[len(down) :]
        if mode == "damage" and t == 126:
            # One altered digit in a real length-prefixed payload. No other changes.
            assert down.count(b'"tick":197') == 1
            damaged = down.replace(b'"tick":197', b'"tick":196')
            assert [
                a for a, b in zip(frames(down), frames(damaged), strict=True) if a != b
            ] == [{"LifeQueuedDeath": {"entity_id": 93, "tick": 197}}]
            down = damaged
        wire.append((up, sent, down))
        row = c.step_wire(down, None) if path else c.step(data=down)
        assert not any(c.bufs.values()) and not any(room.bufs.values())
        assert row["connected"] and row["id"] == OWNER and row["tick"] == max(2, t)
        changes.extend(
            (t, k)
            for k in compare_decoded(
                frames(down), row["remote"], c.incoming if path else c.remote, prior_x
            )
        )
        if t == 119:
            assert row["game"] == 2 and not c.writes
            submit(c, path, text)
            assert events(c, path) == row["events"] + requests(text)
        states.append((client_state(c, row), state(room, rl), state(c, cl)))
        deaths.extend(t for e in row["events"] if e == DEAD)
        writes.extend(
            (t, e) for e in frames(sent) if e == DEAD or "LifeQueuedDeath" in e
        )
        if c.saved:
            break
    [blob] = c.saved
    assert not (queued_up or queued_down or c.writes)
    assert used == [(92, 0), (92, 1), (93, 0), (93, 1)]
    assert changes == [(2, "PosInfo"), (2, "PosInfo"), (126, "EffectInfo")]
    assert frames(wire[119][0]) == requests(text)
    assert frames(wire[release - 1][0]) == [
        {"TickRequest": {}},
        {"FunctionsCalculated": {}},
    ]
    due = release + 73
    effective = due - int(mode == "damage")
    assert t == release + 190 and len(wire) == t
    assert writes == [
        (release, {"LifeQueuedDeath": {"entity_id": 93, "tick": due}}),
        (due, DEAD),
    ]
    assert deaths == ([196, 197] if mode == "damage" else [due])
    for j, (_, a, b) in enumerate(states, 1):
        for actual, begin, stop in [(a, release, due), (b, 126, effective)]:
            assert actual[0] == ({92: 1, 93: int(j < stop)} if j >= 2 else {})
            assert actual[2] == ({stop: [93]} if begin <= j < stop else {})
            if j < stop:
                assert not actual[1]
            else:
                assert actual[1] == {93: due if j >= due else stop}
    [vec] = rp
    assert cp == rp and len(vec) == 2106 * 16
    assert c.counts == [67 + int(mode == "damage")]
    return blob, vec, wire, states, deaths


def playback(path, packed, expected, mode, seek):
    natural = mode == "natural"
    shooter, target = (230, 232) if natural else (92, 93)
    end = 313 if mode == "earlier" else 314
    checkpoints = [126, end - 51, end]
    count = 77 if natural else 67 + int(mode == "damage")
    p = CampaignPlayback(path)
    p.shots, p.opening_clocks, p.clock_writes, p.decoded = 1, [], [], []
    for line in gzip.decompress(packed).splitlines():
        row = json.loads(line)
        life = row["event"].get("LifeInfo")
        label = ["life", life["entity_id"], life["alive"]] if life else ["other"]
        p.decoded.append((row["tick"], label))
    points = []
    m = p.m

    def store(u, *_):
        assert u.reg_read(SI) & 0xFFFFFFFF == shooter
        if not path:
            assert m.rq(u.reg_read(x86.UC_X86_REG_RSP)) == 0x3E44D9
        vec = u.reg_read(x86.UC_X86_REG_RDX)
        n = m.rq(vec + 16)
        assert n == 2106 and n <= m.rq(vec)
        points.append(m.rd(m.rq(vec + 8), n * 16))

    pc = m.pick("::GraphwarFunctionManager>::set_function_points") if path else 0x456810
    m.uc.hook_add(UC_HOOK_CODE, store, begin=pc, end=pc)
    m.uc.ctl_flush_tb()
    p.load_expected(
        Reader(path), packed, count, checkpoints, [6 if natural else 2, end]
    )
    p.observe()
    p.step("frame", 0)
    if seek:
        for _ in checkpoints[1:]:
            p.step("next", 0)
            p.step("frame", 0)
    else:
        p.step("toggle", 0)
        for _ in range(checkpoints[0], end):
            p.step("frame", T + 1)
        p.step("frame", 0)
    p.step("frame", 0)
    assert points == [expected]
    final = p.logs[-1]
    assert final["cursor"] == count - 1
    assert (final["state"], final["clock"], final["winner"], final["turn"]) == (
        6,
        end,
        0,
        1,
    )
    assert final["life"] == [(shooter, 1), (target, 0)]
    stamps = [126 if seek else (196 if mode in ("damage", "earlier") else 197)]
    if mode == "damage":
        stamps.append(196 if seek else 197)
    assert p.applied == [(stamp, ["life", target, False]) for stamp in stamps]
    assert final["death"] == {target: stamps[-1]}
    assert len(p.logs) == (7 if seek else end - 121)
    assert [i for row in p.logs for i, _, _ in row["events"]] == list(range(count))
    print("jump" if seek else "clock", mode, len(p.logs), stamps, flush=True)
    return p.logs


def normalized(blob):
    mapping = {92: 230, 93: 232, 95: 234, 96: 235}

    def rename(m):
        return m[1] + str(mapping[int(m[2])]).encode()

    rg = rb'("(?:soldier_id|owner_id|entity_id|effect_id)":)([0-9]+)(?=[},])'
    rows = gzip.decompress(blob).splitlines(keepends=True)
    assert "FunctionFire" in json.loads(rows[55])["event"]
    return [re.sub(rg, rename, row) for row in rows[54:]]


def trial(inputs, tape, path):
    seen = {}
    for mode in ("base", "damage", "earlier"):
        gc.collect()
        blob, vec, traffic, states, deaths = run(path, inputs, mode)
        print(
            mode,
            len(blob),
            sha256(blob).hexdigest(),
            len(vec) // 16,
            sha256(vec).hexdigest(),
            deaths,
            flush=True,
        )
        seen[mode] = (blob, vec, traffic, states)
    base, damage, earlier = seen.values()
    assert base[1] == damage[1] == earlier[1]
    assert base[3] != damage[3]
    assert all(a[:2] == b[:2] for a, b in zip(base[2], damage[2], strict=True))
    assert [
        i for i, (a, b) in enumerate(zip(base[2], damage[2], strict=True), 1) if a != b
    ] == [126]
    # Open the reference suffix only after the room sessions and saves are complete.
    file, index = tape
    frozen = file.read_bytes()
    raw = gzip.decompress(frozen).splitlines(keepends=True)[index:]
    assert len(raw) == 13
    ref = normalized(base[0])
    assert ref == raw, (
        "suffix",
        [i for i, pair in enumerate(zip(ref, raw)) if pair[0] != pair[1]],
    )
    extra = normalized(damage[0])
    assert extra[:10] + extra[11:] == raw
    assert extra[10] == raw[10].replace(b'"tick":197', b'"tick":196')
    early = normalized(earlier[0])
    assert [i for i, (a, b) in enumerate(zip(early, raw, strict=True)) if a != b] == [
        6,
        7,
        8,
        10,
        11,
        12,
    ]
    print("suffix", len(raw), sum(map(len, raw)), "bytes", flush=True)
    logs = {}
    for mode, blob in [("natural", frozen)] + [(k, v[0]) for k, v in seen.items()]:
        for seek in (False, True):
            gc.collect()
            logs[mode, seek] = playback(path, blob, base[1], mode, seek)
    return seen, logs


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    opt = p.parse_args()
    if not __debug__:
        p.error("requires assertions")
    assert all(v == 62 for v in player_elf_machines(opt.player).values())
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    inputs, tape = choose(opt.snapshot)
    reference = trial(inputs, tape, None)
    for path in opt.player:
        assert trial(inputs, tape, path) == reference
    print("PASS", 1 + len(opt.player), "libraries, each 3 rooms, 8 playbacks")


if __name__ == "__main__":
    main()
