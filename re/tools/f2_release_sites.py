#!/usr/bin/env python3
"""Check 72 low Linux FDEs with direct callers and a deallocator reference.

Compare complete x86-64 FDEs and LSDA call sites. Names describe candidates
in a supplied player, not symbol identities in the stripped reference.
"""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import re

from addr_probe import Ctx, ghidra_starts
from capstone.x86 import X86_OP_IMM
from f2_packet import code, fdes, pads
from f2_tls import norm
from linux_history_contracts import relative
from linux_history_names import LINUX, command
import low_fde_scope as scope
import low_fde_sites as low
from low_fde_groups import verify_subjects
from low_fde_sites import req
from player_machine import player_elf_machines, rustc_196

FREE, SLOT, RESUME = 0x528070, 0x9BA5A0, 0x94B340
UNMATCHED = {
    0x555AF0: ("dispatch", 0x40, 0x63),
    0x574F80: ("dispatch", 0x40, 0x63),
    0x596E00: ("dispatch", 0x40, 0x63),
    0x572060: ("tag16", 0x22, 0x45),
    0x66E290: ("tag17", 0x22, 0x45),
    0x573CE0: ("tag104", 0x22, 0x4F),
    0x57DF10: ("state416", 0x1E, 0x6F),
    0x612F50: ("stride24", 0x51, 0),
}
AMBIGUOUS = {0x6085A0: 6, 0x808B00: 2, 0x81BCA0: 2}


class Image(Ctx):
    rd = Ctx.read

    def __init__(self, path):
        super().__init__(path)
        self.fd = fdes(path)

    def landing(self, p):
        if not self.fd[p][2]:
            return ()
        return tuple(
            (a - p, b - p, c - p if c else 0, action)
            for a, b, c, action in pads(self, self.fd, p)
        )

    def signature(self, p):
        n = self.fd[p][1] - p
        raw, slots = norm(self, p, n)
        return raw, tuple(slots), self.landing(p)

    def edges(self, p):
        for ins in code(self, self.fd, p):
            ref = relative(ins)
            if ins.mnemonic.startswith("j") and ins.operands[0].type == X86_OP_IMM:
                ref = ins.operands[0].imm
            if ref is not None and not p <= ref < self.fd[p][1]:
                yield ins.address - p, ins.mnemonic, self.rel.get(ref, ref)


def sample(ref):
    keys, _ = scope.join()
    inner = low.validate(ref, set(ghidra_starts()))
    split = {ref.owner(x) for x in (inner.keys() | low.ALIGNED | {low.PREVIOUS})}
    edges, slots = scope.incoming(ref, keys)
    incoming = scope.verify(edges, slots, keys)
    selected = {
        a for a, b in keys.items() if 100 <= b - a < 150 and b - a not in (126, 130)
    }
    picks = selected - split - {p for _, p in slots}
    req(
        len(selected) == 98 and len(picks) == 73 and 0x8A8560 in picks,
        "initial low scope",
    )
    picks.remove(0x8A8560)  # TLS destructor checked separately.
    parents = defaultdict(list)
    for owner, pc, kind, slot, dest in incoming:
        if dest in picks:
            req(kind == "call" and not slot, "unexpected incoming edge")
            parents[dest].append((owner, pc - owner))
    req(
        picks == parents.keys() and sum(map(len, parents.values())) == 108,
        "parent scope",
    )
    req(
        len({p for calls in parents.values() for p, _ in calls}) == 80, "unique parents"
    )
    return parents


def allocator(ref):
    req(
        ref.rel.get(SLOT) == FREE and list(ref.edges(FREE)) == [(0, "jmp", 0x8F3620)],
        "deallocator stub",
    )
    req(list(ref.edges(0x8F3620)) == [(0, "jmp", 0x9BE1F0)], "deallocator import slot")
    data = command("readelf", "-Wr", LINUX)
    req(
        sum(
            line.startswith("00000000009be1f0 ") and " free@GLIBC_2.2.5 " in line
            for line in data.splitlines()
        )
        == 1,
        "free import",
    )


