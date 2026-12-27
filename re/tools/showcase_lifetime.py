#!/usr/bin/env python3
"""Compare Linux PlayerShowcase machine code at a synthetic scene boundary.

Invoke with --player for the fixed player and/or --previous for the library
with the standalone tree guard and reused Node. Use --previous-gstrings for
the intermediate player that passed a GString to the name setter. Synthetic
labels only. No Godot process or profile file is used.
"""

import argparse
import gc
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_R14 as R14
from player_machine import SP, AX, IP, rustc_196
from gdext_layout import linux_player_layout
from linux_oracle import _require as check
from player_machine import Machine, DI, SI, DX, CX, R8, R9, XMM0
from player_showcase_oracle import DEFAULTS, READY, PROCESS, DRAW, Preview, Profile
from setup_pair import WRITER
from setup_rows_oracle import Rows


GET_TREE = 10006


def pack(*values):
    return struct.pack(f"<{len(values)}Q", *values)


def plain(m, u, ptr, length):
    return m.rd(u.reg_read(ptr), u.reg_read(length)).decode()


class PanicBeforeReturn(Exception):
    pass


class Recording:
    def reset(self):
        self.trace_row = []
        self.visible = True
        self.size_bits = (0x43800000, 0x43000000)
        self.lookups = 0
        self.connect_result = 0
        self.increment = 0
        self.detached = False
        self.final_unref = None
        self.pending = []
        self.cache_hit = False

    def record(self, *args):
        self.trace_row.append(args)

    def base_handle(self, u):
        self.record("base")
        u.reg_write(DX, 0x3333)
        return 0x2222

    def node_cast(self, u):
        self.record("node")
        self.wr(u.reg_read(DI), pack(0, 0x2222, 0x3333))

    def root_search(self, u):
        check(plain(self, u, CX, R8) == "GraphwarRootNode", "bad root lookup")
        self.record("root")
        self.wr(u.reg_read(DI), pack(1, 0x4444, 0x5555, 0x6666))

    def edit_search(self, u):
        check(plain(self, u, CX, R8) == "PlayerNameLineEdit", "bad edit lookup")
        self.lookups += 1
        refs = self.rq(self.rc_inner)
        check(self.rq(self.rc_inner + 16) == 0 and refs == (3 if self.lookups % 2 else 2), "lookup refs")
        self.record("lookup", self.lookups)
        self.wr(u.reg_read(DI), pack(1, self.lookups, 2))

    def set_edit(self, u):
        check(self.rq(self.rc_inner + 16) == 1, "set_text borrow")
        self.record("text", self.rq(u.reg_read(DI)), self.set_value(u))

    def method(self, u):
        self.record("method", plain(self, u, DX, CX))
        self.wr(u.reg_read(DI), pack(0xEEEE, 0))

    def signal(self, u):
        check(self.rq(self.rc_inner + 16) == 0 and self.rq(u.reg_read(CX)) == 0xEEEE, "connect borrow")
        self.record("signal", self.rq(u.reg_read(DI)), plain(self, u, SI, DX))
        return self.connect_result

    def shown(self, u):
        self.record("visible", self.visible)
        return int(self.visible)

    def counter(self):
        return int.from_bytes(self.rd(self.rc_inner + 0xC0, 4), "little")

    def change(self, n):
        self.wr(self.rc_inner + 0xC0, struct.pack("<I", n & 0xFFFFFFFF))

    def queued(self, u):
        check(self.rq(self.rc_inner + 16) == 0, "redraw under borrow")
        self.record("redraw", self.last_counter(), self.counter())
        if self.increment:
            self.change(self.counter() + self.increment)
            self.increment = 0

    def utf8(self, u):
        token = self.rq(u.reg_read(DI))
        buf, size = u.reg_read(SI), u.reg_read(DX)
        data = self.input_text(token).encode()
        check(size == (len(data) if buf else 0), "UTF-8 length")
        check(self.rq(self.rc_inner + 16) == 2**64 - 1, "UTF-8 borrow")
        self.record("utf8", "copy" if buf else "length", len(data))
        if buf and size:
            self.wr(buf, data)
        return len(data)

    def released(self, u):
        token = self.rq(u.reg_read(DI))
        if self.input_token(token):
            self.record(
                "drop_text",
                self.counter(),
                self.rq(self.rc_inner),
                self.rq(self.rc_inner + 16) == 2**64 - 1,
            )
            self.free_token(u)

    def save_name(self, u):
        check(
            u.reg_read(DI) == self.rc_inner + 24 and self.rq(self.rc_inner + 16) == 2**64 - 1,
            "save borrow",
        )
        self.record("save", self.read_string(self.rc_inner + 24), self.counter())

    def check_clone(self, u):
        check(self.rd(u.reg_read(SI), u.reg_read(DX)) == b"clone", "Texture2D clone context")
        check(not self.pending, "duplicate clone")
        self.pending.append(("clone", self.rq(u.reg_read(DI)), self.rq(u.reg_read(DI) + 8)))

    def check_ref(self, u):
        self.pending.append(("upcast", u.reg_read(DI), u.reg_read(SI)))

    def texture(self, u, clone):
        p = u.reg_read(DI)
        handle = self.rq(p)
        check(self.rq(p + 8) == 2 and handle in self.tnames, "unexpected texture handle")
        want = [("clone", handle, 2)] if clone else []
        if self.has_upcast:
            want.append(("upcast", handle, 2))
        check(self.pending == want, ("texture checks", self.pending, want))
        self.pending.clear()
        return handle

    def clone(self, u):
        check(self.rq(self.loader + 16) == 1 and self.rq(self.rc_inner + 16) == 0, "clone borrow")
        self.record("clone", self.tnames[self.texture(u, True)])
        return 1

    def size(self, u):
        check(self.rq(self.loader + 16) == self.rq(self.rc_inner + 16) == 0, "size borrow")
        self.record("size", *self.size_bits)
        u.reg_write(XMM0, self.size_bits[0])
        u.reg_write(XMM0 + 1, self.size_bits[1])

    def paint(self, u):
        texture = self.rq(self.rq(u.reg_read(SI) + 8))
        check(self.rd(u.reg_read(DX), 16) == struct.pack("<4I", 0, 0, *self.size_bits), "rectangle")
        check(self.rd(u.reg_read(R8), 16) == struct.pack("<4f", 1, 1, 1, 1), "modulate")
        check(u.reg_read(CX) & 255 == u.reg_read(R9) & 255 == 0, "tile or transpose")
        self.record("paint", self.tnames[texture])

    def unref(self, u):
        obj = self.texture(u, False)
        self.record("unref", self.tnames[obj])
        return int(self.final_unref is not None and self.tnames[obj] == self.final_unref)

    def destroy(self, u):
        self.record("destroy", self.tnames[u.reg_read(DI)])

    def tree_cache(self, u):
        check(u.reg_read(SI) == self.scene + 0x50, "wrong Scene cache")
        check(self.rq(self.scene + 8) == 2**64 - 1 and not self.cache_hit, "Scene borrow")
        key = u.reg_read(DX)
        tag = self.rd(self.rq(key), self.rq(key + 8))
        name = self.rd(self.rq(key + 16), self.rq(key + 24))
        check((tag, name, self.rq(key + 32)) == (b"Node", b"get_tree", 0xB05C0483), "tree cache key")
        self.cache_hit = True
        value = self.alloc(8)
        self.wr(value, pack(GET_TREE))
        self.wr(u.reg_read(DI), pack(0, value + 8))
        return u.reg_read(DI)

    def null_tree(self, u):
        closure = u.reg_read(CX)
        check(self.rq(self.rq(closure)) == GET_TREE, "get_tree method")
        check(self.rq(self.rq(closure + 8)) == 0x2222, "get_tree receiver")
        check(self.cache_hit == self.lazy, "get_tree lookup count")
        if self.lazy:
            check(self.rq(self.scene + 8) == 0, "Scene borrow held")
        self.cache_hit = False
        ctx = u.reg_read(SI)
        check(self.rd(self.rq(ctx + 8), self.rq(ctx + 16)) == b"Node", "class")
        check(self.rd(self.rq(ctx + 24), self.rq(ctx + 32)) == b"raw_get_tree", "method")
        self.record("get_tree", None)
        self.wr(u.reg_read(DI), pack(0, 0, 0))

    def tree_error(self, u):
        check(self.rd(u.reg_read(DI), 24) == b"node outside scene tree;", "unexpected panic")
        raise PanicBeforeReturn("no_tree")

    def unwrap_error(self, u):
        loc = u.reg_read(DI)
        check(self.rd(self.rq(loc), self.rq(loc + 8)) == b"src/player_showcase.rs", "unexpected unwrap")
        raise PanicBeforeReturn("no_root")

    def load_tables(self, mask):
        for i, name in enumerate(DEFAULTS):
            Rows.texture_table(self, 0x150 + 0x30 * i, [name] if mask & (1 << i) else [])

    def run_case(self, entry, *args):
        self.trace_row = []
        self.enter(entry, *args)
        check(not self.pending, "orphaned texture check")
        for ptr in [self.loader, self.rc_inner]:
            check(self.rd(ptr, 24) == pack(2, 1, 0), ("references", hex(ptr)))
        return self.trace_row


