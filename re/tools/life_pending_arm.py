#!/usr/bin/env python3
"""Static Android LifeInfo dispatch, queued-ID search and the two exits.

All addresses are ELF virtual addresses. The vector comparison of hash
control bytes is distinct from a vector comparison of entity IDs.
"""

import argparse
import re
from hashlib import sha256
from pathlib import Path
from android_entity_sites import REF, Static, address, eq, imm
from player_machine import player_elf_machines, rustc_196


def expect(code, pc, *forms):
    for form in forms:
        op, args = code[pc]
        eq((op + " " + args).strip(), form, hex(pc))
        pc += 4
    return pc


def call(m, code, pc, label):
    op, args = code[pc]
    eq(op, "bl", hex(pc))
    name = m.names[imm(args)]
    eq(label in name, True, f"{pc:#x}: {name}")
    return imm(args)


def case(m, code):
    original = m.so == REF
    tag, ix, tab, base, delta = (
        ("x8", "x24", "x9", "x10", "w11") if original else ("x20", "x25", "x8", "x9", "w10")
    )
    [pc] = [p for p, (op, s) in code.items() if op == "csel" and s == f"{tag}, x10, x8, mi"]
    expect(
        code,
        pc - 20,
        "ldr x9, [x0]",
        "mov w8, #0x3e",
        "mov x19, x0",
        "eor x10, x9, #0x8000000000000000",
        "cmp x9, #0",
        f"csel {tag}, x10, x8, mi",
        f"sub {ix}, {tag}, #2",
        f"cmp {ix}, #0x45",
    )
    eq(code[pc + 12][0], "b.hi", "dispatch bound")
    table = address(code, pc + 16, tab)
    anchor = imm(code[pc + 28][1])
    expect(
        code,
        pc + 28,
        f"adr {base}, #{anchor:#x}",
        f"ldrh {delta}, [{tab}, {ix}, lsl #1]",
        f"add {base}, {base}, x{delta[1:]}, lsl #2",
    )
    br = pc + (44 if original else 48)
    expect(code, br, f"br {base}")
    eq(anchor, br + 4, "dispatch origin")

    def slot(tag):
        return anchor + 4 * int.from_bytes(m.rd(table + 2 * (tag - 2), 2), "little")

    entry = slot(27)
    life = call(m, code, entry + 16, "::get_module_wk")
    eq(call(m, code, slot(28) + 8, "::get_module_wk"), life, "other life lookup")
    call(m, code, slot(28) + 0x34, "::set_queued_death")
    if original:
        eq(
            (min(code), table, entry, life),
            (0x3E6DF0, 0x19B94E, 0x3E7B98, 0x4A48E4),
            "Android LifeInfo",
        )
        eq(slot(2), anchor, "TickReply")
        expect(code, anchor, "ldr w22, [x19, #8]", "mov x0, x2", "mov x20, x2")
        eq(call(m, code, anchor + 12, "::get_module_wk"), 0x4A34C4, "TickReply clock")
        expect(code, anchor + 16, "mov x21, x0")
        expect(code, anchor + 0x54, "str w22, [x21, #0x58]")
    else:
        eq(m.names[life].endswith("::GraphwarLifeManager>"), True, "life lookup")
    return entry


def simd(m, code, start):
    expect(code, start, "ldr w20, [x19, #8]", "ldrb w23, [x19, #0xc]", "mov x0, x2", "mov x22, x2")
    site = start + 64
    expect(code, site - 8, "add x0, x21, #0x18", "mov w1, w20")
    f = call(m, code, site, "GraphwarLifeManager>::is_death_queued")
    expect(
        code,
        site + 4,
        "ldr x8, [x21, #0x10]",
        "sub x8, x8, #1",
        "str x8, [x21, #0x10]",
        f"tbnz w0, #0, #{site + 0x7C:#x}",
        "mov x0, x22",
    )
    call(m, code, site + 24, "::GraphwarTickHandler>")
    call(m, code, site + 0x54, "GraphwarLifeManager>::set_alive")
    expect(code, site + 0x7C, "ldr x8, [x21]", "subs x8, x8, #1", "str x8, [x21]")
    sub = m.body("::is_death_queued")
    eq((min(sub), len(sub)), (f, 59), "separate scan")
    eq(
        sha256(m.rd(f, 236)).hexdigest(),
        "3e864d7f8637de7fb57dcc886613150e9a3f251ba1487ca36b2a5e42cf4a2f3d",
        "contains body",
    )
    expect(sub, f + 24, "dup v0.4s, w1")
    expect(sub, f + 0x7C, "ldp q2, q1, [x13]", "ldp q4, q3, [x13, #0x20]", "add x13, x13, #0x40")
    for i, j in enumerate((1, 2, 4, 3)):
        expect(sub, f + 0x88 + 4 * i, f"cmeq v{j}.4s, v{j}.4s, v0.4s")
    expect(sub, f + 0xA4, "umaxv b1, v1.16b", "fmov w16, s1", f"tbz w16, #0, #{f + 0x74:#x}")
    expect(
        sub, f + 0xBC, "ldr w14, [x12], #4", "sub x13, x13, #4", "cmp w14, w1", f"b.ne #{f + 0xB8:#x}"
    )
    return site, f


