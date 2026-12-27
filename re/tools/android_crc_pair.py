#!/usr/bin/env python3
"""Run Android ARM64 replay CRC updates, retaining the wrapper and real scalar body.

The reader supplies an in-memory gzip with two events. The recorder receives the
decoded vector. Stop at PackedArray::from_iter. Godot, time and file access are
simulated; both replay codecs execute in the guest.
"""

import argparse
from hashlib import sha256
import gzip
from pathlib import Path
import struct
import subprocess
import zlib

from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    arm64_const as arm,
)

from android_grid import eq, pack
from crossarch_emu import MAGIC
from android_reader_unwind import DATA, HANDLE, PATH, Reader
from v3_gap_b6_backend_drop import disasm_arm64, resolve_arm64_call

CRC = "flate2::crc::Crc::update"
HASH = "crc32fast::Hasher::update"
TABLE = "crc32fast::table::CRC32_TABLE"
BASE = "crc32fast::baseline::update_fast_16"
SIMD = "crc32fast::specialized::aarch64::State::update"
PLAIN = gzip.decompress(DATA)
SIZES = (*range(193), 255, 256, 257, 511, 512, 513, 1024, 4096)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def addresses(vm):
    # Include read-only data as well as the code in android_grid.symbols.
    out = subprocess.check_output(["nm", "-nSC", "--defined-only", vm.so], text=True)
    require(Path(vm.so).read_bytes() == vm.data, "library changed")
    for s in out.splitlines():
        parts = s.split(maxsplit=3)
        if len(parts) == 4 and parts[2] in "trTR" and int(parts[1], 16):
            a, n, _, name = parts
            yield int(a, 16), int(n, 16), name


