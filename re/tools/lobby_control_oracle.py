#!/usr/bin/env python3
"""Run both supplied lobby constructors, their stored callbacks and the row removals.

Only Godot lookups, casts, object borrows, setters and queue_free are stubbed.
Use distinct handles and a populated HashMap, check the actual subscription
tables before dispatch and the occupied slots and borrow counts afterwards.
"""
import struct

from unicorn.x86_const import UC_X86_REG_RAX, UC_X86_REG_RCX, UC_X86_REG_R8

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, a64c
from plane_state_oracle import GodotCalls

OUT = ROOT / 'fixtures/lobby_control_truth.jsonl'
NAMES = ('ShowLocalButton', 'ShowGlobalButton', 'GraphwarLanVBox')
SLOTS = [0, 2, 7, 8, 15, 16, 18, 30, 31]
MASK = (1 << 64) - 1
SCOPE = (0x102030, 0x405060)


def words(*values):
    return struct.pack('<%dQ' % len(values), *values)


class Lobby(GodotCalls):
    def __init__(self, e):
        super().__init__(e)
        self.guard = e.alloc(32)
        e.wq(self.guard + 24, 7)
        self.local, self.glob, self.lan = (e.alloc(168) for _ in range(3))
        self.handles = {name: words(0x101 + n, 0x201 + n, 0x301 + n)
                        for n, name in enumerate(NAMES)}
        for ptr in (self.local, self.glob):
            # Attach to an existing callback Vec and force one growth.
            e.wr(ptr + 56, words(1, e.alloc(16), 1))
            e.wr(e.rq(ptr + 64), words(111, 222))
        self.bound = None
        self.controller = None
        self.events = []
        self.lookups = []
        self.rows = {}
        self.hook(0x4068f0, 0x382e58, self.check_cast)
        self.hook(0x4071d0, 0x38242c, self.check_cast)
        self.hook(0x4066c0, 0x383138, self.check_cast)
        self.hook(0x3aaea0, 0x3a2470, self.find)
        self.hook(0x3ab690, 0x3a1d68, self.find)
        self.hook(0x4098f0, 0x385e40, self.borrow)
        self.hook(0x409e90, 0x386930, self.borrow)
        self.hook(None if self.arm else e.rq(0x9ba7e8), 0x7ea0f8, self.release)
        self.hook(0x89a570, 0x7b8860, self.pressed)
        self.hook(0x8aea80, 0x7c9338, self.queue_free)
        if not self.arm:
            assert e.rq(0x9bb270) == 0x89a570 and e.rq(0x9bad70) == 0x8aea80

    def check_cast(self):
        name = self.e.rd(self.arg(1), self.arg(2))
        assert name in (b'clone', b'upcast_ref'), name

    def find(self):
        if self.arm:
            ptr, count = self.arg(2), self.arg(3)
        else:
            ptr, count = self.uc.reg_read(UC_X86_REG_RCX), self.uc.reg_read(UC_X86_REG_R8)
        name = self.e.rd(ptr, count).decode()
        assert name == NAMES[len(self.lookups)]
        start = 0 if self.arm else 1
        assert (self.arg(start), self.arg(start + 1)) == SCOPE
        self.lookups.append(name)
        self.e.wr(self.out(), words(1) + self.handles[name])

    def borrow(self):
        ptr = self.arg(0 if self.arm else 1)
        name, = [k for k, v in self.handles.items() if self.e.rd(ptr, 24) == v]
        assert self.bound is None
        self.bound = (self.local, self.glob, self.lan)[NAMES.index(name)]
        if self.bound == self.lan:
            assert ptr == self.controller + 72
            self.events.append(['source', self.current()])
        self.e.wr(self.out(), words(self.guard, self.bound, 7))

    def release(self):
        assert self.bound and self.arg(0 if self.arm else 1) == self.guard + 16
        self.bound = None
        self.e.wq(self.out(), 3)

    def current(self):
        return self.e.rd(self.lan + 104, 1)[0]

    def pressed(self):
        ptr = self.arg(0)
        name, = [k for k, v in self.handles.items() if self.e.rd(ptr, 24) == v]
        assert self.bound is None
        if self.controller is None:
            self.controller = ptr - 24
        at = ptr - self.controller
        assert at == (NAMES.index(name) + 1) * 24
        self.events.append([name, self.arg(1)])
        rc = self.controller - 24
        assert self.e.rd(rc, 24) == words(2 if self.callbacks else 1, 5 if self.callbacks else 4, MASK)

    def queue_free(self):
        assert self.bound == self.lan
        node = self.e.rd(self.arg(0), 16)
        self.events.append(['free', self.rows[node], self.current()])

    def populate(self, slots):
        self.rows.clear()
        for bucket, slot in zip(self.table(self.lan + 56, 48, slots), slots):
            node = words(0x1000 + slot, 0x2000 + slot)
            self.e.wr(bucket + 32, node)
            self.rows[node] = slot

    def construct(self):
        e = self.e
        e.invoke(0x423de4 if self.arm else 0x3ef990, *SCOPE)
        rc = self.uc.reg_read(a64c.UC_ARM64_REG_X0 if self.arm else UC_X86_REG_RAX)
        assert rc == self.controller - 24
        assert e.rd(rc + 24, 96) == words(rc, *SCOPE) + b''.join(self.handles.values())
        for addr in (self.local, self.glob):
            assert e.rq(addr + 72) == 2
            buf = e.rq(addr + 64)
            assert e.rd(buf, 16) == words(111, 222)
            slot, vt = e.rq(buf + 16), e.rq(buf + 24)
            assert e.rq(slot) == rc and e.rd(vt + 8, 16) == words(8, 8)
            self.callbacks.append((e.rq(vt + 32), slot))
        assert [pc for pc, _ in self.callbacks] == (
            [0x42443c, 0x424468] if self.arm else [0x3f0090, 0x3f0070])

    def run(self, initial):
        e = self.e
        e.wr(self.lan + 104, bytes([initial]))
        self.callbacks = []
        rows = []
        for i, select in enumerate((None, 0, 1, 1, 0, 0, 1, 0)):
            slots = [] if i == 6 else SLOTS
            self.populate(slots)
            before = self.current()
            self.events = []
            if select is None:
                self.construct()
            else:
                pc, slot = self.callbacks[select]
                e.invoke(pc, slot)
            assert self.bound is None and e.rd(self.controller - 24, 24) == words(1, 4, 0)
            assert self.current() == (select or 0)
            keep = slots if before == self.current() else []
            assert e.rq(self.lan + 80) == len(keep)
            nodes = [self.rows[e.rd(b + 32, 16)] for b in e.buckets(self.lan + 56, 48)]
            assert nodes == keep
            assert self.events[2] == ['source', before]
            assert self.events[3:] == [['free', i, self.current()] for i in slots if not keep]
            rows.append(dict(op='new' if select is None else NAMES[select], before=before,
                             slots=slots, calls=self.events, source=self.current(), remaining=nodes))
        # Model the allocation after the last strong reference and the
        # controller's own Weak have dropped. Both button closures remain.
        self.events = []
        e.wr(self.controller - 24, words(0, 2, 0))
        for pc, slot in self.callbacks:
            e.invoke(pc, slot)
            assert e.rd(self.controller - 24, 24) == words(0, 2, 0)
            assert not self.events
        return rows


def main():
    write = fixture_mode(__doc__)
    rows = []
    for initial in (0, 1):
        linux, android = (Lobby(cls()).run(initial) for cls in (LinuxOracle, AndroidOracle))
        assert linux == android
        rows.extend(linux)
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
