#!/usr/bin/env python3
"""Compare the original lobby constructor, weak subscriptions and drop paths.

Supply lookup results and Godot's borrowed objects. Leave the cyclic allocation,
callback vectors, dispatch, WeakCaller and destructor entries in the two guests.
"""

import argparse
import struct
from itertools import permutations
from pathlib import Path

from linux_oracle import SHA256, LinuxOracle
from linux_oracle import _require as check
from lobby_control_oracle import MASK, NAMES, SCOPE, words
from player_machine import CX, DI, DX, R8, SI, Machine
from unicorn import UC_HOOK_CODE


class Missing(Exception):
    pass


def eq(a, b):
    check(a == b, (a, b))


def args(u, *regs):
    return tuple(u.reg_read(reg) for reg in regs)


class Probe:
    """Exercise one live controller and two manually scheduled closure owners at a time."""

    def __init__(self, path=None):
        self.original = path is None
        self.vm = m = LinuxOracle() if self.original else Machine(path)
        self.guard = m.alloc(48)
        m.wr(self.guard, bytes(48))
        self.obj = [m.alloc(168) for _ in NAMES]
        self.handles = [words(0x101 + i, 0x201 + i, 0x301 + i) for i in range(3)]
        self.arg = m.alloc(8)
        self.owner = m.alloc(8)
        if self.original:
            self.entry = 0x3EF990
            self.slow = 0x5273A0
            eq(m.rq(0x9BA870), 0x925410)
            eq(m.rq(0x9BA630), 0x528060)
            eq(m.rq(0x9BA5A0), 0x528070)
            eq(m.rq(0x9BA7E8), 0x8CA920)
            eq(m.rq(0x9BB270), 0x89A570)
            for site in [0x4068F0, 0x4071D0, 0x4066C0]:
                m.hook(site, self.rtti)
            for site in [0x3AAEA0, 0x3AB690]:
                m.hook(site, self.find)
            for site in [0x4098F0, 0x409E90]:
                m.hook(site, self.bind)
            for site, fn in [
                (0x89A570, self.pressed),
                (0x925410, self.unwrap),
                (0x528060, self.allocate),
                (0x528070, self.deallocate),
                (0x528080, self.realloc),
            ]:
                m.hook(site, fn)
        else:

            def pick(prefix, suffix):
                pcs = {a for a, n in m.symbols if n.startswith(prefix) and n.endswith(suffix)}
                check(len(pcs) == 1, (prefix, suffix, pcs))
                return pcs.pop()

            owner = "gw2_rebuild::graphwar_lobby_control::GraphwarLobbyControl"
            self.entry = pick("<" + owner, ">::new")
            self.slow = pick("<alloc::rc::Rc<core::cell::RefCell<" + owner, ">::drop_slow")

            def hook(site, fn):
                if site not in m.hooks:
                    m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=site, end=site)
                m.hooks[site] = fn

            for ty in [
                "node::re_export::Node",
                "graphwar_button::GraphwarButton",
                "graphwar_lan_vbox::GraphwarLanVBox",
            ]:
                checksites = {pc for pc, n in m.symbols if n.endswith("::" + ty + ">>::check_rtti")}
                check(checksites, ty)
                for pc in checksites:
                    hook(pc, self.rtti)
            for ty in ["graphwar_button::GraphwarButton", "graphwar_lan_vbox::GraphwarLanVBox"]:
                hook(m.pick("::GraphwarNodes>::get_node_by_name::<gw2_rebuild::" + ty + ">"), self.find)
                hook(m.pick("::" + ty + ">>::bind_mut"), self.bind)
            for suffix, fn in [
                ("::BaseButton>::set_pressed", self.pressed),
                ("core::option::unwrap_failed", self.unwrap),
                ("__rustc::__rust_alloc", self.allocate),
                ("__rustc::__rust_dealloc", self.deallocate),
                ("__rustc::__rust_realloc", self.realloc),
            ]:
                hook(m.pick(suffix), fn)

        # Run the library's guard release, including its own Result encoding.
        site = 0x8CA920 if self.original else m.pick("::BorrowState>::decrement_mut")
        m.uc.hook_add(UC_HOOK_CODE, self.release, begin=site, end=site)

    def idle(self):
        eq(self.bound, None)
        eq(self.vm.rd(self.guard + 16, 32), bytes(32))

    def refs(self):
        return struct.unpack("<QQQ", self.vm.rd(self.rc, 24))

    def rtti(self, u):
        m = self.vm
        ptr, text, n = args(u, DI, SI, DX)
        name = m.rd(text, n).decode()
        ty = "scope" if m.rd(ptr, 16) == words(*SCOPE) else NAMES[self.handles.index(m.rd(ptr, 24))]
        self.events.append((name, ty))

    def find(self, u):
        out, a, b, ptr, n = args(u, DI, SI, DX, CX, R8)
        eq((a, b), SCOPE)
        i = self.lookups
        self.lookups += 1
        eq(self.vm.rd(ptr, n), NAMES[i].encode())
        self.events.append(("find", i))
        self.vm.wr(out, words(int(i != self.missing)) + self.handles[i])

    def unwrap(self, u):
        p = u.reg_read(DI)
        loc, n, line, col = struct.unpack("<QQII", self.vm.rd(p, 24))
        eq(self.vm.rd(loc, n), b"src/graphwar_lobby_control.rs")
        check(self.lookups == self.missing + 1)
        if self.original:
            eq((line, col), [(28, 122), (29, 124), (30, 110)][self.missing])
        self.events.append(("unwrap", self.missing))
        raise Missing(line, col)

    def bind(self, u):
        dest, handle = args(u, DI, SI)
        i = self.handles.index(self.vm.rd(handle, 24))
        self.idle()
        self.vm.wr(self.guard + 24, words(1))
        self.bound = i
        if i == 2:
            eq(handle, self.rc + 24 + 72)
        self.events.append(("bind", i, self.refs()))
        self.vm.wr(dest, words(self.guard, self.obj[i], 1))

    def release(self, u, *_):
        guard = u.reg_read(SI)
        eq(guard, self.guard + 16)
        check(self.bound is not None)
        self.events.append(("release", self.bound, self.refs()))
        self.bound = None
        eq(self.vm.rd(guard, 32), words(0, 1, 0, 0))

    def pressed(self, u):
        ptr, flag = args(u, DI, SI)
        i = self.handles.index(self.vm.rd(ptr, 24))
        eq(ptr, self.rc + 24 + (i + 1) * 24)
        self.idle()
        self.events.append(("press", i, flag, self.refs()))

    def allocate(self, u):
        n, a = args(u, DI, SI)
        eq(a, 8)
        p = self.vm.alloc(n)
        self.blocks[p] = n
        if n == 120:
            eq(self.rc, None)
            self.rc = p
            self.events.append(("control", n))
        else:
            eq(n, 8)
            self.events.append(("box", self.bound, self.refs()))
        return p

    def deallocate(self, u):
        p, n, a = args(u, DI, SI, DX)
        eq((self.blocks.pop(p), a), (n, 8))
        eq((p, n), (self.rc, 120))
        eq(self.refs()[:2], (0, 0))
        self.events.append(("free", n))

    def realloc(self, u):
        p, n, a, k = args(u, DI, SI, DX, CX)
        eq((n, a), (16, 8))
        eq(p, self.buffers[self.bound])
        self.events.append(("grow", self.bound, k))
        q = self.vm.alloc(k)
        self.vm.wr(q, self.vm.rd(p, n))
        return q

    def prepare(self, cap, missing, initial):
        self.lookups = 0
        self.bound = self.rc = None
        self.events = []
        self.blocks = {}
        self.missing = missing
        m = self.vm
        self.buffers = []
        for i, p in enumerate(self.obj):
            m.wr(p, bytes(168))
            if i < 2:
                buf = m.alloc(16 * cap)
                self.buffers.append(buf)
                m.wr(buf, words(111, 222))
                m.wr(p + 56, words(cap, buf, 1))
        m.wr(self.obj[2] + 104, bytes([initial]))

    def fail(self, i, previous):
        self.prepare(2, i, 0)
        try:
            p = self.vm.invoke(self.entry, *SCOPE)
        except Missing as exc:
            check(not previous)
            outcome = ("unwrap", *exc.args)
        else:
            eq(p, 0)
            check(previous)
            outcome = ("None",)
        eq(self.lookups, i + 1)
        eq(self.rc, None)
        expected = []
        for j in range(i + 1):
            expected.extend([("clone", "scope"), ("find", j)])
        if not previous:
            expected.append(("unwrap", i))
        eq(self.events, expected)
        eq(self.blocks, {})
        return outcome

    def construct(self, cap, initial):
        m = self.vm
        self.prepare(cap, None, initial)
        eq(m.invoke(self.entry, *SCOPE), self.rc)
        eq(self.refs(), (1, 4, 0))
        eq(m.rd(self.rc + 24, 96), words(self.rc, *SCOPE) + b"".join(self.handles))
        self.idle()
        eq(m.rd(self.obj[2] + 104, 1), b"\0")
        eq(self.lookups, 3)
        self.callbacks = {}
        for i, button in enumerate(self.obj[:2]):
            eq(m.rq(button + 72), 2)
            buf = m.rq(button + 64)
            eq(m.rd(buf, 16), words(111, 222))
            slot, vt = struct.unpack("<QQ", m.rd(buf + 16, 16))
            eq(m.rq(slot), self.rc)
            eq(m.rd(vt + 8, 16), words(8, 8))
            self.callbacks[i] = (m.rq(vt + 32), slot, m.rq(vt))
        check(all(drop for call, slot, drop in self.callbacks.values()))
        if self.original:
            eq([c[0] for c in self.callbacks.values()], [0x3F0090, 0x3F0070])
        return self.events

    def click(self, i, live=True):
        call, slot, _ = self.callbacks[i]
        self.events = []
        start = self.refs()
        old = self.vm.rd(self.obj[2] + 104, 1)
        self.vm.invoke(call, slot, self.arg, 0)
        eq(self.refs(), start)
        self.idle()
        eq(self.vm.rd(self.obj[2] + 104, 1), bytes([i]) if live else old)
        return self.events

    def drop(self, i):
        m = self.vm
        self.events = []
        strong, weak, borrow = self.refs()
        if i == 2:
            # Rc::drop decrements strong before dispatching drop_slow.
            eq(strong, 1)
            m.wr(self.owner, words(self.rc))
            m.wr(self.rc, words(0))
            m.invoke(self.slow, self.owner)
            strong, weak = 0, weak - 2
        else:
            # Execute the closure destructor, not Box or Vec destruction.
            _, slot, drop = self.callbacks.pop(i)
            m.invoke(drop, slot)
            eq(self.blocks.pop(slot), 8)
            weak -= 1
        if weak:
            eq(self.refs(), (strong, weak, borrow))
            eq(self.events, [])
        else:
            eq(self.events, [("free", 120)])
            eq(self.blocks, {})
        return strong, weak


