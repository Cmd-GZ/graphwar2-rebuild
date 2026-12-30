#!/usr/bin/env python3
"""Check 37 short low-tier FDEs using vtables, parents, named bodies and guest calls.

Linux extents of 71 and 73 bytes. Exclude the already mentioned 0x89d230.
Only the selected paths are tested. Same-shaped generic types remain candidates.
"""

import argparse
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

from capstone.x86 import X86_OP_IMM
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_LR as LR

import low_fde_sites as low
from addr_probe import Ctx
from f2_fmt import obj, shape
from f2_packet import code, fdes, pads, q, rip
from linux_history_names import LINUX
from macos_machine import MachMachine
from macos_symbols import Mach, slices
from low_fde_groups import verify_subjects
from player_machine import (
    AX,
    CX,
    DI,
    DX,
    IP,
    R8,
    SI,
    SP,
    Machine,
    player_elf_machines,
    rustc_196,
)

# First 25 calls, one direct formatter address and 30 LEAs of Debug tables.
# These are positive witnesses, not an assumption that dispatch is exhaustive.
SITES = """
7578fc 75a840 75cd80 7637ed 765b40 7671b5 7678a5 76850f 7a11fd 7a1955 7a0630
7e3395 7ef8c4 7efc95 7f6c55 7f6ef5 808894 808c75 80e844 80eae5 83b770 83b783
83b7b3 8620a7 9084ac 54c9cb 550940 667f86 6863ad 698234 69829a 6982cd 6e0216
779cca 78caad 78dcfa 79e3da 7a364a 779e98 77f90d 76684d 78df9a 78e1b3 799ce6
7a3a3b 7a3993 7a9fc2 7a9e72 7ba416 7f4356 818526 818706 8859b6 8904d4 89d3e8 8c1646
"""
# Short labels, not recovered Linux symbols. A leading & is one more indirection.
FMT = {
    "duration": [0x550CE0],
    "&nonnull": [0x57AE00, 0x68ED80, 0x68EDD0, 0x68EE20],
    "&u8": [0x667D40, 0x6E02E0, 0x78C930, 0x7D86C0, 0x818760, 0x885A40, 0x89C300],
    "usize": [0x6862C0, 0x779C50, 0x77FD00, 0x7A35D0],
    "&dfa": [0x78C8E0],
    "&nested": [0x78CA80],
    "&arc": [0x78CB20],
    "&reverse": [0x78CB70],
    "&prefilter": [0x78CC50],
    "byte_set": [0x78DD70],
    "u32": [0x7F55D0],
    "gd": [0x890410],
    "string_name": [0x89D280],
}
DROP = {
    "cache": [0x7647A0, 0x768270, 0x7A21C0],
    "class": [0x768080, 0x7A2030, 0x7F0210, 0x7F7150, 0x808FD0, 0x80ED40],
    "filter": [0x83E080],
    "command": [0x8616C0],
    "library": [0x8E66A0],
}
ROLES = {a: k for k, v in (FMT | DROP).items() for a in v}
OPT = "core::option::Option"
PREF = "regex_automata::util::prefilter::Prefilter"
WRAP = "regex_automata::meta::wrappers::"
NN = "core::ptr::non_null::NonNull<tokio::"
TYPES = {
    "duration": "core::time::Duration",
    "&u8": "u8",
    "usize": "usize",
    "u32": "u32",
    "&dfa": WRAP + "DFAEngine",
    "&reverse": WRAP + "ReverseDFAEngine",
    "&nested": f"{OPT}<{PREF}>",
    "&prefilter": PREF,
    "&arc": "alloc::sync::Arc<str>",
    "byte_set": "regex_automata::util::alphabet::ByteSet",
    "gd": "godot_core::obj::gd::Gd<godot_core::gen::classes::object::re_export::Object>",
    "string_name": "godot_core::builtin::strings::string_name::StringName",
    "cache": WRAP + "BoundedBacktrackerCache",
    "class": "alloc::boxed::Box<regex_syntax::ast::ClassSet>",
    "command": "alloc::boxed::Box<clap_builder::parser::matches::arg_matches::SubCommand>",
    "library": "std::backtrace_rs::symbolize::gimli::Library",
}
SOME = "<core::fmt::Formatter>::debug_tuple_field1_finish"
NONE = "<core::fmt::Formatter>::write_str"
DEBUG = " as core::fmt::Debug>::fmt"


