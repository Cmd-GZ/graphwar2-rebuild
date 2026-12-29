#!/usr/bin/env python3
"""Follow consecutive +/- requests through paired offline Linux Setup rooms.

A slash separates server ticks. The two hash inputs make the new fifth soldier
either the last entry or an earlier entry in the owner's iteration order.
"""

import argparse
from collections import Counter
import gc
from hashlib import sha256
from pathlib import Path

if not __debug__:
    raise SystemExit("soldier_cap requires assertions. Run without -O or -OO.")

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from id_maker_oracle import LINUX
from linux_oracle import REF_DIR, SHA256, emu
from player_machine import DI, SI, player_elf_machines
from result_authority_player import TCP
from team_choice import CLOCK, observe, tables
from turn_opening_order import HELLO, JOIN, V4, V6, frame, room

PID = 94
REQUESTS = {
    "+": frame("AddSoldierRequest", player_id=PID),
    "-": frame("RemoveSoldierRequest", player_id=PID),
}
CODES = {"+": 16, "-": 17}
ORDER = {77: (97, 99, 95, 96, 98), 9: (95, 96, 97, 98, 99)}
CASES = ((5, "-+"), (5, "-/+"), (4, "+-"), (4, "+/-"), (5, "--"), (5, "-/-"))


def snapshot(m):
    ptr, n = m.rq(m.gsm + 152), m.rq(m.gsm + 160)
    assert n <= 2
    pending = tuple(m.u32(ptr + i * 4) for i in range(n))
    _, soldiers, _ = tables(m)
    ids = tuple(x for x, owner in soldiers.items() if owner == PID)
    return m.u32(LINUX if isinstance(m, room.Server) else m.ident), ids, pending


def watch(m):
    ref = isinstance(m, room.Server)
    m.records = []
    request = (
        0x3DEE00
        if ref
        else m.pick(
            f"::GraphwarRemoteEventHandler>::handle_client_remote_event::<{TCP}>"
        )
    )
    add = 0x3D3530 if ref else m.qadd

    def capture(u, pc, *_):
        ptr = u.reg_read(SI)
        tag = m.rq(ptr) - room.HIGH
        if pc == request:
            assert tag in (16, 17) and u.reg_read(DI) == 89
        else:
            if tag not in (14, 15, 25):
                return
            assert u.reg_read(DI) == m.queue + 24
        m.records.append((tag, m.u32(ptr + 8), snapshot(m)))

    def length(u, access, addr, size, value, *_):
        # Before committing the new Vec length. Contents are read on enqueue.
        assert size == 8 and addr == m.gsm + 160
        m.records.append(("len", value, snapshot(m)))

    for pc in (request, add):
        m.uc.hook_add(UC_HOOK_CODE, capture, begin=pc, end=pc)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, length, begin=m.gsm + 160, end=m.gsm + 160)
    m.uc.ctl_flush_tb()


def run(path, stats, key, start, schedule):
    ref = room.Server(key, 78901)
    player = room.BuiltRoom(path, 78901, first=key)
    for m in (ref, player):
        observe(m)
    now = 0

    def step(data, accept=()):
        nonlocal now
        now += 1
        events = room.server_step(ref, player, now, list(accept), (data, data))
        assert tables(ref) == tables(player) and snapshot(ref) == snapshot(player)
        stats.update(
            ticks=1,
            events=len(events),
            sends=len(ref.attempts),
            bytes=sum(map(len, ref.writes.values())),
        )
        return events

    step({8: HELLO, 9: HELLO}, [(8, V4), (9, V6)])
    step({8: CLOCK + JOIN})
    step({9: CLOCK + frame("NewPlayerRequest", connection_id=90)})
    for _ in range(start - 2):
        step({8: REQUESTS["+"]})
    cursor, ids, pending = snapshot(ref)
    assert cursor == 95 + start and not pending
    assert ids == tuple(x for x in ORDER[key] if x < cursor)
    for m in (ref, player):
        watch(m)
    log = []
    for actions in schedule.split("/"):
        for m in (ref, player):
            m.records.clear()
        events = step({8: b"".join(REQUESTS[op] for op in actions)})
        assert ref.calls == [[89, CODES[op]] for op in actions]
        assert ref.records == player.records, (ref.records, player.records)
        trace = iter(ref.records)
        emitted = []
        wire = []
        for op in actions:
            assert next(trace) == (CODES[op], PID, (cursor, ids, pending))
            if op == "-":
                victim = ids[-1]
                assert next(trace) == ("len", len(pending) + 1, (cursor, ids, pending))
                pending += (victim,)
                assert next(trace) == (14, victim, (cursor, ids, pending))
                wire.append((14, victim))
            elif len(ids) < 5:
                new = cursor
                cursor += 1
                kind, soldier, snap = next(trace)
                assert kind == 15 and soldier == new
                assert len(snap[1]) == 5 and set(snap[1]) == {*ids, new}
                ids = snap[1]
                if new == 99:
                    assert ids == ORDER[key]
                assert snap == (cursor, ids, pending)
                wire.extend((tag, new) for tag in (15, 24, 56))
                emitted.append(new)
        if pending:
            assert len(set(pending)) == 1
            assert next(trace) == ("len", 0, (cursor, ids, pending))
            tag, victim, snap = next(trace)
            assert (tag, victim) == (25, pending[0])
            assert snap[0] == cursor and not snap[2]
            wire.append((25, victim))
            ids = tuple(x for x in ids if x != victim)
        assert next(trace, None) is None
        assert events[0] == {"Tick": {"current_tick": now}}
        assert snapshot(ref) == (cursor, ids, ())
        players, soldiers, sides = tables(ref)
        assert players == {91: 89, 94: 90}
        assert soldiers == {92: 91, 93: 91, **dict.fromkeys(ids, PID)}
        assert sides == {91: 0, 92: 0, 93: 0, PID: 1, **dict.fromkeys(ids, 1)}
        assert [(fd, room.tag(e)) for fd, e in ref.attempts] == [
            (fd, tag) for tag, _ in wire for fd in (8, 9)
        ]
        for fd in (8, 9):
            assert room.frames(ref.writes[fd]) == events[1:]
        assert len(wire) == len(events) - 1
        for (kind, x), event in zip(wire, events[1:], strict=True):
            assert (
                event
                == {
                    14: {"EntityRemoved": {"entity_id": x}},
                    15: {"SoldierInfo": {"soldier_id": x, "player_id": PID}},
                    24: {"TeamInfo": {"entity_id": x, "team": "Team2"}},
                    25: {"RemoveTeam": {"entity_id": x}},
                    56: {
                        "EntityEffectInfo": {
                            "entity_id": x,
                            "effect_type": "DeathEffect",
                        }
                    },
                }[kind]
            )
        log.append((actions, emitted, pending, ids))
        pending = ()
    print("key", key, "initial", start, schedule, "steps", log, "next", cursor)
    stats.update(rooms=1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    args = parser.parse_args()
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    print("Linux reference", SHA256)
    assert set(player_elf_machines(args.player).values()) == {62}
    for path in args.player:
        digest = sha256(path.read_bytes()).digest()
        stats = Counter()
        for key in ORDER:
            for n, ops in CASES:
                run(path, stats, key, n, ops)
                gc.collect()
        assert sha256(path.read_bytes()).digest() == digest
        assert stats == dict(ticks=86, events=614, sends=1056, bytes=53260, rooms=12), (
            stats
        )
        print("Matched per ELF", dict(stats))


if __name__ == "__main__":
    main()
