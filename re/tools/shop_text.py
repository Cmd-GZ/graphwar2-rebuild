#!/usr/bin/env python3
"""Trace the first mutable borrow and input GString for the three shop groups.

The original enters load_items with Grid's synthetic scene. For a player,
resolve the three callers' tables and invoke the shared configure directly.
This does not execute the full load_items path in a player.
"""

import argparse
from hashlib import sha256
from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64
from macos_symbols import Mach, slices
from naming_android import AND_SO_REL, Elf64, HASH_SUFFIX, demangle_all
import os
from pathlib import Path
from struct import pack

from capstone.x86_const import X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE

from campaign_dispatch import calls
from campaign_join import function_insns
from linux_oracle import REF_DIR
from player_machine import Machine, DI, SI, DX, rustc_196


def words(*args):
    return pack(f"<{len(args)}Q", *args)


def ports():
    def check(label, arm, entry, data, names):
        decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
        edges = []
        for pc, _, op, arg in decoder.disasm_lite(data, entry):
            if op not in ("call", "bl") or not arg.lstrip("#").startswith("0x"):
                continue
            target = int(arg.lstrip("#"), 16)
            if target in names:
                edges.append((pc, names[target]))
        assert [kind for _, kind in edges] == [0, 1, 2, 3, 4, 5, 6, 4, 6, 7] * 3, edges
        print(
            label,
            hex(entry),
            "conversions",
            *[hex(pc) for pc, kind in edges if kind == 5],
        )

    methods = [
        "set_button_icon",
        "set_expand_icon",
        "set_mouse_filter",
        "set_force_pass_scroll_events",
        "bind_mut",
        "from_str",
        "decrement_mut",
        "insert_button_in_vbox",
    ]
    for arch, raw in slices().items():
        m = Mach(arch, raw, extra_crates=(b"godot_core", b"godot_cell"))
        entry = m.one(
            "<graphwarrust::graphwar_player_screen_control::GraphwarPlayerScreenControl>::load_items"
        )
        fragments = [
            "::Button>::set_button_icon::<",
            "::Button>::set_expand_icon",
            "::Control>::set_mouse_filter",
            "::Control>::set_force_pass_scroll_events",
            "::GraphwarButton>>::bind_mut",
            "::GString as core::str::traits::FromStr>::from_str",
            "::BorrowState>::decrement_mut",
            "::GraphwarPlayerScreenControl>::insert_button_in_vbox",
        ]
        names = {
            p: i
            for i, f in enumerate(fragments)
            for n, ps in m.names.items()
            if f in n
            for p in ps
        }
        check("macOS " + arch, arch == "arm64", entry, m.span(entry), names)
    elf = Elf64(AND_SO_REL)
    assert (
        sha256(elf.data).hexdigest()
        == "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
    )
    entry = 0x44DED0
    sites = [
        0x420688,
        0x7D9A68,
        0x7D6DB8,
        0x7D7734,
        0x385E40,
        0x7BFAD8,
        0x7EA0F8,
        0x44FA48,
    ]
    rows = [r for r in elf.symtab() if r["type"] == 2 and r["value"] in [entry, *sites]]
    pairs = [
        (r["value"], HASH_SUFFIX.sub("", n))
        for r, n in zip(rows, demangle_all([r["name"] for r in rows]), strict=True)
    ]
    for p, method in zip([entry, *sites], ["load_items", *methods], strict=True):
        assert any(addr == p and sym.endswith("::" + method) for addr, sym in pairs)
    [size] = [r["size"] for r in rows if r["value"] == entry]
    check(
        "Android",
        True,
        entry,
        elf.read(entry, size),
        {p: i for i, p in enumerate(sites)},
    )


def reference():
    os.environ.setdefault("GW2_SO", str(REF_DIR / "game/libgraphwarrust.so"))
    from player_grid_oracle import Grid, TABLES, INSERT

    class Trial(Grid):
        def __init__(self):
            super().__init__()
            self.log = []
            sites = {
                0x3EC6F0: "icon",
                0x4098F0: "bind",
                self.rq(0x9BC338): "expand",
                self.rq(0x9BC340): "mouse",
                self.rq(0x9BC348): "scroll",
                self.rq(0x9BA9B0): "convert",
                self.rq(self.rq(0x9BA6B0) + 0x11E0): "drop",
                self.rq(0x9BA7E8): "release",
                INSERT: "insert",
            }
            for pc, label in sites.items():
                self.trace(pc, lambda u, _, label=label: self.capture(u, label))

        def capture(self, u, label):
            if label == "drop":
                assert u.reg_read(DI) == list(self.nodes.values())[-1] + 0x88
            if label == "release" and self.log[-1] == "drop":
                assert self.rq(list(self.nodes.values())[-1] + 0x88) == len(self.text)
            if label == "insert":
                assert self.log[-10:] == [*ORDER, "bind", "release"], self.log[-10:]
            if label == "convert":
                i = len(self.text)
                table, offset = (
                    (TABLES[0][0], i)
                    if i < 15
                    else (TABLES[1][0], i - 15)
                    if i < 30
                    else (TABLES[2][0], i - 30)
                )
                assert self.rd(table + offset * 16, 16) == words(
                    u.reg_read(DI), u.reg_read(SI)
                )
            self.log.append(label)

    t = Trial()
    groups = t.load_grid()["items"]
    assert [len(g) for g in groups] == [15, 15, 27]
    assert t.log == [*ORDER, "bind", "release", "insert"] * 57 + ["icon"] * 42
    print(
        "Linux shop reference", [len(g) for g in groups], "items", len(t.log), "events"
    )
    return groups


