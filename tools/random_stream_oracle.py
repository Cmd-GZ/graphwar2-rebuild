#!/usr/bin/env python3
"""Read a simulated thread's original game RNG using deterministic synthetic input.

Only system entropy, TLS storage, atfork registration and thread destructor
registration are provided here. Keep the original rand and rand_chacha code.
"""
import struct

from linux_oracle import (
    LinuxOracle, ROOT, UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI,
    UC_X86_REG_RDX as DX, UC_X86_REG_RCX as CX, UC_X86_REG_RSP as SP, fixture_mode, jsonl,
)

# Artificial test patterns, unrelated to any actual session.
SEEDS = (bytes(range(32)), bytes(range(0xa0, 0xc0)))


class Stream(LinuxOracle):
    def __init__(self, short=False):
        super().__init__()
        self.reads = []
        self.source = b''.join(SEEDS)
        self.short = short
        self.tls = self.alloc(0x400)
        self.hook(0x94ecd0, lambda _: self.tls)
        for addr, name in self.imports.copy().items():
            if name in ('pthread_atfork', '__cxa_thread_atexit_impl', 'syscall'):
                del self.imports[addr]
                self.hook(addr, self.entropy if name == 'syscall' else lambda _: 0)
        assert self.rq(0x9bb290) == 0x750180
        assert self.rq(0x9bbe98) == 0x751610
        self.rc = self.invoke(0x750180)
        assert self.rq(self.tls + 0xe0) == self.rc and self.rq(self.rc) == 2
        self.stream = self.rc + 16
        assert self.rd(self.stream + 0x110, 32) == SEEDS[0]
        assert self.state() == (64, 0, 65536)

    def state(self):
        return tuple(self.rq(self.stream + off) for off in (0x100, 0x130, 0x148))

    def entropy(self, uc):
        assert uc.reg_read(DI) == 318 and uc.reg_read(CX) == 0
        size = uc.reg_read(DX)
        assert size <= 32 and self.rq(uc.reg_read(SP)) == (0x75301b if size else 0x75306a)
        n = min(7, size) if self.short else size
        assert n <= len(self.source)
        if n:
            self.wr(uc.reg_read(SI), self.source[:n])
            self.source = self.source[n:]
        self.reads.append([size, n])
        return n

    def draw(self, bits):
        if bits == 32:
            result = self.invoke(0x47f400)
            assert self.rq(self.rc) == 2
            return result
        assert bits == 64
        return self.invoke(0x47f700, self.stream)


def exercise(short, crossing):
    vm = Stream(short)
    words = 0
    samples = []
    digest = 0xcbf29ce484222325
    # End the old stream with either a full pair or a single low word.
    for width in [64] * 8191 + ([32, 64, 32, 64] if crossing else [64, 64, 32, 64]):
        value = vm.draw(width)
        for byte in value.to_bytes(width // 8, 'little'):
            digest = ((digest ^ byte) * 0x100000001b3) & 0xffffffffffffffff
        if words < 4 or 60 <= words <= 66 or words >= 16378:
            samples.append([words, width, f'{value:0{width // 4}x}', *vm.state()])
        words += width // 32
        available = (words + 63) // 64
        assert vm.state() == ((words - 1) % 64 + 1, ((available - 1) % 256 + 1) * 4,
                              65536 - 256 * ((available - 1) % 256 + 1))
    assert vm.rd(vm.stream + 0x110, 32) == SEEDS[1]
    assert not vm.source
    return dict(crossing=crossing, short=short, seeds=[s.hex() for s in SEEDS],
                reads=vm.reads, samples=samples, fnv64=f'{digest:016x}')


def main():
    write = fixture_mode(__doc__)
    rows = [exercise(short, crossing) for short in (False, True) for crossing in (False, True)]
    for first, second in zip(rows[:2], rows[2:]):
        assert first['samples'] == second['samples'] and first['fnv64'] == second['fnv64']
        assert first['reads'] == [[0, 0], [32, 32], [32, 32]]
        assert second['reads'] == [[0, 0]] + [[32, 7], [25, 7], [18, 7], [11, 7], [4, 4]] * 2
    jsonl(ROOT / 'fixtures/random_stream_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
