#!/usr/bin/env python3
"""Read-only Linux V3 low FDE audit: instruction references plus relocation slots."""

import argparse
import csv
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
import struct

from addr_probe import Ctx, ghidra_starts
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from linux_history_names import LINUX, pinned, command, demangle
import low_fde_scope as scope
import low_fde_sites as low
from low_fde_groups import verify_subjects
from low_fde_sites import req
from player_machine import player_elf_machines, rustc_196

INS = Cs(CS_ARCH_X86, CS_MODE_64)
INS.detail = True
GRAPH = "d5e17eb13de88ef8fe3696ade4d9aec807d126771222304f94f23e6f6f06ac6c"
DEALLOC = 0x528070
FREE_SLOT = 0x9BE1F0
WRITE, TUPLE = 0x9245A0, 0x923430
METHODS = {0x58D4C0: (1, 1), 0x8229A0: (2, 2), 0x827B60: (4, 2), 0x827C60: (4, 2)}
LOADS = {0x68EBD0, 0x74C8E0}
FORMATS = METHODS.keys() | LOADS
# Offsets of literal loads within the FDE, and byte lengths.
LITERALS = {
    0x68EBD0: [(8, 59), (0x1D, 83)],
    0x74C8E0: [(0x18, 4), (0x6C, 3), (0x73, 4), (0x8E, 3), (0xF7, 21)],
    0x8229A0: [(8, 9)],
    0x827B60: [(0x16, 6), (0x2B, 9), (0x49, 17)],
    0x827C60: [(0x13, 6), (0x34, 17), (0x1C0, 7)],
}
TABLES = {0x827B60: (6, 10), 0x827C60: (3, 28)}


def hx(k):
    return f"0x{k:x}"


def check_graph(e, r):
    raw = json.dumps([sorted(e), sorted(r)], separators=(",", ":")).encode()
    req(sha256(raw).hexdigest() == GRAPH, "all sites and slots")


def cohort(c):
    keys, labels = scope.join()
    hits = low.validate(c, set(ghidra_starts()))
    excluded = {c.owner(x) for x in hits.keys() | {low.PREVIOUS} | low.ALIGNED}
    a, b = scope.incoming(c, keys)
    e = scope.verify(a, b, keys)
    both = {t for *_, t in e} & {t for _, t in b}
    selected = sorted(
        k
        for k in both - excluded
        if not labels.get(k) and keys[k] - k not in {24, 71, 73, 126, 130, 208}
    )
    edges = [r for r in e if r[-1] in selected]
    rel = [r for r in b if r[-1] in selected]
    req(len(selected) == 64 and len(edges) == 159 and len(rel) == 76, "cohort")
    req(all(c.fde_extent(k) == (k, keys[k]) for k in selected), "Linux extents")
    check_graph(edges, rel)
    return selected, edges, rel


def section(c, name, x):
    s = c.elf.sec(name)
    return s["addr"] <= x < s["addr"] + s["size"]


def image(path):
    c = Ctx(path)
    c.starts = {p: n for p, n in c.fde_ranges if section(c, ".text", p)}
    c.names = defaultdict(list)
    if path != LINUX:
        table = re.findall(
            r"^([a-f0-9]+) ([Tt]) (\S+)$", command("nm", "--defined-only", path), re.M
        )
        for sym in demangle([(int(x, 16), 0, m, n) for x, m, n in table]):
            c.names[sym.addr].append(sym.name)
    return c


