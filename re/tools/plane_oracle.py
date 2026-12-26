#!/usr/bin/env python3
"""Execute the Linux plane callbacks, resize and per-frame queue.

The Godot side provides inert node handles, a fixed size and a mutable
plane borrow. We observe, rather than synthesize, subscriptions, rectangle
storage and calls from the frame loop into ObstacleDrawer::update.
"""
import struct

from unicorn.x86_const import (UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI,
                               UC_X86_REG_RDX as DX, UC_X86_REG_RCX as CX,
                               UC_X86_REG_R8 as R8, UC_X86_REG_R9 as R9,
                               UC_X86_REG_RSP as SP, UC_X86_REG_XMM0 as X0,
                               UC_X86_REG_XMM1 as X1)
from draw_util_oracle import DrawOracle
from linux_oracle import _require, ROOT, fixture_mode, jsonl

HIGH_BIT = 1 << 63


def bits(value):
    return struct.unpack('<Q', struct.pack('<d', value))[0]


def f32(value):
    return struct.unpack('<I', struct.pack('<f', value))[0]


class BadEvent(Exception):
    pass


class PlaneOracle(DrawOracle):
    def __init__(self):
        super().__init__()
        self.scene = self.alloc(0x200)
        self.wr(self.scene + 80, struct.pack('<3Q', 0, 4, 0))
        self.owner = self.rc(0x300)
        # GraphwarBackend starts at Rc+24. Subscription map at +0x1d8,
        # optional client at +0x1e0. Its event handler occupies +8..+0x40.
        self.subscriptions = self.rc(48)
        self.wr(self.subscriptions + 24, self.rd(0x953228, 32))
        self.wr(self.subscriptions + 56, struct.pack('<QQ', 125, 258))
        self.wq(self.owner + 0x1f0, self.subscriptions)
        self.wr(self.owner + 0x200, self.rd(self.handler, 56))
        self.handler = self.owner + 0x200
        self.root = self.alloc(0x1700)
        self.wq(self.root + 0x1668, self.owner)
        self.guard = self.alloc(0x40)
        self.calls, self.draws, self.child_sizes = [], [], []
        self.bound = True
        self.redraw = 0
        self.hook(0x4b1490, self.plane_base)
        self.hook(0x44ac60, self.to_gd)
        for addr in [0x4066c0, 0x406f60, 0x406d20, 0x407030, 0x406520, 0x47fb90,
                     self.rq(0x9ba680), self.rq(0x9ba6a8)]:
            self.hook(addr, lambda _: 0)
        api = self.rq(0x9ba6b0)
        self.wr(api + 0x14f0, b'\x01')
        self.wq(api + 0xb10, 0x4066c0)
        self.hook(0x4362f0, self.callable)
        self.hook(0x3a0fb0, self.connect)
        self.hook(self.rq(0x9baa60), self.queue_redraw)
        self.hook(self.rq(0x9bb000), self.get_size)
        self.hook(self.rq(0x9bc0c8), self.set_size)
        self.hook(0x447e20, self.tree)
        self.hook(0x3ab590, self.node)
        self.hook(0x4095a0, self.root_node)
        self.hook(0x409c50, self.plane_node)
        self.hook(0x44b7f0, self.cast)
        for slot in (0x9bb7c0, 0x9ba7e8):
            self.hook(self.rq(slot), self.release)
        self.hook(0x3ee190, self.draw)
        self.hook(self.rq(0x9ba608), self.invalid)
        self.trace(0x514b40, self.sub)
        self.trace(0x4be3e0, self.event)
        self.trace(0x4b8010, self.clear)
        self.capture = False
        self.events = []
        self.obstacles = None

    def plane_base(self, uc):
        self.wr(uc.reg_read(DI), struct.pack('<5Q', 0, 0, 0, 1 if self.bound else 0,
                                              2 if self.bound else 0))

    def to_gd(self, uc):
        uc.reg_write(DX, 2)
        return 1

    def callable(self, uc):
        self.calls.append(self.rd(uc.reg_read(DX), uc.reg_read(CX)).decode())

    def connect(self, uc):
        self.calls.append(self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode())
        return 0

    def queue_redraw(self, uc):
        self.redraw += 1

    def get_size(self, uc):
        uc.reg_write(X0, f32(712.25))
        uc.reg_write(X1, f32(427.75))

    def set_size(self, uc):
        self.child_sizes.append([uc.reg_read(DI) - self.scene, uc.reg_read(X0) & 0xffffffff,
                           uc.reg_read(X1) & 0xffffffff])

    def tree(self, uc):
        self.wr(uc.reg_read(DI), struct.pack('<3Q', 0, 1, 2))

    def node(self, uc):
        _require(self.rd(uc.reg_read(CX), uc.reg_read(R8)) == b'GraphwarRootNode')
        self.wr(uc.reg_read(DI), struct.pack('<4Q', 1, 1, 2, 3))

    def root_node(self, uc):
        uc.reg_write(DX, self.root)
        return self.guard

    def cast(self, uc):
        self.wr(uc.reg_read(DI), struct.pack('<3Q', 1, 2, 3))

    def plane_node(self, uc):
        self.wr(uc.reg_read(DI), struct.pack('<3Q', self.guard, self.scene, 0))

    def release(self, uc):
        self.wq(uc.reg_read(DI), 3)

    def sub(self, uc, _):
        if self.capture:
            name = self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()
            self.calls.append([name, hex(self.rq(uc.reg_read(R8) + 32))])

    def event(self, uc, _):
        _require(uc.reg_read(DI) == self.scene)
        self.events.append(self.rq(uc.reg_read(SI)) ^ HIGH_BIT)

    def clear(self, uc, _):
        self.events.append(self.rq(uc.reg_read(SI)) ^ HIGH_BIT)

    def invalid(self, uc):
        _require(self.rd(uc.reg_read(DI), uc.reg_read(SI)) == b'explicit panic')
        loc = uc.reg_read(DX)
        _require(self.rd(self.rq(loc), self.rq(loc + 8)) == b'src/graphwar_plane.rs')
        raise BadEvent(self.u32(loc + 16), self.u32(loc + 20))

    def draw(self, uc):
        _require(uc.reg_read(DI) == self.scene and uc.reg_read(CX) == self.client)
        _require(self.rq(self.owner + 16) == 1)
        _require(bool(uc.reg_read(SI)) == bool(uc.reg_read(DX)) == self.bound)
        rect = struct.unpack('<4i', self.rd(uc.reg_read(R8), 16))
        self.draws.append([hex(self.rq(uc.reg_read(SP)) - 5), rect, uc.reg_read(R9)])

    def rects(self):
        n = self.rq(self.scene + 0x60)
        _require(n <= self.rq(self.scene + 0x50))
        p = self.rq(self.scene + 0x58)
        return [struct.unpack('<4i', self.rd(p + 16 * i, 16)) for i in range(n)]

    def frame(self, case, local, teams, bots, turn, mode, bound=True, client=True):
        self.setup(self.owner + 0x1f8, local, teams, bots, turn, mode)
        self.obstacles = self.invoke(0x3f2360, self.handler, self.queue, self.container) + 24
        self.add_module(self.container, 0x46a3f0, self.obstacles - 24)
        self.invoke(0x3d3630, self.handler)
        self.bound = bound
        self.capture = True
        subscriptions, overviews = [], []
        for pc in (0x44b7f0, 0x514b40):
            self.trace(pc, lambda uc, pc: subscriptions.append((pc, self.rq(self.owner + 16))))
        self.trace(0x4be6e0, lambda uc, _: overviews.append((uc.reg_read(DI), self.rq(self.owner + 16))))
        self.invoke(0x4b7a70, self.scene)
        _require(subscriptions == [(0x44b7f0, 0), (0x514b40, (1 << 64) - 1)] * 3)
        _require(self.rq(self.owner + 16) == 0)
        ready = self.rects()
        _require(self.calls == ['on_resized', 'resized',
                              ['add_obstacle_event', '0x4b8210'],
                              ['destroy_obstacle_event', '0x4b8210'],
                              ['clear_obstacles_event', '0x4b8010']])
        _require([v[0] for v in self.child_sizes] == [0xc8, 0xe0, 0xf8])
        if not client:
            self.wq(self.client, 0)
        frames = []
        for edits in ([], [], [['add', 5., 5., 1.5], ['destroy', -5., -5., 0.5]],
                      [['add', 1., 2., 2.25], ['clear'], ['add', -25., 14., 0.875]],
                      [['clear']], [['resize']], []):
            self.events.clear()
            for op, *args in edits:
                if op == 'clear':
                    self.invoke(0x3f19a0, self.obstacles)
                elif op == 'resize':
                    self.invoke(0x4bddb0, self.scene)
                else:
                    xy = self.alloc(16)
                    self.wr(xy, struct.pack('<2d', *args[:2]))
                    self.invoke({'add': 0x3f17a0, 'destroy': 0x3f1b30}[op], self.obstacles,
                                xy, xmm=[args[2]])
            self.invoke(0x3d3630, self.handler)
            before = self.rects()
            self.redraw, self.draws = 0, []
            self.lookups.clear()
            self.turn_lists.clear()
            overviews.clear()
            self.invoke(0x4b83f0, self.scene, xmm=[0.016])
            _require(overviews == ([(self.client if client else 0, 1)] if before else []))
            _require(self.rq(self.owner + 16) == 0)
            _require(self.redraw == 1 and not self.rects())
            if before and client:
                self.validate(turn, mode)
            else:
                _require(not self.lookups)
            frames.append(dict(edits=edits, tags=self.events.copy(), before=before,
                               redraw=self.redraw, lookups=len(self.lookups), draws=self.draws))
        return dict(case=case, local=local, teams=teams, bots=bots, turn=turn, mode=mode,
                    bound=bound, client=client, ready=ready, hooks=self.calls,
                    sizes=self.child_sizes, frames=frames)

    def event_cases(self):
        buf = self.alloc(72)
        rows = []
        for tag, x, y, r in samples():
            self.wr(buf, struct.pack('<Q3d', tag ^ HIGH_BIT, x, y, r))
            old = self.rects()
            row = dict(tag=tag, bits=list(map(bits, (x, y, r))))
            try:
                self.invoke(0x4be3e0, self.scene, buf)
                _require(len(self.rects()) == len(old) + 1 and self.rects()[:-1] == old)
                row['rect'] = self.rects()[-1]
            except BadEvent as ex:
                _require(ex.args == (174, 18) and self.rects() == old)
                row['panic'] = ex.args
            rows.append(row)
        return rows


