#!/usr/bin/env python3
"""Trace load_items button registration on Linux x86-64 under Unicorn.

--previous requires the specific early Weak + Box regression on every button. --player requires the original order. No game or fixture writes.
Use --normal-only for ordinary clicks. --player-host direct checks the loader pointer itself.
"""
import argparse
import json
import os
import struct
from pathlib import Path

from unicorn import UC_HOOK_MEM_WRITE

os.environ.setdefault("GW2_SO", str(Path(".reference/game/libgraphwarrust.so").resolve()))
from grid_item_lookups import Loader
from linux_oracle import SHA256, emu
from player_grid_oracle import Grid, INSERT, OUT, PAINT, REFRESH
from player_machine import AX, DI, DX, IP, SI, SP
from replay_owner import eq, words

PARTS = ("skin", "face", "hat")
NORMAL = "icon bind1 text release1 weak bind2 box append release2 insert".split()
EARLY = "weak box icon bind1 text release1 bind2 append release2 insert".split()
# The reference allocator runs normally. Observe both sides of the three
# 8-byte calls so a Vec allocation or an unrelated Box cannot satisfy the test.
BOX_SITES = (0x4F5C24, 0x4F6295, 0x4F6959)


def caller(m, u, target):
    """Resolve a real call from its saved return address and relocated code."""
    ret = m.rq(u.reg_read(SP))
    raw = m.rd(ret - 6, 6)
    rel = ret + struct.unpack_from("<i", raw, 2)[0]
    if raw[:2] == b"\xff\x15":
        eq(m.rq(rel), target)
        return ret - 6
    eq((raw[1], rel), (0xe8, target))
    return ret - 5


