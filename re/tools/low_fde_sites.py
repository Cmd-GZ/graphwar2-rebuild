#!/usr/bin/env python3
"""Check instruction coverage inside the 682 off-denominator F2 low preclass FDEs.

Only strict interiors of decoded instructions are new main-ledger candidates.
No parent identity or indirect branch target is inferred from this table.
"""

from __future__ import annotations

import csv
import hashlib
import io
import struct
from bisect import bisect_left
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs

DENOM = "c56fa6a4636f4d704aadfb27c3582801ee6624adfb2096405bb60ead20530a08"
LINUX = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
F2 = "0ecdea02a9abac5663ac25e88372384f30bc41989656ba2ff259f3d7bd5df28e"
PREVIOUS = 0x85067B  # v3 C134 already identifies this split.
DECODER = Cs(CS_ARCH_X86, CS_MODE_64)
ALIGNED = {
    0x547F28,
    0x547FE5,
    0x548418,
    0x54B294,
    0x54B3AD,
    0x54B422,
    0x54B43F,
    0x5AD8C0,
    0x5B2243,
    0x5B23C0,
    0x5B2450,
    0x5B2540,
    0x5C617A,
    0x5C6414,
    0x5C65EE,
    0x5C6641,
    0x5DF5B6,
    0x5E0C95,
    0x6970B0,
    0x780277,
    0x780562,
    0x8A84A0,
}


def req(ok, msg):
    if not ok:
        raise ValueError(str(msg))


def table(path, digest):
    text = Path(path).read_text(encoding="utf-8")
    req(hashlib.sha256(text.encode()).hexdigest() == digest, f"historical table {path}")
    rows = list(csv.DictReader(io.StringIO(text), delimiter="\t"))
    items = {int(row["fde_start"], 0): row for row in rows}
    req(len(rows) == len(items), "duplicate FDE")
    return items


def cohort(source):
    data = table(source, F2)
    keep = {a: r for a, r in data.items() if (r["risk_tier"], r["verdict"]) == ("low", "preclass")}
    req(len(data) == 1232 and len(keep) == 682, "F2 input counts")
    return keep


def instructions(ctx, start, end):
    raw = ctx.read(start, end - start)
    req(raw and len(raw) == end - start, f"truncated {start:#x}")
    ins = tuple(DECODER.disasm_lite(raw, start))
    req(
        ins and ins[-1][0] + ins[-1][1] == end and sum(x[1] for x in ins) == end - start,
        f"decode {start:#x}",
    )
    return ins


def validate(ctx, starts, fixtures=None):
    """Return only new, strict mid-instruction candidates. Never read global_triage.tsv."""
    if fixtures is None:
        import v3_task_f2_hrest_rest as v3

        fixtures = Path(v3.RE_FIXTURES)
    req(hashlib.sha256(ctx.elf.data).hexdigest() == LINUX, "Linux fingerprint")
    ordered = sorted(starts)
    req(
        len(ordered) == 13263 and hashlib.sha256(struct.pack("<13263Q", *ordered)).hexdigest() == DENOM,
        "denominator",
    )
    req(
        ctx.rel.get(0x9BAC98) == 0x3C2530
        and ctx.read(0x3C30C1, 6) == b"\xff\x15" + struct.pack("<i", 0x9BAC98 - 0x3C30C7),
        "GOT call control",
    )
    req(ctx.rel.get(0x9BA5A0) == 0x528070, "GOT deallocator control")
    hits, aligned, parents = {}, set(), set()
    boundaries = hashlib.sha256()
    for lo, row in cohort(Path(fixtures) / "v3_task_f2_hrest_rest.tsv").items():
        hi = int(row["fde_end"], 0)
        req(
            lo + int(row["fde_size"]) == hi and ctx.fde_extent(lo) == ctx.fde_extent(hi - 1) == (lo, hi),
            f"FDE {lo:#x}",
        )
        subset = ordered[bisect_left(ordered, lo) : bisect_left(ordered, hi)]
        if not subset:
            continue
        ins = instructions(ctx, lo, hi)
        for va in subset:
            req(lo < va and ctx.fde_extent(va) == (lo, hi), f"off-denominator {va:#x}")
            parents.add(lo)
            [(pc, n, m, v)] = [x for x in ins if x[0] <= va < x[0] + x[1]]
            req(va not in hits and va not in aligned, f"duplicate owner {va:#x}")
            boundaries.update(struct.pack("<5Q", lo, hi, va, pc, n))
            if va == pc:
                aligned.add(va)
                continue
            req(pc < va < pc + n and m, f"interior {va:#x}")
            hits[va] = ("na:other", "dup:ghidra-split", f"mid-insn({lo:#x}..{hi:#x}, +{va - pc}@{pc:#x})")
    req(len(hits) == 131 and PREVIOUS in hits and aligned == ALIGNED and len(parents) == 56, "split cohort")
    req(not (hits.keys() | aligned).intersection(ctx.rel.values()), "relocation to interior")
    req(
        boundaries.hexdigest() == "b8ac88eea1cecc3a2f8bb507501a1f12af25757674d746d94f7765ba7a0fa8d1",
        "instruction boundaries",
    )
    del hits[PREVIOUS]
    return hits
