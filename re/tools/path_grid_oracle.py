"""Run 2.0.60 Linux grid searches, trace key writes and check both macOS callers.

Use --player to compare an unstripped optimized Linux build on the same tables.
Use --tuple-player for the intermediate V32 grid with tuple directions.
With --previous, exercise the tuple-key implementation as a negative control.
"""

import argparse
import struct
from itertools import product
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RSP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import (
    UC_X86_REG_RAX as AX,
    UC_X86_REG_RCX as CX,
    UC_X86_REG_RDX as DX,
    UC_X86_REG_RDI as DI,
    UC_X86_REG_RSI as SI,
    UC_X86_REG_RSP as SP,
    UC_X86_REG_RIP as IP,
)

from grid_sites import (
    CALCULATE,
    GROW,
    GROW_TYPES,
    INSERTIONS,
    OCCUPANTS,
    RESULT,
    SEEN,
    check_growth,
    grow,
    insert,
)
from level_generator_oracle import Oracle
from linux_oracle import REF_DIR, SHA256, LinuxOracle, _require
from macos_symbols import images
from player_machine import Machine, player_elf_machines
from scoring_inputs import ScoringInputs
from v2_task_d12_calls import LinuxElf
from v3_gap_b6_backend_drop import disasm_x64, resolve_x64_call


def vec(m, p, stride=4):
    cap, ptr, n = struct.unpack("<3Q", m.rd(p, 24))
    _require(n <= cap <= 128, (cap, n))
    return list(
        x[0] if stride == 4 else x
        for x in struct.iter_unpack("<I" if stride == 4 else "<ii", m.rd(ptr, stride * n))
    )


def coordinates(x, y):
    return struct.unpack("<ii", struct.pack("<II", x & 0xFFFFFFFF, y & 0xFFFFFFFF))


