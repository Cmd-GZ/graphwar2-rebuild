#!/usr/bin/env python3
"""Check five failed shop item lookups in Linux 2.0.60 and optional optimized players.

The reference runs Grid's synthetic tree and texture maps. Players run the
load_items loops with host calls and lookup results supplied here. Stop at
panic_fmt, before unwinding. No engine, resource files or fixture writes.

.reference/venv/bin/python re/tools/grid_item_lookups.py --check [--previous OLD] [--player NEW]
"""

import argparse
import gc
import json
import struct
from pathlib import Path

from graphwar_nodes_oracle import RootPanic
from linux_oracle import SHA256
from player_grid_oracle import Grid, OUT, SCENE, VBOXES
from player_machine import CX, DI, DX, R8, R9, SI, SP
from player_node_misses import Done, Lookup, Player, UNWRAP, calls
from replay_owner import eq, words

# Only the pinned reference uses fixed call sites and source coordinates.
# Each group index names the VBox being filled when the lookup fails.
CASES = {
    "pink": (0x4F721B, "139:74", 0),
    "blue_eyes": (0x4F6446, "159:74", 1),
    "face_button": (0x4F6DD9, "165:64", 1),
    "mohawk": (0x4F6B06, "186:73", 2),
    "hat_button": (0x4F7039, "192:64", 2),
}


class Capture:
    """Validate the actual caller and decode the Rust diagnostic through panic_fmt."""

    def __init__(self, m):
        self.m = m
        self.pending = None
        self.sites = {}
        if isinstance(m, Grid):
            slot = 0x9BA870
            m.unwrap = m.rq(slot)
            eq(m.unwrap, 0x925410)
            del m.hook_funcs[m.unwrap]
            for pc, _, _ in CASES.values():
                eq(m.rd(pc, 6), b"\xff\x15" + struct.pack("<i", slot - pc - 6))
                self.sites[m.unwrap, pc + 6] = pc
            m.trace(m.unwrap, self.failed)
            m.hook(m.rq(0x9BA698), self.panic)
        else:
            targets = {m.unwrap}
            targets.update(pc for pc, name in m.symbols if name == "core::option::expect_failed")
            for target in targets:
                for ops, j in calls(m, m.load, target):
                    pc, size = ops[j][:2]
                    self.sites[target, pc + size] = pc
                m.watch(target, self.failed)
            m.hook(m.fmt, self.panic)

    def failed(self, u, pc, *_):
        self.call = self.sites[pc, self.m.rq(u.reg_read(SP))]
        Lookup.failure(self, u, pc)

    def panic(self, u):
        try:
            Lookup.panic(self, u)
        except Done as exc:
            self.result = exc.args
            # Let Grid finish its own checks on row contents, icons and subscriptions.
            if isinstance(self.m, Grid):
                raise RootPanic(*map(int, self.result[2].split(":"))) from None
            raise

    def report(self, label, missing, expected, configured, raw, scenes):
        kind, message, location = self.result
        if (kind, message) != expected:
            raise ValueError((label, missing, hex(self.call), self.result, "wanted", expected))
        print(label, missing, hex(self.call), location, kind, message,
              "configured", configured, "raw", raw, "scenes", scenes)


def reference(missing, items, fixture):
    grid = Grid()
    capture = Capture(grid)
    row = grid.load_grid(missing)
    eq(row, fixture)
    pc, location, group = CASES[missing]
    eq((capture.call, capture.result), (pc, ("unwrap", UNWRAP, location)))
    keys = [(i, key) for i, sizes in enumerate(row["rows"]) for key in items[i][:sum(sizes)]]
    eq(grid.text, [key for _, key in keys])
    # Include the last attempted item, which was never configured or inserted.
    index = sum(row["rows"][group])
    if missing.endswith("_button"):
        eq(index, 0)
    else:
        eq(items[group][index], missing)
    capture.report("reference", missing, ("unwrap", UNWRAP), len(keys), grid.raw_buttons, grid.scenes)
    return keys + [(group, items[group][index])], capture.result[:2]


