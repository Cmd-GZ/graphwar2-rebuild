#!/usr/bin/env python3
"""Run the Linux and Android soldier table paths against the same input operations.

The initial table and queue are empty. The Linux create-a-soldier path
inlines the notification, so we run its native insert (0x474b65 call)
and verify notifications on Android. Both images execute their full
snapshot, lookup and removal routines without intercepted game calls.
"""

import struct

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, MAGIC, a64c


class Table:
    def __init__(self, emu):
        self.e = e = emu
        self.android = isinstance(e, AndroidOracle)
        self.queue = e.rc(64)
        e.wr(self.queue + 24, struct.pack('<7Q', 0, 8, 0, 0, 0, 8, 0))
        self.m = e.rc(72) + 24
        e.wr(self.m, struct.pack('<QQQ', self.m - 24, self.queue, 2**64 - 1))
        e.wr(self.m + 24, e.rd(e.module_container() + 24, 48))
        self.result = e.alloc(24)
        self.request = e.alloc(72)
        self.seen = 0

    def rq(self, addr):
        return self.e.rq(addr)

    def event(self, p):
        tag = self.e.rq(p) ^ (1 << 63)
        assert tag in (14, 15)
        return [tag, *struct.unpack('<II' if tag == 15 else '<I', self.e.rd(p + 8, 8 if tag == 15 else 4))]

    def take(self):
        assert self.e.rq(self.queue + 16) == 0
        events = LinuxOracle.queued(self)
        result, self.seen = events[self.seen:], len(events)
        return result

    def add(self, soldier, owner):
        if self.android:
            self.e.invoke(0x49d2fc, self.m, soldier, owner)
            assert self.take() == [[15, soldier, owner]]
        else:
            self.e.invoke(0x442330, self.m + 24, soldier, owner)

    def owned(self, owner):
        e, result = self.e, self.result
        e.wr(result, b'\xcc' * 24)
        if self.android:
            e.call(0x49d478, (self.m, owner), sret=result, max_steps=1000000)
            assert e.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC
        else:
            assert e.invoke(0x455660, result, self.m, owner) == result
        cap, ptr, n = struct.unpack('<QQQ', e.rd(result, 24))
        assert n <= cap < 128
        return list(struct.unpack('<' + 'I' * n, e.rd(ptr, 4*n))) if n else []

    def snapshot(self, owners):
        e = self.e
        e.invoke(0x49d38c if self.android else 0x455570, self.m)
        rows = [list(struct.unpack('<II', e.rd(p, 8))) for p in e.buckets(self.m + 24, 8)]
        assert len(rows) == e.rq(self.m + 48)
        assert self.take() == [[15, *row] for row in rows]
        query = [[owner, self.owned(owner)] for owner in owners]
        assert query == [[owner, [s for s, p in rows if p == owner]] for owner in owners]
        return dict(rows=rows, query=query)

    def remove(self, entity):
        self.e.wr(self.request, struct.pack('<QI', (1 << 63) | 14, entity))
        # Observe the retain specialization, including empty and absent keys.
        target = 0x468224 if self.android else 0x444fd0
        args = ((a64c.UC_ARM64_REG_X0, a64c.UC_ARM64_REG_X1, a64c.UC_ARM64_REG_X2)
                if self.android else (UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX))
        seen = []

        def visit(u, pc, size, data):
            owners, id_ptr, sender = map(u.reg_read, args)
            seen.append((owners, self.e.rd(id_ptr, 4), sender, self.e.rq(sender)))

        hook = self.e.uc.hook_add(UC_HOOK_CODE, visit, begin=target, end=target)
        try:
            self.e.invoke(0x49d4d4 if self.android else 0x4556d0, self.m, self.request)
        finally:
            self.e.uc.hook_del(hook)
        assert seen == [(self.m + 24, struct.pack('<I', entity), self.m + 8, self.queue)]
        return self.take()


def run(emu, pairs, removals):
    t = Table(emu)
    for sid, owner in pairs:
        t.add(sid, owner)
    owners = sorted({p for _, p in pairs} | {99})
    initial = state = t.snapshot(owners)
    steps = []
    for entity in removals:
        events = t.remove(entity)
        after = t.snapshot(owners)
        assert events == [[14, s] for s, p in state['rows'] if p == entity]
        assert after['rows'] == [[s, p] for s, p in state['rows'] if p != entity and s != entity]
        state = after
        steps.append(dict(entity=entity, events=events, after=after))
    return dict(initial=initial, steps=steps)


def rows():
    x, a = LinuxOracle(), AndroidOracle()
    for pairs, removals in [
        ([], [1]),
        ([(10, 1), (11, 1), (12, 2)], [10, 1, 11, 1]),
        ([(10, 1), (11, 1), (12, 2), (13, 10)], [10, 13, 1]),
        ([(10, 1), (11, 1), (12, 2), (10, 2)], [99, 2, 11]),
        ([(1, 1), (2, 1), (3, 2)], [1, 1, 2]),
        ([(0xffffffff, 2), (99, 0), (0, 0xffffffff)], [0, 0xffffffff]),
        ([(s, 1 + s % 3) for s in range(100, 143)], [107, 1, 3, 2]),
    ]:
        linux, android = run(x, pairs, removals), run(a, pairs, removals)
        yield dict(add=pairs, linux=linux, android=android)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/soldier_manager_truth.jsonl', list(rows()), write)
