#!/usr/bin/env python3
"""Check bounded draw_circle inputs on five originals and optional player binaries.

Each row guard is observed even when both roots and all writes are skipped.
The trace expands packed roots and Unicorn memory callbacks into lanes/bytes.
"""

import argparse
from collections import Counter
import gc
from itertools import zip_longest
import math
from pathlib import Path
from struct import pack, unpack

import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as arm, x86_const as x86

from level_retry_order import player_images
from linux_oracle import ROOT, _require as check
from obstacle_manager_oracle import Oracle
from obstacle_raster_pair import Grid, PATTERN, SIZE, WHITE
from obstacle_raster_platforms import Raster, originals, player
from windows_pe_check import ORIGINAL_SHA256

# draw_circle entry, row comparison, signed row register, inner and outer roots.
ORIGINAL = {
    "Linux": (0x3F11E0, 0x3F12F0, "esi", 0x3F1316, 0x3F138C),
    "Android": (0x4251E0, 0x42529C, "w8", 0x4252B0, 0x425340),
    "Windows": (0x180103320, 0x180103486, "esi", 0x1801034A9, 0x18010350A),
    "macOS x86_64": (0x17F8B0, 0x17F9D3, "edx", 0x17F9F7, 0x17FA58),
    "macOS arm64": (0x864DC, 0x86598, "w8", 0x865AC, 0x86634),
}
ARM = ("Android", "macOS arm64")


def cases():
    header, *rows = (
        (ROOT / "fixtures/obstacle_raster_inputs.tsv").read_text().splitlines()
    )
    check(header == "x\ty\tradius" and len(rows) == 16)
    points = [tuple(map(float, line.split("\t"))) for line in rows] + [
        (0, -15.25, 0.25),
        (0, -15.30, 0.25),
        (0, 15.20, 0.25),
        (0, 15.25, 0.25),
        (-25.25, 0, 0.25),
        (25.20, 0, 0.25),
        (0, 15, 0.0),
        (0, -15, 0.0),
    ]
    for x, y, r in points:
        check(abs(x) <= 30 and abs(y) <= 20 and -0.05 <= r <= 1.25)
    return points


