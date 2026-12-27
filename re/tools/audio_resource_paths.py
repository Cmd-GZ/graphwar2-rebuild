#!/usr/bin/env python3
"""Trace the six original audio constructor arguments up to the engine boundary.

The file reads, resource loads and decoder are not executed. Compare optimized
Linux and Android players separately from the debug traces in audio_start_scene.
"""

import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import struct
import subprocess
import wave

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from unicorn import UC_HOOK_CODE, arm64_const as a
from client_assets import verified_pack
from linux_oracle import REF_DIR, ROOT
from pck_extract import read_entry
from player_machine import Machine, DI, SI, DX, SP, IP


def trace(label, vm, ctor, mp3, wav, paths, stack, *, arm=False, args=(DI, SI, DX)):
    """Run six real call sites and record pointer/length pairs without normalizing."""
    uc = vm.uc
    pc, sp = (a.UC_ARM64_REG_PC, a.UC_ARM64_REG_SP) if arm else (IP, SP)
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    inline = wav if isinstance(wav, InlineBytes) else None
    if inline:
        assert arm
        wav = inline.dispatch
    sites = []
    for loc, size, op, operand in decoder.disasm_lite(vm.rd(ctor, 512), ctor):
        if op not in ("call", "bl", "blr"):
            continue
        assert operand.lstrip("#").startswith("0x"), (label, hex(loc), operand)
        sites.append((loc + size, int(operand.lstrip("#"), 16)))
        if len(sites) == (8 if inline else 6):
            break
    if inline:
        assert [to for _, to in sites[5:]] == [
            inline.convert,
            inline.guard,
            inline.dispatch,
        ]
        sites = sites[:5] + [sites[-1]]
    assert mp3 != wav and [addr for _, addr in sites] == [mp3] * 5 + [wav], (
        label,
        sites,
    )
    seen = []

    def load(u, target, *_):
        top = u.reg_read(sp)
        ret = u.reg_read(a.UC_ARM64_REG_LR) if arm else vm.rq(top)
        assert (ret, target) == sites[len(seen)]
        # PackedByteArray's indirect result occupies the first x86-64 argument.
        idx = int(not arm and target == wav)
        if inline and target == wav:
            ptr, n = inline.arguments()
        else:
            ptr, n = [u.reg_read(r) for r in args[idx : idx + 2]]
        assert 0 < n <= 64
        seen.append((ptr, vm.rd(ptr, n)))
        if not arm:
            u.reg_write(sp, top + 8)
        u.reg_write(pc, ret)

    for dest in (mp3, wav):
        uc.hook_add(UC_HOOK_CODE, load, begin=dest, end=dest)

    def run():
        seen.clear()
        uc.reg_write(sp, stack)
        stop = sites[-1][0]
        uc.emu_start(ctor, stop, count=200)
        assert uc.reg_read(pc) == stop and len(seen) == 6
        return [s for _, s in seen]

    assert run() == paths, (label, seen)
    api = "get_file_as_bytes (inlined, ptrcall)" if inline else "get_file_as_bytes"
    print(label, "new", hex(ctor), "load", hex(mp3), api, hex(wav))
    for (ret, _), (ptr, path) in zip(sites, seen):
        print(hex(ret - (4 if arm else 5)), hex(ptr), path.decode())
    # An equal-length exchange in the guest must be visible, then disappear.
    first, second = seen[2][0], seen[4][0]
    assert len(paths[2]) == len(paths[4]) and paths[2] != paths[4]
    vm.wr(first, paths[4])
    vm.wr(second, paths[2])
    assert run() == [paths[i] for i in (0, 1, 4, 3, 2, 5)]
    vm.wr(first, paths[2])
    vm.wr(second, paths[4])
    if inline:
        inline.check_slot(run)
    assert run() == paths


