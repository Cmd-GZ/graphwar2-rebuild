#!/usr/bin/env python3
"""Static, address-specific evidence for 50 direct-reference Linux FDEs.

The fixed subject is independent of subsequent screening labels. A named code
match is a candidate, never proof that the linker retained only that Rust type.
"""

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
from pathlib import Path
import struct
import subprocess

from addr_probe import Ctx, ghidra_starts
from f2_packet import X86, pads, fdes
from f2_tls import norm
from linux_history_names import LINUX, check, demangle, pinned
import low_fde_sites as low
from low_fde_scope import incoming
from macos_symbols import Mach, slices
from low_fde_groups import selected, verify_subjects
from player_machine import player_elf_machines, rustc_196

FREE, RESUME = 0x528070, 0x94B340
# A label is a role plus the narrowest supported candidate family. No singleton
# from another platform is claimed as the unique Linux instantiation.
GROUPS = {
    "Vec x104 / Bucket": (0x559F20,),
    "tag>=2 / Scheme|Scheme2": (0x55A990, 0x589F60, 0x6B22C0),
    "closure +83 / erased box": (0x572DF0,),
    "nullable Sleep x112": (0x587AF0,),
    "Sleep x112": (0x58ADB0,),
    "nullable dyn / type unknown": (0x58A880, 0x596620, 0x6DD730),
    "nullable dyn / Read candidate": (0x6BAAF0, 0x6D7020),
    "tagged byte buffer / owner unknown": (0x5AD670,),
    "nullable tuple / dyn +8": (0x600560,),
    "in-place Vec x48": (0x612FE0,),
    "Option Debug / Scheme": (0x66BDC0,),
    "Option Debug / Port": (0x66BE10,),
    "Core x88 / Box|Option": (0x68BD80, 0x68C710),
    "Core x88 / nullable": (0x68BED0,),
    "Vec x16 / spawn hook": (0x6918D0,),
    "two buffers / Recompositions": (0x6B13D0,),
    "ArcInner / prefilter": (0x762EC0,),
    "Hir x80": (
        0x763050,
        0x766DC0,
        0x770720,
        0x7A0EA0,
        0x7AA0A0,
        0x7F4640,
        0x7F67C0,
        0x7FF0A0,
        0x80E5E0,
    ),
    "AST nested ClassSet +48 / indirect": (0x768350, 0x7F73D0),
    "PikeVM ActiveStates": (0x78D6C0,),
    "regex Pool": (0x7A0960,),
    "AST ClassBracketed +48 / direct": (0x7A22A0, 0x7F03B0),
    "AST x16 / Box candidate": (0x7F0010,),
    "AST x16 / Repetition candidate": (0x8088D0,),
    "HeapVisitor": (0x813C20,),
    "NlSocketHandle": (0x81B510,),
    "ArgGroup": (0x839320,),
    "PossibleValue": (0x83EFF0,),
    "nullable String pair": (0x84F5C0,),
    "nullable SubCommand": (0x861B10,),
    "FutureSlot": (0x895590,),
    "Option Debug / Gd": (0x89C540,),
    "InnerCallError / wrapper unknown": (0x8A91A0,),
    "StartupMessage": (0x8D3820,),
}
LABEL = {p: k for k, ps in GROUPS.items() for p in ps}
FMT = {0x66BDC0: 0x9707D0, 0x66BE10: 0x9707F0, 0x89C540: 0x9B1B40}
INDIRECT = {0x768350: (0x7669C0, 0x767020), 0x7F73D0: (0x7F63C0, 0x7F6AC0)}
ANCHORS = {
    0x809210: "::Ast as core::ops::drop::Drop>::drop",
    0x8099C0: "::ClassSet as core::ops::drop::Drop>::drop",
    0x7F5010: "::Hir as core::ops::drop::Drop>::drop",
    0x6B8A30: "::Scheme as core::fmt::Debug>::fmt",
    0x670CE0: "::Port<&str> as core::fmt::Debug>::fmt",
    0x8A1400: "::Gd<",
    0x923430: "::debug_tuple_field1_finish",
    0x8A9380: "::InnerCallError>",
}


