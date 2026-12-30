#!/usr/bin/env python3
"""Trace ten low FDEs mentioned in the historical C2 table.

Linux 2.0.60 only. Read bytes and unwind metadata without loading the game.
A call chain through a clap location is context, not a unique symbol match.
"""

import argparse
from functools import lru_cache
from hashlib import sha256
from struct import unpack

import low_fde_sites as low
from addr_probe import Ctx, SO_DEFAULT, ghidra_starts
from f2_tls import norm
from low_fde_scope import FIXTURES, incoming
from low_fde_groups import verify_subjects
from low_fde_sites import req
from v3_gap_b6_backend_drop import parse_elf_eh_frame, parse_lsda


# Exact referring instructions, including two separate sites each in
# 0x83d150 and 0x83d910. Historical mentions need not point to callers.
SITES = {
    0x838420: (0x8395F0,),
    0x838480: (0x8386E8,),
    0x839410: (0x838404,),
    0x839610: (0x8386DB,),
    0x83DF50: (0x842350,),
    0x83EE40: (
        0x83A04C,
        0x83A2F7,
        0x83B3A8,
        0x83B4FC,
        0x83B7BB,
        0x83BCFF,
        0x83CF6E,
        0x83D137,
        0x83D8BC,
        0x83D8D1,
        0x83DC51,
        0x83DC66,
        0x843F6A,
        0x880DC9,
    ),
    0x83F2C0: (0x843E4F, 0x84415F, 0x84434F, 0x844585),
    0x84F560: (0x850400,),
    0x84F620: (0x84F7F8,),
    0x850420: (0x84F7EB,),
}
SUBJECTS = frozenset(SITES)
DIGEST = "14cd66bed694346ceb45c25d5bf93752b3b1c2afe8b6d74fffba7db5c8d28951"
FREE, RESUME = 0x9BA5A0, 0x94B340
# Instruction carrying a panic::Location in the enclosing FDE, and direct
# call paths from that FDE. Only the last routine in each path is counted.
ANCHORS = {
    0x847D0B: (
        "parser/parser.rs",
        668,
        20,
        (
            (0x8482A9,),
            (0x849774,),
            (0x84A08F,),
            (0x848504,),
            (0x84917D,),
            (0x8497CF, 0x87C81A, 0x87C46A),
            (0x8497CF, 0x87C66D),
            (0x84A297, 0x87C577),
        ),
    ),
    0x84EEDB: (
        "parser/parser.rs",
        1314,
        43,
        (
            (0x84EA09,),
            (0x84EAC3, 0x85BDE8),
            (0x84EAC3, 0x85BABF, 0x87C39A),
        ),
    ),
    0x85254E: ("parser/validator.rs", 36, 30, ((0x85405F,), (0x854394,))),
    0x861199: ("util/flat_map.rs", 231, 44, ((0x860D3D,),)),
    0x8678A3: ("output/help_template.rs", 872, 17, ((0x866ECA, 0x86DB4B),)),
    0x868C9C: ("output/help_template.rs", 872, 17, ((0x8683FE, 0x867CCE),)),
    0x877DBB: (
        "output/usage.rs",
        367,
        41,
        (
            (0x876D92, 0x8346BA),
            (0x876D92, 0x8346BA, 0x83CF99, 0x839BE7, 0x862D94),
        ),
    ),
    0x85FABB: ("builder/ext.rs", 104, 54, ()),
}


def walk(ops, entry):
    """Local edges only. Calls fall through, except for the unwind resume."""
    pending, seen = [entry], set()
    while pending:
        pc = pending.pop()
        if pc in seen:
            continue
        req(pc in ops, ("bad branch boundary", hex(pc)))
        seen.add(pc)
        width, m, arg = ops[pc]
        if m.startswith("j"):
            if arg.startswith("0x"):
                pending.append(int(arg, 16))
            else:
                req(m == "jmp" and rip(pc, ops[pc]) == FREE, ("tail", hex(pc)))
        if m not in ("ret", "jmp", "ud2") and not (m == "call" and arg == hex(RESUME)):
            pending.append(pc + width)
    return seen


def rip(pc, ins):
    width, _, arg = ins
    req("[rip + " in arg, ("not RIP-relative", hex(pc)))
    return pc + width + int(arg.split("[rip + ")[1].split("]")[0], 0)


def cleanups(ops, parent, sites, lsda):
    ordinary = walk(ops, parent)
    req(not ordinary.intersection(sites), ("ordinary edge", hex(parent)))
    paths = set()
    for left, right, pad, action in lsda:
        if not pad or action:
            continue
        reached = walk(ops, pad).intersection(sites)
        if not reached:
            continue
        calls = [pc for pc in ordinary if left <= pc < right and ops[pc][1] == "call"]
        req(len(calls) == 1, ("protected call", hex(left)))
        paths.update((calls[0], pad, pc) for pc in reached)
    req({x[2] for x in paths} == set(sites), ("missing cleanup", hex(parent)))
    return paths


