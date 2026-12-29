#!/usr/bin/env python3
"""Run the Linux layout loop and its ordinary closures in guest memory.

Force two terrain passes, a rejected layout, and failed placements on both
rosters. Run the real send_buffer on an empty buffer. In two artificial cases,
add a reader before sending or on return from send_buffer. Stop at panic entry.
Exercise the actual acceptance predicate separately with supplied path rows.
"""

import argparse
import json
import struct
from pathlib import Path

from linux_oracle import REF_DIR
from linux_oracle import _require as check
from ordinary_layout_sites import resolve
from player_machine import DI, IP, SI, Machine, rustc_196
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from v3_gap_b6_backend_drop import disasm_x64, resolve_x64_call


def q(*args):
    return struct.pack("<" + "Q" * len(args), *(a & ((1 << 64) - 1) for a in args))


def i64(b):
    return struct.unpack("<q", b)[0]


class Done(Exception):
    pass


class Probe(Machine):
    def __init__(self, path=None):
        self.orig = not path
        super().__init__(path or REF_DIR / "game/libgraphwarrust.so", reference=self.orig)

        def install(pc, cb):
            check(pc not in self.hooks, hex(pc))
            self.hooks[pc] = cb
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

        self.gen = self.alloc(16)
        self.queue, self.registry, self.pos, self.sold, self.tgt, self.data = [
            self.alloc(128) for _ in range(6)
        ]
        self.wr(self.gen, q(self.registry, self.queue))
        for p in (self.registry, self.pos, self.sold, self.tgt, self.data):
            self.wr(p, q(1, 2))
        self.wr(self.pos + 40, q(self.data))
        # Two artificial occupied buckets per roster. Position map left empty.
        for p, sz, ids in ((self.sold, 8, (7, 8)), (self.tgt, 4, (19, 20))):
            ctrl = self.alloc(128) + 64
            self.wr(ctrl, b"\x01\x02" + b"\xff" * 14)
            for j, x in enumerate(ids, 1):
                self.wr(ctrl - j * sz, struct.pack("<I", x))
            self.wr(p + 48, q(ctrl, 3, 1, len(ids)))
        self.vts = []
        for cb in (self.terrain, self.accept):
            ptr = self.alloc(16)
            self.wr(ptr, b"\xc3")
            install(ptr, cb)
            vt = self.alloc(40)
            self.wr(vt, q(0, 0, 1, ptr, ptr))
            self.vts.append(vt)
        if self.orig:
            check(self.rq(0x9BAC98) == 0x3C2530, "reloc control")
            self.entry, end = 0x466D20, 0x467530
            place, send, panic = 0x465A70, self.rq(0x9BAEE0), self.rq(0x9BA6D0)
            gets = [[0x46C9E0], [0x46E580], [0x46EE00]]
        else:
            legacy = any(
                n.endswith("::GraphwarLevelGenerator::generate_level_custom")
                for _, n in self.symbols
            )
            close = "" if legacy else ">"
            self.entry = self.pick(
                "::GraphwarLevelGenerator" + close + "::generate_level_custom"
            )
            end = min(a for a, _ in self.symbols if a > self.entry)
            place = self.pick("::GraphwarLevelGenerator" + close + "::place_entity")
            send = self.pick("::GraphwarEventQueue" + close + "::send_buffer")
            panic = self.one("core::cell::panic_already_borrowed")
            if legacy:
                # A lookup may be inlined up to get_module. Its caller still
                # fixes the roster order, checked again at each borrow.
                check(rustc_196(path), "legacy player")
                getters = {
                    a
                    for a, n in self.symbols
                    if n.endswith(
                        (
                            "::GraphwarModuleContainer::get_module",
                            "::GraphwarModuleContainer::get_module_wk",
                        )
                    )
                }
                gets = [
                    [dest[0]]
                    for i in disasm_x64(
                        self.rd(self.entry, end - self.entry), self.entry
                    )
                    if i.mnemonic == "call"
                    and (dest := resolve_x64_call(i, self.relative_slots))
                    and dest[0] in getters
                ]
                check(
                    len(gets) == len({a for [a] in gets}) == 3, ("legacy lookups", gets)
                )
            else:
                gets = [
                    sorted(
                        {
                            a
                            for a, n in self.symbols
                            if "::GraphwarModuleContainer>::get_module" in n
                            and n.endswith("::Graphwar" + m + "Manager>")
                        }
                    )
                    for m in ("PlanePos", "Soldier", "Target")
                ]
        for addresses, p in zip(gets, (self.pos, self.sold, self.tgt)):
            check(len(addresses) > 0, ("missing getter", p))
            for a in addresses:
                install(a, lambda u, p=p: self.get(p))
        install(place, self.place)
        install(panic, self.panic)
        code = disasm_x64(self.rd(self.entry, end - self.entry), self.entry)
        [call] = [
            i
            for i in code
            if i.mnemonic == "call"
            and (dest := resolve_x64_call(i, self.relative_slots))
            and dest[0] == send
        ]
        after = call.address + call.size
        self.uc.hook_add(UC_HOOK_CODE, self.before_send, begin=send, end=send)
        self.uc.hook_add(UC_HOOK_CODE, self.after_send, begin=after, end=after)
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.write, begin=self.queue + 16, end=self.queue + 80
        )
        self.saved = self.uc.context_save()
        print(" entry/call/after", *[hex(a) for a in (self.entry, call.address, after)])

    def get(self, p):
        self.holds()
        self.wr(p, q(2))
        if p == self.pos:
            self.turn += 1
        return p

    def holds(self, live=None):
        for p in (self.pos, self.sold, self.tgt):
            cur = self.rq(p), self.rq(p + 16)
            check(cur == ((2, 1) if live == p else (1, 0)), ("rc/loan", self.seq, p, cur))
        check(self.u32(self.data + 16) == 0, "mutex")
        check(self.rd(self.queue + 80, 1) == b"\x01", "buffer flag")

    def terrain(self, u):
        self.holds()
        check(self.rq(self.queue + 16) == 0, "loan at terrain")
        self.seq.append("terrain")
        return 0

    def place(self, u):
        who = u.reg_read(SI) & 0xFFFFFFFF
        self.holds(self.sold if who in (7, 8) else self.tgt)
        check(self.rq(self.queue + 16) == 0, "loan at place")
        self.seq.append(who)
        return int((self.turn, who) in ((1, 8), (2, 20), (4, 7), (5, 19)))

    def accept(self, u):
        self.holds()
        self.seq.append("accept")
        check(self.rq(self.queue + 16) == 0, "loan at accept")
        if self.turn == 6 and self.conflict == "before":
            self.wr(self.queue + 16, q(1))
        return int(self.turn == 6)

    def before_send(self, u, *args):
        self.holds()
        check(
            u.reg_read(DI) == self.queue + 24 and self.rd(self.queue + 16, 8) == q(-1),
            "send_buffer arg/loan",
        )
        self.seq.append("send")

    def after_send(self, u, *args):
        # The release adds one. Seed zero here to leave one reader after it.
        self.holds()
        check(self.rd(self.queue + 16, 8) == q(-1), "send loan")
        if self.conflict == "between":
            self.wr(self.queue + 16, q(0))

    def write(self, u, access, addr, n, val, ud):
        if addr in (self.queue + 16, self.queue + 80):
            self.writes.append((hex(u.reg_read(IP)), addr - self.queue, val))

    def panic(self, u):
        loc = u.reg_read(DI)
        ptr, n, r, c = struct.unpack("<QQII", self.rd(loc, 24))
        check(self.rd(ptr, n) == b"src/graphwar_level_generator.rs", "source")
        self.site = (r, c)
        raise Done

    def case(self, conflict):
        self.uc.context_restore(self.saved)
        self.wr(self.queue, q(1, 1, 0, 0, 8, 0, 0, 0, 8, 0, 0))
        self.turn, self.seq, self.writes, self.site, self.conflict = 0, [], [], None, conflict
        try:
            self.invoke(self.entry, self.gen, 1, self.vts[0], 1, self.vts[1], timeout_us=1000000)
        except Done:
            pass
        check(
            self.seq
            == [
                "terrain",
                7,
                8,
                7,
                8,
                19,
                20,
                7,
                8,
                19,
                20,
                "accept",
                7,
                7,
                8,
                19,
                "terrain",
                7,
                8,
                19,
                20,
                "accept",
            ]
            + ([] if conflict == "before" else ["send"]),
            self.seq,
        )
        flag = self.rd(self.queue + 80, 1)[0]
        loan = i64(self.rd(self.queue + 16, 8))
        if self.orig:
            check(
                self.site == {"normal": None, "before": (86, 26), "between": (87, 26)}[conflict],
                self.site,
            )
        if self.site:
            check(min(self.site) > 0, self.site)
        print(
            " ", conflict, "site", self.site, "flag", flag, "loan", loan, "tail", self.writes[-4:]
        )
        return self.site, flag, loan


