#!/usr/bin/env python3
"""Check seven Linux 2.0.60 cleanup FDEs previously cited in other rows.

Only inspect static references and LSDA routes. No native code is run.
"""

import argparse
from functools import cache
from hashlib import sha256
from pathlib import Path
import struct

from addr_probe import Ctx, SO_DEFAULT, ghidra_starts
from fde_dependency_x64 import direct, reachable, slot
import low_fde_sites as low
from low_fde_groups import verify_subjects
from low_fde_sites import req
from low_fde_scope import incoming
from v3_gap_b6_backend_drop import parse_elf_eh_frame, parse_lsda

SUBJECTS = frozenset(
    {0x6D5120, 0x6D5360, 0x6D53B0, 0x6D5980, 0x6DCF80, 0x6DD040, 0x6DD410}
)
# One unwind witness per call. The thread panic path needs two landing pads.
# parent, protected call, pad, cleanup call, destination, argument setup
SITES = (
    (
        0x6D55E0,
        0x6D55EB,
        0x6D5787,
        0x6D5798,
        0x6D5120,
        "mov rdi, qword ptr [rbx + 0x88]/mov rsi, qword ptr [rbx + 0x90]",
    ),
    (
        0x6D55E0,
        0x6D55EB,
        0x6D5787,
        0x6D57AB,
        0x6D5120,
        "mov rdi, qword ptr [rbx + 0x98]/mov rsi, qword ptr [rbx + 0xa0]",
    ),
    (0x6D52D0, 0x6D52D7, 0x6D533A, 0x6D5341, 0x6D5360, "lea rdi, [rbx + 0x10]"),
    (0x6D5840, 0x6D5859, 0x6D58E9, 0x6D58F0, 0x6D53B0, "lea rdi, [rbx + 0x60]"),
    (0x6D55E0, 0x6D55EB, 0x6D5787, 0x6D57DB, 0x6D5980, "lea rdi, [rbx + 0x38]"),
    (0x6D55E0, 0x6D55EB, 0x6D5787, 0x6D5813, 0x6D5980, "lea rdi, [rbx + 0x38]"),
    (
        0x6DD4E0,
        0x6DD4F4,
        0x6DD556,
        0x6DD561,
        0x6DCF80,
        "mov rdi, qword ptr [r15 + 8]/mov rsi, qword ptr [r15 + 0x10]",
    ),
    (0x6DD5E0, 0x6DD6B3, 0x6DD6CD, 0x6DD6D6, 0x6DCF80, "mov rdi, r14/mov rsi, r15"),
    (0x6DD350, 0x6DD35F, 0x6DD3D5, 0x6DD3F2, 0x6DD040, "mov rdi, rbx"),
    (0x6DC080, 0x6DC4BA, 0x6DC57A, 0x6DC582, 0x6DD410, "lea rdi, [rsp + 0x20]"),
    (0x6DC620, 0x6DCA57, 0x6DCB17, 0x6DCB1F, 0x6DD410, "lea rdi, [rsp + 0x20]"),
)


def census(ctx):
    starts = set(ghidra_starts())
    low.validate(ctx, starts)
    by_start = low.cohort(
        Path(low.__file__).resolve().parents[1] / "fixtures/v3_task_f2_hrest_rest.tsv"
    )
    req(SUBJECTS == {s[4] for s in SITES} and SUBJECTS.isdisjoint(starts), "cohort")
    digest = sha256()
    for start in sorted(SUBJECTS):
        end = int(by_start[start]["fde_end"], 16)
        req(ctx.fde_extent(start) == (start, end), f"extent {start:x}")
        digest.update(ctx.read(start, end - start))
    rows, slots = incoming(ctx, SUBJECTS)
    req((0x3C2BC0, 0x3C30C1, "call", 0x9BAC98, 0x3C2530) in rows, "GOT control")
    selected = sorted(r for r in rows if r[-1] in SUBJECTS)
    req(
        not slots
        and selected == sorted((p, a, "call", 0, d) for p, _, _, a, d, _ in SITES),
        "FDE references",
    )
    print(
        f"{len(SUBJECTS)} FDEs, {len(selected)} direct sites, {len({r[0] for r in selected})} parents"
    )
    req(
        digest.hexdigest()
        == "fa976c8a726338e9e67066bca81ef802b6dedc2a1fbebff7b110f148fabb051c",
        "subject bytes",
    )
    print("Bodies SHA-256 in ascending VA order", digest.hexdigest())


