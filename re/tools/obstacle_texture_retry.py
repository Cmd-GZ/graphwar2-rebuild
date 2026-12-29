#!/usr/bin/env python3
"""Check four consecutive ObstacleDrawer updates in each x86-64 ELF.

The original uses a real manager lookup, the player uses Player.lookup.
When update is inlined, run one rectangle per GraphwarPlane::process call.
Only the previous standalone player returned the upload flag in AL.
Godot, reference-release results and a 256-byte mask are controlled. The last
case forcibly clears a tag during lookup, without asserting engine reachability.
"""
import argparse
import struct
import subprocess
from pathlib import Path

from unicorn import UC_HOOK_MEM_READ
import linux_oracle as linux
import obstacle_queue_oracle as q
from obstacle_queue_oracle import DI, SI, DX, R8, R9, IP, check, Lifetime

STEPS = ("missing", "retry", "warm", "lost")
MASK = bytes(range(256))
LA8 = b"".join(bytes((0, 255 - n)) for n in MASK)
RECT = (2, 0, 4, 0)


def state(m):
    return m.rq(m.manager + 16), m.rq(m.arc), m.rq(m.arc + 16)


def unref(m, u):
    obj = m.rq(u.reg_read(DI))
    m.ops.append(("unref", obj, *state(m)))
    return 0  # Godot retains another reference. No actual object destruction.


def inject_missing_tag(m):
    if m.step == "lost":
        check(m.rq(m.scene) == 1 and state(m) == (0, 1, 0))
        m.wq(m.scene, 0)


def watch_tag(m):
    def read(u, access, addr, width, value, _):
        if m.step in ("warm", "lost") and m.rq(m.manager + 16):
            check(state(m) == (1, 1, 0))
            m.rechecks.append((u.reg_read(IP), m.rq(addr)))
            m.ops.append("recheck")
    m.uc.hook_add(UC_HOOK_MEM_READ, read, begin=m.scene, end=m.scene)


def finish(m, player):
    n = STEPS.index(m.step)
    m.drops.finish(([400], [402], [406], [])[n])
    check(state(m) == (0, 1, 0) and m.rq(m.manager) == 2 and not m.rq(m.container + 16))
    check(m.rd(m.cells, 256) == MASK)
    tex, sprite = m.rq(m.scene), m.rq(m.scene + 24)
    check((tex, sprite) == [(0, 0), (1, 1), (1, 1), (0, 1)][n], (tex, sprite))
    if tex:
        check(m.rd(m.scene + 8, 16) == struct.pack("<2Q", 101, 102))
    if sprite:
        check(m.rd(m.scene + 32, 16) == struct.pack("<2Q", 201, 202))
    image = 402 if not n else 404
    check(m.rd(m.scene + 64, 16) == struct.pack("<2Q", image, image + 1))
    if player and m.update_fn is None:
        # Plane clones the Control for the queue and the rectangle before drawer entry.
        check(m.clones == ([0, 0, 1] if n < 2 else [0, 0]), m.clones)
    else:
        check(m.clones == ([0] if n < 2 else []), m.clones)
    check(m.initial == (LA8 if n < 2 else b""), len(m.initial))
    check(m.indices == ([5, 7, 9] if n == 2 else []), m.indices)
    if player:
        check(m.writes == m.indices, m.writes)
    pixels = bytes(m.rd(m.pixels, 512))
    expected = bytearray(512)
    if n >= 2:
        expected[5:10:2] = bytes((253, 252, 251))
    check(pixels == expected)
    check([tag for _, tag in m.rechecks] == ([int(n == 2)] if n >= 2 else []), m.rechecks)
    if m.rechecks and not player:
        check(m.rechecks[0][0] == 0x3EE318)
    return list(m.ops), bytes(m.initial), pixels, image, tex, sprite