def names(role):
    if role == "filter":
        it = "core::iter::adapters::"
        validator = "<clap_builder::parser::validator::Validator>::build_conflict_err::"
        ident = "clap_builder::util::id::Id"
        t = f"{it}filter_map::FilterMap<{it}flatten::FlatMap<core::slice::iter::Iter<{ident}>, alloc::vec::Vec<{ident}>, {validator}{{closure#0}}>, {validator}{{closure#1}}>"
        return {f"core::ptr::drop_in_place::<{t}>"}
    if role in DROP:
        return {f"core::ptr::drop_in_place::<{TYPES[role]}>"}
    ts = (
        [
            NN + x + ">"
            for x in (
                "runtime::io::scheduled_io::ScheduledIo",
                "runtime::task::core::Header",
                "runtime::time::entry::TimerShared",
                "sync::notify::Waiter",
            )
        ]
        if role == "&nonnull"
        else [TYPES[role]]
    )
    return {f"<{role[0] if role.startswith('&') else ''}{OPT}<{t}>{DEBUG}" for t in ts}


def cohort():
    items = low.cohort(
        Path(low.__file__).resolve().parents[1] / "fixtures/v3_task_f2_hrest_rest.tsv"
    )
    selected = {
        a: int(r["fde_end"], 16)
        for a, r in items.items()
        if int(r["fde_size"]) in (71, 73)
    }
    assert selected.pop(0x89D230) == 0x89D277
    verify_subjects(__file__, selected)
    assert selected.keys() == ROLES.keys() and Counter(
        b - a for a, b in selected.items()
    ) == {
        71: 23,
        73: 14,
    }
    return selected


def records(m, fd, pc):
    return {i.address: i for i in code(m, fd, pc)}


def witness(m, inst):
    if inst.mnemonic == "call":
        assert inst.operands[0].type == X86_OP_IMM
        return inst.operands[0].imm, "call"
    assert inst.mnemonic == "lea"
    v = rip(inst)
    if v + 24 not in m.relative_slots:
        return v, "address"
    return m.rq(v + 24), (m.rq(v + 8), m.rq(v + 16), bool(m.rq(v)))


def incoming(m, fd):
    ctx = Ctx(m.binary_file)
    assert (
        m.rq(0x9BAC98) == 0x3C2530
        and rip(records(m, fd, 0x3C2BC0)[0x3C30C1]) == 0x9BAC98
    )
    trace = records(m, fd, 0x54BE40)[0x54C9DA]
    assert m.rd(rip(trace), 25) == b"\x06take? \xc0\x0f: expiration = \xc0"
    slots = {s: t for s, t in m.relative_slots.items() if t in ROLES}
    assert len(slots) == 28 and len(set(slots.values())) == 24
    seen = set()
    out = []
    for p in (int(x, 16) for x in SITES.split()):
        owner = ctx.owner(p)
        i = records(m, fd, owner)[p]
        a, kind = witness(m, i)
        assert a in ROLES
        if isinstance(kind, tuple):
            assert ROLES[a] in FMT
            seen.add(rip(i) + 24)
        else:
            assert (kind == "call") == (ROLES[a] in DROP)
        out.append((owner, p - owner, a, kind))
    assert seen == set(slots) and {e[2] for e in out} == set(ROLES)
    assert len(set(out)) == 56 and sum(e[3] == "call" for e in out) == 25
    return out


def norm(m, fd, a):
    body, rel = shape(m, a, fd[a][1] - a)
    return body, tuple(rel)


def field(m, fd, a):
    ins = code(m, fd, a)
    targets = {i.mnemonic: m.rq(rip(i)) for i in ins if i.mnemonic in ("call", "jmp")}
    assert targets == {"call": m.some, "jmp": m.none}
    labels = [rip(i) for i in ins if i.mnemonic == "lea"]
    [v] = [x for x in labels if x + 24 in m.relative_slots]
    assert sorted(m.rd(x, 4) for x in labels if x != v) == [b"None", b"Some"]
    assert m.rd(v, 24) == q(0, 8, 8)
    return m.rq(v + 24)


def tap(m, a, fun):
    return m.uc.hook_add(UC_HOOK_CODE, fun, begin=a, end=a)


def finish(m, u):
    if getattr(m, "arm", False):
        u.reg_write(m.pc, u.reg_read(LR))
    else:
        top = u.reg_read(SP)
        u.reg_write(SP, top + 8)
        u.reg_write(IP, m.rq(top))


