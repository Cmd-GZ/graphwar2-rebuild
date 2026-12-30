"""Exercise original recursive evaluator and constant fold dispatch separately."""

import argparse
from functools import partial
from pathlib import Path
import struct
from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86
import parser_boundaries as pb
from parser_boundaries import REF, raw, q, check


END = 0x10002000


def qw(data):
    return struct.unpack("<Q", data)[0]


def num(bits):
    return struct.unpack("<d", q(bits))[0]


def windows_token_drops(path):
    """Let the control DLL run its own Vec<FunctionToken> drop glue without LTO."""
    pe = pb.PE(path)
    text = pe.sec(".text")
    ranges = dict(pe.pdata_funcs())
    code = set()
    token_vec = (
        "_ZN4core3ptr86drop_in_place$LT$alloc..vec..Vec$LT$"
        "gw2_rebuild..function_token..FunctionToken$GT$$GT$17h"
    )
    drop_vec = (
        "_ZN70_$LT$alloc..vec..Vec$LT$T$C$A$GT$$u20$as$u20$core..ops..drop..Drop$GT$4drop17h"
    )
    for name, off, section, *_ in pe.symbols():
        if section != text["idx"]:
            continue
        rva = text["vaddr"] + off
        if name.startswith(token_vec):
            check(rva in ranges and 0 < ranges[rva] - rva <= 512, (path, name))
            code.update(range(pe.image_base + rva, pe.image_base + ranges[rva]))
        elif name.startswith(drop_vec):
            if pe.data[text["rawptr"] + off] == 0xC3:
                code.add(pe.image_base + rva)
    return code


