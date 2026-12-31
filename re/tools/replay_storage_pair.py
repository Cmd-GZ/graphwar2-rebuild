#!/usr/bin/env python3
"""Compare the Linux 2.0.60 recorder with unstripped Linux player builds.

Use guest memory only. Stop construction before registration. Stub the module
lookup, wall clock and Godot I/O, leaving cloning, serde, gzip, array conversion
and destruction to the guest. Error probes inject a single return value and
stop at panic entry, before formatting the synthetic error or unwinding.
"""

import argparse
import gzip
import struct
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP, X86_REG_RSP
from linux_oracle import REF_DIR
from linux_oracle import _require as check
from player_machine import AX, CX, DI, DX, IP, SI, SP, Machine, rustc_196
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

REF = REF_DIR / "game/libgraphwarrust.so"
TAG = 1 << 63
MASK = 2 * TAG - 1
SECOND = 1735689600
PATH = f"user://replays/{SECOND}"
ERROR = (5 << 32) | 2  # non-boxed std::io::Error
UNWRAP = "called `Result::unwrap()` on an `Err` value"


def words(*xs):
    return struct.pack(f"<{len(xs)}Q", *xs)


def linux_sites(vm):
    # Machine checks the full original ELF hash before resolving these slots.
    slot = vm.relative_slots.__getitem__
    return SimpleNamespace(
        new=0x3D5260,
        borrowed=0x3D52EB,
        event=0x3D4FA0,
        save=0x3D5740,
        clock=0x46D040,
        now=slot(0x9BA8C0),
        mkdir=0x3EA170,
        open=0x3EAFF0,
        string_path=True,
        rtti=0x4076E0,
        unref=slot(0x9BA8B8),
        panic=slot(0x9BA678),
        pack=0x506280,
        owned=True,
        default=slot(0x9BB220),
        resize=slot(0x9BC3E8),
        index=slot(0x9BB268),
        size=slot(0x9BA968),
        empty=slot(0x9BA918),
        destroy=slot(0x9BA920),
        store=slot(0x9BAF18),
        close=slot(0x9BAF20),
        serde_return=0x3D59C4,
        write=0x508910,
        finish=0x50B380,
        drop=0x3E6830,
    )


def recorder_drop_site(symbols, producer_targets, save_targets, drop_name):
    """Both v0 call sites must agree on one destructor, even after code folding."""
    # EventInfo is repr(C) with GraphwarEvent at offset zero and a u32 tick.
    # Both names occur in real binaries. A same-named but uncalled copy is
    # not sufficient, and a second candidate on either edge is ambiguous.
    names = {
        f"core::ptr::{drop_name}::<gw2_rebuild::graphwar_event::GraphwarEvent>",
        f"core::ptr::{drop_name}::<gw2_rebuild::graphwar_game_recorder::EventInfo>",
    }
    sites = {pc for pc, name in symbols if name in names}
    producer = sites & producer_targets
    save = sites & save_targets
    check(len(producer) == 1 and producer == save, ("recorder destructor edges", producer, save))
    return producer.pop()


def godot_method(symbols, targets, owner, method, *, legacy_dependency):
    """A v0 game crate may still link a legacy godot-core dependency."""
    names = {f"<{owner}>::{method}"}
    if legacy_dependency:
        names.add(f"{owner}::{method}")
    hits = {pc for pc, name in symbols if name in names and pc in targets}
    check(len(hits) == 1, ("expected one Godot target", owner, method, hits))
    return hits.pop()


class LocalText(NamedTuple):
    initialized: int
    rsp_offset: int


def site_decoder(vm):
    """Resolve direct and GOT call sites within the current ELF."""
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True

    @lru_cache(None)
    def body(pc):
        end = min(p for p, _ in vm.symbols if p > pc)
        return list(cs.disasm(vm.rd(pc, end - pc), pc))

    def target(ins):
        if ins.mnemonic in ("call", "jmp"):
            arg = ins.operands[0]
            if arg.type == X86_OP_IMM:
                return arg.imm
            if arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP:
                return vm.relative_slots.get(ins.address + ins.size + arg.mem.disp)
        return None

    return body, target


