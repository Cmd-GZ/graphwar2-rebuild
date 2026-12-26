"""Verify the input-size helper from five original targets and two ELF executions."""

import argparse
import struct
from pathlib import Path
from collections import Counter

import capstone as cs
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_X0 as X0,
    UC_ARM64_REG_X1 as X1,
    UC_ARM64_REG_X8 as X8,
    UC_ARM64_REG_X30 as LR,
    UC_ARM64_REG_PC as PC,
    UC_ARM64_REG_S0 as S0,
)

from addr_probe import Ctx, SO_DEFAULT
from input_signal_lifetime import Input, Player, SIZE, Q, observed, registrations, check
from macos_closures import direct_calls
from macos_symbols import images
from module_container_oracle import AndroidOracle
from plane_oracle import f32
from sym_match import graphwar_symbols
from windows_machine import WindowsMachine


class Android(AndroidOracle):
    """Keep the original width math, method cache branches and ptrcall pack."""

    def __init__(self):
        super().__init__()
        self.editor = self.alloc(128)
        self.handle = self.alloc(16)
        self.wq(self.handle, 0x234)
        storage = self.rq(0x8AED10)
        self.wr(storage + 0x14F0, b"\1")
        self.wq(storage + 0x11E0, 0x7F0EBC)
        for pc in (0x7CA7D0, 0x47F67C, 0x38393C, 0x438B38, 0x7F0EBC, 0x4B490C):
            self.sink(pc, lambda _: 0)
        self.sink(0x7B4480, lambda u: 0x311)
        self.sink(0x7C63F4, self.display)
        self.sink(0x7D7994, lambda u: u.reg_write(S0, f32(self.width)))
        self.sink(
            0x7E8070, lambda u: self.wr(u.reg_read(X8), struct.pack("<4f", 0, 0, self.viewport, 720.0))
        )
        self.sink(0x7B5CB0, self.font_arg)
        self.sink(0x4619FC, self.cached)
        self.sink(0x7D68EC, lambda u: 3)
        self.sink(0x36D3A0, self.ptrcall)

    def sink(self, pc, fn):
        def handle(u, *_):
            r = fn(u)
            if r is not None:
                u.reg_write(X0, r)
            u.reg_write(PC, u.reg_read(LR))

        self.uc.hook_add(UC_HOOK_CODE, handle, begin=pc, end=pc)

    def display(self, u):
        check(self.rq(u.reg_read(X0)) == 0x311)
        data = self.text.encode()
        ptr = self.alloc(len(data) + 1)
        self.wr(ptr, data + b"\0")
        self.wr(self.rq(u.reg_read(X1)), Q(len(data), ptr, len(data)))
        return 0

    def font_arg(self, u):
        check(self.rd(u.reg_read(X0), u.reg_read(X1)) == b"font_size")
        self.wr(u.reg_read(X8), Q(1, 3))

    def cached(self, u):
        key = u.reg_read(X1)
        check(self.rd(self.rq(key + 16), self.rq(key + 24)) == b"add_theme_font_size_override")
        self.wr(u.reg_read(X8), Q(0, self.handle + 8))

    def ptrcall(self, u):
        key = self.rq(u.reg_read(X1))
        check(self.rd(self.rq(key + 8), self.rq(key + 16)) == b"Control")
        check(self.rd(self.rq(key + 24), self.rq(key + 32)) == b"add_theme_font_size_override")
        self.output.append(struct.unpack("<i", self.rd(u.reg_read(X0) + 16, 4))[0])

    def run_font(self, text, width, viewport):
        self.text, self.width, self.viewport = text, width, viewport
        self.output = []
        self.invoke(0x44A540, self.editor)
        [out] = self.output
        return out


STEM = "graphwarrust::graphwar_function_input::GraphwarFunctionInput"
READY = f"<{STEM} as godot_core::gen::classes::line_edit::re_export::ILineEdit>::ready"


