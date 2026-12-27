#!/usr/bin/env python3
"""Trace row lifetimes for original Linux 2.0.60 and a symbols-intact Linux player.

Use synthetic room directories and Godot interfaces. Observe map updates at
their real writes. Keep the sender and captured backend references alive until
the end of each test, as queue_free does not destroy an object synchronously.
"""

import argparse
import struct
from pathlib import Path

from gdext_layout import linux_player_layout
from player_machine import CX, DI, DX, IP, R8, SI, SP, rustc_196
from room_list_oracle import KEY6, Rooms, room
from room_lookup_oracle import Lookup
from screen_lifetime import PlayerNodes
from unicorn import UC_HOOK_MEM_WRITE

MODES = ("axis", "function", "turn", "time")
NODES = ("AxisModeButton", "FunctionModeButton", "TurnModeButton", "TimeModeButton")
WRITER = "<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>::new"


def eq(got, want):
    if got != want:
        raise ValueError((got, want))


def words(*x):
    return struct.pack(f"<{len(x)}Q", *x)


class Observe:
    def install_watches(self):
        self.watches = {
            self.box + 80: "rows",
            self.channel + 0x180: "tx",
            self.backend: "backend",
            self.backend + 16: "directory",
            self.loader: "loader",
            self.loader + 16: "borrow",
        }
        for addr in self.watches:
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.change, begin=addr, end=addr)

    def change(self, u, kind, addr, n, val, *_):
        eq(n, 8)
        if self.rq(addr) != val:
            self.record(f"{self.watches[addr]}={val}", u.reg_read(IP))

    def rows(self):
        ctrl, mask = self.rq(self.box + 56), self.rq(self.box + 64)
        slots = [ctrl - 48 * (i + 1) for i, tag in enumerate(self.rd(ctrl, mask + 1)) if tag < 128]
        eq(len(slots), self.rq(self.box + 80))
        return sorted(self.rq(b + 32) for b in slots)

    def mark(self, action):
        if action == "free":
            victim = self.rq(self.uc.reg_read(DI))
            eq(victim, self.rows()[0])
        elif action == "release":
            button = self.buttons[self.counter]
            eq(self.rq(button + 72), 1)
            vec = self.rq(button + 64)
            eq(self.rd(self.rq(vec + 8) + 8, 16), words(56, 8))
            captures = self.rd(self.rq(vec), 56)
            eq(captures.count(words(self.channel)), 1)
            eq(captures.count(words(self.backend)), 1)
        elif action == "unref-scene":
            eq(self.counter in self.rows(), False)
        elif action == "disabled":
            eq(self.counter in self.rows(), True)
        return self.record(action, self.rq(self.uc.reg_read(SP)))

    def record(self, action, pc):
        self.log.append((action, *[self.rq(p) for p in self.watches]))
        if self.verbose:
            print(hex(pc), *self.log[-1])
        return 0

    def unref(self, u):
        resource = self.rq(u.reg_read(DI))
        if resource == 31:
            eq(self.rq(u.reg_read(DI) + 8), 32)
            return self.mark("unref-scene")
        eq(self.rq(u.reg_read(DI) + 8), 1)
        return self.mark("unref-texture")

    def rtti(self, u):
        name = self.rd(u.reg_read(SI), u.reg_read(DX))
        if name == b"clone":
            self.mark("copy-row")
        return 0

    def before(self, source, case):
        self.log = []
        if self.verbose:
            print(source, case)

    def after(self):
        eq([self.rq(self.backend + 16), self.rq(self.loader + 16)], [0, 0])
        eq(self.rq(self.channel + 0x180), self.rq(self.backend))
        eq(self.rq(self.channel + 0x180), 1 + len(self.buttons))
        return self.log


