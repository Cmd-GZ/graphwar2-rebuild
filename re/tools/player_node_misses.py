#!/usr/bin/env python3
"""Compare required PlayerScreen lookups in Linux 2.0.60 and an optimized player.

Start at the caller's node-name load, Node conversion or inlined clone.
Supply a synthetic receiver and retain the caller's own panic location.
Stop at panic_fmt or the optional ChatPopUp store. Use a synthetic seven-node
Godot tree. No real engine, unwinder or full callbacks.
"""

import argparse
import re
import struct
from pathlib import Path
from typing import NamedTuple

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from graphwar_nodes_oracle import Oracle
from linux_oracle import REF_DIR, SHA256, emu
from node_query_sites import SCREEN_REFRESH, skin_route
from player_machine import CX, DI, DX, IP, R8, SI, SP
from replay_owner import PlayerTree, eq, words
from unicorn.x86_const import UC_X86_REG_R12 as R12
from unicorn.x86_const import UC_X86_REG_R14 as R14
from unicorn.x86_const import UC_X86_REG_RBX as BX

# Only the SHA-256-pinned original has fixed code addresses.
WRAPPERS = {"VBoxContainer": 0x3AAFA0, "Control": 0x3AB190, "GraphwarRootNode": 0x3AB590}
BLOCKS = ("SkinBlock", "PendingBlock")
METHODS = {
    "load_items": (0x4F57D0, "VBoxContainer", ("SkinsVbox", "FacesVbox", "HatsVbox")),
    "skin_button_pressed": (0x4F7940, "GraphwarRootNode", ("GraphwarRootNode",)),
    "update_buttons_background": (0x4F8050, "VBoxContainer", ("FacesVbox", "HatsVbox")),
    "lock": (0x4F8850, "Control", BLOCKS),
    "unlock": (0x4F8990, "Control", BLOCKS),
    "pending": (0x4F8AD0, "Control", BLOCKS),
    "ready": (0x4CF670, "Control", ("ChatPopUp",)),
}
UNWRAP = b"called `Option::unwrap()` on a `None` value"


class Done(Exception):
    pass


class CloneSite(NamedTuple):
    check: int
    after: int
    steps: int
    source: tuple[int, int, int | None]  # controller register, Node offset, optional Rc spill


class Site(NamedTuple):
    start: int
    call: int
    receiver: tuple[int, int] | None
    after: int
    stop: int | None
    inline_box: bool = False
    location_load: tuple[int, int] | None = None
    clone: CloneSite | None = None


class Original(Oracle):
    watch = Oracle.trace
    stack = emu.STACK + emu.STACK_SZ - 0x2000

    def __init__(self):
        super().__init__()
        assert self.data == (REF_DIR / "game/libgraphwarrust.so").read_bytes()
        print("Linux reference", SHA256)
        owner, _ = self.ctx.fde_extent(0x3C30C1)
        eq([ops[j][:2] for ops, j in calls(self, owner, 0x3C2530)], [(0x3C30C1, 6)])
        self.unwrap = self.rq(0x9BA870)
        del self.hook_funcs[self.unwrap]  # Run unwrap_failed through panic_fmt.
        self.wrappers = WRAPPERS
        self.fmt = self.rq(0x9BA698)

    def enter(self, pc):
        self.invoke_sparse(pc, stack=self.stack)


