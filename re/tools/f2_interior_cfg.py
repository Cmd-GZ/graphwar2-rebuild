#!/usr/bin/env python3
"""Classify 118 marked Linux interior addresses in 45 low F2 unwind ranges.

Read-only. An edge to a table or cleanup path is not an observed runtime call.
Exact normalized code matches identify possible roles, not unique source names.
"""

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import csv
from hashlib import sha256
from pathlib import Path
from struct import iter_unpack
import subprocess

from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RIP

from addr_probe import Ctx, ghidra_starts
from f2_fmt import CS, shape
from f2_packet import fdes, pads
from linux_history_names import LINUX, demangle
import low_fde_sites as low
from low_fde_groups import verify_subjects
from low_fde_sites import req
from player_machine import player_elf_machines, rustc_196

# Prior fmt, drop, edge, state and stub checks in the 56-parent subset.
PREVIOUS = {
    0x550260,
    0x564860,
    0x566C20,
    0x5C5F70,
    0x5C6530,
    0x5E0850,
    0x780060,
    0x7805E0,
    0x8A8450,
}
# First signed relative entry, number of checked words. Adjacent tables may abut.
TABLES = {
    0x547DC0: (0x1C711C, 20),
    0x547FA0: (0x1C716C, 11),
    0x5480C0: (0x1C7198, 21),
    0x548350: (0x1C71EC, 13),
    0x54B1A0: (0x1C7290, 22),
    0x5B21A0: (0x1DF7C8, 41),
    0x5D8D20: (0x1E081C, 36),
    0x5D9050: (0x1E08AC, 6),
    0x5D9100: (0x1E08C4, 21),
    0x5DBB00: (0x1E096C, 22),
    0x5DF210: (0x1E1F74, 21),
    0x5DF480: (0x1E1FC8, 13),
    0x7A1060: (0x25E680, 7),
}
ALIGNED = {
    "table": {0x547F28, 0x5B2243, 0x5B23C0, 0x5B2450, 0x5B2540},
    "next": {0x547FE5, 0x548418, 0x54B294, 0x54B3AD, 0x5DF5B6},
    "jump": {0x5AD8C0, 0x6970B0},
    "jump+next": {0x54B422, 0x54B43F},
}
AUX = {
    0x9BA5A0: (0x528070, "__rustc::__rust_dealloc"),
    0x9BA640: (0x9245A0, "<core::fmt::Formatter>::write_str"),
    0x9BA650: (0x923430, "<core::fmt::Formatter>::debug_tuple_field1_finish"),
    0x9BAE10: (0x923C40, "<core::fmt::Formatter>::debug_struct_field2_finish"),
    0x9BADC0: (0x924DA0, "core::fmt::write"),
}


def cohort(m):
    hits = low.validate(m, set(ghidra_starts()))
    points = defaultdict(list)
    for a in sorted(hits.keys() | {low.PREVIOUS} | low.ALIGNED):
        points[m.owner(a)].append(a)
    req(len(points) == 56 and PREVIOUS <= points.keys(), "all low parents")
    other = {p for p in points if m.fde_extent(p)[1] - p in (24, 71, 73, 126, 130, 208)}
    req(other == {0x554F70, 0x5E0700}, "previous length groups")
    keep = {p: m.fde_extent(p)[1] for p in points.keys() - PREVIOUS - other}
    req(
        len(keep) == 45 and sum(len(points[p]) for p in keep) == 118,
        "selected intervals",
    )
    return dict(sorted(keep.items())), points


