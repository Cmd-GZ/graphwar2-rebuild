#!/usr/bin/env python3
"""Compare the board-cell read sites for the rasterizer, manager and shot solver.

Short slices stop on the checked boundary, before entering any error helper.
Normal runs verify which cells the same routines read from a full board.
All images execute in local, private guest memory.
"""

import argparse
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as arm, x86_const as x86

from evolutionator_oracle import AndroidEvolutionator, Evolutionator
from linux_oracle import _require as check
from macos_symbols import images
from module_container_oracle import A64
from obstacle_raster_pair import SIZE, End
from obstacle_raster_platforms import Raster
from player_machine import player_elf_machines
from shot_count_transfer import ArmSolver
from shot_player_oracle import Solver
from shot_state_oracle import Mac, board
from windows_shot_counts import Solver as Win

BASE = "graphwar_obstacle_manager"
SOURCE = "src/" + BASE + ".rs"
SHOT = "src/graphwar_shot_calculator.rs"


def machines():
    yield "Linux", Evolutionator(), 0x3F11E0, 0x3F15B0, 0x9254BF
    yield "Android", AndroidEvolutionator(), 0x4251E0, 0x425474, 0x836E14
    w = Win()
    yield (
        "Windows",
        w,
        w.method((BASE, "GraphwarObstacleData"), "draw_circle", 0x103320),
        w.method((BASE, "GraphwarObstacleManager"), "is_obstacle", 0x1038D0),
        w.pe.image_base + 0x135F7BE,
    )
    for tag, image in images().items():
        yield (
            "macOS-" + tag,
            Mac(image),
            image.one(f"<graphwarrust::{BASE}::GraphwarObstacleData>::draw_circle"),
            image.one(f"<graphwarrust::{BASE}::GraphwarObstacleManager>::is_obstacle"),
            {"x86_64": 0x5B1CC0, "arm64": 0x4E2B58}[image.arch],
        )


def player(path, arch):
    m = {62: Solver, 183: ArmSolver}[arch](path)
    return (
        m,
        m.one(f"<gw2_rebuild::{BASE}::GraphwarObstacleData>::draw_circle"),
        m.one(f"<gw2_rebuild::{BASE}::GraphwarObstacleManager>::is_obstacle"),
        m.one("core::panicking::panic_bounds_check"),
    )


