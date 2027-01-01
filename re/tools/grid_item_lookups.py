#!/usr/bin/env python3
"""Check five failed shop item lookups in Linux 2.0.60 and optional optimized players.

Both sides enter ready at the controller borrow. The reference uses Grid's
synthetic tree and texture maps. Players run load_items with host calls and
lookup results supplied here. Stop at panic_fmt before unwinding. No engine,
resource files or fixture writes.

.reference/venv/bin/python re/tools/grid_item_lookups.py --check [--previous OLD] [--player NEW]
Use --player-host shared for a host argument containing a borrowed loader.
Use --player-host direct for the loader contents pointer itself.
Use --player-abi unit to require a standalone call without a report output.
Use --player-abi inline for ready with no standalone call or observable return ABI.
"""

import argparse
import gc
import json
import re
import struct
from pathlib import Path
from typing import NamedTuple

from unicorn import x86_const

from graphwar_nodes_oracle import RootPanic
from linux_oracle import SHA256
from player_grid_methods import HOST, SCREEN, matches as grid_method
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


class InlineItems(NamedTuple):
    start: int
    entry: int
    after: int
    ctrl: int
    loader: int
    host: int
    drop_loader: int
    drop_ctrl: int
    spill: int | None

    def resume(self, u):
        # Only ready_copies skips the grid itself. Run both real release instructions.
        ctrl, loader = u.reg_read(self.ctrl), u.reg_read(self.loader)
        u.reg_write(self.drop_loader, loader)
        if self.spill is None:
            u.reg_write(self.drop_ctrl, ctrl)
        else:
            address = u.reg_read(SP) + self.spill
            eq(bytes(u.mem_read(address, 8)), words(ctrl))
        return self.after


def reg(name):
    return getattr(x86_const, "UC_X86_REG_" + name.upper())


def root_reload(previous, name):
    """The root may be reloaded from the stack just before the field read."""
    _, _, op, arg = previous
    if op != "mov":
        return None
    match = re.fullmatch(rf"{name}, qword ptr \[rsp \+ (0x[0-9a-f]+)\]", arg)
    if match is None:
        return None
    slot = int(match[1], 16)
    eq(0 <= slot <= 0x1000 - 8, True)
    return slot


