#!/usr/bin/env python3
"""Check sixteen 208-byte Linux 2.0.60 cleanup ranges.

Only selected low FDEs. Execute their deallocations against artificial
layouts, stopping at the nested drop calls. No application startup or I/O.
"""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_CODE

from addr_probe import Ctx
from f2_packet import ARM, X86, fdes, pads, q
from linux_history_contracts import normalized, relative
from linux_history_names import LINUX, OLD, RE, check, pinned
from low_fde_groups import verify_subjects
from low_fde_sites import cohort
from macos_symbols import Mach, slices
from player_machine import AX, DI, DX, IP, SI, SP, Machine, player_image, rustc_196

# Call instructions, not counts observed in a running process.
HEADERS = {
    0x5306F0: (0x531752, 0x533E18),
    0x53B200: (0x53B772, 0x53BF1C),
    0x554F70: (0x5555C2,),
    0x57B620: (0x57C902,),
    0x587A20: (0x58A232,),
    0x590580: (0x590AA2,),
    0x592FE0: (0x5958D2,),
    0x66D590: (0x66D8AC,),
    0x683B20: (0x684AA6,),
    0x685360: (0x685512,),
}
GROUPS = {
    0x767ED0: (0x766D28,),
    0x7A1E80: (0x7A0DFB,),
    0x7F0060: (0x7EF528,),
    0x7F6FA0: (0x7F6728,),
    0x808D50: (0x8085EB,),
    0x80EB90: (0x80E53B,),
}
VEC = "alloc::vec::Vec<http::header::map::ExtraValue<{}>>"
HEADER = VEC.format("http::header::value::HeaderValue")
BYTES = VEC.format("bytes::bytes::Bytes")
GROUP = "alloc::boxed::Box<regex_syntax::ast::Group>"
AST = "regex_syntax::ast::Ast"
FREE = 0x9BA5A0
RESUME = 0x94B340
CLEANUP = 0x9254AB
VEC_LSDA = [(57, 60, 124, 0), (153, 159, 202, 1), (159, 208, 0, 0)]
GROUP_LSDA = [(98, 106, 158, 0), (106, 208, 0, 0)]


def decode(c, pc):
    start, end = c.fde_extent(pc)
    ins = list(X86.disasm(c.read(start, end - start), start))
    check(sum(i.size for i in ins) == end - start, "incomplete extent")
    return {i.address: i for i in ins}


def old_pair():
    pinned(OLD)
    c = Ctx(OLD)
    sym = dict(player_image(OLD)[1])
    parent = 0x22AC50
    a = decode(c, parent)
    drop = relative(a[parent + 0xE2])
    b = decode(c, drop)
    check(
        sym[parent] == "core::ptr::drop_in_place<http::header::map::HeaderMap>"
        and sym[drop] == f"core::ptr::drop_in_place<{HEADER}>",
        "legacy pair",
    )
    for off, label in [
        (0x67, "__rust_dealloc"),
        (0xBC, "__rust_dealloc"),
        (0xCA, "core::panicking::panic_in_cleanup"),
    ]:
        check(sym[c.rel[relative(b[drop + off])]] == label, "legacy target")
    return normalized(a.values()), normalized(b.values())


def named_group(path):
    check(rustc_196(path), "expected a Rust 1.96 player")
    print("Player", sha256(path.read_bytes()).hexdigest())
    c = Ctx(path)
    sym = dict(player_image(path)[1])
    bodies = []
    for pc, s in sym.items():
        if s != f"core::ptr::drop_in_place::<{GROUP}>":
            continue
        ops = decode(c, pc)
        child = relative(ops[pc + 0x65])
        check(sym[child] == f"core::ptr::drop_in_place::<{AST}>", "player AST")
        back = [i for i in decode(c, child).values() if relative(i) == pc]
        check(len(back) == 1 and back[0].mnemonic == "call", "player Group")
        for off in (0x58, 0x6A, 0xA1):
            check(
                sym[c.rel[relative(ops[pc + off])]] == "__rustc::__rust_dealloc",
                "player deallocation",
            )
        bodies.append(normalized(ops.values()))
    check(
        len(bodies) == 6 and all(b == bodies[0] for b in bodies), "player group bodies"
    )
    return bodies[0]


