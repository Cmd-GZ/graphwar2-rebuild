#!/usr/bin/env python3
"""Exercise real pressed and long-press dispatch through both managers.

Python substitutes the Godot ABI, the mpsc send and the client fire sink,
leaving the root closures, backend, editor and subscription bodies in guest code.
The upstream tree builder contains assertions; keep these active.
"""

import argparse
import hashlib
import json
import re
import struct
from collections import Counter
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from button_subscription import Original, Player, q, eq, MUT
from linux_oracle import ROOT, _require as check
from player_machine import DI, SI, DX, CX, R8, R9, IP, SP

if not __debug__:
    raise RuntimeError("run without -O: guest setup uses assertions")

OLD = "20669af2f361a0c0d38b20863ac561893c1c38b0505d5129b4fc60fcac884827"
HIGH = 1 << 63
ALL = set(range(1, 8))
PANICS = {"←": (253, 0x960328), "→": (145, 0x960340), "⌫": (97, 0x960448), "⌦": (198, 0x960460)}
READY = "GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::ready::{closure#"
TOKEN = 0xC001
TOKEN_INSERT = 0xC002
IGNORE = (
    "ask_exit_play",
    "exit_play",
    "play_pause",
    "save_clip",
    "save_screenshot",
    "toggle_view_functions",
    "toggle_names",
    "toggle_chat",
    "toggle_mute",
    "⏮︎",
    "⏭",
)
EDIT = ("C", "⌫", "⌦", "←", "→", "⇤", "⇥")
L = "godot_core::builtin::strings::gstring::GString"


class InvalidCaret(Exception):
    pass


