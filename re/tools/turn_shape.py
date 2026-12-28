#!/usr/bin/env python3
"""Compare is_on_turn with Linux 2.0.60. Never mask an unresolved call."""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import subprocess

from capstone import CS_ARCH_X86, CS_GRP_CALL, CS_GRP_JUMP, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

from linux_oracle import REF_DIR, _require as check
from loc_xrefs import Elf
from player_machine import player_elf_machines, rustc_196
from v2_task_d12_calls import LinuxElf

ORIGINAL = REF_DIR / "game/libgraphwarrust.so"
OWNER = "<gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager>::"
METHODS = ("is_on_turn", "get_current_turn_soldiers", "get_current_turn_players")
DIRECT = "1a5e716975504cdb8b9e25bcb16e0eef2188d8fd4f22797ff301652cd39ca80e"
GOT = "4d15d0c1961a5336416f8fd664c2f12cb0b720bbc694f08cd51742e989866f7e"


def symbols(path, sample):
    names = ["cf", "local::soldiers", "local::players"] if sample else [OWNER + m for m in METHODS]
    raw = subprocess.check_output(["nm", "-C", "-S", "--defined-only", path], text=True)
    spans = subprocess.check_output(["readelf", "-wF", path], text=True)
    fdes = [
        (int(a, 16), int(b, 16)) for a, b in re.findall(r"pc=([0-9a-f]+)\.\.([0-9a-f]+)", spans)
    ]
    names.append("__rustc::__rust_dealloc")
    rows = {name: [] for name in [*names, "gdext_rust_init"]}
    for line in raw.splitlines():
        parts = line.split(maxsplit=3)
        if len(parts) == 4 and parts[2] in {"t", "T"} and parts[3] in rows:
            rows[parts[3]].append((int(parts[0], 16), int(parts[1], 16)))
    check(len(rows["gdext_rust_init"]) == int(not sample), ("role", path))
    result = []
    for name in names:
        matches = rows[name]
        check(len(matches) == 1, ("symbol", name, matches))
        a, n = matches[0]
        check(n > 0 and fdes.count((a, a + n)) == 1, ("extent", name, a, n))
        if not result:
            check(n == 183, ("is_on_turn length", n))
        result.append(a)
    check(len(set(result)) == 4, "aliased targets")
    return result


def shape(read, rel, start, soldiers, players, release):
    body = bytearray(read(start, 183))
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    code = list(md.disasm(bytes(body), start))
    check(len(code) == 54 and sum(i.size for i in code) == len(body), "decode")
    calls, branches, other = [], [], []
    ends = []
    for i in code:
        off = i.address - start
        if i.group(CS_GRP_JUMP):
            check(i.operands[0].type == X86_OP_IMM, "computed jump")
            branches.append((off, i.mnemonic, i.operands[0].imm - start))
        if i.group(CS_GRP_CALL):
            op = i.operands[0]
            if op.type == X86_OP_IMM:
                check(i.bytes[:1] == b"\xe8" and (i.imm_offset, i.imm_size) == (1, 4), "rel32")
                slot, target = None, op.imm
            else:
                check(
                    op.type == X86_OP_MEM
                    and op.mem.base == X86_REG_RIP
                    and i.bytes[:2] == b"\xff\x15"
                    and (i.disp_offset, i.disp_size) == (2, 4),
                    "GOTPCREL",
                )
                slot = i.address + i.size + op.mem.disp
                target = rel.get(slot)
            calls.append((off, slot, target))
            ends.append(off + i.size)
        elif i.mnemonic != "nop":
            other.append(bytes(i.bytes))
    check(
        [(o, t) for o, _, t in calls]
        == [(0x14, soldiers), (0x4E, release), (0x5C, players), (0x9E, release)],
        ("targets", calls),
    )
    a, b, c, d = [s for _, s, _ in calls]
    check(b and b == d and bool(a) == bool(c), ("call routes", calls))
    # The split-codegen sample has two one-byte longer calls and shorter NOPs.
    # Pin both encodings including every branch displacement and NOP.
    for end in ends:
        body[end - 4 : end] = bytes(4)
    digest = sha256(body).hexdigest()
    check(digest == (GOT if a else DIRECT), ("bytes", digest))
    return (branches, other), digest, calls


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--sample", type=Path, action="append", default=[])
    parser.add_argument("--require-direct", action="store_true")
    args = parser.parse_args()
    check(
        set(player_elf_machines(args.player, args.sample).values()) == {62}, "expected x86-64 input"
    )
    original = LinuxElf(ORIGINAL)
    check(original.fde_of(0x462B50) == (0x462B50, 0x462C07), "reference extent")
    ref, digest, sites = shape(original.rd, original.rel, 0x462B50, 0x463460, 0x463340, 0x528070)
    check(digest == DIRECT and sites[1][1] == 0x9BA5A0, "reference route")
    print(
        "reference", digest, "branches", len(ref[0]), "non-call/non-NOP instructions", len(ref[1])
    )
    for path in args.sample + args.player:
        sample = path in args.sample
        check(rustc_196(path), ("producer", path))
        elf = Elf(path)
        start, *targets = symbols(path, sample)
        norm, digest, sites = shape(elf.read, elf.relative_relocs(), start, *targets)
        check(norm == ref, "branches or non-call instructions")
        direct = digest == DIRECT
        print(
            "sample" if sample else "player",
            path,
            hex(start),
            "direct" if direct else "GOT",
            digest,
        )
        print(" ".join(f"+{o:#x}" + (f"->{s:#x}" if s else "") + f"->{t:#x}" for o, s, t in sites))
        check(direct or not args.require_direct, "getter calls use the GOT")
    if not args.player:
        print("SKIP player: only local compiler samples supplied")


if __name__ == "__main__":
    main()