class Grid(LinuxOracle):
    manager = Oracle.manager

    def __init__(self, points, holes, seed):
        super().__init__()
        self.init_event_bus((seed, 45678))
        self.container = self.module_container()
        self.pos = self.manager(0x3C6D30, 0x46A0D0, False)
        self.obs = self.manager(0x3F2360, 0x46A3F0)
        self.weak = self.alloc(8)
        self.wq(self.weak, self.container)
        self.wq(self.container + 8, self.rq(self.container + 8) + 1)
        self.result = self.alloc(48)
        for k, x, y in points:
            p = self.alloc(24)
            self.wr(p, struct.pack("<3d", x, y, 0.5))
            self.invoke(0x3C64C0, self.pos, k, p)
        # All pixels are solid except the requested cell centers.
        pixels = bytearray(600000)
        for x, y in holes:
            _require(-50 <= x < 50 and -30 <= y < 30, (x, y))
            pixels[(305 + 10 * y) * 1000 + 505 + 10 * x] = 255
        arc = self.rq(self.obs + 24)
        _require(self.rq(arc + 40) == len(pixels), "mask length")
        self.wr(self.rq(arc + 32), bytes(pixels))

    def run(self, trace):
        log, rows, keys = [], {}, []
        self.order, self.pushed, self.visited = [], [], []

        def changed(uc, access, addr, width, value, field):
            _require(width == 8, (field, width))
            log.append(field + str(value))

        # Capital P/O = manager Rc strong counts. Lowercase = RefCell borrows.
        for addr, kind in [(self.pos, "P"), (self.obs, "O")]:
            for ptr, label in [(addr - 24, kind), (addr - 8, kind.lower())]:
                self.uc.hook_add(UC_HOOK_MEM_WRITE, changed, label, begin=ptr, end=ptr)

        def recorded(uc, pc):
            sp = uc.reg_read(SP)
            if pc in (0x46759F, 0x4676C4, 0x467858):
                keys.append(uc.reg_read(AX))
                log.append({0x46759F: "result", 0x4676C4: "occupants", 0x467858: "seen"}[pc])
            elif pc == 0x467600:
                self.order = vec(self, sp + 48)
            elif pc == 0x46772B:
                _require(vec(self, sp + 48) == self.order, "inner ID order")
                self.occupants = {}
            elif pc in (OCCUPANTS, SEEN):
                cell = coordinates(uc.reg_read(SI), uc.reg_read(DX))
                if pc == OCCUPANTS:
                    self.occupants[cell] = uc.reg_read(CX)
                    log.append("place")
                else:
                    self.pushed.append(cell)
            elif pc == 0x46793B:
                # The first two grow sites create this independent direction Vec.
                _require(self.rq(sp + 128) == 4, "direction capacity")
                _require(vec(self, sp + 128, 8) == [(0, 1), (0, -1)], "vertical directions")
                self.current = uc.reg_read(DX)
                log.append("origin")
            elif pc == 0x4679CE:
                _require(self.rq(sp + 8) == 4 and not self.rq(sp + 24), "initial stack capacity")
            elif pc == GROW and self.rq(sp) in (0x4678B1, 0x4679CE):
                p = uc.reg_read(DI)
                _require(self.rq(p) == self.rq(p + 16) == 0, "initial grow")
                log.append("directions" if self.rq(sp) == 0x4678B1 else "stack")
            elif pc == 0x3F15B0:
                _require(uc.reg_read(DI) == self.obs, "wrong obstacle manager")
                raw = self.rd(uc.reg_read(SI), 16)
                cell = tuple(int(2 * a - 0.5) for a in struct.unpack("<dd", raw))
                _require(raw == struct.pack("<dd", *(i * 0.5 + 0.25 for i in cell)), "non-center query")
                self.visited.append(cell)
                log.append("probe")
            elif pc == 0x528070:
                label = {
                    0x46781B: "ids-",
                    0x467A64: "dir-",
                    0x467A9E: "seen-",
                    0x467ABC: "stack-",
                    0x467AF8: "occupants-",
                    0x468602: "outer-",
                }.get(self.rq(sp))
                if label:
                    log.append(label)
            elif pc == RESULT:
                k = uc.reg_read(DX)
                _require(k == self.current and k not in rows, k)
                row = vec(self, uc.reg_read(CX))
                _require(row == [self.occupants[c] for c in self.visited if c in self.occupants], row)
                _require(
                    len(self.pushed) == len(set(self.pushed)) == len(self.visited)
                    and set(self.pushed) == set(self.visited),
                    "duplicate or missing grid cell",
                )
                rows[k] = (row, self.pushed, self.visited)
                if trace:
                    print(" ", k, "insert", self.pushed, "probe", self.visited, "found", row)
                self.pushed, self.visited = [], []
                log.append("row")

        for pc in (
            0x46759F,
            0x4676C4,
            0x467858,
            0x467600,
            0x46772B,
            OCCUPANTS,
            SEEN,
            0x46793B,
            0x4679CE,
            GROW,
            0x3F15B0,
            0x528070,
            RESULT,
        ):
            self.trace(pc, recorded)
        self.invoke_sparse(CALCULATE, self.result, self.weak)
        table = {self.u32(b): vec(self, b + 8) for b in self.buckets(self.result, 32)}
        _require(table == {k: v[0] for k, v in rows.items()} and list(rows) == self.order, rows)
        _require(keys == list(range(keys[0], keys[0] + 1 + 2 * len(table))), keys)
        expected = ["P3", "result", "p1"]
        for _, _, visited in rows.values():
            expected += ["P4", "O3", "occupants", "p2"] + ["p3", "place", "p2"] * len(rows)
            expected += ["ids-", "p1", "seen", "directions", "p2", "origin", "p1", "stack"]
            expected += ["o1", "probe", "o0"] * len(visited)
            expected += ["dir-", "seen-", "stack-", "occupants-", "O2", "P3", "row"]
        expected += (["outer-"] if rows else []) + ["p0", "P2"]
        _require(expected == log, ("operation order", expected, log))
        self.scope = log
        return rows


def cases():
    yield "empty", [], [], 1
    yield (
        "cross",
        [(1, 0.1, 0.1), (2, -0.6, 0.1), (3, 0.6, 0.1), (4, 0.1, -0.6), (5, 0.1, 0.6)],
        [(0, 0)],
        1,
    )
    for seed in (1, 77):
        yield "same-" + str(seed), [(7, -0.1, -0.1), (8, 0.1, 0.1)], [], seed
    yield (
        "edges",
        [
            (1, 24.6, 14.6),
            (2, 25.1, 14.6),
            (3, 24.6, 15.1),
            (4, -25.1, -15.1),
            (5, -25.6, -15.1),
            (6, -25.1, -15.6),
        ],
        [(49, 29), (-50, -30)],
        1,
    )
    yield (
        "turn",
        [(1, 0.1, 0.1), (2, 0.6, 2.1)],
        [(0, 0), (1, 0), (1, 4), *((2, y) for y in range(5))],
        1,
    )
    yield (
        "mesh",
        [(1, 0, 0), (2, -0.5, 0.5), (3, 0.5, 0.5), (4, 0.5, -0.5), (5, -0.5, -0.5)],
        [(x, y) for x in range(-1, 2) for y in range(-1, 2)],
        1,
    )