def player_sites(vm, path=None):
    """Resolve each build independently, including duplicated drop and RTTI symbols."""
    body, target = site_decoder(vm)

    @lru_cache(None)
    def targets(pc):
        return {target(i) for i in body(pc)} - {None}

    def called(pc, name):
        hits = targets(pc).intersection(vm.sites(name))
        check(len(hits) == 1, ("expected one direct or GOT target", hex(pc), name, hits))
        return hits.pop()

    def call_site(pc, name):
        callee = called(pc, name)
        [site] = [i for i in body(pc) if i.mnemonic == "call" and target(i) == callee]
        return site.address

    def encoder_init(encoder, invoke, finish, *, legacy=False):
        ctor = "flate2::gz::write::gz_encoder"
        if not legacy:
            ctor += "::<alloc::vec::Vec<u8>>"
        if any(p in targets(encoder) and n == ctor for p, n in vm.symbols):
            create = called(encoder, ctor)
            [created] = [i.address + i.size for i in body(encoder) if target(i) == create]
        else:
            # Inlined gz_encoder has no sret argument. The first branch after
            # CRC initialization skips the write loop for an empty String.
            create = None

            def method(owner, name):
                return call_site(encoder, (owner if legacy else f"<{owner}>") + "::" + name)

            header = method("flate2::gz::GzBuilder", "into_header")
            compressor = method("flate2::mem::Compress", "new")
            crc = method("flate2::crc::Crc", "new")
            check(header < compressor < crc)
            gate = next(
                i
                for i in body(encoder)
                if i.address > crc and i.mnemonic.startswith(("j", "call", "ret"))
            )
            check(gate.mnemonic == "je" and gate.operands[0].type == X86_OP_IMM)
            check(invoke < gate.operands[0].imm < call_site(encoder, finish))
            created = gate.address
        check(created < invoke)
        return create, created

    def serialization(save, recorder, *, legacy=False):
        # Follow one real edge, not the presence of a same-named helper.
        helper = recorder + "save_game_text"
        event = "gw2_rebuild::graphwar_game_recorder::EventInfo"
        vector = "serde_json::ser::to_vec" + ("" if legacy else f"::<{event}>")
        edges = {n for p, n in vm.symbols if n in (helper, vector) and p in targets(save)}
        check(len(edges) == 1, ("recorder text route", edges))
        if helper in edges:
            text = called(save, helper)
            line = called(text, (event if legacy else f"<{event}>") + "::to_json_line")
            return text, line, line

        # String::new now lives in the save frame, after open and before to_vec.
        code = body(save)
        line = called(save, vector)
        [end] = [k for k, i in enumerate(code) if target(i) == line and i.mnemonic == "call"]
        file = "godot_core::gen::classes::file_access::re_export::FileAccess"
        name = file + "::open" if legacy else f"<{file}>::open::<&alloc::string::String>"
        start = call_site(save, name)
        slots = []
        for j, op in enumerate(code[: end - 2]):
            if op.address <= start or op.mnemonic != "mov":
                continue
            dst, value = op.operands
            if dst.type != X86_OP_MEM or dst.mem.base != X86_REG_RSP:
                continue
            offset = dst.mem.disp
            if all(
                i.mnemonic == "mov" and i.op_str == f"qword ptr [rsp + {offset + k * 8:#x}], {v}"
                for k, (i, v) in enumerate(zip(code[j : j + 3], (0, 1, 0)))
            ):
                slots.append(LocalText(code[j + 3].address, offset))
        check(len(slots) == 1, ("recorder String initialization", slots))
        return slots[0], line, save

    def serde_site(serialize, line, unwrap):
        code = body(line)
        [j] = [k for k, i in enumerate(code) if target(i) == serialize]
        call, test, branch = code[j : j + 3]
        check(call.mnemonic == "call" and (test.mnemonic, test.op_str) == ("test", "rax, rax"))
        if line == unwrap:
            check(
                vm.rd(test.address, 5) == bytes.fromhex("4885c00f85"),
                "expected test rax, rax / jne",
            )
        else:
            # A separate to_vec must return the same Err to save_game's unwrap.
            check(branch.mnemonic in ("jne", "je") and branch.operands[0].type == X86_OP_IMM)
            on_error = (
                branch.operands[0].imm if branch.mnemonic == "jne" else branch.address + branch.size
            )
            [store] = [op for op in code if op.address == on_error]
            check(
                (store.mnemonic, store.op_str) == ("mov", "qword ptr [rbx + 8], rax"),
                "to_vec error",
            )
        return test.address

    owner = "<gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder>::"
    if any(
        name == "gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder::new"
        for _, name in vm.symbols
    ):
        check(path is not None, "require a player path for legacy compiler verification")
        from replay_legacy_sites import legacy_196_sites

        return legacy_196_sites(
            vm, path, body, target, targets, called, encoder_init, serialization, serde_site
        )
    backends = (
        "::<gw2_rebuild::graphwar_game_recorder::GameFiles>",
        "::<gw2_rebuild::_scaffold::replay_store::GameFiles>",
    )
    event_type = "gw2_rebuild::graphwar_event::GraphwarEvent"
    new = vm.one(owner + "new")
    # Stop at the first instruction after RefCell acquires its mutable borrow.
    [borrowed] = [
        i.address + i.size
        for i in body(new)
        if i.mnemonic == "mov" and i.op_str == "qword ptr [rax + 0x10], 0xffffffffffffffff"
    ]
    event = vm.one(owner + "save_event")
    # Resolve both edges, including a tail jump to save_game. Match the
    # storage specialization on both sides, including older release images.
    routes = {owner + "record": owner + "save_game"}
    for backend in backends:
        routes[owner + "record_with_storage" + backend] = owner + "save_game" + backend
    edges = [(p, routes[name]) for p, name in vm.symbols if name in routes and p in targets(event)]
    if edges:
        [(record, save_name)] = edges
    else:
        # The player now clones and appends inside save_event. Validate both
        # edges before accepting the absence of the by-value record call.
        record, save_name = None, owner + "save_game"
        called(event, f"<{event_type} as core::clone::Clone>::clone")
        called(
            event,
            "<alloc::raw_vec::RawVec<gw2_rebuild::graphwar_game_recorder::EventInfo>>::grow_one",
        )
    save = called(record or event, save_name)
    # Symbol mangling and the codegen version are independent.
    old = rustc_196(vm.binary_file)
    drop_name = "drop_in_place" if old else "drop_glue"
    drop_pc = recorder_drop_site(vm.symbols, targets(record or event), targets(save), drop_name)

    text, line, unwrap = serialization(save, owner)
    # Depending on inlining, the error reaches the unwrap either through
    # GraphwarEvent::serialize or through the encompassing map entry.
    # The traits lived in serde before the serde_core split.
    event_serializers = {
        name
        for crate in ("serde", "serde_core")
        for name in (
            f"<{event_type} as {crate}::ser::Serialize>::serialize::"
            "<&mut serde_json::ser::Serializer<&mut alloc::vec::Vec<u8>>>",
            "<serde_json::ser::Compound<&mut alloc::vec::Vec<u8>, serde_json::ser::CompactFormatter>"
            f" as {crate}::ser::SerializeMap>::serialize_entry::<str, {event_type}>",
        )
    }
    [serialize] = {p for p, name in vm.symbols if name in event_serializers and p in targets(line)}
    serde_return = serde_site(serialize, line, unwrap)

    # The earlier player kept gzip and store_and_close out of line and borrowed
    # a slice. Detect the call graph from the image, independently of CLI role.
    compress = "gw2_rebuild::graphwar_game_recorder::compress_replay"
    store = (
        "<gw2_rebuild::_scaffold::replay_store::GameFiles as "
        "gw2_rebuild::_scaffold::replay_store::ReplayStorage>::store_and_close"
    )
    owned = not any(n == store and p in targets(save) for p, n in vm.symbols)
    io = save if owned else called(save, store)
    encoder = save if owned else called(save, compress)
    conversion = (
        "core::iter::traits::collect::FromIterator<u8>>::from_iter::<alloc::vec::into_iter::IntoIter<u8>>"
        if owned
        else "core::convert::From<&[u8]>>::from"
    )
    packing = "<godot_core::builtin::collections::packed_array::PackedArray<u8> as " + conversion
    elem = "<u8 as godot_core::builtin::collections::packed_array_element::PackedElement>::"
    # The iterator can be inlined into save_game. Require its actual FFI
    # edges there and observe entry just before constructing the array.
    inline_pack = owned and not any(n == packing and p in targets(io) for p, n in vm.symbols)
    pack = call_site(io, elem + "ffi_default") if inline_pack else called(io, packing)
    array_ops = io if inline_pack else pack
    file = "godot_core::gen::classes::file_access::re_export::FileAccess"
    # Both opens may be present even when the recorder and reader share one.
    # Resolve the call edge to select the ABI, independently of gzip ownership.
    string_open = f"<{file}>::open::<&alloc::string::String>"
    str_open = f"<{file}>::open::<&str>"
    [(open_pc, open_name)] = [
        (pc, name)
        for pc, name in vm.symbols
        if name in (string_open, str_open) and pc in targets(save)
    ]
    string_path = open_name == string_open
    gate = "<godot_ffi::binding::single_threaded::BindingStorage>::is_initialized"
    if string_path:
        check(save_name == owner + "save_game" and owned, "expected direct recorder")
        check(not any("::GameFiles" in n for _, n in vm.symbols), "unexpected GameFiles")
        check(
            not any(n == gate and p in targets(save) for p, n in vm.symbols),
            "unexpected save_game initialization check",
        )
        initialized = None
    else:
        initialized = called(save, gate)
    ref_counted = "godot_core::gen::classes::ref_counted::re_export::RefCounted"
    ref_rtti = f"<godot_core::obj::raw_gd::RawGd<{ref_counted}>>::check_rtti"
    gz = "flate2::gz::write::GzEncoder<alloc::vec::Vec<u8>>"
    write_trait = "std::io::Write" if old else "core::io::write::Write"
    write_all = f"<{gz} as {write_trait}>::write_all"
    finish = f"<{gz}>::try_finish"
    inline = None
    if any(p in targets(encoder) and n == write_all for p, n in vm.symbols):
        write = called(encoder, write_all)
    else:
        # Depending on codegen, write_all and write_with_status may each
        # disappear. Require the actual path from save_game to run_vec.
        status = (
            "<flate2::zio::Writer<alloc::vec::Vec<u8>, flate2::mem::Compress>>::write_with_status"
        )
        writer = (
            called(encoder, status)
            if any(p in targets(encoder) and n == status for p, n in vm.symbols)
            else encoder
        )
        compress_vec = called(writer, "<flate2::mem::Compress as flate2::zio::Ops>::run_vec")
        io_crate = "std" if old else "core"
        error = called(writer, f"<{io_crate}::io::error::Error>::new::<&str>")
        code = body(writer)
        indices = [k for k, i in enumerate(code) if target(i) == compress_vec]
        check(len(indices) in (1, 2), ("write and retry sites", indices))
        failures = set()
        for index in indices:
            call, cmp_, branch = code[index : index + 3]
            check(cmp_.mnemonic == "cmp" and cmp_.op_str == "eax, 2")
            check(branch.mnemonic == "jne" and branch.operands[0].type == X86_OP_IMM)
            failures.add(branch.operands[0].imm)
        [failure] = failures
        check(any(target(i) == error and failure <= i.address < failure + 32 for i in code))
        # Always inject on the first attempt. The guest must reach the
        # identified site with the entire input and run its real error arm.
        call, cmp_ = code[indices[0] : indices[0] + 2]
        write = call.address
        invoke = call_site(encoder, status) if writer != encoder else write
        create, created = encoder_init(encoder, invoke, finish)
        inline = (text, create, created, cmp_.address)

    def io_method(owner, method):
        return godot_method(vm.symbols, targets(io), owner, method, legacy_dependency=old)

    return SimpleNamespace(
        rustc_196=old,
        new=new,
        borrowed=borrowed,
        event=event,
        record=record,
        save=save,
        clock=called(
            event,
            "<gw2_rebuild::graphwar_module_container::GraphwarModuleContainer>"
            "::get_module_wk::<gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler>",
        ),
        initialized=initialized,
        now=called(save, "<std::time::SystemTime>::now"),
        mkdir=called(
            save,
            "<godot_core::gen::classes::dir_access::re_export::DirAccess>"
            "::make_dir_recursive_absolute::<&str>",
        ),
        open=open_pc,
        string_path=string_path,
        rtti=called(io, f"<godot_core::obj::raw_gd::RawGd<{file}>>::check_rtti"),
        ref_rtti=(
            called(io, ref_rtti)
            if any(n == ref_rtti and p in targets(io) for p, n in vm.symbols)
            else None
        ),
        unref=io_method(ref_counted, "unreference"),
        panic=called(unwrap, "core::result::unwrap_failed"),
        pack=pack,
        inline_pack=inline_pack,
        owned=owned,
        default=called(array_ops, elem + "ffi_default"),
        resize=called(array_ops, elem + "op_resize"),
        index=called(array_ops, elem + "ffi_index_mut"),
        size=called(array_ops, elem + "op_size") if owned else None,
        empty=called(array_ops, elem + "op_is_empty") if owned else None,
        destroy=called(io, elem + "ffi_destroy"),
        store=io_method(file, "store_buffer"),
        close=io_method(file, "close"),
        serde_return=serde_return,
        write=write,
        inline=inline,
        finish=called(encoder, finish),
        drop=drop_pc,
    )


