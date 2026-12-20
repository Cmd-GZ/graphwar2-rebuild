#!/usr/bin/env python3
"""Compare release setup callback captures with the original installed vtables."""
import argparse
import csv
from pathlib import Path
import re
import struct
import subprocess

from addr_probe import Ctx


def callback_sizes(library, method):
    ctx = Ctx(library)
    symbols = subprocess.check_output(["nm", "-C", "--defined-only", library], text=True)
    bodies, once = {}, {}
    # Match both rustc trait-name spellings. Ignore references from drop glue.
    owner = r"gw2_rebuild::graphwar_setup_control::(?:node_class::)?GraphwarSetupControl"
    if method == "ready":
        owner = rf"(?:{owner} as \S+::IControl|\S+::IControl for {owner})"
    pattern = re.compile(rf"<{owner}>::{method}::\{{closure#(\d+)\}}")
    for row in symbols.splitlines():
        fields = row.split(maxsplit=2)
        if len(fields) != 3:
            continue
        addr, _, name = fields
        body = pattern.fullmatch(name)
        shim = pattern.match(name[1:]) if name.startswith("<<") else None
        if body:
            bodies[int(body[1])] = int(addr, 16)
        elif shim and name.endswith("::call_once::{shim:vtable#0}"):
            once[int(shim[1])] = int(addr, 16)
    assert bodies and bodies.keys() == once.keys(), (method, bodies, once)
    sizes = {}
    for i, body in bodies.items():
        (slot,) = [p for p, f in ctx.rel.items() if f == body and ctx.rel.get(p - 8) == once[i]]
        size, alignment = struct.unpack("<2Q", ctx.read(slot - 24, 16))
        assert size and alignment == 8 and body != once[i]
        sizes[i] = size
    return sizes


def check(library, method):
    table = Path(__file__).resolve().parents[1] / "fixtures/button_callbacks.tsv"
    with table.open(encoding="utf-8") as stream:
        rows = csv.DictReader(stream, delimiter="\t")
        expected = {int(r["ordinal"]): int(r["capture_bytes"]) for r in rows
                    if r["owner"] == "GraphwarSetupControl" and r["method"] == method}
    actual = callback_sizes(library, method)
    assert actual == expected, (method, actual, expected)
    print(method, len(actual), "matching FnOnce/FnMut slot pairs, capture sizes",
          [actual[i] for i in sorted(actual)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--rebuilt-so", type=Path, required=True, help="Unstripped Linux x86_64 release build.")
    args = parser.parse_args()
    check(args.rebuilt_so, "ready")
    check(args.rebuilt_so, "connect_entry_buttons")
