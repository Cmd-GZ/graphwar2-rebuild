#!/usr/bin/env python3
"""Run 2.0.60 frame submission on macOS x86_64, arm64 and Windows x64.

Execute each original process fragment from its Image RTTI check to the
return from add_frame. Supply the image, packed storage, encoder result,
stream append and allocator. Run real copy, padding, RGB, YUV, clock and
cleanup code. Compare to a fresh run of the corresponding Linux cases.
No engine, codec, device, files written by guests, or panic unwinding.
"""

import argparse
from collections import Counter
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn import arm64_const as arm, x86_const as x86

from macos_machine import MachMachine, STACK, mac_imports
from macos_symbols import Mach, slices
from windows_machine import WindowsMachine
from windows_pe_check import DEFAULT_DLL
from itch_reference import MAC, DYLIB

try:
    from video_frame_owner import CASES, Case, Row, run as linux_run
    from screenshot_lifetime import REFERENCE
except ModuleNotFoundError as exc:
    if __name__ == "__main__":
        raise SystemExit(f"NOT RUN: {exc}") from exc
    raise

# In each pair the first location prepares the get_data RTTI site; the
# second is the return address of the add_frame call. Preferred addresses.
FRAGMENTS = {
    "x86_64": ((0x12E1E5, 0x12E284), (0x12E5FA, 0x12E69C)),
    "arm64": ((0x16F3A8, 0x16F418), (0x16F7C0, 0x16F830)),
    "windows": ((0x1801C6903, 0x1801C699B), (0x1801C6D04, 0x1801C6DA0)),
}
# Keep preferred VAs to disambiguate generic instantiations and aliases.
# Each entry also needs a matching name in the guest symbol table.
SITES = {
    "check_rtti": (0x697A0, 0x5A600, 0x180147240),
    "get_data": (0x4FFDA0, 0x469848, 0x181073AF0),
    "op_is_empty": (0x525810, 0x4633B4, 0x180E5E400),
    "ffi_index_const": (0x5258A0, 0x46345C, 0x180E5E590),
    "op_size": (0x5258E0, 0x4634A8, 0x180E5E6C0),
    "ffi_destroy": (0x5257D0, 0x463370, 0x180E5E3C0),
    "get_format": (0x4FF3A0, 0x469010, 0x1810691A0),
    "add_frame": (0xD78E0, 0x10D2A0, 0x180034640),
    "YUVBuffer": (0x352750, 0x2E7570, 0x18047AD70),
    "RgbSliceU8": (0x352BC0, 0x2E78F8, 0x1804798F0),
    "RgbaSliceU8": (0x352C80, 0x2E79B0, 0x180479CB0),
    "encode_at": (0x179800, 0xB3798, 0x180087330),
    "write_vec": (0x352D40, 0x2E7A68, 0x18047A770),
    "panic_bounds_check": (0x5B1CC0, 0x4E2B58, 0x18135F7BE),
    "assert_failed": (0x5B1AE4, 0x4E29D0, 0x18135499F),
    "__rust_alloc": (0x1963C0, 0x174070, 0x1801E3150),
    "__rust_dealloc": (0x1963D0, 0x174074, 0x1801E3160),
    "__rust_realloc": (0x1963E0, 0x174078, 0x1801E3170),
    "__rust_alloc_zeroed": (0x1963F0, 0x17407C, 0x1801E3180),
}


class Panic(Exception):
    pass


def words(*values):
    return pack("<" + "Q" * len(values), *values)


