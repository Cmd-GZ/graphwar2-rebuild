#!/usr/bin/env python3
"""Execute the Linux turn, time mode, life and tick managers.

Use the original event queue, module container, WeakCaller and hash lookup.
The clock and RandomState keys are fixed. Inputs for the start_game path
also include the player/owner tables and the thread RNG stream.
"""
import struct

from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX

from linux_oracle import LinuxOracle, ROOT, _require, fixture_mode, jsonl

HIGH = 1 << 63


class Oracle(LinuxOracle):
    def __init__(self, key=12345):
        super().__init__()
        self.init_event_bus((key, 45678))
        self.c = self.module_container()
        self.hook(self.rq(0x9ba8f8), self.now)
        self.t = self.manager(0x463790, 0x46a030)
        self.life = self.manager(0x454790, 0x469b30)
        self.m = self.manager(0x5186c0, 0x469a90)
        self.tick = self.manager(0x519690, 0x469810, False)
        self.a = self.rq(self.t + 24)
        for mgr in (self.t, self.m):
            assert (self.rq(mgr), self.rq(mgr+8), self.rq(mgr+16)) == (mgr-24, self.queue, self.c)
        assert self.rd(self.m + 24, 3) == bytes((1, 3, 0))
        assert self.rq(0x9bbfc8) == 0x518530 and self.rq(0x9bac80) == 0x3d3530
        assert self.rq(0x9bbec8) == 0x4627c0
        self.trace(0x3d3530, self.published)
        self.trace(0x454950, self.get_alive)
        self.trace(0x463da0, self.before_next)
        for addr in (0x46d6a0, 0x46d040, 0x46e140):
            self.trace(addr, self.lookup)
        self.lookups, self.checks, self.events = [], [], []
        self.start = None
        self.opening = None

    def now(self, uc):
        uc.reg_write(DX, 0)
        return 1234

    def manager(self, new, add, with_container=True):
        args = (self.c,) if with_container else ()
        rc = self.invoke(new, self.handler, self.queue, *args)
        self.add_module(self.c, add, rc)
        return rc + 24

    def event(self, p):
        tag = self.rq(p) ^ HIGH
        if tag == 43:
            return [tag, self.u32(p+8), self.u32(p+12)]
        if tag in (45, 46, 47, 48):
            return [tag, self.rd(p+8, 1)[0]]
        if tag == 49:
            return [tag, self.u32(p+8), self.rd(p+12, 1)[0]]
        return [tag]

    def published(self, uc, _):
        assert uc.reg_read(DI) == self.queue + 24
        e = self.event(uc.reg_read(SI))
        if e[0] in (43, 47, 49):
            _require(self.u32(self.a + 16) == 1, ('turn lock', e))
        if self.opening is not None and e[0] in (43, 49):
            _require(self.rq(self.t - 8) == (1 << 64) - 1, ('opening turn borrow', e))
            expected = int(e[0] == 43 and e[2] != 0)
            _require(self.rq(self.life - 8) == expected, ('opening life borrow', e))
        if e[0] == 48:
            assert e[1] == self.rd(self.m+24, 1)[0]
        self.events.append(e)

    def lookup(self, uc, addr):
        if uc.reg_read(DI) == self.t + 16:
            self.lookups.append(addr)

    def get_alive(self, uc, _):
        assert uc.reg_read(DI) == self.life
        self.checks.append(uc.reg_read(SI))

    def before_next(self, uc, _):
        assert uc.reg_read(DI) == self.t
        if self.opening is not None:
            assert self.rq(self.t - 8) == (1 << 64) - 1
            self.opening.append('advance')
        self.start = self.roster()

    def trace_opening(self, uc, pc):
        if self.opening is None:
            return
        arg = uc.reg_read(DI)
        if pc == 0x470b70:
            assert arg == self.gsm and self.rq(arg + 136) == 0 and self.rd(arg + 287, 1) == b'\3'
            self.opening.append('alive')
        elif pc == 0x455e30:
            from unicorn.x86_const import UC_X86_REG_RCX, UC_X86_REG_R8
            assert self.rq(self.s - 8) == 1 and self.rq(arg - 8) == (1 << 64) - 1
            assert not uc.reg_read(UC_X86_REG_RCX) and not uc.reg_read(UC_X86_REG_R8)
            self.opening.append(uc.reg_read(SI) & 0xffffffff)
        elif pc in (0x46f914, 0x46f985):
            assert self.rq(self.s - 8) == 0
            event = uc.reg_read(SI)
            tag = self.rq(event) - HIGH
            assert tag == (58 if pc == 0x46f914 else 29)
            if tag == 58:
                assert self.u32(event + 8) == self.u32(self.gsm + 280) == 0
            self.opening.append('count' if tag == 58 else 'name')
        else:
            assert pc == 0x4780c0 and arg == self.gsm and uc.reg_read(SI) == 2
            _require(not self.rq(self.t - 8), 'turn borrow at state transition')
            self.opening.append('wait')

    def vec(self, p):
        n = self.rq(p + 16)
        assert n <= self.rq(p) and n < 128
        return list(struct.unpack('<' + 'I'*n, self.rd(self.rq(p + 8), 4*n))) if n else []

    def roster(self):
        entries = [[self.u32(p), self.vec(p+8), self.rq(p+32)] for p in self.buckets(self.a + 64, 40)]
        assert len(entries) == self.rq(self.a + 88)
        return dict(order=self.vec(self.a+24), current=self.rq(self.a+48), entries=entries)

    def current(self):
        vec = self.alloc(24)
        result = []
        for target, direct in [(0x463340, 0x4627c0), (0x463460, 0x4628d0)]:
            self.invoke(target, vec, self.t)
            result.append(self.vec(vec))
            self.invoke(direct, vec, self.a + 24)
            assert self.vec(vec) == result[-1]
        return result

    def flush(self):
        assert self.queued() == self.events, (self.queued(), self.events)
        self.invoke(0x3d3630, self.handler)
        assert not self.queued() and not self.queued(True)
        events, self.events = self.events, []
        return events

    def advance(self, tick, time, start=False):
        self.wr(self.tick+64, struct.pack('<I', tick))
        self.invoke(0x518530, self.m, time)
        _require(self.flush() == [[48, time]], 'time mode')
        self.lookups.clear()
        self.checks.clear()
        refs = [self.rq(x-24) for x in (self.life, self.tick, self.m)]
        if start:
            # Make the three reset stores observable even on the first call.
            votes = self.alloc(4)
            self.wr(votes, struct.pack('<I', 19))
            self.wr(self.gsm + 120, struct.pack('<3Q', 1, votes, 1))
            self.wr(self.gsm + 280, struct.pack('<I', 37))
            self.wr(self.gsm + 287, b'\1')
            self.opening = []
            self.invoke(0x46f690, self.gsm, max_steps=30_000_000)
            assert self.opening == ['alive', *self.soldiers, 'count', 'name', 'advance', 'wait'], self.opening
            self.opening = None
        else:
            self.invoke(0x463da0, self.t)
        assert refs == [self.rq(x-24) for x in (self.life, self.tick, self.m)]
        assert self.lookups == [0x46d6a0, 0x46d040, 0x46e140], self.lookups
        assert self.u32(self.a+16) == 0
        events = self.flush()
        current = self.current()
        return dict(tick=tick, time=time, before=self.start, checks=self.checks.copy(),
                    events=events, after=self.roster(), current=current,
                    timer=[self.u32(self.a+56), self.u32(self.a+60)])

    def incoming(self, tag, key):
        msg = self.alloc(72)
        self.wr(msg, struct.pack('<QI', HIGH | tag, key))
        self.invoke(0x3d3530, self.queue+24, msg)
        return self.flush()

    def case(self, name, mode, roster, alive, dead, steps, removed=()):
        for pid, sid in roster:
            self.invoke(0x4638f0, self.t, pid, sid)
        self.invoke(0x462d20, self.t, mode)
        _require(self.flush() == [[43, p, s] for p, s in roster] + [[47, mode]], 'initial roster')
        for sid in alive + dead:
            self.invoke(0x454b40, self.life, sid, int(sid in alive), 0)
        self.flush()
        for key in removed:
            self.incoming(14, key)
        connect = self.incoming(5, 501)
        return dict(case=name, mode=mode, roster=roster, alive=alive, dead=dead,
                    removed=removed, connect=connect, steps=[self.advance(*step) for step in steps])

    def map_inputs(self, rc, entries):
        # Supply the two input maps as RawTable<u32,u32>. Build with the
        # original hash so get_soldiers_from_owner can also probe by key.
        width = 32
        assert len(entries) < width * 7 // 8
        ctrl = self.alloc(width * 8 + width + 16) + width * 8
        group = bytearray([255] * width)
        key = self.alloc(4)
        for k, v in entries:
            self.wr(key, struct.pack('<I', k))
            h = self.invoke(0x47dec0, rc+80, key)
            i = h & (width-1)
            while group[i] != 255:
                i = (i+1) & (width-1)
            group[i] = h >> 57
            self.wr(ctrl - 8*(i+1), struct.pack('<II', k, v))
        self.wr(ctrl, group + group[:16])
        self.wr(rc+48, struct.pack('<QQQQ', ctrl, width-1, width*7//8-len(entries), len(entries)))
        return [self.u32(p) for p in self.buckets(rc+48, 8)]

    def start_game(self, teams, soldiers, words, mode=0, repeat=1):
        self.gsm = self.alloc(0x140)
        self.wr(self.gsm, struct.pack('<QQQ', 0, 1, 0))
        self.wr(self.gsm + 0xd8, struct.pack('<QQ', self.queue, self.c))
        self.p = self.manager(0x455410, 0x469f90)
        self.s = self.manager(0x455760, 0x46a170)
        self.targets = self.manager(0x465910, 0x46a350)
        self.teams = self.manager(0x3c1fc0, 0x469770)
        self.add_module(self.c, 0x469db0, self.invoke(0x5236e0, self.queue, self.c))
        self.players = self.map_inputs(self.p-24, [(id, id+20) for id, _ in teams])
        self.soldiers = self.map_inputs(self.s-24, soldiers)
        for pid, team in teams:
            self.invoke(0x3c17d0, self.teams, pid, team)
        self.invoke(0x462d20, self.t, mode)
        self.flush()
        self.rng = self.rc(0x200)
        def thread_rng(_):
            self.wq(self.rng, self.rq(self.rng)+1)
            return self.rng
        self.hook(self.rq(0x9bb290), thread_rng)
        assert len(words) == 64
        self.wr(self.rng+16, struct.pack('<64I', *words))
        for pc in (0x470b70, 0x455e30, 0x46f914, 0x46f985, 0x4780c0):
            self.trace(pc, self.trace_opening)
        self.trace(0x46fda8, self.read_rotation)
        self.shuffle = []
        self.trace(0x46fa83, self.read_shuffle)
        runs = []
        for i in range(repeat):
            base = self.rq(self.rng+0x110)
            step = self.advance(70+100*i, i%6, start=True)
            end = self.rq(self.rng+0x110)
            assert end <= len(words) and end - base >= 2
            assert self.rotation == words[end-2] | (words[end-1] << 32)
            runs.append(dict(words=words[base:end], shuffled=self.shuffle, **step))
        return dict(teams=teams, soldiers=soldiers, players=self.players,
                    soldier_ids=self.soldiers, mode=mode, steps=runs)

    def read_rotation(self, uc, _):
        from unicorn.x86_const import UC_X86_REG_RAX
        self.rotation = uc.reg_read(UC_X86_REG_RAX)

    def read_shuffle(self, uc, _):
        from unicorn.x86_const import UC_X86_REG_RSP
        self.shuffle = self.vec(uc.reg_read(UC_X86_REG_RSP)+0x48)


def turn_rows():
    # Only k0 varies. 47 may precede or follow the uninterrupted three-mode replay.
    for mode in (0, 1):
        orders = []
        for key in (12345, 3):
            o = Oracle(key)
            o.invoke(0x462d20, o.t, mode)
            _require(o.flush() == [[47, mode]], 'turn mode')
            orders.append(o.incoming(5, 501))
        assert orders[0] != orders[1]
        yield dict(case='connection', mode=mode, orders=orders)

    # Values above 1 are machine-level probes of the raw discriminant.
    o = Oracle()
    for flag in [0, 1, 2, 3, 255, 256, 257]:
        o.invoke(0x463170, o.t, flag, 45321)
        present = o.invoke(0x462ec0, o.t)
        tick = o.uc.reg_read(DX)
        assert (present, tick) == (flag, 45321)
        yield dict(case='raw-deadline', flag=flag, tick=tick, events=o.flush())

    full = [(16, 218), (43, 219), (16, 220), (17, 221), (43, 222), (16, 223)]
    for mode in (0, 1):
        cases = [
            ('empty', [], [], [], []),
            ('single', [(1, 4)], [4], [], []),
            ('repeat', full + [(43, 219)], [218, 219, 220, 221, 222, 223], [], []),
            ('skip', full, [218, 221], [219, 220, 222, 223], []),
            ('dead', full, [], [218, 219, 220, 221, 222, 223], []),
            ('missing-life', full, [], [], []),
            ('tombstone', full + [(43, 0)], [218, 219, 221], [], []),
            ('removed', full, [218, 219, 220, 221, 222, 223], [], [43, 218]),
            ('rejoin', full + [(16, 0), (16, 220)], [219, 220], [], []),
            ('large', [(i, i+200) for i in range(16, 36)], [216, 226, 229], [219], [28]),
        ]
        for name, roster, alive, dead, removed in cases:
            steps = [(71, 0), (81, 1), (91, 2), (101, 3), (0xfffffffd, 4), (121, 5)]
            yield Oracle().case(name, mode, roster, alive, dead, steps, removed)


def start_rows():
    import random
    rng = random.Random(123)
    for i, (teams, mode, repeat) in enumerate([
        ([0], 0, 1), ([0, 1], 0, 2), ([0, 1], 1, 1), ([0, 1, 0], 0, 1),
        ([0, 1, 1, 0], 0, 2), ([0, 1, 1, 0], 1, 1), ([0, 0, 0, 1], 0, 1),
        ([1, 0, 1, 1, 1], 0, 1), ([0, 0, 1, 1, 0, 1, 0, 1, 0, 1], 0, 1),
        ([0, 1], 1, 1), ([0, 1], 0, 1),
    ]):
        players = [(p*3+4, team) for p, team in enumerate(teams)]
        soldiers = [(p*10+500+k, p) for p, _ in players for k in range(2) if i < 9 or p == 4]
        words = [rng.getrandbits(32) for _ in range(64)]
        yield Oracle().start_game(players, soldiers, words, mode, repeat)

    # No bucket or shuffle ambiguity. Exercise the whole server queue twice.
    yield Oracle().start_game([(121, 1)], [(9001, 121)], list(range(64)), 0, 2)

    # Same input tables and Fisher-Yates draw. Change just the top bit of
    # the rotation word to distinguish a random offset from hash iteration.
    for hi in (0, 0x80000000):
        yield Oracle().start_game([(4, 0), (7, 1)], [(540, 4), (570, 7)], [0, 0, hi] + [0]*61)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/turn_manager_truth.jsonl', list(turn_rows()), write)
    jsonl(ROOT / 'fixtures/turn_start_truth.jsonl', list(start_rows()), write)
