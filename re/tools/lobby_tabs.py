#!/usr/bin/env python3
"""Compare tab clicks in two 2.0.60 images and a symbols-intact Linux player.

The closure slot, class checks, setters and queue_free are simulated. Execute
WeakCaller, both show methods, GdCell borrowing and the real map walk. Observe
the row table at the callbacks, before each deletion resumes.
"""

import argparse
from pathlib import Path

from linux_oracle import LinuxOracle, _require
from lobby_control_oracle import MASK, SCOPE, SLOTS, words
from module_container_oracle import AndroidOracle
from plane_state_oracle import GodotCalls
from player_machine import Machine
from unicorn import UC_HOOK_CODE


class Stop(Exception):
    pass


def eq(actual, want):
    _require(actual == want, (actual, want))


class Tabs(GodotCalls):
    def __init__(self, image, previous=False):
        super().__init__(image)
        player = isinstance(image, Machine)
        self.group = 8 if self.arm else 16
        if not player:
            self.calls = (0x42443C, 0x424468) if self.arm else (0x3F0090, 0x3F0070)
            self.hook(0x4071D0, 0x38242C, self.button)
            self.hook(0x406020, 0x3839E0, self.list_handle)
            self.hook(0x4066C0, 0x383138, self.row)
            self.hook(0x89A570, 0x7B8860, self.pressed)
            self.hook(0x8AEA80, 0x7C9338, self.queue)
            self.hook(0x4979D0, 0x3EFC38, self.bind_error)
            self.hook(0x9252F0, 0x836C70, self.borrow_error)
            if not self.arm:
                eq([image.rq(p) for p in [0x9BC000, 0x9BA7E8, 0x9BA6D0]], [0x8CAAE0, 0x8CA920, 0x9252F0])
            release = 0x7EA0F8 if self.arm else 0x8CA920
        else:

            def find(*parts):
                (pc,) = {
                    a for a, n in image.symbols if all(t in n for t in parts) and n.endswith(parts[-1])
                }
                return pc

            def hook(pc, fn):
                if pc not in image.hooks:
                    self.uc.hook_add(UC_HOOK_CODE, image._dispatch, begin=pc, end=pc)
                image.hooks[pc] = lambda _: fn()

            self.calls = tuple(
                find("::graphwar_lobby_control::GraphwarLobbyControl", f">::new::{{closure#{i}}}")
                for i in [1, 2]
            )
            for ty, fn in [
                ("GraphwarButton", self.button),
                ("GraphwarLanVBox", self.list_handle),
                ("re_export::Node", self.row if previous else self.wrong_type),
                ("re_export::Control", self.wrong_type if previous else self.row),
            ]:
                sites = {a for a, n in image.symbols if n.endswith(f"::{ty}>>::check_rtti")}
                _require(sites, ty)
                for pc in sites:
                    hook(pc, fn)
            hook(image.pick("::BaseButton>::set_pressed"), self.pressed)
            hook(image.pick("::Node>::queue_free"), self.queue)
            hook(find("::bind_mut_failed::<", "::GraphwarLanVBox>"), self.bind_error)
            hook(image.pick("core::cell::panic_already_borrowed"), self.borrow_error)
            release = image.pick("::BorrowState>::decrement_mut")

        self.uc.hook_add(UC_HOOK_CODE, self.release, begin=release, end=release)

    def source(self):
        return self.e.rd(self.lan + 104, 1)[0]

    def cell_state(self):
        return self.e.rd(self.cell + 16, 24)

    def check_owner(self):
        eq(self.e.rd(self.rc, 24), words(2, 5, MASK))

    def button(self):
        eq(self.e.rd(self.arg(1), self.arg(2)), b"upcast_ref")
        self.button_arg = self.arg(0)

    def pressed(self):
        self.check_owner()
        eq(self.cell_state(), self.initial)
        eq(self.button_arg, self.arg(0))
        index = (self.arg(0) - self.rc - 48) // 24
        eq(self.arg(0), self.rc + 48 + index * 24)
        eq(self.e.rq(self.arg(0)), index + 1)
        self.events.append(("press", index, self.arg(1), self.source()))

    def list_handle(self):
        self.check_owner()
        eq(self.arg(0), self.rc + 96)
        eq(self.e.rd(self.arg(1), self.arg(2)), b"bind_mut")
        eq(self.cell_state(), self.initial)
        self.events.append(("bind", self.source()))

    def wrong_type(self):
        raise ValueError("unexpected row type: use --previous only for the Gd<Node> baseline")

    def row(self):
        self.check_owner()
        eq(self.cell_state(), words(0, 1, 0))
        name = self.e.rd(self.arg(1), self.arg(2)).decode()
        slot = self.e.rq(self.arg(0)) - 0x1000
        if name == "clone":
            eq(self.arg(0), self.ctrl - 48 * slot - 16)
        else:
            eq(name, "upcast_ref")
        self.events.append((name, slot))

    def queue(self):
        self.check_owner()
        eq(self.cell_state(), words(0, 1, 0))
        slot = self.e.rq(self.arg(0)) - 0x1000
        eq(self.e.rd(self.arg(0), 16), words(0x1000 + slot, 0x2000 + slot))
        if self.e.rq(self.lan + 80):
            eq(self.e.rq(self.lan + 56), self.ctrl)
            pending = tuple(i for i, t in enumerate(self.e.rd(self.ctrl, 32)) if t < 128)
            eq(pending, self.slots[self.slots.index(slot) :])
        self.events.append(("queue", slot, self.source(), self.e.rq(self.lan + 80)))

    def release(self, *_):
        self.check_owner()
        eq(self.arg(0 if self.arm else 1), self.cell + 16)
        eq(self.cell_state(), words(0, 1, 0))
        self.events.append(("release", self.source(), self.e.rq(self.lan + 80)))

    def bind_error(self):
        self.check_owner()
        eq(self.cell_state(), self.initial)
        raise Stop("list_busy")

    def borrow_error(self):
        eq(self.e.rd(self.rc, 16), words(2, 5))
        raise Stop("owner_busy")

    def run(self, old, target, slots, state):
        m = self.e
        self.events = []
        self.slots = tuple(slots)
        self.lan = m.alloc(176)
        m.wr(self.lan, bytes(176))
        m.wr(self.lan + 104, bytes([old]))
        # Model a cached instance binding, without an engine callback.
        self.cell = self.lan + 112
        self.initial = words(int(state == "list_shared"), int(state == "list_mut"), 0)
        m.wr(self.cell, words(0, self.lan) + self.initial)
        store = m.alloc(48)
        m.wr(store, words(self.cell).ljust(48, b"\0"))
        self.rc = m.alloc(120)
        refs = (
            words(0, 2, 0)
            if state == "expired"
            else words(1, 4, {"owner_shared": 1, "owner_mut": MASK}.get(state, 0))
        )
        m.wr(self.rc, refs + words(self.rc, *SCOPE, 1, 11, 111, 2, 22, 222, 3, 33, store))
        weak = m.alloc(8)
        m.wr(weak, words(self.rc))
        keys = self.table(self.lan + 56, 48, slots)
        self.ctrl = m.rq(self.lan + 56)
        eq(self.ctrl % 16, 0)
        # Keys are opaque. Only the value and control bytes participate in retain.
        for key, slot in zip(keys, slots):
            m.wr(key, words(slot << 16, 0, 0, 0, 0x1000 + slot, 0x2000 + slot))
        try:
            m.invoke(self.calls[target], weak, weak, 0)
        except Stop as exc:
            self.events.append(exc.args)
        else:
            eq(m.rd(self.rc, 24), refs)
            eq(self.cell_state(), self.initial)
        ctrl = m.rd(self.ctrl, 32)
        occupied = [i for i, t in enumerate(ctrl) if t < 128]
        eq(m.rq(self.lan + 56), self.ctrl)
        eq(m.rq(self.lan + 80), len(occupied))
        eq(m.rq(self.lan + 72), 28 - len(occupied) - ctrl.count(128))
        eq(m.rd(self.ctrl + 32, self.group), ctrl[: self.group])
        self.events.append(("after", self.source(), tuple(occupied)))
        return self.events, ctrl.count(128)


