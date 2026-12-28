#!/usr/bin/env python3
"""Run the two installed x86-64 Linux room implementations at a grazing wall.

Use the original guest's own wall reads as the timing oracle. No socket, GPU,
asset, language parser or collision substitute is required. Output JSONL on
stdout. Input registration and the two runtime shims follow verification §241.
"""

import argparse
import contextlib
import gc
import hashlib
import io
import json
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_MEM, X86_OP_REG
from unicorn import UC_HOOK_CODE, x86_const
from unicorn.x86_const import (
    UC_X86_REG_RAX as AX,
    UC_X86_REG_RDI as DI,
    UC_X86_REG_RSI as SI,
    UC_X86_REG_RDX as DX,
    UC_X86_REG_R13 as R13,
    UC_X86_REG_R14 as R14,
    UC_X86_REG_RSP as SP,
)
from linux_oracle import REF_DIR, SHA256, emu
from result_lifetime_oracle import (
    Original,
    PlayerRoom,
    RoomSnapshot,
    TABLES,
    ids,
    keys,
    life,
    mask,
    phase,
    triggers,
    vec,
    words,
)

ORIGINAL = REF_DIR / "game/libgraphwarrust.so"
# Pin the requested original, overriding the default analysis copy.
ROW = 300_000
SOLDIERS = (71, 74)
# Exact peak after 300 accepted chords on either side. Do not round to 2.25.
DX_300 = float.fromhex("0x1.20000000000c0p+1")
STARTS = {71: (12.0 - DX_300, -DX_300), 74: (12.0 + DX_300, -DX_300)}
INPUTS = {11: "-abs(x-12)", 12: "-abs(x+12)"}


def turn_layout(m):
    arc = m.rq(m.managers[13] + 24)
    ctrl, bucket_mask, _, count = struct.unpack("<4Q", m.rd(arc + 64, 32))
    assert bucket_mask == 3 and count == 2
    ctrl_bytes = m.rd(ctrl, bucket_mask + 1)
    slots = []
    for i, tag in enumerate(ctrl_bytes):
        if tag >= 128:
            continue
        p = ctrl - 40 * (i + 1)
        assert m.rq(p + 24) == 1 and m.rq(p + 32) == 0
        pid, sid = m.u32(p), m.u32(m.rq(p + 16))
        assert pid + 1 == sid
        slots.append((i, pid, sid))
    _, order, n = vec(m, arc + 24)
    assert n == 2
    return dict(order=struct.unpack("<2I", m.rd(order, 8)), ctrl=ctrl_bytes.hex(), slots=slots)


@dataclass(frozen=True)
class Case:
    name: str
    seed: int
    right: float
    circle: tuple | None
    reverse: bool = False
    only_turn: bool = False
    exact: bool = False


def same_coordinate():
    for isolated in (False, True):
        yield Case(
            "same_coordinate", 77, STARTS[74][0], (12.0, 0.8, 0.8), only_turn=isolated, exact=True
        )


def cases():
    for seed in (77, 5):
        yield Case("clear", seed, 4.05, None)
        yield Case("grazing", seed, 4.0, (0.0, 0.8, 0.8))
        yield Case("left_one_cell", seed, 4.0, (-0.05, 0.8, 0.8))
        yield Case("deeper", seed, 4.0, (0.0, 0.75, 0.8))
        for reverse in (False, True):
            yield Case("same_index", seed, 4.05, (0.0, 0.8, 0.8), reverse)
    yield Case("only_turn_key", 77, 4.05, (0.0, 0.8, 0.8), only_turn=True)


