#!/usr/bin/env python3
"""Run Linux EffectDrawer across root lookup, real Godot-cell guards and subscriptions.

Drive each callback without a client, with an initialized 22-module client,
with no matching root, and with a busy backend. Supply the engine handles,
RTTI, tree contents, root binding and canvas API. Observe subscription
commits through the backing RefCell. Stop at panic entry.
"""

import argparse
import hashlib
import struct
from pathlib import Path

from unicorn import UC_HOOK_MEM_WRITE

from backend_subscription_oracle import Subscriptions
from gdext_layout import player_layout
from linux_oracle import SHA256, LinuxOracle, _require as check, emu
from plane_oracle import PlaneOracle
from player_client_machine import PlayerRoom
from player_machine import Machine, DI, SI, DX, CX, R8, IP
from setup_pair import (
    BASE,
    BASE_MUT,
    CLONE,
    INIT,
    KEY_CLONE,
    LEAVE,
    OBJ,
    CONTROL,
    NODE,
    TO_GD,
    UPCAST,
    MUT,
    Boundary,
    Probe,
    eq,
    q,
)

PILOT = "239e0606c19177eb178f8438a5310c537947ffd87fdfca6bc367f20462c6789a"
TYPE = "gw2_rebuild::effect_drawer::EffectDrawer"
TREE = (0xF001, 0xF002)
WINDOW = (0xF003, 0xF004)
METHODS = {"ready": 0x4E25B0, "process": 0x4E2F80, "draw": 0x4E1520}
CALLBACK = (
    "::effect_drawer::EffectDrawer as godot_core::gen::classes::control::re_export::IControl>::"
)
MODULES = {
    "obstacles": ("obstacle_manager::GraphwarObstacleManager", 0x46BD00),
    "clock": ("tick_handler::GraphwarTickHandler", 0x46AA50),
    "effects": ("effect_manager::GraphwarEffectManager", 0x46A600),
}
LOCATIONS = {
    "missing": {"ready": (479, 129), "process": (509, 133), "draw": (530, 125)},
    "busy": {"ready": (481, 62), "process": (511, 58), "draw": (532, 58)},
}
EVENTS = ("effect_info_event", "tick_event")


class NoClient(Machine):
    def host(self, u, name):
        if name == "clock_gettime":
            self.wr(u.reg_read(SI), q(123, 456))
            return 0
        return super().host(u, name)


