#!/usr/bin/env python3
"""Exercise the Mach-O computer worker up to the selected search call.

The inputs are non-interchangeable sentinels. Capture and skip the constructor,
then stop at the actual callee PC. This checks branch choice and argument flow
only. Linux search, send and drop behavior lives in worker_delivery_oracle.py.
"""
import argparse
from itertools import product
import struct

from unicorn import Uc, UC_ARCH_ARM64, UC_ARCH_X86, UC_MODE_ARM, UC_MODE_64, UC_HOOK_CODE
from unicorn import arm64_const as a, x86_const as x

from macos_history import TARGET, load
from macos_symbols import images

WORKER = '<graphwarrust::graphwar_computer_player_manager::GraphwarComputerPlayerManager>::computer_function_thread'
AI = '<graphwarrust::graphwar_function_evolutionator::GraphwarFunctionEvolutionator>::'
BASE, STACK = 0x1000000, 0x1010000
MASK_AND_HANDLES = [BASE + i * 0x100 for i in range(1, 7)]
PREVIOUS = struct.pack('<3Q', 6, BASE + 0x700, 3)
TURN = [7, 101]
GENERATIONS, ELITE, PER, LIMIT = 26, 40, 5, 15


class Worker:
    def __init__(self, mach):
        self.arm = mach.arch == 'arm64'
        self.worker = mach.one(WORKER)
        self.search = [mach.one(AI + name) for name in ('calculate_functions', 'calculate_functions_old')]
        uc = self.uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM) if self.arm else Uc(UC_ARCH_X86, UC_MODE_64)
        uc.mem_map(0, (len(mach.data) + 4095) & ~4095)
        uc.mem_write(0, mach.data)
        uc.mem_map(BASE, 0x20000)
        uc.mem_write(BASE, PREVIOUS)
        if self.arm:
            self.regs = [a.UC_ARM64_REG_X0 + i for i in range(8)]
            self.pc, self.sp = a.UC_ARM64_REG_PC, a.UC_ARM64_REG_SP
        else:
            self.regs = [x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX,
                         x.UC_X86_REG_RCX, x.UC_X86_REG_R8, x.UC_X86_REG_R9]
            self.pc, self.sp = x.UC_X86_REG_RIP, x.UC_X86_REG_RSP
        new = mach.one(AI + 'new')
        uc.hook_add(UC_HOOK_CODE, self.constructor, begin=new, end=new)
        for entry in self.search:
            uc.hook_add(UC_HOOK_CODE, self.selected, begin=entry, end=entry)

    def arguments(self, count):
        values = list(map(self.uc.reg_read, self.regs))
        if self.arm:
            out = self.uc.reg_read(a.UC_ARM64_REG_X8)
        else:
            out = values.pop(0)
        pos = self.uc.reg_read(self.sp) + (0 if self.arm else 8)
        while len(values) < count:
            values.append(struct.unpack('<Q', self.uc.mem_read(pos, 8))[0])
            pos += 8
        return out, values[:count]

    def constructor(self, uc, _addr, _size, _data):
        self.ai, values = self.arguments(9)
        assert not self.steps
        self.steps.append('new')
        assert values[:6] == MASK_AND_HANDLES
        assert [values[6] & 255, values[7] & 0xffffffff, values[8] & 255] == [
            self.mode, LIMIT, self.through]
        if self.arm:
            uc.reg_write(self.pc, uc.reg_read(a.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(self.sp)
            uc.reg_write(self.pc, struct.unpack('<Q', uc.mem_read(sp, 8))[0])
            uc.reg_write(self.sp, sp + 8)

    def selected(self, uc, addr, _size, _data):
        assert self.steps == ['new'] and addr == self.search[self.mode]
        want = TURN + [GENERATIONS, ELITE] + ([] if self.mode else [PER])
        out, values = self.arguments(len(want) + 2)
        assert out != self.ai and values[0] == self.ai
        assert [v & 0xffffffff for v in values[1:-1]] == want
        assert bytes(uc.mem_read(values[-1], 24)) == PREVIOUS
        self.steps.append('search')
        uc.emu_stop()

    def run(self, mode, through):
        self.mode, self.through, self.steps = mode, through, []
        # Darwin arm64 packs adjacent stack u8 arguments into consecutive bytes.
        tail = [mode | (through << 8), BASE] if self.arm else [mode, through, BASE]
        args = [0x44, 0x55, *TURN, GENERATIONS, ELITE, PER, LIMIT, *MASK_AND_HANDLES, *tail]
        for reg, value in zip(self.regs, args):
            self.uc.reg_write(reg, value)
        self.uc.reg_write(self.sp, STACK if self.arm else STACK - 8)
        for i, value in enumerate(args[len(self.regs):]):
            self.uc.mem_write(STACK + 8 * i, struct.pack('<Q', value))
        self.uc.emu_start(self.worker, 0, count=200)
        assert self.steps == ['new', 'search']


def main():
    if not __debug__:
        raise RuntimeError('requires assertions')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', action='store_true')
    args = parser.parse_args()
    versions = load()[0] if args.history else {TARGET: images()}
    for version, slices in versions.items():
        for arch, mach in slices.items():
            worker = Worker(mach)
            for mode, through in product((0, 1), repeat=2):
                worker.run(mode, through)
            print(f'{version} {arch} {worker.worker:#x}: both modes x both obstacle flags')


if __name__ == '__main__':
    main()
