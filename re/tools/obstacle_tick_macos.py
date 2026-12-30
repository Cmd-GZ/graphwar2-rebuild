#!/usr/bin/env python3
"""Check both 2.0.60 Apple desktop Tick keys at the caller and callee boundaries."""

import argparse

from capstone import (
    Cs,
    CS_ARCH_ARM64,
    CS_ARCH_X86,
    CS_MODE_64,
    CS_MODE_ARM,
    CS_GRP_CALL,
    CS_GRP_JUMP,
    CS_GRP_RET,
)

from itch_reference import require
from macos_symbols import Mach, slices

MANAGER = "<graphwarrust::graphwar_obstacle_manager::GraphwarObstacleManager>::"
HASH = "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&u32>"
CIRCLES = "alloc::vec::Vec<(vector2d::Vector2D<f64>, f64)>"
REMOVE = (
    f"<hashbrown::raw::RawTable<(u32, {CIRCLES})>>::remove_entry::"
    f"<hashbrown::map::equivalent_key<u32, u32, {CIRCLES}>::{{closure#0}}>"
)


def read(arch, data):
    m = Mach(arch, data, extra_crates=(b"hashbrown", b"BuildHasher"))
    names = [MANAGER + "handle_tick_event", HASH, REMOVE, MANAGER + "destroy_obstacle"]
    sites = tuple(map(m.one, names))
    aliases = {n for n, v in m.names.items() if sites[2] in v}
    # Do not assign the shared erasure function to obstacles by its name alone.
    require(
        len(aliases) == 3
        and REMOVE in aliases
        and all(
            n.startswith("<hashbrown::raw::RawTable<(u32, alloc::vec::Vec<")
            and ">>::remove_entry::" in n
            for n in aliases
        ),
        "unexpected remove aliases",
    )
    arm = arch == "arm64"
    cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    # Check that the callee dereferences the incoming argument, not a replacement.
    kept = (
        [(0x98FC0, {"w1", "x1"}), (0x114340, {"w1", "x1"}), (0x7947C, {"w2", "x2"})]
        if arm
        else [
            (0x195551, {"rsi", "esi", "si", "sil"}),
            (0x137456, {"rsi", "esi", "si", "sil"}),
            (0xA56D6, {"rcx", "ecx", "cx", "ch", "cl"}),
        ]
    )
    for base, (stop, aliases) in zip(sites[:3], kept, strict=True):
        pos = base
        for ins in cs.disasm(m.span(base)[: stop - base], base):
            require(
                not {CS_GRP_CALL, CS_GRP_JUMP, CS_GRP_RET}.intersection(ins.groups),
                f"{pos:#x}: interrupted prefix",
            )
            writes = {ins.reg_name(n) for n in ins.regs_access()[1]}
            require(not writes.intersection(aliases), f"{pos:#x}: key pointer replaced")
            pos += ins.size
        require(pos == stop, "prefix not fully disassembled")
    code = {}
    for base in sites[:3]:
        for ins in cs.disasm(m.span(base), base):
            code[ins.address] = ins.size, f"{ins.mnemonic} {ins.op_str}".strip()
    return sites, code