class Session:
    def __init__(self, arch, image=None):
        self.arch = arch
        self.win = arch == "windows"
        self.arm = arch == "arm64"
        column = ("x86_64", "arm64", "windows").index(arch)
        self.sites = {name: sites[column] for name, sites in SITES.items()}
        self.reads = (
            (0xD78F7, 0xD78FD),
            (0x10D2C4, 0x10D2C8),
            (0x180034656, 0x18003465D),
        )[column]
        if self.win:
            self.m = m = WindowsMachine()
            self.pc, self.sp, self.ret = (
                x86.UC_X86_REG_RIP,
                x86.UC_X86_REG_RSP,
                x86.UC_X86_REG_RAX,
            )
            self.args = m.ARGS
            self.base = m.SP - 8
            names = m.text
        else:
            self.m = m = MachMachine(image, lse=True)
            self.pc, self.sp, self.ret = m.pc, m.sp, m.result
            self.args = m.args
            self.base = STACK - 0x2000
            names = {}
            for name, addresses in image.names.items():
                for pc in addresses:
                    names.setdefault(pc, set()).add(name)
        self.writer = m.alloc(0x1800) + 0xC8
        self.packed = m.alloc(8192)
        self.stream = m.alloc(64)
        self.active = False
        for name, addr in self.sites.items():
            assert any(name in symbol for symbol in names[addr]), (
                arch,
                name,
                hex(addr),
                names[addr],
            )
            if name != "YUVBuffer":
                m.uc.hook_add(UC_HOOK_CODE, self.hook, name, begin=addr, end=addr)
        m.uc.hook_add(
            UC_HOOK_MEM_READ,
            self.dims,
            begin=self.writer + 0x14E8,
            end=self.writer + 0x14F7,
        )
        self.blocks = m.memory_imports() if self.win else mac_imports(m)

    def dims(self, uc, ty, address, size, value, data):
        if self.active:
            self.fields.append((uc.reg_read(self.pc), address - self.writer, size))

    def args_at(self, u):
        args = [u.reg_read(r) for r in self.args]
        if self.win:
            base = u.reg_read(self.sp) + 40
            args.extend((self.m.rq(base), self.m.rq(base + 8)))
        return args

    def caller(self, u):
        return (
            u.reg_read(arm.UC_ARM64_REG_LR)
            if self.arm
            else self.m.rq(u.reg_read(self.sp))
        )

    def returns(self, u, result=0):
        pc = self.caller(u)
        if not self.arm:
            u.reg_write(self.sp, u.reg_read(self.sp) + 8)
        u.reg_write(self.ret, result)
        u.reg_write(self.pc, pc)

    def location(self, addr):
        p, size, line, col = unpack("<QQII", self.m.rd(addr, 24))
        assert 0 < size <= 512
        return Path(self.m.rd(p, size).decode()).name, line, col

    def record(self, *args):
        self.ops.append(args)

    def hook(self, u, pc, size, op):
        if not self.active:
            return
        m = self.m
        a, b, c, d, e, f = self.args_at(u)[:6]
        if op.startswith("__rust_"):
            if op == "__rust_dealloc":
                assert c == 1 and self.blocks[a] == ((b, 1) if self.win else b)
                # Format 7 skips RGB construction. Read the final buffer at
                # release to verify padding even in that case.
                self.freed = m.rd(a, b)
                self.record("free", a == self.src, b)
            elif op == "__rust_realloc":
                assert c == 1 and self.blocks[a] == ((b, 1) if self.win else b)
                self.record("grow", a == self.src, b, d)
            else:
                self.record(op.removeprefix("__rust_"), a, b)
            return
        if op == "check_rtti":
            assert (a, c) == (self.image, 10)
            self.rtti.append(m.rd(b, c))
            self.returns(u)
        elif op == "get_data":
            out, image = (u.reg_read(arm.UC_ARM64_REG_X8), a) if self.arm else (a, b)
            assert image == self.image
            self.record("data")
            self.array = out
            m.wr(out, words(self.packed, 0xABCD))
            self.returns(u, out)
        elif op in ("op_is_empty", "ffi_index_const", "op_size", "ffi_destroy"):
            assert a == self.array and m.rq(a) == self.packed
            self.record(op)
            if op == "ffi_index_const":
                assert b == 0
                result = self.packed
            elif op == "ffi_destroy":
                m.wr(self.packed, b"\xcd" * len(self.pixels))
                result = 0
            else:
                result = len(self.pixels) if op == "op_size" else int(not self.pixels)
            self.returns(u, result)
        elif op == "get_format":
            assert a == self.image
            self.record("format")
            self.returns(u, self.case.fmt)
        elif op == "add_frame":
            assert (
                self.caller(u) == self.end
                and a == self.writer
                and c & 0xFFFF_FFFF == self.case.fmt
            )
            cap, p, n = unpack("<3Q", m.rd(b, 24))
            assert cap == n == len(self.pixels)
            if n:
                assert (
                    self.blocks[p] == ((n, 1) if self.win else n) and p != self.packed
                )
                assert m.rd(p, n) == self.pixels
                self.src = p
            else:
                assert p == 1
            self.record("add")
        elif op in ("RgbSliceU8", "RgbaSliceU8"):
            p, n, w, h = (a, b, c, d) if self.arm else (b, c, d, e)
            assert n <= 16384 and self.padded is None
            self.padded = m.rd(p, n)
            assert (self.src in self.blocks) == (p == self.src)
            self.record("slice", 4 if op == "RgbSliceU8" else 5, n, w, h, p == self.src)
        elif op == "encode_at":
            out, enc, yuv, t = (
                (u.reg_read(arm.UC_ARM64_REG_X8), a, b, c) if self.arm else (a, b, c, d)
            )
            assert enc == self.writer + 64 and yuv == self.writer + 24
            self.record("encode", t)
            self.planes.add(self.read_yuv())
            # Two different Rust niches. No real OpenH264 state is needed.
            ok, bad = (2**63 + 1, 2**63) if self.win else (2**64 - 2, 2**64 - 1)
            m.wr(out, words(ok if self.case.success else bad, self.stream, 0))
            self.returns(u, out)
        elif op == "write_vec":
            assert m.rq(a) == self.stream and b == self.writer
            self.record("write")
            self.returns(u)
        elif op == "panic_bounds_check":
            assert self.location(c) == ("graphwar_video_writer.rs", 125, 41), (
                self.location(c)
            )
            self.record("bounds", a, b)
            raise Panic("bounds")
        elif op == "assert_failed":
            assert self.location(f) == (
                "rgb.rs",
                178 if self.case.fmt == 4 else 179,
                1,
            ), self.location(f)
            self.record("assert", m.rq(b), m.rq(c))
            raise Panic("assert")
        else:
            raise AssertionError(op)

    def read_yuv(self):
        n = self.m.rq(self.writer + 40)
        assert n == self.yuv_len
        return self.m.rd(self.m.rq(self.writer + 32), n) if n else b""

    def fire(self, case, summary):
        self.active = False
        m, u, w = self.m, self.m.uc, self.writer
        self.case = case
        self.pixels = case.pixels
        self.ops = []
        self.fields = []
        self.freed = b""
        self.rtti = []
        self.planes = set()
        self.padded = self.src = None
        self.array = None
        m.wr(w, words(0, 1, 0))
        fw = case.width + case.width % 2
        fh = case.height + case.height % 2
        self.yuv_len = fw * fh * 3 // 2
        if self.arm:
            u.reg_write(arm.UC_ARM64_REG_X8, w + 24)
            m.invoke(self.sites["YUVBuffer"], fw, fh)
        else:
            m.invoke(self.sites["YUVBuffer"], w + 24, fw, fh)
        assert self.read_yuv() == bytes(self.yuv_len)
        m.wr(w + 0x14D0, pack("<QI4xQ", 0, 500000000 if summary else 16666667, 0))
        m.wr(w + 0x14E8, pack("<4IB", case.width, case.height, fw, fh, summary))
        m.wr(self.packed, self.pixels)
        before = self.blocks.copy()
        # Start inside process with the writer and Image in their live slots.
        base = self.base
        u.reg_write(self.sp, base)
        if self.win:
            u.reg_write(x86.UC_X86_REG_RSI, w - 0xC8)
            u.reg_write(x86.UC_X86_REG_R12, w)
            self.image = base + 0xD0
        elif self.arm:
            u.reg_write(arm.UC_ARM64_REG_X19, w - 0xC8)
            u.reg_write(arm.UC_ARM64_REG_X22, w)
            u.reg_write(arm.UC_ARM64_REG_X27, base + 0x1B8)
            self.image = base + 0x1D0
        else:
            bp = base + 0x1000
            u.reg_write(x86.UC_X86_REG_RBX, w - 0xC8)
            u.reg_write(x86.UC_X86_REG_RBP, bp)
            m.wq(bp - 0x50, w)
            self.image = bp - (0x260 if summary else 0x128)
        m.wr(self.image, words(3, 3))
        start, self.end = FRAGMENTS[self.arch][0 if summary else 1]
        self.active = True
        try:
            u.emu_start(start, self.end, count=2_000_000)
            assert u.reg_read(self.pc) == self.end and u.reg_read(self.sp) == base
            assert before == self.blocks
            assert self.freed.startswith(buffer(case))
            stop = "returned"
        except Panic as e:
            stop = str(e)
        finally:
            self.active = False
        assert self.fields == [
            (self.reads[0], 0x14E8, 4),
            (self.reads[1], 0x14EC, 4),
        ], self.fields
        assert self.rtti == [b"upcast_ref"] * 2, self.rtti
        yuv = self.read_yuv()
        assert self.planes == (
            {yuv} if any(op[0] == "encode" for op in self.ops) else set()
        )
        return Row(stop, tuple(self.ops), self.padded, m.rq(w + 0x14E0)), yuv


