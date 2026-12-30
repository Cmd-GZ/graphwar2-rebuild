#!/usr/bin/env python3
"""Check explosion vertices at the lifetime and motion cutoffs, including rejected triangles.

Deliver the same random words to the Linux game and the optimized player.
Observe the packed points and colors before Godot tries to triangulate.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from effect_area import polygon
from effect_group_lifetime import REFERENCE, uint
from effect_pending_pair import Run
from linux_oracle import SHA256, emu
from player_machine import CX, DI, DX, SI, player_elf_machines
from polygon_corners import model
from setup_pair import eq, q


class Tips(Run):
    def __init__(self, path, x, speed):
        self.prefix = (1 << 62, speed)
        self.normal = None
        super().__init__(path)
        m = self.m

        def install(name, slot, fn):
            self.hook(m.rq(slot) if self.original else m.pick(name), fn)

        self.colors = []
        self.points = []
        for typename, n, slots in (
            ("vector2::Vector2", 2, (0x9BC098, 0x9BC0A0, 0x9BB208)),
            ("color::Color", 4, (0x9BC0A8, 0x9BC0B0, 0x9BB1F8)),
        ):
            prefix = (
                typename
                + " as godot_core::builtin::collections::packed_array_element::PackedElement>::"
            )
            install(
                prefix + "ffi_default",
                slots[0],
                lambda u, n=n: self.empty(u, n),
            )
            install(prefix + "op_push_back", slots[1], lambda u, n=n: self.push(u, n))
            install(prefix + "ffi_destroy", slots[2], lambda u, n=n: self.drop(u, n))
        self.arrays = {}
        install("::ExDrawPolygon>::new", 0x9BC230, self.builder)
        install("::CanvasItem>::draw_polygon_full", 0x9BC238, self.submit)
        m.uc.ctl_flush_tb()
        m.wr(self.clock + 64, uint(0))
        self.calls, self.starts, self.steps, self.checks = [], [], [], []
        self.deliver(44, pack("<ddIIB", x, 12.0, 19, 0, 0))

    def thread(self, u):
        # Keep the random tail in phase with effect_tip_cutoff.Explosion.
        # Session.word checks the value that the guest actually reads.
        if self.normal is not None:
            self.seed = self.normal
        p = super().thread(u)
        self.normal = self.seed
        if self.draws <= 2:
            self.seed = self.prefix[self.draws - 1]
            self.m.wr(self.rng + 16, q(self.seed))
        return p

    def empty(self, u, n):
        data = self.m.alloc(n * 12)
        assert data not in self.arrays
        self.arrays[data] = n
        self.m.wr(u.reg_read(DI), pack("<QQ", data, 0))

    def push(self, u, n):
        dst, src = u.reg_read(DI), u.reg_read(SI)
        eq(self.m.u32(src), 0)
        data, count = unpack("<QQ", self.m.rd(dst, 16))
        eq(self.arrays[data], n)
        assert count < 3
        target = self.points if n == 2 else self.colors
        eq(count, len(target))
        target.append(self.m.rd(src + 4, n * 4))
        self.m.wr(data + count * n * 4, target[-1])
        self.m.wr(dst + 8, q(count + 1))
        return 1

    def drop(self, u, n):
        data, count = unpack("<QQ", self.m.rd(u.reg_read(DI), 16))
        if not data:
            # The builder supplies an empty UV array.
            eq((n, count), (2, 0))
            return
        eq((self.arrays.pop(data), count), (n, 3))

    def builder(self, u):
        # Borrow the two packed arrays and provide an empty default UV array.
        eq((len(self.points), len(self.colors)), (3, 3))
        self.m.wr(
            u.reg_read(DI),
            pack(
                "<13Q",
                1,
                u.reg_read(DX),
                0,
                1,
                u.reg_read(CX),
                0,
                0,
                0,
                0,
                0,
                0,
                0,
                u.reg_read(SI),
            ),
        )

    def submit(self, u):
        eq((len(self.points), len(self.colors)), (3, 3))
        eq(self.colors[1], self.colors[2])
        packed = []
        for reg, n, expected in ((SI, 2, self.points), (DX, 4, self.colors)):
            ptr = u.reg_read(reg)
            data, count = unpack("<QQ", self.m.rd(ptr, 16))
            eq((self.arrays[data], count), (n, 3))
            packed.append(self.m.rd(data, 12 * n))
            eq(packed[-1], b"".join(expected))
        self.prims.append(("polygon", b"".join(packed)))
        self.points.clear()
        self.colors.clear()

    def draw_frame(self, t, prune):
        self.m.wr(self.clock + 32, q(0) + uint(self.running if prune else 0))
        self.m.wr(self.clock + 64, uint(t))
        self.calls, self.starts, self.steps, self.prims, self.checks = (
            [],
            [],
            [],
            [],
            [],
        )
        if t:
            self.deliver(0, uint(t))
        events = self.run("process", "client")
        eq(events.count(("redraw", 1, 1)), 1)
        self.run("draw", "client")
        self.consumed()
        eq(self.m.u32(self.clock + 64), t)
        eq(self.draws, 160)
        eq((self.points, self.colors, self.arrays), ([], [], {}))
        eq(self.prims[0][0], "transform")
        eq(self.calls.count("prune"), int(prune))
        state = self.sample()
        return state, self.prims, self.calls, self.steps


def track(path, x, speed, prune):
    s = Tips(path, x, speed)
    trace = []
    rows = []
    tip = x
    vx = speed * 2**-64 * 7.5
    for t in range(27):
        trace.append(s.draw_frame(t, prune))
        ((_, pending, groups), prims, calls, _) = trace[-1]
        eq(pending, ())
        present = not prune or t < 25
        eq(set(groups), {19} if present else set())
        if t:
            for _ in range(10 if t < 10 else int(t == 10)):
                tip += vx * (1 / 600)
        if present:
            _, particles = groups[19]
            eq(len(particles), 80 * 41)
            eq(particles[:16], pack("<dd", tip, 12.0))
        active = present and t <= 25
        eq(
            sorted(k for k, v in prims),
            sorted(
                ["transform"] + (["polygon"] * 64 + ["circle"] * 16 if active else [])
            ),
        )
        if active:
            row = unpack("<6I", prims[1][1][:24])
            eq(row, polygon((tip, 12.0), (x, 12.0)))
            rows.append(row)
    return rows, trace


def run(path):
    for x, speed, rejected in [
        (14.0, 3 << 47, set(range(9, 25))),
        (14.0, 107 << 42, set(range(8, 25))),
        (16.0, 45 << 44, {5, 7}),
    ]:
        on, both = track(path, x, speed, True)
        gc.collect()
        off, paused = track(path, x, speed, False)
        eq(on, off[:25])
        eq((len(on), len(off)), (25, 26))
        eq(off[-1], on[-1])
        eq({t for t, row in enumerate(on) if not model(row, False)[0]}, rejected)
        print(x, speed, sorted(rejected), flush=True)
        yield both, paused
        gc.collect()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, nargs="+", required=True)
    args = ap.parse_args()
    if not __debug__ or set(player_elf_machines(args.player).values()) != {62}:
        ap.error("require assertions and Linux x86-64 players")
    emu.SO = str(REFERENCE.resolve())
    eq(sha256(REFERENCE.read_bytes()).hexdigest(), SHA256)
    expected = list(run(None))
    frames = [row for pair in expected for sequence in pair for row in sequence]
    eq(len(frames), 162)
    eq(sum(len(prims) > 1 for _, prims, _, _ in frames), 153)
    print("frames", len(frames), "with primitives", 153)
    for p in args.player:
        for reference, candidate in zip(expected, run(p), strict=True):
            for a, b in zip(reference, candidate, strict=True):
                for i, (u, v) in enumerate(zip(a, b, strict=True)):
                    assert u == v, (p, i, [x == y for x, y in zip(u, v, strict=True)])
        print("PASS", sha256(p.read_bytes()).hexdigest(), flush=True)
