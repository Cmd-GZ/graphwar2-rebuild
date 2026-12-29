#!/usr/bin/env python3
"""Compare campaign layouts in five original images and supplied players.

Anchor the controlled scenes to the Linux setup and the frozen rows. Feed
the same rosters, positions, obstacles and synthetic path maps to each real
callback. Run the real position lookup, rasterizer, collision test, hash
and destructors. No game or OS startup. No files are written.
"""

import argparse
import gc
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from typing import NamedTuple

import campaign_layout_abi as abi
import campaign_layout_lifetime as life
import campaign_setup_order as setup
from android_grid import ORIGINAL
from campaign_layout_edges import BARRIERS, MULTI, Layout, originals, player, q
from campaign_open_oracle import LAYOUTS, OPENINGS, SEED, Predicate, callbacks, digest
from campaign_setup_order import BOTS
from level_shims import ROOT, read
from linux_oracle import SHA256, LinuxOracle, emu, jsonl
from linux_oracle import _require as check
from obstacle_raster_pair import WHITE
from player_machine import AX, CX, DI, DX, R8, SI, SP, Machine
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm
from windows_pe_check import ORIGINAL_SHA256

CALLBACKS = {
    (int(r["level"]), r["role"]): r
    for r in read(ROOT / "campaign_callbacks.tsv")
    if r["level"].isdigit()
}
KEYS = q(12345, 45678)


class Trace(NamedTuple):
    summary: dict
    points: tuple
    cells: tuple
    hits: tuple
    bitmap: bytes | None
    order: str


class Scene(NamedTuple):
    key: tuple
    roster: list
    owners: tuple
    targets: list
    inputs: dict
    expected: Trace


class Capture(NamedTuple):
    address: int
    alignment: int
    slots: tuple


def handoff(m, refs, u, level):
    """Read both FnMut objects while the actual setup frame still owns their referents."""
    check(m.rq(m.server + 88) == refs[0], (level, "module container"))
    owners = {
        unpack("<I", m.rd(bucket + 4, 4))[0]
        for bucket in LinuxOracle.buckets(m, refs[5] + 48, 8)
    }
    check(
        90 in owners and len(owners) == 1 + (level in BOTS), (level, "owners", owners)
    )
    managers = {
        refs[i]: name for i, name in ((5, "soldiers"), (6, "positions"), (9, "targets"))
    }

    def identify(ptr):
        if ptr == m.server + 88:
            return "modules"
        owner = unpack("<I", m.rd(ptr, 4))[0]
        if owner in owners:
            return "human" if owner == 90 else "bot"
        ref = m.rq(ptr)
        check(ref in managers, (level, "unexpected capture", hex(ptr)))
        return managers[ref]

    def capture(arg, table):
        data, vt = u.reg_read(arg), u.reg_read(table)
        size = m.rq(vt + 8)
        check(size in (0, 8, 24, 32), (level, "closure size", size))
        slots = tuple(identify(m.rq(data + i)) for i in range(0, size, 8))
        return Capture(m.rq(vt + 32), m.rq(vt + 16), slots)

    return capture(SI, DX), capture(CX, R8), m.rq(u.reg_read(SP))


def check_captures(observed, targets, original):
    groups, entries, counts = {}, {}, Counter()
    for level, (terrain, layout, ret) in observed.items():
        for role, captured in (("terrain", terrain), ("layout", layout)):
            key = level, role
            reference = CALLBACKS[key]
            slots = reference["captures"]
            want = () if slots == "-" else tuple(slots.split(","))
            check(captured.slots == want, (key, "slots", captured.slots, want))
            check(captured.alignment == (8 if want else 1), (key, "alignment"))
            if original:
                check(ret == int(reference["linux_call"], 16) + 5, (key, "caller"))
                check(captured.address == int(reference["linux"], 16), (key, "body"))
            elif role == "layout":
                check(captured.address == targets[level], (key, "body"))
            group = role, int(reference["symbol_level"])
            check(
                groups.setdefault(group, captured.address) == captured.address,
                (key, "split"),
            )
            check(entries.setdefault(captured.address, group) == group, (key, "alias"))
            counts[role] += len(want)
    check(set(observed) == set(range(21)), "missing level")
    check(len(groups) == len(entries) == 31, "closure bodies")
    check(counts == {"terrain": 21, "layout": 77}, counts)


