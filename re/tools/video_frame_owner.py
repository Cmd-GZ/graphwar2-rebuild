#!/usr/bin/env python3
"""Check Linux replay frame ownership from INode::process through Image release.

Use an unstripped x86-64 v0 video build. --previous expects the live size
queries and borrowed slice. --player expects an owned buffer and one integer
format. Execute Image wrappers, padding, RGB checks, YUV conversion, encode_at
(including its inlined form) and timestamp updates. Model engine handles, cache
hits, ptrcalls, packed storage, allocator, Encoder::reinit, raw encoder results
and bitstream writes. Stop at Image unreference, before
panic handlers or the previous build's I/O error constructor. No file I/O by
the guest, actual codec operation, malformed Godot arrays or panic unwinding.
"""

import argparse
from collections import Counter
from pathlib import Path
from struct import pack, unpack
from typing import NamedTuple

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ

from player_machine import (
    DI,
    SI,
    DX,
    SP,
    IP,
    CX,
    R8,
    R9,
    player_elf_machines,
    rustc_196,
)
from screenshot_lifetime import Probe, words, MASK, equal


class Case(NamedTuple):
    width: int
    height: int
    fmt: int
    image: tuple[int, int] | None = None
    delta: int = 0
    success: bool = True

    @property
    def pixels(self):
        w, h = self.image or (self.width, self.height)
        n = w * h * (4 if self.fmt == 5 else 3) + self.delta
        assert 0 <= n <= 8192
        return bytes((37 * i + 11) & 255 for i in range(n))


CASES = (
    *(Case(w, h, f) for w in (3, 4) for h in (3, 4) for f in (4, 5, 7)),
    Case(3, 5, 4),
    Case(6, 4, 5),
    Case(6, 5, 5),
    Case(24, 16, 5, success=False),
    Case(32, 32, 4),
    Case(31, 31, 5),
    Case(1, 1, 5),
    Case(0, 0, 4),
    Case(0, 3, 4),
    Case(3, 0, 4),
    Case(4, 4, 5, (2, 8)),
    Case(4, 4, 4, (0, 4)),
    Case(4, 4, 5, (3, 4)),
    Case(3, 4, 5, (4, 4)),
    Case(3, 3, 4, (5, 5)),
    Case(4, 4, 4, delta=16),
    Case(4, 4, 5, delta=-1),
    Case(4, 3, 5, delta=-1),
    Case(3, 4, 5, delta=-1),
    Case(3, 4, 7, delta=-1),
    Case(3, 4, 7, delta=-12),
    Case(4, 4, 7, (0, 0)),
    Case(4, 4, 5, success=False),
    Case(3, 3, 4, success=False),
)


class Row(NamedTuple):
    stop: str
    calls: tuple
    padded: bytes | None
    timestamp: int


