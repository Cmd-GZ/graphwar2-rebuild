#!/usr/bin/env python3
"""Run the Linux play-screen constructor and both callbacks across client replacement.

Stub the typed Godot lookup, clone, draw and drop edges. Keep new_cyclic,
the two icon update functions, backend subscriptions, the replay client,
queue, proxies and weak dispatch.
"""
import json
import struct

from unicorn.x86_const import UC_X86_REG_R8 as R8, UC_X86_REG_RCX as CX

from backend_subscription_oracle import Subscriptions, HIGH, DI, SI, DX
from linux_oracle import ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/play_subscriptions.jsonl'
MASK = (1 << 64) - 1


class MissingNode(Exception):
    pass


class Play(Subscriptions):
    def __init__(self, missing=None):
        super().__init__()
        self.nodes = []
        self.visits = []
        self.missing = missing
        self.startup = []
        self.loader = self.rc(0x150)
        self.textures([0, 1], [0, 1])
        for addr in (0x4068f0, 0x4079b0, 0x407630, 0x405d20, self.rq(0x9ba8b8)):
            self.hook(addr, lambda _: 0)
        for addr in (0x3ab790, 0x3ab290, 0x3ab390):
            self.hook(addr, self.node)
        self.hook(self.rq(0x9bb028), self.z_index)
        self.hook(0x41ce80, self.texture)
        self.hook(0x3ec6f0, self.icon)
        self.hook(self.rq(0x9ba870), self.panic)
        self.trace(self.rq(0x9bb030), self.subscribed)
        self.trace(0x3dc630, self.begin)
        self.trace(0x3dc470, self.begin)
        self.trace(0x3dc8e7, self.released)
        self.trace(0x3dc9ab, self.released)
        self.trace(0x3dcb90, self.proxy)
        self.trace(0x3d22a0, self.weak)
        screen = self.invoke_sparse(0x3dc7f0, 44, 45, self.backend-24, self.loader)
        assert screen == self.screen and not missing
        assert self.rq(self.screen+32) == self.screen
        assert self.counts() == [1, 4, 0]
        assert self.rd(self.screen+24+0x88, 5) == bytes((0, 1, 0, 0, 7))

    def textures(self, view, names):
        # ViewFunctionMode and bool have different hash functions.
        key = self.alloc(1)
        for off, hash_fn, values, base in [(0xd8, 0x47e020, view, 200), (0x108, 0x47ef40, names, 300)]:
            p = self.loader + off
            self.wr(p+32, struct.pack('<2Q', 12345, 67890))
            ctrl = self.alloc(16*24 + 32) + 16*24
            group = bytearray([255]*16)
            for k in values:
                self.wr(key, bytes([k]))
                h = self.invoke_sparse(hash_fn, p+32, key)
                i = h & 15
                while group[i] != 255:
                    i = (i+1) & 15
                group[i] = h >> 57
                self.wr(ctrl-24*(i+1), struct.pack('<3Q', k, k+base, k+base+50))
            self.wr(ctrl, group*2)
            self.wr(p, struct.pack('<4Q', ctrl, 15, 14-len(values), len(values)))

    def node(self, uc):
        name = self.rd(uc.reg_read(CX), uc.reg_read(R8)).decode()
        self.nodes.append(name)
        self.startup.append(name)
        data = struct.pack('<3Q', 1, len(self.nodes)+100, len(self.nodes)+400)
        self.wr(uc.reg_read(DI), bytes(24) if name == self.missing else data)

    def z_index(self, uc):
        self.startup.append(('z', self.rq(uc.reg_read(DI)), uc.reg_read(SI)))

    def texture(self, uc):
        p = uc.reg_read(DI)
        uc.reg_write(DX, self.rq(p+8))
        return self.rq(p)

    def record(self, name, *args):
        self.startup.append((name, *args, *self.counts(), self.rq(self.backend-8), self.rq(self.loader+16)))

    def begin(self, uc, pc):
        self.screen = uc.reg_read(DI)-24
        self.record(hex(pc))

    def released(self, uc, pc):
        self.record('free')

    def subscribed(self, uc, pc):
        self.record(self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode())

    def icon(self, uc):
        self.record('icon', self.rq(uc.reg_read(DI)), self.rq(uc.reg_read(SI)))

    def panic(self, uc):
        loc = uc.reg_read(DI)
        assert self.rd(self.rq(loc), self.rq(loc+8)) == b'src/graphwar_play_screen_control.rs'
        raise MissingNode(self.startup, self.u32(loc+16), self.u32(loc+20))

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


def check_startup():
    play = Play()
    assert play.startup == [
        'ViewFunctionsLabel', ('z', 101, 10), 'TimerLabel', 'ViewFunctionButton',
        'ShowNames', 'PlayPauseButton', 'YButton',
        ('0x3dc630', 1, 2, MASK, 0, 0), ('icon', 103, 200, 1, 2, MASK, 0, 1),
        ('free', 1, 2, 0, 0, 0),
        ('0x3dc470', 1, 2, MASK, 0, 0), ('icon', 104, 301, 1, 2, MASK, 0, 1),
        ('function_info_event', 1, 3, 0, MASK, 0), ('free', 1, 3, 0, 0, 0),
        ('function_fire_event', 1, 4, 0, MASK, 0),
    ], play.startup
    locations = [(71, 127), (79, 90), (81, 107), (82, 90), (83, 101), (84, 84)]
    for name, (line, col) in zip(play.nodes, locations, strict=True):
        try:
            Play(name)
        except MissingNode as exc:
            assert exc.args == (play.startup[:play.startup.index(name)+1], line, col)
        else:
            raise AssertionError(name)
    hashes = []

    def live_key(uc, pc):
        # Ignore the separate hash calls used to build fixture buckets.
        if play.rq(play.loader+16) == 1:
            key = uc.reg_read(SI)
            hashes.append((pc, uc.reg_read(DI)-play.loader, key-play.screen-24, play.rd(key, 1)[0]))

    play.trace(0x47e020, live_key)
    play.trace(0x47ef40, live_key)
    choices = ([], [0], [1], [0, 1])
    for v in choices:
        for n in choices:
            play.textures(v, n)
            for state in range(4):
                view, names = state & 1, state >> 1
                play.wr(play.screen+24+136, bytes((view, names)))
                play.startup.clear()
                hashes.clear()
                play.wq(play.screen+16, MASK)
                expected = []
                for fn, node, key, base, keys in [
                    (0x3dc630, 103, view, 200, v), (0x3dc470, 104, names, 300, n)
                ]:
                    play.invoke_sparse(fn, play.screen+24)
                    expected.append((hex(fn), 1, 4, MASK, 0, 0))
                    if key in keys:
                        expected.append(('icon', node, base+key, 1, 4, MASK, 0, 1))
                    assert play.rq(play.loader+16) == 0
                play.wq(play.screen+16, 0)
                assert play.startup == expected
                wanted = []
                if v:
                    wanted.append((0x47e020, 0xf8, 0x88, view))
                if n:
                    wanted.append((0x47ef40, 0x128, 0x89, names))
                assert hashes == wanted, (v, n, hashes, wanted)
    print('6 required nodes, 2 icon guards, 2 weak captures and 64 texture cases matched')


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    check_startup()
    jsonl(OUT, list(Play().rows()), write)
