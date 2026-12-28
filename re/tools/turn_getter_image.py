#!/usr/bin/env python3
"""Compare the linked Linux clock reader with the pinned 2.0.60 entry.

Mask only instruction operands with independently checked destinations.
This is not a comparison of the callees' bodies or a Rust type oracle.
"""

import argparse
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from struct import unpack
from subprocess import check_output

import capstone as cs
from linux_oracle import REF_DIR, SHA256, _require as check
from loc_xrefs import Elf
from player_machine import player_elf_machines

ENTRY = 0x462EC0
SPAN = 0x111
# Operand offsets, not the instruction addresses.
REFERENCE = {
    0x24: 0x9BA9C0,
    0x75: 0x9BA9C8,
    0x7D: 0x9BA9D0,
    0x9B: 0x1C1ABA,
    0xA2: 0x95A090,
    0xA9: 0x957A38,
    0xB9: 0x9BA678,
    0xC8: 0x9BA9D8,
    0xD9: 0x9BA9D0,
    0xFF: 0x47D4D0,
    0x107: 0x94B340,
    0x10D: 0x9BA5B8,
}
GOT = {
    0x24: (0x9C3988, "::panic_count::GLOBAL_PANIC_COUNT"),
    0x75: (0x8F5CC0, "::lock_contended"),
    0x7D: (0x907300, "::panic_count::is_zero_slow_path"),
    0xB9: (0x925430, "::result::unwrap_failed"),
    0xC8: (0x8F5DB0, "::wake"),
    0xD9: (0x907300, "::panic_count::is_zero_slow_path"),
    0x10D: (0x9254AB, "::panicking::panic_in_cleanup"),
}
MODULE = b"src/graphwar_turn_manager.rs"
MESSAGE = b"called `Result::unwrap()` on an `Err` value"


def operands(body, start):
    dis = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    dis.detail = True
    targets = {}
    cursor = start
    for op in dis.disasm(body, start):
        cursor = op.address + op.size
        rip = [
            a.mem.disp for a in op.operands if a.type == cs.CS_OP_MEM and a.mem.base == cs.x86.X86_REG_RIP
        ]
        if rip:
            check(len(rip) == 1 and op.disp_size == 4 and op.disp_offset + 4 == op.size, op.address)
            targets[cursor - start - 4] = cursor + rip[0]
        elif op.mnemonic == "call":
            check(op.operands[0].type == cs.CS_OP_IMM and op.imm_size == 4, op.address)
            targets[cursor - start - 4] = op.operands[0].imm
    check(cursor == start + SPAN and targets.keys() == REFERENCE.keys(), ("operands", targets))
    return targets


def destinations(elf, targets, names):
    rel = elf.relative_relocs()
    if names is None:
        check(targets == REFERENCE, "original displacements")
    for pos, (ref, suffix) in GOT.items():
        entry = rel[targets[pos]]
        if names is None:
            check(entry == ref, ("original GOT", pos))
        else:
            check(any(n.endswith(suffix) for n in names[entry]), ("player GOT", pos, names[entry]))
    check(targets[0x7D] == targets[0xD9], "different panic slots")
    check(elf.read(targets[0x9B], len(MESSAGE)) == MESSAGE, "unwrap message")
    table = targets[0xA2]
    drop = targets[0xFF]
    check(rel[table] == drop and (elf.u64(table + 8), elf.u64(table + 16)) == (16, 8), "drop vtable")
    loc = targets[0xA9]
    line, col = elf.u32(loc + 16), elf.u32(loc + 20)
    check(elf.u64(loc + 8) == len(MODULE) and elf.read(rel[loc], len(MODULE)) == MODULE, "location path")
    if names is None:
        check((line, col) == (406, 26), "original location")
    else:
        check(line and col, "empty player location")
        check(
            any(
                n.startswith(("core::ptr::drop_in_place", "core::ptr::drop_glue"))
                and "PoisonError" in n
                and "GraphwarTurnData" in n
                for n in names[drop]
            ),
            ("drop symbol", names[drop]),
        )
        plt = targets[0x107]
        jump, disp = unpack("<2si", elf.read(plt, 6))
        slots = [
            int(row[0], 16)
            for line in check_output(["readelf", "-Wr", elf.path], text=True).splitlines()
            if len(row := line.split()) >= 5
            and row[2] == "R_X86_64_JUMP_SLOT"
            and row[4].split("@")[0] == "_Unwind_Resume"
        ]
        check(jump == b"\xff\x25" and [plt + 6 + disp] == slots, "resume jump")
    return line, col


def compare(base, raw):
    ignore = {p + i for p in REFERENCE for i in range(4)}
    diff = {i for i, (a, b) in enumerate(zip(base, raw, strict=True)) if a != b}
    check(not diff - ignore, ("non-address differences", diff - ignore))
    return len(diff), len(base) - len(ignore)


def player(path, method, base, negative):
    elf = Elf(path)
    names = defaultdict(set)
    methods = []
    for row in check_output(["nm", "-SC", "--defined-only", path], text=True).splitlines():
        parts = row.split(maxsplit=3)
        if len(parts) != 4 or parts[2] not in ("t", "T", "b", "B", "d", "D", "r", "R"):
            continue
        addr, size, _, name = parts
        pc = int(addr, 16)
        names[pc].add(name)
        owner, _, method_name = name.rpartition("::")
        if owner.removeprefix("<").removesuffix(
            ">"
        ) == "gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager" and method_name in (
            "get_end_of_turn_tick",
            "deadline_words",
        ):
            methods.append((pc, int(size, 16), method_name))
    check(len(methods) == 1 and methods[0][1:] == (SPAN, method), ("reader", methods, method))
    pc = methods[0][0]
    body = elf.read(pc, SPAN)
    targets = operands(body, pc)
    where = destinations(elf, targets, names)
    diff, kept = compare(base, body)
    if negative:
        for title, action in [
            ("body", lambda: compare(base, bytes([body[0] ^ 1]) + body[1:])),
            ("lock/wake", lambda: destinations(elf, {**targets, 0x75: targets[0xC8]}, names)),
            ("message", lambda: destinations(elf, {**targets, 0x9B: targets[0x9B] + 1}, names)),
        ]:
            try:
                action()
            except AssertionError:
                continue
            raise AssertionError(f"accepted {title}")
    check(elf.data == path.read_bytes(), "library changed during inspection")
    print(
        sha256(elf.data).hexdigest(),
        method,
        hex(pc),
        "location",
        where,
        "diff",
        diff,
        "retained",
        kept,
        "negative",
        3 if negative else "not requested",
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", required=True, action="store_true")
    cli.add_argument("--player", type=Path, action="append", required=True)
    cli.add_argument("--previous", type=Path, action="append", default=[])
    cli.add_argument("--negative", action="store_true")
    args = cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    machines = player_elf_machines(args.player, args.previous)
    check(set(machines.values()) == {62}, "expected x86-64 Linux")
    elf = Elf(REF_DIR / "game/libgraphwarrust.so")
    check(sha256(elf.data).hexdigest() == SHA256, "wrong original")
    base = elf.read(ENTRY, SPAN)
    print("original", hex(ENTRY), SPAN, destinations(elf, operands(base, ENTRY), None))
    for group, method in [(args.player, "get_end_of_turn_tick"), (args.previous, "deadline_words")]:
        for path in group:
            player(path, method, base, args.negative)


if __name__ == "__main__":
    main()
