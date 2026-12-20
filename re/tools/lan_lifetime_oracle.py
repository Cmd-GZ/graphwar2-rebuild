#!/usr/bin/env python3
"""Exercise the supplied Linux and Android LAN slots and packet paths.

No network or Godot calls. Mock clock, RandomState, std UDP I/O and libc.
Run original address parsing, GameInfo setter and serde, HashMap, timeout
comparisons, socket replacement, backend install and drop instructions.
"""
from ipaddress import ip_address
import struct

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RCX, UC_X86_REG_RDX
from unicorn.arm64_const import UC_ARM64_REG_X1

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle
from plane_state_oracle import GodotCalls
from room_lookup_oracle import socket


NS = 1_000_000_000
EMPTY = (1 << 63) + 1
NO_INFO = 1 << 63
PORT = 42968


def address(b):
    family, = struct.unpack_from('<H', b)
    if family == 0:
        raw, port = struct.unpack_from('<4sH', b, 2)
        return [str(ip_address(raw)), port, 0, 0]
    assert family == 1
    raw, flow, scope, port = struct.unpack_from('<16sIIH', b, 4)
    return [str(ip_address(raw)), port, flow, scope]


class Lan(GodotCalls):
    def __init__(self, e):
        super().__init__(e)
        self.backend = e.alloc(0x270)
        self.slot = self.backend + 0x110
        e.wq(self.slot, EMPTY)
        tls = e.alloc(24)
        e.wr(tls, struct.pack('<3Q', 0x1234, 0x5678, 1))
        self.hook(0x94ecd0, 0x4d4c10, lambda: tls)
        if self.arm:
            assert e.imports[e.rq(0x8afc58)] == 'close'
        else:
            assert e.rq(0x9bac98) == 0x3c2530
            assert (e.rq(0x9bbd18), e.rq(0x9bbd28)) == (0x457480, 0x457600)
            assert e.imports.pop(e.rq(0x9ba980)).split('@')[0] == 'close'
        self.hook(0 if self.arm else e.rq(0x9ba980), 0x844d30, self.close)
        self.hook(0x8f3a10, 0x80b0e0, self.now)
        self.hook(0x90afe0, 0x81d360, self.bind)
        self.hook(0x8f4610, 0x80b7bc, self.join)
        self.hook(0x8f44f0, 0x80b674, self.nonblocking)
        self.hook(0x8f46f0, 0x80b8c8, self.recv)
        self.hook(0x9026a0, 0x81678c, self.send)
        for linux, android, name in (
            (0x457480, 0x3de064, 'new'),
            (0x457600, 0x3de19c, 'start'),
        ):
            p = android if self.arm else linux
            self.uc.hook_add(UC_HOOK_CODE, self.trace, name, begin=p, end=p)
        imports = {'clock_gettime': self.clock, 'write': self.stdout,
                   'strerror_r': self.strerror, '__xpg_strerror_r': self.strerror,
                   'strlen': lambda: self.e.rd(self.arg(0), 128).index(0)}
        for p, name in e.imports.copy().items():
            if name in imports:
                e.imports.pop(p)
                self.hook(p, p, imports[name])
        self.fd = 37
        self.t = 0
        self.steps = []
        self.fail = ''
        self.queue = []

    def trace(self, uc, pc, size, name):
        self.steps.append(name)

    def second(self, value):
        self.uc.reg_write(UC_ARM64_REG_X1 if self.arm else UC_X86_REG_RDX, value)

    def now(self):
        self.second(self.t % NS)
        return 100 + self.t // NS

    def clock(self):
        self.e.wr(self.arg(1), struct.pack('<QQ', 100 + self.t // NS, self.t % NS))
        return 0

    def strerror(self):
        message = b'Bad file descriptor\0'
        assert self.arg(0) == 9 and self.arg(2) >= len(message)
        self.e.wr(self.arg(1), message)
        return 0

    def stdout(self):
        assert self.arg(0) == 1
        data = self.e.rd(self.arg(1), self.arg(2))
        self.steps.append(['stdout', data.decode()])
        return len(data)

    def time(self, p):
        sec, nano = struct.unpack('<QI', self.e.rd(p, 12))
        return (sec - 100) * NS + nano

    def int(self, p):
        return struct.unpack('<i', self.e.rd(p, 4))[0]

    def bind(self):
        a = address(self.e.rd(self.arg(0 if self.arm else 1), 32))
        self.steps.append(['bind', *a])
        result = struct.pack('<QQ', 1, self.error(98)) if self.fail == 'bind' else (
            struct.pack('<II', 0, self.fd))
        self.e.wr(self.out(), result)

    @staticmethod
    def error(errno):
        return (errno << 32) | 2

    def close(self):
        self.steps.append(['close', self.arg(0)])
        return 0

    def join(self):
        ip = str(ip_address(self.e.rd(self.arg(1), 16)))
        self.steps.append(['join', self.int(self.arg(0)), ip, self.arg(2)])
        return self.error(19) if self.fail == 'join' else 0

    def nonblocking(self):
        self.steps.append(['nonblocking', self.int(self.arg(0)), self.arg(1)])
        return self.error(9) if self.fail == 'nonblocking' else 0

    def recv(self):
        if self.arm:
            fd, data, length = self.arg(0), self.arg(1), self.arg(2)
        else:
            fd, data, length = self.arg(1), self.arg(2), self.uc.reg_read(UC_X86_REG_RCX)
        self.steps.append(['recv', self.int(fd), length])
        if self.queue:
            src, buf = self.queue.pop(0)
            buf = buf[:length]
            self.e.wr(data, buf)
            self.e.wr(self.out(), struct.pack('<Q', len(buf)) + socket(*src))
        else:
            err = self.error(9 if self.fail == 'recv' else 11)
            self.e.wr(self.out(), struct.pack('<QH', err, 2))

    def send(self):
        p = self.arg(3) if self.arm else self.uc.reg_read(UC_X86_REG_RCX)
        data = self.e.rd(self.arg(1), self.arg(2))
        self.steps.append(['send', self.int(self.arg(0)), address(self.e.rd(p, 32)), data.decode()])
        if self.fail == 'send':
            self.second(self.error(101))
            return 1
        self.second(len(data))
        return 0

    def start(self, port):
        self.e.invoke(0x407220 if self.arm else 0x514ea0, self.backend, port)

    def tick(self):
        self.e.invoke(0x3de310 if self.arm else 0x457790, self.slot)

    def stop(self):
        self.e.invoke(0x407068 if self.arm else 0x514d20, self.backend)

    def set_info(self, name='LAN'):
        import emu
        import crossarch_emu as a64

        e = self.e
        info = e.alloc(24)
        raw = name.encode()
        p = e.alloc(len(raw))
        e.wr(p, raw)
        e.wr(info, struct.pack('<3Q', len(raw), p, len(raw)))
        args = (self.slot, info, 1, 2, 35245, 1, 0, 1, 2, 1)
        if self.arm:
            sp = (a64.STACK + a64.STACK_SZ - 0x2000) & -16
            e.wr(sp, struct.pack('<2Q', *args[8:]))
            e.invoke(0x3ddeb4, *args[:8])
        else:
            sp = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
            e.wr(sp + 8, struct.pack('<4Q', *args[6:]))
            e.invoke(0x4572c0, *args[:6])

    def dump(self):
        e, p = self.e, self.slot
        if e.rq(p) == EMPTY:
            return None
        games = []
        for k in e.buckets(p + 0x78, 120):
            name = e.rd(e.rq(k + 40), e.rq(k + 48)).decode()
            assert e.invoke(0x3ddce8 if self.arm else 0x457110, p, k) == k + 32
            games.append([address(e.rd(k, 32)), name, address(e.rd(k + 56, 32)),
                          self.time(k + 104)])
        assert len(games) == e.rq(p + 0x90)
        return dict(port=self.int(p + 0xbc) & 0xffff, target=address(e.rd(p + 0x58, 32)),
                    fd=self.int(p + 0xb8), last=self.time(p + 0x48),
                    room=e.rq(p) != NO_INFO, games=sorted(games))

    def run(self, action, value=None, fail='', at=None, packets=()):
        if at is not None:
            assert at >= self.t
            self.t = at
        self.fail = fail
        self.steps = []
        row = dict(action=action, at=self.t)
        if fail:
            row['fail'] = fail
        if value is not None:
            row['value'] = value
        if packets:
            row['push'] = [[address(socket(*src)), data.hex()] for src, data in packets]
            self.queue.extend(packets)
        if action == 'start':
            self.start(value)
        elif action == 'set':
            self.set_info(value)
        elif action == 'rebind':
            self.fd += 1
            self.e.invoke(0x3de19c if self.arm else 0x457600, self.slot)
        elif action == 'process':
            self.tick()
        else:
            assert action == 'stop'
            self.stop()
        row.update(steps=self.steps, after=self.dump(), pending=len(self.queue))
        return row

    def rows(self):
        yield self.run('stop')
        yield self.run('start', PORT, 'bind')
        yield self.run('start', 17000)
        yield self.run('process', at=2 * NS)
        yield self.run('stop')
        yield self.run('start', 0, 'join')
        yield self.run('rebind', fail='nonblocking')
        yield self.run('rebind', fail='bind')
        yield self.run('stop')
        yield self.run('start', PORT, at=3 * NS)
        yield self.run('start', PORT + 1)
        yield self.run('set', 'LAN')
        yield self.run('process', at=4 * NS)
        first = self.run('process', at=4 * NS + 1)
        yield first
        raw = first['steps'][-1][-1].encode()
        yield self.run('set', '局域网 "2"')
        yield self.run('process', fail='send', at=5 * NS + 2)
        yield self.run('process', at=6 * NS + 2)
        v6 = ('fe80::1', 42968, 17, 7)
        mapped = ('::ffff:192.0.2.1', 42968)
        v4 = ('192.0.2.1', 42968)
        yield self.run('process', at=7 * NS, packets=[
            (v6, raw), (mapped, raw), (v4, raw + b'\n')])
        yield self.run('process', at=7 * NS + 1)
        yield self.run('process', at=7 * NS + 2)
        yield self.run('process', packets=[(v4, b'\xff'), (v4, b'{'),
                                          (v4, b'\xc2\xa0' + raw), (v4, raw + raw)])
        for _ in range(3):
            yield self.run('process')
        yield self.run('process', at=17 * NS - 1)
        changed = raw.replace(b'LAN', b'Refresh').replace(b'[::1]:35245', b'192.0.2.77:19000')
        yield self.run('process', at=17 * NS, packets=[(v6, changed)])
        yield self.run('process', at=17 * NS + 1)
        yield self.run('process', at=17 * NS + 2)
        yield self.run('process', at=27 * NS, fail='recv')
        yield self.run('process', at=28 * NS)
        yield self.run('start', PORT)
        yield self.run('stop')
        yield self.run('start', PORT)
        yield self.run('process', at=33 * NS)
        yield self.run('set', 'Late')
        yield self.run('process')
        yield self.run('stop')
        yield self.run('stop')


def serialization_failure(vm):
    """Force a serializer error and intercept only the opaque error's drop."""
    lan = Lan(vm)
    lan.run('start', PORT)
    lan.run('set', 'LAN')
    opaque = vm.alloc(64)

    def fail():
        lan.steps.append('serialize')
        return opaque

    def drop():
        assert lan.arg(0) == NO_INFO and lan.arg(1) == opaque
        lan.steps.append('drop-error')

    lan.hook(0x5060d0, 0x46b210, fail)
    lan.hook(0x45eb10, 0x3ea804, drop)
    row = lan.run('process', at=NS + 1)
    msg = ('[1970-01-01 00:01:41.000000001 UTC] src/graphwar_lan_broadcaster_v6.rs:126'
           ' - Failed to serialize game info.\n')
    assert row['steps'] == [['recv', 37, 1000], 'serialize', ['stdout', msg], 'drop-error']
    assert row['after']['last'] == NS + 1 and row['after']['fd'] == 37
    return row


def main():
    write = fixture_mode(__doc__)
    rows = list(Lan(LinuxOracle()).rows())
    android = list(Lan(AndroidOracle()).rows())
    assert rows == android
    logs = [(row, step) for row in rows for step in row['steps'] if step[0] == 'stdout']
    assert len(logs) == 4
    assert [s[0] for s in logs[-1][0]['steps']] == ['recv', 'stdout', 'close']
    assert serialization_failure(LinuxOracle()) == serialization_failure(AndroidOracle())
    print('Linux/Android: four stdout writes, plus one injected serializer error per image')
    jsonl(ROOT / 'fixtures/lan_lifetime_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
