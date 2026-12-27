#!/usr/bin/env python3
"""Check five failed shop item lookups in Linux 2.0.60 and optional optimized players.

Both sides enter ready at the controller borrow. The reference uses Grid's
synthetic tree and texture maps. Players run load_items with host calls and
lookup results supplied here. Stop at panic_fmt before unwinding. No engine,
resource files or fixture writes.

.reference/venv/bin/python re/tools/grid_item_lookups.py --check [--previous OLD] [--player NEW]
Use --player-host shared to require the borrowed loader and retained scenes.
Use --player-abi unit to also require a load_items call without a report output.
"""

import argparse
import gc
import json
import re
import struct
from pathlib import Path

from unicorn import x86_const

from graphwar_nodes_oracle import RootPanic
from linux_oracle import SHA256
from player_grid_oracle import Grid, INSERT, LOAD, OUT, SCENE, VBOXES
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


class ReferenceGrid(Grid):
    """Observe the reference lookup and release order up to each panic."""

    def run_entry(self, pc, *args):
        eq((pc, *args), (LOAD, self.ctrl, self.loader))
        self.events = []
        self.unref = self.rq(0x9BA8B8)
        # Only trace hashes after Grid has seeded the texture maps.
        for target in (LOAD, 0x47DAA0, INSERT, self.unref, self.unwrap):
            self.trace(target, self.observe)
        self.uc.reg_write(x86_const.UC_X86_REG_RBX, self.ctrl - 24)
        self.uc.reg_write(x86_const.UC_X86_REG_R12, self.root)
        return super().run_entry(0x3A3FBA)

    def observe(self, u, pc):
        eq(self.rq(self.ctrl - 8), 2**64 - 1)
        eq(self.rq(self.loader - 8), 1)
        di, si, dx = (u.reg_read(r) for r in (DI, SI, DX))
        if pc == LOAD:
            eq((di, si), (self.ctrl, self.loader))
        elif pc == 0x47DAA0:
            group, rem = divmod(di - self.loader - 0x170, 48)
            eq(rem, 0)
            self.events.append(("lookup", group, self.rd(si, dx).decode()))
        elif pc == INSERT:
            self.events.append(("insert", di - 21, self.text[-1]))
        elif pc == self.unref:
            obj = self.rq(di)
            eq(self.rq(di + 8), obj + 1000)
            self.events.append(("scene",) if obj == 94 else ("texture", self.texture[obj]))


def reference(missing, items, fixture):
    grid = ReferenceGrid()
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
    attempted = keys + [(group, items[group][index])]
    events = []
    for g, key in keys:
        events.extend([("lookup", g, key), ("insert", g, key)])
        if g:
            events.append(("scene",))
        events.append(("texture", key))
    events.append(("lookup", *attempted[-1]))
    eq(grid.events, events)
    capture.report("reference", missing, ("unwrap", UNWRAP), len(keys), grid.raw_buttons, grid.scenes)
    return attempted, capture.result[:2]