class Audit:
    """Keep the guest Weak increment, text store, Vec growth and push intact."""

    def __init__(self, m, fixture):
        self.m = m
        self.items = [(i, key) for i, names in enumerate(fixture["items"]) for key in names]
        eq([len(g) for g in fixture["items"]], [15, 15, 27])
        self.rows, self.events, self.boxes = [], [], set()
        self.button = self.node = self.box = self.token = None
        self.bound = self.binds = 0
        self.reference = isinstance(m, Grid)
        if self.reference:
            base, size = emu.HEAP, emu.HEAP_SZ
            m.wq(m.ctrl - 16, 2)  # implicit weak + the live weak_self
            symbol = m.rq(0x9BA630)
            eq(symbol, 0x528060)
            for site in BOX_SITES:
                eq(m.rd(site, 6), b"\xff\x15" + struct.pack("<i", 0x9BA630 - site - 6))
                m.trace(site, self.allocating)
                m.trace(site + 6, self.allocated)
            m.trace(INSERT, lambda u, pc: self.insert(u, pc))
            targets = (0x3EC6F0, 0x4098F0, m.rq(0x9BA9B0), m.rq(0x9BA7E8))
        else:
            base, size = m.HEAP_BASE, m.HEAP_SIZE
            symbol = m.one("__rustc::__rust_alloc")
            allocate = m.hooks[symbol]

            def observe_alloc(u):
                if (u.reg_read(DI), u.reg_read(SI)) != (8, 8):
                    return allocate(u)
                self.allocating(u, caller(m, u, symbol))
                self.box = allocate(u)
                return self.box

            m.hook(symbol, observe_alloc)
            targets = (
                m.find("::Button>::set_button_icon::<core::option::Option<&", "::Texture2D>>>"),
                m.pick("::GraphwarButton>>::bind_mut"),
                m.pick("::GString as core::convert::From<&str>>::from"),
                m.pick("::BorrowState>::decrement_mut"),
            )
            # Sample this build's successful Result before replacing the guard.
            state, out = m.alloc(32), m.alloc(32)
            m.wr(state, words(0, 1, 0, 0))
            eq(m.invoke(targets[-1], out, state), out)
            eq(m.rd(state, 32), bytes(32))
            self.release_tag = m.rq(out)
            eq(self.release_tag in (3, (1 << 64) - 1), True)
            m.uc.ctl_remove_cache(targets[-1], targets[-1] + 1)
        self.icon_pc, self.bind_pc, self.text_pc, self.end_pc = targets
        for pc, fn in zip(targets, (self.icon, self.bind, self.text, self.release)):
            m.hook(pc, fn)
        self.registration = m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=base, end=base + size - 1)

    def allocating(self, u, pc):
        eq((u.reg_read(DI), u.reg_read(SI), self.box), (8, 8, None))
        self.events.append(("box", pc))

    def allocated(self, u, pc):
        eq(self.events[-1], ("box", pc - 6))
        self.box = u.reg_read(AX)

    def write(self, u, access, address, size, value, _):
        m = self.m
        if address == m.ctrl - 16:
            eq((size, m.rq(address), value), (8, 2 + len(self.rows), 3 + len(self.rows)))
            self.events.append(("weak", u.reg_read(IP)))
        elif self.node and address == self.node + 136:
            eq((size, self.bound, value), (8, 1, self.token))
            self.events.append(("text", u.reg_read(IP)))
        elif self.node and address == self.node + 72:
            eq((size, self.bound, value), (8, 2, 1))
            self.events.append(("append", u.reg_read(IP)))

    def icon(self, u):
        m = self.m
        if self.reference:
            Grid.icon(m, u)
            if len(self.rows) == len(self.items):
                return  # Later background repaint belongs to a different method.
            eq(m.painted[-1][1], self.items[len(self.rows)][1])
        else:
            m.idle()
            eq(m.rd(u.reg_read(SI), 16), words(*m.icon))
            eq(m.rd(u.reg_read(DI), 16), words(*(m.foreground if m.group else m.entry)))
        self.button = m.rq(u.reg_read(DI))
        self.events.append(("icon", caller(m, u, self.icon_pc)))

    def bind(self, u):
        m = self.m
        eq((m.rq(u.reg_read(SI)), self.bound), (self.button, 0))
        self.binds += 1
        self.bound = self.binds
        self.events.append((f"bind{self.bound}", caller(m, u, self.bind_pc)))
        out = u.reg_read(DI)
        if self.reference:
            Grid.borrow_button(m, u)
        else:
            if self.binds == 1:
                self.node = m.alloc(144)
                m.wr(self.node + 56, words(0, 8, 0))
            m.wr(out, words(m.guard, self.node, 0))
        if self.binds == 1:
            self.node = m.rq(out + 8)
        eq(m.rd(out, 24), words(m.guard, self.node, 0))
        return out

    def text(self, u):
        m = self.m
        caller(m, u, self.text_pc)
        value = m.rd(u.reg_read(DI), u.reg_read(SI)).decode()
        eq((self.bound, value), (1, self.items[len(self.rows)][1]))
        self.token = Grid.input_text(m, u) if self.reference else len(self.rows) + 1
        return self.token

    def release(self, u):
        m = self.m
        eq(u.reg_read(SI), m.guard + 16)
        eq(m.rq(self.node + 136), self.token)
        eq(m.rq(self.node + 72), self.bound - 1)
        if self.bound == 2:
            vec = m.rq(self.node + 64)
            closure, vtable = struct.unpack("<2Q", m.rd(vec, 16))
            eq(closure, self.box)
            eq(m.rq(closure), m.ctrl - 24)
            eq(m.rd(vtable + 8, 16), words(8, 8))
            eq(closure in self.boxes, False)
            self.boxes.add(closure)
        self.events.append((f"release{self.bound}", caller(m, u, self.end_pc)))
        self.bound = 0
        if self.reference:
            return Grid.release(m, u)
        m.wq(u.reg_read(DI), self.release_tag)

    def insert(self, u, target):
        m = self.m
        i, key = self.items[len(self.rows)]
        if self.reference:
            eq((u.reg_read(DI), u.reg_read(DX)), (21 + i, self.button - (460 if i else 0)))
        else:
            eq((m.group, m.key), (i, key))
        eq((self.bound, self.binds, m.rq(m.ctrl - 16)), (0, 2, 3 + len(self.rows)))
        self.events.append(("insert", caller(m, u, target)))
        self.rows.append(self.events)
        self.events, self.binds = [], 0
        self.button = self.node = self.box = self.token = None

    def check(self, previous=False):
        eq((len(self.rows), len(self.boxes), self.events), (57, 57, []))
        plan = EARLY if previous else NORMAL
        for i, part in enumerate(PARTS):
            group = [row for row, (g, _) in zip(self.rows, self.items, strict=True) if i == g]
            print(f"  {part} x{len(group)}", *(f"{key}@{pc:#x}" for key, pc in group[0]))
            for n, row in enumerate(group, 1):
                eq(row, group[0])
                actual = [key for key, _ in row]
                if actual != plan:
                    raise ValueError(f"{part} button {n} got {' '.join(actual)}, wanted {' '.join(plan)}")
        return [[event for event, _ in row] for row in self.rows]