def linux(paths, player=None):
    if player is None:
        vm = Machine(REF_DIR / "game/libgraphwarrust.so", reference=True)
        ctor, mp3, wav = 0x4BF550, 0x4B1DA0, 0x3EAA00
    else:
        vm = Machine(player)
        ctor = vm.one(
            "<gw2_rebuild::graphwar_audio_control::GraphwarAudioControl>::new"
        )
        mp3 = vm.pick(
            "save_load::load::<godot_core::gen::classes::audio_stream_mp3::re_export::AudioStreamMp3, &str>"
        )
        wav = vm.pick("::FileAccess>::get_file_as_bytes::<&str>")
    trace(
        "Linux player" if player else "Linux original",
        vm,
        ctor,
        mp3,
        wav,
        paths,
        vm.STACK_BASE + vm.STACK_SIZE - 0x2008,
    )


def android_text(vm):
    nm = subprocess.check_output(["nm", "-nSC", "--defined-only", vm.so], text=True)
    return [
        (int(p[0], 16), int(p[1], 16), p[3])
        for row in nm.splitlines()
        if len(p := row.split(maxsplit=3)) == 4 and p[2] in ("t", "T")
    ]


def check_android_load(vm):
    """Distinguish the MP3 loader from other monomorphizations of the same name."""
    symbols = {pc: (size, name) for pc, size, name in android_text(vm)}
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)

    def edge(owner, site, callee, *names):
        assert owner <= site < owner + symbols[owner][0]
        (ins,) = decoder.disasm(vm.rd(site, 4), site)
        assert ins.mnemonic == "bl" and int(ins.op_str.removeprefix("#"), 0) == callee
        assert all(token in symbols[callee][1] for token in names), (
            hex(site),
            symbols[callee],
        )

    assert symbols[0x4C4964][1].endswith("::GraphwarAudioControl::new")
    edge(0x4C4964, 0x4C49A0, 0x4B5BB0, "::save_load::load")
    edge(0x4B5BB0, 0x4B5BE8, 0x3873D4, "::save_load::load_impl")
    edge(0x3873D4, 0x387400, 0x7B47A8, "::ResourceLoader", "::singleton")
    edge(0x3873D4, 0x387430, 0x7BF504, "::AudioStreamMp3", "GodotClass", "::class_id")
    edge(0x3873D4, 0x3874AC, 0x7B37CC, "::ResourceLoader::load_full")
    edge(0x3873D4, 0x3874E0, 0x47CA20, "::owned_cast")
    edge(0x4C4964, 0x4C4A38, 0x41E8A0, "::FileAccess::get_file_as_bytes")
    edge(0x4C4964, 0x4C4A68, 0x45FB10, "hound::read::WavReader", "::new")


