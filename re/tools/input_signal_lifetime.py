"""Run the Linux input callbacks and compare optional optimized player builds.

Use real 22-module clients, JSON dispatch and synthetic events. Mock the engine
at the node, string and UI boundary. Log deferred calls without running them.
The original also runs the two virtual and four ptrcall trampolines. Player
comparisons enter ready, process, force_update_cb and update_sizes by symbol.
"""

from __future__ import annotations

import argparse
import gc
import struct
import json
from pathlib import Path
from unicorn import UC_HOOK_CODE
from player_client_machine import PlayerRoom
from setup_pair import WRITER

from input_delivery_oracle import Delivery, registrations
from gdext_layout import linux_player_layout
from linux_oracle import _require as check
from game_client_oracle import DI, SI, DX, SP, HIGH
from plane_oracle import CX, R8, X0, f32
from unicorn.x86_const import UC_X86_REG_RIP as IP


class NoRoot(Exception):
    pass


def Q(*vals):
    return struct.pack(f"<{len(vals)}Q", *vals)


class Input(Delivery):
    def __init__(self, tables, local=True):
        super().__init__(tables, 17)
        self.prepare("SequentialTurns", [(7, 18 if local else 27)], [(7, 107)])
        self.remote_event("SoldierInfo", soldier_id=107, player_id=7)
        self.remote_event("GameStateInfo", game_state="WaitingForFunctions")
        self.refs = {"backend": self.backend - 24}
        for _, add, _, rc in self.registry[-22:]:
            _, _, get = self.types[add]
            key = {
                0x46AD30: "pos",
                0x46B8B0: "team",
                0x46ABC0: "mode",
                0x46B740: "turn",
                0x46A770: "soldier",
                0x46BB90: "fn",
                0x46C430: "local",
                0x46B460: "bots",
                0x46BE70: "state",
            }.get(get)
            if key:
                self.refs[key] = rc
        # The first 128 bytes hold GraphwarFunctionInput. Install the
        # pointer used by the mutable borrow at 0x4b1114.
        self.editor = self.alloc(0xB0)
        self.wr(self.editor, bytes(0xB0))
        self.wq(self.editor + 0x88, self.editor)
        self.instance = self.alloc(8)
        self.wq(self.instance, self.editor)
        self.arg = self.alloc(8)
        self.wr(self.arg, struct.pack("<d", 1 / 60.0))
        self.args = self.alloc(8)
        self.wq(self.args, self.arg)
        self.calls = []
        self.wr(self.editor + 0x40, Q(1, 2, 3))
        self.wr(self.editor + 0x78, b"\2")
        for key, off in [("edit", 0x58), ("submit", 0x68)]:
            p = self.alloc(8)
            self.wq(p, self.backend - 24)
            self.wq(self.backend - 24, self.rq(self.backend - 24) + 1)
            self.wr(self.editor + off, Q(p, tables[key]))
        self.ops = []
        self.text = "stay"
        self.grab = 0
        self.forms = []
        self.width = 120.0
        self.viewport = 996.0
        self.held = []
        self.hook(0x8F3A20, lambda u: u.reg_write(DX, 0) or 0)
        self.font_handle = self.alloc(16)
        self.wq(self.font_handle, 0x1234)
        for pc in [0x89B170, 0x405A60, 0x405EB0, 0x406840, 0x4061A0, 0x407630, 0x8AA2C0, 0x8CF3E0]:
            self.hook(pc, lambda _: 0)
        # Restore real guard transitions after the inherited scene setup.
        self.hook_funcs.pop(0x47FB90)
        self.hook_funcs.pop(0x8CA920)
        self.hook(0x44B1C0, lambda u: u.reg_write(DX, 3) or 2)
        self.hook(0x8B0890, lambda u: u.reg_write(DX, 13) or 12)
        self.hook(0x8AA9B0, lambda u: self.wr(u.reg_read(DI), Q(1, 21, 22)))
        self.hook(0x44BB70, lambda u: self.wr(u.reg_read(DI), Q(1, 2, self.instance)))
        self.hook(0x89D710, lambda u: 0xBED)
        self.hook(
            0x3A0FB0,
            lambda u: self.log(
                "connect", self.rq(u.reg_read(DI)), self.string(u, SI, DX), self.calls.pop()
            )
            or 0,
        )
        self.hook(0x448B10, lambda u: self.wr(u.reg_read(DI), Q(0, 1, 2)))
        self.hook(0x3AB290, self.find)
        self.hook(0x3AB390, self.find)
        self.hook(0x3AB590, self.find)
        self.hook(0x4095A0, self.bind)
        self.hook_funcs.pop(0x8CAC40)
        self.trace(0x8CAC40, lambda u, _: self.unbind(u))
        self.hook(0x925410, self.unwrap)
        self.hook(0x8B8D30, self.get)
        self.hook(0x89D700, self.format_text)
        self.hook(0x3ED260, self.write)
        self.hook(0x8AB760, lambda _: self.log("redraw"))
        self.hook(0x8B8290, lambda u: self.log("editable", bool(u.reg_read(SI) & 255)))
        self.hook(0x8913E0, lambda u: self.log("grab", bool(u.reg_read(SI) & 255)))
        self.hook(self.rq(0x9BC318), lambda u: self.log("column", u.reg_read(SI) & 0xFFFFFFFF))
        self.hook(0x39FE10, lambda u: self.log("defer", self.string(u, DX, CX)))
        self.hook(0x8925F0, lambda u: u.reg_write(X0, f32(self.width)))
        self.hook(
            0x8ACD90, lambda u: self.wr(u.reg_read(DI), struct.pack("<4f", 0, 0, self.viewport, 699.0))
        )
        self.hook(0x8B3390, self.font_arg)
        self.hook(0x43DA20, self.method)
        self.hook(0x8913C0, lambda _: 3)
        self.hook(0x40AF80, self.font)
        self.hook(0x3EC410, self.label_slice)
        self.hook(0x3EC130, self.label)
        self.trace(0x4565F0, lambda u, _: self.log("query", u.reg_read(DX) & 0xFFFFFFFF))
        self.trace(0x4F1A50, lambda u, _: self.log("size"))
        self.trace(0x3A54E0, lambda u, _: self.log("edit", self.string(u, SI, DX)))
        self.trace(0x3A55E0, lambda u, _: self.log("submit", self.string(u, SI, DX)))
        self.trace(0x3C5F70, lambda u, _: self.log("calculate"))

    def log(self, *op):
        if op[0] == "unbind":
            check(self.grab >= 0)
        self.ops.append(op)
        self.held.append(
            (op[0], self.grab, {key: (self.rq(rc), self.rq(rc + 16)) for key, rc in self.refs.items()})
        )

    def string(self, u, reg, size):
        p, n = u.reg_read(reg), u.reg_read(size)
        check(n < 65536, n)
        return self.rd(p, n).decode() if n else ""

    def find(self, u):
        n = self.string(u, CX, R8)
        self.log("lookup", n)
        if n in self.missing:
            data = bytes(32)
        elif n == "GraphwarRootNode":
            data = Q(1, 1, 2, 3)
        elif n in ("OffsetLabel", "FxTextureButton"):
            data = Q(1, 12 if n == "OffsetLabel" else 13, 2)
        else:
            raise ValueError(n)
        self.wr(u.reg_read(DI), data[: 32 if n == "GraphwarRootNode" else 24])

    def bind(self, u):
        self.grab += 1
        self.wr(self.guard + 16, Q(self.grab, 0, 0, 0))
        self.log("bind")
        u.reg_write(DX, self.root)
        return self.guard

    def unbind(self, u):
        self.grab -= 1
        self.log("unbind")
        check(u.reg_read(SI) == self.guard + 16 and self.rq(self.guard + 16) == self.grab + 1)

    def unwrap(self, u):
        p = u.reg_read(DI)
        raise NoRoot(self.rd(self.rq(p), self.rq(p + 8)).decode(), self.u32(p + 16), self.u32(p + 20))

    def get(self, u):
        self.log("get", self.text)
        return 0x31416

    def format_text(self, u):
        check(self.rq(u.reg_read(DI)) == 0x31416)
        data = self.text.encode()
        p = self.alloc(len(data) + 1)
        self.wr(p, data + b"\0")
        self.wr(self.rq(u.reg_read(SI)), Q(len(data), p, len(data)))
        return 0

    def label_slice(self, u):
        self.forms.append(("label", "&str"))
        self.log("label", self.string(u, SI, DX))

    def write(self, u):
        self.forms.append(("set", "&str"))
        self.text = self.string(u, SI, DX)
        self.log("set", self.text)

    def font_arg(self, u):
        check(self.string(u, SI, DX) == "font_size")
        self.wr(u.reg_read(DI), Q(1, 3))

    def method(self, u):
        p = u.reg_read(DX)
        check(self.rd(self.rq(p + 16), self.rq(p + 24)) == b"add_theme_font_size_override")
        self.wr(u.reg_read(DI), Q(0, self.font_handle + 8))

    def font(self, u):
        check(self.string(u, SI, DX) == "Control")
        check(self.string(u, CX, R8) == "add_theme_font_size_override")
        check(u.reg_read(DI) == 0x1234)
        data = self.rq(u.reg_read(SP) + 16)
        self.log("font", self.u32(data + 16))

    def label(self, u):
        self.forms.append(("label", "&String"))
        p = u.reg_read(SI)
        self.log("label", self.rd(self.rq(p + 8), self.rq(p + 16)).decode())

    def fire(self, entry):
        self.ops = []
        self.held = []
        try:
            if entry in (0x4F8D00, 0x4F8C40):
                self.invoke_sparse(entry, self.instance, self.args, 0)
            else:
                self.invoke_sparse(entry, 0, self.instance, self.args, 0)
        except NoRoot:
            raise
        except Exception:
            print(hex(self.uc.reg_read(IP)), self.ops)
            raise
        check(self.grab == 0)
        return self.ops


