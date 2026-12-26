#!/usr/bin/env python3
"""Check original shot state, staging, ownership and transfer on four 2.0.60 images.

The room and AI pass a calculator with six handles. The path is the only
result variant that owns a point vector. Exclude the final three padding
bytes when comparing its staging record with the value in the output Vec.
"""

import argparse
from collections import defaultdict
from pathlib import Path
import struct
import subprocess
import capstone as c
from unicorn import UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ, UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86
from unicorn.x86_const import (
    UC_X86_REG_RDI as DI,
    UC_X86_REG_RSI as SI,
    UC_X86_REG_RSP as SP,
    UC_X86_REG_RAX as AX,
    UC_X86_REG_RIP as IP,
)
from linux_oracle import REF_DIR, _require
from room_cycle_oracle import Room
from shot_player_oracle import observe_locks
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from evolutionator_oracle import Evolutionator, AndroidEvolutionator, ZERO, HIGH, ScoringCases
import contact_sites


class Mac(ScoringCases, MachMachine):
    def __init__(self, image):
        MachMachine.__init__(self, image, lse=True)
        self.hash_key = image.one(contact_sites.SYMBOLS[contact_sites.HASH])
        self.locks = {}
        self.blocks = mac_imports(self, mutexes=self.locks, random_bytes=bytes(range(16)))
        ctrl = self.alloc(32)
        self.wr(ctrl, b"\xff" * 32)
        self.empty = struct.pack("<4Q", ctrl, 0, 0, 0)
        self.solve = image.one(
            "<graphwarrust::graphwar_shot_calculator::GraphwarShotCalculator>::calculate_shot_results"
        )
        self.obj = self.alloc(96)
        self.ret = self.alloc(24)

    def calculate(self):
        if self.arm:
            self.uc.reg_write(arm.UC_ARM64_REG_X8, self.ret)
            self.invoke(self.solve, self.obj + 24, max_steps=30000000)
        else:
            self.invoke(self.solve, self.ret, self.obj + 24, max_steps=30000000)


def board(m, flags):
    """Match the input tables and mask across ABIs, including their mutex headers."""
    n, step = 2, 0.5
    header = 32 if isinstance(m, Mac) else 24
    mask, pos, life, turn, fun, team = [m.alloc(x + header) for x in (24, 48, 96, 96, 48, 48)]
    for arc in (mask, pos, life, turn, fun, team):
        m.wr(arc, struct.pack("<QQ", 4, 1))
    wall = bytearray([255] * 600000)
    for x in range(400, 601, 10):
        wall[300000 + x] = 0
    m.wr(mask + header, m.vector(len(wall), bytes(wall)))
    units = [
        (101, -2.0, 0.0, 0.45, 0),
        (102, 2.0, 0.0, 0.45, 1),
        (103, 1.0, 0.02, 0.45, 0),
        (104, 0.0, 2.0, 0.4, 1),
    ]
    active = [x[0] for x in units[:n]]
    m.table(pos + header, [struct.pack("<I4xddd", k, x, y, r) for k, x, y, r, t in units])
    m.table(life + header, [struct.pack("<II", k, 1) for k, *_ in units])
    m.table(life + header + 48, [])
    players = list(range(7, 7 + n))
    m.wr(turn + header, m.ids(players) + struct.pack("<QII", 0, 1, 240))
    m.table(
        turn + header + 40,
        [struct.pack("<I4x", p) + m.ids([u]) + bytes(8) for p, u in zip(players, active)],
    )
    m.wr(turn + header + 88, b"\x01")
    # Non-null, empty buffers work on both compilers. The Option<Vec<_>>
    # None niche differs between the original and recent rustc releases.
    empty = b"".join(struct.pack("<3Q", 0, a, 0) for a in (1, 1, 8))
    m.table(fun + header, [m.state(k, ZERO)[:32] + empty + bytes(16) for k in active])
    m.table(team + header, [struct.pack("<II", k, t) for k, x, y, r, t in units])
    m.wr(m.obj + 24, struct.pack("<d6Q4B4x", step, mask, pos, life, turn, fun, team, *flags))
    return (mask, pos, life, turn, fun, team)


def engines(macs):
    yield "linux", Evolutionator()
    yield "android", AndroidEvolutionator()
    for k, image in macs.items():
        yield k, Mac(image)


