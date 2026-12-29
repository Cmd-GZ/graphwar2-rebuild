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

from campaign_layout_edges import (
    Layout,
    borrow_conflicts,
    open_player,
    originals,
    player,
    relative_locations,
    run,
)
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


def verify(tag, sites, groups, role="player"):
    previous = role == "previous"
    helpers_expected = {"previous": 14, "grouped": 10, "player": 0}[role]
    # The first GameState lookup has both a RefCell and an Option panic.
    pool = set(sites)
    starts = [x for x, c in sites if c == 37 and (x, 91) in pool]
    check(len(starts) == 21, (tag, starts))
    helpers = [site for site in sites if site[0] < starts[0]]
    check(len(helpers) == helpers_expected, (tag, helpers))
    count = 0
    for level, (setup, terrain, layout, last_col) in enumerate(groups):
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
        offset = len(setup) + (0 if previous else len(terrain))
        preset = relative(block[len(setup) : offset])
        placement = relative(block[offset:-1])
        check(
            placement == (layout if role == "player" else []),
            (tag, level, "layout", placement, layout),
        )
        check(prefix == want, (tag, level, "setup", prefix, want))
        check(preset == ([] if previous else terrain), (tag, level, "terrain", preset))
        check(
            block[-1][1] == last_col and len(block) > len(setup),
            (tag, level, "start_game"),
        )
    check(count == (35 if previous else 0), (tag, count))
    return count


def spacing(base, source):
    # Keep residual differences visible without prescribing source formatting.
    stats = Counter()
    offsets = {}
    for row in anchors():
        a, b = map(int, row["src_lines"].split("-"))
        entries = [(line, col) for line, col in base if a <= line <= b]
        block, source = source[: len(entries)], source[len(entries) :]
        check(len(entries) == len(block), row)
        for (i, col), (j, actual) in zip(
            relative(entries), relative(block), strict=True
        ):
            check(col == actual, (row, col, actual))
            if i != j:
                kind = "start_game" if i == b - a else "body"
                stats[kind] += 1
                offsets.setdefault(kind, {}).setdefault(j - i, set()).add(
                    int(row["level"])
                )
    check(not source, source)
    for kind, groups in offsets.items():
        print(
            kind,
            "line shift -> levels",
            {k: sorted(v) for k, v in sorted(groups.items())},
        )
    return dict(stats)


def link_layout(image, sites, groups, baseline=None):
    """Require every static layout coordinate to occur in its own callback."""
    vm = Layout(*image)
    rows, points = run(vm, baseline)
    borrows = borrow_conflicts(vm)
    relative_locations(points, borrows)
    offset = 0
    for level, (setup, terrain, layout, _) in enumerate(groups):
        offset += len(setup) + len(terrain)
        expected = set(sites[offset : offset + len(layout)])
        observed = {
            position
            for events in (points, borrows)
            for (k, _, _), position in events.items()
            if k == level
        }
        check(
            observed == expected, (vm.tag, level, "layout sites", observed ^ expected)
        )
        offset += len(layout) + 1
    check(offset == len(sites), ("unassigned sites", vm.tag))
    print(vm.tag, "observed all 96 layout sites in their own levels")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--execute-layout",
        action="store_true",
        help="match controlled failures to the tables of all originals and each --player",
    )
    parser.add_argument("--player", action="append", type=Path, default=[])
    parser.add_argument(
        "--previous",
        action="append",
        type=Path,
        default=[],
        help="ae0860ec before terrain callback recovery",
    )
    parser.add_argument(
        "--grouped",
        action="append",
        type=Path,
        default=[],
        help="96ca8be5 with shared layout helpers",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    base = None
    seen = set()
    baseline = None
    for image in originals(all_layouts=args.execute_layout):
        tag = image[0]
        sites = locations(tag, image[1])
        if base is None:
            base = sites
            groups = reference(base)
        check(sites == base, (tag, "original table differs"))
        print(tag, len(sites), "original sites")
        if args.execute_layout:
            rows = link_layout(image, sites, groups)
            if baseline is None:
                baseline = rows
            check(rows == baseline, (tag, "original traces differ"))
        seen.add(tag)
        del image
        gc.collect()
    check(seen == {"linux", "windows", "android", "mac_x86", "mac_arm"}, seen)
    source = source_sites()
    verify("source", source, groups)
    print(
        "source",
        len(source),
        "sites; compared 452 setup, 21 preset, 96 layout and 21 start columns",
        "whole-level line deltas",
        spacing(base, source),
    )
    images = set()
    for role, paths in (
        ("player", args.player),
        ("grouped", args.grouped),
        ("previous", args.previous),
    ):
        for path in paths:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            check(digest not in images, ("duplicate library", path))
            images.add(digest)
            execute = args.execute_layout and role == "player"
            image = player(path, all_layouts=True) if execute else open_player(path)
            tag = image[0]
            sites = locations(tag, image[1])
            diff = verify(tag, sites, groups, role)
            if role == "player":
                check(sites == source, (tag, "binary and source sites differ"))
                if execute:
                    link_layout(image, sites, groups, baseline)
            print(
                role,
                tag,
                digest,
                len(sites),
                "sites",
                diff,
                "setup offsets different",
            )
            del image
            gc.collect()
    print(
        f"PASS originals={len(seen)} players={len(args.player)} previous={len(args.previous)} grouped={len(args.grouped)}"
    )


if __name__ == "__main__":
    main()
