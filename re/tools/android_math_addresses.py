#!/usr/bin/env python3
"""Explain a strict code mismatch for the two ARM64 math dispatchers.

Scope: release player, Rust 1.99.1, Android NDK r27c. This checks three
functions and four read-only operands, not a whole-file comparison.
Run android_math_pair.py independently for strict checks and execution.
"""

import argparse
from copy import copy
from pathlib import Path
import struct

from android_math_pair import check, image, sha

# Size, ADDs following ADRP for the jump table and format string, default arm.
OPERANDS = {
    "evaluate_token": (200, 0x10, 0xB0, 0x90),
    "evaluate_recursive": (592, 0xDC, 0x234, 0x224),
}
TRAJECTORY = "calculate_function"
FORMAT = b"\x0eInvalid token \xc0\0"
OFFSET_BITS = 0xFFF << 10


def word(code, offset):
    return struct.unpack_from("<I", code, offset)[0]


def readonly(vm, va, size):
    section = vm.secmap[".rodata"]
    start = va - section["va"]
    check(section["flags"] & 7 == 2 and 0 <= start <= section["size"] - size, "rodata")
    off = section["off"] + start
    blob = vm.data[off : off + size]
    check(len(blob) == size and vm.rd(va, size) == blob, "mapped operand")
    return blob


def operand(code, base, at, reg):
    page, add = word(code, at - 4), word(code, at)
    check(page & 0x9F00001F == 0x90000000 | reg, "ADRP", hex(base + at - 4))
    check(add & ~OFFSET_BITS == 0x91000000 | reg << 5 | reg, "ADD", hex(base + at))
    delta = ((page >> 5) & 0x7FFFF) << 2 | (page >> 29) & 3
    signed = (delta ^ 0x100000) - 0x100000
    return ((base + at - 4) & ~0xFFF) + (signed << 12) + ((add >> 10) & 0xFFF)


def decode(vm, name):
    size, table, message, default = OPERANDS[name]
    start, count = vm.entry[name]
    check(size == count, "size", name)
    code = bytearray(vm.rd(start, size))
    check(word(code, table - 12) == 0xF100451F, "cmp x8, #17")
    displacement = (default - (table - 8)) // 4
    check(word(code, table - 8) == 0x54000008 | (displacement << 5), "b.hi")
    # ADR X10, .+16 / LDRB W11, [X9,X8] / ADD X10,X10,X11,LSL #2 / BR X10.
    check(
        struct.unpack_from("<4I", code, table + 8)
        == (0x1000008A, 0x3868692B, 0x8B0B094A, 0xD61F0140),
        "dispatch",
    )
    table_va = operand(code, start, table, 9)
    data = readonly(vm, table_va, 18)
    pcs = tuple(start + table + 24 + 4 * index for index in data)
    check(all(start <= pc < start + size for pc in pcs), "branch range")
    msg_va = operand(code, start, message, 0)
    check(readonly(vm, msg_va, len(FORMAT)) == FORMAT, "format")
    for off in table, message:
        struct.pack_into("<I", code, off, word(code, off) & ~OFFSET_BITS)
    return (bytes(code), data, pcs), (table_va, msg_va)


def compare(left, right, *, report=True):
    check(left.entry == right.entry, "addresses or sizes")
    addr, n = left.entry[TRAJECTORY]
    check(n == 1084 and left.rd(addr, n) == right.rd(addr, n), "trajectory")
    for name in OPERANDS:
        (a, data, pcs), x = decode(left, name)
        (b, other, jumps), y = decode(right, name)
        check(a == b, "instructions", name)
        check(data == other and pcs == jumps, "table", name)
        check(x != y, "no operand moved", name)
        if report:
            print(
                name,
                "table",
                hex(x[0]),
                hex(y[0]),
                sha(data),
                "format",
                hex(x[1]),
                hex(y[1]),
            )


def changed(vm, va, mask, *, rodata=False):
    # Change only the test reader. No writes to the image or guest memory.
    bad = copy(vm)

    def read(start, size):
        result = bytearray(vm.rd(start, size))
        if 0 <= va - start < size:
            result[va - start] ^= mask
        return bytes(result)

    bad.rd = read
    if rodata:
        sec = vm.secmap[".rodata"]
        off = sec["off"] + va - sec["va"]
        bad.data = vm.data[:off] + bytes([vm.data[off] ^ mask]) + vm.data[off + 1 :]
    return bad


def negatives(left, right):
    name = "evaluate_token"
    base, _ = right.entry[name]
    _, off, _, _ = OPERANDS[name]
    _, (table, msg) = decode(right, name)
    _, (other, _) = decode(right, "evaluate_recursive")
    cases = [
        (right.entry[TRAJECTORY][0], 1, False, "trajectory"),
        (base + off - 8, 0x20, False, "b.hi"),
        (base + off - 4, 1, False, "ADRP"),
        (base + off, 1, False, "ADD"),
        (base + off + 4, 1, False, "instructions"),
        (base + off + 8, 1, False, "dispatch"),
        (table, 1, False, "mapped operand"),
        (table, 1, True, "table"),
        (other, 1, True, "table"),
        (table, 0x80, True, "branch range"),
        (msg, 1, True, "format"),
    ]
    for va, mask, ro, wanted in cases:
        try:
            compare(left, changed(right, va, mask, rodata=ro), report=False)
        except ValueError as exc:
            check(exc.args[0][0] == wanted, "negative", hex(va), wanted, str(exc))
        else:
            raise ValueError(("missed negative", hex(va), wanted))
    print("rejected", len(cases), "controls")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("base", type=Path)
    parser.add_argument("other", nargs="+", type=Path)
    args = parser.parse_args()
    paths = [args.base, *args.other]
    for i, path in enumerate(paths):
        if not path.is_file() or any(path.samefile(p) for p in paths[:i]):
            parser.error("require distinct existing files")
    left = image(args.base)
    seen = {sha(left.data)}
    for path in args.other:
        right = image(path)
        digest = sha(right.data)
        check(digest not in seen, "duplicate image")
        seen.add(digest)
        compare(left, right)
        if args.negative:
            negatives(left, right)
    print("Address differences explained for", len(args.other), "builds")


if __name__ == "__main__":
    main()
