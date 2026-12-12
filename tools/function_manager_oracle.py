#!/usr/bin/env python3
"""Run the seven Linux FunctionManager methods and the tag-35 history path.

Requires the private reference ELF and upstream analysis/emu.py. Only module
lookup, RandomState seeds, allocation and libc imports are supplied externally.
The ELF constructs both managers, parses expressions, updates the HashMap,
enqueues events, registers and invokes the weak subscriber, resolves soldier
ownership and grows the history Vec. The history input is the real deque,
never a Python reconstruction of FunctionInfo. The ELF also clones buffered
events onto the real deque with GraphwarEventQueue::send_buffer.

Run: .reference/venv/bin/python tools/function_manager_oracle.py --check
"""
import struct

from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RDX, UC_X86_REG_XMM0

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/function_manager_truth.jsonl'
NONE = 1 << 63
SID, PID = 367951, 367950  # replay 1782641987, tick 38877


class Oracle(LinuxOracle):
    def __init__(self):
        super().__init__()
        assert self.rq(0x9bac80) == 0x3d3530 and self.rq(0x9bac88) == 0x3d38f0
        assert self.rq(0x9baee0) == 0x3d3410 and self.rq(0x9baef8) == 0x3d3630
        assert self.rq(0x9bbd08) == 0x455a40
        assert self.rq(0x955050 + 0x20) == 0x3f1080
        self.queue = self.rc(0x40)
        self.wr(self.queue + 24, struct.pack('<7Q', 0, 8, 0, 0, 0, 8, 0))
        modules = self.rc(48)
        self.tick = self.rc(0x90)
        self.soldiers = self.rc(72)
        self.bind(0x46d040, self.tick)
        self.bind(0x46e580, self.soldiers)
        self.install_soldier()
        state = self.alloc(16)
        self.wr(state, struct.pack('<QQ', 1234, 5678))
        self.hook(0x45e360, lambda _: state)
        def random_keys(uc):
            uc.reg_write(UC_X86_REG_RDX, 45678)
            return 12345
        self.hook(self.rq(0x9ba798), random_keys)
        self.handler = self.alloc(56)
        self.wq(self.handler, self.queue)
        self.wr(self.handler + 8, self.rd(0x953228, 32))  # empty RawTable
        self.wr(self.handler + 40, struct.pack('<QQ', 123456, 123457))
        assert self.u32(0x9c10c0) == 1
        self.history = self.invoke(0x3f10a0, self.handler, self.queue, modules) + 24
        assert self.u32(0x9c10c0) == 2
        assert self.rq(self.history + 24) == self.history - 24
        assert self.rq(self.history + 32) == self.queue
        assert self.rq(self.history + 40) == modules
        outer, = self.buckets(self.handler + 8, 56)
        assert self.rq(outer) == 35
        inner, = self.buckets(outer + 8, 24)
        assert self.u32(inner) == 1 and self.rq(inner + 16) == 0x955050
        self.fm = self.invoke(0x5236e0, self.queue, modules) + 24
        self.data = self.rq(self.fm + 24) + 24
        self.out = self.alloc(24)
        self.calls = []
        self.clones = []
        self.trace(0x3e8a60, lambda _, addr: self.clones.append(addr))
        self.trace(0x3d3530, self.on_publish)
        for address in (0x3f1080, 0x3d2520, 0x3f0e40):
            self.trace(address, self.on_callback)

    def on_callback(self, uc, addr):
        rc = self.history - 24
        if addr == 0x3f1080:
            assert self.rq(rc) == 1 and self.rq(rc + 16) == 0
            self.weak_count = self.rq(rc + 8)
        elif addr == 0x3d2520:
            assert uc.reg_read(UC_X86_REG_RDI) == rc
            assert self.rq(rc) == 1 and self.rq(rc + 8) == self.weak_count + 1
        elif addr == 0x3f0e40:
            assert uc.reg_read(UC_X86_REG_RDI) == self.history
            assert self.rq(rc) == 2 and self.rq(rc + 16) == (1 << 64) - 1
        assert self.rq(self.queue + 16) == 0  # no outstanding RefCell borrow
        self.calls.append(addr)

    def bind(self, addr, ptr):
        def get_module(_):
            self.wq(ptr, self.rq(ptr) + 1)
            return ptr
        self.hook(addr, get_module)

    def install_soldier(self):
        # One legitimate bucket and fifteen empty ones. The original hash and
        # inlined owner lookup still run, including the miss for other IDs.
        key = self.alloc(4)
        self.wr(key, struct.pack('<I', SID))
        h = self.invoke(0x47dec0, self.soldiers + 0x50, key)
        idx = h & 15
        ctrl = self.alloc(160) + 128
        group = bytearray([255] * 16)
        group[idx] = h >> 57
        self.wr(ctrl, group * 2)
        self.wr(ctrl - (idx + 1) * 8, struct.pack('<II', SID, PID))
        self.wr(self.soldiers + 0x30, struct.pack('<QQQQ', ctrl, 15, 13, 1))

    def option_tick(self, addr):
        return self.u32(addr + 4) if self.u32(addr) else None

    def vector(self, addr, fmt):
        if self.rq(addr) == NONE:
            return None
        ptr, length = self.rq(addr + 8), self.rq(addr + 16)
        assert length <= self.rq(addr) and length < 10000
        return list(struct.iter_unpack(fmt, self.rd(ptr, length * struct.calcsize(fmt))))

    def string(self, addr):
        if self.rq(addr) == NONE:
            return None
        length = self.rq(addr + 16)
        assert length <= self.rq(addr) and length < 10000
        return self.rd(self.rq(addr + 8), length).decode()

    def text_arg(self, text):
        if text is None:
            return 0, 0
        raw = text.encode()
        ptr = self.alloc(len(raw))
        self.wr(ptr, raw)
        return ptr, len(raw)

    def buckets(self, table, stride):
        ctrl, mask = self.rq(table), self.rq(table + 8)
        assert mask < 128
        for i, byte in enumerate(self.rd(ctrl, mask + 1)):
            if byte < 128:
                yield ctrl - stride * (i + 1)

    def slot(self, sid):
        return next((p + 8 for p in self.buckets(self.data, 120) if self.u32(p) == sid), None)

    def state(self, sid):
        self.invoke(0x4565f0, self.out, self.fm, sid)
        text = self.string(self.out)
        self.invoke(0x455b60, self.out, self.fm, sid)
        tokens = self.vector(self.out, '<QQ')
        slot = self.slot(sid)
        if slot is None:
            assert text is None and tokens is None
            return None
        return dict(text=text, corrected=self.string(slot + 48),
                    tokens=[[tag, bits if tag == 17 else 0] for tag, bits in tokens],
                    points=self.vector(slot + 72, '<dd'),
                    updated=self.option_tick(slot + 96), active=self.option_tick(slot + 104))

    def event(self, ptr):
        tag = self.rq(ptr) - NONE
        if tag == 35:
            return [tag, self.u32(ptr + 56), self.string(ptr + 8), self.string(ptr + 32)]
        if tag == 36:
            return [tag, self.u32(ptr + 8), self.u32(ptr + 12)]
        if tag == 37:
            return [tag, self.u32(ptr + 32), *struct.unpack('<ddd', self.rd(ptr + 8, 24))]
        if tag == 33:
            return [tag, self.u32(ptr + 8)]
        raise ValueError(tag)

    def on_publish(self, uc, _):
        assert uc.reg_read(UC_X86_REG_RDI) == self.queue + 24
        if self.op == 'fire':
            return
        # Observe the point at which each setter enters the real add_event.
        assert self.u32(self.data - 8) == 1  # Mutex still locked
        slot = self.slot(self.sid)
        assert slot is not None
        self.at_publish = dict(points=self.vector(slot + 72, '<dd'),
                               active=self.option_tick(slot + 104),
                               updated=self.option_tick(slot + 96))

    def queued(self, staged=False):
        ptr = self.queue + (56 if staged else 24)
        cap, buf = self.rq(ptr), self.rq(ptr + 8)
        head = 0 if staged else self.rq(ptr + 16)
        length = self.rq(ptr + (16 if staged else 24))
        assert length <= cap
        return [self.event(buf + ((head + i) % cap) * 72) for i in range(length)]

    def step(self, op, *args):
        self.op = op
        self.at_publish = None
        row = {'do': [op, *args]}
        if op == 'pump':
            n = self.rq(self.history + 16)
            count = sum(e[0] == 35 for e in self.queued())
            rc = self.history - 24
            before_rc = self.rd(rc, 24)
            self.calls.clear()
            self.invoke(0x3d3630, self.handler)
            assert self.rd(rc, 24) == before_rc
            assert self.calls == [0x3f1080, 0x3d2520, 0x3f0e40] * count
            assert not self.queued()
            buf = self.rq(self.history + 8)
            row['appended'] = [[self.string(p), self.u32(p + 24), self.u32(p + 28)]
                               for p in range(buf + n * 32, buf + self.rq(self.history + 16) * 32, 32)]
            return row
        if op == 'buffer':
            self.wr(self.queue + 0x50, bytes([args[0]]))
            return row
        if op == 'send_buffer':
            before = self.queued()
            staged = self.queued(True)
            buffering = self.rd(self.queue + 0x50, 1)
            self.clones.clear()
            self.invoke(0x3d3410, self.queue + 24)
            assert len(self.clones) == len(staged)
            assert self.queued() == before + staged and not self.queued(True)
            assert self.rd(self.queue + 0x50, 1) == buffering
            row.update(queue=self.queued(), staged=[], buffering=bool(buffering[0]))
            return row
        self.sid = sid = args[0]
        if op == 'set':
            _, tick, raw, corrected = args
            self.wr(self.tick + 0x58, struct.pack('<I', tick))
            self.invoke(0x455e30, self.fm, sid, *self.text_arg(raw), *self.text_arg(corrected))
        elif op == 'points':
            pts = args[1]
            vec = self.alloc(24)
            if pts is None:
                self.wq(vec, NONE)
            else:
                buf = self.alloc(len(pts) * 16)
                self.wr(buf, b''.join(struct.pack('<dd', *p) for p in pts))
                self.wr(vec, struct.pack('<QQQ', len(pts), buf, len(pts)))
            self.invoke(0x456810, self.fm, sid, vec)
        elif op == 'active':
            self.invoke(0x456b80, self.fm, sid, int(args[1] is not None), args[1] or 0)
        elif op == 'fire':
            ev = self.alloc(72)
            self.wq(ev, NONE + 33)
            self.wq(ev + 8, sid)
            self.invoke(0x3d3530, self.queue + 24, ev)
        elif op == 'sample':
            for key, func in [('visible', 0x456df0), ('revealing', 0x456f80)]:
                self.invoke(func, self.out, self.fm, args[1])
                row[key] = sorted(i for (i,) in self.vector(self.out, '<I'))
            self.invoke(0x455a40, self.data, sid, args[1])
            row['fade_bits'] = self.uc.reg_read(UC_X86_REG_XMM0) & ((1 << 64) - 1)
            return row
        else:
            raise ValueError(op)
        assert self.u32(self.data - 8) == 0
        row['state'] = self.state(sid)
        row['queue'] = self.queued()
        row['staged'] = self.queued(True)
        row['at_publish'] = self.at_publish
        return row


