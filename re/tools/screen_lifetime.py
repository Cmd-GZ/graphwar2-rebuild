#!/usr/bin/env python3
"""Compare the Linux screen table population and switches in the original game and optimized player.

Run only ready's direct-child loop, after a successful ScreensControl lookup.
The synthetic Godot ABI supplies the array, names and a minimal type hierarchy.
Keep the guest cast, class registration, String conversion call site, map insertion,
iteration, visibility conditions and Variant release path. Names can collide and
a second call can see a pre-existing map, both synthetic stress inputs.
"""

import argparse
import re
import struct
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from gdext_layout import player_layout
from linux_oracle import LinuxOracle, emu
from linux_oracle import _require as check
from player_machine import CX, DI, DX, IP, SI, SP, Machine
from screen_map_oracle import Screens
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_R12 as R12,
)
from unicorn.x86_const import (
    UC_X86_REG_R13 as R13,
)
from unicorn.x86_const import (
    UC_X86_REG_R14 as R14,
)
from unicorn.x86_const import (
    UC_X86_REG_R15 as R15,
)
from unicorn.x86_const import (
    UC_X86_REG_RBP as BP,
)
from unicorn.x86_const import (
    UC_X86_REG_RBX as BX,
)


def q(*words):
    return struct.pack(f"<{len(words)}Q", *words)


def eq(a, b):
    check(a == b, (a, b))


def ignore(_):
    return None


class Population:
    """Share the synthetic Godot array and RTTI endpoints across both Linux builds."""

    def setup(self, table, version, insert):
        self.root = self.alloc(0x2000)
        self.classes = {}
        self.wr(table + version, b"\1")
        for offset, hook in [(0x3D8, self.element), (0x1228, self.drop_name), (0xC10, self.drop_array)]:
            stub = self.alloc(16)
            self.wq(table + offset, stub)
            self.hook(stub, hook)
        self.watch(insert, self.inserting)

    def children(self, u):
        eq((self.rq(u.reg_read(SI)), u.reg_read(DX)), (9876, 0))
        self.wq(u.reg_read(DI) + 16, 9876)
        self.log.append(("children",))

    def count(self, u):
        eq(self.rq(u.reg_read(DI) + 16), 9876)
        return len(self.current)

    def element(self, u):
        eq(self.rq(u.reg_read(DI)), 9876)
        obj = self.current[u.reg_read(SI)][0]
        self.log.append(("child", obj))
        return obj

    def to_node(self, u):
        obj = u.reg_read(DI)
        u.reg_write(DX, obj + 1000)
        return obj

    def display(self, u):
        obj = self.rq(u.reg_read(DI))
        text = self.names[obj].encode()
        p = self.new(len(text), 1) if isinstance(self, Machine) else self.alloc(len(text))
        self.wr(p, text)
        self.wr(self.rq(u.reg_read(SI)), q(len(text), p, len(text)))
        self.log.append(("name", obj))
        return 0

    def drop_name(self, u):
        self.log.append(("unref", self.rq(u.reg_read(DI))))

    def drop_array(self, u):
        eq(self.rq(u.reg_read(DI)), 9876)
        self.log.append(("array",))

    def inserting(self, u, *_):
        # Observe real HashMap insertion, preserving the hasher and overwrite branch.
        loc, val = u.reg_read(SI), u.reg_read(DX)
        eq(loc, self.root + self.map_offset)
        name = self.rd(self.rq(val + 8), self.rq(val + 16)).decode()
        self.log.append(("insert", name))

    def register(self, u):
        # Capture the class name chosen by the guest before supplying membership.
        name = self.rd(u.reg_read(DI), u.reg_read(SI)).decode()
        check(name not in self.classes, self.classes)
        self.classes[name] = 1 + len(self.classes)
        return self.classes[name]

    def cast(self, u):
        obj = self.rq(u.reg_read(DI))
        (ty,) = [n for n, i in self.classes.items() if u.reg_read(SI) == i]
        self.log.append(("cast", obj, ty))
        return int(self.kinds[obj] == "Control" or (ty == "CanvasItem" and self.kinds[obj] == "Node2D"))

    def rtti(self, ty):
        def fn(u):
            obj = self.rq(u.reg_read(DI))
            name = self.rd(u.reg_read(SI), u.reg_read(DX)).decode()
            self.log.append(("rtti", obj, ty, name))

        return fn

    def visit(self, items):
        self.current = items
        self.names = {obj: name for obj, ty, name in items}
        self.kinds = {obj: ty for obj, ty, name in items}
        self.log = []
        self.enter()
        return self.log


