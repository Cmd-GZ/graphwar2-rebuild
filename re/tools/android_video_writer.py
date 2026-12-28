#!/usr/bin/env python3
"""Compare synthetic Android ARM64 video exports under Unicorn.

The original and --player take the owned pixel vector. --previous takes
a borrowed slice and skips unsupported format 7 outside its enum.
Use --compare DIR with the same GW2_VIDEO_DUMP verified by the Linux oracle
to compare all encoded and stored bytes across the two targets.
FileAccess, packed-array conversion, diagnostics, the clock, affinity
and mutexes are stand-ins.
Only --previous may enter the checked root wrapper instead of a standalone writer.
OpenH264 and minimp4 run in each image. log10 comes from the host.
"""

import argparse
import gc
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack
import subprocess

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from crossarch_emu import A64, SO_ANDROID, a64c as reg
from module_container_oracle import AndroidOracle
from player_machine import player_elf_machines
from video_writer_oracle import OUT, fingerprint

FIXTURES = (
    "rgb",
    "odd",
    "right",
    "bottom",
    "mixed",
    "summary",
    "tiny",
    "empty",
    "unsupported",
    "open_error",
    "write_error",
)
PATH = b"/test.mp4"
ORIGINAL = (0x449964, 0x449B74, 0x4494E4)
H264 = (
    "WelsEnc::CWelsH264SVCEncoder::EncodeFrame(Source_Picture_s const*, SFrameBSInfo*)"
)


def functions(path):
    rows = subprocess.check_output(
        ["nm", "-nSC", "--defined-only", path or SO_ANDROID], text=True
    )
    result = {}
    for row in rows.splitlines():
        fields = row.split(None, 3)
        if len(fields) == 4 and fields[2] in ("t", "T"):
            pc, size, _, name = fields
            result[int(pc, 16)] = (int(size, 16), name)
    return result


def entry(table, suffix):
    pcs = [pc for pc, (_, name) in table.items() if name.endswith(suffix)]
    assert len(pcs) == 1, (suffix, pcs)
    return pcs[0]


def order(case, previous):
    trace = ["create"]
    w, h = case["width"], case["height"]
    for fmt in case["formats"]:
        if fmt not in (4, 5):
            assert not previous and not ((w | h) & 1)
            trace.append("free-pixels")
            continue
        if not previous:
            if w & 1:
                trace.append("free-pixels")
            elif h & 1:
                trace.append("grow-pixels")
        trace.append("rgba" if fmt == 5 else "rgb")
        for _ in range(30 if case["summary"] else 1):
            trace.extend(("encode", "frame"))
            if case["name"] != "tiny":
                trace.append("append")
        if (w | h) & 1:
            trace.append("free-padded")
        elif not previous:
            trace.append("free-pixels")
    trace.extend(("init", "write", "close", "open"))
    if case["name"] != "open_error":
        if previous:
            trace.extend(("slice", "store", "destroy", "get_error"))
        else:
            trace.extend(("iterator", "store", "get_error", "destroy"))
    if case["name"] != "write_error":
        trace.append("get_open_error")
    return trace + ["free-cursor", "free-path"]


INLINE_HOST = (
    "<gw2_rebuild::graphwar_root_node::GraphwarRootNode as "
    "gw2_rebuild::graphwar_root_node::VideoCaptureHost>::write_video"
)
WRITER_SLOT = 0xC8
ROOT_BYTES = 0x1708


def check_host_layout(pc, body):
    # The two old Android builds inline write_video through the same root slot.
    assert len(body) == 0xA9C
    code = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    ops = {at - pc: (op, arg) for at, _, op, arg in code.disasm_lite(body[:0x128], pc)}
    expected = {
        0x18: ("ldr", "x8, [x0, #0xc8]"),
        0x1C: ("mov", "x9, #-0x8000000000000000"),
        0x20: ("mov", "x21, x1"),
        0x24: ("cmp", "x8, x9"),
        0x28: ("b.ne", f"#{pc + 0xC8:#x}"),
        0xC8: ("ldp", "x19, x20, [x21]"),
        0xCC: ("mov", "x22, x0"),
        0xE8: ("ldr", "w1, [x22, #0x15b8]"),
        0xF4: ("ldr", "w2, [x22, #0x15bc]"),
        0x124: ("ldp", "x2, x3, [x22, #0xd0]"),
    }
    for off, shape in expected.items():
        assert ops.get(off) == shape, (
            "root writer layout",
            hex(pc + off),
            shape,
            ops.get(off),
        )


