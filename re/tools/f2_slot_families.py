#!/usr/bin/env python3
"""Static Linux FDE/vtable cross-check. Never load or execute a sample."""

import argparse
import csv
from collections import Counter, defaultdict
from functools import cache
from hashlib import sha256
from pathlib import Path
import re
import struct
import subprocess

from addr_probe import Ctx
from capstone.x86_const import X86_OP_IMM
from f2_fmt import shape
from linux_history_contracts import CS, relative
from linux_history_names import LINUX, RE, check, pinned
from low_fde_groups import selected, verify_subjects
from low_fde_sites import cohort, instructions
from macos_symbols import Mach, slices
from player_machine import player_elf_machines, rustc_196

# Recompute lengths from the frozen V3 low F2 input. Optional independent screen check.
PCS = {
    int(x, 16)
    for x in """
547db0 547f70 54f6a0 550d30 554b70 556920 556970 56abe0 56ac10 56b570
57ae80 57fa90 57fae0 587a00 591720 591770 5917c0 5ad030 5adb00 5cc320
617390 66a090 66a4d0 685280 6852d0 6a4d40 74f510 74f530 752ca0 764a10
7706f0 779c00 779ca0 779cf0 779d90 77f660 77f6a0 77f710 78c9d0 78cad0
78cdd0 78ddc0 799ae0 79e3b0 7a3530 7a3580 7a3620 7a3670 7a36c0 7a3a90
7c2450 7f5580 7ff4d0 8187b0 8227b0 8228f0 8229d0 822a80 822f40 8262d0
826410 8264c0 826570 8267a0 89c350 89ee20 8c1300 8cb1d0 90c4b0 90f810
""".split()
}
TASK = {0x57FA90: 0x775990, 0x57FAE0: 0x775940, 0x66A090: 0x7841E0}
MAC = {
    0x550D30: 0x7776A8,
    0x5ADB00: 0x77D068,
    0x591720: 0x77C878,
    0x591770: 0x77C838,
    0x5917C0: 0x77C858,
    0x587A00: 0x777CF0,
    0x617390: 0x77E4A8,
    0x685280: 0x785BB8,
    0x6852D0: 0x7856D0,
}
ENUM = {0x547F70, 0x66A4D0, 0x7706F0, 0x799AE0, 0x89EE20}
WRITE = (0x74F530, 0x74F510)


def hx(seq):
    return ",".join(hex(z) for z in seq) or "-"


def digest(data):
    return sha256(repr(data).encode()).hexdigest()


def word(c, v):
    return c.rel[v] if v in c.rel else struct.unpack("<Q", c.read(v, 8))[0]


def header(c, a):
    return (word(c, a + 8), word(c, a + 16), int(bool(word(c, a))))


def reverse(c):
    slots = defaultdict(list)
    for a, b in sorted(c.rel.items()):
        slots[b].append(a)
    return slots


def positive(c):
    (i,) = CS.disasm(c.read(0x3C30C1, 6), 0x3C30C1)
    check(
        i.mnemonic == "call"
        and relative(i) == 0x9BAC98
        and c.rel[relative(i)] == 0x3C2530,
        "GOT control",
    )


def offset(c, p, s):
    if p in TASK:
        return 16
    if p == WRITE[1] or (c.rel.get(s - 40) == c.rel[s]):
        return 32
    return 24


def load(c, scope):
    frozen = cohort(RE / "fixtures/v3_task_f2_hrest_rest.tsv")
    ext = {p: int(frozen[p]["fde_end"], 0) for p in PCS}
    check(
        len(ext) == 70 and all(c.fde_extent(p) == (p, q) for p, q in ext.items()), "FDE"
    )
    slots = reverse(c)
    if scope:
        rows = [
            (int(r[0], 16), int(r[1], 16), int(r[4]))
            for r in selected(scope, c, __file__)
        ]
        check(
            sorted(rows) == sorted((p, q, len(slots[p])) for p, q in ext.items()),
            "screen",
        )
    return ext, {p: slots[p] for p in sorted(PCS)}