# Literal rows and query totals observed on the pinned Linux library.
EXPECTED = {
    "empty": ({}, 0),
    "cross": ({1: [1, 2, 3, 4, 5], 2: [2], 3: [3], 4: [4], 5: [5]}, 9),
    "same-1": ({7: [8], 8: [8]}, 2),
    "same-77": ({7: [7], 8: [7]}, 2),
    "edges": ({1: [1, 2, 3], 2: [2], 3: [3], 4: [4, 5, 6], 5: [5], 6: [6]}, 14),
    "turn": ({1: [1], 2: [2]}, 35),
    "mesh": (
        {
            1: [1, 5, 2, 4, 3],
            2: [2, 3, 4, 1, 5],
            3: [3, 2, 5, 1, 4],
            4: [4, 5, 2, 1, 3],
            5: [5, 4, 3, 1, 2],
        },
        105,
    ),
}


def check_sites():
    e = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    check_growth(e)
    _require(e.callees_of(OCCUPANTS) == {0x47E750, 0x496010}, "occupants")
    _require(e.callees_of(SEEN) == {0x47E750, 0x495A30}, "seen")
    _require({0x47DEC0, 0x48B790} <= e.callees_of(RESULT), "result")
    locs = [(45, 108), (49, 38), (59, 108), (60, 113), (65, 45), (66, 48), (86, 37), (86, 70), (105, 71)]
    _require(
        e.fn_locations(CALCULATE) == [("src/graphwar_path_calculator.rs", *p) for p in locs], "locations"
    )
    for arch, m in images().items():
        start = m.one(
            "<graphwarrust::graphwar_path_calculator::GraphwarPathCalculator>::calculate_paths"
        )
        [shared] = {m.one(grow(t)) for t in GROW_TYPES}
        codes = Cs(CS_ARCH_X86, CS_MODE_64) if arch == "x86_64" else Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        calls = [
            int(arg.lstrip("#"), 16)
            for _, _, op, arg in codes.disasm_lite(m.span(start), start)
            if op in ("call", "bl") and arg.lstrip("#").startswith("0x")
        ]
        targets = [m.one(insert(*INSERTIONS[a])) for a in (OCCUPANTS, SEEN, RESULT)] + [shared]
        _require([calls.count(q) for q in targets] == [1, 4, 1, 6], arch)
        print(arch, hex(start), "occupants, seen, result, shared grow", *map(hex, targets))


def missing_origin():
    # Artificially change only the ID at the second get_position call site.
    class Stopped(Exception):
        pass

    g = Grid([(1, 0, 0)], [], 1)

    def capture(uc, pc):
        loc = uc.reg_read(DI)
        _require(g.rd(g.rq(loc), g.rq(loc + 8)) == b"src/graphwar_path_calculator.rs", loc)
        _require((g.u32(loc + 16), g.u32(loc + 20)) == (86, 70), "missing origin")
        raise Stopped

    _require(g.rq(0x9BA870) == 0x925410 and b"Option::unwrap" in g.rd(0x2A8EAD, 43), "unwrap")
    g.trace(0x46793B, lambda uc, _: uc.reg_write(DX, 2))
    g.trace(0x925410, capture)
    try:
        g.invoke_sparse(CALCULATE, g.result, g.weak)
    except Stopped:
        print("synthetic missing origin -> Option::unwrap at 86:70")
        return
    raise AssertionError("expected unwrap failure")


SEEDS = (
    (0x0123456789ABCDEF, 0xFEDCBA9876543210),
    (77, 45678),
    (0x8000000000000001, 0x7FFFFFFFFFFFFFFF),
    (0x7108, 0x6FA56A0B424241AF),
)
LOW, HIGH = -(1 << 31), (1 << 31) - 1
CELLS = (
    (0, 0),
    (-1, 0),
    (0, -1),
    (49, 29),
    (-50, -30),
    (LOW, HIGH),
    (HIGH, LOW),
    (LOW, LOW),
    (0x1020304, -0x11223344),
)
V32 = "gw2_rebuild::graphwar_path_calculator::V32"


