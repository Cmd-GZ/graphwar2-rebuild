#!/usr/bin/env python3
"""Compare Linux EntityDrawer root lookup, guard scope and backend access.

Entry code, guard transitions and Rc/RefCell operations run from Linux images.
Stub Godot calls and typed casts, subscription sinks and root lookup/binding.
Use a backend without a client. Stop failing cases before any unwinding.
"""

import argparse
import struct
from pathlib import Path

from gdext_layout import linux_player_layout
from linux_oracle import REF_DIR, REPO_ROOT
from player_machine import CX, DI, DX, R8, SI, Machine
from setup_pair import (
    BASE,
    BASE_MUT,
    CLONE,
    CONTROL,
    INIT,
    KEY_CLONE,
    LEAVE,
    MUT,
    NODE,
    OBJ,
    TARGET,
    TO_GD,
    UPCAST,
    Boundary,
    Probe,
    eq,
    q,
)
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

ENTITY = "gw2_rebuild::entity_drawer::EntityDrawer"
REF = REF_DIR / "game/libgraphwarrust.so"
ORIGINAL = dict(ready=0x4B4130, process=0x4B4B60, draw=0x4B2890)
MISSING = dict(ready=(532, 129), process=(587, 133), draw=(606, 133))
EVENTS = (
    "pos_info_event",
    "life_info_event",
    "entity_removed_event",
    "skin_graphics_info_event",
    "face_graphics_info_event",
    "hat_graphics_info_event",
)
TOKEN = q(0x181, 0x182)


class Image(Machine):
    def host(self, u, name):
        if name == "clock_gettime":
            self.wr(u.reg_read(SI), q(0, 0))
            return 0
        return super().host(u, name)


