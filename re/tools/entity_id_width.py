#!/usr/bin/env python3
"""Check ID moves at the four EntityDrawer getters and their process call sites.

A 64-bit register transfer is not by itself evidence of a 64-bit key.
Examine the spill width on original images and perturb the high half at
the Linux entry points, including optimized builds with wider moves.
"""

import argparse
import re
import subprocess
from pathlib import Path
from unicorn import UC_HOOK_CODE

import entity_source_gap as g
from entity_sprite_lifetime import Original, Player, frames
from linux_oracle import REF_DIR, _require as check, emu
from owner_drop_oracle import player_image
from player_machine import DX


def orig():
    so = g.LinuxElf(g.REF_DIR / "game/libgraphwarrust.so")
    yield "linux", g.linux(), so.rd
    so = g.Elf(g.find_so())
    yield "android-arm64", g.android(), so.read
    for version in g.WINDOWS:
        image = g.PE(g.REF_DIR / "windows" / f"graphwarrust-{version}.dll")
        yield f"windows-{version}", g.windows(version), image.read
    for version, arches in g.load()[0].items():
        for arch, m in arches.items():
            yield f"mac-{version}-{arch}", g.mac(m), lambda p, n: m.data[p : p + n]


def player(path):
    names = {}
    sizes = {}
    for line in subprocess.check_output(
        ["nm", "-n", "-S", "-C", str(path)], text=True
    ).splitlines():
        cols = line.split(None, 3)
        if len(cols) != 4 or "entity_drawer::EntityDrawer" not in cols[-1]:
            continue
        name = re.sub("::h[0-9a-f]+$", "", cols[-1]).split("::")[-1]
        if name in (*g.LAYERS, g.LABEL, "process"):
            check(name not in names, name)
            names[name] = int(cols[0], 16)
            sizes[names[name]] = int(cols[1], 16)

    e, _ = player_image(path)

    def rd(p, n):
        a, b, o, *_ = next(s for s in e.segs if s[0] <= p and p + n <= s[1])
        return e.data[p - a + o : p - a + o + n]

    return (None, names, g.decoded(False, lambda p: rd(p, sizes[p]))), rd


def audit(tag, data, read, previous=False):
    locs, names, edges = data
    if locs:
        g.audit(tag, data, False)
    arm = tag.endswith("arm64")
    win = tag.startswith("windows")
    d = (
        g.Cs(g.CS_ARCH_ARM64, g.CS_MODE_ARM)
        if arm
        else g.Cs(g.CS_ARCH_X86, g.CS_MODE_64)
    )
    active = {names[k]: k for k in (*g.LAYERS, g.LABEL)}
    pro = edges(names["process"])
    reg = (
        "x2"
        if arm and tag.startswith("mac")
        else "w2"
        if arm
        else "r8d"
        if win
        else "rdx"
        if previous
        else "edx"
    )
    rx = r"\b[wx]2\b" if arm else r"\br8d?\b" if win else r"\b[re]dx\b"
    for addr, method in active.items():
        first = list(d.disasm(read(addr, 116), addr))
        use = next(i for i in first if re.search(rx, i.op_str))
        check(
            use.mnemonic == "mov" and use.op_str.endswith(", " + reg),
            (
                tag,
                method,
                use,
            ),
        )
        if locs:
            save = next(
                i
                for i in first
                if (arm and i.mnemonic == "str" and i.op_str.startswith("w2, [sp,"))
                or (
                    not arm
                    and i.mnemonic == "mov"
                    and re.fullmatch(
                        r"dword ptr \[r[bs]p [+-] 0x\w+\], " + reg, i.op_str
                    )
                )
            )
            print(
                f"  {method} {use.address:#x} {use.op_str} stack {save.address:#x} {save.op_str}"
            )
        else:
            print(f"  {method} {use.address:#x} {use.op_str}")
    start = names["process"]
    end = max(p for p, q in pro.items() if q in active)
    seq = list(d.disasm(read(start, end - start + 5), start))
    order = []
    for j, i in enumerate(seq):
        if pro.get(i.address) in active:
            last = next(
                k for k in reversed(seq[j - 7 : j]) if re.match(rx + ", ", k.op_str)
            )
            check(
                last.mnemonic == "mov" and last.op_str.startswith(reg + ", "),
                (
                    tag,
                    i.address,
                    last,
                ),
            )
            order.append(active[pro[i.address]])
            print(f"  {last.address:#x} {last.op_str} -> {i.address:#x} {order[-1]}")
    check(order == list(active.values()) * 2, (tag, order))
    print(tag, len(active), "getters", len(order), reg, "argument moves")


def observe(path, high):
    machine = Original() if path is None else Player(path)
    calls = []

    def intercept(uc, pc, size, kind):
        value = uc.reg_read(DX)
        if value == 107:
            calls.append(kind)
            uc.reg_write(DX, value | high << 32)

    for kind, name in enumerate((*g.LAYERS, g.LABEL)):
        pc = g.LINUX[name] if path is None else machine.pick(name)
        machine.uc.hook_add(UC_HOOK_CODE, intercept, kind, begin=pc, end=pc)
    rows = []
    for _, (case, tick, events) in zip(range(3), frames()):
        rows.append(machine.run("per-batch", case, tick, events))
    check(calls == [0, 1, 2, 3] * 2 + [3], calls)
    check(len(rows) == 3 and all(len(row["nodes"]) == 4 for row in rows))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument(
        "--static-pair",
        type=Path,
        nargs=2,
        metavar=("PREVIOUS", "CURRENT"),
        help="also check register moves only, e.g. for legacy-mangled Linux images",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    count = 0
    for tag, image, rd in orig():
        audit(tag, image, rd)
        count += 1
    check(count == 12, count)
    if args.static_pair:
        before, after = args.static_pair
        audit("old-Linux-static", *player(before), True)
        audit("new-Linux-static", *player(after))
    high = 0xD347BEAE
    ref = observe(None, 0)
    check(observe(None, high) == ref)
    print("Linux reference:", len(ref), "frames, 9 high-half changes")
    for previous, paths in ((True, args.previous), (False, args.player)):
        for path in paths:
            audit("old-Linux" if previous else "new-Linux", *player(path), previous)
            for mask in (0, high):
                check(observe(path, mask) == ref, (mask, path))
            print("Linux getter paths matched with and without high-half changes")


if __name__ == "__main__":
    main()