def verify(ctx, fdes):
    @cache
    def body(p):
        base, end, _ = fdes[p]
        req((base, end) == ctx.fde_extent(p), f"FDE {p:x}")
        return {i[0]: i for i in low.instructions(ctx, base, end)}

    def ins(pc):
        return body(ctx.owner(pc))[pc]

    def ops(pc, expected):
        for text in expected.split("/"):
            _, n, op, arg = ins(pc)
            req(f"{op} {arg}".rstrip() == text, f"instruction {pc:x}")
            pc += n
        return pc

    def got(pc, target, op="call"):
        i = ins(pc)
        req(i[2] == op and ctx.rel.get(slot(i)) == target, f"target {pc:x}")

    def loc(pc, suffix, line, col):
        s = slot(ins(pc))
        n, y, x = struct.unpack("<QII", ctx.read(s + 8, 16))
        req(
            (y, x) == (line, col) and ctx.read(ctx.rel[s], n).endswith(suffix),
            f"location {pc:x}",
        )

    def landing(p, source, pad, action=0):
        lsda = fdes[p][2]
        table = parse_lsda(ctx.read(lsda, 1024), p, lsda)
        req(
            body(p)[source][2] == "call"
            and [(dst, a) for lo, hi, dst, a in table if lo <= source < hi]
            == [(pad, action)],
            f"landing {source:x}",
        )

    for p, source, pad, pc, target, setup in SITES:
        code = body(p)
        normal = reachable(code, p)
        req(
            pc not in normal and pad not in normal and pc in reachable(code, pad),
            f"cleanup {pc:x}",
        )
        if p == 0x6DD5E0:
            landing(p, 0x6DD617, 0x6DD66D, 5)
            req(
                0x6DD617 in normal and source in reachable(code, 0x6DD66D) - normal,
                "second landing",
            )
        else:
            req(source in normal, f"source {source:x}")
        landing(p, source, pad)
        req(direct(code[pc]) == target and code[pc][2] == "call", f"edge {pc:x}")
        pcs = list(code)
        start = pcs[pcs.index(pc) - len(setup.split("/"))]
        req(ops(start, setup) == pc, f"arguments {pc:x}")

    # Request and thread wrappers use distinct copies of the same nullable pair cleanup.
    copies = []
    for p in (0x6D5120, 0x6DCF80):
        raw = bytearray(ctx.read(p, fdes[p][1] - p))
        ops(p + 5, "test rdi, rdi")
        ops(p + 16, "mov rax, qword ptr [rsi]/test rax, rax")
        ops(p + 27, "call rax/mov rsi, qword ptr [r14 + 8]")
        landing(p, p + 27, p + 62)
        for pc, op in ((p + 50, "jmp"), (p + 81, "call")):
            got(pc, 0x528070, op)
            ops(
                pc - (12 if op == "jmp" else 7),
                "mov rdx, qword ptr [r14 + 0x10]/mov rdi, rbx",
            )
        req(direct(ins(p + 90)) == 0x94B340, "resume")
        for at in (52, 83, 91):
            raw[at : at + 4] = bytes(4)
        copies.append(raw)
    req(len(copies[0]) == 95 and copies[0] == copies[1], "normalized pair")

    # Parent fields on the regular path, then the out-of-line vector cleanup.
    got(0x6D55EB, 0x6BB370)
    loc(0x6BB61A, b"/tiny_http-0.12.0/src/request.rs", 494, 33)
    ops(0x6D55F1, "mov r15, qword ptr [rbx + 0x88]")
    ops(0x6D55FD, "mov r12, qword ptr [rbx + 0x90]")
    ops(0x6D562A, "mov r15, qword ptr [rbx + 0x98]")
    ops(0x6D5636, "mov r12, qword ptr [rbx + 0xa0]")
    for pc in (0x6D5610, 0x6D5649):
        ops(pc, "call rax/mov rsi, qword ptr [r12 + 8]")
        got(pc + 20, 0x528070)
    ops(0x6D56A8, "mov r14, qword ptr [rbx + 0x48]")
    ops(0x6D56B1, "mov r15, qword ptr [rbx + 0x40]/add r15, 0x20")
    ops(0x6D56D0, "add r15, 0x30/dec r14")
    got(0x6D56B9, 0x528070, "mov")
    ops(0x6D56E2, "mov rdi, qword ptr [r15 - 0x18]/mov edx, 1/call r12")
    ops(0x6D56F7, "mov rdi, qword ptr [r15]/mov edx, 1/call r12")
    ops(0x6D5704, "mov rax, qword ptr [rbx + 0x38]")
    ops(0x6D598C, "mov rbx, qword ptr [rdi + 8]/mov r15, qword ptr [rdi + 0x10]")
    ops(0x6D5711, "shl rax, 4/lea rsi, [rax + rax*2]/mov edx, 8")
    got(0x6D571E, 0x528070)
    ops(0x6D5999, "lea r12, [rbx + 0x20]")
    got(0x6D599D, 0x528070, "mov")
    ops(0x6D59B0, "add r12, 0x30/dec r15")
    ops(0x6D59C3, "mov rdi, qword ptr [r12 - 0x18]/mov edx, 1/call r13")
    ops(0x6D59DA, "mov rdi, qword ptr [r12]/mov edx, 1/call r13")
    ops(0x6D59F0, "shl rax, 4/lea rsi, [rax + rax*2]/mov edx, 8")
    got(0x6D5A09, 0x528070, "jmp")

    # Different valid-tag guards, followed by identical deallocation and stream tails.
    loc(0x6D665C, b"/tiny_http-0.12.0/src/lib.rs", 330, 57)
    ops(0x6D67C1, "call 0x6d55e0/lea rdi, [rsp + 0x100]/call 0x6d5840")
    ops(0x6D58C6, "jmp 0x6d52d0")
    ops(0x6D52D7, "call 0x6d0970/lea rdi, [rbx + 0x10]/mov ecx, dword ptr [rbx + 0x38]")
    loc(0x6D0B4B, b"/tiny_http-0.12.0/src/util/sequential.rs", 159, 42)
    ops(0x6D5859, "call 0x6d5530/lea rdi, [rbx + 0x60]/cmp dword ptr [rbx + 0x88], 2")
    for stream, receiver in ((0x6D531A, 0x6D5321), (0x6D5893, 0x6D586B)):
        ops(stream, "call 0x6d5a20")
        ops(receiver, "call 0x6d3f60")
    ops(
        0x6D5360,
        "mov ecx, dword ptr [rdi + 0x28]/lea rdx, [rcx - 1]/xor eax, eax/cmp rcx, 2/"
        "cmovae rax, rdx/test rax, rax/je 0x6d5380/cmp eax, 1/je 0x6d3f60/ret",
    )
    ops(0x6D53B0, "cmp dword ptr [rdi + 0x28], 2/je 0x6d3f60")
    for pc in (0x6D5380, 0x6D53BA):
        ops(
            pc,
            "push rbx/lea rbx, [rdi + 0x28]/mov rsi, qword ptr [rdi + 8]/test rsi, rsi",
        )
        ops(pc + 12, f"je {pc + 28:#x}")
        ops(pc + 14, "mov rdi, qword ptr [rdi]/mov edx, 1")
        got(pc + 22, 0x528070)
        ops(pc + 28, "mov rdi, rbx/pop rbx/jmp 0x6d5a20")
    for pc in (0x6D3F75, 0x6D3FBB, 0x6D3FE8):
        req(ins(pc)[2] == "lock dec", f"receiver {pc:x}")
    for pc in (0x6D5A38, 0x6D5A42, 0x6D5A6D, 0x6D5A7A):
        got(pc, 0x8F4570)
    req(
        slot(ins(0x8F457A)) == 0x9BDE60 and slot(ins(0x6D5A9B)) == 0x9BA980,
        "stream imports",
    )
    rel = ctx.elf.sec(".rela.dyn")
    imports = {
        s: info >> 32
        for s, info, _ in struct.iter_unpack("<QQq", ctx.read(rel["addr"], rel["size"]))
        if (info & 0xFFFFFFFF) == 6
    }
    for s, name in [(0x9BDE60, b"shutdown"), (0x9BA980, b"close")]:
        index = ctx.elf.u32(ctx.elf.sec(".dynsym")["addr"] + 24 * imports[s])
        req(ctx.cstr(ctx.elf.sec(".dynstr")["addr"] + index) == name, "dynamic import")

    # Two tiny_http thread wrappers. The 48-byte packet and the hooks have
    # separate owners. The +0x28 capture of the 64-byte wrapper has another pair.
    for tbl, drop, size, run, worker, entry, first in (
        (0x975C08, 0x6DD190, 72, 0x6DCD60, 0x6D4B80, 0x6DC3FE, 0x6DCF00),
        (0x975C28, 0x6DD0A0, 64, 0x6DCBC0, 0x6D4690, 0x6DC997, 0x6DD4E0),
    ):
        req(
            ins(entry)[2] == "lea"
            and slot(ins(entry)) == tbl
            and ctx.rel[tbl] == drop
            and ctx.rel[tbl + 24] == run,
            "capture",
        )
        req(ctx.read(tbl + 8, 16) == struct.pack("<QQ", size, 8), "layout")
        got(run + 0x8D, worker)
        ops(
            drop + 4,
            f"mov rbx, rdi/add rdi, 0x28/call {first:#x}/mov rdi, rbx/call 0x6dd350",
        )
    loc(0x6D4BD2, b"/tiny_http-0.12.0/src/lib.rs", 292, 13)
    loc(0x6D4916, b"/tiny_http-0.12.0/src/util/task_pool.rs", 111, 38)
    got(0x6DD4F4, 0x6DA450)
    ops(0x6DD4FA, "mov rbx, qword ptr [r15 + 8]")
    ops(0x6DD503, "mov r15, qword ptr [r15 + 0x10]")
    ops(0x6DD358, "lea r15, [rdi + 0x18]/mov rdi, r15")
    got(0x6DD35F, 0x90B840)
    got(0x6DD376, 0x9045E0)
    for pc in (0x6DD37F, 0x6DD047):
        ops(pc, "call 0x6da740/mov rsi, qword ptr [rbx]/test rsi, rsi")
        ops(pc + 13, "mov rdi, qword ptr [rbx + 8]/shl rsi, 4/mov edx, 8")
    landing(0x6DD040, 0x6DD047, 0x6DD076)
    got(0x6DD068, 0x528070, "jmp")
    got(0x6DD08E, 0x528070)
    ops(0x6DA770, "add r12, 0x10/dec r15")
    ops(0x6DA78F, "call rax")
    got(0x6DA75A, 0x528070, "mov")
    ops(0x6DA7A1, "call rbx")

    for pc, alloc, fail, slow, spawn in (
        (0x6DC0CA, 0x6DC2B1, 0x6DC4B0, 0x6DC467, 0x6DC440),
        (0x6DC66A, 0x6DC854, 0x6DCA4D, 0x6DCA00, 0x6DC9D9),
    ):
        req(ctx.read(slot(ins(pc)), 14) == b"RUST_MIN_STACK", "stack environment")
        req(ctx.owner(pc) == ctx.owner(alloc) == ctx.owner(spawn), "spawn owner")
        ops(alloc - 10, "mov edi, 0x30/mov esi, 8")
        got(alloc, 0x528060)
        ops(
            alloc + 6,
            f"test rax, rax/je {fail:#x}/movups xmm0, xmmword ptr [rsp + 0x20]/"
            "movups xmm1, xmmword ptr [rsp + 0x30]/movups xmm2, xmmword ptr [rsp + 0x40]/"
            "movups xmmword ptr [rax + 0x20], xmm2/movups xmmword ptr [rax + 0x10], xmm1/"
            "movups xmmword ptr [rax], xmm0",
        )
        ops(fail, "mov edi, 8/mov esi, 0x30")
        got(fail + 10, 0x91DD79)
        got(slow, 0x6DA5A0)
        ops(fail + 0xD7, "lea rdi, [rsp + 0xb8]/call 0x6dd350")
        got(spawn, 0x8F6980)
    loc(0x8F6AB1, b"/library/std/src/sys/thread/unix.rs", 49, 9)
    ops(
        0x6DA5A8,
        "mov rbx, qword ptr [rdi]/lea r15, [rbx + 0x10]/mov rdi, r15/call 0x6dd5e0",
    )
    ops(0x6DD415, "mov rbx, rdi/lea r15, [rdi + 0x10]/mov rdi, r15/call 0x6dd5e0")
    for pc in (0x6DD424, 0x6DA5B7):
        ops(pc, "mov rax, qword ptr [r15]/test rax, rax")
        ops(pc + 8, "lock dec qword ptr [rax]")
        got(pc + 17, 0x6DA6C0)
        ops(pc + 23, "cmp qword ptr [rbx + 0x18], 0")
    ops(0x6DD442, "mov r15, qword ptr [rbx + 0x20]")
    ops(0x6DD44B, "mov rbx, qword ptr [rbx + 0x28]")
    ops(0x6DD617, "call rax")
    msg = b"fatal runtime error: thread result panicked on drop, aborting\n"
    req(ctx.read(slot(ins(0x6DD6A2)), len(msg)) == msg, "thread diagnostic")
    ops(0x6DD6B3, "call 0x6cf900")


