"""Observe MathFunction::simplify_recursive output slots and fresh vector construction."""

import argparse
import struct
from functools import partial
from pathlib import Path
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import x86_const as x86, arm64_const as arm
import parser_boundaries as pb
from parser_boundaries import REF, check, q, raw

X, Y, ADD, SUB, NEG, MUL = 0, 1, 3, 4, 5, 6
C = 17


def values(*args):
    return [(v, None) if isinstance(v, int) else (C, raw(v)) for v in args]


# Raw input, incoming cursor, consumed count, result, cursor at every entry.
CASES = (
    ([], 0, 0, [], [0]),
    ([Y], 2, 0, [], [2]),
    ([Y, -0.0, X], 1, 1, [-0.0], [1]),
    ([NEG, 9.0], 0, 2, [-9.0], [0, 1]),
    ([Y, SUB, 9.0, 3.0, X], 1, 3, [6.0], [1, 2, 3]),
    ([NEG, X], 0, 2, [NEG, X], [0, 1]),
    ([ADD, Y, 3.0], 0, 3, [ADD, Y, 3.0], [0, 1, 2]),
    ([MUL, ADD, 8.0, 1.0, NEG, Y], 0, 6, [MUL, 9.0, NEG, Y], [0, 1, 2, 3, 4, 5]),
    ([SUB, 5.0], 0, 2, [SUB, 5.0], [0, 1, 2]),
)

# Frozen Linux sequence, matched against the other original libraries separately.
# E = recursive entry and input index, A/F = fresh buffer/free and its ordinal,
# C = copy length in tokens. One early Windows build copies zero bytes as well.
EVENTS = (
    "E0",
    "E2",
    "E1A0",
    "E0E1A1A2F1",
    "E1E2A3E3A4A5F4F3",
    "E0E1A6A7C1F6",
    "E0E1A8E2A9A10C1C1F9F8",
    "E0E1E2A11E3A12A13F12F11E4E5A14A15C1F14A16C1C2F15F13",
    "E0E1A17E2A18C1F17",
)


