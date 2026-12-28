#!/usr/bin/env python3
"""Compare ARM64 WAV decode in the original Android constructor and clean players.

Run the real reader/iterator, collection, Rc<Vec<i16>> allocation and transfer.
Use synthetic handles, replacing resource calls, stderr, new_cyclic_in and backend
subscription. Stop at unwrap_failed. No game resources or native loader needed.
"""

import argparse
import hashlib
import json
from pathlib import Path
import struct
from collections import Counter

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from unicorn import UC_HOOK_CODE, arm64_const as arm

from audio_resource_paths import (
    InlineBytes,
    android_text,
    android_player_sites,
    check_android_load,
)
from audio_start_oracle import OUT, samples
from audio_wav_pair import CYCLIC, MAPPED, SAMPLES
from crossarch_emu import A64, MAGIC
from module_container_oracle import AndroidOracle

PREVIOUS = "7e14179952811c240a50d29bf247b61d4715e3dd3c5fcda22e973634452d7c5e"
PACKED = (
    "<u8 as godot_core::builtin::collections::packed_array_element::PackedElement>::"
)


class Unwrapped(Exception):
    pass


def inline_reader(vm, new, size, destroy, collect):
    """Find the first four-byte read in a fused constructor, before the RIFF check."""
    body = {
        pc: (op, args)
        for pc, _, op, args in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(
            vm.rd(new, size), new
        )
    }
    (end,) = [pc for pc, ins in body.items() if ins == ("bl", f"#{collect:#x}")]
    (start,) = [
        pc + 4
        for pc, ins in body.items()
        if pc < end and ins == ("bl", f"#{destroy:#x}")
    ]
    read = start + 0x38
    assert read + 0x48 < end
    for delta, op, args in (
        (0, "mov", "x19, xzr"),
        (4, "mov", "w20, #4"),
        (0xC, "mov", "x27, x25"),
        (0x10, "mov", "x23, x26"),
        (0x1C, "b", f"#{read:#x}"),
        (0x38, "sub", "x8, x20, x19"),
        (0x3C, "cmp", "x27, x8"),
        (0x50, "mov", "x1, x23"),
        (0x54, "mov", "x2, x24"),
        (0x78, "mov", "w9, #0x4952"),
        (0x7C, "movk", "w9, #0x4646, lsl #16"),
        (0x80, "cmp", "w8, w9"),
    ):
        assert body[start + delta] == (op, args), "unexpected inline WAV reader"
    assert body[read + 0x20][0] == "bl"
    return read


