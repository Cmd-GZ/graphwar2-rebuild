#!/usr/bin/env python3
"""Run the macOS 2.0.60 replay gzip blocks and trace both CRC state layouts.

Execute the original encoder after JSONL serialization and the original decoder
before JSON parsing. Substitute memory imports and Intel's CPU feature cache.
"""

import argparse
from collections import Counter
import gzip
from hashlib import sha256
from pathlib import Path
import struct
import zlib

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, arm64_const as arm, x86_const as x86

from itch_reference import DYLIB, MAC, require
from macos_machine import MachMachine, STACK, mac_imports
from macos_symbols import Mach, slices

ROW = b'{"event":{"Tick":{"current_tick":5}},"tick":7}\n'
# Repetition count: (compressed size, SHA-256, decoder CRC update lengths).
CASES = {
    1: (
        56,
        "e1eaaf2d723416bd27fb79d1b4dc0d4059157ac4766c47510fe7dd05648a1ede",
        [32, 15, 0],
    ),
    4: (
        74,
        "b596b792d612864d652a300824b9b0de91ba374d653f2a92b65a2f565947c3a7",
        [32, 32, 64, 60, 0],
    ),
    128: (
        98,
        "b6bcb1c72b4f3469fe61d3f956d6a86e0050f3e6594c2e3fd87a1f7c221f4341",
        [32, 32, 64, 128, 256, 512, 1024, 2048, 1920, 0],
    ),
}
S = STACK - 4096
CACHE = 0x7CB888
TABLES = {"x86_64": 0x688290, "arm64": 0x5BBBC8}


