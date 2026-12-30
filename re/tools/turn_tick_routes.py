#!/usr/bin/env python3
"""Compare GNU Windows handle_tick graphs and exercise both Rc release routes.

Only the Windows graph comparison requires 1.96 GNU release images. Use x64
v0 Linux players for the execution checks. Synthetic calls supply an empty
callback map and an owned manager. No guest stack is unwound.
"""

from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
from itertools import product
from pathlib import Path
from struct import iter_unpack, pack, unpack
from subprocess import check_output

from capstone import CS_GRP_JUMP, CS_OP_IMM, CS_OP_MEM
from capstone.x86 import X86_REG_RIP
from linux_history_contracts import CS
from linux_history_names import LINUX, WIN60, pinned
from linux_oracle import LinuxOracle
from player_machine import DI, IP, SP, Machine, player_elf_machines
from turn_deadline_sites import HIGH, MASK, call_target
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.x86_const import UC_X86_REG_RAX as AX
from v3_gap_b6_backend_drop import parse_lsda
from windows_machine import WindowsMachine
from windows_pe_check import load_dll

# These are the identities of the three calls intercepted in exercise().
BOUNDARIES = ("::get_module_wk", "::fire_functions", "::drop_slow")
TERMINATE = "core::panicking::panic_in_cleanup"


def windows(path, reference):
    pe = load_dll(path, expect_sha=reference)
    base = pe.image_base
    names = defaultdict(set)
    for row in check_output(
        ["nm", "-aC", "--defined-only", path], text=True
    ).splitlines():
        cells = row.split(None, 2)
        if len(cells) == 3 and cells[1] in ("T", "t"):
            names[int(cells[0], 16)].add(
                cells[2].replace("graphwarrust::", "gw2_rebuild::")
            )
    label = "gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager::handle_tick"
    [entry] = [p for p, v in names.items() if label in v]
    [(end, unwind)] = [
        (b, x)
        for a, b, x in iter_unpack("<III", pe.read(*pe.data_dirs[3]))
        if base + a == entry
    ]
    n = base + end - entry
    assert n == (780 if reference else 758)
    if reference:
        assert entry == base + 0x55EA0
    header = pe.read(unwind, 28)
    assert header[:4] == bytes((25, 16, 9, 0))
    assert "rust_eh_personality" in names[base + int.from_bytes(header[24:], "little")]
    lsda = parse_lsda(pe.read(unwind + 28, 92), entry, base + unwind + 28)
    assert len(lsda) == 14
    pads = [(pad - entry, act) for _, _, pad, act in lsda if pad and act]
    assert pads == ([(0x2DD, 1), (0x305, 1)] if reference else [(0x2EF, 1)])
    # This is the action chain for the only nonzero action index.
    table = pe.read(unwind + 28, 92)
    assert table[:2] == bytes((255, 0)) and table[3] == 1 and table[4] < 128
    assert table[5 + table[4] : 5 + table[4] + 2] == b"\x7f\x00"
    graph, loc, stops, calls = {}, [], [], defaultdict(set)
    sizes = {}
    for i in CS.disasm(pe.read(entry - base, n), entry):
        p = i.address - entry
        sizes[p] = i.size
        code = bytes(i.bytes)
        edges = () if i.mnemonic in ("ud2", "ret") else (p + i.size,)
        if i.group(CS_GRP_JUMP):
            assert i.operands[0].type == CS_OP_IMM
            target = i.operands[0].imm - entry
            code = i.mnemonic
            if code == "jmp":
                edges = (target,)
            elif code == "jne":
                code, edges = "je", (*edges, target)
            else:
                edges = (target, *edges)
        elif i.mnemonic == "call":
            if i.operands[0].type == CS_OP_IMM:
                dest = i.operands[0].imm
                [code] = names[dest]
                for suffix in BOUNDARIES:
                    if code.endswith(suffix):
                        calls[suffix].add(dest)
            rows = [
                (pad, act)
                for a, b, pad, act in lsda
                if a <= i.address and i.address + i.size <= b
            ]
            if code == TERMINATE:
                assert rows in ([], [(0, 0)])
                stops.append((p, bool(rows)))
            else:
                if rows:
                    [(pad, act)] = rows
                    code = (code, act)
                    if pad:
                        edges += (pad - entry,)
                else:
                    assert code == "__rustc::__rust_dealloc" and p == 0xE4
        elif any(o.type == CS_OP_MEM and o.mem.base == X86_REG_RIP for o in i.operands):
            assert i.mnemonic == "lea" and i.disp_size == 4
            slot = i.address + i.size + i.disp - base
            if not loc and i.op_str.startswith("rcx,"):
                key = pe.read(slot, 14)
                assert key == b"explicit panic"
            else:
                ptr, width, line, col = unpack("<QQII", pe.read(slot, 24))
                key = pe.read(ptr - base, width)
                assert key == b"src/graphwar_game_state_manager.rs"
                loc.append((line, col))
            assert i.disp_offset + i.disp_size == len(code)
            code = (code[: i.disp_offset], key, len(loc))
        graph[p] = (code, edges)
    assert sum(sizes.values()) == n
    assert len(graph) == (204 if reference else 199)
    assert (
        sum(
            len(e) == 2 and isinstance(code, tuple) and code[1] == 1
            for code, e in graph.values()
        )
        == 3
    )
    assert graph[0x1C4 if reference else 0x1CE][0] == "je"
    assert len(loc) == len(set(loc)) == 4
    if reference:
        assert loc == [(983, 18), (999, 113), (1000, 53), (256, 26)]
        assert stops == [(0x2DD, False), (0x305, True)]
        assert [sizes[p] for p in (0x1FE, 0x205, 0x1F2, 0x1C4, 0x2DD, 0x2E2)] == [
            7,
            2,
            2,
            6,
            5,
            2,
        ]
        assert graph[0x1F2] == ("jmp", (0x207,))
    else:
        assert stops == [(0x2EF, True)] and sizes[0x1CE] == 2
    print(
        path.name,
        pe.sha256,
        hex(entry),
        n,
        len(graph),
        "instructions",
        len(lsda),
        "LSDA rows",
        loc,
    )
    [lookup], [fire], [drop] = [calls[s] for s in BOUNDARIES]
    return pe, entry, (lookup, fire, drop), header[:24], graph


