#!/usr/bin/env python3
"""Read-only Linux 2.0.60 lifecycle checks. No engine, callbacks, or signals."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from struct import iter_unpack
from subprocess import PIPE, Popen, run

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_REG_RIP, X86_OP_MEM
from host_exit import HOST, LIB, PINS, require
from v3_gap_b3_signal_handler import Elf64Image

MD = Cs(CS_ARCH_X86, CS_MODE_64)
MD.detail = True


def xrefs(img, targets):
    # Include both RIP comments and direct branches. Verify each candidate
    # independently with Capstone. Scope: objdump's executable sections.
    names = "|".join(f"{t:x}" for t in targets)
    result = {t: [] for t in targets}
    with Popen(
        ["objdump", "-d", "-z", "--no-show-raw-insn", "-M", "intel", img.path],
        stdout=PIPE,
    ) as dump:
        matches = run(
            ["grep", "-E", rf"\b({names})\b"],
            stdin=dump.stdout,
            stdout=PIPE,
            text=True,
            check=True,
        )
        require(dump.wait() == 0, "objdump")
    for line in matches.stdout.splitlines():
        pc = int(line.split(":")[0], 16)
        ins = next(MD.disasm(img.read_va(pc, 15), pc, 1))
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                dst = pc + ins.size + op.mem.disp
            elif ins.mnemonic in ("call", "jmp") and ins.op_str.startswith("0x"):
                dst = op.imm
            else:
                continue
            if dst in result:
                result[dst].append(pc)
    return result


def check_refs(lib, host):
    # Positive checks before drawing any negative conclusion.
    require(
        lib[0x9BAC98] == [0x3C30C1, 0x3E2D35] and 0x149BEA7 in host[0x4079D0],
        "positive controls",
    )
    require(lib[0x9BA7C0] == [0x3A2E32] and lib[0x4B9490] == [0x3A2E2B], "ready")
    require(lib[0x9C3918] == [0x894850, 0x8B98EB], "exit flag writers")
    require(
        host[0x408260] == [0x15A09A5, 0x15A09C9]
        and host[0x49FFCE0] == [0x408260, 0x38D18CF],
        "host signal",
    )
    require(
        host[0x408320] == [0x149B122]
        and host[0x49FFE68] == [0x408320, 0x38D08F7, 0x38D0A42],
        "host sigaction",
    )


def check_boundaries(lib, host, rel):
    for slot, target in (
        (0x9BAC98, 0x3C2530),
        (0x9BB738, 0x8B8FE0),
        (0x9BB850, 0x894850),
        (0x9BB878, 0x8DBC30),
        (0x9BB720, 0x8B9870),
        (0x9BA6B0, 0x9C18F0),
        (0x9BF388, 0x8BDA70),
        (0x9BB718, 0x9C3920),
    ):
        require(rel[slot] == target, hex(slot))

    def expect(img, start, expected):
        parts = expected.split("; ")
        got = [
            (m + " " + s).rstrip()
            for _, _, m, s in MD.disasm_lite(
                img.read_va(start, 15 * len(parts)), start, len(parts)
            )
        ]
        require(got == parts, f"{start:#x}: {got}")

    expect(lib, 0x4360DC, "lea rcx, [rip - 0xc3]; mov qword ptr [rax + 0x10], rcx")
    expect(lib, 0x436107, "lea rax, [rip + 0x132]; mov qword ptr [rbx + 0x18], rax")
    # The last resolver result goes to interface +0x578 and the interface to
    # binding +0x20. The Core level uses binding +0x598.
    name = b"register_main_loop_callbacks\x00"
    require(lib.read_va(0x1B6A27, len(name)) == name, "callback registration symbol")
    expect(
        lib,
        0x8D3CD3,
        "lea r12, [rsp + 0x23d8]; mov rdi, r12; mov qword ptr [rsp + 0xd0], r13; mov rsi, r13; call 0x8d0950",
    )
    expect(
        lib, 0x8D1B9F, "lea rdi, [rip - 0x71b17f]; call r14; test rax, rax; je 0x8d36bd"
    )
    expect(lib, 0x8D2571, "mov qword ptr [rbx + 0x578], rax; mov rax, rbx")
    expect(
        lib,
        0x8D3EC9,
        "lea rdi, [rsp + 0x1e0]; lea rsi, [rsp + 0x23d8]; mov rbx, qword ptr [rip + 0xe6758]; mov edx, 0x580; call rbx",
    )
    expect(lib, 0x8D4261, "mov r14, qword ptr [rip + 0xe6448]")
    expect(
        lib,
        0x8D4278,
        "lea rsi, [rsp + 0x1c0]; mov edx, 0x14f0; mov rdi, r14; call qword ptr [rip + 0xe63aa]",
    )
    expect(lib, 0x8B9282, "mov r12, qword ptr [rip + 0x101427]")
    expect(
        lib,
        0x8B929A,
        "mov rdi, qword ptr [r13]; add r13, 8; mov rsi, r13; call qword ptr [r12 + 0x598]",
    )
    expect(lib, 0x436020, "push rax; call qword ptr [rip + 0x585829]; pop rax; ret")
    expect(lib, 0x894850, "mov byte ptr [rip + 0x12f0c1], 1; ret")
    expect(
        lib,
        0x436247,
        "mov edi, esi; call qword ptr [rip + 0x585629]; test al, al; jne 0x436274",
    )
    expect(lib, 0x8DBC38, "cmp edi, 4; jae 0x8dbc44; mov eax, edi; add rsp, 0x18; ret")
    expect(
        lib,
        0x436274,
        "movzx edi, al; call qword ptr [rip + 0x5854a3]; add rsp, 8; pop rbx; pop r14; ret",
    )
    expect(
        lib,
        0x436253,
        "mov rcx, qword ptr [rip + 0x5854be]; mov byte ptr [rcx], 0; mov esi, 0x20; mov edx, 8; mov rdi, rbx; mov ebx, eax; call qword ptr [rip + 0x58432e]; mov eax, ebx",
    )
    expect(
        lib,
        0x8B9897,
        "movzx ebx, dil; mov ebp, edi; mov edi, ebx; call qword ptr [rip + 0x105ae3]; test bpl, bpl; je 0x8b98b3; cmp ebx, 1",
    )
    expect(lib, 0x8B98EB, "mov byte ptr [rip + 0x10a026], 0")
    expect(
        lib,
        0x3A2E2B,
        "lea rbx, [rip + 0x11665e]; mov r14, qword ptr [rip + 0x617987]; "
        "mov edi, 0xa; mov rsi, rbx; call r14; mov edi, 0xc; mov rsi, rbx; call r14; call 0x4b8bd0",
    )
    expect(host, 0x149B11D, "mov edi, 2; call 0x408320")
    expect(host, 0x15A099B, "mov esi, 1; mov edi, 0xd; call 0x408260")
    expect(
        host,
        0x15A09B6,
        "mov r13, rax; call 0x4083b0; mov rsi, r13; mov edi, 0xd; mov r12, rax; call 0x408260",
    )
    expect(
        host,
        0x38D18CA,
        "push 0xd; pop rdi; xor esi, esi; call qword ptr [rip + 0x112e40b]",
    )
    # Sigaction argument originates in a stack slot. These anchors don't
    # prove a complete host call graph or constrain external libraries.
    expect(host, 0x38D0471, "push 0x11; pop rsi")
    expect(
        host, 0x38D048B, "mov dword ptr [rsp + 0x30], esi; test esi, esi; je 0x38d0c0f"
    )
    expect(host, 0x38D0530, "mov r13d, dword ptr [rsp + 0x30]")
    expect(host, 0x38D0687, "mov dword ptr [rsp + 0x30], r13d")
    expect(
        host,
        0x38D08EE,
        "mov edi, dword ptr [rsp + 0x30]; xor esi, esi; mov rdx, r13; call qword ptr [rip + 0x112f56b]",
    )
    expect(
        host,
        0x38D0A36,
        "mov edi, dword ptr [rsp + 0x30]; lea rsi, [rsp + 0x1b0]; call qword ptr [rip + 0x112f420]",
    )


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    lib, host = [Elf64Image(Path(".reference/game") / f) for f in (LIB, HOST)]
    for obj in lib, host:
        require(sha256(obj.data).hexdigest() == PINS[obj.path.name], obj.path.name)
    rel, ext = lib.parse_rela()
    _, hs = host.parse_rela()
    require(
        ext[0x9BA7C0] == hs[0x49FFCE0] == "signal" and hs[0x49FFE68] == "sigaction",
        "signal GOT",
    )
    require(
        "sigaction" not in ext.values() and ext[0x9BA638] == "memcpy", "Linux imports"
    )
    sec = lib.secs[".dynamic"]
    tags = {t for t, _ in iter_unpack("<QQ", lib.read_va(sec["addr"], sec["size"]))}
    require(
        25 in tags and tags.isdisjoint({13, 26, 28}),
        "DT_INIT_ARRAY and no DT_FINI{,_ARRAY,_ARRAYSZ}",
    )
    lx = xrefs(lib, [0x9BAC98, 0x9BA7C0, 0x4B9490, 0x9C3918])
    hx = xrefs(host, [0x4079D0, 0x408260, 0x408320, 0x49FFCE0, 0x49FFE68])
    check_refs(lx, hx)
    check_boundaries(lib, host, rel)
    print(
        "Pinned library and host. Main-loop and level teardown anchors, six host references."
    )
    if args.negative:
        cases = 0
        for bad in (
            ({**lx, 0x9BAC98: []}, hx),
            ({**lx, 0x9BA7C0: [0x3A2E32, 0x436021]}, hx),
            (lx, {**hx, 0x49FFE68: [0x408320]}),
        ):
            try:
                check_refs(*bad)
            except ValueError:
                cases += 1
        for slot in (0x9BB850, 0x9BB720, 0x9BB878, 0x9BA6B0):
            try:
                check_boundaries(lib, host, {**rel, slot: 0})
            except ValueError:
                cases += 1
        require(cases == 7, cases)
        print(
            "Rejected seven altered xref and relocation records; originals remain read-only."
        )


if __name__ == "__main__":
    main()
