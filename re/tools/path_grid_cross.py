#!/usr/bin/env python3
"""Exercise calculate_paths on five 2.0.60 images and optional Android and Windows builds.

Run set_position and the traversal, including real map inserts and vector growth.
Supply manager storage, fixed hash state, masks, allocation and OS/CRT imports.
The callable sites share implementations. Types describe the reachable symbol
set, never the source type of one particular growth call.
"""

import argparse
import gc
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import pack

import path_grid_android as android
import path_grid_windows as windows
from campaign_layout_edges import q
from grid_sites import CALCULATE, GROW_TYPES, grow
from level_retry_order import player_images
from linux_oracle import SHA256
from linux_oracle import _require as check
from macos_machine import mac_imports
from macos_module_check import Modules, specializations
from macos_symbols import Mach, slices
from module_container_oracle import ANDROID
from path_grid_oracle import EXPECTED, Grid, cases, vec
from path_grid_trace import CALC, POS, Trace, terrain
from unicorn import arm64_const as arm
from windows_pe_check import ORIGINAL_SHA256


class Darwin(Modules):
    def __init__(self, arch, pts, holes, seed):
        super().__init__(arch, lse=True)
        self.f = arch.one(CALC)
        self.reg = self.module_container()
        self.wr(self.reg, q(1, 2))
        self.weak, self.out = self.alloc(8), self.alloc(48)
        self.wq(self.weak, self.reg)
        add = specializations(
            arch, "graphwar_module_container::GraphwarModuleContainer", "add_module"
        )

        def register(kind, size, relative):
            rc = self.rc(size)
            self.wr(rc, q(1, 2))
            self.wq(rc + 24, rc)
            self.add_module(self.reg, add["Graphwar" + kind + "Manager"], rc)
            arc = self.alloc(80)
            self.wr(arc, q(1, 1, 0, 0))
            self.wq(rc + 24 + relative, arc)
            return rc + 24, arc + 32

        self.pos, pt = register("PlanePos", 24, 16)
        self.obs, ot = register("Obstacle", 80, 24)
        queue = self.rc(64)
        self.wq(queue, 1)
        self.wq(self.pos + 8, queue)
        self.wr(queue + 24, q(16, self.alloc(16 * 72), 0, 0, 0, 8, 0, 0))
        sentinel = self.alloc(16)
        self.wr(sentinel, b"\xff" * 16)
        self.wr(pt, q(sentinel, 0, 0, 0, seed, 45678))
        mask = terrain(holes)
        self.grid = self.alloc(len(mask))
        self.wr(self.grid, mask)
        self.wr(ot, q(len(mask), self.grid, len(mask)))
        self.locks = {}
        self.blocks = mac_imports(
            self, random_bytes=q(54321, 45678), mutexes=self.locks
        )
        arg = self.alloc(24)
        for sid, x, y in pts:
            self.wr(arg, pack("<3d", x, y, 0.5))
            self.invoke(arch.one(POS + "set_position"), self.pos, sid, arg)
        check(self.rq(queue + 48) == len(pts), "position events")
        self.roster = [
            int.from_bytes(self.rd(b, 4), "little") for b in self.buckets(pt, 32)
        ]

    def run(self):
        live = self.blocks.copy()
        if self.arm:
            self.uc.reg_write(arm.UC_ARM64_REG_X8, self.out)
            self.invoke(self.f, self.weak)
        else:
            self.invoke(self.f, self.out, self.weak)
        check(
            len(self.locks) == (2 if self.roster else 1)
            and not any(self.locks.values()),
            "unlocked managers",
        )
        for address in self.locks:
            live[address] = 64
        table = {}
        if self.roster:
            count = self.rq(self.out + 8) + 1
            live[self.rq(self.out) - 32 * count] = 33 * count + (8 if self.arm else 16)
            for b in self.buckets(self.out, 32):
                sid = int.from_bytes(self.rd(b, 4), "little")
                table[sid] = vec(self, b + 8)
                live[self.rq(b + 16)] = self.rq(b + 8) * 4
        check(self.rq(self.out + 24) == len(table) == len(self.roster), "result length")
        check(live == self.blocks, ("scratch retention", live, self.blocks))
        return table


EXTRA = {
    "left": ({9: [9]}, 10),
    "corridor": ({1: [1, 2], 2: [2, 1]}, 76),
    "blocked": ({k: [k] for k in range(1, 6)}, 5),
    "straight": ({1: [1, 2], 2: [2, 1]}, 49),
    "lane": ({k: [*range(k, 0, -1), *range(k + 1, 11)] for k in range(1, 11)}, 320),
}


def controls():
    # Force the left expansion site, then grow a stack to 32 in two directions.
    yield "left", [(9, 0.0, 0.0)], [(0, 0), (-1, -1), (0, -1)], 1
    yield "corridor", [(1, 0, 0), (2, 5.5, 0)], [(i, 0) for i in range(12)], 1
    inputs = {name: (p, h, s) for name, p, h, s in cases()}
    pts, _, seed = inputs["cross"]
    yield "blocked", pts, [], seed
    pts, h, seed = inputs["turn"]
    yield "straight", pts, [*h, (1, 1), (1, 2), (1, 3)], seed
    # Ten horizontal occupants with both vertical neighbors of each occupied cell blocked.
    yield (
        "lane",
        [(k, k * 0.5, 0) for k in range(1, 11)],
        [(k, 0) for k in range(1, 11)],
        1,
    )


