#!/usr/bin/env python3
"""Linux 2.0.60 level generation: RNG handle boundaries and manager borrows."""
import csv
import json

from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RSP as SP

from level_generator_oracle import Oracle, cases, HALF, HIGH, SID, TID
from linux_oracle import ROOT, fixture_mode, jsonl
from normal_oracle import PATH

FIX = ROOT / 'fixtures'
ACQUIRE = {
    0x3f1e6e: 'count', 0x3f1f5b: 'radius', 0x3f1fa7: 'x', 0x3f2013: 'y',
    0x465b24: 'entity_x', 0x465b7b: 'entity_y',
    0x49f229: 'center', 0x49f3d9: 'center', 0x4a5ee9: 'center',
}
UNIFORM = {0x3f1fb5: 'x', 0x3f2021: 'y', 0x465b38: 'entity_x', 0x465b8f: 'entity_y',
           0x49f23d: 'center', 0x49f3ed: 'center', 0x4a5efd: 'center'}
TERRAIN = {0: 0x49e570, 1: 0x49eab0, 2: 0x49f1c0, 3: 0x49f370, 12: 0x4a5e80, 16: 0x4a93e0}


class Sampling(Oracle):
    def __init__(self):
        self.roster = {}
        super().__init__()
        self.active = None
        self.groups = []
        self.direct = []
        for pc in (0x465a70, 0x465fd6, 0x3c2120, 0x3c66a0, 0x3c62b0, 0x3c64c0, 0x3f15b0,
                   0x46bd00, 0x3f19a0, 0x3f17a0, 0x46716a):
            self.trace(pc, self.observe)

    def manager(self, new, add, with_container=True):
        obj = super().manager(new, add, with_container)
        if new in (0x455760, 0x465910):
            self.roster[SID if new == 0x455760 else TID] = obj
        return obj

    def state(self, obj):
        # The container and the driver each keep one strong reference.
        return self.rq(obj - 24) - 2, self.rq(obj - 8)

    def managers(self, team=(0, 0), pos=(0, 0), obs=(0, 0)):
        got = tuple(map(self.state, (self.team, self.positions, self.obstacles)))
        assert got == (team, pos, obs), (got, team, pos, obs)
        for key, obj in self.roster.items():
            assert self.state(obj) == ((1, 1) if self.active == key else (0, 0))

    def observe(self, uc, pc):
        if pc == 0x465a70:
            assert self.active is None
            self.active = uc.reg_read(SI)
            self.managers()
        elif pc == 0x465fd6:
            self.managers()
            self.active = None
        elif pc == 0x46716a:
            assert self.active is None
            self.managers()
        elif self.active is not None:
            pos, obs = {
                0x3c2120: ((1, 0), (0, 0)),  # get_team
                0x3c66a0: ((2, 1), (0, 0)),  # get_all_positions
                0x3c62b0: ((2, 2), (0, 0)),  # get_position
                0x3f15b0: ((1, 0), (1, 1)),  # is_obstacle
                0x3c64c0: ((1, HIGH), (0, 0)),  # set_position
            }[pc]
            self.managers((1, 1), pos, obs)
        elif pc == 0x46bd00:
            assert self.rq(self.container + 16) == HIGH
            self.direct.append('lookup')
        elif pc in (0x3f19a0, 0x3f17a0) and self.state(self.obstacles)[0] == 1:
            self.managers(obs=(1, HIGH))
            assert self.rq(self.container + 16) == 0 and self.rq(self.rng) == 8
            self.direct.append('clear' if pc == 0x3f19a0 else 'add')

    def thread_rng(self, uc):
        assert self.rq(self.rng) == 8
        name = ACQUIRE[self.rq(uc.reg_read(SP))]
        if self.active is not None:
            self.managers((1, 1), (1, 0))
        elif name == 'center':
            self.managers(obs=(1, 0))
            self.direct.append('center')
        else:
            self.managers(obs=(1, HIGH))
        self.groups.append([name, ''])
        return super().thread_rng(uc)

    def next_word(self, uc):
        assert self.rq(self.rng) == 9 and uc.reg_read(DI) == self.rng + 16
        site = self.rq(uc.reg_read(SP))
        name, path = self.groups[-1]
        if name in ('count', 'radius'):
            self.groups[-1][1] += PATH[site]
        else:
            assert not path and UNIFORM[site] == name
            self.groups[-1][1] = 'u'
        return super().next_word(uc)

    def finish(self):
        assert self.rq(self.rng) == 8 and self.active is None
        self.managers()
        assert all(p for _, p in self.groups)
        assert len(self.consumed) == sum(len(p) for _, p in self.groups)


