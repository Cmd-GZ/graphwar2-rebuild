#!/usr/bin/env python3
"""Classify the 114 changed positions between two particular GNU Windows images."""

from hashlib import sha256
from pathlib import Path
from argparse import ArgumentParser

from linux_history_contracts import normalized
from turn_announce_windows import DEFAULT_DLL, Image


def decode(path):
    m = Image(path)
    base = m.next_turn
    ops = m.ops(base)
    body = normalized(ops)
    print(path.name, hex(base), len(body), sha256(body).hexdigest())
    assert len(body) == m.pdata[base] == 2937
    at = {i.address - base: i for i in ops}
    return body, at, base


def compare(a, b):
    left, x, p = a
    right, y, q = b
    differences = [
        i for i, (old, new) in enumerate(zip(left, right, strict=True)) if old != new
    ]
    assert (
        len(differences) == 114
        and min(differences) == 0x88
        and max(differences) == 0x30D
    )
    # Account for every interval without masking another byte.
    assert left[:0x84] == right[:0x84]
    assert left[0x89:0x8E] == right[0x89:0x8E]
    assert left[0x94:0x10C] == right[0x94:0x10C]
    assert left[0x110:0x114] == right[0x282:0x286]  # restore the queue for zero
    assert (
        left[0x2D8:0x2E0] == right[0x110:0x118]
    )  # restore the queue and life on a hit
    assert left[0x114:0x127] == right[0x118:0x12B]
    assert left[0x12D:0x136] == right[0x131:0x13A]
    assert left[0x140:0x282] == right[0x140:0x282]
    assert left[0x290:0x2D8] == right[0x290:0x2D8]
    assert left[0x2E5:0x2F1] == right[0x2DD:0x2E9]
    assert left[0x2F7:0x306] == right[0x2EF:0x2FE]
    assert left[0x310:] == right[0x310:]
    assert (x[0x84].mnemonic, x[0x84].op_str) == ("cmp", "byte ptr [r15 + 0x70], 1")
    assert (y[0x84].mnemonic, y[0x84].op_str) == ("cmp", "byte ptr [r15 + 0x70], 0")
    for rows, base, branches, padding in [
        (
            x,
            p,
            [
                (0x8E, "jne", 0x2E5),
                (0x10C, "jmp", 0x12D),
                (0x127, "je", 0x4C0),
                (0x136, "jne", 0x15D),
                (0x282, "jmp", 0x110),
                (0x2E0, "jmp", 0x114),
                (0x2F1, "je", 0x591),
                (0x306, "jmp", 0x3F0),
            ],
            [(0x10E, 0x110), (0x138, 0x140), (0x287, 0x290), (0x30B, 0x310)],
        ),
        (
            y,
            q,
            [
                (0x8E, "je", 0x2DD),
                (0x10C, "jmp", 0x131),
                (0x12B, "je", 0x4C0),
                (0x13A, "jne", 0x15D),
                (0x286, "jmp", 0x118),
                (0x2D8, "jmp", 0x110),
                (0x2E9, "je", 0x591),
                (0x2FE, "jmp", 0x3F0),
            ],
            [(0x10E, 0x110), (0x13C, 0x140), (0x28B, 0x290), (0x303, 0x310)],
        ),
    ]:
        for i, op, target in branches:
            ins = rows[i]
            assert (
                ins.mnemonic == op
                and ins.operands[0].imm - base == target
                and target in rows
            )
        for start, end in padding:
            assert rows[start].mnemonic == "nop" and start + rows[start].size == end
    print(
        "PASS 114 differing bytes within [0x88, 0x30e), including 0x84/0x8e mode test; both restore tails verified"
    )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", required=True, action="store_true")
    cli.add_argument("--player", type=Path, required=True)
    args = cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    if args.player.resolve() == DEFAULT_DLL.resolve():
        cli.error("a separate player DLL is required")
    compare(decode(DEFAULT_DLL), decode(args.player))
