#!/usr/bin/env python3
"""Compare long low-tier FDEs and their incoming sites to named Linux builds.

Only ELF data and disassembly are read. Matching code does not recover the
source-level type uniquely. Keep the names at merged addresses separate.
"""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from struct import unpack
from types import SimpleNamespace

from addr_probe import Ctx
from f2_tls import norm
from linux_history_contracts import CS
from linux_history_names import LINUX, RE, check, command, pinned
from low_fde_scope import incoming
from low_fde_groups import verify_subjects
from low_fde_sites import cohort
from player_machine import rustc_196

# Unresolved by the earlier checks, >=256 bytes, no interior Ghidra starts
# or relocation slots, at least one incoming instruction in a .text FDE.
SITES = {
    0x5A4D20: (0x55D722,),
    0x5DD730: (0x5FDC6F,),
    0x60D3D0: (0x60C933,),
    0x6133C0: (0x613915, 0x613921),
    0x6D31B0: (0x6D315E,),
    0x7796D0: (0x7787F1,),
    0x7A1290: (0x7A1226,),
    0x7A4290: (0x7635CA, 0x76774B, 0x778800, 0x77998A, 0x78D3AA),
    0x7D7D10: (0x7D8324,),
    0x7EF9B0: (0x7EF8ED,),
    0x81BA70: (0x81AA1C, 0x81AC74),
    0x823080: (0x81A197,),
    0x827F30: (0x82902E,),
    0x82BD20: (0x8282D1, 0x82A0E1),
    0x838850: (0x833AF2, 0x833BB7, 0x833BF2, 0x833C2D, 0x833C68),
    0x8CB540: (0x8CBF8D,),
    0x8CB6B0: (0x8CBF5A, 0x8CBF6B, 0x8CBF7C),
    0x8CC190: (0x8CF62F,),
    0x8CC2F0: (0x8CF7AF, 0x8CF92F, 0x8CFAAF, 0x8CFC2F),
}
NO_BODY = {0x5A4D20, 0x5DD730, 0x7A1290}
NO_PARENT = NO_BODY | {0x60D3D0, 0x6133C0, 0x827F30, 0x82BD20}
DFA = "regex_automata::hybrid::id::LazyStateID"
CLASS = "godot_ffi::binding::initialize_class_"
CLASSES = {"core", "server", "editor", "scene"}


def signature(c, p):
    start, end = c.fde_extent(p)
    check(start == p, "not an FDE start")
    raw, mask = norm(SimpleNamespace(rd=c.read), p, end - p)
    return raw, tuple(mask)


def instruction(c, addr):
    return next(CS.disasm(c.read(addr, 15), addr))


def dest(c, addr):
    op = instruction(c, addr)
    if op.mnemonic == "lea":
        return addr + op.size + op.disp
    check(op.mnemonic in ("call", "jmp") and op.op_str.startswith("0x"), "not direct")
    return int(op.op_str, 16)


def source(c, site, file, line, col):
    p = dest(c, site)
    n, r, k = unpack("<QII", c.read(p + 8, 16))
    check(
        (r, k) == (line, col) and c.read(c.rel[p], n).endswith(file.encode()),
        "source position",
    )


def labels(c, p):
    # Twelve simple string cases. The tuple formatter is checked separately.
    ins = list(CS.disasm(c.read(p, 315), p))
    names = []
    for i, j in zip(ins, ins[1:]):
        if i.mnemonic == "lea" and i.op_str.startswith("rsi, [rip"):
            n = (
                j.operands[1].imm
                if j.mnemonic == "mov" and j.op_str.startswith("edx, ")
                else 12
            )
            names.append(c.read(dest(c, i.address), n))
    check(len(names) == 13 and names[3] == b"Unrecognized", "debug labels")
    return names


def group(edges):
    result = defaultdict(list)
    for owner, site, kind, slot, p in edges:
        if p in SITES:
            result[p].append(site)
    check({p: tuple(xs) for p, xs in result.items()} == SITES, "incoming sites")


