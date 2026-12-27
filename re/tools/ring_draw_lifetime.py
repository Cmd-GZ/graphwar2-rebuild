#!/usr/bin/env python3
"""Compare 2.0.60 ring inputs and rendering arguments in two Linux guest images.

Feed synthetic events to the 22-manager clients. Keep the actual tick getters
and draw calls. Substitute either the host time or the frozen instant, plus
scene lookup, packed array and engine APIs. Trace BaseMut entry and release
at the mock boundaries. No wall time or rendering needed.
"""

import argparse
from pathlib import Path
from struct import pack, unpack

from entity_ring_oracle import Ring, frames
from gdext_layout import linux_player_layout
from input_signal_lifetime import Player
from level_generator_oracle import Oracle as Generator
from linux_oracle import LinuxOracle
from linux_oracle import _require as check
from plane_oracle import PlaneOracle
from player_client_machine import PlayerRoom
from player_machine import CX, DI, DX, R8, R9, SI, XMM0, rustc_196
from setup_pair import CONTROL, NODE, WRITER
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

MASK = 2**64 - 1
S = 10**9
TICK = 16_666_666


def Q(*a):
    return pack("<" + "Q" * len(a), *a)


def fl(x):
    return unpack("<d", pack("<Q", x & MASK))[0]


def x32(u, n):
    return [u.reg_read(XMM0 + i) & 0xFFFFFFFF for i in range(n)]


def timers(m):
    return sorted((m.u32(p), m.rq(p + 8)) for p in LinuxOracle.buckets(m, m.scene + 24, 16))


def transform(m, u):
    if not m.legacy:
        m.receiver(u, "transform")
        prefix = ["wrapper"] if m.wrapped else ["base", "clone", "cast", "root", "end", "bind"]
        if m.before_view:
            expected = ["upcast_ref", "size", "team", "base", "upcast_ref", "transform"]
        else:
            expected = ["base", "clone", "upcast_ref", "size", "team", "upcast_ref", "transform"]
        check(m.pre == prefix + expected, ("view", m.pre, prefix + expected))
        check(m.view_guard is not None, "transform outside BaseMut")
        check((u.reg_read(DI) == m.size_arg) != m.before_view, ("receiver", m.pre))
    # Require the guard drop as the first post-transform operation in draw().
    m.ops.clear()
    m.views.append(tuple(x32(u, 5)))


