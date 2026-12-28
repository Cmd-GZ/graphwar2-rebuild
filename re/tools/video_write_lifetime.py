#!/usr/bin/env python3
"""Check Linux replay export at the MP4 cursor and Godot boundaries.

Execute the actual writer or historical inlined host and io::Error creation.
Model minimp4 (including synthetic track and cursor ownership), FileAccess,
packed array construction/destruction and RefCounted::unreference. No files
are written. The allocator can fail one chosen Rust allocation after close.
Use a symbolized x86-64 v0 video build: --previous for the slice-passing
host or --player for the owned handoff with error creation in the writer.
"""

import argparse
from pathlib import Path
from struct import pack, unpack
from typing import NamedTuple

from unicorn import UC_HOOK_CODE

from linux_oracle import REF_DIR
from player_machine import (
    DI,
    SI,
    DX,
    CX,
    R8,
    R9,
    Machine,
    player_elf_machines,
    rustc_196,
)

PATH = "user://clips/β.mp4".encode()
TRACK = b"Graphwar Clip"
HANDLE = pack("<QQ", 0xF101, 0xF202)
ARRAY = b"\xac" * 16
FILE = "::file_access::re_export::FileAccess>"
BYTE = "::packed_array::PackedArray<u8> as core::"
FORMAT = "::central::global_enums::Error as core::fmt::Debug>::fmt"
ERROR = "::io::error::Error>::new::<alloc::string::String>"


class Case(NamedTuple):
    size: int
    present: bool = True
    store: bool = True
    error: int = 0
    open_error: int = 0
    fail: bool = False


CASES = (
    Case(0),
    Case(1),
    Case(8),
    Case(9),
    Case(1508),
    Case(1508, store=False),
    Case(1508, error=13),
    Case(1508, store=False, error=13, open_error=12),
    Case(1508, open_error=12),
    Case(1508, False, open_error=12),
    Case(1, False, open_error=12),
    Case(0, False, open_error=12),
    Case(0, False, open_error=0),
    Case(9, error=49),
    Case(9, False, open_error=49),
    Case(1, fail=True),
    Case(9, fail=True),
)


def words(*args):
    return pack(f"<{len(args)}Q", *args)


def message(code, previous):
    if code == 49:
        # Test Debug vs EngineEnum::as_str, not an observed engine status.
        return b"" if previous else b"Error { ord: 49 }"
    return {12: b"ERR_FILE_CANT_OPEN", 13: b"ERR_FILE_CANT_WRITE"}[code]


def expected(c, previous):
    events = ["init", "stream", "close"]
    cleanup = ["track", "names"]
    if previous:
        events.extend(cleanup)
    elif c.size:
        if c.fail:
            return [*events, "oom", *cleanup, "cursor", "path", "no-memory"]
        events.append(("copy", max(8, c.size)))
    events.append("open-str" if previous else "open")
    code = c.error if c.present else 0
    if c.present:
        events.extend(["slice" if previous else "iter", "store"])
        if previous:
            events.append("destroy")
        events.append("get_error")
        if not previous:
            if code:
                events.extend(["debug", ("io", message(code, previous))])
            events.append("destroy")
        events.append("unref")
    if not code:
        events.append("get_open_error")
        code = c.open_error
        if code and not previous:
            events.extend(["debug", ("io", message(code, previous))])
    if not previous:
        if c.size and not c.present:
            events.append("free-copy")
        events.extend(cleanup)
    events.extend(["cursor", "path"])
    if code:
        msg = message(code, previous)
        if previous:
            events.append(("io", msg))
        events.append(("err", msg))
    else:
        events.append("ok")
    return events


