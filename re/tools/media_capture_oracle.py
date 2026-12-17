#!/usr/bin/env python3
"""Execute Linux media directory selection and the screenshot branch of root process.

Godot nodes, binding checks, filesystem and clocks are supplied in memory.
Use the original map lookup, formatting, path concatenation and feedback logic.
No real screenshot is taken and no media is written.
"""
import struct

from unicorn.x86_const import (
    UC_X86_REG_RAX as AX, UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI,
    UC_X86_REG_RDX as DX, UC_X86_REG_RIP as IP,
)

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from play_text_oracle import Panel

OUT = ROOT / "fixtures/media_capture_truth.jsonl"


class Capture(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.panel = Panel(self)
        self.me = self.alloc(0x1800)
        self.logger = self.rc(64)
        self.wr(self.logger + 24, struct.pack("<3Q", 0, 8, 0))
        self.wq(self.me + 0x16b0, self.logger)
        self.play = self.rc(144)
        self.panel.node = self.play + 24
        self.panel.label = self.panel.node + 0x38
        self.panel.width = struct.unpack("<I", struct.pack("<f", 625))[0]
        self.wq(self.me + 0x16c8, self.play)
        self.wr(self.me + 0x15d8, struct.pack("<I", 1_000_000_000))
        self.wq(self.me + 0xc8, 1 << 63)
        self.strings = {}
        self.screen()
        gd = self.rq(0x9ba6b0)
        self.wr(gd + 0x14f0, b"\1")
        drop = self.alloc(8)
        self.wq(gd + 0x11e0, drop)
        for addr in (drop, 0x4072a0, 0x407b20, 0x406250, 0x4074d0, 0x4069a0, 0x407bd0, 0x405d20):
            self.hook(addr, lambda u: 0)
        for slot, callback in {
            0x9ba748: lambda u: 1,  # OS singleton
            0x9baa38: self.directory,
            0x9baa40: lambda u: 1,  # ProjectSettings singleton
            0x9ba8e0: lambda u: self.string(self.platform),
            0x9ba8e8: self.display,
            0x9ba9b0: lambda u: self.string(self.bytes_arg(u, DI, SI)),
            0x9ba8c0: lambda u: self.clock(u, self.second, 456_000_000),
            0x9ba8f8: lambda u: self.clock(u, *self.instant),
            0x9ba8a0: lambda u: self.object(u, "viewport", 1),
            0x9ba8a8: lambda u: self.object(u, "texture", 2),
            0x9ba8b0: lambda u: self.object(u, "image", 3),
            0x9ba8b8: lambda u: 0,  # RefCounted::unreference
            0x9ba908: self.clear,
        }.items():
            self.hook(self.rq(slot), callback)
        self.hook(0x39f290, self.globalize)
        self.hook(0x3ea170, lambda u: self.ops.append(["mkdir", self.bytes_arg(u, DI, SI)]))
        self.hook(0x3ebe50, self.save_png)
        self.trace(0x3d8fd0, self.clear_start)
        self.hook(0x3d9b50, lambda u: self.ops.append(["enable"]))
        self.trace(0x3d93c0, self.feedback)
        self.trace(0x3a619c, self.stop)

    def screen(self):
        # One entry, real SipHash control byte, 40-byte buckets.
        key = self.alloc(10)
        self.wr(key, b"PlayScreen")
        self.invoke(0x47daa0, self.me + 0x1658, key, 10)
        h = self.uc.reg_read(AX)
        ctrl = self.alloc(8 * 40 + 24) + 8 * 40
        i = h & 7
        self.wr(ctrl, b"\xff" * 24)
        self.wr(ctrl + i, bytes([h >> 57]))
        self.wr(ctrl + i + 16, bytes([h >> 57]))
        self.wr(ctrl - 40 * (i + 1), struct.pack("<5Q", 10, key, 10, 41, 42))
        self.wr(self.me + 0x1638, struct.pack("<4Q", ctrl, 7, 6, 1))

    def object(self, u, kind, value):
        self.ops.append([kind])
        self.wr(u.reg_read(DI), struct.pack("<3Q", 1, value, value))

    def clock(self, u, second, nanos):
        u.reg_write(DX, nanos)
        return second

    def string(self, value):
        token = len(self.strings) + 1
        self.strings[token] = value
        return token

    def bytes_arg(self, u, ptr, size):
        return self.rd(u.reg_read(ptr), u.reg_read(size)).decode()

    def rust_string(self, ptr):
        cap, dest, length = struct.unpack("<3Q", self.rd(ptr, 24))
        assert length <= cap
        return self.rd(dest, length).decode() if length else ""

    def display(self, u):
        # Godot GString::fmt writing into a Rust String. Retain any prefix.
        dest = self.rq(u.reg_read(SI))
        data = (self.rust_string(dest) + self.strings[self.rq(u.reg_read(DI))]).encode()
        buf = self.alloc(len(data) + 1)
        self.wr(buf, data)
        self.wr(dest, struct.pack("<3Q", len(data), buf, len(data)))
        return 0

    def directory(self, u):
        self.ops.append(["system_dir", u.reg_read(SI), u.reg_read(DX)])
        return self.string(self.pictures)

    def globalize(self, u):
        self.ops.append(["globalize", self.bytes_arg(u, SI, DX)])
        return self.string("/user/graphwar_media/")

    def save_png(self, u):
        self.ops.append(["save_png", self.bytes_arg(u, SI, DX)])
        return self.error

    def clear_start(self, u, pc):
        assert u.reg_read(DI) == self.panel.node
        self.clearing = True

    def clear(self, u):
        assert u.reg_read(DI) == self.panel.label
        self.ops.append(["clear" if self.clearing else "expire"])
        self.clearing = False

    def feedback(self, u, _pc):
        self.ops.append(["debug", self.rust_string(u.reg_read(SI))])

    def stop(self, u, _pc):
        self.stopped = True
        u.reg_write(IP, 0xdeadbeef)
        u.emu_stop()

    def logs(self):
        assert self.rq(self.logger + 16) == 0
        return [self.rust_string(self.rq(self.logger + 32) + 24 * i)
                for i in range(self.rq(self.logger + 40))]

    def frame(self, at, waiting=False):
        self.instant = at
        self.wr(self.me + 0x1703, bytes([waiting]))
        self.ops, self.panel.ops = [], []
        self.stopped = self.clearing = False
        self.invoke(0x3a5760, self.me)
        assert self.stopped
        return dict(instant=at, waiting=waiting, active=self.u32(self.me + 0x15c8),
                    countdown=self.u32(self.me + 0x15cc),
                    expires=[self.rq(self.me + 0x15d0), self.u32(self.me + 0x15d8)],
                    ops=self.ops, text=self.panel.ops)

    def permission(self, granted):
        self.second = 7
        permission = "android.permission.WRITE_EXTERNAL_STORAGE"
        self.wr(self.me + 0x1703, b"\x01")
        self.invoke(0x3b4ec0, self.me, self.string(permission), int(granted))
        return dict(second=self.second, permission=permission, granted=granted, logs=self.logs(),
                    waiting=bool(self.rd(self.me + 0x1703, 1)[0]))

    def path(self, platform, pictures):
        self.platform, self.pictures, self.second = platform, pictures, 7
        self.ops = []
        output = self.alloc(24)
        self.invoke(0x3b00d0, output, self.logger)
        return dict(platform=platform, pictures=pictures, second=self.second, ops=self.ops,
                    directory=self.rust_string(output), logs=self.logs())

    def run(self, platform, pictures, second, error, missing=False):
        self.platform, self.pictures, self.second, self.error = platform, pictures, second, error
        self.wr(self.me + 0x15c8, struct.pack("<2I", 1, 1))
        if missing:
            self.wq(self.me + 0x1650, 0)
        frames = [self.frame((100, 0)), self.frame((100, 1), True), self.frame((100, 3)),
                  self.frame((103, 3)), self.frame((103, 4)), self.frame((104, 0))]
        return dict(platform=platform, pictures=pictures, second=second, error=error,
                    missing=missing, frames=frames, logs=self.logs())


def rows():
    cases = [Capture().permission(g) for g in (False, True)]
    cases.extend(Capture().path(os, "/tmp/图") for os in ("iOS", "ios", "Android"))
    return cases + [Capture().run(*args) for args in [
        ("Linux", "/tmp/图", 1735689600, 0),
        ("Windows", "C:/Pictures", 7, 13),
        ("Linux", "/data", 0, 0, True),
        ("macOS", "/Volumes/pics/", 0, 20),
    ]]


if __name__ == "__main__":
    write = fixture_mode(__doc__)
    jsonl(OUT, rows(), write)
