#!/usr/bin/env python3
"""Trace first-bucket hits and empty team maps in Rust 1.96 setup players.

Check static arguments along non-null, successful branches. No image is loaded
into an operating system. Report Windows RVAs and Android ELF virtual addresses.
"""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from struct import iter_unpack
import subprocess

from android_entity_sites import Static, eq, imm
from linux_history_contracts import CS, relative
from windows_pe_check import load_dll

OWNER = "::graphwar_setup_control::GraphwarSetupControl"
PROCESS = OWNER + " as godot_core::gen::classes::control::re_export::IControl>::process"
TRIO = ("update_soldiers", "update_name", "update_rank")


def bodies(path, arm):
    if arm:
        image = Static(path, False)
        names = image.names

        def ops(addr):
            return [
                (p, f"{op} {arg}".strip(), imm(arg) if op == "bl" else None)
                for p, (op, arg) in image.body(names[addr]).items()
            ]
    else:
        image = load_dll(path, False)
        names = {}
        for line in subprocess.check_output(
            ["nm", "-C", "--defined-only", path], text=True
        ).splitlines():
            cols = line.split(None, 2)
            if len(cols) == 3 and cols[1] in ("T", "t"):
                names[int(cols[0], 16) - image.image_base] = cols[2]
        ends = {a: b for a, b, _ in iter_unpack("<III", image.read(*image.data_dirs[3]))}

        def ops(addr):
            code = list(CS.disasm(image.read(addr, ends[addr] - addr), addr))
            eq(code[-1].address + code[-1].size, ends[addr], "pdata end")
            return [
                (
                    op.address,
                    f"{op.mnemonic} {op.op_str}".strip(),
                    relative(op) if op.mnemonic == "call" else None,
                )
                for op in code
            ]

    result = {"read": image.rd if arm else image.read}
    for name in (*TRIO, PROCESS):
        [start] = [
            pc
            for pc, sym in names.items()
            if "gw2_rebuild" + OWNER in sym
            and sym.endswith(name if name == PROCESS else "::" + name)
        ]
        result[name] = [
            (pc, op, names.get(to, "").replace(">::", "::")) for pc, op, to in ops(start)
        ]
    return result


def callees(images, arm, old):
    for index, name in enumerate(TRIO):
        code = images[name]
        hits = [
            i
            for i, (_, _, sym) in enumerate(code)
            if "::GraphwarModuleContainer::get_module" in sym
        ]
        eq(len(hits), 3 if index == 0 else 1, name)
        text = [op for _, op, _ in code]
        if arm:
            saved = ("x22" if old else "x24", "x22", "x23")[index]
            save = f"ldr {saved}, [x3, #0x40]" if old else f"mov {saved}, x3"
        else:
            saved = "r15" if old and index == 1 else "r14"
            save = f"mov {saved}, qword ptr [r9 + 0x40]" if old else f"mov {saved}, r9"
        eq(save in text[: hits[0]], True, "container source")
        for n, k in enumerate(hits):
            reg = saved if old or n else ("x3" if arm else "r9")
            if arm:
                eq(text[k - 2 : k], [f"str x8, [{reg}, #0x10]", f"add x0, {reg}, #0x18"], name)
                eq(
                    f"ldr {'x9' if n else 'x8'}, [{reg}, #0x10]" in text[k - 17 : k],
                    True,
                    "borrow read",
                )
                q = text.index(f"ldr x8, [{saved}, #0x10]", k + 1, k + 4)
                r = text.index(f"str x8, [{saved}, #0x10]", q + 1, k + 9)
                eq(text[r - 1], "sub x8, x8, #1", "release")
            else:
                arg = "rcx" if index else "rbx"
                eq(f"mov rax, qword ptr [{reg} + 0x10]" in text[k - 16 : k], True, "borrow read")
                if n == 0:
                    eq(f"lea {arg}, [{reg} + 0x18]" in text[: hits[0]], True, name)
                if not index:
                    eq(text[k - 1], "mov rcx, rbx", "saved payload")
                eq(f"mov qword ptr [{reg} + 0x10], rax" in text[k - 6 : k], True, "borrow")
                eq(f"dec qword ptr [{saved} + 0x10]" in text[k + 1 : k + 6], True, "release")
        print(name, hex(code[0][0]), save, "lookups", *[hex(code[k][0]) for k in hits])


