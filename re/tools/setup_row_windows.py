#!/usr/bin/env python3
"""Static COFF/.pdata checks for the four Windows setup row paths.

Follow the first probed bucket and non-null Control handles. RVAs are
relative to ImageBase. No DLL code runs and no claims about frame timing.
"""

import argparse
from collections import Counter
import struct
import subprocess
from types import SimpleNamespace

from linux_history_contracts import CS, relative
from windows_pe_check import DEFAULT_DLL, IMAGE_BASE, load_dll

PROCESS = 0xDE640
CTRL = "graphwarrust::graphwar_setup_control::GraphwarSetupControl"
UPDATES = {0xD3400: "update_soldiers", 0xD2310: "update_name", 0xD2620: "update_rank"}
# Team, table offset, hit, empty, miss in populated table, then (soldiers, name, rank).
PATHS = (
    (1, 0x170, 0xDF115, 0xDF0A0, 0xDF144, (0xDF84E, 0xDF895, 0xDF8E3), (0xDF4D6, 0xDF51A, 0xDEF3C)),
    (2, 0x1A0, 0xDF045, 0xDEFD0, 0xDF074, (0xDF91D, 0xDF964, 0xDF9B2), (0xDF77F, 0xDF7C3, 0xDF814)),
)


def check(ok, detail):
    if not ok:
        raise AssertionError(detail)


def position(pe, op, file, line, col):
    addr, n, row, column = struct.unpack("<QQII", pe.read(relative(op), 24))
    check((row, column) == (line, col) and pe.read(addr - IMAGE_BASE, n) == file, hex(op.address))


def read(pe):
    symbols = {}
    for line in subprocess.check_output(
        ["nm", "-C", "--defined-only", DEFAULT_DLL], text=True
    ).splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[1] in ("T", "t"):
            symbols[int(parts[0], 16) - IMAGE_BASE] = parts[2]
    end = {a: b for a, b, _ in struct.iter_unpack("<III", pe.read(*pe.data_dirs[3]))}

    def body(addr):
        code = list(CS.disasm(pe.read(addr, end[addr] - addr), addr))
        check(code[-1].address + code[-1].size == end[addr], hex(addr))
        return code

    check(
        symbols[PROCESS]
        == f"<{CTRL} as godot_core::gen::classes::control::re_export::IControl>::process",
        "process",
    )
    check(symbols[0x1478E0].endswith("::RawGd<T>::check_rtti"), "row check")
    check(symbols[0x1CCB10].endswith("::GraphwarNodes::get_node_by_name"), "lookup")
    for addr, name in UPDATES.items():
        check(symbols[addr] == CTRL + "::" + name, name)
        code = body(addr)
        by_pc = {op.address: op for op in code}
        gets = [
            i
            for i, op in enumerate(code)
            if op.mnemonic == "call"
            and symbols.get(relative(op), "").endswith("::GraphwarModuleContainer::get_module")
        ]
        check(
            [code[k].address for k in gets]
            == {0xD3400: [0xD3471, 0xD34BB, 0xD350A], 0xD2310: [0xD2355], 0xD2620: [0xD266B]}[addr],
            name,
        )
        # Each lookup borrows +16, takes +24 and releases +16 on success.
        text = [i.mnemonic + " " + i.op_str for i in code]
        check("mov r14, r9" in text[: gets[0]], "borrow base")
        arg = "rbx" if name == "update_soldiers" else "rcx"
        check(f"lea {arg}, [r9 + 0x18]" in text[: gets[0]], "borrow payload")
        for n, k in enumerate(gets):
            reg = "r14" if n else "r9"
            check(f"mov qword ptr [{reg} + 0x10], rax" in text[k - 6 : k], "borrow")
            if arg == "rbx":
                check("mov rcx, rbx" in text[k - 2 : k], "soldier payload")
            check("dec qword ptr [r14 + 0x10]" in text[k + 1 : k + 5], "release")
            for branch, span, col in (
                ("jae", reversed(code[k - 10 : k]), 22),
                ("je", code[k + 1 : k + 4], 49),
            ):
                target = next(op.operands[0].imm for op in span if op.mnemonic == branch)
                position(pe, by_pc[target], b"src/graphwar_game_client.rs", 152, col)

    ops = body(PROCESS)
    check(
        Counter(relative(i) for i in ops if i.mnemonic == "call" and relative(i) in UPDATES)
        == Counter(dict.fromkeys(UPDATES, 4)),
        "row calls",
    )
    return symbols, {i.address: i for i in ops}


