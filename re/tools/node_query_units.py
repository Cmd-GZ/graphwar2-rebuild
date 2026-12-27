#!/usr/bin/env python3
"""Reconcile C-20 without changing the frozen address classification.

Execute all original Linux standalone lookup specializations on a simulated
tree. Independently check static caller and type multiplicities in the three
other 2.0.60 images. This does not extend player execution coverage.
"""

import argparse
from collections import Counter
import json
from pathlib import Path

from capstone.x86 import X86_OP_IMM
from node_query_sites import COUNTS, N1_COUNTS, android_calls, edges, typed
from check_status import rows as table
from cyclic_sites import TYPED
from function_coverage import NA_STRONG
from graphwar_nodes_oracle import OUT, Oracle, ReadyLookups, check_library
from linux_oracle import REF_DIR, ROOT
from macos_history import method_key
from macos_symbols import images
from replay_owner import eq
from v2_task_d12_calls import LinuxElf

METHOD = "graphwar_nodes::GraphwarNodes::get_node_by_name"
SOURCE = "src/graphwar_nodes.rs"
CYCLIC = {"GraphwarPlayScreenControl", "GraphwarAudioControl"}


def frozen(rows):
    # M8 copies the earlier F3 audit. Only these seven were in its scope.
    weak = {a for a, r in rows.items() if r["target"] in N1_COUNTS}
    eq(len(weak), 7)
    old = (ROOT / "fixtures/f3_triage.tsv").read_text().splitlines()
    prior = [s.split("\t")[0] for s in old if f"\t{METHOD}\t" in s]
    eq(Counter(prior), Counter(weak))
    full = table("na_ledger_full")
    na = {r["vaddr"]: r for r in full}
    eq((len(full), len(na)), (527, 527))
    eq({a for a, r in na.items() if r["name"] == METHOD}, rows.keys())
    exclude = {a for a, r in na.items() if r["category"].startswith("na:")}
    strong = {a for a, r in na.items() if r["category"] in NA_STRONG}
    eq(exclude - strong, weak)
    eq((len(exclude), len(strong)), (101, 94))

    lines = table("function_coverage", header=False)
    fc = {r[0]: r for r in lines}
    eq(len(lines), 527)
    eq(fc.keys(), na.keys())
    f1 = {a for a, r in fc.items() if r[6] == "F1"}
    eq(f1, na.keys() - exclude)
    locations = {fc[a][5].split("(")[0] for a in f1}
    pin_rows = [r for r in table("addr_pins") if r["note"] == METHOD]
    eq(len(pin_rows), len(rows))
    pins = {r["vaddr"]: r for r in pin_rows}
    eq(pins.keys(), rows.keys())
    shared = [
        r
        for r in table("shared_entries")
        if r["recorded_parent"] == "GraphwarNodes::get_node_by_name"
    ]
    eq(
        Counter((r["addr"], r["detail"]) for r in shared),
        Counter((a, rows[a]["target"]) for a in rows.keys() - weak),
    )
    (landing,) = {r["pin"] for r in shared}
    path, line = landing.split(":")
    eq(path, SOURCE)
    definition = (ROOT.parent / path).read_text().splitlines()[int(line) - 1]
    eq(definition.strip(), "pub fn get_node_by_name<T>(")
    eq(locations | {landing}, locations)

    global_rows = table("global_triage")
    triage = {r["addr"]: r for r in global_rows}
    eq(len(triage), len(global_rows))
    for a, row in rows.items():
        excluded = a in weak
        bucket = "F3" if excluded else "F1"
        category = "na:other" if excluded else "real-missing"
        eq((na[a]["grade_before"], na[a]["category"]), (bucket, category))
        eq((fc[a][3], fc[a][4]), ("graphwar_nodes.rs", SOURCE))
        if excluded:
            tag, number = na[a]["origin"].split(":")
            eq(tag, "T82")
            evidence = old[int(number) - 1].split("\t")
            eq((evidence[0], evidence[1], evidence[4]), (a, METHOD, category))
            eq(fc[a][11].startswith("N1："), True)
        else:
            eq(na[a]["origin"], "T172:none")
        eq(
            (pins[a]["file"], pins[a]["impl_type"], pins[a]["fn_name"], pins[a]["role"]),
            (SOURCE, "GraphwarNodes", "get_node_by_name", "N1:na:other" if excluded else "F1"),
        )
        eq(
            (fc[a][1], fc[a][5].split("(")[0], fc[a][6], fc[a][13]),
            (METHOD, "" if excluded else landing, bucket, category),
        )
        g = triage[a]
        eq(
            (g["name"], g["size_fde"], g["cls"], g["sub"], int(g["callers"])),
            (
                METHOD,
                na[a]["size"],
                category if excluded else "implemented",
                bucket,
                len(row["callsites"]),
            ),
        )
    print(
        f"A {len(f1)}/{len(na)}, B {len(f1)}/{len(na) - len(exclude)}, "
        f"B' {len(f1)}/{len(na) - len(strong)}, R6 {len(locations)}, C-20 adds no landing"
    )
    return triage


