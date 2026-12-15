"""Run leaf calls of the supplied Mach-O slices with isolated memory."""
import struct

from unicorn import Uc, UC_ARCH_ARM64, UC_ARCH_X86, UC_MODE_ARM, UC_MODE_64, UcError
from unicorn import arm64_const as arm, x86_const as x86

HEAP, STACK, END = 0x1000000, 0x13f0000, 0x13ff000


class MachMachine:
    def __init__(self, image):
        self.arm = image.arch == "arm64"
        self.image = image
        self.free = HEAP
        assert len(image.data) < HEAP
        uc = self.uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM) if self.arm else Uc(UC_ARCH_X86, UC_MODE_64)
        uc.mem_map(0, (len(image.data) + 4095) & ~4095)
        uc.mem_write(0, image.data)
        uc.mem_map(HEAP, END + 4096 - HEAP)
        if self.arm:
            self.pc, self.sp = arm.UC_ARM64_REG_PC, arm.UC_ARM64_REG_SP
            self.args = [arm.UC_ARM64_REG_X0 + i for i in range(8)]
            self.result = self.args[0]
        else:
            self.pc, self.sp = x86.UC_X86_REG_RIP, x86.UC_X86_REG_RSP
            self.args = [x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX,
                         x86.UC_X86_REG_RCX, x86.UC_X86_REG_R8, x86.UC_X86_REG_R9]
            self.result = x86.UC_X86_REG_RAX

    def alloc(self, n):
        ptr = self.free
        self.free += (n + 15) & ~15
        assert self.free <= STACK - 0x10000
        return ptr

    def rd(self, p, n):
        return bytes(self.uc.mem_read(p, n))

    def wr(self, p, data):
        self.uc.mem_write(p, data)

    def rq(self, p):
        return struct.unpack("<Q", self.rd(p, 8))[0]

    def wq(self, p, v):
        self.wr(p, struct.pack("<Q", v))

    def invoke(self, addr, *args):
        uc = self.uc
        assert len(args) <= len(self.args) and addr in self.image.starts
        for r, v in zip(self.args, args):
            uc.reg_write(r, v)
        if self.arm:
            uc.reg_write(self.sp, STACK)
            uc.reg_write(arm.UC_ARM64_REG_LR, END)
        else:
            self.wq(STACK - 8, END)
            uc.reg_write(self.sp, STACK - 8)
        try:
            uc.emu_start(addr, END, count=1_000_000)
        except UcError as e:
            raise ValueError(f"{self.image.arch} {addr:#x} stopped at {uc.reg_read(self.pc):#x}") from e
        assert uc.reg_read(self.pc) == END and uc.reg_read(self.sp) == STACK
        return uc.reg_read(self.result)