def check_handoffs(path=None, targets=None, negative=False):
    observed = {}
    for level, (ids, line) in setup.rows().items():
        pair = []

        def record(m, refs, u):
            pair.append(handoff(m, refs, u, level))

        result = setup.probe(path, level, "present", ids, None, on_generate=record)
        setup.validate(level, "present", ids, line, None, result)
        [observed[level]] = pair
        gc.collect()
    check_captures(observed, targets, path is None)
    print("generator: 21 pairs, 98 capture slots, 10 terrain and 21 layout entries")
    if negative:
        terrain, layout, ret = observed[5]
        for label, first, second in (
            (
                "slots",
                terrain,
                layout._replace(slots=(*layout.slots[:2], "bot", "human")),
            ),
            ("alignment", terrain._replace(alignment=1), layout),
            ("body", terrain, layout._replace(address=terrain.address)),
        ):
            try:
                check_captures(
                    observed | {5: (first, second, ret)}, targets, path is None
                )
            except AssertionError as exc:
                check(exc.args[0][1] == label, exc)
                print("rejected capture", label)
            else:
                raise AssertionError(("bad capture accepted", label))


def observe(ref):
    # The fixture records positions and path keys separately. Preserve their
    # interleaving as well as each ordered sample, before any digest.
    order, cells, hits = [], [], []
    arc = ref.rq(ref.managers[12] + 24)
    check(ref.rq(arc + 40) == len(WHITE), "reference grid")
    grid = ref.rq(arc + 32)

    ref.mask = None

    def enter(*_):
        if ref.mask is not None:
            ref.wr(grid, ref.mask)
        order.clear()
        cells.clear()
        hits.clear()

    def key(u, _):
        if u.reg_read(DI) == ref.path_hasher:
            order.append("K")

    def cell(_u, _kind, a, n, _value, _ud):
        cells.append((a - grid, n))

    ref.trace(ref.accept, enter)
    ref.trace(0x3C62B0, lambda *_: order.append("P"))
    ref.trace(0x467530, lambda *_: order.append("C"))
    ref.trace(0x47DEC0, key)
    ref.trace(0x3F15B0, lambda *_: order.append("S"))
    check(ref.rd(0x3F16CE, 1) == b"\xc3", "reference is_obstacle return")
    ref.trace(0x3F16CE, lambda u, _: hits.append((len(cells), u.reg_read(AX) & 255)))
    ref.uc.hook_add(UC_HOOK_MEM_READ, cell, begin=grid, end=grid + len(WHITE) - 1)
    return order, cells, hits, grid


def extra_cases(ref, k):
    """Keep the fixture's circle sequence and path table for individual placement tries."""
    for opening in map(json.loads, OPENINGS.read_text().splitlines()):
        if opening.get("level") != k:
            continue
        check(opening["roster"] == [ref.soldiers, ref.targets], (k, "opening roster"))
        for rr, group in enumerate(opening["rounds"]):
            circles = []
            if k in BARRIERS:
                circles = group[0]["obstacles"]
                ref.invoke(0x3F19A0, ref.managers[12])
                for x, y, r in circles:
                    p = ref.alloc(16)
                    ref.wr(p, pack("<dd", x, y))
                    ref.invoke(0x3F17A0, ref.managers[12], p, xmm=[r])
                ref.mask = ref.rd(
                    ref.rq(ref.rq(ref.managers[12] + 24) + 32), len(WHITE)
                )
            for i, saved in enumerate(group):
                key = ("opening", opening["skip"], rr, i)
                coords = {n: (x, y) for n, x, y, _ in saved["positions"]}
                paths = {int(n): row for n, row in saved.get("paths", {}).items()}
                ids = set(ref.soldiers + ref.targets)
                check(set(coords) == ids and set(paths) <= ids, (k, key, "keys"))
                check(
                    all(
                        set(r) <= ids and len(r) == len(set(r)) for r in paths.values()
                    ),
                    (k, key, "elements"),
                )
                result = ref.run("opening", coords, paths)
                for field in ("accept", "samples"):
                    check(result[field] == saved[field], (k, key, field))
                check(result["calls"] == int("paths" in saved), (k, key, "calls"))
                yield key, result | {"circles": circles}
            ref.mask = None
    if k not in {*MULTI, *BOTS, 2, 4, 7}:
        return
    ids = ref.humans + ref.bots + ref.targets
    desired = ref.targets + ref.bots
    coords = {
        n: (-16.0, 0.0) if n in ref.humans else (16.0 + j, 0.0)
        for j, n in enumerate(ids)
    }
    circle = (0.0, 0.0, 1.0) if k in BARRIERS else None
    for length in (15, 16, 17):
        fillers = list(range(1000, 1000 + length))
        rest = fillers[len(desired) :]
        for where, seq in (
            ("head", desired + rest),
            ("tail", rest + desired),
            ("miss", fillers),
        ):
            result = ref.run(where, coords, {n: seq for n in ids}, circle)
            check(result["accept"] == (where != "miss"), (k, length, where))
            yield (length, where), result


