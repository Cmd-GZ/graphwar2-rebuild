#!/usr/bin/env python3
"""Observe a continuous Linux 2.0.60 obstacle queue from manager events to texture calls.

Reuse an initialized drawer with controlled PackedByteArray and Sprite2D boundaries.
The original dispatches obstacle events and owns the pending vector, the manager
mask, the update loop and all locking. The optional rebuilt player consumes the
resulting vector and mask with supplied backend and manager lookups. Neither run
checks the actual engine or GPU.
"""

import argparse
import struct
import subprocess
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP as IP, UC_X86_REG_RAX as AX, UC_X86_REG_XMM2 as X2

from gdext_layout import player_layout
from linux_oracle import _require as check
from obstacle_lifetime_oracle import Lifetime
from plane_oracle import PlaneOracle, DI, SI, DX, CX, R8, R9, SP, X0, X1, f32
from refcounted_checks import cow_tag
from v2_task_d12_calls import MiniEmu

EDITS = (
    (40, -25.0, -15.0, 0.25),
    (41, 25.0, 15.0, 0.25),
    (40, -16.35, 0.0, 0.25),
    (41, -16.35, 0.0, 0.25),
    (40, -1.55, 1.1, 0.25),
    (41, 30.0, 18.0, 0.125),
    (40, 0.0, 0.0, 0.0),
)
# Linux observations. Replacing *1000/50 with *20 moves the third center to 173.
RECTS = [
    (-20, -20, 20, 20),
    (980, 580, 1020, 620),
    (152, 280, 192, 320),
    (152, 280, 192, 320),
    (449, 302, 489, 342),
    (1080, 640, 1120, 680),
    (500, 300, 500, 300),
]
DIMS = [(712.25, 427.75), (333.5, 999.0)]
UPDATE = 0x3EE190
PROCESS = 0x4B83F0
BLOCK = (
    "update size size position scale lookup borrow=1 arc=2 lock=1 image upload lock=0 arc=1 borrow=0"
).split()
OLD = ("update size position size scale lookup borrow=1 lock=1 image upload lock=0 borrow=0").split()
OFFSETS = list(range(0, 16 * len(EDITS), 16))
FULL = (0, 0, 1000, 600)
SENTINEL = b"\xa5\x5a" * 600_000


def order(rect):
    """Expected alpha indices for an inclusive rectangle, clipped to the 1000x600 canvas."""
    left, top, right, bottom = rect
    return [
        2 * (1000 * y + x) + 1
        for y in range(max(0, top), min(600, bottom + 1))
        for x in range(max(0, left), min(1000, right + 1))
    ]


def edit(m, data):
    m.events.clear()
    xy = m.alloc(16)
    for tag, x, y, r in data:
        if tag == 39:
            m.invoke(0x3F19A0, m.obstacles)
        else:
            m.wr(xy, struct.pack("<2d", x, y))
            m.invoke({40: 0x3F17A0, 41: 0x3F1B30}[tag], m.obstacles, xy, xmm=[r])
    check(m.events == [], "unexpected synchronous callback")
    m.invoke(0x3D3630, m.handler)
    check(m.events == [row[0] for row in data], m.events)


def start(flip):
    m = PlaneOracle()
    m.rectangles = RECTS
    m.setup(m.owner + 0x1F8, [11 if flip else 7], [(7, 0), (11, 1)], [], [7], 0)
    m.manager = m.invoke(0x3F2360, m.handler, m.queue, m.container)
    m.obstacles = m.manager + 24
    m.arc = m.rq(m.manager + 48)
    m.cells = m.rq(m.arc + 32)
    m.add_module(m.container, 0x46A3F0, m.manager)
    m.invoke(0x3D3630, m.handler)
    m.invoke(0x4B7A70, m.scene)
    check(m.rects() == [FULL])
    # Drain the initial frame to the existing plane probe's mock drawer.
    m.invoke(PROCESS, m.scene)
    check(m.draws == [["0x4b8649", FULL, int(flip)]] and not m.rects(), m.draws)
    del m.hook_funcs[UPDATE]
    m.wr(m.scene, struct.pack("<6Q", 1, 101, 102, 1, 201, 202))
    m.pixels = m.alloc(1_200_000)
    m.wr(m.pixels, SENTINEL)
    return m


def instrument(m):
    m.bind = m.alloc(16)
    m.wq(m.bind, 500)
    m.hook(0x43DA20, lambda u: Lifetime.method(m, u))
    for site in (0x405BC0, 0x405B10, 0x45CCD0, 0x405D20, m.rq(0x9BA8B8)):
        m.hook(site, lambda u: 0)
    m.hook(m.rq(0x9BB250), lambda u: m.rq(u.reg_read(DI)))
    m.hook(m.rq(0x9BA818), lambda u: u.reg_read(DI))
    m.hook(m.rq(0x9BB000), lambda u: size(m, u))
    m.hook(m.rq(0x9BB230), lambda u: transform(m, u, "position"))
    m.hook(m.rq(0x9BB238), lambda u: transform(m, u, "scale"))
    m.hook(m.rq(0x9BB268), lambda u: index(m, u))
    m.hook(m.rq(0x9BB240), lambda u: image(m, u))
    m.hook(0x40B540, lambda u: upload(m, u))
    m.trace(UPDATE, lambda u, _: enter(m, u))
    m.trace(0x46BD00, lambda *_: m.ops.append("lookup"))


class ImageDrops:
    """Let the outer RefCounted RTTI run, stopping at synthetic engine state."""

    def __init__(self, m, sites):
        self.m = m
        self.checked = sites is not None
        self.events = []
        if self.checked:
            class_id, name, alive = sites
            p = m.alloc(10)
            m.wr(p, b"RefCounted")
            self.borrowed = struct.pack("<3Q", cow_tag(m, name), p, 10)
            hooks = m.hooks if isinstance(m, MiniEmu) else m.hook_funcs
            hooks[class_id] = lambda _: 0x215
            hooks[name] = self.name
            hooks[alive] = self.alive

    def name(self, u):
        check(self.m.rd(u.reg_read(SI), 2) == struct.pack("<H", 0x215), "RefCounted id")
        self.m.wr(u.reg_read(DI), self.borrowed)

    def alive(self, u):
        ctx = u.reg_read(DX)
        check(self.m.rd(ctx, 24) == self.borrowed, "borrowed RefCounted name")
        check(self.m.rq(ctx + 32) == 10 and self.m.rd(self.m.rq(ctx + 24), 10) == b"upcast_ref")
        self.events.append(("upcast_ref", u.reg_read(SI), u.reg_read(DI)))

    def release(self, u, *_):
        obj = u.reg_read(DI)
        self.events.append(("unreference", self.m.rq(obj), self.m.rq(obj + 8)))

    def finish(self, objs):
        ops = ["upcast_ref", "unreference"] if self.checked else ["unreference"]
        expected = [(op, obj, obj + 1) for obj in objs for op in ops]
        check(self.events == expected, ("Image drops", self.events, expected))
        self.events.clear()