class Original(Observe, Rooms):
    def __init__(self, verbose):
        super().__init__()
        self.verbose = verbose
        for site, action in {
            0x4095A0: "root",
            0x8CAC40: "end-root",
            0x4DE050: "load",
            0x40CA50: "instance",
            0x8AEFF0: "add",
            0x4098F0: "bind",
            0x8CA920: "release",
            0x89A820: "disabled",
            0x3EC130: "label",
            0x8AEA80: "free",
            0x41CE80: "texture",
            0x3EC6F0: "icon",
        }.items():
            self.trace(site, lambda u, p, a=action: self.mark(a))
        self.trace(0x447E20, lambda u, p: self.mark("upcast"))
        self.trace(0x4066C0, lambda u, p: self.rtti(u))
        self.trace(0x88D750, lambda u, p: self.unref(u))
        self.install_watches()

    def find(self, u):
        name = self.rd(u.reg_read(CX), u.reg_read(R8)).decode()
        if name != "GraphwarRootNode":
            self.mark(name)
        return super().find(u)

    def run(self, source, case, row):
        self.before(source, case)
        self.step(case, row, row, glob=source == "broker")
        return self.after()


class PlayerLookup(Lookup):
    def install(self):
        pass

    def __init__(self, e):
        super().__init__(e)
        self.hasher = e.pick("::hash_one::<&core::net::socket_addr::SocketAddr>")