def match(left, right):
    """Follow both ordered branches and the landing pad at every protected call."""
    todo = [(0, 0)]
    seen = set()
    while todo:
        a, b = todo.pop()
        if a == 0x1F2:  # Extra jump bypasses the relocated Rc::drop_slow block.
            a = left[a][1][0]
        if (a, b) in seen:
            continue
        seen.add((a, b))
        x, old = left[a]
        y, new = right[b]
        assert x == y and len(old) == len(new), (hex(a), hex(b), x, y)
        todo.extend(zip(old, new, strict=True))
    assert {a for a, _ in seen} | {0x1F2} == left.keys()
    assert {b for _, b in seen} == right.keys()
    origins = defaultdict(set)
    for a, b in seen:
        origins[b].add(a)
    aliases = {k: v for k, v in origins.items() if len(v) > 1}
    assert aliases == {
        0x197: {0x18D, 0x1FE},
        0x19E: {0x194, 0x205},
        0x2EF: {0x2DD, 0x305},
        0x2F4: {0x2E2, 0x30A},
    }, aliases


def reject(left, right):
    # Keep the sample bytes immutable. Invert a branch, redirect an unwind edge,
    # drop the second return check, or change one of the cleanup destinations.
    for pc in (0x16C, 0x17E, 0x1FE, 0x2DD):
        code, edges = left[pc]
        if pc == 0x16C:
            changed = (code, edges[::-1])
        elif pc == 0x17E:
            changed = (code, (edges[0], 0x25C))
        else:
            changed = (b"", edges)
        try:
            match(left | {pc: changed}, right)
        except AssertionError:
            continue
        raise AssertionError(f"accepted {pc:#x}")


def linux(path):
    if path == LINUX:
        m = LinuxOracle()
        entry = 0x470840
        targets = (0x46CE20, 0x470EB0, 0x5277D0)
    else:
        m = Machine(path)
        entry = m.pick("::GraphwarGameStateManager>::handle_tick")
        targets = tuple(
            m.pick(s)
            for s in (
                "::get_module_wk::<gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager>",
                "::GraphwarGameStateManager>::fire_functions",
                "::graphwar_turn_manager::GraphwarTurnManager>>>::drop_slow",
            )
        )
    main = []
    for i in CS.disasm(m.rd(entry, 0x299), entry):
        if i.mnemonic == "ret":
            break
        dest = call_target(m, i, False)
        if dest in targets:
            main.append(dest)
    assert tuple(main) == targets, main
    return exercise(m, entry, targets)


