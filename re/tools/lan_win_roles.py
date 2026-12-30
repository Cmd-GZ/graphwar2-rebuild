#!/usr/bin/env python3
"""Match the named Windows LAN retain call and its two Instant operands.

--player expects a direct, captureless call, --capture passes a borrowed
clock function in the closure, --previous uses duration_since at both sites.
All player arguments expect unstripped x86-64 MinGW DLLs. No DLL is loaded.
"""

import argparse
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from
import subprocess

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from win_names import PE
from windows_pe_check import DEFAULT_DLL, IMAGE_BASE, ORIGINAL_SHA256

HIST = "05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540"
LAN = "graphwarrust::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6"
MAP = "hashbrown::map::HashMap<K,V,S,A>"
SUB = "<std::time::Instant as core::ops::arith::Sub>::sub"
CONTROL = "core::ptr::drop_in_place<graphwarrust::graphwar_game_server::GraphwarGameServer::start::{{closure}}>"
CS = Cs(CS_ARCH_X86, CS_MODE_64)


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def build_id(path):
    # A replay of the same MinGW link can change the COFF timestamp.
    image = bytearray(path.read_bytes())
    pe = unpack_from("<I", image, 0x3C)[0]
    check(
        image[:2] == b"MZ"
        and image[pe : pe + 4] == b"PE\0\0"
        and pe + 24 <= len(image),
        "PE signature",
    )
    image[pe + 8 : pe + 12] = bytes(4)
    return sha256(image).digest()


