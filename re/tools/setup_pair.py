#!/usr/bin/env python3
"""Exercise the Linux setup controller with real godot-cell guards.

Godot, node lookups, root binding and terminal registration are stubbed.
Stop four long paths at their first root bind, or at the missing-root panic
before unwinding. Run visibility, forced title refresh and ready through return.
"""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from gdext_symbols import backend_subscriptions
from gdext_layout import linux_player_layout
from linux_oracle import LinuxOracle, _require as check, emu
from player_machine import Machine, DI, SI, DX, CX, R8, R9, IP

METHODS = {
    "on_visibility_change": 0x4C4BA0,
    "force_title_update": 0x4C4850,
    "on_text_change": 0x4C27F0,
    "on_chat_submitted": 0x4C44B0,
    "connect_entry_buttons": 0x4C4C20,
    "process": 0x4D3180,
    "ready": 0x4CF670,
}

LOCATION_LINES = {
    "force_title_update": (474, 133),
    "on_text_change": (462, 133),
    "on_chat_submitted": (494, 133),
    "connect_entry_buttons": (257, 133),
    "process": (813, 137),
    "ready": (652, 127),
}

TITLE = "force_title_update"
VISIBLE = "on_visibility_change"
TARGET = "GraphwarRootNode"
BUTTONS = (
    "AxisModeButton",
    "FunctionModeButton",
    "TurnModeButton",
    "TurnTimeButton",
    "LockButton",
    "ChatButtonSetup",
    "ChatButtonPlay",
)
ROOM = "RoomNameLineEdit"
CHAT = "ChatLineEdit"
HANDLERS = ("on_text_change", VISIBLE, "on_chat_submitted")
SIGNALS = ("text_changed", "visibility_changed", "text_submitted")
MUT = 2**64 - 1
OBJ = (0xC001, 0xC002)
PARENT = (0xA001, 0xA002)
BASE = (0xD001, 0xD002, 0xD003)
EDITS = {ROOM: (0x1001, 0x1002), CHAT: (0x2001, 0x2002)}
CONTROL = "godot_core::gen::classes::control::re_export::Control"
SETUP = "gw2_rebuild::graphwar_setup_control::GraphwarSetupControl"
NODE = "godot_core::gen::classes::node::re_export::Node"
WRITER = "<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>::new"
TOKEN = (0x56415201, 0x56415202, 0x56415203)


class Boundary(Exception):
    """End of the observed prefix, entered through an actual callee."""


def q(*a):
    return struct.pack("<" + "Q" * len(a), *a)


def eq(a, b):
    check(a == b, ("got", a, "expected", b))


