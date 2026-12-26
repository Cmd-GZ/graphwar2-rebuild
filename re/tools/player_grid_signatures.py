#!/usr/bin/env python3
"""Check 2.0.60 shop call sites and Linux lifetimes with the existing synthetic Godot tree.

Run from the repository root with --check.
This does not write fixtures. The Linux run starts in ready, after storing the controller.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from unicorn.x86_const import (
    UC_X86_REG_RAX as AX, UC_X86_REG_RBX as BX, UC_X86_REG_RCX as CX, UC_X86_REG_RDX as DX,
    UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RIP as IP, UC_X86_REG_R12 as R12,
)
from macos_grid_check import PREFIX
from macos_symbols import images
from naming_android import AND_SO_REL, Elf64, HASH_SUFFIX, demangle_all

os.environ.setdefault("GW2_SO", str(Path(".reference/game/libgraphwarrust.so").resolve()))
from player_grid_oracle import Grid, INSERT, LOAD, OUT, PAINT, REFRESH

NAMES = ("load_items", "insert_button_in_vbox", "update_buttons_background",
         "update_buttons_background_in_vbox", "skin_button_pressed")


def check_calls(label, arm, methods, span, symbols=None):
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    load, insert, refresh, paint, click = map(methods.__getitem__, NAMES)
    print(label, "entries", *(hex(methods[name]) for name in NAMES))
    for owner, expected in ((load, [insert] * 3 + [refresh]), (refresh, [paint, paint]), (click, [refresh])):
        calls = [(pc, int(operand.lstrip("#"), 16))
                 for pc, _, op, operand in decoder.disasm_lite(span(owner), owner)
                 if op in ("call", "bl") and operand.lstrip("#").startswith("0x")]
        grid = [(pc, target) for pc, target in calls if target in methods.values()]
        assert [target for _, target in grid] == expected, (label, grid)
        print(f"  {owner:#x} ->", *(f"{pc:#x}" for pc, _ in grid))
    if symbols:
        for owner, n in ((load, 3), (paint, 1)):
            targets = [(pc, symbols.get(int(arg.lstrip("#"), 16), ""))
                       for pc, _, op, arg in decoder.disasm_lite(span(owner), owner)
                       if op in ("call", "bl") and arg.lstrip("#").startswith("0x")]
            icon = [pc for pc, sym in targets if "::set_button_icon::<core::option::Option<&" in sym
                    and "Texture2D" in sym]
            assert len(icon) == n, (label, icon)
            if owner == load:
                binds = [pc for pc, sym in targets if "GraphwarButton>>::bind_mut" in sym]
                assert len(binds) == 6, (label, binds)
                print("  bind_mut", *map(hex, binds))
            print("  set_button_icon::<Option<&Gd<Texture2D>>>", *map(hex, icon))


def symbols():
    elf = Elf64(AND_SO_REL)
    assert sha256(elf.data).hexdigest() == "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
    entries = [row for row in elf.symtab() if row["type"] == 2 and "GraphwarPlayerScreenControl" in row["name"]]
    prefix = PREFIX[1:-3] + "::"
    methods, sizes = {}, {}
    for row, name in zip(entries, demangle_all([x["name"] for x in entries])):
        if name.startswith(prefix):
            name = HASH_SUFFIX.sub("", name[len(prefix):]).replace("{{closure}}", "{closure#0}")
            methods[name] = row["value"]
            sizes[row["value"]] = row["size"]
    check_calls("Android arm64", True, methods, lambda a: elf.read(a, sizes[a]))
    print("  Android named bodies and closures", sorted(methods))
    for arch, m in images().items():
        paths = {name[len(PREFIX):]: m.one(name) for name in m.names if name.startswith(PREFIX)}
        assert paths.keys() == methods.keys() | {"new"}
        defs = {a: name for name, addresses in m.names.items() for a in addresses}
        check_calls("macOS " + arch, arch == "arm64", paths, m.span, defs)


class Trace(Grid):
    def __init__(self, change_returns):
        super().__init__()
        self.change = change_returns
        self.events = []
        self.returns = []
        self.unref = self.rq(0x9BA8B8)
        self.end_mut = self.rq(0x9BA7E8)
        for pc in (LOAD, INSERT, REFRESH, PAINT, 0x41CE80, self.unref, 0x4098F0, self.end_mut, 0x3EC6F0,
                   0x4F6FDC, 0x3A400D, 0x4F7FA6, 0x4F86C6, 0x4F82EB, 0x4F6FF3):
            self.trace(pc, self.observe)

    def run_entry(self, pc, *args):
        assert (pc, *args) == (LOAD, self.ctrl, self.loader)
        self.uc.reg_write(BX, self.ctrl - 24)
        self.uc.reg_write(R12, self.root)
        self.invoke_sparse(0x3A3FBA)
        assert self.events[-1] == ("ready", 0)

    def observe(self, u, pc):
        di, si, dx, cx = (u.reg_read(reg) for reg in (DI, SI, DX, CX))
        if pc == 0x3A400D:
            assert self.rq(self.ctrl - 8) == self.rq(self.loader - 8) == 0
            self.events.append(("ready", 0))
            u.reg_write(IP, 0xDEADBEEF)
            return
        assert self.rq(self.ctrl - 8) == (1 << 64) - 1 and self.rq(self.loader - 8) == 1
        if pc == LOAD:
            assert (di, si) == (self.ctrl, self.loader)
        elif pc == REFRESH:
            assert (di, cx) == (self.ctrl, self.loader)
            assert self.rq(self.config - 8) == 0
            assert self.rd(si, dx) == b"yellow" and self.rq(self.config + 32) != si
            self.saved = (si, dx)
            self.events.append(("refresh", 0))
        elif pc == 0x4F6FDC:
            assert (di, si) == self.saved and dx == 1
            self.events.append(("free", 0))
        elif pc in (INSERT, PAINT):
            assert si == di + 1000 and cx == dx + 1000
            self.events.append(("insert" if pc == INSERT else "paint", di, dx))
        elif pc in (self.unref, 0x41CE80):
            self.events.append(("unref" if pc == self.unref else "clone", self.rq(di)))
        elif pc in (0x4098F0, 0x3EC6F0):
            self.events.append(("borrow" if pc == 0x4098F0 else "icon", self.rq(si)))
        elif pc == self.end_mut:
            self.events.append(("release", 0))
        else:
            assert self.rd(pc, 1) == b"\xc3"
            self.returns.append(pc)
            if self.change:
                u.reg_write(AX, 0x5151515151515151)
                u.reg_write(DX, 0x6262626262626262)

    def check(self):
        row = self.load_grid()
        expected = []
        for group, count in enumerate((15, 15, 27)):
            box = 21 + group
            entries = [item for r in self.tree[box] for item in self.tree[r]]
            assert len(entries) == count
            for n, entry in enumerate(entries):
                tex = 200 + 40 * group + n
                button = entry + (460 if group else 0)
                expected.extend([("clone", tex), ("icon", tex)])
                expected.extend([("borrow", button), ("release", 0)] * 2)
                expected.append(("insert", box, entry))
                if group:
                    expected.append(("unref", 94))
                expected.append(("unref", tex))
        yellow = 205
        expected.extend([("refresh", 0), ("clone", yellow)])
        for box, n in ((22, 15), (23, 27)):
            expected.extend([("clone", yellow), ("paint", box, yellow)])
            expected.extend([("icon", yellow)] * n)
            expected.append(("unref", yellow))
        expected.extend([("unref", yellow), ("free", 0), ("ready", 0)])
        assert self.events == expected
        assert self.returns == [0x4F7FA6] * 57 + [0x4F86C6] * 2 + [0x4F82EB, 0x4F6FF3]
        assert row == next(x for x in map(json.loads, OUT.read_text().splitlines()) if "items" in x)
        print("Linux", "altered RAX/RDX" if self.change else "original", len(self.events),
              "events,", len(self.returns), "returns, same fixture")
        return self.events, self.added, self.painted, self.text


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        raise SystemExit("run without -O")
    symbols()
    assert Trace(False).check() == Trace(True).check()