def site_check(ctx, edges, slots):
    req((0x3C2BC0, 0x3C30C1, "call", 0x9BAC98, 0x3C2530) in edges, "GOT control")
    req(
        not any(p in SUBJECTS and t < 0x528000 for p, _, _, _, t in edges),
        "project-range edge",
    )
    observed = [e for e in edges if e[4] in SUBJECTS]
    expected = [
        (ctx.owner(pc), pc, "call", 0, t) for t, pcs in SITES.items() for pc in pcs
    ]
    req(not slots and sorted(observed) == sorted(expected), "incoming sites")
    parents = {}
    for parent, pc, _, _, dest in observed:
        parents.setdefault(parent, {})[pc] = dest
    req(len(observed) == 26 and len(parents) == 22, "parent count")
    return parents


def context(ctx, body, parents):
    def follow(owner, *path):
        for pc in path:
            ins = body(owner).get(pc)
            req(ins and ins[1] == "call", ("wrong caller", hex(pc)))
            owner = (
                int(ins[2], 16) if ins[2].startswith("0x") else ctx.rel[rip(pc, ins)]
            )
        return owner

    seen = set()
    for pc, (file, line, col, chains) in ANCHORS.items():
        owner = ctx.owner(pc)
        ins = body(owner)[pc]
        slot = rip(pc, ins)
        n, row, column = unpack("<QII", ctx.read(slot + 8, 16))
        name = ctx.read(ctx.rel[slot], n)
        req(
            ins[1] == "lea"
            and name.endswith(b"/clap_builder-4.5.11/src/" + file.encode())
            and (row, column) == (line, col),
            ("location", hex(pc)),
        )
        seen.update(follow(owner, *path) for path in chains)
    req(len(seen) == 18, "anchored parents")

    # GraphwarRootNode::init and print_help_and_exit_if_requested converge
    # on the derive wrapper. Its two matches calls share the same GOT entry.
    for a, pc in ((0x3A22F0, 0x3A23B3), (0x3B5290, 0x3B52B6)):
        req(
            follow(a, pc) == 0x3AAB20 and follow(0x3AAB20, 0x3AAB8C) == 0x3C0D00,
            "parse",
        )
    for pc in (0x3C0E2E, 0x3C0FBB):
        req(
            rip(pc, body(0x3C0D00)[pc]) == 0x9BAC70
            and follow(0x3C0D00, pc) == 0x837F10,
            "matches",
        )
    req(follow(0x837F10, 0x837FAD) == ctx.owner(0x847D0B), "parser")
    seen.update((0x837F10, follow(0x837F10, 0x837FFF), follow(0x837F10, 0x83808D)))

    # The last parent is entered by two BoolValueParser vtable wrappers.
    # Its own alloc/string.rs location alone is insufficient attribution.
    for slot, pc in ((0x9B0A58, 0x882CCE), (0x9B0A60, 0x8825DE)):
        req(follow(ctx.rel[slot], pc) == 0x880A70, "bool wrappers")
    boolean = body(0x880A70)
    req(
        boolean[0x880A9C][2] == "dword ptr [r13], 0x65757274"
        and boolean[0x880AAD][2] == "eax, 0x736c6166"
        and boolean[0x880ABB][2] == "ecx, 0x65",
        "true/false",
    )
    req(follow(0x880A70, 0x880CEE, 0x85BD3C) == ctx.owner(0x85FABB), "error context")
    seen.add(0x880A70)
    req(seen == parents.keys(), "untraced parent")