def execute(
    tag, u, pcs, *, win=False, a64=False, previous=False, control=False, x0_out=False, fold_full=False,
    historical_full=False,
):
    tok, ev, fold = pcs["evaluate_token"], pcs["evaluate_recursive"], pcs["simplify_recursive"]
    vec, data, cur, out = (0x10000000 + n for n in (0, 128, 32, 48))
    end = END
    u.mem_map(vec, 0x20000)
    sp = vec + 0x1F000 - (0 if a64 else 8)
    mask = (1 << 64) - 1
    fp = arm.UC_ARM64_REG_D0 if a64 else x86.UC_X86_REG_XMM0
    pc = arm.UC_ARM64_REG_PC if a64 else x86.UC_X86_REG_RIP
    stack = arm.UC_ARM64_REG_SP if a64 else x86.UC_X86_REG_RSP
    if a64:
        args = arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2
    elif win:
        args = x86.UC_X86_REG_RCX, x86.UC_X86_REG_RDX, x86.UC_X86_REG_R8
    else:
        args = x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX
    rr, wr = u.reg_read, u.reg_write
    rd, wd = u.mem_read, u.mem_write

    def rq(p):
        return qw(rd(p, 8))

    def dr(i):
        return rr(fp + i) & mask

    def ret():
        return rr(arm.UC_ARM64_REG_LR) if a64 else rq(rr(stack))

    def call(addr, inputs, doubles=(), extra=()):
        wr(stack, sp)
        if a64:
            wr(arm.UC_ARM64_REG_LR, end)
        else:
            wd(sp, q(end))
        for reg, v in zip(args, inputs):
            wr(reg, v)
        for i, v in enumerate(doubles):
            wr(fp + i + int(win), raw(v))
        if extra:
            wd(sp + 40, q(*extra))
        u.emu_start(addr, end, count=10000)
        check(rr(pc) == end, (tag, "stop", hex(rr(pc))))

    def setup(seq):
        wd(vec, q(16, data, len(seq)))
        wd(data, b"".join(q(t, raw(v)) for t, v in seq))
        wd(cur, q(0))
        wd(out, q(0, 0, 0))

    old = tag == "early2026" or historical_full
    player = str(tag).endswith((".so", ".dll"))
    check(not historical_full or not (player or previous or control or x0_out or fold_full), tag)
    check(not fold_full or (player and win and not (control or previous or a64 or x0_out)), tag)
    check(not control or (player and not previous), tag)
    check(not x0_out or (player and a64 and not previous and not control), tag)
    direct = []
    for t in range(5):
        setup([(t, 0)])
        call(tok, (data,), (9, 3, 4, 1, 2), (raw(1), raw(2)) if win else ())
        direct.append(dr(0))
    full = list(map(raw, (9, 3, 4, 3, -1)))
    small = list(map(raw, (0, 0, 0, 12, 6)))
    check(direct in (full, small), (tag, list(map(num, direct))))
    if not player:
        check((direct == full) == old, (tag, direct))
    elif control or fold_full:
        check(direct == full, (tag, "expected full arguments", direct))
    else:
        check(direct == small, (tag, "expected reduced arguments", direct))
    calls = []

    def intercept(uc, addr, size, user):
        a = rr(args[0])
        if addr == tok:
            if win:
                ds = [num(dr(i)) for i in (1, 2, 3)] + list(
                    map(num, struct.unpack("<QQ", rd(rr(stack) + 40, 16)))
                )
            else:
                ds = [num(dr(i)) for i in range(5)]
            calls.append((rq(a), tuple(ds if direct == full else ds[:2]), hex(ret())))

    u.hook_add(UC_HOOK_CODE, intercept, begin=tok, end=tok)
    # The five direct calls have already translated the entry. Invalidate it.
    u.ctl_flush_tb()
    setup([(t, 0) for t in (3, 4, 0, 1, 2)])
    if win and previous:
        wr(fp + 3, raw(9))
        call(ev, (data, 5, cur), extra=(raw(3), raw(4)))
    elif previous:
        call(ev, (data, 5, cur), (9, 3, 4))
    else:
        call(ev, (vec,) if win else (vec, cur), (9, 3, 4), (cur,) if win else ())
    check(rq(cur) == 5 and dr(0) == raw(10), (tag, "value"))
    rec = calls.copy()
    calls.clear()
    # Model only the first 0 -> 4 capacity change and corresponding release.
    # All math, recursion and construction execute in the supplied image.
    drop_code = windows_token_drops(Path(tag)) if fold_full else ()
    allocated = []
    allocs = set()
    frees = set()
    freed = set()

    def stub(uc, addr, size, user):
        if fold <= addr < fold + 0x900 or tok <= addr < tok + 0x480 or addr in drop_code:
            return
        a, b, c = map(rr, args)
        if sp - 0x1000 <= a < sp and rq(a) == 0 and rq(a + 8) == 8:
            dest = vec + 0x3000 + len(allocated) * 0x80
            allocated.append(dest)
            allocs.add(addr)
            wd(a, q(4, dest))
        elif a in allocated and b == 64 and c == 8:
            check(a not in freed, (tag, "double free", a))
            freed.add(a)
            frees.add(addr)
        else:
            raise AssertionError((tag, "unknown", hex(addr), hex(ret()), hex(a), hex(b), hex(c)))
        target = ret()
        if not a64:
            wr(stack, rr(stack) + 8)
        wr(pc, target)

    u.hook_add(UC_HOOK_CODE, stub)
    un = []
    bi = []
    for t, b in [(5, -9), (9, 3), (13, 9), (3, 12), (4, 6), (6, 27), (7, 3)]:
        unary = t in (5, 9, 13)
        setup([(t, 0), (17, 9)] + ([] if unary else [(17, 3)]))
        if a64 and player and not x0_out:
            # A dual-output Cargo build uses X8. A cdylib-only build and the originals use X0.
            wr(arm.UC_ARM64_REG_X8, out)
            call(fold, (vec, cur))
        else:
            call(fold, (out, vec, cur))
        ptr = rq(out + 8)
        check(ptr in allocated and ptr not in freed, (tag, t, "output pointer", ptr))
        check(
            rq(out) == 4 and rq(out + 16) == 1 and rq(cur) == (2 if unary else 3),
            (tag, t, "output length or cursor"),
        )
        check(rq(ptr) == 17 and rq(ptr + 8) == raw(b), (tag, t, "value", rq(ptr), rq(ptr + 8)))
        (un if unary else bi).extend(calls)
        calls.clear()

    mode = "historical-full" if old else ("control-full" if control else "target-small")
    if fold_full:
        mode = "control-full-fold-only"
    if x0_out:
        mode = "target-small-x0"
    if previous:
        mode = "control-slice"
    check(
        len(allocated) == 18 and len(freed) == 11 and len(allocs) == len(frees) == 1,
        (tag, "allocation", len(allocated), len(freed), allocs, frees),
    )
    check([n for n, _, _ in bi] == [3, 4, 6, 7], (tag, bi))
    check(all(ds == ((0, 0, 0, 9, 3) if direct == full else (9, 3)) for _, ds, _ in bi), (tag, bi))
    check(len({where for _, _, where in bi}) == 1, (tag, bi))
    if tag == "early2026":
        check(
            {where for _, _, where in rec} == {"0x1800944c1"}
            and {where for _, _, where in bi} == {"0x180094899"},
            tag,
        )
    if previous and not a64:
        check([n for n, _, _ in un] == [5, 9, 13] and all(ds == (9, 0) for _, ds, _ in un), (tag, un))
    elif control and not a64:
        check(
            [n for n, _, _ in un] == [5, 9, 13] and all(ds == (0, 0, 0, 9, 0) for _, ds, _ in un), (tag, un)
        )
    else:
        check(not un, (tag, un))
    if old or (control and not a64):
        check(
            [(n, ds) for n, ds, _ in rec]
            == [
                (0, (9, 3, 4, 0, 0)),
                (1, (9, 3, 4, 0, 0)),
                (4, (9, 3, 4, 9, 3)),
                (2, (9, 3, 4, 0, 0)),
                (3, (9, 3, 4, 6, 4)),
            ],
            (tag, rec),
        )
    elif previous and not a64:
        check([(n, ds) for n, ds, _ in rec] == [(4, (9, 3)), (3, (6, 4))], (tag, rec))
    else:
        check(not rec, (tag, rec))
    print(tag, hex(tok), mode, len(rec), len(un), len(bi), "binary return", sorted({ret for _, _, ret in bi}))

    return tuple(direct), tuple(rec), tuple(un), tuple(bi)