def buffer(case):
    """Expected prefix of the last allocation freed on normal return."""
    w, h, fmt = case[:3]
    step = 4 if fmt == 5 else 3
    data = case.pixels
    stride = w * step
    if w % 2:
        data = b"".join(
            data[y * stride : (y + 1) * stride] + bytes(step) for y in range(h)
        )
    if h % 2:
        data += bytes((w + w % 2) * step)
    return data


def compare(data, linux):
    row, yuv = data
    other, planes = linux
    # Linux starts before viewport lookup and runs until Image release.
    calls = other.calls[other.calls.index(("data",)) :]
    if other.stop == "released":
        assert calls[-1] == ("release", 3)
        expected = other._replace(stop="returned", calls=calls[:-1])
    else:
        expected = other._replace(calls=calls)
    assert row == expected, (row.stop, expected.stop, row.calls, expected.calls)
    assert yuv == planes, ("YUV", yuv[:25], planes[:25])


def negatives(results, linux):
    key = Case(3, 3, 5), False
    row, yuv = results[key]
    calls = row.calls
    changes = []
    for i in range(len(calls)):
        changes.append((row._replace(calls=calls[:i] + calls[i + 1 :]), yuv))
    for left, right in (
        ("ffi_destroy", "format"),
        ("write", "free"),
        ("free", "slice"),
    ):
        seq = list(calls)
        a, b = (
            next(i for i, op in enumerate(seq) if op[0] == name)
            for name in (left, right)
        )
        seq[a], seq[b] = seq[b], seq[a]
        changes.append((row._replace(calls=tuple(seq)), yuv))
    changes.extend(
        [
            (row._replace(stop="bounds"), yuv),
            (row._replace(timestamp=row.timestamp + 1), yuv),
            (row._replace(padded=row.padded[:-1] + b"\xff"), yuv),
            (row, bytes([yuv[0] ^ 1]) + yuv[1:]),
            results[Case(3, 3, 5), True],
            results[Case(3, 3, 7), False],
        ]
    )
    for changed in changes:
        assert changed != results[key]
        try:
            compare(changed, linux[key])
        except AssertionError:
            continue
        raise AssertionError("altered frame accepted")
    return len(changes)


