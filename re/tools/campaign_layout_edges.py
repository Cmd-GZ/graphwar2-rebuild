#!/usr/bin/env python3
"""Run campaign layout callbacks in the five original images and supplied players.

Supply synthetic Rc handles, rosters, position results and an empty path map.
Run actual target collection, layout tests and obstacle reads. Stop on entry
to a panic routine. Separately keep the Linux setup's own captures and vary
just the target table, shooter coordinates and path rows.
"""

import argparse
import gc
import hashlib
import math
import struct
import subprocess
from pathlib import Path

from campaign_dispatch import calls
from campaign_open_oracle import Predicate, callbacks
from campaign_setup_order import BOTS
from crossarch_emu import A64
from level_shims import ROOT, read
from linux_oracle import LinuxOracle
from linux_oracle import _require as check
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from module_container_oracle import AndroidOracle
from player_machine import AX, CX, DI, DX, IP, R8, SI, SP, Machine, rustc_196
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn import arm64_const as arm
from windows_machine import WindowsMachine
from windows_pe_check import load_dll

# get_position, calculate_paths, container.get_module<ObstacleManager>, normalise,
# panic_already_borrowed, panic_already_mutably_borrowed, Option::unwrap_failed.
# The Windows entries are VAs in the preferred image.
ORIGINALS = {
    "linux": (0x3C62B0, 0x467530, 0x46BD00, 0x8870B0, 0x9252F0, 0x925320, 0x925410),
    "windows": (
        0x1800D9BF0,
        0x18004D490,
        0x180050320,
        0x180624D00,
        0x18135F430,
        0x18135F470,
        0x18135F6B0,
    ),
    "android": (0x3B7F58, 0x3DCA1C, 0x4A14D4, 0x7AC7C8, 0x836C70, 0x836CA0, 0x836D74),
    "mac_x86": (0x192610, 0x13FB60, 0x70960, 0x4E7C60, 0x5B1B60, 0x5B1B90, 0x5B1C00),
    "mac_arm": (0x969B0, 0x11E8A0, 0x24624, 0x432A1C, 0x4E2A2C, 0x4E2A5C, 0x4E2ABC),
}

SLOPES = (0, 1, 16)
BARRIERS = (2, 4, 7, 12)
MULTI = (6, 8, 10, 13, 17)
LEVELS = sorted(SLOPES + BARRIERS + MULTI)
MAX = 2**64 - 1
SOURCE = b"src/graphwar_level_manager.rs"
ERRORS = (
    "panic_already_borrowed",
    "panic_already_mutably_borrowed",
    "unwrap_failed",
    "expect_failed",
    "panic_bounds_check",
)


def q(*xs):
    return struct.pack(f"<{len(xs)}Q", *xs)


def originals(*, all_layouts=False):
    rows = {
        int(r["level"]): r
        for r in read(ROOT / "campaign_callbacks.tsv")
        if r["role"] == "layout" and r["level"] != "default"
    }
    tables = {
        int(r["level"]): r
        for r in read(ROOT / "level_shims.tsv")
        if r["role"] == "layout" and r["level"] != "default"
    }
    for tag, sites in ORIGINALS.items():
        if tag == "linux":
            m = LinuxOracle()
            check(
                m.rq(0x9BAC98) == 0x3C2530 and m.rq(0x9BBFD0) == sites[3], "Linux GOT"
            )
        elif tag == "android":
            m = AndroidOracle()
        elif tag == "windows":
            m = WindowsMachine()
            m.blocks = m.memory_imports()
        else:
            m = MachMachine(
                images()["arm64" if tag == "mac_arm" else "x86_64"], lse=True
            )
            m.mutexes = {}
            m.blocks = mac_imports(m, mutexes=m.mutexes)
        targets = {}
        for k in range(21) if all_layouts else LEVELS:
            table = tables[k]
            pc = int(table["windows_body"] if tag == "windows" else rows[k][tag], 16)
            check(m.rq(int(table[tag + "_vt"], 16) + 32) == pc, (tag, k, "FnMut slot"))
            targets[k] = pc
        yield tag, m, targets, sites
        del m
        gc.collect()