class Player(Observe, PlayerNodes):
    pair = Rooms.pair
    source = Rooms.source

    def __init__(self, path, verbose, previous):
        super().__init__(path)
        self.verbose = verbose
        legacy = rustc_196(path)
        # Godot borrow releases and resource loads return different success
        # discriminants in rustc 1.96 and 1.99.
        self.ok_tag = 3 if legacy else 2**32 - 1
        self.lan_absent = 2**63 + 1 if legacy else 2**64 - 2
        self.buttons = {}
        self.classes = {}
        self.counter = 100

        def get(*pieces):
            (pc,) = {
                p for p, n in self.symbols if all(x in n for x in pieces) and n.endswith(pieces[-1])
            }
            return pc

        self.process = get("::GraphwarLanVBox as ", "::IVBoxContainer>::process")
        # Reject an accidental swap of the negative-control and candidate libraries.
        types = {
            n.split("::re_export::", 1)[1].split(">", 1)[0]
            for _, n in self.symbols
            if n.startswith(
                "<hashbrown::map::HashMap<core::net::socket_addr::SocketAddr, godot_core::obj::gd::Gd<"
            )
            and ("::re_export::Node>" in n or "::re_export::Control>" in n)
        }
        eq(types, {"Node" if previous else "Control"})
        self.box = self.alloc(112)
        base = self.alloc(24)
        self.wr(base, words(11, 12, 13))
        self.invoke(get("::GraphwarLanVBox as ", "::IVBoxContainer>::init"), self.box, base)
        self.channel = self.rq(self.box + 8)
        self.guard = self.alloc(64)
        self.wr(self.guard, bytes(64))
        self.lookup = PlayerLookup(self)
        self.backend = self.lookup.container
        self.loader = self.alloc(768)
        # The video-codecs build stores the writer inline before both Rc fields.
        bias = 0x1500 if any(name == WRITER for _, name in self.symbols) else 0
        self.root = self.alloc(bias + 0x210)
        self.wr(self.backend, words(1, 1, 0))
        self.wr(self.loader, words(8, 1, 0))
        self.wq(self.root + bias + 0x168, self.backend)
        self.wq(self.root + bias + 0x1A0, self.loader)
        self.install_watches()
        layout = linux_player_layout(self, path)
        table = layout.binding
        drop = self.alloc(16)
        self.wq(table + 0x11E0, drop)
        self.hook(drop, lambda _: 0)
        self.wr(table + layout.live, bytes([1]))
        if layout.mode == "eager":
            self.wq(layout.table("scene"), 0)
            self.wq(layout.eager_ptr_slot("scene"), self.alloc(0x2000))
        for pc, n in self.symbols:
            if n.endswith(">>::check_rtti"):
                row = "re_export::Node" if previous else "re_export::Control"
                self.hook(pc, self.rtti if n.endswith("::" + row + ">>::check_rtti") else (lambda _: 0))
        self.child_sites = {
            kind: get("::GraphwarNodes>::get_node_by_name_rec::<", "::" + kind + ">")
            for kind in ("GraphwarButton", "Label", "Button")
        }
        for site in self.child_sites.values():
            self.hook(site, self.child)
        # process can inline every mode getter even when their symbols survive.
        # Seed the same four tables as the reference and observe actual Gd clones.
        self.hashers = tuple(
            get("::hash_one::<&gw2_rebuild::", f"::{mode.title()}Mode>") for mode in MODES
        )
        for pc in set(self.hashers):
            self.watch(pc, self.texture_key)
        Rooms.icons(self, self.hashers)
        self.texture_id = None
        self.hook("::RefCounted>::init_ref", self.tex)

        def optional(method, fn):
            if any(n.endswith(method) for _, n in self.symbols):
                self.hook(method, fn)

        for site, fn in [
            ("::InitTracker>::assert_constructed", lambda _: 0),
            ("::VBoxContainer>>::from_obj_sys_weak", lambda _: self.pair(11, 12)),
            ("::CanvasItem>::is_visible_in_tree", lambda _: 1),
            ("::VBoxContainer>>::is_dynamic_class", self.vbox_cast),
            (
                "::VBoxContainer>>::owned_cast::<godot_core::gen::classes::node::re_export::Node>",
                lambda u: self.result(u, 0, 11, 12),
            ),
            (
                "::GraphwarNodes>::get_node_by_name::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>",
                lambda u: self.result(u, 1, 21, 22, 23),
            ),
            ("::GraphwarRootNode>>::bind", self.root_bind),
            ("::BorrowState>::decrement_shared", lambda u: self.end(u, "end-root")),
            ("::BorrowState>::decrement_mut", lambda u: self.end(u, "release")),
            ("::GraphwarButton>>::bind_mut", self.bind),
            ("::Node>::add_child_full", lambda u: self.mark("add")),
            ("::Node>::queue_free", lambda u: self.mark("free")),
            ("::BaseButton>::set_disabled", lambda u: self.mark("disabled")),
            (
                "::Label>::set_text::<&godot_core::builtin::strings::gstring::GString>",
                lambda u: self.mark("label"),
            ),
            ("::Label>::set_text::<&alloc::string::String>", lambda u: self.mark("label")),
            ("::GString as core::convert::From<&str>>::from", lambda _: 999),
            ("::RefCounted>::unreference", self.unref),
            ("::BindingStorage>::ensure_main_thread", lambda _: 0),
            ("::Button>::__validated_obj", lambda _: 991),
            (
                "::texture_2d::re_export::Texture2D> as godot_core::meta::args::as_arg::AsArg<core::option::Option<godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>>>>::into_arg",
                lambda u: self.result(u, 1, u.reg_read(SI), 0),
            ),
        ]:
            optional(site, fn)
        # Depending on inlining, either the typed ptrcall or its closure survives.
        (icon,) = {
            pc for pc, name in self.symbols
            if "::meta::args::cow_arg::CowArg<core::option::Option<godot_core::obj::gd::Gd<" in name
            and "::Texture2D>>>,), ()>>::out_class_ptrcall" in name
            and name.endswith(("::out_class_ptrcall", "::out_class_ptrcall::{closure#0}>::{closure#0}, ()>"))
        }
        self.hook(icon, lambda u: self.mark("icon"))
        self.hook(
            "::Button>::set_button_icon::<&godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>>",
            lambda u: self.mark("icon"),
        )
        if previous:
            self.hook(
                "::ResourceLoader as godot_core::obj::traits::Singleton>::singleton",
                lambda _: self.pair(71, 72),
            )
            self.hook(
                "<&str as godot_core::meta::args::as_arg::AsArg<godot_core::builtin::strings::gstring::GString>>::into_arg",
                lambda u: self.result(u, 0, 703),
            )
            self.hook("::ResourceLoader>::load_full", lambda u: self.output(u, "load", 1, 31, 32))
            self.hook(
                "::Resource>>::cast::<godot_core::gen::classes::packed_scene::re_export::PackedScene>",
                lambda _: self.pair(31, 32),
            )
            self.hook("::ExInstantiate>::new", lambda u: u.reg_read(DI))
            self.hook("::PackedScene>::instantiate_full", self.instance)
        else:
            self.hook(get("<&str as ", "::GString>>::into_arg"), self.arg)
            self.hook(
                "::save_load::load_impl::<godot_core::gen::classes::packed_scene::re_export::PackedScene>",
                lambda u: self.output(u, "load", self.ok_tag, 31, 32),
            )
            self.hook(
                "::PackedScene>::instantiate_as::<godot_core::gen::classes::control::re_export::Control>",
                self.typed_instance,
            )
            self.hook(
                "::Control>>::owned_cast::<godot_core::gen::classes::node::re_export::Node>", self.cast
            )

    def arg(self, u):
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"res://game_room_entry.tscn")
        return self.result(u, 0, 703)

    def vbox_cast(self, u):
        # The Node upcast may inline into GraphwarLanVBox::root_node.
        eq(self.rd(u.reg_read(DI), 16), words(11, 12))
        eq(u.reg_read(SI), self.classes["Node"])
        return 1

    def typed_instance(self, u):
        eq(self.rd(u.reg_read(DI), 16), words(31, 32))
        self.mark("instance")
        self.counter += 10
        return self.pair(self.counter, self.counter + 1)

    def cast(self, u):
        return self.output(u, "upcast", 0, u.reg_read(SI), u.reg_read(DX))

    def result(self, u, *values):
        self.wr(u.reg_read(DI), words(*values))
        return u.reg_read(DI)

    def output(self, u, name, *values):
        self.mark(name)
        return self.result(u, *values)

    def instance(self, u):
        self.counter += 10
        return self.output(u, "instance", 1, self.counter, self.counter + 1)

    def root_bind(self, u):
        eq(self.rd(u.reg_read(DI), 16), words(21, 22))
        self.mark("root")
        return self.pair(self.guard, self.root)

    def end(self, u, kind):
        self.mark(kind)
        return self.result(u, self.ok_tag, 0, 0)

    def bind(self, u):
        key = self.rq(u.reg_read(SI))
        eq(key in self.buttons, False)
        p = self.buttons[key] = self.alloc(128)
        self.wr(p, bytes(56) + words(0, 8, 0))
        return self.output(u, "bind", self.guard, p, 0)

    def child(self, u):
        name = self.rd(u.reg_read(CX), u.reg_read(R8)).decode()
        k = u.reg_read(SI)
        return self.output(u, name, 1, k, k + 1, k + 2)

    def texture_key(self, u, pc, *_):
        # The hasher receives &table.random_state at +32, even for inlined lookups.
        slot, offset = divmod(u.reg_read(DI) - (self.loader + 24 + 32), 48)
        eq(offset, 0)
        eq(0 <= slot < len(MODES), True)
        eq(pc, self.hashers[slot])
        self.texture_id = 10 * (slot + 1) + self.rd(u.reg_read(SI), 1)[0]

    def tex(self, u):
        eq(self.rd(u.reg_read(DI), 16), words(self.texture_id, 1))
        self.texture_id = None
        self.mark("texture")
        return 1

    def run(self, source, case, row):
        self.before(source, case)
        self.source("lan", row)
        self.source("global", row)
        if row is None:
            self.wq(self.lookup.lan, self.lan_absent)
        self.wr(self.box + 104, bytes([source == "broker"]))
        try:
            self.invoke(self.process, self.box)
        except Exception:
            print("IP", hex(self.uc.reg_read(IP)), "returns", hex(self.rq(self.uc.reg_read(SP))))
            raise
        for p in self.buttons.values():
            eq(self.rq(p + 72), 1)
        return self.after()


