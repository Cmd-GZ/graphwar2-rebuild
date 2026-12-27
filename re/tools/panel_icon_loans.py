#!/usr/bin/env python3
"""Check the play panel's icon loads and releases, Y state, and guard locations.

Run the real Linux controller with a replay client. Use synthetic texture
handles and Godot receivers. Stop at the panic entry on deliberate loan
conflicts. No process is attached and no renderer is invoked.
"""

import argparse
from itertools import product
from pathlib import Path
from struct import pack, unpack

from backend_subscription_player import q
from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from linux_oracle import _require as check
from panel_history import Panel
from player_machine import DI, DX, IP, SI, SP, module_getter
from unicorn import UC_HOOK_MEM_READ


class Conflict(Exception):
    pass


class Icons(Panel):
    def __init__(self, path=None):
        super().__init__(path)
        self.empty = None
        self.get_icons = set()
        self.set_icons = set()
        self.getters = set()
        self.setters = set()
        self.tick, self.mode = [
            self.cell(*pair)
            for pair in (
                (0x46AA50, "graphwar_tick_handler::GraphwarTickHandler"),
                (0x46ABC0, "graphwar_mode_manager::GraphwarModeManager"),
            )
        ]
        self.loader = self.rc(0x400)
        self.wr(self.ctrl + 16, q(self.loader))
        for k in (0x258, 0x268):
            self.wr(self.loader + k, q(k, k + 1))
        if self.ref:
            check(self.rq(0x9BB2F8) == 0x88DCC0, "init_ref")
        for a, n, cb in (
            (0x88DCC0, "::RefCounted>::init_ref", lambda u: self.resource(u, "ref") or 1),
            (
                self.rq(0x9BA8B8) if self.ref else 0,
                "::RefCounted>::unreference",
                lambda u: self.resource(u, "drop") or 0,
            ),
            (self.rq(0x9BAD68) if self.ref else 0, "::InstanceId>::lookup_validity", self.valid),
            (self.rq(0x9BB040) if self.ref else 0, "::Button>::get_button_icon", self.get_icon),
            (
                0x3EC6F0,
                "::Button>::set_button_icon::<&godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>>",
                self.set_icon,
            ),
            (self.rq(0x9BB048) if self.ref else 0, "::BaseButton>::is_disabled", self.disabled),
            (self.rq(0x9BB050) if self.ref else 0, "::BaseButton>::set_disabled", self.disable),
            (
                self.rq(0x9BAFE8) if self.ref else 0,
                "<std::time::Instant>::elapsed",
                lambda u: u.reg_write(DX, 0) or 0,
            ),
            (
                self.rq(0x9BA878) if self.ref else 0,
                "core::cell::panic_already_mutably_borrowed",
                self.conflict,
            ),
        ):
            self.bind(a if self.ref else self.pick(n), cb)
        casts = (
            [0x407580]
            if self.ref
            else [
                a
                for a, n in self.symbols
                if "::RawGd<" in n
                and n.endswith(
                    (
                        "::Button>>::check_rtti",
                        "::Texture2D>>::check_rtti",
                        "::RefCounted>>::check_rtti",
                    )
                )
            ]
        )
        for a in casts:
            self.bind(a, lambda _: 0)
        self.uc.hook_add(
            UC_HOOK_MEM_READ, self.read_pause, begin=self.tick + 64, end=self.tick + 67
        )
        self.uc.ctl_flush_tb()

    def bind(self, a, cb):
        if a in self.hooks:
            self.hooks[a] = cb
        else:
            self.hook(a, cb)

    def cell(self, orig, suffix):
        pc, addr = (
            (orig, self.registry + 24)
            if self.ref
            else module_getter(self, "gw2_rebuild::" + suffix, self.registry, self.client)
        )
        cell = self.invoke(pc, addr)
        check(self.rq(cell) == 2 and self.rq(cell + 16) == 0, suffix)
        self.wr(cell, q(1))
        return cell

    def on_tick(self, u, pc, *_):
        if self.reading:
            self.lookups += 1
            if self.lookups == 3:
                check(
                    u.reg_read(DI) == self.registry + 24 and self.rq(self.registry + 16) == 1,
                    "third tick",
                )
                self.events.append(("tick",))

    def read_pause(self, u, access, p, n, v, extra):
        if self.lookups == 3:
            check((p, n) == (self.tick + 64, 4), ("pause", p, n))
            if self.empty is None:
                pc = u.reg_read(IP)
                op = next(Cs(CS_ARCH_X86, CS_MODE_64).disasm(self.rd(pc, 15), pc))
                check(op.mnemonic == "cmp", ("clock field comparison", hex(pc), op.mnemonic))
                self.empty = int(op.op_str.split(", ")[-1], 0) & 0xFFFFFFFF
                check(self.empty in (10**9, 0xFFFFFFFF), ("invalid None tag", self.empty))
            self.events.append(("pause",))

    def conflict(self, u):
        slot = u.reg_read(DI)
        ptr, n, line, col = unpack("<QQII", self.rd(slot, 24))
        check(
            self.rd(ptr, n) == b"src/graphwar_play_screen_control.rs" and line and col, "source"
        )
        raise Conflict(line, col)

    def record(self, op, value):
        y = op in ("disabled", "disable")
        check((self.rq(self.tick), self.rq(self.mode)) == ((1, 2) if y else (2, 1)), ("rc", op))
        check(
            self.rq(self.tick + 16) == self.rq(self.registry + 16) == 0
            and self.rq(self.mode + 16) == (2**64 - 1 if self.fault == "mode" else 0),
            ("loan", op),
        )
        self.events.append((op, value, self.rq(self.loader + 16)))

    def resource(self, u, op, reg=DI):
        p = u.reg_read(reg)
        value = self.rq(p)
        check(self.rq(p + 8) == value + 1, ("texture", op, value, self.rq(p + 8)))
        self.record(op, value)

    def valid(self, u):
        self.record("valid", u.reg_read(DI))
        return 1

    def get_icon(self, u):
        check(u.reg_read(SI) == self.ctrl + 104, "get_icon receiver")
        self.get_icons.add(self.rq(u.reg_read(SP)))
        self.record("get", self.icon)
        self.wr(u.reg_read(DI), q(bool(self.icon), self.icon, self.icon + 1))

    def set_icon(self, u):
        check(u.reg_read(DI) == self.ctrl + 104, "set_icon receiver")
        self.set_icons.add(self.rq(u.reg_read(SP)))
        self.resource(u, "set", SI)

    def disabled(self, u):
        check(u.reg_read(DI) == self.ctrl + 120, "disabled receiver")
        self.record("disabled", self.flag)
        self.getters.add(self.rq(u.reg_read(SP)))
        return self.flag

    def disable(self, u):
        check(u.reg_read(DI) == self.ctrl + 120, "disable receiver")
        self.record("disable", u.reg_read(SI) & 0xFF)
        self.setters.add(self.rq(u.reg_read(SP)))

    def run(self, nanos, current, mode, disabled, fault=None):
        self.events = []
        self.flag = disabled
        self.icon = current
        self.wr(self.tick + 64, pack("<I", nanos))
        self.wr(self.mode + 50, bytes([mode]))
        self.fault = fault
        if fault:
            self.wr(getattr(self, fault) + 16, q(2**64 - 1))
        start = self.blocks.copy()
        try:
            self.frame()
        except Conflict as e:
            check(fault, ("unexpected panic", e))
            return e.args
        check(not fault, "missing loan conflict")
        check(self.rq(self.loader + 16) == 0, "loader borrow leaked")
        check(self.blocks == start and self.rq(self.tick) == self.rq(self.mode) == 1, "leak")


