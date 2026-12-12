#!/usr/bin/env python3
"""Trace both Linux evolution loops, from the worker closure to the mpsc send.

The manager from computer_player_oracle supplies the real closure and channel.
Only its inputs are varied. The worker shares the emulated thread's TLS, so
its ChaCha12 stream starts just after the 64-bit draw for the bot's name.
No randomizer, simplifier, score, sort or dynamics function is substituted.
"""

import ctypes as ct
import struct

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (UC_X86_REG_RAX, UC_X86_REG_RDI, UC_X86_REG_RDX,
                               UC_X86_REG_RIP, UC_X86_REG_RSI, UC_X86_REG_RSP)

from computer_player_oracle import ThreadProbe
from math_function_native import Math
from linux_oracle import ROOT, emu, fixture_mode, jsonl


# score_function return PCs. A has two coarse and three fine call sites.
# B wraps its fine loop around the "next coarse candidate" block.
RETURNS = {
    0x51bc98: 'clone', 0x51c0ce: 'child',
    0x51c3b8: 'fine0', 0x51c6f3: 'fine1', 0x51c9ad: 'fine2',
    0x51d965: 'current', 0x51e218: 'other', 0x51dcd3: 'verify',
}


class Search(ThreadProbe):
    def __init__(self):
        super().__init__()
        self.scores = []
        self.sent = None
        self.times = []
        self.math_imports()
        self.trace(0x4790d9, lambda uc, _: setattr(self, 'rng', uc.reg_read(UC_X86_REG_RAX)))
        self.trace(0x51a750, self.begin_score)
        for pc in RETURNS:
            self.trace(pc, self.end_score)
        self.trace(0x3f27d0, self.send_population)

    def getrandom(self, uc):
        assert uc.reg_read(UC_X86_REG_RDI) == 318
        n = uc.reg_read(UC_X86_REG_RDX)
        assert n in (0, 32)
        if n:
            self.wr(uc.reg_read(UC_X86_REG_RSI), self.seed)
        return n

    def math_imports(self):
        # Use the ELF's libm versions, including the sign of domain-error NaNs.
        self.libm = ct.CDLL('libm.so.6')
        lookup = ct.CDLL(None).dlvsym
        lookup.argtypes = [ct.c_void_p, ct.c_char_p, ct.c_char_p]
        lookup.restype = ct.c_void_p
        for addr, name in self.imports.copy().items():
            name = name.split('@')[0]
            if name not in ('sin', 'cos', 'tan', 'log', 'log10', 'exp', 'pow'):
                continue
            p = lookup(self.libm._handle, name.encode(), b'GLIBC_2.2.5')
            assert p, name
            arity = 2 if name == 'pow' else 1
            f = ct.CFUNCTYPE(ct.c_double, *([ct.c_double] * arity))(p)
            del self.imports[addr]
            self.hook(addr, lambda _, fn=f, n=arity: self.xmm_set(
                0, fn(*(self.xmm_get(i) for i in range(n)))))

    def resume(self):
        # Same calling convention as LinuxOracle.invoke. Register sparse probes
        # at imports and the specified PCs only, to keep fine ODE scans tractable.
        uc = self.uc
        self.wq(self.top, 0xdeadbeef)
        uc.reg_write(UC_X86_REG_RSP, self.top)
        uc.reg_write(UC_X86_REG_RDI, self.closure)

        def dispatch(uc, pc, *_):
            for read in self.traces.get(pc, ()):
                read(uc, pc)
            if pc in self.imports:
                return self._do_import(pc)
            if pc in self.hook_funcs:
                sp = uc.reg_read(UC_X86_REG_RSP)
                ret = self.rq(sp)
                result = self.hook_funcs[pc](uc)
                uc.reg_write(UC_X86_REG_RSP, sp + 8)
                uc.reg_write(UC_X86_REG_RIP, ret)
                if result is not None:
                    uc.reg_write(UC_X86_REG_RAX, result)

        end = emu.TRAP + emu.TRAP_SZ
        hooks = [uc.hook_add(UC_HOOK_CODE, dispatch, begin=emu.TRAP, end=end - 1)]
        try:
            for pc in self.traces.keys() | self.hook_funcs.keys():
                if not emu.TRAP <= pc < end:
                    hooks.append(uc.hook_add(UC_HOOK_CODE, dispatch, begin=pc, end=pc))
            uc.emu_start(0x438780, 0xdeadbeef, timeout=30000000)
            assert uc.reg_read(UC_X86_REG_RIP) == 0xdeadbeef
        finally:
            for h in hooks:
                uc.hook_del(h)

    def clock(self, uc):
        assert uc.reg_read(UC_X86_REG_RDI) == 1
        t = self.schedule[min(len(self.times), len(self.schedule) - 1)]
        self.times.append(t)
        sec, ns = divmod(t, 10**9)
        self.wr(uc.reg_read(UC_X86_REG_RSI), struct.pack('<QQ', 123 + sec, ns))
        return 0

    def words(self):
        # Four 16-word blocks generated together. Discount the name draw.
        return (self.rq(self.rng + 0x140) - 4) * 16 + self.rq(self.rng + 0x110) - 2

    def decode(self, vec):
        ptr, n = self.rq(vec + 8), self.rq(vec + 16)
        assert n <= 10000
        # Only Const has a defined payload. Preserve signed zero and NaN bits.
        return [tag if tag != 17 else f'{v:016x}'
                for tag, v in struct.iter_unpack('<QQ', self.rd(ptr, 16 * n))] if n else []

    def evaluation(self, ptr):
        s, d, hits, count = struct.unpack('<QQII', self.rd(ptr, 24))
        return [f'{s:016x}', f'{d:016x}', hits, count]

    def begin_score(self, uc, _):
        self.ret = uc.reg_read(UC_X86_REG_RDI)
        self.return_pc = self.rq(uc.reg_read(UC_X86_REG_RSP))
        self.scores.append([RETURNS[self.return_pc], self.words(), self.xmm_get(0),
                            self.decode(uc.reg_read(UC_X86_REG_RDX))])

    def end_score(self, _, pc):
        assert self.return_pc == pc and len(self.scores[-1]) == 4
        self.scores[-1].append(self.evaluation(self.ret))

    def send_population(self, uc, _):
        assert self.sent is None
        vec = uc.reg_read(UC_X86_REG_RDX)
        ptr, n = self.rq(vec + 8), self.rq(vec + 16)
        assert n < 1000
        self.sent = [[self.decode(p), self.evaluation(p + 24)]
                     for p in range(ptr, ptr + 48 * n, 48)]

    def search(self, name, mode=0, generations=1, slots=3, per=5, limit=5, initial=(),
               previous=(), air=False, through=False, origin=(0., 0.), flip=False,
               target=(1., 0., .45), schedule=(0,), seed=bytes(range(32))):
        self.seed = seed
        self.schedule = schedule
        self.prepare(initial)
        self.table(self.arcs['GraphwarPlanePosManager'] + 24,
                   [struct.pack('<I4xddd', 101, *origin, .45),
                    struct.pack('<I4xddd', 102, *target)])
        if flip:
            self.table(self.arcs['GraphwarTeamManager'] + 24,
                       [struct.pack('<II', 101, 1), struct.pack('<II', 102, 0)])
        name_draw = self.run('add', 7, generations, slots, per, limit)['random_word']
        self.run('turn', 7, 101, mode)
        assert self.words() == 0
        if previous:
            # Incoming scores deliberately increase with the index.
            payload = b''.join(self.tokens(tokens) + struct.pack('<ddII', i, 1., 2, 3)
                               for i, tokens in enumerate(previous))
            self.wr(self.closure + 40, self.vector(len(previous), payload))
        if air:
            self.wr(self.rq(self.closure + 24), b'\xff' * 600000)
        self.wr(self.closure + 129, bytes([through]))
        self.resume()
        assert self.sent is not None and self.times
        return dict(name=name, key=list(seed), first=name_draw,
                    mode=mode, generations=generations, slots=slots, per=per,
                    limit=limit, initial=initial, previous=previous, air=air, through=through,
                    origin=origin, flip=flip, target=target, times=self.times,
                    scores=self.scores, sent=self.sent, words=self.words())