def scenarios():
    yield "create", room()
    yield "reuse", room(title="Changed", locked=True)
    yield "replace", room(KEY6)
    yield "absent", None
    yield "clear", {}
    yield "empty", {}


def expected(case, previous):
    # Each transmitter corresponds to the VBox itself or to a retained callback.
    a, b, c = {
        "create": (0, 1, 2),
        "reuse": (1, 2, 2),
        "replace": (1, 2, 3),
        "absent": (1, 3, 3),
        "clear": (1, 3, 3),
        "empty": (0, 3, 3),
    }[case]
    order = ["root", f"backend={b + 1}"]
    if previous:
        order += ["loader=9"]
    order += ["end-root", "directory=1"]
    if not previous and case != "absent":
        order += ["root", "loader=9", "end-root"]
    if case in ("create", "reuse", "replace"):
        order += [f"tx={b + 1}"]
        if case == "reuse":
            order += [f"tx={b}"]
        else:
            order += ["load", "instance"]
            if not previous:
                order += ["copy-row", "upcast"]
            order += ["add", "copy-row"]
            if not previous:
                order += ["upcast"]
            order += ["JoinButton"]
            if previous:
                order += [f"backend={b + 2}"]
            else:
                order += ["root", f"backend={b + 2}", f"backend={b + 3}", f"backend={b + 2}", "end-root"]
            order += ["bind", "release", "unref-scene", f"rows={a + 1}"]
        prepare = ["copy-row"] if previous else ["copy-row", "upcast"]
        for control in ["JoinButton", "RoomName", "PlayerCount"]:
            order += prepare + [control, "disabled" if control == "JoinButton" else "label"]
        if previous:
            order += ["borrow=1"] + ["texture"] * 4
        for node in NODES:
            order += prepare + [node]
            if not previous:
                order += ["borrow=1", "texture"]
            order += ["icon", "unref-texture"]
            if not previous:
                order += ["borrow=0"]
        if previous:
            order += ["borrow=0"]
    if not previous and case != "absent":
        order += ["loader=8"]
    if case in ("replace", "clear"):
        if not previous:
            order += ["copy-row"]
        order += ["free", f"rows={int(case == 'replace')}"]
    order += ["directory=0"]
    if previous:
        order += ["loader=8"]
    order += [f"backend={c}"]
    state = dict(rows=a, tx=b, backend=b, directory=0, loader=8, borrow=0)
    for action in order:
        yield (action, *state.values())
        if "=" in action:
            key, value = action.split("=")
            state[key] = int(value)


