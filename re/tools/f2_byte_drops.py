#!/usr/bin/env python3
"""Resolve 50 low-tier 24-byte Linux extents by their incoming edges and use.

The historical F2 cohort stays fixed. Inspect 95 known callers, not the
whole instruction stream. LEAs are references, not observed calls. The guest
executes only the leaf and stops before the allocator. --player96 takes a
named, dual-output x86_64 Linux player built with rustc 1.96 and Rust v0.
"""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from
import subprocess

from unicorn import Uc, UC_ARCH_X86, UC_MODE_64
from addr_probe import Ctx
from linux_history_contracts import CS, normalized, relative
from linux_history_names import LINUX, RE, check, pinned
from low_fde_groups import verify_subjects
from low_fde_sites import cohort, instructions
from macos_symbols import Mach, slices
from player_machine import DI, SI, DX, IP, SP, rustc_196

CALLERS = """
5511b0 5640c0 568090 56b5a0 56b980 58b270 5914d0 592140 5b25a0 621fa0 66beb0 681b50
683960 69d840 6a1de0 6a6620 6a74b0 6c6360 6d9e90 74c3d0 74e930 7536f0 753ab0 7f0ed0
7f5620 7fc0f0 80f3c0 8104e0 813fa0 819130 819850 835110 8371a0 839af0 844d50 845760
84d840 84f350 84f410 8522e0 854a50 85c670 85d830 85e990 862990 862eb0 863fe0 864500
866a90 867f10 868e90 86c420 86cc60 870110 8726a0 872d70 872ff0 8732c0 875c60 876610
8780d0 879dd0 880a70 881020 881200 882230 882380 882480 882920 882a20 882b70 883520
8950e0 8ba350 8bb270 8bc820 8bc9a0 8c0a10 8c11b0 8c1a90 8c2a60 8c2fc0 8c3570 8c5910
8c9610 8d4900 8e3f80 9081a0 90bae0 90d5e0 90f840 90f8e0 90fa20 9123d0 91e770
"""
# Already listed as explicit mentions by the earlier low-tier audit.
MENTIONS = {0x54A640, 0x6BB1E0}
STACK, BOX = 0x8C1AB0, 0x66BDA0
FREE, SLOT = 0x528070, 0x9BA5A0
SITES = "9a243d9bcae2ff47becb2bf6cd901d3474b45171d43f4faba46ea374fcf4e471"
TABLES = "5924c091d9ac4c68b52d8149c23988c121d05da3bd2627e3c5420303729548fb"


def word(c, a):
    return c.rel.get(a, unpack_from("<Q", c.read(a, 8))[0])


def ops(c, p):
    a, b = c.fde_extent(p)
    check(a == p, ("not an FDE start", hex(p)))
    seq = tuple(CS.disasm(c.read(p, b - p), p))
    check(seq and seq[-1].address + seq[-1].size == b, "partial decode")
    return seq


def tables(c, pcs):
    return sorted((s, p, c.rel[s + 24]) for s, p in c.rel.items() if p in pcs)


def anchors(c, pcs, tabs):
    check(
        sha256(repr(tabs).encode()).hexdigest() == TABLES,
        "table or first method changed",
    )
    check({p for s, p, m in tabs} == pcs - {STACK}, "stack-only case")
    slots = {s for s, _, _ in tabs}
    check(len(slots) == 68 and len({m for s, p, m in tabs}) == 49, "method counts")
    check(
        Counter(word(c, s + 8) for s in slots) == {24: 61, 32: 3, 40: 2, 88: 1, 16: 1}
        and all(word(c, s + 16) == 8 for s in slots),
        "size/alignment",
    )
    display = {s for s, p, m in tabs if m == 0x91E6D0}
    check(len(display) == 9, "paired tables")
    for s in display:
        check(
            c.rel[s + 32] == c.rel[s]
            and c.rel[s + 56] == 0x91E1D0
            and c.rel[s + 64] == 0x91E6D0
            and c.rel[s + 72] == s,
            "error table back reference",
        )
    return slots - display


