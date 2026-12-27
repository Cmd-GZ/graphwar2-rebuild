#!/usr/bin/env python3
"""Run original and unstripped player EntityDrawer::process with live caches.

No Godot, graphics, wall clock or sockets. Engine calls use inert handles.
Compare queue drains after each event and once per batch. Removal and
reinsertion can share a draw pass.
"""

from pathlib import Path
from struct import pack, unpack
from hashlib import sha256
import argparse

from unicorn import UC_HOOK_MEM_WRITE
from entity_label_lifetime import Mirror, Q
from entity_sprite_oracle import Sprites, initial, LAYERS, NAMES
from game_client_oracle import HIGH
from linux_oracle import LinuxOracle, REF_DIR, SHA256, emu, _require as check
from player_machine import DI, DX, IP, SI, SP, XMM0
from server_connection_oracle import frame as encode
from setup_rows_oracle import Rows

ALT = ("green", "green_eyes", "no_hat")
LIFETIME = frozenset(("EntityRemoved", "PosInfo", "LifeInfo", *[k + "GraphicsInfo" for k in LAYERS]))


def appearance(names):
    return [(k + "GraphicsInfo", dict(entity_id=107, graphics_str=n)) for k, n in zip(LAYERS, names)]


def life(value):
    return "LifeInfo", dict(entity_id=107, alive=value)


def remove(entity=107):
    return "EntityRemoved", dict(entity_id=entity)


def add(owner, text, names, alive=True, x=4.5):
    return [
        ("NameInfo", dict(entity_id=owner, name=text)),
        ("SoldierInfo", dict(soldier_id=107, player_id=owner)),
        ("TeamInfo", dict(entity_id=107, team="Team1")),
        ("PosInfo", dict(entity_id=107, pos_x=x, pos_y=5.0, radius=0.5)),
        *appearance(names),
        life(alive),
    ]


def frames():
    yield "live", 70, [*initial(), *appearance(NAMES), ("NameInfo", dict(entity_id=7, name="A"))]
    yield "death", 80, [life(False)]
    yield "last-fade", 139, []
    yield "hidden", 140, []
    yield "still-hidden", 141, []
    yield "revive", 142, [life(True)]
    yield "stable", 143, []
    yield "death2", 144, [life(False)]
    yield "hidden2", 204, []
    yield "remove-hidden", 205, [remove()]
    yield "empty", 206, []
    yield "readd", 207, add(7, "B", ALT)
    yield "death3", 208, [life(False)]
    yield "hidden3", 268, []
    yield "remove-readd-same-draw", 269, [remove(), *add(7, "C", NAMES, x=-4.75)]
    yield "stable-after-reuse", 270, []
    yield "removed-after-reuse", 271, [remove()]
    yield "readd-dead", 272, add(7, "D", NAMES, False)
    yield "revive-after-readd", 273, [life(True)]
    yield "remove-owner", 274, [remove(7)]
    yield "empty2", 275, []
    unnamed = add(7, "E", ALT, False)
    yield "readd-unnamed-dead", 276, unnamed[1:]
    yield "late-name-dead", 277, unnamed[:1]
    yield "late-name-hidden", 336, []
    yield "late-name-revive", 337, [life(True)]
    yield "remove-owner-again", 338, [remove(7)]
    yield "readd-unnamed-live", 339, add(7, "F", NAMES)[1:]
    yield "late-name-live", 340, [("NameInfo", dict(entity_id=7, name="F"))]
    yield "late-name-move", 341, [("PosInfo", dict(entity_id=107, pos_x=6.0, pos_y=0.0, radius=0.5))]
    yield "final-removal", 342, [remove()]