class Setup:
    """Use the full start_game path only for the optional two peak samples."""

    opening = None

    def invoke(self, addr, *args, **opts):
        if self.opening:
            life, turn, state, start = self.opening
            if addr in (life, turn):
                # Suppress the base driver's manual set_alive and set_turn calls.
                assert args[1] in SOLDIERS or args[2] in SOLDIERS
                return
            if addr == state:
                assert args == (self.gsm, 2)
                self.opening = None
                assert self.rq(self.gsm - 8) == 0 and not ids(self, 144)
                self.wr(self.gsm - 8, struct.pack("<q", -1))
                super().invoke(start, self.gsm, **opts)
                assert self.rq(self.gsm - 8) == 2**64 - 1
                self.wr(self.gsm - 8, struct.pack("<q", 0))
                return
        return super().invoke(addr, *args, **opts)

    def step(self, tag=None, body=b"", tick=None):
        if tag == 40 and self.case.exact:
            # Two tag-8 requests created four soldiers. Remove the extra pair
            # through the normal EntityRemoved subscribers before start_game.
            self.step(14, words(72))
            self.step(14, words(75))
            if isinstance(self, Original):
                self.opening = (0x454B40, 0x4638F0, 0x4780C0, 0x46F690)
            else:
                self.opening = (
                    self.pick("::GraphwarLifeManager>::set_alive"),
                    self.pick("::GraphwarTurnManager>::set_turn"),
                    self.pick("::GraphwarGameStateManager>::set_state"),
                    self.pick("::GraphwarGameStateManager>::start_game"),
                )
        if tag == 26:
            _, _, _, sid = struct.unpack("<dddI", body)
            assert sid in SOLDIERS
            body = struct.pack("<dddI", -4.0 if sid == 71 else self.case.right, 0.0, 0.5, sid)
            if self.case.exact:
                body = struct.pack("<dddI", *STARTS[sid], 0.5, sid)
            if self.case.only_turn and sid == 74:
                # Copy seed 5's observed turn key before the first insertion.
                ht = self.rq(self.managers[13] + 24) + 64
                assert self.rq(ht + 24) == 0
                assert self.rd(ht + 32, 16) == struct.pack("<QQ", 141, 45678)
                self.wr(ht + 32, struct.pack("<QQ", 69, 45678))
        if tag == 40:
            body = struct.pack("<ddd", *self.case.circle)
        return super().step(tag, body, tick)


class Reference(Setup, Original):
    def __init__(self, case):
        self.case = case
        super().__init__(case.seed, bool(case.circle), False)


class Rebuilt(Setup, PlayerRoom):
    def __init__(self, case, path):
        self.case = case
        super().__init__(path, case.seed)
        self.undecided = self.rd(self.gsm + 287, 1)[0]
        assert self.undecided in (3, 255)
        self.setup(bool(case.circle), False)


def paths(m):
    cap, start, n = vec(m, m.gsm + 48)
    assert 2 <= n <= cap < 100
    data = {}
    for p in range(start, start + 32 * n, 32):
        capacity, ptr, length = vec(m, p)
        if capacity >= 1 << 63:
            continue
        sid = m.u32(p + 24)
        assert sid in SOLDIERS and sid not in data and 0 < length <= capacity
        assert m.rd(p + 28, 1) == bytes([sid == 74])
        data[sid] = m.rd(ptr, length * 16)
    assert sorted(data) == list(SOLDIERS)
    return data


