#!/usr/bin/env python3
"""Trace the Linux room roster requests against real registered managers.

Use the original client registry with the server role byte set. The entropy
source is the same deterministic probe as id_maker_oracle. Capture only the
immediate queue writes and pre-dispatch removal list. Each removal ends a
scenario, before the subscribers can remove other entities.
"""
from game_client_oracle import DX, SI
from id_maker_oracle import LINUX
from linux_oracle import ROOT, fixture_mode, jsonl
from manager_sync_oracle import MASK, words
from state_callbacks_oracle import Probe

OUT = ROOT / 'fixtures/roster_requests_truth.jsonl'
ENTRIES = dict(join=0x4739c0, change=0x473e50, remove=0x475590, soldier=0x474a10)
LOOKUP = {0x46d8c0: 'players', 0x46e7a0: 'teams', 0x46dd00: 'colors', 0x46e580: 'soldiers'}
CHECK = {0x3c1b40: 'choose', 0x3c2120: 'team', 0x3c17d0: 'assign',
         0x464d10: 'paint', 0x3bf230: 'owned', 0x3d3530: 'send'}


class Roster(Probe):
    def __init__(self, seed):
        super().__init__()
        self.wr(LINUX, words(seed))
        self.tracing = False
        self.events, self.calls = [], []
        for pc in (*LOOKUP, *CHECK):
            self.trace(pc, self.capture)

    def capture(self, uc, pc):
        if not self.tracing:
            return
        if pc == 0x3d3530:
            self.events.append(self.rd(uc.reg_read(SI), 72))
        # Indices 4,10,21,5 = players, teams, colors, soldiers.
        borrow = tuple((self.rq(self.managers[i] - 8) + 1) % (1 << 64) - 1
                       for i in (4, 10, 21, 5))
        self.calls.append((LOOKUP.get(pc) or CHECK[pc], borrow))

    def request(self, op, arg, phase, locked):
        self.wr(self.gsm + 284, bytes((1, 0, locked, 3, phase)))
        self.events.clear()
        self.calls.clear()
        self.tracing = True
        before = self.u32(LINUX)
        ret = self.invoke(ENTRIES[op], self.gsm, arg)
        hi = self.uc.reg_read(DX)
        self.tracing = False
        after = self.u32(LINUX)
        events = [self.wire(raw) for raw in self.events]
        result = None
        if op == 'join':
            assert ret in (0, 1)
            if ret:
                result = hi & MASK
                assert result == before and events[0]['PlayerInfo']['player_id'] == result
            assert after == (before + ret) & MASK
        elif op != 'soldier':
            assert before == after
        removed = self.snapshot(self.gsm)['removed']
        self.check(op, phase, events)
        for i in (4, 5, 10, 21):
            assert self.rq(self.managers[i] - 8) == 0 and self.rq(self.managers[i] - 24) == 1
        if op != 'remove':
            assert not removed
            assert self.step()['stream'] == events
        return dict(op=op, arg=arg, phase=phase, lock=locked, result=result,
                    cursor=after, events=events, removed=removed)

    def check(self, op, phase, events):
        none = (0, 0, 0, 0)
        p, t, c = (-1, 0, 0, 0), (0, -1, 0, 0), (0, 0, -1, 0)
        if phase != 1:
            assert not self.calls and not events
            return
        names = [next(iter(e)) for e in events]
        if op == 'join':
            expected = [('players', none)]
            if events:
                assert names == ['PlayerInfo', 'TeamInfo', 'ColorInfo']
                expected += [('send', p), ('teams', none), ('choose', (0, 1, 0, 0)),
                             ('assign', t), ('send', t), ('colors', none), ('paint', c), ('send', c)]
        elif op == 'change':
            expected = [('teams', none), ('team', t)]
            if events:
                assert names == ['TeamInfo', 'ColorInfo'] + ['TeamInfo'] * (len(events) - 2)
                expected += [('assign', t), ('send', t), ('colors', none), ('paint', c), ('send', c),
                             ('soldiers', none), ('owned', (0, 0, 0, 1))]
                both = (0, -1, 0, 1)
                expected += [('assign', both), ('send', both)] * (len(events) - 2)
        elif op == 'remove':
            assert names in (['EntityRemoved'], ['BanConnectionRequest', 'EntityRemoved'])
            expected = [('players', none)] + [('send', none)] * len(events)
        else:
            # Soldier setup is only an input for the following team changes.
            assert names == ['SoldierInfo', 'TeamInfo', 'EntityEffectInfo']
            return
        assert self.calls == expected, (op, self.calls, expected)


def case(name, ops, *, seed=70, phase=1, locked=False):
    vm = Roster(seed)
    steps = []
    for op, arg in ops:
        assert not steps or steps[-1]['op'] != 'remove'
        steps.append(vm.request(op, arg, phase, locked))
    return dict(case=name, seed=seed, steps=steps)


def cases():
    for phase in range(8):
        yield case(f'phase-{phase}', [('join', 10), ('change', 70), ('remove', 70)],
                   phase=phase, locked=True)
    yield case('empty', [('change', 0), ('remove', MASK)])
    yield case('miss', [('join', 40), ('change', 5), ('remove', 5)])
    yield case('siblings', [('join', 30), ('join', 30), ('join', 55), ('remove', 71)])
    yield case('other', [('join', MASK), ('join', 0), ('remove', 70)])
    yield case('wrap', [('join', 7), ('join', 3), ('change', MASK), ('change', 0),
                        ('remove', MASK)], seed=MASK)
    yield case('owned', [('join', 22), ('join', 11), ('soldier', 70), ('soldier', 71),
                         ('soldier', 70), ('change', 70), ('change', 71), ('change', 70),
                         ('remove', 70)])
    # Equal player counts with a larger first-team roster.
    yield case('balance', [('join', 0), ('join', 1), ('soldier', 70), ('soldier', 70),
                           ('join', 2), ('remove', 74)])
    yield case('cap', [('join', i) for i in range(11)] +
               [('change', i) for i in (70, 72, 74, 76, 78)] + [('remove', 74)], locked=True)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    rows = list(cases())
    steps = [s for r in rows for s in r['steps']]
    jsonl(OUT, rows, write)
    print(len(rows), 'cases', len(steps), 'steps', sum(len(s['events']) for s in steps), 'events')
