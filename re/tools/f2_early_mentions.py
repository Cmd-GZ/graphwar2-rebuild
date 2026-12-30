#!/usr/bin/env python3
"""Trace nine Linux low FDEs mentioned only in earlier rows about other entries.

Read-only static checks. Vtable addresses loaded by LEA are not calls. A
structural match neither proves the exact Rust type nor implies game code.
"""

import argparse
from hashlib import sha256

from low_fde_groups import verify_subjects
from low_fde_sites import cohort, req
from v3_gap_b6_backend_drop import parse_elf_eh_frame, parse_lsda
from v3_task_f1_hrest_2hop import ROOT, LinuxBinary

# Entry: (bytes, instructions, direct/GOT callers, relocation slots).
SITES = {
    0x54A640: (24, 7, set(), [0x964A48]),
    0x567050: (229, 64, {0x56AC40}, [0x968550]),
    0x57DCA0: (157, 44, {0x5812D0}, []),
    0x5A4C00: (278, 79, {0x554C00, 0x5981E0}, []),
    0x6260F0: (44, 10, set(), [0x96DE38]),
    0x626120: (47, 11, set(), [0x96DE18]),
    0x627060: (41, 9, {0x617390, 0x6173A0}, [0x9BD760]),
    0x67FBF0: (208, 69, {0x67FFC0}, []),
    0x6BB1E0: (24, 7, set(), [0x974CD8]),
}
SUBJECTS = frozenset(SITES)
TABLES = {  # base: (size, drop, first method, referencing FDE, LEA)
    0x964A48: (32, 0x54A640, 0x539930, 0x54B830, 0x54B867),
    0x974CD8: (32, 0x6BB1E0, 0x6DFC10, 0x6BB6B0, 0x6BC2F6),
    0x968550: (72, 0x567050, 0x5704F0, 0x56AC40, 0x56ADF6),
    0x96DE00: (8, 0, 0x626120, 0x622E40, 0x622E4C),
    0x96DE20: (8, 0, 0x6260F0, 0x622E90, 0x622EB9),
    0x96CBB0: (8, 0, 0x6173A0, 0x5FBD20, 0x5FBD2C),
    0x96CBF0: (8, 0, 0x617390, 0x5FBED0, 0x5FBEF9),
}
FREE = 0x9BA5A0
TARGETS = {
    FREE: 0x528070,
    0x9BAC98: 0x3C2530,
    0x9BD760: 0x627060,
    0x9BA640: 0x9245A0,
    0x9BBD90: 0x923B90,
    0x9BAE10: 0x923C40,
}
# Parent, protected instruction interval, cleanup entry. These are static
# LSDA edges, not evidence that unwinding occurred during a game.
PADS = (
    (0x56AC40, 0x56AE44, 0x56AE59, 0x56AE5B),
    (0x567050, 0x56706A, 0x567070, 0x5670CB),
    (0x567050, 0x567090, 0x567095, 0x5670DE),
    (0x5812D0, 0x5817D3, 0x5817DF, 0x581ADE),
    (0x5812D0, 0x5819DA, 0x5819F2, 0x581ABB),
    (0x57DCA0, 0x57DCE9, 0x57DCEE, 0x57DD26),
    (0x554C00, 0x554C51, 0x554E75, 0x554F1F),
    (0x554C00, 0x554F08, 0x554F1D, 0x554F34),
    (0x67FFC0, 0x67FFF6, 0x67FFFE, 0x6800CD),
    (0x67FBF0, 0x67FC29, 0x67FC2C, 0x67FC6C),
)


