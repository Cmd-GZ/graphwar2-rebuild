#!/usr/bin/env python3
"""Check chat, obstacle and trajectory collections in 2.0.60 release images.

Rust v0 names establish the Mac types. Linux only provides compatible accesses.
Read the release images, never a rebuilt library or the reconstruction's source.
"""
import argparse
import subprocess
from collections import defaultdict

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64

from arm64_sym import Elf as ArmElf
from itch_reference import REF, expected, fingerprint, require
from loc_xrefs import Elf, parse_eh_frame
from macos_symbols import Mach, slices


SETUP = "graphwarrust::graphwar_setup_control::GraphwarSetupControl"
CHAT = "(u32, (core::option::Option<alloc::string::String>, alloc::string::String))"
POINT = "vector2d::Vector2D<f64>"
CIRCLE = f"({POINT}, f64)"
CIRCLES = f"alloc::vec::Vec<{CIRCLE}>"
TABLE = f"hashbrown::raw::RawTable<(u32, {CIRCLES})>"
REMOVE = f"<{TABLE}>::remove_entry::<hashbrown::map::equivalent_key<u32, u32, {CIRCLES}>::{{closure#0}}>"
GROW = f"<alloc::raw_vec::RawVec<{CIRCLE}>>::grow_one"
DROP = f"<{TABLE} as core::ops::drop::Drop>::drop"
OBS = "graphwarrust::graphwar_obstacle_manager::GraphwarObstacleManager"
REMOTE = "<graphwarrust::graphwar_remote_event_handler::GraphwarRemoteEventHandler>"
CALC = "<graphwarrust::graphwar_shot_calculator::GraphwarShotCalculator>::calculate_function"
SET = "<graphwarrust::graphwar_function_manager::GraphwarFunctionManager>::set_function_points"
STATE = "graphwarrust::graphwar_function_manager::FunctionState"
EVENT = "<graphwarrust::graphwar_event_queue::GraphwarEventQueue>::add_event"
RETAIN = {f"<alloc::vec::Vec<{POINT}>>::retain::<{REMOTE}::handle_function_points_event::{{closure#{i}}}>"
          for i in (0, 1)}


class Body:
    """Check contiguous instructions within one FDE or Mach-O function span."""

    def __init__(self, start, raw, arch="x86_64"):
        md = Cs(CS_ARCH_ARM64, 0) if arch == "arm64" else Cs(CS_ARCH_X86, CS_MODE_64)
        self.ins = {pc: (n, f"{op} {args}".rstrip()) for pc, n, op, args in md.disasm_lite(raw, start)}

    def at(self, pc, *instructions):
        for want in instructions:
            n, got = self.ins.get(pc, (0, None))
            require(got == want, f"{pc:#x}: expected {want}, found {got}")
            pc += n

    def indirect(self, pc, slot, dest, rel):
        self.at(pc, f"call qword ptr [rip + {slot - pc - 6:#x}]")
        require(rel.get(slot) == dest, f"{pc:#x} via {slot:#x}: expected {dest:#x}")