def reference(c):
    rows = cohort(RE / "fixtures/v3_task_f2_hrest_rest.tsv")
    for p in SITES:
        end = int(rows[p]["fde_end"], 16)
        check(c.fde_extent(p) == (p, end) and end - p >= 256, "extent")
    edges, slots = incoming(c, SITES)
    check(
        (0x3C30C1, "call", 0x9BAC98, 0x3C2530) in [r[1:] for r in edges] and not slots,
        "GOT scan",
    )
    edges = [r for r in edges if r[-1] in SITES]
    group(edges)
    check(
        Counter(r[2] for r in edges) == {"call": 28, "lea": 6, "jmp": 1}, "site kinds"
    )
    check(len({r[0] for r in edges}) == 23, "distinct parents")
    source(c, 0x55D5D7, "hyper-1.4.1/src/proto/h1/encode.rs", 180, 50)
    source(c, 0x8280C6, "neli-0.6.4/src/rtnl.rs", 129, 32)
    source(c, 0x82AB61, "neli-0.6.4/src/rtnl.rs", 103, 32)
    check(c.rel[0x96CD30] == 0x5FDC60 and c.rel[0x96CD20] == 0x5FD1B0, "table roles")
    check(unpack("<QQ", c.read(0x96CD10, 16)) == (8, 8), "table header")
    check(
        [dest(c, a) for a in (0x7A1300, 0x7A1343, 0x7A13DF)]
        == [0x767240, 0x7A1060, 0x767240],
        "first cycle",
    )
    check(
        [dest(c, a) for a in (0x7EFA24, 0x7EFA9C, 0x7EFAFF)]
        == [0x7F6CE0, 0x7EF720, 0x7F6CE0],
        "second cycle",
    )
    check(
        dest(c, 0x7A11FD) == 0x7A2030 and dest(c, 0x7A121C) == 0x7A18D0, "AST neighbors"
    )
    for x, y in ((0x767240, 0x7F6CE0), (0x767020, 0x7F6AC0)):
        check(signature(c, x) == signature(c, y), "same nested cleanup")
    return edges


def same(x, y):
    check(x == y, "same full shape")


def validate_route(q, peers, p, names):
    check(q in peers, "wrong callee")
    if p == 0x7A4290:
        check(all(DFA in n for n in names[q]), "wrong RawTable")


def require_classes(classes):
    check(
        classes == {CLASS + k + "_method_table" for k in CLASSES},
        "merged class parents",
    )


def table_stride(shape, by_shape, names):
    # This is a negative control, not an exact named match. The bucket
    # stride, inner pointer and table size expressions all differ together.
    a, mask = shape
    expected = [
        (122, 254, 253),
        (154, 64, 128),
        (159, 232, 216),
        (172, 240, 224),
        (185, 91, 155),
        (190, 39, 55),
    ]
    found = set()
    for (b, other), pcs in by_shape.items():
        if len(a) != len(b) or mask != other:
            continue
        changes = [
            (i, x, y) for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y
        ]
        if changes == expected:
            found.update(s for q in pcs for s in names[q])
    check(
        len(found) == 2 and all("hashbrown::raw::RawTable<" in s for s in found),
        "table stride control",
    )


# Player symbols constrain the comparison shape, not the original spelling.
LABELS = {
    0x60D3D0: "::CertifiedKey>",
    0x6133C0: "::ChunkVecBuffer>",
    0x6D31B0: "::waker::Entry>",
    0x7796D0: "regex_automata::hybrid::dfa::Cache>",
    0x7A4290: "hashbrown::raw::RawTable<",
    0x7D7D10: "aho_corasick::util::primitives::PatternID>; 16]",
    0x7EF9B0: "regex_syntax::ast::ClassSetItem>",
    0x81BA70: "::RtAddrFamily as core::fmt::Debug",
    0x823080: "neli::err::NlError<",
    0x827F30: "::Rtn as core::fmt::Debug",
    0x82BD20: "::RtAddrFamily as core::fmt::Debug",
    0x838850: "clap_builder::builder::arg::Arg>",
    0x8CB540: "ManualInitCell<godot_ffi::gen::table_builtins::BuiltinMethodTable>",
    0x8CB6B0: "ManualInitCell<godot_ffi::gen::table_scene_classes::ClassSceneMethodTable>",
    0x8CC190: "::<godot_ffi::gen::table_builtins::BuiltinMethodTable>",
    0x8CC2F0: "::<godot_ffi::gen::table_core_classes::ClassCoreMethodTable>",
}