def edges(c, pcs, used):
    witness = next(CS.disasm(c.read(0x3C30C1, 6), 0x3C30C1))
    check(
        witness.mnemonic == "call"
        and relative(witness) == 0x9BAC98
        and c.rel[0x9BAC98] == 0x3C2530,
        "GOT control",
    )
    result = []
    sources = [int(a, 16) for a in CALLERS.split()]
    check(len(set(sources)) == len(sources) == 95, "source FDE list")
    for a in sources:
        for ip, n, op, arg in instructions(c, *c.fde_extent(a)):
            if "rip" in arg:
                slot = relative(next(CS.disasm(c.read(ip, n), ip)))
                dest = c.rel.get(slot, slot)
            elif (op.startswith("j") or op == "call") and arg.startswith("0x"):
                slot, dest = None, int(arg, 16)
            else:
                continue
            if dest in pcs:
                result.append((a, ip, op, slot, dest))
    check(sha256(repr(sorted(result)).encode()).hexdigest() == SITES, "incoming edges")
    check(
        {d for *_, d in result} == pcs
        and {s for _, _, _, s, _ in result if s not in (None, STACK)} == used,
        "references",
    )
    check(
        Counter(op for _, _, op, _, _ in result) == {"lea": 184, "call": 1}
        and (0x9081A0, 0x9084BB, "call", None, 0x8E6300) in result
        and (0x8C9610, 0x8C99B5, "lea", STACK, STACK) in result,
        "reference kinds",
    )


def leaf(c, p, box, slot):
    seq = ops(c, p)
    args = ("[rdi + 8]", "[rdi]") if box else ("[rdi]", "[rdi + 8]")
    check(
        [i.mnemonic for i in seq] == ["mov", "test", "je", "mov", "mov", "jmp", "ret"],
        "destructor shape",
    )
    check(
        [i.op_str for i in seq[:5]]
        == [
            "rsi, qword ptr " + args[0],
            "rsi, rsi",
            hex(p + 23),
            "rdi, qword ptr " + args[1],
            "edx, 1",
        ]
        and seq[5].address == p + 17
        and relative(seq[5]) == slot
        and seq[6].address == p + 23,
        "deallocation arguments",
    )
    check(c.fde_extent(p) == (p, p + 24), "leaf FDE")


