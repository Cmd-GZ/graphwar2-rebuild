#!/usr/bin/env python3
"""Exercise Linux 0x4625b0, supplying words only at the 0x47f700 boundary.

The ELF calls external exp and log. Upstream emu maps these to the host's
libm. Include inputs and output bits, to check the exact draw count as well
as each sample. The generator itself does not implement the sampler.
"""
import hashlib
import os
from pathlib import Path
import re
import struct
import tarfile
from collections import Counter

from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSP

from linux_oracle import LinuxOracle, ROOT, REPO_ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/normal_truth.jsonl'
TABLES = {'ZIG_NORM_X': 0x25b428, 'ZIG_NORM_F': 0x25ac20}
HIGH = (1 << 64) - 1
HALF = 1 << 63
PATH = {0x4625f8: 'x', 0x462663: 'f', 0x4626e8: 'a', 0x46270d: 'b'}


def crate_tables():
    """Verify the downloaded crate against the lockfile, without extracting it."""
    lock = (REPO_ROOT / 'Cargo.lock').read_text()
    package, = [p for p in lock.split('[[package]]') if '\nname = "rand_distr"\n' in p]
    assert 'version = "0.4.3"' in package
    digest = re.search(r'checksum = "([0-9a-f]{64})"', package)[1]
    home = Path(os.environ.get('CARGO_HOME', Path.home() / '.cargo'))
    for path in (home, REPO_ROOT / '.reference/cargo-home'):
        for archive in (path / 'registry/cache').glob('*/rand_distr-0.4.3.crate'):
            if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
                continue
            with tarfile.open(archive, 'r:gz') as tf:
                source = tf.extractfile('rand_distr-0.4.3/src/ziggurat_tables.rs').read().decode()
            result = {}
            for name in TABLES:
                body = source.split('static ' + name + ':', 1)[1].split('=', 1)[1].split(']', 1)[0]
                values = [float(s) for s in body.split('[', 1)[1].split(',') if s.strip()]
                result[name] = struct.pack('<257d', *values)
            return result
    raise SystemExit('Missing verified rand_distr 0.4.3 archive. Run cargo fetch --locked with CARGO_HOME set.')


class NormalOracle(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.rng, self.handle = self.alloc(24), self.alloc(8)
        self.wq(self.handle, self.rng)
        self.hook(0x47f700, self.next_word)
        self.x = struct.unpack('<257d', self.rd(0x25b428, 257 * 8))
        assert self.rq(0x9bbea8) == 0x25b428 and self.rq(0x9bbeb0) == 0x25ac20
        assert self.imports[self.rq(0x9bbeb8)].split('@')[0] == 'exp'
        assert self.imports[self.rq(0x9bbec0)].split('@')[0] == 'log'
        assert self.rq(0x19f000) == 0xbfefffffffffffff
        assert self.rq(0x19f208) == self.rq(0x25b428 + 8)

    def next_word(self, uc):
        assert uc.reg_read(UC_X86_REG_RDI) == self.rng + 16
        site = self.rq(uc.reg_read(UC_X86_REG_RSP))
        self.path += PATH[site]
        assert len(self.path) <= len(self.words), (self.path, self.words)
        return self.words[len(self.path) - 1]

    def sample(self, *words):
        self.path, self.words = '', words
        self.invoke(0x4625b0, 0, self.handle)
        bits, = struct.unpack('<Q', struct.pack('<d', self.xmm_get(0)))
        return dict(path=self.path, words=words[:len(self.path)], bits=bits)

    def check_tables(self):
        tables = crate_tables()
        for name, address in TABLES.items():
            assert tables[name] == self.rd(address, 257 * 8), name

    def rows(self):
        for i in range(256):
            # A central point in each bucket. X[256] is zero, so bucket
            # 255 uses the strict wedge comparison even at its midpoint.
            yield self.sample(HALF | (0xf00 + i), HALF, HALF | 1)
        for i in range(1, 256):
            fraction = (1.0 + self.x[i + 1] / self.x[i]) * 0.5
            u = (1.0 + (fraction if i & 1 else -fraction)) * 0.5
            word = (int(u * (1 << 52)) << 12) | i
            for f in (0, HIGH, HALF):
                yield self.sample(word, f, 0x6a0000000000000b)
        for sign in [0, HIGH & ~255]:
            # Immediate acceptance, extreme open-interval endpoints, and a
            # rejected pair followed by another attempt without a new index.
            for a, b in [(HALF, HALF), (HIGH, 0), (0, HIGH), (0, 0),
                         (HIGH, HIGH), (0x1234567812345678, 0xf123456781234567)]:
                yield self.sample(sign, a, b, HALF >> 1, HALF)
        # First differing draw from the historical [58; 32] local AI test.
        # Execute the input against the original sampler, including its retry.
        yield self.sample(0xdc791fe80c0db6ff, 0x20198dc4738ca955, 0x364d97151d627019)
        yield self.sample(255, 0, 0xff, 0, 0, 0, HIGH, HALF, HALF)


def main():
    write = fixture_mode(__doc__)
    oracle = NormalOracle()
    oracle.check_tables()
    rows = list(oracle.rows())
    paths = Counter(row['path'] for row in rows)
    assert paths['x'] == 255 and paths['xf'] >= 256 and paths['xfx'] >= 255
    assert paths['xab'] and paths['xabab'] and paths['xfxfxabab'] == 1
    print('ELF draw paths', dict(paths))
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
