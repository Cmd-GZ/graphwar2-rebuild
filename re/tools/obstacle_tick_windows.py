#!/usr/bin/env python3
"""Read GNU Windows x64 obstacle tick keys from COFF and .pdata, without running a DLL."""

import argparse
from hashlib import sha256
from pathlib import Path
import re
from struct import iter_unpack, unpack_from
import subprocess

from linux_history_contracts import CS, normalized, relative
from windows_codegen import CARGO, REV, RUSTC, check
from windows_pe_check import DEFAULT_DLL, IMAGE_BASE, load_dll

OWNER = "::graphwar_obstacle_manager::GraphwarObstacleManager::"
HASH = "core::hash::BuildHasher::hash_one"
REMOVE = "hashbrown::raw::RawTable<T,A>::remove_entry"
WRITE = "<core::hash::sip::Hasher<S> as core::hash::Hasher>::write"


def identity(pe):
    data = pe.data
    (header,) = unpack_from("<I", data, 0x3C)
    check(
        data[header : header + 6] == b"PE\0\0\x64\x86" and pe.image_base == IMAGE_BASE,
        "PE x64",
    )
    check(unpack_from("<H", data, header + 22)[0] & 0x2000, "DLL")
    check(
        CARGO in data and {s for s, _ in re.findall(RUSTC, data)} == {REV.encode()},
        "GNU rustc 1.96",
    )
    # Equal identities mean the entire file matches except possibly TimeDateStamp.
    return sha256(data[: header + 8] + data[header + 12 :]).digest()


def check_keys(at, previous):
    if previous:
        key = {
            0x18: "mov rdi, rdx",
            0x28: "add rdi, 8",
            0x2C: "lea rbx, [rcx + 0x20]",
            0x34: "mov rdx, rdi",
            0x41: "mov rdx, rbx",
            0x44: "mov r8, rax",
            0x47: "mov r9, rdi",
        }
    else:
        key = {
            0x25: "mov eax, dword ptr [rdx + 8]",
            0x28: "mov dword ptr [rsp + 0x2c], eax",
            0x2C: "lea rdi, [rcx + 0x20]",
            0x34: "lea rbx, [rsp + 0x2c]",
            0x39: "mov rdx, rbx",
            0x46: "mov rdx, rdi",
            0x49: "mov r8, rax",
            0x4C: "mov r9, rbx",
        }
    key.update({0xF: "cmp rax, qword ptr [rdx]", 0x30: "add rcx, 0x40"})
    for off, op in key.items():
        check(at.get(off) == op, (hex(off), op))


def compare_handler(ref, player):
    # Replace the differing argument loads, then account for the four crossing branches.
    check((len(ref), len(player)) == (282, 273), "handler size")
    adjusted = bytearray(player[:0x80] + ref[0x80:0x9A] + player[0x91:])
    for pos, delta in [(0x14, 9), (0x5D, 9), (0x6C, 9), (0xAD, -9)]:
        adjusted[pos] += delta
    check(adjusted == ref, "other callback changes")