class LiveLoader(Loader):
    """Reuse the ready entry and synthetic tree without mocking configure."""

    def hook(self, pc, fn):
        if pc != "::PlayerScreenHost>::configure":
            super().hook(pc, fn)

    def __init__(self, path, fixture, host="shared"):
        super().__init__(path, expected_host=host, registration=True)
        self.expected_abi = "inline" if self.inline else "unit"
        self.guard = self.alloc(32)
        self.typed_events = []
        self.audit = Audit(self, fixture)
        if not self.typed:
            self.hook(self.find("::GraphwarButton>>::owned_cast::<", "::Button>"), self.as_button)
        for pc, name in self.symbols:
            if name.endswith("::Button>>::check_rtti"):
                self.hook(pc, lambda u: 0)
        for method in ("::Button>::set_expand_icon",
                       "::Control>::set_mouse_filter", "::Control>::set_force_pass_scroll_events"):
            self.hook(method, lambda u: 0)
        stub = self.alloc(16)
        self.wq(self.pick("::BindingStorage>::storage::BINDING") + 0x11e0, stub)
        self.hook(stub, lambda u: None)

    def setter_events(self):
        return ["borrow"] * 4

    def clone_box(self, u):
        # The weak callback and its release precede the VBox clone.
        eq(self.audit.events[-1][0], "release2")
        super().clone_box(u)

    def as_button(self, u):
        button = self.foreground if self.group else self.entry
        eq(self.rd(u.reg_read(SI), 16), words(*button))
        return self.output(u, words(0, *button))

    def insert(self, u):
        self.audit.insert(u, self.insert_pc)
        self.configured.append((self.group, self.key))
        super().insert(u)
        if len(self.inserted) == len(self.audit.items):
            u.emu_stop()  # The last foreground callback is now registered.

    def probe(self, previous):
        self.missing, self.group = "", -1
        self.lookups, self.inserted, self.configured, self.releases = [], [], [], []
        self.scenes = self.raw = self.child_queries = 0
        self.wr(self.ctrl - 24, words(1, 2, 0, 0, self.ctrl - 24, 6, 1006))
        self.wr(self.loader, words(1, 1, 0))
        self.execute()
        print("load_items", hex(self.load), self.expected_abi, self.observed_host)
        eq(self.lookups, self.audit.items)
        eq(self.inserted, self.audit.items)
        return self.audit.check(previous)


class Click(Grid):
    """Distinguish root lookup, texture lookup and actually setting an icon."""

    def __init__(self):
        super().__init__()
        self.events = []
        self.trace(REFRESH, lambda u, pc: self.events.append("refresh"))
        self.trace(PAINT, lambda u, pc: self.events.append("vbox"))

    def save(self, u):
        self.events.append("save")
        return super().save(u)

    def borrow_root(self, u):
        self.events.append("root")
        return super().borrow_root(u)


def check_clicks(normal_only=False):
    skin = ["save", "root", "refresh"]
    for item, value, mode, calls, count in (
        ("pink", "unknown_skin", "", skin, 0),
        ("pink", "unknown_skin", "no_root", ["save"], 0),
        ("pink", "pink", "no_root", ["save"], 0),
        ("pink", "pink", "empty", skin + ["vbox"] * 2, 0),
        ("pink", "pink", "", skin + ["vbox"] * 2, 42),
        ("cat_eyes", "cat_eyes", "no_root", ["save"], 0),
        ("crown", "crown", "no_root", ["save"], 0),
    ):
        if normal_only and (mode or value != item):
            continue
        m = Click()
        m.load_grid()
        m.wr(m.config + 172, b"\x01")
        if mode == "no_root":
            m.tree[1].remove(24)
        elif mode == "empty":
            m.tree[22], m.tree[23] = [], []
        m.events.clear()
        m.painted.clear()
        m.saves.clear()
        [button] = [b for b, p in m.nodes.items() if m.text[m.rq(p + 136) - 1] == item]
        pc, closure = m.subscriber(button)
        stop = m.run_entry(pc, closure, *m.string(value))
        eq(stop, [120, 118] if item == "pink" and mode == "no_root" else None)
        eq(m.events, calls)
        eq([tex for _, tex in m.painted], [value] * count)
        eq(m.u32(m.config + 168), 1)
        eq(m.saves, [m.keys(24)])
        eq(m.saves[0][{"pink": 0, "cat_eyes": 1, "crown": 2}[item]], value)
        print("Linux callback", item, value, mode or "normal", calls, count, stop)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    for label in ("previous", "player"):
        ap.add_argument("--" + label, type=Path, action="append", default=[])
    ap.add_argument("--player-host", choices=("shared", "direct"), default="shared")
    ap.add_argument("--normal-only", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    [fixture] = [r for r in map(json.loads, OUT.read_text().splitlines()) if "items" in r]
    print("Linux reference", SHA256)
    m = Grid()
    audit = Audit(m, fixture)
    eq(m.load_grid(), fixture)
    original = audit.check()
    check_clicks(args.normal_only)
    for previous, paths in ((True, args.previous), (False, args.player)):
        for path in paths:
            print("previous" if previous else "player", path)
            host = "shared" if previous else args.player_host
            rows = LiveLoader(path.resolve(), fixture, host).probe(previous)
            eq(rows == original, not previous)
            print("Confirmed early Weak + Box" if previous else "Matched reference order", "on all 57 buttons")


if __name__ == "__main__":
    main()