class Scope(Probe):
    def __init__(self, path, previous=False):
        self.original = path is None
        self.previous = previous
        m = self.m = Image(path or REF, reference=self.original)
        self.scene = m.alloc(0x150)
        self.state = self.scene + 0x110
        self.storage = m.alloc(16)
        m.wr(self.storage, q(self.state))
        self.initial = q(0, self.scene, 0, 1, 0, 0)
        self.guard = m.alloc(48)
        bias = self.root_bias()
        self.root = m.alloc(bias + 0x240)
        self.backend, self.loader, self.play = [m.alloc(0x300) for _ in range(3)]
        self.refs = (self.backend, self.loader, self.play)
        for off, ref in zip((0x168, 0x1A0, 0x1C8), self.refs, strict=True):
            m.wr(self.root + bias + off, q(ref))
        if self.original:
            self.table = m.rq(0x9BA6B0)
            live = 0x14F0
            self.entries = ORIGINAL
        else:
            layout = linux_player_layout(m, path)
            self.table = layout.binding
            live = layout.live
            self.entries = {
                k: m.pick(
                    "::entity_drawer::EntityDrawer as godot_core::gen::classes::control::re_export::IControl>::"
                    + k
                )
                for k in ORIGINAL
            }
        m.wr(self.table + live, b"\1")

        def h(pc, fn, trace=False):
            if trace:
                m.uc.hook_add(UC_HOOK_CODE, lambda u, *_: fn(u), begin=pc, end=pc)
            else:
                eq(pc in m.hooks, False)
                m.hooks[pc] = fn
                m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)

        def slot(offset, fn):
            site = m.alloc(16)
            m.wr(self.table + offset, q(site))
            h(site, fn)

        def pair(orig, suffix, fn, trace=False):
            all_pcs = {orig} if self.original else {p for p, n in m.symbols if n.endswith(suffix)}
            eq(bool(all_pcs), True)
            for pc in all_pcs:
                h(pc, fn, trace)

        def got(slot):
            return m.rq(slot) if self.original else None

        pair(got(0x9BA680), "::InitTracker>::assert_constructed", self.init)
        pair(got(0x9BA6A8), "::BindingStorage>::ensure_main_thread", lambda _: 0)
        pair(got(0x9BA8F8), "<std::time::Instant>::now", self.clock)
        pair(0x4066C0, "::RawGd<" + CONTROL + ">>::check_rtti", self.rtti)
        pair(0x44AC60, "::Gd<" + CONTROL + ">>::from_obj_sys_weak", self.weak)
        pair(0x447E20, "::Gd<" + CONTROL + ">>::owned_cast::<" + NODE + ">", self.owned)
        cast = "::Gd<" + CONTROL + ">>::cast::<" + ENTITY + ">"
        self.inline_cast = not self.original and not any(n.endswith(cast) for _, n in m.symbols)
        if self.inline_cast:
            # Some builds inline the checked cast into to_gd. Exercise the real
            # cold-cache return and supply the dynamic class and instance storage.
            owner = "<" + ENTITY + " as godot_core::obj::traits::"
            m.one(owner + "WithBaseField>::to_gd")
            class_id = m.one(owner + "GodotClass>::class_id::CLASS_ID")
            m.wr(class_id, struct.pack("<II", 0, 231))
            m.wr(self.table + 0x1260, q(0x713))
            pair(None, "::RawGd<" + CONTROL + ">>::is_dynamic_class", self.dynamic)
            slot(0x428, self.instance)
        else:
            pair(0x44B3C0, cast, self.cast)
        pair(
            0x3AB590,
            "::get_node_by_name::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>",
            self.lookup,
        )
        pair(0x4095A0, "::GraphwarRootNode>>::bind", self.bind)
        pair(0x3A0FB0, "::Object>::connect::<&str>", self.connect)
        pair(0x514B40, "::GraphwarBackend>::subscribe_to_event", self.subscribe)
        pair(got(0x9BA870), "core::option::unwrap_failed", lambda u: self.panic(u, "missing"))
        pair(got(0x9BA6D0), "core::cell::panic_already_borrowed", lambda u: self.panic(u, "exclusive"))
        pair(
            got(0x9BA878),
            "core::cell::panic_already_mutably_borrowed",
            lambda u: self.panic(u, "shared"),
        )
        pair(got(0x9BBE88), "::BorrowState>::set_inaccessible", self.enter, True)
        pair(got(0x9BBF10), "::BorrowState>::unset_inaccessible", self.leave, True)
        pair(got(0x9BB7C0), "::BorrowState>::decrement_shared", self.unbind, True)
        if self.original:
            h(0x4362F0, self.make)
        else:
            for pc, n in m.symbols:
                if n.endswith("::Gd<" + ENTITY + ">>::owned_cast::<" + NODE + ">"):
                    h(pc, self.owned_setup)
            ctors = {
                p
                for p, n in m.symbols
                if n.endswith(
                    (
                        "::from_object_method::<" + ENTITY + ", &str>",
                        "::from_object_method::<" + CONTROL + ", &str>",
                    )
                )
            }
            for pc in ctors:
                h(pc, self.make)
            h(
                m.one(
                    "<&str as godot_core::meta::args::as_arg::AsArg<godot_core::builtin::strings::string_name::StringName>>::into_arg"
                ),
                self.name,
            )
        slot(0xB08, self.make_raw)
        slot(0xB10, self.drop)
        slot(0x1228, lambda _: 0)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.borrow, begin=self.backend + 16, end=self.backend + 16)
        m.uc.ctl_flush_tb()

    def clock(self, u):
        u.reg_write(DX, 0)
        return 0

    def init(self, u):
        eq(u.reg_read(DI), self.scene)
        self.event("init")

    def rtti(self, u):
        if self.inline_cast and self.text(u) == "cast":
            eq(self.cast_arg, None)
            self.cast_arg = u.reg_read(DI)
            eq(self.m.rd(self.cast_arg, 16), q(*OBJ))
        else:
            super().rtti(u)

    def dynamic(self, u):
        eq((u.reg_read(DI), u.reg_read(SI)), (self.cast_arg, 231))
        self.cast_arg = None
        self.cast_point()
        self.event("cast")
        return 1

    def instance(self, u):
        eq((u.reg_read(DI), u.reg_read(SI)), (OBJ[0], 0x713))
        self.lookups += 1
        return self.storage

    def cast(self, u):
        self.cast_point()
        super().cast(u)

    def cast_point(self):
        # Simulate an outstanding shared borrow before a later subscription.
        # A host memory write bypasses the Unicorn observer for guest writes.
        if self.late and self.subs == self.late:
            eq(self.m.rq(self.backend + 16), 0)
            self.m.wr(self.backend + 16, q(1))
        self.casts.append(self.m.rq(self.backend + 16))

    def name(self, u):
        eq(self.text(u), "on_resized")
        self.m.wr(u.reg_read(DI), q(0, 772))

    def make_raw(self, u):
        arg = u.reg_read(SI)
        eq(self.m.rd(self.m.rq(arg), 16), q(*OBJ))
        eq(self.m.rq(self.m.rq(arg + 8)), 772)
        self.m.wr(u.reg_read(DI), TOKEN)
        self.event("make")

    def make(self, u):
        eq(self.m.rd(u.reg_read(SI), 16), q(*OBJ))
        eq(self.text(u, DX, CX), "on_resized")
        self.m.wr(u.reg_read(DI), TOKEN)
        self.event("make")

    def connect(self, u):
        eq(self.m.rd(u.reg_read(DI), 16), q(*OBJ))
        eq(self.m.rd(u.reg_read(CX), 16), TOKEN)
        eq(self.text(u), "resized")
        self.event("connect")
        return 0

    def drop(self, u):
        eq(self.m.rd(u.reg_read(DI), 16), TOKEN)
        self.event("drop")
        return 0

    def lookup(self, u):
        eq(self.text(u, CX, R8), TARGET)
        super().lookup(u)

    def bind(self, u):
        m = self.m
        eq(m.rd(u.reg_read(DI), 24), q(*BASE))
        eq(m.rq(self.guard + 16), 0)
        eq(m.rq(self.backend + 16), self.initial_borrow if self.binds == 0 else 1)
        clone = self.refs[self.binds]
        self.binds += 1
        self.root_clones = {p: m.rq(p) + int(p == clone) for p in self.refs}
        eq(m.rq(self.state + 32), 0)
        self.event("bind")
        m.wr(self.guard + 16, q(1, 0, 0, 0))
        u.reg_write(DX, self.root)
        return self.guard

    def panic(self, u, why):
        p = u.reg_read(DI)
        m = self.m
        eq(m.rd(m.rq(p), m.rq(p + 8)), b"src/entity_drawer.rs")
        self.loc = struct.unpack("<II", m.rd(p + 16, 8))
        self.event(why)
        raise Boundary(why)

    def subscribe(self, u):
        eq(u.reg_read(DI), self.backend + 24)
        eq(self.m.rq(self.backend + 16), MUT)
        eq(self.m.rd(u.reg_read(CX), 24), q(*OBJ, 0 if self.inline_cast else self.storage))
        eq(self.text(u), EVENTS[self.subs])
        self.subs += 1
        self.event("subscribe")

    def borrow(self, u, access, address, size, value, data):
        eq(size, 8)
        self.event("borrow", value & MUT)

    def run(self, method, case, late=0):
        self.lookups, self.cast_arg = 0, None
        self.late = late
        self.method = method
        self.missing = case == "missing"
        m = self.m
        self.events, self.casts = [], []
        self.subs = self.binds = 0
        self.loc = None
        self.initial_borrow = 0 if case != "busy" or late else (1 if method == "ready" else MUT)
        for p in self.refs:
            m.wr(p, q(2, 1, self.initial_borrow if p == self.backend else 0))
        m.wr(self.backend + 0x1F8, q(0))
        m.wr(self.scene, q(0, *OBJ))
        m.wr(self.scene + 0x108, b"\0")
        m.wr(self.state, self.initial)
        m.wr(self.guard, bytes(48))
        try:
            m.invoke(self.entries[method], self.scene)
        except Boundary as e:
            why = "missing" if self.missing else ("exclusive" if method == "ready" else "shared")
            eq(e.args, (why,))
            eq(case != "normal", True)
        else:
            eq(case, "normal")
            eq(m.rd(self.state, 48), self.initial)
            eq(m.rq(self.guard + 16), 0)
            for p in self.refs:
                eq(m.rd(p, 24), q(2, 1, 0))
        eq(m.rd(self.scene + 0x108, 1), bytes([int(method == "ready")]))
        self.check(method, case)
        return self.loc

    def check(self, method, case):
        previous = self.previous
        ready = method == "ready"
        held = int(not ready and not previous)
        expected = []
        if ready:
            expected += TO_GD if previous else [INIT, ("weak", 0)]
            expected += [("make", 0), *BASE_MUT, UPCAST, ("connect", 1), LEAVE]
        if previous:
            expected += [*TO_GD, ("node-setup", 0)]
        elif ready:
            expected += [INIT, ("weak", 0), CLONE, ("node", 0)]
        else:
            expected += [*BASE_MUT, KEY_CLONE, ("node", 1)]
        expected.append(("find", held, TARGET))
        casts = [self.initial_borrow] * ((3 if previous else 1) if ready else 1)
        roots = [("bind", 0), ("unbind", 0)]
        if case == "missing":
            expected.append(("missing", held))
        else:
            if held:
                expected.append(LEAVE)
            expected += roots
            if case == "busy":
                if ready and not previous:
                    expected += [
                        *TO_GD,
                        ("borrow", 0, MUT),
                        ("subscribe", 0),
                        ("borrow", 0, 0),
                    ] * self.late
                    casts += [0] * self.late
                    expected += TO_GD
                    casts.append(1)
                expected.append(("exclusive" if ready else "shared", 0))
            elif ready:
                casts += [MUT if previous else 0] * 6
                take = ("borrow", 0, MUT)
                give = ("borrow", 0, 0)
                subscribe = ("subscribe", 0)
                if previous:
                    expected += [take] + [*TO_GD, subscribe] * 6 + [give]
                else:
                    expected += [*TO_GD, take, subscribe, give] * 6
                expected.append(("drop", 0))
            else:
                expected += [("borrow", 0, 1)]
                if method == "process":
                    expected += roots * 2
                expected.append(("borrow", 0, 0))
        eq(self.events, expected)
        eq(self.casts, casts)
        eq(self.cast_arg, None)
        eq(self.lookups, expected.count(("enter", 0)) if self.inline_cast else 0)
        if self.original:
            loc = dict(
                missing=MISSING,
                busy=dict(ready=(536 + 8 * self.late, 26), process=(589, 58), draw=(608, 58)),
            )
            eq(self.loc, None if case == "normal" else loc[case][method])
        elif previous:
            loc = dict(
                missing=dict.fromkeys(ORIGINAL, (476, 30)),
                busy=dict(ready=(1042, 35), process=(1068, 31), draw=(1124, 35)),
            )
            eq(self.loc, None if case == "normal" else loc[case][method])

    def exercise(self, source):
        for method in ORIGINAL:
            missing = self.run(method, "missing")
            busy = self.run(method, "busy")
            busy_sites = [busy]
            if method == "ready" and not self.previous:
                busy_sites += [self.run(method, "busy", i) for i in range(1, 6)]
                eq(len(set(busy_sites)), 6)
            if not (self.original or self.previous):
                lines = source.read_text(encoding="utf-8").splitlines()
                pins = [(pos, "borrow_mut(" if method == "ready" else "borrow(") for pos in busy_sites]
                for (line, col), token in [(missing, "unwrap("), *pins]:
                    start = next(
                        i for i, v in enumerate(lines, 1) if v.startswith("    fn " + method + "(")
                    )
                    end = next(i for i, v in enumerate(lines, 1) if i > start and v == "    }")
                    eq(start <= line < end, True)
                    eq(lines[line - 1][col - 1 :].startswith(token), True)
            self.run(method, "normal")
            print(
                method,
                hex(self.entries[method]),
                "missing",
                missing,
                "busy",
                busy_sites,
                "writes",
                ["-1" if e[2] == MUT else str(e[2]) for e in self.events if e[0] == "borrow"],
            )


