#!/usr/bin/env python3
"""Compare cached EntityDrawer labels in Linux 2.0.60 and an unstripped release player.

Enter both process callbacks with synthetic server events. Run the real manager
lookups, label creation, hash table operations and retain passes. Use inert
Godot handles, stub the player's sprite getter and omit all graphics events.
Check queue_free, the append argument, and when the label text and PackedScene
are released. Engine-side destruction is out of scope.
The release player must have symbols and the 24-byte Base<Control> layout.
"""

import argparse
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_MEM_WRITE

from entity_sprite_oracle import LAYERS, Sprites, initial
from gdext_layout import player_layout
from input_signal_lifetime import Player, Q
from linux_oracle import LinuxOracle, _require as check
from plane_oracle import PlaneOracle, f32
from player_client_machine import PlayerRoom
from player_machine import CX, DI, DX, IP, R8, SI, SP, XMM0, rustc_196
from setup_pair import BASE, CONTROL, OBJ, TARGET, WRITER

APPEND = "::RichTextLabel>::append_text::<&"
RUST = APPEND + "alloc::string::String>"
GODOT = APPEND + "godot_core::builtin::strings::gstring::GString>"
NAMES = ("", "123456", "1234567", "雪☃☁", "a\0b", " n " * 12)


def frames():
    yield "start", 70, True, [*initial(), ("NameInfo", dict(entity_id=7, name="A"))]
    yield "life-false", 80, True, [("LifeInfo", dict(entity_id=107, alive=False))]
    yield "late-name-clean", 81, False, [("NameInfo", dict(entity_id=7, name="B"))]
    yield "moved-dead-dirty", 82, True, [
        ("PosInfo", dict(entity_id=107, pos_x=2.0, pos_y=3.0, radius=0.5))
    ]
    yield "backwards-repaint", 70, True, []
    yield "life-true", 90, True, [("LifeInfo", dict(entity_id=107, alive=True))]
    for tick, name in enumerate(NAMES, 91):
        yield f"name-{tick}", tick, True, [("NameInfo", dict(entity_id=7, name=name))]


class Watch:
    def watch(self):
        self.table = self.scene + 0xD8
        self.ops = []
        self.returns = set()
        length = self.table + 24
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=length, end=length)

    def labels(self):
        return {self.u32(p): self.rq(p + 8) for p in LinuxOracle.buckets(self, self.table, 24)}

    def write(self, u, access, addr, size, value, _):
        check(size == 8, ("length write", size))
        if value != self.rq(addr):
            self.ops.append(("length", value))

    def free(self, u):
        handle = self.rq(u.reg_read(DI))
        check(handle == self.old, ("unexpected queue_free", handle, self.old))
        self.returns.add(self.rq(u.reg_read(SP)))
        self.ops.append(("queue_free", self.rq(self.table + 24), self.labels().get(107) == handle))

    def layout(self, u):
        handle = self.rq(u.reg_read(DI))
        check(handle == self.labels().get(107) == self.handle, ("layout", handle))
        self.ops.append(("layout", "cached" if handle == self.old else "new"))

    def run(self, tick, dirty, events):
        self.ops.clear()
        self.old = self.labels().get(107)
        self.frame(tick, dirty, events)
        after = self.labels()
        check(after == {107: self.handle} and self.rq(self.table + 24) == 1, after)
        check((after[107] != self.old) == dirty, (self.old, after, dirty))
        return self.ops.copy()


class Original(Watch, Sprites):
    entry = 0x4B4B60

    def __init__(self):
        super().__init__()
        check(self.rq(0x9BAD70) == 0x8AEA80)
        self.watch()

    def method(self, u, name):
        if name == "queue_free":
            self.free(u)
        super().method(u, name)

    def frame(self, tick, dirty, events):
        self.step(tick, dirty, events)

    def size(self, u, i):
        if i == 2:
            self.layout(u)
        super().size(u, i)

    def append_text(self, u):
        super().append_text(u)
        self.ops.append(tuple(self.calls[-1]))


