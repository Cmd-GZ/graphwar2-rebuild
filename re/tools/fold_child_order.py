#!/usr/bin/env python3
"""Observe short-circuit reads inside simplify_recursive and the first reserve calls.

--player and --previous select the two binary child-read sequences. Use --sret
and --previous-sret for ARM64 images that return the Vec through X8. Keep the
Windows standalone unary call separate from the child lifetime comparison.
"""

import argparse
import gc
from functools import partial
import hashlib
import json
from pathlib import Path
import struct

from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_WRITE,
    arm64_const as a,
    x86_const as x,
)

import parser_boundaries as pb
from parser_boundaries import q, check, raw
from fold_output import values

# Each input starts at cursor zero. The malformed tail cases still append the
# tokens they consumed; a missing operand is not a constant zero.
cases = {
    "X+3": [3, 0, 3.0],
    "9+Y": [3, 9.0, 1],
    "9+3": [3, 9.0, 3.0],
    "(-X)+3": [3, 5, 0, 3.0],
    "3+(-X)": [3, 3.0, 5, 0],
    "-X": [5, 0],
    "-3": [5, 3.0],
    "U4": [14, 14, 14, 14, 0],
    "L4": [3, 14, 14, 14, 0, 1],
    "R3": [3, 0, 14, 14, 1],
    "E05": [3, 6, 0, 2.0, 3.0],
    "E06": [6, 2.0, 3, 0, 1.0],
    "missing": [3, 0],
    "empty": [3],
}
expected_reserves = {
    "U4": (1, 4),
    "L4": (1, 4),
    "R3": (2, 3),
    "E05": (4, 1),
    "E06": (2, 3),
}
# Normalized field loads from child vectors after the last recursive return
# and before the top-level evaluate_token or grow_one call. LDP may read the
# pointer and length in one instruction. No ordering within a pair is implied.
EXPECTED = {
    "X+3": "L.len R.len L.ptr L.tag",
    "9+Y": "L.len R.len L.ptr L.tag R.ptr R.tag",
    "9+3": "L.len R.len L.ptr L.tag R.ptr R.tag L.value R.value",
    "(-X)+3": "L.len",
    "3+(-X)": "L.len R.len",
    "-X": "U.len U.ptr U.tag",
    "-3": "U.len U.ptr U.tag U.value",
    "U4": "U.len",
    "L4": "L.len",
    "R3": "L.len R.len",
    "E05": "L.len",
    "E06": "L.len R.len",
    "missing": "L.len R.len",
    "empty": "L.len",
}
result = {}


