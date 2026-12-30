#!/usr/bin/env python3
"""Compare the Android TickEvent key passed to both table operations.

Use two Rust 1.96 Android arm64 player builds. --previous borrows from the
event. --player copies the key. No code from the inspected images is run.
"""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import unpack

from android_entity_sites import REF, Static, eq, imm
from player_machine import player_elf_machines, rustc_196


def handler(m, owner):
    sig = f"::Graphwar{owner}Manager" + ("" if m.so == REF else ">")
    return m.body(sig + "::handle_tick_event")


def key(m, code, copied):
    start = min(code)
    reg = "x20" if copied else "x22"
    branch = start + 0x24
    eq(code[branch][0], "b.ne", "reject non-Tick")
    panic = imm(code[branch][1])
    eq(panic, start + len(code) * 4 - 60, "panic block")
    eq(code[panic + 20][0], "bl", "panic call")
    eq(m.names[imm(code[panic + 20][1])], "core::panicking::panic", "non-Tick")
    ops = [
        "add x29, sp, #0x20",
        "ldr x8, [x1]",
        f"mov {reg}, #-0x8000000000000000",
        f"cmp x8, {reg}",
        f"b.ne #{panic:#x}",
        "ldr w8, [x1, #8]" if copied else "mov x20, x1",
        "mov x19, x0",
        "add x0, x0, #0x40",
        "add x1, x29, #0x1c" if copied else "add x1, x1, #8",
    ]
    if copied:
        ops.append("str w8, [x29, #0x1c]")
    ops += [
        "bl",
        "mov x1, x0",
        "mov x8, sp",
        "add x0, x19, #0x20",
        "add x2, x29, #0x1c" if copied else "add x2, x20, #8",
        "bl",
    ]
    calls = []
    for i, expected in enumerate(ops, 5):
        pc = start + i * 4
        op, args = code[pc]
        if expected == "bl":
            eq(op, "bl", hex(pc))
            calls.append(imm(args))
        else:
            eq(op + " " + args, expected, hex(pc))
    # The two calls are shared with life, including the folded remove_entry.
    life = handler(m, "Life")
    eq(calls, [imm(s) for op, s in life.values() if op == "bl"][:2], "life calls")
    return calls


def inspect(path, previous=False):
    m = Static(path, path == REF)
    eq(rustc_196(path), True, "rustc 1.96.0")
    eq(m.data == path.read_bytes(), True, "ELF changed during inspection")
    code = handler(m, "Obstacle")
    start = min(code)
    hash_pc, remove = key(m, code, not previous)
    if path == REF:
        eq((start, hash_pc, remove), (0x425C20, 0x3EC7F0, 0x3C6620), "original")
    eq(
        "core::hash::BuildHasher" in m.names[hash_pc]
        and "hash_one" in m.names[hash_pc],
        True,
        "hash",
    )
    names = [name for a, n, name in m.text if a == remove and n == 284]
    eq(len(names), 3, "remove_entry aliases")
    eq(
        all("hashbrown::raw::RawTable" in s and "::remove_entry" in s for s in names),
        True,
        "remove",
    )
    if path != REF:
        eq(
            sum("Vec<(vector2d::Vector2D<f64>, f64)>" in s for s in names),
            1,
            "circle alias",
        )
    for pc, expected in [(hash_pc + 0x30, "w8, [x1]"), (remove + 8, "w12, [x2]")]:
        [(at, n, op, arg)] = m.cs.disasm_lite(m.rd(pc, 4), pc)
        eq((at, n, op, arg), (pc, 4, "ldr", expected), "callee key read")
    print(
        "borrow" if previous else "copy",
        m.digest,
        f"{start:#x} {len(code) * 4} bytes",
        f"hash {hash_pc:#x} remove {remove:#x}",
    )
    # Up to and including remove_entry. Clear only the three checked branch displacements.
    n = 20 if previous else 21
    words = list(unpack(f"<{n}I", m.rd(start, n * 4)))
    words[9] &= ~(0x7FFFF << 5)
    for i in (n - 6, n - 1):
        words[i] &= 0xFC000000
    return words, m.rd(remove, 284)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--player", type=Path, required=True)
    args = parser.parse_args()
    machines = player_elf_machines([args.previous, args.player])
    eq(set(machines.values()), {183}, "arm64 players")
    ref, removed = inspect(REF)
    old, old_removed = inspect(args.previous, True)
    new, new_removed = inspect(args.player)
    eq(new, ref, "normalized 84-byte prefix")
    eq(old[10] != ref[10], True, "borrow control")
    eq(removed == old_removed == new_removed, True, "remove_entry bytes")
    print(
        "PASS 84-byte copy prefix, 284-byte remove_entry", sha256(removed).hexdigest()
    )


if __name__ == "__main__":
    main()