class Probe:
    def __init__(self, path=None):
        self.original = path is None
        self.m = m = LinuxOracle() if path is None else Machine(path)
        # Both release layouts keep Setup at the start of a Godot cell,
        # with a CellState at +0x200.
        self.scene = m.alloc(0x240)
        self.storage = m.alloc(0x10)
        m.wr(self.storage, q(self.scene))
        self.state = self.scene + 0x200
        self.guard = m.alloc(0x60)
        self.root = m.alloc(0x1720)
        self.backend = m.alloc(0x300)
        self.loader = m.alloc(0x300)
        bias = self.root_bias()
        m.wr(self.root + bias + 0x168, q(self.backend))
        m.wr(self.root + bias + 0x1A0, q(self.loader))
        drop = m.alloc(16)
        self.hook(drop, self.drop_callable)
        if self.original:
            self.entries = METHODS
            table = m.rq(0x9BA6B0)
            m.wr(table + 0x14F0, b"\1")
            self.register_original()
        else:
            self.entries = {}
            for k in METHODS:
                (pc,) = {p for p, s in m.symbols if s.startswith("<" + SETUP) and s.endswith(">::" + k)}
                self.entries[k] = pc
            layout = linux_player_layout(m, path)
            table = layout.binding
            m.wr(table + layout.live, b"\1")
            self.register_player()
        m.wr(table + 0xB10, q(drop))

    def hook(self, site, fn, trace=False):
        m = self.m
        if self.original:
            if trace:
                m.trace(site, lambda u, pc: fn(u))
            else:
                m.hook(site, fn)
        elif trace:
            m.uc.hook_add(UC_HOOK_CODE, lambda u, *_: fn(u), begin=site, end=site)
        else:
            if site not in m.hooks:
                m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=site, end=site)
            m.hooks[site] = fn

    def register_original(self):
        h, rq = self.hook, self.m.rq
        eq(rq(0x9BA720), 0x8AA2C0)
        # These are observers, not stubs. The setup cell transition, including
        # checking the previous pointer and nesting depth, runs in guest code.
        h(0x4B1640, self.base_mut, True)
        h(0x462330, self.guard_new, True)
        h(0x47FB90, self.guard_drop, True)
        h(rq(0x9BA680), self.init)
        h(rq(0x9BA6A8), lambda _: 0)
        h(0x4066C0, self.rtti)
        h(0x406840, self.rtti_edit)
        h(0x407100, self.rtti)
        h(0x4071D0, self.rtti_button)
        h(0x4098F0, self.button)
        h(rq(0x9BA7E8), self.release_button, True)
        h(0x4068F0, lambda _: 0)
        h(0x44C270, self.cast)
        h(0x44AC60, self.weak)
        h(0x447E20, self.owned)
        h(0x3AB590, self.lookup)
        h(0x4095A0, self.bind)
        h(0x39FE10, self.defer)
        h(0x8AA2C0, self.drop_variant)
        h(0x4362F0, self.make)
        h(0x3A0FB0, self.connect)
        h(rq(0x9BC158), self.parent)
        h(rq(0x9BB030), self.subscribe)
        h(rq(0x9BA870), self.unwrap)
        for pc in (0x3AB490, 0x3AB190, 0x3AB790, 0x3AAEA0):
            h(pc, self.lookup)
        for slot, func in [(0x9BBE88, self.enter), (0x9BBF10, self.leave), (0x9BB7C0, self.unbind)]:
            h(rq(slot), func, True)

    def register_player(self):
        m = self.m

        def install(key, fn, trace=False, required=True):
            sites = {p for p, n in m.symbols if n.endswith(key)}
            if required:
                check(sites, key)
            for pc in sites:
                self.hook(pc, fn, trace)

        install("::InitTracker>::assert_constructed", self.init)
        install("::BindingStorage>::ensure_main_thread", lambda _: 0)
        install("::RawGd<" + CONTROL + ">>::check_rtti", self.rtti)
        install("::RawGd<" + SETUP + ">>::check_rtti", self.rtti, required=False)
        install("::LineEdit>>::check_rtti", self.rtti_edit)
        install("::GraphwarButton>>::check_rtti", self.rtti_button)
        install("::GraphwarButton>>::bind_mut", self.button)
        install("::BorrowState>::decrement_mut", self.release_button, True)
        install("::RawGd<" + NODE + ">>::check_rtti", lambda _: 0)
        install("::Gd<" + CONTROL + ">>::cast::<" + SETUP + ">", self.cast)
        install("::Gd<" + CONTROL + ">>::from_obj_sys_weak", self.weak)
        for t in [CONTROL, SETUP]:
            install(
                "::Gd<" + t + ">>::owned_cast::<" + NODE + ">",
                self.owned if t == CONTROL else self.owned_setup,
                required=False,
            )
            install("::Callable>::from_object_method::<" + t + ", &str>", self.make, required=False)
        install("::GraphwarRootNode>>::bind", self.bind)
        install("::Object>::call_deferred::<&str>", self.defer)
        install("::variant::Variant as core::ops::drop::Drop>::drop", self.drop_variant)
        install("::Callable>::call_deferred", self.defer_callable, required=False)
        install("::Object>::connect::<&str>", self.connect)
        install("::Node>::get_parent", self.parent)
        install("core::option::unwrap_failed", self.unwrap)
        install("::BorrowState>::set_inaccessible", self.enter, True)
        install("::BorrowState>::unset_inaccessible", self.leave, True)
        install("::BorrowState>::decrement_shared", self.unbind, True)
        for pc, s in m.symbols:
            if "::GraphwarNodes>::get_node_by_name::<" in s and s.endswith(
                (
                    "::GraphwarRootNode>",
                    "::LineEdit>",
                    "::GraphwarButton>",
                    "::Control>",
                    "::RichTextLabel>",
                )
            ):
                self.hook(pc, self.lookup)
        sites, self.boxed = backend_subscriptions(m.symbols, SETUP + " as ", 2)
        for pc in sites:
            self.hook(pc, self.subscribe)

    def text(self, u, p=SI, n=DX):
        return self.m.rd(u.reg_read(p), u.reg_read(n)).decode()

    def event(self, key, *items):
        active = self.m.rq(self.state + 32)
        check(active in (0, 1), ("inaccessible", active))
        eq(self.m.rd(self.state, 48), q(active, self.scene, 0, 1, active, 0))
        self.events.append((key, active, *items))

    def base_mut(self, u):
        eq(u.reg_read(SI), self.scene)
        self.actions.append("base_mut")

    def guard_new(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), (self.state, self.scene))
        self.actions.append("new")

    def guard_drop(self, u):
        eq(self.m.rd(u.reg_read(DI), 24), q(self.state, self.scene, 1))
        self.actions.append("drop")

    def enter(self, u):
        eq(u.reg_read(SI), self.state + 16)
        eq(self.m.rd(self.state, 48), self.initial)
        self.event("enter")

    def leave(self, u):
        eq(u.reg_read(SI), self.state + 16)
        eq(self.m.rd(self.state, 48), q(1, self.scene, 0, 1, 1, 0))
        self.event("leave")

    def init(self, u):
        eq(u.reg_read(DI), self.scene + 0x158)
        self.event("init")

    def rtti(self, u):
        eq(self.m.rd(u.reg_read(DI), 16), q(*OBJ))
        self.event("rtti", self.text(u))

    def rtti_button(self, u):
        addr = self.m.rq(u.reg_read(DI))
        eq(self.text(u), "clone")
        self.event("clone-button", self.buttons[addr], self.m.rq(self.loader))

    def button(self, u):
        addr = self.m.rq(u.reg_read(SI))
        self.event("button", self.buttons[addr], self.m.rq(self.loader))
        self.pressed = addr
        self.m.wr(self.guard + 16, q(0, 1, 0, 0))
        self.m.wr(u.reg_read(DI), q(self.guard, addr, 1))

    def release_button(self, u):
        eq(u.reg_read(SI), self.guard + 16)
        eq(self.m.rq(self.guard + 24), 1)
        self.event("button-release", self.buttons[self.pressed], self.m.rq(self.loader))

    def rtti_edit(self, u):
        check(self.m.rd(u.reg_read(DI), 16) in [q(*a) for a in EDITS.values()])
        eq(self.text(u), "upcast_ref")
        self.event("edit")

    def weak(self, u):
        eq(u.reg_read(DI), OBJ[0])
        self.event("weak")
        u.reg_write(DX, OBJ[1])
        return OBJ[0]

    def cast(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), OBJ)
        self.event("cast")
        self.m.wr(u.reg_read(DI), q(*OBJ, self.storage))

    def owned(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), OBJ)
        self.event("node")
        self.m.wr(u.reg_read(DI), q(0, *OBJ))

    def owned_setup(self, u):
        eq(self.m.rd(u.reg_read(SI), 24), q(*OBJ, self.storage))
        self.event("node-setup")
        self.m.wr(u.reg_read(DI), q(0, *OBJ))

    def lookup(self, u):
        name = self.text(u, CX, R8)
        eq((u.reg_read(SI), u.reg_read(DX)), PARENT if name in ("ChatBox", "ChatPopUp", CHAT) else OBJ)
        self.event("find", name)
        if name == TARGET:
            data = bytes(32) if self.missing else q(1, *BASE)
        elif name in BUTTONS and name in self.present:
            addr = self.m.alloc(0xA0)
            self.m.wr(addr + 0x38, q(4, self.m.alloc(64), 0))
            self.buttons[addr] = name
            data = q(1, addr, addr + 16, addr + 32)
        elif name in self.present:
            data = q(1, *EDITS[name])
        else:
            data = bytes(32 if name.endswith("Button") or name.startswith("ChatButton") else 24)
        self.m.wr(u.reg_read(DI), data)

    def root_bias(self):
        # The original and video-codecs players store the writer inline.
        return 0x1500 if self.original or any(s == WRITER for _, s in self.m.symbols) else 0

    def bind(self, u):
        m = self.m
        eq(m.rd(u.reg_read(DI), 24), q(*BASE))
        self.event("bind")
        if self.method not in ("ready", TITLE):
            raise Boundary("bind")
        # Row probes reuse the same scene, including previously installed callbacks.
        # Ready/process get the loader second. Per-row button wiring clones the backend again.
        slot = self.loader if self.events.count(("unbind", 0)) == 1 else self.backend
        self.root_clones = {rc: m.rq(rc) + (rc == slot) for rc in (self.backend, self.loader)}
        eq(m.rq(self.guard + 16), 0)
        m.wr(self.guard + 16, q(1, 0, 0, 0))
        u.reg_write(DX, self.root)
        return self.guard

    def unbind(self, u):
        eq(u.reg_read(SI), self.guard + 16)
        eq(self.m.rq(self.guard + 16), 1)
        # Check the Rc clones before a wrong root layout can trigger a destructor.
        for rc, count in self.root_clones.items():
            eq(self.m.rq(rc), count)
        self.event("unbind")

    def unwrap(self, u):
        m = self.m
        p = u.reg_read(DI)
        eq(m.rd(m.rq(p), m.rq(p + 8)), b"src/graphwar_setup_control.rs")
        pin = struct.unpack("<II", m.rd(p + 16, 8))
        if self.original:
            eq(pin, LOCATION_LINES[self.method])
        self.event("unwrap")
        raise Boundary("unwrap")

    def defer(self, u):
        eq(self.m.rd(u.reg_read(SI), 16), q(*OBJ))
        eq((u.reg_read(R8), u.reg_read(R9)), (8, 0))
        eq(self.text(u, DX, CX), TITLE)
        self.event("Object.defer")
        self.result = u.reg_read(DI)
        self.m.wr(self.result, q(*TOKEN))

    def drop_variant(self, u):
        eq(u.reg_read(DI), self.result)
        eq(self.m.rd(self.result, 24), q(*TOKEN))
        self.event("variant_drop")

    def make(self, u):
        eq(self.m.rd(u.reg_read(SI), 16), q(*OBJ))
        name = self.text(u, DX, CX)
        check(name in (*HANDLERS, TITLE))
        self.event("make", name)
        token = q(0x987654 + (*HANDLERS, TITLE).index(name), 0x876543)
        check(token not in self.calls, ("duplicate callable", name))
        self.m.wr(u.reg_read(DI), token)
        self.calls[token] = name

    def defer_callable(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), (8, 0))
        eq(self.calls[self.m.rd(u.reg_read(DI), 16)], TITLE)
        self.event("Callable.defer")

    def drop_callable(self, u):
        name = self.calls.pop(self.m.rd(u.reg_read(DI), 16))
        self.event("drop", name, self.m.rq(self.loader))

    def connect(self, u):
        signal = self.text(u)
        i = SIGNALS.index(signal)
        eq(self.m.rd(u.reg_read(DI), 16), q(*(EDITS[ROOM], OBJ, EDITS[CHAT])[i]))
        eq(self.calls[self.m.rd(u.reg_read(CX), 16)], HANDLERS[i])
        self.event("connect", signal)
        return self.error

    def parent(self, u):
        eq(self.m.rd(u.reg_read(SI), 16), q(*OBJ))
        self.event("parent")
        self.m.wr(u.reg_read(DI), q(1, *PARENT))

    def subscribe(self, u):
        eq(u.reg_read(DI), self.backend + 24)
        eq(self.m.rq(self.backend + 16), MUT)
        name = self.text(u)
        capture = u.reg_read(CX)
        if self.original or self.boxed:
            vt = u.reg_read(R8)
            size = 96 if name == "chat_message_event" else 24
            eq((self.m.rq(vt + 8), self.m.rq(vt + 16)), (size, 8))
        if name == "chat_message_event":
            for i, n in enumerate(BUTTONS[-2:]):
                x = capture + 32 * i
                if n in self.present:
                    eq(self.buttons[self.m.rq(x + 8)], n)
                    eq(self.m.rd(x, 32), self.m.rd(self.scene + 0xB8 + 32 * i, 32))
                else:
                    eq(self.m.rq(x), 0)
            eq(self.m.rq(capture + 64), self.loader)
            capture += 72
        else:
            eq(name, "game_state_info_event")
        eq(self.m.rd(capture, 24), q(*OBJ, self.storage))
        self.event("subscribe", name, self.m.rq(self.loader))

    def run(self, method, missing=False, present=(), error=0):
        m = self.m
        self.events, self.calls, self.buttons, self.actions = [], {}, {}, []
        self.method, self.missing, self.present, self.error = method, missing, present, error
        # Depth, self pointer, shared/mutable/inaccessible/poison fields.
        # Begin with the exclusive borrow made by a Godot virtual/ptrcall.
        self.initial = q(0, self.scene, 0, 1, 0, 0)
        m.wr(self.scene, bytes(0x200) + self.initial)
        m.wr(self.scene + 0x158, q(0, *OBJ))
        for x in (self.backend, self.loader):
            m.wr(x, q(1, 1, 0))
        self.result = None
        entry = self.entries[method]
        # Only self is used before the four first-bind cutoffs. GString,
        # player IDs, row handles and delta do not enter the comparison.
        args = (self.scene, 0x7123, 0x8123, 0x9123)
        expected = "unwrap" if missing else "bind" if method not in (VISIBLE, TITLE, "ready") else None
        try:
            if self.original:
                m.invoke_sparse(entry, *args, stack=emu.STACK + emu.STACK_SZ - 0x1008)
            else:
                m.invoke(entry, *args)
        except Boundary as e:
            eq(e.args, (expected,))
        except Exception:
            print("failed", method, hex(m.uc.reg_read(IP)), self.events)
            raise
        else:
            eq(expected, None)
            eq(self.calls, {})
            eq(m.rd(self.state, 48), self.initial)
            eq(m.rq(self.guard + 16), 0)
            eq(m.rd(self.backend, 24), q(1 + len(set(present) & set(BUTTONS[:5])), 1, 0))
            expected_loader = 1 + len(set(present) & set(BUTTONS[-2:])) + int(method == "ready")
            eq(m.rd(self.loader, 24), q(expected_loader, 1, 0))
            for a, n in self.buttons.items():
                eq(m.rq(a + 0x48), 1)
                capture = m.rq(m.rq(a + 0x40))
                if n in BUTTONS[:5]:
                    eq(m.rq(capture), self.backend)
                else:
                    eq(m.rd(capture, 56), q(self.loader, *OBJ, self.storage, a, a + 16, a + 32))
        if self.original:
            actions = []
            for name, *_ in self.events:
                if name == "enter":
                    actions.extend(["base_mut", "new"])
                if name == "leave":
                    actions.append("drop")
            eq(self.actions, actions)
        return self.events


