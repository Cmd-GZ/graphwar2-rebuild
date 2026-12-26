#!/usr/bin/env python3
"""Run Linux ObstacleDrawer::update across sprite creation and reuse.

The registered obstacle manager and its locks are real. Mock the Godot
method cache, Gd wrappers, engine methods and the packed array boundary.
"""
import struct
from obstacle_drawer_oracle import Oracle, DI, SI, DX, CX, R8, R9
from linux_oracle import _require, ROOT, fixture_mode, jsonl


class Lifetime(Oracle):
    def __init__(self):
        super().__init__()
        self.api = self.rq(0x9ba6b0)
        self.wr(self.api + 0x14f0, b'\1')
        self.wq(self.drawer + 64, 400)
        self.wq(self.drawer + 72, 401)
        for addr in (0x405d20, 0x405b10, self.rq(0x9ba8b8), self.rq(0x9ba6a8), 0x45cf10):
            self.hook(addr, lambda _: 0)
        self.bind = self.alloc(16)
        self.wq(self.bind, 500)
        self.hook(0x43da20, self.method)
        self.hook(0x45ccd0, self.pass_image)
        self.image_id = 400
        self.hook(0x40a970, self.texture)
        self.hook(0x420940, self.sprite)
        self.hook(0x40b540, self.apply)
        self.hook(0x40b060, self.apply)
        self.hook(0x45b880, lambda uc: self.wr(uc.reg_read(DI), self.rd(uc.reg_read(SI), 16)))
        self.hook(self.rq(0x9bb260), self.child)
        self.hook(self.rq(0x9bb230), lambda uc: self.transform_call(uc, 'position'))
        self.hook(self.rq(0x9bb238), lambda uc: self.transform_call(uc, 'scale'))
        for slot in (0x9bb1a0, 0x9bb250):
            self.hook(self.rq(slot), lambda uc: self.rq(uc.reg_read(DI)))

    def pass_image(self, uc):
        self.row['uploaded'] = self.rq(uc.reg_read(SI))

    def method(self, uc):
        self.wr(uc.reg_read(DI), struct.pack('<2Q', 0, self.bind + 8))

    def texture(self, uc):
        self.calls.append(self.rd(uc.reg_read(R8), uc.reg_read(R9)).decode())
        self.wr(uc.reg_read(DI), struct.pack('<3Q', 1, 101, 102))

    def sprite(self, uc):
        self.calls.append('sprite')
        uc.reg_write(DX, 202)
        return 201

    def child(self, uc):
        _require(self.rq(self.manager + 16) == 1 and self.rq(self.drawer + 24) == 1)
        self.calls.append('add_child')
        self.row['parent'] = self.rq(uc.reg_read(DI))
        self.row['child'] = self.rq(uc.reg_read(SI))

    def apply(self, uc):
        _require(self.rq(self.manager + 16) == 1)
        _require(self.u32(self.arc + 16) == int(not self.row['initial']))
        self.calls.append(self.rd(uc.reg_read(CX), uc.reg_read(R8)).decode())

    def image(self, uc):
        _require(self.lookups == [self.size_reads] and self.rq(self.manager + 16) == 1)
        _require(self.u32(self.arc + 16) == int(not self.row['initial']))
        self.calls.append('create_from_data')
        self.image_id += 2
        self.wr(uc.reg_read(DI), struct.pack('<3Q', 1, self.image_id, self.image_id + 1))

    def transform_call(self, uc, name):
        self.calls.append(name)
        super().transform(uc)

    def full(self, initial, flip):
        self.calls = []
        self.initial, self.indices, self.transform_calls = bytearray(), [], []
        self.row = dict(initial=initial, flip=flip, calls=self.calls, transform=self.transform_calls)
        self.dims, self.size_reads = (500., 300.), 0
        self.wr(self.rect, struct.pack('<4i', 2, 0, 4, 0))
        # Short initial mask, then an in-bounds three-byte partial update.
        self.wq(self.arc + 40, 256)
        self.invoke(0x3ee190, self.drawer, 10, 11, self.client, self.rect, int(flip))
        _require(self.rq(self.arc + 16) == self.rq(self.manager + 16) == 0)
        self.row['sizes'] = self.size_reads
        self.row['texture'] = self.rq(self.drawer + 8)
        self.row['sprite'] = self.rq(self.drawer + 32)
        self.row['image'] = self.rq(self.drawer + 64)
        return self.row


def main():
    write = fixture_mode(__doc__)
    rows = []
    for flip in (False, True):
        e = Lifetime()
        rows.extend(e.full(i == 0, f) for i, f in enumerate((flip, not flip, flip)))
    jsonl(ROOT / 'fixtures/obstacle_lifetime_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