class PanicEntry(Exception):
    pass


class Recorder(Machine):
    def __init__(self, path):
        self.ref = path is None
        super().__init__(REF if self.ref else path, reference=self.ref)
        self.s = s = linux_sites(self) if self.ref else player_sites(self, path)
        self.tick, self.event, self.name, self.gdfile = [self.alloc(n) for n in (128, 72, 32, 32)]
        self.wr(self.tick, words(3, 1, 0))
        self.tracked = {}

        def code(pc, fn):
            self.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)

        def stub(pc, fn):
            check(pc not in self.hooks, ("duplicate hook", pc))
            self.hooks[pc] = fn
            code(pc, self._dispatch)

        def stop(u, *_):
            self.me = u.reg_read(AX)
            u.reg_write(IP, self.RET_SENTINEL)

        code(s.borrowed, stop)
        queue, modules = self.alloc(88), self.alloc(72)
        self.invoke(s.new, self.alloc(56), queue, modules)
        self.body = self.me + 24
        check(self.blocks[self.me] == (80, 8))
        check(self.rd(self.me, 72) == words(1, 2, MASK, 0, 8, 0, self.me, queue, modules))
        self.initial = self.state()
        self.rustc_196 = self.ref or s.rustc_196
        check(self.initial == (8 if self.rustc_196 else 255), ("raw None", self.initial))
        self.wr(self.me + 16, words(0))

        def clock(u):
            check(u.reg_read(DI) == self.body + 40 and self.rq(self.tick) == 3)
            self.wr(self.tick, words(4))
            return self.tick

        def now(u):
            self.log.append("now")
            u.reg_write(DX, 123456789)
            return SECOND

        def record(u, *_):
            check(u.reg_read(DI) == self.body and self.rq(self.me + 16) == MASK)
            check(u.reg_read(SI) & 0xFFFFFFFF == self.u32(self.tick + 88))
            clone = u.reg_read(DX)
            check(clone != self.event and self.rq(clone) == self.rq(self.event))

        def save(u, *_):
            check(u.reg_read(DI) == self.body, "wrong save_game receiver")

        if not self.ref and s.record is not None:
            code(s.record, record)
        code(s.save, save)
        stub(s.clock, clock)
        stub(s.now, now)
        stub(s.mkdir, self.mkdir)
        stub(s.open, self.open)
        stub(s.rtti, lambda _: 0)
        if self.ref:
            stub(0x405D20, lambda _: 0)  # RefCounted RTTI
        else:
            if s.initialized is not None:
                stub(s.initialized, lambda _: 1)
            if s.ref_rtti is not None:
                stub(s.ref_rtti, self.check_file_ref)
        stub(s.unref, self.unref)
        code(s.pack, self.pack)
        stub(s.default, self.empty_pack)
        stub(s.resize, self.resize_pack)
        stub(s.index, lambda _: self.packed_addr)
        if s.owned:
            stub(s.size, lambda _: self.packed_size)
            stub(s.empty, lambda _: int(self.packed_size == 0))
        stub(s.store, self.store)
        stub(s.destroy, self.destroy)
        stub(s.close, self.close)
        stub(s.panic, self.panic)
        dealloc = self.one("__rustc::__rust_dealloc")
        release = self.hooks[dealloc]

        self.await_gzip = False

        def free(u):
            ptr = u.reg_read(DI)
            if self.await_gzip:
                # A moved Vec is released before store_buffer. Check its
                # address, allocation and bytes against the new packed array.
                self.await_gzip = False
                check(ptr not in self.tracked and ptr != self.packed_addr)
                check(0 < self.packed_size <= self.blocks[ptr][0])
                self.compressed = self.rd(ptr, self.packed_size)
                check(self.compressed == self.rd(self.packed_addr, self.packed_size))
                self.tracked[ptr] = "gzip"
            if ptr in self.tracked:
                self.log.append("drop_" + self.tracked.pop(ptr))
            return release(u)

        self.hooks[dealloc] = free
        code(s.serde_return, self.serde_result)
        self.inline = getattr(s, "inline", None)
        if self.inline:
            text, create, created, _ = self.inline

            def output(u, *_):
                if isinstance(text, LocalText):
                    self.text = u.reg_read(SP) + text.rsp_offset
                    check(self.rd(self.text, 24) == words(0, 1, 0), "fresh recorder String")
                else:
                    self.text = u.reg_read(DI)

            def encoder(u, *_):
                self.encoder = u.reg_read(DI)

            def track(u, *_):
                addr, length = self.rq(self.text + 8), self.rq(self.text + 16)
                if isinstance(text, LocalText):
                    cap = self.rq(self.text)
                    if length:
                        check(
                            0 < length <= cap and self.blocks.get(addr) == (cap, 1),
                            "live recorder String",
                        )
                    else:
                        check((cap, addr) == (0, 1), "empty recorder String")
                self.track_text(addr, length)
                if isinstance(text, LocalText):
                    check(self.plain.count(b"\n") == self.rq(self.body + 16), "record count")
                if create is not None:
                    self.track_encoder(self.encoder)
                else:
                    self.encoder = None

            code(text.initialized if isinstance(text, LocalText) else text, output)
            if create is not None:
                code(create, encoder)
            code(created, track)
        code(s.write, self.io)
        code(s.finish, self.io)
        code(s.drop, self.drop)
        for offset in (16, 48):
            field = self.body + offset
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.field, begin=field, end=field)
        self.uc.ctl_flush_tb()

    def state(self):
        return self.rd(self.body + 48, 1)[0]

    def field(self, u, op, addr, width, value, _):
        length = addr == self.body + 16
        check(width == (8 if length else 1))
        self.log.append(("len" if length else "state", value))

    def drop(self, u, *_):
        ptr = u.reg_read(DI)
        offset = ptr - self.rq(self.body + 8)
        if 0 <= offset < self.rq(self.body) * 80:
            check(offset % 80 == 0)
            self.log.append(("drop", self.rq(ptr) - TAG, self.state()))

    def mkdir(self, u):
        check(self.rd(u.reg_read(DI), u.reg_read(SI)) == b"user://replays/")
        self.log.append("mkdir")
        return 0

    def open(self, u):
        out, arg = u.reg_read(DI), u.reg_read(SI)
        if self.s.string_path:
            path = self.rd(self.rq(arg + 8), self.rq(arg + 16))
            mode = u.reg_read(DX)
        else:
            path = self.rd(arg, u.reg_read(DX))
            mode = u.reg_read(CX)
        check(mode == 2, ("write mode", mode))
        check(path.decode() == PATH, "replay write path")
        self.log.append("open")
        self.wr(out, words(int(self.fault != "open"), self.gdfile, 0x123))
        return out

    def check_file_ref(self, u):
        # Some bindings check the upcast handle before calling unreference.
        check((u.reg_read(DI), u.reg_read(SI)) == (self.gdfile, 0x123), "file RTTI handle")

    def unref(self, u):
        check(self.rq(u.reg_read(DI)) == self.gdfile)
        self.log.append("file_unref")
        return 0

    def pack(self, u, *_):
        self.array, ptr = u.reg_read(DI), u.reg_read(SI)
        if getattr(self.s, "inline_pack", False):
            self.log.append("pack")
            return
        if self.s.owned:
            addr = self.rq(ptr)
            size = self.rq(ptr + 24) - addr
            check(self.rq(ptr + 8) == addr and self.rq(ptr + 16) == self.blocks[addr][0])
        else:
            addr, size = ptr, u.reg_read(DX)
        check(0 < size <= self.blocks[addr][0])
        self.compressed = self.rd(addr, size)
        self.tracked[addr] = "gzip"
        self.log.append("pack")

    def empty_pack(self, u):
        self.packed_size = 0
        self.wr(u.reg_read(DI), bytes(16))
        return u.reg_read(DI)

    def resize_pack(self, u):
        self.packed_size = u.reg_read(SI)
        if getattr(self.s, "inline_pack", False):
            check(self.packed_size > 0 and not self.await_gzip and self.compressed is None)
            self.await_gzip = True
        else:
            check(self.packed_size == len(self.compressed))
        self.packed_addr = self.alloc(self.packed_size)
        return 0

    def store(self, u):
        check(self.rq(u.reg_read(DI)) == self.gdfile and u.reg_read(SI) == self.array)
        self.payload = self.rd(self.packed_addr, self.packed_size)
        check(self.payload == self.compressed and gzip.decompress(self.payload) == self.plain)
        self.log.append("store")
        return int(self.fault != "store")

    def destroy(self, u):
        check(u.reg_read(DI) == self.array)
        self.log.append("packed_drop")

    def close(self, u):
        check(self.rq(u.reg_read(DI)) == self.gdfile)
        self.log.append("close")

    def panic(self, u):
        msg = self.rd(u.reg_read(DI), u.reg_read(SI)).decode()
        self.log.append(("panic", msg))
        raise PanicEntry(msg)

    def serde_result(self, u, *_):
        check(u.reg_read(AX) == 0)
        if self.fault == "serde" and not self.injected:
            self.injected = True
            self.log.append("serde_err")
            u.reg_write(AX, self.alloc(64))

    def track_encoder(self, encoder):
        for off, length, align in ((8, 32768, 1), (48, 65688, 8)):
            buf = self.rq(encoder + off)
            check(self.blocks[buf] == (length, align), ("encoder allocation", off))
            self.tracked[buf] = f"encoder_{length}"

    def track_text(self, addr, size):
        self.plain = self.rd(addr, size)
        if size:
            check(size <= self.blocks[addr][0])
            self.tracked[addr] = "text"

    def io(self, u, pc, *_):
        step = "write" if pc == self.s.write else "finish"
        if step == "write" and not self.inline:
            self.track_encoder(u.reg_read(DI))
            self.track_text(u.reg_read(SI), u.reg_read(DX))
        if self.inline and self.encoder is None:
            # run_vec receives &mut Compress and &mut Vec at offsets 48
            # and 0. Empty input passes the moved encoder to try_finish.
            check(self.plain is not None and bool(self.plain) == (step == "write"))
            self.encoder = u.reg_read(CX if step == "write" else DI)
            if step == "write":
                check(u.reg_read(DI) == self.encoder + 48)
                check(u.reg_read(DX) == len(self.plain), "partial first run_vec input")
                check(self.rd(u.reg_read(SI), u.reg_read(DX)) == self.plain)
            self.track_encoder(self.encoder)
        if self.fault == step and not self.injected:
            self.injected = True
            self.log.append(step + "_err")
            if self.inline and step == "write":
                check(self.plain and self.rd(u.reg_read(SI), u.reg_read(DX)) == self.plain)
                u.reg_write(AX, 0)
                u.reg_write(IP, self.inline[-1])
                return
            sp = u.reg_read(SP)
            u.reg_write(AX, ERROR)
            u.reg_write(SP, sp + 8)
            u.reg_write(IP, self.rq(sp))

    def entries(self):
        rows = []
        for i in range(self.rq(self.body + 16)):
            ptr = self.rq(self.body + 8) + i * 80
            tag = self.rq(ptr) - TAG
            if tag == 30:
                value = self.rd(ptr + 8, 1)[0]
            else:
                check(tag == 60)
                text, size = self.rq(ptr + 16), self.rq(ptr + 24)
                check(text != self.name and text in self.blocks)
                value = self.rd(text, size).decode()
            rows.append((tag, value, self.u32(ptr + 72)))
        return rows

    def step(self, op, tick=1, fault=None):
        self.log, self.fault, self.injected = [], fault, False
        self.payload = self.compressed = self.plain = None
        self.wr(self.tick + 88, struct.pack("<I", tick))
        outcome = "return"
        try:
            if op == "save":
                self.invoke(self.s.save, self.body)
            else:
                if isinstance(op, str):
                    data = op.encode()
                    check(len(data) < 32)
                    self.wr(self.name, data)
                    self.wr(
                        self.event, words(TAG + 60, len(data), self.name, len(data), 42) + bytes(32)
                    )
                else:
                    self.wr(self.event, words(TAG + 30, op) + bytes(56))
                if self.ref:
                    self.invoke(self.s.event, self.me + 48, self.event)
                else:
                    self.wr(self.me + 16, words(MASK))
                    self.invoke(self.s.event, self.body, self.event)
                    self.wr(self.me + 16, words(0))
                check(self.rq(self.tick) == 3 and self.rq(self.me + 16) == 0)
            check(not self.tracked, ("unreleased buffers", self.tracked))
        except PanicEntry:
            outcome = "panic entry"
        check(self.injected == (fault in ("write", "finish", "serde")), (op, fault, self.log))
        state = self.state()
        return dict(
            state=None if state == self.initial else state,
            capacity=self.rq(self.body),
            entries=self.entries(),
            log=self.log,
            outcome=outcome,
            payload=self.payload,
        )

    def reset(self):
        check(not self.rq(self.body + 16) and not self.tracked)
        self.wr(self.body + 48, bytes([self.initial]))


