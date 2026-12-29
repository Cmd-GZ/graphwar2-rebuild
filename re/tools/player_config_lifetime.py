#!/usr/bin/env python3
"""Check player.config ownership and buffer growth in Linux x86-64 machine code.

Unicorn runs new (standalone or inlined into root init), load and save.
FileAccess, GString conversion, environment lookup and allocation are synthetic.
No user data or Godot needed.
Compare the first new/save step in the existing fixture and targeted cases.
--previous checks the older allocation and file-release order. --before-ffi
checks the later build that still passed borrowed GStrings to gdext. --player
checks the current optimized build, including every surviving save instance.
"""
import argparse
import hashlib
import json
import struct
from itertools import zip_longest
from pathlib import Path

from campaign_guest import CampaignGuest, values, words
from gdext_layout import linux_player_layout
from gdext_symbols import profile_saves
from linux_oracle import ROOT, SHA256
from linux_oracle import _require as check
from player_machine import CX, DI, DX, IP, R8, R9, SI, SP

PREVIOUS = {
    "2ca0d3b49d44a3bafe6249f04a610d41e2a799663ab8f1de505b8380fdc991aa",
    "48466addf1169866948369aebabef9f25fc359b9faa3ae9c790cb80d4ef64b3e",
}
BEFORE_FFI = {
    "bf71ba1c17b577a70ca1d36ebba1b9b5a313326c6bb915be088ee1373d87ff2a",
    "768f78ae53591e55f41c00071a66c66cf069c2c0edac795587fa93ffb4940109",
}
CONFIG = "<gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig>::"
LEGACY = "gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig::"
GSTRING = "godot_core::builtin::strings::gstring::GString"
PATH = "user://player.config"
FALLBACK = "FALLBACK-12345678"


def legacy_profile(m):
    """Recover erased type arguments from the Rust 1.96 config call paths."""
    from gdext_legacy_calls import LegacyCalls

    graph = LegacyCalls(m)
    check(not any(n.startswith(CONFIG) for _, n in m.symbols), "mixed config symbols")

    def typed(pc, kind):
        arg = f"<&{kind} as godot_core::meta::args::as_arg::AsArg<{GSTRING}>>::into_arg"
        check(graph.called(pc, f"AsArg<{GSTRING}>>::into_arg") == m.one(arg),
              ("legacy config argument", hex(pc), kind))
        return pc

    new, load, save = (m.one(LEGACY + action) for action in ("new", "load", "save"))
    check(graph.called(new, LEGACY + "load") == load, "legacy config load")
    read = graph.called(load, "::PlayerConfigReadFile>::get_as_text")
    close = graph.called(load, "::PlayerConfigReadFile>::finish_read")
    # Some builds inline finish_write into save.
    write = "::PlayerConfigFile>::finish_write"
    output = graph.called(save, write) if graph.matching(write) else save

    bridges = []

    def open_site(owner, suffix):
        # Some builds keep the config file adapter out of line.
        if graph.hits(owner, suffix):
            check(not graph.hits(owner, "::FileAccess::open"), "ambiguous config open")
            owner = graph.called(owner, suffix)
            bridges.append(owner)
        return graph.called(owner, "::FileAccess::open")

    op = typed(open_site(load, "::PlayerConfigReadFile>::open_read"), "str")
    check(open_site(save, "::PlayerConfigFile>::open_write") == op, "legacy open instance")

    # One erased check_rtti name covers many Godot classes. Follow only
    # those reached by this config and verify the actual class_id callees.
    rtti = graph.matching("::RawGd<T>::check_rtti")
    reached = {pc: set(graph.targets(pc)) & rtti for pc in (load, save, read, close, output, *bridges)}
    classes = {}
    for pc in set.union(*reached.values()):
        owner = graph.class_id(pc)
        check(owner not in classes, ("duplicate config RTTI", owner))
        classes[owner] = pc
    check(classes.keys() == {"Os", "FileAccess", "RefCounted"}, ("legacy config RTTI", classes))
    file, ref, os = (classes[k] for k in ("FileAccess", "RefCounted", "Os"))
    check(reached[read] == {file} and reached[close] == {file, ref}
          and reached[load] == {os, ref} and reached[output] == {file, ref}
          and (output == save or reached[save] == {ref}), "legacy config RTTI owners")
    check(all(reached[pc] == {ref} for pc in bridges), "legacy open RTTI owner")
    return dict(
        new=new, load=load, save=save, rtti=classes, open=op,
        store=typed(graph.called(output, "::FileAccess::store_string"), "alloc::string::String"),
        has=typed(graph.called(load, "::Os::has_environment", 2), "str"),
        get=typed(graph.called(load, "::Os::get_environment", 2), "str"),
        reserve=graph.called(save, "::RawVecInner<A>::reserve::do_reserve_and_handle", 15),
    )