class Check(Machine):
    def __init__(self, path=None):
        super().__init__(
            path or REF_DIR / "game/libgraphwarrust.so", reference=path is None
        )
        self.old_abi = path is None or rustc_196(path)
        self.root = self.alloc(0x1800)
        writer = self.root + 0xC8
        self.receiver = writer
        if not path:
            self.entry = 0x4F0610
        else:
            direct = {
                p
                for p, n in self.symbols
                if n.endswith("::GraphwarVideoWriter>::write_video")
            }
            if direct:
                [self.entry] = direct
            else:
                self.receiver = self.root
                self.entry = self.pick("::VideoCaptureHost>::write_video")
        self.stream = self.alloc(17)
        self.wr(writer, words(17, self.stream, 17))
        self.wr(writer + 0x14F0, pack("<II", 38, 26))
        self.path = self.alloc(24)
        self.c_alloc = self.alloc(0x1220)
        self.mux = self.alloc(8)
        self.bind(path)
        self.hooks[self.one("__rustc::__rust_dealloc")] = self.free
        self.hooks[self.one("__rustc::__rust_alloc")] = self.allocate

    def host(self, u, name):
        if name == "malloc":
            assert u.reg_read(DI) == 0x1220
            return self.c_alloc
        return super().host(u, name)

    def bind(self, path):
        def points(ref, suffix, func, trace=False, optional=False):
            if not path:
                pcs = {ref}
            else:
                pcs = {pc for pc, n in self.symbols if n.endswith(suffix)}
                assert pcs or optional, suffix
            for pc in pcs:
                if trace:
                    self.uc.hook_add(UC_HOOK_CODE, func, begin=pc, end=pc)
                else:
                    assert pc not in self.hooks
                    self.hooks[pc] = func
                    self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

        def add(op):
            def inner(u):
                return self.godot(op, *(u.reg_read(r) for r in (DI, SI, DX, CX)))

            return inner

        points(0x461470, ">::init_video", self.init)
        points(0x73A3F0, "minimp4::writer::write_mp4", self.stream_write)
        points(0x73CDC0, "MP4E_close", self.close)
        points(0x3EAFF0, FILE + "::open::<&alloc::string::String>", add("open"))
        points(
            0x506280,
            BYTE
            + "iter::traits::collect::FromIterator<u8>>::from_iter::<alloc::vec::into_iter::IntoIter<u8>>",
            add("iter"),
        )
        if path:
            points(None, FILE + "::open::<&str>", add("open-str"), optional=True)
            points(
                None, BYTE + "convert::From<&[u8]>>::from", add("slice"), optional=True
            )
        points(0x4076E0, FILE + ">::check_rtti", lambda _: 0)
        points(
            0x405D20, "::ref_counted::re_export::RefCounted>>::check_rtti", lambda _: 0
        )
        points(0x88D750, "::RefCounted>::unreference", add("unref"))
        points(0x8AA340, FORMAT, self.debug, trace=True)
        points(0x5A97E0, ERROR, self.io, trace=True)
        for slot, op in [
            (0x9BAF18, "store_buffer"),
            (0x9BC2B0, "get_error"),
            (0x9BC2C0, "get_open_error"),
        ]:
            points(self.rq(slot) if not path else None, FILE + "::" + op, add(op))
        points(
            self.rq(0x9BA920) if not path else None,
            "<u8 as godot_core::builtin::collections::packed_array_element::PackedElement>::ffi_destroy",
            add("destroy"),
        )

    # Real writer allocation between cursor finalization and FileAccess.
    def allocate(self, u):
        n, align = u.reg_read(DI), u.reg_read(SI)
        if self.events[-1:] == ["close"]:
            assert self.rq(self.cursor + 24) == 0
            assert align == 1 and n == max(8, self.case.size)
            if self.case.fail:
                self.events.append("oom")
                return 0
            self.events.append(("copy", n))
            self.copy = self.new(n, align)
            self.tracked[self.copy] = "free-copy"
            return self.copy
        return self.new(n, align)

    def free(self, u):
        p = u.reg_read(DI)
        label = self.tracked.pop(p, None)
        if label:
            if label == "track":
                assert self.rd(p, 1) == b"\0"
            self.events.append(label)
        return self.discard(p, u.reg_read(SI), u.reg_read(DX))

    def init(self, u):
        muxer, w, h, flag, label, size = (
            u.reg_read(r) for r in (DI, SI, DX, CX, R8, R9)
        )
        assert (w, h, flag, size) == (38, 26, 0, len(TRACK))
        assert self.rd(label, size) == TRACK
        self.cursor = self.rq(muxer + 24)
        assert self.rd(muxer, 48) == words(0, 8, 0, self.cursor, 0, self.c_alloc)
        assert self.rd(self.cursor, 32) == words(0, 1, 0, 0)
        track = self.new(size + 1, 1)
        names = self.new(16, 8)
        self.tracked.update({track: "track", names: "names"})
        self.wr(track, TRACK + b"\0")
        self.wr(names, words(track, size + 1))
        self.wr(muxer, words(1, names, 1, self.cursor, self.mux))
        self.events.append("init")

    def stream_write(self, u):
        assert tuple(u.reg_read(r) for r in (DI, SI, DX, CX)) == (
            self.c_alloc,
            60,
            self.stream,
            17,
        )
        self.events.append("stream")

    def close(self, u):
        assert u.reg_read(DI) == self.mux
        n = self.case.size
        self.buffer = self.new(n + 19, 1)
        self.wr(self.buffer, self.data)
        # A cursor at the end, with spare capacity, distinguishes reading
        # the full contents from consuming only the remainder.
        self.wr(self.cursor, words(n + 19, self.buffer, n, n))
        self.tracked[self.buffer] = "cursor"
        self.events.append("close")
        return 0

    def godot(self, op, a, b, c, d):
        k = self.case
        if op in ("open", "open-str"):
            if op == "open":
                assert (
                    self.rd(b, 24) == words(len(PATH) + 7, self.path_ptr, len(PATH))
                    and c == 2
                )
                if k.size:
                    assert self.copy not in (1, self.buffer)
                    assert self.rd(self.copy, k.size) == self.data
            else:
                assert (b, c, d) == (self.path_ptr, len(PATH), 2)
            assert self.rq(self.cursor + 24) == k.size
            assert self.rd(self.path_ptr, len(PATH)) == PATH
            self.wr(a, words(int(k.present)) + HANDLE)
            self.events.append(op)
            return a
        if op in ("iter", "slice"):
            if op == "iter":
                ptr, start, cap, end = unpack("<4Q", self.rd(b, 32))
                assert (ptr, start, cap, end) == (
                    self.copy,
                    self.copy,
                    max(8, k.size) if k.size else 0,
                    self.copy + k.size,
                )
                if cap:
                    assert self.rd(start, k.size) == self.data
                    assert self.tracked.pop(ptr) == "free-copy"
                    self.discard(ptr, cap, 1)
            else:
                assert (b, c) == (self.buffer, k.size)
                assert self.rd(b, c) == self.data
            self.packed = a
            self.wr(a, ARRAY)
            self.events.append(op)
            return a
        if op in ("store_buffer", "get_error", "unref"):
            assert self.rd(a, 16) == HANDLE
        if op == "store_buffer":
            assert b == self.packed and self.rd(b, 16) == ARRAY
            self.events.append("store")
            return int(k.store)
        if op == "destroy":
            assert a == self.packed and self.rd(a, 16) == ARRAY
        self.events.append(op)
        return {
            "get_error": k.error,
            "get_open_error": k.open_error,
            "unref": 0,
            "destroy": 0,
        }[op]

    def debug(self, u, *args):
        assert self.u32(u.reg_read(DI)) == (self.case.error or self.case.open_error)
        self.events.append("debug")

    def string(self, ptr):
        cap, p, n = unpack("<3Q", self.rd(ptr, 24))
        assert n <= cap <= 128
        return self.rd(p, n) if n else b""

    # ErrorKind::Other and std::io::Error box layout changed after Rust 1.96.
    def io(self, u, *args):
        assert (u.reg_read(DI) & 255) == (40 if self.old_abi else 42)
        self.events.append(("io", self.string(u.reg_read(SI))))

    def run(self, case):
        self.case = case
        self.data = bytes((i * 37 + 11) & 255 for i in range(case.size))
        self.events = []
        self.copy = 1
        self.path_ptr = self.new(len(PATH) + 7, 1)
        self.wr(self.path_ptr, PATH)
        self.wr(self.path, words(len(PATH) + 7, self.path_ptr, len(PATH)))
        self.tracked = {self.path_ptr: "path"}
        result = self.invoke(self.entry, self.receiver, self.path)
        assert not self.tracked, self.tracked
        assert self.rq(self.root + 0xC8 + 8) == self.stream
        if result == 0:
            self.events.append("ok")
        elif result & 3 == 3:
            assert result == 0x2600000003  # ErrorKind::OutOfMemory on both compilers
            self.events.append("no-memory")
        else:
            assert result & 3 == 1
            offset, kind = (16, 40) if self.old_abi else (32, 42)
            assert self.rd(result - 1 + offset, 1) == bytes([kind])
            self.events.append(("err", self.string(self.rq(result - 1))))
        return self.events


