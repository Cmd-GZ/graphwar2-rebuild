#!/usr/bin/env python3
"""Compare the compiled Linux player's in-constructor WAV read to the original.

Use synthetic Godot objects and RIFF bytes. Poison the Godot buffer at release.
Observe the player's captured PCM at new_cyclic_in. Supply a control to that
call and stop backend subscriptions at their entry. Errors stop before unwinding.
The 13th fixture checks a later missing Button on the original only.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE
from audio_resource_paths import InlineBytes, linux_bytes
from audio_start_oracle import Startup, rows, OUT
from player_machine import Machine, DI, SI, DX, CX, R8

OWNER = "gw2_rebuild::graphwar_audio_control::GraphwarAudioControl"
NEW = f"<{OWNER}>::new"
SAMPLES = "hound::read::WavSamples<&[u8], i16>"
MAPPED = (
    "<alloc::vec::Vec<i16> as alloc::vec::spec_from_iter_nested::SpecFromIterNested<i16, "
    f"core::iter::adapters::map::Map<{SAMPLES}, {NEW}::{{closure#0}}>>>::from_iter"
)
CYCLIC = f"<alloc::rc::Rc<core::cell::RefCell<{OWNER}>>>::new_cyclic_in::<{NEW}::{{closure#1}}>"


class Stop(Exception):
    pass


class Transfer(Startup):
    """Observe copying, PackedByteArray destruction, decoding and deallocation on 2.0.60."""

    def constructor(self):
        self.packed = self.src = None
        self.copy = 1
        self.steps = []
        for a in (0x4BFC4A, 0x4BF6AD, 0x4BF6C3, 0x4BFB7F):
            self.trace(a, self.lifetime)
        out = super().constructor()
        expected = (["copy"] if self.wav else []) + ["destroy", "read"]
        if out:
            expected.append("free")
        assert self.steps == expected, (self.case, self.steps)
        return out

    def read_wav(self, u):
        self.packed = u.reg_read(DI)
        return super().read_wav(u)

    def lifetime(self, u, pc):
        a, b, c = (u.reg_read(r) for r in (DI, SI, DX))
        if pc == 0x4BFC4A:
            assert c == len(self.wav) and self.sizes[a] == c and a != b
            assert self.rd(b, c) == self.wav
            self.src, self.copy = b, a
            self.steps.append("copy")
        elif pc == 0x4BF6AD:
            assert a == self.packed and bool(self.src) == bool(self.wav)
            if self.wav:
                self.wr(self.src, bytes(len(self.wav)))
            self.steps.append("destroy")
        elif pc == 0x4BF6C3:
            assert (b, c) == (self.copy, len(self.wav))
            assert not c or self.rd(b, c) == self.wav
            self.steps.append("read")
        else:
            assert (a, b, c) == (self.copy, len(self.wav), 1)
            assert self.weak == [3, 4, 5, 6]
            self.steps.append("free")


class Player(Machine):
    def __init__(self, path):
        super().__init__(path)
        self.entry = self.one(NEW)
        self.results = []
        self.events = []
        self.bind(
            self.pick(
                "save_load::load::<godot_core::gen::classes::audio_stream_mp3::re_export::AudioStreamMp3, &str>"
            ),
            self.mp3,
        )
        reader = linux_bytes(self, path)
        self.inline = reader if isinstance(reader, InlineBytes) else None
        self.bind(self.inline.dispatch if self.inline else reader, self.wav)
        element = "<u8 as godot_core::builtin::collections::packed_array_element::PackedElement>::"
        self.bind(self.one(element + "op_is_empty"), lambda _: int(not self.data))
        self.bind(self.one(element + "ffi_index_const"), self.base_ptr)
        self.bind(self.one(element + "op_size"), lambda _: len(self.data))
        self.bind(
            self.one("std::io::stdio::_eprint"), lambda _: self.events.append("stderr")
        )
        self.bind(self.one("core::result::unwrap_failed"), self.panic)
        self.bind(self.one(element + "ffi_destroy"), self.destroy)
        self.bind(self.one(CYCLIC), self.capture)
        self.bind(self.pick("::GraphwarBackend>::subscribe_to_event"), self.subscribe)
        free = self.one("__rustc::__rust_dealloc")
        dealloc = self.hooks[free]

        def release(u):
            if u.reg_read(DI) == self.copy:
                self.events.append("free")
            return dealloc(u)

        self.hooks[free] = release
        for name, tag in [
            ("<hound::read::WavReader<&[u8]>>::new", "read"),
            (MAPPED, "map"),
        ]:
            site = self.one(name)
            self.uc.hook_add(
                UC_HOOK_CODE,
                lambda u, *_, t=tag: self.observe(u, t),
                begin=site,
                end=site,
            )

    def bind(self, addr, fn):
        assert addr not in self.hooks
        self.hooks[addr] = fn
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=addr, end=addr)

    def mp3(self, u):
        self.events.append("mp3")
        u.reg_write(DX, 201)
        return 101

    def wav(self, u):
        if self.inline:
            ptr, length = self.inline.arguments()
        else:
            ptr, length = u.reg_read(SI), u.reg_read(DX)
        assert length == len(b"res://sounds/humm.wav") and self.rd(ptr, length) == b"res://sounds/humm.wav"
        self.events.append("wav")
        self.packed = u.reg_read(DI)
        self.wr(self.packed, bytes(16))
        return u.reg_read(DI)

    def host(self, u, name):
        if name in ("memcpy", "memmove") and u.reg_read(SI) == self.buf:
            assert self.data and u.reg_read(DX) == len(self.data)
            self.copy = u.reg_read(DI)
            assert self.copy != self.buf and self.blocks[self.copy] == (
                len(self.data),
                1,
            )
            self.events.append("copy")
        return super().host(u, name)

    def observe(self, u, tag):
        if tag == "read":
            assert self.events[-1:] == ["destroy"], ("WAV input buffer lifetime", self.events)
            assert u.reg_read(SI) == self.copy and u.reg_read(DX) == len(self.data)
            assert not self.data or self.rd(self.copy, len(self.data)) == self.data
        self.events.append(tag)

    def destroy(self, u):
        assert u.reg_read(DI) == self.packed
        if self.data:
            self.wr(self.buf, bytes(len(self.data)))
        self.events.append("destroy")

    def base_ptr(self, u):
        assert u.reg_read(SI) == 0
        return self.buf

    def panic(self, u):
        loc = u.reg_read(R8)
        assert (
            self.rd(self.rq(loc), self.rq(loc + 8)) == b"src/graphwar_audio_control.rs"
        )
        assert (
            self.rd(u.reg_read(DI), u.reg_read(SI))
            == b"called `Result::unwrap()` on an `Err` value"
        )
        raise Stop("unwrap", self.u32(loc + 16), self.u32(loc + 20))

    def capture(self, u):
        # Read the captured Rc<Vec<i16>> before the closure starts looking for the button.
        capture = u.reg_read(DI)
        pcm = self.rq(capture + 16)
        assert (self.rq(pcm), self.rq(pcm + 8)) == (1, 1)
        n = self.rq(pcm + 32)
        assert n <= 4
        data = self.rd(self.rq(pcm + 24), 2 * n) if n else b""
        self.samples = list(struct.unpack(f"<{n}h", data))
        self.events.append("cyclic")
        self.control = self.alloc(0x120)
        self.wr(self.control, struct.pack("<7Q", 1, 2, 0, 0, 0, 0, self.control))
        return self.control

    def subscribe(self, u):
        # The weak pointer stored in the box must refer to the captured control.
        assert self.rq(u.reg_read(CX)) == self.control
        assert self.rq(self.control + 16) == (1 << 64) - 1
        self.weak.append(self.rq(self.control + 8))
        self.names.append(self.rd(u.reg_read(SI), u.reg_read(DX)).decode())
        self.events.append("subscribe")

    def run(self, r, names):
        self.data = bytes(r["wav"])
        self.buf = self.alloc(max(1, len(self.data)))
        if self.data:
            self.wr(self.buf, self.data)
        self.events.clear()
        self.copy, self.weak, self.names = 1, [], []
        try:
            ctrl = self.invoke(self.entry, 0, 0, 0, 0)
        except Stop as result:
            got = result.args
        else:
            assert ctrl == self.control and self.rq(ctrl + 16) == 0
            got = ("samples", self.samples)
        early = (
            ["mp3"] * 5
            + ["wav"]
            + (["copy"] if self.data else [])
            + ["destroy", "read"]
        )
        line = r["panic"][0] if r["panic"] else None
        expected = early + (["stderr", "stderr"] if line == 245 else ["map"])
        if line is None:
            expected += ["cyclic"] + ["subscribe"] * 4 + ["free"]
        assert self.events == expected, self.events
        assert self.weak == r["weak"] and self.names == names, self.names
        if line in (245, 247):
            assert got[0] == "unwrap", got
            self.results.append((line, got[1:]))
        else:
            assert got == ("samples", r["pcm"]), got
        print(r["case"], *got)


def macos():
    """Look up both closure types and distinguish the two unwrap locations."""
    from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64
    from macos_closures import direct_calls
    from macos_symbols import Mach, slices

    ctor, mapped, cyclic = (
        name.replace("gw2_rebuild", "graphwarrust") for name in (NEW, MAPPED, CYCLIC)
    )
    for arch, data in slices().items():  # fingerprint-checked 2.0.60
        m = Mach(arch, data, extra_crates=(b"hound", b"unwrap_failed"))
        arm = arch == "arm64"
        cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
        cs.detail = True
        new, vec = m.one(ctor), m.one(mapped)
        print(arch, "new", hex(new))

        def calls(src, name, count=1):
            dst = m.one(name)
            sites = [s for s, t in direct_calls(m, src) if t == dst]
            assert len(sites) == count, (arch, name, sites)
            print(" ", ",".join(map(hex, sites)), "->", hex(dst), name.split("::")[-1])
            return sites

        assert (
            calls(new, "<hound::read::WavReader<&[u8]>>::new")
            < calls(new, mapped)
            < calls(new, cyclic)
        )
        step = calls(
            vec, f"<{SAMPLES} as core::iter::traits::iterator::Iterator>::next", 2
        )
        for src, expected, count in [(new, (245, 41), 1), (vec, (247, 71), 2)]:
            ins = list(cs.disasm(m.span(src), src))
            ids = {i.address: j for j, i in enumerate(ins)}
            fails = calls(src, "core::result::unwrap_failed", count)
            for pc in fails:
                j = ids[pc]

                # Last argument setup uses RIP-relative LEAs or ADRP/ADD pairs.
                def ptr(k):
                    if arm:
                        a, b = ins[j - 8 + 2 * k : j - 6 + 2 * k]
                        r = ["x0", "x3", "x4"][k]
                        assert a.mnemonic == "adrp" and a.op_str.startswith(r + ", ")
                        assert b.mnemonic == "add" and b.op_str.startswith(
                            r + ", " + r + ", "
                        )
                        return a.operands[1].imm + b.operands[2].imm
                    a = ins[j - 5 + k]
                    assert a.mnemonic == "lea" and a.op_str.startswith(
                        ["rdi", "rcx", "r8"][k] + ", [rip + "
                    )
                    return a.address + a.size + a.operands[1].mem.disp

                msg, table, loc = map(ptr, range(3))
                assert ins[j - 1].mnemonic == "mov" and ins[j - 1].op_str == (
                    "w1, #0x2b" if arm else "esi, 0x2b"
                )
                assert (
                    data[msg : msg + 43]
                    == b"called `Result::unwrap()` on an `Err` value"
                )
                drop, _, _, fmt = struct.unpack_from("<4Q", data, table)
                assert drop in m.names["core::ptr::drop_glue::<hound::Error>"]
                assert fmt in m.names["<hound::Error as core::fmt::Debug>::fmt"]
                fp, n, line, col = struct.unpack_from("<QQII", data, loc)
                assert (
                    data[fp : fp + n] == b"src/graphwar_audio_control.rs"
                    and (line, col) == expected
                )
                print(
                    f"   {pc:#x}: msg={msg:#x} drop={drop:#x} fmt={fmt:#x} loc={loc:#x} {line}:{col}"
                )
            if src == vec:
                for k, pc in enumerate(step):
                    j = ids[pc]
                    load_arg, store_arg = (
                        [
                            ("w22, [sp, #0x38]", "w22, [x0]"),
                            ("w22, [sp, #0x38]", "w22, [x21, x20, lsl #1]"),
                        ]
                        if arm
                        else [
                            ("r15d, word ptr [rbp - 0x70]", "word ptr [rax], r15w"),
                            (
                                "r13d, word ptr [rbp - 0x70]",
                                "word ptr [rbx + r14*2], r13w",
                            ),
                        ]
                    )[k]
                    (load,) = [i for i in ins[j + 1 : j + 10] if i.op_str == load_arg]
                    (save,) = [i for i in ins if i.op_str == store_arg]
                    assert (load.mnemonic, save.mnemonic) == (
                        ("ldrh", "strh") if arm else ("movzx", "mov")
                    )
                    pos = ids[load.address]
                    test, err = ins[pos + 1 : pos + 3]
                    assert test.op_str == ("x8, #1" if arm else "eax, -1")
                    assert err.mnemonic == ("b.ne" if arm else "jne")
                    block = ins[ids[err.operands[0].imm] : ids[fails[1 - k]]]
                    assert block and not any(
                        i.mnemonic in ("bl", "call", "jmp", "b", "ret") for i in block
                    )
                    print(
                        f"   {load.address:#x} {load.mnemonic} {load.op_str} -> {save.address:#x} {save.mnemonic} {save.op_str}"
                    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", required=True, type=Path, action="append")
    parser.add_argument(
        "--macos",
        action="store_true",
        help="check the typed map and both unwrap sites in both original Mac libraries",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    if args.macos:
        macos()
    truth = list(rows())
    assert truth == list(map(json.loads, OUT.read_text().splitlines()))
    assert (
        len(truth) == 13
        and truth[-1]["case"] == "missing-button"
        and truth[-1]["panic"] == [255, 90]
    )
    subscriptions = {}
    for row in truth:
        ref = Transfer(row["case"], bytes(row["wav"]))
        assert (ref.samples, ref.panic_at) == (row["pcm"], row["panic"])
        subscriptions[row["case"]] = [name for name, _, _ in ref.callbacks]
    for path in args.player:
        vm = Player(path)
        for row in truth[:-1]:
            vm.run(row, subscriptions[row["case"]])
        assert Counter(n for n, _ in vm.results) == {245: 4, 247: 3}
        sites = {n: loc for n, loc in vm.results}
        assert (
            all(sites[n] == loc for n, loc in vm.results) and sites[245] != sites[247]
        )
        print("WAV: five PCM matches, distinct reader and sample failures", sites)


if __name__ == "__main__":
    main()
