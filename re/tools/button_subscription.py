#!/usr/bin/env python3
"""Linux button wiring probe. Synthetic tree, Godot ABI and terminal dispatch only."""

import argparse
import hashlib
from pathlib import Path
import struct
from collections import defaultdict
import re
import subprocess

from capstone import Cs, CS_ARCH_X86, CS_ARCH_ARM64, CS_MODE_64
from unicorn import UC_HOOK_CODE

from function_button_oracle import Buttons
from gdext_layout import linux_player_layout
from graphwar_nodes_oracle import CHILDREN
from linux_oracle import REF_DIR, _require as check
from player_machine import Machine, DI, SI, DX

MUT = (1 << 64) - 1
MANAGERS = ("button_manager::ButtonManager", "function_button_manager::FunctionButtonManager")
PATHS = [[1, 2, 4, 7, 3, 5, 6], [2, 4, 7]]


def q(*words):
    return struct.pack("<" + "Q" * len(words), *words)


def eq(actual, expected):
    check(actual == expected, ("got", actual, "expected", expected))


class Wiring:
    def init_probe(self):
        self.events, self.managers = [], []
        self.routes = []
        self.observed_paths = [[], []]
        self.active_manager = None

    def visit(self, owner, node):
        if owner not in self.managers:
            self.managers.append(owner)
        i = self.managers.index(owner)
        eq(self.rq(owner), 1)
        eq(self.rq(owner + 16), MUT)
        self.observed_paths[i].append(node)
        self.active_manager = owner
        self.events.append(("dfs", i, node))

    def observe(self, kind, node=0):
        owner = self.active_manager
        eq(self.rq(owner + 16), MUT)
        self.events.append((kind, self.managers.index(owner), node, self.rq(owner)))

    def engine_bind(self, uc):
        node = self.rq(uc.reg_read(SI))
        self.observe("bind", node)
        Buttons.bind_button(self, uc)

    def owner_check(self, compatible, previous):
        eq(self.observed_paths, PATHS)
        eq(self.managers, [self.general, self.keypad])
        eq(self.rd(self.keypad + 64, 24), self.input)
        expected = []
        ids = []
        for i, owner in enumerate(self.managers):
            size = self.sizes[owner] if isinstance(self, Buttons) else self.blocks[owner][0]
            eq(size, [64, 88][i])
            nodes = [n for n in PATHS[i][1:] if n in compatible]
            ids.append(nodes)
            eq(Buttons.buttons(self, owner), nodes)
            eq(self.rd(owner, 24), q(1 + len(nodes), 1, 0))
            expected += [("dfs", i, node) for node in PATHS[i]]
            for count, node in enumerate(nodes, 2):
                record = [("bind", i, node, count), ("box", i, 0, count)]
                expected.extend(reversed(record) if previous else record)
                expected.append(("release", i, 0, count))
        eq(self.events, expected)
        eq(sorted(self.button), sorted(ids[0]))
        for n in ids[0]:
            b = self.button[n]
            owners = [self.general] + ([self.keypad] if n in ids[1] else [])
            eq(self.rq(b + 72), len(owners))
            for j, owner in enumerate(owners):
                a = self.rq(b + 64) + 16 * j
                box, vt = self.rq(a), self.rq(a + 8)
                eq(self.rq(box), owner)
                eq(self.rd(vt + 8, 16), q(8, 8))
                check(self.rq(vt) and self.rq(vt + 32))
                self.routes.append((n, owner, box, vt))
        return ids

    def check_callbacks(self):
        # Replace only the terminal send closures. Run both actual subscriber FnMut
        # entries via their installed vtables, then their drop glue (not the button).
        sink, table = self.alloc(8), self.alloc(40)
        self.wr(table + 32, q(sink))
        seen = []

        def record(uc):
            owner = uc.reg_read(DI)
            eq(self.rq(owner + 16), MUT)
            seen.append((owner, self.rd(uc.reg_read(SI), uc.reg_read(DX))))

        self.hook(sink, record)
        for owner in self.managers:
            self.wr(owner + 48, q(owner, table))
        for text in (b"fire", b"toggle_chat", b"exit_play", b"save_screenshot"):
            p = self.alloc(len(text))
            self.wr(p, text)
            for _, owner, box, vt in self.routes:
                seen.clear()
                self.invoke(self.rq(vt + 32), box, p, len(text))
                eq(seen, [(owner, text)] if owner == self.general or text == b"fire" else [])
                eq(self.rq(owner + 16), 0)
        for _, owner, box, vt in self.routes:
            before = self.rq(owner)
            self.invoke(self.rq(vt), box)
            eq(self.rq(owner), before - 1)
        eq([self.rq(m) for m in self.managers], [1, 1])


