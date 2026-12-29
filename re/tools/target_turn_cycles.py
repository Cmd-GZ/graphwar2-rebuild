#!/usr/bin/env python3
"""Trace end-turn manager references on complete Linux campaign samples.

Repeat campaign_cycle_oracle verbatim, adding observation points only.
Check the frozen complete event/roster rows and all normal return paths.
"""

import argparse
from collections import Counter
import gc

from campaign_cycle_oracle import CASES, OUT, TargetRoom
from linux_oracle import jsonl

# PC before each instruction. Values are additional strong counts on
# Target, Life, Turn, followed by the three corresponding borrow counts.
SNAPS = {
    0x475A9E: (0, 0, 0, 0, 0, 0),
    0x475AD1: (1, 1, 0, 0, 0, 0),
    0x475AF5: (1, 1, 0, 1, 0, 0),
    0x475B83: (1, 1, 0, 1, 1, 0),
    0x475C81: (1, 1, 0, 0, 0, 0),
    0x475CA5: (1, 1, 0, 1, 0, 0),
    0x475D2D: (1, 1, 0, 1, -1, 0),
    0x475D54: (1, 1, 0, 0, 0, 0),
    0x475D69: (1, 0, 0, 0, 0, 0),
    0x475D85: (0, 0, 0, 0, 0, 0),
    0x475DB5: (0, 0, 1, 0, 0, -1),
    0x475DC6: (0, 0, 1, 0, 0, 0),
    0x4781DD: (0, 0, 2, 0, 0, 1),
    0x47821D: (0, 0, 2, 0, 0, 0),
    0x475DD1: (0, 0, 1, 0, 0, 0),
    0x475DEF: (0, 0, 0, 0, 0, 0),
}
GROUP = (9, 11, 13)


class Room(TargetRoom):
    def open(self, level):
        super().open(level)
        self.tracing = False
        self.pcs = []
        for pc in [0x4759F0, *SNAPS]:
            self.trace(pc, self.observe)

    def refs(self):
        return tuple(self.rq(self.managers[i] - 24) for i in GROUP)

    def observe(self, u, pc):
        if pc == 0x4759F0:
            assert not self.tracing
            self.tracing = True
            self.baseline = self.refs()
            self.pcs.append([])
        if not self.tracing:
            return
        self.pcs[-1].append(pc)
        diffs = tuple(n - old for n, old in zip(self.refs(), self.baseline))
        loans = tuple(self.rq(self.managers[i] - 8) for i in GROUP)
        want = SNAPS.get(pc, (0,) * 6)
        assert diffs + loans == tuple(n & ((1 << 64) - 1) for n in want), (
            hex(pc),
            diffs,
            loans,
        )
        if pc == 0x475AF5:
            self.roster = self.roster_now()
        if pc == 0x475CA5:
            assert self.roster_now() == self.roster
        if pc == 0x475D54:
            ids = self.roster[1]
            assert self.checks[-1]["tested"] == ids[: len(self.checks[-1]["tested"])]
            assert self.checks[-1]["revived"] == ids
        if pc == 0x475DEF:
            self.tracing = False

    def roster_now(self):
        table = self.managers[9] + 24
        return self.rq(table), [self.u32(p) for p in self.buckets(table, 4)]

    def sample(self, level, functions, counts):
        row = self.play(level, functions)
        assert not self.tracing and len(self.pcs) == len(functions)
        for pcs, entry in zip(self.pcs, self.checks, strict=True):
            want = [0x4759F0]
            if entry["tested"]:
                want += [0x475A9E, 0x475AD1, 0x475AF5]
                want += [0x475B83] * len(entry["tested"])
                want += [0x475C81, 0x475CA5]
                want += [0x475D2D] * len(entry["revived"])
                want += [0x475D54, 0x475D69]
            if entry.get("next"):
                want += [0x475D85, 0x475DB5, 0x475DC6, 0x4781DD, 0x47821D, 0x475DD1]
            want.append(0x475DEF)
            assert pcs == want, (level, pcs, want)
            counts.update(pcs)
        return row


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    if not __debug__:
        parser.error("requires enabled assertions")
    rows, counts = [], Counter()
    for level, functions in CASES:
        rows.append(Room().sample(level, functions, counts))
        gc.collect()
    jsonl(OUT, rows, write=False)
    print({hex(k): n for k, n in counts.items()})


if __name__ == "__main__":
    main()
