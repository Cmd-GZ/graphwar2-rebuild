#!/usr/bin/env python3
"""Check backend proxy delivery, replacement and destruction in Linux machine code.

Use synthetic PlayScreen handles, a fixed profile and an offline replay.
Stub engine lookups, RTTI and icons. Run the registered game callbacks.
Stop at the panic entry in controlled conflict tests without unwinding.
"""

import argparse
import contextlib
import gc
import io
import json
import struct
from pathlib import Path

from game_client_oracle import HIGH, PROFILE
from linux_oracle import REF_DIR, LinuxOracle
from linux_oracle import _require as check
from player_client_machine import PlayerRoom
from player_machine import CX, DI, DX, IP, R8, SI, SP, Machine
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

REF = REF_DIR / "game/libgraphwarrust.so"
MASK = (1 << 64) - 1
INFO = "function_info_event"
FIRE = "function_fire_event"
NAMES = {33: FIRE, 35: INFO}
TAGS = {name: tag for tag, name in NAMES.items()}


def q(*args):
    return struct.pack(f"<{len(args)}Q", *args)


class Guest(PlayerRoom):
    """Reuse the clock and entropy services. Enter through the backend constructor."""

    buckets = LinuxOracle.buckets

    def __init__(self, path=None):
        self.ref = path is None
        Machine.__init__(self, path or REF, reference=self.ref)
        self.seed = 12345

        def addr(pc, suffix):
            return pc if self.ref else self.pick(suffix)

        b = "::GraphwarBackend>::"
        p = "::GraphwarPlayScreenControl>::"
        self.ident = addr(0x9C10C0, "::GraphwarIdMaker>::get_unique_id::CURRENT_ID")
        self.replay = addr(0x514F20, b + "start_client_to_replay")
        self.resub = addr(0x514D80, b + "resubscribe_to_events")
        self.install = addr(0x515320, b + "subscribe_to_event_with_id")
        self.play = addr(0x3DC7F0, p + "new")
        self.pump = addr(0x3D3630, "::GraphwarEventHandler>::process_events")
        self.qadd = addr(0x3D3530, "::GraphwarEventQueue>::add_event")
        self.codec = addr(0x5041B0, "::GraphwarEvent>::deserialize")
        self.mut = addr(0x5153F0, b + "subscribe_to_event_with_id::{closure#0}")
        self.once = addr(
            0x520100,
            b + "subscribe_to_event_with_id::{closure#0} as core::ops::function::FnOnce"
            "<(&gw2_rebuild::graphwar_event::GraphwarEvent,)>>::call_once::{shim:vtable#0}",
        )
        self.new_backend = addr(0x515B30, b + "new")
        self.backend = self.rc(768) + 24
        self.client = self.backend + 0x1E0
        self.handler = self.client + 8
        self.profile = self.rc(176)
        for i, field in enumerate(PROFILE):
            self.wr(self.profile + 24 + i * 24, self.string(field))
        if self.ref:
            check(self.rq(0x9BAC98) == 0x3C2530, "GOT control")
            check(self.rq(0x9BB030) == 0x514B40, "backend registration GOT")
            nodes = (0x3AB790, 0x3AB290, 0x3AB390)
            noop = (0x4068F0, 0x4079B0, 0x407630, 0x405D20, self.rq(0x9BA8B8), self.rq(0x9BB028))
        else:
            nodes = {
                pc
                for pc, name in self.symbols
                if "::GraphwarNodes>::get_node_by_name::<" in name
                and name.endswith(("::RichTextLabel>", "::Label>", "::Button>"))
            }
            check(len(nodes) == 3, "typed node lookups")
            noop = {
                pc
                for pc, name in self.symbols
                if "::RawGd<" in name
                and name.endswith(("::Node>>::check_rtti", "::RichTextLabel>>::check_rtti"))
            }
            noop.add(self.pick("::CanvasItem>::set_z_index"))
        for pc in nodes:
            self.hook(pc, self.node)
        for pc in (
            *noop,
            addr(0x3DC630, p + "update_view_function_button_texture"),
            addr(0x3DC470, p + "update_names_button_texture"),
        ):
            self.hook(pc, lambda _: 0)
        self.invoke(self.new_backend, self.backend, self.profile)
        self.table = self.rq(self.backend + 0x1D8)
        check(self.blocks[self.table] == (72, 8), "registry layout")
        check(self.rd(self.table + 56, 16) == q(self.seed, 45678), "registry hash seeds")
        check(
            (self.rq(self.table), self.rq(self.table + 16), self.rq(self.client), self.u32(self.ident))
            == (1, 0, 0, 1)
        )
        self.screens = []

    def rc(self, size):
        p = self.alloc(size + 24)
        self.wr(p, q(8, 1, 0) + bytes(size))
        return p

    def hook(self, pc, fn):
        check(pc not in self.hooks, hex(pc))
        self.hooks[pc] = fn
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

    def node(self, u):
        name = self.rd(u.reg_read(CX), u.reg_read(R8)).decode()
        self.nodes.append(name)
        self.wr(u.reg_read(DI), q(1, len(self.nodes) + 100, len(self.nodes) + 400))

    def screen(self):
        self.nodes = []
        screen = self.invoke(self.play, 44, 45, self.backend - 24, self.rc(0x150))
        check(
            self.nodes
            == [
                "ViewFunctionsLabel",
                "TimerLabel",
                "ViewFunctionButton",
                "ShowNames",
                "PlayPauseButton",
                "YButton",
            ],
            self.nodes,
        )
        check(self.rd(screen, 24) == q(1, 4, 0), (hex(screen), self.rd(screen, 24)))
        self.screens.append(screen)
        return screen

    def open(self):
        v = self.alloc(24)
        self.wr(v, q(0, 8, 0))
        self.invoke(self.replay, self.backend, v)
        self.queue = self.rq(self.client)
        check(self.rq(self.rq(self.client + 64) + 48) == 22)

    def entries(self):
        return {
            self.u32(a): (
                self.rd(self.rq(a + 16), self.rq(a + 24)).decode(),
                self.rq(a + 32),
                self.rq(a + 40),
            )
            for a in self.buckets(self.table + 24, 48)
        }

    def proxies(self):
        if not self.rq(self.client):
            return
        for outer in self.buckets(self.handler + 8, 56):
            for inner in self.buckets(outer + 8, 24):
                vt = self.rq(inner + 16)
                if self.rq(vt + 32) == self.mut:
                    env = self.rq(inner + 8)
                    check(self.rq(env) == self.table and self.rq(vt + 24) == self.once)
                    yield self.rq(outer), self.u32(inner), self.u32(env + 8), env, vt

    def event(self, tag, item=51):
        obj = (
            {"FunctionFire": {"soldier_id": item}}
            if tag == 33
            else {"FunctionInfo": {"owner_id": item, "function": "x", "corrected_function": None}}
        )
        raw = json.dumps(obj, separators=(",", ":")).encode()
        ptr, ev = self.alloc(len(raw)), self.alloc(72)
        self.wr(ptr, raw)
        self.invoke(self.codec, ev, ptr, len(raw))
        check(self.rq(ev) == HIGH + tag, (tag, hex(self.rq(ev))))
        return ev

    def emit(self, tag):
        self.invoke(self.qadd, self.queue + 24, self.event(tag))
        self.invoke(self.pump, self.handler)


