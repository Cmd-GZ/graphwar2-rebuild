#!/usr/bin/env python3
"""Check Setup team selection through two Linux servers with scripted peer frames.

Keep the original and player rooms independent. In addition to matching wire
bytes, trace which entries the original counts and what is queued at selection.
"""

import argparse
from collections import Counter
import gc
from hashlib import sha256
from pathlib import Path
from struct import unpack
from unittest.mock import patch

if not __debug__:
    raise SystemExit("team_choice requires assertions. Run without -O or -OO.")

from unicorn import UC_HOOK_CODE
from id_maker_oracle import LINUX
from linux_oracle import LinuxOracle, REF_DIR, SHA256, emu
from player_machine import AX, DI, DX, R8, R9, SI, SP, player_elf_machines
import result_authority_player as harness
from turn_opening_order import HELLO, JOIN, V4, V6, frame, room, teams

CLOCK = frame("TickRequest")
BOT = frame("NewBotRequest", connection_id=89, level=3)
PLUS = frame("AddSoldierRequest", player_id=91)
MINUS = frame("RemoveSoldierRequest", player_id=94)
# Move from one human on each team to three players with opposing majorities.
THREE = (PLUS, BOT, MINUS, frame("RemoveSoldierRequest", player_id=98))
ROSTER = [13, 24, 61] + [15, 24, 56] * 2


def tables(m):
    def ids(slot):
        table = m.managers[slot] + 24
        return {m.u32(p): m.u32(p + 4) for p in LinuxOracle.buckets(m, table, 8)}

    return ids(4), ids(5), dict(teams(m))


def queued(m):
    cap, base, head, n = unpack("<4Q", m.rd(m.queue + 24, 32))
    assert 0 < n <= cap and not m.rq(m.queue + 72) and not m.rd(m.queue + 80, 1)[0]
    result = []
    for i in range(n):
        p = base + 72 * ((head + i) % cap)
        tag = m.rq(p) - room.HIGH
        result.append((tag, m.u32(p + 8)))
    return result


def observe(m):
    original = isinstance(m, room.Server)
    room.observe_server(m)
    if not original:
        for i, name in (
            (4, "player_manager"),
            (5, "soldier_manager"),
            (10, "team_manager"),
        ):
            m.managers[i] = m.manager(name)
    m.selections, m.assigned = [], []

    def hook(pc, callback):
        m.uc.hook_add(UC_HOOK_CODE, callback, begin=pc, end=pc)

    def entry(u, *_):
        assert u.reg_read(DI) == m.managers[10] and m.rq(m.managers[10] - 8) == 1
        if original:
            assert m.rq(u.reg_read(SP)) == 0x473AE5
            m.scan, m.tally, m.picked = [], (0, 0), None
        m.selections.append((tables(m), queued(m)))

    def assign(u, *_):
        assert (
            u.reg_read(DI) == m.managers[10] and m.rq(m.managers[10] - 8) == 2**64 - 1
        )
        m.assigned.append((u.reg_read(SI) & 0xFFFFFFFF, u.reg_read(DX) & 255))

    def trace(u, pc, *_):
        # R9 points just past the live bucket. The empty table skips cmp.
        if pc == 0x3C1BD6:
            end = u.reg_read(R9)
            m.scan.append((m.u32(end - 8), m.rd(end - 4, 1)[0]))
        elif pc == 0x3C1C1C:
            m.tally = u.reg_read(AX) & 0xFFFFFFFF, u.reg_read(R8) & 0xFFFFFFFF
        else:
            assert pc == 0x473AE5
            m.picked = u.reg_read(AX) & 255

    for pc, method, callback in (
        (0x3C1B40, "get_most_empty_team", entry),
        (0x3C17D0, "add_to_team", assign),
    ):
        hook(pc if original else m.pick("::GraphwarTeamManager>::" + method), callback)
    if original:
        for pc in (0x3C1BD6, 0x3C1C1C, 0x473AE5):
            hook(pc, trace)
    m.uc.ctl_flush_tb()


def decision(ref, events):
    (players, soldiers, sides), queue = ref.selections[-1]
    pid = room.get(events, "PlayerInfo")["player_id"]
    assert (
        queue[-1] == (13, pid)
        and set(sides) == (players.keys() - {pid}) | soldiers.keys()
    )
    assert pid not in sides and all(sides[s] == sides[p] for s, p in soldiers.items())
    assert len(ref.scan) == len(sides) and dict(ref.scan) == sides
    groups = []
    for team in (0, 1):
        side = {k for k, v in sides.items() if v == team}
        groups.append([sorted(side & group.keys()) for group in (players, soldiers)])
    counts = tuple(tuple(map(len, pair)) for pair in groups)
    assert ref.tally == tuple(map(sum, counts))
    assert ref.rq(ref.managers[10] - 8) == 0
    chosen = int(ref.tally[0] > ref.tally[1])
    assert ref.picked == chosen
    new = [(pid + k, chosen) for k in range(3)]
    assert ref.assigned[-3:] == new
    assert [e["TeamInfo"] for e in events if "TeamInfo" in e][-3:] == [
        {"entity_id": x, "team": f"Team{t + 1}"} for x, t in new
    ]
    return groups, counts, chosen + 1, queue, pid


