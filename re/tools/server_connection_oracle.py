#!/usr/bin/env python3
"""Run the supplied Linux server's constructors, event pump and TCP callbacks.

The OS boundary is a scripted listener with in-memory byte streams. No actual
sockets are used. The original peek/read_exact loops, JSON decoder and encoder,
Tick, dispatch, all managers and both directions of the event queue stay live.
"""
import gc
import ipaddress
import json
import struct

from unicorn.x86_const import UC_X86_REG_RBP as BP, UC_X86_REG_RAX as AX

from game_client_oracle import ALLOCATION, DI, DX, HIGH, MASK, SI, SP, START, Client
from id_maker_oracle import LINUX, StateOracle
from linux_oracle import _require, LinuxOracle, ROOT, emu, fixture_mode, jsonl
from manager_sync_oracle import Sync, words
from module_container_oracle import targets

OUT = ROOT / 'fixtures/server_connection_truth.jsonl'
AGAIN = (11 << 32) | 2  # Linux io::Error from EAGAIN
V4 = '192.0.2.1'
V6 = '2001:db8::2'
LISTENER = 300
PORT = 9876


def frame(name, /, **fields):
    data = json.dumps({name: fields}, separators=(',', ':'), ensure_ascii=False).encode()
    return len(data).to_bytes(2, 'big') + data


def address(data):
    if data[0] == 0:
        return str(ipaddress.ip_address(data[1:5]))
    _require(data[0] == 1)
    return str(ipaddress.ip_address(data[1:17]))