class Dispatch:
    """Measure the lifetime of a press, including temporary strings and guard scopes."""

    def __init__(self, path=None):
        self.original = path is None
        self.player = path
        self.nodes = {}
        vm = self.vm = Original(ALL) if self.original else Player(path)
        if path:
            vm.setup(ALL)
        vm.owner_check(ALL, False)
        self.aux = []
        self.moves = Counter()
        self.refs_changed = []
        self.freed = {}
        self.heads = set()
        self.dispatch_sites = {}
        self.substr_sites = {}
        self.inline_insert = False
        self.insert_stage = None
        self.line_handle = 1
        if self.original:
            # Replace the sink and method traces installed for original-only tests.
            vm.traces.clear()
            self.backend, self.editor = vm.backend, vm.editor
            self.sender = vm.rq(vm.general + 48)
            self.press = 0x4EF560
            self.process = 0x4E42A0
            self.fire_cb = 0x3A5620
            self.channel_cb = 0x3A5660
            self.back = 0x514A10
            self.end = 0x514B40
            self.release = vm.rq(0x9BA5A0)
            self.insert = 0x3ECF80
            self.api = "str"
            table = vm.rq(0x9BA6B0)
        else:
            # Supply button_root's real callbacks rather than deleting the terminal call.
            self.press = vm.pick("::GraphwarButton>::pressed")
            self.process = vm.pick("::IButton>::process")
            self.channel_cb = vm.pick(READY + "2}")
            self.fire_cb = vm.pick(READY + "3}")
            self.back = vm.pick("::GraphwarBackend>::button_pressed")
            self.end = min(pc for pc, _ in vm.symbols if pc > self.back)
            self.release = vm.one("__rustc::__rust_dealloc")
            self.backend, self.editor = vm.alloc(632), vm.alloc(128)
            vm.wr(self.backend, q(8, 1, 0))
            vm.wr(self.editor + 0x40, q(1, 2, 3))
            self.sender = vm.alloc(16)
            vm.wr(self.sender, q(1, 0xFACE))
            for owner, entry, env in (
                (vm.general, self.channel_cb, self.sender),
                (vm.keypad, self.fire_cb, vm.alloc(8)),
            ):
                if owner == vm.keypad:
                    vm.wq(env, self.backend)
                vt = vm.alloc(40)
                vm.wq(vt + 32, entry)
                vm.wr(owner + 48, q(env, vt))
            table = vm.pick("::BindingStorage>::storage::BINDING")
            # Check the actual specialization of insert_text_at_caret.
            hits = [
                (pc, name) for pc, name in vm.symbols if "::LineEdit>::insert_text_at_caret::<" in name
            ]
            if hits:
                ((self.insert, name),) = hits
                self.api = "str" if name.endswith("::<&str>") else "GString"
                if self.api == "GString":
                    check(name.endswith("::<&" + L + ">"), name)
                    vm.hook("::GString as core::convert::From<&str>>::from", self.to_gstring)
            else:
                self.trace_inline_insert(table)
            vm.hook("::InitTracker>::assert_constructed", lambda u: 0)
            vm.hook("::LineEdit>>::from_obj_sys_weak", lambda u: u.reg_write(DX, 3) or 2)
            for addr in vm.sites(
                "<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::line_edit::re_export::LineEdit>>::check_rtti"
            ):
                vm.hook(addr, lambda u: 0)
            method = vm.pick("::GraphwarFunctionInput>::move_caret_right")
            vm.hook(vm.base_guard_drop(method), self.base_end)
            vm.hook("::Variant as core::ops::drop::Drop>::drop", self.variant)
            # Restore the allocator, which no longer needs to trace setup.
            vm.hook("__rustc::__rust_alloc", vm.alloc_impl)

        # Learn the compiler's None representation from a real release, with no animation.
        vm.invoke(0x4EF6A0 if self.original else vm.pick("::GraphwarButton>::button_up"), vm.button[7])
        self.none = vm.u32(vm.button[7] + 0x68)
        check(self.none in (1_000_000_000, 0xFFFFFFFF), self.none)
        self.stores = Counter()
        self.writes = []
        for button in vm.button.values():
            vm.uc.hook_add(UC_HOOK_MEM_WRITE, self.track_time, begin=button + 0x68, end=button + 0x6B)
        self.owners = [vm.general, vm.keypad, self.backend]
        for owner in self.owners:
            vm.uc.hook_add(UC_HOOK_MEM_WRITE, self.track_rc, begin=owner, end=owner + 15)
        for n, owner, env, vt in vm.routes:
            body = vm.rq(vt + 32)
            self.nodes[vm.button[n], owner] = env
            if n == 7:
                self.heads.add(body)
                self.trace(body, lambda u, o=owner: self.enter(u, o))
                self.dispatch_sites["general" if owner == vm.general else "keypad"] = hex(body)
        eq(len(self.heads), 2)
        collect = "FromIterator<char>>::from_iter::<core::iter::adapters::take::Take<core::iter::adapters::skip::Skip<core::str::iter::Chars>>>"
        # Depending on inlining, the four callers retain either substr or String::from_iter.
        direct = "<gw2_rebuild::graphwar_function_input::GraphwarFunctionInput>::substr"
        self.direct_substr = not self.original and any(name == direct for _, name in vm.symbols)
        if self.direct_substr:
            check(not any(name.endswith(collect) for _, name in vm.symbols), "two substring ABIs")
            self.trace(vm.one(direct), self.substr)
        else:
            self.trace(0x3E90F0 if self.original else vm.pick(collect), self.substr)
        self.trace(self.back, self.backend_entry)
        self.trace(self.channel_cb, lambda u: self.terminal(u, 0))
        self.trace(self.fire_cb, lambda u: self.terminal(u, 1))
        self.trace(
            0x91E260 if self.original else vm.pick("::String as core::clone::Clone>::clone"), self.clone
        )
        send = 0x3F3890 if self.original else vm.pick("::mpmc::Sender<alloc::string::String>>::send")
        self.sender_ok = self.sender_tag(send)
        vm.uc.ctl_flush_tb()
        vm.hook(send, self.send)
        self.hook(0x516510, "::GraphwarGameClient>::fire_function", self.fire)
        self.hook(0x409B30, "::GraphwarFunctionInput>>::bind_mut", self.input_begin)
        self.hook(0x8CA920, "::BorrowState>::decrement_mut", self.input_end)
        self.hook(0x89D700, "<" + L + " as core::fmt::Display>::fmt", self.display)
        self.hook(0x8999F0, "::GString>::is_empty", self.empty)
        self.hook(0x8B8560, "::LineEdit>::get_caret_column", self.getcol)
        self.hook(0x8B8D30, "::LineEdit>::get_text", self.text)
        self.hook(0x8B8830, "::LineEdit>::set_caret_column", self.setcol)
        self.hook(
            0x4DDB40,
            "::GraphwarFunctionInput as godot_core::obj::traits::WithBaseField>::base_mut",
            self.base_begin,
        )
        self.hook(0x39FE10, "::Object>::call_deferred::<&str>", self.defer)
        self.hook(0x925430, "core::result::unwrap_failed", self.panic)
        if not self.inline_insert:
            vm.hook(self.insert, self.entry_insert)
        if self.original:
            vm.hook(0x47FB90, self.base_end)
            vm.hook(0x8AA2C0, self.variant)
        drop = vm.alloc(8)
        vm.wq(table + 0x11E0, drop)
        vm.hook(drop, self.drop_gstring)
        if self.original:
            self.trace(self.release, self.dealloc)
        else:
            dealloc = vm.hooks[self.release]
            vm.hook(self.release, lambda u: self.dealloc(u) or dealloc(u))

    def trace_inline_insert(self, table):
        """Keep the host, AsArg conversion, receiver validation and ptrcall pack in guest code."""
        vm = self.vm
        self.inline_insert = True
        self.api = "str"
        self.insert = vm.pick("::FunctionInputHost>::insert_text_at_caret")
        self.line_handle = vm.alloc(8)
        # Generated LineEdit::insert_text_at_caret uses scene method 372 (hash 83702148).
        scene = vm.alloc(0x11410)
        method = vm.alloc(8)
        vm.wq(vm.layout.eager_ptr_slot("scene"), scene)
        vm.wq(scene + 372 * 8, method)

        def check_text(u):
            ptr, n = u.reg_read(SI), u.reg_read(DX)
            eq((ptr, n), (self.expected, len(self.command)))
            eq(self.data(ptr, n), self.command)

        def host(u):
            eq((self.insert_stage, self.bound, self.base), (None, True, False))
            eq(u.reg_read(DI), self.editor)
            check_text(u)
            self.insert_stage = "host"

        def into_arg(u):
            eq((self.insert_stage, self.base), ("host", True))
            check_text(u)
            self.insert_stage = "arg"
            self.arg_out = u.reg_read(DI)

        def utf8(u):
            eq((self.insert_stage, u.reg_read(DI)), ("arg", self.arg_out + 8))
            check_text(u)
            # A stale argument from an earlier insertion must not compare equal.
            self.insert_token = vm.alloc(8)
            vm.wq(u.reg_read(DI), self.insert_token)
            self.insert_stage = "utf8"
            return 0

        def ptrcall(u):
            eq(self.insert_stage, "utf8")
            eq((u.reg_read(DI), u.reg_read(SI)), (method, self.line_handle))
            self.insert_temp = vm.rq(u.reg_read(DX))
            eq(vm.rd(self.insert_temp - 8, 16), q(0, self.insert_token))
            self.insert_stage = "ptrcall"
            self.record_insert()

        self.trace(self.insert, host)
        as_arg = "<&str as godot_core::meta::args::as_arg::AsArg<" + L + ">>::into_arg"
        self.trace(vm.one(as_arg), into_arg)
        for offset, callback in ((0x250, utf8), (0x410, ptrcall)):
            addr = vm.alloc(8)
            vm.wq(table + offset, addr)
            vm.hook(addr, callback)

    def track_time(self, u, access, addr, size, value, *_):
        eq((addr, size, value), (self.active + 0x68, 4, self.none))
        self.stores[hex(u.reg_read(IP))] += 1
        self.writes.append(self.frame)

    def track_rc(self, u, access, addr, size, value, *_):
        self.refs_changed.append((u.reg_read(IP), addr, size, value))

    def hook(self, pc, suffix, fn):
        self.vm.hook(pc if self.original else suffix, fn)

    def trace(self, pc, fn):
        if self.original:
            self.vm.trace(pc, lambda u, _: fn(u))
        else:
            self.vm.uc.hook_add(UC_HOOK_CODE, lambda u, *_: fn(u), begin=pc, end=pc)

    def log(self, name, *values):
        vm = self.vm
        states = tuple(vm.rq(o + 16) for o in self.owners)
        check(all(s in (0, MUT) for s in states), states)
        rc = tuple((vm.rq(o), vm.rq(o + 8)) for o in self.owners)
        eq(rc, self.rc)
        self.ops.append((name, *values, tuple(map(bool, states)), self.bound, self.base))
        self.moves[name] += 1

    def fresh(self, data, label):
        n = len(data)
        if not n:
            return q(0, 1, 0)
        vm = self.vm
        p = vm.alloc(n) if self.original else vm.new(n, 1)
        vm.wr(p, data)
        self.tmp[p] = (label, n)
        return q(n, p, n)

    def data(self, p, n):
        check(0 <= n < 65536, n)
        return self.vm.rd(p, n) if n else b""

    def allocstr(self, p):
        vm = self.vm
        n, v, z = struct.unpack("<3Q", vm.rd(p, 24))
        eq(n, z)
        return (v, self.data(v, z))

    def empty(self, u):
        eq(u.reg_read(DI), self.active + 0x90)
        self.log("empty")
        return int(not self.command)

    def display(self, u):
        vm = self.vm
        source, dest = u.reg_read(DI), vm.rq(u.reg_read(SI))
        eq(vm.rd(dest, 24), q(0, 1, 0))
        if source == self.active + self.offset:
            eq(self.expected, None)
            label = "command"
            value = self.command
            self.log("fmt", self.offset)
        else:
            eq(vm.rq(source), TOKEN)
            label = "text"
            value = self.raw
            self.log("fmt-text")
        vm.wr(dest, self.fresh(value, label))
        if label == "command":
            self.expected = vm.rq(dest + 8)
        else:
            self.text_ptr = vm.rq(dest + 8)
        return 0

    def enter(self, u, owner):
        env = self.nodes[self.active, owner]
        eq((u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)), (env, self.expected, len(self.command)))
        eq(self.vm.rq(env), owner)
        eq(self.vm.u32(self.active + 0x68), self.when)
        self.log("general" if owner == self.vm.general else "keypad", self.command)

    def terminal(self, u, i):
        eq(u.reg_read(DI), self.vm.rq(self.owners[i] + 48))
        eq((u.reg_read(SI), u.reg_read(DX)), (self.expected, len(self.command)))
        self.log("fire-closure" if i else "send-closure")

    def sender_tag(self, entry):
        """Read Ok from a real send on an isolated, initially empty list channel."""
        vm = self.vm
        channel = (vm.alloc(0x300) + 127) & -128
        vm.wr(channel + 0x180, q(1, 1))
        tx, arg, data, out = vm.alloc(16), vm.alloc(24), vm.alloc(4), vm.alloc(24)
        vm.wr(tx, q(1, channel))
        vm.wr(data, b"fire")
        vm.wr(arg, q(4, data, 4))
        limit = {"max_steps": 100_000} if self.original else {"timeout_us": 1_000_000}
        eq(vm.invoke(entry, out, tx, arg, **limit), out)
        block = vm.rq(channel + 8)
        check(block and block == vm.rq(channel + 0x88), "send did not publish a block")
        eq(vm.rd(block, 32), q(4, data, 4, 1))
        eq(vm.rd(data, 4), b"fire")
        tag = vm.rq(out)
        check(tag in (HIGH, MUT), ("unknown send result", hex(tag)))
        if self.original:
            eq(tag, HIGH)
        return tag

    def send(self, u):
        vm = self.vm
        eq(u.reg_read(SI), self.sender)
        ptr, raw = self.allocstr(u.reg_read(DX))
        eq(raw, self.command)
        if raw:
            check(ptr != self.expected and ptr not in self.tmp)
            self.channel = ptr
        else:
            self.expected = None
        self.log("send", raw)
        vm.wq(u.reg_read(DI), self.sender_ok)
        return u.reg_read(DI)

    def backend_entry(self, u):
        if u.reg_read(DI) == self.backend + 24:
            self.aux.append("direct")
            pair = (u.reg_read(SI), u.reg_read(DX))
        else:
            eq(u.reg_read(SI), self.backend + 24)
            self.aux.append("sret")
            pair = (u.reg_read(DX), u.reg_read(CX))
        eq(pair, (self.expected, 4))
        eq(self.command, b"fire")
        self.log("backend")

    def clone(self, u):
        eq(u.reg_read(SI), self.backend + 24 + 0xE0)
        self.clone_slot = u.reg_read(DI)
        self.log("clone")

    def fire(self, u):
        eq(u.reg_read(DI), self.backend + 24 + 0x1E0)
        data = self.data(u.reg_read(SI), u.reg_read(DX))
        eq(data, self.raw)
        eq((u.reg_read(SI), data), self.allocstr(self.clone_slot))
        if data:
            check(u.reg_read(SI) != self.raw_ptr)
        self.fired = u.reg_read(SI)
        self.log("client", data)
        return 1

    def substr(self, u):
        vm = self.vm
        if self.direct_substr:
            start, size, skip, take = (u.reg_read(reg) for reg in (SI, DX, CX, R8))
        else:
            start, stop, skip, take = struct.unpack("<4Q", vm.rd(u.reg_read(SI), 32))
            size = stop - start
        eq(self.data(start, size), self.raw)
        eq(start, self.text_ptr)
        check(2 <= take <= 5, take)
        edge = (self.command.decode(), take)
        ret = vm.rq(u.reg_read(SP))
        self.substr_sites.setdefault(edge, set()).add(ret)
        value = self.raw.decode()[skip : skip + take].encode()
        if value:
            check(not self.substrings, self.substrings)
            self.substrings.append(value)
        self.log("candidate", skip, take)

    def dealloc(self, u):
        vm = self.vm
        p = u.reg_read(DI)
        ret = vm.rq(u.reg_read(SP))
        check(p != self.channel, "sender freed its owned argument")
        if self.clone_slot and (self.fired == p or self.vm.rq(self.clone_slot + 8) == p):
            eq(self.data(p, u.reg_read(SI)), self.raw)
            scope = "backend" if self.back <= ret < self.end else "caller"
            self.aux.append(scope)
            self.freed[(scope, self.present)] = hex(ret)
            self.log("free-clone")
            self.clone_slot = None
        elif p in self.tmp:
            label, n = self.tmp.pop(p)
            eq((u.reg_read(SI), u.reg_read(DX)), (n, 1))
            self.log("free-" + label)
            if label == "command":
                eq(p, self.expected)
                self.expected = None
        else:
            check(self.substrings, (hex(ret), self.ops[-2:]))
            piece = self.substrings.pop()
            check(len(piece) <= u.reg_read(SI), piece)
            eq(u.reg_read(DX), 1)
            eq(self.data(p, len(piece)), piece)
            self.log("free-substr", piece)

    def input_begin(self, u):
        vm = self.vm
        eq(u.reg_read(SI), vm.keypad + 64)
        eq(vm.rd(u.reg_read(SI), 24), vm.input)
        eq(self.bound, False)
        self.bound = True
        self.log("bind")
        vm.wr(u.reg_read(DI), q(vm.guard, self.editor, 42))

    def input_end(self, u):
        vm = self.vm
        eq((u.reg_read(SI), self.bound, self.base), (vm.guard + 16, True, False))
        self.log("unbind")
        self.bound = False
        vm.wq(u.reg_read(DI), 3 if self.original else vm.release_tag)

    def getcol(self, u):
        self.log("getcol", self.col)
        return self.col & 0xFFFFFFFF

    def setcol(self, u):
        self.log("setcol", u.reg_read(SI) & 0xFFFFFFFF)

    def text(self, u):
        self.log("text")
        return TOKEN

    def drop_gstring(self, u):
        token = self.vm.rq(u.reg_read(DI))
        if self.inline_insert and self.insert_stage == "ptrcall":
            eq((self.base, u.reg_read(DI), token), (True, self.insert_temp, self.insert_token))
            self.insert_stage = None
            return
        if token == TOKEN_INSERT:
            self.aux.append("free-gstring")
            return
        eq(token, TOKEN)
        self.log("drop-text")

    def base_begin(self, u):
        eq((u.reg_read(SI), self.base, self.bound), (self.editor, False, True))
        self.guard = u.reg_read(DI)
        self.base = True
        self.log("base")
        self.vm.wr(self.guard, q(0, 0, 0, self.line_handle, 2))

    def base_end(self, u):
        eq(self.insert_stage, None)
        eq((u.reg_read(DI), self.base), (self.guard, True))
        self.log("unbase")
        self.base = False

    def variant(self, u):
        eq(self.variant_ptr, u.reg_read(DI))
        self.variant_ptr = None
        self.log("drop-variant")

    def check_receiver(self, ptr):
        eq((self.bound, self.base), (True, True))
        eq(ptr, self.guard + 24)
        eq(self.vm.rd(ptr, 16), q(self.line_handle, 2))

    def defer(self, u):
        self.check_receiver(u.reg_read(SI))
        self.variant_ptr = u.reg_read(DI)
        eq((u.reg_read(R8), u.reg_read(R9)), (8, 0))
        self.log("defer", self.data(u.reg_read(DX), u.reg_read(CX)))

    def to_gstring(self, u):
        eq((u.reg_read(DI), u.reg_read(SI)), (self.expected, len(self.command)))
        self.aux.append("convert")
        return TOKEN_INSERT

    def entry_insert(self, u):
        self.check_receiver(u.reg_read(DI))
        if self.api == "str":
            eq((u.reg_read(SI), u.reg_read(DX)), (self.expected, len(self.command)))
            eq(self.data(u.reg_read(SI), u.reg_read(DX)), self.command)
        else:
            eq(self.vm.rq(u.reg_read(SI)), TOKEN_INSERT)
        self.record_insert()

    def record_insert(self):
        self.aux.append("insert-" + self.api)
        self.log("insert", self.command)
        if not self.command:
            self.expected = None

    def panic(self, u):
        vm = self.vm
        msg = self.data(u.reg_read(DI), u.reg_read(SI))
        ptr = u.reg_read(R8)
        src = self.data(vm.rq(ptr), vm.rq(ptr + 8)).decode()
        loc = (src, vm.u32(ptr + 16), vm.u32(ptr + 20))
        eq(msg, b"called `Result::unwrap()` on an `Err` value")
        if self.original:
            line, pin = PANICS[self.command.decode()] if self.col < 0 else (189, 0x960358)
            eq(ptr, pin)
            eq(loc, ("src/graphwar_function_input.rs", line, 63 if self.col < 0 else 74))
        else:
            eq(src, "src/graphwar_function_input.rs")
        self.log("unwrap", loc)
        raise InvalidCaret(loc)

    def run(self, key, raw="πsqrt(sin(x)", col=6, node=7, hold=False, present=True):
        vm = self.vm
        self.ops = []
        self.refs_changed.clear()
        self.aux = []
        self.active = vm.button[node]
        self.node = node
        self.command = key.encode()
        self.raw = raw.encode()
        self.offset = 0x90 if hold else 0x88
        self.col = col
        self.bound = self.base = False
        self.tmp = {}
        self.substrings = []
        self.text_ptr = None
        self.expected = self.clone_slot = self.channel = self.variant_ptr = self.fired = None
        self.when = self.none if hold and key else 7
        self.writes.clear()
        self.frame = 1
        self.present = present
        self.rc = tuple((vm.rq(o), vm.rq(o + 8)) for o in self.owners)
        self.raw_ptr = vm.alloc(max(1, len(self.raw))) if self.raw else 1
        if self.raw:
            vm.wr(self.raw_ptr, self.raw)
        vm.wr(self.backend + 24 + 0xE0, q(len(self.raw), self.raw_ptr, len(self.raw)))
        vm.wq(self.backend + 24 + 0x1E0, 0xBEEF if present else 0)
        vm.wr(self.active + 0x60, q(0, 7))
        try:
            vm.invoke(self.process if hold else self.press, self.active)
            if hold:
                self.frame = 2
                vm.invoke(self.process, self.active)
            eq(vm.u32(self.active + 0x68), self.when)
            eq(self.insert_stage, None)
            eq((self.bound, self.base, self.variant_ptr, self.tmp), (False, False, None, {}))
            eq([vm.rq(o + 16) for o in self.owners], [0, 0, 0])
            if self.channel:
                eq(self.data(self.channel, len(self.command)), self.command)
                if not self.original:
                    vm.discard(self.channel, len(self.command), 1)
            eq((self.expected, self.substrings), (None, []))
            eq(self.refs_changed, [])
        except InvalidCaret:
            raise
        except Exception:
            print(
                "failure",
                key,
                raw,
                col,
                node,
                hold,
                present,
                self.api,
                hex(vm.uc.reg_read(IP)),
                self.ops,
                self.aux,
            )
            raise
        return self.ops, self.aux