class Scope(Probe):
    """Use the guard observers and Gd handles from the setup controller probe."""

    def __init__(self, path, connected):
        self.original = path is None
        self.connected = connected
        # Subscription IDs survive a later disconnect.
        self.subscription_ids = (70, 72) if connected else (1, 2)
        if self.original:
            m = Subscriptions()
        else:
            m = PlayerRoom(path, 77) if connected else NoClient(path)
        self.m = m
        self.scene = m.alloc(0x100)
        self.storage = m.alloc(16)
        self.state = self.scene + 112
        self.initial = q(0, self.scene, 0, 1, 0, 0)
        m.wr(self.storage, q(self.state))
        self.guard = m.alloc(0x60)
        # Two independent empty HashMaps may refer to one sentinel.
        empty = m.alloc(16)
        m.wr(empty, b"\xff" * 16)
        table = q(empty, 0, 0, 0, 12345, 67890)
        if self.original:
            if connected:
                m.start([])
            self.backend = m.backend - 24
            self.root = m.root
            self.entries = METHODS
            self.register_original()
            self.cast_hooks(0x409120, 0x9C10B8, m.rq(0x9BA6B0), 0x14F0)
        else:
            self.backend = m.alloc(0x300)
            bias = self.root_bias()
            self.root = m.alloc(bias + 0x240)
            m.wr(self.backend, q(8, 1, 0) + bytes(0x300 - 24))
            m.wr(self.root + bias + 0x168, q(self.backend))
            sub = m.alloc(72)
            m.wr(sub, q(1, 1, 0) + table)
            m.wr(self.backend + 0x1F0, q(sub))
            if connected:
                m.wr(self.backend + 0x1F8, m.rd(m.client, 72))
            self.register_player()
            layout = player_layout(path, arch="x86_64")
            eq(m.rq(layout.got), layout.binding)
            eq(m.pick("::BindingStorage>::storage::BINDING"), layout.binding)
            self.cast_hooks(
                m.pick("::RawGd<" + CONTROL + ">>::is_dynamic_class"),
                m.pick(TYPE + " as godot_core::obj::traits::GodotClass>::class_id::CLASS_ID"),
                layout.binding, layout.live,
            )
        # Pending vector, Base<Control>, group map, two optional Rc values,
        # then the cell with the virtual call holding one mutable borrow.
        m.wr(self.scene, q(0, 4, 0, 0, *OBJ) + table + q(0, 0) + self.initial)
        self.table = m.rq(self.backend + 0x1F0)
        flag = self.table + 16
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.registration, begin=flag, end=flag)
        # The player constructor has already executed some module lookups.
        m.uc.ctl_flush_tb()

    def register_original(self):
        h, rq = self.hook, self.m.rq
        h(rq(0x9BA680), self.init)
        h(rq(0x9BA6A8), lambda _: 0)
        h(0x4066C0, self.rtti)
        h(0x4068F0, lambda _: 0)
        h(0x405A60, lambda _: 0)
        h(0x44AC60, self.weak)
        h(0x447E20, self.owned)
        h(0x448170, self.window_cast)
        h(rq(0x9BA7D0), self.tree)
        h(rq(0x9BA7D8), self.window)
        h(0x3AE650, self.lookup)
        h(0x4095A0, self.bind)
        h(rq(0x9BA870), self.unwrap)
        h(rq(0x9BA6D0), lambda u: self.panic(u, "exclusive"))
        h(rq(0x9BA878), lambda u: self.panic(u, "shared"))
        h(rq(0x9BAA60), self.redraw)
        h(rq(0x9BB000), self.size)
        h(rq(0x9BC018), self.transform)
        # Keep duration logging disabled.
        h(rq(0x9BAFE8), lambda u: u.reg_write(DX, 0) or 0)
        # Follow the outer guard as well as its underlying cell transitions.
        h(0x4DDCF0, self.base_mut, True)
        h(0x461DE0, self.guard_new, True)
        h(0x47FB90, self.guard_drop, True)
        h(rq(0x9BBE88), self.enter, True)
        h(rq(0x9BBF10), self.leave, True)
        h(rq(0x9BB7C0), self.unbind, True)
        h(0x4BE6E0, self.team, True)
        eq(rq(0x9BB030), 0x514B40)
        h(rq(0x9BB030), self.subscribe, True)
        for name, (_, pc) in MODULES.items():
            h(pc, lambda _, key=name: self.event(key), True)

    def register_player(self):
        m = self.m
        self.entries = {k: m.pick(CALLBACK + k) for k in METHODS}

        def install(name, fn, trace=False, required=True):
            places = {p for p, s in m.symbols if s.endswith(name)}
            check(places or not required, name)
            for pc in places:
                self.hook(pc, fn, trace)

        install("::InitTracker>::assert_constructed", self.init)
        install("::BindingStorage>::ensure_main_thread", lambda _: 0)
        install("::RawGd<" + CONTROL + ">>::check_rtti", self.rtti)
        for ty in ("Node", "SceneTree", "CanvasItem"):
            install("::" + ty + ">>::check_rtti", lambda _: 0, required=ty != "CanvasItem")
        install("::Gd<" + CONTROL + ">>::from_obj_sys_weak", self.weak)
        install("::Gd<" + CONTROL + ">>::owned_cast::<" + NODE + ">", self.owned)
        install(
            "::Gd<" + TYPE + ">>::owned_cast::<" + NODE + ">", self.owned_drawer, required=False
        )
        install(
            "::Gd<" + TYPE + ">>::owned_cast::<" + CONTROL + ">", self.owned_control, required=False
        )
        install(
            "::Gd<godot_core::gen::classes::window::re_export::Window>>::owned_cast::<"
            + NODE
            + ">",
            self.window_cast,
        )
        install("::Node>::get_tree", self.tree)
        install("::SceneTree>::get_root", self.window)
        install(
            "::get_node_by_name_rec::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>",
            self.lookup,
        )
        install("::GraphwarRootNode>>::bind", self.bind)
        install("core::option::unwrap_failed", self.unwrap)
        install("core::cell::panic_already_borrowed", lambda u: self.panic(u, "exclusive"))
        install("core::cell::panic_already_mutably_borrowed", lambda u: self.panic(u, "shared"))
        install("::CanvasItem>::queue_redraw", self.redraw)
        install("::Control>::get_size", self.size)
        install("::CanvasItem>::draw_set_transform_full", self.transform)
        install("::BorrowState>::set_inaccessible", self.enter, True)
        install("::BorrowState>::unset_inaccessible", self.leave, True)
        install("::BorrowState>::decrement_shared", self.unbind, True)
        # Either side of the wrapper can be inlined. Trace the real call
        # and verify its receiver before recording the team lookup.
        modules = {p for p, s in m.symbols if s.endswith("::GraphwarDrawUtil>::from_modules")}
        clients = {p for p, s in m.symbols if s.endswith("::GraphwarDrawUtil>::get_team_overview")}
        check(modules or clients, "missing GraphwarDrawUtil overview entry")
        check(len(modules) <= 1 and len(clients) <= 1 and not modules & clients, (modules, clients))
        for pc in modules:
            self.hook(pc, lambda u: self.team(u, modules=True), True)
        for pc in clients:
            self.hook(pc, self.team, True)
        for name, (ty, _) in MODULES.items():
            install(
                "::get_module::<gw2_rebuild::graphwar_" + ty + ">",
                lambda _, key=name: self.event(key),
                True,
            )

    def event(self, key, *items):
        if key in MODULES or key in ("size", "team", "transform"):
            eq(self.m.rq(self.backend + 16), MUT if self.method == "ready" else 1)
        if (
            self.method == "draw"
            and key == "rtti"
            and self.events
            and self.events[-1][0] == "unbind"
        ):
            eq(self.m.rq(self.backend + 16), 1)
        super().event(key, *items)

    def init(self, u):
        eq(u.reg_read(DI), self.scene + 24)
        self.event("init")

    def cast_hooks(self, dynamic, cache, binding, live):
        # Execute the actual cast, which may be inlined into to_gd. Supply
        # the class ID, type test and Godot's object_get_instance_binding.
        m = self.m
        m.wr(cache, q(0x357 << 32))
        m.wr(binding + live, b"\1")
        m.wr(binding + 0x1260, q(0x713))
        site = m.alloc(16)
        m.wr(binding + 0x428, q(site))
        self.hook(dynamic, self.cast)
        self.hook(site, self.binding)

    def rtti(self, u):
        if self.text(u) != "cast":
            return super().rtti(u)
        eq(self.cast_arg, None)
        self.cast_arg = u.reg_read(DI)
        eq(self.m.rd(self.cast_arg, 16), q(*OBJ))

    def binding(self, u):
        eq((u.reg_read(DI), u.reg_read(SI)), (OBJ[0], 0x713))
        check(all(struct.unpack("<3Q", self.m.rd(u.reg_read(DX), 24))))
        self.event("binding")
        return self.storage

    def cast(self, u):
        eq(u.reg_read(DI), self.cast_arg)
        eq(self.m.rd(self.cast_arg, 16), q(*OBJ))
        eq(u.reg_read(SI) & 0xFFFF, 0x357)
        self.cast_arg = None
        # Record whether the backend was already borrowed at each cast.
        borrow = self.m.rq(self.backend + 16)
        if self.method == "ready" and borrow == MUT:
            self.check_cache()
        self.event("cast", borrow)
        return 1

    def owned_drawer(self, u):
        eq(self.m.rd(u.reg_read(SI), 24), q(*OBJ, 0))
        self.event("as_node")
        self.m.wr(u.reg_read(DI), q(0, *OBJ))

    def owned_control(self, u):
        eq(self.m.rd(u.reg_read(SI), 24), q(*OBJ, 0))
        self.event("as_control")
        self.m.wr(u.reg_read(DI), q(0, *OBJ))

    def tree(self, u):
        eq(self.m.rd(u.reg_read(DI), 16), q(*OBJ))
        self.event("tree")
        u.reg_write(DX, TREE[1])
        return TREE[0]

    def window(self, u):
        eq(self.m.rd(u.reg_read(SI), 16), q(*TREE))
        self.event("window")
        self.m.wr(u.reg_read(DI), q(1, *WINDOW))

    def window_cast(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), WINDOW)
        self.m.wr(u.reg_read(DI), q(0, *WINDOW))

    def lookup(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), WINDOW)
        eq(self.text(u, CX, R8), "GraphwarRootNode")
        self.event("lookup")
        self.m.wr(u.reg_read(DI), bytes(32) if self.missing else q(1, *BASE))

    def bind(self, u):
        m = self.m
        eq(m.rd(u.reg_read(DI), 24), q(*BASE))
        self.event("bind")
        self.root_clones = {self.backend: m.rq(self.backend) + 1}
        eq(m.rq(self.guard + 16), 0)
        m.wr(self.guard + 16, q(1, 0, 0, 0))
        u.reg_write(DX, self.root)
        return self.guard

    def unwrap(self, u):
        self.panic(u, "unwrap")

    def panic(self, u, reason):
        m = self.m
        p = u.reg_read(DI)
        eq(m.rd(m.rq(p), m.rq(p + 8)), b"src/effect_drawer.rs")
        loc = struct.unpack("<II", m.rd(p + 16, 8))
        if self.original:
            eq(loc, LOCATIONS[self.case][self.method])
        self.location = loc
        self.event(reason)
        raise Boundary(reason)

    def subscribe(self, u):
        # The reference also exposes both calls at the shared subscription entry.
        eq(u.reg_read(DI), self.backend + 24)
        eq(self.m.rq(self.backend + 16), MUT)
        eq(self.m.rd(u.reg_read(CX), 24), q(*OBJ, 0))
        eq(self.text(u), EVENTS[self.m.rq(self.table + 48)])

    def registration(self, uc, access, address, size, value, data):
        # A monomorphization may be inlined. Read the actual rows when the
        # exclusive table borrow ends, before installing the client proxy.
        m = self.m
        eq((self.method, address, size), ("ready", self.table + 16, 8))
        eq(m.rq(self.backend + 16), MUT)
        if value:
            eq((m.rq(address), value & MUT), (0, MUT))
            return
        eq(m.rq(address), MUT)
        count = m.rq(self.table + 48)
        check(count in (1, 2), count)
        eq(m.rq(self.table), count if self.connected else 1)
        rows = self.check_rows(count)
        self.event(rows[-1][1])

    def redraw(self, u):
        eq(self.m.rd(u.reg_read(DI), 16), q(*OBJ))
        self.event("redraw", self.m.rq(self.backend + 16))

    def size(self, u):
        self.size_arg = u.reg_read(DI)
        eq(self.m.rd(self.size_arg, 16), q(*OBJ))
        self.event("size")
        PlaneOracle.get_size(self.m, u)

    def team(self, u, *, modules=False):
        client = self.backend + 0x1F8
        expected = self.m.rq(client + 0x40) + 16 if modules else client
        eq(u.reg_read(DI), expected)
        self.event("team")

    def transform(self, u):
        eq(self.m.rd(u.reg_read(DI), 16), q(*OBJ))
        if self.original:
            eq(u.reg_read(DI), self.size_arg)
        self.event("transform")

    def captured_storage(self, name):
        return 0

    def check_rows(self, count):
        m = self.m
        eq(m.rq(self.backend + 0x1F0), self.table)
        eq(m.rq(self.table + 48), count)
        values = []
        for row in LinuxOracle.buckets(m, self.table + 24, 48):
            n = m.rq(row + 24)
            check(n in (10, 17), n)
            name = m.rd(m.rq(row + 16), n).decode()
            eq(m.rd(m.rq(row + 32), 24), q(*OBJ, self.captured_storage(name)))
            vtable = m.rq(row + 40)
            eq(m.rd(vtable + 8, 16), q(24, 8))
            i = EVENTS.index(name)
            addr = (
                (0x4E2D50, 0x4E2A30)[i]
                if self.original
                else m.pick(f"{CALLBACK}ready::{{closure#{i}}}")
            )
            eq(m.rq(vtable + 32), addr)
            values.append((m.u32(row), name))
        values.sort()
        eq(values, list(zip(self.subscription_ids, EVENTS))[:count])
        return values

    def check_cache(self):
        m = self.m
        if self.connected:
            refs = (
                (m.registry[-11][-1], m.registry[-22][-1])
                if self.original
                else (m.managers[12] - 24, m.managers[1] - 24)
            )
        else:
            refs = (0, 0)
        eq(m.rd(self.scene + 96, 16), q(*refs))

    def run(self, method, case):
        self.events, self.actions = [], []
        self.cast_arg = None
        self.missing = case == "missing"
        self.location = None
        self.method, self.case = method, case
        m = self.m
        entry = self.entries[method]
        busy = case == "busy"
        if busy:
            m.wr(self.backend + 16, q(1 if method == "ready" else MUT))
        header = m.rd(self.backend, 24)
        eq(m.rd(self.state, 48), self.initial)
        try:
            if self.original:
                m.invoke_sparse(entry, self.scene, stack=emu.STACK + emu.STACK_SZ - 0x1008)
            else:
                m.invoke(entry, self.scene)
        except Boundary as exc:
            check(self.missing or busy, exc)
            denial = "exclusive" if method == "ready" else "shared"
            eq(exc.args, ("unwrap" if self.missing else denial,))
            eq(m.rq(self.backend), struct.unpack("<Q", header[:8])[0] + int(busy))
            eq(m.rd(self.backend + 8, 16), header[8:])
            eq(m.rd(self.scene + 96, 16), q(0, 0))
            self.check_rows(0)
        except Exception:
            print("failed", method, hex(m.uc.reg_read(IP)), self.events)
            raise
        else:
            eq(self.missing or busy, False)
            eq(m.rd(self.state, 48), self.initial)
            eq(m.rd(self.backend, 24), header)
            eq(m.rd(self.table, 24), q(3 if self.connected else 1, 1, 0))
            self.check_rows(2)
            self.check_cache()
        eq(self.cast_arg, None)
        eq(m.rq(self.guard + 16), 0)
        if self.original:
            actions = []
            for name, *_ in self.events:
                if name == "enter":
                    actions.extend(["base_mut", "new"])
                if name == "leave":
                    actions.append("drop")
            eq(self.actions, actions)
        return self.events


