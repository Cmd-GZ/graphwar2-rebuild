#!/usr/bin/env python3
"""Exercise the original Linux EntityDrawer::draw with a real 22-module client.

Supply an explicit fractional tick and intercept the Godot calls. Position,
turn, life and pending-fire queries, in-draw timer writes and arc parameters
are obtained from the ELF. Inputs are synthetic or read-only replay events.
"""
import struct

from unicorn.x86_const import UC_X86_REG_XMM0 as X0

from draw_util_oracle import DrawOracle
from game_client_oracle import Client, DI, SI, DX
from level_generator_oracle import Oracle as Generator
from linux_oracle import ROOT, fixture_mode, jsonl
from plane_oracle import PlaneOracle
from server_connection_oracle import frame, receive_as_client


class Ring(Client):
    def __init__(self):
        super().__init__(77, None, False, trace_queue=False)
        self.gsm = self.registry[6][3] + 24
        self.scene = self.alloc(0x180)
        self.owner = self.rc(0x300)
        self.wr(self.owner + 0x1f8, self.rd(self.client, 72))
        self.root = self.alloc(0x1700)
        self.wq(self.root + 0x1668, self.owner)
        self.guard = self.alloc(0x50)
        self.wr(self.scene + 24, self.rd(0x953228, 32))
        self.wr(self.scene + 56, struct.pack('<2Q', 12345, 67890))
        self.bound = True
        self.arcs, self.arrows, self.visits = [], [], []
        for addr in (0x4066c0, 0x47fb90, self.rq(0x9ba680), self.rq(0x9ba6a8), self.rq(0x9bc018)):
            self.hook(addr, lambda _: 0)
        api = self.rq(0x9ba6b0)
        self.wr(api + 0x14f0, b'\x01')
        self.wq(api + 0xb10, 0x4066c0)
        for addr, op in [(0x4b1800, 'plane_base'), (0x447e20, 'tree'), (0x3ab590, 'node'),
                         (0x4095a0, 'root_node'), (self.rq(0x9bb7c0), 'release'),
                         (self.rq(0x9bb000), 'get_size')]:
            self.hook(addr, lambda uc, f=getattr(PlaneOracle, op): f(self, uc))
        self.hook(0x519530, self.fraction)
        self.hook(self.rq(0x9bc020), self.arc)
        # Run the complete 0x4b9a70 helper. Only calls into libm and Godot
        # leave the ELF; read each packed-array push argument and its order.
        self.trace(0x4b9a70, self.arrow)
        self.imports.pop(self.rq(0x9bbed0))
        self.hook(self.rq(0x9bbed0), lambda uc: Generator.sincos(self, uc))
        for slot in (0x9bc098, 0x9bc0a8, 0x9bb200, 0x9bb208, 0x9bb1f0, 0x9bb1f8, 0x9ba720):
            self.hook(self.rq(slot), lambda _: 0)
        self.points, self.colors, self.order = [], [], []
        self.hook(self.rq(0x9bc0a0), lambda uc: self.points.append(self.pushed(uc, 2)))
        self.hook(self.rq(0x9bc0b0), lambda uc: self.colors.append(self.pushed(uc, 4)))
        self.hook(0x3a01a0, self.polygon)
        for addr in (0x4780c0, 0x441c90, 0x486150, 0x46be70, 0x462b50, 0x454950):
            self.trace(addr, lambda uc, pc: self.visits.append(pc))

    def fraction(self, uc):
        assert uc.reg_read(DI) == self.tick
        self.xmm_set(0, self.value)

    def arc(self, uc):
        assert uc.reg_read(SI) == 10
        self.order.append('a')
        rgba = struct.unpack('<4I', self.rd(uc.reg_read(DX), 16))
        self.arcs.append([*(uc.reg_read(X0+i) & 0xffffffff for i in range(6)), *rgba])

    def arrow(self, uc, _):
        raw = [uc.reg_read(X0+i) & ((1 << 64)-1) for i in range(4)]
        self.arrows.append(dict(args=raw))
        self.points.clear()
        self.colors.clear()

    def pushed(self, uc, n):
        p = uc.reg_read(SI)
        assert not self.u32(p)
        return list(struct.unpack('<' + 'I' * n, self.rd(p+4, 4*n)))

    def polygon(self, uc):
        assert self.rd(uc.reg_read(DX), 12) == b'draw_polygon'
        assert len(self.points) == len(self.colors) == 3
        assert self.colors[0] == self.colors[1] == self.colors[2]
        self.order.append('p')
        self.arrows[-1].update(points=list(self.points), rgba=self.colors[0])

    def players(self, local, bots):
        p = self.alloc(4*len(local)) if local else 4
        if local:
            self.wr(p, struct.pack('<' + 'I'*len(local), *local))
        self.wr(self.local, struct.pack('<3Q', len(local), p, len(local)))
        self.bots = next(t[3] for t in self.registry if t[1] == 0x469e50)
        DrawOracle.bot_keys(self, bots)

    def feed(self, events):
        return receive_as_client(self, b''.join(frame(name, **data) for name, data in events))

    def render(self, tick):
        self.arcs.clear()
        self.order.clear()
        self.arrows.clear()
        self.value = tick
        self.invoke(0x4b2890, self.scene, max_steps=2000000)
        p, n = struct.unpack('<2Q', self.rd(self.gsm + 80, 16))
        pending = [self.u32(p + 4*i) for i in range(n)]
        table = sorted([self.u32(p), struct.unpack('<d', self.rd(p+8, 8))[0]]
                       for p in self.buckets(self.scene + 24, 16))
        return dict(tick=tick, pending=pending, timers=table, arcs=list(self.arcs),
                    arrows=list(self.arrows), order="".join(self.order))