def negatives():
    for pc, old, new, method, case in (
        (0x4B2919, "41 b8 10 00 00 00", "41 b8 0f 00 00 00", "draw", "missing"),
        (0x4B4C94, "e8 f7 ae fc ff", "90 90 90 90 90", "process", "normal"),
        (0x4B4D68, "48 8b 8a c8 16 00 00", "48 8b 8a 68 16 00 00", "process", "normal"),
        (0x4B4373, "49 ff 47 10", "90 90 90 90", "ready", "normal"),
    ):
        s = Scope(None)
        eq(s.m.rd(pc, len(bytes.fromhex(old))), bytes.fromhex(old))
        s.m.wr(pc, bytes.fromhex(new))
        try:
            s.run(method, case)
        except AssertionError as e:
            if pc == 0x4B2919:
                eq(e.args[0], ("got", TARGET[:-1], "expected", TARGET))
            elif pc == 0x4B4C94:
                eq(s.m.rq(s.state + 32), 1)
                eq(e.args[0], ("got", 1, "expected", 0))
            elif pc == 0x4B4D68:
                eq(e.args[0], ("got", 4, "expected", 3))
                eq([s.m.rq(p) for p in s.refs], [4, 3, 2])
            else:
                eq(s.subs, 1)
                eq(s.events[-1], ("exclusive", 0))
                eq(s.m.rq(s.backend + 16), MUT)
                eq(s.casts, [0, 0, MUT])
                eq(e.args[0], ("got", False, "expected", True))
            print(f"rejected {pc:#x}", str(e))
        else:
            raise AssertionError(f"accepted {pc:#x}")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--negative", action="store_true")
    p.add_argument("--source", type=Path, default=REPO_ROOT / "src/entity_drawer.rs")
    for mode in ("player", "previous"):
        p.add_argument("--" + mode, type=Path, action="append", default=[])
    args = p.parse_args()
    Scope(None).exercise(args.source)
    for f in args.previous:
        Scope(f, True).exercise(args.source)
    for f in args.player:
        Scope(f).exercise(args.source)
    if args.negative:
        negatives()


if __name__ == "__main__":
    main()
