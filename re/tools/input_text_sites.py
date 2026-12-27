#!/usr/bin/env python3
"""Check LineEdit and offset Label setter calls in five GraphwarFunctionInput images."""

import argparse
from hashlib import sha256

from arm64_sym import Elf, find_so, pretty
from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64, Cs
from linux_oracle import REF_DIR
from macos_symbols import Mach, slices
from setup_guard_paths import direct, need
from v2_task_d12_calls import LinuxElf
from windows_machine import WindowsMachine


def inspect(image, scan, sites, names=None, conversions=None):
    proc, update, edit, blank, filled = sites
    if names is not None:
        for pc, method in ((proc, "process"), (update, "force_update_cb")):
            need(
                any(
                    "GraphwarFunctionInput" in n and n.endswith("::" + method)
                    for n in names[pc]
                ),
                (image, method),
            )
    for p, control, kind in (
        (edit, "LineEdit", "str"),
        (blank, "Label", "str"),
        (filled, "Label", "alloc::string::String"),
    ):
        if conversions is not None:
            call, into = next(scan(p))
            need(into == conversions[kind], (image, hex(p), hex(into)))
            print(image, hex(p), "conversion", hex(call), hex(into))
            if names is not None:
                need(
                    any(n.endswith(f"{control}::set_text") for n in names[p]),
                    (image, control),
                )
                fragment = (
                    "_<$RF$"
                    + kind.replace("::", "..")
                    + " as godot_core..meta..args..as_arg..AsArg<"
                )
                need(
                    any(
                        n.startswith(fragment)
                        and n.endswith("gstring..GString>>::into_arg")
                        for n in names[into]
                    ),
                    (image, kind),
                )
        else:
            suffix = f"::{control}>::set_text::<&{kind}>"
            need(any(n.endswith(suffix) for n in names[p]), (image, suffix))
    for start, want in ((proc, [edit] * 4), (update, [blank, filled])):
        calls = [(p, t) for p, t in scan(start) if t in (edit, blank, filled)]
        need([t for p, t in calls] == want, (image, hex(start), calls))
        print(image, hex(start), " ".join(f"{p:#x}->{t:#x}" for p, t in calls))


def check_windows():
    win = WindowsMachine()
    md = Cs(CS_ARCH_X86, CS_MODE_64)

    def scan(pc):
        end = min(p for p in win.text if p > pc)
        return direct(md.disasm(win.rd(pc, end - pc), pc))

    sites = (0x180041EC0, 0x180036070, 0x1800FF940, 0x180145F00, 0x180145B70)
    into = {"str": 0x180C2E060, "alloc::string::String": 0x180CC8180}
    names = {
        pc: [pretty(raw).rsplit("::h", 1)[0] for raw in win.text[pc]]
        for pc in (*sites, *into.values())
    }
    inspect("windows", scan, sites, names, into)
    # Both frees after the formatted setter are conditional on capacity.
    calls = list(scan(sites[1]))
    i = calls.index((0x180036AB2, sites[4]))
    free = 0x1801E3160
    need(
        any(n.endswith("___rust_dealloc") for n in win.text[free])
        and calls[i + 1 : i + 3] == [(0x180036ACD, free), (0x180036AF1, free)],
        ("windows", "offset cleanup"),
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    linux = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    need(
        linux.rel[0x9BAC98] == 0x3C2530
        and (0x3C30C1, 0x3C2530) in direct(linux.disasm_fde(0x3C2BC0), linux),
        "GOT control",
    )
    inspect(
        "linux",
        lambda p: direct(linux.disasm_fde(p), linux),
        (0x4FD4A0, 0x4F2200, 0x3ED260, 0x3EC410, 0x3EC130),
        conversions={"str": 0x8B32C0, "alloc::string::String": 0x8C04E0},
    )
    check_windows()
    android = Elf(find_so())
    need(
        sha256(android.data).hexdigest()
        == "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
        "Android SHA-256",
    )
    names, sizes = {}, {}
    for raw, pc, size in android.symbols():
        if size:
            names.setdefault(pc, []).append(pretty(raw).rsplit("::h", 1)[0])
            sizes[pc] = max(sizes.get(pc, 0), size)
    arm = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    inspect(
        "android",
        lambda p: direct(arm.disasm(android.read(p, sizes[p]), p)),
        (0x4547A0, 0x44AC3C, 0x421278, 0x420388, 0x42008C),
        names,
        {"str": 0x7B5BE0, "alloc::string::String": 0x7CE430},
    )
    versions = {
        "x86_64": (0xA1F00, 0x9C8B0, 0x88FB0, 0x881F0, 0x87E80),
        "arm64": (0xC921C, 0xC4214, 0x5176C, 0x110634, 0x110338),
    }
    blobs = slices()
    need(set(blobs) == set(versions), "both macOS slices")
    for cpu, blob in blobs.items():
        image = Mach(cpu, blob, extra_crates=(b"godot",))
        md = Cs(CS_ARCH_X86, CS_MODE_64) if cpu == "x86_64" else arm
        names = {}
        for name, pcs in image.names.items():
            for pc in pcs:
                names.setdefault(pc, []).append(name)
        inspect(
            cpu, lambda p: direct(md.disasm(image.span(p), p)), versions[cpu], names
        )


if __name__ == "__main__":
    main()
