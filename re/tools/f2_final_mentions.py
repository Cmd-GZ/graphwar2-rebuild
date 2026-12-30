#!/usr/bin/env python3
"""Static Linux 2.0.60 checks for the five final, previously mentioned low FDEs."""

import argparse
from hashlib import sha256

from low_fde_groups import verify_subjects
from low_fde_sites import LINUX, cohort, req
from v3_gap_b6_backend_drop import parse_elf_eh_frame, parse_lsda
from v3_task_f1_hrest_2hop import LinuxBinary, ROOT

FMT, SMALL, STRINGS, WIDE, BOXES = 0x89D230, 0x8C2730, 0x8C2870, 0x8CFC90, 0x8CFCC0
SUBJECTS = frozenset({FMT, SMALL, STRINGS, WIDE, BOXES})
# Exclusive FDE end, number of decoded instructions and raw SHA-256 prefix.
BODIES = {
    FMT: (0x89D277, 18, "e29d4bc232cfb98c"),
    SMALL: (0x8C275D, 12, "c3e985f05e1bd251"),
    STRINGS: (0x8C296C, 75, "578c709a3e0e5226"),
    WIDE: (0x8CFCC0, 14, "96765db9b29953d6"),
    BOXES: (0x8CFDAC, 71, "e7065b9ffca6252b"),
}
FREE = 0x9BA5A0
# Protected call, cleanup landing, first helper call, receiver displacement,
# optional second call for the table 0x40 bytes after the first one.
CACHE = {
    0x8CB540: [(0x8CB564, 0x8CB681, 0x8CB688, 0x10, 0x8CB694)],
    0x8CB6B0: [(0x8CB6D4, 0x8CB7F4, 0x8CB7FB, 0x10, 0)],
    0x8CB8D0: [
        (0x8CB900, 0x8CBF38, 0x8CBF42, 0x1278, 0),
        (0x8CBA27, 0x8CBF1B, 0x8CBF25, 0x12F8, 0),
        (0x8CBB47, 0x8CBEFE, 0x8CBF08, 0x1378, 0),
        (0x8CBC67, 0x8CBEDE, 0x8CBEE8, 0x13F8, 0),
        (0x8CBD87, 0x8CBEBE, 0x8CBEC8, 0x1478, 0x8CBED4),
    ],
    0x8CBFD0: [(0x8CBFDE, 0x8CC0BC, 0x8CC0C2, 0, 0)],
    0x8CC190: [(0x8CC1AA, 0x8CC2C1, 0x8CC2C8, 8, 0x8CC2D4)],
    0x8CC2F0: [(0x8CC30A, 0x8CC424, 0x8CC42B, 8, 0)],
    0x8D38A0: [(0x8D38AE, 0x8D398C, 0x8D3992, 0, 0)],
    0x8D39A0: [(0x8D39BA, 0x8D3AD1, 0x8D3AD8, 8, 0x8D3AE4)],
    0x8D3B90: [(0x8D3DE1, 0x8D4657, 0x8D4662, 0x1C0, 0)],
}