class Player(PlayerRoom):
    log = Input.log
    get = Input.get
    find = Input.find
    string_at = Input.string
    bind = Input.bind
    unbind = Input.unbind
    unwrap = Input.unwrap

    def __init__(self, path):
        super().__init__(path, 17)
        self.root_bias = 0x1500 if any(s == WRITER for _, s in self.symbols) else 0
        self.root = self.alloc(0x230 + self.root_bias)
        self.guard = self.alloc(80)
        self.backend = self.alloc(608 + 24) + 24
        self.editor = self.alloc(128)
        self.wr(self.editor + 0x40, Q(1, 2, 3))
        self.wr(self.editor + 0x78, b"\2")
        # Embed the live client in a synthetic player backend. No frame
        # may access the original temporary client after this move.
        self.wr(self.root + self.root_bias + 0x168, Q(self.backend - 24))
        self.wr(self.backend - 24, Q(19, 1, 0))
        self.wr(self.backend + 0x1E0, self.rd(self.client, 72))
        self.client = self.backend + 0x1E0
        self.modules = self.client + 64
        self.handler = self.client + 8
        self.refs = {"backend": self.backend - 24}
        for slot, key in [
            (5, "soldier"),
            (6, "pos"),
            (8, "fn"),
            (10, "team"),
            (13, "turn"),
            (15, "mode"),
        ]:
            self.refs[key] = (
                self.managers[slot] - 24
                if slot in self.managers
                else self.manager("soldier_manager") - 24
            )
        self.refs["state"] = self.managers[7] - 24
        self.refs["bots"] = self.manager("computer_player_manager") - 24
        local = self.pick(
            "::get_module::<gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager>"
        )
        self.refs["local"] = rc = self.invoke(local, self.rq(self.modules) + 24)
        check(rc and self.rq(rc) > 1)
        self.wq(rc, self.rq(rc) - 1)
        self.decode = self.pick("::GraphwarEvent>::deserialize")
        self.ops = []
        self.held = []
        self.grab = 0
        self.forms = []
        self.missing = []
        self.width = 120.0
        self.viewport = 996.0
        self.text = "stay"
        self.variants = {}
        self.proc = self.pick("::line_edit::re_export::ILineEdit>::process")
        self.update = self.pick("::GraphwarFunctionInput>::force_update_cb")
        self.font_pc = self.pick("::GraphwarFunctionInput>::update_sizes")
        self._hook(
            "::GraphwarNodes>::get_node_by_name::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>",
            self.find,
        )
        self._hook(
            "::GraphwarNodes>::get_node_by_name::<godot_core::gen::classes::label::re_export::Label>",
            self.find,
        )
        self._hook(
            "::GraphwarNodes>::get_node_by_name::<godot_core::gen::classes::button::re_export::Button>",
            self.find,
        )
        self._hook("::RawGd<gw2_rebuild::graphwar_root_node::GraphwarRootNode>>::bind", self.bind)
        self._trace("::BorrowState>::decrement_shared", self.unbind)
        self._hook("::InitTracker>::assert_constructed", lambda _: 0)
        self._hook(
            "::line_edit::re_export::LineEdit>>::from_obj_sys_weak", lambda u: u.reg_write(DX, 3) or 2
        )
        for site in self.sites(
            "<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::line_edit::re_export::LineEdit>>::check_rtti"
        ):
            self._hook(site, lambda _: 0)
        self._hook(
            "::line_edit::re_export::LineEdit>>::owned_cast::<godot_core::gen::classes::node::re_export::Node>",
            lambda u: self.wr(u.reg_read(DI), Q(0, 1, 2)),
        )
        self._hook("::LineEdit>::get_text", self.get)
        self._hook(
            "<godot_core::builtin::strings::gstring::GString as core::fmt::Display>::fmt",
            self.display_txt,
        )
        self._hook("::GString as core::convert::From<&str>>::from", self.to_gstring)
        # Keep both ABIs observable. Older builds supplied a temporary GString.
        gstring = "&godot_core::builtin::strings::gstring::GString"
        for kind, ty, fn in (
            ("LineEdit", "&str", Input.write),
            ("Label", "&str", Input.label_slice),
            ("Label", "&alloc::string::String", Input.label),
            ("LineEdit", gstring, Player.write),
            ("Label", gstring, Player.label),
        ):
            suffix = f"::{kind}>::set_text::<{ty}>"
            if any(name.endswith(suffix) for _, name in self.symbols):
                self._hook(suffix, fn.__get__(self))
        self._hook("::CanvasItem>::queue_redraw", lambda _: self.log("redraw"))
        self._hook(
            "::LineEdit>::set_editable", lambda u: self.log("editable", bool(u.reg_read(SI) & 255))
        )
        self._hook("::Control>::grab_focus_full", lambda u: self.log("grab", bool(u.reg_read(SI) & 255)))
        self._hook(
            "::LineEdit>::set_caret_column", lambda u: self.log("column", u.reg_read(SI) & 0xFFFFFFFF)
        )
        self._hook(
            "::Object>::call_deferred::<&str>", lambda u: self.log("defer", self.string_at(u, DX, CX))
        )
        self._hook("::variant::Variant as core::ops::drop::Drop>::drop", lambda _: 0)
        self._hook("::Control>::get_size", lambda u: u.reg_write(X0, f32(self.width)))
        self._hook(
            "::CanvasItem>::get_viewport_rect",
            lambda u: self.wr(u.reg_read(DI), struct.pack("<4f", 0, 0, self.viewport, 699.0)),
        )

        for pc in self.sites(
            "<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::label::re_export::Label>>::check_rtti"
        ):
            self._hook(pc, lambda _: 0)
        # Render-layer guards are mocked here. Root binding remains
        # observable through real BorrowState::decrement_shared.
        self._hook(
            "::GraphwarFunctionInput as godot_core::obj::traits::WithBaseField>::base_mut",
            lambda u: self.wr(u.reg_read(DI), Q(0, 0, 0, 2, 3)),
        )
        self._hook(self.base_guard_drop(self.font_pc), lambda _: 0)
        self.layout = linux_player_layout(self, path)
        b = self.layout.binding
        self.wr(b + self.layout.live, b"\1")
        self.bind_font(b)
        p = self.alloc(16)
        self.wr(b + 0x11E0, Q(p))
        self._hook(p, lambda _: 0)
        self._hook("core::option::unwrap_failed", self.unwrap)
        self._trace(
            "::GraphwarFunctionManager>::get_function_text",
            lambda u: self.log("query", u.reg_read(DX) & 0xFFFFFFFF),
        )
        self._trace(self.font_pc, lambda _: self.log("size"))

    def bind_lazy_font(self, method):
        """Supply a method cache hit only for the exact Control font-size key."""
        scene = self.layout.table("scene")
        self.wr(scene, Q(1, 0))
        value = self.alloc(8)
        self.wq(value, method)

        def hit(u):
            check(u.reg_read(SI) == scene + 0x50, "wrong Scene method cache")
            check(self.rq(scene + 8) == 2**64 - 1, "missing Scene borrow")
            key = u.reg_read(DX)
            owner = self.rd(self.rq(key), self.rq(key + 8))
            name = self.rd(self.rq(key + 16), self.rq(key + 24))
            check(
                (owner, name, self.rq(key + 32)) == (b"Control", b"add_theme_font_size_override", 0x8FFCB1A3),
                "unexpected font key",
            )
            self.wr(u.reg_read(DI), Q(0, value + 8))
            return u.reg_read(DI)

        sites = {
            pc for pc, name in self.symbols
            if "::lazy_keys::ClassMethodKey," in name and name.endswith(">::rustc_entry")
        }
        check(sites, "missing lazy class method cache")
        for pc in sites:
            self._hook(pc, hit)

    def bind_font(self, binding):
        # The Control wrapper can be inlined. Keep both forms and the argument
        # pack in the guest. Bind only Control.add_theme_font_size_override.
        self.names = {}
        method = self.alloc(8)
        if self.layout.mode == "lazy":
            self.bind_lazy_font(method)
        else:
            slot = 10183
            scene = self.alloc((slot + 1) * 8)
            self.wq(self.layout.eager_ptr_slot("scene"), scene)
            self.wq(scene + slot * 8, method)

        def name(u):
            token = self.alloc(8)
            self.names[token] = self.string_at(u, SI, DX)
            self.wr(u.reg_read(DI), Q(0, token))

        def drop_name(u):
            self.names.pop(self.rq(u.reg_read(DI)))

        def font(u):
            if self.layout.mode == "lazy":
                check(self.rq(self.layout.table("scene") + 8) == 0, "Scene borrow still held")
            check((u.reg_read(DI), u.reg_read(SI)) == (method, 2), "unexpected Control ptrcall")
            args = u.reg_read(DX)
            check(self.names[self.rq(self.rq(args))] == "font_size", "font size key")
            (size,) = struct.unpack("<q", self.rd(self.rq(args + 8), 8))
            check(-(1 << 31) <= size < 1 << 31, "font size outside i32")
            self.log("font", size & 0xFFFFFFFF)

        self._hook(
            "<&str as godot_core::meta::args::as_arg::AsArg<godot_core::builtin::strings::string_name::StringName>>::into_arg",
            name,
        )
        stub = self.alloc(16)
        self.wq(binding + 0x1228, stub)
        self._hook(stub, drop_name)
        self._hook("::BindingStorage>::ensure_main_thread", lambda _: 0)
        self._hook("::Control>::__validated_obj", lambda u: self.rq(u.reg_read(DI)))
        self._hook("::signature::dispatch_class_ptrcall", font)

    def string(self, *arg):
        if len(arg) == 1:
            return super().string(arg[0])
        return self.string_at(*arg)

    def wq(self, p, num):
        self.wr(p, Q(num))

    def _hook(self, key, fn):
        pc = self.pick(key) if isinstance(key, str) else key
        check(pc not in self.hooks, (hex(pc), key))
        self.hooks[pc] = fn
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

    def _trace(self, key, fn):
        pc = self.pick(key) if isinstance(key, str) else key
        self.uc.hook_add(UC_HOOK_CODE, lambda u, *_: fn(u), begin=pc, end=pc)

    def display_txt(self, u):
        check(self.rq(u.reg_read(DI)) == 0x31416)
        self.wr(self.rq(u.reg_read(SI)), super().string(self.text))
        return 0

    def to_gstring(self, u):
        p = self.alloc(8)
        self.variants[p] = self.string_at(u, DI, SI)
        return p

    def label(self, u):
        self.forms.append(("label", "&GString"))
        self.log("label", self.variants[self.rq(u.reg_read(SI))])

    def write(self, u):
        self.forms.append(("set", "&GString"))
        self.text = self.variants[self.rq(u.reg_read(SI))]
        self.log("set", self.text)

    def remote_event(self, key, *, drain=True, **kwargs):
        raw = json.dumps({key: kwargs}, ensure_ascii=False).encode()
        p = self.alloc(len(raw))
        self.wr(p, raw)
        msg = self.alloc(72)
        self.invoke(self.decode, msg, p, len(raw))
        check(0 <= self.rq(msg) - HIGH < 74, key)
        self.invoke(self.remote, msg, self.client, self.modules)
        if drain:
            self.invoke(self.pump, self.handler)

    def start(self, local):
        self.remote_event("NewConnection", connection_id=18)
        self.remote_event("TurnModeInfo", turn_mode="SequentialTurns")
        self.remote_event("PlayerInfo", player_id=7, connection_id=18 if local else 27)
        self.remote_event("TurnInfo", player_id=7, soldier_id=107)
        self.remote_event("SoldierInfo", soldier_id=107, player_id=7)
        self.remote_event("GameStateInfo", game_state="WaitingForFunctions")

    def run(self, pc):
        self.ops = []
        self.held = []
        try:
            self.invoke(pc, self.editor)
        except NoRoot:
            raise
        except Exception:
            print(hex(self.uc.reg_read(IP)), self.ops)
            raise
        check(self.grab == 0)
        check(not self.names, self.names)
        return self.ops


