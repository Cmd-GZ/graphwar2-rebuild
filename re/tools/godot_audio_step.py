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

    def step(rate=16000, pitch=1, speed=1, output=44100):
        uc.reg_write(MX, 0x1F80)
        uc.reg_write(SP, STACK)
        uc.reg_write(X0, bits(rate))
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


def snapshots(files, normal):
    """Read only selected GDB fields. Require the same playback, frame and stack."""
    prior = None
    for index, path in enumerate(files):
        text = path.read_text()

        def read(field):
            match = re.search(r"^" + re.escape(field) + r"\s+(0x[0-9a-f]+)\b", text, re.M)
            check(match is not None, ("missing field", index, field))
            return int(match[1], 16)

        pc = read("rip")
        check(pc in {0x3AF406C, 0x3AF403B}, ("not a refill stop", index))
        check(read("r14") == 0 and read("$2 =") == HIGH, ("frame or step", index))
        pos = read("$1 =")
        check(UNIT <= pos < HIGH + UNIT, ("position", index))
        identity = read("r15"), read("rsp")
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
    if args.snapshots:
        snapshots(args.snapshots, step())
    else:
        print("Conversion only. No historical snapshots supplied.")


if __name__ == "__main__":
    main()
