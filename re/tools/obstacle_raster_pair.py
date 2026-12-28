#!/usr/bin/env python3
"""Compare Linux obstacle masks, plus the write order on synthetic short rows.

Call the actual rasterizers on private buffers in separate machines. Stop
before either bounds helper runs. A short slice probes the public method,
not the 1000-by-600 map installed by normal gameplay.
"""

import argparse
import math
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE

from linux_oracle import REF_DIR
from player_machine import CX, DI, DX, SI, XMM0, Machine, player_elf_machines

ORIG = REF_DIR / "game/libgraphwarrust.so"
SIZE = 600_000
WHITE = bytes([255]) * SIZE
BLACK = bytes(SIZE)
PATTERN = (bytes(range(256)) * ((SIZE + 255) // 256))[:SIZE]


class End(Exception):
    """The CPU reached a checked index or slice boundary."""


class Grid(Machine):
    def __init__(self, path):
        super().__init__(ORIG if path is None else path, reference=path is None)
        if path is None:
            self.draw = 0x3F11E0
            index = self.rq(0x9BAC40)
            assert index == 0x9254BF
        else:
            [self.draw] = [
                p
                for p, n in self.symbols
                if n.endswith(
                    (
                        "::GraphwarObstacleData>::draw_circle",
                        "::GraphwarObstacleData::draw_circle",
                    )
                )
            ]
            index = self.one("core::panicking::panic_bounds_check")
            span = self.one("core::slice::index::slice_index_fail")
            self.uc.hook_add(UC_HOOK_CODE, self.stop, "span", begin=span, end=span)
        self.uc.hook_add(UC_HOOK_CODE, self.stop, "index", begin=index, end=index)
        self.ptr = self.alloc(SIZE)

    def stop(self, u, pc, size, kind):
        a, b, c, d = (u.reg_read(r) for r in (DI, SI, DX, CX))
        loc = c if kind == "index" else d
        p, n, line, column = unpack("<QQII", self.rd(loc, 24))
        assert 0 < n < 256 and line and column
        assert self.rd(p, n) == b"src/graphwar_obstacle_manager.rs"
        raise End(kind, (a, b) if kind == "index" else (a, b, c), (line, column))

    def paint(self, before, x, y, r, fill):
        length = len(before)
        self.wr(self.ptr, before)
        for i, v in enumerate((x, y, r)):
            self.uc.reg_write(XMM0 + i, unpack("<Q", pack("<d", v))[0])
        stop = None
        try:
            self.invoke(self.draw, self.ptr, length, fill)
        except End as e:
            stop = e.args
        return self.rd(self.ptr, length), stop


def full(ref, test):
    # Include integral radii and both sides of pixel transitions.
    rows = (
        (Path(__file__).resolve().parents[1] / "fixtures/obstacle_raster_inputs.tsv")
        .read_text()
        .splitlines()
    )
    assert rows[0] == "x\ty\tradius" and len(rows) == 17
    circles = [tuple(map(float, row.split("\t"))) for row in rows[1:]]
    threshold = {}
    for point in circles:
        x, y, radius = point
        for before, fill in ((WHITE, 0), (BLACK, 255), (PATTERN, 55)):
            image, stop = ref.paint(before, *point, fill)
            assert stop is None
            assert test.paint(before, *point, fill) == (image, None), (point, fill)
            if abs(x) == 30 and before is WHITE:
                col = 0 if x < 0 else 999
                assert image.count(0) == 11 and all(
                    image[row * 1000 + col] == 0 for row in range(295, 306)
                )
            if abs(y) == 20 or radius == -0.05:
                assert image == before
            if x == 1.25 and before is WHITE:
                threshold[radius] = image
    assert (
        threshold[math.nextafter(0.25, 0.0)]
        != threshold[0.25]
        == threshold[math.nextafter(0.25, 1.0)]
    )
    image = WHITE
    for fill, expected in ((0, 98), (255, 194)):
        before = image
        image, stop = ref.paint(before, 0.0, 0.0, 0.25, fill)
        assert stop is None and image[302505] == expected
        assert test.paint(before, 0.0, 0.0, 0.25, fill) == (image, None)
    return len(circles) * 3 + 2


def short(ref, test, previous, *, original=False):
    # The top visible row spans columns 5..=15. At y=-14.85 the
    # solid part shrinks to 6..=14, with a blended pixel on each side.
    rows = ((-15.0, 5, 15, (5, 6, 10, 15, 16)), (-14.85, 6, 14, (6, 7, 10, 14, 15)))
    count = changed = 0
    for y, left, right, lengths in rows:
        for n in lengths:
            for fill in (0, 255):
                before = bytes([255 - fill]) * n
                args = (before, -24.5, y, 0.25, fill)
                image, stop = ref.paint(*args)
                solid = n <= right
                assert stop == ("index", (n, n), (100, 32) if solid else (89, 28)), (
                    args,
                    stop,
                )
                expected = bytearray(before)
                expected[left:n] = bytes([fill]) * (n - left)
                if not solid and left == 6:
                    expected[5] = 211 if fill == 0 else 43
                assert image == expected, (args, image, expected)
                actual, mark = test.paint(*args)
                if original:
                    assert mark == stop, (args, mark, stop)
                if previous and solid:
                    assert mark[:2] == ("span", (left, right, n)) and actual == before
                else:
                    assert mark[:2] == stop[:2] and actual == image, (
                        args,
                        mark,
                        actual,
                    )
                count += 1
                changed += image != actual
    assert changed == (12 if previous else 0)
    return count, changed


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="require the older whole-row check",
    )
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    images = player_elf_machines(args.player, args.previous)
    if set(images.values()) != {62}:
        ap.error("expected at least one Linux x86-64 image")
    ref = Grid(None)
    for path in images:
        test = Grid(path)
        rows = full(ref, test)
        n, diff = short(ref, test, path in args.previous)
        role = "whole row" if path in args.previous else "pixel"
        print(
            f"matched {rows} full masks, {n} short slices checked ({role}), {diff} buffers differ from reference, draw={test.draw:#x}"
        )
        del test


if __name__ == "__main__":
    main()