def calls(m, pc, n):
    for addr, size, op, arg in Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(m.rd(pc, n), pc):
        if op == "call":
            yield addr + size, int(arg, 16)


def inline_inserts(m):
    """Distinguish inlined insertions from read-only lookups in calculate_paths."""
    end = min(pc for pc, _ in m.symbols if pc > m.path)
    code = disasm_x64(m.rd(m.path, end - m.path), m.path)
    indices = {i.address: n for n, i in enumerate(code)}
    hasher = "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one"
    hashes = {m.one(f"{hasher}::<&{key}>"): key for key in (V32, "u32")}
    reserves = {}
    for role, (k, v) in (
        (OCCUPANTS, (V32, "u32")),
        (SEEN, (V32, "()")),
        (RESULT, INSERTIONS[RESULT]),
    ):
        # Several value types can share a rehash address. Keep every alias.
        prefix = f"<hashbrown::raw::RawTable<({k}, {v})>>::reserve_rehash::<"
        [pc] = {pc for pc, name in m.symbols if name.startswith(prefix)}
        _require(pc not in reserves)
        reserves[pc] = role, k

    def offset(ins, dest):
        _require(ins.mnemonic == "lea" and ins.op_str.startswith(dest + ", "), ins.op_str)
        mem = ins.operands[1].mem
        _require(
            mem.base == X86_REG_RSP and not mem.index and 0 <= mem.disp <= 2048 - 16, ins.op_str
        )
        return mem.disp

    sites = {}
    lookups = 0
    for n, ins in enumerate(code):
        if ins.mnemonic != "call":
            continue
        target = resolve_x64_call(ins, m.relative_slots)
        if not target or target[0] not in hashes:
            continue
        cmp, branch = code[n + 2 : n + 4]
        if cmp.mnemonic != "cmp" or branch.mnemonic != "je":
            _require(
                hashes[target[0]] == V32 and cmp.mnemonic == "shr" and cmp.operands[1].imm == 57,
                ins.address,
            )
            lookups += 1
            continue
        seed, key = offset(code[n - 2], "rdi"), offset(code[n - 1], "rsi")
        left, right = cmp.operands
        _require(
            left.type == X86_OP_MEM
            and left.size == 8
            and left.mem.base == X86_REG_RSP
            and not left.mem.index
            and left.mem.disp == seed - 16
            and right.type == X86_OP_IMM
            and right.imm == 0,
            cmp.op_str,
        )
        # A zero growth budget jumps to reserve_rehash(table, 1, seed, 1).
        j = indices[branch.operands[0].imm]
        _require(code[j].op_str == "esi, 1" and code[j + 3].op_str == "ecx, 1", j)
        _require(offset(code[j + 1], "rdi") == seed - 32 and offset(code[j + 2], "rdx") == seed)
        reserve = resolve_x64_call(code[j + 4], m.relative_slots)
        _require(reserve and reserve[0] in reserves, reserve)
        role, k = reserves[reserve[0]]
        _require(k == hashes[target[0]])
        sites[ins.address] = role, code[n - 2].address, seed, key
    _require(lookups == 4, ("grid lookup count", lookups))
    _require(
        sorted(v[0] for v in sites.values()) == sorted([OCCUPANTS, RESULT] + [SEEN] * 4), sites
    )
    print("inline inserts", [hex(pc) for pc in sites], "read-only lookups", lookups)
    return sites