def icons(m):
    original = isinstance(m, Input)
    if original:
        m.hook_funcs.pop(0x41CE80)
        m.hook(0x407580, lambda _: 0)
        m.hook(0x88DCC0, lambda u: sink("retain", u) or 1)
        m.hook(0x88D750, lambda u: sink("release", u) or 0)
        m.hook(0x3EC6F0, lambda u: sink("icon", u))
        h = 0x47E020
    else:
        m.loader = m.alloc(0x2E0)
        m.wr(m.root + m.root_bias + 0x1A0, Q(m.loader))
        m.wr(m.loader, Q(8, 1, 0))
        for typ in ["texture_2d::re_export::Texture2D", "button::re_export::Button"]:
            for site in m.sites(
                "<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::" + typ + ">>::check_rtti"
            ):
                m._hook(site, lambda _: 0)
        # The earlier binding passes the synthetic texture pair by value
        # through a RefCounted check before init_ref and unreference.
        def ref_handle(u):
            pair = (u.reg_read(DI), u.reg_read(SI))
            check(pair in ((201, 2), (202, 2)), ("unexpected icon handle", pair))
            return 0

        ref_check = (
            "<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::"
            "ref_counted::re_export::RefCounted>>::check_rtti"
        )
        for site, name in m.symbols:
            if name == ref_check:
                m._hook(site, ref_handle)

        m._hook("::RefCounted>::init_ref", lambda u: sink("retain", u) or 1)
        m._hook("::RefCounted>::unreference", lambda u: sink("release", u) or 0)
        m._hook(
            "::Button>::set_button_icon::<&godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>>",
            lambda u: sink("icon", u),
        )
        # A two-value enum can use a different discriminant width than bool.
        h = m.pick("::hash_one::<&gw2_rebuild::graphwar_mode_manager::FunctionMode>")

    def sink(op, u):
        node = m.rq(u.reg_read(SI if op == "icon" else DI))
        if op == "icon":
            check(m.rq(u.reg_read(DI)) == 13)
        m.log(op, node, m.rd(m.editor + 0x78, 1)[0])

    m.refs["loader"] = m.loader
    invoke = m.invoke_sparse if original else m.invoke
    ctrl = m.alloc(16 * 24 + 32) + 16 * 24
    group = bytearray([255] * 16)
    m.wr(m.loader + 0x48, Q(ctrl, 15, 12, 2, 12345, 67890))
    for key in [0, 1]:
        p = m.alloc(1)
        m.wr(p, bytes([key]))
        val = invoke(h, m.loader + 0x68, p)
        i = val & 15
        while group[i] != 255:
            i = (i + 1) & 15
        group[i] = val >> 57
        m.wr(ctrl - 24 * (1 + i), Q(key, 201 + key, 2))
    m.wr(ctrl, bytes(group * 2))
    return ctrl


