"""Trace the Linux obstacle loop even when a path ends without touching a wall.

The left/right/one/equal/blocked/missing runs leave sampling untouched.
zero/zeros inject empty lengths before reading the enabled flag. The index
test enters one isolated original loop iteration with sparse guest memory.
Neither of the latter interventions represents ordinary gameplay.
"""

import argparse
from pathlib import Path
import struct

from capstone.x86_const import X86_OP_MEM, X86_REG_RIP
from v3_gap_b6_backend_drop import disasm_x64, resolve_x64_call
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
import unicorn.x86_const as x86

from evolutionator_oracle import Evolutionator
from linux_oracle import LinuxOracle, _require
from shot_player_oracle import Solver
from shot_state_oracle import board

# Lengths after sampling or explicit empty-length injection, before clipping.
LENGTHS = {
    "left": (7, 55),
    "right": (55, 7),
    "one": (55, 1),
    "equal": (55, 55),
    "blocked": (55, 55),
    "missing": (),
    "zero": (0, 55),
    "zeros": (0, 0),
}


def registers(uc, *names):
    return tuple(uc.reg_read(getattr(x86, "UC_X86_REG_" + r)) for r in names)


def watch(m, case):
    mask, pos, _, _, fun, _ = board(m, (0, 0, 1, 0))
    pixels = m.rq(mask + 32)
    if case != "blocked":
        m.wr(pixels, b"\xff" * 600_000)
    if case == "missing":
        m.table(fun + 24, [])
    if case in ("left", "right", "one"):
        owner = 101 if case == "left" else 102
        x = {"left": 22.0, "right": -22.0, "one": -24.9}[case]
        (p,) = (p for p in LinuxOracle.buckets(m, pos + 24, 32) if m.u32(p) == owner)
        m.wr(p + 8, struct.pack("<d", x))

    candidates = set()
    inside, locks, frees, injected = [], [], [], []
    active = False

    def memory(uc, op, a, width, v, *_):
        nonlocal active
        if a == mask + 16 and op != UC_MEM_READ:
            locks.append(v)
            active = bool(v)
        elif active and width == 1:
            inside.append((a, None if op == UC_MEM_READ else v))
        if case not in ("zero", "zeros"):
            return
        if not locks and width == 8 and v == 55 and op != UC_MEM_READ:
            candidates.add(a)
        if a == m.obj + 24 + 58 and op == UC_MEM_READ:
            for p in sorted(candidates):
                cap, _, n, k, flip = struct.unpack("<QQQIB", m.rd(p - 16, 29))
                if n == 55 and cap >= n and (k, flip) in ((101, 0), (102, 1)):
                    if case == "zeros" or k == 101:
                        m.wr(p, bytes(8))
                        injected.append(k)

    def free(uc, *_):
        p, n, align = registers(uc, "RDI", "RSI", "RDX")
        if (n, align) == (2, 1):
            frees.append((p, tuple(m.rd(p, 2)), active))

    player = isinstance(m, Solver)
    d = m.one("__rustc::__rust_dealloc") if player else 0x528070
    m.uc.hook_add(UC_HOOK_CODE, free, begin=d, end=d)
    m.uc.hook_add(UC_HOOK_MEM_WRITE | UC_HOOK_MEM_READ, memory)
    if player:
        m.invoke(m.solve, m.ret, m.obj + 24)
    else:
        m.calculate()
    m.read_results(m.ret)
    _require(locks == [1, 0], (case, locks))
    _require(injected == {"zero": [101], "zeros": [101, 102]}.get(case, []), injected)
    lengths = LENGTHS[case]
    blocked = case == "blocked"
    paths = [(e[1], e[2]) for e in m.events if e[0] == "path"]
    expected = (1, 1) if blocked else lengths
    _require(paths == list(zip((101, 102), expected)), (case, paths))
    checks = sum(pixels <= p < pixels + 600_000 and v is None for p, v in inside)
    _require(checks == sum(expected), (case, checks))
    if lengths:
        _require(len(frees) == 1, (case, "expected one stop table release", frees))
        ((base, bits, held),) = frees
        _require(not held)
        reads, writes = [], []
        for p, v in inside:
            if p in (base, base + 1):
                if v is None:
                    reads.append(p - base)
                else:
                    writes.append((len(reads) - 1, p - base, v))
        _require(reads == [0, 1] * max(lengths), (case, reads))
        marks = [
            (0 if blocked else n, j)
            for j, n in enumerate(lengths)
            if blocked or n < max(lengths)
        ]
        _require(writes == [(i * 2 + j, j, 1) for i, j in marks], (case, writes))
        _require(bits == tuple(int(blocked or n < max(lengths)) for n in lengths), bits)
        print(case, paths, "reads", len(reads), "marks", marks, "mask", checks)
    else:
        _require(not frees and not m.events, (frees, m.events))
        print(case, "lock/unlock, no flags freed")
    return m.events, m.flips


def check_panic(m, site):
    a, b, c, d = registers(m.uc, "RDI", "RSI", "RCX", "R8")
    _require(m.rq(0x9BA678) == 0x925430)
    _require(m.rd(a, b) == b"called `Result::unwrap()` on an `Err` value")
    _require(m.rq(c + 24) == 0x3BDA40 and m.rd(0x1BE240, 15) == b"TryFromIntError")
    file, size, line, col = struct.unpack("<QQII", m.rd(d, 24))
    _require(
        m.rd(file, size) == b"src/graphwar_shot_calculator.rs" and (line, col) == site
    )