def check_keys(m, kind, detail=False):
    orig = isinstance(m, LinuxOracle)
    if orig:
        print("Linux original", SHA256)
        inserts, hash_one = [OCCUPANTS, SEEN], 0x47E750
    else:
        if m.inline:
            inserts = [start for role, start, _, _ in m.inline.values() if role != RESULT]
        else:
            inserts = [m.one(insert(kind, v)) for v in ("u32", "()")]
        hash_one = m.one(
            f"<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&{kind}>"
        )
    edges = [next(calls(m, p, 64)) for p in inserts]
    _require(all(dest == hash_one for _, dest in edges), "wrong insert -> hash_one")
    (_, write), (_, second) = calls(m, hash_one, 144)
    _require(write == second, "two distinct write callees")
    if orig:
        _require(write == 0x47F520 and edges == [(0x43FD6F, hash_one), (0x4421C4, hash_one)], "original")
    else:
        _require(
            write
            in m.sites(
                "<core::hash::sip::Hasher<core::hash::sip::Sip13Rounds> as core::hash::Hasher>::write"
            )
        )
    print(kind, "occupants, seen, hash_one, write", *map(hex, [*inserts, hash_one, write]))
    frames = {} if orig else {start: (seed, key) for _, start, seed, key in m.inline.values()}
    trace = []

    def record(uc, *_):
        _require(uc.reg_read(DX) in (4, 8), "unexpected write length")
        trace.append(m.rd(uc.reg_read(SI), uc.reg_read(DX)))

    hook = m.uc.hook_add(UC_HOOK_CODE, record, begin=write, end=write)
    table, raw, stack = m.alloc(48), m.alloc(8), m.alloc(4096)
    out = {}
    for seed, (x, y) in product(SEEDS, CELLS):
        m.wr(table + 32, struct.pack("<2Q", *seed))
        xy = [struct.pack("<i", p) for p in (x, y)]
        # Original one-word control (GraphwarEvent discriminant specialization).
        # Only consume 8 arbitrary input bytes, without constructing an event.
        if orig:
            trace.clear()
            m.wr(raw, b"".join(xy))
            expected = m.invoke(0x47E5F0, table + 32, raw)
            _require(trace == [b"".join(xy)] and trace != xy, "control must be one 8-byte write")
        for pc, (stop, _) in zip(inserts, edges):
            trace.clear()
            for reg, val in (
                (SP, ((stack + 4096) & -16) - 8),
                (DI, table),
                (SI, x & 0xFFFFFFFF),
                (DX, y & 0xFFFFFFFF),
                (CX, 123),
            ):
                m.uc.reg_write(reg, val)
            if pc in frames:
                # Enter before both argument loads. Use a scratch frame, leaving
                # the actual hash call, word writes and return path intact.
                sp = (stack + 2048) & -16
                seed_offset, key_offset = frames[pc]
                m.uc.reg_write(SP, sp)
                m.wr(sp + seed_offset, struct.pack("<2Q", *seed))
                m.wr(sp + key_offset, b"".join(xy))
            m.uc.emu_start(pc, stop, count=4096)
            _require(m.uc.reg_read(IP) == stop and trace == xy, (kind, hex(pc), trace, xy))
            result = m.uc.reg_read(AX)
            _require(out.setdefault((seed, x, y), result) == result, "insert paths disagree")
            if orig:
                _require(result == expected, "word control differs")
        if detail:
            print(*map(hex, seed), x, y, *[p.hex() for p in xy], f"{result:016x}")
    m.uc.hook_del(hook)
    controls = 0
    for seed, x, y in out:
        if x < y and (seed, y, x) in out:
            _require(out[seed, x, y] != out[seed, y, x], (seed, x, y))
            controls += 1
    _require(controls == 2 * len(SEEDS), controls)
    print(len(out), "keys x", len(inserts), "insert paths,", controls, "swapped-coordinate controls OK")
    return out


def put(m, p, *values):
    m.wr(p, struct.pack(f"<{len(values)}Q", *values))