def inspect(path, previous=False, reference=False):
    pe = load_dll(path, expect_sha=reference)
    ident = identity(pe)
    names = {}
    for line in subprocess.check_output(
        ["nm", "-C", "--defined-only", path], text=True
    ).splitlines():
        col = line.split(None, 2)
        if len(col) == 3 and col[1] in ("t", "T"):
            names.setdefault(int(col[0], 16), set()).add(col[2])
    check(pe.data == path.read_bytes(), "input changed")
    prefix = ("graphwarrust" if reference else "gw2_rebuild") + OWNER
    [pc] = [a for a, row in names.items() if prefix + "handle_tick_event" in row]
    sizes = {
        IMAGE_BASE + a: b - a
        for a, b, _ in iter_unpack("<III", pe.read(*pe.data_dirs[3]))
    }

    def read(a, n):
        return pe.read(a - IMAGE_BASE, n)

    def instructions(a, size):
        check(sizes[a] == size, ".pdata length")
        ops = list(CS.disasm(read(a, size), a))
        check(sum(i.size for i in ops) == size, "partial decode")
        return {i.address - a: i for i in ops}

    op = instructions(pc, 282 if reference else 285 if previous else 273)
    at = {k: i.mnemonic + " " + i.op_str for k, i in op.items()}
    check_keys(at, previous)
    calls = [(k, relative(i)) for k, i in op.items() if i.mnemonic == "call"]
    [(h, hp), (r, rp), (d, dp)] = calls[:3]
    check((h, r) == ((0x37, 0x4A) if previous else (0x3C, 0x4F)), "call sites")
    check(HASH in names[hp] and REMOVE in names[rp], "table operations")
    check(
        d == (0xA0 if reference else 0x97) and prefix + "destroy_obstacle" in names[dp],
        "circle",
    )
    if reference:
        check(
            (pc, hp, rp, dp) == (0x180104050, 0x1800664F0, 0x180088670, 0x180103E50),
            "reference VA",
        )
    free = "__rustc::__rust_dealloc"
    cleanup = ["core::panicking::panic", free, "_Unwind_Resume"]
    if previous:
        check(
            free in names[op[0xC8].operands[0].imm] and op[0xC8].mnemonic == "jmp",
            "free tail",
        )
    else:
        cleanup.insert(0, free)
    check(
        all(
            sym in names[dest]
            for (_, dest), sym in zip(calls[3:], cleanup, strict=True)
        ),
        "cleanup calls",
    )
    [message] = [
        relative(i)
        for i in op.values()
        if i.mnemonic == "lea" and i.op_str.startswith("rcx, [rip ")
    ]
    check(read(message, 14) == b"explicit panic", "panic message")
    [loc] = [
        relative(i)
        for i in op.values()
        if i.mnemonic == "lea" and i.op_str.startswith("r8, [rip ")
    ]
    address, n, line, column = unpack_from("<QQII", read(loc, 24))
    check(read(address, n) == b"src/graphwar_obstacle_manager.rs", "panic location")
    if reference:
        check((line, column) == (295, 18), "reference location")
    equip = [at[o] for o in op if 0x80 <= o < d - 6]
    if reference:
        expected = [
            "mov rax, qword ptr [rdi + r12 + 0x10]",
            "mov qword ptr [rsp + 0x40], rax",
            "movups xmm0, xmmword ptr [rdi + r12]",
            "movaps xmmword ptr [rsp + 0x30], xmm0",
            "movsd xmm2, qword ptr [rsp + 0x40]",
        ]
    else:
        expected = [
            "movsd xmm2, qword ptr [rdi + r12 + 0x10]",
            "movups xmm0, xmmword ptr [rdi + r12]",
            f"movaps xmmword ptr [rsp + {0x20 if previous else 0x30:#x}], xmm0",
        ]
    check(equip == expected, "circle argument loads")

    hcode = instructions(hp, 341)
    rcode = instructions(rp, 300)
    check(
        hcode[0x47].mnemonic == "mov" and hcode[0x47].op_str == "eax, dword ptr [rdx]",
        "hash key read",
    )
    check(
        rcode[0x29].mnemonic == "mov" and rcode[0x29].op_str == "r9d, dword ptr [r9]",
        "remove key read",
    )
    check(
        rcode[0x63].mnemonic == "cmp"
        and rcode[0x63].op_str == "r9d, dword ptr [rdi - 0x20]",
        "match",
    )
    check(WRITE in names[relative(hcode[0x5D])], "hash write")
    hasher = bytearray(read(hp, 341))
    check(
        [o for o, i in hcode.items() if relative(i) is not None] == [0xD, 0x1A, 0x5D],
        "hash references",
    )
    # The two RIP-relative pxor operands have disp32 at +4. Use the actual
    # encoding width even on Capstone releases that report disp_size = 2.
    constants = []
    for off in (0xD, 0x1A):
        i = hcode[off]
        check(
            i.mnemonic == "pxor" and i.size == 8 and i.disp_offset == 4,
            "constant operand",
        )
        constants.append(read(relative(i), 16))
        hasher[off + 4 : off + 8] = bytes(4)
    hasher[0x5E:0x62] = bytes(4)
    helpers = bytes(hasher), constants, read(rp, 300)
    print(
        path.name,
        pe.sha256,
        "callback, key reads",
        hex(pc),
        hex(hp + 0x47),
        hex(rp + 0x29),
        "event" if previous else "stack",
        "location",
        line,
        column,
    )
    return ident, normalized(op.values()), helpers, at, pe.sha256


def distinct(items):
    check(len(set(items)) == len(items), "duplicate image")


def controls(ref, current, prior):
    bad = bytearray(current[1])
    bad[0x39] ^= 1
    pe = load_dll(DEFAULT_DLL)
    header = unpack_from("<I", pe.data, 0x3C)[0]
    pe.data = bytearray(pe.data)
    pe.data[header + 4 : header + 6] = b"\x64\xaa"
    cases = [
        (identity, (pe,)),
        (check_keys, (current[3], True)),
        (check_keys, (prior[3], False)),
        (check_keys, ({**current[3], 0x28: "mov dword ptr [rsp + 0x28], eax"}, False)),
        (check_keys, ({**current[3], 0x4C: "mov r9, rdi"}, False)),
        (compare_handler, (ref[1], bad)),
        (distinct, ([ref[0], current[0], current[0]],)),
    ]
    for fn, args in cases:
        try:
            fn(*args)
        except ValueError:
            continue
        raise ValueError("accepted mutation")
    print("rejected", len(cases), "mutations")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--player", type=Path, required=True)
    p.add_argument("--previous", type=Path, required=True)
    p.add_argument("--repeat", type=Path)
    args = p.parse_args()
    ref = inspect(DEFAULT_DLL, reference=True)
    current = inspect(args.player)
    prior = inspect(args.previous, previous=True)
    distinct([ref[0], current[0], prior[0]])
    compare_handler(ref[1], current[1])
    check(ref[2] == current[2] == prior[2], "key helpers changed")
    if args.repeat:
        copy = inspect(args.repeat)
        check(
            copy[:4] == current[:4] and copy[4] != current[4],
            "expected a separate timestamp-only repeat",
        )
    if args.negative:
        controls(ref, current, prior)
    print("PASS Windows x64 TickEvent key source and two key reads")


if __name__ == "__main__":
    main()