def arguments(trace, arm, old, new, name, compact):
    extra = name != "update_name"
    if arm:
        row = ("x26", "x25") if old else (("x28", "x27") if new else ("x27", "x28"))
        pair = [f"mov x1, {row[0]}", f"mov x2, {row[1]}"]
        expected = ["ldur x8, [x29, #-8]"]
        if old:
            expected += ["mov w0, w24"]
            expected = expected + pair if name == "update_rank" else pair[::-1] + expected
            expected += ["add x3, x8, #0x1f8"]
            if extra:
                expected += ["ldr x8, [sp, #0x18]", "add x4, x8, #0x18"]
        else:
            expected += ["ldr x3, [x8, #0x238]"]
            if extra:
                expected += ["add x4, x22, #0x18"]
            expected += ["mov w0, w26"]
            if name == "update_rank" or (not new and extra):
                expected += pair
            else:
                expected = pair[::-1] + expected
    else:
        player = "ebx" if compact else "r12d"
        row = ("r12", "r14") if compact else ("rbx", "rdi")
        row = ("r15", "r14") if old else (row if new else row[::-1])
        pair = [f"mov rdx, {row[0]}", f"mov r8, {row[1]}"]
        save = "0xa0" if compact else "0x28"
        expected = (
            [] if old else [f"mov rax, qword ptr [rsp + {save}]", "mov r9, qword ptr [rax + 0x240]"]
        )
        if extra:
            slot = "0xe0" if old else ("0xb0" if compact else "0x98")
            expected += [f"mov rax, qword ptr [rsp + {slot}]", "mov qword ptr [rsp + 0x20], rax"]
        expected.append(f"mov ecx, {player}")
        if old:
            expected.append("mov r9, qword ptr [rsp + 0x118]")
        if not old and not new and name == "update_soldiers":
            expected += pair
        else:
            expected = pair[::-1] + expected
    eq(trace[-len(expected) :], expected, name)


def row_copies(images, arm, compact, new, route):
    """Check the operation literal and row receiver on each successful copy."""
    code = images[PROCESS]
    if new:
        [pos] = [i for i in route if "::instantiate_as" in code[i][2]]
        route = route[route.index(pos) + 1 :]
    text = [op for _, op, _ in code]
    active = set(route)
    slot = 0x88 if compact else 0x80
    left, right = ("r12", "r14") if compact else ("rbx", "rdi")
    if new:
        head = (
            ["mov x28, x0", "mov x27, x1", "stp x0, x1, [x29, #-0x98]"]
            if arm
            else [
                f"mov {left}, rax",
                f"mov {right}, rdx",
                f"mov qword ptr [rsp + {slot:#x}], rax",
                f"mov qword ptr [rsp + {slot + 8:#x}], rdx",
            ]
        )
        eq([text[i] for i in route[: len(head)]], head, "new row")
    copies, events = [], []
    for k in route:
        pc, _, sym = code[k]
        name = sym.rsplit("::", 1)[-1]
        if name in (*TRIO, "add_child_full", "insert", "connect_entry_buttons"):
            events.append(name)
        if name != "check_rtti":
            continue
        # The parent container has a separate RTTI check after instantiation.
        size = "mov w2, #5" if arm else "mov r8d, 5"
        if size not in text[k - 3 : k]:
            continue
        width = (8 if arm else 10) if not new and not copies else (4 if arm else 3)
        eq(set(range(k - width, k)) <= active, True, "copy arguments on selected path")
        if arm:
            if not new and not copies:
                eq(text[k - 8 : k - 6], ["mov x0, x13", "ldr x27, [x0, #-0x10]!"], "bucket")
                eq(text[k - 5], "ldur x28, [x13, #-8]", "bucket second word")
                eq(
                    text[k - 6].startswith("cbz x27, ") and text[k - 4].startswith("cbz x28, "),
                    True,
                    "bucket null checks",
                )
                eq(text[k + 1], "stp x27, x28, [x29, #-0x60]", "saved row")
            else:
                eq(text[k - 4], "sub x0, x29, #0x98" if new else "sub x0, x29, #0x60", "row")
            page, off, length = text[k - 3 : k]
            eq(
                (page.startswith("adrp x1, #"), off.startswith("add x1, x1, #"), length),
                (True, True, size),
                "clone argument",
            )
            literal = imm(page) + imm(off)
        else:
            if not new and not copies:
                eq(
                    text[k - 10 : k - 8],
                    ["lea rcx, [rcx + r10*8]", f"mov {right}, qword ptr [rcx - 0x10]"],
                    "bucket",
                )
                eq(text[k - 6], f"mov {left}, qword ptr [rcx - 8]", "bucket second word")
                for i, r in ((k - 8, right), (k - 5, left)):
                    eq(
                        (text[i], text[i + 1].startswith("je ")),
                        (f"test {r}, {r}", True),
                        "bucket null check",
                    )
                eq(text[k - 3 : k - 1], ["add rcx, -0x10", size], "bucket argument")
                eq(
                    text[k + 1 : k + 3],
                    [f"mov qword ptr [rsp + 0x50], {right}", f"mov qword ptr [rsp + 0x58], {left}"],
                    "saved row",
                )
            else:
                off = slot if new else 0x50
                eq(text[k - 3 : k - 1], [size, f"lea rcx, [rsp + {off:#x}]"], "row")
            lea = text[k - 1]
            eq(lea.startswith("lea rdx, [rip + ") and lea.endswith("]"), True, "clone argument")
            literal = pc + int(lea.split()[-1][:-1], 0)
        eq(images["read"](literal, 5), b"clone", "operation")
        copies.append(pc)
        events.append("clone")
    expected = (
        ["clone", "add_child_full", "clone", "insert", "clone", "connect_entry_buttons"]
        if new
        else ["clone"]
    )
    eq(events, expected + [op for name in TRIO for op in ("clone", name)], "row lifetime")
    return copies


