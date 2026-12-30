#!/usr/bin/env python3
"""Static Linux 2.0.60 low-FDE audit. No native or emulated execution."""

import argparse
import csv
import re
import struct
import subprocess
import sys
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from capstone.x86_const import X86_OP_MEM, X86_OP_IMM, X86_REG_RIP

from addr_probe import Ctx, ghidra_starts
from f2_tls import MASK, norm
from linux_history_names import LINUX, RE, check, pinned
from low_fde_scope import incoming, verify
from low_fde_groups import verify_subjects
from low_fde_sites import cohort
from player_machine import player_elf_machines, rustc_196

# Group by hand-reviewed effect, independently of candidate addresses and names.
GROUPS = {
    "drop.bytes.then_box88": [0x58A5A0, 0x595F20],
    "drop.weak232": [0x594FF0],
    "drop.tagged_bytes": [0x5967B0, 0x5AD150, 0x611180, 0x613FD0],
    "drop.weak_dynamic": [0x60AB70, 0x671E20, 0x7A06C0, 0x7C1500, 0x861B70],
    "drop.bytes+optional": [0x60D700],
    "drop.table_guard": [0x6110F0, 0x7A40E0, 0x8C1EA0],
    "drop.two_wordslices": [0x621340],
    "drop.two_byteslices": [0x6AC460, 0x6C2C40, 0x6D73C0],
    "drop.vec56.then_box120": [
        0x7680D0,
        0x7A2080,
        0x7F0260,
        0x7F71A0,
        0x809020,
        0x80ED90,
    ],
    "drop.two_u32slices": [0x77FC30],
    "drop.vec8": [0x7A3AC0],
    "drop.either2or8": [0x7AA110, 0x7F46B0, 0x7FF110],
    "drop.either1or8": [0x7FF060],
    "drop.vec712": [0x858B40],
    "drop.vec552": [0x858B60],
    "drop.table48": [0x8C2600, 0x8CFC50],
    "nested.io": [0x572410, 0x590540],
    "nested.buffer": [0x6005D0, 0x66E1A0],
    "nested.state": [0x790100],
    "nested.ast": [0x7F0400],
    "nested.hir": [0x7FF150],
    "forward.cleanup": [0x5A3BE0, 0x610EC0],
    "fmt.borrow": [0x77FA10, 0x82FE50, 0x8A8770],
    "fmt.match": [0x7AD7E0, 0x7B0A50, 0x7B7FC0],
    "fmt.error": [0x7F45F0],
    "fmt.escape": [0x8185B0],
}
ROLES = {p: tag for tag, group in GROUPS.items() for p in group}
DEALLOC = 0x528070
EXTRA = {
    0x572410: (0x573EA0,),
    0x590540: (0x5908B0,),
    0x6005D0: (0x600F60,),
    0x66E1A0: (0x66E080,),
    0x790100: (0x769540,),
    0x7F0400: (0x7EF1C0,),
    0x7FF150: (0x7FF440,) * 3,
    0x5A3BE0: (0x5A4100,),
    0x610EC0: (0x610F20,),
    0x77FA10: (0x780060,),
    0x82FE50: (0x90DCC0,),
    0x8A8770: (0x8AA340,),
    0x7F45F0: (0x9245A0,),
    0x8185B0: (0x92EB00, 0x9245A0),
    **{p: (0x9245A0,) for p in GROUPS["fmt.match"]},
}
CHILD = {
    0x573EA0: "::io::error::Error>",
    0x5908B0: "::io::error::Error>",
    0x530AE0: "[futures_channel::oneshot::Sender<",
    0x769540: "nfa::State>",
    0x7EF1C0: "regex_syntax::ast::Ast>",
    0x7FF440: "Box<regex_syntax::hir::Hir>",
    0x780060: "nfa::State as core::fmt::Debug",
    0x90DCC0: "::io::error::Error as core::fmt::Display",
    0x8AA340: "global_enums::Error as core::fmt::Debug",
}


