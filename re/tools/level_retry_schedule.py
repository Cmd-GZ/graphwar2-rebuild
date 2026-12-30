#!/usr/bin/env python3
"""Measure the two queue stores before every ARM64 terrain callback.

This is a differential experiment. level_retry_order.py remains strict.
Each player is declared as either a match or a particular mismatch.
"""

import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path

import level_retry_order as retry
from linux_oracle import REPO_ROOT, _require as check
from player_machine import player_elf_machines


def pairs(row):
    """Only clears before terrain generation. Do not change final delivery."""
    for label, _, _, end in row["observations"]:
        if label == "terrain":
            check(end >= 3, "missing writes")
            yield end - 3


def hypothesis(row, swap):
    data = deepcopy(row)
    writes = data["changes"]
    for i in pairs(row):
        check(
            writes[i : i + 3] == [["Q", -1], ["buffer", 0], ["Q", 0]],
            ("stock order", i),
        )
        if swap:
            writes[i], writes[i + 1] = writes[i + 1], writes[i]
    return data


def trial(path, mode):
    stores = {}
    row = retry.run(path, mode, "android", arm_stores=stores)
    sites = []
    for i in pairs(row):
        (a, w), (b, z) = stores[i], stores[i + 1]
        check((w, z) == (8, 8), ("write width", w, z))
        sites.append((a, b))
    return row, sites


def original():
    rows, sites = {}, Counter()
    for mode in retry.CASES:
        sample, addresses = trial(None, mode)
        retry.verify(mode, sample, retry.run(None, mode, "linux"), "original")
        hypothesis(sample, False)
        rows[mode] = sample
        sites.update(addresses)
    check(sites == {(0x3DC314, 0x3DC318): 27}, ("stock terrain clears", sites))
    return rows


def compare(path, rows, swap, sources):
    sites, examples = Counter(), 0
    for mode in retry.CASES:
        sample, addresses = trial(path, mode)
        expected = hypothesis(rows[mode], swap)
        retry.verify(mode, sample, expected, "player", sources)
        sites.update(addresses)
        if addresses:
            examples += 1
    check(
        (examples, sum(sites.values())) == (18, 27), ("terrain cases", examples, sites)
    )
    result = "different" if swap else "same"
    print(path, result, [(hex(a), hex(b), n) for (a, b), n in sorted(sites.items())])


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--borrow-first", type=Path, action="append", default=[])
    ap.add_argument("--length-first", type=Path, action="append", default=[])
    ap.add_argument("--source-root", type=Path, default=REPO_ROOT)
    args = ap.parse_args()
    if not __debug__ or not (args.borrow_first or args.length_first):
        ap.error("provide an Android player and enable assertions")
    check(
        set(player_elf_machines(args.borrow_first, args.length_first).values())
        == {183},
        "AArch64",
    )
    sources = {
        p: (args.source_root / p).read_text(encoding="utf-8").splitlines()
        for p in (retry.GEN, retry.POS)
    }
    rows = original()
    observed = sum(len(x["observations"]) for x in rows.values())
    writes = sum(len(x["changes"]) for x in rows.values())
    check((len(rows), observed, writes) == (19, 291, 1074), "reference coverage")
    print(f"Reference {len(rows)} cases, {observed} observations, {writes} writes")
    for swap, paths in [(False, args.borrow_first), (True, args.length_first)]:
        for path in paths:
            compare(path, rows, swap, sources)


if __name__ == "__main__":
    main()
