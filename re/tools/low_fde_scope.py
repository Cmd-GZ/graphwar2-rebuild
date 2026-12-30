#!/usr/bin/env python3
"""Join the historical 682 low FDEs to existing probes by Linux extent.

Counts references separately from checked roles. This is an address index, not
a substitute for rerunning the named probes or resolving every indirect edge.
"""

import argparse
import ast
import csv
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import re

from addr_probe import Ctx, SO_DEFAULT, ghidra_starts
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_MEM, X86_REG_RIP
import low_fde_sites as low
from low_fde_sites import req

TOOLS = Path(low.__file__).resolve().parent
FIXTURES = TOOLS.parent / "fixtures"
# These checks use the role of the entry. Some verify only a method slot;
# the script does not claim that the entire body has been executed.
SCOPE_DIGEST = "50fb1a579e27520d5ae2870fe68297ef08b3926ad070811f0f3934783f216ce5"
ROLE = {
    "f2_packet": (0x57DD40,),
    "f2_drop_names": (0x53B7F0, 0x550260, 0x838E80),
    "f2_high_edges": (0x564860, 0x5940E0),
    "f2_state_tables": (0x5C5F70, 0x5C6530),
    "f2_fmt": (0x5E0850, 0x780060, 0x7805E0, 0x8D5670),
    "f2_tls": (0x8A8450, 0x8A8560),
}
# Off-subject references with separate site, slot, caller or literal checks.
CONTEXT = {
    "fde_dependency_channels": (0x53B7F0, 0x598300, 0x60BB40),
    "fde_dependency_misc": (0x549C90, 0x5C6530, 0x686270),
    "fde_dependency_search": (0x7649C0, 0x764C40, 0x79E4B0, 0x7B9BD0, 0x7DB040),
}
STUB = {"f2_high_edges": (0x565E90, 0x566C20, 0x566E70), "f2_packet": (0x57C3F0,)}
# Prose is not an executable proof. Restrict the join to preselected Linux
# columns. Exclude row ends, competitor builds and numeric address collisions.
TEXT = {
    "v2_task_b_review": ("linux_callers_and_slots", "evidence_detail"),
    "v2_task_c23_parents": ("owner_or_caller", "evidence_detail"),
    "v2_task_e2_short": ("evidence_detail",),
    "v2_task_e13_short": ("evidence_detail",),
    "v3_task_a3_970_audit": ("audit_detail",),
    "v3_task_c2_reexposed": ("owner_or_caller", "evidence_detail"),
    "v3_task_d_short14": ("evidence_detail",),
    "v3_task_e_ruststd": ("evidence_detail",),
    "v3_task_f1_hrest_2hop": ("out_sigs", "evidence_detail"),
}


def rows(name):
    with (FIXTURES / (name + ".tsv")).open(encoding="utf-8") as f:
        yield from csv.DictReader(
            (s for s in f if not s.startswith("#")), delimiter="\t"
        )


def join():
    current = low.cohort(FIXTURES / "v3_task_f2_hrest_rest.tsv")
    keys = {a: int(v["fde_end"], 16) for a, v in current.items()}
    historical = {
        int(r["fde_start"], 16): int(r["fde_end"], 16)
        for r in rows("v2_task_h_missing_fdes")
    }
    req(all(historical[a] == b for a, b in keys.items()), "V2 extent changed")
    labels = defaultdict(lambda: defaultdict(set))
    for task, links in [("role", ROLE), ("context", CONTEXT), ("stub", STUB)]:
        for name, items in links.items():
            tree = ast.parse((TOOLS / (name + ".py")).read_text(encoding="utf-8"))
            constants = {
                n.value
                for n in ast.walk(tree)
                if isinstance(n, ast.Constant) and type(n.value) is int
            }
            for p in items:
                req(p in keys and p in constants, (name, hex(p)))
                labels[p][task].add(name)
    for name, columns in TEXT.items():
        for row in rows(name):
            for col in columns:
                for literal in re.findall(r"\b0x[0-9a-f]{6}\b", row[col], re.I):
                    p = int(literal, 0)
                    if p in keys:
                        labels[p]["mention"].add(
                            name
                            + "@"
                            + (row.get("addr") or row.get("fde_start") or "?")
                        )
    return keys, labels


def incoming(ctx, keys):
    ins = Cs(CS_ARCH_X86, CS_MODE_64)
    ins.detail = True
    text = ctx.elf.sec(".text")
    tx = text["addr"]
    top = tx + text["size"]
    rows = []
    # Keep loads and LEAs distinct from direct branches or GOT calls.
    req(sum(tx <= p < top for p, n in ctx.fde_ranges) == 13426, "Linux .text FDE count")
    for p, n in ctx.fde_ranges:
        if not tx <= p < top:
            continue
        code = ctx.read(p, n)
        consumed = 0
        for a, width, m, args in low.DECODER.disasm_lite(code, p):
            consumed += width
            slot = 0
            if (m.startswith("j") or m == "call") and args.startswith("0x"):
                dest = int(args, 0)
                if p <= dest < p + n:
                    continue
            elif "rip" in args:
                [i] = ins.disasm(code[a - p : a - p + width], a)
                [slot] = [
                    a + width + v.mem.disp
                    for v in i.operands
                    if v.type == X86_OP_MEM and v.mem.base == X86_REG_RIP
                ]
                dest = ctx.rel.get(slot, slot)
            else:
                continue
            if (
                dest in keys
                or dest in (0x8A5030, 0x3C2530)
                or (p in keys and tx <= dest < 0x528000)
            ):
                rows.append((p, a, m, slot, dest))
        req(consumed == n, ("partial disassembly", p))
    slots = [(slot, dest) for slot, dest in sorted(ctx.rel.items()) if dest in keys]
    return rows, slots