class Player(PlayerTree):
    def check_node(self, u):
        if self.pending_clone is not None:
            eq((u.reg_read(DI), self.rq(u.reg_read(SP))), self.pending_clone)
            eq(self.rd(u.reg_read(DI), 16), words(6, 1006))
            eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"clone")
            self.pending_clone = None
        return super().check_node(u)

    def __init__(self, path):
        super().__init__(path)
        self.pending_clone = None
        self.stack = self.STACK_BASE + self.STACK_SIZE - 0x2000
        self.unwrap = self.one("core::option::unwrap_failed")
        del self.hooks[self.unwrap]
        self.fmt = self.one("core::panicking::panic_fmt")
        self.hook("::Node>::get_tree", lambda u: Oracle.get_tree(self, u))
        self.hook("::SceneTree>::get_root", lambda u: Oracle.get_root(self, u))
        for pc, name in self.symbols:
            if name.endswith("::SceneTree>>::check_rtti"):
                self.hook(pc, self.check_node)
        self.wrappers = {
            ty: self.find("::GraphwarNodes>::get_node_by_name::<", f"::{ty}>") for ty in WRAPPERS
        }

        # Both Gd and RawGd can retain an owned_cast symbol. Intercept the
        # outer Gd call reached from each of the three lookup wrappers.
        (window,) = {
            pc for pc, name in self.symbols
            if name.startswith("<godot_core::obj::gd::Gd<")
            and "::Window>>::owned_cast::<" in name and name.endswith("::Node>")
        }
        for wrapper in self.wrappers.values():
            eq(len(list(calls(self, wrapper, window))), 1)
        self.hook(window, self.window)

    def window(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), (1, 1001))
        self.wr(u.reg_read(DI), words(0, 1, 1001))
        return u.reg_read(DI)

    def find(self, part, suffix, *, inlined_into=None):
        matches = {a for a, n in self.symbols if part in n and n.endswith(suffix)}
        if not matches and inlined_into is not None:
            return self.find(*inlined_into)
        assert len(matches) == 1, (part, suffix, sorted(matches))
        return matches.pop()

    def method(self, name):
        if name == "ready":
            return self.find("::GraphwarSetupControl as ", "::IControl>::ready")
        if name == "skin_button_pressed":
            click, button, refresh = skin_route(self.symbols)
            if refresh:
                for pc in click:
                    eq(len(list(calls(self, pc, button or refresh))), 1)
                if button:
                    eq(len(list(calls(self, button, refresh))), 1)
                return refresh
            return self.find("::PlayerScreenHost>::SKIN_PRESSED::", ">::call_once")
        # Optimized builds can inline these lookups into the root callbacks.
        # Keep each search scoped to its caller and verify all query literals at runtime.
        callers = {
            "load_items": ("::GraphwarRootNode as ", "::INode>::ready"),
            "lock": ("::GraphwarRootNode>::", "::purchase_denied"),
            "unlock": ("::GraphwarRootNode>::", "::purchase_confirmed"),
            "pending": ("::GraphwarRootNode>::", "::purchase_pending"),
        }
        return self.find(
            f"::GraphwarPlayerScreenControl>::{name}::<", "::GodotPlayerScreenHost>",
            inlined_into=callers.get(name),
        )

    def enter(self, pc):
        self.uc.reg_write(SP, self.stack)
        self.uc.emu_start(pc, self.RET_SENTINEL, count=50000)


def calls(m, owner, target):
    """Restrict the search to one method, resolving rel32 and relocated GOT calls."""
    if isinstance(m, Original):
        _, end = m.ctx.fde_extent(owner)
    else:
        end = min(p for p, _ in m.symbols if p > owner)
    ops = list(Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(m.rd(owner, end - owner), owner))
    for j, (pc, size, op, arg) in enumerate(ops):
        if op != "call":
            continue
        raw = m.rd(pc, size)
        if raw.startswith(b"\xe8"):
            dest = int(arg, 16)
        elif raw.startswith(b"\xff\x15"):
            dest = m.rq(pc + size + struct.unpack("<i", raw[2:])[0])
        else:
            continue
        if dest == target:
            yield ops, j


def location_load(ops, j):
    # Inlined preview lookups can share one unwrap tail. The caller has
    # already loaded its own Location into a saved register before lookup.
    # A reloaded stack temporary can precede the tag check in load_items.
    # Keep this instruction live. It must not change flags or the return slot.
    if ops[j + 1][2] == "mov":
        eq(bool(re.fullmatch(r"r(?:ax|cx), qword ptr \[rsp \+ 0x[0-9a-f]+\]", ops[j + 1][3])), True)
        j += 1
    eq(ops[j + 1][2], "cmp")
    eq(bool(re.fullmatch(r"dword ptr \[rsp(?: \+ (?:8|0x[0-9a-f]+))?\], 1", ops[j + 1][3])), True)
    eq(ops[j + 2][2], "jne")
    miss = int(ops[j + 2][3], 0)
    ((op, src),) = (x[2:] for x in ops if x[0] == miss)
    if op == "lea" and src.startswith("rbp, [rip "):
        mi = next(k for k, o in enumerate(ops) if o[0] == miss)
        eq(ops[mi + 1][2:], ("mov", "rdi, rbp"))
        return None
    if op == "lea" and src.startswith("rdi, [rip "):
        return None
    eq((op, src[:5]), ("mov", "rdi, "))
    reg = src[5:]
    pc, size, op, arg = next(
        x for x in reversed(ops[:j]) if x[3].startswith(reg + ", ")
    )
    eq((op, arg.startswith(f"{reg}, [rip ")), ("lea", True))
    return pc, pc + size