class Mirror(Watch, PlayerRoom):
    _hook = Player._hook
    remote_event = Player.remote_event

    def __init__(self, path):
        self.load_tag = 3 if rustc_196(path) else 2**32 - 1
        self.tables = player_layout(path, arch="x86_64")
        super().__init__(path, 77)
        check(self.rq(self.tables.got) == self.tables.binding)
        check(self.pick("::BindingStorage>::storage::BINDING") == self.tables.binding)
        self.entry = self.pick(
            "::entity_drawer::EntityDrawer as godot_core::gen::classes::control::re_export::IControl>::process"
        )
        self.decode = self.pick("::GraphwarEvent>::deserialize")
        self.scene = self.alloc(0x110)
        self.wr(self.scene, Q(0, *OBJ))
        self.cell = self.alloc(48)
        self.initial = Q(0, self.scene, 0, 1, 0, 0)
        self.wr(self.cell, self.initial)
        self.storage = self.alloc(8)
        self.wr(self.storage, Q(self.cell))
        empty = self.alloc(16)
        self.wr(empty, b"\xff" * 16)
        for offset in (0x18, 0x48, 0x78, 0xA8, 0xD8):
            self.wr(self.scene + offset, Q(empty, 0, 0, 0, 12345, 67890))
        # The video-codecs build stores the writer inline before all three Rc fields.
        bias = 0x1500 if any(name == WRITER for _, name in self.symbols) else 0
        self.root, self.guard = self.alloc(bias + 0x240), self.alloc(64)
        self.owner, self.loader, self.play = [self.alloc(0x300) for _ in range(3)]
        for offset, rc in ((0x168, self.owner), (0x1A0, self.loader), (0x1C8, self.play)):
            self.wr(self.root + bias + offset, Q(rc))
            self.wr(rc, Q(2, 1, 0))
        self.wr(self.play + 0xA1, b"\1")
        self.wr(self.owner + 0x1F8, self.rd(self.client, 72))
        self.client = self.owner + 0x1F8
        self.modules, self.handler = self.client + 64, self.client + 8
        self.handle = 1000
        self.watch()
        self.install()

    def out(self, u, *values):
        self.wr(u.reg_read(DI), Q(*values))
        return u.reg_read(DI)

    def drawer_rtti(self, u):
        if not self.binds:
            check(self.rd(u.reg_read(DI), 16) == Q(*OBJ), "drawer handle")
            self.path.append(self.rd(u.reg_read(SI), u.reg_read(DX)).decode())
        return 0

    def drawer_class(self, u):
        check(self.rd(u.reg_read(DI), 16) == Q(*OBJ))
        cls = u.reg_read(SI) & 0xFFFF
        check(cls in (706, 708), ("control cast", cls))
        if not self.binds:
            self.path.append("node" if cls == 706 else "entity")
        return 1

    def weak(self, u):
        if not self.binds:
            self.path.append("weak")
        check(u.reg_read(DI) == OBJ[0])
        u.reg_write(DX, OBJ[1])
        return OBJ[0]

    def instance(self, u):
        check((u.reg_read(DI), u.reg_read(SI)) == (OBJ[0], 0x713))
        check(self.rd(self.cell, 48) == self.initial)
        if not self.binds:
            self.path.append("storage")
        return self.storage

    def lookup(self, u):
        check((u.reg_read(SI), u.reg_read(DX)) == OBJ)
        check(self.rd(u.reg_read(CX), u.reg_read(R8)) == TARGET.encode())
        depth = int(not self.legacy)
        check(self.rd(self.cell, 48) == Q(depth, self.scene, 0, 1, depth, 0), "lookup guard")
        self.path.append("lookup")
        return self.out(u, 1, *BASE)

    def process(self):
        self.binds = 0
        self.path = []
        self.invoke(self.entry, self.scene)
        check(self.binds == 3, ("root binds", self.binds))
        check(self.rq(self.guard + 16) == 0)
        check(self.rd(self.cell, 48) == self.initial)
        expected = ["clone", "cast", "entity"]
        if not self.legacy:
            expected += ["storage", "weak", "clone"]
        expected += ["cast", "node", "lookup"]
        check(self.path == expected, ("lookup path", self.path, expected))
        for rc in (self.owner, self.loader, self.play):
            check(self.rd(rc, 24) == Q(2, 1, 0), ("root field", hex(rc)))

    def bind(self, u):
        check(self.rd(u.reg_read(DI), 24) == Q(*BASE))
        check(self.rd(self.cell, 48) == self.initial, "guard active at root bind")
        check(self.rq(self.guard + 16) == 0)
        check(self.rq(self.owner + 16) == int(self.binds != 0), "backend borrow")
        self.binds += 1
        self.wr(self.guard + 16, Q(1, 0, 0, 0))
        u.reg_write(DX, self.root)
        return self.guard

    def scene_path(self, u):
        check(self.rd(u.reg_read(SI), u.reg_read(DX)) == b"res://name_label.tscn")
        self.creation.append("path")
        return self.out(u, 0, 703)

    def instantiate_full(self, u):
        check(self.rd(u.reg_read(SI), 16) == Q(31, 32))
        check(u.reg_read(DX) & 0xFFFFFFFF == 0, "unexpected edit state")
        self.creation.append("instantiate")
        self.handle += 1
        return self.out(u, 1, self.handle, 123)  # Some(node)

    def is_class(self, u):
        check(self.rd(u.reg_read(DI), 16) == Q(self.handle, 123), "label cast")
        self.creation.append(self.classes[self.rq(u.reg_read(SI))])
        return 1

    def add_child(self, u):
        check(self.rd(u.reg_read(SI), 24) == Q(0, self.handle, 123), "label child")
        self.creation.append("add_child")

    def gstring(self, u):
        self.text = self.rd(u.reg_read(DI), u.reg_read(SI)).decode()
        return 704

    def append(self, u):
        check(self.rq(u.reg_read(DI)) == self.handle)
        if self.overloads[u.reg_read(IP)]:
            cap, p, n = unpack("<QQQ", self.rd(u.reg_read(SI), 24))
            check(cap >= n >= 2, "invalid label")
            self.text = self.rd(p, n).decode()
        else:
            check(self.rq(u.reg_read(SI)) == 704)
        self.ops.append(("append_text", self.text))

    def minimum_size(self, u):
        self.layout(u)
        u.reg_write(XMM0, f32(60.0))
        u.reg_write(XMM0 + 1, f32(18.0))

    def alive(self, u):
        # 477501f checks the RefCounted upcast before init_ref and unreference.
        # Keep the RTTI code, replacing only the final engine liveness check.
        iid, obj, ctx = (u.reg_read(reg) for reg in (DI, SI, DX))
        check(self.outer_checks and self.alive_handle is None, "unexpected liveness check")
        check(self.rq(ctx + 16) == 10 and self.rd(self.rq(ctx + 8), 10) == b"RefCounted", "class")
        check(self.rq(ctx + 32) == 10 and self.rd(self.rq(ctx + 24), 10) == b"upcast_ref", "operation")
        self.check_ref(obj, iid)
        self.alive_handle = (obj, iid)

    def check_ref(self, obj, iid):
        check((obj, iid) == (31, 32), ("unexpected PackedScene", obj, iid))

    def ref_call(self, u, *, init=False):
        p = u.reg_read(DI)
        handle = self.rq(p), self.rq(p + 8)
        self.check_ref(*handle)
        check(self.alive_handle == (handle if self.outer_checks else None), "unpaired liveness check")
        self.alive_handle = None
        self.ref_calls["init_ref" if init else "unreference"] += 1
        return int(init)

    def install(self):
        hook = self._hook
        # Run both the former scene_root helper and the direct lookup. Only
        # the latter holds a BaseMut while it looks up the root. Let the guest
        # perform both casts, fetch storage and acquire and drop its own guard.
        entity = "gw2_rebuild::entity_drawer::EntityDrawer"
        self.legacy = any(n.endswith(entity + ">::scene_root") for _, n in self.symbols)
        hook("::get_node_by_name::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>", self.lookup)
        hook("::RawGd<" + CONTROL + ">>::is_dynamic_class", self.drawer_class)
        if self.legacy:
            hook("::RawGd<" + entity + ">>::is_dynamic_class", self.drawer_class)
            hook("::RawGd<" + entity + ">>::check_rtti", self.drawer_rtti)
        cls = self.pick(entity + " as godot_core::obj::traits::GodotClass>::class_id::CLASS_ID")
        self.wr(cls, Q(708 << 32))
        slot = self.alloc(16)
        self.wr(self.tables.binding + 0x1260, Q(0x713))
        self.wr(self.tables.binding + 0x428, Q(slot))
        hook(slot, self.instance)
        hook("::BindingStorage>::ensure_main_thread", lambda _: 0)
        hook("::GraphwarRootNode>>::bind", self.bind)
        prefix = "::entity_drawer::EntityDrawer>::"
        merged = prefix + "entity_sprite"
        layers = tuple(prefix + f"get_entity_{k.lower()}_sprite" for k in LAYERS)
        if any(n.endswith(merged) for _, n in self.symbols):
            check(not any(n.endswith(layers) for _, n in self.symbols))
            self.sprite_getters = (merged,)
        else:
            self.sprite_getters = layers
        for key in self.sprite_getters:
            hook(key, lambda u: self.out(u, 0, 0, 0))
        hook("::Node>::queue_free", self.free)
        self.outer_checks = any(name.endswith("::RefCounted>>::check_rtti") for _, name in self.symbols)
        self.alive_handle = None
        self.ref_calls = {"init_ref": 0, "unreference": 0}
        hook("::class_runtime::ensure_object_alive", self.alive)
        hook("::RefCounted>::unreference", self.ref_call)
        hook(
            "<&str as godot_core::meta::args::as_arg::AsArg<godot_core::builtin::strings::gstring::GString>>::into_arg",
            self.scene_path,
        )
        hook(
            "::save_load::load_impl::<godot_core::gen::classes::packed_scene::re_export::PackedScene>",
            lambda u: self.out(u, self.load_tag, 31, 32),
        )
        # Run instantiate_as itself, whether outlined or inlined into process.
        hook("::PackedScene>::instantiate_full", self.instantiate_full)
        hook("::GString as core::convert::From<&str>>::from", self.gstring)
        self.overloads = {
            pc: name.endswith(RUST) for pc, name in self.symbols if name.endswith((RUST, GODOT))
        }
        check(self.overloads, "missing append_text")
        for pc in self.overloads:
            hook(pc, self.append)
        hook("::Control>>::from_obj_sys_weak", self.weak)
        hook("::Control>::get_size", lambda u: PlaneOracle.get_size(self, u))
        hook("::Control>::get_minimum_size", self.minimum_size)
        # Keep both real casts, including into_arg inlined into ExAddChild::new.
        # Use the same token for each synthetic class ID and its GString.
        self.classes = {705: "RichTextLabel", 706: "Node"}
        for token, cls in self.classes.items():
            hook(f"::{cls} as godot_core::obj::traits::GodotClass>::class_id", lambda u, t=token: t)
        hook("::ClassId>::to_gstring", lambda u: int.from_bytes(self.rd(u.reg_read(DI), 2), "little"))
        for pc in self.sites(
            "<godot_core::gen::classes::object::re_export::Object>"
            "::is_class::<&godot_core::builtin::strings::gstring::GString>"
        ):
            hook(pc, self.is_class)
        hook("::Node>::add_child_full", self.add_child)
        for pc in {p for p, n in self.symbols if n.endswith("::RawGd<" + CONTROL + ">>::check_rtti")}:
            hook(pc, self.drawer_rtti)
        rtti = tuple(f"::{cls}>>::check_rtti" for cls in ("RichTextLabel", "PackedScene", "Node"))
        for pc in {pc for pc, name in self.symbols if name.endswith(rtti)}:
            hook(pc, lambda u: 0)
        for name in (
            "::InitTracker>::assert_constructed",
            "::CanvasItem>::set_modulate", "::Control>::set_position_full",
            "::CanvasItem>::set_visible", "::CanvasItem>::queue_redraw",
            "::RichTextLabel>::push_color",
            "::RichTextLabel>::push_font_size", "::RichTextLabel>::push_outline_size",
            "::RichTextLabel>::push_outline_color", "::RichTextLabel>::pop",
        ):
            hook(name, lambda u: 0)
        binding = self.tables.binding
        destructor = self.alloc(16)
        self.wr(binding + self.tables.live, b"\1")
        self.wr(binding + 0x11E0, Q(destructor))
        hook(destructor, lambda u: 0)
        self.uc.ctl_flush_tb()

    def frame(self, tick, dirty, events):
        self.creation = []
        self.wr(self.tick + 64, pack("<I", tick))
        for name, data in events:
            self.remote_event(name, **data)
        self.wr(self.scene + 0x108, bytes([dirty]))
        try:
            self.uc.reg_write(XMM0, int.from_bytes(pack("<d", 1 / 60), "little"))
            self.process()
        except Exception:
            print("IP", hex(self.uc.reg_read(IP)), "return", hex(self.rq(self.uc.reg_read(SP))))
            raise
        check(self.alive_handle is None)
        check(self.rd(self.scene + 0x108, 1) == b"\0")
        expected = ["path", "instantiate", "RichTextLabel", "Node", "add_child"] if dirty else []
        check(self.creation == expected, ("label creation", tick, self.creation, expected))


