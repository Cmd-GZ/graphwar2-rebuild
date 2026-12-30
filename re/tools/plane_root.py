#!/usr/bin/env python3
"""Compare GraphwarPlane root lookup during redraw, resizing and frame transforms.

Execute the Linux callbacks up to the first root bind, the unwrap failure
or a clean early return. Godot calls, casts and the tree search are stubs.
The cell transitions, partial-update vector, and caller branches run in guest code.
"""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_XMM0 as X0, UC_X86_REG_XMM1 as X1

from entity_root import REF, Scope
from gdext_layout import linux_player_layout
from player_machine import CX, DI, DX, SI, R8, SP, Machine, player_elf_machines
from setup_pair import (
    BASE,
    BASE_MUT,
    CLONE,
    CONTROL,
    INIT,
    LEAVE,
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

ALT = 0x314159
PLANE = "gw2_rebuild::graphwar_plane::GraphwarPlane"
ORIGINAL = dict(ready=0x4B7A70, process=0x4B83F0, draw=0x4B5DF0, on_resized=0x4BDDB0)
MISSING = dict(ready=(218, 129), process=(254, 133), draw=(274, 129))
FIND = dict(ready=0x4B7B96, process=0x4B84C4, draw=0x4B5E96)
WEAK = dict(ready=0x4B7B1F, process=0x4B8452, draw=0x4B5E1A)
FULL = struct.pack("<4i", 0, 0, 1000, 600)
REGIONS = struct.pack("<8i", 34, 32, 45, 67, 15, 92, 181, 121)
CHILDREN = {0xC8: "AxisDrawer", 0xE0: "EntityDrawer", 0xF8: "EffectDrawer"}
SIZES = ((0x44321000, 0x43D5E000), (0x80000000, 0), (0x432A0001, 0x434FFFFF))


class Plane(Scope):
    def __init__(self, path, previous):
        self.original = path is None
        self.previous = previous
        m = self.m = Machine(path or REF, reference=self.original)
        self.scene = m.alloc(0x150)
        self.state = self.scene + 0x110
        self.storage = m.alloc(16)
        m.wr(self.storage, q(self.state))
        self.initial = q(0, self.scene, 0, 1, 0, 0)
        self.data = m.alloc(32)
        m.wr(self.scene + 0x68, q(0, *OBJ))
        for off in CHILDREN:
            m.wr(self.scene + off, q(off, off + 1, off + 2))
        if self.original:
            self.entries = ORIGINAL
            self.table, live = m.rq(0x9BA6B0), 0x14F0
        else:
            layout = linux_player_layout(m, path)
            self.table, live = layout.binding, layout.live
            prefix = "<" + PLANE + " as godot_core::gen::classes::control::re_export::IControl>::"
            self.entries = {k: m.one(prefix + k) for k in MISSING}
            self.entries["on_resized"] = m.one("<" + PLANE + ">::on_resized")
        m.wr(self.table + live, b"\1")

        def hook(pc, fn, trace=False):
            if trace:
                m.uc.hook_add(UC_HOOK_CODE, lambda u, *_: fn(u), begin=pc, end=pc)
            else:
                eq(pc in m.hooks, False)
                m.hooks[pc] = fn
                m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)

        def slot(where, fn):
            pc = m.alloc(16)
            m.wr(self.table + where, q(pc))
            hook(pc, fn)

        def pair(orig, suffix, fn, trace=False):
            pcs = {orig} if self.original else {p for p, n in m.symbols if n.endswith(suffix)}
            if not pcs:
                raise AssertionError(suffix)
            for pc in pcs:
                hook(pc, fn, trace)

        def got(offset):
            return m.rq(offset) if self.original else None

        pair(got(0x9BA680), "::InitTracker>::assert_constructed", self.init)
        pair(got(0x9BA6A8), "::BindingStorage>::ensure_main_thread", lambda _: 0)
        pair(0x4066C0, "::RawGd<" + CONTROL + ">>::check_rtti", self.rtti)
        pair(0x44AC60, "::Gd<" + CONTROL + ">>::from_obj_sys_weak", self.weak)
        pair(0x447E20, "::Gd<" + CONTROL + ">>::owned_cast::<" + NODE + ">", self.owned)
        pair(0x44B7F0, "::Gd<" + CONTROL + ">>::cast::<" + PLANE + ">", self.cast)
        pair(0x3AB590, "::get_node_by_name::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>", self.lookup)
        pair(0x4095A0, "::GraphwarRootNode>>::bind", self.bind)
        pair(0x3A0FB0, "::Object>::connect::<&str>", self.connect)
        pair(got(0x9BA870), "core::option::unwrap_failed", self.missing_root)
        pair(got(0x9BBE88), "::BorrowState>::set_inaccessible", self.enter, True)
        pair(got(0x9BBF10), "::BorrowState>::unset_inaccessible", self.leave, True)
        pair(got(0x9BB000), "::Control>::get_size", self.get_size)
        pair(got(0x9BC0C8), "::Control>::set_size_full", self.set_size)
        pair(got(0x9BAA60), "::CanvasItem>::queue_redraw", self.redraw)
        for pc, cls in zip((0x406D20, 0x407030, 0x406520), CHILDREN.values(), strict=True):
            pair(pc, "::" + cls + ">>::check_rtti", self.child_rtti)
        if self.original:
            hook(0x4362F0, self.make)
        else:
            for pc, n in m.symbols:
                if n.endswith("::Gd<" + PLANE + ">>::owned_cast::<" + NODE + ">"):
                    hook(pc, self.owned_setup)
                if n.endswith(
                    (
                        "::from_object_method::<" + PLANE + ", &str>",
                        "::from_object_method::<" + CONTROL + ", &str>",
                    )
                ):
                    hook(pc, self.make)
            hook(
                m.one(
                    "<&str as godot_core::meta::args::as_arg::AsArg<godot_core::builtin::strings::string_name::StringName>>::into_arg"
                ),
                self.name,
            )
        slot(0xB08, self.make_raw)
        slot(0xB10, self.drop)
        slot(0x1228, lambda _: 0)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.length, begin=self.scene + 0x60, end=self.scene + 0x67)
        m.uc.ctl_flush_tb()

    def init(self, u):
        eq(u.reg_read(DI), self.scene + 0x68)
        self.event("init")

    def cast(self, u):
        Probe.cast(self, u)

    def caller(self, u, pc, callee):
        m = self.m
        ret = m.rq(u.reg_read(SP))
        eq(ret, pc + 5)
        eq(m.rd(pc, 1), b"\xe8")
        eq(ret + int.from_bytes(m.rd(pc + 1, 4), "little", signed=True), callee)

    def weak(self, u):
        if self.original:
            if self.query:
                site = WEAK[self.method]
            elif self.m.rq(self.state + 32):
                site = 0x4B15C1
            elif self.method == "ready" and len(self.events) == 1:
                site = 0x4B7A94
            else:
                site = 0x4BDDCC
            self.caller(u, site, 0x44AC60)
        result = super().weak(u)
        if self.alter and self.query:
            u.reg_write(DX, ALT)
        return result

    def rtti(self, u):
        if self.alter and self.query and not self.previous:
            eq(self.m.rd(u.reg_read(DI), 16), q(OBJ[0], ALT))
            self.event("rtti", self.text(u))
        else:
            Probe.rtti(self, u)

    def owned(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), (OBJ[0], ALT if self.alter else OBJ[1]))
        self.event("node")
        self.m.wr(u.reg_read(DI), q(0, OBJ[0], u.reg_read(DX)))

    def lookup(self, u):
        if self.original:
            self.caller(u, FIND[self.method], 0x3AB590)
        eq(u.reg_read(SI), OBJ[0])
        eq(self.text(u, CX, R8), TARGET)
        self.target_id = u.reg_read(DX)
        self.event("find", TARGET)
        self.m.wr(u.reg_read(DI), bytes(32) if self.missing else q(1, *BASE))

    def child_rtti(self, u):
        eq(self.text(u), "upcast_ref")
        self.event("child", u.reg_read(DI) - self.scene)

    def get_size(self, u):
        eq(self.m.rd(u.reg_read(DI), 16), q(*OBJ))
        self.event("size")
        u.reg_write(X0, self.size[0])
        u.reg_write(X1, self.size[1])

    def set_size(self, u):
        # All three children receive the first size even if the parent changes.
        off = u.reg_read(DI) - self.scene
        eq(self.m.rd(self.scene + off, 24), q(off, off + 1, off + 2))
        eq((u.reg_read(X0) & 0xFFFFFFFF, u.reg_read(X1) & 0xFFFFFFFF), self.request)
        eq(u.reg_read(SI) & 0xFF, 0)
        eq(self.m.rd(self.scene + 0x50, 24), self.header)
        eq(self.m.rd(self.data, 32), REGIONS)
        self.event("set", off)
        self.size = (0x437B0000, 0x42F00000)

    def length(self, u, op, addr, width, value, data):
        eq((addr, width), (self.scene + 0x60, 8))
        if value == 1:
            self.query = True
            eq(self.m.rd(self.m.rq(self.scene + 0x58), 16), FULL)
        self.event("len", value)

    def redraw(self, u):
        eq(self.m.rd(u.reg_read(DI), 16), q(*OBJ))
        self.event("redraw")
        self.query = True

    def connect(self, u):
        super().connect(u)
        return self.error

    def bind(self, u):
        eq(self.m.rd(u.reg_read(DI), 24), q(*BASE))
        self.event("bind")
        raise Boundary("bind")

    def missing_root(self, u):
        p = u.reg_read(DI)
        m = self.m
        eq(m.rd(m.rq(p), m.rq(p + 8)), b"src/graphwar_plane.rs")
        self.loc = struct.unpack("<II", m.rd(p + 16, 8))
        self.event("missing")
        raise Boundary("missing")

    def run(self, method, missing=False, n=2, error=0, size=SIZES[0], fresh=False, alter=False):
        self.method = method
        self.events = []
        self.loc = None
        self.missing = missing
        self.request = self.size = size
        self.error = error
        self.alter = alter
        self.query = method == "draw"
        self.target_id = OBJ[1]
        m = self.m
        m.wr(self.data, REGIONS)
        self.header = q(2, self.data, n) if not fresh else q(0, 4, 0)
        m.wr(self.scene + 0x50, self.header)
        m.wr(self.state, self.initial)
        expected = []
        if method == "ready":
            expected += TO_GD if self.previous else [INIT, ("weak", 0)]
            expected += [("make", 0), *BASE_MUT, UPCAST, ("connect", 1), LEAVE]
        resizing = method in ("ready", "on_resized")
        if resizing:
            expected += [INIT, ("weak", 0), ("rtti", 0, "upcast_ref"), ("size", 0)]
            for offset in CHILDREN:
                expected += [("child", 0, offset), ("set", 0, offset)]
            expected += [("len", 0, 0), ("len", 0, 1)]
        if method == "process":
            expected += [*BASE_MUT, UPCAST, ("redraw", 1), LEAVE]
        lookup = method in ("draw", "ready") or method == "process" and n > 0
        if lookup:
            expected += (
                [*TO_GD, ("node-setup", 0)] if self.previous else [INIT, ("weak", 0), CLONE, ("node", 0)]
            )
            expected += [("find", 0, TARGET), ("missing" if missing else "bind", 0)]
        try:
            m.invoke(self.entries[method], self.scene)
        except Boundary as e:
            eq(e.args, ("missing" if missing else "bind",))
            eq(lookup, True)
        else:
            eq(lookup, False)
        eq(m.rd(self.state, 48), self.initial)
        eq(self.events, expected)
        eq(self.target_id, ALT if alter and lookup and not self.previous else OBJ[1])
        eq(self.loc is not None, lookup and missing)
        if self.original and lookup and missing:
            eq(self.loc, MISSING[method])
        if resizing:
            ptr, cap = m.rq(self.scene + 0x58), m.rq(self.scene + 0x50)
            eq(m.rq(self.scene + 0x60), 1)
            eq(m.rd(ptr, 16), FULL)
            if fresh:
                eq(cap >= 1 and ptr in m.blocks, True)
                m.discard(ptr, cap * 16, 4)
            else:
                eq((cap, ptr), (2, self.data))
                eq(m.rd(ptr + 16, 16), REGIONS[16:])
        else:
            eq(m.rd(self.scene + 0x50, 24), self.header)
            eq(m.rd(self.data, 32), REGIONS)
        return self.loc, self.target_id