def main():
    if not __debug__:
        raise SystemExit("Run without -O for the imported image loaders")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="Compare the target small ABI and fold-only call to a Vec player",
    )
    p.add_argument(
        "--full",
        type=Path,
        action="append",
        default=[],
        help="Separate control: expect a full six-argument Vec implementation, not a target match",
    )
    p.add_argument(
        "--full-fold-only",
        type=Path,
        action="append",
        default=[],
        help="Windows control with all six arguments but calls only from binary folding",
    )
    p.add_argument("--slice", type=Path, action="append", default=[],
                   help="Separate control using the earlier slice and cursor interface")
    p.add_argument("--arm-x0", type=Path, action="append", default=[],
                   help="ARM64 cdylib-only player, with the output pointer in X0")
    opts = p.parse_args()
    paths = opts.player + opts.full + opts.full_fold_only + opts.slice + opts.arm_x0
    check(len(paths) == len({path.resolve(strict=True) for path in paths}), "duplicate player")
    pb.elf(REF / "game/libgraphwarrust.so", "linux", token_probe=execute)
    pb.elf(REF / "steam/android-2.0.60/libgraphwarrust.so", "android", token_probe=execute)
    for version in pb.WIN:
        pb.windows(REF / f"windows/graphwarrust-{version}.dll", version, token_probe=execute)
    pb.mac(token_probe=execute)
    for path in opts.full_fold_only:
        check(path.suffix == ".dll", path)
        pb.windows(path, str(path), token_probe=partial(execute, fold_full=True))
    for path in opts.arm_x0:
        pb.elf(path, str(path), token_probe=partial(execute, x0_out=True))
    for paths, prev, control in ((opts.player, False, False), (opts.full, False, True),
                                 (opts.slice, True, False)):
        for path in paths:
            check(path.suffix in (".dll", ".so"), path)
            load = pb.windows if path.suffix == ".dll" else pb.elf
            load(path, str(path), prev, token_probe=partial(execute, control=control))


if __name__ == "__main__":
    main()