def exercise(c, pcs):
    check(
        c.rel[SLOT] == FREE
        and c.fde_extent(FREE) == (FREE, FREE + 5)
        and c.read(FREE, 5) == b"\xe9" + pack("<i", 0x8F3620 - FREE - 5),
        "free target",
    )
    u = Uc(UC_ARCH_X86, UC_MODE_64)
    obj, buf, stop, sp = 0x1100000, 0x1100200, 0x1100400, 0x1100800
    pages = {q & ~4095 for p in pcs for q in (p, p + 23)} | {
        x & ~4095 for x in (obj, SLOT, FREE)
    }
    for a in pages:
        u.mem_map(a, 4096)
    u.mem_write(SLOT, pack("<Q", FREE))
    u.mem_write(sp, pack("<Q", stop))
    for p in sorted(pcs):
        box = p == BOX
        leaf(c, p, box, SLOT)
        u.mem_write(p, c.read(p, 24))
        for n in (0, 1, 37):
            # The third word is a different live length for the capacity case.
            data = pack("<QQQ", buf, n, 49) if box else pack("<QQQ", n, buf, n // 2)
            u.mem_write(obj, data)
            for reg, val in [(DI, obj), (SI, 0x55), (DX, 0x66), (SP, sp)]:
                u.reg_write(reg, val)
            end = FREE if n else stop
            u.emu_start(p, end, count=8)
            check(
                u.reg_read(IP) == end
                and u.reg_read(SP) == sp + (0 if n else 8)
                and u.mem_read(obj, len(data)) == data,
                ("return or tail", hex(p), n),
            )
            if n:
                check(
                    [u.reg_read(r) for r in (DI, SI, DX)] == [buf, n, 1],
                    "free pointer, size, alignment",
                )
    print(
        "Linux: 50 extents, 150 leaf paths, 68 table headers, 183 table LEAs, 1 raw LEA, 1 direct call"
    )


def method(c, m):
    seq = ops(c, m)
    # A normalized formatter alone does not distinguish Debug and Display.
    targets = []
    for i in seq:
        if i.mnemonic == "jmp" and (slot := relative(i)) in c.rel:
            targets.append(normalized(ops(c, c.rel[slot])))
        if len(seq) <= 5 and i.mnemonic == "movups" and (ref := relative(i)):
            targets.append(c.read(ref, 16))
    return normalized(seq), tuple(targets)


def rehash(c, pc, drop):
    seq = ops(c, pc)
    raw = bytearray(c.read(pc, 1622))
    check(seq[-1].address + seq[-1].size == pc + len(raw), "reserve extent")
    for i in seq:
        if (dest := relative(i)) is None:
            continue
        pos = i.address - pc + (i.disp_offset or i.imm_offset)
        # movdqa can report a 2-byte displacement. Check the actual encoding.
        check(
            pos + 4 <= i.address - pc + i.size
            and i.address + i.size + unpack_from("<i", raw, pos)[0] == dest,
            "relative target",
        )
        raw[pos : pos + 4] = bytes(4)
    site = next(i for i in seq if i.address == pc + 0x3A5)
    check(
        site.mnemonic == "lea"
        and relative(site) == drop
        and c.read(pc + 0x3AC, 14).hex() == "488944242848c744243020000000",
        "drop callback and stride",
    )
    return bytes(raw)


def player(path, c, tabs, detail):
    check(
        rustc_196(path) and path.read_bytes() != LINUX.read_bytes(),
        "distinct rustc 1.96 player",
    )
    b = Ctx(path)
    funcs = defaultdict(set)
    for line in subprocess.check_output(
        ["nm", "-C", "--defined-only", path], text=True
    ).splitlines():
        fields = line.split(None, 2)
        if len(fields) == 3 and fields[1] in ("T", "t"):
            funcs[int(fields[0], 16)].add(fields[2])
    [dealloc] = [p for p in funcs if "__rustc::__rust_dealloc" in funcs[p]]
    sig = normalized(ops(c, STACK))
    drops = {
        p
        for p, n in b.fde_ranges
        if n == 24
        and b.read(p, 19) == c.read(STACK, 19)
        and b.read(p + 23, 1) == b"\xc3"
    }
    for p in drops:
        seq = ops(b, p)
        check(
            normalized(seq) == sig and b.rel[relative(seq[5])] == dealloc, "player drop"
        )
    index = defaultdict(set)
    for s, p, m in tables(b, drops):
        if word(b, s + 16) == 8:
            index[word(b, s + 8), method(b, m)].update(funcs[m])
    known = Counter()
    records = []
    unusual = {0x590750: "URL debug", 0x621320: "byte writer", BOX: "Box<str> debug"}
    for s, p, m in tabs:
        if p in unusual:
            if detail:
                print(f"{p:#x} via {s:#x}, first {m:#x}: {unusual[p]} (Mac)")
            continue
        key = method(c, m)
        aliases = index[word(c, s + 8), key]
        check(
            aliases and not any("graphwar" in name for name in aliases),
            ("missing nonproject witness", hex(s)),
        )
        extent = len(key[0])
        if extent == 20:
            role = "Display" if m == 0x91E6D0 else "Debug"
            check(all(f"::fmt::{role}>::fmt" in n for n in aliases), "string formatter")
        elif extent == 14:
            [name] = aliases
            check("as core::any::Any>::type_id" in name, "type ID slot")
            role = name[1:].split(" as ")[0].split("::")[-1]
            records.append((p, role))
        else:
            word_hint, role = {
                32: ("os_str", "OS string"),
                65: ("NulError", "NulError"),
                68: ("NulError", "NulError"),
                97: ("::fmt::Write>::write_str", "write_str"),
                99: ("FromUtf8Error", "FromUtf8Error"),
                108: ("::fmt::Write>::write_str", "write_str"),
                113: ("Vec<u8>", "u8 vector"),
                124: ("Payload", "payload"),
            }[extent]
            check(any(word_hint in x for x in aliases), ("first method", hex(m)))
        known[role] += 1
        if detail:
            print(f"{p:#x} via {s:#x}, first {m:#x}: {role}")
    check(
        sum(known.values()) == 65
        and set(records)
        == {(0x881F60, s) for s in ("PathBuf", "String", "OsString")}
        | {(0x8E6230, "String")},
        "type IDs",
    )
    for a, name in [
        (0x91DB10, "<alloc::raw_vec::RawVec<u8>>::grow_one"),
        (0x92EEB0, "<str as core::fmt::Debug>::fmt"),
        (0x92F250, "<str as core::fmt::Display>::fmt"),
    ]:
        check(
            any(
                name in labels and normalized(ops(c, a)) == normalized(ops(b, f))
                for f, labels in funcs.items()
            ),
            name,
        )
    root = "<hashbrown::raw::RawTable<(alloc::string::String, u16)>>"
    [parent] = [
        p
        for p, x in funcs.items()
        if any(n.startswith(root + "::reserve_rehash::<") for n in x)
    ]
    [drop] = [
        p
        for p in drops
        if any(
            root + "::reserve_rehash<" in name
            and "{closure#1} as core::ops::function::FnOnce<(*mut u8,)>>::call_once"
            in name
            for name in funcs[p]
        )
    ]
    check(rehash(c, 0x8C9610, STACK) == rehash(b, parent, drop), "reserve body")
    print("Named Linux", sha256(path.read_bytes()).hexdigest(), sorted(known.items()))
    print(
        "Type IDs",
        sorted((hex(a), name) for a, name in records),
        "reserve",
        hex(parent),
        hex(drop),
    )


def mac(c):
    m = Mach("x86_64", slices()["x86_64"], extra_crates=(b"",))
    names = defaultdict(set)
    for name, pcs in m.names.items():
        for p in pcs:
            names[p].add(name)
    cases = [
        (0x763700, 24, "alloc::string::String", "core::fmt::Write>::write_str"),
        (0x77C718, 88, "url::Url", "core::fmt::Debug>::fmt"),
        (
            0x7800E8,
            32,
            "ring::io::writer::Writer",
            "ring::io::writer::Accumulator>::write_byte",
        ),
        (0x784888, 16, "alloc::boxed::Box<str>", "core::fmt::Debug>::fmt"),
        (0x7B7010, 40, "alloc::string::FromUtf8Error", "core::fmt::Debug>::fmt"),
    ]
    mo = {}
    for slot, n, t, method_name in cases:
        d, size, align, f = unpack_from("<4Q", m.data, slot)
        check(
            (size, align) == (n, 8)
            and "core::ptr::drop_glue::<" + t + ">" in names[d]
            and "<" + t + " as " + method_name in names[f],
            "named Mac table",
        )
        body = tuple(CS.disasm(m.span(d), d))
        # Remove only the Mac frame save, restore and direct tail transfer.
        check(
            [i.mnemonic for i in body[:11]]
            == [
                "push",
                "mov",
                "mov",
                "test",
                "je",
                "mov",
                "mov",
                "pop",
                "jmp",
                "pop",
                "ret",
            ]
            and body[4].operands[0].imm == body[9].address
            and "__rustc::__rust_dealloc" in names[body[8].operands[0].imm],
            "Mac tail",
        )
        check(
            b"".join(i.bytes for i in body[2:7])
            == c.read(BOX if n == 16 else STACK, 17),
            "Mac free inputs",
        )
        mo[n] = tuple(CS.disasm(m.span(f), f))
    fields = b"Url scheme cannot_be_a_base username password host port path query fragment".split()
    for seq, read in [
        (ops(c, 0x58FE00), c.read),
        (mo[88], lambda a, n: m.data[a : a + n]),
    ]:
        observed = [
            key
            for i in seq
            if i.mnemonic == "lea" and relative(i)
            for key in fields
            if read(relative(i), len(key)) == key
        ]
        check(observed == fields, "URL field names in order")
    for seq, r, byte in [(ops(c, 0x625C80), "r14", "bpl"), (mo[32], "r15", "r14b")]:
        check(
            [i.op_str for i in seq if i.mnemonic == "mov" and "byte ptr" in i.op_str]
            == [f"byte ptr [rax + {r}], {byte}"]
            and any(i.mnemonic == "inc" and i.op_str == r for i in seq)
            and any(
                i.mnemonic == "mov" and i.op_str == f"qword ptr [rbx + 0x10], {r}"
                for i in seq
            ),
            "one-byte writer",
        )
    check(
        c.rel[relative(ops(c, 0x625C80)[9])] == 0x91DB10
        and "<alloc::raw_vec::RawVec<u8>>::grow_one"
        in names[mo[32][12].operands[0].imm],
        "growth",
    )
    check(
        c.read(0x66A340, 13) == b"".join(i.bytes for i in mo[16][2:6])
        and c.rel[relative(ops(c, 0x66A340)[4])] == 0x92EEB0
        and "<str as core::fmt::Debug>::fmt" in names[mo[16][7].operands[0].imm],
        "boxed str formatter",
    )
    print(
        "macOS x86_64: five named tables, two layouts, three exceptional first methods"
    )


def negatives(c, pcs, tabs):
    def reject(fn, *args):
        try:
            fn(*args)
        except ValueError:
            return
        raise AssertionError("accepted modified evidence")

    reject(anchors, c, pcs, tabs[1:])
    reject(leaf, c, BOX, False, SLOT)
    reject(leaf, c, STACK, True, SLOT)
    reject(leaf, c, STACK, False, SLOT + 8)
    reject(rehash, c, 0x8C9610, BOX)
    # The same normalized fmt stub can jump to two different functions.
    check(
        normalized(ops(c, 0x91E1D0)) == normalized(ops(c, 0x91E6D0))
        and method(c, 0x91E1D0) != method(c, 0x91E6D0),
        "formatter ambiguity",
    )
    for addr, callback, args in [
        (SLOT, exercise, (c, pcs)),
        (0x9BAC98, edges, (c, pcs, anchors(c, pcs, tabs))),
        (0x9683C8 + 40, anchors, (c, pcs, tabs)),
    ]:
        old = c.rel[addr]
        try:
            c.rel[addr] = old + 8
            reject(callback, *args)
        finally:
            c.rel[addr] = old
    print("rejected 8 changes and distinguished a same-shape formatter pair")


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", required=True, action="store_true")
    cli.add_argument("--negative", action="store_true")
    cli.add_argument("--player96", required=True, action="append", type=Path)
    cli.add_argument("--detail", action="store_true")
    args = cli.parse_args()
    if not __debug__:
        cli.error("keep Python assertions enabled")
    pinned(LINUX)
    c = Ctx(LINUX)
    data = cohort(RE / "fixtures/v3_task_f2_hrest_rest.tsv")
    all24 = {p for p, r in data.items() if int(r["fde_end"], 16) == p + 24}
    pcs = all24 - MENTIONS
    verify_subjects(__file__, pcs)
    check(len(all24) == 52 and len(pcs) == 50, "low cohort")
    tabs = tables(c, pcs)
    edges(c, pcs, anchors(c, pcs, tabs))
    exercise(c, pcs)
    mac(c)
    if args.negative:
        negatives(c, pcs, tabs)
    hashes = [sha256(p.read_bytes()).hexdigest() for p in args.player96]
    check(len(set(hashes)) == len(hashes), "duplicate players")
    for path in args.player96:
        player(path, c, tabs, args.detail)


if __name__ == "__main__":
    main()
