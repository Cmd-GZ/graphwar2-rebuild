#!/usr/bin/env python3
"""Check the lifetime of both position borrows in x86-64 place_entity.

Run each guest loop with fixed words and intercepted manager calls.
The guest computes its own attempts, distance, radii, angle and positions.
Only the imported sincos is delegated to host libm.
"""

import argparse
import math
import struct
from dataclasses import dataclass
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from level_generator_oracle import HALF, Oracle
from linux_oracle import REF_DIR, _require as check
from player_machine import DI, DX, SI, XMM0, Machine
from v3_gap_b6_backend_drop import disasm_x64, resolve_x64_call


def q(*args):
    return struct.pack("<" + "Q" * len(args), *args)


def doubles(*args):
    return struct.pack("<" + "d" * len(args), *args)


@dataclass(frozen=True)
class Trial:
    name: str
    team: int = 0
    earlier: tuple = ()
    block_at: int = 0
    repeats: int = 0
    attempts: int = 1
    failed: bool = False


def trials():
    yield Trial("missing-team", 2, attempts=0)
    yield Trial("empty-left")
    yield Trial("empty-right", 1)
    yield Trial("missing-position", earlier=(None,))
    yield Trial("mixed", earlier=(None, (2.0, 3.0), (-9.5, 0.0)))
    yield Trial("equal", earlier=((-9.5, 0.0),))
    yield Trial("outside", earlier=((math.nextafter(-9.5, math.inf), 0.0),))
    yield Trial("inside", earlier=((math.nextafter(-9.5, -math.inf), 0.0),), attempts=2)
    yield Trial("hit-first", earlier=((-12.5, 0.0), None), attempts=2)
    yield Trial("hit-middle", earlier=((2.0, 3.0), (-12.5, 0.0), None), attempts=2)
    yield Trial("last", earlier=((-12.5, 0.0),), repeats=99, attempts=100)
    yield Trial("abort", earlier=((-12.5, 0.0),), repeats=100, attempts=100, failed=True)
    yield Trial("obstacle-abort", block_at=1, repeats=100, attempts=100, failed=True)
    for i in range(1, 49):
        yield Trial(f"obstacle-{i}", block_at=i, repeats=1, attempts=2)


