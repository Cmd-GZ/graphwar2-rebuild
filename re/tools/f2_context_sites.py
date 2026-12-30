#!/usr/bin/env python3
"""Inspect the nine historical F2 low context entries and their parents.

Only Linux file data, unwind tables and relocations are read. A method table
reference is not an observed call, and a common drop target is not a type ID.
"""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import unpack

from addr_probe import Ctx, SO_DEFAULT
from fde_dependency_x64 import slot
import low_fde_sites as low
from low_fde_groups import verify_subjects
from low_fde_sites import LINUX, cohort, instructions, req
from v3_gap_b6_backend_drop import parse_elf_eh_frame, parse_lsda

SUBJECTS = frozenset(
    {
        0x549C90,
        0x598300,
        0x60BB40,
        0x686270,
        0x7649C0,
        0x764C40,
        0x79E4B0,
        0x7B9BD0,
        0x7DB040,
    }
)
BODIES = "2b0884cb73b1c5ec30118cada516353b0bec6f03b0fc1263bfb06e32800bd3d0"
# Outer table, destructor, size, and the separate inner table and formatter.
FORMAT = {
    0x686270: (0x972760, 0x685590, 32, 0x9726A0, 0x685240),
    0x7649C0: (0x9796D0, 0x764810, 8, 0x9795B0, 0x77FB50),
    0x764C40: (0x979630, 0x763B00, 32, 0x979820, 0x78CBC0),
    0x79E4B0: (0x97D388, 0x79E150, 32, 0x97D3C8, 0x78CBC0),
    0x7DB040: (0x980AC8, 0x7D9F40, 32, 0x980B08, 0x7C13E0),
}