def read_image(b):
    req(sha256(b.elf.data).hexdigest() == LINUX, "Linux fingerprint")
    data = cohort(ROOT / "re/fixtures/v3_task_f2_hrest_rest.tsv")
    eh = b.elf.sec(".eh_frame")
    fde = parse_elf_eh_frame(b.elf.data, eh["offset"], eh["size"], eh["addr"])
    code, pads = {}, {}
    parents = set(CACHE) | {0x8BBF90, 0x8C2270}
    fmt = {0x89D2D0, 0x89CE30, 0x89D280, 0x921410, 0x923430, 0x8A1400, 0x8C1530}
    for p in sorted(SUBJECTS | parents | fmt | {0x8C1E80, 0x8CC830}):
        start, end, lsda = fde[p]
        raw = b.elf.read(p, end - p)
        rows = list(b.md.disasm(raw, p))
        req(
            p == start and end == b.fde_by_start[p][0] == p + sum(i.size for i in rows),
            hex(p),
        )
        code[p] = rows
        if p in parents:
            req(lsda, hex(p))
            pads[p] = parse_lsda(b.elf.read(lsda, 1024), p, lsda)
        if p in SUBJECTS:
            sig = end, len(rows), sha256(raw).hexdigest()[:16]
            req(sig == BODIES[p] and end == int(data[p]["fde_end"], 0), hex(p))
            print(
                f"{p:#x}..{end:#x} {len(raw)} bytes {len(rows)} instructions {sig[-1]}"
            )
    tables = {0x9B1B40: {FMT, 0x89C540}, 0x9B1B80: {0x89CE30}, 0x9B1BC0: {0x89D2D0}}
    calls, refs = b.scan_incoming(SUBJECTS | tables.keys() | {0x3C2530})
    req(calls[0x3C2530] == {0x3C2BC0, 0x3E2830}, "GOT control")
    req(all(refs[t] == ps for t, ps in tables.items()), "formatter tables")
    req(all(not refs[p] for p in SUBJECTS), "unexpected address reference")
    req([k for k, v in b.relocs.items() if v in SUBJECTS] == [0x9B1BD8], "format slot")
    for p, name, line, col in (
        (0x89D2D0, "godot-core/src/obj/bounds.rs", 242, 17),
        (0x8CC830, "godot-ffi/src/lib.rs", 604, 5),
        (0x8D3B90, "godot-ffi/src/interface_init.rs", 189, 5),
    ):
        req(
            any(
                s.endswith(name) and (a, c) == (line, col)
                for s, a, c in b.analyze_fde(p)["locs"]
            ),
            name,
        )
    return code, pads, calls


def normalize(rows, targets):
    """Compare the two option formatters after checking each RIP reference."""
    raw, refs = bytearray(), []
    for i in rows:
        part = bytearray(i.bytes)
        if "rip" in i.op_str:
            req(i.disp_size == 4, "displacement width")
            refs.append(i.address + i.size + i.disp)
            part[i.disp_offset : i.disp_offset + 4] = bytes(4)
        raw += part
    req(refs == targets, "option references")
    return raw


