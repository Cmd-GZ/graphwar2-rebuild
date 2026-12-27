#!/usr/bin/env python3
"""Check typed calls and selected control-flow paths of the supplied Mac item grids.

These are static witnesses. The walks follow branch edges without evaluating
conditions. One successful trip per loop identifies call order, not trip count.
"""
import argparse
from copy import copy
import re
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64

from itch_reference import require
from macos_grid_check import PREFIX, references
from macos_history import TARGET, load
from macos_symbols import Mach, images


def operation(name, regs, arm, data):
    # Retain both sides of each cast. Read the RTTI operation string at the
    # call site, since clone and upcast_ref both call the same check_rtti.
    if m := re.fullmatch(r"<RawGd<(\w+)>>::check_rtti", name):
        if m[1] == "RefCounted":
            return
        p, size = (regs.get(k) for k in (("x1", "w2") if arm else ("rsi", "edx")))
        require(p and size in (5, 10), f"{name} missing RTTI argument")
        tag = data[p:p + size]
        require(tag in (b"clone", b"upcast_ref"), f"{name} unexpected RTTI string {tag}")
        return m[1] + "." + tag.decode()
    if "::owned_cast::" in name:
        return name
    if name.startswith("<GraphwarNodes>::get_node_by_name"):
        p, n = (regs.get(k) for k in (("x2", "w3") if arm else ("rcx", "r8d")))
        require(p and n and n <= 20, f"node lookup arguments {p}, {n}")
        return name.split("::<")[-1][:-1] + "." + data[p:p + n].decode()
    if name.startswith("<GraphwarTextureLoader>::get_"):
        return name.split("::")[-1]
    if name == "<RawGd<Texture2D> as Clone>::clone":
        return "Texture2D.clone"
    if "::hash_one::<&str>" in name:
        return "hash"
    if name == "<Button>::set_button_icon::<Option<&Gd<Texture2D>>>":
        return "icon"
    method = name.split("::")[-1]
    if method in ("set_expand_icon", "set_mouse_filter", "set_force_pass_scroll_events", "set_visible"):
        require(regs.get("w1" if arm else "esi") == int(method != "set_visible"), name)
        return method
    if name.endswith("::construct_engine_object::<HBoxContainer>"):
        return "make_row"
    if name == "<HBoxContainer as GodotClass>::class_id":
        return "row_type"
    if name.endswith("::classdb_construct_object"):
        return "make_object"
    if name.endswith("::ensure_object_alive"):
        # This loop inlines both RTTI checks. Inspect the (operation, len)
        # pair in the third argument's stack object.
        if arm:
            p, n = regs.pop("paint")
        else:
            p, n = (regs.get(f"qword ptr [rbp - {k:#x}]") for k in (0x80, 0x78))
            if not p or n not in (5, 10):
                p, n = (regs.get(f"qword ptr [rbp - {k:#x}]") for k in (0xa8, 0xa0))
        require(p and n in (5, 10), "missing paint RTTI")
        return "alive." + data[p:p + n].decode()
    if name == "core::option::unwrap_failed":
        off = regs["x0" if arm else "rdi"]
        p, n, line, col = struct.unpack_from("<QQII", data, off)
        require(data[p:p + n] == b"src/graphwar_player_screen_control.rs", "unwrap file")
        return f"panic@{line}:{col}"
    if name == "__rustc::__rust_alloc":
        width, align = (regs.get(k) for k in (("w0", "w1") if arm else ("edi", "esi")))
        if width in (8, 56) and align == 8:
            return f"alloc{width}"
        return "alloc"
    if name == "<Gd<GraphwarButton>>::default_instance":
        return "button"
    if name.startswith("<PackedScene>::instantiate_as::<"):
        return name
    if name.startswith(("<GraphwarPlayerScreenControl>::", "<Control>::", "<Node>::",
                        "<CanvasItem>::", "<Button>::", "<BorrowState>::",
                        "<RawGd<GraphwarButton>>::", "<Object>::")):
        return method


def walk(code, events, wanted):
    """Return a route with exactly the selected calls, including back edges."""
    wanted = wanted.split()
    queue, seen = [(min(code), ())], set()
    best = 0
    while queue:
        pc, seq = queue.pop()
        i = len(seq)
        if (pc, i) in seen or pc not in code:
            continue
        seen.add((pc, i))
        size, op, arg = code[pc]
        if pc in events:
            if i == len(wanted) or events[pc] != wanted[i]:
                continue
            seq += (pc,)
            best = max(best, len(seq))
            if len(seq) == len(wanted):
                return seq
        if op in ("ret", "ud2", "brk", "br"):
            continue
        if op.startswith(("j", "b.", "tb", "cb")) or op == "b":
            queue.append((int(arg.split()[-1].lstrip("#"), 16), seq))
        if op not in ("jmp", "b"):
            queue.append((pc + size, seq))
    raise ValueError(f"no path to {wanted[best]} after {wanted[max(0, best-3):best]}")