READY, PROCESS, CHANGE, SUBMIT, FORCE, SIZE = 0x4F8D00, 0x4F8C40, 0x4F15D0, 0x4F1450, 0x4F1510, 0x4F1390
ROOT = [("lookup", "GraphwarRootNode")]
BIND = [("bind",), ("unbind",)]
DEFER = [("defer", "force_update_cb")]
NO_ROOT = "src/graphwar_function_input.rs"


def observed(m, entry):
    return (
        m.fire(entry)
        if isinstance(m, Input)
        else m.run({PROCESS: m.proc, FORCE: m.update, SIZE: m.font_pc}[entry])
    )


def commands(tables):
    m = Input(tables)
    check(
        m.fire(READY)
        == [
            ("connect", 21, "size_changed", "on_size_changed"),
            ("size",),
            ("get", "stay"),
            ("font", 33),
            ("connect", 2, "text_changed", "on_text_change"),
            ("connect", 2, "text_submitted", "on_text_submitted"),
        ],
        m.ops,
    )
    # Run the same mutable guard as the four ptrcall trampolines.
    m.hook(0x3ECF80, lambda u: m.log("insert", m.string(u, SI, DX)))
    m.hook(m.rq(0x9BC328), lambda u: 5)
    guard = m.alloc(64)
    entry = m.alloc(16)
    arg = "πx".encode()
    m.wr(entry, arg)
    for call, params, want in [
        (0x4F4320, [entry, len(arg)], [("insert", "πx"), *DEFER]),
        (0x4F53D0, [], [("defer", "clear")]),
        (0x4F4410, [3], [("defer", "delete_char_at_caret")] * 3),
        (0x4F44C0, [], [("get", "sqrt(")] + [("defer", "delete_char_at_caret")] * 5),
    ]:
        m.text = "sqrt("
        m.ops = []
        m.invoke_sparse(0x4B10E0, guard, m.editor)
        check(m.rq(guard + 8) == m.editor)
        m.invoke_sparse(call, m.editor, *params)
        m.invoke_sparse(0x8CA920, guard, m.rq(guard) + 16)
        check(m.u32(guard) == 3)
        check(m.ops == want, (hex(call), m.ops))
    m.text = " x + π "
    direct = m.fire(CHANGE)
    check(direct[:2] == [("get", m.text), ("edit", m.text)])
    check(direct[2:4] == [("lookup", "OffsetLabel"), ("lookup", "FxTextureButton")])
    check(direct[4:7] == direct[-3:] == [("size",), ("get", m.text), ("font", 27)], direct)
    check(direct[7:9] == ROOT + [("get", m.text)])
    check(m.fire(FORCE) == direct[:2] + direct[7:])
    check(m.fire(SUBMIT) == [("submit", "fire"), ("grab", False)])
    m.wq(m.editor + 0x68, 0)
    check(m.fire(SUBMIT) == [("grab", False)])
    print("ready, insert/clear/backspace, text changes, explicit refresh and submit OK")


