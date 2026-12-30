#!/usr/bin/env python3
"""Check the LifeInfo pending-death scan in both supplied macOS 2.0.60 slices.

All addresses are per-slice VAs. The checks use only static code and tables.
"""

import argparse
import struct

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64, Cs

from itch_reference import require
from macos_symbols import Mach, slices

HANDLER = "<graphwarrust::graphwar_remote_event_handler::GraphwarRemoteEventHandler>::handle_server_remote_event"
LIFE = "graphwarrust::graphwar_life_manager::GraphwarLifeManager"
TICK = "graphwarrust::graphwar_tick_handler::GraphwarTickHandler"
LOOKUP = "<graphwarrust::graphwar_module_container::GraphwarModuleContainer>::get_module_wk::"


def read(arch, data):
    image = Mach(arch, data)
    entry = image.one(HANDLER)
    require(f"<{LIFE}>::is_death_queued" not in image.names, "independent query symbol")
    names = (LOOKUP + f"<{LIFE}>", LOOKUP + f"<{TICK}>", f"<{LIFE}>::set_alive")
    targets = tuple(map(image.one, names))
    if arch == "arm64":
        cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        table = [0x91C28 + 4 * x for x in struct.unpack_from("<70H", data, 0x52E4D6)]
    else:
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        table = [0x1905C0 + x for x in struct.unpack_from("<70i", data, 0x1905C0)]
    code = {
        i.address: (i.size, f"{i.mnemonic} {i.op_str}".strip())
        for i in cs.disasm(image.span(entry), entry)
    }
    return (entry, *targets), table, code


