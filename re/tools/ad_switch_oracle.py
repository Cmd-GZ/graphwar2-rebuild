#!/usr/bin/env python3
"""Run the Linux, Windows, Mac and Android 2.0.60 ad getter success paths.

Follow are_ads_enabled from the method literal and wrapper call to the typed
dispatch. Only GdCell borrow/release are stubs. Do not initialize an SDK.
"""
import struct

import capstone as cs
from unicorn import Uc, UC_ARCH_ARM64, UC_ARCH_X86, UC_MODE_ARM, UC_MODE_64, UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from macos_symbols import images
from module_container_oracle import AndroidOracle
from windows_pe_check import load_dll, DEFAULT_DLL

OUT = ROOT / 'fixtures/ad_switch_truth.jsonl'
# Windows RVAs, Mac unslid VAs in each dylib, Linux and Android ELF VAs.
# name reference, call, body, borrow, release, store, ID literal
SITES = {
    'linux': (0x4f02e7, 0x4f0327, 0x422ab0, 0x422ad4, 0x422b15, 0x422b26, 0x1c43ff),
    'windows': (0x33abb, 0x33afd, 0xa54a0, 0xa54c7, 0xa5517, 0xa552a, 0x14c95a8),
    'mac-x86_64': (0x9e1ef, 0x9e226, 0xf2520, 0xf2547, 0xf2590, 0xf259f, 0x5fe6f7),
    'mac-arm64': (0xc5894, 0xc58c8, 0x3b1dc, 0x3b20c, 0x3b230, 0x3b244, 0x52fb08),
    'android': (0x4492ec, 0x449328, 0x377cf4, 0x377d2c, 0x377d70, 0x377d88, 0x19dd6c),
}


def result(platform, read, owned):
    name, call, entry, borrow, release, store, unit = SITES[platform]
    a64 = platform in ('mac-arm64', 'android')
    if a64:
        md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        arg, out, sp = arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X8, arm.UC_ARM64_REG_SP
    else:
        md = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        cpu = Uc(UC_ARCH_X86, UC_MODE_64)
        arg, out, sp = x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSP
        if platform == 'windows':
            arg, out = x86.UC_X86_REG_RDX, x86.UC_X86_REG_RCX
    md.detail = True

    def at(pc):
        return next(md.disasm(read(pc, 16), pc))

    first = at(name)
    if a64:
        add = at(name+4)
        assert first.mnemonic == 'adrp' and add.mnemonic == 'add'
        assert first.operands[0].reg == add.operands[1].reg
        literal = first.operands[1].imm + add.operands[2].imm
    else:
        assert first.mnemonic == 'lea' and first.operands[1].mem.base == x86.UC_X86_REG_RIP
        literal = name + first.size + first.disp
    assert read(literal, 15) == b'are_ads_enabled'
    assert at(call).mnemonic in ('call', 'bl') and at(call).operands[0].imm == entry
    assert at(store).mnemonic in ('mov', 'strb')
    end = store + at(store).size
    base = entry & ~4095
    cpu.mem_map(base, 0x2000)
    cpu.mem_write(entry, read(entry, end-entry))
    cpu.mem_map(0x4000000, 0x20000)
    cpu.reg_write(sp, 0x401f000 if a64 else 0x401eff8)
    cpu.reg_write(arg, 0x4000000)
    # ptrcall captures the object and output buffer indirectly.
    for p, q in [(0, 0x4000100), (24, 0x4000200), (0x100, 0x4000300),
                 (0x200, 0x4000400), (0x300, 0x4000500), (0x518, 7)]:
        cpu.mem_write(0x4000000+p, struct.pack('<Q', q))
    cpu.mem_write(0x4000618, bytes([owned]))
    cpu.mem_write(0x4000400, b'\xaa\xbb')
    calls = []

    def boundary(u, pc, size, _):
        dst = u.reg_read(out)
        calls.append(pc)
        if pc == borrow:
            u.mem_write(dst, struct.pack('<QQQ', 0x4000500, 0x4000600, 7))
        else:
            u.mem_write(dst, struct.pack('<q', -1 if platform.startswith('mac') else 3))
        u.reg_write(arm.UC_ARM64_REG_PC if a64 else x86.UC_X86_REG_RIP, pc+size)

    for pc in (borrow, release):
        assert at(pc).mnemonic in ('bl', 'call')
        cpu.hook_add(UC_HOOK_CODE, boundary, begin=pc, end=pc)
    cpu.emu_start(entry, end, count=128)
    assert calls == [borrow, release]
    bit, guard = cpu.mem_read(0x4000400, 2)
    assert guard == 0xbb and bit in (0, 1), (platform, bit)
    return dict(platform=platform, entry=hex(entry), owned=owned,
                enabled=bool(bit), unit_literal=read(unit, 38).decode())


def rows():
    windows = load_dll(DEFAULT_DLL)
    readers = {'linux': LinuxOracle().rd, 'windows': windows.read, 'android': AndroidOracle().rd}
    for arch, image in images().items():
        readers['mac-' + arch] = lambda addr, n, data=image.data: data[addr:addr+n]
    for name in SITES:
        for owned in (False, True):
            yield result(name, readers[name], owned)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(rows()), write)