class Halt(Exception):
    """Stop at a borrow panic. Do not let the guest unwind."""


class Trace(Guest):
    def __init__(self, path):
        super().__init__(path)
        self.cells = []
        self.calls = []
        self.installations = []
        self.capture_alloc = {}
        self.sub_calls = []
        self.proxied = None
        self.drops = []
        self.hold = None
        self.resub_entries = []
        self.capture_log = []
        self.at_panic = None
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.cell_write, begin=self.table, end=self.table + 16)
        self.observe(self.mut, self.forward)
        self.observe(self.once, self.forward)
        self.observe(self.install, self.installing)
        self.observe(self.resub, self.ready)
        alloc = self.one("__rustc::__rust_alloc")
        old = self.hooks[alloc]

        def allocating(u):
            ptr = old(u)
            if self.blocks[ptr] == (8, 8):
                self.capture_alloc[ptr] = (self.borrow(), self.u32(self.ident), self.rq(u.reg_read(SP)))
            return ptr

        self.hooks[alloc] = allocating
        stem = "<gw2_rebuild::graphwar_backend::GraphwarBackend>::subscribe_to_event"
        if self.ref:
            self.boxed = True
            self.subpcs = {0x514B40}
        else:
            self.boxed = any(n == stem for _, n in self.symbols)
            self.subpcs = {
                pc
                for pc, n in self.symbols
                if n == stem or (n.startswith(stem + "::<") and "::GraphwarPlayScreenControl>::new::" in n)
            }
        check(len(self.subpcs) == (1 if self.boxed else 2), self.subpcs)
        for pc in self.subpcs:
            self.observe(pc, self.registration)
        for pc, kind in [
            (0x9252F0 if self.ref else self.one("core::cell::panic_already_borrowed"), "write"),
            (0x925320 if self.ref else self.one("core::cell::panic_already_mutably_borrowed"), "read"),
        ]:
            self.hook(pc, lambda u, kind=kind: self.panic(u, kind))

    def observe(self, pc, fn):
        check(pc not in self.hooks, hex(pc))
        self.uc.hook_add(UC_HOOK_CODE, lambda u, pc, *_: fn(u, pc), begin=pc, end=pc)

    def borrow(self):
        state = self.rq(self.table + 16)
        return -1 if state == MASK else state

    def cell_write(self, u, access, ptr, n, value, _):
        if ptr == self.table + 8:
            return
        label = "strong" if ptr == self.table else "borrow"
        check(n == 8 and ptr in (self.table, self.table + 16), ("field", hex(ptr), n))
        self.cells.append((label, value, self.borrow()))

    def registration(self, u, pc):
        check(u.reg_read(DI) == self.backend and self.rq(self.backend - 8) == MASK, "backend owner")
        name = self.rd(u.reg_read(SI), u.reg_read(DX)).decode()
        check(name in TAGS and self.borrow() == (1 if self.hold == "registration" else 0), "registration")
        ident = self.u32(self.ident)
        env = u.reg_read(CX)
        if self.boxed:
            check(self.capture_alloc[env][:2] == (self.borrow(), ident), "caller must allocate before ID")
            check(self.rq(u.reg_read(R8) + 8) == 8 and self.rq(u.reg_read(R8) + 16) == 8, "boxed captures")
        if self.ref:
            expected = {INFO: (0x3DC97B, 0x953A68), FIRE: (0x3DCA16, 0x953AA8)}
            check((self.capture_alloc[env][2], u.reg_read(R8)) == expected[name], "play caller and vtable")
        self.sub_calls.append((ident, name, env, u.reg_read(R8), pc))

    def ready(self, u, pc):
        check(u.reg_read(DI) == self.backend, "wrong resubscribe owner")
        self.resub_entries.append(
            (self.rq(self.table), self.u32(self.ident), self.borrow(), self.rq(self.client))
        )

    def installing(self, u, pc):
        table, client, name, length, key = (u.reg_read(r) for r in (DI, SI, DX, CX, R8))
        check(table == self.table, "subscription table")
        check(client == (self.client if self.rq(self.client) else 0), "client option")
        tag = TAGS[self.rd(name, length).decode()]
        self.installations.append((tag, key, self.u32(self.ident), self.borrow(), self.rq(self.table)))
        if self.borrow() == 0 and self.sub_calls and key == self.sub_calls[-1][0]:
            ident, name, arg, vt, _ = self.sub_calls[-1]
            stored, ptr, table = self.entries()[ident]
            check(stored == name and self.rq(ptr) and self.blocks[ptr] == (8, 8), "stored capture")
            self.capture_log.append((*self.capture_alloc[ptr][:2], ident))
            if self.boxed:
                check((ptr, table) == (arg, vt), "callback reallocated in backend")
            else:
                check(
                    self.rq(ptr) == arg and self.capture_alloc[ptr][:2] == (-1, (ident + 1) & 0xFFFFFFFF),
                    "generic backend box allocation",
                )

    def forward(self, u, pc):
        env, event = (u.reg_read(r) for r in (DI, SI))
        check(self.rq(env) == self.table, "closure table")
        key = self.u32(env + 8)
        tag = self.rq(event) - HIGH
        self.proxied = (key, tag, event, pc)
        self.calls.append(("mut" if pc == self.mut else "once", key, tag))
        if self.hold is None:
            check(self.borrow() == 0, "table held before dispatch")
            if self.rq(self.client):
                check(self.rq(self.rq(self.client) + 16) == 0, "queue held during dispatch")
                if self.ref:
                    check(self.rq(u.reg_read(SP)) == 0x3D3730, "queue-to-proxy call site")

    def consumer(self, u, pc):
        env, event = (u.reg_read(r) for r in (DI, SI))
        key, tag, original, proxy = self.proxied
        if self.ref:
            ret = 0x5154CC if proxy == self.mut else 0x5201EC
            check(self.rq(u.reg_read(SP)) == ret, "proxy-to-play call site")
        name, ptr, vt = self.entries()[key]
        check((ptr, original, self.rq(vt + 32)) == (env, event, pc), "lookup and payload")
        check(self.borrow() == -1, "borrow released before the inner callback")
        owner = self.rq(env)
        check(self.rq(owner + 16) == 0, "screen borrow")
        self.calls.append(("deliver", key, tag, TAGS[name], self.screens.index(owner)))
        if self.hold == "callback":
            self.reenter(u)

    def dropping(self, u, pc):
        env = u.reg_read(DI)
        if env != self.old_env:
            return
        name, ptr, _ = self.entries()[2]
        check(name == INFO and ptr != env, "replacement not visible to destructor")
        check(self.old_name in self.frees and env in self.blocks, "old name/callback deallocation order")
        check(self.rq(self.old_screen + 8) == 4, "old weak count")
        check(self.borrow() == -1, "borrow released before destructor")
        self.drops.append((name, self.borrow(), self.rq(self.table), self.u32(self.ident)))
        if self.hold == "destructor":
            self.reenter(u)

    def reenter(self, u):
        # Negative control. Replace only the inner callback or destructor with
        # a tail call to an independently owned proxy for the same registry.
        u.reg_write(DI, self.extra)
        u.reg_write(SI, self.fallback_event)
        u.reg_write(IP, self.mut)

    def panic(self, u, kind):
        loc = u.reg_read(DI)
        source = self.rd(self.rq(loc), self.rq(loc + 8)).decode()
        check(source.endswith("src/graphwar_backend.rs"), source)
        self.at_panic = (kind, self.u32(loc + 16), self.u32(loc + 20), self.borrow(), self.u32(self.ident))
        raise Halt

    def seed_id(self, key):
        self.wr(self.ident, struct.pack("<I", key))

    def initial(self):
        self.old_screen = self.screen()
        check([r[:2] for r in self.sub_calls] == [(1, INFO), (2, FIRE)], "first subscriptions")
        self.old_env = self.entries()[2][1]
        self.old_name = next(self.rq(a + 16) for a in self.buckets(self.table + 24, 48) if self.u32(a) == 2)
        vts = {vt for _, _, vt in self.entries().values()}
        check(len(vts) == 2, "expected distinct play callback tables")
        for pc in {self.rq(vt + 32) for vt in vts}:
            self.observe(pc, self.consumer)
        self.observe(self.rq(self.entries()[2][2]), self.dropping)
        self.uc.ctl_flush_tb()
        check(self.rq(self.table) == 1 and self.borrow() == 0, "detached registry")
        check(self.installations == [(35, 1, 2, 0, 2), (33, 2, 3, 0, 2)], self.installations)
        self.open()
        self.vt = next(self.proxies())[-1]
        check(self.resub_entries == [(1, 72, 0, self.queue)] and self.rq(self.table) == 3, "first replay")
        check(
            self.rq(self.vt + 8) == 16 and self.rq(self.vt + 16) == 8 and self.rq(self.vt), "proxy layout"
        )
        if self.ref:
            check(self.vt == 0x961FA8)
        return self.vt

    def explicit(self, tag, key, sub):
        self.seed_id(sub)
        name = NAMES[tag].encode()
        ptr = self.alloc(len(name))
        self.wr(ptr, name)
        self.wr(self.table, q(self.rq(self.table) + 1))
        self.invoke(self.install, self.table, self.client, ptr, len(name), key)
        check(self.u32(self.ident) == sub + 1, "explicit subscription")

    def check_dispatch(self):
        routes = []
        for tag in (33, 35):
            self.calls.clear()
            self.cells.clear()
            for ptr in self.screens:
                self.wr(ptr + 0xA3, b"\0")
            expected = []
            entries = self.entries()
            for column, _, key, _, _ in self.proxies():
                if column != tag:
                    continue
                expected.append(("mut", key, tag))
                if key in entries:
                    name, env, _ = entries[key]
                    expected.append(("deliver", key, tag, TAGS[name], self.screens.index(self.rq(env))))
            self.emit(tag)
            check(self.calls == expected, (self.calls, expected))
            n = sum(row[0] == "mut" for row in expected)
            check(
                self.cells == [("borrow", -1, 0), ("borrow", 0, -1)] * n, ("registry writes", self.cells, n)
            )
            dirty = {i for i, s in enumerate(self.screens) if self.rd(s + 0xA3, 1) == b"\1"}
            check(dirty == {row[4] for row in expected if row[0] == "deliver"}, "dirty screens")
            routes.extend(self.calls)
        return routes

    def state(self, label, wanted):
        proxies = sorted((tag, sub, key) for tag, sub, key, _, _ in self.proxies())
        check(sorted(wanted) == proxies, (label, proxies, wanted))
        entries = sorted(
            (k, TAGS[n], self.screens.index(self.rq(env))) for k, (n, env, _) in self.entries().items()
        )
        check(self.rq(self.table) == len(proxies) + 1 and self.borrow() == 0, "persistent reference")
        return dict(
            step=label,
            next_id=self.u32(self.ident),
            registry=entries,
            strong=self.rq(self.table),
            proxies=proxies,
            deliveries=self.check_dispatch(),
        )

    def lifecycle(self):
        """Keep both screens alive. Reuse one registry key, then one handler ID."""
        self.initial()
        rows = []
        old = [(33, 72, 2), (35, 73, 1)]
        rows.append(self.state("initial", old))
        # B's info callback replaces A's fire callback. The previous fire proxy
        # still names 2 and is intentionally retained on this same client.
        self.seed_id(2)
        self.screen()
        check(self.drops == [(INFO, -1, 3, 3)], self.drops)
        check(self.old_env in self.frees and self.rq(self.old_screen + 8) == 3, "old release")
        check(self.installations[-2:] == [(35, 2, 3, 0, 4), (33, 4, 5, 0, 5)], self.installations)
        old += [(35, 3, 2), (33, 5, 4)]
        rows.append(self.state("registry-key-reuse", old))
        # An external reader is compatible with the whole resubscription pass.
        self.wr(self.table + 16, q(1))
        self.invoke(self.resub, self.backend)
        check(
            self.borrow() == 1
            and self.installations[-3:] == [(35, 2, 6, 2, 6), (35, 1, 7, 2, 7), (33, 4, 8, 2, 8)],
            self.installations,
        )
        self.wr(self.table + 16, q(0))
        old += [(35, 6, 2), (35, 7, 1), (33, 8, 4)]
        rows.append(self.state("same-client", old))
        envs = {env for _, _, _, env, _ in self.proxies()}
        persistent = self.entries()
        previous = self.queue
        self.cells.clear()
        self.open()
        check(
            previous in self.frees
            and self.queue != previous
            and self.resub_entries[-1] == (1, 78, 0, self.queue),
            self.resub_entries,
        )
        check(envs.issubset(self.frees) and self.entries() == persistent, "old proxy lifetime")
        check(
            self.cells
            == [("strong", n, 0) for n in range(7, 0, -1)]
            + [("borrow", 1, 0)]
            + [("strong", n, 1) for n in (2, 3, 4)]
            + [("borrow", 0, 1)],
            self.cells,
        )
        old = [(35, 78, 2), (35, 79, 1), (33, 80, 4)]
        rows.append(self.state("new-client", old))
        # A handler ID belongs to one event bucket. Try ID 80 under both tags.
        before = next(env for tag, _, _, env, _ in self.proxies() if tag == 33)
        self.explicit(35, 2, 80)
        old += [(35, 80, 2)]
        check(before in self.blocks, "wrong event bucket replaced")
        rows.append(self.state("other-tag-same-slot", old))
        self.explicit(33, 1, 80)
        check(before in self.frees and self.entries() == persistent, "old handler retention")
        old[2] = (33, 80, 1)
        rows.append(self.state("same-tag-same-slot", old))
        self.explicit(33, 999, 81)
        old += [(33, 81, 999)]
        rows.append(self.state("missing-key", old))
        return rows

    def last_owner(self, case):
        [vt] = [
            a - 32 for a, v in self.relative_slots.items() if v == self.mut and self.rq(a - 8) == self.once
        ]
        key = 2 if case == "hit" else 999
        if case != "empty":
            self.screen()
            for pc in {self.rq(v + 32) for _, _, v in self.entries().values()}:
                self.observe(pc, self.consumer)
        callbacks = {env for _, env, _ in self.entries().values()}
        check(self.rq(self.table) == 1 and self.rq(self.client) == 0, "last-owner precondition")
        # Model moving an unshared table into one freshly allocated capture,
        # leaving the backend with a different empty table. No client owns it.
        other = self.rc(768) + 24
        self.invoke(self.new_backend, other, self.profile)
        self.wr(self.backend + 0x1D8, q(self.rq(other + 0x1D8)))
        replacement = self.rq(other + 0x1D8)
        self.wr(replacement, q(self.rq(replacement) + 1))
        capture = self.new(16, 8)
        self.wr(capture, q(self.table, key))
        event = self.event(33)
        self.cells.clear()
        self.invoke(self.rq(vt + 32), capture, event)
        check(self.rq(self.table) == 1 and self.borrow() == 0, "FnMut consumed the capture")
        self.invoke(self.rq(vt + 24), capture, event)
        check(
            self.table in self.frees and capture in self.blocks,
            "FnOnce did not release only the captured table",
        )
        check(callbacks.issubset(self.frees), "inner callbacks leaked")
        if callbacks:
            check(self.rq(self.screens[0] + 8) == 2, "screen weak references leaked")
        check(self.cells == [("borrow", -1, 0), ("borrow", 0, -1)] * 2 + [("strong", 0, 0)], self.cells)
        inner = [("deliver", 2, 33, 33, 0)] if case == "hit" else []
        check(self.calls == [("mut", key, 33), *inner, ("once", key, 33), *inner], self.calls)
        self.discard(capture, 16, 8)
        return dict(case=case, callbacks=len(callbacks), calls=self.calls, writes=self.cells)

    def trapped(self, case):
        """Run one isolated negative control and stop before unwinding."""
        self.initial()
        self.hold = case
        self.seed_id(2)
        self.extra = self.new(16, 8)
        self.wr(self.extra, q(self.table, 1))
        self.wr(self.table, q(self.rq(self.table) + 1))
        self.fallback_event = self.event(33)
        self.calls.clear()
        previous = set(self.capture_alloc)
        try:
            if case in ("registration", "destructor"):
                if case == "registration":
                    self.wr(self.table + 16, q(1))
                self.screen()
            elif case == "callback":
                self.emit(33)
            elif case == "resubscribe":
                self.wr(self.table + 16, q(MASK))
                self.invoke(self.resub, self.backend)
            else:
                role, borrow = case.split("-")
                self.wr(self.table + 16, q(1 if borrow == "reader" else MASK))
                self.invoke(
                    self.rq(self.vt + (24 if role == "once" else 32)), self.extra, self.fallback_event
                )
        except Halt:
            pass
        else:
            raise AssertionError(("no panic", case))
        actual = self.at_panic
        expected = {"registration": (344, 28), "resubscribe": (350, 70)}.get(case, (359, 49))
        if self.ref:
            check(actual[1:3] == expected, (expected, actual))
        check(actual[0] == ("read" if case == "resubscribe" else "write"), actual)
        check(actual[3] == (1 if case == "registration" or case.endswith("reader") else -1), actual)
        check(actual[4] == (3 if case in ("registration", "destructor") else 2), actual)
        if case == "registration":
            check(
                len(set(self.capture_alloc) - previous) == int(self.boxed),
                "captured value allocated before borrow conflict",
            )
            check(self.entries()[2][1] == self.old_env, "old value lost")
        if case == "destructor":
            check(self.drops == [(INFO, -1, 4, 3)], ("destructor", self.drops))
            check(self.calls == [("mut", 1, 33)], self.calls)
        if case == "callback":
            check(self.calls == [("mut", 2, 33), ("deliver", 2, 33, 33, 0), ("mut", 1, 33)], self.calls)
        return dict(case=case, access=actual[0], line=actual[1:3], borrow=actual[3], next_id=actual[4])