def layout():
    for spec, line in zip(cases(), (FIX / 'level_generator_truth.jsonl').read_text().splitlines(), strict=True):
        vm = Sampling()
        row = vm.place(*spec)
        assert json.dumps(row, separators=(',', ':')) == line, row['case']
        vm.finish()
        assert vm.groups == [['entity_x', 'u'], ['entity_y', 'u']] * sum(t[0] for t in row['trials'])
    flows = (FIX / 'level_generation_flow_truth.jsonl').read_text().splitlines()
    assert [json.loads(line)['accept_on'] for line in flows] == [None, 3, 6, 26]
    for line in flows:
        vm, expected = Sampling(), json.loads(line)
        assert vm.generate(expected['accept_on']) == expected
        vm.finish()
        assert all(len(path) == 1 for _, path in vm.groups)
        print('layout attempts', len(expected['staged']), 'handles', len(vm.groups), 'words', len(vm.consumed))


def campaign():
    with (FIX / 'campaign_callbacks.tsv').open() as f:
        anchors = {int(r['level']): int(r['linux'], 16) for r in csv.DictReader(f, delimiter='\t')
                   if r['role'] == 'terrain' and r['min_count'] == '-'}
    assert anchors == TERRAIN
    for level, pc in TERRAIN.items():
        center = level in (2, 3, 12)
        for word in ((0, HALF, HIGH) if center else (None,)):
            vm = Sampling()
            vm.words = iter([word] if center else [])
            # Each closure captures a reference to the container Rc.
            capture = vm.alloc(8)
            vm.wq(capture, vm.generator)
            vm.invoke(pc, capture, max_steps=10_000_000)
            vm.finish()
            assert vm.direct == ['lookup', 'clear'] + (['center', 'add'] if center else [])
            assert vm.groups == ([['center', 'u']] if center else [])
            yield dict(level=level, words=vm.consumed, groups=vm.groups, events=vm.queued())


def scatter():
    small = 0x2800000000000001
    tail = [0, 0, 0, HALF // 2, HALF]
    positive = [HIGH & ~255, *tail[1:]]
    wedge = [18188184211241312257, 0, 0x6a0000000000000b]
    for floor, words, paths in (
        (0, tail, ['xabab']),
        (1, tail + positive + [HIGH, 0], ['xabab', 'xabab', 'u', 'u']),
        (2, [small, *wedge, HALF, 0, HALF | 0xfff, HALF, 0, HIGH], ['x', 'xfx', 'u', 'u', 'xf', 'u', 'u']),
        (1, [*wedge[:2], small, 0, HIGH, 0, HALF, HIGH], ['xfx', 'xab', 'u', 'u']),
    ):
        vm = Sampling()
        vm.words = iter(words)
        weak = vm.rq(vm.container + 8)
        vm.wq(vm.container + 8, weak + 1)
        vm.invoke(0x466c40, vm.container, floor, max_steps=10_000_000)
        vm.finish()
        assert vm.rq(vm.container + 8) == weak and words == vm.consumed
        assert vm.direct == ['clear'] + ['add'] * floor
        assert vm.groups == [list(t) for t in zip(['count'] + ['radius', 'x', 'y'] * floor, paths, strict=True)]
        yield dict(floor=floor, words=words, groups=vm.groups, events=vm.queued())


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    layout()
    jsonl(FIX / 'level_sampling.jsonl', [*campaign(), *scatter()], write)
