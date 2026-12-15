#!/usr/bin/env python3
"""Windows 2.0.60 AI, offline. Compare original PE and ELF, never load a candidate.

Run with 64-bit Windows Python and unicorn. The worker runs in the guest up to
the sender call, with deterministic time and RNG. Its four floating-point
expression/curve entries execute on the CPU in the same pinned DLL. A separate
native constructor and both native searches validate the untimed populations.
All original allocations and the one thread handle stay in this test process.
"""
import argparse
from collections import Counter
import ctypes as C
from contextlib import contextmanager
import gc
import hashlib
import json
from pathlib import Path
import struct
import sys

from unicorn import UC_HOOK_CODE, x86_const as x86

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from guest_random import attach, cursor
from scoring_inputs import ScoringInputs
from windows_machine import WindowsMachine
from windows_path_probe import Oracle, Vec, bits, number
from windows_pe_check import DEFAULT_DLL, IMAGE_BASE as B, ROOT

REFERENCE = ROOT / 'fixtures/evolution_search_truth.jsonl'
OUTPUT = ROOT / 'fixtures/windows_evolution_deltas.jsonl'
AI = ('graphwar_function_evolutionator', 'GraphwarFunctionEvolutionator')
RETURNS = {
    0x138275: 'clone', 0x13867b: 'child',
    0x138976: 'fine0', 0x138d36: 'fine1', 0x138ff0: 'fine2',
    0x139eee: 'current', 0x13a766: 'other', 0x13a253: 'verify',
}


class Board(ScoringInputs):
    """Same initialized data as computer_player_oracle.ThreadProbe.prepare."""
    hash_key = B + 0x664f0

    def arc(self, size):
        p = self.alloc(size + 24)
        self.wr(p, struct.pack('<3Q', 8, 1, 0))
        return p

    def vector(self, count, data):
        if not count:
            return struct.pack('<3Q', 0, 8, 0)
        ptr = self.alloc(len(data), 8)
        self.wr(ptr, data)
        self.owned(ptr, len(data), 8)
        return struct.pack('<3Q', count, ptr, count)

    def inputs(self, row):
        ctrl = self.alloc(32)
        self.wr(ctrl, b'\xff' * 32)
        self.empty = struct.pack('<4Q', ctrl, 0, 0, 0)
        mask = b'\xff' * 600000 if row['air'] else bytes(range(256)) * 2343 + bytes(range(192))
        plane = self.alloc(24)
        self.wr(plane, self.vector(len(mask), mask))
        pos, life, turn, functions, teams = (self.arc(n) for n in (48, 96, 96, 48, 48))
        self.table(pos + 24, [struct.pack('<I4xddd', 101, *row['origin'], .45),
                              struct.pack('<I4xddd', 102, *row['target'])])
        self.table(life + 24, [struct.pack('<II', k, 1) for k in (101, 102)])
        self.table(life + 72, [])
        self.wr(turn + 24, self.ids([7]) + struct.pack('<QII', 0, 1, 240))
        self.table(turn + 64, [struct.pack('<I4x', 7) + self.ids([101]) + bytes(8)])
        initial = row['initial']
        self.table(functions + 24, [self.state(101, initial)] if initial is not None else [])
        self.table(teams + 24, [struct.pack('<II', 101, row['flip']),
                                struct.pack('<II', 102, not row['flip'])])
        previous = self.alloc(24)
        data = b''.join(self.tokens(tokens) + struct.pack('<ddII', i, 1., 2, 3)
                        for i, tokens in enumerate(row['previous']))
        self.wr(previous, self.vector(len(row['previous']), data))
        return (plane, pos, life, turn, functions, teams), previous

    def tokens_out(self, vec):
        cap, p, n = struct.unpack('<3Q', self.rd(vec, 24))
        assert n <= cap < 2000
        return [tag if tag != 17 else f'{v:016x}'
                for tag, v in struct.iter_unpack('<QQ', self.rd(p, 16 * n))] if n else []

    def evaluation(self, p):
        s, d, hits, count = struct.unpack('<2QII', self.rd(p, 24))
        return [f'{s:016x}', f'{d:016x}', hits, count]

    def population(self, vec):
        cap, p, n = struct.unpack('<3Q', self.rd(vec, 24))
        assert n <= cap and n < 1000
        return [[self.tokens_out(ptr), self.evaluation(ptr + 24)] for ptr in range(p, p + n * 48, 48)]