class Absent(Exception):
    """Stop at the guest panic location, before unwinding."""


def intercept_unwrap(m):
    def panic(u):
        ptr, n, line, col = struct.unpack("<QQII", m.rd(u.reg_read(DI), 24))
        eq(m.rd(ptr, n), b"src/graphwar_lan_vbox.rs")
        raise Absent(line, col)

    m.hook(0x925410 if isinstance(m, Original) else "core::option::unwrap_failed", panic)


def missing_root(path, previous, queued):
    from room_lookup_oracle import V4

    m = Player(path, False, previous) if path else Original(False)
    m.before("missing", "root")
    m.sent = []
    if queued:
        data, result = m.alloc(32), m.alloc(64)
        m.wr(data, V4)
        sender = "::mpmc::Sender<core::net::socket_addr::SocketAddr>>::send"
        if path and not any(name.endswith(sender) for _, name in m.symbols):
            # When Sender::send is inlined, enter its unbounded channel arm.
            eq(m.rq(m.box), 1)
            send = m.pick("::mpmc::list::Channel<core::net::socket_addr::SocketAddr>>::send")
            m.invoke(send, result, m.channel, data, 0, 0xFFFFFFFF)
            eq(m.u32(result), 2)
        else:
            m.invoke(m.pick(sender) if path else 0x3F4970, result, m.box, data)
            eq(m.rd(result, 2), b"\x02\x00")
    lookup = []

    def fail(u):
        name = m.rd(u.reg_read(CX), u.reg_read(R8))
        eq(name, b"GraphwarRootNode")
        lookup.append(name)
        m.wr(u.reg_read(DI), bytes(32))
        return u.reg_read(DI)

    m.hook(
        "::GraphwarNodes>::get_node_by_name::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>"
        if path
        else 0x3AB590,
        fail,
    )
    intercept_unwrap(m)
    # Make the list invisible in the queued case to distinguish the two sites.
    if path:
        if queued:
            m.hook("::CanvasItem>::is_visible_in_tree", lambda _: 0)
    else:
        m.visible = not queued

    try:
        if path:
            m.invoke(m.process, m.box)
        else:
            m.invoke_sparse(0x4F90B0, m.box)
    except Absent as exc:
        eq(previous, False)
        if not path:
            eq(exc.args, (167, 141) if queued else (172, 137))
        result = exc.args
    else:
        eq(previous, True)
        result = None
    eq(len(lookup), 1)
    return result