class Inspect:
    buckets = LinuxOracle.buckets
    nodes = Sprites.nodes
    children = Sprites.children

    def init_probe(self):
        self.record = []
        self.queued = set()
        self.free_sites = {}
        self.is_live = {}
        self.assigned = {}
        self.alpha = {}
        self.payload = {}
        self.added = set()
        self.tex_ids = {}
        for i, pair in enumerate(zip(NAMES, ALT)):
            Rows.texture_table(self, 0x150 + i * 0x30, pair)
        for i in range(4):
            at = self.scene + 0x48 + i * 0x30 + 24
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.change, i, begin=at, end=at)

    def change(self, u, access, addr, size, value, layer):
        check(size == 8, (size, layer))
        if value != self.rq(addr):
            self.record.append(("length", layer, value))

    def add_handle(self, handle):
        check(handle == self.handle and handle not in self.added, handle)
        self.added.add(handle)
        self.record.append(("add", handle))

    def texture_set(self, handle, texture):
        check(handle == self.handle and handle not in self.assigned, handle)
        self.assigned[handle] = self.tnames[texture]
        self.tex_ids[handle] = texture
        self.record.append(("texture", handle, self.assigned[handle]))

    def child_texture(self, u):
        handle = self.rq(u.reg_read(SI))
        self.wr(u.reg_read(DI), Q(1, self.tex_ids[handle], 2))

    def note_text(self, handle, text):
        self.payload[handle] = text
        self.record.append(("text", handle, text))

    def free(self, u):
        handle = self.rq(u.reg_read(DI))
        here = self.rq(u.reg_read(SP))
        check(handle not in self.queued, ("double queue_free", handle))
        self.queued.add(handle)
        found = {h: k for k, h in self.children().items()}.get(handle)
        check(found is not None, ("queue_free after eviction", handle))
        self.free_sites.setdefault(hex(here), set()).add(found)
        counts = tuple(self.rq(self.scene + 0x60 + 0x30 * i) for i in range(4))
        self.record.append(("queue_free", handle, found, counts))

    def event(self, u, label, *values):
        handle = self.rq(u.reg_read(DI))
        check(handle not in self.queued, ("reuse after queue_free", handle))
        if label == "visible":
            self.is_live[handle] = values[0]
        if label == "modulate":
            self.alpha[handle] = hex(values[-1])
        self.record.append((label, handle, *values))

    def is_visible(self, u):
        handle = self.rq(u.reg_read(DI))
        val = self.is_live.get(handle, 1)
        self.record.append(("is_visible", handle, val))
        return val

    def manager_state(self):
        def row(table):
            return next((p for p in self.buckets(table, 32) if self.u32(p) == 107), None)

        pos = row(self.rq(self.pos + 16) + 24)
        gfx = [row(self.gfx + 24 + 48 * i) for i in range(3)]
        return (
            unpack("<3d", self.rd(pos + 8, 24)) if pos else None,
            tuple(self.rd(self.rq(p + 16), self.rq(p + 24)).decode() if p else None for p in gfx),
        )

    def run(self, mode, case, tick, events):
        self.record.clear()
        self.pumps = []
        dirty = any(k in LIFETIME for k, _ in events)
        groups = [[event] for event in events] if mode == "per-event" else [events] if events else []
        self.frame(tick, dirty, groups)
        check(len(self.pumps) == 2 * len(groups), ("queue drain count", self.pumps))
        nodes = []
        handles = self.children()
        check(set(handles.values()) == self.added - self.queued, ("unaccounted handles", handles))
        for (eid, layer), handle in sorted(handles.items()):
            nodes.append(
                (
                    eid,
                    layer,
                    handle,
                    self.assigned.get(handle, self.payload.get(handle)),
                    self.is_live.get(handle, 1),
                    self.alpha.get(handle),
                )
            )
        return dict(
            mode=mode,
            case=case,
            tick=tick,
            dirty=dirty,
            inputs=events,
            pumps=self.pumps,
            managers=self.manager_state(),
            nodes=nodes,
            calls=list(self.record),
        )