class Player(ScoringInputs, Machine):
    """Exercise real type lookup, borrowing, traversal, vector growth and table insertion."""

    def __init__(self, path, previous, *, tuple_directions=False):
        super().__init__(path)
        self.cell = "(i32, i32)" if previous else V32
        self.path = self.one(
            "<gw2_rebuild::graphwar_path_calculator::GraphwarPathCalculator>::calculate_paths"
        )
        names = {
            SEEN: insert(self.cell, "()"),
            OCCUPANTS: insert(self.cell, "u32"),
            RESULT: insert(*INSERTIONS[RESULT]),
        }
        self.inline = {}
        if not previous and not {n for _, n in self.symbols}.intersection(names.values()):
            self.inline = inline_inserts(self)
            self.inserts = {p: v[0] for p, v in self.inline.items()}
        else:
            self.inserts = {self.one(n): role for role, n in names.items()}
            _require(len(self.inserts) == 3)
        # Install write hooks before registry setup executes the shared Hasher::write.
        self.keys = check_keys(self, self.cell)
        one = self.one
        ctrl = self.alloc(32)
        self.wr(ctrl, b"\xff" * 32)
        self.empty = struct.pack("<QQQQ", ctrl, 0, 0, 0)
        self.previous = previous
        self.label = " previous" if previous else " tuple-player" if tuple_directions else " player"
        self.missing = False
        self.container, self.weak = self.alloc(72), self.alloc(8)
        put(self, self.container, 2, 2, 0)
        self.wr(self.container + 24, self.empty + struct.pack("<2Q", 12345, 67890))
        put(self, self.weak, self.container)

        def register(name, n, offset):
            # Give the module table the player's own TypeId literal and real Any vtable.
            fun = one(
                f"<gw2_rebuild::graphwar_module_container::GraphwarModuleContainer>::get_module::<{name}>"
            )
            type_id = one(f"<core::cell::RefCell<{name}> as core::any::Any>::type_id")
            [vtable] = [
                a - 24
                for a, t in self.relative_slots.items()
                if t == type_id and self.rq(a - 16) == n + 8 and self.rq(a - 8) == 8
            ]
            md = Cs(CS_ARCH_X86, CS_MODE_64)
            md.detail = True
            lea = next(
                i
                for i in md.disasm(self.rd(fun, 64), fun)
                if i.mnemonic == "lea" and i.op_str.startswith("rsi, [rip")
            )
            key = lea.address + lea.size + lea.operands[1].mem.disp
            rc, arc = self.alloc(n + 24), self.alloc(72)
            put(self, rc, 2, 1, 0, rc)
            put(self, arc, 1, 1, 0)
            put(self, rc + 24 + offset, arc)
            registry = one(insert("core::any::TypeId", "alloc::rc::Rc<dyn core::any::Any>"))
            self.invoke(registry, self.container + 24, key, rc, vtable)
            return rc, arc

        self.pos, self.pt = register(
            "gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager", 24, 16
        )
        self.obs, self.ot = register(
            "gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager", 80, 24
        )
        self.obstacle = one(
            "<gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager>::is_obstacle"
        )
        self.lookup = one(
            "<gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager>::get_position"
        )
        # RawVec<u32>::grow_one can share a PC with unrelated specializations.
        # Observe only the cell stack and vertical directions in this function.
        direction = "(i32, i32)" if previous or tuple_directions else "vector2d::Vector2D<i32>"
        self.grow = {one(grow(element)) for element in (self.cell, direction)}
        _require(self.grow.isdisjoint(self.sites(grow("u32"))), "ambiguous cell growth")
        for pc in self.grow | {self.obstacle, self.lookup} | self.inserts.keys():
            self.uc.hook_add(UC_HOOK_CODE, self.record, begin=pc, end=pc)
        for rc, label in [(self.pos, "P"), (self.obs, "O")]:
            for a, f in [(rc, label), (rc + 16, label.lower())]:
                self.uc.hook_add(UC_HOOK_MEM_WRITE, self.changed, f, begin=a, end=a)
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.changed, None, begin=self.tls, end=self.tls + 65535)

        if not previous:
            # Keep the allocator's independent size/alignment and leak checks.
            free = one("__rustc::__rust_dealloc")
            release = self.hooks[free]

            def observe(uc):
                ptr, size, align = (uc.reg_read(r) for r in (DI, SI, DX))
                self.released(ptr, size, align)
                return release(uc)

            self.hooks[free] = observe

    def released(self, ptr, size, align):
        if align == 4:
            if size < 32:
                # Each ID snapshot contains 1..6 u32s. Both cell Vecs start at capacity 4.
                _require(
                    size in (len(self.order), 16) and self.rd(ptr, len(self.order)) == self.order,
                    ("ID snapshot", size, self.order, self.rd(ptr, size)),
                )
                self.log.append("outer-" if len(self.sequence) == self.n else "ids-")
                return
            [tag] = [
                tag for tag, p in self.vecs.items() if self.rq(p + 8) == ptr and self.rq(p) * 8 == size
            ]
            if tag == "dir-":
                _require(size == 32, "direction capacity")
                _require(vec(self, self.vecs[tag], 8) == [(0, 1), (0, -1)], "player vertical directions")
            del self.vecs[tag]
            self.log.append(tag)
        elif align == 16:
            # Ignore old buckets released during rehash, and honor each table's stride.
            for tag, (p, stride) in self.tables.items():
                width = self.rq(p + 8) + 1
                if self.rq(p) == ptr + width * stride:
                    _require(size == width * (stride + 1) + 16, (tag, size))
                    self.log.append(tag)
                    del self.tables[tag]
                    return
        else:
            raise AssertionError((size, align))

    def changed(self, uc, access, addr, width, value, field):
        if field:
            _require(width == 8, (field, width))
            self.log.append(field + str(value))
        elif width == 8 and self.rq(addr) + 1 == value:
            self.log.append("key")

    def record(self, uc, pc, *_):
        d, s, x = (uc.reg_read(r) for r in (DI, SI, DX))
        role = self.inserts.get(pc)
        if pc in self.inline:
            _, _, seed, key = self.inline[pc]
            sp = uc.reg_read(SP)
            _require((d, s) == (sp + seed, sp + key))
            d -= 32
            if role == RESULT:
                x = self.u32(s)
            elif role == SEEN:
                s, x = struct.unpack("<II", self.rd(s, 8))
        if pc == self.obstacle:
            _require(d == self.obs + 24, "obstacle pointer")
            self.probes.append(self.rd(s, 16))
            self.log.append("probe")
        elif pc == self.lookup and self.count == self.n:
            self.log.append("origin")
            if self.missing:
                _require(x in self.present, ("unknown ID before fault", x))
                uc.reg_write(DX, 0xFFFFFFFF)
        elif role == SEEN:
            self.tables["seen-"] = (d, 8)
            self.cells.append(struct.pack("<II", s & 0xFFFFFFFF, x & 0xFFFFFFFF))
        elif role == OCCUPANTS:
            self.tables["occupants-"] = (d, 12)
            self.log.append("place")
            self.count += 1
        elif role == RESULT:
            self.log.append("row")
            self.sequence.append(x)
            self.count = 0
        elif pc in self.grow and self.rq(d) == 0:
            _require(self.count == self.n, "grow before occupied grid")
            tag = "dir-" if not self.vecs else "stack-"
            _require(tag not in self.vecs, "duplicate initial grow")
            self.vecs[tag] = d
            self.log.append("directions" if tag == "dir-" else "stack")
            self.grows.append(pc)

    def missing_origin(self):
        """Repeat the last board, changing just its first origin lookup. Stop before unwind."""
        failure = "expect_failed" if self.previous else "unwrap_failed"
        pc = self.one("core::option::" + failure)
        self.present = set(self.sequence)
        _require(self.present and 0xFFFFFFFF not in self.present, "need an absent position")
        self.missing = True
        self.sequence = []

        class Stopped(Exception):
            pass

        def caught(uc, *_):
            if self.previous:
                _require(
                    self.rd(uc.reg_read(DI), uc.reg_read(SI)) == b"calculate_paths: missing position"
                )
            loc = uc.reg_read(DX if self.previous else DI)
            _require(self.rd(self.rq(loc), self.rq(loc + 8)) == b"src/graphwar_path_calculator.rs")
            raise Stopped

        self.uc.hook_add(UC_HOOK_CODE, caught, begin=pc, end=pc)
        try:
            self.invoke(self.path, self.alloc(48), self.weak)
        except Stopped:
            print(self.label, "synthetic missing origin ->", failure)
            return
        raise AssertionError(f"missing {failure}")

    def compare(self, g, name, rows, trace):
        # Transfer the real read-only position table, including seed, padding and bucket order.
        src = g.rq(g.pos + 16) + 24
        if rows:
            buckets = g.rq(src + 8) + 1
            n = 33 * buckets + 16
            dest = self.alloc(n)
            self.wr(dest, g.rd(g.rq(src) - 32 * buckets, n))
            put(self, self.pt + 24, dest + 32 * buckets)
            self.wr(self.pt + 32, g.rd(src + 8, 40))
        else:
            self.wr(self.pt + 24, self.empty + g.rd(src + 32, 16))
        self.wr(self.ot + 24, self.vector(600000, g.rd(g.rq(g.rq(g.obs + 24) + 32), 600000)))
        self.n, self.count = len(rows), 0
        self.order = struct.pack(f"<{self.n}I", *g.order)
        self.tables, self.vecs = {}, {}
        self.log, self.cells, self.probes, self.sequence, self.grows = [], [], [], [], []
        out, outstanding = self.alloc(48), self.blocks.copy()
        self.invoke(self.path, out, self.weak)
        _require(self.sequence == g.order, (name, "origin order", self.sequence))
        _require(
            self.probes
            == [
                struct.pack("<dd", x * 0.5 + 0.25, y * 0.5 + 0.25)
                for _, _, visits in rows.values()
                for x, y in visits
            ],
            (name, "probe order"),
        )
        _require(self.rq(out + 24) == self.n, (name, "result table length"))
        output = list(LinuxOracle.buckets(self, out, 32))
        _require({self.u32(b) for b in output} == rows.keys(), "missing result row")
        for b in output:
            cap, ptr, n = struct.unpack("<3Q", self.rd(b + 8, 24))
            ids = rows[self.u32(b)][0]
            _require(
                len(ids) == n <= cap and self.rd(ptr, 4 * n) == struct.pack(f"<{n}I", *ids), (name, ids)
            )
            outstanding[ptr] = cap * 4, 4
        if rows:
            buckets = self.rq(out + 8) + 1
            outstanding[self.rq(out) - 32 * buckets] = 33 * buckets + 16, 16
        _require(outstanding == self.blocks, (name, "scratch allocation retained"))
        labels = dict(result="key", occupants="key", seen="key")
        scope = [labels.get(s, s) for s in g.scope]
        control = ["key", "P3", "p1"]
        for _, _, visits in rows.values():
            control += ["P4", "O3", "p2", "o1", "key"] + ["place"] * self.n + ["origin", "key"]
            control += ["probe"] * len(visits) + ["row", "o0", "p1", "O2", "P3"]
        control += ["p0", "P2"]
        if trace:
            print(self.label, self.log)
        _require(
            self.log == (control if self.previous else scope), (name, "borrow order", self.log, scope)
        )
        unique = [struct.pack("<ii", *p) for _, ins, _ in rows.values() for p in ins]
        if self.previous:
            _require(self.log != scope and len(self.cells) >= len(unique), "control did not differ")
            extra = {"turn": 8, "mesh": 50}.get(name, 0)
            _require(
                (self.cells != unique) == bool(extra) and len(self.cells) - len(unique) == extra,
                (name, "repeat insertions"),
            )
        else:
            _require(self.cells == unique, (name, "seen insertions"))
            _require(not self.tables and not self.vecs, (name, "unreleased grid storage"))
        print(
            self.label,
            len(self.cells),
            "seen calls,",
            len(unique),
            "distinct per origin,",
            len(self.grows),
            "initial cell grows,",
            len(self.log),
            "scope events",
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", help="Run checks (default)")
    p.add_argument("--trace", action="store_true")
    add = dict(type=Path, action="append", default=[])
    p.add_argument("--player", **add, help="Linux player with V32 keys and Vector2D<i32> directions")
    p.add_argument("--tuple-player", **add, help="Linux player with V32 keys but tuple directions")
    p.add_argument("--previous", **add, help="Negative control built with the old tuple keys")
    args = p.parse_args()
    check_sites()
    missing_origin()
    players = []
    machines = player_elf_machines(args.player, args.tuple_player, args.previous)
    _require(all(arch == 62 for arch in machines.values()), "expected x86-64 Linux player")
    for role, paths in (("player", args.player), ("tuple", args.tuple_player), ("previous", args.previous)):
        for path in paths:
            players.append(Player(path, role == "previous", tuple_directions=role == "tuple"))
    keys = check_keys(LinuxOracle(), "V32", args.trace)
    for m in players:
        _require(m.keys == keys, m.cell)
    nrows = nprobes = scope_count = 0
    for name, points, holes, seed in cases():
        g = Grid(points, holes, seed)
        rows = g.run(args.trace)
        table = {k: r for k, (r, _, _) in rows.items()}
        probes = sum(len(r[-1]) for r in rows.values())
        _require((table, probes) == EXPECTED[name], (name, table, probes))
        if name == "cross":
            _require(rows[1][1] == [(0, 0), (0, 1), (0, -1), (1, 0), (-1, 0)], name)
            _require(rows[1][2] == [(0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)], name)
        nrows += len(rows)
        scope_count += len(g.scope)
        nprobes += probes
        print(name, "IDs", g.order, probes, "probes, results", table)
        for m in players:
            m.compare(g, name, rows, args.trace)
    for m in players:
        m.missing_origin()
    _require((len(EXPECTED), nrows, nprobes, scope_count) == (7, 22, 167, 1254), "coverage")
    print(len(EXPECTED), "boards,", nrows, "origins,", nprobes, "queries,", scope_count, "scope events")
    print("players", len(args.player), "tuple-player", len(args.tuple_player), "previous", len(args.previous))


if __name__ == "__main__":
    main()