def inline_items(m, ops):
    """Find both borrows and their releases around the three inlined VBox queries."""
    def sites(part, suffix):
        (target,) = {pc for pc, name in m.symbols if part in name and name.endswith(suffix)}
        return [j for _, j in calls(m, ops[0][0], target)]

    owner = "::GraphwarPlayerScreenControl>::"
    (ctor,) = sites(owner, "::new")
    skin, face, hat = sites("::GraphwarNodes>::get_node_by_name::<", "::VBoxContainer>")
    (target,) = [pc for pc, name in m.symbols if grid_method(name, "update_buttons_background")]
    (update,) = [j for _, j in calls(m, ops[0][0], target)]
    (replay,) = sites("::GraphwarReplayScreenControl>::", "::new")
    eq(ctor < skin < face < hat < update < replay, True)

    def matches(first, end, op, pattern):
        return [(i, match[1]) for i in range(first, end) if ops[i][2] == op
                and (match := re.fullmatch(pattern, ops[i][3]))]

    (cmp_at, ctrl), = matches(ctor, skin, "cmp", r"qword ptr \[(r\w+) \+ 0x10\], 0")
    (node, dst), = matches(cmp_at, skin, "mov", rf"(r\w+), qword ptr \[{ctrl} \+ 0x28\]")
    (base, loader), = matches(cmp_at, node, "lea", r"rax, \[(r\w+) \+ 0x18\]")
    stores = matches(base, node, "mov", r"qword ptr \[rsp \+ (0x\w+)\], rax")
    eq(len(stores) in (1, 2), True)
    host = int(stores[-1][1], 16)
    reuse = stores[-1][0] == node - 2
    if reuse:
        # With both handles spilled, ready can reuse the controller register
        # for the first node word. Its saved copy supplies the rest of the Gd.
        eq((dst, ctrl), ("r14", "r14"))
        eq(ops[node - 1][2:], ("mov", f"rax, {ctrl}"))
        eq(ops[node + 1][2], "lea")
        eq(ops[node + 1][3].startswith("rbx, [rip "), True)
        eq(ops[node + 2][2:], ("test", f"{ctrl}, {ctrl}"))
        eq(ops[node + 3][2], "je")
        eq(ops[node + 4][2:], ("mov", "r15, qword ptr [rax + 0x30]"))
        eq(ops[node + 5][2:], ("test", "r15, r15"))
        eq(ops[node + 6][2:], ops[node + 3][2:])
        eq(ops[skin + 2][2:], ("jne", ops[node + 3][3]))
        eq(ops[node + 7][2:], ("lea", "rdi, [rax + 0x28]"))
    else:
        eq(stores[-1][0], node - 1)
    # Some builds save the loader between incrementing the borrow count and
    # forming the host reference. Require the same spill at the final drop.
    stored = matches(base - 1, base, "mov", rf"qword ptr \[rsp \+ (0x\w+)\], {loader}")
    write = base - 1 - len(stored)
    eq(ops[write][2:], ("mov", f"qword ptr [{loader} + 0x10], rax"))
    eq(ops[write - 1][2:], ("inc", "rax"))
    eq(sum(row[2:] == ("lea", f"rsi, [rsp + {host:#x}]") for row in ops[hat:update]), 1)

    (dec, a), = matches(update, replay, "dec", r"qword ptr \[(r\w+) \+ 0x10\]")
    (inc, b), = matches(dec, replay, "inc", r"qword ptr \[(r\w+) \+ 0x10\]")
    if stored:
        eq(ops[dec - 1][2:], ("mov", f"{a}, qword ptr [rsp + {stored[0][1]}]"))
    spill = None
    if inc == dec + 2:
        (_, slot), = matches(dec + 1, inc, "mov", rf"{b}, qword ptr \[rsp \+ (0x\w+)\]")
        eq(ops[cmp_at - 2][2:], ("mov", f"{ctrl}, qword ptr [rsp + {slot}]"))
        spill = int(slot, 16)
    else:
        eq((inc, a == b), (dec + 1, False))
    if reuse:
        eq((len(stored), spill is not None, a, b), (1, True, "rax", "rax"))
    return InlineItems(ops[cmp_at][0], ops[node][0], ops[dec][0], reg(ctrl), reg(loader),
                       host, reg(a), reg(b), spill)


