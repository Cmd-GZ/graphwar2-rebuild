#!/usr/bin/env python3
"""Execute Windows 2.0.60's named LineEdit callback setters, call sites and drop glue.

Supply fake boxed captures with distinct vtables. Check which callback receives
the unmodified text, which receives the command, and when each old box dies.
Godot calls and string formatting are boundaries. The update probe stops before
the control lookups, exercised separately by input_room_live.py.
"""
import argparse
import struct

from unicorn import x86_const as reg

from windows_machine import WindowsMachine


def check():
    w = WindowsMachine()
    base = w.pe.image_base
    obj = w.alloc(128)
    log = []
    source = ' sin( π + x ) '.encode()
    buf = w.alloc(len(source))
    w.wr(buf, source)
    table = w.rq(base + 0x14c5128)
    assert table == base + 0x14c3bf0
    w.wr(table + 0x14f0, b'\x01')

    def method(name, rva):
        prefix = f'_ZN12graphwarrust23graphwar_function_input21GraphwarFunctionInput{len(name)}{name}17h'
        pc, = [p for p, names in w.text.items() if any(n.startswith(prefix) for n in names)]
        assert pc == base + rva
        return pc

    update = method('force_update_cb', 0x36070)
    submit = method('on_text_submitted', 0x380b0)
    setters = {
        0x58: method('set_update_callback', 0x38220),
        0x68: method('set_button_callback', 0x38190),
    }
    assert any('15grab_focus_full17h' in name for name in w.text[base + 0x870860])
    assert any('___rust_dealloc' in name for name in w.text[base + 0x1e3160])
    assert any('drop_in_place$LT$graphwarrust..graphwar_function_input..GraphwarFunctionInput$GT$'
               in name for name in w.text[base + 0x47f60])

    # Base owner with one other strong reference, so no Godot deinit is needed.
    owner = w.alloc(16)
    w.wq(owner, 2)
    w.wq(obj + 0x40, owner)
    w.wq(obj + 0x48, 123)
    for rva in (0x269c0, 0x147bd0, 0x68c90):
        w.hook(base + rva, lambda *_: 0)
    w.hook(base + 0x870860, lambda _, flag, *_args: log.append(('focus', flag)))
    destroy = w.alloc(8)
    w.hook(destroy, lambda p, *_: log.append(('release', w.rq(p))))
    w.wq(table + 0x11e0, destroy)

    def format_text(text, formatter, *_):
        assert w.rq(text) == 456
        w.wr(w.rq(formatter), struct.pack('<3Q', len(source), buf, len(source)))
        return 0

    def borrow(field, *_):
        assert field == obj + 0x40

    def upgrade(pointer, *_):
        assert pointer == 123
        return 124, 125

    w.hook(base + 0x1197980, borrow)
    w.hook(base + 0x16ba60, upgrade)
    w.hook(base + 0x895240, lambda *_: 456)
    w.hook(base + 0x11a5240, format_text)
    w.hook(base + 0x1e3160, lambda p, size, align, _: log.append(('free', p, size, align)))

    def replace(field, size, has_drop=True):
        vt = w.alloc(40)
        box = w.alloc(max(size, 1))
        drop = w.alloc(8)
        call = w.alloc(8)
        w.hook(drop, lambda p, *_: log.append(('drop', p, w.rq(obj + field))))
        w.hook(call, lambda p, data, length, _: log.append(('call', box, p, w.rd(data, length))))
        w.wr(vt, struct.pack('<5Q', drop if has_drop else 0, size, 8, 0, call))
        expected = bytearray(w.rd(obj, 128))
        struct.pack_into('<2Q', expected, field, box, vt)
        w.invoke(setters[field], obj, box, vt)
        assert w.rd(obj, 128) == expected
        return box

    def observe(expected):
        assert log == expected, (log, expected)
        log.clear()

    def invoke_pair(update_box, submit_box):
        end = base + 0x361a1
        w.uc.reg_write(reg.UC_X86_REG_RCX, obj)
        w.uc.reg_write(reg.UC_X86_REG_RSP, w.SP)
        w.uc.emu_start(update, end, count=20_000)
        assert w.uc.reg_read(reg.UC_X86_REG_RIP) == end
        observe([('release', 456)] + ([('call', update_box, update_box, source)] if update_box else []))
        w.invoke(submit, obj, 789)
        observe(([('call', submit_box, submit_box, b'fire')] if submit_box else [])
                + [('focus', 0), ('release', 789)])

    invoke_pair(None, None)
    a = replace(0x58, 8)
    invoke_pair(a, None)
    b = replace(0x68, 0)
    invoke_pair(a, b)
    c = replace(0x58, 16, has_drop=False)
    observe([('drop', a, a), ('free', a, 8, 8)])
    invoke_pair(c, b)
    d = replace(0x68, 24)
    observe([('drop', b, b)])
    invoke_pair(c, d)
    w.invoke(base + 0x47f60, obj)
    observe([('free', c, 16, 8), ('drop', d, d), ('free', d, 24, 8)])
    assert w.rq(owner) == 1
    print('Windows: 4 setter calls, 5 update/submit pairs, both captures released in field order')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.parse_args()
    check()