class Field(Raster):
    def __init__(self, m, draw, query, panic):
        self.m, self.draw, self.query = m, draw, query
        self.ptr = m.alloc(SIZE)
        self.arm = isinstance(m, A64) or (isinstance(m, Mac) and m.arm)
        if isinstance(m, (Evolutionator, Solver)):
            m.arm = False
        if self.arm:
            self.args = [arm.UC_ARM64_REG_X0 + i for i in range(3)]
        elif isinstance(m, Win):
            self.args = m.ARGS
        else:
            self.args = [x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX]
        m.uc.hook_add(UC_HOOK_CODE, self.stop, begin=panic, end=panic)
        self.stops = []
        self.header = 32 if isinstance(m, Mac) else 24

    def stop(self, uc, *_):
        m = self.m
        i, n, loc = [uc.reg_read(reg) for reg in self.args[:3]]
        p, size, line, col = unpack("<QQII", m.rd(loc, 24))
        check(0 < size < 200 and line and col, (p, size, line, col))
        path = bytes(m.rd(p, size)).decode("ascii")
        ret = (
            uc.reg_read(arm.UC_ARM64_REG_X30)
            if self.arm
            else m.rq(uc.reg_read(x86.UC_X86_REG_RSP))
        )
        self.stops.append((path, line, col, loc, ret, i, n))
        raise End((i, n))

    def manager(self, n, x, y):
        m = self.m
        mgr, arc, xy = m.alloc(128), m.alloc(128), m.alloc(16)
        m.wr(mgr + 24, pack("<Q", arc))
        m.wr(arc, pack("<3Q", 1, 1, 0))
        m.wr(arc + self.header, pack("<3Q", SIZE, self.ptr, n))
        m.wr(xy, pack("<2d", x, y))
        return m.invoke(self.query, mgr, xy) & 255

    def shot(self, count, n):
        m = self.m
        mask, *_ = board(m, (0, 0, int(not count), int(count)))
        m.wr(mask + self.header + 16, pack("<Q", n))

        def calculate():
            if isinstance(m, (Win, Solver)):
                m.invoke(m.solve, m.ret, m.obj + 24)
            else:
                m.calculate()

        ptr = m.rq(mask + self.header + 8)
        _, reads = self.traced(ptr, calculate)
        m.read_results(m.ret)
        expected = [300460, 300469, 300540, 300530] if count else [300460, 300540]
        check(reads == [("r", x) for x in expected], (count, reads))
        results = [e for e in m.events if e[0] in ("count", "obstacle")]
        if count:
            check(results == [["count", 101, 1], ["count", 102, 2]], results)
        else:
            check(
                results
                == [
                    ["obstacle", 101, 0, "c000000000000000", "0000000000000000"],
                    ["obstacle", 102, 0, "4000000000000000", "0000000000000000"],
                ],
                results,
            )

    def traced(self, ptr, op):
        reads = []

        def touch(_uc, mode, addr, width, *_):
            check(width == 1, ("cell width", width))
            reads.append(("r" if mode == UC_MEM_READ else "w", addr - ptr))

        token = self.m.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, touch, begin=ptr, end=ptr + SIZE - 1
        )
        try:
            result = op()
        finally:
            self.m.uc.hook_del(token)
        return result, reads

    def healthy(self):
        (data, err), accesses = self.traced(
            self.ptr, lambda: self.paint(bytes([255]) * SIZE, -24.5, -14.85, 0.25, 0)
        )
        check(err is None)
        expected = [("w", i) for i in range(6, 15)] + [
            ("r", 5),
            ("w", 5),
            ("r", 15),
            ("w", 15),
        ]
        check(
            [step for step in accesses if step[1] < 1000] == expected, "paint row zero"
        )
        check(data[5:16] == bytes([211]) + bytes(9) + bytes([211]), "mixed cells")
        for v in range(256):
            self.m.wr(self.ptr + 15, bytes([v]))
            hit, reads = self.traced(
                self.ptr, lambda: self.manager(SIZE, -24.25, -15.0)
            )
            check(hit == int(v != 255) and reads == [("r", 15)], (v, hit, reads))
        out, reads = self.traced(self.ptr, lambda: self.manager(SIZE, 25.0, -15.0))
        check(out == 1 and not reads, (out, reads))
        for count in (False, True):
            self.shot(count, SIZE)
        check(not self.stops)

    def run(self):
        self.healthy()
        # The solid span [5, 15] of row 0 stops at 10. Shift the center
        # down three rows, and its [6, 14] fill reaches the right blend.
        for y, length in ((-15.0, 10), (-14.85, 15)):
            _, err = self.paint(bytes([255]) * length, -24.5, y, 0.25, 0)
            check(err == ((length, length),), err)
        for fn, args, length in (
            (self.manager, (15, -24.25, -15.0), 15),
            (self.shot, (False, 300460), 300460),
            (self.shot, (True, 300460), 300460),
        ):
            try:
                fn(*args)
            except End as e:
                check(e.args == ((length, length),), e.args)
            else:
                raise AssertionError("expected the checked end of a short grid")


