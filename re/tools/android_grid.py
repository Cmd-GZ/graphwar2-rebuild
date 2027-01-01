#!/usr/bin/env python3
"""Run the ARM64 player-grid startup path with synthetic Godot handles.

Enter at the profile clone inside INode::ready. Execute button setup, weak
registration and saved-skin selection. Observe insertion and paint at entry.
Stop on the first missing lookup before unwinding. No device or PCK is used.
"""

import argparse
from collections import Counter, deque
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import subprocess

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from unicorn import UC_HOOK_CODE, arm64_const as arm
from crossarch_emu import A64, STACK, STACK_SZ, TRAP, elf_dynsyms
from gdext_layout import cast_location, player_layout
from player_grid_methods import LLVM, OWNER, matches

ROOT = Path(__file__).resolve().parents[2]
REF = ROOT / ".reference/steam/android-2.0.60/libgraphwarrust.so"
ORIGINAL = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
PREVIOUS = "7e14179952811c240a50d29bf247b61d4715e3dd3c5fcda22e973634452d7c5e"
MASK = 2**64 - 1
BOXES = ("SkinsVbox", "FacesVbox", "HatsVbox")
SCENE = "res://shop_button_entry.tscn"
(ITEMS,) = (
    r["items"]
    for r in map(
        json.loads, (ROOT / "re/fixtures/player_grid_truth.jsonl").read_text().splitlines()
    )
    if r["case"] == "load" and r["saved"] == "yellow" and r["missing"] is None
)
ORDER = [(i, name) for i, items in enumerate(ITEMS) for name in items]
CASES = {
    # completed entries, original unwrap line and column
    None: (57, None),
    "SkinsVbox": (0, (135, 103)),
    "skin": (0, (139, 74)),
    "pink": (1, (139, 74)),
    "FacesVbox": (15, (156, 103)),
    "face": (15, (159, 74)),
    "child1": (15, (165, 64)),
    "HatsVbox": (30, (183, 102)),
    "hat": (30, (186, 73)),
    "child2": (30, (192, 64)),
    "saved": (57, None),
    "update:FacesVbox": (57, (230, 113)),
    "update:HatsVbox": (57, (233, 111)),
}


def eq(a, b):
    if a != b:
        raise AssertionError((a, b))


def pack(*v):
    return struct.pack(f"<{len(v)}Q", *v)


def gd(n):
    return (n, n + 1000)


def symbols(vm):
    nm = subprocess.check_output(["nm", "-nSC", "--defined-only", vm.so], text=True)
    if Path(vm.so).read_bytes() != vm.data:
        raise ValueError("library changed during inspection")
    return [
        (int(t[0], 16), int(t[1], 16), t[3])
        for s in nm.splitlines()
        if len(t := s.split(maxsplit=3)) == 4 and t[2] in "tdTD" and int(t[1], 16)
    ]


