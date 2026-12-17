#!/usr/bin/env python3
"""按录下的随机字预测散布结果，默认对照同一局发布的 AddObstacle。

--capture 仍接受 capture_rand_values.js 的原始 JSON。
--check 另用 Linux 采样路径和跨平台地形实参检查边界与耗字数。
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import struct

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
ELF = REPO_ROOT / '.reference/game/libgraphwarrust.so'
FIXTURES = ROOT / 'fixtures'
SHA256 = '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187'


def bits(word):
    return struct.unpack('<d', struct.pack('<Q', word))[0]


class Stream:
    def __init__(self, tables, words):
        self.x, self.f = tables
        self.words = words
        self.pos = 0
        self.draws = []

    def next(self):
        if self.pos >= len(self.words):
            raise ValueError(f'随机流只含 {self.pos} 个字')
        self.pos += 1
        return self.words[self.pos - 1]

    def open01(self):
        return bits(0x3ff0000000000000 | (self.next() >> 12)) - bits(0x3fefffffffffffff)

    def normal(self):
        while True:
            word = self.next()
            i = word & 255
            u = bits((word >> 12) | 0x4000000000000000) - 3.0
            x = self.x[i] * u
            if abs(x) < self.x[i + 1]:
                return x
            if i == 0:
                r = self.x[1]
                while True:
                    t = math.log(self.open01()) / r
                    if t * t <= -2.0 * math.log(self.open01()):
                        return t - r if u < 0.0 else r - t
            v = (self.next() >> 11) * 2.0 ** -53
            y = self.f[i + 1] + v * (self.f[i] - self.f[i + 1])
            if y < math.exp(-0.5 * x * x):
                return x

    def sample(self):
        start = self.pos
        z = self.normal()
        self.draws.append(self.pos - start)
        return z

    def signed(self):
        self.draws.append(1)
        return 2.0 * ((self.next() >> 11) * 2.0 ** -53) - 1.0

    def scatter(self, minimum):
        count = max(int(self.sample() * 7.0 + 15.0), minimum)
        for _ in range(count):
            radius = max(self.sample() * 1.6 + 2.6, 0.8)
            x = (2 * radius + 25.0) * self.signed()
            y = (2 * radius + 15.0) * self.signed()
            yield x, y, radius


def capture(path):
    if path:
        data = json.loads(path.read_text())
        draws = [int(x['v'], 16) for x in data['draws']]
        circles = [json.loads(o['msg'])['AddObstacle'] for o in data['obstacles']]
        return draws, [(c['pos_x'], c['pos_y'], c['radius']) for c in circles]

    def lines(name):
        return [s for s in (FIXTURES / name).read_text().splitlines() if s and not s.startswith('#')]
    return ([int(w, 16) for w in lines('levelgen_draws.txt')],
            [tuple(map(float, s.split())) for s in lines('levelgen_obstacles.txt')])


def check(tables):
    for fixture in ('normal_truth', 'scatter_truth'):
        lines = (FIXTURES / (fixture + '.jsonl')).read_text().splitlines()
        if not lines:
            raise ValueError(f'空夹具 {fixture}')
        for i, line in enumerate(lines, 1):
            row = json.loads(line)
            stream = Stream(tables, row['words'])
            if fixture == 'normal_truth':
                actual = struct.pack('<d', stream.normal())
                ok = actual == struct.pack('<Q', row['bits'])
            else:
                circles = [struct.pack('<3d', *c).hex() for c in stream.scatter(row['minimum'])]
                ok = circles == row['circles'] and stream.draws == row['draws']
            if not ok or stream.pos != len(row['words']):
                raise ValueError(f'{fixture} 第 {i} 行输出或耗字数不符')
        print(f'{fixture} 共 {len(lines)} 行逐位吻合')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--capture', type=Path)
    ap.add_argument('--so', type=Path, default=ELF)
    ap.add_argument('--start', type=int, default=3, help='跳过的随机字个数')
    ap.add_argument('--min-count', type=int, default=5)
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    data = args.so.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        ap.error('需要仓库登记的 Linux 2.0.60 映像')
    tables = tuple(struct.unpack_from('<257d', data, addr) for addr in (0x25b428, 0x25ac20))
    if args.check:
        check(tables)
    words, observed = capture(args.capture)
    if not 0 <= args.start < len(words):
        ap.error('起始位置超出随机流范围')
    stream = Stream(tables, words[args.start:])
    predicted = list(stream.scatter(args.min_count))
    print(f'预测 {len(predicted)} 个，发布 {len(observed)} 个，消费 {stream.pos} 个随机字')
    if len(predicted) != len(observed):
        raise SystemExit('障碍数量不同')
    for i, (p, o) in enumerate(zip(predicted, observed)):
        if struct.pack('<3d', *p) != struct.pack('<3d', *o):
            raise SystemExit(f'第 {i} 个障碍不同，预测 {p}，发布 {o}')
        if not args.check:
            print(f'  #{i:2d} ({p[0]:9.3f},{p[1]:9.3f}) r={p[2]:6.3f}')
    print('全部坐标和半径逐位吻合')


if __name__ == '__main__':
    main()