def verify(edges, slots, keys):
    req(
        any(row[1:] == (0x3C30C1, "call", 0x9BAC98, 0x3C2530) for row in edges),
        "GOT positive",
    )
    selected = [(p, a, m, s, t) for p, a, m, s, t in edges if t in keys]
    req(
        {t for *_, t in selected} | {t for _, t in slots} == set(keys),
        "missing references",
    )
    req(
        len({t for *_, t in selected}) == 570
        and len(slots) == 305
        and len({p for _, p in slots}) == 250,
        "reference cohort",
    )
    req(
        not any(p in keys and t < 0x528000 for p, a, m, s, t in edges),
        "unexpected backwards edge",
    )
    near = [(p, a, m, t) for p, a, m, s, t in selected if p < 0x528000]
    req(
        near
        == [
            (0x3BDC10, 0x3BDEAD, "mov", 0x7805E0),
            (0x3ED890, 0x3EDAA3, "mov", 0x8D5670),
            (0x3EDB00, 0x3EDC86, "mov", 0x8D5670),
            (0x3EDCE0, 0x3EDE4E, "mov", 0x8D5670),
            (0x47AC80, 0x47AC83, "jmp", 0x8D5670),
        ],
        "low-address source set",
    )
    outer = [r for r in edges if r[-1] == 0x8A5030]
    callers = {p for p, a, m, s, t in outer if m == "call" and s == 0x9BB760}
    req(len(outer) == len(callers) == 90 and max(callers) < 0x528000, "CallError sites")
    req(
        [r for r in selected if r[-1] == 0x8C21E0]
        == [(0x8A5030, 0x8A512B, "call", 0, 0x8C21E0)]
        and not any(t == 0x8C21E0 for _, t in slots),
        "cleanup caller",
    )
    return selected


def check(negative):
    keys, labels = join()
    ctx = Ctx(SO_DEFAULT)
    starts = set(ghidra_starts())
    hits = low.validate(ctx, starts)
    req(len(hits) == 130 and not starts.intersection(keys), "low FDE denominator")
    req(all(ctx.fde_extent(p) == (p, q) for p, q in keys.items()), "low FDE extents")
    all_starts = hits.keys() | {low.PREVIOUS} | low.ALIGNED
    selected = defaultdict(list)
    for p in sorted(all_starts):
        selected[ctx.owner(p)].append(p)
    req(len(selected) == 56, "split parents")
    old = defaultdict(set)
    for row in rows("fde_review"):
        p = int(row["fde_start"], 16)
        if p not in keys:
            continue
        req(int(row["fde_end"], 16) == keys[p], "fde_review extent")
        old[p].add(row["probe"])
    req(
        len(old) == 54 and selected.keys() - old.keys() == {0x5C6530, 0x850660},
        "parent mismatch",
    )
    edges, slots = incoming(ctx, keys)
    refs = verify(edges, slots, keys)
    if negative:
        for cmd in (
            [r for r in edges if r[1] != 0x3C30C1],
            [r for r in edges if r[1] != 0x8A512B],
            edges + [(0x3C2530, 0x3C2532, "call", 0, 0x8C21E0)],
            edges + [(0x8C21E0, 0x8C21E2, "call", 0, 0x3C2530)],
        ):
            try:
                verify(cmd, slots, keys)
            except ValueError:
                pass
            else:
                raise AssertionError("negative accepted")
    count = Counter(row[-1] for row in refs)
    nslots = Counter(t for s, t in slots)
    result = []
    for p, q in sorted(keys.items()):
        flags = labels[p]
        tier = next(
            (k for k in ("role", "context", "mention", "stub") if flags.get(k)),
            "screen",
        )
        result.append(
            (
                hex(p),
                hex(q),
                tier,
                str(count[p]),
                str(nslots[p]),
                str(len(selected.get(p, ()))),
                ",".join(sorted(old[p])) or "-",
                *(
                    ",".join(sorted(flags.get(k, ()))) or "-"
                    for k in ("role", "context", "mention", "stub")
                ),
            )
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--tsv", type=Path)
    args = parser.parse_args()
    out = check(args.negative)
    req(
        Counter(r[2] for r in out)
        == {"role": 14, "context": 9, "mention": 32, "stub": 4, "screen": 623},
        "historical tiers",
    )
    req(
        tuple(sum(int(row[i]) for row in out) for i in (3, 4, 5)) == (1207, 305, 153),
        "reference, relocation and interior counts",
    )
    print("Linux low FDEs", len(out), Counter(r[2] for r in out))
    print("With Ghidra interiors", Counter(r[2] for r in out if int(r[5])))
    export = (
        "start end tier refs slots interiors fde_review roles context mentions stubs".replace(
            " ", "\t"
        )
        + "\n"
        + "".join("\t".join(r) + "\n" for r in out)
    )
    digest = sha256(export.encode()).hexdigest()
    req(
        digest == SCOPE_DIGEST,
        "historical index",
    )
    print(
        "Reference targets 570, relocation targets 250, both 138. 90 CallError sites -> one cleanup call"
    )
    print("1207 instruction references, 305 relocation slots, 153 interior labels")
    print("Index", digest)
    if args.tsv:
        args.tsv.write_text(export, encoding="utf-8")
    if args.negative:
        print("4 negative controls rejected")


if __name__ == "__main__":
    main()
