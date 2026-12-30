#!/usr/bin/env python3
"""Check the four queue borrows in next_turn with an ordinary and a busy queue.

Use separate synthetic rooms. Stop on the busy helper before unwinding. The
original locations distinguish a shared announcement closure from three
independent calls. A macro expansion can also report separate call sites.
"""

from argparse import ArgumentParser
from pathlib import Path
from struct import pack
import gc

from linux_history_names import LINUX, check, pinned
from player_machine import player_elf_machines
from turn_removal_order import EmptyClient, Probe, fn, turn_room, words

SOURCE = "src/graphwar_turn_manager.rs"
CASES = (
    (0, True, (43, 101, 1010), (269, 46)),
    (1, True, (43, 101, 1010), (287, 50)),
    (1, False, (43, 101, 0), (294, 46)),
    (0, False, None, (362, 26)),
)


def exercise(path, mode, alive, event, busy):
    m = EmptyClient(12281) if path == LINUX else turn_room(path, 12281)
    p = Probe(m, mode, False)
    m.step(43, words(101, 1010))
    if alive:
        m.invoke(fn(m, 0x454B40, "LifeManager", "set_alive"), p.life, 1010, 1, 0, 0)
    m.step()
    check(m.rq(p.queue + 16) == 0, "expected free queue")
    if busy:
        m.wr(p.queue + 16, pack("<Q", 1))
    p.start("borrow")
    m.invoke(p.next, p.t)
    tags = [r[1:] for r in p.log if r[0] == "event"]
    check([r for r in p.log if r[0] == "alive"] == [("alive", 1010)], "soldier lookup")
    check(m.rq(p.queue + 16) == int(busy), "queue borrow changed")
    if busy:
        check(
            not tags and p.error and p.error[::2] == ("busy", 1),
            ("failure path", p.error, p.log),
        )
        check(p.lock_count == (1 if event else 2), p.log)
        check(m.rq(p.life - 8) == int(alive), "unexpected lifetime of life borrow")
        name, line, col = p.error[1]
        check(name == SOURCE and line and col, p.error)
        return line, col
    check(not p.error and p.lock_count == 2 and m.u32(p.arc + 16) == 0, "lock or error")
    check(tags and tags[-1][0] == 49 and tags[:-1] == ([event] if event else []), tags)
    return tags


def origins(rows, previous):
    check(len(rows) == 4 and rows[-1] not in rows[:3], "timer announcement")
    check(len(set(rows[:3])) == (1 if previous else 3), ("announcement origins", rows))


def reject(rows, previous):
    try:
        origins(rows, previous)
    except ValueError:
        return
    raise AssertionError("accepted wrong branch grouping")


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--previous", type=Path, action="append", default=[])
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    pinned(LINUX)
    check(
        all(v == 62 for v in player_elf_machines(args.previous, args.player).values()),
        "Linux x86-64 only",
    )
    paths = [LINUX, *args.previous, *args.player]
    check(len({p.resolve() for p in paths}) == len(paths), "distinct images required")
    for path in paths:
        rows = []
        events = []
        for mode, alive, event, expected in CASES:
            events.append(exercise(path, mode, alive, event, False))
            gc.collect()
            site = exercise(path, mode, alive, event, True)
            gc.collect()
            if path == LINUX:
                check(site == expected, (mode, alive, site))
            rows.append(site)
        previous = path in args.previous
        origins(rows, previous)
        if path == LINUX:
            ref = events
        else:
            check(events == ref, ("event content", events, ref))
        if args.negative:
            reject(rows, not previous)
            reject(rows[:3] + [rows[0]], previous)
        kind = "original" if path == LINUX else ("previous" if previous else "player")
        print(
            kind,
            path.name,
            rows,
            events,
            "negative",
            2 if args.negative else 0,
            flush=True,
        )


if __name__ == "__main__":
    main()