def mac(image):
    # Index all Rust names, including non-game aliases of shared machine code.
    names = defaultdict(set)
    for name, starts in image.names.items():
        for address in starts:
            names[address].add(name)

    def named(name, aliases=1):
        address = image.one(name)
        require(len(names[address]) == aliases, f"{image.arch} {address:#x}: {names[address]}")
        return address

    def body(name):
        start = named(name)
        return Body(start, image.span(start), image.arch)

    def drop(name):
        return body(f"core::ptr::drop_glue::<{name}>")

    # Match both the destructor and the insertion path. A 56-byte stride alone
    # cannot distinguish a nested tuple from an equivalent record.
    setup = drop(SETUP)
    chat = named(f"core::ptr::drop_glue::<alloc::vec::Vec<{CHAT}>>")
    receiver = body(f"<{SETUP} as godot_core::gen::classes::control::re_export::IControl>::ready::{{closure#7}}")
    expand = named(f"<alloc::raw_vec::RawVec<{CHAT}>>::grow_one")
    if image.arch == "arm64":
        setup.at(0xe3934, "add x0, x19, #0x140", f"bl #{chat:#x}")
        receiver.at(0x115fe0, "add x0, x22, #0x140", f"bl #{expand:#x}")
        receiver.at(0x115ff4, "mov w9, #0x38")
    else:
        setup.at(0x41695, "add rbx, 0x140", "mov rdi, rbx", f"call {chat:#x}")
        receiver.at(0x138c7e, "lea rdi, [rbx + 0x140]", f"call {expand:#x}")
        receiver.at(0x138c98, "imul rcx, r13, 0x38")
    print(f"{image.arch}: chat +320, stride 56, drop {chat:#x}, grow {expand:#x}")

    table = named(DROP)
    remove = named(REMOVE, 3)
    grow = named(GROW, 4)
    destroy = named(f"<{OBS}>::destroy_obstacle")
    cell = drop(f"core::cell::RefCell<{OBS}>")
    tick = body(f"<{OBS}>::handle_tick_event")
    queue = body(f"<{OBS}>::queue_destroy_obstacle")
    # The table starts at +0x28 inside the RefCell and +0x20 in the manager.
    if image.arch == "arm64":
        cell.at(0x2ae40, "mov x19, x0")
        cell.at(0x2aee0, "add x0, x19, #0x28", "ldp x29, x30, [sp, #0x10]",
                "ldp x20, x19, [sp], #0x20", f"b #{table:#x}")
        cell.at(0x2af4c, "add x0, x19, #0x28", f"bl #{table:#x}")
        tick.at(0x98fd0, "mov x19, x0")
        tick.at(0x98ff0, "add x0, x19, #0x20", "add x2, sp, #0xc", f"bl #{remove:#x}")
        tick.at(0x9901c, "add x23, x8, #0x18", "ldp d0, d1, [x8]", "sub x22, x22, #0x18",
                "ldr d2, [x8, #0x10]", "mov x0, x19", f"bl #{destroy:#x}")
        queue.at(0x990d4, "mov x20, x0")
        queue.at(0x990f0, "ldp x8, x9, [x20, #0x20]")
        queue.at(0x991fc, f"bl #{grow:#x}", "ldur x8, [x22, #-0x10]", "mov w9, #0x18",
                 "madd x8, x21, x9, x8", "stp d10, d9, [x8]", "str d8, [x8, #0x10]")
    else:
        # Intel keeps the out-of-line table drop on the cleanup path.
        cell.at(0x76d6e, "mov rbx, rdi")
        cell.at(0x76f0a, "mov r15, rbx", "mov r14, rax", "mov rdi, r15", "add rdi, 0x28", f"call {table:#x}")
        tick.at(0x195565, "lea r14, [rdi + 0x20]")
        tick.at(0x19557d, "mov rsi, r14", "mov rdx, rax", "mov rcx, r15", f"call {remove:#x}")
        tick.at(0x1955b5, "lea r13, [rax + 0x18]", "movsd xmm0, qword ptr [rax]",
                "movsd xmm1, qword ptr [rax + 8]", "movsd xmm2, qword ptr [rax + 0x10]",
                "add r12, -0x18", "mov rdi, rbx", f"call {destroy:#x}")
        queue.at(0x195662, "mov r14, rdi")
        queue.at(0x195685, "mov rcx, qword ptr [r14 + 0x20]")
        queue.at(0x195720, f"call {grow:#x}")
        queue.at(0x19572e, "lea rcx, [r15 + r15*2]", "movq qword ptr [rax + rcx*8], xmm2",
                 "movsd xmm1, qword ptr [rbp - 0x38]", "movsd qword ptr [rax + rcx*8 + 8], xmm1",
                 "movsd xmm0, qword ptr [rbp - 0x40]", "movsd qword ptr [rax + rcx*8 + 0x10], xmm0")
    print(f"{image.arch}: obstacle +32, stride 24, single drop {table:#x}, "
          f"shared remove {remove:#x} (3), grow {grow:#x} (4)")

    # Both branches retain the Vec produced by calculate_function. The same
    # 24-byte header then goes to the setter. The two closure names alias.
    retain, = {named(name, 2) for name in sorted(RETAIN)}
    calc, setter, event = map(named, (CALC, SET, EVENT))
    remote = body(REMOTE + "::handle_server_remote_event")
    put = body(SET)
    bucket = drop(f"(u32, {STATE})")
    if image.arch == "arm64":
        remote.at(0x92034, "add x8, sp, #0x10")
        remote.at(0x9204c, f"bl #{calc:#x}", "add x0, sp, #0x10", "tbz w24, #0, #0x93718",
                  "sub x1, x29, #0xc0", "sub x2, x29, #0xc8", f"bl #{retain:#x}", "b #0x93724")
        remote.at(0x93718, "sub x1, x29, #0xc8", "sub x2, x29, #0xc0", f"bl #{retain:#x}",
                  "ldr q0, [sp, #0x10]", "str q0, [sp, #0x80]", "ldr x8, [sp, #0x20]",
                  "str x8, [sp, #0x90]", "add x0, x21, #0x18", "add x2, sp, #0x80",
                  "mov x1, x20", f"bl #{setter:#x}")
        put.at(0xa0d9c, "mov x19, x2")
        put.at(0xa0e08, "mov w11, #0x78")
        put.at(0xa0e34, "mneg x14, x14, x11", "add x26, x10, x14", "ldur w14, [x26, #-0x78]",
               "cmp w22, w14", "b.eq #0xa0ed8")
        put.at(0xa0ed8, "ldr x8, [x19]", "cmn x8, #1", "b.eq #0xa0f40",
               "ldr x8, [x19, #0x10]", "cbz x8, #0xa0f40")
        put.at(0xa0ef8, "ldr x9, [x19, #8]", "add x8, x9, x8, lsl #4")
        put.at(0xa0f30, f"bl #{event:#x}")
        put.at(0xa0f40, "mov x22, x26", "ldr x8, [x22, #-0x28]!")
        put.at(0xa0f64, "ldr q0, [x19]", "str q0, [x22]", "ldr x8, [x19, #0x10]", "str x8, [x22, #0x10]")
        bucket.at(0x7ac78, "mov x19, x0", "ldr x8, [x0, #8]")
        bucket.at(0x7acb4, "ldr x8, [x19, #0x50]", "cmn x8, #1")
        bucket.at(0x7ad08, "ldr x0, [x19, #0x58]", "lsl x1, x8, #4")
    else:
        remote.at(0x18ced6, "lea rdi, [rbp - 0x168]")
        remote.at(0x18cef9, f"call {calc:#x}", "lea rdi, [rbp - 0x168]", "test r12b, 1", "je 0x18e9ad",
                  "lea rsi, [rbp - 0x1a8]", "lea rdx, [rbp - 0x1a0]", f"call {retain:#x}", "jmp 0x18e9c0")
        remote.at(0x18e9ad, "lea rsi, [rbp - 0x1a0]", "lea rdx, [rbp - 0x1a8]", f"call {retain:#x}",
                  "mov rax, qword ptr [rbp - 0x158]", "mov qword ptr [rbp - 0xb0], rax",
                  "mov rax, qword ptr [rbp - 0x168]", "mov rcx, qword ptr [rbp - 0x160]",
                  "mov qword ptr [rbp - 0xb8], rcx", "mov qword ptr [rbp - 0xc0], rax",
                  "lea rdx, [rbp - 0xc0]", "mov rdi, r13", "mov esi, r14d", f"call {setter:#x}")
        put.at(0x13f441, "mov rbx, rdx")
        put.at(0x13f4e6, "mov r12, rbx")
        put.at(0x13f4f6, "imul rbx, rdi, 0x78", "mov edi, dword ptr [rbp - 0x30]",
               "cmp edi, dword ptr [r15 + rbx - 0x78]", "je 0x13f59b")
        put.at(0x13f59b, "cmp qword ptr [r12], -1", "je 0x13f60f",
               "mov rax, qword ptr [r12 + 0x10]", "test rax, rax", "je 0x13f60f")
        put.at(0x13f5bb, "mov rcx, qword ptr [r12 + 8]", "shl rax, 4")
        put.at(0x13f606, f"call {event:#x}")
        put.at(0x13f60f, "add r15, rbx", "lea rbx, [r15 - 0x28]")
        put.at(0x13f637, "mov rax, qword ptr [r12 + 0x10]", "mov qword ptr [rbx + 0x10], rax",
               "mov rax, qword ptr [r12]", "mov rcx, qword ptr [r12 + 8]",
               "mov qword ptr [rbx + 8], rcx", "mov qword ptr [rbx], rax")
        option = named(f"core::ptr::drop_glue::<core::option::Option<alloc::vec::Vec<{POINT}>>>")
        for pc in (0x13f731, 0x13f76a):
            put.at(pc, "mov rdi, rbx", f"call {option:#x}")
        bucket.at(0xa6c26, "mov rbx, rdi", "mov rsi, qword ptr [rdi + 8]")
        bucket.at(0xa6c7e, "mov rsi, qword ptr [rbx + 0x50]", "cmp rsi, -1")
        bucket.at(0xa6c8d, "mov rdi, qword ptr [rbx + 0x58]", "shl rsi, 4")
        print(f"{image.arch}: typed Option<Vec<{POINT}>> cleanup {option:#x} at two unwind sites")

    # A bucket is 120 bytes. Its value begins at +8. Cross-check +80 by
    # observing the bare FunctionState drop at +72 in both emitted copies.
    starts = image.names[f"core::ptr::drop_glue::<{STATE}>"]
    if image.arch == "arm64":
        require(starts == {0x9bfe8, 0xa966c}, "arm64: FunctionState drop copies")
        for start, capacity, data in ((0x9bfe8, 0x9c030, 0x9c084), (0xa966c, 0xa96c4, 0xa96d0)):
            fn = Body(start, image.span(start), image.arch)
            fn.at(start + 12, "mov x19, x0", "ldr x8, [x0]")
            fn.at(capacity, "ldr x8, [x19, #0x48]")
            fn.at(data, "ldr x0, [x19, #0x50]", "lsl x1, x8, #4", "mov w2, #8")
    else:
        require(starts == {0x107ba0, 0x1340e0}, "x86_64: FunctionState drop copies")
        for start in starts:
            fn = Body(start, image.span(start))
            fn.at(start + 6, "mov rbx, rdi", "mov rsi, qword ptr [rdi]")
            fn.at(start + 0x5d, "mov rsi, qword ptr [rbx + 0x48]")
            fn.at(start + 0x6c, "mov rdi, qword ptr [rbx + 0x50]", "shl rsi, 4", "mov edx, 8")
    print(f"{image.arch}: {calc:#x} -> {retain:#x} (two sites) -> {setter:#x}, "
          "bucket +80, FunctionState +72, stride 16")


