#!/usr/bin/env python3
"""Run both supplied GraphwarPlane clear_state and update_entities entries.

Mock only Godot borrows/API calls and the Android TLS accessor. Both
executables iterate and clear their own line maps, drop the old particle
vectors, replace the effect map, and allocate or reuse the rectangle Vec.
"""
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, a64c


class GodotCalls:
    def __init__(self, emu):
        self.e = emu
        self.arm = isinstance(emu, AndroidOracle)
        self.uc = emu.uc

    def arg(self, i):
        return self.uc.reg_read(a64c.UC_ARM64_REG_X0 + i if self.arm else
                                (UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX)[i])

    def out(self):
        return self.arg(8 if self.arm else 0)

    def hook(self, linux, android, callback):
        if not self.arm:
            self.e.hook(linux, lambda _: callback())
            return

        def wrapper(uc, pc, size, data):
            result = callback()
            if result is not None:
                uc.reg_write(a64c.UC_ARM64_REG_X0, result)
            uc.reg_write(a64c.UC_ARM64_REG_PC, uc.reg_read(a64c.UC_ARM64_REG_X30))

        self.uc.hook_add(UC_HOOK_CODE, wrapper, begin=android, end=android)


class Plane(GodotCalls):
    def __init__(self, emu):
        super().__init__(emu)
        self.scene, self.entities, self.effects, self.guard = [emu.alloc(0x180) for _ in range(4)]
        self.pending = emu.alloc(16)
        self.events = []
        if self.arm:
            self.seed = emu.alloc(24)
            self.hook(None, 0x4574f8, lambda: self.seed)
        else:
            from emu import TLS
            self.seed = TLS + emu.rq(0x9ba778) * 0x4000 + emu.rq(0x9ba780)
            assert emu.rq(0x9bad70) == 0x8aea80
            assert emu.rd(0x1baeb4, 4) == b'Node' and emu.rd(0x29f040, 10) == b'queue_free'
            assert emu.rd(0x1c21a7, 10) == b'upcast_ref'
        self.hook(0x409a10, 0x386188, lambda: self.borrow(0xe0, self.entities))
        self.hook(0x40a0d0, 0x386818, lambda: self.borrow(0xf8, self.effects))
        self.hook(0 if self.arm else emu.rq(0x9ba7e8), 0x7ea0f8, self.release)
        self.hook(0x407840, 0x382d10, self.cast)
        self.hook(0x8aea80, 0x7c9338, self.queue_free)
        for addr, kind in [(self.entities + 0x108, 'dirty'), (self.effects + 0x30, 'replace'),
                           (self.scene + 0x98, 'lines'), (self.scene + 0x60, 'rects')]:
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, kind, begin=addr, end=addr)

    def store(self, uc, access, address, size, value, kind):
        if kind in ('dirty', 'replace'):
            self.events.append(kind)
        else:
            self.events.append(f'{kind}:{value}')

    def borrow(self, offset, instance):
        assert self.arg(0 if self.arm else 1) == self.scene + offset
        assert self.bound is None
        self.bound = 'entity' if instance == self.entities else 'effect'
        self.events.append('borrow:' + self.bound)
        self.e.wr(self.out(), struct.pack('<3Q', self.guard, instance, self.e.rq(self.guard + 24)))

    def release(self):
        assert self.arg(0 if self.arm else 1) == self.guard + 16
        self.events.append('release:' + self.bound)
        self.bound = None
        self.e.wq(self.out(), 3)

    def cast(self):
        assert self.bound is None and self.arg(0) in self.handles
        self.last_line = self.arg(0)

    def queue_free(self):
        assert self.arg(0) == self.last_line
        self.events.append('free:%d' % self.handles[self.arg(0)])
        self.last_line = None

    def table(self, offset, width, slots):
        # Give both images the same slot numbers. The SIMD group width is
        # 16 on x86-64, 8 on arm64. No Rust hash seed affects the walk.
        e = self.e
        count = 32
        ctrl = e.alloc(count * width + count + 16) + count * width
        assert ctrl % 16 == 0
        control = bytearray([255] * count)
        for slot in slots:
            control[slot] = 12
        e.wr(ctrl, bytes(control + control[:16]))
        e.wr(offset, struct.pack('<6Q', ctrl, count - 1, 28 - len(slots), len(slots), 111, 222))
        return [ctrl - (slot + 1) * width for slot in slots]

    def prepare(self, slots, particles, rects):
        e = self.e
        self.bound, self.last_line = None, None
        self.events.clear()
        e.wr(self.entities, b'\x59' * 0x180)
        e.wr(self.entities + 0x108, b'\0')
        e.wr(self.effects, b'\x36' * 0x180)
        e.wr(self.pending, struct.pack('<4I', 91, 2, 91, 0xffffffff))
        e.wr(self.effects, struct.pack('<3Q', 4, self.pending, 4))
        e.wr(self.seed, struct.pack('<3Q', 707, 808, 1))
        for p, length in zip(self.table(self.effects + 0x30, 64, range(len(particles))), particles):
            ptr = e.alloc(length * 48) if length else 8
            e.wr(p + 8, struct.pack('<3Q', length, ptr, length))
        self.handles = {}
        for index, p in enumerate(self.table(self.scene + 0x80, 48, slots)):
            line = 100 + index
            e.wr(p, struct.pack('<3Q', line, line * 100, line * 1000))
            self.handles[p + 8] = line
        ptr = e.alloc(len(rects) * 16) if rects else 4
        e.wr(self.scene + 0x50, struct.pack('<3Q', len(rects), ptr, len(rects)))
        for i, rect in enumerate(rects):
            e.wr(ptr + 16 * i, struct.pack('<4i', *rect))

    def run(self, action):
        e = self.e
        self.events.clear()
        before = e.rd(self.effects, 0x180)
        old = e.rd(self.scene, 0x120)
        seeds = e.rq(self.seed)
        clear = action == 'clear_state'
        e.invoke((0x4c3408 if self.arm else 0x4bded0) if clear else
                 (0x4c378c if self.arm else 0x4be270), self.scene)
        assert self.bound is None and self.last_line is None
        assert e.rd(self.entities, 0x180) == b'\x59' * 0x108 + b'\x01' + b'\x59' * 0x77
        after = e.rd(self.effects, 0x180)
        new = e.rd(self.scene, 0x120)
        assert before[:48] == after[:48] and before[96:] == after[96:]
        assert e.rd(self.pending, 16) == struct.pack('<4I', 91, 2, 91, 0xffffffff)
        assert old[:0x50] == new[:0x50] and old[0x68:0x90] == new[0x68:0x90] and old[0xa0:] == new[0xa0:]
        if not clear:
            assert old == new and before == after and e.rq(self.seed) == seeds
        else:
            assert e.rq(self.seed) == seeds + 1
            assert struct.unpack_from('<5Q', after, 0x38) == (0, 0, 0, seeds, 808)
        cap, ptr, length = struct.unpack_from('<3Q', new, 0x50)
        assert length <= cap <= 8
        rects = [list(struct.unpack('<4i', e.rd(ptr + i * 16, 16))) for i in range(length)]
        return dict(action=action, events=list(self.events), dirty=e.rd(self.entities + 0x108, 1)[0],
                    pending=list(struct.unpack('<4I', e.rd(self.pending, 16))),
                    line_count=e.rq(self.scene + 0x98), group_count=e.rq(self.effects + 0x48),
                    group_mask=e.rq(self.effects + 0x38), seeds=list(struct.unpack_from('<2Q', after, 0x50)),
                    rects=rects, capacity=cap)

def rows():
    x, a = Plane(LinuxOracle()), Plane(AndroidOracle())
    cases = [
        ([], [], []),
        ([17], [0], [[0, 0, 6, 7]]),
        ([2, 11, 23, 31], [2, 0, 4], []),
        ([0, 7, 8, 15, 16, 31], [5, 6], [[10, 20, 1, 1], [3, 9, 88, 33]]),
        ([31, 17, 6], [1] * 17, [[9, 8, 7, 6]] * 6),
    ]
    for slots, particles, rects in cases:
        for emu in (x, a):
            emu.prepare(slots, particles, rects)
        for step, action in enumerate(('update_entities', 'clear_state', 'clear_state', 'update_entities')):
            linux, arm = x.run(action), a.run(action)
            assert linux == arm, (linux, arm)
            yield dict(slots=slots, particles=particles, initial=rects, step=step, **linux)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/plane_state_truth.jsonl', list(rows()), write)