def select(c):
    root = Path(low.__file__).resolve().parents[1] / "fixtures"
    rows = low.cohort(root / "v3_task_f2_hrest_rest.tsv")
    starts = sorted(ghidra_starts())
    check(
        len(LABEL) == sum(map(len, GROUPS.values())) == 50 and len(starts) == 13263,
        "subject",
    )
    co = {p: int(rows[p]["fde_size"]) for p in sorted(LABEL)}
    for p, n in co.items():
        check(
            65 <= n <= 99
            and n not in (71, 73)
            and c.fde_extent(p) == (p, p + n)
            and not any(p <= x < p + n for x in starts),
            hex(p),
        )
    all_edges, slots = incoming(c, co)
    check(
        not slots
        and any(e[1:] == (0x3C30C1, "call", 0x9BAC98, 0x3C2530) for e in all_edges),
        "GOT",
    )
    edges = [e for e in all_edges if e[-1] in co]
    check(
        Counter(k for _, _, k, _, _ in edges) == dict(call=116, lea=3)
        and len({q for q, *_ in edges}) == 69,
        "edges",
    )
    check(
        {t for *_, t in edges} == set(co)
        and all(
            (k, s) == (("lea", t) if t in FMT else ("call", 0))
            for q, a, k, s, t in edges
        ),
        "edge kinds",
    )
    return co, edges


def symbols(path):
    syms = defaultdict(set)
    items = []
    for line in subprocess.check_output(["nm", "-S", path], text=True).splitlines():
        f = line.split()
        if len(f) == 4 and f[2] in "tTwW":
            items.append((int(f[0], 16), int(f[1], 16), f[2], f[3]))
    for a, _size, _, s in demangle(items):
        syms[a].add(s)
    return syms


def key(ctx, p):
    ctx.rd = ctx.read
    a, masks = norm(ctx, p, ctx.fde_extent(p)[1] - p)
    return a, tuple(masks)


def refs(ctx, p):
    left, r = ctx.fde_extent(p)
    dest = []
    for i in X86.disasm(ctx.read(left, r - left), left):
        if i.mnemonic in ("call", "jmp") and i.op_str.startswith("0x"):
            v = i.operands[0].imm
        elif "rip" in i.op_str:
            v = i.address + i.size + i.disp
            v = ctx.rel.get(v, v)
        else:
            continue
        if not left <= v < r:
            dest.append((i.address - p, i.mnemonic, v))
    return dest


def witness(path, c, co, edges):
    m = Ctx(path)
    syms = symbols(path)
    orig = set(co) | {p for p, *_ in edges} | set(ANCHORS)
    index = defaultdict(list)
    for p in orig:
        index[key(c, p)].append(p)
    sizes = {len(k[0]) for k in index}
    matches = defaultdict(set)
    for a, n in m.fde_ranges:
        if n in sizes and syms.get(a):
            for p in index.get(key(m, a), ()):
                matches[p].add(a)
    names = {p: set().union(*(syms[a] for a in matches[p])) for p in orig}
    for p, name in ANCHORS.items():
        check(
            names[p] and all(name in s for s in names[p]), ("anchor", hex(p), names[p])
        )
    sites = defaultdict(set)
    via = defaultdict(set)
    for q, a, k, s, p in edges:
        for y in matches[q]:
            ds = [d for off, kind, d in refs(m, y) if off == a - q and kind == k]
            check(len(ds) == 1 and ds[0] in matches[p], ("caller", hex(q), hex(a)))
            via[p] |= syms[ds[0]]
            sites[p].add(a)
    return names, sites, via