def run(vm, linux, args):
    counts = Counter()
    results = {}
    calls = Counter()
    for case in CASES:
        for summary in (False, True):
            try:
                data = vm.fire(case, summary)
                if args.trace:
                    print(vm.arch, case, summary, data[0].stop, data[0].calls)
                compare(data, linux[case, summary])
            except Exception:
                print(
                    vm.arch,
                    case,
                    summary,
                    hex(vm.m.uc.reg_read(vm.pc)),
                    vm.rtti,
                    vm.ops[:12],
                )
                raise
            row, _ = data
            counts[row.stop] += 1
            calls.update(op[0] for op in row.calls)
            results[case, summary] = data
    assert results.keys() == linux.keys() and counts == {
        "returned": 56,
        "bounds": 6,
        "assert": 10,
    }
    rejected = negatives(results, linux) if args.negative else 0
    print(
        vm.arch,
        hex(vm.sites["add_frame"]),
        dict(counts),
        dict(calls),
        "rejected",
        rejected,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    missing = [p for p in (REFERENCE, DEFAULT_DLL, MAC / DYLIB) if not p.is_file()]
    if missing:
        parser.error("NOT RUN: missing " + ", ".join(map(str, missing)))
    linux = linux_run("original", None, None, args)
    for arch, data in slices().items():
        vm = Session(
            arch,
            Mach(
                arch,
                data,
                extra_crates=(
                    b"openh264",
                    b"__rust_",
                    b"PackedElement",
                    b"get_format",
                    b"get_data",
                    b"check_rtti",
                    b"panicking",
                ),
            ),
        )
        run(vm, linux, args)
    run(Session("windows"), linux, args)


if __name__ == "__main__":
    main()