class Image(Ctx):
    def __init__(self, path):
        super().__init__(path)
        self.fdes = dict(self.fde_ranges)

    rd = Ctx.read

    @lru_cache(None)
    def shape(self, p):
        raw, marks = norm(self, p, self.fdes[p])
        return raw, tuple(marks)

    def body(self, p):
        return MASK.disasm(self.rd(p, self.fdes[p]), p)

    def links(self, p, strict=False):
        for i in self.body(p):
            branch = i.mnemonic == "call" or i.mnemonic.startswith("j")
            for op in i.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    slot = i.address + i.size + op.mem.disp
                    # LEA takes an address, even if the table begins with a relocation.
                    dest = slot if i.mnemonic == "lea" else self.rel.get(slot, slot)
                elif branch and op.type == X86_OP_IMM:
                    slot, dest = 0, op.imm
                else:
                    check(not (strict and branch), ("unknown branch", hex(i.address)))
                    continue
                if not p <= dest < p + self.fdes[p]:
                    yield i.address, i.mnemonic, slot, dest


def refs_for_sample(r):
    keys = {
        p: int(row["fde_end"], 16)
        for p, row in cohort(RE / "fixtures/v3_task_f2_hrest_rest.tsv").items()
    }
    check(len(ROLES) == sum(map(len, GROUPS.values())) == 53, "sample")
    starts = set(ghidra_starts())
    check(len(starts) == 13263, "Ghidra")
    edges, slots = incoming(r, keys)
    refs = [e for e in verify(edges, slots, keys) if e[-1] in ROLES]
    check(not {t for s, t in slots}.intersection(ROLES), "slot into sample")
    for p in ROLES:
        check(
            p in keys
            and r.fde_extent(p) == (p, keys[p])
            and r.fdes[p] < 65
            and r.fdes[p] != 24
            and not starts.intersection(range(p, keys[p])),
            hex(p),
        )
    check_refmap(refs)
    return refs


def check_refmap(refs):
    check(
        {e[-1] for e in refs} == ROLES.keys()
        and len({e[0] for e in refs}) == 67
        and Counter(e[2] for e in refs) == {"call": 86, "lea": 11},
        "incoming sites",
    )
    check(
        sha256(repr(sorted(refs)).encode()).hexdigest()
        == "e312b51feb1755ec6b2d37d1fc6a07079b0ada6e31018e1f807b3e510d60ec0c",
        "parent map",
    )


def check_links(p, links):
    out = tuple(d for _, op, _, d in links if op != "lea")
    check(tuple(d for d in out if d != DEALLOC) == EXTRA.get(p, ()), ("child", hex(p)))
    check(
        (DEALLOC in out) == ROLES[p].startswith(("drop.", "nested.")), ("role", hex(p))
    )
    check(
        all(slot == 0x9BA5A0 for _, _, slot, d in links if d == DEALLOC), "dealloc slot"
    )


def read_match(r, tables):
    lengths, offsets = tables
    return tuple(
        r.rd(offsets + delta, n)
        for delta, n in zip(
            struct.unpack("<3i", r.rd(offsets, 12)),
            struct.unpack("<3Q", r.rd(lengths, 24)),
        )
    )


def check_match(s):
    check(s == (b"Standard", b"LeftmostFirst", b"LeftmostLongest"), "MatchKind")


def strides(r, roles):
    for stride in (712, 552):
        [p] = [k for k, label in roles.items() if label == f"drop.vec{stride}"]
        factors = [
            i.operands[2].imm
            for i in r.body(p)
            if i.mnemonic == "imul"
            and len(i.operands) == 3
            and i.operands[2].type == X86_OP_IMM
        ]
        check(factors == [stride], ("multiply", hex(p), stride))