INIT = ("init", 0)
CLONE = ("rtti", 0, "clone")
TO_GD = [INIT, CLONE, ("cast", 0)]
BASE_MUT = [INIT, *TO_GD, ("enter", 0), ("weak", 1)]
UPCAST = ("rtti", 1, "upcast_ref")
LEAVE = ("leave", 1)
KEY_CLONE = ("rtti", 1, "clone")


def prefix(method, old, missing):
    if method == VISIBLE:
        if old:
            return [*TO_GD, ("make", 0, TITLE), ("Callable.defer", 0), ("drop", 0, TITLE, 1)]
        return [*BASE_MUT, UPCAST, ("Object.defer", 1), ("variant_drop", 1), LEAVE]
    if method == "ready":
        events = (
            [*TO_GD, CLONE, ("node-setup", 0)]
            if old
            else [*BASE_MUT, KEY_CLONE, LEAVE, CLONE, ("node", 0)]
        )
    else:
        events = [*TO_GD, ("node-setup", 0)] if old else [*BASE_MUT, KEY_CLONE, ("node", 1)]
    active = int(not old and method != "ready")
    events.append(("find", active, TARGET))
    if missing:
        return [*events, ("unwrap", active)]
    if active:
        events.append(LEAVE)
    events.append(("bind", 0))
    if method in ("ready", TITLE):
        events.append(("unbind", 0))
    if method == "ready":
        events.extend([("bind", 0), ("unbind", 0)])
    return events


