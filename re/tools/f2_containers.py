#!/usr/bin/env python3
"""Validate cleanups of 41 off-denominator Linux ranges with two named Mac witnesses.

Only synthetic containers are passed. Record allocation layouts instead of
calling any guest allocator. The error path uses the guest LSDA without
unwinding this process. Matching code does not prove concrete type identity.
"""

import argparse
from collections import Counter, defaultdict
import re
from itertools import product
from pathlib import Path
from hashlib import sha256
from struct import unpack_from
from types import SimpleNamespace

from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_LR

from addr_probe import Ctx, ghidra_starts
import low_fde_sites as low
from f2_packet import fdes, pads, q
from f2_tls import norm
from linux_history_names import LINUX, OLD, pinned, command, check
from linux_history_contracts import CS
from macos_machine import MachMachine
from macos_symbols import Mach, slices
from low_fde_groups import verify_subjects
from player_machine import AX, DI, DX, IP, SI, SP, Machine, rustc_196

BODY = 0x58A4B0
OPTION = 0x763210
IN_PLACE = 0x864520
SLICE = 0x8E5C20
FREE = 0x528070
SLOT = 0x9BA5A0
RESUME = 0x94B340
STRING = "alloc::string::String"
STYLE = "clap_builder::builder::styled_str::StyledStr"
COMMAND = "clap_builder::builder::command::Command"
# Representative, item stride, offset of inner capacity, unit, alignment, outer allocation stride.
SHAPES = {
    0x58A2B0: (88, 0, 1, 1, 88),
    0x5AD740: (24, 0, 1, 1, 24),
    0x5AD950: (32, 0, 1, 1, 32),
    OPTION: (32, 0, 1, 1, 32),
    0x7AAC90: (32, 0, 8, 4, 32),
    IN_PLACE: (24, 0, 1, 1, 32),
    0x86ECE0: (40, 0, 1, 1, 40),
    0x87CE70: (40, 8, 1, 1, 40),
    0x87D020: (32, 8, 1, 1, 32),
    SLICE: (24, 0, 1, 1, 24),
}


def vec(t):
    return f"alloc::vec::Vec<{t}>"


NAMED = {
    0x58A2B0: vec("url::Url"),
    BODY: "reqwest::async_impl::body::Body",
    0x5AD740: vec(STRING),
    0x5AD950: vec("regex_syntax::hir::literal::Literal"),
    OPTION: "regex_syntax::hir::literal::Seq",
    0x7AAC90: vec("regex_automata::nfa::thompson::map::Utf8BoundedEntry"),
    IN_PLACE: f"alloc::vec::in_place_drop::InPlaceDstDataSrcBufDrop<(f64, {STRING}), {STRING}>",
    0x86ECE0: vec(f"(usize, {STYLE}, &{COMMAND})"),
    0x87CE70: vec(f"((usize, {STRING}), &clap_builder::builder::arg::Arg)"),
    0x87D020: vec(f"(f64, {STRING})"),
    SLICE: f"alloc::boxed::Box<[{STRING}]>",
}
SAME = {
    0x5AD740: "graphwarrust::graphwar_replay_reader::GraphwarReplayReader",
    0x5AD950: vec("graphwarrust::function_history_recorder::FunctionData"),
}