def formatter(m, entries):
    # Supply only the two formatter sinks, verify the borrowed data pointer,
    # propagate both formatter return values. Never dereference fake objects.
    mac = isinstance(m, MachMachine)
    regs = m.args[:5] if mac else [DI, SI, DX, CX, R8]

    def hit(u, address, *_):
        formatter_arg, label, width, arg, vt = (u.reg_read(r) for r in regs)
        assert formatter_arg == fmt and width == 4
        if address == m.some:
            assert m.rd(vt, 24) == q(0, 8, 8)
            assert m.rq(arg) == raw + payload
            child = m.rq(vt + 24)
            if mac:
                assert child in m.image.starts and child in m.image.names[table], (
                    role,
                    hex(child),
                    table,
                )
            else:
                assert child == table
        trail.append(m.rd(label, width))
        u.reg_write(m.result if mac else AX, result)
        finish(m, u)

    tokens = [tap(m, p, hit) for p in (m.some, m.none)]
    count = 0
    fmt = m.alloc(24)
    for addr, role, table in entries:
        tag, absent, payload = {
            "duration": (8, 0xFFFFFFFF if mac else 10**9, 0),
            "&nested": (24, 255 if mac else 3, 0),
            "&prefilter": (24, 2, 0),
            "&nonnull": (0, 0, 0),
            "&arc": (0, 0, 0),
            "&u8": (0, 0, 1),
            "&dfa": (0, 0, 1),
            "&reverse": (0, 0, 1),
            "byte_set": (0, 0, 16),
            "u32": (0, 0, 4),
        }.get(role, (0, 0, 8))
        markers = [(1, True), (absent, False)]
        if role in ("duration", "&nested"):
            other = (
                (10**9 if role == "duration" else 3)
                if mac
                else (0xFFFFFFFF if role == "duration" else 255)
            )
            markers.append((other, True))
        for (word, present), result in product(markers, (0, 1)):
            trail = []
            raw = obj(m, bytes(64))
            m.wr(raw + tag, q(word))
            ptr = obj(m, q(raw)) if role.startswith("&") else raw
            assert m.invoke(addr, ptr, fmt) & 255 == result
            assert trail == [b"Some" if present else b"None"], (hex(addr), role, trail)
            count += 1
    for token in tokens:
        m.uc.hook_del(token)
    return count


def mac_check():
    for arch, raw in slices().items():
        image = Mach(arch, raw, extra_crates=(b"core", b"__rustc"))
        m = MachMachine(image)
        m.some, m.none = image.one(SOME), image.one(NONE)
        entries = []
        for k in FMT:
            for name in sorted(names(k)):
                assert image.names[name], (arch, k, name)
                inner = "<&" + name.split(OPT + "<", 1)[1][: -len(DEBUG) - 1] + DEBUG
                entries.extend((p, k, inner) for p in sorted(image.names[name]))
        tested = formatter(m, entries)
        print(arch, len(entries), "formatter paths", tested)
        assert (len(entries), tested) == ((28, 116) if arch == "x86_64" else (29, 120))
        mac_drops(m)


def mac_drops(m):
    def released(u, *_):
        log.append(tuple(u.reg_read(r) for r in m.args[:3]))
        finish(m, u)

    def child(u, *_):
        log.append(("child", u.reg_read(m.args[0])))
        finish(m, u)

    image = m.image
    tap(m, image.one("__rustc::__rust_dealloc"), released)
    for sub in (
        "regex_syntax::ast::ClassSet",
        "clap_builder::parser::matches::arg_matches::SubCommand",
        "clap_builder::parser::matches::arg_matches::ArgMatches",
    ):
        child_names = image.names[f"core::ptr::drop_glue::<{sub}>"]
        assert child_names
        for a in child_names:
            tap(m, a, child)
    count = 0
    x, y = m.alloc(160), m.alloc(128)
    for k, expected in (("class", 6), ("command", 4), ("filter", 1), ("cache", 6)):
        [name] = names(k)
        addresses = image.names[name.replace("drop_in_place", "drop_glue")]
        assert len(addresses) == expected
        for a in sorted(addresses):
            log = []
            if k in ("class", "command"):
                m.wr(x, bytes(160))
                m.invoke(a, obj(m, q(x)))
                if k == "class":
                    assert log == [("child", x), (x, 160, 8)]
                else:
                    assert log in [
                        [("child", x), (x, 80, 8)],
                        [("child", x + 24), (x, 80, 8)],
                    ], (
                        k,
                        hex(a),
                        log,
                    )
            else:
                data = (
                    q(0, 0, x, 0, 2, 0, y, 0, 3)
                    if k == "filter"
                    else q(2, x, 0, 3, y, 0)
                )
                m.invoke(a, obj(m, data))
                assert log == [(x, 32, 8), (y, 48 if k == "filter" else 24, 8)], (
                    k,
                    hex(a),
                    log,
                )
                if k == "cache":
                    log = []
                    m.invoke(a, obj(m, q((1 << 64) - 1, 0, 0, 3, y, 0)))
                    assert not log
                    count += 1
            count += 1
    print("Mac cleanup paths", count)


