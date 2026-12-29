#!/usr/bin/env python3
"""Run generate_level's ordinary-room handoff and acceptance callback.

Use the guest's Weak/Box code, team lookup, path-key hash, membership scans
and drop paths. Inject two manager handles, soldier order and calculate_paths
results. Stop at generate_level_custom and generate_terrain, not a full game.
The original Linux and Darwin outer entries are inlined instruction ranges.
"""

import argparse
import gc
from collections import Counter
from pathlib import Path
from struct import pack, unpack

from campaign_layout_abi import invoke as invoke_guest
from campaign_layout_edges import ORIGINALS as LAYOUT_ORIGINALS
from campaign_layout_edges import Layout, Stop, q
from campaign_layout_lifetime import normalized
from crossarch_emu import STACK, STACK_SZ
from linux_oracle import _require as check
from macos_machine import STACK as MAC_STACK
from macos_machine import mac_imports
from ordinary_layout_cases import Observation, cases, negative, reject, verify
from ordinary_layout_sites import (
    ORIGINALS,
    X0,
    counters,
    load,
    original_dispatch,
    players,
    resolve,
)
from player_machine import CX, DI, DX, IP, R8, SI, SP
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm
from unicorn import x86_const as x86

SEED = (12345, 45678)
MASK = 2**32 - 1


def handoff(log, darwin, empty, previous):
    if empty:
        n = 1 if darwin else 2
        want = [("box", n), ("box", n), ("custom", n)]
        if darwin:
            want = [("qRc", 2), *want, ("start", 1), ("qRc", 1)]
    else:
        first = [("weak", 3), ("box", 3)] if previous else [("box", 2), ("weak", 3)]
        want = first + [("box", 3), ("custom", 3), ("weak", 2)]
        if darwin:
            want = [
                ("weak", 2),
                ("qRc", 2),
                *want,
                ("start", 2),
                ("weak", 1),
                ("qRc", 1),
            ]
    check(log == want, ("outer", "handoff", log, want))