def main():
    verify_subjects(__file__, SUBJECTS)
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    ctx = Ctx(SO_DEFAULT)
    req(sha256(ctx.elf.data).hexdigest() == low.LINUX, "Linux 2.0.60")
    sec = ctx.elf.sec(".eh_frame")
    fdes = parse_elf_eh_frame(ctx.elf.data, sec["offset"], sec["size"], sec["addr"])
    census(ctx)
    verify(ctx, fdes)
    print("PASS 11 cleanup calls, including one nested landing. Static evidence only.")
    if args.negative:
        # Keep the census fixed and test the actual instruction and LSDA checks.
        edits = {
            0x6D5128: "normalized pair",
            0x6D5378: "instruction 6d5376",
            0x6D53B3: "instruction 6d53b0",
            0x6D59B3: "instruction 6d59b0",
            0x6DCF88: "normalized pair",
            0x6DD05B: "instruction 6dd058",
            0x6DD41B: "instruction 6dd418",
            0x6D5797: "instruction 6d5791",
            0x6DC581: "instruction 6dc57d",
            0x6DC442: "target 6dc440",
            0x6DD0AA: "instruction 6dd0a7",
            0x6DD6A5: "thread diagnostic",
            None: "landing 6dd617",
        }
        data = ctx.elf.data
        for pc, reason in edits.items():
            table = fdes.copy()
            if pc is not None:
                i = ctx.elf.va2off(pc)
                ctx.elf.data = data[:i] + bytes([data[i] ^ 1]) + data[i + 1 :]
            else:
                # This pad must come from the thread diagnostic, not the sibling wrapper.
                p = 0x6DD5E0
                table[p] = (*table[p][:2], table[0x6DD4E0][2])
            try:
                verify(ctx, table)
            except ValueError as exc:
                req(str(exc) == reason, f"wrong rejection {pc} {exc}")
                continue
            finally:
                ctx.elf.data = data
            raise ValueError(f"accepted mutation {pc}")
        print(f"Rejected {len(edits) - 1} byte changes and one wrong LSDA")


if __name__ == "__main__":
    main()