def rows():
    keys = set(IGNORE + EDIT + ("fire",))
    scene_keys = set(
        re.findall(
            r'^(?:long_press_)?input_text = "(.*)"$',
            (ROOT / "recovered-src/play_screen.tscn").read_text(),
            flags=re.M,
        )
    )
    eq(len(scene_keys), 48)
    keys.update(scene_keys)
    keys.update(
        (
            "",
            "Fire",
            "fiRe",
            "fiRE",
            "fire ",
            " π",
            "sin(x)",
            "切换",
            "βx",
            "👍🏽",
            "𝑥",
            "π",
            "▶",
            "⏭︎",
            "⏮",
            "⏮️",
            "⏭️",
            "⇥︎",
            "⊙",
            "𝑥²",
            "é",
            "é",
            "\0",
            "\r\n",
            "start_game",
        )
    )
    for key in (*IGNORE, *EDIT, "fire"):
        for i, c in enumerate(key):
            for repl in (chr(ord(c) ^ 1), ""):
                keys.add(key[:i] + repl + key[i + 1 :])
        keys.add(key + " ")
    for key in sorted(keys):
        for hold in (False, True):
            yield "key", key, "πsqrt(sin(x)", 6, 7, hold, True
    for node in (2, 4, 7):
        for has in (False, True):
            for raw in ("", "sin(x)", "π☃☀️"):
                for hold in (False, True):
                    yield "fire", "fire", raw, 0, node, hold, has
    for line in (ROOT / "fixtures/function_button_truth.jsonl").read_text().splitlines():
        row = json.loads(line)
        if row.get("node") != 7 or len(row["cases"]) != 4:
            continue
        for key in row["cases"]:
            yield "positions", key, row["text"], row["caret"], 7, False, True
    for value in (
        "sin(sqrt(cos(abs(tan(exp(ln(",
        "🐶😅🐌🚅⭐",
        "→→→✳",
        "x+y",
        "12πsqrt(x²)",
        "πln(π𝑥𝑦",
        "é  β",
        "𝕊⇥(",
        "é☆✴πn(",
        "π🙂lnx",
        "sin㊙️cos(x)",
        "ln(╳",
        "cos( 1y*π )",
    ):
        for col in range(len(value) + 1):
            for key in PANICS:
                yield "unicode", key, value, col, 7, False, True