@lru_cache(None)
def body(c, p):
    # Preserve internal jumps and all non-address immediates.
    data = bytearray(c.read(p, c.starts[p]))
    refs = {}
    for a, n, m, o in low.instructions(c, p, p + len(data)):
        j = a - p
        if "rip" in o:
            [i] = INS.disasm(bytes(data[j : j + n]), a)
            t, at, w = a + n + i.disp, i.disp_offset, 4
        elif (m.startswith("j") or m == "call") and o.startswith("0x"):
            t = int(o, 16)
            if p <= t < p + len(data):
                continue
            [i] = INS.disasm(bytes(data[j : j + n]), a)
            at, w = i.imm_offset, i.imm_size
        else:
            continue
        req(
            w in (1, 4)
            and 0 < at <= n - w
            and a + n + int.from_bytes(data[j + at : j + at + w], "little", signed=True)
            == t,
            ("displacement", hx(a)),
        )
        refs[j] = (m, t, c.rel.get(t, t))
        data[j + at : j + at + w] = bytes(w)
    return (
        bytes(data),
        tuple((j, m, t in c.rel) for j, (m, t, d) in refs.items()),
    ), refs


def free_path(c, path, start):
    [(op, t, d)] = body(c, start)[1].values()
    [(op2, s, u)] = body(c, d)[1].values()
    req(op == op2 == "jmp" and t == d and s == u, "deallocation jumps")
    slots = {
        int(a, 16)
        for a in re.findall(
            r"^([0-9a-f]+)\s+\S+\s+R_X86_64_GLOB_DAT\s+0+\s+free@GLIBC_2\.2\.5\s",
            command("readelf", "-rW", path),
            re.M,
        )
    }
    req(s in slots, "free import")
    if path == LINUX:
        req(
            (start, d, s) == (DEALLOC, 0x8F3620, FREE_SLOT)
            and c.rel[0x9BA5A0] == start,
            "original deallocation",
        )
    else:
        req("__rustc::__rdl_dealloc" in c.names[d], "named deallocation")
    return start


def dealloc_sites(c, k, func):
    return [
        (i, m)
        for i, (m, s, d) in body(c, k)[1].items()
        if m in ("call", "jmp") and d == func
    ]


def slot_profile(c, s):
    return (*struct.unpack("<QQ", c.read(s + 8, 16)), c.rel.get(s + 24))


def headers(c):
    out = defaultdict(list)
    for s, k in sorted(c.rel.items()):
        if k not in c.starts or not section(c, ".data.rel.ro", s):
            continue
        size, align, method = slot_profile(c, s)
        if (
            method in c.starts
            and align in (1, 2, 4, 8, 16, 32, 64, 128)
            and 0 < size < 65536
            and size % align == 0
        ):
            out[size, align].append((s, k, method))
    return out


def classify(c, k, incoming, slots):
    req(all(c.rel.get(s) == k for s in slots), "target slot")
    if k in LOADS:
        [s] = slots
        req(
            section(c, ".got", s)
            and all((op, v) == ("mov", s) for p, i, op, v, t in incoming),
            "GOT load",
        )
        return "got", [(s, 0, 0, 0)]
    if k in METHODS:
        [s] = slots
        d, a = METHODS[k]
        req(
            section(c, ".data.rel.ro", s)
            and not any(c.read(s - 24, 8))
            and s - 24 not in c.rel
            and slot_profile(c, s - 24) == (d, a, k)
            and all((op, v) == ("lea", k) for p, i, op, v, t in incoming),
            "method +24",
        )
        return "method", [(s, d, a, k)]
    req(
        all(
            (op == "call" and not v) or (op == "lea" and v in slots)
            for p, i, op, v, t in incoming
        )
        and any(v in slots for p, i, op, v, t in incoming),
        "drop references",
    )
    rows = []
    for s in slots:
        d, a, h = slot_profile(c, s)
        req((s, k, h) in c.headers[d, a], "slot header")
        rows.append((s, d, a, h))
    return "head", rows


