"""Trace Android ARM64 on the shared grid corpus. Check live storage, stack and table bytes."""

from collections import Counter
from copy import deepcopy
from hashlib import sha256
from struct import pack, unpack
from typing import NamedTuple

from android_grid import symbols
from campaign_layout_edges import q
from crossarch_emu import A64, MAGIC
from linux_oracle import _require as check
from module_container_oracle import AndroidOracle, targets
from ordinary_layout_sites import arm_body
from path_grid_oracle import coordinates, vec
from path_grid_trace import Events, player_growth, terrain
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm

X = arm.UC_ARM64_REG_X0
LR = arm.UC_ARM64_REG_X30
PC = arm.UC_ARM64_REG_PC


class Observation(NamedTuple):
    rows: dict
    scope: list
    growth: list
    releases: list
    buckets: list
    allocations: list
    tables: list


class Android(AndroidOracle):
    def __init__(self, path, element):
        if path is None:
            super().__init__()
        else:
            A64.__init__(self, path)
        self.player = path is not None
        self.element = element
        self.live = None
        self.mask = self.alloc(600000)
        info = symbols(self)
        self.syms = [(a, n) for a, _, n in info]
        self.lengths = {a: n for a, n, _ in info}
        self.seed = self.alloc(24)
        self.calc = self.method("PathCalculator", "calculate_paths")
        self.set_position = self.method("PlanePosManager", "set_position")
        self.get = self.method("PlanePosManager", "get_position")
        self.ids = self.method("PlanePosManager", "get_all_positions")
        self.obscheck = self.method("ObstacleManager", "is_obstacle")
        self.dealloc = self.one("__rustc::__rust_dealloc")
        self.trace_log = Events(self, self.mask, group=8)
        self.digest = sha256(self.data).hexdigest()
        self.observe()
        print(
            "android",
            element,
            self.digest,
            "set_position",
            hex(self.set_position),
            "calculate_paths",
            hex(self.calc),
        )
        print(
            "BL addresses / destinations",
            *(f"{pc:#x}/{dst:#x}" for pc, dst in self.growth),
        )

    def one(self, suffix, token=""):
        [pc] = {a for a, n in self.syms if n.endswith(suffix) and token in n}
        return pc

    def method(self, part, name):
        return self.one(
            "::Graphwar" + part + (">" if self.player else "") + "::" + name
        )

    def _do_import(self, name):
        if name == "pthread_getspecific":
            key = self.uc.reg_read(X)
            check(
                key == 1 and key in self.tls and self.tls[key] in (0, self.seed),
                ("RandomState TLS", key),
            )
            self.tls[key] = self.seed
        old = 0
        if self.live is not None and name in ("free", "realloc"):
            p = self.uc.reg_read(X)
            old = self.live.pop(p)
            check(old == self.sizes[p], ("untracked block", name, p))
        r = super()._do_import(name)
        if self.live is not None and name in ("malloc", "calloc", "realloc"):
            self.live[r] = self.sizes[r]
        if self.live is not None and name in ("free", "malloc", "calloc", "realloc"):
            self.allocations.append((name, old, self.live.get(r, 0)))
        return r

    def empty(self, seed):
        ctrl = self.alloc(32)
        self.wr(ctrl, b"\xff" * 32)
        return q(ctrl, 0, 0, 0, seed, 45678)

    def setup(self, points, holes, seed):
        reg = self.module_container()
        self.weak = self.alloc(8)
        self.wq(self.weak, reg)
        self.wq(reg + 8, 2)
        self.wr(self.seed, q(seed + 5, 45678, 1))
        for tag, code in [
            ("GraphwarPlanePosManager", "pos"),
            ("GraphwarObstacleManager", "obs"),
        ]:
            [(_, size, add, _, _)] = [r for r in targets("arm64") if r[0] == tag]
            if self.player:
                add = self.one("::" + tag + ">", "::add_module::<")
            manager = self.rc(size)
            self.wq(manager, 1)
            self.add_module(reg, add, manager)
            setattr(self, code, manager)
        self.queue = self.rc(64)
        self.wr(self.queue + 24, q(32, self.alloc(32 * 72), 0, 0, 0, 8, 0, 0))
        self.positions = self.alloc(72)
        self.wr(self.positions, q(1, 1, 0) + self.empty(seed))
        self.wr(self.pos + 32, q(self.queue, self.positions))
        board = self.alloc(72)
        self.wq(self.obs + 48, board)
        pixels = terrain(holes)
        self.wr(self.mask, pixels)
        self.wr(board, q(1, 1, 0, len(pixels), self.mask, len(pixels)))
        temp = self.alloc(24)
        for k, x, y in points:
            self.wr(temp, pack("<3d", x, y, 0.5))
            self.invoke(self.set_position, self.pos + 24, k, temp)
        check(self.rq(self.queue + 48) == len(points), "queue")
        self.result = self.alloc(48)
        self.order = [
            unpack("<I", self.rd(b, 4))[0]
            for b in self.buckets(self.positions + 24, 32)
        ]

    def observe(self):
        calls = [
            (pc, int(args[1:], 16))
            for pc, _, op, args in arm_body(self, self.calc)
            if op == "bl"
        ]
        insertions = {
            a
            for a, n in self.syms
            if n.endswith("::insert") and "hashbrown::map::HashMap" in n
        }
        grows = {a for a, n in self.syms if n.endswith("::grow_one") and "RawVec" in n}
        target = Counter(dst for pc, dst in calls if dst in insertions)
        check(
            sorted(target.values())
            in ([[1, 1, 4], [1, 1, 5]] if self.player else [[1, 1, 5]]),
            ("inserts", target),
        )
        [self.seen] = [p for p, n in target.items() if n > 1]
        self.occupant, self.row = [p for p, n in target.items() if n == 1]
        if self.player:
            check(
                self.occupant == self.one("::insert", "::V32, u32,"), "occupant insert"
            )
            check(self.seen == self.one("::insert", "::V32, (),"), "seen insert")
            check(
                self.row
                == self.one("::insert", "::HashMap<u32, alloc::vec::Vec<u32>,"),
                "row insert",
            )
        else:
            check(
                (self.calc, self.occupant, self.seen, self.row, self.obscheck)
                == (0x3DCA1C, 0x466648, 0x465DEC, 0x466434, 0x425474),
                "original sites",
            )

        self.growth = [(p, dst) for p, dst in calls if dst in grows]
        check(len(self.growth) == 7, ("vector sites", self.growth))
        if self.player:
            dest = [dst for _, dst in self.growth]
            cells, hits = player_growth(self.syms, dest, self.element)
            check(
                dest[-1] == hits and set(dest[:6]) == cells,
                ("cell and row sites", self.growth),
            )
        else:
            check(
                [p for p, _ in self.growth]
                == [
                    0x3DCC88,
                    0x3DCCA8,
                    0x3DCD20,
                    0x3DCFE8,
                    0x3DD3C8,
                    0x3DD5D4,
                    0x3DD7DC,
                ],
                "Android grows",
            )
        sites = {p for p, dst in self.growth}
        self.calls = {
            p: dst
            for p, dst in calls
            if dst in {self.get, self.ids, self.obscheck, self.dealloc, *target}
            or p in sites
        }
        for p, dst in self.calls.items():
            self.uc.hook_add(UC_HOOK_CODE, self.enter, dst, begin=p, end=p)
            if p in sites or dst in (self.ids, self.obscheck):
                self.uc.hook_add(UC_HOOK_CODE, self.back, p, begin=p + 4, end=p + 4)

    def changed(self, u, access, addr, width, v, key):
        check(width == 8, (key, width))
        if key == "seed":
            check(self.rq(addr) + 1 == v, "seed increment")
            i = len(self.seeds)
            self.seeds.append(v - 1)
            self.log.append("result" if i == 0 else "occupants" if i % 2 else "seen")
        else:
            self.log.append(key + str(v))
            self.trace_log.counter(u, access, addr, width, v, key)

    def enter(self, u, pc, size, dst):
        check(self.pending is None, "missing return")
        if dst in (self.obscheck, self.ids) or (pc, dst) in self.growth:
            self.pending = pc
        a, b, c, d = [u.reg_read(X + i) for i in range(4)]
        if dst in (self.occupant, self.seen, self.row):
            # Bind every supplied seed to the receiving table, including repeats.
            idx = (
                0
                if dst == self.row
                else 2 * len(self.rows) + (1 if dst == self.occupant else 2)
            )
            check(self.rd(a + 32, 16) == q(self.seeds[idx], 45678), "table seed")
        out = self.trace_log.events.append
        if dst == self.get:
            out(("lookup", b))
            check(a == self.pos + 24, "position manager")
            if self.rq(self.pos + 16) == 2:
                check(self.read_ids == self.order, "all positions read")
                self.origin = b
                table = self.tables["occupants-"][0]
                self.placed = {
                    unpack("<ii", self.rd(j, 8)): unpack("<I", self.rd(j + 8, 4))[0]
                    for j in self.buckets(table, 12)
                }
                check(
                    self.placed == {self.cells[j]: j for j in self.order},
                    "occupants before search",
                )
                self.log.append("origin")
                check(
                    vec(self, self.vecs["dir-"], 8) == [(0, 1), (0, -1)], "directions"
                )
            else:
                check(self.rq(self.pos + 16) == 3, "position shared loan")
                self.read_ids.append(b)
        elif dst == self.obscheck:
            check(
                a == self.obs + 24 and self.rq(self.obs + 16) == 1, "obstacle manager"
            )
            raw = self.rd(b, 16)
            out(("probe", raw))
            cell = tuple(int(2 * v - 0.5) for v in unpack("<dd", raw))
            check(raw == pack("<dd", *(i * 0.5 + 0.25 for i in cell)), "cell center")
            stack = self.vecs["stack-"]
            check(
                self.stack
                and cell == self.stack.pop()
                and self.stack == vec(self, stack, 8),
                ("LIFO", self.stack, cell),
            )
            check(
                unpack("<ii", self.rd(self.rq(stack + 8) + len(self.stack) * 8, 8))
                == cell,
                "popped bytes",
            )
            self.visited.append(cell)
            self.log.append("probe")
        elif dst == self.ids:
            check(a == self.pos + 24, "positions request")
            self.out = u.reg_read(X + 8)
        elif dst == self.seen:
            self.pushed.append(coordinates(b, c))
            self.stack.append(self.pushed[-1])
            out(("push", self.pushed[-1]))
            self.tables["seen-"] = a, 8
        elif dst == self.occupant:
            check(
                d == self.read_ids[-1] and coordinates(b, c) == self.cells[d],
                ("occupant", b, c, d),
            )
            self.tables["occupants-"] = a, 12
            out(("occupy", coordinates(b, c), d))
            self.log.append("place")
        elif dst == self.row:
            check(b == self.origin and b not in self.rows, "insert origin")
            check(
                not self.stack
                and vec(self, c)
                == [self.placed[i] for i in self.visited if i in self.placed],
                "occupied probes",
            )
            self.rows[b] = (vec(self, c), self.pushed, self.visited)
            out(("row", b, vec(self, c), self.rq(c)))
            self.log.append("row")
            self.read_ids, self.visited, self.pushed = [], [], []
        elif dst == self.dealloc:
            self.release(a, b, c)
        else:
            index = self.growth.index((pc, dst))
            tag = "dir-" if index < 2 else "stack-" if index < 6 else "hit"
            cap = self.rq(a)
            self.trace_log.growth(
                {"dir-": "directions", "stack-": "stack", "hit": "hits"}[tag], a
            )
            if index in (3, 4, 5):
                dx, dy = (
                    j - i
                    for i, j in zip(self.visited[-1], self.pushed[-1], strict=True)
                )
                check(
                    (
                        (dx == 0 and abs(dy) == 1),
                        (dx, dy) == (1, 0),
                        (dx, dy) == (-1, 0),
                    )[index - 3],
                    "extension direction",
                )
            if tag == "hit":
                hits = [self.placed[i] for i in self.visited[:-1] if i in self.placed]
                check(vec(self, a) == hits, "hits before grow")
            self.before = (a, tag, cap)
            if tag != "hit":
                if tag not in self.vecs:
                    check(not cap, "initial capacity")
                    self.vecs[tag] = a
                    self.log.append("directions" if tag == "dir-" else "stack")
                check(self.vecs[tag] == a, "vector header")

    def back(self, u, pc, size, start):
        # Jumps can also reach the instruction after a BL without a grow.
        if self.pending is None:
            return
        check(
            self.pending == start == u.reg_read(LR) - 4,
            ("return pc", hex(self.pending), hex(start), hex(u.reg_read(LR))),
        )
        self.pending = None
        dst = self.calls[start]
        if dst == self.ids:
            check(vec(self, self.out) == self.order, "returned ID order")
            ptr = self.rq(self.out + 8)
            check(ptr not in self.id_lists, "snapshot alias")
            if self.rq(self.out):
                self.id_lists[ptr] = self.rq(self.out) * 4
        elif dst == self.obscheck:
            check(
                u.reg_read(X) & 255 == int(self.visited[-1] not in self.holes),
                "occupancy",
            )
        else:
            a, tag, cap = self.before
            new = self.rq(a)
            check(new == max(4, cap * 2), ("capacity", tag, cap, new))
            check(
                self.live[self.rq(a + 8)] == new * (4 if tag == "hit" else 8),
                "allocated capacity",
            )
            self.grows.append((self.growth.index((start, dst)), cap, new))

    def release(self, p, size, align):
        check(self.sizes[p] == size, ("released bytes", self.sizes[p], size))
        if align == 4:
            # Identify ID snapshots at get_all_positions return, including >8 rows.
            if p in self.id_lists:
                check(size == self.id_lists.pop(p), "ID vector size")
                ids = self.rd(p, 4 * len(self.order))
                check(
                    size >= len(ids)
                    and ids == pack("<%dI" % len(self.order), *self.order),
                    "released IDs",
                )
                tag = "outer-" if len(self.rows) == len(self.order) else "ids-"
            else:
                [tag] = [
                    label
                    for label, a in self.vecs.items()
                    if self.rq(a + 8) == p and self.rq(a) * 8 == size
                ]
                del self.vecs[tag]
        else:
            check(align == 8, "bucket alignment")
            [tag] = [
                label
                for label, (a, stride) in self.tables.items()
                if self.rq(a) == p + (self.rq(a + 8) + 1) * stride
            ]
            a, stride = self.tables.pop(tag)
            check(size == (self.rq(a + 8) + 1) * (stride + 1) + 8, "bucket release")
            self.raw_tables.append(
                (
                    self.rd(a + 8, 40),
                    self.rd(self.rq(a), self.rq(a + 8) + 9),
                    [self.rd(b, stride) for b in self.buckets(a, stride)],
                )
            )
            if stride == 8:
                cells = {unpack("<ii", self.rd(i, 8)) for i in self.buckets(a, 8)}
                check(
                    len(self.visited) == len(cells) and cells == set(self.visited),
                    "seen cells",
                )
        self.trace_log.release(tag, size, align)
        self.sizes_released.append((tag, size, align))
        self.log.append(tag)

    def run(self, points, holes, seed):
        self.setup(points, holes, seed)
        self.pending = None
        self.trace_log.events.clear()
        self.id_lists = {}
        self.grows, self.sizes_released, self.seeds = [], [], []
        self.log, self.rows, self.tables, self.vecs = [], {}, {}, {}
        self.read_ids, self.pushed, self.visited = [], [], []
        self.stack = []
        self.holes = set(holes)
        self.cells = {k: (int(x + x), int(y + y)) for k, x, y in points}
        hooks = [
            (self.pos, "P"),
            (self.obs, "O"),
            (self.pos + 16, "p"),
            (self.obs + 16, "o"),
            (self.seed, "seed"),
        ]
        handles = [
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.changed, key, begin=p, end=p + 7)
            for p, key in hooks
        ]
        self.live = {}
        self.allocations = []
        self.raw_tables = []
        self.call(self.calc, [self.weak], sret=self.result, max_steps=2000000)
        check(self.uc.reg_read(PC) == MAGIC and self.pending is None, "incomplete call")
        for hook in handles:
            self.uc.hook_del(hook)
        out = list(self.buckets(self.result, 32))
        table = {unpack("<I", self.rd(b, 4))[0]: vec(self, b + 8) for b in out}
        check(
            len(table) == self.rq(self.result + 24)
            and self.rq(self.result + 32) == seed + 5,
            "table header",
        )
        # Only the returned table and its row buffers may outlive this call.
        retained = {self.rq(b + 16): self.rq(b + 8) * 4 for b in out}
        if out:
            width = self.rq(self.result + 8) + 1
            retained[self.rq(self.result) - width * 32] = width * 33 + 8
        check(retained == self.live, ("retained blocks", self.live, retained))
        self.live = None
        check(
            self.seeds == list(range(seed + 5, seed + 6 + 2 * len(table))),
            ("seeds", self.seeds),
        )
        check(
            not self.tables and not self.vecs and not self.id_lists, "unreleased data"
        )
        check(table == {k: row[0] for k, row in self.rows.items()}, "final table")
        check(self.order == list(self.rows), "traversal order")
        if out:
            # Exclude pointers, padding, unoccupied buckets and spare Vec bytes.
            self.raw_tables.append(
                (
                    self.rd(self.result + 8, 40),
                    self.rd(self.rq(self.result), width + 8),
                    [
                        (
                            self.rd(b, 4),
                            self.rq(b + 8),
                            self.rq(b + 24),
                            self.rd(self.rq(b + 16), self.rq(b + 24) * 4),
                        )
                        for b in out
                    ],
                )
            )
        return Observation(
            self.rows,
            self.log,
            self.grows,
            self.sizes_released,
            list(table),
            self.allocations,
            self.raw_tables,
        )


