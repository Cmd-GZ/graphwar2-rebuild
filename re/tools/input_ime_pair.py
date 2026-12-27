#!/usr/bin/env python3
"""Compare Linux gui_input, ownership, formatting and notification order in Unicorn.

Both native bodies run up to the engine APIs. Godot class membership and input
properties are synthetic. Keep one other event owner, so unreference returns
false. No deferred method or OS IME is driven.
"""

import argparse
import json
import struct
from collections import Counter
from pathlib import Path
from unicorn import UC_HOOK_CODE

from loc_xrefs import Elf
from gdext_layout import linux_player_layout
from linux_oracle import ROOT, REF_DIR, _require as check
from player_machine import Machine, DI, SI, DX, CX, R8, R9, SP


def q(*args):
    return struct.pack(f"<{len(args)}Q", *args)


class Editor(Machine):
    def __init__(self, path=None):
        self.orig = path is None
        image = path or REF_DIR / "game/libgraphwarrust.so"
        super().__init__(image, reference=self.orig)
        section = Elf(image).by[".rodata"]
        self.rodata = range(section["addr"], section["addr"] + section["size"])

        def addr(pc, name):
            return pc if self.orig else self.pick(name)

        def hook(pc, fn):
            if pc not in self.hooks:
                self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)
            self.hooks[pc] = fn

        def sink(pc, suffix, fn):
            hook(addr(pc, suffix), fn)

        if self.orig:
            for slot, pc in [
                (0x9BAC98, 0x3C2530),
                (0x9BB2F8, 0x88DCC0),
                (0x9BA8B8, 0x88D750),
                (0x9BA5A0, 0x528070),
                (0x9BC350, 0x88D210),
                (0x9BC358, 0x88D4B0),
                (0x9BC360, 0x8A2170),
                (0x9BC368, 0x8A1EA0),
                (0x9BC370, 0x890BB0),
            ]:
                check(self.rq(slot) == pc, hex(slot))
            for pc, literal in [
                (0x19FC58, b"init_ref"),
                (0x29D921, b"unreference"),
                (0x1BFE73, b"clone"),
                (0x1C4341, b"^"),
            ]:
                check(self.rd(pc, len(literal)) == literal, hex(pc))
            for pc in (0x407350, 0x406460, 0x405D20, 0x406840):
                hook(pc, lambda u: 0)
            table, live = self.rq(0x9BA6B0), 0x14F0
            class_id = self.rq(0x9BB3C8)
            variant = self.rq(0x9BA720)
            drop = 0x47FB90
        else:
            layout = linux_player_layout(self, path)
            table, live = layout.binding, layout.live
            class_id = self.pick(
                "::InputEventKey as godot_core::obj::traits::GodotClass>::class_id"
            )
            variant = self.pick("::Variant as core::ops::drop::Drop>::drop")
            drop = self.base_guard_drop(self.pick("::GraphwarFunctionInput>::move_caret_right"))
            for pc, name in self.symbols:
                if any(
                    name.endswith("::" + kind + ">>::check_rtti")
                    for kind in ("LineEdit", "InputEvent", "InputEventKey", "RefCounted")
                ):
                    hook(pc, lambda u: 0)
        self.gui = addr(0x4FEDC0, "::ILineEdit>::gui_input")
        self.event, self.editor, self.line = self.alloc(16), self.alloc(128), self.alloc(16)
        self.event_pair = q(self.event, 71)
        self.wr(table + live, b"\x01")
        destroy = self.alloc(8)
        self.wr(destroy, b"\xc3")
        self.wr(table + 0x11E0, q(destroy))
        hook(destroy, lambda u: check(self.rq(u.reg_read(DI)) == self.class_token))
        self.class_token = self.alloc(8)
        hook(class_id, lambda u: 71)
        sink(0x8BC360, "::ClassId>::to_gstring", self.class_name)
        if self.orig:
            hook(0x3A0530, self.is_key)
        else:
            for pc in self.sites(
                "<godot_core::gen::classes::object::re_export::Object>::is_class::<&godot_core::builtin::strings::gstring::GString>"
            ):
                hook(pc, self.is_key)
        sink(0x88DCC0, "::RefCounted>::init_ref", lambda u: self.refs(u, 1))
        sink(0x88D750, "::RefCounted>::unreference", lambda u: self.refs(u, -1))
        for pc, suffix, key in (
            (0x88D210, "::InputEvent>::is_pressed", "pressed"),
            (0x88D4B0, "::InputEvent>::is_echo", "echo"),
            (0x8A2170, "::InputEventKey>::get_key_label", "label"),
            (0x8A1EA0, "::InputEventKey>::get_unicode", "unicode"),
        ):
            sink(pc, suffix, lambda u, k=key: self.prop(u, k))
        sink(
            0x4DDB40,
            "::GraphwarFunctionInput as godot_core::obj::traits::WithBaseField>::base_mut",
            self.base,
        )
        hook(drop, self.unbase)
        hook(variant, self.drop_variant)
        sink(0x3ECF80, "::LineEdit>::insert_text_at_caret::<&str>", self.insert)
        sink(0x39FE10, "::Object>::call_deferred::<&str>", self.defer)
        sink(0x890BB0, "::Control>::accept_event", self.accept)
        for name in ["alloc", "dealloc"]:
            pc = self.one("__rustc::__rust_" + name)
            fn = self.hooks[pc]
            hook(pc, lambda u, k=name, f=fn: self.mem(u, k, f))

    def class_name(self, u):
        check(self.rd(u.reg_read(DI), 2) == struct.pack("<H", 71))
        return self.class_token

    def event_arg(self, u):
        check(self.rd(u.reg_read(DI), 16) == self.event_pair)

    def is_key(self, u):
        self.event_arg(u)
        check(self.rq(u.reg_read(SI)) == self.class_token)
        self.ops.append("cast")
        return int(self.row["key"])

    def refs(self, u, delta):
        self.event_arg(u)
        self.ops.append("init_ref" if delta > 0 else "unreference")
        self.sites_seen.append((self.ops[-1], hex(self.rq(u.reg_read(SP)))))
        return int(delta > 0)

    def prop(self, u, key):
        self.event_arg(u)
        self.ops.append(key)
        if key == "unicode" and self.unicode_seq:
            return self.unicode_seq.pop(0)
        return self.row[key]

    def mem(self, u, name, fn):
        if name == "alloc":
            pointer = fn(u)
            size = u.reg_read(DI)
        else:
            pointer = u.reg_read(DI)
            size = u.reg_read(SI)
        self.ops.append((name, size))
        self.sites_seen.append((name, hex(self.rq(u.reg_read(SP)))))
        if name == "dealloc":
            check(pointer == self.insert_ptr, ("wrong string release", hex(pointer)))
            return fn(u)
        return pointer

    def base(self, u):
        check(self.guard is None and u.reg_read(SI) == self.editor)
        self.guard = u.reg_read(DI)
        self.wr(self.guard, q(0, 0, 0, self.line, 73))
        self.ops.append("base")

    def unbase(self, u):
        check(self.guard == u.reg_read(DI) and self.variant is None)
        self.guard = None
        self.ops.append("unbase")

    def insert(self, u):
        check(u.reg_read(DI) == self.guard + 24)
        p, n = u.reg_read(SI), u.reg_read(DX)
        check(n in (1, 2))
        if p in self.blocks:
            check(self.blocks[p][0] >= n)
            storage = "heap"
        else:
            check(p in self.rodata and n == 1)
            if self.orig:
                check(p == 0x1C4341)
            storage = "literal"
        self.insert_ptr = p
        self.ops.append(("insert", self.rd(p, n).decode(), storage))
        self.sites_seen.append(("insert", hex(self.rq(u.reg_read(SP)))))

    def defer(self, u):
        check(u.reg_read(SI) == self.guard + 24 and self.variant is None)
        check((u.reg_read(CX), u.reg_read(R8), u.reg_read(R9)) == (15, 8, 0))
        check(self.rd(u.reg_read(DX), 15) == b"force_update_cb")
        self.variant = u.reg_read(DI)
        self.wr(self.variant, bytes(24))
        self.ops.append("defer")

    def drop_variant(self, u):
        check(u.reg_read(DI) == self.variant)
        self.variant = None
        self.ops.append("drop_variant")

    def accept(self, u):
        check(u.reg_read(DI) == self.guard + 24)
        self.ops.append("accept")

    def run(self, row):
        self.guard = self.variant = self.insert_ptr = None
        self.row = row
        self.ops = []
        self.sites_seen = []
        self.unicode_seq = list(row.get("sequence", ()))
        self.invoke(self.gui, self.editor, self.event, 71)
        check(not self.unicode_seq and not self.blocks and self.guard is self.variant is None)
        return self.ops