def inspect_remainder(ref, p, ops):
    label, call, pad = UNMATCHED[p]

    def op(n):
        return ops[n].op_str

    targets = [c for a, b, c, _ in ref.landing(p) if a <= call < b and c]
    req(
        targets == ([pad] if pad else []) and ops[call].mnemonic == "call",
        ("unwind", hex(p)),
    )
    if label == "stride24":
        req(
            op(0x30) == "r12, 0x18"
            and op(call) == "r13"
            and relative(ops[0x1D]) == SLOT
            and op(0x5B) == "r14, 4"
            and op(0x5F) == "rsi, [r14 + r14*2]"
            and relative(ops[0x74]) == SLOT,
            "element and allocation strides",
        )
    elif label == "state416":
        req(
            op(4) == "eax, byte ptr [rdi + 0x1a0]"
            and op(15) == "eax, 3"
            and relative(ops[call]) == 0x57B590
            and relative(ops[0x79]) == 0x57CBC0
            and op(0x41) == "esi, 0x58"
            and op(0x46) == "edx, 8"
            and relative(ops[0x3B]) == relative(ops[0x55]) == SLOT,
            "state cleanup",
        )
    else:
        test = {
            "dispatch": "[rdi], 0",
            "tag16": "[rdi + 0x10], 7",
            "tag17": "[rdi + 0x11], 2",
            "tag104": "[rdi + 0x68], 2",
        }
        req(
            op(5) == "byte ptr " + test[label] and op(call) == "rax",
            "tag or indirect call",
        )
        req(
            op(call - 11) == "rax, qword ptr [r15]"
            and op(call + 2) == op(pad + 3) == "rsi, qword ptr [r15 + 8]"
            and op(call + 11) == op(pad + 12) == "rdx, qword ptr [r15 + 0x10]"
            and ops[call + 23].mnemonic == "jmp"
            and relative(ops[call + 23]) == SLOT
            and ops[pad + 19].mnemonic == "call"
            and relative(ops[pad + 19]) == SLOT,
            "size and alignment on both arms",
        )
        if label == "dispatch":
            req(
                op(0x17) == "rax, [rdi + 0x20]" and op(0x2B) == "rcx",
                "secondary branch",
            )

    if pad:
        req(list(ref.edges(p))[-1][1:] == ("call", RESUME), "unwind terminator")


def details(ref, parents):
    allocator(ref)
    release = Counter()
    out = {}
    for a in parents:
        ops = {i.address - a: i for i in code(ref, ref.fd, a)}
        out[a] = {i: (op, d) for i, op, d in ref.edges(a)}
        free = [(i, op) for i, (op, d) in out[a].items() if d == FREE]
        req(
            free and all(relative(ops[i]) == SLOT for i, _ in free),
            ("free reference", hex(a)),
        )
        release.update(op for _, op in free)
        if a in UNMATCHED:
            inspect_remainder(ref, a, ops)
    req(release == {"call": 68, "jmp": 68, "mov": 28}, "free sites")
    req(sum(bool(ref.landing(p)) for p in parents) == 39, "exception tables")
    return out


def named(path):
    symbols = defaultdict(set)
    for line in command("nm", "-C", "--defined-only", path).splitlines():
        address, kind, name = line.split(" ", 2)
        if kind in ("t", "T"):
            symbols[int(address, 16)].add(
                re.sub(r"(?<=\w)\[[0-9a-f]{1,16}\](?=::)", "", name)
            )
    return symbols


def correspondence(ref, player, targets):
    signatures = {p: ref.signature(p) for p in targets}
    sizes = {len(s[0]) for s in signatures.values()}
    index = defaultdict(set)
    for p, n in player.fde_ranges:
        if n in sizes:
            index[player.signature(p)].add(p)
    return {p: index[s] for p, s in signatures.items()}