def direct_branch(pc, dest, link=False):
    delta = dest - pc
    require(-(1 << 27) <= delta < 1 << 27 and delta % 4 == 0, "imm26")
    code = 0x94000000 if link else 0x14000000
    return struct.pack("<I", code | (delta // 4 & 0x3FFFFFF))


def table_load(pc, table):
    # adrp x8, page; add x8, x8, pageoff
    pages = (table >> 12) - (pc >> 12)
    require(-(1 << 20) <= pages < 1 << 20, "adrp delta")
    adrp = 0x90000008 | ((pages & 3) << 29) | ((pages >> 2 & 0x7FFFF) << 5)
    return struct.pack("<II", adrp, 0x91000108 | ((table & 0xFFF) << 10))


class Replay(Reader):
    def __init__(self, path, previous=False):
        super().__init__(path)
        self.legacy = previous
        self.symbols = list(addresses(self))
        self.crc = self.one(CRC, 116 if previous else 16)
        self.table = self.one(TABLE, 16384)
        self.update = self.one(BASE, 1396) if previous else self.one(HASH, 1148)
        if not path:
            eq((self.crc, self.update, self.table), (0x6B9338, 0x6C13EC, 0x2270C0))
        self.inner = []
        self.uc.hook_add(UC_HOOK_CODE, self.enter, begin=self.update, end=self.update)
        self.return_sites = set()
        self.writing = False

    def one(self, key, size):
        [(pc, n)] = [
            (a, n)
            for a, n, s in self.symbols
            if s.replace("<", "").replace(">", "") == key
        ]
        require(n == size, f"{key} length {n}, expected {size}")
        return pc

    def scalar(self, reference=None):
        table = self.rd(self.table, 16384)
        eq(
            sha256(table).hexdigest(),
            "4edf2fbc413592647d1ab9b9886c6276ecbd09984e225249efb0d92a233be70c",
        )
        if reference:
            require(table == reference.rd(reference.table, 16384), "CRC table")
        if self.legacy:
            # The older player checks byte +12 before taking one of two paths.
            eq(
                self.rd(self.crc + 0x40, 4),
                direct_branch(self.crc + 0x40, self.one(SIMD, 124), True),
            )
            eq(
                self.rd(self.crc + 0x60, 4),
                direct_branch(self.crc + 0x60, self.update, True),
            )
            return
        code = bytearray(self.rd(self.crc, 16) + self.rd(self.update, 1148))
        eq(code[12:16], direct_branch(self.crc + 12, self.update))
        # Only the outer tail branch and two full-address table loads may relocate.
        for offset in [0x38, 0x430]:
            eq(
                code[16 + offset : 24 + offset],
                table_load(self.update + offset, self.table),
            )
        self.code = bytes(code)
        if reference:
            expected = bytearray(reference.code)
            for start, size in [(12, 4), (16 + 0x38, 8), (16 + 0x430, 8)]:
                expected[start : start + size] = code[start : start + size]
            require(code == expected, "unexpected scalar body difference")
            print(
                sum(a == b for a, b in zip(code, reference.code)),
                "/",
                len(code),
                "identical bytes",
            )
        print(f"{self.crc:#x} -> {self.update:#x}, table {self.table:#x}")

    def enter(self, u, pc, *_):
        self.inner.append(u.reg_read(arm.UC_ARM64_REG_X30))

    def before_crc(self, u, pc, *_):
        lr = u.reg_read(arm.UC_ARM64_REG_X30)
        eq(self.rd(lr - 4, 4), direct_branch(lr - 4, pc, True))
        ptr, buf, size = map(self.reg, range(3))
        require(size <= len(PLAIN), "unexpected CRC input")
        self.state(ptr, self.total)
        self.total += self.rd(buf, size)
        self.calls_seen.append((ptr, lr, size))
        if lr not in self.return_sites:
            u.hook_add(UC_HOOK_CODE, self.after_crc, begin=lr, end=lr)
            self.return_sites.add(lr)

    def after_crc(self, u, pc, *_):
        ptr, lr, _ = self.calls_seen[-1]
        eq(pc, lr)
        self.state(ptr, self.total)
        self.returns.append(pc)

    def state(self, ptr, text):
        eq(
            struct.unpack("<QI4xI", self.rd(ptr, 20)),
            (len(text), zlib.crc32(text), len(text)),
        )

    def verify_calls(self, sizes, expected):
        eq(self.total, PLAIN)
        eq([n for _, _, n in self.calls_seen], sizes)
        [(_, lr)] = {(ptr, lr) for ptr, lr, _ in self.calls_seen}
        eq(self.returns, [lr] * len(sizes))
        eq(self.inner, [self.crc + 0x64 if self.legacy else lr] * len(sizes))
        if expected:
            eq(lr - 4, expected)
        print(f"{lr - 4:#x} -> {self.crc:#x}", sizes)
        self.inner.clear()
        self.calls_seen.clear()
        self.returns.clear()
        self.total = b""

    def intercept(self, u, pc, *_):
        if not self.writing:
            return super().intercept(u, pc)
        key = self.hooks[pc]
        x0, x1, x2, x8 = map(self.reg, (0, 1, 2, 8))
        result = 0
        if key == "now":
            result = 123
            u.reg_write(arm.UC_ARM64_REG_X1, 0)
        elif key == "open":
            if self.legacy:
                eq((x2, x1), (2, len(PATH)))
                eq(self.rd(x0, x1), PATH)
            else:
                eq((x1, self.rq(x0 + 16)), (2, len(PATH)))
                eq(self.rd(self.rq(x0 + 8), len(PATH)), PATH)
            self.wr(x8, pack(1) + HANDLE)
        elif key == "make_dir_recursive_absolute":
            eq((x1, self.rd(x0, 15)), (15, b"user://replays/"))
        elif key == "is_initialized":
            result = 1
        else:
            raise AssertionError(key)
        self.steps.append(key)
        u.reg_write(arm.UC_ARM64_REG_X0, result)
        u.reg_write(arm.UC_ARM64_REG_PC, u.reg_read(arm.UC_ARM64_REG_X30))

    def roundtrip(self, original=False):
        self.total = b""
        self.calls_seen, self.returns, self.steps = [], [], []
        hook = self.uc.hook_add(
            UC_HOOK_CODE, self.before_crc, begin=self.crc, end=self.crc
        )
        self.run(previous=False, inject=False)
        self.verify_calls([32, 32, 53, 0], 0x46F05C if original else None)
        self.writing = True
        # Resolve only the direct time, Godot and packed-array calls used by save_game.
        names = {a: s for a, _, s in self.symbols}
        [(save, n)] = [
            (a, n)
            for a, n, s in self.symbols
            if "::GraphwarGameRecorder" in s
            and s.split("::<")[0].endswith("::save_game")
        ]
        sites = []
        for i in disasm_arm64(self.rd(save, n), save):
            addr = resolve_arm64_call(i)
            name = names.get(addr, "")
            if i.mnemonic != "bl":
                continue
            if "PackedArray" in name and "::from_iter" in name:
                sites.append(addr)
            elif addr not in self.hooks and any(
                part in name
                for part in (
                    "::SystemTime>::now",
                    "::make_dir_recursive_absolute",
                    "::is_initialized",
                    "::FileAccess>::open",
                )
            ):
                self.hooks[addr] = name.split("::<")[0].split("::")[-1]
                self.uc.hook_add(UC_HOOK_CODE, self.intercept, begin=addr, end=addr)
        [stop] = sites
        rec = self.alloc(96)
        self.wr(rec, self.published)
        self.call(save, (rec,), stop_at=stop, max_steps=5_000_000)
        eq(self.uc.reg_read(arm.UC_ARM64_REG_PC), stop)
        eq(
            self.steps,
            [
                "is_initialized",
                "make_dir_recursive_absolute",
                "now",
                "is_initialized",
                "open",
            ]
            if self.legacy
            else ["make_dir_recursive_absolute", "now", "open"],
        )
        self.verify_calls([117], 0x3D8714 if original else None)
        self.uc.hook_del(hook)
        base, cursor, cap, end = struct.unpack("<4Q", self.rd(self.reg(0), 32))
        require(
            base == cursor and end - cursor == 93 and 93 <= cap < 4096, "packed vector"
        )
        data = self.rd(cursor, end - cursor)
        eq(gzip.decompress(data), PLAIN)
        eq(
            sha256(data).hexdigest(),
            "c91b4fa5809ccd63f1b0a2dc51605f0d1ac58334b3c3e0b72eb78de9d598c5cc",
        )
        print("gzip", len(data), sha256(data).hexdigest())
        return data

    def boundaries(self):
        # A valid zero selector also keeps the previous player on its scalar path.
        ptr, buf = self.alloc(48) + 8, self.alloc(max(SIZES) + 16)
        pattern = bytes((i * 193 + i // 7) & 255 for i in range(max(SIZES) + 16))
        self.wr(buf, pattern)
        amount, seed = 0x1FFFFFFFE, 0x12345678

        def receiver():
            return (
                b"?" * 8
                + struct.pack("<QI4xI", amount, seed, amount & 0xFFFFFFFF)
                + b"!" * 20
            )

        self.wr(ptr - 8, receiver())
        reads, writes = [], []

        def observe(u, access, a, size, value, out):
            out.append((a - ptr, size))

        for access, out in [(UC_HOOK_MEM_READ, reads), (UC_HOOK_MEM_WRITE, writes)]:
            self.uc.hook_add(access, observe, out, begin=ptr - 8, end=ptr + 39)
        for n in SIZES:
            offset = n % 16
            self.call(self.crc, (ptr, buf + offset, n), max_steps=100_000)
            seed = zlib.crc32(pattern[offset : offset + n], seed)
            amount += n
            eq(self.rd(ptr - 8, 48), receiver())
            eq(reads, [(16, 4), (0, 8)] + ([(12, 1)] if self.legacy else []) + [(8, 4)])
            eq(writes, [(16, 4), (0, 8), (8, 4)])
            eq(self.inner, [self.crc + 0x64 if self.legacy else MAGIC])
            self.inner.clear()
            reads.clear()
            writes.clear()
        eq(self.rd(buf, len(pattern)), pattern)
        print(
            "previous" if self.legacy else "scalar", len(SIZES), hex(amount), hex(seed)
        )
        return amount, seed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument(
        "--previous", type=Path, help="also require the older ARM dispatch profile"
    )
    args = parser.parse_args()
    if args.previous and args.player.samefile(args.previous):
        parser.error("different roles need different images")
    ref = Replay(None)
    ref.scalar()
    packed = ref.roundtrip(original=True)
    expected = ref.boundaries()
    for p in [args.player] + ([args.previous] if args.previous else []):
        vm = Replay(p, p == args.previous)
        vm.scalar(ref)
        eq(vm.roundtrip(), packed)
        eq(vm.boundaries(), expected)


if __name__ == "__main__":
    main()
