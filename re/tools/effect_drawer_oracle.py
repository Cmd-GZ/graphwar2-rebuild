#!/usr/bin/env python3
"""Run Linux EffectDrawer behind the original Backend, GameClient and event queue.

Inject a Control in place of the Godot scene and feed deterministic 64-bit
words at the RNG boundary. Game callbacks, storage, construction, trigonometry
(glibc), obstacle checks and integration run unchanged. Serialize only defined
fields, in ascending effect_id order, independently of HashMap.RandomState.
"""
import argparse
import struct
import zlib
from pathlib import Path

from backend_subscription_oracle import Subscriptions, DI, DX, SI, HIGH
from level_generator_oracle import Oracle as Generator
from linux_oracle import ROOT, jsonl
from plane_oracle import PlaneOracle

OUT = ROOT / 'fixtures/effect_drawer_truth.jsonl'
KINDS = ('ExplosionEffect', 'DeathEffect', 'SparkEffect', 'AshEffect')
SEED = 0x9e3779b97f4a7c15
MASK = (1 << 64) - 1


class Drawer(Subscriptions):
    def __init__(self):
        super().__init__()
        assert struct.unpack('<d', self.rd(0x19fdc0, 8)) == (0.005,)
        self.rng = self.rc(16)
        self.seed = SEED
        self.draws = 0
        self.hook(self.rq(0x9bb290), lambda uc: Generator.thread_rng(self, uc))
        self.hook(0x47f700, self.next_word)
        assert self.imports.pop(self.rq(0x9bbed0)).split('@')[0] == 'sincos'
        self.hook(self.rq(0x9bbed0), lambda uc: Generator.sincos(self, uc))
        # Disable duration logging. Supply the scene/tree/base operations needed
        # by ready, process and the two mutable Gd captures, including Drop.
        self.hook(self.rq(0x9bafe8), lambda uc: uc.reg_write(DX, 0) or 0)
        self.redraw = 0
        self.guard = self.alloc(0x50)
        self.scene = p = self.alloc(0x120)
        self.wr(p, bytes(0x120))
        self.wr(p, struct.pack('<6Q', 0, 4, 0, 0, 1, 2))
        self.wr(p + 48, self.rd(self.module_container() + 24, 48))
        self.bound = True
        for addr in (0x4066c0, 0x406520, 0x47fb90, self.rq(0x9ba680), self.rq(0x9ba6a8)):
            self.hook(addr, lambda _: 0)
        for addr, op in [
                (0x44ac60, 'to_gd'), (0x447e20, 'tree'), (0x3ab590, 'node'),
                (0x4095a0, 'root_node'), (0x44c0b0, 'tree'), (0x40a0d0, 'plane_node'),
                (self.rq(0x9bb7c0), 'release'), (self.rq(0x9ba7e8), 'release'),
                (0x4ddcf0, 'plane_base'), (self.rq(0x9baa60), 'queue_redraw')]:
            self.hook(addr, lambda uc, func=getattr(PlaneOracle, op): func(self, uc))
        self.visits = []
        self.pairs = [(0, 0)]
        for addr in (0x4e2a30, 0x4e2d50, 0x4ea690, 0x4eb450, 0x3cb080, 0x444200):
            self.trace(addr, lambda uc, pc: self.visits.append(pc))

        self.frame_ops = None
        self.connected = False
        for pc in (0x46bd00, 0x46aa50, 0x46a600, 0x3cb080, 0x444200):
            self.trace(pc, self.inspect_process)

    def inspect_process(self, uc, pc):
        if self.frame_ops is None:
            return
        self.frame_ops.append(pc)
        if len(self.frame_ops) < 3:
            return
        obstacles, tick, effects = [self.registry[i][-1] for i in (-11, -22, -9)]
        assert self.rq(self.scene + 96) == obstacles and self.rq(self.scene + 104) == tick
        # (obstacles, clock, effect table) strong counts and RefCell reads.
        refs = [self.rq(p) for p in (obstacles, tick, effects)]
        reads = [self.rq(p + 16) for p in (obstacles, tick, effects)]
        if pc == 0x3cb080:
            env = uc.reg_read(DI)
            assert self.rq(self.rq(env)) == effects + 24
            assert self.u32(self.rq(env + 8)) == self.u32(tick + 88)
            assert self.rq(self.rq(env + 16)) == obstacles + 24
            assert self.rq(env + 24) == self.scene + 48
            self.frame_ids.append(uc.reg_read(SI) & 0xffffffff)
            assert refs == [3, 3, 2] and reads == [1, 1, 1]
        elif pc == 0x444200:
            assert uc.reg_read(DI) == self.scene + 48
            assert self.u32(uc.reg_read(SI)) == self.u32(tick + 88)
            assert refs == [2, 3, 1] and reads == [0, 1, 0]
        elif pc == 0x46aa50 and len(self.frame_ops) > 5:
            # The clock for expiry is obtained after all create-side drops.
            assert refs == [2, 2, 1] and reads == [0, 0, 0]

    def process(self):
        p = self.scene
        n = self.rq(p + 16)
        pending = [self.u32(self.rq(p + 8) + i * 4) for i in range(n)]
        self.frame_ops, self.frame_ids = [], []
        self.invoke_sparse(0x4e2f80, p)
        expected = []
        if self.connected:
            expected = [0x46bd00, 0x46aa50, 0x46a600, 0x46bd00, 0x46aa50]
            expected += [0x3cb080] * n + [0x46aa50]
            if self.u32(self.tick + 40) == 10**9:
                expected.append(0x444200)
            assert self.frame_ids == pending
        assert self.frame_ops == expected, (self.frame_ops, expected)
        self.frame_ops = None

    def next_word(self, _):
        self.seed = (self.seed * 6364136223846793005 + 1442695040888963407) & MASK
        self.draws += 1
        return self.seed

    def receive(self, effect_id, start, kind, *, center=(-2.5, 4.0)):
        text = (f'{{"EffectInfo":{{"effect_id":{effect_id},"effect_type":"{KINDS[kind]}",'
                f'"start_tick":{start},"pos_x":{center[0]},"pos_y":{center[1]}}}}}').encode()
        data, event = self.alloc(len(text)), self.alloc(72)
        self.wr(data, text)
        self.invoke_sparse(0x5041b0, event, data, len(text))
        assert self.rq(event) == HIGH + 44
        self.invoke_sparse(0x3e2830, event, self.client, self.client + 64)
        self.invoke_sparse(0x3d3630, self.client + 8)

    def run(self, op, arg=0, start=0, kind=0):
        p = self.scene
        self.visits.clear()
        if op == 'ready':
            self.invoke_sparse(0x4e25b0, p)
            assert sorted((name, self.rq(v + 32), self.rq(v + 8))
                          for _, name, _, v in self.entries()) == [
                              ('effect_info_event', 0x4e2d50, 24), ('tick_event', 0x4e2a30, 24)]
        elif op == 'open':
            self.start([])
            self.connected = True
            assert self.registry[-11][1] == 0x46a3f0
            self.pairs.append((self.registry[-11][-1], self.tick - 24))
        elif op == 'stop':
            self.invoke_sparse(0x5147f0, self.backend)
            self.connected = False
        elif op == 'frame':
            self.process()
        elif op == 'effect':
            self.receive(arg, start, kind)
        elif op == 'missing':
            self.effect(arg)  # event queue only, no remote handler / manager entry
        elif op == 'tick':
            for _ in range(arg):
                self.advance()
        elif op == 'clock':
            self.wr(self.tick + 64, struct.pack('<I', arg))
        elif op == 'toggle':
            self.invoke_sparse(0x3d6080, self.backend, self.client)
        elif op == 'wall':
            point = self.alloc(16)
            self.wr(point, struct.pack('<2d', -2.5, 4.0))
            self.invoke(0x3f17a0, self.pairs[-1][0] + 24, point, xmm=[0.5])
            self.invoke_sparse(0x3d3630, self.client + 8)
        else:
            raise ValueError(op)
        assert self.rq(self.rng) == 8
        assert self.visits.count(0x4e2a30) == (arg if op == 'tick' else 0)
        assert self.visits.count(0x4e2d50) == int(op in ('effect', 'missing'))
        n = self.rq(p + 16)
        ids = struct.unpack(f'<{n}I', self.rd(self.rq(p + 8), 4 * n)) if n else ()
        cached = self.pairs.index((self.rq(p + 96), self.rq(p + 104)))
        groups, state = [], bytearray()
        for k in sorted(self.buckets(p + 48, 64), key=self.u32):
            buf, size = self.rq(k + 16), self.rq(k + 24)
            groups.append((self.u32(k), size, *struct.unpack('<3I', self.rd(k + 48, 12))))
            state.extend(self.rd(k, 4) + self.rd(k + 32, 28))
            for i in range(size):
                state.extend(self.rd(buf + 48 * i, 41))
        assert len(groups) == self.rq(p + 72)
        clock = self.pairs[cached][1]
        return dict(op=op, arg=arg, start=start, kind=kind, pending=ids,
                    cached=cached, now=self.u32(clock + 88) if clock else None,
                    paused=self.u32(clock + 64) != 10**9 if clock else None,
                    groups=groups, crc=zlib.crc32(state), redraw=self.redraw,
                    words=self.draws, built=self.visits.count(0x4ea690),
                    stepped=self.visits.count(0x4eb450)), state