# FunctionResult.flip store, Path.points pointer store, free, drop GraphwarShotCalculator,
# drop IntoIter<FunctionResult>, drop Vec<GraphwarShotResult>.
SITES = {
    "linux": (0x3C2D89, 0x3C50E0, 0x528070, 0x47D6A0, 0x3C7500, 0x3C7360),
    "android": (0x3B5894, 0x3B704C, 0x4D93F4, 0x4B3E98, 0x3B9104, 0x3B8F6C),
    "x86_64": (0xDF048, 0xE11F6, 0x1963D0, 0x17A130, 0xDB490, 0xDABE0),
    "arm64": (0x9DD18, 0x9F40C, 0x174074, 0x8032C, 0x9B0CC, 0x9A4EC),
}


def original(tag, m, flags):
    src, dst, free, dcalc, diter, dvec = SITES[tag]
    arcs = board(m, flags=flags)
    if tag == "linux":
        m.acquisitions, _ = observe_locks(m, arcs, 0x3C2530)
    arm64 = tag in ("arm64", "android")
    pc_id = arm.UC_ARM64_REG_PC if arm64 else x86.UC_X86_REG_RIP
    args = (
        (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2)
        if arm64
        else (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX)
    )
    frees = []

    def remember(uc, *_):
        frees.append(tuple(uc.reg_read(r) for r in args))

    m.uc.hook_add(UC_HOOK_CODE, remember, begin=free, end=free)
    emitted = {}
    staged = {}
    writes = []
    reads = set()

    def trace_reads(uc, access, addr, width, value, base):
        if addr <= base + 28 < addr + width:
            reads.add((hex(uc.reg_read(pc_id)), addr - base, width))

    def wr(uc, act, addr, width, value, user):
        pc = uc.reg_read(pc_id)
        if pc == src:
            _require((width == 1 and value in (0, 1)), "invalid staged direction")
            base = addr - 28
            row = m.rd(base, 28) + bytes([value])
            cap, ptr, n, owner, flip = struct.unpack("<QQQIB", row)
            _require(
                (0 < n <= cap and (owner, flip) in ((101, 0), (102, 1))),
                "invalid point count or owner/direction pair",
            )
            _require(ptr not in staged, "two staged paths share the same point buffer")
            staged[ptr] = (base, cap, n, owner, flip)
            uc.hook_add(UC_HOOK_MEM_READ, trace_reads, begin=base, end=base + 31, user_data=base)
        elif pc == dst and value in staged:
            base, *_ = staged[value]
            emitted[value] = (addr - 8, m.rd(base, 29))
        if addr in arcs:
            writes.append((arcs.index(addr), width, value))

    m.uc.hook_add(UC_HOOK_MEM_WRITE, wr)
    m.calculate()
    m.read_results(m.ret)
    _require(writes == [], writes)
    cap, vec, n = struct.unpack("<QQQ", m.rd(m.ret, 24))
    _require(
        (len(staged) == len(emitted) == 2 and set(staged) == set(emitted)),
        "staged and emitted point pointers differ",
    )
    pbase = next(iter(staged.values()))[0]
    _require(
        [v[0] - pbase for v in staged.values()] == [0, 32],
        "unexpected intermediate record stride",
    )
    _require(
        len(set((x[1] for x in staged.values()))) == 1,
        "unexpected capacity change",
    )
    _require((pbase, 4 * 32, 8) in frees, (hex(pbase), frees))
    _require(
        not any(ptr in staged for ptr, _, _ in frees),
        "path points freed before result destruction",
    )
    rec = []
    points = []
    for i, ev in enumerate(m.events):
        p = vec + 32 * i
        k = m.rq(p)
        if ev[0] == "path":
            ptr = m.rq(p + 8)
            _require((p, m.rd(p, 29)) == emitted[ptr], "path contents changed during transfer")
            _, capacity, initial, owner, flip = staged[ptr]
            _require(
                (k == capacity and ev[1] == owner and m.rd(p + 28, 1) == bytes([flip])),
                "emitted path header mismatch",
            )
            _require(
                (initial == 55 and ev[2] == (1 if flags[2] else 55)),
                "unexpected wall truncation",
            )
            points.append(m.rd(ptr, 16 * ev[2]))
            rec.append((owner, flip, initial, ev[2]))
        else:
            _require(
                k == HIGH + ["obstacle", "hit", "miss", "count"].index(ev[0]),
                "unexpected result discriminant",
            )
    _require(len(rec) == 2, "missing path")
    _require(
        [(owner, flip) for owner, flip, _, _ in rec] == [(101, 0), (102, 1)],
        "unexpected shooter or direction order",
    )
    _require(
        {(offset, width) for _, offset, width in reads} == {(28, 1), (24, 8)},
        "unexpected direction access width",
    )
    _require(reads == READS[tag], (tag, sorted(reads)))
    if isinstance(m, Mac):
        _require(sum(m.locks.values()) == 0, "unreleased Mac lock")
    frees.clear()
    m.invoke(dvec, m.ret)
    _require(frees == [(ptr, v[1] * 16, 8) for ptr, v in staged.items()] + [(vec, cap * 32, 8)], frees)
    m.invoke(dcalc, m.obj + 24)
    _require(writes == [(i, 8, 3) for i in range(6)], writes)
    _require(
        [m.rq(arc) for arc in arcs] == [3] * 6, "unexpected strong reference count after calculator drop"
    )
    # Drive this destructor independently, leaving zero, one or two unconsumed elements.
    for remaining in (0, 1, 2):
        raw = m.alloc(128)
        start = m.alloc(32)
        want = []
        for i in range(2):
            block = m.alloc((4 + i) * 16)
            m.wr(raw + 32 * i, struct.pack("<QQQIB3x", 4 + i, block, 3, 101 + i, i))
            if i >= 2 - remaining:
                if isinstance(m, Mac):
                    m.blocks[block] = (4 + i) * 16
                want.append((block, (4 + i) * 16, 8))
        m.wr(start, struct.pack("<QQQQ", raw, raw + 32 * (2 - remaining), 4, raw + 64))
        if isinstance(m, Mac):
            m.blocks[raw] = 128
        frees.clear()
        m.invoke(diter, start)
        _require(frees == want + [(raw, 128, 8)], frees)
    cells = m.rd(m.rq(arcs[0] + (32 if isinstance(m, Mac) else 24) + 8), 600000)
    return rec, m.events, points, cells


