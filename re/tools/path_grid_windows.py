"""Run Windows position insertion, then replay the same Linux table and mask via Player.compare."""

from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from struct import pack, unpack

from campaign_layout_abi import windows_math
from campaign_layout_edges import open_player, q
from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from linux_oracle import LinuxOracle
from linux_oracle import _require as check
from path_grid_oracle import Player, coordinates, vec
from path_grid_trace import Events, player_growth
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from windows_history_registration import ROWS, WindowsMachine, registration_sites
from windows_pe_check import ORIGINAL_SHA256

MASK_SIZE = 600_000


class Windows:
    u32 = LinuxOracle.u32
    compare = Player.compare
    previous = False
    label = " windows"

    def __init__(self, path, element):
        if path:
            tag, m, names = open_player(path)
            check(
                tag == "windows" and m.pe.sha256 != ORIGINAL_SHA256,
                "expected Windows player",
            )
            windows_math(m)

            def find(suffix, part=""):
                [pc] = {a for a, n in names if n.endswith(suffix) and part in n}
                return pc

            self.path = find("::GraphwarPathCalculator>::calculate_paths")
            self.obstacle = find("::GraphwarObstacleManager>::is_obstacle")
            self.set_pos = find("::GraphwarPlanePosManager>::set_position")
            self.lookup = find("::GraphwarPlanePosManager>::get_position")
            self.place = find(">>::insert", "::V32, u32,")
            self.seen = find(">>::insert", "::V32, (),")
            self.result = find(">>::insert", "HashMap<u32, alloc::vec::Vec<u32>,")
            self.dealloc = find("__rustc::__rust_dealloc")
            inserts = {
                r["name"]: find("::" + r["name"] + ">", "::add_module::<")
                for r in ROWS
                if r["name"] in ("GraphwarPlanePosManager", "GraphwarObstacleManager")
            }
            m.hook(find("::thread_local::guard::windows::enable"), lambda *_: None)
            m.hook(find("::thread_local::key::windows::LazyKey>::init"), lambda *_: 3)
            m.hook(find("TlsGetValue"), lambda *_: self.tls)
        else:
            m = WindowsMachine()
            m.blocks = m.memory_imports()
            ctor = m.method(
                ("graphwar_game_client", "GraphwarGameClient"), "new", 0x1325D0
            )
            adds = {
                a
                for a, group in m.text.items()
                if any("GraphwarModuleContainer10add_module17h" in n for n in group)
            }
            order = registration_sites(m, ctor, adds)
            inserts = {r["name"]: a for r, (_, a) in zip(ROWS, order, strict=True)}
            self.path = m.method(
                ("graphwar_path_calculator", "GraphwarPathCalculator"),
                "calculate_paths",
                0x4D490,
            )
            self.obstacle = m.method(
                ("graphwar_obstacle_manager", "GraphwarObstacleManager"),
                "is_obstacle",
                0x1038D0,
            )
            positions = ("graphwar_plane_pos_manager", "GraphwarPlanePosManager")
            self.set_pos = m.method(positions, "set_position", 0xD9DE0)
            self.lookup = m.method(positions, "get_position", 0xD9BF0)
            self.place, self.seen, self.result = 0x1800F02B0, 0x1800F3530, 0x1800F1F60
            self.grow, self.u32grow, self.dealloc = (
                {0x1801A3CB0},
                0x180423E30,
                0x1801E3160,
            )
            check(
                any("thread_local2os20Storage" in n for n in m.text[0x1800E2700]),
                "original TLS",
            )
            check(
                all(
                    any("HashMap" in n and "insert" in n for n in m.text[a])
                    for a in (self.place, self.seen, self.result)
                ),
                "original insertions",
            )
            m.hook(0x1800E2700, lambda *_: self.tls)
        self.m = m
        self.rd, self.wr, self.rq = m.rd, m.wr, m.rq
        self.alloc, self.invoke, self.blocks = m.alloc, m.invoke, m.blocks
        self.tls = m.alloc(16)
        m.wr(self.tls, q(12345, 45678))
        ctrl = m.alloc(32)
        m.wr(ctrl, b"\xff" * 32)
        self.empty = q(ctrl, 0, 0, 0)
        reg = LinuxOracle.rc(m, 48)
        m.wr(reg, q(2, 2))
        m.wr(reg + 24, self.empty + q(12345, 67890))
        self.weak = m.alloc(8)
        m.wq(self.weak, reg)
        rows = {r["name"]: r["size"] for r in ROWS}

        def register(k, offset):
            name = "Graphwar" + k + "Manager"
            r = LinuxOracle.rc(m, rows[name])
            m.wq(r, 1)
            LinuxOracle.add_module(m, reg, inserts[name], r)
            arc = m.alloc(80)
            m.wr(arc, q(1, 1, 0))
            m.wq(r + 24 + offset, arc)
            return r, arc

        self.pos, self.pt = register("PlanePos", 16)
        self.obs, self.ot = register("Obstacle", 24)
        self.grid = m.alloc(MASK_SIZE)
        self.digest = m.pe.sha256
        self.trace_log = Events(m, self.grid, group=16)
        print(
            "windows",
            element,
            self.digest,
            "set_position",
            hex(self.set_pos),
            "calculate_paths",
            hex(self.path),
        )

        def calls(entry):
            end = min(a for a in m.text if a > entry)
            for pc, _, op, arg in Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(
                m.rd(entry, end - entry), entry
            ):
                if op == "call" and arg.startswith("0x"):
                    yield pc, int(arg, 0)

        direct = dict(calls(self.path))
        if path:
            for pc, symbol in names:
                if (
                    symbol.endswith("::GraphwarPathCalculator>::calculate_path")
                    and pc in direct.values()
                ):
                    direct.update(calls(pc))
            self.grow, self.u32grow = player_growth(names, direct.values(), element)
        watch = {
            self.obstacle,
            self.lookup,
            self.place,
            self.seen,
            self.result,
            *self.grow,
            self.u32grow,
            self.dealloc,
        }
        self.tracepoints = {
            pc: target for pc, target in direct.items() if target in watch
        }
        for addr in self.tracepoints:
            m.uc.hook_add(UC_HOOK_CODE, self.record, begin=addr, end=addr)
        check(
            set(direct.values()) >= watch,
            ("missing traces", watch - set(direct.values())),
        )
        for a, key in (
            (self.pos, "P"),
            (self.pos + 16, "p"),
            (self.obs, "O"),
            (self.obs + 16, "o"),
            (self.tls, None),
        ):
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.changed, key, begin=a, end=a)
        self.growth = []
        self.next_growth = None
        self.sites = sorted(
            pc
            for pc, target in self.tracepoints.items()
            if target in self.grow or target == self.u32grow
        )
        check(
            len(self.sites) == 7 and self.tracepoints[self.sites[-1]] == self.u32grow,
            "seven growth sites",
        )
        for pc in self.sites:
            check(m.rd(pc, 1) == b"\xe8", "expected direct growth call")
            m.uc.hook_add(UC_HOOK_CODE, self.after, begin=pc + 5, end=pc + 5)
        print("Windows growth sites", *(hex(pc) for pc in self.sites))
        self.queue = LinuxOracle.rc(m, 64)
        m.wq(self.pos + 32, self.queue)

    def changed(self, u, access, addr, width, value, field):
        if field:
            self.trace_log.counter(u, access, addr, width, value, field)
        Player.changed(self, u, access, addr, width, value, field)

    def released(self, ptr, size, align):
        pos = len(self.log)
        if align == 4 and len(self.order) >= 32 and not self.vecs:
            # On long boards the ID vector is larger than the initial cell buffers.
            check(
                size == len(self.order) and self.rd(ptr, size) == self.order,
                "ID snapshot",
            )
            self.log.append("outer-" if len(self.sequence) == self.n else "ids-")
        else:
            Player.released(self, ptr, size, align)
        tag = self.log[-1]
        check(pos + 1 == len(self.log) and tag.endswith("-"), ("direct release", tag))
        self.trace_log.release(tag, size, align)

    def after(self, u, pc, *_):
        if self.next_growth is None:  # The fast path joins at this PC too.
            return
        site, ptr, label, width, old, raw = self.next_growth
        self.next_growth = None
        n, new, used = unpack("<3Q", self.rd(ptr, 24))
        check(
            pc == site + 5
            and n == max(4, old * 2)
            and self.blocks[new] == (width * n, 4),
            ("grow", hex(pc), label, n, old, used),
        )
        check(
            used == old and self.rd(new, width * old) == raw,
            ("preservation", hex(pc), used, old),
        )
        ix = self.sites.index(site)
        check(
            label == ("directions" if ix < 2 else "stack" if ix < 6 else "hits"),
            ("growth role", ix, label),
        )
        self.growth.append((ix, old, n))

    def positions(self, g, points):
        # Independently construct and compare the table before handing the
        # reference bytes to the common Linux oracle for a controlled run.
        m = self.m
        table = self.pt + 24
        source = g.rq(g.pos + 16) + 24
        m.wr(table, self.empty + g.rd(source + 32, 16))
        m.wr(self.queue + 24, q(16, m.alloc(16 * 72), 0, 0, 0, 8, 0, 0))
        for entity, x, y in points:
            p = m.alloc(24)
            m.wr(p, pack("<ddd", x, y, 0.5))
            m.invoke(self.set_pos, self.pos + 24, entity, p)
        check(m.rq(self.queue + 48) == len(points), "position events")
        check(m.rd(table + 8, 40) == g.rd(source + 8, 40), "position header")
        n = m.rq(table + 8) + 1
        a, b = m.rq(table), g.rq(source)
        controls = n + 16 if points else 16
        check(m.rd(a, controls) == g.rd(b, controls), "control bytes")
        for left, right in zip(
            LinuxOracle.buckets(m, table, 32), g.buckets(source, 32), strict=True
        ):
            check(
                m.rd(left, 4) == g.rd(right, 4)
                and m.rd(left + 8, 24) == g.rd(right + 8, 24),
                "position row",
            )
        # Match the reference's result/occupants/seen key sequence.
        m.wr(self.tls, g.rd(g.result + 32, 16))
        self.trace_log.events.clear()
        self.growth.clear()
        self.insertions = []

    def vector(self, n, data):
        check(n == len(data) == MASK_SIZE, "mask")
        self.wr(self.grid, data)
        return q(n, self.grid, n)

    def record(self, u, pc, *_):
        d, s, x, y = (u.reg_read(r) for r in self.m.ARGS)
        dest = self.tracepoints[pc]
        out = self.trace_log.events.append
        if dest == self.obstacle:
            out(("probe", self.rd(s, 16)))
            check(d == self.obs + 24, "wrong receiver")
            self.probes.append(self.rd(s, 16))
            self.log.append("probe")
        elif dest == self.lookup:
            check(s == self.pos + 24, "position receiver")
            out(("lookup", x & 0xFFFFFFFF))
            if self.count == self.n:
                self.log.append("origin")
        elif dest == self.place:
            self.tables["occupants-"] = d, 12
            self.insertions.append((y, coordinates(s, x)))
            out(("occupy", coordinates(s, x), y))
            self.log.append("place")
            self.count += 1
        elif dest == self.seen:
            self.tables["seen-"] = d, 8
            out(("push", coordinates(s, x)))
            self.cells.append(pack("<II", s & 0xFFFFFFFF, x & 0xFFFFFFFF))
        elif dest == self.result:
            self.log.append("row")
            row = vec(self, y)
            out(("row", x, row, self.rq(y)))
            check(row == self.rows[x][0], ("result row", x, row))
            self.sequence.append(x)
            self.count = 0
        elif dest == self.dealloc:
            self.released(d, s, x)
        elif dest in self.grow or dest == self.u32grow:
            check(self.next_growth is None, "overlap")
            cap, ptr, length = unpack("<3Q", self.rd(d, 24))
            label = (
                "hits"
                if dest == self.u32grow
                else "directions"
                if not self.vecs
                else "stack"
            )
            width = 4 if label == "hits" else 8
            check(
                cap == length and cap in (0, 4, 8, 16, 32),
                ("capacity", hex(pc), cap, length),
            )
            self.trace_log.growth(label, d)
            self.next_growth = pc, d, label, width, cap, self.rd(ptr, width * cap)
            if dest in self.grow and not cap:
                check(self.count == self.n, "grow before occupied")
                tag = "dir-" if not self.vecs else "stack-"
                check(tag not in self.vecs, "duplicate grow")
                self.vecs[tag] = d
                self.log.append("directions" if tag == "dir-" else "stack")
                self.grows.append(pc)

    def board(self, name, points, g, rows):
        self.rows = rows
        self.positions(g, points)
        # The Linux comparison helper calls every current image a player.
        # Keep that diagnostic out of the summary for the original PE.
        with redirect_stdout(StringIO()):
            self.compare(g, name, rows, False)
        check(self.next_growth is None, "unfinished grow")
        cells = {key: (int(x + x), int(y + y)) for key, x, y in points}
        check(
            self.insertions == [(k, cells[k]) for k in g.order] * len(points),
            (name, "occupants"),
        )
        src = g.rq(g.rq(g.obs + 24) + 32)
        expected = [
            (i, g.rd(src + i, 1))
            for _, _, r in rows.values()
            for x, y in r
            if -50 <= x < 50 and -30 <= y < 30
            for i in [(305 + y * 10) * 1000 + 505 + x * 10]
        ]
        pixels = [e[1:] for e in self.trace_log.events if e[0] == "pixel"]
        check(pixels == expected, (name, "pixel reads"))
        check(
            self.rq(self.tls) == g.rq(g.result + 32) + 1 + len(rows) * 2,
            (name, "seed increments"),
        )


def negative(game, g, points, rows):
    # Mutate only expectations. The last fault stops inside row insertion. Discard this guest.
    for index, reason in (
        (None, "borrow order"),
        (1, "seen insertions"),
        (2, "probe order"),
        (0, "result row"),
    ):
        changed = deepcopy(rows)
        if index is None:
            g.scope.reverse()
        else:
            changed[1][index].reverse()
        try:
            game.board("mutation", points, g, changed)
        except AssertionError as e:
            check(reason in e.args[0], ("unrelated failure", reason, e))
            print("rejected", reason)
        else:
            raise AssertionError(("mutation accepted", reason))
        finally:
            if index is None:
                g.scope.reverse()
