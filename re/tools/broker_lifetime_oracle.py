#!/usr/bin/env python3
"""Run both original backend broker slots, constructors and start/stop paths.

No networking. Supply a deterministic RandomState seed, capture spawn's
closure argument and substitute an inert JoinHandle. Run the vtable thunk with
the captured bytes. Mock thread setup, sockets, clock, version and event send.
"""
import struct

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RSP as SP, UC_X86_REG_RDX as DX
from unicorn.arm64_const import UC_ARM64_REG_X1

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle
from plane_state_oracle import GodotCalls


ABSENT = 1_000_000_000
SEEDS = (0x1234, 0x5678)
DIRECT = struct.pack('<H4BH', 0, 192, 0, 2, 44, 8081).ljust(32, b'\xa5')
V6 = struct.pack('<Hxx16sIIHxx', 1, bytes.fromhex('20010db8000000000000000000000044'), 3, 7, 8090)
DISCOVER = b'\x02\0'.ljust(32, b'\xcc')


class Lifetime(GodotCalls):
    def __init__(self, e):
        super().__init__(e)
        self.backend = e.alloc(0x270)
        self.slot = self.backend + 0x228
        self.input = e.alloc(32)
        self.tls = e.alloc(24)
        e.wr(self.tls, struct.pack('<3Q', *SEEDS, 1))
        self.hook(0x94ecd0, 0x4d4c10, lambda: self.tls)
        self.hook(0x439260, 0x48f2c4, self.spawn)
        self.hook(0x45fca0, 0x493bec, self.detach)
        if self.arm:
            assert e.imports[e.rq(0x8afc58)] == 'close'
        else:
            assert e.rq(0x9bac98) == 0x3c2530
            assert [e.rq(i) for i in range(0x9bbd58, 0x9bbd78, 8)] == [
                0x4585e0, 0x4586d0, 0x4587f0, 0x4588d0]
            assert e.imports.pop(e.rq(0x9ba980)).split('@')[0] == 'close'
        self.hook(0 if self.arm else e.rq(0x9ba980), 0x844d30, self.close)
        self.vtable = 0x857588 if self.arm else 0x955970
        assert list(struct.unpack('<3Q', e.rd(self.vtable + 8, 24))) == [
            0x50, 8, 0x491590 if self.arm else 0x43b210]
        self.hook(0x438750, 0x48dc84, lambda: None)  # std thread setup
        self.hook(0x8f40a0, 0x80b238, self.connect)
        self.hook(0x8f44f0, 0x80b674, self.nonblocking)
        self.hook(0x8f3a10, 0x80b0e0, self.now)
        self.hook(0x44e6f0, 0x3913e4, self.version)
        self.hook(0x3d89e0, 0x45c818, self.send)
        self.hook(0x43c800, 0x4936cc, lambda: None)  # no real event
        for linux, android, name in (
            (0x4585e0, 0x489d64, 'new'),
            (0x4587f0, 0x489fa8, 'start'),
            (0x4586d0, 0x489e50, 'stop'),
            (0x437ce0, 0x48e130, 'worker'),
            (0x43d4f0, 0x45f2e4, 'drop_slow'),
        ):
            p = android if self.arm else linux
            self.uc.hook_add(UC_HOOK_CODE, self.observe, name, begin=p, end=p)

    def observe(self, uc, pc, size, name):
        self.steps.append(name)
        if name == 'start':
            e = self.e
            slot = self.arg(0)
            assert slot != self.slot and e.rq(self.slot) == 0
            self.arc = e.rq(slot)
            assert e.rd(e.rq(slot + 8), 8) == b'\xff' * 8
            self.row['empty'] = list(struct.unpack('<3Q', e.rd(slot + 16, 24)))
            self.row['seeds'] = list(struct.unpack('<2Q', e.rd(slot + 40, 16)))
            self.row['new_arc'] = list(struct.unpack('<QQIB', e.rd(self.arc, 21)))
            self.row['nanos'] = self.nanos()
            self.created = e.rd(slot, 56)
        if name == 'worker':
            assert self.e.rd(self.arg(0), 40) == self.capture
        if name == 'stop':
            assert self.arg(0) == self.slot
        if name == 'drop_slow':
            assert self.e.rq(self.arc) == 0

    def nanos(self):
        return struct.unpack('<I', self.e.rd(self.arc + 32, 4))[0]

    def spawn(self):
        self.steps.append('spawn')
        e = self.e
        ptr = self.arg(5) if self.arm else e.rq(self.uc.reg_read(SP) + 8)
        assert e.rq(ptr + 32) == self.arc
        assert e.rd(ptr, 32) == e.rd(self.input, 32)
        self.capture = e.rd(ptr, 40)
        self.row['captured'] = e.rd(ptr, 32).hex()
        self.row['spawn_refs'] = e.rq(self.arc)
        e.wr(self.out(), struct.pack('<3Q', 11, 22, 33))

    def detach(self):
        assert self.e.rd(self.arg(0), 24) == struct.pack('<3Q', 11, 22, 33)
        self.steps.append('detach')

    def connect(self):
        self.steps.append('connect')
        assert self.e.rd(self.arg(0 if self.arm else 1), 32) == self.capture[:32]
        assert self.arg(1 if self.arm else 2) == 60
        self.e.wr(self.out(), struct.pack('<II', 0, 37))

    def nonblocking(self):
        assert self.e.rd(self.arg(0), 4) == struct.pack('<I', 37)
        assert self.arg(1) == 1
        self.steps.append('nonblocking')
        return 0

    def now(self):
        self.uc.reg_write(UC_ARM64_REG_X1 if self.arm else DX, 451)
        return 98765

    def version(self):
        self.e.wr(self.out(), struct.pack('<3Q', 6, self.input, 6))
        self.e.wr(self.input, b'2.0.60')

    def send(self):
        assert self.e.rd(self.arg(0), 4) == struct.pack('<I', 37)
        assert self.nanos() == ABSENT
        self.steps.append('send')
        return 0

    def close(self):
        self.steps.append('close')
        self.row['fd'] = self.arg(0)
        assert self.nanos() != ABSENT
        self.row['locked'] = bool(self.e.rq(self.arc + 16) & 0xffffffff)
        return 0

    def run(self, action, address=None, completed=False, connected=False):
        e = self.e
        self.steps = []
        self.row = dict(action=action, steps=self.steps)
        if action == 'start':
            e.wr(self.input, address)
            e.invoke(0x4077bc if self.arm else 0x515500, self.backend, self.input)
            assert e.rd(self.slot, 56) == self.created
        elif action == 'worker':
            packet = e.alloc(48)
            e.wq(packet, 2)
            thunk = e.alloc(80)
            e.wq(thunk + 32, packet)
            e.wr(thunk + 40, self.capture)
            e.invoke(e.rq(self.vtable + 24), thunk)
            assert e.rq(packet) == 1
            if e.rq(self.slot):
                assert e.rq(self.arc) == 1 and self.nanos() == 451
                assert e.rq(self.arc + 24) == 98765
                assert e.rd(self.arc + 40, 32) == self.capture[:32]
                self.row['address'] = e.rd(self.arc + 40, 32).hex()
                self.row['fd'] = struct.unpack('<I', e.rd(self.arc + 72, 4))[0]
        else:
            if completed:
                assert e.rq(self.arc) == 2
                e.wq(self.arc, 1)  # worker released its reference
            if connected:
                e.wr(self.arc + 32, struct.pack('<I', 451))
                e.wr(self.arc + 72, struct.pack('<I', 37))
            e.invoke(0x4074f8 if self.arm else 0x5151b0, self.backend)
            assert e.rq(self.slot) == 0
            if self.steps and 'drop_slow' not in self.steps:
                assert self.nanos() == ABSENT
                assert e.rq(self.arc + 16) & 0xffffffff == 0
                self.row['remaining'] = e.rq(self.arc)
        self.row['installed'] = bool(e.rq(self.slot))
        self.row['seed_counter'] = e.rq(self.tls)
        return self.row

    def rows(self):
        yield self.run('stop')
        yield self.run('start', DIRECT)
        yield self.run('start', DISCOVER)
        yield self.run('stop')
        yield self.run('stop')
        yield self.run('start', DISCOVER)
        yield self.run('stop', completed=True)
        for address in (DIRECT, V6):
            yield self.run('start', address)
            yield self.run('worker')
            yield self.run('stop')
        yield self.run('start', DIRECT)
        yield self.run('stop')
        yield self.run('worker')
        yield self.run('start', DISCOVER)
        yield self.run('stop', connected=True)


def main():
    write = fixture_mode(__doc__)
    rows = list(Lifetime(LinuxOracle()).rows())
    android = list(Lifetime(AndroidOracle()).rows())
    assert rows == android
    jsonl(ROOT / 'fixtures/broker_lifetime_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
