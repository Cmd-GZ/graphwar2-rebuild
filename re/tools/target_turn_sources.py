#!/usr/bin/env python3
"""Compare the source location records read by the two end-turn callbacks."""

import argparse
from hashlib import sha256
import struct
import subprocess

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM

from linux_oracle import REF_DIR, LinuxOracle, _require as check
from macos_symbols import images
from module_container_oracle import AndroidOracle
from windows_pe_check import ORIGINAL_SHA256

# PC of each Location argument. Includes a queue and tick control.
PINS = [
    (0x475E14, 0x4ABFF8, 191, 26),
    (0x475E21, 0x4AC004, 256, 26),
    (0x475E4A, 0x4AC020, 839, 109),
    (0x475E57, 0x4AC02C, 840, 26),
    (0x475E66, 0x4AC03C, 847, 113),
    (0x475E73, 0x4AC048, 848, 109),
    (0x475E82, 0x4AC058, 851, 45),
    (0x475DF0, 0x4ABFD8, 852, 33),
    (0x475E8B, 0x4AC064, 859, 49),
    (0x475E02, 0x4ABFE8, 860, 34),
    (0x475E2E, 0x4ABE50, 905, 105),
    (0x475E3B, 0x4AC010, 906, 41),
]


def source(m, addr):
    ptr, size, line, col = struct.unpack("<QQII", m.rd(addr, 24))
    path = b"src/graphwar_game_state_manager.rs"
    check(size == len(path) and m.rd(ptr, size) == path)
    return line, col


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.parse_args()
    linux, arm = LinuxOracle(), AndroidOracle()
    x = Cs(CS_ARCH_X86, CS_MODE_64)
    a = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    x.detail = a.detail = True
    for px, pa, line, col in PINS:
        [head] = x.disasm(linux.rd(px, 7), px)
        check(head.mnemonic == "lea" and head.op_str.startswith("rdi, [rip +"))
        left = px + head.size + head.disp
        page, offset = a.disasm(arm.rd(pa, 8), pa)
        check(page.mnemonic == "adrp" and page.op_str.startswith("x0, #"))
        check(offset.mnemonic == "add" and offset.op_str.startswith("x0, x0, #"))
        right = page.operands[1].imm + offset.operands[2].imm
        check(source(linux, left) == source(arm, right) == (line, col))
        print(f"{px:x}/{left:x} {pa:x}/{right:x} {line}:{col}")

    for role, path, pc in [
        ("Android", "steam/android-2.0.60/libgraphwarrust.so", 0x4ABC00),
        ("Windows", "windows/graphwarrust-2.0.60.dll", 0x18005AC20),
    ]:
        if role == "Windows":
            check(sha256((REF_DIR / path).read_bytes()).hexdigest() == ORIGINAL_SHA256)
        lines = subprocess.check_output(
            ["nm", "-C", "--defined-only", REF_DIR / path], text=True
        ).splitlines()
        methods = [s for s in lines if "::queue_end_turn_trigger::{{closure}}" in s]
        check(any(int(s.split()[0], 16) == pc for s in methods))
        check(not any("should_reset_targets" in entry for entry in lines))
        print(
            role,
            hex(pc),
            "should_reset_targets",
            sum("should_reset_targets" in s for s in lines),
        )
    originals = images()
    check(set(originals) == {"x86_64", "arm64"})
    for arch, image in originals.items():
        pcs = image.names[
            "<graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager>::queue_end_turn_trigger::{closure#0}"
        ]
        check(pcs == {0x17BBB0 if arch == "x86_64" else 0x82660})
        check(not any("should_reset_targets" in k for k in image.names))
        print(
            arch,
            hex(next(iter(pcs))),
            "should_reset_targets",
            sum("should_reset_targets" in k for k in image.names),
        )


if __name__ == "__main__":
    main()