def inspect_case(row, ops, aux, previous):
    key, raw, col, node, hold, present = row
    count = Counter(e[0] for e in ops)
    on = not (hold and not key)
    second = on and node in (4, 7)
    edit = second and key not in IGNORE and key != "fire"
    fire = second and key == "fire"
    insert = edit and key not in EDIT
    for name, expected in {
        "general": on,
        "send-closure": on,
        "send": on,
        "keypad": second,
        "fmt": int(on) + int(second),
        "empty": 2 if hold else 0,
        "free-command": int(bool(key)) * (int(on) + int(second)),
        "fire-closure": fire,
        "backend": fire,
        "clone": fire,
        "free-clone": fire and bool(raw),
        "client": fire and present,
        "bind": edit,
        "unbind": edit,
        "insert": insert,
        "getcol": edit and key in PANICS,
        "base": count["unbase"],
        "defer": count["drop-variant"],
    }.items():
        check(count[name] == expected, (name, key, node, hold, count[name], expected))
    for entry in ops:
        name = entry[0]
        guards, bound, base = entry[-3:]
        if name in ("send-closure", "send"):
            borrows = (True, False, False)
        elif name in ("backend", "clone", "client", "free-clone"):
            borrows = (False, True, True)
        elif name in ("empty", "fmt", "general", "keypad", "free-command"):
            borrows = (False, False, False)
        else:
            borrows = (False, True, False)
        eq(guards, borrows)
        eq(bound, borrows == (False, True, False) and name != "fire-closure")
        eq(base, name in ("base", "unbase", "insert", "defer", "drop-variant", "setcol"))
    if insert:
        eq(aux, ["convert", "insert-GString", "free-gstring"] if previous else ["insert-str"])
        # Insertion ends the first base borrow. Refresh uses a second one.
        eq(
            [e[:-3] for e in ops if e[-2]],
            [
                ("bind",),
                ("base",),
                ("insert", key.encode()),
                ("unbase",),
                ("base",),
                ("defer", b"force_update_cb"),
                ("drop-variant",),
                ("unbase",),
                ("unbind",),
            ],
        )
    elif fire:
        eq(
            aux,
            ["sret" if previous else "direct"]
            + (["caller" if previous and present else "backend"] if raw else []),
        )
    else:
        eq(aux, [])
    if not previous and count["drop-text"] and key in PANICS:
        names = [e[0] for e in ops]
        eq(names[names.index("fmt-text") + 1], "drop-text")
        if raw:
            eq(names[names.index("unbind") - 1], "free-text")