def expected(old, target, slots, state, group, previous=False):
    events = []
    dead = 0
    source = old
    left = tuple(slots)
    if state.startswith("owner"):
        events.append(("owner_busy",))
    elif state != "expired":
        events.extend([("press", 0, 1 - target, old), ("press", 1, target, old), ("bind", old)])
        if state.startswith("list"):
            events.append(("list_busy",))
        else:
            source = target
            if old != target:
                left = ()
                for i, slot in enumerate(slots):
                    if not previous:
                        events.append(("clone", slot))
                    events.extend(
                        [
                            ("upcast_ref", slot),
                            ("queue", slot, target, 0 if previous else len(slots) - i),
                        ]
                    )
                # Only use consecutive slots and a known sparse sample.
                if not previous and slots != SLOTS and len(slots) >= group:
                    dead = len(slots)
            events.append(("release", source, len(left)))
    events.append(("after", source, left))
    return events, dead


def exercise(image, previous=False, trace=False):
    t = Tabs(image, previous)
    patterns = [SLOTS, [0, 5]] + [list(range(n)) for n in (0, 1, 7, 8, 15, 16, 28)]
    rows = []
    for old in (0, 1):
        for target in (0, 1):
            for state in ("live", "expired", "owner_shared", "owner_mut", "list_shared", "list_mut"):
                for slots in patterns if state == "live" else [SLOTS]:
                    got = t.run(old, target, slots, state)
                    eq(got, expected(old, target, slots, state, t.group, previous))
                    rows.append(got[0])
                    if trace:
                        print(type(image).__name__, old, target, state, len(slots), got)
    eq(len(rows), 56)
    count = sum(ev[0] == "queue" for row in rows for ev in row)
    print(
        type(image).__name__, len(rows), "cases", count, "queue_free", "drain" if previous else "retain"
    )
    return rows