def read_linux():
    # LinuxBinary pins the original SHA-256, GOT call and source location.
    b = LinuxBinary(ROOT / ".reference/game/libgraphwarrust.so")
    low = cohort(ROOT / "re/fixtures/v3_task_f2_hrest_rest.tsv")
    sec = b.elf.sec(".eh_frame")
    ranges = parse_elf_eh_frame(b.elf.data, sec["offset"], sec["size"], sec["addr"])
    code, op, rip, pads = {}, {}, {}, set()
    digest = sha256()
    parents = {row[3] for row in TABLES.values()} | {
        p for row in SITES.values() for p in row[2]
    }
    for p in sorted(
        SUBJECTS
        | parents
        | {0x55DE70, 0x539930, 0x6DFC10, 0x5306F0, 0x54B600, 0x6BB360}
    ):
        _, end, lsda = ranges[p]
        raw = b.elf.read(p, end - p)
        code[p] = list(b.md.disasm(raw, p))
        req(
            end == b.fde_by_start[p][0] == p + sum(i.size for i in code[p]),
            f"extent {p:#x}",
        )
        if p in SUBJECTS:
            req(
                int(low[p]["fde_end"], 0) == end
                and (len(raw), len(code[p])) == SITES[p][:2],
                f"F2 {p:#x}",
            )
            digest.update(raw)
        if p in {row[0] for row in PADS}:
            for lo, hi, target, kind in parse_lsda(b.elf.read(lsda, 2048), p, lsda):
                if target and not kind:
                    pads.add((p, lo, hi, target))
        for i in code[p]:
            op[i.address] = (i.mnemonic + " " + i.op_str).strip()
            if "rip" in i.op_str:
                rip[i.address] = i.address + i.size + i.disp
    req(
        digest.hexdigest()
        == "0335faa8d016102476485207339989c176e983333ebecf23f0907baa2a09cda3",
        "nine bodies",
    )
    calls, refs = b.scan_incoming(
        SUBJECTS | TABLES.keys() | {0x3C2530, 0x54B830, 0x56AC40}
    )
    req(calls[0x3C2530] == {0x3C2BC0, 0x3E2830}, "GOT positive")
    for p, (_, _, owners, slots) in SITES.items():
        req(
            calls[p] == owners and not refs[p] and b.target_to_relocs[p] == slots,
            f"references {p:#x}",
        )
    req(calls[0x54B830] == calls[0x56AC40] == {0x55DE70}, "client builder calls")
    for p, suffix, line, col in (
        (0x55DE70, "reqwest-0.12.5/src/async_impl/client.rs", 306, 25),
        (0x6BB6B0, "tiny_http-0.12.0/src/request.rs", 201, 56),
        (0x554C00, "reqwest-0.12.5/src/proxy.rs", 902, 13),
        (0x5812D0, "reqwest-0.12.5/src/blocking/wait.rs", 16, 9),
        (0x5812D0, "reqwest-0.12.5/src/async_impl/response.rs", 161, 54),
    ):
        req(
            any(
                f.endswith(suffix) and (a, c) == (line, col)
                for f, a, c in b.analyze_fde(p)["locs"]
            ),
            suffix,
        )
    words = {
        k: b.relocs.get(k, b.elf.u64(k)) for t in TABLES for k in range(t, t + 32, 8)
    }
    for k in (*TARGETS, 0x964A70, 0x974D00):
        words[k] = b.relocs[k]
    return b, code, op, rip, pads, refs, words


def normalized(insns, expected):
    """Ignore only verified RIP displacements and the unwind resume call."""
    raw, targets = bytearray(), []
    for i in insns:
        chunk = bytearray(i.bytes)
        if "rip" in i.op_str:
            targets.append(i.address + i.size + i.disp)
            req(i.disp_size == 4, "RIP width")
            chunk[i.disp_offset : i.disp_offset + 4] = bytes(4)
        if i.mnemonic == "call" and i.op_str.startswith("0x"):
            targets.append(int(i.op_str, 0))
            req(i.imm_size == 4, "call width")
            chunk[i.imm_offset : i.imm_offset + 4] = bytes(4)
        raw.extend(chunk)
    req(targets == expected, "normalization targets")
    return raw


