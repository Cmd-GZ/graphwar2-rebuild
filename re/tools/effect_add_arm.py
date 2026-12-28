#!/usr/bin/env python3
"""Check the Android add_effect entry with independently resolved PC-relative operands.

Use the Rust 1.96 ARM64 diagnostic built with -Clto=off on the player crate.
--tick-first is the control with the two state fields declared in the other order.
This compares one function, not its callees or a unique Rust declaration.
"""

import argparse
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from struct import unpack
from subprocess import check_output
from unittest import TestCase

from crossarch_emu import A64
from linux_oracle import _require as check
from module_container_oracle import AndroidOracle
from player_machine import player_elf_machines, rustc_196

MODULE = b"src/graphwar_effect_manager.rs"
SPAN = 192
CALLS = {
    0x44: (0x461DA8, "hashbrown::map::HashMap<K,V,S,A>::insert"),
    0x7C: (0x3D7A40, "{}::graphwar_event_queue::GraphwarEventQueue::add_event"),
    0xAC: (0x836C70, "core::cell::panic_already_borrowed"),
    0xBC: (0x840BF4, "_Unwind_Resume"),
}
ADDRESS = {*CALLS, 0xA4, 0xA8}


def symbols(image, crate):
    names = defaultdict(set)
    entries = []
    method = crate + "::graphwar_effect_manager::GraphwarEffectManager::add_effect"
    for line in check_output(["nm", "-SC", "--defined-only", image.so], text=True).splitlines():
        row = line.split(maxsplit=3)
        if len(row) != 4 or row[2] not in ("t", "T"):
            continue
        pc = int(row[0], 16)
        names[pc].add(row[3])
        if row[3] == method:
            entries.append((pc, int(row[1], 16)))
    check(len(entries) == 1 and entries[0][1] == SPAN, ("add_effect entry", entries))
    check(image.data == Path(image.so).read_bytes(), "image changed during inspection")
    return entries[0][0], names


def signed(value, bits):
    return value - (1 << bits) if value >> (bits - 1) else value


def resolve(image, crate, names, pc, words):
    original = crate == "graphwarrust"
    calls = []
    for off, (ref, method) in CALLS.items():
        bl = words[off]
        check(bl >> 26 == 0b100101, ("expected BL", hex(off)))
        target = pc + off + 4 * signed(bl & 0x3FFFFFF, 26)
        check(method.format(crate) in names.get(target, ()), ("callee", hex(off), hex(target)))
        check(not original or target == ref, ("reference target", hex(target)))
        calls.append(hex(target))

    # ADRP x0, page; ADD x0, x0, #lo12. No shifted immediate or register changes.
    page, add = words[0xA4], words[0xA8]
    check(page & 0x9F00001F == 0x90000000 and add & 0xFFC003FF == 0x91000000, "Location pair")
    pages = signed(((page >> 5) & 0x7FFFF) * 4 + ((page >> 29) & 3), 21)
    loc = ((pc + 0xA4) & ~4095) + 4096 * pages + ((add >> 10) & 4095)
    address, length, line, column = unpack("<QQII", image.rd(loc, 24))
    check(length == len(MODULE) and image.rd(address, length) == MODULE, "Location path")
    check(line and column, "empty source coordinates")
    if original:
        check((pc, loc, line, column) == (0x40BB20, 0x852F78, 87, 26), "reference entry")
    return calls, f"{line}:{column}"


def inspect(image, base=None, *, tick_first=False, negative=False):
    crate = "graphwarrust" if base is None else "gw2_rebuild"
    pc, names = symbols(image, crate)
    words = dict(zip(range(0, SPAN, 4), unpack("<48I", image.rd(pc, SPAN)), strict=True))
    if base is None:
        # LDP d8,d9,[x2], STRB w3,[sp,#44], STR w4,[sp,#40].
        check([words[k] for k in (0x18, 0x38, 0x40)] == [0x6D402448, 0x3900B3E3, 0xB9002BE4],
              "coordinate and state anchors")
    want = dict(base if base is not None else words)
    if tick_first:
        want[0x38], want[0x40] = want[0x40], want[0x38]

    def verify(sample):
        diff = {i for i in want if i not in ADDRESS and want[i] != sample[i]}
        check(not diff, ("instruction differences", sorted(map(hex, diff))))
        return resolve(image, crate, names, pc, sample)

    targets, location = verify(words)
    if negative:
        for offset in words:
            with TestCase().assertRaises(AssertionError, msg=hex(offset)):
                verify({**words, offset: words[offset] ^ 1})
    role = "original" if base is None else "tick-first" if tick_first else "player"
    print(sha256(image.data).hexdigest(), role, hex(pc), location, *targets,
          "non-address words", len(words) - len(ADDRESS), "rejected", len(words) if negative else 0)
    return words


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--negative", action="store_true")
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--tick-first", type=Path, action="append", default=[])
    args = p.parse_args()
    machines = player_elf_machines(args.player, args.tick_first)
    if any(arch != 183 or not rustc_196(path) for path, arch in machines.items()):
        p.error("expected a Rust 1.96.0 ARM64 player")
    if not args.player:
        if args.tick_first:
            p.error("--tick-first requires a matching --player comparison")
        print("Reference only. No player comparison.")
    ref = inspect(AndroidOracle(), negative=args.negative)
    for path in machines:
        inspect(A64(path), ref, tick_first=path in args.tick_first, negative=args.negative)


if __name__ == "__main__":
    main()