def toggle(selected, strong, weak):
    refs = (strong, weak, MASK)
    return [
        ("upcast_ref", NAMES[0]),
        ("press", 0, 1 - selected, refs),
        ("upcast_ref", NAMES[1]),
        ("press", 1, selected, refs),
        ("bind", 2, refs),
        ("release", 2, refs),
    ]


def expected_construct(cap, previous):
    seq = []
    for i in range(3):
        seq.extend([("clone", "scope"), ("find", i)])
    seq.extend([("control", 120), ("clone", "scope"), ("clone", NAMES[0]), ("clone", NAMES[1])])
    for i in (0, 1):
        refs = (1, 3 + i, 0)
        box = ("box", None if previous else i, refs)
        bind = ("bind", i, refs)
        seq.extend([box, bind] if previous else [bind, box])
        if cap == 1:
            seq.append(("grow", i, 64))
        seq.append(("release", i, refs))
    return seq + toggle(0, 1, 4)


def verify(probe, previous=False, trace=False):
    outcomes = [probe.fail(i, previous) for i in range(3)]
    print("missing", outcomes)
    runs = live = expired = 0
    for cap in (1, 2):
        for initial in (0, 1):
            for order in permutations(range(3)):
                built = probe.construct(cap, initial)
                eq(built, expected_construct(cap, previous))
                if not runs and trace:
                    print("construct", built)
                for i in (0, 1, 1, 0):
                    eq(probe.click(i), toggle(i, 2, 5))
                    live += 1
                for target in order:
                    strong, weak = probe.drop(target)
                    if trace and cap == 1 and initial == 0:
                        print("order", order, "after", target, "refs", strong, weak)
                    for i in probe.callbacks:
                        if strong:
                            eq(probe.click(i), toggle(i, 2, weak + 1))
                            live += 1
                        else:
                            eq(probe.click(i, False), [])
                            expired += 1
                runs += 1
    eq((runs, live, expired), (24, 112, 32))
    print("constructor and teardown", runs, "live clicks", live, "expired clicks", expired)
    return runs, live, expired


