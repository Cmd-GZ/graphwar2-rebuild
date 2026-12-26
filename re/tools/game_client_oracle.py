#!/usr/bin/env python3
"""Construct a complete Linux client, then exercise its registered callbacks.

Only the hash seeds, clock, address, optional profile and current campaign
level are supplied. In particular, the 22 constructors, every add, all
subscriptions, tick, queue and the event loop run as original machine code.
The transport stays disconnected throughout. No sockets or files are opened
by the emulated client.
"""
import struct

from unicorn.x86_const import (
    UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX,
    UC_X86_REG_R8 as R8, UC_X86_REG_RSP as SP, UC_X86_REG_R14 as R14,
)
from linux_oracle import LinuxOracle, ROOT, _require, emu, fixture_mode, jsonl
from module_container_oracle import targets

HIGH = 1 << 63
MASK = (1 << 32) - 1
ALLOCATION = 24
START = 1_000_000_123_456_789
PROFILE = ('名字', 'saved_skin', 'saved_face', 'saved_hat', 'skin', 'face', 'hat')
OUT = ROOT / 'fixtures/game_client_truth.jsonl'


class ClientRuntime(LinuxOracle):
    def __init__(self, seed, level, with_profile):
        super().__init__()
        self.init_event_bus((seed, 45678))  # install deterministic TLS and RandomState
        self.timer = START
        self.level = level
        self.hook(self.rq(0x9ba8f8), self.now)
        self.hook(0x418170, self.current_level)
        state = self.alloc(16)
        self.wr(state, struct.pack('<QQ', seed, 78901))
        for tls in (0x3e6260, 0x47b5b0):
            self.hook(tls, lambda _: state)
        self.registry = []
        self.subscriptions = []
        self.types = {add: (name, size, get) for name, size, add, get, _ in targets('x86')}
        for add in self.types:
            self.trace(add, self.add)
        self.trace(0x3d38f0, self.subscribe)
        self.profile = self.rc(176) if with_profile else 0
        if with_profile:
            for i, field in enumerate(PROFILE):
                data = field.encode()
                ptr = self.alloc(len(data))
                self.wr(ptr, data)
                self.wr(self.profile + ALLOCATION + 24 * i,
                        struct.pack('<3Q', len(data), ptr, len(data)))

    def now(self, uc):
        secs, nanos = divmod(self.timer, 10**9)
        uc.reg_write(DX, nanos)
        return secs

    def current_level(self, uc):
        uc.reg_write(DX, self.level if self.level is not None else MASK)
        return int(self.level is not None)

    def add(self, uc, add):
        c = uc.reg_read(DI)
        assert self.rq(c - 8) == (1 << 64) - 1
        self.registry.append((self.rq(uc.reg_read(SP)) - 5, add, c, uc.reg_read(SI)))

    def subscribe(self, uc, _):
        name = self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()
        self.subscriptions.append((len(self.registry), name, uc.reg_read(R8)))


class ModuleLayout:
    def layout(self):
        # Verify against the stored Weak and vtable in both levels of HashMap.
        slots = sorted((self.u32(row), self.rq(entry), self.rq(self.rq(row + 8)), self.rq(row + 16))
                       for entry in self.buckets(self.handler + 8, 56)
                       for row in self.buckets(entry + 8, 24))
        assert len(slots) == len(self.subscriptions)
        all_subs = [[] for _ in self.registry]
        for i, (seq, tag, rc, vtable) in enumerate(slots):
            owner, name, seen = self.subscriptions[i]
            assert seq == i + 1 and seen == vtable and rc == self.registry[owner][3]
            all_subs[owner].append([tag, name, self.rq(vtable + 32)])
        vtables = {self.rq(slot + 16): self.rq(slot + 24)
                   for slot in self.buckets(self.modules + ALLOCATION, 32)}
        assert len(vtables) == len(self.registry)
        for (site, add, c, rc), subs in zip(self.registry, all_subs, strict=True):
            name, size, get = self.types[add]
            assert self.rq(vtables[rc] + 8) == size + 8  # RefCell<T>
            assert c == self.modules + ALLOCATION and self.rq(rc) == 1
            assert (self.rq(rc + 8), self.rq(rc + 16)) == (2 + len(subs), 0)
            if get:
                _require(self.invoke(get, c) == rc and self.rq(rc) == 2, 'lookup reference')
                self.wq(rc, 1)  # drop the returned clone
            pointers = [self.rq(rc + ALLOCATION + i) for i in range(0, size, 8)]
            assert pointers.count(rc) == pointers.count(self.queue) == 1
            assert pointers.count(self.modules) <= 1
            offsets = [8 * pointers.index(ptr) if ptr in pointers else None
                       for ptr in (rc, self.queue, self.modules)]
            yield dict(op='add', name=name, site=site, add=add, size=size, offsets=offsets, subs=subs)


