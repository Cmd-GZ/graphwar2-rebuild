#!/usr/bin/env python3
"""Locate obstacle checks, then trace particle position pointers and coordinate loads.

Only direct calls and the x86 GOT forms checked below are counted.
The Linux and Android mutex operations run uncontended. Mac uses pthread stubs.
"""

import argparse
import re
import struct
import subprocess
from bisect import bisect_right
from hashlib import sha256
from pathlib import Path

import unicorn.arm64_const as a
import unicorn.x86_const as x
from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_LITTLE_ENDIAN, Cs
from linux_oracle import REF_DIR
from loc_xrefs import Elf
from macos_symbols import DYLIB, MAC, Mach, images, slices
from unicorn import (
    UC_ARCH_ARM64,
    UC_ARCH_X86,
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_WRITE,
    UC_MODE_64,
    UC_MODE_ARM,
    Uc,
)
from v2_task_d12_calls import LinuxElf

root = Path(__file__).resolve().parents[2]
lib = REF_DIR / "game/libgraphwarrust.so"
android = REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"
PREVIOUS = "589ff3a332f5298e2cb9d5977339e25c357007131330a463feaf3dfc661e45ab"
EXPECTED = "88115e6d503d182230d0022dde96de5acb59b3c6c746bb377a05779ceef2e142"


def check(ok, info):
    if not ok:
        raise AssertionError(info)


def pinned():
    for path, h in [
        (lib, "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"),
        (android, "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"),
    ]:
        check(sha256(path.read_bytes()).hexdigest() == h, path)


def symtab(path):
    d = {}
    for line in subprocess.check_output(["nm", "--defined-only", "-C", path], text=True).splitlines():
        p = line.split(maxsplit=2)
        if len(p) == 3 and p[1] in "tT":
            d[int(p[0], 16)] = p[2]
    return d


def readelftext(path):
    sec = (
        next(
            line
            for line in subprocess.check_output(["readelf", "-SW", path], text=True).splitlines()
            if " .text " in line
        )
        .split("]")[1]
        .split()
    )
    va, off, size = [int(s, 16) for s in sec[2:5]]
    return va, path.read_bytes()[off : off + size]


def xrefs(code, base, dest, arm, slots):
    if arm:
        for i, (word,) in enumerate(struct.iter_unpack("<I", code)):
            if word >> 26 in (0x25, 0x05):
                pc = base + i * 4
                off = ((word & 0x3FFFFFF) ^ 0x2000000) - 0x2000000
                if pc + 4 * off == dest:
                    yield pc
    else:
        # Candidate bytes. Verify boundaries from the start of each containing function.
        for m in re.finditer(
            rb"[\xe8\xe9]|\xff[\x15\x25]|[\x48\x4c]\x8b[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", code
        ):
            if m.end() + 4 > len(code):
                continue
            (imm,) = struct.unpack_from("<i", code, m.end())
            target = base + m.end() + 4 + imm
            if (len(m[0]) == 1 and target == dest) or (len(m[0]) > 1 and target in slots):
                yield base + m.start()