class Original(Population, LinuxOracle):
    map_offset = 0x1638
    holder_off = 0x58

    def watch(self, pc, fn):
        self.trace(pc, fn)

    def __init__(self):
        super().__init__()
        for pc, fn in [
            (0x4068F0, self.rtti("Node")),
            (0x4066C0, self.rtti("Control")),
            (self.rq(0x9BA808), self.children),
            (self.rq(0x9BA810), self.count),
            (self.rq(0x9BA818), lambda u: u.reg_read(DI)),
            (self.rq(0x9BA6A8), ignore),
            (0x44CCC0, self.to_node),
            (self.rq(0x9BA820), lambda u: self.rq(u.reg_read(DI))),
            (self.rq(0x9BA828), self.display),
            (self.rq(0x9BC380), self.register),
            (0x409070, self.cast),
            (0x3A3D87, ignore),
        ]:
            self.hook(pc, fn)
        self.setup(self.rq(0x9BA6B0), 0x14F0, 0x441670)

    def enter(self):
        sp = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
        self.wr(sp + 0x100, q(1, 9876, 10876))
        self.wq(sp + 0x58, self.root)
        self.uc.reg_write(R12, self.root)
        self.invoke(0x3A3B2F)


class PlayerNodes(Population, Machine):
    """Engine hooks shared by screen population and replay row lookups."""

    def hook(self, pc, fn):
        if isinstance(pc, str):
            pc = self.pick(pc)
        if pc not in self.hooks:
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)
        self.hooks[pc] = fn

    def watch(self, pc, fn):
        self.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)

    def wq(self, loc, val):
        self.wr(loc, q(val))

    def raw_node(self, u):
        # ArrayIter::next can inline Gd<Node>::from_variant. Return the same
        # synthetic node through the successful RawGd result in that case.
        dest, obj = u.reg_read(DI), u.reg_read(SI)
        self.wr(dest, q(2, obj, obj + 1000))
        return dest

    def __init__(self, path):
        super().__init__(path)
        convert = "::Node> as godot_core::meta::godot_convert::FromGodot>::from_variant"
        if any(name.endswith(convert) for _, name in self.symbols):
            self.hook(convert, self.to_node)
        else:
            self.hook(
                "::Node> as godot_core::meta::traits::GodotFfiVariant>::ffi_from_variant",
                self.raw_node,
            )
        for name, fn in [
            ("::Node>::get_children_full", self.children),
            ("::AnyArray>::len", self.count),
            ("godot_core::builtin::to_i64", lambda u: u.reg_read(DI)),
            ("::BindingStorage>::ensure_main_thread", ignore),
            ("::Node>::get_name", lambda u: self.rq(u.reg_read(DI))),
            ("::StringName as core::fmt::Display>::fmt", self.display),
            ("::ClassId>::__alloc_next_unicode", self.register),
            ("::Node>>::is_dynamic_class", self.cast),
        ]:
            self.hook(name, fn)