class Original(Wiring, Buttons):
    def __init__(self, compatible):
        self.init_probe()
        super().__init__(compatible)

    def invoke(self, pc, *args, **kwargs):
        if pc == 0x3A3584:
            for finder in (0x3AACA0, 0x3F00B0):
                self.trace(finder, lambda u, _: self.visit(u.reg_read(DI) - 24, u.reg_read(SI)))
            for call in (0x3A3873, 0x3F03F8):
                self.trace(call, self.box)
            for call in (0x3A38CA, 0x3F0457):
                self.trace(call, lambda *_: self.observe("release"))
            self.hook(0x4098F0, self.engine_bind)
        return super().invoke(pc, *args, **kwargs)

    def box(self, u, pc):
        eq([u.reg_read(DI), u.reg_read(SI)], [8, 8])
        self.observe("box")


class Player(Wiring, Machine):
    def hook(self, pc, func):
        if isinstance(pc, str):
            pc = self.pick(pc)
        if pc not in self.hooks:
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)
        self.hooks[pc] = func

    def wq(self, addr, value):
        self.wr(addr, q(value))

    def __init__(self, path):
        super().__init__(path)
        # Read the actual BorrowState Result before installing the synthetic guard.
        state, out = self.alloc(32), self.alloc(32)
        self.wr(state, q(0, 1, 0, 0))
        eq(self.invoke(self.pick("::BorrowState>::decrement_mut"), out, state), out)
        eq(self.rd(state, 32), q(0, 0, 0, 0))
        self.release_tag = self.rq(out)
        check(self.release_tag in (3, MUT), self.release_tag)
        # Make the already-translated decrement entry see its new hook.
        self.uc.ctl_flush_tb()
        self.guard = self.alloc(32)
        self.wq(self.guard + 24, 42)
        for site in self.sites(
            "<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::node::re_export::Node>>::check_rtti"
        ):
            self.hook(site, lambda _: None)
        self.hook("::Node>::get_children_full", self.children)
        self.hook("::AnyArray>::len", self.count)
        self.hook("godot_core::builtin::to_i64", lambda u: u.reg_read(DI))
        self.hook("::BindingStorage>::ensure_main_thread", lambda _: None)
        # An inlined FromGodot conversion calls the raw FFI conversion directly.
        for suffix, callback in [
            ("::Node> as godot_core::meta::godot_convert::FromGodot>::from_variant", self.to_node),
            ("::Node> as godot_core::meta::traits::GodotFfiVariant>::ffi_from_variant", self.raw_node),
        ]:
            for pc, sym in self.symbols:
                if sym.endswith(suffix):
                    self.hook(pc, callback)
        self.hook("::Node>>::owned_cast::<gw2_rebuild::graphwar_button::GraphwarButton>", self.cast)
        self.hook("::GraphwarButton>>::bind_mut", self.engine_bind)
        self.hook("::BorrowState>::decrement_mut", self.release)
        self.layout = linux_player_layout(self, path)
        table = self.layout.binding
        self.wr(table + self.layout.live, b"\x01")
        for offset, f in [(0x3D8, self.element), (0xC10, lambda _: None)]:
            ptr = self.alloc(8)
            self.wq(table + offset, ptr)
            self.hook(ptr, f)
        self.ctors = []
        for name in MANAGERS:
            (ctor,) = {
                pc
                for pc, sym in self.symbols
                if sym.startswith("<gw2_rebuild::" + name) and ">::new" in sym and "closure#" not in sym
            }
            self.ctors.append(ctor)
            # The compiler may keep the recursive finder, or only its child visitor.
            direct = {
                pc
                for pc, sym in self.symbols
                if sym.startswith("<gw2_rebuild::" + name)
                and (sym.endswith(">::find_buttons") or ">::find_buttons::" in sym)
                and "closure#" not in sym
            }
            visitor = {
                pc
                for pc, sym in self.symbols
                if ">::for_each_child" in sym and name in sym and ">::find_buttons" in sym
            }
            (find,) = direct or visitor
            self.uc.hook_add(
                UC_HOOK_CODE, self.find_root if direct else self.find_child, begin=find, end=find
            )
        allocator = self.one("__rustc::__rust_alloc")
        self.alloc_impl = self.hooks[allocator]
        self.hook(allocator, self.allocate)

    def setup(self, compatible):
        self.init_probe()
        self.compatible = compatible
        self.button = {}
        self.input = q(990, 1990, 0)
        inp = self.alloc(24)
        self.wr(inp, self.input)
        self.general = self.invoke(self.ctors[0], 1, 1001, 1, 2)
        self.keypad = self.invoke(self.ctors[1], 2, 1002, inp, 3, 4)
        eq(self.rd(self.general + 48, 16), q(1, 2))
        eq(self.rd(self.keypad + 48, 16), q(3, 4))

    def find_root(self, u, *_):
        node = u.reg_read(SI)
        eq(u.reg_read(DX), 1000 + node)
        self.visit(u.reg_read(DI) - 24, node)

    def find_child(self, u, *_):
        self.visit(u.reg_read(SI) - 24, self.rq(u.reg_read(DI)))

    def allocate(self, u):
        if (u.reg_read(DI), u.reg_read(SI)) == (8, 8):
            self.observe("box")
        return self.alloc_impl(u)

    def children(self, u):
        eq(u.reg_read(DX), 0)
        self.wq(u.reg_read(DI) + 16, self.rq(u.reg_read(SI)))

    def count(self, u):
        self.parent = self.rq(u.reg_read(DI) + 16)
        return len(CHILDREN.get(self.parent, []))

    def element(self, u):
        return CHILDREN[self.parent][u.reg_read(SI)]

    def raw_node(self, u):
        n = u.reg_read(SI)
        check(n in CHILDREN or n in PATHS[0], n)
        self.wr(u.reg_read(DI), q(2, n, n + 1000))

    def to_node(self, u):
        n = u.reg_read(DI)
        u.reg_write(DX, 1000 + n)
        return n

    def cast(self, u):
        n = u.reg_read(SI)
        eq(u.reg_read(DX), n + 1000)
        self.wr(u.reg_read(DI), q(int(n not in self.compatible), n, n + 1000, 0))

    def release(self, u):
        eq(u.reg_read(SI), self.guard + 16)
        self.observe("release")
        self.wq(u.reg_read(DI), self.release_tag)