class Server(LinuxOracle):
    first_subscription = 1

    def __init__(self, *, seed=77, single=False):
        super().__init__()
        self.init_event_bus((seed, 45678))
        if self.first_subscription != 1:
            self.wr(LINUX, words(self.first_subscription))
        self.timer = START
        self.hook(self.rq(0x9ba8f8), Client.now.__get__(self))
        tls = self.alloc(32)
        self.wr(tls, struct.pack('<QQB', seed, 78901, 1))
        for addr in (0x3e6260, 0x47b5b0, 0x94ecd0):
            self.hook(addr, lambda _: tls)
        for addr, name in self.imports.copy().items():
            if name in ('pthread_atfork', '__cxa_thread_atexit_impl', 'syscall'):
                del self.imports[addr]
                self.hook(addr, StateOracle.entropy.__get__(self) if name == 'syscall' else lambda _: 0)
        self.registry, self.subscriptions = [], []
        self.types = {add: (name, size, get) for name, size, add, get, _ in targets('x86')}
        for add in self.types:
            self.trace(add, Client.add.__get__(self))
        self.trace(0x3d38f0, Client.subscribe.__get__(self))
        self.accepted, self.bufs, self.fail = [], {}, set()
        self.shutdowns, self.closed, self.calls = [], [], []
        self.attempts, self.writes, self.delivered = [], {}, []
        self.draws = []
        for pc in (0x464de8, 0x464f30, 0x464f40, 0x464f52):
            self.trace(pc, lambda uc, site: self.draws.append(
                uc.reg_read(AX) & (0xffffffffffffffff if site == 0x464de8 else 255)))
        self.trace(0x3d3841, Sync.dequeue.__get__(self))
        self.trace(0x3d89e0, self.attempt)
        self.trace(0x3dee00, lambda u, _: self.calls.append([u.reg_read(DI), self.rq(u.reg_read(SI)) - HIGH]))
        self.hook(0x3b67c0, self.bind)
        for slot, action in [
            (0x9bbcd8, self.local), (0x9bbce0, self.nonblocking), (0x9bbd88, self.accept),
            (0x9bafd8, self.nonblocking), (0x9bafa0, lambda u: self.read(u, True)),
            (0x9bc400, lambda u: self.read(u, False)), (0x9bafc0, self.write),
            (0x9bbd80, self.shutdown), (0x9ba980, self.close),
        ]:
            self.imports.pop(self.rq(slot), None)
            self.hook(self.rq(slot), action)

        # Two zeroed, externally held Arc<Mutex<_>> inputs, optional port and
        # the single-connection flag.
        sp = (emu.STACK + emu.STACK_SZ - 0x1000) & ~15
        self.wr(sp + 8, struct.pack('<QQQQB', self.rc(300), self.rc(300), 1, PORT, single))
        self.single = single
        self.start_thread()

    def start_thread(self):
        # Stop just before the port channel write for standalone socket traces.
        self.trace(0x451a72, self.take_server)
        self.hook(0x451a72, lambda _: 0)
        self.invoke(0x4500c0, 0, 0, 0, 0, 0, 0, max_steps=2_000_000)
        self.check_server()
        kind = self.invoke(0x447470, AGAIN) & 255
        _require(kind == 13, kind)
        self.invoke(0x3d3630, self.handler)
        _require([self.wire(e) for e in self.delivered] == [{'GameStateInfo': {'game_state': 'Setup'}}])

    def check_server(self):
        _require(self.rq(self.queue) == 21 and self.rq(self.modules) == 10)
        _require(self.rq(self.modules + 16) == 0 and self.rq(self.server + 88) == self.modules)
        _require(len(self.registry) == 20 and len(self.subscriptions) == 88 and self.u32(LINUX) == self.first_subscription + 88)
        self.managers = [None] + [rc + ALLOCATION for _, _, _, rc in self.registry]
        self.tick, self.ban, self.base = self.managers[1:4]
        self.gsm = self.managers[7]
        _require(self.rq(self.base) == self.base - ALLOCATION)
        _require(self.rq(self.base + 104) == self.queue and self.rq(self.base + 112) == self.modules)
        _require(struct.unpack('<IHB', self.rd(self.base + 120, 7)) == (LISTENER, PORT, self.single))
        _require(self.rd(self.gsm + 284, 1) == b'\1')

    wire = Sync.wire

    def bind(self, uc):
        arg, out = uc.reg_read(SI), uc.reg_read(DI)
        _require(self.rd(self.rq(arg + 8), self.rq(arg + 16)) == f'[::]:{PORT}'.encode())
        self.wr(out, words(0, LISTENER))
        return out

    def local(self, uc):
        _require(self.u32(uc.reg_read(SI)) == LISTENER)
        self.wr(uc.reg_read(DI), struct.pack('<HIH', 0, 0, PORT))
        return uc.reg_read(DI)

    @staticmethod
    def nonblocking(uc):
        _require(uc.reg_read(SI) == 1)
        return 0

    def take_server(self, uc, _):
        _require(uc.reg_read(BP) & 0xffff == PORT)
        sp = uc.reg_read(SP)
        self.server = self.alloc(120)
        self.wr(self.server, self.rd(sp + 0x138, 120))
        self.handler = self.server + 32
        self.queue = self.rq(self.handler)
        self.modules = self.rq(sp + 0x20)
        self.wq(sp, 0xdeadbeef)

    def layout(self):
        slots = sorted((self.u32(s), self.rq(r), self.rq(s + 8), self.rq(s + 16))
                       for r in self.buckets(self.handler + 8, 56) for s in self.buckets(r + 8, 24))
        _require(len(slots) == len(self.subscriptions))
        groups = [[] for _ in range(21)]
        for i, (seq, tag, obj, vt) in enumerate(slots):
            index, name, expected = self.subscriptions[i]
            _require(seq == i + self.first_subscription and vt == expected)
            if index == 20:
                _require([self.rq(obj + j) for j in (0, 8, 16)] == [
                    self.rq(self.server + j) for j in (88, 104, 96)])
            else:
                _require(self.rq(obj) == self.registry[index][3])
            groups[index].append([tag, name, self.rq(vt + 32)])
        for index, (site, add, container, rc) in enumerate(self.registry):
            name, size, get = self.types[add]
            _require(container == self.modules + ALLOCATION and self.rq(rc) == 1)
            _require(self.rq(rc + 8) == (1 if index == 1 else 2 + len(groups[index])))
            _require(self.rq(rc + 16) == 0)
            if get:
                handle = self.invoke(get, container)
                _require(handle == rc and self.rq(rc) == 2, (name, 'lookup'))
                self.wq(rc, 1)
            pointers = [self.rq(rc + ALLOCATION + i) for i in range(0, size, 8)]
            offsets = [8 * pointers.index(p) if p in pointers else None for p in (rc, self.queue, self.modules)]
            yield dict(op='add', name=name, site=site, add=add, size=size, offsets=offsets, subs=groups[index])
        yield dict(op='room', port=PORT, subs=groups[20])

    def accept(self, uc):
        _require(self.u32(uc.reg_read(SI)) == LISTENER)
        out = uc.reg_read(DI)
        if not self.accepted:
            self.wr(out, struct.pack('<QQ', 1, AGAIN))
        else:
            fd, ip = self.accepted.pop(0)
            addr = ipaddress.ip_address(ip)
            if addr.version == 4:
                sa = struct.pack('<H4sH', 0, addr.packed, 1000 + fd)
            else:
                sa = struct.pack('<HH16sIIH', 1, 0, addr.packed, 0, 0, 1000 + fd)
            self.wr(out, words(0, fd) + sa.ljust(32, b'\0'))
        return out

    def read(self, uc, peek):
        fd = self.u32(uc.reg_read(DI))
        buf = self.bufs.setdefault(fd, b'')
        if buf is None:
            uc.reg_write(DX, 0)
            return 0
        if not buf:
            uc.reg_write(DX, AGAIN)
            return 1
        n = uc.reg_read(DX)
        chunk = buf[:n if peek else min(n, 9)]
        if not peek:
            self.bufs[fd] = buf[len(chunk):]
        self.wr(uc.reg_read(SI), chunk)
        uc.reg_write(DX, len(chunk))
        return 0

    def attempt(self, uc, _):
        self.attempts.append((self.u32(uc.reg_read(DI)), self.rd(uc.reg_read(SI), 72)))

    def write(self, uc):
        fd = self.u32(uc.reg_read(DI))
        if fd in self.fail:
            uc.reg_write(DX, AGAIN)
            return 1
        length = min(uc.reg_read(DX), 17)
        self.writes[fd] = self.writes.get(fd, b'') + self.rd(uc.reg_read(SI), length)
        uc.reg_write(DX, length)
        return 0

    def close(self, uc):
        self.closed.append(uc.reg_read(DI))
        return 0

    def shutdown(self, uc):
        _require(uc.reg_read(SI) == 2)
        self.shutdowns.append(self.u32(uc.reg_read(DI)))
        return 0

    def enqueue(self, event):
        data = json.dumps(event, ensure_ascii=False, separators=(',', ':')).encode()
        addr, out = self.alloc(len(data)), self.alloc(72)
        self.wr(addr, data)
        self.invoke(0x5041b0, out, addr, len(data))
        _require(self.rq(out) < HIGH + 74 and self.wire(self.rd(out, 72)) == event, event)
        self.invoke(0x3d3530, self.queue + ALLOCATION, out)

    def process_events(self):
        self.invoke(0x3d3630, self.handler, max_steps=5_000_000)

    def step(self, now=None, *, accept=(), receive=(), fail=(), local=None):
        self.delivered.clear()
        self.attempts.clear()
        self.writes.clear()
        self.closed.clear()
        self.shutdowns.clear()
        self.calls.clear()
        self.draws.clear()
        self.accepted = list(accept)
        self.fail = set(fail)
        for fd, data in receive:
            self.bufs[fd] = None if data is None else self.bufs.get(fd, b'') + data
        if now is not None:
            self.wr(self.tick + 64, words(now))
            self.enqueue({'Tick': {'current_tick': now}})
        if local is not None:
            self.enqueue(local)
        self.process_events()
        _require(not self.accepted and self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0)
        _require(self.closed == self.shutdowns)
        streams = sorted([self.u32(k), self.u32(k + 36)] for k in self.buckets(self.base + 8, 40))
        last = sorted([self.u32(k), self.u32(k + 4)] for k in self.buckets(self.base + 56, 8))
        ips = sorted([self.u32(k), address(self.rd(k + 4, 17))] for k in self.buckets(self.ban + 48, 24))
        bans = sorted(address(self.rd(k, 17)) for k in self.buckets(self.ban, 17))
        attempts = {}
        for fd, data in self.attempts:
            attempts.setdefault(fd, []).append(self.wire(data))
        for fd, data in self.writes.items():
            decoded = []
            while data:
                n = int.from_bytes(data[:2], 'big')
                _require(0 < n <= len(data) - 2)
                decoded.append(json.loads(data[2:n + 2]))
                data = data[n + 2:]
            _require(decoded == attempts[fd])
        return dict(now=now, accept=accept,
                    receive=[[fd, None if data is None else data.hex()] for fd, data in receive],
                    fail=fail, local=local, ids=self.u32(LINUX), dispatch=self.calls.copy(), draws=self.draws.copy(),
                    stream=[self.wire(x) for x in self.delivered], attempts=attempts,
                    writes={fd: data.hex() for fd, data in self.writes.items()},
                    closed=self.closed.copy(), connections=streams, last=last, ips=ips, bans=bans)