class Loader(Player):
    def __init__(self, path):
        super().__init__(path)
        # A whole-function invocation needs the standalone entry, never Root::ready.
        self.load = self.find("::GraphwarPlayerScreenControl>::load_items::<", "::GodotPlayerScreenHost>")
        self.capture = Capture(self)
        self.ctrl, self.host, self.loader = (self.alloc(512) for _ in range(3))
        # No saved-skin read before these failures. Use an empty Weak and live loader.
        self.wr(self.ctrl, words(0, 2**64 - 1, 6, 1006))
        self.wr(self.host, words(0, 0, 0, 6, 1006, self.loader))
        self.wr(self.loader, words(2, 1, 0))
        for name in ("vbox", "instantiate", "configure", "insert"):
            self.hook(f"::PlayerScreenHost>::{name}", getattr(self, name))
        self.hook("::GraphwarButton>>::default_instance", self.button)
        self.hook("::GraphwarButton>>::check_rtti", lambda _: 0)
        self.hook(self.find("::GraphwarButton>>::owned_cast::<", "::Node>"), self.cast_button)
        self.hook(self.find("::GraphwarNodes>::get_node_by_name_rec::<", "::GraphwarButton>"), self.child)
        for i, part in enumerate(("skin", "face", "hat")):
            self.hook(f"::GraphwarTextureLoader>::get_{part}_texture",
                      lambda u, group=i: self.texture(u, group))

    def vbox(self, u):
        eq(u.reg_read(SI), self.host)
        self.group += 1
        eq(self.rd(u.reg_read(DX), u.reg_read(CX)), VBOXES[self.group].encode())
        self.box = words(21 + self.group, 1021 + self.group)
        self.wr(u.reg_read(DI), words(1) + self.box)

    def button(self, u):
        eq(self.group, 0)
        self.raw += 1
        self.entry = (30 + self.raw, 1030 + self.raw)
        self.wr(u.reg_read(DI), words(*self.entry, 2002))

    def cast_button(self, u):
        eq(self.rd(u.reg_read(SI), 16), words(*self.entry))
        self.wr(u.reg_read(DI), words(0, *self.entry))

    def texture(self, u, group):
        eq((self.group, u.reg_read(SI), self.rq(self.loader + 16)), (group, self.loader + 24, 1))
        eq(len(self.lookups), len(self.inserted))
        self.key = self.rd(u.reg_read(DX), u.reg_read(CX)).decode()
        self.lookups.append((group, self.key))
        self.icon = (200 + len(self.lookups), 1200 + len(self.lookups))
        self.wr(u.reg_read(DI), words(int(self.key != self.missing), *self.icon))

    def instantiate(self, u):
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), SCENE)
        self.scenes += 1
        self.entry = (100 + self.scenes, 1100 + self.scenes)
        u.reg_write(DX, self.entry[1])
        return self.entry[0]

    def child(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), self.entry)
        eq(self.rd(u.reg_read(CX), u.reg_read(R8)), b"Button")
        self.child_queries += 1
        hide = self.missing.endswith("_button") and self.group == CASES[self.missing][2]
        self.foreground = (500 + self.scenes, 1500 + self.scenes)
        self.wr(u.reg_read(DI), words(int(not hide), *self.foreground, 2002))

    def configure(self, u):
        button = self.foreground if self.group else self.entry
        eq(self.rd(u.reg_read(SI), 16), words(*button))
        eq((u.reg_read(DX), u.reg_read(CX)), self.icon)
        eq(len(self.configured), len(self.inserted))
        key = self.rd(u.reg_read(R8), u.reg_read(R9)).decode()
        self.configured.append((self.group, key))

    def insert(self, u):
        eq(self.rd(u.reg_read(SI), 16), self.box)
        eq((u.reg_read(DX), u.reg_read(CX)), self.entry)
        eq(len(self.configured), len(self.inserted) + 1)
        self.inserted.append((self.group, self.key))

    def run(self, missing, fixture, keys, expected, label):
        self.missing, self.group = missing, -1
        self.configured, self.inserted, self.lookups = [], [], []
        self.raw = self.scenes = self.child_queries = 0
        self.capture.pending = None
        try:
            self.invoke(self.load, self.alloc(64), self.ctrl, self.host)
        except Done:
            pass
        else:
            raise AssertionError((missing, "load_items returned without a panic"))
        eq(self.rq(self.loader + 16), 0)
        eq(self.lookups, keys)
        eq(self.configured, keys[:-1])
        eq(self.inserted, keys[:-1])
        eq((self.raw, self.scenes), (fixture["raw"], fixture["scenes"]))
        eq(self.child_queries, self.scenes)
        self.capture.report(label, missing, expected, len(self.inserted), self.raw, self.scenes)
        return self.capture.result[2]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", type=Path, help="unstripped optimized Linux player with named expect errors")
    ap.add_argument("--player", type=Path, help="unstripped optimized Linux player matching the original")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O to retain oracle assertions")
    for path in (args.previous, args.player):
        if path and not path.is_file():
            ap.error(f"missing player library: {path}")

    rows = [json.loads(line) for line in OUT.read_text(encoding="utf-8").splitlines()]
    loads = [r for r in rows if r["case"] == "load" and r["saved"] == "yellow"]
    [items] = [r["items"] for r in loads if r["missing"] is None]
    print("Linux reference", SHA256)
    samples = {}
    for missing in CASES:
        [fixture] = [r for r in loads if r["missing"] == missing]
        keys, error = reference(missing, items, fixture)
        samples[missing] = fixture, keys, error
        gc.collect()

    for label, path in (("previous", args.previous), ("player", args.player)):
        if path is None:
            continue
        print(label, path)
        loader = Loader(path.resolve())
        locations = set()
        for missing, (fixture, keys, error) in samples.items():
            if label == "previous":
                error = "expect", b"Button" if missing.endswith("_button") else missing.encode()
            locations.add(loader.run(missing, fixture, keys, error, label))
        eq(len(locations), len(CASES))
    print("Checked three missing textures and two missing foreground buttons.")


if __name__ == "__main__":
    main()