def show(name, arm, base, code, starts, symbols, rel):
    md = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    [target] = [
        a for a, n in symbols.items() if n.endswith("::is_obstacle") and "GraphwarObstacleManager" in n
    ]
    slots = {p for p, t in rel.items() if t == target}
    if name == "linux":
        check(
            rel.get(0x9BAC98) == 0x3C2530
            and list(xrefs(code, base, None, False, {0x9BAC98})) == [0x3C30C1, 0x3E2D35],
            "positive control",
        )
    print(f"{name} {target:x} GOT={list(map(hex, sorted(slots)))}")
    count = []
    for pc in xrefs(code, base, target, arm, slots):
        a = starts[bisect_right(starts, pc) - 1]
        block = list(md.disasm_lite(code[a - base : pc + 160 - base], a))
        i = next(i for i, op in enumerate(block) if op[0] == pc)
        _, _, mn, args = block[i]
        if mn == "mov":
            # The two observed mov reg, [rip+GOT] ... call reg chains have no
            # intervening calls or reassignments. Do not generalize this scan.
            reg = args.split(",")[0]
            i = next(
                j
                for j in range(i + 1, len(block))
                if block[j][2] == "call" or block[j][3].startswith(reg + ", ")
            )
            check(block[i][2:] == ("call", reg), block[i])
        check(block[i][2] in ("call", "jmp", "b", "bl"), block[i])
        _, _, op, src = next(
            x for x in reversed(block[:i]) if x[3].startswith("x1, " if arm else "rsi, ")
        )
        source = src.split(", ", 1)[1]
        if arm:
            source = op + " " + source
        if not arm and op == "mov" and ("EffectDrawer" not in symbols[a] or name == "player"):
            load = next(x for x in reversed(block[:i]) if x[3].startswith(source + ", "))
            check(load[2] == "lea", load)
            source += f" <- {load[3].split(', ', 1)[1]}"
        role = symbols[a].split("::")[-1]
        if "setup_level_" in symbols[a]:
            role = symbols[a].split("::")[-2]
        if "EffectDrawer" in symbols[a]:
            role = "step_effect"
        site = f"{pc:x}" if pc == block[i][0] else f"{pc:x}->{block[i][0]:x}"
        print(f"  {a:x} {site:14} {role:16} {source}")
        count.append("stack" if re.search(r"\b(rsp|rbp|sp|x29)\b", source) else "field")
    if name == "player":
        check(count == ["stack"] * 7, count)
    else:
        check(sorted(count) == ["field"] + ["stack"] * 8, count)


def sites(previous):
    linux = LinuxElf(lib)
    symbols = {}
    for row in (root / "re/fixtures/global_triage.tsv").read_text().splitlines():
        if row.startswith("0x"):
            addr, label, *rest = row.split("\t")
            symbols[int(addr, 16)] = label or rest[2]
    show("linux", False, *readelftext(lib), linux.fde_lo, symbols, linux.rel)
    for name, data in slices().items():
        m = Mach(name, data, extra_crates=(b"vector2d",))
        sym = {pc: n for n, pcs in m.names.items() for pc in pcs}
        show(name, m.arch == "arm64", m.starts[0], m.data[m.starts[0] : m.starts[-1]], m.starts, sym, {})
        vector_calls = []
        for pc, s in sym.items():
            if not re.search(
                r"GraphwarLevelManager>::setup_level_(?:2|4|7|12)::\{closure#1\}|GraphwarLevelGenerator>::place_entity$",
                s,
            ):
                continue
            role = "length" if "place_entity" in s else "normalise"
            to = m.one("<vector2d::Vector2D<f64>>::" + role)
            for call in xrefs(m.span(pc), pc, to, name == "arm64", set()):
                md = (
                    Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
                    if m.arch == "arm64"
                    else Cs(CS_ARCH_X86, CS_MODE_64)
                )
                check(
                    (call, "bl" if m.arch == "arm64" else "call")
                    in {(a, op) for a, _, op, _ in md.disasm_lite(m.span(pc), pc)},
                    (pc, call, to),
                )
                print(f"  {pc:x} {call:x} -> {role}@{to:x}")
                vector_calls.append(role)
        check(sorted(vector_calls) == ["length"] + 4 * ["normalise"], vector_calls)
    for tag, path in [("android", android), ("player", previous)]:
        if path is None:
            continue
        names = symtab(path)
        show(
            tag,
            tag == "android",
            *readelftext(path),
            sorted(names),
            names,
            {} if tag == "android" else Elf(path).relative_relocs(),
        )


# All addresses are guest virtual addresses.
RET, HEAP, TOP = 0x1000000, 0x1010000, 0x11F0000
GROUP, PARTICLE, MANAGER, ARC, MUTEX, GRID = (HEAP + i * 0x1000 for i in range(6))
LIMIT = 600000
TICK = 11


def Q(*w):
    return struct.pack(f"<{len(w)}Q", *w)


def elf(path):
    b = path.read_bytes()
    mapped = bytearray(RET)
    (off,) = struct.unpack_from("<Q", b, 32)
    width, count = struct.unpack_from("<HH", b, 54)
    for i in range(count):
        t, _, f, v, _, s = struct.unpack_from("<IIQQQQ", b, off + width * i)
        if t == 1 and s:
            mapped[v : v + s] = b[f : f + s]
    if path != android:
        for p, to in Elf(path).relative_relocs().items():
            struct.pack_into("<Q", mapped, p, to)
    return bytes(mapped)