def run(m, pc, kind, mac=False, cleanup=False):
    arm = mac and m.arm
    free = (m.image.one if mac else m.one)("__rustc::__rust_dealloc")
    arg = m.args if mac else (DI, SI, DX)
    hooks = []
    log = []

    def tap(addr, func):
        hooks.append(m.uc.hook_add(UC_HOOK_CODE, func, begin=addr, end=addr))

    def discard(u, *_):
        log.append(("free", *(u.reg_read(r) for r in arg[:3])))
        if arm:
            u.reg_write(m.pc, u.reg_read(UC_ARM64_REG_LR))
        elif mac:
            u.reg_write(IP, m.rq(u.reg_read(SP)))
            u.reg_write(SP, u.reg_read(SP) + 8)
        return 0

    if mac:
        tap(free, discard)
    else:
        normal = m.hooks[free]
        m.hooks[free] = discard

    def put(data):
        at = m.alloc(len(data))
        m.wr(at, data)
        return at

    def case(args, expected):
        nonlocal count
        log.clear()
        m.invoke(pc, *args)
        check(log == expected, ("layout", hex(pc), log, expected))
        count += 1

    count = 0
    try:
        if kind != BODY:
            step, at, unit, align, size = SHAPES[kind]
            if kind == OPTION:
                sentinel = (1 << 64) - 1 if mac else 1 << 63
                case((put(q(sentinel, 0, 3)),), [])
            for n in range(4):
                caps = (n,) if kind == SLICE else (n, n + 2)
                for cap, inner in product(caps, product((0, 5), repeat=n)):
                    data = put(bytes([0x58]) * max(cap * size, 8))
                    expected = []
                    for index, k in enumerate(inner):
                        item = m.alloc(max(k * unit, 8))
                        m.wr(data + index * step + at, q(k, item, min(k, 2)))
                        if k:
                            expected.append(("free", item, k * unit, align))
                    if cap:
                        expected.append(("free", data, cap * size, 8))
                    if kind == SLICE:
                        args = (data, n)
                    elif kind == IN_PLACE:
                        args = (put(q(data, n, cap)),)
                    else:
                        args = (put(q(cap, data, n)),)
                    case(args, expected)
            return count

        ret = b"\xc0\x03\x5f\xd6" if arm else b"\xc3"
        obj = m.alloc(32)
        payload = m.alloc(32)
        drop, tail = put(ret), put(ret)

        def call(u, *_):
            log.append(("drop", u.reg_read(arg[0])))
            if fail:
                sp = u.reg_read(SP)
                check(m.rq(sp) == pc + 60, "return from drop")
                u.reg_write(SP, sp + 8)
                u.reg_write(AX, 1234)
                u.reg_write(IP, pc + 93)

        def dispatch(u, *_):
            log.append(("tail", *(u.reg_read(r) for r in arg[:3])))

        def resume(u, *_):
            log.append(("resume", u.reg_read(DI)))
            u.reg_write(IP, m.RET_SENTINEL)

        tap(drop, call)
        tap(tail, dispatch)
        if cleanup:
            tap(RESUME, resume)
        m.wr(obj, q(put(q(0, 0, 0, tail)), payload, 7, 3))
        case((obj,), [("tail", obj + 24, payload, 7)])
        for size, align in [(0, 8), (12, 4), (32, 16)]:
            cases = ((0, False), (drop, False))
            if cleanup:
                cases += ((drop, True),)
            for ptr, fail in cases:
                m.wr(obj, q(0, payload, put(q(ptr, size, align)), 0))
                expected = [("drop", payload)] if ptr else []
                if size:
                    expected.append(("free", payload, size, align))
                if fail:
                    expected.append(("resume", 1234))
                case((obj,), expected)
        return count
    finally:
        if not mac:
            m.hooks[free] = normal
        for h in hooks:
            m.uc.hook_del(h)


def mac_check(arch, data):
    img = Mach(arch, data, extra_crates=(b"_R",))
    m = MachMachine(img, lse=True)
    rows = {}
    total = 0
    for key, name in (*NAMED.items(), *SAME.items()):
        symbol = f"core::ptr::drop_glue::<{name}>"
        sites = sorted(img.names.get(symbol, ()))
        check(sites, symbol)
        pc = sites[0]
        rows[symbol] = pc
        count = run(m, pc, key, mac=True)
        total += count
        print(arch, hex(key), hex(pc), count, name)
    check(
        total == 353 and len(set(rows.values())) == len(rows) == 13,
        "distinct Mac witnesses",
    )


def sites(ctx, keys):
    """Find rel32 references. Decode from each potential caller's ELF boundary."""
    slots = {s: t for s, t in ctx.rel.items() if t in keys}
    candidates = keys | slots.keys()
    tx = ctx.elf.sec(".text")
    lo = tx["addr"]
    buf = ctx.read(lo, tx["size"])
    check(max(candidates | {lo + len(buf)}) < 1 << 24, "rel32 fast filter")
    owners = set()
    rows = []
    # These images fit in 16 MiB. Reject other high bytes before decoding.
    for m in re.finditer(b"[\xff\0]", buf):
        if m.start() < 3:
            continue
        k = m.start() - 3
        if lo + k + 4 + unpack_from("<i", buf, k)[0] not in candidates:
            continue
        pc = ctx.owner(lo + k)
        if pc:
            owners.add(pc)
    for pc in sorted(owners):
        end = ctx.fde_extent(pc)[1]
        code = ctx.read(pc, end - pc)
        count = 0
        for i in CS.disasm(code, pc):
            count += i.size
            if (i.mnemonic.startswith("j") or i.mnemonic == "call") and i.operands[
                0
            ].type == X86_OP_IMM:
                target, slot = i.operands[0].imm, 0
            elif any(
                o.type == X86_OP_MEM and o.mem.base == X86_REG_RIP for o in i.operands
            ):
                slot = i.address + i.size + i.disp
                target = ctx.rel.get(slot, slot)
            else:
                continue
            if target in keys:
                rows.append((pc, i.address, i.mnemonic, slot, target))
        check(count == end - pc, "partial decode")
    return rows, slots


