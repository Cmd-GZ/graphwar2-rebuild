#!/usr/bin/env python3
"""Check signed zero and the exponent transition in every floating event field.

Run the Linux and Android 2.0.60 codecs and an unstripped Linux player.
Use raw tokens throughout. Going through a JSON value may erase bare -0.
"""

import argparse
from pathlib import Path
import struct

from event_layout_oracle import AndroidLayout, LinuxLayout
from linux_oracle import _require as check
from serde_wire_pair import (
    D0,
    XMM0,
    Player,
    expected,
    player_formatter,
    trace_formatter,
)

# Distinct, exactly representable controls for the untouched fields.
MARKERS = (
    ("1.25", 0x3FF4000000000000),
    ("2.5", 0x4004000000000000),
    ("3.75", 0x400E000000000000),
)
FRAMES = {
    26: '{"PosInfo":{"entity_id":17,"pos_x":%s,"pos_y":%s,"radius":%s}}',
    37: '{"FunctionPoints":{"owner_id":17,"start_x":%s,"start_y":%s,"end_x":%s}}',
    40: '{"AddObstacle":{"pos_x":%s,"pos_y":%s,"radius":%s}}',
    41: '{"DestroyObstacle":{"pos_x":%s,"pos_y":%s,"radius":%s}}',
    42: '{"QueueDestroyObstacle":{"pos_x":%s,"pos_y":%s,"radius":%s,"tick":7}}',
    44: '{"EffectInfo":{"effect_id":17,"pos_x":%s,"pos_y":%s,"effect_type":"ExplosionEffect","start_tick":7}}',
}
# Decimal spelling, original decoder bits, original encoder spelling.
TOKENS = (
    ("0", 0, "0.0"),
    ("-0", 1 << 63, "-0.0"),
    ("-0.0", 1 << 63, "-0.0"),
    ("-0e+0", 1 << 63, "-0.0"),
    ("-0E-307", 1 << 63, "-0.0"),
    ("-1e-324", 1 << 63, "-0.0"),
    ("1e-324", 0, "0.0"),
    ("-3e-324", 0x8000000000000001, "-5e-324"),
    ("9.999999999999998e15", 0x4341C37937E07FFF, "9999999999999998.0"),
    ("1.0E+016", 0x4341C37937E08000, "1e16"),
    ("1.0000000000000002E16", 0x4341C37937E08001, "1.0000000000000002e16"),
    ("-1e+16", 0xC341C37937E08000, "-1e16"),
)


def records():
    for tag, frame in FRAMES.items():
        count = frame.count("%s")
        for slot in range(count):
            for token, bits, output in TOKENS:
                text = [s for s, _ in MARKERS[:count]]
                values = [x for _, x in MARKERS[:count]]
                text[slot], values[slot] = token, bits
                request = frame % tuple(text)
                text[slot] = output
                yield tag, request, tuple(values), frame % tuple(text)


def run(name, driver, pc, reg=XMM0, previous=False):
    vm = driver.vm if isinstance(driver, Player) else driver
    calls = trace_formatter(vm, pc, reg)
    seen = set()
    differences = 0
    for tag, request, values, want in records():
        calls.clear()
        raw, wire = driver.run(tag, request)
        check(raw is not None, (name, request, "rejected"))
        fields = struct.unpack_from("<" + "Q" * len(values), raw, 8)
        check(fields == values, (name, request, "decoded bits", fields, values))
        check(tuple(x for _, x in calls) == values, (name, request, "formatter", calls))
        target = expected(want, previous)
        check(wire == target, (name, request, "wire", wire, target))
        differences += wire != want
        seen.add(request)
    check(
        len(seen) == 204 and differences == (51 if previous else 0),
        (len(seen), differences),
    )
    print(name, hex(pc), len(seen), "frames, wire differences", differences)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Read-only, the default.")
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument(
        "--previous",
        type=Path,
        help="Also require the old player's 51 exponent sign differences.",
    )
    args = parser.parse_args()
    check(__debug__, "do not use -O")
    for path in (args.player, args.previous):
        if path is not None:
            check(path.is_file(), ("missing player", path))
    check(len(FRAMES) == 6 and sum(s.count("%s") for s in FRAMES.values()) == 17)
    run("Linux", LinuxLayout(), 0x74EAA0)
    run("Android", AndroidLayout(), 0x6C69A8, D0)
    player = Player(args.player)
    run("player", player, player_formatter(player.vm))
    if args.previous:
        old = Player(args.previous)
        run("previous", old, player_formatter(old.vm), previous=True)
    print("PASS 6 variants, 17 f64 fields, 12 tokens per field")


if __name__ == "__main__":
    main()