class Writer(AndroidOracle):
    def __init__(self, path, table, previous, case):
        if path:
            A64.__init__(self, str(path))
        else:
            super().__init__()
        self.uc.reg_write(reg.UC_ARM64_REG_TPIDR_EL0, self.alloc(128))
        self.previous = previous
        self.case = case
        self.new = entry(table, "GraphwarVideoWriter::new")
        self.add = entry(table, "GraphwarVideoWriter::add_frame")
        target = "GraphwarVideoWriter::write_video"
        self.host = None
        if (
            path
            and previous
            and not any(name.endswith(target) for _, name in table.values())
        ):
            self.write = entry(table, INLINE_HOST)
            size, name = table[self.write]
            assert name == INLINE_HOST
            check_host_layout(self.write, self.rd(self.write, size))
            # Synthetic storage only. The wrapper reads the option and writer fields.
            self.host = self.alloc(ROOT_BYTES)
        else:
            self.write = entry(table, target)
        if path is None:
            assert (self.new, self.add, self.write) == ORIGINAL
        self.test_init = False
        self.rejected = 0
        self.trace = []
        self.times = []
        self.padded = []
        self.tracked = {}
        self.frames = []
        self.planes = []
        self.after = []
        self.packed = self.stored = None
        self.writer = self.host + WRITER_SLOT if self.host else self.alloc(0x1500)
        self.install(table)

    def mappings(self, table):
        size, _ = table[self.write]
        # Distinguish overloads by direct calls in this monomorphisation.
        code = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        for pc, _, op, arg in code.disasm_lite(self.rd(self.write, size), self.write):
            if op == "bl":
                dst = int(arg[1:], 16)
                yield pc, dst, table.get(dst, (0, ""))[1]

    def install(self, table):
        self.targets = {}
        for name, key in {
            "openh264::formats::rgb::RgbSliceU8::new": "rgb",
            "openh264::formats::rgb::RgbaSliceU8::new": "rgba",
            "openh264::encoder::Encoder::encode_at": "encode",
            "openh264::encoder::EncodedBitStream::write_vec": "append",
            H264: "frame",
            "__rustc::__rust_dealloc": "free",
        }.items():
            self.targets[entry(table, name)] = key
        for pc, (_, name) in table.items():
            if name == "WelsCreateSVCEncoder":
                self.targets[pc] = "create"
        for site, pc, name in self.mappings(table):
            if name.endswith("::init_video"):
                self.targets[pc] = "init"
            elif name == "minimp4::writer::write_mp4":
                self.targets[pc] = "write"
            elif name == "MP4E_close":
                # Record the cursor after the guest returns from MP4E_close.
                self.targets[site + 4] = "close"
            elif "FileAccess::" in name:
                op = name.split("::")[-1]
                self.targets[pc] = "store" if op == "store_buffer" else op
            elif "PackedArray<" in name:
                if "FromIterator" in name:
                    self.targets[pc] = "iterator"
                elif "From<&[" in name:
                    self.targets[pc] = "slice"
            elif name.startswith("<u8 as ") and name.endswith("::ffi_destroy"):
                self.targets[pc] = "destroy"
            elif (
                name.endswith("::check_rtti")
                or name.endswith("::unreference")
                or ("RawGd" in name and name.endswith("::drop"))
            ):
                self.targets[pc] = "handle"
        self.inline_init = "init" not in self.targets.values()
        if self.inline_init:
            # The monomorphized init_video can be folded into write_video.
            # Check both C calls and their arguments instead of assuming a layout.
            assert not self.previous
            calls = [
                row
                for row in self.mappings(table)
                if row[2]
                in (
                    "MP4E_open",
                    "mp4_h26x_write_init",
                    "minimp4::writer::write_mp4",
                    "MP4E_close",
                )
            ]
            assert [row[2] for row in calls] == [
                "MP4E_open",
                "mp4_h26x_write_init",
                "minimp4::writer::write_mp4",
                "MP4E_close",
            ]
            self.callback = entry(table, "minimp4::Mp4Muxer<W>::write")
            self.targets[calls[0][1]] = "muxer"
            self.targets[calls[1][1]] = "init"
        ops = set(self.targets.values())
        assert ("slice" in ops, "iterator" in ops) == (
            self.previous,
            not self.previous,
        ), "wrong packed-array role"
        assert {
            "open",
            "store",
            "get_error",
            "get_open_error",
            "destroy",
            "init",
            "write",
            "close",
            "create",
        } <= ops, ops
        for pc in self.targets:
            self.uc.hook_add(UC_HOOK_CODE, self.observe, begin=pc, end=pc)

    def _do_import(self, name):
        a, b, c = self.regs(3)
        if name == "gettimeofday":
            self.wr(a, pack("<QQ", 1735689600, 0))
            return 0
        if name == "sched_getaffinity":
            assert 0 < b <= 256
            self.wr(c, b"\1".ljust(b, b"\0"))
            return 0
        if name == "__sched_cpucount":
            return 1
        if name == "vsnprintf":
            if b:
                self.wr(a, b"\0")
            return 0
        if name == "strncpy":
            assert c < 16384
            self.wr(a, self.rd(b, c).split(b"\0")[0].ljust(c, b"\0"))
            return a
        if name == "realloc" and self.tracked.get(a) == "pixels":
            assert self.sizes[a] < b <= 65536
            self.trace.append("grow-pixels")
        assert name in {
            "_Znwm",
            "calloc",
            "free",
            "malloc",
            "realloc",
            "log10",
            "memchr",
            "memcpy",
            "memcmp",
            "memset",
            "strlen",
            "pthread_mutex_init",
            "pthread_mutex_lock",
            "pthread_mutex_unlock",
        }, name
        return super()._do_import(name)

    def regs(self, n):
        return tuple(self.uc.reg_read(reg.UC_ARM64_REG_X0 + i) for i in range(n))

    def vector(self, p):
        cap, ptr, n = unpack("<3Q", self.rd(p, 24))
        assert n <= cap <= 1 << 20, (cap, ptr, n)
        return self.rd(ptr, n) if n else b""

    def bytes_vec(self, data, tag):
        p, v = self.alloc(len(data)), self.alloc(24)
        self.tracked[p] = tag
        self.wr(p, data)
        self.wr(v, pack("<3Q", len(data), p, len(data)))
        return v, p

    def check_init(self, op, args):
        # Only the inlined init_video path reaches both C entry points here.
        if op == "muxer":
            a, b, c, d = args
            assert (a, b, d) == (0, 0, self.callback)
            assert self.rq(c) >= 1 and self.rq(c + 16) == 1 and not self.rq(c + 32)
            names = self.rq(c + 8)
            assert self.rq(names + 8) == 14
            assert self.rd(self.rq(names), 14) == b"Graphwar Clip\0"
            assert self.vector(self.rq(c + 24)) == b""
        elif op == "init":
            a, b, c, d, e = args
            assert [c, d] == self.case["dims"] and e == 0
            assert (
                a
                and b
                and (a, b) == (self.rq(self.muxer + 40), self.rq(self.muxer + 32))
            )
        else:
            assert op == "write" and args == (self.rq(self.muxer + 40),)

    def record_init(self, op, *args):
        self.check_init(op, args)
        if self.test_init:
            # Keep the live muxer address intact. Change the scalar arguments
            # and handle identities only in a copy, before returning to the guest.
            for i, value in enumerate(args):
                if op == "muxer" and i == 2:
                    continue
                changed = (*args[:i], value ^ 1, *args[i + 1 :])
                try:
                    self.check_init(op, changed)
                except AssertionError:
                    self.rejected += 1
                else:
                    raise AssertionError(("accepted changed init argument", op, i))

    def observe(self, u, pc, *_):
        op = self.targets[pc]
        a, b, c, d, e, f = self.regs(6)
        if op == "free":
            if a in self.tracked:
                assert (b, c) == (self.sizes[a], 1)
                self.trace.append("free-" + self.tracked[a])
            return
        if op == "muxer":
            self.record_init(op, a, b, c, d)
            self.muxer = c
            self.cursor = self.rq(c + 24)
            return
        if op != "handle":
            self.trace.append(op)
        if op in ("rgb", "rgba"):
            assert [c, d] == self.case["dims"] and b == c * d * (
                3 if op == "rgb" else 4
            )
            self.tracked.setdefault(a, "padded")
            self.padded.append(self.rd(a, b))
        elif op == "encode":
            assert (a, b) == (self.writer + 64, self.writer + 24)
            self.times.append(c)
        elif op == "append":
            assert b == self.writer
        elif op == "init" and self.inline_init:
            self.record_init(op, a, b, c, d, e)
        elif op == "init":
            assert (
                [b, c] == self.case["dims"]
                and d == 0
                and f == 13
                and self.rd(e, f) == b"Graphwar Clip"
            )
            self.cursor = self.rq(a + 24)
            assert self.vector(self.cursor) == b""
        elif op == "write":
            if self.inline_init:
                self.record_init(op, a)
            assert (
                b == 60
                and d == len(self.h264)
                and (not d or self.rd(c, d) == self.h264)
            )
        elif op == "close":
            self.container = self.vector(self.cursor)
            self.ptr = self.rq(self.cursor + 8)
            self.tracked[self.ptr] = "cursor"
        elif op not in ("create", "frame"):
            self.godot(u, op, a, b, c)

    def godot(self, u, op, a, b, c):
        out = u.reg_read(reg.UC_ARM64_REG_X8)
        result = 0
        name = self.case["name"]
        if op == "open":
            if self.previous:
                assert (a, b, c) == (self.path_data, len(PATH), 2)
            else:
                assert self.vector(a) == PATH and b == 2
            # Only a discriminant and an inert handle, never a live Godot object.
            self.wr(out, pack("<3Q", int(name != "open_error"), 0, 0))
        elif op in ("iterator", "slice"):
            start = self.rq(a + 8) if op == "iterator" else a
            n = self.rq(a + 24) - start if op == "iterator" else b
            assert (start == self.ptr) == self.previous
            assert n == len(self.container) and self.rd(start, n) == self.container
            # A marker checks that store and destroy see this same array.
            self.packed = out
            self.wr(out, b"\1" * 16)
        elif op == "store":
            assert b == self.packed and self.rd(b, 16) == b"\1" * 16
            self.stored = self.container
            result = 1
        elif op == "destroy":
            assert a == self.packed
        elif op == "get_error":
            result = 13 if name == "write_error" else 0
        elif op == "get_open_error":
            result = 12 if name == "open_error" else 0
        else:
            assert op == "handle", op
        u.reg_write(reg.UC_ARM64_REG_X0, result)
        u.reg_write(reg.UC_ARM64_REG_PC, u.reg_read(reg.UC_ARM64_REG_X30))

    def invoke(self, pc, *args, out=None):
        return self.call(pc, args, sret=out, max_steps=55_000_000)

    def invoke_host(self, path, empty):
        assert self.previous and self.host
        accesses = []

        def observe(_uc, kind, addr, size, *_):
            assert kind == UC_MEM_READ
            accesses.append((addr - self.host, size))

        hook = self.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
            observe,
            begin=self.host,
            end=self.host + ROOT_BYTES - 1,
        )
        try:
            ret = self.invoke(self.write, self.host, path)
        finally:
            self.uc.hook_del(hook)
        expected = [(WRITER_SLOT, 8)]
        if not empty:
            expected += [(0x15B8, 4), (0x15BC, 4), (0xD0, 8), (0xD8, 8)]
        assert accesses == expected, ("root writer reads", accesses, expected)
        return ret

    def finish(self, *, empty=False):
        assert not empty or self.host
        path, self.path_data = self.bytes_vec(PATH, "path")
        # The wrapper converts the old Result<(), String> to io::Result<()>.
        if self.host:
            ret = self.invoke_host(path, empty)
        elif self.previous:
            result = self.alloc(24)
            self.invoke(self.write, self.writer, path, out=result)
            if self.rq(result) == 1 << 63:
                return None
            return self.vector(result).decode()
        else:
            ret = self.invoke(self.write, self.writer, path)
        if ret == 0:
            return None
        assert ret & 3 == 1
        return self.vector(self.rq(ret - 1)).decode()

    def run(self):
        case = self.case
        w, h, summary = case["width"], case["height"], case["summary"]
        assert 0 < w <= 40 and 0 < h <= 40 and len(case["formats"]) <= 3
        o = self.writer
        self.invoke(self.new, w, h, int(summary), out=o)
        header = unpack("<QI4xQ4IB", self.rd(o + 0x14D0, 41))
        assert header == (
            0,
            case["duration_ns"],
            0,
            w,
            h,
            *case["dims"],
            int(summary),
        ), header
        for k, fmt in enumerate(case["formats"]):
            pixels = bytes(
                (37 * i + 11 + 17 * k) & 255
                for i in range(w * h * (4 if fmt == 5 else 3))
            )
            vec, p = self.bytes_vec(pixels, "pixels")
            if self.previous:
                assert fmt in (4, 5)
                assert self.invoke(self.add, o, fmt, w, h, p, len(pixels)) == 2
            else:
                self.invoke(self.add, o, vec, fmt)
            self.frames.append(self.vector(o))
            self.planes.append(self.vector(o + 24))
            self.after.append(self.rq(o + 0x14E0))
        self.h264 = self.vector(o)
        error = self.finish()
        assert self.vector(o) == self.h264
        return dict(
            padded=self.padded,
            yuv=self.planes,
            frames=self.frames,
            h264=self.h264,
            encode_at=self.times,
            after_ms=self.after,
            container=self.container,
            mp4=self.stored,
            error=error,
            trace=self.trace,
        )


