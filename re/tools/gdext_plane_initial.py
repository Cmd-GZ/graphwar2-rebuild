#!/usr/bin/env python3
"""Emulate registered Linux Plane and Showcase constructors offline.

Run --check with optional --previous (old order) and --player (reference order)
on unstripped Linux player-build images. Stub Godot, child construction, RTTI
and the TLS provider. Execute argument conversion and seed consumption.
"""
import argparse
import hashlib
import struct
from pathlib import Path
from unittest.mock import patch

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI
from unicorn.x86_const import UC_X86_REG_RDX as DX, UC_X86_REG_RCX as CX
from unicorn.x86_const import UC_X86_REG_R8 as R8, UC_X86_REG_RSP as SP

from gdext_layout import player_layout
from gdext_registration import initialize, player, targets
from linux_oracle import REF_DIR, emu, _require as check

CHILD = ("AxisDrawer", "EntityDrawer", "EffectDrawer")
OBJECT, IID = 0x55555000, 0x66666000
SEEDS = (0x332211, 0x445566)
LEVELS = ((0,)*4, (-7,)*4, (3, -7, 9, 14))


def q(*words):
    return struct.pack("<" + "Q"*len(words), *words)


def expected(z, previous):
    clones = [("clone", name) for name in CHILD]
    seeds = [("keys",), ("advance",)]
    events = [("init",), *(("new", name) for name in CHILD), ("clone", "parent")]
    if not previous:
        events += [("clone", "parent"), *seeds]
    for name in CHILD:
        events += [("clone", name), ("add", name)]
    events += [("clip", "parent", 1), ("get", z[0]), ("set", CHILD[0], z[0]-1),
               ("get", z[1]), ("get", z[2]), ("set", CHILD[1], z[2]+2),
               ("get", z[3]), ("set", CHILD[2], z[3]+3)]
    events += seeds if previous else clones
    return events + [("pixels",), ("image", 1000, 600, 0, 1)]