def expected_ready(old, present):
    """Validate all observed actions, including the old ordering as a negative control."""

    def get(name):
        return [CLONE, ("node-setup" if old else "node", 0), ("find", 0, name)]

    def edit(i, n):
        events = [] if old else [INIT, ("weak", 0), ("make", 0, HANDLERS[i])]
        if (ROOM if i == 0 else CHAT) in present:
            events.append(("edit", 0))
            if old:
                events.append(("make", 0, HANDLERS[i]))
            events.append(("connect", 0, SIGNALS[i]))
            if old:
                events.append(("drop", 0, HANDLERS[i], n))
        return events

    events = prefix("ready", old, False)
    events.extend(get(ROOM) + edit(0, 2))
    if old:
        events.extend(
            [
                *BASE_MUT,
                UPCAST,
                ("make", 1, VISIBLE),
                ("connect", 1, SIGNALS[1]),
                ("drop", 1, VISIBLE, 2),
                LEAVE,
            ]
        )
    else:
        events.extend(
            [
                INIT,
                ("weak", 0),
                ("make", 0, VISIBLE),
                *BASE_MUT,
                UPCAST,
                ("connect", 1, SIGNALS[1]),
                LEAVE,
            ]
        )
    # Root and ready own the first two strong loader references.
    n = 2
    for name in BUTTONS:
        events.extend(get(name))
        if name in BUTTONS[:5] and name in present:
            events.extend([("button", 0, name, n), ("button-release", 0, name, n)])
    if not old:
        events.extend(TO_GD)
    for name in BUTTONS[-2:]:
        if not old or name in present:
            events.append(CLONE)
        if name in present:
            events.append(("clone-button", 0, name, n))
            n += 1
            events.extend([("button", 0, name, n), ("button-release", 0, name, n)])
    for name in ("ChatPopUp", "ChatBox", CHAT):
        events.extend([INIT, ("weak", 0), ("rtti", 0, "upcast_ref"), ("parent", 0), ("find", 0, name)])
    events.extend(edit(2, n))
    events.extend([CLONE] if old else TO_GD)
    events.append(("subscribe", 0, "game_state_info_event", n))
    if not old:
        events.extend(TO_GD)
    events.extend(("clone-button", 0, name, n) for name in BUTTONS[-2:] if name in present)
    n += int(not old)
    events.append(("subscribe", 0, "chat_message_event", n))
    if not old:
        events.extend(("drop", 0, name, n) for name in reversed(HANDLERS))
    return events