class Packed:
    def render(self, value):
        # Replay and live-room probes can enter with their own clock state.
        self.pre = []
        self.view_guard = self.upcast = self.size_arg = None
        count = self.rq(self.owner)
        state = self.render_frame(value)
        check(self.rq(self.owner) == count and self.rq(self.owner + 16) == 0, "backend not restored")
        if not self.wrapped:
            check(self.rq(self.guard + 16) == 0, "root still borrowed")
        if not self.legacy:
            check(self.view_guard is None and self.pre[-1:] == ["end"], ("view release", self.pre))
        return state

    def sincos(self, u):
        self.trig.append(u.reg_read(XMM0) & MASK)
        return Generator.sincos(self, u)

    # Engine doubles carry opaque array identities through the guest's
    # copies and releases. Check every argument at the call boundary.
    def start_arrays(self, slots=None):
        self.ops = []
        for name, n in (("vector2::Vector2", 2), ("color::Color", 4)):
            prefix = (
                name + " as godot_core::builtin::collections::packed_array_element::PackedElement>::"
            )
            for suffix, fn in (
                ("ffi_default", self.empty),
                ("op_push_back", self.push),
                ("ffi_to_variant", self.convert),
                ("ffi_destroy", self.drop),
            ):
                pc = self.pick(prefix + suffix) if slots is None else self.rq(next(slots))
                (self._hook if slots is None else self.hook)(pc, lambda u, fn=fn, n=n: fn(u, n))
        if slots is None:
            self._hook("::Object>::call::<&str>", self.invoke_polygon)
            self._hook("::variant::Variant as core::ops::drop::Drop>::drop", self.release)
        else:
            self.hook(0x3A01A0, self.invoke_polygon)
            self.hook(self.rq(0x9BA720), self.release)

    def empty(self, u, n):
        self.ops.append(("new", n))
        self.wr(u.reg_read(DI), Q(self.alloc(n * 12), 0))

    def push(self, u, n):
        self.ops.append(("push", n))
        a, b = u.reg_read(DI), u.reg_read(SI)
        p, i = unpack("<2Q", self.rd(a, 16))
        check(self.u32(b) == 0 and i < 3, (n, i, self.u32(b)))
        self.wr(p + i * 4 * n, self.rd(b + 4, n * 4))
        self.wr(a + 8, Q(i + 1))
        return 1

    def convert(self, u, n):
        self.ops.append(("convert", n))
        p, i = unpack("<2Q", self.rd(u.reg_read(DI), 16))
        check(i == 3)
        self.wr(u.reg_read(SI), Q(n, p, i))

    def drop(self, u, n):
        self.ops.append(("drop", n))
        check(self.rq(u.reg_read(DI) + 8) == 3)

    def invoke_polygon(self, u):
        check(u.reg_read(CX) == 12 and self.rd(u.reg_read(DX), 12) == b"draw_polygon")
        check(u.reg_read(R9) == 2)
        n, p, i, m, c, j = unpack("<6Q", self.rd(u.reg_read(R8), 48))
        check((n, i, m, j) == (2, 3, 4, 3))
        self.ops.append(("call", 0))
        self.wr(u.reg_read(DI), Q(7, 0, 0))
        pts = [list(unpack("<2I", self.rd(p + i * 8, 8))) for i in range(3)]
        cs = [list(unpack("<4I", self.rd(c + i * 16, 16))) for i in range(3)]
        check(cs[0] == cs[1] == cs[2])
        self.order.append("p")
        if isinstance(self, Ring):
            self.arrows[-1].update(points=pts, rgba=cs[0])
        else:
            self.arrows.append(dict(points=pts, rgba=cs[0]))

    def release(self, u):
        self.ops.append(("release", self.rq(u.reg_read(DI))))

    def enter_guard(self, u, guard=(0, 0, 0)):
        check(self.view_guard is None, ("missing view release", self.pre))
        if not self.views and not self.legacy:
            if self.pre:
                self.borrowed()
            check(u.reg_read(SI) == self.scene, self.pre)
            self.view_guard = u.reg_read(DI)
            self.pre.append("base")
        self.ops.append(("base", 0))
        self.wr(u.reg_read(DI), Q(*guard, 1, 2))

    def unguard(self, u):
        if self.view_guard is not None:
            check(self.view_guard == u.reg_read(DI), ("guard", self.pre))
        self.finish_guard()

    def finish_guard(self):
        if self.view_guard is not None:
            self.view_guard = None
            self.pre.append("end")
        self.ops.append(("end", 0))

    def rtti(self, u):
        if not self.views and not self.legacy:
            verb = self.rd(u.reg_read(SI), u.reg_read(DX)).decode()
            p = u.reg_read(DI)
            if verb == "clone":
                check(self.view_guard is not None and p == self.view_guard + 24, self.pre)
            if verb == "upcast_ref":
                self.upcast = p
            self.pre.append(verb)

    def borrowed(self):
        check(self.rq(self.owner + 16) == 1, ("backend borrow", self.pre))
        if not self.wrapped:
            check(self.rq(self.guard + 16) == 0, ("root borrow", self.pre))

    def receiver(self, u, call):
        self.borrowed()
        p = u.reg_read(DI)
        check(p == self.upcast, (call, self.pre))
        if not self.before_view:
            check(self.view_guard is not None and p != self.view_guard + 24, (call, self.pre))
            check(self.rd(p, 16) == Q(1, 2), self.pre)
        self.pre.append(call)

    def size(self, u):
        if not self.legacy:
            self.receiver(u, "size")
            self.size_arg = u.reg_read(DI)
        PlaneOracle.get_size(self, u)

    def team(self, u):
        self.borrowed()
        check(u.reg_read(DI) == self.owner + 0x1F8, ("team receiver", self.pre))
        self.pre.append("team")

    def cast_node(self, u):
        check((u.reg_read(SI), u.reg_read(DX)) == (1, 2))
        self.pre.append("cast")
        PlaneOracle.tree(self, u)

    def lookup(self, u):
        check((u.reg_read(SI), u.reg_read(DX)) == (1, 2))
        self.pre.append("root")
        PlaneOracle.node(self, u)

    def bind(self, u):
        check(self.rd(u.reg_read(DI), 24) == Q(1, 2, 3))
        check(self.rq(self.guard + 16) == self.rq(self.owner + 16) == 0)
        self.pre.append("bind")
        self.wr(self.guard + 16, Q(1, 0, 0, 0))
        return PlaneOracle.root_node(self, u)


