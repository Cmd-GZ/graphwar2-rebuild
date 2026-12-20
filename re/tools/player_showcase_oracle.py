#!/usr/bin/env python3
"""Exercise PlayerShowcase on the Linux 2.0.60 ELF.

Keep the native profile, edit handler, save and texture searches. Supply Godot
handles and typed boundary results, including two different LineEdit handles.
"""
import argparse
import struct

from unicorn.x86_const import (
    UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX,
    UC_X86_REG_RCX as CX, UC_X86_REG_R8 as R8, UC_X86_REG_R9 as R9,
    UC_X86_REG_XMM0 as X0,
)

from linux_oracle import LinuxOracle
from player_config_oracle import DEFAULTS, METHODS, Oracle as Profile
from setup_rows_oracle import Rows

READY, PROCESS, DRAW = 0x4e6480, 0x4e68f0, 0x4e5400
NAME_READS = (0x4e5580, 0x4e5617, 0x4e56bb)
TEXTURE_READS = (0x4e5760, 0x4e5928, 0x4e5ad8)


class MissingNode(Exception):
    pass


class Showcase(Profile, LinuxOracle):
    def __init__(self, *, absent=None, connect_result=0):
        super().__init__()
        self.invoke('new')
        self.absent = absent
        self.connect_result = connect_result
        self.seen = []
        self.lookups = 0
        self.visible = True
        self.hook(0x3ab490, self.line_edit)
        self.hook(0x406840, lambda _: 0)  # LineEdit RTTI
        self.hook(0x3ed260, self.set_text)
        self.hook(0x4362f0, self.callable)
        self.hook(0x3a0fb0, self.connect)
        self.hook(self.rq(0x9ba6a8), lambda _: 0)
        self.wq(self.rq(0x9ba6b0) + 0xb10, 0x406840)  # inert Callable destructor
        self.hook(0x4dd990, lambda u: self.wr(u.reg_read(DI), bytes(24)))  # base_mut
        self.hook(0x47fb90, lambda _: 0)
        self.hook(self.rq(0x9bc168), lambda _: int(self.visible))
        self.hook(self.rq(0x9baa60), self.redraw)
        self.hook(self.rq(0x9ba870), self.missing)

    def run(self, entry):
        self.seen.clear()
        LinuxOracle.invoke(self, entry, self.fake_showcase)
        assert self.rq(self.rc_inner) == 2 and self.rq(self.rc_inner + 16) == 0
        return self.seen

    def missing(self, uc):
        loc = uc.reg_read(DI)
        assert self.rd(self.rq(loc), self.rq(loc + 8)) == b'src/player_showcase.rs'
        raise MissingNode(*struct.unpack('<II', self.rd(loc + 16, 8)))

    def get_root_node(self, uc):
        self.seen.append('root')
        if self.absent == 'root':
            self.wq(uc.reg_read(DI), 0)
        else:
            super().get_root_node(uc)

    def line_edit(self, uc):
        assert self.rd(uc.reg_read(CX), uc.reg_read(R8)) == b'PlayerNameLineEdit'
        assert self.rq(self.rc_inner + 16) == 0
        self.lookups += 1
        assert self.rq(self.rc_inner) == (3 if self.lookups == 1 else 2)
        self.seen.append(('lookup', self.lookups))
        self.wr(uc.reg_read(DI), struct.pack('<3Q', self.lookups != self.absent, self.lookups, 2))

    def set_text(self, uc):
        assert self.rq(self.rc_inner + 16) == 1
        self.seen.append(('text', self.rq(uc.reg_read(DI)), self.rd(uc.reg_read(SI), uc.reg_read(DX))))

    def callable(self, uc):
        self.seen.append(('handler', self.rd(uc.reg_read(DX), uc.reg_read(CX))))
        self.wq(uc.reg_read(DI), 0xeeee)

    def connect(self, uc):
        assert self.rq(self.rc_inner + 16) == 0 and self.rq(uc.reg_read(CX)) == 0xeeee
        self.seen.append(('signal', self.rq(uc.reg_read(DI)), self.rd(uc.reg_read(SI), uc.reg_read(DX))))
        return self.connect_result

    def last_counter(self):
        return int.from_bytes(self.rd(self.fake_showcase + 24, 4), 'little')

    def redraw(self, uc):
        self.seen.append(('redraw', self.last_counter(), self.state()['counter']))