def sites(name, image, original):
    m, pc = getattr(image, "m", image), image.draw
    md = (
        cs.Cs(cs.CS_ARCH_ARM64, 0)
        if name in ARM
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    # Stop at the blend distance. The player may pack both extent roots.
    roots = []
    operands = {}
    code = []
    for addr, _, op, args in md.disasm_lite(m.rd(pc, 0x580), pc):
        code.append((addr, op, args))
        if op in ("sqrtsd", "fsqrt", "sqrtpd"):
            operands[addr] = args.split(", ")[-1]
            roots.extend([addr] * (2 if op == "sqrtpd" else 1))
            if len(roots) >= 3:
                break
    inner, outer, _ = roots
    [(row, reg)] = [
        (addr, args.split(",")[0])
        for i, (addr, op, args) in enumerate(code[:-1])
        if op == "cmp"
        and (args.split(", ")[-1].lstrip("#"), code[i + 1][1])
        in (
            ("0x258", "jae"),
            ("0x258", "jb"),
            ("0x257", "ja"),
            ("0x258", "b.hs"),
            ("0x258", "b.lo"),
            ("0x257", "b.hi"),
        )
    ]
    check(row < inner <= outer)
    if original:
        check((pc, row, reg, inner, outer) == ORIGINAL[name], ("anchors", name))

    def register(key):
        if name in ARM:
            return getattr(arm, "UC_ARM64_REG_" + key.upper())
        return getattr(x86, "UC_X86_REG_" + key.upper())

    return (
        row,
        register(reg),
        inner,
        outer,
        {p: register(operands[p]) for p in {inner, outer}},
    )


def observe(image, anchors, events, widths):
    row, reg, inner, outer, operands = anchors
    uc = getattr(image, "m", image).uc

    def guard(u, pc, size, _):
        r = u.reg_read(reg) & 0xFFFFFFFF
        events.append(("row", r if r < 2**31 else r - 2**32))

    def roots(u, pc, size, _):
        data = u.reg_read(operands[pc]).to_bytes(16, "little")
        if pc == inner:
            events.append(("inner", data[:8]))
            data = data[8:]
        if pc == outer:
            events.append(("outer", data[:8]))

    def memory(u, kind, addr, size, value, _):
        offset = addr - image.ptr
        check(0 <= offset <= SIZE - size and 1 <= size <= 8, (offset, size))
        op = "R" if kind == UC_MEM_READ else "W"
        widths[(op, size)] += 1
        if op == "R":
            value = int.from_bytes(u.mem_read(addr, size), "little")
        for i in range(size):
            events.append((op, offset + i, (value >> (i * 8)) & 255))

    uc.hook_add(UC_HOOK_CODE, guard, begin=row, end=row)
    for pc in {inner, outer}:
        uc.hook_add(UC_HOOK_CODE, roots, begin=pc, end=pc)
    uc.hook_add(
        UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
        memory,
        begin=image.ptr,
        end=image.ptr + SIZE - 1,
    )


def expected(point, late, clipped):
    x, y, radius = point
    px, py = int(x * 1000 / 50 + 500), int(y * 1000 / 50 + 300)
    r = int(radius * 1000 / 50)
    events = []
    mask = bytearray(PATTERN)
    for row in range(py - r, py + r + 1):
        if not clipped or 0 <= row < 600:
            events.append(("row", row))
        if not 0 <= row < 600:
            continue
        dy2 = (row - py) ** 2
        events.append(("inner", pack("<d", r * r - dy2)))
        outer = ("outer", pack("<d", (r + 1) ** 2 - dy2))
        if not late:
            events.append(outer)
        half = math.isqrt(r * r - dy2)
        left, right = (min(999, max(0, px + d)) for d in (-half, half))
        for col in range(left, right + 1):
            i = row * 1000 + col
            events.append(("W", i, 55))
            mask[i] = 55
        if late:
            events.append(outer)
        # Enumerate by distance rather than imitating both directed ring ranges.
        for dx in range(-r - 1, r + 2):
            sq = dx * dx + dy2
            if r * r < sq <= (r + 1) ** 2 and 0 <= px + dx < 1000:
                i = row * 1000 + px + dx
                events.append(("R", i, mask[i]))
                t = math.sqrt(sq) - r
                mask[i] = int((1 - t) * 55 + t * mask[i])
                events.append(("W", i, mask[i]))
    return events, mask


def compare(events, result, wanted, mask, context):
    if events != wanted:
        i = next(i for i, (a, b) in enumerate(zip_longest(events, wanted)) if a != b)
        raise AssertionError((*context, i, events[i : i + 4], wanted[i : i + 4]))
    check(result == mask, (*context, "mask"))


def controls(events, result, wanted, mask):
    # Mutate observations, including a write that leaves the final byte unchanged.
    def reject(label, actual, output=result):
        try:
            compare(actual, output, wanted, mask, (label,))
        except AssertionError as error:
            check(error.args[0][0] == label, error)
            print("rejected", label)
            return
        raise AssertionError(("accepted", label))

    def index(kind):
        return next(i for i, e in enumerate(events) if e[0] == kind)

    reject("skipped-row root", events[:1] + [("inner", bytes(8))] + events[1:])
    i = next(
        i
        for i, e in enumerate(events[:-1])
        if e[0] == "R" and e[1:] == events[i + 1][1:]
    )
    reject("missing unchanged write", events[: i + 1] + events[i + 2 :])
    i = index("outer")
    reject("outer operand", events[:i] + [("outer", bytes(8))] + events[i + 1 :])
    i = index("W")
    reject("write order", events[:i] + events[i : i + 2][::-1] + events[i + 2 :])
    i = index("R")
    _, offset, value = events[i]
    reject("blend input", events[:i] + [("R", offset, value ^ 1)] + events[i + 1 :])
    bad = bytearray(result)
    bad[-1] ^= 1
    reject("untouched pixel", events, bad)


def verify(name, image, role, negative=False):
    anchors = sites(name, image, role == "original")
    events, widths, totals = [], Counter(), Counter()
    observe(image, anchors, events, widths)
    for point in cases():
        events.clear()
        result, stop = image.paint(PATTERN, *point, 55)
        check(stop is None, (name, point, stop))
        wanted, mask = expected(point, name in ARM, role == "previous")
        compare(events, result, wanted, mask, (name, role, point))
        if negative and not totals:
            controls(events, result, wanted, mask)
        totals.update(e[0] for e in events)
        touched = {e[1] for e in events if e[0] == "W"}
        totals["images"] += 1
        totals["nonempty"] += bool(touched)
        totals["with_skips"] += any(
            e[0] == "row" and not 0 <= e[1] < 600 for e in events
        )
        totals["unique"] += len(touched)
        totals["changed"] += sum(PATTERN[i] != result[i] for i in touched)
    prior = role == "previous"
    check(
        totals
        == dict(
            images=24,
            nonempty=18,
            row=187 if prior else 305,
            inner=187,
            outer=187,
            with_skips=0 if prior else 12,
            R=363,
            W=2905,
            unique=2892,
            changed=2847,
        ),
        ("coverage", name, role, totals),
    )
    print(
        name,
        role,
        hex(anchors[0]),
        hex(anchors[2]),
        hex(anchors[3]),
        dict(totals),
        dict(widths),
    )


def manager():
    """Follow the two original Linux event producers with a cumulative mask."""
    m = Oracle()
    g = Grid(None)
    previous = WHITE
    visits = []

    def guard(uc, _):
        value = uc.reg_read(x86.UC_X86_REG_ESI)
        visits.append(value if value < 2**31 else value - 2**32)

    m.trace(0x3F12F0, guard)
    for op, tag, fill in [("add", 40, 0), ("destroy", 41, 255)]:
        count = 0
        for point in cases():
            visits.clear()
            event, result = m.step(op, *point)
            direct, stop = g.paint(previous, *point, fill)
            check(
                stop is None and result == direct and m.draws == [1],
                ("manager", op, point, stop),
            )
            want = [e[1] for e in expected(point, False, False)[0] if e[0] == "row"]
            check(visits == want, (point, visits, want))
            check(
                event["events"] == [[tag, *unpack("<3Q", pack("<3d", *point))]],
                ("event", op, point, event),
            )
            count += len(visits)
            previous = result
        check(count == 305, (op, count))
        print(
            op,
            len(cases()),
            "manager draws, rows",
            count,
            "all event bits and complete masks matched",
        )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="require preclipped rows and the same writes on a previous build",
    )
    p.add_argument("--originals-only", action="store_true")
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    check(__debug__, "the machine drivers require assertions")
    if args.originals_only and (args.player or args.previous):
        p.error("--originals-only cannot be combined with players")
    if not args.originals_only and not args.player:
        p.error("select --originals-only or --player")
    tags = player_images(args.player + args.previous)
    seen = {ORIGINAL_SHA256}
    manager()
    verify("Linux", Grid(None), "original", args.negative)
    got = {"Linux"}
    for name, m, draw, index in originals():
        check(name not in got, name)
        verify(name, Raster(m, draw, index), "original")
        got.add(name)
        del m
        gc.collect()
    check(got == ORIGINAL.keys(), got)
    for role, paths in (("previous", args.previous), ("player", args.player)):
        for path in paths:
            if tags[path] == "linux":
                verify("Linux", Grid(path), role)
            else:
                verify(
                    "Android" if tags[path] == "android" else "Windows",
                    player(path, seen),
                    role,
                )
            gc.collect()
    print(f"PASS originals=5 players={len(args.player)} previous={len(args.previous)}")


if __name__ == "__main__":
    main()
