#!/usr/bin/env python3
"""Run the supplied Linux ordinary level predicate with explicit path rows."""
import gc

from unicorn.x86_const import UC_X86_REG_RAX as AX, UC_X86_REG_R13 as R13, UC_X86_REG_R15 as R15

from campaign_open_oracle import ControlledPaths, SI
from level_generator_oracle import Oracle
from linux_oracle import ROOT, fixture_mode, jsonl
from state_callbacks_oracle import Probe


class Balance(Oracle, ControlledPaths):
    def __init__(self, soldiers, teams, paths):
        super().__init__()
        self.soldiers = self.manager(0x455760, 0x46a170)
        for entity in soldiers:
            self.invoke(0x442330, self.soldiers + 24, entity, 800)
        for entity, team in teams.items():
            self.invoke(0x3c17d0, self.team, entity, team)
        self.prepare_paths(paths)
        self.paths, self.lookups, self.path_calls = paths, [], 0
        self.roster, self.rows, self.counts = [], [], None
        self.cross = None
        self.lifetime = []
        for pc in (0x4661a0, 0x466207, 0x466211, 0x46624d, 0x46636b, 0x4664c1, 0x46656d,
                   0x46657a, 0x4666d0, 0x466860, 0x4668f3, 0x46695d, 0x466972, 0x466991,
                   0x466a65, 0x466ab7):
            self.trace(pc, self.observe)

    def state(self, obj):
        return self.rq(obj - 24) - 2, self.rq(obj - 8)

    def observe(self, uc, pc):
        # Strong count above driver + module, and signed RefCell borrow count.
        weak = self.rq(self.container + 8) - self.base
        soldier, team = self.state(self.soldiers), self.state(self.team)
        if pc in (0x46636b, 0x4664c1, 0x46656d):
            assert (weak, soldier, team) == (2, (1, 1), (1, 1))
            if pc == 0x46636b:
                self.roster.append(uc.reg_read(SI))
            elif pc == 0x4664c1:
                self.rows.append(uc.reg_read(SI))
        elif pc in (0x4666d0, 0x466860):
            assert (weak, soldier, team) == (2, (1, 1), (1, 0))
        elif pc == 0x4668f3:
            self.counts = [uc.reg_read(R13) & 0xffffffff, uc.reg_read(R15) & 0xffffffff]
        else:
            if pc == 0x46657a:
                self.cross = uc.reg_read(AX) & 255
            self.lifetime.append((pc, weak, soldier, team))

    def check(self, name, soldiers, teams):
        capture = self.alloc(8)
        arg = self.alloc(8)
        self.wq(capture, self.container)
        self.wq(arg, capture)
        self.base = self.rq(self.container + 8) + 1
        self.wq(self.container + 8, self.base)
        assert self.rq(0x957fa8 + 32) == 0x4661a0
        result = self.invoke(0x4661a0, arg) & 255
        free, held, read = (0, 0), (1, 0), (1, 1)
        assert self.lifetime == [
            (0x4661a0, 0, free, free), (0x466207, 2, free, free), (0x466211, 2, free, free),
            (0x46624d, 2, read, free), (0x46657a, 2, read, held), (0x46695d, 2, read, held),
            (0x466972, 2, read, free), (0x466991, 2, free, free), (0x466a65, 2, free, free),
            (0x466ab7, 0, free, free),
        ], (name, self.lifetime)
        assert self.path_calls == 1 and self.cross in (0, 1) and result in (0, 1)
        assert sorted(self.roster) == sorted(soldiers)
        assert len(self.rows) == len(set(self.rows)) and set(self.rows) <= self.paths.keys()
        assert not self.cross or sorted(self.rows) == sorted(self.paths)
        groups = [[k for k in self.roster if teams.get(k) == t] for t in (0, 1)]
        equal = len(groups[0]) == len(groups[1])
        assert equal == (self.counts is not None)
        # Empty HashMaps need no key hash. Otherwise a failed cross check
        # does not suppress internal counting for equally sized teams.
        assert self.lookups == (groups[0] + groups[1] if equal and self.paths else [])
        return dict(name=name, soldiers=soldiers, teams=teams, paths=self.paths, roster=self.roster,
                    rows=self.rows, cross=bool(self.cross), lookups=self.lookups, counts=self.counts,
                    accept=bool(result))


