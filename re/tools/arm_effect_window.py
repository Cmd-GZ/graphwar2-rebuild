#!/usr/bin/env python3
"""Track Android EffectInfo ownership from Tick or replay to the module lookup.

Use an offline ArmRoom, a supplied socket descriptor and a synthetic recv.
All byte replacements are confined to disposable guest memory. No phone, file
recording, real socket or scheduler experiment. Only observed edges are counted.
"""

import argparse
import gc
import hashlib
import struct
from collections import Counter
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from crossarch_emu import SO_ANDROID, STACK, STACK_SZ, TRAP, a64c as r
from effect_ingress import inputs, HIGH, MASK, ROWS
from history_recording_pair import ArmRoom
from linux_oracle import LinuxOracle
from player_machine import player_elf_machines

MD = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
OPTS = ((24, 28, 8, 16, 32), (8, 16, 24, 28, 32), (8, 16, 32, 24, 28))
PC, LR, SP = r.UC_ARM64_REG_PC, r.UC_ARM64_REG_X30, r.UC_ARM64_REG_SP


def verify_loads(data, pcs, order, *, reference=False):
    """Require exactly three adjacent loads, never a call, store or writeback."""
    assert order in OPTS and len(pcs) == 3
    start = pcs[0]
    assert pcs == (start, start + 4, start + 8)
    code = list(MD.disasm(data, start))
    assert len(code) == 3 and len(data) == 12
    # Group by access shape. In particular, two d-register loads and one
    # q-register load report the same two offsets to the guest observer.
    targets = {}
    for insn, off in zip(code, [o for o in order if o in (8, 24, 32)], strict=True):
        op, gap, addr = insn.op_str.partition(", [")
        assert gap and addr == "x19, " + {8: "#8", 24: "#0x18", 32: "#0x20"}[off] + "]"
        targets[off] = insn.mnemonic, op
    assert targets[8] in (("ldp", "d8, d9"), ("ldur", "q0"))
    assert targets[24][0] == "ldp" and targets[32][0] == "ldrb"
    lanes = (targets[24][1], targets[32][1])
    if reference:
        assert order == OPTS[0] and targets[8] == ("ldur", "q0")
        assert lanes == ("w22, w20", "w23")
    elif targets[8][0] == "ldur":
        assert order == OPTS[0]
    assert lanes in {
        ("w22, w20", "w23"),
        ("w20, w22", "w24"),
        ("w20, w22", "w25"),
        ("w23, w22", "w20"),
        ("w20, w24", "w22"),
    }