def groups(ref, k, seed):
    yield from enumerate(ref.cases())
    if seed == SEED:
        yield from extra_cases(ref, k)


def family(row):
    key = row.key[2]
    return "controlled" if isinstance(key, int) else key[0]


def levels():
    """Recreate the original order, including the full interleaving of the two teams."""
    rows, cases = [], []
    for k, (_, _, _, accept) in callbacks().items():
        for seed in (SEED, 1) if k in MULTI else (SEED,):
            ref = Predicate(k, accept, seed)
            roster = [
                (ref.u32(p), ref.u32(p + 4))
                for p in ref.buckets(ref.managers[5] + 24, 8)
            ]
            targets = ref.targets
            check([n for n, _ in roster] == ref.soldiers, k)
            check([n for n, owner in roster if owner == 90] == ref.humans, k)
            if k in BOTS:
                owners = tuple(ref.u32(ref.rq(ref.arg + i)) for i in (16, 24))
                check(owners[0] == 90 and {o for _, o in roster} == set(owners), k)
            else:
                owners = ()
            order, cells, hits, grid = observe(ref)
            group = []
            for index, case in groups(ref, k, seed):
                if isinstance(index, int):
                    group.append(case)
                bitmap = ref.rd(grid, len(WHITE)) if k in BARRIERS else None
                check(all(n == 1 for _, n in cells), "non-byte grid read")
                summary = {
                    field: case[field]
                    for field in ("accept", "positions", "calls", "lookups", "samples")
                }
                check(
                    len(hits) == len(ref.points) == order.count("S"),
                    ("obstacle returns", k),
                )
                check(all(status in (0, 1) for _, status in hits), ("obstacle bool", k))
                prior = 0
                for after, hit in hits:
                    check(after - prior in (0, 1), ("reads per sample", k))
                    check(after > prior or hit, ("clear without a grid read", k))
                    prior = after
                check(prior == len(cells), ("extra grid reads", k))
                expected = Trace(
                    summary,
                    tuple(ref.points),
                    tuple(a for a, _ in cells),
                    tuple(hits),
                    bitmap,
                    "".join(order),
                )
                inputs = {
                    field: case[field]
                    for field in ("coords", "paths", "circle", "circles")
                    if field in case
                }
                cases.append(
                    Scene((k, seed, index), roster, owners, targets, inputs, expected)
                )
            rows.append(
                dict(
                    level=k,
                    humans=ref.humans,
                    bots=ref.bots,
                    targets=targets,
                    cases=group,
                )
            )
            del ref
            gc.collect()
    jsonl(LAYOUTS, rows, False)
    check(
        len(rows) == 26
        and len({r.key for r in cases}) == len(cases)
        and Counter(map(family, cases))
        == {"controlled": 592, "opening": 105, 15: 48, 16: 48, 17: 48},
        "matrix shape",
    )
    return cases


