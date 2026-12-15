#!/usr/bin/env python3
"""Probe the inlined remove_duplicate_hits stages with synthetic contacts.

Linux and Android run from the move of the contact Vec through destruction
of the local HashSet. Capture both the complete sorted buffer (before the
hash seed lookup) and the retained prefix. The final word of each 32-byte
Hit/Miss is padding, used as an ordinal to tell identical hits apart.
Independently exercise Mac sort_by specializations and the Windows short
sorter. No game solver, Godot session or system services are invoked.
"""
from collections import Counter
import re
import struct
import subprocess

from unicorn import Uc, UC_HOOK_CODE, UC_ARCH_X86, UC_MODE_64
from unicorn import x86_const as x86
from unicorn.arm64_const import UC_ARM64_REG_LR

import contact_sites
from linux_oracle import LinuxOracle, ROOT, emu, fixture_mode, jsonl
from macos_closures import direct_calls, load
from macos_machine import MachMachine, STACK, arm
from module_container_oracle import AndroidOracle, MAGIC, a64c
from windows_pe_check import DEFAULT_DLL, load_dll

HIGH = 1 << 63
MAX = (1 << 32) - 1
LEFT, RIGHT = b'\xa5' * 32, b'\x5a' * 32
SHORT, LONG = 'insertion_sort_shift_left', 'driftsort_main'


def cases():
    def hit(target, index):
        return ['hit', target, index]

    def miss(owner, target, bits='3ff0000000000000'):
        return ['miss', owner, target, bits]

    yield 'empty', []
    yield 'one', [hit(0, 0)]
    yield 'miss_before_last_unsigned_index', [miss(4, 2), hit(2, MAX)]
    yield 'stable_ties', [hit(8, 4), hit(3, 4), hit(8, 4), hit(1, 4)]
    yield 'unsigned', [hit(MAX, MAX), hit(1, 1 << 31), hit(0, 0), hit(4, (1 << 31) - 1)]
    yield 'same_target', [miss(1, 8), hit(8, 33), hit(8, 29), hit(8, 29),
                          miss(9, 8, '8000000000000000'), hit(1, 30), miss(1, 8)]
    yield 'all_miss', [miss(7, 42, bits) for bits in (
        '7fefffffffffffff', '3fe0000000000000', '7ff8000000000023', '0000000000000000')]
    for n in (19, 20, 21, 22, 32, 63, 64, 65, 96, 127, 128, 129, 257):
        yield f'mixed_{n}', [miss(i, 1) if i % 7 == 0 else
                             hit((i * 31) % 43, MAX if i % 5 == 0 else (i * 17) % 13)
                             for i in range(n)]
    for n in (20, 21, 128):
        yield f'descending_{n}', [hit(i, n - i) for i in range(n)]
        yield f'equal_{n}', [hit(i % 5, MAX) for i in range(n)]


def record(item, ordinal):
    if item[0] == 'hit':
        return struct.pack('<QIIQQ', HIGH + 1, item[1], item[2], 0, ordinal)
    assert item[0] == 'miss'
    return struct.pack('<QQIIQ', HIGH + 2, int(item[3], 16), item[1], item[2], ordinal)


def buffer(machine, data):
    base = machine.alloc(len(data) + 64)
    machine.wr(base, LEFT + data + RIGHT)
    return base + 32


def read(machine, ptr, n, used):
    assert 0 <= used <= n
    assert machine.rd(ptr - 32, 32) == LEFT and machine.rd(ptr + 32*n, 32) == RIGHT
    return machine.rd(ptr, 32 * used) if used else b''


def markers(raw, records):
    result = []
    for offset in range(0, len(raw), 32):
        ordinal, = struct.unpack_from('<Q', raw, offset + 24)
        assert raw[offset:offset+32] == records[ordinal]
        result.append(ordinal)
    return result


