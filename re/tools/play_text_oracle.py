#!/usr/bin/env python3
"""Run both PlayScreen rich text entries with the original Rust string operations.

Stop only at the Godot boundary. Label identity, call order, formatting,
operator replacements, newline and the asymmetric pop counts come from the ELF.
"""
import struct

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle

OUT = ROOT / "fixtures/play_text_truth.jsonl"
OPS = ("cast", "color", "size", "font", "outline_size", "outline_color",
       "string", "str", "pop", "replace")
LINUX = (0x4079b0, 0x8b21a0, 0x8925f0, 0x8b2450, 0x8b2720, 0x8b29d0,
         0x3eb2f0, 0x3eb5d0, 0x8b2c80, 0x3e7010)
ANDROID = (0x382590, 0x7b4c50, 0x7d7994, 0x7b4eb4, 0x7b5144, 0x7b53a4,
           0x41f49c, 0x41f19c, 0x7b5608, 0x3ed304)


class Panel:
    def __init__(self, runner):
        self.runner = runner
        self.arm = isinstance(runner, AndroidOracle)
        self.args = ([arm.UC_ARM64_REG_X0 + i for i in range(5)] if self.arm else
                     [x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX,
                      x86.UC_X86_REG_RCX, x86.UC_X86_REG_R8])
        if not self.arm:
            assert [runner.rq(a) for a in range(0x9baff8, 0x9bb028, 8)] == [*LINUX[1:6], LINUX[8]]
        self.node = runner.alloc(144)
        self.label = self.node + 0x38
        for name, pc in zip(OPS, ANDROID if self.arm else LINUX):
            if self.arm:
                runner.uc.hook_add(UC_HOOK_CODE, self.hook, name, begin=pc, end=pc)
            elif name == "replace":
                runner.trace(pc, lambda uc, _: self.record(uc, "replace"))
            else:
                runner.hook(pc, lambda uc, n=name: self.record(uc, n))

    def hook(self, uc, _pc, _size, name):
        self.record(uc, name)
        if name != "replace":
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))

    def record(self, uc, name):
        e = self.runner
        label, p, n, pattern, replacement = [uc.reg_read(r) for r in self.args]
        if name == "replace":
            # Linux 0x3e7195 and Android 0x3ed430 advance by seven bytes.
            self.replacements.append([e.rd(pattern, 1).decode(), e.rd(replacement, 7).decode()])
            return
        assert label == self.label, (name, hex(label), hex(self.label))
        if name == "cast":
            return
        if name == "size":
            uc.reg_write(arm.UC_ARM64_REG_S0 if self.arm else x86.UC_X86_REG_XMM0, self.width)
        op = [name]
        if name in ("color", "outline_color"):
            op.extend(struct.unpack("<4I", e.rd(p, 16)))
        if name in ("font", "outline_size"):
            op.append(struct.unpack("<i", struct.pack("<I", p & 0xffffffff))[0])
        if name in ("string", "str"):
            if name == "string":
                cap, p, n = struct.unpack("<3Q", e.rd(p, 24))
                assert n <= cap
            op = ["append", e.rd(p, n).decode() if n else ""]
        self.ops.append(op)

    def string(self, text):
        e = self.runner
        data = text.encode()
        ptr = e.alloc(24)
        buf = e.alloc(max(1, len(data)))
        if data:
            e.wr(buf, data)
        e.wr(ptr, struct.pack("<3Q", len(data), buf, len(data)))
        return ptr

    def run(self, width, text, player=None, derivative=False, color=None):
        e = self.runner
        self.width = struct.unpack("<I", struct.pack("<f", width))[0]
        self.ops, self.replacements = [], []
        if player is None:
            e.invoke(0x3deec8 if self.arm else 0x3d93c0, self.node, self.string(text))
        else:
            rgba = e.alloc(16)
            e.wr(rgba, struct.pack("<4f", *color))
            # The first argument is already the label in both callers.
            e.invoke(0x3df07c if self.arm else 0x3d9590, self.label,
                     self.string(player), self.string(text), int(derivative), rgba)
        assert len(self.replacements) == (0 if player is None else 7)
        return dict(width=width, player=player, derivative=derivative, color=color,
                    text=text, replacements=self.replacements, ops=self.ops)


def rows():
    linux = Panel(LinuxOracle())
    android = Panel(AndroidOracle())
    out = []
    for case in [(599.875, "Error saving image 7"), (625, "目录/图.png"), (0, ""),
                 (625, "2x^3+(x-4)*y/5", "Ada", False, [1, .5, .25, 1]),
                 (599.875, "++α-(-x)^2/β", "甲🤖", True, [.125, 0, 1, .875]),
                 (0, "", "", False, [0, 0, 0, 0]),
                 (24.99, "[i]x[/i] − 2 × y", "B: ", True, [.2, .6, .3, 1])]:
        result = linux.run(*case)
        other = android.run(*case)
        assert result == other, (result, other)
        out.append(result)
    return out


if __name__ == "__main__":
    write = fixture_mode(__doc__)
    jsonl(OUT, rows(), write)