class Original(Recording, Preview):
    def __init__(self):
        super().__init__(0)
        self.reset()
        self.hook_funcs[0x44AC60] = self.base_handle
        self.hook_funcs[0x447E20] = self.node_cast
        self.hook_funcs[0x3AB590] = self.root_search
        self.hook_funcs[0x3AB490] = self.edit_search
        self.hook_funcs[0x3ED260] = self.set_edit
        self.hook_funcs[0x4362F0] = self.method
        self.hook_funcs[0x3A0FB0] = self.signal
        self.hook_funcs[self.rq(0x9BC168)] = self.shown
        self.hook_funcs[self.rq(0x9BAA60)] = self.queued
        # Keep the real optional Texture2D clone, including both RTTI calls.
        self.hook_funcs.pop(0x41CE80)
        self.has_upcast = True
        self.hook(0x407580, self.check_clone)
        self.hook(0x405D20, self.check_ref)
        check((self.rq(0x9BB2F8), self.rq(0x9BA8B8)) == (0x88DCC0, 0x88D750))
        self.hook(0x88DCC0, self.clone)
        self.hook_funcs[self.rq(0x9BA8B8)] = self.unref
        check(
            self.rq(0x9BC298) == 0x8BC7A0 and self.rq(0x9BF3B0) == 0x8BC820, "GString conversion targets"
        )
        self.hook_funcs.pop(0x8BC7A0)
        for offset, f in [(0x280, self.utf8), (0x11E0, self.released), (0x418, self.destroy)]:
            address = self.alloc(16)
            self.wq(self.rq(0x9BA6B0) + offset, address)
            self.hook(address, f)
        self.hook_funcs[0x417560] = self.save_name

    def input_text(self, token):
        return self.gstrings[token]

    def input_token(self, token):
        return token in self.gstrings

    def free_token(self, u):
        self.drop_gstring(u)

    def constructors(self):
        # Only the straight-line field initialization and storage copy.
        # Intervening Godot validation and heap allocation are not executed.
        regs = self.uc.context_save()
        try:
            for start, end, copy, limit in [
                (0x40F3AF, 0x40F3C7, 0x40F454, 0x40F465),
                (0x413EC5, 0x413EDD, 0x413F6D, 0x413F7E),
            ]:
                stack = self.alloc(160)
                self.wr(stack, b"\xaa" * 160)
                self.wr(self.fake_showcase, b"\xbb" * 32)
                for reg, x in [(SP, stack), (R14, 0xAABB), (AX, 0x2222), (DX, 0x3333)]:
                    self.uc.reg_write(reg, x)
                self.uc.emu_start(start, end, count=16)
                check(self.uc.reg_read(IP) == end, "constructor")
                self.uc.reg_write(AX, self.fake_showcase)
                self.uc.emu_start(copy, limit, count=16)
                check(self.uc.reg_read(IP) == limit, "constructor copy")
                check(self.rd(self.fake_showcase, 32) == pack(0xAABB, 0x2222, 0x3333, 0), "counter")
        finally:
            self.uc.context_restore(regs)

    def detach(self):
        self.hook_funcs.pop(0x3AB590)
        self.hook(0x4068F0, lambda u: 0)

        self.lazy = True
        self.scene = self.rq(0x9BA6B0) + 0x1368
        self.hook(0x8C68E0, self.tree_cache)
        self.hook(0x889F50, lambda u: 0)
        self.hook(0x887110, self.null_tree)
        self.hook_funcs[self.rq(0x9BA698)] = self.tree_error
        self.hook_funcs[self.rq(0x9BA870)] = self.unwrap_error

    def set_value(self, u):
        return plain(self, u, SI, DX)

    def enter(self, entry, *args):
        if entry == "edit":
            self.invoke("on_text_change", *args)
        else:
            self.run(dict(ready=READY, process=PROCESS, draw=DRAW)[entry])