def verify(arm, sites, table, code):
    entry, life, clock, set_alive = sites

    def block(pc, *ops):
        for expected in ops:
            size, actual = code[pc]
            require(actual == expected, f"{pc:#x}: expected {expected}, got {actual}")
            pc += size
        return pc

    # The sign-bit tag is biased by two. Tag 28 also gets LifeManager.
    start = 0x92ACC if arm else 0x18DC5D
    require(table[27 - 2] == start and table.count(start) == 1, "LifeInfo dispatch")
    if arm:
        require(entry == 0x91BBC, "arm64 handler")
        block(
            entry + 0x28,
            "mov x19, x0",
            "ldr x8, [x0]",
            "eor x9, x8, #0x8000000000000000",
            "mov w10, #0x3e",
            "cmp x8, #0",
            "csel x8, x9, x10, mi",
            "sub x25, x8, #2",
            "cmp x25, #0x45",
            "b.hi #0x934b4",
            "mov x26, #0xd",
            "movk x26, #0x8000, lsl #48",
            "adrp x9, #0x52e000",
            "add x9, x9, #0x4d6",
            "adr x10, #0x91c28",
            "ldrh w11, [x9, x25, lsl #1]",
            "add x10, x10, x11, lsl #2",
            "br x10",
        )
        # The vector test filters eight control bytes, never eight entity IDs.
        pc = block(
            start,
            "ldr w20, [x19, #8]",
            "ldrb w21, [x19, #0xc]",
            "mov x22, x2",
            "mov x0, x2",
            f"bl #{life:#x}",
            "cbz x0, #0x93ca4",
            "str x0, [sp, #0x10]",
            "ldr x9, [x0, #0x10]",
            "mov x8, #0x7fffffffffffffff",
            "cmp x9, x8",
            "b.hs #0x93ed8",
            "mov x8, x22",
            "add x10, x9, #1",
            "str x10, [x0, #0x10]",
            "ldr x10, [x0, #0x48]",
            "cbz x10, #0x93640",
            "ldr x11, [x0, #0x30]",
            "mov x12, x11",
            "ldr d0, [x12], #8",
            "cmge v0.8b, v0.8b, #0",
            "fmov x13, d0",
            "and x13, x13, #0x8080808080808080",
            "b #0x92b38",
            "sub x14, x13, #1",
            "and x13, x14, x13",
            "sub x10, x10, #1",
            "cbz x10, #0x93640",
            "cbnz x13, #0x92b54",
            "ldr d0, [x12], #8",
            "cmge v0.8b, v0.8b, #0",
            "fmov x13, d0",
            "sub x11, x11, #0x100",
            "and x13, x13, #0x8080808080808080",
            "cbz x13, #0x92b3c",
            "rbit x14, x13",
            "clz x14, x14",
            "lsl x14, x14, #2",
            "and x14, x14, #0x1e0",
            "sub x15, x11, x14",
            "ldur x14, [x15, #-8]",
            "cbz x14, #0x92b28",
            "ldur x15, [x15, #-0x10]",
        )
        # Peel len % 4 elements before the four independently short-circuited lanes.
        pc = block(
            pc,
            "lsl x16, x14, #2",
            "sub x17, x16, #4",
            "mvn w14, w17",
            "tst x14, #0xc",
            "b.ne #0x92b90",
            "mov x14, x15",
            "b #0x92bb8",
            "lsr w14, w17, #2",
            "add w14, w14, #1",
            "and x14, x14, #3",
            "neg x1, x14",
            "mov x14, x15",
            "ldr w2, [x14], #4",
            "cmp w2, w20",
            "b.eq #0x93570",
            "adds x1, x1, #1",
            "b.lo #0x92ba4",
            "add x15, x15, x16",
            "cmp x17, #0xc",
            "b.lo #0x92b28",
        )
        require(pc == 0x92BC4, "arm64 main loop")
        for offset in ("", ", #4", ", #8", ", #0xc"):
            pc = block(pc, f"ldr w16, [x14{offset}]", "cmp w16, w20", "b.eq #0x93570")
        block(pc, "add x14, x14, #0x10", "cmp x14, x15", "b.ne #0x92bc4", "b #0x92b28")
        block(0x93570, "str x9, [x0, #0x10]", "b #0x936b4")
        block(
            0x93640,
            "str x9, [x0, #0x10]",
            "mov x0, x8",
            f"bl #{clock:#x}",
            "mov x22, x0",
            "cbz x0, #0x9425c",
            "str x22, [sp, #0x80]",
            "ldr x8, [x22, #0x10]",
            "cbnz x8, #0x9426c",
            "ldr x23, [sp, #0x10]",
            "ldr x8, [x23, #0x10]",
            "cbnz x8, #0x94278",
            "ldr w4, [x22, #0x58]",
            "mov x8, #-1",
            "str x8, [x23, #0x10]",
            "add x0, x23, #0x18",
            "eor w3, w21, #1",
            "mov x1, x20",
            "mov x2, x21",
            f"bl #{set_alive:#x}",
        )
        block(0x936B4, "ldr x8, [x0]", "subs x8, x8, #1", "str x8, [x0]", "b.ne #0x938a4")
    else:
        require(entry == 0x18C970, "Intel handler")
        block(
            entry + 0x14,
            "mov rbx, rdi",
            "movabs r12, 0x7fffffffffffffff",
            "mov rax, qword ptr [rdi]",
            "lea rcx, [r12 + 1]",
            "xor rcx, rax",
            "test rax, rax",
            "mov eax, 0x3e",
            "cmovs rax, rcx",
            "lea r13, [rax - 2]",
            "cmp r13, 0x45",
            "mov qword ptr [rbp - 0xd8], r13",
            "ja 0x18e6e8",
            "lea rcx, [rip + 0x3bfc]",
            "movsxd rdi, dword ptr [rcx + r13*4]",
            "add rdi, rcx",
            "jmp rdi",
        )
        # PMOVMSKB extracts 16 occupancy bits. The selected bucket has a 32-byte stride.
        pc = block(
            start,
            "mov r14d, dword ptr [rbx + 8]",
            "movzx eax, byte ptr [rbx + 0xc]",
            "mov byte ptr [rbp - 0x40], al",
            "mov r15, rdx",
            "mov rdi, rdx",
            f"call {life:#x}",
            "test rax, rax",
            "je 0x18f29a",
            "mov qword ptr [rbp - 0x168], rax",
            "mov rcx, qword ptr [rax + 0x10]",
            "cmp rcx, r12",
            "jae 0x18f4cb",
            "mov rdi, r15",
            "lea rdx, [rcx + 1]",
            "mov qword ptr [rax + 0x10], rdx",
            "mov rdx, qword ptr [rax + 0x48]",
            "test rdx, rdx",
            "je 0x18e845",
            "mov rsi, qword ptr [rax + 0x30]",
            "movdqa xmm0, xmmword ptr [rsi]",
            "pmovmskb r9d, xmm0",
            "not r9d",
            "lea r8, [rsi + 0x10]",
            "jmp 0x18dcce",
            "lea r9d, [r10 - 1]",
            "and r9d, r10d",
            "dec rdx",
            "je 0x18e845",
            "test r9w, r9w",
            "jne 0x18dcfe",
            "nop word ptr cs:[rax + rax]",
            "nop",
            "movdqa xmm0, xmmword ptr [r8]",
            "add rsi, -0x200",
            "add r8, 0x10",
            "pmovmskb r9d, xmm0",
            "xor r9d, 0xffff",
            "je 0x18dce0",
            "mov r10d, r9d",
            "tzcnt r9d, r10d",
            "shl r9d, 5",
            "mov r11, rsi",
            "sub r11, r9",
            "mov r9, qword ptr [r11 - 8]",
            "test r9, r9",
            "je 0x18dcbe",
            "mov r11, qword ptr [r11 - 0x10]",
            "shl r9, 2",
            "xor r15d, r15d",
            "nop word ptr cs:[rax + rax]",
            "nop",
        )
        require(pc == 0x18DD30, "Intel ID loop")
        block(
            pc,
            "cmp dword ptr [r11 + r15], r14d",
            "je 0x18e80b",
            "add r15, 4",
            "cmp r9, r15",
            "jne 0x18dd30",
            "jmp 0x18dcbe",
        )
        block(0x18E80B, "mov qword ptr [rax + 0x10], rcx", "jmp 0x18e8be")
        block(
            0x18E845,
            "mov qword ptr [rax + 0x10], rcx",
            f"call {clock:#x}",
            "mov r15, rax",
            "test rax, rax",
            "je 0x18f8b2",
            "mov qword ptr [rbp - 0xc0], r15",
            "cmp qword ptr [r15 + 0x10], 0",
            "jne 0x18f8c0",
            "mov r13, qword ptr [rbp - 0x168]",
            "cmp qword ptr [r13 + 0x10], 0",
            "jne 0x18f8c9",
            "mov r8d, dword ptr [r15 + 0x58]",
            "movzx eax, byte ptr [rbp - 0x40]",
            "movzx edx, al",
            "xor al, 1",
            "movzx ecx, al",
            "mov qword ptr [r13 + 0x10], 0xffffffffffffffff",
            "lea rdi, [r13 + 0x18]",
            "mov esi, r14d",
            f"call {set_alive:#x}",
        )
        block(0x18E8BE, "dec qword ptr [rax]", "jne 0x18eb7b")