def compare(name, actual, expected):
    if actual != expected:
        if isinstance(actual, list):
            index = next(
                (
                    i
                    for i, (a, b) in enumerate(zip(actual, expected, strict=False))
                    if a != b
                ),
                min(len(actual), len(expected)),
            )
            raise AssertionError(
                (name, index, actual[index : index + 1], expected[index : index + 1])
            )
        raise AssertionError((name, actual, expected))


def negative(obs):
    def reject(label, actual, expected):
        try:
            compare(label, actual, expected)
        except AssertionError as e:
            check(e.args[0][0] == label, e)
            return
        raise AssertionError(("accepted mismatch", label))

    # First compare actual different boards, then test the trace comparator
    # on the same table with one altered or missing ordered event.
    for a, b in (("blocked", "cross"), ("straight", "turn"), ("same-1", "same-77")):
        reject(a, obs[a][0], obs[b][0])
    events = obs["lane"][1]
    for tag in ("occupy", "grow", "pixel", "probe", "drop", "row", "p", "O"):
        i = next(i for i, e in enumerate(events) if e[0] == tag)
        reject(tag, events[:i] + events[i + 1 :], events)
    i = next(
        i for i in range(len(events) - 1) if events[i][0] == events[i + 1][0] == "push"
    )
    reject("push", events[:i] + [events[i + 1], events[i]] + events[i + 2 :], events)
    # Preserve the event count and change individual payloads.
    for tag in ("grow", "pixel", "probe", "drop", "lookup"):
        i = next(i for i, e in enumerate(events) if e[0] == tag)
        changed = events.copy()
        changed[i] = (*events[i][:-1], None)
        reject(tag, changed, events)
    print("rejected 3 board mismatches and 14 synthetic changes")


def argument_images():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--trace", action="store_true", help="print every normalized event")
    ap.add_argument("--negative", action="store_true")
    ap.add_argument("--originals-only", action="store_true")
    ap.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="Android ARM64 ELF or Windows x64 DLL with V32 and Vector2D<i32>",
    )
    ap.add_argument(
        "--tuple-player",
        type=Path,
        action="append",
        default=[],
        help="historical control with V32 keys and (i32, i32) directions",
    )
    args = ap.parse_args()
    if not __debug__:
        ap.error("do not use -O for a verification run")
    if args.originals_only == bool(args.player or args.tuple_player):
        ap.error(
            "supply --player or --tuple-player, or explicitly use --originals-only"
        )
    tags = player_images([*args.player, *args.tuple_player])
    arms, pes = [], []
    for tag, paths in ((GROW_TYPES[0], args.player), ("(i32, i32)", args.tuple_player)):
        for p in paths:
            if tags[p] not in ("windows", "android"):
                ap.error(
                    "expected Android ARM64 or Windows x64. Use path_grid_oracle.py for Linux"
                )
            images = arms if tags[p] == "android" else pes
            images.append((p, tag, sha256(p.read_bytes()).hexdigest()))
    return args, arms, pes


def observe(arch, case, g, table, events):
    name, *inputs = case
    guest = Darwin(arch, *inputs)
    stream = Trace(guest)
    value = guest.run()
    compare("position order", guest.roster, g.order)
    compare("origin order", stream.sources, g.order)
    compare(arch.arch + " " + name, value, table)
    compare(arch.arch + " " + name + " events", stream.events, events)
    return value, stream.events


def totals(label, literal, stats, counts, grows, data):
    n = sum(len(rows) for rows, _ in literal.values())
    hits = sum(count for _, count in literal.values())
    base = label == "cases"
    check(
        stats
        == Counter(
            boards=len(literal), origins=n, samples=hits, scope=1254 if base else 2192
        ),
        stats,
    )
    expected = Counter({(t, 0): n for t in ("directions", "stack", "hits")})
    expected.update(
        {("stack", 4): 7, ("hits", 4): 6}
        if base
        else {
            ("stack", 4): 15,
            ("stack", 8): 12,
            ("stack", 16): 8,
            ("hits", 4): 10,
            ("hits", 8): 10,
        }
    )
    check(grows == expected, ("growth by old capacity", grows))
    # Guest return hooks record the site and new capacity in Android and Windows.
    sites = Counter(i for name in literal for i, _, _ in data[name].growth)
    visit = [sites[i] for i in range(7)]
    check(
        visit == ([22, 0, 22, 3, 4, 0, 28] if base else [20, 0, 20, 22, 12, 1, 40]),
        ("growth sites", visit),
    )
    # Two outer P/p changes per board. Each origin visits every ID under a nested shared loan.
    occupied = sum(len(rows) ** 2 for rows, _ in literal.values())
    refs = Counter(
        P=2 * (len(literal) + n),
        O=2 * n,
        p=2 * len(literal) + 4 * n + 2 * occupied,
        o=2 * hits,
    )
    calls = Counter(
        push=hits,
        probe=hits,
        lookup=occupied + n,
        occupy=occupied,
        row=n,
        drop=5 * n + sum(bool(rows) for rows, _ in literal.values()),
        grow=sum(sites.values()),
        pixel=hits - (8 if base else 0),
    )
    check(counts == refs + calls, ("event counts", counts, refs + calls))
    allocs = Counter(op for name in literal for op, _, _ in data[name].allocations)
    expected_allocs = (187, 159, 13) if base else (214, 189, 55)
    check(
        allocs
        == Counter(
            dict(zip(("malloc", "free", "realloc"), expected_allocs, strict=True))
        ),
        ("arm allocator counts", allocs),
    )
    print(
        label,
        "per image",
        sum(counts.values()),
        dict(counts),
        "growth by old capacity",
        dict(grows),
    )
    print(label, "scope on Linux, Windows, Android", dict(stats))
    print(
        label,
        "Android and Windows growth calls",
        visit,
        "Android allocator calls",
        dict(allocs),
    )