def world(tables, path, local=True):
    if path is None:
        m = Input(tables, local)
        m.wq(m.editor + 0x58, 0)
    else:
        m = Player(path)
        m.start(local)
    check(set(m.refs) == set("backend soldier pos fn team turn mode local bots state".split()))
    return m


def state(m):
    return {name: (m.rq(p), m.rq(p + 16)) for name, p in m.refs.items()}


def run(m, entry, want, held=None, trace=False):
    before = state(m)
    actual = observed(m, entry)
    check(actual == want, ("order", actual, want))
    check(m.grab == 0 and m.rq(m.guard + 16) == 0, "root binding still held")
    check(before == state(m), ("manager counts", before, state(m)))
    check(len(m.held) == len(actual))
    for op, (tag, grab, counts) in zip(actual, m.held, strict=True):
        check(tag == op[0])
        delta = {
            name: (s - before[name][0], n - before[name][1])
            for name, (s, n) in counts.items()
            if (s, n) != before[name]
        }
        if held:
            held(tag, grab, delta)
        if trace:
            print(op, grab, delta)


def turn(tables, path, local, value, initial, old=False, trace=False):
    m = world(tables, path, local)
    if value is not None:
        m.remote_event("FunctionInfo", owner_id=107, function=value, corrected_function=None)
    m.text = initial
    out = value or ""
    if value is None and not old:
        core = [("set", "")]
    else:
        core = [("get", initial)]
        if initial != out:
            core += [("set", out), ("redraw",)]
    tail = [("editable", False)]
    if local:
        tail += [("editable", True), ("grab", False), *DEFER]
    else:
        tail += [("get", out), ("column", len(out)), *DEFER, ("redraw",)]
    body = [("query", 107), *core, *tail]
    want = ROOT + ([("bind",), *body, ("unbind",)] if old else BIND + body)

    def holds(tag, grab, delta):
        if tag in ("query", "get", "set", "editable", "grab", "column", "defer", "redraw"):
            check(grab == int(old), ("root", tag, grab))
            check(delta == turn_refs(old), ("turn", tag, delta))

    run(m, PROCESS, want, holds, trace)
    check(m.text == out)
    if local:
        m.text = "draft"
        run(m, PROCESS, ROOT + BIND, holds, trace)
        check(m.text == "draft")
    return m