def origin(rows, slots, ranges):
    check(
        (0x3C30C1, "call", 0x9BAC98, 0x3C2530) in [x[1:] for x in rows],
        "missing GOT control",
    )
    edges = [x for x in rows if x[-1] in ranges]
    check(
        {x[-1] for x in edges} == ranges.keys()
        and all(x[0] >= 0x528000 for x in edges),
        "scope",
    )
    check(Counter(x[2] for x in edges) == {"call": 63, "lea": 2}, "direct references")
    check(
        {x[3]: x[4] for x in edges if x[3]}
        == {0x97D958: 0x7A1DF0, 0x980178: 0x7C1560}
        == {k: v for k, v in slots.items() if v in ranges},
        "address-taken pair",
    )
    check(
        sha256(
            b"".join(q(p, a, op == "lea", s, k) for p, a, op, s, k in edges)
        ).hexdigest()
        == "75492df97cae637e738cb2c9c7788fb950f6e0d4382b19469314a8d97c8474ba",
        "moved call",
    )
    return edges


def shape(ctx, pc):
    start, end = ctx.fde_extent(pc)
    check(pc == start, "not an entry")
    data, masks = norm(SimpleNamespace(rd=ctx.read), pc, end - start)
    return data, tuple(masks)


def calls(ctx, pc, end, free):
    items = []
    for i in CS.disasm(ctx.read(pc, end - pc), pc):
        if any(o.type == X86_OP_MEM and o.mem.base == X86_REG_RIP for o in i.operands):
            slot = i.address + i.size + i.disp
            check(ctx.rel.get(slot) == free, "wrong free")
            items.append(slot)
    check(len(items) == 2 and items[0] == items[1], "free slots")
    return items[0]


def linux(check_negative):
    pinned(LINUX)
    ctx = Ctx(LINUX)
    fd = fdes(LINUX)
    m = Machine(LINUX, reference=True)
    low_rows = low.cohort(
        Path(low.__file__).resolve().parents[1] / "fixtures/v3_task_f2_hrest_rest.tsv"
    )
    # One historical stub and two prose mentions are separate subjects.
    ranges = {
        p: int(r["fde_end"], 16)
        for p, r in low_rows.items()
        if int(r["fde_size"]) in (126, 130) and p not in (0x566E70, 0x83EE40, 0x83F2C0)
    }
    check(Counter(n - p for p, n in ranges.items()) == {126: 19, 130: 22}, "F2 scope")
    check(not set(ranges).intersection(ghidra_starts()), "already a primary start")
    templates = {shape(ctx, k): k for k in NAMED}
    check(len(templates) == 11, "non-unique normalized shapes")
    rows, slots = sites(ctx, set(ranges) | {0x3C2530})
    edges = origin(rows, slots, ranges)
    kinds = {}
    counter = 0
    for pc, end in sorted(ranges.items()):
        check(
            ctx.fde_extent(pc) == ctx.fde_extent(end - 1) == (pc, end)
            and fd[pc][1] == end,
            "reference extent",
        )
        k = templates[shape(ctx, pc)]
        check(calls(ctx, pc, end, FREE) == SLOT, "deallocator address")
        if k == BODY:
            check(
                pads(m, fd, pc)
                == [
                    (pc, pc + 55, 0, 0),
                    (pc + 55, pc + 60, pc + 93, 0),
                    (pc + 60, end, 0, 0),
                ],
                "landing pad",
            )
            tail = list(CS.disasm(ctx.read(pc, end - pc), pc))[-1]
            check(tail.mnemonic == "call" and tail.operands[0].imm == RESUME, "resume")
        else:
            check(not fd[pc][2], "unexpected cleanup")
        t = run(m, pc, k, cleanup=True)
        counter += t
        kinds[pc] = k
        incoming = [f"{i:#x}/{op}" for _, i, op, _, target in edges if target == pc]
        print(f"{pc:#x}..{end:#x} shape {k:#x} cases {t}", *incoming)
    check(counter == 1177, "case count")
    print(
        "Linux originals",
        len(ranges),
        Counter(hex(k) for k in kinds.values()),
        "cases",
        counter,
    )
    if check_negative:
        negative(ctx, m, rows, slots, ranges)
    return ctx, templates, kinds, edges


def historic(templates):
    pinned(OLD)
    source = Ctx(OLD)
    name = f"core::ptr::drop_in_place<{NAMED[BODY]}>"
    symbols = command("nm", "-C", "--defined-only", OLD).splitlines()
    pcs = [int(row.split()[0], 16) for row in symbols if row.endswith(" " + name)]
    hits = [
        p
        for p in pcs
        if source.fde_extent(p) == (p, p + 126)
        and templates.get(shape(source, p)) == BODY
    ]
    check(
        sorted(hits) == [0x2358F0, 0x23A7B0, 0x2846F0, 0x295F60, 0x29BD20],
        "historical Body",
    )
    print("2024 Linux named Body shapes", len(hits))


