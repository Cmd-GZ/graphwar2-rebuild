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
from player_machine import Machine, AX, CX, DI, SI, DX, SP, IP, R8, R9


def trace(label, vm, ctor, mp3, wav, paths, stack, *, arm=False, args=(DI, SI, DX)):
    """Run six real call sites and record pointer/length pairs without normalizing."""
    uc = vm.uc
    pc, sp = (a.UC_ARM64_REG_PC, a.UC_ARM64_REG_SP) if arm else (IP, SP)
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    inline = wav if isinstance(wav, InlineBytes) else None
    if inline:
        assert inline.arm == arm
        wav = inline.dispatch
    sites = []
    for loc, size, op, operand in decoder.disasm_lite(vm.rd(ctor, 512), ctor):
        if op not in ("call", "bl", "blr"):
            continue
        if not arm and inline and size == 6 and len(sites) in (5, 6):
            # The inlined constructor calls into_arg and ensure_main_thread via GOT.
            assert vm.rd(loc, 2) == b"\xff\x15"
            slot = loc + size + struct.unpack("<i", vm.rd(loc + 2, 4))[0]
            dest = vm.rq(slot)
            assert vm.relative_slots.get(slot) == dest, ("wrong GOT target", hex(slot))
        else:
            assert operand.lstrip("#").startswith("0x"), (label, hex(loc), operand)
            dest = int(operand.lstrip("#"), 16)
        sites.append((loc + size, dest))
        if len(sites) == (8 if inline else 6):
            break
    if inline:
        if inline.lazy:
            assert sites[-1] == inline.lookup
            sites[-1] = (inline.return_pc, inline.dispatch)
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


def linux_player_sites(vm):
    owner = "gw2_rebuild::graphwar_audio_control::GraphwarAudioControl"
    typed, legacy = f"<{owner}>::new", f"{owner}::new"
    ctors = {(pc, name) for pc, name in vm.symbols if name in (typed, legacy)}
    assert len(ctors) == 1, ("missing or ambiguous audio constructor", ctors)
    ctor, name = ctors.pop()
    if name == typed:
        mp3 = vm.pick(
            "save_load::load::<godot_core::gen::classes::audio_stream_mp3::re_export::AudioStreamMp3, &str>"
        )
        return ctor, mp3, linux_bytes(vm, vm.binary_file)

    # Legacy symbols erase the type arguments of load and get_file_as_bytes.
    # Follow the constructor's five calls, then check the requested and cast types.
    from gdext_legacy_calls import LegacyCalls

    graph = LegacyCalls(vm)
    load = "godot_core::tools::save_load::load"
    mp3 = graph.called(ctor, load, 5)
    impl = graph.called(mp3, load + "_impl")
    assert (mp3, load) in vm.symbols and (impl, load + "_impl") in vm.symbols
    graph.called(impl, "::ResourceLoader::load_full")
    cast = graph.called(impl, "::Gd<T>::owned_cast")
    assert graph.class_id(impl, 3) == graph.class_id(cast) == "AudioStreamMp3", "wrong audio class"
    wav = vm.one("godot_core::gen::classes::file_access::re_export::FileAccess::get_file_as_bytes")
    string = "godot_core::builtin::strings::gstring::GString"
    convert = vm.one(f"<&str as godot_core::meta::args::as_arg::AsArg<{string}>>::into_arg")
    for target in (mp3, wav):
        assert graph.called(target, f"AsArg<{string}>>::into_arg") == convert, "wrong path type"
    return ctor, mp3, wav


