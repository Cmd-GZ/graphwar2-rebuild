#!/usr/bin/env python3
"""Exercise Linux Backend subscriptions through the embedded GameClient.

Only the consumer behind each stored FnMut is a probe. The registry, both
ID allocations, proxy closures, client initialization, event loop, stop and
replacement run in the supplied image. No game server or scene is needed.
"""
import struct

from game_client_oracle import DI, DX, SI, HIGH
from linux_oracle import ROOT, fixture_mode, jsonl
from replay_player_oracle import Backend

OUT = ROOT / 'fixtures/backend_subscription_truth.jsonl'
NEXT = 0x9c10c0
PROXY = 0x961fa8


class Subscriptions(Backend):
    def __init__(self):
        super().__init__()
        self.table = self.rq(self.backend + 0x1d8)
        assert self.rq(self.table) == 1
        self.notifications = []

    def ready(self, uc, _):
        # Reentry appends to the probes in ClientRuntime. Select the new
        # client rather than the first client's (already released) modules.
        assert uc.reg_read(DI) == self.backend
        if not self.rq(self.client) or self.rq(self.client) == getattr(self, "queue", None):
            return
        assert self.rq(self.table) == 1
        self.queue = self.rq(self.client)
        self.tick = self.registry[-22][-1] + 24
        self.gsm = self.registry[-16][-1] + 24

    def entries(self):
        for key in self.buckets(self.table + 24, 48):
            name = self.rd(self.rq(key + 16), self.rq(key + 24)).decode()
            yield self.u32(key), name, self.rq(key + 32), self.rq(key + 40)

    def proxies(self):
        if not self.rq(self.client):
            return
        for header in self.buckets(self.client + 16, 56):
            for item in self.buckets(header + 8, 24):
                if self.rq(item + 16) == PROXY:
                    env = self.rq(item + 8)
                    assert self.rq(env) == self.table
                    assert self.rq(PROXY + 8) == 16 and self.rq(PROXY + 32) == 0x5153f0
                    yield self.rq(header), self.u32(item), self.u32(env + 8)

    def effect(self, effect_id, tick=9, kind='ExplosionEffect', x=-2.5, y=4.0):
        text = (f'{{"EffectInfo":{{"effect_id":{effect_id},"effect_type":"{kind}",'
                f'"start_tick":{tick},"pos_x":{x},"pos_y":{y}}}}}').encode()
        data, event = self.alloc(len(text)), self.alloc(72)
        self.wr(data, text)
        self.invoke_sparse(0x5041b0, event, data, len(text))
        assert self.rq(event) == HIGH + 44
        self.invoke_sparse(0x3d3530, self.queue + 24, event)
        self.invoke_sparse(0x3d3630, self.client + 8)

    def advance(self):
        self.invoke_sparse(0x518240, self.client)
        self.invoke_sparse(0x3d3630, self.client + 8)


class Probe(Subscriptions):
    def __init__(self):
        super().__init__()
        self.hook(0x4e2a30, self.record)

    def record(self, uc):
        assert self.rq(self.table + 16) == 2**64 - 1
        ev = uc.reg_read(SI)
        tag = self.rq(ev) - HIGH
        assert tag in (0, 44)
        value = self.u32(ev + (8 if tag == 0 else 24))
        self.notifications.append((self.u32(uc.reg_read(DI)), tag, value))

    def subscribe_probe(self, name, token):
        ptr, target = self.alloc(len(name)), self.alloc(24)
        self.wr(ptr, name.encode())
        self.wq(target, token)
        self.invoke_sparse(0x514b40, self.backend, ptr, len(name), target, 0x95fb78)
        self.wr(ptr, bytes(len(name)))  # invalidate the borrowed input

    def run(self, op, arg=0):
        if op.endswith('_event'):
            self.subscribe_probe(op, arg)
        elif op == 'seed':
            self.wr(NEXT, struct.pack('<I', arg))
        elif op == 'open':
            self.start([])
        elif op == 'stop':
            self.invoke_sparse(0x5147f0, self.backend)
            assert self.rq(self.backend) == 2 and not self.rq(self.client)
        elif op == 'again':
            self.invoke_sparse(0x514d80, self.backend)
        elif op == 'tick':
            self.advance()
        elif op == 'effect':
            self.effect(arg)
        elif op == 'missing':
            self.wq(self.table, self.rq(self.table) + 1)
            name = self.alloc(10)
            self.wr(name, b'tick_event')
            self.invoke_sparse(0x515320, self.table, self.client, name, 10, arg)
        else:
            raise ValueError(op)
        regs = sorted((i, name, self.u32(env)) for i, name, env, vtable in self.entries()
                      if vtable == 0x95fb78)
        proxies = sorted(self.proxies())
        assert self.rq(self.table + 16) == 0 and self.rq(self.table + 48) == len(regs)
        assert self.rq(self.table) == len(proxies) + 1
        # RandomState determines the order of IDs within each registration
        # pass, and of deliveries of one event. Keep multiplicity.
        result = dict(op=op, arg=arg, next_id=self.u32(NEXT), registry=regs,
                      proxies=sorted((tag, slot) for tag, _, slot in proxies),
                      ids=sorted(i for _, i, _ in proxies),
                      profile=self.rq(self.profile) - 8,
                      seen=sorted(self.notifications))
        self.notifications.clear()
        return result


