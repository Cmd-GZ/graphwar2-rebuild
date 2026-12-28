#!/usr/bin/env python3
"""Check remote FunctionInfo/Active lifetimes in actual replay-client code.

Use --check for all five 2.0.60 originals, --player for a symbolized release
ELF, and --previous for the old whole-payload binding (raw dropped first).
Each guest uses its own decoder, 22 modules, queue and history subscriber.
Only synthetic UTF-8 inputs and the single-threaded offline oracles are used.
"""

import argparse
import gc
import json
from pathlib import Path
from struct import pack, unpack

from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    arm64_const as arm,
    x86_const as x,
)

from client_subscriptions import ROWS
from crossarch_emu import MAGIC
from linux_oracle import LinuxOracle
from macos_symbols import Mach, slices
from name_rank_dispatch import HIGH, MASK, Room
from player_machine import player_elf_machines, rustc_196
from player_owner_ingress import Client, Darwin
from windows_name_rank import WindowsTrace

MODULE = ("graphwar_function_manager", "GraphwarFunctionManager")
SETTERS = ("set_function", "set_function_active_tick")
SID, PID, OTHER = 210, 120, 999
INPUTS = {
    "linux": (0x3E40BE, 0x3E40DF),
    "android": (0x3E819C, 0x3E81B0),
    "windows": (0x19C86D, 0x19C88C),
    "x86_64": (0x18E535, 0x18E556),
    "arm64": (0x93350, 0x93364),
}


def windows_setup(g):
    """Single-threaded TLS and fixed seeds for the Windows parser, as in gdext_registration."""

    def begin(p, flags, out, ctx):
        assert not flags and not ctx
        g.wr(out, pack("<I", int(not g.rq(p))))
        return 1

    def end(p, flags, ctx, _):
        assert not flags and not ctx
        g.wq(p, 2)
        return 1

    keys = {}

    def tls_alloc(*args):
        k = len(keys) + 1
        keys[k] = 0
        return k

    def tls_put(k, v, *args):
        assert k in keys
        keys[k] = v
        return 1

    def seed(p, n, *args):
        assert n == 16
        g.wr(p, bytes(range(n)))
        return 1

    def heap(h, flags, n, *args):
        assert h == 77 and flags in (0, 8)
        return g.alloc(n)

    funcs = {
        "GetProcessHeap": lambda *_: 77,
        "HeapAlloc": heap,
        "ProcessPrng": seed,
        "TlsAlloc": tls_alloc,
        "TlsGetValue": lambda k, *_: keys[k],
        "TlsSetValue": tls_put,
        "InitOnceBeginInitialize": begin,
        "InitOnceComplete": end,
    }
    for _, name, slot in g.pe.imports():
        if name in funcs:
            p = g.alloc(16)
            g.wq(g.pe.image_base + slot, p)
            g.hook(p, funcs[name])


