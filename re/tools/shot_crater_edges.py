#!/usr/bin/env python3
"""Shoot across two tangent craters and isolate a one-byte change on the rim.

Use the room step and already adjusted constant functions. Supply a private
single-shooter board and the same Linux raster to each full shot solver.
Compare the emitted path and final grid, not the game UI or input correction.
"""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import iter_unpack, pack, unpack

from unicorn import UC_HOOK_MEM_READ
from unicorn.arm64_const import UC_ARM64_REG_PC as PC
from unicorn.x86_const import UC_X86_REG_RIP as IP, UC_X86_REG_RSP as SP

from crossarch_emu import MAGIC
from evolutionator_oracle import AndroidEvolutionator, Evolutionator
from linux_oracle import _require as check
from macos_symbols import images
from obstacle_edges import check_samples, paint, samples
from obstacle_raster_pair import Grid, SIZE
from player_machine import player_elf_machines
from shot_count_transfer import ArmSolver
from shot_player_oracle import Solver
from shot_state_oracle import Mac
from windows_shot_counts import Solver as Windows


# Height, one-byte intervention, number of retained points, final x bits, cell.
CASES = (
    (0.0, False, 167, 0x3FF8E66666666658, 300531),
    (0.0625, False, 55, 0x3FE033333333333B, 301510),
    (0.0625, True, 161, 0x3FF7FFFFFFFFFFF4, 301530),
)


def setup(m, raw, height, ode):
    header = 32 if isinstance(m, Mac) else 24
    arcs = [m.alloc(header + n) for n in (24, 48, 96, 96, 48, 48)]
    for base in arcs:
        m.wr(base, pack("<QQ", 4, 1))
    mask, pos, life, turn, fun, team = (base + header for base in arcs)
    m.wr(mask, m.vector(SIZE, raw))
    m.table(pos, [pack("<I4xddd", 101, 0.0, height, 0.45)])
    m.table(life, [pack("<II", 101, 1)])
    m.table(life + 48, [])
    m.wr(turn, m.ids([7]) + pack("<QII", 0, 1, 240))
    m.table(turn + 40, [pack("<I4x", 7) + m.ids([101]) + bytes(8)])
    m.wr(turn + 88, b"\1")
    # Keep empty vectors non-null across the compiler versions (shot_state_oracle).
    empty = b"".join(pack("<3Q", 0, a, 0) for a in (1, 1, 8))
    state = m.state(101, ((17, 0.0 if ode else height),))
    m.table(fun, [state[:32] + empty + bytes(16)])
    m.table(team, [pack("<II", 101, 0)])
    m.wr(m.obj + 24, pack("<d6Q4B4x", 0.01, *arcs, 1, ode, 1, 0))
    return m.rq(mask + 8)


def solve(m):
    if isinstance(m, Windows):
        # These paths exceed the one-million-instruction budget for short methods.
        m.wq(m.SP, m.END)
        m.uc.reg_write(SP, m.SP)
        for reg, val in zip(m.ARGS, (m.ret, m.obj + 24)):
            m.uc.reg_write(reg, val)
        m.uc.emu_start(m.solve, m.END, count=30_000_000)
        check(m.uc.reg_read(IP) == m.END)
    elif isinstance(m, Solver):
        m.invoke(m.solve, m.ret, m.obj + 24)
    else:
        m.calculate()
        if isinstance(m, ArmSolver):
            check(m.uc.reg_read(PC) == MAGIC)
    m.read_results(m.ret)


def run(m, raw, ode, case):
    height, whiten, n, end, cell = case
    grid = setup(m, raw, height, ode)
    if whiten:
        check(m.rd(grid + 301510, 1) == b"\xfe")
        m.wr(grid + 301510, b"\xff")
    reads = []

    def watch(_uc, _kind, a, w, *_):
        reads.append((a - grid, w))

    handle = m.uc.hook_add(UC_HOOK_MEM_READ, watch, begin=grid, end=grid + SIZE - 1)
    solve(m)
    m.uc.hook_del(handle)
    stop, path = m.events
    check(
        stop == ["obstacle", 101, n - 1, f"{end:016x}", pack(">d", height).hex()], stop
    )
    check(path[:3] == ["path", 101, n] and m.flips == [False], path)
    ptr = m.rq(m.rq(m.ret + 8) + 32 + 8)
    points = bytes(m.rd(ptr, n * 16))
    check(points[:16] == pack("<2d", 0.0, height))
    check(points[-16:] == pack("<Qd", end, height))
    expected = []
    for x, y in iter_unpack("<2d", points):
        check(y == height)
        expected.append(
            (int(1000.0 * x / 50.0 + 500) + 1000 * int(1000.0 * y / 50.0 + 300), 1)
        )
    # Later reads blend the crater made at the impact itself.
    check(
        reads[:n] == expected and expected[-1] == (cell, 1),
        (case, reads[:3], reads[n - 1 : n + 2]),
    )
    if whiten:
        check(expected[54] == (301510, 1))
    elif not height:
        check(expected[54] == (300510, 1))
    after = bytes(m.rd(grid, SIZE))
    check(raw[cell] != 255 and after[cell] == 255)
    return points, after, tuple(reads)


def verify(name, make, raw, reference=None):
    actual = [run(make(), raw, ode, case) for ode in range(2) for case in CASES]
    check(actual[:3] == actual[3:], (name, "modes"))
    check(actual[1][0] == actual[2][0][: 55 * 16], (name, "path prefix"))
    if reference is not None:
        check(actual == reference, (name, "different paths, mask reads or final grids"))
    print(
        name,
        "both modes",
        [
            (len(p) // 16, len(reads), sha256(p + after).hexdigest()[:16])
            for p, after, reads in actual[:3]
        ],
    )
    return actual


def replay_crater(raster, raw, record, case):
    """Compare all reads after impact with an independent direct draw_circle call."""
    _, whiten, n, _, _ = case
    path, after, reads = record
    before = bytearray(raw)
    if whiten:
        before[301510] = 255
    extra = []

    def watch(_uc, _kind, addr, width, *_):
        extra.append((addr - raster.ptr, width))

    hook = raster.uc.hook_add(
        UC_HOOK_MEM_READ, watch, begin=raster.ptr, end=raster.ptr + SIZE - 1
    )
    # samples() has already executed this rasterizer without a read hook.
    raster.uc.ctl_flush_tb()
    x, y = unpack("<2d", path[-16:])
    result = paint(raster, bytes(before), (x, y, 0.5), 255)
    raster.uc.hook_del(hook)
    check(result == after, (case, "different crater"))
    check(
        len(extra) == 58 and tuple(extra) == reads[n:],
        (case, "different blend reads", len(extra)),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    raster = Grid(None)
    base = samples(raster)
    check_samples(base)
    raw = base[10]
    reference = verify("Linux", Evolutionator, raw)
    for case, record in zip(CASES, reference[:3], strict=True):
        replay_crater(raster, raw, record, case)
    verify("Android", AndroidEvolutionator, raw, reference)
    verify("Windows", Windows, raw, reference)
    macs = images()
    check({m.arch for m in macs.values()} == {"x86_64", "arm64"})
    for m in macs.values():
        verify("macOS " + m.arch, lambda m=m: Mac(m), raw, reference)
    if args.player:
        for path, machine in player_elf_machines(args.player).items():
            cls = {62: Solver, 183: ArmSolver}[machine]
            verify(str(path), lambda cls=cls, path=path: cls(path), raw, reference)


if __name__ == "__main__":
    main()