READS = {
    "linux": {("0x3c3f85", 28, 1), ("0x3c511c", 24, 8)},
    "android": {("0x3b6404", 28, 1), ("0x3b7078", 24, 8)},
    "x86_64": {("0xe013e", 28, 1), ("0xe1242", 24, 8)},
    "arm64": {("0x9e80c", 28, 1), ("0x9f440", 24, 8)},
}
STATES = ((0, 0, 0, 1), (0, 0, 1, 0), (1, 0, 1, 0), (0, 1, 0, 1))
BASE = "graphwarrust::graphwar_shot_calculator::"
TYPES = (
    BASE + "GraphwarShotCalculator",
    "alloc::vec::into_iter::IntoIter<" + BASE + "FunctionResult>",
    "alloc::vec::Vec<" + BASE + "GraphwarShotResult>",
)


def verify_types(macs):
    arm_symbols = subprocess.check_output(
        ["nm", "-S", REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"]
    )
    lines = [line for line in arm_symbols.splitlines() if b"graphwar_shot_calculator" in line]
    names = subprocess.check_output(["c++filt", "-s", "rust"], input=b"\n".join(lines)).decode()
    actual = {
        (int(line.split()[0], 16), line.split(None, 3)[3].rsplit("::h", 1)[0])
        for line in names.splitlines()
    }
    for pc, ty in zip(SITES["android"][3:], TYPES):
        _require((pc, "core::ptr::drop_in_place<" + ty + ">") in actual, ("android", hex(pc), ty))
    for arch, image in macs.items():
        md = (
            c.Cs(c.CS_ARCH_X86, c.CS_MODE_64)
            if arch == "x86_64"
            else c.Cs(c.CS_ARCH_ARM64, c.CS_MODE_ARM)
        )
        names = defaultdict(set)
        for s, pcs in image.names.items():
            for v in pcs:
                names[v].add(s)
        for addr, ty in zip(SITES[arch][3:], TYPES):
            _require(addr in image.names["core::ptr::drop_glue::<" + ty + ">"], (arch, hex(addr), ty))
        dcalc = SITES[arch][3]
        calls = []
        for i in md.disasm(image.span(dcalc), dcalc):
            if i.mnemonic not in ("call", "jmp", "bl", "b") or not i.op_str.lstrip("#").startswith("0x"):
                continue
            target = int(i.op_str.lstrip("#"), 16)
            if any(n.endswith(">::drop_slow") and "graphwarrust::" in n for n in names[target]):
                calls.append(target)
            if len(calls) == 6:
                break
        _require(len(calls) == 6, (arch, calls))
        for target, ty in zip(calls, ("Obstacle", "PlanePos", "Life", "Turn", "Function", "Team")):
            module = "plane_pos" if ty == "PlanePos" else ty.lower()
            name = f"<alloc::sync::Arc<std::sync::poison::mutex::Mutex<graphwarrust::graphwar_{module}_manager::Graphwar{ty}Data>>>::drop_slow"
            _require(name in names[target], (arch, hex(target), name))


class FastRoom(Room):
    def invoke(self, addr, *args, max_steps=None):
        return self.invoke_sparse(addr, *args)


def room(right):
    g = FastRoom(right, False, 1.0, 0.0, 100)
    seq = []
    state = {}
    reads = set()

    def step(uc, pc):
        seq.append(pc)
        if pc == 0x47155D:
            _require(
                (uc.reg_read(DI), uc.reg_read(SI)) == (48, 8),
                "unexpected obstacle allocation layout",
            )
        elif pc == 0x47156C:
            state["clone"] = uc.reg_read(AX)
        elif pc == 0x471825:
            sp = uc.reg_read(SP)
            state["ret"] = sp + 0xB8
            state["obj"] = sp + 0x48
            _require(
                (uc.reg_read(DI) == state["ret"] and uc.reg_read(SI) == state["obj"]),
                "unexpected output or calculator pointer",
            )
            _require(
                g.rq(state["obj"] + 8) == state["clone"],
                "calculator did not retain the copied obstacle data",
            )
        elif pc == 0x47182B:
            vec = g.rq(state["ret"] + 8)
            n = g.rq(state["ret"] + 16)
            state.update(vec=vec, n=n)
            items = [vec + 32 * i for i in range(n) if g.rq(vec + 32 * i) < (1 << 63)]
            _require(len(items) == 1, "expected one path")
            p = items[0]
            _require(
                g.u32(p + 24) == (74 if right else 71),
                "unexpected shooter",
            )
            _require(g.rd(p + 28, 1) == bytes([right]), "unexpected path direction")

            def read(u, access, addr, size, value, _):
                reads.add((hex(u.reg_read(IP)), addr - p, size))

            uc.hook_add(UC_HOOK_MEM_READ, read, begin=p, end=p + 31)
        elif pc in (0x471AD6, 0x47D6A0):
            _require(uc.reg_read(DI) == state["obj"], "wrong calculator sent for destruction")
            _require(
                (g.rq(g.gsm + 56) == state["vec"] and g.rq(g.gsm + 64) == state["n"]),
                "room lost the returned vector",
            )

    pcs = [0x47155D, 0x47156C, 0x471825, 0x47182B, 0x471AD6, 0x47D6A0]
    for pc in pcs:
        g.trace(pc, step)
    g.turn_cycle(right, "x-x")
    _require((len(g.configs) == 1 and seq == pcs), (g.configs, seq))
    _require({(pc, w) for pc, off, w in reads if off == 24} == {("0x471953", 4), ("0x472824", 4)}, reads)
    _require(all(off + w <= 28 for _, off, w in reads), "room read a path direction or padding")
    print("right", right, "flags", g.configs, "Path reads (pc,offset,width)", sorted(reads))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Run all checks (default)")
    parser.add_argument("--player", type=Path, help="Also run the optimized unstripped Linux player")
    parser.add_argument(
        "--previous", type=Path, help="Pre-fix Linux build for the two negative controls"
    )
    args = parser.parse_args()
    if args.previous and not args.player:
        parser.error("--previous requires --player")
    macs = images()
    verify_types(macs)
    for right in (False, True):
        room(right)
    if args.player:
        from shot_player_oracle import Solver

        solver = Solver(args.player)
        if args.previous:
            Solver(args.previous).reject_previous(board)
    for flags in STATES:
        reference = None
        for name, m in engines(macs):
            result = original(name, m, flags)
            if name == "linux":
                linux_trace = m.acquisitions
                _require(linux_trace.count("sample:PFT") == 2, linux_trace)
            if reference is not None:
                _require(reference == result, (name, flags, "originals differ"))
            else:
                reference = result
        if args.player:
            solver.check(board, flags, reference, linux_trace)
        print("verified", flags, reference[0], [event[0] for event in reference[1]])
    print("4 originals, 2 room turns, 16 solves and 48 iterator drops")
    if args.player:
        solver.check_score(board)


if __name__ == "__main__":
    main()
