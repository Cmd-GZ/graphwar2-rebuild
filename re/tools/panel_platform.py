#!/usr/bin/env python3
"""Confirm both row paths, replay icons, and Y mode guard in Linux, Android, Windows, and both macOS slices."""

import re
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from itch_reference import require
from loc_xrefs import KNOWN_SHA256, LocXrefs
from macos_grid_check import references
from macos_symbols import images
from name_bridge import Elf
from platform_source_sites import ANDROID, LINUX, pinned
from remove_player_sites import ANDROID_SHA
from win_names import PE, find_locations
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256

SOURCE = "src/graphwar_play_screen_control.rs"
METHOD = "<graphwarrust::graphwar_play_screen_control::GraphwarPlayScreenControl>::process"
LEGACY = "_ZN12graphwarrust28graphwar_play_screen_control25GraphwarPlayScreenControl7process17h"
EXPECTED = [
    (353, 65),
    (354, 55),
    (363, 47),
    (364, 53),
    (365, 43),
    (527, 38),
    (530, 54),
    (535, 54),
    (544, 42),
]


def selected(table):
    return {
        pc: (line, col)
        for pc, (path, line, col) in table.items()
        if path == SOURCE and 353 <= line <= 544
    }


def linux_hits():
    ix = pinned(LocXrefs(str(LINUX), verbose=False), KNOWN_SHA256)
    require(ix.relocs[0x9BAC98] == 0x3C2530, "Linux GOT control")
    fdes = dict(ix.fde_ranges)
    slots = selected(ix.locs)
    hits = {}
    for slot in slots:
        ((entry, [(pc, form, op, _, offset)]),) = ix.func_hits_of_loc(slot).items()
        require(
            entry <= pc < entry + fdes[entry] and (form, op, offset) == ("R", "lea", 0),
            f"unexpected Linux reference to {slot:#x}",
        )
        require(entry == 0x3DCBB0, (entry, slot))
        hits.setdefault((entry, "process"), []).append(slot)
    return slots, hits


def legacy(rows):
    for sym, pc, size in rows:
        if sym.startswith(LEGACY):
            yield "process", pc, size


def other_images():
    elf = pinned(Elf(ANDROID), ANDROID_SHA)
    va, off, _ = elf.sec[".text"]
    android = {
        (pc, role): elf.data[off + pc - va : off + pc - va + size]
        for role, pc, size in legacy(elf.func_symbols())
    }
    yield "Android", True, selected(elf.locations()), android

    pe = pinned(PE(DEFAULT_DLL), ORIGINAL_SHA256)
    text, base = pe.sec(".text"), pe.image_base
    sizes = dict(pe.pdata_funcs())
    syms = (
        (n, base + off + text["vaddr"], 0)
        for n, off, sec, *_ in pe.symbols()
        if sec == text["idx"]
    )
    windows = {
        (pc, role): pe.read(pc, sizes[pc - base] - (pc - base)) for role, pc, _ in legacy(syms)
    }
    relocs = {slot for kind, slot in pe.relocs() if kind == 10}
    slots = selected(find_locations(pe, verbose=False))
    yield "Windows", False, {k: v for k, v in slots.items() if k in relocs}, windows

    for mach in images().values():
        pc = mach.one(METHOD)
        mac = {(pc, "process"): mach.span(pc)}
        slots = {}
        filename = SOURCE.encode()
        # In these SHA-pinned slices an aligned file pointer is a slice offset.
        for hit in re.finditer(re.escape(struct.pack("<Q", len(filename))), mach.data):
            slot = hit.start() - 8
            if slot < 0 or slot % 8 or slot + 24 > len(mach.data):
                continue
            ptr, n, line, col = struct.unpack_from("<QQII", mach.data, slot)
            if 353 <= line <= 544 and mach.data[ptr : ptr + n] == filename:
                slots[slot] = (line, col)
        yield f"macOS-{mach.arch}", mach.arch == "arm64", slots, mac


def inspect(label, slots, hits):
    require(len(hits) == 1, label)
    (pc, _), addresses = next(iter(hits.items()))
    pairs = sorted(slots[s] for s in addresses)
    print(label, hex(pc), pairs, sorted(map(hex, addresses)))
    require(pairs == EXPECTED and sorted(slots.values()) == EXPECTED, label)


def main():
    inspect("Linux", *linux_hits())
    for label, arm, slots, functions in other_images():
        dis = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
        dis.detail = True
        hits = {
            key: [pc for pc in references(dis.disasm(code, key[0]), arm) if pc in slots]
            for key, code in functions.items()
        }
        inspect(label, slots, hits)


if __name__ == "__main__":
    main()
