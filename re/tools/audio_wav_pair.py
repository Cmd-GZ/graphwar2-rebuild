#!/usr/bin/env python3
"""Compare the compiled Linux player's in-constructor WAV read to the original.

Use synthetic handles and stop at new_cyclic_in or before unwinding.
The 13th fixture checks a later missing Button on the original only.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE
from audio_start_oracle import rows, OUT
from player_machine import Machine, DI, SI, DX, R8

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


class Player(Machine):
    def __init__(self, path):
        super().__init__(path)
        self.new = self.one(NEW)
        self.results = []
        self.events = []
        self.bind(
            self.pick(
                "save_load::load::<godot_core::gen::classes::audio_stream_mp3::re_export::AudioStreamMp3, &str>"
            ),
            self.mp3,
        )
        self.bind(self.pick("::FileAccess>::get_file_as_bytes::<&str>"), self.wav)
        element = "<u8 as godot_core::builtin::collections::packed_array_element::PackedElement>::"
        self.bind(self.one(element + "op_is_empty"), lambda _: int(not self.data))
        self.bind(self.one(element + "ffi_index_const"), self.base_ptr)
        self.bind(self.one(element + "op_size"), lambda _: len(self.data))
        self.bind(
            self.one("std::io::stdio::_eprint"), lambda _: self.events.append("stderr")
        )
        self.bind(self.one("core::result::unwrap_failed"), self.panic)
        self.bind(self.one(CYCLIC), self.done)
        for name, tag in [
            ("<hound::read::WavReader<&[u8]>>::new", "read"),
            (MAPPED, "map"),
        ]:
            site = self.one(name)
            self.uc.hook_add(
                UC_HOOK_CODE,
                lambda *_, t=tag: self.events.append(t),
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
        self.events.append("wav")
        self.wr(u.reg_read(DI), bytes(16))
        return u.reg_read(DI)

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

    def done(self, u):
        # Read the captured Rc<Vec<i16>> before the closure starts looking for the button.
        capture = u.reg_read(DI)
        pcm = self.rq(capture + 16)
        assert (self.rq(pcm), self.rq(pcm + 8)) == (1, 1)
        n = self.rq(pcm + 32)
        assert n <= 4
        data = self.rd(self.rq(pcm + 24), 2 * n) if n else b""
        raise Stop("samples", list(struct.unpack(f"<{n}h", data)))

    def run(self, r):
        self.data = bytes(r["wav"])
        self.buf = self.alloc(max(1, len(self.data)))
        if self.data:
            self.wr(self.buf, self.data)
        self.events.clear()
        try:
            self.invoke(self.new, 0, 0, 0, 0)
        except Stop as result:
            got = result.args
        else:
            raise AssertionError("constructor ran past the Rc boundary")
        early = ["mp3"] * 5 + ["wav", "read"]
        line = r["panic"][0] if r["panic"] else None
        if line == 245:
            assert self.events == early + ["stderr", "stderr"], self.events
        else:
            assert self.events == early + ["map"], self.events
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
    for path in args.player:
        vm = Player(path)
        for row in truth[:-1]:
            vm.run(row)
        assert Counter(n for n, _ in vm.results) == {245: 4, 247: 3}
        sites = {n: loc for n, loc in vm.results}
        assert (
            all(sites[n] == loc for n, loc in vm.results) and sites[245] != sites[247]
        )
        print("WAV: five PCM matches, distinct reader and sample failures", sites)


if __name__ == "__main__":
    main()