class Player(PlayerNodes):
    def __init__(self, path):
        layout = player_layout(path, arch="x86_64")
        super().__init__(path)
        eq(self.rq(layout.got), layout.binding)
        eq(self.pick("::BindingStorage>::storage::BINDING"), layout.binding)
        for pc, n in self.symbols:
            for ty in ["Node", "Control", "CanvasItem"]:
                if n.endswith("::" + ty + ">>::check_rtti"):
                    self.hook(pc, self.rtti(ty))
        self.locate()
        self.setup(layout.binding, layout.live, self.insert_pc)

    def locate(self):
        """Locate the inlined child loop via its preceding lookup and array destructor."""
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        (ready,) = {
            pc
            for pc, n in self.symbols
            if "::GraphwarRootNode as " in n and n.endswith("::INode>::ready")
        }
        end = min(pc for pc, n in self.symbols if pc > ready)
        ops = list(cs.disasm_lite(self.rd(ready, end - ready), ready))
        get = self.pick(
            "::GraphwarNodes>::get_node_by_name_rec::<godot_core::gen::classes::control::re_export::Control>"
        )

        def match(op, args, start=0):
            return next(
                i
                for i, (_, _, code, arg) in enumerate(ops)
                if i >= start and code == op and re.fullmatch(args, arg)
            )

        i = match("call", hex(get))
        window = ops[i - 6 : i]
        check(any(op == "mov" and arg == "r8d, 0xe" for _, _, op, arg in window), window)
        addr, size, _, val = next(
            o for o in reversed(window) if o[2] == "lea" and o[3].startswith("rcx, [rip")
        )
        disp = int(val.split(" - ")[1][:-1], 16)
        eq(self.rd(addr + size - disp, 14), b"ScreensControl")
        self.start = ops[i + 1][0]
        out = next(o[3] for o in reversed(window) if o[2] == "lea" and o[3].startswith("rdi, [rsp"))
        self.out_off = int(re.search(r"\[rsp \+ (0x\w+)\]", out)[1], 16)
        self.end = ops[match("call", r"qword ptr \[\w+ \+ 0xc10\]", i) + 1][0]
        insert = self.insert_pc = next(
            pc
            for pc, n in self.symbols
            if n.startswith("<hashbrown::map::HashMap<alloc::string::String, godot_core::obj::gd::Gd<")
            and n.endswith(">>::insert")
            and any(o[2:] == ("call", hex(pc)) for o in ops if self.start <= o[0] < self.end)
        )
        # Resolve the Option field from ready's Ad_holder lookup. switch_to
        # may keep the clone on the stack and read it before the table length.
        ad = next(
            j for j, (_, _, op, arg) in enumerate(ops)
            if op == "call" and arg == hex(get)
            and any(ins[2:] == ("mov", "r8d, 9") for ins in ops[j - 8 : j])
        )
        addr, size, _, val = next(
            o for o in reversed(ops[ad - 8 : ad]) if o[2] == "lea" and o[3].startswith("rcx, [rip")
        )
        eq(self.rd(addr + size - int(val.split(" - ")[1][:-1], 16), 9), b"Ad_holder")
        store = ops[match("movups", r"xmmword ptr \[r(?!sp)\w+ \+ 0x\w+\], xmm\d+", ad)]
        self.holder_off = int(re.search(r"\+ (0x\w+)\]", store[3])[1], 16)
        self.switch = self.pick("::GraphwarRootNode>::switch_to")
        self.popup = self.pick("::CommandBusHost>::on_show_pop_up")
        # Popup lookup starts by checking table.len() at offset 24.
        ops = list(cs.disasm_lite(self.rd(self.popup, 96), self.popup))
        length = ops[match("cmp", r"qword ptr \[rdi \+ 0x\w+\], 0")]
        self.map_offset = int(re.search(r"\+ (0x\w+)\]", length[3])[1], 16) - 24
        print(
            "ready",
            hex(self.start),
            hex(self.end),
            "insert",
            hex(insert),
            "map",
            hex(self.map_offset),
            "holder",
            hex(self.holder_off),
        )
        print("switch", hex(self.switch), "popup", hex(self.popup))

    def enter(self):
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
        # Seed stack spills and preserved registers for an inlined block.
        # The live map address, holder and result handles are checked independently.
        self.wr(sp, q(*([self.root] * 256)))
        for reg in [BX, BP, R12, R13, R14, R15]:
            self.uc.reg_write(reg, self.root)
        self.uc.reg_write(SP, sp)
        self.wr(sp + self.out_off, q(1, 9876, 10876))
        self.uc.emu_start(self.start, self.end, timeout=10000000)
        eq(self.uc.reg_read(IP), self.end)