class Client(ClientRuntime, ModuleLayout):
    def __init__(self, seed, level, with_profile, trace_queue=True):
        super().__init__(seed, level, with_profile)
        self.client = self.alloc(72)
        addr = self.alloc(64)
        self.wr(addr, bytes(64))
        self.invoke(0x517690, self.client, addr, self.profile, max_steps=3_000_000)
        self.queue = self.rq(self.client)
        self.handler = self.client + 8
        self.modules = self.rq(self.client + 64)
        assert self.rq(self.handler) == self.queue
        assert self.rq(self.queue) == 24 and self.rq(self.modules + 8) == 20
        assert self.rq(self.modules) == 1 and self.rq(self.modules + 16) == 0
        assert len(self.registry) == 22 and len(self.subscriptions) == 69
        assert self.u32(0x9c10c0) == 70
        self.tick, self.conn, self.local = [rc + ALLOCATION for _, _, _, rc in self.registry[:3]]
        assert self.rq(self.local + 56) == self.profile
        assert not with_profile or self.rq(self.profile) == 8
        assert (self.rq(self.tick), self.u32(self.tick + 8)) == divmod(START, 10**9)
        assert self.u32(self.tick + 40) == 10**9
        self.actions = []
        self.calls = []
        if trace_queue:
            self.trace(0x3d3530, self.publish)
        for fn in (0x518240, 0x519840, 0x519450, 0x3d3630):
            self.trace(fn, self.callsite)

    def callsite(self, uc, pc):
        if pc == 0x518240:
            assert uc.reg_read(DI) == self.client
        elif pc == 0x3d3630:
            assert uc.reg_read(DI) == self.handler
        else:
            assert uc.reg_read(DI) == self.tick
            assert self.rq(self.modules + 16) == 0
            assert self.rq(self.tick - 8) == (1 << 64) - 1
        self.calls.append(pc)

    def publish(self, uc, _):
        assert uc.reg_read(DI) == self.queue + ALLOCATION
        event = uc.reg_read(SI)
        tag = self.rq(event) - HIGH
        row = [tag]
        if tag in (0, 7, 8, 14):
            row.append(self.u32(event + 8))
        elif tag == 13:
            row.extend([self.u32(event + 8), self.u32(event + 12)])
        elif tag in (59, 50, 52, 54):
            row.extend([self.u32(event + 32), self.rd(self.rq(event + 16), self.rq(event + 24)).decode()])
        elif tag == 66:
            assert self.u32(event + 8) == 1
            row.extend([self.u32(event + 16), self.u32(event + 12)])
        else:
            assert tag == 1, tag
        self.actions.append(row)

    def perform(self, op, *args):
        self.actions.clear()
        self.calls.clear()
        if op == 'frame':
            self.timer = START + args[0]
            self.invoke(0x518400, self.client, max_steps=10_000_000)
        elif op == 'tick':
            if args:
                self.wr(self.tick + 64, struct.pack('<I', args[0]))
                self.wr(self.tick + 16, struct.pack('<QI', *args[1:]))
            self.invoke(0x518240, self.client)
            assert self.calls == [0x518240, 0x519840]
            self.invoke(0x3d3630, self.handler)
        else:
            event = self.alloc(72)
            tag = {'connected': 7, 'player': 13, 'remove': 14}[op]
            self.wr(event, struct.pack('<Q' + 'I' * len(args), HIGH + tag, *args))
            self.invoke(0x3d3530, self.queue + ALLOCATION, event)
            self.invoke(0x3d3630, self.handler)
            _require(self.actions.pop(0) == [tag, *args], 'first queued event')
        assert self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0
        assert self.rq(self.modules + 16) == self.rq(self.tick - 8) == 0
        assert self.rq(self.tick - 24) == 1
        connected = bool(self.u32(self.local + 24))
        ids = [self.u32(self.rq(self.local + 8) + i * 4) for i in range(self.rq(self.local + 16))]
        if op == 'frame':
            # Exact boundary behavior, including the final unsuccessful probe.
            due = sum(row[0] == 0 for row in self.actions)
            assert self.calls == [0x519450, 0x518240, 0x519840, 0x3d3630] * due + [0x519450]
        return dict(op=op, args=args, emits=self.actions.copy(), ids=ids,
                    connection=self.u32(self.local + 28) if connected else None,
                    tick=self.u32(self.tick + 64), elapsed=[self.rq(self.tick + 16), self.u32(self.tick + 24)])