def linux():
    elf = Elf(REF / "game/libgraphwarrust.so")
    require(fingerprint(elf.data) == expected("linux")["libgraphwarrust.so"], "wrong Linux reference")
    rel = elf.relative_relocs()
    eh = elf.sec(".eh_frame")
    sizes = dict(parse_eh_frame(elf.read(eh["addr"], eh["size"]), eh["addr"]))

    def body(start):
        return Body(start, elf.read(start, sizes[start]))

    chat = body(0x4d2600)
    chat.at(0x4d2712, "lea rdi, [rbp + 0x140]")
    chat.indirect(0x4d2719, 0x9bbde8, 0x460de0, rel)
    chat.at(0x4d2724, "mov rax, qword ptr [rbp + 0x148]", "imul rcx, rbx, 0x38")
    chat.at(0x4d275c, "inc rbx", "mov qword ptr [rbp + 0x150], rbx")
    print("Linux: chat +320, stride 56, grow 0x460de0")

    queue = body(0x3f20f0)
    queue.at(0x3f2100, "movsd qword ptr [rsp + 8], xmm0", "mov r15, rsi", "mov r14, rdi")
    queue.at(0x3f2128, "mov rcx, qword ptr [r14 + 0x20]")
    queue.at(0x3f224b, "movups xmm1, xmmword ptr [r15]")
    queue.indirect(0x3f2262, 0x9bb2a0, 0x460ad0, rel)
    queue.at(0x3f2271, "lea rcx, [r15 + r15*2]", "movups xmmword ptr [rax + rcx*8], xmm1",
             "movsd xmm0, qword ptr [rsp + 8]", "movsd qword ptr [rax + rcx*8 + 0x10], xmm0")
    tick = body(0x3f1d30)
    tick.at(0x3f1d5d, "lea r14, [rdi + 0x20]")
    tick.at(0x3f1d77, "mov rsi, r14", "mov rdx, rax", "mov rcx, r15", "call 0x4863a0")
    tick.at(0x3f1db0, "mov rax, qword ptr [r14 + rbp + 0x10]", "mov qword ptr [rsp + 0x20], rax",
            "movups xmm0, xmmword ptr [r14 + rbp]", "movaps xmmword ptr [rsp + 0x10], xmm0",
            "movsd xmm0, qword ptr [rsp + 0x20]", "mov rdi, rbx", "mov rsi, r15",
            "call 0x3f1b30", "add rbp, 0x18", "cmp r13, rbp", "jne 0x3f1db0")
    print("Linux: obstacle +32, stride 24, 16+8 bytes, 0x3f1d80 -> 0x4863a0, 0x3f1dd0 -> 0x3f1b30")

    remote = body(0x3e2830)
    remote.at(0x3e2d11, "lea rdi, [rsp + 0x10]")
    remote.indirect(0x3e2d35, 0x9bac98, 0x3c2530, rel)
    remote.at(0x3e2d3b, "lea rdi, [rsp + 0x10]", "test r15b, 1", "je 0x3e449a",
              "lea rsi, [rsp + 0xf0]", "lea rdx, [rsp + 0xe8]", "call 0x3cae50", "jmp 0x3e44af")
    remote.at(0x3e449a, "lea rsi, [rsp + 0xe8]", "lea rdx, [rsp + 0xf0]", "call 0x3cae50",
              "mov rax, qword ptr [rsp + 0x20]", "mov qword ptr [rsp + 0x40], rax",
              "movdqu xmm0, xmmword ptr [rsp + 0x10]", "movdqa xmmword ptr [rsp + 0x30], xmm0",
              "lea rdx, [rsp + 0x30]", "mov rdi, r14", "mov esi, dword ptr [rsp + 0x80]", "call 0x456810")
    put = body(0x456810)
    put.at(0x45681e, "mov rbx, rdx")
    put.at(0x456891, "movabs r8, 0x7fffffffffffffff")
    put.at(0x4568ed, "imul rbp, rdi, 0x78", "cmp r15d, dword ptr [r14 + rbp - 0x78]", "je 0x45697f")
    put.at(0x45697f, "lea rax, [r8 + 1]", "cmp qword ptr [rbx], rax", "je 0x4569f6",
           "mov rax, qword ptr [rbx + 0x10]", "test rax, rax", "je 0x4569f6")
    put.at(0x4569a2, "mov rcx, qword ptr [rbx + 8]", "shl rax, 4")
    put.at(0x4569b8, "movq xmm0, qword ptr [rcx + rax - 0x10]", "movdqu xmm1, xmmword ptr [rcx]")
    put.indirect(0x4569e1, 0x9bac80, 0x3d3530, rel)
    put.at(0x4569f6, "add r14, rbp", "lea r15, [r14 - 0x28]")
    put.at(0x456a23, "mov rax, qword ptr [rbx + 0x10]", "mov qword ptr [r15 + 0x10], rax",
           "movups xmm0, xmmword ptr [rbx]", "movups xmmword ptr [r15], xmm0")
    print("Linux: 0x3c2530 -> 0x3cae50 (two sites) -> 0x456810, bucket +80, stride 16")


