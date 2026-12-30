#!/usr/bin/env python3
"""Check how 14 previously cited low FDEs are referenced. Static Linux 2.0.60 only.

The historical classifier treats most references to deallocation as drop glue.
Check the distinction between call targets, registered pointers, table methods
and formatters. This does not execute a callback or count a probe as having run.
"""

import argparse
from functools import lru_cache

from low_fde_groups import verify_subjects
from low_fde_sites import cohort, req
from v2_task_d12_calls import LinuxElf, REPO_ROOT

# Target -> one actual direct caller and the site inside that caller.
CALLED = {
    0x53B7F0: (0x52DA20, 0x52DA8A),
    0x550260: (0x54E050, 0x54E344),
    0x564860: (0x57A150, 0x57A346),
    0x57DD40: (0x57A7B0, 0x57AC5C),
    0x5940E0: (0x583490, 0x587090),
    0x838E80: (0x837DD0, 0x837EEF),
}
# The middle method connects two low FDEs and is not an additional subject.
STATE = {
    0x5C5F70: (0x96ADF0, 0x5CC740, 440, 0x5C614C, "r14", "r12", 0x96AE38),
    0x5C6780: (0x96AE38, 0x5CC870, 440, 0x5C706F, "r13", "rax", 0x96AE80),
    0x5C6530: (0x96AE80, 0x5CC860, 120, 0x5C656D, "r14", "rbx", 0x96AE80),
}
REGISTERED = {
    0x8A8450: (0x8A8180, 0x8A831F, 0x8A845B, 0x38),
    0x8A8560: (0x8A7FA0, 0x8A808F, 0x8A8564, 0x28),
}
FORMAT = {
    0x5E0850: (0x964688, 0x9646B0),
    0x780060: (0x9BE7B8,),
    0x7805E0: (0x9BAC08,),
    0x8D5670: (0x957718, 0x9B2DB8, 0x9BB1D8),
}
SUBJECTS = (
    frozenset(CALLED) | REGISTERED.keys() | FORMAT.keys() | (STATE.keys() - {0x5C6780})
)


def audit(e, rows, rel, code):
    req(len(SUBJECTS) == 14 and SUBJECTS <= rows.keys(), "low cohort")
    for p in SUBJECTS:
        req(e.fde_map[p] == int(rows[p]["fde_end"], 16), ("extent", hex(p)))
    req(
        rel.get(0x9BAC98) == 0x3C2530
        and code(0x3C2BC0)[0x3C30C1] == ("call", 0x9BAC98),
        "GOT",
    )
    req(rel.get(0x9BA5A0) == 0x528070 and rel.get(0x9BADC0) == 0x924DA0, "helper slots")

    for p, (caller, site) in CALLED.items():
        req(code(caller)[site] == ("call", hex(p)), "direct drop site")
    # Taking the address of the table is not another direct call to its first word.
    req(code(0x583490)[0x5845AA] == ("lea", 0x969A50), "table address")
    req(
        (rel[0x969A50], e.u64(0x969A58), rel[0x969A68]) == (0x5940E0, 352, 0x59ACD0),
        "map table",
    )

    for p, (table, drop, size, pc, dst, obj, next_table) in STATE.items():
        req(
            (rel[table], e.u64(table + 8), e.u64(table + 16), rel[table + 24])
            == (drop, size, 8, p),
            "method versus drop",
        )
        req(e.rel_by_target[p] == [table + 24], "unique method slot")
        ops = code(p)
        req(
            (ops[pc - 4], ops[pc], ops[pc + 7], ops[pc + 11])
            == (
                ("mov", f"qword ptr [{dst} + 8], {obj}"),
                ("lea", next_table),
                ("mov", f"qword ptr [{dst} + 0x10], rax"),
                ("mov", f"byte ptr [{dst}], 0x16"),
            ),
            "table result",
        )

    for p, (owner, pc, tag, offset) in REGISTERED.items():
        ops = code(owner)
        req(
            (ops[pc], ops[pc + 7], ops[pc + 10], rel[0x9BC1C0])
            == (
                ("lea", p),
                ("mov", "rdi, rbx"),
                ("call", 0x9BC1C0),
                0x908BA0,
            )
            and e.rd(pc, 3) == b"\x48\x8d\x35",
            "register argument",
        )
        field = f"byte ptr [rdi + {offset:#x}]"
        req(
            (code(p)[tag], code(p)[tag + 4])
            == (
                ("movzx", "eax, " + field),
                ("mov", field + ", 2"),
            ),
            "destructor state",
        )

    for p, slots in FORMAT.items():
        req(
            tuple(e.rel_by_target[p]) == slots and all(rel[a] == p for a in slots),
            "format slot",
        )
        calls = sum(op == ("call", 0x9BADC0) for op in code(p).values())
        req(
            calls == {0x5E0850: 3, 0x780060: 4, 0x7805E0: 4, 0x8D5670: 0}[p],
            "format calls",
        )
    req(
        rel[0x964670] == rel[0x964690] == 0x549A60 and rel[0x9646B8] == 0x964670,
        "format header",
    )
    req(code(0x77FA10)[0x77FA13] == ("jmp", 0x9BE7B8), "forwarding jump")
    req(code(0x3BDC10)[0x3BDEAD] == ("mov", 0x9BAC08), "format argument")
    req(
        code(0x3ED890)[0x3EDAA3] == ("mov", 0x9BB1D8)
        and code(0x47AC80)[0x47AC83] == ("jmp", 0x9BB1D8)
        and code(0x8D5670)[0x8D5697] == ("jmp", 0x9BA640)
        and rel[0x9BA640] == 0x9245A0,
        "variant format",
    )
    old = {
        p for p in SUBJECTS if rows[p]["h_struct_family"] == "dealloc_drop_glue_gt64"
    }
    frees = {
        p
        for p in SUBJECTS
        if any(arg == 0x9BA5A0 and m in ("call", "jmp") for m, arg in code(p).values())
    }
    req(old == frees == SUBJECTS - {0x7805E0, 0x8D5670}, "historical shape")
    req(
        old - CALLED.keys() - REGISTERED.keys()
        == {0x5C5F70, 0x5C6530, 0x5E0850, 0x780060},
        "non-drop roles",
    )


