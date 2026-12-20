#!/usr/bin/env python3
"""Exercise the optional Window layout branch of the supplied root ready methods.

The original instructions move the SceneTree/Window handles, test the option
and pass the enum. We supply the two handles and stop at Godot API boundaries.
Use --history for independently pinned Steam macOS versions.
"""
import argparse
import struct
import subprocess

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_OP_IMM
from capstone.x86 import X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from crossarch_emu import SO_ANDROID
from linux_oracle import LinuxOracle
from macos_machine import MachMachine
from macos_symbols import Mach, images
from module_container_oracle import AndroidOracle
from windows_machine import WindowsMachine

ROOT = "<graphwarrust::graphwar_root_node::GraphwarRootNode as "
READY = ROOT + "godot_core::gen::classes::node::re_export::INode>::ready"
BASE = ROOT + "godot_core::obj::traits::WithBaseField>::base_mut"
NODES = "<graphwarrust::graphwar_nodes::GraphwarNodes>::get_node_by_name::<graphwarrust::"
CLASSES = "godot_core::gen::classes::"
TREE = CLASSES + "scene_tree::re_export::SceneTree"
NODE = CLASSES + "node::re_export::Node"
WINDOW = CLASSES + "window::re_export::Window"
GET_TREE = f"<{NODE}>::get_tree"
GET_ROOT = f"<{TREE}>::get_root"
DIRECTION = f"<{WINDOW}>::set_layout_direction"


def calls(vm, start, a64, length=0x400):
    md = Cs(CS_ARCH_ARM64, 0) if a64 else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    for i in md.disasm(vm.rd(start, length), start):
        if i.mnemonic not in ("call", "bl", "blr"):
            continue
        op = i.operands[0]
        if op.type == CS_OP_IMM:
            target = op.imm
        elif not a64 and op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
            target = vm.rq(i.address + i.size + op.mem.disp)
        else:
            target = None  # Indirect call outside the measured API sequence.
        yield i.address, i.size, target


def compare_history(vm, version):
    image = vm.image
    getters = []
    for module, owner in (("function_input", "FunctionInput"), ("plane", "Plane"), ("ad_switch", "AdSwitch")):
        getters.append(image.one(f"{NODES}graphwar_{module}::Graphwar{owner}>"))
    targets = []
    begin = image.one(READY)
    for _, _, target in calls(vm, begin, vm.arm, len(image.span(begin))):
        targets.append(target)
        if target == getters[-1]:
            break
    assert [t for t in targets if t in getters] == getters
    start = targets.index(image.one(BASE))
    end = targets.index(getters[0])
    # Compare the direct call sequence up to the same named input lookup.
    # The first build has no extra borrow for the layout change.
    body = targets[start:end]
    if version == "2.0.53":
        assert DIRECTION not in image.names
        assert body[0] == image.one(BASE) and len(body) == 5
        rtti = image.names[f"<godot_core::obj::raw_gd::RawGd<{NODE}>>::check_rtti"]
        assert body[1] == body[3] and body[1] in rtti
        assert body[4] in image.names[f"<godot_core::obj::gd::Gd<{NODE}>>::owned_cast::<{NODE}>"]
        assert image.one(GET_TREE) not in body and image.one(GET_ROOT) not in body
        assert body[2] in {pc for sym, pcs in image.names.items()
                           if "InaccessibleGuard<" in sym and sym.endswith(">::drop") for pc in pcs}
    else:
        selected = [image.one(s) for s in (BASE, GET_TREE, GET_ROOT, DIRECTION)]
        assert [t for t in body if t in selected] == selected + selected[:1]
    print(version, image.arch, "direct calls before input lookup", len(body),
          "three named global lookups", *(hex(a) for a in getters))


