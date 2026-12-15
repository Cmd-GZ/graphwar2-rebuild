#!/usr/bin/env python3
"""Exercise the original offline broker thread through its connect boundary.

Stub reqwest::blocking::{get, Response::text}, logging, and the socket operation.
Keep the original Option dispatch, trim, SocketAddr parser and thread lifetime.
"""
import ipaddress
import struct

from unicorn.x86_const import (
    UC_X86_REG_RCX as CX, UC_X86_REG_RDI as DI, UC_X86_REG_RDX as DX, UC_X86_REG_RSI as SI,
)

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl


class Directory(LinuxOracle):
    """Shared in-memory I/O at the request, response and connect boundaries."""

    def get(self, uc):
        self.events.append('get')
        self.row['url'] = self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()
        self.wr(uc.reg_read(DI), struct.pack('<I', 3 if self.row.get('error') == 'get' else 0))

    def text(self, uc):
        self.events.append('text')
        result = uc.reg_read(DI)
        if self.row.get('error') == 'text':
            self.wr(result, struct.pack('<3Q', 1 << 63, 0, 0))
            return
        raw = self.row['body'].encode()
        ptr = self.alloc(len(raw))
        if raw:
            self.wr(ptr, raw)
        self.wr(result, struct.pack('<3Q', len(raw), ptr, len(raw)))

    def record_target(self, uc):
        self.events.append('connect')
        raw = self.rd(uc.reg_read(SI), 32)
        if raw[:2] == b'\0\0':
            host = str(ipaddress.IPv4Address(raw[2:6]))
            port = struct.unpack_from('<H', raw, 6)[0]
        else:
            assert raw[:2] == b'\1\0'
            scope, port = struct.unpack_from('<IH', raw, 24)
            zone = f'%{scope}' if scope else ''
            host = f'[{ipaddress.IPv6Address(raw[4:20])}{zone}]'
        self.row.update(target=f'{host}:{port}', seconds=uc.reg_read(DX), nanos=uc.reg_read(CX))


class Broker(Directory):
    def __init__(self):
        super().__init__()
        self.hook(0x461680, self.get)
        self.hook(self.rq(0x9bbd50), self.text)
        self.hook(self.rq(0x9bafd0), self.connect)
        # No real reqwest Response/Error or io::Error was constructed.
        for addr in (0x45e5d0, 0x45f0a0, 0x43c800, self.rq(0x9ba768), self.rq(0x9ba770)):
            self.hook(addr, lambda _: None)
        self.hook(self.rq(0x9ba718), lambda uc: self.wr(uc.reg_read(DI), struct.pack('<3Q', 0, 1, 0)))
        self.trace(0x4581d0, lambda uc, pc: self.events.append('resolve'))
        self.trace(0x502700, lambda uc, pc: self.events.append('trim'))
        self.trace(self.rq(0x9ba618), lambda uc, pc: self.events.append('parse'))

    def connect(self, uc):
        self.record_target(uc)
        # Return an I/O error once the requested destination is captured.
        self.wr(uc.reg_read(DI), struct.pack('<2Q', 1, 0))

    def sample(self, body='', error=None, direct=False):
        self.events = []
        self.row = dict(body=body, calls=self.events)
        if error:
            self.row['error'] = error
        capture = self.alloc(40)
        arc = self.alloc(128)
        self.wq(arc, 2)
        self.wq(capture + 32, arc)
        if direct:
            self.row['override'] = '192.0.2.44:8081'
            self.wr(capture, struct.pack('<H4BH', 0, 192, 0, 2, 44, 8081))
        else:
            self.wr(capture, b'\2\0')
        self.invoke(0x437ce0, capture)
        assert self.rq(arc) == 1
        return self.row


def main():
    write = fixture_mode(__doc__)
    e = Broker()
    rows = [e.sample('192.0.2.99:1111', direct=True), e.sample(error='get'), e.sample(error='text')]
    for body in (
        '192.0.2.123:42970\n', ' \r\t198.51.100.2:80 \n', '\u3000[2001:db8::a]:65535\u2005',
        '[fe80::c%3]:9191', '[::1]:0', '', '127.0.0.1', 'example.org:42970',
        '1.2.3.4:65536', '192.0.2.1:69\n198.51.100.1:80', '::1:80', '192.0.2.7:8080\x00',
    ):
        rows.append(e.sample(body))
    jsonl(ROOT / 'fixtures/broker_address_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