def rows():
    layout = None
    for seed, level, profile in [(1, None, False), (77, None, True), (12345, 17, True), (456, MASK, True)]:
        c = Client(seed, level, profile)
        actual = list(c.layout())
        if layout is None:
            layout = actual
            yield from layout
        else:
            assert layout == actual
        yield dict(op='new', profile=list(PROFILE) if profile else None, level=level, seed=seed)
        for command in [
            ('player', 1, 0), ('connected', 0), ('player', 2, 1), ('player', 3, 0),
            ('player', 3, 0), ('player', 5, 0), ('remove', 3), ('remove', 5),
            ('player', 7, 0), ('connected', MASK), ('player', MASK, MASK),
            ('player', 0, MASK), ('remove', MASK), ('connected', MASK),
            ('player', 0, MASK), ('remove', 0),
            ('frame', 0), ('frame', 16_666_665), ('frame', 16_666_666),
            ('frame', 16_666_667), ('frame', 50_000_000), ('frame', 1_000_000_000),
            ('tick',), ('tick', 59, 6, 983_333_333), ('tick', 59, 6, 983_333_334),
            ('tick', MASK, MASK + 1, 999_999_999), ('tick', MASK, (1 << 64) - 2, 999_999_999),
        ]:
            yield c.perform(*command)


def requests():
    """Run all 24 forwarding closures including serialization and both write loops."""
    c = Client(198, None, False, trace_queue=False)
    stream = c.rq(c.conn + 0x30) + ALLOCATION
    assert c.u32(stream) == MASK and c.rq(0x9bafb8) == 0x504500
    c.wr(stream, struct.pack('<I', 42))
    writes = []
    visits = []

    def write(uc):
        assert uc.reg_read(DI) == stream
        length = min(chunk, uc.reg_read(DX))
        writes.append(c.rd(uc.reg_read(SI), length))
        uc.reg_write(DX, length)
        return 0

    def string(text):
        data = text.encode()
        ptr = c.alloc(len(data) + 1)
        c.wr(ptr, data)
        return struct.pack('<QQQ', len(data), ptr, len(data))

    def frame():
        raw = b''.join(writes)
        writes.clear()
        assert int.from_bytes(raw[:2], 'big') == len(raw) - 2
        return raw.hex()

    assert c.rq(0x9bafc0) == 0x8f46b0
    c.hook(0x8f46b0, write)
    for addr in (0x3d89e0, 0x504500):
        c.trace(addr, lambda uc, pc: visits.append(pc))
    subs = list(c.layout())[1]['subs'][2:]
    assert len(subs) == 24
    for number, text, chunk in [
        (0, '', 65535),
        (1, 'x^2 + π\n\t"\\\0', 3),
        (1 << 31, '甲乙丙' * 32, 19),
        (MASK, 'Y\'=e^x', 1),
    ]:
        for tag, name, _ in subs:
            ev = c.alloc(72)
            c.wq(ev, HIGH + tag)
            if tag == 4:
                assert c.rq(0x9bbd78) == 0x504430
                c.invoke(0x504430, ev)
            elif tag in (8, 11, 12, 16, 17, 32):
                c.wr(ev + 8, struct.pack('<I', number))
            elif tag == 9:
                c.wr(ev + 8, struct.pack('<II', number, MASK - number))
            elif tag == 22:
                c.wr(ev + 8, string(text))
            elif tag in (34, 50, 52, 54, 59, 70):
                c.wr(ev + 8, string(text) + struct.pack('<I', number))
            elif tag == 66:
                c.wr(ev + 8, struct.pack('<III', number & 1, MASK - number, number))
            elif tag == 68:
                c.wr(ev + 8, bytes([number & 1]))
            else:
                assert tag in (1, 18, 19, 20, 21, 31, 38)
            visits.clear()
            c.invoke(0x3d3530, c.queue + ALLOCATION, ev)
            c.invoke(0x3d3630, c.handler)
            assert visits == [0x3d89e0, 0x504500]
            yield dict(tag=tag, name=name, number=number, text=text, chunk=chunk, frame=frame())

    # Disconnect is not one of the forwarded requests. The original handler
    # writes a single ConnectionRemoved, then closes its stream.
    closed = []
    close = c.rq(0x9ba980)
    _require(c.imports.pop(close) == 'close', 'socket close import')

    def close_stream(uc):
        closed.append(uc.reg_read(DI))
        return 0

    c.hook(close, close_stream)
    c.wr(c.conn, struct.pack('<II', 1, number))
    c.invoke(0x4592d0, c.conn)
    c.invoke(0x4592d0, c.conn)
    assert closed == [42] and c.u32(stream) == MASK
    yield dict(tag=6, name='connection_removed_event', number=number, text='', chunk=chunk, frame=frame())