def anchors(c, slots):
    positive(c)
    section = c.elf.sec(".data.rel.ro")
    x = section["addr"]
    raw = c.elf.data
    start = struct.unpack_from("<Q", raw, 32)[0]
    stride, count = struct.unpack_from("<HH", raw, 54)
    (relro,) = [
        ph
        for i in range(count)
        if (ph := struct.unpack_from("<II6Q", raw, start + i * stride))[0] == 0x6474E552
    ]
    check(
        relro[3] <= x and x + section["size"] <= relro[3] + relro[6], "GNU_RELRO range"
    )
    tabs = {s: s - offset(c, p, s) for p in slots for s in slots[p]}
    check(len(tabs) == 83 and len(set(tabs.values())) == 82, "table/slot count")
    check(
        all(x <= t <= s < x + section["size"] and s % 8 == 0 for s, t in tabs.items()),
        "section",
    )
    check(
        digest([(s, t, c.rel[s]) for s, t in tabs.items()])
        == "c62edcfd8ae8a2bd34c31c35d83f791bdc28b0113f44fc22aca341aaaf1b9326",
        "slot pin",
    )
    for p, ss in slots.items():
        if p in TASK:
            continue
        h = {header(c, tabs[s]) for s in ss}
        check(len(h) == 1 and next(iter(h))[1] in (1, 2, 4, 8, 16), "layout")
        for s in ss:
            t = tabs[s]
            if s - t == 32:
                if p == WRITE[1]:
                    check(c.rel[t + 24] == WRITE[0], "write_str")
                else:
                    check(
                        c.rel[t + 40] == t - 32
                        and c.rel[t - 8] == p
                        and header(c, t - 32) == header(c, t),
                        "error pair",
                    )
    return tabs


