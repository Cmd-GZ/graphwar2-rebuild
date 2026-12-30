#!/usr/bin/env python3
"""Check crater order, collision reads and the boundary between the mask and texture.

The guest uses a private mask with a fresh unlocked mutex. The fast path compares
all five 2.0.60 images and optional rebuilds. With --uploads, also compare Linux
updates at the ImageTexture call. Supply Godot handles, not engine or GPU output.
"""

import argparse
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_MEM_READ
from unicorn.x86_const import UC_X86_REG_R14 as R14, UC_X86_REG_RBX as BX

from linux_oracle import _require as check
from macos_machine import MachMachine, mac_imports
from module_container_oracle import A64, MAGIC
from obstacle_queue_oracle import FULL
import obstacle_queue_oracle as q
from obstacle_raster_pair import BLACK, WHITE, SIZE, Grid
from obstacle_raster_platforms import Raster, originals, player
from player_machine import SP, IP, player_elf_machines
from unicorn import arm64_const as arm
from windows_machine import WindowsMachine


EDGE = (40, -26.5, 0.0, 1.0)
SMALL = (41, 0.25, 0.0, 0.25)
OUTSIDE = (-50, 280, -10, 320)
EMPTY = bytes(2 * SIZE)
MANAGER = ("graphwar_obstacle_manager", "GraphwarObstacleManager")


def paint(grid, before, circle, fill):
    data, stop = grid.paint(before, *circle, fill)
    check(stop is None, stop)
    return bytes(data)


def samples(grid):
    a, b = (0.0, 0.0, 0.25), (0.0, 0.05, 0.25)
    c, d = (0.0, 0.0, 0.75), (1.5, 0.0, 0.75)
    raw = []
    for first, second in ((a, b), (b, a), (c, d)):
        raw.append(paint(grid, BLACK, first, 255))
        raw.append(paint(grid, raw[-1], second, 255))
    # Repeat both experiments with the room's normal crater radius.
    e, f = (0.0, 0.0, 0.5), (0.0, 0.05, 0.5)
    for first, second in ((e, f), (f, e)):
        raw.append(paint(grid, BLACK, first, 255))
        raw.append(paint(grid, raw[-1], second, 255))
    raw.append(paint(grid, raw[6], (1.0, 0.0, 0.5), 255))
    raw.append(paint(grid, WHITE, EDGE[1:], 0))
    return raw


def check_samples(raw):
    check([image[302505] for image in raw[:4]] == [156, 245, 229, 244])
    check(sum(a != b for a, b in zip(raw[1], raw[3])) == 8)
    check([image[301515] for image in raw[4:6]] == [246, 254])
    check([image[295491] for image in raw[6:10]] == [179, 192, 46, 193])
    check(sum(a != b for a, b in zip(raw[7], raw[9])) == 8)
    check((raw[6][301510], raw[10][301510], raw[10][300510]) == (242, 254, 255))
    edge = bytearray(WHITE)
    edge[280000:321000:1000] = bytes(41)
    check(raw[-1] == edge)
    digest = sha256(b"".join(raw)).hexdigest()
    check(digest == "320121ffa51fe5d29088948c7b4f126229c665a66bf800df10b6cdcfa2efe30e")
    print("twelve Linux masks", digest)


def collision(label, grid, pc, raw):
    """Supply the grid directly, recording the guest's actual load for each point."""
    vm = grid.m if isinstance(grid, Raster) else grid
    mgr, arc, xy = vm.alloc(128), vm.alloc(128), vm.alloc(16)
    mac = isinstance(vm, MachMachine)
    locks = {}
    if mac:
        mac_imports(vm, mutexes=locks)
    vm.wr(mgr + 24, pack("<Q", arc))
    vm.wr(arc, pack("<3Q", 1, 1, 0))
    vm.wr(arc + (32 if mac else 24), pack("<3Q", SIZE, grid.ptr, SIZE))
    reads = []

    def read(_uc, _op, addr, size, *_):
        reads.append((addr - grid.ptr, size))

    token = vm.uc.hook_add(
        UC_HOOK_MEM_READ, read, begin=grid.ptr, end=grid.ptr + SIZE - 1
    )

    def probe(point, index, expected):
        vm.wr(xy, pack("<2d", *point))
        reads.clear()
        if isinstance(vm, A64):
            vm.call(pc, (mgr, xy), max_steps=2000)
            check(vm.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC)
            value = vm.uc.reg_read(arm.UC_ARM64_REG_X0)
        else:
            value = vm.invoke(pc, mgr, xy)
            if isinstance(vm, WindowsMachine):
                value = value[0]
        check(
            reads == ([(index, 1)] if index is not None else []), (label, point, reads)
        )
        check(value & 255 == int(expected), (label, point, value))
        if mac:
            check(list(locks.values()) == [False])
        else:
            check(vm.rd(arc + 16, 4) == bytes(4), "mask still locked")

    tangent = (0.765625, 0.0625)
    for data, point, index, hit in (
        (raw[5], tangent, 301515, True),
        (raw[5], (0.765625, 0.0), 300515, False),
        (WHITE, tangent, 301515, False),
        (raw[10], (0.5, 0.0), 300510, False),
        (raw[10], (0.515625, 0.0625), 301510, True),
        (raw[-1], (-25.0, 0.0), 300000, True),
        (raw[-1], (-24.935, 0.0), 300001, False),
        (WHITE, (-26.5, 0.0), None, True),
    ):
        vm.wr(grid.ptr, data)
        probe(point, index, hit)
    for byte in range(256):
        vm.wr(grid.ptr + 301515, bytes([byte]))
        probe(tangent, 301515, byte != 255)
    vm.uc.hook_del(token)
    base = vm.pe.image_base if isinstance(vm, WindowsMachine) else 0
    print(
        f"{label} draw={grid.draw - base:#x} is_obstacle={pc - base:#x} 12 masks, 8 probes, 256 bytes"
    )


