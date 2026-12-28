"""Run leaf calls of the supplied Mach-O slices with isolated memory."""
import re
import struct
import subprocess

from unicorn import Uc, UC_ARCH_ARM64, UC_ARCH_X86, UC_MODE_ARM, UC_MODE_64, UC_HOOK_CODE, UcError
from unicorn import arm64_const as arm, x86_const as x86

HEAP, STACK, END = 0x1000000, 0x13f0000, 0x13ff000


def load_segments(uc, data):
    """Map the preferred VA ranges. The tail of each mapping is zero-filled."""
    assert struct.unpack_from('<I', data)[0] == 0xfeedfacf
    count, total = struct.unpack_from('<II', data, 16)
    pos, end = 32, 0
    for _ in range(count):
        cmd, width = struct.unpack_from('<II', data, pos)
        if cmd == 0x19:  # LC_SEGMENT_64
            va, size, offset, length = struct.unpack_from('<4Q', data, pos + 24)
            assert va % 4096 == 0 and size % 4096 == 0 and size >= length
            assert end <= va and va + size <= HEAP and offset + length <= len(data)
            uc.mem_map(va, size)
            uc.mem_write(va, data[offset:offset + length])
            end = va + size
        pos += width
    assert pos == 32 + total and end


class MachMachine:
    def __init__(self, image, *, lse=False):
        self.arm = image.arch == "arm64"
        self.image = image
        self.send_packet = None
        self.free = HEAP
        assert len(image.data) < HEAP
        uc = self.uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM) if self.arm else Uc(UC_ARCH_X86, UC_MODE_64)
        if self.arm and lse:
            uc.ctl_set_cpu_model(arm.UC_CPU_ARM64_MAX)
        load_segments(uc, image.data)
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

    def invoke(self, addr, *args, max_steps=1_000_000):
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
            uc.emu_start(addr, END, count=max_steps)
        except UcError as e:
            raise ValueError(f"{self.image.arch} {addr:#x} stopped at {uc.reg_read(self.pc):#x}") from e
        assert uc.reg_read(self.pc) == END and uc.reg_read(self.sp) == STACK
        return uc.reg_read(self.result)


