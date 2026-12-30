#!/usr/bin/env python3
"""Pair Linux long-press draw, including receiver acquisition and both guard lifetimes.

Use the original geometry fixture. Replace class checks, parent conversion, display,
elapsed time, canvas and mutable borrow operations. Give every weak read a new ID.
"""

import argparse
import json
import struct
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE

from gdext_layout import linux_player_layout
from long_press_oracle import APIS, OUT, STOPPED, Oracle
from player_machine import CX, DI, DX, R8, SI, Machine, rustc_196
from ready_copies import REF, eq, pack, target

OWNER = "::GraphwarLongPressAnimation as "
CONTROL = "::Control>>::"
ANIM = (6, 106)
SERVER = (9, 109)


class Panic(Exception):
    pass


class Draw(Machine):
    def __init__(self, path=None, previous=False, mutation=None):
        super().__init__(path or REF, reference=not path)
        self.previous = previous
        self.none = STOPPED if not path or rustc_196(path) else 0xFFFFFFFF
        self.anim = self.alloc(40)
        self.wr(self.anim, pack(1, *ANIM))

        def site(pc, suffix, cls=""):
            if not path:
                return pc
            options = {a for a, n in self.symbols if cls in n and n.endswith(suffix)}
            if len(options) > 1:
                options &= direct
            if len(options) != 1:
                raise ValueError((suffix, cls, options))
            (addr,) = options
            return addr

        direct = set()
        self.draw = site(0x4D8100, "::IControl>::draw", OWNER)
        if path:
            end = min(pc for pc, _ in self.symbols if pc > self.draw)
            direct = {
                target(self, ins)
                for ins in Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(
                    self.rd(self.draw, end - self.draw), self.draw
                )
                if ins[2] == "call"
            }
            layout = linux_player_layout(self, path)
            table, live = layout.binding, layout.live
        else:
            table, live = self.rq(0x9BA6B0), 0x14F0
            eq((table, self.rq(0x9BAC98)), (0x9C18F0, 0x3C2530))
        if mutation:
            pc, before, after = mutation
            eq(self.rd(pc, len(before)), before)
            eq(len(before), len(after))
            self.wr(pc, after)
        self.wr(table + live, b"\1")
        instance = self.alloc(16)
        self.wr(table + 0x460, pack(instance))
        self.hook(instance, self.instance)
        self.hook(site(0x89B170, "::InitTracker>::assert_constructed"), self.init)
        self.hook(site(0x8CF3E0, "::BindingStorage>::ensure_main_thread"), lambda u: None)
        self.hook(site(0x4066C0, CONTROL + "check_rtti"), self.control)
        self.hook(site(0x406300, "::DisplayServer>>::check_rtti"), self.server)
        self.hook(site(0x448F90, "::Control>", "::Node>>::owned_cast::<"), self.cast)
        if previous:
            cache = site(None, "::GodotClass>::class_id::CLASS_ID", OWNER)
            self.wr(cache, pack(0x357 << 32))
            self.hook(site(None, CONTROL + "is_dynamic_class"), self.dynamic)
            self.hook(site(None, "::GraphwarLongPressAnimation>>::check_rtti"), self.user)
        self.hook(site(0x4B19B0, "::WithBaseField>::base_mut", OWNER), self.acquire)
        self.hook(self.base_guard_drop(self.draw) if path else 0x47FB90, self.release)
        self.hook(
            site(
                self.rq(0x9BC1A8) if not path else None, "::Singleton>::singleton", "::DisplayServer as "
            ),
            self.singleton,
        )
        self.hook(site(self.rq(0x9BAFE8) if not path else None, "::Instant>::elapsed"), self.clock)
        self.hook(site(0x925430, "core::result::unwrap_failed"), lambda u: self.fail(u.reg_read(R8)))
        self.hook(site(0x925410, "core::option::unwrap_failed"), lambda u: self.fail(u.reg_read(DI)))
        for (slot, pc, _, name), cls in zip(
            APIS, ("Node", "Control", "Control", "DisplayServer", "Control", "CanvasItem"), strict=True
        ):
            if not path:
                eq(self.rq(slot), pc)
            suffix = name + ("_full" if name in ("window_get_size", "draw_arc") else "")
            self.hook(site(pc, f"::{cls}>::{suffix}"), getattr(self, name))

    def hook(self, pc, fn):
        eq(pc in self.hooks, False)
        self.hooks[pc] = fn
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

    def init(self, u):
        eq(u.reg_read(DI), self.anim)
        self.events.append("init")

    def instance(self, u):
        eq(u.reg_read(DI), ANIM[0])
        self.events.append("id")
        self.handle = (6, 300 + self.parents)
        return self.handle[1]

    def control(self, u):
        name = self.rd(u.reg_read(SI), u.reg_read(DX)).decode()
        ptr = u.reg_read(DI)
        if name in ("clone", "cast"):
            eq(self.previous, True)
            if name == "clone":
                eq(ptr, self.anim + 8)
            handle = ANIM
        else:
            eq(name, "upcast_ref")
            if self.guard:
                eq(ptr, self.guard + 24)
                handle = ANIM
            elif self.events[-1] == "parent_cast":
                handle = self.parent
            else:
                handle = self.handle
        eq(self.rd(ptr, 16), pack(*handle))
        self.events.append(name)

    def dynamic(self, u):
        eq(self.rd(u.reg_read(DI), 16), pack(*ANIM))
        eq(u.reg_read(SI) & 0xFFFF, 0x357)
        self.events.append("dynamic")
        return 1

    def user(self, u):
        eq(self.rd(u.reg_read(DI), 24), pack(*ANIM, 0))
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"upcast_ref")
        self.handle = ANIM
        self.events.append("user")

    def get_parent(self, u):
        eq(self.rd(u.reg_read(SI), 16), pack(*self.handle))
        p = self.row["parents"][self.parents]
        self.parent = p, 600 + self.parents
        self.wr(u.reg_read(DI), pack(int(p != 0), *self.parent))
        self.parents += 1
        self.events.append("parent")

    def cast(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), self.parent)
        self.wr(u.reg_read(DI), pack(int(self.parent[0] != 2), *self.parent))
        self.events.append("parent_cast")

    def get_position(self, u):
        self.events.append("position")
        eq(self.rd(u.reg_read(DI), 16), pack(2, 600))
        Oracle.vector(self, u, 2, self.row["p"])

    def get_size(self, u):
        self.events.append("size")
        eq(self.rd(u.reg_read(DI), 16), pack(2, 601))
        Oracle.vector(self, u, 2, self.row["s"])

    def singleton(self, u):
        self.events.append("singleton")
        u.reg_write(DX, SERVER[1])
        return SERVER[0]

    def server(self, u):
        eq(self.rd(u.reg_read(DI), 16), pack(*SERVER))
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"upcast_ref")
        self.events.append("server")

    def window_get_size(self, u):
        eq((self.rd(u.reg_read(DI), 16), u.reg_read(SI)), (pack(*SERVER), 0))
        u.reg_write(DX, 456)
        self.events.append("window")
        return self.row["window_width"] & 0xFFFFFFFF

    def get_global_position(self, u):
        eq(self.rd(u.reg_read(DI), 16), pack(*self.handle))
        Oracle.vector(self, u, 6, (self.row["global_x"], 123.5))
        self.events.append("global")

    def clock(self, u):
        self.events.append("elapsed")
        return Oracle.clock(self, u)

    def acquire(self, u):
        eq((self.guard, u.reg_read(SI)), (None, self.anim))
        self.guard = u.reg_read(DI)
        self.wr(self.guard + 24, pack(*ANIM))
        self.events.append("acquire")

    def draw_arc(self, u):
        eq(u.reg_read(DI), self.guard + 24)
        eq((u.reg_read(SI), u.reg_read(CX)), (30, 0))
        self.events.append("arc")
        Oracle.draw_arc(self, u)

    def release(self, u):
        eq(self.guard, u.reg_read(DI))
        self.guard = None
        self.events.append("release")

    def fail(self, loc):
        eq(self.rd(self.rq(loc), self.rq(loc + 8)), b"src/graphwar_long_press_animation.rs")
        raise Panic(self.u32(loc + 16), self.u32(loc + 20))

    def frame(self, row):
        self.row, self.arcs, self.events = row, [], []
        self.parents, self.guard, self.handle = 0, None, None
        self.elapsed = row["elapsed_ns"]
        self.wr(self.anim + 24, struct.pack("<QI", 15, self.none if self.elapsed is None else 789))
        panic = None
        try:
            self.invoke(self.draw, self.anim)
        except Panic as exc:
            panic = list(exc.args)
        eq(panic, row["panic"])
        eq(self.arcs, row["arcs"])
        eq(self.guard, None)
        eq(self.rq(self.anim + 24), 15)
        eq(self.u32(self.anim + 32), self.none if row["stopped"] else 789)
        expected = []
        handle = "init clone cast dynamic user" if self.previous else "init id upcast_ref"
        if self.elapsed is not None:
            for p, field in zip(row["parents"], ("position", "size"), strict=True):
                expected.extend(handle.split() + ["parent"])
                if not p:
                    break
                expected.append("parent_cast")
                if p != 2:
                    break
                expected.extend(["upcast_ref", field])
            else:
                expected.extend(("singleton server window " + handle + " global elapsed").split())
                expected.extend("acquire upcast_ref arc release".split() * 2)
        eq(self.events, expected)

    def check(self, rows):
        for row in rows:
            self.frame(row)
        print(f"draw={self.draw:#x} {len(rows)} frames; {self.events}")