class Routes(Probe):
    """Replace only the server port query, TCP thread start and log sink."""

    def __init__(self):
        super().__init__()
        self.hook(0x44f2b0, self.read_port)
        self.hook(0x45a340, self.connect)
        for slot in (0x9ba768, 0x9ba770):
            self.hook(self.rq(slot), lambda _: 0)
        self.addr = self.alloc(32)
        self.wr(self.addr, struct.pack('<Hxx16s8xHxx', 1, self.rd(0x19d440, 16), 12000))
        self.port = None
        self.calls_to_connect = []

    def read_port(self, uc):
        assert uc.reg_read(DI) == self.backend + 0x60
        uc.reg_write(DX, self.port or 0)
        return int(self.port is not None)

    def connect(self, uc):
        conn = uc.reg_read(DI)
        assert conn == self.registry[-22][-1] + 24
        assert self.registry[-1][1] == 0x469c70
        self.calls_to_connect.append((self.u32(NEXT), self.u32(conn + 36) & 0xffff))

    def ready(self, uc, pc):
        if self.registry[-1][1] != 0x469c70:
            return super().ready(uc, pc)
        self.queue = self.rq(self.client)
        assert self.rq(self.table) == 1

    def routes(self):
        b = self.backend
        self.subscribe_probe('tick_event', 1)
        for op in ('empty', 'no-server', 'no-port', 'replay', 'local', 'remote',
                   'stop', 'remote', 'local', 'stop'):
            self.calls_to_connect.clear()
            if op == 'no-server':
                assert self.rq(b + 0x60) == 4
                self.invoke_sparse(0x515590, b)
            elif op == 'no-port':
                self.wq(b + 0x60, 0)
                self.invoke_sparse(0x515590, b)
            elif op == 'replay':
                self.start([])
            elif op == 'local':
                self.port = 11000
                self.invoke_sparse(0x515590, b)
            elif op == 'remote':
                self.invoke_sparse(0x5159a0, b, self.addr)
            elif op == 'stop':
                self.invoke_sparse(0x5147f0, b)
            room = self.rd(self.rq(b + 0x100), self.rq(b + 0x108)).decode()
            events = []
            if self.rq(self.client):
                cap, buf, head, n = struct.unpack('<4Q', self.rd(self.queue + 24, 32))
                for i in range(n):
                    ev = buf + (head + i) % cap * 72
                    tag = self.rq(ev) - HIGH
                    if tag == 30:
                        assert self.rd(ev + 8, 1) == b'\0'
                    else:
                        assert tag == 22
                        assert self.rd(self.rq(ev + 16), self.rq(ev + 24)).decode() == room
                    events.append(tag)
            yield dict(op=op, next_id=self.u32(NEXT), queued=events, room=room,
                       replay=self.rq(b) != 2, port=self.calls_to_connect.copy(),
                       proxy_ids=sorted(i for _, i, _ in self.proxies()),
                       profile=self.rq(self.profile) - 8)



def rows():
    x = Probe()
    for step in [
            ('tick_event', 10), ('effect_info_event', 20), ('again',), ('open',),
            ('tick',), ('effect', 7), ('tick_event', 30), ('tick',),
            ('again',), ('tick',), ('effect', 11), ('stop',), ('stop',),
            ('effect_info_event', 40), ('open',), ('tick',), ('effect', 27),
            ('open',), ('tick',), ('effect', 29), ('missing', 999), ('tick',),
            # Force an ID collision with an existing tick subscription.
            ('seed', 1), ('effect_info_event', 50), ('tick',), ('effect', 42),
            ('stop',), ('seed', 0xffffffff), ('tick_event', 60), ('tick_event', 70),
            ('open',), ('tick',), ('effect', 0xffffffff), ('stop',)]:
        yield x.run(*step)


def invalid_name():
    class Rejected(Exception):
        pass

    def panic(uc):
        assert x.rd(uc.reg_read(DI), uc.reg_read(SI)) == b'explicit panic'
        raise Rejected

    x = Probe()
    x.hook(x.rq(0x9ba608), panic)
    x.subscribe_probe('unknown_event', 81)
    assert x.u32(NEXT) == 2
    try:
        x.start([])
    except Rejected:
        assert x.u32(NEXT) == 71  # no second ID was allocated
        return
    raise AssertionError('missing panic on invalid dispatch name')


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    invalid_name()
    jsonl(OUT, list(rows()), write)
    jsonl(OUT.with_name('backend_route_truth.jsonl'), list(Routes().routes()), write)
