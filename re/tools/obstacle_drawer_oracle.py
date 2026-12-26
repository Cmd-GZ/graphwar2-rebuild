#!/usr/bin/env python3
"""Run 0x3ee190 to its Image::create_from_data boundary.

The original ELF reads a real registered obstacle manager. The first pass
uses a short mask spanning all 256 byte values. Later passes use complete
600000-byte masks, and the synthetic PackedByteArray records the original
index sequence, data and transform parameters. No frame data is saved.
"""
import struct

from linux_oracle import _require, LinuxOracle, ROOT, fixture_mode, jsonl
from plane_oracle import DI, SI, DX, CX, R8, R9, SP, X0, X1, f32


class ImageReady(Exception):
    pass


class Oracle(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.init_event_bus()
        self.client = self.alloc(0x80)
        self.container = self.module_container()
        self.wq(self.client + 0x40, self.container)
        self.manager = self.invoke(0x3f2360, self.handler, self.queue, self.container)
        self.add_module(self.container, 0x46a3f0, self.manager)
        self.arc = self.rq(self.manager + 48)
        self.cells = self.rq(self.arc + 32)
        self.drawer = self.alloc(0x50)
        self.rect = self.alloc(16)
        self.pixels = self.alloc(1_200_000)
        self.wr(self.cells, (bytes(range(256)) * 2344)[:600000])
        for addr in (0x4066c0, 0x405bc0, self.rq(0x9bb220), self.rq(0x9ba920)):
            self.hook(addr, lambda _: 0)
        self.hook(self.rq(0x9bb000), self.get_size)
        self.hook(self.rq(0x9bb230), self.transform)
        self.hook(self.rq(0x9bb238), self.transform)
        self.hook(self.rq(0x9bb248), self.append)
        self.hook(self.rq(0x9ba818), lambda uc: uc.reg_read(DI))
        self.hook(self.rq(0x9bb268), self.index)
        self.hook(self.rq(0x9bb240), self.image)
        self.lookups = []
        self.trace(0x3ee190, lambda uc, _: self.lookups.clear())
        self.trace(0x46bd00, lambda uc, _: self.lookups.append(self.size_reads))

    def get_size(self, uc):
        _require(self.rq(self.manager + 16) == 0 and not self.lookups)
        self.size_reads += 1
        uc.reg_write(X0, f32(self.dims[0]))
        uc.reg_write(X1, f32(self.dims[1]))

    def transform(self, uc):
        self.transform_calls.append([uc.reg_read(X0) & 0xffffffff,
                                     uc.reg_read(X1) & 0xffffffff])

    def append(self, uc):
        _require(self.rq(self.manager + 16) == 1 and self.u32(self.arc + 16) == 0)
        _require(uc.reg_read(DI) == self.drawer + 48)
        tag, value = self.rd(uc.reg_read(SI), 2)
        _require(tag == 0)
        self.initial.append(value)

    def index(self, uc):
        _require(uc.reg_read(DI) == self.drawer + 48)
        i = uc.reg_read(SI)
        _require(i < 1_200_000 and self.u32(self.arc + 16) == 1)
        self.indices.append(i)
        return self.pixels + i

    def image(self, uc):
        _require(self.lookups == [self.size_reads])
        _require(self.rq(self.manager + 16) == 1)
        _require(self.u32(self.arc + 16) == int(bool(self.rq(self.drawer))))
        _require([uc.reg_read(reg) for reg in (SI, DX, CX, R8, R9)] == [
            1000, 600, 0, 1, self.drawer + 48])
        self.site = self.rq(uc.reg_read(SP)) - 6
        raise ImageReady()

    def run(self, name, rect, dims, flip, init=False, sprite=True):
        self.initial, self.indices, self.transform_calls = bytearray(), [], []
        self.dims, self.size_reads = dims, 0
        self.wr(self.rect, struct.pack('<4i', *rect))
        self.wq(self.drawer, int(not init))
        self.wq(self.drawer + 24, int(not init and sprite))
        if init:
            self.wq(self.arc + 40, 256)
        try:
            self.invoke(0x3ee190, self.drawer, 1, 2, self.client, self.rect, int(flip))
        except ImageReady:
            pass
        else:
            raise AssertionError('missing Image::create_from_data')
        row = dict(case=name, rect=rect, dims=dims, flip=flip, sprite=sprite,
                   site=hex(self.site), sizes=self.size_reads, transform=self.transform_calls)
        if init:
            _require(self.site == 0x3ee845 and len(self.initial) == 512)
            row['initial'] = self.initial.hex()
        else:
            _require(self.site == 0x3ee3ca)
            row['writes'] = [[i, self.rd(self.pixels + i, 1)[0]] for i in self.indices]
        return row


def check_missing_image():
    class FailedImage(Oracle):
        def image(self, uc):
            self.wq(uc.reg_read(DI), 0)

        def unwrap(self, uc):
            loc = uc.reg_read(DI)
            _require(self.rd(self.rq(loc), self.rq(loc + 8)) == b'src/obstacle_drawer.rs')
            raise ValueError(*struct.unpack('<II', self.rd(loc + 16, 8)))

    for init, where in [(True, (62, 133)), (False, (128, 136))]:
        o = FailedImage()
        o.hook(o.rq(0x9ba870), o.unwrap)
        try:
            o.run('missing', [0, 0, 2, 2], [300., 90.], False, init=init)
        except ValueError as error:
            _require(error.args == where, (init, error))
        else:
            raise AssertionError(('missing image', init))


def cases():
    yield 'first', [3, 4, 5, 6], [500., 300.], False, True
    for flip in [False, True]:
        for name, rect in [('middle', [10, 5, 13, 9]), ('point', [500, 300, 500, 300]),
                           ('negative', [-3, -4, 1, 2]), ('max', [998, 598, 1002, 605]),
                           ('outside', [1010, -5, 1015, 6]), ('x-back', [11, 5, 10, 8]),
                           ('y-back', [1, 2, 2, 1])]:
            yield name, rect, [712.25, 427.75], flip
    yield 'no-sprite', [3, 5, 6, 7], [0., 0.], False, False, False


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    check_missing_image()
    rows = [Oracle().run(*case) for case in cases()]
    jsonl(ROOT / 'fixtures/obstacle_drawer_truth.jsonl', rows, write)