def original_drops(m):
    check(m.rq(0x9BA8B8) == 0x88D750 and m.rq(0x9BB318) == 0x8A3BF0)
    m.hook_funcs.pop(0x405D20, None)
    m.drops = ImageDrops(m, (m.rq(0x9BB340), m.rq(0x9BB310), m.rq(0x9BB318)))
    # A synthetic deallocator would otherwise hide a wrong Cow tag.
    m.trace(0x405D96, lambda *_: check(False, "attempted to free the borrowed RefCounted name"))
    m.trace(m.rq(0x9BA8B8), m.drops.release)


def observe(m):
    if not isinstance(m, MiniEmu):
        original_drops(m)
    m.ops, m.seen, m.images = [], [], []

    def write(u, access, ptr, width, value, label):
        m.ops.append(f"{label}={value}")
        check(width == (4 if label == "lock" else 8), (label, width))

    slots = [(m.manager + 16, "borrow"), (m.arc, "arc"), (m.arc + 16, "lock")]
    if not isinstance(m, Lifetime):
        slots.extend([(m.scene + 96, "len"), (m.owner + 16, "backend")])

        def changed(u, access, ptr, width, value, _):
            check(width == 1 and m.rq(m.manager + 16) == 1)
            m.writes.append(ptr - m.pixels)

        m.uc.hook_add(UC_HOOK_MEM_WRITE, changed, begin=m.pixels, end=m.pixels + 1199999)
    for ptr, name in slots:
        m.uc.hook_add(UC_HOOK_MEM_WRITE, write, user_data=name, begin=ptr, end=ptr)


def enter(m, u):
    ptr = u.reg_read(R8)
    check(bool(u.reg_read(SI)) == bool(u.reg_read(DX)) == m.bound)
    check(u.reg_read(DI) == m.scene and u.reg_read(CX) == m.client)
    check(m.rq(u.reg_read(SP)) - 5 == (0x4B8649 if m.bound else 0x4B867F))
    check(u.reg_read(R9) == int(m.flip))
    check(m.rq(m.scene + 0x60) == len(m.rectangles))
    check(m.rq(m.owner + 16) == 1 and m.rq(m.manager + 16) == 0)
    m.seen.append(ptr - m.rq(m.scene + 88))
    m.ops.append("update")
    m.size_reads, m.indices, m.writes = [], [], []


def size(m, u):
    dims = DIMS[len(m.size_reads)]
    m.size_reads.append(dims)
    m.ops.append("size")
    for reg, v in zip((X0, X1), dims):
        u.reg_write(reg, f32(v))


def transform(m, u, which):
    m.ops.append(which)
    dims = DIMS[0]
    k = DIMS[1][0] / 1000
    expect = (dims[0] / 2, dims[1] / 2) if which == "position" else (-k if m.flip else k, -k)
    check([u.reg_read(r) & 0xFFFFFFFF for r in (X0, X1)] == [f32(x) for x in expect], (which, expect))


def index(m, u):
    check(u.reg_read(DI) == m.scene + 48)
    i = u.reg_read(SI)
    check(i < 1_200_000 and m.rd(m.arc + 16, 4) == struct.pack("<I", 1))
    m.indices.append(i)
    return m.pixels + i


def image(m, u):
    check([u.reg_read(r) for r in (SI, DX, CX, R8, R9)] == [1000, 600, 0, 1, m.scene + 48])
    check(m.rq(m.manager + 16) == m.u32(m.arc + 16) == 1)
    check(m.rq(m.arc) == 2)
    m.ops.append("image")
    m.wr(u.reg_read(DI), struct.pack("<3Q", 1, 402, 403))


