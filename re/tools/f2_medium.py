#!/usr/bin/env python3
"""Check two Linux instruction interiors in off-denominator F2 medium FDEs."""

import argparse
from hashlib import sha256
import struct

from addr_probe import Ctx, SO_DEFAULT, ghidra_starts
from low_fde_sites import DENOM, LINUX, instructions, req


def validate(starts):
    """Only strict instruction interiors are projected, never the enclosing types."""
    ordered = sorted(starts)
    req(
        len(ordered) == 13263 and sha256(struct.pack("<13263Q", *ordered)).hexdigest() == DENOM,
        "Linux denominator",
    )
    ctx = Ctx(SO_DEFAULT)
    req(sha256(ctx.elf.data).hexdigest() == LINUX, "Linux fingerprint")
    out = {}
    for pc, lo, hi, ins, width in (
        (0x5C53AB, 0x5C52B0, 0x5C547B, 0x5C53A9, 3),
        (0x5C6507, 0x5C64F0, 0x5C6529, 0x5C6505, 4),
    ):
        req(lo not in ordered and pc in ordered and ctx.fde_extent(pc) == (lo, hi), f"parent {lo:#x}")
        req(
            ins < pc < ins + width and any(i[:3] == (ins, width, "mov") for i in instructions(ctx, lo, hi)),
            f"instruction covering {pc:#x}",
        )
        out[pc] = (
            "na:other",
            "dup:ghidra-split",
            f"mid-insn({lo:#x}..{hi:#x}, +{pc-ins}@{ins:#x})",
            f"观测 从父 FDE 顺序解码，落在 {ins:#x} 的 {width} 字节 mov 指令内部。",
        )
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    rows = validate(ghidra_starts() or ())
    for pc, row in rows.items():
        print(hex(pc), *row[:3])


if __name__ == "__main__":
    main()
