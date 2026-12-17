#!/usr/bin/env python3
"""Capture Linux GraphwarLongPressAnimation::draw through its Godot boundary.

Unicorn executes the two Control casts, signed window comparison, all arithmetic
and the stop write. Substitute Godot handles, geometry, elapsed() and draw_arc.
Keep f32 arguments as words, including signed zero and the zero-height NaN.
"""
import struct

from unicorn.x86_const import UC_X86_REG_RCX, UC_X86_REG_R8, UC_X86_REG_XMM0

from graphwar_nodes_oracle import Oracle as Nodes, RDI, RSI, RDX
from linux_oracle import ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/long_press_truth.jsonl'
STOPPED = 1_000_000_000
APIS = [
    (0x9bc158, 0x8ae770, 0x29f036, 'get_parent'),
    (0x9bc1a0, 0x890e40, 0x29dada, 'get_position'),
    (0x9bb000, 0x8925f0, 0x19f5f0, 'get_size'),
    (0x9bc1b0, 0x89da80, 0x29e242, 'window_get_size'),
    (0x9bc1b8, 0x8920e0, 0x29db0d, 'get_global_position'),
    (0x9bc020, 0x8abca0, 0x19f9d0, 'draw_arc'),
]


class DrawPanic(Exception):
    pass


def word(value):
    return struct.unpack('<I', struct.pack('<f', value))[0]


class Oracle(Nodes):
    def __init__(self):
        super().__init__()
        self.anim = self.alloc(40)
        self.wq(self.anim + 8, 6)
        self.hook(self.rq(0x9ba680), lambda _: None)
        self.hook(0x44ac60, self.to_node)
        self.hook(0x4b19b0, lambda _: None)
        self.hook(0x47fb90, lambda _: None)
        self.hook(0x4066c0, lambda _: None)
        self.hook(0x406300, lambda _: None)
        self.hook(self.rq(0x9bc1a8), lambda _: 9)
        self.hook(self.rq(0x9bafe8), self.clock)
        self.hook(self.rq(0x9ba678), lambda uc: self.panic(uc.reg_read(UC_X86_REG_R8)))
        for slot, target, literal, name in APIS:
            assert self.rq(slot) == target and self.rd(literal, len(name)) == name.encode()
            start, end = self.ctx.fde_extent(target)
            assert any(i.mnemonic == 'lea' and 'rip' in i.op_str and i.address + i.size + i.disp == literal
                       for i in self.md.disasm(self.rd(start, end - start), start))
            self.hook(target, getattr(self, name))

    def unwrap_failed(self, uc):
        self.panic(uc.reg_read(RDI))

    def panic(self, loc):
        assert self.rd(self.rq(loc), self.rq(loc + 8)) == b'src/graphwar_long_press_animation.rs'
        raise DrawPanic(self.u32(loc + 16), self.u32(loc + 20))

    def get_parent(self, uc):
        assert self.rq(uc.reg_read(RSI)) == 6
        self.parents += 1
        parent = self.sources[self.parents - 1]
        self.wr(uc.reg_read(RDI), struct.pack('<QQQ', int(parent != 0), parent, 1000 + parent))

    def vector(self, uc, receiver, values):
        assert self.rq(uc.reg_read(RDI)) == receiver
        for n, value in enumerate(values):
            uc.reg_write(UC_X86_REG_XMM0 + n, word(value))

    def get_position(self, uc):
        self.vector(uc, 2, self.pos)

    def get_size(self, uc):
        self.vector(uc, 2, self.size)

    def window_get_size(self, uc):
        assert self.rq(uc.reg_read(RDI)) == 9 and uc.reg_read(RSI) == 0
        uc.reg_write(RDX, 456)
        return self.width & 0xffffffff

    def get_global_position(self, uc):
        self.vector(uc, 6, (self.global_x, 123.5))

    def clock(self, uc):
        assert self.rd(uc.reg_read(RDI), 12) == struct.pack('<QI', 15, 789)
        secs, ns = divmod(self.elapsed, STOPPED)
        uc.reg_write(RDX, ns)
        return secs

    def draw_arc(self, uc):
        assert self.u32(self.anim + 32) == 789
        args = [uc.reg_read(UC_X86_REG_XMM0 + i) & 0xffffffff for i in range(6)]
        color = list(struct.unpack('<4I', self.rd(uc.reg_read(RDX), 16)))
        self.arcs.append(args + color + [uc.reg_read(RSI), uc.reg_read(UC_X86_REG_RCX)])

    def frame(self, elapsed, width=1001, global_x=499.75, pos=(10, 20), size=(60, 90),
              sources=(2, 2)):
        self.elapsed, self.width, self.global_x = elapsed, width, global_x
        self.pos, self.size, self.sources = pos, size, sources
        self.arcs, self.casts, self.parents, self.compatible = [], [], 0, {2}
        self.wr(self.anim + 24, struct.pack('<QI', 15, STOPPED if elapsed is None else 789))
        failure = None
        try:
            self.invoke(0x4d8100, self.anim)
        except DrawPanic as e:
            failure = list(e.args)
        assert self.rq(self.anim + 24) == 15
        assert self.casts == [[parent, 'Control'] for parent in sources[:self.parents] if parent]
        assert self.parents == (0 if elapsed is None else 1 if sources[0] != 2 else 2)
        assert (failure is None) == (sources == (2, 2) or elapsed is None)
        return dict(elapsed_ns=elapsed, window_width=width, global_x=global_x, p=pos, s=size,
                    parents=sources, panic=failure, arcs=self.arcs, stopped=self.u32(self.anim + 32) == STOPPED)


def cases():
    oracle = Oracle()
    out = [oracle.frame(None, sources=(0, 0))]
    out += [oracle.frame(1, sources=pair) for pair in ((0, 2), (3, 2), (2, 0), (2, 3))]
    for ns in (0, 1, 125000000, 499999999, 500000000, 500000001, 1000000001, 12345678901):
        out.append(oracle.frame(ns))
        out.append(oracle.frame(ns, global_x=500, pos=(-40.4, 0.71), size=(70.125, 91.3)))
    for width, x in ((-5, -2.25), (-5, -2), (7, 3.25), (8, 3.99)):
        out.append(oracle.frame(1, width, x, (0.1, -0.5), (17.4, 100.01)))
    out.append(oracle.frame(0, size=(0, 0)))
    return out


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, cases(), write)
