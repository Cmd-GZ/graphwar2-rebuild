#!/usr/bin/env python3
"""Identify the original Instant operators using a pinned Linux libstd and Windows COFF."""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import subprocess

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

from linux_oracle import _require as check
from replay_clock_disasm import Elf, find_so
from windows_machine import WindowsMachine

STD = "8b1c99f3659278b7ba6af3359819d869a05c897ae07e5b621e2b6df2b0306001"
LINUX = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
NOW = "<std::time::Instant>::now"
SUB = "<std::time::Instant as core::ops::arith::Sub>::sub"
BASE = "<std::time::Instant as core::ops::arith::Sub<core::time::Duration>>::sub"
ADD = "<std::time::Instant as core::ops::arith::AddAssign<core::time::Duration>>::add_assign"


def normalized(image, entry):
    start, end = image.func_of(entry)
    check(start == entry)
    blob = bytearray(image.read(start, end - start))
    offsets = []
    cursor = start
    for ins in image.dis(start, end - start):
        check(ins.address == cursor)
        cursor += ins.size
        for arg in ins.operands:
            if arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP:
                check(ins.disp_size == 4)
                off = ins.disp_offset
            elif ins.mnemonic == "call" and arg.type == X86_OP_IMM:
                check(ins.imm_size == 4)
                off = ins.imm_offset
            else:
                continue
            offset = ins.address - start + off
            blob[offset : offset + 4] = bytes(4)
            offsets.append(offset)
    check(cursor == end)
    return bytes(blob), offsets


def linux(lib):
    ref, std = Elf(find_so()), Elf(lib)
    check(
        sha256(std.data).hexdigest() == STD,
        "expected x86_64-unknown-linux-gnu libstd 1.96.0",
    )
    check(sha256(ref.data).hexdigest() == LINUX, "expected Linux 2.0.60")
    names = subprocess.check_output(["nm", "-CD", "--defined-only", lib], text=True)
    for name, slot, entry, calls in (
        (SUB, 0x9BAF28, 0x90CDD0, (0x3D6100, 0x51947F, 0x51955F)),
        (BASE, 0x9BAF40, 0x90C740, (0x3D6694,)),
        (ADD, 0x9BAF30, 0x90C180, (0x3D6110,)),
    ):
        check(ref.deref(slot) == entry)
        for pc in calls:
            ins = next(ref.dis(pc, 6))
            check(
                ins.mnemonic == "call"
                and ins.size == 6
                and pc + ins.size + ins.disp == slot
            )
        [address] = [
            int(words[0], 16)
            for row in names.splitlines()
            if len(words := row.split(maxsplit=2)) == 3 and words[2] == name
        ]
        data, offsets = normalized(ref, entry)
        check((data, offsets) == normalized(std, address), name)
        print("Linux", hex(entry), name, len(data), "bytes, relative fields", offsets)


def windows():
    vm = WindowsMachine()
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    base = vm.pe.image_base
    for name, rva, calls in (
        (
            "toggle_pause",
            0x134110,
            ((0x134125, NOW), (0x134130, NOW), (0x13413E, SUB), (0x13414C, ADD)),
        ),
        ("sync_to_now", 0x1340D0, ((0x1340D8, NOW), (0x1340E8, BASE), (0x1340FC, NOW))),
        ("get_time_to_tick", 0x134170, ((0x13419F, SUB),)),
        ("get_fractional_tick", 0x134260, ((0x13428F, SUB),)),
    ):
        entry = vm.method(("graphwar_tick_handler", "GraphwarTickHandler"), name, rva)
        code = {i.address - base: i for i in cs.disasm(vm.rd(entry, 0x140), entry)}
        for site, expected in calls:
            ins = code[site]
            check(ins.mnemonic == "call" and ins.operands[0].type == X86_OP_IMM)
            target = ins.operands[0].imm
            [raw] = vm.text[target]
            full = subprocess.check_output(
                ["c++filt", "-s", "rust", raw], text=True
            ).strip()
            check(
                re.sub(r"(?<=\w)\[[0-9a-f]{1,16}\](?=::)", "", full) == expected, full
            )
            print("Windows", name, hex(site), hex(target - base), expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--libstd", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("the object readers require Python assertions")
    linux(args.libstd)
    windows()


if __name__ == "__main__":
    main()