def cases():
    x, y, c, add = (0, 0.), (1, 0.), (17, 3.), (3, 0.)
    warm = [[add, x, c], [add, c, c], [add, x, x]]
    zero = [(17, 0.)]
    thin = (.998046875, 0., .001)
    yield 'cold', dict(slots=10)
    yield 'first_tier', dict(slots=10, generations=3, seed=bytes([58]) * 32)
    yield 'empty_parent', dict(previous=[[]] * 3)
    yield 'splice_boundary', dict(previous=[[(14, 0.)] * n + [x] for n in (18, 19, 20)],
                                  per=6, limit=100)
    yield 'large', dict(slots=50, generations=2, limit=200, seed=bytes(reversed(range(32))))
    yield 'three_rounds', dict(generations=3, slots=5, limit=25)
    yield 'partial_memory', dict(previous=warm[:1], limit=50, per=3, generations=2)
    yield 'preserve_order', dict(previous=warm + [zero], per=1, generations=0)
    yield 'ignore_extra', dict(previous=warm + [zero], per=1)
    for limit in (2, 3, 4, 5):
        yield f'length_{limit}', dict(previous=warm, limit=limit, per=1)
    yield 'flip', dict(previous=warm, per=2, origin=(3.25, -2.75), flip=True, limit=18)
    yield 'fine_miss', dict(previous=[zero] * 3, per=1, air=True, target=thin)
    yield 'fine_then_next', dict(previous=[zero] * 3, per=1, air=True, target=thin,
                                 generations=2, limit=1)
    yield 'through', dict(previous=warm, per=1, through=True)
    yield 'old_cold', dict(mode=1, slots=10)
    yield 'old_empty_mutate', dict(mode=1, slots=40)
    yield 'old_flip', dict(mode=1, slots=4, initial=[add, x, y], origin=(2., .5),
                           flip=True, target=(.5, 0., .45), air=True, seed=bytes([12]) * 32)
    yield 'old_missing_mutate', dict(mode=1, initial=None, slots=50, limit=15,
                                     generations=3, seed=bytes(32))
    yield 'old_missing', dict(mode=1, initial=None, generations=0)
    yield 'old_long', dict(mode=1, slots=40, initial=[add, y, add, c, c], generations=2)
    yield 'old_fold_at_return', dict(mode=1, slots=1, initial=[add, c, c])
    yield 'old_fine_miss', dict(mode=1, slots=1, initial=zero, air=True, target=thin)
    yield 'old_fine_retry', dict(mode=1, slots=4, initial=zero, air=True, target=thin)
    for mode in (0, 1):
        for tick in (25000000000, 25000000001):
            yield f'time_{mode}_{tick}', dict(mode=mode, initial=[add, x, c], previous=warm,
                                              generations=3, schedule=(0, tick, 26000000000))


