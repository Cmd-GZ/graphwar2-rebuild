#!/usr/bin/env python3
"""Read the real function table and the public manager in two full clients.

Every mutation goes through original code. Both typed get paths and the
per-tick fade, visible and revealing paths read the same stored curves.
The Android-only set_function probe also checks ownership and replacement
of a populated row. No allocator addresses are stored in the fixture.
"""
import struct

from unicorn.x86_const import UC_X86_REG_XMM0
from linux_oracle import ROOT, fixture_mode, jsonl
from manager_constructor_oracle import ArmClient, Constructors, X86Client, HIGH, MAGIC, a64c

OUT = ROOT / 'fixtures/function_data_truth.jsonl'
MAX = (1 << 32) - 1


class Functions:
    def __init__(self, e):
        self.arm = isinstance(e, ArmClient)
        self.e = e
        c = Constructors(e)
        assert c.layout[7]['name'] == 'GraphwarFunctionManager'
        self.manager = e.registry[7][3] + 24
        self.data = e.rq(self.manager + 24) + 24
        if not self.arm:
            assert e.rq(0x9bacc0) == 0x4558c0 and e.rq(0x9bbd08) == 0x455a40

    def call(self, linux, arm, *args, out=None):
        e = self.e
        if self.arm:
            e.call(arm, args, sret=out, max_steps=50_000_000)
            assert e.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC, hex(arm)
        else:
            e.invoke(linux, *((out,) + args if out else args), max_steps=50_000_000)
        assert e.u32(self.data - 8) == 0

    def field(self, key):
        return next((p + 8 for p in self.e.buckets(self.data, 120) if self.e.u32(p) == key), None)

    def text(self, text):
        if text is None:
            return 0, 0
        data = text.encode()
        ptr = self.e.alloc(max(1, len(data)))
        if data:
            self.e.wr(ptr, data)
        return ptr, len(data)

    def update(self, op, key, arg):
        e = self.e
        if op == 'set':
            self.call(0x455e30, 0x488a9c, self.manager, key, *self.text('raw'), *self.text(arg))
        elif op == 'points':
            vec = e.alloc(24)
            if arg is None:
                e.wq(vec, HIGH)
            else:
                ptr = e.alloc(max(16, 16 * arg))
                e.wr(vec, struct.pack('<3Q', arg, ptr, arg))
            self.call(0x456810, 0x489278, self.manager, key, vec)
        elif op == 'active':
            self.call(0x456b80, 0x4895ec, self.manager, key, int(arg is not None), arg or 0)
        else:
            assert op == 'read'

    def copies(self, key):
        e = self.e
        original = self.field(key)
        data, manager = e.alloc(24), e.alloc(24)
        self.call(0x4558c0, 0x488460, self.data, key, out=data)
        self.call(0x455b60, 0x4887f4, self.manager, key, out=manager)
        if original is None:
            assert e.rq(data) == e.rq(manager) == HIGH
            return None
        ptr, count = e.rq(original + 8), e.rq(original + 16)
        assert count <= e.rq(original) and count < 128
        assert not count or len({ptr, e.rq(data + 8), e.rq(manager + 8)}) == 3
        for out in (data, manager):
            assert e.rq(out) == e.rq(out + 16) == count
            if count:
                assert e.rd(e.rq(out + 8), 16 * count) == e.rd(ptr, 16 * count)
        # Only the Const variant carries a defined payload.
        return [[e.rq(p), e.rq(p + 8) if e.rq(p) == 17 else 0]
                for p in range(ptr, ptr + count * 16, 16)]

    def ids(self, tick, linux, arm):
        buf = self.e.alloc(24)
        self.call(linux, arm, self.manager, tick, out=buf)
        ptr, count = self.e.rq(buf + 8), self.e.rq(buf + 16)
        assert count <= 4
        return sorted(self.e.u32(ptr + 4 * i) for i in range(count))

    def sample(self, key, tick):
        self.call(0x455a40, 0x4886a4, self.data, key, tick)
        reg = a64c.UC_ARM64_REG_Q0 if self.arm else UC_X86_REG_XMM0
        bits = self.e.uc.reg_read(reg) & ((1 << 64) - 1)
        return [tick, bits, self.ids(tick, 0x456df0, 0x489858), self.ids(tick, 0x456f80, 0x4899f8)]

    def step(self, op, key, arg, ticks):
        self.update(op, key, arg)
        return dict(op=op, key=key, arg=arg, tokens=self.copies(key),
                    samples=[self.sample(key, tick) for tick in ticks])

    def replace(self, key):
        """Android 0x4885d8 moves MathFunction and discards all optional metadata."""
        assert self.arm
        e = self.e
        old = self.field(key)
        assert all(e.rq(old + i) != HIGH for i in (24, 48, 72))
        assert e.u32(old + 96) == e.u32(old + 104) == 1
        candidate, buf = e.alloc(24), e.alloc(128)
        e.wr(buf, struct.pack('<Qd', 17, -0.25))
        e.wr(candidate, struct.pack('<3Q', 8, buf, 1))
        self.call(None, 0x4885d8, self.data, key, candidate)
        now = self.field(key)
        assert e.rd(now, 24) == struct.pack('<3Q', 8, buf, 1)
        assert all(e.rq(now + i) == HIGH for i in (24, 48, 72))
        assert e.u32(now + 96) == e.u32(now + 104) == 0
        return dict(op='replace', key=key, arg=-0.25, tokens=self.copies(key),
                    samples=[self.sample(key, t) for t in (0, 101, 168)])


def steps():
    yield 'read', 210, None, [0, MAX]
    yield 'set', 210, None, [0, 100]
    yield 'set', 210, '', [101]
    yield 'set', 210, 'x+0.5', [101]
    yield 'active', 210, 100, [99, 100, 101]
    for length in (0, 1, 29, 30, 31, 59, 60, 61, 214):
        last = 100 + length // 30
        ticks = sorted({0, 99, 100, 101, last, last + 1, last + 30, last + 59, last + 60, last + 61, MAX})
        yield 'points', 210, length, ticks
    yield 'set', 0, '-x', [101]
    yield 'points', 0, 30, [101]
    yield 'active', 0, 99, [99, 100, 101, 107, 108, 159, 160, 167, 168]
    yield 'read', 211, None, [101]
    yield 'read', 210, None, [100 + (1 << 32) // 30 + i for i in (0, 1, 2, 7, 8, 67, 68)]
    yield 'active', 210, None, [99, 101, 107]
    yield 'active', 210, MAX - 2, [MAX - 2, MAX - 1, MAX, 0]
    yield 'points', 210, None, [0, MAX]
    yield 'set', MAX, 'sin(x)', [0, 99]
    yield 'points', MAX, 1, [0, 99]
    yield 'active', MAX, 0, [0, 1, 30, 59, 60, 61, MAX]
    yield 'set', MAX, 'x', [0, 1, MAX]
    yield 'points', 210, 214, [MAX]
    yield 'active', 210, 100, [107, 108, 167, 168]


def main():
    write = fixture_mode(__doc__)
    linux, android = Functions(X86Client()), Functions(ArmClient())
    rows = []
    for op in steps():
        left, right = linux.step(*op), android.step(*op)
        assert left == right, (op, left, right)
        rows.append(left)
    rows.append(android.replace(210))
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