def execute(
    tag, u, pcs, *, win=False, a64=False, previous=False, legacy=False, x8=False
):
    check(tag not in result, (tag, "duplicate input"))
    results = result[tag] = {}
    fold, tok = pcs["simplify_recursive"], pcs["evaluate_token"]
    start = 0x10000000
    vec, cur, out, data, end, heap = [
        start + n for n in (0, 32, 64, 128, 0x2000, 0x4000)
    ]
    u.mem_map(start, 0x20000)
    rsp = start + 0x1F000 - (0 if a64 else 8)
    if win:
        args = x.UC_X86_REG_RCX, x.UC_X86_REG_RDX, x.UC_X86_REG_R8, x.UC_X86_REG_R9
    elif a64:
        args = tuple(a.UC_ARM64_REG_X0 + i for i in range(5))
    else:
        args = (
            x.UC_X86_REG_RDI,
            x.UC_X86_REG_RSI,
            x.UC_X86_REG_RDX,
            x.UC_X86_REG_RCX,
            x.UC_X86_REG_R8,
        )
    pc, sp = (
        (a.UC_ARM64_REG_PC, a.UC_ARM64_REG_SP)
        if a64
        else (x.UC_X86_REG_RIP, x.UC_X86_REG_RSP)
    )
    check(not x8 or a64, (tag, "X8 requires AArch64"))
    formals = (a.UC_ARM64_REG_X8, *args[:2]) if x8 else args[:3]
    R, S, B, T = u.reg_read, u.reg_write, u.mem_read, u.mem_write

    def read(p):
        return struct.unpack("<Q", B(p, 8))[0]

    def ret():
        return R(a.UC_ARM64_REG_LR) if a64 else read(R(sp))

    def offset():
        return f"{R(pc) - fold:x}"

    def access(uc, op, addr, n, v, user):
        if len(stack) != 1 or addr == cur:
            return
        if op == UC_MEM_WRITE:
            if out <= addr < out + 24:
                published.update(range(addr - out, addr - out + n))
                if len(published) == 24:
                    order.append("publish")
            return
        for child, s in children:
            for p, suffix in [
                (s, ".cap"),
                (s + 8, ".ptr"),
                (s + 16, ".len"),
                (read(s + 8), ".tag"),
                (read(s + 8) + 8, ".value"),
            ]:
                if addr <= p < addr + n:
                    event = child + suffix
                    check(
                        len(children) == arity, (tag, note, "early child read", event)
                    )
                    reads.append((event, offset()))
                    if not order:
                        before.append(event)

    def alloc(cap):
        nonlocal cursor
        b = cursor
        cursor += cap * 16 + 16
        check(cursor < start + 0xC000, (tag, note, "heap"))
        live[b] = cap
        return b

    def code(uc, addr, n, user):
        if stack and addr == stack[-1][0]:
            _, ptr = stack.pop()
            if len(stack) == 1:
                kind = "LR"[len(children)] if arity == 2 else "U"
                children.append((kind, ptr))
        if addr == fold:
            d, b, c = map(R, formals)
            check((b, c) == (vec, cur), (tag, note, "fold args"))
            check(
                (not stack and d == out) or (stack and rsp - 0x4000 < d < rsp),
                (tag, note, "dst"),
            )
            stack.append((ret(), d))
        if addr == tok and len(stack) == 1:
            p = R(args[0])
            check(
                rsp - 0x4000 < p < rsp and read(p) == seq[0],
                (tag, note, "token is stack copy"),
            )
            order.append("tok")
        if fold <= addr < fold + 0x900 or tok <= addr < tok + 0x430:
            return
        top = len(stack) == 1
        a0, b, c = map(R, args[:3])
        # Stop at the growth, memcpy and free ABI boundaries. Simulate a
        # moving allocator with a fresh 4/8-token buffer for these short cases.
        if rsp - 0x4000 <= a0 < rsp and read(a0) == 0 and read(a0 + 8) == 8:
            if top:
                order.append("grow")
            T(a0, q(4, alloc(4)))
        elif rsp - 0x4000 <= a0 < rsp and read(a0 + 8) in live:
            cap, old = read(a0), read(a0 + 8)
            extra = (R(args[3]), read(R(sp) + 40) if win else R(args[4]))
            check(
                extra == (8, 16)
                and cap == 4
                and live[old] == cap
                and b + c <= 8
                and b + c > 4,
                (tag, note, "reserve", cap, b, c, extra),
            )
            check(top and read(a0 + 16) == b, (tag, note, "len", b, read(a0 + 16)))
            reserves.append((b, c, hex(addr), hex(ret() - fold)))
            order.append("reserve")
            new = alloc(8)
            T(new, bytes(B(old, b * 16)))
            del live[old]
            T(a0, q(8, new))
        elif a0 in live and b == live[a0] * 16 and c == 8:
            if top:
                (k,) = [k for k, s in children if read(s + 8) == a0]
                order.append("free" + k)
            del live[a0]
        elif any(p <= a0 <= p + cap * 16 - c for p, cap in live.items()) and (
            (b == 8 and not c) or (b in live and c <= live[b] * 16)
        ):
            if top:
                order.append("copy" + str(c // 16))
            if c:
                T(a0, bytes(B(b, c)))
            S(args[0] if a64 else x.UC_X86_REG_RAX, a0)
        else:
            raise AssertionError(
                (tag, note, "callee", hex(addr), hex(ret()), hex(a0), hex(b), hex(c))
            )
        t = ret()
        if not a64:
            S(sp, R(sp) + 8)
        S(pc, t)

    u.hook_add(UC_HOOK_CODE, code)
    u.hook_add(
        UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access, begin=start, end=start + 0x1FFFF
    )
    for note, seq in cases.items():
        stack, children, published, before, reads, order, reserves, live, cursor = (
            [],
            [],
            set(),
            [],
            [],
            [],
            [],
            {},
            heap,
        )
        arity = 2 if seq[0] in (3, 6) else 1
        T(vec, q(16, data, len(seq)))
        source = b"".join(
            q(t, v if v is not None else raw(-22.5)) for t, v in values(*seq)
        )
        T(data, source)
        T(cur, q(0))
        T(out, q(0, 8, 0))
        for reg, v in zip(formals, (out, vec, cur)):
            S(reg, v)
        S(sp, rsp)
        if a64:
            S(a.UC_ARM64_REG_LR, end)
        else:
            T(rsp, q(end))
        u.emu_start(fold, end, count=50000)
        check(
            R(pc) == end
            and len(stack) == 1
            and len(children) == arity
            and len(published) == 24,
            (tag, note, "end"),
        )
        cap, p, count = struct.unpack("<QQQ", B(out, 24))
        check(
            read(cur) == len(seq)
            and live == {p: cap}
            and cap == (8 if note in expected_reserves else 4),
            (tag, note, "output", cap, count, live),
        )
        exp = values(*({"9+3": [12.0], "-3": [-3.0]}.get(note, seq)))
        got = [
            (read(p + i * 16), read(p + i * 16 + 8) if read(p + i * 16) == 17 else None)
            for i in range(count)
        ]
        check(exp == got, (tag, note, "wrong output", exp, got))
        check(
            [r[:2] for r in reserves]
            == ([expected_reserves[note]] if note in expected_reserves else []),
            (tag, note, reserves),
        )
        check(
            bytes(B(data, len(source))) == source
            and bytes(B(vec, 24)) == q(16, data, len(seq)),
            (tag, note, "input changed"),
        )
        target = EXPECTED[note].split()
        if legacy and arity == 2:
            target = ["L.len", "R.ptr", "R.len"] + [
                e for e in target if e not in ("L.len", "R.ptr", "R.len")
            ]
        check(before == target, (tag, note, "child reads", before, target))
        if tag == "linux":
            check(
                order.index("publish")
                < min(
                    (i for i, o in enumerate(order) if o.startswith("free")),
                    default=len(order),
                ),
                (tag, note, "late output", order),
            )
        else:
            ref = result["linux"][note]
            # The Windows adapter can keep a separate unary call (C-36).
            extra_unary = win and tag.endswith(".dll") and note == "-3" and order[:1] == ["tok"]
            normalized = order[1:] if extra_unary else order
            check(
                normalized == ref["order"],
                (tag, note, "output order", order, ref["order"]),
            )
            if not legacy:
                check(
                    [e for e, _ in reads] == [e for e, _ in ref["reads"]],
                    (tag, note, "child lifetime", reads),
                )
        results[note] = dict(
            before=before,
            order=order,
            reserves=reserves,
            reads=reads,
            fold=hex(fold),
            token=hex(tok),
            cursor=read(cur),
            capacity=cap,
            output=got,
        )
    entries = {k: results[k]["reserves"][0] for k in expected_reserves}
    offsets = [entries[k][3] for k in ("U4", "L4", "R3")]
    check(
        len({e[2] for e in entries.values()}) == 1 and len(set(offsets)) == 3,
        (tag, "reserve sites", entries),
    )
    check(
        entries["E05"][3] == entries["E06"][3] == entries["R3"][3],
        (tag, "right reserve", entries),
    )
    print(
        "FOLD",
        tag,
        hex(fold),
        "old" if legacy else "ordered",
        len(results),
        "reserve returns",
        *offsets,
        "unary call",
        int("tok" in results["-3"]["order"]),
        flush=True,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--json", type=Path)
    kinds = ("player", "previous", "sret", "previous-sret")
    for name in kinds:
        p.add_argument("--" + name, action="append", default=[], type=Path)
    args = p.parse_args()
    if not __debug__:
        p.error("the Mach-O loader needs Python assertions; run without -O")
    result.clear()
    for tag, path in (
        ("linux", pb.REF / "game/libgraphwarrust.so"),
        ("2.0.60", pb.REF / "windows/graphwarrust-2.0.60.dll"),
        ("android", pb.REF / "steam/android-2.0.60/libgraphwarrust.so"),
    ):
        f = pb.windows if path.suffix == ".dll" else pb.elf
        f(path, tag, token_probe=execute)
        gc.collect()
    pb.mac(token_probe=execute)
    gc.collect()
    check(
        len(result) == 11,
        "expected five current originals and six historical Mac slices",
    )
    check(all("tok" not in table["-3"]["order"] for table in result.values()), "original unary call")
    seen = set()
    for name in kinds:
        for path in getattr(args, name.replace("-", "_")):
            path = path.resolve(strict=True)
            check(path not in seen and path.suffix in (".dll", ".so"), path)
            seen.add(path)
            print("hash", path, hashlib.sha256(path.read_bytes()).hexdigest())
            f = pb.windows if path.suffix == ".dll" else pb.elf
            func = partial(
                execute, legacy=name.startswith("previous"), x8=name.endswith("sret")
            )
            f(path, str(path), token_probe=func)
            gc.collect()
    if args.json:
        with args.json.open("x", encoding="utf-8") as target:
            json.dump(result, target, indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