def check_empty_result():
    """Run the zero-generation worker and stop at the manager's unwrap panic."""
    probe = Search()
    row = probe.search('zero', slots=10, generations=0)
    assert (row['scores'], row['sent'], row['words']) == ([], [], 0)

    class EmptyPopulation(Exception):
        pass

    def stop(uc, _):
        loc = uc.reg_read(UC_X86_REG_RDI)
        assert probe.rq(uc.reg_read(UC_X86_REG_RSP)) == 0x478e91
        assert loc == 0x959c78
        assert probe.rd(probe.rq(loc), probe.rq(loc + 8)) == b'src/graphwar_computer_player_manager.rs'
        assert struct.unpack('<II', probe.rd(loc + 16, 8)) == (221, 72)
        raise EmptyPopulation()

    assert probe.rq(0x9ba870) == 0x925410
    assert probe.rd(0x2a8ead, 43) == b'called `Option::unwrap()` on a `None` value'
    probe.trace(0x925410, stop)
    try:
        probe.run('tick', 1)
    except EmptyPopulation:
        print('level=0, empty Normal population reaches Option::unwrap at 221:72')
        return
    raise AssertionError('zero-generation worker did not return an empty population')

def check_offsets(rows):
    """Independently check every temporary offset using the real CPU evaluator.

    On NaN + NaN Linux SSE2 keeps the left operand (0x4ebb48 addsd xmm5,xmm3).
    Unicorn keeps the right one. Preserve both readings. A finite difference,
    a different input, or a new discrepancy requires investigation.
    """
    native = Math()
    offsets = 0
    differences = []
    for row in rows:
        row['cpu_offsets'] = []
        if row['mode']:
            continue
        x, y = row['origin']
        for index, (_, _, _, prepared, _) in enumerate(row['scores']):
            assert prepared[0] == 3 and isinstance(prepared[-1], str)
            raw = [(17, int(v, 16)) if isinstance(v, str) else (v, 0) for v in prepared[1:-1]]
            value = native.evaluate_tokens(raw, -x if row['flip'] else x)
            actual = struct.pack('>d', y - value).hex()
            offsets += 1
            if actual != prepared[-1]:
                differences.append((row['name'], index, prepared[-1], actual))
                row['cpu_offsets'].append([index, actual])
    print('x86-64 offsets', offsets, 'Unicorn vs CPU', differences)
    assert differences == [('large', 158, '7ff8000000000000', 'fff8000000000000')]

if __name__ == '__main__':
    write = fixture_mode(__doc__)
    rows = [Search().search(name, **options) for name, options in cases()]
    check_offsets(rows)
    check_empty_result()
    print('scored', sum(len(r['scores']) for r in rows), 'sent', sum(len(r['sent']) for r in rows))
    jsonl(ROOT / 'fixtures/evolution_search_truth.jsonl', rows, write)
