#!/usr/bin/env python3
"""Check the four row refresh paths in the original Android arm64 process.

Read only symbols, code and relocated panic locations. Follow selected branch
edges with valid row handles. No calls are run and no engine is required.
"""

import argparse
from struct import unpack

from android_entity_sites import MISSING, REF, SHARED, Static, address, eq, imm

OWNER = "::graphwar_setup_control::GraphwarSetupControl"
PROCESS = OWNER + " as godot_core::gen::classes::control::re_export::IControl>::process"
TRIO = ("update_soldiers", "update_name", "update_rank")
CALLS = {
    (1, False): (0x4D0A68, 0x4D0B00, 0x4D0B7C),
    (1, True): (0x4D0D70, 0x4D0DAC, 0x4D078C),
    (2, False): (0x4D0AAC, 0x4D0B3C, 0x4D0BB0),
    (2, True): (0x4D0F84, 0x4D0FC0, 0x4D1000),
}


def seq(code, p, *ops):
    for op in ops:
        eq(" ".join(code[p]).strip(), op, hex(p))
        p += 4


def failure(m, c, edge, op, source, line, col):
    eq(c[edge][0], op, hex(edge))
    p = imm(c[edge][1])
    addr = address(c, p, "x0")
    eq(c[p + 8][0], "bl", "panic call")
    eq(m.names[imm(c[p + 8][1])], SHARED if op == "b.hs" else MISSING, "panic")
    _, n, row, column = unpack("<QQII", m.rd(addr, 24))
    eq((m.rd(m.rel[addr], n), row, column), (source, line, col), hex(addr))
    return f"{edge:#x}->{p + 8:#x} via {addr:#x} {line}:{col}"


def module_args(m, name):
    c = m.body(OWNER + "::" + name)
    hits = m.calls(c, "::GraphwarModuleContainer::get_module")
    eq(len(hits), 3 if name == TRIO[0] else 1, name)
    for i, p in enumerate(hits):
        # First use x3 directly, then x24 saved by update_soldiers.
        reg = "x24" if i else "x3"
        if i == 1:
            seq(c, hits[0] - 28, "mov x24, x3")
        seq(c, p - 8, f"str x8, [{reg}, #0x10]", f"add x0, {reg}, #0x18")
        busy = p - (16 if i else 36 if name == "update_rank" else 32)
        missing = p + (8 if name == TRIO[0] and i != 1 else 4)
        eq(c[missing][1].startswith("x0,"), True, "missing lookup")
        for edge, op, col in ((busy, "b.hs", 22), (missing, "cbz", 49)):
            failure(m, c, edge, op, b"src/graphwar_game_client.rs", 152, col)
    return min(c), hits


def route(c, team, new):
    """Select the empty map or first key hit, then the non-null handle arms."""
    start, stop = 0x4D07CC, 0x4D0790
    empty, hit = (0x4D08A0, 0x4D0900) if team == 1 else (0x4D07F4, 0x4D0854)
    table = 0x170 if team == 1 else 0x1A0
    seq(c, empty - 4, f"ldr x8, [x19, #{table + 24:#x}]")
    seq(c, empty + 28, f"ldp x9, x8, [x19, #{table:#x}]")
    seq(c, hit - 8, "ldur w15, [x14, #-0x18]", "cmp w13, w15")
    eq((c[empty][0], c[hit][0]), ("cbz", "b.eq"), "empty and matching keys")
    eq(
        c[empty + 0x80],
        ("tbnz", "w12, #0, " + c[empty][1].split(", ")[1]),
        "other miss",
    )
    take = {empty if new else hit}
    if team == 1:
        take.add(0x4D07E4)
    if new:
        take.add(0x4D0C54 if team == 1 else 0x4D0E68)
    p, path = start, []
    while p != stop:
        eq(p in c and p not in path, True, "row path")
        path.append(p)
        op, arg = c[p]
        p = imm(arg) if op in ("b", "tbz") or p in take else p + 4
    eq(take.issubset(path), True, "chosen edges")
    return {p: c[p] for p in path}


def new_row(m, path, team):
    find, make, add, insert, connect = [
        m.call(path, "::" + k)
        for k in (
            "get_node_by_name",
            "instantiate_as",
            "add_child_full",
            "insert",
            "connect_entry_buttons",
        )
    ]
    eq(find < make < add < insert < connect, True, "create order")
    seq(path, find - 4, "mov w3, #0xe")
    eq(
        m.rd(address(path, find - 12, "x2"), 14),
        f"Team{team}Container".encode(),
        "team",
    )
    seq(path, find + 4, "ldur x8, [x29, #-0x80]", "cmp x8, #1")
    scene, table = (0x1D0, 0x170) if team == 1 else (0x1E0, 0x1A0)
    seq(path, make - 4, f"add x0, x19, #{scene:#x}")
    seq(path, make + 4, "mov x28, x0", "mov x27, x1", "stp x0, x1, [x29, #-0xa0]")
    seq(
        path,
        insert - 20,
        "mov x3, x27",
        "mov x2, x28",
        "sub x8, x29, #0x60",
        f"add x0, x19, #{table:#x}",
        "mov w1, w26",
    )
    seq(path, connect - 16, "mov x3, x27", "mov x2, x28", "mov x0, x19", "mov w1, w26")
    return find + 12, make


