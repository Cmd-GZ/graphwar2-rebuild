#!/usr/bin/env python3
"""Observe complete setup row handles in a Linux x86-64 process pass.

The engine nodes, packed scenes, handle checks and button objects are simulated.
Run the actual table, caller, button registration and three update methods. Stop
before the leader query. Neither a node reference count nor source syntax is inferred.
"""

import argparse
import gc
import json
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from unicorn import UC_HOOK_MEM_WRITE
from linux_oracle import LinuxOracle, REF_DIR, SHA256, _require as check
from player_machine import CX, DI, DX, IP, R8, SI, SP, player_elf_machines
from setup_pair import Boundary, OBJ, q
from setup_row_handles import Run, emu
from setup_rows_oracle import ROW_CALLS

CONTAINERS = ("Team1Container", "Team2Container")
BUTTONS = ("ChangeTeamButton", "RemovePlayerButton", "AddSoldierButton", "RemoveSoldierButton")
REFRESH = dict(soldiers="SoldierIconContainer", name="PlayerNameLabel", rank="RankIcon")
CLONES = {
    (1, True): (0x4D3EA1, 0x4D3F1F, 0x4D3F5E, 0x4D3F95, 0x4D3FDB, 0x4D401D),
    (2, True): (0x4D4106, 0x4D4184, 0x4D41C3, 0x4D41FA, 0x4D4240, 0x4D427E),
    (1, False): (0x4D3D42, 0x4D3D62, 0x4D4302, 0x4D4340),
    (2, False): (0x4D3D9C, 0x4D3DBC, 0x4D43C4, 0x4D4402),
}


def site(m):
    u = m.uc
    ret, pc = m.rq(u.reg_read(SP)), u.reg_read(IP)
    ptr = ret + int.from_bytes(m.rd(ret - 4, 4), "little", signed=True)
    if m.rd(ret - 5, 1) == b"\xe8":
        check(ptr == pc, (hex(ret), hex(pc), hex(ptr)))
        return ret - 5
    check(m.rd(ret - 6, 2) == b"\xff\x15" and m.rq(ptr) == pc, (hex(ret), hex(pc)))
    return ret - 6


