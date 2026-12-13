#!/usr/bin/env python3
"""Check score_function and calculate_shot_results in both 2.0.60 ELFs.

All branches from 0x51eb90 (constructor) through 0x51a750 and 0x3c2bc0
execute original instructions. The trace at 0x51a9a7 only reads the returned
enum vector before the scorer consumes it. Multi-owner cases invoke 0x3c2bc0
directly, since the scorer intentionally clears all but one function.
Android runs 0x415158, 0x411ddc, 0x3b5770 and the read-only trace at
0x411f8c. Both layouts and result streams must match before writing.
"""

import struct

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RSP

from crossarch_emu import STACK, STACK_SZ
from linux_oracle import LinuxOracle, ROOT, emu, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, MAGIC, a64c

HIGH = 1 << 63
ZERO = ((17, 0.),)
DEFAULT = ((101, 0., 0., .45, 0), (102, 1., 0., .45, 1))


def fnv64(data):
    h = 0xcbf29ce484222325
    for byte in data:
        h = ((h ^ byte) * 0x100000001b3) & 0xffffffffffffffff
    return f'{h:016x}'


class ScoringCases:
    def table(self, obj, entries):
        """Build a legal hashbrown table with a fixed key and the original SipHash."""
        self.wr(obj, self.empty + struct.pack('<2Q', 12345, 67890))
        if not entries:
            return
        width = 16
        while len(entries) > width * 7 // 8:
            width *= 2
        key = self.alloc(4)
        stride = len(entries[0])
        ctrl = self.alloc(width * stride + width + 16) + width * stride
        group = bytearray([255] * width)
        for row in entries:
            assert len(row) == stride
            self.wr(key, row[:4])
            h = self.invoke(self.hash_key, obj + 32, key)
            i = h & (width - 1)
            while group[i] != 255:
                i = (i + 1) & (width - 1)
            group[i] = h >> 57
            self.wr(ctrl - (i + 1) * stride, row)
        self.wr(ctrl, group + group[:16])
        self.wr(obj, struct.pack('<4Q', ctrl, width - 1, width * 7 // 8 - len(entries), len(entries)))

    def vector(self, length, payload):
        ptr = self.alloc(max(8, len(payload)))
        if payload:
            self.wr(ptr, payload)
        return struct.pack('<3Q', length, ptr, length)

    def tokens(self, tags):
        return self.vector(len(tags), b''.join(struct.pack('<Qd', *row) for row in tags))

    def ids(self, values):
        return self.vector(len(values), struct.pack(f'<{len(values)}I', *values))

    def state(self, owner, tags):
        # (u32, FunctionState): 8 + 24 + 3 * Option<Vec-like> + 2 * Option<u32>.
        return (struct.pack('<I4x', owner) + self.tokens(tags)
                + struct.pack('<Q16x', HIGH) * 3 + bytes(16))

    def read_results(self, vec):
        ptr, length = self.rq(vec + 8), self.rq(vec + 16)
        assert length < 1000
        self.events = []
        for i in range(length):
            k, v, a, b, c, d = struct.unpack('<QQIIII', self.rd(ptr + 32 * i, 32))
            if k == HIGH:
                event = ['obstacle', c, d, f'{v:016x}', f'{(b << 32) | a:016x}']
            elif k == HIGH + 1:
                event = ['hit', v & 0xffffffff, v >> 32]
            elif k == HIGH + 2:
                event = ['miss', a, b, f'{v:016x}']
            elif k == HIGH + 3:
                event = ['count', v & 0xffffffff, v >> 32]
            else:
                assert b == 0 and a <= k < HIGH and a <= 100000
                event = ['path', c, a, fnv64(self.rd(v, a * 16))]
            self.events.append(event)

    def run(self, name, units=DEFAULT, mode=0, limit=50, through=False, tags=ZERO,
            step=.5, key=101, dead=(), missing=(), active=(101,), walls=(), fill=255,
            simultaneous=False, dig=False):
        mask = bytearray([fill]) * 600000
        for offset, value in walls:
            mask[offset] = value
        plane = self.alloc(24)
        self.wr(plane, self.vector(len(mask), bytes(mask)))
        pos, life, turn, functions, teams = (self.rc(n) for n in (48, 96, 96, 48, 48))
        self.table(pos + 24, [struct.pack('<I4xddd', k, x, y, r) for k, x, y, r, t in units])
        self.table(life + 24, [struct.pack('<II', k, int(k not in dead)) for k, *_ in units
                               if k not in missing])
        self.table(life + 72, [struct.pack('<II', k, 42) for k in dead])
        players = list(range(7, 7 + len(active)))
        self.wr(turn + 24, self.ids(players) + struct.pack('<QII', 0, 1, 240))
        self.table(turn + 64, [struct.pack('<I4x', p) + self.ids([unit]) + bytes(8)
                               for p, unit in zip(players, active)])
        self.wr(turn + 112, bytes([int(simultaneous)]))
        # Leave a second function in the manager to exercise clear() on the scoring path.
        self.table(functions + 24, [self.state(k, tags) for k in active] if simultaneous
                   else [self.state(102, ((0, 0.),))])
        self.table(teams + 24, [struct.pack('<II', k, t) for k, x, y, r, t in units if t is not None])
        self.construct(plane, pos, life, turn, functions, teams, mode, limit, through)
        assert self.locks == [3, 0, 1, 1, 2, 4, None]
        assert all(self.rq(ptr) == 7 for ptr in (pos, life, turn, functions, teams))
        f, t, p, initial, m, p2, l, tr, f2, t2 = struct.unpack('<QQQd6Q', self.rd(self.obj, 80))
        assert initial == .01 and (p, f, t) == (p2, f2, t2)
        assert not {p, f, t, l, tr}.intersection((pos, functions, teams, life, turn))
        assert self.rd(self.obj + 80, 4) == bytes([0, mode, not through, through])
        assert struct.unpack('<IBB', self.rd(self.obj + 88, 6)) == (limit, mode, through)
        assert self.rq(m + 32) == self.rq(plane + 8)
        order = [self.u32(b) for b in self.buckets(p + 24, 32)]
        turns = [self.u32(self.rq(b + 16)) for b in self.buckets(tr + 64, 40)]
        row = dict(name=name, units=units, dead=dead, missing=missing, active=turns,
                   mode=mode, limit=limit, through=through, tags=tags, step=step, key=key,
                   walls=walls, fill=fill, simultaneous=simultaneous, dig=dig, order=order)
        self.events = None
        if simultaneous:
            self.wr(self.obj + 24, struct.pack('<d', step))
            self.wr(self.obj + 80, bytes([dig]))
            self.calculate()
            self.read_results(self.ret)
        else:
            v = self.alloc(24)
            self.wr(v, self.tokens(tags))
            self.score(v, key, step)
            assert self.rq(self.obj + 24) == struct.unpack('<Q', struct.pack('<d', step))[0]
            slot, = self.buckets(f + 24, 120)
            assert self.u32(slot) == key
            state = slot + 8
            assert self.rq(state) == self.rq(state + 16) == len(tags)
            if tags:
                assert self.rq(state + 8) != self.rq(v + 8)
                assert (self.rd(self.rq(state + 8), 16 * len(tags))
                        == self.rd(self.rq(v + 8), 16 * len(tags)))
            assert all(self.rq(state + offset) == HIGH for offset in (24, 48, 72))
            assert self.u32(state + 96) == self.u32(state + 104) == 0
            s, d, hits, count = struct.unpack('<QQII', self.rd(self.ret, 24))
            row['evaluation'] = [f'{s:016x}', f'{d:016x}', hits, count]
        assert self.events is not None
        row['events'] = self.events
        if dig:
            row['mask'] = fnv64(self.rd(self.rq(m + 32), 600000))
        return row


class Evolutionator(ScoringCases, LinuxOracle):
    hash_key = 0x47dec0

    def __init__(self):
        super().__init__()
        self.empty = self.rd(0x953228, 32)
        self.top = emu.STACK + emu.STACK_SZ - 0x1000
        self.obj = self.alloc(96)
        self.ret = self.alloc(24)
        self.trace(0x51a9a7, lambda uc, _: self.read_results(uc.reg_read(UC_X86_REG_RSP) + 0xf8))

        # Register-relative arguments in 0x51eb90 are saved to these stack slots.
        # At each clone only its own source mutex is held. Both Life tables share it.
        self.locks = []
        for address in (0x51ec71, 0x51edc7, 0x51ef16, 0x51ef41, 0x51f1c9, 0x51f352, 0x51f455):
            self.trace(address, self.read_mutexes)

    def read_mutexes(self, uc, pc):
        sp = uc.reg_read(UC_X86_REG_RSP)
        words = [self.u32(self.rq(sp + i) + 16) for i in (0x90, 0x98, 0xa0, 0xb0, 0x290)]
        assert sum(words) <= 1
        self.locks.append(words.index(1) if any(words) else None)

    def construct(self, plane, pos, life, turn, functions, teams, mode, limit, through):
        self.wr(self.top + 8, struct.pack('<4Q', teams, mode, limit, through))
        self.locks.clear()
        self.invoke(0x51eb90, self.obj, plane, pos, life, turn, functions)

    def score(self, function, key, step):
        self.invoke(0x51a750, self.ret, self.obj, function, key, xmm=[step], max_steps=30000000)

    def calculate(self):
        self.invoke(0x3c2bc0, self.ret, self.obj + 24, max_steps=30000000)


class AndroidEvolutionator(ScoringCases, AndroidOracle):
    hash_key = 0x3ec7f0
    u32 = LinuxOracle.u32

    def __init__(self):
        super().__init__()
        ctrl = self.alloc(32)
        self.wr(ctrl, b'\xff' * 32)
        self.empty = struct.pack('<4Q', ctrl, 0, 0, 0)
        self.obj = self.alloc(96)
        self.ret = self.alloc(24)
        self.locks = []
        for pc in (0x41521c, 0x415314, 0x415410, 0x415424, 0x4155c4, 0x4156c4, 0x415778):
            self.uc.hook_add(UC_HOOK_CODE, self.read_mutexes, begin=pc, end=pc)
        self.uc.hook_add(UC_HOOK_CODE, self.shot_result, begin=0x411f8c, end=0x411f8c)

    def read_mutexes(self, uc, pc, *_):
        sp = uc.reg_read(a64c.UC_ARM64_REG_SP)
        sources = [self.rq(sp + offset) for offset in range(0x10, 0x38, 8)]
        assert sources == list(self.sources)
        words = [self.u32(p + 16) for p in sources]
        assert sum(words) <= 1
        self.locks.append(words.index(1) if any(words) else None)

    def shot_result(self, uc, pc, *_):
        self.read_results(uc.reg_read(a64c.UC_ARM64_REG_SP) + 0x28)

    def execute(self, pc, args, floats=(), sret=None):
        self.call(pc, args, floats, sret=sret, max_steps=30000000)
        assert self.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC

    def construct(self, plane, pos, life, turn, functions, teams, mode, limit, through):
        self.locks.clear()
        self.sources = pos, life, turn, functions, teams
        self.wq((STACK + STACK_SZ - 0x2000) & ~15, int(through))
        self.execute(0x415158, (plane, *self.sources, mode, limit), sret=self.obj)

    def score(self, function, key, step):
        # This entry takes the output pointer in x0. The other two use x8.
        self.execute(0x411ddc, (self.ret, self.obj, function, key), (step,))

    def calculate(self):
        self.execute(0x3b5770, (self.obj + 24,), sret=self.ret)


def cases():
    owner = DEFAULT[0]

    def one(name, x=1., y=0., r=.45, team=1, **options):
        return name, dict(units=[owner, (102, x, y, r, team)], **options)

    yield one('direct')
    yield one('coarse_01', step=.1)
    yield one('fine', step=.01)
    yield one('near', y=.45, step=.1)
    yield one('narrow', r=.00001)
    yield one('tangent', x=.998046875, y=.45)
    yield one('inside', x=.998046875, y=.44999999999999996)
    yield one('left_edge', x=1.248046875, r=.25)
    yield one('right_edge', x=.748046875, r=.25)
    yield one('zero_radius', x=0., r=0.)
    yield one('behind', x=-2.)
    yield one('past_end', x=27.)
    yield one('at_origin', x=0.)
    yield one('friendly', team=0)
    yield one('friendly_miss', team=0, y=.5)
    yield one('unassigned', team=None)
    yield one('unassigned_miss', team=None, y=.5)
    yield one('target_dead', dead=[102])
    yield one('target_missing', missing=[102])
    yield one('owner_dead', dead=[101])
    yield one('owner_missing', missing=[101])
    yield one('owner_not_active', active=[102])
    yield one('turn_empty', active=[])
    yield one('wrong_owner_key', key=111)
    yield one('empty_tokens', tags=[])
    yield one('empty_ode', tags=[], mode=1)
    yield one('long', limit=2, tags=[(3, 0.), (17, .25), (17, -.25)])
    yield one('raw_offset', y=.8, tags=[(17, .8)])
    yield one('slope', y=1., tags=[(0, 0.)])
    yield one('ode', mode=1, y=1., tags=[(17, 1.)])
    yield one('ode_rk4', mode=1, y=.5, tags=[(3, 0.), (0, 0.), (1, 0.)])
    yield one('invalid_value', tags=[(7, 0.), (17, 1.), (17, 0.)])
    yield one('wall', fill=0)
    yield one('wall_byte', fill=254)
    yield one('wall_before', walls=[(300509, 57)])
    yield one('wall_same', walls=[(300519, 0)])
    yield one('wall_after', walls=[(300529, 0)])
    yield one('through', fill=0, through=True)
    yield one('through_start', x=0., fill=0, through=True)
    yield one('through_miss', y=1., fill=0, through=True)
    yield one('through_friendly', team=0, fill=0, through=True)
    yield one('through_once', x=2., walls=[(300519, 1)], through=True)
    yield one('through_hit_pixel', walls=[(300519, 1)], through=True)
    yield one('through_fine', step=.01, fill=0, through=True)
    yield 'no_target', dict(units=[owner], fill=0, through=True)
    yield 'no_pos', dict(units=DEFAULT[1:])
    yield 'no_team', dict(units=[(*owner[:4], None), DEFAULT[1]])
    yield 'mirror', dict(units=[(101, 3., 0., .45, 1), (102, 1., 0., .45, 0),
                                (103, 4., 0., .45, 0), (104, .5, .5, .45, 0)])
    yield 'mirror_curve', dict(units=[(101, 2., -2., .45, 1), (102, 1., -1., .45, 0)],
                               tags=[(0, 0.)], step=.1, walls=[(260540, 3)])
    yield 'mirror_edge', dict(units=[(101, 0., 0., .45, 1), (102, -1.248046875, 0., .25, 0)])
    yield 'mirror_miss', dict(units=[(101, 0., 0., .45, 1), (102, -.998046875, .45, .45, 0)])
    yield 'both_miss', dict(units=[owner, (102, 2., 1., .45, 1), (103, 1., .7, .45, 1)])
    yield 'two_hits', dict(units=DEFAULT + ((103, .5, 0., .45, 1),))
    yield 'one_miss', dict(units=DEFAULT + ((103, 2., 1., .45, 1),))
    yield 'collateral', dict(units=DEFAULT + ((103, 2., 0., .45, 0),))
    yield 'tied_hits', dict(units=DEFAULT + ((103, 1., 0., .45, 1), (104, 1., 0., .45, 0)))
    yield 'through_two', dict(units=DEFAULT + ((103, 2., 0., .45, 1),), fill=0, through=True)
    yield 'through_net_zero', dict(units=DEFAULT + ((103, 2., 0., .45, 0),), fill=0, through=True)
    yield 'many', dict(units=[owner] + [(200+i, i*.5, i % 3, .25, i % 2) for i in range(28)])
    pair = [(101, -1., 0., .45, 0), (102, 2., 0., .45, 1), (103, 0., 0., .45, 1)]
    for name, params in [
            ('sim', {}), ('sim_count', dict(fill=0, through=True)),
            ('sim_wall', dict(fill=0)), ('sim_dig', dict(fill=0, dig=True)),
            ('sim_tie', dict(walls=[(300499, 0), (300500, 0)], dig=True)),
            ('sim_block', dict(walls=[(300499, 0), (300500, 0)]))]:
        yield name, dict(units=pair, active=[101, 102], simultaneous=True, **params)


def main():
    write = fixture_mode(__doc__)
    rows = []
    for name, args in cases():
        linux = Evolutionator().run(name, **args)
        android = AndroidEvolutionator().run(name, **args)
        assert linux == android, (name, linux, android)
        rows.append(linux)
    assert len({r['name'] for r in rows}) == len(rows)
    jsonl(ROOT / 'fixtures/evolutionator_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