def analyze(m, symbols, *, verbose=False):
    arm = m.arch == "arm64"
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    callbacks = {m.one(PREFIX + "load_" + group + "s::{closure#0}"): group
                 for group in ("skin", "face", "hat")}

    require(len(callbacks) == 3, "missing distinct closures")
    md.detail = True
    for pc, group in callbacks.items():
        handler = m.one(PREFIX + group + "_button_pressed")
        code = list(md.disasm(m.span(pc), pc))
        targets = [symbols.get(i.operands[0].imm) for i in code if i.mnemonic in ("b", "jmp")]
        addresses = list(references(code, arm)) + [i.operands[-1].imm for i in code if i.mnemonic == "adr"]
        require(handler in addresses and
                "<WeakCaller>::call::<GraphwarPlayerScreenControl, &str>" in targets,
                f"{group} callback target")

    def sites(method):
        """Decode local literal loads in instruction order on the pinned slices."""
        entry = m.one(PREFIX + method)
        code = {pc: (size, op, arg) for pc, size, op, arg in md.disasm_lite(m.span(entry), entry)}
        events, regs = {}, {}
        prev = ""
        for pc, (size, op, args) in code.items():
            a = args.split(", ")
            p = None
            if op == "lea" and (s := re.fullmatch(r"\[rip \+ (0x\w+)\]", a[1])):
                p = pc + size + int(s[1], 16)
                regs[a[0]] = p
            elif op == "adrp":
                regs[a[0]] = int(a[1][1:], 16)
            elif op == "add" and arm and regs.get(a[1]) and a[2].startswith("#"):
                p = regs[a[1]] + int(a[2][1:], 0)
                regs[a[0]] = p
            elif op == "xor" and a[0] == a[1]:
                regs[a[0]] = 0
            elif op == "mov":
                arg = a[1].lstrip("#")
                regs[a[0]] = int(arg, 0) if arg[0].isdigit() else regs.get(arg)
            elif op in ("call", "bl") and a[0].lstrip("#").startswith("0x"):
                dest = int(a[0].lstrip("#"), 16)
                event = operation(symbols.get(dest, ""), regs, arm, m.data)
                if event:
                    events[pc] = event
                for r in (("x0", "w0", "x1", "w1", "x2", "w2", "w3")
                          if arm else ("rsi", "rdi", "rcx", "edx", "r8d", "edi", "esi")):
                    regs.pop(r, None)
            elif op not in ("cmp", "test", "cmn", "str", "stp", "cbz", "cbnz", "tbz", "tbnz"):
                regs.pop(a[0], None)
            if op == "stp" and args.endswith("[x29, #-0xa8]"):
                regs["paint"] = (regs.get(a[0]), regs.get("w" + a[1][1:]))
            if method == "load_items":
                if ((op == "inc" and re.fullmatch(r"qword ptr \[r\w+ \+ 8\]", args)) or
                        (op == "str" and args.endswith(", #8]") and prev.startswith("adds ")
                         and prev.endswith(", #1"))):
                    events[pc] = "weak+"
                if ((op == "str" and re.fullmatch(r"x\d+, \[x\d+, #0x48\]", args))
                        or (op == "mov" and re.fullmatch(r"qword ptr \[r(?!bp|sp)\w+ \+ 0x48\], r\w+", args))):
                    events[pc] = "len_write"
            prev = op + " " + args
            if method == "load_items" and p and 0 < p <= len(m.data) - 40:
                n, align, shim, handler = struct.unpack_from("<4Q", m.data, p + 8)
                if handler in callbacks:
                    group = callbacks[handler]
                    require(n == align == 8 and f"load_{group}s::" in symbols[shim], "callback vtable")
                    events[pc] = group + ".vtable"
        if verbose:
            print(method, " ".join(f"{pc:x}/{tag}" for pc, tag in events.items()))
        return code, events

    walk(*sites("new"), "alloc56 unlock")
    walk(*sites("unlock"), "Node.clone Control.SkinBlock Control.upcast_ref set_visible "
         "Node.clone Control.PendingBlock Control.upcast_ref set_visible")
    load_sites = sites("load_items")
    config = "".join(f"GraphwarButton.upcast_ref {op} " for op in
                     ("icon", "set_expand_icon", "set_mouse_filter", "set_force_pass_scroll_events"))
    config += "bind_mut decrement_mut weak+ bind_mut alloc8 "

    def vbox(part):
        return f"Node.clone VBoxContainer.{part.capitalize()}sVbox "

    scene = ("PackedScene.upcast_ref <PackedScene>::instantiate_as::<Control> "
             "Control.clone <Gd<Control>>::owned_cast::<Node> GraphwarButton.Button ")

    def texture(part):
        return f"get_{part}_texture " if arm else "hash Texture2D.clone "

    load_path, failed = "", []
    for group in callbacks.values():
        skin = group == "skin"
        load_path += vbox(group) + ("button " if skin else "")
        location = {"skin": "139:74", "face": "159:74", "hat": "186:73"}[group]
        panic = "panic@" + location
        failed.append(walk(*load_sites, load_path + (texture(group) if arm else "hash ") + panic)[-1])
        if not arm:
            # LLVM hoists the empty map check. The skin branch still allocates
            # a button in the cold block before the same unwrap failure.
            require(walk(*load_sites, load_path + panic)[-1] == failed[-1], "empty map path")
        load_path += texture(group)
        load_path += ("" if skin else scene) + config + group + ".vtable len_write decrement_mut VBoxContainer.clone "
        if skin:
            load_path += "<Gd<GraphwarButton>>::owned_cast::<Control> "
        load_path += "insert_button_in_vbox "
    ok = walk(*load_sites, load_path + "alloc update_buttons_background")
    insert = sites("insert_button_in_vbox")
    start = "VBoxContainer.upcast_ref get_children_full "
    entry = "Control.clone <Gd<Control>>::owned_cast::<Node> add_child_full "
    existing = walk(*insert, start + "Node.upcast_ref get_children_full Node.upcast_ref " + entry)
    make = "make_row HBoxContainer.upcast_ref "
    if "make_object" in insert[1].values():
        make = "row_type make_object HBoxContainer.upcast_ref notify HBoxContainer.upcast_ref "
    fresh = walk(*insert, start + make + entry + "VBoxContainer.upcast_ref HBoxContainer.clone "
                 "<Gd<HBoxContainer>>::owned_cast::<Node> add_child_full")
    refresh = "".join(vbox(group) + "Texture2D.clone update_buttons_background_in_vbox " for group in ("face", "hat"))
    walk(*sites("update_buttons_background"), texture("skin") + refresh)
    paint = sites("update_buttons_background_in_vbox")
    draw = walk(*paint, start + "Node.upcast_ref get_children_full alive.clone "
                "GraphwarButton.SkinBackgroundButton alive.upcast_ref icon")
    casts = [pc for pc in ok if "::owned_cast::" in load_sites[1][pc]]
    require(len(casts) == sum("::owned_cast::" in event for event in load_sites[1].values()) == 3, "load casts")
    require(not any("::owned_cast::" in tag for tag in paint[1].values()), "unexpected paint cast")

    def clone_site(route, obj):
        (pc,) = (pc for pc in route if insert[1][pc] == obj + ".clone")
        return pc

    return (failed, casts, clone_site(existing, "Control"), clone_site(fresh, "Control"),
            clone_site(fresh, "HBoxContainer"), draw[-1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    versions = load()[0] if args.history else {TARGET: images()}
    for version, slices in versions.items():
        for arch, image in slices.items():
            mach = Mach(arch, image.data, extra_crates=(b"_R",))
            symbols = {a: re.sub(r"(?:\w+::)+([A-Z])", r"\1", s)
                       for s, locs in mach.names.items() for a in locs}
            fail, casts, existing, fresh, row, draw = analyze(mach, symbols, verbose=args.verbose)
            print(f"{version} {arch} texture failures {list(map(hex, fail))}, load casts {list(map(hex, casts))}, "
                  f"existing/new Control clones {existing:#x}/{fresh:#x}, HBox clone {row:#x}, "
                  f"refresh icon {draw:#x}", flush=True)
            if args.negative:
                for pc in (casts[0], existing, fresh, row, draw):
                    mutant = copy(mach)
                    if arch == "x86_64":
                        require(mach.data[pc] == 0xe8, "expected call")
                        replacement = b"\x90" * 5
                    else:
                        require(mach.data[pc + 3] >> 2 == 0x25, "expected bl")
                        replacement = bytes.fromhex("1f2003d5")
                    mutant.data = mach.data[:pc] + replacement + mach.data[pc + len(replacement):]
                    try:
                        analyze(mutant, symbols)
                    except ValueError as error:
                        require(str(error).startswith("no path to"), str(error))
                    else:
                        raise ValueError(f"removed call at {pc:#x} accepted")
                print("  refused all five synthetic call removals")


if __name__ == "__main__":
    main()