OS_ITER = "alloc::vec::into_iter::IntoIter<std::ffi::os_str::OsString>"
OS_GLUE = f"core::ptr::drop_in_place::<{OS_ITER}>"
ITER_DROPS = {
    f"<alloc::vec::into_iter::IntoIter<{item}> as core::ops::drop::Drop>::drop"
    for item in (
        "alloc::string::String",
        "std::ffi::os_str::OsString",
        "alloc::vec::Vec<u8>",
        "clap_builder::builder::styled_str::StyledStr",
    )
}


def check_iter_pool(symbols, pool):
    expected = ITER_DROPS.copy()
    if any(OS_GLUE in names for names in symbols.values()):
        expected.add(OS_GLUE)
    req(set(pool) == expected, "iterator drop pool")


def compare(ref, parents, out, path):
    req(rustc_196(path), "expected Rust 1.96.0")
    player = Image(path)
    symbols = named(path)
    [release] = [p for p, n in symbols.items() if "__rustc::__rust_dealloc" in n]
    owners = {u for r in parents.values() for u, _ in r}
    children = {
        d
        for edges in out.values()
        for _, d in edges.values()
        if d in ref.fd and d not in (FREE, RESUME)
    }
    match = correspondence(ref, player, parents.keys() | owners | children)
    req({p for p in parents if not match[p]} == set(UNMATCHED), "unmatched set")
    req(sum(bool(match[p]) for p in owners) == 44, "full matching parents")

    def names(choices):
        return sorted(set().union(*(symbols[i] for i in choices)))

    report = {}
    counts = Counter()
    for a in sorted(parents):
        raw = match[a]
        if a == 0x8CC5A0:
            check_iter_pool(symbols, names(raw))
        req(
            all(symbols[p] for p in raw)
            and all(
                n.startswith("core::ptr::drop_in_place::<")
                or n.startswith("<alloc::vec::into_iter::IntoIter<")
                and n.endswith(" as core::ops::drop::Drop>::drop")
                for n in names(raw)
            ),
            "unexpected named role",
        )
        kept = set()
        for p in raw:
            to = {i: (op, d) for i, op, d in player.edges(p)}
            req(to.keys() == out[a].keys(), "relative positions")
            req(
                all(
                    to[i] == (op, release) for i, (op, d) in out[a].items() if d == FREE
                ),
                "deallocation identity",
            )
            if all(
                to[i][1] in match[d]
                for i, (_, d) in out[a].items()
                if d in children and match[d]
            ):
                kept.add(p)
        proven = []
        for u, off in parents[a]:
            if not match[u]:
                continue
            landing = {
                d
                for v in match[u]
                for i, op, d in player.edges(v)
                if i == off and op == "call"
            }
            req(
                bool(landing & kept),
                ("parent points elsewhere", hex(a), hex(u), hex(off)),
            )
            kept &= landing
            proven.append((u, off))
        final = names(kept)
        counts["caller_sites"] += len(proven)
        counts["body_only_unique"] += len(names(raw)) == 1
        if proven:
            level = "parent"
        elif a in UNMATCHED:
            level = UNMATCHED[a][0]
        elif a in AMBIGUOUS:
            level = "ambiguous"
        elif len(names(raw)) > 1:
            level = "child"
        else:
            level = "body"
        counts[level] += 1
        report[a] = (level, sorted(parents[a]), sorted(proven), len(names(raw)), final)
    print("Evidence", dict(counts))
    return report


def validate(output):
    req(
        {a: len(row[-1]) for a, row in output.items() if len(row[-1]) > 1} == AMBIGUOUS,
        "unresolved aliases",
    )
    req(
        {a for a, row in output.items() if not row[-1]} == set(UNMATCHED),
        "unresolved bodies",
    )
    req(
        "vec::Vec<alloc::string::String>" in output[0x8E5810][-1][0]
        and "vec::Vec<std::ffi::os_str::OsString>" in output[0x8E5930][-1][0],
        "crossed string cleanup",
    )
    digest = sha256(repr(list(output.items())).encode()).hexdigest()
    # Only the raw pool above changes. Keep the entire report pinned in each case.
    expected = {
        5: "80003ecf9b93bc96266a482b2fe146be82cc0fee94c7330ac443000fbd8468fb",
        4: "1a3ec334bd25b151e3e5980778f3d4bae6f8154b4775fe6474b66d6abbf66d66",
    }
    req(digest == expected.get(output[0x8CC5A0][3]), "candidate table")
    print("digest", digest)