class Guest:
    hook = Layout.hook
    invoke = invoke_guest

    def __init__(self, tag, path):
        self.tag = tag
        self.original = path is None
        self.failure = None
        self.arm = tag in ("android", "mac_arm")
        self.mac = tag.startswith("mac")
        m = self.m = load(tag, path)
        f = self.f = resolve(tag, m, path)
        self.dispatch = original_dispatch(tag, f) if self.original else None
        self.pc = arm.UC_ARM64_REG_PC if self.arm else IP
        self.args = m.ARGS if tag == "windows" else (DI, SI, DX, CX, R8)
        if self.arm:
            self.args = tuple(range(X0, X0 + 5))
        self.heap = "free" if self.mac or tag == "windows" else "heap_ptr"
        self.group = 8 if self.arm else 16
        self.locks = {}
        self.outer = False
        self.memory_hooks()
        self.rc, self.queue, self.manager, self.sold, self.team, self.data = [
            m.alloc(256) for _ in range(6)
        ]
        self.table = self.data + (32 if self.mac else 24)
        for p in (self.rc, self.queue, self.sold, self.team):
            m.wr(p, q(1, 2, 0))
        m.wr(self.team + 48, q(self.data))
        m.wr(self.data, q(5, 4, 0, 0))
        self.gen, self.arg, self.pad = m.alloc(16), m.alloc(8), m.alloc(24)
        m.wr(self.gen, q(self.rc, self.queue))
        m.wr(self.arg, q(self.gen))
        for p, key in (
            (self.rc + 8, "weak"),
            (self.queue, "qRc"),
            (self.sold, "sRc"),
            (self.team, "tRc"),
            (self.sold + 16, "s"),
            (self.team + 16, "t"),
        ):
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, key, begin=p, end=p + 7)
        for pc, callback in (
            (f.custom, self.transfer),
            (f.make, self.minimum),
            (f.calc, self.inject),
            (f.soldier, self.get_soldier),
            (f.team, self.get_team),
            (f.get, self.query),
            (f.hasher, self.hash_key),
        ):
            self.hook(pc, callback)
        if self.mac:
            self.hook(f.start, self.start)
        if self.original:
            pc, self.regs, cross, self.verdict = ORIGINALS[tag]
            self.hook(cross, self.see_cross)
            print("cross-team verdict register at", hex(cross))
        else:
            pc, self.regs = counters(tag, m, f.layout)
        self.hook(pc, self.count)
        print(
            "outer/custom/terrain/layout/hash/counters",
            *(hex(p) for p in (f.outer, f.custom, f.terrain, f.layout, f.hasher, pc)),
        )

    def memory_hooks(self):
        """Track Rust layouts on x86 ELF/PE and allocated sizes on Darwin/Android."""
        m = self.m
        for pc, fn in ((self.f.alloc, self.box), (self.f.dealloc, self.release)):
            if self.tag == "linux":
                # Machine already hooks the Rust allocators. Observe before dispatch.
                m.hooks[pc] = lambda u, fn=fn, orig=m.hooks[pc]: fn(u) or orig(u)
            else:
                self.hook(pc, fn)
        if self.tag == "windows":
            m.blocks = m.memory_imports()
        elif self.mac:
            m.blocks = mac_imports(m, mutexes=self.locks)
        elif self.tag == "android":
            m.blocks = {}
            dispatch = m._do_import

            def track(name):
                check(
                    name in ("malloc", "realloc", "free"), ("unexpected import", name)
                )
                if name != "malloc":
                    old = m.uc.reg_read(X0)
                    check(m.blocks.pop(old) == m.sizes[old], ("release", old))
                p = dispatch(name)
                if name != "free":
                    check(p and p not in m.blocks, "allocator alias")
                    m.blocks[p] = m.sizes[p]
                return p

            m._do_import = track

    def size(self, n, align):
        return (n, align) if self.tag in ("windows", "linux") else n

    def release(self, u):
        m = self.m
        p, n, align = (u.reg_read(r) for r in self.args[:3])
        check(
            m.blocks[p] == self.size(n, align)
            and align in (4, 8, 16)
            and m.rq(self.rc + 8) == 4,
            ("rust_dealloc", hex(p), n, align),
        )
        if p in self.returned:
            key, size, alignment = self.returned.pop(p)
            check(
                (n, align) == (size, alignment)
                and m.rq(self.sold) == m.rq(self.team) == 1
                and m.rq(self.sold + 16) == m.rq(self.team + 16) == 0,
                ("path drop", key, n, align),
            )
            if key != "table":
                check(
                    m.rd(p, n) == pack(f"<{n // 4}I", *self.graph[key]),
                    ("changed path", key),
                )
            self.released.append(key)
        self.drops += 1

    def write(self, u, kind, p, n, v, key):
        check(n == 8, (key, n))
        self.log.append((key, v))
        if self.outer:
            self.sites.append(hex(u.reg_read(self.pc)))

    def ret_pc(self, u):
        return (
            u.reg_read(arm.UC_ARM64_REG_LR) if self.arm else self.m.rq(u.reg_read(SP))
        )

    def box(self, u):
        if self.outer:
            check([u.reg_read(r) for r in self.args[:2]] == [8, 8], "Box layout")
            self.log.append(("box", self.m.rq(self.rc + 8)))
            self.sites.append(hex(self.ret_pc(u)))

    def transfer(self, u):
        m = self.m
        args = [u.reg_read(r) for r in self.args]
        if self.tag == "windows":
            args.append(m.rq(u.reg_read(SP) + 40))
        gen, terrain, vt, layout, vl = args
        check(
            gen == self.generator and m.rd(gen, 16) == q(self.ptr, self.queue),
            "generator",
        )
        check(
            list(m.blocks.items())
            == [(terrain, self.size(8, 8)), (layout, self.size(8, 8))],
            "Box order",
        )
        slot = m.rq(layout)
        check(
            m.rq(terrain) == gen and slot != gen and m.rq(slot) == self.ptr, "captures"
        )
        if self.mac:
            check(slot == MAC_STACK + (24 if self.arm else 64), "Weak slot")
        elif self.tag == "windows":
            check(u.reg_read(SP) < slot < m.SP, "Weak stack")
        elif self.arm:
            check(STACK <= slot < STACK + STACK_SZ, "Weak stack")
        else:
            check(m.STACK_BASE <= slot < m.STACK_BASE + m.STACK_SIZE, "Weak stack")
        for v, body in ((vt, self.f.terrain), (vl, self.f.layout)):
            check(m.rd(v, 24) == q(0, 8, 8) and m.rq(v + 32) == body, "FnMut slot")
        if self.original:
            call = self.ret_pc(u) - (4 if self.arm else 5)
            check((call, vt, vl) == self.dispatch, "custom call")
        self.log.append(("custom", m.rq(self.rc + 8)))
        self.sites.append(hex(self.ret_pc(u)))
        # Synthetic transfer, no claim about the subsequent custom loop.
        m.blocks.clear()
        return 0

    def start(self, u):
        check(u.reg_read(self.args[0]) == self.manager, "start_game receiver")
        self.log.append(("start", self.m.rq(self.rc + 8)))
        self.sites.append(hex(self.ret_pc(u)))
        return 0

    def minimum(self, u):
        check(
            u.reg_read(self.args[0]) == self.rc and self.m.rq(self.rc + 8) == 3,
            "terrain receiver",
        )
        self.log.append(("terrain", u.reg_read(self.args[1])))
        return 0

    def inlined(self):
        m = self.m
        u = m.uc
        sp = MAC_STACK if self.mac else m.STACK_BASE + m.STACK_SIZE - 0x1000
        reg = arm.UC_ARM64_REG_SP if self.arm else SP
        u.reg_write(reg, sp)
        if self.mac:
            m.wr(self.manager + 0xD8, q(self.queue, self.ptr))
            m.wr(self.rc + 8, q(1))
            if self.arm:
                u.reg_write(arm.UC_ARM64_REG_X19, self.manager)
                self.generator, end = sp, 0x8B724
            else:
                u.reg_write(x86.UC_X86_REG_R12, self.manager)
                u.reg_write(x86.UC_X86_REG_R14, self.manager + 0xE0)
                u.reg_write(x86.UC_X86_REG_RBP, sp + 0x70)
                self.generator, end = sp + 0x18, 0x185144
        else:
            u.reg_write(x86.UC_X86_REG_RBX, self.ptr)
            self.generator, end = sp + 0x20, 0x47487C
            m.wr(self.generator, q(self.ptr, self.queue))
        u.emu_start(self.f.outer, end, count=5000)
        check(u.reg_read(self.pc) == end and u.reg_read(reg) == sp, "outer stopped")

    def prepare(self, previous, mutate):
        """Observe live and empty Weak paths, then prime the tables and read hook."""
        m = self.m
        self.outer = True
        for empty in (False, True):
            self.log, self.sites = [], []
            self.ptr = 2**64 - 1 if empty else self.rc
            if self.mac or (self.original and self.tag == "linux"):
                self.inlined()
            else:
                self.generator = self.gen
                m.wr(self.gen, q(self.ptr))
                self.invoke(self.f.outer, self.gen)
            print("empty" if empty else "live", self.log, "writes/returns", self.sites)
            handoff(self.log, self.mac, empty, previous)
            if mutate and not empty:
                reject("handoff", handoff, self.log, self.mac, False, not previous)
            check(
                not m.blocks
                and m.rq(self.queue) == 1
                and m.rq(self.rc + 8) == (1 if self.mac else 2),
                "outer cleanup",
            )
            m.wr(self.rc + 8, q(2))
        self.outer = False
        m.wr(self.gen, q(self.rc))
        self.log = []
        self.invoke(self.f.terrain, self.arg)
        check(self.log == [("weak", 3), ("terrain", 5)], self.log)
        m.wr(self.rc + 8, q(2))
        self.hashes = {}
        for i in range(1, 65):
            m.wr(self.pad, q(*SEED, i))
            self.hashes[i] = self.invoke(self.f.hasher, self.pad, self.pad + 16)
        if self.mac:
            # Allocate Darwin's lazy mutex before rewinding the per-case heap.
            m.wr(self.table, q(m.alloc(16), 0, 0, 0, *SEED))
            for p in (self.sold, self.team):
                m.wr(p + 16, q(1))
            m.wr(self.rc + 8, q(4))
            self.invoke(self.f.get, self.team + 24, 1)
            for p in (self.sold, self.team):
                m.wr(p + 16, q(0))
            m.wr(self.rc + 8, q(2))
            check(len(self.locks) == 1 and not self.locked(), "lazy mutex")
        self.base = getattr(m, self.heap)
        m.uc.hook_add(
            UC_HOOK_MEM_READ, self.read, begin=self.base, end=self.base + 65535
        )

    def inject(self, u):
        # AArch64 passes the result address in x8, outside the argument list.
        out = u.reg_read(arm.UC_ARM64_REG_X8 if self.arm else self.args[0])
        self.path_slot = u.reg_read(self.args[0 if self.arm else 1])
        self.path_hasher = out + 32
        check(
            self.m.rq(self.path_slot) == self.rc and self.m.rq(self.rc + 8) == 4,
            "path slot",
        )
        self.log.append(("paths", 1))
        self.m.wr(out, self.path_map)
        return out

    def get_soldier(self, u):
        self.module_slot = u.reg_read(self.args[0])
        check(
            self.module_slot != self.path_slot
            and self.m.rq(self.module_slot) == self.rc
            and self.m.rq(self.rc + 8) == 4,
            "soldier slot",
        )
        if self.failure == "soldier-missing":
            return 0
        self.m.wr(self.sold, q(2))
        self.log.append(("sRc", 2))
        return self.sold

    def get_team(self, u):
        check(
            u.reg_read(self.args[0]) == self.module_slot
            and self.m.rq(self.module_slot) == self.rc
            and self.m.rq(self.sold + 16) == 1,
            "team slot",
        )
        if self.failure == "team-missing":
            return 0
        self.m.wr(self.team, q(2))
        self.log.append(("tRc", 2))
        return self.team

    def locations(self, previous):
        # Run last. Stop each failure before panic processing or any unwinding.
        m = self.m
        if self.original:
            busy, missing = LAYOUT_ORIGINALS[self.tag][-2:]
        else:
            [busy] = {
                a
                for a, n in m.symbols
                if n.endswith("core::cell::panic_already_mutably_borrowed")
            }
            [missing] = {
                a for a, n in m.symbols if n.endswith("core::option::unwrap_failed")
            }

        def stop(u, kind):
            slot = u.reg_read(self.args[0])
            addr, n, line, column = unpack("<QQII", m.rd(slot, 24))
            check(
                0 < n < 512
                and m.rd(addr, n).endswith(b"src/graphwar_level_generator.rs"),
                (kind, hex(slot)),
            )
            raise Stop(kind, line, column)

        self.hook(busy, lambda u: stop(u, "busy"))
        self.hook(missing, lambda u: stop(u, "missing"))
        points = []
        context = m.uc.context_save()
        for case in (
            "soldier-missing",
            "soldier-busy",
            "team-missing",
            "roster-busy",
            "path-busy",
        ):
            self.failure = case
            m.uc.context_restore(context)
            m.wr(self.rc + 8, q(2))
            m.wr(self.sold, q(1, 2, 2**64 - 1 if case == "soldier-busy" else 0))
            m.wr(
                self.team,
                q(1, 2, 2**64 - 1 if case in ("roster-busy", "path-busy") else 0),
            )
            paths = case == "path-busy"
            try:
                self.measure(
                    dict(
                        soldiers=[] if paths else [1],
                        teams={},
                        paths={1: []} if paths else {},
                    )
                )
            except Stop as exc:
                kind, line, column = exc.args
                check(case.endswith(kind), (case, kind))
                points.append((line, column))
            else:
                raise AssertionError(("did not stop", case))
        print("soldier/team panic sites", points)
        expected = [(94, 106), (95, 47), (96, 100), (102, 32), (111, 32)]
        if previous:
            expected = [(98, 97), (99, 41), (100, 91), (104, 33), (113, 39)]
        shift = 0 if self.original else points[0][0] - expected[0][0]
        check(
            points == [(line + shift, col) for line, col in expected],
            ("layout locations", points, expected),
        )

    def locked(self):
        if self.mac:
            return bool(self.locks) and self.locks[self.m.rq(self.data + 16)]
        return unpack("<I", self.m.rd(self.data + 16, 4))[0]

    def query(self, u):
        m = self.m
        check(
            u.reg_read(self.args[0]) == self.team + 24 and not self.locked(),
            "team receiver",
        )
        check(
            (m.rq(self.rc + 8), m.rq(self.sold + 16), m.rq(self.team + 16))
            == (4, 1, 1),
            "query borrow",
        )
        self.log.append(("team", u.reg_read(self.args[1]) & MASK))

    def hash_key(self, u):
        p = u.reg_read(self.args[0])
        if p == self.pad:
            check(u.reg_read(self.args[1]) == p + 16, "hash argument")
            return
        who = unpack("<I", self.m.rd(u.reg_read(self.args[1]), 4))[0]
        if p == self.table + 32:
            check(
                self.locked() == 1 and self.m.rq(self.team + 16) == 1, "team hash lock"
            )
            self.team_keys.append(who)
        else:
            check(
                p == self.path_hasher and self.m.rq(self.team + 16) == 0, "path hasher"
            )
            self.lookups.append(who)

    def count(self, u):
        check(self.counts is None, "repeated counts")
        self.counts = [u.reg_read(r) & MASK for r in self.regs]

    def see_cross(self, u):
        check(self.cross is None, "repeated verdict")
        self.cross = u.reg_read(self.verdict) & (MASK if self.arm else 255)
        if self.tag == "android":
            a, b = self.counts or (0, 0)
            check(
                (u.reg_read(X0 + 21) & MASK) == (abs(a - b) <= max(a, b) // 100),
                "balance bit",
            )

    def read(self, u, kind, p, n, v, _):
        if p not in self.payloads:
            check(
                (p & ~3) not in self.payloads
                and ((p + n - 1) & ~3) not in self.payloads,
                "partial read",
            )
            return
        key, index = self.payloads[p]
        phase = self.m.rq(self.team + 16)
        check(
            phase in (0, 1)
            and self.m.rq(self.sold + 16) == 1
            and self.m.rq(self.rc + 8) == 4,
            "path read borrow",
        )
        check(
            self.log[-1] == ("team", key) if phase else self.lookups[-1] == key,
            ("wrong row", key),
        )
        check(
            n in (4, 8, 16, 32)
            and self.payloads.get(p + n - 4) == (key, index + n // 4 - 1),
            ("crossed row", key, index, n),
        )
        self.reads.append((phase, key, index, n // 4))
        self.sites.add((phase, hex(u.reg_read(self.pc)), n))

    def owned(self, key, n, align):
        p = self.m.alloc(n)
        check(p not in self.m.blocks and p % align == 0, "owned memory")
        self.m.blocks[p] = self.size(n, align)
        self.returned[p] = key, n, align
        return p

    def map(self, records, paths):
        """Build the borrowed Team map or owned Vec<u32> rows with the guest hashes."""
        m = self.m
        if not records:
            ptr = m.alloc(16)
            m.wr(ptr, b"\xff" * 16)
            return q(ptr, 0, 0, 0, *SEED)
        check(len(records) <= 56, "map capacity")
        stride = 32 if paths else 8
        size = stride * 64 + 64 + self.group
        base = self.owned("table", size, self.group) if paths else m.alloc(size)
        ctrl, tags = base + stride * 64, bytearray(b"\xff" * 64)
        slots = {}
        for sid, val in records.items():
            h = self.hashes[sid]
            i = h & 63
            while tags[i] != 255:
                i = (i + 1) & 63
            tags[i] = h >> 57
            slots[i] = sid
            if paths:
                n = len(val)
                data = self.owned(sid, 4 * n, 4) if n else 4
                if n:
                    m.wr(data, pack(f"<{n}I", *val))
                    for j in range(n):
                        self.payloads[data + 4 * j] = (sid, j)
                rec = q(sid, n, data, n)
            else:
                rec = pack("<IB3x", sid, val)
            m.wr(ctrl - stride * (i + 1), rec)
        m.wr(ctrl, bytes(tags + tags[: self.group]))
        if paths:
            self.order = [slots[i] for i in sorted(slots)]
        return q(ctrl, 63, 56 - len(records), len(records), *SEED)

    def measure(self, row):
        m = self.m
        setattr(m, self.heap, self.base)
        self.graph, self.drops = row["paths"], 0
        self.returned, self.released = {}, []
        self.counts = self.cross = None
        self.path_slot = self.path_hasher = self.module_slot = None
        self.log, self.order, self.lookups = [], [], []
        self.reads, self.team_keys = [], []
        self.payloads, self.sites = {}, set()
        roster = row["soldiers"]
        check(len(roster) <= 56, "roster capacity")
        # The SoldierManager only iterates these occupied buckets in ascending order.
        ctrl = m.alloc(8 * 64 + 80) + 8 * 64
        m.wr(ctrl, bytes(len(roster)) + b"\xff" * (80 - len(roster)))
        for i, sid in enumerate(roster, 1):
            m.wr(ctrl - i * 8, q(sid))
        m.wr(self.sold + 48, q(ctrl, 63, 56 - len(roster), len(roster)))
        m.wr(self.table, self.map(row["teams"], False))
        self.path_map = self.map(self.graph, True)
        check(getattr(m, self.heap) <= self.base + 65536, "read hook range")
        vote = self.invoke(self.f.layout, self.arg) & 255
        check(
            set(m.blocks) == set(self.locks)
            and not self.returned
            and not self.locked(),
            "leaked allocations or lock",
        )
        expected = [k for k in self.order if row["paths"][k]] + (
            ["table"] if self.order else []
        )
        check(self.released == expected, ("path drops", self.released, expected))
        check(
            [
                m.rq(p)
                for p in (
                    self.rc + 8,
                    self.sold,
                    self.sold + 16,
                    self.team,
                    self.team + 16,
                )
            ]
            == [2, 1, 0, 1, 0],
            "leaked handles",
        )
        queries = [sid for key, sid in self.log if key == "team"]
        check(self.team_keys == (queries if row["teams"] else []), "team hashes")
        return Observation(
            vote,
            self.log,
            self.order,
            self.lookups,
            self.reads,
            self.counts,
            self.cross,
            self.drops,
        )


def run(tag, path, previous, rows, reference, mutate):
    role = "original" if not path else "previous" if previous else "player"
    print(tag, role, path or "2.0.60", flush=True)
    vm = Guest(tag, path)
    vm.prepare(previous, mutate)
    base = []
    counts = Counter()
    groups = {}
    for i, row in enumerate(rows):
        key = row["name"]
        try:
            obs = vm.measure(row)
        except Exception as exc:
            raise RuntimeError((tag, key)) from exc
        cross, words = verify(row, obs, previous, vm.original)
        if mutate:
            negative(row, obs, previous, vm.original)
        different = False
        if reference is None:
            base.append(obs)
        else:
            ref = reference[i]
            for attr in ("vote", "events", "order", "lookups", "counts", "deallocs"):
                check(getattr(obs, attr) == getattr(ref, attr), (key, attr))
            different = words != normalized(ref.reads)
            check(previous or not different, (key, "changed reads"))
        stats = dict(
            cases=1,
            accepted=obs.vote,
            model_cross=int(cross),
            pairs=int(obs.counts is not None),
            teams=sum(k == "team" for k, _ in obs.events),
            team_hashes=len(vm.team_keys),
            lookups=len(obs.lookups),
            path_drops=len(vm.released),
            rust_dealloc=obs.deallocs,
            cross_words=sum(n for phase, _, _, n in obs.reads if phase),
            team_words=sum(n for phase, _, _, n in obs.reads if not phase),
            different=int(different),
        )
        counts.update(stats)
        groups.setdefault(row["kind"], Counter()).update(stats)
        if key in ("scan-15-0-both", "scan-16-0-both", "scan-17-0-both"):
            print(key, stats["cross_words"], stats["team_words"], sorted(vm.sites))
    for kind, group in groups.items():
        print(kind, dict(group))
    print("total", dict(counts), flush=True)
    if previous:
        check(
            groups["fixture"]["different"] and groups["scan"]["different"],
            "missing historical witnesses",
        )
    vm.locations(previous)
    return base


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true", help="reject altered traces")
    ap.add_argument(
        "--quick",
        action="store_true",
        help="skip the 3456 synthetic roster combinations",
    )
    ap.add_argument("--originals-only", action="store_true")
    ap.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="early Weak clone and packed scans",
    )
    ap.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="require the original handoff and scalar scans",
    )
    a = ap.parse_args()
    paths = a.previous + a.player
    if not __debug__:
        ap.error("requires Python assertions; do not use -O")
    if (a.originals_only and paths) or (not a.originals_only and not a.player):
        ap.error("supply --player or use --originals-only without images")
    tags = players(paths)
    rows = list(cases(a.quick))
    kinds = Counter(r["kind"] for r in rows)
    check(
        kinds == Counter(fixture=20, rows=0 if a.quick else 3456, scan=231),
        ("inputs", kinds),
    )
    names = {str(r["name"]) for r in rows}
    check(
        len(names) == len(rows) and {"self_missing", "scan-16-0-both"} <= names,
        "missing or duplicate cases",
    )
    print("quick" if a.quick else "full", dict(kinds))
    # Every invocation requires all five originals. Target libraries never supply truth.
    ref = run("linux", None, False, rows, None, a.negative)
    gc.collect()
    for tag in ("windows", "android", "mac_x86", "mac_arm"):
        run(tag, None, False, rows, ref, a.negative)
        gc.collect()
    for path in paths:
        run(tags[path], path, path in a.previous, rows, ref, a.negative)
        gc.collect()
    print(
        f"PASS {len(rows)} per image, originals={len(ORIGINALS)} players={len(a.player)} historical_controls={len(a.previous)}"
    )


if __name__ == "__main__":
    main()
