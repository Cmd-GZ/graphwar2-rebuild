#!/usr/bin/env python3
"""Run the Linux play-screen constructor and both callbacks across client replacement.

Stub Godot lookup, type checks and button drawing. Keep new_cyclic, both
backend subscriptions, the replay client, queue, proxies and weak dispatch.
"""
import json
import struct

from unicorn.x86_const import UC_X86_REG_R8 as R8, UC_X86_REG_RCX as CX

from backend_subscription_oracle import Subscriptions, HIGH, DI
from linux_oracle import ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/play_subscriptions.jsonl'
MASK = (1 << 64) - 1


class Play(Subscriptions):
    def __init__(self):
        super().__init__()
        self.nodes = []
        self.visits = []
        self.loader = self.rc(240)
        for addr in (0x4068f0, 0x4079b0, self.rq(0x9bb028), 0x3dc630, 0x3dc470):
            self.hook(addr, lambda _: 0)
        for addr in (0x3ab790, 0x3ab290, 0x3ab390):
            self.hook(addr, self.node)
        self.trace(0x3dcb90, self.proxy)
        self.trace(0x3d22a0, self.weak)
        self.screen = self.invoke_sparse(0x3dc7f0, 44, 45, self.backend-24, self.loader)
        assert self.rq(self.screen+32) == self.screen
        assert self.counts() == [1, 4, 0]
        assert self.rd(self.screen+24+0x88, 5) == bytes((0, 1, 0, 0, 7))

    def node(self, uc):
        self.nodes.append(self.rd(uc.reg_read(CX), uc.reg_read(R8)).decode())
        self.wr(uc.reg_read(DI), struct.pack('<3Q', 1, len(self.nodes)+100, len(self.nodes)+400))

    def counts(self):
        return list(struct.unpack('<3Q', self.rd(self.screen, 24)))

    def proxy(self, uc, pc):
        assert self.rq(uc.reg_read(DI)) == self.screen
        assert self.rq(self.table+16) == MASK
        self.visits.append([hex(pc), *self.counts()])

    def weak(self, uc, pc):
        assert uc.reg_read(DI) == self.screen
        self.visits.append([hex(pc), *self.counts()])

    def bindings(self):
        result = []
        for token, name, env, vt in sorted(self.entries()):
            assert self.rq(env) == self.screen and self.rq(vt+8) == 8
            assert self.rq(vt+32) == 0x3dcb90
            result.append([token, name, hex(vt), hex(self.rq(vt+32))])
        assert [r[1] for r in result] == ['function_info_event', 'function_fire_event']
        return result

    def emit(self, obj):
        text = json.dumps(obj).encode()
        data, event = self.alloc(len(text)), self.alloc(72)
        self.wr(data, text)
        self.invoke_sparse(0x5041b0, event, data, len(text))
        tag = self.rq(event) - HIGH
        assert tag < 74
        self.invoke_sparse(0x3d3530, self.queue+24, event)
        self.invoke_sparse(0x3d3630, self.client+8)
        return tag

    def rows(self):
        yield dict(op='new', nodes=self.nodes, counts=self.counts(), subscriptions=self.bindings())
        for iteration in range(2):
            self.start([])
            proxies = sorted(self.proxies())
            assert [(tag, token) for tag, _, token in proxies] == [(33, 2), (35, 1)]
            yield dict(op='client', proxies=proxies, counts=self.counts())
            for obj in [
                {'TurnInfo': {'player_id': 50, 'soldier_id': 51}},
                {'FunctionInfo': {'owner_id': 51, 'function': 'x', 'corrected_function': None}},
                {'FunctionFire': {'soldier_id': 51}},
            ]:
                self.wr(self.screen+24+0x8b, b'\0')
                before = self.rd(self.screen+24, 144)
                self.visits = []
                tag = self.emit(obj)
                after = self.rd(self.screen+24, 144)
                changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
                dirty = tag in (33, 35)
                assert changed == ([0x8b] if dirty else []) and after[0x8b] == int(dirty)
                assert len(self.visits) == 2 * dirty and self.counts() == [1, 4, 0]
                yield dict(op='event', event=obj, tag=tag, visits=self.visits, dirty=dirty, counts=self.counts())
        # Model both remaining weak captures after the target and its
        # self-handle have been dropped. Do not invoke any Godot destructor.
        self.wr(self.screen, struct.pack('<QQQ', 0, 2, 0))
        self.visits = []
        before = self.rd(self.screen+24, 144)
        tag = self.emit(obj)
        assert self.rd(self.screen+24, 144) == before
        assert self.counts() == [0, 2, 0] and len(self.visits) == 2
        yield dict(op='expired', event=obj, tag=tag, visits=self.visits, counts=self.counts())


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(Play().rows()), write)