class Original(Packed, Ring):
    render_frame = Ring.render

    def __init__(self):
        self.clock_calls = []
        super().__init__()
        self.hook_funcs.pop(0x519530)
        self.hook_funcs.pop(0x8AD940)
        self.hook(0x8AD940, lambda u: transform(self, u))
        self.start_arrays(
            iter((0x9BC098, 0x9BC0A0, 0x9BB200, 0x9BB208, 0x9BC0A8, 0x9BC0B0, 0x9BB1F0, 0x9BB1F8))
        )
        self.wrapped = self.before_view = False
        self.hook(0x4B1800, self.enter_guard)
        self.hook(0x4066C0, self.rtti)
        self.hook(0x447E20, self.cast_node)
        self.hook(0x3AB590, self.lookup)
        self.hook(0x4095A0, self.bind)
        self.hook_funcs.pop(self.rq(0x9BB7C0))  # Execute the real root release.
        self.hook(self.rq(0x9BB000), self.size)
        self.trace(0x4BE6E0, lambda u, pc: self.team(u))
        self.hook(0x47FB90, self.unguard)
        self.hook(self.rq(0x9BBED0), self.sincos)
        self.entry = 0x4B2890
        self.legacy = False
        self.clock_entry = 0x519530
        self.niche = S

    def arc(self, u):
        self.ops.append(("arc", 0))
        check(u.reg_read(SI) == 10 and u.reg_read(CX) & 255 == 0)
        return super().arc(u)

    def now(self, u):
        self.clock_calls.append(self.timer)
        return super().now(u)