def original(r):
    refs = refs_for_sample(r)
    verify_subjects(__file__, ROLES)
    strides(r, ROLES)
    check(
        sha256(b"".join(r.rd(p, r.fdes[p]) for p in sorted(ROLES))).hexdigest()
        == "524e054ac62652868c3f647196d087b860f975159c95bf5aa43d835a2c10f563",
        "body",
    )
    check(
        r.rel[0x9BA5A0] == DEALLOC
        and list(r.links(DEALLOC)) == [(DEALLOC, "jmp", 0, 0x8F3620)]
        and list(r.links(0x8F3620)) == [(0x8F3620, "jmp", 0x9BE1F0, 0x9BE1F0)],
        "free chain",
    )
    text = subprocess.check_output(["readelf", "-Wr", LINUX], text=True)
    check(
        re.search(
            r"^0*9be1f0\s+\w+\s+R_X86_64_GLOB_DAT\s+0+\s+free@GLIBC_2\.2\.5 ",
            text,
            re.M,
        ),
        "free",
    )
    links = {p: list(r.links(p, True)) for p in ROLES}
    for p, cols in links.items():
        check_links(p, cols)
        tables = [d for _, op, _, d in cols if op == "lea"]
        if p in GROUPS["fmt.match"]:
            check_match(read_match(r, tables))
        elif p == 0x7F45F0:
            check(
                tables == [0x261360, 0x9926C8]
                and struct.unpack("<3Q", r.rd(tables[0], 24)) == (24, 31, 38)
                and r.rd(r.rel[tables[1]], 7) == b"Unicode",
                "error table",
            )
        else:
            check(not tables, "unexpected table")
    for d in (0x5A4100, 0x610F20, 0x600F60, 0x66E080):
        check(
            any(x == DEALLOC and k in ("call", "jmp") for _, k, _, x in r.links(d)),
            hex(d),
        )
    check(
        (0x6010A3, "mov", 0x9BA5A0, DEALLOC) in r.links(0x600F60)
        and any(
            i.address == 0x6010D0 and (i.mnemonic, i.op_str) == ("call", "rbp")
            for i in r.body(0x600F60)
        ),
        "nested loop",
    )
    check(
        [
            i.address
            for i in r.body(0x66E080)
            if i.mnemonic == "call" and i.op_str == "rax"
        ]
        == [0x66E0A5, 0x66E122],
        "dynamic nested drop",
    )
    check(
        [(a, x) for a, op, _, x in r.links(0x6AE480) if a >= 0x6AE5A1]
        == [
            (0x6AE5A1, DEALLOC),
            (0x6AE5BB, DEALLOC),
            (0x6AE5DA, 0x6AC460),
            (0x6AE5F2, DEALLOC),
            (0x6AE5FB, 0x94B340),
        ],
        "double buffer unwind",
    )
    check(sum(x == 0x530AE0 for _, _, _, x in r.links(0x5A4100)) == 3, "nested slice")
    for parent, site, tag, stride in [
        (0x5A6A50, 0x5A6E25, 0x5A3BE0, "0x50"),
        (0x6120C0, 0x6123A5, 0x610EC0, "0xd8"),
    ]:
        body = {i.address: i for i in r.body(parent)}
        check(
            (parent, site, "lea", tag, tag) in refs
            and body[site + 7].op_str.endswith(", rax")
            and body[site + 12].op_str.endswith(", " + stride),
            "callback descriptor",
        )
    check(
        r.shape(0x5A3BE0) == r.shape(0x610EC0)
        and r.shape(0x77FA10) == r.shape(0x82FE50)
        and r.shape(0x6AC460) == r.shape(0x6C2C40) == r.shape(0x6D73C0),
        "collisions",
    )
    return refs, links


