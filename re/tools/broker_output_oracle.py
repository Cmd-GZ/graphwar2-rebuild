#!/usr/bin/env python3
"""Run both broker address branches with synthetic HTTP input, no network.

Replace the transport, clock and stdout. Run the original address parser,
the diagnostic formatter and the worker's selection and cleanup paths.
"""
import ipaddress
import json
import struct

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RCX

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle
from plane_state_oracle import GodotCalls

URL = b'https://graphwar.com/graphwar_II_ip.txt'


class Worker(GodotCalls):
    def __init__(self, vm):
        super().__init__(vm)
        self.hook(0x461680, 0x460c1c, self.get)
        self.hook(0x52f450, 0x4deecc, self.text)
        self.hook(0x8f40a0, 0x80b238, self.connect)
        self.hook(0x74b510, 0x6c30f8, self.now)
        self.hook(0x906630, 0x81a7fc, self.capture)
        # Transport and error values have no real external resources.
        for linux, android in ((0x45e5d0, 0x491e98), (0x45f0a0, 0x4931e4), (0x43c800, 0x4936cc)):
            self.hook(linux, android, lambda: None)
        for linux, android, name in ((0x502700, 0x3eb428, 'trim'), (0x92eaf0, 0x83f174, 'parse')):
            target = android if self.arm else linux
            self.uc.hook_add(UC_HOOK_CODE, lambda uc, pc, size, item: self.events.append(item),
                             name, begin=target, end=target)
        if not self.arm:
            assert vm.rq(0x9bbd50) == 0x52f450
            vm.trace(0x4581d0, self.before_resolve)
            vm.trace(0x437d04, self.after_resolve)

    def before_resolve(self, uc, pc):
        self.result = self.out()

    def after_resolve(self, uc, pc):
        self.discriminant = self.e.rd(self.result, 2)
        assert self.discriminant in (b'\0\0', b'\1\0', b'\2\0')

    def get(self):
        self.events.append('get')
        n = self.arg(1 if self.arm else 2)
        assert n == len(URL) and self.e.rd(self.arg(0 if self.arm else 1), n) == URL
        self.e.wq(self.out(), 3 if self.error == 'get' else 0)

    def text(self):
        self.events.append('text')
        if self.error == 'text':
            self.e.wr(self.out(), struct.pack('<3Q', 1 << 63, 0, 0))
            return
        raw = self.body.encode()
        p = self.e.alloc(len(raw) + 1)
        self.e.wr(p, raw + b'\0')
        self.e.wr(self.out(), struct.pack('<3Q', len(raw), p, len(raw)))

    def connect(self):
        self.events.append('connect')
        assert self.arg(1 if self.arm else 2) == 60
        assert (self.arg(2) if self.arm else self.uc.reg_read(UC_X86_REG_RCX)) == 0
        data = self.e.rd(self.arg(0 if self.arm else 1), 32)
        if self.discriminant is not None:
            assert self.e.rd(self.result, 32) == data
        if data[:2] == b'\0\0':
            host = str(ipaddress.IPv4Address(data[2:6]))
            port, = struct.unpack_from('<H', data, 6)
        else:
            assert data[:2] == b'\1\0'
            scope, port = struct.unpack_from('<IH', data, 24)
            zone = f'%{scope}' if scope else ''
            host = f'[{ipaddress.IPv6Address(data[4:20])}{zone}]'
        self.target = f'{host}:{port}'
        self.e.wr(self.out(), struct.pack('<2Q', 1, 0))

    def now(self):
        # Chrono NaiveDate field for 2026-01-01 plus seconds and nanoseconds.
        self.e.wr(self.out(), struct.pack('<3I', 0xfd401a, 0, 123000000))

    def capture(self):
        vm = self.e
        template, args = self.arg(0), self.arg(1)
        t, utc, msg, display = struct.unpack('<4Q', vm.rd(args, 32))
        cap, p, n = struct.unpack('<3Q', vm.rd(msg, 24))
        assert 0 < n <= cap < 4096
        data = vm.alloc(72 + n)
        vm.wr(data, struct.pack('<4Q', data + 32, utc, data + 48, display))
        vm.wr(data + 32, vm.rd(t, 12))
        vm.wr(data + 48, struct.pack('<3Q', cap, data + 72, n))
        vm.wr(data + 72, vm.rd(p, n))
        self.prints.append((template, data))

    def run(self, case):
        vm = self.e
        self.events, self.prints = [], []
        self.discriminant = self.target = self.result = None
        self.error, self.body = case.get('error'), case['body']
        arg, arc = vm.alloc(40), vm.alloc(128)
        vm.wq(arc, 2)
        vm.wq(arg + 32, arc)
        direct = 'override' in case
        if direct:
            vm.wr(arg, struct.pack('<H4BH', 0, 192, 0, 2, 44, 8081))
        else:
            vm.wr(arg, b'\2\0')
        vm.invoke(0x48e130 if self.arm else 0x437ce0, arg)
        assert vm.rq(arc) == 1
        assert self.events == [s for s in case['calls'] if s != 'resolve']
        assert self.target == case.get('target')
        if not self.arm:
            assert (self.discriminant is None) == direct
            assert (self.discriminant == b'\2\0') == (self.target is None)
        (template, args), = self.prints
        out = vm.alloc(24)
        if self.arm:
            vm.call(0x82fa28, (template, args), sret=out)
        else:
            vm.invoke(0x91ded0, out, template, args)
        cap, p, n = struct.unpack('<3Q', vm.rd(out, 24))
        assert 0 < n <= cap < 4096
        line = vm.rd(p, n).decode()
        return line


def records():
    linux, android = Worker(LinuxOracle()), Worker(AndroidOracle())
    cases = (ROOT / 'fixtures/broker_address_truth.jsonl').read_text().splitlines()
    for item in cases:
        case = json.loads(item)
        line = linux.run(case)
        other = android.run(case)
        assert line == other, (line, other)
        yield dict(case=case, line=line)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/broker_output_truth.jsonl', list(records()), write)
