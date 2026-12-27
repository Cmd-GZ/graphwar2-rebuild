#!/usr/bin/env python3
"""Run the four Linux F1 node queries in both images, from call/jmp to return.

Arguments at this boundary are supplied from the static literal scan and a
synthetic tree. Engine method caches, ptrcall results, RTTI and membership are
mocked. Actual guest get_tree, get_root, traversal and owned_cast run. No
outer callback or caller-side unwrap is executed. --cross adds static checks.
"""

import argparse
from collections import Counter
from pathlib import Path

from gdext_layout import player_layout
from linux_oracle import REF_DIR
import node_query_sites as sites
from player_machine import CX, DI, DX, IP, R8, SI, SP, Machine
from replay_owner import eq, words
from screen_lifetime import PlayerNodes, ignore

CHILDREN = {1: (2, 3, 6), 2: (4, 8), 3: (5,), 4: (7,)}
ORDER = [2, 4, 7, 8, 3, 5, 6]
CASES = {
    "early": 2,
    "deep": 7,
    "sibling": 3,
    "last": 6,
    "wrong-class": 0,
    "wrong-name": 0,
    "detached": None,
    "window": None,
}


class Panic(Exception):
    pass


def window_unwrap(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    (position,) = [
        (i, s.index("unwrap()") + 1) for i, s in enumerate(lines, 1)
        if "node.get_tree().get_root().unwrap()" in s
    ]
    return position


class Tree(PlayerNodes):
    counts = sites.COUNTS

    def lookup_sites(self, path):
        return sites.linux(self) if self.original else sites.player(self, path)

    def __init__(self, path=None, *, source=None):
        self.window_location = (8, 62) if path is None else window_unwrap(
            source or Path(__file__).resolve().parents[2] / "src/graphwar_nodes.rs"
        )
        self.original = path is None
        self.cache_calls = []
        if self.original:
            Machine.__init__(self, REF_DIR / "game/libgraphwarrust.so", reference=True)
            self.entries, rec, self.queries = self.lookup_sites(path)
            for slot, fn in [
                (0x9BA808, self.children),
                (0x9BA810, self.count),
                (0x9BA818, lambda u: u.reg_read(DI)),
                (0x9BA6A8, ignore),
                (0x9BA820, lambda u: self.rq(u.reg_read(DI))),
                (0x9BA828, self.display),
                (0x9BC380, self.register),
            ]:
                self.hook(self.rq(slot), fn)
            for addr in (0x405A60, 0x4068F0, 0x889F50, 0x889E80):
                self.hook(addr, self.rtti_check)
            self.hook(0x407DC0, self.window)
            self.hook(0x44CCC0, self.to_node)
            self.hook(0x409070, self.cast)
            self.hook(0x8C68E0, self.cache)
            self.hook(self.rq(0x9BA698), self.panic)
            table = self.rq(0x9BA6B0)
            eq(table, 0x9C18F0)
            self.scene_cache = table + 0x13B8
            self.wr(table + 0x14F0, b"\1")
        else:
            layout = player_layout(path, arch="x86_64")
            super().__init__(path)
            eq(self.rq(layout.got), layout.binding)
            eq(self.pick("::BindingStorage>::storage::BINDING"), layout.binding)
            self.entries, rec, self.queries = self.lookup_sites(path)
            for pc, name in self.symbols:
                if name.endswith(("::Node>>::check_rtti", "::SceneTree>>::check_rtti")):
                    self.hook(pc, self.rtti_check)
                if "::Window>>::owned_cast::<" in name and name.endswith("::Node>"):
                    self.hook(pc, self.window)
            self.hook("core::panicking::panic_fmt", self.panic)
            table = layout.binding
            self.wr(table + layout.live, b"\1")
            self.setup_methods(layout)
        for off, fn in [
            (0x410, self.ptrcall),
            (0x460, lambda u: u.reg_read(DI) + 1000),
            (0x3D8, self.element),
            (0x1228, self.drop_name),
            (0xC10, self.drop_array),
        ]:
            stub = self.alloc(16)
            self.wq(table + off, stub)
            self.hook(stub, fn)
        for pc in self.entries:
            self.watch(pc, lambda u, a, *_: self.log.append(("entry", self.entries[a])))
        for pc in rec:
            self.watch(pc, lambda u, a, *_: self.log.append(("rec", rec[a], u.reg_read(SI))))
        self.out = self.alloc(40)
        self.classes = {}
        for pc, ty in self.entries.items():
            (body,) = (a for a in rec if rec[a] == ty)
            print(ty, hex(pc), "->", hex(body))

    def setup_methods(self, layout):
        scene = layout.table("scene")
        if layout.mode == "eager":
            self.scene_cache = None
            cache = self.alloc(0x12700)
            self.wq(scene, 0)
            self.wq(layout.eager_ptr_slot("scene"), cache)
            self.wq(cache + 0x12630, 10006)
            self.wq(cache + 0x10918, 10009)
        elif layout.mode == "lazy":
            self.wr(scene, words(1, 0))
            self.scene_cache = scene + 0x50
            entries = {
                pc for pc, name in self.symbols
                if "::lazy_keys::ClassMethodKey," in name and name.endswith(">::rustc_entry")
            }
            if not entries:
                raise ValueError("missing lazy class method cache")
            for pc in entries:
                self.hook(pc, self.cache)
        else:
            raise ValueError(("unknown class binding", layout.mode))

    def cache(self, u):
        # Only simulate a hit after checking the exact table and method key.
        eq(u.reg_read(SI), self.scene_cache)
        key = u.reg_read(DX)
        name = self.rd(self.rq(key + 16), self.rq(key + 24))
        owner, signature, method = {
            b"get_tree": (b"Node", 0xB05C0483, 10006),
            b"get_root": (b"SceneTree", 0x68BC79ED, 10009),
        }[name]
        eq((self.rd(self.rq(key), self.rq(key + 8)), self.rq(key + 32)), (owner, signature))
        self.cache_calls.append(name)
        value = self.alloc(8)
        self.wq(value, method)
        self.wr(u.reg_read(DI), words(0, value + 8))
        return u.reg_read(DI)

    def rtti_check(self, u):
        if u.reg_read(IP) in (0x889F50, 0x889E80) and self.original:
            assert self.rq(u.reg_read(DI)) in (6, 9)
        else:
            assert self.rd(u.reg_read(SI), u.reg_read(DX)) in (
                b"validated_object",
                b"cast",
                b"clone",
                b"upcast_ref",
            )

    def ptrcall(self, u):
        obj = u.reg_read(SI)
        eq(u.reg_read(DI), 10000 + obj)
        self.log.append(("ptrcall", obj))
        value = {6: 9, 9: 1}[obj]
        self.wq(u.reg_read(CX), 0 if self.case == {6: "detached", 9: "window"}[obj] else value)

    def panic(self, u):
        loc = u.reg_read(DX)
        filename = self.rd(self.rq(loc), self.rq(loc + 8))
        pos = self.u32(loc + 16), self.u32(loc + 20)
        n = u.reg_read(SI)
        eq(n & 1, 1)
        msg = self.rd(u.reg_read(DI), n >> 1)
        if self.case == "detached":
            assert filename.endswith(b"/src/classes/type_safe_replacements.rs")
            eq(pos, (88, 32))
            assert msg.startswith(b"node outside scene tree") and b"get_tree_or_null" in msg
        else:
            eq(self.case, "window")
            eq(filename, b"src/graphwar_nodes.rs")
            eq(pos, self.window_location)
            eq(msg, b"called `Option::unwrap()` on a `None` value")
        raise Panic(msg)

    def window(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), (1, 1001))
        self.wr(u.reg_read(DI), words(0, 1, 1001))
        return u.reg_read(DI)

    def children(self, u):
        eq(u.reg_read(DX), 0)
        self.wq(u.reg_read(DI) + 16, self.rq(u.reg_read(SI)))

    def count(self, u):
        return len(CHILDREN.get(self.rq(u.reg_read(DI) + 16), ()))

    def element(self, u):
        obj = CHILDREN[self.rq(u.reg_read(DI))][u.reg_read(SI)]
        self.log.append(("visit", obj))
        return obj

    def drop_array(self, u):
        self.log.append(("array", self.rq(u.reg_read(DI))))

    def cast(self, u):
        obj = self.rq(u.reg_read(DI))
        (ty,) = (n for n, idx in self.classes.items() if idx == u.reg_read(SI))
        self.log.append(("cast", obj, ty))
        return int(obj in self.compatible)

    def invoke_query(self, q):
        u = self.uc
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
        self.wr(self.out, b"\xaa" * 40)
        self.wr(sp - 0x2000, b"\xcc" * 0x2000)
        self.wq(sp - 8, self.RET_SENTINEL)
        eq(self.rd(q.site, 1), b"\xe9" if q.tail else b"\xe8")
        stop = self.RET_SENTINEL if q.tail else q.site + 5
        # Linux specializes Setup to the fixed string. Supply invalid name arguments.
        args = (sp - 8 if q.tail else sp, self.out, 6, 1006, q.ptr, len(q.name) if q.ptr else 0x1234)
        for reg, val in zip((SP, DI, SI, DX, CX, R8), args):
            u.reg_write(reg, val)
        u.emu_start(q.site, stop, count=50000)
        eq((u.reg_read(IP), u.reg_read(SP)), (stop, sp))
        return self.rd(self.out, 40), b"\xaa" * 40

    def run(self, q, case):
        target = CASES[case]
        self.case, self.log = case, []
        self.cache_calls.clear()
        name = q.name
        other = name[:-1] + "!"
        self.names = {i: name for i in range(1, 9)}
        self.names.update({4: other, 8: name + "!", 5: "!" + name})
        if case == "wrong-name":
            self.names = dict.fromkeys(self.names, other)
        self.compatible = {1, 2, 3, 6, 7} if case == "wrong-name" else {1, target}
        if case in ("early", "deep"):
            self.compatible.add(3)
        try:
            after, before = self.invoke_query(q)
            assert target is not None
            result = words(0)
            if target:
                result = words(1, target, target + 1000) + (
                    words(0) if q.ty.startswith("Graphwar") else b""
                )
            eq(after, result + before[len(result) :])
            raw = after[: len(result)]
        except Panic as exc:
            eq(target, None)
            raw = exc.args
        eq(self.blocks, {})
        start = [("entry", q.ty), ("ptrcall", 6)]
        if case != "detached":
            start.append(("ptrcall", 9))
        if self.scene_cache is not None:
            expected = [b"get_tree"] if case == "detached" else [b"get_tree", b"get_root"]
            eq(self.cache_calls, expected)
        if target is None:
            eq(self.log, start)
        else:
            start.append(("rec", q.ty, 1))
            eq(self.log[: len(start)], start)
            visits = ORDER[: ORDER.index(target) + 1] if target else ORDER
            eq([x[1] for x in self.log if x[0] == "visit"], visits)
            eq(
                [x for x in self.log if x[0] == "cast"],
                [("cast", i, q.ty) for i in visits if i in (2, 3, 6, 7) and case != "wrong-name"],
            )
        return raw, self.log

    def execute(self):
        unique = sorted({q for group in self.queries.values() for q in group})
        results = {q: [self.run(q, c) for c in CASES] for q in unique}
        eq(set(self.classes), set(self.counts))
        print(len(unique), "distinct inner branch/name samples x", len(CASES), "cases")
        return results


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument(
        "--player", type=Path, required=True, help="unstripped optimized Linux gdext library"
    )
    ap.add_argument(
        "--cross",
        action="store_true",
        help="verify 2.0.60 Mac and Android static type/caller evidence",
    )
    ap.add_argument(
        "--source", type=Path, help="matching graphwar_nodes.rs for a historical player build"
    )
    ap.add_argument(
        "--inline-grid", action="store_true",
        help="verify the nine inlined Rust 1.96.0 shop queries using --source and its sibling",
    )
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    linux, player = Tree(), Tree(args.player, source=args.source)
    if args.inline_grid:
        if args.source is None:
            ap.error("--inline-grid requires --source and its matching graphwar_player_screen_control.rs")
        from node_query_inlined import inline_grid
        player.queries = inline_grid(player, args.source)
    a, b = [Counter({key: len(v) for key, v in m.queries.items()}) for m in (linux, player)]
    extras = {
        ("graphwar_player_screen_control::GraphwarPlayerScreenControl::new", "Control", name)
        for name in ("SkinBlock", "PendingBlock")
    }
    # The offline host queries the root when it sets the FX icon. The live
    # process already has the root. Require this extra path exactly when the
    # optimized library retains the separate trait method.
    owner = "graphwar_function_input::GraphwarFunctionInput"
    method = "set_fx_button_icon_mode"
    host = "graphwar_function_input::FunctionInputHost"
    symbol = f"<gw2_rebuild::{owner} as gw2_rebuild::{host}>::{method}"
    fx = [pc for pc, name in player.symbols if name == symbol]
    if fx:
        eq(len(fx), 1)
        extras.add((f"{owner}::{method}", "GraphwarRootNode", "GraphwarRootNode"))
    expected = Counter(extras)
    if not player.holder_names:
        raise ValueError("Missing capture paths to the two platform holders")
    eq((a - b, b - a), (Counter(), expected))
    left, right = linux.execute(), player.execute()
    paired = set()
    for key, paths in player.queries.items():
        if key in extras:
            print("additional", *key)
            continue
        # Repeated names within a method describe indistinguishable inputs.
        # Compare every result in the group rather than assuming branch order.
        for q in paths:
            paired.add(q)
            for ref in linux.queries[key]:
                eq(left[ref], right[q])
    print(
        a.total(),
        "reference paths,",
        len(paired),
        "distinct player samples paired,",
        len(right) - len(paired),
        "additional samples",
    )
    print("Some 24/32 bytes, None tag 8 bytes, DFS/casts/drops, detached and missing-window panic")
    if args.cross:
        sites.cross(linux.queries)


if __name__ == "__main__":
    main()
