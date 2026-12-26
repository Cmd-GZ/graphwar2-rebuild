#!/usr/bin/env python3
"""Run the supplied Windows directory code with in-memory TCP streams.

Keep the real bind/accept policy, both layers of framing, event codecs, and
hash maps. Only the OS-facing socket calls, clocks, hash seeds, stdout and
allocator are scripted. No directory lookup, real listener or remote peer.
"""
from dataclasses import dataclass, field
import json
import struct

from broker_events_oracle import info
from linux_oracle import _require, ROOT, fixture_mode, jsonl
from stream_buffer_oracle import Buffer, HIGH, KINDS, frame
from windows_pe_check import IMAGE_BASE as B

OUT = ROOT / 'fixtures/windows_broker_requests.jsonl'
REQUEST = ('server_broker_request_connection', 'ServerBrokerRequestConnection')
HANDLER = ('server_broker_room_request_handler', 'ServerBrokerRoomRequestHandler')
PROVIDER = ('server_broker_provider_connection', 'ServerBrokerProviderConnection')
NEXT_ID = B + 0x14b7a70
FD = 61
PORT = 42970
NOW = (34321, 7890)


def version(system, build='2.0.60'):
    return json.dumps({'VersionInfo': dict(version=build, system=system)},
                      ensure_ascii=False, separators=(',', ':'))


def address(port, packed=b'\x00'*15 + b'\x01'):
    _require(len(packed) == 16)
    return struct.pack('<H2x16sIIH2x', 1, packed, 0, 0, port)


def failure(name):
    return (KINDS[name] << 32) | 3


@dataclass
class Peer:
    addr: bytes
    input: bytes = b''
    output: bytearray = field(default_factory=bytearray)
    end: str = 'WouldBlock'
    writes: list = field(default_factory=list)
    reads: int = 0
    closed: bool = False


