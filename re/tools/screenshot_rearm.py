#!/usr/bin/env python3
"""Observe the retained PNG countdown when an offline callback rearms it.

The synthetic host writes Some(7) once. No real OS callback, PNG or game tick
is executed. A stale payload after clearing a tag is not a pending screenshot.
"""

import argparse
from pathlib import Path
import struct

from player_machine import player_elf_machines
from screenshot_access import FRAMES, Watch, reference_ops, stores_and_calls
from screenshot_lifetime import Control, compare, equal


class Rearm(Watch):
    def record(self, *call):
        pos = len(self.calls)
        super().record(*call)
        if self.at == pos:
            equal(call[0], self.trigger, "host observation")
            assert self.trigger != "refresh"  # A panel store, not a callback.
            self.m.wr(self.hi + 0xC8, struct.pack("<II", 1, self.delay))

    def inject(self, case, at, trigger, delay=7):
        self.at, self.trigger, self.delay = at, trigger, delay
        row = self.sample(case)
        raw = struct.unpack("<II", self.m.rd(self.hi + 0xC8, 8))
        return row, stores_and_calls(self.ops), raw


def verify(case, at, row, stores, raw):
    prefix, _ = reference_ops(case)
    equal(stores, stores_and_calls(prefix), ("writes", case, at))
    if case.name == "save":
        # Index 17 enables the buttons. The final Instant is sampled after
        # the countdown tag is cleared, and any subsequent rearm survives.
        retained = at == 18
        expected = Control(7 if retained else None, 0, (8, 1))
    else:
        retained = True
        expected = Control(7, 1, None)
    equal(row.after, expected, ("control", case, at))
    equal(raw, (int(retained), 7), ("option", case, at))


def run(probe, truth=None):
    rows = {}
    for name in ("save", "count-expired"):
        [case] = [c for c in FRAMES if c.name == name]
        prefix, _ = reference_ops(case)
        calls = [op[1:] for op in prefix if op.startswith("@") and op != "@refresh"]
        equal(len(calls), 19 if name == "save" else 2, "callback count")
        for i, trigger in enumerate(calls):
            result = probe.inject(case, i, trigger)
            verify(case, i, *result)
            key = name, i, trigger
            if truth is not None:
                compare(result[0], truth[key][0], key)
                equal(result[1:], truth[key][1:], key)
            rows[key] = result
    kept = [key for key, (row, _, _) in rows.items() if row.after.countdown is not None]
    equal(
        kept,
        [
            ("save", 18, "instant"),
            ("count-expired", 0, "instant"),
            ("count-expired", 1, "clear"),
        ],
        "surviving writes",
    )
    print("rearmed", len(rows), "survived", kept, "cleared", len(rows) - len(kept))
    return rows


def negatives(probe):
    [save] = [c for c in FRAMES if c.name == "save"]
    trials = (
        (17, probe.inject(save, 18, "instant"), "control"),
        (18, probe.inject(save, 17, "enable"), "control"),
        (17, probe.inject(save, 17, "enable", 8), "option"),
    )
    for i, result, expected in trials:
        try:
            verify(save, i, *result)
        except AssertionError as exc:
            equal(exc.args[0][0][0], expected, "negative check")
        else:
            raise AssertionError((i, "unexpected match"))
    print("rejected", len(trials), "wrong sides of tag clear or changed payload")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__ or set(player_elf_machines(args.player).values()) != {62}:
        parser.error("requires assertions and Linux x86-64 players")
    reference = Rearm()
    truth = run(reference)
    if args.negative:
        negatives(reference)
    for path in args.player:
        player = Rearm(path)
        run(player, truth)
        if args.negative:
            negatives(player)


if __name__ == "__main__":
    main()
