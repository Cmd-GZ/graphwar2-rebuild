#!/usr/bin/env python3
"""Run both EntityDrawer::process binaries with show_names off.

The engine boundary uses inert handles. Check actual visibility calls and
retain/death order, including the no-op live and already hidden dead frames.
"""

import argparse
from copy import deepcopy
from pathlib import Path

from entity_sprite_lifetime import Original, Player, frames, life, remove
from linux_oracle import REF_DIR, SHA256, _require as check, emu


class HiddenOriginal(Original):
    def process(self, tick, dirty):
        # Labels.process writes the show_names field immediately before entry.
        return super().process(tick, dirty, names=False)


def steps():
    yield next(frames())
    yield (
        "move",
        71,
        [("PosInfo", dict(entity_id=107, pos_x=2.0, pos_y=3.0, radius=0.5))],
    )
    yield "clean", 72, []
    yield "death", 73, [life(False)]
    yield "hiding", 133, []
    yield "hidden", 134, []
    yield "remove", 135, [remove()]


def observe(machine, mode, audit=False):
    if isinstance(machine, Player):
        machine.wr(machine.play + 0xA1, b"\0")
    records = {}
    for case, tick, events in steps():
        row = machine.run(mode, case, tick, events)
        records[case] = row
        if not audit:
            continue
        if case == "remove":
            check(not row["nodes"])
            continue
        (h,) = [n[2] for n in row["nodes"] if n[1] == 3]
        calls = row["calls"]
        vis = [v for v in calls if v[0] in ("is_visible", "visible") and v[1] == h]
        expected = {
            "live": [("visible", h, 0)],
            "move": [("visible", h, 0)],
            "clean": [],
            "death": [("visible", h, 1)],
            "hiding": [("is_visible", h, 1), ("visible", h, 0)],
            "hidden": [("is_visible", h, 0)],
        }
        check(vis == expected[case], (case, vis))
    check(machine.added == machine.queued)
    return records


def old_trace(expected):
    # Insert the exact extra read observed before the live hide call.
    # Never rewrite either binary's own trace.
    result = deepcopy(expected)
    for case in ("live", "move"):
        row = result[case]
        (handle,) = [n[2] for n in row["nodes"] if n[1] == 3]
        calls = row["calls"]
        index = calls.index(("visible", handle, 0))
        calls.insert(index, ("is_visible", handle, 1))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--player", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    for mode in ("per-event", "per-batch"):
        expected = observe(HiddenOriginal(), mode, audit=True)
        print(
            "Linux",
            SHA256,
            mode,
            len(expected),
            "frames",
            sum(len(r["calls"]) for r in expected.values()),
            "calls",
        )
        for prev, paths in ((True, args.previous), (False, args.player)):
            for path in paths:
                got = observe(Player(path), mode)
                wanted = old_trace(expected) if prev else expected
                for k in wanted:
                    check(got[k] == wanted[k], (k, got[k], wanted[k]))
                print(
                    mode,
                    "negative control: 2 extra is_visible"
                    if prev
                    else "matching visibility and lifetime",
                )


if __name__ == "__main__":
    main()
