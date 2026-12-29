#!/usr/bin/env python3
"""Cross-check the campaign setup Location tables without assuming identical file offsets."""

import argparse
import csv
import gc
import hashlib
import re
import struct
from collections import Counter
from pathlib import Path

from campaign_layout_edges import originals, open_player
from campaign_setup_order import BOTS, ROOT, SOURCE
from linux_oracle import _require as check


def locations(tag, machine):
    # Inspect the mapped images after the ELF, PE and Mach-O loaders ran.
    # The Mach-O arena begins at 16 MiB. ELF test arenas sit higher.
    if tag == "windows":
        lo = machine.pe.image_base
        hi = lo + machine.pe.size_of_image
    else:
        lo, hi = 0, 0x1000000
    blocks = [
        (a, bytes(machine.uc.mem_read(a, b + 1 - a)))
        for a, b, _ in machine.uc.mem_regions()
        if lo <= a < hi
    ]
    names = {
        a + match.start()
        for a, block in blocks
        for match in re.finditer(re.escape(SOURCE), block)
    }
    sites = []
    for name in names:
        pair = re.escape(struct.pack("<QQ", name, len(SOURCE)))
        for _, block in blocks:
            for match in re.finditer(pair, block):
                sites.append(struct.unpack_from("<II", block, match.end()))
    check(sites and len(set(sites)) == len(sites), (tag, "empty or duplicate Location"))
    return sorted(sites)


def anchors():
    with (ROOT / "fixtures/level_setup_anchors.tsv").open(encoding="utf-8") as f:
        rows = csv.DictReader(
            (line for line in f if not line.startswith("#")), delimiter="\t"
        )
        table = [r for r in rows if r["kind"] != "dispatch"]
    check([int(r["level"]) for r in table] == list(range(21)), "campaign rows")
    return table


def relative(seq):
    return [(line - seq[0][0], col) for line, col in seq]


def reference(sites):
    groups = []
    total = Counter()
    for level, row in enumerate(anchors()):
        lo, hi = map(int, row["src_lines"].split("-"))
        sections = []
        for key in ("preset_lines", "second_lines"):
            span = row[key]
            if span == "unknown":
                sections.append([])
                continue
            a, *rest = map(int, span.split("-"))
            b = rest[0] if rest else a
            section = [(line, col) for line, col in sites if a <= line <= b]
            check(section and section[0][0] == a and section[-1][0] == b, (key, row))
            sections.append(section)
        terrain, layout = sections
        first = (terrain or layout)[0][0]
        setup = [(line, col) for line, col in sites if lo <= line < first]
        check(setup[:2] == [(lo, 37), (lo, 91)], (level, setup))
        end = (hi, 31 if level in BOTS else 27)
        total.update(setup + terrain + layout + [end])
        groups.append((relative(setup), relative(terrain), relative(layout), end[1]))
    check(
        len(sites) == 590 and total == Counter(sites),
        "overlap or unassigned original slot",
    )
    counts = [sum(len(g[i]) for g in groups) for i in range(3)]
    check(counts == [452, 21, 96], counts)
    return groups


def source_sites():
    path = ROOT.parent / SOURCE.decode()
    sites = []
    for line, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        for hit in re.finditer(r"\.(borrow_mut|borrow|unwrap)\(", text):
            sites.append((line, hit.start(1) + 1))
    return sites


def verify(tag, sites, groups, previous=False):
    # The first GameState lookup has both a RefCell and an Option panic.
    pool = set(sites)
    starts = [x for x, c in sites if c == 37 and (x, 91) in pool]
    check(len(starts) == 21, (tag, starts))
    helpers = [site for site in sites if site[0] < starts[0]]
    check(len(helpers) == (14 if previous else 10), (tag, helpers))
    count = 0
    for level, (setup, terrain, _, last_col) in enumerate(groups):
        first = starts[level]
        stop = starts[level + 1] if level < 20 else sites[-1][0] + 1
        block = [(line, col) for line, col in sites if first <= line < stop]
        want = setup
        if previous and level in BOTS:
            # ae0860ec nested the event in the queue call, spanning three lines.
            [queue] = [line for line, col in setup if col == 29]
            want = [(x - 1 if x == queue else x + int(x > queue), c) for x, c in setup]
            count += sum(x != y for x, y in zip(want, setup))
        prefix = relative(block[: len(setup)])
        preset = relative(block[len(setup) : -1])
        check(prefix == want, (tag, level, "setup", prefix, want))
        check(preset == ([] if previous else terrain), (tag, level, "terrain", preset))
        check(
            block[-1][1] == last_col and len(block) > len(setup),
            (tag, level, "start_game"),
        )
    check(count == (35 if previous else 0), (tag, count))
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", action="append", type=Path, default=[])
    parser.add_argument(
        "--previous",
        action="append",
        type=Path,
        default=[],
        help="ae0860ec before terrain callback recovery",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    base = None
    seen = set()
    for tag, machine, *_ in originals():
        sites = locations(tag, machine)
        if base is None:
            base = sites
        check(sites == base, (tag, "original table differs"))
        print(tag, len(sites), "original sites")
        seen.add(tag)
        del machine
        gc.collect()
    check(seen == {"linux", "windows", "android", "mac_x86", "mac_arm"}, seen)
    groups = reference(base)
    source = source_sites()
    verify("source", source, groups)
    print(
        "source",
        len(source),
        "sites; compared 452 setup, 21 preset and 21 start columns",
    )
    for previous, paths in ((False, args.player), (True, args.previous)):
        for path in paths:
            tag, machine, _ = open_player(path)
            sites = locations(tag, machine)
            diff = verify(tag, sites, groups, previous)
            if not previous:
                check(sites == source, (tag, "binary and source sites differ"))
            print(
                "previous" if previous else "player",
                tag,
                hashlib.sha256(path.read_bytes()).hexdigest(),
                len(sites),
                "sites",
                diff,
                "setup offsets different",
            )
            del machine
            gc.collect()
    print(
        f"PASS originals={len(seen)} players={len(args.player)} previous={len(args.previous)}"
    )


if __name__ == "__main__":
    main()