def platforms(history):
    linux = LinuxOracle()
    slots = (0x9ba7d0, 0x9ba7d8, 0x9ba7e0)
    assert [linux.rq(p) for p in slots] == [0x8b0890, 0x8aa9b0, 0x8b3960]
    assert linux.rd(0x29f2b6, 26) == b"Windowset_layout_direction"
    yield "linux", linux, False, [0x3a2e10, *(linux.rq(p) for p in slots)]

    android = AndroidOracle()
    rows = subprocess.check_output(["nm", "-nC", SO_ANDROID], text=True).splitlines()

    def symbol(name):
        pc, = [int(s.split()[0], 16) for s in rows if s.endswith(" " + name)]
        return pc

    addresses = [symbol(name) for name in (
        READY, f"godot_core::classes::type_safe_replacements::<impl {NODE}>::get_tree",
        f"{TREE}::get_root", f"{WINDOW}::set_layout_direction")]
    yield "android", android, True, addresses

    win = WindowsMachine()
    addresses = []
    for owner, suffix in (("GraphwarRootNode", "INode$GT$5ready17h"), ("Node", "8get_tree17h"),
                          ("SceneTree", "8get_root17h"), ("Window", "20set_layout_direction17h")):
        addr, = [p for p, names in win.text.items() if any(owner in n and suffix in n for n in names)]
        addresses.append(addr)
    yield "windows", win, False, addresses

    if history:
        from macos_history import load
        versions, _ = load()
    else:
        versions = {"2.0.60": images()}
    for version, slices in versions.items():
        for arch, original in slices.items():
            image = Mach(arch, original.data, extra_crates=(b"godot_core",))
            vm = MachMachine(image)
            if version in ("2.0.53", "2.0.54"):
                compare_history(vm, version)
            if version != "2.0.53":
                addresses = [image.one(s) for s in (READY, GET_TREE, GET_ROOT, DIRECTION)]
                yield "macos/" + version + "/" + arch, vm, vm.arm, addresses


def probe(vm, a64, addresses):
    root, get_tree, get_root, setter = addresses
    entries = []
    for item in calls(vm, root, a64):
        if not entries and item[2] != get_tree:
            continue
        entries.append(item)
        if item[2] == setter:
            break
    assert len(entries) == 5 and entries[2][2] == get_root and entries[-1][2] == setter
    assert all(target is not None for _, _, target in entries)
    start = entries[0][0]
    end = entries[-1][0] + entries[-1][1]
    uc = vm.uc
    if a64:
        sp, pc = arm.UC_ARM64_REG_SP, arm.UC_ARM64_REG_PC
        args = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2)
        result = args[:2]
    else:
        sp, pc = x86.UC_X86_REG_RSP, x86.UC_X86_REG_RIP
        args = WindowsMachine.ARGS[:3] if isinstance(vm, WindowsMachine) else (
            x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX)
        result = x86.UC_X86_REG_RAX, x86.UC_X86_REG_RDX

    tree = struct.pack("<QQ", 0x1234, 0x5678)
    window = struct.pack("<QQ", 0x789a, 0xbcde)
    scratch = (vm.alloc(0x2000) + 0x100) & -16

    def api(cpu, addr, size, idx):
        assert size == entries[idx][1]
        a, b, c = (cpu.reg_read(reg) for reg in args)
        if idx == 0:
            for r, v in zip(result, struct.unpack("<QQ", tree)):
                cpu.reg_write(r, v)
        elif idx in (1, 3):
            assert vm.rd(a, 16) == (tree if idx == 1 else window)
            assert c == 10 and vm.rd(b, c) == b"upcast_ref"
        elif idx == 2:
            out, receiver = (cpu.reg_read(arm.UC_ARM64_REG_X8), a) if a64 else (a, b)
            assert vm.rd(receiver, 16) == tree
            vm.wr(out, struct.pack("<Q", int(present)) + window)
        else:
            assert vm.rd(a, 16) == window and b == 2
        order.append(idx)
        cpu.reg_write(pc, addr + size)

    # Skip only the external calls. The branches and argument setup run unmodified.
    for idx, (site, _, _) in enumerate(entries):
        uc.hook_add(UC_HOOK_CODE, api, idx, begin=site, end=site)
    for present in (False, True):
        order = []
        vm.wr(scratch, b"\xaa" * 0x800)
        uc.reg_write(sp, scratch)
        uc.emu_start(start, end, count=70)
        assert uc.reg_read(pc) == end
        assert order == ([0, 1, 2, 3, 4] if present else [0, 1, 2]), order
    return entries[-1][0]


def main():
    if not __debug__:
        raise SystemExit("Enable assertion checks")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--history", action="store_true")
    args = parser.parse_args()
    count = 0
    for name, vm, a64, addresses in platforms(args.history):
        site = probe(vm, a64, addresses)
        print(name, hex(addresses[0]), "Window setter", hex(site), "→", hex(addresses[-1]),
              "None skips, Some passes 2")
        count += 1
    assert count == (9 if args.history else 5)


if __name__ == "__main__":
    main()
