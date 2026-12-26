#!/usr/bin/env python3
"""Execute RoomServerRoomProvider from the supplied Windows 2.0.60 DLL.

Suppress game-server thread spawning at start. Keep the real constructor, vector,
name and command methods, snapshot locking/copying, reset decisions, port and
address selection, serialization and error propagation. Feed snapshots into
the shared allocation between calls, as if the game thread had published them.
"""
import ipaddress
import json
import struct

from unicorn import UC_HOOK_CODE

from linux_oracle import _require, ROOT, fixture_mode, jsonl
from server_room_oracle import SERVER
from windows_broker_oracle import B, HIGH, NOW, PORT, Broker, Peer, address, failure, info

OWNER = ('room_server_room_provider', 'RoomServerRoomProvider')
OUT = ROOT / 'fixtures/room_provider_truth.jsonl'
SECOND = 1_000_000_000
EPOCH = NOW[0]*SECOND + NOW[1]


def ip_option(ip):
    if ip is None:
        return b'\2' + bytes(16)
    ip = ipaddress.ip_address(ip)
    return bytes([ip.version == 6]) + ip.packed.ljust(16, b'\0')


class Provider(Broker):
    def __init__(self):
        super().__init__()
        vm = self.vm
        self.new = vm.method(OWNER, 'new', 0xe8250)
        self.process = vm.method(OWNER, 'process', 0xe8700)
        self.obj = vm.alloc(144)
        self.actions = []
        self.connected = False
        self.ns = 0
        self.peer = self.peers[75] = Peer(address(PORT + 1))
        vm.hook(B + 0x12f35f0, self.connect)
        vm.hook(B + 0x12f2ea0, self.elapsed)
        vm.hook(vm.method(SERVER, 'start', 0x170310), self.start)
        for name, rva in [('set_name', 0x170ae0), ('reset_modes', 0x16f690), ('stop', 0x170070)]:
            pc = vm.method(SERVER, name, rva)
            vm.uc.hook_add(UC_HOOK_CODE, self.observe, name, begin=pc, end=pc)

    def connect(self, p, secs, ns, *_):
        _require(self.vm.rd(p, 32) == self.peer.addr)
        _require(secs == 30 and ns & 0xffffffff == 123)
        return (0, 75) if self.connected else (1, failure('ConnectionReset'))

    def stamp(self):
        return self.vm.rq(self.obj + 48) * SECOND + self.u32(self.obj + 56) - EPOCH

    def elapsed(self, ptr, *_):
        _require(ptr == self.obj + 48)
        self.elapsed_calls += 1
        return divmod(self.ns - self.stamp(), SECOND)

    def port(self, p):
        tag, value = struct.unpack('<HH', self.vm.rd(p + 112, 4))
        _require(tag in (0, 1) and self.vm.rd(p + 120, 1) == b'\1')
        return value if tag else None

    def start(self, p, *_):
        self.actions.append(['start', self.port(p)])

    def observe(self, uc, pc, size, name):
        p, b, n = (uc.reg_read(r) for r in self.vm.ARGS[:3])
        text = self.vm.rd(b, n).decode() if name == 'set_name' else self.string(p + 48)
        self.actions.append([name, text])

    def servers(self):
        p = self.vm.rq(self.obj + 8)
        return [p + 128*i for i in range(self.vm.rq(self.obj + 16))]

    def construct(self, limit, empty, base, first=None, ip=None, fail=False):
        vm = self.vm
        self.ns, self.time = 0, NOW
        self.connected = not fail
        self.peer.output.clear()
        self.settings.clear()
        self.platform.outputs.clear()
        addr, opt, name = vm.alloc(32), vm.alloc(17), vm.alloc(24)
        vm.wr(addr, self.peer.addr)
        vm.wr(opt, ip_option(ip))
        data = base.encode()
        if data:
            src = vm.alloc(len(data), 1)
            self.platform.allocations[src] = (len(data), 1)
            vm.wr(src, data)
        else:
            src = 1
        vm.wr(name, struct.pack('<3Q', len(data), src, len(data)))
        values = (30, 123, opt, name, int(first is not None), first or 0)
        for i, v in enumerate(values):
            vm.wq(vm.SP + 40 + 8*i, v)
        vm.invoke(self.new, self.obj, limit, empty, addr)
        messages = [self.string(vm.rq(p+16)) for _, p in self.platform.outputs]
        _require(not self.peer.output)
        if fail:
            _require(vm.rq(self.obj) == HIGH and vm.rq(self.obj + 8) == failure('ConnectionReset'))
            _require(not self.settings and messages[-1] == 'Connection failed')
        else:
            _require(vm.rd(self.obj + 116, 17) == ip_option(ip))
            _require(self.u32(self.obj + 108) == limit and self.u32(self.obj + 112) == empty)
            _require(self.stamp() == 0 and not self.servers())
            _require(self.string(self.obj + 24) == base)
            _require(vm.rd(self.obj + 64, 32) == self.peer.addr and vm.rq(self.obj + 96) == 75)
            _require(self.settings == [75] and messages[-1] == 'Connection successful')
        return dict(make=dict(limit=limit, empty=empty, base=base, first=first, ip=ip, fail=fail),
                    messages=messages)

    def tick(self, *changes, advance=0, writes=(), clock_step=0):
        vm = self.vm
        self.ns += advance
        self.elapsed_calls = 0
        # Instant::elapsed uses ns, the independent Instant::now uses ns + clock_step.
        self.time = divmod(EPOCH + self.ns + clock_step, SECOND)
        self.actions.clear()
        self.platform.outputs.clear()
        self.peer.writes = list(writes)
        self.peer.output.clear()
        updates = []
        for i, players, dirty, overrides in changes:
            p = self.servers()[i]
            data = json.loads(info(self.string(p + 48), f'[::1]:{2300+i}'))
            fields = data['GameInfo']['game_info']
            fields.update(current_player_count=players, **overrides)
            event = self.deserialize(json.dumps(data, ensure_ascii=False))
            vm.wr(vm.rq(p + 72) + 24, vm.rd(event, 72))
            vm.wr(vm.rq(p + 80) + 18, bytes([dirty]))
            updates.append([i, dirty, fields])

        result = vm.invoke(self.process, self.obj)[0]
        status = self.error(result) if result else 'Ok'
        _require(not self.peer.writes)
        state = []
        for p in self.servers():
            dirty = bool(vm.rd(vm.rq(p + 80) + 18, 1)[0])
            state.append([self.string(p + 48), self.port(p), dirty])
        row = dict(ns=self.ns, updates=updates, writes=list(writes), actions=self.actions.copy(),
                   rooms=state, wire=self.peer.output.hex(), status=status, heartbeat=self.stamp(),
                   elapsed_calls=self.elapsed_calls)
        if clock_step:
            row['clock_step'] = clock_step
            self.ns += clock_step
        return row

    def rows(self):
        yield self.construct(3, 2, 'Room', fail=True)
        yield self.construct(0, 2, 'Empty')
        yield self.tick(advance=10*SECOND)
        yield self.tick(advance=1)
        yield self.tick(advance=10*SECOND+1, writes=['WouldBlock'], clock_step=37)
        yield self.tick()
        yield self.construct(4, 2, '测试 Room', 65535)
        yield self.tick()
        yield self.tick((0, 1, True, {}), (1, 1, True, {}))
        yield self.tick((2, 2, True, {}), (3, 1, True, {}))
        yield self.tick((0, 0, True, {}), (1, 0, True, {}), (2, 0, False, {}))
        yield self.tick((3, 0, True, {}))
        yield self.tick((0, 0, False, dict(game_state='EndingGame')))
        for key, v in (('axis_mode', 'OnlyMain'), ('function_mode', 'DiffEqFunction'),
                       ('time_mode', 'Timer30s'), ('turn_mode', 'SimultaneousTurns'),
                       ('locked', True), ('room_name', '替代')):
            yield self.tick((0, 0, False, {key: v}))
        yield self.tick((0, 1, True, dict(locked=True, room_name='Active')))
        yield self.tick((0, 0, False, {}), (2, 0, False, {}), writes=['WouldBlock'])
        yield self.tick()
        yield self.construct(3, 2, '', ip='192.0.2.33')
        yield self.tick()
        yield self.tick((0, 0, True, {}), (1, 0, True, dict(locked=True)), advance=11*SECOND,
                        writes=[2, 3, 'ConnectionReset'])
        yield self.tick()
        yield self.tick((0, 1, True, dict(address='198.51.100.5:7700')))
        yield self.tick((0, 0, False, {}), (2, 0, False, dict(address='[::1]:8888')))
        yield self.construct(3, 1, 'EU', 0, '2001:db8::5')
        yield self.tick()
        yield self.tick((0, 1, True, dict(address='192.0.2.3:9999')))
        yield self.tick((0, 0, True, {}), (1, 0, False, dict(address='[::1]:6767')))
        yield self.construct(1, 0, 'No rooms', 6000)
        yield self.tick(advance=30*SECOND)
        yield self.construct(3, 1, 'Remove', 6100)
        yield self.tick()
        yield self.tick((0, 1, False, {}))
        yield self.tick((1, 1, False, {}))
        # One removal succeeds, the second fails after its header.
        yield self.tick((0, 0, True, dict(locked=True)), (1, 0, True, {}), (2, 0, True, {}),
                        advance=11*SECOND, writes=[2, 1024, 2, 'WouldBlock'])
        yield self.tick(clock_step=91)


def main():
    write = fixture_mode(__doc__)
    jsonl(OUT, list(Provider().rows()), write)


if __name__ == '__main__':
    main()