class Sources(Run):
    def __init__(self, path, missing=None):
        super().__init__(path)
        self.slots = 0
        self.absent = missing
        self.failure = None
        self.words, self.controls = {}, {}
        self.rows = {}
        self.points = {}
        self.counts = Counter()
        self.frames = []
        self.start()
        self.checked = set()
        self.cuts = 0
        self.hook(self.entries["process"], self.begin, True)
        for team in (1, 2):
            t = self.scene + 0x170 + 48 * (team - 1)
            ctrl = self.m.rq(t)
            self.controls[team] = t, ctrl
            self.m.uc.hook_add(UC_HOOK_MEM_WRITE, self.put, team, begin=ctrl - 16 * 24, end=ctrl - 1)
        self.m.uc.ctl_flush_tb()

    def begin(self, u):
        self.entry_sp = u.reg_read(SP)

    def start(self):
        self.new_rows = {}
        self.log_by_row = defaultdict(list)
        self.stores = []
        self.freed = []
        self.container = None
        self.button_nodes = defaultdict(list)
        self.refresh_order = []
        self.cut = None
        self.perturb = False
        self.open_row = None

    def observe(self, op, ptr, word, extra=None):
        u = self.m.uc
        check(self.words[ptr] == word, (op, hex(ptr), hex(word)))
        loader, players, teams, soldiers = [self.m.rq(self.refs[k] + 16) for k in (1, 3, 4, 5)]
        check((loader, players, teams) == (1, 1, 1 + soldiers) and soldiers in (0, 1), op)
        if self.open_row is None:
            check(ptr not in self.log_by_row)
            self.open_row = ptr
        check(self.open_row == ptr, (op, "switched row mid-refresh"))
        if op == "RankIcon":
            self.open_row = None
        self.log_by_row[ptr].append((op, u.reg_read(SP), site(self.m), extra))

    def node(self, u):
        key = self.text(u, CX, R8)
        if key in CONTAINERS:
            check(self.container is None and self.m.rq(self.state + 32) == 1)
            check((u.reg_read(SI), u.reg_read(DX)) == OBJ)
            team = 1 + CONTAINERS.index(key)
            if self.original:
                check(site(self.m) == (0x4D3DFF, 0x4D4064)[team - 1])
            if self.absent:
                check(team == self.absent)
                self.m.wr(u.reg_read(DI), bytes(24))
                return
            super().node(u)
            self.container = team, self.m.rd(u.reg_read(DI) + 8, 16), site(self.m)
            return
        check(key in BUTTONS or key in REFRESH.values(), key)
        ptr = u.reg_read(SI)
        self.observe(key, ptr, u.reg_read(DX))
        super().node(u)
        if key in BUTTONS:
            self.button_nodes[ptr].append(self.m.rq(u.reg_read(DI) + 8))

    def unwrap(self, u):
        m = self.m
        p = u.reg_read(DI)
        check(self.absent and not self.log_by_row and not self.stores)
        check(m.rd(m.rq(p), m.rq(p + 8)) == b"src/graphwar_setup_control.rs")
        self.failure = m.u32(p + 16), m.u32(p + 20)
        if self.original:
            check(
                (site(m), p, *self.failure)
                == ((0x4D634B, 0x95ED50, 144, 149), (0x4D635D, 0x95ED68, 161, 149))[self.absent - 1]
            )
        raise Boundary("list.unwrap")

    def new(self, u):
        team, container, lookup = self.container
        self.container = None
        check(u.reg_read(DI) == self.scene + 0x1D0 + 16 * (team - 1))
        check(self.m.rq(self.state + 32) == 0)
        ptr = super().new(u)
        # Exercise the second word independently and catch 32-bit truncation.
        word = 0x12340000AB000000 + self.row
        check(ptr not in self.words)
        u.reg_write(DX, word)
        self.words[ptr] = word
        self.new_rows[ptr] = (team, container, lookup)
        self.observe("new", ptr, word)
        return ptr

    def rtti(self, u):
        p = u.reg_read(DI)
        ptr = self.m.rq(p)
        # The earlier removal pass can also clone a row, before borrowing the loader.
        if ptr in self.words and self.m.rq(self.loader + 16):
            check(self.text(u) == "clone")
            self.observe("clone", ptr, self.m.rq(p + 8), p)
        super().rtti(u)

    def owned(self, u):
        if u.reg_read(SI) in self.words:
            self.observe("cast", u.reg_read(SI), u.reg_read(DX))
        super().owned(u)

    def put(self, u, access, addr, size, value, team):
        self.stores.append((team, addr, size, value))
        if len(self.stores) == 3:
            (_, p, _, pid), (_, _, _, ptr), (_, _, _, word) = self.stores
            check(self.stores == [(team, p, 4, pid), (team, p + 8, 8, ptr), (team, p + 16, 8, word)])
            check(self.open_row == ptr and self.new_rows[ptr][0] == team and self.words[ptr] == word)
            if self.original:
                check(u.reg_read(IP) == 0x44135D)
            self.log_by_row[ptr].append(("insert", None, u.reg_read(IP), (pid, p + 8)))
            self.stores = []

    def perturb_table(self, op, pid, ptr):
        # A separate artificial frame. Once the local row exists, temporarily point
        # its table entry at another live row and restore it at rank entry.
        m = self.m
        team, old = self.rows[pid]
        check(ptr == old, (op, "read from changed bucket"))
        if op == "soldiers":
            check(self.cut is None)
            t = self.controls[team][0]
            [at] = [p + 8 for p in LinuxOracle.buckets(m, t, 24) if m.u32(p) == pid]
            before = q(ptr, self.words[ptr])
            other = next(p for k, p in self.rows.values() if k != team)
            decoy = q(other, self.words[other])
            check(m.rd(at, 16) == before and before != decoy)
            m.wr(at, decoy)
            self.cut = at, before, decoy
        else:
            at, before, decoy = self.cut
            check(m.rd(at, 16) == decoy)
            if op == "rank":
                m.wr(at, before)
                self.cut = None
                self.cuts += 1

    def log(self, *args):
        op, m = args[0], self.m
        u = m.uc
        if op == "queue_free":
            self.freed.append(m.rq(u.reg_read(DI)))
        if op == "add_child":
            child = u.reg_read(SI)
            ptr = m.rq(child + 8)
            check(m.rq(child) == 0 and m.rd(u.reg_read(DI), 16) == self.new_rows[ptr][1])
            self.observe(op, ptr, m.rq(child + 16))
        if op == "buttons":
            check(u.reg_read(DI) == self.scene)
            ptr, word = u.reg_read(DX), u.reg_read(CX)
            table = self.controls[self.new_rows[ptr][0]][0]
            [at] = [p + 8 for p in LinuxOracle.buckets(m, table, 24) if m.u32(p) == args[1]]
            check(m.rd(at, 16) == q(ptr, word))
            self.observe(op, ptr, word, args[1])
        if op in REFRESH:
            pid = u.reg_read(DI) & 0xFFFFFFFF
            ptr = u.reg_read(SI)
            self.observe(op, ptr, u.reg_read(DX), pid)
            if self.perturb:
                self.perturb_table(op, pid, ptr)
            if op == "soldiers":
                self.refresh_order.append(ptr)
        super().log(*args)

    def verify(self, team, pid, ptr, bucket, fresh, previous):
        record = self.log_by_row[ptr]
        seq = []
        if fresh:
            seq += ["new", "clone", "cast", "add_child", "clone", "insert", "clone", "buttons"]
            for key in BUTTONS:
                seq += ["clone", "cast", key]
            check(self.new_rows[ptr][0] == team)
            check(record[5][3] == (pid, bucket) and record[7][3] == pid)
            check(not self.original or record[7][2] == (0x4D3F71, 0x4D41D6)[team - 1])
            for name, button in zip(BUTTONS, self.button_nodes[ptr], strict=True):
                box = self.m.rq(self.m.rq(button + 64))
                check(self.buttons[button] == name and self.m.rq(button + 72) == 1)
                check(self.m.rq(box) == self.backend and self.m.u32(box + 8) == pid)
        else:
            seq += ["clone"]
            check(record[0][3] == bucket)
        for method, label in REFRESH.items():
            seq += ["clone", method, "clone", "cast", label]
        check([r[0] for r in record] == seq, (record, seq))
        frame = record[0][1]
        calls = tuple(pc for k, _, pc, _ in record if k in REFRESH)
        check(all(s == frame and val == pid for k, s, _, val in record if k in REFRESH))
        slots = [(pc, val) for k, s, pc, val in record if k == "clone" and s == frame]
        check(len(slots) == (6 if fresh else 4))
        stack = [v - frame - 8 for _, v in slots[int(not fresh) :]]
        check(all(t >= 0 and t % 8 == 0 and frame + 8 + t + 16 <= self.entry_sp for t in stack))
        check(len(set(stack[-3:])) == 1)
        if fresh:
            check(record[7][1] == frame)
            check(len({record[i][3] for i in (8, 11, 14, 17)}) == 1)
            check(all(record[i][1] < frame for i in (8, 11, 14, 17)))
            check(len(set(stack[:3])) == 1)
            check((stack[0] != stack[-1]) == previous, ("new row stack", stack))
        clone_sites = tuple(p for p, _ in slots)
        key = team, fresh
        if self.original:
            check(calls == ROW_CALLS[team - 1, fresh] and clone_sites == CLONES[key])
            check(set(stack) == {0x70 if fresh else 0x30})
        evidence = (calls, clone_sites, tuple(stack), self.new_rows[ptr][2] if fresh else None)
        check(self.points.setdefault(key, evidence) == evidence)
        self.counts[key] += 1

    def negatives(self, team, pid, ptr, bucket, fresh, previous):
        # Reject one mutation at a time in an otherwise accepted observation.
        key = team, fresh
        if key in self.checked:
            return
        self.checked.add(key)
        # Reject on the structural requirements alone, without a prior row to compare.
        accepted = self.points.pop(key)
        seq = self.log_by_row[ptr]
        i = next(j for j, x in enumerate(seq) if x[0] == "rank")
        for mutation in ("reuse bucket", "wrong id", "missing copy", "store or load"):
            bad = list(seq)
            if mutation == "reuse bucket":
                bad[i - 1] = (*bad[i - 1][:3], bucket)
            elif mutation == "wrong id":
                bad[i] = (*bad[i][:3], pid + 1)
            elif mutation == "missing copy":
                del bad[i - 1]
            elif fresh:
                bad[5] = (*bad[5][:3], (pid, bucket + 8))
            else:
                bad[0] = (*bad[0][:3], bucket + 8)
            self.log_by_row[ptr] = bad
            try:
                self.verify(team, pid, ptr, bucket, fresh, previous)
            except AssertionError:
                pass
            else:
                raise AssertionError((key, mutation))
            finally:
                self.log_by_row[ptr] = seq
        self.points[key] = accepted

    def run_frame(self, events, expected, previous, negative=False, perturb=False):
        self.start()
        self.perturb = perturb
        self.step(events)
        check(not self.stores and not self.container and self.cut is None and self.open_row is None)
        current = {}
        for team, (t, ctrl) in self.controls.items():
            check(self.m.rq(t) == ctrl)
            for p in LinuxOracle.buckets(self.m, t, 24):
                pid, ptr = self.m.u32(p), self.m.rq(p + 8)
                check(pid not in current and self.m.rq(p + 16) == self.words[ptr])
                current[pid] = (team, ptr)
                fresh = pid not in self.rows or self.rows[pid][0] != team
                check(fresh == (ptr in self.new_rows))
                check(fresh or self.rows[pid][1] == ptr)
                self.verify(team, pid, ptr, p + 8, fresh, previous)
                if negative:
                    self.negatives(team, pid, ptr, p + 8, fresh, previous)
        check({i: t for i, (t, _) in current.items()} == expected)
        check(sorted(self.freed) == sorted(p for i, (t, p) in self.rows.items() if expected.get(i) != t))
        check(set(self.new_rows) <= set(self.log_by_row))
        check(
            sorted(self.log_by_row) == sorted(self.refresh_order) == sorted(p for _, p in current.values())
        )
        ids = {ptr: pid for pid, (_, ptr) in current.items()}
        self.frames.append([(ids[p], current[ids[p]][0], self.nodes[p]) for p in self.refresh_order])
        self.rows = current