def broadcasts():
    # Inputs only. All expected outputs are read from the Linux server.
    return [
        {'PlayerInfo': dict(player_id=20, connection_id=89)},
        {'EntityRemoved': dict(entity_id=17)},
        {'SoldierInfo': dict(soldier_id=210, player_id=20)},
        {'TargetInfo': dict(target_id=48)},
        {'TeamInfo': dict(entity_id=20, team='Team1')},
        {'RemoveTeam': dict(entity_id=17)},
        {'PosInfo': dict(entity_id=210, pos_x=-1.25, pos_y=0.5, radius=0.75)},
        {'LifeInfo': dict(entity_id=210, alive=True)},
        {'LifeQueuedDeath': dict(entity_id=210, tick=87)},
        {'GameStateInfo': dict(game_state='Setup')},
        {'FunctionFire': dict(soldier_id=210)},
        {'FunctionInfo': dict(owner_id=210, function='0', corrected_function='0 + 0.500')},
        {'FunctionActive': dict(owner_id=210, active_tick=60)},
        {'FunctionPoints': dict(owner_id=210, start_x=0.25, start_y=0.5, end_x=-0.75)},
        {'ClearObstacles': {}},
        {'AddObstacle': dict(pos_x=1., pos_y=0., radius=0.5)},
        {'DestroyObstacle': dict(pos_x=1., pos_y=0., radius=0.5)},
        {'QueueDestroyObstacle': dict(pos_x=1., pos_y=0., radius=0.5, tick=70)},
        {'TurnInfo': dict(player_id=20, soldier_id=210)},
        {'EffectInfo': dict(effect_id=9, pos_x=1.25, pos_y=-2.5, effect_type='DeathEffect', start_tick=0)},
        {'AxisModeInfo': dict(axis_mode='EveryUnit')},
        {'FunctionModeInfo': dict(function_mode='NormalFunction')},
        {'TurnModeInfo': dict(turn_mode='SequentialTurns')},
        {'TimeModeInfo': dict(time_mode='Timer1m')},
        {'EndOfTurnInfo': dict(end_of_turn_tick=3730, time_mode='Timer1m')},
        {'GameNameInfo': dict(game_name='局 "A"')},
        {'SkinGraphicsInfo': dict(entity_id=20, graphics_str='skin')},
        {'FaceGraphicsInfo': dict(entity_id=20, graphics_str='face')},
        {'HatGraphicsInfo': dict(entity_id=20, graphics_str='hat')},
        {'EntityEffectInfo': dict(entity_id=210, effect_type='ExplosionEffect')},
        {'TurnLimitInfo': dict(turn_limit=None)},
        {'TurnCountInfo': dict(turn_count=1)},
        {'NameInfo': dict(entity_id=20, name='甲\n乙')},
        {'ColorInfo': dict(entity_id=20, color=dict(r=0, g=2, b=127))},
        {'RankInfo': dict(entity_id=20, rank=None)},
        {'LockInfo': dict(lock=True)},
        {'ChatMessage': dict(entity_id=89, message='π')},
    ]