def check(case, summary, row, old):
    """Model row lengths and allocation growth independently of guest addresses."""
    w, h, fmt = case[:3]
    size = (w, h)
    image = case.image or size
    buf = case.pixels
    n = len(buf)
    bpp = 4 if fmt == 5 else 3
    fw, fh = w + w % 2, h + h % 2
    expected = [("viewport",), ("texture",), ("image",), ("release", 2)]
    padded = None
    timestamp = 0

    def match(stop):
        equal(
            row,
            Row(stop, tuple(expected), padded, timestamp),
            (case, summary, "previous" if old else "owned"),
        )

    if old:
        expected.append(("format",))
        if fmt not in (4, 5):
            expected.append(("release", 3))
            return match("released")
        expected.extend([("get_width",), ("get_height",)])
    expected.extend([("data",), ("op_is_empty",)])
    if n:
        expected.extend([("ffi_index_const",), ("op_size",)])
        if not old:
            expected.append(("alloc", n, 1))
    if not old:
        expected.extend([("ffi_destroy",), ("format",)])
    expected.append(("add",))

    if old and (not all(image) or image != size or n != w * h * bpp):
        expected.append(("error", b"Viewport dimensions changed"))
        return match("rejected")

    # In the guest allocator, realloc always changes the pointer. The old
    # build borrowed the whole array or allocated one zeroed replacement.
    cap = 0 if old else n
    source = not old and bool(n)
    need = fw * fh * bpp
    if old:
        if size != (fw, fh):
            cap = need
            expected.append(("alloc_zeroed", cap, 1))
    else:
        length = n + fw * (h % 2) * bpp
        short = bool(w % 2 and n < w * h * bpp)
        if w % 2:
            source = False
            cap = 0
            length = n + (n // (w * bpp)) * bpp if short else need
        while cap < length:
            new = max(8, cap * 2)
            expected.append(("grow", source, cap, new) if cap else ("alloc", new, 1))
            source = False
            cap = new
        if short:
            expected.append(("bounds", n, n))
            return match("bounds")
        if w % 2 and n:
            expected.append(("free", True, n))

    if fmt in (4, 5):
        if w % 2:
            stride = w * bpp
            buf = b"".join(
                buf[i * stride : (i + 1) * stride] + bytes(bpp) for i in range(h)
            )
        padded = buf + bytes(fw * (h % 2) * bpp)
        expected.append(("slice", fmt, len(padded), fw, fh, source))
        if len(padded) != need:
            expected.append(("assert", len(padded), need))
            return match("assert")
        for _ in range(30 if summary else 1):
            expected.append(("encode", timestamp))
            if case.success:
                expected.append(("write",))
                timestamp += 500 if summary else 16
    if cap:
        expected.append(("free", source, cap))
    if old:
        expected.append(("ffi_destroy",))
    expected.append(("release", 3))
    match("released")


class Boundary(Exception):
    pass


# Scene method slots double as synthetic method handles. See video_start_size.
IMAGE = {
    "get_width": (11539, 0xE8C5525A),
    "get_height": (11540, 0xE8C5525A),
    "get_format": (11543, 0xE559E4E2),
    "get_data": (11544, 0x8CCC4FD2),
}
METHODS = {token: name for name, (token, _) in IMAGE.items()}


class Frame(Probe):
    def inline_png(self, method):
        self.hook(self.m.pick("::MediaCaptureHost>::save_png"), self.forbid)

    def forbid(self, u):
        raise AssertionError(("unexpected call", hex(u.reg_read(IP))))

    def stop(self, u, *args):
        # Continue past the screenshot prefix to the two video gates.
        if not self.original or u.reg_read(IP) != 0x3A619C:
            self.forbid(u)

    def record(self, *call):
        self.ops.append(call)
        if call == ("release", 3):
            raise Boundary("released")

    def __init__(self, path=None, old=False):
        super().__init__(path)
        m = self.m
        assert self.hi == self.root + 0x1500
        self.old = old
        self.writer = self.root + 0xC8
        self.data = m.alloc(8192)
        self.stream = self.writer + 0xA8
        # Encoder::reinit returns Result<(), Error> using rustc-specific niches.
        self.success = (1 << 63) + 1 if path is None or rustc_196(path) else MASK - 1
        self.started = self.reading = False
        self.sites = {}
        if self.original:
            equal(
                tuple(
                    m.rq(x) for x in (0x9BA910, 0x9BA928, 0x9BA5A0, 0x9BBF60, 0x9BBF88)
                ),
                (0x8B6D00, 0x8B63F0, 0x528070, 0x6E1420, 0x6E0FC0),
                "original data, format, free, reinit, raw encode",
            )

        def pc(addr, suffix):
            return addr if self.original else m.pick(suffix)

        self.add = pc(0x4F0E20, "::GraphwarVideoWriter>::add_frame")
        self.yuv = pc(0x6E1670, "::YUVBuffer>::new")
        self.rgb = {
            pc(addr, "::" + name + "SliceU8>::new"): fmt
            for addr, name, fmt in [(0x6E0C80, "Rgb", 4), (0x6E0D40, "Rgba", 5)]
        }
        for addr in (self.add, *self.rgb):
            m.uc.hook_add(UC_HOOK_CODE, self.observe, begin=addr, end=addr)
        m.uc.hook_add(
            UC_HOOK_MEM_READ,
            self.read_dims,
            begin=self.writer + 0x14E8,
            end=self.writer + 0x14F7,
        )
        # Observe an out-of-line call without bypassing it. In either build
        # exercise the conversion to SSourcePicture and the actual result path.
        suffix = "::Encoder>::encode_at::<openh264::formats::yuv::YUVBuffer>"
        self.entry = (
            pc(0x485E80, suffix)
            if self.original or any(name.endswith(suffix) for _, name in m.symbols)
            else None
        )
        if self.entry:
            m.uc.hook_add(UC_HOOK_CODE, self.encode, begin=self.entry, end=self.entry)
        self.caller = self.entry or self.add
        if not self.original:
            self.limit = min(addr for addr, _ in m.symbols if addr > self.caller)
        self.hook(pc(0x6E1420, "::Encoder>::reinit"), self.reinit)
        self.hook(pc(0x6E0FC0, "::EncoderRawAPI>::encode_frame"), self.raw)
        self.hook(pc(0x6E1150, "::EncodedBitStream>::write_vec"), self.write)
        self.hook(pc(0x9254BF, "core::panicking::panic_bounds_check"), self.bounds)
        self.hook(
            pc(0x91E8D3, "core::panicking::assert_failed::<usize, usize>"),
            self.bad_size,
        )
        if self.old:
            self.hook(m.pick("::io::error::Error>::new::<&str>"), self.old_error)
        self.image_calls()

        def install(slot, key, action):
            self.hook(m.rq(slot) if self.original else m.pick(key), action)

        for slot, name in [
            (0x9BA918, "op_is_empty"),
            (0x9BA920, "ffi_destroy"),
            (0x9BA960, "ffi_index_const"),
            (0x9BA968, "op_size"),
        ]:
            install(
                slot,
                "<u8 as godot_core::builtin::collections::packed_array_element::PackedElement>::"
                + name,
                lambda u, n=name: self.packed(u, n),
            )
        for kind in ("alloc", "alloc_zeroed", "realloc", "dealloc"):
            addr = m.one("__rustc::__rust_" + kind)

            def event(u, k=kind, orig=m.hooks[addr]):
                if self.started:
                    p, n = u.reg_read(DI), u.reg_read(SI)
                    if k == "dealloc":
                        self.record("free", p == self.input, n)
                    elif k == "realloc":
                        self.record("grow", p == self.input, n, u.reg_read(CX))
                    else:
                        self.record(k, p, n)
                return orig(u)

            m.hooks[addr] = event
        m.uc.ctl_flush_tb()

    def read_dims(self, u, ty, addr, n, v, data):
        if self.reading:
            self.fields.update(range(addr - self.writer, addr - self.writer + n))

    def observe(self, u, pc, *_):
        m = self.m
        if pc == self.add:
            self.reading = True
            self.record("add")
            caller = m.rq(u.reg_read(SP))
            if self.original:
                equal(
                    caller,
                    0x3A6494 if self.summary else 0x3A68B2,
                    "original add return",
                )
            self.sites[self.summary] = caller
            equal(u.reg_read(DI), self.writer, "writer")
            if self.old:
                equal(
                    tuple(u.reg_read(r) for r in (SI, DX, CX, R8, R9)),
                    (
                        self.case.fmt,
                        *self.image,
                        self.data if self.px else 1,
                        len(self.px),
                    ),
                    "borrowed frame",
                )
                return
            cap, ptr, size = unpack("<3Q", m.rd(u.reg_read(SI), 24))
            equal(
                (cap, size, u.reg_read(DX) & 0xFFFFFFFF),
                (len(self.px), len(self.px), self.case.fmt),
                "owned frame",
            )
            if cap:
                assert m.blocks.get(ptr) == (cap, 1) and ptr != self.data
                self.input = ptr
                equal(m.rd(ptr, size), self.px, "copy after array destruction")
            else:
                equal(ptr, 1, "empty")
            return
        p, n, w, h = (u.reg_read(r) for r in (SI, DX, CX, R8))
        assert n <= 16384 and self.padded is None
        self.padded = m.rd(p, n)
        assert (self.input in m.blocks) == (p == self.input)
        self.record("slice", self.rgb[pc], n, w, h, p == self.input)

    def image_calls(self):
        # Execute the Image wrappers to the actual engine ptrcall boundary.
        m = self.m
        if self.original:
            binding = m.rq(0x9BA6B0)
            main = m.rq(0x9BA6A8)
            self.hook(
                0x888B00,
                lambda u: equal(
                    m.rd(u.reg_read(DI), 16), words(3, 3), "Image RTTI handle"
                ),
            )
        else:
            binding = self.layout.binding
            main = m.pick("::BindingStorage>::ensure_main_thread")
        self.hook(main, lambda _: 0)
        # The get_data wrapper first initializes an empty PackedByteArray.
        default = m.alloc(16)
        m.wr(binding + 0xC30, words(default))
        self.hook(default, lambda u: m.wr(u.reg_read(DI), words(0, 0)))
        ptrcall = m.alloc(16)
        m.wr(binding + 0x410, words(ptrcall))
        self.hook(ptrcall, self.ptrcall)
        self.lazy = self.original or self.layout.mode == "lazy"
        if self.lazy:
            self.scene = (
                binding + 0x1368 if self.original else self.layout.table("scene")
            )
            m.wr(self.scene, words(1, 0))
            hits = (
                {0x8C68E0}
                if self.original
                else {
                    pc
                    for pc, name in m.symbols
                    if "::lazy_keys::ClassMethodKey," in name
                    and name.endswith(">::rustc_entry")
                }
            )
            assert hits
            for addr in hits:
                self.hook(addr, self.hit_image)
        else:
            table = m.alloc(8 * (max(METHODS) + 1))
            m.wr(self.layout.eager_ptr_slot("scene"), words(table))
            for token in METHODS:
                m.wr(table + 8 * token, words(token))

    def hit_image(self, u):
        m, key, out = self.m, u.reg_read(DX), u.reg_read(DI)
        assert u.reg_read(SI) == self.scene + 0x50 and m.rq(self.scene + 8) == MASK
        assert m.rq(key + 8) == 5 and m.rd(m.rq(key), 5) == b"Image"
        length = m.rq(key + 24)
        assert 0 < length < 16
        name = m.rd(m.rq(key + 16), length).decode()
        token, sig = IMAGE[name]
        equal(m.rq(key + 32), sig, name)
        value = m.alloc(8)
        m.wr(value, words(token))
        m.wr(out, words(0, value + 8))
        return out

    def ptrcall(self, u):
        if self.lazy:
            assert self.m.rq(self.scene + 8) == 0
        equal(u.reg_read(SI), 3, "Image receiver")
        name = METHODS[u.reg_read(DI)]
        if name == "get_data":
            self.record("data")
            equal(self.m.rd(u.reg_read(CX), 16), words(0, 0), "empty packed result")
            value = words(self.data, 0xABC)
        elif name == "get_format":
            self.record("format")
            value = words(self.case.fmt)
        else:
            assert self.old, ("unexpected size query", name)
            self.record(name)
            value = words(self.image[0 if name == "get_width" else 1])
        self.m.wr(u.reg_read(CX), value)

    def packed(self, u, name):
        equal(self.m.rq(u.reg_read(DI)), self.data, name)
        self.record(name)
        if name == "ffi_index_const":
            assert u.reg_read(SI) == 0
            return self.data
        if name == "ffi_destroy":
            # Any attempt to read the packed storage after destruction sees
            # different bytes. The Rust Vec must already be independent.
            self.m.wr(self.data, b"\xff" * len(self.px))
            return 0
        return int(not self.px) if name == "op_is_empty" else len(self.px)

    def old_error(self, u):
        n = u.reg_read(DX)
        assert n < 100
        self.record("error", self.m.rd(u.reg_read(SI), n))
        raise Boundary("rejected")

    def write(self, u):
        assert (
            self.m.rq(u.reg_read(DI)) == self.stream and u.reg_read(SI) == self.writer
        )
        self.record("write")

    def encode(self, u, *_):
        equal(
            (u.reg_read(SI), u.reg_read(DX)),
            (self.writer + 0x40, self.writer + 0x18),
            "encoder arguments",
        )
        self.entry_times.append(u.reg_read(CX))

    def check_caller(self, u, original):
        ret = self.m.rq(u.reg_read(SP))
        if self.original:
            equal(ret, original, "original encoder call")
        else:
            assert self.caller < ret < self.limit, ("encoder caller", hex(ret))

    def reinit(self, u):
        self.check_caller(u, 0x485EDB)
        equal(
            (u.reg_read(SI), u.reg_read(DX), u.reg_read(CX)),
            (self.writer + 0x40, *self.dims),
            "encoder reinit",
        )
        assert not self.initialized
        self.initialized = True
        out = u.reg_read(DI)
        self.m.wr(out, words(self.success))
        return out

    def raw(self, u):
        self.check_caller(u, 0x485F9D)
        m = self.m
        assert self.initialized
        equal(
            (u.reg_read(DI), u.reg_read(DX)),
            (self.writer + 0x58, self.stream),
            "raw encoder and stream",
        )
        w, h = self.dims
        equal(m.rd(self.writer + 0x14C0, 12), pack("<III", 1, w, h), "encoder cache")
        y = m.rq(self.writer + 32)
        n = w * h
        size = n * 3 // 2
        equal(m.rq(self.writer + 40), size, "encoded YUV length")
        if size:
            equal(m.blocks.get(y), (size, 1), "live YUV allocation")
        # SSourcePicture: videoFormatI420, four strides, four plane pointers,
        # padded dimensions and the native timestamp. Skip only alignment bytes.
        picture = unpack("<5I4x4QIIq", m.rd(u.reg_read(SI), 72))
        equal(
            picture,
            (
                23,
                w,
                w // 2,
                w // 2,
                0,
                y,
                y + n,
                y + n + n // 4,
                0,
                w,
                h,
                m.rq(self.writer + 0x14E0),
            ),
            "I420 source picture",
        )
        pixels = m.rd(y, size) if size else b""
        if self.planes is None:
            self.planes = pixels
        equal(pixels, self.planes, "repeated I420 frame")
        self.record("encode", picture[-1])
        return 0 if self.case.success else 1

    def location(self, addr):
        p, n, line, col = unpack("<QQII", self.m.rd(addr, 24))
        assert 0 < n < 512
        return (Path(self.m.rd(p, n).decode()).name, line, col)

    def bounds(self, u):
        loc = self.location(u.reg_read(DX))
        assert loc[0] == "graphwar_video_writer.rs" and min(loc[1:]) > 0
        if self.original:
            equal(loc[1:], (125, 41), "bounds source")
        self.record("bounds", u.reg_read(DI), u.reg_read(SI))
        raise Boundary("bounds")

    def bad_size(self, u):
        loc = self.location(u.reg_read(R9))
        equal(loc, ("rgb.rs", 178 if self.case.fmt == 4 else 179, 1), "RGB source")
        self.record("assert", self.m.rq(u.reg_read(SI)), self.m.rq(u.reg_read(DX)))
        raise Boundary("assert")

    def fire(self, case, summary):
        m = self.m
        self.ops = []
        self.fields = set()
        self.reading = self.started = False
        self.reset()
        self.summary = summary
        self.case = case
        self.input = self.padded = None
        w, h = case[:2]
        self.image = case.image or (w, h)
        self.px = case.pixels
        m.wr(self.data, self.px)
        self.times = iter([(100, 0)] * 3)
        m.wr(self.writer, words(0, 1, 0))
        fw, fh = w + w % 2, h + h % 2
        self.dims = fw, fh
        self.initialized = False
        self.entry_times = []
        self.planes = None
        m.invoke(self.yuv, self.writer + 24, fw, fh, timeout_us=2000000)
        m.wr(
            self.writer + 0x14D0,
            pack("<QI4xQ", 0, 500000000 if summary else 16666667, 0),
        )
        m.wr(self.writer + 0x14E8, pack("<4IB", w, h, fw, fh, summary))
        m.wr(self.hi + 0xC8, pack("<II", int(summary), 0))
        m.wr(self.hi + 0x1FC, pack("<I", 105))
        m.wr(self.hi + 0x202, bytes([summary, 0]))
        self.started = True
        try:
            m.invoke(self.frame, self.root, timeout_us=2000000)
        except Boundary as st:
            if not self.old:
                equal(self.fields, set(range(0x14E8, 0x14F0)), "recording dimensions")
            if str(st) == "released" and self.input is not None:
                assert self.input not in m.blocks
            size = m.rq(self.writer + 40)
            equal(size, fw * fh * 3 // 2, "YUV length")
            times = [op[1] for op in self.ops if op[0] == "encode"]
            equal(self.initialized, bool(times), "reinit then encode")
            if self.entry:
                equal(self.entry_times, times, "encode_at and raw timestamps")
            yuv = m.rd(m.rq(self.writer + 32), size) if size else b""
            if times:
                equal(self.planes, yuv, "encoded and retained I420")
            return Row(
                str(st), tuple(self.ops), self.padded, m.rq(self.writer + 0x14E0)
            ), yuv
        raise AssertionError("missing boundary")


def negatives(case, row, old):
    events = list(row.calls)
    variants = [
        row._replace(stop="wrong"),
        row._replace(timestamp=0),
        row._replace(padded=b""),
    ]
    for name in ("data", "format", "ffi_destroy", "add", "slice", "encode", "write"):
        i = next(i for i, op in enumerate(events) if op[0] == name)
        variants.append(row._replace(calls=tuple(events[:i] + events[i + 1 :])))
    for first, second in (("format", "data"), ("ffi_destroy", "add")):
        move = events.copy()
        x, y = move.index((first,)), move.index((second,))
        move[x], move[y] = move[y], move[x]
        variants.append(row._replace(calls=tuple(move)))
    if not old:
        move = events.copy()
        i = move.index(("encode", 0))
        move.insert(i, move.pop(-2))
        variants.append(row._replace(calls=tuple(move)))
    for bad, role in [(v, old) for v in variants] + [(row, not old)]:
        try:
            check(case, False, bad, role)
        except AssertionError:
            continue
        raise AssertionError((bad, role))
    return len(variants) + 1


class Mutation(Frame):
    """Change one observed encoder input per negative control."""

    fault = None

    def flip(self, addr):
        self.m.wr(addr, bytes([self.m.rd(addr, 1)[0] ^ 1]))

    def reinit(self, u):
        if self.fault == "reinit":
            u.reg_write(DX, u.reg_read(DX) ^ 1)
        return super().reinit(u)

    def raw(self, u):
        f = self.fault
        if isinstance(f, int):
            self.flip(u.reg_read(SI) + f)
        elif f == "caller":
            self.m.wr(u.reg_read(SP), bytes(8))
        elif f == "raw":
            u.reg_write(DI, u.reg_read(DI) ^ 1)
        elif f == "stream":
            u.reg_write(DX, u.reg_read(DX) ^ 1)
        elif f == "dims":
            self.flip(self.writer + 0x14C4)
        elif f == "length":
            self.flip(self.writer + 0x28)
        elif f == "planes" and self.planes is not None:
            self.flip(self.m.rq(self.writer + 32))
        return super().raw(u)


def mutate(probe):
    faults = dict.fromkeys(
        (0, 4, 8, 12, 16, 24, 32, 40, 48, 56, 60, 64), "I420 source picture"
    )
    faults.update(
        reinit="encoder reinit",
        caller="original encoder call" if probe.original else "encoder caller",
        raw="raw encoder and stream",
        stream="raw encoder and stream",
        dims="encoder cache",
        length="encoded YUV length",
        planes="repeated I420 frame",
    )
    for f, expected in faults.items():
        probe.fault = f
        try:
            probe.fire(Case(3, 5, 4), True)
        except AssertionError as ex:
            equal(ex.args[0][0], expected, f)
        else:
            raise AssertionError(("accepted", f))
    probe.fault = None
    return len(faults)


def run(role, path, ref, args):
    old = role == "previous"
    probe = Mutation(path, old) if args.negative else Frame(path, old)
    results = {}
    counts = Counter()
    for case in CASES:
        for summary in (False, True):
            row, yuv = probe.fire(case, summary)
            check(case, summary, row, old)
            key = case, summary
            results[key] = row, yuv
            counts[row.stop] += 1
            if ref:
                other, planes = ref[key]
                if old:
                    if row.stop == other.stop == "released":
                        equal((row.padded, yuv), (other.padded, planes), "RGB and YUV")
                else:
                    equal((row, yuv), (other, planes), key)
            if args.trace:
                print(case, summary, row.stop, row.timestamp, row.calls)
    assert len(results) == len(CASES) * 2
    n = (
        negatives(Case(4, 4, 5), results[Case(4, 4, 5), False][0], old)
        if args.negative
        else 0
    )
    if args.negative:
        n += mutate(probe)
    print(
        role,
        hex(probe.add),
        [hex(probe.sites[k]) for k in (False, True)],
        dict(counts),
        "rejected",
        n,
        "encode_at",
        hex(probe.entry) if probe.entry else "inlined",
    )
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--negative", action="store_true")
    p.add_argument("--trace", action="store_true")
    for key in ("player", "previous"):
        p.add_argument("--" + key, action="append", type=Path, default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if any(x != 62 for x in player_elf_machines(args.previous, args.player).values()):
        p.error("supply x86-64 Linux video libraries only")
    ref = run("original", None, None, args)
    for role in ("previous", "player"):
        for path in getattr(args, role):
            run(role, path, ref, args)


if __name__ == "__main__":
    main()