def check_nals(raw, container, count):
    # In this corpus minimp4 puts only VCL NALs in mdat, with 32-bit lengths.
    # A second IDR and identical parameter sets begin frame 31 of a summary.
    nals = raw.split(b"\0\0\0\1")
    assert not nals.pop(0) and all(nals)
    expected = []
    for i in range(count):
        expected += [7, 8, 5] if i % 30 == 0 else [1]
    assert [nal[0] & 31 for nal in nals] == expected
    body = b"".join(pack(">I", len(nal)) + nal for nal in nals if nal[0] & 31 in (1, 5))
    assert container[4:8] == b"ftyp" and container[28:32] == b"free"
    assert container[32:40] == pack(">I", len(body) + 8) + b"mdat"
    assert (
        container[40 : 40 + len(body)] == body
        and container[44 + len(body) : 48 + len(body)] == b"moov"
    )
    if nals:
        sps, pps = nals[:2]
        assert (
            b"avcC\1"
            + sps[1:4]
            + b"\xff\xe1"
            + pack(">H", len(sps))
            + sps
            + b"\1"
            + pack(">H", len(pps))
            + pps
            in container
        )
        if count == 60:
            assert nals[32:34] == nals[:2]
    return len(nals)


def compare(case, result, previous, reference=None):
    assert result["trace"] == order(case, previous), (case["name"], result["trace"])
    for k in ("encode_at", "after_ms", "error"):
        assert result[k] == case[k], (k, result[k], case[k])
    assert result["h264"] == (result["frames"][-1] if result["frames"] else b"")
    assert [fingerprint(data) for data in result["yuv"]] == case["yuv"]
    assert [[*case["dims"], *fingerprint(data)] for data in result["padded"]] == case[
        "padded"
    ]
    assert fingerprint(result["h264"]) == case["h264"]
    if case["name"] == "open_error":
        assert result["mp4"] is None
    else:
        assert (
            result["mp4"] == result["container"]
            and fingerprint(result["mp4"]) == case["mp4"]
        )
    if reference is not None:
        # Compare bytes, not only the checksums recorded in the Linux table.
        for name, data in result.items():
            if name != "trace":
                assert data == reference[name], (case["name"], name)
    return check_nals(
        result["h264"], result["container"], result["trace"].count("append")
    )