def guests(paths, cls, digest):
    machines = []
    for path, element, expected in [(None, "original", digest), *paths]:
        game = cls(path, element)
        check(game.digest == expected, ("changed image", path))
        check(
            all(game.digest != other.digest for other in machines),
            ("duplicate after load", path),
        )
        machines.append(game)
    return machines


class Suite:
    def __init__(self, arm_paths, pe_paths):
        self.arms = guests(arm_paths, android.Android, ANDROID)
        self.pes = guests(pe_paths, windows.Windows, ORIGINAL_SHA256)
        self.macs = [Mach(arch, d, extra_crates=(b"",)) for arch, d in slices().items()]
        check({m.arch for m in self.macs} == {"x86_64", "arm64"}, "Mach-O slices")
        for m in self.macs:
            print(
                m.arch,
                sha256(m.data).hexdigest(),
                "set_position",
                hex(m.one(POS + "set_position")),
                "calculate_paths",
                hex(m.one(CALC)),
                "grow",
                hex(m.one(grow(GROW_TYPES[0]))),
            )
        self.linux = {}
        self.records = [{} for _ in self.arms]
        self.apple = {m.arch: {} for m in self.macs}

    def run_board(self, case, expected, trace):
        name, points, holes, seed = case
        check(name not in self.linux, ("duplicate board", name))
        g = Grid(points, holes, seed)
        reference = Trace(g)
        rows = g.run(False)
        self.linux[name] = (rows, g.scope)
        events = reference.events
        table = {k: r[0] for k, r in rows.items()}
        queries = sum(len(r[2]) for r in rows.values())
        check((table, queries) == expected, ("reference", name))
        compare("Linux order", reference.sources, g.order)
        for m in self.macs:
            self.apple[m.arch][name] = observe(m, case, g, table, events)
        original = self.records[0]
        for i, a in enumerate(self.arms):
            actual = a.run(points, holes, seed)
            compare("android " + name, a.trace_log.events, events)
            android.compare(name, actual, self.linux, original if i else None)
            self.records[i][name] = actual
        growth = original[name].growth
        for w in self.pes:
            w.board(name, points, g, rows)
            compare("windows " + name, w.trace_log.events, events)
            compare("Windows growth " + name, w.growth, growth)
        print(
            name,
            "order",
            g.order,
            "scope",
            len(g.scope),
            "events",
            len(events),
            "paths",
            table,
        )
        if trace:
            for i, event in enumerate(events):
                print(name, i, event)
        if name == "cross":
            self.cross = (g, points, rows)
        if name == "left":
            check(growth.count((5, 4, 8)) == 1 and len(growth) == 4, "left growth")
        if name == "corridor":
            check(len(g.scope) == 284 and len(growth) == 12, "corridor totals")
            extra = Counter(old for site, old, _ in growth if 2 <= site < 6)
            check(extra == Counter({n: 2 for n in (0, 4, 8, 16)}), "corridor capacity")
        return events, dict(
            boards=1, origins=len(rows), samples=queries, scope=len(g.scope)
        )

    def negative(self):
        for obs in self.apple.values():
            negative(obs)
        for data in self.records:
            android.negative(data, self.linux, self.records[0])
        for w in self.pes:
            windows.negative(w, *self.cross)


def main():
    args, arm_paths, pe_paths = argument_images()
    print("linux", SHA256, "calculate_paths", hex(CALCULATE))
    suite = Suite(arm_paths, pe_paths)
    for boards, literal in ((cases, EXPECTED), (controls, EXTRA)):
        counts, grows, stats = Counter(), Counter(), Counter()
        for case in boards():
            events, summary = suite.run_board(case, literal[case[0]], args.trace)
            stats.update(summary)
            counts.update(e[0] for e in events)
            grows.update((e[1], e[2]) for e in events if e[0] == "grow")
            gc.collect()
        totals(boards.__name__, literal, stats, counts, grows, suite.records[0])
    if args.negative:
        suite.negative()
    print(
        f"PASS originals=5 players={len(args.player)} tuple_controls={len(args.tuple_player)}"
    )


if __name__ == "__main__":
    main()