def fmt_data(c, k, x):
    refs = body(c, x)[1]

    def lea(off):
        op, s, d = refs[off]
        req(op == "lea" and s == d and section(c, ".rodata", s), "literal")
        return s

    if k == 0x58D4C0:
        lengths, base = lea(6), lea(17)
        ns = struct.unpack("<3Q", c.read(lengths, 24))
        if ns != (12, 22, 21) or base != lengths + 24:
            return ()
        return tuple(
            c.read(base + d, n)
            for d, n in zip(struct.unpack("<3i", c.read(base, 12)), ns)
        )
    data = [c.read(lea(off), n) for off, n in LITERALS[k]]
    if k in TABLES:
        off, n = TABLES[k]
        base = lea(off)
        targets = tuple(
            base + d - x for d in struct.unpack(f"<{n}i", c.read(base, n * 4))
        )
        starts = {a - x for a, *_ in low.instructions(c, x, x + c.starts[x])}
        req(len(set(targets)) == n and set(targets) <= starts, "jump table")
        data.append(targets)
    return tuple(data)


def fmt_matches(c, p, k, shapes):
    data = fmt_data(c, k, k)
    req(data and all(data), "format evidence")
    calls = {
        i: d
        for i, (op, s, d) in body(c, k)[1].items()
        if op in ("jmp", "call") and d in (WRITE, TUPLE)
    }
    req(calls and len(calls) >= TABLES.get(k, (0, 1))[1], "format calls")

    def call_ties(y):
        for i, d in calls.items():
            op, s, t = body(p, y)[1][i]
            suffix = "write_str" if d == WRITE else "debug_tuple_field1_finish"
            if (
                "<core::fmt::Formatter>::" + suffix not in p.names[t]
                or body(c, d)[0] != body(p, t)[0]
            ):
                return False
        return True

    matched = [y for y in shapes if call_ties(y) and fmt_data(p, k, y) == data]
    names = sorted({n for x in matched for n in p.names[x]})
    req(
        len(names) == 1
        and re.search(r" as core::fmt::(Display|Debug)>::fmt$", names[0]),
        ("format candidates", hx(k), names),
    )
    return matched, names, sha256(repr(data).encode()).hexdigest()[:16], calls


def cleanup(c, k):
    chain = [k, DEALLOC] if k != 0x587F90 else [k, 0x58A330, 0x6711D0, DEALLOC]
    path = []
    for src, t in zip(chain, chain[1:]):
        refs = [
            f"{hx(src + i)}:{m}:{hx(s) if s != t else '-'}"
            for i, (m, s, d) in body(c, src)[1].items()
            if m in ("call", "jmp") and d == t
        ]
        req(bool(refs), "missing release edge")
        path.append(",".join(refs) + "->" + hx(t))
    return ";".join(path)


def peers(c, p, needed):
    result = defaultdict(list)
    sig = {body(c, t)[0] for t in needed}
    widths = {c.starts[t] for t in needed}
    for y, n in p.starts.items():
        if n in widths and (v := body(p, y)[0]) in sig:
            result[v].append(y)
    return {t: result[body(c, t)[0]] for t in needed}


def drop_candidates(c, p, ins, k, rows, same, release):
    # A call to k alone cannot identify which table was used.
    ties = defaultdict(set)
    for addr, i, op, v, t in ins:
        if op != "lea":
            continue
        for other in same[addr]:
            nm, slot, new = body(p, other)[1][i - addr]
            if nm == "lea" and slot in p.rel:
                ties[v, slot].add((addr, other))
    cand = []
    for s, d, a, h in rows:
        for x, y, z in p.headers[d, a]:
            b = y in same[k] and dealloc_sites(c, k, DEALLOC) == dealloc_sites(
                p, y, release
            )
            m = z in same[h]
            pair = ties.get((s, x))
            if b and m and p.names[y] and p.names[z]:
                cand.append(("BMP" if pair else "BM", s, x, y, z, sorted(pair or [])))
    return cand