class Native(Oracle, Board):
    """Only local game inputs. Never pass a guest pointer into a native entry."""
    def __init__(self, path):
        super().__init__(path)
        self.smoke()
        self.base = self.library._handle
        self.allocate = C.CFUNCTYPE(C.c_void_p, C.c_size_t, C.c_size_t)(self.base + 0x1e3150)
        self.new = C.CFUNCTYPE(C.c_void_p, C.POINTER(Vec), C.POINTER(Vec))(self.base + 0x2ead0)
        self.rng = self.invoke(B + 0x4afc20)
        assert self.rq(self.rng) == 2

    def alloc(self, size, align=16):
        p = self.allocate(size, align)
        assert p and p % align == 0
        C.memset(p, 0, size)
        return p

    def owned(self, ptr, size, align):
        # Already in the DLL allocator. A constructor or method can consume it.
        pass

    def rd(self, p, n):
        return C.string_at(p, n)

    def wr(self, p, data):
        C.memmove(p, data, len(data))

    def rq(self, p):
        return C.c_size_t.from_address(p).value

    def invoke(self, pc, *args):
        arity = {0x4afc20: 0, 0x67c80: 0, 0x664f0: 2, 0x13b0f0: 10, 0x137a50: 8, 0x139660: 7}
        assert arity[pc - B] == len(args)
        f = C.CFUNCTYPE(C.c_size_t, *([C.c_size_t] * len(args)))(self.base + (pc - B))
        return f(*args)

    def direct(self, row):
        sources, prev = self.inputs(row)
        obj, result = self.alloc(96), self.alloc(24)
        self.invoke(B + 0x13b0f0, obj, *sources, row['mode'], row['limit'], row['through'])
        assert all(self.rq(p) == 7 for p in sources[1:])
        # A thread-local stream owned by this short-lived probe. No DLL code
        # changes. Keep the counters, allocation and TLS ownership intact.
        saved = self.rd(self.rng + 16, 0x160)
        try:
            core = self.rng + 0x120
            self.wr(self.rng + 0x110, struct.pack('<Q', 64))
            self.wr(core, bytes(row['key']) + struct.pack('<4Q', 0, 0, 65536, 65536))
            assert self.invoke(B + 0x67c80) == row['first']
            assert cursor(self, self.rng, core) == 2
            args = (result, obj, 7, 101, row['generations'], row['slots'])
            if row['mode']:
                self.invoke(B + 0x139660, *args, prev)
            else:
                self.invoke(B + 0x137a50, *args, row['per'], prev)
            return self.population(result), cursor(self, self.rng, core) - 2
        finally:
            self.wr(self.rng + 16, saved)

    def attach_math(self, vm):
        """Run the original regex parser and x87/MSVCRT paths on the host CPU."""
        def borrowed(vec):
            cap, addr, n = struct.unpack('<3Q', vm.rd(vec, 24))
            assert n <= cap and n < 1000
            raw = vm.rd(addr, n * 16) if n else b''
            assert all(t < 18 for t, _ in struct.iter_unpack('<QQ', raw))
            storage = C.create_string_buffer(raw)
            return storage, Vec(n, C.addressof(storage), n)

        def copy_out(dst, out):
            assert out.len <= out.cap <= 1000000
            ptr = 8
            if out.cap:
                assert out.ptr
                ptr = vm.alloc(out.cap * 16, 8)
                vm.owned(ptr, out.cap * 16, 8)
                if out.len:
                    vm.wr(ptr, C.string_at(out.ptr, out.len * 16))
                self.dealloc(out.ptr, out.cap * 16, 8)
            vm.wr(dst, struct.pack('<3Q', out.cap, ptr, out.len))
            return dst

        def parse(dst, src, *_):
            cap, ptr, n = struct.unpack('<3Q', vm.rd(src, 24))
            assert n == 1 and vm.rd(ptr, n) == b'0'
            assert vm.allocations.pop(ptr) == (cap, 1)
            p = self.alloc(n, 1)
            self.wr(p, vm.rd(ptr, n))
            out = Vec()
            result = self.new(C.byref(out), C.byref(Vec(n, p, n)))
            assert result == C.addressof(out)
            return copy_out(dst, out)

        def simplify(dst, src, index, _):
            storage, tokens = borrowed(src)
            idx, out = C.c_size_t(vm.rq(index)), Vec()
            self.simplify_fn(C.byref(out), C.byref(tokens), C.byref(idx))
            vm.wq(index, idx.value)
            return copy_out(dst, out)

        def xmm(i):
            return number(vm.uc.reg_read(x86.UC_X86_REG_XMM0 + i) & ((1 << 64) - 1))

        def stack():
            return vm.uc.reg_read(x86.UC_X86_REG_RSP) + 40

        def evaluate(src, *_):
            storage, tokens = borrowed(src)
            index = vm.rq(stack())
            idx = C.c_size_t(vm.rq(index))
            y = self.recursive(C.byref(tokens), xmm(1), xmm(2), xmm(3), C.byref(idx))
            vm.wq(index, idx.value)
            vm.uc.reg_write(x86.UC_X86_REG_XMM0, bits(y))

        def sample(dst, _x, _y, src):
            storage, tokens = borrowed(src)
            out = Vec()
            flip, step, ode = struct.unpack('<B7xdB', vm.rd(stack(), 17))
            assert flip < 2 and ode < 2 and step in (.01, .5)
            self.sample_fn(C.byref(out), xmm(1), xmm(2), C.byref(tokens), flip, step, ode)
            return copy_out(dst, out)

        for pc, fn in [(0x2ead0, parse), (0x2ce80, simplify), (0x2cbd0, evaluate), (0x11d000, sample)]:
            vm.hook(B + pc, fn)