def inline(code, p, hit, miss, player=False):
    # Rename the player registers bijectively, preserving width and dependencies.
    rename = {0: 8, 1: 2, 20: 20, 21: 0, 23: 22, 17: 1, **{i: i + 1 for i in range(8, 17)}}
    eq(len(set(rename.values())), len(rename), "register map")

    def normalize(match):
        return match[1] + str(rename[int(match[2])])

    result = []
    for a in range(p, p + 268, 4):
        op, args = code[a]
        if player:
            args = re.sub(r"\b([wx])(\d+)\b", normalize, args)
        if op.startswith(("b", "cb")):
            target = imm(args)
            if target not in (hit, miss):
                eq(p <= target < p + 268, True, "local branch")
            dest = {hit: "hit", miss: "miss"}.get(target, target - p)
            args = args.rsplit("#", 1)[0] + str(dest)
        result.append((op, args))
    return result


def original(m, code, entry):
    hit = 0x3E83A0
    miss = 0x3E8664
    expect(code, entry, "ldr w20, [x19, #8]", "ldrb w21, [x19, #0xc]", "mov x0, x2", "mov x22, x2")
    start = expect(
        code,
        entry + 20,
        "cbz x0, #0x3e89cc",
        "ldr x9, [x0, #0x10]",
        "mov x8, #0x7fffffffffffffff",
        "str x0, [sp, #0x70]",
        "cmp x9, x8",
        "b.hs #0x3e8c00",
    )
    expect(code, start, "ldr x10, [x0, #0x48]", "mov x8, x22", "add x11, x9, #1")
    expect(code, start + 12, "str x11, [x0, #0x10]", f"cbz x10, #{miss:#x}")
    expect(code, 0x3E7BF8, "sub x10, x10, #1", "and x13, x14, x13", f"cbz x10, #{miss:#x}")
    expect(code, 0x3E7C34, "ldur x15, [x14, #-8]", "cbz x15, #0x3e7bf4")
    expect(code, 0x3E7C3C, "lsl x15, x15, #2", "ldur x17, [x14, #-0x10]", "sub x16, x15, #4")
    expect(code, 0x3E7C64, "and x14, x14, #3", "neg x1, x14", "mov x14, x17")
    expect(code, 0x3E7C70, "ldr w2, [x14], #4", "cmp w2, w20", f"b.eq #{hit:#x}")
    expect(code, 0x3E7C7C, "adds x1, x1, #1", "b.lo #0x3e7c70", "cmp x16, #0xc")
    expect(code, 0x3E7C88, "add x15, x17, x15", "b.lo #0x3e7bf4")
    pc = 0x3E7C90
    for off in ("", ", #4", ", #8", ", #0xc"):
        pc = expect(code, pc, f"ldr w16, [x14{off}]", "cmp w16, w20", f"b.eq #{hit:#x}")
    expect(code, pc, "add x14, x14, #0x10", "cmp x14, x15", "b.ne #0x3e7c90", "b #0x3e7bf4")
    expect(code, hit, "str x9, [x0, #0x10]", "b #0x3e86d8")
    expect(
        code,
        0x3E86D8,
        "ldr x8, [x0]",
        "subs x8, x8, #1",
        "str x8, [x0]",
        "b.ne #0x3e86f0",
        "add x0, sp, #0x70",
    )
    call(m, code, 0x3E86EC, "::drop_slow")
    expect(code, miss, "str x9, [x0, #0x10]", "mov x0, x8")
    eq(call(m, code, miss + 8, "::get_module_wk"), 0x4A34C4, "tick lookup")
    expect(
        code,
        miss + 12,
        "mov x22, x0",
        "cbz x0, #0x3e8d7c",
        "ldr x8, [x22, #0x10]",
        "stur x22, [x29, #-0x70]",
        "cbnz x8, #0x3e8d8c",
        "ldr x23, [sp, #0x70]",
        "ldr x8, [x23, #0x10]",
        "cbnz x8, #0x3e8d98",
        "ldr w4, [x22, #0x58]",
        "mov x8, #-1",
        "str x8, [x23, #0x10]",
        "add x0, x23, #0x18",
        "eor w3, w21, #1",
        "mov w1, w20",
        "mov w2, w21",
    )
    eq(call(m, code, 0x3E86AC, "GraphwarLifeManager::set_alive"), 0x497BB0, "life update")
    return start, hit, miss


