#!/usr/bin/env python3
"""Check the Rust 1.96 Android NDK/API matrix, then replay F1-F7 per libm.

Pass API 24 (4 KiB) before API 29 (16 KiB) for each NDK. Link differences
are observations. Use android_math_pair.py --pair for a same-layout claim.
"""

import argparse
from dataclasses import dataclass, replace
from itertools import combinations
from pathlib import Path
import struct

import android_math_addresses as addresses
import android_math_pair as am
from android_math_pair import check, sha


# Complete .comment digests include Rust, Clang and LLD, order and NUL padding.
BETA = b"r27-beta2"
STABLE = b"r27c"
NDK = {
    BETA: (
        b"11902837",
        "32b628b5a756635e0f78db8dda6dbaef4ff93f721c7bf7b07c2bf74f2fa57866",
    ),
    STABLE: (
        b"12479018",
        "3fd5760f8cd0d986ac7451d63eaaafed1484acf6f7d8276900049dd5f251de18",
    ),
}
ELF_HEADER = struct.pack("<16sHHI", b"\x7fELF\x02\x01\x01", 3, 183, 1)
TARGET_PATHS = (
    "math_function::MathFunction::evaluate_token",
    "math_function::MathFunction::evaluate_recursive",
    "graphwar_shot_calculator::GraphwarShotCalculator::calculate_function",
)
ROLES = (
    ("original", BETA, 29),
    ("beta24", BETA, 24),
    ("beta29", BETA, 29),
    ("r27c24", STABLE, 24),
    ("r27c29", STABLE, 29),
)


@dataclass(frozen=True)
class Identity:
    digest: str
    header: bytes
    comment: bytes
    note: bytes
    align: tuple
    targets: tuple


def section(vm, name):
    h = vm.secmap[name]
    start, size = h["off"], h["size"]
    check(h["type"] != 8 and start + size <= len(vm.data), "file section", name)
    return vm.data[start : start + size]


def identity(vm):
    check(len(vm.secmap) == len(vm.secs), "duplicate section name")
    for name, kind, flags in (
        (".note.android.ident", 7, 2),
        (".comment", 1, 48),
        (".text", 1, 6),
    ):
        h = vm.secmap[name]
        check((h["type"], h["flags"]) == (kind, flags), "section type and flags", name)
    text = section(vm, ".text")
    for name, (address, size) in vm.entry.items():
        start = address - vm.secmap[".text"]["va"]
        check(
            0 <= start and size > 0 and start + size <= len(text), "symbol range", name
        )
        check(
            vm.rd(address, size) == text[start : start + size],
            "loaded symbol bytes",
            name,
        )
    check([p["flags"] for p in vm.phdrs] == [4, 5, 6, 6], "PT_LOAD flags")
    for p in vm.phdrs:
        check(p["align"] and (p["va"] - p["off"]) % p["align"] == 0, "PT_LOAD offset")
    return Identity(
        sha(vm.data),
        vm.data[:24],
        section(vm, ".comment"),
        section(vm, ".note.android.ident"),
        tuple(p["align"] for p in vm.phdrs),
        tuple(vm.target_names[k] for k in am.TARGETS),
    )


def validate(ids):
    check(len(ids) == len(ROLES), "role count")
    check(ids[0].digest == am.wd.GAME, "reference")
    check(len({s.digest for s in ids}) == len(ids), "duplicate image")
    for (role, ndk, api), s in zip(ROLES, ids):
        # ELF64, little endian, System V, ET_DYN, EM_AARCH64, EV_CURRENT.
        check(s.header == ELF_HEADER, "ELF identity", role)
        crate = "graphwarrust" if role == "original" else "gw2_rebuild"
        check(
            s.targets == tuple(f"{crate}::{k}" for k in TARGET_PATHS),
            "target owners",
            role,
        )
        build, comment_sha = NDK[ndk]
        check(sha(s.comment) == comment_sha, ".comment", role)
        note = struct.pack("<III8sI64s64s", 8, 132, 1, b"Android", api, ndk, build)
        check(s.note == note, ".note.android.ident", role)
        check(
            s.align == ((4096 if api == 24 else 16384),) * 4, "PT_LOAD alignment", role
        )


def negatives(ids):
    count = 0

    def reject(changed, cause):
        nonlocal count
        try:
            validate(changed)
        except ValueError as exc:
            check(exc.args[0][0] == cause, "wrong negative result", cause, exc)
            count += 1
            return
        raise ValueError(("negative control accepted", cause))

    for i, j in combinations(range(1, len(ids)), 2):
        swapped = ids.copy()
        swapped[i], swapped[j] = swapped[j], swapped[i]
        reject(
            swapped, ".comment" if ROLES[i][1] != ROLES[j][1] else ".note.android.ident"
        )
    s = ids[1]
    cases = (
        (replace(s, digest=ids[2].digest), "duplicate image"),
        (replace(s, header=s.header[:18] + b"\x3e" + s.header[19:]), "ELF identity"),
        (replace(s, comment=s.comment + b"\0"), ".comment"),
        (
            replace(s, note=s.note.replace(b"11902837", b"11902838")),
            ".note.android.ident",
        ),
        (replace(s, note=s.note[:-1] + b"X"), ".note.android.ident"),
        (replace(s, align=(16384, *s.align[1:])), "PT_LOAD alignment"),
    )
    for changed, cause in cases:
        reject([ids[0], changed, *ids[2:]], cause)
    # beta29 has the same toolchain metadata as the original.
    reject([ids[2], ids[1], ids[0], *ids[3:]], "reference")
    reject(
        [*ids[:2], replace(ids[2], targets=ids[0].targets), *ids[3:]], "target owners"
    )
    check(count == 14, "toolchain controls", count)
    print("Rejected", count, "toolchain controls")


