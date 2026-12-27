#!/usr/bin/env python3
"""Trace both lobby label arguments and the two spaces before the count read.

The last cases change a synthetic GameInfo at the prefix allocation.
They check the timing of a single read. A live race has not been established.
"""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from vbox_update import CX, DI, DX, IP, SI, SP, Original, Player, eq, room

MAX = 2**32 - 1


class Labels:
    def __init__(self, m, trace):
        self.m = m
        self.trace = trace
        self.events = []
        table = m.lookup.table
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.prefix)

        def watch(slot, *args):
            info = table(slot, *args)
            if slot == (m.lookup.lan + 120 if self.side == "lan" else m.lookup.broker + 8):
                self.info = info
                self.handle = m.uc.hook_add(
                    UC_HOOK_MEM_READ, self.read, begin=info + 56, end=info + 59
                )
            return info

        m.lookup.table = watch
        if isinstance(m, Original):
            for pc, evt in (
                (0x3EC130, "label"),
                (m.rq(0x9BA630), "alloc"),
                (m.rq(0x9BA5A0), "drop"),
                (0x528080, "grow"),
            ):
                m.trace(pc, lambda u, _, e=evt: self.at(u, e))
        else:
            for pc, evt in (
                (m.pick("::Label>::set_text::<&alloc::string::String>"), "label"),
                (m.one("__rustc::__rust_alloc"), "alloc"),
                (m.one("__rustc::__rust_dealloc"), "drop"),
                (m.one("__rustc::__rust_realloc"), "grow"),
            ):
                def wrap(u, f=m.hooks[pc], e=evt):
                    if e != "label":
                        self.at(u, e)
                        return f(u)
                    result = f(u)
                    self.at(u, e)
                    return result

                m.hooks[pc] = wrap

    def add(self, pc, *evt):
        if self.trace:
            print(self.side, hex(pc), *evt)
        self.events.append(evt)

    def prefix(self, u, kind, addr, size, value, _):
        # Check the destination against the buffer passed to the first grow.
        if size == 2 and value == 0x2020 and self.events and self.current is None:
            self.stores.setdefault(addr, []).append((len(self.events), u.reg_read(IP)))

    def read(self, u, kind, addr, size, value, _):
        eq((addr, size), (self.info + 56, 4))
        eq(self.m.log[-1][0], "PlayerCount")
        self.add(u.reg_read(IP), "read", int.from_bytes(self.m.rd(addr, size), "little"))

    def at(self, u, evt):
        m = self.m
        pc = m.rq(u.reg_read(SP))
        p, n = u.reg_read(DI), u.reg_read(SI)
        if evt == "label":
            eq(m.log[-1][0], "label")
            cap, buf, length = struct.unpack("<QQQ", m.rd(n, 24))
            eq(cap >= length, True)
            data = m.rd(buf, length) if length else b""
            if m.log[-2][0] == "RoomName":
                eq(n, self.info)
                self.add(pc, "name", data)
            else:
                eq(m.log[-2][0], "PlayerCount")
                self.current = (buf, cap, data)
                self.add(pc, "count", cap, data)
            return
        if evt == "drop" and self.current and p == self.current[0]:
            _, cap, data = self.current
            eq((n, u.reg_read(DX), m.rd(p, len(data))), (cap, 1, data))
            eq(m.rq(m.loader + 16), 1)
            eq(m.log[-1][0], "unref-texture")
            eq(sum(s[0] == "unref-texture" for s in m.log), 4)
            self.add(pc, "drop count")
            self.current = None
            return
        if not m.log or m.log[-1][0] != "PlayerCount":
            return
        if evt == "alloc":
            eq(n, 1)
            self.add(pc, evt, p)
            if self.first and self.edit is not None:
                m.wr(self.info + 56, struct.pack("<I", self.edit))
            self.first = False
        else:
            eq(u.reg_read(DX), 1)
            if evt == "drop":
                self.add(pc, "drop digits", m.rd(p, n))
            else:
                if n == 2:
                    records = self.stores.get(p, [])
                    eq(("prefix writes", len(records)), ("prefix writes", 1))
                    [(index, site)] = records
                    eq(self.events[index - 1], ("alloc", 2))
                    if self.trace:
                        print(self.side, hex(site), "prefix store after", index)
                    self.checked_prefix = True
                self.add(pc, "grow", n, u.reg_read(CX), m.rd(p, min(n, len(self.partial))))

    def run(self, side, title, count, edit, previous):
        self.events, self.side, self.current = [], side, None
        self.edit, self.first = edit, True
        self.stores, self.checked_prefix = {}, False
        value = count if edit is None or previous else edit
        digits = str(value).encode()
        self.partial = b"  " + digits
        self.m.run(side, "row", room(title=title, count=count))
        self.m.uc.hook_del(self.handle)
        eq(self.checked_prefix, True)
        cap = max(8, len(self.partial))
        prefix = [("alloc", 2), ("read", value)]
        expected = [
            ("name", title.encode()),
            *(prefix[::-1] if previous else prefix),
            ("alloc", len(digits)),
            ("grow", 2, cap, b"  "),
        ]
        if cap < len(self.partial) + 2:
            expected.append(("grow", cap, 2 * cap, self.partial))
            cap *= 2
        expected.extend([("drop digits", digits), ("count", cap, self.partial + b"  "), ("drop count",)])
        eq(self.events, expected)
        return self.events


def exercise(m, trace, previous=False):
    test = Labels(m, trace)
    counts = [0, *(10**k for k in range(10)), MAX]
    titles = ["", "X", "雪☃", "A\0B", "  spaces  ", "B" * 200]
    rows = []
    for side in ("lan", "broker"):
        for i, count in enumerate(counts):
            rows.append(test.run(side, titles[i % len(titles)], count, None, previous))
        for count, edit in ((0, MAX), (MAX, 0)):
            rows.append(test.run(side, "change", count, edit, previous))
    print(len(rows), "frames,", sum(map(len, rows)), "events,", "early" if previous else "inline")
    return rows


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to retain room_list_oracle checks")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path)
    parser.add_argument("--previous", type=Path, help="Player with the early count snapshot.")
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    ref = exercise(Original(False), args.trace)
    if args.player:
        eq(exercise(Player(args.player, False, False), args.trace), ref)
    if args.previous:
        old = exercise(Player(args.previous, False, False), args.trace, True)
        eq(sum(a != b for a, b in zip(ref, old, strict=True)), len(ref))
