#!/usr/bin/env python3
"""Execute the local Linux campaign dispatch and its two callbacks per level.

Full openings keep the original RNG, geometry, path calculation, managers,
queue and packet processing. Isolated predicate cases supply explicit path
rows to separate reachability from geometry and exercise strict comparisons.
"""
import gc
import math
import struct

from unicorn.x86_const import UC_X86_REG_RCX as CX, UC_X86_REG_R8 as R8

from id_maker_oracle import LINUX
from level_generator_oracle import Oracle
from linux_oracle import ROOT, emu, fixture_mode, jsonl
from manager_sync_oracle import words
from server_connection_oracle import AX, DI, HIGH, SI, DX, Server, V4, frame

OPENINGS = ROOT / 'fixtures/campaign_open_truth.jsonl'
LAYOUTS = ROOT / 'fixtures/campaign_layout_truth.jsonl'
ANCHORS = ROOT / 'fixtures/level_setup_anchors.tsv'
SEED = 77
OWNER = 89
POS = 26


def callbacks():
    rows = {}
    for line in ANCHORS.read_text().splitlines():
        fields = line.split('\t')
        if fields[0].isdigit():
            rows[int(fields[0])] = tuple(int(fields[i], 16) for i in (3, 7, 10, 13))
    assert set(rows) == set(range(21))
    return rows


def digest(points):
    value = 0xcbf29ce484222325
    for xy in points:
        for byte in xy:
            value = ((value ^ byte) * 0x100000001b3) & 0xffffffffffffffff
    return [len(points), value]


