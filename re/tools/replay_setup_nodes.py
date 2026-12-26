"""Offline Linux 2.0.60 process_button_pressed -> Setup node and guards.

The original runs all enclosing commands. The optimized player runs the full
replay dispatch and the other two setup actions. Both use a seven-node tree.
"""

import argparse
import json
import struct
import sys
from collections import Counter
from pathlib import Path

from graphwar_nodes_oracle import RDI, RDX, RSI, Oracle
from linux_oracle import REF_DIR, SHA256, _require
from replay_owner import PlayerTree, eq, words
from setup_pair import WRITER
from unicorn.x86_const import UC_X86_REG_RCX, UC_X86_REG_RIP, UC_X86_REG_RSP

REPLAY = "replay"
BACK = "exit_replay_lobby"
EXIT = "exit_game_setup"
NEG = (1 << 64) - 1
MAX = (1 << 63) - 1
CALLS = {
    0x4C6CC0: ("update", "replay"),
    0x3D9B50: ("enable_replay_buttons", "play"),
    0x3D9E40: ("disable_replay_buttons", "play"),
    0x5147F0: ("stop_client", "backend"),
    0x514860: ("stop_server", "backend"),
    0x514EA0: ("start_lan_broadcaster", "backend"),
    0x515500: ("start_server_broker_handler", "backend"),
}
REF = {"backend": 0x1668, "loader": 0x16A0, "play": 0x16C8, "replay": 0x16E8}
NAMES = {
    1: "Window",
    2: "GraphwarSetupControl",
    3: "GraphwarSetupControl",
    4: "GraphwarSetupControx",
    5: "Other",
    6: "GraphwarRootNode",
    7: "GraphwarSetupControl",
}
TRACES = {
    0x3A0810: "base_mut",
    0x41D110: "clone",
    0x447D10: "cast_node",
    0x3AB0A0: "get_node_by_name",
    0x47FB90: "release_base",
    0x409FB0: "bind_mut",
    0x47FA50: "setup_deref",
    0x47F890: "release_setup",
    0x3B2E99: "between_stop_borrows",
    0x3B38F3: "between_start_borrows",
    0x3B22A1: "before_play",
    0x3B237F: "after_setup",
    0x3B2CAA: "after_setup",
    0x3B2FA1: "after_setup",
}


class End(Exception):
    pass