def install_plane_root(m, symbols, register=None):
    """Supply just the root lookup to other player probes after the old helper disappeared.

    Their own weak handle stub returns (1, 2). Preserve the real backend Rc clone
    and the release of the shared guard in each caller.
    """
    from setup_pair import WRITER

    root = m.alloc(0x1720)
    guard = m.alloc(64)
    bias = 0x1500 if any(name == WRITER for _, name in symbols) else 0
    m.wr(root + bias + 0x168, q(m.owner))
    m.wr(guard, bytes(64))

    def node(u):
        eq((u.reg_read(SI), u.reg_read(DX)), (1, 2))
        m.wr(u.reg_read(DI), q(0, 1, 2))

    def lookup(u):
        eq((u.reg_read(SI), u.reg_read(DX)), (1, 2))
        eq(m.rd(u.reg_read(CX), u.reg_read(R8)), b"GraphwarRootNode")
        m.wr(u.reg_read(DI), q(1, *BASE))

    def bind(u):
        eq(m.rd(u.reg_read(DI), 24), q(*BASE))
        eq(m.rq(guard + 16), 0)
        m.wr(guard + 16, q(1, 0, 0, 0))
        u.reg_write(DX, root)
        return guard

    for name, fn in [
        ("::Gd<" + CONTROL + ">>::owned_cast::<" + NODE + ">", node),
        ("::get_node_by_name::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>", lookup),
        ("::GraphwarRootNode>>::bind", bind),
    ]:
        [pc] = {pc for pc, symbol in symbols if symbol.endswith(name)}
        eq(pc in m.hooks, False)
        if register is None:
            m.hooks[pc] = fn
        else:
            register(pc, fn)