def run(path, stats, name, before, expected, human=False, prefix=b""):
    ref, player = room.Server(77, 78901), room.BuiltRoom(path, 78901, first=77)
    for m in (ref, player):
        observe(m)
    now = 0

    def step(data, accept=()):
        nonlocal now
        now += 1
        for m in (ref, player):
            m.selections.clear()
            m.assigned.clear()
        events = room.server_step(ref, player, now, list(accept), (data, data))
        assert tables(ref) == tables(player)
        assert ref.selections == player.selections and ref.assigned == player.assigned
        n = sum(kind in (8, 9) for _, kind in ref.calls)
        assert len(ref.selections) == n <= 1
        stats.update(
            ticks=1,
            events=len(events),
            sends=len(ref.attempts),
            bytes=sum(map(len, ref.writes.values())),
            selections=n,
        )
        if n:
            return decision(ref, events)
        return None

    step({8: HELLO, 9: HELLO}, [(8, V4), (9, V6)])
    assert step({8: CLOCK + JOIN})[2:] == (1, [(13, 91)], 91)
    assert step({9: CLOCK + frame("NewPlayerRequest", connection_id=90)})[2:] == (
        2,
        [(13, 94)],
        94,
    )
    for data in before:
        step({8: data})
        if data == MINUS or data == PLUS:
            ids = [14, 25] if data == MINUS else [15, 24, 56]
            assert [(fd, room.tag(e)) for fd, e in ref.attempts] == [
                (peer, tag) for tag in ids for peer in (8, 9)
            ]
    if human:
        cid = ref.u32(LINUX)
        assert not prefix
        step({10: HELLO}, [(10, "192.0.2.3")])
        assert (
            room.get(room.frames(ref.writes[10]), "NewConnection")["connection_id"]
            == cid
        )
        data = {10: CLOCK + frame("NewPlayerRequest", connection_id=cid)}
    else:
        data = {8: prefix + BOT}
    groups, counts, team, queue, pid = step(data)
    assert (counts, team) == expected, (name, counts, team)
    startup = {b"": [], MINUS: [14], PLUS: [15, 24, 56]}[prefix]
    if human:
        assert ref.calls == [[cid, 1], [cid, 8]]
    else:
        expected_calls = {b"": [], MINUS: [[89, 17]], PLUS: [[89, 16]]}[prefix]
        assert ref.calls == expected_calls + [[89, 9]]
    assert [t for t, _ in queue] == startup + [13]
    if len(before) >= 4:
        extra = [101] if name == "unequal" else []
        right = [99, 100] if name == "no-soldier" else [95, 99]
        assert groups == [[[91], [92, 93, 97] + extra], [[94, 98], right]]
        assert pid == 101 + len(extra) + int(human)
    if prefix == PLUS:
        assert queue[:-1] == [(15, 97), (24, 97), (56, 97)]
    if prefix == MINUS:
        assert queue[0] == (14, 96) and 96 in groups[1][1] and 96 not in tables(ref)[2]
    order = [(fd, room.tag(e)) for fd, e in ref.attempts]
    expected_order = [(10, 2)] if human else []
    for kind in (
        startup + ROSTER + ([] if human else [10]) + ([25] if prefix == MINUS else [])
    ):
        recipients = [10, 8, 9] if human else [8] if kind == 10 else [8, 9]
        expected_order.extend((fd, kind) for fd in recipients)
    assert order == expected_order
    print(
        name,
        "guest" if human else "bot",
        "tick",
        now,
        groups,
        "scan",
        [p for p, _ in ref.scan],
        "tally",
        ref.tally,
        "queue",
        queue,
        "pid",
        pid,
        "team",
        team,
        "writes",
        {fd: [kind for f, kind in order if f == fd] for fd in sorted(ref.writes)},
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path, required=True, action="append")
    args = parser.parse_args()
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    print("Linux reference", SHA256)
    assert set(player_elf_machines(args.player).values()) == {62}, (
        "expected Linux x86-64 shared objects"
    )
    for path in args.player:
        digest = sha256(path.read_bytes()).digest()
        stats = Counter()
        # Extend only the host-side fd allowlist for a third independent peer.
        with patch.object(harness, "CLIENTS", (8, 9, 10)):
            for human in (False, True):
                run(path, stats, "tie", THREE, (((1, 3), (2, 2)), 1), human)
                gc.collect()
                run(
                    path,
                    stats,
                    "no-soldier",
                    (PLUS, BOT, MINUS, MINUS),
                    (((1, 3), (2, 2)), 1),
                    human,
                )
                gc.collect()
                run(
                    path,
                    stats,
                    "unequal",
                    THREE + (PLUS,),
                    (((1, 4), (2, 2)), 2),
                    human,
                )
                gc.collect()
            for name, action, same, split in (
                ("subtract", MINUS, (((1, 2), (1, 2)), 1), (((1, 2), (1, 1)), 2)),
                ("add", PLUS, (((1, 3), (1, 2)), 2), (((1, 3), (1, 2)), 2)),
            ):
                run(path, stats, name + "-same", (), same, prefix=action)
                gc.collect()
                run(path, stats, name + "-split", (action,), split)
                gc.collect()
        assert sha256(path.read_bytes()).digest() == digest
        assert stats == dict(
            ticks=71, events=702, sends=1369, bytes=70604, selections=36
        ), stats
        print("Matched 10 rooms per ELF", dict(stats))


if __name__ == "__main__":
    main()