class Broker(Buffer):
    def __init__(self):
        super().__init__('Windows')
        vm = self.vm
        self.next_port = PORT
        self.next_fd = FD
        self.accepts = []
        self.peers = {}
        self.settings = []
        self.time = NOW
        self.seed = vm.alloc(16)
        self.bind_error = False
        vm.hook(B + 0xe2700, lambda *_: self.seed)
        vm.hook(B + 0x12f2d10, lambda *_: self.time)
        vm.hook(B + 0x131f1d0, lambda *_: 0)  # WSAStartup
        vm.hook(B + 0x131fbc0, self.bind)
        vm.hook(B + 0x12f36a0, self.nonblocking)
        vm.hook(B + 0x1300180, self.accept)
        vm.hook(B + 0x1373e18, self.close)
        _require(self.u32(NEXT_ID) == 1)
        client = (REQUEST[0], REQUEST[1] + 'Client')
        self.request = vm.method(client, 'new', 0x1ab0c0)
        self.process_client = vm.method(client, 'process', 0x1ab170)
        self.read_server = vm.method((REQUEST[0], REQUEST[1] + 'Server'), 'read_event', 0x1ab4c0)
        for role in ('Client', 'Server'):
            vm.method((REQUEST[0], REQUEST[1] + role), 'send_event', 0x1ab0b0)
        self.provider = vm.method((PROVIDER[0], PROVIDER[1] + 'Client'), 'new', 0x19e850)
        vm.method((PROVIDER[0], PROVIDER[1] + 'Client'), 'send_event', 0x19e840)

    def u32(self, p):
        return int.from_bytes(self.vm.rd(p, 4), 'little')

    def string(self, p):
        cap, buf, size = struct.unpack('<3Q', self.vm.rd(p, 24))
        _require(0 <= size <= cap < 4096)
        return self.vm.rd(buf, size).decode() if size else ''

    def entries(self, ptr, stride):
        ctrl, mask, _, count = struct.unpack('<4Q', self.vm.rd(ptr, 32))
        _require(count <= mask + 1 < 1024)
        if not count:
            return []
        items = [ctrl - stride*(i+1) for i, t in enumerate(self.vm.rd(ctrl, mask+1)) if t < 128]
        _require(len(items) == count)
        return items

    def bind(self, addr, *_):
        _require(self.vm.rd(addr, 2) == b'\x01\x00')
        _require(self.vm.rd(addr + 4, 26) == address(self.next_port, bytes(16))[4:30])
        return (1, failure('ConnectionReset')) if self.bind_error else (0, self.next_fd)

    def nonblocking(self, stream, value, *_):
        _require(value & 255 == 1)
        self.settings.append(self.vm.rq(stream))
        return 0

    def accept(self, out, listener, *_):
        vm = self.vm
        _require(vm.rq(listener) == self.next_fd)
        if self.accepts:
            handle = self.accepts.pop(0)
            vm.wq(out, handle)
            vm.wr(out + 8, self.peers[handle].addr)
        else:
            vm.wq(out, failure('WouldBlock'))
            vm.wr(out + 8, b'\x02\x00')
        return out

    def close(self, handle, *_):
        _require(not self.peers[handle].closed)
        self.peers[handle].closed = True
        return 0

    def operation(self, op, fd, buf, want):
        vm = self.vm
        peer = self.peers[vm.rq(fd)]
        _require(not peer.closed and 0 < want <= 65537)
        if op == 'write':
            limit = peer.writes.pop(0) if peer.writes else want
            if isinstance(limit, str):
                return 1, failure(limit)
            n = min(limit, want)
            peer.output.extend(vm.rd(buf, n))
            return 0, n
        _require(op in ('peek', 'read'))
        if not peer.input:
            return (0, 0) if peer.end == 'EOF' else (1, failure(peer.end))
        chunk = peer.input[:want]
        vm.wr(buf, chunk)
        if op == 'read':
            peer.input = peer.input[len(chunk):]
            peer.reads += 1
        return 0, len(chunk)

    def deserialize(self, event):
        data = event.encode()
        buf = self.vm.alloc(len(data))
        self.vm.wr(buf, data)
        self.aggregate(self.decode, self.out, buf, len(data))
        _require(self.vm.rq(self.out) not in (self.failure, self.pending))
        return self.out

    def serialized(self, at):
        self.vm.wr(self.out, self.vm.rd(at, 72))
        return self.serialize().decode()

    def build_client(self, entry, handle):
        vm = self.vm
        size = 56 if entry == self.request else 40
        obj, addr = vm.alloc(72), vm.alloc(32)
        vm.wr(obj, b'\xa5'*72)
        vm.wr(addr, self.peers[handle].addr)
        vm.invoke(entry, obj, handle, addr)
        _require(self.settings[-1] == handle and vm.rq(obj + 32) == handle)
        _require(vm.rd(obj, 32) == self.peers[handle].addr)
        if size == 56:
            _require((vm.rq(obj + 40), self.u32(obj + 48)) == self.time)
        _require(vm.rd(obj + size, 72 - size) == b'\xa5'*(72 - size))
        return obj

    def connections(self):
        vm = self.vm
        hello, room = version('windows'), info('青 "房"')
        heartbeat = '{"GameHeartbeat":{}}'
        peer = self.peers[71] = Peer(address(5001))
        client = self.build_client(self.request, 71)
        provider = self.build_client(self.provider, 71)
        for event, writes in ((hello, []), (room, [1, 1, 4]), (heartbeat, ['WouldBlock']),
                              (hello, [2, 3, 'ConnectionReset'])):
            outputs = []
            for conn, entry in ((client, 0x1ab0b0), (provider, 0x19e840)):
                peer.output.clear()
                peer.writes = writes.copy()
                value = vm.invoke(B + entry, conn, self.deserialize(event))[0]
                _require(not peer.writes)
                outputs.append((peer.output.hex(), self.error(value) if value else 'Ok'))
            _require(outputs[0] == outputs[1])
            yield dict(case='send', event=event, writes=writes, wire=outputs[0][0], status=outputs[0][1])

        data = frame(hello.encode()) + frame(room.encode())
        bad = frame(b'x')
        for packet, end in ((b'', 'WouldBlock'), (data[:1], 'WouldBlock'), (data[:-1], 'WouldBlock'),
                            (data, 'WouldBlock'), (data, 'EOF'), (data, 'ConnectionReset'),
                            (data + bad + data, 'WouldBlock'), (bad + data, 'WouldBlock'),
                            (b'', 'EOF'), (b'', 'ConnectionReset')):
            peer.input, peer.end = packet, end
            vec = vm.alloc(24)
            vm.invoke(self.process_client, vec, client)
            cap, ptr, n = struct.unpack('<3Q', vm.rd(vec, 24))
            batch = None
            if cap != HIGH:
                _require(n <= cap and n <= 4)
                batch = [self.serialized(ptr + 72*i) for i in range(n)]
            remaining = len(peer.input)
            peer.input = packet
            vm.invoke(self.read_server, self.out, client)
            head = vm.rq(self.out)
            status = 'closed' if head == self.failure else 'pending' if head == self.pending else 'event'
            event = self.serialize().decode() if status == 'event' else None
            yield dict(case='read', wire=packet.hex(), end=end, batch=batch, remaining=remaining,
                       status=status, event=event, single_remaining=len(peer.input))

    def initialize(self, owner, rva, port):
        vm = self.vm
        self.next_port = port
        obj = vm.alloc(144)
        make = vm.method(owner, 'new', rva)
        self.bind_error = True
        vm.invoke(make, obj, port)
        _require(vm.rq(obj) == 2**64 - 1 and vm.rq(obj + 8) == failure('ConnectionReset'))
        self.bind_error = False
        vm.invoke(make, obj, port)
        _require(vm.rq(obj) == self.next_fd and self.settings[-1] == self.next_fd)
        return obj

    def requests(self):
        vm = self.vm
        entries = {name: vm.method(HANDLER, name, rva) for name, rva in (
            ('accept_connections', 0x1ab660), ('get_clients_systems', 0x1ab9a0),
            ('process', 0x1ac120), ('send_event', 0x1ab650), ('send_event_to_connection', 0x1abc80))}
        obj = self.initialize(HANDLER, 0x1abf30, PORT)
        _require(vm.rd(obj + 104, 2) == struct.pack('<H', PORT))
        _require(not self.entries(obj + 8, 64) and not self.entries(obj + 56, 56))
        self.peers.clear()
        self.platform.outputs.clear()
        ids = {}
        answer = vm.alloc(48)

        def step(op, **args):
            before = len(self.platform.outputs)
            for peer in self.peers.values():
                peer.output.clear()
            for key, data in args.get('feed', {}).items():
                self.peers[key].input += bytes.fromhex(data)
            for key, end in args.get('end', {}).items():
                self.peers[key].end = end
            for key, plan in args.get('writes', {}).items():
                self.peers[key].writes = plan.copy()
            accepted = []
            if op == 'accept':
                self.accepts = args['handles'].copy()
                for k in self.accepts:
                    self.peers[k] = Peer(address(1000 + k))
                start = self.u32(NEXT_ID)
                vm.invoke(entries['accept_connections'], answer, obj)
                _require(not self.accepts)
                n = vm.rq(answer + 16)
                accepted = [self.u32(vm.rq(answer + 8) + i*4) for i in range(n)]
                _require(accepted == list(range(start, start + len(args['handles']))))
                _require(self.u32(NEXT_ID) == start + n)
                ids.update(zip(accepted, args['handles'], strict=True))
            elif op == 'process':
                self.time = (self.time[0] + args.get('advance', 1), self.time[1])
                vm.invoke(entries[op], obj)
            elif op == 'broadcast':
                vm.invoke(entries['send_event'], obj, self.deserialize(args['event']))
            else:
                _require(op == 'unicast')
                vm.invoke(entries['send_event_to_connection'], obj, args['id'], self.deserialize(args['event']))

            active = {}
            for p in self.entries(obj + 8, 64):
                cid, handle = self.u32(p), vm.rq(p + 40)
                _require(ids[cid] == handle and vm.rd(p+8, 32) == self.peers[handle].addr)
                active[cid] = handle
            _require(sorted(active.values()) == sorted(k for k, peer in self.peers.items() if not peer.closed))
            versions = {self.u32(p): [self.string(p+8), self.string(p+32)] for p in self.entries(obj + 56, 56)}
            vm.invoke(entries['get_clients_systems'], answer, obj)
            systems = {self.string(p): self.u32(p+24) for p in self.entries(answer, 32)}
            _require(all(not p.writes for p in self.peers.values()))
            writes = {k: p.output.hex() for k, p in self.peers.items() if p.output}
            messages = [self.string(vm.rq(p+16)) for _, p in self.platform.outputs[before:]]
            return dict(case='requests', op=op, args=args, accepted=accepted,
                        active=dict(sorted(active.items())), versions=dict(sorted(versions.items())),
                        systems=dict(sorted(systems.items())), writes=writes,
                        unread={k: len(p.input) for k, p in self.peers.items() if p.input},
                        messages=sorted(messages))

        def packets(*events):
            return b''.join(frame(e.encode()) for e in events).hex()

        win, linux = version('windows'), version('linux', 'other')
        room = info('第一间')
        heartbeat = '{"GameHeartbeat":{}}'
        removed = '{"GameRemoved":{"game_address":"192.0.2.1:36412"}}'
        yield step('accept', handles=[])
        yield step('accept', handles=[72, 73, 74, 75, 76])
        yield step('broadcast', event=room)
        yield step('unicast', id=3, event=removed)
        yield step('unicast', id=100, event=room)
        yield step('process', feed={72: packets(win, linux), 73: packets(win),
                                   74: packets(heartbeat, win), 75: packets('x', linux),
                                   76: packets(version('测试'))[:2]})
        yield step('process', feed={76: packets(version('测试'))[2:]})
        yield step('process', advance=600)
        yield step('process', feed={72: packets(win), 73: packets(room)}, end={72: 'EOF'})
        yield step('process', end={74: 'ConnectionReset'})
        yield step('unicast', id=2, event=room, writes={73: [2, 'WouldBlock']})
        yield step('accept', handles=[77, 78, 79])
        yield step('process', feed={77: packets(version('')), 78: packets(linux)})
        yield step('broadcast', event=removed,
                   writes={75: ['ConnectionReset'], 76: [1, 1, 3], 79: [2, 5, 'WouldBlock']})
        yield step('process', end={76: 'EOF', 77: 'EOF', 78: 'EOF'})
        yield step('broadcast', event=room)
        _require(all(p.closed for p in self.peers.values()))


def main():
    write = fixture_mode(__doc__)
    driver = Broker()
    rows = [*driver.connections(), *driver.requests()]
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
