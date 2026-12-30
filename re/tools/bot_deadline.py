#!/usr/bin/env python3
"""Run the integer generation deadline after Instant::elapsed on three targets.

Only the compare and branch instructions execute. Start timing, register
loads and the connection to each search are static checks. The full worker
and generation schedules are exercised separately by bot_search_inputs.
"""

import argparse
from hashlib import sha256
import re
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from capstone.x86 import X86_REG_RIP, X86_OP_MEM, X86_OP_REG
from unicorn import (
    Uc,
    UC_ARCH_ARM64,
    UC_ARCH_X86,
    UC_MODE_ARM,
    UC_MODE_64,
    UC_HOOK_CODE,
)
from unicorn.arm64_const import UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_PC
from unicorn.x86_const import UC_X86_REG_RAX, UC_X86_REG_RDX, UC_X86_REG_RIP

from clock_layout import (
    Elf,
    PE,
    INPUTS,
    ORIG,
    label,
    linux_controls,
    raw_symbols,
    target,
    unique,
)

CASES = (
    (0, 0),
    (24, 999_999_999),
    (25, 0),
    (25, 1),
    (25, 999_999_999),
    (26, 0),
    (1 << 63, 0),
    ((1 << 64) - 1, 0),
)
MODES = {"19calculate_functions": "normal", "23calculate_functions_old": "single"}


def search_symbols(im):
    names = {}
    for address, raw in raw_symbols(im):
        role = label(raw)
        if role in ("now", "elapsed"):
            names[address] = role
        if (
            "graphwar_function_evolutionator" in raw
            and "GraphwarFunctionEvolutionator" in raw
        ):
            name = re.sub(r"17h[0-9a-f]{16}E$", "", raw)
            for suffix, mode in MODES.items():
                if name.endswith(suffix):
                    names[address] = mode
    return names


def timer_call(im, code, start, elapsed):
    edges = [j for j, i in enumerate(code) if target(i, im) == elapsed]
    if edges:
        [site] = edges
        assert start < site
        return site
    # Some Linux builds load the GOT slot into one register on both
    # incoming edges. Do not identify a register call from its opcode alone.
    assert isinstance(im, Elf)
    loads = []
    for j, i in enumerate(code):
        if i.mnemonic != "mov":
            continue
        dst, src = i.operands
        if (
            dst.type == X86_OP_REG
            and src.type == X86_OP_MEM
            and src.mem.base == X86_REG_RIP
            and im.deref(i.address + i.size + i.disp) == elapsed
        ):
            loads.append((j, dst.reg))
    (first, reg), (again, r) = loads
    assert reg == r and start < first < again
    [site] = [
        j
        for j in range(first + 1, again)
        if code[j].mnemonic == "call"
        and code[j].operands[0].type == X86_OP_REG
        and code[j].operands[0].reg == reg
        and code[j + 1].mnemonic == "cmp"
        and code[j + 1].op_str == "rax, 0x19"
    ]
    assert not any(reg in i.regs_access()[1] for i in code[first + 1 : site])
    assert any(
        i.mnemonic.startswith("j")
        and i.operands[0].imm in {x.address for x in code[first + 1 : site + 1]}
        for i in code[again + 1 : again + 16]
    )
    return site


def exits(after, arm):
    ins = [i for i in after[:12] if i.mnemonic not in ("movabs", "nop")]
    if arm:
        cmp1, neq, zero, over, cmp2, hi = ins[:6]
        assert [i.mnemonic for i in ins[:6]] == [
            "cmp",
            "b.ne",
            "cbz",
            "b",
            "cmp",
            "b.hi",
        ]
        assert zero.op_str.startswith("w1, ")
    else:
        cmp1, neq, test, zero, over, cmp2, hi = ins[:7]
        assert [i.mnemonic for i in ins[:7]] == [
            "cmp",
            "jne",
            "test",
            "je",
            "jmp",
            "cmp",
            "ja",
        ]
        assert test.op_str == "edx, edx"
    assert cmp1.op_str == cmp2.op_str == ("x0, #0x19" if arm else "rax, 0x19")
    assert neq.operands[0].imm == cmp2.address
    enter = hi.address + hi.size
    leave = hi.operands[0].imm
    assert (
        zero.operands[-1].imm == enter
        and over.operands[0].imm == leave
        and leave > enter
    )
    return enter, leave