def verify(b, code, ops, rip, rel, pads, calls):
    def at(pc, expected):
        req(ops[pc] == expected, (hex(pc), expected, ops[pc]))

    # The old short-entry annotation confuses the object with a dyn Debug value.
    for pc, token in (
        (0x89D3C7, b"Callable"),
        (0x89D3E1, b"method"),
        (0x89D404, b"object"),
        (0x89D241, b"Some"),
        (0x89D262, b"None"),
        (0x8A1403, b"Gd"),
    ):
        req(b.elf.read(rip[pc], len(token)) == token, token)
    for pc, slot in (
        (0x89D3E8, 0x9B1BA0),
        (0x89D40B, 0x9B1BC0),
        (0x89D248, 0x9B1B40),
        (0x89D298, 0x9B1B60),
        (0x89CE48, 0x9B1B80),
    ):
        req(ops[pc].startswith("lea r8, [rip") and rip[pc] == slot, hex(pc))
    for slot, target in (
        (0x9B1BB8, 0x89D280),
        (0x9B1BD8, FMT),
        (0x9B1B58, 0x8A1400),
        (0x9B1B78, 0x8A8B70),
        (0x9B1B98, 0x8C1530),
        (FREE, 0x528070),
    ):
        req(rel[slot] == target, hex(slot))
    for pc, dest in (
        (0x89D3FE, 0x921410),
        (0x89D41D, 0x921410),
        (0x89D25A, 0x923430),
        (0x89D271, 0x9245A0),
    ):
        req(rel[rip[pc]] == dest, hex(pc))
    for save, load, offset, a, c in (
        (0x92144B, 0x9214C5, 0x38, 0x9214C9, 0x92156C),
        (0x923441, 0x923492, 0x40, 0x923496, 0x9234F3),
    ):
        at(save, f"mov qword ptr [rbp - {offset:#x}], r8")
        for pc in (load, c - 4):
            at(pc, f"mov rax, qword ptr [rbp - {offset:#x}]")
        for pc in (a, c):
            at(pc, "call qword ptr [rax + 0x18]")
    at(0x89D3D3, "mov ecx, 8")
    at(0x89D3F9, "mov edx, 6")
    at(0x89D412, "mov rcx, rsp")
    at(0x89D252, "mov edx, 4")
    at(0x89D269, "mov edx, 4")
    at(0x89D415, "mov edx, 6")
    at(0x89D233, "cmp dword ptr [rdi], 1")
    at(0x89D236, "jne 0x89d262")
    at(0x89D239, "add rdi, 8")
    at(0x8A140A, "mov ecx, 2")
    at(0x8A140F, "jmp 0x8a2530")
    at(0x8C153A, "mov rax, qword ptr [rax + 0x18]")
    left, right = [
        normalize(code[p], [0x1BA2B0, t, 0x9BA650, 0x1BAFF4, 0x9BA640])
        for p, t in ((FMT, 0x9B1B40), (0x89D280, 0x9B1B60))
    ]
    req(left == right and len(left) == 71, "shared formatter shape")

    # Verify both normal and unwind uses of the same table storage.
    for a, c in (
        (0x8C22AB, 0x8C2735),
        (0x8C22AF, 0x8C2739),
        (0x8C22B7, 0x8C2741),
        (0x8C2361, 0x8C2904),
        (0x8C236A, 0x8C290D),
        (0x8C2373, 0x8C2916),
        (0x8C2377, 0x8C291A),
        (0x8C237C, 0x8C291F),
        (0x8CC030, 0x8CFD22),
        (0x8CC035, 0x8CFD27),
        (0x8CC03A, 0x8CFD2C),
        (0x8CC03F, 0x8CFD31),
        (0x8CC056, 0x8CFD46),
        (0x8D3A8D, 0x8CFC99),
        (0x8D3A91, 0x8CFC9D),
    ):
        at(c, ops[a])
    for pc in (
        0x8CC016,
        0x8C23E9,
        0x8C22D0,
        0x8C230D,
        0x8C23B5,
        0x8C2756,
        0x8C28B3,
        0x8C2957,
        0x8CC0A7,
        0x8CFCB9,
        0x8CFCFD,
        0x8CFD97,
        0x8D39F3,
        0x8D3A7E,
        0x8D3ABC,
    ):
        req(rip[pc] == FREE, ("allocator", hex(pc)))
    at(0x8C22C4, "mov rdi, qword ptr [rbx + 0x18]")
    at(0x8C22A2, "mov rsi, qword ptr [rbx + 0x20]")
    at(0x8C22D6, "mov r14, qword ptr [rbx + 0x50]")
    at(0x8C22F8, "mov r12, qword ptr [rax + 0x48]")
    at(0x8C23CD, "mov r15, rbx")
    at(0x8C23D6, "je 0x8c23ef")
    at(0x8C23EF, "mov rbx, r15")
    at(0x8D3A84, "mov rsi, qword ptr [rbx + 0x50]")
    at(0x8D3AA2, "mov rdi, qword ptr [rbx + 0x48]")
    at(0x8C23F2, "mov rdi, qword ptr [r15 + 0x18]")
    at(0x8C23F6, "mov rsi, qword ptr [r15 + 0x20]")
    at(0x8C23FF, "add rbx, 0x48")
    at(0x8C2403, "mov rdi, rbx")
    at(0x8BC07E, "movaps xmm0, xmmword ptr [rsp + 0x20]")
    at(0x8BC095, "movups xmmword ptr [rbx + 0x48], xmm0")
    at(0x8BC12B, "lea rdi, [rsp + 0x20]")
    at(0x8C1E8D, "jmp 0x8c2270")
    at(0x8CCAF4, "call 0x8cbfd0")
    at(0x8D46EB, "call 0x8d39a0")
    at(0x8C227E, "call 0x8960b0")
    at(0x8BC00E, "call 0x8c6ad0")
    req((0x8BC002, 0x8BC013, 0x8BC128, 0) in pads[0x8BBF90], "construction cleanup")
    req((0x8C227E, 0x8C2283, 0x8C23CA, 0) in pads[0x8C2270], "class cleanup")
    expected = {
        0x8BBF90: {0x8BC130: STRINGS},
        0x8C2270: {0x8C23FA: SMALL, 0x8C2406: STRINGS},
    }
    for parent, group in CACHE.items():
        local = expected[parent] = {}
        for site, landing, first, off, second in group:
            req(
                any(
                    a <= site and site + 6 == e and pad == landing and k == 0
                    for a, e, pad, k in pads[parent]
                ),
                ("cache cleanup", hex(site)),
            )
            req(
                rel[rip[site]] == 0x8D6EA0 and ops[site].startswith("call "),
                "cache call",
            )
            path = [i.mnemonic for i in code[parent] if landing <= i.address < first]
            req(
                path == ["mov", "lea" if off else "mov"], ("landing path", hex(landing))
            )
            if off == 0:
                at(site - 3, "mov rbx, rdi")
                at(first - 3, "mov rdi, rbx")
            elif off <= 16:
                disp = hex(off) if off > 9 else str(off)
                at(site - 9, f"add rdi, {disp}")
                at(first - 4, f"lea rdi, [rbx + {disp}]")
            else:
                stack = parent == 0x8D3B90
                expr = f"lea rdi, [{'rsp' if stack else 'rbx'} + {off:#x}]"
                at(site - (8 if stack else 12), expr)
                at(first - (8 if stack else 7), expr)
            local[first] = BOXES
            if second:
                if off <= 16:
                    at(first + 5, f"add rbx, {off + 64:#x}")
                    at(second - 3, "mov rdi, rbx")
                else:
                    at(first + 5, f"lea rdi, [rbx + {off + 64:#x}]")
                local[second] = WIDE
    for target in SUBJECTS:
        owners = {p for p, sites in expected.items() if target in sites.values()}
        req(calls[target] == owners, ("parents", hex(target)))
    entries = {hex(s) for s in SUBJECTS}
    for parent, sites in expected.items():
        actual = {
            i.address: int(i.op_str, 0)
            for i in code[parent]
            if i.mnemonic == "call" and i.op_str in entries
        }
        req(actual == sites, ("call sites", hex(parent)))
        for site, target in sites.items():
            at(site, f"call {target:#x}")
    req(sum(map(len, expected.values())) == 20, "call total")