def check_site(body, expected, targets, sites, rows, lsda):
    check(body == expected and len(body) == 208, "normalized body")
    check(targets == sites, "outgoing sites")
    check(rows == lsda, "LSDA")


def refuse(op, reason):
    try:
        op()
    except ValueError as exc:
        if str(exc) == reason:
            return
        raise
    raise AssertionError(("accepted negative", reason))


def linux(c, m, reference, negative):
    outer, header, group = reference
    check(
        c.rel[0x9BAC98] == 0x3C2530
        and relative(decode(c, 0x3C30C1)[0x3C30C1]) == 0x9BAC98,
        "GOT control",
    )
    check(c.rel[FREE] == 0x528070 and c.rel[0x9BA5B8] == CLEANUP, "runtime slots")
    fde = fdes(LINUX)
    cohort_rows = cohort(RE / "fixtures/v3_task_f2_hrest_rest.tsv")
    expected = {a for a, r in cohort_rows.items() if int(r["fde_end"], 16) - a == 208}
    # The seventeenth range was already mentioned in V2. Keep it out of this sample.
    check(expected - {0x67FBF0} == HEADERS.keys() | GROUPS.keys(), "selected low FDEs")
    verify_subjects(__file__, HEADERS.keys() | GROUPS.keys())
    pairs = 0
    for addr, links in (HEADERS | GROUPS).items():
        owners = []
        for site in links:
            caller = decode(c, site)
            first = min(caller)
            owners.append(first)
            check(
                caller[site].mnemonic == "call" and relative(caller[site]) == addr,
                "caller",
            )
            if addr in HEADERS and c.fde_extent(site)[1] - first == 337:
                check(
                    normalized(caller.values()) == outer and site - first == 0xE2,
                    "header owner",
                )
                pairs += 1
        check(
            fde[addr][:2] == (addr, addr + 208)
            and c.fde_extent(addr) == (addr, addr + 208),
            "extent",
        )
        ops = decode(c, addr)
        if addr == 0x554F70:
            check(ops[0x554F9A].size > 2 and 0x554F9C not in ops, "interior")
        direct = {
            p - addr: relative(i) for p, i in ops.items() if relative(i) is not None
        }
        rows = [
            (lo - addr, hi - addr, pc - addr if pc else 0, act)
            for lo, hi, pc, act in pads(m, fde, addr)
        ]
        body = normalized(ops.values())
        if addr in HEADERS:
            sites = {0x67: FREE, 0xBC: FREE, 0xC5: RESUME, 0xCA: 0x9BA5B8}
            check_site(body, header, direct, sites, rows, VEC_LSDA)
        else:
            sites = {0x58: FREE, 0x65: owners[0], 0x6A: FREE, 0xA1: FREE, 0xCB: RESUME}
            check_site(body, group, direct, sites, rows, GROUP_LSDA)
        if negative:
            expected, lsda = (
                (header, VEC_LSDA) if addr in HEADERS else (group, GROUP_LSDA)
            )
            wrong = group if addr in HEADERS else header
            refuse(
                lambda: check_site(body, wrong, direct, sites, rows, lsda),
                "normalized body",
            )
            shifted = direct | (
                {0x67: 0x9BA5B8} if addr in HEADERS else {0x65: owners[0] + 1}
            )
            refuse(
                lambda: check_site(body, expected, shifted, sites, rows, lsda),
                "outgoing sites",
            )
            refuse(
                lambda: check_site(body, expected, direct, sites, rows[1:], lsda),
                "LSDA",
            )
        print(
            hex(addr),
            "header" if addr in HEADERS else "group",
            "callers",
            *[f"{p:#x}@{s:#x}" for p, s in zip(owners, links, strict=True)],
        )
    check(pairs == 8, "matched legacy headers")