def expected(method, case, old):
    """Anchor the control paths independently of the paired execution."""
    client = case == "client"
    blocked = case == "busy"
    initial = (1 if method == "ready" else MUT) if blocked else 0

    def casts(seq, borrow):
        return [(*ev, borrow) if ev[0] == "cast" else ev for ev in seq]

    base_mut = [*BASE_MUT[:4], ("binding", 0), *BASE_MUT[4:]]
    depth = int(method == "process" and not old)
    if old:
        events = [*TO_GD, ("as_node", 0)]
        if method == "draw":
            events = [*TO_GD, ("as_control", 0), *events]
    elif method == "ready":
        events = [INIT, ("weak", 0), CLONE, ("node", 0)]
    elif method == "process":
        events = [*base_mut, KEY_CLONE, ("node", 1)]
    else:
        events = [*base_mut, KEY_CLONE, LEAVE, CLONE, ("node", 0)]
    events = casts(events, initial)
    events.extend((name, depth) for name in ("tree", "window", "lookup"))
    if case == "missing":
        events.append(("unwrap", depth))
        return events
    if depth:
        events.append(LEAVE)
    events.extend([("bind", 0), ("unbind", 0)])
    if method == "ready" and old:
        events.extend(casts(TO_GD, initial) * 2)
    if blocked:
        events.append(("exclusive" if method == "ready" else "shared", 0))
        return events
    cached = [("obstacles", 0), ("clock", 0)]
    if method == "ready":
        if client:
            events.extend(cached)
        for name in EVENTS:
            if not old:
                events.extend(casts(TO_GD, MUT))
            events.append((name, 0))
    if method == "process":
        if client:
            events.extend([*cached, ("effects", 0), *cached, ("clock", 0)])
        events.extend([*casts(base_mut, 1), UPCAST, ("redraw", 1, 1), LEAVE])
    if method == "draw" and client:
        events.extend([INIT, ("weak", 0)] if old else [CLONE])
        up = ("rtti", 0, "upcast_ref")
        events.extend([up, ("size", 0), ("team", 0), up, ("transform", 0), ("clock", 0)])
    return events


