"""Run the Windows life manager against the Linux event-pump fixtures, without a guest OS."""
import argparse
from collections import Counter
from itertools import groupby
import json
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE
from windows_machine import WindowsMachine


TRUTH = Path(__file__).resolve().parents[1] / 'fixtures/life_team_truth.jsonl'
LIFE = 'graphwar_life_manager', 'GraphwarLifeManager'
QUEUE = 'graphwar_event_queue', 'GraphwarEventQueue'
HIGH = 1 << 63


class Life(WindowsMachine):
    def __init__(self):
        super().__init__()
        self.memory_imports()
        assert self.rq(self.rq(0x1814c5bc0)) == 0  # GLOBAL_PANIC_COUNT
        self.query = self.method(LIFE, 'is_death_queued', 0x11aee0)
        self.queue = self.method(LIFE, 'set_queued_death', 0x11b2e0)
        self.tick = self.method(LIFE, 'handle_tick_event', 0x11b530)
        self.remove = self.method(LIFE, 'handle_entity_removed_event', 0x11b940)
        self.send = self.method(LIFE, 'send_all_info_events', 0x11b630)
        self.alive = self.method(LIFE, 'get_alive', 0x11be70)
        self.death = self.method(LIFE, 'get_death_tick', 0x11ad00)
        self.update = self.method(LIFE, 'set_alive', 0x11c040)
        self.ids = self.method(LIFE, 'get_all_entities', 0x11afa0)
        self.hook(self.method(QUEUE, 'add_event', 0x18c9c0), self.publish)

        # Construct just the idle tables, mutex and event-queue borrow flag.
        self.manager = self.alloc(72)
        self.data = self.alloc(120)
        self.events = self.alloc(96)
        self.wq(self.manager + 8, self.events)
        self.wq(self.manager + 16, self.data)
        empty = self.alloc(16)
        self.wr(empty, b'\xff' * 16)
        for n, table in enumerate((self.manager + 24, self.data + 24, self.data + 72)):
            self.wq(table, empty)
            self.wq(table + 32, 12345 + n)
            self.wq(table + 40, 45678 + n)
        self.emitted = []
        self.trace = []
        for address in (self.ids, 0x18011b6b8, 0x18011b800):
            self.uc.hook_add(UC_HOOK_CODE, self.observe, begin=address, end=address)

    def observe(self, uc, address, *_):
        phase = {self.ids: 'ids', 0x18011b6b8: 'lock', 0x18011b800: 'unlock'}[address]
        assert self.rd(self.data + 16, 1)[0] == int(phase == 'unlock')
        self.trace.append(phase)

    def publish(self, receiver, event, *_):
        assert receiver == self.events + 24 and self.rq(self.events + 16) == 2**64 - 1
        raw, entity, value = struct.unpack('<QII', self.rd(event, 16))
        tag = raw - HIGH
        assert tag in (27, 28)
        assert self.rd(self.data + 16, 1)[0] == int(self.replaying)
        self.trace.append('emit')
        self.emitted.append([tag, entity, value & 255 if tag == 27 else value])

    def apply(self, row):
        self.trace.clear()
        self.emitted.clear()
        op, args = row['op'], row['args']
        self.replaying = op == 'connect'
        if self.replaying:
            self.invoke(self.send, self.manager)
            assert self.trace == ['ids'] + ['lock', 'emit', 'unlock'] * len(row['ids'])
        elif op in ('tick', 'remove'):
            event = self.alloc(72)
            tag, target = (0, self.tick) if op == 'tick' else (14, self.remove)
            self.wr(event, struct.pack('<QI', HIGH + tag, args[0]))
            self.invoke(target, self.manager, event)
        elif op == 'queue':
            self.invoke(self.queue, self.manager, *args)
        elif op == 'set':
            self.wq(self.SP + 40, args[3])  # Win64 fifth argument, after return PC and shadow space
            self.invoke(self.update, self.manager, *args[:3])
        else:
            assert op in ('team', 'leave')
        assert self.rq(self.events + 16) == 0 and self.rd(self.data + 16, 1) == b'\0'
        expected = [e for e in row['emit'] if e[0] in (27, 28)]
        if self.replaying:
            expected.sort()
            self.emitted.sort()
        assert self.emitted == expected, (row, self.emitted)
        return len(expected)

    def verify(self, row):
        out = self.alloc(24)
        self.invoke(self.ids, out, self.manager)
        count = self.rq(out + 16)
        assert count == len(row['ids'])
        if count:
            assert sorted(struct.unpack(f'<{count}I', self.rd(self.rq(out + 8), 4 * count))) == row['ids']
        ctrl, mask, _, size = struct.unpack('<4Q', self.rd(self.manager + 24, 32))
        assert mask < 128 and size == len(row['pending'])
        pending = []
        for i, byte in enumerate(self.rd(ctrl, mask + 1)):
            if byte >= 128:
                continue
            tick, cap, ptr, length = struct.unpack('<I4xQQQ', self.rd(ctrl - (i + 1) * 32, 32))
            assert length <= cap < 128
            entities = list(struct.unpack(f'<{length}I', self.rd(ptr, length * 4))) if length else []
            pending.append([tick, entities])
        assert sorted(pending) == row['pending']
        hits = 0
        for entity, _, alive, death in row['states']:
            queued = any(entity in ids for _, ids in row['pending'])
            assert self.invoke(self.query, self.manager, entity)[0] & 255 == queued
            hits += queued
            assert self.invoke(self.alive, self.manager, entity)[0] & 255 == alive
            tag, tick = self.invoke(self.death, self.manager, entity)
            assert tag & 0xffff_ffff == int(death is not None)
            if death is not None:
                assert tick & 0xffff_ffff == death
        return hits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.parse_args()
    rows = [json.loads(line) for line in TRUTH.read_text().splitlines()]
    assert len(rows) == 63
    stats = Counter()
    for _, group in groupby(rows, key=lambda r: r['case']):
        win = Life()
        for row in group:
            stats['emissions'] += win.apply(row)
            stats['queued'] += win.verify(row)
            stats['queries'] += len(row['states'])
            stats['steps'] += 1
    assert stats == dict(steps=63, emissions=49, queries=261, queued=74), stats
    print('Windows life reads and event emissions match Linux', dict(stats))


if __name__ == '__main__':
    main()
