#!/usr/bin/env python3
"""Check two x86-64 Linux player builds across a research-only source edit.

Require identical allocated sections except for the GNU build ID and moved
panic locations in one named Rust source. Check both sides against the
corresponding source lines. This does not compare debug or symbol tables.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import subprocess

from loc_xrefs import Elf, SHF_ALLOC, SHT_NOBITS


ROOT = Path(__file__).resolve().parents[2]


def require(ok, what):
    if not ok:
        raise ValueError(what)


def source_lines(name, revision):
    if revision is None:
        return (ROOT / name).read_bytes().splitlines()
    require(re.fullmatch(r"[a-f0-9]{7,40}", revision), "expected a Git object ID")
    return subprocess.check_output(["git", "cat-file", "blob", f"{revision}:{name}"], cwd=ROOT).splitlines()


def layout(elf):
    return [(s["name"], s["type"], s["addr"], s["size"], s["flags"], s["align"])
            for s in elf.secs if s["flags"] & SHF_ALLOC]


def compare(old, new, source, before, after, count):
    sections = layout(old)
    require(sections == layout(new), "allocated section layout changed")
    require(old.sec(".text")["size"] > 0, "empty code")
    rel = old.relative_relocs()
    require(rel == new.relative_relocs(), "relative relocations changed")
    moves = []
    changed = {}
    for name, typ, addr, size, _, _ in sections:
        if typ == SHT_NOBITS or not size:
            continue
        x, y = old.read(addr, size), new.read(addr, size)
        require(x and y and len(x) == len(y) == size, f"cannot read {name}")
        if x == y:
            continue
        require(name in (".note.gnu.build-id", ".data.rel.ro"), f"changed section {name}")
        offsets = [i for i, (a, b) in enumerate(zip(x, y)) if a != b]
        changed[name] = len(offsets)
        if name == ".note.gnu.build-id":
            require(size >= 16 and x[:16] == y[:16] and x[:4] == b"\x04\0\0\0"
                    and int.from_bytes(x[4:8], "little") == size - 16
                    and x[8:16] == b"\x03\0\0\0GNU\0", "changed build ID header")
            continue
        # Rust Location is a relocated &str followed by a u32 line and u32 column.
        for site in sorted({(addr + i) & ~7 for i in offsets}):
            ptr = site - 16
            require(ptr >= addr and ptr in rel and site + 8 <= addr + size, "missing Location pointer")
            for image in (old, new):
                require(image.u64(ptr + 8) == len(source) and image.read(rel[ptr], len(source)) == source,
                        f"other Location source at {site:#x}")
            left, right, col = old.u32(site), new.u32(site), old.u32(site + 4)
            require(col == new.u32(site + 4) and 0 < col, "changed column")
            require(1 <= left <= len(before) and 1 <= right <= len(after) and left != right, "invalid lines")
            require(before[left - 1] == after[right - 1], f"source text changed at {left}:{col}")
            moves.append((site, left, right, col))
    require(len(moves) == count, f"expected {count} line shifts, found {len(moves)}")
    return moves, changed


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--previous", required=True, type=Path)
    ap.add_argument("--player", required=True, type=Path)
    ap.add_argument("--source", required=True, help="e.g. src/graphwar_backend.rs")
    ap.add_argument("--before", required=True, help="commit ID of the previous source")
    ap.add_argument("--after", help="commit ID of the new source (default: current working tree)")
    ap.add_argument("--locations", required=True, type=int)
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    if not re.fullmatch(r"src/[a-z0-9_]+\.rs", args.source) or args.locations < 0:
        ap.error("expected a src/*.rs module and nonnegative Location count")
    if args.player.samefile(args.previous):
        ap.error("provide two distinct builds")
    before, after = (source_lines(args.source, rev) for rev in (args.before, args.after))
    old, new = Elf(args.previous), Elf(args.player)

    def verify():
        return compare(old, new, args.source.encode(), before, after, args.locations)

    moves, changes = verify()
    for pc, left, right, column in moves:
        print(f"{pc:#x} {left}:{column} -> {right}:{column}")
    text = old.sec(".text")
    print(len(layout(old)), "allocated sections, changed bytes", changes)
    print(".text", text["size"], sha256(old.read(text["addr"], text["size"])).hexdigest())
    if args.negative:
        # Change only the in-memory copy and check the reason for rejection.
        cases = [(text["addr"], "changed section .text")]
        if moves:
            cases.append((moves[0][0] + 4, "changed column"))
        saved = new.data
        for address, reason in cases:
            pos = new.va2off(address)
            new.data = saved[:pos] + bytes([saved[pos] ^ 1]) + saved[pos + 1:]
            try:
                verify()
            except ValueError as exc:
                require(str(exc) == reason, exc)
                print("rejected", reason)
            else:
                raise ValueError(f"missed {reason}")
            finally:
                new.data = saved


if __name__ == "__main__":
    main()
