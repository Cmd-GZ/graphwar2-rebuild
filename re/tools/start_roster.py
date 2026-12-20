#!/usr/bin/env python3
"""Track the roster through a Linux server tick and a concurrent start request.

Use the original 20-manager server and the normal TCP codec with scripted
listener, streams, clock and entropy. Do not skip terrain or turn generation.
"""
from collections import Counter
import gc

from unicorn.x86_const import UC_X86_REG_R14, UC_X86_REG_RAX, UC_X86_REG_RCX

from level_generator_oracle import Oracle
from server_connection_oracle import DI, HIGH, ROOT, SI, SP, V4, V6, Server, frame, fixture_mode, jsonl

OUT = ROOT / 'fixtures/start_roster_truth.jsonl'
CASES = ('disconnect', 'remove', 'less', 'join', 'bot', 'switch')
SITES = {0x474490: 'setup', 0x466d20: 'terrain', 0x46f690: 'start', 0x46fa55: 'players'}


class Room(Server):
    def __init__(self, key):
        super().__init__(seed=key)
        self.bind_function_math()
        self.imports.pop(self.rq(0x9bbed0))
        self.hook(self.rq(0x9bbed0), Oracle.sincos.__get__(self))
        for pc in (0x3d3530, 0x3d3841, *SITES):
            self.trace(pc, self.observe)
        self.gaps = []
        self.path = []
        self.at_setup = None
        self.checked = 0
        self.turn_words = []
        self.orders = []
        self.shuffling = False
        for pc in (0x46fa7e, 0x46fa83, 0x483321, 0x46fda8, 0x46fe9a):
            self.trace(pc, self.draw)

    def draw(self, uc, pc):
        if pc == 0x46fa7e:
            self.shuffling = True
            count = uc.reg_read(SI)
            self.buffer = uc.reg_read(DI)
            keys = [self.u32(p) for p in self.buckets(self.managers[4] + 24, 8)]
            assert count == len(keys)
            assert keys == [self.u32(self.buffer + 4 * i) for i in range(count)]
            self.orders.append(keys)
        elif pc == 0x46fa83:
            self.shuffling = False
            self.orders.append([self.u32(self.buffer + 4 * i) for i in range(len(self.orders[0]))])
        elif pc == 0x46fda8:
            value = uc.reg_read(UC_X86_REG_RAX)
            self.turn_words.extend([value & 0xffffffff, value >> 32])
        elif pc == 0x46fe9a:
            turn = self.rq(self.managers[13] + 24)
            count, buf = self.rq(turn + 40), self.rq(turn + 32)
            assert count == len(self.orders[0])
            self.orders.append([self.u32(buf + 4 * i) for i in range(count)])
        elif self.shuffling:
            source, index = uc.reg_read(UC_X86_REG_R14), uc.reg_read(UC_X86_REG_RCX)
            assert index < 64
            self.turn_words.append(self.u32(source + 16 + 4 * index))

    def process_events(self):
        self.head = None
        self.invoke_sparse(0x3d3630, self.handler)

    def maps(self):
        players = {self.u32(k): self.u32(k + 4) for k in self.buckets(self.managers[4] + 24, 8)}
        team = self.rq(self.managers[10] + 24) + 24
        teams = {self.u32(k): self.rd(k + 4, 1)[0] for k in self.buckets(team, 8)}
        return players, teams

    def snapshot(self):
        players, teams = self.maps()
        assert players.keys() <= teams.keys()
        soldiers = {self.u32(k): self.u32(k + 4) for k in self.buckets(self.managers[5] + 24, 8)}
        ids = sorted([pid, owner, teams[pid], list(soldiers.values()).count(pid)]
                     for pid, owner in players.items())
        ptr, count = self.rq(self.gsm + 152), self.rq(self.gsm + 160)
        assert count <= 1
        pending = [self.u32(ptr + 4 * i) for i in range(count)]
        removed = [['soldier', soldiers[k]] if k in soldiers else ['player', k] for k in pending]
        return dict(roster=ids, pending=removed, state=self.rd(self.gsm + 288, 1)[0])

    def observe(self, uc, pc):
        if pc in SITES:
            self.path.append(SITES[pc])
            state = self.snapshot()
            if pc == 0x474490:
                assert self.at_setup is None
                self.at_setup = state
            else:
                assert self.at_setup == state and not state['pending']
            return
        players, teams = self.maps()
        missing = sorted(players.keys() - teams.keys())
        if pc == 0x3d3530:
            if missing:
                tag = self.rq(uc.reg_read(SI)) - HIGH
                assert tag in (13, 14, 25)
                self.gaps.append([tag, *missing])
        else:
            assert not missing, missing
            self.checked += 1
            if self.head is None and self.rq(uc.reg_read(SP) + 0x50) != HIGH:
                self.head = self.snapshot()

    def pump(self, tick, inputs, accept=()):
        self.gaps.clear()
        self.checked = 0
        row = self.step(tick, receive=inputs, accept=accept)
        assert self.checked == len(row['stream']) > 0
        events = row['stream']
        if self.head is None:
            assert len(events) == 1 and 'Tick' in events[0]
            self.head = self.snapshot()
        return dict(tick=tick, accept=accept, receive=row['receive'], dispatch=row['dispatch'],
                    gaps=self.gaps.copy(), checked=self.checked, head=self.head, end=self.snapshot(),
                    states=[e['GameStateInfo']['game_state'] for e in events if 'GameStateInfo' in e],
                    turns=[e['TurnInfo']['player_id'] for e in events if 'TurnInfo' in e],
                    closed=row['closed'])