def references(m, keys):
    code = m.elf.sec(".text")
    lo = code["addr"]
    starts = sorted(keys)
    got = set(keys) | {0x3C2530}
    refs, slots, inner = [], [], []

    def identify(t):
        if not starts[0] <= t < keys[starts[-1]]:
            return None
        p = starts[bisect_right(starts, t) - 1]
        return p if t < keys[p] else None

    for s, t in sorted(m.rel.items()):
        p = identify(t)
        if p:
            if t == p:
                slots.append((s, t))
            else:
                inner.append(("reloc", hex(s), hex(t)))
    ranges = [(p, n) for p, n in m.fde_ranges if lo <= p < lo + code["size"]]
    req(len(ranges) == 13426, "FDE count")
    for p, n in ranges:
        raw = m.read(p, n)
        stop = p
        for pc, k, op, args in low.DECODER.disasm_lite(raw, p):
            stop = pc + k
            s = 0
            if op.startswith(("j", "loop")) or op == "call":
                if args.startswith("0x"):
                    t = int(args, 16)
                    if p <= t < p + n:
                        continue
                elif "rip" not in args:
                    continue
            elif "rip" not in args:
                continue
            if "rip" in args:
                [i] = CS.disasm(raw[pc - p : stop - p], pc)
                [s] = [
                    stop + o.mem.disp
                    for o in i.operands
                    if o.type == X86_OP_MEM and o.mem.base == X86_REG_RIP
                ]
                t = m.rel.get(s, s)
            if t in got:
                refs.append((p, pc, op, s, t))
            elif a := identify(t):
                inner.append(("rip" if s else "branch", hex(pc), hex(t), hex(a)))
        req(stop == p + n, "incomplete decode")
    return refs, slots, inner


def verify(keys, refs, slots, inner):
    req((0x3C2BC0, 0x3C30C1, "call", 0x9BAC98, 0x3C2530) in refs, "GOT control")
    rows = [r for r in refs if r[-1] in keys]
    req(not inner, ("incoming to interior", inner))
    req(
        {r[-1] for r in rows} | {t for _, t in slots} == keys.keys(),
        "parent without reference",
    )
    req(
        Counter((op, s != 0, s == t) for _, _, op, s, t in rows)
        == {
            ("call", False, False): 44,
            ("lea", True, True): 8,
            ("lea", True, False): 5,
            ("jmp", True, False): 1,
        }
        and len(slots) == 21,
        "reference types",
    )
    return rows


def dispatch(m, p, seq, j):
    b, c, d, t = seq[j - 3 : j + 1]
    req(
        [i.mnemonic for i in (b, c, d, t)] == ["lea", "movsxd", "add", "jmp"],
        "relative dispatch",
    )
    i, r = t.op_str, b.op_str.split(",")[0]
    req(
        b.op_str.startswith(r + ", [rip ")
        and c.op_str == f"{i}, dword ptr [{r} + {i}*4]"
        and d.op_str == f"{i}, {r}",
        "dispatch registers",
    )
    base, count = TABLES[p]
    req(base == b.address + b.size + b.operands[1].mem.disp, "table base")
    return [base + k for (k,) in iter_unpack("<i", m.rd(base, 4 * count))]


def flow(m, p, q, fde):
    seq = list(CS.disasm(m.rd(p, q - p), p))
    ins = {i.address: i for i in seq}
    edges = defaultdict(list)
    tables = []
    used = []
    for j, i in enumerate(seq):
        a = i.address
        if i.mnemonic.startswith("j"):
            op = i.operands[0]
            if op.type == X86_OP_IMM and p <= op.imm < q:
                edges[a].append((op.imm, "jump"))
            if op.type == X86_OP_REG:
                table = dispatch(m, p, seq, j)
                req(set(table) <= ins.keys(), "off-boundary table word")
                tables.append(table)
                edges[a].extend((x, "table") for x in table)
        if i.mnemonic not in ("jmp", "ret", "ud2", "int3") and a + i.size < q:
            edges[a].append((a + i.size, "next"))
        for x in i.operands:
            if x.type == X86_OP_MEM and x.mem.base == X86_REG_RIP:
                slot = a + i.size + x.mem.disp
                if slot in AUX:
                    req(m.rel.get(slot) == AUX[slot][0], "helper slot")
                    used.append((i.mnemonic, slot))
    req(len(tables) == int(p in TABLES), "dispatch count")
    req(bool(used) and len({s == 0x9BA5A0 for _, s in used}) == 1, "helper family")
    landings = pads(m, fde, p) if fde[p][2] else []

    def walk(unwind):
        todo = [(p, "entry")]
        seen = defaultdict(set)
        while todo:
            pc, kind = todo.pop()
            req(pc in ins, "control flow alignment")
            if pc not in seen:
                todo.extend(edges[pc])
                if unwind and ins[pc].mnemonic == "call":
                    todo.extend(
                        (landing, "pad")
                        for lo, hi, landing, _ in landings
                        if landing and lo <= pc < hi
                    )
            seen[pc].add(kind)
        return seen

    hot, both = walk(False), walk(True)
    req(
        all(ins[a].mnemonic == "nop" for a in ins.keys() - both.keys()),
        "uncovered instruction",
    )
    return ins, hot, both, used


