#!/usr/bin/env python3
"""Check constant formatter arguments in the Linux recursive printer.

Compare cursor progress and allocation order with the guest implementation.
The last case changes one input value only inside the emulated call to format,
after argument construction. It distinguishes a borrowed payload from a copy.
"""

import argparse
import struct
from collections import Counter
from pathlib import Path

from function_string import Printer, check, raw_tokens, synthetic, text_cases, watch
from player_machine import DI, DX, SI, SP
from unicorn import UC_HOOK_MEM_WRITE

FIXED = bytes.fromhex("c520000070020000")
DYNAMIC = bytes.fromhex("e520000070010000")
REPLACEMENT = struct.pack("<d", 42.25)


class ConstantPrinter(Printer):
    def __init__(self, player, previous):
        super().__init__(player)
        self.previous = previous
        m = self.m
        if self.orig:
            self.fmt = m.rq(0x9BA718)
            self.display = m.rq(0x9BAD00)
            check((self.fmt, self.display) == (0x91DED0, 0x92DE20))
        else:
            self.fmt = m.one("alloc::fmt::format::format_inner")
            self.display = m.one("<f64 as core::fmt::Display>::fmt")
        self.sites_fmt = set()
        self.stats = Counter()
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.advance, begin=self.cursor, end=self.cursor + 7)
        watch(m.uc, self.fmt, self.format_inner)
        watch(m.uc, self.display, self.format_value)

    def advance(self, _, _access, address, size, value, _data):
        fr = self.stack[-1]
        check((address, size, value) == (self.cursor, 8, fr.start + 1))
        check(self.ops[-1] == ("enter", fr.serial, fr.start), ("late advance", self.ops[-1]))
        self.ops.append(("advance", fr.serial, value))

    def format_inner(self, uc, _pc, *_):
        m = self.m
        fr = self.stack[-1]
        check(fr.tag == 17 and self.pending is None)
        slot, template, args = (uc.reg_read(r) for r in (DI, SI, DX))
        check(slot == fr.out and m.rq(self.cursor) == fr.start + 1)
        address = self.data + fr.start * 16 + 8
        value, callback = m.rq(args), m.rq(args + 8)
        content = m.rd(address, 8)
        check(self.sp - 0x17000 <= value < self.sp)
        raw = m.rd(template, 8)
        self.sites_fmt.add((m.rq(uc.reg_read(SP)), template, callback))
        if self.orig:
            check(self.sites_fmt == {(0x4EC9FD, 0x19F3E0, 0x43ADF0)})
        if self.previous:
            check(raw == DYNAMIC, ("expected dynamic precision", raw.hex()))
            check(callback == self.display and m.rd(value, 8) == content)
            check(m.rq(args + 16) == 0 and m.rd(args + 24, 2) == b"\x02\x00")
        else:
            check(raw == FIXED, ("expected fixed precision", raw.hex()))
            check(callback != self.display and m.rq(value) == address)
        if self.modify:
            m.wr(address, REPLACEMENT)
        self.pending = (address, value, content)
        self.ops.append(("format", fr.serial, content))

    def format_value(self, uc, _pc, *_):
        address, value, content = self.pending
        actual = uc.reg_read(DI)
        check(
            actual == (value if self.previous else address), "Display received the wrong address"
        )
        payload = REPLACEMENT if self.modify and not self.previous else content
        check(self.m.rd(actual, 8) == payload)
        self.ops.append(("display", self.stack[-1].serial, payload))
        self.stats["formatted"] += 1

    def leave(self, u, pc, *_):
        if self.stack[-1].tag == 17:
            address, _, content = self.pending
            if self.modify:
                self.m.wr(address, content)
            self.pending = None
        super().leave(u, pc)

    def trial(self, raw, start, modify=False):
        self.modify, self.pending = modify, None
        result = self.run(raw, start)
        check(self.pending is None)
        counts = Counter(op[0] for op in self.ops)
        check(counts["advance"] == sum(t != -1 for _, _, t in self.entries))
        check(counts["format"] == counts["display"] == sum(t == 17 for _, _, t in self.entries))
        self.stats.update(counts)
        self.stats["cases"] += 1
        return result, self.ops, self.drops, self.borrow


def samples():
    for _, raw, start, _ in text_cases():
        yield raw, start
    for tags, start in synthetic():
        yield raw_tokens(tags), start
    for x in (
        -0.0,
        0.125,
        0.375,
        5e-324,
        1.7976931348623157e308,
        float("inf"),
        -float("inf"),
        float("nan"),
    ):
        yield struct.pack("<Qd", 17, x), 0


def run(player, previous, reference):
    probe = ConstantPrinter(player, previous)
    results = []
    for i, (raw, start) in enumerate(samples()):
        got = probe.trial(raw, start)
        if reference is None:
            results.append(got)
        else:
            check(got == reference[i], ("cursor, allocation or result", i))
    check(probe.stats["cases"] == 1082 and len(probe.sites_fmt) == 1)
    print("previous" if previous else "current" if player else "original", dict(probe.stats))
    print("return/template/callback", " ".join(map(hex, next(iter(probe.sites_fmt)))))
    probe.trial(raw_tokens([3, 0, 17]), 0, modify=True)
    root = probe.frames[-1]
    check(root == ([0, 3, 8, "(x+2.00)"] if previous else [0, 3, 16, "(x+42.25)"]), root)
    print("modified input", root)
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--previous", action="append", type=Path, default=[])
    p.add_argument("--player", action="append", type=Path, default=[])
    args = p.parse_args()
    truth = run(None, False, None)
    for path in args.previous:
        run(path, True, truth)
    for path in args.player:
        run(path, False, truth)


if __name__ == "__main__":
    main()