def initial(mode='SimultaneousTurns'):
    yield 'GameStateInfo', dict(game_state='Setup')
    yield 'TurnModeInfo', dict(turn_mode=mode)
    for i, player in enumerate((7, 11)):
        sid = player + 100
        yield 'SoldierInfo', dict(soldier_id=sid, player_id=player)
        yield 'TeamInfo', dict(entity_id=sid, team=f'Team{i+1}')
        yield 'PosInfo', dict(entity_id=sid, pos_x=1.5 if i else -6.125,
                              pos_y=2. if i else 12.25, radius=.5 if i else .5716666)
        if not i:
            yield 'ColorInfo', dict(entity_id=player, color=dict(r=7, g=121, b=238))
            yield 'ColorInfo', dict(entity_id=sid, color=dict(r=231, g=31, b=13))
        yield 'LifeInfo', dict(entity_id=sid, alive=True)
        yield 'TurnInfo', dict(player_id=player, soldier_id=sid)
    yield 'GameStateInfo', dict(game_state='WaitingForFunctions')

def frames(mode):
    yield 100., list(initial(mode))
    yield 160., []
    yield 170.5, [('FunctionFire', dict(soldier_id=111))]
    for t in (201.5, 202.5, 203.5):
        yield t, []
    yield 250., [('FunctionFire', dict(soldier_id=107))]
    yield 310., [('FunctionFire', dict(soldier_id=107))]
    yield 315., [('GameStateInfo', dict(game_state='CalculatingResults')),
                 ('GameStateInfo', dict(game_state='SynchronizingResults'))]
    yield 320., [('FunctionPoints', dict(owner_id=111, start_x=1.5, start_y=2., end_x=2.))]
    yield 360., [('LifeInfo', dict(entity_id=111, alive=False))]
    yield 365., [('LifeInfo', dict(entity_id=111, alive=True)),
                 ('TurnInfo', dict(player_id=7, soldier_id=107)),
                 ('GameStateInfo', dict(game_state='WaitingForFunctions'))]
    yield 6006131., []
    yield 6010015.5, [('FunctionFire', dict(soldier_id=107))]
    yield 6010047.5, []


def rows():
    for mode in ('SimultaneousTurns', 'SequentialTurns'):
        r = Ring()
        for i, (tick, events) in enumerate(frames(mode)):
            if events:
                r.feed(events)
            local, bots = ([7, 11], [11]) if i < 11 else ([7], [])
            if i == 1:
                local, bots = [], []
            r.players(local, bots)
            out = r.render(tick)
            assert all('points' in poly for poly in out['arrows'])
            yield dict(mode=mode, step=i, local=local, bots=bots,
                       events=[{name: data} for name, data in events], **out)
        assert 0x462b50 in r.visits and r.visits.count(0x462b50) == 30


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/entity_ring_truth.jsonl', list(rows()), write)
