#!/usr/bin/env python3
"""Linux GameStateManager constructor and all seven queue callbacks.

Use the actual client registries and dispatch loops. For the callback matrix
only the role byte and the listed preconditions are injected; this is not a
trace of an entire server process or an assertion about transport ordering.
"""
import functools
import gc
import struct

from game_client_oracle import DX
from id_maker_oracle import StateOracle
from level_generator_oracle import Oracle
from linux_oracle import ROOT, _require, fixture_mode, jsonl
from manager_sync_oracle import HIGH, MASK, words

OUT = ROOT / 'fixtures/state_callbacks_truth.jsonl'
VECS = dict(players=24, pending=72, sync=96, votes=120, removed=144)


class Probe(StateOracle):
    def __init__(self, seed=77):
        super().__init__(seed)
        _require(self.step()['stream'] == [{'GameStateInfo': {'game_state': 'Connecting'}}], 'Connecting event')

    def ids(self, addr, items):
        data = self.alloc(len(items) * 4 + 4)
        self.wr(data, words(*items, 0))
        self.wr(addr, struct.pack('<QQQ', len(items), data, len(items)))

    def triggers(self, addr):
        pairs = []
        for bucket in self.buckets(addr, 32):
            tick, buf, length = self.u32(bucket), self.rq(bucket+16), self.rq(bucket+24)
            assert 0 < length <= 4
            for i in range(length):
                obj, table = struct.unpack('<QQ', self.rd(buf + 16*i, 16))
                assert obj == 1 and table == 0x959350
                assert [self.rq(table+n) for n in (0, 8, 16, 32)] == [0, 0, 1, 0x4759f0]
            pairs.append([tick, length])
        return sorted(pairs)

    def snapshot(self, addr):
        state = dict(name=self.rd(self.rq(addr+8), self.rq(addr+16)).decode())
        for name, off in VECS.items():
            length = self.rq(addr+off+16)
            assert length <= 32
            data = self.rd(self.rq(addr+off+8), length*4) if length else b''
            state[name] = list(struct.unpack('<' + 'I'*length, data))
        # These cases contain no residual shot vectors or disconnect strings.
        assert self.rq(addr+64) == 0 and self.rq(addr+168) == HIGH
        for name, off in [('back', 192), ('limit', 200)]:
            present = self.u32(addr+off)
            assert present in (0, 1)
            state[name] = self.u32(addr+off+4) if present else None
        state['triggers'] = self.triggers(addr+232)
        state['turn'] = self.u32(addr+280)
        for i, name in enumerate(('server', 'reset', 'lock', 'winner', 'state')):
            state[name] = self.rd(addr+284+i, 1)[0]
        return state

    def constructor(self, server):
        rc = self.invoke(0x477bc0, self.handler, self.queue, self.modules, server)
        addr = rc + 24
        assert [self.rq(addr+i) for i in (208, 216, 224)] == [rc, self.queue, self.modules]
        assert all(self.rq(addr+i) == 0 for i in (24, 48, 72, 96, 120, 144))
        assert self.rq(addr+56) == 8
        return dict(ctor=server, after=self.snapshot(addr), stream=self.step()['stream'])

    def case(self, server, state, tag, *, roster=0, timer=None, trigger=False,
             text='', owner=7, tick=1200, turn=0, back=None, lock=0, **vecs):
        addr = self.gsm
        self.wr(addr+280, words(turn) + bytes((server, 0, lock, 3, state)))
        self.wr(self.tick+64, words(1200))
        if timer is not None:
            self.wr(self.rq(self.managers[13]+24)+56, words(1, timer))
        if back is not None:
            self.wr(addr+192, words(1, back))
        for key, items in vecs.items():
            self.ids(addr + VECS[key], items)
        for i in range(roster):
            self.step(13, words(100+i, 7+i))
        if tag == 51:
            for sid in (200, 201):
                self.step(15, words(sid, 100))
        if trigger:
            self.invoke(0x472470, addr)
            _require(self.step()['stream'] == [{'GameStateInfo': {'game_state': 'ExecutingResults'}}], 'ExecutingResults event')
        before = self.snapshot(addr)
        if tag == 0:
            payload = words(tick)
        elif tag == 6:
            payload = struct.pack('<QQQI', HIGH, 0, 0, owner)
        elif tag == 37:
            payload = struct.pack('<dddI', 0.25, 0.5, -0.75, owner)
        elif tag in (51, 71):
            payload = self.string(text) + words(owner)
        else:
            assert tag in (5, 14)
            payload = words(owner)
        raw = self.alloc(72)
        self.wr(raw, (struct.pack('<Q', HIGH+tag)+payload).ljust(72, b'\0'))
        self.invoke(0x3d3530, self.queue+24, raw)
        stream = self.step()['stream']
        assert stream and self.u32(0x9c10c0) == 70
        return dict(tag=tag, roster=roster, timer=timer, before=before,
                    stream=stream, after=self.snapshot(addr))


    def vote(self, condition):
        # One player on 11, a spectator on 12 and a target. Keep the real
        # terrain and path callbacks intact, including the native ChaCha stream.
        self.invoke = functools.partial(self.invoke, max_steps=180_000_000)
        self.imports.pop(self.rq(0x9bbed0))
        self.hook(self.rq(0x9bbed0), Oracle.sincos.__get__(self))
        self.wr(self.gsm+284, bytes((1, 0, 0, 3, 1)))
        self.step(5, words(11))
        self.step(13, words(171, 11))
        self.step(15, words(172, 171))
        for entity in (171, 172):
            self.invoke(0x3c17d0, self.managers[10], entity, 0)
        self.step(5, words(12))
        self.step(23, words(175))
        if condition != 'one_team':
            self.invoke(0x3c17d0, self.managers[10], 175, 1)
        if condition == 'removed':
            self.ids(self.gsm+144, [99])
        if condition == 'level':
            self.step(29, self.string('Level 2'))
        self.invoke(0x4780c0, self.gsm, 2)
        self.step()
        calls = []
        for addr in (0x473d00, 0x474490, 0x466d20, 0x466c20, 0x4661a0, 0x46f690, 0x463da0):
            self.trace(addr, lambda uc, pc: calls.append(hex(pc)))
        votes = []
        for cid in (11, 11, 12):
            calls.clear()
            data = (struct.pack('<Q', HIGH+70)+self.string('-skip')+words(cid)).ljust(72, b'\0')
            raw = self.alloc(72)
            self.wr(raw, data)
            self.invoke(0x3dee00, cid, raw, self.alloc(128), self.gsm+216, self.gsm+224)
            stream = self.step()['stream']
            assert stream[0] == {'ChatMessage': {'entity_id': cid, 'message': '-skip'}}
            votes.append(dict(cid=cid, stream=stream, calls=list(calls), after=self.snapshot(self.gsm)))
        assert ('0x46f690' in calls) == (condition == 'start'), calls
        return dict(condition=condition, votes=votes)

    def soldier_counts(self, phase, skin):
        self.wr(self.gsm+284, bytes((1, 0, 0, 3, 1)))
        self.step(13, words(47, 55))
        if skin is not None:
            self.invoke(0x3c17d0, self.managers[10], 47, 1)
            for tag, value in [(51, skin), (53, 'face'), (55, 'hat')]:
                self.step(tag, self.string(value)+words(47))
        calls, changes = [], []
        self.trace(0x474a10, lambda uc, pc: calls.append('add'))
        self.trace(0x476830, lambda uc, pc: calls.append('remove'))

        def owned():
            return [self.u32(p) for p in self.buckets(self.managers[5]+24, 8)
                    if self.u32(p+4) == 47]

        for stage, want in [(1, 2), (phase, 2), (phase, 4), (phase, 7), (phase, 2),
                            (phase, 1), (phase, 0)]:
            self.wr(self.gsm+288, bytes((stage,)))
            before = owned()
            calls.clear()
            self.invoke(0x476320, self.gsm, 47, want)
            pending = self.snapshot(self.gsm)['removed']
            stream = self.step()['stream']
            assert not self.snapshot(self.gsm)['removed']
            changes.append(dict(state=stage, want=want, before=before, after=owned(),
                                calls=list(calls), pending=pending, stream=stream,
                                cursor=self.u32(0x9c10c0)))
        return dict(soldiers=changes, skin=skin)

    def setters(self, alive, limit):
        self.invoke(0x4638f0, self.managers[13], 7, 27)
        for side in (0, 1):
            self.invoke(0x3c17d0, self.managers[10], 27+side, side)
            self.invoke(0x454b40, self.managers[11], 27+side, (alive >> side) & 1, 0)
        # A live entity with no team must not win for either side.
        self.invoke(0x454b40, self.managers[11], 99, 1, 0)
        self.step()
        first = self.invoke(0x473520, self.gsm)
        teams = [first & 1, self.uc.reg_read(DX) & 1]
        self.invoke(0x472400, self.gsm, int(limit is not None), 17 if limit is None else limit)
        stream = self.step()['stream']
        states = []
        for state in range(8):
            self.ids(self.gsm+72, [9, 9, 10])
            self.invoke(0x4780c0, self.gsm, state)
            snap = self.snapshot(self.gsm)
            assert snap['limit'] == limit
            stream.extend(self.step()['stream'])
            states.append([snap[k] for k in ('state', 'winner', 'pending')])
        return dict(alive=alive, limit=limit, teams=teams, states=states, stream=stream)