class InlineBytes:
    """Follow the eagerly bound FileAccess wrapper when rustc inlines it.

    Substitute only the string conversion, thread guard and engine call. The
    path travels through the actual constructor as an opaque two-word marker.
    """

    INDEX = 11077

    def __init__(self, vm, one):
        self.vm = vm
        self.path = None
        self.guard_ok = False
        string = "godot_core::builtin::strings::gstring::GString"
        self.convert = one(
            f"<&str as godot_core::meta::args::as_arg::AsArg<{string}>>::into_arg"
        )
        storage = "<godot_ffi::binding::single_threaded::BindingStorage>"
        self.guard = one(storage + "::ensure_main_thread")
        self.dispatch = one(
            f"<godot_core::meta::signature::Signature<(godot_core::meta::args::cow_arg::CowArg<{string}>,), "
            "godot_core::builtin::collections::packed_array::PackedArray<u8>>>::out_class_ptrcall"
        )
        from gdext_layout import player_layout

        layout = player_layout(vm.data, arch="aarch64", mode="eager")
        self.table = vm.alloc(8 * (self.INDEX + 1))
        self.method = vm.alloc(8)
        vm.wq(self.table + 8 * self.INDEX, self.method)
        vm.wq(layout.table("scene"), self.INDEX + 1)
        vm.wq(layout.eager_ptr_slot("scene"), self.table)
        vm.wr(layout.binding + layout.live, b"\x01")
        for site in self.convert, self.guard:
            vm.uc.hook_add(UC_HOOK_CODE, self.enter, begin=site, end=site)

    def x(self, n):
        return self.vm.uc.reg_read(a.UC_ARM64_REG_X0 + n)

    def enter(self, uc, pc, *_):
        if pc == self.convert:
            assert self.path is None and not self.guard_ok and 0 < self.x(1) <= 64
            self.path = (self.x(0), self.x(1))
            self.vm.wr(self.x(8), struct.pack("<QQ", *self.path))
        else:
            assert pc == self.guard and self.path and not self.guard_ok
            self.guard_ok = True
        uc.reg_write(a.UC_ARM64_REG_PC, uc.reg_read(a.UC_ARM64_REG_LR))

    def check_slot(self, run):
        """Invalidate this one class method in the guest and require a rejection."""
        slot = self.table + 8 * self.INDEX
        self.vm.wq(slot, 0)
        try:
            run()
        except AssertionError as exc:
            if str(exc) != "wrong static method slot":
                raise
        else:
            raise AssertionError("accepted the wrong FileAccess slot")
        finally:
            self.vm.wq(slot, self.method)
            self.path = None
            self.guard_ok = False

    def arguments(self):
        assert self.path and self.guard_ok
        assert self.x(0) == self.method and self.x(5) == 0, "wrong static method slot"
        for reg, word in [(1, b"FileAccess"), (3, b"get_file_as_bytes")]:
            assert (
                self.x(reg + 1) == len(word)
                and self.vm.rd(self.x(reg), len(word)) == word
            ), word
        assert self.vm.rd(self.x(7), 16) == struct.pack("<QQ", *self.path), (
            "path argument changed"
        )
        path, self.path = self.path, None
        self.guard_ok = False
        return path


def android_player_sites(vm):
    from crossarch_emu import elf_dynsyms

    # Little-endian ELF64, ET_DYN, EM_AARCH64. API level is independent of the call trace.
    assert vm.data[:6] == b"\x7fELF\x02\x01"
    assert struct.unpack_from("<HH", vm.data, 16) == (3, 183)
    assert ".note.android.ident" in vm.secmap
    exports = {n for n, _, sh, _, _ in elf_dynsyms(vm.data, vm.secmap) if sh}
    assert "gdext_rust_init" in exports and not any(
        n.startswith("gw2_") for n in exports
    )
    text = android_text(vm)
    assert Path(vm.so).read_bytes() == vm.data

    def one(name):
        found = {pc for pc, size, symbol in text if size and symbol == name}
        assert len(found) == 1, (name, found)
        return found.pop()

    ctor = one("<gw2_rebuild::graphwar_audio_control::GraphwarAudioControl>::new")
    mp3 = one(
        "godot_core::tools::save_load::load::<godot_core::gen::classes::audio_stream_mp3::re_export::AudioStreamMp3, &str>"
    )
    name = "<godot_core::gen::classes::file_access::re_export::FileAccess>::get_file_as_bytes::<&str>"
    wav = (
        one(name)
        if any(symbol == name for _, _, symbol in text)
        else InlineBytes(vm, one)
    )
    return ctor, mp3, wav


def android(paths, players):
    from crossarch_emu import STACK, STACK_SZ, A64
    from module_container_oracle import AndroidOracle

    def run(label, vm, sites):
        print(label, sha256(vm.data).hexdigest())
        trace(
            label,
            vm,
            *sites,
            paths,
            STACK + STACK_SZ - 0x2000,
            arm=True,
            args=(a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1),
        )

    original = AndroidOracle()
    check_android_load(original)
    run("Android", original, (0x4C4964, 0x4B5BB0, 0x41E8A0))
    for path in players:
        vm = A64(path.resolve(strict=True))
        run("Android player", vm, android_player_sites(vm))