class Original(Inspect, Sprites):
    entry = 0x4B4B60

    def __init__(self):
        super().__init__()
        self.pos, self.gfx = self.watched[0] + 24, self.watched[2] + 24
        self.trace(0x3D3630, lambda *_: self.pumps.append(self.manager_state()))
        self.hook(self.rq(0x9BC068), self.child_texture)
        for pc in (0x45B880, 0x45BAA0):
            self.hook(pc, self.child_arg)
        self.init_probe()

    def child_arg(self, u):
        handle = self.rq(u.reg_read(SI))
        check(handle == self.handle)
        self.wr(u.reg_read(DI), Q(0, handle, 123))
        return u.reg_read(DI)

    def set_texture(self, u):
        self.texture_set(self.rq(u.reg_read(DI)), self.rq(u.reg_read(SI)))
        super().set_texture(u)

    def append_text(self, u):
        super().append_text(u)
        self.note_text(self.rq(u.reg_read(DI)), self.calls[-1][1])

    def method(self, u, name):
        if name == "queue_free":
            self.free(u)
        if name == "add_child":
            self.add_handle(self.rq(u.reg_read(SI) + 8))
        super().method(u, name)

    def frame(self, tick, dirty, groups):
        self.wr(self.tick + 64, pack("<I", tick))
        for group in groups:
            self.feed(group)
            self.pumps.append(self.manager_state())
        self.step(tick, dirty, [])