class Campaign(Server):
    def __init__(self, seed=SEED, *, add_player=True):
        super().__init__(seed=seed)
        address = self.rq(0x9bbed0)
        assert self.imports.pop(address).split('@')[0] == 'sincos'
        self.hook(address, Oracle.sincos.__get__(self))
        self.step(1, accept=[(8, V4)], receive=[
            (8, frame('NewConnectionRequest', major_version='2.0', minor_version='60'))])
        assert self.u32(LINUX) == OWNER + 1
        if add_player:
            self.step(2, receive=[(8, frame('NewPlayerRequest', connection_id=OWNER))])
            assert self.u32(LINUX) == OWNER + 4
        assert self.rq(self.server + 24) == self.queue and self.rq(self.server + 88) == self.modules
        assert self.server + 32 == self.handler
        self.delivered.clear()
        self.attempts.clear()
        self.writes.clear()
        self.draws.clear()
        self.points = []
        # These sites call is_obstacle directly, not through the grid traversal.
        for site in (0x49ee0f, 0x4a0102, 0x4a3022, 0x4a6253):
            self.trace(site, lambda u, _: self.points.append(self.rd(u.reg_read(SI), 16)))

    def event(self, p):
        return self.rd(p, 72)

    def dispatch(self, key, owner=OWNER):
        data = key.encode()
        buf = self.alloc(len(data) + 1)
        self.wr(buf, data)
        # 0x452400..0x452419: str, connection, &Rc<Container>, &Rc<Queue>, &mut Handler.
        self.invoke_sparse(0x499740, buf, len(data), owner, self.server + 88,
                           self.server + 24, self.handler, timeout_us=120_000_000)

    def roster(self):
        return ([self.u32(p) for p in self.buckets(self.managers[5] + 24, 8)],
                [self.u32(p) for p in self.buckets(self.managers[9] + 24, 4)])

    def opening(self, level, anchors, skip=0):
        rng = self.invoke(self.rq(0x9bb290))
        for _ in range(skip):
            self.invoke(0x47f700, rng + 16)
        branch, call, terrain, accept = anchors
        batches, starts, rounds, seen = [], [], [], []
        self.trace(branch, lambda u, a: seen.append(a))

        def pump(u, _):
            assert u.reg_read(DI) == self.handler
            batches.append([len(self.delivered), self.rq(self.queue + 48)])

        def generator(u, site):
            assert site == call
            ptr = u.reg_read(DI)
            assert (self.rq(ptr), self.rq(ptr + 8)) == (self.modules, self.queue)
            assert self.rq(u.reg_read(DX) + 32) == terrain
            assert self.rq(u.reg_read(R8) + 32) == accept
            starts.append(self.rq(self.queue + 48))

        def candidate(u, _):
            staged = self.queued(True)
            count = sum(len(ids) for ids in self.roster())
            positions = []
            for raw in staged[-count:]:
                assert int.from_bytes(raw[:8], 'little') - HIGH == POS
                positions.append([int.from_bytes(raw[32:36], 'little'), *struct.unpack_from('<3d', raw, 8)])
            if not rounds[-1]:
                assert self.rq(self.queue + 80) & 255 == 1
                assert int.from_bytes(staged[0][:8], 'little') - HIGH == 39
                obstacles = [struct.unpack_from('<3d', raw, 8) for raw in staged[1:]
                             if int.from_bytes(raw[:8], 'little') - HIGH == 40]
                rounds[-1].append(dict(obstacles=obstacles, positions=positions))
            else:
                rounds[-1].append(dict(positions=positions))
            self.points.clear()

        def paths(u, _):
            table = u.reg_read(AX)
            rows = {}
            for p in self.buckets(table, 32):
                ptr, n = self.rq(p + 16), self.rq(p + 24)
                assert n <= self.rq(p + 8) and n <= 10
                rows[self.u32(p)] = [self.u32(ptr + j * 4) for j in range(n)]
            rounds[-1][-1]['paths'] = dict(sorted(rows.items()))

        def decision(u, _):
            result = u.reg_read(AX) & 255
            assert result in (0, 1)
            rounds[-1][-1].update(samples=digest(self.points), accept=bool(result))

        self.trace(0x3d3630, pump)
        self.trace(call, generator)
        self.trace(terrain, lambda *_: rounds.append([]))
        self.trace(accept, candidate)
        self.trace(0x468639, paths)
        self.trace(0x46716e, decision)
        self.trace(0x46f690, lambda *_: starts.append(self.rq(self.queue + 48)))
        self.dispatch(f'level_{level}')
        assert seen == [branch] and len(starts) == 2
        assert rounds[-1][-1]['accept'] and all(len(r) <= 5 for r in rounds)
        assert sum(c['accept'] for r in rounds for c in r) == 1
        assert not self.queued(True) and self.rd(self.queue + 80, 1) == b'\0'
        prepared = [self.wire(x) for x in self.delivered]
        pending = [self.wire(x) for x in self.queued()]
        assert prepared == [self.wire(x) for fd, x in self.attempts if fd == 8]
        # 0x475a5e..0x475a7a tests the discriminant and compares the value.
        limits = [raw[8:16] for raw in self.queued() if int.from_bytes(raw[:8], 'little') == HIGH + 57]
        if limits:
            assert limits == [self.rd(self.gsm + 200, 8)] and limits[0][:4] == words(1)
            assert [e['TurnLimitInfo']['turn_limit'] for e in pending if 'TurnLimitInfo' in e] == [
                self.u32(self.gsm + 204)]
        else:
            assert self.u32(self.gsm + 200) == 0
        turns = [e['TurnInfo']['player_id'] for e in pending if 'TurnInfo' in e]
        if level in (11, 14):
            table = self.rq(self.managers[13] + 24) + 64
            assert turns == [self.u32(p) for p in self.buckets(table, 40)]
            assert len(turns) == 2
        else:
            assert len(turns) == 1
        # One more word after the last shuffle also pins rejected draws and
        # the exact stream position, even when only one player gets a turn.
        next_word = self.invoke(0x47f700, rng + 16)
        return dict(level=level, skip=skip, next_word=next_word, callbacks=[terrain, accept],
                    batches=batches, starts=starts,
                    draws=self.draws, roster=self.roster(), prepared=prepared, pending=pending,
                    next_id=self.u32(LINUX), reset=bool(self.rd(self.gsm + 285, 1)[0]), rounds=rounds)


def openings():
    # Server.enqueue invokes the native decoder at 0x5041b0 and round trips
    # through the serializer. A Some(0) must stay distinct from None.
    decoder = Campaign()
    for limit in (None, 0, 6, 0xffffffff):
        decoder.enqueue({'TurnLimitInfo': dict(turn_limit=limit)})
        raw = decoder.queued()[-1]
        assert int.from_bytes(raw[:8], 'little') == HIGH + 57
        if limit is None:
            assert raw[8:12] == words(0)  # the inactive payload is unspecified
        else:
            assert raw[8:16] == words(1, limit)
    del decoder
    for level, anchors in callbacks().items():
        yield Campaign().opening(level, anchors)
        gc.collect()
    # A fixed offset in the same stream takes 61 complete layouts. An
    # implementation with a cap of 24 quietly starts on the wrong terrain.
    retry = Campaign().opening(4, callbacks()[4], skip=27)
    assert sum(map(len, retry['rounds'])) == 61
    yield retry
    gc.collect()
    for key, add_player, owner in (
        ('level_0', False, 89), ('level_5', True, 88), ('level_20', True, 99),
        ('level_21', True, 89), ('level_1\n', True, 89), ('level_03', True, 89),
    ):
        room = Campaign(add_player=add_player)
        before = room.u32(LINUX)
        room.dispatch(key, owner)
        assert not room.delivered and not room.queued() and room.u32(LINUX) == before
        yield dict(key=key, player=add_player, owner=owner, next_id=before)
        del room
        gc.collect()