# Each pair starts the first and subsequent checked clones. A standalone
# load_items saves its own references. The inlined variants use ready's Rc.
CLONE_LOADS = {
    "load_items": {
        (R12, 0x28, 0x70): ("r14, qword ptr [r12 + 0x28]", "rax, qword ptr [rsp + 0x170]"),
        (R14, 0x28, 0x60): ("rax, r14", "rax, qword ptr [rsp + 0x170]"),
        (DI, 0x10, None): ("rax, qword ptr [rdi + 0x10]", "rax, qword ptr [rsp + 0x88]"),
    },
    "update_buttons_background": {
        (R14, 0x10, None): ("rbx, qword ptr [r14 + 0x10]", "r14, qword ptr [r14 + 0x18]"),
        (BX, 0x10, None): ("r12, qword ptr [rbx + 0x10]", "rbx, qword ptr [rbx + 0x18]"),
    },
}


def conversion(m, ops, k, name, found):
    """Locate the standalone conversion or the caller's own checked clone."""
    pc, _, op, arg = ops[k - 1]
    eq(op, "call")
    target = int(arg, 16)
    names = [n for a, n in m.symbols if a == target]
    if any("::Node> as " in n and n.endswith("::GodotType>::from_ffi") for n in names):
        eq(target, m.find("::Node> as ", "::GodotType>::from_ffi"))
        return k - 1, None
    eq(any("::RawGd<" in n and n.endswith("::Node>>::check_rtti") for n in names), True)
    (start, source), = [
        (i, layout)
        for layout, loads in CLONE_LOADS[name].items()
        if not found or found[0].clone.source == layout
        for i in range(max(0, k - 18), k - 1)
        if ops[i][2:] == ("mov", loads[bool(found)])
    ]
    base, _, spill = source
    if name == "load_items" and not found:
        eq(ops[0][0] == m.find("::GraphwarRootNode as ", "::INode>::ready"), spill is not None)
        if base == R14:
            eq(ops[start + 1][2:], ("mov", "r14, qword ptr [r14 + 0x28]"))
    return start, CloneSite(pc, ops[k][0], k - 1 - start, source)


