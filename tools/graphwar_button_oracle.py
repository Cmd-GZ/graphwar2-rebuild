#!/usr/bin/env python3
"""Execute the six Linux GraphwarButton functions and the real ColorRect search.

Engine property strings, callbacks, clock, mutable Godot bindings and redraw
are test doubles. Node recursion and class selection run in the original ELF.
An injected long-press object exercises the optional branch only. Its source
in a live scene is deliberately unspecified.
"""
import struct

from unicorn.x86_const import UC_X86_REG_RCX

from graphwar_nodes_oracle import Oracle as Nodes, RDI, RSI, RDX
from linux_oracle import ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/graphwar_button_truth.jsonl'
METHODS = dict(init=0x4e3e00, ready=0x4e3f20, process=0x4e42a0, down=0x4ef390,
               pressed=0x4ef560, up=0x4ef6a0)
RELEASED = 1_000_000_000


class Oracle(Nodes):
    def __init__(self):
        super().__init__()
        self.button = self.alloc(0x98)
        self.base = self.alloc(24)
        self.guard, self.animation = self.alloc(32), self.alloc(64)
        self.wq(self.guard + 24, 31)
        self.events = []
        self.connections = []
        self.methods = []
        self.clock = []
        self.redraws = 0
        self.strings = {0x88: 'tap', 0x90: '按住'}
        self.entries, self.casts, self.visits = [], [], []
        self.names = {i: 'AnimationRect' if i in (2, 7) else 'other' for i in range(1, 8)}
        self.compatible = {7}
        self.has_parent = True
        self.hook(self.rq(0x9ba9b0), lambda _: 0)
        self.hook(self.rq(0x9ba680), lambda _: None)
        self.hook(0x44b0b0, self.to_button)
        self.hook(0x4362f0, self.callable)
        self.hook(0x4dd630, lambda _: None)
        self.hook(0x407630, lambda _: None)
        self.hook(0x3a0fb0, self.connect)
        self.hook(0x47fb90, lambda _: None)
        self.hook(self.rq(0x9bc158), self.parent_node)
        self.wq(self.rq(0x9ba6b0) + 0xb10, self.alloc(8))
        self.hook(self.rq(self.rq(0x9ba6b0) + 0xb10), lambda _: None)
        self.hook(self.rq(0x9ba8f8), self.now)
        self.hook(0x409d70, self.borrow_animation)
        self.hook(0x4b19b0, lambda _: None)
        self.hook(0x4066c0, lambda _: None)
        self.hook(self.rq(0x9baa60), self.redraw)
        self.hook(self.rq(0x9ba7e8), lambda uc: self.wq(uc.reg_read(RDI), 3))
        self.hook(self.rq(0x9bc240), lambda uc: int(not self.strings[uc.reg_read(RDI) - self.button]))
        self.hook(self.rq(0x9ba8e8), self.fmt)
        self.vtable, self.callbacks, dest = self.alloc(40), self.alloc(32), self.alloc(8)
        self.wq(self.vtable + 32, dest)
        self.hook(dest, self.dispatch)
        self.wr(self.callbacks, struct.pack('<QQQQ', 1, self.vtable, 2, self.vtable))

    def to_button(self, uc):
        uc.reg_write(RDX, 1006)
        return 6

    def callable(self, uc):
        self.methods.append(self.rd(uc.reg_read(RDX), uc.reg_read(UC_X86_REG_RCX)).decode())

    def connect(self, uc):
        self.connections.append(self.rd(uc.reg_read(RSI), uc.reg_read(RDX)).decode())

    def parent_node(self, uc):
        assert self.rq(uc.reg_read(RSI)) == 6
        self.wr(uc.reg_read(RDI), struct.pack('<QQQ', int(self.has_parent), 1, 1001))

    def now(self, uc):
        self.clock.append(101 + len(self.clock))
        uc.reg_write(RDX, self.clock[-1])
        return 7

    def borrow_animation(self, uc):
        assert uc.reg_read(RSI) == self.button + 0x20
        self.wr(uc.reg_read(RDI), struct.pack('<QQQ', self.guard, self.animation, 31))

    def redraw(self, uc):
        self.redraws += 1

    def fmt(self, uc):
        s = self.strings[uc.reg_read(RDI) - self.button].encode()
        p = self.alloc(len(s))
        self.wr(p, s)
        self.wr(self.rq(uc.reg_read(RSI)), struct.pack('<QQQ', len(s), p, len(s)))
        return 0

    def dispatch(self, uc):
        text = self.rd(uc.reg_read(RSI), uc.reg_read(RDX)).decode()
        self.events.append([uc.reg_read(RDI), text, self.u32(self.button + 0x68)])

    def run(self, op):
        self.events = []
        self.redraws = 0
        b = self.button
        if op == 'init':
            self.wr(b, b'\xa5' * 0x98)
            self.invoke(METHODS[op], b, self.base)
            assert self.rq(b) == self.rq(b + 24) == 0
            assert self.rq(b + 0x50) == 0 and self.u32(b + 0x58) == 500_000_000
            assert self.rq(b + 0x48) == 0
        elif op == 'subscribe':
            self.wr(b + 0x38, struct.pack('<QQQ', 2, self.callbacks, 2))
        elif op == 'inject':
            self.wq(b + 24, 1)
            self.wq(self.animation + 32, RELEASED)
        elif op == 'empty':
            self.strings[0x90] = ''
        else:
            self.invoke(METHODS[op], b)
        row = dict(op=op, pressed_ns=self.u32(b + 0x68), listened=self.events,
                   times=len(self.clock), redraws=self.redraws,
                   rect=self.rq(b + 8) if self.rq(b) else None,
                   animation_ns=self.u32(self.animation + 32) if self.rq(b + 24) else None)
        if op == 'ready':
            assert self.connections == self.methods
            row.update(signals=self.connections.copy(), casts=self.casts.copy())
        return row


def main():
    write = fixture_mode(__doc__)
    rows = []
    for parent, compatible, steps in [
        (False, set(), 'init ready down up'),
        (True, set(), 'init ready down process'),
        (True, {7}, 'init ready down up subscribe down process process pressed up '
                    'empty down process up inject down pressed up'),
    ]:
        o = Oracle()
        o.has_parent = parent
        o.compatible = compatible
        rows.append(dict(parent=parent, compatible=sorted(compatible),
                         steps=[o.run(step) for step in steps.split()]))
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
