#!/usr/bin/env python3
"""Check team switching and soldier counts before placing a bot in paired Linux rooms.

S = switch the same player back, B = add a bot, / = advance one server tick.
Use the fixed keys of team_choice, including the resulting soldier bucket order.
"""

import argparse
from collections import Counter
import gc
from hashlib import sha256
from pathlib import Path

if not __debug__:
    raise SystemExit("team_swap_choice requires assertions. Run without -O or -OO.")

from linux_oracle import REF_DIR, SHA256, emu
from player_machine import player_elf_machines
from team_choice import BOT, CLOCK, MINUS, PLUS, decision, observe, tables
from turn_opening_order import HELLO, JOIN, V4, V6, frame, room


def schedules(sign):
    yield "SB"
    for a, b in ((sign, "S"), ("S", sign)):
        for i in ("", "/"):
            for j in ("", "/"):
                yield a + i + b + j + "B"


def run(path, stats, sign, schedule):
    # Both players have two soldiers. Put them together on Team2 for +,
    # or on Team1 for -, before testing a switch back to 3:3.
    pid, to = (91, 0) if sign == "+" else (94, 1)
    switch = frame("ChangeTeamRequest", player_id=pid)
    inputs = {"S": switch, "B": BOT, "+": PLUS, "-": MINUS}
    codes = {"S": 11, "B": 9, "+": 16, "-": 17}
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
            decision(ref, events)
        return events

    step({8: HELLO, 9: HELLO}, [(8, V4), (9, V6)])
    step({8: CLOCK + JOIN})
    step({9: CLOCK + frame("NewPlayerRequest", connection_id=90)})
    step({8: switch})
    players = {91: 89, 94: 90}
    soldiers = {92: 91, 93: 91, 95: 94, 96: 94}
    sides = dict.fromkeys((*players, *soldiers), 1 - to)
    assert tables(ref) == (players, soldiers, sides)
    assert ref.assigned == [(x, 1 - to) for x in range(pid, pid + 3)]
    trace = []
    for actions in schedule.split("/"):
        events = step({8: b"".join(inputs[a] for a in actions)})
        assert ref.calls == [[89, codes[a]] for a in actions]
        queued, assigned = [], []

        def assign(x, side):
            queued.append((24, x))
            assigned.append((x, side))
            sides[x] = side

        def add(x, owner):
            soldiers[x] = owner
            queued.append((15, x))
            assign(x, sides[owner])
            queued.append((56, x))

        for action in actions:
            if action == "-":
                queued.append((14, 96))
            elif action == "+":
                add(97, pid)
            elif action == "S":
                assign(pid, to)
                queued.append((61, pid))
                # Existing soldiers follow the table's iteration order, including
                # a pending removal if its event has not yet run.
                for x in (92, 97, 93, 95, 96):
                    if soldiers.get(x) == pid:
                        assign(x, to)
            else:
                assert action == "B"
                bot = 98 if "+" in schedule else 97
                players[bot] = 89
                queued.append((13, bot))
                assert ref.selections == [((players, soldiers, sides), queued)]
                tally = (4, 3) if "+" in schedule else (3, 3)
                if "-" in schedule and "-" not in actions:
                    tally = (3, 2)
                assert ref.tally == tally
                pick = int(tally != (3, 3))
                assert ref.picked == pick
                assign(bot, pick)
                queued.append((61, bot))
                add(bot + 1, bot)
                add(bot + 2, bot)
                queued.append((10, 89))
        if "-" in actions:
            del soldiers[96], sides[96]
            queued.append((25, 96))
        assert ref.assigned == assigned and tables(ref) == (players, soldiers, sides)
        assert [(fd, room.tag(e)) for fd, e in ref.attempts] == [
            (fd, tag) for tag, _ in queued for fd in ((8,) if tag == 10 else (8, 9))
        ]
        assert events[0] == {"Tick": {"current_tick": now}}
        assert room.frames(ref.writes[8]) == events[1:]
        assert room.frames(ref.writes[9]) == [
            e for e in events[1:] if "BotAdded" not in e
        ]
        assert [e["TeamInfo"] for e in events if "TeamInfo" in e] == [
            dict(entity_id=x, team=f"Team{side + 1}") for x, side in assigned
        ]
        for event in ("EntityRemoved", "RemoveTeam"):
            assert [e[event] for e in events if event in e] == (
                [{"entity_id": 96}] if "-" in actions else []
            )
        trace.append(assigned)
    stats.update(rooms=1)
    print(pid, schedule, ref.tally, "bot team", ref.picked + 1, "assignments", trace)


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
        for sign in "-+":
            for schedule in schedules(sign):
                run(path, stats, sign, schedule)
                gc.collect()
        assert sha256(path.read_bytes()).digest() == digest
        assert stats == dict(
            rooms=18, ticks=106, selections=54, events=1048, sends=1866, bytes=95244
        ), stats
        print("Matched per ELF", dict(stats))


if __name__ == "__main__":
    main()