def arm_windows(machine, arm):
    if arm:
        md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_LITTLE_ENDIAN)
        names = graphwar_symbols(machine.so)
        size = 0x44A540
        ready, force = 0x4544DC, 0x44AC3C
        for pair in [
            (size, STEM + "::update_sizes"),
            (ready, READY),
            (force, STEM + "::force_update_cb"),
        ]:
            check(pair in names, pair)
        facts = [(ready, 708, [0x4545B4]), (force, 3348, [0x44AE5C, 0x44B368])]
        load = [(op, args) for _, _, op, args in md.disasm_lite(machine.rd(0x44A6A0, 8), 0x44A6A0)]
        check(load == [("mov", "w8, #0xcccd"), ("movk", "w8, #0x3f0c, lsl #16")], load)
    else:
        md = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        who = ("graphwar_function_input", "GraphwarFunctionInput")
        size = machine.method(who, "update_sizes", 0x35B00)
        force = machine.method(who, "force_update_cb", 0x36070)
        ready = 0x180041BC0
        check(any("GraphwarFunctionInput" in n and "5ready17h" in n for n in machine.text[ready]))
        facts = [(ready, 0x300, [0x180041CC8]), (force, 0x10A0, [0x18003630E, 0x180036964])]
    for start, n, sites in facts:
        data = machine.rd(start, n)
        actual = [
            pc
            for pc, _, op, args in md.disasm_lite(data, start)
            if op == ("bl" if arm else "call") and args.lstrip("#") == hex(size)
        ]
        check(actual == sites, (hex(start), actual, sites))


def mac():
    keys = {
        "x86_64": (0x92820, (0xA1C30, [0xA1D22]), (0x9C8B0, [0x9CB11, 0x9D136])),
        "arm64": (0xBB240, (0xC8F5C, [0xC9034]), (0xC4214, [0xC4434, 0xC4940])),
    }
    for im in images().values():
        size, r, f = keys.pop(im.arch)
        check(im.one(f"<{STEM}>::update_sizes") == size)
        for key, (start, sites) in [(READY, r), (f"<{STEM}>::force_update_cb", f)]:
            check(im.one(key) == start, (key, start))
            check([pc for pc, target in direct_calls(im, start) if target == size] == sites)
    check(not keys, keys)


def linux(m):
    ctx = Ctx(SO_DEFAULT)
    check(ctx.elf.data == m.data)
    check(ctx.rel[0x9BAC98] == 0x3C2530 and ctx.read(0x3C30C1, 6) == bytes.fromhex("ff15d17b5f00"))
    check(ctx.fde_extent(0x4F1A50) == (0x4F1A50, 0x4F2005))

    def call(pc, target):
        check(ctx.read(pc, 5) == b"\xe8" + struct.pack("<i", target - pc - 5), hex(pc))

    for pc in (0x4236C5, 0x42C08A, 0x4F2481, 0x4F2AD0, 0x4FD2AE):
        call(pc, 0x4F1A50)
    for pc, count in [
        (0x4F4700, 4),
        (0x4F4825, 3),
        (0x4F48CF, 1),
        (0x4F48DE, 2),
        (0x4F48ED, 5),
        (0x4F4FEE, 1),
        (0x4F5048, 4),
        (0x4F50A2, 3),
        (0x4F50FC, 2),
        (0x4F5153, 5),
    ]:
        call(pc, 0x4F4410)
        check(ctx.read(pc - 5, 5) == b"\xbe" + struct.pack("<I", count), hex(pc))
    check(ctx.read(0x4F1C1F, 8) == bytes.fromhex("f30f59056999ccff"))
    check(ctx.read(0x1BB590, 4) == struct.pack("<f", 0.55))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--player", type=Path)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--trace", action="store_true")
    args = p.parse_args()
    android = Android()
    arm_windows(android, True)
    arm_windows(WindowsMachine(), False)
    mac()
    original = Input(registrations())
    linux(original)
    all_runs = [original]
    if args.player:
        all_runs.append(Player(args.player))
    print("ready x1, force_update_cb x2 corroborated on five targets. Linux delete counts verified.")
    totals = Counter()
    for width, viewport in ((120, 996), (110, 600), (54.999, 300), (55, 300), (0, 996), (300, 29.9)):
        for text in (
            "",
            "1234",
            " x + π ",
            "π" * 6,
            "x" * 12,
            "π" * 8192,
            "x" * 4096,
            "汉" * 4,
            "𝑥" * 3,
            "x" * 10,
        ):
            want = android.run_font(text, width, viewport)
            totals[want] += 1
            if args.trace:
                print(width, viewport, len(text), len(text.encode()), want)
            for m in all_runs:
                m.width, m.viewport, m.text = width, viewport, text
                ops = observed(m, SIZE)
                check(
                    ops == [("size",), ("get", text), ("font", want)],
                    (
                        type(m).__name__,
                        len(text),
                        width,
                        viewport,
                        want,
                        [op[-1] if op[0] == "font" else op[0] for op in ops],
                    ),
                )
    check(sum(totals.values()) == 60 and len(totals) > 5, totals)
    print(
        "Android, Linux"
        + (", player" if args.player else "")
        + f" exact font_size i32 = {sum(totals.values())} cases {dict(sorted(totals.items()))}"
    )


if __name__ == "__main__":
    main()
