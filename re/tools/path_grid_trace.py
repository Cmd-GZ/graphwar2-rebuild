"""Normalize selected calculate_paths events without replacing the guest code."""

from grid_sites import (
    GROW,
    GROW_TYPES,
    INSERTIONS,
    OCCUPANTS,
    RESULT,
    SEEN,
    grow,
    insert,
)
from linux_oracle import _require as check
from path_grid_oracle import coordinates, vec
from player_machine import CX, DI, DX, SI, SP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm

CALC = (
    "<graphwarrust::graphwar_path_calculator::GraphwarPathCalculator>::calculate_paths"
)
POS = "<graphwarrust::graphwar_plane_pos_manager::GraphwarPlanePosManager>::"
OBSTACLE = (
    "<graphwarrust::graphwar_obstacle_manager::GraphwarObstacleManager>::is_obstacle"
)
# Return addresses in calculate_paths. Skip intermediate frees inside HashMap growth.
FREES = {
    "linux": (0x46781B, 0x467A64, 0x467A9E, 0x467ABC, 0x467AF8, 0x468602),
    "x86_64": (0x13FE6D, 0x1400AD, 0x1400EA, 0x140105, 0x14013E, 0x140BF0),
    "arm64": (0x11EAD0, 0x11EC28, 0x11EC58, 0x11EC70, 0x11ECA4, 0x11F5C0),
}
DROP = ("ids", "directions", "seen", "stack", "occupants", "outer")
# RawVec<u32>::grow_one is ambiguous by name. These calls grow the result row.
ROW_GROW = {"linux": 0x4685A5, "x86_64": 0x140B93, "arm64": 0x11F570}


def terrain(holes):
    pixels = bytearray(600000)
    for x, y in holes:
        check(-50 <= x < 50 and -30 <= y < 30, (x, y))
        pixels[(305 + 10 * y) * 1000 + 505 + 10 * x] = 255
    return bytes(pixels)


def player_growth(names, destinations, element):
    """Require a reachable pair of cell specializations. A merged PC cannot label individual calls."""
    destinations = set(destinations)
    names = {
        (a, n) for a, n in names if a in destinations and n.endswith(">>::grow_one")
    }
    labels = {grow("gw2_rebuild::graphwar_path_calculator::V32"), grow(element)}
    [hits] = {pc for pc, name in names if name == grow("u32")}
    cells = {pc for pc, name in names if name in labels}
    aliases = {name for pc, name in names if pc in cells}
    check(aliases == labels and hits not in cells, ("growth aliases", aliases, element))
    check(
        {name for _, name in names} == labels | {grow("u32")},
        ("unexpected growth", names),
    )
    return cells, hits


class Events:
    """Compare logical order and bytes, omitting addresses and ABI-specific trailing control groups."""

    def __init__(self, m, pixels, *, group):
        self.m = m
        self.events = []
        self.group = group
        self.pixels = pixels
        m.uc.hook_add(UC_HOOK_MEM_READ, self.pixel, begin=pixels, end=pixels + 599999)

    def counter(self, u, op, addr, n, value, field):
        check(n == 8, field)
        self.events.append((field, value))

    def pixel(self, u, op, addr, n, *_):
        check(n == 1, n)
        self.events.append(("pixel", addr - self.pixels, self.m.rd(addr, n)))

    def growth(self, tag, p):
        check(tag in ("directions", "stack", "hits"), tag)
        cap = self.m.rq(p)
        check(cap == self.m.rq(p + 16), ("premature growth", tag, cap))
        self.events.append(
            ("grow", tag, cap, vec(self.m, p, 4 if tag == "hits" else 8))
        )

    def release(self, kind, size, align):
        if kind.endswith("-"):
            kind = "directions" if kind == "dir-" else kind[:-1]
        check(kind in DROP, ("unrecognized drop", kind))
        if kind in ("seen", "occupants"):
            check(
                align == self.group and size > self.group,
                ("table allocation", kind, align, size),
            )
            size -= self.group
        else:
            check(align == 4, ("vector alignment", kind, align))
        self.events.append(("drop", kind, size))