class SetupOracle(Oracle):
    def __init__(self):
        super().__init__()
        _require(self.data == (REF_DIR / "game/libgraphwarrust.so").read_bytes())
        _require(
            self.rq(0x9BA870) == 0x925410
            and self.rd(0x2A8EAD, 43) == b"called `Option::unwrap()` on a `None` value"
        )
        for pc, name in TRACES.items():
            self.trace(pc, lambda uc, a, n=name: self.record(n, uc))
        for pc, (name, owner) in CALLS.items():
            self.hook(pc, lambda uc, n=name, o=owner: self.boundary(n, o, uc))
        self.hook(0x4C5E10, self.setup_call)
        self.hook(0x4C1AE0, self.setup_call)
        self.hook(0x3AF850, self.screen)
        self.hook(0x407100, self.check_setup)
        self.hook(self.rq(0x9BA6D0), self.borrow_failed)
        self.hook(self.rq(0x9BA878), self.borrow_failed)
        self.hook(0x497AC0, self.bind_failed)
        table = self.rq(0x9BA6B0)
        for off, cb in ((0x428, self.binding), (0x460, lambda u: u.reg_read(RDI) + 1000)):
            ptr = self.alloc(8)
            self.wq(table + off, ptr)
            self.hook(ptr, cb)

    def is_class(self, uc):
        obj = self.rq(uc.reg_read(RDI))
        (name,) = [n for n, (idx, _, _) in self.classes.items() if idx == uc.reg_read(RSI)]
        if obj == 6 and name in ("GraphwarRootNode", "Node"):
            return 1
        return super().is_class(uc)

    def binding(self, uc):
        obj = uc.reg_read(RDI)
        _require(obj in (6, 7, 3), obj)
        return self.root_ptr if obj == 6 else self.setup_ptr

    def check_setup(self, uc):
        _require(self.rd(uc.reg_read(RSI), uc.reg_read(RDX)) == b"bind_mut")
        _require(self.rq(uc.reg_read(RDI)) in self.compatible)

    def location(self, uc):
        loc = uc.reg_read(RDI)
        return f"{self.rd(self.rq(loc), self.rq(loc + 8)).decode()}:{self.u32(loc + 16)}:{self.u32(loc + 20)}"

    def unwrap_failed(self, uc):
        self.record("unwrap_failed", uc, loc=self.location(uc))
        raise End

    def borrow_failed(self, uc):
        self.record("borrow_failed", uc, loc=self.location(uc))
        raise End

    def bind_failed(self, uc):
        self.record("bind_failed", uc)
        raise End

    def record(self, name, uc, **kw):
        pc = uc.reg_read(UC_X86_REG_RIP)
        root = self.rq(self.root_cell)
        _require(root == self.rq(self.root_cell + 32))
        setup = self.rq(self.setup + 0x218)
        rc = {}
        for key, ptr in self.rcs.items():
            value = self.rq(ptr + 16)
            if value:
                rc[key] = -1 if value == NEG else value
        if name == "get_node_by_name":
            _require((uc.reg_read(RSI), uc.reg_read(RDX)) == (6, 1006))
        if name == "bind_mut":
            kw["node"] = self.rq(uc.reg_read(RSI))
        if name == "base_mut":
            _require(uc.reg_read(RSI) == self.root)
        if name in (
            "get_node_by_name",
            "unwrap_failed",
            "borrow_failed",
            "bind_failed",
            "release_setup",
            "bind_mut",
        ):
            kw["ret"] = hex(self.rq(uc.reg_read(UC_X86_REG_RSP)))
        self.events.append(
            dict(
                pc=hex(pc),
                name=name,
                base_depth=root,
                setup_mut=setup,
                setup_shared=self.rq(self.setup + 0x210),
                rc=rc,
                mode=self.rd(self.root + 0x1704, 1)[0],
                **kw,
            )
        )

    def boundary(self, name, owner, uc):
        _require(self.rcs[owner] + 24 == uc.reg_read(RDI), name)
        _require(self.rq(self.rcs[owner] + 16) == NEG)
        if name == "start_lan_broadcaster":
            _require(uc.reg_read(RSI) == self.u32(self.root + 0x1700))
        if name == "start_server_broker_handler":
            _require(self.rd(uc.reg_read(RSI), 32) == self.rd(self.root + 0x15E0, 32))
        self.record(name, uc)

    def setup_call(self, uc):
        _require(uc.reg_read(RDI) == self.setup)
        arg = uc.reg_read(RSI)
        if uc.reg_read(UC_X86_REG_RIP) == 0x4C5E10:
            _require(arg in (0, 1))
            self.record("enable_play_chat_button", uc, enabled=bool(arg))
        else:
            _require(arg == self.rcs["loader"] + 24)
            self.record("clear_state", uc, arg="&loader")

    def screen(self, uc):
        _require(uc.reg_read(RDI) == self.root + 0x1638)
        _require(self.rq(uc.reg_read(UC_X86_REG_RCX)) == 0)
        self.record("show", uc, screen=self.rd(uc.reg_read(RSI), uc.reg_read(RDX)).decode())

    def run_case(self, cmd, mode, variant="ok"):
        self.names = dict(NAMES)
        self.no_root = variant == "no_window"
        self.compatible = {3, 7}
        if variant in ("wrong_type", "no_controls_wrong_type"):
            self.compatible = set()
        if variant == "wrong_name":
            self.names = {k: s + "!" for k, s in self.names.items()}
        if variant == "later_match":
            self.compatible = {3}
        self.visits, self.casts, self.entries, self.events = [], [], [], []
        self.root = r = self.alloc(0x1710)
        self.wr(r, bytes(0x1710))
        self.wr(r + 0x1704, bytes([mode]))
        self.wr(r + 0x1700, struct.pack("<I", 45454))
        self.wr(r + 0x15E0, bytes(range(32)))
        self.wq(r + 0xB0, 1 << 63)
        self.root_cell = self.alloc(0x30)
        self.wr(self.root_cell, struct.pack("<6Q", 0, r, 0, 1, 0, 0))
        self.root_ptr = self.alloc(0x30)
        self.wq(self.root_ptr, self.root_cell)
        alive = self.alloc(24)
        self.wq(alive + 16, 1)
        self.wr(r + 0x1620, struct.pack("<3Q", alive, 6, 1006))
        self.setup = self.alloc(0x240)
        self.wr(self.setup, bytes(0x240))
        self.wq(self.setup + 0x208, self.setup)
        if variant == "setup_shared":
            self.wq(self.setup + 0x210, 1)
        if variant == "setup_busy":
            self.wq(self.setup + 0x218, 1)
        self.setup_ptr = self.alloc(0x30)
        self.wq(self.setup_ptr, self.setup)
        self.rcs = {key: self.rc(0x300) for key in REF}
        for key, offset in REF.items():
            if variant in ("absent_" + key, "no_controls", "no_controls_wrong_type") and key in (
                "play",
                "replay",
            ):
                continue
            self.wq(r + offset, self.rcs[key])
            if variant == key + "_busy":
                self.wq(self.rcs[key] + 16, NEG)
        if variant == "loader_max":
            self.wq(self.rcs["loader"] + 16, MAX)
        if variant == "loader_shared":
            self.wq(self.rcs["loader"] + 16, 2)
        key = self.alloc(len(cmd))
        self.wr(key, cmd.encode())
        try:
            self.invoke_sparse(0x3B0830, r, key, len(cmd))
        except End:
            pass
        except BaseException:
            print(
                cmd,
                mode,
                variant,
                self.events,
                self.classes,
                self.casts,
                hex(self.uc.reg_read(UC_X86_REG_RIP)),
                file=sys.stderr,
            )
            raise
        return dict(
            cmd=cmd, mode=mode, variant=variant, events=self.events, visits=self.visits, casts=self.casts
        )