def controls(ref, report):
    from unittest.mock import patch

    def reject(reason, call):
        try:
            call()
        except ValueError as err:
            req(str(err) == str(reason), ("wrong rejection", err))
            return
        raise ValueError(("accepted negative", reason))

    glue = {1: {OS_GLUE}}
    reject("iterator drop pool", lambda: check_iter_pool(glue, ITER_DROPS))
    reject("iterator drop pool", lambda: check_iter_pool({}, ITER_DROPS | {OS_GLUE}))
    wrong = (ITER_DROPS - {min(ITER_DROPS)}) | {OS_GLUE}
    reject("iterator drop pool", lambda: check_iter_pool({}, wrong))

    with patch.dict(ref.rel, {SLOT: 0x528080}):
        reject("deallocator stub", lambda: allocator(ref))

    def at(p):
        return {i.address - p: i for i in code(ref, ref.fd, p)}

    p = 0x612F50
    ops = at(p)
    ops[0x30] = ops[0x5B]
    reject("element and allocation strides", lambda: inspect_remainder(ref, p, ops))
    p = 0x572060
    bad = {**at(p), 5: at(0x66E290)[5]}
    reject("tag or indirect call", lambda: inspect_remainder(ref, p, bad))
    bad = {**at(p), 0x51: at(p)[0x48]}
    reject("size and alignment on both arms", lambda: inspect_remainder(ref, p, bad))
    with patch.object(ref, "landing", return_value=()):
        reject(("unwind", hex(p)), lambda: inspect_remainder(ref, p, at(p)))
    a, b = 0x8E5810, 0x8E5930
    req(ref.signature(a) == ref.signature(b), "equal shape control")
    swapped = {
        **report,
        a: (*report[a][:-1], report[b][-1]),
        b: (*report[b][:-1], report[a][-1]),
    }
    reject("crossed string cleanup", lambda: validate(swapped))
    row = report[0x81BCA0]
    reject(
        "unresolved aliases",
        lambda: validate({**report, 0x81BCA0: (*row[:-1], row[-1][:1])}),
    )
    row = report[b]
    reject("candidate table", lambda: validate({**report, b: (*row[:2], [], *row[3:])}))
    print(
        "Negative controls rejected: iterator pool, free slot, stride, tag, alignment, landing, name swap, alias loss, caller loss"
    )


def sites(pairs):
    return ",".join(f"{p:#x}+{d:#x}" for p, d in pairs) or "-"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player96", type=Path, action="append", required=True)
    parser.add_argument("--tsv", type=Path)
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    req(__debug__, "run without -O")
    req(set(player_elf_machines(args.player96).values()) == {62}, "player platform")
    ref = Image(LINUX)
    parents = sample(ref)
    verify_subjects(__file__, parents)
    out = details(ref, parents)
    for path in args.player96:
        print("Linux player", sha256(path.read_bytes()).hexdigest())
        report = compare(ref, parents, out, path)
        validate(report)
    if args.negative:
        controls(ref, report)
    if args.tsv:
        with args.tsv.open("x", encoding="utf-8") as f:
            print(
                "start\tend\tshape\tcallers\tmatched_callers\tdistinct_raw_names\tcandidate_names",
                file=f,
            )
            for a, (level, refs, hits, count, labels) in report.items():
                print(
                    hex(a),
                    hex(ref.fd[a][1]),
                    level,
                    sites(refs),
                    sites(hits),
                    count,
                    " | ".join(labels) or "-",
                    sep="\t",
                    file=f,
                )


if __name__ == "__main__":
    main()
