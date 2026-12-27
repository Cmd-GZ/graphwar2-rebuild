#!/usr/bin/env python3
"""Separate same-tick request order from the first turn's random rotation.

Run the two Linux server ELFs in Unicorn with two in-memory connections.
Each mode uses four fresh rooms per ELF. Swap two requests on one stream
with identical random inputs. In two independent artificial controls flip
bit 63 of the rotation draw or bit 1 of the empty turn map's first hash key.
"""

import argparse
from collections import Counter
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from unittest.mock import patch

if not __debug__:
    raise SystemExit("turn_opening_order requires assertions. Run without -O or -OO.")

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from id_maker_oracle import LINUX
from linux_oracle import LinuxOracle, REF_DIR, SHA256, emu
from player_machine import DI, SI
import ring_room_opening as room
from server_connection_oracle import V4, V6, frame
from turn_lifetime_oracle import read_roster
from turn_shuffle import observe_shuffle

HELLO = frame("NewConnectionRequest", major_version="2.0", minor_version="60")
JOIN = frame("NewPlayerRequest", connection_id=89)
ADD = frame("AddSoldierRequest", player_id=94)
MODE = frame("TurnModeChangeRequest")
START = frame("GameStartRequest")
# Both server harnesses use 00..1f as ThreadRng entropy. These are the last
# four words of the current buffer, after obstacle and soldier placement.
WORDS = (1627445697, 95473032, 3615757994, 1830836112)


def pending(m):
    # Keep the third player's ID and the actual waiting order. The drawing
    # probe's two-player guard and sorted view are restored after each case.
    p, n = unpack("<QQ", m.rd(m.gsm + 80, 16))
    assert n <= 3
    return m.rd(m.gsm + 288, 1)[0], tuple(m.u32(p + 4 * i) for i in range(n))


def teams(m):
    table = m.rq(m.managers[10] + 24) + 24
    return [(m.u32(p), m.rd(p + 4, 1)[0]) for p in LinuxOracle.buckets(m, table, 8)]


def tables(m):
    def pairs(table):
        return [(m.u32(p), m.u32(p + 4)) for p in LinuxOracle.buckets(m, table, 8)]

    players, soldiers = (m.managers[i] + 24 for i in (4, 5))
    turn = m.rq(m.turn + 24)
    keys = [unpack("<QQ", m.rd(p + 32, 16)) for p in (players, soldiers, turn + 64)]
    assert keys == [(127, 78901), (130, 78901), (m.turn_key, 78901)]
    return pairs(players), pairs(soldiers), teams(m), read_roster(m, turn)


def clock(m):
    turn = m.rq(m.turn + 24)
    return unpack("<II", m.rd(turn + 56, 8)), m.rd(turn + 112, 1)[0]


def observe(m, flip, rekey):
    original = isinstance(m, room.Server)
    room.observe_server(m)
    if not original:
        for i, name in ((4, "player_manager"), (5, "soldier_manager"), (10, "team_manager")):
            m.managers[i] = m.manager(name)
    m.issued, m.counts, m.queries = [], [], []
    m.buffer = m.before = None
    m.turn_key = 159

    def issue(u, access, p, size, value, _):
        assert size == 4 and value == m.u32(p) + 1
        request = tuple(m.calls[-1]) if m.calls else None
        m.issued.append((m.u32(m.tick + 64), request, value - 1))

    def choose(u, *_):
        assert u.reg_read(DI) == m.managers[10]
        m.counts.append(Counter(side for _, side in teams(m)))

    def cursor(expected):
        assert m.rq(m.buffer + 304) == 8 and m.rq(m.buffer + 256) == expected

    def ownership(locked):
        assert m.u32(m.rq(m.turn + 24) + 16) == int(locked)
        assert m.rq(m.managers[10] - 8) == int(locked)

    def shuffle(p, n, rng):
        ownership(False)
        assert m.buffer is None and n == 3
        m.input_ids = list(unpack("<3I", m.rd(p, 12)))
        m.buffer = rng + 16
        cursor(60)
        assert unpack("<4I", m.rd(m.buffer + 240, 16)) == WORDS
        if rekey:
            # Separate turn buckets from player buckets without moving any entries.
            table = m.rq(m.turn + 24) + 64
            assert m.rq(table + 24) == 0 and m.rq(table + 32) == m.turn_key
            m.turn_key ^= 2
            m.wr(table + 32, pack("<Q", m.turn_key))

    def lookup(u, *_):
        if m.buffer is None or m.before is not None:
            return
        assert u.reg_read(DI) == m.managers[10]
        ownership(True)
        cursor(62)  # Fisher-Yates is over, the u64 offset draw is still pending.
        if flip and not m.queries:
            p = m.buffer + 255
            m.wr(p, bytes([m.rd(p, 1)[0] ^ 0x80]))
        m.queries.append(u.reg_read(SI) & 0xFFFFFFFF)

    def rotate(u, *_):
        assert u.reg_read(DI) == m.turn and m.before is None and m.queries
        ownership(False)
        cursor(64)
        words = unpack("<4I", m.rd(m.buffer + 240, 16))
        assert words == (*WORDS[:3], WORDS[3] ^ (int(flip) << 31))
        m.before = tables(m)

    ident = LINUX if original else m.ident
    m.uc.hook_add(UC_HOOK_MEM_WRITE, issue, begin=ident, end=ident)
    for addr, symbol, callback in (
        (0x3C1B40, "::GraphwarTeamManager>::get_most_empty_team", choose),
        (0x3C2120, "::GraphwarTeamManager>::get_team", lookup),
        (0x463DA0, "::GraphwarTurnManager>::next_turn", rotate),
    ):
        pc = addr if original else m.pick(symbol)
        m.uc.hook_add(UC_HOOK_CODE, callback, begin=pc, end=pc)
    observe_shuffle(m, original, shuffle)
    m.uc.ctl_flush_tb()