def verify_edge(machine, ret, dest):
    site = ret - 4
    delta = dest - site
    assert -(1 << 27) <= delta < 1 << 27 and delta % 4 == 0
    assert machine.u32(site) == 0x94000000 | ((delta // 4) & 0x3FFFFFF)
    return site


def separate(a, b):
    assert abs(a - b) >= 72, ("overlapping events", hex(a), hex(b))


def frames():
    cases = [row for batch in inputs()[1] for row in batch if len(row[1]) == 33]
    assert len(cases) == 6
    a, b = cases[0][1], cases[3][1]
    assert a[:8] == b[:8] == struct.pack("<Q", HIGH + 44)
    assert all(
        a[o : o + n] != b[o : o + n]
        for o, n in ((8, 8), (16, 8), (24, 4), (28, 4), (32, 1))
    )
    return cases


def split_payload(first, second, order, done):
    """Keep whole register groups loaded before replacing the guest input."""
    assert order in OPTS and done in (1, 2, 3)
    assert len(first) == len(second) == 33 and first[:8] == second[:8]
    groups = [i for i in order if i in (8, 24, 32)]
    kept = groups[:done]
    return b"".join(
        (first if lo in kept else second)[lo:hi]
        for lo, hi in ((0, 8), (8, 24), (24, 32), (32, 33))
    )


class Busy(Exception):
    """Stop at the panic entry without invoking the panic runtime."""


class Window(ArmRoom):
    id_first = False

    def x(self, i):
        return self.uc.reg_read(r.UC_ARM64_REG_X0 + i)

    def _do_import(self, name):
        if name == "recv":
            assert self.route == "tick" and self.x(0) == 42 and not self.active
            assert self.u32(self.stream - 8) == 1 and self.rq(self.c + 16) == MASK
            assert self.x(3) in (0, 2)
            self.reads.append((self.x(2), self.x(3)))
            if not self.wire:
                self.wr(TRAP + 0x8000, struct.pack("<I", 11))
                return MASK
            data = self.wire[: self.x(2)]
            self.wr(self.x(1), data)
            if not self.x(3):
                self.wire = self.wire[len(data) :]
            return len(data)
        return super()._do_import(name)

    def prep(self):
        self.open_client()
        if self.reference:
            self.add, self.read, self.clone = 0x3D7A40, 0x45C51C, 0x3EE82C
            self.process, self.inject, self.panic = 0x3D9E1C, 0x3D8D9C, 0x836C70
        else:
            self.add = self.pick("::GraphwarEventQueue>::add_event")
            self.panic = self.pick("core::cell::panic_already_borrowed")
            self.process = self.pick("::GraphwarReplayPlayer>::process")
            self.inject = self.pick("::GraphwarReplayPlayer>::inject_events")
            [self.read] = [
                p
                for p, n in self.names
                if "GraphwarStreamBuffer" in n
                and (
                    n.endswith("::read_event")
                    or n.endswith("::read_event::<std::net::tcp::TcpStream>")
                )
            ]
            [self.clone] = [
                p
                for p, n in self.names
                if n.endswith("::GraphwarEvent as core::clone::Clone>::clone")
            ]
        subs = sorted(
            (self.u32(v), self.rq(b), self.rq(self.rq(v + 8)))
            for b in LinuxOracle.buckets(self, self.handler + 8, 56)
            for v in LinuxOracle.buckets(self, b + 8, 24)
        )
        order = [(row["name"], t) for row in ROWS for t, _ in row["subscriptions"]]
        assert [i for i, _, _ in subs] == list(range(1, 70))
        assert [t for _, t, _ in subs] == [t for _, t in order]

        def owner(name):
            [p] = {
                p for (_, _, p), (k, _) in zip(subs, order, strict=True) if k == name
            }
            return p

        self.c = owner("GraphwarClientConnectionHandler")
        self.ef = owner("GraphwarEffectManager")
        self.reg = self.rq(self.modules)
        self.stream = self.rq(self.c + 24 + 48) + 24
        assert self.u32(self.stream) == 0xFFFFFFFF
        self.tick = self.alloc(72)
        self.wr(self.tick, struct.pack("<QI", HIGH, 1))
        self.expected = {}
        self.active = self.pending = False
        self.route = None
        self.trace = {}
        self.count = Counter()
        self.reads = []
        self.uc.hook_add(UC_HOOK_CODE, self.observe)
        self.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.access)
        self.uc.ctl_flush_tb()

    def observe(self, u, pc, *_):
        if self.active:
            if pc == self.cut_pc:
                # Before the next instruction, after all lanes of the last load.
                prefix = tuple(dict.fromkeys(site for _, site in self.loads[1:]))
                assert prefix == tuple(range(pc - self.replace * 4, pc, 4))
                assert self.registry_pc is None and self.rd(self.ptr, 33) == self.raw
                self.wr(self.ptr + 8, self.alt[8:])
                assert self.rd(self.ptr, 33) == self.alt
                self.cut_pc = None
            if pc == self.panic:
                assert self.replace == "busy"
                first, order = self.verify_prefix()
                # Conflict stops before any shared return-path tag reload.
                assert len(self.loads) == 6 and self.trace["tick"][:-1] == (
                    self.producer,
                    self.site,
                    self.scratch - self.sp,
                    self.ptr - self.sp,
                    first,
                    self.registry_pc,
                    order,
                ), "conflict prefix"
                assert self.borrow == [(self.reg + 16, 1), (self.reg + 16, 0)]
                assert self.rq(self.ef + 16) == 1 and self.rq(self.queue + 16) == 0
                assert self.table() == self.expected
                self.check_queue()
                raise Busy
            if pc == self.ret:
                self.active = False
                self.finish()
            elif self.registry_pc is None:
                self.before.append(pc)
            return
        if pc == self.read and self.route == "tick":
            if not self.wire:
                return
            out = self.x(8) if self.x(0) == self.stream else self.x(0)
            assert self.stream in (self.x(0), self.x(1))
            self.origin(out, self.read)
        if pc == self.clone and self.route != "tick":
            assert self.x(1) == self.source and self.rd(self.source, 33) == self.raw
            self.origin(self.x(0), self.clone)
        if self.pending and pc == self.completed:
            assert self.rd(self.scratch, 33) == self.raw
            self.produced = True
        if pc != self.remote:
            return
        assert self.produced and self.pending
        self.pending = False
        self.active = True
        self.ret = u.reg_read(LR)
        self.site = verify_edge(self, self.ret, pc)
        self.ptr, self.weak = self.x(0), self.x(2)
        self.sp = u.reg_read(SP)
        assert STACK <= self.sp <= self.ptr and self.ptr + 72 <= STACK + STACK_SZ
        assert self.rd(self.ptr, 33) == self.raw
        assert self.rq(self.weak) == self.reg and self.rq(self.x(1)) == self.queue
        if self.route == "tick":
            assert self.x(1) == self.c + 80 and self.weak == self.c + 88
            assert self.u32(self.stream - 8) == 1 and self.rq(self.c + 16) == MASK
            assert self.rd(self.scratch, 33) == self.raw
            separate(self.ptr, self.scratch)
            self.source = self.scratch
        else:
            assert self.x(1) == self.client and self.rq(self.c + 16) == 0
        separate(self.ptr, self.source)
        assert (
            self.rq(self.ef + 16)
            == self.rq(self.queue + 16)
            == self.rq(self.reg + 16)
            == 0
        )
        self.loads, self.before, self.borrow = [], [pc], []
        self.registry_pc = None
        self.want = self.raw
        self.cut_pc = None
        # The persistent EventInfo is always distinct. Some compilers pass
        # the temporary clone straight on as the dispatch argument.
        if self.replace == "busy":
            self.wq(self.ef + 16, 1)
        elif isinstance(self.replace, int):
            _, _, _, _, first, _, order, _ = self.trace[self.route]
            self.want = split_payload(self.raw, self.alt, order, self.replace)
            self.cut_pc = first + 4 * self.replace
        elif self.replace:
            addr = {"old": self.source, "live": self.ptr, "clone": self.scratch}[
                self.replace
            ]
            assert self.rd(addr, 33) == self.raw
            if self.ptr != addr:
                separate(self.ptr, addr)
            self.wr(addr + 8, self.alt[8:])
            if addr == self.ptr:
                self.want = self.alt
            assert self.rd(self.ptr, 33) == self.want
        self.next_table = self.expected.copy()
        self.next_table[int.from_bytes(self.want[24:28], "little")] = (
            self.want[8:24] + self.want[28:33]
        )

    def origin(self, p, target):
        assert not self.pending and STACK <= p <= STACK + STACK_SZ - 72
        self.completed = self.uc.reg_read(LR)
        self.producer = verify_edge(self, self.completed, target)
        self.pending = True
        self.produced = False
        self.scratch = p

    def access(self, u, op, p, n, v, _):
        if not self.active:
            return
        read = op == UC_MEM_READ
        # Before the first weak lookup the dispatcher may save registers
        # and locals below its entry SP, never into the caller's event.
        if self.registry_pc is None and not read:
            assert STACK <= p < p + n <= self.sp
        if self.ptr < p + n and p < self.ptr + 72:
            assert read, "write to live event"
            off = p - self.ptr
            assert n == {0: 8, 8: 8, 16: 8, 24: 4, 28: 4, 32: 1}[off]
            self.loads.append((off, u.reg_read(PC)))
            assert self.rd(p, n) == self.want[off : off + n]
        if p == self.weak:
            assert read and n == 8 and self.registry_pc is None and len(self.loads) == 6
            self.registry_pc = u.reg_read(PC)
        if p in (self.reg + 16, self.ef + 16, self.queue + 16):
            assert self.registry_pc is not None and n == 8
            if not read:
                self.borrow.append((p, v & MASK))
                if p == self.ef + 16 and v & MASK == MASK:
                    assert self.table() == self.expected
                if p == self.queue + 16:
                    assert self.table() == self.next_table
                    if v == 0:
                        self.expected_queue.append(self.want)
                    self.check_queue()

    def check_queue(self):
        # The second frame in one Tick still has the first notification pending.
        cap, buf, head, count = struct.unpack("<4Q", self.rd(self.queue + 24, 32))
        assert count == len(self.expected_queue) <= cap and (not count or head < cap)
        for i, event in enumerate(self.expected_queue):
            q = buf + ((head + i) % cap) * 72
            separate(q, self.ptr)
            assert self.rd(q, 33) == event

    def table(self):
        base = self.ef + 48
        observed = {
            self.u32(b): self.rd(b + 8, 21) for b in LinuxOracle.buckets(self, base, 32)
        }
        assert self.rq(base + 24) == len(observed)
        return observed

    def verify_prefix(self):
        assert self.registry_pc is not None and self.registry_pc == self.before[-1]
        assert self.loads[0][0] == 0 and [o for o, _ in self.loads[6:]] in ([], [0])
        order = tuple(off for off, _ in self.loads[1:6])
        pcs = tuple(dict.fromkeys(pc for _, pc in self.loads[1:6]))
        verify_loads(self.rd(pcs[0], 12), pcs, order, reference=self.reference)
        # A paired or 128-bit load yields two callbacks at the same PC.
        pairs = {16: 8, 28: 24}
        loads = dict(self.loads[1:6])
        assert all(loads[hi] == loads[lo] for hi, lo in pairs.items()), (
            "instruction grouping"
        )
        k = self.before.index(pcs[0])
        assert self.loads[0][1] in self.before[:k], "tag outside prolog"
        assert tuple(self.before[k : k + 3]) == pcs
        assert self.before[:k] == list(range(self.remote, self.remote + 4 * k, 4))
        prolog = [
            ins.mnemonic for ins in MD.disasm(self.rd(self.remote, k * 4), self.remote)
        ]
        assert len(prolog) == k and prolog[-1] == "br"
        assert set(prolog) <= {
            "sub",
            "str",
            "stp",
            "add",
            "ldr",
            "mov",
            "eor",
            "cmp",
            "csel",
            "b.hi",
            "adrp",
            "adr",
            "ldrh",
            "movk",
            "br",
        }
        assert prolog.count("br") == 1
        return pcs[0], order

    def finish(self):
        assert self.cut_pc is None
        if isinstance(self.replace, int):
            assert self.rd(self.ptr, 33) == self.alt
        first, order = self.verify_prefix()
        assert self.borrow == [
            (self.reg + 16, 1),
            (self.reg + 16, 0),
            (self.ef + 16, MASK),
            (self.queue + 16, MASK),
            (self.queue + 16, 0),
            (self.ef + 16, 0),
        ]
        assert self.table() == self.next_table
        self.check_queue()
        self.expected = self.next_table
        data = (
            self.producer,
            self.site,
            self.scratch - self.sp,
            self.ptr - self.sp,
            first,
            self.registry_pc,
            order,
            len(self.loads) - 6,
        )
        assert self.trace.setdefault(self.route, data) == data
        self.count[self.route, self.replace] += 1
        self.seen.append((self.scratch, self.ptr))
        if self.follow:
            self.raw, self.follow = self.follow, None

    def run_one(self, route, pair, replace=None, alt=None, follow=None):
        wire, self.raw = pair
        self.route, self.replace, self.alt = route, replace, alt
        self.seen, self.follow = [], None
        self.expected_queue = []
        before = self.count[route, replace]
        if route == "tick":
            self.wr(self.stream, struct.pack("<I", 42))
            self.reads.clear()
            self.wire = struct.pack(">H", len(wire)) + wire
            n = len(self.wire)
            expected = [(2, 2), (n, 2), (n, 0)]
            if follow:
                next_wire, self.follow = follow
                size = len(next_wire) + 2
                expected += [(2, 2), (size, 2), (size, 0)]
                self.wire += struct.pack(">H", size - 2) + next_wire
            # Queue a concrete Tick. Its normal subscription invokes tick()
            # and the stream decoder; only the recv syscall is simulated.
            self.wq(self.queue + 16, MASK)
            self.invoke(self.add, self.queue + 24, self.tick)
            self.wq(self.queue + 16, 0)
            self.invoke(self.pump, self.handler)
            assert not self.wire and self.reads == [*expected, (2, 2)]
            assert self.u32(self.stream - 8) == 0
        else:
            self.source = self.alloc(80)
            self.wr(self.source, self.raw.ljust(80, b"\0"))
            player = self.alloc(96)
            self.wr(
                player,
                struct.pack("<12Q", 0, 0, 1, self.source, 1, 0, 4, 0, 0, 4, 0, 0),
            )
            if route == "inject":
                self.invoke(self.inject, player, 0, 1, self.client)
            else:
                self.invoke(self.process, player, self.client)
                self.invoke(self.pump, self.handler)
            assert self.rq(player) == 1 and self.rq(player + 8) == 0
        assert self.count[route, replace] == before + 1 + bool(follow)
        assert not (self.active or self.pending or self.follow)
        if follow:
            assert len(self.seen) == 2 and self.seen[0] == self.seen[1]
        assert (
            self.rq(self.c + 16)
            == self.rq(self.queue + 48)
            == self.rq(self.queue + 16)
            == 0
        )
        assert self.table() == self.expected

    def run(self, cutpoints=False):
        self.prep()
        seq = frames()
        for route in ("process", "inject", "tick"):
            for pair in seq:
                self.run_one(route, pair)
            for replace in ("old", "live"):
                self.run_one(route, seq[0], replace, seq[3][1])
            if route == "tick":
                self.run_one(route, seq[0], follow=seq[3])
            else:
                self.run_one(route, seq[0], "clone", seq[3][1])
            if cutpoints:
                for done in (1, 2, 3):
                    self.run_one(route, seq[0], done, seq[3][1])
                    assert self.count[route, done] == 1
        assert len(set(t[4:] for t in self.trace.values())) == 1
        assert sum(self.count.values()) == (37 if cutpoints else 28)
        # The guest never returns from this injected conflict. Use it last.
        try:
            self.run_one("tick", seq[0], "busy")
        except Busy:
            pass
        else:
            raise AssertionError("manager conflict missing")
        if self.reference:
            assert self.trace == {
                "process": (0x3D9FA4, 0x3D9FEC, 8, 80, 0x3E7DF0, 0x4A233C, OPTS[0], 0),
                "inject": (0x3D8E9C, 0x3D8EE8, 40, 112, 0x3E7DF0, 0x4A233C, OPTS[0], 0),
                "tick": (0x48B61C, 0x48B664, 8, 80, 0x3E7DF0, 0x4A233C, OPTS[0], 0),
            }, self.trace
        else:
            assert (self.trace["tick"][6] == OPTS[0]) == self.id_first, self.trace
        for route in ("process", "inject"):
            scratch, arg = self.trace[route][2:4]
            if scratch != arg:
                separate(scratch, arg)
        return self.trace


def negative():
    code = Window(None).rd(0x3E7DF0, 12)
    good = (0, 4, 8)
    verify_loads(code, good, OPTS[0], reference=True)
    separate(0, 72)
    cases = [
        (verify_loads, code, (0, 8, 12), OPTS[0]),
        (verify_loads, code, good, OPTS[1]),
        (
            verify_loads,
            code[:4] + struct.pack("<I", 0x94000000) + code[8:],
            good,
            OPTS[0],
        ),
        (
            verify_loads,
            code[:4] + struct.pack("<I", 0x3C808260) + code[8:],
            good,
            OPTS[0],
        ),
        (separate, 0, 71),
        (separate, 72, 72),
    ]
    for check, *args in cases:
        try:
            check(*args)
        except AssertionError:
            continue
        raise AssertionError("accepted altered load window or overlap")
    print(f"rejected {len(cases)} altered windows")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", action="append", type=Path, default=[])
    parser.add_argument(
        "--id-first",
        action="append",
        type=Path,
        default=[],
        help="control build reading the two u32s before the coordinates",
    )
    parser.add_argument("--negative", action="store_true")
    parser.add_argument(
        "--cutpoints",
        action="store_true",
        help="replace the live payload after each full load, on all three routes",
    )
    opts = parser.parse_args()
    if not __debug__:
        raise SystemExit("checks require assertions")
    machines = player_elf_machines(opts.player, opts.id_first)
    assert all(machine == 183 for machine in machines.values()), (
        "expected Android arm64"
    )
    if opts.negative:
        negative()
    seen = set()
    for path in [None, *opts.player, *opts.id_first]:
        vm = Window(path)
        vm.id_first = path in opts.id_first
        digest = hashlib.sha256(vm.data).hexdigest()
        assert digest not in seen and vm.data == (path or Path(SO_ANDROID)).read_bytes()
        seen.add(digest)
        traces = vm.run(opts.cutpoints)
        for route, (
            producer,
            site,
            scratch,
            arg,
            load,
            weak,
            order,
            tail,
        ) in traces.items():
            print(
                digest,
                route,
                hex(producer),
                hex(site),
                scratch,
                arg,
                hex(load),
                hex(weak),
                ",".join(map(str, order)),
                tail,
                sep="\t",
                flush=True,
            )
        del vm
        gc.collect()
    if opts.cutpoints:
        print(f"{len(seen)} image(s): each 3 boundaries × 3 routes checked separately")
    print(
        f"{len(seen)} image(s): each 20 ordinary deliveries, 8 substitutions, 1 forced borrow conflict"
    )


if __name__ == "__main__":
    main()
