#!/usr/bin/env python3
"""Verify that a pair of player button methods differ only in target locations.

This experiment is pinned to 64-bit Linux (v0) / Android and to a client
source file whose start request moves from line 52 to 35.
"""

from pathlib import Path
from argparse import ArgumentParser
import subprocess
import struct
import hashlib
from collections import Counter
from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from capstone.x86_const import X86_REG_RIP
from command_path import sites, ArmRoom, LinuxRoom, check, player_elf_machines


def code(arm, path, line):
    g = (ArmRoom if arm else LinuxRoom)(path)
    entry, clone, fire, _upd, add, free, panic = sites(g, arm, path)
    raw = subprocess.check_output(["nm", "-nSC", "--defined-only", path], text=True)
    named = [
        (int(r[0], 16), int(r[1], 16), r[3])
        for row in raw.splitlines()
        if len(r := row.split(None, 3)) == 4 and r[2] in ("t", "T")
    ]
    [n] = [
        size
        for pc, size, name in named
        if pc == entry and name.endswith("::button_pressed")
    ]
    check(n == (316 if arm else 283), ("entry size", n))
    if arm:
        [resume] = [pc for pc, _, name in named if name == "_Unwind_Resume"]
    else:
        cmd = [
            "objdump",
            "-d",
            "--no-show-raw-insn",
            f"--start-address={entry}",
            f"--stop-address={entry + n}",
            path,
        ]
        [resume] = {
            int(row.split()[2], 16)
            for row in subprocess.check_output(cmd, text=True).splitlines()
            if "<_Unwind_Resume@plt>" in row
        }
    fn = {
        clone: "clone",
        fire: "fire",
        add: "add",
        free: "drop",
        panic: "panic",
        resume: "resume",
    }
    check(len(fn) == 6, "duplicate targets")
    cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    instructions = list(cs.disasm(g.rd(entry, n), entry))
    check(sum(x.size for x in instructions) == n, "complete decode")

    def location(p):
        ptr, size, row, col = struct.unpack("<QQII", g.rd(p, 24))
        check(
            (size, row, col) == (27, line, 26)
            and g.rd(ptr, size) == b"src/graphwar_game_client.rs",
            ("extra panic site", hex(p), size, row, col),
        )

    out = []
    calls = []
    page = None
    seen = 0
    for ins in instructions:
        b = bytes(ins.bytes)
        op = ins.mnemonic
        if arm and op == "bl":
            target = ins.operands[0].imm
        elif arm and op == "adrp":
            check(
                ins.reg_name(ins.operands[0].reg) == "x0" and page is None, "site adrp"
            )
            page = ins.operands[1].imm
            out.append("adrp x0, location")
            continue
        elif arm and page is not None:
            check(op == "add" and ins.op_str.startswith("x0, x0, #"), "site add")
            location(page + ins.operands[2].imm)
            seen += 1
            page = None
            out.append("add x0, x0, location")
            continue
        elif not arm and op == "call":
            if b.startswith(b"\xff\x15"):
                check(ins.operands[0].mem.base == X86_REG_RIP, "indirect call")
                target = g.rq(ins.address + ins.size + ins.disp)
            else:
                check(b.startswith(b"\xe8"), "direct call")
                target = ins.operands[0].imm
        elif not arm and op == "lea" and ins.operands[1].mem.base == X86_REG_RIP:
            check(b.startswith(b"\x48\x8d\x3d"), "panic LEA")
            location(ins.address + ins.size + ins.disp)
            seen += 1
            out.append("lea rdi, location")
            continue
        else:
            out.append(b.hex())
            continue
        calls.append(fn[target])
        out.append(("bl" if arm else b[:-4].hex()) + " " + fn[target])
    check(seen == 1 and page is None, "location count")
    check(
        Counter(calls) == dict(clone=1, fire=1, add=1, drop=2, panic=1, resume=2),
        ("calls", calls),
    )
    print(
        path.name,
        len(instructions),
        calls,
        hashlib.sha256("\n".join(out).encode()).hexdigest(),
    )
    return out


if __name__ == "__main__":
    ap = ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--pair", action="append", nargs=2, type=Path, required=True)
    args = ap.parse_args()
    if not __debug__:
        ap.error("run with oracle assertions enabled")
    platforms = player_elf_machines(*args.pair)
    for old, new in args.pair:
        check(platforms[old] == platforms[new], "same ISA")
        a = platforms[old] == 183
        check(code(a, old, 52) == code(a, new, 35), ("changed command shape", old, new))