SEQUENCE = (
    (1,),
    ("甲", 42),
    (2, 42),
    (2, 42),
    (5, 43),
    (6, 44),
    (6, 44),
    ("乙", 45),
    (1, 46),
    (1, 47),
    ("丙", 48),
    (2, 49),
    (6, 0, "store"),
    ("save",),
    (6, 5),
    (7, 6),
    (1, 7),
    (6, 8, "open"),
    (6, 9),
    ("save",),
)


def exercise(path):
    vm = Recorder(path)
    keys = ("new", "borrowed", "event", "save", "drop", "pack", "serde_return", "write", "finish")
    print("sites", *(f"{k}={getattr(vm.s, k):#x}" for k in keys), "raw None", vm.initial)
    rows = {}
    for prev in (*range(8), None):
        for new in range(8):
            key = (prev, new)
            vm.reset()
            if prev is not None:
                rows[key, "prior"] = vm.step(prev, 2)
            rows[key, "name"] = vm.step("甲", 0xFFFFFFFF)
            rows[key, "transition"] = row = vm.step(new, 0)
            if row["entries"]:
                rows[key, "clear"] = vm.step("save", fault="open")
    vm.reset()
    for i, action in enumerate(SEQUENCE):
        rows["sequence", i] = vm.step(*action)
    for fault in ("write", "finish", "serde"):
        # A panic hook ends the trial without unwinding. Start each fault fresh.
        vm = Recorder(path)
        rows[fault, "name"] = vm.step("甲", 44)
        rows[fault, "failure"] = vm.step(6, 45, fault)
    return rows