def compare(r, refs, path):
    m = Image(path)
    names = defaultdict(set)
    index = defaultdict(set)
    for line in subprocess.check_output(
        ["nm", "-n", "-C", "--defined-only", path], text=True
    ).splitlines():
        if line.strip():
            va, kind, s = line.split(" ", 2)
            if kind in "tT":
                names[int(va, 16)].add(
                    re.sub(r"(?<=\w)\[[0-9a-f]{1,16}\](?=::)", "", s)
                )
    sizes = {r.fdes[p] for p in ROLES.keys() | CHILD.keys() | {s for s, *_ in refs}}
    for q, n in m.fdes.items():
        if n in sizes:
            index[m.shape(q)].add(q)
    for d, part in CHILD.items():
        hits = {n for q in index[r.shape(d)] for n in names[q]}
        check(len(hits) == 1 and part in next(iter(hits)), ("child name", hex(d)))
    matches = defaultdict(set)
    for s, a, kind, _, p in refs:
        for parent in index[r.shape(s)]:
            for addr, op, _, q in m.links(parent):
                if addr - parent == a - s and op == kind and q in index[r.shape(p)]:
                    check(names[q] and names[parent], "missing names")
                    matches[p].add((s, a, parent, addr, q))
    candidates = {p: set().union(*(names[q] for *_, q in matches[p])) for p in ROLES}
    aliases = {n for q in index[r.shape(0x6AC460)] for n in names[q]}
    header = {"core::ptr::drop_in_place::<tiny_http::common::Header>"}
    check(
        header <= aliases
        and any("GraphwarCrashReporter" in n for n in aliases)
        and not candidates[0x6AC460]
        and candidates[0x6C2C40] == candidates[0x6D73C0] == header,
        "ambiguous double release",
    )
    for p, part in [
        (0x610EC0, "reserve_rehash"),
        (0x7F45F0, "hir::ErrorKind"),
        (0x7B0A50, "::MatchKind"),
        (0x7B7FC0, "::MatchKind"),
        (0x8185B0, "EscapeDebug"),
    ]:
        check(candidates[p] and all(part in s for s in candidates[p]), hex(p))
    check(
        not any("gw2_rebuild::" in s for hints in candidates.values() for s in hints),
        "project candidate",
    )
    # Non-exact counterpart of the first forwarding callback. Use only as a hint.
    rehash = [
        (q, dest)
        for q, labels in names.items()
        if q in m.fdes
        and any(
            s.startswith("<hashbrown::raw::RawTable<")
            and "reserve_rehash::" in s
            and "VecDeque<futures_channel::oneshot::Sender<" in s
            and "PoolClient<" in s
            for s in labels
        )
        for a, k, _, dest in m.links(q)
        if k == "lea"
        and a - q == 0x5A6E25 - 0x5A6A50
        and "reserve_rehash" in " ".join(names.get(dest, ()))
        and sum(x in index[r.shape(0x530AE0)] for _, _, _, x in m.links(dest)) == 3
    ]
    check(bool(rehash), "rehash analogy")
    body = {p: index[r.shape(p)] for p in ROLES}
    sites = {a for hits in matches.values() for _, a, *_ in hits}
    print(
        "body, paired leaf, paired site, single name, rehash parent/callback",
        sum(map(bool, body.values())),
        sum(map(bool, matches.values())),
        len(sites),
        sum(len(v) == 1 for v in candidates.values()),
        [(hex(a), hex(d)) for a, d in rehash],
        file=sys.stderr,
    )
    return body, matches, candidates


def negative(r, refs, links):
    broken = [(a, k, 0x9BA5A8, d) for a, k, _, d in links[0x858B40]]
    swapped = {**ROLES, 0x858B40: ROLES[0x858B60], 0x858B60: ROLES[0x858B40]}
    for check_fn, args in [
        (strides, (r, swapped)),
        (check_refmap, (refs[:-1],)),
        (check_links, (0x858B40, broken)),
        (check_links, (0x5A3BE0, links[0x610EC0])),
        (check_links, (0x77FA10, links[0x82FE50])),
        (check_match, (read_match(r, (0x25EC38, 0x25EC50))[::-1],)),
    ]:
        try:
            check_fn(*args)
        except ValueError:
            continue
        raise ValueError(("accepted negative", args))
    print("rejected six negatives", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--player96", type=Path, required=True)
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    pinned(LINUX)
    check(
        rustc_196(LINUX)
        and player_elf_machines([args.player96])[args.player96] == 62
        and rustc_196(args.player96),
        "Linux x86-64 rustc 1.96.0",
    )
    r = Image(LINUX)
    refs, links = original(r)
    if args.negative:
        negative(r, refs, links)
    body, matches, candidates = compare(r, refs, args.player96)
    out = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    out.writerow(
        "start end role parent_site outbound body_pcs paired_pcs paired_names first_pair name_hint".split()
    )
    for p, role in sorted(ROLES.items()):
        parents = ",".join(f"{s:x}/{a:x}/{op}" for s, a, op, _, d in refs if d == p)
        edges = ",".join(
            f"{op}@{slot:x}>{d:x}" if slot and slot != d else f"{op}>{d:x}"
            for _, op, slot, d in links[p]
        )
        hints = candidates[p]
        first = "/".join(f"{v:x}" for v in min(matches[p])) if matches[p] else "-"
        out.writerow(
            (
                hex(p),
                hex(p + r.fdes[p]),
                role,
                parents,
                edges,
                len(body[p]),
                len({q for *_, q in matches[p]}),
                len(hints),
                first,
                next(iter(hints)) if len(hints) == 1 else "-",
            )
        )


if __name__ == "__main__":
    main()