def hit_branch(i, site):
    # Start at the radius comparison, after computing distance in either direction.
    m = Evolutionator()
    sp = m.top - 0x200
    event = m.alloc(32)
    m.wr(sp, bytes(0x200))
    m.wr(sp + 0x10, struct.pack("<3Q", 1, event, 0))
    m.wr(sp + 0xF8, struct.pack("<I", 103))
    m.uc.reg_write(x86.UC_X86_REG_RSP, sp)
    m.uc.reg_write(x86.UC_X86_REG_R15, i)
    m.uc.reg_write(
        x86.UC_X86_REG_XMM0, int.from_bytes(struct.pack("<d", 0.45), "little")
    )
    m.uc.reg_write(x86.UC_X86_REG_XMM1, 0)
    m.uc.hook_add(
        UC_HOOK_CODE, lambda uc, *_: uc.emu_stop(), begin=0x3C533A, end=0x3C533A
    )
    m.uc.emu_start(site, 0x3C4367, count=100)
    (end,) = registers(m.uc, "RIP")
    panic = i > 0xFFFFFFFF
    _require(end == (0x3C533A if panic else 0x3C4367), hex(end))
    if panic:
        check_panic(m, (307, 134))
        _require(not m.rq(sp + 0x20))
    else:
        m.read_results(sp + 0x10)
        _require(m.events == [["hit", 103, i]], m.events)
    print(hex(i), "target", hex(site), hex(end))


def index_branch(i, exhausted, clear):
    # One x86_64 iteration. Map only the addressed point, never a 64 GiB path.
    m = Evolutionator()
    mask = board(m, (0, 0, 1, 0))[0]
    sp, flags, paths, xy = m.top - 0x200, m.alloc(1), m.alloc(32), m.alloc(32)
    m.wr(sp, bytes(0x200))
    n = i + int(not exhausted)
    m.wr(paths, struct.pack("<QQQIB", n, xy, n, 101, 0))
    m.wr(flags, b"\x00")
    for off, val in (
        (8, flags),
        (0x40, 32),
        (0xB0, 1),
        (0xB8, m.alloc(32)),
        (0x110, 1),
        (0x170, mask),
    ):
        m.wr(sp + off, struct.pack("<Q", val))
    for reg, v in (("RSP", sp), ("R14", paths), ("RCX", i), ("RBP", mask), ("RBX", 1)):
        m.uc.reg_write(getattr(x86, "UC_X86_REG_" + reg), v)
    p = xy + 16 * i
    m.uc.mem_map(p & ~4095, 8192)
    m.wr(p, struct.pack("<dd", -2.0, 0.0))
    if clear:
        m.wr(m.rq(mask + 32) + 300460, b"\xff")
    m.uc.hook_add(
        UC_HOOK_CODE, lambda uc, *_: uc.emu_stop(), begin=0x3C3A80, end=0x3C3A80
    )
    m.uc.emu_start(0x3C3786, 0x3C3770, count=500)
    (end,) = registers(m.uc, "RIP")
    hit = not (exhausted or clear)
    panic = hit and i > 0xFFFFFFFF
    _require(end == (0x3C3A80 if panic else 0x3C3770), hex(end))
    _require(m.rq(sp + 0xC0) == int(hit and not panic))
    _require(m.rd(flags, 1) == bytes([int((hit and not panic) or exhausted)]))
    if panic:
        check_panic(m, (189, 161))
    elif hit:
        _require(m.u32(m.rq(sp + 0xB8) + 28) == i)
    print(hex(i), "end" if exhausted else "clear" if clear else "wall", hex(end))


def checked_sites(m):
    # Locate the two unwrapping sites in an optimized player, independently
    # of its symbol addresses and the source line numbers in this checkout.
    names = dict(m.symbols)
    end = min(pc for pc in names if pc > m.solve)
    ptr = {}
    sites = []
    for ins in disasm_x64(m.rd(m.solve, end - m.solve), m.solve):
        if ins.mnemonic == "lea":
            dst, src = ins.operands
            if src.type == X86_OP_MEM and src.mem.base == X86_REG_RIP:
                ptr[ins.reg_name(dst.reg)] = ins.address + ins.size + src.mem.disp
        if ins.mnemonic != "call":
            continue
        target = resolve_x64_call(ins, m.relative_slots)
        fn = m.relative_slots.get(ptr.get("rcx", 0) + 24)
        if "TryFromIntError" in names.get(fn, ""):
            _require(
                target and "result::unwrap_failed" in names.get(target[0], ""), target
            )
            _require(
                m.rd(ptr["rdi"], 43) == b"called `Result::unwrap()` on an `Err` value"
            )
            file, size, line, col = struct.unpack("<QQII", m.rd(ptr["r8"], 24))
            _require(m.rd(file, size) == b"src/graphwar_shot_calculator.rs")
            sites.append((hex(ins.address), line, col))
        ptr.clear()
    print("solver integer unwrap sites", sites)
    _require(len(sites) == 2 and sites[0][1] != sites[1][1], sites)


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, action="append", default=[])
    args = parser.parse_args()
    for i in (0xFFFFFFFF, 0x100000000):
        for site in (0x3C41C9, 0x3C42C5):
            hit_branch(i, site)
        for exhausted, clear in ((True, False), (False, True), (False, False)):
            index_branch(i, exhausted, clear)
    for path in args.player:
        checked_sites(Solver(path))
    for case in LENGTHS:
        expected = watch(Evolutionator(), case)
        for path in args.player:
            _require(watch(Solver(path), case) == expected, (case, path))


if __name__ == "__main__":
    main()