class Player(Inspect, Mirror):
    def wr(self, addr, data):
        super().wr(addr, bytes(data))

    def watch(self):
        self.ops = []
        self.tnames = {}

    def invoke_sparse(self, addr, *args):
        check(addr == 0x47DAA0)
        return self.invoke(min(p for p, n in self.symbols if n.endswith("::hash_one::<&str>")), *args)

    def _hook(self, key, fn):
        if key == "::entity_drawer::EntityDrawer>::entity_sprite":
            return  # Keep the real getter for all three layers.
        super()._hook(key, fn)

    def install(self):
        super().install()
        check(self.pick("::entity_drawer::EntityDrawer>::entity_sprite") not in self.hooks)
        self.pos, self.gfx = self.managers[6], self.manager("graphics_manager")
        self.init_probe()
        self.classes[707] = "Texture2D"
        self._hook("::Texture2D as godot_core::obj::traits::GodotClass>::class_id", lambda _: 707)
        self._hook("::RefCounted>::init_ref", lambda u: self.ref_call(u, init=True))
        for pc in {
            p
            for p, n in self.symbols
            if n.endswith(("::Texture2D>>::check_rtti", "::Sprite2D>>::check_rtti"))
        }:
            self._hook(pc, lambda _: 0)
        self._hook("::Sprite2D>::__validated_obj", lambda u: self.rq(u.reg_read(DI)))
        self._hook("::Sprite2D>::get_texture", self.child_texture)
        self._hook("::Texture2D>::get_width", lambda _: 128)
        self._hook("::CanvasItem>::is_visible", self.is_visible)
        self._hook("::CanvasItem>::set_texture_filter", lambda u: check(u.reg_read(SI) & 255 == 4))
        self._hook("::Sprite2D>::set_flip_v", lambda u: check(u.reg_read(SI) & 1))
        self._hook("::Sprite2D>::set_flip_h", lambda u: self.event(u, "flip", u.reg_read(SI) & 1))
        self._hook("::Node2D>::set_scale", lambda u: self.coords(u, "scale"))
        self._hook("::Node2D>::set_position", lambda u: self.coords(u, "sprite"))
        self.hooks[self.pick("::CanvasItem>::set_visible")] = lambda u: self.event(
            u, "visible", u.reg_read(SI) & 1
        )
        self.hooks[self.pick("::Control>::set_position_full")] = lambda u: self.coords(u, "label")
        self.hooks[self.pick("::CanvasItem>::set_modulate")] = lambda u: self.event(
            u, "modulate", *unpack("<4I", self.rd(u.reg_read(SI), 16))
        )
        [ctor] = [
            p
            for p, n in self.symbols
            if "::construct_engine_object::<" in n and n.endswith("::Sprite2D>")
        ]
        self._hook(ctor, self.sprite)
        self.cache_hit = False
        scene = self.tables.table("scene")
        if self.tables.mode == "eager":
            table = self.alloc(0x4000)
            self.wr(scene, Q(0))
            self.wr(self.tables.eager_ptr_slot("scene"), Q(table))
            self.wr(table + 8 * 1558, Q(0x728))  # Sprite2D.set_texture
        else:
            check(self.tables.mode == "lazy")
            self.wr(scene, Q(1, 0))
            sites = {
                pc for pc, name in self.symbols
                if "::lazy_keys::ClassMethodKey," in name and name.endswith(">::rustc_entry")
            }
            check(sites, "missing lazy method table")
            for pc in sites:
                self._hook(pc, self.scene_hit)
        self._hook("::signature::dispatch_class_ptrcall", self.texture_dispatch)
        self.uc.ctl_flush_tb()

    def check_ref(self, obj, iid):
        if obj in self.tnames:
            check(iid == 2, ("unexpected Texture2D", obj, iid))
        else:
            super().check_ref(obj, iid)

    def scene_hit(self, u):
        check(u.reg_read(SI) == self.tables.table("scene") + 0x50, "wrong method cache")
        check(not self.cache_hit, "unconsumed texture lookup")
        p = u.reg_read(DX)
        check(self.rq(p + 8) == 8 and self.rd(self.rq(p), 8) == b"Sprite2D", "texture class")
        check(self.rq(p + 24) == 11 and self.rd(self.rq(p + 16), 11) == b"set_texture", "texture method")
        check(self.rq(p + 32) == 0xF17BB73A, "texture signature")
        self.cache_hit = True
        value = self.alloc(8)
        self.wr(value, Q(0x728))
        return self.out(u, 0, value + 8)

    def texture_dispatch(self, u):
        check(u.reg_read(DI) == 0x728, ("unexpected dispatch", hex(u.reg_read(DI))))
        check(self.cache_hit == (self.tables.mode == "lazy"), "unpaired texture dispatch")
        self.cache_hit = False
        self.texture_set(u.reg_read(SI), self.rq(self.rq(u.reg_read(DX))))

    def coords(self, u, label):
        self.event(u, label, *(u.reg_read(XMM0 + k) & 0xFFFFFFFF for k in range(2)))

    def sprite(self, u):
        self.handle += 1
        u.reg_write(DX, 123)
        return self.handle

    def is_class(self, u):
        if self.rq(u.reg_read(SI)) == 707:
            check(self.rq(u.reg_read(DI)) in self.tnames, "texture cast")
            return 1
        return super().is_class(u)

    def layout(self, u):
        check(self.rq(u.reg_read(DI)) in self.payload, "layout of unknown label")

    def append(self, u):
        super().append(u)
        self.note_text(self.rq(u.reg_read(DI)), self.text)

    def add_child(self, u):
        super().add_child(u)
        self.add_handle(self.rq(u.reg_read(SI) + 8))

    def frame(self, tick, dirty, groups):
        self.creation = []
        self.wr(self.tick + 64, pack("<I", tick))
        for group in groups:
            for name, data in group:
                raw = encode(name, **data)[2:]
                p, msg = self.alloc(len(raw)), self.alloc(72)
                self.wr(p, raw)
                self.invoke(self.decode, msg, p, len(raw))
                check(0 <= self.rq(msg) - HIGH < 74, name)
                self.invoke(self.remote, msg, self.client, self.modules)
            self.pumps.append(self.manager_state())
            self.invoke(self.pump, self.handler)
            self.pumps.append(self.manager_state())
            check(self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0, "undrained queue")
        self.wr(self.scene + 0x108, bytes([dirty]))
        self.uc.reg_write(XMM0, int.from_bytes(pack("<d", 1 / 60), "little"))
        try:
            self.process()
        except Exception:
            print(
                "IP",
                hex(self.uc.reg_read(IP)),
                "ret",
                hex(self.rq(self.uc.reg_read(SP))),
                "ops",
                self.record,
                "casts",
                self.creation,
            )
            raise
        check(self.alive_handle is None)
        check(not self.cache_hit, "unconsumed texture lookup")
        check(self.rd(self.scene + 0x108, 1) == b"\0")


