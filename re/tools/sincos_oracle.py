#!/usr/bin/env python3
"""Original EffectData::new streams and Windows place_entity, offline.

Run once per platform with 64-bit Python and unicorn. PE code uses the CPU
for the DLL's own sincos. The Linux ELF imports the host glibc sincos.
The 120 captured level draws are reused as test input, not attributed to an
original explosion. All remaining words are controlled.
"""
import argparse
import json
import math
from pathlib import Path
import struct
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from unicorn import UC_HOOK_CODE, x86_const as x86
from windows_machine import WindowsMachine
from windows_path_probe import ORIGINAL_SHA256, ROOT, bits, number
from windows_pe_check import DEFAULT_DLL, IMAGE_BASE as B

FIX = ROOT / 'fixtures'
MASK = (1 << 64) - 1


def xorshift(seed):
    while True:
        seed ^= (seed << 13) & MASK
        seed ^= seed >> 7
        seed ^= (seed << 17) & MASK
        yield seed


def streams():
    words = [int(s, 16) for s in (FIX / 'levelgen_draws.txt').read_text(encoding='utf-8').splitlines()
             if s and not s.startswith('#')]
    assert len(words) == 120
    # Two historical xorshift tests and the original 60-particle prefix.
    for key, x, y, tick, seed in [
        ('outer', 1.5, -2.5, 3, 0x243f6a8885a308d3),
        ('mean', 0.0, 0.0, 7, 0x9e3779b97f4a7c15),
    ]:
        draws = xorshift(seed)
        yield key, x, y, tick, [next(draws) for _ in range(160)]
    yield 'capture', -1.0, 2.0, 0, words + [1 << 63, MASK, 0, 0, MASK, MASK, 1 << 62, 1 << 63] * 5


class Windows(WindowsMachine):
    def __init__(self, native):
        super().__init__()
        self.memory_imports()
        self.effect = self.method(('effect_drawer', 'EffectData'), 'new', 0xc7400)
        self.place = self.method(('graphwar_level_generator', 'GraphwarLevelGenerator'),
                                 'place_entity', 0xd63d0)
        self.obstacle = self.method(('graphwar_obstacle_manager', 'GraphwarObstacleManager'),
                                    'add_obstacle', 0x103ac0)
        self.rng = self.alloc(0x168)
        self.wr(self.rng, struct.pack('<2Q', 1, 1))
        self.wq(self.rng + 0x110, 2)

        def acquire(*_):
            # Keep PE Standard<f64>::sample (0x67810), feeding one u64 at a
            # time into the buffered generator. Check the prior borrow and draw.
            assert self.rq(self.rng) == 1 and self.rq(self.rng + 0x110) == 2
            self.wq(self.rng, 2)
            self.wq(self.rng + 0x110, 0)
            self.wq(self.rng + 16, next(self.words))
            return self.rng

        def sincos(_, sine, cosine, __):
            angle = number(self.uc.reg_read(x86.UC_X86_REG_XMM0) & MASK)
            assert 0 <= angle <= math.tau
            s, c = native.sincos(angle)
            self.wr(sine, struct.pack('<d', s))
            self.wr(cosine, struct.pack('<d', c))

        self.hook(B + 0x4afc20, acquire)
        self.hook(B + 0x13753d0, sincos)

    def consumed(self):
        assert next(self.words, None) is None
        assert self.rq(self.rng) == 1 and self.rq(self.rng + 0x110) == 2

    def explosion(self, out, x, y, tick, draws):
        self.words = iter(draws)
        self.uc.reg_write(x86.UC_X86_REG_XMM1, bits(x))
        self.uc.reg_write(x86.UC_X86_REG_XMM2, bits(y))
        self.wq(self.SP + 0x28, tick)
        self.invoke(self.effect, out, 0, 0, 0)
        self.consumed()

    def placements(self):
        # Remap only the three weak module lookups. PE team, position, grid,
        # queue, distance, rejection and retry methods all run unmodified.
        queue, buf, root = self.alloc(88), self.alloc(8 * 72), self.alloc(16)
        self.wr(queue, struct.pack('<11Q', 7, 1, 0, 8, buf, 0, 0, 0, 8, 0, 0))
        team, pos, obstacles = refs = [self.alloc(96) for _ in range(3)]
        teams, coords, grid = [self.alloc(112) for _ in range(3)]
        for rc, data, offset, lookup in zip(refs, [teams, coords, grid], [24, 16, 24],
                                             [0x53910, 0x51c30, 0x52ec0]):
            self.wr(rc, struct.pack('<5Q', 1, 1, 0, rc, queue))
            self.wq(rc + 24 + offset, data)
            self.wr(data, struct.pack('<2Q', 2, 1))

            def get(src, *_, rc=rc):
                assert src == root
                self.wq(rc, self.rq(rc) + 1)
                return rc
            self.hook(B + lookup, get)

        mask = self.alloc(600000)
        self.wr(grid + 24, struct.pack('<3Q', 600000, mask, 600000))
        scratch = self.alloc(24)

        def trace(uc, pc, *_):
            if pc == B + 0xd6541:
                attempts.append([])
            else:
                ptr = uc.reg_read(x86.UC_X86_REG_RDX)
                attempts[-1].append(list(struct.unpack('<QQ', self.rd(ptr, 16))))

        for pc in [B + 0xd6541, B + 0x1038d0]:
            self.uc.hook_add(UC_HOOK_CODE, trace, begin=pc, end=pc)
        for line in (FIX / 'level_generator_truth.jsonl').read_text(encoding='utf-8').splitlines():
            row = json.loads(line)
            self.wr(mask, b'\xff' * 600000)
            for table, width in [(teams, 8), (coords, 32)]:
                ctrl = self.alloc(width * 32 + 48) + width * 32
                self.wr(ctrl, b'\xff' * 48)
                self.wr(table + 24, struct.pack('<6Q', ctrl, 31, 28, 0, 11, 22))
            if row['team'] is not None:
                self.invoke(B + 0xcd8a0, team + 24, 7, row['team'])
            if row['before']:
                self.wr(scratch, struct.pack('<3d', *row['before']))
                self.invoke(B + 0xd9de0, pos + 24, 19, scratch)
            if row['obstacle']:
                x, y, r = row['obstacle']
                self.wr(scratch, struct.pack('<2d', x, y))
                self.uc.reg_write(x86.UC_X86_REG_XMM2, bits(r))
                self.invoke(self.obstacle, obstacles + 24, scratch)
            self.wq(queue + 48, 0)
            attempts = []
            self.words = (w for n, words, _ in row['trials'] for _ in range(n) for w in words)
            result, _ = self.invoke(self.place, root, 7)
            self.consumed()
            assert (result & 255) == row['gave_up']
            assert all(self.rq(rc) == 1 and self.rq(rc + 16) == 0 for rc in refs)
            assert self.rq(grid + 16) == self.rq(teams + 16) == self.rq(coords + 16) == 0
            assert self.rq(queue + 48) == len(row['events']) <= 1
            if row['events']:
                tag, x, y, radius, sid = struct.unpack('<4QI', self.rd(buf, 36))
                assert [[tag - (1 << 63), sid, x, y, radius]] == row['events']
            index, changes = 0, []
            for trial, (n, _, linux) in enumerate(row['trials']):
                first = attempts[index]
                assert len(first) == len(linux) and attempts[index:index+n] == [first] * n
                for i, (old, new) in enumerate(zip(linux, first)):
                    if old != new:
                        changes.append([trial, i, old, new])
                index += n
            assert index == len(attempts)
            yield dict(case=row['case'], attempts=index, probes=sum(map(len, attempts)), changes=changes)