def missing_icon(path, mode):
    """No icon for this slot. Finish the row and update every other slot in order."""
    m = Player(path, False, False) if path else Original(False)
    table = m.loader + 24 + mode * 48
    m.wr(m.rq(table), bytes([255]) * 48)
    m.wq(table + 24, 0)
    observed = m.run("lan", "create", room())
    regular = list(expected("create", False))
    first = [i for i, e in enumerate(regular) if e[0] == "texture"][mode]
    eq([e[0] for e in regular[first : first + 3]], ["texture", "icon", "unref-texture"])
    eq(observed, regular[:first] + regular[first + 3 :])


# JoinButton is looked up for the subscription, then again for the disabled flag.
WIDGETS = ("JoinButton", "JoinButton", "RoomName", "PlayerCount", *NODES)
SITES = ((90, 140), (110, 136), (113, 124), (116, 135), (122, 135), (127, 143), (132, 135), (137, 135))


def missing_widget(path, source, target):
    m = Player(path, False, False) if path else Original(False)
    names = []

    def child(u):
        name = m.rd(u.reg_read(CX), u.reg_read(R8)).decode()
        names.append(name)
        if len(names) - 1 == target:
            m.wr(u.reg_read(DI), bytes(32))
            return u.reg_read(DI)
        return m.child(u) if path else m.find(u)

    if path:
        for site in m.child_sites.values():
            m.hook(site, child)
    else:
        for pc in (0x3AD570, 0x3AF0A0, 0x3AC770):
            m.hook(pc, child)
    intercept_unwrap(m)
    m.before(source, "widget")
    m.source("lan", room())
    m.source("global", room())
    m.wr(m.box + 104, bytes([source == "broker"]))
    try:
        if path:
            m.invoke(m.process, m.box)
        else:
            m.visible = True
            m.steps = []
            m.invoke_sparse(0x4F90B0, m.box)
    except Absent as exc:
        eq(tuple(names), WIDGETS[: target + 1])
        eq(len(m.rows()), int(target > 0))
        if not path:
            eq(exc.args, SITES[target])
        return exc.args
    raise ValueError(("missing widget accepted", source, names))


def omissions(path, previous):
    locations = [missing_root(path, previous, queued) for queued in (False, True)]
    if not previous:
        eq(len(set(locations)), 2)
        sites = [
            [missing_widget(path, source, i) for i in range(len(WIDGETS))]
            for source in ("lan", "broker")
        ]
        eq(sites[0], sites[1])
        eq(len(set(sites[0])), len(WIDGETS))
        print("missing widgets (LAN and Global)", sites[0])
        for mode in range(4):
            missing_icon(path, mode)
    print("missing root (refresh, join)", locations, "missing icons", 0 if previous else 4)


def exercise(kind, path, trace):
    from itertools import zip_longest

    previous = kind == "previous"
    omissions(path, previous)
    result = {}
    for source in ("lan", "broker"):
        g = Player(path, trace, previous) if path else Original(trace)
        for case, row in scenarios():
            actual = g.run(source, case, row)
            for i, (event, want) in enumerate(zip_longest(actual, expected(case, previous))):
                if event != want:
                    raise ValueError((kind, source, case, i, event, want))
            result[source, case] = actual
    for case, _ in scenarios():
        eq(result["lan", case], result["broker", case])
    print(kind, len(result), "frames", sum(map(len, result.values())), "observations")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument(
        "--trace", action="store_true", help="Log return/write PC and six pre-instruction counters."
    )
    p.add_argument(
        "--previous", type=Path, help="Verify the Gd<Node> implementation as a negative control."
    )
    p.add_argument("--player", type=Path)
    args = p.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O to retain room_list_oracle checks")
    ref = exercise("original", None, args.trace)
    if args.previous:
        other = exercise("previous", args.previous, args.trace)
        eq(sum(other[c] != ref[c] for c in ref), len(ref))
    if args.player:
        eq(exercise("player", args.player, args.trace), ref)


if __name__ == "__main__":
    main()