def verify(mode, records):
    def nodes(case):
        return records[case]["nodes"]

    def handles(case):
        return [n[2] for n in nodes(case)]

    check([n[4] for n in nodes("death")] == [0, 0, 0, 1])
    check(nodes("last-fade")[-1][-1] == "0x3c888889")
    check([n[4] for n in nodes("hidden")] == [0, 0, 0, 0])
    check(handles("hidden") == handles("death") == handles("still-hidden"))
    check([n[4] for n in nodes("revive")] == [1] * 4)
    check(handles("revive")[:3] == handles("hidden")[:3])
    check(handles("revive")[3] != handles("hidden")[3])
    check(not nodes("remove-hidden") and not set(handles("death2")) & set(handles("readd")))
    check(
        [op[2][1] for op in records["remove-hidden"]["calls"] if op[0] == "queue_free"] == [0, 1, 2, 3]
    )
    same = "remove-readd-same-draw"
    row = records[same]
    before = ((4.5, 5.0, 0.5), ALT)
    expected = ((-4.75, 5.0, 0.5), NAMES)
    empty = (None, (None, None, None))
    if mode == "per-event":
        check(row["pumps"][:2] == [before, empty])
        check(row["managers"] == expected)
        check(handles(same)[:3] == handles("readd")[:3])
        check(tuple(n[3] for n in nodes(same)[:3]) == ALT)
        check(nodes(same)[3][3] == " C ")
    else:
        check(row["pumps"] == [expected, empty])
        check(row["managers"] == empty and not nodes(same))
    check(nodes("stable-after-reuse") == nodes(same))
    check(not nodes("remove-owner") and not nodes("remove-owner-again"))
    check(len(nodes("readd-unnamed-dead")) == 3 and nodes("late-name-dead")[-1][3] == " E ")
    check(len(nodes("late-name-live")) == 3 and nodes("late-name-move")[-1][3] == " F ")
    check(not nodes("final-removal"))


def compare(mode, player_path):
    ref, player = Original(), Player(player_path)
    print("Linux", SHA256, hex(ref.entry))
    print("Player", sha256(player_path.read_bytes()).hexdigest(), hex(player.entry))
    records = {}
    for case, tick, events in frames():
        left = ref.run(mode, case, tick, events)
        right = player.run(mode, case, tick, events)
        print(
            mode,
            case,
            tick,
            left["nodes"],
            "queued",
            [r[1] for r in left["calls"] if r[0] == "queue_free"],
        )
        check(left == right, (case, left, right))
        records[case] = left
    verify(mode, records)
    check(ref.added == ref.queued == player.added == player.queued)
    print(player.tables.mode, "outer RefCounted checks", player.outer_checks, player.ref_calls)
    print("queue_free refs", ref.free_sites, player.free_sites)
    print(
        "Dispatch",
        hex(player.decode),
        hex(player.remote),
        hex(player.pump),
        "sprite",
        hex(player.pick("::entity_drawer::EntityDrawer>::entity_sprite")),
    )
    print(
        mode,
        len(records),
        "process calls",
        sum(len(r["calls"]) for r in records.values()),
        "observations",
        len(ref.added),
        "added",
        len(ref.queued),
        "queued",
    )
    return records


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--player", type=Path, required=True)
    ap.add_argument("--check", action="store_true", required=True)
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    for mode in ("per-event", "per-batch"):
        compare(mode, args.player)


if __name__ == "__main__":
    main()
