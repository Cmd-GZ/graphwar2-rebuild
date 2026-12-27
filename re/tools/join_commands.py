#!/usr/bin/env python3
"""Exercise seven Linux lobby commands from the actual button dispatcher.

Synthetic Godot nodes and address input. Stub the engine, setup clear, network,
worker and large object teardown boundaries. Never open sockets or run threads.
"""

import argparse
from dataclasses import dataclass
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path

from exit_play_oracle import SCREENS
from lan_lifetime_oracle import EMPTY, address
from linux_oracle import SHA256
from plane_state_oracle import GodotCalls
from player_machine import CX, DI, DX, IP, R8, R9, SI, rustc_196
from replay_owner import eq, words
from remote_route import COMMAND, hook_remote
from replay_setup_nodes import End, EXIT as SETUP, NAMES, NEG, PlayerSetup, SetupOracle
from room_lookup_oracle import socket
from setup_pair import WRITER
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE

PREVIOUS = {
    "5867b1ca0e408c7ebb9e70e9b0c8c31b2bcb99aca1c916cd93f9d323706b30ca",
    "41fd56d93763e773101d8748a6391eabea6ae61e2dc390b81adbd45c355fb59e",
}
JOIN, ENTER, EXIT = "join_join_ip", "multiplayer", "exit_lan_lobby"
CANCEL, STOP, OK = "cancel_join_ip", "cancel_connecting", "ok_disconnected"
V4, V6 = b"192.0.2.22:42970", b"[2001:db8::f%7]:35245"
INPUT = {V4: ["192.0.2.22", 42970, 0, 0], V6: ["2001:db8::f", 35245, 0, 7]}
BROKER = socket("192.0.2.11", 41002)
VIEWS = (
    "PlayScreen",
    "MainMenu",
    "Campaign",
    "LanLobby",
    "ReplayLobby",
    "JoinIpPopUp",
    "ConnectingPopUp",
    "DisconnectedPopUp",
    "background",
)


@dataclass(frozen=True)
class Case:
    cmd: str
    mode: int = 2
    text: bytes = b""
    lan: bool = True
    broker: bool = True
    populated: bool = False
    replace_ad: bool = False
    flip: int | None = None
    fail: str = ""


def cases():
    yield Case(JOIN, text=V4)
    yield Case(JOIN, text=V6)
    yield Case(ENTER, mode=0, lan=False, broker=False, replace_ad=True)
    yield Case(ENTER, mode=0, fail="backend")
    yield Case(EXIT, replace_ad=True)
    yield Case(EXIT, lan=False, broker=False)
    yield Case(CANCEL)
    yield Case(STOP, broker=False)
    for mode in range(5):
        yield Case(OK, mode)
    # Inject at a call boundary to identify the mode sample used by the branch.
    yield Case(OK, mode=1, populated=True, flip=2)
    yield Case(SETUP, populated=True, replace_ad=True)
    yield Case(SETUP, flip=1)
    yield Case(SETUP, mode=1, lan=False, broker=False, flip=2)
    yield Case(SETUP, fail="setup")
    yield Case(SETUP, fail="loader")