class LinuxContacts(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.sp = emu.STACK + emu.STACK_SZ - 0x1000
        self.trace(0x3c48b9, self.sorted)
        self.hook(0x3c4bdb, lambda uc: 0)
        self.sorts = []
        for pc in (0x41b660, 0x460720):
            self.trace(pc, lambda uc, addr: self.sorts.append(addr))

    def sorted(self, uc, pc):
        self.ordered = read(self, self.ptr, self.n, self.n)

    def run(self, data, n):
        self.ptr, self.n = buffer(self, data), n
        self.wr(self.sp + 0x130, struct.pack('<QQQ', n, self.ptr, n))
        self.sorts.clear()
        self.ordered = None
        self.invoke_sparse(0x3c4876, stack=self.sp)
        assert self.sorts == ([] if n < 2 else [0x41b660 if n <= 20 else 0x460720])
        cap, ptr, used = struct.unpack('<QQQ', self.rd(self.sp + 0x180, 24))
        assert (cap, ptr) == (n, self.ptr)
        return self.ordered, read(self, ptr, n, used)


class AndroidContacts(AndroidOracle):
    def __init__(self):
        super().__init__()
        for pc in (0x3b6ae0, 0x3b6b08, 0x3b6d3c, 0x396880, 0x45ebdc):
            self.uc.hook_add(UC_HOOK_CODE, self.at, begin=pc, end=pc)

    def at(self, uc, pc, size, user):
        if pc == 0x3b6ae0:
            self.frame = uc.reg_read(a64c.UC_ARM64_REG_SP) + 0x1e0
            uc.reg_write(a64c.UC_ARM64_REG_X29, self.frame)
            self.wr(self.frame - 0xf0, struct.pack('<QQQ', self.n, self.ptr, self.n))
        elif pc == 0x3b6b08:
            self.ordered = read(self, self.ptr, self.n, self.n)
        elif pc == 0x3b6d3c:
            uc.reg_write(a64c.UC_ARM64_REG_PC, MAGIC)
        else:
            self.sorts.append(pc)

    def run(self, data, n):
        self.ptr, self.n = buffer(self, data), n
        self.sorts = []
        self.ordered = None
        self.invoke(0x3b6ae0)
        assert self.sorts == ([] if n < 2 else [0x396880 if n <= 20 else 0x45ebdc])
        cap, ptr, used = struct.unpack('<QQQ', self.rd(self.frame - 0xd0, 24))
        assert (cap, ptr) == (n, self.ptr)
        return self.ordered, read(self, ptr, n, used)


def mac_imports(e):
    stubs = subprocess.check_output(['llvm-objdump', '--macho', '--indirect-symbols', '-'],
                                    input=e.image.data).decode()
    stubs = stubs.split('(__TEXT,__stubs)')[1].split('Indirect symbols')[0]
    allocated = {}

    def library(uc, addr, size, symbol):
        if symbol == '_malloc':
            n = uc.reg_read(e.args[0])
            assert 0 < n <= 32768
            ptr = e.alloc(n)
            allocated[ptr] = n
            uc.reg_write(e.result, ptr)
        elif symbol == '_free':
            allocated.pop(uc.reg_read(e.args[0]))
        else:
            dest, src, size = [uc.reg_read(r) for r in e.args[:3]]
            e.wr(dest, bytes([src & 255]) * size if symbol == '_memset' else e.rd(src, size))
            uc.reg_write(e.result, dest)
        if e.arm:
            ret = uc.reg_read(UC_ARM64_REG_LR)
        else:
            sp = uc.reg_read(e.sp)
            ret = e.rq(sp)
            uc.reg_write(e.sp, sp + 8)
        uc.reg_write(e.pc, ret)

    for address, sym in re.findall(r'(0x\w+)\s+\d+\s+(_memcpy|_memmove|_memset|_malloc|_free)$', stubs, re.M):
        pc = int(address, 16)
        e.uc.hook_add(UC_HOOK_CODE, library, sym, begin=pc, end=pc)
    return allocated


INLINE = {
    ('2.0.57', 'x86_64'): (0xd23cb, 0xd24ea, 0x58),
    ('2.0.60', 'x86_64'): (0xe0a2b, 0xe0ca1, 0x50),
    ('2.0.57', 'arm64'): (0x546bc, 0x5486c, 0xf0),
    ('2.0.60', 'arm64'): (0x9eef8, 0x9f0cc, 0xf0),
}


def inline_retain(e, key, ptr, n, table):
    start, stop, length = INLINE[key]
    uc = e.uc
    if e.arm:
        frame, array, count = arm.UC_ARM64_REG_X29, arm.UC_ARM64_REG_X22, arm.UC_ARM64_REG_X21
    else:
        frame, array, count = x86.UC_X86_REG_RBP, x86.UC_X86_REG_R14, x86.UC_X86_REG_RBX
    for r, val in [(frame, STACK), (array, ptr), (count, n), (e.sp, STACK - (0x220 if e.arm else 0x400))]:
        uc.reg_write(r, val)
    e.wq(STACK - length, n)
    e.wr(STACK - (0xe0 if e.arm else 0xf0), e.rd(table, 48))
    uc.emu_start(start, stop, count=1_000_000)
    assert uc.reg_read(e.pc) == stop
    e.wr(table, e.rd(STACK - (0xe0 if e.arm else 0xf0), 48))
    return e.rq(STACK - length)



class MacContacts(MachMachine):
    def __init__(self, version, image):
        super().__init__(image)
        self.key = (version, image.arch)
        self.allocated = mac_imports(self)
        owner = '<graphwarrust::graphwar_shot_calculator::GraphwarShotCalculator>::'
        parent = image.one(owner + 'calculate_shot_results')
        direct = {dst for _, dst in direct_calls(image, parent)}
        prefix = owner + 'remove_duplicate_hits::{closure#'
        self.functions = {}
        for name, pcs in image.names.items():
            if prefix not in name or not direct.intersection(pcs):
                continue
            if '::retain::<' in name:
                assert prefix + '1}' in name and 'Vec<graphwarrust::' in name
                entry = 'retain'
            else:
                assert '>::sort_by<' + prefix + '0}' in name
                entry, = [kind for kind in (SHORT, LONG) if '::' + kind + '::<' in name]
            assert entry not in self.functions
            self.functions[entry], = direct.intersection(pcs)
        assert set(self.functions) == ({SHORT, LONG} if self.key in INLINE else {SHORT, LONG, 'retain'})
        if self.key in INLINE:
            begin, end, _ = INLINE[self.key]
            assert parent < begin < end < parent + len(image.span(parent))

    def run(self, data, n):
        ptr = buffer(self, data)
        capture = self.alloc(16)
        if n > 20:
            self.invoke(self.functions[LONG], ptr, n, capture)
        elif n > 1:
            self.invoke(self.functions[SHORT], ptr, n, 1, capture)
        ordered = read(self, ptr, n, n)
        assert not self.allocated
        # Empty HashSet and a fixed seed. Keep the original growth and rehash.
        ctrl = self.alloc(16)
        self.wr(ctrl, b'\xff' * 16)
        table = self.alloc(48)
        self.wr(table, struct.pack('<6Q', ctrl, 0, 0, 0, 7, 19))
        if 'retain' in self.functions:
            vec = self.alloc(24)
            self.wr(vec, struct.pack('<QQQ', n, ptr, n))
            self.invoke(self.functions['retain'], vec, table)
            assert (self.rq(vec), self.rq(vec + 8)) == (n, ptr)
            used = self.rq(vec + 16)
        else:
            used = inline_retain(self, self.key, ptr, n, table)
        if self.rq(table) != ctrl:
            # The block ends before drop. Only the final table is still owned.
            base, = self.allocated
            assert base < self.rq(table) < base + self.allocated.pop(base)
        assert not self.allocated
        return ordered, read(self, ptr, n, used)


def win_short(data, n, pe):
    # Same short specialization as fixtures/windows_execution_timing_truth.json.
    assert 2 <= n <= 20
    uc = Uc(UC_ARCH_X86, UC_MODE_64)
    pc, end, sp, base = 0x1b0430, 0x300000, 0x301008, 0x302000
    uc.mem_map(0x1b0000, 0x1000)
    uc.mem_write(pc, pe.read(pc, 0xc8))
    uc.mem_map(end, 0x3000)
    uc.mem_write(base, LEFT + data + RIGHT)
    uc.mem_write(sp, struct.pack('<Q', end))
    for reg, val in [('RCX', base + 32), ('RDX', n), ('R8', 1), ('R9', 0), ('RSP', sp)]:
        uc.reg_write(getattr(x86, 'UC_X86_REG_' + reg), val)
    uc.emu_start(pc, end, count=100_000)
    assert uc.reg_read(x86.UC_X86_REG_RIP) == end and uc.reg_read(x86.UC_X86_REG_RSP) == sp+8
    raw = bytes(uc.mem_read(base, len(data) + 64))
    assert raw[:32] == LEFT and raw[-32:] == RIGHT
    return raw[32:-32]


def main():
    write = fixture_mode(__doc__)
    linux, android = LinuxContacts(), AndroidContacts()
    pe = load_dll(DEFAULT_DLL)
    versions, _ = load()
    mac = [MacContacts(v, g) for v, pair in versions.items() for g in pair.values()]
    assert len(mac) == 8
    contact_sites.verify_hash(linux, android, mac)
    contact_sites.other_inserts()
    visits, peers = contact_sites.watch(linux, mac)
    rows, paths = [], Counter()
    for name, events in cases():
        n = len(events)
        records = [record(item, i) for i, item in enumerate(events)]
        data = b''.join(records)
        ordered, kept = linux.run(data, n)
        assert (ordered, kept) == android.run(data, n), name
        for m, counts in zip(mac, peers, strict=True):
            assert (ordered, kept) == m.run(data, n), (name, m.key)
            assert visits == counts, (name, m.key, visits, counts)
        if 2 <= n <= 20:
            assert ordered == win_short(data, n, pe), name
        paths['skip' if n < 2 else SHORT if n <= 20 else LONG] += 1
        order, retain = markers(ordered, records), markers(kept, records)
        assert sorted(order) == list(range(n)) and len(retain) == len(set(retain))
        rows.append(dict(name=name, input=events, sorted=order, retained=retain))
    contact_sites.emit(visits, write)
    jsonl(ROOT / 'fixtures/contact_order_truth.jsonl', rows, write)
    print(f'Linux, Android, {len(mac)} Mac slices: {dict(paths)}, Windows short={paths[SHORT]}')
    print('input', sum(len(r['input']) for r in rows), 'retained', sum(len(r['retained']) for r in rows))


if __name__ == '__main__':
    main()
