#!/usr/bin/env python3
"""Synthetic original/player draw comparison across signed and unsigned tick boundaries."""

import argparse
from pathlib import Path
from struct import pack, unpack

from function_draw_reveal import REF_DIR, Pair, emu, ops_named, start_events
from linux_oracle import _require as check


def run(path, frozen):
    p = Pair(path, frozen, False)
    for start, channels in [
        (101, (1, 2, 3)),
        (0x7FFFFFFD, (0xFF, 0, 0)),
        (0x80000064, (0, 0xFE, 0xAA)),
        (0xFFFFFFB0, (0x80, 0x81, 0xF1)),
    ]:
        ev = start_events("NormalFunction", "0", 0.0, 0.0, 1.96, start)
        ev[3][1]["color"] = dict(zip("rgb", channels))
        p.feed(start - 4, ev)
        s, e, bl = channels
        rgb = s + (e << 8) + (bl << 16)
        for tick, ns, count in [
            (start, 0, 0),
            (start + 1, 0, 30),
            (start + 1, 9_000_000, 46),
            (start + 4, 0, 120),
            (start + 67, 0, 0),
        ]:
            _, ops, _, table = p.draw(tick, ns)
            us, rs = ops_named(ops, "update"), ops_named(ops, "rgba")
            if count == 0:
                check(not table and not us and not rs)
                continue
            check(us == [(210, 210, count, rgb)], (us, count))
            expected = unpack("<4I", pack("<4f", *(x / 255.0 for x in channels), 1.0))
            check(
                len(rs) == 1 + int(tick == start + 1 and ns == 0)
                and all(tuple(r[-4:]) == expected for r in rs),
                (rs, expected),
            )
    result = (p.frames, p.points, p.heads, p.freed, p.trace.hexdigest())
    check(result[:4] == (20, 480, 60, 4), result)
    print(path.parent.name, frozen, *result)
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", action="append", type=Path, required=True)
    args = ap.parse_args()
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    results = set()
    for path in args.player:
        for frozen in (False, True):
            results.add(run(path, frozen))
    check(len(results) == 1, results)


if __name__ == "__main__":
    main()
