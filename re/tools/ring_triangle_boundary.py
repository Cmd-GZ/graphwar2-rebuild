#!/usr/bin/env python3
"""Compare the three EntityDrawer arrow calls and packed polygon data on Linux."""

import argparse
from pathlib import Path
from struct import pack, unpack

from linux_oracle import _require as check
from player_machine import DI, SI, SP, XMM0
from ring_draw_lifetime import MASK, Mirror, Original, compare, fl, run
from unicorn import UC_HOOK_CODE
from v3_gap_b6_backend_drop import disasm_x64, resolve_x64_call

SUFFIX = "::entity_drawer::EntityDrawer>::draw_offset_triangle"


def calls(m):
    if isinstance(m, Original):
        end, pc, slots = 0x4B4B60, 0x4B9A70, {}
    else:
        end = min(a for a, _ in m.symbols if a > m.entry)
        targets = {a for a, n in m.symbols if n.endswith(SUFFIX)}
        check(len(targets) == 1, ("expected one draw_offset_triangle symbol", targets))
        [pc] = targets
        slots = m.relative_slots
    sites = {}
    for ins in disasm_x64(m.rd(m.entry, end - m.entry), m.entry):
        target = resolve_x64_call(ins, slots)
        if ins.mnemonic == "call" and target and target[0] == pc:
            sites[ins.address + ins.size] = ins.address
    check(len(sites) == 3, ("triangle call sites", sites))
    if isinstance(m, Original):
        check(list(sites.values()) == [0x4B30B7, 0x4B30E8, 0x4B3119])
    print("arrow entry", hex(pc), "calls", *(hex(x) for x in sites.values()))
    rows = []

    def enter(u, *_):
        ret = m.rq(u.reg_read(SP))
        check(
            ret in sites and u.reg_read(DI) == m.scene, ("caller or receiver", hex(ret))
        )
        args = tuple(u.reg_read(XMM0 + i) & MASK for i in range(4))
        color = unpack("<4I", m.rd(u.reg_read(SI), 16))
        rows.append((ret, args, color))

    m.uc.hook_add(UC_HOOK_CODE, enter, begin=pc, end=pc)
    return rows, set(sites)


def capture(m, mode):
    rows, sites = calls(m)
    result = run(m, mode)
    groups = []
    for label, (tick, _, _, _, rings) in result.items():
        # run() checks identical outputs from the wall clock and frozen clock.
        for _ in range(2):
            expected = sorted(
                (
                    tuple(arcs[0][:2]),
                    tuple(
                        (sorted(trig, key=fl)[1], tuple(rgba))
                        for _, rgba, trig in triangles
                    ),
                )
                for arcs, triangles in rings
                if triangles
            )
            frame = []
            actual = []
            for _ in expected:
                triple = rows[:3]
                del rows[:3]
                check(
                    {ret for ret, _, _ in triple} == sites,
                    (label, "distinct call sites"),
                )
                check(
                    len({args[:3] for _, args, _ in triple}) == 1,
                    (label, "center and radius"),
                )
                x, y, _radius = triple[0][1][:3]
                xy = unpack("<2I", pack("<2f", fl(x), fl(y)))
                actual.append((xy, tuple((args[3], rgba) for _, args, rgba in triple)))
                frame.append(tuple((args, rgba) for _, args, rgba in triple))
            check(
                sorted(actual) == expected, (label, hex(tick), "angle order or color")
            )
            groups.append(sorted(frame))
    check(not rows, "extra calls")
    count = sum(map(len, groups))
    check(count == (72 if mode == "SimultaneousTurns" else 30), (mode, count))
    print(mode, len(groups), "draws,", count, "triples")
    return result, groups


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument(
        "--inline",
        type=Path,
        action="append",
        default=[],
        help="older player with no separate arrow entry, compare output only",
    )
    args = ap.parse_args()
    for mode in ("SimultaneousTurns", "SequentialTurns"):
        outputs, reference = capture(Original(), mode)
        for path in args.inline:
            m = Mirror(path)
            check(
                not any(n.endswith(SUFFIX) for _, n in m.symbols),
                "expected inlined triangles",
            )
            compare(mode, outputs, run(m, mode), False)
            print(mode, "inlined player, outputs only")
        for path in args.player:
            result, groups = capture(Mirror(path), mode)
            compare(mode, outputs, result, False)
            check(reference == groups, (mode, "triangle arguments"))


if __name__ == "__main__":
    main()