class ControlledPaths:
    """Supply path rows to the consumer in an isolated Linux guest."""

    def prepare_paths(self, entities):
        self.hook(0x467530, self.inject)
        self.trace(0x47dec0, self.path_key)
        self.path_hasher = None
        self.hashes = {}
        self.keys = struct.pack('<QQ', 12345, 45678)
        ptr = self.alloc(24)
        self.wr(ptr, self.keys)
        for entity in entities:
            self.wr(ptr + 16, words(entity))
            self.hashes[entity] = self.invoke(0x47dec0, ptr, ptr + 16)

    def path_key(self, uc, _):
        if uc.reg_read(DI) == self.path_hasher:
            self.lookups.append(self.u32(uc.reg_read(SI)))

    def inject(self, uc):
        # Controlled HashMap<u32, Vec<u32>>. Hash with the same Linux key
        # function as the consumer. Use an empty row or omit it independently.
        self.path_calls += 1
        out = uc.reg_read(DI)
        self.path_hasher = out + 32
        self.wr(out, self.rd(0x953228, 32) + self.keys)
        if not self.paths:
            return out
        assert len(self.paths) <= 56
        ctrl = self.alloc(32 * 64 + 80) + 32 * 64
        group = bytearray([255] * 64)
        for entity, row in self.paths.items():
            h = self.hashes[entity]
            index = h & 63
            while group[index] != 255:
                index = (index + 1) & 63
            group[index] = h >> 57
            data = self.alloc(4 + len(row) * 4)
            if row:
                self.wr(data, words(*row))
            self.wr(ctrl - (index + 1) * 32, struct.pack('<4Q', entity, len(row), data, len(row)))
        self.wr(ctrl, group + group[:16])
        self.wr(out, struct.pack('<4Q', ctrl, 63, 56 - len(self.paths), len(self.paths)))
        return out