def rows(data, factory=Drawer):
    # ready before/after opening a client, duplicate IDs and replacement,
    # frame-independent ticks, holes in the manager, paused and live deadlines.
    for session, scenario in enumerate([
            [('ready',), ('frame',), ('open',), ('tick', 1), ('frame',),
             ('effect', 101, 2, 0), ('effect', 102, 2, 1), ('effect', 103, 2, 2),
             ('effect', 104, 2, 3), ('frame',), ('tick', 1), ('frame',), ('frame',),
             ('tick', 1), ('tick', 6), ('tick', 1), ('frame',), ('tick', 2),
             ('clock', 27), ('frame',), ('toggle',), ('frame',), ('clock', 47),
             ('frame',), ('clock', 671), ('frame',), ('clock', 672), ('frame',)],
            [('open',), ('ready',), ('missing', 88), ('effect', 3, 1, 0), ('frame',),
             ('effect', 3, 0, 2), ('tick', 3), ('frame',), ('frame',),
             ('wall',), ('effect', 88, 2, 1), ('frame',), ('tick', 1), ('frame',),
             ('effect', 3, 1, 3), ('frame',), ('effect', 77, 10), ('frame',),
             ('open',), ('tick', 1), ('frame',), ('tick', 1), ('stop',), ('frame',),
             ('open',), ('effect', 77, 0), ('frame',), ('stop',), ('frame',)],
            [('ready',), ('open',), ('frame',), ('effect', 42, 4), ('clock', 30),
             ('toggle',), ('frame',), ('effect', 43, 29, 3), ('frame',),
             ('clock', 0xfffffff0), ('effect', 44, 0xfffffff0), ('frame',),
             ('clock', 20), ('effect', 0xffffffff, 10, 1), ('frame',), ('tick', 1),
             ('stop',), ('frame',)]]):
        x = factory()
        for step in scenario:
            row, state = x.run(*step)
            data.extend(state)
            yield dict(session=session, **row)