def extra_cases():
    # Unstable Unicode reads are branch probes only, not a claim about Godot.
    for seq in [
        (0,),
        (94, 0x207B),
        (0x207B, 94),
        (0xD800, 0xB2),
        (0xB2, 0xDFFF),
        (0xD800, 0x110000),
    ]:
        yield dict(key=True, pressed=True, echo=False, label=94, unicode=seq[0], sequence=seq)
    for c in "a\u0302âÂx\u20d7π𝑥🧑\u200d🔬\ufe0f\u0301ée²ⁿ":
        yield dict(key=True, pressed=True, echo=False, label=94, unicode=ord(c))


def visible(ops):
    return [
        s[:2] if isinstance(s, tuple) else s
        for s in ops
        if s not in ("init_ref", "unreference")
        and not (isinstance(s, tuple) and s[0] in ("alloc", "dealloc"))
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument(
        "--previous", action="store_true", help="expect direct cast and an owned dead-key string"
    )
    parser.add_argument("--check", action="store_true", required=True)
    opts = parser.parse_args()
    check(__debug__, "run without -O")
    ref = Editor()
    player = Editor(opts.player)
    print("gui_input", hex(ref.gui), hex(player.gui))
    fixture = [
        json.loads(x)
        for x in (ROOT / "fixtures/function_input_truth.jsonl").read_text().splitlines()
    ]
    check(len(fixture) == 471, "fixture count changed")
    extra = list(extra_cases())
    counts = Counter()
    for i, row in enumerate(fixture + extra):
        a = ref.run(row)
        b = player.run(row)
        check(visible(a) == visible(b), (i, row, a, b))
        expected = a
        check(a[:2] == ["init_ref", "cast"] and a[-2:] == ["unreference", "unreference"], (i, a))
        inserts = [x for x in a if isinstance(x, tuple) and x[0] == "insert"]
        if "reads" in row:
            check(
                [x for x in a if x in ("pressed", "echo", "label", "unicode")] == row["reads"],
                (i, a),
            )
            check([x[1] for x in inserts] == [x[1] for x in row["ops"] if x[0] == "insert"], (i, a))
        if inserts:
            check(
                visible(a)[-10:]
                == [
                    "base",
                    inserts[0][:2],
                    "unbase",
                    "base",
                    "defer",
                    "drop_variant",
                    "unbase",
                    "base",
                    "accept",
                    "unbase",
                ],
                (i, a),
            )
        kind = (
            "dead"
            if inserts and inserts[0][1] == "^"
            else "folded"
            if inserts
            else "ignored"
            if row["key"]
            else "nonkey"
        )
        if opts.previous:
            expected = a[1:-1]
            if kind == "dead":
                expected = [
                    ("insert", "^", "heap") if x == ("insert", "^", "literal") else x
                    for x in expected
                ]
                expected.insert(expected.index("base"), ("alloc", 1))
                expected.insert(-1, ("dealloc", 1))
        check(b == expected, (i, row, a, b, expected))
        if not counts[kind]:
            print(
                kind, "row", i + 1, "reference", a, ref.sites_seen, "player", b, player.sites_seen
            )
        counts[kind] += 1
    print(
        "fixtures",
        len(fixture),
        "extra",
        len(extra),
        "counts",
        dict(counts),
        "mode",
        "previous" if opts.previous else "aligned",
    )


if __name__ == "__main__":
    main()
