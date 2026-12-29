#!/usr/bin/env python3
"""Execute the standalone Windows FunctionDrawer constructor and depth setter.

The line table, parent handle and thread-local hash seeds are synthetic.
Observe calls up to the Godot receiver and argument boundaries. No engine
code runs here. See line_z.py for the separate inlined initialization path.
"""

import argparse
from struct import pack, unpack

from windows_machine import WindowsMachine, _require as check

DRAWER = ("function_drawer", "FunctionDrawer")
PARENT = (0x10030070, 0xDEADBEEF01234567)
MASK = 2**64 - 1


def run():
    m = WindowsMachine()
    ctor = m.method(DRAWER, "new", 0x15BFC0)
    setter = m.method(DRAWER, "set_z_index", 0x15B4E0)
    drawer = m.alloc(96)
    storage = m.alloc(16)
    trace = []

    def thread(*_):
        trace.append("seed")
        return storage

    def upcast(obj, name, length, _):
        check(length == 10 and m.rd(name, length) == b"upcast_ref")
        trace.append(("handle", obj))

    def update(obj, word, *_):
        # The field must have changed before dispatching to the first line.
        actual = unpack("<i", m.rd(drawer + 64, 4))[0]
        check(word & 0xFFFFFFFF == actual & 0xFFFFFFFF)
        trace.append(("set", obj, actual))

    for pc, tag, hook in (
        (0x1800E2700, "20Storage$LT$T$C$_$GT$3get17h", thread),
        (0x180148BA0, "14RawGd$LT$T$GT$10check_rtti17h", upcast),
        (0x180709F70, "10CanvasItem11set_z_index17h", update),
    ):
        check(any(tag in n for n in m.text[pc]), (pc, tag))
        m.hook(pc, hook)

    for first in (0x1209, MASK):
        trace.clear()
        seeds = (first, 0x9018)
        m.wr(drawer, b"!" * 96)
        m.wr(storage, pack("<QQ", *seeds))
        check(m.invoke(ctor, drawer, *PARENT)[0] == drawer)
        check(trace == ["seed"])
        check(m.rd(storage, 16) == pack("<QQ", (first + 1) & MASK, seeds[1]))
        check(m.rd(drawer + 8, 60) == pack("<7Qi", 0, 0, 0, *seeds, *PARENT, 1))
        check(m.rd(m.rq(drawer), 16) == b"\xff" * 16)
        check(m.rd(drawer + 68, 28) == b"!" * 28)

    def set_depth(value, lines):
        trace.clear()
        before = m.rd(drawer, 96)
        m.invoke(setter, drawer, value & 0xFFFFFFFF)
        expected = []
        for address in lines:
            expected.extend((("handle", address), ("set", address, value)))
        check(trace == expected, (value, trace, expected))
        check(m.rd(drawer, 96) == before[:64] + pack("<i", value) + before[68:])

    set_depth(-3, [])
    calls = 0
    for slots in ((3,), (0, 7, 15, 16, 49, 63)):
        # Each bucket stores a u32 key plus the aligned 40-byte line record.
        region = m.alloc(64 * 48 + 80)
        ctrl = region + 64 * 48
        m.wr(ctrl, b"\xff" * 80)
        handles = []
        for slot in slots:
            bucket = ctrl - 48 * (slot + 1)
            m.wr(bucket, pack("<I4xQQ", slot + 200, 10 + slot, 98 + slot))
            m.wr(ctrl + slot, bytes([slot]))
            handles.append(bucket + 8)
        m.wr(ctrl + 64, m.rd(ctrl, 16))
        m.wr(drawer, pack("<4Q", ctrl, 63, 56 - len(slots), len(slots)))
        original = m.rd(region, 48 * 64 + 80)
        for value in (-3, 0, 22, 22):
            set_depth(value, handles)
            calls += len(slots)
        check(m.rd(region, len(original)) == original)
    check(calls == 28)
    print("Windows 2.0.60: 2 constructions, 9 depth writes, 28 existing-line calls")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    run()