class Trace(Client):
    def start(self):
        guest, g = self.guest, self.m
        guest.open()
        c = self.client = guest.client if self.apple else g.client
        self.registry = g.rq(c + 64)
        self.q = g.rq(c)
        if self.apple:
            self.arch = guest.image.arch
            self.decoder = guest.image.one(
                "<graphwarrust::graphwar_event::GraphwarEvent>::deserialize"
            )
            self.set, self.act = [
                guest.image.one("<graphwarrust::" + "::".join(MODULE) + ">::" + m)
                for m in SETTERS
            ]
            free = guest.image.one("__rustc::__rust_dealloc")
            guest.show()
        elif self.base:
            self.arch = "windows"
            windows_setup(g)
            self.decoder = g.method(
                ("graphwar_event", "GraphwarEvent"), "deserialize", 0x1A78C0
            )
            self.set, self.act = [
                g.method(MODULE, m, p) for m, p in zip(SETTERS, (0xD8BE0, 0xD9850))
            ]
        else:
            self.arch = guest.arch
            self.decoder = g.decoder
            if guest.path:
                self.set, self.act = [
                    g.pick("::GraphwarFunctionManager>::" + m) for m in SETTERS
                ]
            else:
                self.set, self.act = (
                    (0x488A9C, 0x4895EC)
                    if self.arch == "android"
                    else (0x455E30, 0x456B80)
                )
            free = (
                next(p for p, n in g.names if n == "__rustc::__rust_dealloc")
                if guest.path or self.arch == "linux"
                else 0x4D93F4
            )
        self.arm = self.arch in ("android", "arm64")
        self.arg = (
            [arm.UC_ARM64_REG_X0 + i for i in range(6)]
            if self.arm
            else (
                g.ARGS
                if self.base
                else [
                    x.UC_X86_REG_RDI,
                    x.UC_X86_REG_RSI,
                    x.UC_X86_REG_RDX,
                    x.UC_X86_REG_RCX,
                    x.UC_X86_REG_R8,
                    x.UC_X86_REG_R9,
                ]
            )
        )
        names = {}
        subs = sorted(
            (self.u32(v), g.rq(b), g.rq(g.rq(v + 8)), g.rq(g.rq(v + 16) + 32))
            for b in LinuxOracle.buckets(g, c + 16, 56)
            for v in LinuxOracle.buckets(g, b + 8, 24)
        )
        order = [(r["name"], tag) for r in ROWS for tag, _ in r["subscriptions"]]
        assert [i for i, *_ in subs] == list(range(1, 70))
        assert [t for _, t, _, _ in subs] == [t for _, t in order] and not any(
            t == 36 for _, t in order
        )
        for (name, _), (_, _, p, _) in zip(order, subs):
            assert names.setdefault(name, p) == p
        [(self.history, self.listener)] = [
            (p, pc) for _, tag, p, pc in subs if tag == 35
        ]
        assert self.history == names["FunctionHistoryRecorder"]
        self.clock = names["GraphwarTickHandler"]
        self.slots = {
            g.rq(v + 16): v + 16 for v in LinuxOracle.buckets(g, self.registry + 24, 32)
        }
        assert len(self.slots) == 22 and self.clock in self.slots
        self.watch = False
        self.fm = None
        self.pumping = False
        self.sites = {}
        # Guest allocators are monotonic, so the same address cannot denote a later allocation.
        self.live = {}
        self.total = 0
        self.committed = 0
        self.pending = []
        self.history_rows = []
        self.rejected = 0
        for key, pc in (
            ("set", self.set),
            ("activate", self.act),
            ("add", guest.add),
            ("listen", self.listener),
        ):
            g.uc.hook_add(UC_HOOK_CODE, self.hit, key, begin=pc, end=pc)
        if self.arch == "linux":
            prev = g.hooks[free]
            g.hooks[free] = lambda u: self.drop(u) or prev(u)
        elif self.base:
            # The existing WindowsRoom free observer fires before the allocator stub returns.
            class Track(set):
                def add(trk, addr):
                    self.drop(g.uc)
                    super().add(addr)

            g.frees = Track(g.frees)
        else:
            g.uc.hook_add(UC_HOOK_CODE, self.drop, begin=free, end=free)
        g.uc.ctl_flush_tb()

    def decode(self, name, **fields):
        data = json.dumps(
            {name: fields}, ensure_ascii=False, separators=(",", ":")
        ).encode()
        g = self.m
        addr = g.alloc(len(data))
        g.wr(addr, data)
        if self.arch == "android":
            g.call(
                self.decoder, (addr, len(data)), sret=self.event, max_steps=1_000_000
            )
            assert g.uc.reg_read(self.pc) == MAGIC
        elif self.arch == "arm64":
            g.uc.reg_write(arm.UC_ARM64_REG_X8, self.event)
            g.invoke(self.decoder, addr, len(data))
        else:
            g.invoke(self.decoder, self.event, addr, len(data))

    def ret(self, u):
        return (
            u.reg_read(arm.UC_ARM64_REG_LR)
            if self.arm
            else self.m.rq(u.reg_read(x.UC_X86_REG_RSP))
        ) - self.base

    def text(self, p):
        cap, ptr, n = unpack("<QQQ", self.m.rd(p, 24))
        if cap == self.none:
            return None, None
        assert ptr and 0 <= n <= cap < 1024
        return (self.m.rd(ptr, n).decode() if n else "", ptr)

    def record(self, p):
        raw, r = self.text(p)
        corrected, c = self.text(p + 24)
        assert raw is not None
        return (raw, corrected), (r, c)

    def payload(self, p):
        t = self.m.rq(p) - HIGH
        if t == 36:
            return ((36, self.u32(p + 8), self.u32(p + 12)), ())
        assert t == 35
        names, ptrs = self.record(p + 8)
        return ((35, self.u32(p + 56), *names), ptrs)

    def check_table(self):
        g = self.m
        slots = list(LinuxOracle.buckets(g, self.table, 120))
        if not self.row:
            assert not slots
            return {}
        [p] = slots
        assert self.u32(p) == SID
        names, ptrs = self.record(p + 32)
        assert g.rq(p + 80) == self.none
        present, updated, fired, tick = unpack("<4I", g.rd(p + 104, 16))
        assert present == 1 and fired in (0, 1)
        assert (*names, updated, tick if fired else None) == self.row, (
            names,
            self.row,
            updated,
            fired,
            tick,
        )
        items = {
            key: ptr
            for key, ptr, value in zip(("raw", "correction"), ptrs, names)
            if value
        }
        if g.rq(p + 8):
            items["tokens"] = g.rq(p + 16)
        return items

    def mark(self, op, pc):
        self.steps.append(op)
        self.sites.setdefault(op, set()).add(pc)

    def drop(self, u, *_):
        if not self.watch:
            return
        p = u.reg_read(self.arg[0])
        if p in self.live:
            op = self.live.pop(p)
            self.mark(op, self.ret(u))
            if op.startswith("old."):
                self.check_table()
        elif p in self.retired:
            raise AssertionError("observed a second free of the same allocation")
        else:
            return
        self.retired.add(p)

    def watch_words(self, u, op, p, n, v, key):
        if not self.watch:
            return
        if self.pumping:
            if key == "history":
                g = self.m
                assert (
                    n == 8
                    and p == self.history + 40
                    and v == self.committed + 1 == g.rq(p) + 1
                )
                assert g.rq(self.history + 16) == MASK and g.rq(self.q + 16) == 0
                item = g.rq(self.history + 32) + (v - 1) * 32
                value, buf = self.text(item)
                assert (
                    value,
                    self.u32(item + 24),
                    self.u32(item + 28),
                ) == self.history_rows[v - 1]
                if value:
                    assert (
                        buf not in self.live
                        and buf not in self.retired
                        and buf not in self.saved.values()
                    )
                self.committed += 1
                self.mark("append", u.reg_read(self.pc) - self.base)
            if key == "len":
                self.remaining -= 1
                assert n == 8 and p == self.q + 48 and v == self.remaining
            return
        assert key != "history"
        loc = u.reg_read(self.pc) - self.base
        if key == "input":
            for off in (
                (0, 8, 16, 24, 32, 40, 48, 56) if self.current[0] == 35 else (0, 8, 12)
            ):
                if p <= self.event + off < p + n:
                    self.mark(off, loc)
        elif key == "lookup":
            self.mark("lookup", loc)
        elif key == "len":
            assert n == 8 and p == self.q + 48 and v == len(self.pending) + 1
            self.mark("length", loc)
        else:
            rc = self.fm if key == "fm" else self.q
            assert n == 8 and p - rc in (0, 16)
            step = {
                (0, 2): "take",
                (0, 1): "drop",
                (16, MASK): "lock",
                (16, 0): "give",
            }[p - rc, v & MASK]
            self.mark(key + "." + step, loc)

    def hook_words(self):
        g = self.m
        reads = [("input", self.event, 72), ("lookup", self.slots[self.fm], 8)]
        for key, p, n in reads:
            g.uc.hook_add(
                UC_HOOK_MEM_READ, self.watch_words, key, begin=p, end=p + n - 1
            )
        for key, p, n in [
            ("fm", self.fm, 24),
            ("queue", self.q + 16, 8),
            ("len", self.q + 48, 8),
            ("history", self.history + 40, 8),
        ]:
            g.uc.hook_add(
                UC_HOOK_MEM_WRITE, self.watch_words, key, begin=p, end=p + n - 1
            )
        g.uc.ctl_flush_tb()

    def hit(self, u, pc, n, key):
        g = self.m
        args = [u.reg_read(r) for r in self.arg]
        if self.base:
            args.extend(unpack("<QQ", g.rd(u.reg_read(x.UC_X86_REG_RSP) + 40, 16)))
        # The preparatory missing-owner activation has no queue effect. Its actual
        # receiver identifies the otherwise unsubscribed manager in the registry.
        if key == "activate" and self.fm is None:
            self.fm = args[0] - 24
            assert (
                self.fm in self.slots
                and g.rq(self.fm + 24) == self.fm
                and g.rq(self.fm + 32) == self.q
            )
            self.table = g.rq(self.fm + 48) + (32 if self.apple else 24)
            return
        if not self.watch:
            return
        self.mark(key, self.ret(u))
        name, k, *fields = self.current
        if key in ("set", "activate"):
            assert (
                args[0] == self.fm + 24
                and args[1] & 0xFFFFFFFF == k
                and g.rq(self.fm + 16) == MASK
            )
            if key == "set":
                raw, c = fields
                assert name == 35 and tuple(args[2:4]) == (
                    self.incoming[0],
                    len(raw.encode()),
                )
                if c is None:
                    assert args[4] == 0
                else:
                    assert tuple(args[4:6]) == (self.incoming[1], len(c.encode()))
            else:
                assert name == 36 and args[2] & 1 and args[3] & 0xFFFFFFFF == fields[0]
        elif key == "add":
            assert self.pending_item is None
            assert (
                args[0] == self.q + 24
                and g.rq(self.q + 16) == g.rq(self.fm + 16) == MASK
            )
            msg, ptrs = self.payload(args[1])
            assert msg == self.current
            assert (
                g.rq(self.clock) == self.clock_n + (name == 35)
                and g.rq(self.clock + 16) == 0
            )
            owned = self.check_table()
            if name == 35:
                for p in owned.values():
                    assert p not in self.live and p not in self.retired
                self.reserve(ptrs, fields, "queued", set(owned.values()))
            self.pending_item = msg, ptrs
            self.total += 1
        else:
            assert key == "listen" and g.rq(self.q + 16) == 0
            assert g.rq(args[0]) == self.history and self.payload(
                args[1]
            ) == self.waiting.pop(0)
            self.check_table()

    def reserve(self, ptrs, names, kind, extra=()):
        for p, name, value in zip(ptrs, ("raw", "correction"), names):
            if value:
                assert p not in self.live and p not in self.retired and p not in extra
                self.live[p] = kind + "." + name

    def released(self):
        g = self.m
        assert (
            g.rq(self.fm) == 1
            and g.rq(self.q) == 24
            and g.rq(self.clock) == self.clock_n
        )
        assert (
            g.rq(self.fm + 16)
            == g.rq(self.q + 16)
            == g.rq(self.clock + 16)
            == g.rq(self.history + 16)
            == 0
        )
        assert self.queued() == self.pending
        assert self.check_table() == self.saved
        h = self.history + 24
        assert g.rq(h + 16) == len(self.history_rows)
        for i, expected in enumerate(self.history_rows):
            p = g.rq(h + 8) + i * 32
            assert (self.text(p)[0], self.u32(p + 24), self.u32(p + 28)) == expected
            if expected[0]:
                assert g.rq(p + 8) not in self.retired and g.rq(p + 8) not in self.live

    def step(self, tick, current):
        g = self.m
        self.current = current
        tag, k, *fields = current
        g.wr(self.clock + 88, pack("<I", tick))
        if tag == 35:
            self.decode(
                "FunctionInfo",
                owner_id=k,
                function=fields[0],
                corrected_function=fields[1],
            )
        else:
            self.decode("FunctionActive", owner_id=k, active_tick=fields[0])
        msg, self.incoming = self.payload(self.event)
        assert msg == current
        self.reserve(self.incoming, fields, "input")
        expected = ["lookup", "fm.take", "fm.lock", "set" if tag == 35 else "activate"]
        # 1.98 Mac and 1.99 player getters reload the same slot after Rc::clone.
        if self.twice:
            expected.insert(2, "lookup")
        if tag == 35:
            assert k == SID
            self.row = (*fields, tick, None)
            for name in ("tokens", "raw", "correction"):
                if name in self.saved:
                    ptr = self.saved[name]
                    assert ptr not in self.live and ptr not in self.retired
                    self.live[ptr] = "old." + name
                    expected.append("old." + name)
        emit = self.row is not None and k == SID
        if tag == 36 and emit:
            self.row = (*self.row[:3], fields[0])
        if emit:
            expected.extend(["queue.lock", "add", "length", "queue.give"])
        expected.extend(["fm.give", "fm.drop"])
        if tag == 35:
            drops = [
                "input." + name
                for name, value in zip(("raw", "correction"), fields)
                if value
            ]
            if self.role != "previous":
                drops.reverse()
            expected.extend(drops)
        self.pending_item = None
        self.steps = []
        self.watch = True
        g.invoke(self.remote, self.event, self.client, self.client + 64)
        self.watch = False
        offsets = [0, 8, 12] if tag == 36 else [0, 8, 16, 24, 32, 40, 48, 56]
        self.check(offsets, expected)
        assert emit == (self.pending_item is not None)
        if emit:
            self.pending.append(self.pending_item)
        if tag == 35:
            self.saved = self.check_table()
        self.released()

    def pump_events(self):
        g = self.m
        self.waiting = [v for v in self.pending if v[0][0] == 35]
        expected = []
        for (_, k, raw, c), _ in self.waiting:
            expected.append("listen")
            if c is not None:
                expected.append("append")
                self.history_rows.append((c, PID, k))
            if raw:
                expected.append("queued.raw")
            if c:
                expected.append("queued.correction")
        self.steps = []
        self.watch = True
        self.pumping = True
        self.remaining = len(self.pending)
        g.invoke(self.pump, self.client + 8)
        assert self.remaining == 0
        self.pumping = self.watch = False
        self.check([], expected)
        self.pending.clear()
        assert not self.waiting and not self.live
        self.released()

    def check(self, offsets, expected):
        n = len(offsets)

        def verify(steps):
            assert len(steps) == n + len(expected)
            assert (
                all(type(v) is int for v in steps[:n]) and sorted(steps[:n]) == offsets
            )
            assert steps[n:] == expected, (steps[n:], expected)

        verify(self.steps)
        if self.negative:
            edits = [
                self.steps[:i] + self.steps[i + 1 :] for i in range(len(self.steps))
            ]
            for i in range(max(n - 1, 0), len(self.steps) - 1):
                mod = self.steps[:]
                if mod[i] != mod[i + 1]:
                    mod[i], mod[i + 1] = mod[i + 1], mod[i]
                    edits.append(mod)
            for mod in edits:
                try:
                    verify(mod)
                except AssertionError:
                    self.rejected += 1
                else:
                    raise AssertionError(("accepted changed observation", mod))

    def run(self, negative):
        self.negative = negative
        self.start()
        self.twice = self.apple or (self.guest.path and not rustc_196(self.guest.path))
        g = self.m
        self.decode("SoldierInfo", soldier_id=SID, player_id=PID)
        assert g.rq(self.event) == HIGH + 15
        g.invoke(self.remote, self.event, self.client, self.client + 64)
        g.invoke(self.pump, self.client + 8)
        self.decode("FunctionActive", owner_id=OTHER, active_tick=39)
        assert self.payload(self.event) == ((36, OTHER, 39), ())
        g.invoke(self.remote, self.event, self.client, self.client + 64)
        assert self.fm is not None
        self.clock_n = g.rq(self.clock)
        self.retired = set()
        self.row = None
        self.saved = {}
        self.released()
        self.hook_words()
        for batch in (
            [
                (36, SID, 55),
                (35, SID, "sinx", "sin(x)+0.25"),
                (36, SID, 115),
                (36, OTHER, 120),
                (36, SID, 0xFFFFFFFF),
                (35, SID, "x+2", "x+2.0"),
                (36, SID, 0),
            ],
            [
                (35, SID, "x+2", "x+2.0"),
                (35, SID, "draft", None),
                (35, SID, "", ""),
                (35, SID, "π", "x+3"),
                (36, SID, 50),
                (36, SID, 50),
            ],
            [
                (35, SID, "", None),
                (36, SID, 0),
                (35, SID, "λ", ""),
                (35, SID, "", "x+4"),
            ],
        ):
            for i, entry in enumerate(batch):
                self.step(101 + i, entry)
            self.pump_events()
        assert self.total == 15 and self.committed == 7
        if self.role == "original":
            for key, site in zip(("input.correction", "input.raw"), INPUTS[self.arch]):
                assert self.sites[key] == {site}
        print(
            self.arch,
            self.role,
            "published",
            self.total,
            "history",
            self.committed,
            "rejected",
            self.rejected,
        )
        for op in (
            "set",
            "activate",
            "input.correction",
            "input.raw",
            "old.tokens",
            "old.raw",
            "old.correction",
            "listen",
            "append",
            "queued.raw",
            "queued.correction",
        ):
            print(" ", op, *map(hex, sorted(self.sites[op])))


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    for flag in ("--player", "--previous"):
        p.add_argument(flag, action="append", default=[], type=Path)
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    machines = player_elf_machines(args.player, args.previous)
    for is_arm in (False, True):
        Trace(Room(is_arm, None, "original"), "original").run(args.negative)
        gc.collect()
    Trace(WindowsTrace(), "original").run(args.negative)
    images = slices()
    assert set(images) == {"x86_64", "arm64"}
    for arch, data in images.items():
        image = Mach(arch, data, extra_crates=[b"panic_already", b"__rust_dealloc"])
        Trace(Darwin(image), "original").run(args.negative)
        gc.collect()
    for path in machines:
        role = "previous" if path in args.previous else "player"
        Trace(Room(machines[path] == 183, path, role), role).run(args.negative)
        gc.collect()


if __name__ == "__main__":
    main()