def check_mac():
    from macos_closures import direct_calls
    from macos_symbols import Mach, slices

    images = slices()
    eq(set(images), {"x86_64", "arm64"})
    for arch, blob in images.items():
        m = Mach(arch, blob, extra_crates=(b"godot", b"hashbrown"))

        def one(name):
            (pc,) = m.names[name]
            return pc

        cls = "godot_core::gen::classes::"
        ctl = cls + "control::re_export::Control"
        cast = m.names["<godot_core::obj::raw_gd::RawGd<" + ctl + ">>::check_rtti"]
        queue = one("<" + cls + "node::re_export::Node>::queue_free")
        expected_calls = [cast, cast, {queue}]

        def check(f, want):
            keep = set().union(*want)
            hits = [(pc, target) for pc, target in direct_calls(m, f) if target in keep]
            eq(len(hits), len(want))
            for (_, target), sites in zip(hits, want):
                _require(target in sites, (target, sites))
            print(arch, hex(f), [(hex(pc), hex(t)) for pc, t in hits])

        if arch == "x86_64":
            retain = one(
                "<hashbrown::map::HashMap<core::net::socket_addr::SocketAddr, godot_core::obj::gd::Gd<"
                + ctl
                + ">, std::hash::random::RandomState>>::retain::<<graphwarrust::graphwar_lan_vbox::GraphwarLanVBox>::set_room_source::{closure#0}>"
            )
            check(retain, expected_calls)
            expected_calls = [{retain}]
        for tab in ("local", "global"):
            check(
                one(f"<graphwarrust::graphwar_lobby_control::GraphwarLobbyControl>::show_{tab}_button"),
                expected_calls,
            )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--trace", action="store_true")
    ap.add_argument("--mac", action="store_true")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--previous", type=Path)
    group.add_argument("--player", type=Path)
    args = ap.parse_args()
    linux = exercise(LinuxOracle(), trace=args.trace)
    arm = exercise(AndroidOracle(), trace=args.trace)
    eq(linux, arm)
    if args.previous:
        before = exercise(Machine(args.previous), True, args.trace)
        eq(sum(a != b for a, b in zip(before, linux)), 16)
    if args.player:
        eq(exercise(Machine(args.player), False, args.trace), linux)
    if args.mac:
        check_mac()


if __name__ == "__main__":
    main()