def old_scope(key, observed):
    """Old token_len helpers ended each string before calling LineEdit."""
    names = [e[0] for e in observed]
    if key not in PANICS or "drop-text" not in names:
        return observed
    # All candidate allocations are consumed before the first mutable LineEdit call.
    start, end = names.index("drop-text"), names.index("unbind")
    inside = observed[start:end]

    def rank(entry):
        return {"candidate": 0, "free-substr": 0, "free-text": 1, "drop-text": 2}.get(entry[0], 3)

    return observed[:start] + sorted(inside, key=rank) + observed[end:]


def crossed(machine):
    """Remove the host's strong owner. Eight real closure owners remain."""
    vm = machine.vm
    for owner, n in zip((vm.general, vm.keypad), (7, 3), strict=True):
        eq(vm.rd(owner, 24), q(n, 1, 0))
        vm.wq(owner, n - 1)
    for node in (2, 4, 7):
        for key in ("fire", "⏭", "⏮", "π"):
            yield (key, "sin(x)", 4, node, False, True)
    for _, owner, box, vt in vm.routes:
        n = vm.rq(owner)
        if n > 1:
            vm.invoke(vm.rq(vt), box)
            eq(vm.rd(owner, 24), q(n - 1, 1, 0))
    eq([vm.rq(owner) for owner in (vm.general, vm.keypad)], [1, 1])


