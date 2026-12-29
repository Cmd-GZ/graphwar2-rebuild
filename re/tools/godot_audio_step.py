#!/usr/bin/env python3
"""Audit C-34's Linux Godot 4.7.2 conversion, without launching Godot.

Only emulate the bounded rate-to-step arithmetic, never the refill loop.
Inputs are synthetic. The optional four text snapshots stay local.
"""

import argparse
import hashlib
import re
from pathlib import Path
from struct import pack, unpack, unpack_from

from unicorn import UC_ARCH_X86, UC_MODE_64, Uc
from unicorn.x86_const import (
    UC_X86_REG_EBX as BX,
)
from unicorn.x86_const import (
    UC_X86_REG_MXCSR as MX,
)
from unicorn.x86_const import (
    UC_X86_REG_R13 as R13,
)
from unicorn.x86_const import (
    UC_X86_REG_RDI as DI,
)
from unicorn.x86_const import (
    UC_X86_REG_RIP as IP,
)
from unicorn.x86_const import (
    UC_X86_REG_RSP as SP,
)
from unicorn.x86_const import (
    UC_X86_REG_XMM0 as X0,
)

from godot_audio_watch import FIRST, LIMIT, SPLIT, special

SHA = "8d106cbe6144c2dc7e881d61d2429c1a8a76e6b22ef48bd5e48dcf934953f71e"
BASE = 0x400000
START, END = 0x3AF3EC5, 0x3AF3F15
STACK = 0x100000
UNIT = 128 << 16
HIGH = 1 << 63
INF = float("inf")
NAN = float("nan")


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def bits(value):
    return unpack("<I", pack("<f", value))[0]


def arithmetic(image):
    def at(pc, fmt):
        return unpack_from("<" + fmt, image, pc - BASE)

    check(at(0x581F2B0, "d") == (65536.0,), "position scale")
    check(at(0x86D0588, "d") == (float(HIGH),), "split threshold")
    check(at(0x8191CA8, "ff") == (44100.0, 0.5), "constructor defaults")
    check(at(0x8196448, "Q") == (0x3AF3E50,), "resampling entry")
    check(at(0x8196470, "QQ") == (0x3B93B50, 0x3B93CF0), "generator callbacks")

    uc = Uc(UC_ARCH_X86, UC_MODE_64)
    for page in (0x3AF3000, 0x3AF4000, 0x581F000, 0x86D0000):
        uc.mem_map(page, 4096)
        uc.mem_write(page, image[page - BASE : page - BASE + 4096])
    uc.mem_map(STACK, 4096)

    def step(rate=16000, pitch=1, speed=1, output=44100, *, rate_word=None):
        uc.reg_write(MX, 0x1F80)
        uc.reg_write(SP, STACK)
        # Keep every input bit, including the signaling bit of NaN payloads.
        uc.reg_write(X0, bits(rate) if rate_word is None else rate_word)
        uc.reg_write(R13, 128)
        uc.reg_write(BX, bits(output))
        uc.mem_write(STACK + 8, pack("<f4xf", speed, pitch))
        uc.emu_start(START, END, count=31)
        check(uc.reg_read(IP) == END, "arithmetic boundary")
        value = uc.reg_read(DI)
        check(unpack("<Q", uc.mem_read(STACK + 16, 8))[0] == value, "stored step")
        return value

    return step


def trials(step):
    extreme = 44100 * 2**47
    cases = (
        ("custom 16 kHz", {}, 23777),
        ("output 44.1 kHz", {"rate": 44100}, 65536),
        ("zero rate", {"rate": 0}, 0),
        ("zero output", {"output": 0}, 0),
        ("zero / zero", {"rate": 0, "output": 0}, HIGH),
        ("NaN rate", {"rate": NAN}, HIGH),
        ("NaN pitch", {"pitch": NAN}, HIGH),
        ("NaN global speed", {"speed": NAN}, HIGH),
        ("negative pitch", {"pitch": -1}, 2**64 - 23777),
        ("negative infinity", {"rate": -INF}, HIGH),
        ("positive infinity", {"rate": INF}, 0),
        ("positive threshold", {"rate": extreme}, HIGH),
        ("negative threshold", {"rate": -extreme}, HIGH),
        ("below signed range", {"rate": -2 * extreme}, HIGH),
        ("positive overflow", {"rate": 2 * extreme}, 0),
    )
    for label, args, expected in cases:
        result = step(**args)
        check(result == expected, (label, result, expected))
        print(f"{label}: {result:#018x}")
    print(f"{len(cases)} synthetic conversion cases. No refill executed.")