def needed(vm):
    names = section(vm, ".dynstr")
    libs = []
    for tag, value in struct.iter_unpack("<qQ", section(vm, ".dynamic")):
        if tag == 0:
            return libs
        if tag == 1:
            libs.append(names[value : names.index(b"\0", value)].decode())
    raise ValueError("missing DT_NULL")


# Offsets apply to the pinned Rust 1.96.0 no-video player. Other builds can
# still run the math matrix without claiming this particular link difference.
LITERALS = {"evaluate_token": (200, 0xB0), "evaluate_recursive": (600, 0x23C)}


def literal(vm, name):
    size, at = LITERALS[name]
    base, n = vm.entry[name]
    check(n == size, "function size", name)
    code = bytearray(vm.rd(base, n))
    va = addresses.operand(code, base, at, 0)
    data = addresses.readonly(vm, va, len(addresses.FORMAT))
    check(data == addresses.FORMAT, "format", name)
    # Ignore only this validated ADD X0, X0, #imm12 operand.
    word = addresses.word(code, at)
    struct.pack_into("<I", code, at, word & ~addresses.OFFSET_BITS)
    return va, code


def explain(a, b, *, report=True):
    check(a.phdrs == b.phdrs and a.entry == b.entry, "candidate layout")
    start, size = a.entry["calculate_function"]
    check(size == 1084 and a.rd(start, size) == b.rd(start, size), "trajectory")
    for name, (_, at) in LITERALS.items():
        x, left = literal(a, name)
        y, right = literal(b, name)
        check(left == right and x != y, "expected only format ADD to change", name)
        if report:
            print(
                a.label,
                b.label,
                name,
                "only format ADD at",
                hex(at),
                "targets",
                hex(x),
                hex(y),
            )


def explain_negatives(a, b):
    start, _ = b.entry["evaluate_recursive"]
    _, at = LITERALS["evaluate_recursive"]
    target, _ = literal(b, "evaluate_recursive")
    cases = (
        (b.entry["calculate_function"][0], False, "trajectory"),
        (start, False, "expected only format ADD to change"),
        (start + at - 4, False, "ADRP"),
        (start + at, False, "ADD"),
        (target, True, "format"),
    )
    for va, rodata, cause in cases:
        altered = addresses.changed(b, va, 1, rodata=rodata)
        try:
            explain(a, altered, report=False)
        except ValueError as exc:
            check(exc.args[0][0] == cause, "wrong link control", cause, exc)
        else:
            raise ValueError(("accepted link control", cause))
    print("Rejected", len(cases), "link controls for", a.label, b.label)


def differences(x, y):
    if len(x) != len(y):
        return (len(x), len(y))
    return sum(i != j for i, j in zip(x, y))


def report(vms, ids, args):
    for vm, s, (name, ndk, api) in zip(vms, ids, ROLES):
        print(name, ndk.decode(), "API", api, "PT_LOAD", s.align, "NEEDED", needed(vm))
        print("  .comment", sha(s.comment), ".note.android.ident", sha(s.note))
        if name in ("original", "r27c29"):
            print("  ", " / ".join(x.decode() for x in s.comment.split(b"\0") if x))
        text = section(vm, ".text")
        print("  .text", len(text), sha(text))
    check(
        ids[0].comment == ids[2].comment and ids[0].note == ids[2].note,
        "beta29 metadata",
    )
    print("original vs beta29, identical .comment and .note.android.ident bytes")
    for a, b in ((vms[1], vms[3]), (vms[2], vms[4])):
        print(
            a.label,
            "vs",
            b.label,
            "same PT_LOAD flags/offsets/VA/sizes/alignment",
            a.phdrs == b.phdrs,
            "same symbol addresses/sizes",
            a.entry == b.entry,
        )
        print(
            "  byte differences (lengths if unequal)",
            {
                ".text": differences(section(a, ".text"), section(b, ".text")),
                **{
                    k: differences(a.rd(*a.entry[k]), b.rd(*b.entry[k]))
                    for k in am.TARGETS
                },
            },
        )

        if args.explain:
            explain(a, b)
            if args.negative:
                explain_negatives(a, b)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--negative", action="store_true")
    p.add_argument(
        "--explain",
        action="store_true",
        help="require the observed same-API code differences at the format operands",
    )
    for flag in ("--beta", "--r27c"):
        p.add_argument(
            flag,
            required=True,
            action="append",
            nargs=2,
            type=Path,
            metavar=("API24", "API29"),
        )
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if len(args.beta) != 1 or len(args.r27c) != 1:
        p.error("supply each NDK pair once")
    paths = [Path(am.ce.SO_ANDROID), *args.beta[0], *args.r27c[0]]
    for i, path in enumerate(paths):
        if not path.is_file() or any(path.samefile(other) for other in paths[:i]):
            p.error(f"require distinct input files for {ROLES[i][0]}")
    vms = [
        am.image(path.resolve(), original=(i == 0), label=ROLES[i][0])
        for i, path in enumerate(paths)
    ]
    ids = [identity(vm) for vm in vms]
    validate(ids)
    report(vms, ids, args)
    if args.negative:
        negatives(ids)
    am.compare_functions(vms, args.negative)


if __name__ == "__main__":
    main()
