#!/usr/bin/env python3
"""Replay the Linux join-level command through the popup visibility write."""

import argparse
import json
from collections import Counter
from pathlib import Path

from campaign_join import (
    DI,
    DX,
    POPUP,
    SHA256,
    SI,
    TRUTH,
    Popup,
    check,
    function_insns,
    values,
    words,
)
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RIP
from unicorn.x86_const import UC_X86_REG_RAX


SCREEN_GET_MUT = (
    "<hashbrown::map::HashMap<alloc::string::String, godot_core::obj::gd::Gd<"
    "godot_core::gen::classes::canvas_item::re_export::CanvasItem>, "
    "std::hash::random::RandomState>>::get_mut::<str>"
)


def calls(m, caller):
    """Resolve direct and GOT calls, leaving other targets unknown."""
    for ins in function_insns(m, caller):
        if ins.mnemonic != "call":
            continue
        operand = ins.operands[0]
        if operand.type == X86_OP_IMM:
            target = operand.imm
        elif operand.type == X86_OP_MEM and operand.mem.base == X86_REG_RIP:
            target = m.relative_slots.get(ins.address + ins.size + operand.mem.disp)
        else:
            target = None
        yield ins.address, ins.address + ins.size, target


def callsite(m, caller, callee):
    """Locate a unique call in the player's named method."""
    sites = [(pc, end) for pc, end, target in calls(m, caller) if target == callee]
    check(len(sites) == 1, (hex(caller), hex(callee), sites))
    return sites[0]


def empty_store(m, method, disp, base, value):
    """Recognize two observed x86-64 Option clears, including partial writes."""
    code = list(function_insns(m, m.pick(method)))
    stores = [
        i
        for i, ins in enumerate(code)
        if ins.mnemonic == "mov"
        and ins.operands[0].type == X86_OP_MEM
        and ins.operands[0].mem.disp == disp
    ]
    check(len(stores) == 1, (method, hex(disp), stores))
    [i] = stores
    store = code[i]
    dst, src = store.operands
    check(dst.size == 8 and not dst.mem.index and store.reg_name(dst.mem.base) == base)
    aliases = {
        "rbx": {"rbx", "ebx", "bx", "bh", "bl"},
        "r15": {"r15", "r15d", "r15w", "r15b"},
    }

    def writes(reg):
        return [
            ins
            for ins in code[:i]
            if any(ins.reg_name(r) in aliases[reg] for r in ins.regs_access()[1])
        ]

    roots = writes(base)
    check(
        len(roots) == 1
        and roots[0].mnemonic == "mov"
        and roots[0].op_str == f"{base}, rdi"
    )
    if src.type == X86_OP_REG:
        check(store.reg_name(src.reg) == value)
        # rax is loaded immediately before the store. r15 survives the drop.
        if value == "rax":
            load = code[i - 1]
        else:
            loads = writes(value)
            check(len(loads) == 1 and roots[0].address < loads[0].address)
            [load] = loads
        check(load.mnemonic == "movabs" and load.operands[0].reg == src.reg)
        src = load.operands[1]
    check(src.type == X86_OP_IMM, (method, store.op_str))
    return src.imm & ((1 << 64) - 1)


def empty_level(m):
    return empty_store(m, "::CommandBusHost>::on_finish_play", 0xB0, "rbx", "r15")


class Dispatch(Popup):
    def __init__(self, path=None):
        super().__init__(path)
        m = self.vm
        self.table = m.rd(self.screen, 48)
        self.levels = m.rd(self.manager, 48)
        self.put(
            self.screen,
            self.hasher[0],
            self.s("JoinLevelPopUx") + words(765, 654),
            string_key=True,
        )
        self.decoy = m.rd(self.screen, 48)
        self.cmd = m.alloc(120)
        if not self.orig:
            self.bind_dispatch()
            return
        check(self.entry == 0x3B0830)
        check(m.rq(0x9BA978) == 0x8AB200)
        check(m.rq(0x9BA630) == 0x528060)
        check(m.rd(0x1BDB21, 14) == POPUP)
        self.observe(0x3B0DDC, self.start)
        self.observe(0x3B0DFD, self.probe)
        self.observe(0x3B34ED, self.probe)
        self.observe(0x4A51C0, self.level)
        self.observe(
            0x3B0ECB,
            lambda u: self.event("level-found", bool(u.reg_read(UC_X86_REG_RAX))),
        )

    def bind_dispatch(self):
        m = self.vm
        filling = m.pick("::CommandBusHost>::on_populate_join_level_popup")
        level = m.pick("::GraphwarLevelManager>::get_level_data")
        self.entry = m.pick("::GraphwarRootNode>::process_button_pressed")
        m.wr(self.root + 0xB0, words(empty_level(m)))
        after = callsite(m, self.entry, filling)[1]
        self.observe(filling, self.start)
        self.observe(callsite(m, filling, self.hasher[0])[0], self.probe)
        # On the nonempty path, the first call after population hashes the
        # popup key directly or enters the screen map's out-of-line get_mut.
        site = next((s for s in calls(m, self.entry) if s[0] >= after), None)
        check(site is not None, ("missing popup lookup", hex(after)))
        pc, _, target = site
        if target != self.hasher[0]:
            check(target == m.one(SCREEN_GET_MUT), ("unexpected popup lookup", site))
            self.observe(pc, self.get_mut)
            pc = callsite(m, target, self.hasher[0])[0]
        self.observe(pc, self.probe)
        self.observe(level, self.level)
        self.observe(
            callsite(m, filling, level)[1],
            lambda u: self.event("level-found", bool(u.reg_read(UC_X86_REG_RAX))),
        )
        self.observe(after, self.done)
        self.hook(m.pick("::CanvasItem>::set_visible"), self.visible)
        checks = {a for a, n in m.symbols if n.endswith("::CanvasItem>>::check_rtti")}
        check(checks)
        for pc in checks:
            self.hook(pc, self.noop)

    def selected(self):
        a, m = self.root + 0xB0, self.vm
        check(m.rq(a) == m.rq(a + 16) == len(self.key))
        check(m.rq(a + 8) != self.cmd)
        check(m.rd(m.rq(a + 8), len(self.key)) == self.key)

    def start(self, _):
        self.selected()
        self.event("selected", self.key.decode())

    def get_mut(self, u):
        table, p, n = values(u, DI, SI, DX)
        check(table == self.screen and n == len(POPUP) and self.vm.rd(p, n) == POPUP)

    def probe(self, u):
        self.selected()
        h, p, n = values(u, DI, SI, DX)
        check(h == self.screen + 32 and n == len(POPUP) and self.vm.rd(p, n) == POPUP)
        self.event("popup")

    def level(self, u):
        table, p, n = values(u, DI, SI, DX)
        check(
            table == self.manager
            and n == len(self.key)
            and self.vm.rd(p, n) == self.key
        )
        check(p == self.cmd)
        self.selected()
        self.event("level")

    def done(self, _):
        # Popup normally stops at 0x3b34cc. Allow the inlined show_pop_up to run.
        self.selected()
        # Empty tables bypass the second lookup entirely in the original.
        if not self.orig and self.vm.rq(self.screen + 24) == 0:
            check(self.swap is None)
            return
        self.event("tail")
        if self.swap is not None:
            self.vm.wr(self.screen, self.swap)

    def visible(self, u):
        p, flag = values(u, DI, SI)
        check(self.vm.rd(p, 16) == words(123, 456) and flag == 1)
        self.selected()
        self.event("visible", flag)

    def run(self, key, screen, levels=True, swap=None):
        m = self.vm
        tables = {"full": self.table, "other": self.decoy, "empty": bytes(48)}
        m.wr(self.screen, tables[screen])
        m.wr(self.manager, self.levels if levels else bytes(48))
        self.swap = tables.get(swap)
        self.events = []
        self.row = next((r for r in TRUTH if r["key"] == key and levels), None)
        self.key = key.encode()
        check(len(self.key) <= 120)
        m.wr(self.cmd, self.key)
        m.invoke(self.entry, self.root, self.cmd, len(self.key))
        self.event("return")
        self.selected()
        return self.events


