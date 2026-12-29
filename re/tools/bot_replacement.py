#!/usr/bin/env python3
"""Replace an owned bot at nine and ten seats in two in-memory Setup rooms."""

import argparse
from collections import Counter
import gc
from hashlib import sha256
from pathlib import Path

if not __debug__:
    raise SystemExit("bot_replacement requires assertions. Run without -O or -OO.")

from unicorn import UC_HOOK_CODE

from id_maker_oracle import LINUX
from linux_oracle import REF_DIR, SHA256, emu
from player_machine import CX, player_elf_machines
from team_choice import BOT, CLOCK, ROSTER, decision, observe, queued, tables
from turn_opening_order import HELLO, JOIN, V4, V6, frame, room


def watch_count(ref):
    """Read the original 10-player check before the conditional jump."""
    ref.checks = []

    def count(u, *_):
        n = u.reg_read(CX)
        assert n == len(tables(ref)[0])
        queue = queued(ref) if ref.rq(ref.queue + 48) else []
        ref.checks.append((n, ref.u32(LINUX), queue))

    ref.uc.hook_add(UC_HOOK_CODE, count, begin=0x473A34, end=0x473A34)
    ref.uc.ctl_flush_tb()


def run(path, stats, size, old, same):
    ref = room.Server(77, 78901)
    player = room.BuiltRoom(path, 78901, first=77)
    for m in (ref, player):
        observe(m)
    watch_count(ref)
    now = 0

    def step(data, accept=()):
        nonlocal now
        now += 1
        ref.checks.clear()
        for m in (ref, player):
            m.selections.clear()
            m.assigned.clear()
        events = room.server_step(ref, player, now, list(accept), (data, data))
        assert ref.selections == player.selections and ref.assigned == player.assigned
        assert tables(ref) == tables(player)
        assert events[0] == {"Tick": {"current_tick": now}}
        stats.update(
            ticks=1,
            events=len(events),
            frames=len(ref.attempts),
            bytes=sum(map(len, ref.writes.values())),
            choices=len(ref.selections),
        )
        return events

    step({8: HELLO, 9: HELLO}, [(8, V4), (9, V6)])
    step({8: CLOCK + JOIN})
    step({9: CLOCK + frame("NewPlayerRequest", connection_id=90)})
    for i in range(2, size):
        events = step({8: BOT})
        assert decision(ref, events)[2] == i % 2 + 1
        assert events[-1] == {
            "BotAdded": {"connection_id": 89, "player_id": 91 + 3 * i, "level": 3}
        }

    players, soldiers, sides = tables(ref)
    assert (len(players), len(soldiers), len(sides)) == (size, 2 * size, 3 * size)
    assert players[old] == 89 and sides[old] == (old - 91) // 3 % 2
    # Removal follows the original soldier map's bucket order.
    owned = [s for s, p in soldiers.items() if p == old]
    assert set(owned) == {old + 1, old + 2}
    pid = ref.u32(LINUX)
    assert pid == 91 + 3 * size
    remove = frame("RemovePlayerRequest", player_id=old)
    trace = []

    def act(kick=False, add=False):
        parts = ([remove] if kick else []) + ([BOT] if add else [])
        current = len(players)
        counts = tuple(sum(v == team for v in sides.values()) for team in (0, 1))
        start = ref.u32(LINUX)
        events = step({8: b"".join(parts)} if parts else {})
        assert ref.calls == ([[89, 12]] if kick else []) + ([[89, 9]] if add else [])
        prefix = [(14, old)] if kick else []
        assert ref.checks == ([(current, start, prefix)] if add else [])
        ok = add and current < 10
        assert len(ref.selections) == int(ok)
        assert ref.u32(LINUX) == start + 3 * ok

        order = [14] if kick else []
        if ok:
            assert start == pid
            _, _, team, queue, new = decision(ref, events)
            assert new == pid and queue == prefix + [(13, pid)]
            assert counts == ref.tally
            assert team == 1 + int(counts[0] > counts[1])
            assert ref.selections[0][0] == (players | {pid: 89}, soldiers, sides)
            players[pid] = 89
            soldiers.update({pid + 1: pid, pid + 2: pid})
            sides.update(dict.fromkeys(range(pid, pid + 3), team - 1))
            assert room.get(events, "PlayerInfo") == {
                "connection_id": 89,
                "player_id": pid,
            }
            assert room.get(events, "BotAdded") == {
                "connection_id": 89,
                "player_id": pid,
                "level": 3,
            }
            assert [e["SoldierInfo"] for e in events if "SoldierInfo" in e] == [
                {"player_id": pid, "soldier_id": pid + i} for i in (1, 2)
            ]
            assert [
                e["EntityEffectInfo"] for e in events if "EntityEffectInfo" in e
            ] == [{"entity_id": pid + i, "effect_type": "DeathEffect"} for i in (1, 2)]
            order += ROSTER + [10]
        else:
            assert not ref.assigned
        if kick:
            del players[old]
            for x in owned:
                del soldiers[x]
            for x in (old, *owned):
                del sides[x]
            for kind in ("EntityRemoved", "RemoveTeam"):
                assert [e[kind]["entity_id"] for e in events if kind in e] == [
                    old,
                    *owned,
                ]
            order += [25, 14, 14, 25, 25]
        assert tables(ref) == (players, soldiers, sides)
        assert [(fd, room.tag(e)) for fd, e in ref.attempts] == [
            (peer, t) for t in order for peer in ((8,) if t == 10 else (8, 9))
        ]
        assert events[1:] == room.frames(ref.writes.get(8, b""))
        assert [e for e in events[1:] if "BotAdded" not in e] == room.frames(
            ref.writes.get(9, b"")
        )
        trace.append(
            (now, ref.checks.copy(), len(players), counts if ok else None, order)
        )
        return ok

    accepted = act(kick=True, add=same)
    if not same:
        accepted = act(add=True)
    assert accepted == (size < 10 or not same)
    assert len(players) == size - int(not accepted)
    act()  # An idle tick cannot finish a rejected add.
    if not accepted:
        assert pid not in players and ref.u32(LINUX) == pid
        assert act(add=True)
    assert len(players) == size and len(soldiers) == 2 * size
    print(
        "seats",
        size,
        "old",
        old,
        owned,
        "same",
        same,
        "accepted",
        accepted,
        "final",
        pid,
        "team",
        sides[pid] + 1,
        "trace",
        trace,
    )
    stats.update(rooms=1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path, required=True, action="append")
    args = parser.parse_args()
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    print("Linux reference", SHA256)
    assert set(player_elf_machines(args.player).values()) == {62}
    for path in args.player:
        digest = sha256(path.read_bytes()).digest()
        stats = Counter()
        for size in (9, 10):
            for old in (97, 100):
                for same in (True, False):
                    run(path, stats, size, old, same)
                    gc.collect()
        assert sha256(path.read_bytes()).digest() == digest
        assert stats == dict(
            rooms=8, ticks=106, choices=84, events=1090, frames=1900, bytes=100974
        ), stats
        print("Matched per ELF", dict(stats))


if __name__ == "__main__":
    main()