def path(ops, jumps):
    pc, choices, trace = 0xDEF98, set(jumps), []
    while pc not in (0xDEF41, 0xDEF46):
        check(len(trace) < 340, "loop")
        i = ops[pc]
        trace.append(i)
        if pc in choices or i.mnemonic == "jmp":
            choices.discard(pc)
            check(i.mnemonic in ("jmp", "je", "jne"), hex(pc))
            pc = i.operands[0].imm
        else:
            pc += i.size
    check(not choices, choices)
    return trace


def verify(pe, symbols, ops, positions=None):
    def at(a, txt):
        check(ops[a].mnemonic + " " + ops[a].op_str == txt, hex(a))

    for pc, text in (
        (0xDE746, "mov rcx, qword ptr [rdx + 0x1668]"),
        (0xDE74D, "mov qword ptr [rsp + 0x148], rcx"),
        (0xDE77B, "mov r12, qword ptr [rsp + 0x148]"),
        (0xDE7B6, "mov rcx, qword ptr [rdx + 0x16a0]"),
        (0xDE7BD, "mov qword ptr [rsp + 0x108], rcx"),
        (0xDE7F1, "cmp qword ptr [r12 + 0x200], 0"),
        (0xDE7FA, "mov qword ptr [rsp + 0x28], r12"),
        (0xDE852, "mov qword ptr [rsp + 0xf0], r13"),
        (0xDE950, "lea rax, [r13 + 0x170]"),
        (0xDE957, "mov qword ptr [rsp + 0x140], rax"),
        (0xDEB4A, "mov rax, qword ptr [rsp + 0xf0]"),
        (0xDEB52, "lea rcx, [rax + 0x1a0]"),
        (0xDEB59, "mov qword ptr [rsp + 0x138], rcx"),
        (0xDEDBC, "mov rbx, qword ptr [rsp + 0x108]"),
        (0xDEE90, "lea rcx, [rbx + 0x18]"),
        (0xDEE94, "mov qword ptr [rsp + 0xe0], rcx"),
        (0xDEF98, "mov r13d, dword ptr [rbx - 8]"),
        (0xDEFA4, "mov edx, r13d"),
        (0xDEFB0, "test al, al"),
        (0xDEFB2, "je 0xdf090"),
        (0xDEFBB, "cmp eax, 2"),
        (0xDEFBE, "je 0xdef46"),
    ):
        at(pc, text)
    check(symbols[relative(ops[0xDEFA7])].endswith("::GraphwarTeamManager::get_team"), "team")
    check([op.address for op in path(ops, [0xDEFBE]) if op.mnemonic == "call"] == [0xDEFA7], "absent")
    clones, logs = set(), []
    for team, table, hit, empty, miss, held, fresh in PATHS:
        for entry, sites in ((hit, held), (empty, fresh), (miss, fresh)):
            new = entry != hit
            jumps = [entry] + ([0xDEFB2] if team == 1 else [])
            if entry == miss:
                jumps.append(0xDF0F9 if team == 1 else 0xDF029)
            route = path(ops, jumps)
            calls = {i: relative(op) for i, op in enumerate(route) if op.mnemonic == "call"}
            seq = [op.mnemonic + " " + op.op_str for op in route]
            check("mov r14, qword ptr [rsp + 0xf0]" in seq, "self")
            check(f"cmp qword ptr [r14 + {table + 24:#x}], 0" in seq, "team length")
            if entry != empty:
                check(f"mov rcx, qword ptr [r14 + {table:#x}]" in seq, "table")
            trio = [k for k, v in calls.items() if v in UPDATES]
            check(
                tuple(route[k].address for k in trio) == sites
                and [calls[k] for k in trio] == list(UPDATES),
                "trio",
            )
            start = (
                next(i for i, v in calls.items() if v == 0x150AE0)
                if new
                else seq.index("lea rcx, [rcx + r11*8]")
            )
            copies = [k for k, v in calls.items() if k > start and v == 0x1478E0]
            clones.update(route[k].address for k in copies)
            if new:
                [k] = [k for k, v in calls.items() if v == 0x1CCB10]
                check(
                    pe.read(relative(route[k - 1]), 14) == f"Team{team}Container".encode(), "container"
                )
                check(seq[k + 2].startswith("jne "), "unwrap edge")
                loc = route[k + 2].operands[0].imm
                position(
                    pe, ops[loc], b"src/graphwar_setup_control.rs", 144 if team == 1 else 161, 149
                )
                check(
                    symbols[relative(ops[loc + ops[loc].size])] == "core::option::unwrap_failed",
                    "failure",
                )
                check(seq[start + 1 : start + 3] == ["mov rbx, rax", "mov r14, rdx"], "new row")
                [insert] = [k for k, v in calls.items() if symbols[v].endswith("::insert")]
                slot = 0x140 if team == 1 else 0x138
                check(
                    seq[insert - 2 : insert]
                    == [f"mov rdx, qword ptr [rsp + {slot:#x}]", "mov r8d, r13d"],
                    "insert",
                )
                prefixes = ["lea rcx, [rsp + 0x80]"] * 6
                expected = ["instantiate_as", "add_child_full", "insert", "connect_entry_buttons"]
            else:
                check(
                    seq[start + 1] == "mov rbx, qword ptr [rcx - 0x10]"
                    and seq[start + 4] == "mov r14, qword ptr [rcx - 8]",
                    "bucket",
                )
                check("cmp r10d, dword ptr [rcx + r11*8 - 0x18]" in seq, "key")
                prefixes = ["add rcx, -0x10"] + ["lea rcx, [rsp + 0x30]"] * 3
                expected = []
            names = [symbols[v].rsplit("::", 1)[-1] for v in calls.values()]
            check(
                [
                    n
                    for n in names
                    if n in ("instantiate_as", "add_child_full", "insert", "connect_entry_buttons")
                    or n in UPDATES.values()
                ]
                == expected + list(UPDATES.values()),
                "setup",
            )
            check(
                len(prefixes) == len(copies)
                and all(a in seq[k - 3 : k] for a, k in zip(prefixes, copies)),
                "clones",
            )
            for ix, k in enumerate(trio):
                args = ["mov rax, qword ptr [rsp + 0x28]", "mov r9, qword ptr [rax + 0x240]"]
                if ix != 1:
                    args += ["mov rax, qword ptr [rsp + 0xe0]", "mov qword ptr [rsp + 0x20], rax"]
                args += ["mov ecx, r13d"]
                if not new and ix == 0:
                    args += ["mov rdx, rbx", "mov r8, r14"]
                else:
                    args = (
                        ["mov r8, r14", "mov rdx, rbx"]
                        + (["jmp 0xdef20"] if k == trio[-1] and sites[-1] == 0xDEF3C else [])
                        + args
                    )
                check(seq[k - len(args) : k] == args, ("arguments", hex(route[k].address)))
            if entry != miss:
                if positions is not None:
                    positions[team, new] = (sites, [route[k].address for k in copies])
                logs.append((team, "new" if new else "kept", [hex(i) for i in sites]))
    check(len(clones) == 20, "clones")
    return logs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    pe = load_dll(DEFAULT_DLL)
    symbols, ops = read(pe)
    print("Windows 2.0.60", pe.sha256, "process", hex(PROCESS))
    for team, kind, sites in verify(pe, symbols, ops):
        print(team, kind, *sites)
    if args.negative:
        # Substitute one isolated instruction in the decoded view only.
        for site, other in [
            (0xDF2E7, 0xDF590),
            (0xDF4BF, 0xDF4C6),
            (0xDF553, 0xDF819),
            (0xDF845, 0xDF848),
            (0xDF8DB, 0xDF4C6),
            (0xDF8B0, 0xDF4A0),
            (0xDF439, 0xDF6E2),
        ]:
            tmp = ops.copy()
            op = ops[other]
            # Keep the original instruction boundaries when changing observations.

            tmp[site] = SimpleNamespace(
                address=site,
                size=ops[site].size,
                mnemonic=op.mnemonic,
                op_str=op.op_str,
                operands=op.operands,
                disp=op.disp + other + op.size - site - ops[site].size,
            )
            try:
                verify(pe, symbols, tmp)
            except AssertionError as exc:
                print("rejected", hex(site), exc)
            else:
                raise AssertionError(hex(site))
    print("PASS four routes, both miss cases, absent team, 20 row checks")


if __name__ == "__main__":
    main()
