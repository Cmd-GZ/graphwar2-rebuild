#!/usr/bin/env python3
"""Attribute player and soldier cursor reads using synthetic, private tables.

Stop at Rust's bounds helper. These are not observations of reachable game states.
No attempt is made to run errors in a live client.
"""

from argparse import ArgumentParser
from struct import pack, unpack
from pathlib import Path
import subprocess
from hashlib import sha256


from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86
from crossarch_emu import A64
from linux_history_names import WIN24, WIN60, ANDROID, LINUX, pinned
from linux_oracle import LinuxOracle
from macos_history import load
from macos_closures import direct_calls
from macos_machine import MachMachine, mac_imports
from manager_callbacks import seed_map
from module_container_oracle import AndroidOracle
from player_machine import Machine, player_elf_machines
from turn_lists import TYPE, METHODS, vector
from turn_snapshot_words import Windows
from windows_machine import WindowsMachine
from windows_pe_check import load_dll

SITES = [(80, 75), (98, 73), (102, 79), (110, 75)]
SOURCE = b"src/graphwar_turn_manager.rs"
OWNER = ("graphwar_turn_manager", "GraphwarTurnData")
PLAYER = "gw2_rebuild::" + "::".join(OWNER)
HIGH = 0xBABC123400000001


def names(path, subject):
    symbols = [
        line.split(None, 2)
        for line in subprocess.check_output(
            ["nm", "-C", "--defined-only", path], text=True
        ).splitlines()
    ]

    def get(*values):
        [addr] = [int(addr, 16) for addr, _, s in symbols if s in values]
        return addr

    return [get(f"{subject}::{n}", f"<{subject}>::{n}") for n in METHODS], get(
        "core::panicking::panic_bounds_check"
    )


def specimens(paths):
    pinned(LINUX)
    linux = LinuxOracle()
    assert linux.rq(0x9BAC40) == 0x9254BF
    yield "Linux", linux, [0x4627C0, 0x4628D0], 0x9254BF
    pinned(ANDROID)
    methods, stop = names(ANDROID, TYPE)
    assert (methods, stop) == ([0x499C74, 0x499D7C], 0x836E14)
    yield "Android", AndroidOracle(), methods, stop
    for p, v, starts, stop in (
        (WIN24, "2.0.50", (0xF4050, 0xF4170), 0x181423460),
        (WIN60, "2.0.60", (0x4A350, 0x4A470), 0x18135F7BE),
    ):
        m = Windows(p)
        methods = [m.method(OWNER, n, a) for n, a in zip(METHODS, starts, strict=True)]
        assert any("panic_bounds_check" in s for s in m.text[stop])
        yield "Windows-" + v, m, methods, stop
    for v, arches in load()[0].items():
        for arch, image in arches.items():
            methods = [image.one(f"<{TYPE}>::{n}") for n in METHODS]
            (collector,) = (
                s
                for s in image.names
                if f"<{TYPE}>::{METHODS[0]}::{{closure#0}}" in s
                and "SpecFromIterNested" in s
            )
            assert (
                "Keys<u32, graphwarrust::graphwar_turn_manager::TurnHolder>"
                in collector
            )
            calls = [[a for _, a in direct_calls(image, pc)] for pc in methods]
            assert [len(c) for c in calls] == [5, 6] and calls[0][0] == image.one(
                collector
            )
            assert calls[0][-3:] == calls[1][-3:]
            m = MachMachine(image)
            mac_imports(m)
            yield v + "-" + arch, m, methods, calls[0][-3]
    seen = set()
    for p in paths:
        digest = sha256(p.read_bytes()).hexdigest()
        assert digest not in seen, "duplicate player image"
        seen.add(digest)
        methods, stop = names(p, PLAYER)
        if p.suffix.lower() == ".dll":
            pe = load_dll(p, expect_sha=False)

            class Win(WindowsMachine):
                def specimen(self):
                    return pe

            m = Win()
            m.memory_imports()
        else:
            arch = player_elf_machines([p])[p]
            m = {62: Machine, 183: A64}[arch](p)
        yield "player-" + digest[:16], m, methods, stop


class Bounds(Exception):
    pass