def verify(c, fdes):
    code = {}

    def ins(pc):
        if pc not in code:
            lo, hi = c.fde_extent(pc)
            code.update((i[0], i) for i in instructions(c, lo, hi))
        req(pc in code, f"boundary {pc:#x}")
        return code[pc]

    def seq(pc, *ops):
        for op in ops:
            _, n, kind, args = ins(pc)
            req((kind + " " + args).strip() == op, f"{pc:#x} expected {op}")
            pc += n

    def edge(pc, via, target, kind="call"):
        i = ins(pc)
        req(
            i[2] == kind and slot(i) == via and c.rel.get(via) == target,
            f"edge {pc:#x}",
        )

    def lea(pc, reg):
        i = ins(pc)
        req(i[2] == "lea" and i[3].startswith(reg + ", ") and slot(i), f"lea {pc:#x}")
        return slot(i)

    def literal(pc, reg, expected):
        req(c.read(lea(pc, reg), len(expected)) == expected, f"literal {pc:#x}")

    def table(p, drop, size, *methods):
        req(
            c.rel.get(p, 0) == drop and unpack("<QQ", c.read(p + 8, 16)) == (size, 8),
            f"head {p:#x}",
        )
        if not drop:
            req(c.read(p, 8) == bytes(8), "null drop")
        for i, m in enumerate(methods):
            req(c.rel.get(p + 24 + i * 8) == m, f"table {p:#x} method {i}")

    def landing(pc, pad):
        lo, hi, s = fdes[c.owner(pc)]
        req((lo, hi) == c.fde_extent(pad) and s, "landing owner")
        entries = parse_lsda(c.read(s, 512), lo, s)
        req(
            [(dst, act) for a, b, dst, act in entries if a <= pc < b] == [(pad, 0)],
            f"pad {pc:#x}",
        )

    edge(0x3C30C1, 0x9BAC98, 0x3C2530)
    # Match every formatter body after normalizing the five RIP displacements.
    groups = {}
    for f, (t, drop, size, nested, fmt) in FORMAT.items():
        table(t, drop, size, f)
        table(nested, 0, 8, fmt)
        a, b = (
            (b"Some", b"None")
            if f in (0x686270, 0x7649C0)
            else (b"Teddy", b"RabinKarp")
        )
        seq(f + 3, "cmp qword ptr [rdi], 0", f"je {f + 47:#x}")
        literal(f + 14, "rsi", a)
        req(lea(f + 21, "r8") == nested, "inner table")
        seq(f + 31, f"mov edx, {len(a)}")
        edge(f + 39, 0x9BA650, 0x923430)
        literal(f + 47, "rsi", b)
        seq(f + 54, f"mov edx, {len(b)}")
        edge(f + 62, 0x9BA640, 0x9245A0, "jmp")
        body = bytearray(c.read(f, 68))
        for off in (14, 21, 39, 47, 62):
            end = off + ins(f + off)[1]
            body[end - 4 : end] = bytes(4)
        req(groups.setdefault(a, body) == body, "formatter instruction body")
    req(len(set(map(bytes, groups.values()))) == 2, "distinct label lengths")

    # Label pointer and length, matching data and table pair in the array argument.
    for pc, reg, f, name, label_table, field, stack, origin in (
        (
            0x68638B,
            "rcx",
            0x686270,
            0x6863DA,
            0x9727C0,
            b"trailers_buf",
            0x18,
            0x686349,
        ),
        (0x764B90, "rcx", 0x7649C0, 0x764C0A, 0x979790, b"nfarev", 0x10, 0x764B30),
        (0x762AB3, "rdx", 0x7649C0, 0x762B2D, 0x979790, b"nfarev", 0x10, 0x762A53),
    ):
        kind, count, loc = (
            (b"Chunked", 7, 0x30) if stack == 0x18 else (b"Core", 9, 0x7B0)
        )
        req(
            lea(pc, reg) == FORMAT[f][0] and lea(name + 7, "rcx") == label_table,
            "field metadata",
        )
        literal(name, "rsi", kind)
        seq(origin, f"lea r8, [{'rcx' if reg == 'rdx' else 'rdi'} + {loc:#x}]")
        seq(pc - 5, f"mov qword ptr [rsp + {stack + 48:#x}], r8")
        seq(pc + 7, f"mov qword ptr [rsp + {stack + 56:#x}], {reg}")
        seq(
            name + 14,
            f"lea r9, [rsp + {stack:#x}]",
            f"mov edx, {len(kind)}",
            f"mov r8d, {count}",
        )
        entry = label_table + 3 * 16
        req(
            c.read(c.rel[entry], int.from_bytes(c.read(entry + 8, 8), "little"))
            == field,
            "fourth label",
        )
        edge(name + 33, 0x9BB130, 0x923FF0)
    edge(0x685243, 0x9BDC50, 0x6B9B70, "jmp")
    edge(0x77FB5A, 0x9BE7C0, 0x77FDB0, "jmp")
    literal(0x77FDD1, "rsi", b"thompson::NFA")
    for p, f in ((0x764A60, 0x764C40), (0x79E400, 0x79E4B0), (0x7D9E00, 0x7DB040)):
        req(lea(p + 56, "rbp") == FORMAT[f][0], "search_kind table")
        literal(p + 63, "r11", b"search_kind")
        literal(p + 77, "rsi", b"Searcher")
        seq(p + 21, "lea r14, [" + ("r10" if p == 0x7D9E00 else "rdi") + " + 0x38]")
        seq(p + 113, "push rbp", "push r14", "push 0xb", "push r11")
        edge(p + (141 if p == 0x7D9E00 else 140), 0x9BBDA0, 0x923DF0)

    # Table-head drops, direct slow paths and the intervening unwind cleanups.
    table(0x963F50, 0x549C90, 24, 0x547D70)
    table(0x963F70, 0x549C90, 24, 0x547D70, 0x548520, 0x548500, 0x5484F0, 0x548510)
    for p in (0x5484F3, 0x548503, 0x548513, 0x5485BA):
        req(
            lea(p, "rdx") == (0x963F70 if p == 0x5485BA else 0x963F50), "returned table"
        )
    seq(
        0x549C90,
        "mov rsi, qword ptr [rdi]",
        "mov rax, rsi",
        "neg rax",
        "jo 0x549cac",
        "jae 0x549cac",
        "mov rdi, qword ptr [rdi + 8]",
        "mov edx, 1",
    )
    edge(0x549CA6, 0x9BA5A0, 0x528070, "jmp")

    req(lea(0x55E20F, "rax") == 0x9658E8, "first pair")
    table(0x9658E8, 0x55B8B0, 24, 0x559B10)
    seq(0x56008F, "call 0x55c070")
    for x, pad, tail, unwind, off in (
        (0x55B8C3, 0x55B8EF, 0x55B8E1, 0x55B903, 16),
        (0x55C085, 0x55C0B1, 0x55C0A3, 0x55C0C5, 32),
    ):
        edge(x, 0x9BC8B0, 0x5978B0)
        landing(x, pad)
        for pc in (x + 6, pad + 3):
            seq(pc, f"mov rax, qword ptr [rbx + {off:#x}]", "lock dec qword ptr [rax]")
        edge(tail, 0x9BCC60, 0x598300, "jmp")
        edge(unwind, 0x9BCC60, 0x598300)
    seq(0x598304, "mov rbx, qword ptr [rdi]", "lea rdi, [rbx + 0x10]", "call 0x5a4e30")
    landing(0x59830B, 0x59833F)
    seq(0x598365, "call 0x94b340")

    table(0x96CB40, 0x5FB560, 16, 0x5FD150, 0x5FDBB0, 0x5FDBA0)
    table(0x96CC68, 0x5FB560, 16, 0x5FD600, 0x5FAAF0, 0x5FAAD0)
    seq(
        0x5FB560, "mov rax, qword ptr [rdi]", "lock dec qword ptr [rax]", "jne 0x5fb56f"
    )
    edge(0x5FB569, 0x9BD5D0, 0x60BB40, "jmp")
    for pc, pad, jump in (
        (0x5FABB2, 0x5FABBA, 0x5FABC8),
        (0x5FC73B, 0x5FC743, 0x5FC74F),
    ):
        landing(pc, pad)
        seq(pad + 3, "lock dec qword ptr [r14]", f"jne {jump + 6:#x}")
        edge(jump, 0x9BD5D0, 0x60BB40)

    for pc, reg, skip, size, dst, op in (
        (0x598310, "rbx", 0x598337, 64, 0x598331, "jmp"),
        (0x598342, "rbx", 0x598362, 64, 0x59835C, "call"),
        (0x60BB43, "rdi", 0x60BB60, 112, 0x60BB5A, "jmp"),
    ):
        seq(
            pc,
            f"cmp {reg}, -1",
            f"je {skip:#x}",
            f"lock dec qword ptr [{reg} + 8]",
            f"jne {skip:#x}",
            f"mov esi, {size:#x}",
            "mov edx, 8",
        )
        edge(dst, 0x9BA5A0, 0x528070, op)

    req(lea(0x7B8DEC, "rcx") == 0x97F390, "Packed table construction")
    table(0x97F390, 0x7B9BD0, 96, 0x7B9DA0, 0x7BA2B0)
    literal(0x7B9DA8, "rsi", b"Packed")
    seq(0x7B9DB9, "mov edx, 6")
    edge(0x7B9DC1, 0x9BA650, 0x923430)
    seq(0x7B9BD0, "jmp 0x7b9b10")
    landing(0x7B9842, 0x7B9958)
    seq(0x7B995E, "call 0x7b9b10")
    landing(0x7B9B25, 0x7B9B5E)
    for pc in (0x7B9B2E, 0x7B9B64):
        seq(pc, "call 0x7b9be0")