class Codec(MachMachine):
    def __init__(self, image, mode):
        super().__init__(image)
        mac_imports(self)
        self.mode = mode
        self.calls = Counter()
        self.trace = []
        one = image.one
        save = one(
            "<graphwarrust::graphwar_game_recorder::GraphwarGameRecorder>::save_game"
        )
        load = one(
            "<graphwarrust::graphwar_replay_reader::GraphwarReplayReader>::load_game"
        )
        self.wrapper = one("<flate2::crc::Crc>::update")
        self.inner = one("<crc32fast::Hasher>::update")
        self.encode = one("miniz_oxide::deflate::stream::deflate")
        self.decode = one("miniz_oxide::inflate::stream::inflate")
        if self.arm:
            require(
                (save, load, self.wrapper, self.inner)
                == (0xEFC0C, 0xBACCC, 0x349E7C, 0x3522D4),
                "arm64 symbols",
            )
            self.returns = (0xF01AC, 0x10E5F0)
            paths = [0x352390, 0x35274C]  # 64-byte blocks and individual tail bytes.
        else:
            require(
                (save, load, self.wrapper, self.inner)
                == (0x4CC00, 0x92120, 0x3C1CB0, 0x3CBBD0),
                "Intel symbols",
            )
            self.returns = (0x4D34D, 0xD9409)
            new = one("<crc32fast::Hasher>::new")
            require(
                new == 0x3CBB80 and self.rd(new + 3, 3) == b"\x48\x8d\x0d", "cache LEA"
            )
            require(
                new + 10 + struct.unpack("<i", self.rd(new + 6, 4))[0] == CACHE,
                "cache target",
            )
            self.wq(CACHE, 1 << mode)
            self.scalar = one("crc32fast::baseline::update_fast_16")
            self.simd = one("crc32fast::specialized::pclmulqdq::calculate")
            paths = [self.scalar, self.simd, 0x3CC0C4]  # First PCLMULQDQ in the loop.
        for pc in (
            self.wrapper,
            self.inner,
            self.encode,
            self.decode,
            *self.returns,
            *paths,
        ):
            self.uc.hook_add(UC_HOOK_CODE, self.watch, begin=pc, end=pc)

        self.reads = Counter()
        table = TABLES[image.arch]

        def read(_, access, p, width, *args):
            require(width == 4 and p % 4 == 0, "CRC table word")
            self.reads[(p - table) // 1024] += 1

        self.uc.hook_add(UC_HOOK_MEM_READ, read, begin=table, end=table + 16383)

    def state(self, ptr):
        if self.arm:
            count, crc, outer = struct.unpack("<QI4xI", self.rd(ptr, 20))
        else:
            tag, crc, count, outer = struct.unpack("<IIQI", self.rd(ptr, 20))
            require(tag == self.mode, "Intel dispatch tag")
        return count, crc, outer

    def watch(self, uc, pc, *_):
        self.calls[pc] += 1
        if pc in (self.wrapper, self.inner):
            p, buf, n = (uc.reg_read(r) for r in self.args[:3])
            require(n <= len(ROW) * max(CASES), "oversized CRC buffer")
            self.trace.append((pc, p, self.state(p), self.rd(buf, n)))
        elif pc in self.returns:
            p = self.trace[-1][1]
            self.trace.append((pc, p, self.state(p), b""))

    def block(self, start, stop):
        self.reads.clear()
        self.trace.clear()
        self.calls.clear()
        self.uc.reg_write(self.sp, S)
        # The next invocation may revisit a prior stop as a regular branch.
        self.uc.ctl_flush_tb()
        self.uc.emu_start(start, stop, count=5_000_000)
        require(
            self.uc.reg_read(self.pc) == stop and self.uc.reg_read(self.sp) == S,
            hex(start),
        )

    def verify(self, plain, lengths, writing):
        require(
            self.calls[self.encode if writing else self.decode] > 0,
            "miniz_oxide not reached",
        )
        require(len(self.trace) == 3 * len(lengths), "CRC call count")
        ptr = self.trace[0][1]
        count = crc = 0
        for i, n in enumerate(lengths):
            part = plain[count : count + n]
            a, b, c = self.trace[3 * i : 3 * i + 3]
            require(a == (self.wrapper, ptr, (count, crc, count), part), "Crc entry")
            require(
                b == (self.inner, ptr, (count, crc, count + n), part), "Hasher entry"
            )
            count += n
            crc = zlib.crc32(part, crc)
            require(
                c == (self.returns[0 if writing else 1], ptr, (count, crc, count), b""),
                "CRC return",
            )
        require(count == len(plain), "input length")
        # Each full 64-byte block visits all sixteen subtables. Vector tails
        # shorter than a block go through the one-byte scalar loop.
        words = [n % 16 if self.mode and n >= 128 else n for n in lengths]
        bulk = 4 * sum(n // 64 for n in words)
        expected = Counter({i: bulk for i in range(16)})
        expected[0] += sum(n % 64 for n in words)
        require(self.reads == expected, f"table reads {self.reads} vs {expected}")
        if self.arm:
            require(
                self.calls[0x352390] == sum(n // 64 for n in lengths), "arm64 blocks"
            )
            require(self.calls[0x35274C] == sum(n % 64 for n in lengths), "arm64 tail")
        else:
            require(
                self.calls[self.simd] == self.mode * len(lengths), "Intel dispatcher"
            )
            require(
                self.calls[0x3CC0C4]
                == self.mode * sum(n // 64 - 1 for n in lengths if n >= 128),
                "Intel fold",
            )
            scalar = sum(not self.mode or n < 128 or n % 16 != 0 for n in lengths)
            require(self.calls[self.scalar] == scalar, "Intel scalar")

    def rollover(self):
        # Distinguish the outer 32-bit count from the inner 64-bit count.
        initial, seed = 0x1FFFFFFFF, 0x12345678
        data = (ROW * 3)[:129]
        ptr, buf = self.alloc(56) + 16, self.alloc(len(data))
        self.wr(buf, data)
        self.wr(ptr - 16, b"!" * 56)
        if self.arm:
            self.wr(ptr, struct.pack("<QI", initial, seed))
        else:
            self.wr(ptr, struct.pack("<IIQ", self.mode, seed, initial))
        self.wr(ptr + 16, struct.pack("<I", initial & 0xFFFFFFFF))
        self.invoke(self.wrapper, ptr, buf, len(data))
        require(
            self.state(ptr) == (0x200000080, zlib.crc32(data, seed), 128),
            "counter rollover",
        )
        require(
            self.rd(ptr - 16, 16) == b"!" * 16 and self.rd(ptr + 20, 20) == b"!" * 20,
            "guards",
        )
        if self.arm:
            require(self.rd(ptr + 12, 4) == b"!!!!", "arm64 padding")
        return self.state(ptr)

    def write_gzip(self, data):
        p = self.alloc(len(data))
        self.wr(p, data)
        self.wr(S, bytes(1024))
        reg = self.uc.reg_write
        if self.arm:
            reg(arm.UC_ARM64_REG_X29, S + 0x220)
            reg(arm.UC_ARM64_REG_X23, p)
            reg(arm.UC_ARM64_REG_X24, len(data))
            self.block(0xEFF98, 0xF0300)
            output = (arm.UC_ARM64_REG_X21, arm.UC_ARM64_REG_X20, arm.UC_ARM64_REG_X24)
        else:
            bp = S + 0x200
            reg(x86.UC_X86_REG_RBP, bp)
            self.wq(bp - 0x40, p)
            self.wq(bp - 0x48, len(data))
            self.block(0x4D036, 0x4D4BA)
            output = (x86.UC_X86_REG_R14, x86.UC_X86_REG_RBX, x86.UC_X86_REG_R15)
        self.verify(data, [len(data)], True)
        cap, ptr, size = map(self.uc.reg_read, output)
        require(0 < size <= cap < 4096, "encoder output")
        packed = self.rd(ptr, size)
        require(gzip.decompress(packed) == data, "host decode")
        return packed

    def read_gzip(self, packed, data, lengths, flip=0):
        # Flip one bit in the CRC or the uncompressed size of a temporary trailer.
        buf = bytearray(packed)
        if flip:
            buf[-flip] ^= 1
        p = self.alloc(len(buf))
        self.wr(p, bytes(buf))
        self.wr(S, bytes(1024))
        reg = self.uc.reg_write
        if self.arm:
            reg(arm.UC_ARM64_REG_X29, S + 0x330)
            reg(arm.UC_ARM64_REG_X25, S + 0x60)
            reg(arm.UC_ARM64_REG_X23, p)
            reg(arm.UC_ARM64_REG_X22, len(buf))
            self.block(0xBADBC, 0xBAE44)
            out = S + 0x138
            branch, steps, target = 0xBAE44, 1, 0xBAE48 if flip else 0xBAF88
        else:
            bp = S + 0x320
            reg(x86.UC_X86_REG_RBP, bp)
            reg(x86.UC_X86_REG_RBX, p)
            reg(x86.UC_X86_REG_R15, len(buf))
            self.block(0x9227A, 0x92338)
            out = bp - 0x80
            branch, steps, target = 0x92338, 2, 0x92341 if flip else 0x923CF
        self.verify(data, lengths, False)
        # A complete text buffer may remain even when append_to_string returns Err.
        cap, ptr, size = struct.unpack("<3Q", self.rd(out, 24))
        require(len(data) == size <= cap and self.rd(ptr, size) == data, "decoded text")
        require(self.uc.reg_read(self.result) == int(bool(flip)), "decoder Result")
        self.uc.emu_start(branch, target, count=steps)
        require(self.uc.reg_read(self.pc) == target, "reader branch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--library", type=Path, default=MAC / DYLIB)
    args = parser.parse_args()
    require(__debug__, "Mach helpers require Python without -O")
    baseline = {}
    tables = []
    for name, data in slices(args.library).items():
        image = Mach(name, data, extra_crates=(b"crc32fast", b"flate2", b"miniz_oxide"))
        offset = TABLES[name]
        tables.append(data[offset : offset + 16384])
        for mode in [None] if name == "arm64" else [0, 1]:
            vm = Codec(image, mode)
            route = "tables" if vm.arm else ("pclmul" if mode else "scalar")
            print(name, route, "rollover", vm.rollover())
            for repeats, (size, digest, lengths) in CASES.items():
                plain = ROW * repeats
                packed = vm.write_gzip(plain)
                require(
                    (len(packed), sha256(packed).hexdigest()) == (size, digest),
                    "gzip differs",
                )
                require(
                    baseline.setdefault(repeats, packed) == packed,
                    "cross-path comparison",
                )
                vm.read_gzip(packed, plain, lengths)
                if repeats == 1:
                    for flip in (8, 4):
                        vm.read_gzip(packed, plain, lengths, flip)
                print(name, route, len(plain), "->", size, "read", lengths, digest)
            print(name, route, "rejected changed CRC and changed length")
    require(len(tables) == 2 and tables[0] == tables[1], "table bytes")
    require(
        sha256(tables[0]).hexdigest()
        == "4edf2fbc413592647d1ab9b9886c6276ecbd09984e225249efb0d92a233be70c",
        "table digest",
    )


if __name__ == "__main__":
    main()