def player(c, edges, path, negative):
    check(rustc_196(path), "expected Linux Rust 1.96")
    m = Ctx(path)
    names = defaultdict(set)
    for line in command("nm", "-nS", "-C", path).splitlines():
        fields = line.split(None, 3)
        if len(fields) == 4 and fields[2] in ("t", "T", "w", "W"):
            names[int(fields[0], 16)].add(fields[-1])
    extra = {
        0x6D2FC0: "std::sync::mpmc::waker::Waker>",
        0x763310: "regex_automata::hybrid::dfa::Cache>",
        0x767490: "regex_automata::hybrid::dfa::Cache>",
        0x7785B0: "regex_automata::hybrid::dfa::Cache>::new",
        0x7796D0: "regex_automata::hybrid::dfa::Cache>",
        0x78D0F0: "regex_automata::hybrid::dfa::Cache>",
        0x7D80F0: "aho_corasick::packed::teddy::generic::Teddy<16>",
        0x7EF720: "regex_syntax::ast::ClassSet>",
        0x819850: "local_ip_address::linux::local_ip_impl",
        0x830430: "clap_builder::builder::command::Command>::_build_self",
        0x8CB8D0: "godot_ffi::binding::GodotBinding>",
        0x8CF4D0: "godot_ffi::binding::initialize_builtin_method_table",
        0x7A18D0: "ClassSetBinaryOp",
        0x7A2030: "Box<regex_syntax::ast::ClassSet>",
        0x5FD1B0: "rustls::",
        0x8CFC50: "ClassMethodKey",
        0x8CFC90: "BuiltinMethodKey",
    }
    pcs = set(SITES) | {a for a, *_ in edges} | extra.keys()
    shapes = {p: signature(c, p) for p in pcs}
    by_shape = defaultdict(set)
    lengths = {len(b) for b, _ in shapes.values()}
    for q, n in m.fde_ranges:
        if n in lengths:
            by_shape[signature(m, q)].add(q)
    table_stride(shapes[0x5A4D20], by_shape, names)
    peers = {p: by_shape[b] for p, b in shapes.items()}
    check(set(LABELS) == SITES.keys() - NO_BODY, "body denominator")
    for p, token in LABELS.items():
        check(
            all(names[q] and all(token in s for s in names[q]) for q in peers[p]),
            hex(p),
        )
    for p, key in extra.items():
        check(
            peers[p]
            and all(names[q] and all(key in s for s in names[q]) for q in peers[p]),
            "named external context",
        )
    check({p for p in SITES if not peers[p]} == NO_BODY, "full-body set")
    classes = set()
    routed = Counter()
    alternatives = set()
    npaths = 0
    for owner, site, kind, _, p in edges:
        check(bool(peers[owner]) == (p not in NO_PARENT), "parent coverage")
        for a in peers[owner]:
            check(
                instruction(m, a + site - owner).mnemonic == kind and names[a], "caller"
            )
            q = dest(m, a + site - owner)
            validate_route(q, peers[p], p, names)
            if p == 0x8CC2F0:
                classes.update(names[a])
            if p == 0x7A4290:
                alternatives.add(q)
            npaths += 1
        if peers[owner]:
            routed[p] += 1
    require_classes(classes)
    check((len(routed), routed.total()) == (12, 26), "parent evidence")
    for p in (0x81BA70, 0x827F30, 0x82BD20):
        for q in peers[p]:
            same(labels(c, p), labels(m, q))
    other = peers[0x7A4290] - alternatives
    check(
        other
        and all(names[q] and all("SmallIndex" in s for s in names[q]) for q in other),
        "ambiguous body",
    )
    print("player", sha256(path.read_bytes()).hexdigest(), npaths, "expanded matches")
    for p in SITES:
        labels_at = sorted(set().union(*(names[q] for q in peers[p])))
        check((not labels_at) == (p in NO_BODY), "missing name")
        print(hex(p), len(peers[p]), routed[p], "; ".join(labels_at) or "-")
    if negative:
        test = [
            lambda: group(edges[1:]),
            lambda: validate_route(next(iter(other)), peers[0x7A4290], 0x7A4290, names),
            lambda: require_classes({CLASS + "core_method_table"}),
            lambda: same(shapes[0x7A1290], shapes[0x7EF9B0]),
            lambda: same(labels(c, 0x827F30), labels(c, 0x81BA70)),
            lambda: validate_route(
                next(iter(peers[0x8CC190])), peers[0x8CC2F0], 0x8CC2F0, names
            ),
        ]
        for mutation in test:
            try:
                mutation()
            except ValueError:
                continue
            raise ValueError("negative accepted")
        print("Rejected six substitutions")
    return peers, routed, names


def main():
    verify_subjects(__file__, SITES)
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    ap.add_argument("--player96", type=Path, required=True, action="append")
    ap.add_argument("--tsv", type=Path)
    args = ap.parse_args()
    if not __debug__:
        ap.error("run with Python assertions")
    pinned(LINUX)
    c = Ctx(LINUX)
    edges = reference(c)
    rows = ["start\tend\tsites\tfull_parent_sites\tplayer_candidates\tplayer_names"]
    seen = {sha256(LINUX.read_bytes()).digest()}
    for index, path in enumerate(args.player96):
        digest = sha256(path.read_bytes()).digest()
        check(digest not in seen, "duplicate image")
        seen.add(digest)
        peers, routed, names = player(c, edges, path, args.negative)
        if index == 0:
            for p, sites in SITES.items():
                body = ",".join(map(hex, sorted(peers[p]))) or "-"
                obs = ",".join(f"{c.owner(site):#x}/{site:#x}" for site in sites)
                desc = (
                    "; ".join(sorted(set().union(*(names[q] for q in peers[p])))) or "-"
                )
                rows.append(
                    f"{p:#x}\t{c.fde_extent(p)[1]:#x}\t{obs}\t{routed[p]}\t{body}\t{desc}"
                )
    if args.tsv:
        args.tsv.write_text("\n".join(rows) + "\n", encoding="utf-8")
    print("PASS 19 targets, 35 instructions, 16 full bodies, 12 with parent matches")


if __name__ == "__main__":
    main()