def matrix():
    """Exercise two edits and two chat buttons independently, plus five mode/lock buttons as a set."""
    for method in METHODS:
        if method != "ready":
            yield method, False, (), 0
        if method != VISIBLE:
            yield method, True, (), 0
    for mask in range(32):
        widgets = (ROOM, CHAT, *BUTTONS[-2:])
        present = tuple(n for i, n in enumerate(widgets) if mask & (1 << i))
        if mask & 16:
            present += BUTTONS[:5]
        for error in (0, 1):
            yield "ready", False, present, error


def match(case, events, want):
    if events == want:
        return
    first = next(
        (i for i, (a, b) in enumerate(zip(events, want)) if a != b), min(len(events), len(want))
    )
    raise AssertionError(
        (case, first, "got", events[first : first + 4], "wanted", want[first : first + 4])
    )


def collect(probe, old, trace):
    result = {}
    for case in matrix():
        method, missing, present, error = case
        actual = probe.run(*case)
        expected = (
            expected_ready(old, present)
            if method == "ready" and not missing
            else prefix(method, old, missing)
        )
        match(case, actual, expected)
        result[case] = actual
        if trace:
            print(*case, *(":".join(map(str, e)) for e in actual), sep="\t")
    eq(len(result), 76)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, help="require this optimized player to match the original")
    p.add_argument("--previous", type=Path, help="verify the legacy 994e50ea negative control")
    p.add_argument("--trace", action="store_true")
    args = p.parse_args()
    reference = collect(Probe(), False, args.trace)
    print("Original: 1 visibility, 5 root paths, 6 missing roots, 64 ready cases")
    if args.previous:
        legacy = collect(Probe(args.previous), True, args.trace)
        eq(sum(reference[c] != legacy[c] for c in reference), 76)
        print("Legacy: all 76 traces differ from the original")
    if args.player:
        current = collect(Probe(args.player), False, args.trace)
        eq(current, reference)
        print("Player: 76 guard and dispatch traces matched")


if __name__ == "__main__":
    main()