def skeleton(asm, start, size, rel):
    """x86-64 only. Retain local targets by instruction index and external destination reuse."""
    jumps = {}
    target = {}
    parts = []
    graph = {}
    calls = []
    for ins in X86.disasm(asm, start):
        m, d = ins.mnemonic, ins.op_str
        target[ins.address] = len(parts)
        if m == "nop" or (m, d) in {
            ("push", "rbp"),
            ("mov", "rbp, rsp"),
            ("pop", "rbp"),
            ("push", "rax"),
            ("add", "rsp, 8"),
        }:
            continue
        site = None
        if m.startswith(("call", "j")) and d.startswith("0x"):
            site = int(d, 0)
        elif "rip" in d:
            site = ins.address + ins.size + ins.disp
            if m.startswith(("call", "j")):
                site = rel.get(site, site)
        if site is not None:
            if start <= site < start + size:
                jumps[len(parts)] = site
            else:
                if m in ("call", "jmp"):
                    calls.append(site)
                label = "@" + str(graph.setdefault(site, len(graph)))
                d = (
                    label
                    if m.startswith(("call", "j"))
                    else d.split("[rip", 1)[0] + label + d.split("]", 1)[-1]
                )
        parts.append((m, d))
    for j, d in jumps.items():
        parts[j] = (parts[j][0], target.get(d, "invalid"))
    return tuple(parts), calls


def macmap():
    mac = Mach("x86_64", slices()["x86_64"], extra_crates=(b"",))
    tt = defaultdict(list)
    rev = defaultdict(set)
    for s, pcs in mac.names.items():
        for p in pcs:
            rev[p].add(s)
    for a, b in zip(mac.starts, mac.starts[1:]):
        if 45 <= b - a <= 196:
            asm = mac.data[a:b]
            m, cs = skeleton(asm, a, b - a, {})
            tt[m].append((a, cs))
    return tt, rev


def peer(c, co):
    table, rev = macmap()
    out = {}
    for p, n in co.items():
        sig, cs = skeleton(c.read(p, n), p, n, c.rel)
        check(all(d != "invalid" for m, d in sig), hex(p))
        pcs = table[sig]
        out[p] = {name for a, ys in pcs for name in rev[a]}
        for a, ys in pcs:
            check(
                rev[a] and all(s.startswith("core::ptr::drop_glue::<") for s in rev[a]),
                ("Mac names", hex(a)),
            )
            for x, y in zip(cs, ys, strict=True):
                if x in (FREE, RESUME, 0x7F5010):
                    check(
                        {FREE: 0x1963D0, RESUME: 0x5B20AE, 0x7F5010: 0x46D820}[x] == y,
                        ("Mac target", hex(p), hex(x)),
                    )
    return out


def debug(c, p, rr, table):
    check(
        [(k, d) for _, k, d in rr]
        == [
            ("lea", 0x1BA2B0),
            ("lea", table),
            ("call", 0x923430),
            ("lea", 0x1BAFF4),
            ("jmp", 0x9245A0),
        ],
        ("Option refs", hex(p)),
    )
    check(
        c.read(0x1BA2B0, 4) == b"Some" and c.read(0x1BAFF4, 4) == b"None", "Option tags"
    )
    method = c.rel[table + 24]
    check(
        table not in c.rel and struct.unpack("<3Q", c.read(table, 24)) == (0, 8, 8),
        "fmt layout",
    )
    check(
        method == {0x66BDC0: 0x670610, 0x66BE10: 0x670CE0, 0x89C540: 0x8A1400}[p],
        "fmt slot",
    )
    if p == 0x66BDC0:
        check(refs(c, method) == [(6, "jmp", 0x6B8A30)], "Scheme")
    else:
        word = b"Port" if p == 0x66BE10 else b"Gd"
        check(c.read(refs(c, method)[0][2], len(word)) == word, word)


def tagged(rr, targets):
    check(
        rr == [(0x26, "lea", 0x1DF108), (0x4B, "jmp", FREE)]
        and targets == [0x5AD6C6, 0x5AD6A6] * 2,
        "tag arms",
    )