def sites(m):
    for name, (owner, ty, queries) in METHODS.items():
        target = m.wrappers[ty]
        helper = inner_return = receiver = None
        if isinstance(m, Player):
            owner = m.method(name)
            if ty == "GraphwarRootNode":
                if any(n.endswith(">::root_loader") for _, n in m.symbols):
                    helper = "root_loader"
                    outer = m.find("::GodotPlayerScreenHost", ">::root_loader")
            elif ty == "VBoxContainer" and any(
                n.endswith("::PlayerScreenHost>::vbox") for _, n in m.symbols
            ):
                helper = "vbox"
                outer = m.pick("::PlayerScreenHost>::vbox")
            if helper:
                ((inner, i),) = calls(m, outer, target)
                # Verify which receiver supplies the raw Node pair. The current
                # vbox gets a controller argument. Older helpers used host fields.
                if helper == "vbox":
                    choices = {(DX, 0x10): "[rdx + 0x10]", (SI, 0x18): "[rsi + 0x18]"}
                else:
                    choices = {(DI, 0): "[rdi]", (DI, 0x18): "[rdi + 0x18]"}
                (receiver,) = (
                    key for key, operand in choices.items()
                    if any(op == "mov" and arg.endswith("ptr " + operand) for _, _, op, arg in inner[:i])
                )
                inner_return = inner[i + 1][0]
                target = outer
        found = []
        for ops, j in calls(m, owner, target):
            # Run the literal load and argument moves, including saved expect() arguments.
            k = next(
                k for k in range(j - 1, -1, -1)
                if ops[k][2] == "lea" and "[rip " in ops[k][3]
            )
            setup = ops[k:j]
            if any(x[2:] == ("xor", "esi, esi") for x in setup):
                continue  # Duplicate branch for a null receiver.
            assert all(x[2] in ("mov", "lea") for x in setup), setup
            stop = None
            if name == "ready":
                stop = next(a for a, _, op, _ in ops[j + 1:] if op == "call")
            inline_box = isinstance(m, Player) and ty == "VBoxContainer" and not helper
            location = clone = None
            if inline_box:
                # Execute the Node conversion and verify its actual output,
                # rather than overwriting the query's two receiver registers.
                k, clone = conversion(m, ops, k, name, found)
                location = location_load(ops, j)
                if clone:
                    # Only standalone load_items loads its Location on the failure edge.
                    if clone.source[0] == DI:
                        eq(location, None)
                    else:
                        eq(location is not None and ops[k][0] <= location[0] < clone.check, True)
                        location = None
            elif isinstance(m, Player) and (owner, SCREEN_REFRESH) in m.symbols:
                # Start at the real refresh entry with a controller in rsi.
                # Its cloned pair must reach the query without intervention.
                eq((name, ty, helper), ("skin_button_pressed", "GraphwarRootNode", None))
                (i,) = [
                    at for pc, sym in m.symbols if sym.endswith("::Node>>::check_rtti")
                    for _, at in calls(m, owner, pc) if at < k
                ]
                k = 0
                clone = CloneSite(ops[i][0], ops[i + 1][0], i, (SI, 0x10, None))
            found.append(
                Site(
                    ops[k][0], ops[j][0], receiver, inner_return or ops[j + 1][0], stop,
                    inline_box, location, clone,
                )
            )
        eq(len(found), len(queries))
        for query, site in zip(queries, found):
            yield (name, query, ty), site