def open_player(path):
    with path.open("rb") as src:
        header = src.read(20)
    if header[:2] == b"MZ":

        class DLL(WindowsMachine):
            @staticmethod
            def specimen():
                return load_dll(path, expect_sha=False)

        m = DLL()
        m.blocks = m.memory_imports()
        data = m.pe.data
        tag = "windows"
    elif header[18:20] == b"\xb7\x00":

        class Mobile(A64):
            def invoke(self, pc, arg):
                return self.call(pc, [arg], max_steps=1_000_000)

        m = Mobile(path)
        data = m.data
        tag = "android"
    else:
        m = Machine(path)
        return "linux", m, m.symbols
    raw = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
    syms = [
        (int(w[0], 16), w[2])
        for t in raw.splitlines()
        if len(w := t.split(maxsplit=2)) == 3 and w[1] in ("t", "T")
    ]
    check(path.read_bytes() == data, "changed image")
    return tag, m, syms


def player(path, grouped=False, *, all_layouts=False):
    tag, m, symbols = open_player(path)

    def one(suffix):
        group = {a for a, n in symbols if n.endswith(suffix)}
        check(len(group) == 1, (suffix, sorted(group)))
        return group.pop()

    legacy = any(
        n.endswith("::GraphwarPlanePosManager::get_position") for _, n in symbols
    )
    if legacy:
        check(tag == "linux" and rustc_196(path), "unsupported legacy compiler")

    def method(s):
        return one(s.replace(">::", "::") if legacy else s)

    pos = method("::GraphwarPlanePosManager>::get_position")
    # Grouped builds share three layout helpers and a smaller set of
    # failure sites. Never let a new image opt into that reduced check.
    attempts = {}
    for name in ("slope", "barrier", "connected"):
        suffix = ("::TargetAttempt::" if legacy else "::TargetAttempt>::") + name
        entries = {pc for pc, n in symbols if n.endswith(suffix)}
        check(
            len(entries) == int(grouped),
            (tag, "layout role", grouped, suffix, sorted(entries)),
        )
        if grouped:
            attempts[name] = entries.pop()
    targets = {}
    paths = method("::GraphwarPathCalculator>::calculate_paths")
    check(not (all_layouts and grouped), "full entry check requires per-level closures")
    levels = (0, *BARRIERS, *MULTI) if grouped else LEVELS
    if all_layouts:
        levels = range(21)
    for k in levels:
        suffix = f"::GraphwarLevelManager>::setup_level_{k}::{{closure#1}}"
        if legacy:
            # Both FnMut implementations can have the same demangled name.
            callee = paths if k in BOTS else pos
            if grouped:
                name = (
                    "slope"
                    if k in SLOPES
                    else "barrier"
                    if k in BARRIERS
                    else "connected"
                )
                callee = attempts[name]
            suffix = suffix.replace(">::", "::").replace("{closure#1}", "{{closure}}")
            choices = {addr for addr, n in symbols if n.endswith(suffix)}
            if k == 3:
                # The other closure generates terrain. This one just returns true.
                [pc] = [a for a in choices if not list(calls(m, a))]
            else:
                [pc] = [
                    a for a in choices if callee in {dst for _, _, dst in calls(m, a)}
                ]
        else:
            pc = one(suffix)
        targets[k] = pc
    if not grouped:
        check(
            len(set(targets.values())) == len(levels), (tag, "layout aliases", targets)
        )

    if legacy:
        picks = {
            a for a, n in symbols if n.endswith("::GraphwarModuleContainer::get_module")
        }
        lookup = set()
        for owner in (
            [attempts["barrier"]] if grouped else [targets[k] for k in BARRIERS]
        ):
            [target] = [t for _, _, t in calls(m, owner) if t in picks]
            lookup.add(target)
        [oget] = lookup
    else:
        [oget] = {
            a
            for a, n in symbols
            if "::GraphwarModuleContainer>::get_module::<" in n
            and n.endswith("::GraphwarObstacleManager>")
        }
    err = [
        one(x)
        for x in (
            "core::cell::panic_already_borrowed",
            "core::cell::panic_already_mutably_borrowed",
            "core::option::unwrap_failed",
            "core::option::expect_failed",
            "core::panicking::panic_bounds_check",
        )
    ]
    return tag, m, targets, (pos, paths, oget, 0, *err)