def main():
    verify_subjects(__file__, SUBJECTS)
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    c = Ctx(SO_DEFAULT)
    req(sha256(c.elf.data).hexdigest() == LINUX, "Linux image")
    s = c.elf.sec(".eh_frame")
    fdes = parse_elf_eh_frame(c.elf.data, s["offset"], s["size"], s["addr"])
    rows = cohort(
        Path(low.__file__).resolve().parents[1] / "fixtures/v3_task_f2_hrest_rest.tsv"
    )
    digest = sha256()
    for a, n in zip(
        sorted(SUBJECTS), (29, 106, 33, 68, 68, 68, 68, 5, 68), strict=True
    ):
        span = (a, a + n)
        req(fdes[a][:2] == c.fde_extent(a) == c.fde_extent(a + n - 1) == span, "extent")
        req(
            int(rows[a]["fde_end"], 0) == a + n and int(rows[a]["fde_size"]) == n,
            "F2 extent",
        )
        instructions(c, *span)
        digest.update(c.read(a, n))
    req(digest.hexdigest() == BODIES, "context bytes")
    # The five formatter slots are table + 24, not the head taken by LEA.
    pointers = {0x963F50, 0x963F70, 0x9BCC60, 0x9BD5D0, 0x97F390}
    pointers.update(t[0] + 24 for t in FORMAT.values())
    req(
        {q for q, dst in c.rel.items() if dst in SUBJECTS} == pointers,
        "incoming slot set",
    )
    verify(c, fdes)
    print(f"Linux {LINUX} F2 low {len(rows)} context {len(SUBJECTS)} bodies {BODIES}")
    if args.negative:
        # Each mutation is confined to an in-memory lookup, beyond the image check.
        mutations = [
            (0x963F70, 0x548520),
            (0x9BCC60, 0x5978B0),
            (0x9BD5D0, 0x60BA50),
            (0x972778, 0x7649C0),
            (0x9796E8, 0x686270),
            (0x979648, 0x79E4B0),
            (0x97D3A0, 0x7DB040),
            (0x980AE0, 0x764C40),
            (0x97F390, 0x7B9B10),
            (0x97D3E0, 0x7C13E0),
            (0x9797C0, c.rel[0x9797B0]),
        ]
        for addr, wrong in mutations:
            saved, c.rel[addr] = c.rel[addr], wrong
            try:
                verify(c, fdes)
            except ValueError:
                pass
            else:
                raise ValueError(f"accepted wrong lookup {addr:#x}")
            finally:
                c.rel[addr] = saved
        bad = dict(fdes)
        lo, hi, _ = fdes[0x598300]
        bad[lo] = lo, hi, fdes[0x55C070][2]
        try:
            verify(c, bad)
        except ValueError as exc:
            req(str(exc) == "pad 0x59830b", str(exc))
        else:
            raise ValueError("accepted a neighboring LSDA")
        print(
            f"rejected {len(mutations)} altered table or slot targets and a swapped LSDA"
        )


if __name__ == "__main__":
    main()