def cyclic(key):
    hooks = {}
    for row in table("cyclic_sites"):
        if row["owner"] not in CYCLIC:
            continue
        addr = row[key] if key in ("linux", "android") else row[key].split(">")[1].split(":")[0]
        eq(int(addr, 16) in hooks, False)
        hooks[int(addr, 16)] = (row["module"], row["owner"], row["closure"])
    eq(len(hooks), len(CYCLIC))
    eq({owner for _, owner, _ in hooks.values()}, CYCLIC)
    return hooks


def linux(rows, triage):
    elf = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    entries = {int(a, 16): r for a, r in rows.items()}
    # Decode the nine RIP-relative displacements and four direct calls.
    # Even the shorter fixed-name specialization has the same twelve
    # common destinations. Only the recursive callee varies.
    model = elf.rd(0x3AAEA0, 0xF9)
    for pc, r in entries.items():
        if r["target"] in N1_COUNTS:
            eq(triage[hex(pc)]["size_fde"], "0xf9")
            observed = elf.rd(pc, 0xF9)
            eq(sum(x != y for x, y in zip(observed, model)), 0 if pc == 0x3AAEA0 else 26)
        eq(elf.fde_of(pc), (pc, pc + int(triage[hex(pc)]["size_fde"], 16)))
        eq([loc for loc in elf.fn_locations(pc) if loc[0].startswith("src/")], [(SOURCE, 8, 62)])
        ops = elf.disasm_fde(pc)
        rip = [p for i in ops if (p := elf.rip_target(i)) is not None]
        direct = [
            i.operands[0].imm
            for i in ops
            if i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM
        ]
        eq(
            rip,
            [
                0x1BD8F2,
                0x9BA7D0,
                0x9BA7D8,
                0x951678,
                0x9BA870,
                0x1BD8FC,
                0x952598,
                0x9512C8,
                0x9BA678,
            ],
        )
        eq(direct, [0x4068F0, 0x405A60, 0x448170, int(r["rec"], 16)])

    sec = elf.secs[".text"]
    control = []
    sites = Counter()
    for edge in edges(
        elf.rd(sec["addr"], sec["size"]),
        sec["addr"],
        elf.fde_lo,
        entries.keys() | {0x3C2530},
        elf.rel,
    ):
        eq(elf.fde_of(edge.site)[0], edge.owner)
        if edge.target == 0x3C2530:
            if (
                elf.rd(edge.site, 2) == b"\xff\x15"
                and elf.rip_target(next(elf.md.disasm(elf.rd(edge.site, 6), edge.site))) == 0x9BAC98
            ):
                control.append(edge.site)
            continue
        eq(edge.op, "call")
        sites[hex(edge.site), hex(edge.owner), hex(edge.target)] += 1
    eq(control, [0x3C30C1, 0x3E2D35])
    eq(sites, Counter((s, o, a) for a, r in rows.items() for s, o, _ in r["callsites"]))
    aliases = cyclic("linux")
    uses = Counter()
    for site, owner, addr in sites:
        label = triage[owner]["name"].replace(".rs::", "::")
        if int(owner, 16) in aliases:
            label = aliases[int(owner, 16)]
        if label == "—":
            raise ValueError(f"Unnamed caller at {site}")
        uses[label, rows[addr]["target"]] += 1
    by_type = Counter(t for _, t in uses.elements())
    eq(dict(by_type), COUNTS | N1_COUNTS)
    eq((len(sites), len({o for _, o, _ in sites})), (80, 37))
    eq((uses.total(), sum(n for (o, _), n in uses.items() if isinstance(o, tuple))), (80, 6))
    print(
        f"Linux {len(sites)} call sites, {len({o for _, o, _ in sites})} caller addresses, "
        f"F1 {sum(COUNTS.values())}, N1 {uses.total() - sum(COUNTS.values())}"
    )
    return by_type, uses