class Commands:
    def __init__(self, path):
        self.original = orig = path is None
        m = self.m = SetupOracle() if orig else PlayerSetup(path)
        self.entry = 0x3B0830 if orig else m.pick("::GraphwarRootNode>::process_button_pressed")
        video = orig or any(name == WRITER for _, name in m.symbols)
        m.root, m.loader, m.setup = m.alloc(0x1800), m.alloc(48), m.alloc(0x260)
        m.root_cell, m.root_ptr, m.setup_ptr = m.alloc(48), m.alloc(16), m.alloc(16)
        m.wq(m.root_ptr, m.root_cell)
        m.wq(m.setup_ptr, m.setup)
        alive = m.alloc(24)
        m.wq(alive + 16, 1)
        self.be = b = m.alloc(0x400)
        self.arc, self.key = m.alloc(64), m.alloc(64)
        m.rcs = {"loader": m.loader, "backend": b}
        base = m.root + (0x1500 if video else 0)
        self.mode, self.table, self.holder = base + 0x204, base + 0x138, m.root + 0x58
        legacy = orig or rustc_196(path)
        self.none = 1 << 63 if legacy else NEG
        self.empty_lan, self.empty_server = (EMPTY, 4) if legacy else (NEG - 1, NEG - 1)
        m.wq(m.root + 0xB0, self.none)
        if video:
            m.wq(m.root + 0xC8, self.none)
        m.wr(base + 0x120, words(alive, 6, 1006))
        m.wq(base + 0x168, b)
        m.wq(base + 0x1A0, m.loader)
        m.wr(base + 0xE0, BROKER)
        m.wq(base + 0x200, 45454)
        m.record = self.record
        m.names, m.compatible, m.no_root = dict(NAMES), {3, 7}, False
        # This table is only iterated, never queried by hash.
        slots = GodotCalls(m).table(self.table, 40, [1, 5, 7, 10, 16, 19, 22, 25, 29])
        self.nodes = {}
        for j, (row, name) in enumerate(zip(slots, VIEWS, strict=True)):
            text = m.alloc(len(name))
            m.wr(text, name.encode())
            m.wr(row, words(len(name), text, len(name), 100 + j, 1100 + j))
            self.nodes[row + 24] = name

        if orig:
            eq(
                [m.rq(a) for a in (0x9BAC98, 0x9BA5A0, 0x9BAAB0, 0x9BBD18, 0x9BBD28)],
                [0x3C2530, 0x528070, 0x5159A0, 0x457480, 0x457600],
            )
            # Replay setup normally stops at these boundaries. Run their bodies here.
            for pc in (0x5147F0, 0x514860, 0x514EA0, 0x515500, 0x3AF850):
                del m.hook_funcs[pc]
            m.hook(0x5159A0, self.connect)
            m.hook(0x406840, lambda _: None)
            m.hook(0x406250, lambda _: None)
            m.hook(0x4066C0, self.ad_check)
            table = m.rq(0x9BA6B0)
            m.trace(0x528070, self.dealloc)
        else:
            for pc, name in m.symbols:
                if name.endswith("::Control>>::check_rtti"):
                    m.hook(pc, self.ad_check)
            # Only the earlier Join-IP path queries tree membership.
            if any(name.endswith("::Node>::is_inside_tree") for _, name in m.symbols):
                m.hook("::Node>::is_inside_tree", self.inside_tree)
            cast = "::GraphwarRootNode>>::owned_cast::<godot_core::gen::classes::node::re_export::Node>"
            if any(name.endswith(cast) for _, name in m.symbols):
                m.hook(cast, lambda u: m.wr(u.reg_read(DI), words(0, 6, 1006)))
            m.hook("::UdpSocket>::local_addr", self.local_addr)
            m.hook("::env::_var" if legacy else "::env::var::inner", self.env)
            m.hook("core::cell::panic_already_borrowed", lambda _: m.stop("borrow_failed"))
            table = m.pick("::BindingStorage>::storage::BINDING")
            free = m.one("__rustc::__rust_dealloc")
            self.discard = m.hooks[free]
            m.hook(free, self.dealloc)
            hook_remote(m, COMMAND, b, self.connect)
        destroy = m.alloc(16)
        m.wq(table + 0x11E0, destroy)
        m.hook(destroy, self.destroy)
        for pc, suffix, fn in (
            (
                0x3AB490,
                "::GraphwarNodes>::get_node_by_name::<godot_core::gen::classes::line_edit::re_export::LineEdit>",
                self.edit,
            ),
            (0x8B8D30, "::LineEdit>::get_text", self.read),
            (
                0x89D700,
                "<godot_core::builtin::strings::gstring::GString as core::fmt::Display>::fmt",
                self.display,
            ),
            (0x457480, "::GraphwarLanBroadcasterV6>::new", self.lan_new),
            (0x457600, "::GraphwarLanBroadcasterV6>::start", self.lan_start),
            (0x4585E0, "::GraphwarServerBrokerHandler>::new", self.broker_new),
            (0x4587F0, "::GraphwarServerBrokerHandler>::start", self.broker_start),
            (0x4586D0, "::GraphwarServerBrokerHandler>::stop", lambda _: self.mark("broker.stop")),
            (0x8AB200, "::CanvasItem>::set_visible", self.visible),
            (0x8AAC90, "::CanvasItem>::is_visible", self.is_visible),
            (0x39FE10, "::Object>::call_deferred::<&str>", self.defer),
            (0x8AA2C0, "::Variant as core::ops::drop::Drop>::drop", self.drop_variant),
        ):
            m.hook(pc if orig else suffix, fn)
        drop = "drop_in_place" if legacy else "drop_glue"
        for pc, suffix, event in (
            (0x516370, "::GraphwarGameClient>::disconnect", "client.disconnect"),
            (
                0x5215A0,
                f"::{drop}::<gw2_rebuild::graphwar_game_client::GraphwarGameClient>",
                "client.drop",
            ),
            (
                0x521930,
                f"::{drop}::<gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer>",
                "replay.drop",
            ),
            (0x44F750, "::GraphwarGameServer>::stop", "server.stop"),
            (
                0x521700,
                f"::{drop}::<gw2_rebuild::graphwar_game_server::GraphwarGameServer>",
                "server.drop",
            ),
        ):
            m.hook(pc if orig else suffix, lambda _, key=event: self.mark(key))
        for pc, suffix, fn in (
            (0x3AF850, "::GraphwarRootNode>::switch_to", self.show),
            (
                0x92EAF0,
                "<core::net::socket_addr::SocketAddr as core::str::traits::FromStr>::from_str",
                self.parse,
            ),
        ):
            if orig:
                m.trace(pc, fn)
            else:
                m.watch(m.pick(suffix), fn)
        for ptr, name in (
            (b + 16, "backend"),
            (b + 0x1F8, "client"),
            (b + 0x78, "server"),
            (b + 0x128, "lan"),
            (b + 0x240, "broker"),
            (m.loader + 16, "loader"),
            (self.mode, "mode"),
        ):
            m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.memory, name, begin=ptr, end=ptr)

    def mark(self, name):
        m = self.m
        self.events.append((name, m.rq(self.be + 16), hex(m.uc.reg_read(IP))))
        if self.case.flip is not None and name == (
            "clear_state" if self.case.cmd == SETUP else "server.stop"
        ):
            m.wr(self.mode, bytes([self.case.flip]))

    def memory(self, u, kind, p, size, val, key):
        write = kind == UC_MEM_WRITE
        if key == "mode":
            self.mark(f"mode={val & 255}" if write else "mode")
        elif key in ("loader", "backend"):
            if write:
                eq(size, 8)
                self.mark(f"{key}={val}")
        elif not write:
            self.mark(key)
        elif key == "broker":
            self.mark(f"broker={int(bool(val))}")
        elif key == "lan" and self.case.cmd == EXIT:
            eq(val & NEG, self.empty_lan)
            self.mark("lan=0")

    def record(self, name, *args, **kw):
        m = self.m
        if name.endswith("_failed"):
            self.mark(name)
        elif self.case.cmd == JOIN and name in ("base_mut", "release_base"):
            eq(m.rq(m.root_cell), int(name == "release_base"))
            eq(m.rq(m.root_cell + 32), m.rq(m.root_cell))
            self.mark(name)
        elif self.case.cmd == SETUP and name in (
            "base_mut",
            "get_node_by_name",
            "release_base",
            "bind_mut",
            "clear_state",
            "release_setup",
        ):
            eq(m.rq(m.root_cell), int(name in ("get_node_by_name", "release_base")))
            eq(m.rq(m.root_cell + 32), m.rq(m.root_cell))
            eq(m.rq(m.setup + 0x218), int(name in ("clear_state", "release_setup")))
            if name == "bind_mut":
                eq(m.rq(m.uc.reg_read(SI)) if self.original else args[0], 7)
            if name in ("clear_state", "release_setup"):
                eq(m.rq(m.loader + 16), int(name == "clear_state"))
            self.mark(name)

    def inside_tree(self, u):
        eq(self.m.rq(u.reg_read(DI)), 6)
        self.mark("is_inside_tree")
        return 1

    def edit(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), (6, 1006))
        eq(self.m.rd(u.reg_read(CX), u.reg_read(R8)), b"JoinIpIpLineEdit")
        depth = self.m.rq(self.m.root_cell)
        eq(self.m.rq(self.m.root_cell + 32), depth)
        self.mark(f"edit.depth={depth}")
        self.m.wr(u.reg_read(DI), words(1, 72, 1072))

    def read(self, u):
        eq((self.m.rq(self.m.root_cell), self.m.rq(self.m.root_cell + 32)), (0, 0))
        eq(self.m.rq(u.reg_read(DI)), 72)
        self.mark("get_text")
        return 31337

    def display(self, u):
        m, text = self.m, self.case.text
        eq(m.rq(u.reg_read(DI)), 31337)
        self.ptr = m.alloc(len(text)) if self.original else m.new(len(text), 1)
        m.wr(self.ptr, text)
        m.wr(m.rq(u.reg_read(SI)), words(len(text), self.ptr, len(text)))
        return 0

    def parse(self, u, *_):
        eq((u.reg_read(SI), u.reg_read(DX)), (self.ptr, len(self.case.text)))
        eq(self.m.rd(self.ptr, len(self.case.text)), self.case.text)
        self.mark("parse")

    def dealloc(self, u, *_):
        if u.reg_read(DI) == self.ptr:
            eq((u.reg_read(SI), u.reg_read(DX)), (len(self.case.text), 1))
            self.mark("String.free")
        if not self.original:
            return self.discard(u)

    def destroy(self, u):
        eq(self.m.rq(u.reg_read(DI)), 31337)
        self.mark("GString.drop")

    def connect(self, u, receiver=None):
        eq(u.reg_read(DI) if receiver is None else receiver, self.be + 24)
        eq(address(self.m.rd(u.reg_read(SI), 32)), INPUT[self.case.text])
        self.mark("connect")

    def lan_new(self, u):
        eq(u.reg_read(SI) & 65535, 45454)
        self.lan = u.reg_read(DI)
        self.m.wr(self.lan, bytes(0xC0))
        self.mark("lan.new")
        return self.lan

    def lan_start(self, u):
        eq(u.reg_read(DI if self.original else SI), self.lan)
        self.mark("lan.start")
        if not self.original:
            self.m.wr(u.reg_read(DI), BROKER)
            return u.reg_read(DI)

    def local_addr(self, u):
        eq(u.reg_read(SI), self.be + 0x1E0)
        self.mark("local_addr")
        self.m.wr(u.reg_read(DI), BROKER)
        return u.reg_read(DI)

    def env(self, u):
        self.mark(self.m.rd(u.reg_read(SI), u.reg_read(DX)).decode())
        self.m.wr(u.reg_read(DI), words(1, self.none, 0, 0))
        return u.reg_read(DI)

    def broker_new(self, u):
        self.mark("broker.new")
        self.m.wr(u.reg_read(DI), words(self.arc, 0, 0, 0, 0, 0, 0))
        return u.reg_read(DI)

    def broker_start(self, u):
        eq(self.m.rq(u.reg_read(DI)), self.arc)
        eq(self.m.rq(self.be + 0x240), 0)
        eq(address(self.m.rd(u.reg_read(SI), 32)), address(BROKER))
        self.mark("broker.start")

    def show(self, u, *_):
        m = self.m
        eq(u.reg_read(DI), self.table if self.original else m.root)
        if self.original:
            assert u.reg_read(CX) != self.holder
            eq(m.rq(u.reg_read(CX)), int(self.case.replace_ad))
        eq(self.target, None)
        eq(m.rd(self.mode, 1)[0], {ENTER: 2, EXIT: 0}.get(self.case.cmd, self.current_mode))
        self.target = m.rd(u.reg_read(SI), u.reg_read(DX)).decode()
        eq((m.rq(self.be + 16), m.rq(m.setup + 0x218), m.rq(m.loader + 16)), (0, 0, 0))

    def ad_check(self, u):
        op = self.m.rd(u.reg_read(SI), u.reg_read(DX)).decode()
        self.mark(f"{op}.{self.m.rq(u.reg_read(DI))}")

    def is_visible(self, u):
        assert self.target is not None
        eq(self.nodes[u.reg_read(DI)], "PlayScreen")
        self.mark("is_visible")
        if self.case.replace_ad:
            self.m.wr(self.holder, words(1, 50, 1050))
        return 1

    def defer(self, u):
        ptr = u.reg_read(SI)
        eq(self.m.rd(u.reg_read(DX), u.reg_read(CX)), b"create_ad_view")
        eq((u.reg_read(R8), u.reg_read(R9)), (8, 0))
        kind = "root" if ptr == self.holder + 8 else "copy"
        self.mark(f"defer.{self.m.rq(ptr)}.{kind}")
        self.variant = u.reg_read(DI)
        self.m.wr(self.variant, bytes(24))
        return self.variant

    def drop_variant(self, u):
        eq(u.reg_read(DI), self.variant)
        self.mark("variant.drop")
        self.variant = None

    def visible(self, u):
        self.mark(f"{self.nodes[u.reg_read(DI)]}={u.reg_read(SI) & 255}")

    def run(self, case):
        self.case, self.events, self.ptr, self.variant = case, [], None, None
        self.target = None
        self.current_mode = case.mode if case.flip is None else case.flip
        m, b = self.m, self.be
        m.visits, m.casts, m.entries, m.seen, m.log = [], [], [], [], []
        m.wr(m.root_cell, words(0, m.root, 0, 1, 0, 0))
        m.wr(m.setup + 0x208, words(m.setup, int(case.fail == "setup"), 0))
        m.wr(m.loader, words(1, 1, NEG if case.fail == "loader" else 0))
        m.wr(b, bytes(0x400))
        m.wr(b, words(4, 1, int(case.fail == "backend"), 1 if case.populated else 2))
        m.wq(b + 0x78, 1 if case.populated else self.empty_server)
        m.wq(b + 0x1F8, int(case.populated))
        m.wq(b + 0x128, 0 if case.lan else self.empty_lan)
        m.wq(b + 0x1E0, 0xFFFFFFFF if case.cmd == EXIT else 37)
        m.wr(self.arc, words(2, 1))
        m.wq(b + 0x240, self.arc if case.broker else 0)
        m.wr(self.holder, words(int(case.replace_ad), 40, 1040))
        m.wr(self.mode, bytes([case.mode, 1]))
        m.wr(self.key, case.cmd.encode())
        try:
            (m.invoke_sparse if self.original else m.invoke)(
                self.entry, m.root, self.key, len(case.cmd)
            )
        except End:
            assert case.fail
        else:
            assert not case.fail
            eq(
                (m.rq(b + 16), m.rq(m.loader + 16), m.rq(m.root_cell), m.rq(m.setup + 0x218)),
                (0, 0, 0, 0),
            )
            eq((m.rq(b + 0x1F8), m.rq(b + 24), m.rq(b + 0x78)), (0, 2, self.empty_server))
            opened = self.target == "LanLobby"
            lan = case.cmd != EXIT and (case.lan or opened)
            broker = case.cmd != EXIT and (case.broker or opened)
            eq(m.rq(b + 0x128) != self.empty_lan, lan)
            eq(m.rq(b + 0x240), self.arc if broker else 0)
            eq(m.rd(self.mode, 1)[0], {ENTER: 2, EXIT: 0}.get(case.cmd, self.current_mode))
            if not self.original:
                assert self.ptr not in m.blocks
            eq(self.variant, None)
        return self.events


