#!/usr/bin/env python3
"""G06. Exercise the events around a recording's computation window.

Two framed memory streams, one persistent recipient and the real replay
writer in each guest. Client messages are captured but not looped back.
The server clock steps to selected ticks, it does not simulate idle ticks.
"""

import argparse
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path
from struct import pack

if not __debug__:
    raise SystemExit("replay_window_pair requires assertions; do not use -O")

from unicorn import UC_HOOK_CODE
from function_fire_batches import install
from game_client_oracle import HIGH, SP
from linux_oracle import REF_DIR, SHA256, emu
from match_late_input import FD, PLAYERS, edit, pending, phase, submit, values
from player_machine import DI, SI, player_elf_machines
from replay_storage_pair import linux_sites, player_sites
from result_authority import frames
from room_recorder_pair import RecorderPeer, RecorderRoom
from result_authority_player import OriginalPeer, OriginalRoom
from room_recorder_pair import files, Slots
from server_connection_oracle import V4, V6, frame
from turn_missing_team import HELLO, GO

ACK = frame("FunctionsCalculated")
GZIP = {
    "withdraw": (120, "49fd6d1a26f3b00029d60d8c1a4b447a8fcc41ee860cf5093950ab4226e34e92"),
    "race": (124, "04649ae395125a7693acce964c0c53e175562ff1f8ba363ac88dd2d3d3e7a2c2"),
    "empty": (111, "c4f0f917c498f3deb02656119f32d92af72dcb7b574936ee3493ad991d4b2219"),
    "merged": (109, "989b1ba26aad302885681bfc47b9851513c8dd7555b11272dcf8191efe28f84c"),
    "early": (108, "57777bff43f3aa7767f5d4ec664c6892d7ea800c3797555fb1b49e6a136cbbac"),
    "prefix": (105, "a8aaf44d91cccbd3d8ecf1f01b23911b040e4e5d310b4461e927d043b8141b9d"),
    "ash": (115, "8fa696400e3cbff21de167d40bd412a3e84781a3949a223dcf200091803f04b3"),
    "seed": (115, "c6836115153c2d6de63f3033527df0d911382cf0da6fb5ccf8b7da16dd5df26e"),
    "plain": (111, "18dc20f719c769f80df3efd6301dadb99d52f3f4076602a9c4ba7e463b822538"),
    "single": (108, "cb499c2c7696e343e624f8bf890fa54fca1720f3c10501485f5323fde32bb622"),
    "partial": (116, "04b9d01e36ab873169f371d8bed8f827b9054efb8a678b9be9cc405dba49601d"),
    "none": (116, "f63804ba03a442b4e86be8eaa66762d61cc899ceca3aaa6536033fb6046ea40d"),
}
DEADLINE = {"single": [96], "partial": [92], "none": [96, 92]}
C, S, X, E = "CalculatingResults", "SynchronizingResults", "ExecutingResults", "EndingGame"


class Candidate(RecorderRoom):
    """Permit a clean EOF only on the first peer's stream."""

    def host(self, u, name):
        if name in ("shutdown", "close"):
            assert u.reg_read(DI) == 8 and self.bufs.get(8) is None
            return 0
        if name == "recv" and self.bufs.get(u.reg_read(DI), b"") is None:
            assert u.reg_read(DI) == 8
            return 0
        return super().host(u, name)


def requests(case):
    simultaneous = case in ("partial", "none", "withdraw", "race")
    yield 1, {c: HELLO for c in FD}
    yield 2, {c: frame("NewPlayerRequest", connection_id=c) for c in FD}
    yield 3, {89: frame("TurnModeChangeRequest")} if simultaneous else {}
    yield 4, {89: GO}
    if case == "empty":
        yield 5, {89: None}
        yield 6, {}
    elif case in ("withdraw", "race"):
        yield 5, {89: edit(89, "0") + submit(89), 90: edit(90, "0")}
        if case == "withdraw":
            yield 6, {89: None}
            yield 7, {90: submit(90)}
            yield 8, {90: ACK}
        else:
            yield 6, {89: None, 90: submit(90)}
            yield 7, {90: ACK}
    elif case in DEADLINE:
        yield 5, {89: edit(89, "0") + (submit(89) if case == "partial" else b""), 90: edit(90, "0")}
        yield 3603, {c: frame("TickRequest") for c in FD}
        yield 3604, {}
        yield 3605, {c: ACK for c in FD}
    else:
        skin = (
            b""
            if case == "early"
            else frame(
                "SkinGraphicsRequest",
                entity_id=94,
                graphics_str="bot_3" if case == "ash" else "yellow",
            )
        )
        yield 5, {89: skin + edit(89, "0") + submit(89)}
        yield 6, {c: ACK for c in FD}


