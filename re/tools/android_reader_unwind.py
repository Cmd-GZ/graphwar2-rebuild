#!/usr/bin/env python3
"""Observe Android load_game publication and inject cleanup at FileAccess release.

Run the actual AArch64 decoder, parser and destructors with a synthetic file
and Godot stubs. Jump to the FDE/LSDA landing pad, stopping at _Unwind_Resume.
Neither a real engine exception nor the caller's cleanup is exercised.
"""

import argparse
import gzip
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as arm

from android_grid import ORIGINAL, REF, eq, pack, symbols
from crossarch_emu import A64, MAGIC
from v3_gap_b6_backend_drop import (
    disasm_arm64,
    parse_elf_eh_frame,
    parse_lsda,
    resolve_arm64_call,
)

FILENAME = b"123"
PATH = b"user://replays/" + FILENAME
EVENTS = (b"hello", b"second")
DATA = gzip.compress(
    b"".join(
        b'{"event":{"GameNameInfo":{"game_name":"' + name + b'"}},"tick":1}\n'
        for name in EVENTS
    ),
    mtime=0,
)
HANDLE = pack(0x1234, 567)
MARK = 0xABBAF00D
EVENT_TAG = (1 << 63) + 29  # GameNameInfo in protocol_field_recount.tsv
STUBS = {
    "::FileAccess": ("open", "get_buffer"),
    "RefCounted": ("unreference",),
    "RawGd": ("check_rtti",),
    "<u8 as ": ("op_is_empty", "ffi_index_const", "op_size", "ffi_destroy"),
}
BLANK = b"\xaa" * 24