def check(m, c, positions=None):
    seq(c, 0x4D00CC, "mov x19, x0")
    eq(m.rd(address(c, 0x4D0134, "x2"), 16), b"GraphwarRootNode", "root")
    seq(c, 0x4D018C, "ldr x8, [x1, #0x1668]", "str x8, [sp, #0x40]")
    seq(c, 0x4D01AC, "ldr x22, [sp, #0x40]")
    seq(
        c,
        0x4D01E4,
        "ldr x8, [x1, #0x16a0]",
        "stur x22, [x29, #-8]",
        "str x8, [sp, #0x48]",
    )
    seq(c, 0x4D0684, "ldr x22, [sp, #0x48]")
    seq(
        c,
        0x4D07CC,
        "ldr w26, [x27, #-8]!",
        "ldr x8, [sp, #0x18]",
        "mov w1, w26",
        "add x0, x8, #0x18",
        "bl #0x499798",
        "and w8, w0, #0xff",
        "cbz w8, #0x4d089c",
        "cmp w8, #2",
        "b.eq #0x4d0790",
    )
    eq(
        m.names[0x499798].endswith("::GraphwarTeamManager::get_team"),
        True,
        "team method",
    )
    for i, f in enumerate(TRIO):
        eq(m.calls(c, OWNER + "::" + f), sorted(v[i] for v in CALLS.values()), f)
    log, clones = [], set()
    for (team, new), pcs in CALLS.items():
        path = route(c, team, new)
        eq(tuple(m.call(path, OWNER + "::" + f) for f in TRIO), pcs, "route")
        eq(len(m.calls(path, OWNER + "::connect_entry_buttons")), int(new), "wire once")
        if new:
            missing, row = new_row(m, path, team)
            log.append(
                failure(
                    m,
                    c,
                    missing,
                    "b.ne",
                    b"src/graphwar_setup_control.rs",
                    144 if team == 1 else 161,
                    149,
                )
            )
        else:
            row = 0x4D09B8 if team == 1 else 0x4D09FC
            seq(path, row, "mov x0, x14", "ldr x27, [x0, #-0x10]!")
            seq(path, row + 12, "ldur x28, [x14, #-8]")
            seq(path, row + 36, "stp x27, x28, [x29, #-0x60]")
        body = list(path)[list(path).index(row) :]
        eq([p for p in body if p in pcs], list(pcs), "refresh order")
        copies = [
            p
            for p in m.calls(path, "::check_rtti")
            if p in body and path[p - 4] == ("mov", "w2, #5")
        ]
        eq(len(copies), 6 if new else 4, "row clone count")
        for i, p in enumerate(copies):
            eq(m.rd(address(path, p - 12, "x1"), 5), b"clone", "operation")
            if new or i:
                seq(path, p - 16, f"sub x0, x29, #{'0xa0' if new else '0x60'}")
        clones.update(copies)
        if positions is not None:
            positions[team, new] = (pcs, copies)
        left, right = ("x28", "x27") if new else ("x27", "x28")
        for i, p in enumerate(pcs):
            args = ["ldur x8, [x29, #-8]", "ldr x3, [x8, #0x238]"]
            if i != 1:
                args.append("add x4, x22, #0x18")
            args.append("mov w0, w26")
            words = [f"mov x1, {left}", f"mov x2, {right}"]
            ops = words[::-1] + args if i == 1 or (new and i == 0) else args + words
            seq(path, p - 4 * len(ops), *ops)
        log.append(f"Team{team} {'new' if new else 'kept'} " + " ".join(map(hex, pcs)))
    eq(len(clones), 20, "distinct row clones")
    return log


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    m = Static(REF, True)
    c = m.body(PROCESS)
    print(m.digest, "process", hex(min(c)))
    for name in TRIO:
        start, calls = module_args(m, name)
        print(name, hex(start), "lookups", *map(hex, calls))
    print(*check(m, c), sep="\n")
    if args.negative:
        edits = {
            "client slot": (0x4D0A54, ("ldr", "x3, [x8, #0x1f8]")),
            "wrong row": (0x4D0B2C, ("mov", "x1, x28")),
            "player id": (0x4D0D6C, ("mov", "w0, w25")),
            "loader": (0x4D0FF0, ("add", "x4, x22, #0x10")),
            "missing clone": (0x4D0DC0, ("mov", "w2, #4")),
            "wrong team": (0x4D0BE4, c[0x4D0DF8]),
            "wrong failure": (0x4D0BF8, c[0x4D0E0C]),
            "rank route": (0x4D0DC8, ("b", "#0x4d0fe8")),
            "rank target": (0x4D078C, c[0x4D0DAC]),
            "wrong table": (0x4D0CF0, c[0x4D0F04]),
        }
        for label, (p, value) in edits.items():
            try:
                check(m, c | {p: value})
            except ValueError as exc:
                print("rejected", label, str(exc))
                continue
            raise ValueError(f"accepted {label}")
    print(
        "PASS original Android 4 routes, 12 refresh sites, 20 non-null row clone checks"
    )


if __name__ == "__main__":
    main()