def run(t, previous=False):
    v, linux = t.vm, t.system == "linux"
    rows, _ = initialize(t, t.initializers())
    print("previous" if previous else t.system, hashlib.sha256(v.data).hexdigest(), flush=True)

    def addresses(suffix, part=""):
        pcs = {pc for name, values in t.symbols.items()
               if name.endswith(suffix) and part in name for pc in values}
        check(pcs, (suffix, part))
        return pcs

    def one(suffix, part=""):
        pcs = addresses(suffix, part)
        check(len(pcs) == 1, (suffix, part, pcs))
        return pcs.pop()

    def slot(original, *symbol):
        return v.rq(original) if linux else one(*symbol)

    def class_name(index):
        entry = v.rq(t.names) + 40*index
        return v.rd(v.rq(entry+8), v.rq(entry+16)).decode()

    def bind(u):
        check(u.reg_read(DI) == OBJECT and class_name(u.reg_read(SI)) == cls)
        links.append(("bind", u.reg_read(DX)))

    def attach(u):
        check(u.reg_read(DI) == OBJECT)
        links.append(("attach", u.reg_read(DX)))

    def weak(u):
        check(u.reg_read(DI) == OBJECT)
        u.reg_write(DX, IID)
        return OBJECT

    api = slot(0x9ba6b0, "::BindingStorage>::storage::BINDING")
    live = 0x14f0
    if not linux:
        layout = player_layout(v.data, arch="x86_64")
        check(api == layout.binding == v.rq(layout.got))
        live = layout.live
    v.wr(api + live, b"\1")

    # Let both the standalone and the inlined default_instance obtain the
    # instance ID. Only the child create callback and Godot are stubbed.
    ids = {0x1110+i: 0x2220+i for i in range(len(CHILD))}
    handles = {n: q(obj, ids[obj], 0) for n, obj in zip(CHILD, ids)}

    def object_id(u):
        obj = u.reg_read(DI)
        if obj == OBJECT:
            return IID
        check(len(read_ids) + 1 == len(created))
        check(created[-1] == obj)
        read_ids.append(obj)
        return ids[obj]

    for off, fn in ((0x460, object_id), (0x440, bind), (0x430, attach)):
        pc = v.alloc(8)
        v.wq(api+off, pc)
        v.hook(pc, fn)
    for addr, name, value in ((0x9bb1b8, "Control", 42), (0x9ba688, "Node", 43)):
        v.hook(slot(addr, f"::{name} as godot_core::obj::traits::GodotClass>::class_id"),
               lambda u, value=value: value)
    v.hook(slot(0x9bb698, "::ClassId>::string_sys"),
           lambda u: int.from_bytes(v.rd(u.reg_read(DI), 2), "little"))
    v.hook(slot(0x9bb6a0, "godot_ffi::classdb_construct_object"), lambda u: OBJECT)
    v.hook(slot(0x9ba6a8, "::BindingStorage>::ensure_main_thread"), lambda u: 0)
    v.hook(slot(0x9bad68, "::InstanceId>::lookup_validity"), lambda u: int(u.reg_read(DI) == IID))
    v.hook(0x44ac60 if linux else one("::Control>>::from_obj_sys_weak"), weak)

    if linux:
        # Decode the reference class-cache loads independently of call order.
        factories = {}
        for pc in (0x449fa0, 0x44a2d0, 0x44a930):
            check(v.rd(pc+18, 2) == b"\x8b\x05")
            cache = pc + 24 + struct.unpack("<i", v.rd(pc+20, 4))[0]
            factories[class_name(v.rq(cache) >> 32)] = pc
        casts = {0x408fc0, 0x409280, 0x4091d0}
        checks = {0x4066c0, 0x406d20, 0x407030, 0x406520}
        keys_offset = 0x1e0
    else:
        factories = {n: one(f"::{n}>>::default_instance") for n in CHILD
                     if any(name.endswith(f"::{n}>>::default_instance") for name in t.symbols)}
        casts = {one(f"::{n}>>::is_dynamic_class") for n in CHILD}
        checks = set().union(*(addresses(f"::{n}>>::check_rtti") for n in (*CHILD, "Control")))
        keys_offset = one("::__RUST_STD_INTERNAL_VAL", "RandomState>::new::KEYS::")
    if factories:
        check(set(factories) == set(CHILD) and len(set(factories.values())) == 3)
    creators = {n: rows[n]["create"] for n in CHILD}
    check(len(set(creators.values())) == len(casts) == 3)
    identities = {data[:16]: n for n, data in handles.items()}
    identities[q(OBJECT, IID)] = "parent"

    def identify(p):
        return identities[v.rd(p, 16)]

    def instance(u, name):
        check(u.reg_read(DI) == 0 and u.reg_read(SI) & 0xff == 1)
        check(len(created) == len(read_ids))
        if factories:
            check(entered == [*CHILD[:len(created)], name])
        events.append(("new", name))
        created.append(0x1110 + CHILD.index(name))
        return created[-1]

    def rtti(u):
        if v.rd(u.reg_read(SI), u.reg_read(DX)) == b"clone":
            events.append(("clone", identify(u.reg_read(DI))))

    def add(u):
        check(identify(u.reg_read(DI)) == "parent" and u.reg_read(DX) == u.reg_read(CX) == 0)
        events.append(("add", identify(u.reg_read(SI)+8)))

    def get_z(u):
        check(identify(u.reg_read(DI)) == "parent")
        level = next(levels)
        events.append(("get", level))
        return level & 0xffffffff

    def set_z(u):
        value = struct.unpack("<i", q(u.reg_read(SI))[:4])[0]
        events.append(("set", identify(u.reg_read(DI)), value))

    def pixels(u):
        events.append(("pixels",))
        v.wr(u.reg_read(DI), q(0x4567, 0x89ab))

    def image(u):
        events.append(("image", *(u.reg_read(r) for r in (SI, DX, CX, R8))))
        v.wr(u.reg_read(DI), q(1, 0x1020, 0x3040))
        return u.reg_read(DI)

    # A build may inline the RandomState closure but still access its TLS
    # descriptor. Follow the address actually passed to __tls_get_addr.
    (tls,) = [address for address, info, addend in struct.iter_unpack("<QQq", v.sec_data(".rela.dyn"))
              if (info, addend) == (16, 0) and v.rq(address + 8) == keys_offset]
    if linux:
        check(tls == 0x9ba778)
    seeds = emu.TLS + 0x4000 * v.rq(tls) + keys_offset

    def on_tls(u, pc):
        if u.reg_read(DI) == tls:
            check(v.rd(seeds, 17) == q(*SEEDS) + b"\1")
            events.append(("keys",))

    (get_tls,) = [pc for pc, name in v.imports.items() if name.split("@")[0] == "__tls_get_addr"]
    v.trace(get_tls, on_tls)

    def advance(u, access, addr, size, value, data):
        check((addr, size, value) == (seeds, 8, SEEDS[0]+1))
        events.append(("advance",))

    v.uc.hook_add(UC_HOOK_MEM_WRITE, advance, begin=seeds, end=seeds+15)
    v.hook(slot(0x9bbc10, "godot_ffi::is_editor_or_unknown"), lambda _: 0)
    for name, pc in factories.items():
        v.trace(pc, lambda u, pc, name=name: entered.append(name))
    for name, pc in creators.items():
        v.hook(pc, lambda u, name=name: instance(u, name))
    for pc in casts:
        v.hook(pc, lambda u: 1)
    for pc in checks:
        v.hook(pc, rtti)
    v.hook(slot(0x9bb260, "::Node>::add_child_full"), add)
    v.hook(slot(0x9bc030, "::Control>::set_clip_contents"),
           lambda u: events.append(("clip", identify(u.reg_read(DI)), u.reg_read(SI))))
    v.hook(slot(0x9bc038, "::CanvasItem>::get_z_index"), get_z)
    v.hook(slot(0x9bb028, "::CanvasItem>::set_z_index"), set_z)
    v.hook(slot(0x9bb220, "::PackedElement>::ffi_default", "<u8 as "), pixels)
    v.hook(slot(0x9bb228, "::Image>::create"), image)
    init = slot(0x9bb730, "::IControl>::init", "::GraphwarPlane as ")
    v.trace(init, lambda u, pc: events.append(("init",)))
    if linux:
        check(init == 0x4b7380)
        for pc in (0x4b746c, 0x4b7601):
            v.trace(pc, lambda u, pc: check(v.rd(u.reg_read(SP)+0xc0, 4) ==
                                            struct.pack("<i", 1 if pc == 0x4b746c else z[1]+1)))

    results = {}
    for cls in ("PlayerShowcase", "GraphwarPlane"):
        plane = cls == "GraphwarPlane"
        for role in ("create", "recreate"):
            for z in LEVELS if plane else ((),):
                events, links, levels = [], [], iter(z)
                entered, created, read_ids = [], [], []
                v.wr(seeds, q(*SEEDS) + b"\1")
                v.wr(emu.STACK+emu.STACK_SZ-0x4000, b"\xa5"*0x3000)
                ret = v.invoke(rows[cls][role], 0, 0 if role == "create" else OBJECT)
                check(created == read_ids == (list(ids) if plane else []))
                check(entered == (list(CHILD) if plane and factories else []))
                box = links[0][1]
                check(links == [("bind", box), ("attach", box)])
                check(ret == (OBJECT if role == "create" else box))
                check(v.sizes[box] == 40 and v.rd(box+32, 1) == b"\0")
                cell, tracker = v.rq(box), v.rq(box+8)
                check(v.sizes[cell] == (320 if plane else 80))
                check(v.rd(box+8, 24) == q(tracker, OBJECT, IID) == v.rd(cell+(152 if plane else 0), 24))
                check(v.rd(tracker, 17) == q(2, 1)+b"\1")
                if plane:
                    obj = cell+48
                    check(v.rd(obj+0xb0, 16) == q(OBJECT, IID))
                    check(v.rd(obj+0xc8, 72) == b"".join(handles[n] for n in CHILD))
                    check(v.rq(obj) == v.rq(obj+24) == 0)
                    check(v.rd(obj+48, 32) == q(0x4567, 0x89ab, 0x1020, 0x3040))
                    check((v.rq(obj+0x50), v.rq(obj+0x60)) == (4, 1))
                    check(v.rd(v.rq(obj+0x58), 16) == struct.pack("<4i", 0, 0, 1000, 600))
                    check(v.rd(v.rq(obj+0x80), 16) == b"\xff"*16)
                    check(v.rd(obj+0x88, 24) == bytes(24))
                    check(v.rd(obj+0xa0, 16) == q(*SEEDS))
                    check(v.rd(seeds, 16) == q(SEEDS[0]+1, SEEDS[1]))
                    check(v.rd(obj+0xc0, 4) == struct.pack("<i", z[1]+1))
                else:
                    check(v.rd(cell+24, 4) == bytes(4))
                want = expected(z, previous) if plane else []
                check(events == want, f"{cls} {role} z={z} order mismatch\nexpected {want}\nobserved {events}")
                results[cls, role, z] = events
            print(cls, role, hex(rows[cls][role]), "OK")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--player", type=Path)
    args = parser.parse_args()
    with patch.object(emu, "SO", str(REF_DIR / "game/libgraphwarrust.so")):
        reference = run(next(targets(None, [])))
    if args.previous:
        run(player(args.previous), previous=True)
    if args.player:
        check(run(player(args.player)) == reference)
    print("OK", len(reference), "constructor cases per image")