def main():
    verify_subjects(__file__, SUBJECTS)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    e = LinuxElf(REPO_ROOT / ".reference/game/libgraphwarrust.so")
    rows = cohort(REPO_ROOT / "re/fixtures/v3_task_f2_hrest_rest.tsv")

    @lru_cache(None)
    def code(p):
        ins = e.disasm_fde(p)
        req(
            ins[0].address == p and ins[-1].address + ins[-1].size == e.fde_map[p],
            "partial decode",
        )
        return {i.address: (i.mnemonic, e.rip_target(i) or i.op_str) for i in ins}

    audit(e, rows, e.rel, code)
    print(
        "14 prior roles: 6 cleanup calls, 2 registration arguments, 2 state methods, 4 formatters"
    )
    print(
        "12 with deallocation references, including methods 5c5f70/5c6530 and formatters 5e0850/780060"
    )
    if args.negative:
        for p, site, replacement, expected in (
            (0x57A7B0, 0x57AC5C, ("call", "0x43cf50"), "direct drop site"),
            (0x583490, 0x5845AA, ("call", 0x969A50), "table address"),
            (0x5C5F70, 0x5C614C, ("lea", 0x96AE80), "table result"),
            (0x5C6530, 0x5C6574, ("mov", "qword ptr [r14 + 8], rax"), "table result"),
            (0x8A8180, 0x8A831F, ("lea", 0x8A8560), "register argument"),
            (
                0x8A8560,
                0x8A8568,
                ("mov", "byte ptr [rdi + 0x38], 2"),
                "destructor state",
            ),
            (0x3BDC10, 0x3BDEAD, ("call", 0x9BAC08), "format argument"),
            (0, 0, None, "method versus drop"),
        ):
            table = e.rel if p else e.rel | {0x96AE80: 0x5C6530, 0x96AE98: 0x5CC860}

            def changed(a):
                return code(a) | {site: replacement} if a == p else code(a)

            try:
                audit(e, rows, table, changed)
            except ValueError as exc:
                req(str(exc) == expected, (expected, str(exc)))
            else:
                raise ValueError(f"missed negative: {expected}")
        print("8 negative controls rejected")


if __name__ == "__main__":
    main()