def body(m, p, n):
    raw, marks = shape(m, p, n)
    return raw, tuple(marks)


def rip_values(m, p, q):
    return {
        i.address - p: i.address + i.size + x.mem.disp
        for i in CS.disasm(m.read(p, q - p), p)
        for x in i.operands
        if x.type == X86_OP_MEM and x.mem.base == X86_REG_RIP
    }


def players(path, m, keys):
    req(rustc_196(path), "expected Rust 1.96.0")
    guest = Ctx(path)
    guest.rd = guest.read
    symbols = defaultdict(set)
    text = subprocess.check_output(["readelf", "-Ws", path], text=True)
    _, table = text.split("Symbol table '.symtab' contains ")
    fields = [r.split() for r in table.splitlines()]
    items = [
        (int(f[1], 16), int(f[2], 0), "FUNC", f[7])
        for f in fields
        if len(f) >= 8 and f[3] == "FUNC" and f[6] != "UND" and f[7].startswith("_R")
    ]
    for x in demangle(items):
        symbols[x.addr, x.size].add(x.name)
    targets = {}
    for a, name in AUX.values():
        size = m.fde_extent(a)[1] - a
        [dest] = [
            pc for (pc, n), names in symbols.items() if n == size and name in names
        ]
        targets[a] = dest
        req(body(m, a, size) == body(guest, dest, size), ("helper body", name))
    lengths = {q - p for p, q in keys.items()}
    shapes = defaultdict(list)
    for a, n in guest.fde_ranges:
        if n in lengths:
            shapes[body(guest, a, n)].append((a, n))
    result = {}
    for p, q in keys.items():
        match = shapes[body(m, p, q - p)]
        req(all(symbols[key] for key in match), "unnamed match")
        names = sorted({name for key in match for name in symbols[key]})
        if names:
            req(
                all(
                    " as core::fmt::Debug>::fmt" in name
                    or name.startswith("core::ptr::drop_in_place::")
                    for name in names
                ),
                "role",
            )
            slots = {
                off: targets[AUX[s][0]]
                for off, s in rip_values(m, p, q).items()
                if s in AUX
            }
            for a, n in match:
                found = rip_values(guest, a, a + n)
                req(
                    all(
                        guest.rel.get(found.get(off)) == dst
                        for off, dst in slots.items()
                    ),
                    "different helper",
                )
            result[p] = names
        print(
            f"{p:#x} matches={len(match)} unique-names={len(names)}", *names, sep="\t"
        )
    req(
        Counter(map(len, result.values())) == {1: 20, 2: 1, 8: 1, 13: 1},
        "candidate counts",
    )
    req(
        sha256(repr(result).encode()).hexdigest()
        == "9e02dc25bc4b2271d3a809b3aae3ec121d4a3898b00b23cfad61d687b0b34f19",
        "different candidates",
    )
    return result


def reject(needle, fn, *args):
    try:
        fn(*args)
    except ValueError as err:
        req(needle in str(err), ("unexpected rejection", str(err)))
    else:
        raise ValueError("negative accepted: " + needle)