OPEN = ["mkdir", "now", "open"]
ENCODER = ["drop_encoder_65688", "drop_encoder_32768"]
CLEAR = [("len", 0), ("drop", 60, 6), ("drop", 30, 6)]
FAILURE = [("len", 2), ("state", 6), *OPEN]
PENDING = [(60, "甲", 44), (30, 6, 45)]


def scope(empty, previous):
    text = [] if empty else ["drop_text"]
    if previous:
        return [*text, "pack", "store", "packed_drop", "close", "file_unref", "drop_gzip"]
    return ["pack", "drop_gzip", "store", "packed_drop", "close", *text, "file_unref"]


def failure(fault, previous):
    prefix = [*FAILURE, fault + "_err"]
    if fault == "serde" or previous:
        if fault == "finish":
            prefix += ENCODER
        msg = "serialize EventInfo" if fault == "serde" else f"{fault} gzip into Vec"
        log = [*prefix, ("panic", msg if previous else UNWRAP)]
        return dict(outcome="panic entry", entries=PENDING, log=log)
    close = ["close", *ENCODER] if fault == "write" else [*ENCODER, "close"]
    log = [*prefix, *close, "drop_text", "file_unref", *CLEAR]
    return dict(outcome="return", entries=[], log=log)


def check_reference(rows):
    transitions = {key: row for (key, kind), row in rows.items() if kind == "transition"}
    check(len(transitions) == 72 and len(SEQUENCE) == 20)
    check(sum(row["payload"] is not None for row in rows.values()) == 20)
    for (prev, new), row in transitions.items():
        save = new == 6 and prev != 6
        clear = prev == 6 and new == 1
        check(row["state"] == new and bool(row["payload"]) == save, (prev, new, row))
        check((not row["entries"]) == (clear or save), (prev, new, row))
        if not (clear or save):
            check(row["entries"][-2:] == [(60, "甲", 0xFFFFFFFF), (30, new, 0)])
    check(transitions[6, 1]["log"] == [("len", 2), *CLEAR, ("state", 1)])
    check(
        rows["sequence", 8]["log"]
        == [
            ("len", 3),
            ("len", 0),
            ("drop", 30, 6),
            ("drop", 60, 6),
            ("drop", 30, 6),
            ("state", 1),
        ]
    )
    for key, row in rows.items():
        if row["payload"] is not None:
            empty = not gzip.decompress(row["payload"])
            check(empty == (key == ("sequence", 13)))
            start = row["log"].index("mkdir")
            prefix = [*OPEN, *ENCODER, *scope(empty, False), ("len", 0)]
            check(row["log"][start : start + len(prefix)] == prefix, (key, row["log"]))
            check(not row["entries"] and row["outcome"] == "return")
    for i, length in ((5, 6), (12, 4)):
        row = rows["sequence", i]
        check(row["payload"] and row["log"][:3] == [("len", length), ("state", 6), "mkdir"])
    check(rows["sequence", 13]["log"] == [*OPEN, *ENCODER, *scope(True, False), ("len", 0)])
    check(gzip.decompress(rows["sequence", 13]["payload"]) == b"")
    check(
        rows["sequence", 17]["log"]
        == [
            ("len", 4),
            ("state", 6),
            *OPEN,
            ("len", 0),
            *[("drop", 30, 6)] * 4,
        ]
    )
    for fault in ("write", "finish", "serde"):
        row = rows[fault, "failure"]
        ref = failure(fault, False)
        check(row == dict(ref, state=6, capacity=4, payload=None), (fault, row))
        print("reference", fault, row["log"])