def retry_loop(path, previous):
    probe = Probe(path)
    expected = (
        ("normal", False, 0, 0),
        ("before", True, 1, 1),
        ("between", not previous, int(not previous), 1),
    )
    locations = []
    for fault, stopped, buffering, readers in expected:
        site, flag, loan = probe.case(fault)
        check(
            (site is not None, flag, loan) == (stopped, buffering, readers),
            (path, fault, site, flag, loan),
        )
        if site:
            locations.append(site)
    check(len(set(locations)) == (1 if previous else 2), locations)


class Closures(Machine):
    def __init__(self, path=None):
        self.orig = not path
        super().__init__(path or REF_DIR / "game/libgraphwarrust.so", reference=self.orig)
        self.rc, self.sold, self.team = [self.alloc(128) for _ in range(3)]
        for p in (self.rc, self.sold, self.team):
            self.wr(p, q(1, 2))
        self.gen = self.alloc(16)
        self.arg = self.alloc(8)
        self.wr(self.arg, q(self.gen))
        self.wr(self.gen, q(self.rc))
        if self.orig:
            check(self.rq(0x9BAC98) == 0x3C2530, "reloc control")
            self.terrain, self.accept, make, paths, sold, team, get = (
                0x466C20,
                0x4661A0,
                0x466C40,
                0x467530,
                0x46E580,
                0x46E7A0,
                0x3C2120,
            )
        else:
            methods = resolve("linux", self, path)
            self.terrain, self.accept = methods.terrain, methods.layout
            make, paths = methods.make, methods.calc
            sold, team, get = methods.soldier, methods.team, methods.get
        for a, f in (
            (make, self.make),
            (paths, self.inject),
            (sold, self.get_sold),
            (team, self.get_team),
            (get, self.team_of),
        ):
            check(a not in self.hooks, hex(a))
            self.hooks[a] = f
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=a, end=a)
        for a, name in (
            (self.rc + 8, "weak"),
            (self.sold, "sRc"),
            (self.sold + 16, "s"),
            (self.team, "tRc"),
            (self.team + 16, "t"),
        ):
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.record, name, begin=a, end=a + 7)
        self.log = []
        self.invoke(self.terrain, self.arg)
        check(self.log == [("weak", 3), ("terrain", 5)], self.log)
        self.wr(self.rc + 8, q(2))
        print(" terrain/accept", hex(self.terrain), hex(self.accept))

    def record(self, u, kind, a, n, val, name):
        self.log.append((name, val))

    def make(self, u):
        check(u.reg_read(DI) == self.rc and self.rq(self.rc + 8) == 3, "terrain argument")
        self.log.append(("terrain", u.reg_read(SI)))
        return 0

    def get_sold(self, u):
        check(self.rq(u.reg_read(DI)) == self.rc and self.rq(self.rc + 8) == 4, "sold argument")
        self.wr(self.sold, q(2))
        self.log.append(("sRc", 2))
        return self.sold

    def get_team(self, u):
        check(
            self.rq(u.reg_read(DI)) == self.rc and self.rq(self.sold + 16) == 1, "team argument"
        )
        self.wr(self.team, q(2))
        self.log.append(("tRc", 2))
        return self.team

    def team_of(self, u):
        check(
            (self.rq(self.rc + 8), self.rq(self.sold + 16), self.rq(self.team + 16)) == (4, 1, 1),
            "at get_team",
        )
        who = u.reg_read(SI) & 0xFFFFFFFF
        self.log.append(("team", who))
        return self.row["teams"].get(str(who), 2)

    def inject(self, u):
        check(self.rq(u.reg_read(SI)) == self.rc and self.rq(self.rc + 8) == 4, "paths argument")
        self.log.append(("paths", 1))
        self.wr(u.reg_read(DI), self.map)
        return u.reg_read(DI)

    def run(self, row, hashes):
        self.row = row
        roster = row["soldiers"]
        ctrl = self.alloc(8 * 64 + 80) + 8 * 64
        self.wr(ctrl, b"\0" * len(roster) + b"\xff" * (80 - len(roster)))
        for i, x in enumerate(roster, 1):
            self.wr(ctrl - i * 8, q(x))
        self.wr(self.sold + 48, q(ctrl, 63, 56 - len(roster), len(roster)))
        paths = row["paths"]
        if paths:
            ctrl = self.new(32 * 64 + 80, 16) + 32 * 64
            grp = bytearray([255] * 64)
            for k, v in paths.items():
                h = hashes[int(k)]
                i = h & 63
                while grp[i] != 255:
                    i = (i + 1) & 63
                grp[i] = h >> 57
                ptr = 4 if not v else self.new(4 * len(v), 4)
                if v:
                    self.wr(ptr, struct.pack("<" + "I" * len(v), *v))
                self.wr(ctrl - (i + 1) * 32, q(int(k), len(v), ptr, len(v)))
            self.wr(ctrl, bytes(grp + grp[:16]))
            self.map = q(ctrl, 63, 56 - len(paths), len(paths), 12345, 45678)
        else:
            ctrl = self.alloc(16)
            self.wr(ctrl, b"\xff" * 16)
            self.map = q(ctrl, 0, 0, 0, 12345, 45678)
        self.log = []
        vote = self.invoke(self.accept, self.arg) & 255
        check(vote == int(row["accept"]), (row["name"], vote, row["accept"]))
        check(not self.blocks, "remaining allocations")
        check(
            (
                self.rq(self.rc + 8),
                self.rq(self.sold),
                self.rq(self.sold + 16),
                self.rq(self.team),
                self.rq(self.team + 16),
            )
            == (2, 1, 0, 1, 0),
            "leaked",
        )
        return vote, self.log


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--previous", action="append", type=Path, default=[])
    p.add_argument("--player", action="append", type=Path, default=[])
    a = p.parse_args()
    retry_loop(None, False)
    fixture = Path(__file__).resolve().parents[1] / "fixtures/level_balance.jsonl"
    rows = [
        row
        for line in fixture.read_text(encoding="utf-8").splitlines()
        if line.strip() and "accept" in (row := json.loads(line))
    ]
    check(len(rows) == 20, len(rows))
    o = Closures()
    ptr = o.alloc(24)
    hashes = {}
    for entity in sorted({int(k) for row in rows for k in row["paths"]}):
        o.wr(ptr, q(12345, 45678, entity))
        hashes[entity] = o.invoke(0x47DEC0, ptr, ptr + 16)
    truth = [o.run(row, hashes) for row in rows]
    for previous, images in ((True, a.previous), (False, a.player)):
        for path in images:
            print(path, "previous" if previous else "current")
            retry_loop(path, previous)
            m = Closures(path)
            for row, want in zip(rows, truth, strict=True):
                got = m.run(row, hashes)
                check(got == want, (row["name"], got, want))
    print(
        "PASS: 3 layout cases, 20 acceptance rows per image",
        1 + len(a.previous) + len(a.player),
        "images",
    )


if __name__ == "__main__":
    main()