def negatives(arm, sites, table, code):
    other = table.copy()
    other[25], other[26] = other[26], other[25]
    try:
        verify(arm, sites, other, code)
    except ValueError as exc:
        require(str(exc) == "LifeInfo dispatch", "wrong dispatch rejection")
    else:
        raise ValueError("accepted swapped LifeInfo and LifeQueuedDeath")

    changes = (
        {
            0x92ACC: "ldr w20, [x19, #0xc]",
            0x92B08: "cbz x10, #0x93570",
            0x92B6C: "cbz x14, #0x93640",
            0x92BA4: "ldr w2, [x14], #8",
            0x92BAC: "b.eq #0x92b28",
            0x92BD0: "ldr w16, [x14, #8]",
            0x92BE4: "b.eq #0x93640",
            0x92BF4: "add x14, x14, #8",
            0x93574: "b #0x93644",
            0x93688: "bl #0x36498",
        }
        if arm
        else {
            0x18DC5D: "mov r14d, dword ptr [rbx + 0xc]",
            0x18DCA2: "je 0x18e80b",
            0x18DD17: "je 0x18e845",
            0x18DD30: "cmp dword ptr [r11 + r15], r15d",
            0x18DD34: "je 0x18dcbe",
            0x18DD3A: "add r15, 8",
            0x18DD41: "jne 0x18dd34",
            0x18E80F: "jmp 0x18e849",
            0x18E89D: "call 0x855f0",
        }
    )
    for pc, replacement in changes.items():
        trial = {**code, pc: (code[pc][0], replacement)}
        try:
            verify(arm, sites, table, trial)
        except ValueError as exc:
            require(str(exc).startswith(f"{pc:#x}:"), f"wrong rejection at {pc:#x}")
        else:
            raise ValueError(f"accepted altered operand at {pc:#x}")
    return len(changes) + 1


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--negative", action="store_true")
    opts = cli.parse_args()
    for arch, data in slices().items():
        sites, table, code = read(arch, data)
        arm = arch == "arm64"
        verify(arm, sites, table, code)
        print(
            arch,
            f"LifeInfo {table[25]:#x}, scalar early exit, {4 if arm else 1} IDs per full loop, set_alive {sites[3]:#x} on miss",
        )
        if opts.negative:
            print(arch, "rejected", negatives(arm, sites, table, code), "decoded controls")


if __name__ == "__main__":
    main()