def turn_refs(old):
    data = {s: (1, 1) for s in ("turn", "soldier", "fn")}
    data["backend"] = (int(not old), 1)
    data.update({s: (1, 0) for s in ("state", "local", "bots")})
    return data


def refresh(m, old, trace, *, radius=0.5):
    m.remote_event("TeamInfo", entity_id=107, team="Team2")
    m.remote_event("PosInfo", entity_id=107, pos_x=2.0, pos_y=5.0, radius=radius)
    m.text = "x"
    get = [("get", m.text)]
    size = [("size",), *get, ("font", 33)]
    cache = [("lookup", "OffsetLabel"), ("lookup", "FxTextureButton"), *size]

    def holds(tag, grab, delta):
        if tag == "label":
            check(grab == int(old), ("root", tag, grab))
            check(
                delta == ({} if old else {"backend": (1, 1), "pos": (1, 1), "team": (1, 0)}),
                ("label", delta),
            )
        elif tag in ("size", "font"):
            check(not grab and not delta, (tag, grab, delta))

    for mode, label in [("NormalFunction", " + 7.000 "), ("DiffEqFunction", " ")]:
        m.remote_event("FunctionModeInfo", function_mode=mode)
        handle = [("label", label)]
        if mode == "NormalFunction" and isinstance(m, Input):
            handle.insert(0, ("calculate",))
        if old:
            middle = [("bind",), *get, *handle, ("unbind",)]
        else:
            middle = get + BIND + handle
        run(m, FORCE, get + cache + ROOT + middle + size, holds, trace)
        cache = []


