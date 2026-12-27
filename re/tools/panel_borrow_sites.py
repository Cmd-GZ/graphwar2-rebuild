#!/usr/bin/env python3
"""Locate both row paths and the transition to the play/pause block.

Execute Linux 2.0.60 and optimized, unstripped players. On a fresh replay
client, inject exactly one outstanding mutable borrow per frame. Stop at
the panic entry; do not unwind. Conflicts are synthetic. A player's line
numbers need not equal Linux's, but the five instructions must carry
distinct, ordered source lines in the same controller file.

.reference/venv/bin/python re/tools/panel_borrow_sites.py --check [--previous OLD] [--player NEW]
"""

import argparse
import gc
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE

from entity_ring_oracle import initial
from linux_oracle import _require as check
from panel_rows import Reader
from player_machine import DI

SOURCE = b"src/graphwar_play_screen_control.rs"
CASES = (
    ("current", "Name", 0x953900, 353, 65),
    ("current", "Color", 0x953918, 354, 55),
    ("history", "Name", 0x953948, 364, 53),
    ("history", "Color", 0x953960, 365, 43),
    ("icon", "Tick", 0x953858, 527, 38),
)
BUSY = (1 << 64) - 1


class Captured(Exception):
    pass


class Conflict(Reader):
    busy = None

    def inject(self, target):
        cell = self.cells[target] + 16
        check(self.busy is None and self.rq(cell) == 0, "borrow injection")
        self.busy = target
        self.wr(cell, struct.pack("<Q", BUSY))

    def held(self):
        result = []
        for key, cell in self.cells.items():
            count = self.rq(cell + 16)
            if key == self.busy:
                check(count == BUSY, "lost injected borrow")
            else:
                check(count in (0, 1), ("borrow count", key, count))
                if count:
                    result.append(key)
        return tuple(result)

    def on_tick(self, u, pc, *args):
        if self.reading and self.lookups == 2 and self.busy is None:
            self.lookups += 1
            check(len(self.ops) == 2 and self.ops[0] == "clear", self.ops)
            check(self.ops[1][:2] == ("Seven", "corrected"), self.ops)
            check(not self.held(), "row borrows leaked")
            self.inject("Tick")
            return
        super().on_tick(u, pc, *args)

    def capture(self, u, *_):
        check(self.reading and self.busy is not None, "unexpected panic")
        slot = u.reg_read(DI)
        fn, size, line, col = struct.unpack("<2Q2I", self.rd(slot, 24))
        check(size == len(SOURCE) and self.rd(fn, size) == SOURCE, "source path")
        check(line and col, "source coordinates")
        raise Captured(slot, line, col)

    def run(self, phase, target):
        self.feed(initial())
        self.feed(
            [
                ("NameInfo", dict(entity_id=7, name="Seven")),
                (
                    "FunctionInfo",
                    dict(owner_id=107, function="raw", corrected_function="corrected"),
                ),
            ]
        )
        if phase != "current":
            self.feed([("GameStateInfo", dict(game_state="ExecutingResults"))])
        panic = (
            self.rq(0x9BA878)
            if self.ref
            else self.one("core::cell::panic_already_mutably_borrowed")
        )
        self.uc.hook_add(UC_HOOK_CODE, self.capture, begin=panic, end=panic)
        self.uc.ctl_flush_tb()
        if phase != "icon":
            self.inject(target)
        try:
            self.frame(toggle=True)
        except Captured as captured:
            check(target == self.busy, "conflict target")
            expected = {
                "current": ("Turn", "Function", "Soldier"),
                "history": ("History",),
                "icon": (),
            }[phase]
            if target == "Color":
                expected += ("Name",)
            check(self.held() == expected, ("other leases", self.held(), expected))
            if phase != "icon":
                check(self.ops == ["clear"] and self.lookups == 2, self.ops)
            return captured.args
        raise AssertionError(("missed conflict", phase, target))


def sample(path=None, previous=False):
    sites = []
    for phase, target, addr, line, col in CASES:
        hit = Conflict(path).run(phase, target)
        gc.collect()
        if path is None:
            check(hit == (addr, line, col), ("Linux location", phase, target, hit))
        sites.append(hit)
        print(f"  {phase}/{target}: {hit[0]:#x} {hit[1]}:{hit[2]}")
    lines = [item[1] for item in sites]
    if previous:
        check(
            sites[:2] == sites[2:4] and lines[0] < lines[1] < lines[4],
            ("expected shared sites in previous player", sites),
        )
    else:
        check(lines == sorted(set(lines)), ("expected five ordered sites", sites))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", type=Path, action="append", default=[])
    ap.add_argument("--player", type=Path, action="append", default=[])
    args = ap.parse_args()
    sample()
    for path in args.previous:
        sample(path, previous=True)
    for path in args.player:
        sample(path)
    print(
        "Panel borrow sites OK",
        len(args.previous),
        "previous,",
        len(args.player),
        "player(s)",
    )


if __name__ == "__main__":
    main()