def numeric(m, entries, ref):
    # Real std::fmt through a String sink; test the width after the discriminant.
    from f2_fmt import run

    methods = (
        {0x3BDBA0}
        if ref
        else set(m.sites("<alloc::string::String as core::fmt::Write>::write_str"))
    )
    vt = min(
        k - 24
        for k, x in m.relative_slots.items()
        if x in methods and (m.rq(k - 16), m.rq(k - 8)) == (24, 8)
    )
    count = 0
    for a, k, _ in entries:
        if k not in ("duration", "&u8", "usize", "u32"):
            continue
        for active in (0, 1):
            if k == "duration":
                data = q(23, 0 if active else 10**9)
                text = "23s"
            elif k == "&u8":
                data = q(obj(m, q(0x112233445566BB00 + active)))
                text = "187"
            elif k == "u32":
                data = q((0x87654321 << 32) + active, 33)
                text = str(0x87654321)
            else:
                data = q(active, 0x8877665544332211)
                text = str(0x8877665544332211)
            assert run(m, a, data, vt) == (f"Some({text})" if active else "None")
            count += 1
    return count


def drop(m, fd, a, k, reference):
    # Keep the allocation sizes and the transfer of ownership distinct.
    free = m.one("__rustc::__rust_dealloc")
    ops = code(m, fd, a)
    releases = [
        i
        for i in ops
        if i.mnemonic in ("call", "jmp") and i.operands[0].type != X86_OP_IMM
    ]
    assert len(releases) == 2 and all(m.rq(rip(i)) == free for i in releases)
    if reference:
        assert all(rip(i) == 0x9BA5A0 for i in releases)
    if k in ("class", "command"):
        assert pads(m, fd, a) == [(a + 7, a + 15, a + 41, 0), (a + 15, a + 71, 0, 0)]
        calls = [
            i.operands[0].imm
            for i in ops
            if i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM
        ]
        nested, resume = calls
        if reference:
            assert resume == 0x94B340
        else:
            inner = TYPES[k][len("alloc::boxed::Box<") : -1]
            assert nested in m.sites(f"core::ptr::drop_in_place::<{inner}>")

        def before(u, *_):
            top = u.reg_read(SP)
            assert u.reg_read(DI) == ptr and m.rq(top) == a + 15 and ptr in m.blocks
            seen.append("drop")
            u.reg_write(SP, top + 8)
            u.reg_write(AX, 0x113355)
            u.reg_write(IP, a + 41 if fail else a + 15)

        def after(u, *_):
            assert u.reg_read(DI) == 0x113355 and ptr not in m.blocks
            seen.append("resume")
            u.reg_write(IP, m.RET_SENTINEL)

        tokens = [tap(m, nested, before), tap(m, resume, after)]
        for fail in (False, True):
            ptr = m.new(160 if k == "class" else 80, 8)
            seen = []
            n = len(m.frees)
            m.invoke(a, obj(m, q(ptr)))
            assert m.frees[n:] == [ptr] and not m.blocks
            assert seen == (["drop", "resume"] if fail else ["drop"])
        for t in tokens:
            m.uc.hook_del(t)
        return 2
    assert not fd[a][2]
    for left, right in product((0, 3), (0, 5)):
        first, align, second = (
            (1, 1, 16) if k == "library" else (16, 8, 16 if k == "filter" else 8)
        )
        n = len(m.frees)
        x = m.new(left * first, align) if left else align
        y = m.new(right * second, 8) if right else 8
        if k == "filter":
            data = q(0, 0, x, 0, left, 0, y, 0, right)
        else:
            data = q(left, x, 0, right, y, 0)
        m.invoke(a, obj(m, data))
        assert (
            m.frees[n:] == [p for p, s in ((x, left), (y, right)) if s] and not m.blocks
        )
    if k == "cache":
        n = len(m.frees)
        m.invoke(a, obj(m, q(1 << 63, 1, 0, 3, 2, 0)))
        assert len(m.frees) == n
        return 5
    return 4