def expected(texture, current, mode, flag):
    ops = [("tick",), ("pause",), ("ref", texture, 1), ("get", current, 0), ("ref", texture, 0)]
    if current:
        ops.extend([("valid", current + 1, 0), ("valid", texture + 1, 0)])
    ops.append(("drop", texture, 0))
    if current:
        ops.append(("drop", current, 0))
    if current != texture:
        ops.append(("set", texture, 0))
    ops += [("drop", texture, 0), ("disabled", flag, 0)]
    if mode == flag:
        ops.append(("disable", 1 - mode, 0))
    return ops


def verify(path=None, previous=False, split_y=False, split_icons=False):
    g = Icons(path)
    count = 0
    for ns, cur, mode, flag in product(
        (0, 1, 16666667, 999999999, None), (0, 0x258, 0x268), (0, 1), (0, 1)
    ):
        g.run(g.empty if ns is None else ns, cur, mode, flag)
        want = expected(0x268 if ns is None else 0x258, cur, mode, flag)
        check(g.events == want, (path, ns, cur, mode, flag, g.events, want))
        count += 1
    check(g.empty is not None)
    if not path:
        check(g.empty == 10**9)
        check(g.getters == {0x3DE32F, 0x3DE352} and g.setters == {0x3DE379})
        check(g.get_icons == {0x3DDD5B, 0x3DDF00} and g.set_icons == {0x3DE10F, 0x3DE23A})
    if previous or split_icons:
        check(
            len(g.get_icons) == len(g.set_icons) == (1 if previous else 2),
            ("icon call sites", g.get_icons, g.set_icons),
        )
    if previous or split_y:
        check(len(g.getters) == (1 if previous else 2), ("Y call sites", g.getters))
    print(
        f"{count} states, None={g.empty:#x}, icon getter/setter and Y getter/setter return PCs",
        sorted(map(hex, g.get_icons)),
        sorted(map(hex, g.set_icons)),
        sorted(map(hex, g.getters)),
        sorted(map(hex, g.setters)),
    )
    offsets = []
    for ns, fault in ((0, "loader"), (g.empty, "loader"), (g.empty, "mode")):
        # Leave the injected borrow and guest panic frame in an isolated VM.
        f = Icons(path)
        site = f.run(ns, 0, 0, 0, fault)
        if fault == "loader":
            want = [("tick",)] if previous else [("tick",), ("pause",)]
        else:
            want = expected(0x268, 0, 0, 0)[:-2]
        check(f.events == want, ("operations before conflict", ns, fault, site, f.events, want))
        offsets.append(site)
    if not path:
        check(offsets == [(530, 54), (535, 54), (544, 42)], offsets)
    a, b, c = offsets
    if previous:
        check(a == b and b != c, offsets)
    else:
        check(a[0] < b[0] < c[0], offsets)
    print("loader (paused / running), mode conflicts", offsets)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--previous", action="append", type=Path, default=[])
    p.add_argument("--player", action="append", type=Path, default=[])
    p.add_argument(
        "--split-y", action="store_true", help="Require two player call sites for the Y query"
    )
    p.add_argument(
        "--split-icons",
        action="store_true",
        help="Require two player getter and setter call sites for icons",
    )
    args = p.parse_args()
    verify()
    for path in args.previous:
        verify(path, previous=True)
    for path in args.player:
        verify(path, split_y=args.split_y, split_icons=args.split_icons)