def explosions(vm):
    out = vm.alloc(56)
    for key, x, y, tick, draws in streams():
        if isinstance(vm, Windows):
            vm.explosion(out, x, y, tick, draws)
        else:
            vm.words = iter(draws)
            vm.consumed.clear()
            vm.invoke(0x4ea690, out, 0, tick, xmm=[x, y])
            assert vm.consumed == draws
        cap, ptr, n, cx, cy, start, delay, duration = struct.unpack('<5Q3I', vm.rd(out, 52))
        assert cap >= n == 80
        assert (cx, cy, start, delay, duration) == (bits(x), bits(y), tick, 10, 15)
        velocities = []
        for i in range(n):
            ax, ay, vx, vy, t, d, phase = struct.unpack('<4Q2IB', vm.rd(ptr + 48 * i, 41))
            assert (ax, ay, t, d, phase) == (cx, cy, start + 10, 15, int(i < 64))
            velocities.append([vx, vy])
        yield dict(case=key, center=[x, y], start=start, velocities=velocities)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--original', type=Path, help='Windows DLL with its runtime dependencies')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--write', action='store_true')
    action.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if not __debug__:
        parser.error('Enable Python assertions')

    def save(filename, rows):
        data = ''.join(json.dumps(row, separators=(',', ':')) + '\n' for row in rows)
        path = FIX / filename
        if args.check:
            if data != path.read_text(encoding='utf-8'):
                sys.exit(filename + ' differs')
        else:
            path.write_text(data, encoding='utf-8', newline='\n')

    if sys.platform == 'win32':
        import hashlib
        from windows_effect_probe import NativeEffects
        dll = args.original or DEFAULT_DLL
        data = dll.read_bytes()
        if hashlib.sha256(data).hexdigest() != ORIGINAL_SHA256:
            parser.error('wrong original DLL')
        vm, platform = Windows(NativeEffects(dll, data)), 'windows'
    else:
        if args.original is not None:
            parser.error('--original requires Windows x64 Python')
        from level_generator_oracle import Oracle
        vm, platform = Oracle(), 'linux'

    particles = list(explosions(vm))
    print(platform, len(particles), 'explosions,', sum(len(r['velocities']) for r in particles), 'particles')
    if platform == 'linux':
        # Hold sincos fixed, so arithmetic, draw order and fields have their
        # own cross-image control independent of the archived x87 values.
        class Glibc:
            @staticmethod
            def sincos(angle):
                return math.sin(angle), math.cos(angle)

        vm = Windows(Glibc())
        assert particles == list(explosions(vm))
    results = list(vm.placements())
    assert len(results) == 19
    print('PE place_entity:', len(results), 'cases,', sum(r['attempts'] for r in results), 'attempts,',
          sum(r['probes'] for r in results), 'probes,',
          sum(len(r['changes']) for r in results), 'distinct in-trial probe differences')
    if platform == 'linux':
        assert not any(r['changes'] for r in results)
    else:
        save('windows_placement_deltas.jsonl', results)
    save(f'{platform}_explosion_streams.jsonl', particles)


if __name__ == '__main__':
    main()