def button(m, old, trace):
    ctrl = icons(m)
    check(m.u32(m.editor + 0x18) == 1)
    labels = ("NormalFunction", "DiffEqFunction")
    previous = 2
    for mode in (0, 0, 1, 0):
        m.remote_event("FunctionModeInfo", function_mode=labels[mode])
        changing = mode != previous
        body = []
        if changing:
            body = [
                ("retain", 201 + mode, previous),
                ("icon", 201 + mode, previous),
                ("release", 201 + mode, mode if old else previous),
            ]
        if old:
            want = ROOT + [("bind",), *body, ("unbind",)]
        else:
            want = ROOT + BIND + (BIND + body if changing else [])

        def holds(tag, grab, delta):
            if tag not in ("icon", "retain", "release"):
                return
            check(grab == int(old), ("root", tag, grab))
            expected = turn_refs(old)
            if not old:
                expected["mode"] = (1, 0)
            if not old or tag == "retain":
                expected["loader"] = (1, 1)
            check(delta == expected, (tag, delta, expected))

        run(m, PROCESS, want, holds, trace)
        check(m.rd(m.editor + 0x78, 1) == bytes([mode]))
        previous = mode

    # A missing icon still updates the mode cache. Restoring the map alone
    # must not trigger another lookup on the next frame.
    group = m.rd(ctrl, 32)
    m.wr(ctrl, b"\xff" * 32)
    m.wr(m.loader + 0x58, Q(14, 0))
    m.remote_event("FunctionModeInfo", function_mode=labels[1])
    run(m, PROCESS, ROOT + BIND + ([] if old else BIND), holds, trace)
    check(m.rd(m.editor + 0x78, 1) == b"\x01")
    m.wr(ctrl, group)
    m.wr(m.loader + 0x58, Q(12, 2))
    run(m, PROCESS, ROOT + BIND, holds, trace)
    check(m.rd(m.editor + 0x78, 1) == b"\x01")


def no_root(tables, path, old, entry):
    m = world(tables, path)
    m.missing = ["GraphwarRootNode"]
    m.wr(m.editor, Q(1, 12, 2))
    try:
        ops = observed(m, entry)
    except NoRoot as e:
        check(not old)
        p, line, col = e.args
        check(p == NO_ROOT, p)
        if path is None:
            check((line, col) == ((327, 133) if entry == FORCE else (521, 133)), e.args)
        check(m.ops[-1] == ROOT[0])
    else:
        check(
            old
            and ops
            == (
                [("get", "stay"), *ROOT, ("size",), ("get", "stay"), ("font", 33)]
                if entry == FORCE
                else ROOT
            ),
            ("missing root", ops),
        )


def verify(tables, path, old=False, trace=False, previous_gstrings=False):
    gstrings = old or previous_gstrings
    edit = "&GString" if gstrings else "&str"
    label = "&GString" if gstrings else "&String"
    cases = [(None, ""), (None, "stay"), ("", ""), ("", "stay"), ("y", "y"), ("π", "è"), ("πx", "")]
    for local in (True, False):
        for value, initial in cases:
            m = turn(tables, path, local, value, initial, old, trace)
            wrote = (value is None and not old) or initial != (value or "")
            check(m.forms == [("set", edit)] * int(wrote), ("turn setter", m.forms))
            if value is None and not initial and local:
                m.forms.clear()
                refresh(m, old, trace)
                check(m.forms == [("label", label), ("label", edit)], ("offset setter", m.forms))
                button(m, old, trace)
            del m
            gc.collect()
    cache_edges(tables, path, old, edit)
    for entry in (FORCE, PROCESS):
        no_root(tables, path, old, entry)
    print(
        ("previous" if old else ("original" if path is None else "player")),
        "14 initial turns, 7 same-turn edits, 4 label updates, 3 cache frames, 6 mode frames, 2 missing roots OK",
    )