def check_opening(m, join_first, simultaneous, flip):
    third = 97 if join_first else 98
    add = 100 if join_first else 97
    tags = [8, 16] if join_first else [16, 8]
    assert m.calls == [[89, tag] for tag in tags + ([20] if simultaneous else []) + [31]]
    assert [i for _, _, i in m.issued] == list(range(89, 102))
    requests = [8, 8, 8, 16] if join_first else [16, 8, 8, 8]
    assert [req for tick, req, _ in m.issued if tick == 4] == [
        (89, tag) for tag in requests + [31]
    ]
    assert m.counts == [{}, {0: 3}, {0: 3, 1: 3 if join_first else 4}]
    players, soldiers, sides, before = m.before
    assert dict(players) == {91: 89, 94: 90, third: 89}
    assert dict(soldiers) == {
        92: 91, 93: 91, 95: 94, 96: 94, add: 94, third + 1: third, third + 2: third,
    }
    assert [dict(sides)[pid] for pid in (91, 94, third)] == [0, 1, 0]
    assert m.input_ids == [pid for pid, _ in players]
    assert m.input_ids == ([97, 91, 94] if join_first else [91, 94, 98])
    assert m.queries == ([94, 97, 94, 91] if join_first else [98, 91, 94, 91])

    # Distinguish the rotated order from the turn map's iteration order.
    order = [91, 98, 94] if flip else [94, 91, third]
    assert before["order"] == order and before["current"] == 0
    entries = before["entries"]
    buckets = [94, 98, 91] if m.turn_key == 157 else m.input_ids
    assert [pid for pid, _, _ in entries] == buckets
    for pid, ids, index in entries:
        assert index == 0 and ids == [sid for sid, owner in soldiers if owner == pid]
    selected = [(pid, ids[1]) for pid, ids, _ in entries if simultaneous or pid == order[1]]
    active = dict(selected)
    after = dict(
        order=order,
        current=int(not simultaneous),
        entries=[[pid, ids, int(pid in active)] for pid, ids, _ in entries],
    )
    assert tables(m) == (players, soldiers, sides, after)
    assert pending(m) == (2, tuple(active.values()))
    assert clock(m) == ((1, 3604), simultaneous)

    raw = m.writes[8]
    assert raw == m.writes[9]
    wire = room.frames(raw)
    assert [fd for fd, _ in m.attempts] == [8, 9] * len(wire)
    wait = wire.index(room.WAIT)
    assert room.indices(wire, "GameStateInfo") == [wait]
    assert room.indices(wire, "EndOfTurnInfo") == [wait - 1]
    assert room.indices(wire, "TurnInfo") == list(range(wait - 1 - len(selected), wait - 1))

    def fields(rows, event, first, second):
        return [(e[event][first], e[event][second]) for e in rows if event in e]

    turns = fields(wire, "TurnInfo", "player_id", "soldier_id")
    assert turns == selected
    tail = wire[wait + 1 :]
    assert fields(tail, "PlayerInfo", "player_id", "connection_id") == players
    assert fields(tail, "SoldierInfo", "soldier_id", "player_id") == soldiers
    assert [e for e in tail if "TurnModeInfo" in e] == [
        room.BOTH if simultaneous else room.SEQUENTIAL
    ]
    print("order", order, "TurnInfo", turns)
    return raw, turns