def config(m, roles, ref):
    # This Debug parent differs between the two builds. Match fields by name,
    # and check the pointer indirection of its two selected method slots.
    from unicorn.x86_const import UC_X86_REG_R9

    typ = "<regex_automata::meta::regex::Config"
    addr = 0x7A38F0 if ref else m.one(typ + DEBUG)
    dest = (
        0x923FF0 if ref else m.one("<core::fmt::Formatter>::debug_struct_fields_finish")
    )
    names = b"match_kind utf8_empty autopre pre which_captures nfa_size_limit onepass_size_limit hybrid_cache_capacity hybrid dfa dfa_size_limit dfa_state_limit onepass backtrack byte_classes line_terminator".split()
    if not ref:
        names.append(b"pool_capacity")
    ptr = m.alloc(256)
    fmt = m.alloc(40)

    def capture(u, *_):
        output, label, width, fields, n, table = [
            u.reg_read(r) for r in (DI, SI, DX, CX, R8, UC_X86_REG_R9)
        ]
        assert output == fmt and width == 6 and m.rd(label, 6) == b"Config"
        assert n == len(names) == m.rq(u.reg_read(SP) + 8)
        for i, name in enumerate(names):
            assert m.rq(fields + 16 * i + 8) == len(name)
            assert m.rd(m.rq(fields + 16 * i), len(name)) == name
            arg = m.rq(table + 16 * i)
            fn = m.rq(m.rq(table + 16 * i + 8) + 24)
            if i == 7:
                assert arg == ptr and roles[fn] == "usize"
                if ref:
                    assert fn == 0x7A35D0
            if i == 15:
                if ref:
                    assert (
                        m.rq(arg) == ptr + 0x70
                        and fn == 0x78C930
                        and roles[fn] == "&u8"
                    )
                else:
                    assert arg == ptr + 0x80
                    assert fn in m.sites(f"<{OPT}<u8>{DEBUG}")
        seen.append(n)
        u.reg_write(AX, result)
        finish(m, u)

    token = tap(m, dest, capture)
    seen = []
    try:
        for result in (0, 1):
            assert m.invoke(addr, ptr, fmt) & 255 == result
        assert seen == [len(names)] * 2
    finally:
        m.uc.hook_del(token)
    print("Config", hex(addr), "fields", len(names), "last", names[-1].decode())


def run(m, fd, entries, ref):
    leaves = [(a, k, field(m, fd, a)) for a, k in entries if k in FMT]
    paths = formatter(m, leaves)
    cases = numeric(m, leaves, ref)
    releases = sum(drop(m, fd, a, k, ref) for a, k in entries if k in DROP)
    print(
        "formatters",
        len(leaves),
        "callbacks",
        paths,
        "numeric",
        cases,
        "drops",
        len(entries) - len(leaves),
        "paths",
        releases,
    )
    if ref:
        assert (paths, cases, releases) == (104, 26, 37)


def key(m, fd, a, k):
    return norm(m, fd, a), norm(m, fd, field(m, fd, a)) if k in FMT else None