class Worker(Board, WindowsMachine):
    # Larger than the default arena because the test allocator tracks frees
    # without reusing addresses across hundreds of sampled functions.
    ARENA = 0x8000000

    def __init__(self, native):
        super().__init__()
        self.allocations = self.memory_imports()
        self.entry = self.method(('graphwar_computer_player_manager', 'GraphwarComputerPlayerManager'),
                                 'computer_function_thread', 0x5f060)
        for name, rva in [('new', 0x13b0f0), ('calculate_functions', 0x137a50),
                          ('calculate_functions_old', 0x139660), ('score_function', 0x136e10)]:
            self.method(AI, name, rva)
        native.attach_math(self)
        # Thread-local hash keys. The game increments the first word itself.
        keys = self.alloc(16)
        self.wr(keys, struct.pack('<2Q', 12345, 67890))
        self.hook(B + 0xe2700, lambda *_: keys)
        self.reads, self.scores, self.calls = [], [], []
        self.result = None

    def owned(self, ptr, size, align):
        assert ptr not in self.allocations
        self.allocations[ptr] = size, align

    def invoke(self, pc, *args):
        return super().invoke(pc, *args)[0]

    def trace(self, row):
        schedule = [0]
        if row['name'].startswith('time_'):
            schedule.extend([int(row['name'].split('_')[-1]), 26_000_000_000])

        def now(*_):
            assert not self.reads
            self.reads.append(0)
            return 123, 0

        def elapsed(*_):
            assert self.reads
            self.reads.append(schedule[min(len(self.reads), len(schedule) - 1)])
            return divmod(self.reads[-1], 10**9)

        self.hook(B + 0x12f2d10, now)
        self.hook(B + 0x12f2ea0, elapsed)

        def enter(uc, pc, *_):
            self.calls.append(pc - B)
            if pc != B + 0x13b0f0:
                assert uc.reg_read(x86.UC_X86_REG_R8D) == 7
                assert uc.reg_read(x86.UC_X86_REG_R9D) == 101

        def begin(uc, pc, *_):
            assert self.result is None and uc.reg_read(x86.UC_X86_REG_R9D) == 101
            self.result = uc.reg_read(x86.UC_X86_REG_RCX)
            vec = uc.reg_read(x86.UC_X86_REG_R8)
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            self.return_pc = self.rq(sp)
            step = number(self.rq(sp + 40))
            self.scores.append([RETURNS[self.return_pc - B], self.words(), step, self.tokens_out(vec)])

        def end(uc, pc, *_):
            assert self.return_pc == pc and self.result
            self.scores[-1].append(self.evaluation(self.result))
            self.result = None

        def watch(pc, fn):
            self.uc.hook_add(UC_HOOK_CODE, fn, begin=B + pc, end=B + pc)

        for pc in (0x13b0f0, 0x137a50, 0x139660):
            watch(pc, enter)
        watch(0x136e10, begin)
        for pc in RETURNS:
            watch(pc, end)

    def words(self):
        return cursor(self, self.rng, self.core) - 2

    def run(self, row):
        sources, previous = self.inputs(row)
        self.rng, self.core = attach(self, B + 0x4afc20, False, bytes(row['key']))
        assert self.invoke(B + 0x67c80) == row['first'] and self.words() == 0
        self.trace(row)
        # The two words of the sender are only moved before the stop PC.
        for reg, val in zip(self.ARGS, (0, 0, 7, 101), strict=True):
            self.uc.reg_write(reg, val)
        stack = (row['generations'], row['slots'], row['per'], row['limit'],
                 *sources, row['mode'], row['through'], previous)
        self.wq(self.SP, self.END)
        self.uc.reg_write(x86.UC_X86_REG_RSP, self.SP)
        self.wr(self.SP + 40, struct.pack('<13Q', *stack))
        self.uc.emu_start(self.entry, B + 0x107660, count=200_000_000)
        assert self.uc.reg_read(x86.UC_X86_REG_RIP) == B + 0x107660
        assert self.rq(self.uc.reg_read(x86.UC_X86_REG_RSP)) == B + 0x5f199
        assert self.calls == [0x13b0f0, 0x139660 if row['mode'] else 0x137a50]
        assert all(self.rq(p) == 7 for p in sources[1:])
        assert self.result is None and self.reads == row['times']
        return self.population(self.uc.reg_read(x86.UC_X86_REG_R8)), self.words()