def player(i):
    return {"PlayerInfo": dict(player_id=i, connection_id=100 + i)}


def team(i, t):
    return {"TeamInfo": dict(entity_id=i, team="Team" + str(t))}


def inspect(path, previous=False, negative=False):
    r = Sources(path)
    a, b, c, d = 7, 72304, 31, 77
    first = {a: 1, b: 2}
    full = {a: 1, b: 2, c: 1, d: 2}
    swap = {a: 2, b: 1, c: 1, d: 2}
    for payload, expected in [
        ([player(a), player(b)], {}),
        ([team(a, 1), team(b, 2)], first),
        ([], first),
        ([player(c), player(d), team(c, 1), team(d, 2)], full),
        ([], full),
        ([team(a, 2), team(b, 1)], swap),
        ([], swap),
        ([{"RemoveTeam": {"entity_id": i}} for i in swap], {}),
        ([team(a, 1), team(b, 2)], first),
    ]:
        r.run_frame(payload, expected, previous, negative)
    check(r.counts == {(team, fresh): 4 if fresh else 7 for team, fresh in CLONES})
    check(r.row == 8 and len(r.buttons) == 32)
    if negative:
        check(r.checked == CLONES.keys())
        r.run_frame([], first, previous, perturb=True)
        check(r.cuts == 2)
        print("Rejected 16 bad observations. Two temporary table changes did not redirect name or rank.")
    check(set(r.points) == CLONES.keys())
    for t in (1, 2):
        check((r.points[t, True][2][-1] == r.points[t, False][2][-1]) == previous)
    for key, (calls, sites, stack, look) in sorted(r.points.items()):
        print(
            key,
            r.counts[key],
            "clone",
            *[hex(pc) for pc in sites],
            "stack",
            *[hex(v) for v in stack],
            "calls",
            *[hex(p) for p in calls],
        )
    check(len({p for calls, _, _, _ in r.points.values() for p in calls}) == (3 if previous else 12))
    check(len({p for _, _, _, p in r.points.values() if p}) == (1 if previous else 2))
    # Across the four paths, even both retained bucket reads are distinct on the original.
    check(len({p for _, sites, _, _ in r.points.values() for p in sites}) == (7 if previous else 20))
    missing = []
    for t in (1, 2):
        absent = Sources(path, t)
        absent.step([player(a), team(a, t)])
        check(absent.failure)
        missing.append(absent.failure)
    check((missing[0] == missing[1]) == previous, missing)
    print(
        "locations",
        missing,
        "refreshes incl cuts",
        sum(r.counts.values()),
        "new",
        r.row,
        "trace",
        sha256(json.dumps(r.frames, separators=(",", ":")).encode()).hexdigest(),
    )
    return r.frames


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    for role in ("player", "previous"):
        ap.add_argument("--" + role, type=Path, action="append", default=[])
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    check(all(m == 62 for m in player_elf_machines(args.player, args.previous).values()))
    with patch.object(emu, "SO", str(REF_DIR / "game/libgraphwarrust.so")):
        check(sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256)
        reference = inspect(None, negative=args.negative)
    for previous, group in enumerate([args.player, args.previous]):
        for path in group:
            gc.collect()
            print("previous" if previous else "player", sha256(path.read_bytes()).hexdigest())
            check(inspect(path, bool(previous), args.negative) == reference)
    print("PASS original=1 players=%d previous=%d" % (len(args.player), len(args.previous)))


if __name__ == "__main__":
    main()