def player(path, ref, fd, sites):
    assert rustc_196(path)
    m = Machine(path)
    tf = fdes(path)
    m.some, m.none = m.one(SOME), m.one(NONE)
    for left, right in ((ref.some, m.some), (ref.none, m.none)):
        assert norm(ref, fd, left) == norm(m, tf, right)
    refs = {key(ref, fd, a, k): k for a, k in ROLES.items()}
    assert len(refs) == len(FMT) + len(DROP)
    candidates = {}
    by_role = defaultdict(set)
    # Search the named library by bytes first, without filtering on type/crate.
    outer = {n for n, _ in refs}
    for a, e, _ in tf.values():
        if e - a not in (71, 73):
            continue
        body = norm(m, tf, a)
        if body not in outer:
            continue
        inner = None if (body, None) in refs else norm(m, tf, field(m, tf, a))
        if (body, inner) not in refs:
            continue
        k = refs[body, inner]
        [name] = {symbol for pc, symbol in m.symbols if pc == a}
        if k in FMT:
            child = "<&" + name.split(OPT + "<", 1)[1][: -len(DEBUG) - 1] + DEBUG
            assert field(m, tf, a) in m.sites(child)
        by_role[k].add(name)
        candidates[a] = k
    assert by_role == {k: names(k) for k in FMT | DROP}
    assert len(candidates) == 42
    run(m, tf, candidates.items(), False)
    config(m, candidates, False)
    parents = defaultdict(set)
    sizes = {fd[o][1] - o for o, *_ in sites}
    for a, end, _ in tf.values():
        if end - a in sizes:
            parents[norm(m, tf, a)].add(a)
    hits = set()
    owners = defaultdict(set)
    for parent, off, a, kind in sites:
        role = ROLES[a]
        for addr in parents[norm(ref, fd, parent)]:
            ins = records(m, tf, addr)[addr + off]
            b, other = witness(m, ins)
            if other == kind and candidates.get(b) == role:
                hits.add((parent, off, a))
                owners[a].update(name for pc, name in m.symbols if pc == addr)
    assert len(hits) == 45 and set(ROLES) - owners.keys() == {
        0x550CE0,
        0x7A21C0,
        0x7A35D0,
    }
    print(
        "incoming hits",
        len(hits),
        "of",
        len(sites),
        "members",
        len(owners),
        "unmatched",
        sorted(hex(a) for a in ROLES if a not in owners),
    )
    assert owners[0x890410] == {"<godot_core::builtin::signal::Signal" + DEBUG}
    assert owners[0x89D280] == {"<godot_core::builtin::callable::Callable" + DEBUG}
    for a in FMT["&nonnull"]:
        assert len(owners[a]) == 4 and all(
            name.startswith("core::panicking::assert_failed::") for name in owners[a]
        )
    assert not any("gw2_rebuild::" in n for ns in owners.values() for n in ns)
    print("shapes", len(refs), "names", sum(map(len, by_role.values())))
    return candidates


def negatives(ref, fd):
    # In-memory edits only. Restore guest state before the next independent probe.
    errors = []

    def reject(slot, target, run):
        saved = ref.rd(slot, 8)
        assert saved != q(target)
        ref.wr(slot, q(target))
        try:
            run()
        except AssertionError:
            errors.append(hex(slot))
        else:
            raise AssertionError(f"accepted wrong pointer {slot:#x}")
        finally:
            ref.wr(slot, saved)

    reject(0x9BAC98, 0x528070, lambda: incoming(ref, fd))
    reject(0x9B17E0, 0x89D280, lambda: incoming(ref, fd))
    reject(0x9BA650, ref.none, lambda: field(ref, fd, 0x550CE0))
    reject(0x9BA640, ref.some, lambda: field(ref, fd, 0x550CE0))
    reject(0x97D810, 0x78C930, lambda: config(ref, ROLES, True))
    reject(0x9BA5A0, 0x3C2530, lambda: drop(ref, fd, 0x768080, "class", True))
    assert norm(ref, fd, 0x890410) == norm(ref, fd, 0x89D280)
    for a, b, slot in [(0x890410, 0x89D280, 0x9B1780), (0x78CA80, 0x78CC50, 0x97C178)]:
        orig = key(ref, fd, a, ROLES[a])

        def check_key():
            assert key(ref, fd, a, ROLES[a]) == orig

        reject(slot, field(ref, fd, b), check_key)
        check_key()
    print("rejected", len(errors), "mutations", *errors)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--negative", action="store_true")
    cli.add_argument("--player96", action="append", type=Path, required=True)
    args = cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    assert set(player_elf_machines(args.player96).values()) == {62}
    ref = Machine(LINUX, reference=True)
    ref.some, ref.none = 0x923430, 0x9245A0
    fd = fdes(LINUX)
    assert all(fd[a][1] == b for a, b in cohort().items())
    sites = incoming(ref, fd)
    print(
        "checked",
        len(ROLES),
        "low FDEs",
        len({norm(ref, fd, a) for a in ROLES}),
        "outer shapes",
        len(sites),
        "incoming witnesses from",
        len({s[0] for s in sites}),
        "parents",
    )
    if args.negative:
        negatives(ref, fd)
    run(ref, fd, ROLES.items(), True)
    config(ref, ROLES, True)
    for path in args.player96:
        player(path, ref, fd, sites)
    mac_check()


if __name__ == "__main__":
    main()