def execute(tag, u, pcs, *, win=False, a64=False, previous=False, expect="first"):
    fold, tok = pcs["simplify_recursive"], pcs["evaluate_token"]
    start = 0x10000000
    vec, data, cur, out, alt, end, marker, heap = (
        start + n for n in (0, 128, 32, 64, 96, 0x2000, 0x3000, 0x4000)
    )
    u.mem_map(start, 0x20000)
    rsp = start + 0x1F000 - (0 if a64 else 8)
    if a64:
        args = arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2
    elif win:
        args = x86.UC_X86_REG_RCX, x86.UC_X86_REG_RDX, x86.UC_X86_REG_R8
    else:
        args = x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX
    ip = arm.UC_ARM64_REG_PC if a64 else x86.UC_X86_REG_RIP
    sp = arm.UC_ARM64_REG_SP if a64 else x86.UC_X86_REG_RSP
    rr, wr, rd, wd = u.reg_read, u.reg_write, u.mem_read, u.mem_write

    def word(p):
        return struct.unpack("<Q", rd(p, 8))[0]

    def triple(p):
        return struct.unpack("<QQQ", rd(p, 24))

    def ret():
        return rr(arm.UC_ARM64_REG_LR) if a64 else word(rr(sp))

    def call(a, b, c, x8):
        wr(sp, rsp)
        if a64:
            wr(arm.UC_ARM64_REG_LR, end)
            wr(arm.UC_ARM64_REG_X8, x8)
        else:
            wd(rsp, q(end))
        for reg, v in zip(args, (a, b, c), strict=True):
            wr(reg, v)
        u.emu_start(fold, end, count=50000)
        check(rr(ip) == end, (tag, hex(rr(ip))))

    # Both candidate argument arrangements see legal headers and cursors past end.
    # X0 mode reads len 0 at B, cursor 5 at C; X8 mode reads len 1 at A,
    # cursor 3 at B. Only the actual output slot should change.
    wd(out, q(5, marker, 1))
    wd(vec, q(3, data, 0))
    wd(cur, q(5))
    wd(alt, q(4, marker, 2))
    call(out, vec, cur, alt)
    check(triple(vec) == (3, data, 0) and word(cur) == 5, tag)
    modes = {((0, 8, 0), (4, marker, 2)): "first", ((5, marker, 1), (0, 8, 0)): "x8"}
    mode = modes.get((triple(out), triple(alt)))
    check(
        mode == expect and (a64 or mode == "first"),
        (tag, "output register", mode, expect),
    )
    allocated, freed, alloc_sites, free_sites, copy_sites = (
        [],
        set(),
        set(),
        set(),
        set(),
    )
    entry_sites = set()
    traces = []
    steps = []
    stack = []
    reads = set()
    writes = set()

    def access(uc, op, addr, n, v, _):
        if op == UC_MEM_READ:
            if addr < out + 24 and addr + n > out:
                raise AssertionError(
                    (tag, "read old result", hex(rr(ip)), hex(addr), n)
                )
            if addr < vec + 24 or addr == cur:
                reads.add((addr - vec, n))
        elif addr < out + 24 and addr + n > out:
            check(out <= addr and addr + n <= out + 24, (tag, addr, n))
            writes.update(range(addr - out, addr - out + n))
        else:
            check(addr == cur and n == 8, (tag, "unexpected write", addr, n))

    def code(uc, addr, n, _):
        if stack and addr == stack[-1][0]:
            stack.pop()
        if addr == fold:
            a, b, c = map(rr, args)
            if mode == "x8":
                a, b, c = rr(arm.UC_ARM64_REG_X8), a, b
            check((b, c) == (vec, cur), (tag, "cursor or vector", hex(b), hex(c)))
            if not stack:
                check(a == out and ret() == end, (tag, hex(a)))
            else:
                check(rsp - 0x3000 <= a <= rsp - 24 and a % 8 == 0, (tag, hex(a)))
                check(
                    all(abs(a - x[1]) >= 24 for x in stack),
                    (tag, "slot overlap", hex(a)),
                )
                entry_sites.add(ret())
            stack.append((ret(), a))
            steps.append(("E", word(cur)))
        if fold <= addr < fold + 0x900 or tok <= addr < tok + 0x480:
            return
        a, b, c = map(rr, args)
        if rsp - 0x3000 <= a < rsp and word(a) == 0 and word(a + 8) == 8:
            dest = heap + len(allocated) * 128
            check(len(allocated) < 96, tag)
            allocated.append(dest)
            alloc_sites.add(addr)
            wd(a, q(4, dest))
            steps.append(("A", len(allocated) - 1))
        elif a in allocated and b == 64 and c == 8:
            check(a not in freed, (tag, "double free", a))
            freed.add(a)
            free_sites.add(addr)
            steps.append(("F", allocated.index(a)))
        elif (
            any(p <= a and a + c <= p + 64 and p not in freed for p in allocated)
            and c in (0, 16, 32, 48)
            and ((c == 0 and b == 8) or (b in allocated and b not in freed))
        ):
            if c:
                wd(a, bytes(rd(b, c)))
            copy_sites.add(addr)
            wr(args[0] if a64 else x86.UC_X86_REG_RAX, a)
            steps.append(("C", c // 16))
        else:
            raise AssertionError(
                (tag, "unseen", hex(addr), hex(ret()), hex(a), hex(b), hex(c), steps)
            )
        target = ret()
        if not a64:
            wr(sp, rr(sp) + 8)
        wr(ip, target)

    u.hook_add(UC_HOOK_CODE, code)
    u.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access, begin=start, end=heap - 1)
    u.ctl_flush_tb()
    retained = set()
    for case, (seq, index, used, desired, entries) in enumerate(CASES):
        steps.clear()
        reads.clear()
        writes.clear()
        stack.clear()
        header = q(16, data, len(seq))
        source = b"".join(
            q(t, x if x is not None else raw(-22.5)) for t, x in values(*seq)
        )
        wd(data, source + b"\xa5" * 32)
        wd(vec, header)
        wd(out, q(7, marker, 3))
        wd(marker, b"\xab" * 112)
        wd(cur, q(index))
        wd(alt, q(2, marker, 1))
        if mode == "x8":
            call(vec, cur, alt, out)
        else:
            call(out, vec, cur, alt)
        check(len(stack) == 1 and stack[0] == (end, out), (tag, case, stack))
        check(
            word(cur) == index + used and bytes(rd(vec, 24)) == header,
            (tag, case, "cursor"),
        )
        check(
            bytes(rd(data, len(source) + 32)) == source + b"\xa5" * 32,
            (tag, case, "payload"),
        )
        check(
            bytes(rd(marker, 112)) == b"\xab" * 112 and triple(alt) == (2, marker, 1),
            (tag, "seed"),
        )
        check(writes == set(range(24)), (tag, case, writes))
        check(
            (32, 8) in reads and (16, 8) in reads and ((8, 8) in reads) == bool(used),
            (tag, case, reads),
        )
        check([val for ev, val in steps if ev == "E"] == entries, (tag, case, steps))
        cap, p, length = triple(out)
        check(
            length == len(desired) and cap == (4 if desired else 0),
            (tag, case, cap, length),
        )
        if desired:
            check(
                p in allocated and p not in freed and p not in retained, (tag, case, p)
            )
            got = [
                (
                    word(p + 16 * i),
                    word(p + 16 * i + 8) if word(p + 16 * i) == C else None,
                )
                for i in range(length)
            ]
            check(got == values(*desired), (tag, case, got, desired))
            retained.add(p)
        else:
            check(p == 8, (tag, case, p))
        check(set(allocated) - freed == retained, (tag, case, "live"))
        traces.append("".join(f"{kind}{val}" for kind, val in steps))
    target = EVENTS if tag != "early2026" else EVENTS[:-1] + ("E0E1A17E2A18C1C0F17",)
    check(tuple(traces) == target, (tag, "events", traces))
    check(len(allocated) == 19 and len(freed) == 12 and len(retained) == 7, tag)
    check(len(copy_sites) == 1, (tag, "copy", copy_sites))
    print(
        "FOLD",
        tag,
        hex(fold),
        mode,
        "calls",
        len(entry_sites),
        "buffers",
        len(allocated),
        len(freed),
        "copy",
        len(copy_sites),
        "returns",
        *[hex(v) for v in sorted(entry_sites)],
        flush=True,
    )
    check(len(entry_sites) == 3, (tag, entry_sites))
    check(len(alloc_sites) == len(free_sites) == 1, (tag, alloc_sites, free_sites))


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument(
        "--player",
        action="append",
        default=[],
        type=Path,
        help="Player that uses the first argument as the result slot",
    )
    p.add_argument(
        "--sret",
        action="append",
        default=[],
        type=Path,
        help="ARM64 alternate X8 convention; this does not match the original ABI",
    )
    opts = p.parse_args()
    pb.elf(REF / "game/libgraphwarrust.so", "linux", token_probe=execute)
    pb.elf(
        REF / "steam/android-2.0.60/libgraphwarrust.so", "android", token_probe=execute
    )
    for version in pb.WIN:
        pb.windows(
            REF / f"windows/graphwarrust-{version}.dll", version, token_probe=execute
        )
    pb.mac(token_probe=execute)
    paths = opts.player + opts.sret
    check(len({p.resolve(strict=True) for p in paths}) == len(paths), "duplicate")
    for mode, files in (("first", opts.player), ("x8", opts.sret)):
        for path in files:
            check(path.suffix in (".dll", ".so"), path)
            load = pb.windows if path.suffix == ".dll" else pb.elf
            load(path, str(path), token_probe=partial(execute, expect=mode))


if __name__ == "__main__":
    main()