def cases():
    for condition in ('start', 'one_team', 'removed', 'level'):
        yield Probe().vote(condition)
    for phase in range(8):
        yield Probe().soldier_counts(phase, None)
    for skin in ('bot_3', 'human'):
        yield Probe().soldier_counts(1, skin)
    for alive in range(4):
        for limit in [None, 0, 6, MASK]:
            yield Probe().setters(alive, limit)
    for role in (0, 1):
        yield Probe().constructor(role)
        for state in range(8):
            for pending in ([7, 8, 7, 9, 7], [7, 7], []):
                yield Probe().case(role, state, 37, pending=pending)
            for pending in ([7, 8, 7], [7]):
                yield Probe().case(role, state, 14, pending=pending, removed=[7, 6, 7, 6])
            for sync in ([7, 8, 7], [7, 7], []):
                yield Probe().case(role, state, 6, players=[7, 8, 7], sync=sync)
            yield Probe().case(role, state, 5, sync=[8])
            yield Probe().case(role, state, 71, text='-skip', players=[7, 8], votes=[8])
            yield Probe().case(role, state, 0, timer=1200)
            gc.collect()
        for n, lock in [(9, 0), (10, 0), (1, 1)]:
            yield Probe().case(role, 1, 5, roster=n, lock=lock)
        for who in (7, 8):
            yield Probe().case(role, 4, 6, owner=who, roster=2, sync=[who], players=[7, 8])
        for skin in ['bot', 'bot_', 'bot_3', 'BOT_3', '人类']:
            yield Probe().case(role, 1, 51, text=skin, owner=100, roster=1)
        for msg in ['-skip', '-Skip', '-skip ', ' -skip', '跳过']:
            yield Probe().case(role, 2, 71, text=msg, players=[7, 8], votes=[7])
        for tick in [1199, 1200, 1201, MASK]:
            yield Probe().case(role, 6, 0, back=1200, tick=tick)
            yield Probe().case(role, 5, 0, trigger=True, tick=tick)
            yield Probe().case(role, 2, 0, timer=1200, tick=tick, pending=[100])
        yield Probe().case(role, 5, 0, trigger=True, tick=1201, turn=MASK)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(cases()), write)