def locations(locs, previous):
    eq(set(locs), set(MISSING))
    lines = [locs[k][0] for k in MISSING]
    eq(len(set(locs.values())), 1 if previous else 3)
    if not previous:
        eq(lines[0] < lines[1] < lines[2], True)


def exercise(path, previous):
    plane = Plane(path, previous)
    count = 0
    seen = {}
    changed = 0

    def case(method, **kw):
        nonlocal count, changed
        loc, target_id = plane.run(method, **kw)
        if loc is not None:
            eq(seen.setdefault(method, loc), loc)
        changed += target_id == ALT
        count += 1

    for size in SIZES:
        for fresh, n in [(True, 0), (False, 0), (False, 2)]:
            case("on_resized", size=size, n=n, fresh=fresh)
            for err in (0, 31):
                for missing in (False, True):
                    case("ready", size=size, error=err, missing=missing, n=n, fresh=fresh)
    for missing in (False, True):
        for n in (0, 1, 2):
            case("process", missing=missing, n=n)
        case("draw", missing=missing)
        # Only the Control weak handle produced for lookup sees the new ID.
        # This perturbation separates a fresh read from a cached user-class ID.
        for k in MISSING:
            case(k, missing=missing, alter=True)
    eq((count, changed), (59, 0 if previous else 6))
    locations(seen, previous)
    print("entries", {k: hex(v) for k, v in plane.entries.items()})
    print("missing", seen, "cases", count, "changed query IDs", changed)
    return seen


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    for arg in ("previous", "player"):
        parser.add_argument("--" + arg, type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    paths = player_elf_machines(args.previous, args.player)
    eq(all(arch == 62 for arch in paths.values()), True)
    exercise(None, False)
    for path in paths:
        exercise(path, path in args.previous)
    print("PASS", 1 + len(paths), "images, 59 cases each")


if __name__ == "__main__":
    main()