def choose(c, p, k, ins, slots, same, release):
    alternatives = []
    role, meta = classify(c, k, ins, slots)
    n = len(same[k])
    if role == "head":
        matches = drop_candidates(c, p, ins, k, meta, same, release)
        strict = [r for r in matches if r[0] == "BMP"]
        kept = strict or matches
        names = sorted({nm for flag, s, x, y, z, a in kept for nm in p.names[y]})
        alternatives = sorted(
            {nm for flag, s, x, y, z, a in matches for nm in p.names[y]} - set(names)
        )
        detail = ";".join(
            f"{hx(s)}>{hx(x)}:{hx(y)}:{hx(z)}"
            + "".join(f"@{hx(i)}>{hx(j)}/{c.starts[i]}" for i, j in pair)
            for flag, s, x, y, z, pair in kept
        )
        proof = cleanup(c, k)
        grade = "BMP" if strict else "BM" if kept else "role"
        if len(names) > 1:
            grade += "?"
    else:
        matched, names, token, calls = fmt_matches(c, p, k, same[k])
        grade = "fmt"
        proof = token + ":" + ",".join(f"{hx(k + i)}>{hx(d)}" for i, d in calls.items())
        detail = ",".join(hx(v) for v in matched)
    refs = ";".join(
        f"{hx(pc)}:{hx(i)}:{op}:{hx(s) if s else '-'}" for pc, i, op, s, t in ins
    )
    tab = ";".join(
        f"{hx(s)}:{d}/{a}:{hx(h) if h else '-'}:{sum(s == v for _, _, _, v, _ in ins)}"
        for s, d, a, h in meta
    )
    return [
        hx(k),
        hx(k + c.starts[k]),
        role,
        refs,
        tab,
        proof,
        n,
        grade,
        detail,
        " | ".join(names),
        context(c, p, k, ins, slots),
        " | ".join(alternatives),
    ]


def audit(c, path, keys, edges, slots):
    p = image(path)
    [alloc] = [k for k, v in p.names.items() if "__rustc::__rust_dealloc" in v]
    release = free_path(p, path, alloc)
    p.headers = headers(p)
    needed = set(keys) | {
        pc for pc, i, op, s, t in edges if op == "lea" and t not in FORMATS
    }
    needed.update(c.rel[s + 24] for s, t in slots if t not in FORMATS)
    same = peers(c, p, needed)
    rows = [
        choose(
            c,
            p,
            k,
            [r for r in edges if r[-1] == k],
            [s for s, x in slots if x == k],
            same,
            release,
        )
        for k in keys
    ]
    print(
        "named",
        sha256(path.read_bytes()).hexdigest(),
        dict(Counter(r[7] for r in rows)),
    )
    return rows, p, same


# Additional context only. A caller or a second method cannot name the drop.
LOC = {
    0x549410: (0x544DF0, 0x130, "hyper-rustls-0.27.2/src/connector.rs", 74, 33),
    0x5496D0: (0x544CD0, 0x97, "hyper-rustls-0.27.2/src/connector.rs", 80, 33),
    0x587F90: (0x561DF0, 0x18F7, "reqwest-0.12.5/src/async_impl/client.rs", 2639, 25),
    0x588D80: (0x58E050, 0x3F, "futures-util-0.3.30/src/future/ready.rs", 32, 35),
    0x6017C0: (0x5FF140, 0xF99, "rustls-0.23.12/src/client/hs.rs", 877, 61),
}
TEXT = {
    0x54A420: (0x66DF30, [(0xA, b"hyper_util::client::legacy::Error")]),
    0x669BA0: (
        0x68AC10,
        [(0x26, b"\x11JoinError::Panic("), (0x55, b"\x15JoinError::Cancelled(")],
    ),
}
SIDE = {
    0x52B9D0: (24, 32),
    0x589F00: (32, 40),
    0x589BA0: (32, 40),
    0x590B80: (24, 32, 40, 48),
    0x5F1DB0: (32, 40, 48, 56),
}