class Predicate(Campaign, ControlledPaths):
    """Keep the original capture environment and call the layout callback alone."""

    def __init__(self, level, accept, seed=SEED):
        super().__init__(seed)
        self.accept = accept
        self.level = level
        self.hook(0x466d20, self.capture)
        self.hook(0x46f690, lambda _: None)
        self.dispatch(f'level_{level}')
        self.soldiers, self.targets = self.roster()
        self.humans = self.owned(90)
        self.bots = [s for s in self.soldiers if s not in self.humans]
        self.positions = []
        self.trace(0x3c62b0, lambda u, _: self.positions.append(u.reg_read(DX) & 0xffffffff))
        self.prepare_paths(self.soldiers + self.targets)

    def owned(self, player):
        return [self.u32(p) for p in self.buckets(self.managers[5] + 24, 8)
                if self.u32(p + 4) == player]

    def capture(self, uc):
        self.arg = uc.reg_read(CX)
        vt = uc.reg_read(R8)
        assert self.rq(vt + 32) == self.accept
        # Preserve the stack-local Rc handles and u32 player numbers. No
        # inference of their field order is needed to run the same closure.
        for offset in range(0, self.rq(vt + 8), 8):
            ptr = self.rq(self.arg + offset)
            if emu.STACK <= ptr < emu.STACK + emu.STACK_SZ:
                saved = self.alloc(8)
                self.wq(saved, self.rq(ptr))
                self.wq(self.arg + offset, saved)
            else:
                assert ptr == self.server + 88

    def run(self, name, coords, paths, circle=None):
        self.paths, self.lookups, self.path_calls = paths, [], 0
        self.path_hasher = None
        self.invoke(0x3f19a0, self.managers[12])
        if circle:
            xy = self.alloc(16)
            self.wr(xy, struct.pack('<2d', *circle[:2]))
            self.invoke(0x3f17a0, self.managers[12], xy, xmm=[circle[2]])
        for entity, (x, y) in coords.items():
            p = self.alloc(24)
            self.wr(p, struct.pack('<3d', x, y, 0.5))
            self.invoke(0x3c64c0, self.managers[6], entity, p)
        self.points.clear()
        self.positions.clear()
        result = self.invoke(self.accept, self.arg) & 255
        assert result in (0, 1)
        return dict(name=name, coords=coords, paths=paths, circle=circle,
                    samples=digest(self.points), calls=self.path_calls,
                    positions=self.positions.copy(), lookups=self.lookups, accept=bool(result))

    def cases(self):
        sid = self.humans[0]
        target = self.targets[0] if self.targets else None
        all_ids = self.soldiers + self.targets
        graph = {i: all_ids for i in all_ids}
        coords = {i: (-16., 0.) if i in self.humans else (16. + j, 0.)
                  for j, i in enumerate(self.humans + self.bots + self.targets)}
        if self.level in (0, 1, 16):
            for limit in (0.1, 2.0):
                for y in (math.nextafter(limit, 0.), limit, math.nextafter(limit, 3.), -limit):
                    yield self.run(f'slope {y}', {sid: (0., 0.), target: (1., y)}, {})
            for x, y in ((0., 0.), (0., 1.), (-1., .5), (1., -.5)):
                yield self.run('axis or sign', {sid: (0., 0.), target: (x, y)}, {})
        elif self.level in (2, 4, 7, 12):
            def line(name, x, tx, paths=graph, circle=(0., 0., 1.), ty=0.):
                return self.run(name, {sid: (x, 0.), target: (tx, ty)}, paths, circle)
            yield line('clear', -16., 16., circle=None)
            yield line('blocked', -16., 16.)
            yield line('no path row', -16., 16., {})
            yield line('unreachable', -16., 16., {sid: []})
            yield line('diagonal', -16., 16., circle=(0., 2., 2.), ty=4.)
            yield line('same point', -16., -16.)
            yield line('vertical', -16., -16., circle=None, ty=1.)
            yield line('past target', -1., 0., circle=(0.06, 0., 0.04))
            for limit in (10., 15.):
                for dx in (-.001, 0., .001):
                    yield line('left boundary', -limit + dx, 16.)
                    yield line('right boundary', -16., limit + dx)
        elif self.level == 3:
            yield self.run('unreachable', coords, {})
        else:
            yield self.run('all reachable', coords, graph)
            yield self.run('absent table', coords, {})
            for key in all_ids:
                partial = {i: row for i, row in graph.items() if i != key}
                yield self.run(f'absent {key}', coords, partial)
                yield self.run(f'empty {key}', coords, {**graph, key: []})
            if self.targets:
                for x in (-10., math.nextafter(-10., -11.), math.nextafter(-10., -9.)):
                    yield self.run('left boundary', {**coords, sid: (x, 0.)}, graph)
                for src in [sid, *self.targets]:
                    for dst in self.targets:
                        paths = {**graph, src: [i for i in all_ids if i != dst]}
                        yield self.run(f'exclude {src}->{dst}', coords, paths)
                moved = {**coords, self.targets[-1]: (1., 0.)}
                tied = {**coords, self.targets[-1]: coords[target]}
                for key in self.targets:
                    for label, positions in (('moved', moved), ('equal x', tied)):
                        yield self.run(label, positions, {**graph, key: []})
            else:
                for src in self.humans:
                    for dst in self.bots:
                        yield self.run(f'exclude {src}->{dst}', {},
                                       {**graph, src: [i for i in all_ids if i != dst]})

    def result(self):
        cases = list(self.cases())
        if self.targets and self.level != 3:
            # Native SoldierManager insert. Keep adding other players' soldiers
            # until the first occupied bucket belongs to someone else.
            for soldier in range(888, 920):
                self.invoke(0x442330, self.managers[5] + 24, soldier, 800)
                first = self.roster()[0][0]
                if first not in self.humans:
                    break
            assert first not in self.humans
            coords = {first: (-16., 4.), **{t: (16., 0.) for t in self.targets}}
            trace = self.run('foreign soldier', coords, {})
            assert first in trace['positions'] and not set(self.humans).intersection(trace['positions'])
        return dict(level=self.level, humans=self.humans, bots=self.bots,
                    targets=self.targets, cases=cases)


def layouts():
    for level, (_, _, _, accept) in callbacks().items():
        for seed in ((SEED, 1) if level in (6, 8, 10, 13, 17) else (SEED,)):
            yield Predicate(level, accept, seed).result()
            gc.collect()


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OPENINGS, list(openings()), write)
    jsonl(LAYOUTS, list(layouts()), write)