class Registration(Screens):
    def __init__(self, vm, old=False):
        super().__init__(vm)
        self.table_ptr = vm.root + vm.map_offset
        self.holder = vm.root + vm.holder_off
        self.old = old

    def before_show(self, u, *_):
        # Keep the command tail's real Option clone and replace only the query.
        eq(u.reg_read(DI), self.table_ptr)
        eq(self.e.rd(u.reg_read(SI), u.reg_read(DX)), b"MainMenu")
        copy = u.reg_read(CX)
        eq(copy, u.reg_read(SP) + 0xF0)
        size = 24 if self.e.rq(self.holder) else 8
        eq(self.e.rd(copy, size), self.e.rd(self.holder, size))
        u.reg_write(SI, self.query[0])
        u.reg_write(DX, self.query[1])

    def install(self, vm):
        if isinstance(vm, Original):
            vm.hook(0x406250, vm.rtti("CanvasItem"))
            vm.watch(0x3B4257, self.before_show)
            vm.hook(0x3B425C, ignore)
            for pc, h in [
                (0x8AB200, self.write),
                (0x8AAC90, self.read),
                (0x39FE10, self.defer),
                (0x8AA2C0, self.drop),
            ]:
                vm.hook(pc, lambda _, h=h: h())
        else:
            self.popup = vm.popup
            self.screen = vm.switch
            for pc, symbol in vm.symbols:
                if symbol.endswith("::Object>::has_method::<&str>"):
                    vm.hook(pc, lambda _: self.has())
            for sym, h in [
                ("::CanvasItem>::set_visible", self.write),
                ("::CanvasItem>::is_visible", self.read),
                ("::Object>::call_deferred::<&str>", self.defer),
                ("::Variant as core::ops::drop::Drop>::drop", self.drop),
            ]:
                vm.hook(sym, lambda _, h=h: h())

    def read(self):
        name = self.slots[self.arg(0)]
        self.e.log.append(("get", name))
        if self.replace_holder:
            self.e.wr(self.holder, q(1, 9998, 10998))
        return self.play_visible

    def write(self):
        visible = self.arg(1) & 255
        check(visible in (0, 1), visible)
        self.e.log.append(("set", self.slots[self.arg(0)], visible))

    def has(self):
        eq(self.arg(0), self.holder + 8)
        self.e.log.append(("has", self.e.rd(self.arg(1), self.arg(2)).decode()))
        return self.has_method

    def capture(self, holder, p, size, empty, count):
        eq((empty, count), (8, 0))
        eq(holder == self.holder + 8, self.old)
        eq(self.e.rd(holder, 16), q(9997, 10997))
        self.variant = self.out()
        self.e.log.append(("defer", self.e.rd(p, size).decode()))

    def drop(self):
        eq(self.variant, self.arg(0))
        self.variant = None
        self.e.log.append(("drop",))

    def switch_to(self, popup, target, visible=0, ads=0, has=1, *, replace_holder=False):
        vm = self.e
        vm.log = []
        self.variant = None
        self.play_visible = visible
        self.has_method = has
        self.replace_holder = replace_holder
        vm.wr(self.holder, q(ads, 9997, 10997))
        if isinstance(vm, Original) and not popup:
            self.query = self.string(target)
            vm.uc.reg_write(BX, vm.root)
            vm.invoke(0x3B2E2B)
        elif isinstance(vm, Original):
            vm.invoke(self.popup, self.table_ptr, *self.string(target))
        elif popup:
            vm.invoke(self.popup, vm.root, SCREENS.index(target))
        else:
            vm.invoke(self.screen, vm.root, *self.string(target))
        if replace_holder:
            eq(vm.rd(self.holder, 24), q(1, 9998, 10998))
        eq(self.variant, None)
        return vm.log

    def zero_capacity(self, seed):
        # The seed is external. Keep guest allocation, resize and slot order.
        sentinel = self.e.alloc(32)
        eq(sentinel & 15, 0)
        self.e.wr(sentinel, b"\xff" * 32)
        self.e.wr(self.table_ptr, q(sentinel, 0, 0, 0, seed, 123))

    def collect(self, items, trace=False):
        vm = self.e
        log = vm.visit(items)
        self.slots = {}
        base = vm.rq(self.table_ptr)
        for j, control in enumerate(vm.rd(base, vm.rq(self.table_ptr + 8) + 1)):
            if control >= 128:
                continue
            key = base - 40 * (1 + j)
            name = vm.rd(vm.rq(key + 8), vm.rq(key + 16)).decode()
            self.slots[key + 24] = name
        eq(len(self.slots), vm.rq(self.table_ptr + 24))
        result = [(name, vm.rq(p)) for p, name in self.slots.items()]
        if trace:
            print(log, result)
        return log, result