def ready_edges(tables, path=None):
    m = Input(tables) if path is None else Player(path)
    known = {}
    window = True

    # The player build moves the returned Callable to its final stack slot.
    # Track a token in its payload rather than the constructor's out pointer.
    def create(u, key=None):
        if key is None:
            key = m.string(u, DX, CX)
        token = m.alloc(8)
        known[token] = key
        m.wr(u.reg_read(DI), Q(token, 0))
        m.log("create", key)

    def capture(u):
        m.log("connect", m.rq(u.reg_read(DI)), m.string(u, SI, DX), known[m.rq(u.reg_read(CX))])
        return 1

    def destroy(u):
        key = known.pop(m.rq(u.reg_read(DI)))
        m.log("destroy", key)

    if path is None:
        m.hook(0x4362F0, create)
        m.hook(0x3A0FB0, capture)
        m.wq(m.rq(0x9BA6B0) + 0xB10, 0x4066C1)
        m.hook(0x4066C1, destroy)

        def ready():
            return m.fire(READY)

    else:
        entry = m.pick("::line_edit::re_export::ILineEdit>::ready")
        m._hook("::Node>::get_tree", lambda u: u.reg_write(DX, 11) or 10)
        m._hook(
            "::SceneTree>::get_root",
            lambda u: m.wr(u.reg_read(DI), Q(1, 21, 22) if window else Q(0, 0, 0)),
        )
        for name in ("scene_tree::re_export::SceneTree", "window::re_export::Window"):
            for pc in m.sites(
                "<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::" + name + ">>::check_rtti"
            ):
                m._hook(pc, lambda _: 0)
        # rustc sometimes inlines Callable::from_object_method for LineEdit.
        # Intercept the Godot constructor and trace the owned name to its drop.
        binding = m.pick("::BindingStorage>::storage::BINDING")

        def construct(u):
            obj, method = u.reg_read(SI), u.reg_read(SI) + 8
            check(m.rq(m.rq(obj)) == 2)
            create(u, m.names[m.rq(m.rq(method))])

        for offset, func in ((0xB08, construct), (0xB10, destroy)):
            stub = m.alloc(16)
            m.wq(binding + offset, stub)
            m._hook(stub, func)
        m._hook("::Object>::connect::<&str>", capture)

        def ready():
            try:
                return m.run(entry)
            finally:
                check(not m.names, m.names)

    check(
        ready()
        == [
            ("create", "on_size_changed"),
            ("connect", 21, "size_changed", "on_size_changed"),
            ("size",),
            ("get", "stay"),
            ("font", 33),
            ("create", "on_text_change"),
            ("connect", 2, "text_changed", "on_text_change"),
            ("create", "on_text_submitted"),
            ("connect", 2, "text_submitted", "on_text_submitted"),
            ("destroy", "on_text_submitted"),
            ("destroy", "on_text_change"),
            ("destroy", "on_size_changed"),
        ],
        m.ops,
    )
    check(not known)
    window = False
    if path is None:
        m.hook(0x8AA9B0, lambda u: m.wr(u.reg_read(DI), Q(0, 0, 0)))
    try:
        ready()
    except NoRoot as ex:
        check(ex.args[0] == NO_ROOT, ex.args)
        if path is None:
            check(ex.args[1:] == (508, 43), ex.args)
        check(m.ops == [("create", "on_size_changed")], m.ops)
    else:
        raise AssertionError("ready without root should unwrap")
    print("ready retained all three callables on failed connections. Missing window unwrap OK")


def cache_edges(tables, path, old, blank):
    # Without an active soldier a refresh still re-reads the text but does
    # not bind the root or touch a module. A missing label retries both lookups.
    m = world(tables, path, True)
    get = [("get", "stay")]
    size = [("size",), *get, ("font", 33)]
    tail = ROOT + ([("bind",), *get, ("unbind",)] if old else get) + size
    lookup = [("lookup", "OffsetLabel"), ("lookup", "FxTextureButton")]
    m.missing = ["OffsetLabel", "FxTextureButton"]
    run(m, FORCE, get + lookup + tail)
    m.missing = ["FxTextureButton"]
    run(m, FORCE, get + lookup + size + tail)
    m.missing = []
    run(m, FORCE, get + tail)
    check(m.u32(m.editor) == 1 and m.u32(m.editor + 0x18) == 0)
    # A label without either position or team maps to one space.
    m.text = ""
    observed(m, PROCESS)
    m.forms.clear()
    for event in (None, "team"):
        if event:
            m.remote_event("TeamInfo", entity_id=107, team="Team2")
        check([item for item in observed(m, FORCE) if item[0] == "label"] == [("label", " ")])
    check(m.forms == [("label", blank)] * 2, ("blank setter", m.forms))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument(
        "--previous-gstrings", action="store_true", help="require temporary GString setters for --player"
    )
    parser.add_argument("--check", action="store_true", required=True)
    args = parser.parse_args()
    if args.previous_gstrings and not args.player:
        parser.error("--previous-gstrings requires --player")
    tables = registrations()
    commands(tables)
    ready_edges(tables)
    if args.player:
        ready_edges(tables, args.player)
    verify(tables, None, False, args.trace)
    for path, old in ((args.previous, True), (args.player, False)):
        if path:
            verify(tables, path, old, args.trace, args.previous_gstrings)


if __name__ == "__main__":
    main()