class Placement(Machine):
    def __init__(self, path=None):
        original = path is None
        super().__init__(path or REF_DIR / "game/libgraphwarrust.so", reference=original)
        self.generator = self.alloc(16)
        self.wr(self.generator, q(self.alloc(32), self.alloc(32)))
        self.rng = self.alloc(512)
        self.wr(self.rng, q(1, 1))
        self.team, self.position, self.obstacle = [self.alloc(128) for _ in range(3)]
        self.roots = (self.team, self.position, self.obstacle)
        for i, p in enumerate(self.roots):
            self.wr(p, q(1, 1, 0))
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.track, i, begin=p, end=p + 16)

        def install(pc, fn):
            check(pc not in self.hooks, ("duplicate hook", hex(pc)))
            self.hooks[pc] = fn
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

        if original:
            check(self.rq(0x9BAC98) == 0x3C2530, "relocation control")
            check(self.rq(0x9BACA8) == 0x887090, "length relocation")
            self.entry, end = 0x465A70, 0x4661A0
            getters = (0x46E7A0, 0x46C9E0, 0x46EBE0)
            methods = (0x3C2120, 0x3C66A0, 0x3C62B0, 0x3F15B0, 0x3C64C0)
            rng = self.rq(0x9BB290)
        else:
            legacy = any(
                s.endswith("::GraphwarLevelGenerator::place_entity") for _, s in self.symbols
            )
            close = "" if legacy else ">"
            self.entry = self.pick("::GraphwarLevelGenerator" + close + "::place_entity")
            end = min(a for a, _ in self.symbols if a > self.entry)
            if legacy:
                # Generic parameters are absent in these symbols. Check all four
                # call sites and validate the returned receivers at each use.
                targets = {
                    a
                    for a, s in self.symbols
                    if s.endswith("::GraphwarModuleContainer::get_module_wk")
                }
                [team, pos, current, obs] = [
                    dest[0]
                    for ins in disasm_x64(self.rd(self.entry, end - self.entry), self.entry)
                    if ins.mnemonic == "call"
                    and (dest := resolve_x64_call(ins, self.relative_slots))
                    and dest[0] in targets
                ]
                check(pos == current and len({team, pos, obs}) == 3, "legacy getter sites")
                getters = (team, pos, obs)
            else:
                getters = []
                for part in ("Team", "PlanePos", "Obstacle"):
                    [pc] = {
                        a
                        for a, s in self.symbols
                        if "GraphwarModuleContainer>::get_module_wk::<" in s
                        and s.endswith("::Graphwar" + part + "Manager>")
                    }
                    getters.append(pc)
            methods = [
                self.pick("::Graphwar" + part + "Manager" + close + "::" + fn)
                for part, fn in (
                    ("Team", "get_team"),
                    ("PlanePos", "get_all_positions"),
                    ("PlanePos", "get_position"),
                    ("Obstacle", "is_obstacle"),
                    ("PlanePos", "set_position"),
                )
            ]
            rng = self.pick("::rngs::thread::thread_rng")
        for pc, p in zip(getters, self.roots):
            install(pc, lambda uc, p=p: self.acquire(uc, p))
        for pc, cb in zip(
            methods, (self.lookup, self.all_positions, self.find, self.probe, self.assign)
        ):
            install(pc, cb)
        install(rng, self.word)
        body = disasm_x64(self.rd(self.entry, end - self.entry), self.entry)
        [compare] = [ins for ins in body if ins.mnemonic in ("ucomisd", "comisd")]
        test = compare.address
        self.compare_regs = [int(compare.reg_name(op.reg)[3:]) for op in compare.operands]
        targets = (
            {0x887090}
            if original
            else {
                a for a, s in self.symbols if s.endswith("::Vector2D<f64>" + close + "::length")
            }
        )
        calls = [
            ins.address
            for ins in body
            if ins.mnemonic == "call"
            and (dest := resolve_x64_call(ins, self.relative_slots))
            and dest[0] in targets
        ]
        inline = [ins.address for ins in body if ins.mnemonic == "sqrtsd"]
        [distance] = calls + inline
        if original:
            check((calls, test) == ([0x465CDA], 0x465CF9), "Linux distance sites")
        print(
            "  entry",
            hex(self.entry),
            "length" if calls else "sqrt",
            hex(distance),
            "test",
            hex(test),
        )
        self.comparison = test
        self.calls_length = bool(calls)
        for site in (distance, test):
            self.uc.hook_add(UC_HOOK_CODE, self.math, begin=site, end=site)
        self.offsets = {}
        for ins in body:
            if ins.mnemonic in ("addsd", "addpd"):
                reg = ins.reg_name(ins.operands[0].reg)
                site = ins.address + ins.size
                self.offsets[site] = XMM0 + int(reg[3:]), 8 if ins.mnemonic == "addsd" else 16
                self.uc.hook_add(UC_HOOK_CODE, self.added, begin=site, end=site)
        self.phases = set()
        self.total_offsets = 0
        self.prepared = [set(), set(), set()]
        free = self.one("__rustc::__rust_dealloc")
        self.uc.hook_add(UC_HOOK_CODE, self.free_ids, begin=free, end=free)
        self.saved = self.uc.context_save()

    def track(self, uc, kind, addr, n, value, i):
        delta = addr - self.roots[i]
        check(delta in (0, 16) and n == 8, ("rc/borrow", delta, n))
        self.events.append(("return" if delta == 0 else "borrow", i, value))

    def holds(self, expected):
        actual = tuple((self.rq(p), self.rq(p + 16)) for p in self.roots)
        check(actual == expected, (self.case.name, actual, expected))

    def acquire(self, uc, p):
        check(uc.reg_read(DI) == self.generator, "manager lookup")
        check(self.rq(p) in (1, 2) and self.rq(p + 16) == 0, "lookup while busy")
        self.events.append(("module", self.roots.index(p)))
        self.wr(p, q(self.rq(p) + 1))
        return p

    def lookup(self, uc):
        self.holds(((2, 1), (2, 0), (1, 0)))
        check(
            uc.reg_read(DI) == self.team + 24 and (uc.reg_read(SI) & 0xFFFFFFFF) == 7,
            "team query",
        )
        self.events.append(("team", self.case.team))
        return self.case.team

    def word(self, uc):
        self.holds(((2, 1), (2, 0), (1, 0)))
        check(self.rq(self.rng) == 1, "rng leak")
        self.wr(self.rng, q(2))
        if self.words == 0 or self.rq(self.rng + 0x110) == 2:
            self.wr(self.rng + 0x110, q(0))
        else:
            raise AssertionError(("word offset", self.rq(self.rng + 0x110)))
        val = HALF if self.words % 2 or self.words // 2 < max(self.case.repeats, 1) else 0
        self.wr(self.rng + 16, q(val))
        self.events.append(("word", val))
        self.words += 1
        return self.rng

    def all_positions(self, uc):
        self.holds(((2, 1), (3, 1), (1, 0)))
        check(uc.reg_read(SI) == self.position + 24, "position receiver")
        n = len(self.case.earlier)
        ptr = self.new(4 * n, 4) if n else 4
        if n:
            self.wr(ptr, struct.pack("<" + "I" * n, *range(19, 19 + n)))
        self.wr(uc.reg_read(DI), q(n, ptr, n))
        self.next_id = 19
        self.count = 0
        self.events.append(("all", n))

    def find(self, uc):
        self.holds(((2, 1), (3, 2), (1, 0)))
        idx = uc.reg_read(DX) & 0xFFFFFFFF
        check(uc.reg_read(SI) == self.position + 24 and idx == self.next_id, "position ID order")
        self.next_id += 1
        xy = self.case.earlier[idx - 19]
        self.wr(uc.reg_read(DI), q(0) if xy is None else q(1) + doubles(*xy, 0.5))
        self.events.append(("get", idx, xy is not None))

    def math(self, uc, pc, n, data):
        self.observed.append(self.rq(self.position + 16))
        if pc == self.comparison:
            self.thresholds.append(
                doubles(*sorted(self.xmm_get(reg) for reg in self.compare_regs))
            )

    def added(self, uc, pc, n, data):
        if self.formed is not None:
            reg, size = self.offsets[pc]
            raw = uc.reg_read(reg).to_bytes(16, "little")[:size]
            self.formed.extend(raw[i : i + 8] for i in range(0, size, 8))
            self.total_offsets += size // 8

    def free_ids(self, uc, *args):
        self.holds(((2, 1), (3, 1), (1, 0)))
        self.events.append(("free",))

    def xmm_get(self, index):
        return struct.unpack("<d", q(self.uc.reg_read(XMM0 + index) & (2**64 - 1)))[0]

    def host(self, uc, name):
        if name == "sincos":
            self.holds(((2, 1), (2, 0), (2, 1)))
            angle = self.xmm_get(0)
            expected = (self.count // 3) * 2 * math.pi * 0.0625
            check(angle == expected, ("angle", angle, expected))
            self.events.append(("angle", doubles(angle)))
            self.formed = []
            self.queried = []
            self.buildup = []
            return Oracle.sincos(self, uc)
        return super().host(uc, name)

    def probe(self, uc):
        self.holds(((2, 1), (2, 0), (2, 1)))
        check(uc.reg_read(DI) == self.obstacle + 24, "obstacle receiver")
        self.count += 1
        xy = self.rd(uc.reg_read(SI), 16)
        self.events.append(("probe", xy))
        self.prepared[len(self.buildup)].add(len(self.formed))
        self.buildup.append(len(self.formed))
        self.queried.append(xy)
        blocked = self.count == self.case.block_at and self.words <= 2 * self.case.repeats
        if self.count % 3 == 0:
            queries = b"".join(self.queried)
            check(
                sorted(self.formed) == sorted(queries[j : j + 8] for j in range(0, 48, 8)),
                "probe inputs",
            )
            self.phases.add(tuple(self.buildup))
        if blocked or self.count % 3 == 0:
            self.formed = None
        return int(blocked)

    def assign(self, uc):
        self.holds(((2, 1), (2, 2**64 - 1), (1, 0)))
        check(
            uc.reg_read(DI) == self.position + 24 and (uc.reg_read(SI) & 0xFFFFFFFF) == 7,
            "set receiver",
        )
        self.events.append(("set", self.rd(uc.reg_read(DX), 24)))

    def run(self, trial, expected):
        self.uc.context_restore(self.saved)
        self.case, self.events, self.observed, self.thresholds, self.words = trial, [], [], [], 0
        self.formed = None
        result = self.invoke(self.entry, self.generator, 7, timeout_us=3000000) & 0xFF
        self.holds(((1, 0), (1, 0), (1, 0)))
        check(not self.blocks and self.rq(self.rng) == 1, "leak")
        check(
            result == trial.failed and self.words == trial.attempts * 2,
            (trial.name, result, self.words),
        )
        check(
            sum(e[0] == "set" for e in self.events) == (trial.team != 2 and not trial.failed),
            "set count",
        )
        checks = sum(e[0] == "get" and e[2] for e in self.events)
        check(
            self.observed == [expected, expected] * checks,
            (
                trial.name,
                "loan at distance and comparison",
                self.observed[:6],
                "expected",
                expected,
            ),
        )
        check(len(self.thresholds) == checks, "comparison count")
        return self.events, self.thresholds


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--previous", type=Path, action="append", default=[])
    args = p.parse_args()
    reference = None
    for lib, expected in (
        [(None, 2)] + [(path, 1) for path in args.previous] + [(path, 2) for path in args.player]
    ):
        guest = Placement(lib)
        result = [guest.run(t, expected) for t in trials()]
        if reference is None:
            reference = result
        else:
            for t, actual, base in zip(trials(), result, reference, strict=True):
                check(actual == base, (t.name, "guest events differ"))
        check(guest.calls_length == (expected == 2), "length call shape")
        print(
            "  coordinate lanes before callbacks",
            sorted(guest.phases),
            "total",
            guest.total_offsets,
        )
        if expected == 2:
            check(guest.prepared == [{6}, {6}, {6}], ("three precomputed points", guest.prepared))
        else:
            check(guest.prepared == [{2}, {4}, {6}], ("historical lazy points", guest.prepared))
        flat = [e for events, _ in result for e in events]
        stats = (
            len(result),
            len(flat),
            sum(e[0] == "word" for e in flat),
            sum(e[0] == "get" and e[2] for e in flat),
            sum(e[0] == "probe" for e in flat),
        )
        check(stats == (61, 10635, 816, 212, 4060), stats)
        print("  trials=%d events=%d words=%d distance=%d probes=%d" % stats, "borrow", expected)


if __name__ == "__main__":
    main()