class Mirror(Packed, PlayerRoom):
    _hook = Player._hook
    remote_event = Player.remote_event

    def __init__(self, path, before_view=False):
        super().__init__(path, 77)
        self.legacy = not any(
            name.endswith(
                "::Vector2 as godot_core::builtin::collections::packed_array_element::PackedElement>::ffi_to_variant"
            )
            for pc, name in self.symbols
        )
        self.niche = S if rustc_196(path) else 2**32 - 1
        check(self.u32(self.tick + 40) == self.niche, "initial Option<Instant>")
        self.clock_calls = []
        self.clock_entry = self.pick("::GraphwarTickHandler>::get_fractional_tick")
        self.scene = self.alloc(0x180)
        self.owner = self.alloc(0x300)
        self.wr(self.owner, Q(2, 1, 0))
        self.wr(self.owner + 0x1F8, self.rd(self.client, 72))
        self.client = self.owner + 0x1F8
        self.modules = self.client + 64
        self.handler = self.client + 8
        # Model the outer mutable borrow while draw runs. The cell holds
        # depth, current pointer, shared, mutable, inaccessible and poison.
        self.cell = self.alloc(48)
        self.storage = self.alloc(16)
        self.idle_cell = Q(0, self.scene, 0, 1, 0, 0)
        self.wr(self.cell, self.idle_cell)
        self.wr(self.storage, Q(self.cell))
        # The 24-byte Base is followed by the empty 48-byte timer map.
        self.wr(self.scene, Q(1, 2, self.storage))
        empty = self.alloc(16)
        self.wr(empty, b"\xff" * 16)
        self.wr(self.scene + 24, Q(empty, 0, 0, 0, 12345, 67890))
        rc = self.invoke(
            self.pick(
                "::get_module::<gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager>"
            ),
            self.rq(self.modules) + 24,
        )
        self.wr(rc, Q(self.rq(rc) - 1))
        self.local = rc + 24
        self.bots = self.manager("computer_player_manager") - 24
        self.decode = self.pick("::GraphwarEvent>::deserialize")
        self.entry = self.pick(
            "::entity_drawer::EntityDrawer as godot_core::gen::classes::control::re_export::IControl>::draw"
        )
        self.before_view = before_view
        wrapper = "::entity_drawer::EntityDrawer>::live_backend"
        self.wrapped = any(s.endswith(wrapper) for _, s in self.symbols)
        if self.wrapped:
            self._hook(wrapper, self.backend)
        else:
            self.root = self.alloc(0x1700)
            self.guard = self.alloc(0x50)
            bias = 0x1668 if any(s == WRITER for _, s in self.symbols) else 0x168
            self.wr(self.root + bias, Q(self.owner))
            self._hook("::Gd<" + CONTROL + ">>::owned_cast::<" + NODE + ">", self.cast_node)
            self._hook(
                "::get_node_by_name::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>", self.lookup
            )
            self._hook("::GraphwarRootNode>>::bind", self.bind)
        self._hook("::Control>::get_size", self.size)
        if not self.legacy:
            Player._trace(self, "::GraphwarDrawUtil>::get_team_overview", self.team)
        self._hook("::CanvasItem>::draw_arc_full", self.arc)
        self._hook("::CanvasItem>::draw_set_transform_full", lambda u: transform(self, u))
        self._hook("::InitTracker>::assert_constructed", lambda u: 0)
        self._hook(
            "::entity_drawer::EntityDrawer as godot_core::obj::traits::WithBaseField>::base_mut",
            self.enter_guard,
        )
        self._hook("::Control>>::from_obj_sys_weak", lambda u: u.reg_write(DX, 3) or 2)
        for pc, name in set(self.symbols):
            if name.endswith("::Control>>::check_rtti"):
                self._hook(pc, self.rtti)
        # When the polygon path inlines base_mut, let the guest construct
        # the guard from the converted handle's storage.
        cast = "::Control>>::cast::<gw2_rebuild::entity_drawer::EntityDrawer>"
        if any(n.endswith(cast) for _, n in self.symbols):
            self._hook(cast, lambda u: self.wr(u.reg_read(DI), Q(1, 2, self.storage)))
        else:
            self._hook(
                "::entity_drawer::EntityDrawer as godot_core::obj::traits::WithBaseField>::to_gd",
                self.drawer_handle,
            )
            layout = linux_player_layout(self, path)
            self.wr(layout.binding + layout.live, b"\1")
            self._hook("::BindingStorage>::ensure_main_thread", lambda u: None)
            ident = self.alloc(16)
            self.wr(layout.binding + 0x460, Q(ident))
            self._hook(ident, self.instance_id)
        # The drop can also be inlined. In both forms observe the guest
        # restoring the cell depth, not just arrival at a named destructor.
        Player._trace(self, self.base_guard_drop(self.entry), self.guard_drop)
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.guard_depth, begin=self.cell, end=self.cell)
        if not self.legacy:
            self.start_arrays()
            return
        # Previous guest converted two slices and used a typed polygon.
        self.ops = []
        self._hook("::CanvasItem>::draw_polygon_full", self.poly)
        self._hook(
            "::ExDrawPolygon>::new",
            lambda u: self.wr(
                u.reg_read(DI),
                Q(1, u.reg_read(DX), 0, 1, u.reg_read(CX), 0, 0, 0, 0, 0, 0, 0, u.reg_read(SI)),
            ),
        )
        for name, n in (("vector2::Vector2", 2), ("color::Color", 4)):
            self._hook(
                name
                + " as godot_core::builtin::collections::packed_array_element::PackedElement>::ffi_destroy",
                lambda u: 0,
            )
            pcs = {
                p
                for p, s in self.symbols
                if ("::" + name + "> as core::convert::From<&[godot_core::builtin::") in s
                and s.endswith(">>::from")
            }
            check(len(pcs) == 1, (name, pcs))
            self._hook(pcs.pop(), lambda u, n=n: self.packed(u, n))

    def enter_guard(self, u):
        check(self.rd(self.cell, 48) == self.idle_cell, "busy drawer cell")
        super().enter_guard(u, (self.cell, self.scene, 1))
        # Host writes bypass the guest memory observer.
        self.wr(self.cell, Q(1, self.scene, 0, 1, 1, 0))

    def guard_drop(self, u):
        p = u.reg_read(DI)
        check(self.rd(p, 24) == Q(self.cell, self.scene, 1), "wrong drawer guard")
        if self.view_guard is not None:
            check(self.view_guard == p, ("guard", self.pre))

    def guard_depth(self, u, access, address, size, depth, data):
        check(address == self.cell and size == 8)
        check(depth in (0, 1) and self.rq(address) == 1 - depth, ("drawer depth", depth))
        check(self.rd(address + 8, 40) == Q(self.scene, 0, 1, depth, 0), "wrong drawer borrow")
        if depth:
            self.ops.append(("base", 0))
        else:
            self.finish_guard()

    def instance_id(self, u):
        check(u.reg_read(DI) == 2, ("instance ID", u.reg_read(DI)))
        return 3

    def drawer_handle(self, u):
        check(u.reg_read(SI) == self.scene, ("polygon owner", self.pre))
        self.wr(u.reg_read(DI), Q(1, 2, self.storage))

    def backend(self, u):
        self.pre.append("wrapper")
        self.wr(self.owner, Q(self.rq(self.owner) + 1))
        return self.owner

    def host(self, u, name):
        if name == "clock_gettime" and hasattr(self, "timer"):
            self.clock_calls.append(self.timer)
            self.wr(u.reg_read(SI), Q(*divmod(self.timer, S)))
            return 0
        if name == "sincos":
            return self.sincos(u)
        return super().host(u, name)

    def xmm_get(self, i):
        return fl(self.uc.reg_read(XMM0 + i))

    def arc(self, u):
        self.ops.append(("arc", 0))
        check(u.reg_read(SI) == 10 and u.reg_read(CX) & 255 == 0)
        self.arcs.append([*x32(u, 6), *unpack("<4I", self.rd(u.reg_read(DX), 16))])
        self.order.append("a")

    def packed(self, u, n):
        self.ops.append(("slice", n))
        check(u.reg_read(DX) == 3, ("packed", n, u.reg_read(DX)))
        p = self.alloc(12 * n)
        self.wr(p, self.rd(u.reg_read(SI), 12 * n))
        self.wr(u.reg_read(DI), Q(p))

    def poly(self, u):
        self.ops.append(("typed", 0))
        p, c = [self.rq(u.reg_read(r)) for r in (SI, DX)]
        points = [list(unpack("<2I", self.rd(p + i * 8, 8))) for i in range(3)]
        cs = [list(unpack("<4I", self.rd(c + i * 16, 16))) for i in range(3)]
        check(
            cs[0] == cs[1] == cs[2],
            (cs, points, hex(c), hex(p), [hex(u.reg_read(reg)) for reg in (DI, SI, DX, CX)]),
        )
        self.arrows.append(dict(points=points, rgba=cs[0]))
        self.order.append("p")

    def players(self, local, bots):
        p = self.alloc(4 * len(local)) if local else 4
        if local:
            self.wr(p, pack("<" + "I" * len(local), *local))
        self.wr(self.local, Q(len(local), p, len(local)))
        # As in DrawOracle.bot_keys, install a small synthetic computer roster.
        self.wr(self.bots + 0x50, Q(12345, 67890))
        key = self.alloc(4)
        ctrl = self.alloc(16 * 120 + 32) + 16 * 120
        group = bytearray([255] * 16)
        for player in bots:
            self.wr(key, pack("<I", player))
            h = self.invoke(self.pick("::hash_one::<&u32>"), self.bots + 0x50, key)
            i = h & 15
            while group[i] != 255:
                i = (i + 1) & 15
            group[i] = h >> 57
            self.wr(ctrl - 120 * (1 + i), pack("<I", player))
        self.wr(ctrl, bytes(group * 2))
        self.wr(self.bots + 0x30, Q(ctrl, 15, 14 - len(bots), len(bots)))

    def feed(self, events):
        for name, data in events:
            self.remote_event(name, drain=False, **data)
        # Match Ring.feed: dispatch a whole batch before running subscribers.
        self.invoke(self.pump, self.handler)

    def render_frame(self, value):
        self.order, self.arcs, self.arrows = [], [], []
        self.invoke(self.entry, self.scene)
        check(self.rd(self.cell, 48) == self.idle_cell, "drawer cell not restored")
        check(self.rq(self.owner) == 2 and self.rq(self.owner + 16) == 0)
        p, n = unpack("<2Q", self.rd(self.gsm + 80, 16))
        check(n < 50, n)
        return dict(
            order="".join(self.order),
            arcs=self.arcs,
            arrows=self.arrows,
            pending=[self.u32(p + 4 * i) for i in range(n)],
        )