def cleanup_shapes(ctx, body):
    def expect(a, *pairs):
        for offset, op in pairs:
            inst = body(a).get(a + offset)
            req(inst and " ".join(inst[1:]) == op, ("instruction", hex(a), hex(offset)))

    # Relative calls and GOT references are checked separately before masking.
    for box, dyn, tagged, parent, error in (
        (0x838420, 0x838480, 0x839610, 0x8394C0, 0x838590),
        (0x84F560, 0x84F620, 0x850420, 0x8502D0, 0x84F6A0),
    ):
        expect(
            box,
            (0x1E, "lea rdi, [rbx + 0x18]"),
            (0x22, f"call {parent:#x}"),
            (0x27, "mov esi, 0x50"),
            (0x44, "mov esi, 0x50"),
            (0x5A, f"call {RESUME:#x}"),
        )
        expect(parent, (0x96, f"call {parent:#x}"), (0x129, "add rbx, 0x30"))
        # The parent tests the same fields inline on normal return.
        expect(
            error,
            (0x3D, "call 0x83ed40"),
            (0x63, "cmp dword ptr [rbx], 2"),
            (0x80, "mov r15, qword ptr [rbx + 0x68]"),
            (0x89, "mov r12, qword ptr [rbx + 0x70]"),
            (0x99, "call rax"),
            (0x14B, f"call {tagged:#x}"),
            (0x150, "mov rdi, qword ptr [rbx + 0x68]"),
            (0x154, "mov rsi, qword ptr [rbx + 0x70]"),
            (0x158, f"call {dyn:#x}"),
        )
        expect(
            dyn,
            (0x5, "test rdi, rdi"),
            (0x1B, "call rax"),
            (0x1D, "mov rsi, qword ptr [r14 + 8]"),
            (0x26, "mov rdx, qword ptr [r14 + 0x10]"),
            (0x5A, f"call {RESUME:#x}"),
        )
        expect(
            tagged,
            (0, "cmp dword ptr [rdi], 2"),
            (5, "mov rsi, qword ptr [rdi + 8]"),
            (14, "mov rdi, qword ptr [rdi + 0x10]"),
            (18, "mov edx, 1"),
        )
    for a, b in ((0x838420, 0x84F560), (0x838480, 0x84F620), (0x839610, 0x850420)):
        req(
            norm(ctx, a, ctx.fde_extent(a)[1] - a)
            == norm(ctx, b, ctx.fde_extent(b)[1] - b),
            "pair",
        )
    expect(
        0x839410,
        (12, "add rdi, 0x40"),
        (16, "call 0x8394c0"),
        (21, "cmp dword ptr [rbx], 2"),
        (0x40, "add r12, 0x18"),
        (0x5C, "call r13"),
        (0x99, "call 0x8397c0"),
    )
    expect(0x8397C0, (9, "cmp dword ptr [rdi], 2"), (0x30, "add r12, 0x18"))
    for a, offset, stride, scale in (
        (0x83EE40, 8, 24, "shl rax, 3"),
        (0x83F2C0, 16, 32, "shl rsi, 5"),
    ):
        expect(
            a,
            (25, f"lea r12, [rbx + {hex(offset) if offset > 9 else offset}]"),
            (48, f"add r12, {stride:#x}"),
            (57, "mov rsi, qword ptr [r12 - 8]"),
            (71, "mov edx, 1"),
            (76, "call r13"),
            (89, scale),
        )
    expect(0x83EE40, (93, "lea rsi, [rax + rax*2]"))
    for a, step in (
        (0x843C70, 0x884660),
        (0x843F80, 0x8842F0),
        (0x844170, 0x8848C0),
        (0x844360, 0x883C50),
    ):
        calls = [
            arg
            for _, op, arg in body(a).values()
            if op == "call" and arg.startswith("0x")
        ]
        req(
            calls
            == [hex(step)] * 2 + ["0x858a50", hex(RESUME), "0x83f2c0", hex(RESUME)],
            "iterator calls",
        )
        expect(a, (0x68 if a == 0x844360 else 0x65, "mov edi, 0x80"))

    # Copying increments a strong count inline, whereas the exceptional call
    # cleans up the completed prefix via a 24-byte outer and 32-byte inner loop.
    expect(
        0x842140,
        (0x100, "test rax, rax"),
        (0x103, "je 0x842335"),
        (0x1F8, "mov edi, 8"),
        (0x201, "jmp 0x84232d"),
        (0x14D, "lock inc qword ptr [rdi]"),
        (0x206, "mov qword ptr [rsp + 0x18], rbp"),
        (0x20B, "lea rdi, [rsp + 8]"),
        (0x210, "call 0x83df50"),
        (0x218, "call 0x94b340"),
    )
    expect(
        0x83DF50,
        (0x26, "lea r12, [rdi + 0x18]"),
        (0x2D, "call 0x83f410"),
        (0x85, "lea rbp, [r12 + 0x18]"),
        (0x8D, "call 0x83f410"),
    )
    expect(
        0x83F410,
        (0x47, "add r12, 0x20"),
        (0x55, "lock dec qword ptr [rax]"),
        (0x5F, "call rbp"),
    )
    req(
        rip(0x83F43E, body(0x83F410)[0x83F43E]) == 0x9BAD80
        and ctx.rel[0x9BAD80] == 0x8623F0,
        "last owner",
    )