def negatives(case, result, previous):
    def reject(**kwargs):
        try:
            compare(case, result | kwargs, previous)
        except AssertionError:
            return 1
        raise AssertionError(("negative accepted", case["name"], kwargs.keys()))

    def broken(data):
        return data[:-1] + bytes([data[-1] ^ 1])

    if case["name"] == "open_error":
        return reject(error=None) + reject(mp4=result["container"])
    if case["name"] == "write_error":
        return reject(error="ERR_FILE_CANT_OPEN") + reject(
            trace=result["trace"] + ["get_open_error"]
        )
    if case["name"] != "odd":
        return 0
    n = reject(after_ms=[16, 33]) + reject(encode_at=[0, 17])
    for k in ("padded", "yuv"):
        data = result[k]
        n += reject(**{k: [broken(data[0]), *data[1:]]})
    n += reject(h264=broken(result["h264"])) + reject(mp4=broken(result["mp4"]))
    for x in (
        "get_error",
        "destroy",
        "store",
        "frame",
        "free-padded",
        "free-path",
        "free-cursor",
    ):
        ops = result["trace"].copy()
        ops.remove(x)
        n += reject(trace=ops)
    ops = result["trace"].copy()
    i, j = ops.index("destroy"), ops.index("get_error")
    ops[i], ops[j] = ops[j], ops[i]
    n += reject(trace=ops) + reject(trace=order(case, not previous))
    return n