def android():
    elf = ArmElf(REF / "steam/android-2.0.60/libgraphwarrust.so")
    require(fingerprint(elf.data) == (14979192, "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"),
            "wrong Android reference")
    names = defaultdict(list)
    for raw, start, size in elf.symbols():
        if size and start in (0x3aff54, 0x3adf40):
            demangled = subprocess.check_output(["c++filt", "-s", "rust", raw], text=True)
            names[start].append((demangled.strip().rsplit("::h", 1)[0].replace(" ", ""), size))
    require(names[0x3aff54] == [(f"core::ptr::drop_in_place<{SETUP}>", 628)], "setup destructor")
    element = CHAT.replace(" ", "")
    require(names[0x3adf40] == [(f"core::ptr::drop_in_place<alloc::vec::Vec<{element}>>", 172)],
            "chat destructor")
    setup = Body(0x3aff54, elf.read(0x3aff54, 628), "arm64")
    setup.at(0x3b01b4, "add x0, x19, #0x140", "bl #0x3adf40")
    print("Android: chat +320, drop 0x3adf40")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    linux()
    android()
    images = slices()
    require(set(images) == {"x86_64", "arm64"}, "both Mac architectures required")
    for arch, data in images.items():
        mac(Mach(arch, data, extra_crates=(b"",)))


if __name__ == "__main__":
    main()