def evidence(b, code, op, rip, pads, refs, words):
    def at(pc, mnemonic, slot):
        req(op[pc].startswith(mnemonic + " ") and rip[pc] == slot, f"RIP {pc:#x}")

    req(set(PADS) <= pads, "missing cleanup")
    req(TARGETS.items() <= words.items(), "GOT targets")
    for t, (n, drop, f, owner, pc) in TABLES.items():
        req([words[t + k] for k in (0, 8, 16, 24)] == [drop, n, 8, f], f"table {t:#x}")
        req(refs[t] == {owner}, "table owner")
        at(pc, "lea", t)

    # Two byte-buffer owners with the same read loop and separate method tables.
    for a, z, targets in (
        (0x54A640, 0x6BB1E0, [FREE]),
        (0x539930, 0x6DFC10, [0x9BA638]),
    ):
        req(
            normalized(code[a], targets) == normalized(code[z], targets),
            "cursor copies",
        )
    for t, f in ((0x964A70, 0x54B600), (0x974D00, 0x6BB360)):
        req(
            words[t] == f and [op[i.address] for i in code[f]] == ["mov al, 1", "ret"],
            "bool slot",
        )
    for t in (0x54A640, 0x6BB1E0):
        req(op[t + 12] == "mov edx, 1", "byte alignment")
        at(t + 17, "jmp", FREE)

    # The 208-byte helper and a separate HeaderMap-family example.
    targets = [FREE, FREE, 0x94B340, 0x9BA5B8]
    req(
        normalized(code[0x67FBF0], targets) == normalized(code[0x5306F0], targets),
        "header family",
    )
    for pc, m in (
        (0x5670BB, "jmp"),
        (0x567121, "call"),
        (0x57DD06, "call"),
        (0x57DD20, "jmp"),
        (0x5A4CC1, "call"),
        (0x5A4D01, "jmp"),
        (0x68006B, "call"),
    ):
        at(pc, m, FREE)
    anchors = {
        0x55E455: "call 0x54b830",
        0x55F4C8: "call 0x56ac40",
        0x54B85E: "mov qword ptr [rsp + 0x48], 0",
        0x54B876: "call 0x52ba80",
        0x6BC2BE: "mov edi, 0x20",
        0x6BC2ED: "mov qword ptr [r12 + 0x18], 0",
        0x56AD4D: "mov edi, 0x58",
        0x56ADFD: "mov qword ptr [rbx + 0x90], rax",
        0x56AE44: "lea r14, [rsp + 0x10]",
        0x56AE5E: "mov rdi, r14",
        0x56AE61: "call 0x567050",
        0x56705C: "mov rax, qword ptr [rdi + 0x18]",
        0x567060: "lock dec qword ptr [rax]",
        0x567090: "call 0x531a60",
        0x5670A6: "imul rsi, rax, 0x98",
        0x5670FF: "call 0x531a60",
        0x581AD1: "call 0x57dca0",
        0x581AFD: "mov byte ptr [rsp + 0x2e0], 2",
        0x581B05: "lea rdi, [rsp + 0xb0]",
        0x581B0D: "call 0x57dca0",
        0x57DCA4: "movzx eax, byte ptr [rdi + 0x230]",
        0x57DCB4: "movzx eax, byte ptr [rdi + 0x228]",
        0x57DCD2: "jmp 0x57cf20",
        0x57DCE9: "call 0x57b590",
        0x57DD0C: "mov esi, 0x58",
        0x554F22: "lea rdi, [rsp + 0x40]",
        0x554F27: "call 0x5a4c00",
        0x554F3A: "call 0x5a4c00",
        0x5981E7: "lea rdi, [rbx + 0x10]",
        0x5981EB: "call 0x5a4c00",
        0x5A4C44: "pmovmskb r14d, xmm0",
        0x5A4C61: "call 0x5a4270",
        0x5A4CA6: "imul rax, rax, 0x68",
        0x5A4CEE: "mov edx, 0x10",
        0x680019: "mov rdi, qword ptr [rbx + 0x48]",
        0x68001D: "mov r12, qword ptr [rbx + 0x50]",
        0x680049: "call qword ptr [rax + 0x18]",
        0x680051: "mov rax, qword ptr [rbx + 0x40]",
        0x6800EB: "lea rdi, [rbx + 0x40]",
        0x6800EF: "call 0x67fbf0",
        0x67FC22: "lea r12, [rdi + 0x48]",
        0x67FC29: "call qword ptr [rax + 0x18]",
    }
    for pc, s in anchors.items():
        req(op[pc] == s, f"operation {pc:#x}")

    # Three display adapters read the same name table at different depths.
    for p, prefix in (
        (0x6260F0, ["mov rcx, qword ptr [rdi]"]),
        (0x626120, ["mov rcx, qword ptr [rdi]", "mov rcx, qword ptr [rcx]"]),
        (0x627060, []),
    ):
        seq = [i.address for i in code[p]]
        base = "rcx" if prefix else "rdi"
        req(
            [op[x] for x in seq[: len(prefix) + 3]]
            == [
                "mov rax, rsi",
                *prefix,
                f"movzx ecx, byte ptr [{base} + 0x70]",
                "shl ecx, 3",
            ],
            "display indirection",
        )
        at(seq[-6], "lea", 0x1E63D0)
        at(seq[-4], "lea", 0x96E660)
        at(seq[-1], "jmp", 0x9BA640)
    for pc in (0x617393, 0x6173A6):
        at(pc, "jmp", 0x9BD760)
    for pc in (0x622E78, 0x5FBD58):
        at(pc, "call", 0x9BBD90)
    for pc in (0x622EE5, 0x5FBF25):
        at(pc, "call", 0x9BAE10)
    names = (b"SHA1", b"SHA256", b"SHA384", b"SHA512", b"SHA512_256")
    for i, name in enumerate(names):
        ptr, n = b.relocs[0x96E660 + 8 * i], b.elf.u64(0x1E63D0 + 8 * i)
        req(n == len(name) and b.elf.read(ptr, n) == name, "display labels")
    for a in (0x1E61CE, 0x1E46EE):
        req(b.elf.read(a, 10) == b"digest_alg", "display field")