class InlineMethods:
    """Observe inlined eager methods at the next typed dispatch boundary."""

    def __init__(self, profile, layout, *, os_calls):
        self.p, self.m, self.os_calls = profile, profile.vm, os_calls
        self.pending = None
        self.slots = {}
        m = self.m
        self.stage = 0
        self.instance = m.alloc(8)
        owner = "Os" if os_calls else "FileAccess"
        kind = "str" if os_calls else "alloc::string::String"
        into = f"<&{kind} as godot_core::meta::args::as_arg::AsArg<{GSTRING}>>::into_arg"
        profile.hook(m.one(into), self.convert)
        profile.hook(m.pick(f"::{owner}>::__validated_obj"), self.validate)
        profile.hook(m.pick("::BindingStorage>::ensure_main_thread"), self.guard)
        table = "core" if os_calls else "scene"
        rows = {b"has_environment": 0x408, b"get_environment": 0x410} if os_calls else {b"store_string": 0x15B70}
        size = max(rows.values()) + 8
        cache = m.alloc(size)
        m.wr(layout.table(table), words(size // 8))
        m.wr(layout.eager_ptr_slot(table), words(cache))
        arg = f"godot_core::meta::args::cow_arg::CowArg<{GSTRING}>"
        for key, offset in rows.items():
            self.slots[key] = m.alloc(8)
            m.wr(cache + offset, words(self.slots[key]))
            result = GSTRING if key == b"get_environment" else "bool"
            signature = f"<godot_core::meta::signature::Signature<({arg},), {result}>>::out_class_ptrcall"
            if os_calls:
                profile.hook(m.one(signature), lambda u, key=key: self.call_os(u, key))
            else:
                # The eager 477501f build also inlines out_class_ptrcall.
                caller = (
                    f"<({arg},) as godot_core::meta::param_tuple::OutParamTuple>::with_type_pointers::"
                    f"<godot_core::meta::signature::pack_ptrcall_args<({arg},), bool, "
                    + signature + "::{closure#0}>::{closure#0}, bool>"
                )
                for site in m.sites(caller):
                    profile.hook(site, self.call_store)

    def convert(self, u):
        check(self.stage == 0)
        self.stage = 1
        self.pending = self.p.argument(u, "str" if self.os_calls else "alloc::string::String")
        self.token = words(self.m.alloc(8), self.m.alloc(8))
        out = u.reg_read(DI)
        self.m.wr(out, self.token)
        return out

    def guard(self, _):
        if self.pending is not None:
            check(self.stage == 1)
            self.stage = 2

    def validate(self, u):
        check(self.stage == 2)
        self.stage = 3
        if self.os_calls:
            check(self.m.rd(u.reg_read(DI), 16) == words(0xBBBB, 0xAAAA))
        else:
            self.p.handle(u, 2)
        return self.instance

    def dispatch(self, key, arg, method, instance):
        check(self.stage == 3 and self.pending is not None)
        check(method == self.slots[key] and instance == self.instance, ("inline slot", key))
        check(self.m.rd(arg, 16) == self.token, "inlined argument changed")
        value = self.pending
        self.pending, self.stage = None, 0
        return value

    def call_os(self, u, method):
        check((u.reg_read(DX), u.reg_read(R8), u.reg_read(R9)) == (2, len(method), 1))
        check(self.m.rd(u.reg_read(SI), 2) == b"Os" and self.m.rd(u.reg_read(CX), len(method)) == method)
        sp = u.reg_read(SP)
        _, key = self.dispatch(method, self.m.rq(sp + 16), u.reg_read(DI), self.m.rq(sp + 8))
        if method == b"has_environment":
            self.p.event("has", key)
            return int(key in self.p.env)
        self.p.event("get", key)
        return self.p.token("env", self.p.env[key])

    def call_store(self, u):
        m = self.m
        args = u.reg_read(SI)
        context, slot, instance = (m.rq(args + i) for i in (0, 8, 16))
        owner, n, name, size = (m.rq(context + i) for i in (8, 16, 24, 32))
        check(m.rq(context) == 2**64 - 1 and (n, size) == (10, 12))
        check(m.rd(owner, n) == b"FileAccess" and m.rd(name, size) == b"store_string")
        value = self.dispatch(b"store_string", u.reg_read(DI), m.rq(slot), m.rq(instance))
        return self.p.write_value(value)


class Profile(CampaignGuest):
    def __init__(self, path=None, *, borrowed=False):
        super().__init__(path)
        self.borrowed = borrowed
        self.rtti = self.checked = False
        self.inline = self.root_init = None
        m = self.vm
        self.config, self.fs, self.env_arg = m.alloc(176), m.alloc(256), m.alloc(8)
        self.mode = self.retained = 0
        if self.orig:
            self.new, self.saves = 0x416350, [0x417560]
            self.binding = m.rq(0x9BA6B0)
            m.wr(self.binding + 0x14F0, b"\1")
            for pc, fn in (
                (0x3EACF0, self.open), (0x8B46B0, self.read), (0x3EA440, self.store),
                (0x8B4F10, self.close), (0x88D750, self.unref), (0x89D700, self.display),
                (0x8BA080, self.os), (0x39F850, self.has_env), (0x39F570, self.get_env),
                (0x4076E0, self.noop), (0x405D20, self.noop), (0x4072A0, self.noop),
                (0x8CF3E0, self.noop),
            ):
                self.hook(pc, fn)
            check(m.rq(0x9BA8F0) == 0x91E260)
            check(m.rq(0x9BB6C8) == 0x4166B0)
            self.observe(0x4166B0, self.local_config)
            self.observe(0x91E260, self.clone)
            self.observe(0x461100, self.reserve)
        else:
            self.install_player(path)
        self.engine_stub(0x11E0, self.drop_string)
        self.engine_stub(0x418, self.destroy)
        for pc in self.saves:
            self.observe(pc, self.enter_save)

    def enter_save(self, u):
        check(not self.loading and u.reg_read(DI) == self.config, "unexpected save receiver")
        self.at_save.append(self.state())

    def install_legacy(self, path):
        m = self.vm
        check(not self.borrowed, "unverified borrowed legacy config")
        sites = legacy_profile(m)
        self.new, self.saves = sites["new"], [sites["save"]]
        self.local_new = self.local_save = self.rtti = True
        self.binding = m.one("godot_ffi::binding::single_threaded::BindingStorage::storage::BINDING")
        layout = linux_player_layout(m, path, self.binding)
        m.wr(self.binding + layout.live, b"\1")
        self.observe(sites["load"], self.local_config)
        self.observe(sites["reserve"], self.reserve)
        self.hook(sites["rtti"]["FileAccess"], self.noop)
        self.hook(sites["rtti"]["Os"], self.noop)
        self.hook(sites["rtti"]["RefCounted"], self.ref_check)
        self.hook(sites["open"], self.open)
        self.hook(sites["store"], self.store)
        self.hook(sites["has"], self.has_env)
        self.hook(sites["get"], self.get_env)
        self.hook(m.pick("::FileAccess::get_as_text"), self.read)
        self.hook(m.pick("::FileAccess::close"), self.close)
        self.hook(m.pick("::RefCounted::unreference"), self.unref)
        self.hook(m.pick("::BindingStorage::ensure_main_thread"), self.noop)
        self.hook(m.pick("::GString as core::fmt::Display>::fmt"), self.display)
        self.hook(m.pick("::Os as godot_core::obj::traits::Singleton>::singleton"), self.os)
        self.observe(m.one("<alloc::string::String as core::clone::Clone>::clone"), self.clone)

    def install_player(self, path):
        m = self.vm
        if any(n.startswith(LEGACY) for _, n in m.symbols):
            return self.install_legacy(path)

        def entries(method):
            hits = sorted({pc for pc, n in m.symbols if n == CONFIG + method
                           or n.startswith(CONFIG + method + "::<") and "::{closure" not in n})
            check(hits or method == "new", ("missing player method", method))
            return hits

        if constructors := entries("new"):
            [self.new] = constructors
        else:
            self.install_inlined_new()
        _, self.saves, self.local_save = profile_saves(m.symbols)
        layout = linux_player_layout(m, path)
        self.binding = layout.binding
        m.wr(self.binding + layout.live, b"\1")

        def bind(suffix, fn, *, optional=False):
            pcs = {p for p, n in m.symbols if n.endswith(suffix)}
            check(pcs or optional, ("missing player seam", suffix))
            for pc in pcs:
                self.hook(pc, fn)
            return bool(pcs)

        bind("::FileAccess>>::check_rtti", self.noop)
        bind("::FileAccess>::get_as_text", self.read)
        bind("::FileAccess>::close", self.close)
        bind("::RefCounted>::unreference", self.unref)
        self.rtti = bind("::RefCounted>>::check_rtti", self.ref_check, optional=True)
        bind("::BindingStorage>::ensure_main_thread", self.noop)
        bind("::GString as core::fmt::Display>::fmt", self.display)
        # The player may inline both PlayerConfigEnv methods. Enter at the
        # same Os boundary on every build so the caller runs Display and Drop.
        bind("::Os as godot_core::obj::traits::Singleton>::singleton", self.os)
        bind("::Os>>::check_rtti", self.noop)
        key = GSTRING if self.borrowed else "str"
        value = GSTRING if self.borrowed else "alloc::string::String"
        has = bind(f"::Os>::has_environment::<&{key}>", self.has_env, optional=not self.borrowed)
        get = bind(f"::Os>::get_environment::<&{key}>", self.get_env, optional=not self.borrowed)
        bind(f"::FileAccess>::open::<&{key}>", lambda u: self.open(u, key))
        store = bind(f"::FileAccess>::store_string::<&{value}>", lambda u: self.store(u, value),
                     optional=not self.borrowed)
        check(has == get and (has or store), "unexpected inline methods")
        if not has or not store:
            self.inline = InlineMethods(self, layout, os_calls=not has)
        if self.borrowed:
            bind("::GString as core::convert::From<&str>>::from", self.arg)
            bind("::GString as core::convert::From<&alloc::string::String>>::from",
                 lambda u: self.arg(u, True), optional=True)
        # The local constructor inlines Default. Its load receiver identifies
        # the same stack profile that the older constructor passed to Default.
        self.local_new = (self.new, CONFIG + "new") in m.symbols
        if self.local_new:
            self.observe(m.one(CONFIG + "load"), self.local_config)
        else:
            self.observe(m.pick("::GraphwarPlayerConfig as core::default::Default>::default"),
                         self.local_config)
        self.observe(m.one("<alloc::string::String as core::clone::Clone>::clone"), self.clone)
        reserve = "<alloc::raw_vec::RawVecInner<_>>::reserve::do_reserve_and_handle::<alloc::alloc::Global>"
        for pc in m.sites(reserve):
            self.observe(pc, self.reserve)

    def install_inlined_new(self):
        """Run the real root init prefix through the config's move into its Rc."""
        m = self.vm
        self.new = m.pick("::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::init")
        end = min(pc for pc, _ in m.symbols if pc > self.new)
        self.root_init = m.alloc(0x2000)
        self.init_end = end
        host = m.host

        def capture(u, name):
            if name == "memcpy" and self.loading and self.new < m.rq(u.reg_read(SP)) < end:
                dst, src, size = values(u, DI, SI, DX)
                if src == self.local or self.moves:
                    check(not (self.mode or self.retained or self.checked or self.text_ptr or self.gstrings),
                          "config moved before temporary cleanup")
                    self.moves.append((dst, src, size))
            return host(u, name)

        def finish(u):
            check(self.loading and self.local and self.new < m.rq(u.reg_read(SP)) < end)
            check(len(self.moves) == 2, ("config moves", self.moves))
            (dst, src, size), (rc, tmp, full) = self.moves
            lo, hi = u.reg_read(SP), m.STACK_BASE + m.STACK_SIZE
            check(lo < tmp <= hi - 200 and lo < src <= hi - 176, "config locals")
            check(src + 176 <= tmp or tmp + 200 <= src, "overlapping locals")
            check((src, size, dst, full) == (self.local, 176, tmp + 24, 200), self.moves)
            check(m.rd(rc, 200) == words(1, 1, 0) + m.rd(self.local, 176), "config move")
            # The caller's Rc envelope is additional to new()'s own allocations.
            check(self.events[-1:] == [("alloc", 200, 8)], "missing Rc envelope")
            self.events.pop()
            check(self.blocks.pop(rc, None) == (200, 8), "missing Rc storage")
            self.config = rc + 24
            u.reg_write(IP, m.RET_SENTINEL)

        m.host = capture
        self.observe(m.pick("::GraphwarRootNode>::user_args"), finish)

    def string(self, out, text):
        data = text.encode()
        n = len(data)
        p = self.make(n, 1) if n else 1
        if n:
            self.vm.wr(p, data)
        self.vm.wr(out, words(n, p, n))
        return p

    def unpack(self, addr):
        n, p, size = struct.unpack("<QQQ", self.vm.rd(addr, 24))
        check(size <= n and (not n or self.blocks.get(p) == (n, 1)), ("String", n, p, size))
        return p, self.vm.rd(p, size).decode() if size else ""

    def arg(self, u, owned=False):
        data = self.unpack(u.reg_read(DI)) if owned else (u.reg_read(DI), self.plain(u))
        return self.token("arg", data)

    def argument(self, u, kind):
        p = u.reg_read(SI)
        if kind == GSTRING:
            tag, data = self.gstrings[self.vm.rq(p)]
            check(tag == "arg")
            return data
        if kind == "str":
            return p, self.plain(u, SI, DX)
        return self.unpack(p)

    def open(self, u, kind="str"):
        mode = u.reg_read(CX if kind == "str" else DX)
        check(mode == (1 if self.loading else 2) and not self.mode and not self.retained)
        check(self.argument(u, kind)[1] == PATH)
        ok = self.file is not None if mode == 1 else self.write_ok
        self.event("open", mode, ok)
        if ok:
            self.mode = self.retained = mode
        self.vm.wr(u.reg_read(DI), words(1, 0x2220 + mode, 0x3333) if ok else words(0, 0, 0))

    def handle(self, u, mode):
        check(mode == self.retained and mode and self.vm.rq(u.reg_read(DI)) == 0x2220 + mode)

    def read(self, u):
        self.handle(u, 1)
        self.event("read")
        return self.token("read", self.file)

    def display(self, u):
        name, text = self.gstrings[self.vm.rq(u.reg_read(DI))]
        check(name in ("read", "env"))
        ptr = self.string(self.vm.rq(u.reg_read(SI)), text)
        if name == "read":
            self.event("display")
            self.text_ptr = ptr if text else 0
        else:
            check(self.env_value is None)
            self.env_value = (ptr, text)
            self.event("display_env")
        return 0

    def local_config(self, u):
        # new() copies this local to the caller only after destroying temporaries.
        check(self.loading and self.local is None)
        if self.root_init:
            check(self.new < self.vm.rq(u.reg_read(SP)) < self.init_end, "default outside root init")
        self.local = u.reg_read(DI)

    def drop_string(self, u):
        tag, text = self.gstrings[self.vm.rq(u.reg_read(DI))]
        if tag == "env":
            check(self.local and self.env_value is not None and self.env_value[1] == text)
            current = self.unpack(self.local)
            # Only the borrowed ABI leaves a key in the caller's scope. Owned
            # arguments inside the stubbed gdext methods are not observed here.
            other = {p for p, (kind, _) in self.gstrings.items() if kind != "env"}
            check(other == ({self.env_key_token} if self.borrowed else set()), ("live key", other))
            want = (1, "") if self.borrowed else self.env_value
            check(current == want, ("name at environment drop", current, want))
            self.event("drop_env")
        super().drop_string(u)

    def store(self, u, kind="alloc::string::String"):
        self.handle(u, 2)
        return self.write_value(self.argument(u, kind))

    def write_value(self, value):
        p, text = value
        check(p in self.blocks and self.blocks[p][1] == 1 and not self.text_ptr)
        self.text_ptr = p
        self.event("store", text, self.store_ok)
        return int(self.store_ok)

    def close(self, u):
        self.handle(u, self.mode)
        self.event("close")
        self.mode = 0

    def ref_check(self, u):
        check(not self.mode and self.retained and not self.checked)
        check(values(u, DI, SI) == [0x2220 + self.retained, 0x3333], "file RTTI handle")
        self.checked = True

    def unref(self, u):
        check(self.checked == self.rtti, "unexpected file release checks")
        self.checked = False
        check(not self.mode)
        self.handle(u, self.retained)
        self.event("unref")
        if not self.last:
            self.retained = 0
        return int(self.last)

    def destroy(self, u):
        check(self.last and self.retained and u.reg_read(DI) == 0x2220 + self.retained)
        self.event("destroy")
        self.retained = 0

    def os(self, u):
        u.reg_write(DX, 0xAAAA)
        return 0xBBBB

    def env_key(self, u):
        check(self.vm.rd(u.reg_read(DI), 16) == words(0xBBBB, 0xAAAA), "Os receiver")
        return self.argument(u, GSTRING if self.borrowed else "str")[1]

    def has_env(self, u):
        key = self.env_key(u)
        self.event("has", key)
        return int(key in self.env)

    def get_env(self, u):
        key = self.env_key(u)
        if self.borrowed:
            self.env_key_token = self.vm.rq(u.reg_read(SI))
        self.event("get", key)
        return self.token("env", self.env[key])

    def clone(self, u):
        p, text = self.unpack(u.reg_read(SI))
        self.event("clone", text)
        if text:
            self.sources[p] = text

    def dealloc(self, u):
        p, n, align = values(u, DI, SI, DX)
        self.release(p, n, align)
        if p == self.text_ptr:
            self.event("drop_text", n)
            self.text_ptr = 0
        elif p in self.sources:
            self.event("drop_source", self.sources.pop(p))
        elif align == 1:
            self.event("drop_value", self.vm.rd(p, n).decode())
        else:
            self.event("free", n, align)

    def reserve(self, u):
        if self.mode != 2:
            return
        # Some optimized instances specialize the element layout to u8.
        # The first three arguments survive in both versions.
        header, size, extra = values(u, DI, SI, DX)
        cap, p = struct.unpack("<QQ", self.vm.rd(header, 16))
        check(size <= cap < size + extra, ("reserve", cap, size, extra))
        check(not cap or self.blocks[p] == (cap, 1))
        self.event("reserve", cap, size, extra, self.vm.rd(p, size).decode() if size else "")

    def state(self):
        pairs = [self.unpack(self.config + i * 24) for i in range(7)]
        live = [p for p, text in pairs if text]
        check(len(set(live)) == len(live) and set(live) == set(self.blocks), ("owned strings", live, self.blocks))
        strings = [s for _, s in pairs]
        counter, unlocked, muted = struct.unpack("<IBB", self.vm.rd(self.config + 168, 6))
        check(unlocked <= 1 and muted <= 1)
        return dict(name=strings[0], saved=strings[1:4], active=strings[4:],
                    counter=counter, unlocked=bool(unlocked), muted=bool(muted))

    def run(self, *, initial=None, file=None, env=None, write_ok=True, store_ok=True, last=True, save=None):
        self.loading = initial is None
        self.file, self.env = file, env or {}
        self.write_ok, self.store_ok, self.last = write_ok, store_ok, last
        self.sources, self.events, self.at_save = {}, [], []
        self.local = self.env_value = self.env_key_token = None
        m = self.vm
        m.wr(self.fs, bytes(256))
        m.wr(self.config, b"\xaa" * 176)
        if self.loading:
            entry = self.new
        else:
            entry = save or self.saves[0]
            for i, text in enumerate([initial["name"]] + initial["saved"] + initial["active"]):
                self.string(self.config + i * 24, text)
            m.wr(self.config + 168, struct.pack("<IBB", initial["counter"], initial["unlocked"], initial["muted"]))
        try:
            if self.loading and self.root_init:
                self.moves, self.config = [], None
                m.invoke(entry, self.root_init, self.fs)
                check(self.config is not None, "root init did not reach user_args")
            elif self.orig or (self.local_new if self.loading else self.local_save):
                m.invoke(entry, self.config)
            elif self.loading:
                m.invoke(entry, self.config, self.fs, self.env_arg)
            else:
                m.invoke(entry, self.config, self.fs)
        except Exception:
            print("guest interrupted", hex(m.uc.reg_read(IP)), self.events[-8:])
            raise
        check(not self.checked and (self.inline is None or self.inline.stage == 0))
        check(not self.mode and not self.retained and not self.text_ptr and not self.gstrings,
              (self.mode, self.retained, self.text_ptr, self.gstrings))
        state = self.state()
        if self.env_value is not None:
            check(self.unpack(self.config) == self.env_value, "returned environment name")
        check(self.at_save == ([] if self.loading else [initial]), "unexpected save entry")
        check(self.loading or state == initial, "save changed the config")
        # The returned config outlives this call. Forget its seven owned strings
        # after checking that every other guest allocation has been released.
        self.blocks.clear()
        self.event("state", state)
        return self.events


def equal(label, expected, actual):
    for index, (a, b) in enumerate(zip_longest(expected, actual)):
        check(a == b, (label, index, "expected", a, "got", b))


def select(events, *keys):
    return [e for e in events if e[0] in keys]


def benchmark(vm, trace):
    runs, inputs = {}, set()

    def record(name, **kwargs):
        events = runs[name] = vm.run(**kwargs)
        if kwargs.get("initial") is not None:
            for save in vm.saves[1:]:
                equal((name, hex(save)), events, vm.run(**kwargs, save=save))
        return events

    rows = (ROOT / "fixtures/player_config_truth.jsonl").read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(rows):
        row = json.loads(line)
        step = row["steps"][0]
        if step["method"] not in ("new", "save"):
            continue
        loading = step["method"] == "new"
        check(loading == (row["initial"] is None) and step["value"] == "", ("method or value", index))
        key = (("new", row["file_text"], tuple(sorted(row["env"].items()))) if loading else
               ("save", row["opened"], json.dumps(row["initial"], sort_keys=True)))
        check(key not in inputs, ("duplicate first-step input", index))
        inputs.add(key)
        events = record(f'{step["method"]}_{index}', initial=row["initial"], env=row["env"],
                        file=row["file_text"], write_ok=row["opened"])
        check(vm.at_save == step["at_save"], ("save state", index))
        check(events[-1] == ("state", step["state"]), index)
        check([e[1] for e in select(events, "store")] == step["writes"], index)
        check([list(e) for e in select(events, "has", "get")] == step["env_calls"], index)
        check(len(select(events, "close")) == step["closes"], index)
        check([e[1] for e in select(events, "open")] ==
              [1] * step["read_opens"] + [2] * step["write_opens"], index)
    check(len(inputs) == 38 and sum(key[0] == "new" for key in inputs) == 28,
          "expected 28 new and 10 save first steps")

    full = "name: 原名\nskin: blue\nface: blue_eyes\nhat: mohawk\nmuted: true\n"
    record("full", file=full)
    record("retained", file=full, last=False)
    record("partial", file="face: blue_eyes\r\nface: regular_eyes\r\nhat: mohawk\n",
           env={"USERNAME": FALLBACK})
    # save() sees the changed saved skin and the previous active skin.
    pink = dict(name=FALLBACK, saved=["pink", "regular_eyes", "soldier_helmet"],
                active=["yellow", "regular_eyes", "soldier_helmet"], counter=0,
                unlocked=True, muted=False)
    record("pink", initial=pink)
    record("store_false", initial=pink, last=False, store_ok=False)
    record("open_failed", initial=pink, write_ok=False)
    check(runs["open_failed"] == [("open", 2, False), ("state", pink)])
    text = f"name: {FALLBACK}\nskin: pink\nface: regular_eyes\nhat: soldier_helmet\nmuted: false\n"
    check(select(runs["pink"], "store") == [("store", text, True)])
    check(select(runs["store_false"], "store") == [("store", text, False)])
    getters = [r for r in runs.values() if select(r, "get")]
    for r in getters:
        check([e[0] for e in select(r, "get", "display_env", "drop_env")] ==
              ["get", "display_env", "drop_env"], "environment return lifetime")
    # An empty fallback and the empty initial name have identical String fields.
    nonempty = sum(bool(r[-1][1]["name"]) for r in getters)
    check((len(getters), nonempty) == (12, 10), ("fallback coverage", len(getters), nonempty))
    print("environment drops", len(getters), "nonempty values", nonempty,
          "name at drop", "still empty" if vm.borrowed else "matches Display output")
    if trace:
        for k in ("full", "partial", "pink", "store_false", "open_failed"):
            print(k, runs[k])
    print("first-step new/save fixtures 38, targeted cases 6, save entries", len(vm.saves))
    return runs


def signatures(runs, previous):
    full = runs["full"]
    outfits = ["blue", "blue_eyes", "mohawk"]
    sources = [] if previous else ["原名", *outfits]
    check([e[1] for e in select(full, "clone")] == sources + outfits)
    check([e[1] for e in select(full, "drop_source")] == sources)
    repeated = [] if previous else ["blue_eyes", "regular_eyes", "mohawk"]
    check([e[1] for e in select(runs["partial"], "drop_source")] == repeated)
    check([e[1] for e in select(runs["partial"], "clone")] ==
          repeated + ["yellow", "regular_eyes", "mohawk"])
    for key in ("full", "pink", "retained", "store_false"):
        release = ["unref"] if key in ("retained", "store_false") else ["unref", "destroy"]
        tail = ["close"] + (release + ["drop_text"] if previous else ["drop_text"] + release)
        releases = select(runs[key], "close", "drop_text", "unref", "destroy")
        check([e[0] for e in releases] == tail, key)
    pink = runs["pink"]
    growth = [(e[1], e[2], e[3]) for e in select(pink, "reserve")]
    capacities = [e[1] if e[0] == "alloc" else e[3] for e in select(pink, "alloc", "realloc")]
    check(growth == ([(70, 59, 14)] if previous else [(0, 0, 6), (8, 6, 17), (23, 23, 1), (46, 41, 12)]))
    check(capacities == ([70, 140] if previous else [8, 23, 46, 92]))
    check(select(pink, "drop_text") == [("drop_text", capacities[-1])])
    print("full clones", len(select(full, "clone")), "pink capacities", capacities,
          "retained file", [e[0] for e in select(runs["retained"], "close", "unref", "drop_text")])


def edge_cases(vm):
    """Exercise split and allocation boundaries outside the archived examples."""
    inputs = [
        "name:" + ":" * n + "s\nskin:\r\nface:blue\nmuted: true\n"
        for n in (1, 3, 4, 7, 8, 16, 31, 62, 120)
    ] + [
        "name: \t\u2003 \nmuted: False\r\n",
        "name:\nname: 吧嗒☃\r\nname:",
        "",
        "无:\nname: first\nname: second:值\nface: nope  \n",
    ]
    rows = [vm.run(file=text, env={"USERNAME": "FALLBACK"}) for text in inputs]
    for n in (*range(33), 39, 40, 54, 63, 64, 65, 120, 128, 152, 347):
        initial = dict(name="李🙂" + "x" * n, saved=["a" * n, "f", "s"],
                       active=["blue", "regular_eyes", "soldier_helmet"],
                       counter=0xFFFFFFFF, unlocked=True, muted=True)
        args = dict(initial=initial, store_ok=n % 2 == 0, last=n % 3 == 0)
        trace = vm.run(**args)
        for save in vm.saves[1:]:
            equal((n, hex(save)), trace, vm.run(save=save, **args))
        rows.append(trace)
    check(len(rows) == 56, "missing length and separator cases")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[], help="older Linux player ELF")
    parser.add_argument("--before-ffi", type=Path, action="append", default=[], help="borrowed GString control ELF")
    parser.add_argument("--player", type=Path, action="append", default=[], help="candidate Linux player ELF")
    parser.add_argument("--trace", action="store_true", help="print representative event sequences")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O to retain shared probe checks")
    print("Linux original", SHA256)
    original = Profile()
    reference = benchmark(original, args.trace)
    boundaries = edge_cases(original)
    signatures(reference, False)
    for path in args.previous:
        check(hashlib.sha256(path.read_bytes()).hexdigest() in PREVIOUS, ("unexpected previous build", path))
        old = benchmark(Profile(path, borrowed=True), args.trace)
        signatures(old, True)
        visible = ("open", "read", "close", "store", "has", "get", "state")
        for key, events in reference.items():
            equal(key, select(events, *visible), select(old[key], *visible))
        differences = sum(t != old[k] for k, t in reference.items())
        check(differences == 32, ("previous drift", differences))
        print("previous state and file calls match", len(old), "full traces differ", differences)
    for path in args.before_ffi:
        check(hashlib.sha256(path.read_bytes()).hexdigest() in BEFORE_FFI, ("unexpected pre-FFI build", path))
        old = benchmark(Profile(path, borrowed=True), args.trace)
        for key, events in reference.items():
            equal(key, events, old[key])
        print("earlier allocation traces match", len(old), "borrowed key still live at environment drop")
    for path in args.player:
        player = Profile(path)
        new = benchmark(player, args.trace)
        equal("length or separator", boundaries, edge_cases(player))
        for key, events in reference.items():
            equal(key, events, new[key])
        print("player traces match", len(new), "plus length and separator cases", len(boundaries))


if __name__ == "__main__":
    main()
