#!/usr/bin/env python3
"""Observe the full GraphwarFunctionInput::gui_input in the pinned Linux ELF.

Supply the event class, key properties and Godot sinks. Run the original
cast, conditionals, formatting, insert command and accept_event dispatch.
The live scene probe separately exercises actual LineEdit behaviour.
"""
import struct

from function_button_oracle import Buttons, RDI, RSI
from linux_oracle import ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/function_input_truth.jsonl'
ENTRY = 0x4fedc0


class Keyboard(Buttons):
    def __init__(self):
        super().__init__(set(range(1, 8)))
        self.verify_dispatch()
        # Gd clone, reference count, validity and object/class lookup. Preserve
        # owned_cast and the class id initialization in the original library.
        for pc in (0x407350, 0x406460, 0x405d20, self.rq(0x9ba8b8)):
            self.hook(pc, lambda _: 0)
        self.hook(self.rq(0x9bb2f8), lambda _: 1)
        self.hook(self.rq(0x9bb300), lambda uc: self.rq(uc.reg_read(RDI)) & 0xffff)
        self.hook(0x3a0530, self.is_key)
        for name, pc in [('pressed', 0x88d210), ('echo', 0x88d4b0),
                         ('label', 0x8a2170), ('unicode', 0x8a1ea0)]:
            self.hook(pc, lambda _, prop=name: self.read_property(prop))
        self.hook(0x890bb0, lambda _: self.ops.append(['accept']))

    def verify_dispatch(self):
        # Validate the name-to-trampoline chain and the Godot wrapper names
        # independently of the controlled values supplied by the hooks.
        def relative(pc, prefix):
            raw = self.rd(pc, len(prefix) + 4)
            assert raw.startswith(prefix), hex(pc)
            return pc + len(raw) + struct.unpack('<i', raw[-4:])[0]

        def lea(pc, name):
            opcode = self.rd(pc, 3)
            assert opcode[:2] == b'\x48\x8d' and opcode[2] & 0xc7 == 5
            assert self.rd(relative(pc, opcode), len(name)) == name

        lea(0x4f8de2, b'GraphwarFunctionInput')
        lea(0x4f8df7, b'gui_input')
        assert relative(0x4f8e37, b'\xe8') == 0x425a20
        assert self.rq(relative(0x425c04, b'\xff\x15')) == ENTRY
        assert self.ctx.fde_extent(ENTRY) == (ENTRY, 0x4ff3d1)
        # A pointer alone cannot distinguish a Rust &str from a shorter
        # prefix. Check RDX, ECX and the deferred call at all four sites.
        for address, length, call, literal, method in [
                (0x4f4398, 0x4f43a4, 0x4f43b5, 0x1c446f, b'force_update_cb'),
                (0x4fdecd, 0x4fded9, 0x4fdeea, 0x1c446f, b'force_update_cb'),
                (0x4fe1b5, 0x4fe1c1, 0x4fe1d2, 0x1c446f, b'force_update_cb'),
                (0x4f4470, 0x4f445f, 0x4f447a, 0x1c44a2, b'delete_char_at_caret')]:
            assert relative(address, b'\x48\x8d\x15') == literal
            assert self.rd(length, 5) == b'\xb9' + struct.pack('<I', len(method))
            assert self.rd(literal, len(method)) == method
            assert relative(call, b'\xe8') == 0x39fe10
        for i, (target, pc, method) in enumerate([
                (0x88d210, 0x88d274, b'is_pressed'),
                (0x88d4b0, 0x88d514, b'is_echo'),
                (0x8a2170, 0x8a21cf, b'get_key_label'),
                (0x8a1ea0, 0x8a1eff, b'get_unicode'),
                (0x890bb0, 0x890c14, b'accept_event')]):
            assert self.rq(0x9bc350 + 8 * i) == target
            lea(pc, method)

    def is_key(self, uc):
        assert self.rq(uc.reg_read(RSI)) == self.classes['InputEventKey'][0]
        return int(self.rq(uc.reg_read(RDI)) == 555)

    def read_property(self, name):
        self.reads.append(name)
        return self.props[name]

    def run(self, unicode, label=65, pressed=True, echo=False, key=True):
        self.props = dict(unicode=unicode, label=label, pressed=pressed, echo=echo)
        self.ops, self.reads = [], []
        node = 555 if key else 556
        self.invoke(ENTRY, self.editor, node, node + 1000)
        return dict(key=key, **self.props, reads=self.reads, ops=self.ops)


def rows():
    g = Keyboard()
    # Include every slot of both jump tables (0x1c3d5c and 0x1c4074),
    # their boundaries, direct comparisons, ASCII, and invalid scalar values.
    samples = [*range(0x179), *range(0x2d8, 0x2db), 0x302, 0x3c0,
               *range(0x1e8f, 0x1e93), *range(0x206f, 0x2080),
               0xd7ff, 0xd800, 0xdfff, 0xe000, 0x1d465, 0x10ffff, 0x110000, 0xffffffff]
    for u in samples:
        yield g.run(u)
    for u in [0, 94, 178, 0x207b, 0x1e90, 0xd800]:
        for label in [0, 94]:
            yield g.run(u, label, key=False)
            for pressed in [False, True]:
                for echo in [False, True]:
                    yield g.run(u, label, pressed, echo)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    records = list(rows())
    jsonl(OUT, records, write)
    print('events:', len(records), 'distinct accepted unicode values:',
          len({r['unicode'] for r in records if r['ops']}))