def original():
    linux.emu.SO = str(linux.REF_DIR / "game/libgraphwarrust.so")
    m = Lifetime()
    print("linux", linux.SHA256)
    q.observe(m)
    m.scene = m.drawer
    watch_tag(m)
    def get_size(u):
        m.dims = q.DIMS[m.size_reads]
        m.get_size(u)

    m.hook(m.rq(0x9BB000), get_size)
    m.hook(m.rq(0x9BA8B8), lambda u: unref(m, u))
    m.trace(0x46BD00, lambda *_: m.ops.append("lookup"))
    m.trace(0x46BD00, lambda *_: inject_missing_tag(m))
    m.trace(0x4066C0, lambda u, _: m.clones.append(0)
            if m.rd(u.reg_read(SI), u.reg_read(DX)) == b"clone" else None)
    for site, name in [(0x3EE79E, "new"), (0x3EE7BA, "replace"), (0x3EE845, "image"),
                       (0x3EE3CA, "image"), (0x420940, "sprite"), (0x40B060, "set_texture"),
                       (0x40B540, "upload"), (m.rq(0x9BB260), "child"),
                       (m.rq(0x9BB000), "size"), (m.rq(0x9BB230), "position"),
                       (m.rq(0x9BB238), "scale")]:
        m.trace(site, lambda u, pc, name=name: m.ops.append(name))

    def texture(u):
        check(m.rd(u.reg_read(R8), u.reg_read(R9)) == b"create_from_image")
        check(m.row["uploaded"] == m.image_id == m.rq(m.drawer + 64))
        m.ops.append("texture")
        if m.step == "missing":
            m.wr(u.reg_read(DI), struct.pack("<3Q", 0, 0x888, 0x999))
        else:
            m.texture(u)

    m.hook(0x40A970, texture)
    rows = []
    for n, m.step in enumerate(STEPS):
        m.ops, m.rechecks, m.clones = [], [], []
        row = m.full(n < 2, False)
        # Even with opposite results each pair leaves the same register value.
        rax = m.uc.reg_read(q.AX)
        check(rax == (m.manager if n < 2 else 0), (m.step, hex(rax)))
        if n >= 2:
            w, h = q.DIMS[0]
            k = q.DIMS[1][0] / 1000
            check(row["transform"] == [[q.f32(w / 2), q.f32(h / 2)], [q.f32(k), q.f32(-k)]])
        if n == 2:
            check(row["uploaded"] == 406)
        dropped = [event[1:] for event in m.ops if isinstance(event, tuple)]
        check(dropped == [[(400, 1, 1, 0)], [(402, 1, 1, 0)], [(406, 1, 2, 1)], []][n])
        rows.append(finish(m, False))
        print("Linux", m.step, "RAX", hex(rax), m.ops, "recheck", [(hex(pc), t) for pc, t in m.rechecks])
    return rows