def compare(raw):
    for name, m, draw, index in originals():
        if isinstance(m, WindowsMachine):
            pc = m.method(MANAGER, "is_obstacle", 0x1038D0)
        elif isinstance(m, MachMachine):
            m = MachMachine(m.image, lse=True)
            pc = m.image.one(
                "<graphwarrust::graphwar_obstacle_manager::GraphwarObstacleManager>::is_obstacle"
            )
        else:
            check(name == "Android")
            pc = 0x425474
        grid = Raster(m, draw, index)
        local = samples(grid)
        check(local == raw, name)
        collision(name, grid, pc, local)


class Rectangles:
    """Exercise the optimized callback body and resize tail after binding the plane."""

    def __init__(self, grid):
        self.grid = g = grid
        self.event = g.alloc(72)
        self.scene = g.alloc(256)
        self.vec = g.alloc(128)
        g.wr(self.scene + 80, pack("<3Q", 8, self.vec, 0))

        def body(suffix):
            (start,) = {
                pc
                for pc, n in g.symbols
                if "::GraphwarPlane" in n and n.endswith(suffix)
            }
            end = min(pc for pc, _ in g.symbols if pc > start)
            code = []
            for i in Cs(CS_ARCH_X86, CS_MODE_64).disasm(
                g.rd(start, end - start), start
            ):
                code.append(i)
                if i.mnemonic == "ret":
                    break
            assert code[-1].mnemonic == "ret"
            return code

        def section(code, first, last):
            def addr(pattern):
                (ins,) = [i for i in code if (i.mnemonic, i.op_str) == ("mov", pattern)]
                return ins

            a, b = addr(first), addr(last)
            assert a.address < b.address
            return a.address, b.address + b.size

        self.append = section(
            body("::ready::{closure#0}"),
            "rax, qword ptr [r14]",
            "qword ptr [r15 + 0x60], r14",
        )
        self.resize = section(
            body(">::on_resized"),
            "qword ptr [rbx + 0x60], 0",
            "qword ptr [rbx + 0x60], 1",
        )
        self.clear = section(
            body("::ready::{closure#2}"),
            "qword ptr [r14 + 0x60], 0",
            "qword ptr [r14 + 0x60], 1",
        )
        print(
            "append, resize, clear",
            [(hex(a), hex(b)) for a, b in (self.append, self.resize, self.clear)],
        )

    def apply(self, event):
        g = self.grid
        sp = g.STACK_BASE + g.STACK_SIZE - 0x3000
        g.uc.reg_write(SP, sp)
        g.wr(sp + 16, pack("<Q", self.scene))
        if event == "resize":
            pc, end = self.resize
            g.uc.reg_write(BX, self.scene)
        elif event == "clear":
            pc, end = self.clear
            g.uc.reg_write(R14, self.scene)
        else:
            pc, end = self.append
            g.wr(self.event, pack("<Q3d", (1 << 63) | event[0], *event[1:]))
            g.uc.reg_write(R14, self.event)

        calls = []
        host = g.host

        def observe(uc, name):
            if name == "ceil":
                calls.append(
                    unpack("<d", pack("<Q", uc.reg_read(q.X0) & ((1 << 64) - 1)))[0]
                )
            return host(uc, name)

        g.host = observe
        try:
            g.uc.emu_start(pc, end, count=2000)
        finally:
            g.host = host
        check(calls == ([event[3]] if isinstance(event, tuple) else []), (event, calls))
        assert g.uc.reg_read(IP) == end
        cap, ptr, n = unpack("<3Q", g.rd(self.scene + 80, 24))
        assert (cap, ptr) == (8, self.vec) and n <= 8
        return [unpack("<4i", g.rd(ptr + i * 16, 16)) for i in range(n)]

    def flush(self):
        self.grid.wr(self.scene + 96, bytes(8))


