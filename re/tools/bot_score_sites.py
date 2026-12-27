#!/usr/bin/env python3
"""Pinned 2.0.60 direct callers and result stores. No instruction execution."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN

from crossarch_emu import elf_sections
from linux_oracle import REF_DIR, SHA256, _require as check
from macos_symbols import Mach, slices
from macos_worker_check import AI

ANDROID_SHA = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
NAMES = (
    AI + "score_function",
    AI + "calculate_functions",
    AI + "calculate_functions_old",
    "<graphwarrust::math_function::MathFunction>::simplify_recursive",
)

# Validate zero extension or UCVTF for penetration, signed conversions for
# effective hits, and the destination registers. This does not type the source.
PINS = {
    "linux": {
        0x51B093: "mov ecx, esi",
        0x51B098: "cvtsi2sd xmm1, rcx",
        0x51B0AD: "cvtsi2sd xmm1, eax",
        0x51B10D: "movsd qword ptr [rcx], xmm1",
        0x51B111: "mov dword ptr [rcx + 0x10], eax",
        0x51B114: "mov dword ptr [rcx + 0x14], esi",
        0x51B11D: "movsd qword ptr [rcx + 8], xmm0",
    },
    "x86_64": {
        0xB3752: "mov ecx, ebx",
        0xB3757: "cvtsi2sd xmm1, rcx",
        0xB376E: "cvtsi2sd xmm1, eax",
        0xB37CE: "movsd qword ptr [rcx], xmm1",
        0xB37D2: "mov dword ptr [rcx + 0x10], eax",
        0xB37D5: "mov dword ptr [rcx + 0x14], ebx",
        0xB37DD: "movsd qword ptr [rcx + 8], xmm0",
    },
    "arm64": {
        0xD20D0: "ucvtf d2, w25",
        0xD20E8: "scvtf d2, w8",
        0xD2138: "stp w8, w25, [x9, #0x10]",
        0xD2140: "stp d0, d9, [x9]",
    },
    "android": {
        0x4125A0: "ucvtf d2, w24",
        0x4125EC: "scvtf d3, w8",
        0x412620: "stp w8, w24, [x9, #0x10]",
        0x412628: "stp d0, d9, [x9]",
    },
}


def elf(path: Path, sha, locations, sizes):
    data = path.read_bytes()
    check(sha256(data).hexdigest() == sha, "ELF identity")
    (text,) = (r for r in elf_sections(data) if r["name"] == ".text")
    for pc, size in zip(locations, sizes, strict=True):
        delta = pc - text["va"]
        check(0 <= delta <= text["size"] - size, hex(pc))
        start = text["off"] + delta
        yield data[start : start + size]


def images():
    linux = (0x51A750, 0x51B440, 0x51D080, 0x4EBBE0)
    android = (0x411DDC, 0x412900, 0x413DA0, 0x44552C)
    yield (
        "linux",
        linux,
        list(
            elf(
                REF_DIR / "upstream/libgraphwarrust.so",
                SHA256,
                linux[:3],
                (0x51B440 - 0x51A750, 0x51D080 - 0x51B440, 0x51EB90 - 0x51D080),
            )
        ),
    )
    yield (
        "android",
        android,
        list(
            elf(
                REF_DIR / "steam/android-2.0.60/libgraphwarrust.so",
                ANDROID_SHA,
                android[:3],
                (2852, 5280, 5048),
            )
        ),
    )
    for arch, data in slices().items():
        mach = Mach(arch, data)
        locations = tuple(mach.one(name) for name in NAMES)
        yield arch, locations, [mach.span(a) for a in locations[:3]]


def verify(name, locations, spans):
    cs = (
        Cs(CS_ARCH_X86, CS_MODE_64)
        if name in ("linux", "x86_64")
        else Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    )
    score, normal, ode, simplify = locations
    actual = {pc: f"{op} {arg}" for pc, _, op, arg in cs.disasm_lite(spans[0], score)}
    for pc, expected in PINS[name].items():
        check(actual.get(pc) == expected, (name, hex(pc), expected, actual.get(pc)))
    sites = []
    for addr, span, pattern in (
        (normal, spans[1], "SFSFFFF"),
        (ode, spans[2], "SFFFS"),
    ):
        calls = []
        for pc, _, op, arg in cs.disasm_lite(span, addr):
            target = arg.lstrip("#")
            if op in ("call", "bl") and target.startswith("0x"):
                entry = int(target, 16)
                if entry in (score, simplify):
                    calls.append(("F" if entry == score else "S", hex(pc)))
        check("".join(tag for tag, _ in calls) == pattern, (name, hex(addr), calls))
        sites.append(calls)
    return sites


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    checked = set()
    for name, locations, spans in images():
        calls = verify(name, locations, spans)
        print(name, len(PINS[name]), "instructions", calls)
        checked.add(name)
    check(checked == PINS.keys())


if __name__ == "__main__":
    main()