def android(rows, counts):
    entries, calls = android_calls(counts)
    matches = [r for r in table("denom_outside") if r["src_fn_group"] == METHOD]
    eq(Counter(int(r["android_addr"], 16) for r in matches), Counter(entries.keys()))
    for r in matches:
        eq((r["verdict"], r["linux_pair"]), ("denom:in", "K-join:" + ";".join(sorted(rows))))
    aliases = cyclic("android")
    uses = Counter()
    for e, symbols in calls:
        eq(e.op, "bl")
        if e.owner in aliases:
            (n,) = symbols
            eq(n["demangled"].startswith("alloc::rc::Rc<T,A>::new_cyclic_in::"), True)
            label = aliases[e.owner]
        else:
            (n,) = [n for n in symbols if n["game"]]
            label = "::".join(n[k] for k in ("module", "type", "method"))
        uses[label, entries[e.target]] += 1
    return uses


def mac(arch, image, counts):
    symbols = [(pc, name) for name, addresses in image.names.items() for pc in addresses]
    entries = typed(symbols, "get_node_by_name", counts)
    eq(sum("::GraphwarNodes>::get_node_by_name::<" in name for _, name in symbols), 11)
    rec = typed(symbols, "get_node_by_name_rec", counts)
    names = dict(symbols)
    aliases = cyclic("2.0.60_" + arch)
    linked, uses = Counter(), Counter()
    for e in edges(
        image.data[: image.starts[-1]],
        0,
        image.starts,
        entries.keys() | rec.keys(),
        arm=arch == "arm64",
    ):
        if e.owner in entries:
            eq(rec[e.target], entries[e.owner])
            linked[entries[e.owner]] += 1
        if e.target in entries:
            eq(e.op, "bl" if arch == "arm64" else "call")
            label = method_key(names[e.owner])
            if e.owner in aliases:
                label = TYPED.fullmatch(names[e.owner]).groups()
                eq(aliases[e.owner], label)
            uses[label, entries[e.target]] += 1
    eq(linked, Counter(counts.keys()))
    return uses


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--library", type=Path, required=True, help="unstripped Linux debug gdext library"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    observed = Oracle().collect()
    eq(observed, [json.loads(line) for line in OUT.read_text().splitlines()])
    check_library(args.library, observed, False, ReadyLookups().verify(observed))
    rows = {r["entry"]: r for r in observed if "entry" in r}
    eq((len(rows), len({r["target"] for r in rows.values()})), (11, 11))
    counts, expected = linux(rows, frozen(rows))
    eq(android(rows, counts), expected)
    slices = images()
    eq(set(slices), {"arm64", "x86_64"})
    for arch, image in slices.items():
        eq(mac(arch, image, counts), expected)
    print("Linux, Android and both Mac slices: 11 standalone types and 80 static calls per image")


if __name__ == "__main__":
    main()