def main():
    verify_subjects(__file__, SUBJECTS)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    ctx = Ctx(SO_DEFAULT)
    ctx.rd = ctx.read
    req(sha256(ctx.elf.data).hexdigest() == low.LINUX, "Linux 2.0.60")
    req(
        ctx.rel.get(FREE) == 0x528070 and ctx.rel.get(0x9BA5B8) == 0x9254AB,
        "cleanup GOT",
    )
    starts = ghidra_starts()
    low.validate(ctx, starts, FIXTURES)
    cohort = low.cohort(FIXTURES / "v3_task_f2_hrest_rest.tsv")
    eh = ctx.elf.sec(".eh_frame")
    fdes = parse_elf_eh_frame(ctx.elf.data, eh["offset"], eh["size"], eh["addr"])

    @lru_cache(None)
    def body(p):
        a, end, _ = fdes[p]
        req(ctx.fde_extent(p) == (p, end) and p == a, ("FDE", hex(p)))
        return {pc: (n, op, arg) for pc, n, op, arg in low.instructions(ctx, p, end)}

    digest = sha256()
    for t in sorted(SUBJECTS):
        end = fdes[t][1]
        req(not any(t <= p < end for p in starts), "denominator overlap")
        req(
            int(cohort[t]["fde_end"], 16) == end
            and int(cohort[t]["fde_size"]) == end - t,
            "V3 extent",
        )
        digest.update(ctx.read(t, end - t))
        slots = [rip(pc, ins) for pc, ins in body(t).items() if "rip" in ins[2]]
        req(FREE in slots and set(slots) <= {FREE, 0x9BA5B8}, "unexpected GOT")
    req(len(SUBJECTS) == 10 and digest.hexdigest() == DIGEST, "subject bodies")
    cleanup_shapes(ctx, body)
    edges, slots = incoming(ctx, SUBJECTS)
    parents = site_check(ctx, edges, slots)
    context(ctx, body, parents)
    paths = set()
    for p, sites in parents.items():
        lsda = fdes[p][2]
        req(lsda > 0, ("no LSDA", hex(p)))
        rows = parse_lsda(ctx.read(lsda, 2048), p, lsda)
        paths.update(cleanups(body(p), p, sites, rows))
    counts = (len({x for x, _, _ in paths}), len({y for _, y, _ in paths}), len(paths))
    req(counts == (39, 38, 42), ("cleanup edges", counts))
    req(len({(x, z) for x, _, z in paths}) == 42, "duplicate call-to-site pair")
    req(
        (0x84232D, 0x842343, 0x842350) in paths
        and rip(0x84223A, body(0x842140)[0x84223A]) == 0x9BA630
        and ctx.rel[0x9BA630] == 0x528060
        and rip(0x84232D, body(0x842140)[0x84232D]) == 0x9BA620
        and ctx.rel[0x9BA620] == 0x91DD8C,
        "allocation error branch",
    )
    print("Linux 2.0.60", len(SUBJECTS), "FDEs", digest.hexdigest())
    print(
        "26 direct calls, 22 parents, 39 protected calls, 38 cleanup pads, 42 call-to-site pairs"
    )
    print("18 upstream clap contexts, 3 parser relatives and one bool wrapper target")
    if args.negative:
        controls(ctx, edges, parents, body, fdes)


def controls(ctx, edges, parents, body, fdes):
    def deny(fn, *args):
        try:
            fn(*args)
        except ValueError:
            return
        raise RuntimeError(f"negative accepted: {fn.__name__}")

    for pc in (0x3C30C1, 0x83D8D1, 0x842350):
        deny(site_check, ctx, [e for e in edges if e[1] != pc], [])
    deny(site_check, ctx, edges, [(0x9BA5A0, 0x83DF50)])
    for a, pc in (
        (0x838420, 0x838442),
        (0x839410, 0x839420),
        (0x83F2C0, 0x83F2F0),
        (0x83F410, 0x83F465),
    ):
        altered = {**body(a), pc: (5, "call", "0x839610")}
        deny(cleanup_shapes, ctx, lambda p: altered if p == a else body(p))
    for a, pc in ((0x3A22F0, 0x3A23B3), (0x880A70, 0x880AAD), (0x845760, 0x847D0B)):
        altered = {**body(a), pc: (1, "nop", "")}
        deny(context, ctx, lambda p: altered if p == a else body(p), parents)
    deny(context, ctx, body, {p: pcs for p, pcs in parents.items() if p != 0x837F10})
    p = 0x842140
    lsda = fdes[p][2]
    rows = parse_lsda(ctx.read(lsda, 2048), p, lsda)
    deny(cleanups, body(p), p, parents[p], [r for r in rows if r[2] != 0x842343])
    deny(cleanups, body(p), p, {0x84232D: 0x83DF50}, rows)
    print("14 in-memory controls rejected")


if __name__ == "__main__":
    main()
