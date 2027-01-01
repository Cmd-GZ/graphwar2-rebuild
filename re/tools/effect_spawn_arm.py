#!/usr/bin/env python3
"""Offline ARM64 EffectData::new with fixed draws and shared host sincos.

Compare group bytes 16..52 and bytes 0..41 of each 48-byte particle (half-open).
The swap controls change only the first particle's inputs. No PRNG or device run.
"""

import argparse
from hashlib import sha256
from math import pi
from pathlib import Path
from struct import pack, unpack
from subprocess import check_output

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from unicorn import UC_HOOK_CODE, arm64_const as arm

from crossarch_emu import A64, SO_ANDROID
from impl_groups import mark
from turn_init_android_player import symbols

ORIGINAL = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
PROJECTION = "9352f88a3cadfab4eda784b89cff4e4a74c8e1d1e4cb0beb4ebd64e3a1337ccb"
CENTERS = ((1.125, -0.625, 1234), (-4.25, 1.75, 357))
# Name, count, start delay, duration, group fields at 44/48, draw (D) and sincos (S).
GROUPS = (
    ("Explosion", 80, 10, 15, 10, 15, "DDS"),
    ("Death", 64, 8, 60, 610, 60, "DDDS"),
    ("Spark", 96, 20, 30, 15, 30, "DDSDD"),
    ("Ash", 64, 8, 60, 610, 60, "DDDS"),
)
DRAWS = {
    "original": "rand::random",
    "baseline": "<&mut rand::random<f64> as core::ops::function::FnMut<()>>::call_mut",
    "uniform": "rand::rngs::thread::thread_rng",
    "candidate": "rand::rngs::thread::thread_rng",
}


def sites(role, m):
    syms = symbols(m.so)
    assert Path(m.so).read_bytes() == m.data
    name = "<gw2_rebuild::effect_drawer::EffectData>::new"
    if role == "original":
        name = "graphwarrust::effect_drawer::EffectData::new"
    if role == "baseline":
        name += "::<&mut rand::random<f64>>"
    [(start, size)] = [(pc, n) for pc, fs in syms.items() for s, n in fs if s == name]
    if role == "original":
        assert sha256(m.data).hexdigest() == ORIGINAL and start == 0x44486C
    elif role != "baseline":
        rows = check_output(["nm", "--defined-only", m.so], text=True).splitlines()
        [raw] = [
            s
            for pc, _, s in map(str.split, rows)
            if pc == f"{start:016x}" and s.startswith("_R")
        ]
        group = mark(raw, "gw2_rebuild", ("effect_drawer", "EffectData", "new"))
        assert group == {"uniform": "Ms3_", "candidate": "Ms0_"}[role], (role, group)
    ops = {}
    ins = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    for i in ins.disasm(m.rd(start, size), start):
        if i.mnemonic == "bl":
            names = {s for s, _ in syms.get(int(i.op_str[1:], 0), ())}
            if not names:
                ops[i.address] = "S"
            elif DRAWS[role] in names:
                ops[i.address] = "D"
        if i.mnemonic in ("stp", "strb") and "[x8" in i.op_str:
            offset = (
                0 if "[x8]" in i.op_str else int(i.op_str.split("#")[-1].strip("]"), 0)
            )
            ops[i.address] = {0: "P", 16: "V", 32: "T", 40: "F"}[offset]
    code = "".join(ops.values())
    assert (code.count("D"), code.count("S"), len(code)) == (
        (14, 5, 39) if role == "original" else (5, 3, 12)
    )
    print(role, hex(start), sha256(m.data).hexdigest())
    return start, ops


def expected(m, kind, position, i, values):
    x, y, tick = position
    _, _, delay, duration, *_ = GROUPS[kind]
    a, b, *extra = values
    angle = (a + a) * pi
    if kind == 0:
        v, phase = (b * 7.5, 1) if i < 64 else (b * 3, 0)
    elif kind == 2:
        v, phase = b + b + 2, 4
        x += (extra[0] - 0.5) * 0.5
        y += (extra[1] - 0.5) * 0.5
    else:
        v, phase = (b + extra[0]) * 0.5 * 5 + 1, (2 if kind == 1 else 5)
    dx, dy = m.libm_impl["sin"](angle) * v, m.libm_impl["cos"](angle) * v
    return pack("<d", angle), pack(
        "<ddddIIB", x, y, dx, dy, tick + delay, duration, phase
    )