ORDER = "icon expand mouse scroll bind convert drop release".split()


def player(path, groups):
    m = Machine(path)
    old = rustc_196(path)
    storage = m.pick("::BindingStorage>::storage::BINDING")
    configure = m.pick("::PlayerScreenHost>::configure")
    bodies = {
        p
        for p, name in m.symbols
        if "::GraphwarPlayerScreenControl>::load_items::<" in name
        and "closure" not in name
    }
    [owner] = bodies or {
        m.pick(
            "::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::ready"
        )
    }
    fns = list(calls(m, owner))
    pcs = [pc for pc, _, p in fns if p == configure]
    assert len(pcs) == 3
    # Distinct literal tables referenced before each site's loop body.
    code = list(function_insns(m, owner))
    tables = []
    start = owner
    for end, group in zip(pcs, groups, strict=True):
        entries = set()
        for ins in code:
            if not start <= ins.address < end or ins.mnemonic != "lea":
                continue
            x = ins.operands[1]
            if x.type != X86_OP_MEM or x.mem.base != X86_REG_RIP:
                continue
            a = ins.address + ins.size + x.mem.disp
            if a not in m.relative_slots:
                continue
            rows = [(a + 16 * i, name.encode()) for i, name in enumerate(group)]
            if all(
                p in m.relative_slots
                and m.rq(p + 8) == len(s)
                and m.rd(m.rq(p), len(s)) == s
                for p, s in rows
            ):
                entries.add(a)
        [table] = entries
        tables.append(table)
        start = end
    print(
        "load owner",
        hex(owner),
        "configure",
        hex(configure),
        "calls",
        *map(hex, pcs),
        "tables",
        *map(hex, tables),
    )

    h, gd, tex, button, guard = [m.alloc(200) for _ in range(5)]
    m.wr(gd, words(5, 10, 15))
    m.wr(tex, words(20, 25))
    m.wr(guard, words(0, 0, 0, 7))
    m.wr(storage + 0x14F0, b"\1")
    drop = m.alloc(16)
    m.wr(drop, b"\xc3")
    m.wr(storage + 0x11E0, words(drop))

    def intercept(p, fn):
        assert p not in m.hooks
        m.hooks[p] = fn
        m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=p, end=p)

    def cb(u, tag):
        a, b = u.reg_read(DI), u.reg_read(SI)
        if tag == "rtti":
            assert a == gd and m.rd(b, u.reg_read(DX)) == b"upcast_ref"
            return 0
        log.append(tag)
        if tag == "icon":
            assert (a, b) == (gd, tex)
        elif tag in ("expand", "scroll", "mouse"):
            assert a == gd and b == 1
        elif tag == "bind":
            assert b == gd
            m.wr(a, words(guard, button, 7))
        elif tag == "convert":
            assert (a, b) == (ptr, n) and m.rd(a, b) == name.encode()
            return 0x1111
        elif tag == "drop":
            assert a == button + 0x88 and m.rq(a) == 0x2222
        elif tag == "release":
            assert b == guard + 0x10 and m.rq(button + 0x88) == 0x1111
            m.wr(a, words(3 if old else 0xFFFFFFFF))
        else:
            raise AssertionError(tag)
        return 0

    targets = {p for _, _, p in calls(m, configure)}
    for tag, frag in zip(
        ["rtti", *ORDER],
        [
            "::GraphwarButton>>::check_rtti",
            "::Button>::set_button_icon::<",
            "::Button>::set_expand_icon",
            "::Control>::set_mouse_filter",
            "::Control>::set_force_pass_scroll_events",
            "::GraphwarButton>>::bind_mut",
            "::GString as core::str::traits::FromStr>::from_str",
            None,
            "::BorrowState>::decrement_mut",
        ],
        strict=True,
    ):
        [p] = (
            {p for p, name in m.symbols if p in targets and frag in name}
            if frag
            else {drop}
        )
        intercept(p, lambda u, tag=tag: cb(u, tag))
    for table, group in zip(tables, groups, strict=True):
        for i, name in enumerate(group):
            log = []
            ptr, n = m.rq(table + 16 * i), m.rq(table + 16 * i + 8)
            m.wr(button + 0x88, words(0x2222, 0x3333))
            m.invoke(configure, h, gd, tex, ptr, n)
            assert log == ORDER and m.rd(button + 0x88, 16) == words(0x1111, 0x3333)
    print("configure", sum(map(len, groups)), "passed", " ".join(ORDER))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    ports()
    groups = reference()
    for path in args.player:
        player(path, groups)