class Stop(Exception):
    """Captured a source location without running the panic handler."""


class Layout:
    def __init__(self, tag, m, targets, sites):
        self.m, self.tag, self.targets = m, tag, targets
        self.arm = tag in ("android", "mac_arm")
        self.refs = [m.alloc(160) for _ in range(5)]
        self.targets_rc, self.soldiers, self.positions, self.modules, self.field = (
            self.refs
        )
        grid = self.grid = m.alloc(600000)
        m.wr(grid, b"\xff" * 600000)
        arc = m.alloc(64)
        # Arc counters, mutex and poison flag, then Vec<u8>. Darwin's mutex
        # has a lazily allocated pthread handle.
        m.wr(arc, q(5, 3, 0))
        m.wr(arc + (32 if tag.startswith("mac") else 24), q(600000, grid, 600000))
        m.wr(self.field + 48, q(arc))
        self.env = m.alloc(96)
        m.wr(self.env + 48, q(*self.refs[:4]))
        m.wr(self.env, q(*(self.env + 48 + i * 8 for i in range(4))))

        if self.arm:
            first, second, third = (
                arm.UC_ARM64_REG_X0,
                arm.UC_ARM64_REG_X1,
                arm.UC_ARM64_REG_X2,
            )
        else:
            first, second, third = (CX, DX, R8) if tag == "windows" else (DI, SI, DX)
        self.first, self.second, self.third = first, second, third
        self.out = arm.UC_ARM64_REG_X8 if self.arm else first
        self.receiver, self.entity = (first, second) if self.arm else (second, third)

        def read_grid(u, kind, a, n, value, ud):
            check(
                n == 1 and self.hold() == (1, 1, 1, self.reader, 1),
                ("sample", n, self.hold()),
            )
            self.samples.append(a - grid)

        m.uc.hook_add(UC_HOOK_MEM_READ, read_grid, begin=grid, end=grid + 599999)
        pos, paths, obs, norm, *panic = sites
        self.hook(pos, self.position)
        self.hook(paths, self.paths)
        self.hook(obs, self.obstacles)
        if norm:
            # The real vector routine runs to completion. It may be inline in a player.
            self.hook(norm, lambda _: self.mark("unit"))
        for a, kind in zip(panic, ERRORS):
            self.hook(a, lambda u, kind=kind: self.panic(u, kind))

    def hook(self, pc, callback):
        def run(uc, *_):
            result = callback(uc)
            if result is None:
                return
            if self.arm:
                uc.reg_write(arm.UC_ARM64_REG_X0, result)
                uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
            else:
                sp = uc.reg_read(SP)
                uc.reg_write(AX, result)
                uc.reg_write(SP, sp + 8)
                uc.reg_write(IP, self.m.rq(sp))

        self.m.uc.hook_add(UC_HOOK_CODE, run, begin=pc, end=pc)

    def hold(self):
        return tuple(self.m.rq(p + 16) for p in self.refs)

    def mark(self, name):
        self.requests.append((name, self.hold(), self.m.rq(self.field) - 5))

    def panic(self, u, kind):
        m = self.m
        loc = u.reg_read(
            self.third
            if kind in ("expect_failed", "panic_bounds_check")
            else self.first
        )
        name, n, line, col = struct.unpack("<QQII", m.rd(loc, 24))
        check(n == len(SOURCE) and m.rd(name, n) == SOURCE, (kind, hex(loc), line))
        check(line and col, (kind, line, col))
        if kind == "expect_failed":
            self.message = m.rd(u.reg_read(self.first), u.reg_read(self.second))
        self.location = (line, col)
        self.mark(kind)
        raise Stop(kind)

    def position(self, u):
        check(u.reg_read(self.receiver) == self.positions + 24, "position receiver")
        i = u.reg_read(self.entity) & 0xFFFFFFFF
        self.mark(i)
        out = u.reg_read(self.out)
        if i in self.coords:
            self.m.wr(out, struct.pack("<Qddd", 1, *self.coords[i], 0.5))
        else:
            self.m.wr(out, q(0))
        return out

    def paths(self, u):
        m = self.m
        check(m.rq(u.reg_read(self.receiver)) == self.modules, "path receiver")
        self.mark("paths")
        ctrl = m.alloc(32)
        m.wr(ctrl, b"\xff" * 32)
        out = u.reg_read(self.out)
        m.wr(out, q(ctrl, 0, 0, 0, 12345, 45678))
        return out

    def obstacles(self, u):
        check(u.reg_read(self.first) == self.modules + 24, "module receiver")
        self.mark("obstacles")
        if self.mode == "missing":
            return 0
        self.m.wr(self.field, q(self.m.rq(self.field) + 1))
        return self.field

    def roster(self, table, stride, ids):
        # Keys in occupied buckets in iteration order. The callback only reads keys.
        ctrl = self.m.alloc(256) + 128
        self.m.wr(ctrl, (bytes(range(len(ids))) + b"\xff" * (16 - len(ids))) * 2)
        for i, num in enumerate(ids, 1):
            self.m.wr(ctrl - i * stride, struct.pack("<I", num))
        self.m.wr(table + 48, q(ctrl, 15, 14 - len(ids), len(ids), 123, 456))

    def run(self, k, mode, x=-11.0):
        m = self.m
        self.samples, self.requests = [], []
        self.location = None
        self.message = None
        self.reader = int(mode == "reader")
        self.mode = mode
        for rc in self.refs:
            m.wr(rc, q(5, 3, 0))
        targets = [19, 20] if k in MULTI else [19]
        self.roster(
            self.targets_rc, 4, [] if mode in ("no-target", "both") else targets
        )
        self.roster(self.soldiers, 8, [] if mode in ("no-soldier", "both") else [7])
        self.coords = {7: (x, 0.0), 19: (x + 0.1, 0.0), 20: (9.0, 1.0)}
        for name, i in [("no-origin", 7), ("no-goal", 19), ("no-last", 20)]:
            if mode == name:
                del self.coords[i]
        if mode == "busy":
            m.wr(self.field + 16, q(MAX))
        if self.reader:
            m.wr(self.modules + 16, q(1))
        m.wr(self.grid + 300281, b"\0" if mode == "hit" else b"\xff")
        try:
            result = m.invoke(self.targets[k], self.env)
        except Stop as stop:
            value = stop.args[0]
        else:
            value = (result[0] if self.tag == "windows" else result) & 255
            check(value in (0, 1), (k, mode, value))
            check(
                self.hold() == (0, 0, 0, self.reader, 0) and m.rq(self.field) == 5,
                (k, mode, self.hold()),
            )
        return value, tuple(self.requests), tuple(self.samples)