def linux(paths, player=None):
    if player is None:
        vm = Machine(REF_DIR / "game/libgraphwarrust.so", reference=True)
        ctor, mp3, wav = 0x4BF550, 0x4B1DA0, 0x3EAA00
    else:
        vm = Machine(player)
        ctor, mp3, wav = linux_player_sites(vm)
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
    """Follow the FileAccess wrapper when rustc inlines it.

    Simulate the string conversion, thread guard, lazy cache hit and engine
    call. The constructor passes the path as an opaque two-word marker.
    """

    INDEX = 11077

    def __init__(self, vm, one, *, linux_path=None, text=None):
        self.arm = linux_path is None
        self.vm = vm
        self.path = None
        self.guard_ok = False
        string = "godot_core::builtin::strings::gstring::GString"
        self.convert = one(
            f"<&str as godot_core::meta::args::as_arg::AsArg<{string}>>::into_arg"
        )
        storage = "<godot_ffi::binding::single_threaded::BindingStorage>"
        self.guard = one(storage + "::ensure_main_thread")
        args = f"(godot_core::meta::args::cow_arg::CowArg<{string}>,)"
        result = "godot_core::builtin::collections::packed_array::PackedArray<u8>"
        signature = f"<godot_core::meta::signature::Signature<{args}, {result}>>::out_class_ptrcall"
        from gdext_layout import cast_location, player_layout

        if self.arm:
            mode = "lazy" if cast_location(vm.data)[1] == 449 else "eager"
            layout = player_layout(vm.data, arch="aarch64", mode=mode)
            assert vm.rq(layout.got) == layout.binding
        else:
            layout = player_layout(linux_path, arch="x86_64")
            assert vm.rq(layout.got) == layout.binding
            assert vm.pick("::BindingStorage>::storage::BINDING") == layout.binding
        self.lazy = layout.mode == "lazy"
        if self.lazy:
            self.dispatch = one(
                f"<{args} as godot_core::meta::param_tuple::OutParamTuple>::with_type_pointers::"
                f"<godot_core::meta::signature::pack_ptrcall_args<{args}, {result}, "
                + signature + "::{closure#0}>::{closure#0}, " + result + ">"
            )
            self.scene = layout.table("scene")
            self.wq(self.scene, 1)
            self.wq(self.scene + 8, 0)
            self.hit = False
            self.slot = vm.alloc(8)
            ctor = one("<gw2_rebuild::graphwar_audio_control::GraphwarAudioControl>::new")
            cache = (
                "<hashbrown::map::HashMap<godot_ffi::extras::lazy_keys::ClassMethodKey, "
                "godot_ffi::toolbox::ClassMethodBind, std::hash::random::RandomState>>::rustc_entry"
            )
            if self.arm:
                (size,) = [n for pc, n, _ in text if pc == ctor and n]
                decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
                calls = [
                    (pc + n, int(op[1:], 16))
                    for pc, n, ins, op in decoder.disasm_lite(vm.rd(ctor, size), ctor)
                    if ins == "bl" and op.startswith("#0x")
                ]
                caches = {pc for pc, n, name in text if n and name == cache}
            else:
                end = min(pc for pc, _ in vm.symbols if pc > ctor)
                calls = [
                    (pc + n, int(op, 16))
                    for pc, n, ins, op in Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(vm.rd(ctor, end - ctor), ctor)
                    if ins == "call" and op.startswith("0x")
                ]
                caches = vm.sites(cache)
            (self.return_pc,) = [pc for pc, to in calls if to == self.dispatch]
            (self.lookup,) = [(pc, to) for pc, to in calls if to in caches and pc < self.return_pc]
            addr = self.lookup[1]
            vm.uc.hook_add(UC_HOOK_CODE, self.enter, begin=addr, end=addr)
        else:
            self.dispatch = one(signature)
            self.table = vm.alloc(8 * (self.INDEX + 1))
            self.slot = self.table + 8 * self.INDEX
            self.wq(layout.table("scene"), self.INDEX + 1)
            self.wq(layout.eager_ptr_slot("scene"), self.table)
        self.method = vm.alloc(8)
        self.wq(self.slot, self.method)
        vm.wr(layout.binding + layout.live, b"\x01")
        for site in self.convert, self.guard:
            vm.uc.hook_add(UC_HOOK_CODE, self.enter, begin=site, end=site)

    def wq(self, address, value):
        self.vm.wr(address, struct.pack("<Q", value))

    def enter(self, uc, pc, *_):
        get = uc.reg_read
        if pc == self.convert:
            if self.arm:
                dest, ptr, n = get(a.UC_ARM64_REG_X8), get(a.UC_ARM64_REG_X0), get(a.UC_ARM64_REG_X1)
            else:
                dest, ptr, n = get(DI), get(SI), get(DX)
                uc.reg_write(AX, dest)
            assert self.path is None and not self.guard_ok and 0 < n <= 64
            self.path = (ptr, n)
            self.vm.wr(dest, struct.pack("<QQ", *self.path))
        elif self.lazy and pc == self.lookup[1]:
            # Simulate only a hit in the Scene cache for this exact method.
            if self.arm:
                ret = get(a.UC_ARM64_REG_LR)
                dest, table, key = get(a.UC_ARM64_REG_X8), get(a.UC_ARM64_REG_X0), get(a.UC_ARM64_REG_X1)
            else:
                ret, dest, table, key = self.vm.rq(get(SP)), get(DI), get(SI), get(DX)
            assert self.guard_ok and not self.hit and ret == self.lookup[0]
            assert table == self.scene + 0x50 and self.vm.rq(self.scene + 8) == 2**64 - 1
            cls, nc, fn, nf, signature = struct.unpack("<5Q", self.vm.rd(key, 40))
            assert (nc, nf, signature) == (10, 17, 0x27481657)
            assert self.vm.rd(cls, nc) == b"FileAccess" and self.vm.rd(fn, nf) == b"get_file_as_bytes"
            self.vm.wr(dest, struct.pack("<QQ", 0, self.slot + 8))
            if not self.arm:
                uc.reg_write(AX, dest)
            self.hit = True
        else:
            assert pc == self.guard and self.path and not self.guard_ok
            self.guard_ok = True
        if self.arm:
            uc.reg_write(a.UC_ARM64_REG_PC, get(a.UC_ARM64_REG_LR))
        else:
            sp = get(SP)
            uc.reg_write(SP, sp + 8)
            uc.reg_write(IP, self.vm.rq(sp))

    def check_slot(self, run):
        """Invalidate this one class method in the guest and require a rejection."""
        self.wq(self.slot, 0)
        try:
            run()
        except AssertionError as exc:
            if str(exc) != "wrong static method slot":
                raise
        else:
            raise AssertionError("accepted the wrong FileAccess slot")
        finally:
            self.wq(self.slot, self.method)
            self.path = None
            self.guard_ok = False

    def arguments(self):
        assert self.path and self.guard_ok
        get = self.vm.uc.reg_read
        if self.lazy:
            assert self.hit and self.vm.rq(self.scene + 8) == 0
            if self.arm:
                ret, arg, closure = get(a.UC_ARM64_REG_LR), get(a.UC_ARM64_REG_X0), get(a.UC_ARM64_REG_X1)
            else:
                ret, arg, closure = self.vm.rq(get(SP)), get(SI), get(DX)
            assert ret == self.return_pc
            self.hit = False
            ctx, slot, obj = struct.unpack("<3Q", self.vm.rd(closure, 24))
            assert self.vm.rq(ctx) == 2**64 - 1
            cls, nc, fn, nf = struct.unpack("<4Q", self.vm.rd(ctx + 8, 32))
            method, instance = self.vm.rq(slot), self.vm.rq(obj)
        elif self.arm:
            method, cls, nc, fn, nf, instance, _, arg = (
                get(a.UC_ARM64_REG_X0 + n) for n in range(8)
            )
        else:
            # SysV: RDI returns the array indirectly. Option<instance> and
            # the converted path follow the return address on the stack.
            method, cls, nc, fn, nf = map(get, (SI, DX, CX, R8, R9))
            sp = get(SP)
            instance, arg = self.vm.rq(sp + 8), self.vm.rq(sp + 24)
        assert method == self.method and instance == 0, "wrong static method slot"
        for ptr, n, word in [(cls, nc, b"FileAccess"), (fn, nf, b"get_file_as_bytes")]:
            assert n == len(word) and self.vm.rd(ptr, n) == word, word
        assert self.vm.rd(arg, 16) == struct.pack("<QQ", *self.path), (
            "path argument changed"
        )
        path, self.path = self.path, None
        self.guard_ok = False
        return path


def linux_bytes(vm, path):
    """Resolve the standalone wrapper or trace its inlined ptrcall."""
    name = "::FileAccess>::get_file_as_bytes::<&str>"
    if any(symbol.endswith(name) for _, symbol in vm.symbols):
        return vm.pick(name)
    return InlineBytes(vm, vm.one, linux_path=path)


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
        else InlineBytes(vm, one, text=text)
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
