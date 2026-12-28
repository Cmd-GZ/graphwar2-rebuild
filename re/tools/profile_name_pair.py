#!/usr/bin/env python3
"""Check profile name ownership at the Windows 2.0.60 setter and ELF callbacks.

Windows executes the surviving independent setter and stops at the save stub.
Linux executes the callback with real GString conversion and a save stub.
Android executes the callback, conversion and save with simulated FileAccess.
The name editor, RTTI, engine UTF-8 bytes and object handles are synthetic.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import struct

from unicorn import UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm
from unicorn.x86_const import UC_X86_REG_RSP

from android_grid import ORIGINAL, symbols
from android_profile_pair import Session, words
from crossarch_emu import MAGIC
from player_machine import player_elf_machines
from profile_platforms import state
from showcase_lifetime import Original, Rebuilt, SI
from windows_machine import WindowsMachine

VALUES = (
    "",
    "  \t",
    "abc",
    "abc",
    "蓝🙂 ",
    "a:b",
    " \u2003x\u3000 ",
    "é",
    "e\u0301",
    "a\nb",
)
MASK = (1 << 64) - 1


def cfg(name, n, unlocked):
    return dict(
        name=name,
        saved=["pink", "cat", "crown"],
        active=["red", "gg", "cap"],
        unlocked=unlocked,
        counter=n,
        muted=True,
    )


def windows():
    m = WindowsMachine()
    owner = ("graphwar_player_config", "GraphwarPlayerConfig")
    setter = m.method(owner, "set_name", 0x175550)
    save = m.method(owner, "save", 0x174C10)
    (dealloc,) = [
        a for a, ns in m.text.items() if any(n.endswith("___rust_dealloc") for n in ns)
    ]
    p, arg = m.alloc(176), m.alloc(24)

    def seed(where, data, slack):
        size = len(data)
        cap = size + slack
        addr = m.alloc(cap) if cap else 1
        if cap:
            m.wr(addr, data + b"*" * slack)
        header = words(cap, addr, size)
        m.wr(where, header)
        return addr, cap, header

    def event(label):
        trace.append((label, m.rq(m.uc.reg_read(UC_X86_REG_RSP))))

    def release(q, cap, align, _):
        assert (q, cap, align) == (old, old_cap, 1)
        assert m.rd(p, 24) == old_header and state(m, p) == before
        event("free")

    def save_call(q, *_):
        assert q == p and state(m, p) == before | {"name": new}
        assert m.rd(p, 24) == header and m.rd(source, cap) == new.encode() + b"*" * 13
        event("save")

    m.hook(dealloc, release)
    m.hook(save, save_call)
    for i, new in enumerate(VALUES):
        for unlocked in (False, True):
            before = cfg(VALUES[i - 1], 0xFFFFFFFF if not i else 12, unlocked)
            old, old_cap, old_header = seed(
                p, before["name"].encode(), int(unlocked) * 7
            )
            for j, val in enumerate(before["saved"] + before["active"], 1):
                seed(p + 24 * j, val.encode(), j)
            m.wr(p + 168, struct.pack("<IBB", before["counter"], unlocked, True))
            source, cap, header = seed(arg, new.encode(), 13)
            trace = []
            m.invoke(setter, p, arg, 0xDEAD, 0xBEEF)
            assert trace == ([("free", 0x180175573)] if old_cap else []) + [
                ("save", 0x180175589)
            ]
            assert state(m, p) == before | {
                "name": new,
                "counter": (before["counter"] + 1) & 0xFFFFFFFF,
            }
            assert m.rd(p, 24) == header
    print(
        "Windows setter",
        hex(setter),
        "save",
        hex(save),
        "moved three words",
        len(VALUES) * 2,
    )


class Capture:
    def utf8(self, u):
        if dest := u.reg_read(SI):
            self.dest = dest
        return super().utf8(u)

    def save_name(self, u):
        assert self.rd(self.rc_inner + 24, 24) == words(self.n, self.dest, self.n)
        super().save_name(u)


class LRef(Capture, Original):
    pass


class LPlayer(Capture, Rebuilt):
    pass


def linux(path=None):
    m = LRef() if path is None else LPlayer(path)
    rows = []
    for unlocked in (False, True):
        for i, name in enumerate(VALUES):
            counter = i if i else 0xFFFFFFFF
            m.change(counter)
            m.wr(m.rc_inner + 24 + 172, bytes([unlocked]))
            m.dest = None
            m.n = n = len(name.encode())
            trace = m.run_case("edit", name)
            assert trace == [
                ("base",),
                ("node",),
                ("root",),
                ("utf8", "length", n),
                ("utf8", "copy", n),
                ("drop_text", counter, 3, True),
                ("save", name, counter),
            ], trace
            assert (
                m.counter() == (counter + 1) & 0xFFFFFFFF
                and m.read_string(m.rc_inner + 24) == name
            )
            assert m.rd(m.rc_inner + 24, 24) == words(n, m.dest, n)
            rows.append(trace)
    print("Linux", path or "reference", "moved UTF-8 allocation", len(rows))
    return rows


class Names(Session):
    def __init__(self, path):
        super().__init__(path)
        e = self.e
        assert self.original == (sha256(e.data).hexdigest() == ORIGINAL)
        syms = symbols(e)

        def find(suffix):
            (pc,) = {a for a, _, n in syms if n.endswith(suffix)}
            return pc

        self.ctrl, self.root, self.rc, self.guard = (
            e.alloc(n) for n in (32, 0x1720, 200, 64)
        )
        e.wr(self.ctrl, words(0, 0x1111, 0x2222, 0))
        self.obj = self.rc + 24
        out = e.alloc(16)
        binding = find("::storage::BINDING")
        e.wq(binding + 0x280, out)
        self.hook(None, out, self.utf8)
        e.wq(self.root + (0x16A8 if self.original else 0x1A8), self.rc)
        if self.original:
            self.entry = find("::PlayerShowcase::on_text_change")
            assert self.entry == 0x448D10 and e.rq(0x8AED10) == binding
            self.hook(None, 0x7CA7D0, lambda: None)
            self.hook(None, 0x47F67C, lambda: self.pair(0x1111, 0x2222))
            self.hook(None, 0x383138, lambda: None)
            self.hook(
                None, 0x47D134, lambda: e.wr(self.out(), words(0, 0x1111, 0x2222))
            )
            self.hook(None, 0x3A238C, self.lookup)
            bind = 0x385D38
            dec = 0x7EA3D4
        else:
            self.entry = find("::PlayerShowcase>::on_text_change")
            self.hook(None, find("::PlayerShowcase>::live_root"), self.lookup)
            bind = find("::GraphwarRootNode>>::bind")
            dec = find("::BorrowState>::decrement_shared")
        self.hook(None, bind, lambda: self.pair(self.guard, self.root))
        self.hook(None, dec, lambda: e.wq(self.out(), 3 if self.original else MASK))
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.borrow, begin=self.rc + 16, end=self.rc + 23
        )
        self.sites = set()
        self.editing = False

    def lookup(self):
        if self.original:
            assert self.e.rd(self.arg(2), self.arg(3)) == b"GraphwarRootNode"
        else:
            assert self.arg(1) == self.ctrl
        self.e.wr(
            self.out() if self.original else self.arg(0), words(1, 0x44, 0x55, 0x66)
        )

    def pair(self, a, b):
        self.uc.reg_write(arm.UC_ARM64_REG_X1, b)
        return a

    def borrow(self, u, _kind, addr, size, value, _):
        assert (
            self.editing
            and addr == self.rc + 16
            and size == 8
            and self.e.rq(self.rc) == 3
        )
        name = "borrow" if value else "release"
        assert (value & MASK, self.e.rq(addr)) == ((MASK, 0) if value else (0, MASK))
        self.sites.add((name, u.reg_read(arm.UC_ARM64_REG_PC)))
        self.trace.append(name)

    def utf8(self):
        assert (
            self.e.rq(self.rc + 16) == MASK and self.e.rq(self.arg(0)) == self.input_id
        )
        data = self.live[self.input_id]
        dest = self.arg(1)
        assert self.arg(2) == (len(data) if dest else 0)
        if dest:
            self.dest = dest
            if data:
                self.e.wr(dest, data)
        self.trace.append("copy" if dest else "length")
        return len(data)

    def drop(self):
        if self.editing and self.e.rq(self.arg(0)) == self.input_id:
            assert (
                self.e.rq(self.rc + 16) == MASK
                and self.e.rq(self.obj + 8) == self.old_name
            )
            self.trace.append("drop")
        super().drop()

    def released(self, u, pc, size, arg):
        if self.editing and self.old_cap and self.arg(0) == self.old_name:
            assert self.arg(1) == self.old_cap and self.arg(2) == 1
            self.trace.append("free")
        super().released(u, pc, size, arg)

    def begin_save(self, u, pc, size, arg):
        assert self.editing and self.e.rd(self.obj, 24) == words(
            self.n, self.dest, self.n
        )
        assert self.e.rq(self.rc + 16) == MASK and not self.live
        self.trace.append("save")
        self.sites.add(("save", u.reg_read(arm.UC_ARM64_REG_LR) - 4))
        super().begin_save(u, pc, size, arg)

    def edit(self, i, unlocked, ok):
        name = VALUES[i]
        before = cfg(VALUES[i - 1], i or 0xFFFFFFFF, unlocked)
        self.editing = True
        self.e.wr(self.rc, words(2, 1, 0))
        self.seed(before)
        self.old_name, self.old_cap = self.e.rq(self.obj + 8), self.e.rq(self.obj)
        self.events, self.trace, self.dest, self.text_ptr = [], [], None, None
        self.write_ok, self.store_ok = ok, i % 2 == 0
        self.input_id = self.gstring(name)
        self.n = len(name.encode())
        self.e.call(self.entry, (self.ctrl, self.input_id), max_steps=100000)
        self.editing = False
        assert self.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC
        assert (
            self.e.rd(self.rc, 24) == words(2, 1, 0)
            and not self.live
            and self.opened is None
        )
        assert self.trace == ["borrow", "length", "copy", "drop"] + (
            ["free"] if self.old_cap else []
        ) + ["save", "release"], self.trace
        assert [e[0] for e in self.events] == ["save", "open"] + (
            ["store", "close", "drop_text", "unref"] if ok else []
        ), self.events
        expected = before | {"name": name}
        assert self.events[0] == ("save", expected)
        assert state(self.e, self.obj) == expected | {
            "counter": (before["counter"] + 1) & 0xFFFFFFFF
        }
        assert self.e.rd(self.obj, 24) == words(self.n, self.dest, self.n)
        result = self.events
        normalized = None
        if ok:
            text = self.events[2][1]
            assert (
                text
                == f"name: {name}\nskin: pink\nface: cat\nhat: crown\nmuted: true\n"
            )
            loaded, _ = self.run("new", file=text, env={"USERNAME": "fallback"})
            normalized = loaded["name"]
            assert normalized == (
                name.split("\n")[0].split(":")[0].strip() or "fallback"
            )
        return self.trace, result, normalized


def android(path=None):
    m = Names(path)
    rows = [
        m.edit(i, u, ok)
        for i in range(len(VALUES))
        for u in (False, True)
        for ok in (False, True)
    ]
    assert len(m.sites) == 3
    print(
        "Android",
        hex(m.entry),
        [(k, hex(a)) for k, a in sorted(m.sites)],
        len(rows),
        "edits, 20 saves reloaded",
    )
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--player", required=True, type=Path, nargs="+", action="extend")
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    images = player_elf_machines(args.player)
    windows()
    for arch, machine, run in (("Linux", 62, linux), ("Android", 183, android)):
        paths = [x for x in args.player if images[x] == machine]
        if not paths:
            print("SKIP", arch, "no comparison library")
            continue
        reference = run()
        for path in paths:
            rows = run(path)
            assert rows == reference, path
            print("Matched", arch, path)


if __name__ == "__main__":
    main()
