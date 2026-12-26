#!/usr/bin/env python3
"""Room-provider half of the supplied Windows 2.0.60 directory.

Run real provider and handler constructors, accept/process loops, both maps and
borrowed full snapshots. No real sockets. Advance an exact nanosecond clock.
"""
import ipaddress
import json
import struct

from linux_oracle import _require, ROOT, fixture_mode, jsonl
from windows_broker_oracle import (
    B, HIGH, NOW, PORT, PROVIDER, Broker, NEXT_ID, Peer, address, frame, info, version,
)

HANDLER = ('server_broker_room_provider_handler', 'ServerBrokerRoomProviderHandler')
SERVER = (PROVIDER[0], PROVIDER[1] + 'Server')
OUT = ROOT / 'fixtures/windows_broker_providers.jsonl'
HEARTBEAT = '{"GameHeartbeat":{}}'
SECOND = 1_000_000_000


def removed(addr):
    return json.dumps({'GameRemoved': dict(game_address=addr)}, separators=(',', ':'))


def socket(ip, port):
    packed = ipaddress.ip_address(ip).packed
    return struct.pack('<H4sH24x', 0, packed, port) if len(packed) == 4 else address(port, packed)


class Providers(Broker):
    def __init__(self):
        super().__init__()
        vm = self.vm
        self.elapsed_calls = []
        self.ns = 0
        vm.hook(B + 0x12f2ea0, self.elapsed)
        vm.method(SERVER, 'new', 0x19e8f0)
        vm.method(SERVER, 'process', 0x19eb20)
        self.admit = vm.method(HANDLER, 'accept_connections', 0x1ac130)
        self.full = vm.method(HANDLER, 'get_full_info_events', 0x1ac490)
        self.poll = vm.method(HANDLER, 'process', 0x1ac790)
        self.obj = self.initialize(HANDLER, 0x1ac640, PORT+1)
        _require(vm.rd(self.obj + 56, 2) == struct.pack('<H', PORT+1))
        self.vec = vm.alloc(24)

    def read_address(self, p):
        vm = self.vm
        tag = vm.rd(p, 2)
        if tag == b'\0\0':
            ip, port = struct.unpack('<2x4sH', vm.rd(p, 8))
            return f'{ipaddress.ip_address(ip)}:{port}'
        _require(tag == b'\1\0')
        ip, flow, scope, port = struct.unpack('<4x16sIIH', vm.rd(p, 30))
        _require(not flow and not scope)
        return f'[{ipaddress.ip_address(ip)}]:{port}'

    def instant(self, p):
        return (self.vm.rq(p) - NOW[0])*SECOND + self.u32(p + 8) - NOW[1]

    def elapsed(self, p, *_):
        n = self.ns - self.instant(p)
        _require(n >= 0)
        self.elapsed_calls.append(n)
        return divmod(n, SECOND)

    def events(self, refs=False):
        vm = self.vm
        size, data, n = struct.unpack('<3Q', vm.rd(self.vec, 24))
        _require(n <= size < HIGH and n < 200)
        if refs:
            return [vm.rq(data + 8*i) for i in range(n)]
        return [self.serialized(data + 72*i) for i in range(n)]

    def step(self, *, accept=None, advance=0, feed=None, end=None):
        vm = self.vm
        self.ns += advance
        self.time = divmod(NOW[0]*SECOND + NOW[1] + self.ns, SECOND)
        self.elapsed_calls.clear()
        if accept is not None:
            _require(not feed and not end)
            self.accepts = list(accept)
            for k, ip in accept.items():
                _require(k not in self.peers)
                self.peers[k] = Peer(socket(ip, 1000+k))
            next_id = self.u32(NEXT_ID)
            vm.invoke(self.admit, self.obj)
            _require(not self.accepts)
            _require(self.u32(NEXT_ID) == next_id + len(accept))
            delta = []
        else:
            for k, data in (feed or {}).items():
                self.peers[k].input += bytes.fromhex(data)
            for k, how in (end or {}).items():
                self.peers[k].end = how
            vm.invoke(self.poll, self.vec, self.obj)
            delta = self.events()

        connections = {}
        stored = {}
        for pair in self.entries(self.obj + 8, 136):
            key, provider = self.u32(pair), pair + 8
            handle = vm.rq(provider + 48)
            _require(vm.rd(provider + 104, 17) == b'\1' + bytes(15) + b'\1')
            connections[key] = [handle, self.read_address(provider + 16), self.instant(provider)]
            for p in self.entries(provider + 56, 104):
                addr = self.read_address(p)
                value = self.serialized(p + 32)
                _require(json.loads(value)['GameInfo']['game_info']['address'] == addr)
                stored[p+32] = [key, addr, value]
        _require(sorted(c[0] for c in connections.values()) == sorted(
            k for k, stream in self.peers.items() if not stream.closed))
        vm.invoke(self.full, self.vec, self.obj)
        pointers = self.events(refs=True)
        _require(sorted(pointers) == sorted(stored))
        return dict(accept=accept, ns=self.ns, feed=feed or {}, end=end or {},
                    connections=dict(sorted(connections.items())), delta=delta,
                    full=[stored[p] for p in pointers],
                    unread={k: len(s.input) for k, s in self.peers.items() if s.input},
                    elapsed_ns=sorted(self.elapsed_calls))

    def rows(self):
        def packets(*events):
            return b''.join(frame(event.encode()) for event in events).hex()

        a, b = '[::1]:1111', '[::1]:2222'
        first, second, last = info('A', a), info('B', b), info('C', a, 'EndingGame')
        yield self.step(accept={})
        yield self.step(accept={70: '::ffff:192.0.2.1', 71: '2001:db8::1', 72: '127.0.0.1',
                                73: '::192.0.2.33', 74: '192.0.2.1'})
        yield self.step(feed={70: packets(first, second, last), 71: packets(second),
                              72: packets(version('windows'), HEARTBEAT, first),
                              73: packets(first), 74: packets(info('另一间', a))}, advance=SECOND)
        yield self.step(feed={70: packets(first, first, info('v4', '127.0.0.1:3000'),
                                           info('mapped', '[::ffff:127.0.0.1]:3000')),
                              71: packets(info('external', '203.0.113.12:3456'), info('any', '[::]:4080')),
                              73: packets(removed(b), removed(a), removed(a))}, advance=10*SECOND)
        yield self.step(feed={71: packets(HEARTBEAT), 72: packets('x', second),
                              73: packets(HEARTBEAT)[:2]}, advance=49*SECOND)
        yield self.step(feed={70: packets(last), 73: packets(HEARTBEAT)[2:]},
                        end={74: 'ConnectionReset'}, advance=1)
        yield self.step(feed={71: packets(first, removed(b), second), 72: packets(removed(a))},
                        end={71: 'EOF'}, advance=SECOND-1)
        yield self.step(advance=1)
        yield self.step(advance=59*SECOND)
        yield self.step(advance=1)
        yield self.step(accept={75: '::1', 76: '::ffff:192.0.2.2', 77: '192.0.2.2'})
        yield self.step(feed={75: packets(first), 76: packets(info('L', a)), 77: packets(info('R', a))})
        yield self.step(end={76: 'EOF'})
        yield self.step(feed={75: packets(second)[:-2], 77: packets(HEARTBEAT)}, advance=60*SECOND)
        yield self.step(advance=1)
        yield self.step(advance=60*SECOND)
        _require(all(peer.closed for peer in self.peers.values()))


def main():
    write = fixture_mode(__doc__)
    rows = list(Providers().rows())
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