def cases(levels):
    for level in sorted(levels):
        modes = ["both", "no-soldier", "no-target", "no-origin", "no-goal", "full"]
        if level in BARRIERS:
            modes.extend(("hit", "reader", "missing", "busy"))
        elif level in MULTI:
            modes.append("no-last")
            for x in (-10.0, math.nextafter(-10.0, -11.0), 0.0, math.nan):
                yield level, "no-target", x
        for mode in modes:
            yield level, mode, -11.0


def check_original(case, value, sequence, samples):
    level, mode, x = case
    trace = [e[0] for e in sequence]
    hint = (level, mode, x, value, trace, samples)
    check(all(e[1][:3] == (1, 1, 1) for e in sequence), hint)
    error = "unwrap_failed"
    if level in MULTI:
        if mode in ("no-soldier", "both"):
            want = (error, [error])
        elif mode == "no-origin":
            want = (error, [7, error])
        elif mode == "no-target":
            want = (int(x < -10.0), [7, "paths"])
        elif level in (6, 17):
            want = {
                "no-goal": (error, [7, "paths", 19, error]),
                "no-last": (error, [7, "paths", 19, 20, error]),
                "full": (1, [7, "paths", 19, 20]),
            }[mode]
        else:
            want = (0, [7, "paths"])
        check(not samples and (value, trace) == want, hint)
    elif mode in ("both", "no-soldier", "no-target", "no-origin", "no-goal"):
        ids = {"no-origin": [19, 7], "no-goal": [19]}.get(mode, [])
        check(not samples and value == error and trace == [*ids, error], hint)
    elif level in SLOPES:
        check(value == 0 and trace == [19, 7] and not samples, hint)
    else:
        check(trace[:3] == [19, 7, "unit"], hint)
        if mode in ("reader", "missing", "busy"):
            check(not samples, hint)
        if mode == "reader":
            check(
                trace[3:] == ["panic_already_borrowed"] and sequence[-1][1][3] == 1,
                hint,
            )
        else:
            check(trace[3] == "obstacles" and sequence[3][1][3] == MAX, hint)
            if mode == "missing":
                check(value == "unwrap_failed" and sequence[-1][1][3] == MAX, hint)
            elif mode == "busy":
                check(
                    value == "panic_already_mutably_borrowed"
                    and sequence[-1][1][3:] == (0, MAX),
                    hint,
                )
            else:
                check(trace[4:] == ([] if level == 12 else ["paths"]), hint)
                if level != 12:
                    check(sequence[-1][2] == 1, hint)
                want = level == 12 and mode == "hit"
                check(
                    value == int(want)
                    and samples == ((300281,) if want else (300281, 300282)),
                    hint,
                )


