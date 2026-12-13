#!/usr/bin/env python3
"""Read all seven EffectDrawer branches at the supplied Linux Godot ABI.

Use real lookup, turn and clock code. Only replace the engine operations,
including the construction of packed arrays. Probe f32 bits at each push
and the four drawing calls. No frames, textures or native code are exported.
"""
import math
import struct

from unicorn.x86_const import UC_X86_REG_RCX as CX, UC_X86_REG_XMM0 as X0

from effect_drawer_oracle import Drawer, DI, DX, SI, PlaneOracle
from linux_oracle import ROOT, fixture_mode, jsonl


class Draw(Drawer):
    def __init__(self):
        super().__init__()
        self.prims = []
        self.points = []
        self.colors = []
        self.hook(self.rq(0x9bb000), lambda uc: PlaneOracle.get_size(self, uc))
        self.hook(self.rq(0x9bc018), lambda _: self.prims.append(['t', *self.floats(5)]))
        self.hook(self.rq(0x9bbfc0), self.circle)
        self.hook(self.rq(0x9bc228), self.line)
        # The packed array pushes carry a tagged argument at RSI, components
        # starting at +4. Supply owned empty arrays to the builder and drop glue.
        for slot in (0x9bc098, 0x9bc0a8):
            self.hook(self.rq(slot), lambda uc: self.wr(uc.reg_read(DI), bytes(16)))
        for slot in (0x9bb208, 0x9bb1f8):
            self.hook(self.rq(slot), lambda uc: 0)
        self.hook(self.rq(0x9bc0a0), lambda uc: self.push(uc, 2))
        self.hook(self.rq(0x9bc0b0), lambda uc: self.push(uc, 4))
        self.hook(self.rq(0x9bc230), lambda uc: self.wr(uc.reg_read(DI), bytes(96)))
        self.hook(self.rq(0x9bc238), self.poly)
        assert self.rq(0x9bbfd0) == 0x8870b0 and 0x8870b0 not in self.hook_funcs
        self.lookups = []
        for addr in (0x4be6e0, 0x46aa50):
            self.trace(addr, lambda uc, pc: self.lookups.append(pc))

    def floats(self, n):
        return [self.uc.reg_read(X0 + i) & 0xffffffff for i in range(n)]

    def circle(self, uc):
        assert uc.reg_read(DX) == 1 and uc.reg_read(CX) == 0
        self.prims.append(['c', *self.floats(4), *struct.unpack('<4I', self.rd(uc.reg_read(SI), 16))])

    def line(self, uc):
        assert uc.reg_read(DX) == 0
        self.prims.append(['l', *self.floats(5), *struct.unpack('<4I', self.rd(uc.reg_read(SI), 16))])

    def push(self, uc, n):
        p = uc.reg_read(SI)
        assert self.u32(p) == 0
        (self.points if n == 2 else self.colors).extend(struct.unpack(f'<{n}I', self.rd(p + 4, n * 4)))

    def poly(self, _):
        assert len(self.points) == 6 and len(self.colors) == 12
        self.prims.append(['p', *self.points, *self.colors])
        self.points.clear()
        self.colors.clear()

    def draw(self):
        self.prims.clear()
        self.lookups.clear()
        self.invoke_sparse(0x4e1520, self.scene)
        assert self.lookups == ([0x4be6e0, 0x46aa50] if self.rq(self.client) else [])
        assert not self.points and not self.colors
        return self.prims.copy()

    def setups(self):
        self.run('ready')
        assert self.draw() == []
        self.run('open')
        # Empty table still produces a transform. No refresh of the drawer's
        # cached Rc pair between open and draw.
        assert not self.rq(self.scene + 104) and len(self.draw()) == 1
        self.run('effect', 19)
        self.run('frame')
        k, = self.buckets(self.scene + 48, 64)
        self.group = k + 8
        assert self.rq(k + 24) == 80
        self.wq(k + 24, 7)
        local = self.registry[-20][-1] + 24
        teams = self.registry[-13][-1] + 24
        turns = self.registry[-10][-1] + 24
        players = self.alloc(8)
        self.wr(players, struct.pack('<2I', 94, 95))
        self.invoke_sparse(0x3c17d0, teams, 94, 1)
        self.invoke_sparse(0x3c17d0, teams, 95, 0)
        for n in (0, 1, 2):
            self.wr(local, struct.pack('<3Q', 2, players, n))
            yield self.invoke_sparse(0x4be6e0, self.client)
        for i, (player, mode) in enumerate(((94, 0), (95, 0), (94, 1))):
            self.invoke_sparse(0x4638f0, turns, player, 1000 + i)
            self.invoke_sparse(0x462d20, turns, mode)
            yield self.invoke_sparse(0x4be6e0, self.client)
        self.run('stop')
        assert self.draw() == []  # groups are retained until the next process

    def sample(self, case, packed, now, start, duration, center, pos, vel):
        self.run('clock', now)
        raw = struct.pack('<6d', *center, *pos, *vel)
        self.wr(self.group + 24, raw[:16])
        particles = self.rq(self.group + 8)
        for i in range(7):
            self.wr(particles + 48 * i, raw[16:] + struct.pack('<IIB', start, duration, i))
        return dict(case=case, packed=packed, now=now, start=start, duration=duration,
                    inputs=struct.unpack('<6Q', raw), calls=self.draw())


def rows():
    x = Draw()
    zero = (0.0, 0.0)
    for i, packed in enumerate(x.setups()):
        yield x.sample('roster', packed, 6, 1, 12, (-2.5, 4.0), (-1.55, 4.6), (1.0, 2.0))
        if i:
            continue
        for start, duration, now in [
                (20, 17, 0), (20, 17, 20), (20, 17, 21), (20, 17, 36), (20, 17, 37),
                (20, 17, 38), (10, 0, 10), (10, 0, 11), (0xfffffffd, 5, 2),
                (0xfffffffd, 5, 3), (1, 0xfffffffe, 0x7fffffff),
                (1, 0xfffffffe, 0xffffffff)]:
            yield x.sample('time', packed, now, start, duration, (1.0, -2.0),
                           (2.5, -1.0), (0.125, -1.25))
        for center, pos, vel in [
                (zero, zero, zero), ((-0., 0.), (-0., -0.), (0., -0.)),
                ((2., 3.), (2., 3.), (-1., 2.)), (zero, (3., 4.), (0., -0.)),
                (zero, (1e-170, 0.), (1e-170, -1e-170)),
                (zero, (1e-156, 0.), (1e-156, -1e-156)),
                ((3.5, -11.), (4.8, -11.), (1e160, -1e160)),
                ((-2.9, 4.), (-2.5, 4.6), (-5., -7.))]:
            yield x.sample('geometry', packed, 8, 1, 10, center, pos, vel)
        for r in [1., math.sqrt(1. + 2.**-24), math.sqrt(1. + 2.**-23),
                  1.25, math.sqrt(2.), 2.]:
            for dr in (-math.inf, r, math.inf):
                yield x.sample('distance', packed, 3, 2, 2, zero,
                               (math.nextafter(r, dr), 0.), (-0.75, 0.1))


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    samples = list(rows())
    jsonl(ROOT / 'fixtures/effect_draw_truth.jsonl', samples, write)
    print(sum(len(row['calls']) for row in samples), 'calls')