def cases():
    # Replay 1782641987 supplies the two FunctionInfo texts, fire, endpoints
    # and active tick. The interior points, final y and edge cases are synthetic.
    yield 'active', SID, 7
    yield 'points', SID, [(0, 1)]
    yield 'sample', SID, 38877
    yield 'set', SID, 38877, 'sin(x)', None
    yield 'fire', SID
    yield 'set', SID, 38877, 'sin(x)', 'sin(x) - 6.101'
    yield 'points', SID, [(14.559477538378344, -7.013599396921556),
                          (11.0, -9.0), (8.746977538378527, -8.0)]
    yield 'active', SID, 38991
    yield 'pump',
    for d in [-1, 0, 1, 2, 59, 60, 61, 143165577, 1 << 31]:
        yield 'sample', SID, 38991 + d
    yield 'points', SID, [(-0.0, 3.0)]
    yield 'points', SID, []
    yield 'sample', SID, 38992
    yield 'points', SID, None
    yield 'sample', SID, 38992
    yield 'active', SID, None
    yield 'active', SID, 0
    yield 'points', SID, [(i, -i) for i in range(31)]
    yield 'pump',
    for tick in [0, 1, 2, 60, 61, 143165577, 1 << 31, 0xffffffff]:
        yield 'sample', SID, tick
    yield 'set', 42, 11, 'other', None
    yield 'active', 42, 0
    yield 'points', 42, [(i / 2.0, 1.0) for i in range(30)]
    yield 'set', 7, 11, 'other', None
    yield 'points', 7, [(0.5, 1.0)] * 32
    yield 'active', 7, 0
    yield 'active', 39, 0  # absent in nonempty map
    yield 'points', 39, [(2.5, 3.5)]
    for tick in [1, 2, 60, 61, 62]:
        yield 'sample', 42, tick
        yield 'sample', 7, tick
    yield 'pump',
    yield 'set', SID, 40000, '', ' + 3.333'
    yield 'set', SID, 40001, '', ''
    yield 'set', SID, 40002, 'x', ''
    yield 'set', SID, 40003, 'x', 'x'
    yield 'set', SID, 40004, 'x', 'x'
    yield 'set', SID, 40005, 'x', None
    yield 'pump',
    yield 'pump',
    yield 'set', 0xffffffff, 0xffffffff, 'other', 'x+1'
    yield 'points', 0xffffffff, [(1.0, 2.0)]
    yield 'active', 0xffffffff, 0xffffffff
    yield 'sample', 0xffffffff, 0
    yield 'sample', 0xffffffff, 0xffffffff
    yield 'pump',
    yield 'buffer', True
    yield 'set', SID, 12, 'π', '2*x'
    yield 'points', SID, [(1.5, -0.5), (2.5, 0.5)]
    yield 'active', SID, 23
    yield 'pump',  # staged events are invisible
    yield 'send_buffer',
    yield 'send_buffer',  # no duplicates
    yield 'set', SID, 13, 'π', 'x/2'
    yield 'pump',  # the first correction is already queued, the second still staged
    yield 'buffer', False
    yield 'set', SID, 14, 'π', 'x+1'
    yield 'send_buffer',  # append after main queue contents
    yield 'pump',


def main():
    write = fixture_mode(__doc__)
    oracle = Oracle()
    rows = [oracle.step(*args) for args in cases()]
    jsonl(OUT, rows, write)
    print(f'{sum(len(r.get("appended", [])) for r in rows)} history entries')


if __name__ == '__main__':
    main()