def controls(m, c, entry):
    for pc, bad in (
        (entry, "ldr w20, [x19, #0xc]"),
        (0x3E7C38, "cbz x15, #0x3e8664"),  # Skip other buckets on empty vector.
        (0x3E7C70, "ldr w2, [x14], #8"),
        (0x3E7CA8, "ldr w16, [x14, #4]"),
        (0x3E7CBC, "b.eq #0x3e8664"),
        (0x3E7CC8, "b.eq #0x3e7c90"),
        (0x3E83A4, "b #0x3e8664"),
        (0x3E86A0, "eor w3, w21, #2"),
    ):
        changed = dict(c)
        changed[pc] = tuple(bad.split(" ", 1))
        try:
            original(m, changed, entry)
        except ValueError as exc:
            if not str(exc).startswith(f"{pc:#x}:"):
                raise
        else:
            raise AssertionError(hex(pc))
    print("8 altered instruction controls rejected")


def inspect(path, role, reference=None, negative=False):
    m = Static(path, path == REF)
    eq(rustc_196(path), True, "Rust 1.96")
    eq(m.data == path.read_bytes(), True, "sample changed")
    c = m.body("::handle_server_remote_event")
    entry = case(m, c)
    if role == "original":
        result = original(m, c, entry)
        if negative:
            controls(m, c, entry)
    elif role == "contains":
        result = simd(m, c, entry)
    else:
        result = player(m, c, entry, role, reference)
    print(role, m.digest, hex(entry), *(hex(p) for p in result))

    if role == "original":
        return inline(c, *result)


def player(m, c, entry, role, reference):
    expect(c, entry, "ldr w20, [x19, #8]", "ldrb w22, [x19, #0xc]", "mov x0, x2", "mov x23, x2")
    expect(c, entry + 20, "mov x21, x0", f"cbz x0, #{imm(c[entry + 24][1]):#x}")
    eq(c[entry + 44][0], "b.hs", "borrow check")
    expect(
        c,
        entry + 28,
        "ldr x8, [x21, #0x10]",
        "mov x9, #0x7fffffffffffffff",
        "str x21, [sp]",
        "cmp x8, x9",
    )
    p = entry + 48
    at, branch = (0x84, "b") if role == "any" else (0xB4, "b.eq")
    eq(c[p + at][0], branch, f"{role} hit")
    hit = imm(c[p + at][1])
    miss = imm(c[p + 0x10][1])
    eq(hit != miss, True, "distinct paths")
    eq(
        any(p <= dest < p + (140 if role == "any" else 268) for dest in (hit, miss)),
        False,
        "external exits",
    )
    if role == "any":
        eq(miss, p + 0x8C, "exhausted any")
        expect(c, p, "ldr x9, [x21, #0x48]", "mov x0, x23", "add x10, x8, #1")
        expect(c, p + 12, "str x10, [x21, #0x10]", f"cbz x9, #{miss:#x}")
        expect(
            c, p + 0x68, "ldp x13, x14, [x13, #-0x10]", "lsl x14, x14, #2", f"cbz x14, #{p + 0x88:#x}"
        )
        expect(c, p + 0x74, "ldr w15, [x13], #4", "sub x14, x14, #4", "cmp w15, w20")
        expect(c, p + 0x80, f"b.ne #{p + 0x70:#x}", f"b #{hit:#x}", f"cbnz x9, #{p + 0x2C:#x}")
        expect(c, hit, "str x8, [x21, #0x10]", "ldr x8, [x21]", "subs x8, x8, #1", "str x8, [x21]")
    else:
        got = inline(c, p, hit, miss, True)
        for i, (x, y) in enumerate(zip(got, reference, strict=True)):
            eq(x, y, f"inline search {p + i * 4:#x}")
        expect(c, hit, "str x8, [x21, #0x10]", f"b #{miss + 0x68:#x}")
        expect(c, miss + 0x68, "ldr x8, [x21]", "subs x8, x8, #1", "str x8, [x21]")
    expect(c, miss, "str x8, [x21, #0x10]")
    call(m, c, miss + 4, "::GraphwarTickHandler>")
    expect(
        c,
        miss + 8,
        "mov x23, x0",
        f"cbz x0, #{imm(c[miss + 12][1]):#x}",
        "ldr x8, [x23, #0x10]",
        "stur x23, [x29, #-0x70]",
        f"cbnz x8, #{imm(c[miss + 24][1]):#x}",
        "ldr x8, [x21, #0x10]",
        f"cbnz x8, #{imm(c[miss + 32][1]):#x}",
    )
    expect(
        c,
        miss + 36,
        "ldr w4, [x23, #0x58]",
        "mov x8, #-1",
        "str x8, [x21, #0x10]",
        "add x0, x21, #0x18",
        "eor w3, w22, #1",
        "mov w1, w20",
        "mov w2, w22",
    )
    call(m, c, miss + 64, "GraphwarLifeManager>::set_alive")
    return p, hit, miss


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    roles = ("contains", "loop", "any")
    for role in roles:
        ap.add_argument("--" + role, type=Path, required=True)
    args = ap.parse_args()
    samples = [getattr(args, k) for k in roles]
    eq(set(player_elf_machines(samples).values()), {183}, "arm64 players")
    reference = inspect(REF, "original", negative=args.negative)
    for role, path in zip(roles, samples):
        inspect(path, role, reference)
    print("PASS 67 inline instructions with register and target mapping, distinct contains and any")


if __name__ == "__main__":
    main()