def expected(c, old):
    def exclusive(*events):
        return ["backend=-1", *events, "backend=0"]

    out = ["mode"] if old else []
    if c.cmd == JOIN:
        out += (
            ["is_inside_tree", "edit.depth=0"] if old else ["base_mut", "edit.depth=1", "release_base"]
        )
        out.append("get_text")
        if old:
            out += ["GString.drop", "parse"] + exclusive("connect") + ["String.free"]
        else:
            out += ["parse", "String.free", "GString.drop"] + exclusive("connect")
        return None, out
    if c.fail == "backend":
        return None, out + ["borrow_failed"]
    if c.cmd in (SETUP, OK, STOP):
        if c.populated:
            out += exclusive("client", "client.disconnect", "client.drop", "replay.drop")
            out += exclusive("server", "server.stop", "server.drop")
        else:
            out += exclusive("client") + exclusive("server")
    if c.cmd == SETUP:
        out += ["base_mut", "get_node_by_name", "release_base", "bind_mut"]
        if c.fail:
            return None, out + ["bind_failed" if c.fail == "setup" else "borrow_failed"]
        out += ["loader=1", "clear_state", "loader=0", "release_setup"]
    if c.cmd in (SETUP, OK) and not old:
        out += ["mode"]
    mode = c.mode if old or c.flip is None else c.flip
    target = {EXIT: "MainMenu", ENTER: "LanLobby", CANCEL: "LanLobby", STOP: "LanLobby"}.get(
        c.cmd, SCREENS[mode]
    )
    if c.cmd == EXIT:
        out += exclusive("lan", "lan=0") if c.lan else exclusive("lan")
        out += exclusive("broker", "broker.stop", "broker=0") if c.broker else exclusive("broker")
        out.append("mode=0")
    if target == "LanLobby":
        if c.lan:
            out += exclusive("lan", "local_addr") if old else exclusive("lan")
        else:
            out += exclusive("lan", "lan.new", "lan.start")
        if old:
            out.append("broker")
            if not c.broker:
                out += ["GW2_BROKER_ADDR", "GW2_BROKER_URL"]
        if not c.broker:
            out += exclusive("broker", "broker.new", "broker.start", "broker=1")
        elif not old:
            out += exclusive("broker")
        if c.cmd == ENTER:
            out.append("mode=2")
    if c.replace_ad and not old:
        out.append("clone.40")
    out.append("is_visible")
    if c.replace_ad:
        out += ["upcast_ref.50", "defer.50.root"] if old else ["upcast_ref.40", "defer.40.copy"]
        out.append("variant.drop")
    out.extend(f"{name}={int(name == target)}" for name in VIEWS if name != "background")
    return target, out