def verify(arm, sites, code):
    def block(pc, *ops):
        for op in ops:
            size, actual = code[pc]
            require(actual == op, f"{pc:#x}: expected {op}, found {actual}")
            pc += size

    tick, hash_one, remove, dig = sites
    if arm:
        require(sites == (0x98FA8, 0x114300, 0x7946C, 0x98DF4), "arm64 targets")
        block(
            tick + 0x18,
            "ldr x8, [x1]",
            "mov x9, #-0x8000000000000000",
            "cmp x8, x9",
            "b.ne #0x9906c",
            "mov x19, x0",
            "ldr w8, [x1, #8]",
            "str w8, [sp, #0xc]",
            "add x0, x0, #0x40",
            "add x1, sp, #0xc",
            f"bl #{hash_one:#x}",
            "mov x1, x0",
            "add x8, sp, #0x10",
            "add x0, x19, #0x20",
            "add x2, sp, #0xc",
            f"bl #{remove:#x}",
            "ldr x21, [sp, #0x18]",
            "cmn x21, #1",
            "b.eq #0x99054",
            "ldp x20, x8, [sp, #0x20]",
            "add x8, x8, x8, lsl #1",
            "lsl x22, x8, #3",
            "mov x8, x20",
            "cbz x22, #0x9903c",
            "add x23, x8, #0x18",
            "ldp d0, d1, [x8]",
            "sub x22, x22, #0x18",
            "ldr d2, [x8, #0x10]",
            "mov x0, x19",
            f"bl #{dig:#x}",
            "mov x8, x23",
            "b #0x99018",
        )
        block(0x114340, "ldr w8, [x1]")
        block(0x7947C, "ldr w12, [x2]")
    else:
        require(sites == (0x195540, 0x137410, 0xA56B0, 0x195360), "x86_64 targets")
        block(
            tick + 0x11,
            "xor eax, eax",
            "cmp rax, qword ptr [rsi]",
            "jno 0x195601",
            "mov rbx, rdi",
            "mov eax, dword ptr [rsi + 8]",
            "mov dword ptr [rbp - 0x2c], eax",
            "lea r14, [rdi + 0x20]",
            "add rdi, 0x40",
            "lea r15, [rbp - 0x2c]",
            "mov rsi, r15",
            f"call {hash_one:#x}",
            "lea rdi, [rbp - 0x50]",
            "mov rsi, r14",
            "mov rdx, rax",
            "mov rcx, r15",
            f"call {remove:#x}",
            "mov r15, qword ptr [rbp - 0x48]",
            "cmp r15, -1",
            "je 0x1955f2",
            "mov r14, qword ptr [rbp - 0x40]",
            "mov rax, qword ptr [rbp - 0x38]",
            "shl rax, 3",
            "lea r12, [rax + rax*2]",
            "mov rax, r14",
            "nop dword ptr [rax + rax]",
            "test r12, r12",
            "je 0x1955d8",
            "lea r13, [rax + 0x18]",
            "movsd xmm0, qword ptr [rax]",
            "movsd xmm1, qword ptr [rax + 8]",
            "movsd xmm2, qword ptr [rax + 0x10]",
            "add r12, -0x18",
            "mov rdi, rbx",
            f"call {dig:#x}",
            "mov rax, r13",
            "jmp 0x1955b0",
        )
        block(0x137456, "mov eax, dword ptr [rsi]")
        block(0xA56D6, "mov ecx, dword ptr [rcx]")


def controls(arm, sites, code):
    changes = (
        {
            0x98FD4: "ldr w8, [x1, #0xc]",
            0x98FD8: "str w8, [sp, #8]",
            0x98FE0: "add x1, x1, #8",
            0x98FF4: "add x2, sp, #8",
            0x114340: "ldr x8, [x1]",
            0x7947C: "ldr w12, [x1]",
            0x99024: "sub x22, x22, #0x10",
        }
        if arm
        else {
            0x19555F: "mov eax, dword ptr [rsi + 0xc]",
            0x195562: "mov dword ptr [rbp - 0x30], eax",
            0x195571: "mov rsi, r14",
            0x195583: "mov rcx, r14",
            0x137456: "mov rax, qword ptr [rsi]",
            0xA56D6: "mov ecx, dword ptr [rdx]",
            0x1955C7: "add r12, -0x10",
        }
    )
    for pc, other in changes.items():
        try:
            verify(arm, sites, {**code, pc: (code[pc][0], other)})
        except ValueError as exc:
            require(str(exc).startswith(f"{pc:#x}:"), f"wrong rejection: {exc}")
        else:
            raise ValueError(f"accepted changed operand at {pc:#x}")
    return len(changes)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    opt = p.parse_args()
    for arch, data in slices().items():
        sites, code = read(arch, data)
        arm = arch == "arm64"
        verify(arm, sites, code)
        print(arch, "Tick, hash, remove, destroy", *(hex(pc) for pc in sites))
        if opt.negative:
            print(
                arch,
                "rejected",
                controls(arm, sites, code),
                "modified decoded operands",
            )


if __name__ == "__main__":
    main()