def player_grid(code):
    """Locate the point load that drives the unique grid comparison."""
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    ops = list(md.disasm(code, 0))
    at = {ins.address: i for i, ins in enumerate(ops)}
    # R8+RDI has the same four-byte suffix. Only accept a whole RAX+RDI instruction.
    hits = [i for i, ins in enumerate(ops) if ins.bytes == bytes.fromhex("803c38ff")]
    assert len(hits) == 1, ("review the optimized grid comparison", hits)
    cmp = hits[0]
    review = "review player registers"

    def jump(i, name):
        ins = ops[i]
        assert ins.mnemonic == name and ins.operands[0].imm in at, review
        return at[ins.operands[0].imm]

    def mem(i, name, width, disp):
        ins = ops[i]
        if ins.mnemonic != name or len(ins.operands) != 2:
            return None
        dst, src = ins.operands
        if (dst.type != X86_OP_REG or src.type != X86_OP_MEM or src.size != width
                or not src.mem.base or src.mem.scale != 1 or src.mem.disp != disp):
            return None
        return src.mem.base, src.mem.index

    # An empty cell continues at the increment or at the end check of a
    # pre-incremented cursor. An occupied cell loads this same path's owner.
    loop = jump(cmp + 1, "je")
    pre = loop > cmp
    disp = -32 if pre else 0
    owners = [i for i in range(cmp + 2, cmp + 5) if mem(i, "mov", 4, disp + 24)]
    assert len(owners) == 1, review
    owner = owners[0]
    base, index = path = mem(owner, "mov", 4, disp + 24)
    cursor = md.reg_name(index or base)
    if pre:
        assert not index and ops[loop].mnemonic == "cmp" and ops[loop].op_str.startswith(cursor + ", "), review
        loop = jump(loop + 1, "jne")
    assert loop < cmp, review
    lengths = [i for i in range(loop, cmp) if mem(i, "cmp", 8, disp + 16) == path]
    assert len(lengths) == 1, review
    length = lengths[0]
    assert any(op.mnemonic == "add" and op.op_str == cursor + ", 0x20" for op in ops[loop:length]), review
    if pre:
        point = jump(length + 1, "jb")
    else:
        # A finished path either steps directly or sets its done byte first.
        done = jump(length + 1, "jae")
        if done != loop:
            assert 0 < loop - done <= 2 and ops[loop - 1].mnemonic == "mov", review
            assert ops[loop - 1].op_str.startswith("byte ptr [") and ops[loop - 1].op_str.endswith("], 1"), review
        point = length + 2
        if md.reg_name(base) == "rax":
            # RAX also receives the point array. All three uses of the path
            # base must reload the same stack slot before dereferencing it.
            reload = ops[point]
            assert reload.mnemonic == "mov" and reload.op_str.startswith("rax, qword ptr [rsp"), review
            assert reload.bytes == ops[length - 1].bytes == ops[owner - 1].bytes, review
            point += 1

    assert length < point < cmp and mem(point, "mov", 8, disp + 8) == path, review
    sample = ops[length].operands[0].reg
    assert ops[point].op_str.startswith("rax, "), review
    for ins, (name, args) in zip(ops[point + 1:point + 4], (
        ("mov", "rcx, " + md.reg_name(sample)),
        ("shl", "rcx, 4"),
        ("movupd", "xmm0, xmmword ptr [rax + rcx]"),
    )):
        assert (ins.mnemonic, ins.op_str) == (name, args), review

    def reg(r):
        return getattr(x86_const, "UC_X86_REG_" + md.reg_name(r).upper())

    return ops[cmp].address, ops[point].address, (reg(base), reg(index) if index else None, disp, reg(sample))