class Vote(Probe, ControlledPaths):
    """Exercise both boxed closures during the ordinary vote-to-start path."""

    def event(self, ptr):
        return self.rq(ptr) - (1 << 63)

    def inject(self, uc):
        self.paths = {172: [172], 175: [175] if self.path_calls < self.reject else [175, 172]}
        return super().inject(uc)

    def run(self, reject):
        self.reject = reject
        self.prepare_paths([172, 175])
        self.lookups, self.path_calls = [], 0
        terrain, decisions, staged = [], [], []

        def decide(u, _):
            decisions.append(u.reg_read(AX) & 255)
            tags = self.queued(True)
            assert tags.count(39) == 1 and set(tags) == {39, 40, 26}
            staged.append(tags.count(26))

        self.trace(0x466dee, lambda *_: terrain.append(self.path_calls))
        self.trace(0x46716e, decide)
        stream = self.vote('start')['votes'][-1]['stream']
        assert self.path_calls == reject + 1 and not self.lookups
        assert decisions == [0] * reject + [1] and terrain == list(range(0, reject + 1, 5))
        assert sum('ClearObstacles' in e for e in stream) == 1
        return dict(name=f'vote_{reject}', reject=reject, terrain=terrain, decisions=decisions,
                    staged=staged, stream_positions=sum('PosInfo' in e for e in stream))


def cases():
    pair = {1: 0, 2: 1}
    yield 'empty', [], {}, {}
    yield 'no_rows', [1, 2], pair, {}
    yield 'absent_opponent', [1, 2], pair, {1: [2]}
    yield 'empty_opponent', [1, 2], pair, {1: [2], 2: []}
    yield 'self_missing', [1, 2], pair, {1: [1, 2], 2: [1]}
    yield 'duplicate', [1, 2], pair, {1: [1, 1, 2], 2: [1, 2]}
    yield 'unteamed', [1, 2, 3], pair, {1: [2], 2: [1], 3: []}
    yield 'teamed_extra', [1, 2], {**pair, 3: 0}, {1: [2], 2: [1], 3: []}
    yield 'extra_reaches', [1, 2], {**pair, 3: 0}, {1: [2], 2: [1], 3: [2]}
    yield 'unequal', [1, 2, 3], {**pair, 3: 0}, {1: [1, 2, 3], 2: [1, 3], 3: [2]}
    yield 'unequal_cross_fails', [1, 2, 3], {**pair, 3: 0}, {1: [1, 2, 3], 2: [1], 3: [2]}
    both = {1: 0, 2: 0, 3: 1, 4: 1}
    yield 'missing_cross', list(both), both, {1: [1, 2, 3], 3: [1, 2, 3]}
    yield 'asymmetric', list(both), both, {1: [1, 2, 3, 4], 2: [2, 3, 4],
                                         3: [1, 2, 3], 4: [1, 2, 4]}
    for n, left, right in [(10, 99, 98), (10, 100, 98), (10, 100, 99), (10, 99, 100),
                           (15, 199, 197), (15, 200, 198), (15, 197, 200)]:
        ids = list(range(1, 2*n+1))
        teams = {k: int(k > n) for k in ids}
        paths = {}
        for j, k in enumerate(ids):
            own, other = (ids[:n], ids[n:]) if k <= n else (ids[n:], ids[:n])
            count = (left if k <= n else right) - n * (j % n)
            paths[k] = other + own[:max(count, 0)]
        yield f'limit_{left}_{right}', ids, teams, paths


def records():
    for name, soldiers, teams, paths in cases():
        yield Balance(soldiers, teams, paths).check(name, soldiers, teams)
        gc.collect()
    for reject in (0, 1, 4, 5, 6):
        yield Vote().run(reject)
        gc.collect()


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/level_balance.jsonl', list(records()), write)