def observe_clock(m):
    # Record the return value as consumed in EntityDrawer::draw, not a separate call.
    if isinstance(m, Ring):
        site = 0x4B2E15
        check(m.rd(site - 5, 1) == b"\xe8")
        check(site + unpack("<i", m.rd(site - 4, 4))[0] == m.clock_entry)
    else:
        from capstone import CS_ARCH_X86, CS_MODE_64, Cs
        from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        cs.detail = True
        end = min(pc for pc, _ in m.symbols if pc > m.entry)
        sites = []
        for ins in cs.disasm(m.rd(m.entry, end - m.entry), m.entry):
            if ins.mnemonic != "call":
                continue
            arg = ins.operands[0]
            if arg.type == X86_OP_IMM:
                target = arg.imm
            elif arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP:
                target = m.rq(ins.address + ins.size + arg.mem.disp)
            else:
                continue
            if target == m.clock_entry:
                sites.append(ins.address + ins.size)
        [site] = sites

    def leave(u, *_):
        m.fractional.append(u.reg_read(XMM0) & MASK)

    m.uc.hook_add(UC_HOOK_CODE, leave, begin=site, end=site)
    print("draw", hex(m.entry), "getter", hex(m.clock_entry), "return to", hex(site))


ARC_OPS = [("base", 0), ("arc", 0), ("end", 0)]
POLY_OPS = (
    [("new", 2)]
    + [("push", 2)] * 3
    + [("new", 4)]
    + [("push", 4)] * 3
    + [
        ("base", 0),
        ("convert", 2),
        ("drop", 2),
        ("convert", 4),
        ("drop", 4),
        ("call", 0),
        ("release", 7),
        ("release", 2),
        ("release", 4),
        ("end", 0),
    ]
)
LEGACY_OPS = [("slice", 2), ("slice", 4), ("base", 0), ("typed", 0), ("end", 0)]