def run_guards(raw, arm, origin, enter, leave):
    assert len(raw) == enter - origin and 0 < leave - origin < 0x10000
    if arm:
        vm = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        sec, ns, pc = UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_PC
    else:
        vm = Uc(UC_ARCH_X86, UC_MODE_64)
        sec, ns, pc = UC_X86_REG_RAX, UC_X86_REG_RDX, UC_X86_REG_RIP
    vm.mem_map(origin & ~4095, 0x12000)
    vm.mem_write(origin, raw)
    for address in (enter, leave):
        vm.hook_add(
            UC_HOOK_CODE, lambda u, *_: u.emu_stop(), begin=address, end=address
        )
    for s, n in CASES:
        vm.reg_write(sec, s)
        vm.reg_write(ns, n)
        expected = leave if (s, n) > (25, 0) else enter
        # Never run an instruction beyond the extracted comparison block.
        vm.emu_start(origin, 0, count=12)
        assert vm.reg_read(pc) == expected, (
            "deadline",
            hex(origin),
            s,
            n,
            hex(vm.reg_read(pc)),
            hex(expected),
        )


def inspect(key, path, pin=None):
    arm = key == "arm"
    pe = key == "win"
    im = PE(path) if pe else Elf(path)
    digest = sha256(im.data).hexdigest()
    if pin is not None:
        assert digest == pin
    if pe:
        assert im.machine == 0x8664
    else:
        assert struct.unpack_from("<H", im.data, 18)[0] == (183 if arm else 62)
    print(key, digest)
    base = im.image_base if pe else 0
    end = dict(im.pdata_funcs() if pe else im.fde_table())
    if key == "linux" and pin:
        linux_controls(im)
        names = ORIG | {0x51B440: "normal", 0x51D080: "single"}
    else:
        names = search_symbols(im)
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    now, elapsed = (unique(names, role) for role in ("now", "elapsed"))
    for mode in MODES.values():
        entry = unique(names, mode)
        code = list(md.disasm(im.read(base + entry, end[entry] - entry), entry))
        assert code[-1].address + code[-1].size == end[entry]
        [start] = [j for j, i in enumerate(code) if target(i, im) == now]
        site = timer_call(im, code, start, elapsed)
        enter, leave = exits(code[site + 1 :], arm)
        assert entry < enter < leave < end[entry]
        origin = code[site + 1].address
        raw = im.read(base + origin, enter - origin)
        run_guards(raw, arm, origin, enter, leave)
        # Move only the first equality comparison to 24 seconds.
        changed = bytearray(raw)
        if arm:
            assert changed[:4] == bytes.fromhex("1f6400f1")
            changed[1] ^= 4
        else:
            assert changed[:4] == bytes.fromhex("4883f819")
            changed[3] ^= 1
        try:
            run_guards(bytes(changed), arm, origin, enter, leave)
        except AssertionError as exc:
            assert exc.args[0][:4] == ("deadline", hex(origin), 24, 999_999_999)
        else:
            raise AssertionError("accepted altered deadline")
        print(
            f"  {mode}={entry:#x} now@{code[start].address:#x} elapsed@{code[site].address:#x} enter={enter:#x} leave={leave:#x}"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--candidate", nargs=2, action="append", metavar=("linux|arm|win", "PATH")
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    for row in INPUTS:
        inspect(*row)
    for key, path in args.candidate or ():
        if key not in ("linux", "arm", "win"):
            parser.error("unknown candidate target")
        inspect(key, path)
    print(f"PASS {len(CASES)} boundary inputs per search")