def exercise(m, entry, targets):
    """The getter and setup queue are real. The three outer boundaries are supplied."""
    g, q, e, s, empty, t, arc = [
        m.alloc(size) for size in (304, 88, 72, 72, 32, 144, 144)
    ]
    m.wr(empty, b"\xff" * 32)
    m.wr(g + 232, pack("<6Q", empty, 0, 0, 0, 12345, 67890))
    m.wr(g + 216, pack("<Q", q))
    m.wr(q, pack("<3Q", 8, 1, 0))
    m.wr(t + 48, pack("<Q", arc))
    m.wr(arc, pack("<3Q", 8, 1, 0))
    ops = []
    sites = defaultdict(set)
    arg = m.ARGS[0] if isinstance(m, WindowsMachine) else DI

    def stub(u, pc, *_):
        a = u.reg_read(arg)
        if pc == targets[0]:
            assert a == g + 224
            ops.append("lookup")
            u.reg_write(AX, t)
        elif pc == targets[1]:
            assert (
                a == g and m.rq(t + 16) == 0 and m.rq(t) == refs and m.rq(arc + 16) == 0
            )
            ops.append("fire")
        else:
            assert pc == targets[2] and m.rq(a) == t and m.rq(t) == m.rq(t + 16) == 0
            ops.append("slow")
            if change is not None:
                m.wr(g + 192, pack("<II", *change))
        sp = u.reg_read(SP)
        u.reg_write(SP, sp + 8)
        u.reg_write(IP, m.rq(sp))

    def observe(u, action, p, n, val, _):
        if action == UC_MEM_READ:
            val = int.from_bytes(m.rd(p, n), "little")
            if p == g + 192:
                sites[refs if state == 2 else 0].add(u.reg_read(IP) - entry)
        ops.append((p - g, action == UC_MEM_READ, n, val))

    for pc in targets:
        m.uc.hook_add(UC_HOOK_CODE, stub, begin=pc, end=pc)
    for off in (288, 284, 192, 196):
        m.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, observe, begin=g + off, end=g + off
        )
    m.uc.ctl_flush_tb()
    results = []

    def cases():
        for now in (0, 100, MASK):
            points = [(0, MASK), (1, now), (1, (now - 1) & MASK), (1, (now + 1) & MASK)]
            for state, refs in ((1, 2), (6, 2), (2, 2), (2, 1)):
                for role, finish, back in product((0, 1), points, points):
                    yield now, state, refs, role, finish, back, None
        for a, b in (
            ((1, 99), (0, 99)),
            ((0, 99), (1, 99)),
            ((1, 100), (1, 99)),
            ((1, 99), (1, 100)),
        ):
            yield 100, 2, 1, 1, (1, 100), a, b

    for now, state, refs, role, finish, back, change in cases():
        m.wr(g + 284, bytes([role, 0, 0, 0, state]))
        m.wr(g + 192, pack("<II", *back))
        m.wr(arc + 56, pack("<II", *finish))
        m.wr(e, pack("<QI", HIGH, now))
        m.wr(q + 24, pack("<7Q", 1, s, 0, 0, 0, 8, 0))
        m.wr(s, bytes(72))
        m.wr(t, pack("<QQQ", refs, 1, 0))
        ops.clear()
        m.invoke(entry, g, e)
        expected = [(288, True, 1, state)]
        if state == 2:
            expected.append("lookup")
            if finish[0] and now >= finish[1]:
                expected.append((284, True, 1, role))
                if role:
                    expected.append("fire")
            if refs == 1:
                expected.append("slow")
        flag, due = change or back
        expected.append((192, True, 4, flag))
        if flag:
            expected.append((196, True, 4, due))
            if now > due:
                expected.append((284, True, 1, role))
        emit = bool(flag and now > due and role)
        if emit:
            expected.extend([(192, False, 4, 0), (288, False, 1, 1)])
        assert ops == expected, (ops, expected)
        assert m.rq(t) == refs - int(state == 2) and m.rq(t + 16) == m.rq(arc + 16) == 0
        assert m.rd(g + 192, 8) == pack("<II", 0 if emit else flag, due)
        assert m.rd(g + 288, 1) == bytes([1 if emit else state])
        assert m.rq(q + 16) == 0 and m.rq(q + 48) == int(emit)
        assert m.rd(s, 9) == (pack("<QB", HIGH + 30, 1) if emit else bytes(9))
        results.append(tuple(ops))
    assert (
        set(sites) == {0, 1, 2}
        and all(len(v) == 1 for v in sites.values())
        and sites[0] == sites[2]
    )
    assert len(results) == 388
    print(
        "return reads, skipped/kept/last",
        *[hex(next(iter(sites[k]))) for k in (0, 2, 1)],
        "rows",
        len(results),
    )
    return results, sites


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--windows", type=Path, action="append", required=True)
    p.add_argument("--player", type=Path, action="append", required=True)
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    pinned(WIN60)
    pinned(LINUX)
    assert all(a == 62 for a in player_elf_machines(args.player).values())
    reference = None
    images = set()
    for path in [WIN60, *args.windows, LINUX, *args.player]:
        digest = sha256(path.read_bytes()).digest()
        assert digest not in images
        images.add(digest)
        if path in (WIN60, *args.windows):
            pe, entry, targets, header, graph = windows(path, path == WIN60)
            if path == WIN60:
                prologue, original = header, graph
            else:
                assert prologue == header
                match(original, graph)
                if args.negative:
                    reject(original, graph)

            class Probe(WindowsMachine):
                def specimen(self):
                    return pe

            observed, sites = exercise(Probe(), entry, targets)
            assert sites[2] == ({0x18D} if path == WIN60 else {0x197})
            assert sites[1] == ({0x1FE} if path == WIN60 else {0x197})
        else:
            observed, sites = linux(path)
        assert digest == sha256(path.read_bytes()).digest()
        if path == WIN60:
            reference = observed
        else:
            assert observed == reference
    assert sum("fire" in row for row in reference) == 52
    assert sum("slow" in row for row in reference) == 100
    assert sum((288, False, 1, 1) in row for row in reference) == 50
    print(
        "Matched",
        len(images),
        "images. fire, slow, emitted:",
        sum("fire" in row for row in reference),
        sum("slow" in row for row in reference),
        sum((288, False, 1, 1) in row for row in reference),
    )


if __name__ == "__main__":
    main()
