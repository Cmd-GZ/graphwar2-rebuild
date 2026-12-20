#!/usr/bin/env python3
"""Run GraphwarPlane::draw without a current client, after a real init and
update_function. Track the order and arguments of Godot transforms, deletion
requests and the line-table clear. The outer weak pointer and engine calls
use the same stubs as plane_oracle and plane_init_oracle.
"""
import struct
from unicorn.x86_const import (
    UC_X86_REG_RDI as DI, UC_X86_REG_RDX as DX, UC_X86_REG_RSI as SI,
    UC_X86_REG_XMM0 as X0,
)

from linux_oracle import ROOT, fixture_mode, jsonl
from plane_init_oracle import Init
from plane_oracle import PlaneOracle, X1, f32


class Lines(Init):
    line = 23

    def create_line(self):
        self.line += 1
        self.uc.reg_write(DX, self.line + 100)
        return self.line


class Disconnect(PlaneOracle):
    def __init__(self):
        super().__init__()
        self.init = Lines(self)
        self.scene = self.init.scene
        self.init.run(0)
        self.hook(self.rq(0x9bc018), self.canvas)
        self.hook(self.rq(0x9bc028), lambda uc: self.actions.append(['frame']))
        self.hook(self.rq(0x9bbfc0), lambda uc: self.actions.append(['circle']))
        self.hook(self.rq(0x9bb230), lambda uc: self.action('position', uc, 2))
        self.hook(self.rq(0x9bbfa0), lambda uc: self.action('width', uc, 1))
        self.hook(self.rq(0x9bb238), lambda uc: self.action('scale', uc, 2))
        self.hook(self.rq(0x9bbfa8), lambda uc: self.action('joint', uc, value=uc.reg_read(SI)))
        self.hook(self.rq(0x9bad70), lambda uc: self.action('queue_free', uc))
        self.trace(0x4971e0, self.clearing)
        self.wq(self.owner + 0x1f8, 0)

    def size(self):
        return self.rq(self.scene + 0x98)

    def floats(self, n):
        return [self.uc.reg_read(X0 + i) & 0xffffffff for i in range(n)]

    def canvas(self, uc):
        self.actions.append(['canvas', *self.floats(5)])

    def action(self, kind, uc, count=0, value=None):
        args = self.floats(count) if value is None else [value]
        self.actions.append([kind, self.rq(uc.reg_read(DI)), *args])

    def clearing(self, uc, _):
        assert uc.reg_read(DI) == self.scene + 0x80
        self.actions.append(['clear', self.size()])

    def frame_without_client(self):
        self.actions = []
        size = self.size()
        self.invoke(0x4b5df0, self.scene)
        assert self.rq(self.owner + 16) == 0
        return dict(before=size, calls=self.actions, after=self.size())

    def rows(self):
        yield self.frame_without_client()
        yield self.frame_without_client()
        point = self.alloc(16)
        self.wr(point, struct.pack('<2d', 4., 2.))
        for sid, count in [(211, 0), (212, 1)]:
            self.invoke(0x498c70, self.scene + 0x80, sid, point, 1, count, 0xff00ff)
        yield self.frame_without_client()
        yield self.frame_without_client()


class Resize(Disconnect):
    """Return different sizes to canvas and existing curve in the same draw."""
    def get_size(self, uc):
        assert self.rq(self.owner + 16) == (1 << 64) - 1
        x, y = self.sizes_to_return.pop(0)
        uc.reg_write(X0, f32(x))
        uc.reg_write(X1, f32(y))

    def transforms(self, first, second):
        self.sizes_to_return = [first, second]
        calls = self.frame_without_client()['calls']
        assert not self.sizes_to_return
        assert [r[0] for r in calls] == [
            'canvas', 'position', 'width', 'scale', 'joint', 'queue_free', 'clear']
        return dict(sizes=[[f32(x), f32(y)] for x, y in (first, second)],
                    canvas=calls[0][1:], curve=calls[1][2:] + calls[3][2:])


def main():
    write = fixture_mode(__doc__)
    rows = list(Disconnect().rows())
    jsonl(ROOT / 'fixtures/plane_disconnect_truth.jsonl', rows, write)
    sizes = [(750., 600.), (300., 90.), (0., 300.), (-0., 1.), (1., 0.),
             (712.25, 500.25), (-50., -30.), (1131., 128.)]
    rows = [Resize().transforms(a, b) for a, b in zip(sizes, sizes[1:] + sizes[:1])]
    jsonl(ROOT / 'fixtures/plane_transform_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
