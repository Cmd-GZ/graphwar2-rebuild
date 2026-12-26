#!/usr/bin/env python3
"""Linux place_entity and generation, exercising the original module lookups.

The driver supplies random words at 0x47f700 and delegates the external
sincos symbol to the host libm. All coordinates, retries, collision probes,
position changes and event payloads are read from the machine code.
"""
import ctypes
import itertools
import struct

from unicorn.x86_const import UC_X86_REG_RAX, UC_X86_REG_RDI, UC_X86_REG_RSI

from linux_oracle import LinuxOracle, ROOT, _require, fixture_mode, jsonl

OUT = ROOT / 'fixtures/level_generator_truth.jsonl'
HALF = 1 << 63
HIGH = (1 << 64) - 1
SID, TID = 7, 19
SINCOS = ctypes.CDLL(None).sincos
SINCOS.argtypes = (ctypes.c_double, ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_double))
SINCOS.restype = None


class Oracle(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.init_event_bus()
        _require(self.rq(0x19fbe8) == 0xc02c000000000000, 'lower bound')
        _require(self.rq(0x19f7f0) == 0x402c000000000000, 'upper bound')
        self.container = self.module_container()
        self.generator = self.alloc(16)
        self.wr(self.generator, struct.pack('<QQ', self.container, self.queue))
        self.team = self.manager(0x3c1fc0, 0x469770)
        self.positions = self.manager(0x3c6d30, 0x46a0d0, False)
        self.obstacles = self.manager(0x3f2360, 0x46a3f0)
        self.rng = self.rc(16)
        self.hook(self.rq(0x9bb290), self.thread_rng)
        self.hook(0x47f700, self.next_word)
        # The original executable imports sincos from glibc.
        target = self.rq(0x9bbed0)
        symbol = self.imports.pop(target).split('@')[0]
        _require(symbol == 'sincos', symbol)
        self.hook(target, self.sincos)
        self.trace(0x3f15b0, self.probe)
        self.probes = []
        self.consumed = []

    def manager(self, new, add, with_container=True):
        extra = (self.container,) if with_container else ()
        ptr = self.invoke(new, self.handler, self.queue, *extra)
        self.add_module(self.container, add, ptr)
        return ptr + 24

    def thread_rng(self, _):
        self.wq(self.rng, self.rq(self.rng) + 1)
        return self.rng

    def next_word(self, _):
        word = next(self.words)
        self.consumed.append(word)
        return word

    def sincos(self, uc):
        s, c = ctypes.c_double(), ctypes.c_double()
        SINCOS(self.xmm_get(0), ctypes.byref(s), ctypes.byref(c))
        self.wr(uc.reg_read(UC_X86_REG_RDI), struct.pack('<d', s.value))
        self.wr(uc.reg_read(UC_X86_REG_RSI), struct.pack('<d', c.value))

    def probe(self, uc, _):
        _require(uc.reg_read(UC_X86_REG_RDI) == self.obstacles, 'probe owner')
        xy = self.rd(uc.reg_read(UC_X86_REG_RSI), 16)
        self.probes.append(struct.unpack('<2Q', xy))

    def event(self, ptr):
        tag = self.rq(ptr) - HALF
        if tag == 26:
            return [tag, self.u32(ptr + 32), *struct.unpack('<3Q', self.rd(ptr + 8, 24))]
        if tag == 40:
            return [tag, *struct.unpack('<3Q', self.rd(ptr + 8, 24))]
        _require(tag == 39, 'obstacle marker')
        return [tag]

    def place(self, name, team, pairs, before=None, obstacle=None):
        if team is not None:
            self.invoke(0x3c17d0, self.team, SID, team)
        if before:
            ptr = self.alloc(24)
            self.wr(ptr, struct.pack('<3d', *before))
            self.invoke(0x3c64c0, self.positions, TID, ptr)
        if obstacle:
            xy = self.alloc(16)
            self.wr(xy, struct.pack('<2d', *obstacle[:2]))
            self.invoke(0x3f17a0, self.obstacles, xy, xmm=[obstacle[2]])
        self.invoke(0x3d3630, self.handler)
        self.words = itertools.chain.from_iterable(pairs)
        attempts = []
        self.trace(0x465b33, lambda *_: attempts.append(len(self.probes)))
        gave_up = self.invoke(0x465a70, self.generator, SID, max_steps=5000000) & 0xff
        _require(gave_up in (0, 1) and len(self.consumed) == len(attempts) * 2, 'RNG consumption')
        _require(self.rq(self.rng) == 8, 'RNG count')
        events = self.queued()
        result = self.alloc(32)
        self.invoke(0x3c62b0, result, self.positions, SID)
        if self.u32(result) == 1:
            expected = [[26, SID, *struct.unpack('<3Q', self.rd(result + 8, 24))]]
            _require(events == expected, (events, expected))
        else:
            _require(not events, 'events on failure')
        # Consecutive identical attempts are represented once.
        trials = []
        for i, (start, end) in enumerate(zip(attempts, attempts[1:] + [len(self.probes)])):
            trial = [self.consumed[2*i:2*i+2], self.probes[start:end]]
            if trials and trials[-1][1:] == trial:
                trials[-1][0] += 1
            else:
                trials.append([1, *trial])
        return dict(case=name, team=team, before=before, obstacle=obstacle,
                    trials=trials, gave_up=bool(gave_up), events=events)

    def generate(self, accept_on):
        # The two one-entry maps are inputs. Native constructors, vtables,
        # get_module_wk, clears, placement, terrain and queue methods run.
        soldiers = self.manager(0x455760, 0x46a170)
        targets = self.manager(0x465910, 0x46a350)
        self.singleton_ids(soldiers - 24, SID, 12)
        self.singleton_ids(targets - 24, TID)
        self.invoke(0x3c17d0, self.team, SID, 0)
        self.invoke(0x3c17d0, self.team, TID, 1)
        self.invoke(0x3d3630, self.handler)
        self.invoke(0x3f19a0, self.obstacles)  # marker in the main queue
        terrain, accept = self.alloc(8), self.alloc(8)
        self.wq(terrain, self.generator)
        captured = self.alloc(8)
        self.wq(captured, self.container)
        self.wq(accept, captured)
        self.wq(self.container + 8, self.rq(self.container + 8) + 1)
        callbacks = self.rq(0x957f80 + 32), self.rq(0x957fa8 + 32)
        _require(callbacks == (0x466c20, 0x4661a0), 'generation callbacks')
        small = 0x2800000000000001
        # Terrain one uses a central stack. Later generations use a distinct
        # layout, so leaked old events cannot hide behind equal payloads.
        words = [small] + [small, HALF, HALF] * 5 + [HALF] * 20
        for _ in range(((accept_on or 1) - 1) // 5):
            words += [small] + [small, HALF, HALF // 2] * 5 + [HALF] * 20
        self.words = iter(words)
        staged, paths = [], []

        def checkpoint(*_):
            _require(self.queued() == [[39]], 'main queue')
            staged.append(len(self.queued(True)))
            return int(accept_on is not None and len(staged) == accept_on)

        def result(uc, _):
            table = uc.reg_read(UC_X86_REG_RAX)
            for p in self.buckets(table, 32):
                ptr, n = self.rq(p + 16), self.rq(p + 24)
                _require(n <= self.rq(p + 8) and n <= 2, 'path length')
                paths.append([self.u32(p), [self.u32(ptr + j * 4) for j in range(n)]])

        if accept_on is None:
            self.trace(0x4661a0, checkpoint)
            self.trace(0x468639, result)
        else:
            # Controlled accept/reject sequence for generate_level_custom.
            self.hook(0x4661a0, checkpoint)
        self.invoke(0x466d20, self.generator, terrain, 0x957f80, accept, 0x957fa8,
                    max_steps=100000000)
        _require(not self.queued(True) and self.rd(self.queue + 0x50, 1) == b'\x00', 'staged queue')
        _require(len(staged) == (accept_on or 1), 'retries')
        _require((len(paths) == 2) == (accept_on is None), 'accepted paths')
        return dict(accept_on=accept_on, words=self.consumed, staged=staged, paths=sorted(paths),
                    events=self.queued())


def cases():
    central = (HALF, HALF)
    yield 'missing', None, []
    yield 'left', 0, [central]
    yield 'right', 1, [central]
    yield 'bottom', 1, [(0, 0)] * 100
    yield 'top', 1, [(0, HIGH), central] * 50
    yield 'left-limit', 0, [(HIGH, HALF), central] * 50
    yield 'right-limit', 1, [(HIGH, HALF), central] * 50
    yield 'odd', 0, [(0x637bcda098845af0, 0x581890723782be02)]
    yield 'gap-equal', 0, [central] * 100, [-9.5, 0.0, 0.5]
    yield 'gap-inside', 0, [central, (0, HALF)], [-9.500000000000002, 0.0, 0.5]
    yield 'gap-outside', 0, [central], [-9.499999999999998, 0.0, 0.5]
    yield 'gap-abort', 0, [central] * 100, [-12.5, 0.0, 0.5]
    yield 'gap-last', 0, [central] * 99 + [(0, HALF)], [-12.5, 0.0, 0.5]
    for offset in (0, 0.25, 0.5, 1, 1.5):
        yield f'ring-{offset}', 0, [central, (0, HALF)], None, [-12.5 + offset, 0.0, 0.05]
    yield 'ring-abort', 0, [central] * 100, None, [-12.25, 0.0, 0.05]


def main():
    write = fixture_mode(__doc__)
    rows = [Oracle().place(*args) for args in cases()]
    for row in rows:
        print(row['case'], [(n, len(p)) for n, _, p in row['trials']], row['gave_up'])
    jsonl(OUT, rows, write)
    flows = [Oracle().generate(accept_on) for accept_on in (None, 3, 6, 26)]
    jsonl(ROOT / 'fixtures/level_generation_flow_truth.jsonl', flows, write)


if __name__ == '__main__':
    main()