def draw(m, whole, rest, frozen):
    base = 13 * S - 1
    elapsed = whole * TICK
    m.timer = base + elapsed + rest
    slot = divmod(m.timer, S) if frozen else (0, m.niche)
    m.wr(m.tick, pack("<QI4xQI4xQI4x", *divmod(base, S), *divmod(elapsed, S), *slot))
    m.wr(m.tick + 64, pack("<I", whole))
    m.clock_calls.clear()
    m.views = []
    m.ops.clear()
    m.fractional = []
    m.trig = []
    state = m.render(None)
    check(m.clock_calls == ([] if frozen else [m.timer]), (m.clock_calls, m.timer))
    [f] = m.fractional
    [view] = m.views
    check(m.ops[:1] == [("end", 0)], m.ops[:4])
    expected = [("end", 0)]
    rings = []
    ia = ip = 0
    order = state["order"]
    while order:
        check(order[:3] == "aaa", order)
        order = order[3:]
        arcs = state["arcs"][ia : ia + 3]
        check(len(arcs) == 3 and all(a[:2] == arcs[0][:2] for a in arcs))
        ia += 3
        expected += 3 * ARC_OPS
        arrows = []
        if order.startswith("ppp"):
            order = order[3:]
            expected += 3 * (LEGACY_OPS if m.legacy else POLY_OPS)
            for j in range(3):
                poly = state["arrows"][ip]
                trig = m.trig[ip * 3 : ip * 3 + 3]
                check(len(trig) == 3 and len(set(trig)) == 3, trig)
                if isinstance(m, Ring):
                    check(poly["args"][3] == trig[0])
                arrows.append([poly["points"], poly["rgba"], sorted(trig)])
                m.trig_orders.add(tuple(sorted(trig, key=fl).index(a) for a in trig))
                ip += 1
        rings.append([arcs, arrows])
    check(ia == len(state["arcs"]) and ip == len(state["arrows"]) and ip * 3 == len(m.trig))
    check(expected == m.ops, (expected[:32], m.ops[:32]))
    check(len({tuple(x[0][0][:2]) for x in rings}) == len(rings), "ambiguous position")
    # Preserve the three arcs and optional arrow triples within each
    # position. Observe sincos argument bits independently of scheduling.
    # Compare pending membership and not the order of independent actors.
    return (f, view, timers(m), sorted(state["pending"]), sorted(rings))


