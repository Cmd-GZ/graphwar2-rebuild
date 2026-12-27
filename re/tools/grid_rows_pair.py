#!/usr/bin/env python3
"""Check Linux grid iteration and add_child ownership in the original or optimized player.

The first icon case ends at the successful button's upcast_ref, before the
setter. The other cases run to return. Godot and recursive lookup endpoints
are synthetic. The current insertion helper takes a VBox and a Control by
value. The old host wrapper takes a reference to the VBox instead.
No Godot process or resources are needed.
"""

import argparse
from pathlib import Path

from player_grid_oracle import INSERT, PAINT
from linux_oracle import REF_DIR
from player_machine import DI, SI, DX, CX, IP, R8, Machine
from replay_owner import words, eq
from screen_lifetime import PlayerNodes, ignore

BOX = 21
ITEM = 55
NEW = 40
ICON = 205
MASK = (1 << 64) - 1
BACKGROUND = 371


class BeforeSetter(Exception):
    pass


class Rows(PlayerNodes):
    def __init__(self, player=None):
        self.original = player is None
        self.historical = False
        self.classes = {}
        if self.original:
            Machine.__init__(self, REF_DIR / "game/libgraphwarrust.so", reference=True)
            table = self.rq(0x9BA6B0)
            self.wr(table + 0x14F0, b"\1")
            self.insert, self.paint = INSERT, PAINT
            for pc in (0x405C70, 0x4066C0, 0x4068F0, 0x406B00):
                self.hook(pc, self.check_rtti)
            for pc in (0x447E20, 0x4477F0):
                self.hook(pc, self.cast_node)
            for pc, handler in [
                (0x44CCC0, self.to_node),
                (0x420A40, self.make_row),
                (0x3AD570, self.search),
                (0x405D20, ignore),
                (self.rq(0x9BA8B8), lambda _: 0),
                (self.rq(0x9BA808), self.children),
                (self.rq(0x9BA810), self.count),
                (self.rq(0x9BA818), lambda u: u.reg_read(DI)),
                (self.rq(0x9BA6A8), ignore),
                (self.rq(0x9BB260), self.add),
                (self.rq(0x9BA688), lambda _: 1),
                (self.rq(0x9BB310), self.class_name),
                (self.rq(0x9BB318), self.alive),
            ]:
                self.hook(pc, handler)
        else:
            super().__init__(player)
            table = self.pick("::BindingStorage>::storage::BINDING")
            self.wr(table + 0x12E8, b"\1")
            entries = {
                pc for pc, name in self.symbols
                if "::GraphwarPlayerScreenControl>::insert_button_in_vbox::<" in name
            }
            if entries:
                (self.insert,) = entries
            else:
                self.insert = self.pick("::PlayerScreenHost>::insert")
            (self.paint,) = {
                pc
                for pc, n in self.symbols
                if "::GraphwarPlayerScreenControl>::update_buttons_background_in_vbox::<" in n
            }
            self.historical = not entries
            for pc, name in self.symbols:
                if name.endswith(">>::check_rtti") and any(
                    t + ">>::" in name
                    for t in ("Container", "::Node", "::Control", "::Texture2D", "::GraphwarButton")
                ):
                    self.hook(pc, self.check_rtti)
                if name.endswith("::Node>") and any(
                    t + ">>::owned_cast::<" in name for t in ("HBoxContainer", "::Control")
                ):
                    self.hook(pc, self.cast_node)
                if "::construct_engine_object::<" in name and name.endswith("::HBoxContainer>"):
                    self.hook(pc, self.make_row)
                if "::GraphwarNodes>::get_node_by_name_rec::<" in name and name.endswith("::GraphwarButton>"):
                    self.hook(pc, self.search)
                if name.endswith("::Node> as godot_core::meta::traits::GodotFfiVariant>::ffi_from_variant"):
                    self.hook(pc, self.raw_node)
                if name.endswith("::Node as godot_core::obj::traits::GodotClass>::class_id"):
                    self.hook(pc, lambda _: 1)
                if name.endswith("::Button as godot_core::obj::traits::GodotClass>::class_id"):
                    self.hook(pc, lambda _: 2)
                if name.endswith("::GraphwarButton>>::is_dynamic_class"):
                    self.hook(pc, self.check_class)
            self.hook("::Node>::add_child_full", self.add)
            self.hook("::ClassId>::to_cow_str", self.class_name)
            self.hook("::class_runtime::ensure_object_alive", self.alive)
            self.hook("::RefCounted>::unreference", lambda _: 0)
        for off, fn in [(0x3D8, self.element), (0xC10, self.drop_array)]:
            stub = self.alloc(16)
            self.wq(table + off, stub)
            self.hook(stub, fn)
        self.view, self.box = self.alloc(64), self.alloc(16)
        self.wr(self.box, words(BOX, BOX + 1000))

    def raw_node(self, u):
        node = u.reg_read(SI)
        eq(self.events[-1], ("get", node))
        self.wr(u.reg_read(DI), words(2, node, node + 1000))

    def check_class(self, u):
        eq((self.rq(u.reg_read(DI)), u.reg_read(SI)), (BACKGROUND, 2))
        self.events.append(("button?", BACKGROUND))
        return 1

    def note(self, op, obj):
        if op == b"clone" or obj == BACKGROUND:
            self.events.append((op.decode(), obj))
        if obj == BACKGROUND and op == b"upcast_ref":
            raise BeforeSetter

    def check_rtti(self, u):
        op = self.rd(u.reg_read(SI), u.reg_read(DX))
        self.note(op, self.rq(u.reg_read(DI)))

    def cast_node(self, u):
        handle, instance = u.reg_read(SI), u.reg_read(DX)
        eq(instance, handle + 1000)
        self.events.append(("to_node", handle))
        self.wr(u.reg_read(DI), words(0, handle, instance))

    def add(self, u):
        arg = u.reg_read(SI)
        eq((u.reg_read(DX), u.reg_read(CX)), (0, 0))
        tag = self.rq(arg)
        assert tag in (0, 1)
        node = self.rq(arg + 8) if not tag else self.rq(self.rq(arg + 8))
        self.events.append(("add_owned" if not tag else "add_borrowed", self.rq(u.reg_read(DI)), node))

    def make_row(self, u):
        self.events.append(("make", NEW))
        u.reg_write(DX, NEW + 1000)
        return NEW

    def children(self, u):
        obj = self.rq(u.reg_read(SI))
        self.events.append(("children", obj))
        self.wq(u.reg_read(DI) + 16, obj)
        eq(u.reg_read(DX), 0)

    def count(self, u):
        return len(self.tree[self.rq(u.reg_read(DI) + 16)])

    def element(self, u):
        obj, index = self.rq(u.reg_read(DI)), u.reg_read(SI)
        if index == len(self.tree[obj]):
            self.events.append(("end_get", obj))
            return 0
        obj = self.tree[obj][index]
        self.events.append(("get", obj))
        return obj

    def drop_array(self, u):
        self.events.append(("drop", self.rq(u.reg_read(DI))))

    def class_name(self, u):
        self.wq(u.reg_read(DI), 1 << 63 if self.original else MASK)

    def alive(self, u):
        ctx = u.reg_read(DX)
        op = self.rd(self.rq(ctx + 24), self.rq(ctx + 32))
        eq(u.reg_read(DI), u.reg_read(SI) + 1000)
        self.note(op, u.reg_read(SI))

    def search(self, u):
        eq(self.rd(u.reg_read(CX), u.reg_read(R8)), b"SkinBackgroundButton")
        eq(u.reg_read(SI) + 1000, u.reg_read(DX))
        self.events.append(("search", u.reg_read(SI)))
        self.wr(
            u.reg_read(DI),
            words(1, BACKGROUND, BACKGROUND + 1000, 0) if self.has_button else words(0, 0, 0, 0),
        )

    def run(self, paint, rows):
        self.has_button = paint == "button"
        self.tree = {BOX: tuple(rows), **rows}
        self.events = []
        owner = (self.view,) if not self.original and (paint or self.historical) else ()
        parent = (BOX, BOX + 1000) if paint or not self.historical else (self.box,)
        entry = ICON if paint else ITEM
        try:
            self.invoke(self.paint if paint else self.insert, *owner, *parent, entry, entry + 1000)
        except BeforeSetter:
            assert self.has_button
            return self.events
        except Exception:
            print("pc", hex(self.uc.reg_read(IP)), self.events)
            raise
        assert not self.has_button
        eq(self.blocks, {})
        return self.events


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--previous", type=Path, action="append", default=[])
    p.add_argument("--player", type=Path, action="append", default=[])
    args = p.parse_args()
    ref = Rows()
    cases = [
        ("use-row", False, {2: (11, 12, 13), 3: (14,), 4: ()}),
        ("full", False, {2: (11, 12, 13)}),
        ("empty", False, {}),
        ("refresh", True, {2: (11, 12), 3: (13, 14), 4: ()}),
        ("first icon", "button", {2: (11,)}),
    ]
    expected = {}
    for label, paint, rows in cases:
        expected[label] = ref.run(paint, rows)
        print("reference", label, expected[label])
    eq(expected["first icon"][-2:], [("search", 11), ("upcast_ref", BACKGROUND)])
    eq(expected["use-row"].count(("get", 3)), 1)
    for previous, files in [(True, args.previous), (False, args.player)]:
        for path in files:
            image = Rows(path)
            for label, paint, rows in cases:
                actual = image.run(paint, rows)
                if previous:
                    assert actual != expected[label]
                    if label == "use-row":
                        eq(actual.count(("get", 3)), 2)
                    if not paint:
                        assert any(op[0] == "add_borrowed" for op in actual)
                    if paint == "button":
                        eq(
                            actual[-3:],
                            [("cast", BACKGROUND), ("button?", BACKGROUND), ("upcast_ref", BACKGROUND)],
                        )
                    if paint:
                        assert actual.index(("drop", 2)) < actual.index(("search", 11))
                else:
                    eq(actual, expected[label])
                print("previous" if previous else "player", label, actual)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("run without -O")
    main()