def case(name, data, step, query, pthread=(), *, slice_abi=False):
    arm = name in ("arm64", "android")
    mac = bool(pthread)
    legacy = name == "previous"
    u = Uc(UC_ARCH_ARM64, UC_MODE_ARM) if arm else Uc(UC_ARCH_X86, UC_MODE_64)
    if arm:
        u.ctl_set_cpu_model(a.UC_CPU_ARM64_MAX)
    u.mem_map(0, 0x1200000)
    u.mem_write(0, data)
    u.mem_write(MANAGER + 24, Q(ARC))
    u.mem_write(ARC, Q(1, 1, *([MUTEX, 0] if mac else [0]), LIMIT, GRID, LIMIT))
    u.mem_write(GROUP, Q(1, PARTICLE, 1, 0, 0, 10))
    u.mem_write(GRID, b"\xff" * LIMIT)
    reg = u.reg_read
    wr = u.reg_write
    arg1, arg2, arg3, ret, pc = (
        (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2, a.UC_ARM64_REG_X0, a.UC_ARM64_REG_PC)
        if arm
        else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX, x.UC_X86_REG_RAX, x.UC_X86_REG_RIP)
    )
    coord = 0
    access = []
    resume = None

    def memory(uc, kind, p, n, value, _):
        if resume is None:
            return
        if kind == UC_MEM_WRITE:
            if p == ARC + 16 and not mac:
                check(n == 4 and value in (0, 1), (p, n, value))
                access.append(("lock" if value == 1 else "unlock", reg(pc)))
            return
        if coord <= p < coord + 16:
            check(n == 8 and p - coord in (0, 8), (p, n, coord))
            if not mac:
                check(
                    int.from_bytes(u.mem_read(ARC + 16, 4), "little") == int(not legacy),
                    "lock state at coordinate load",
                )
            access.append(("x" if p == coord else "y", reg(pc)))
        if GRID <= p < GRID + LIMIT:
            check((p, n) == (GRID + 340000 + 520, 1), (p, n))
            access.append(("grid", reg(pc)))

    def code(uc, at, n, _):
        nonlocal resume, coord
        if at == query:
            check(reg(arg1) == MANAGER and not access and resume is None, ("manager", hex(at)))
            coord = reg(arg2)
            check(u.mem_read(PARTICLE, 16) == u.mem_read(coord, 16), "coordinates changed")
            check(
                TOP - 4096 < coord < TOP if legacy else coord == PARTICLE, ("query pointer", hex(coord))
            )
            resume = (
                reg(a.UC_ARM64_REG_LR)
                if arm
                else int.from_bytes(u.mem_read(reg(x.UC_X86_REG_RSP), 8), "little")
            )
        if at == resume:
            check(reg(ret) & 0xFF == int(k != "clear"), ("returned value", reg(ret)))
            resume = None
        if at in pthread:
            check(reg(arg1) == MUTEX, "other mutex")
            access.append(("lock" if at == pthread[0] else "unlock", at))
            wr(ret, 0)
            if arm:
                wr(pc, reg(a.UC_ARM64_REG_LR))
            else:
                sp = reg(x.UC_X86_REG_RSP)
                wr(pc, int.from_bytes(u.mem_read(sp, 8), "little"))
                wr(x.UC_X86_REG_RSP, sp + 8)

    u.hook_add(UC_HOOK_CODE, code)
    u.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, memory)
    result = []
    for k, xx, yy in [
        ("clear", 1.0, 2.0),
        ("solid", 1.0, 2.0),
        ("out-x", 26.0, 2.0),
        ("out-y", 1.0, 16.0),
    ]:
        access.clear()
        coord = 0
        resume = None
        u.mem_write(GRID + 340 * 1000 + 520, b"\x00" if k == "solid" else b"\xff")
        u.mem_write(PARTICLE, struct.pack("<4d2IB7x", xx, yy, 1.0, 2.0, 30, 10, 0))
        wr(arg1, PARTICLE if slice_abi else GROUP)
        wr(arg2, 1 if slice_abi else MANAGER)
        wr(arg3, TICK)
        dt = int.from_bytes(struct.pack("<d", 0.001), "little")
        if arm:
            wr(a.UC_ARM64_REG_SP, TOP)
            wr(a.UC_ARM64_REG_LR, RET)
            wr(a.UC_ARM64_REG_D0, dt)
        else:
            wr(x.UC_X86_REG_RSP, TOP - 8)
            u.mem_write(TOP - 8, Q(RET))
            wr(x.UC_X86_REG_XMM0, dt)
            if slice_abi:
                wr(x.UC_X86_REG_RCX, 1)
                wr(x.UC_X86_REG_R8, MANAGER)
        try:
            u.emu_start(step, RET, count=3000)
        except AssertionError:
            raise
        except Exception as e:
            raise RuntimeError((name, k, hex(reg(pc)), access)) from e
        check(reg(pc) == RET and resume is None, ("unexpected end", name, k, hex(reg(pc))))
        trace = " ".join(f"{op}@{p:x}" for op, p in access)
        print(f"{name:9} {k:6} {'stack' if legacy else 'field'} {trace}")
        axes = ["x"] if arm and k == "out-x" else ["x", "y"]
        expected = (
            (axes + ["lock"] if legacy else ["lock"] + axes)
            + (["grid"] if k in ("clear", "solid") else [])
            + ["unlock"]
        )
        check([op for op, p in access] == expected, (name, access, expected))
        record = bytes(u.mem_read(PARTICLE, 41))
        check(
            struct.unpack_from("<2d", record, 16) == ((1.0, 2.0) if k == "clear" else (0.0, 0.0)),
            (name, k),
        )
        result.append(record)
    return result