def audit(path, role, cases, negative, reference=None):
    previous = role == "previous"
    table = functions(path)
    result = {}
    nals = rejected = 0
    for case in cases:
        name = case["name"]
        if previous and name == "unsupported":
            print("skip unsupported raw 7 for --previous (borrowed enum)")
            continue
        vm = Writer(path, table, previous, case)
        if not result:
            vm.test_init = vm.inline_init and negative
            print(
                role,
                sha256(vm.data).hexdigest(),
                "new/add/host" if vm.host else "new/add/write",
                hex(vm.new),
                hex(vm.add),
                hex(vm.write),
            )
            if vm.host:
                probe = Writer(path, table, previous, case)
                probe.wq(probe.writer, 1 << 63)
                message = probe.finish(empty=True)
                assert message == "No video writer" and probe.trace == ["free-path"], (
                    message,
                    probe.trace,
                )
                print("inline host: empty slot, freed path, no mux")
                if negative:
                    body = probe.rd(probe.write, table[probe.write][0])
                    for off in (
                        0x18,
                        0x1C,
                        0x20,
                        0x24,
                        0x28,
                        0xC8,
                        0xCC,
                        0xE8,
                        0xF4,
                        0x124,
                    ):
                        changed = body[:off] + bytes(4) + body[off + 4 :]
                        try:
                            check_host_layout(probe.write, changed)
                        except AssertionError as exc:
                            assert exc.args[0][:2] == (
                                "root writer layout",
                                hex(probe.write + off),
                            )
                        else:
                            raise AssertionError(("accepted changed layout", off))
                    try:
                        probe.finish()
                    except AssertionError as exc:
                        assert exc.args[0][:2] == (
                            "root writer reads",
                            [(WRITER_SLOT, 8)],
                        )
                    else:
                        raise AssertionError("empty slot treated as a live writer")
                    print("inline host: rejected 10 layout and 1 slot controls")
                del probe
        data = vm.run()
        if vm.test_init:
            assert vm.rejected == 9
            print("inlined muxer: rejected", vm.rejected, "changed arguments")
        del vm
        gc.collect()
        result[name] = data
        nals += compare(
            case, data, previous, None if reference is None else reference[name]
        )
        if negative:
            rejected += negatives(case, data, previous)
        print(name, len(data["h264"]), len(data["container"]), data["error"] or "ok")
    encodes = sum(len(row["encode_at"]) for row in result.values())
    appended = sum(row["trace"].count("append") for row in result.values())
    assert (encodes, appended, nals) == (75, 74, 92)
    assert len(result) == len(FIXTURES) - previous and rejected == (
        19 if negative else 0
    )
    print(
        "checked",
        len(result),
        "cases,",
        encodes,
        "encode attempts,",
        appended,
        "appends,",
        nals,
        "NALs, rejected",
        rejected,
    )
    return result