def check_mac():
    from macos_closures import direct_calls
    from macos_symbols import Mach, slices

    cls = "graphwarrust::graphwar_lobby_control::GraphwarLobbyControl"
    btn = "graphwarrust::graphwar_button::GraphwarButton"
    lan = "graphwarrust::graphwar_lan_vbox::GraphwarLanVBox"
    raw = "<godot_core::obj::raw_gd::RawGd<"
    node = "godot_core::gen::classes::node::re_export::Node"
    get = "<graphwarrust::graphwar_nodes::GraphwarNodes>::get_node_by_name::<"
    entry = f"<{cls}>::new"
    rc = f"<alloc::rc::Rc<core::cell::RefCell<{cls}>>>"
    symbols = {
        "new": entry,
        "cyclic": rc + "::new_cyclic_in::<" + entry + "::{closure#0}>",
        "drop": rc + "::drop_slow",
        "find_button": get + btn + ">",
        "find_list": get + lan + ">",
        "check_node": raw + node + ">>::check_rtti",
        "check_button": raw + btn + ">>::check_rtti",
        "bind_button": raw + btn + ">>::bind_mut",
        "bind_list": raw + lan + ">>::bind_mut",
        "alloc": "__rustc::__rust_alloc",
        "release": "<godot_cell::borrow_state::BorrowState>::decrement_mut",
        "pressed": "<godot_core::gen::classes::base_button::re_export::BaseButton>::set_pressed",
        "local": f"<{cls}>::show_local_button",
        "global": f"<{cls}>::show_global_button",
        "unwrap": "core::option::unwrap_failed",
        "cb1": entry + "::{closure#1}",
        "cb2": entry + "::{closure#2}",
        "caller": f"<graphwarrust::weak_caller::WeakCaller>::call_0::<{cls}>",
    }
    checks = {
        "new": ["check_node", "find_button"] * 2
        + ["check_node", "find_list", "cyclic"]
        + ["bind_button", "alloc", "release"] * 2
        + ["local"]
        + ["unwrap"] * 3,
        "cyclic": ["alloc", "check_node", "check_button", "check_button"],
        "local": ["check_button", "pressed"] * 2 + ["bind_list", "release"],
        "global": ["check_button", "pressed"] * 2 + ["bind_list", "release"],
    }
    images = slices()
    eq(set(images), {"x86_64", "arm64"})
    for arch, blob in images.items():
        m = Mach(arch, blob, extra_crates=(b"godot", b"alloc", b"core", b"__rustc"))
        pcs = {k: m.names.get(v, set()) for k, v in symbols.items()}
        missing = [k for k, v in pcs.items() if not v]
        check(not missing, (arch, missing))

        def unique(key):
            check(len(pcs[key]) == 1, (arch, key, pcs[key]))
            return next(iter(pcs[key]))

        for fn, want in checks.items():
            labels = {pc: k for k in set(want) for pc in pcs[k]}
            eq(len(labels), sum(len(pcs[k]) for k in set(want)))
            entry_pc = unique(fn)
            hits = [(hex(pc), labels[t], hex(t)) for pc, t in direct_calls(m, entry_pc) if t in labels]
            eq([name for _, name, _ in hits], want)
            print(arch, fn, hex(entry_pc), hits)
        print(arch, "named", [(k, hex(unique(k))) for k in ["cb1", "cb2", "caller", "drop"]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--player", type=Path)
    args = parser.parse_args()
    print("original Linux", SHA256)
    check_mac()
    target = verify(Probe(), trace=args.trace)
    if args.previous:
        eq(verify(Probe(args.previous), previous=True, trace=args.trace), target)
        print("previous returned None three times and allocated before both binds")
    if args.player:
        eq(verify(Probe(args.player), trace=args.trace), target)
        print("player matched all lobby checks")


if __name__ == "__main__":
    main()