def check(images, arm, old, show_copies=False):
    code = images[PROCESS]
    owners = {images[k][0][0] for k in TRIO}
    updates = {
        p: s.split("::")[-1] for p, op, s in code if OWNER + "::" in s and s.split("::")[-1] in TRIO
    }
    eq(Counter(updates.values()), Counter(dict.fromkeys(TRIO, 1 if old else 4)), "refresh sites")
    callees(images, arm, old)
    eq(len(owners), 3, "distinct functions")
    loc = {pc: i for i, (pc, _, _) in enumerate(code)}
    text = [op for _, op, _ in code]
    # Identify the frame before checking any argument or branch.
    if arm:
        frame, wide, narrow = text[0], "sub sp, sp, #0x1e0", "sub sp, sp, #0x1d0"
        previous = "sub sp, sp, #0x1f0"
    else:
        frame, wide, narrow = text[8], "sub rsp, 0x258", "sub rsp, 0x228"
        previous = "sub rsp, 0x268"
    eq(frame in ((previous,) if old else (wide, narrow)), True, "setup frame")
    compact = frame == narrow
    # Team 1 branches; Team 2 falls through. The earlier rank call can be a back edge.
    start = max(
        i for i, (_, _, s) in enumerate(code) if s.endswith("::GraphwarTeamManager::get_team")
    )
    if arm:
        backend = "x27" if old else "x25"
        prefix = [
            f"ldr x8, [{backend}, #0x1f8]",
            f"stur {backend}, [x29, #-8]",
            "ldur w24, [x8, #-8]" if old else "ldur w26, [x8, #-8]",
        ]
        if compact:
            prefix[0], prefix[1] = prefix[1], prefix[0]
        split = "tbz w21," if old else "cbz w8,"
    else:
        if compact:
            prefix = [
                "mov qword ptr [rsp + 0x28], rcx",
                "mov r13, qword ptr [rsp + 0x128]",
                "mov qword ptr [rsp + 0xa0], r13",
                "cmp qword ptr [r13 + 0x200], 0",
            ]
        elif old:
            prefix = ["lea rax, [r13 + 0x200]", "mov qword ptr [rsp + 0x118], rax"]
        else:
            prefix = ["cmp qword ptr [r15 + 0x200], 0", "mov qword ptr [rsp + 0x28], r15"]
        receiver = "rsi" if old else ("r14" if compact else "rdi")
        player = "ebx" if compact else "r12d"
        prefix.append(f"mov {player}, dword ptr [rcx - 8]")
        split = "jne " if old else "je "
    i = 0
    for op in prefix:
        if op not in text[i:start]:
            raise ValueError(f"missing before team dispatch: {op}")
        i = text.index(op, i, start) + 1
    fork = next(i for i in range(start + 1, start + 6) if text[i].startswith(split))
    seen, clone_sites = set(), set()
    positions = {}
    for team in (1, 2):
        size = 0x188 if team == 1 else 0x1B8
        slot = f"ldr x8, [x19, #{size:#x}]" if arm else f"cmp qword ptr [{receiver} + {size:#x}], 0"
        if slot not in text[fork:]:
            raise ValueError(f"missing team {team} length: {slot}")
        i = text.index(slot, fork)
        if compact and not arm:
            eq(text[i - 1], "mov r14, qword ptr [rsp + 0x28]", "row owner")
        fall = fork + 1
        branch = loc[int(text[fork].split()[-1].lstrip("#"), 0)]
        eq(0 <= i - (branch if team == 1 else fall) < 6, True, "team dispatch")
        empty = next(
            j for j in range(i + 1, i + 3) if text[j].startswith("cbz x8," if arm else "je ")
        )
        match = (
            ("cmp w24, w14" if old else "cmp w26, w14")
            if arm
            else f"cmp {player}, dword ptr [rcx + r10*8 - 0x18]"
        )
        hit = text.index(match, empty, empty + 40) + 1
        if arm:
            eq(text[hit - 2], "ldur w14, [x13, #-0x18]", "map key")
        eq(text[hit].split()[0], "b.eq" if arm else "je", "matching player")
        for new in (False, True):
            # Start at the selected map branch, follow non-null handles.
            j = empty if new else hit
            buttons, trace, refresh, visited = 0, [], [], set()
            route = []
            while len(refresh) < 3:
                eq(j in visited, False, "loop")
                visited.add(j)
                route.append(j)
                pc, op, sym = code[j]
                m = op.split()[0]
                take = (
                    m in ("jmp", "b", "tbz")
                    or j == (empty if new else hit)
                    or (m == "b.ne" and text[j - 1].startswith("cset "))
                )
                if m == "tbz":
                    eq(
                        op.startswith(("tbz w21, #0,", "tbz w27, #0,") if old else "tbz w21, #0,"),
                        True,
                        "handle branch",
                    )
                if pc in updates:
                    arguments(trace, arm, old, new, updates[pc], compact)
                    refresh.append(pc)
                if sym.endswith("::connect_entry_buttons"):
                    eq(refresh, [], "buttons before refresh")
                    buttons += 1
                if not take:
                    trace.append(op)
                j = loc[int(op.split()[-1].lstrip("#"), 0)] if take else j + 1
            eq([updates[p] for p in refresh], list(TRIO), "refresh order")
            eq(buttons, int(new), "creation")
            print("team", team, "new", int(new), *[hex(p) for p in refresh])
            seen.update(refresh)
            if not old:
                copies = row_copies(images, arm, compact, new, route)
                clone_sites.update(copies)
                positions[team, new] = (refresh, copies)
                if show_copies:
                    print("clones", *map(hex, copies))
    eq(seen, set(updates), "all sites")
    if not old:
        eq(len(clone_sites), 20, "distinct clone checks")
        eq(len({text[loc[p]] for p in clone_sites}), 1, "shared row RTTI callee")

    return positions


