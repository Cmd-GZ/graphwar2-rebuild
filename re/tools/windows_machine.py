"""Execute selected local COFF methods at their preferred Windows x64 VAs."""
from collections import defaultdict
import struct

from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE, UcError
from unicorn import x86_const as x86

from windows_pe_check import DEFAULT_DLL, load_dll
import win_names


def _require(cond, msg=''):
    if not cond:
        raise AssertionError(msg)


class WindowsMachine:
    """No OS or engine. Hook only boundaries explicitly selected by the caller."""
    ARENA = 0x400000
    END, SP, HEAP = 0x100000, 0x180008, 0x190000
    ARGS = (x86.UC_X86_REG_RCX, x86.UC_X86_REG_RDX, x86.UC_X86_REG_R8, x86.UC_X86_REG_R9)

    @staticmethod
    def specimen():
        return load_dll(DEFAULT_DLL)

    def __init__(self):
        pe = self.pe = self.specimen()
        self.text = defaultdict(set)
        coff = win_names.PE(pe.path)
        section = coff.sec('.text')
        for name, offset, index, *_ in coff.symbols():
            if index == section['idx']:
                self.text[pe.image_base + section['vaddr'] + offset].add(name)
        uc = self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        uc.mem_map(pe.image_base, (pe.size_of_image + 4095) & ~4095)
        for s in pe.sections:
            off = s['rawptr']
            uc.mem_write(pe.image_base + s['vaddr'], pe.data[off:off+s['rawsize']])
        uc.mem_map(self.END, self.ARENA)
        self.free = self.HEAP

    def method(self, owner, name, rva):
        """Require a single COFF Rust method with this module, type, name and RVA."""
        prefix = '_ZN12graphwarrust' + ''.join(f'{len(p)}{p}' for p in (*owner, name)) + '17h'
        matches = [pc for pc, names in self.text.items() if any(n.startswith(prefix) for n in names)]
        _require(matches == [self.pe.image_base + rva], (owner, name, matches, rva))
        return matches[0]

    def rd(self, ptr, size):
        return bytes(self.uc.mem_read(ptr, size))

    def wr(self, ptr, data):
        self.uc.mem_write(ptr, data)

    def rq(self, ptr):
        return struct.unpack('<Q', self.rd(ptr, 8))[0]

    def wq(self, ptr, value):
        self.wr(ptr, struct.pack('<Q', value))

    def alloc(self, size, align=16):
        _require(0 < size <= 0x300000 and 0 < align <= 0x1000 and align & (align - 1) == 0)
        start = (self.free + align - 1) & -align
        self.free = start + size
        _require(self.free <= self.END + self.ARENA)
        return start

    def hook(self, address, callback):
        def shim(uc, *_):
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            value = callback(*(uc.reg_read(r) for r in self.ARGS))
            if isinstance(value, tuple):
                value, high = value
                uc.reg_write(x86.UC_X86_REG_RDX, high)
            if value is not None:
                uc.reg_write(x86.UC_X86_REG_RAX, value)
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            uc.reg_write(x86.UC_X86_REG_RIP, self.rq(sp))
        self.uc.hook_add(UC_HOOK_CODE, shim, begin=address, end=address)

    def invoke(self, address, *args):
        _require(len(args) <= len(self.ARGS) and address in self.text)
        uc = self.uc
        self.wq(self.SP, self.END)
        uc.reg_write(x86.UC_X86_REG_RSP, self.SP)
        for register, value in zip(self.ARGS, args):
            uc.reg_write(register, value)
        try:
            uc.emu_start(address, self.END, count=1_000_000)
        except UcError as error:
            raise RuntimeError(f'Windows {address:#x} stopped at {uc.reg_read(x86.UC_X86_REG_RIP):#x}') from error
        _require(uc.reg_read(x86.UC_X86_REG_RIP) == self.END)
        _require(uc.reg_read(x86.UC_X86_REG_RSP) == self.SP + 8)
        return uc.reg_read(x86.UC_X86_REG_RAX), uc.reg_read(x86.UC_X86_REG_RDX)

    def allocator_site(self, symbol):
        pc, = [q for q, names in self.text.items() if any(n.endswith('___rust_' + symbol) for n in names)]
        return pc

    def memory_imports(self):
        funcs = {
            'memcpy': lambda dest, src, n, _: self.wr(dest, self.rd(src, n)) or dest,
            'memset': lambda dest, v, n, _: self.wr(dest, bytes([v & 255]) * n) or dest,
            'memcmp': lambda a, b, n, _: (self.rd(a, n) > self.rd(b, n)) - (self.rd(a, n) < self.rd(b, n)),
        }
        funcs['memmove'] = funcs['memcpy']
        for _, name, slot in self.pe.imports():
            if name in funcs:
                address = self.alloc(16)
                self.wq(self.pe.image_base + slot, address)
                self.hook(address, funcs[name])

        allocations = {}

        def allocate(size, align, *_):
            ptr = self.alloc(size, align)
            allocations[ptr] = size, align
            return ptr

        def deallocate(ptr, size, align, *_):
            _require(allocations.pop(ptr) == (size, align))

        def reallocate(ptr, size, align, new_size):
            deallocate(ptr, size, align)
            new = allocate(new_size, align)
            self.wr(new, self.rd(ptr, min(size, new_size)))
            return new

        # Fresh memory is already zeroed. Deallocations validate the original layout.
        for symbol, method in [('alloc', allocate), ('dealloc', deallocate),
                               ('realloc', reallocate), ('alloc_zeroed', allocate)]:
            self.hook(self.allocator_site(symbol), method)
        return allocations