SCREENS = (
    "MainMenu",
    "Campaign",
    "LanLobby",
    "GameSetup",
    "PlayScreen",
    "ReplayLobby",
    "PlayerScreen",
    "ChatPopUp",
    "JoinIpPopUp",
    "AddBotPopUp",
    "ConfirmPlayExitPopUp",
    "JoinLevelPopUp",
    "ConnectingPopUp",
    "EndGamePopUp",
    "DisconnectedPopUp",
)


def scene_children():
    from linux_oracle import ROOT

    base = ROOT / "recovered-src"
    root = (base / "main.tscn").read_text()
    resources = {
        id_: path
        for path, id_ in re.findall(
            r'^\[ext_resource type="PackedScene" path="res://([\w_]+\.tscn)" id="(\w+)"\]', root, re.M
        )
    }
    refs = re.findall(
        r'^\[node name="(\w+)" parent="VBoxContainer/ScreensControl" instance=ExtResource\("(\w+)"\)\]',
        root,
        re.M,
    )
    eq(sorted(name for name, _ in refs), sorted(SCREENS))
    for _, key in refs:
        script = (base / resources[key]).read_text()
        eq(re.search(r'^\[node name="\w+" type="(\w+)"', script, re.M)[1], "Control")
    return [(i + 1, "Control", name) for i, (name, _) in enumerate(refs)]


def registration_plan(items, keys, old):
    target = "Control" if old else "CanvasItem"
    if old:
        keys.clear()
    events = [("rtti", 9876, "Control", "upcast_ref"), ("children",)]
    for i, kind, name in items:
        events.append(("child", i))
        if not old:
            events.append(("rtti", i, "Node", "clone"))
        events.extend([("rtti", i, "Node", "cast"), ("cast", i, target)])
        if kind == "Control" or kind == "Node2D" and not old:
            keys[name] = i
            events.extend([("rtti", i, "Control" if old else "Node", "upcast_ref"), ("name", i)])
            tail = [("insert", name), ("unref", i)]
            events.extend(reversed(tail) if old else tail)
    events.append(("array",))
    return events


def screen_plan(order, old, popup, target, visible=0, ads=0, has=1):
    events = []
    if not old and not popup and ads:
        events.append(("rtti", 9997, "Control", "clone"))
    for name, i in order:
        hit = int(name == target)
        if not hit and (popup or name == "background"):
            continue
        rtti = ("rtti", i, "Control" if old else "CanvasItem", "upcast_ref")
        if name == "PlayScreen" and not popup:
            events.extend([rtti, ("get", name)])
            if ads and hit != visible:
                key = "destroy_ad_view" if hit else "create_ad_view"
                holder = ("rtti", 9997, "Control", "upcast_ref")
                if old:
                    events.extend([holder, ("has", key)])
                if not old or has:
                    events.extend([holder, ("defer", key), ("drop",)])
        events.extend([rtti, ("set", name, hit)])
    return events