class Lookup:
    def __init__(self, path):
        self.m = m = Player(path) if path else Original()
        m.no_root = False
        m.watch(m.unwrap, self.failure)
        if path:
            m.watch(m.one("core::option::expect_failed"), self.failure)
        m.hook(m.fmt, self.panic)
        self.host = m.alloc(0x200)
        self.sites = dict(sites(m))
        for ty, pc in m.wrappers.items():
            m.watch(pc, lambda u, _, *args, ty=ty: self.begin(u, ty))
        for pc in {site.call for site in self.sites.values()}:
            m.watch(pc, self.receiver)
        for pc in {site.after for site in self.sites.values()}:
            m.watch(pc, self.returned)
        for pc in {site.stop for site in self.sites.values()} - {None}:
            m.watch(pc, self.stored)

    def receiver(self, u, pc, *_):
        eq(pc, self.site.call)
        if self.site.inline_box or self.site.clone:
            return
        if self.site.receiver:
            register, offset = self.site.receiver
            self.m.wr(self.host + offset, words(6, 1006))
            u.reg_write(register, self.host)
        else:
            u.reg_write(SI, 6)
            u.reg_write(DX, 1006)

    def begin(self, u, ty):
        m = self.m
        if self.site.clone:
            eq(m.pending_clone, None)
        eq((ty, u.reg_read(SI), u.reg_read(DX)), (self.ty, 6, 1006))
        eq(m.rd(u.reg_read(CX), u.reg_read(R8)), self.query.encode())
        eq(m.rq(u.reg_read(SP)), self.site.after)
        eq(self.out, None)
        self.out = u.reg_read(DI)
        self.before = m.rd(self.out, 32)

    def returned(self, u, pc, *_):
        eq(pc, self.site.after)
        self.raw = self.m.rd(self.out, 8)
        eq(self.raw, words(0))
        eq(self.m.rd(self.out + 8, 24), self.before[8:])

    def stored(self, u, pc, *_):
        eq(self.query, "ChatPopUp")
        eq(self.m.rq(self.host + 0xF8), 0)
        raise Done("stored", b"", "-")

    def failure(self, u, pc, *_):
        eq(self.pending, None)
        self.pending = u.reg_read(DI if pc == self.m.unwrap else DX), pc == self.m.unwrap

    def panic(self, u):
        # Rust fmt::Arguments stores either a literal length tag or an argument list.
        m = self.m
        data, args, loc = (u.reg_read(r) for r in (DI, SI, DX))
        eq(self.pending, (loc, bool(args & 1)))
        eq(m.rd(m.rq(loc), m.rq(loc + 8)), b"src/graphwar_player_screen_control.rs")
        position = f"{m.u32(loc + 16)}:{m.u32(loc + 20)}"
        if args & 1:
            raise Done("unwrap", m.rd(data, args >> 1), position)
        eq(m.rd(data, 2), b"\xc0\x00")
        s = m.rq(args)
        raise Done("expect", m.rd(m.rq(s), m.rq(s + 8)), position)

    def prepare_clone(self, name):
        m = self.m
        base, offset, spill = self.site.clone.source
        if base == SI:
            m.uc.reg_write(DI, self.host + 0x80)
            m.wq(self.host + 0x80, 0)
        m.uc.reg_write(base, self.host)
        m.wr(self.host + offset, words(6, 1006))
        first = self.sites[name, METHODS[name][2][0], self.ty]
        if self.site != first:
            # Replay the first prelude up to check_rtti to populate the
            # saved Node pointer or the registers retained across queries.
            m.uc.reg_write(SP, m.stack)
            eq(first.clone.source, self.site.clone.source)
            if spill:
                m.wq(m.stack + spill, self.host)
            m.uc.emu_start(first.start, first.clone.check, count=first.clone.steps)
            eq(m.uc.reg_read(IP), first.clone.check)
            if name == "load_items":
                # The next lookup must restore the controller from the stack.
                m.uc.reg_write(base, 0)
        m.pending_clone = self.host + offset, self.site.clone.after

    def run(self, key, wrong_class):
        m = self.m
        _, self.query, self.ty = key
        self.site = self.sites[key]
        self.out = self.raw = self.pending = None
        m.visits, m.casts, m.entries, m.log = [], [], [], []
        other = self.query[:-1] + "!"
        m.names = {i: self.query if wrong_class and i in (2, 3, 7) else other for i in range(1, 8)}
        m.compatible = set() if wrong_class else {2, 3, 7}
        m.wr(m.stack - 0x1000, b"\xaa" * 0x2000)
        m.wr(self.host, b"\xcc" * 0x200)
        m.uc.reg_write(BX, self.host)
        if self.site.clone:
            self.prepare_clone(key[0])
        elif self.site.inline_box:
            m.uc.reg_write(DI, 6)
            m.uc.reg_write(SI, 1006)
            if self.site.location_load:
                m.uc.emu_start(*self.site.location_load, count=1)
        try:
            m.enter(self.site.start)
        except Done as exc:
            result = exc.args
        else:
            raise AssertionError((key, hex(self.site.call), "no panic or optional store"))
        eq(m.visits, [2, 4, 7, 3, 5, 6])
        eq(m.casts, [[i, self.ty] for i in (2, 7, 3)] if wrong_class else [])
        eq(self.raw, words(0))
        if isinstance(m, Player):
            eq(m.blocks, {})
        return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--player", type=Path, required=True, help="unstripped optimized Linux gdext build")
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", action="store_true", help="require the pre-fix named expect diagnostics")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O to retain oracle assertions")
    linux, player = Lookup(None), Lookup(args.player)
    eq(linux.sites.keys(), player.sites.keys())
    locations = set(), set()
    for key in linux.sites:
        name, query, _ = key
        missing = None
        for wrong_class in (False, True):
            a, b = linux.run(key, wrong_class), player.run(key, wrong_class)
            eq(a[:2], ("stored", b"") if name == "ready" else ("unwrap", UNWRAP))
            wanted = ("expect", query.encode()) if args.previous and name != "ready" else a[:2]
            eq(b[:2], wanted)
            if name != "ready":
                locations[0].add(a[2])
                locations[1].add(b[2])
            if wrong_class:
                eq((a[2], b[2]), missing)
            else:
                missing = a[2], b[2]
        print(name, query, hex(linux.site.call), a[0], a[2], hex(player.site.call), b[0], b[2])
    eq(tuple(map(len, locations)), (12, 8 if args.previous else 12))
    print("12 required + 1 optional, wrong name and wrong class, 26 paired None tags")


if __name__ == "__main__":
    main()