class Preview(Showcase):
    def __init__(self, mask):
        super().__init__()
        self.loader = self.alloc(0x2a0)
        self.wr(self.loader, bytes(0x2a0))
        self.wq(self.loader, 2)
        self.wq(self.loader + 8, 1)
        self.wq(self.fake_root + 0x16a0, self.loader)
        self.tnames = {}
        for i, name in enumerate(DEFAULTS):
            Rows.texture_table(self, 0x150 + i * 0x30, [name] if mask & (1 << i) else [])
        self.hook(0x41ce80, self.clone)
        self.hook(self.rq(0x9bb000), self.size)
        self.hook(self.rq(0x9bc248), self.paint)
        for pc in NAME_READS + TEXTURE_READS:
            self.trace(pc, self.read)

    def read(self, uc, pc):
        assert self.rq(self.rc_inner + 16) == int(pc in NAME_READS)
        assert self.rq(self.loader + 16) == int(pc in TEXTURE_READS)
        self.seen.append(pc)

    def clone(self, uc):
        handle = self.rq(uc.reg_read(DI))
        self.seen.append(('clone', self.tnames[handle]))
        uc.reg_write(DX, 2)
        return handle

    def size(self, uc):
        assert self.rq(self.loader + 16) == self.rq(self.rc_inner + 16) == 0
        self.seen.append('size')
        uc.reg_write(X0, 0x43800000)
        uc.reg_write(X0 + 1, 0x43000000)

    def paint(self, uc):
        texture = self.rq(self.rq(uc.reg_read(SI) + 8))
        assert self.rd(uc.reg_read(DX), 16) == struct.pack('<4f', 0, 0, 256, 128)
        assert self.rd(uc.reg_read(R8), 16) == struct.pack('<4f', 1, 1, 1, 1)
        assert (uc.reg_read(CX) & 255) == (uc.reg_read(R9) & 255) == 0
        self.seen.append(('paint', self.tnames[texture]))


def check_signals():
    for rc in (0, 31):
        s = Showcase(connect_result=rc)
        assert s.run(READY) == ['root', ('lookup', 1), ('text', 1, b'player'),
                                ('lookup', 2), ('handler', b'on_text_change'),
                                ('signal', 2, b'text_changed')]
        assert s.run(PROCESS) == ['root']
        for i, text in enumerate(('', '玩家 Ω', '玩家 Ω')):
            s.invoke('on_text_change', text)
            assert s.writes[-1].splitlines()[0] == f'name: {text}'
            assert s.at_save[-1]['counter'] == i and s.state()['counter'] == i + 1
            s.visible = False
            assert s.run(PROCESS) == [] and s.last_counter() == i
            s.visible = True
            assert s.run(PROCESS) == ['root', ('redraw', i, i + 1)]
            assert s.run(PROCESS) == ['root'] and s.last_counter() == i + 1
        assert len(s.writes) == 3

    for pc, node, where in (
        (READY, 'root', (18, 129)), (READY, 1, (21, 132)), (READY, 2, (52, 132)),
        (METHODS['on_text_change'], 'root', (31, 129)),
        (PROCESS, 'root', (59, 133)), (DRAW, 'root', (72, 129)),
    ):
        s = Showcase(absent=node)
        try:
            if pc == METHODS['on_text_change']:
                s.invoke('on_text_change', 'Ω')
            else:
                s.run(pc)
        except MissingNode as error:
            assert error.args == where, (error.args, where)
        else:
            raise AssertionError((hex(pc), node, 'expected unwrap failure'))


def check_preview():
    for mask in range(8):
        s = Preview(mask)
        expected = ['root', *NAME_READS]
        draws = []
        for i, pc in enumerate(TEXTURE_READS):
            expected.append(pc)
            if mask & (1 << i):
                expected.append(('clone', DEFAULTS[i]))
                draws.append(('paint', DEFAULTS[i]))
        expected.extend(['size', *draws])
        assert s.run(DRAW) == expected, (mask, s.seen, expected)
        assert s.rq(s.loader) == 2 and s.rq(s.loader + 16) == 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.parse_args()
    check_signals()
    check_preview()
    print('PlayerShowcase: 2 ready paths, 6 edits, 6 missing nodes, 8 layer masks')
