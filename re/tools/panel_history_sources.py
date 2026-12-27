#!/usr/bin/env python3
"""Bound the unanchored stretch between the last history row and the third tick.

Check referenced Location slots and direct append calls. Neither function
order in .text nor absence of a line number locates a source declaration.
Use --history for the three historical Apple releases in addition to 2.0.60.
"""

import argparse
import re
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from capstone.arm64_const import ARM64_OP_IMM
from capstone.x86_const import X86_OP_IMM

from itch_reference import require
from loc_xrefs import KNOWN_SHA256, parse_eh_frame
from macos_grid_check import references
from macos_history import TARGET, load
from macos_symbols import images
from name_bridge import Elf
from platform_source_sites import ANDROID, LINUX, pinned
from remove_player_sites import ANDROID_SHA

SOURCE = "src/graphwar_play_screen_control.rs"
MAC_PREFIX = "<graphwarrust::graphwar_play_screen_control::GraphwarPlayScreenControl>::"
LEGACY = "_ZN12graphwarrust28graphwar_play_screen_control25GraphwarPlayScreenControl"
TARGETS = {"process", "clear_state", "append_function_entry", "append_debug_text"}
ORDER = [
    (544, 42),
    (275, 41),
    (278, 45),
    (292, 44),
    (527, 38),
    (535, 54),
    (530, 54),
    (345, 42),
    (350, 44),
    (351, 58),
    (352, 67),
    (353, 65),
    (354, 55),
    (363, 47),
    (364, 53),
    (365, 43),
    (307, 41),
    (310, 40),
]


def inspect(label, slots, arm, entries):
    require(len(slots) == 64, f"{label} panel locations")
    span = [pair for slot, pair in sorted(slots.items()) if 275 <= pair[0] <= 544]
    require(span == ORDER, (label, span))
    require(set(entries) == TARGETS, label)
    dis = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    dis.detail = True
    branch, kind = ("bl", ARM64_OP_IMM) if arm else ("call", X86_OP_IMM)
    append = entries["append_function_entry"][0]
    for name, (pc, code) in entries.items():
        seq = list(dis.disasm(code, pc))
        require(
            seq and seq[-1].address + seq[-1].size == pc + len(code),
            f"{label} {name} undecoded tail",
        )
        hits = sorted(slots[k] for k in references(seq, arm) if k in slots)
        require(hits == (sorted(ORDER) if name == "process" else []), (name, hits))
        if name == "process":
            calls = [
                i.address
                for i in seq
                if i.mnemonic == branch
                and i.operands[0].type == kind
                and i.operands[0].imm == append
            ]
            require(len(calls) == 2, (label, calls))
            print(
                label,
                hex(pc),
                "history gap 366..526",
                *(hex(c) for c in calls),
                "->",
                hex(append),
            )


def elf_tables(path, digest, linux):
    elf = pinned(Elf(path), digest)
    slots = {k: (r, c) for k, (p, r, c) in elf.locations().items() if p == SOURCE}
    if linux:
        require(elf.relocs()[0x9BAC98] == (8, 0x3C2530), "GOT positive control")
        va, off, n = elf.sec[".eh_frame"]
        sizes = dict(parse_eh_frame(elf.data[off : off + n], va))
        found = {
            k: (pc, sizes[pc])
            for k, pc in {
                "process": 0x3DCBB0,
                "clear_state": 0x3D8FD0,
                "append_debug_text": 0x3D93C0,
                "append_function_entry": 0x3D9590,
            }.items()
        }
    else:
        found = {}
        for sym, pc, size in elf.func_symbols():
            for name in TARGETS:
                if sym.startswith(f"{LEGACY}{len(name)}{name}17h"):
                    require(name not in found, name)
                    found[name] = pc, size
    va, off, n = elf.sec[".text"]
    entries = {
        name: (pc, elf.data[off + pc - va : off + pc - va + size])
        for name, (pc, size) in found.items()
    }
    inspect("Linux" if linux else "Android", slots, not linux, entries)


def mac_tables(version, mach):
    members = {n.removeprefix(MAC_PREFIX) for n in mach.names if n.startswith(MAC_PREFIX)}
    require(
        len(members) == 13
        and "new::{closure#2}" in members
        and len([m for m in members if "::" not in m]) == 12,
        (version, mach.arch, members),
    )
    slots = {}
    f = SOURCE.encode()
    for hit in re.finditer(re.escape(struct.pack("<Q", len(f))), mach.data):
        offset = hit.start() - 8
        if offset < 0 or offset % 8 or offset + 24 > len(mach.data):
            continue
        ptr, n, row, col = struct.unpack_from("<QQII", mach.data, offset)
        if mach.data[ptr : ptr + n] == f:
            slots[offset] = row, col
    entries = {}
    for name in TARGETS:
        pc = mach.one(MAC_PREFIX + name)
        entries[name] = pc, mach.span(pc)
    inspect(f"{version}/{mach.arch}", slots, mach.arch == "arm64", entries)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--history", action="store_true")
    args = parser.parse_args()
    elf_tables(LINUX, KNOWN_SHA256, True)
    elf_tables(ANDROID, ANDROID_SHA, False)
    versions = load()[0] if args.history else {TARGET: images()}
    for v, machs in versions.items():
        for m in machs.values():
            mac_tables(v, m)


if __name__ == "__main__":
    main()