# Each row has entry, recursive finder, call finder, bind, allocate, release.
TARGETS = {
    "macos/libgraphwarrust-x86_64.dylib": (
        "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6",
        (0x4C000, 0x4BE50, 0x4C0D9, 0x4C132, 0x4C17B, 0x4C1D2),
        (0x63F70, 0x63DC0, 0x6403B, 0x64092, 0x640DE, 0x64135),
    ),
    "macos/libgraphwarrust-arm64.dylib": (
        "a3569009a5f1aea6eaecd37d41633d8aaa8659779828967d46103243fb33ed31",
        (0x4BA98, 0x4B8D8, 0x4BB24, 0x4BB88, 0x4BBB8, 0x4BBFC),
        (0x4CC30, 0x4CA70, 0x4CCDC, 0x4CD40, 0x4CD70, 0x4CDB4),
    ),
    "steam/android-2.0.60/libgraphwarrust.so": (
        "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
        (0x39A6F0, 0x3A1A6C, 0x39ADA8, 0x39AE0C, 0x39AE3C, 0x39AE80),
        (0x42464C, 0x424494, 0x4246F8, 0x42475C, 0x42478C, 0x4247D0),
    ),
}


def inspect(path, pin, *sites):
    blob = path.read_bytes()
    check(hashlib.sha256(blob).hexdigest() == pin, path)
    android = path.suffix == ".so"
    intel = "x86_64" in path.name
    # Matched images only. Android .text is at VA 0x3497c0, file offset 0x3457c0.
    delta = 0x4000 if android else 0
    cs = Cs(CS_ARCH_X86, CS_MODE_64) if intel else Cs(CS_ARCH_ARM64, 0)
    names = defaultdict(list)
    for line in subprocess.check_output(
        ["llvm-nm", "-C", "--defined-only", path], text=True
    ).splitlines():
        if line and re.match("[0-9a-f]{16} ", line):
            address, kind, symbol = line.split(" ", 2)
            names[int(address, 16)].append(re.sub(r"::h[0-9a-f]{16}$", "", symbol))

    def named(address, part):
        check(any(part in name for name in names[address]), (hex(address), part, names[address]))

    def decode(start, end):
        data = blob[start - delta : end - delta]
        return [(i, m, op) for i, _, m, op in cs.disasm_lite(data, start)]

    def calls(code):
        return {
            i: int(op.lstrip("#"), 16)
            for i, m, op in code
            if m in ("bl", "call") and op.lstrip("#").startswith("0x")
        }

    for i, (entry, find, walk, bind, alloc, release) in enumerate(sites):
        cls = "graphwarrust::" + MANAGERS[i]
        owner = cls if android else "<" + cls + ">"
        named(entry, "GraphwarRootNode" if android and not i else owner + "::new")
        if android and not i:
            named(entry, "::ready")
        named(find, owner + "::find_buttons")
        nested = calls(decode(find, find + (0x1B8 if android else entry - find)))
        (recursive,) = [p for p, target in nested.items() if target == find]
        (cast,) = [
            p
            for p, target in nested.items()
            if any("::owned_cast" in symbol for symbol in names[target])
        ]
        if not android:
            named(nested[cast], "owned_cast::<graphwarrust::graphwar_button::GraphwarButton>")
        check(cast < recursive, (cast, recursive))
        code = decode(walk, release + 8)
        direct = calls(code)
        check(direct[walk] == find, direct)
        named(direct[bind], "RawGd")
        named(direct[bind], "::bind_mut")
        if not android:
            named(direct[bind], "GraphwarButton>>::bind_mut")
        named(direct[alloc], "__rustc::__rust_alloc")
        named(direct[release], "BorrowState" + ("::" if android else ">::") + "decrement_mut")
        check([p for p in direct if direct[p] == direct[alloc]] == [alloc], direct)
        cmp_ops = [m for p, m, op in code if bind < p < alloc]
        check("cmp" in cmp_ops and ("jne" if intel else "b.ne") in cmp_ops, cmp_ops)
        moves = [op for p, m, op in code if bind < p < alloc and m == "mov"]
        expected = ["edi, 8", "esi, 8"] if intel else ["w0, #8", "w1, #8"]
        check(moves[-2:] == expected, moves)
        print(
            path.name,
            MANAGERS[i],
            "cast/recursion/bind/alloc/release",
            *map(hex, [cast, recursive, bind, alloc, release]),
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--previous", type=Path, help="Check the reversed order before the fix")
    p.add_argument("--player", type=Path, help="Also run an optimized Linux player library")
    args = p.parse_args()
    for image, sites in TARGETS.items():
        inspect(REF_DIR / image, *sites)
    runs = []
    for path, previous in ((args.previous, True), (args.player, False)):
        if path:
            print("previous" if previous else "player", hashlib.sha256(path.read_bytes()).hexdigest())
            guest = Player(path)
            if not previous:
                for name, ctor in zip(MANAGERS, guest.ctors, strict=True):
                    owner = "<gw2_rebuild::" + name + ">"
                    eq(guest.one(owner + "::new"), ctor)
                    guest.one(owner + "::find_buttons")
            runs.append((guest, previous))
    for compatible in ({1, 2}, {1, 2, 3, 5, 6, 7}, set(range(1, 8))):
        original = Original(compatible)
        ids = original.owner_check(compatible, False)
        original.check_callbacks()
        for player, previous in runs:
            player.setup(compatible)
            eq(player.owner_check(compatible, previous), ids)
            player.check_callbacks()
        print("Linux subscriptions", ids, "callback captures", len(original.routes))


if __name__ == "__main__":
    main()
