#!/usr/bin/env python3
"""Run live manager updates and snapshot callbacks on a full Linux client.

Use the original dispatch, both levels of the subscriber table and the queue.
Capture each 72-byte event *after* dequeue so even inlined pushes are visible.
The text fixture contains the original serializer's JSON, never process data.
"""
import json
import struct

from game_client_oracle import Client, HIGH, MASK, SP
from linux_oracle import ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/manager_sync_truth.jsonl'


def words(*values):
    return struct.pack('<' + 'I' * len(values), *values)


class Sync(Client):
    def __init__(self, seed):
        super().__init__(seed, None, False, trace_queue=False)
        self.managers = [None] + [rc + 24 for _, _, _, rc in self.registry]
        self.delivered = []
        self.removal_calls = []
        self.trace(0x3d3841, self.dequeue)
        for index, row in enumerate(self.layout(), 1):
            for tag, _, callback in row['subs']:
                if tag == 14:
                    self.trace(callback, lambda uc, pc, i=index: self.removal_calls.append(i))

    def string(self, text):
        data = text.encode()
        ptr = self.alloc(len(data) + 1)
        self.wr(ptr, data)
        return struct.pack('<3Q', len(data), ptr, len(data))

    def dequeue(self, uc, pc):
        # 0x3d37f2 saved the discriminant, 0x3d3813..0x3d383d copied the payload.
        addr = uc.reg_read(SP) + 0x50
        self.delivered.append(self.rd(addr, 72))

    def wire(self, data):
        raw, out = self.alloc(72), self.alloc(24)
        self.wr(raw, data)
        self.invoke(0x504500, out, raw)
        cap, ptr, length = struct.unpack('<3Q', self.rd(out, 24))
        assert 0 < length <= cap < 1 << 16
        return json.loads(self.rd(ptr, length))

    def step(self, tag=None, body=b'', tick=None):
        self.delivered.clear()
        self.removal_calls.clear()
        event = None
        if tick is not None:
            self.wr(self.tick + 64, words(tick))
        if tag is not None:
            data = (struct.pack('<Q', HIGH + tag) + body).ljust(72, b'\0')
            assert len(data) == 72
            event = self.wire(data)
            raw = self.alloc(72)
            self.wr(raw, data)
            if tag in (0, 5):
                # Local Tick and NewConnection exercise the queue subscribers.
                # On the network a NewConnection would be translated into tag 7.
                self.invoke(0x3d3530, self.queue + 24, raw)
            else:
                self.invoke(0x3e2830, raw, self.client, self.client + 64)
        self.invoke(0x3d3630, self.handler)
        assert self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0
        effects = sorted(self.u32(b) for b in self.buckets(self.managers[14] + 24, 32))
        result = dict(event=event, tick=tick, stream=[self.wire(x) for x in self.delivered],
                      effects=effects)
        if self.removal_calls:
            assert len(self.removal_calls) % 15 == 0
            result['removal_order'] = self.removal_calls[:15]
            assert self.removal_calls == result['removal_order'] * (len(self.removal_calls) // 15)
        return result


def rows():
    for seed in (1, 77, 123, 12345):
        c = Sync(seed)
        yield dict(seed=seed, **c.step())
        yield c.step(30, words(1))  # Setup
        yield c.step(29, c.string('局 "A"'))
        for entity in (0, 17, MASK):
            yield c.step(23, words(entity))
            yield c.step(26, struct.pack('<dddI', -1.25, 0.5, 0.75, entity))
            for tag in (51, 53, 55, 60):
                name = '' if not entity else f'标记{entity}/{tag}'
                yield c.step(tag, c.string(name) + words(entity))
            yield c.step(61, struct.pack('<IBBB', entity, entity & 255, 2, 127))
            yield c.step(67, words(1, entity, entity))
            yield c.step(56, words(entity, entity & 3))
        yield c.step(23, words(17))
        yield c.step(60, c.string('覆盖') + words(17))
        yield c.step(67, words(0, MASK, 0))
        yield c.step(5, words(123))
        yield c.step(14, words(17))
        yield c.step(14, words(17))
        yield c.step(14, words(999))
        yield c.step(5, words(124))
        for eid, start in [(9, 0), (12, 1), (9, 100), (90, MASK)]:
            yield c.step(44, struct.pack('<ddIIB', 1.25, -2.5, eid, start, eid & 3))
        # The delivered event carries an unrelated value. Slot 14 reads slot 1.
        for tick in (3598, 3599, 3600, 3601, 3699, 3700):
            yield c.step(0, words(MASK - tick), tick=tick)
        yield c.step(13, words(20, 73))
        yield c.step(13, words(21, 73))
        for sid in (210, 211):
            yield c.step(15, words(sid, 20))
            yield c.step(26, struct.pack('<dddI', 7.25, 4.5, 10.0, sid))
            yield c.step(27, words(sid, sid == 210))
        yield c.step(15, words(212, 21))
        yield c.step(5, words(125))
        removed = c.step(14, words(20))
        order = removed['removal_order']
        death = [e['EffectInfo'] for e in removed['stream'] if 'EffectInfo' in e]
        assert len(death) == int(order.index(7) < order.index(5))
        if death:
            assert death[0]['effect_id'] == 70 and c.u32(0x9c10c0) == 71
        yield removed
        yield c.step(5, words(126))
        yield c.step(14, words(21))
        yield c.step(5, words(127))


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(rows()), write)
