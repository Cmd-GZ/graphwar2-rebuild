#!/usr/bin/env python3
"""Check short-circuit order and opacity in the direct query and its Linux renderer."""

import argparse
import subprocess
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from crossarch_emu import A64, MAGIC
from function_data_oracle import ArmClient, Functions, X86Client
from function_draw_reveal import Pair, start_events
from linux_oracle import REF_DIR, SHA256, LinuxOracle, emu
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import ANDROID
from player_machine import DI, DX, IP, SI, SP, Machine, player_elf_machines, rustc_196
from windows_machine import WindowsMachine
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, arm64_const as a, x86_const as x

NAME = "get_function_fade_on_tick"
OWNER = ("graphwar_function_manager", "GraphwarFunctionData")
HIGH = 1 << 63
MASK = 2 * HIGH - 1
KEY = 210
PC = (x.UC_X86_REG_RIP, a.UC_ARM64_REG_PC)
RET = (x.UC_X86_REG_XMM0, a.UC_ARM64_REG_Q0)


def bodies(previous, players):
    for arm, v in enumerate([X86Client, ArmClient]):
        path = REF_DIR / ("steam/android-2.0.60/libgraphwarrust.so" if arm else "game/libgraphwarrust.so")
        assert sha256(path.read_bytes()).hexdigest() == (ANDROID if arm else SHA256)
        f = Functions(v())
        # Record control bytes from a genuine insert under the same fixed seed.
        f.e.wr(f.data + 32, pack("<2Q", 1234, 5678))
        f.update("set", KEY, "x")
        ctrl = f.e.rq(f.data)
        assert f.field(KEY) == ctrl - 112
        assert unpack("<5Q", f.e.rd(f.data + 8, 40)) == (3, 2, 1, 1234, 5678)
        assert f.e.rd(ctrl, (8 if arm else 16) + 4) == controls(arm)
        yield ("android" if arm else "linux", f.e, arm, 0x4886A4 if arm else 0x455A40, HIGH, False)
    win = WindowsMachine()
    yield ("windows", win, False, win.method(OWNER, NAME, 0xD8720), HIGH, False)
    for arch, m in images().items():
        name = "<graphwarrust::" + "::".join(OWNER) + ">::" + NAME
        yield ("mac-" + arch, MachMachine(m), arch == "arm64", m.one(name), MASK, False)
    for p, machine in player_elf_machines(previous, players).items():
        print(p.parent.name, sha256(p.read_bytes()).hexdigest(), "previous" if p in previous else "candidate")
        arm = machine == 183
        vm = A64(str(p)) if arm else Machine(p)
        sym = "<gw2_rebuild::" + "::".join(OWNER) + ">::" + NAME
        [pc] = [
            int(line.split(None, 2)[0], 16)
            for line in subprocess.check_output(["nm", "-C", "--defined-only", p], text=True).splitlines()
            if line.endswith(" t " + sym)
        ]
        yield (p.parent.name, vm, arm, pc, HIGH if rustc_196(p) else MASK, p in previous)


def controls(arm):
    return bytes([0x4F]) + b"\xff" * (7 if arm else 15) + bytes([0x4F]) + b"\xff" * 3