def check_missing_root():
    """A failed signal connection is ignored. A missing root is required only on lookup."""
    class Missing(PlaneOracle):
        def node(self, uc):
            self.wq(uc.reg_read(DI), 0)

        def connect(self, uc):
            super().connect(uc)
            return 31

        def unwrap(self, uc):
            loc = uc.reg_read(DI)
            _require(self.rd(self.rq(loc), self.rq(loc + 8)) == b'src/graphwar_plane.rs')
            raise BadEvent(*struct.unpack('<II', self.rd(loc + 16, 8)))

    for pc, where in [(0x4b7a70, (218, 129)), (0x4b83f0, (254, 133)), (0x4b5df0, (274, 129))]:
        o = Missing()
        o.hook(o.rq(0x9ba870), o.unwrap)
        if pc == 0x4b83f0:
            o.invoke(pc, o.scene, xmm=[.016])
            _require(o.redraw == 1 and not o.rects())
            o.invoke(0x4bddb0, o.scene)
        try:
            o.invoke(pc, o.scene, xmm=[.016])
        except BadEvent as error:
            _require(error.args == where)
            if pc == 0x4b7a70:
                _require(o.calls == ['on_resized', 'resized'] and len(o.child_sizes) == 3)
        else:
            raise AssertionError((hex(pc), where))


