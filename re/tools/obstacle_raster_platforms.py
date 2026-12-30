#!/usr/bin/env python3
"""Check the same masks and partial-row writes on four additional original images.

The original Windows and macOS instructions run without import substitutions.
Supply floor/ceil and memory services to the MinGW player only. Keep the host
comparison with the pinned Windows DLL separate from these emulated calls.
"""

import argparse
import gc
from hashlib import sha256
import math
from pathlib import Path
from struct import pack, unpack
import subprocess

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86

from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import A64, AndroidOracle, MAGIC
from obstacle_raster_pair import End, Grid, SIZE, full, short
from player_machine import player_elf_machines
from windows_machine import WindowsMachine
from windows_pe_check import load_dll, ORIGINAL_SHA256

OWNER = ("graphwar_obstacle_manager", "GraphwarObstacleData")


def originals():
    yield "Android", AndroidOracle(), 0x4251E0, 0x836E14
    win = WindowsMachine()
    yield (
        "Windows",
        win,
        win.method(OWNER, "draw_circle", 0x103320),
        win.pe.image_base + 0x135F7BE,
    )
    mac = images()
    assert sorted(s.arch for s in mac.values()) == ["arm64", "x86_64"]
    for s in mac.values():
        draw = s.one(
            "<graphwarrust::graphwar_obstacle_manager::GraphwarObstacleData>::draw_circle"
        )
        yield (
            "macOS " + s.arch,
            MachMachine(s),
            draw,
            {"x86_64": 0x5B1CC0, "arm64": 0x4E2B58}[s.arch],
        )


class Raster:
    source = b"src/graphwar_obstacle_manager.rs"

    def __init__(self, m, draw, index, span=None):
        self.m = m
        self.draw = draw
        self.ptr = m.alloc(SIZE)
        if isinstance(m, A64):
            self.args = range(arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X0 + 4)
        elif isinstance(m, WindowsMachine):
            self.args = m.ARGS
        else:
            self.args = m.args
        m.uc.hook_add(UC_HOOK_CODE, self.stop, "index", begin=index, end=index)
        if span:
            m.uc.hook_add(UC_HOOK_CODE, self.stop, "span", begin=span, end=span)

    def stop(self, uc, pc, size, kind):
        # Collect panic arguments without unwinding across a foreign stack.
        count = 3 if kind == "index" else 4
        *pos, p = (uc.reg_read(reg) for reg in self.args[:count])
        ptr, n, line, column = unpack("<QQII", self.m.rd(p, 24))
        assert 0 < n < 256 and line and column
        path = bytes(self.m.rd(ptr, n))
        assert path == self.source, (path, self.source, line, column)
        raise End(kind, tuple(pos), (line, column))

    def paint(self, before, x, y, r, fill):
        m = self.m
        m.wr(self.ptr, before)
        args = (self.ptr, len(before), fill)
        vals = (x, y, r)
        error = None
        try:
            if isinstance(m, A64):
                m.call(self.draw, args, vals, max_steps=1_000_000)
                assert m.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC
            else:
                if isinstance(m, WindowsMachine):
                    # Pointer and length use the first two Windows argument slots.
                    args = args[:2]
                    vals = vals[:2]
                    base = x86.UC_X86_REG_XMM2
                    m.wr(m.SP + 0x28, pack("<dQ", r, fill))
                else:
                    base = arm.UC_ARM64_REG_D0 if m.arm else x86.UC_X86_REG_XMM0
                for i, value in enumerate(vals):
                    m.uc.reg_write(base + i, unpack("<Q", pack("<d", value))[0])
                m.invoke(self.draw, *args)
        except End as e:
            error = e.args
        return m.rd(self.ptr, len(before)), error


def windows_player(path):
    class Player(WindowsMachine):
        @staticmethod
        def specimen():
            return load_dll(path, expect_sha=False)

    m = Player()
    m.memory_imports()

    def shim(fn):
        def call(*_):
            reg = x86.UC_X86_REG_XMM0
            bits = m.uc.reg_read(reg) & ((1 << 64) - 1)
            value = unpack("<d", pack("<Q", bits))[0]
            assert math.isfinite(value) and value >= 0
            m.uc.reg_write(reg, unpack("<Q", pack("<d", fn(value)))[0])

        return call

    for _, name, slot in m.pe.imports():
        if name in ("floor", "ceil"):
            addr = m.alloc(16)
            m.wq(m.pe.image_base + slot, addr)
            m.hook(addr, shim(getattr(math, name)))
    return m, m.pe.data


def player(path, seen, *, with_query=False):
    with path.open("rb") as src:
        win = src.read(2) == b"MZ"
    if win:
        m, data = windows_player(path)
    else:
        assert player_elf_machines([path])[path] == 183, (
            "expected Android arm64 or Windows x64"
        )
        m = A64(path)
        data = m.data
    digest = sha256(data).hexdigest()
    assert digest not in seen, "duplicate or original player argument"
    seen.add(digest)
    raw = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
    assert path.read_bytes() == data
    symbols = [
        (int(row[0], 16), row[2])
        for line in raw.splitlines()
        if len(row := line.split(maxsplit=2)) == 3 and row[1] in ("t", "T")
    ]

    def one(suffix):
        (addr,) = {pc for pc, sym in symbols if sym.endswith(suffix)}
        return addr

    print("Windows" if win else "Android", digest)
    raster = Raster(
        m,
        one(
            (
                "::GraphwarObstacleData>::draw_circle",
                "::GraphwarObstacleData::draw_circle",
            )
        ),
        one("core::panicking::panic_bounds_check"),
        one("core::slice::index::slice_index_fail"),
    )
    if win:
        # rustc uses the build host's separator, even for the same target.
        # Determine it from independent modules, never from the failing location.
        sep, = (
            s for s in (b"/", b"\\")
            if all(b"src" + s + module in data
                   for module in (b"graphwar_plane.rs", b"graphwar_shot_calculator.rs"))
        )
        raster.source = b"src" + sep + b"graphwar_obstacle_manager.rs"
        print("expected player source", raster.source)
    if with_query:
        return raster, one(
            ("::GraphwarObstacleManager>::is_obstacle", "::GraphwarObstacleManager::is_obstacle")
        )
    return raster


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", required=True)
    p.add_argument("--previous", type=Path, action="append", default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    ref = Grid(None)
    for name, machine, draw, index in originals():
        image = Raster(machine, draw, index)
        assert full(ref, image) == 50
        assert short(ref, image, False, original=True) == (20, 0)
        print(
            name,
            hex(draw),
            "matched 50 full masks and 20 partial rows including source locations",
        )
        del image, machine
        gc.collect()
    seen = {ORIGINAL_SHA256}
    for previous, paths in [(False, args.player), (True, args.previous)]:
        for path in paths:
            image = player(path, seen)
            assert full(ref, image) == 50
            n, drift = short(ref, image, previous)
            print(
                hex(image.draw),
                "matched 50 full masks, short rows",
                n,
                "differ",
                drift,
                "previous",
                previous,
            )
            del image
            gc.collect()


if __name__ == "__main__":
    main()