def upload(m, u):
    check(m.rd(u.reg_read(CX), u.reg_read(R8)) == b"update")
    check(m.rq(m.manager + 16) == m.u32(m.arc + 16) == 1)
    check(m.rq(m.arc) == 2)
    m.ops.append("upload")
    i = len(m.images)
    expected = order(m.rectangles[i])
    check(m.indices == m.writes == expected, (i, len(m.indices), len(m.writes), len(expected)))
    for k in expected:
        m.expect[k] = 255 - m.mask[k // 2]
    pixels = bytes(m.rd(m.pixels, 1_200_000))
    check(pixels == m.expect, ("pixel mismatch", i))
    m.images.append(pixels)


def cold():
    """The first texture copies the mask, then unlocks before encoding it."""
    m = Lifetime()
    observe(m)
    for pc, name in ((0x3EE79E, "new"), (0x3EE7BA, "replace"), (0x3EE845, "image"), (0x3EEF53, "child")):
        m.trace(pc, lambda u, pc, name=name: m.ops.append(f"{name}={len(m.initial)}"))
    control = []
    m.trace(0x4066C0, lambda u, _: control.append(bytes(m.rd(u.reg_read(SI), u.reg_read(DX)))))
    m.full(True, False)
    m.drops.finish([400])
    check(control == [b"clone", b"upcast_ref"], control)
    expected = "borrow=1 lock=1 lock=0 new=0 replace=0 image=512 child=512 borrow=0".split()
    check(m.ops == expected, m.ops)
    check(m.initial == b"".join(bytes((0, 255 - i)) for i in range(256)))
    print("cold: 256 mask bytes, 512 appends, lock released before buffer replacement, no Arc clone")
    return m.ops, bytes(m.initial)


def queued(m):
    """Catch all seven 16-byte writes, and the 4->8 RawVec growth on the fifth."""
    stored, growth = [], []

    def record(u, _):
        check(u.reg_read(AX) == m.rq(m.scene + 88))
        check(u.reg_read(CX) == 16 * m.rq(m.scene + 96))
        stored.append(struct.unpack("<4i", u.reg_read(X2).to_bytes(16, "little")))

    def grow(u, _):
        if m.rq(u.reg_read(SP)) == 0x4BE4E5:
            growth.append((u.reg_read(DI) - m.scene, m.rq(m.scene + 96)))

    def reserve(u, _):
        # Return address above two pushed registers and 24 bytes of spill space.
        if growth and m.rq(u.reg_read(SP) + 0x28) == 0x4BE4E5:
            growth.append(tuple(u.reg_read(r) for r in (SI, CX, R8, R9)))

    m.trace(0x4BE4F5, record)
    m.trace(0x460E50, grow)
    m.trace(0x460E85, reserve)
    check(m.rq(m.scene + 80) == 4)
    edit(m, EDITS)
    check(stored == m.rects() == RECTS, (stored, m.rects()))
    check(growth == [(0x50, 4), (4, 8, 4, 16)], growth)
    check(m.rq(m.scene + 80) == 8)


def case(flip, bound):
    m = start(flip)
    m.flip = flip
    m.bound = bound
    instrument(m)
    queued(m)
    vec = m.rd(m.scene + 80, 16)
    m.mask = bytes(m.rd(m.cells, 600_000))
    m.queue_bytes = bytes(m.rd(m.rq(m.scene + 88), 16 * len(RECTS)))
    m.expect = bytearray(m.rd(m.pixels, 1_200_000))
    observe(m)
    clones = []

    def control(u, _):
        if u.reg_read(DX) == 5 and m.rd(u.reg_read(SI), 5) == b"clone":
            site = m.rq(u.reg_read(SP)) - 5
            if site in (0x4B85C8, 0x4B8626):
                clones.append((site, len(m.seen)))

    m.trace(0x4066C0, control)
    m.xmm_set(0, 0.016)
    m.invoke_sparse(PROCESS, m.scene)
    m.drops.finish([402] * len(RECTS))
    expected = [(0x4B85C8, 0)] + [(0x4B8626, i) for i in range(len(RECTS))]
    check(clones == (expected if bound else []), clones)
    check(m.rd(m.scene + 80, 16) == vec and not m.rects())
    check(m.seen == OFFSETS, m.seen)
    check(m.rd(m.rq(m.scene + 88), len(m.queue_bytes)) == m.queue_bytes, "changed the queue contents")
    check(m.ops == ["backend=1"] + BLOCK * len(EDITS) + ["len=0", "backend=0"], m.ops)
    check(len(m.images) == len(EDITS))
    check(m.images[2] == m.images[3] and m.images[4] == m.images[5])
    check(m.rq(m.arc) == 1 and m.rq(m.manager) == 2 and m.rq(m.owner) == 8)
    check(m.rd(m.cells, 600_000) == m.mask, "update changed the obstacle mask")
    check(sum(len(order(r)) for r in RECTS) == 5885)
    print(
        f"Linux flip={int(flip)} call={0x4B8649 if m.bound else 0x4B867F:#x} "
        f"queue=4->8 offsets={m.seen}, writes={[len(order(r)) for r in RECTS]}"
    )

    # A clear in the middle discards the earlier rectangle. The next edit
    # follows the full canvas. With no client, process still clears the Vec.
    old_ops, m.ops = m.ops, []
    m.invoke(PROCESS, m.scene)
    check(not m.ops, m.ops)
    edit(m, [EDITS[0], (39, 0.0, 0.0, 0.0), EDITS[2]])
    check(m.rects() == [FULL, RECTS[2]], m.rects())
    m.wq(m.client, 0)
    m.ops.clear()
    m.invoke(PROCESS, m.scene)
    check(m.ops == ["backend=1", "len=0", "backend=0"], m.ops)
    check(m.rd(m.scene + 80, 16) == vec and not m.rects())
    m.ops = old_ops
    return m


PROCESS_METHOD = "<{} as godot_core::gen::classes::control::re_export::IControl>::process"
PLANE_TYPE = "graphwarrust::graphwar_plane::GraphwarPlane"
DRAWER_TYPE = "graphwarrust::obstacle_drawer::ObstacleDrawer"
RECT_TYPE = "graphwarrust::obstacle_drawer::ObstacleUpdateData"
SPRITE_ARG = ("<&godot_core::obj::gd::Gd<", "::Sprite2D> as ", "::Node>>>::into_arg")
SPRITE_BUILDER = ("::ExAddChild>::new::<&godot_core::obj::gd::Gd<", "::Sprite2D>>")
IMAGE_TEXTURE = {
    ("::ImageTexture>::update::<",): b"update",
    ("::ImageTexture>::create_from_image::<",): b"create_from_image",
}
SET_TEXTURE = ("::Sprite2D>::set_texture::<", "::ImageTexture>")

# Godot 4.7 ClassMethodKey hashes in the generated scene table.
SCENE_KEYS = {
    (b"ImageTexture", b"update"): 532598488,
    (b"ImageTexture", b"create_from_image"): 2775144163,
    (b"Sprite2D", b"set_texture"): 4051416890,
}


def original_sites():
    """Anchor the ordinary drawer independently of the Godot class registry."""
    import re

    from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64
    import gdext_registration as g
    from linux_oracle import REF_DIR
    from v2_task_d12_calls import LinuxElf

    def calls(name, code, pc, callee, arm, expected):
        dis = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
        sites = [
            at
            for at, _, op, arg in dis.disasm_lite(code, pc)
            if op in ("call", "bl") and arg.lstrip("#") == hex(callee)
        ]
        check(sites == expected, (name, hex(pc), sites))
        print(name, hex(pc), [hex(p) for p in sites], "to", hex(callee))

    elf = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    lo, hi = elf.fde_of(PROCESS)
    for addr, module in [(lo, "graphwar_plane"), (UPDATE, "obstacle_drawer")]:
        check(any(s == f"src/{module}.rs" for s, *_ in elf.fn_locations(addr)), module)
    calls("linux", elf.rd(lo, hi - lo), lo, UPDATE, False, [0x4B8649, 0x4B867F])
    process = PROCESS_METHOD.format(PLANE_TYPE)
    update = DRAWER_TYPE + "::update"

    def legacy(symbol):
        s = re.sub(r"::h[0-9a-f]{16}$", "", g.pretty(symbol).replace("..", "::"))
        return s.removeprefix("_") if s.startswith("_<") else s

    android = g.Elf(g.find_so())
    ((p, size),) = [(a, n) for s, a, n in android.symbols() if legacy(s) == process]
    (u,) = [a for s, a, _ in android.symbols() if legacy(s) == update]
    calls("android", android.read(p, size), p, u, True, [0x4BE784, 0x4BE7B8])
    win = g.windows()
    (p,) = [a for a, names in win.text.items() if any(legacy(s) == process for s in names)]
    (u,) = [a for a, names in win.text.items() if any(legacy(s) == update for s in names)]
    check(any(f"Vec<{RECT_TYPE}>" in legacy(s) for s in win.text[0x180048060]), "Windows update Vec")
    calls(
        "windows",
        win.rd(p, min(a for a in win.text if a > p) - p),
        p,
        u,
        False,
        [0x1800C6E98, 0x1800C6ED2],
    )

    for arch, m in g.images().items():
        arm = arch == "arm64"
        p, u = m.one(process), m.one(f"<{DRAWER_TYPE}>::update")
        calls(arch, m.span(p), p, u, arm, [0x12ECDC, 0x12ED10] if arm else [0x152AC1, 0x152AFF])
        queue = m.one(f"<{PLANE_TYPE}>::obstacle_partial_update_event")
        grow = m.one(f"<alloc::raw_vec::RawVec<{RECT_TYPE}>>::grow_one")
        calls(arch, m.span(queue), queue, grow, arm, [0x121C0C if arm else 0x143C4E])
        finish = m.one("<alloc::raw_vec::RawVecInner>::finish_grow")
        calls(arch, m.span(grow), grow, finish, arm, [0x4C8208 if arm else 0x594EDA])
        # The last two arguments of finish_grow are the alignment and item size.
        dis = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
        code = {pc: (op, arg) for pc, _, op, arg in dis.disasm_lite(m.span(grow), grow)}
        if arm:
            check(code[0x4C8200] == ("mov", "w4, #4") and code[0x4C8204] == ("mov", "w5, #0x10"), arch)
        else:
            check(code[0x594ECB] == ("mov", "r8d, 4") and code[0x594ED1] == ("mov", "r9d, 0x10"), arch)


class Player(MiniEmu):
    """Execute player process/update with stub lookups and Godot calls.

    All addresses resolved from an unstripped optimized ELF. This adapter
    supports a standalone update and the observed inlined x86_64 loop.
    In the latter case the parent and cursor are live locals, not an ABI.
    """

    rectangles = RECTS
    HEAP_SIZE = 0x400000

    def __init__(self, path, previous):
        from owner_drop_oracle import player_image
        from player_machine import rustc_196

        img, symbols = player_image(path)
        print("player", sha256(img.data).hexdigest())
        super().__init__(img)
        self.rd = lambda a, n: bytes(self.uc.mem_read(a, n))
        self.rq = lambda a: int.from_bytes(self.rd(a, 8), "little")
        self.wr = self.uc.mem_write
        self.wq = lambda a, v: self.wr(a, struct.pack("<Q", v))
        self.scene = self.alloc(0x200)
        self.owner = self.alloc(0x300)
        self.client = self.owner + 0x1F8
        self.container = self.alloc(72)
        self.manager = self.alloc(128)
        self.arc = self.alloc(48)
        self.cells = self.alloc(600000)
        self.pixels = self.alloc(1200000)
        self.vec = self.alloc(128)
        for p, n in ((self.owner, 8), (self.container, 2), (self.manager, 2), (self.arc, 1)):
            self.wr(p, struct.pack("<3Q", n, 1, 0))
        self.wq(self.client, 1)
        self.wq(self.client + 64, self.container)
        self.wq(self.manager + 48, self.arc)
        self.wr(self.arc + 24, struct.pack("<3Q", 600000, self.cells, 600000))
        self.wr(self.scene, struct.pack("<6Q", 1, 101, 102, 1, 201, 202))
        self.wr(self.scene + 112, struct.pack("<2Q", 1, 2))

        def locate(*parts):
            return {a for a, n in symbols if "::{closure#" not in n and all(p in n for p in parts)}

        def one(*parts):
            addrs = locate(*parts)
            check(len(addrs) == 1, ("requires the unstripped x86_64 player build", parts, addrs))
            return addrs.pop()

        self.gdext = player_layout(img.data, arch="x86_64")
        bind = one("single_threaded::BindingStorage>::storage::BINDING")
        check(self.rq(self.gdext.got) == bind == self.gdext.binding, "BINDING")
        self.wr(bind + self.gdext.live, b"\1")
        sites = None
        if locate("::RefCounted>>::check_rtti"):
            (class_id,) = {
                pc for pc, n in symbols
                if n.endswith("::RefCounted as godot_core::obj::traits::GodotClass>::class_id")
            }
            sites = (class_id, one("::ClassId>::to_cow_str"), one("::class_runtime::ensure_object_alive"))
        self.drops = ImageDrops(self, sites)
        print("player:", self.gdext.mode, "outer RefCounted check", self.drops.checked)

        def hook(fn, *parts):
            if parts == ("::RefCounted>::unreference",):
                def release(u):
                    self.drops.release(u)
                    return fn(u)

                self.hooks[one(*parts)] = release
                return
            if parts == ("::Image>::create_from_data",):
                def image(u):
                    out = u.reg_read(DI)
                    fn(u)
                    self.created_image = self.rd(out, 24)

                self.hooks[one(*parts)] = image
                return
            if parts in IMAGE_TEXTURE and not locate(*parts):
                self.inline_image_call(fn, IMAGE_TEXTURE[parts], one, symbols)
                return
            if parts == SET_TEXTURE and not locate(*parts):
                self.inline_texture(fn, one, symbols)
                return
            if parts == SPRITE_ARG and locate(*SPRITE_BUILDER):
                # ExAddChild::new may inline into_arg. Pass its sprite through
                # the same converter, then append the parent and default options.
                def build(u):
                    out, parent = u.reg_read(DI), u.reg_read(SI)
                    u.reg_write(SI, u.reg_read(DX))
                    fn(u)
                    u.reg_write(SI, parent)
                    self.wr(out + 24, struct.pack("<QIB", parent, 0, 0))
                    return out

                self.hooks[one(*SPRITE_BUILDER)] = build
                if not locate(*parts):
                    return
            self.hooks[one(*parts)] = fn

        plane = "::GraphwarPlane"
        plane_type = (
            "gw2_rebuild::graphwar_plane::" + ("node_class::" if previous else "") + "GraphwarPlane"
        )
        drawer_type = (
            "gw2_rebuild::obstacle_drawer::" + ("live::" if previous else "") + "ObstacleDrawer"
        )
        self.process = one(PROCESS_METHOD.format(plane_type))
        name = f"<{drawer_type}>::update"
        self.inline_update = None
        if previous or locate(name):
            self.update_fn = one(name)
        else:
            from plane_stack import inline_layout

            end = min(pc for pc, _ in symbols if pc > self.process)
            self.layout = inline_layout(self, self.process, end)
            self.inline_update, step = self.layout[:2]
            self.update_fn = None
            self.uc.hook_add(UC_HOOK_MEM_READ, self.rect_read, begin=self.vec, end=self.vec + 127)
            print(f"player: inline update={self.inline_update:#x} step={step:#x}")
        drop = "drop_in_place" if rustc_196(path) else "drop_glue"
        one(f"core::ptr::{drop}::<{drawer_type}>")
        update = self.update_fn or self.inline_update
        self.install = hook
        self.method_binds = None
        self.created_image = None
        self.image_arg = self.texture_receiver = None
        self.runtime = {n: a for a, n in symbols if n.startswith("__rustc::")}
        self.cold_mode = False
        self.uc.hook_add(UC_HOOK_CODE, self.enter, begin=update, end=update)
        self.by_value = None
        self.clones = []
        hook(
            lambda u: self.wr(u.reg_read(DI), struct.pack("<5Q", 0, 0, 0, 1, 2)),
            plane + " as ",
            "::WithBaseField>::base_mut",
        )
        for parts in [
            ("::InaccessibleGuard<", plane + "> as ", "::drop"),
            ("::CanvasItem>::queue_redraw",),
            ("::InitTracker>::assert_constructed",),
            ("::RefCounted>::unreference",),
        ]:
            hook(lambda _: 0, *parts)
        for cl in ("Control", "ImageTexture", "Sprite2D"):
            pcs = [pc for pc, n in symbols if n.endswith("::" + cl + ">>::check_rtti")]
            check(pcs, cl)
            for pc in pcs:
                self.hooks[pc] = self.control if cl == "Control" else lambda _: 0
        # The borrowed-parent implementation obtains a Control via to_gd().upcast().
        for pc, name in symbols:
            if "::{closure#" in name:
                continue
            if "::Control>>::cast::<" in name and plane + ">" in name:
                self.hooks[pc] = lambda _: 0
            if plane + ">>::owned_cast::<" in name and "::Control>" in name:
                self.hooks[pc] = lambda u: self.wr(u.reg_read(DI), struct.pack("<3Q", 0, 1, 2))
        self.direct_root = not locate(plane + ">::live_backend")
        self.root_clones = None
        if self.direct_root:
            from plane_root import install_plane_root
            hook(lambda u: u.reg_write(DX, 2) or 1, "::Control>>::from_obj_sys_weak")
            install_plane_root(self, symbols)
        else:
            hook(lambda _: self.claim(self.owner), plane + ">::live_backend")
        # Either overview entry may be inlined. Check the live argument for
        # each surviving entry, even when the ELF contains both symbols.
        modules = locate("::GraphwarDrawUtil>::from_modules")
        clients = locate("::GraphwarDrawUtil>::get_team_overview")
        check(modules or clients, "missing GraphwarDrawUtil overview entry")
        check(len(modules) <= 1 and len(clients) <= 1 and not modules & clients, (modules, clients))
        for pc in modules:
            self.hooks[pc] = lambda u: self.overview(u, self.container + 16)
        for pc in clients:
            self.hooks[pc] = lambda u: self.overview(u, self.client)
        hook(self.lookup, "::GraphwarModuleContainer>::get_module::<", "::GraphwarObstacleManager>")
        hook(lambda u: size(self, u), "::Control>::get_size")
        for kind in ("position", "scale"):
            hook(lambda u, kind=kind: transform(self, u, kind), "::Node2D>::set_" + kind)
        hook(self.image, "::Image>::create_from_data")
        hook(self.upload, "::ImageTexture>::update::<")
        for name, fn in [
            ("op_is_empty", lambda _: 0),
            ("op_size", lambda _: 1200000),
            ("ffi_index_mut", lambda u: index(self, u)),
        ]:
            hook(fn, "<u8 as ", "::PackedElement>::" + name)
        observe(self)

    def lazy_scene(self, one, symbols):
        """Provide occupied entries only for registered Scene keys under a live mutable borrow."""
        scene = self.gdext.table("scene")
        self.wr(scene, struct.pack("<QQ", 1, 0))
        self.method_binds, self.lazy_slots = {}, {}
        self.pending_key = None

        def hit(u):
            check(self.pending_key is None and u.reg_read(SI) == scene + 0x50, "wrong Scene cache")
            check(self.rq(scene + 8) == 2**64 - 1, "missing Scene borrow")
            c, nc, m, nm, signature = struct.unpack("<5Q", self.rd(u.reg_read(DX), 40))
            check(nc <= 32 and nm <= 32, "invalid method key length")
            key = self.rd(c, nc), self.rd(m, nm)
            check(key in self.method_binds and signature == SCENE_KEYS[key], ("method key", key, signature))
            self.pending_key = key
            self.wr(u.reg_read(DI), struct.pack("<QQ", 0, self.lazy_slots[key] + 8))
            return u.reg_read(DI)

        sites = {pc for pc, name in symbols
                 if "::lazy_keys::ClassMethodKey," in name and name.endswith(">::rustc_entry")}
        check(sites, "missing lazy class method cache")
        for pc in sites:
            self.hooks[pc] = hit
        self.hooks[one("single_threaded::BindingStorage>::ensure_main_thread")] = lambda _: 0

    def scene_method(self, one, symbols, cls, method):
        """Check method identity through the eager scene table or the lazy cache hit."""
        if self.gdext.mode == "lazy":
            if self.method_binds is None:
                self.lazy_scene(one, symbols)
            key = cls, method
            check(key in SCENE_KEYS and key not in self.method_binds, ("scene method", key))
            self.method_binds[key] = len(self.method_binds) + 1
            self.lazy_slots[key] = self.alloc(8)
            self.wq(self.lazy_slots[key], self.method_binds[key])
        elif self.method_binds is None:
            scene = self.gdext.table("scene")
            check(self.gdext.mode == "eager", "unrecognized scene table")
            api, lookup = self.alloc(0x500), self.alloc(8)
            self.wq(api + 0x4C8, lookup)  # classdb_get_method_bind
            names, methods = [None], {}

            def fetch(u):
                names.append(self.rd(u.reg_read(SI), u.reg_read(DX)))
                return len(names) - 1

            def resolve(u):
                key = names[u.reg_read(DI)], names[u.reg_read(SI)]
                check(key not in methods, ("duplicate method", key))
                methods[key] = len(methods) + 1
                return methods[key]

            def allocate(u):
                n = u.reg_read(DI)
                check(u.reg_read(SI) == 8 and 0 < n < self.HEAP_BASE + self.HEAP_SIZE - self.heap_ptr)
                return self.alloc(n)

            saved = self.hooks
            self.hooks = {
                self.runtime["__rustc::__rust_no_alloc_shim_is_unstable_v2"]: lambda _: 0,
                self.runtime["__rustc::__rust_alloc"]: allocate,
                one("::StringCache>::fetch"): fetch,
                lookup: resolve,
            }
            try:
                sp = self.STACK_BASE + self.STACK_SIZE - 0x2008
                self.wq(sp, self.RET_SENTINEL)
                for reg, arg in ((SP, sp), (DI, scene), (SI, api), (DX, 0)):
                    self.uc.reg_write(reg, arg)
                loader = one("::ClassSceneMethodTable>::load")
                self.uc.emu_start(loader, self.RET_SENTINEL, count=1_500_000)
                check(self.uc.reg_read(IP) == self.RET_SENTINEL)
                check(self.rq(scene + 16) == len(methods))
            finally:
                self.hooks = saved
            self.method_binds = methods
            self.hooks[one("single_threaded::BindingStorage>::ensure_main_thread")] = lambda _: 0
        token = self.method_binds[cls, method]

        def receiver(ctx):
            if self.gdext.mode == "lazy":
                check(self.pending_key == (cls, method), "wrong Scene cache hit")
                check(self.rq(self.gdext.table("scene") + 8) == 0, "held Scene borrow")
                self.pending_key = None
            call, slot, obj = struct.unpack("<3Q", self.rd(ctx, 24))
            check(self.rq(slot) == token, ("method bind", cls, method))
            for offset, label in ((8, cls), (24, method)):
                ptr, n = struct.unpack("<2Q", self.rd(call + offset, 16))
                check(n == len(label) and self.rd(ptr, n) == label, ("ptrcall label", label))
            return self.rq(obj)

        return receiver

    def inline_image_call(self, fn, method, one, symbols):
        """Observe both ImageTexture ptrcalls, including the static factory's return buffer."""
        create = method == b"create_from_image"
        validate = self.scene_method(one, symbols, b"ImageTexture", method)

        def convert(u):
            out, ptr = u.reg_read(DI), u.reg_read(SI)
            check(self.image_arg is None and self.created_image is not None, "Image argument")
            check(self.created_image == struct.pack("<Q", 1) + self.rd(ptr, 16), "new Image handle")
            self.image_arg = ptr
            self.wr(out, struct.pack("<Q", 1) + self.rd(ptr, 16))
            return out

        def receiver(u):
            ptr = u.reg_read(DI)
            check(self.texture_receiver is None and ptr == self.scene + 8)
            check(self.rd(ptr, 16) == struct.pack("<2Q", 101, 102))
            self.texture_receiver = ptr
            return self.rq(ptr)

        def dispatch(u):
            di, si = u.reg_read(DI), u.reg_read(SI)
            arg, ctx = (si, u.reg_read(DX)) if create else (di, si)
            obj = validate(ctx)
            image, texture = self.image_arg, self.texture_receiver
            check(image is not None and self.rd(arg, 24) == self.created_image, "Image ptrcall argument")
            if create:
                check(image == self.scene + 64 and texture is None and obj == 0, "static factory")
                check(self.STACK_BASE <= di <= self.STACK_BASE + self.STACK_SIZE - 24)
            else:
                check(self.STACK_BASE <= image < self.STACK_BASE + self.STACK_SIZE)
                check(texture == self.scene + 8 and obj == self.rq(texture), "update receiver")
                u.reg_write(DI, texture)
            u.reg_write(SI, image)
            fn(u)
            u.reg_write(DI, di)
            u.reg_write(SI, si)
            self.created_image = self.image_arg = self.texture_receiver = None
            if create:
                return di

        self.hooks[one("<&godot_core::obj::gd::Gd<", "::Image> as ", "::Image>>>>::into_arg")] = convert
        if not create:
            self.hooks[one("::ImageTexture>::__validated_obj")] = receiver
        # The two calls take the same Image but have distinct result types.
        suffix = "::ImageTexture>>>" if create else ", ()>"
        (pc,) = {
            pc for pc, name in symbols
            if name.startswith("<(godot_core::meta::args::cow_arg::CowArg<")
            and "::Image>>>,) as godot_core::meta::param_tuple::OutParamTuple>" in name
            and "::with_type_pointers::<godot_core::meta::signature::pack_ptrcall_args<" in name
            and "::out_class_ptrcall::" in name and name.endswith(suffix)
        }
        self.hooks[pc] = dispatch
        print(f"player: inline ImageTexture::{method.decode()} ptrcall={pc:#x}")

    def inline_texture(self, fn, one, symbols):
        """Check both Gd arguments and the typed ptrcall when set_texture is inlined."""
        validate = self.scene_method(one, symbols, b"Sprite2D", b"set_texture")

        def convert(u):
            out = u.reg_read(DI)
            self.texture_arg = u.reg_read(SI)
            check(self.texture_arg == self.scene + 8)
            self.wr(out, struct.pack("<Q", 1) + self.rd(self.texture_arg, 16))
            return out

        def receiver(u):
            self.sprite_arg = u.reg_read(DI)
            check(self.sprite_arg == self.scene + 32)
            check(self.rd(self.sprite_arg, 16) == struct.pack("<2Q", 201, 202))
            return self.rq(self.sprite_arg)

        def dispatch(u):
            arg, ctx = u.reg_read(DI), u.reg_read(SI)
            check(validate(ctx) == 201, "set_texture receiver")
            check(self.rd(arg, 24) == struct.pack("<3Q", 1, 101, 102), "set_texture argument")
            u.reg_write(DI, self.sprite_arg)
            u.reg_write(SI, self.texture_arg)
            fn(u)
            u.reg_write(DI, arg)
            u.reg_write(SI, ctx)

        self.hooks[one("::ImageTexture> as ", "::Texture2D>>>>::into_arg")] = convert
        self.hooks[one("::Sprite2D>::__validated_obj")] = receiver
        # This monomorphization contains closure names, which one() excludes.
        (pc,) = {
            pc for pc, name in symbols
            if name.startswith("<(godot_core::meta::args::cow_arg::CowArg<")
            and "::Texture2D>>>,) as " in name
            and "::with_type_pointers" in name and name.endswith(", ()>")
        }
        self.hooks[pc] = dispatch

    def overview(self, u, expected):
        arg = u.reg_read(DI)
        check(arg == expected, ("overview", hex(arg), hex(expected)))
        check(self.ops == ["backend=1"], ("overview order", self.ops))
        self.overview_calls.append((u.reg_read(IP), self.rq(u.reg_read(SP))))
        return 0x100 if self.flip else 0

    def control(self, u):
        if self.rd(u.reg_read(SI), u.reg_read(DX)) == b"clone":
            if self.inline_update:
                check(self.rd(u.reg_read(DI), 16) == struct.pack("<2Q", 1, 2), "Control clone")
            # Before borrowing the backend a separate Control clone finds the root.
            if self.direct_root and self.root_clones is not None and not self.rq(self.owner + 16):
                check(not self.seen and not self.clones, "late root clone")
                self.root_clones += 1
            else:
                self.clones.append(len(self.seen))
        return 0

    def claim(self, ptr):
        self.wq(ptr, self.rq(ptr) + 1)
        return ptr

    def lookup(self, u):
        check(u.reg_read(DI) == self.container + 24 and self.rq(self.container + 16) == 1)
        self.ops.append("lookup")
        return self.claim(self.manager)

    def enter(self, u, *_):
        if self.inline_update:
            _, _, drawer, parent, backend, cursor, mirror = self.layout
            sp = u.reg_read(SP)
            check(u.reg_read(drawer) == self.scene and self.rq(sp + backend) == self.owner)
            check(self.rd(sp + parent, 16) == struct.pack("<2Q", 1, 2), "inline Control")
            check(self.rq(self.owner + 16) == 1 and self.rq(self.manager + 16) == 0)
            self.rect_reads = []
            ptr, flip = cursor(u, sp), self.rd(sp + mirror, 1)[0]
            check(flip == int(self.flip), "inline mirror")
            if self.cold_mode:
                check(self.clones == [0, 0] and ptr == self.vec and self.rq(self.scene + 96) == 1)
            else:
                self.record(ptr, flip)
            return
        if self.cold_mode:
            return
        check(u.reg_read(DI) == self.scene)
        by_value = u.reg_read(CX) == self.client
        check(self.by_value is None or self.by_value == by_value, "inconsistent update ABI")
        self.by_value = by_value
        if by_value:
            check((u.reg_read(SI), u.reg_read(DX)) == (1, 2), "Control value")
            ptr, mirror = u.reg_read(R8), u.reg_read(R9)
        else:
            check(u.reg_read(DX) == self.client)
            check(self.rd(u.reg_read(SI), 16) == struct.pack("<2Q", 1, 2), "Control reference")
            ptr, mirror = u.reg_read(CX), u.reg_read(R8)
        self.record(ptr, mirror)

    def record(self, ptr, mirror):
        check(mirror & 1 == int(self.flip))
        check(self.rq(self.scene + 96) == len(self.rectangles))
        check(self.rd(ptr, 16) == struct.pack("<4i", *self.rectangles[len(self.seen)]))
        self.seen.append(ptr - self.vec)
        self.ops.append("update")
        self.size_reads, self.writes, self.indices = [], [], []

    def rect_read(self, u, access, ptr, width, value, _):
        check(not self.cold_mode and self.seen and len(self.rect_reads) < 4, "extra rectangle read")
        check(width == 4 and self.rq(self.manager + 16) == self.rq(self.arc + 16) == 1)
        self.rect_reads.append(ptr - self.vec - self.seen[-1])

    def image(self, u, marker="image"):
        check([u.reg_read(r) for r in (SI, DX, CX, R8, R9)] == [1000, 600, 0, 1, self.scene + 48])
        self.ops.append(marker)
        self.wr(u.reg_read(DI), struct.pack("<3Q", 1, 402, 403))

    def upload(self, u):
        if self.inline_update:
            check(self.rect_reads == [0, 4, 8, 12], ("rectangle reads", self.rect_reads))
            check(u.reg_read(DI) == self.scene + 8)
            check(self.rd(u.reg_read(DI), 16) == struct.pack("<2Q", 101, 102))
            check(self.rd(u.reg_read(SI), 16) == struct.pack("<2Q", 402, 403))
        self.ops.append("upload")
        self.images.append(self.rd(self.pixels, 1200000))
        check(self.writes == order(self.rectangles[len(self.images) - 1]))
        expected = [0] if self.previous else self.writes
        check(
            self.indices == expected,
            ("mutable indices", self.indices[:8], len(self.indices), len(expected)),
        )

    def process_once(self):
        self.root_clones = 0
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2008
        self.wq(sp, self.RET_SENTINEL)
        self.uc.reg_write(SP, sp)
        self.uc.reg_write(DI, self.scene)
        self.uc.reg_write(X0, int.from_bytes(struct.pack("<d", 0.016), "little"))
        if FULL in self.rectangles:
            self.uc.emu_start(self.process, self.RET_SENTINEL, timeout=180_000_000)
        else:
            self.uc.emu_start(self.process, self.RET_SENTINEL, count=3000000)
        check(self.uc.reg_read(IP) == self.RET_SENTINEL)
        check(self.root_clones == int(self.direct_root), "root clone count")
        self.root_clones = None
        if self.gdext.mode == "lazy" and self.method_binds is not None:
            check(self.pending_key is None, "unused Scene cache hit")

    def run(self, original, previous, *, pixels=SENTINEL):
        self.rectangles = original.rectangles
        check(0 < len(self.rectangles) <= 8 and len(pixels) == 1_200_000)
        self.previous = previous
        self.clones.clear()
        self.overview_calls = []
        self.ops, self.seen, self.images = [], [], []
        self.wr(self.scene + 80, struct.pack("<3Q", 8, self.vec, len(self.rectangles)))
        self.flip = original.flip
        self.wr(self.cells, original.mask)
        self.wr(self.pixels, pixels)
        self.wr(self.vec, original.queue_bytes)
        self.process_once()
        self.drops.finish([402] * len(self.rectangles))
        check(len(self.overview_calls) == 1, ("overview count", self.overview_calls))
        pc, ret = self.overview_calls[0]
        print(f"player: flip={int(self.flip)} overview entry={pc:#x} return={ret:#x}")
        check(self.images == original.images, "different pixels at texture upload")
        check(self.rd(self.vec, len(original.queue_bytes)) == original.queue_bytes)
        check(self.rd(self.cells, 600_000) == original.mask)
        check(
            self.rq(self.scene + 80) == 8
            and self.rq(self.scene + 88) == self.vec
            and not self.rq(self.scene + 96)
        )
        check(self.rq(self.arc) == 1 and self.rq(self.manager) == 2 and self.rq(self.owner) == 8)
        check(self.rq(self.container + 16) == 0, "container borrow not released")
        if previous:
            # The old player passes the same stack copy, sets the position
            # before its second size read and borrows the mask without an Arc clone.
            check(len(self.seen) == len(self.rectangles) and len(set(self.seen)) == 1)
            check(self.STACK_BASE <= self.vec + self.seen[0] < self.STACK_BASE + self.STACK_SIZE)
            check(self.ops == ["backend=1"] + OLD * len(self.rectangles) + ["len=0", "backend=0"], self.ops)
            print(
                "previous: pixels matched, detected stack copy, size order, Arc count and slice access"
            )
        else:
            check(self.seen == original.seen, ("not consuming the original vector in place", self.seen))
            check(self.ops == original.ops, ("access order", self.ops))
            if self.by_value or self.inline_update:
                check(self.clones == [0, *range(len(self.rectangles))], self.clones)
                print("player: Control cloned once for the queue and once per rectangle")
            else:
                print("player: detected legacy borrowed Control argument")
            print(f"player: {len(self.images)} uploads matched with queue offsets, size order and lifetimes")

    def cold_start(self, path, expected):
        """Run the first upload with a short synthetic mask and mocked engine calls."""
        expected_ops, expected_bytes = expected
        self.ops = []
        packed = self.scene + 48
        # No texture or sprite yet. The drawer already owns an initial image.
        self.wr(self.scene, bytes(48))
        self.wr(self.scene + 64, struct.pack("<2Q", 400, 401))
        self.wr(self.arc + 24, struct.pack("<3Q", 256, self.cells, 256))
        self.wr(self.cells, bytes(range(256)))
        self.wr(self.vec, struct.pack("<4i", *FULL))
        self.wq(self.scene + 96, 1)
        initial = bytearray()
        temp = self.alloc(256)

        def trace(name):
            self.ops.append(f"{name}={len(initial)}")

        def alloc(u):
            check((u.reg_read(DI), u.reg_read(SI)) == (256, 1))
            check(self.rq(self.manager + 16) == 1 and self.rd(self.arc + 16, 4) == struct.pack("<I", 1))
            return temp

        def copy(u):
            check((u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)) == (temp, self.cells, 256))
            self.wr(temp, self.rd(self.cells, 256))
            return temp

        def free(u):
            check((u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)) == (temp, 256, 1))
            check(len(initial) == 512)

        def new(u):
            self.wr(u.reg_read(DI), struct.pack("<QQ", 17, 0))
            trace("new")

        def replace(u):
            check(u.reg_read(DI) == packed)
            trace("replace")

        def append(u):
            check(u.reg_read(DI) == packed and self.rq(packed) == 17)
            tag, byte = self.rd(u.reg_read(SI), 2)
            check(tag == 0)
            initial.append(byte)

        def image(u):
            self.image(u, f"image={len(initial)}")

        def texture(u):
            check(self.rd(u.reg_read(SI), 16) == struct.pack("<2Q", 402, 403))
            self.wr(u.reg_read(DI), struct.pack("<3Q", 1, 101, 102))

        def sprite(u):
            u.reg_write(DX, 202)
            return 201

        def set_texture(u):
            check((u.reg_read(DI), u.reg_read(SI)) == (self.scene + 32, self.scene + 8))
            check(self.rq(self.scene + 32) == 201 and self.rq(self.scene + 8) == 101)
            self.assigned = True

        def convert(u):
            check(u.reg_read(SI) == self.scene + 32)
            handle = self.rd(u.reg_read(SI), 16)
            check(handle == struct.pack("<2Q", 201, 202))
            self.wr(u.reg_read(DI), bytes(8) + handle)
            return u.reg_read(DI)

        def child(u):
            check(self.assigned and self.rd(u.reg_read(DI), 16) == self.rd(parent, 16))
            check(self.rd(u.reg_read(SI), 24) == struct.pack("<3Q", 0, 201, 202))
            check((u.reg_read(DX) & 255, u.reg_read(CX) & 0xFFFFFFFF) == (0, 0))
            trace("child")

        self.assigned = False
        parent = self.alloc(16)
        self.wr(parent, struct.pack("<2Q", 1, 2))
        records = subprocess.check_output(["readelf", "-rW", path], text=True).splitlines()
        # get_image calls memcpy through the GOT. Video builds also import
        # memcpy through a separate PLT slot.
        (slot,) = [
            int(row.split()[0], 16)
            for row in records
            if " memcpy@" in row and " R_X86_64_GLOB_DAT " in row
        ]
        stub = self.alloc(8)
        self.wq(slot, stub)
        self.hooks[stub] = copy
        for name, fn in [
            ("__rustc::__rust_no_alloc_shim_is_unstable_v2", lambda _: 0),
            ("__rustc::__rust_alloc", alloc),
            ("__rustc::__rust_dealloc", free),
        ]:
            self.hooks[self.runtime[name]] = fn
        for name, fn in [("ffi_default", new), ("ffi_destroy", replace), ("op_push_back", append)]:
            self.install(fn, "<u8 as ", "::PackedElement>::" + name)
        self.install(image, "::Image>::create_from_data")
        self.install(texture, "::ImageTexture>::create_from_image::<")
        self.install(sprite, "::construct_engine_object::<", "::Sprite2D>")
        self.install(set_texture, *SET_TEXTURE)
        self.install(convert, *SPRITE_ARG)
        self.install(child, "::Node>::add_child_full")
        # An inlined drawer needs the surrounding one-item frame.
        self.cold_mode = True
        self.seen, self.clones = [], []
        ops = ["lookup"] + expected_ops
        if self.inline_update:
            self.flip, self.overview_calls = False, []
            self.process_once()
            check(len(self.overview_calls) == 1 and self.clones == [0, 0, 0], self.clones)
            check(self.rq(self.owner) == 8 and not self.rq(self.owner + 16))
            check(self.rd(self.scene + 80, 24) == struct.pack("<3Q", 8, self.vec, 0))
            check(self.rd(self.vec, 16) == struct.pack("<4i", *FULL))
            ops = ["backend=1"] + ops + ["len=0", "backend=0"]
        else:
            args = (1, 2) if self.by_value else (parent,)
            self.call(self.update_fn, (self.scene, *args, self.client, self.vec, 0))
            check(self.clones == ([0] if self.by_value else []), self.clones)
        check(self.ops == ops, self.ops)
        check(
            self.rq(self.manager) == 2 and self.rq(self.arc) == 1 and self.rq(self.container + 16) == 0
        )
        self.drops.finish([400])
        check(initial == expected_bytes, "first packed byte array")
        print("player: matched first 512 appends, lock, array replacement and attachment")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Run all original checks (default)")
    parser.add_argument("--player", type=Path, help="Also compare an optimized unstripped Linux player")
    parser.add_argument("--borrowed", type=Path, help="Check a pre-fix player with borrowed Control")
    parser.add_argument(
        "--previous",
        type=Path,
        help="Check the prior player for copied rectangles, reordered calls, borrowed mask and slice access",
    )
    parser.add_argument(
        "--cross", action="store_true", help="Verify drawer and vector owners on all platforms"
    )
    args = parser.parse_args()
    if args.cross:
        original_sites()
    first = cold()
    originals = [case(flip, True) for flip in (False, True)]
    # Explicit synthetic absent-parent inputs, independent of the mirror flag.
    for flip in (False, True):
        absent = case(flip, False)
        check(absent.images == originals[int(flip)].images)
    for path, previous in ((args.previous, True), (args.borrowed, False), (args.player, False)):
        if path:
            m = Player(path, previous)
            for original in originals:
                m.run(original, previous)
            if not previous:
                if m.inline_update:
                    check(path == args.player, "borrowed control requires a standalone update")
                else:
                    check(m.by_value == (path == args.player), ("Control argument", path, m.by_value))
                m.cold_start(path, first)


if __name__ == "__main__":
    main()
