#!/usr/bin/env python3
"""Trace the immediate callers of Godot's three AxisDrawer canvas operations.

Draw and grid loops run as guest code. BaseMut, RTTI, guard release, control
size and the CanvasItem methods are stubbed as in axis_drawer_oracle.
"""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from axis_drawer_oracle import Drawer, OUT, STACK, TARGETS
from crossarch_emu import A64
from linux_oracle import REF_DIR, SHA256
from player_machine import Machine, player_elf_machines

LINUX = REF_DIR / "game/libgraphwarrust.so"
ANDROID = REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"
ARM_HASH = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
NAMES = ("borrow", "cast", "drop", "size", "transform", "rect", "line")


def targets(path):
    syms = subprocess.check_output(["nm", "-SC", "--defined-only", path], text=True)
    funcs = [
        (int(t[0], 16), int(t[1], 16), t[3])
        for line in syms.splitlines()
        if len(t := line.split(maxsplit=3)) == 4 and t[2] in "tT"
    ]

    def all_of(tag, tail=""):
        return {(a, a + n) for a, n, f in funcs if tag in f and f.endswith(tail)}

    def one(tag, tail=""):
        (row,) = all_of(tag, tail)
        return row

    def call(tag, tail=""):
        return {a for a, _ in all_of(tag, tail)}

    draw = one("::axis_drawer::AxisDrawer as ", "IControl>::draw")
    closures = all_of("::axis_drawer::AxisDrawer as ", "IControl>::draw::{closure#1}")
    calls = [
        call("::axis_drawer::AxisDrawer as ", "WithBaseField>::base_mut"),
        call("::re_export::Control>>::check_rtti", "::check_rtti"),
        call("InaccessibleGuard<gw2_rebuild::axis_drawer::AxisDrawer>", "Drop>::drop"),
        call("::Control>::get_size", ">::get_size"),
        *[
            call("::CanvasItem>::draw_", f"::draw_{kind}_full")
            for kind in ("set_transform", "rect", "line")
        ],
    ]
    assert all(calls)
    return draw, closures, calls


class CallOriginError(Exception):
    pass


class Grid(Drawer):
    def __init__(self, path, role):
        data = path.read_bytes()
        digest = sha256(data).hexdigest()
        assert int.from_bytes(data[18:20], "little") in (62, 183)
        self.arm = int.from_bytes(data[18:20], "little") == 183
        orig = role == "original"
        assert (digest in (SHA256, ARM_HASH)) == orig
        self.vm = A64(str(path)) if self.arm else Machine(path, reference=orig)
        self.uc = self.vm.uc
        if orig:
            assert digest == (ARM_HASH if self.arm else SHA256)
            system = "android" if self.arm else "linux"
            entry, *sites = TARGETS[system]
            self.body = (entry, entry + (0x5D4 if self.arm else 0x668))
            self.closures = set()
            calls = [{a} for a in sites]
        else:
            self.body, self.closures, calls = targets(path)
        assert path.read_bytes() == data
        print(
            role,
            "ARM64" if self.arm else "Linux",
            digest,
            "draw",
            hex(self.body[0]),
            "closures",
            [hex(a) for a, _ in self.closures],
        )
        self.entry = self.body[0]
        self.uc.mem_map(STACK, 0x10000)
        self.pc = arm.UC_ARM64_REG_PC if self.arm else x86.UC_X86_REG_RIP
        self.fp = arm.UC_ARM64_REG_S0 if self.arm else x86.UC_X86_REG_XMM0
        self.args = (
            [arm.UC_ARM64_REG_X0 + i for i in range(5)]
            if self.arm
            else [
                x86.UC_X86_REG_RDI,
                x86.UC_X86_REG_RSI,
                x86.UC_X86_REG_RDX,
                x86.UC_X86_REG_RCX,
                x86.UC_X86_REG_R8,
            ]
        )
        for pcs, kind in zip(calls, NAMES):
            for site in pcs:
                self.uc.hook_add(UC_HOOK_CODE, self.record, kind, begin=site, end=site)

    def record(self, u, address, length, name):
        if self.arm:
            ret = u.reg_read(arm.UC_ARM64_REG_LR)
        else:
            ret = self.vm.rq(u.reg_read(x86.UC_X86_REG_RSP))
        self.events.append((name, ret))
        return super().record(u, address, length, name)

    def run(self, mode, size):
        self.events = []
        ops = self.draw(mode, size)
        assert [k for k, _ in self.events] == [
            step
            for kind in ["size"] + [row[0] for row in ops]
            for step in ("borrow", "cast", kind, "drop")
        ]
        return ops

    def route(self, direct):
        for kind, pc in self.events:
            if kind in ("size", "transform", "rect", "line"):
                ranges = [self.body] if kind == "size" or direct else self.closures
                if not any(a <= pc < b for a, b in ranges):
                    raise CallOriginError((kind, hex(pc), direct))
        sites = [pc for kind, pc in self.events if kind == "line"]
        order = list(dict.fromkeys(sites))
        return [order.index(site) for site in sites], Counter(sites)


def run(path, role, negative):
    g = Grid(path, role)
    direct = role != "previous"
    cases = list(map(json.loads, OUT.read_text().splitlines()))
    assert [(case["mode"], case["size"]) for case in cases] == [
        (i, [1702, 914]) for i in (0, 1, 2, 3, 4, 255)
    ] + [(0, [0, 0]), (1, [781.25, 612.5])]
    for case in cases:
        got = g.run(case["mode"], case["size"])
        assert got == case["ops"]
        g.route(direct)
    # Ordinary gameplay mode. The white rectangle, line sequence and size transform remain unchanged.
    got = g.run(3, (1702, 914))
    layout, sites = g.route(direct)
    print("line return addresses", " ".join(f"{pc:#x}*{n}" for pc, n in sites.items()))
    assert len(got) == 104 and len(layout) == 102
    if role in ("original", "range"):
        assert layout == [0] * 51 + [1] * 31 + [2] + [3] * 10 + [4] + [5] * 6 + [6, 7]
    elif direct:
        assert len(sites) > 1
    else:
        assert len(sites) == 1
    if negative:
        try:
            g.route(not direct)
        except CallOriginError as e:
            assert e.args[0][0] == "transform"
            print("Rejected opposite call origin", role, e.args[0][1])
        else:
            raise AssertionError("accepted opposite call origin")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--negative", action="store_true", help="reverse the expected call origin"
    )
    parser.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="rebuild with a shared canvas closure",
    )
    parser.add_argument(
        "--range",
        type=Path,
        action="append",
        default=[],
        help="direct calls with the 2.0.60 eight-site grouping",
    )
    parser.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="direct calls, without fixing compiler loop unrolling",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    player_elf_machines(args.previous, args.player, args.range)
    for ref in (LINUX, ANDROID):
        run(ref, "original", args.negative)
    for group, paths in (
        ("previous", args.previous),
        ("player", args.player),
        ("range", args.range),
    ):
        for path in paths:
            run(path, group, args.negative)
    if not (args.player or args.range):
        print("SKIP new player: no library specified")


if __name__ == "__main__":
    main()