def inline_steps(vm, collect, size, sample):
    """Locate the three inlined next() tests, including the final None."""
    body = {
        pc: (op, args)
        for pc, _, op, args in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(
            vm.rd(collect, size), collect
        )
    }
    first, loop = [pc for pc, ins in body.items() if ins == ("bl", f"#{sample:#x}")]
    comparisons = [
        pc
        for pc, (op, operands) in body.items()
        if op == "cmp" and operands in {"w9, w10", "w8, w9", "w25, w23", "w23, w8"}
    ]
    assert len(comparisons) == 3, "missing or ambiguous WAV sample bounds"
    head, allocated, back = comparisons
    assert head < first < allocated < back < loop
    assert body[head - 8] == ("ldp", "w10, w9, [x0, #0x10]")
    assert body[head] == ("cmp", "w9, w10")
    assert body[head + 4] == ("b.hs", f"#{first + 16:#x}"), "wrong empty WAV branch"
    assert body[head + 8] == ("add", "w8, w9, #1")
    assert body[first - 4] == ("mov", "x20, x0")
    # (cursor, total, byte offset to exit). Some builds keep the bounds in
    # callee-saved registers across allocation and compare total <= cursor.
    checks = {head: (9, 10, 4)}
    if body[allocated] == ("cmp", "w25, w23"):
        assert body[allocated - 56] == ("ldp", "w25, w23, [x20, #0x10]")
        assert body[allocated - 48] == ("sub", "w8, w25, w23")
        assert body[allocated + 24] == ("b", f"#{back + 8:#x}")
        assert body[back - 8] == ("ldp", "w8, w23, [x20, #0x10]")
        assert body[back] == ("cmp", "w23, w8")
        checks[allocated] = (23, 25, 16)
        checks[back] = (23, 8, 4)
        first_exit = "b.ls"
    else:
        assert body[allocated + 16] == ("b", f"#{back + 8:#x}")
        for pc, load, branch in ((allocated, 20, 8), (back, 8, 4)):
            assert body[pc - load] == ("ldp", "w9, w8, [x20, #0x10]")
            assert body[pc] == ("cmp", "w8, w9")
            checks[pc] = (8, 9, branch)
        first_exit = "b.hs"
    for pc, op in ((allocated, first_exit), (back, "b.hs")):
        branch = checks[pc][2]
        assert body[pc + branch][0] == op, "missing WAV exit branch"
        assert body[pc + branch][1] == body[loop + 12][1]
    assert body[loop + 12][0] == "b.eq"
    finish = int(body[loop + 12][1].removeprefix("#"), 16)
    assert body[finish] == ("ldur", "q0, [sp, #8]")
    assert body[back + 12] == ("add", f"w8, w{checks[back][0]}, #1")
    for call, reg in ((first, "x0"), (loop, "x20")):
        assert body[call - 12] == ("str", f"w8, [{reg}, #0x14]")
    return checks