def negative(row):
    for pc, before, after, why in (
        (0x44AC96, "4889c2", "4889da", "wrong weak ID"),
        (0x4D81D6, "ff15a4244e00", "909090909090", "missing second init"),
        (0x4D8490, "e8fb76faff", "9090909090", "borrow overlap"),
        (0x4D847E, "be1e000000", "be1f000000", "wrong arc resolution"),
    ):
        m = Draw(mutation=(pc, bytes.fromhex(before), bytes.fromhex(after)))
        try:
            m.frame(row)
        except ValueError as exc:
            actual, expected = exc.args[0]
            if pc == 0x44AC96:
                eq((actual, expected), (pack(6, 6), pack(6, 300)))
            elif pc == 0x4D81D6:
                eq(expected[7], "init")
                eq(actual, expected[:7] + expected[8:])
            elif pc == 0x4D8490:
                eq((actual, expected), ((m.guard, m.anim), (None, m.anim)))
                eq(bool(m.guard), True)
                eq(m.events[-1], "arc")
            else:
                eq((actual, expected), ((31, 0), (30, 0)))
            print(f"rejected {pc:#x} {why}")
        else:
            raise ValueError(f"accepted {why}")


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", required=True, action="store_true")
    cli.add_argument("--player", type=Path, action="append", default=[])
    cli.add_argument("--previous", type=Path, action="append", default=[])
    cli.add_argument("--negative", action="store_true")
    args = cli.parse_args()
    if not __debug__:
        cli.error("run without -O for the long-press oracle assertions")
    rows = [json.loads(line) for line in OUT.read_text().splitlines()]
    eq(len(rows), 26)
    Draw().check(rows)
    for path in args.player:
        Draw(path).check(rows)
    for path in args.previous:
        Draw(path, True).check(rows)
    if args.negative:
        negative(rows[5])


if __name__ == "__main__":
    main()