def main():
    verify_subjects(__file__, SUBJECTS)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    data = read_linux()
    evidence(*data)
    print(
        "Linux 2.0.60: 9 F2 extents, 1052 bytes, 300 instructions, 7 tables, 10 protected intervals"
    )
    print("6 cleanup entries and 3 display entries; source labels remain hypotheses")
    if args.negative:
        b, code, op, rip, pads, refs, words = data
        tests = [
            (op, 0x56AE61, "call 0x567530"),
            (op, 0x57DCA4, op[0x57DCB4]),
            (op, 0x5A4CA6, "imul rax, rax, 0x60"),
            (op, 0x6800EF, "call 0x5306f0"),
            (op, 0x626126, "mov rcx, qword ptr [rdi]"),
            (rip, 0x617393, 0x9BA640),
            (words, 0x964A48, 0x6BB1E0),
            (words, 0x974CD8, 0x54A640),
            (words, 0x96DE18, 0x6260F0),
            (words, FREE, 0x528060),
            (refs, 0x968550, {0x54B830}),
        ]
        for obj, k, change in tests:
            before, obj[k] = obj[k], change
            try:
                evidence(*data)
            except ValueError:
                pass
            else:
                raise ValueError(f"accepted mutation {k:#x}")
            finally:
                obj[k] = before
        try:
            evidence(b, code, op, rip, pads - {PADS[-1]}, refs, words)
        except ValueError:
            pass
        else:
            raise ValueError("accepted missing landing pad")
        evidence(*data)
        print("rejected", len(tests) + 1, "in-memory evidence mutations")


if __name__ == "__main__":
    main()