def sources(c, tabs):
    text = c.elf.sec(".text")
    raw = c.elf.data[text["offset"] : text["offset"] + text["size"]]
    heads = set(tabs.values())
    uses = defaultdict(list)
    for m in re.finditer(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", raw):
        pc = text["addr"] + m.start()
        t = pc + 7 + struct.unpack_from("<i", raw, m.start() + 3)[0]
        if t not in heads:
            continue
        a, b = c.fde_extent(pc)
        check(
            (pc, 7, "lea") in [(i, n, k) for i, n, k, _ in instructions(c, a, b)],
            "instruction boundary",
        )
        uses[t].append(f"{a:#x}@{pc:#x}")
    check(len(uses) == 76 and sum(map(len, uses.values())) == 95, "LEA counts")
    for t in heads - set(uses):
        check(
            t + 32 in uses and c.rel[t + 72] == t and c.rel[t + 24] == c.rel[t + 64],
            "indirect table",
        )
        uses[t] = [f"backref@{t + 72:#x}"]
    return uses


@cache
def code(c, p):
    a, b = c.fde_extent(p)
    check(p == a, "function start")
    return list(CS.disasm(c.read(a, b - a), a))


def target(i):
    if i.mnemonic.startswith("j") and i.operands[0].type == X86_OP_IMM:
        return i.operands[0].imm
    return relative(i)


@cache
def refs(c, p):
    a, b = c.fde_extent(p)
    return tuple(
        v for i in code(c, p) if (v := target(i)) is not None and not a <= v < b
    )


def calls(c, p):
    return [c.rel.get(v, v) for v in refs(c, p) if c.owner(c.rel.get(v, v))]


@cache
def body(c, p, depth=0):
    a, b = c.fde_extent(p)
    check(a == p, "entry")
    raw, marks = shape(c, p, b - p)
    nested = (
        tuple(body(c, q, depth - 1) if c.owner(q) == q else None for q in calls(c, p))
        if depth
        else ()
    )
    return raw, tuple(marks), nested


def inner(c, p):
    return [
        (i, t)
        for i, t in enumerate(refs(c, p))
        if t + 24 in c.rel
        and word(c, t + 16) in (1, 2, 4, 8, 16)
        and word(c, t + 8) <= 128
        and c.owner(c.rel[t + 24]) == c.rel[t + 24]
    ]


def methods(c, p):
    return [(i, header(c, t), body(c, c.rel[t + 24])) for i, t in inner(c, p)]


def url_errors(c, p, read=None):
    """Compare the switch in tag order. A relative jump delta can look like a word."""
    read = read or c.read
    ins = code(c, p)
    check(
        len(ins) == 46
        and [i.mnemonic for i in ins[:6]]
        == ["mov", "movzx", "lea", "movsxd", "add", "jmp"]
        and ins[3].op_str == "rcx, dword ptr [rdx + rcx*4]"
        and ins[5].op_str == "rcx",
        "URL dispatch",
    )
    base = target(ins[2])
    ro = c.elf.sec(".rodata")

    def data(t, n):
        check(ro["addr"] <= t <= ro["addr"] + ro["size"] - n, "URL data")
        return read(t, n)

    dest = [base + v for v in struct.unpack("<10i", data(base, 40))]
    check(sorted(dest) == [i.address for i in ins[6::4]], "URL destinations")
    strings = {}
    for k in range(6, len(ins), 4):
        site, size, arg, jump = ins[k : k + 4]
        check(
            site.mnemonic == "lea"
            and site.op_str.startswith("rsi, ")
            and size.mnemonic == "mov"
            and size.op_str.startswith("edx, ")
            and size.operands[1].type == X86_OP_IMM
            and arg.op_str == "rdi, rax"
            and jump.mnemonic == "jmp"
            and target(jump) in c.rel,
            "URL arm",
        )
        n = size.operands[1].imm
        check(0 < n <= 64, "URL length")
        strings[site.address] = data(target(site), n)
    result = [strings[t] for t in dest]
    check(
        digest(result)
        == "b245a3f0dced19f720f088024efc85c2489fbd474a9f806a433f80dd2cd053bb",
        "URL messages",
    )
    return result


def prefixes(c, p):
    ro = c.elf.sec(".rodata")
    return [
        (i, b)
        for i, t in enumerate(refs(c, p))
        if ro["addr"] <= t < ro["addr"] + ro["size"] - 2
        and (b := c.read(t, 3)).isalpha()
    ]


def details(c, p):
    return prefixes(c, p), [
        (body(c, q, 1), methods(c, q), prefixes(c, q))
        for _, t in inner(c, p)
        if (q := c.rel[t + 24])
    ]


def labels(c, p, n):
    a, b = refs(c, p)[:2]
    out = []
    for i in range(n):
        size = word(c, a + i * 8)
        if not 0 < size <= 64:
            return None
        s = (
            c.rel[b + 8 * i]
            if b + 8 * i in c.rel
            else b + struct.unpack("<i", c.read(b + 4 * i, 4))[0]
        )
        out.append(c.read(s, size))
    return out


def symbols(path):
    names = defaultdict(set)
    for line in subprocess.check_output(
        ["nm", "-C", "--defined-only", path], text=True
    ).splitlines():
        row = line.split(None, 2)
        if len(row) == 3 and row[1] in ("t", "T"):
            names[int(row[0], 16)].add(row[2])
    check(
        any("gw2_rebuild::" in s for nameset in names.values() for s in nameset),
        "player symbols",
    )
    return names


def player(c, slots, path):
    check(rustc_196(path), "need rustc 1.96.0")
    d = Ctx(path)
    d.rd = d.read
    names = symbols(path)
    rev = reverse(d)
    fixed = {
        0x92DC60: "<core::net::ip_addr::Ipv4Addr as core::fmt::Display>::fmt",
        0x92D7D0: "<u16 as core::fmt::Display>::fmt",
        0x92EEB0: "<str as core::fmt::Debug>::fmt",
        0x923430: "<core::fmt::Formatter>::debug_tuple_field1_finish",
    }
    lengths = {c.fde_extent(p)[1] - p for p in PCS | set(fixed)}
    index = defaultdict(list)
    for pc, size in d.fde_ranges:
        if size in lengths:
            index[body(d, pc)].append(pc)
    for p, label in fixed.items():
        (a,) = index[body(c, p)]
        check(names[a] == {label}, "forward target " + label)
    rows = {}
    for p, ss in slots.items():
        if p in TASK:
            continue
        original = header(c, ss[0] - offset(c, p, ss[0]))
        candidates = index[body(c, p)]
        layout = [
            a
            for a in candidates
            if any(header(d, s - offset(d, p, s)) == original for s in rev[a])
        ]
        nested = [
            a
            for a in layout
            if methods(c, p) == methods(d, a) and body(c, p, 1) == body(d, a, 1)
        ]
        resolved = [a for a in nested if body(c, p, 2) == body(d, a, 2)]
        if p == 0x587A00:
            check(
                nested
                and all(
                    any("std::io::error::Error" in n for n in names[a]) for a in nested
                )
                and not resolved,
                "two-hop",
            )
        if p == 0x5917C0:
            check(
                candidates
                and all(any("WhichCaptures" in n for n in names[a]) for a in candidates)
                and not layout,
                "Host layout",
            )
        note = "-"
        if p == 0x6A4D40:
            msgs = url_errors(c, p)
            check(calls(c, p) == [0x9245A0] * 10, "URL writer")
            resolved = [
                a
                for a in resolved
                if url_errors(d, a) == msgs
                and len(set(calls(d, a))) == 1
                and "<core::fmt::Formatter>::write_str" in names[calls(d, a)[0]]
            ]
            note = "messages=10/" + digest(msgs)[:12]
        else:
            resolved = [a for a in resolved if details(c, p) == details(d, a)]
        if p in ENUM | {0x554B70}:
            n = 7 if p == 0x554B70 else 3
            lit = labels(c, p, n)
            check(lit and len(set(lit)) == n, "labels")
            note = "labels=" + str(n) + "/" + digest(lit)[:12]
            resolved = [a for a in resolved if labels(d, a, n) == lit]
        if not resolved:
            check(p in MAC and p != 0x6852D0, ("unmatched", hex(p)))
            continue
        labels_found = {name for a in resolved for name in names[a]}
        check(
            all(names[a] for a in resolved) and len(labels_found) == 1,
            ("ambiguous", hex(p), labels_found),
        )
        (name,) = labels_found
        check("core::fmt::" in name and (name.endswith("::fmt") or p in WRITE), name)
        if p in WRITE:
            check(
                all(
                    any(
                        d.rel.get(s - (8 if p == WRITE[1] else 0))
                        in index[body(c, WRITE[0])]
                        and d.rel.get(s + (0 if p == WRITE[1] else 8))
                        in index[body(c, WRITE[1])]
                        for s in rev[a]
                    )
                    for a in resolved
                ),
                "Write pair",
            )
        rows[p] = (name, hx(resolved), note)
    # Tokio has a seven-method dispatch table, not a drop/size/alignment prefix.
    family = {
        n.split("::<", 1)[1].split("<", 1)[0]: q
        for q, z in names.items()
        for n in z
        if n.startswith("tokio::runtime::task::raw::dealloc::<")
    }
    for p, key in zip(
        TASK,
        [
            "reqwest::blocking::client::forward",
            "core::pin::Pin",
            "tokio::runtime::blocking::task::BlockingTask",
        ],
    ):
        n = family[key]
        (b,) = rev[n]
        (s,) = slots[p]
        named = [
            next(
                k
                for k in names[d.rel[b + 8 * i]]
                if k.startswith("tokio::runtime::task::raw::")
            )
            for i in range(-2, 5)
        ]
        verify_names(named)
        aligned = [
            i + 2
            for i in range(-2, 5)
            if body(c, c.rel[s + 8 * i]) == body(d, d.rel[b + 8 * i])
        ]
        check(
            aligned == ([0, 1, 3, 4, 5, 6] if p == 0x66A090 else [0, 1, 3, 4]),
            "task dispatcher signatures",
        )
        rows[p] = (
            "tokio::runtime::task::raw::dealloc",
            hex(n),
            "peer-slots=" + ",".join(map(str, aligned)),
        )
    return rows


def verify_names(named):
    methods = "poll schedule dealloc try_read_output drop_join_handle_slow drop_abort_handle shutdown"
    check(
        " ".join(n.split("::<", 1)[0].rsplit("::", 1)[1] for n in named) == methods
        and len({n.split("::<", 1)[1] for i, n in enumerate(named) if i != 1}) == 1,
        "method sequence",
    )


def release(ins, via, layout, extra):
    # Both the normal and the cleanup release. This is a control-flow signature, not execution.
    actions = []
    for i in ins:
        if (
            i.mnemonic == "mov"
            and i.op_str.startswith(("esi, ", "edx, "))
            and i.operands[1].type == X86_OP_IMM
        ):
            actions.append((i.op_str[:3], i.operands[1].imm))
        if i.mnemonic in ("jmp", "call") and target(i) == via:
            actions.append(i.mnemonic)
    check(
        actions
        == [
            ("esi", layout),
            ("edx", 128),
            "jmp",
            ("esi", layout),
            ("edx", 128),
            "call",
        ],
        "release shape",
    )
    check(
        sum(i.op_str == "qword ptr [rax + 0x18]" and i.mnemonic == "call" for i in ins)
        == extra,
        "optional dispatch",
    )


def mac(c, slots, mslots):
    raw = slices()["x86_64"]
    m = Mach("x86_64", raw, extra_crates=(b"",))
    names = {p: n for n, r in m.names.items() for p in r}

    def u(a):
        return struct.unpack_from("<Q", raw, a)[0]

    def dis(a):
        return list(CS.disasm(m.span(a), a))

    def targets(a):
        return [
            v
            for i in dis(a)
            if (v := target(i)) is not None and not a <= v < a + len(m.span(a))
        ]

    def child(a):
        (entry,) = [
            u(t + 24)
            for t in targets(a)
            if t >= 0x700000 and u(t + 16) == 8 and u(t + 8) == 8 and u(t + 24) in names
        ]
        return entry

    def has(p, n, lit):
        return all(
            any(c.read(t, len(k)) == k for t in refs(c, p) if t not in c.rel)
            and any(raw[t : t + len(k)] == k for t in targets(n))
            for k in lit
        )

    out = {}
    for p, s in mslots.items():
        (base,) = slots[p]
        n = u(s)
        check(n in m.starts and n in names, "Mac method")
        if p in TASK:
            named = [names[u(s + 8 * i)] for i in range(-2, 5)]
            verify_names(named)
            offsets = tuple(word(c, base + 8 * i) for i in range(5, 8))
            check(offsets == struct.unpack_from("<3Q", raw, s + 40), "task offsets")
            check(
                c.rel[0x9BA5A0] == 0x528070
                and names[0x1963D0] == "__rustc::__rust_dealloc",
                "release role",
            )
            size = 896 if p == 0x57FA90 else 128
            extra = 2 if p == 0x66A090 else 0
            release(code(c, p), 0x9BA5A0, size, extra)
            release(dis(n), 0x1963D0, size, extra)
            note = f"raw[2];offsets={offsets};size/align={size}/128;dispatches={extra}"
        else:
            check(
                header(c, base - 24) == (u(s - 16), u(s - 8), int(bool(u(s - 24))))
                and "core::fmt::Debug" in names[n],
                "Mac table",
            )
            if p in (0x587A00, 0x617390):
                (q,) = calls(c, p)
                (k,) = targets(n)
                if p == 0x587A00:
                    check(
                        q == 0x92DE60
                        and calls(c, q) == [0x92DC60]
                        and names[k]
                        == "<core::net::ip_addr::Ipv4Addr as core::fmt::Debug>::fmt"
                        and names[targets(k)[0]]
                        == "<core::net::ip_addr::Ipv4Addr as core::fmt::Display>::fmt",
                        "IPv4 tail",
                    )
                    note = "two-hop Debug -> Display"
                else:
                    a, b = targets(k)[:2]
                    lit = labels(c, q, 5)
                    check(
                        q == 0x627060
                        and lit
                        == [
                            raw[u(b + 8 * i) : u(b + 8 * i) + u(a + 8 * i)]
                            for i in range(5)
                        ],
                        "enum formatting labels",
                    )
                    note = "forward;labels=5/" + digest(lit)[:12]
            else:
                ((_, t),) = inner(c, p)
                q = c.rel[t + 24]
                k = child(n)
                literals = (
                    (b"Unknown", b"V18")
                    if p in (0x550D30, 0x5ADB00)
                    else (b"Some", b"None")
                )
                check(
                    has(p, n, literals)
                    and 0x923430 in calls(c, p)
                    and any(
                        names.get(z)
                        == "<core::fmt::Formatter>::debug_tuple_field1_finish"
                        for z in targets(n)
                    ),
                    "tuple labels",
                )
                note = (
                    f"{literals[0].decode()}/{literals[1].decode()};child={q:#x}/{k:#x}"
                )
                if p in (0x550D30, 0x5ADB00, 0x591720):
                    check(
                        0x92D7D0 in calls(c, q)
                        and names[k] == "<&u16 as core::fmt::Debug>::fmt",
                        "u16",
                    )
                elif p == 0x591770:
                    check(
                        calls(c, q) == [0x92EEB0]
                        and names[k] == "<&&str as core::fmt::Debug>::fmt",
                        "str",
                    )
                elif p == 0x5917C0:
                    check(
                        has(q, k, (b"Ipv4", b"Ipv6", b"Domain"))
                        and [c.rel[v + 24] for _, v in inner(c, q)]
                        == [0x587A00, 0x54F7D0, 0x587A10]
                        and "url::host::Host" in names[k],
                        "Host",
                    )
                    note += ";Ipv4/Domain/Ipv6"
                elif p == 0x685280:
                    check(
                        "Vec<http::header::value::HeaderValue>" in names[k],
                        "nested list item",
                    )
                    ((_, v),) = inner(c, q)
                    (r,) = calls(c, c.rel[v + 24])
                    (j,) = targets(child(k))
                    check(
                        calls(c, q) == [0x9229D0, 0x921E40, 0x921FA0]
                        and r == 0x6B8240
                        and has(r, j, [b"Sensitive"])
                        and "HeaderValue" in names[j],
                        "nested list item",
                    )
                    note += f";list->item={r:#x}/{j:#x}"
                else:
                    check(
                        p == 0x6852D0
                        and names[k] == "<&usize as core::fmt::Debug>::fmt",
                        "usize",
                    )
        out[p] = (names[n], f"{s:#x}->{n:#x}", note)
    return out


def negative(c, slots):
    def reject(test, key):
        try:
            test()
        except ValueError as e:
            if str(e) == key:
                return
            raise
        raise ValueError("control escaped: " + key)

    # Only the in-memory relocation dictionary changes. No file writes.
    for v, bad, msg in [
        (0x9BAC98, 0, "GOT control"),
        (0x978968, 0x74F530, "slot pin"),
        (0x964640, 0, "error pair"),
    ]:
        old = c.rel[v]
        try:
            c.rel[v] = bad
            reject(lambda: anchors(c, slots), msg)
        finally:
            c.rel[v] = old
    for p, s, msg in [
        (0x591720, 0x7776A8, "tuple labels"),
        (0x685280, 0x7856D0, "nested list item"),
        (0x66A090, 0x775940, "task offsets"),
    ]:
        reject(lambda: mac(c, slots, {p: s}), msg)
    url = 0x6A4D40
    table, text = refs(c, url)[:2]

    def swap(t, n):
        raw = c.read(t, n)
        return raw[4:8] + raw[:4] + raw[8:] if t == table else raw

    def last(t, n):
        raw = c.read(t, n)
        return raw[:-1] + bytes([raw[-1] ^ 1]) if t == text else raw

    for change in (swap, last):
        reject(lambda: url_errors(c, url, change), "URL messages")
    print(
        "negative: GOT, slot, backref, equal-layout enum, equal-layout Option, equal-size task, URL tag, URL suffix"
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--scope", type=Path, help="checked low_fde_scope.py TSV")
    ap.add_argument("--player96", action="append", type=Path, required=True)
    ap.add_argument("--negative", action="store_true")
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()
    if not __debug__:
        ap.error("use without -O")
    pinned(LINUX)
    check(
        rustc_196(LINUX) and set(player_elf_machines(args.player96).values()) == {62},
        "ELF machine",
    )
    c = Ctx(LINUX)
    c.rd = c.read
    ext, slots = load(c, args.scope)
    verify_subjects(__file__, ext)
    tabs = anchors(c, slots)
    uses = sources(c, tabs)
    cross = mac(c, slots, MAC | TASK)
    samples = []
    for path in args.player96:
        sample = player(c, slots, path)
        check(
            len(sample) == 62 and set(sample) | set(cross) == PCS, "all evidence sets"
        )
        if samples:
            check(
                {p: (n, x) for p, (n, _, x) in sample.items()}
                == {p: (n, x) for p, (n, _, x) in samples[0].items()},
                "different players",
            )
        samples.append(sample)
        print(
            "player",
            sha256(path.read_bytes()).hexdigest(),
            path.name,
            len(sample) - len(TASK),
            "normalized matches, 3 task peers",
        )
    rows = []
    for p, ss in slots.items():
        name, _, lit = samples[0].get(p, ("-", "-", "-"))
        mn, ms, mnote = cross.get(p, ("-", "-", "-"))
        if p == 0x6852D0:
            check(name == mn, "Option")
        label = name if name != "-" else mn
        family = (
            "raw::dealloc"
            if p in TASK
            else label.split("core::fmt::")[-1].split(">")[0]
        )
        method = (
            "task-peers+Mac"
            if p in TASK
            else "Mac"
            if name == "-"
            else "Linux96+Mac"
            if mn != "-"
            else "Linux96"
        )
        slots_info = "|".join(f"{tabs[s]:#x}+{s - tabs[s]}={s:#x}" for s in ss)
        sites = "|".join(",".join(uses[tabs[s]]) for s in ss)
        layout = "task" if p in TASK else "/".join(map(str, header(c, tabs[ss[0]])))
        players = (
            "|".join(sample[p][1] for sample in samples) if p in samples[0] else "-"
        )
        rows.append(
            (
                hex(p),
                hex(ext[p]),
                family,
                method,
                slots_info,
                layout,
                sites,
                hx(calls(c, p)),
                hx(c.rel[t + 24] for _, t in inner(c, p)),
                label,
                players,
                lit,
                ms,
                mn,
                mnote,
            )
        )
    counts = Counter(r[2] for r in rows)
    check(
        counts == {"Debug": 59, "Display": 6, "Write": 2, "raw::dealloc": 3},
        "family count",
    )
    print(
        "70 frozen FDEs, 83 slots, 82 heads, 95 LEAs to 76 heads, 6 backrefs",
        dict(counts),
        dict(Counter(r[3] for r in rows)),
    )
    fingerprint = digest([(r[0], r[9]) for r in rows])
    check(
        fingerprint
        == "843d261bcfc8718f0b0f75ddf84e9ea4f59dae8f8636068e1f452a7bbc94a7aa",
        "candidate paths",
    )
    print("candidate paths", fingerprint)
    if args.negative:
        negative(c, slots)
    if args.output:
        with args.output.open("w", newline="") as f:
            w = csv.writer(f, delimiter="\t", lineterminator="\n")
            w.writerow(
                "start end inferred_family crosscheck table+decimal_offset=slot size/align/has_drop parent@lea_or_backref code_targets nested_methods inferred_path player_method_or_task_peer_pc label_or_peer_check Mac_x64_slot->entry Mac_x64_symbol Mac_checks".split()
            )
            w.writerows(rows)


if __name__ == "__main__":
    main()