@patch.object(room, "pending", pending)
def trial(path, join_first, simultaneous, flip, counts, *, rekey=False):
    name = "join/add" if join_first else "add/join"
    mode = "simultaneous" if simultaneous else "sequential"
    control = "flip turn hash bit" if rekey else "natural"
    print(name, mode, "flip rotation bit" if flip else control)
    ref = room.Server(77, 78901)
    player = room.BuiltRoom(path, 78901, first=77)
    for m in (ref, player):
        observe(m, flip, rekey)
    assert room.subscriber_maps(ref) == room.subscriber_maps(player)
    commands = JOIN + ADD if join_first else ADD + JOIN
    script = (
        {8: HELLO, 9: HELLO},
        {8: JOIN},
        {9: frame("NewPlayerRequest", connection_id=90)},
        {8: commands + (MODE if simultaneous else b"") + START},
    )
    for tick, data in enumerate(script, 1):
        accept = [(8, V4), (9, V6)] if tick == 1 else []
        events = room.server_step(ref, player, tick, accept, (data, data))
        assert len(events) == len(ref.delivered) == len(player.delivered) > 0
        assert ref.issued == player.issued and ref.counts == player.counts
        assert tables(ref) == tables(player) and clock(ref) == clock(player), tick
        counts.update(
            ticks=1, events=len(events), sends=len(ref.attempts),
            bytes=sum(map(len, ref.writes.values())),
        )
    assert ref.before == player.before and ref.queries == player.queries
    assert ref.input_ids == player.input_ids
    return check_opening(ref, join_first, simultaneous, flip)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--player", type=Path, required=True, help="Unstripped Linux x86-64 player .so"
    )
    args = parser.parse_args()
    path = args.player.resolve()
    if not path.is_file():
        parser.error(f"Player library not found: {path}")
    image = path.read_bytes()
    if (
        image[:7] != b"\x7fELF\x02\x01\x01"
        or image[16:20] != pack("<HH", 3, 62)
        or b".symtab\0" not in image
    ):
        parser.error("Expected an unstripped Linux x86-64 shared library")
    digest = sha256(image).digest()
    del image
    reference = REF_DIR / "game/libgraphwarrust.so"
    if not reference.is_file() or sha256(reference.read_bytes()).hexdigest() != SHA256:
        parser.error(f"Expected {reference} with SHA-256 {SHA256}")
    emu.SO = str(reference)
    print("Linux reference", SHA256)
    counts = [Counter(), Counter(), Counter()]
    for simultaneous in (False, True):
        runs = []
        for join_first, flip in ((False, False), (True, False), (False, True)):
            runs.append(trial(path, join_first, simultaneous, flip, counts[flip]))
            gc.collect()
        (base, first), (_, swapped), (control, changed) = runs
        by_map, reordered = trial(path, False, simultaneous, False, counts[2], rekey=True)
        gc.collect()
        if simultaneous:
            assert first == changed == [(91, 93), (94, 95), (98, 100)]
            assert swapped == [(97, 98), (91, 93), (94, 95)]
            assert base == control
            assert reordered == [(94, 95), (98, 100), (91, 93)]
            assert room.indices(room.frames(base), "TurnInfo") == [49, 50, 51]
            a, b, c = [frame("TurnInfo", player_id=p, soldier_id=s) for p, s in first]
            assert base.count(a + b + c) == 1
            assert base.replace(a + b + c, b + c + a) == by_map
        else:
            assert base == by_map and first == reordered
            assert first == swapped == [(91, 93)] and changed == [(98, 100)]
            old = frame("TurnInfo", player_id=91, soldier_id=93)
            new = frame("TurnInfo", player_id=98, soldier_id=100)
            assert room.indices(room.frames(base), "TurnInfo") == [48]
            assert base.count(old) == 1 and base.replace(old, new) == control
    assert sha256(path.read_bytes()).digest() == digest, "player changed during run"
    assert counts == [
        dict(ticks=16, events=558, sends=1052, bytes=64626),
        dict(ticks=8, events=279, sends=526, bytes=32316),
        dict(ticks=8, events=279, sends=526, bytes=32314),
    ], counts
    print("Matched per ELF: 4 natural", dict(counts[0]))
    print("2 rotation controls", dict(counts[1]), "2 turn hash controls", dict(counts[2]))


if __name__ == "__main__":
    main()