def historical():
    """The older Windows COFF exposes a separately named data-layer query."""
    from windows_pe_check import load_dll
    from windows_machine import WindowsMachine
    from linux_history_names import WIN24, SHA

    class History(WindowsMachine):
        @staticmethod
        def specimen():
            image = load_dll(WIN24, expect_sha=False)
            check(image.sha256 == SHA[WIN24], "Windows 2.0.50")
            return image

    m = History()
    query = m.method((BASE, "GraphwarObstacleData"), "is_obstacle", 0x1A23F0)
    panic = 0x181423460
    check(any("panic_bounds_check" in n for n in m.text[panic]))
    header, cells, xy = m.alloc(24), m.alloc(SIZE), m.alloc(16)
    m.wr(header, pack("<3Q", SIZE, cells, SIZE))
    reads = []

    def read(_uc, _mode, a, width, *_):
        reads.append((a - cells, width))

    m.uc.hook_add(UC_HOOK_MEM_READ, read, begin=cells, end=cells + SIZE - 1)
    m.wr(xy, pack("<2d", -24.25, -15.0))
    for byte in range(256):
        m.wr(cells + 15, bytes([byte]))
        check((m.invoke(query, header, xy)[0] & 255) == int(byte != 255))
    check(reads == [(15, 1)] * 256)
    m.wr(xy, pack("<2d", 25.0, -15.0))
    check(m.invoke(query, header, xy)[0] & 255 == 1 and len(reads) == 256)
    m.wr(xy, pack("<2d", -24.25, -15.0))
    m.wq(header + 16, 15)

    def stop(uc, *_):
        i, n, ptr = [uc.reg_read(r) for r in m.ARGS[:3]]
        p, width, line, col = unpack("<QQII", m.rd(ptr, 24))
        check((i, n, ptr) == (15, 15, 0x1815A3940))
        check(width == len(SOURCE) and m.rd(p, width) == SOURCE.encode())
        check((line, col) == (89, 28))
        raise End

    m.uc.hook_add(UC_HOOK_CODE, stop, begin=panic, end=panic)
    try:
        m.invoke(query, header, xy)
    except End:
        check(len(reads) == 256)
        print(
            "Windows 2.0.50 data::is_obstacle",
            hex(query),
            "256 cells, outside, short 89:28",
        )
        return
    raise AssertionError("missing data query boundary")


def verify(rows, role):
    check(role in ("previous", "original", "player"), role)
    expected = [10, 15, 15, 300460, 300460]
    check([row[5:] for row in rows] == [(n, n) for n in expected], rows)
    source = [r[:3] for r in rows]
    write, blend, query, clip, count = source
    check(
        write[0] == blend[0] == query[0] == SOURCE
        and write not in source[1:]
        and clip == count,
        source,
    )
    if role == "previous":
        check(
            len(set(source[1:])) == 3 and clip[0] == SHOT,
            ("expected split locations", source),
        )
    else:
        check(len(set(source[1:])) == 1, ("expected shared location", source))
    if role == "original":
        check((write[1:], blend[1:]) == ((100, 32), (89, 28)))
        table = [row[3] for row in rows]
        check(table[1] == table[2] != table[3] == table[4], table)

def controls(rows):
    """Hold the checked index fixed and change a single source or object field."""
    for site, column, value in (
        (0, 1, 89),  # distinct store
        (1, 2, 29),  # blend column
        (2, 3, rows[3][3]),  # same text, wrong record
        (3, 0, SHOT),  # copied expression in the solver
        (4, 5, 300461),  # wrong first point
        (4, 6, 300461),  # wrong length
    ):
        changed = list(rows)
        fields = list(rows[site])
        check(fields[column] != value)
        fields[column] = value
        changed[site] = tuple(fields)
        try:
            verify(changed, "original")
        except AssertionError:
            continue
        raise AssertionError(("unexpected match", site, column))


def run(tag, parts, role, negative=False):
    grid = Field(*parts)
    grid.run()
    rows = grid.stops
    verify(rows, role)
    if negative:
        controls(rows)
    print(tag, role, "write/blend/query/clip/count")
    for file, line, col, ptr, ret, i, n in rows:
        print(f"  {file}:{line}:{col} loc={ptr:#x} ret={ret:#x} cell={i} n={n}")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--history", action="store_true")
    p.add_argument("--negative", action="store_true", help="mutate six fields per original")
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--previous", type=Path, action="append", default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if args.history:
        historical()
    seen = set()
    for name, *parts in machines():
        check(name not in seen, name)
        run(name, parts, "original", args.negative)
        seen.add(name)
    check(seen == {"Linux", "Android", "Windows", "macOS-x86_64", "macOS-arm64"}, seen)
    for path, arch in player_elf_machines(args.previous, args.player).items():
        run(
            path.parent.name,
            player(path, arch),
            "previous" if path in args.previous else "player",
        )


if __name__ == "__main__":
    main()
