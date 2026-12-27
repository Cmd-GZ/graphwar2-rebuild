"""Recover call sites with Rust 1.96 legacy mangling and erased type arguments."""

import re
from types import SimpleNamespace

from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from linux_oracle import _require as check


def legacy_196_sites(vm, path, body, target, targets, called):
    """Resolve legacy names by their callers, including erased generic arguments."""
    import subprocess

    with open(path, "rb") as f:
        ident = f.read(20)
    check(
        ident[:7] == b"\x7fELF\x02\x01\x01" and ident[16:20] == b"\x03\x00\x3e\x00",
        "expected a little-endian ELF64 x86-64 shared object",
    )
    comments = subprocess.check_output(["readelf", "-p", ".comment", path], text=True)
    check("rustc version 1.96.0 (ac68faa20 2026-05-25)" in comments, "unexpected legacy compiler")
    recorder = "gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder::"
    reader = "gw2_rebuild::graphwar_replay_reader::"
    file = "godot_core::gen::classes::file_access::re_export::FileAccess::"
    elem = "<u8 as godot_core::builtin::collections::packed_array_element::PackedElement>::"
    event_type = "gw2_rebuild::graphwar_event::GraphwarEvent"
    drop = "core::ptr::drop_in_place<" + event_type + ">"
    new = vm.one(recorder + "new")
    [borrowed] = [
        i.address + i.size
        for i in body(new)
        if i.mnemonic == "mov" and i.op_str == "qword ptr [rax + 0x10], 0xffffffffffffffff"
    ]
    event = vm.one(recorder + "save_event")
    # The older storage shim checks the binding twice and opens a &str.
    # The direct recorder and reader share one &String specialization.
    wrappers = [
        (pc, name)
        for pc, name in vm.symbols
        if name in (recorder + "record", recorder + "record_with_storage") and pc in targets(event)
    ]
    if wrappers:
        [(record, record_name)] = wrappers
        direct = record_name == recorder + "record"
        producer = record
    else:
        # Newer players append the borrowed event in save_event. Require
        # actual clone, growth, drop and save edges before omitting the hook.
        record = None
        direct = True
        producer = event
        called(event, "<" + event_type + " as core::clone::Clone>::clone")
        called(event, "alloc::raw_vec::RawVec<T,A>::grow_one")
    save = called(producer, recorder + "save_game")
    drop_pc = called(producer, drop)
    check(drop_pc == called(save, drop), "different recorder event destructors")
    text = called(save, recorder + "save_game_text")
    line = called(text, "gw2_rebuild::graphwar_game_recorder::EventInfo::to_json_line")
    # Distinguish the event and tick map entries via the derived serializer.
    entries = targets(line).intersection(vm.sites("serde::ser::SerializeMap::serialize_entry"))
    event_ser = vm.one(
        "gw2_rebuild::graphwar_event::_::<impl serde::ser::Serialize for "
        + event_type
        + ">::serialize"
    )
    if event_ser in targets(line):
        # Both map entries were inlined. Verify both key slices and the
        # derived event serializer between them, followed by the u32 tick.
        check(not entries, "unexpected out-of-line map entry")
        escape = called(line, "serde_json::ser::format_escaped_str")
        fmt = called(line, "<u32 as itoa::Unsigned>::fmt")
        code = body(line)
        [first, second] = [j for j, i in enumerate(code) if target(i) == escape]
        [event_at] = [j for j, i in enumerate(code) if target(i) == event_ser]
        [tick_at] = [j for j, i in enumerate(code) if target(i) == fmt]
        check(3 <= first < event_at < second < tick_at, "unexpected map order")
        for j, key in ((first, b"event"), (second, b"tick")):
            ptr, size = code[j - 3], code[j - 1]
            check(ptr.mnemonic == "lea" and ptr.op_str.startswith("rdx, [rip "))
            check(size.mnemonic == "mov" and size.op_str == f"ecx, {len(key)}")
            addr = ptr.address + ptr.size + ptr.operands[1].mem.disp
            check(vm.rd(addr, len(key)) == key, "unexpected map key")
        serialize = event_ser
    else:
        check(len(entries) == 2, "expected two map entries")
        [serialize] = [pc for pc in entries if event_ser in targets(pc)]
    [serde_return] = [i.address + i.size for i in body(line) if target(i) == serialize]
    check(vm.rd(serde_return, 5) == bytes.fromhex("4885c00f85"), "expected test rax, rax / jne")

    # Confirm the inlined write loop and the same guest-generated error arm.
    create = called(save, "flate2::gz::write::gz_encoder")
    finish = called(save, "flate2::gz::write::GzEncoder<W>::try_finish")
    run = called(save, "<flate2::mem::Compress as flate2::zio::Ops>::run_vec")
    error = called(save, "<std::io::error::Error>::new::<&str>")
    code = body(save)
    [created] = [i.address + i.size for i in code if target(i) == create]
    [index] = [j for j, i in enumerate(code) if target(i) == run]
    call, cmp_, branch = code[index : index + 3]
    check(created < call.address and cmp_.mnemonic == "cmp" and cmp_.op_str == "eax, 2")
    check(branch.mnemonic == "jne" and branch.operands[0].type == X86_OP_IMM)
    failure = branch.operands[0].imm
    check(any(target(i) == error and failure <= i.address < failure + 32 for i in code))
    pack = called(
        save,
        "<godot_core::builtin::collections::packed_array::PackedArray<T> as "
        "core::iter::traits::collect::FromIterator<T>>::from_iter",
    )

    # Distinguish the two erased RawGd<T> checks by the immediately following
    # FileAccess or RefCounted call. Verify both on the reader too.
    load = vm.one(reader + "GraphwarReplayReader::load_game")
    rtti = set(vm.sites("godot_core::obj::raw_gd::RawGd<T>::check_rtti"))
    unref_name = "godot_core::gen::classes::ref_counted::re_export::RefCounted::unreference"

    def preceding(pc, name):
        callee = called(pc, name)
        calls = [target(i) for i in body(pc) if i.mnemonic == "call"]
        [addr] = {calls[j - 1] for j, dest in enumerate(calls) if dest == callee and j}
        check(addr in rtti, ("RTTI before", name))
        return addr

    file_check = preceding(save, file + "store_buffer")
    check(file_check == preceding(save, file + "close") == preceding(load, file + "get_buffer"))
    ref_check = preceding(save, unref_name)
    check(ref_check == preceding(load, unref_name) and ref_check != file_check)
    write_open = called(save, file + "open")
    read_open = called(load, file + "open")
    check((write_open == read_open) == direct, "unexpected recorder open specialization")
    gate = "godot_ffi::binding::single_threaded::BindingStorage::is_initialized"
    gates = {pc for pc, name in vm.symbols if name == gate}
    checks = [target(i) for i in code if target(i) in gates]
    if direct:
        check(not any("::GameFiles" in name for _, name in vm.symbols), "unexpected GameFiles")
        check(not checks, "unexpected binding check in direct recorder")
        initialized = None
    else:
        initialized = called(save, gate)
        check(checks == [initialized, initialized], "expected two binding checks")
    append = reader + "append_event_lines"
    lines = called(load, append) if any(n == append for _, n in vm.symbols) else load
    parse_line = vm.one(reader + "parse_event_line")
    # append_event_lines loads the parse_event_line GOT address into a
    # callee-saved register, then calls through that register for each line.
    [loaded] = [
        i
        for i in body(lines)
        if i.mnemonic == "mov"
        and i.operands[1].type == X86_OP_MEM
        and i.operands[1].mem.base == X86_REG_RIP
        and vm.relative_slots.get(i.address + i.size + i.operands[1].mem.disp) == parse_line
    ]
    [invoked] = [
        i
        for i in body(lines)
        if i.mnemonic == "call" and i.op_str == loaded.reg_name(loaded.operands[0].reg)
    ]
    check(loaded.address < invoked.address)
    reg = loaded.operands[0].reg
    check(
        not any(
            reg in i.regs_access()[1]
            for i in body(lines)
            if loaded.address < i.address < invoked.address
        ),
        "parser register overwritten",
    )
    vector_offset = None
    if lines == load:
        # load_game still dispatches parse_event_line through the verified
        # register. Share the otherwise erased EventInfo growth site with the recorder.
        search = called(load, "<core::str::pattern::StrSearcher>::new")
        grow_name = "alloc::raw_vec::RawVec<T,A>::grow_one"
        grow = called(load, grow_name)
        check(grow == called(producer, grow_name), "different event vector growth")
        loop = body(load)
        [split] = [i for i in loop if i.mnemonic == "call" and target(i) == search]
        [j] = [j for j, i in enumerate(loop) if i.mnemonic == "call" and target(i) == grow]
        check(split.address < loaded.address < invoked.address < loop[j].address)
        arg = loop[j - 1]
        slot = re.fullmatch(r"rdi, \[rsp \+ (0x[0-9a-f]+|[1-9][0-9]*)\]", arg.op_str)
        check(arg.mnemonic == "lea" and slot, "missing event vector stack slot")
        lines, vector_offset = split.address, int(slot[1], 0)
    parse = called(parse_line, "serde_json::de::from_trait")
    called(parse, drop)
    return SimpleNamespace(
        legacy_196=True,
        string_path=direct,
        new=new,
        borrowed=borrowed,
        event=event,
        record=record,
        save=save,
        drop=drop_pc,
        owned=True,
        pack=pack,
        serde_return=serde_return,
        clock=called(
            event, "gw2_rebuild::graphwar_module_container::GraphwarModuleContainer::get_module_wk"
        ),
        initialized=initialized,
        now=called(save, "<std::time::SystemTime>::now"),
        mkdir=called(
            save,
            "godot_core::gen::classes::dir_access::re_export::DirAccess::make_dir_recursive_absolute",
        ),
        open=write_open,
        rtti=file_check,
        ref_rtti=ref_check,
        unref=called(save, unref_name),
        panic=called(line, "core::result::unwrap_failed"),
        default=called(pack, elem + "ffi_default"),
        resize=called(pack, elem + "op_resize"),
        index=called(pack, elem + "ffi_index_mut"),
        size=called(pack, elem + "op_size"),
        empty=called(pack, elem + "op_is_empty"),
        destroy=called(save, elem + "ffi_destroy"),
        store=called(save, file + "store_buffer"),
        close=called(save, file + "close"),
        write=call.address,
        inline=(text, create, created, cmp_.address),
        finish=finish,
        load=load,
        read=called(load, file + "get_buffer"),
        read_open=read_open,
        read_index=called(load, elem + "ffi_index_const"),
        inflate=called(load, "std::io::append_to_string"),
        lines=lines,
        vector_offset=vector_offset,
        parse=parse,
    )