class Loader(Player):
    def __init__(self, path, expected_abi=None, expected_host=None):
        super().__init__(path)
        self.load = self.find("::GraphwarPlayerScreenControl>::load_items::<", "::GodotPlayerScreenHost>")
        self.capture = Capture(self)
        self.expected_abi, self.expected_host = expected_abi, expected_host
        self.ctrl, self.loader = self.alloc(512) + 24, self.alloc(512)
        self.locate_ready()
        self.watch(self.load, self.enter_load)
        # The typed helper consumes VBoxContainer and Control by value.
        # Its caller queries the three containers without a host vbox wrapper.
        helpers = {pc for pc, name in self.symbols
                   if "::GraphwarPlayerScreenControl>::insert_button_in_vbox::<" in name}
        self.typed = bool(helpers)
        for name in ("instantiate", "configure"):
            self.hook(f"::PlayerScreenHost>::{name}", getattr(self, name))
        if self.typed:
            (self.insert_pc,) = helpers
            self.hook(self.wrappers["VBoxContainer"], self.vbox)
            for pc, name in self.symbols:
                if name.endswith("::VBoxContainer>>::check_rtti"):
                    self.hook(pc, self.clone_box)
                if name.endswith("::Control>>::check_rtti"):
                    self.hook(pc, self.clone_entry)
            self.hook(self.find("::GraphwarButton>>::owned_cast::<", "::Control>"), self.cast_button)
            self.hook(self.find("::Control>>::owned_cast::<", "::Node>"), self.cast_entry)
        else:
            self.insert_pc = self.pick("::PlayerScreenHost>::insert")
            self.hook("::PlayerScreenHost>::vbox", self.vbox)
            self.hook(self.find("::GraphwarButton>>::owned_cast::<", "::Node>"), self.cast_button)
        self.hook(self.insert_pc, self.insert)
        self.hook("::RefCounted>::unreference", self.unref)
        self.hook("::GraphwarButton>>::default_instance", self.button)
        self.hook("::GraphwarButton>>::check_rtti", self.use_button)
        self.hook(self.find("::GraphwarNodes>::get_node_by_name_rec::<", "::GraphwarButton>"), self.child)
        for i, part in enumerate(("skin", "face", "hat")):
            self.hook(f"::GraphwarTextureLoader>::get_{part}_texture",
                      lambda u, group=i: self.texture(u, group))

    def locate_ready(self):
        # Enter ready immediately after storing the new controller. Resolve
        # both live registers and the loader field from this build's caller.
        ready = self.find("::GraphwarRootNode as ", "::INode>::ready")
        ((ops, j),) = calls(self, ready, self.load)
        self.after = ops[j][0] + ops[j][1]
        self.start, ctrl = next(
            (pc, match[1]) for pc, _, op, arg in reversed(ops[:j])
            if op == "cmp" and (match := re.fullmatch(r"qword ptr \[(r\w+) \+ 0x10\], 0", arg))
        )
        root, offset = next(
            match.groups() for pc, _, op, arg in ops[:j]
            if pc > self.start and op == "mov"
            and (match := re.fullmatch(r"r\w+, qword ptr \[(r\w+) \+ (0x[0-9a-f]+)\]", arg))
            and match[1] not in (ctrl, "rsp")
        )
        self.ctrl_reg = getattr(x86_const, "UC_X86_REG_" + ctrl.upper())
        self.root_reg = getattr(x86_const, "UC_X86_REG_" + root.upper())
        offset = int(offset, 16)
        self.root = self.alloc(offset + 8)
        self.wq(self.root + offset, self.loader)

    def enter_load(self, u, *_):
        # A report return and a shared loader coexist in transitional builds.
        # Inspect the call arguments and live Rc headers independently.
        eq(self.rq(u.reg_read(SP)), self.after)
        di, si, dx = (u.reg_read(r) for r in (DI, SI, DX))
        self.unit = di == self.ctrl
        if not self.unit:
            eq(si, self.ctrl)
            eq(self.stack <= di < self.stack + 0x1000, True)
        self.host_ptr = si if self.unit else dx
        eq(self.stack <= self.host_ptr < self.stack + 0x1000, True)
        # A loader-only host has no Node or FileAccess. Rust can leave the
        # unused receiver registers undefined in methods with no host reads.
        self.direct = self.unit and self.rq(self.host_ptr) == self.loader + 24
        if self.direct:
            loader = self.rq(self.host_ptr)
        else:
            eq(self.rd(self.host_ptr + 24, 16), words(6, 1006))
            loader = self.rq(self.host_ptr + 40)
        eq(loader in (self.loader, self.loader + 24), True)
        self.shared = loader == self.loader + 24
        abi = "unit" if self.unit else "report"
        host = "shared" if self.shared else "owned"
        if self.expected_abi:
            eq(abi, self.expected_abi)
        if self.expected_host:
            eq(host, self.expected_host)
        if self.unit:
            eq(host, "shared")
        if self.missing == next(iter(CASES)):
            print("ready", hex(self.start), "load_items", hex(self.load), abi, host)
        self.idle()

    def output(self, u, data):
        out = u.reg_read(DI)
        eq(u.reg_read(SP) < out <= self.stack - len(data), True)
        self.wr(out, data)
        return out

    def borrows(self, lookup=False):
        eq(self.rq(self.ctrl - 8), 2**64 - 1)
        eq(self.rd(self.loader, 24), words(1 if self.shared else 2, 1, int(self.shared or lookup)))

    def idle(self):
        eq(self.releases, [])
        self.borrows()

    def vbox(self, u):
        self.idle()
        if not self.direct:
            eq(u.reg_read(SI), self.host_ptr)
        self.group += 1
        if self.typed:
            eq((u.reg_read(SI), u.reg_read(DX)), (6, 1006))
        elif self.direct:
            eq(u.reg_read(DX), self.ctrl)
        name, n = (CX, R8) if self.direct else (DX, CX)
        eq(self.rd(u.reg_read(name), u.reg_read(n)), VBOXES[self.group].encode())
        self.box = words(21 + self.group, 1021 + self.group)
        return self.output(u, words(1) + self.box)

    def clone_box(self, u):
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"clone")
        eq(self.rd(u.reg_read(DI), 16), self.box)
        eq(len(self.inserted) + 1, len(self.lookups))
        self.typed_events.append("box")

    def clone_entry(self, u):
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"clone")
        eq(self.rd(u.reg_read(DI), 16), words(*self.entry))
        self.typed_events.append("clone")

    def cast_entry(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), self.entry)
        self.typed_events.append("node")
        return self.output(u, words(0, *self.entry))

    def use_button(self, u):
        if self.typed:
            op = self.rd(u.reg_read(SI), u.reg_read(DX))
            eq(op in (b"upcast_ref", b"bind_mut"), True)
            button = self.foreground if self.group else self.entry
            eq(self.rd(u.reg_read(DI), 16), words(*button))
            self.typed_events.append("borrow" if op == b"upcast_ref" else "bind")

    def button_storage(self):
        # RawGd::bind_mut follows the third word to the instance and cell.
        # Keep real callback registration live even when storage is inlined.
        storage = self.alloc(64)
        cell = self.alloc(32)
        button = self.alloc(144)
        self.wq(storage, cell)
        self.wq(cell + 8, button)
        self.wr(button + 56, words(0, 8, 0))
        return storage

    def button(self, u):
        self.idle()
        eq(self.group, 0)
        self.raw += 1
        self.entry = (30 + self.raw, 1030 + self.raw)
        return self.output(u, words(*self.entry, self.button_storage()))

    def cast_button(self, u):
        self.idle()
        eq(self.rd(u.reg_read(SI), 16), words(*self.entry))
        if self.typed:
            self.typed_events.append("control")
        return self.output(u, words(0, *self.entry))

    def texture(self, u, group):
        eq(self.releases, [])
        self.borrows(lookup=True)
        eq((self.group, u.reg_read(SI)), (group, self.loader + 24))
        eq(len(self.lookups), len(self.inserted))
        self.key = self.rd(u.reg_read(DX), u.reg_read(CX)).decode()
        self.lookups.append((group, self.key))
        self.icon = (200 + len(self.lookups), 1200 + len(self.lookups))
        return self.output(u, words(int(self.key != self.missing), *self.icon))

    def instantiate(self, u):
        self.idle()
        host, path, length = (SI, DX, CX) if self.shared else (DI, SI, DX)
        if not self.direct:
            eq(u.reg_read(host), self.host_ptr)
        eq(self.rd(u.reg_read(path), u.reg_read(length)), SCENE)
        self.scenes += 1
        self.entry = (100 + self.scenes, 1100 + self.scenes)
        if self.shared:
            self.scene = (300 + self.scenes, 1300 + self.scenes)
            return self.output(u, words(*self.entry, *self.scene))
        u.reg_write(DX, self.entry[1])
        return self.entry[0]

    def child(self, u):
        self.idle()
        eq((u.reg_read(SI), u.reg_read(DX)), self.entry)
        eq(self.rd(u.reg_read(CX), u.reg_read(R8)), b"Button")
        self.child_queries += 1
        if self.typed:
            eq(self.typed_events, ["clone", "node"])
        hide = self.missing.endswith("_button") and self.group == CASES[self.missing][2]
        self.foreground = (500 + self.scenes, 1500 + self.scenes)
        return self.output(u, words(int(not hide), *self.foreground, self.button_storage()))

    def configure(self, u):
        self.idle()
        if not self.direct:
            eq(u.reg_read(DI), self.host_ptr)
        button = self.foreground if self.group else self.entry
        eq(self.rd(u.reg_read(SI), 16), words(*button))
        if self.shared:
            eq(self.rd(u.reg_read(DX), 16), words(*self.icon))
            item, length = CX, R8
        else:
            eq((u.reg_read(DX), u.reg_read(CX)), self.icon)
            item, length = R8, R9
        eq(len(self.configured), len(self.inserted))
        key = self.rd(u.reg_read(item), u.reg_read(length)).decode()
        if self.typed:
            self.typed_events.append("configure")
        self.configured.append((self.group, key))

    def insert(self, u):
        self.idle()
        if not self.direct:
            eq(u.reg_read(DI), self.host_ptr)
        if self.typed:
            eq(words(u.reg_read(DI), u.reg_read(SI)), self.box)
            plan = ["clone", "node"] if self.group else []
            plan += self.setter_events() + ["box"]
            if not self.group:
                plan.append("control")
            eq(self.typed_events, plan)
            self.typed_events.clear()
        else:
            eq(self.rd(u.reg_read(SI), 16), self.box)
        eq((u.reg_read(DX), u.reg_read(CX)), self.entry)
        eq(len(self.configured), len(self.inserted) + 1)
        self.inserted.append((self.group, self.key))
        if self.shared:
            # Only completed entries are released before panic_fmt. Keep the
            # scene alive through insertion, and release it before the icon.
            if self.group:
                self.releases.append(self.scene)
            self.releases.append(self.icon)

    def setter_events(self):
        return ["configure", "bind"]

    def unref(self, u):
        self.borrows()
        eq(bool(self.releases), True)
        eq(self.rd(u.reg_read(DI), 16), words(*self.releases.pop(0)))
        return 0  # Other owners remain.

    def run(self, missing, fixture, keys, expected, label):
        self.missing, self.group = missing, -1
        self.typed_events = []
        self.configured, self.inserted, self.lookups = [], [], []
        self.releases = []
        self.raw = self.scenes = self.child_queries = 0
        self.capture.pending = None
        # No saved-skin read before these failures. Start with a live Rc,
        # no active borrows and an empty Weak in the screen controller.
        self.wr(self.ctrl - 24, words(1, 1, 0, 0, 2**64 - 1, 6, 1006))
        self.wr(self.loader, words(1, 1, 0))
        self.wr(self.stack, b"\xaa" * 0x1000)
        self.uc.reg_write(SP, self.stack)
        self.uc.reg_write(self.ctrl_reg, self.ctrl - 24)
        self.uc.reg_write(self.root_reg, self.root)
        try:
            self.uc.emu_start(self.start, self.after, timeout=30_000_000)
        except Done:
            pass
        else:
            raise AssertionError((missing, "load_items returned without a panic"))
        self.idle()
        eq(self.lookups, keys)
        eq(self.typed_events, ["clone", "node"] if self.typed and missing.endswith("_button") else [])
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
    ap.add_argument("--player-abi", choices=("report", "unit"), help="require this detected --player ABI")
    ap.add_argument("--player-host", choices=("owned", "shared"), help="require this detected loader ABI")
    args = ap.parse_args()
    if (args.player_abi or args.player_host) and not args.player:
        ap.error("--player-abi and --player-host require --player")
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
        abi, host = (args.player_abi, args.player_host) if label == "player" else ("report", "owned")
        loader = Loader(path.resolve(), abi, host)
        locations = set()
        for missing, (fixture, keys, error) in samples.items():
            if label == "previous":
                error = "expect", b"Button" if missing.endswith("_button") else missing.encode()
            locations.add(loader.run(missing, fixture, keys, error, label))
        eq(len(locations), len(CASES))
    print("Checked three missing textures and two missing foreground buttons.")


if __name__ == "__main__":
    main()