def audit(old, negative, player=None, mode=None, target=None):
    path = player or (
        DEFAULT_DLL.with_name("graphwarrust-early2026.dll") if old else DEFAULT_DLL
    )
    pe = PE(path)
    check(pe.machine == 0x8664 and pe.image_base == IMAGE_BASE, "PE")
    if player:
        check(
            sha256(pe.data).hexdigest() not in (ORIGINAL_SHA256, HIST),
            "reference as player",
        )
    else:
        check(
            sha256(pe.data).hexdigest() == (HIST if old else ORIGINAL_SHA256), "SHA256"
        )
    crate = "gw2_rebuild" if player else "graphwarrust"
    ends = dict(pe.pdata_funcs())
    names = defaultdict(set)
    for line in subprocess.check_output(
        ["nm", "-nC", "--defined-only", path.resolve()], text=True
    ).splitlines():
        col = line.split(None, 2)
        if len(col) == 3 and col[1] in ("T", "t"):
            names[int(col[0], 16) - IMAGE_BASE].add(col[2])

    def find(name):
        return [pc for pc, ns in names.items() if name in ns]

    def unique(name):
        (pc,) = find(name)
        check(names[pc] == {name}, f"alias at {pc:#x}")
        return pc

    parent = unique(LAN.replace("graphwarrust", crate) + "::process")
    instant = "std::time::Instant::" if old else "<std::time::Instant>::"
    now, sub = unique(instant + "now"), unique(SUB)
    checked, elapsed = (
        unique(instant + "checked_duration_since"),
        unique(instant + "elapsed"),
    )
    release = unique("__rust_dealloc" if old else "__rustc::__rust_dealloc")
    (alias,) = find(instant + "duration_since")
    check(
        names[alias]
        == {instant + n for n in ("duration_since", "saturating_duration_since")},
        "aliases",
    )
    if not player:
        check(
            find(CONTROL)
            and not any(LAN + "::process::" in n for ns in names.values() for n in ns),
            "closure name control",
        )
    instances = find(MAP + "::retain")
    site, retain = (0x7E5B4, 0x6B3E0) if old else (0x1914A4, 0xFA400)
    if player:
        # Resolve the specialization from the unique direct call, not symbol order.
        parent_code = list(
            CS.disasm_lite(pe.read(IMAGE_BASE + parent, ends[parent] - parent), parent)
        )
        ((site, retain),) = [
            (a, int(o, 0))
            for a, _, m, o in parent_code
            if m == "call" and o.startswith("0x") and int(o, 0) in instances
        ]
    else:
        check(len(instances) == 17, "retain count")
    check(names[retain] == {MAP + "::retain"}, "retain name")
    check(
        not any(retain < pc < ends[retain] for pc in names.keys() | ends.keys()),
        "interior entry",
    )

    def read(start, patch):
        buf = bytearray(pe.read(IMAGE_BASE + start, ends[start] - start))
        for pc, data in patch.items():
            if start <= pc < ends[start]:
                buf[pc - start : pc - start + len(data)] = data
        ops = list(CS.disasm_lite(bytes(buf), start))
        check(
            ops and sum(z for _, z, _, _ in ops) == len(buf), "incomplete disassembly"
        )
        return {a: (m + " " + o).strip() for a, _, m, o in ops}

    def match(code, start, label, *expected):
        i = list(code).index(start)
        check(tuple(code.values())[i : i + len(expected)] == expected, label)

    def call(pc):
        return f"call {pc:#x}"

    retain_calls = {call(i) for i in instances}
    insert_calls = {call(i) for i in find(MAP + "::insert")}
    match(
        read(sub, {}),
        sub + 0x1B,
        "Sub saturation",
        call(checked),
        "xor ecx, ecx",
        "cmp edx, 0x3b9aca00",
        "cmove edx, ecx",
        "cmove rax, rcx",
    )
    clock, diff, ttl = (
        (0x6B495, 0x6B4A3, 0x6B4A8) if old else (0xFA4B3, 0xFA4C1, 0xFA4C6)
    )
    again, select, done = (
        (0x6B440, 0x6B47E, 0x6B57C) if old else (0xFA460, 0xFA49C, 0xFA587)
    )
    due, skip = (0x7E5C2, 0x7E732) if old else (0x1914B4, 0x19164E)
    write = 0x7E70F if old else 0x19162B
    bucket = "rbp" if old else "r12"

    # Ignore only three rel32 operands, after checking all three symbols.
    def retain_bytes():
        raw = bytearray(pe.read(IMAGE_BASE + retain, ends[retain] - retain))
        calls = [
            (a, op) for a, op in read(retain, {}).items() if op.startswith("call ")
        ]
        check(
            [op for _, op in calls] == [call(now), call(sub), call(release)],
            "retain calls",
        )
        for pc, _ in calls:
            offset = pc - retain
            check(raw[offset] == 0xE8, "retain opcode")
            raw[offset + 1 : offset + 5] = bytes(4)
        return raw

    if player:
        p, r = read(parent, {}), read(retain, {})
        capture = mode != "player"
        before = mode == "previous"
        expected = alias if before else sub
        slot = list(p).index(site)
        setup = list(p.values())[slot - 1 - int(capture) : slot]
        check(setup[0] == "lea rcx, [rsi + 0x78]", "map argument")
        if capture:
            check(setup[1].startswith("lea rdx, [rsp + "), "borrowed closure")
        check(
            [op for op in r.values() if op.startswith("call ")]
            == [call(now), call(expected), call(release)],
            "retain player clock",
        )
        (stamp,) = [a for a, op in r.items() if op == call(expected)]
        match(
            r,
            stamp + 5,
            "TTL",
            "cmp rax, 0xa",
            f"jb {retain + (0x70 if before else 0x60):#x}",
        )
        (due, write) = [a for a, op in p.items() if op == call(now) and a > site]
        (diff,) = [a for a, op in p.items() if op == call(expected) and due < a < write]
        print(
            f"{mode} {path.name} process={parent:#x} site={site:#x} retain={retain:#x} bytes={ends[retain] - retain} clock={stamp:#x}/{diff:#x}"
        )
        if before:
            check(
                ends[retain] - retain == 439 and diff == due + 30, "borrowed receiver"
            )
            return
        check(retain_bytes() == target, "different retain body")
        check(diff == due + 16, "value receiver")
        skip = write + 0x23
        again, select, done = retain + 0x60, retain + 0x9C, retain + 0x187
        clock, diff, ttl = retain + 0xB3, retain + 0xC1, retain + 0xC6

    serialize = unique(
        f"{crate}::graphwar_game_info::_::<impl serde::ser::Serialize for "
        f"{crate}::graphwar_game_info::GameInfo>::serialize"
    )

    def verify(patch):
        p, r = read(parent, patch), read(retain, patch)
        check(
            [(a, op) for a, op in p.items() if op in retain_calls]
            == [(site, call(retain))],
            "retain edge",
        )
        if mode != "capture":
            match(p, site - 4, "map", "lea rcx, [rsi + 0x78]", call(retain))
        (insert,) = [a for a, op in p.items() if op in insert_calls]
        match(
            p,
            insert - 0x22,
            "stamp",
            "mov qword ptr [rsp + 0x70], rax",
            "mov dword ptr [rsp + 0x78], edx",
            "lea rdx, [rsi + 0x78]",
        )
        check(p[parent + 0x13] == "mov rsi, rcx" and insert < site, "parent order")
        check(
            [a for a, op in p.items() if op == call(now) and site < a] == [due, write],
            "broadcast times",
        )
        check(
            [a for a, op in p.items() if op == call(serialize)]
            == [0x7E645 if old else site + 0x8B],
            "serialize",
        )
        match(
            p,
            write,
            "broadcast stamp",
            call(now),
            "mov qword ptr [rsi + 0x48], rax",
            "mov dword ptr [rsi + 0x50], edx",
        )
        drops = find(f"core::ptr::drop_in_place<{crate}::time_probe::TimeProbe>")
        check(p[skip + 8] in {call(x) for x in drops}, "skip to cleanup")
        if not player:
            drop_probe = 0x76030 if old else 0x1A2540
            check(
                p[skip + 8] == call(drop_probe) and len(names[drop_probe]) == 1, "probe"
            )
        empty = (
            ("mov r14, qword ptr [rcx + 0x18]", "test r14, r14")
            if old
            else (
                "mov rax, qword ptr [rcx + 0x18]",
                "mov qword ptr [rsp + 0x20], rax",
                "test rax, rax",
            )
        )
        match(r, retain + 0x16, "empty", *empty, f"je {done:#x}")
        match(
            r,
            again,
            "next",
            "lea eax, [rsi - 1]",
            "and eax, esi",
            "dec r14",
            f"je {done:#x}",
            "test ax, ax",
            f"jne {select:#x}",
        )
        match(
            r,
            select,
            "per bucket",
            "mov esi, eax",
            "tzcnt eax, esi",
            "neg rax",
            f"imul {bucket}, rax, 0x78",
            f"mov rdi, qword ptr [r15 + {bucket} - 0x10]",
            f"mov ebx, dword ptr [r15 + {bucket} - 8]",
            call(now),
            "mov rcx, rax",
            "mov r8, rdi",
            "mov r9d, ebx",
            call(sub),
        )
        match(r, ttl, "TTL", "cmp rax, 0xa", f"jb {again:#x}", f"add {bucket}, r15")
        check(
            [op for op in r.values() if op.startswith("call ")]
            == [call(now), call(sub), call(release)],
            "extra calls",
        )
        table, val, count, ptr = (
            ("rdx", "r8b", "0x30", "r12") if old else ("rbp", "dl", "0x20", "r8")
        )
        match(
            r,
            0x6B540 if old else retain + 0x14B,
            "delete",
            f"mov byte ptr [{table} + rax], {val}",
            f"mov byte ptr [{table} + rcx + 0x10], {val}",
            f"mov rax, qword ptr [rsp + {count}]",
            "dec rax",
            f"mov qword ptr [rsp + {count}], rax",
            f"mov qword ptr [{ptr} + 0x18], rax",
            f"mov rdx, qword ptr [{bucket} - 0x58]",
            "test rdx, rdx",
            f"je {again:#x}",
            f"mov rcx, qword ptr [{bucket} - 0x50]",
            "mov r8d, 1",
            call(release),
            f"jmp {again:#x}",
        )
        match(
            p,
            due,
            "broadcast clock",
            call(now),
            "mov r8, qword ptr [rsi + 0x48]",
            "mov r9d, dword ptr [rsi + 0x50]",
            "mov rcx, rax",
            call(sub),
        )
        if old:
            match(
                p,
                site + 5,
                "room guard",
                "cmp qword ptr [rsi], r12",
                f"je {skip:#x}",
                call(now),
            )
            match(
                p,
                due + 21,
                "period",
                "xor ecx, ecx",
                "test edx, edx",
                "setne cl",
                "xor edx, edx",
                "cmp rax, 2",
                "setae dl",
                "cmp rax, 1",
                "cmovne ecx, edx",
                "cmp cl, 1",
                f"jne {skip:#x}",
            )
        else:
            match(
                p,
                site + 5,
                "room guard",
                "xor eax, eax",
                "cmp rax, qword ptr [rsi]",
                f"jo {skip:#x}",
                call(now),
            )
            match(
                p,
                due + 21,
                "period",
                "test rax, rax",
                f"je {skip:#x}",
                "cmp rax, 1",
                f"jne {site + 0x3C:#x}",
                "test edx, edx",
                f"je {skip:#x}",
            )

    verify({})
    if player:
        print(
            f"Matched {len(target)} retain bytes excluding three named rel32 operands, gate and write"
        )
        return
    print(
        f"{path.name} process={parent:#x} call={site:#x} retain=[{retain:#x},{ends[retain]:#x}) "
        f"now={now:#x} Sub={sub:#x} duration aliases={alias:#x} elapsed={elapsed:#x}"
    )
    print(
        f"retain now/Sub={clock:#x}/{diff:#x}, keep secs < 10, broadcast now/Sub={due:#x}/{due + 16:#x}, > 1s"
    )
    if negative:

        def redirect(pc, target):
            return pack("<Bi", 0xE8, target - pc - 5)

        cases = [
            (site, redirect(site, instances[0]), "retain edge"),
            (clock, redirect(clock, elapsed), "per bucket"),
            (diff, redirect(diff, alias), "per bucket"),
            (ttl + 3, b"\x0b", "TTL"),
            (ttl + 4, b"\x76", "TTL"),
            (due + 16, redirect(due + 16, alias), "broadcast clock"),
            (0x7E5DC if old else 0x1914DB, b"\x94" if old else b"\x85", "period"),
        ]
        for pc, data, expected in cases:
            try:
                verify({pc: data})
            except ValueError as err:
                check(str(err) == expected, f"{pc:#x} wrong rejection: {err}")
            else:
                raise AssertionError(f"{pc:#x} accepted bad {expected}")
        print(f"Rejected {len(cases)} in-memory changes.")
    if not old:
        return retain_bytes()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--negative", action="store_true")
    for mode in ("player", "capture", "previous"):
        parser.add_argument("--" + mode, type=Path, action="append", default=[])
    args = parser.parse_args()
    ref = audit(False, args.negative)
    seen = {build_id(DEFAULT_DLL)}
    for mode in ("player", "capture", "previous"):
        for path in getattr(args, mode):
            digest = build_id(path)
            check(digest not in seen, "duplicate input")
            seen.add(digest)
            audit(False, False, path, mode, ref)
    if len(seen) == 1:
        print("Player comparison NOT RUN")
    if args.history:
        audit(True, args.negative)
    else:
        print("2.0.50 comparison NOT RUN")