def normalized(events, case, original, previous):
    # The command adapter may take an early snapshot. A later read is still
    # required after stop_server / release_setup if the branch uses the mode.
    if not original and not previous and events and events[0][0] == "mode":
        events = events[1:]
    names = []
    borrowed = int(case.fail == "backend")
    tested = set()
    for name, before, pc in events:
        assert before == borrowed, (name, pc, before, borrowed)
        if name == "backend=-1":
            eq(borrowed, 0)
            borrowed = NEG
            tested.clear()
        elif name == "backend=0":
            eq(borrowed, NEG)
            borrowed = 0
        elif name in ("lan", "client", "server", "broker") and borrowed == NEG:
            # Inlined drops may re-test the same discriminant under one guard.
            if name in tested:
                continue
            tested.add(name)
        elif case.cmd == EXIT and name in ("lan=0", "broker=0") and not case.lan and not case.broker:
            # A redundant None store may be eliminated in the optimized player.
            eq(borrowed, NEG)
            assert not previous and name.split("=")[0] in tested
            continue
        names.append(name)
    return names


def check(path=None, previous=False, trace=False):
    if previous and sha256(path.read_bytes()).hexdigest() not in PREVIOUS:
        raise SystemExit("Expected one of the previous unstripped Linux player or video builds")
    if path is None:
        print("Linux reference", SHA256)
    vm = Commands(path)
    trials = list(cases())
    mismatches = 0
    for c in trials:
        try:
            events = vm.run(c)
            if vm.original and c.cmd == EXIT and not c.lan:
                eq(
                    [name for name, *_ in events if name in ("lan=0", "broker=0")],
                    ["lan=0", "broker=0"],
                )
            if trace:
                print(c, vm.target, events)
            target, want = expected(c, previous)
            got = normalized(events, c, vm.original, previous)
            if (vm.target, got) != (target, want):
                mismatches += 1
                first = next(((x, y) for x, y in zip_longest(got, want) if x != y), None)
                print(c, "observed / expected", (vm.target, target), "first different event", first)
        except Exception:
            print("Failed", c, hex(vm.m.uc.reg_read(IP)), vm.events)
            raise
    if mismatches:
        raise SystemExit(f"{mismatches}/{len(trials)} dispatch traces differed")
    print(len(trials), "dispatch cases,", "previous order" if previous else "reference order")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to preserve imported oracle checks")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--trace", action="store_true")
    target = ap.add_mutually_exclusive_group()
    target.add_argument("--previous", type=Path, help="Check a pinned build for known differences")
    target.add_argument(
        "--player", type=Path, help="Require reference order in an unstripped player or video build"
    )
    args = ap.parse_args()
    check(trace=args.trace)
    if args.previous or args.player:
        check(args.previous or args.player, bool(args.previous), args.trace)