def compare_dump(reference, folder):
    # Include empty bitstreams and omit the MP4 only if opening the file failed.
    expected = {
        f"{name}.{ext}": row[ext]
        for name, row in reference.items()
        for ext in ("h264", "mp4")
        if row[ext] is not None
    }
    if {p.name for p in folder.iterdir()} != expected.keys():
        raise SystemExit("unexpected or missing video dump entries")
    for name, data in expected.items():
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
            raise SystemExit(f"{name} differs from the Android writer")
    print("Android writer matches", len(expected), "dump files byte for byte")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--compare", type=Path, metavar="DIR")
    for role in ("previous", "player"):
        parser.add_argument("--" + role, action="append", type=Path, default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    machines = player_elf_machines(args.previous, args.player)
    assert all(machine == 183 for machine in machines.values()), (
        "expected Android ARM64"
    )
    cases = [json.loads(row) for row in OUT.read_text(encoding="utf-8").splitlines()]
    assert tuple(c["name"] for c in cases) == FIXTURES
    reference = audit(None, "original", cases, args.negative)
    if args.compare is not None:
        compare_dump(reference, args.compare)
    for role in ("previous", "player"):
        for path in getattr(args, role):
            audit(path, role, cases, args.negative, reference)


if __name__ == "__main__":
    main()