def context(c, p, k, ins, slots):
    attached = {c.rel[s + 24] for s in slots if s + 24 in c.rel}
    if k in LOC:
        a, i, src, line, col = LOC[k]
        req(a in attached or any(a == pc for pc, *_ in ins), "location owner")
        op, r, d = body(c, a)[1][i]
        n, ln, cl = struct.unpack("<QII", c.read(r + 8, 16))
        req(
            op == "lea"
            and c.rel[r] == d
            and 0 < n < 512
            and c.read(d, n).endswith(src.encode())
            and (ln, cl) == (line, col),
            "source location",
        )
        return f"loc:{hx(a + i)}>{hx(r)}:{src}:{line}:{col}"
    if k in TEXT:
        a, vals = TEXT[k]
        req(a in attached, "format owner")
        for off, literal in vals:
            m, r, d = body(c, a)[1][off]
            req(
                m == "lea"
                and section(c, ".rodata", r)
                and c.read(r, len(literal)) == literal,
                "owner text",
            )
        return "literal:" + ",".join(
            f"{hx(a + i)}:{v.lstrip(bytes([17, 21])).decode()}" for i, v in vals
        )
    if k in SIDE:
        extra = []
        for s in slots:
            d, a, h = slot_profile(c, s)

            def follows(x, j):
                old = c.rel.get(s + j)
                new = p.rel.get(x + j)
                return (
                    old in c.starts
                    and new in p.starts
                    and c.starts[old] == p.starts[new]
                    and body(c, old)[0] == body(p, new)[0]
                )

            matches = [
                (x, y)
                for x, y, z in p.headers[d, a]
                if all(follows(x, j) for j in SIDE[k])
            ]
            req(len(matches) == 1, ("method series", hx(k)))
            [(x, y)] = matches
            [name] = p.names[y]
            req(
                name.startswith("core::ptr::drop_in_place::<"),
                "unexpected method series",
            )
            rec = name.split("::<", 1)[1][:-1]
            if k == 0x5F1DB0:
                req(
                    all(
                        any(
                            " as rustls::common_state::State<" in m
                            for m in p.names[p.rel[x + j]]
                        )
                        for j in (24, 32, 40, 48, 56)
                    ),
                    "method family",
                )
                req(
                    not any(
                        m.startswith("<" + rec + " as ") for m in p.names[p.rel[x + 32]]
                    ),
                    "shared methods",
                )
                extra.append(
                    f"{hx(s)}>{hx(x)}:32,40,48,56:rustls::common_state::State(shared)"
                )
                continue
            tail = []
            for j in SIDE[k]:
                methods = [
                    m for m in p.names[p.rel[x + j]] if m.startswith("<" + rec + " as ")
                ]
                req(methods, ("receiver", hx(k)))
                tail.append(f"{j}=" + methods[0].rsplit("::", 1)[-1])
            extra.append(f"{hx(s)}>{hx(x)}:" + ",".join(tail) + ":" + rec)
        return "series:" + ";".join(extra)
    if k in (0x680D40, 0x683DC0):
        [method] = attached
        [(op, t, d)] = body(c, method)[1].values()
        req(op == "movups" and t == d == 0x19D650, "constant getter")
        return "getter:" + hx(t)
    return ""