def negatives(m, keys, fde, refs, slots):
    from unittest.mock import patch

    reject(
        "GOT control", verify, keys, [r for r in refs if r[1] != 0x3C30C1], slots, []
    )
    reject(
        "parent without reference",
        verify,
        keys,
        refs,
        [r for r in slots if r[1] != 0x547DC0],
        [],
    )
    reject(
        "incoming to interior",
        verify,
        keys,
        refs,
        slots,
        [("branch", 0x3C30C1, 0x547F28, 0x547DC0)],
    )

    def bad_table(address, size):
        raw = m.read(address, size)
        if address == 0x1C711C:
            return (0x547F29 - address).to_bytes(4, "little") + raw[4:]
        return raw

    with patch.object(m, "rd", bad_table):
        reject("off-boundary table word", flow, m, 0x547DC0, keys[0x547DC0], fde)
    with patch.dict(m.rel, {0x9BA640: 0x923430}):
        reject("helper slot", flow, m, 0x547DC0, keys[0x547DC0], fde)
    p = 0x5494A0
    reject("uncovered instruction", flow, m, p, keys[p], {p: (p, keys[p], 0)})
    print("Rejected six bad controls")


def check(args):
    m = Ctx(LINUX)
    m.rd = m.read
    keys, points = cohort(m)
    verify_subjects(__file__, keys)
    refs, slots, inner = references(m, keys)
    incoming = verify(keys, refs, slots, inner)
    print(
        "References: 44 calls, 8 LEAs of code, 5 LEAs of slots, 1 GOT jump and 21 relocations"
    )
    fde = fdes(LINUX)
    records = []
    roles = {}
    seen = defaultdict(set)
    uses = Counter()
    for p, q in keys.items():
        req(fde[p][1] == q, "FDE end")
        ins, hot, both, used = flow(m, p, q, fde)
        uses.update(used)
        roles[p] = "dealloc" if used[0][1] == 0x9BA5A0 else "format"
        for x in points[p]:
            [pc] = [a for a, i in ins.items() if a <= x < a + i.size]
            mode = "normal" if pc in hot else ("pad" if pc in both else "padding")
            edge = "+".join(sorted(both.get(pc, ())))
            records.append(
                (hex(p), hex(x), hex(pc), x - pc, mode, edge, ins[pc].mnemonic)
            )
            if pc == x:
                seen[edge].add(x)
    req(seen == ALIGNED, "aligned roles")
    req(
        sha256(repr(records).encode()).hexdigest()
        == "af7a9d467a3de0c7ee8d7b10fe5ac3ab12d445728be787a5f73ba12e1f5b1d5b",
        "interior records",
    )
    req(
        uses
        == {
            ("jmp", 0x9BA640): 190,
            ("call", 0x9BA5A0): 69,
            ("jmp", 0x9BA5A0): 30,
            ("call", 0x9BA650): 18,
            ("mov", 0x9BA5A0): 5,
            ("call", 0x9BAE10): 2,
            ("mov", 0x9BADC0): 1,
        },
        "slot uses",
    )
    print(
        "Parents",
        Counter(roles.values()),
        "Marked sites",
        Counter(r[4] for r in records),
    )
    print("Aligned paths", {k: len(v) for k, v in ALIGNED.items()})
    if args.negative:
        negatives(m, keys, fde, refs, slots)
    players_by_path = player_elf_machines(args.player96)
    req(set(players_by_path.values()) == {62}, "Linux x86-64 required")
    for path in players_by_path:
        print("Player", sha256(path.read_bytes()).hexdigest())
        candidates = players(path, m, keys)
    if args.tsv:
        with args.tsv.open("w", encoding="utf8", newline="") as f:
            writer = csv.writer(f, delimiter="\t", lineterminator="\n")
            writer.writerow(
                "parent start pc offset flow incoming mnemonic slot_kind refs slots names".split()
            )
            for row in records:
                p = int(row[0], 16)
                writer.writerow(
                    (
                        *row,
                        roles[p],
                        ",".join(hex(a) for _, a, _, _, t in incoming if t == p),
                        ",".join(hex(s) for s, t in slots if t == p),
                        len(candidates.get(p, ())),
                    )
                )
    print(
        "PASS 45 parents, 104 mid-instruction, 14 aligned, named controls",
        len(players_by_path),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player96", type=Path, required=True, action="append")
    parser.add_argument("--tsv", type=Path)
    check(parser.parse_args())