class Trace:
    """Read operands before the guest's inline cmp and crater draw call."""

    def __init__(self, m, grid, original):
        self.m, self.grid, self.original = m, grid, original
        self.reads, self.owner_index, self.carves = [], [], []
        self.ptr = None
        self.before = self.after = None

        def watch(addr, callback):
            m.uc.hook_add(UC_HOOK_CODE, callback, begin=addr, end=addr)

        calc = 0x3C2BC0 if original else m.pick("::GraphwarShotCalculator>::calculate_shot_results")
        draw = 0x3F11E0 if original else m.pick("::GraphwarObstacleData>::draw_circle")
        # Both builds compare the cell at RAX+RDI with 255. Reject other
        # register allocations instead of silently recording unrelated bytes.
        if original:
            pc = 0x3C388E
            assert m.rd(pc, 4) == bytes.fromhex("803c38ff")
        else:
            end = min(p for p, _ in m.symbols if p > calc)
            code = m.rd(calc, end - calc)
            offset, point, self.path = player_grid(code)
            watch(calc + point, self.point)
            pc = calc + offset
        self.sites = [hex(a) for a in (calc, pc, draw)]
        self.start_turn = turn_layout(m)
        if original:

            def solver_iter(u, *_):
                _, ptr, n = vec(m, u.reg_read(SP) + 0x1E0)
                assert n == 2
                self.solver_iter = list(struct.unpack("<2I", m.rd(ptr, 8)))

            watch(0x3C2C33, solver_iter)
        watch(calc, self.entry)
        watch(pc, self.compare)
        watch(draw, self.crater)
        m.uc.ctl_flush_tb()

    def entry(self, u, *_):
        a = u.reg_read(SI)
        m = self.m
        assert self.ptr is None and m.rd(a, 8) == struct.pack("<d", 0.01)
        assert m.rd(a + 56, 4) == bytes((1, 0, 1, 0))
        assert m.rq(a + 32) == m.rq(m.managers[13] + 24)
        assert turn_layout(m) == self.start_turn and ids(m, 72) == []
        self.ptr = m.rq(m.rq(a + 8) + 32)
        assert self.ptr != self.grid
        self.before = m.rd(self.ptr, 600_000)
        assert self.before == m.rd(self.grid, 600_000)

    def compare(self, u, *_):
        m = self.m
        assert u.reg_read(AX) == self.ptr
        cell = u.reg_read(DI)
        assert 0 <= cell < 600_000
        self.reads.append((cell, m.rd(self.ptr + cell, 1)[0]))
        if self.original:
            owner = m.u32(u.reg_read(R14) + u.reg_read(R13) + 24)
            index = m.rq(u.reg_read(SP) + 0x38)
            self.owner_index.append((owner, index))
        else:
            self.owner_index.append(self.current)

    def point(self, u, *_):
        base, offset, disp, sample = self.path
        ptr = u.reg_read(base) + (u.reg_read(offset) if offset is not None else 0) + disp
        index = u.reg_read(sample)
        assert index < self.m.rq(ptr + 16)
        self.current = self.m.u32(ptr + 24), index

    def crater(self, u, *_):
        if u.reg_read(DI) == self.ptr:
            assert u.reg_read(SI) == 600_000 and u.reg_read(DX) & 255 == 255
            self.carves.append(len(self.reads))

    def validate(self, data, shots):
        # The raw points determine the independent expected pixel order.
        # Check every visit, including the original's owner and sample index.
        sequence = []
        for rank, (owner, raw) in enumerate(data.items()):
            for index, (x, y) in enumerate(struct.iter_unpack("<dd", raw)):
                py = int(1000.0 * y / 50.0 + 300.0)
                px = int(1000.0 * x / 50.0 + 500.0)
                assert 0 <= py < 600 and 0 <= px < 1000
                cell = 1000 * py + px
                sequence.append((index, rank, owner, cell))
        sequence.sort()
        assert [x[-1] for x in sequence] == [x[0] for x in self.reads]
        assert [(s, i) for i, _, s, _ in sequence] == self.owner_index
        first, stopped = {}, []
        for count, ((i, _, s, cell), (_, now)) in enumerate(zip(sequence, self.reads), 1):
            initial = self.before[cell]
            if initial < 255 and s not in first:
                assert ROW <= cell < ROW + 1000
                first[s] = [i, cell - ROW, initial, now]
            if now < 255:
                stopped.append((s, i, count))
        assert self.carves == [c for _, _, c in stopped]
        assert [(s, i) for s, i, _ in stopped] == [
            (s, i) for tag, s, i, *_ in shots if tag == "obstacle"
        ]
        return first


def payload(events, name):
    return [part[name] for b in events if name in (part := json.loads(b))]