def main():
    verify_subjects(__file__, SUBJECTS)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    b = LinuxBinary(ROOT / ".reference/game/libgraphwarrust.so")
    code, pads, calls = read_image(b)
    ins = [i for seq in code.values() for i in seq]
    ops = {i.address: f"{i.mnemonic} {i.op_str}" for i in ins}
    rip = {i.address: i.address + i.size + i.disp for i in ins if "rip" in i.op_str}
    rel = b.relocs.copy()
    verify(b, code, ops, rip, rel, pads, calls)
    print(
        "Callable.object -> 0x89d230 -> Gd, method -> 0x89d280; 71 normalized bytes match"
    )
    print(
        "Four table cleanups, 20 direct calls in 11 parents; 13 cache call-site records"
    )
    if args.negative:
        variants = [
            (rip, 0x89D248, 0x9B1B80),
            (rel, 0x9B1BD8, 0x89D280),
            (rel, 0x9B1B58, 0x8C1530),
            (ops, 0x9214C9, "call qword ptr [rax + 0x20]"),
            (ops, 0x8C2739, "lea rax, [rax*8 + 0x47]"),
            (ops, 0x8C291A, "mov edx, 8"),
            (ops, 0x8CFC99, "imul rax, rsi, 0x30"),
            (ops, 0x8CFD27, "mov esi, 0x10"),
            (pads, 0x8CB8D0, []),
            (calls, WIDE, calls[WIDE] - {0x8CB540}),
            (ops, 0x8D3AD4, "lea rdi, [rbx + 0x10]"),
            (ops, 0x8BC130, "call 0x8c2730"),
        ]
        for table, pc, value in variants:
            req(table[pc] != value, ("unchanged control", hex(pc)))
            prior, table[pc] = table[pc], value
            try:
                verify(b, code, ops, rip, rel, pads, calls)
            except ValueError:
                pass
            else:
                raise ValueError(("mutation accepted", hex(pc)))
            finally:
                table[pc] = prior
        print("Rejected", len(variants), "in-memory mutations")


if __name__ == "__main__":
    main()
