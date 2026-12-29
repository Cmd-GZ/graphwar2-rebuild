#!/usr/bin/env python3
"""Check manager receivers, borrow order and panic sites in place_entity.

Every image contributes static Location references. For Linux x86-64 also
run the placement loop with controlled words and a different position and
obstacle receiver per attempt. Stop at panic entry, before any unwinding.
Each manager retains one external owner. Only sincos uses host libm.
"""

import argparse
import gc
import struct
from collections import Counter
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

import level_place_sites as sites
from level_generator_oracle import Oracle
from level_place_loans import Placement, Trial, doubles, q
from level_place_sites import FILE, ORIGINAL, PREVIOUS
from linux_oracle import _require as check
from player_machine import DI, DX, SI, SP


MAX_READ = (1 << 63) - 1
WRITER = (1 << 64) - 1
PANICS = {
    "missing": ("core::option::unwrap_failed", 0x925410),
    "busy_read": ("core::cell::panic_already_mutably_borrowed", 0x925320),
    "busy_write": ("core::cell::panic_already_borrowed", 0x9252F0),
}
LOOKUPS = ("team", "write", "read", "grid")


class Stopped(Exception):
    pass


class Placer(Placement):
    def __init__(self, path):
        super().__init__(path)
        self.readers = [self.alloc(128) for i in range(3)]
        self.grids = [self.obstacle] + [self.alloc(128) for i in range(2)]
        self.objects = [self.team, self.position, *self.readers, *self.grids]
        # The first three handles were already instrumented in Placement.
        for p in self.objects:
            if p not in self.roots:
                self.uc.hook_add(
                    UC_HOOK_MEM_WRITE, self.track, None, begin=p, end=p + 16
                )
        for label, (name, address) in PANICS.items():
            pc = self.one(name) if path else address
            check(pc not in self.hooks, ("duplicate panic hook", hex(pc)))
            self.uc.hook_add(UC_HOOK_CODE, self.stop, label, begin=pc, end=pc)
        self.callsites = {}

    def flags(self):
        return tuple((self.rq(p), self.rq(p + 16)) for p in self.objects)

    def track(self, uc, kind, addr, size, value, _data):
        (idx,) = [i for i, p in enumerate(self.objects) if addr in (p, p + 16)]
        check(size == 8, ("narrow borrow update", addr, size))
        self.events.append(
            (
                "borrow" if addr == self.objects[idx] + 16 else "release",
                idx,
                value & WRITER,
            )
        )

    def stop(self, u, pc, size, kind):
        arg = u.reg_read(DI)
        p, n, line, col = struct.unpack("<QQII", self.rd(arg, 24))
        check(n == len(FILE) and self.rd(p, n) == FILE, ("Location", kind, line, col))
        caller = self.rq(u.reg_read(SP))
        self.events.append(("stop", kind, self.flags()))
        raise Stopped(kind, (line, col), caller)

    def acquire(self, u, p):
        check(u.reg_read(DI) == self.generator, "module lookup receiver")
        if p == self.team:
            name = "team"
        elif p == self.position and not self.words:
            name = "write"
        elif p == self.position:
            name = "read"
            p = self.readers[self.words // 2 - 1]
        else:
            check(p == self.obstacle, p)
            name = "grid"
            p = self.grids[self.words // 2 - 1]
        addr = self.rq(u.reg_read(SP))
        check(self.callsites.setdefault(name, addr) == addr, ("different caller", name))
        self.events.append(("get", name, self.objects.index(p), self.flags()))
        if self.mode == name:
            return 0
        check(self.rq(p) == 1, ("stale acquisition", name, self.flags()))
        self.wr(p, q(2))
        return p

    def lookup(self, u):
        check(
            u.reg_read(DI) == self.team + 24 and u.reg_read(SI) & 0xFFFFFFFF == 7,
            "team",
        )
        self.events.append(("team", self.flags()))
        return 2 if self.mode == "no_team" else 0

    def word(self, u):
        check(self.rq(self.rng) == 1, "rng handle leak")
        self.wr(self.rng, q(2))
        check(self.rq(self.rng + 0x110) == (2 if self.words else 0), "rng index")
        self.wr(self.rng + 0x110, q(0))
        self.wr(self.rng + 16, q(1 << 63))
        self.events.append(("word", self.flags()))
        self.words += 1
        check(self.words <= 6, "too many attempts")
        return self.rng

    def all_positions(self, u):
        attempt = self.words // 2
        check(
            u.reg_read(SI) == self.readers[attempt - 1] + 24,
            ("old roster receiver", attempt),
        )
        self.events.append(("ids", self.flags()))
        p = self.new(4, 4)
        self.wr(p, struct.pack("<I", 19))
        self.wr(u.reg_read(DI), q(1, p, 1))
        self.count = 0

    def find(self, u):
        attempt = self.words // 2
        check(
            u.reg_read(SI) == self.readers[attempt - 1] + 24
            and u.reg_read(DX) & 0xFFFFFFFF == 19,
            ("old position receiver", attempt),
        )
        self.events.append(("position", self.flags()))
        close = self.mode in ("distance_retry", "both_retry") and attempt == 1
        self.wr(u.reg_read(DI), q(1) + doubles(-12.5 if close else -9.5, 0.0, 0.5))

    def math(self, u, pc, *_):
        self.events.append(("cmp" if pc == self.comparison else "length", self.flags()))

    def free_ids(self, u, *_):
        self.events.append(("free", self.flags()))

    def probe(self, u):
        attempt = self.words // 2
        check(
            u.reg_read(DI) == self.grids[attempt - 1] + 24,
            ("old obstacle receiver", attempt),
        )
        self.count += 1
        self.events.append(("sample", self.rd(u.reg_read(SI), 16), self.flags()))
        return int(
            self.mode == "obstacle_retry"
            and attempt == 1
            or self.mode == "both_retry"
            and attempt == 2
        )

    def host(self, u, name):
        if name == "sincos":
            self.events.append(("sincos", doubles(self.xmm_get(0)), self.flags()))
            return Oracle.sincos(self, u)
        return super().host(u, name)

    def assign(self, u):
        check(
            u.reg_read(DI) == self.position + 24 and u.reg_read(SI) & 0xFFFFFFFF == 7,
            "write did not use original position receiver",
        )
        position = self.rd(u.reg_read(DX), 24)
        check(position == doubles(-12.5, 0.0, 0.5), "position")
        self.events.append(("assign", position, self.flags()))

    def trial(self, mode, busy=0):
        self.uc.context_restore(self.saved)
        self.mode = mode
        self.case = Trial(mode)
        self.events = []
        self.words = 0
        self.formed = None
        self.wr(self.rng, q(1, 1))
        self.wr(self.rng + 0x110, q(0))
        self.blocks.clear()
        for p in self.objects:
            self.wr(p, q(1, 1, 0))
        if busy:
            p = {
                "team.borrow": self.team,
                "read.borrow": self.readers[0],
                "read.again": self.readers[0],
                "grid.borrow": self.obstacle,
                "write.borrow_mut": self.position,
            }[mode]
            self.wr(p + 16, q(busy))
        try:
            ret = self.invoke(self.entry, self.generator, 7, timeout_us=3_000_000)
        except Stopped as exc:
            kind, loc, retpc = exc.args
            check(mode in ORIGINAL, (mode, exc.args))
            want = (
                "missing"
                if mode in LOOKUPS
                else "busy_write"
                if mode == "write.borrow_mut"
                else "busy_read"
            )
            check(kind == want, (mode, exc.args))
            return self.events, loc, retpc
        check(mode not in ORIGINAL and ret & 255 == 0, (mode, ret))
        check(
            not self.blocks and self.flags() == ((1, 0),) * len(self.objects),
            "successful cleanup",
        )
        check(self.rq(self.rng) == 1, "rng cleanup")
        counts = Counter(x[0] for x in self.events)
        attempts = {
            "no_team": 0,
            "distance_retry": 2,
            "obstacle_retry": 2,
            "both_retry": 3,
        }.get(mode, 1)
        check(
            counts["sample"]
            == (
                0
                if mode == "no_team"
                else 48 + (mode in ("obstacle_retry", "both_retry"))
            ),
            (mode, counts),
        )
        check(
            counts["word"] == attempts * 2
            and counts["ids"] == counts["free"] == attempts
            and counts["assign"] == bool(attempts),
            (mode, counts),
        )
        return self.events, None, None


def compare(rows, base):
    check(rows.keys() == base.keys(), "case set")
    for case, events in rows.items():
        check(base[case] == events, ("trace mismatch", case))


def suite(path, static, base=None):
    machine = Placer(path)
    rows = {}
    linked = {}
    for mode in (
        *ORIGINAL,
        "no_team",
        "success",
        "distance_retry",
        "obstacle_retry",
        "both_retry",
    ):
        settings = (0,)
        if mode.endswith(".borrow"):
            settings = (WRITER, MAX_READ)
        if mode == "read.again":
            settings = (MAX_READ - 1,)
        if mode == "write.borrow_mut":
            settings = (1, WRITER)
        for busy in settings:
            events, loc, target = machine.trial(mode, busy)
            rows[mode, busy] = events
            if loc:
                # Missing reader and grid use the same panic return PC.
                # Identify them by arguments, never by return address alone.
                if mode not in linked:
                    print(mode, loc, "return", hex(target))
                check(linked.setdefault(mode, loc) == loc, ("repeated site", mode))
    check(linked == static, ("runtime Location mismatch", linked, static))
    check(len(rows) == 18 and sum(map(len, rows.values())) == 709, "event counts")
    check(len(set(machine.callsites.values())) == len(LOOKUPS), machine.callsites)
    if base is None:
        check(
            machine.callsites
            == dict(zip(LOOKUPS, (0x465A8D, 0x465AA3, 0x465BF4, 0x465DAB))),
            "reference getters",
        )
        run = rows["both_retry", 0]
        check(
            [(e[1], e[2]) for e in run if e[0] == "get"]
            == [
                ("team", 0),
                ("write", 1),
                ("read", 2),
                ("read", 3),
                ("grid", 6),
                ("read", 4),
                ("grid", 7),
            ],
            "receiver order",
        )
        check(
            [e[1] for e in run if e[0] == "release"] == [2, 3, 6, 4, 7, 1, 0],
            "release order",
        )
    else:
        compare(rows, base)
    print("lookup returns", {n: hex(p) for n, p in machine.callsites.items()})
    print(len(rows), "cases", sum(map(len, rows.values())), "events")
    return rows


class WrongWriter(Placer):
    def assign(self, u):
        u.reg_write(DI, self.readers[0] + 24)
        super().assign(u)


class StaleReader(Placer):
    def all_positions(self, u):
        if self.words >= 4:
            u.reg_write(SI, self.readers[0] + 24)
        super().all_positions(u)


class StaleGrid(Placer):
    def probe(self, u):
        if self.words >= 4:
            u.reg_write(DI, self.grids[0] + 24)
        return super().probe(u)


def negative(reference):
    changed = dict(reference)
    case = ("both_retry", 0)
    events = changed[case] = list(reference[case])
    events[-2], events[-1] = events[-1], events[-2]
    cases = [
        (
            "initial write handle",
            lambda: WrongWriter(None).trial("success"),
            "write did not use original",
        ),
        (
            "new position receiver",
            lambda: StaleReader(None).trial("distance_retry"),
            "old roster receiver",
        ),
        (
            "new obstacle receiver",
            lambda: StaleGrid(None).trial("obstacle_retry"),
            "old obstacle receiver",
        ),
        ("previous as player", lambda: sites.verify(PREVIOUS, "player"), "order"),
        ("player as previous", lambda: sites.verify(ORIGINAL, "previous"), "order"),
        (
            "column",
            lambda: sites.verify({**ORIGINAL, "grid": (260, 112)}, "player"),
            "line or column",
        ),
        (
            "line",
            lambda: sites.verify({**ORIGINAL, "write.borrow_mut": (230, 33)}, "player"),
            "line or column",
        ),
        (
            "order",
            lambda: sites.verify({**ORIGINAL, "team": (210, 105)}, "player"),
            "order",
        ),
        ("release", lambda: compare(changed, reference), "trace mismatch"),
    ]
    for name, run, why in cases:
        try:
            run()
        except AssertionError as e:
            check(why in str(e), (name, str(e)))
            print("negative rejected", name)
        else:
            raise AssertionError(("accepted", name))


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument(
        "--player",
        action="append",
        type=Path,
        default=[],
        help="Rebuilt Linux/Android shared library or Windows DLL",
    )
    ap.add_argument(
        "--previous",
        action="append",
        type=Path,
        default=[],
        help="Before moving the two manager lookups out of the outer loop",
    )
    ap.add_argument("--originals-only", action="store_true")
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    files = args.player + args.previous
    if args.originals_only == bool(files):
        ap.error("supply --player or --previous, or use --originals-only alone")
    arches = sites.players(files)
    reference = None
    seen = set()
    for version, arch, m, pc, length in sites.originals():
        print("original", version, arch)
        check((version, arch) not in seen, ("duplicate original", version, arch))
        seen.add((version, arch))
        points = sites.inspect(arch, m, pc, length, "original")
        if arch == "linux":
            reference = suite(None, points)
        del m
        gc.collect()
    check(len(seen) == 12 and reference, ("reference suite", seen))
    linux = 0
    for role, paths in (("player", args.player), ("previous", args.previous)):
        for path in paths:
            arch = arches[path]
            print(role, arch, sha256(path.read_bytes()).hexdigest())
            points = sites.inspect(arch, *sites.rebuilt(path, arch), role)
            if arch == "linux":
                suite(path, points, reference)
                linux += 1
            gc.collect()
    if args.negative:
        negative(reference)
    print(
        f"PASS static originals={len(seen)} players={len(args.player)} previous={len(args.previous)}"
        f" Linux traces originals=1 rebuilds={linux}"
    )


if __name__ == "__main__":
    main()