def samples():
    for tag in [40, 41]:
        for x, y, r in [(5., 5., 1.5), (-5., -5., 0.5), (-25., 15., 2.25),
                        (25., -15., 0.875), (0., 0., 0.), (-0.0, 0.5, 1.),
                        (0.5, 1., 1.0000000000000002), (0.37, -0.88, -1.25),
                        (-25.05, -15.05, 0.01), (1e27, -1e29, 0.5), (2., 3., 1e28),
                        (2., 3., -1e28), (float('inf'), float('-inf'), float('nan')),
                        (float('nan'), float('nan'), 1.)]:
            yield tag, x, y, r
    for tag in (0, 29, 30, 39, 42, 62, HIGH_BIT | 40):
        yield tag, 0., 0., 0.5


def cases():
    teams = [(7, 0), (11, 1)]
    yield 'team1', [7], teams, [], [7], 0
    yield 'team2', [11], teams, [], [7], 0
    yield 'hotseat', [7, 11], teams, [], [11], 0
    yield 'both', [7, 11], teams, [], [7, 11], 1
    yield 'bot', [7, 11], teams, [11], [11], 0
    yield 'absent-node-handle', [11], teams, [], [11], 0, False
    yield 'absent-client', [], teams, [], [], 0, True, False


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    check_missing_root()
    events = PlaneOracle().event_cases()
    rows = [PlaneOracle().frame(*case) for case in cases()]
    jsonl(ROOT / 'fixtures/plane_event_truth.jsonl', events, write)
    jsonl(ROOT / 'fixtures/plane_frame_truth.jsonl', rows, write)
