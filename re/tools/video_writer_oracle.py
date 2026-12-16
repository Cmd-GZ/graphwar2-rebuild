#!/usr/bin/env python3
"""Run Linux 2.0.60 GraphwarVideoWriter, OpenH264 and minimp4 in Unicorn.

Only synthetic pixels enter the original. FileAccess, clock, CPU affinity,
diagnostic formatting and synchronization are emulated. No game files are
written. Use --compare DIR to compare all original bytes to a local Rust run.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import struct
import zlib

from unicorn.x86_const import (
    UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX,
    UC_X86_REG_RCX as CX, UC_X86_REG_R8 as R8,
)

from linux_oracle import LinuxOracle, ROOT, jsonl

OUT = ROOT / "fixtures/video_writer_truth.jsonl"


def fingerprint(data):
    return [len(data), zlib.crc32(data), sha256(data).hexdigest()]


class Writer(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.writer = self.alloc(0x1500)
        self.times = []
        self.padded = []
        self.mp4 = None
        self.open_error = self.write_error = 0
        callbacks = {
            "strlen": lambda u: len(self.cstring(u.reg_read(DI))),
            "strncpy": self.strncpy,
            "memchr": self.memchr,
            "vsnprintf": self.vsnprintf,
            "sched_getaffinity": self.affinity,
            "__sched_cpucount": lambda _: 1,
            "pthread_mutex_init": lambda _: 0,
            "pthread_mutex_destroy": lambda _: 0,
            "gettimeofday": self.clock,
        }
        for addr, name in list(self.imports.items()):
            if name in callbacks:
                del self.imports[addr]
                self.hook(addr, callbacks[name])
        for addr in (0x6e0c80, 0x6e0d40):
            self.trace(addr, self.rgb)
        self.trace(0x485e80, lambda u, _: self.times.append(u.reg_read(CX)))
        self.hook(0x3eaff0, self.file_open)
        self.hook(0x506280, self.packed_array)
        for addr in (0x4076e0, self.rq(0x9baf18), self.rq(0x9ba920)):
            self.hook(addr, lambda _: 0)
        self.hook(self.rq(0x9bc2b0), lambda _: self.write_error)
        self.hook(self.rq(0x9bc2c0), lambda _: self.open_error)

    def cstring(self, ptr, limit=4096):
        for i in range(limit):
            if self.rd(ptr + i, 1) == b"\0":
                return self.rd(ptr, i)
        return self.rd(ptr, limit)

    def strncpy(self, u):
        dest, n = u.reg_read(DI), u.reg_read(DX)
        self.wr(dest, self.cstring(u.reg_read(SI), n).ljust(n, b"\0"))
        return dest

    def memchr(self, u):
        p = u.reg_read(DI)
        i = self.rd(p, u.reg_read(DX)).find(u.reg_read(SI) & 255)
        return p + i if i >= 0 else 0

    def vsnprintf(self, u):
        if u.reg_read(SI):
            self.wr(u.reg_read(DI), b"\0")
        return 0

    def affinity(self, u):
        self.wr(u.reg_read(DX), b"\1".ljust(u.reg_read(SI), b"\0"))
        return 0

    def clock(self, u):
        self.wr(u.reg_read(DI), struct.pack("<QQ", 1735689600, 0))
        return 0

    def rgb(self, u, _):
        pixels = self.rd(u.reg_read(SI), u.reg_read(DX))
        self.padded.append([u.reg_read(CX), u.reg_read(R8), *fingerprint(pixels)])

    def file_open(self, u):
        assert u.reg_read(DX) == 2  # WRITE
        out = u.reg_read(DI)
        self.wr(out, struct.pack("<3Q", int(not self.open_error), 0, 0))
        return out

    def packed_array(self, u):
        out, it = u.reg_read(DI), u.reg_read(SI)
        start, end = self.rq(it + 8), self.rq(it + 24)
        assert self.mp4 is None and 0 < end - start < 100_000
        self.mp4 = self.rd(start, end - start)
        self.wr(out, bytes(16))
        return out

    def vec(self, data):
        buf, vec = self.alloc(len(data)), self.alloc(24)
        self.wr(buf, data)
        self.wr(vec, struct.pack("<3Q", len(data), buf, len(data)))
        return vec

    def run_case(self, name, w, h, formats, summary=False, error=None, compare=None):
        self.invoke_sparse(0x4f0bb0, self.writer, w, h, int(summary))
        header = struct.unpack("<QI4xQ4IB", self.rd(self.writer + 0x14d0, 41))
        assert header[2:5] == (0, w, h) and header[7] == summary
        stamps = []
        planes = []
        for k, fmt in enumerate(formats):
            pixels = bytes((i * 37 + 11 + 17 * k) & 255 for i in range(w * h * (4 if fmt == 5 else 3)))
            self.invoke_sparse(0x4f0e20, self.writer, self.vec(pixels), fmt)
            stamps.append(self.rq(self.writer + 0x14e0))
            planes.append(fingerprint(self.rd(self.rq(self.writer + 32), self.rq(self.writer + 40))))
        cap, ptr, size = struct.unpack("<3Q", self.rd(self.writer, 24))
        assert size <= cap
        h264 = self.rd(ptr, size) if size else b""
        if error == "open":
            self.open_error = 12
        if error == "write":
            self.write_error = 13
        err = self.invoke_sparse(0x4f0610, self.writer, self.vec(b"/test.mp4"))
        assert bool(err) == bool(error) and (self.mp4 is None) == (error == "open")
        message = None
        if err:
            string = self.rq(err - 1)
            message = self.rd(self.rq(string + 8), self.rq(string + 16)).decode()
        if compare:
            for ext, data in (("h264", h264), ("mp4", self.mp4)):
                path = compare / f"{name}.{ext}"
                if data is None:
                    assert not path.exists(), path
                elif data != path.read_bytes():
                    raise SystemExit(f"{path} differs from the Linux writer")
        return dict(name=name, width=w, height=h, formats=formats, summary=summary,
                    duration_ns=header[1], dims=header[5:7], padded=self.padded, yuv=planes,
                    encode_at=self.times, after_ms=stamps, h264=fingerprint(h264),
                    mp4=fingerprint(self.mp4) if self.mp4 else None, error=message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--write", action="store_true")
    modes.add_argument("--check", action="store_true")
    parser.add_argument("--compare", type=Path, metavar="DIR")
    args = parser.parse_args()
    cases = [
        ("rgb", 32, 32, [4, 4, 4]),
        ("odd", 31, 31, [5, 5]),
        ("right", 31, 32, [4, 4]),
        ("bottom", 32, 31, [5, 5]),
        ("mixed", 37, 25, [5, 4, 5]),
        ("summary", 32, 32, [4, 4], True),
        ("tiny", 4, 4, [5]),
        ("empty", 32, 32, []),
        ("unsupported", 32, 32, [7]),
        ("open_error", 32, 32, [4], False, "open"),
        ("write_error", 32, 32, [4], False, "write"),
    ]
    rows = [Writer().run_case(*case, compare=args.compare) for case in cases]
    jsonl(OUT, rows, args.write)


if __name__ == "__main__":
    main()