def phases(mode):
    fs = frames(mode)
    for i, (tick, events) in enumerate(fs):
        local, bots = ([7, 11], [11]) if i < 11 else ([7], [])
        if i == 1:
            local, bots = [], []
        yield str(i), int(tick), round((tick - int(tick)) * TICK), events, local, bots
    # Re-enter WaitingForFunctions after a rewind to reopen active rings.
    reset = [("GameStateInfo", dict(game_state="Setup")), *next(frames(mode))[1][1:]]
    yield "reset", 3100, 0, reset, [7, 11], []
    fire = [("FunctionFire", dict(soldier_id=107 if mode == "SimultaneousTurns" else 111))]
    yield "fire", 3100, 1, fire, [7, 11], []
    yield "partial", 3114, 3537586, [], [7, 11], []
    yield "full", 3134, 0, [], [7, 11], []
    yield "closed-midpoint", 3214, 3537586, [], [7, 11], []
    yield "back", 3098, 0, [], [7, 11], []
    yield "pause-delta", 3300, TICK + 1, [], [7, 11], []
    yield "open-midpoint", 124241, 2118198, reset, [7, 11], []
    yield "open-second", 492881, 3705112, [], [7, 11], []
    yield "max", 2**32 - 1, TICK - 1, [], [7, 11], []
    yield "wrap", 0, 1, [], [7, 11], []


# Each tuple is (fractional tick, third arrow angle, third arc end, previous end). The
# midpoints are representable using integer ticks and integer nanoseconds.
WITNESSES = {
    "closed-midpoint": (0x40A91C6CACB59E25, 0x403EF951020049CD, 0x42003068, 0x42003067),
    "open-midpoint": (0x40FE551208918020, 0x40903E2045B8FA51, 0x448201C4, 0x448201C3),
    "open-second": (0x411E1544E3A46009, 0x40B00F88456E3E95, 0x45808072, 0x45808073),
}


def run(m, mode):
    observe_clock(m)
    result = {}
    m.trig_orders = set()
    for label, tick, ns, events, local, bots in phases(mode):
        if events:
            m.feed(events)
        m.players(local, bots)
        free = draw(m, tick, ns, False)
        frozen = draw(m, tick, ns, True)
        check(free == frozen, (mode, label, "running vs frozen"))
        result[label] = free
    check(len(result) == 26)
    if not m.legacy:
        print("draw prelude", " ".join(m.pre))
    counts = [
        2 * sum(len(group[index]) for row in result.values() for group in row[4]) for index in (0, 1)
    ]
    print(
        mode,
        2 * len(result),
        "draws, arcs and arrows",
        counts,
        "sincos order (-,center,+ ranks)",
        sorted(m.trig_orders),
    )
    return result