def previous_row(key, ref):
    """Permit only the known previous traces. Every other field still compares."""
    log = ref["log"]
    if ref["payload"] is not None:
        empty = not gzip.decompress(ref["payload"])
        start = log.index("pack")
        end = log.index("file_unref") + 1
        check(log[start:end] == scope(empty, False), (key, log))
        return dict(ref, log=log[:start] + scope(empty, True) + log[end:])
    if key in (((6, 1), "transition"), ("sequence", 8)):
        drops = [("drop", tag, 1) for _, tag, _ in log[2:-1]]
        return dict(ref, log=[log[0], ("state", 1), log[1], *drops])
    if key[1] == "failure":
        return dict(ref, **failure(key[0], True))
    return ref


def compare(reference, path, previous):
    rows = exercise(path)
    check(rows.keys() == reference.keys(), ("case mismatch", rows.keys() ^ reference.keys()))
    for key, ref in reference.items():
        wanted = previous_row(key, ref) if previous else ref
        got = rows[key]
        check(got == wanted, (key, {k: (wanted[k], v) for k, v in got.items() if v != wanted[k]}))
    differing = sum(rows[k] != ref for k, ref in reference.items())
    check(differing == (25 if previous else 0), differing)
    print(
        "previous" if previous else "player",
        "EndingGame -> Setup",
        rows[(6, 1), "transition"]["log"],
    )
    print("successful save", rows["sequence", 5]["log"])
    if previous:
        for fault in ("write", "finish", "serde"):
            print("previous", fault, rows[fault, "failure"]["log"])
        print(
            "PASS negative control: 20 storage scopes, 2 clear orders and 3 failure traces differ"
        )
    else:
        print(
            "PASS player: 72 transitions, 20 sequential actions, 20 exact gzip payloads, 3 injected errors"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--player", type=Path, help="unstripped Linux player to compare with the original"
    )
    parser.add_argument(
        "--previous", type=Path, help="require all pre-fix differences, also usable alone"
    )
    args = parser.parse_args()
    if not (args.player or args.previous):
        parser.error("provide --player and/or --previous")
    reference = exercise(None)
    check_reference(reference)
    if args.previous:
        compare(reference, args.previous, True)
    if args.player:
        compare(reference, args.player, False)


if __name__ == "__main__":
    main()
