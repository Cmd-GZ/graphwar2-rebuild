"""Check all adjacent timer settings and receive-side deadline projection.

Cover finite-to-untimed switches across u32 wrap. The live manager runs on an
empty roster. Delivery here injects typed event arguments into the remote handler
and serializes its output. No socket, JSON input parser or display clock is used.
"""

import argparse
import gc
from itertools import product
import json
from pathlib import Path
from struct import unpack

from linux_oracle import _require as check
from player_machine import player_elf_machines
from turn_lifetime_oracle import turn_room
from turn_removal_order import EmptyClient, Probe, words


NAMES = ("Timer30s", "Timer1m", "Timer2m", "Timer3m", "Timer5m", "TimerInf")
DURATIONS = (1800, 3600, 7200, 10800, 18000, None)
MASK = (1 << 32) - 1


def check_remote(machine, probe, tick, kind):
    machine.step(49, words(tick, kind))
    flag, stored = unpack("<II", machine.rd(probe.arc + 56, 8))
    check((flag, stored) == (int(kind != 5), tick), ("remote timer", kind, tick, flag, stored))
    [raw] = machine.history[-1]
    check(
        json.loads(raw)
        == {
            "EndOfTurnInfo": {
                "time_mode": "Timer1m" if kind != 5 else "TimerInf",
                "end_of_turn_tick": tick if kind != 5 else 0,
            },
        },
        ("remote notice", kind, tick, raw),
    )


def exercise(machine, mode):
    q = Probe(machine, mode, False)
    sequence = [5] + [k for pair in product(range(6), repeat=2) for k in pair]
    check(len(set(zip(sequence, sequence[1:]))) == 36, "mode transitions")
    # Seed the inactive word explicitly. Original construction may leave it untouched.
    last = 0xC0FFEE
    machine.wr(q.arc + 56, words(0, last))
    rotations = list(enumerate(sequence, (1 << 31) - 36))
    for kind, d in enumerate(DURATIONS[:-1]):
        for now in (0, 57, MASK, MASK - d, MASK + 1 - d, MASK + 2 - d):
            rotations.extend(((now, kind), (now, 5)))
    check(len(rotations) == 133, "timer coverage")
    for now, kind in rotations:
        q.rotate(now, kind)
        duration = DURATIONS[kind]
        if duration is not None:
            last = (now + duration) & MASK
        check(machine.rd(q.arc + 56, 8) == words(int(kind != 5), last), ("rotation", now, kind))
        [raw] = machine.history[-1]
        check(
            json.loads(raw)
            == {
                "EndOfTurnInfo": {
                    "time_mode": NAMES[kind],
                    "end_of_turn_tick": last if kind != 5 else 0,
                },
            },
            ("outbound notice", now, kind, raw),
        )
    check(len(q.rows) == 133 and sum(map(len, machine.history)) == 268, "rotation records")
    for tick, kind in product((0, 1, MASK), range(6)):
        check_remote(machine, q, tick, kind)
    check(sum(map(len, machine.history)) == 286, "all records")
    print(mode, "36 pairs, 133 rotations, 18 remote events, 286 serialized")
    return q.rows, list(machine.history)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="extend", nargs="+", required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    check(set(player_elf_machines(args.player).values()) == {62}, "distinct Linux builds required")
    for mode in (0, 1):
        reference = exercise(EmptyClient(12281), mode)
        for path in args.player:
            gc.collect()
            print(path)
            check(
                exercise(turn_room(path, 12281), mode) == reference, ("timer history", mode, path)
            )
