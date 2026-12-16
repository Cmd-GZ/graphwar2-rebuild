#!/usr/bin/env python3
"""Linux 2.0.60 entity setup from the original client registry, before dispatch."""
from collections import Counter

from game_client_oracle import SI
from id_maker_oracle import LINUX
from linux_oracle import ROOT, fixture_mode, jsonl
from manager_sync_oracle import MASK, words
from state_callbacks_oracle import Probe

OUT = ROOT / 'fixtures/entity_setup_truth.jsonl'
ENTRIES = dict(add=0x474a10, remove=0x476830, count=0x476320, target=0x46f310, alive=0x470b70)
SLOTS = (5, 10, 16, 17, 9, 11)  # soldier, team, graphics, effect, target, life
LOOKUPS = (0x46e580, 0x46e7a0, 0x46d480, 0x46dae0, 0x46ee00, 0x46d6a0)
PUSH = 0x3d3530


class Entities(Probe):
    def __init__(self, seed, team, style):
        super().__init__()
        self.wr(self.gsm + 284, bytes((1, 0, 0, 3, 1)))
        # No player registration. Only owner ID 47 has the specified properties.
        if team is not None:
            self.invoke(0x3c17d0, self.managers[10], 47, team)
        for tag, value in zip((51, 53, 55), style, strict=True):
            if value is not None:
                self.step(tag, self.string(value) + words(47))
        self.step()
        self.wr(LINUX, words(seed))
        self.active = False
        self.calls, self.events = [], []
        for pc in (*LOOKUPS, PUSH, 0x3bf230, 0x3c2120, 0x441e30, ENTRIES['add'], ENTRIES['remove']):
            self.trace(pc, self.record)

    def record(self, uc, pc):
        if not self.active:
            return
        borrowed = tuple((self.rq(self.managers[i] - 8) + 1) % (1 << 64) - 1 for i in SLOTS)
        if pc == PUSH:
            raw = self.rd(uc.reg_read(SI), 72)
            self.events.append(raw)
            tag = raw[0]
            if tag == 27:
                slot = 0 if borrowed[0] else 4
                assert borrowed[slot] == 1 and borrowed[5] == -1
                assert borrowed.count(0) == 4
            else:
                slot = {14: None, 15: 0, 23: 4, 24: 1, 51: 2, 53: 2, 55: 2, 56: 3}[tag]
                assert borrowed == tuple(-int(j == slot) for j in range(6)), (tag, borrowed)
        elif pc in LOOKUPS:
            assert not any(borrowed)
            self.calls.append(LOOKUPS.index(pc))
        elif pc == 0x3bf230:
            assert borrowed == (1, 0, 0, 0, 0, 0)
        elif pc == 0x3c2120:
            assert borrowed == (0, -1, 0, 0, 0, 0)
        elif pc == 0x441e30:
            assert borrowed == (0, 0, 0, -1, 0, 0)
            assert self.events[-1][0] == 56
        else:
            assert not any(borrowed)
            self.calls.append('add' if pc == ENTRIES['add'] else 'remove')

    def request(self, op, phase, *args):
        self.wr(self.gsm + 288, bytes([phase]))
        self.calls.clear()
        self.events.clear()
        self.active = True
        self.invoke(ENTRIES[op], self.gsm, *args)
        self.active = False
        events = [self.wire(raw) for raw in self.events]
        assert self.rd(self.gsm + 288, 1) == bytes([phase])
        for i in SLOTS:
            assert self.rq(self.managers[i] - 8) == 0 and self.rq(self.managers[i] - 24) == 1
        assert self.rq(self.rq(self.gsm + 216) + 16) == 0
        removed = self.snapshot(self.gsm)['removed']
        return dict(op=op, phase=phase, args=args, calls=self.calls.copy(),
                    cursor=self.u32(LINUX), removed=removed, events=events)


def case(name, ops, *, team=None, style=(None, None, None), seed=70):
    vm = Entities(seed, team, style)
    return dict(case=name, seed=seed, team=team, style=style, steps=[vm.request(*op) for op in ops])


def cases():
    for phase in range(8):
        yield case(f'phase-{phase}', [('count', phase, 47, 1), ('add', phase, 48),
                                     ('remove', phase, 47), ('target', phase, phase & 1),
                                     ('alive', phase)])
    profiles = [(None, '', '帽'), ('', None, ''), ('bot', 'face', None), ('BOT_4', None, None),
                ('bot_', None, 'hat'), ('bot_测试', '', 'hat'), ('人类', '脸', ''), ('bot\0', 'x', 'y')]
    for i, style in enumerate(profiles):
        yield case(f'profile-{i}', [('add', 1, 47), ('add', 1, 99), ('target', 1, 0),
                                    ('target', 1, 1), ('alive', 1)], team=i % 2, style=style)
    yield case('wrap', [('alive', 0), ('add', 0, 47), ('target', 0, 1), ('add', 0, 47),
                        ('alive', 0), ('alive', 0)], seed=MASK, style=('bot_1', None, None))
    yield case('cap', [('count', 1, 47, 7), ('add', 1, 47), ('count', 1, 47, 5),
                       ('add', 1, 48), ('count', 1, 47, 2), ('remove', 1, 49),
                       ('count', 1, 48, 0), ('alive', 1)], team=1, style=('bot_5', 'face', 'hat'))


def main():
    write = fixture_mode(__doc__)
    rows = list(cases())
    jsonl(OUT, rows, write)
    steps = [s for row in rows for s in row['steps']]
    print(len(rows), 'cases', len(steps), 'steps', Counter(s['op'] for s in steps),
          sum(len(s['events']) for s in steps), 'events')


if __name__ == '__main__':
    main()