def cross(paths, players=()):
    from macos_machine import MachMachine, STACK as MAC_STACK
    from macos_symbols import Mach, slices
    from windows_machine import WindowsMachine

    android(paths, players)
    for arch, data in slices().items():
        image = Mach(arch, data, extra_crates=(b"godot_core",))
        m = MachMachine(image)
        ctor = image.one(
            "<graphwarrust::graphwar_audio_control::GraphwarAudioControl>::new"
        )
        mp3 = image.one(
            "godot_core::tools::save_load::load::<godot_core::gen::classes::audio_stream_mp3::re_export::AudioStreamMp3, &str>"
        )
        (wav,) = {
            address
            for name, addrs in image.names.items()
            if "::FileAccess>::get_file_as_bytes::" in name
            and name.endswith("::<&str>")
            for address in addrs
        }
        trace(
            "macOS " + arch,
            m,
            ctor,
            mp3,
            wav,
            paths,
            MAC_STACK if m.arm else MAC_STACK - 8,
            arm=m.arm,
            args=m.args,
        )
    pe = WindowsMachine()
    ctor = pe.method(("graphwar_audio_control", "GraphwarAudioControl"), "new", 0xCEEC0)

    # The COFF load symbol omits the concrete type. Check its load_impl caller
    # and the type query inside load_impl before interpreting the arguments.
    def edge(site, *tokens):
        size, op, arg = next(
            (n, o, r)
            for _, n, o, r in Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(
                pe.rd(site, 6), site
            )
        )
        assert (size, op) == (5, "call")
        target = int(arg, 0)
        assert any(all(t in name for t in tokens) for name in pe.text[target])
        return target

    mp3 = edge(0x1800CEEFD, "save_load4load17h")
    assert edge(0x1800B8C07, "save_load", "load_impl") == 0x180150280
    edge(0x1801502EF, "AudioStreamMp3", "GodotClass", "class_id")
    edge(0x180150378, "ResourceLoader", "load_full")
    wav = edge(0x1800CEFF3, "FileAccess", "get_file_as_bytes")
    trace("Windows", pe, ctor, mp3, wav, paths, pe.SP, args=pe.ARGS)


def check_pack(paths):
    entries = {e[0]: e for e in verified_pack(REF_DIR / "game/Graphwar.pck")}
    assert len(entries) == 692
    names = [p.decode().removeprefix("res://") for p in paths]
    targets = set()
    for name in names[:5]:
        assert name not in entries
        remap = read_entry(entries[name + ".import"]).decode()
        assert 'type="AudioStreamMP3"' in remap
        (target,) = re.findall(r'(?m)^path="res://([^"]+\.mp3str)"', remap)
        assert read_entry(entries[target]).startswith(b"RSRC")
        targets.add(target)
    assert len(targets) == 5 and names[-1] + ".import" not in entries
    raw = read_entry(entries[names[-1]])
    with wave.open(io.BytesIO(raw)) as stream:
        assert (
            len(raw),
            stream.getframerate(),
            stream.getnchannels(),
            stream.getsampwidth(),
            stream.getnframes(),
        ) == (260380, 16000, 1, 2, 130109)
        digest = sha256(stream.readframes(stream.getnframes())).hexdigest()
        assert (
            digest == "4143c0f915bed79a7fdb638750a7b429c7bfc07aac3339802134557a3ac7d9f0"
        )
    print("Linux PCK: five imported streams and raw WAV, PCM", digest)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument(
        "--cross",
        action="store_true",
        help="also require the Android, Windows and both Mac originals",
    )
    p.add_argument(
        "--player",
        type=Path,
        action="append",
        required=True,
        help="optimized Linux library with symbols",
    )
    p.add_argument(
        "--android-player",
        type=Path,
        action="append",
        default=[],
        help="also run the original Android constructor and this ARM64 player with symbols (repeatable)",
    )
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O to retain the checks")
    init = json.loads(
        (ROOT / "fixtures/audio_control_truth.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()[0]
    )
    assert init["case"] == "new" and len(init["files"]) == 6
    paths = [s.encode() for s in init["files"]]
    check_pack(paths)
    linux(paths)
    for player in args.player:
        linux(paths, player)
    if args.cross:
        cross(paths, args.android_player)
    elif args.android_player:
        android(paths, args.android_player)


if __name__ == "__main__":
    main()