class TextLife:
    """Trace the argument at the append boundary and both owning drops."""

    def __init__(self, vm):
        self.vm = vm
        self.addr = self.cap = None
        self.steps = []
        if isinstance(vm, Mirror):

            def wrap(pc, event):
                before = vm.hooks[pc]

                def call(u):
                    self.observe(u, event)
                    return before(u)

                vm.hooks[pc] = call

            for pc, rust in vm.overloads.items():
                wrap(pc, "&String" if rust else "&GString")
            wrap(vm.pick("::GString as core::convert::From<&str>>::from"), "convert")
            wrap(vm.one("__rustc::__rust_dealloc"), "drop text")
            wrap(vm.pick("::RichTextLabel>::pop"), "pop")
            wrap(vm.pick("::Node>::add_child_full"), "add")
            wrap(vm.pick("::RefCounted>::unreference"), "drop scene")
        else:
            for pc, event in (
                (0x3EB2F0, "&String"),
                (vm.rq(0x9BA5A0), "drop text"),
                (vm.rq(0x9BB020), "pop"),
                (vm.rq(0x9BB260), "add"),
                (vm.rq(0x9BA8B8), "drop scene"),
            ):
                vm.trace(pc, lambda u, _, evt=event: self.observe(u, evt))

    def observe(self, u, event):
        m = self.vm
        p, n = u.reg_read(DI), u.reg_read(SI)
        if event == "convert":
            self.addr = p
            self.payload = m.rd(p, n)
        elif event == "&String":
            self.cap, self.addr, length = unpack("<QQQ", m.rd(n, 24))
            check(self.cap >= length >= 2 and self.addr, "label allocation")
            self.payload = m.rd(self.addr, length)
        elif event == "drop text":
            if self.addr != p:
                return
            if self.cap is not None:
                check((n, u.reg_read(DX)) == (self.cap, 1), "text deallocation layout")
            check(m.rd(p, len(self.payload)) == self.payload, "text at drop")
            self.addr = None
        self.steps.append((event, m.rq(m.table + 24)))

    def verify(self, legacy, dirty, capacity):
        if not dirty:
            check(not self.steps, ("clean label touched", self.steps))
            return
        before = ["pop"] * 3 + ["add"]
        after = ["drop text", "drop scene"]
        if legacy:
            before = ["drop scene", "convert", "&GString", "drop text", *before]
            after = []
        else:
            before = ["&String", *before]
        expected = [(event, 0) for event in before] + [(event, 1) for event in after]
        check(
            self.steps == expected, ("name label text lifetime", self.steps, expected)
        )
        check(self.addr is None, "text not dropped")
        if not legacy:
            check(self.cap == capacity, ("label capacity", self.cap, capacity))