def validate(case, previous, events):
    want = expected(case, previous)
    assert events == want, (case, previous, events, want)


def negative(case, previous, events):
    mutations = [events[:i] + events[i + 1 :] for i in range(len(events))]
    for i in range(len(events) - 1):
        if events[i] != events[i + 1]:
            mutations.append(events[:i] + events[i : i + 2][::-1] + events[i + 2 :])
    mutations.append(expected(case, not previous))
    for row in mutations:
        try:
            validate(case, previous, row)
        except AssertionError:
            continue
        raise AssertionError(("accepted change", case, row))
    return len(mutations)


def run(path, previous, controls):
    probe = Check(path)
    rejected = 0
    for case in CASES:
        events = probe.run(case)
        validate(case, previous, events)
        if controls:
            rejected += negative(case, previous, events)
    print(
        "previous" if previous else "owned",
        hex(probe.entry),
        len(CASES),
        "cases, rejected",
        rejected,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", action="append", type=Path, default=[])
    parser.add_argument("--previous", action="append", type=Path, default=[])
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    if any(
        cpu != 62 for cpu in player_elf_machines(args.player, args.previous).values()
    ):
        parser.error("expected x86-64 Linux ELF")
    run(None, False, args.negative)
    for p in args.previous:
        run(p, True, args.negative)
    for p in args.player:
        run(p, False, args.negative)


if __name__ == "__main__":
    main()