class Rebuilt(Recording, Machine):
    read_string = Profile.read_string

    def __init__(self, path, gstrings=False):
        super().__init__(path)
        self.gstrings = gstrings
        self.reset()

        self.show = self.alloc(32)
        self.wr(self.show, pack(0, 0x2222, 0x3333, 0))
        self.loader = self.alloc(0x2A0)
        self.rc_inner = self.alloc(0xD0)
        for ptr in [self.loader, self.rc_inner]:
            self.wr(ptr, pack(2, 1, 0))
        self.root = self.alloc(0x1720)
        bias = 0x1500 if any(name == WRITER for _, name in self.symbols) else 0
        self.wr(self.root + bias + 0x1A0, pack(self.loader, self.rc_inner))
        self.borrow = self.alloc(64)
        self.tnames = {}
        for offset, value in enumerate(["player", *DEFAULTS, *DEFAULTS]):
            self.string(self.rc_inner + 24 + 24 * offset, value)

        self.ids = {
            n.replace("::player_showcase::node_class::", "::player_showcase::"): a
            for a, n in self.symbols
        }
        owner = "gw2_rebuild::player_showcase::PlayerShowcase"
        godot = "godot_core::gen::classes::"
        self.entries = {
            key: self.ids["<" + owner + " as " + godot + "control::re_export::IControl>::" + key]
            for key in ["ready", "draw", "process"]
        }
        self.entries["edit"] = self.ids["<" + owner + ">::on_text_change"]

        def hook(addr, callback):
            if addr not in self.hooks:
                self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=addr, end=addr)
            self.hooks[addr] = callback

        def install(suffix, callback):
            pcs = {pc for pc, n in self.symbols if n.endswith(suffix)}
            check(pcs, ("missing", suffix))
            for pc in pcs:
                hook(pc, callback)

        def returns(u):
            return 0

        install("::InitTracker>::assert_constructed", returns)
        install("::Control>>::from_obj_sys_weak", self.base_handle)
        # Only the legacy path calls this method. Some players omit it entirely.
        if any(name.endswith("::Node>::is_inside_tree") for _, name in self.symbols):
            install("::Node>::is_inside_tree", self.inside)
        for cls in ["Control", "LineEdit", "Node"]:
            install("::" + cls + ">>::check_rtti", returns)
        install("::Texture2D>>::check_rtti", self.check_clone)
        # The 477501f bindings check RefCounted on both clone and drop.
        refs = {pc for pc, n in self.symbols if n.endswith("::RefCounted>>::check_rtti")}
        self.has_upcast = bool(refs)
        for pc in refs:
            hook(pc, self.check_ref)
        node = "::owned_cast::<" + godot + "node::re_export::Node>"
        install("::Control>>" + node, self.node_cast)
        for name, addr in self.ids.items():
            if name.endswith("::cast::<" + owner + ">"):
                hook(addr, self.downcast)
            elif name.endswith(owner + ">>" + node):
                hook(addr, self.alias_node)
            elif name.startswith(
                "<godot_core::builtin::callable::Callable>::from_object_method::<"
            ) and (name.endswith((owner + ", &str>", "::Control, &str>"))):
                hook(addr, self.method)
        install(
            "::GraphwarNodes>::get_node_by_name::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>",
            self.root_search,
        )
        install(
            "::GraphwarNodes>::get_node_by_name::<" + godot + "line_edit::re_export::LineEdit>",
            self.edit_search,
        )
        install("::GraphwarRootNode>>::bind", self.bind)
        success = 3 if rustc_196(path) else 0xFFFFFFFF
        install("::BorrowState>::decrement_shared", lambda u: self.wr(u.reg_read(DI), pack(success)))
        if gstrings:
            install("::GString as core::convert::From<&str>>::from", self.gstring)
            install("::LineEdit>::set_text::<&godot_core::builtin::strings::gstring::GString>", self.set_edit)
        else:
            install("::LineEdit>::set_text::<&str>", self.set_edit)
        install("::Object>::connect::<&str>", self.signal)
        install("::CanvasItem>::is_visible_in_tree", self.shown)
        install("::CanvasItem>::queue_redraw", self.queued)
        install("::Control>::get_size", self.size)
        install("::CanvasItem>::draw_texture_rect_full", self.paint)
        install("::RefCounted>::init_ref", self.clone)
        install("::RefCounted>::unreference", self.unref)
        hook(
            self.ids["<" + owner + " as godot_core::obj::traits::WithBaseField>::base_mut"],
            lambda u: self.wr(u.reg_read(DI), bytes(40)),
        )
        for method in ("draw", "process"):
            hook(self.base_guard_drop(self.entries[method]), returns)
        install("::GString as core::fmt::Display>::fmt", self.convert)
        install(
            (
                "::GraphwarPlayerConfig>::save::<gw2_rebuild::graphwar_player_config::godot_host::GodotPlayerConfigFile>",
                "::GraphwarPlayerConfig>::save::<gw2_rebuild::_scaffold::player_config_file::godot_host::GodotPlayerConfigFile>",
            ),
            self.save_name,
        )
        install("::BindingStorage>::ensure_main_thread", returns)
        self.install = install
        self.hash = self.sites(
            "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&str>"
        )[0]
        storage = self.pick("::BindingStorage>::storage::BINDING")

        # After inlining Callable::from_object_method, intercept the same
        # method name through the StringName argument and ptr constructor.
        def argument(u):
            self.handler = plain(self, u, SI, DX)
            self.wr(u.reg_read(DI), pack(0, 0xC411))

        def callable_from(u):
            check(self.rq(self.rq(u.reg_read(SI) + 8)) == 0xC411)
            self.record("method", self.handler)
            self.wr(u.reg_read(DI), pack(0xEEEE, 0))

        install("::AsArg<godot_core::builtin::strings::string_name::StringName>>::into_arg", argument)
        self.layout = linux_player_layout(self, path, storage)
        self.wr(storage + self.layout.live, b"\x01")
        self.hook = hook
        for offset, f in [
            (0x280, self.utf8),
            (0x11E0, self.released),
            (0xB08, callable_from),
            (0xB10, returns),
            (0x1228, returns),
            (0x418, self.destroy),
        ]:
            addr = self.alloc(16)
            self.wr(storage + offset, pack(addr))
            hook(addr, f)

    def detach(self):
        self.detached = True
        entry = self.pick(
            "::GraphwarNodes>::get_node_by_name::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>"
        )
        self.hooks.pop(entry)
        self.scene = self.layout.table("scene")
        self.lazy = self.layout.mode == "lazy"
        if self.lazy:
            self.wr(self.scene, pack(1, 0))
            sites = {
                pc
                for pc, name in self.symbols
                if "::lazy_keys::ClassMethodKey," in name and name.endswith(">::rustc_entry")
            }
            check(sites, "missing lazy class method cache")
            for pc in sites:
                self.hook(pc, self.tree_cache)
        else:
            table = self.alloc(0x14000)
            self.wr(self.layout.eager_ptr_slot("scene"), pack(table))
            self.wr(table + 0x12630, pack(GET_TREE))
        self.install(
            "godot_core::meta::signature::finish_ptrcall::<core::option::Option<godot_core::obj::gd::Gd<godot_core::gen::classes::scene_tree::re_export::SceneTree>>>",
            self.null_tree,
        )
        self.install("core::panicking::panic_fmt", self.tree_error)
        self.install("core::option::unwrap_failed", self.unwrap_error)

    def wr(self, ptr, value):
        super().wr(ptr, bytes(value))

    def string(self, ptr, value):
        data = value.encode()
        raw = self.new(len(data), 1) if data else 1
        if data:
            self.wr(raw, data)
        self.wr(ptr, pack(len(data), raw, len(data)))

    def input_text(self, token):
        check(self.input_token(token), "bad input string")
        return self.edit

    def input_token(self, token):
        return token == 0xF0

    def free_token(self, u):
        return None

    def convert(self, u):
        self.record("fmt")
        check(self.rq(u.reg_read(DI)) == 0xF0, "bad input string")
        self.string(self.rq(u.reg_read(SI)), self.edit)
        return 0

    def last_counter(self):
        return self.u32(self.show + 24)

    def invoke_sparse(self, func, *args):
        check(func == 0x47DAA0, "unexpected helper")
        return self.invoke(self.hash, *args)

    def inside(self, u):
        self.record("inside")
        return int(not self.detached)

    def downcast(self, u):
        self.record("to_gd")
        self.wr(u.reg_read(DI), pack(u.reg_read(SI), u.reg_read(DX), 0xABCD))

    def alias_node(self, u):
        self.record("alias")
        self.wr(u.reg_read(DI), pack(0, 0x2222, 0x3333))

    def bind(self, u):
        u.reg_write(DX, self.root)
        return self.borrow

    def gstring(self, u):
        self.buffer = plain(self, u, DI, SI)
        return 0xEE

    def set_value(self, u):
        if not self.gstrings:
            return plain(self, u, SI, DX)
        check(self.rq(u.reg_read(SI)) == 0xEE, "bad text input")
        return self.buffer

    def enter(self, entry, *args):
        if entry == "edit":
            (self.edit,) = args
            self.invoke(self.entries[entry], self.show, 0xF0)
        else:
            self.invoke(self.entries[entry], self.show)


