#!/usr/bin/env python3
"""Run the Linux obstacle manager, event queue and weak tick callback.

Inputs replace the thread RNG and the hash seeds. The optional binary stream
contains only in-memory masks for direct comparison and never goes in git.
"""
import argparse
import struct
import sys

from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSI

from linux_oracle import LinuxOracle, ROOT, jsonl

OUT = ROOT / 'fixtures/obstacle_manager_truth.jsonl'
CELLS = 600000
NONE = 1 << 63
MASK64 = (1 << 64) - 1


def fnv1a(data):
    h = 0xcbf29ce484222325
    for b in data:
        h = ((h ^ b) * 0x100000001b3) & MASK64
    return f'{h:016x}'


class Oracle(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.init_event_bus()
        self.modules = self.module_container()
        for slot, func in [(0x9bac80, 0x3d3530), (0x9bac88, 0x3d38f0),
                           (0x9bb280, 0x9302b0), (0x9bb288, 0x930650),
                           (0x955198 + 32, 0x3f2460)]:
            assert self.rq(slot) == func
        self.manager = self.invoke(0x3f2360, self.handler, self.queue, self.modules) + 24
        m = self.manager
        self.add_module(self.modules, 0x46a3f0, m - 24)
        assert self.rq(m) == m - 24 and self.rq(m + 8) == self.queue
        assert self.rq(m + 16) == self.modules and self.rq(m + 56) == 0
        self.arc = self.rq(m + 24)
        self.cells = self.rq(self.arc + 32)
        assert self.rq(self.arc + 24) == self.rq(self.arc + 40) == CELLS
        assert self.rd(self.cells, CELLS) == b'\xff' * CELLS
        outer, = self.buckets(self.handler + 8, 56)
        assert self.rq(outer) == 0
        inner, = self.buckets(outer + 8, 24)
        assert self.u32(inner) == 1 and self.rq(inner + 16) == 0x955198
        self.xy, self.tick = self.alloc(16), self.alloc(72)
        self.rng = self.rc(16)
        self.hook(self.rq(0x9bb290), self.thread_rng)
        self.hook(0x47f700, self.next_word)
        self.trace(0x3d3530, self.publish)
        for addr in (0x3f2460, 0x3d20c0, 0x3f1d30):
            self.trace(addr, self.on_tick)
        self.trace(0x3f11e0, self.for_draw)
        self.published, self.draws, self.callbacks = [], [], []

    def thread_rng(self, _):
        self.wq(self.rng, self.rq(self.rng) + 1)
        return self.rng

    def next_word(self, _):
        return next(self.random)

    def event(self, ptr):
        tag = self.rq(ptr) - NONE
        if tag == 0:
            return [0, self.u32(ptr + 8)]
        if tag == 39:
            return [tag]
        assert tag in (40, 41, 42), tag
        pos = list(struct.unpack('<3Q', self.rd(ptr + 8, 24)))
        if tag == 42:
            pos.append(self.u32(ptr + 32))
        return [tag, *pos]

    def publish(self, uc, _):
        assert uc.reg_read(UC_X86_REG_RDI) == self.queue + 24
        ev = self.event(uc.reg_read(UC_X86_REG_RSI))
        assert self.u32(self.arc + 16) == int(ev[0] == 39)
        if ev[0] != 0:
            assert self.rq(self.queue + 16) == MASK64
        self.published.append(ev)

    def for_draw(self, uc, _):
        assert uc.reg_read(UC_X86_REG_RDI) == self.cells
        assert uc.reg_read(UC_X86_REG_RSI) == CELLS
        self.draws.append(self.u32(self.arc + 16))

    def on_tick(self, uc, addr):
        assert self.rq(self.queue + 16) == 0
        if addr == 0x3f1d30:
            assert uc.reg_read(UC_X86_REG_RDI) == self.manager
            assert self.rq(self.manager - 8) == MASK64
        self.callbacks.append(addr)

    def pending(self):
        by_tick = []
        for slot in self.buckets(self.manager + 32, 32):
            n = self.rq(slot + 24)
            assert n <= self.rq(slot + 8) and n < 100
            ptr = self.rq(slot + 16)
            by_tick.append([self.u32(slot), list(struct.iter_unpack('<3Q', self.rd(ptr, n * 24)))])
        assert len(by_tick) == self.rq(self.manager + 56)
        return sorted(by_tick)

    def step(self, op, *args):
        self.published, self.draws, self.callbacks = [], [], []
        row = {'do': [op, *args]}
        if op in ('add', 'destroy', 'queue'):
            x, y, radius, *tick = args
            self.wr(self.xy, struct.pack('<dd', x, y))
            self.invoke(dict(add=0x3f17a0, destroy=0x3f1b30, queue=0x3f20f0)[op],
                        self.manager, self.xy, *tick, xmm=[radius])
        elif op == 'clear':
            self.invoke(0x3f19a0, self.manager)
        elif op == 'tick':
            self.wr(self.tick, struct.pack('<QI', NONE, args[0]))
            self.invoke(0x3d3530, self.queue + 24, self.tick)
            self.invoke(0x3d3630, self.handler)
            assert self.callbacks == [0x3f2460, 0x3d20c0, 0x3f1d30]
        elif op == 'draw':
            self.invoke(0x3f11e0, self.cells, CELLS, args[3], xmm=args[:3])
        elif op == 'generate':
            self.random = iter(args[1])
            # 0x466c40 consumes the caller's Weak by value, looks up the
            # manager, takes a mutable borrow, then calls 0x3f1e50.
            weak = self.rq(self.modules + 8)
            self.wq(self.modules + 8, weak + 1)
            self.invoke(0x466c40, self.modules, args[0], max_steps=5000000)
            assert self.rq(self.modules + 8) == weak
            assert self.rq(self.manager - 24) == 2
            assert not list(self.random) and self.rq(self.rng) == 8
        elif op == 'query':
            # 0x3f1604 / 0x3f1645 read a pair through RSI, as for add and destroy.
            self.wr(self.xy, struct.pack('<dd', *args))
            row['hit'] = bool(self.invoke(0x3f15b0, self.manager, self.xy) & 0xff)
        else:
            assert op == 'init'
        if op != 'tick':
            assert self.published == self.queued()
            self.invoke(0x3d3630, self.handler)
        assert not self.queued() and self.u32(self.arc + 16) == 0
        assert self.rq(self.manager - 8) == self.rq(self.queue + 16) == 0
        assert self.draws == ([0] if op == 'draw' else [1 for e in self.published if e[0] in (40, 41)])
        data = self.rd(self.cells, CELLS)
        row.update(events=self.published, pending=self.pending(), cells=CELLS - data.count(255),
                   fnv=fnv1a(data))
        return row, data


def inputs():
    yield ('init',)
    yield ('add', 0.0, 0.0, 1.0)
    yield ('query', 0.0, 0.0)
    yield ('query', -0.45, -0.90)
    yield ('query', 1.05, 0.0)
    yield ('queue', 0.2, 0.125, 0.15, 7)
    yield ('queue', -0.2, -0.125, 0.35, 7)
    yield ('queue', 0.2, 0.125, 0.15, 7)
    yield ('queue', 0.0, 0.0, 0.75, 8)
    yield ('tick', 6)
    yield ('tick', 9)
    yield ('tick', 7)
    yield ('tick', 7)
    yield ('query', 0.0, 0.0)
    yield ('clear',)
    yield ('add', 0.0, -0.0, 1.375)
    yield ('tick', 8)
    yield ('query', 0.8, 0.0)
    yield ('destroy', 0.0, 0.0, 1.3)
    yield ('queue', 0.1, 0.2, 0.125, 0xffffffff)
    yield ('queue', -0.0, 0.0, 0.25, 0)
    yield ('tick', 0)
    yield ('tick', 0xffffffff)
    yield ('clear',)
    yield ('draw', -25.0499, -15.0, 0.16, 127)
    yield ('draw', 24.95, 14.95, 0.6, 35)
    yield ('draw', 80.0, -9.0, 0.51, 0)
    yield ('draw', -30.0, 6.0, 1.0, 0)
    yield ('draw', 0.0, 0.0, -0.05, 35)
    yield ('draw', -2.0, 3.0, -0.049, 135)
    yield ('draw', 1.02, -1.07, 0.0, 159)
    yield ('draw', 2.0, 2.0, 1.371, 77)
    yield ('draw', 2.1, 2.2, 0.51, 182)
    for x, y in ((80, 0), (25, 0), (-25.01, 0), (-25.05, 0), (-25, 6), (24.99, -9), (0, 15)):
        yield ('query', x, y)
    # A negative normal draw sets the count below the lower bound. Use the
    # original Ziggurat routine and the same words for the Rust consumer.
    words = [0x2800000000000001, 0x5000000000000001, 0x8800000000000000,
             0x5600000000000000, 0x6900000000000001, 0x1200000000000000,
             0x9f00000000000000]
    yield ('generate', 2, words)
    yield ('generate', 0, words[:1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--masks', action='store_true', help='emit raw masks on stdout for the Rust test')
    args = parser.parse_args()
    oracle = Oracle()
    rows = []
    for case in inputs():
        row, data = oracle.step(*case)
        if args.masks:
            sys.stdout.buffer.write(data)
        rows.append(row)
    if not args.masks:
        jsonl(OUT, rows, args.write)


if __name__ == '__main__':
    main()