def inspect(linux, m, methods, stop, negative):
    if isinstance(m, A64) or getattr(m, "arm", False):
        regs = [arm.UC_ARM64_REG_X0 + i for i in range(3)]
    elif isinstance(m, WindowsMachine):
        regs = m.ARGS[:3]
    else:
        regs = [x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX]

    def event(u, *_):
        index, length, ptr = [u.reg_read(r) for r in regs]
        f, n, line, col = unpack("<2Q2I", m.rd(ptr, 24))
        assert n == len(SOURCE) and m.rd(f, n) == SOURCE and line and col
        raise Bounds(index, length, line, col)

    m.uc.hook_add(UC_HOOK_CODE, event, begin=stop, end=stop)

    def one(mode, method, pi, si, players=(8, 17, 25), soldiers=(40, 51)):
        data, out = m.alloc(96), m.alloc(24)
        m.wr(data, vector(m, players) + pack("<Q", pi) + bytes(8))
        seed_map(
            linux,
            m,
            data + 40,
            40,
            {17: pack("<I4x", 17) + vector(m, soldiers) + pack("<Q", si)},
        )
        m.wr(data + 88, pack("<Q", mode))
        before = m.rd(data, 96)
        pc = methods[method]
        try:
            if isinstance(m, A64):
                m.call(pc, (data,), sret=out, max_steps=100000)
            elif getattr(m, "arm", False):
                m.uc.reg_write(arm.UC_ARM64_REG_X8, out)
                m.invoke(pc, data)
            else:
                m.invoke(pc, out, data)
        except Bounds as e:
            return e.args
        finally:
            assert m.rd(data, 96) == before
        cap, ptr, n = unpack("<3Q", m.rd(out, 24))
        assert n <= cap < 64
        return list(unpack(f"<{n}I", m.rd(ptr, 4 * n))) if n else []

    observed = []
    for mode, entry, player, n in [
        (0, 0, True, 3),
        (0, 1, True, 3),
        (0, 1, False, 2),
        (1, 1, False, 2),
    ]:
        samples = []
        for bad in (n, HIGH, 2**64 - 1):
            p, s = (bad, 1) if player else (1, bad)
            result = one(mode, entry, p, s)
            assert type(result) is tuple and result[:2] == (bad, n), result
            samples.append(result[2:])
        assert len(set(samples)) == 1
        observed.append(samples[0])
    assert len(set(observed)) == 4, observed
    assert one(0, 0, 1, HIGH) == [17]
    assert one(0, 1, 1, 1) == [51]
    assert one(0, 1, 0, HIGH) == []
    assert one(1, 0, HIGH, HIGH) == [17]
    assert one(1, 1, HIGH, 1) == [51]
    assert one(0, 0, HIGH, HIGH, players=()) == []
    assert one(0, 1, HIGH, HIGH, players=()) == []
    assert one(0, 1, 1, HIGH, soldiers=()) == []
    assert one(1, 1, HIGH, HIGH, soldiers=()) == []
    if negative:
        # A 32-bit read of HIGH would select a valid element at all four sites.
        for mode, entry, player, index in [
            (0, 0, True, 17),
            (0, 1, True, 51),
            (0, 1, False, 51),
            (1, 1, False, 51),
        ]:
            low = HIGH & 0xFFFFFFFF
            p, s = (low, 1) if player else (1, low)
            assert one(mode, entry, p, s) == [index]
            # Upper bits alone make the same index invalid.
            p, s = (HIGH, 1) if player else (1, HIGH)
            assert one(mode, entry, p, s)[0] == HIGH
    return observed


def main():
    parser = ArgumentParser()
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    linux = LinuxOracle()
    total = 0
    for name, m, methods, stop in specimens(args.player):
        obs = inspect(linux, m, methods, stop, args.negative)
        if not name.startswith("player-"):
            assert obs == SITES, (name, obs)
        total += 1
        print(name, *(hex(a) for a in (*methods, stop)), obs, flush=True)

    assert total == 12 + len(args.player)
    print(
        "originals",
        12,
        "players",
        len(args.player),
        "per image 12 cursor bounds, 9 successes, high-word controls",
        4 if args.negative else 0,
    )


if __name__ == "__main__":
    main()