def ast(c, fd, p, q, child):
    check(
        (12, "call", 0x809210) in refs(c, q) and (0x354, "call", p) in refs(c, q),
        "AST caller",
    )
    check(
        any(
            lo <= q + 0x354 < hi and dest and action
            for lo, hi, dest, action in pads(c, fd, q)
        ),
        "AST caller LSDA",
    )
    check(
        (0xB, "call", child) in refs(c, p) and (12, "call", 0x8099C0) in refs(c, child),
        "ClassSet",
    )
    seq = [(m, d) for _, _, m, d in low.instructions(c, p, p + 72)]
    check(
        seq[3:5] == [("mov", "rbx, qword ptr [rdi]"), ("lea", "rdi, [rbx + 0x30]")]
        and seq.count(("mov", "esi, 0xd8")) == seq.count(("mov", "edx, 8")) == 2,
        "indirect owner",
    )


def unwind(rr, landing):
    check(any(k in ("call", "jmp") and d == FREE for off, k, d in rr), "free")
    check(
        bool(landing) == any(k == "call" and d == RESUME for off, k, d in rr),
        "LSDA/resume",
    )


def distinct(via):
    check(
        all(
            len(via[p]) == 1 and token in next(iter(via[p]))
            for p, token in {
                0x6918D0: "::FnOnce<",
                0x6BAAF0: "::Read +",
                0x6D7020: "::Read +",
                0x7F0010: "::Box<regex_syntax::ast::Ast>",
                0x8088D0: "::ast::Repetition>",
                0x89C540: "::Object>> as core::fmt::Debug",
                0x8A91A0: "::CallError>",
            }.items()
        ),
        "caller labels",
    )


def negative(c, fd, via, targets):
    for test in (
        lambda: debug(c, 0x66BDC0, refs(c, 0x66BDC0), FMT[0x66BE10]),
        lambda: tagged(refs(c, 0x5AD670), targets[::-1]),
        lambda: ast(c, fd, 0x768350, 0x7669C0, 0x7F6AC0),
        lambda: unwind(refs(c, 0x768350), []),
        lambda: unwind([(0xB, "call", 0x767020)], []),
        lambda: distinct({**via, 0x7F0010: via[0x8088D0]}),
    ):
        try:
            test()
        except ValueError:
            continue
        raise AssertionError("negative accepted")


