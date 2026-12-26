#!/usr/bin/env python3
"""Check the Linux x86-64 GraphwarVideoWriter constructor in Unicorn.

Run --check without paths for the pinned original. --player compares an unstripped
video player, --previous checks the older Result-returning negative control.
Only constructor entries run. No frames, media files, Godot or native dlopen.
The last test forces WelsCreateSVCEncoder to return -1 and stops at unwrap.
"""

import argparse
import struct
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_CODE

from linux_oracle import REF_DIR
from player_machine import DI, DX, IP, R8, SI, SP, Machine

REFERENCE = REF_DIR / "game/libgraphwarrust.so"
MASK = 0xFFFFFFFF
SIZES = (
    (36, 32),
    (32, 32),
    (1, 1),
    (1, 2),
    (2, 1),
    (31, 32),
    (32, 31),
    (37, 25),
    (0, 0),
    (0, 31),
    (33, 0),
    *((d, 0) for d in (0x7FFFFFFF, -0x80000000, -2, -1)),
    *((0, d) for d in (0x7FFFFFFF, -0x80000000, -2, -1)),
)
UNWRAP = b"called `Result::unwrap()` on an `Err` value"
SOURCE = b"src/graphwar_video_writer.rs"


def check(ok, detail):
    if not ok:
        raise AssertionError(detail)


def even(d):
    return (d + (d & 1)) & MASK


def check_previous_guards(m):
    """Identify both signed checks statically, without a huge nonzero frame."""
    code = list(Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(m.rd(m.entry, 160), m.entry))
    start = next(i for i, (_, _, op, _) in enumerate(code) if op == "test")
    pc = [row[0] for row in code[start:]]
    asm = [f"{op} {args}" for _, _, op, args in code[start:]]
    check(
        asm[9:15]
        == [
            "mov ebx, esi",
            "and ebx, 1",
            "add ebx, esi",
            "mov ebp, edx",
            "and ebp, 1",
            "add ebp, edx",
        ],
        ("old 32-bit roundup", asm[9:15]),
    )
    for error, (i, x, y) in enumerate(((0, "esi", "edx"), (15, "ebx", "ebp"))):
        check(
            asm[i : i + 8]
            == [
                f"test {x}, {x}",
                "setg al",
                f"test {y}, {y}",
                "setg r8b",
                "test al, r8b",
                f"jne {pc[i + 9]:#x}",
                f"mov byte ptr [rdi + 8], {error}",
                "mov qword ptr [rdi], 0xffffffffffffffff",
            ],
            ("old positive dimension guard", asm[i : i + 8]),
        )
    check(asm[8] == asm[23] and asm[8].startswith("jmp "), "old common error return")
    print(
        f"static signed guards: raw {pc[0]:#x} -> Empty, rounded {pc[15]:#x} -> SizeMismatch"
    )