def offsets(arm, entry, actual):
    """Measure shifts in process-relative calls against the verified original."""
    expected = {}
    if arm:
        import setup_row_android as ref

        machine = ref.Static(ref.REF, True)
        code = machine.body(ref.PROCESS)
        ref.check(machine, code, expected)
        original = min(code)
    else:
        import setup_row_windows as ref

        machine = ref.load_dll(ref.DEFAULT_DLL)
        ref.verify(machine, *ref.read(machine), positions=expected)
        original = ref.PROCESS
    eq(set(actual), set(expected), "team and creation cases")
    eq(len(expected), 4, "route count")
    for key, (sites, copies) in actual.items():
        for kind, got, wanted in zip(("updates", "clones"), (sites, copies), expected[key], strict=True):
            delta = [a - entry - (b - original) for a, b in zip(got, wanted, strict=True)]
            print("delta", key[0], "new" if key[1] else "kept", kind, *delta)


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument(
        "--clones", action="store_true", help="show non-null row clone sites for four-route players"
    )
    p.add_argument("--offsets", action="store_true", help="compare calls with the original process")
    for key in ("win", "android"):
        for suffix in ("", "-previous"):
            p.add_argument("--" + key + suffix, type=Path, action="append", default=[])
    args = p.parse_args()
    if args.offsets and (args.win_previous or args.android_previous):
        p.error("--offsets requires four-route players")
    count = 0
    seen = set()
    for key, paths in vars(args).items():
        if key in ("check", "clones", "offsets"):
            continue
        for path in paths:
            arm = key.startswith("android")
            eq(path.resolve() in seen, False, "repeated image path")
            seen.add(path.resolve())
            print(key, path.name)
            image = bodies(path, arm)
            positions = check(image, arm, key.endswith("previous"), args.clones)
            if args.offsets:
                offsets(arm, image[PROCESS][0][0], positions)
            count += 1
    if not count:
        p.error("supply at least one player")
    print("PASS", count, "players")


if __name__ == "__main__":
    main()