def collect(machine, role):
    text = TextLife(machine)
    print(role, "process", hex(machine.entry))
    result = {}
    capacities = iter([8] * 5 + [8, 8, 16, 20, 8, 74])
    for case, tick, dirty, events in frames():
        text.steps.clear()
        text.cap = None
        result[case] = machine.run(tick, dirty, events)
        text.verify(role in ("previous", "gstring"), dirty, next(capacities) if dirty else None)
        print(case, tick, result[case])
    check(next(capacities, None) is None)
    print("queue_free returned to", sorted(map(hex, machine.returns)))
    if isinstance(machine, Mirror):
        print(machine.tables.mode, "outer RefCounted checks", machine.outer_checks, machine.ref_calls)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, help="unstripped candidate release player")
    parser.add_argument("--previous", type=Path, help="negative control that removed the label first")
    parser.add_argument("--previous-gstring", type=Path, help="require early scene and text release")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    observed = collect(Original(), "original")
    names = {f"name-{i}": value for i, value in enumerate(NAMES, 91)}
    old = {}
    for case, ops in observed.items():
        if case == "late-name-clean":
            check(ops == [("layout", "cached")], (case, ops))
            old[case] = ops
            continue
        text = " A " if case in ("start", "life-false") else " B "
        if case.startswith("name-"):
            text = " " + names[case] + " "
        add = [("append_text", text), ("length", 1), ("layout", "new")]
        hit = case != "start"
        eviction = [("queue_free", 1, True), ("length", 0)] if hit else []
        check(ops == eviction + add, (case, ops))
        old[case] = ([("length", 0), ("queue_free", 0, False)] if hit else []) + add

    for path, role, expected in (
        (args.previous, "previous", old),
        (args.previous_gstring, "gstring", observed),
        (args.player, "player", observed),
    ):
        if path:
            actual = collect(Mirror(path), role)
            for case, ops in expected.items():
                check(actual[case] == ops, (role, case, "expected", ops, "got", actual[case]))
    print("entity label lifetime checks passed")


if __name__ == "__main__":
    main()
