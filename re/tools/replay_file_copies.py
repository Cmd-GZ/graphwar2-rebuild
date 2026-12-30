#!/usr/bin/env python3
"""Check Windows replay filename calls before and after loading a game.

Use --player for slice copies and --previous for the two String clones.
Inspect the ten original DLLs on every invocation, without executing them.
"""

import argparse
from pathlib import Path

from contact_win import Image
from desktop_history import RUST, release_path, releases
from replay_row_history import EXPECTED, LOAD, UPDATE, MD, need

CLONE = "<alloc::string::String as core::clone::Clone>::clone"


def audit(path, previous, expected=None, tag=None):
    image = Image(path, expected)
    crate = "graphwarrust" if expected else "gw2_rebuild"

    def unique(*names):
        [pc] = [pc for pc, labels in image.names.items() if labels.intersection(names)]
        return pc

    def method(owner, name):
        module = "control" if owner == "ScreenControl" else "reader"
        base = f"{crate}::graphwar_replay_{module}::GraphwarReplay{owner}"
        return unique(f"{base}::{name}", f"<{base}>::{name}")

    entry = method("ScreenControl", "process")
    row, meta = entry, None
    if (tag, UPDATE) in EXPECTED:
        row = method("ScreenControl", UPDATE)
        [jump] = MD.disasm_lite(image.pe.read(entry, 5), entry)
        need(
            row == EXPECTED[tag, UPDATE] and jump[2:] == ("jmp", hex(row)),
            tag,
            "row transfer",
        )
    if (tag, LOAD) in EXPECTED:
        meta = method("ScreenControl", LOAD)
        need(meta == EXPECTED[tag, LOAD], tag, "metadata")
    read = method("Reader", "load_game")
    memcpy, clone = unique("memcpy"), unique(CLONE)

    def edges(pc):
        return [
            (op.addr, op.target())
            for op in image.code(pc).values()
            if op.name == "call" and op.args.startswith("0x")
        ]

    main = edges(row)
    body = edges(meta) if meta else main
    [load] = [pc for pc, target in body if target == read]
    [cut] = [pc for pc, target in main if target == (meta or read)]
    first = [
        (pc, target) for pc, target in body if pc < load and target in (clone, memcpy)
    ]
    keys = [pc for pc, target in main if pc > cut and target == clone]
    need(
        [t for _, t in first] == [clone if previous else memcpy] * 2,
        tag,
        "pre-read calls",
        first,
    )
    need(len(keys) == 2, tag, "row keys", keys)
    return [row, meta or row, first[0][0], first[1][0], load, *keys], image.digest


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    args = parser.parse_args()
    seen = set()

    def report(tag, path, previous, expected=None):
        result, digest = audit(path, previous, expected, tag)
        need(digest not in seen, tag, "duplicate image")
        seen.add(digest)
        print(
            tag, digest, "clone" if previous else "memcpy", *map(hex, result), sep="\t"
        )

    print(
        "build\tsha256\tfirst_calls\trow\tmetadata\tcopy1\tcopy2\treader\tcapture_key\tmap_key"
    )
    for tag, r in releases().items():
        if r["os"] == "windows":
            report(tag, release_path(r, RUST), False, r["rust_sha256"])
    need(len(seen) == 10, "missing Windows samples")
    for name in ("player", "previous"):
        for i, path in enumerate(getattr(args, name)):
            report(f"{name}{i}", path, name == "previous")


if __name__ == "__main__":
    main()