class Probe(Machine):
    def alloc(self, n, align=16):
        # Machine creates 64 KiB of TLS. Constructor allocations are much smaller.
        check(0 < n <= 65536 and 0 < align <= 65536, ("allocation", n, align))
        return super().alloc(n, align)

    def host(self, u, name):
        if name in ("malloc", "_Znwm"):
            return self.alloc(u.reg_read(DI))
        check(
            name in ("memcpy", "memset", "memmove") and u.reg_read(DX) <= 65536,
            ("unexpected import or byte count", name, u.reg_read(DX)),
        )
        return super().host(u, name)

    def __init__(self, path):
        self.reference = path is None
        super().__init__(path or REFERENCE, reference=self.reference)
        if self.reference:
            self.entry, enc, create, yuv, unwrap = (
                0x4F0BB0,
                0x6E1340,
                0x6F12C0,
                0x6E1670,
                0x925430,
            )
            slots = (0x9BAC98, 0x9BC2C8, 0x9BE180, 0x9BE188, 0x9BC2D0, 0x9BA678)
            check(
                tuple(map(self.rq, slots))
                == (0x3C2530, enc, 0x6E17B0, create, yuv, unwrap),
                "unexpected reference relocations",
            )
            forbidden = (0x4F0E20, 0x485E80, 0x4F0610, 0x3EAFF0)
        else:
            self.entry = self.pick("::GraphwarVideoWriter>::new")
            enc = self.one("<openh264::encoder::Encoder>::new")
            create = self.one("WelsCreateSVCEncoder")
            yuv = self.one("<openh264::formats::yuv::YUVBuffer>::new")
            unwrap = self.one("core::result::unwrap_failed")
            forbidden = [
                pc
                for pc, name in self.symbols
                if name.startswith(
                    (
                        "<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>::add_frame",
                        "<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>::write_video",
                        "<openh264::encoder::Encoder>::encode_at",
                        "<minimp4::Mp4Muxer>::",
                    )
                )
            ]
        for pc in forbidden:
            self.uc.hook_add(UC_HOOK_CODE, self.forbid, begin=pc, end=pc)
        self.uc.hook_add(
            UC_HOOK_CODE, lambda *_: self.calls.append("encoder"), begin=enc, end=enc
        )
        self.uc.hook_add(UC_HOOK_CODE, self.create, begin=create, end=create)
        self.uc.hook_add(UC_HOOK_CODE, self.yuv, begin=yuv, end=yuv)
        self.uc.hook_add(UC_HOOK_CODE, self.unwrap, begin=unwrap, end=unwrap)
        self.hooks[create] = lambda _: -1
        print(
            f"new={self.entry:#x} Encoder={enc:#x} WelsCreate={create:#x} YUV={yuv:#x}"
        )

    def forbid(self, u, pc, *_):
        raise AssertionError(("unexpected frame or file operation", hex(pc)))

    def create(self, u, pc, *args):
        self.calls.append("create")
        check(self.rq(u.reg_read(DI)) == 0, "nonempty output handle")
        if self.fail:
            self._dispatch(u, pc, *args)

    def yuv(self, u, *_):
        dims = u.reg_read(SI), u.reg_read(DX)
        check(dims[0] * dims[1] <= 4096, ("unsafe YUV area", dims))
        self.calls.append(dims)

    def unwrap(self, u, *_):
        check(self.fail and u.reg_read(SI) == len(UNWRAP), "unexpected unwrap")
        check(self.rd(u.reg_read(DI), len(UNWRAP)) == UNWRAP, "unwrap message")
        check(self.rq(u.reg_read(DX) + 24) == (1 << 64) - 1, "injected error code")
        p, n, line, col = struct.unpack("<QQII", self.rd(u.reg_read(R8), 24))
        check(n == len(SOURCE) and self.rd(p, n) == SOURCE, "unwrap source")
        ret = self.rq(u.reg_read(SP))
        if self.reference:
            check((ret, line, col) == (0x4F0DCA, 61, 37), "original unwrap caller")
        print(
            f"forced failure -> unwrap at {SOURCE.decode()}:{line}:{col}, return PC {ret:#x}"
        )
        self.calls.append("unwrap")
        u.reg_write(IP, self.RET_SENTINEL)
        u.emu_stop()

    def run(self, w, h, summary, fail=False):
        self.calls, self.fail = [], fail
        p = self.alloc(0x1500)
        self.wr(p, b"\xa5" * 0x1500)
        ret = self.invoke(self.entry, p, w & MASK, h & MASK, summary)
        if "unwrap" in self.calls:
            check(self.calls == ["encoder", "create", "unwrap"], self.calls)
            return "unwrap"
        check(ret == p, "structure return")
        if self.rq(p) == (1 << 64) - 1:
            code = self.rd(p + 8, 1)[0]
            check(self.calls == (["encoder", "create"] if fail else []), self.calls)
            return ("Empty", "SizeMismatch", "Encoder")[code]
        fw, fh = even(w), even(h)
        length = fw * fh * 3 // 2
        check(self.calls == ["encoder", "create", (fw, fh)], (w, h, self.calls))
        stream = struct.unpack("<3Q", self.rd(p, 24))
        cap, ptr, size, a, b = struct.unpack("<5Q", self.rd(p + 24, 40))
        head = struct.unpack("<QI4xQ4IB", self.rd(p + 0x14D0, 41))
        check(stream == (0, 1, 0), stream)
        check((cap, size, a, b) == (length, length, fw, fh), (cap, size, a, b))
        if length:
            check(
                self.blocks.get(ptr) == (size, 1) and self.rd(ptr, size) == bytes(size),
                "YUV",
            )
        else:
            check(ptr == 1, "empty YUV pointer")
        ns = 500_000_000 if summary else 16_666_667
        check(head == (0, ns, 0, w & MASK, h & MASK, fw, fh, summary), head)
        return stream, (cap, size, a, b), head


def exercise(path=None, previous=False, reference=None, verbose=False):
    m = Probe(path)
    if previous:
        check_previous_guards(m)
    results = {}
    for w, h in SIZES:
        check(abs(w) <= 64 and abs(h) <= 64 or w * h == 0, "unsafe dimensions")
        for summary in (0, 1):
            key = w, h, summary
            result = results[key] = m.run(*key)
            if verbose:
                print(key, result)
            if previous and (w <= 0 or h <= 0):
                # A zero side hits the first guard, even when the other side
                # rounds to 0x80000000. Do not run huge nonempty frames.
                check(result == "Empty", (key, result))
            else:
                check(isinstance(result, tuple), (key, result))
                if reference is not None:
                    check(result == reference[key], (key, result, reference[key]))
    failure = m.run(36, 32, 0, fail=True)
    check(failure == ("Encoder" if previous else "unwrap"), failure)
    rejects = list(results.values()).count("Empty")
    print(f"{len(results)} cases, {rejects} Empty, injected error -> {failure}")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--player", type=Path)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    reference = exercise(verbose=args.verbose)
    for path, previous in ((args.previous, True), (args.player, False)):
        if path:
            check(not path.samefile(REFERENCE), "expected a rebuild library")
            exercise(path, previous, reference, args.verbose)


if __name__ == "__main__":
    main()