def routes():
    """Run the server's two subscriptions and route to synthetic stream slots."""
    g = LinuxOracle()
    g.init_event_bus()
    server = g.rc(128)
    base = server + ALLOCATION
    g.wq(base + 0x28, 123456)
    g.wq(base + 0x30, 654321)
    g.wq(base + 0x68, g.queue)
    ctrl = g.alloc(40 * 16 + 32) + 40 * 16
    group = bytearray([255] * 16)
    streams = {}
    ids = [0, 1, 2, 7, 1 << 31, MASK]
    for cid in ids:
        key = g.alloc(4)
        g.wr(key, struct.pack('<I', cid))
        h = g.invoke(0x47dec0, base + 40, key)
        j = h & 15
        while group[j] != 255:
            j = (j + 1) & 15
        group[j] = h >> 57
        bucket = ctrl - (j + 1) * 40
        g.wr(bucket, struct.pack('<I', cid))
        streams[bucket + 36] = cid
    g.wr(ctrl, group * 2)
    g.wr(base + 8, struct.pack('<QQQQ', ctrl, 15, 14 - len(ids), len(ids)))
    # Enter the game_server_thread slice with a valid handler and Weak.
    sp = (emu.STACK + emu.STACK_SZ - 0x1000) & ~15
    g.wr(sp + 0x58, g.rd(g.handler, 56))
    g.uc.reg_write(R14, server)
    g.hook(0x450a32, lambda _: 0)
    g.invoke(0x45097c)
    g.wr(g.handler, g.rd(sp + 0x58, 56))
    actual = sorted((g.rq(row), g.rq(g.rq(slot + 16) + 32))
                    for row in g.buckets(g.handler + 8, 56)
                    for slot in g.buckets(row + 8, 24))
    assert actual == [(5, 0x45ac70), (10, 0x45ac70)]
    attempts, removed = [], []

    def send(uc):
        attempts.append(streams[uc.reg_read(DI)])
        return int(fail)  # opaque non-null io::Error on the failure path

    def publish(uc, _):
        ev = uc.reg_read(SI)
        if g.rq(ev) == HIGH + 6:
            assert g.rq(ev + 8) == HIGH
            removed.append(g.u32(ev + 32))

    g.hook(0x3d89e0, send)
    g.hook(0x45f160, lambda _: 0)  # drop the opaque error
    g.trace(0x3d3530, publish)
    for target in ids + [99]:
        for tag in (5, 10):
            for fail in (False, True):
                attempts.clear()
                removed.clear()
                ev = g.alloc(72)
                g.wr(ev, struct.pack('<QIII', HIGH + tag, target, 99, 5))
                g.invoke(0x3d3530, g.queue + ALLOCATION, ev)
                g.invoke(0x3d3630, g.handler)
                assert attempts == ([target] if target in ids else [])
                assert removed == (attempts if fail else [])
                yield dict(ids=ids, tag=tag, target=target, fail=fail,
                           attempts=attempts.copy(), removed=removed.copy())


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(rows()), write)
    jsonl(OUT.with_name('connection_route_truth.jsonl'), list(routes()), write)
    jsonl(OUT.with_name('client_request_truth.jsonl'), list(requests()), write)