@dataclass
class Frame:
    rectangles: list
    queue_bytes: bytes
    ops: list
    mask: bytes
    seen: list
    images: list
    flip: bool = False


def capture(m, rect, pixels):
    check(m.rects() == [rect])
    m.rectangles = [rect]
    m.mask = bytes(m.rd(m.cells, SIZE))
    m.queue_bytes = bytes(m.rd(m.rq(m.scene + 88), 16))
    check(m.queue_bytes == pack("<4i", *rect))
    m.expect = bytearray(m.rd(m.pixels, 2 * SIZE))
    m.ops, m.seen, m.images = [], [], []
    m.xmm_set(0, 0.016)
    m.invoke_sparse(q.PROCESS, m.scene, timeout_us=180_000_000)
    m.drops.finish([402])
    check(m.ops == ["backend=1", *q.BLOCK, "len=0", "backend=0"], m.ops)
    check(m.seen == [0] and not m.rects())
    check(m.images == [pixels])
    print(
        "original",
        rect,
        "writes",
        len(m.writes),
        "alpha=255",
        pixels[1::2].count(255),
        sha256(pixels).hexdigest(),
    )
    return Frame(
        m.rectangles,
        m.queue_bytes,
        m.ops.copy(),
        m.mask,
        m.seen.copy(),
        m.images.copy(),
    )


def edge_frames(mask):
    m = q.start(False)
    m.flip = False
    m.bound = True
    q.instrument(m)
    m.wr(m.cells, WHITE)
    m.wr(m.pixels, EMPTY)
    q.edit(m, [EDGE])
    q.observe(m)
    hot = capture(m, OUTSIDE, EMPTY)
    m.size_reads = []
    m.invoke(0x4BDDB0, m.scene)
    pixels = bytearray(EMPTY)
    pixels[1::2] = bytes(255 - x for x in mask)
    full = capture(m, FULL, bytes(pixels))
    q.edit(m, [(39, 0.0, 0.0, 0.0), EDGE])
    check(m.rects() == [FULL, OUTSIDE])
    check(bytes(m.rd(m.cells, SIZE)) == hot.mask == full.mask == mask)
    q.edit(m, [SMALL])
    check(m.rects() == [FULL, OUTSIDE, (485, 280, 525, 320)])
    return hot, full


def run_frames(path, g, mask, hot, full):
    rects = Rectangles(g)

    def local(frame, event):
        batch = rects.apply(event)
        queue = b"".join(pack("<4i", *r) for r in batch)
        check(batch == frame.rectangles and queue == frame.queue_bytes)
        check(mask == frame.mask)
        return replace(frame, rectangles=batch, queue_bytes=queue, mask=mask)

    hot = local(hot, EDGE)
    p = q.Player(path, False)
    p.run(hot, False, pixels=EMPTY)
    rects.flush()
    full = local(full, "resize")
    p.run(full, False, pixels=p.rd(p.pixels, 2 * SIZE))
    rects.flush()
    check(rects.apply(EDGE) == [OUTSIDE])
    check(rects.apply("clear") == [FULL])
    check(rects.apply(EDGE) == [FULL, OUTSIDE])
    check(rects.apply(SMALL) == [FULL, OUTSIDE, (485, 280, 525, 320)])
    check(p.images[-1][1::2] == bytes(255 - x for x in mask))


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument(
        "--uploads", action="store_true", help="Also run the Linux texture updates."
    )
    p.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="Unstripped Linux player",
    )
    p.add_argument(
        "--other-player",
        type=Path,
        action="append",
        default=[],
        help="Unstripped Android or Windows player",
    )
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    ref = Grid(None)
    raw = samples(ref)
    check_samples(raw)
    collision("Linux", ref, 0x3F15B0, raw)
    compare(raw)
    if args.uploads:
        frames = edge_frames(raw[-1])
    else:
        print("Linux texture checks not selected")
    seen = set()
    if args.player:
        check(set(player_elf_machines(args.player).values()) == {62})
    for path in args.player:
        digest = sha256(path.read_bytes()).hexdigest()
        check(digest not in seen, "duplicate Linux library")
        seen.add(digest)
        grid = Grid(path)
        local = samples(grid)
        check(local == raw, path)
        collision(
            "Linux player",
            grid,
            grid.pick("::GraphwarObstacleManager>::is_obstacle"),
            local,
        )
        if args.uploads:
            run_frames(path, grid, local[-1], *frames)
    for path in args.other_player:
        grid, pc = player(path, seen, with_query=True)
        local = samples(grid)
        check(local == raw, path)
        collision(str(path), grid, pc, local)


if __name__ == "__main__":
    main()