def room(path, case):
    m = Candidate(path, 78901) if path else OriginalRoom(78901)
    trace = []
    if not path:

        def tap(u, pc, *_):
            ret = m.rq(u.reg_read(SP)) if pc in (0x470EB0, 0x472470) else None
            trace.append((pc, m.u32(m.tick + 64), ret, pending(m)))

        for pc in (0x470EB0, 0x470F06, 0x470F8A, 0x472470):
            m.uc.hook_add(UC_HOOK_CODE, tap, begin=pc, end=pc)
        m.uc.ctl_flush_tb()
    rows = []
    expected = DEADLINE.get(case, [])
    active = [96, 92] if case in ("partial", "none", "withdraw", "race") else [96]
    start = 3604 if case in DEADLINE else {"withdraw": 7, "race": 6}.get(case, 5)
    for tick, up in requests(case):
        accept = [(8, V4), (9, V6)] if tick == 1 else []
        packets = {FD[c]: wire for c, wire in up.items()}
        if path:
            events = m.step_wire(tick, accept, packets)
        else:
            events = m.step(tick, accept=accept, receive=list(packets.items()))["stream"]
        assert not any(m.bufs.values()) and m.writes.keys() <= {8, 9}
        if tick == 2:
            assert {
                v["connection_id"]: v["player_id"] for v in values(events, "PlayerInfo")
            } == PLAYERS
        if tick == 4:
            assert phase(m) == 2 and pending(m) == active
            assert values(events, "EndOfTurnInfo") == [
                dict(time_mode="Timer1m", end_of_turn_tick=3604)
            ]
        if tick in (5, 3603) and case in DEADLINE:
            assert phase(m) == 2 and pending(m) == expected
        if tick == 5 and case == "empty":
            assert [v["entity_id"] for v in values(events, "EntityRemoved")] == [94, 95, 96]
            assert phase(m) == 5 and not pending(m)
        if tick == start and case != "empty":
            assert phase(m) == 4 and not pending(m)
        rows.append((phase(m), pending(m), events, m.writes.copy()))
    assert phase(m) == (6 if case == "empty" else 5)
    if not path:
        # Only read return PCs on callee entry. Other PCs are call sites.
        assert [addr for addr, *_ in trace] == [0x470EB0, 0x470F06] + [0x470F8A] * len(expected) + [
            0x472470
        ]
        assert all(t == start and ids == expected for _, t, _, ids in trace[:-1])
        assert trace[0][2] == (
            0x4709F1 if case in DEADLINE else 0x476DD7 if case == "empty" else 0x475531
        )
        ending = (start, 0x471AD1) if case == "empty" else (start + 1, 0x3E168D)
        assert trace[-1][1:3] == ending and trace[-1][3] == []
        print(
            case,
            "fire from",
            hex(trace[0][2]),
            "at tick",
            start,
            "pending",
            expected,
            "execute",
            ending[0],
        )
    at = [item for _, _, events, _ in rows for item in events]
    i = at.index({"GameStateInfo": {"game_state": C}})
    assert [r["soldier_id"] for r in values(at[i:], "FunctionFire")] == expected
    assert [r["owner_id"] for r in values(at, "FunctionPoints")] == (
        [] if case == "empty" else [92] if case == "withdraw" else active
    )
    if case in ("withdraw", "race"):
        assert [r["soldier_id"] for r in values(at, "FunctionFire")] == [96, 92]
        assert (at.index({"EntityRemoved": {"entity_id": 96}}) < i) == (case == "withdraw")
    return rows


def kinds(items):
    return [next(iter(e)) for e in items]


def save(m, path, rec):
    # Match the exclusive recorder borrow used by save_game.
    site = player_sites(m, path) if path else linux_sites(Slots(m))
    assert m.rq(rec - 8) == 0
    m.wr(rec - 8, pack("<Q", 2**64 - 1))
    m.invoke(site.save, rec)
    m.wr(rec - 8, bytes(8))
    assert m.rq(rec + 16) == 0