def receive_as_client(client, raw):
    """Feed actual server writes to a separate fresh Linux client, keeping its state."""
    while raw:
        n = int.from_bytes(raw[:2], 'big')
        data = raw[2:n + 2]
        _require(n == len(data))
        addr, out = client.alloc(n), client.alloc(72)
        client.wr(addr, data)
        client.invoke(0x5041b0, out, addr, n)
        client.invoke(0x3e2830, out, client.client, client.client + 64)
        raw = raw[n + 2:]
    client.invoke(0x3d3630, client.handler)
    ids, n = client.rq(client.local + 8), client.rq(client.local + 16)
    _require(n < 64)
    return [client.u32(ids + i * 4) for i in range(n)]



def cases():
    hello = frame('NewConnectionRequest', major_version='2.0', minor_version='60')
    tick = frame('TickRequest')
    s = Server()
    layout = list(s.layout())
    yield from layout
    steps = [s.step(1, accept=[(8, V4), (9, V6), (10, V4)])]
    tags = []
    for event in broadcasts():
        step = s.step(local=event)
        _require(step['attempts'] == {8: [event], 9: [event], 10: [event]}, step)
        tags.append(int.from_bytes(s.delivered[0][:8], 'little') - HIGH)
        steps.append(step)
    _require(tags == [tag for tag, _, callback in layout[2]['subs'] if callback == 0x45ac90])
    steps.append(s.step(local={'FunctionsCalculated': {}}))
    for owner in (89, 90, 91, 92):
        steps.append(s.step(local={'BotAdded': dict(connection_id=owner, player_id=42, level=3)}))
    yield dict(op='run', case='fanout', single=False, steps=steps)

    def run(case, single, script):
        gc.collect()
        server = Server(single=single)
        return dict(op='run', case=case, single=single,
                    steps=[server.step(**op) for op in script])

    def ban(target, leader):
        return dict(local={'BanConnectionRequest': dict(player_connection_id=target, leader_connection_id=leader)})

    def remove(cid, reason=None):
        return dict(local={'ConnectionRemoved': dict(connection_id=cid, reason=reason)})

    def timed(now, receive=(), accept=(), fail=()):
        return dict(now=now, receive=receive, accept=accept, fail=fail)

    yield run('equality', True, [
        timed(1, [(8, tick[:1])], [(8, V4)]), timed(2, [(8, tick[1:-1])]),
        timed(3, [(8, tick[-1:] + tick)]), timed(603), timed(604), timed(605),
    ])
    yield run('two_sockets_one_row', False, [
        timed(4, [(8, tick)], [(8, V4)]), timed(605), timed(606, accept=[(9, V6)]),
        timed(2000), timed(2001, [(9, tick)]), timed(3000),
    ])
    yield run('wrap', True, [
        timed(MASK - 300, [(8, tick)], [(8, V4)]), timed(9),
    ])
    yield run('address', False, [
        timed(1, accept=[(8, V4), (9, V4), (10, V6), (11, '2001:db8::3'), (12, '192.0.2.2')]),
        ban(90, 89), ban(89, 89), ban(98, 89), ban(91, 89), ban(91, 89), ban(92, 91),
        ban(93, 98), remove(91), remove(91), timed(3, [(13, hello)], [(13, V6)]),
        dict(local={'ClearBansRequest': {}}), timed(4, [(14, hello)], [(14, V6)]),
        remove(94), remove(95, 'left'),
    ])
    yield run('disconnect', False, [
        timed(1, [(8, tick), (9, tick)], [(8, V4), (9, V6), (10, V4)]),
        timed(2, [(8, None)]), timed(3, [(9, frame('ConnectionRemoved', connection_id=91, reason='bye'))]),
        timed(4, [(10, b'\x10\x01')]),
    ])
    yield run('send_error', False, [
        timed(9, [(8, tick)], [(8, V4), (9, V4), (10, V6)], [8]),
        dict(local={'TurnCountInfo': dict(turn_count=44)}, fail=[8]),
        dict(local={'BotAdded': dict(connection_id=90, player_id=42, level=3)}, fail=[9]),
        timed(12, [(10, tick)]),
    ])
    yield run('palette', False, [
        timed(1, [(8, hello)], [(8, V4)]),
        *(timed(i + 2, [(8, frame('NewPlayerRequest', connection_id=89))]) for i in range(10)),
        *(timed(i + 12, [(8, frame('ChangeTeamRequest', player_id=90 + i * 3))]) for i in range(1, 10, 2)),
    ])


    joined = run('joining', False, [
        timed(1, accept=[(8, V4), (9, V6)]),
        timed(2, [(8, tick + hello)]), timed(3, [(9, hello)]),
        timed(4, [(8, frame('NewPlayerRequest', connection_id=89))]),
        timed(5, [(10, hello)], [(10, V4)]),
        timed(6, [(8, frame('NewBotRequest', connection_id=89, level=3))]),
        timed(7, [(8, frame('ChatMessageRequest', entity_id=89, message='你好'))]),
    ])


    client = StateOracle(77)
    client.step()
    for step in joined['steps']:
        step['host_ids'] = receive_as_client(client, bytes.fromhex(step['writes'].get(8, '')))
    yield joined


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(cases()), write)
