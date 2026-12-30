"""Observe a fallback RGB collision through two Linux rooms with in-memory streams.

We supply the same 42 random words to each room, then repeat with one bit
changed. The guest does all palette probing, request handling and serialization.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_CODE

from color_selection import rng
from linux_oracle import LinuxOracle, REF_DIR, SHA256, emu
from player_machine import DI, SI, DX, player_elf_machines
from team_choice import CLOCK, BOT, observe, tables
from turn_opening_order import HELLO, V4, V6, frame, room

if not __debug__:
    raise SystemExit("Requires assertions, run without -O or -OO.")


class Player(room.BuiltRoom):
    def wq(self, ptr, value):
        self.wr(ptr, pack("<Q", value))


def colors(m):
    return {
        m.u32(p): tuple(m.rd(p + 4, 3)) for p in LinuxOracle.buckets(m, m.paint + 24, 8)
    }


def start(m, blue):
    observe(m)
    ref = isinstance(m, room.Server)
    tls = 0x750180 if ref else m.one("rand::rngs::thread::thread_rng")
    m.pool = rng(m, tls, False)
    m.wq(m.pool + 0x110, 0)
    # All starts are 0 except the last three, where Team2 starts at slot 1.
    burst = [0] * 26 + [125, 104, 180] + [0] * 4 + [197, 180, blue] + [1, 0] * 3
    m.wr(m.pool + 16, pack("<42I", *burst))
    paint = 0x464D10 if ref else m.pick("::GraphwarColorManager>::add_team_color")
    m.before = []

    def enter(uc, *_):
        m.paint = uc.reg_read(DI)
        m.before.append(
            (
                uc.reg_read(SI) & 0xFFFFFFFF,
                uc.reg_read(DX) & 255,
                m.rq(m.pool + 0x110),
                colors(m),
            )
        )

    m.uc.hook_add(UC_HOOK_CODE, enter, begin=paint, end=paint)
    m.uc.ctl_flush_tb()


def run(path, blue):
    ref, player = room.Server(77, 78901), Player(path, 78901, first=77)
    for m in (ref, player):
        start(m, blue)
    wires = []

    def step(now, data, accept=()):
        events = room.server_step(ref, player, now, list(accept), (data, data))
        assert tables(ref) == tables(player)
        wires.append(tuple(bytes(ref.writes[fd]) for fd in (8, 9)))
        return events

    step(1, {8: HELLO, 9: HELLO}, [(8, V4), (9, V6)])
    state = {}
    cursor = 0

    def give(key, join, side, expected, words=2):
        nonlocal cursor
        now = len(wires) + 1
        sock = 9 if join and key == 94 else 8
        if not join:
            data = frame("ChangeTeamRequest", player_id=key)
        elif key in (91, 94):
            data = CLOCK + frame("NewPlayerRequest", connection_id=81 + sock)
        else:
            data = BOT
        events = step(now, {sock: data})
        assert events[0] == {"Tick": {"current_tick": now}}
        assert [e["TeamInfo"] for e in events if "TeamInfo" in e][0] == {
            "entity_id": key,
            "team": f"Team{side + 1}",
        }
        tag = {"entity_id": key, "color": dict(zip("rgb", expected))}
        for rows in (events, *map(room.frames, wires[-1])):
            assert [e["ColorInfo"] for e in rows if "ColorInfo" in e] == [tag], (
                now,
                rows,
                tag,
            )
        for m in (ref, player):
            assert m.before == [(key, side, cursor, state)]
            m.before.clear()
            assert m.rq(m.pool + 0x110) == cursor + words and m.rq(m.pool) == 1
        cursor += words
        state[key] = expected
        assert colors(ref) == colors(player) == state
        players, soldiers, sides = tables(ref)
        assert (
            side == sides[key]
            and len(players) == len(state)
            and len(soldiers) == 2 * len(players)
        )
        assert all(sides[s] == sides[p] for s, p in soldiers.items())

    first = [
        (186, 42, 32),
        (238, 114, 0),
        (125, 104, 0),
        (122, 160, 0),
        (149, 5, 62),
        (234, 0, 219),
    ]
    second = [(107, 0, 234), (17, 0, 108), (21, 83, 221), (0, 203, 163)]
    give(91, True, 0, first[0])
    for i in range(1, 8):
        key = 91 + 3 * i
        give(key, True, 1, second[0])
        if i < 6:
            give(key, False, 0, first[i])
        elif i == 6:
            give(key, False, 0, first[2], 5)
            assert state[109] == state[97]
        else:
            give(key, False, 0, (17, 0, blue), 5)
    # At this point all eight players are on Team1.
    assert set(tables(ref)[2].values()) == {0}
    collide = blue == 108
    slots = (2, 3, 1) if collide else (1, 2, 3)
    give(115, True, 1, second[slots[0]])
    give(112, False, 1, second[slots[1]])
    give(118, True, 1, second[slots[2]])
    assert len(wires) == 19 and cursor == 42
    print(
        f"blue={blue} Team2 slots {slots} ticks={len(wires)} words={cursor} wire bytes={sum(len(b) for w in wires for b in w)}"
    )
    assert sum(len(b) for w in wires for b in w) == 14955
    return wires


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    args = parser.parse_args()
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    if set(player_elf_machines(args.player).values()) != {62}:
        parser.error("expected Linux x86-64 player libraries")
    for p in args.player:
        digest = sha256(p.read_bytes()).digest()
        print("player", digest.hex())
        first = run(p, 108)
        gc.collect()
        second = run(p, 109)
        gc.collect()
        assert first[:15] == second[:15]
        for left, right in zip(first[15:], second[15:], strict=True):
            for x, y in zip(left, right, strict=True):
                diff = [
                    (a, b)
                    for a, b in zip(room.frames(x), room.frames(y), strict=True)
                    if a != b
                ]
                ((a, b),) = diff
                assert a["ColorInfo"]["entity_id"] == b["ColorInfo"]["entity_id"]
        for x, y in zip(first[15], second[15], strict=True):
            assert [(a, b) for a, b in zip(x, y, strict=True) if a != b] == [
                (ord("8"), ord("9"))
            ]
        assert digest == sha256(p.read_bytes()).digest()


if __name__ == "__main__":
    main()