def registrations():
    """Check x86-64 FF 15 call sites and their capture allocations, including a positive control."""
    from v2_task_d12_calls import LinuxElf

    elf = LinuxElf(REF)
    text = elf.secs[".text"]
    base = text["addr"]
    body = elf.rd(base, text["size"])
    offset = body.find(b"\xff\x15")
    direct = []
    while 0 <= offset <= len(body) - 6:
        dest = base + offset + 6 + struct.unpack_from("<i", body, offset + 2)[0]
        if dest in (0x9BAC98, 0x9BB030):
            direct.append((base + offset, dest))
        offset = body.find(b"\xff\x15", offset + 1)
    check((0x3C30C1, 0x9BAC98) in direct and elf.rel[0x9BAC98] == 0x3C2530, "GOT positive control")
    check(elf.rel[0x9BB030] == 0x514B40 and elf.rel[0x9BA630] == 0x528060, "registration/allocator targets")
    rows = []
    cache = {}
    for pc, slot in direct:
        if slot != 0x9BB030:
            continue
        start = elf.fde_of(pc)[0]
        if start not in cache:
            cache[start] = elf.disasm_fde(pc)
        ins = cache[start]
        idx = next(j for j, a in enumerate(ins) if a.address == pc)
        check(ins[idx].mnemonic == "call" and elf.rip_target(ins[idx]) == slot, hex(pc))
        alloc = max(i for i in range(idx) if ins[i].mnemonic == "call")
        check(elf.rip_target(ins[alloc]) == 0x9BA630, "capture from allocator")
        size, align = ins[alloc - 2 : alloc]
        check(
            size.mnemonic == "mov" and size.op_str.startswith("edi, ") and align.op_str == "esi, 8", hex(pc)
        )
        length = size.operands[1].imm
        span = ins[alloc + 1 : idx]
        check(span[-1].op_str == "rcx, rax", "missing closure data argument")
        [vt] = [elf.rip_target(a) for a in span if a.mnemonic == "lea" and a.op_str.startswith("r8, ")]
        check(elf.u64(vt + 8) == length and elf.u64(vt + 16) == 8, "closure layout")
        [ptr] = [elf.rip_target(a) for a in span if a.mnemonic == "lea" and a.op_str.startswith("rsi, ")]
        [n] = [a.operands[1].imm for a in span if a.mnemonic == "mov" and a.op_str.startswith("edx, ")]
        key = elf.rd(ptr, n).decode()
        check(key.endswith("_event"), key)
        rows.append(
            (
                hex(start),
                hex(ins[alloc].address),
                hex(pc),
                key,
                length,
                hex(vt),
                hex(elf.rel[vt + 24]),
                hex(elf.rel[vt + 32]),
            )
        )
    check(len(rows) == 19 and len({r[5] for r in rows}) == 19 and len(cache) == 6, "caller count")
    return rows