def join(it):
    return ",".join(it) or "-"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--player96", type=Path, action="append", required=True)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--negative", action="store_true")
    ap.add_argument("--tsv", type=Path)
    ap.add_argument(
        "--names", type=Path, help="candidate symbols by source and subject"
    )
    ap.add_argument("--scope", type=Path, help="checked low_fde_scope.py TSV")
    args = ap.parse_args()
    pinned(LINUX)
    machines = player_elf_machines(args.player96)
    check(
        all(cpu == 62 and rustc_196(path) for path, cpu in machines.items()),
        "ELF producer",
    )
    c = Ctx(LINUX)
    c.rd = c.read
    fd = fdes(LINUX)
    co, edges = select(c)
    verify_subjects(__file__, co)
    if args.scope:
        sel = [
            (int(r[0], 16), int(r[1], 16), int(r[3]))
            for r in selected(args.scope, c, __file__)
        ]
        counts = Counter(e[-1] for e in edges)
        check(
            sorted(sel) == [(p, p + n, counts[p]) for p, n in co.items()],
            "historical start/end/ref selection",
        )
    mac = peer(c, co)
    projections = []
    for path in machines:
        names, sites, via = witness(path, c, co, edges)
        distinct(via)
        proj = [(sorted(names[p]), sorted(via[p]), sorted(sites[p])) for p in co]
        projections.append(proj)
    check(all(x == proj for x in projections), "player disagreement")
    all_names = {p: names[p] | mac[p] for p in co}
    check(
        Counter((bool(names[p]), bool(mac[p])) for p in co)
        == {(1, 1): 29, (1, 0): 6, (0, 1): 12, (0, 0): 3},
        "matches",
    )
    check(
        {p for p in co if not all_names[p]} == set(INDIRECT) | {0x5AD670}, "unmatched"
    )
    check(all(len(via[p]) <= 1 for p in co), "multi-name caller")
    check(
        sum(map(len, sites.values())) == 41
        and sum(bool(a) for a in via.values()) == 22,
        "caller pairs",
    )
    check(
        c.rel[0x9BA5A0] == FREE
        and key(c, 0x7F0010) == key(c, 0x8088D0)
        and key(c, 0x768350) != key(c, 0x7A22A0),
        "body controls",
    )
    targets = [0x1DF108 + d for d in struct.unpack("<4i", c.read(0x1DF108, 16))]
    tagged(refs(c, 0x5AD670), targets)
    for p, (q, k) in INDIRECT.items():
        ast(c, fd, p, q, k)
    for p in (0x7F0010, 0x8088D0):
        check((12, "call", 0x809210) in refs(c, refs(c, p)[0][2]), "indirect Ast::drop")
    check(refs(c, 0x8A91A0)[0] == (7, "call", 0x8A9380), "InnerCallError")
    for p in (0x7A22A0, 0x7F03B0):
        check(
            any(d == 0x8099C0 for _, _, d in refs(c, refs(c, p)[0][2])),
            "by-value ClassSet",
        )
    rows = []
    for p, n in co.items():
        rr = refs(c, p)
        ins = {a for a, *_ in low.instructions(c, p, p + n)}
        landing = {t for _, _, t, _ in pads(c, fd, p) if t} if fd[p][2] else set()
        check(landing <= ins and bool(landing) == bool(fd[p][2]), "LSDA targets")
        if p in FMT:
            debug(c, p, rr, FMT[p])
        else:
            unwind(rr, landing)
            check(
                all(s.startswith("core::ptr::drop_in_place::<") for s in names[p]),
                ("Linux drop candidates", hex(p)),
            )
        if p in GROUPS["Hir x80"]:
            check((7, "call", 0x7F5010) in rr, "Hir")
        links = [(q, a) for q, a, k, s, t in edges if t == p]
        rows.append(
            (
                hex(p),
                hex(p + n),
                len(links),
                "lea" if p in FMT else "call",
                LABEL[p],
                "debug" if p in FMT else "drop",
                len(names[p]),
                len(mac[p]),
                len(sites[p]),
                len(landing),
                join(
                    f"{q:x}+{a - q:x}" + ("*" if a in sites[p] else "")
                    for q, a in links
                ),
                join(f"+{off:x}>{d:x}" for off, kind, d in rr),
            )
        )
    check(sum(bool(r[9]) for r in rows) == 37, "unwind count")
    if args.negative:
        negative(c, fd, via, targets)
    digest = hashlib.sha256(
        repr((rows, proj, [sorted(mac[p]) for p in co])).encode()
    ).hexdigest()
    if args.check:
        check(
            digest
            == "1b716813326fadd2711df6f23320e0f2a7903770386584eeb0b343a9e4fdbaf7",
            ("candidate projection", digest),
        )
    if args.names:
        with args.names.open("w", encoding="utf8") as f:
            w = csv.writer(f, delimiter="\t", lineterminator="\n")
            w.writerow(("start", "source", "candidate"))
            for p in co:
                for source, records in (
                    ("linux96", names),
                    ("mac", mac),
                    ("caller96", via),
                ):
                    w.writerows((hex(p), source, x) for x in sorted(records[p]))
    if args.tsv:
        with args.tsv.open("w", encoding="utf8") as f:
            w = csv.writer(f, delimiter="\t", lineterminator="\n")
            w.writerow(
                "start end refs kind candidate role linux_names mac_names paired_sites landing_pads callers externals".split()
            )
            w.writerows(rows)
    print(
        "50 direct FDEs: 47 cleanup (37 LSDA), 3 Option fmt; 35 Linux, 41 Mac, union 47; 41/119 aligned incoming sites, 22/50 targets;",
        len(machines),
        "player(s); negatives",
        6 if args.negative else "not run",
    )
    print(
        "shapes",
        len({key(c, p) for p in co}),
        "unique Linux",
        sum(len(names[p]) == 1 for p in co),
        "unique Mac",
        sum(len(mac[p]) == 1 for p in co),
    )
    print("digest", digest)


if __name__ == "__main__":
    main()