def mac_imports(e, *, random_bytes=None, mutexes=None, unary_math=None, process_args=None):
    """Resolve memory stubs. Process arguments, TLS, mutexes and unary math are opt-in."""
    stubs = subprocess.check_output(['llvm-objdump', '--macho', '--indirect-symbols', '-'],
                                    input=e.image.data).decode()
    stubs = stubs.split('(__TEXT,__stubs)')[1].split('Indirect symbols')[0]
    allocated = {}
    attrs = set()

    def alloc(n):
        assert 0 < n <= STACK - HEAP
        ptr = e.alloc(n)
        allocated[ptr] = n
        return ptr

    def library(uc, addr, size, symbol):
        a, b, c = [uc.reg_read(r) for r in e.args[:3]]
        result = 0
        if process_args is not None and symbol == '__NSGetArgc':
            result = process_args[0]
        elif process_args is not None and symbol == '__NSGetArgv':
            result = process_args[1]
        elif symbol == '_send' and e.send_packet is not None:
            result = e.send_packet(a, b, c, uc.reg_read(e.args[3]))
        elif process_args is not None and symbol == '_strlen':
            while result < 1024 and e.rd(a + result, 1) != b'\0':
                result += 1
            if result == 1024:
                raise ValueError('unterminated or oversized argument')
        elif unary_math is not None and symbol in unary_math:
            fp = arm.UC_ARM64_REG_D0 if e.arm else x86.UC_X86_REG_XMM0
            arg = struct.unpack('<d', struct.pack('<Q', uc.reg_read(fp) & ((1 << 64) - 1)))[0]
            uc.reg_write(fp, struct.unpack('<Q', struct.pack('<d', unary_math[symbol](arg)))[0])
        elif mutexes is not None and symbol.startswith('_pthread_mutex'):
            # Single simulated thread. No contention, recursive entry or unlocking
            # a free mutex is allowed. Preserve Darwin's lazy allocation path.
            if symbol == '_pthread_mutexattr_init':
                assert a not in attrs
                attrs.add(a)
            elif symbol == '_pthread_mutexattr_settype':
                assert a in attrs and b == 0
            elif symbol == '_pthread_mutex_init':
                assert b in attrs and a not in mutexes and a in allocated
                mutexes[a] = False
            elif symbol == '_pthread_mutexattr_destroy':
                attrs.remove(a)
            elif symbol in ('_pthread_mutex_lock', '_pthread_mutex_trylock'):
                assert not mutexes[a]
                mutexes[a] = True
            elif symbol == '_pthread_mutex_unlock':
                assert mutexes[a]
                mutexes[a] = False
            else:
                raise ValueError(f'unsupported mutex import {symbol}')
        elif symbol == '_malloc':
            result = alloc(a)
        elif symbol == '_calloc':
            result = alloc(a * b)
            e.wr(result, bytes(a * b))
        elif symbol == '_realloc':
            result = alloc(b)
            if a:
                e.wr(result, e.rd(a, min(allocated.pop(a), b)))
        elif symbol == '_free':
            if a:
                allocated.pop(a)
        elif symbol == '_posix_memalign':
            assert b >= 8 and not b & (b - 1)
            e.free = (e.free + b - 1) & -b
            e.wq(a, alloc(c))
        elif symbol in ('_memcpy', '_memmove', '_memset'):
            e.wr(a, bytes([b & 255]) * c if symbol == '_memset' else e.rd(b, c))
            result = a
        elif symbol in ('_memcmp', '_bcmp'):
            left, right = e.rd(a, c), e.rd(b, c)
            result = (left > right) - (left < right)
        elif symbol in ('___bzero', '_bzero'):
            e.wr(a, bytes(b))
        elif symbol == '_memset_pattern16':
            e.wr(a, (e.rd(b, 16) * ((c + 15) // 16))[:c])
        elif symbol == '_CCRandomGenerateBytes' and random_bytes is not None:
            assert b == len(random_bytes)
            e.wr(a, random_bytes)
        elif symbol == 'thread_local':
            assert begin <= a < limit and (a - begin) % 24 == 0
            result = tls + e.rq(a + 16)
            assert tls <= result < end_tls
        else:
            raise ValueError(f'unsupported Mach import {symbol} at {addr:#x}')
        uc.reg_write(e.result, result)
        if e.arm:
            ret = uc.reg_read(arm.UC_ARM64_REG_LR)
        else:
            sp = uc.reg_read(e.sp)
            ret = e.rq(sp)
            uc.reg_write(e.sp, sp + 8)
        uc.reg_write(e.pc, ret)

    for address, sym in re.findall(r'^(0x\w+)\s+\d+\s+(\S+)$', stubs, re.M):
        pc = int(address, 16)
        e.uc.hook_add(UC_HOOK_CODE, library, sym, begin=pc, end=pc)
    if random_bytes is not None:
        headers = subprocess.check_output(['llvm-objdump', '--macho', '--private-headers', '-'],
                                          input=e.image.data).decode()
        sections = {name: (int(base, 16), int(length, 16)) for name, base, length in
                    re.findall(r'sectname (\w+)\s+segname __DATA\s+addr (0x\w+)\s+size (0x\w+)', headers)}
        begin, size = sections['__thread_vars']
        tls, initial = sections['__thread_data']
        bss, zeros = sections['__thread_bss']
        limit, end_tls = begin + size, bss + zeros
        assert size % 24 == 0 and tls + initial == bss
        e.wr(bss, bytes(zeros))
        # Each tlv_descriptor has a thunk, key and offset into the TLS image.
        thunk = END + 0x500
        for descriptor in range(begin, limit, 24):
            e.wq(descriptor, thunk)
        e.uc.hook_add(UC_HOOK_CODE, library, 'thread_local', begin=thunk, end=thunk)
    return allocated