def run(vm, baseline=None, grouped=False):
    rows = {}
    points = {}
    for case in cases(LEVELS if not grouped else vm.targets):
        level, mode, x = case
        key = (level, mode, x.hex())
        value, sequence, samples = vm.run(*case)
        if baseline is None:
            check_original(case, value, sequence, samples)
        else:
            want = baseline[key]
            same = (want[0], tuple(e for e in want[1] if e[0] != "unit"), want[2])
            check(
                (value, sequence, samples) == same,
                (key, (value, sequence, samples), same),
            )
        rows[key] = value, sequence, samples
        if vm.location:
            points[key] = vm.location
    check(
        (len(rows), len(points)) == ((101, 56) if grouped else (113, 66)),
        vm.tag,
    )
    print(vm.tag, len(rows), "layouts,", len(points), "panic locations")
    return rows, points


def borrow_conflicts(vm):
    """Stop at the first failed RefCell read. Do not unwind artificial handles."""
    m = vm.m
    check(set(vm.targets) == {*LEVELS, *BOTS, 3} == set(range(21)), vm.targets)
    check(len(set(vm.targets.values())) == 21, ("aliased layouts", vm.targets))
    points = {}
    controls = 0
    for level in range(21):
        # Target callbacks capture the three tables in order. Bot callbacks
        # only borrow soldiers here. Level 3 ignores even a busy environment.
        bot = level in BOTS
        slots = (vm.soldiers, vm.modules, 90, 93) if bot else vm.refs[:4]
        m.wr(vm.env + 48, q(*slots))
        for busy in (MAX, (1 << 63) - 1):
            for mask in (2,) if bot else range(1, 8):
                key = (level, mask, busy)
                before = [busy if mask & (1 << i) else 0 for i in range(len(vm.refs))]
                for ptr, value in zip(vm.refs, before, strict=True):
                    m.wr(ptr, q(5, 3, value))
                vm.requests = []
                vm.location = None
                try:
                    result = m.invoke(vm.targets[level], vm.env)
                except Stop as stop:
                    check(level != 3 and vm.location is not None, (key, stop))
                    first = before.index(busy)
                    if not bot:
                        before[:first] = [1] * first
                    failure = "panic_already_mutably_borrowed"
                    check(stop.args == (failure,), (key, stop))
                    check(
                        vm.requests == [(failure, tuple(before), 0)], (key, vm.requests)
                    )
                    points[key] = vm.location
                else:
                    value = (result[0] if vm.tag == "windows" else result) & 255
                    check(level == 3 and value == 1 and not vm.requests, (key, value))
                    check(vm.hold() == tuple(before), (key, vm.hold()))
                    controls += 1
    check((len(points), controls) == (184, 14), (vm.tag, len(points), controls))
    print(vm.tag, len(points), "borrow failures,", controls, "constant controls")
    return points


def relative_locations(points, borrows):
    # Several scenarios hit the same panic. Count distinct source coordinates
    # separately from the number of times execution stopped there.
    reads = set(borrows.values())
    later = set(points.values())
    counts = len(reads), len(later), len(reads | later)
    check(counts == (44, 52, 96), ("layout coverage", counts))
    # First RefCell read per callback. Use the same origin for all failures,
    # including the roster and obstacle checks after the borrows succeed.
    anchors = {k: borrows[k, 2 if k in BOTS else 1, MAX][0] for k in (*LEVELS, *BOTS)}
    return {
        key: (line - anchors[key[0]], col)
        for group in (points, borrows)
        for key, (line, col) in group.items()
    }