@contextmanager
def precision(fp, word):
    incoming = fp.x87_control_word()
    if incoming not in (0x027f, 0x037f):
        raise RuntimeError(f'unsupported initial x87 control word {incoming:#x}')
    try:
        assert fp.x87_select(word) == word
        yield
        assert fp.x87_control_word() == word
    finally:
        assert fp.x87_select(incoming) == incoming


def differences(row, observations):
    """Keep each affected word as [candidate, token, Linux CPU, 027f, 037f]."""
    changes = {'name': row['name'], 'scores': [], 'sent': []}
    for i, cpu in row['cpu_offsets']:
        row['scores'][i][3][-1] = cpu  # See evolution_search_oracle.check_offsets.
    for kind, pos in [('scores', 3), ('sent', 0)]:
        groups = (row[kind], observations[0x027f][kind], observations[0x037f][kind])
        for i, entries in enumerate(zip(*groups, strict=True)):
            linux = entries[0]
            assert all(e[:pos] == linux[:pos] and e[pos+1:] == linux[pos+1:] for e in entries)
            for j, words in enumerate(zip(*(e[pos] for e in entries), strict=True)):
                if len(set(words)) > 1:
                    assert all(isinstance(w, str) and len(w) == 16 for w in words)
                    changes[kind].append([i, j, *words])
    return changes


def observe(fp, native, row, word, counts):
    with precision(fp, word):
        worker = Worker(native)
        population, words = worker.run(row)
        assert words == row['words']
        if not row['name'].startswith('time_'):
            assert native.direct(row) == (population, words), row['name']
            counts['native cases'] += 1
            counts['native population'] += len(population)
        counts.update(cases=1, scores=len(worker.scores), sent=len(population))
        return {'scores': worker.scores, 'sent': population}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--original', type=Path, default=DEFAULT_DLL)
    parser.add_argument('--x87', required=True, type=Path, help='compiled tests/support/windows_x87.rs')
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--check', action='store_true')
    modes.add_argument('--write', action='store_true')
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError('enable assertions')
    data = REFERENCE.read_text(encoding='utf-8')
    if hashlib.sha256(data.encode()).hexdigest() != '23a8dcb27b3c5cf571b46152bd877fbb76a6cf22d729a8832299db93bb4cfd5a':
        raise ValueError('unrecognized ELF input set')
    native = Native(args.original)
    fp = C.CDLL(str(args.x87.resolve()), winmode=0x1100)
    fp.x87_control_word.argtypes, fp.x87_control_word.restype = (), C.c_uint16
    fp.x87_select.argtypes, fp.x87_select.restype = (C.c_uint16,), C.c_uint16
    output, counts = [], {0x027f: Counter(), 0x037f: Counter()}
    for line in data.splitlines():
        row = json.loads(line)
        observations = {word: observe(fp, native, row, word, counts[word]) for word in counts}
        delta = differences(row, observations)
        if delta['scores'] or delta['sent']:
            output.append(delta)
        for column, stat in enumerate(counts.values(), 3):
            for kind in ('scores', 'sent'):
                changed = [v[0] for v in delta[kind] if v[2] != v[column]]
                stat[kind + ' changed expressions'] += len(set(changed))
                stat[kind + ' changed constants'] += len(changed)
        gc.collect()
    for word, stat in counts.items():
        print(f'x87 {word:04x}', dict(stat))
    raw = ''.join(json.dumps(r, separators=(',', ':')) + '\n' for r in output)
    if args.write:
        OUTPUT.write_bytes(raw.encode())
    elif OUTPUT.read_text(encoding='utf-8') != raw:
        raise SystemExit('Windows AI deltas differ. Check runtime and x87 settings before changing fixtures.')
    print(f'{OUTPUT.name}: {len(output)} rows, sha256={hashlib.sha256(raw.encode()).hexdigest()}')


if __name__ == '__main__':
    main()