def check_dispatch(vm, key, screen, levels, swap=None):
    events = vm.run(key, screen, levels, swap)
    expected = [("alloc", len(vm.key), 1)]
    old = getattr(vm, "prior", None)
    if old is not None:
        expected.append(("free", old, 1))
    vm.prior = len(vm.key)
    expected.append(("selected", key))
    if screen != "empty":
        expected.append(("popup",))
        if screen == "full":
            expected.extend(
                [
                    ("level",),
                    ("alloc", len(vm.key), 1),
                    ("free", len(vm.key), 1),
                    ("level-found", vm.row is not None),
                ]
            )
            if vm.row is not None:
                r = vm.row
                for i in range(6):
                    expected.extend([("cast",), ("lookup", i)])
                    if i == 0:
                        expected.append(("text", i, r["title"]))
                    if i == 1:
                        expected.append(
                            ("text", i, (r["description_len"], r["description_crc32"]))
                        )
                    if i == 5 and r["turn_limit"] is not None:
                        value = str(r["turn_limit"])
                        expected.extend(
                            [
                                ("nil",),
                                ("clear_icon", i),
                                ("drop", "result"),
                                ("drop", "arg"),
                                ("alloc", len(value), 1),
                                ("text", i, value),
                                ("free", len(value), 1),
                            ]
                        )
        expected.append(("tail",))
        if (swap or screen) != "empty":
            expected.append(("popup",))
        if (swap or screen) == "full":
            expected.append(("visible", 1))
    expected.append(("return",))
    check(expected == events, (key, screen, levels, swap, expected, events))
    return events


def verify(vm, trace):
    cases = {}
    keys = [r["key"] for r in TRUTH] + [
        "level_99",
        "level_",
        "xlevel_1",
        "level_1x",
        "level_01",
        "X" * 23 + "level_2",
        "键level_0",
    ]
    totals = Counter()
    for k in keys:
        for screen in ("full", "other", "empty"):
            for levels in (True, False):
                events = check_dispatch(vm, k, screen, levels)
                totals.update(e[0] for e in events)
                cases[k, screen, levels] = events
                if trace and levels and k in ("level_0", "level_99"):
                    print(k, screen, json.dumps(events, separators=(",", ":")))
    print("stable", dict(totals))
    check(totals["return"] == 168 and totals["popup"] == 224 and totals["level"] == 56)
    check(totals["visible"] == 56 and totals["lookup"] == 21 * 6)
    extra = Counter()
    for key in ("level_1", "level_99"):
        for before, after in (("full", "empty"), ("full", "other"), ("other", "full")):
            events = check_dispatch(vm, key, before, True, after)
            extra.update(e[0] for e in events)
            cases[key, before, after] = events
            if trace:
                print(
                    "replace", key, before, after, "visible", ("visible", 1) in events
                )
    check(extra["return"] == 6 and extra["visible"] == 2 and extra["lookup"] == 12)
    print("synthetic swaps between population and show", dict(extra))
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path)
    parser.add_argument("--trace", action="store_true")
    opt = parser.parse_args()
    print("original", SHA256)
    ref = verify(Dispatch(), opt.trace)
    if opt.player:
        rows = verify(Dispatch(opt.player), opt.trace)
        check(rows == ref and len(rows) == 174)
        print("player matches all", len(rows), "command traces")


if __name__ == "__main__":
    main()
