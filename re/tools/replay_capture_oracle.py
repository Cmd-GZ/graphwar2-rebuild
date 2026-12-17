#!/usr/bin/env python3
"""Exercise the original replay video buttons and process loop, Linux 2.0.60.

Only the root is under test. Replace Godot, writer, view controllers and
replay injection with recorders. Feed independent client and player ticks.
The clip search, comparisons, ordering, permission gate, paths, messages
and deadlines execute in the ELF. See video_writer_oracle.py for the codec.
"""
import struct

from unicorn.x86_const import UC_X86_REG_RCX as CX
from linux_oracle import ROOT, fixture_mode, jsonl
from media_capture_oracle import Capture, DI, SI, DX

OUT = ROOT / "fixtures/replay_capture_truth.jsonl"


class Video(Capture):
    def __init__(self, tick, clips, muted, error):
        super().__init__()
        self.traces.pop(0x3a619c)  # past screenshots and message expiry
        self.trace(0x3a6a16, self.stop)  # before the button receiver
        self.platform, self.pictures, self.second = "Linux", "/tmp/图", 1735689600
        self.ops = []
        self.error = error
        self.wr(self.me + 0x1704, b"\x04")
        self.back = self.rc(0x550)
        self.player, self.client = self.back + 24, self.back + 0x1f8
        self.ticks = self.rc(0x100)
        self.wq(self.me + 0x1668, self.back)
        self.wq(self.client, 1)
        self.wq(self.back + 0x238, self.module_container())
        self.wq(self.ticks + 0x58, tick)
        self.wq(self.player + 0x58, tick)
        self.wq(self.player, 1)
        self.wq(self.player + 8, 13)
        if clips:
            a = self.alloc(len(clips) * 4)
            self.wr(a, struct.pack(f"<{len(clips)}I", *clips))
            self.wr(self.player + 0x40, struct.pack("<3Q", len(clips), a, len(clips)))
        audio = self.rc(0x200)
        self.wq(self.me + 0x16f0, audio)
        self.wr(audio + 0xe8, bytes([muted]))
        for slot, cb in {
            0x9baa70: lambda u: self.ops.append(["permit"]) or 1,
            0x9baa58: lambda u: u.reg_write(DX, 31) or 33,
            0x9baa60: lambda u: self.ops.append(["redraw"]),
            0x9ba910: lambda u: self.wr(u.reg_read(DI), bytes(16)),
            0x9ba918: lambda u: 1,  # empty buffer, record add_frame without encoding
            0x9ba920: lambda u: 0,
            0x9ba928: lambda u: 5,
            0x9ba9a0: lambda u: 1,
            0x9ba9a8: lambda u: self.ops.append(["bus_mute", u.reg_read(DX)]),
        }.items():
            self.hook(self.rq(slot), cb)
        for addr, cb in {
            0x4f0bb0: self.new,
            0x4f0e20: lambda u: self.ops.append(["add", u.reg_read(DX)]),
            0x4f0610: self.save,
            0x3b7860: self.drop,
            0x3d9e40: lambda u: self.ops.append(["disable"]),
            0x4bf000: lambda u: self.ops.append(["hidden", u.reg_read(SI)]),
            0x3d7270: lambda u: self.ops.append(["pause"]),
            0x516450: lambda u: self.ticks,
            0x46aa50: lambda u: self.ticks,
            0x3d61a0: lambda u: self.ops.append(["inject", u.reg_read(SI), u.reg_read(DX)]),
            0x3d68b0: lambda u: self.ops.append(["next"]),
            0x3d6a40: lambda u: self.ops.append(["first"]),
            0x406a50: lambda u: 0,
            0x4dd070: lambda u: 1,
        }.items():
            self.hook(addr, cb)

    def new(self, u):
        self.ops.append(["new", u.reg_read(SI), u.reg_read(DX), u.reg_read(CX)])
        self.wr(u.reg_read(DI), bytes(0x1500))
        return u.reg_read(DI)

    def drop(self, u):
        if self.rq(u.reg_read(DI)) != 1 << 63:
            self.ops.append(["drop"])

    def save(self, u):
        self.ops.append(["save", self.rust_string(u.reg_read(SI))])
        if not self.error:
            return 0
        # Layout from 0x4f0610 returning FileAccess.get_error() == 13.
        text = b"ERR_FILE_CANT_WRITE"
        s, holder, err = self.alloc(len(text)), self.alloc(24), self.alloc(24)
        self.wr(s, text)
        self.wr(holder, struct.pack("<3Q", len(text), s, len(text)))
        self.wr(err, struct.pack("<3Q", holder, 0x96a580, 40))
        return err + 1

    def state(self):
        return dict(active=self.u32(self.me + 0x15c8), countdown=self.u32(self.me + 0x15cc),
                    target=self.u32(self.me + 0x16fc),
                    writer=self.rq(self.me + 0xc8) != 1 << 63,
                    summary=bool(self.rd(self.me + 0x1702, 1)[0]), ops=self.ops)

    def button(self, name):
        ptr = self.alloc(len(name))
        self.wr(ptr, name.encode())
        self.invoke(0x3b0830, self.me, ptr, len(name))
        return self.state()


def run(name, tick, clips, steps, muted=False, error=False):
    e = Video(tick, clips, muted, error)
    button = e.button(name)
    frames = []
    for i, (now, player, waiting) in enumerate(steps):
        e.wq(e.ticks + 0x58, now)
        e.wq(e.player + 0x58, player)
        result = e.frame((100, i), waiting)
        frames.append(dict(tick=now, player=player, waiting=waiting, expires=result["expires"],
                           **e.state()))
    return dict(name=name, tick=tick, clips=clips, muted=muted, error=error,
                platform=e.platform, pictures=e.pictures, second=e.second, missing=False,
                button=button, frames=frames, logs=e.logs())


def rows():
    clips = [100, 105, 180]
    return [
        run("save_clip", 100, clips, [(100, 97, True), (104, 103, False),
                                     (105, 104, False), (106, 105, False)]),
        run("save_clip", 105, clips, [(181, 170, False)], muted=True, error=True),
        run("save_clip", 180, clips, []),
        run("save_summary", 105, clips, [(80, 80, True), (80, 80, True), (80, 80, False),
                                        (160, 160, False), (160, 160, False),
                                        (180, 180, False), (180, 180, False), (181, 181, False)]),
        run("save_summary", 100, clips, [(180, 170, False), (181, 170, False)], error=True),
        run("save_summary", 100, [], []),
    ]


if __name__ == "__main__":
    write = fixture_mode(__doc__)
    jsonl(OUT, rows(), write)