def cases():
    for cmd in [REPLAY, BACK, EXIT]:
        for mode in range(5):
            yield cmd, mode, "ok"
        mode = {REPLAY: 0, BACK: 4, EXIT: 2}[cmd]
        for variant in [
            "later_match",
            "no_window",
            "wrong_name",
            "wrong_type",
            "setup_busy",
            "setup_shared",
        ]:
            yield cmd, mode, variant
        if cmd != EXIT:
            for variant in ["no_controls", "no_controls_wrong_type", "play_busy", "absent_play"]:
                yield cmd, mode, variant
            if cmd == REPLAY:
                yield cmd, mode, "replay_busy"
                yield cmd, mode, "absent_replay"
        else:
            for variant in ["backend_busy", "loader_shared", "loader_busy", "loader_max"]:
                yield cmd, mode, variant


def check(row):
    cmd, mode, v = row["cmd"], row["mode"], row["variant"]
    events = row["events"]
    by_name = {e["name"]: e for e in events}
    names = [e["name"] for e in events]
    last = events[-1]

    def expect(order):
        _require(names == order, (cmd, mode, v, names, order))
        _require(all(e["mode"] == mode for e in events if e["name"] != "show"))
        _require(
            all(
                e["base_depth"]
                == int(
                    e["name"]
                    in ("clone", "cast_node", "get_node_by_name", "release_base", "unwrap_failed")
                )
                for e in events
            )
        )
        for e in events:
            live = e["name"] in (
                "setup_deref",
                "enable_play_chat_button",
                "clear_state",
                "release_setup",
            )
            if e["name"] == "borrow_failed" and v.startswith("loader_"):
                live = True
            _require(e["setup_mut"] == int(live or v == "setup_busy"), (e, v))
            _require(e["setup_shared"] == int(v == "setup_shared"), (e, v))

    def borrow_fail(prefix, location):
        expect(prefix + ["borrow_failed"])
        _require(last["loc"] == "src/graphwar_root_node.rs:" + location)
        _require(last["pc"] == ("0x925320" if v.startswith("loader_") else "0x9252f0"))

    prefix = []
    if cmd == REPLAY:
        if v == "replay_busy":
            return borrow_fail([], "349:43")
        if not v.startswith("no_controls") and v != "absent_replay":
            prefix.append("update")
        prefix.append("before_play")
    if cmd in (REPLAY, BACK):
        if v == "play_busy":
            return borrow_fail(prefix, "352:41" if cmd == REPLAY else "363:41")
        if not v.startswith("no_controls") and v != "absent_play":
            prefix.append("enable_replay_buttons" if cmd == REPLAY else "disable_replay_buttons")
    else:
        if v == "backend_busy":
            return borrow_fail([], "406:30")
        prefix += ["stop_client", "between_stop_borrows", "stop_server"]
    prefix += ["base_mut", "clone", "cast_node", "get_node_by_name"]
    _require(
        by_name["get_node_by_name"]["ret"]
        == {REPLAY: "0x3b2317", BACK: "0x3b2c3f", EXIT: "0x3b2f0b"}[cmd]
    )
    _require(all(k not in by_name["base_mut"]["rc"] for k in ("replay", "play", "backend")))
    for key in ("between_stop_borrows", "between_start_borrows"):
        if key in by_name:
            _require("backend" not in by_name[key]["rc"])
    if v in ("wrong_type", "wrong_name", "no_controls_wrong_type", "no_window"):
        expect(prefix + ["unwrap_failed"])
        _require(last["pc"] == "0x925410")
        if v == "no_window":
            _require(last["loc"] == "src/graphwar_nodes.rs:8:62" and last["ret"] == "0x3ab153")
            _require(not row["visits"] and not row["casts"])
        else:
            _require(
                last["loc"]
                == "src/graphwar_root_node.rs:"
                + {REPLAY: "355:157", BACK: "366:157", EXIT: "409:157"}[cmd]
            )
            _require(last["ret"] == {REPLAY: "0x3b43e9", BACK: "0x3b4449", EXIT: "0x3b4468"}[cmd])
            _require(row["visits"] == [2, 4, 7, 3, 5, 6])
            _require(
                row["casts"]
                == ([] if v == "wrong_name" else [[n, "GraphwarSetupControl"] for n in (2, 7, 3)])
            )
        return
    prefix += ["release_base", "bind_mut"]
    _require(by_name["bind_mut"]["node"] == (3 if v == "later_match" else 7))
    _require(row["visits"] == ([2, 4, 7, 3] if v == "later_match" else [2, 4, 7]))
    _require(
        row["casts"]
        == [[n, "GraphwarSetupControl"] for n in ((2, 7, 3) if v == "later_match" else (2, 7))]
    )
    if v in ("setup_busy", "setup_shared"):
        expect(prefix + ["bind_failed"])
        _require(last["pc"] == "0x497ac0")
        return
    prefix.append("setup_deref")
    if v in ("loader_busy", "loader_max"):
        return borrow_fail(prefix, "410:75")
    if cmd == EXIT:
        prefix.append("clear_state")
        initial = 2 if v == "loader_shared" else 0
        _require(by_name["clear_state"]["rc"] == {"loader": initial + 1})
        _require(by_name["release_setup"]["rc"].get("loader", 0) == initial)
    else:
        prefix.append("enable_play_chat_button")
        _require(by_name["enable_play_chat_button"]["enabled"] == (cmd == BACK))
    prefix += ["release_setup", "after_setup"]
    if cmd == EXIT and mode == 2:
        prefix += ["start_lan_broadcaster", "between_start_borrows", "start_server_broker_handler"]
    expect(prefix + ["show"])
    out_mode = {REPLAY: 4, BACK: 0, EXIT: mode}[cmd]
    _require(last["mode"] == out_mode)
    _require(last["screen"] == ["MainMenu", "Campaign", "LanLobby", "MainMenu", "ReplayLobby"][out_mode])