def compare(name, result, linux, original):
    rows, scope, *rest = result
    left, events = linux[name]
    check(list(rows) == list(left), (name, "origin order"))
    for k, r in rows.items():
        for label, actual, expected in zip(
            ("hit order", "push order", "probe order"), r, left[k], strict=True
        ):
            check(actual == expected, (name, label, k, actual, expected))
    check(scope == events, (name, "manager scope"))
    if original:
        for label, actual, expected in zip(
            ("growth", "release", "bucket order", "allocation order", "bucket bytes"),
            rest,
            original[name][2:],
            strict=True,
        ):
            check(actual == expected, (name, label))


def negative(records, linux, original):
    # These mutate copies of observations, never any library instructions.
    for name, label, mutate in (
        ("cross", "origin order", lambda r: r.rows.update({1: r.rows.pop(1)})),
        ("same-1", "hit order", lambda r: r.rows[7][0].__setitem__(0, 7)),
        ("cross", "hit order", lambda r: r.rows[2][0].clear()),
        ("turn", "hit order", lambda r: r.rows[1][0].append(2)),
        ("cross", "push order", lambda r: r.rows[1][1].reverse()),
        ("mesh", "probe order", lambda r: r.rows[1][2].reverse()),
        ("empty", "manager scope", lambda r: r.scope.pop()),
        ("left", "growth", lambda r: r.growth.remove((5, 4, 8))),
        ("mesh", "release", lambda r: r.releases.reverse()),
        ("cross", "bucket order", lambda r: r.buckets.reverse()),
        ("turn", "allocation order", lambda r: r.allocations.pop()),
        ("same-1", "bucket bytes", lambda r: r.tables[0][2].clear()),
    ):
        copy = deepcopy(records[name])
        mutate(copy)
        try:
            compare(name, copy, linux, original)
        except AssertionError as e:
            check(e.args[0][:2] == (name, label), e)
            print("rejected", name, label)
        else:
            raise AssertionError(("mutation accepted", name, label))