def check_rates(step):
    """Check category boundaries using engine instructions, not the monitor."""
    check((FIRST, SPLIT, LIMIT) == tuple(bits(44100 * 2.0**e) for e in (-16, 47, 48)),
          "binary32 limits")
    magnitudes = {
        (e << 23) + fraction for e in range(256)
        for fraction in (0, 1, 0x3FFFFF, 0x400000, 0x7FFFFF)
    }
    for base in (FIRST, SPLIT, LIMIT, bits(16000), bits(44100)):
        magnitudes.update((base - 1, base, base + 1))
    totals = {}
    for sign in (0, 1 << 31):
        for mag in sorted(magnitudes):
            rate = mag | sign
            actual = step(rate_word=rate)
            label, expected = special(rate)
            check(actual == expected if label else actual not in (0, HIGH),
                  ("special step", hex(rate), actual, expected))
            key = label or "other"
            totals[key] = totals.get(key, 0) + 1
    print(f"Unit pitch/speed, 44100 Hz output: {sum(totals.values())} rate words {totals}.")


def residues(rem, normal, device):
    """Account for any mixture of three steps, conditioned on no reset."""
    check(UNIT == 128 * device and normal & 1, "step assumptions")
    # normal*a + device*b == rem (mod UNIT). Zero steps do not affect this sum.
    first = rem * pow(normal, -1, device) % device
    pairs = []
    for a in range(first, UNIT, device):
        b = ((rem - normal * a) // device) % (UNIT // device)
        check((a * normal + b * device) % UNIT == rem, "mixture")
        pairs.append((a, b))
    check(len(pairs) == 128, "residue classes")
    return pairs


def stop_fields(text):
    """Read one contiguous stop. An unrelated trailing thread can also print RIP."""
    keys = ("rip", "r15", "r14", "rsp", "$1 =", "$2 =")
    lines = text.splitlines()
    regs = {}
    for i, key in enumerate(keys):
        matches = [(n, match[1]) for n, line in enumerate(lines)
                   if (match := re.match(re.escape(key) + r"\s+(0x[0-9a-f]+)\b", line))]
        if i == 0:
            check(matches, "missing instruction pointer")
            start = matches[0][0]
            stops = (0x3AF406C, 0x3AF403B)
            check(int(matches[0][1], 16) in stops, "not a refill stop")
            check(not any(int(value, 16) in stops for _, value in matches[1:]),
                  "multiple refill stops")
        else:
            check(len(matches) == 1 and matches[0][0] == start + i,
                  ("noncontiguous or ambiguous stop", key))
        regs[key] = int(matches[0][1], 16)
    return regs


def check_stop_fields():
    fields = ["rip 0x3af403b", "r15 0x100", "r14 0x0", "rsp 0x200",
              "$1 = 0x9c2000", "$2 = 0x8000000000000000"]
    stop = "\n".join(fields)
    check(tuple(stop_fields(stop + "\nrip 0x1000").values()) ==
          (0x3AF403B, 0x100, 0, 0x200, 0x9C2000, HIGH), "single contiguous stop")
    for changed in (stop + "\nrip 0x3af406c", stop + "\nr14 0x1",
                    stop.replace("rsp", "rip 0x1000\nrsp"), "\n".join(fields[:-1])):
        try:
            stop_fields(changed)
        except AssertionError:
            continue
        raise AssertionError("accepted ambiguous or incomplete stop")


def snapshots(files, normal, device):
    """Read only selected GDB fields. Require the same playback, frame and stack."""
    prior = None
    for index, path in enumerate(files):
        read = stop_fields(path.read_text())
        check(read["r14"] == 0 and read["$2 ="] == HIGH, ("frame or step", index))
        pos = read["$1 ="]
        check(UNIT <= pos < HIGH + UNIT, ("position", index))
        identity = read["r15"], read["rsp"]
        rounds, rem = divmod(pos, UNIT)
        if prior is None:
            first = identity, rem
        else:
            check(first == (identity, rem) and prior > rounds, ("progress", index))
        print(f"sample {index + 1}: remaining={rounds}, residue={rem:#x}")
        prior = rounds

    # Conditional on zero start, no reset and a single prior step size.
    count = (rem * pow(normal, -1, UNIT)) % UNIT
    check((normal * count) % UNIT == rem, "residue")
    print(f"If all prior steps were {normal}: {count} frames modulo {UNIT}.")
    pairs = residues(rem, normal, device)
    check((count, 0) in pairs and sum(b == 0 for _, b in pairs) == 1,
          "normal-only class")
    blocks = [(a, b) for a, b in pairs if a % 512 == 0 and b == 0]
    check(blocks == [(count, 0)], "whole 512-frame blocks")
    print(f"If prior full 512-frame blocks used only these steps: "
          f"{count // 512} normal blocks modulo {UNIT // 512}.")
    print(f"If prior steps were {normal}, {device} or zero: {len(pairs)} classes "
          f"modulo ({UNIT}, {UNIT // device}), first two {pairs[:2]}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--godot", type=Path, required=True)
    parser.add_argument("--snapshots", nargs=4, type=Path, help="ordered valid text stops only")
    args = parser.parse_args()
    image = args.godot.read_bytes()
    check(hashlib.sha256(image).hexdigest() == SHA, "expected official Linux Godot 4.7.2")
    step = arithmetic(image)
    trials(step)
    check_rates(step)
    check_stop_fields()
    if args.snapshots:
        snapshots(args.snapshots, step(), step(rate=44100))
    else:
        print("Conversion only. No historical snapshots supplied.")


if __name__ == "__main__":
    main()