def validate(m, previous=False, verbose=False):
    # The previous implementation differed in receiver acquisition and GString lifetimes.
    # Force both the old and the expected new traces; do not discard extra events.
    base = ("base",)
    node = ("node",)
    query = [base, node]
    root = (query if not previous else [base, ("inside",), *query]) + [("root",)]
    groups = {}

    def run(entry, want, *args):
        got = m.run_case(entry, *args)
        if verbose:
            print(entry, got)
        check(got == want, (entry, got, want))
        groups[entry] = groups.get(entry, 0) + 1

    def ready(n, text):
        first = [("to_gd",), ("alias",)] if previous else query
        second = [] if previous else query
        method = [("to_gd",)] if previous else [base]
        run(
            "ready",
            [
                *root,
                *first,
                ("lookup", n),
                ("text", n, text),
                *second,
                ("lookup", n + 1),
                *method,
                ("method", "on_text_change"),
                ("signal", n + 1, "text_changed"),
            ],
        )

    def process(current=None, visible=True):
        m.visible = visible
        want = [base, ("visible", visible)]
        if visible:
            want += root
            if current is not None:
                want.append(("redraw", *current))
        run("process", want)

    def draw(mask, names, final=None):
        m.final_unref = final
        layers = [s for i, s in enumerate(names) if (mask >> i) & 1]
        want = [*root, *(("clone", s) for s in layers), base, ("size", *m.size_bits)]
        for layer in layers:
            want.extend([("paint", layer), ("unref", layer)])
            if layer == final:
                want.append(("destroy", layer))
        run("draw", want)

    check(m.counter() == m.last_counter() == 0, "initial counters")
    ready(1, "player")
    process()
    for i, s in enumerate(["", "玩家 Ω", "玩家 Ω"]):
        if previous:
            events = [("fmt",), ("save", s, i), ("drop_text", i + 1, 2, False)]
        else:
            length = len(s.encode())
            events = [
                ("utf8", "length", length),
                ("utf8", "copy", length),
                ("drop_text", i, 3, True),
                ("save", s, i),
            ]
        run("edit", [*root, *events], s)
        check(m.counter() == i + 1, "counter increment")
        process(visible=False)
        check(m.last_counter() == i, "hidden update")
        process((i, i + 1))
        process()
    m.connect_result = 31
    ready(3, "玩家 Ω")
    m.increment = 1
    m.change(0xFFFFFFFF)
    process((3, 0xFFFFFFFF))
    check(m.last_counter() == 0xFFFFFFFF and m.counter() == 0, "snapshot before callback")
    process((0xFFFFFFFF, 0))
    process()

    # All masks, a repeated draw, a fractional non-square rectangle, a zero
    # rectangle, and a synthetic negative width. Check raw f32 bits.
    for mask in range(8):
        m.load_tables(mask)
        for size in [
            (0x43800000, 0x43000000),
            (0x43014000, 0x40C80000),
            (0, 0),
            (0xC0100000, 0x3F800000),
        ]:
            m.size_bits = size
            draw(mask, DEFAULTS)
    m.size_bits = (0x43800000, 0x43000000)
    # Simulate the unref==true branch. Not expected when a loader owns these textures.
    for name in DEFAULTS:
        draw(7, DEFAULTS, name)
    # Alter only the selected names. Saved slots and change_counter remain as before.
    for i, mask in [(1, 5), (0, 4), (2, 0)]:
        m.string(m.rc_inner + 24 + (4 + i) * 24, "缺层 Ω")
        m.final_unref = None
        draw(mask, DEFAULTS)
    m.detach()
    process(visible=False)
    # Invoke methods directly to isolate the error path. A visible detached
    # process call below is deliberately synthetic.
    m.visible = True
    for method, args in [("ready", ()), ("edit", ("probe",)), ("draw", ()), ("process", ())]:
        try:
            m.run_case(method, *args)
        except PanicBeforeReturn as error:
            want = [base, ("visible", True)] if method == "process" else []
            if previous:
                want.extend([base, ("inside",)])
                if method == "ready":
                    want.extend([("to_gd",), ("alias",)])
            else:
                want.extend([base, node, ("get_tree", None)])
            if verbose:
                print(method, m.trace_row, error)
            check(m.trace_row == want, (method, m.trace_row, want))
            check(str(error) == ("no_root" if previous else "no_tree"), str(error))
        else:
            raise AssertionError((method, "unexpected return"))
    print(groups, "detached errors 4", "legacy guard" if previous else "direct get_tree")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--trace", action="store_true")
    p.add_argument("--player", type=Path)
    p.add_argument("--previous", type=Path)
    p.add_argument("--previous-gstrings", type=Path)
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    m = Original()
    m.constructors()
    validate(m, verbose=args.trace)
    del m
    gc.collect()
    for path, previous, gstrings in (
        (args.previous, True, True),
        (args.previous_gstrings, False, True),
        (args.player, False, False),
    ):
        if path:
            validate(Rebuilt(path, gstrings), previous, args.trace)


if __name__ == "__main__":
    main()