def player(path, ref, templates, kinds, edges):
    check(rustc_196(path), "requires 1.96")
    ctx = Ctx(path)
    machine = Machine(path)
    names = defaultdict(set)
    ids = {}
    free = machine.one("__rustc::__rust_dealloc")
    for p, n in machine.symbols:
        names[p].add(n)
        if p not in ids and ctx.fde_extent(p) in ((p, p + 126), (p, p + 130)):
            k = templates.get(shape(ctx, p))
            if k:
                calls(ctx, p, ctx.fde_extent(p)[1], free)
                ids[p] = k
    check(set(ids.values()) == set(SHAPES), "player shape scope")
    for k, n in (*NAMED.items(), *SAME.items()):
        if k == BODY:
            continue
        name = f"core::ptr::drop_in_place::<{n.replace('graphwarrust::', 'gw2_rebuild::')}>"
        check(any(kk == k and name in names[p] for p, kk in ids.items()), name)
    print("Linux player shapes", len(ids), "distinct", len(set(ids.values())))
    by_caller = defaultdict(list)
    for pc, at, op, _, target in sites(ctx, set(ids))[0]:
        if names[pc]:
            by_caller[(shape(ctx, pc), at - pc, op, ids[target])].append((pc, target))
    links = []
    for pc, at, op, _, target in edges:
        candidates = by_caller.get((shape(ref, pc), at - pc, op, kinds[target]), [])
        for x, y in candidates:
            print(
                "match",
                hex(target),
                hex(pc),
                hex(at - pc),
                hex(x),
                hex(y),
                "|".join(sorted(names[x])),
                "->",
                "|".join(sorted(names[y])),
            )
            check(
                all("gw2_rebuild::" not in n for n in names[x] | names[y]),
                "unexpected project context",
            )
            links.append((target, at, x, y))
    matched = {p for p, *_ in links}
    print(
        "player matched targets / original sites / pairs",
        len(matched),
        len({at for _, at, *_ in links}),
        len(links),
    )
    missing = sorted(kinds.keys() - matched)
    print("no caller pair", *[hex(x) for x in missing])
    check(
        len(matched) == 25
        and len({at for _, at, *_ in links}) == 41
        and len(links) == 64,
        "caller matrix for this build",
    )


def reject(op, why):
    try:
        op()
    except ValueError as err:
        check(why in str(err), str(err))
        return
    raise ValueError("accepted bad control: " + why)


def negative(ctx, m, rows, slots, ranges):
    reject(lambda: origin([r for r in rows if r[1] != 0x3C30C1], slots, ranges), "GOT")
    bad = {**slots, 0x97D958: 0x7C1560}
    reject(lambda: origin(rows, bad, ranges), "address-taken")
    # Exchange two calls to different copies of the identical 24 B stride.
    changed = [
        (*r[:-1], {0x5AD740: 0x5E04C0, 0x5E04C0: 0x5AD740}.get(r[-1], r[-1]))
        for r in rows
    ]
    reject(lambda: origin(changed, slots, ranges), "moved call")
    fake = SimpleNamespace(read=ctx.read, rel={**ctx.rel, SLOT: FREE + 16})
    reject(lambda: calls(fake, BODY, ranges[BODY], FREE), "wrong free")
    reject(lambda: shape(ctx, 0x5E072A), "not an entry")
    for key, role in [
        (0x5AD740, 0x5AD950),
        (0x7AAC90, 0x5AD950),
        (0x87D020, 0x5AD950),
        (0x86ECE0, 0x87CE70),
        (0x58A2B0, 0x5AD740),
    ]:
        reject(lambda: run(m, key, role), "layout")
    print("Rejected 10 controls")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player96", type=Path, action="append", required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires Python assertions")
    ref, templates, kinds, edges = linux(args.negative)
    verify_subjects(__file__, kinds)
    historic(templates)
    for arch, b in slices().items():
        mac_check(arch, b)
    seen = set()
    for path in args.player96:
        digest = sha256(path.read_bytes()).hexdigest()
        check(digest not in seen, "duplicate player")
        seen.add(digest)
        player(path, ref, templates, kinds, edges)
        check(digest == sha256(path.read_bytes()).hexdigest(), "player changed")
    print(
        "PASS 41 low-tier Linux entries, 2 Mac slices, Linux 2024 and",
        len(seen),
        "players",
    )


if __name__ == "__main__":
    main()