def replay(path, mode, rows):
    wire = [w.get(9, b"") for _, _, _, w in rows]
    if mode == "merged":
        wire[-2:] = [b"".join(wire[-2:])]
    elif mode == "prefix":
        wire.pop()
    seed = 2 if mode == "seed" else 1
    sources = []
    if path:
        m = RecorderPeer(path, seed)
        m.pc, m.remote_pc = m.next_tick, m.remote

        def watch(u, *_):
            m.incoming.append(m.rd(u.reg_read(DI), 72))

        m.uc.hook_add(UC_HOOK_CODE, watch, begin=m.remote, end=m.remote)
    else:
        m = OriginalPeer(seed)
        m.pc, m.remote_pc = 0x518240, 0x3E2830
        m.invoke = m.invoke_sparse

        def publish(u, *_):
            ptr = u.reg_read(SI)
            if m.rq(ptr) == HIGH + 56 and m.rd(ptr + 12, 1) == bytes([3]):
                sources.append((m.rq(u.reg_read(SP)), m.u32(ptr + 8)))

        m.uc.hook_add(UC_HOOK_CODE, publish, begin=0x3D3530, end=0x3D3530)
    rec, callback, _ = install(m, path)
    assert path or callback == 0x3D4FA0
    output, counts = files(m, path, rec)
    m.uc.ctl_flush_tb()
    snapshot = []
    for data in wire:
        r = m.step_wire(data, None) if path else m.step(data=data)
        assert r["connected"] and r["id"] == 90 and m.rq(rec - 8) == 0
        assert kinds(r["remote"]) == kinds(frames(data))
        snapshot.append(
            (r["tick"], r["game"], r["remote"], r["events"], r["writes"], m.rq(rec + 16))
        )
    auto = mode in ("empty", "merged")
    if auto:
        assert (
            len(output) == 1
            and m.rq(rec + 16) == (2 if mode == "merged" else 0)
            and snapshot[-1][1] == 6
        )
    else:
        assert not output and snapshot[-1][1] == (4 if mode == "prefix" else 5)
        save(m, path, rec)
    assert len(output) == 1
    payload = output[0]
    lines = [json.loads(x) for x in gzip.decompress(payload).splitlines()]
    recorded = [row["event"] for row in lines]
    assert counts == [len(lines)] and (len(lines), sha256(payload).hexdigest()) == GZIP[mode]
    states = [v["game_state"] for v in values(recorded, "GameStateInfo")]
    assert states[states.index(C) :] == (
        [C, X, E] if auto else [C, S] if mode == "prefix" else [C, S, X]
    )
    ash = [
        v["entity_id"]
        for v in values(recorded, "EntityEffectInfo")
        if v["effect_type"] == "AshEffect"
    ]
    if mode in ("ash", "seed"):
        remote = [95, 96]
        local = remote if mode == "seed" else remote[::-1]
        assert ash == remote + local
        if not path:
            assert sources == [(0x3E2E32, i) for i in remote] + [(0x474318, i) for i in local]
    else:
        assert not ash and not sources
    if mode == "merged":
        # EndingGame saves and clears before two local removals are dispatched.
        save(m, path, rec)
        assert counts == [109, 2] and len(output) == 2
        assert [json.loads(x) for x in gzip.decompress(output[1]).splitlines()] == [
            {"tick": 7, "event": {"EntityRemoved": {"entity_id": n}}} for n in (96, 95)
        ]
    if not path:
        print(
            "recipient",
            mode,
            "client tick",
            snapshot[-1][0],
            "saved",
            counts,
            "gzip bytes",
            list(map(len, output)),
        )
    return snapshot, output, lines


def contrasts(case, ref):
    if case == "empty":
        split, merged = ref["empty"][2], ref["merged"][2]
        assert split[-4:-2] == [
            json.loads(line) for line in gzip.decompress(ref["merged"][1][1]).splitlines()
        ]
        assert split[:-4] == merged[:-2]
        assert [(x["tick"], y["tick"]) for x, y in zip(split[-2:], merged[-2:], strict=True)] == [
            (8, 7)
        ] * 2
        assert [x["event"] for x in split[-2:]] == [x["event"] for x in merged[-2:]]
    if case == "early":
        # Both server outputs include execution. Only this receiver stopped at sync.
        assert ref["prefix"][2] == ref["early"][2][:-3]
        assert ref["prefix"][0] == ref["early"][0][:-1]
    if case == "ash":
        a, b = ref["ash"][2], ref["seed"][2]
        assert [n for n, pair in enumerate(zip(a, b, strict=True)) if pair[0] != pair[1]] == [
            110,
            111,
        ]


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", required=True)
    args = ap.parse_args()
    assert set(player_elf_machines(args.player).values()) == {62}
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux", SHA256)
    for case, extra in (
        ("withdraw", None),
        ("race", None),
        ("empty", "merged"),
        ("early", "prefix"),
        ("ash", "seed"),
        ("plain", None),
        ("single", None),
        ("partial", None),
        ("none", None),
    ):
        expected = room(None, case)
        modes = [case, extra] if extra else [case]
        controls = {mode: replay(None, mode, expected) for mode in modes}
        contrasts(case, controls)
        gc.collect()
        for path in args.player:
            actual = room(path, case)
            assert actual == expected, ("room", case, path)
            for mode in modes:
                assert replay(path, mode, actual) == controls[mode], ("peer", mode, path)
            gc.collect()
        print("PASS", case, len(args.player), flush=True)


if __name__ == "__main__":
    main()
