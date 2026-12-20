#!/usr/bin/env python3
"""Trace the Linux 2.0.60 board with a connected client through one shot.

The original client decodes a horizontal function and stores the 214 points.
Replace the clock fraction and Godot calls. Keep the manager lookups, borrow
guards, active set, line creation, updates, removal and axis assignment live.
"""
import argparse
import struct

from client_function_oracle import Functions, SID, active, frame, info, points, team, DI, SI
from function_drawer_oracle import Drawer
from plane_disconnect_oracle import Lines
from plane_oracle import PlaneOracle, X0, X1, f32

# Container insertion, container lookup and short name in draw order.
MODULES = [
    (0x469db0, 0x46bb90, 'functions'),
    (0x46a170, 0x46a770, 'soldiers'),
    (0x469590, 0x46b5d0, 'colors'),
    (0x469810, 0x46aa50, 'clock'),
    (0x469a90, 0x46abc0, 'mode'),
]
METHODS = {
    0x4be6e0: 'overview', 0x456df0: 'visible', 0x498b70: 'remove',
    0x498c70: 'update', 0x4992b0: 'fade', 0x4993c0: 'comets',
}
WRITE = (1 << 64) - 1


class Shot(Functions):
    floats = Drawer.floats
    point = Drawer.point
    append = Drawer.append

    def __init__(self):
        super().__init__(None)
        self.run('horizontal', [frame('GameStateInfo', game_state='Setup'),
                               frame('SoldierInfo', soldier_id=SID, player_id=20),
                               team(1), info('0'), points(), active(100)], [])
        assert self.stores == [[SID, 214]]
        addresses = {add: rc for _, add, _, rc in self.registry}
        self.managers = [addresses[add] for add, _, _ in MODULES]
        self.owner = self.rc(0x300)
        self.wr(self.owner + 0x1f8, self.rd(self.client, 72))
        self.root = self.alloc(0x1700)
        self.wq(self.root + 0x1668, self.owner)
        self.bound = True
        self.guard, self.axis = self.alloc(0x40), self.alloc(0x40)
        for addr in [0x47fb90, self.rq(0x9ba680), self.rq(0x9ba6a8)]:
            self.hook(addr, lambda _: 0)
        api = self.rq(0x9ba6b0)
        self.wr(api + 0x14f0, b'\x01')
        self.wq(api + 0xb10, 0x4066c0)
        for pc, method in [(0x4b1490, PlaneOracle.plane_base), (0x44ac60, PlaneOracle.to_gd),
                           (0x447e20, PlaneOracle.tree), (0x3ab590, PlaneOracle.node),
                           (0x4095a0, PlaneOracle.root_node), (self.rq(0x9bb7c0), PlaneOracle.release),
                           (self.rq(0x9ba7e8), PlaneOracle.release)]:
            self.hook(pc, lambda uc, f=method: f(self, uc))
        init = Lines(self)
        self.scene = init.scene
        init.run(0)
        self.hook(0x40a1f0, self.axis_borrow)
        self.hook(0x519530, lambda _: self.xmm_set(0, self.ftick))
        self.lines = {24: []}
        for slot, label in [(0x9bc018, 'canvas'), (0x9bc028, 'border'),
                            (0x9bb230, 'position'), (0x9bbfa0, 'width'),
                            (0x9bb238, 'scale'), (0x9bbfa8, 'joint'),
                            (0x9bad70, 'free'), (0x9bbfc0, 'head')]:
            self.hook(self.rq(slot), lambda uc, label=label: self.record(label))
        for slot, method in [(0x9bb000, self.get_size), (0x9bb260, self.add_line),
                             (0x9bbf98, self.append), (0x9bbfb0, self.line_length),
                             (0x9bbfb8, self.point)]:
            self.hook(self.rq(slot), method)
        for pc, label in list(METHODS.items()) + [(pc, name) for _, pc, name in MODULES]:
            assert pc not in self.hook_funcs
            self.trace(pc, lambda uc, pc, label=label: self.record(label))

    def record(self, label):
        assert self.rq(self.owner + 16) == WRITE
        borrowed = [self.rq(rc + 16) for rc in self.managers]
        names = [name for _, _, name in MODULES]
        if label in names[:-1]:
            n = names.index(label)
        elif label in ('visible', 'update', 'create', 'fade', 'remove', 'free', 'comets', 'head'):
            n = 4
        else:
            n = 0
        assert borrowed == [1] * n + [0] * (5 - n), (label, borrowed)
        assert self.u32(self.functions + 16) == int(label in ('update', 'create', 'fade')), label
        self.actions.append(label)

    def axis_borrow(self, uc):
        self.record('axis')
        assert uc.reg_read(SI) == self.scene + 0xc8
        self.wr(uc.reg_read(DI), struct.pack('<3Q', self.guard, self.axis, 0))

    def get_size(self, uc):
        self.record('size')
        uc.reg_write(X0, f32(750.0))
        uc.reg_write(X1, f32(450.0))

    def add_line(self, uc):
        self.record('create')
        self.lines[self.rq(uc.reg_read(SI))] = []

    def line_length(self, uc):
        return len(self.lines[self.rq(uc.reg_read(DI))])

    def draw_frame(self, tick, mode, added, *, create=False, remove=False):
        self.ftick = tick + .25
        self.wr(self.tick + 64, struct.pack('<I', tick))
        self.wr(self.managers[-1] + 0x31, bytes([mode]))
        self.wr(self.axis + 24, b'\xff')
        self.actions = []
        self.row = {'indices': [], 'added': []}
        self.invoke(0x4b5df0, self.scene)
        expected = ['size', 'overview', 'canvas', 'size', 'overview']
        if not create:
            expected.extend(['position', 'width', 'scale', 'joint'])
        expected += ['border', 'functions', 'soldiers', 'colors', 'clock', 'visible']
        if remove:
            expected += ['remove', 'free', 'comets']
        else:
            expected += ['update'] + ['create'] * int(create) + ['fade', 'comets'] + ['head'] * 5
        expected += ['mode', 'axis']
        assert self.actions == expected, (tick, self.actions, expected)
        assert len(self.row['added']) == added
        assert self.rd(self.axis + 24, 1) == bytes([mode])
        assert self.rq(self.owner + 16) == 0 and all(self.rq(rc + 16) == 0 for rc in self.managers)


def check_shot():
    shot = Shot()
    shot.draw_frame(100, 3, 0, remove=True)  # initial line
    shot.draw_frame(101, 0, 37, create=True)
    shot.draw_frame(102, 1, 30)
    shot.draw_frame(108, 2, 147)  # fully revealed, still visible
    shot.draw_frame(168, 3, 0, remove=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.parse_args()
    check_shot()
    print('GraphwarPlane::draw: 5 connected frames, 214 points, 4 axis modes')