def check(label, m, arm, pc, none, old):
    data = m.alloc(48)
    ctrl = m.alloc(120 * 4 + 20) + 120 * 4
    ptr = m.alloc(16 * 1801)
    row = ctrl - 112
    m.wr(data, pack("<6Q", ctrl, 3, 2, 1, 1234, 5678))
    m.wr(ctrl, controls(arm))
    m.wr(row - 8, pack("<Q", KEY))
    # Empty MathFunction, absent text fields, and update_tick. Only active & points vary.
    m.wr(row, pack("<14Q", 0, 8, 0, none, 0, 0, none, 0, 0, none, 0, 0, 1, 0))
    names = {72: "P", 88: "L", 104: "A", 108: "T"}
    reads = []
    sites = {}

    def record(uc, op, addr, width, v, _):
        offset = addr - row
        code = names[offset]
        assert width == (8 if offset < 104 else 4), (label, offset, width)
        site = uc.reg_read(PC[arm])
        assert sites.setdefault(code, site) == site
        reads.append(code)

    def write(*_):
        raise AssertionError("unexpected mutation of row")

    m.uc.hook_add(UC_HOOK_MEM_READ, record, begin=row, end=ctrl - 1)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=row - 8, end=ctrl - 1)
    m.uc.ctl_flush_tb()

    def invoke(key, tick):
        reads.clear()
        if isinstance(m, A64):
            m.call(pc, (data, key, tick))
            assert m.uc.reg_read(PC[arm]) == MAGIC
        else:
            m.invoke(pc, data, key, tick)
        return m.uc.reg_read(RET[arm]) & MASK, "".join(reads)

    one = unpack("<Q", pack("<d", 1.0))[0]
    assert invoke(211, 167) == (one, "")
    result = [one]
    observations = []
    count = 1
    maximum = (1 << 32) - 1
    samples = [(None, None), (None, 214), (100, None), (100, 0), (100, 214)]
    samples += [(100, n) for n in (1, 29, 30, 31, 1799, 1800, 1801)]
    samples += [(t, 214) for t in (0, maximum - 67, maximum - 1, maximum)]
    for active, length in samples:
        m.wr(row + 72, pack("<3Q", none if length is None else length, ptr, length or 0))
        m.wr(row + 104, pack("<2I", int(active is not None), active or 0))
        modes = []
        start = active or 0
        end = start + (length or 0) // 30
        ticks = {0, 99, 100, 101, 107, 108, 166, 167, 168, maximum}
        ticks.update(
            (v & maximum)
            for v in (
                start - 1,
                start,
                start + 1,
                end,
                end + 1,
                end + 59,
                end + 60,
                end + 61,
            )
        )
        for t in sorted(ticks):
            bits, fields = invoke(KEY, t)
            fade = (
                1.0
                if active is None or length is None
                else max(0.0, 1.0 - max(t - active - length // 30, 0) / 60.0)
            )
            assert bits == unpack("<Q", pack("<d", fade))[0], (label, active, length, t, hex(bits))
            if old:
                want = "P" if length is None else "PA"
            else:
                want = "A" if active is None else "AP"
            if active is not None and length is not None:
                want += "TL" if t > active else "T"
            assert fields == want, (label, active, length, t, fields, want)
            if fields not in modes:
                modes.append(fields)
            result.append(bits)
            count += 1
        observations.append("/".join(modes))
    assert count == len(result) == 231
    assert set(sites) == set("APTL")
    print(
        f"{label:<11} {pc:#x} {count} ",
        " ".join(observations),
        " ".join(f"{k}={sites[k]:#x}" for k in sorted(sites)),
        flush=True,
    )
    return result


def observe(r, previous):
    """Count only accesses between entry and verified return to this caller."""
    m = r.m
    pc = 0x455A40 if r.original else m.pick("::GraphwarFunctionData>::get_function_fade_on_tick")
    [item] = LinuxOracle.buckets(m, m.functions + 24, 120)
    assert (m.u32(item), m.rq(item + 96), m.u32(item + 116)) == (210, 214, 100)
    rows = []
    active = []

    def entry(u, *_):
        ret = m.rq(u.reg_read(SP))
        if r.original:
            assert ret == 0x4B69FE + 6
        assert not active and m.rd(ret - 6, 2) == b"\xff\x15"
        disp = int.from_bytes(m.rd(ret - 4, 4), "little", signed=True)
        assert m.rq(ret + disp) == pc
        if not rows:
            m.uc.hook_add(UC_HOOK_CODE, done, begin=ret, end=ret)
        active.append(ret)
        assert (u.reg_read(DI), u.reg_read(SI) & 0xFFFFFFFF) == (m.functions + 24, 210)
        assert m.u32(m.functions + 16) == 1
        rows.append([u.reg_read(DX) & 0xFFFFFFFF, ret, ""])

    def done(u, site, *args):
        assert active.pop() == site

    def field(u, op, addr, width, value, _):
        site = u.reg_read(IP)
        if active:
            assert pc <= site < pc + 0x180
            assert m.u32(m.functions + 16) == 1
            fields = {(72, 8): "P", (88, 8): "L", (104, 4): "A", (108, 4): "T"}
            rows[-1][2] += fields[addr - item - 8, width]

    m.uc.hook_add(UC_HOOK_CODE, entry, begin=pc, end=pc)
    m.uc.hook_add(UC_HOOK_MEM_READ, field, begin=item + 8, end=item + 119)
    m.uc.ctl_flush_tb()

    def validate():
        assert not active
        [ret] = set(r[1] for r in rows)
        expected = "PATL" if previous and not r.original else "APTL"
        assert rows == [[i, ret, expected] for i in range(101, 168)], rows[:3]
        print(f"draw entry={m.entry:#x} site={ret - 6:#x} fade={pc:#x} loads={expected} calls={len(rows)}")

    return validate


def run(path, old):
    pair = Pair(path, frozen=False, previous=False)
    pair.feed(96, start_events("NormalFunction", "0", -1.0, 0.0, 1.0))
    checks = [observe(r, old) for r in pair.runners]
    for t in range(99, 170):
        pair.draw(t)
    for validate in checks:
        validate()
    assert (pair.frames, pair.points, pair.freed) == (71, 214, 1)
    print("ticks", pair.frames, "appends", pair.points, "freed", pair.freed, "digest", pair.trace.hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--draw", action="store_true", help="also trace every Linux x86-64 player in the draw loop"
    )
    for tag in ("previous", "player"):
        parser.add_argument("--" + tag, type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    baseline = None
    samples = 0
    for item in bodies(args.previous, args.player):
        result = check(*item)
        if baseline is None:
            baseline = result
        assert baseline == result
        samples += 1
    assert samples == 5 + len(args.previous) + len(args.player)
    print(samples, "images,", len(baseline), "results per image, all f64 bits agree")
    if args.draw:
        emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
        paths = [p for p, arch in player_elf_machines(args.previous, args.player).items() if arch == 62]
        if not paths:
            parser.error("--draw requires a Linux x86-64 player library")
        for path in paths:
            run(path, path in args.previous)


if __name__ == "__main__":
    main()