class CheckedDrawer(Drawer):
    """Observe the cached Rc guards independently of the serialized state."""

    def __init__(self):
        super().__init__()
        self.counts = {'rng': 0, 'step': 0, 'stale': 0, 'redraw': 0}
        for pc in (0x4e2b63, 0x4e2bb4, 0x4e35ec, 0x4e3600, 0x47f700, self.rq(0x9bb290)):
            self.trace(pc, self.observe_guard)

    def observe_guard(self, uc, pc):
        if pc == self.rq(0x9bb290):
            assert self.frame_ops is not None and self.rq(self.rng) == 8
            self.counts['rng'] += 1
            return
        if pc == 0x47f700:
            assert self.rq(self.rng) == 9 and uc.reg_read(DI) == self.rng + 16
            return

        obstacles, clock = (self.rq(self.scene + off) for off in (96, 104))
        if pc == 0x4e2b63:
            assert uc.reg_read(SI) == obstacles + 24
            assert uc.reg_read(DX) == self.u32(clock + 88)
            self.counts['step'] += 1
            self.counts['stale'] += (obstacles, clock) != self.pairs[-1]
        elif pc == 0x4e35ec:
            self.counts['redraw'] += 1
        for rc in (obstacles, clock):
            if rc:
                assert self.rq(rc + 16) == int(pc == 0x4e2b63)
        assert self.rq(self.backend - 8) == int(pc == 0x4e35ec)


def check_cache_gate():
    """An absent clock bypasses even a conflicting obstacle guard."""
    p = Drawer()
    p.run('ready')
    p.run('open')
    p.run('frame')
    dummy = p.rc(32)
    p.wq(dummy + 16, MASK)
    p.wq(p.scene + 96, dummy)
    p.wq(p.scene + 104, 0)
    p.visits.clear()
    p.advance()
    assert p.visits.count(0x4e2a30) == 1 and p.rq(dummy + 16) == MASK


def checked_rows(data):
    drawers = []

    def factory():
        drawers.append(CheckedDrawer())
        return drawers[-1]

    results = list(rows(data, factory))
    for d in drawers:
        assert d.counts['rng'] == d.draws
        assert d.counts['redraw'] == d.redraw
    counts = {key: sum(d.counts[key] for d in drawers) for key in drawers[0].counts}
    assert counts == dict(rng=3296, step=47, stale=2, redraw=28), counts
    print('cached guards and random handles', counts)
    check_cache_gate()
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    parser.add_argument('--particle-bytes', type=Path)
    args = parser.parse_args()
    data = bytearray()
    results = checked_rows(data)
    jsonl(OUT, results, args.write)
    if args.particle_bytes:
        args.particle_bytes.write_bytes(data)
    print(f'{len(data)} bytes, {sum(r["built"] for r in results)} constructions, '
          f'{sum(r["stepped"] for r in results)} steps')