class PlayerSetup(PlayerTree):
    def __init__(self, path, *, replay=False):
        super().__init__(path)
        self.chat = self.pick("::CommandBusHost>::on_enable_play_chat_button")
        self.clear = self.pick("::CommandBusHost>::on_setup_clear_state")
        self.controls, self.outer = {}, []
        self.bias = 0x1500 if any(name == WRITER for _, name in self.symbols) else 0
        if replay:
            self.command = self.pick("::GraphwarRootNode>::process_button_pressed")
            self.hook("::GraphwarReplayScreenControl>::update", lambda u: self.control(u, "replay", "update"))
            self.hook("::GraphwarPlayScreenControl>::enable_replay_buttons",
                      lambda u: self.control(u, "play", "enable_replay_buttons"))
            self.hook("::GraphwarRootNode>::switch_to", self.screen)
        self.hook("core::cell::panic_already_borrowed", lambda u: self.stop("borrow_failed"))
        drop = self.base_guard_drop(self.chat)
        eq(drop, self.base_guard_drop(self.clear))
        self.watch(drop, lambda u, *_: self.record("release_base"))

        def find(*parts):
            (pc,) = {a for a, n in self.symbols if all(t in n for t in parts) and n.endswith(parts[-1])}
            return pc

        for pc, name in self.symbols:
            if name.endswith(">>::check_rtti"):
                self.hook(pc, lambda _: None)
        for pc, fn in [
            (find("::GraphwarRootNode as ", "::WithBaseField>::base_mut"), self.base),
            (find("::GraphwarNodes>::get_node_by_name::<", "::GraphwarSetupControl>"), self.get),
            (self.pick("::GraphwarSetupControl>>::bind_mut"), self.bind),
            (self.pick("::BorrowState>::decrement_mut"), self.release),
        ]:
            self.watch(pc, fn)
        self.hook("::Node>::get_tree", self.scene_tree)
        self.hook("::SceneTree>::get_root", self.window)
        self.hook(find("::gd::Gd<", "::Window>>::owned_cast::<", "::Node>"), self.upcast_window)
        self.hook("::GraphwarSetupControl>::clear_state", self.call_clear)
        self.hook("::BaseButton>::set_disabled", self.chat_disabled)
        self.hook(
            find("::bind_mut_failed::<", "::GraphwarSetupControl>"), lambda u: self.stop("bind_failed")
        )
        self.hook("core::cell::panic_already_mutably_borrowed", lambda u: self.stop("borrow_failed"))
        self.hook("core::option::unwrap_failed", self.missing)
        table = self.pick("::BindingStorage>::storage::BINDING")
        for off, hook in [(0x428, self.binding), (0x460, lambda u: u.reg_read(RDI) + 1000)]:
            fn = self.alloc(8)
            self.wq(table + off, fn)
            self.hook(fn, hook)

    def upcast_window(self, u):
        eq((u.reg_read(RSI), u.reg_read(RDX)), (1, 1001))
        self.wr(u.reg_read(RDI), words(0, 1, 1001))
        return u.reg_read(RDI)

    def base(self, u, *_):
        eq(u.reg_read(RSI), self.root)
        self.record("base_mut")

    def get(self, u, *_):
        eq((u.reg_read(RSI), u.reg_read(RDX)), (6, 1006))
        self.record("get_node_by_name")

    def bind(self, u, *_):
        self.record("bind_mut", self.rq(u.reg_read(RSI)))

    def release(self, u, *_):
        eq(u.reg_read(RSI), self.setup + 0x210)
        self.record("release_setup")

    def cast(self, u):
        obj = self.rq(u.reg_read(RDI))
        (ty,) = [n for n, i in self.classes.items() if u.reg_read(RSI) == i]
        if obj == 6 and ty in ("Node", "GraphwarRootNode"):
            return 1
        if obj == 1 and ty in ("Node", "Window"):
            return 1
        return super().cast(u)

    def scene_tree(self, u):
        eq(self.rq(u.reg_read(RDI)), 6)
        u.reg_write(RDX, 1009)
        return 9

    def window(self, u):
        eq(self.rq(u.reg_read(RSI)), 9)
        self.wr(u.reg_read(RDI), words(int(not self.no_root), 1, 1001))
        return u.reg_read(RDI)

    def binding(self, u):
        obj = u.reg_read(RDI)
        _require(obj in (6, 7, 3), obj)
        return self.root_ptr if obj == 6 else self.setup_ptr

    def call_clear(self, u):
        eq((u.reg_read(RDI), u.reg_read(RSI)), (self.setup, self.loader + 24))
        self.record("clear_state")

    def chat_disabled(self, u):
        eq(self.rq(u.reg_read(RDI)), 77)
        self.record("enable_play_chat_button", not bool(u.reg_read(RSI)))

    def control(self, u, owner, name):
        eq(u.reg_read(RDI), self.controls[owner] + 24)
        eq(self.rq(self.controls[owner] + 16), NEG)
        self.record(name)

    def screen(self, u):
        eq(u.reg_read(RDI), self.root)
        self.record("show", self.rd(u.reg_read(RSI), u.reg_read(RDX)).decode())

    def record(self, name, arg=None):
        if self.controls:
            flags = {key: self.rq(addr + 16) for key, addr in self.controls.items()}
            active = {key: -1 if flag == NEG else flag for key, flag in flags.items() if flag}
            self.outer.append((name, self.rd(self.root + self.bias + 0x204, 1)[0], active, arg))
        depth = self.rq(self.root_cell)
        eq(depth, self.rq(self.root_cell + 32))
        loader = self.rq(self.loader + 16)
        self.seen.append(
            (
                name,
                depth,
                self.rq(self.setup + 0x218),
                self.rq(self.setup + 0x210),
                -1 if loader == NEG else loader,
                arg,
            )
        )

    def stop(self, name):
        self.record(name)
        raise End

    def missing(self, u):
        ptr = u.reg_read(RDI)
        file = self.rd(self.rq(ptr), self.rq(ptr + 8))
        eq(file, b"src/graphwar_nodes.rs" if self.no_root else b"src/graphwar_root_node.rs")
        self.stop("unwrap_failed")

    def run_case(self, row):
        cmd, v = row["cmd"], row["variant"]
        self.no_root = v == "no_window"
        self.names = dict(NAMES)
        self.compatible = {3, 7}
        if v in ("no_controls_wrong_type", "wrong_type"):
            self.compatible = set()
        if v == "wrong_name":
            self.names = {k: s + "!" for k, s in self.names.items()}
        if v == "later_match":
            self.compatible = {3}
        self.visits, self.casts, self.entries, self.seen = [], [], [], []

        def make(*data, n=48):
            p = self.alloc(n)
            self.wr(p, words(*data).ljust(n, b"\0"))
            return p

        self.root = r = make(n=0x210 + self.bias)
        base = r + self.bias
        self.wq(r + 0xB0, NEG)
        if self.bias:
            self.wq(r + 0xC8, NEG)
        self.root_cell = make(0, r, 0, 1, 0, 0)
        self.root_ptr = make(self.root_cell)
        self.wr(base + 0x120, words(make(0, 0, 1), 6, 1006))
        self.setup = make(n=0x260)
        self.setup_ptr = make(self.setup)
        self.wq(self.setup + 0x208, self.setup)
        self.wq(self.setup + 0x210, int(v == "setup_shared"))
        self.wq(self.setup + 0x218, int(v == "setup_busy"))
        self.wr(self.setup + 0xD8, words(1, 77, 1077, 0))
        self.controls.clear()
        self.outer.clear()
        if cmd == REPLAY:
            self.wr(base + 0x204, bytes([row["mode"]]))
            for key, offset in (("replay", 0x1E8), ("play", 0x1C8)):
                self.controls[key] = make(1, 1, NEG if v == key + "_busy" else 0)
                if not v.startswith("no_controls") and v != "absent_" + key:
                    self.wq(base + offset, self.controls[key])
            token = self.alloc(len(REPLAY))
            self.wr(token, REPLAY.encode())
        self.loader = make(1, 1, {"loader_busy": NEG, "loader_max": MAX, "loader_shared": 2}.get(v, 0))
        self.wq(base + 0x1A0, self.loader)
        try:
            if cmd == REPLAY:
                self.invoke(self.command, r, token, len(REPLAY))
            else:
                self.invoke(self.clear if cmd == EXIT else self.chat, r, int(cmd == BACK))
        except End:
            pass
        except Exception:
            print(cmd, v, hex(self.uc.reg_read(UC_X86_REG_RIP)), self.seen, self.classes, self.casts)
            raise
        reference = [
            (
                e["name"],
                e["base_depth"],
                e["setup_mut"],
                e["setup_shared"],
                e["rc"].get("loader", 0),
                e.get("node", e.get("enabled")),
            )
            for e in row["events"]
            if e["name"]
            in (
                "base_mut",
                "get_node_by_name",
                "release_base",
                "bind_mut",
                "release_setup",
                "clear_state",
                "enable_play_chat_button",
                "bind_failed",
                "borrow_failed",
                "unwrap_failed",
            )
        ]
        if cmd == REPLAY:
            outer = {"update", "enable_replay_buttons", "show"}
            observed = outer | {event[0] for event in reference}
            expected = [
                (e["name"], e["mode"], e["rc"], e.get("screen", e.get("node", e.get("enabled"))))
                for e in row["events"]
                if e["name"] in observed
            ]
            eq(self.outer, expected)
            eq(self.rd(base + 0x204, 1)[0], row["events"][-1]["mode"])
            self.seen = [event for event in self.seen if event[0] not in outer]
        eq(self.seen, reference)
        eq((self.visits, self.casts), (row["visits"], row["casts"]))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--player", type=Path)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        sys.exit("Run with assertions enabled for graphwar_nodes_oracle")
    o = SetupOracle()
    player = PlayerSetup(args.player, replay=True) if args.player else None
    counts = Counter()
    compared = replay_commands = 0
    for key in cases():
        row = o.run_case(*key)
        check(row)
        counts[row["events"][-1]["name"]] += 1
        if args.trace:
            print(json.dumps(row, separators=(",", ":")))
        if player and (key[0] == REPLAY or any(e["name"] == "base_mut" for e in row["events"])):
            player.run_case(row)
            compared += 1
            replay_commands += int(key[0] == REPLAY)
    eq(counts, Counter(show=24, unwrap_failed=11, bind_failed=6, borrow_failed=6))
    eq(compared, 45 if player else 0)
    eq(replay_commands, 17 if player else 0)
    if player:
        print("Paired replay lobby commands", replay_commands)
    print(SHA256, sum(counts.values()), counts, "compared", compared)


if __name__ == "__main__":
    main()
