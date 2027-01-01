#!/usr/bin/env python3
"""Observe player callbacks in Linux 2.0.60 and an optimized Linux player.

Use --static first. --check runs a disposable Godot pair in a private
loopback-only namespace. --previous selects the known pre-fix negative control.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import (
    X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RCX, X86_REG_RDI, X86_REG_RDX, X86_REG_RIP, X86_REG_RSI, X86_REG_RSP,
    X86_REG_RAX, X86_REG_RBX, X86_REG_RBP, X86_REG_R12, X86_REG_R13, X86_REG_R14, X86_REG_R15,
)

import godot_pair as gp
from axis_assignment_scene import ENGINE, ORIGINAL, PLAYER, digest, require, trace
from gdext_symbols import profile_buttons, profile_saves, profile_setters
from player_grid_methods import matches
from player_profile_order import ACTIONS, validate
from loc_xrefs import Elf, parse_eh_frame
from player_profile_scene import SCENE

PREVIOUS = {
    "5867b1ca0e408c7ebb9e70e9b0c8c31b2bcb99aca1c916cd93f9d323706b30ca",
    "2ca0d3b49d44a3bafe6249f04a610d41e2a799663ab8f1de505b8380fdc991aa",
}
PARTS = ("skin", "face", "hat")
# Only the SHA-256-pinned Linux reference uses constant code addresses.
REFERENCE = dict(ready=0x3A2E10, load=0x4F57D0, refresh=0x4F8050, box=0x4F8330, icon=0x3EC6F0,
                 root=0x3AB590, node=[0x4068F0], weak=0x3D10E0,
                 subject=[0x4EFD70, 0x4F7770, 0x4F57A0, 0x4F8C10],
                 pressed=[0x4F7940, 0x4F7870, 0x4F77A0], setter=[0x417E20, 0x417D50, 0x417C70],
                 save=[0x417560], open=0x3EACF0, open_mode=3, store=0x3EA440, close=0x8B4F10,
                 process=0x4E68F0, redraw=0x8AB760)


def player_sites(path):
    text = subprocess.check_output(["nm", "-CS", "--defined-only", path], text=True)
    symbols = [(int(s[0], 16), s[3]) for line in text.splitlines()
               if len(s := line.split(None, 3)) == 4 and s[2].lower() in ("t", "d")]

    def many(part, suffix=""):
        return sorted({pc for pc, name in symbols if part in name and name.endswith(suffix)})

    def one(part, suffix=""):
        found = many(part, suffix)
        require(len(found) == 1, "need unique unstripped release player symbol", part, suffix, found)
        return found[0]

    def grid(method, *, closure=False, optional=False):
        hits = {pc for pc, name in symbols if matches(name, method, closure=closure)}
        require(len(hits) == 1 or (optional and not hits), "unexpected grid symbols", method, closure, hits)
        return hits.pop() if hits else None

    ctrl = "::GraphwarPlayerScreenControl>::"
    string = "::<&godot_core::builtin::strings::gstring::GString>"
    setters, signature = profile_setters(symbols)
    buttons = profile_buttons(symbols, signature)
    weak = many("::WeakCaller>::call::<", "::GraphwarPlayerScreenControl, &str>")
    require(len(weak) == 1 or (not weak and signature == "local"), "ambiguous weak callback", weak)
    selection = "::GodotPlayerScreenHost" if signature == "local" else "::GodotPlayerConfigFile"
    _, saves, _ = profile_saves(symbols)
    icons = many("::Button>::set_button_icon::<&", "::Texture2D>>")
    option = many("::Button>::set_button_icon::<core::option::Option<&", "::Texture2D>>>")
    icons += option
    require(icons, "no set_button_icon texture overload")
    load = grid("load_items", optional=True)
    vbox = many("::GodotPlayerScreenHost as ", "::PlayerScreenHost>::vbox")
    require(len(vbox) <= 1, "ambiguous vbox", vbox)
    root_loader = many("::GodotPlayerScreenHost", ">::root_loader")
    require(len(root_loader) <= 1, "ambiguous root_loader", root_loader)
    # Older save methods delegate to wrappers that convert both arguments
    # to GString. Verify the actual edges below before choosing either ABI.
    wrappers = many("::GodotPlayerConfigFile>::open", ">::open")
    if wrappers:
        require(len(wrappers) == 1, "ambiguous profile open", wrappers)
        wrappers.append(one("::GodotPlayerConfigFile as ", "::PlayerConfigFile>::store_string"))
    stores = many("::FileAccess>::store_string" + (string if wrappers else "::<&alloc::string::String>"))
    require(len(stores) <= 1 and (not wrappers or stores), "unexpected profile store", stores)
    return dict(
        ready=one("::GraphwarRootNode as ", "::INode>::ready"),
        load=load,
        constructor=one(ctrl, ">::new") if load is None else None,
        conversions=many("::node::re_export::Node> as ", "::GodotType>::from_ffi") if load is None else [],
        vbox=vbox[0] if vbox else None,
        lookup=one("::GraphwarNodes>::get_node_by_name::<", "::VBoxContainer>") if not vbox else None,
        refresh=grid("update_buttons_background"),
        box=grid("update_buttons_background_in_vbox"),
        icons=icons,
        inline=dict(option=option, validate=many("::Button>::__validated_obj"),
                    binding=many("::BindingStorage>::storage::BINDING"),
                    ptrcall=many("::Texture2D>>>,), ()>>::out_class_ptrcall::", "::{closure#0}::{closure#0}"),
                    dispatch=many("::signature::dispatch_class_ptrcall")),
        selection=many(selection + " as ", "::SkinSelection>::refresh"),
        root_loader=root_loader[0] if root_loader else None,
        root=one("::GraphwarNodes>::get_node_by_name::<", "::GraphwarRootNode>"),
        node=many("::RawGd<", "::node::re_export::Node>>::check_rtti"),
        weak=weak[0] if weak else None,
        subject=[one("::PlayerShowcase>::on_text_change")] +
                [grid(f"load_{part}s", closure=True) for part in PARTS],
        pressed=[buttons[part] for part in PARTS],
        handlers=[many(ctrl + f"{part}_button_pressed::<", selection + ">") for part in PARTS],
        setter=[setters[part] for part in PARTS],
        save=saves, wrappers=wrappers, open_mode=2 if wrappers else 3,
        open=one("::FileAccess>::open" + (string if wrappers else "::<&str>")),
        store=stores[0] if stores else None,
        finish=None if stores else dict(
            write=one("::GodotPlayerConfigFile as ", "::PlayerConfigFile>::finish_write"),
            close=one("::GodotPlayerConfigFile>::close_file"),
            named=one("::FileAccess>::store_string::<&str>"),
            validate=one("::FileAccess>::__validated_obj"),
            ptrcall=many("::GString>,), bool>>::out_class_ptrcall::", "::{closure#0}, bool>")),
        close=one("::FileAccess>::close"),
        process=one("::PlayerShowcase as ", "::IControl>::process"),
        redraw=one("::CanvasItem>::queue_redraw"),
        texture=many("::GraphwarTextureLoader>::get_skin_texture"),
        text_lookup=many("::BuildHasher>::hash_one::<&str>"),
        finish_write=many("::GodotPlayerConfigFile as ", "::PlayerConfigFile>::finish_write"),
        open_write=many("::GodotPlayerConfigFile as ", "::PlayerConfigFile>::open_write"),
    )


def load_arguments(before, after, *, inlined=False, by_ref=False):
    """Identify weak_self and the host across the first vbox lookup.

    The old aggregate result occupied RDI. With a unit result the controller
    and host move from RSI/RDX to RDI/RSI. The loader-only host moves
    weak_self after vbox. Once vbox is inlined the caller reads both
    Node words directly and can spill the host over the first lookup.
    """
    origins = {X86_REG_RDI: 0, X86_REG_RSI: 1, X86_REG_RDX: 2}
    controllers, loaders, node, stack, tables = [], [], [], {}, []
    preserved = (X86_REG_RBX, X86_REG_RBP, X86_REG_R12, X86_REG_R13, X86_REG_R14, X86_REG_R15)
    for i, ins in enumerate(before + after):
        if i == len(before) and not inlined:
            require(origins.get(X86_REG_RDX) == 0 and origins.get(X86_REG_RSI) == 1,
                    "unexpected controller/host at vbox", origins)
        if i == len(before) or (inlined and i < len(before) and ins.mnemonic == "call"):
            origins = {reg: value for reg, value in origins.items() if reg in preserved}
            if i < len(before):
                continue
        if inlined and i < len(before) and ins.mnemonic == "jmp":
            # A direct Gd clone rejoins at the lookup argument setup.
            require(i + 3 < len(before) and ins.operands[0].type == X86_OP_IMM
                    and ins.operands[0].imm == before[i+3].address
                    and [(op.mnemonic, op.op_str) for op in before[i+1:i+3]]
                    == [("xor", "ebx, ebx"), ("xor", "esi, esi")], "unexpected Node join")
            continue
        if ins.mnemonic in ("call", "jmp", "ret"):
            require(i >= len(before), "unexpected transfer before vbox", hex(ins.address))
            break
        ops = ins.operands
        if (by_ref and ins.mnemonic == "cmp" and ops[0].type == X86_OP_MEM
                and not ops[0].mem.index and ops[0].mem.disp == 0x168
                and ops[0].size == 8 and ops[1].type == X86_OP_IMM and ops[1].imm == 0):
            tables.append(origins.get(ops[0].mem.base))
        copied = None
        if (inlined and ins.mnemonic == "mov" and ops[0].type == X86_OP_MEM and
                ops[0].mem.base == X86_REG_RSP and not ops[0].mem.index):
            stack[ops[0].mem.disp] = origins.get(ops[1].reg) if ops[1].type == X86_OP_REG else None
        if ins.mnemonic == "mov" and ops[0].type == X86_OP_REG and ops[0].size == 8:
            src = ops[1]
            if src.type == X86_OP_REG:
                copied = origins.get(src.reg)
            elif inlined and src.type == X86_OP_MEM and not src.mem.index and src.mem.base == X86_REG_RSP:
                copied = stack.get(src.mem.disp)
            elif src.type == X86_OP_MEM and not src.mem.index and src.mem.base in origins:
                if src.mem.disp == 8:
                    controllers.append(origins[src.mem.base])
                elif src.mem.disp == 0:
                    loaders.append(origins[src.mem.base])
                elif src.mem.disp in (16, 24):
                    node.append((origins[src.mem.base], src.mem.disp))
        for reg in ins.regs_access()[1]:
            origins.pop(reg, None)
        if copied is not None:
            origins[ops[0].reg] = copied
    if inlined:
        require(after and sorted(node) == [(0, 16), (0, 24)], "unexpected inlined Node reads", node)
    if by_ref:
        require(inlined and (controllers, loaders, tables) == ([0], [], [1]),
                "unexpected direct loader", controllers, loaders, tables)
        return controllers[0], tables[0]
    if after:
        require((controllers, loaders) == ([0], [1]), "unexpected controller/loader reads", controllers, loaders)
        return controllers[0], loaders[0]
    host = origins.get(X86_REG_RSI)
    require((controllers, host) in (([0], 1), ([1], 2)), "unexpected load_items ABI", controllers, host)
    return controllers[0], host


def loader_field(before, reg=X86_REG_RSI):
    """Trace the loader register to its field in the refresh host.

    The optimizer can omit the unused controller, moving the host from
    RSI to RDI. Old hosts carry Rc<RefCell<T>> and pass a pointer 24 bytes
    into it. New hosts carry &T. Also verify the receiver live.
    """
    args = (X86_REG_RDI, X86_REG_RSI)
    add = 0
    for i in reversed(range(len(before))):
        ins = before[i]
        require(ins.mnemonic != "call", "unexpected call before loader lookup", hex(ins.address))
        if reg not in ins.regs_access()[1]:
            continue
        ops = ins.operands
        require(ins.mnemonic in ("lea", "mov") and len(ops) == 2 and ops[0].size == 8,
                "unrecognized loader assignment", hex(ins.address), ins.mnemonic, ins.op_str)
        src = ops[1]
        if src.type == X86_OP_REG:
            reg = src.reg
            continue
        require(src.type == X86_OP_MEM and not src.mem.index, "unexpected loader source", ins.op_str)
        if ins.mnemonic == "lea":
            add += src.mem.disp
            reg = src.mem.base
        else:
            base = src.mem.base
            require(base in args and 0 <= src.mem.disp <= 64 and add in (0, 24),
                    "unexpected host field", ins.op_str, add)
            require(all(op.mnemonic != "call" and base not in op.regs_access()[1] for op in before[:i]),
                    "overwritten host register", ins.op_str)
            return args.index(base), [src.mem.disp, add]
    raise ValueError("Cannot recover refresh host loader field")


def skin_lookup(prefix, *, by_ref=False):
    """The inlined lookup passes (skin table state, name pointer, byte length)."""
    if by_ref:
        # update_buttons_background(self, name, loader) forwards the name
        # unchanged. The loader in RCX is already the object, not a host.
        guard, = [i for i, ins in enumerate(prefix)
                  if (ins.mnemonic, ins.op_str) == ("cmp", "qword ptr [rcx + 0x168], 0")]
        table, = [i for i, ins in enumerate(prefix)
                  if (ins.mnemonic, ins.op_str) == ("lea", "rdi, [rcx + 0x170]")]
        require(guard + 1 < table and prefix[guard+1].mnemonic == "je"
                and all(ins.mnemonic in ("push", "sub", "cmp", "je", "mov", "lea")
                        and ins.operands[0].size == 8
                        and not {X86_REG_RSI, X86_REG_RDX, X86_REG_RCX}.intersection(ins.regs_access()[1])
                        for ins in prefix)
                and all(X86_REG_RDI not in ins.regs_access()[1] for ins in prefix[table+1:]),
                "unexpected direct skin lookup")
        return 3, None
    lea, data, length = prefix[-3:]
    require(lea.mnemonic == "lea" and lea.operands[0].reg == X86_REG_RDI
            and lea.operands[1].type == X86_OP_MEM and not lea.operands[1].mem.index
            and lea.operands[1].mem.disp == 0x170, "wrong skin table", lea.op_str)
    require((data.mnemonic, data.op_str, length.mnemonic, length.op_str)
            == ("mov", "rsi, rdx", "mov", "rdx, rcx"), "unexpected skin name arguments")
    require(all(not {X86_REG_RDX, X86_REG_RCX}.intersection(ins.regs_access()[1])
                for ins in prefix[:-3]), "overwritten refresh name")
    reg = lea.operands[1].mem.base
    name = lea.reg_name(reg)
    pos, = [i for i, ins in enumerate(prefix)
            if (ins.mnemonic, ins.op_str) == ("cmp", f"qword ptr [{name} + 0x168], 0")]
    check, missing, _, empty = prefix[pos-2:pos+2]
    require(check.mnemonic == "test" and check.op_str == f"{name}, {name}"
            and missing.mnemonic == empty.mnemonic == "je" and missing.op_str == empty.op_str,
            "unexpected skin table guards")
    return loader_field(prefix[:-3], reg)


def ready_grid(body, target, at):
    """Locate the inlined grid between the two RefCell borrows and their release."""
    require(at["vbox"] is None and at["root_loader"] is None, "unexpected ready grid host")
    (ctor,) = [i for i, ins in enumerate(body) if target(ins) == at["constructor"]]
    first, second, third = [i for i, ins in enumerate(body) if target(ins) == at["lookup"]]
    (refresh,) = [i for i, ins in enumerate(body) if target(ins) == at["refresh"]]
    begin, end = ctor + 25, refresh + 7
    require(ctor + 16 < begin < first < second < third < refresh and end + 3 < len(body),
            "unexpected grid order in ready")

    def match(index, text):
        ins = body[index]
        require(f"{ins.mnemonic} {ins.op_str}" == text, "unexpected inlined grid",
                hex(ins.address), ins.mnemonic, ins.op_str, text)

    # R14 is the controller allocation. The loader is already borrowed,
    # and RAX points to its payload before the controller's Node is read.
    require(target(body[begin+12]) in at["node"], "missing controller Node check")
    if first == begin + 20:
        slot = 0x68
        match(begin+13, "mov rdi, r14")
        match(begin+14, "mov rsi, r15")
        require(target(body[begin+15]) in at["conversions"], "missing Node conversion")
        match(first-1, "mov rsi, rax")
    else:
        require(first == begin + 18, "unexpected Node conversion")
        slot = 0x60
        match(first-2, "mov rsi, r14")
        match(first-1, "mov rdx, r15")
    match(ctor+1, f"mov qword ptr [rsp + {slot:#x}], rax")
    match(begin-16, f"mov r14, qword ptr [rsp + {slot:#x}]")
    match(begin-14, "cmp qword ptr [r14 + 0x10], 0")
    match(begin-11, "mov qword ptr [r14 + 0x10], 0xffffffffffffffff")
    match(begin-9, "mov rcx, qword ptr [rax + 0x1a0]")
    match(begin-5, "inc rax")
    match(begin-4, "mov qword ptr [rcx + 0x10], rax")
    match(begin-3, "mov qword ptr [rsp + 0xa8], rcx")
    match(begin-2, "lea rax, [rcx + 0x18]")
    match(begin-1, "mov qword ptr [rsp + 0xc8], rax")
    match(begin, "mov rax, r14")
    match(begin+1, "mov r14, qword ptr [r14 + 0x28]")
    match(begin+5, "mov r15, qword ptr [rax + 0x30]")
    match(first+3, f"mov rax, qword ptr [rsp + {slot:#x}]")
    match(first+4, "mov rcx, rax")
    match(first+5, "add rcx, 0x18")
    match(first+6, "mov qword ptr [rsp + 0x3b0], rcx")
    match(refresh-3, "lea rsi, [rsp + 0xc8]")
    match(refresh-2, "mov rdi, qword ptr [rsp + 0x3b0]")
    match(refresh+3, f"je {body[end].address:#x}")
    match(end, "mov rax, qword ptr [rsp + 0xa8]")
    match(end+1, "dec qword ptr [rax + 0x10]")
    match(end+2, f"mov rax, qword ptr [rsp + {slot:#x}]")
    match(end+3, "inc qword ptr [rax + 0x10]")
    return body[begin].address, body[end].address, slot


def sites(path):
    original = path.name == ORIGINAL
    if original:
        require(digest(path) == gp.FILES[ORIGINAL], "original SHA-256")
    at = REFERENCE.copy() if original else player_sites(path)
    require(at["node"], "no RawGd<Node>::check_rtti")
    elf = Elf(path)
    rel = elf.relative_relocs()
    if original:
        require(rel.get(0x9BAC98) == 0x3C2530, "positive GOT control")
    eh = elf.sec(".eh_frame")
    sizes = dict(parse_eh_frame(elf.read(eh["addr"], eh["size"]), eh["addr"]))
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True

    def ops(pc):
        require(pc in sizes, "missing function bounds", hex(pc))
        return list(md.disasm(elf.read(pc, sizes[pc]), pc))

    def target(ins):
        if ins.mnemonic not in ("call", "jmp"):
            return None
        op = ins.operands[0]
        if op.type == X86_OP_IMM:
            return op.imm
        if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
            return rel.get(ins.address + ins.size + op.mem.disp)
        return None

    edges = {}

    def edge(label, caller, targets, count=1):
        body = ops(caller)
        hits = [i for i, ins in enumerate(body) if target(ins) in targets]
        require(len(hits) == count, "unexpected call count", label, hits)
        edges[label] = [hex(body[i].address) for i in hits]
        return body[:hits[0]], target(body[hits[0]])

    def method_slot(label, caller, validators):
        prefix, _ = edge(label + "->validate", caller, validators)
        bases = {ins.operands[0].reg for ins in prefix if ins.mnemonic == "mov"
                 and ins.operands[1].type == X86_OP_MEM and ins.operands[1].mem.base == X86_REG_RIP
                 and rel.get(ins.address + ins.size + ins.operands[1].mem.disp) == at["binding"]}
        table, = [ins.operands[1].mem.disp for ins in prefix if ins.mnemonic == "lea"
                  and ins.operands[1].mem.base in bases and not ins.operands[1].mem.index]
        ins = prefix[-2]
        require(ins.mnemonic == "mov" and ins.operands[1].type == X86_OP_MEM
                and ins.operands[1].mem.base == X86_REG_RAX and not ins.operands[1].mem.index
                and ins.operands[1].mem.disp > 0, "unexpected method slot", label, ins.op_str)
        return table, ins.operands[1].mem.disp

    for a, b, n in (("ready", "load", 1), ("load", "refresh", 1), ("refresh", "box", 2),
                    ("process", "redraw", 1)):
        if b == "load" and at["load"] is None:
            start, end, at["ctrl_slot"] = ready_grid(ops(at["ready"]), target, at)
            require(start not in sizes, "grid starts at standalone FDE", hex(start))
            sizes[start] = end - start
            at["load"], at["load_end"] = start, end
            edges["ready:inlined-load"] = [hex(start), hex(end)]
        else:
            edge(f"{a}->{b}", at[a], [at[b]], n)
    # Both Button overloads can coexist. Hook only the unique call from the grid.
    icons = [at["icon"]] if original else at.pop("icons")
    inline = at.pop("inline", None)
    if original or any(target(ins) in icons for ins in ops(at["box"])):
        _, at["icon"] = edge("box->icon", at["box"], icons)
    else:
        # Some releases inline the setter. Recover its method-bind table
        # and slot from the named overload, then match the grid's dispatch.
        setter, = inline["option"]
        at["binding"], = inline["binding"]
        at["table"], at["slot"] = method_slot("icon", setter, inline["validate"])
        require(method_slot("box", at["box"], inline["validate"]) == (at["table"], at["slot"]),
                "inline call is not set_button_icon")
        prefix, at["icon"] = edge("box->icon ptrcall", at["box"], inline["ptrcall"])
        edge("icon ptrcall->dispatch", at["icon"], inline["dispatch"])
        call = ops(at["box"])[len(prefix)]
        require(call.address > int(edges["box->validate"][0], 16) and call.mnemonic == "call", "unexpected icon dispatch")
        at["icon_return"] = call.address + call.size
    edge("name->save", at["subject"][0], at["save"])
    handlers = list(at["pressed"])
    candidates = at.pop("handlers", [() for _ in PARTS])
    for i, part in enumerate(PARTS):
        closure = at["subject"][i+1]
        if at["weak"] is None:
            # When WeakCaller has been inlined, prove the same RefCell
            # borrow and release around the exact button's direct call.
            body, _ = edge(f"{part}->pressed", closure, [handlers[i]])
            k = len(body)
            code = ops(closure)
            require(k >= 4 and len(code) > k+2 and code[k].mnemonic == "call"
                    and code[k-4].mnemonic == "cmp" and code[k-4].op_str == "qword ptr [rbx + 0x10], 0"
                    and code[k-3].mnemonic == "jne" and code[k-3].operands[0].imm > code[k+2].address
                    and code[k-2].mnemonic == "mov" and code[k-2].op_str == "qword ptr [rbx + 0x10], 0xffffffffffffffff"
                    and code[k-1].mnemonic == "lea" and code[k-1].op_str == "rdi, [rbx + 0x18]"
                    and code[k+1].mnemonic == "inc" and code[k+1].op_str == "qword ptr [rbx + 0x10]"
                    and code[k+2].mnemonic == "dec" and code[k+2].op_str == "qword ptr [rbx]",
                    "unexpected inline weak borrow", part)
        else:
            # The closure hands the concrete callback to WeakCaller in RSI.
            body, _ = edge(f"{part}->weak", closure, [at["weak"]])
            require(any(ins.mnemonic == "lea" and ins.operands[0].reg == X86_REG_RSI and
                        ins.operands[1].mem.base == X86_REG_RIP and
                        ins.address + ins.size + ins.operands[1].mem.disp == at["pressed"][i]
                        for ins in body), "unexpected pressed callback", part)
        # The callback can either contain the handler or call its concrete specialization.
        if candidates[i] and any(target(ins) in candidates[i] for ins in ops(handlers[i])):
            require(not any(target(ins) == at["setter"][i] for ins in ops(handlers[i])),
                    "unexpected extra setter", part)
            _, handlers[i] = edge(f"{part}->handler", handlers[i], candidates[i])
        edge(f"{part}->setter", handlers[i], [at["setter"][i]])
        edge(f"set_{part}->save", at["setter"][i], at["save"])
    if original:
        prefix, at["texture"] = edge("refresh->skin map", at["refresh"], [0x47DAA0])
        call = ops(at["refresh"])[len(prefix)]
        require(call.mnemonic == "call" and call.address == 0x4F8081, "unexpected Linux skin lookup")
        at["refresh_host"], at["loader"] = skin_lookup(prefix, by_ref=True)
        at["texture_return"] = call.address + call.size
        edge("skin->node", at["pressed"][0], at["node"])
        for key in ("root", "refresh"):
            edge("skin->" + key, at["pressed"][0], [at[key]])
        require(edges["skin->node"] == ["0x4f7a0d"] and edges["skin->setter"] == ["0x4f79e1"],
                "unexpected Linux skin call sites", edges)
    else:
        wrappers = at.pop("wrappers")
        finish = at.pop("finish")
        if finish:
            # Video builds may inline store_string into finish_write. Use the
            # named &str overload to distinguish its shared ptrcall from other writes.
            at["binding"], = inline["binding"]
            validators = [finish["validate"]]
            slot = method_slot("store", finish["named"], validators)
            require(method_slot("finish", finish["write"], validators) == slot, "wrong inline file method")
            at["store_binding"] = slot
            _, at["store"] = edge("store->ptrcall", finish["named"], finish["ptrcall"])
            prefix, _ = edge("finish->ptrcall", finish["write"], [at["store"]])
            call = ops(finish["write"])[len(prefix)]
            require(call.mnemonic == "call", "unexpected store dispatch")
            at["store_return"] = call.address + call.size
            edge("store ptrcall->dispatch", at["store"], inline["dispatch"])
            edge("finish->close_file", finish["write"], [finish["close"]])
            edge("close_file->close", finish["close"], [at["close"]])
            for j, save in enumerate(at["save"]):
                edge(f"save[{j}]->finish", save, [finish["write"]])
        open_write = at.pop("open_write")
        finish_write = at.pop("finish_write")
        outlined = not finish and not wrappers and any(
            target(ins) in finish_write for save in at["save"] for ins in ops(save))
        if outlined:
            write, = finish_write
            for j, save in enumerate(at["save"]):
                edge(f"save[{j}]->finish", save, [write])
                require(not any(target(ins) == at["store"] for ins in ops(save)), "extra direct store")
            edge("finish->store", write, [at["store"]])
            edge("finish->close", write, [at["close"]])
        for i, method in enumerate(("open",) if finish or outlined else ("open", "store")):
            caller = method
            pc = at[method]
            if wrappers:
                caller = "file_" + method
                edge(f"{caller}->{method}", wrappers[i], [pc])
                pc = wrappers[i]
            elif method == "open" and open_write:
                # open_write can survive even when finish_write is inlined.
                for save in at["save"]:
                    (opening,) = [target(ins) for ins in ops(save) if target(ins) in [pc, *open_write]]
                    if opening != pc:
                        require(len(at["save"]) == 1, "unexpected shared open_write")
                        caller = "open_write"
                        edge("open_write->open", opening, [pc])
                        pc = opening
            for j, save in enumerate(at["save"]):
                edge(f"save[{j}]->{caller}", save, [pc])
        direct = at["root_loader"] is None
        by_ref = direct and not at["selection"]
        inlined = at["vbox"] is None
        lookup = at["lookup"] if inlined else at["vbox"]
        before, _ = edge("load->vbox", at["load"], [lookup], 3)
        after = ops(at["load"])[len(before)+1:] if direct else []
        if "load_end" not in at:
            at["load_ctrl"], at["load_host"] = load_arguments(before, after, inlined=inlined, by_ref=by_ref)
        edge("refresh->vbox", at["refresh"], [lookup], 2)
        if inlined:
            # Pair each Node check and typed lookup by the return addresses
            # in these two functions, excluding recursive grid traversal.
            require(direct, "unexpected inline vbox on legacy host")
            at["grid"] = []
            names = ("SkinsVbox", "FacesVbox", "HatsVbox")
            for phase, labels in (("load", names), ("refresh", names[1:])):
                body = ops(at[phase])
                edge(phase + "->node", at[phase], at["node"], len(labels))
                calls = [ins for ins in body if target(ins) in (*at["node"], lookup)]
                for name, check, call in zip(labels, calls[::2], calls[1::2], strict=True):
                    require(check.mnemonic == call.mnemonic == "call" and target(check) in at["node"]
                            and target(call) == lookup, "wrong Node/lookup pair", phase, name)
                    at["grid"].append([check.address + check.size, call.address + call.size, name])
        else:
            edge("vbox->node", at["vbox"], at["node"])
        for part, pc in zip(PARTS, handlers, strict=True):
            checks = [hex(ins.address) for ins in ops(pc) if target(ins) in at["node"]]
            expected = part == "skin" if by_ref else not at["selection"]
            require(len(checks) == int(expected), "unexpected direct Node checks", part, checks)
            edges[f"{part}->node (direct)"] = checks
        skin = handlers[0]
        if at["selection"]:
            _, selection = edge("skin->selection", skin, at["selection"])
            edge("selection->node", selection, at["node"])
            if direct:
                edge("selection->root", selection, [at["root"]])
            else:
                edge("selection->root_loader", selection, [at["root_loader"]])
            edge("selection->refresh", selection, [at["refresh"]])
        else:
            edge("skin->node", skin, at["node"])
            if by_ref:
                edge("skin->root", skin, [at["root"]])
            else:
                edge("skin->root_loader", skin, [at["root_loader"]])
            edge("skin->refresh", skin, [at["refresh"]])
        if not direct:
            edge("root_loader->root", at["root_loader"], [at["root"]])
        getters = at.pop("texture")
        lookups = at.pop("text_lookup")
        refresh = ops(at["refresh"])
        if any(target(ins) in getters for ins in refresh):
            before, at["texture"] = edge("refresh->texture", at["refresh"], getters)
            at["refresh_host"], at["loader"] = loader_field(before)
        else:
            require(direct, "inlined skin lookup requires loader-only host")
            before, at["texture"] = edge("refresh->skin map", at["refresh"], lookups)
            call = refresh[len(before)]
            require(call.mnemonic == "call", "missing skin lookup return")
            at["refresh_host"], at["loader"] = skin_lookup(before, by_ref=by_ref)
            at["texture_return"] = call.address + call.size
            # Check the three tables independently in the initial grids.
            body = ops(at["load"])
            rows = [i for i, ins in enumerate(body) if target(ins) == lookup]
            maps = [i for i, ins in enumerate(body) if target(ins) in lookups]
            # An inlined load keeps the Rc allocation in the stack slot.
            # Other loads address the texture loader payload directly.
            shift = 24 if "load_end" in at else 0
            offsets = [n + shift for n in (0x168, 0x198, 0x1c8)]
            for i, j, stop, offset in zip(rows, maps, rows[1:] + [len(body)], offsets,
                                          strict=True):
                require(i < j < stop and target(body[j]) == at["texture"], "wrong grid lookup order")
                (guard,) = [ins for ins in body[i+1:j] if ins.mnemonic == "cmp"
                            and ins.operands[0].type == X86_OP_MEM and ins.operands[0].mem.base != X86_REG_RSP
                            and ins.operands[0].mem.disp in offsets]
                if shift:
                    index = body.index(guard)
                    reg, gap = ("r15", 1) if i == rows[0] else ("rbx", 2)
                    src = body[index-gap]
                    require(guard.reg_name(guard.operands[0].mem.base) == reg and src.mnemonic == "mov"
                            and src.op_str == f"{reg}, qword ptr [rsp + 0xa8]"
                            and (gap == 1 or body[index-1].mnemonic == "je"), "wrong grid loader slot")
                require(guard.operands[0].mem.disp == offset and guard.operands[1].type == X86_OP_IMM
                        and guard.operands[1].imm == 0, "wrong grid map", guard.op_str)
        if by_ref:
            require((at.get("load_ctrl"), at.get("load_host"), at["refresh_host"], at["loader"])
                    == (0, 1, 3, None), "unexpected direct loader arguments")
        elif direct:
            require((at["refresh_host"], at["loader"]) == (1, [0, 0]), "unexpected loader-only host")
    return at, edges


def scene_source(*, normal_only=False):
    """Reuse the profile seed, real button lookup and audio drain from the editor probe."""
    header, split, _ = SCENE.partition("func click(cmd):")
    require(split and "func button(cmd):" in header, "unexpected player_profile_scene format")
    drain, split, tail = gp.AUDIO_CLEANUP.partition('    print("DONE")')
    require(split and tail.strip() == "quit()", "unexpected audio drain format")
    body = r'''
var rows := []
var expected_skin := "yellow"

func one(stage, key, value):
    if key == "name":
        field.text = value
        field.emit_signal("text_changed", field.text)
    else:
        var item = button(key)
        item.input_text = value
        item.emit_signal("pressed")
        item.input_text = key
        if key == "pink" and stage != "missing":
            expected_skin = value
    var texture = button(expected_skin).icon
    if texture == null:
        push_error("Missing texture for " + expected_skin)
        quit(3)
        return
    var icons = scene.find_children("SkinBackgroundButton", "GraphwarButton", true, false)
    var hits := 0
    for icon in icons:
        hits += int(icon.icon == texture)
    var content = null if DirAccess.dir_exists_absolute(PROFILE) else disk()
    rows.append([stage, key, value, field.text, expected_skin, icons.size(), hits, content])
    await process_frame
    await process_frame

func start():
    var home := OS.get_environment("GW2_PROFILE_HOME")
    var path := ProjectSettings.globalize_path(PROFILE).simplify_path()
    var go := OS.get_environment("GW2_GO")
    var orig := FileAccess.file_exists("res://Graphwar.gdextension")
    if (home.is_empty() or home != OS.get_environment("HOME") or go != home + "/go"
            or not path.begins_with(home + "/DATA/") or FileAccess.file_exists(PROFILE)
            or DirAccess.dir_exists_absolute(PROFILE)
            or orig != (OS.get_environment("GW2_PROFILE_SIDE") == "original")):
        push_error("Expected isolated profile and correct project")
        quit(3)
        return
    root.size = Vector2i(1920, 1160)
    put("name: 初始\nskin: yellow\nface: regular_eyes\nhat: soldier_helmet\nmuted: false\n")
    FileAccess.open(go + ".ready", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        await process_frame
    scene = load("res://main.tscn" if orig else "res://scenes/main.tscn").instantiate()
    scene.get_node("Ad_holder").set_script(FakeAdHolder)
    root.add_child(scene)
    await process_frame
    await process_frame
    field = scene.find_child("PlayerNameLineEdit", true, false)
    var showcase = scene.find_child("PlayerShowcase", true, false)
    button("player_settings").emit_signal("pressed")
    await process_frame
    await process_frame
    if (not field or not showcase or field.text != "初始" or not field.is_visible_in_tree()
            or not field.text_changed.is_connected(Callable(showcase, "on_text_change"))):
        quit(4)
        return
    var actions := __ACTIONS__
    for i in actions.size():
'''
    if not normal_only:
        body += r'''        if i == 4:
            if (DirAccess.rename_absolute(PROFILE, "user://keep") != OK
                    or DirAccess.make_dir_absolute(PROFILE) != OK):
                quit(5)
                return
        if i == 8:
            if not DirAccess.dir_exists_absolute(PROFILE) or DirAccess.remove_absolute(PROFILE) != OK:
                quit(6)
                return
        if i == 13:
            scene.call("purchase_pending")
'''
    body += r'''        await one(actions[i][0], actions[i][1], actions[i][2])
'''
    if normal_only:
        body += r'''    button("exit_player_settings").emit_signal("pressed")
    await process_frame
    await process_frame
    if field.is_visible_in_tree() or not button("player_settings").is_visible_in_tree() or disk() != rows[-1][-1]:
        quit(7)
        return
'''
    body += r'''    print("TRACE ", JSON.stringify(rows))
    await finish_audio(scene, active_generators(scene))
'''
    handshake = r'''    var go := OS.get_environment("GW2_GO")
    FileAccess.open(go + ".done", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go + ".quit"):
        await process_frame
    print("DONE")'''
    actions = ACTIONS[:4] if normal_only else ACTIONS
    if normal_only:
        require(len(actions) == 4 and all(row[0] == "ok" for row in actions), "expected normal profile actions")
    return header + body.replace("__ACTIONS__", json.dumps(actions, ensure_ascii=False)) + drain + handshake + tail


JS = r'''
const base = Process.getModuleByName(library).base;
const hook = (pc, fn) => Interceptor.attach(base.add(pc), fn);
const borrowed = p => p.sub(8).readS64().toNumber();
const hostLoader = host => at.loader === null ? host : host.add(at.loader[0]).readPointer().add(at.loader[1]);
let ctrl, config, loader, active, ui, last, entering, tid, textures, skin;
const actions = [];
function need(ok, msg) { if (!ok) throw Error(msg); }
function state(k) {
    if (!active) return;
    const events = active.events, prev = events.at(-1), fields = [];
    for (let i = 0; i < 7; ++i) {
        const s = config.add(24*i), n = s.add(16).readU64().toNumber();
        need(n < 96, "unexpected profile string length " + i);
        fields.push(n ? s.add(8).readPointer().readUtf8String(n) : "");
    }
    const row = [k, [borrowed(ctrl), borrowed(config), borrowed(loader)],
                 config.add(168).readU32(), fields, config.add(172).readU8()];
    if (k === "icon" && prev && prev[0] === k && JSON.stringify(prev.slice(0,5)) === JSON.stringify(row))
        ++prev[5];
    else events.push([...row, 1]);
}
function begin(k, thread) {
    need(!active && thread === tid, "nested or off-thread " + k);
    actions.push(active = {k, events:[]});
    state("enter");
}
function end() {
    state("exit");
    last = active;
    active = null;
}
function loadStart(thread, controller, textures) {
    tid = thread;
    ctrl = controller;
    need(ctrl.add(8).readPointer().add(24).equals(ctrl), "controller weak self");
    config = ctrl.readPointer().add(24);
    loader = textures;
    if (at.grid) gridIndex = 0;
    begin("load", tid);
}
function loadDone() {
    need(active && active.k === "load", "missing grid entry");
    if (at.grid) need(gridIndex === null, "missing initial grid refresh");
    end();
}
if (at.load_end) {
    hook(at.load, function() {
        const c = this.context;
        need(c.rsp.add(at.ctrl_slot).readPointer().equals(c.r14) &&
             c.rsp.add(0xc8).readPointer().equals(c.rax), "inline grid entry");
        loadStart(this.threadId, c.r14.add(24), c.rax);
    });
    hook(at.load_end, function() {
        const sp = this.context.rsp;
        need(this.threadId === tid && sp.add(at.ctrl_slot).readPointer().add(24).equals(ctrl) &&
             sp.add(0xa8).readPointer().add(24).equals(loader), "inline grid exit");
        loadDone();
    });
} else hook(at.load, {
    onEnter(a) {
        loadStart(this.threadId, a[original ? 0 : at.load_ctrl], original ? a[1] : hostLoader(a[at.load_host]));
    },
    onLeave: loadDone
});
at.subject.forEach((pc,i) => hook(pc, {
    onEnter(a) {
        if (i) need(a[0].readPointer().add(24).equals(ctrl), "weak receiver");
        begin(["name","skin","face","hat"][i], this.threadId);
    },
    onLeave() { end(); }
}));
at.setter.forEach((pc,i) => hook(pc, {
    onEnter(a) {
        if (active) need(active.k === ["skin","face","hat"][i] && a[0].equals(config), "wrong setter");
        state("set");
    },
    onLeave() { state("set-end"); }
}));
at.save.forEach(pc => hook(pc, {
    onEnter(a) {
        if (active) need(a[0].equals(config), "wrong config in save");
        state("save");
    },
    onLeave() { state("save-end"); }
}));
hook(at.open, {
    onEnter(a) {
        if (active) {
            this.result = a[0];
            need(a[at.open_mode].toInt32() === 2, "write mode");
            state("open");
        }
    },
    onLeave() {
        if (this.result) state(this.result.readU32() ? "opened" : "failed");
    }
});
for (const k of ["store","close","box","root"]) hook(at[k], function() {
    if (this.threadId !== tid) return;
    if (k === "store" && at.store_return) {
        if (!this.context.rsp.readPointer().equals(base.add(at.store_return))) return;
        const [table, slot] = at.store_binding;
        const expected = base.add(at.binding).add(table).readPointer().add(slot).readPointer();
        need(!expected.isNull() && this.context.rsi.add(8).readPointer().readPointer().equals(expected),
             "wrong inline file method");
    }
    state(k);
});
// A loader-only host passes the controller itself to vbox. Check that each
// such lookup uses its own Node, separately from the callback event list.
let gridChecks = null, gridIndex = null;
if (at.grid) hook(at.lookup, function() {
    const pc = this.context.rsp.readPointer();
    if (!at.grid.some(row => pc.equals(base.add(row[1])))) return;
    const c = this.context, row = at.grid[gridIndex];
    need(active && this.threadId === tid && row && pc.equals(base.add(row[1])) &&
         gridChecks === 1 && c.rsi.equals(ctrl.add(16).readPointer()) &&
         c.rdx.equals(ctrl.add(24).readPointer()) && c.r8.toInt32() === row[2].length &&
         c.rcx.readUtf8String(row[2].length) === row[2], "inline vbox lookup");
    gridChecks = null;
    ++gridIndex;
});
if (!original && !at.grid && at.root_loader === null) hook(at.vbox, {
    onEnter(a) {
        need(active && (active.k === "load" || ui) && this.threadId === tid &&
             gridChecks === null && a[2].equals(ctrl), "vbox receiver");
        gridChecks = 0;
    },
    onLeave() {
        need(gridChecks === 1, "controller Node lookup in vbox");
        gridChecks = null;
    }
});
// Compare checks on the controller's own Node only, excluding grid traversal.
for (const pc of at.node) hook(pc, function() {
    if (active && this.threadId === tid && this.context.rdi.equals(ctrl.add(16))) {
        if (at.grid && gridIndex !== null) {
            const c = this.context, row = at.grid[gridIndex];
            need(row && c.rsp.readPointer().equals(base.add(row[0])) && gridChecks === null &&
                 c.rdx.toInt32() === 5 && c.rsi.readUtf8String(5) === "clone", "inline vbox receiver");
            gridChecks = 1;
        } else if (gridChecks !== null) ++gridChecks;
        else if (!ui && active.k !== "load") state("node");
    }
});
hook(at.refresh, {
    onEnter(a) {
        if (original || at.root_loader === null) need(a[0].equals(ctrl), "refresh receiver");
        need(hostLoader(a[at.refresh_host]).equals(loader), "different loader on refresh");
        if (at.grid) {
            need(gridChecks === null && gridIndex === (active.k === "load" ? 3 : null), "load grid order");
            gridIndex = 3;
        }
        if (at.texture_return) skin = at.loader === null ? [a[1], a[2]] : [a[2], a[3]];
        textures = 0;
        ui = true;
        state("refresh");
    },
    onLeave() {
        need(textures === 1, "missing skin lookup");
        if (at.grid) {
            const boxes = active.events.filter(row => row[0] === "box").length;
            need(gridChecks === null && gridIndex === 3 + boxes, "refresh grid order");
            gridIndex = null;
        }
        state("refresh-end");
        ui = false;
    }
});
hook(at.texture, function() {
    if (ui && this.threadId === tid) {
        const c = this.context;
        if (at.texture_return) {
            // Other lookups share the same function, even during refresh.
            if (!c.rsp.readPointer().equals(base.add(at.texture_return))) return;
            need(c.rdi.equals(loader.add(0x170)) && c.rsi.equals(skin[0]) && c.rdx.equals(skin[1]),
                 "wrong skin map or name");
        } else need(c.rsi.equals(loader), "skin lookup receiver");
        need(borrowed(loader) === 1, "skin loader borrow");
        ++textures;
    }
});
hook(at.icon, function() {
    if (!ui || this.threadId !== tid) return;
    if (at.icon_return) {
        // The ptrcall closure is shared with other Godot methods.
        // This is an instruction listener. At the x86-64 callee entry the
        // stack holds the saved caller PC, before the first push.
        if (!this.context.rsp.readPointer().equals(base.add(at.icon_return))) return;
        const expected = base.add(at.binding).add(at.table).readPointer().add(at.slot).readPointer();
        need(!expected.isNull() && this.context.rdi.readPointer().readPointer().equals(expected),
             "wrong inline icon method");
    }
    state("icon");
});
hook(at.process, {
    onEnter() { entering = this.threadId; },
    onLeave() { entering = null; }
});
hook(at.redraw, function() {
    if (last && !active && this.threadId === entering && entering === tid) {
        active = last;
        state("redraw");
        active = null;
    }
});
Interceptor.flush();
rpc.exports = {snapshot() { return actions; }};
'''

def source(path, expected_hash):
    require(digest(path) == expected_hash, "unexpected library SHA-256", path, expected_hash)
    at, edges = sites(path)
    print(path.name, expected_hash, json.dumps(dict(sites=at, calls=edges)), flush=True)
    header = dict(library=path.name, original=path.name == ORIGINAL, at=at)
    return "const {library, original, at} = " + json.dumps(header) + ";\n" + JS


def run(work, program, label, js):
    home = work / (label + "-profile")
    env = gp.isolated_home(home)
    for key in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS"):
        env.pop(key, None)
    runtime = home / "runtime"
    runtime.mkdir(mode=0o700)
    env.update(XDG_RUNTIME_DIR=str(runtime), XDG_STATE_HOME=str(home / "STATE"), TMPDIR=str(home),
               GW2_GO=str(home / "go"), GW2_PROFILE_HOME=str(home), GW2_PROFILE_SIDE=label)
    cmd = [*program, "--headless", "--disable-crash-handler", "--script", work / "test.gd",
           "--max-fps", "60", "--", "--broker-address=127.0.0.1:9", "--logger-port=0",
           "--broadcast-port=0", "--crash-report-address=127.0.0.1:9"]
    result = trace(home, cmd, env, js)
    print(label, json.dumps(result, ensure_ascii=False), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--static", action="store_true", help="resolve addresses and parse JS only")
    mode.add_argument("--check", action="store_true", help="check real callbacks on both sides")
    parser.add_argument("--client", type=Path, required=True, help="unstripped optimized player project")
    parser.add_argument("--normal-only", action="store_true", help="edit name, skin, face and hat, then return")
    parser.add_argument("--previous", action="store_true", help="require the pinned pre-fix negative control")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O to retain shared probe checks")
    lib = args.client / PLAYER
    target = digest(lib)
    if args.previous:
        require(target in PREVIOUS, "wrong previous library SHA-256", target)
    require(digest(gp.GODOT) == ENGINE, "expected Godot 4.7.2")
    scene = scene_source(normal_only=args.normal_only)
    if args.static:
        require(digest(gp.GAME / "Graphwar.pck") == gp.FILES["Graphwar.pck"], "PCK SHA-256")
        for path, sha in ((gp.GAME / ORIGINAL, gp.FILES[ORIGINAL]), (lib, target)):
            subprocess.run(["node", "--check", "-"], input=source(path, sha), text=True, check=True)
        print("Static checks only. No Godot execution.")
        return
    for name in ("project.godot", PLAYER, ".godot/extension_list.cfg"):
        if not (args.client / name).is_file():
            parser.error(f"--client needs an imported project, missing {args.client / name}")
    require(len(os.sched_getaffinity(0)) == 1, "run on one CPU with taskset")
    require(digest(lib) == target, "player library changed")
    with gp.pair(args.client, snapshot_client=True) as (work, original, player):
        require(digest(original[0]) == ENGINE, "engine copy changed")
        (work / "test.gd").write_text(scene, encoding="utf-8")
        a = source(work / ORIGINAL, gp.FILES[ORIGINAL])
        b = source(player[-1] / PLAYER, target)
        result = validate(run(work, original, "original", a), run(work, player, "player", b),
                          previous=args.previous, normal_only=args.normal_only)
        if args.normal_only:
            print(result + ". 4 actions, 4 writes and return to menu. Other 11 actions not run.")
        else:
            print(result + ". 15 actions, 10 writes, 4 failed opens, 1 preview without a save.")


if __name__ == "__main__":
    main()