def run(case, player):
    original = player is None
    with contextlib.redirect_stdout(io.StringIO()):
        m = Reference(case) if original else Rebuilt(case, player)
    tables = {k: m.rq(m.managers[i] + o) for k, (i, o) in TABLES.items()}
    before = mask(m, tables)
    pending = ids(m, 72)
    assert phase(m) == 2 and sorted(pending) == list(SOLDIERS)
    assert m.rd(m.gsm + 287, 1)[0] == (3 if original else m.undecided)
    trace = Trace(m, m.rq(tables["M"] + 32), original)
    opening_events = m.history[-1]
    order = (12, 11) if case.reverse else (11, 12)
    for cid in order:
        pid = {11: 70, 12: 73}[cid]
        text = INPUTS[cid] if case.exact else "0"
        m.client_request(cid, 34, m.string(text) + words(pid))
        m.client_request(cid, 32, words(pid))
    assert phase(m) == 4 and ids(m, 96) == [11, 12]
    data = paths(m)
    assert list(data) == pending
    layout = trace.start_turn
    assert [sid for _, _, sid in layout["slots"]] == pending
    if original:
        assert trace.solver_iter == pending
    shots = RoomSnapshot.results(m)
    first = trace.validate(data, shots)
    if case.exact:
        turns = payload(opening_events, "TurnInfo")
        assert turns == [dict(player_id=s - 1, soldier_id=s) for s in pending]
        assert sorted(e["soldier_id"] for e in payload(opening_events, "SoldierInfo")) == [71, 74]
        fired = payload([b for h in m.history for b in h], "FunctionFire")
        assert [e["soldier_id"] for e in fired] == [71, 74]
        xys = [d[300 * 16 : 301 * 16] for d in data.values()]
        assert xys == [struct.pack("<dd", 12.0, 0.0)] * 2
        assert trace.reads[600:602] == [(300740, 0), (300740, 255)]
        assert trace.carves == [601]
        assert first == {pending[0]: [300, 740, 0, 0], pending[1]: [300, 740, 0, 255]}
    assert before == mask(m, tables)
    m.client_request(12, 38)
    m.client_request(11, 38)
    assert phase(m) == 5 and mask(m, tables) == before
    events = m.history[-1]
    assert payload(events, "FunctionActive") == [dict(owner_id=s, active_tick=180) for s in pending]
    destroys = payload(events, "QueueDestroyObstacle")
    deaths = payload(events, "LifeQueuedDeath")
    hits = [(s, i) for k, s, i, *_ in shots if k == "hit"]
    obstacles = [(s, i) for k, s, i, *_ in shots if k == "obstacle"]
    assert deaths == [dict(entity_id=s, tick=180 + i // 30) for s, i in hits]
    assert [(e["tick"], e["radius"]) for e in destroys] == [
        (180 + i // 30, 0.5) for _, i in obstacles
    ]
    [(end, one)] = triggers(m)
    assert one == 1
    due = {e["tick"] for e in deaths + destroys} | {end}
    timeline = []
    for t in sorted(due | {n - 1 for n in due}):
        m.advance(t)
        active, dead = life(m, tables)
        expected = {e["entity_id"]: e["tick"] for e in deaths if e["tick"] <= t}
        assert dead == expected and active == {s: int(s not in dead) for s in SOLDIERS}
        assert phase(m) == (5 if t < end else (6 if deaths else 2))
        changed = any(e["tick"] <= t for e in destroys)
        cells = mask(m, tables)
        assert (cells != before) == changed
        timeline.append((t, active, dead, phase(m), cells))
    winner = m.rd(m.gsm + 287, 1)[0] if phase(m) == 6 else None
    clear = [c for c in range(1000) if before[ROW + c] != 255]
    row = dict(
        case=case.name,
        seed=case.seed,
        right=case.right,
        circle=case.circle,
        submitted=order,
        pending=pending,
        key=keys(m, tables)["R"],
        occupied=[min(clear), max(clear)] if clear else [],
        first=first,
        obstacles=obstacles,
        hits=hits,
        deaths=deaths,
        crater_ticks=[e["tick"] for e in destroys],
        end=end,
        phase=phase(m),
        winner=winner,
        points={s: len(b) // 16 for s, b in data.items()},
        reads=len(trace.reads),
        pumps=len(m.history),
        events=sum(map(len, m.history)),
    )
    if case.exact:
        assert pending == ([71, 74] if case.only_turn else [74, 71])
        assert obstacles == [(pending[0], 300)] and hits == [(pending[0], 553)]
        assert winner == int(pending[0] == 71)
        row.update(
            layout=layout,
            same_xy=xys[0].hex(),
            turn_info=turns,
            function_fire=fired,
            tied_reads=trace.reads[600:602],
            carve_after=trace.carves,
        )
    compared = dict(
        row=row,
        keys=keys(m, tables),
        raw_paths=data,
        shots=shots,
        reads=trace.reads,
        carves=trace.carves,
        before=before,
        timeline=timeline,
        events=m.history,
    )
    return compared, trace.sites


def check_boundaries(rows):
    def select(name, seed, submitted=(11, 12)):
        [r] = [
            r
            for r in rows
            if r["case"] == name and r["seed"] == seed and r["submitted"] == submitted
        ]
        return r

    for seed in (77, 5):
        expected = [74, 71] if seed == 77 else [71, 74]
        for r in rows:
            if r["seed"] == seed and r["case"] != "only_turn_key":
                assert r["pending"] == expected
        assert select("clear", seed)["winner"] == 2
        for name, stopped, winner in (("grazing", 74, 0), ("left_one_cell", 71, 1)):
            r = select(name, seed)
            assert r["obstacles"] == [(stopped, 395)] and r["hits"] == [(stopped, 801)]
            assert r["winner"] == winner
        deeper = select("deeper", seed)
        assert deeper["obstacles"] == [(74, 385), (71, 390)] and not deeper["deaths"]
        for order in ((11, 12), (12, 11)):
            r = select("same_index", seed, order)
            a, b = expected
            assert r["obstacles"] == [(a, 401)] and r["hits"] == [(a, 806)]
            assert r["winner"] == int(a == 71) and r["deaths"] == [dict(entity_id=a, tick=206)]
            assert r["first"][a][0] == r["first"][b][0] == 401
            assert r["first"][a][3] < 255 and r["first"][b][3] == 255
    keyed, natural = select("only_turn_key", 77), select("same_index", 5)
    for key in ("key", "pending", "first", "obstacles", "hits", "deaths", "winner", "points"):
        assert keyed[key] == natural[key]


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--player", required=True, type=Path)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--same-coordinate", action="store_true", help="run just the exact peak pair")
    args = p.parse_args()
    emu.SO = str(ORIGINAL.resolve())
    assert hashlib.sha256(ORIGINAL.read_bytes()).hexdigest() == SHA256
    print(
        "original",
        SHA256,
        "player",
        hashlib.sha256(args.player.read_bytes()).hexdigest(),
        file=sys.stderr,
    )
    rows = []
    for case in same_coordinate() if args.same_coordinate else cases():
        a, ref_sites = run(case, None)
        gc.collect()
        b, player_sites = run(case, args.player)
        gc.collect()
        for k in a:
            assert a[k] == b[k], (case, k)
        if not rows:
            print("solver,cmp,draw", ref_sites, player_sites, file=sys.stderr)
        print(json.dumps(a["row"], separators=(",", ":")), flush=True)
        rows.append(a["row"])
        del a, b
    if args.same_coordinate:
        assert rows[0]["layout"]["order"] == rows[1]["layout"]["order"] == (73, 70)
    else:
        check_boundaries(rows)
    print(
        "PASS",
        len(rows),
        "pairs",
        {k: sum(r[k] for r in rows) for k in ("reads", "pumps", "events")},
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