def run(role, path):
    m = A64(path)
    start, ops = sites(role, m)
    feed = m.alloc(0x140)
    words = role in ("uniform", "candidate")

    def observe(cpu, pc, _size, _data):
        op = ops[pc]
        events.append(op)
        if op == "S":
            angles.append((pc, pack("<d", m.dget(0))))
        elif op == "D":
            idx, value = next(inputs)
            if words:
                # The non-generic player reads one prepared word after thread_rng.
                if idx:
                    assert m.rq(feed) == 1 and m.rq(feed + 0x110) == 2
                m.wr(feed, pack("<QQQ", 2, 1, int(value * (1 << 64))))
                m.wq(feed + 0x110, 0)
                cpu.reg_write(arm.UC_ARM64_REG_X0, feed)
            else:
                m.dset(0, value)
            cpu.reg_write(arm.UC_ARM64_REG_PC, pc + 4)
        else:
            targets.append(cpu.reg_read(arm.UC_ARM64_REG_X8))

    # Count a branch as the trigonometric operation only if its return
    # address and argument are observed at the actual math import as well.
    def trig(cpu, _pc, _size, _data):
        calls.append((cpu.reg_read(arm.UC_ARM64_REG_X30) - 4, pack("<d", m.dget(0))))

    imports = [pc for pc, name in m.imports.items() if name == "sincos"]
    assert imports
    for pc in imports:
        m.uc.hook_add(UC_HOOK_CODE, trig, begin=pc, end=pc)

    for pc in ops:
        m.uc.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)
    rows = []
    first = {}
    for case, position in enumerate((*CENTERS, CENTERS[0])):
        x, y, tick = position
        for k, (label, n, _, _, g1, g2, pattern) in enumerate(GROUPS):
            width = pattern.count("D")
            draws = [
                ((i * 11035152456357 + 6026237099981865) % (1 << 53)) / (1 << 53)
                if case == 1
                else (77 * i + 71) % 1024 / 1024
                for i in range(n * width)
            ]
            assert len(set(draws)) == len(draws)
            if case == 2:
                i = width - 2
                draws[i], draws[i + 1] = draws[i + 1], draws[i]
            dest = m.alloc(56)
            events, targets, angles, inputs = [], [], [], enumerate(draws)
            calls = []
            prev = m.call_counts.get("sincos", 0)
            m.call(start, [k, tick], [x, y], sret=dest, max_steps=1000000)
            assert m.call_counts.get("sincos", 0) - prev == len(angles) == n
            assert calls == angles
            angles = [word for _, word in calls]
            assert next(inputs, None) is None
            if words:
                assert m.rq(feed) == 1 and m.rq(feed + 0x110) == 2
            cap, ptr = unpack("<QQ", m.rd(dest, 16))
            group = m.rd(dest + 16, 36)
            assert cap >= n and group == pack("<QddIII", n, x, y, tick, g1, g2)
            order = ("TFVP" if k == 2 else "PTFV") if role == "original" else "PVTF"
            assert "".join(events) == (pattern + order) * n, (role, label)
            particles = []
            for i in range(n):
                assert len(set(targets[4 * i : 4 * i + 4])) == 1
                angle, particle = expected(
                    m, k, position, i, draws[i * width : (i + 1) * width]
                )
                raw = m.rd(ptr + 48 * i, 41)
                assert angles[i] == angle and raw == particle, (role, label, i)
                particles.append(raw)
            if case == 0:
                first[k] = particles
                print(" ", label, n, n * width, pattern, order)
            if case == 2:
                a, b = first[k][0], particles[0]
                assert first[k][1:] == particles[1:]
                if k == 0:
                    assert (
                        a[:16] == b[:16] and a[16:32] != b[16:32] and a[32:] == b[32:]
                    )
                elif k == 2:
                    assert a[:8] != b[:8] and a[8:16] != b[8:16] and a[16:] == b[16:]
                else:
                    assert a == b
            else:
                rows.extend([*particles, group, *angles])
    return b"".join(rows)


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    roles = ("baseline", "uniform", "candidate")
    for role in roles:
        parser.add_argument("--" + role, type=Path, required=True)
    args = parser.parse_args()
    paths = {"original": Path(SO_ANDROID), **{r: getattr(args, r) for r in roles}}
    for role, p in paths.items():
        if not p.is_file():
            parser.error(f"missing {role} library")
    ref = None
    for role, path in paths.items():
        try:
            data = run(role, path)
            if role == "original":
                ref = data
                digest = sha256(ref).hexdigest()
                assert digest == PROJECTION, ("host math projection changed", digest)
            else:
                assert data == ref, "particle projection differs"
        except (AssertionError, ValueError, StopIteration) as exc:
            parser.error(f"{role}: {exc or 'unexpected field or sequence'}")
    print("PASS per library: 8 groups, 608 particles, 1856 draws", PROJECTION)
    print(
        "Swap controls: Explosion velocity and Spark position change. Death/Ash sums unchanged."
    )


if __name__ == "__main__":
    main()