def describe(events):
    ops = []
    for name, depth, *args in events:
        if name == "rtti":
            name = args[0]
        elif name in ("cast", "redraw"):
            name += {0: "", 1: "[R]", MUT: "[W]"}[args[0]]
        ops.append(name + ("*" if depth else ""))
    return " ".join(ops)


def collect(path, label, trace):
    old = label == "previous"
    results = {}
    missing = set()
    for case in ("empty", "client", "missing", "busy"):
        ordinary = case in ("empty", "client")
        if ordinary:
            # Keep the subscriptions and the two cached Rc values across all three callbacks.
            probe = Scope(path, case == "client")
        for method in METHODS:
            if not ordinary:
                # Stop at the panic entry before guest unwind. Never reuse that guest.
                probe = Scope(path, True)
            events = probe.run(method, case)
            if case == "missing":
                missing.add(probe.location)
            if trace:
                print(label, case, method, describe(events), probe.location or "ok")
            want = expected(method, case, old)
            check(events == want, (label, case, method, events, want))
            results[case, method] = events
    # The shared pilot lookup loses all three callback-specific panic sites.
    eq(len(missing), 1 if old else 3)
    print(
        label,
        "6 returns (subscriptions, cache, guard release), 3 missing-root stops and 3 busy-backend stops",
    )
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", help="check exact event orders (the default)")
    p.add_argument(
        "--previous",
        type=Path,
        help="require the pinned a5fb5c74 Linux pilot as a negative control",
    )
    p.add_argument("--player", type=Path, help="compare an unstripped Linux release player")
    p.add_argument(
        "--trace",
        action="store_true",
        help="mark active guards with *, backend read/write borrows with [R]/[W] and print panic locations",
    )
    args = p.parse_args()
    if not __debug__:
        p.error("enable Python assertions for the upstream emulator checks")
    if args.previous:
        eq(hashlib.sha256(args.previous.read_bytes()).hexdigest(), PILOT)
    print("Linux reference", SHA256)
    original = collect(None, "reference", args.trace)
    if args.previous:
        before = collect(args.previous, "previous", args.trace)
        eq(before.keys(), original.keys())
        eq(sum(before[key] != original[key] for key in original), 12)
        print("negative control: 12/12 traces differ")
    if args.player:
        rebuilt = collect(args.player, "player", args.trace)
        eq(rebuilt, original)
        print("player: 12/12 traces match")


if __name__ == "__main__":
    main()