def delete_at_end(path):
    """Check the column request before LineEdit clamps it and runs the deferred backspace."""
    machine = Dispatch(path)
    for raw, target in (
        ("1+x", None),
        ("π+x", 4),
        ("π+", 3),
        ("π", 2),
        ("", None),
        ("1+π", 4),
        ("1+", None),
        ("πsin(", 6),
        ("πsin", 5),
        ("πsi", 4),
        ("πs", 3),
        ("ππ", 3),
    ):
        row = ("⌦", raw, len(raw), 7, False, True)
        ops, aux = machine.run(*row)
        inspect_case(row, ops, aux, False)
        edits = [op[:-3] for op in ops if op[0] in ("setcol", "defer")]
        expected = [] if target is None else [("setcol", target), ("defer", b"delete_char_at_caret")]
        eq((raw, edits), (raw, expected))
    print("Delete at the end: column and deferred calls match")


def bad_carets(path, previous):
    # Stop at unwrap_failed. The ordinary editor isn't known to produce these columns.
    for key, col in [*((k, -1) for k in PANICS), ("→", 0x7FFF_FFFF)]:
        x = Dispatch(path)
        try:
            ops, _ = x.run(key, "abc", col)
        except InvalidCaret as exc:
            check(not previous, (key, "old library also rejected the fabricated column"))
            names = [op[0] for op in x.ops]
            eq(names[-1], "unwrap")
            if col < 0:
                eq(names[-2], "getcol")
                check("text" not in names)
            else:
                eq(names[-2], "base")
                check("setcol" not in names)
            print("synthetic", key, col, *exc.args[0])
        else:
            check(previous, (key, col, "expected a checked conversion"))
            seen = [e[:2] for e in ops if e[0] in ("setcol", "defer")]
            if col == -1:
                expected = {
                    "←": [("setcol", 0xFFFFFFFE)],
                    "→": [("setcol", 0)],
                    "⌫": [("defer", b"delete_char_at_caret")],
                    "⌦": [],
                }[key]
            else:
                expected = [("setcol", 0x80000000)]
            eq(seen, expected)
            print("synthetic", key, col, seen)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--player", type=Path)
    opts = parser.parse_args()
    jobs = [(None, False)]
    if opts.previous:
        eq(hashlib.sha256(opts.previous.read_bytes()).hexdigest(), OLD)
        jobs.append((opts.previous, True))
    if opts.player:
        jobs.append((opts.player, False))
    machines = [(Dispatch(path), previous) for path, previous in jobs]
    sizes = Counter()
    differences = Counter()
    freed = [Counter() for _ in machines]

    def compare(row, level):
        for i, (machine, previous) in enumerate(machines):
            ops, aux = machine.run(*row)
            inspect_case(row, ops, aux, previous)
            freed[i].update(op for op in aux if op in ("backend", "caller"))
            expected_writes = [1, 2] if previous else [1]
            eq(machine.writes, expected_writes if row[4] and row[0] else [])
            if not i:
                original = ops
                original_aux = aux
            if previous:
                if ops != original:
                    differences["scope"] += 1
                if aux != original_aux:
                    differences["ABI"] += 1
                eq(ops, old_scope(row[0], original))
            else:
                eq(ops, original)
                eq(aux, original_aux)
        sizes[level] += 1

    for level, *row in rows():
        compare(row, level)
    eq(sizes, Counter(key=648, positions=1116, unicode=468, fire=36))
    if opts.previous:
        eq(differences, Counter(scope=1511, ABI=635))
    for counts, (_, previous) in zip(freed, machines, strict=True):
        eq(counts, Counter(backend=8, caller=10) if previous else Counter(backend=18))
        print("release of nonempty copies", dict(counts))
    evidence = machines[0][0].moves
    eq(
        {
            k: evidence[k]
            for k in ("general", "keypad", "bind", "candidate", "insert", "clone", "client")
        },
        dict(general=2267, keypad=2255, bind=2207, candidate=2066, insert=609, clone=26, client=14),
    )
    print("normal", dict(sizes), sum(sizes.values()), "previous deltas", dict(differences))
    print("normal event counts", dict(machines[0][0].moves))
    for group in zip(*(crossed(machine) for machine, _ in machines), strict=True):
        check(len(set(group)) == 1)
        compare(group[0], "callbacks-only")
    eq(sizes["callbacks-only"], 12)
    for machine, previous in machines:
        sites = machine.substr_sites
        eq(set(sites), {(key, length) for key in PANICS for length in range(2, 6)})
        check(all(len(pcs) == 1 for pcs in sites.values()), sites)
        distinct = len(set().union(*sites.values()))
        eq(distinct, 8 if previous else 16)
        print("substring operations", len(sites), "distinct return addresses", distinct)
        eq(sum(machine.stores.values()), 682 if previous else 341)
        print("pressed_at None", hex(machine.none), "stores", dict(machine.stores))
    for machine, _ in machines:
        print(
            "pressed, process, ready #2, ready #3, backend, insert",
            "(host with inlined LineEdit)" if machine.inline_insert else "(LineEdit)",
            *[
                hex(pc)
                for pc in (
                    machine.press,
                    machine.process,
                    machine.channel_cb,
                    machine.fire_cb,
                    machine.back,
                    machine.insert,
                )
            ],
        )
        print(
            "subscriptions-only",
            sizes["callbacks-only"],
            "entries",
            machine.dispatch_sites,
            "clone release return addresses",
            machine.freed,
        )
    for path, previous in jobs:
        bad_carets(path, previous)
        if not previous:
            delete_at_end(path)


if __name__ == "__main__":
    main()
