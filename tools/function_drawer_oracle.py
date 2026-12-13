#!/usr/bin/env python3
"""Run all five FunctionDrawer methods of the pinned Linux library.

The Rust hash table, append, color and draw logic run in the original ELF.
Only Godot object creation, casts and engine method calls are replaced.
"""
import struct

from unicorn.x86_const import (
    UC_X86_REG_RCX as CX, UC_X86_REG_RDI as DI, UC_X86_REG_RDX as DX,
    UC_X86_REG_RSI as SI, UC_X86_REG_XMM0 as X0,
)

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl


def bits(value):
    return struct.unpack('<I', struct.pack('<f', value))[0]


class Drawer(LinuxOracle):
    def __init__(self):
        super().__init__()
        # One initially empty hashbrown group, two hash seeds, parent Gd and z.
        self.drawer = self.alloc(72)
        ctrl = self.alloc(16 * 48 + 32) + 16 * 48
        self.wr(ctrl, b'\xff' * 32)
        self.wr(self.drawer, struct.pack('<8Qi', ctrl, 15, 14, 0, 1234, 5678, 19, 20, 7))
        self.lines = {}
        self.points = self.alloc(32 * 16)
        for i in range(32):
            self.wr(self.points + 16 * i, struct.pack('<dd', (i + 1) / 7, -(i + 2) / 11))

        self.hook(0x420740, self.create)
        self.hook(0x45c1a0, lambda uc: self.wr(uc.reg_read(DI), self.rd(uc.reg_read(SI), 16)))
        for addr in (0x407840, 0x4066c0):
            self.hook(addr, lambda _: None)
        self.hook(self.rq(0x9bbf90), self.color)
        self.hook(self.rq(0x9bb028), lambda uc: self.row.update(z=uc.reg_read(SI)))
        self.hook(self.rq(0x9bb260), lambda uc: self.row.update(create=self.rq(uc.reg_read(SI))))
        self.hook(self.rq(0x9bbf98), self.append)
        self.hook(self.rq(0x9bb230), lambda _: self.row['transform'].extend(self.floats(2)))
        self.hook(self.rq(0x9bbfa0), lambda _: self.row['transform'].extend(self.floats(1)))
        self.hook(self.rq(0x9bb238), lambda _: self.row['transform'].extend(self.floats(2)))
        self.hook(self.rq(0x9bbfa8), lambda uc: self.row['transform'].append(uc.reg_read(SI)))
        self.hook(self.rq(0x9bbfb0), lambda uc: len(self.lines[self.rq(uc.reg_read(DI))]))
        self.hook(self.rq(0x9bbfb8), self.point)
        self.hook(self.rq(0x9bbfc0), self.circle)
        self.hook(self.rq(0x9bad70), lambda uc: self.row.update(freed=self.rq(uc.reg_read(DI))))

    def floats(self, n):
        return [self.uc.reg_read(X0 + i) & 0xffffffff for i in range(n)]

    def create(self, uc):
        handle = len(self.lines) + 1
        self.lines[handle] = []
        uc.reg_write(DX, handle + 100)
        return handle

    def color(self, uc):
        self.row['colors'].append(list(struct.unpack('<4I', self.rd(uc.reg_read(SI), 16))))

    def append(self, uc):
        assert uc.reg_read(SI) == 0xffffffff
        pos = self.floats(2)
        self.lines[self.rq(uc.reg_read(DI))].append(pos)
        self.row['added'].append(pos)

    def point(self, uc):
        index = uc.reg_read(SI)
        self.row['indices'].append(index)
        x, y = self.lines[self.rq(uc.reg_read(DI))][index]
        uc.reg_write(X0, x)
        uc.reg_write(X0 + 1, y)

    def circle(self, uc):
        assert uc.reg_read(DX) == 1 and uc.reg_read(CX) == 0  # filled, no AA
        rgba = struct.unpack('<4I', self.rd(uc.reg_read(SI), 16))
        self.row['circles'].append([*self.floats(4), *rgba])

    def sample(self, n, prefix):
        packed = 0x0311ef if n % 2 == 0 else 0x76c004
        self.row = dict(prefix=prefix, packed=packed, flip=bool(n % 2), colors=[], added=[],
                        indices=[], circles=[], transform=[])
        if prefix is None:
            self.invoke(0x498b70, self.drawer, 210)
        else:
            self.invoke(0x498c70, self.drawer, 210, self.points, 32, prefix, packed)
        for j, f in enumerate((431.25, 289.75, 34.5)):
            self.uc.reg_write(X0 + j, bits(f))
        self.invoke(0x499050, self.drawer, n % 2)
        self.invoke(0x4992b0, self.drawer, 210, xmm=[(n + 1) / 23])
        self.invoke(0x4993c0, self.drawer, 19, 20)
        keys = list(self.buckets(self.drawer, 48))
        assert len(keys) == self.rq(self.drawer + 24) <= 1
        if keys:
            key, = keys
            assert self.u32(key) == 210
            self.row['written'] = self.rq(key + 40)
        return self.row


def main():
    write = fixture_mode(__doc__)
    e = Drawer()
    sizes = [0, 1, 5, 6, 6, 3, 10, 11, 15, 16, 20, 21, 32, 0, None, None, 7]
    rows = [e.sample(n, size) for n, size in enumerate(sizes)]
    jsonl(ROOT / 'fixtures/function_drawer_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
