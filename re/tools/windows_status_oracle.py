#!/usr/bin/env python3
"""Observe the Windows 2.0.60 broker status handler with no network listeners.

Retain both TCP handlers, VersionInfo parsing, client grouping, formatting,
routing, Response::from_string and the receive loop. Script tiny_http's listen,
try_recv and respond boundaries without opening any TCP or HTTP service.
"""
from collections import deque
import struct

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RSP

from linux_oracle import ROOT, fixture_mode, jsonl
from windows_broker_oracle import (
    B, HANDLER, PORT, Broker, Peer, address, failure, frame, version,
)
from windows_providers_oracle import HANDLER as PROVIDERS

OUT = ROOT / 'fixtures/windows_broker_status.jsonl'
OWNER = ('server_broker_http_handler', 'ServerBrokerHttpHandler')
PATH = '/graphwar_status'


class Unwrap(Exception):
    pass


class Status(Broker):
    def __init__(self):
        super().__init__()
        vm = self.vm
        self.http = vm.alloc(56)
        self.make = vm.method(OWNER, 'new', 0xe9360)
        self.process = vm.method(OWNER, 'process', 0xe95b0)
        self.provide = vm.method(PROVIDERS, 'accept_connections', 0x1ac130)
        self.accept_request = vm.method(HANDLER, 'accept_connections', 0x1ab660)
        self.read = vm.method(HANDLER, 'process', 0x1ac120)
        group = vm.method(HANDLER, 'get_clients_systems', 0x1ab9a0)
        self.providers = self.initialize(PROVIDERS, 0x1ac640, PORT+1)
        self.requests = self.initialize(HANDLER, 0x1abf30, PORT)
        self.pending = deque()
        self.fds = []
        vm.hook(B + 0xfb110, self.listen)
        vm.hook(B + 0x135f6d0, self.unwrap)
        vm.hook(B + 0x45f350, self.receive)
        vm.hook(B + 0xfb270, self.empty)
        vm.hook(B + 0xfb470, self.text)
        vm.uc.hook_add(UC_HOOK_CODE, self.systems, begin=group, end=group)

    def listen(self, out, value, *_):
        self.addresses.append(self.string(value))
        if self.busy:
            self.vm.wq(out, 2)
            self.vm.wq(out+8, 1)
        else:
            self.vm.wr(out, bytes(2)+bytes(range(2, 48)))
        return out

    def unwrap(self, msg, n, *_):
        assert self.vm.rd(msg, n) == b'called `Result::unwrap()` on an `Err` value'
        p = self.vm.rq(self.vm.uc.reg_read(UC_X86_REG_RSP) + 40)
        assert self.string_slot(p) == 'src/server_broker_http_handler.rs'
        assert struct.unpack('<II', self.vm.rd(p+16, 8)) == (12, 79)
        raise Unwrap()

    def string_slot(self, p):
        return self.vm.rd(self.vm.rq(p), self.vm.rq(p+8)).decode()

    def construct(self, port, busy):
        self.addresses, self.busy = [], busy
        self.vm.wr(self.http, b'\xcc'*56)
        try:
            self.vm.invoke(self.make, self.http, port)
            assert not busy
            assert self.vm.rd(self.http, 56) == bytes(2)+bytes(range(2, 48))+b'\xcc'*8
        except Unwrap:
            assert busy
        return dict(kind='new', port=port, addresses=self.addresses, unwrap=busy)

    def systems(self, uc, *_):
        assert uc.reg_read(self.vm.ARGS[1]) == self.requests
        self.groups += 1

    def receive(self, out, server, *_):
        assert server == self.http
        self.polls += 1
        vm = self.vm
        vm.wr(out, bytes(176))
        if not self.pending:
            vm.wq(out, 2)
        elif (path := self.pending.popleft()) is None:
            vm.wq(out, 3)
            vm.wq(out+8, failure('ConnectionReset'))
        else:
            raw = path.encode()
            ptr = vm.alloc(len(raw))
            vm.wr(ptr, raw)
            vm.wr(out+32, struct.pack('<QQQ', len(raw), ptr, len(raw)))
        return out

    def empty(self, request, p, *_):
        assert self.vm.rq(p+8) == self.vm.rq(p+48) == 0
        return self.response(request, p+56, None, '')

    def text(self, request, p, *_):
        assert self.vm.rq(p+80) == 1
        header = self.vm.rq(p+72)
        assert self.string(header).lower() == 'content-type'
        assert self.vm.rq(p+8) == self.vm.rq(p+48)
        return self.response(request, p+88, self.string(header+24), self.string(p+32))

    def response(self, request, status, mime, body):
        path = self.string(request+32)
        self.responses.append([path, int.from_bytes(self.vm.rd(status, 2), 'little'), mime, body])
        return failure('ConnectionReset') if len(self.responses) == self.send_error else 0

    def step(self, paths, providers=0, clients=0, reports=None, send_error=0):
        vm = self.vm
        for count, target in [(providers, self.providers), (clients, self.requests)]:
            if not count:
                continue
            for _ in range(count):
                fd = 80 + len(self.peers)
                self.peers[fd] = Peer(address(1000 + fd))
                self.accepts.append(fd)
                if target == self.requests:
                    self.fds.append(fd)
            if target == self.requests:
                vm.invoke(self.accept_request, vm.alloc(24), target)
            else:
                vm.invoke(self.provide, target)
            assert not self.accepts
        for idx, system in (reports or {}).items():
            self.peers[self.fds[idx]].input += frame(version(system).encode())
        vm.invoke(self.read, self.requests)
        self.pending.extend(paths)
        self.send_error = send_error
        self.responses, self.polls, self.groups = [], 0, 0
        vm.invoke(self.process, self.http, self.providers, self.requests)
        return dict(kind='process', providers=providers, clients=clients, reports=reports or {},
                    paths=paths, send_error=send_error, responses=self.responses, polls=self.polls,
                    queued=len(self.pending), groups=self.groups)

    def rows(self):
        yield self.construct(0, False)
        yield self.construct(65535, True)
        yield self.construct(42972, False)
        yield self.step([])
        yield self.step([PATH, '/', PATH+'/', PATH+'?q', '/Graphwar_status', PATH])
        yield self.step([PATH], providers=2, clients=5)
        yield self.step([PATH, PATH], reports={0: 'Windows', 2: 'Windows'}, send_error=1)
        yield self.step(['/status', PATH], reports={1: 'Linux', 3: '安卓'}, send_error=1)
        yield self.step([None, PATH], reports={0: 'Linux', 4: ''})
        yield self.step([], providers=1, clients=1)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(Status().rows()), write)