def run(n, case, later, key):
    vm = Room(key)
    fds = range(8, 8+n)
    hello = frame('NewConnectionRequest', major_version='2.0', minor_version='60')
    steps = [vm.pump(1, [(fd, hello) for fd in fds],
                     [(fd, (V4, V6, V4)[fd - 8]) for fd in fds])]
    for fd in fds:
        steps.append(vm.pump(fd - 6, [(fd, frame('NewPlayerRequest', connection_id=81+fd))]))
    last = steps[-1]['end']['roster'][-1][0]
    assert len(steps[-1]['end']['roster']) == n
    begin = frame('GameStartRequest')
    msg = {
        'disconnect': None,
        'remove': frame('RemovePlayerRequest', player_id=last),
        'less': frame('RemoveSoldierRequest', player_id=last),
        'join': frame('NewPlayerRequest', connection_id=89),
        'bot': frame('NewBotRequest', connection_id=89, level=3),
        'switch': frame('ChangeTeamRequest', player_id=last),
    }[case]
    if later:
        steps.append(vm.pump(len(steps)+1, [(8 if msg else fds[-1], msg)]))
        inputs = [(8, begin)]
    else:
        inputs = [(8, msg+begin)] if msg else [(8, begin), (fds[-1], None)]
    steps.append(vm.pump(len(steps)+1, inputs))
    assert vm.path == (['setup', 'terrain', 'start', 'players'] if steps[-1]['turns'] else ['setup'])
    assert not vm.shuffling and bool(vm.turn_words) == bool(steps[-1]['turns'])
    if vm.orders:
        keys, shuffled, order = vm.orders
        assert sorted(keys) == sorted(shuffled) == sorted(order)
        assert steps[-1]['turns'] == [order[1]]
    return dict(action=case, later=later, key=key, target=last, at_setup=vm.at_setup,
                path=vm.path, orders=vm.orders, words=vm.turn_words, steps=steps)


def cases():
    for n in (2, 3):
        boot = {}
        trials = []
        outcome = set()
        for action in CASES:
            for later in (False, True):
                overlap = action == 'disconnect' and not later
                for key in ((4, 2, 5, 8 if n == 2 else 7) if overlap else (4,)):
                    gc.collect()
                    row = run(n, action, later, key)
                    steps = row['steps']
                    initial = steps[:n+1]
                    assert boot.setdefault(str(key), initial) == initial
                    row['steps'] = steps[n+1:]
                    end = steps[-1]
                    if overlap:
                        order = tuple(tag for owner, tag in end['dispatch'])
                        outcome.add((order, row['target'] in end['turns']))
                    trials.append(row)
        assert outcome == {(order, gone) for order in ((31, 6), (6, 31)) for gone in (False, True)}
        yield dict(players=n, boot=boot, trials=trials)


def main():
    write = fixture_mode(__doc__)
    rows = list(cases())
    trials = [case for group in rows for case in group['trials']]
    steps = [s for group in rows for case in group['trials']
             for s in group['boot'][str(case['key'])] + case['steps']]
    print(len(trials), 'rooms,', len(steps), 'ticks,', sum(s['checked'] for s in steps), 'queue reads')
    print('publishing with a gap:', dict(Counter(g[0] for s in steps for g in s['gaps'])))
    print('started:', sum('start' in c['path'] for c in trials))
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