def candidate(base, path, *, previous=False):
    syms = symtab(path)
    [step] = [
        p
        for p, n in syms.items()
        if "::effect_drawer::" in n
        and ("::particles::integrate::" in n or n.endswith("::EffectDrawer>::step_effect"))
    ]
    [query] = [p for p, n in syms.items() if n.endswith("::GraphwarObstacleManager>::is_obstacle")]
    if not previous:
        # This dependency compiles to a relocation-free leaf on the pinned Linux toolchain.
        [unit] = [p for p, n in syms.items() if n == "<vector2d::Vector2D<f64>>::normalise"]
        original = elf(lib)[0x8870B0:0x88710E]
        check(
            original[-1] == 0xC3 and elf(path)[unit : unit + len(original)] == original, "normalise code"
        )
        print(f"normalise {unit:x}", len(original), "identical bytes", sha256(original).hexdigest())
    name = "previous" if previous else "candidate"
    print(name, sha256(path.read_bytes()).hexdigest(), f"step={step:x} query={query:x}")
    check(
        base == case(name, elf(path), step, query, slice_abi="::particles::integrate::" in syms[step]),
        name,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--player",
        type=Path,
        help="Require particle field address and locked loads from a release Linux player",
    )
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, help="Pinned release with the stack copy")
    opt = parser.parse_args()
    pinned()
    if opt.previous:
        check(sha256(opt.previous.read_bytes()).hexdigest() == PREVIOUS, opt.previous)
    sites(opt.previous)
    base = case("linux", elf(lib), 0x4EB450, 0x3F15B0)
    check(base == case("android", elf(android), 0x444D2C, 0x425474), "android")
    for name, m in images().items():
        step = m.one("<graphwarrust::effect_drawer::EffectDrawer>::step_effect")
        query = m.one("<graphwarrust::graphwar_obstacle_manager::GraphwarObstacleManager>::is_obstacle")
        pthread = [0x5B2306, 0x5B2312] if name == "x86_64" else [0x4E33B8, 0x4E33D0]
        symbols = subprocess.check_output(
            ["llvm-objdump", "--macho", "--arch=" + name, "--indirect-symbols", MAC / DYLIB], text=True
        )
        imports = {
            int(row[0], 16): row[2]
            for line in symbols.splitlines()
            if len(row := line.split()) >= 3 and row[0].startswith("0x")
        }
        check([imports[p] for p in pthread] == ["_pthread_mutex_lock", "_pthread_mutex_unlock"], name)
        check(base == case(name, m.data, step, query, pthread), name)
    if opt.previous:
        candidate(base, opt.previous, previous=True)
    if opt.player:
        candidate(base, opt.player)
    digest = sha256(b"".join(base)).hexdigest()
    check(digest == EXPECTED, digest)
    print("all outputs", digest)


if __name__ == "__main__":
    main()
