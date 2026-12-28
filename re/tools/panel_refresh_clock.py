#!/usr/bin/env python3
"""Compare the panel's timer and refresh reads with a synthetic label callback.

Only the emulated clock field is changed, when the real setter call is trapped.
The panel runs through the hidden-history branch. This does not establish that
a production Godot callback can re-enter the clock on an ordinary game frame.
"""

import argparse
from pathlib import Path
import struct

from unicorn import UC_HOOK_MEM_READ

from linux_oracle import SHA256, _require as require
from panel_clock import LegacyPanel, Panel, PlayerPanel, TimerSpan
from player_machine import IP, player_elf_machines


MAX = 0xFFFFFFFF
CLOCK_STEPS = (
    (130, 131, 131),
    (131, 130, 131),
    (130, 130, 131),
    (131, 131, 131),
    (130, 131, None),
    (MAX, 0, MAX),
    (0, MAX, MAX),
    (0, 0, 0),
)


def capture(path=None, panel=PlayerPanel):
    if path is None:
        m = Panel()
        span = TimerSpan(m)
        print("reference", SHA256)
    else:
        m = panel(path)
        span = m.span

    field = m.tick + 64
    reads, sites, rows = [], set(), []
    observe = span.observe

    def instrument(u, op):
        observe(u, op)
        if op in ("&String", "&str"):
            require(span.n == 1 and len(reads) == 1, ("timer boundary", reads))
            m.wr(field, struct.pack("<I", after))

    def on_read(u, _, addr, size, _value, _data):
        if span.n in (1, 2):
            require(addr == field and size == 4, ("tick load", addr, size))
            reads.append((span.n, m.u32(addr)))
            sites.add((span.n, u.reg_read(IP)))

    span.observe = instrument
    m.uc.hook_add(UC_HOOK_MEM_READ, on_read, begin=field, end=field + 3)
    for finite, limit in ((True, 8), (False, 8), (False, None)):
        m.feed(
            [
                ("GameStateInfo", dict(game_state="WaitingForFunctions")),
                ("TurnLimitInfo", dict(turn_limit=limit)),
                ("TurnCountInfo", dict(turn_count=5)),
                (
                    "EndOfTurnInfo",
                    dict(
                        end_of_turn_tick=3730,
                        time_mode="Timer1m" if finite else "TimerInf",
                    ),
                ),
            ]
        )
        for before, after, target in CLOCK_STEPS:
            reads.clear()
            m.wr(field, struct.pack("<I", before))
            schedule = struct.pack("<II", int(target is not None), target or 0)
            span.begin()
            if path is None:
                trace = m.run(view=False, dirty=0, last=2, refresh=target)
                end = (
                    next(i for i, (key, _, _) in enumerate(trace) if key == "clone") - 1
                )
                require(trace[end][0] == "get:Tick", ("pause boundary", trace))
                operations = [(k, v) for k, v, _ in trace[:end]]
            else:
                m.wr(m.ctrl, schedule)
                m.wr(m.ctrl + 0x88, bytes([0, 1, 0, 0, 2]))
                operations = m.prefix()
            require(reads == [(1, before), (2, after)], ("clock reads", reads))
            require(m.rd(m.ctrl, 8) == schedule, "refresh tick changed")
            require(m.rd(m.ctrl + 0x88, 5) == bytes([0, 1, 0, 0, 2]), "flags")
            if finite:
                text = {0: "01:02", 130: "01:00", 131: "00:59", MAX: "00:00"}[before]
            else:
                text = "  3  " if limit else "     "
            timer = span.end(text, previous=False)
            expected = [("get:Tick", ()), ("get:Turn", ())]
            if not finite:
                expected.append(("get:GameState", ()))
            expected.extend(
                [("timer", (text,)), ("get:Tick", ()), ("get:GameState", ())]
            )
            if target is not None and after >= target:
                expected.append(("clear", ()))
            require(operations == expected, ("refresh", operations, expected))
            rows.append((timer, tuple(reads), operations))

    require(len(sites) == 2 and len(rows) == 24, ("read sites", sites))
    print("reads", [(n, hex(pc)) for n, pc in sorted(sites)], len(rows), "frames")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--player", type=Path, nargs="+", action="extend")
    inputs.add_argument("--legacy-player", type=Path, nargs="+", action="extend")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    paths = args.player or args.legacy_player
    panel = LegacyPanel if args.legacy_player else PlayerPanel
    images = player_elf_machines(paths)
    require(all(cpu == 62 for cpu in images.values()), "expected x86-64")
    reference = capture()
    for path in paths:
        require(capture(path, panel) == reference, ("player panel differed", path))
    print("matched", len(paths), "players")


if __name__ == "__main__":
    main()