class RetryPlayer(q.Player):
    def __init__(self, path):
        super().__init__(path, False)
        self.flip = False
        self.cold_mode = self.update_fn is not None  # Direct calls bypass queue instrumentation.
        self.wr(self.scene, bytes(64) + struct.pack("<2Q", 400, 401))
        self.wr(self.arc + 24, struct.pack("<3Q", 256, self.cells, 256))
        self.wr(self.cells, MASK)
        self.wr(self.vec, struct.pack("<4i", *RECT))
        self.image_id = 400
        watch_tag(self)
        temp = self.alloc(256)

        def copy(u):
            check((u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)) == (temp, self.cells, 256))
            check(state(self) == (1, 1, 1))
            self.wr(temp, self.rd(self.cells, 256))
            return temp

        def alloc(u):
            check((u.reg_read(DI), u.reg_read(SI)) == (256, 1))
            return temp

        def free(u):
            check((u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)) == (temp, 256, 1))
            check(self.initial == LA8 and state(self) == (1, 1, 0))

        records = subprocess.check_output(["readelf", "-rW", path], text=True).splitlines()
        # The video build has a second memcpy import through the PLT.
        (slot,) = [
            int(line.split()[0], 16)
            for line in records
            if " memcpy@" in line and " R_X86_64_GLOB_DAT " in line
        ]
        stub = self.alloc(8)
        self.wq(slot, stub)
        self.hooks[stub] = copy
        for name, fn in [("no_alloc_shim_is_unstable_v2", lambda _: 0),
                         ("alloc", alloc), ("dealloc", free)]:
            self.hooks[self.runtime["__rustc::__rust_" + name]] = fn

        def new(u):
            self.ops.append("new")
            self.wr(u.reg_read(DI), struct.pack("<2Q", 17, 0))

        def replace(u):
            check(u.reg_read(DI) == self.scene + 48)
            self.ops.append("replace")

        def append(u):
            check(u.reg_read(DI) == self.scene + 48 and self.rq(self.scene + 48) == 17)
            tag, byte = self.rd(u.reg_read(SI), 2)
            check(tag == 0 and state(self) == (1, 1, 0))
            self.initial.append(byte)

        def texture(u):
            self.ops.append("texture")
            check(self.rq(u.reg_read(SI)) == self.image_id == self.rq(self.scene + 64))
            triple = (0, 0x888, 0x999) if self.step == "missing" else (1, 101, 102)
            self.wr(u.reg_read(DI), struct.pack("<3Q", *triple))

        def sprite(u):
            self.ops.append("sprite")
            u.reg_write(DX, 202)
            return 201

        def assign(u):
            check((u.reg_read(DI), u.reg_read(SI)) == (self.scene + 32, self.scene + 8))
            self.ops.append("set_texture")

        def convert(u):
            check(u.reg_read(SI) == self.scene + 32)
            self.wr(u.reg_read(DI), struct.pack("<3Q", 0, 201, 202))

        def child(u):
            parent = (1, 2) if self.update_fn is None else (10, 11)
            check(self.rd(u.reg_read(DI), 16) == struct.pack("<2Q", *parent))
            check(self.rq(u.reg_read(SI) + 8) == 201)
            self.ops.append("child")

        for name, fn in [("ffi_default", new), ("ffi_destroy", replace), ("op_push_back", append)]:
            self.install(fn, "<u8 as ", "::PackedElement>::" + name)
        self.install(lambda u: unref(self, u), "::RefCounted>::unreference")
        self.install(texture, "::ImageTexture>::create_from_image::<")
        self.install(sprite, "::construct_engine_object::<", "::Sprite2D>")
        self.install(assign, "::Sprite2D>::set_texture::<", "::ImageTexture>")
        self.install(convert, "<&godot_core::obj::gd::Gd<", "::Sprite2D> as ", "::Node>>>::into_arg")
        self.install(child, "::Node>::add_child_full")

    def lookup(self, u):
        ptr = super().lookup(u)
        inject_missing_tag(self)
        return ptr

    def image(self, u):
        check([u.reg_read(r) for r in (SI, DX, q.CX, R8, R9)] == [1000, 600, 0, 1, self.scene + 48])
        self.ops.append("image")
        self.image_id += 2
        self.wr(u.reg_read(DI), struct.pack("<3Q", 1, self.image_id, self.image_id + 1))

    def upload(self, u):
        check(self.rq(u.reg_read(DI)) == 101 and self.rq(u.reg_read(SI)) == 406)
        self.ops.append("upload")

    def record(self, ptr, mirror):
        # Player.enter has already checked the inlined drawer, parent and backend.
        check(ptr == self.vec and not (mirror & 1) and self.rq(self.scene + 96) == 1)
        check(self.ops == ["backend=1"] and self.clones == [0, 0], (self.ops, self.clones))
        self.seen.append(ptr - self.vec)

    def inline_frame(self):
        self.overview_calls, self.seen = [], []
        self.wr(self.scene + 80, struct.pack("<3Q", 8, self.vec, 1))
        self.process_once()
        check(len(self.overview_calls) == 1 and self.seen == [0], (self.overview_calls, self.seen))
        check(self.rect_reads == ([0, 4, 8, 12] if self.step == "warm" else []), self.rect_reads)
        check(self.rd(self.scene + 80, 24) == struct.pack("<3Q", 8, self.vec, 0))
        check(self.rd(self.vec, 16) == struct.pack("<4i", *RECT))
        check(self.rq(self.owner) == 8 and not self.rq(self.owner + 16))
        check(self.ops[:1] == ["backend=1"] and self.ops[-2:] == ["len=0", "backend=0"], self.ops)
        self.ops = self.ops[1:-2]

    def compare(self, rows, previous=False):
        check(not previous or self.update_fn is not None, "previous needs a standalone update")
        observed = []
        for n, self.step in enumerate(STEPS):
            self.ops, self.rechecks, self.clones = [], [], []
            self.initial, self.indices, self.writes, self.size_reads = bytearray(), [], [], []
            if self.update_fn is None:
                self.inline_frame()
                status = "inline (no update AL)"
            else:
                ax, _ = self.call(self.update_fn, (self.scene, 10, 11, self.client, self.vec, 0))
                observed.append(ax & 255)
                status = f"RAX {ax:#x}"
            result = finish(self, True)
            check(result == rows[n], (self.step, self.ops, rows[n][0]))
            print("previous" if previous else "player", self.step, "matched", status, "image/texture/sprite",
                  result[-3:], "recheck", [(hex(pc), t) for pc, t in self.rechecks])

        # Register residue can differ between compilers. Only the historical
        # control should reproduce a success bit across all four calls.
        if self.update_fn is not None:
            matches = observed == [0, 1, 1, 0] if previous else any(x > 1 for x in observed)
            check(matches, ("update AL", observed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    image = parser.add_mutually_exclusive_group(required=True)
    image.add_argument("--player", type=Path)
    image.add_argument("--previous", type=Path, help="require the old standalone upload flag")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    reference = original()
    RetryPlayer(args.player or args.previous).compare(reference, args.previous is not None)