class Reader(A64):
    def __init__(self, path):
        super().__init__(path or REF)
        digest = sha256(self.data).hexdigest()
        eq(digest == ORIGINAL, path is None)
        eq(".note.android.ident" in self.secmap, True)
        eq(self.data[16:20], b"\x03\x00\xb7\x00")
        syms = symbols(self)
        [self.load] = [
            a
            for a, _, s in syms
            if "::graphwar_replay_reader::GraphwarReplayReader" in s
            and s.endswith("::load_game")
        ]
        sec = self.secmap[".eh_frame"]
        start, end, lsda = parse_elf_eh_frame(
            self.data, sec["off"], sec["size"], sec["va"]
        )[self.load]
        eq(start < end and lsda > 0, True)
        self.end = end
        self.rows = parse_lsda(self.rd(lsda, 1024), start, lsda)
        self.calls = {
            ins.address: resolve_arm64_call(ins)
            for ins in disasm_arm64(self.rd(start, end - start), start)
            if ins.mnemonic == "bl"
        }
        [self.resume] = {a for a, _, s in syms if s == "_Unwind_Resume"}
        [self.stop] = [a for a, target in self.calls.items() if target == self.resume]
        self.hooks = {}
        for a, _, name in syms:
            method = name.split("::<", 1)[0].split("::")[-1]
            if a not in self.hooks and any(
                k in name and method in v for k, v in STUBS.items()
            ):
                self.hooks[a] = method
                self.uc.hook_add(UC_HOOK_CODE, self.intercept, begin=a, end=a)
        print(f"{digest[:12]} load={start:#x} lsda={lsda:#x} resume={self.stop:#x}")

    def reg(self, i):
        return self.uc.reg_read(arm.UC_ARM64_REG_X0 + i)

    def _do_import(self, name):
        # Android CPU feature detection, generic FP/ASIMD only.
        if name == "__system_property_get":
            eq(self.rd(self.reg(0), 8), b"ro.arch\0")
            self.wr(self.reg(1), b"\0")
            return 0
        if name == "getauxval":
            return {16: 3, 26: 0}[self.reg(0)]
        result = super()._do_import(name)
        if name in ("free", "realloc"):
            p = self.reg(0)
            self.frees.append(p)
            del self.live[p]
        if name in ("malloc", "calloc", "realloc"):
            self.live[result] = self.sizes[result]
        return result

    def intercept(self, u, pc, *_):
        key = self.hooks[pc]
        self.trace.append(key)
        lr = u.reg_read(arm.UC_ARM64_REG_X30)
        x0, x1, x8 = map(self.reg, (0, 1, 8))
        result = 0
        if key == "open":
            eq(x1, 1)
            self.path = self.rq(x0 + 8)
            eq(self.rd(self.path, self.rq(x0 + 16)), PATH)
            self.wr(x8, pack(1) + HANDLE)
        elif key == "get_buffer":
            eq(self.rd(x0, 16), HANDLE)
            eq(x1, 10_000_000)
            self.wr(x8, pack(0, self.data_ptr))
        elif key == "ffi_index_const":
            eq(x1, 0)
            result = self.data_ptr
        elif key == "op_size":
            result = len(DATA)
        elif key == "unreference":
            eq(self.rd(x0, 16), HANDLE)
            eq(self.calls[lr - 4], pc)
            [(lo, hi, pad, action)] = [
                r for r in self.rows if r[0] <= lr - 4 and lr <= r[1]
            ]
            eq((action, self.load <= pad < self.end), (0, True))
            if not self.inject:
                print(f"unref={lr - 4:#x} range={lo:#x}..{hi:#x} pad={pad:#x}")
            self.at_release()
            if self.inject:
                # At function entry LR already points just past the release call.
                u.reg_write(arm.UC_ARM64_REG_X0, MARK)
                u.reg_write(arm.UC_ARM64_REG_X1, 0)
                u.reg_write(arm.UC_ARM64_REG_PC, pad)
                return
        u.reg_write(arm.UC_ARM64_REG_X0, result)
        u.reg_write(arm.UC_ARM64_REG_PC, lr)

    def at_release(self):
        eq(bool(self.writes), self.previous)
        [vec] = [p for p, n in self.live.items() if n == 320]
        self.published = pack(4, vec, len(EVENTS))
        self.owned = {}
        for i, name in enumerate(EVENTS):
            p = vec + 80 * i
            eq(self.rq(p), EVENT_TAG)
            eq(self.rd(p + 72, 4), pack(1)[:4])
            text = self.rq(p + 16)
            eq(self.rd(text, self.rq(p + 24)), name)
            self.owned[text] = len(name)
        self.owned[vec] = 320
        eq(self.live, {self.file: len(FILENAME), self.path: 30, **self.owned})
        eq(self.rd(self.out, 24), self.published if self.previous else BLANK)
        self.first = len(self.frees)

    def run(self, previous, inject):
        self.previous, self.inject = previous, inject
        self.trace, self.frees, self.writes = [], [], []
        # Exclude buffers owned by the test harness. Only the filename is moved in.
        self.live = {}
        self.out, arg = self.alloc(24), self.alloc(24)
        reader = self.alloc(24)
        self.wr(reader, pack(0, 8, 0))
        self.file = self.alloc(len(FILENAME))
        self.live[self.file] = len(FILENAME)
        self.wr(self.file, FILENAME)
        self.wr(arg, pack(len(FILENAME), self.file, len(FILENAME)))
        self.wr(self.out, BLANK)
        self.data_ptr = self.alloc(len(DATA))
        self.wr(self.data_ptr, DATA)

        def track(u, *_):
            self.writes.append(u.reg_read(arm.UC_ARM64_REG_PC))

        hook = self.uc.hook_add(
            UC_HOOK_MEM_WRITE, track, begin=self.out, end=self.out + 23
        )
        try:
            self.call(
                self.load,
                (reader, arg),
                sret=self.out,
                stop_at=self.resume if inject else None,
                max_steps=5_000_000,
            )
        finally:
            self.uc.hook_del(hook)
        eq(
            [s for s in self.trace if s != "check_rtti"],
            "open get_buffer op_is_empty ffi_index_const op_size ffi_destroy unreference".split(),
        )
        if inject:
            eq(self.uc.reg_read(arm.UC_ARM64_REG_X30), self.stop + 4)
            eq(self.reg(0), MARK)
        else:
            eq(self.uc.reg_read(arm.UC_ARM64_REG_PC), MAGIC)
        free_vec = inject and not previous
        eq(
            self.frees[self.first :],
            [self.path] + (list(self.owned) if free_vec else []) + [self.file],
        )
        eq(self.live, {} if free_vec else self.owned)
        eq(self.rd(self.out, 24), BLANK if free_vec else self.published)
        eq(bool(self.writes), not free_vec)
        if inject:
            print(
                f"cleanup path{' -> names -> vec' if free_vec else ''} -> filename, "
                f"outstanding={sorted(self.live.values())}"
            )
        else:
            print(
                f"first store={self.writes[0]:#x}, already published at unreference={previous}"
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="require publication after release",
    )
    parser.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="require historical early publication",
    )
    args = parser.parse_args()
    if not args.player and not args.previous:
        parser.error("provide --player and/or --previous with a symbolized Android ELF")
    if set(args.player) & set(args.previous):
        parser.error("do not supply a library in both roles")
    for path in [None, *args.player, *args.previous]:
        vm = Reader(path)
        for inject in (False, True):
            vm.run(path in args.previous, inject)
    print("PASS synthetic Android ARM64 normal read and injected cleanup")


if __name__ == "__main__":
    main()