def previous(vm):
    for k in vm.targets:

        def old(mode, kind, message=None):
            value, requests, _ = vm.run(k, mode)
            check(value == kind and vm.message == message, (k, mode, value, vm.message))
            return requests

        old("no-soldier", "expect_failed", b"campaign soldier")
        old("no-origin", "expect_failed", b"placed entity")
        if k in MULTI:
            seq = old("no-target", "panic_bounds_check")
            check([e[0] for e in seq] == [7, "paths", "panic_bounds_check"], seq)
        else:
            old("both", "expect_failed", b"campaign target")
        if k in BARRIERS:
            seq = old("missing", "expect_failed", b"campaign obstacles")
            check(
                [e[0] for e in seq] == ["obstacles", "expect_failed"]
                and seq[0][1][3] == 1,
                seq,
            )
            seq = old("reader", 0)
            check(seq[0][0] == "obstacles" and seq[0][1][3] == 2, seq)
    print(vm.tag, "matched earlier failure branches for", len(vm.targets), "entries")


def empty_targets():
    """Keep the real Linux manager references, including the dispatched shooter's ID."""
    count = 0
    for k in MULTI:
        m = Predicate(k, callbacks()[k][-1])
        [shooter] = m.soldiers
        t = m.targets[0]
        ptr = m.alloc(24)
        m.wr(ptr, m.keys + bytes(8))
        m.hashes[0] = m.invoke(0x47DEC0, ptr, ptr + 16)
        m.wr(m.managers[9] + 24, m.rd(0x953228, 32))
        check(m.roster() == ([shooter], []), k)
        for x in (-11.0, -10.0, math.nextafter(-10.0, -11.0), 0.0, math.nan):
            for graph in (
                {},
                {shooter: []},
                {t: [shooter]},
                {shooter: [shooter], 0: []},
                {0: [shooter]},
            ):
                row = m.run("zero targets", {shooter: (x, 0.0)}, graph)
                check(
                    (row["accept"], row["calls"], row["positions"], row["lookups"])
                    == (x < -10.0, 1, [shooter], [shooter] if graph else []),
                    (k, row),
                )
                count += 1
        del m
        gc.collect()
    check(count == 125, count)
    print("Linux dispatch", count, "empty target cases")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    for kind, role in (
        ("player", "per-level closures, including all 21 entry checks"),
        ("grouped", "shared helpers with empty-target handling, e.g. 96ca8be5"),
        ("previous", "shared helpers before the empty-target fix, e.g. 341e8ee4"),
    ):
        parser.add_argument(
            "--" + kind, type=Path, action="append", default=[], help=role
        )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    baseline = None
    for image in originals(all_layouts=True):
        vm = Layout(*image)
        rows, points = run(vm)
        borrows = borrow_conflicts(vm)
        if baseline is None:
            baseline = rows, points, borrows
            want = relative_locations(points, borrows)
            for k in LEVELS:
                print(
                    "level",
                    k,
                    [(mode, loc) for (i, mode, x), loc in points.items() if k == i],
                )
        check((rows, points, borrows) == baseline, (image[0], "reference disagreement"))
        del vm, image
    empty_targets()
    seen = set()
    for path in args.previous + args.grouped + args.player:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        check(digest not in seen, ("repeated library", path))
        seen.add(digest)
        print("checking", path.name, digest)
        grouped = path in args.previous or path in args.grouped
        vm = Layout(*player(path, grouped, all_layouts=not grouped))
        if path in args.previous:
            previous(vm)
        else:
            _, points = run(vm, baseline[0], grouped)
            if not grouped:
                actual = relative_locations(points, borrow_conflicts(vm))
                check(
                    actual == want,
                    (vm.tag, "layout failure locations", actual.items() ^ want.items()),
                )
        del vm
        gc.collect()
    print(
        f"PASS originals={len(ORIGINALS)} players={len(args.player)} previous={len(args.previous)} grouped={len(args.grouped)}"
    )


if __name__ == "__main__":
    main()