def compare(mode, orig, data, previous):
    check(orig.keys() == data.keys())
    changes = {}
    for key, (f, view, stored, pending, rings) in orig.items():
        candidate = data[key]
        check((f, view, stored, pending) == candidate[:4], (mode, key, "time, view, timers or pending"))
        check(len(rings) == len(candidate[4]), (mode, key, "visibility"))
        diffs = []
        for (arcs, arrows), (actual, triangles) in zip(rings, candidate[4], strict=True):
            check(arrows == triangles, (mode, key, "triangle points, colors or angle inputs"))
            check(arcs[:2] == actual[:2], (mode, key, "first or second arc"))
            a, b = arcs[2], actual[2]
            check(a[:4] + a[5:] == b[:4] + b[5:], (mode, key, "third arc except end"))
            if a[4] != b[4]:
                diffs.append((a[4], b[4]))
        if key in WITNESSES:
            expect = WITNESSES[key][2:]
            n = 1 if mode == "SequentialTurns" or key == "closed-midpoint" else 2
            check(sum(arc[2][4] == expect[0] for arc, _ in rings) == n, (key, mode, "original end bits"))
            check(diffs == ([expect] * n if previous else []), (mode, key, "end bits", diffs))
            print(
                key,
                "fraction",
                hex(f),
                "original",
                hex(expect[0]),
                "compared",
                hex(expect[previous]),
                "count",
                n,
            )
        if diffs:
            changes[key] = len(diffs)
    check(set(changes) == (set(WITNESSES) if previous else set()), (mode, changes))
    print("previous" if previous else "matched", changes)


def negatives():
    for pc, opcode, tag in (
        (0x4B2A09, "e8b23cf5ff", "view"),
        (0x4B2A5A, "e881bc0000", "view"),
        (0x4B2B03, "e888d0fcff", "missing view release"),
    ):
        guest = Original()
        check(guest.rd(pc, 5) == bytes.fromhex(opcode), hex(pc))
        guest.wr(pc, b"\x90" * 5)
        guest.uc.ctl_flush_tb()
        try:
            run(guest, "SimultaneousTurns")
        except AssertionError as error:
            check(error.args[0][0] == tag, (hex(pc), str(error)))
            print("rejected", hex(pc), tag)
        else:
            raise AssertionError(("missing view check", hex(pc)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument(
        "--previous", type=Path, help="negative control with slice arrays and the old third arc"
    )
    parser.add_argument(
        "--player",
        type=Path,
        help="unstripped player with a shared view guard and dynamic two-array call",
    )
    parser.add_argument(
        "--before-view",
        type=Path,
        action="append",
        default=[],
        help="negative control with a separate size read before the transform guard",
    )
    args = parser.parse_args()
    if args.negative:
        negatives()
    for mode in ("SimultaneousTurns", "SequentialTurns"):
        orig = run(Original(), mode)
        for label, (tick, angle, end, _) in WITNESSES.items():
            fraction, _, stored, _, rings = orig[label]
            check(fraction == tick, (label, hex(fraction)))
            if label == "closed-midpoint":
                check(0x40A8380000020365 in dict(stored).values(), (label, stored))
            check(any(arcs[2][4] == end for arcs, _ in rings), (label, mode))
            arrows = [triangles[2][2][1] for _, triangles in rings if triangles]
            check(arrows and all(actual == angle for actual in arrows), (label, mode, arrows))
        cases = [(args.previous, True, False), (args.player, False, False)]
        cases.extend((p, False, True) for p in args.before_view)
        for path, previous, before_view in cases:
            if path:
                m = Mirror(path, before_view)
                check(previous or before_view or not m.wrapped, "unexpected backend wrapper")
                compare(mode, orig, run(m, mode), previous)
                check(previous == m.legacy, "unexpected polygon API")
    print("ring comparison passed")


if __name__ == "__main__":
    main()