def rejects(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise ValueError("failed to reject invalid evidence")


def negative(c, p, keys, edges, slots, same, rows):
    wrong = edges[:]
    wrong[0] = wrong[0][:3] + (0, wrong[0][-1])
    if wrong == edges:
        wrong[0] = wrong[0][:3] + (slots[0][0], wrong[0][-1])
    rejects(check_graph, wrong, slots)
    rejects(check_graph, edges, slots[:-1])
    ins = [r for r in edges if r[-1] == 0x58D4C0]
    addr, i, op, v, k = ins[0]
    rejects(classify, c, k, [(addr, i, op, 0x969260, k)], [0x969260])
    z = 0x8229A0
    wrong = [y for y in same[z] if fmt_data(p, z, y) != fmt_data(c, z, z)]
    req(wrong, "format decoy absent")
    rejects(fmt_matches, c, p, z, wrong)
    req(
        any("gw2_rebuild::" in name for y in same[0x587F90] for name in p.names[y]),
        "no jump alias",
    )
    req(
        any(
            "gw2_rebuild::backtracer::" in n
            for _, y, z in p.headers[16, 8]
            if y in same[0x589F00] and z not in same[0x570B90]
            for n in p.names[y]
        ),
        "closure decoy",
    )
    req(
        any(
            "gw2_rebuild::graphwar_button::" in n
            for _, y, z in p.headers[152, 8]
            if y not in same[0x58A530]
            for n in p.names[y]
        ),
        "layout decoy",
    )
    req(
        all(not rows[keys.index(v)][9] for v in (0x587F90, 0x589F00, 0x58A530)),
        "incorrect attribution",
    )
    req(
        {int(r[0], 16) for r in rows if r[11]}
        == {0x54A540, 0x555C80, 0x7A0810, 0x80E050, 0x80E070},
        "lost weaker alternatives",
    )
    req(len(rows[keys.index(0x590B80)][9].split(" | ")) == 2, "ambiguity lost")
    req(
        body(c, 0x680D40)[0] == body(c, 0x683DC0)[0]
        and body(c, 0x680D40)[1][0xF2] != body(c, 0x683DC0)[1][0xF2],
        "different call targets under equal normalized bodies",
    )
    print(
        "negatives: changed xref, missing relocation, code vs slot, wrong formatter, jump alias,"
        " closure, layout, ambiguity, masked call target"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player96", type=Path, action="append", required=True)
    parser.add_argument("--negative", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--write", type=Path)
    group.add_argument("--check", type=Path)
    args = parser.parse_args()
    images = player_elf_machines(args.player96)
    req(
        all(cpu == 62 and rustc_196(path) for path, cpu in images.items()),
        "Linux Rust 1.96 controls",
    )
    pinned(LINUX)
    c = image(LINUX)
    c.headers = headers(c)
    free_path(c, LINUX, DEALLOC)
    keys, edges, slots = cohort(c)
    verify_subjects(__file__, keys)
    print("Linux:", len(keys), "FDEs,", len(edges), "sites,", len(slots), "relocations")
    print(
        "instruction roles:",
        dict(
            Counter(
                (m, "code" if s == t else "slot" if s else "direct")
                for a, i, m, s, t in edges
            )
        ),
    )
    heads = [s for s, t in slots if t not in FORMATS]
    print(
        "heads:", len(heads), "loaded", len(set(heads) & {s for a, i, m, s, t in edges})
    )
    first = None
    for path in args.player96:
        rows, p, same = audit(c, path, keys, edges, slots)
        if args.negative:
            negative(c, p, keys, edges, slots, same, rows)
        if first is None:
            first = rows
        req(
            [(r[0], r[7], r[9], r[11]) for r in first]
            == [(r[0], r[7], r[9], r[11]) for r in rows],
            "cross-player candidates",
        )
        req(
            not any("gw2_rebuild::" in r[9] + r[11] for r in rows),
            "new project match: review",
        )
        req(
            Counter(r[7] for r in rows)
            == dict(BMP=31, BM=12, role=14, fmt=6, **{"BM?": 1}),
            "tier drift",
        )
        body.cache_clear()
    text = StringIO()
    out = csv.writer(text, delimiter="\t", lineterminator="\n")
    out.writerow(
        "start end role sites slots free_or_format shape_count grade named_slots_or_entries candidate context other_BM".split()
    )
    out.writerows(first)
    data = text.getvalue().encode()
    print("primary table", sha256(data).hexdigest())
    if args.check:
        req(args.check.read_bytes() == data, "table drift")
        print("checked", args.check.name)
    elif args.write:
        args.write.write_bytes(data)
        print("wrote", args.write.name)


if __name__ == "__main__":
    main()
