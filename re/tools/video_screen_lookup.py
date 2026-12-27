#!/usr/bin/env python3
"""Trace PlayScreen lookups and receiver addresses during Linux video startup.

Run both commands through Startup. In a second run, point the synthetic map
at a byte-identical table after writer construction. Keep the old table live.
This tests which receiver reaches queue_redraw, not whether a table switch
is reachable in Godot. No guest lookup, export or redraw site is bypassed
except in the explicit negative controls.
"""

import argparse
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ

from video_target_order import CASES, Startup
from player_machine import AX, DI, DX, IP, SI, SP
from screenshot_lifetime import equal, words


class Screens(Startup):
    def __init__(self, path, verbose):
        super().__init__(path)
        self.verbose = verbose
        m = self.m
        # Match the single PlayScreen bucket set up by Probe.screen_map.
        (bucket,) = [i for i, tag in enumerate(self.full[:8]) if tag != 255]
        size = 8 * 40
        copy = m.alloc(size + 24) + size
        m.wr(copy - size, m.rd(self.ctrl - size, size + 24))
        self.tables = (self.ctrl, copy)
        self.receivers = tuple(ctrl - 40 * (bucket + 1) + 24 for ctrl in self.tables)
        for index, ctrl in enumerate(self.tables):
            slot = self.receivers[index]
            equal(m.rd(slot, 16), words(41, 42), "PlayScreen handle")
            equal(m.rd(m.rq(slot - 16), 10), b"PlayScreen", "map key")
            # Unicorn can split a 16-byte SIMD load into two 8-byte reads.
            # Watch only the first byte of the queried group.
            addr = ctrl + bucket
            m.uc.hook_add(UC_HOOK_MEM_READ, self.read_group, index, addr, addr)
        if self.original:
            m.uc.hook_add(UC_HOOK_CODE, self.lookup, begin=0x445370, end=0x445370)
        m.uc.ctl_flush_tb()

    def lookup(self, u, pc, size, _):
        equal(u.reg_read(DI), self.root + 0x1638, "screen table receiver")
        equal(self.arg(u, SI, DX), "PlayScreen", "lookup key")
        self.callers.append(self.m.rq(u.reg_read(SP)) - 5)
        if self.verbose:
            print("  call", hex(self.callers[-1]), "->", hex(pc))

    def read_group(self, u, access, address, size, value, table):
        if self.verbose:
            print("  group", hex(u.reg_read(IP)), hex(address))
        self.sequence.append(("lookup", table))

    def new(self, u):
        writer = super().new(u)
        self.sequence.append("writer")
        if self.switch:
            table = self.hi + 0x138
            equal(self.m.rq(table), self.ctrl, "screen map")
            self.m.wr(table, words(self.tables[1]))
        return writer

    def record(self, name, *args):
        super().record(name, *args)
        if name == "disable":
            self.sequence.append(name)
        if name in ("viewport", "redraw"):
            u = self.m.uc
            receiver = u.reg_read(SI if name == "viewport" else DI)
            if self.verbose:
                print(
                    " ", name, "return", hex(self.m.rq(u.reg_read(SP))), hex(receiver)
                )
            self.sequence.append((name, self.receivers.index(receiver)))

    def check(self, case, switch, previous=False):
        self.callers = []
        self.switch = switch
        self.sequence = []
        result = super().run(case, CASES.index(case))
        expected = [("lookup", 0), ("viewport", 0), "writer"]
        if case.panel:
            expected.append("disable")
        again = previous or case.command == "save_summary"
        if again:
            expected.append(("lookup", int(switch)))
        expected.append(("redraw", int(again and switch)))
        equal(self.sequence, expected, "PlayScreen sequence")
        if self.original:
            callers = [0x3B3AF1, 0x3B3D17] if again else [0x3B1A0C]
            equal(self.callers, callers, "reference lookup sites")
        return result


def negative(probe):
    # Perturb only receiver identity or lookup count. Every handle still
    # contains exactly (41, 42), so the original value check alone passes.
    def change(u, pc, size, _):
        if pc == 0x3B3D17:
            u.reg_write(AX, probe.receivers[1])
            u.reg_write(IP, pc + size)
        else:
            u.reg_write(DI, probe.receivers[int(pc == 0x3B1BAC)])

    m = probe.m
    for index, pc, encoding in (
        (0, 0x3B1BAC, "ff 15 ae 8e 60 00"),
        (4, 0x3B3D3B, "ff 15 1f 6d 60 00"),
        (4, 0x3B3D17, "e8 54 16 09 00"),
    ):
        code = bytes.fromhex(encoding)
        equal(m.rd(pc, len(code)), code, "reference instruction")
        hook = m.uc.hook_add(UC_HOOK_CODE, change, begin=pc, end=pc)
        m.uc.ctl_flush_tb()
        try:
            probe.check(CASES[index], True)
        except AssertionError as error:
            if error.args[0][0] != "PlayScreen sequence":
                raise
            print("rejected", hex(pc))
        else:
            raise AssertionError(("accepted mutated lookup", hex(pc)))
        finally:
            m.uc.hook_del(hook)
            m.uc.ctl_flush_tb()
        probe.check(CASES[index], True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="video library that looks up PlayScreen twice on both paths",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    for role, paths in (
        ("reference", [None]),
        ("player", args.player),
        ("previous", args.previous),
    ):
        for path in paths:
            probe = Screens(path, args.trace)
            previous = role == "previous"
            for case in CASES:
                if args.trace:
                    print(role, case)
                direct = probe.check(case, False, previous)
                changed = probe.check(case, True, previous)
                equal(changed, direct, "stable control events and terminal state")
            print(
                role,
                len(CASES),
                "paths twice, clip/summary lookups",
                "2/2" if previous else "1/2",
            )
            if role == "reference" and args.negative:
                negative(probe)


if __name__ == "__main__":
    main()
