#!/usr/bin/env python3
"""Distinguish a temporary path owner from a cached result logger in Linux ELFs.

Exchange the synthetic root's logger with an external owner at one host callback.
No real reentry, media, permissions or filesystem. This diagnoses what was read,
not whether such replacement is reachable through the actual game.
"""
import argparse
from collections import Counter
from pathlib import Path
import struct

from player_machine import player_elf_machines
from screenshot_lifetime import Probe, compare, equal, words


# The path clone occurs after the first release and before the directory call.
# The result uses the root after the third system clock and before the second OS call.
CALLS = (
    "viewport texture image release dir system os mkdir system png system "
    "os os clear debug release instant enable instant"
).split()


class Swap(Probe):
    def __init__(self, path):
        super().__init__(path)
        self.spare = self.m.alloc(0x60)

    def record(self, *call):
        i = len(self.calls)
        equal(call[0], CALLS[i], i)
        m = self.m
        a, b = self.logger, self.spare
        extra = 4 <= i <= 6
        before = self.at is not None and self.at < 4
        equal(m.rq(a), 3 + int(extra and not before), (i, "original count"))
        equal(m.rq(b), 7 + int(extra and before), (i, "spare count"))
        equal((m.rq(a + 16), m.rq(b + 16)), (0, 0), (i, "borrow"))
        if self.at == i:
            # Two existing owners exchange their slots. Neither gains a strong count.
            equal(m.rq(self.hi + 0x1B0), a, "old pointer")
            m.wr(self.hi + 0x1B0, words(b))
        super().record(*call)

    def sample(self, at, error):
        self.reset(error=error)
        self.m.wr(self.spare, words(7, 1, 0, 0, 8, 0))
        self.m.wr(self.hi + 0xC8, struct.pack("<II", 1, 0))
        self.at = at
        row = self.step((100, 1))
        equal(len(row.calls), len(CALLS), "callbacks")
        equal(self.m.rq(self.hi + 0x1B0), self.logger if at is None else self.spare, "pointer")
        for ptr, strong in ((self.logger, 3), (self.spare, 7)):
            equal(self.m.rd(ptr, 24), words(strong, 1, 0), "final ownership")
        base, count = struct.unpack("<QQ", self.m.rd(self.spare + 32, 16))
        assert count <= 2
        second = tuple(self.rust(base + i * 24) for i in range(count))
        return row, second


def run(path=None, expected=None):
    p = Swap(path)
    rows = {}
    splits = Counter()
    for error in (0, 13):
        control, empty = p.sample(None, error)
        equal(empty, (), "control spare")
        first, last = control.logs
        assert ":904 - save_path" in first and ":939 - saving " in last
        assert last.endswith(" = ERR_FILE_CANT_WRITE." if error else " = OK.")
        rows[None, error] = control, empty
        for at in range(len(CALLS)):
            row, spare = p.sample(at, error)
            cut = int(at >= 4) + int(at >= 11)
            equal(row.logs, control.logs[:cut], (error, at, "first owner"))
            equal(spare, control.logs[cut:], (error, at, "second owner"))
            compare(row._replace(logs=row.logs + spare), control, (error, at))
            rows[at, error] = row, spare
            splits[cut] += 1
    equal(splits, {0: 8, 1: 14, 2: 16}, "log splits")
    if expected is not None:
        equal(rows.keys(), expected.keys(), "cases")
        for key, (row, spare) in rows.items():
            other, other_spare = expected[key]
            compare(row, other, key)
            equal(spare, other_spare, (key, "second owner"))
    print("frames", len(rows), "callback swaps", sum(splits.values()), "first owner", dict(splits))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", default=[])
    args = ap.parse_args()
    if not __debug__ or any(v != 62 for v in player_elf_machines(args.player).values()):
        ap.error("requires assertions and Linux x86-64")
    ref = run()
    for path in args.player:
        run(path, ref)


if __name__ == "__main__":
    main()