def variants():
    yield "scene", [scene_children()]
    yield (
        "mixed",
        [
            [
                (20, "Node2D", "Extra"),
                (21, "Node", "MainMenu"),
                (22, "Control", "PlayScreen"),
                (23, "Control", "background"),
                (24, "Node", "ChatPopUp"),
                (25, "Control", "DisconnectedPopUp"),
                (26, "Control", "MainMenu"),
                (27, "Node2D", "MainMenu"),
                (28, "Control", "DisconnectedPopUp"),
                (29, "Control", "playScreen"),
                (30, "Node", "DisconnectedPopUp"),
            ],
            [(31, "Node2D", "PlayScreen"), (32, "Control", "GameSetup")],
            [],
        ],
    )
    yield "empty", [[]]


def signatures(events):
    return tuple(e for e in events if e[0] not in ("has", "rtti"))


def verify(vm, old=False, trace=False):
    table = Registration(vm, old)
    replacements = 0
    samples = {}
    calls = [(True, t) for t in SCREENS] + [
        (False, t, v, ad, has)
        for t in (
            "MainMenu",
            "PlayScreen",
            "background",
            "missing",
            "DisconnectedPopUp",
            "playScreen",
            "Extra",
        )
        for v in (0, 1)
        for ad, has in ((0, 1), (1, 1), (1, 0))
    ]
    for seed in (3, 23):
        for case, sets in variants():
            table.zero_capacity(seed)
            keys = {}
            for step, items in enumerate(sets):
                id_ = (seed, case, step)
                log, order = table.collect(items, trace)
                eq(log, registration_plan(items, keys, old))
                eq(dict(order), keys)
                eq(len(order), len(keys))
                snapshots = {}
                for args in calls:
                    log = table.switch_to(*args)
                    eq(log, screen_plan(order, old, *args))
                    snapshots[args] = log
                if case == "scene" and not old:
                    # Change only the root slot during is_visible. Both create and
                    # destroy must use the snapshot, including an initial None.
                    for target, visible in (("MainMenu", 1), ("PlayScreen", 0)):
                        for ad in (0, 1):
                            args = (False, target, visible, ad, 1)
                            eq(table.switch_to(*args, replace_holder=True), snapshots[args])
                            replacements += 1
                samples[id_] = order, snapshots
                if trace:
                    print(id_, "play missing method", snapshots[(False, "PlayScreen", 0, 1, 0)])
    count = len(samples) * len(calls)
    distinct = len({tuple(k for k, i in v[0]) for key, v in samples.items() if key[1] == "scene"})
    eq(distinct, 2)
    print(
        "registration",
        len(samples),
        "popup",
        len(SCREENS) * len(samples),
        "switch",
        count - len(SCREENS) * len(samples),
        "extra holder replacements",
        replacements,
    )
    return samples


def previous_deltas(oracle, old):
    changes = plain = unavailable = 0
    for key, (order, actions) in old.items():
        new_order, new_actions = oracle[key]
        if key[1] == "mixed":
            check(order != new_order, key)
            changes += 1
            continue
        eq(new_order, order)
        for args, events in actions.items():
            modern = signatures(new_actions[args])
            if signatures(events) == modern:
                plain += 1
            else:
                eq(args[-2:], (1, 0))
                eq(
                    [e for e in events if e[0] == "has"],
                    [("has", e[1]) for e in modern if e[0] == "defer"],
                )
                eq(signatures(events), tuple(e for e in modern if e[0] not in ("defer", "drop")))
                unavailable += 1
    eq((changes, plain, unavailable), (6, 214, 14))
    print(
        "previous vs reference: changed mixed populations",
        changes,
        "common tables (visibility/deferred/drop) equal",
        plain,
        "missing-method differences",
        unavailable,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--trace", action="store_true")
    p.add_argument("--previous", type=Path)
    p.add_argument("--player", type=Path)
    a = p.parse_args()
    oracle = verify(Original(), trace=a.trace)
    if a.previous:
        previous_deltas(oracle, verify(Player(a.previous), old=True, trace=a.trace))
    if a.player:
        current = verify(Player(a.player), trace=a.trace)
        eq(current.keys(), oracle.keys())
        for key, val in oracle.items():
            eq(current[key][0], val[0])
            for call, events in val[1].items():
                eq(current[key][1][call], events)
        print("player matches original")


if __name__ == "__main__":
    main()