def run(path, verbose):
    def init():
        gc.collect()
        with contextlib.redirect_stdout(io.StringIO()):
            return Trace(path)

    m = Trace(path)
    life = m.lifecycle()
    capture = m.capture_log
    print(
        "capture",
        "caller-boxed" if m.boxed else "backend-boxed",
        "(borrow_at_alloc, next_id_at_alloc, key)",
        capture,
    )
    print("play registration", *[hex(pc) for pc in sorted(m.subpcs)])
    print("proxy (vtable, drop, FnOnce, FnMut)", *[hex(pc) for pc in (m.vt, m.rq(m.vt), m.once, m.mut)])
    del m
    last = [init().last_owner(case) for case in ("empty", "hit", "miss")]
    traps = [
        init().trapped(case)
        for case in (
            "registration",
            "destructor",
            "callback",
            "resubscribe",
            "mut-reader",
            "mut-writer",
            "once-reader",
            "once-writer",
        )
    ]
    if verbose:
        for step in life + last + traps:
            print(json.dumps(step, separators=(",", ":")))
    stream = [row for step in life for row in step["deliveries"]]
    print(
        f"{len(life)} states, {sum(row[0] == 'mut' for row in stream)} queue calls, "
        f"{sum(row[0] == 'deliver' for row in stream)} play deliveries, "
        f"{len(last)} final-owner cases, {len(traps)} controlled conflicts"
    )
    return capture, (life, last, [{k: v for k, v in row.items() if k != "line"} for row in traps])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path)
    ap.add_argument(
        "--require-boxed",
        action="store_true",
        help="also require caller-side allocation in the optional player",
    )
    ap.add_argument(
        "--list", action="store_true", help="list the original call sites and both execution logs"
    )
    args = ap.parse_args()
    if args.require_boxed and not args.player:
        ap.error("--require-boxed needs --player")
    if not __debug__:
        ap.error("run without -O")
    sites = registrations()
    print(len(sites), "Linux call sites via 0x9bb030 to 0x514b40")
    if args.list:
        print("owner\tallocation\tcall\tevent\tsize\tvtable\tFnOnce\tFnMut")
        for r in sites:
            print(*r, sep="\t")
    ref, truth = run(None, args.list)
    check(ref == [(0, i, i) for i in (1, 2, 2, 4)], "original boxing order")
    if args.player:
        candidate, observed = run(args.player, args.list)
        check(truth == observed, "registration, proxy or delivery mismatch")
        print("paired dispatch, ownership and conflict outcomes match")
        if ref != candidate:
            print(
                "DIFFERENCE: player allocates the play callback in the backend after taking its ID and mutable borrow"
            )
            check(not args.require_boxed, "caller-side callback allocation missing")
        else:
            print("paired caller-side capture allocation also matches")


if __name__ == "__main__":
    main()