def exercise(m):
    trace = []
    free = m.hooks[0x528070]
    token = 0x4A1B2C

    def trap(pc, func):
        m.uc.hook_add(UC_HOOK_CODE, func, begin=pc, end=pc)

    def discard(u):
        trace.append(("free", u.reg_read(DI)))
        return free(u)

    def resume(u, *_):
        check(u.reg_read(DI) == token, "resume token")
        trace.append("resume")
        u.reg_write(IP, m.RET_SENTINEL)

    def aborted(u, *_):
        check(m.rq(u.reg_read(SP)) == pc + 208, "panic return")
        trace.append("abort")
        u.reg_write(IP, m.RET_SENTINEL)

    def divert(u, where, landing):
        sp = u.reg_read(SP)
        check(m.rq(sp) == pc + where, "exception site")
        u.reg_write(AX, token)
        u.reg_write(SP, sp + 8)
        u.reg_write(IP, pc + landing)

    def item(u, *_):
        idx = len(trace)
        check(
            (u.reg_read(DI), u.reg_read(SI), u.reg_read(DX))
            == (ptr + 72 * idx + 56, 10 + idx, 20 + idx),
            "value address and arguments",
        )
        trace.append(idx)
        if idx == fail:
            divert(u, 0x3C, 0x7C)
        elif second and idx == fail + 1:
            divert(u, 0x9F, 0xCA)

    def ast(u, dest, *_):
        check(
            u.reg_read(DI) == inner
            and dest == reader
            and m.rq(u.reg_read(SP)) == pc + 0x6A,
            "child arguments",
        )
        trace.append("ast")
        if fail:
            divert(u, 0x6A, 0x9E)
        else:
            u.reg_write(SP, u.reg_read(SP) + 8)
            u.reg_write(IP, pc + 0x6A)

    m.hooks[0x528070] = discard
    trap(RESUME, resume)
    trap(CLEANUP, aborted)
    stub = m.alloc(8)
    m.wr(stub, b"\xc3")
    trap(stub, item)
    table = m.alloc(32)
    m.wr(table, q(0, 0, 0, stub))
    holder = m.alloc(24)
    for pc in HEADERS:
        for cap, length, fail, second in [
            (0, 0, -1, False),
            (4, 0, -1, False),
            (4, 3, -1, False),
            (4, 3, 0, False),
            (4, 3, 1, False),
            (4, 3, 2, False),
            (4, 3, 0, True),
        ]:
            trace.clear()
            ptr = m.new(cap * 72, 8) if cap else 8
            m.wr(holder, q(cap, ptr, length))
            for k in range(length):
                m.wr(ptr + 72 * k + 32, q(table, 10 + k, 20 + k))
            m.invoke(pc, holder)
            if second:
                check(
                    trace == [0, 1, "abort"] and m.blocks == {ptr: (288, 8)},
                    "cleanup failure",
                )
                m.discard(ptr, 288, 8)
            else:
                expected = (
                    list(range(length))
                    + [("free", ptr)] * bool(cap)
                    + ["resume"] * (fail != -1)
                )
                check(trace == expected and not m.blocks, "vector cleanup")
    high = 1 << 63
    for pc in GROUPS:
        reader = relative(next(X86.disasm(m.rd(pc + 0x65, 5), pc + 0x65)))
        trap(reader, ast)
        for tag, amount, align in [
            (0, 0, 1),
            (7, 7, 1),
            (high, 0, 8),
            (high + 2, 0, 8),
            (high + 2, 2 * 56, 8),
        ]:
            for fail in (False, True):
                trace.clear()
                ptr = m.new(144, 8)
                inner = m.new(16, 8)
                data = m.new(amount, align) if amount else 8
                m.wr(holder, q(ptr))
                m.wr(ptr, q(tag, data if tag < high else amount // 56, data))
                m.wr(ptr + 88, q(inner))
                expected = (
                    [("free", data)] * bool(amount)
                    + ["ast", ("free", inner), ("free", ptr)]
                    + ["resume"] * fail
                )
                m.invoke(pc, holder)
                check(trace == expected and not m.blocks, "group cleanup")
    print("Linux 70 vector paths and 60 boxed group paths")


def mac_stride(ops, arm):
    mnem = "add" if arm else "lea"
    values = [
        i.operands[2].imm if arm else i.operands[1].mem.disp
        for i in ops
        if i.mnemonic == mnem
        and (
            (arm and i.op_str.startswith(("x22, x0, #", "x24, x22, #")))
            or (not arm and i.op_str.startswith(("r12, [rdi +", "r15, [r12 +")))
        )
    ]
    check(len(values) == 2 and values[0] == values[1], "item advance")
    return values[0]


def mac(arch, data, negative):
    image = Mach(
        arch, data, extra_crates=(b"ExtraValue", b"regex_syntax", b"__rust_dealloc")
    )
    arm = arch == "arm64"
    decoder = ARM if arm else X86
    free = image.one("__rustc::__rust_dealloc")

    def drops(s):
        return image.names[f"core::ptr::drop_glue::<{s}>"]

    def edges(pc):
        block = image.span(pc)
        if not arm and pc in drops(AST):
            # The final 96 bytes include two jump tables, not instructions.
            refs = [
                relative(i)
                for i in X86.disasm(block[:960], pc)
                if i.mnemonic == "lea" and relative(i)
            ]
            check(refs == [pc + 0x3EC, pc + 0x3C0] and len(block) == 1056, "AST tables")
            block = block[:960]
        ops = list(decoder.disasm(block, pc))
        check(sum(i.size for i in ops) == len(block), "incomplete Mach-O span")
        leaving = [
            i.operands[0].imm
            for i in ops
            if i.mnemonic in ("b", "bl", "call", "jmp")
            and i.op_str.startswith(("0x", "#0x"))
            and not pc <= i.operands[0].imm < pc + len(block)
        ]
        return ops, leaving

    for name, count, width in [(HEADER, 15, 72), (BYTES, 3, 64)]:
        check(len(drops(name)) == count, "mac vector count")
        for pc in sorted(drops(name)):
            ops, out = edges(pc)
            check(
                len(image.span(pc))
                == ((220 if name == HEADER else 212) if arm else 208),
                "mac span",
            )
            check(len(out) == 4 and out[:2] == [free, free], "mac vector deallocation")
            check(mac_stride(ops, arm) == width, "mac item size")
            if negative and name == BYTES:
                refuse(
                    lambda: check(mac_stride(ops, arm) == 72, "wrong stride"),
                    "wrong stride",
                )
    check(len(drops(GROUP)) == len(drops(AST)) == 6, "mac group count")
    children = set()
    for pc in sorted(drops(GROUP)):
        _, out = edges(pc)
        child = out[1]
        check(
            len(image.span(pc)) == (192 if arm else 208)
            and len(out) == 7
            and out[:6] == [free, child, free, free, free, free],
            "mac group deallocation",
        )
        check(
            child in drops(AST) and edges(child)[1].count(pc) == 1, "mac group observer"
        )
        children.add(child)
    check(children == drops(AST), "mac AST set")
    print(arch, "HeaderValue 15 x 72, Bytes 3 x 64, 6 distinct group/AST pairs")


def main():
    cli = ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--player96", required=True, type=Path)
    cli.add_argument("--negative", action="store_true")
    args = cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    pinned(LINUX)
    reference = (*old_pair(), named_group(args.player96))
    m = Machine(LINUX, reference=True)
    linux(Ctx(LINUX), m, reference, args.negative)
    exercise(m)
    for arch, data in slices().items():
        mac(arch, data, args.negative)
    if args.negative:
        print(
            "Rejected 48 Linux shape, target and LSDA substitutions plus 6 Mac stride mismatches."
        )


if __name__ == "__main__":
    main()