def reference_sites(vm, text):
    names = {a: n for a, _, n in text}

    def branch(pc, addr):
        eq(vm.rd(pc, 4), struct.pack("<I", 0x94000000 | (((addr - pc) // 4) & 0x3FFFFFF)))

    # ARM64 release Rust symbols omit the specialization. Confirm its class ID target.
    for call, cast, at, dst, name in (
        (0x44E238, 0x47C21C, 0x47C260, 0x7D3554, "Control"),
        (0x44E448, 0x47D134, 0x47D174, 0x7C8BBC, "Node"),
        (0x44E8AC, 0x47D134, 0x47D174, 0x7C8BBC, "Node"),
    ):
        branch(call, cast)
        branch(at, dst)
        eq(names[cast].endswith("::owned_cast"), True)
        eq(
            names[dst].endswith("::" + name + " as godot_core::obj::traits::GodotClass>::class_id"),
            True,
        )
    branch(0x44E020, 0x47F03C)
    branch(0x47F19C, 0x38AD34)
    eq(names[0x47F03C].endswith("::Gd<T>::default_instance"), True)
    eq(names[0x38AD34].endswith("::callbacks::create"), True)
    branch(0x3835F0, 0x7D8BDC)
    eq("::RefCounted as " in names[0x7D8BDC], True)
    eq("::GraphwarButton as " in names[0x8B40A8], True)
    # Both the constructor and the RTTI check use GraphwarButton's class ID.
    for pc, reg in ((0x47F054, "x9"), (0x382440, "x8")):
        eq(
            list(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(vm.rd(pc, 8), pc)),
            [(pc, 4, "adrp", f"{reg}, #0x8b4000"), (pc + 4, 4, "add", f"{reg}, {reg}, #0xa8")],
        )
    vm.start, vm.end, vm.load, vm.update = 0x39B42C, 0x39B4FC, 0x44DED0, 0x44FE3C
    vm.cfg = 0x16A8
    vm.ranges = [
        (vm.start, vm.end),
        (vm.load, 0x44F5C8),
        (vm.update, 0x450020),
        (0x3980A4, 0x398178),
    ]
    vm.rtti = {
        0x382E58: "Node",
        0x38242C: "GraphwarButton",
        0x3841E8: "VBoxContainer",
        0x382B00: "PackedScene",
        0x383138: "Control",
        0x3833C8: "Texture2D",
    }
    vm.ops = {
        0x4D9400: "shim",
        0x4D93F0: "alloc",
        0x4D93F4: "free",
        0x3A2014: "vbox",
        0x47F03C: "default",
        0x40C1CC: "skin",
        0x40C0A4: "face",
        0x40BF7C: "hat",
        0x4395F4: "scene",
        0x387D98: "instantiate",
        0x47D134: "control_node",
        0x3A2638: "child",
        0x47C21C: "button_entry_cast",
        0x420688: "icon",
        0x7D9A68: "expand",
        0x7D6DB8: "filter",
        0x7D7734: "scroll",
        0x385E40: "bind",
        0x7BFAD8: "string",
        0x7EA0F8: "release",
        0x44FA48: "insert",
        0x7D3AA4: "unref",
        0x450020: "paint",
        0x836D74: "unwrap",
        0x3835D8: "ref_check",
        0x7D3F5C: "reference",
        0x844CF0: "memcpy",
    }
    return vm.rq(0x8AED10), 0x14F0


def inline_release_end(code, update, free, loader, owner, owner_reg=None, root=None):
    """Stop after both borrows are released, before ready consumes its flag."""

    def spill(pc, reg):
        op, args = code[pc]
        eq(op, "ldr")
        hit = re.fullmatch(rf"{reg}, \[sp, #(0x[0-9a-f]+)\]", args)
        if not hit:
            raise ValueError((hex(pc), args))
        return int(hit[1], 16)

    pc = update + 4
    stack_address = code[pc] == ("add", "x20, sp, #0x1a0")
    if owner_reg == 27:
        # ready restores the root into x23 and preloads the flag before the drop.
        eq(code[pc][0], "ldp")
        eq(re.fullmatch(r"x24, x20, \[sp, #0x[0-9a-f]+\]", code[pc][1]) is not None, True)
        eq(code[pc + 4][0], "adrp")
        eq(re.fullmatch(r"x26, #0x[0-9a-f]+", code[pc + 4][1]) is not None, True)
        eq(spill(pc + 8, "x23"), root)
        flag = spill(pc + 12, "w25")
        eq(code[pc + 16][0], "ldr")
        eq(re.fullmatch(r"x26, \[x26, #0x[0-9a-f]+\]", code[pc + 16][1]) is not None, True)
        pc += 20
    elif owner_reg == 22:
        # This loop restores self here and reloads the owner during the loader drop.
        eq(code[pc][0], "adrp")
        eq(re.fullmatch(r"x24, #0x[0-9a-f]+", code[pc][1]) is not None, True)
        eq(spill(pc + 4, "x23"), root)
        eq(code[pc + 8], ("add", "x20, sp, #0x1a0"))
        eq(code[pc + 12][0], "ldr")
        eq(re.fullmatch(r"x24, \[x24, #0x[0-9a-f]+\]", code[pc + 12][1]) is not None, True)
        pc += 16
    elif owner_reg is not None:
        eq(owner_reg, 23)
        spill(pc, "x21")
        eq(code[pc + 4][0], "add")
        eq(re.fullmatch(r"x20, sp, #0x[0-9a-f]+", code[pc + 4][1]) is not None, True)
        pc += 8
    elif stack_address:
        # ready prepares a stack address before freeing the name copy.
        eq(code[pc + 4], ("ldr", "x1, [sp, #0x200]"))
        pc += 4
    elif code[pc][0] == "adrp":
        # Some layouts schedule a page lookup and stack address before the drop.
        for off, op, operands in (
            (0, "adrp", r"x23, #0x[0-9a-f]+"),
            (4, "add", r"x20, sp, #0x[0-9a-f]+"),
            (8, "ldr", r"x23, \[x23, #0x[0-9a-f]+\]"),
        ):
            insn, args = code[pc + off]
            eq(insn, op)
            eq(re.fullmatch(operands, args) is not None, True)
        pc += 12
    size = spill(pc, "x1")
    eq(code[pc + 4], ("cbz", f"x1, #{pc + 20:#x}"))
    eq(code[pc + 8], ("mov", "x0, x19"))
    eq(code[pc + 12], ("mov", "w2, #1"))
    eq(code[pc + 16], ("bl", f"#{free:#x}"))
    pc += 20
    if owner_reg == 22:
        eq(code[pc], ("ldr", "x8, [x25, #0x10]"))
        eq(spill(pc + 4, "x9"), owner)
        eq(code[pc + 8], ("sub", "x8, x8, #1"))
        eq(code[pc + 12], ("str", "x8, [x25, #0x10]"))
        eq(code[pc + 16], ("ldr", "x8, [x9, #0x10]"))
        eq(code[pc + 20], ("add", "x8, x8, #1"))
        eq(code[pc + 24], ("str", "x8, [x9, #0x10]"))
        pc += 28
        flag = spill(pc, "w8")
        eq(len({size, loader, owner, flag, root}), 5)
        eq(code[pc + 4], ("tbz", f"w8, #0, #{pc + 20:#x}"))
        return pc
    for slot, op, base in ((loader, "sub", "x22"), (owner, "add", f"x{owner_reg}")):
        if owner_reg is None:
            eq(spill(pc, "x9"), slot)
            pc += 4
            base = "x9"
        eq(code[pc], ("ldr", f"x8, [{base}, #0x10]"))
        eq(code[pc + 4], (op, "x8, x8, #1"))
        eq(code[pc + 8], ("str", f"x8, [{base}, #0x10]"))
        pc += 12
    if owner_reg == 27:
        eq(len({size, loader, owner, flag, root}), 5)
        eq(code[pc], ("tbz", f"w25, #0, #{pc + 16:#x}"))
        return pc
    flag = spill(pc, "w8")
    eq(len({size, loader, owner, flag}), 4)
    if stack_address:
        eq(code[pc + 4], ("tbz", f"w8, #0, #{pc + 20:#x}"))
    return pc


def inline_load_sites(vm, code, ready, sizes, one):
    """Reconnect the 477501f inlined load_items fragment to ready."""

    # The length of ready and the stack offsets change with unrelated code.
    def site(op, args):
        (pc,) = [p for p, insn in code.items() if insn == (op, args)]
        return pc

    update = site("bl", f"#{vm.update:#x}")
    # A cold cleanup also stores x22 or x27 into the root, after update.
    stores = {
        "x10, [x9, #0x1e0]": None,
        "x22, [x23, #0x1e0]": 22,
        "x23, [x9, #0x1e0]": 23,
        "x27, [x28, #0x1e0]": 27,
    }
    (store,) = [
        pc for pc, (op, args) in code.items()
        if op == "str" and args in stores and (pc < update or stores[args] not in (22, 27))
    ]
    vm.owner_reg = stores[code[store][1]]
    pinned = vm.owner_reg == 27
    reload_owner = vm.owner_reg == 22
    vm.loader_reg = 25 if reload_owner else 22
    alloc = store - {None: 0x68, 23: 0x64, 22: 0x5C, 27: 0x5C}[vm.owner_reg]
    vm.load = alloc + (0x9C if pinned or reload_owner else 0xA4)
    eq(code[alloc], ("bl", f"#{one('__rustc::__rust_alloc'):#x}"))
    eq(code[alloc - 4], ("mov", "w1, #8"))
    eq(code[alloc - 8], ("mov", "w0, #0x38"))

    def spill(pc, op, reg):
        insn, args = code[pc]
        eq(insn, op)
        m = re.fullmatch(rf"x{reg}, \[sp, #(0x[0-9a-f]+)\]", args)
        if not m:
            raise ValueError((hex(pc), args))
        return int(m[1], 16)

    if pinned:
        # x28 carries ready's original self until the first VBox lookup.
        vm.start = site("ldr", "x8, [x28, #0x1a8]") - 8
        eq(code[ready + 0x28], ("mov", "x28, x0"))
        check_preserved(vm, ready + 0x2C, vm.load + 0x48, 28)
        eq(code[vm.start], ("mov", "x19, x23"))
        eq(code[vm.start + 4], ("mov", "x20, x24"))
        vm.root_slot = spill(vm.load + 0x48, "str", 28)
        vm.setup_regs = (28, 24, 23)
    elif reload_owner:
        # Self is spilled before x24 is reused. x23 carries it into this fragment.
        vm.start = site("ldr", "x8, [x23, #0x1a8]")
        eq(code[ready + 0x28], ("mov", "x24, x0"))
        vm.root_slot = spill(update + 8, "ldr", 23)
        save = site("str", f"x24, [sp, #{vm.root_slot:#x}]")
        (restore,) = [
            p for p, op in code.items()
            if save < p < vm.start and op == ("ldr", f"x23, [sp, #{vm.root_slot:#x}]")
        ]
        check_preserved(vm, ready + 0x2C, save, 24)
        check_preserved(vm, restore + 4, store + 16, 23)
        eq(code[vm.start - 4], ("ldp", "x19, x20, [sp, #0x78]"))
        (cleanup,) = [p for p, op in code.items() if p > update and op == code[store]]
        eq(code[cleanup + 4], ("bl", f"#{one('_Unwind_Resume'):#x}"))
    else:
        vm.start = site("ldr", "x8, [x22, #0x1a8]") - 4
        vm.root_slot = spill(vm.start, "ldr", 22)
    vm.rc_slot = spill(alloc + 0x18, "str", 8)
    if vm.owner_reg is not None:
        owner = vm.owner_reg
        vm.node_reg = 23 if pinned else 24
        root = {22: 23, 23: 9, 27: 28}[owner]
        loader = vm.loader_reg
        eq(code[alloc + 0x0C], ("mov", f"x{owner}, x0"))
        eq(code[alloc + 0x10], ("mov", f"x{vm.node_reg}, x0"))
        eq(code[alloc + 0x2C], ("str", f"x20, [x{vm.node_reg}, #0x28]!"))
        eq(code[store - (8 if root == 9 else 4)], ("ldr", f"x8, [x{owner}, #0x10]"))
        if root == 9:
            eq(spill(store - 4, "ldr", 9), vm.root_slot)
        eq(code[store + 12], ("ldr", f"x{loader}, [x{root}, #0x1a0]"))
        eq(code[store + 20], ("str", f"x8, [x{owner}, #0x10]"))
        eq(code[store + 24], ("ldr", f"x8, [x{loader}, #0x10]"))
        vm.owner_spill = spill(vm.load - 24, "str", owner)
        eq(code[vm.load - 20], ("str", f"x8, [x{loader}, #0x10]"))
        eq(code[vm.load - 16], ("add", f"x8, x{loader}, #0x18"))
        eq(code[vm.load - 12], ("ldr", f"x19, [x{vm.node_reg}]"))
        vm.loader_slot = spill(vm.load - 8, "str", 8)
        vm.loader_spill = spill(vm.load - 4, "str", loader)
        eq(len({vm.root_slot, vm.rc_slot, vm.owner_spill, vm.loader_slot, vm.loader_spill}), 5)
        if reload_owner:
            # The clone keeps x25. Only the inner Rc pointer reaches update in x0.
            eq(spill(update - 0x28, "ldr", loader), vm.loader_spill)
            check_preserved(vm, update - 0x24, update, loader)
            eq(spill(update - 12, "ldr", 0), vm.rc_slot)
            eq(code[update - 8], ("add", f"x1, sp, #{vm.loader_slot:#x}"))
            eq(code[update - 4], ("mov", "x2, x19"))
        else:
            # All three registers are reused in the item loops and reloaded before update.
            for off, reg, slot in (
                (0xA0 if pinned else 0x90, 22, vm.loader_spill),
                (0x50, 20, vm.rc_slot),
                (0x48, owner, vm.owner_spill),
            ):
                eq(spill(update - off, "ldr", reg), slot)
                check_preserved(vm, update - off + 4, update, reg)
            eq(code[update - 12], ("add", f"x1, sp, #{vm.loader_slot:#x}"))
            eq(code[update - 8], ("mov", "x0, x20"))
        vm.end = inline_release_end(
            code, update, one("__rustc::__rust_dealloc"),
            vm.loader_spill, vm.owner_spill, owner, vm.root_slot,
        )
        if reload_owner:
            eq(code[vm.start - 0x30], code[vm.end])
            eq(code[vm.start - 0x28], ("tbz", f"w8, #0, #{vm.start - 0x18:#x}"))
        elif not pinned:
            eq(code[vm.end + 4], ("tbz", f"w8, #0, #{vm.end + 20:#x}"))
    else:
        vm.loader_slot = spill(vm.load - 4, "str", 8)
        eq(spill(store - 8, "ldr", 9), vm.root_slot)
        eq(spill(update - 12, "ldr", 0), vm.rc_slot)
        eq(code[update - 8], ("add", f"x1, sp, #{vm.loader_slot:#x}"))
        vm.end = inline_release_end(
            code, update, one("__rustc::__rust_dealloc"),
            spill(vm.load - 0x14, "str", 11), spill(alloc + 0x34, "str", 0),
        )
    eq(ready < vm.start < store < vm.load < update < vm.end <= ready + sizes[ready], True)

    # Three VBox exits share one unwrap. Five other missing values have
    # individual exits. Only admit the cold code reached by these branches.
    failed = ("bl", f"#{one('core::option::unwrap_failed'):#x}")
    exits = {}
    for p in range(vm.load, update, 4):
        op, operand = code[p]
        if op == "cbz":
            reg, dst = operand.split(", #")
            exits.setdefault(int(dst, 16), []).append(reg)
    (box, face, hat) = [p for p, regs in exits.items() if regs == ["x19", "x20", "x8"]]
    eq((face, hat), (box + 12, box + 24))
    eq(code[vm.load], ("cbz", f"x19, #{box:#x}"))
    for target in (box + 8, face + 8):
        eq(code[target], ("b", f"#{hat + 8:#x}"))
    if vm.owner_reg is not None:
        # VBox failure restores both pointers. The x25 layout restores the
        # loader only for the first missing child. Textures have direct exits.
        eq(spill(hat + 8, "ldr", vm.owner_reg), vm.owner_spill)
        eq(spill(hat + 12, "ldr", vm.loader_reg), vm.loader_spill)
        eq(code[hat + 16], failed)
        vm.box_failure = hat + 16
        vm.child_failures = set()
        vm.ranges = [(vm.start, vm.end), (box, hat + 20)]
        cold = [p for p in exits if code.get(p + 8) == failed or code.get(p + 12) == failed]
        eq([exits[p] for p in cold], [["x8"]] * 5)
        for i, p in enumerate(cold):
            if i == 2 or (i == 4 and not reload_owner):
                eq(spill(p + 8, "ldr", vm.loader_reg), vm.loader_spill)
                eq(code[p + 12], failed)
                vm.child_failures.add(p + 12)
                vm.ranges.append((p, p + 16))
            else:
                eq(code[p + 8], failed)
                vm.ranges.append((p, p + 12))
        return
    eq(code[hat + 8], failed)
    vm.ranges = [(vm.start, vm.end), (box, hat + 12)]
    cold = [p for p in exits if p != hat and code.get(p + 8) == failed]
    eq([exits[p] for p in cold], [["x0", "x8"], ["x0", "x8"], ["x8"], ["x0", "x8"], ["x8"]])
    vm.ranges.extend((p, p + 12) for p in cold)


def host_control_site(code, start, rtti):
    # Rust 1.96 also preserves the local button address in x19 before the cast.
    if code[0x18] != ("sub", "x19, x29, #0x70"):
        return start + 0x40
    eq(code[0x10], ("ldr", "q0, [x0]"))
    eq(code[0x14], ("ldr", "x8, [x0, #0x10]"))
    eq(code[0x1C], ("stur", "q0, [x29, #-0x70]"))
    eq(code[0x20], ("ldur", "x9, [x29, #-0x70]"))
    eq(code[0x24], ("stur", "x8, [x29, #-0x60]"))
    eq(code[0x28], ("cbz", f"x9, #{start + 0x78:#x}"))
    eq(code[0x2C], ("ldur", "x8, [x29, #-0x68]"))
    eq(code[0x30], ("cbz", f"x8, #{start + 0x78:#x}"))
    eq(code[0x3C], ("mov", "w2, #4"))
    eq(code[0x40][0], "bl")
    eq(code[0x40][1] in {f"#{pc:#x}" for pc in rtti}, True)
    eq(code[0x48], ("mov", "w1, w0"))
    eq(code[0x4C], ("sub", "x0, x29, #0x70"))
    eq(code[0x54], ("mov", "w8, w0"))
    eq(code[0x58], ("ldp", "x0, x1, [x29, #-0x70]"))
    eq(code[0x5C], ("tbz", f"w8, #0, #{start + 0x80:#x}"))
    return start + 0x44


def direct_control_site(code, start, rtti):
    """The direct Gd cast may preserve the output slot instead of the button."""
    if code[0x48][0] == "bl":
        return start + 0x48
    eq(code[0x10], ("ldr", "q0, [x0]"))
    eq(code[0x14], ("mov", "x19, x8"))
    eq(code[0x18], ("ldr", "x8, [x0, #0x10]"))
    eq(code[0x1C], ("str", "q0, [sp, #0x60]"))
    eq(code[0x20], ("ldr", "x9, [sp, #0x60]"))
    eq(code[0x24], ("str", "x8, [sp, #0x70]"))
    eq(code[0x28], ("cbz", f"x9, #{start + 0xB0:#x}"))
    eq(code[0x2C], ("ldr", "x8, [sp, #0x68]"))
    eq(code[0x30], ("cbz", f"x8, #{start + 0xB0:#x}"))
    eq(code[0x3C], ("mov", "w2, #4"))
    eq(code[0x40] in {("bl", f"#{pc:#x}") for pc in rtti}, True)
    eq(code[0x48], ("mov", "w1, w0"))
    eq(code[0x4C], ("add", "x0, sp, #0x60"))
    eq(code[0x54], ("ldp", "x9, x8, [sp, #0x60]"))
    eq(code[0x58], ("tbz", f"w0, #0, #{start + 0x7C:#x}"))
    return start + 0x44


def lazy_button_sites(vm, code, sizes, one, text, paint):
    """Follow each 477501f call through its host wrapper or directly into Gd."""
    if vm.inline_load:
        code = {pc: code[pc] for pc in range(vm.start, vm.end, 4)}
    else:
        code = {
            pc: (op, args)
            for pc, _, op, args in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(
                vm.rd(vm.load, sizes[vm.load]), vm.load
            )
        }

    def call(target, instructions=code):
        (pc,) = [pc for pc, insn in instructions.items() if insn == ("bl", f"#{target:#x}")]
        return pc

    clone = one("::RawGd<", "::Texture2D> as core::clone::Clone>::clone")
    vm.ranges.append((clone, clone + sizes[clone]))

    def branch(pc, target):
        eq(vm.rd(pc, 4), struct.pack("<I", 0x94000000 | (((target - pc) // 4) & 0x3FFFFFF)))

    def class_id(cls):
        (target,) = [
            pc
            for pc, _, name in text
            if name.endswith(f"::{cls} as godot_core::obj::traits::GodotClass>::class_id")
        ]
        return target

    # The host shims and load_items can be inlined independently. A shim
    # and the underlying Gd method have different argument or return ABIs.
    calls = {int(args[1:], 0) for op, args in code.values() if op == "bl"}

    def operation(wrapper, *direct):
        (hit,) = [
            (pc, name.endswith(wrapper))
            for pc, _, name in text
            if pc in calls and (name.endswith(wrapper) or all(t in name for t in direct))
        ]
        return hit

    new, vm.new_host = operation(
        "::PlayerScreenHost>::new_button", "::GraphwarButton>>::default_instance"
    )
    cast, vm.cast_host = operation(
        "::PlayerScreenHost>::button_entry", "::GraphwarButton>>::owned_cast::<", "::Control>"
    )
    constructors = [p for p, insn in code.items() if insn == ("bl", f"#{new:#x}")]
    if len(constructors) == 2:
        # The optional loader is tested outside the loop. Its absent arm
        # still constructs the button before the shared texture unwrap.
        eq((vm.inline_load, vm.new_host), (False, True))
        skin = call(one("::GraphwarTextureLoader>::get_skin_texture"))
        normal = skin - 20
        eq(code[normal + 8], ("sub", "x8, x29, #0x70"))
        eq(code[skin + 4], ("ldur", "x8, [x29, #-0x70]"))
        missing = code[skin + 8]
        eq(missing[0], "cbz")
        fail = int(missing[1].split("#")[-1], 16)
        eq(missing[1], f"x8, #{fail:#x}")
        cold = fail - 4
        eq(set(constructors), {normal, cold})
        (guard,) = [p for p, insn in code.items() if insn == ("cbz", f"x8, #{cold - 4:#x}")]
        # The host register before the loader guard does not determine
        # which register walks the names in the nonempty branch.
        vm.skin_cursor = 27
        vm.host_spilled = code[vm.load + 0x2C] == ("str", "x1, [sp, #0x10]")
        if vm.host_spilled:
            eq(code[guard - 20], ("ldr", "x8, [sp, #0x10]"))
            eq(code[guard - 16], ("ldp", "x9, x10, [x29, #-0x68]"))
            eq(code[guard - 12], ("ldr", "x8, [x8]"))
            eq(code[guard - 8], ("stp", "x9, x10, [sp, #0xa0]"))
            eq(code[guard - 4], ("str", "x8, [sp, #0x70]"))
            vm.button_loader_slot = 0x70
        elif code[vm.load + 0x38] == ("mov", "x19, x1") or code[vm.load + 0x3C] == ("mov", "x19, x1"):
            early = code[vm.load + 0x38] == ("mov", "x19, x1")
            check_preserved(vm, vm.load + (0x3C if early else 0x40), guard, 19)
            eq(code[guard - 16], ("ldp", "x9, x10, [x29, #-0x68]"))
            eq(code[guard - 12], ("ldr", "x8, [x19]"))
            eq(code[guard - 4], ("stp", "x9, x10, [sp, #0xa0]"))
            vm.host_read = guard - 12
            if early:
                eq(code[guard - 8], ("str", "x8, [sp, #0x78]"))
                eq(code[normal - 36], ("mov", "w19, #0xf0"))
                eq(code[normal - 20], ("subs", "x19, x19, #0x10"))
                eq(code[normal - 16], ("add", "x27, x27, #0x10"))
                eq(code[normal - 8], ("ldp", "x22, x23, [x27, #-8]"))
                vm.button_loader_slot = 0x78
            else:
                eq(code[guard - 8], ("str", "x8, [sp, #0x70]"))
                eq(code[normal - 8], ("ldp", "x24, x25, [x19, #-8]"))
                vm.button_loader_slot = 0x70
                vm.skin_cursor = 19
        else:
            eq(code[vm.load + 0x3C], ("mov", "x20, x1"))
            check_preserved(vm, vm.load + 0x40, guard, 20)
            eq(code[guard - 12], ("ldr", "x8, [x20]"))
            eq(code[guard - 8], ("str", "x8, [sp, #0x78]"))
            eq(code[guard + 0x30], ("str", "x20, [sp, #0x10]"))
            vm.button_loader_slot = 0x78
        name_reg = 24 if vm.skin_cursor == 19 else 22
        eq(code[normal + 12], ("mov", f"x1, x{name_reg}"))
        eq(code[normal + 16], ("mov", f"x2, x{name_reg + 1}"))
        eq(code[normal + 4], ("ldr", f"x0, [sp, #{vm.button_loader_slot:#x}]"))
        eq(vm.load < guard < normal < skin < call(cast) < call(vm.update) < cold, True)
        for p in constructors:
            eq(code[p - 4], ("add", "x8, sp, #0xb0"))
        eq(code[fail + 8], ("bl", f"#{one('core::option::unwrap_failed'):#x}"))
        vm.split_buttons = normal, cold, fail + 8
    else:
        eq(vm.load < call(new) < call(cast) < call(vm.update), True)
    # Loading the global lock argument can add two instructions even with
    # an out-of-line host. Both editor guards must reach the same create call.
    create = one("::callbacks::create::<", "::GraphwarButton>")
    ctor = {
        p: (op, args)
        for p, _, op, args in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(
            vm.rd(new, sizes[new]), new
        )
    }
    eq(len(ctor) * 4, sizes[new])
    editor = call(one("godot_ffi::is_editor_or_unknown"), ctor)
    tool = call(one("godot_core::registry::class::is_class_tool"), ctor)
    site = call(create, ctor)
    eq(editor < tool < site - 8, True)
    eq(ctor[editor + 12], ("b.eq", f"#{site - 8:#x}"))
    eq(ctor[tool + 8], ("b.ne", f"#{site - 8:#x}"))
    eq(ctor[site - 8], ("mov", "x0, xzr"))
    eq(ctor[site - 4], ("mov", "w1, #1"))
    branch(site, create)
    (fail,) = [p - 4 for p, insn in ctor.items() if insn == ("sturb", "wzr, [x29, #-0x6e]")]
    eq(ctor[site + 4], ("cbz", f"x0, #{fail:#x}"))
    eq(ctor[site + 8], ("mov", "x20, x0"))
    eq(ctor[fail], ("mov", "w8, #0xa"))
    body = {
        pc - cast: (op, args)
        for pc, _, op, args in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(
            vm.rd(cast, min(sizes[cast], 0x60)), cast
        )
    }
    checks = {p for p, _, name in text if name.endswith("::GraphwarButton>>::check_rtti")}
    control = (host_control_site if vm.cast_host else direct_control_site)(body, cast, checks)
    branch(control, class_id("Control"))
    branch(control + 12, one("::GraphwarButton>>::is_dynamic_class"))
    branch(one("::Control>>::owned_cast::<", "::Node>") + 0x40, class_id("Node"))
    # Other codegen units also define check_rtti. Select the one this loop calls.
    (ref,) = [
        addr
        for addr, _, name in text
        if name.endswith("::RefCounted>>::check_rtti") and ("bl", f"#{addr:#x}") in code.values()
    ]
    branch(ref + 0x18, class_id("RefCounted"))
    update = {
        p: (op, args)
        for p, _, op, args in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(
            vm.rd(vm.update, sizes[vm.update]), vm.update
        )
    }
    first, second = [p for p, insn in update.items() if insn == ("bl", f"#{paint:#x}")]
    # The host argument may be removed here independently of insert.
    vm.paint_direct = update[first - 16] == ("mov", "x2, x0")
    if vm.paint_direct:
        for pc, reg in ((first, 24), (second, 21)):
            eq(update[pc - 20], ("bl", f"#{clone:#x}"))
            eq(update[pc - 16], ("mov", "x2, x0"))
            eq(update[pc - 12], ("mov", "x3, x1"))
            eq(update[pc - 8], ("mov", f"x0, x{reg}"))
            eq(update[pc - 4], ("mov", f"x1, x{reg + 1}"))
    return new, cast, ref


def check_preserved(vm, start, end, reg):
    """A clipped entry can reuse a callee-saved input only if its producer still reaches it."""
    eq(19 <= reg <= 28, True)
    cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    cs.detail = True
    cursor = start
    for insn in cs.disasm(vm.rd(start, end - start), start):
        eq(insn.address, cursor)
        cursor += insn.size
        written = {insn.reg_name(r) for r in insn.regs_access()[1]}
        eq(written & {f"x{reg}", f"w{reg}"}, set())
    eq(cursor, end)


def texture_sites(vm, start, size, getters):
    """Execute the host's kind switch up to the same map as the named getter."""
    def code(addr, length):
        return {
            pc: (op, args)
            for pc, _, op, args in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(
                vm.rd(addr, length), addr
            )
        }

    body = code(start, size)
    end = start + size
    eq(len(body) * 4, size)
    eq(body[start + 32], ("ldr", "x22, [x0]"))
    eq(body[start + 36], ("mov", "x19, x8"))
    eq(body[end - 4], ("ret", ""))
    (finish,) = [pc for pc, inst in body.items() if inst == ("str", "x8, [x19]")]
    eq(body[start + 40], ("cbz", f"x22, #{finish - 24:#x}"))
    eq(body[finish - 24], ("mov", "x8, xzr"))
    eq(body[finish - 20], ("b", f"#{finish:#x}"))
    for kind, getter in getters.items():
        op, args = code(getter, 36)[getter + 32]
        eq(op, "ldr")
        eq(args.startswith("x9, [x0, #"), True)
        offset = args.split("#")[1].removesuffix("]")
        (site,) = [pc for pc, ins in body.items() if ins == ("ldr", f"x8, [x22, #{offset}]")]
        eq(body[site + 4], ("cbz", f"x8, #{finish:#x}"))
        eq(body[site + 8], ("add", f"x0, x22, #{int(offset, 0) + 8:#x}"))
        vm.texture_maps.add(site)
        vm.ops[site] = kind
    eq(len(vm.texture_maps), 3)
    vm.texture_finish = finish
    vm.ranges.extend([(start, min(vm.texture_maps)), (finish - 24, finish - 16), (finish, end)])


def vbox_result_first(vm, start, recursive, text):
    """Trace the result slot and name through get_node_by_name to its recursive lookup."""
    body = {
        pc - start: (op, args)
        for pc, _, op, args in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(
            vm.rd(start, 0x98), start
        )
    }
    # Some players put the indirect result in x0 instead of x8 at the outer call.
    shifted = body[0x1C] == ("mov", "x21, x0")
    if shifted:
        eq(body[0x20], ("stp", "x1, x2, [sp, #8]"))
        eq(body[0x30], ("mov", "x19, x4"))
        eq(body[0x34], ("mov", "x20, x3"))
    else:
        eq(body[0x1C], ("mov", "x20, x2"))
        eq(body[0x20], ("stp", "x0, x1, [sp, #8]"))
        eq(body[0x30], ("mov", "x19, x3"))
        eq(body[0x34], ("mov", "x21, x8"))
    args = 0x84
    if body[0x84] == ("ldp", "x0, x1, [sp, #0x30]"):
        # 1.96 compares the Option tag explicitly before casting Window to Node.
        eq(shifted, False)
        classes = "godot_core::gen::classes::"
        getter = f"<{classes}scene_tree::re_export::SceneTree>::get_root"
        eq(body[0x60] in {("bl", f"#{p:#x}") for p, _, n in text if n == getter}, True)
        eq(body[0x64], ("ldr", "x8, [sp, #0x28]"))
        eq(body[0x68], ("cmp", "x8, #1"))
        eq(body[0x6C], ("b.ne", f"#{start + 0xAC:#x}"))
        eq(body[0x70], ("ldp", "x0, x1, [sp, #0x30]"))
        eq(body[0x74], ("add", "x8, sp, #0x28"))
        # Distinct codegen units emit this specialization.
        cast = (
            f"<godot_core::obj::gd::Gd<{classes}window::re_export::Window>>"
            f"::owned_cast::<{classes}node::re_export::Node>"
        )
        eq(body[0x78] in {("bl", f"#{p:#x}") for p, _, n in text if n == cast}, True)
        eq(body[0x7C], ("ldr", "w8, [sp, #0x28]"))
        eq(body[0x80], ("tbnz", f"w8, #0, #{start + 0xB8:#x}"))
        eq(body[0x84], ("ldp", "x0, x1, [sp, #0x30]"))
        args += 4
    for reg in (19, 20, 21):
        check_preserved(vm, start + 0x38, start + args, reg)
    eq(body[args], ("mov", "x8, x21"))
    eq(body[args + 4], ("mov", "x2, x20"))
    eq(body[args + 8], ("mov", "x3, x19"))
    eq(body[args + 12], ("bl", f"#{recursive:#x}"))
    return shifted


def grid_site(text, method):
    hits = {pc for pc, _, name in text if matches(name, method)}
    if len(hits) != 1:
        raise ValueError((method, sorted(map(hex, hits))))
    return hits.pop()


def load_target(text, code, lazy):
    # A leftover load_items symbol alone does not prove ready calls it.
    if lazy and not any(
        matches(name, "load_items") and ("bl", f"#{pc:#x}") in code.values()
        for pc, _, name in text
    ):
        return None
    return grid_site(text, "load_items")


def insert_target(text, called):
    host = (
        "<gw2_rebuild::graphwar_player_screen_control::live::GodotPlayerScreenHost as "
        "gw2_rebuild::graphwar_player_screen_control::PlayerScreenHost>::insert"
    )
    (hit,) = [
        (pc, name == host)
        for pc, _, name in text
        if pc in called and (name == host or matches(name, "insert_button_in_vbox"))
    ]
    return hit


def grid_callback(name, category, player):
    method = f"load_{category}"
    if player:
        return matches(name, method, closure=True)
    # The pinned Android original uses the legacy Rust symbol encoding.
    owner = "graphwarrust::graphwar_player_screen_control::GraphwarPlayerScreenControl::"
    return name == owner + method + "::{{closure}}"


def release_tag(vm, release):
    """Probe decrement_mut before installing hooks. Rust 1.96 and 1.99 differ."""
    state, result = vm.alloc(32), vm.alloc(32)
    vm.wr(state, pack(0, 1, 0, 0))
    vm.wr(result, b"\xcc" * 32)
    vm.call(release, [state], sret=result, max_steps=128)
    eq(vm.rd(state, 32), pack(0, 0, 0, 0))
    tag = vm.rq(result)
    eq(tag in (3, MASK), True)
    eq(vm.rq(result + 8), 0)
    return tag


def loader_setup(code, call):
    """Locate the ready preamble with and without the two host-slot instructions."""
    for reg in (19, 21):
        if code[call - 8] == ("add", f"x1, x{reg}, #0x18"):
            eq(code[call - 12], ("str", f"x8, [x{reg}, #0x10]"))
            eq(code[call - 4], ("mov", "x0, x23"))
            eq(code[call + 4], ("ldr", f"x8, [x{reg}, #0x10]"))
            return call + 8, True
    return call, False


def check_skin_arguments(code, call):
    eq(code[call - 40], ("ldr", "x8, [x22, #0x10]"))
    eq(code[call - 24], ("add", "x8, x8, #1"))
    eq(code[call - 20], ("str", "x8, [x22, #0x10]"))
    eq(code[call - 16], ("add", "x3, x22, #0x18"))
    eq(code[call - 12], ("mov", "x0, x20"))
    eq(code[call - 8], ("mov", "x1, x21"))
    eq(code[call - 4], ("mov", "x2, x19"))
    eq(code[call + 4], ("ldr", "x8, [x22, #0x10]"))
    eq(code[call + 12], ("sub", "x8, x8, #1"))
    eq(code[call + 16], ("str", "x8, [x22, #0x10]"))


def direct_skin_click(vm, text):
    """Static only. Check the other caller of update, outside the ready trace."""
    owner = OWNER if vm.player else (
        "graphwarrust::graphwar_player_screen_control::GraphwarPlayerScreenControl::"
    )
    ((start, size),) = [
        (p, n) for p, n, name in text if LLVM.sub("", name) == owner + "skin_button_pressed"
    ]
    code = {
        p: (op, args)
        for p, _, op, args in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(vm.rd(start, size), start)
    }
    (call,) = [p for p, ins in code.items() if ins == ("bl", f"#{vm.update:#x}")]
    eq(code[start + 0x30], ("tbz", f"x2, #0x3f, #{start + 0x48:#x}"))
    for delta, dest, src in ((0x24, 19, 2), (0x48, 20, 0), (0x4C, 21, 1)):
        eq(code[start + delta], ("mov", f"x{dest}, x{src}"))
        check_preserved(vm, start + delta + 4, call, dest)
    eq(code[call - 72], ("ldr", f"x22, [x1, #{vm.cfg - 8:#x}]"))
    check_preserved(vm, call - 68, call, 22)
    check_skin_arguments(code, call)
    return call


def player_sites(vm, text):
    eq(vm.data[:6], b"\x7fELF\x02\x01")
    eq(struct.unpack_from("<HH", vm.data, 16), (3, 183))
    eq(".note.android.ident" in vm.secmap, True)
    exports = {n for n, _, sh, _, _ in elf_dynsyms(vm.data, vm.secmap) if sh}
    eq("gdext_rust_init" in exports and not any(n.startswith("gw2_") for n in exports), True)
    # Keep both ends of owned casts. A Node cast and a Control cast must not share a hook.
    sizes = {pc: n for pc, n, _ in text}

    def one(*tokens):
        hits = {
            pc
            for pc, _, s in text
            if all(t in s for t in tokens)
            and (not tokens[0].startswith("__rustc::") or s == tokens[0])
        }
        if len(hits) != 1:
            raise ValueError((tokens, sorted(map(hex, hits))))
        return hits.pop()

    vm.update = grid_site(text, "update_buttons_background")
    paint = grid_site(text, "update_buttons_background_in_vbox")
    (ready,) = [
        pc for pc, _, s in text if "::GraphwarRootNode as " in s and s.endswith("::INode>::ready")
    ]
    code = {
        i: (op, a)
        for i, _, op, a in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(
            vm.rd(ready, sizes[ready]), ready
        )
    }
    vm.cfg = 0x1A8
    vm.load = load_target(text, code, vm.old_lazy)
    vm.inline_load = vm.load is None
    if vm.inline_load:
        inline_load_sites(vm, code, ready, sizes, one)
    else:
        (call,) = [i for i, (op, a) in code.items() if op == "bl" and int(a[1:], 0) == vm.load]
        anchor, vm.direct_loader = loader_setup(code, call)
        # The flag is reloaded from the frame or held across load_items.
        # In the x24-root layout the spill at -64 is a pointer, not the flag.
        root24 = code[anchor - 60] == ("str", "x22, [x24, #0x1e0]")
        early = code[anchor - 64] == ("ldr", "w20, [sp, #0x64]")
        shifted = early or root24
        vm.start, vm.end = anchor - (0xBC if shifted else 0xB8), call + 28
        eq(code[anchor - (68 if shifted else 64)], ("ldr", "x8, [x22, #0x10]"))
        test = vm.end
        if root24:
            eq(code[anchor - 64], ("ldr", "x20, [sp, #0x30]"))
            eq(code[anchor - 0x2A0], ("ldr", "w26, [sp, #0x3c]"))
            eq(code[anchor - 0xE8], ("tbz", f"w26, #0, #{anchor - 0xD8:#x}"))
            check_preserved(vm, anchor - 0x29C, test, 26)
            flag = "w26"
        elif early:
            flag = "w20"
        elif code[anchor - 0x29C] == ("ldr", "w27, [sp, #0x14]"):
            eq(code[anchor - 0xE4], ("tbz", f"w27, #0, #{anchor - 0xD4:#x}"))
            check_preserved(vm, anchor - 0x298, test, 27)
            flag = "w27"
        else:
            eq(code[vm.end], ("ldr", "w8, [sp, #0x44]"))
            test += 4
            flag = "w8"
        eq(code[test], ("tbz", f"{flag}, #0, #{test + 16:#x}"))
        if root24:
            eq(code[vm.start - 8], ("mov", "x19, x25"))
            eq(code[vm.start - 4], ("mov", "x20, x21"))
            eq(code[anchor - 48], ("ldr", "x19, [x24, #0x1a0]"))
        else:
            eq(code[vm.start - 8], ("mov", "x20, x25"))
            eq(code[vm.start - 4], ("mov", "x24, x26"))
            vm.setup_regs = (19, 24, 20)
        root = vm.setup_regs[0]
        eq(code[vm.start], ("ldr", f"x8, [x{root}, #0x1a8]"))
        eq(code[vm.start + 44], ("bl", f"#{one('__rustc::__rust_alloc'):#x}"))
        eq(code[anchor - 60], ("str", f"x22, [x{root}, #0x1e0]"))
        eq(code[call + 24], ("str", "x8, [x22, #0x10]"))
        vm.ranges = [(vm.start, vm.end)]
    if vm.old_lazy:
        new, cast, ref = lazy_button_sites(vm, code, sizes, one, text, paint)
    else:
        new = one("::GraphwarButton>>::default_instance")
        cast = one("::GraphwarButton>>::owned_cast::<", "::Node>" if vm.prev else "::Control>")
    vm.rtti = {}
    for pc, n, s in text:
        if (
            pc in (vm.load, vm.update)
            or (
                "::PlayerScreenHost>::" in s
                and any(t in s for t in ("::connect::", "::configure", "::instantiate", "::vbox"))
            )
            or "::Node> as godot_core::meta::traits::GodotType>::from_ffi" in s
        ):
            vm.ranges.append((pc, pc + n))
        if m := re.search(r"::RawGd<[^>]+::(\w+)>>::check_rtti$", s):
            vm.rtti[pc] = m[1]

    called = {
        int(a[1:], 0)
        for pc, end in vm.ranges
        for _, _, op, a in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(vm.rd(pc, end - pc), pc)
        if op == "bl"
    }
    vbox = one("::GraphwarNodes>::get_node_by_name::<", "::VBoxContainer>")
    eq(vbox in called, True)
    vm.vbox_shifted = vbox_result_first(
        vm, vbox, one("::GraphwarNodes>::get_node_by_name_rec::<", "::VBoxContainer>"), text
    )
    # Some builds inline load::<PackedScene> inside PlayerScreenHost::instantiate.
    # Follow the called specialization, even if another codegen unit still has load.
    scenes = set()
    for pc, _, name in text:
        if pc not in called:
            continue
        if "::save_load::load::<" in name and name.endswith("::PackedScene, &str>"):
            scenes.add((pc, "scene"))
        if "::save_load::load_impl::<" in name and name.endswith("::PackedScene>"):
            scenes.add((pc, "scene_impl"))
    ((scene, load_kind),) = scenes
    # With an out-of-line host, x0 is reserved for self. The earlier
    # counterexample also has a host shim but passes its box by address.
    insert, vm.insert_host = insert_target(text, called)
    if vm.prev:
        eq(vm.insert_host, True)
    vm.ops = {
        one("__rustc::__rust_no_alloc_shim_is_unstable_v2"): "shim",
        one("__rustc::__rust_alloc"): "alloc",
        one("__rustc::__rust_dealloc"): "free",
        vbox: "vbox",
        new: "default",
        scene: load_kind,
        one("::PackedScene>::instantiate_as::<", "::Control>"): "instantiate",
        one("::Control>>::owned_cast::<", "::Node>"): "control_node",
        one("::GraphwarNodes>::get_node_by_name_rec::<", "::GraphwarButton>"): "child",
        cast: "button_entry_cast",
        one("::Button>::set_button_icon::<core::option::Option<"): "icon",
        one("::Button>::set_expand_icon"): "expand",
        one("::Control>::set_mouse_filter"): "filter",
        one("::Control>::set_force_pass_scroll_events"): "scroll",
        one("::GraphwarButton>>::bind_mut"): "bind",
        one("::GString as core::convert::From<&str>>::from"): "string",
        one("::BorrowState>::decrement_mut"): "release",
        insert: "insert",
        one("::RefCounted>::unreference"): "unref",
        paint: "paint",
        one("core::option::unwrap_failed"): "unwrap",
        one("::RefCounted>::init_ref"): "reference",
        one("<alloc::string::String as core::clone::Clone>::clone"): "clone_str",
    }
    if load_kind == "scene_impl":
        path_arg = one("<&str as ", "::AsArg<", "::GString>>::into_arg")
        eq(path_arg in called, True)
        vm.ops[path_arg] = "scene_path"
    getters = {
        k: one(f"::GraphwarTextureLoader>::get_{k}_texture") for k in ("skin", "face", "hat")
    }
    wrappers = {
        pc for pc, _, name in text if pc in called and name.endswith("::PlayerScreenHost>::texture")
    }
    if wrappers:
        (wrapper,) = wrappers
        eq(set(getters.values()) & called, set())
        texture_sites(vm, wrapper, sizes[wrapper], getters)
    else:
        vm.ops.update({addr: kind for kind, addr in getters.items()})
    if vm.prev:
        vm.ops[one("::VBoxContainer>>::owned_cast::<", "::Node>")] = "vbox_node"
        vm.ops[one("::GraphwarButton>>::owned_cast::<", "::Button>")] = "button_base"
    if vm.old_lazy:
        eq({pc for pc in called if vm.rtti.get(pc) == "RefCounted"}, {ref})
        # This specialization takes two register arguments, unlike ordinary RTTI.
        del vm.rtti[ref]
        vm.ops[ref] = "ref_check"
    layout = player_layout(vm.data, arch="aarch64", mode="lazy" if vm.old_lazy else "eager")
    eq(layout.binding, one("::BindingStorage>::storage::BINDING"))
    eq(vm.rq(layout.got), layout.binding)
    return layout.binding, layout.live


class Stop(Exception):
    pass


class Grid(A64):
    def __init__(self, path=None, previous=False, old_lazy=None):
        super().__init__(path or REF)
        self.player = path is not None
        self.prev = previous
        self.inline_load = False
        self.direct_loader = not self.player
        self.setup_regs = (24, 20, 19)  # root, node, instance ID
        self.split_buttons = None
        self.host_read = None
        self.texture_maps = set()
        self.paint_direct = not self.player
        self.insert_host = False
        self.vbox_shifted = False
        self.new_host = self.cast_host = False
        if old_lazy is None:
            old_lazy = self.player and not previous and cast_location(self.data)[1] == 449
        self.old_lazy = old_lazy
        digest = sha256(self.data).hexdigest()
        if old_lazy:
            eq((self.player, previous), (True, False))
        if previous or not self.player:
            eq(digest, PREVIOUS if previous else ORIGINAL)
        text = symbols(self)
        self.closures = {
            pc: name
            for pc, _, name in text
            if "::GraphwarPlayerScreenControl" in name and "closure" in name
        }
        state, flag = (player_sites if self.player else reference_sites)(self, text)
        print(
            (
                "old-lazy"
                if old_lazy
                else "previous"
                if previous
                else "player"
                if self.player
                else "reference"
            ),
            digest,
            f"ready={self.start:#x}..{self.end:#x} load={self.load:#x} update={self.update:#x}",
            f"loader={self.loader_mode}",
        )
        if self.direct_loader:
            print(f"  skin click to update (static only) {direct_skin_click(self, text):#x}")
        self.release_tag = MASK if self.player else 3
        if self.old_lazy:
            (release,) = [p for p, kind in self.ops.items() if kind == "release"]
            self.release_tag = release_tag(self, release)
        self.wr(state + flag, b"\1")

        self.wq(state + 0x11E0, TRAP + 0xF000)
        self.ops[TRAP + 0xF000] = "text_drop"
        self.uc.hook_add(UC_HOOK_CODE, self.observe)
        self.root, self.config, self.loader, self.guard = map(self.alloc, [0x2000, 200, 784, 48])
        self.base = self.heap_ptr

    def get(self, n):
        return self.uc.reg_read(arm.UC_ARM64_REG_X0 + n)

    def put(self, n, v):
        self.uc.reg_write(arm.UC_ARM64_REG_X0 + n, v)

    def pair(self, a):
        return self.rq(a), self.rq(a + 8)

    def word(self, n):
        size = self.get(n + 1)
        if size > 100:
            raise AssertionError(("bad string length", size))
        return self.rd(self.get(n), size).decode()

    def event(self, key, *v):
        self.events.append((key, *v))
        site = self.load if key == "load" and self.inline_load else self.lr - 4
        self.sites.setdefault(key, set()).add(site)

    @property
    def loader_mode(self):
        return "direct" if self.direct_loader else "inline" if self.inline_load else "shared"

    @property
    def optional_loader(self):
        return self.loader_mode == "shared" and bool(self.split_buttons or self.texture_maps)

    def run(self, fail=None, old=None):
        if fail == "no_loader" and not self.optional_loader:
            raise ValueError("no optional loader entry in this build")
        self.heap_ptr = self.base
        self.wr(self.base, b"\0" * 0x20000)
        self.wr(STACK + STACK_SZ - 0x4000, b"\0" * 0x4000)
        self.wr(self.config, pack(1, 1, 0))
        self.wr(self.loader, pack(1, 1, 0))
        for i, s in [(0, b"red"), (1, b"yellow")]:
            ptr = self.alloc(len(s))
            self.wr(ptr, s)
            self.wr(self.config + 24 + 24 * i, pack(len(s), ptr, len(s)))
        self.slot = self.root + self.cfg + 56
        self.wr(self.slot - 64, pack(self.loader, self.config))
        self.wq(self.slot, 0)
        if old:
            old_ptr = self.alloc(56)
            self.wr(old_ptr, pack(old, 2, 0, self.config, old_ptr, 6, 1006))
            self.wq(self.slot, old_ptr)
        self.uc.reg_write(arm.UC_ARM64_REG_SP, STACK + STACK_SZ - 0x1000)
        if self.inline_load and self.owner_reg != 27:
            self.wq(STACK + STACK_SZ - 0x1000 + self.root_slot, self.root)
            if self.owner_reg == 22:
                self.put(23, self.root)
            self.put(20, 6)
            self.put(19, 1006)
        else:
            root, node, instance = self.setup_regs
            self.put(root, self.root)
            self.put(node, 6)
            self.put(instance, 1006)
        self.fail, self.rc, self.active = fail, None, False
        self.copy = None
        self.events, self.sites, self.trace, self.inserted = [], {}, deque(maxlen=12), []
        self.callbacks = {}
        self.index, self.group = -1, -1
        self.scene = self.path_arg = None
        self.count = 0
        try:
            self.uc.emu_start(self.start, self.end, count=120000)
            eq(self.uc.reg_read(arm.UC_ARM64_REG_PC), self.end)
        except Stop as e:
            return e.args
        except Exception:
            print(
                "failed",
                self.player,
                fail,
                old,
                "trace",
                [hex(x) for x in self.trace],
                self.events[-7:],
            )
            raise
        eq(
            (
                self.rq(self.loader + 16),
                self.rq(self.rc + 16),
                self.rq(self.config + 16),
            ),
            (0, 0, 0),
        )
        if self.inline_load and self.owner_reg in (22, 27):
            eq(self.get(23), self.root)
        eq(self.rq(self.rc + 8), 59)
        if old:
            eq(self.rq(old_ptr), old - 1)
        eq(self.inserted, ORDER)
        eq(len(set(self.callbacks.values())), 3)
        return ("ok",)

    def observe(self, u, pc, size, user):
        self.trace.append(pc)
        if pc == self.host_read:
            eq(self.get(19), self.host)
        if pc not in (self.load, self.update) and any(a <= pc < b for a, b in self.ranges):
            return
        self.lr = u.reg_read(arm.UC_ARM64_REG_LR)
        g = self.get
        x, y, z, w, d = g(0), g(1), g(2), g(3), g(8)

        def out(*words):
            self.wr(d, pack(*words))

        def pairret(obj):
            self.put(0, obj[0])
            self.put(1, obj[1])

        if pc == self.load:
            if self.inline_load:
                sp = u.reg_read(arm.UC_ARM64_REG_SP)
                eq(self.rq(sp + self.rc_slot), self.rc + 24)
                eq(self.rq(sp + self.loader_slot), self.loader + 24)
                node = g(self.node_reg) if self.owner_reg is not None else g(23)
                root = g(28) if self.owner_reg == 27 else self.rq(sp + self.root_slot)
                eq((root, node, g(19)), (self.root, self.rc + 40, 6))
                if self.owner_reg is not None:
                    if self.owner_reg == 22:
                        eq(g(23), self.root)
                    eq((g(self.loader_reg), g(self.owner_reg)), (self.loader, self.rc))
                    eq(self.rq(sp + self.owner_spill), self.rc)
                    eq(self.rq(sp + self.loader_spill), self.loader)
            else:
                eq(x, self.rc + 24)
                if self.direct_loader:
                    eq(y, self.loader + 24)
                else:
                    self.host = y
                    eq(self.rq(y), self.loader + 24)
            eq(self.rd(self.rc, 56), pack(1, 2, MASK, self.config, self.rc, 6, 1006))
            eq(
                (self.rq(self.slot), self.rq(self.config), self.rq(self.loader + 16)),
                (self.rc, 2, 1),
            )
            if self.fail == "no_loader":
                self.wq(self.host, 0)
            self.event("load")
        elif pc == self.update:
            if self.inline_load and self.owner_reg is not None:
                if self.owner_reg == 27:
                    eq(self.rq(u.reg_read(arm.UC_ARM64_REG_SP) + self.root_slot), self.root)
                if self.owner_reg == 22:
                    sp = u.reg_read(arm.UC_ARM64_REG_SP)
                    eq(self.rq(sp + self.owner_spill), self.rc)
                    eq(g(self.loader_reg), self.loader)
                else:
                    eq((g(22), g(self.owner_reg)), (self.loader, self.rc))
            eq(x, self.rc + 24)
            eq(self.rq(self.config + 16), 0)
            if self.direct_loader:
                eq((y, z, w), (self.copy, 6, self.loader + 24))
            else:
                host = (
                    u.reg_read(arm.UC_ARM64_REG_SP) + self.loader_slot
                    if self.inline_load
                    else self.host
                )
                eq((y, z, w), (host, self.copy, 6))
                eq(self.rq(y), self.loader + 24)
            eq(self.word(1 if self.direct_loader else 2), "yellow")
            self.active = True
            self.event("update")
        if pc in (self.load, self.update):
            return
        if pc in self.rtti:
            obj = self.rq(x)
            eq(self.pair(x), gd(obj))
            self.event("rtti", self.rtti[pc], obj, self.word(1))
        elif pc in self.ops:
            op = self.ops[pc]
            if op == "shim":
                pass
            elif op == "alloc":
                ptr = self.alloc(x)
                if self.rc is None:
                    eq((x, y), (56, 8))
                    self.wr(ptr, b"\xcc" * 56)
                    self.rc = ptr
                    self.event("alloc")
                else:
                    eq((x, y) in ((8, 8), (6, 1)), True)
                self.put(0, ptr)
            elif op == "ref_check":
                eq((x, y), gd(x))
                self.event("ref_check", x)
            elif op == "vbox":
                if self.vbox_shifted:
                    # The caller tests the Option tag from this same stack slot.
                    d, x, y = x, y, z
                    if self.active:
                        eq(d, u.reg_read(arm.UC_ARM64_REG_SP) + 0x18)
                    else:
                        eq(d, u.reg_read(arm.UC_ARM64_REG_FP) - 0x50)
                eq((x, y), gd(6))
                name = self.word(3 if self.vbox_shifted else 2)
                if self.active:
                    self.group = BOXES.index(name)
                else:
                    self.group += 1
                    eq(name, BOXES[self.group])
                self.event("query", name)
                self.box = gd(21 + self.group)
                out(
                    int(self.fail != ("update:" if self.active else "") + name),
                    *self.box,
                )
            elif op == "vbox_node":
                eq((x, y), self.box)
                self.event("vbox_node", x)
                out(0, x, y)
            elif op == "default":
                if self.split_buttons:
                    # x0 is unused by this constructor. Trace the host saved
                    # from load_items and the actual indirect return slot.
                    no_loader = self.fail == "no_loader"
                    eq(self.lr - 4, self.split_buttons[int(no_loader)])
                    sp = u.reg_read(arm.UC_ARM64_REG_SP)
                    eq(d, sp + 0xB0)
                    if self.host_read:
                        if no_loader:
                            eq(g(19), self.host)
                        else:
                            key = 24 if self.skin_cursor == 19 else 22
                            eq((g(key), g(key + 1)), self.pair(g(self.skin_cursor) - 8))
                    else:
                        in_register = no_loader and not self.host_spilled
                        eq(g(20) if in_register else self.rq(sp + 0x10), self.host)
                    eq(self.rq(sp + self.button_loader_slot), self.rq(self.host))
                    eq(self.rq(self.host), 0 if no_loader else self.loader + 24)
                elif self.new_host:
                    eq(self.rq(x), self.loader + 24)
                self.entry = gd(100 + self.count)
                self.button = self.entry
                self.event("new", self.count)
                out(*self.entry, 0x1600 + self.count)
            elif op in ("skin", "face", "hat"):
                if pc in self.texture_maps:
                    eq((self.rq(x), g(22)), (self.loader + 24, self.loader + 24))
                    eq((g(21), g(20)), (z, w))
                    eq(y & 255, ("skin", "face", "hat").index(op))
                    self.name = self.word(2)
                else:
                    eq(x, self.loader + 24)
                    if self.split_buttons and op == "skin" and not self.active:
                        eq(d, u.reg_read(arm.UC_ARM64_REG_FP) - 0x70)
                        eq((y, z), self.pair(g(self.skin_cursor) - 8))
                    self.name = self.word(1)
                eq((self.rq(self.loader + 16), self.rq(self.rc + 16)), (1, MASK))
                if not self.active:
                    eq(
                        (self.group, self.name),
                        ORDER[self.count],
                    )
                    eq(op, ("skin", "face", "hat")[self.group])
                    self.icon = gd(300 + self.count)
                else:
                    eq((op, self.name), ("skin", "yellow"))
                    if self.direct_loader:
                        eq((y, z), (self.copy, 6))
                    self.icon = gd(499)
                self.event("lookup", op, self.name)
                found = int(
                    self.fail != ("saved" if self.active else op)
                    and not (self.fail == "pink" and self.name == "pink")
                )
                if pc in self.texture_maps:
                    if found:
                        self.wr(g(19) + 8, pack(*self.icon))
                    self.put(8, found)
                    u.reg_write(arm.UC_ARM64_REG_PC, self.texture_finish)
                    return
                out(found, *self.icon)
            elif op == "scene_path":
                # Trace an owned GString through load_impl and its matching drop.
                eq(self.word(0), SCENE)
                eq(self.path_arg, None)
                self.path_arg = d + 8
                out(0, 0x7000 + self.count)
            elif op in ("scene", "scene_impl"):
                self.event("scene", self.count)
                self.scene = gd(500 + self.count)
                if op == "scene":
                    eq(self.word(0), SCENE)
                    pairret(self.scene)
                else:
                    eq(x, self.path_arg)
                    eq(self.rq(x), 0x7000 + self.count)
                    out(MASK, *self.scene)
            elif op == "instantiate":
                eq(self.path_arg, None)
                eq(self.pair(x), self.scene)
                self.entry = gd(100 + self.count)
                self.event("instance", self.count)
                pairret(self.entry)
            elif op == "control_node":
                eq((x, y), self.entry)
                self.event(op, self.count)
                out(0, x, y)
            elif op == "child":
                eq((x, y), self.entry)
                eq(self.word(2), "Button")
                self.event("child", self.group, self.count)
                self.button = gd(600 + self.count)
                out(
                    int(self.fail != "child" + str(self.group)),
                    *self.button,
                    0x1600 + self.count,
                )
            elif op in ("button_entry_cast", "button_base"):
                eq(self.pair(x), self.button)
                self.event(
                    op,
                    self.count,
                    "Button" if op == "button_base" else "Node" if self.prev else "Control",
                )
                if self.old_lazy:
                    eq(self.rq(x + 16), 0x1600 + self.count)
                if self.cast_host:
                    pairret(self.button)
                else:
                    out(0, *self.button)
            elif op in ("icon", "expand", "filter", "scroll"):
                eq(self.pair(x), self.button)
                if op == "icon":
                    eq(self.pair(y), self.icon)
                else:
                    eq(y, 1)
                self.event(op, self.count)
            elif op == "bind":
                eq(self.pair(x), self.button)
                eq(self.rq(x + 16), 0x1600 + self.count)
                self.event("bind", self.count)
                if self.index != self.count:
                    self.index = self.count
                    self.obj = self.alloc(160)
                    self.vec = self.alloc(16)
                    self.wr(self.obj + 56, pack(1, self.vec, 0))
                out(self.guard, self.obj, 0)
            elif op == "string":
                eq(self.word(0), self.name)
                self.event("text", self.count, self.name)
                self.string = self.alloc(8)
                self.put(0, self.string)
            elif op == "text_drop" and self.path_arg is not None:
                eq(x, self.path_arg)
                eq(self.rq(x), 0x7000 + self.count)
                self.path_arg = None
            elif op == "text_drop":
                eq(x, self.obj + 136)
                self.event("text_drop", self.count)
            elif op == "release":
                eq(x, self.guard + 16)
                eq(self.rq(self.obj + 136), self.string)
                n = self.rq(self.obj + 72)
                eq(n in (0, 1), True)
                if n:
                    eq(self.rq(self.rq(self.vec)), self.rc)
                    eq(self.rq(self.rc + 8), self.count + 3)
                    vtable = self.rq(self.vec + 8)
                    target = self.rq(vtable + 32)
                    category = ("skins", "faces", "hats")[self.group]
                    eq(grid_callback(self.closures[target], category, self.player), True)
                    eq(self.callbacks.setdefault(self.group, target), target)
                    self.event("subscribed", self.count)
                else:
                    self.event("configured", self.count)
                out(self.release_tag, 0, 0)
            elif op == "insert":
                if self.insert_host and not self.prev:
                    eq((y, z), self.box)
                    eq((w, g(4)), self.entry)
                else:
                    eq(self.pair(y) if self.prev else (x, y), self.box)
                    eq((z, w), self.entry)
                self.event("insert", self.count)
                eq(
                    (self.rq(self.obj + 72), self.rq(self.rc + 16), self.rq(self.loader + 16)),
                    (1, MASK, 1),
                )
                self.inserted.append((self.group, self.name))
                self.count += 1
            elif op == "unref":
                obj = self.pair(x)
                eq(obj == self.icon or obj == self.scene, True)
                self.event("unref", obj[0])
                self.put(0, 0)
            elif op == "clone_str":
                eq(x, self.config + 48)
                eq(self.rq(self.config + 16), 1)
                self.copy = self.alloc(6)
                self.wr(self.copy, self.rd(self.rq(x + 8), 6))
                out(6, self.copy, 6)
                self.event("save_copy")
            elif op == "memcpy":
                if z == 432:
                    # 27 hat names (pointer and length).
                    eq((self.group, y), (2, 0x854B48))
                else:
                    eq((self.rq(self.config + 16), y, z), (1, self.rq(self.config + 56), 6))
                    self.copy = x
                    self.event("save_copy")
                self.wr(x, self.rd(y, z))
            elif op == "free":
                eq((x, y, z), (self.copy, 6, 1))
                self.event("save_free")
            elif op == "reference":
                eq(self.pair(x), self.icon)
                self.event("reference", self.icon[0])
                self.put(0, 1)
            elif op == "paint":
                eq((x, y) if self.paint_direct else (y, z), self.box)
                eq((z, w) if self.paint_direct else (w, g(4)), self.icon)
                self.event("paint", self.group)
            elif op == "unwrap":
                if self.inline_load and self.owner_reg is not None:
                    call = self.lr - 4
                    if call == self.box_failure:
                        eq(g(self.owner_reg), self.rc)
                    if call == self.box_failure or call in self.child_failures:
                        eq(g(self.loader_reg), self.loader)
                loc = self.rd(self.rq(x), self.rq(x + 8)).decode()
                eq(loc, "src/graphwar_player_screen_control.rs")
                raise Stop("unwrap", self.lr - 4, *struct.unpack("<II", self.rd(x + 16, 8)))
            else:
                raise AssertionError((hex(pc), op))
        else:
            raise AssertionError(("unexpected call", hex(pc), hex(self.lr - 4)))
        u.reg_write(arm.UC_ARM64_REG_PC, self.lr)


def historical(events):
    """Exactly replay the early casts made by the one known previous build."""
    for j, e in enumerate(events):
        key = e[0]
        if key == "button_entry_cast" or e[:2] == ("rtti", "VBoxContainer"):
            continue
        if e[:2] == ("rtti", "Control"):
            yield ("control_node", e[2] - 100)
            yield ("rtti", "Node", e[2], "clone")
        elif key == "control_node":
            continue
        elif e[:2] == ("rtti", "GraphwarButton"):
            if events[j + 1][0] == "icon":
                yield ("rtti", "GraphwarButton", e[2], "clone")
                yield ("button_base", events[j + 1][1], "Button")
            yield ("rtti", "Button", *e[2:])
        else:
            yield e
            if key == "new":
                yield ("rtti", "GraphwarButton", 100 + e[1], "clone")
                yield ("button_entry_cast", e[1], "Node")
            if key == "query" and j + 1 < len(events):
                yield ("vbox_node", 21 + BOXES.index(e[1]))


def compare(events, candidate, previous, case, old_lazy=False):
    # The original checks RefCounted before each init_ref and unreference.
    # godot-core 0.5.5 bypasses this RTTI check. Verify the exact difference.
    expected = list(historical(events)) if previous else events
    observed = candidate
    if not old_lazy:
        observed = []
        for e in candidate:
            if e[0] in ("reference", "unref"):
                observed.append(("ref_check", e[1]))
            observed.append(e)
    for i, (a, b) in enumerate(zip(expected, observed, strict=True)):
        if a != b:
            raise AssertionError((case, i, "expected", a, "observed", b))
    return len(observed) - len(candidate), expected != events


def locations(path):
    """Read the ten unwrap sites from the source used for the new build."""
    code = path.read_text()
    sites = re.finditer(
        r"\bhost\s*\.(?:vbox|texture|node_by_name_rec)\([^;{}]*?\.(unwrap)\(\)", code
    )
    hits = [
        (code.count("\n", 0, p) + 1, p - code.rfind("\n", 0, p)) for m in sites if (p := m.start(1))
    ]
    (faces, hats, skins, skin, faces_box, face, child1, hats_box, hat, child2) = hits
    return [skins, skin, skin, faces_box, face, child1, hats_box, hat, child2, faces, hats]


def run(vm, expected_locs):
    traces = []
    missing_skin = None
    locs = iter(expected_locs)
    for fail, (count, src) in [*CASES.items(), ("replace", (57, None))]:
        result = vm.run(None, old=2) if fail == "replace" else vm.run(fail)
        eq(vm.count, count)
        eq(vm.inserted, ORDER[:count])
        eq(vm.rq(vm.rc + 8), 2 + count)
        if src:
            eq(result[0], "unwrap")
            eq(result[2:], next(locs))
            if fail == "skin":
                missing_skin = result
            print(
                f"  {fail:18} items={count:2} unwrap={result[1]:#x} location={result[2]}:{result[3]}"
            )
        else:
            eq(result, ("ok",))
            if fail == "saved":
                eq(vm.events[-3:], [("update",), ("lookup", "skin", "yellow"), ("save_free",)])
        if fail is None:
            c = Counter(e[0] for e in vm.events)
            for k, n in {
                "insert": 57,
                "icon": 57,
                "expand": 57,
                "filter": 57,
                "scroll": 57,
                "subscribed": 57,
                "new": 15,
                "child": 42,
                "control_node": 42,
                "lookup": 58,
                "reference": 2,
                "unref": 100,
                "ref_check": 0 if vm.player and not vm.old_lazy else 102,
            }.items():
                eq(c[k], n)
            eq([e[1] for e in vm.events if e[0] == "query"], [*BOXES, *BOXES[1:]])
            eq([e[1] for e in vm.events if e[0] == "paint"], [1, 2])
            print(
                "  full",
                " ".join(
                    f"{k}={c[k]}" for k in ("rtti", "ref_check", "reference", "unref", "subscribed")
                ),
            )
            print("  FnMut entries", *(hex(vm.callbacks[j]) for j in range(3)))
            for k in (
                "load", "update", "query", "button_entry_cast", "control_node", "insert",
                "paint", "ref_check",
            ):
                if k in vm.sites:
                    print(" ", k, *map(hex, sorted(vm.sites[k])))
        traces.append(vm.events)
    if vm.optional_loader:
        result = vm.run("no_loader")
        eq(result, missing_skin)
        if vm.split_buttons:
            eq(result, ("unwrap", vm.split_buttons[2], *expected_locs[1]))
            eq(vm.sites["new"], {vm.split_buttons[1]})
        eq([e for e in vm.events if e[0] in ("new", "query")], [("query", BOXES[0]), ("new", 0)])
        eq("lookup" in vm.sites, False)
        eq(vm.count, 0)
        print("  missing loader (synthetic)", *(hex(p) for p in vm.split_buttons or [result[1]]))
    return traces


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument(
        "--player",
        action="append",
        type=Path,
        required=True,
        help="Android player, detect 477501f lazy or 0.5.5 eager from the library",
    )
    ap.add_argument(
        "--expect-loader",
        choices=("shared", "direct", "inline"),
        help="require this loader passing convention for each --player",
    )
    ap.add_argument("--previous", type=Path, help="optional 7e141799 counterexample")
    ap.add_argument(
        "--old-lazy", type=Path, help="compare 477501f lazy with a 0.5.5 eager --player"
    )
    ap.add_argument("--source", type=Path, default=ROOT / "src/graphwar_player_screen_control.rs")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    eq(list(map(len, ITEMS)), [15, 15, 27])
    base = run(Grid(), [v for _, v in CASES.values() if v])
    # --old-lazy retains the historical pairing with an eager --player.
    mode = False if args.old_lazy else None
    jobs = [(p, False, mode) for p in args.player]
    if args.previous:
        jobs.append((args.previous, True, False))
    if args.old_lazy:
        jobs.append((args.old_lazy, False, True))
    for path, previous, old_lazy in jobs:
        vm = Grid(path, previous, old_lazy)
        if args.expect_loader and not previous and path in args.player:
            eq(vm.loader_mode, args.expect_loader)
        old_lazy = vm.old_lazy
        locs = (
            [
                (376, 48),
                (379, 62),
                (379, 62),
                (391, 48),
                (393, 62),
                (395, 74),
                (407, 47),
                (409, 61),
                (411, 74),
                (318, 49),
                (320, 47),
            ]
            if previous
            else locations(args.source)
        )
        actual = run(vm, locs)
        diffs = []
        changed = []
        for name, ref, got in zip([*CASES, "replace"], base, actual, strict=True):
            extra, mismatch = compare(ref, got, previous, name, old_lazy)
            if old_lazy:
                eq(got, ref)
                checks = sum(e[0] == "ref_check" for e in got)
                print(f"  {name or 'load':18} events={len(got)} ref_check={checks} exact")
            diffs.append(extra)
            if mismatch:
                changed.append(name)
        eq(len(changed), 13 if previous else 0)
        print("  14 cases, grid traces different beyond the RefCounted checks:", len(changed))
        print("  additional RefCounted checks in the original by case:", diffs)
    if not args.previous:
        print("  historical counterexample not requested")


if __name__ == "__main__":
    main()