class Trace(Events):
    """Capture Linux and macOS using the direct entry points in each pinned image."""

    def __init__(self, m):
        self.sources = []
        self.vertical = None
        self.stack = None
        self.arm = getattr(m, "arm", False)
        arch = m.image.arch if hasattr(m, "image") else "linux"
        self.frees = dict(zip(FREES[arch], DROP, strict=True))
        if arch == "linux":
            pixels = m.rq(m.rq(m.obs + 24) + 32)
            self.args = (DI, SI, DX, CX)
            self.inserts = {a: a for a in INSERTIONS}
            self.get, self.obs, self.grow, self.drop = (
                0x3C62B0,
                0x3F15B0,
                GROW,
                0x528070,
            )
        else:
            pixels = m.grid
            self.args = m.args[:4]
            self.inserts = {
                m.image.one(insert(*pair)): k for k, pair in INSERTIONS.items()
            }
            check(len(self.inserts) == 3, "distinct map insertions")
            self.get = m.image.one(POS + "get_position")
            self.obs = m.image.one(OBSTACLE)
            [self.grow] = {m.image.one(grow(t)) for t in GROW_TYPES}
            self.drop = m.image.one("__rustc::__rust_dealloc")
        super().__init__(m, pixels, group=8 if self.arm else 16)
        self.row = ROW_GROW[arch]
        for pc in (self.get, self.obs, self.grow, self.drop, self.row, *self.inserts):
            if arch == "linux":
                m.trace(pc, self.record)
            else:
                m.uc.hook_add(UC_HOOK_CODE, self.record, begin=pc, end=pc)
        for p, tag in [(m.pos, "P"), (m.obs, "O")]:
            for addr, field in [(p - 24, tag), (p - 8, tag.lower())]:
                m.uc.hook_add(
                    UC_HOOK_MEM_WRITE, self.counter, field, begin=addr, end=addr
                )

    def record(self, u, pc, *_):
        m = self.m
        a, b, c, d = [u.reg_read(r) for r in self.args]
        role = self.inserts.get(pc)
        out = self.events.append
        if pc == self.get:
            check((a if self.arm else b) == m.pos, "manager")
            out(("lookup", (b if self.arm else c) & 0xFFFFFFFF))
        elif role == OCCUPANTS:
            out(("occupy", coordinates(b, c), d & 0xFFFFFFFF))
        elif role == SEEN:
            out(("push", coordinates(b, c)))
        elif role == RESULT:
            sid, p = (b, c) if self.arm else (c, d)
            self.sources.append(sid & 0xFFFFFFFF)
            out(("row", self.sources[-1], vec(m, p), m.rq(p)))
        elif pc == self.obs:
            check(a == m.obs, "obstacle receiver")
            out(("probe", m.rd(b, 16)))
        elif pc == self.grow or pc == self.row:
            if pc == self.row:
                tag = "hits"
            elif self.vertical is None:
                self.vertical = a
                tag = "directions"
            else:
                check(
                    a != self.vertical and self.stack in (None, a),
                    "unexpected cell vector",
                )
                self.stack = a
                tag = "stack"
            self.growth(tag, a)
        elif pc == self.drop:
            ret = u.reg_read(arm.UC_ARM64_REG_LR) if self.arm else m.rq(u.reg_read(SP))
            kind = self.frees.get(ret)
            if not kind:
                return
            if kind == "directions":
                p = self.vertical
                check(
                    p
                    and m.rq(p + 8) == a
                    and b == 32
                    and c == 4
                    and vec(m, p, 8) == [(0, 1), (0, -1)],
                    "direction buffer",
                )
                self.vertical = None
            if kind == "stack":
                p = self.stack
                check(
                    p
                    and m.rq(p + 8) == a
                    and b == 8 * m.rq(p)
                    and c == 4
                    and m.rq(p + 16) == 0,
                    "empty stack",
                )
                self.stack = None
            self.release(kind, b, c)