class Matrix(Layout):
    def __init__(self, image, path, entities):
        tag, m, targets, sites = image
        if tag == "linux" and path is None:
            # Match the player's allocation checks for the stripped original too.
            m = Machine(Path(emu.SO), reference=True)
            image = tag, m, targets, sites
        methods = abi.resolve(image, path)
        super().__init__(*image)
        self.darwin = tag.startswith("mac")
        self.result = arm.UC_ARM64_REG_X0 if self.arm else AX
        self.draw = methods.draw
        self.hook(methods.obstacle, self.sample)
        self.hook(methods.position_return, self.got)
        for ret in methods.exits:
            self.hook(
                ret,
                lambda u: self.hits.append(
                    (len(self.samples), u.reg_read(self.result) & 255)
                ),
            )
        self.raster = m.alloc(len(WHITE))
        self.arc = m.alloc(80)
        m.wr(self.positions + 40, q(self.arc))
        m.wr(self.arc, q(5, 3, 0, 0))
        self.positions_map = self.arc + (32 if self.darwin else 24)
        self.position_table = m.alloc(64 * 32 + 80)
        self.bot_env = m.alloc(64)
        self.blank = m.alloc(32)
        m.wr(self.blank, b"\xff" * 32)
        self.reader, self.mode = 0, "normal"

        # The Linux dispatcher may already have changed the PC on entry.
        if tag == "linux":
            discard = m.hooks[methods.dealloc]

            def release(u):
                self.release(u)
                return discard(u)

            m.hooks[methods.dealloc] = release
        else:
            self.hook(methods.dealloc, self.release)
        if tag == "android":
            self.track_android()
        self.hook(methods.hash, self.key)
        if tag == "linux" and path:
            for level in BOTS:
                pc = abi.linux_inline_query(m, targets[level], methods.hash)
                if pc is not None:
                    print("inline path queries", level, hex(pc))
                    self.hook(
                        pc,
                        lambda u, k=level: self.record_key(abi.inline_key(self, u, k)),
                    )
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.weak, begin=self.modules + 8, end=self.modules + 15
        )
        self.param = m.alloc(24)
        self.hashes = {}
        # Bound the read hook to the fixture arena. In particular, avoid the
        # adjacent Darwin stack. Reject any row that would evade the hook.
        self.read_start = m.alloc(8)
        self.read_end = self.read_start + 0x280000
        m.uc.hook_add(
            UC_HOOK_MEM_READ, self.read, begin=self.read_start, end=self.read_end - 1
        )
        self.data = {}
        for n in sorted(entities):
            m.wr(self.param, KEYS + q(n))
            self.hashes[n] = abi.invoke(self, methods.hash, self.param, self.param + 16)

    def track_android(self):
        m = self.m
        m.blocks = {}
        original = m._do_import

        def dispatch(name):
            check(name in ("malloc", "free", "realloc"), ("unexpected import", name))
            if name != "malloc":
                old = m.uc.reg_read(self.first)
                check(m.blocks.pop(old) == m.sizes[old], ("release", old))
            p = original(name)
            if name != "free":
                check(p and p not in m.blocks, ("allocation", p))
                m.blocks[p] = m.sizes[p]
            return p

        m._do_import = dispatch

    def own(self, size, align, name):
        m = self.m
        if self.tag == "linux":
            p = m.new(size, align)
        else:
            p = m.alloc(size)
            check(p not in m.blocks, "overlap")
            m.blocks[p] = (size, align) if self.tag == "windows" else size
        check(p % align == 0 and p not in self.owned, "allocation")
        check(
            self.read_start <= p and p + size <= self.read_end, ("outside trace", name)
        )
        self.owned[p] = (name, size, align)
        return p

    def weak(self, u, kind, a, n, v, ud):
        check(a == self.modules + 8 and n == 8 and v in (3, 4), ("weak", a, n, v))
        self.writes.append((v, len(self.order), len(self.drops)))

    def read(self, u, kind, a, n, value, ud):
        if a in self.data:
            key, i, count = self.data[a]
            check(
                n in (4, 8, 16, 32) and i + n // 4 <= count,
                ("row span", key, i, n, count),
            )
            check(
                self.lookups and self.lookups[-1] == key,
                ("wrong row", key, self.lookups),
            )
            self.reads.append((len(self.lookups) - 1, key, i, n // 4))

    def release(self, u):
        m = self.m
        p, size, align = (u.reg_read(r) for r in (self.first, self.second, self.third))
        if p in self.owned:
            name, n, a = self.owned.pop(p)
            check((size, align) == (n, a), (name, size, align, n, a))
            if name != "table":
                check(
                    m.rd(p, size) == pack(f"<{size // 4}I", *self.graph[name]),
                    ("row data", name),
                )
        elif self.level in MULTI:
            name = "targets"
            raw = pack(f"<{len(self.ids)}I", *self.ids)
            check(
                size == 16
                and align == 4
                and len(raw) <= size
                and m.rd(p, len(raw)) == raw,
                ("target ids", size, align),
            )
        else:
            check(
                self.level in BOTS and align == 4 and size % 4 == 0,
                ("unexpected buffer", self.level, size, align),
            )
            [name] = [
                role
                for role, data in self.buffers.items()
                if len(data) <= size and m.rd(p, len(data)) == data
            ]
        self.check_borrows()
        self.drops.append((name, len(self.order), m.rq(self.modules + 8)))

    def got(self, u):
        check(self.pending is not None, "unmatched position")
        raw = self.m.rd(self.pending, 32)
        check(raw == q(1) + self.coords[self.pos[-1]], ("position bytes", self.pos[-1]))
        self.pending = None

    def table(self, out, records, owned):
        # Each key is a u32 before an aligned 24-byte payload. Paths own both
        # the rows and the table. The position manager outlives the callback.
        m = self.m
        if not records:
            m.wr(out, q(self.blank, 0, 0, 0) + KEYS)
            return
        check(len(records) <= 56, "table capacity")
        width = 8 if self.arm else 16
        p = (
            self.own(64 * 32 + 64 + width, width, "table")
            if owned
            else self.position_table
        )
        ctrl, tags = p + 64 * 32, bytearray(b"\xff" * 64)
        for key, data in records.items():
            h = self.hashes[key]
            i = h & 63
            while tags[i] != 255:
                i = (i + 1) & 63
            tags[i] = h >> 57
            check(len(data) == 24, key)
            m.wr(ctrl - 32 * (i + 1), q(key) + data)
        m.wr(ctrl, bytes(tags + tags[:width]))
        m.wr(out, q(ctrl, 63, 56 - len(records), len(records)) + KEYS)

    def check_borrows(self):
        expected = (0, 1, 0, 0, 0) if self.level in BOTS else (1, 1, 1, 0, 0)
        actual = self.hold()
        check(actual == expected, ("layout borrow", self.level, actual, expected))

    def position(self, u):
        self.check_borrows()
        check(u.reg_read(self.receiver) == self.positions + 24, "position receiver")
        check(self.pending is None, "overlapping positions")
        self.pending = u.reg_read(self.out)
        self.order.append("P")
        self.pos.append(u.reg_read(self.entity) & 0xFFFFFFFF)
        # Continue into GraphwarPlanePosManager::get_position.

    def key(self, u):
        p = u.reg_read(self.first)
        key = unpack("<I", self.m.rd(u.reg_read(self.second), 4))[0]
        if p == self.param:
            check(u.reg_read(self.second) == p + 16, "hash arguments")
            return
        if p == self.positions_map + 32:
            self.position_keys.append(key)
        else:
            check(p == self.hasher, ("unexpected table", p, self.hasher))
            self.record_key(key)

    def record_key(self, key):
        self.check_borrows()
        self.order.append("K")
        self.lookups.append(key)

    def sample(self, u):
        check(u.reg_read(self.first) == self.field + 24, "obstacle receiver")
        check(self.hold() == (1, 1, 1, 0, 1), ("is_obstacle borrow", self.level))
        self.order.append("S")
        self.points.append(self.m.rd(u.reg_read(self.second), 16))

    def paths(self, u):
        m = self.m
        check(m.rq(u.reg_read(self.receiver)) == self.modules, "path receiver")
        self.check_borrows()
        check(m.rq(self.modules + 8) == 4, "solver receiver Weak")
        self.order.append("C")
        self.count += 1
        out = u.reg_read(self.out)
        self.hasher = out + 32
        records = {}
        for key, ids in self.graph.items():
            n = len(ids)
            p = self.own(4 * n, 4, key) if n else 4
            for j in range(n):
                self.data[p + 4 * j] = (key, j, n)
            if n:
                m.wr(p, pack(f"<{n}I", *ids))
            records[key] = q(n, p, n)
        self.table(out, records, True)
        return out

    def setup(self, roster, owners, targets):
        # Match occupied-bucket order. These two tables are only iterated.
        m = self.m
        for rc in self.refs:
            m.wr(rc, q(5, 3, 0))
        self.roster(self.targets_rc, 4, targets)
        self.roster(self.soldiers, 8, [n for n, _ in roster])
        ctrl = m.rq(self.soldiers + 48)
        for i, (_, o) in enumerate(roster, 1):
            m.wr(ctrl - 8 * i + 4, pack("<I", o))
        if not owners:
            return self.env
        p = self.bot_env
        m.wr(
            p,
            q(
                *(p + 32 + i * 8 for i in range(4)),
                self.soldiers,
                self.modules,
                *owners,
            ),
        )
        return p

    def measure(self, row):
        key, roster, owners, targets, case, _ = row
        m, k = self.m, key[0]
        self.level, self.ids = k, targets
        self.requests, self.samples, self.hits = [], [], []
        self.points, self.order = [], []
        self.count, self.pos, self.position_keys, self.lookups = 0, [], [], []
        self.hasher, self.graph = None, case["paths"]
        self.coords = {
            n: pack("<ddd", x, y, 0.5) for n, (x, y) in case["coords"].items()
        }
        self.owned, self.pending, self.data = {}, None, {}
        self.writes, self.reads, self.drops = [], [], []
        check(len(owners) == (2 if k in BOTS else 0), ("owner count", key))
        self.buffers = {
            role: b"".join(pack("<I", n) for n, o in roster if o == owner)
            for role, owner in zip(("human", "bot"), owners)
        }
        check(all(self.buffers.values()), "empty owner")
        arg = self.setup(roster, owners, targets)
        self.table(self.positions_map, self.coords, False)
        circles = case.get("circles") or (
            [case["circle"]] if case.get("circle") else []
        )
        if circles:
            check(k in BARRIERS, ("unexpected circle", key))
            m.wr(self.raster, WHITE)
            for circle in circles:
                abi.paint(self, circle, len(WHITE))
            m.wr(self.grid, m.rd(self.raster, len(WHITE)))
        value = abi.invoke(self, self.targets[k], arg) & 255
        check(value in (0, 1), ("predicate", key, value))
        check(
            self.pending is None and not self.owned,
            ("unfinished", key, self.pending, self.owned),
        )
        locks = getattr(m, "mutexes", {})
        check(
            set(m.blocks) == set(locks) and not any(locks.values()),
            ("live blocks", key, m.blocks),
        )
        for ptr in (self.arc, m.rq(self.field + 48)):
            check(m.rq(ptr + 16) in ({0} | set(locks)), ("lock", ptr))
        check(all(m.rd(rc, 24) == q(5, 3, 0) for rc in self.refs), ("borrow", key))
        check(
            self.pos == self.position_keys,
            ("real position keys", key, self.pos, self.position_keys),
        )
        check(
            [v for v, _, _ in self.writes] == [4, 3] * self.count,
            ("Weak", key, self.writes),
        )
        mask = None
        if k in BARRIERS:
            mask = m.rd(self.grid, len(WHITE))
            m.wr(self.grid, WHITE)
        summary = dict(
            accept=bool(value),
            positions=self.pos,
            calls=self.count,
            lookups=self.lookups,
            samples=digest(self.points),
        )
        return Trace(
            summary,
            tuple(self.points),
            tuple(self.samples),
            tuple(self.hits),
            mask,
            "".join(self.order),
        )


def compare(row, result):
    want = row.expected
    for field in want.summary:
        check(
            result.summary[field] == want.summary[field],
            (row.key, field, result.summary[field], want.summary[field]),
        )
    for field in ("points", "cells", "hits", "bitmap", "order"):
        check(getattr(result, field) == getattr(want, field), (row.key, field))


def negatives(vm, rows):
    """Re-run altered inputs, then perturb observations one field at a time."""

    def reject(row, result, field):
        try:
            compare(row, result)
        except AssertionError as exc:
            check(
                exc.args[0][:2] == (row.key, field), ("unrelated failure", field, exc)
            )
            print("rejected", row.key, field)
            return
        raise AssertionError(("accepted wrong observation", row.key, field))

    scenes = {r.key: r for r in rows}
    line = scenes[2, SEED, 1]
    reject(
        line, vm.measure(line._replace(inputs=line.inputs | {"circle": None})), "accept"
    )
    wave = scenes[6, SEED, 0]
    reject(wave, vm.measure(wave._replace(targets=wave.targets[::-1])), "positions")
    duel = scenes[5, SEED, 0]
    reject(duel, vm.measure(duel._replace(roster=duel.roster[::-1])), "lookups")
    seen = vm.measure(line)
    compare(line, seen)
    for field in ("points", "cells", "order"):
        reject(line, seen._replace(**{field: getattr(seen, field)[::-1]}), field)
    first, status = seen.hits[0]
    reject(line, seen._replace(hits=((first, 1 - status), *seen.hits[1:])), "hits")
    reject(
        line,
        seen._replace(bitmap=bytes([seen.bitmap[0] ^ 1]) + seen.bitmap[1:]),
        "bitmap",
    )
    for field in ("calls", "samples"):
        reject(
            line,
            seen._replace(
                summary=seen.summary
                | {field: 0 if field == "calls" else [len(seen.points), 0]}
            ),
            field,
        )


def run(image, path, rows, reference, negative, previous=False):
    entities = {n for row in rows for n, _ in row.roster}
    entities.update(n for row in rows for n in row.targets)
    vm = Matrix(image, path, entities)
    if path and vm.tag == "linux":
        check_handoffs(path, vm.targets, negative)
    counts = {}
    early = Counter()
    first = not reference
    for row in rows:
        result = vm.measure(row)
        compare(row, result)
        sample, points, cells, hits, grid, order = result
        observed = life.Lifetime(tuple(vm.drops), tuple(vm.writes), tuple(vm.reads))
        if first:
            check(vm.tag == "linux" and not path, "expected Linux reference first")
            life.baseline(row, observed)
            reference[row.key] = observed
        baseline = reference[row.key]
        life.verify(row, baseline, observed, previous)
        name = family(row)
        if name == "controlled" and life.consumes(row):
            early[row.key[0]] += 1
        counts.setdefault(name, Counter()).update(
            cases=1,
            accept=int(sample["accept"]),
            positions=len(sample["positions"]),
            paths=sample["calls"],
            lookups=len(sample["lookups"]),
            points=len(points),
            cells=len(cells),
            blocked=sum(s for _, s in hits),
            no_read=len(points) - len(cells),
            grid_bytes=len(grid or b""),
            events=len(order),
            frees=len(vm.drops),
            weak_writes=len(vm.writes),
            reads=sum(n for *_, n in vm.reads),
            weak_delta=int(observed.weak != baseline.weak),
            order_delta=int(
                [d[0] for d in observed.releases] != [d[0] for d in baseline.releases]
            ),
            lane_delta=int(
                life.normalized(observed.reads) != life.normalized(baseline.reads)
            ),
        )
    for name, bucket in counts.items():
        print(name, dict(bucket))
    check(early == {6: 38, 17: 38}, early)
    if previous:
        check(
            counts["controlled"]["order_delta"] == 76
            and counts["controlled"]["weak_delta"] == 526,
            "missing lifetime control",
        )
        check(
            [counts[k]["lane_delta"] for k in ("controlled", "opening", 15, 16, 17)]
            == [0, 0, 0, 29, 24],
            "missing read control",
        )
    if negative:
        negatives(vm, rows)
        if first:
            scene = next(r for r in rows if r.key == (6, SEED, 0))
            life.negative(scene, reference[scene.key])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument(
        "--player",
        action="append",
        type=Path,
        default=[],
        help="rebuilt Linux/Android ELF or Windows DLL",
    )
    parser.add_argument(
        "--previous",
        action="append",
        type=Path,
        default=[],
        help="02e2853b control with a temporary Weak and packed row reads",
    )
    parser.add_argument("--originals-only", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    if (args.originals_only and (args.player or args.previous)) or (
        not args.originals_only and not args.player
    ):
        parser.error("supply --player or use --originals-only without player images")
    known = {SHA256, ORIGINAL, ORIGINAL_SHA256}
    for path in (*args.player, *args.previous):
        with path.open("rb") as src:
            header = src.read(20)
        check(
            header[:2] == b"MZ"
            or (
                header[:7] == b"\x7fELF\x02\x01\x01"
                and header[16:20] in (b"\x03\0\x3e\0", b"\x03\0\xb7\0")
            ),
            ("expected x64/ARM64 ELF or Windows DLL", path),
        )
        digest = sha256(path.read_bytes()).hexdigest()
        check(digest not in known, ("duplicate or original library", path))
        known.add(digest)
    check_handoffs(negative=args.negative)
    rows = levels()
    reference = {}
    seen = set()
    for image in originals(all_layouts=True):
        check(image[0] not in seen, ("duplicate reference", image[0]))
        run(image, None, rows, reference, args.negative)
        seen.add(image[0])
        del image
        gc.collect()
    check(seen == {"linux", "windows", "android", "mac_x86", "mac_arm"}, seen)
    for old, paths in ((False, args.player), (True, args.previous)):
        for path in paths:
            print("previous" if old else "current", path)
            run(
                player(path, all_layouts=True),
                path,
                rows,
                reference,
                args.negative,
                old,
            )
            gc.collect()
    print(
        f"PASS originals={len(seen)} players={len(args.player)} historical_controls={len(args.previous)}"
    )


if __name__ == "__main__":
    main()