class Audio:
    def __init__(self, path, *, previous=False):
        self.reference = path is None
        self.previous = previous
        self.vm = vm = (
            AndroidOracle() if self.reference else A64(path.resolve(strict=True))
        )
        self.sha = hashlib.sha256(vm.data).hexdigest()
        if previous:
            assert self.sha == PREVIOUS, self.sha
        if self.reference:
            check_android_load(vm)
            self.new, mp3, wav = 0x4C4964, 0x4B5BB0, 0x41E8A0
        else:
            self.new, mp3, wav = android_player_sites(vm)
        self.inline = wav if isinstance(wav, InlineBytes) else None
        if self.inline:
            wav = self.inline.dispatch
        symbols = android_text(vm)
        self.names = {pc: name for pc, size, name in symbols if size}
        self.inline_read = None
        self.inline_steps = ()

        def one(name):
            (pc,) = [p for p, n in self.names.items() if n == name]
            return pc

        if self.reference:
            read, collect, step, cyclic, sub = (
                0x45FB10,
                0x3B417C,
                0x461878,
                0x41921C,
                0x406E80,
            )
            for addr, signature in zip(
                (read, collect, step, cyclic, sub),
                (
                    "WavReader",
                    "SpecFromIterNested",
                    "WavSamples",
                    "new_cyclic_in",
                    "GraphwarBackend::subscribe_to_event",
                ),
            ):
                assert signature in self.names[addr]
            steps = (step,)
        else:
            collect = one(MAPPED)
            reader = "<hound::read::WavReader<&[u8]>>::new"
            if reader in self.names.values():
                read = one(reader)
            else:
                (size,) = [n for pc, n, _ in symbols if pc == self.new and n]
                self.inline_read = read = inline_reader(
                    vm, self.new, size, one(PACKED + "ffi_destroy"), collect
                )
            iterator = f"<{SAMPLES} as core::iter::traits::iterator::Iterator>::next"
            if iterator in self.names.values():
                steps = (one(iterator),)
            else:
                (size,) = [n for pc, n, _ in symbols if pc == collect and n]
                self.step_bounds = inline_steps(
                    vm, collect, size, one("<i16 as hound::Sample>::read::<&[u8]>")
                )
                steps = self.inline_steps = tuple(self.step_bounds)
            cyclic = one(CYCLIC)
            sub = one(
                "<gw2_rebuild::graphwar_backend::GraphwarBackend>::subscribe_to_event"
            )
        self.site = {
            mp3: "mp3",
            wav: "wav",
            read: "read",
            collect: "collect",
            **dict.fromkeys(steps, "step"),
            cyclic: "cyclic",
            sub: "sub",
            one("std::io::stdio::_eprint"): "stderr",
            one("core::result::unwrap_failed"): "unwrap",
            **{
                one(PACKED + name): name
                for name in ("op_is_empty", "ffi_index_const", "op_size", "ffi_destroy")
            },
        }
        self.panic_sites = {}
        self.exit_sites = {}
        self.rets = {}
        for addr in self.site:
            vm.uc.hook_add(UC_HOOK_CODE, self.enter, begin=addr, end=addr)
        original = vm._do_import

        def imported(name):
            src, n = self.x(1), self.x(2)
            if self.pending_header:
                assert name == "memcpy"
                assert (
                    vm.uc.reg_read(arm.UC_ARM64_REG_LR) - 4 == self.inline_read + 0x20
                )
                assert src == (self.copy if self.raw else 1) and n == min(
                    4, len(self.raw)
                ), "wrong RIFF input"
                self.pending_header = False
            if (
                name in ("memcpy", "memmove")
                and src == self.src
                and "read" not in self.events
            ):
                assert n == len(self.raw) and self.x(0) != self.src
                assert self.x(0) in vm.sizes and vm.sizes[self.x(0)] == n
                self.copy = self.x(0)
                self.events.append("copy")
                self.rets.setdefault(name, set()).add(
                    vm.uc.reg_read(arm.UC_ARM64_REG_LR) - 4
                )
            if name == "free" and self.copy and self.x(0) == self.copy:
                self.events.append("free")
                self.rets.setdefault("free", set()).add(vm.uc.reg_read(arm.UC_ARM64_REG_LR) - 4)
            return original(name)

        vm._do_import = imported
        print(
            "reference"
            if self.reference
            else ("previous" if self.previous else "player"),
            self.sha,
            "new/inline-read/collect/next/cyclic"
            if self.inline_read
            else "new/read/collect/next/cyclic",
            *(hex(n) for n in (self.new, read, collect, *steps, cyclic)),
        )

    def x(self, n):
        return self.vm.uc.reg_read(arm.UC_ARM64_REG_X0 + n)

    def enter(self, u, pc, *_):
        vm = self.vm
        lr = u.reg_read(arm.UC_ARM64_REG_LR)
        name = self.site[pc]
        # For inlined code, LR belongs to a different call.
        inline = pc == self.inline_read or pc in self.inline_steps
        self.rets.setdefault(name, set()).add(pc if inline else lr - 4)
        self.events.append(name)
        x0, x1 = self.x(0), self.x(1)
        if name == "mp3" or name == "wav":
            if name == "wav" and self.inline:
                x0, x1 = self.inline.arguments()
            assert x1 < 100
            self.files.append(vm.rd(x0, x1).decode())
            if name == "mp3":
                u.reg_write(arm.UC_ARM64_REG_X0, 101 + len(self.files))
                u.reg_write(arm.UC_ARM64_REG_X1, 201 + len(self.files))
            else:
                vm.wr(self.x(8), self.tag)
        elif name.startswith(("op_", "ffi_")):
            assert vm.rd(x0, 16) == self.tag
            if name == "ffi_destroy":
                if self.raw:
                    # Invalidate only our own dummy view. The copy must stay intact.
                    vm.wr(self.src, bytes([0xCC]) * len(self.raw))
                vm.wr(x0, bytes(16))
            elif name == "op_is_empty":
                u.reg_write(arm.UC_ARM64_REG_X0, int(not self.raw))
            elif name == "op_size":
                u.reg_write(arm.UC_ARM64_REG_X0, len(self.raw))
            else:
                assert name == "ffi_index_const" and x1 == 0 and self.raw
                u.reg_write(arm.UC_ARM64_REG_X0, self.src)
        elif name == "read":
            if not self.previous:
                assert self.events[-2] == "ffi_destroy", "missing engine buffer drop"
            if pc == self.inline_read:
                assert not self.previous
                assert lr + 0x38 == pc
                assert (self.x(19), self.x(20)) == (0, 4)
                x0, x1 = self.x(23), self.x(27)
                assert (x0, x1) == (self.x(26), self.x(25)), (
                    "unexpected inline WAV slice"
                )
                self.pending_header = True
            assert len(self.raw) == x1, "unexpected WAV byte count"
            if self.raw:
                assert x0 == (self.src if self.previous else self.copy), (
                    "WAV input buffer lifetime",
                    self.events,
                )
                assert vm.rd(x0, x1) == self.raw
            else:
                assert x0 == 1
            return
        elif name == "step" and self.inline_steps:
            index = self.events.count("step") - 1
            assert pc == self.inline_steps[min(index, 2)], "unexpected inline next site"
            reader = self.x(20) if index else x0
            total, cursor = struct.unpack("<II", vm.rd(reader + 16, 8))
            pos, limit, _ = self.step_bounds[pc]
            assert (self.x(pos), self.x(limit)) == (cursor, total)
            assert cursor == index <= total, "unexpected WAV sample index"
            return
        elif name in ("step", "collect"):
            return
        elif name == "unwrap":
            loc, vtable = self.x(4), self.x(3)
            assert (
                x1 == 43
                and vm.rd(x0, x1) == b"called `Result::unwrap()` on an `Err` value"
            )
            drop, _, _, fmt = struct.unpack("<4Q", vm.rd(vtable, 32))
            assert self.names[drop].endswith("hound::Error>"), self.names[drop]
            assert self.names[fmt] == "<hound::Error as core::fmt::Debug>::fmt"
            path, length, line, col = struct.unpack("<QQII", vm.rd(loc, 24))
            assert (
                length == 29 and vm.rd(path, length) == b"src/graphwar_audio_control.rs"
            )
            self.panic_sites.setdefault((line, col), set()).add(lr - 4)
            self.exit_sites.setdefault(self.events.count("step"), set()).add(lr - 4)
            raise Unwrapped(line, col)
        elif name == "cyclic":
            pcm = vm.rq(x0 + 16)
            strong, weak, cap, data, n = struct.unpack("<5Q", vm.rd(pcm, 40))
            assert (strong, weak) == (1, 1) and n <= cap and n <= 4
            self.pcm = list(struct.unpack(f"<{n}h", vm.rd(data, 2 * n))) if n else []
            # Supply a control after recording the actual Rc and samples. This skips button lookup.
            self.ctrl = vm.alloc(0xF0)
            vm.wq(self.ctrl, 1)
            vm.wq(self.ctrl + 8, 2)
            vm.wq(self.ctrl + 0x30, self.ctrl)
            u.reg_write(arm.UC_ARM64_REG_X0, self.ctrl)
        elif name == "sub":
            assert x0 == 333 and self.x(2) < 100
            assert vm.rq(self.x(3)) == self.ctrl and vm.rq(self.ctrl + 8) == 3 + len(
                self.subs
            )
            self.subs.append(vm.rd(x1, self.x(2)).decode())
        else:
            assert name == "stderr"
        u.reg_write(arm.UC_ARM64_REG_PC, lr)

    def case(self, row, ctl):
        vm = self.vm
        self.src = vm.alloc(len(row["wav"]) + 1)
        self.raw = bytes(row["wav"])
        self.tag = struct.pack("<QQ", self.src, len(self.raw))
        if self.raw:
            vm.wr(self.src, self.raw)
        self.events, self.files, self.subs = [], [], []
        self.pending_header = False
        self.copy = self.ctrl = self.pcm = self.panic = None
        try:
            answer = vm.call(self.new, (111, 222, 333, 444), max_steps=1000000)
        except Unwrapped as err:
            self.panic = err.args
        else:
            assert vm.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC
            assert self.ctrl and answer == self.ctrl and vm.rq(self.ctrl + 0x10) == 0
        assert not self.pending_header
        prefix = ["mp3"] * 5 + ["wav", "op_is_empty"]
        if self.raw:
            prefix += ["ffi_index_const", "op_size"]
            if not self.previous:
                prefix.append("copy")
        if not self.previous:
            prefix.append("ffi_destroy")
        prefix.append("read")
        line = row["panic"][0] if row["panic"] else 0
        if line == 245:
            prefix.extend(["stderr", "stderr", "unwrap"])
        else:
            prefix.append("collect")
            steps = (
                5 if row["case"] == "truncated" else 1 if line else len(row["pcm"]) + 1
            )
            prefix += ["step"] * steps
            prefix += (
                ["unwrap"]
                if line
                else ["cyclic"]
                + ["sub"] * 4
                + ["ffi_destroy" if self.previous else "free"]
            )
        assert self.events == prefix, (self.events, prefix)
        if not self.previous:
            assert (
                vm.rd(self.src, len(self.raw)) == bytes([0xCC]) * len(self.raw)
                if self.raw
                else not self.copy
            )
        assert self.files == ctl["files"]
        assert self.subs == ([] if line else [event[0] for event in ctl["callbacks"]])
        assert self.pcm == row["pcm"], (self.pcm, row["pcm"])
        if line:
            assert self.panic
            if self.reference:
                assert list(self.panic) == row["panic"]
        else:
            assert self.panic is None
        print(
            row["case"],
            "steps",
            self.events.count("step"),
            "pcm",
            self.pcm,
            "unwrap",
            self.panic,
        )
        return line, self.panic


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    if not __debug__ or not (args.previous or args.player):
        parser.error(
            "use a symbolized Android --player and/or the pinned --previous, without -O"
        )
    rows = [json.loads(s) for s in OUT.read_text().splitlines()]
    assert [(r["case"], bytes(r["wav"])) for r in rows] == list(samples())
    assert len(rows) == 13 and rows[-1]["case"] == "missing-button"
    ctl = json.loads(
        OUT.with_name("audio_control_truth.jsonl").read_text().splitlines()[0]
    )
    for path, previous in (
        [(None, False)]
        + ([(args.previous, True)] if args.previous else [])
        + [(p, False) for p in args.player]
    ):
        audio = Audio(path, previous=previous)
        fails = [audio.case(r, ctl) for r in rows[:-1]]
        assert Counter(line for line, _ in fails) == {0: 5, 245: 4, 247: 3}
        places = dict(fails)
        assert len(set(places.values())) == 3 and all(
            places[line] == loc for line, loc in fails
        )
        assert (
            len(audio.panic_sites[places[245]]) == 1
            and len(audio.panic_sites[places[247]]) == 2
        )
        assert {n: len(v) for n, v in audio.exit_sites.items()} == {0: 1, 1: 1, 5: 1}
        assert audio.exit_sites[1] != audio.exit_sites[5]
        if path is None:
            assert audio.exit_sites == {0: {0x4C4B54}, 1: {0x3B4340}, 5: {0x3B4300}}
        print(
            "Inline PCs and call sites"
            if audio.inline_read or audio.inline_steps
            else "BL/branch locations",
            {
                n: list(map(hex, sorted(v)))
                for n, v in audio.rets.items()
                if n
                in (
                    "memcpy",
                    "memmove",
                    "ffi_destroy",
                    "read",
                    "step",
                    "collect",
                    "cyclic",
                )
            },
        )
        print(
            "unwrap by next() count",
            {n: hex(next(iter(v))) for n, v in sorted(audio.exit_sites.items())},
        )


if __name__ == "__main__":
    main()