class Loader(Player):
    def __init__(self, path, expected_abi=None, expected_host=None, *, registration=False):
        super().__init__(path)
        self.load = self.method("load_items")
        self.capture = None if registration else Capture(self)
        self.expected_abi, self.expected_host = expected_abi, expected_host
        self.ctrl, self.loader = self.alloc(512) + 24, self.alloc(512)
        self.locate_ready()
        self.watch(self.inline.entry if self.inline else self.load, self.enter_load)
        # The typed helper consumes VBoxContainer and Control by value.
        # Its caller queries the three containers without a host vbox wrapper.
        helpers = [pc for pc, name in self.symbols if grid_method(name, "insert_button_in_vbox")]
        host_insert = f"<{HOST} as {SCREEN}::PlayerScreenHost>::insert"
        # Some typed builds inline insert_button_in_vbox into the host
        # method. Its caller still passes two Gd values, one register later.
        direct = len(list(calls(self, self.load, self.wrappers["VBoxContainer"])))
        eq(direct in (0, 3), True)
        self.host_insert = bool(direct and not helpers)
        self.typed = bool(helpers or self.host_insert)
        self.hook("::PlayerScreenHost>::configure", self.configure)
        if any(n.endswith("::PlayerScreenHost>::instantiate") for _, n in self.symbols):
            self.hook("::PlayerScreenHost>::instantiate", self.instantiate)
        else:
            scene = "::load::<godot_core::gen::classes::packed_scene::re_export::PackedScene, &str>"
            control = "::instantiate_as::<godot_core::gen::classes::control::re_export::Control>"
            self.hook(self.called(scene, 2), self.load_scene)
            self.hook(self.called("::PackedScene>>::check_rtti", 2), self.scene_check)
            self.hook(self.called(control, 2), self.scene_entry)
        self.cast_in_host = False
        self.casting = None
        if self.typed:
            if self.host_insert:
                self.insert_pc = self.one(host_insert)
                eq(len(list(calls(self, self.load, self.insert_pc))), 3)
            else:
                (self.insert_pc,) = helpers
            self.hook(self.wrappers["VBoxContainer"], self.vbox)
            for pc, name in self.symbols:
                if name.endswith("::VBoxContainer>>::check_rtti"):
                    self.hook(pc, self.clone_box)
                if name.endswith("::Control>>::check_rtti"):
                    self.hook(pc, self.clone_entry)
            if any("::GraphwarButton>>::owned_cast::<" in n and n.endswith("::Control>") for _, n in self.symbols):
                self.hook(self.find("::GraphwarButton>>::owned_cast::<", "::Control>"), self.cast_button)
            else:
                # button_entry can inline owned_cast. Leave the conversion
                # and its register return live, supplying only engine checks.
                self.called("::PlayerScreenHost>::button_entry", 1)
                self.cast_in_host = True
                self.hook("::Control as godot_core::obj::traits::GodotClass>::class_id", lambda u: 17)
                self.hook("::GraphwarButton>>::is_dynamic_class", self.dynamic_control)
            self.hook(self.find("::Control>>::owned_cast::<", "::Node>"), self.cast_entry)
        else:
            self.insert_pc = self.one(host_insert)
            self.hook("::PlayerScreenHost>::vbox", self.vbox)
            self.hook(self.find("::GraphwarButton>>::owned_cast::<", "::Node>"), self.cast_button)
        self.hook(self.insert_pc, self.insert)
        self.hook("::RefCounted>::unreference", self.unref)
        self.button_host = not any(n.endswith("::GraphwarButton>>::default_instance") for _, n in self.symbols)
        self.new_button = self.pick("::PlayerScreenHost>::new_button" if self.button_host
                                    else "::GraphwarButton>>::default_instance")
        self.hook(self.new_button, self.button)
        self.hook("::GraphwarButton>>::check_rtti", self.use_button)
        self.hook(self.find("::GraphwarNodes>::get_node_by_name_rec::<", "::GraphwarButton>"), self.child)
        checks = {p for p, n in self.symbols if n.endswith("::RefCounted>>::check_rtti")}
        self.has_ref_check, self.ref_checked = bool(checks), False
        for pc in checks:
            self.hook(pc, self.drop_check)
        self.groups = None
        if any(n.endswith("::GraphwarTextureLoader>::get_skin_texture") for _, n in self.symbols):
            for i, part in enumerate(("skin", "face", "hat")):
                self.hook(f"::GraphwarTextureLoader>::get_{part}_texture",
                          lambda u, group=i: self.texture(u, group))
        else:
            self.inline_maps()

    def called(self, suffix, expected):
        """Find the actual load_items target even when a generic has several bodies."""
        hits = {
            p: len(list(calls(self, self.load, p))) for p, n in self.symbols if n.endswith(suffix)
        }
        (target,) = [p for p, count in hits.items() if count]
        eq(hits[target], expected)
        return target

    def inline_maps(self):
        (self.groups,) = [r["items"] for r in map(json.loads, OUT.read_text().splitlines()) if "items" in r]
        eq(list(map(len, self.groups)), [15, 15, 27])
        self.hook(self.called("::BuildHasher>::hash_one::<&str>", 3), self.lookup_hash)
        self.hook(self.called("::Texture2D> as core::clone::Clone>::clone", 3), self.icon_clone)

    def seed_maps(self):
        # These builds read three independent String -> Texture2D maps.
        # Recreate only the present keys before the guest starts its scan.
        self.fields, self.buckets = [], []
        n = 0
        for i, names in enumerate(self.groups):
            end = self.alloc(32 * 40 + 48) + 32 * 40
            field = self.loader + 24 + 0x150 + 0x30 * i
            self.fields.append(field)
            self.buckets.append({})
            count = len(names) - int(self.missing in names)
            self.wr(field, words(end, 31, 28 - count, count, 1, 2))
            tags = bytearray(b"\xff" * 32)
            for k, name in enumerate(names):
                n += 1
                at = end - 40 * (k + 1)
                icon = (200 + n, 1200 + n)
                self.buckets[i][name] = (k, at + 24, icon)
                if name == self.missing:
                    continue
                tags[k] = 0
                key = name.encode()
                ptr = self.alloc(len(key))
                self.wr(ptr, key)
                self.wr(at, words(len(key), ptr, len(key), *icon))
            self.wr(end, bytes(tags + tags[:16]))

    def lookup_hash(self, u):
        self.idle()
        self.borrows(lookup=True)
        eq(self.direct, True)
        eq(u.reg_read(DI), self.fields[self.group] + 32)
        eq(len(self.lookups), len(self.inserted))
        self.key = self.rd(u.reg_read(SI), u.reg_read(DX)).decode()
        self.lookups.append((self.group, self.key))
        k, self.bucket, self.icon = self.buckets[self.group][self.key]
        # Keep the same hash on missing-key runs. The guest executes
        # the scan, exact key comparison and Option failure branch.
        return k

    def icon_clone(self, u):
        self.idle()
        eq(self.key == self.missing, False)
        eq(u.reg_read(DI), self.bucket)
        eq(self.rd(self.bucket, 16), words(*self.icon))
        u.reg_write(DX, self.icon[1])
        return self.icon[0]

    def load_scene(self, u):
        self.idle()
        eq((self.direct, self.shared), (True, True))
        eq(self.rd(u.reg_read(DI), u.reg_read(SI)), SCENE)
        self.scenes += 1
        self.scene = (300 + self.scenes, 1300 + self.scenes)
        self.scene_phase = "load"
        u.reg_write(DX, self.scene[1])
        return self.scene[0]

    def scene_check(self, u):
        eq(self.scene_phase, "load")
        eq(self.rd(u.reg_read(DI), 16), words(*self.scene))
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"upcast_ref")
        self.scene_phase = "check"

    def scene_entry(self, u):
        self.idle()
        eq(self.scene_phase, "check")
        eq(self.rd(u.reg_read(DI), 16), words(*self.scene))
        self.scene_phase = "entry"
        self.entry = (100 + self.scenes, 1100 + self.scenes)
        u.reg_write(DX, self.entry[1])
        return self.entry[0]

    def drop_check(self, u):
        eq(self.ref_checked, False)
        eq((u.reg_read(DI), u.reg_read(SI)), self.releases[0])
        self.ref_checked = True

    def locate_ready(self):
        # Enter ready immediately after storing the new controller. Resolve
        # both live registers and the loader field from this build's caller.
        ready = self.find("::GraphwarRootNode as ", "::INode>::ready")
        self.inline = None
        self.stack_end = self.stack
        if ready == self.load:
            ops, j = next(calls(self, ready, self.wrappers["VBoxContainer"]))
            self.inline = inline_items(self, ops)
            self.after = self.inline.after
            frame = next(arg for _, _, op, arg in ops if op == "sub" and arg.startswith("rsp, "))
            self.stack_end += int(frame.split(", ")[1], 16)
            eq(self.stack < self.stack_end <= self.stack + 0x1000, True)
        else:
            ((ops, j),) = calls(self, ready, self.load)
            self.after = ops[j][0] + ops[j][1]
        self.start, ctrl = next(
            (pc, match[1]) for pc, _, op, arg in reversed(ops[:j])
            if op == "cmp" and (match := re.fullmatch(r"qword ptr \[(r\w+) \+ 0x10\], 0", arg))
        )
        index, root, offset = next(
            (i, *match.groups()) for i, (pc, _, op, arg) in enumerate(ops[:j])
            if pc > self.start and op == "mov"
            and (match := re.fullmatch(r"r\w+, qword ptr \[(r\w+) \+ (0x[0-9a-f]+)\]", arg))
            and match[1] not in (ctrl, "rsp")
        )
        self.ctrl_reg = reg(ctrl)
        self.root_reg = reg(root)
        self.root_spill = root_reload(ops[index - 1], root)
        if self.inline:
            eq((self.start, self.ctrl_reg), (self.inline.start, self.inline.ctrl))
            if self.inline.spill is not None:
                eq(self.root_spill is not None and self.root_spill != self.inline.spill, True)
        offset = int(offset, 16)
        self.root = self.alloc(offset + 8)
        self.wq(self.root + offset, self.loader)

    def execute(self):
        self.wr(self.stack, b"\xaa" * 0x1000)
        self.uc.reg_write(SP, self.stack)
        self.uc.reg_write(self.ctrl_reg, self.ctrl - 24)
        if self.root_spill is None:
            self.uc.reg_write(self.root_reg, self.root)
        else:
            if self.inline and self.inline.spill is not None:
                self.wq(self.stack + self.inline.spill, self.ctrl - 24)
            self.wq(self.stack + self.root_spill, self.root)
        self.uc.emu_start(self.start, self.after, timeout=30_000_000)

    def enter_load(self, u, *_):
        # A report return and a shared loader coexist in transitional builds.
        # Inspect the call arguments and live Rc headers independently.
        if self.groups is not None:
            self.seed_maps()
        if self.inline:
            eq(u.reg_read(SP), self.stack)
            eq(u.reg_read(self.inline.ctrl), self.ctrl - 24)
            eq(u.reg_read(self.inline.loader), self.loader)
            self.host_ptr = self.stack + self.inline.host
            eq(self.rq(self.host_ptr), self.loader + 24)
            abi = "inline"
        else:
            eq(self.rq(u.reg_read(SP)), self.after)
            di, si, dx = (u.reg_read(r) for r in (DI, SI, DX))
            abi = "unit" if di == self.ctrl else "report"
            if abi == "report":
                eq(si, self.ctrl)
                eq(self.stack <= di < self.stack + 0x1000, True)
            self.host_ptr = si if abi == "unit" else dx
        # Direct players pass RcBox + 24 itself. Earlier builds pass a pointer
        # to a stack slot containing it, or to a host with a node and a loader.
        self.direct_loader = abi == "unit" and self.host_ptr == self.loader + 24
        if self.direct_loader:
            loader = self.host_ptr
            self.direct = True
            host = "direct"
        else:
            eq(self.stack <= self.host_ptr < self.stack + 0x1000, True)
            # A loader-only host has no node, even if passed by reference.
            self.direct = abi != "report" and self.rq(self.host_ptr) == self.loader + 24
            if self.direct:
                loader = self.rq(self.host_ptr)
            else:
                eq(self.rd(self.host_ptr + 24, 16), words(6, 1006))
                loader = self.rq(self.host_ptr + 40)
            eq(loader in (self.loader, self.loader + 24), True)
            host = "shared" if loader == self.loader + 24 else "owned"
        self.shared = loader == self.loader + 24
        self.observed_host = host
        if self.expected_abi:
            eq(abi, self.expected_abi)
        if self.expected_host:
            eq(host, self.expected_host)
        if abi != "report":
            eq(self.shared, True)
        if self.missing == next(iter(CASES)):
            entry = self.inline.entry if self.inline else self.load
            print("ready", hex(self.start), "load_items", hex(entry), abi, host)
        self.idle()

    def output(self, u, data):
        out = u.reg_read(DI)
        eq(u.reg_read(SP) < out <= self.stack_end - len(data), True)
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
            if self.cast_in_host and op == b"cast":
                eq((self.group, self.casting), (0, None))
                eq(self.rd(u.reg_read(DI), 24), self.button_handle)
                self.casting = self.button_handle
                return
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
        if self.button_host:
            # new_button needs only the output slot. Its unused receiver
            # may be omitted entirely by the optimizer.
            call = self.rd(self.rq(u.reg_read(SP)) - 2, 2)
            if call == b"\xff\xd1":
                eq((u.reg_read(CX), u.reg_read(SI)), (self.new_button, self.host_ptr))
            else:
                eq(call, b"\xff\xd2")
                eq(u.reg_read(DX), self.new_button)
        self.raw += 1
        self.entry = (30 + self.raw, 1030 + self.raw)
        self.button_handle = words(*self.entry, self.button_storage())
        return self.output(u, self.button_handle)

    def dynamic_control(self, u):
        self.idle()
        eq((self.rd(u.reg_read(DI), 24), u.reg_read(SI)), (self.casting, 17))
        self.casting = None
        self.typed_events.append("control")
        return 1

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
        entry = DX, CX
        if self.typed:
            box = (SI, DX) if self.host_insert else (DI, SI)
            if self.host_insert:
                entry = CX, R8
            eq(words(*(u.reg_read(reg) for reg in box)), self.box)
            plan = ["clone", "node"] if self.group else []
            plan += self.setter_events() + ["box"]
            if not self.group:
                plan.append("control")
            eq(self.typed_events, plan)
            self.typed_events.clear()
        else:
            eq(self.rd(u.reg_read(SI), 16), self.box)
        eq(tuple(u.reg_read(reg) for reg in entry), self.entry)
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
        eq(self.ref_checked, self.has_ref_check)
        self.ref_checked = False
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
        try:
            self.execute()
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
    ap.add_argument("--player-abi", choices=("report", "unit", "inline"), help="require this load_items form")
    ap.add_argument("--player-host", choices=("owned", "shared", "direct"), help="require this detected loader ABI")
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
