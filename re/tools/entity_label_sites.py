#!/usr/bin/env python3
"""Identify the EntityDrawer label argument in five original 2.0.60 images.

Only checks static sites. Use entity_label_lifetime.py for executed Linux traces.
"""

import argparse
from collections import defaultdict
from hashlib import sha256

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64, Cs

from arm64_sym import Elf, find_so, pretty
from linux_oracle import REF_DIR
from macos_symbols import Mach, slices
from setup_guard_paths import direct, need
from v2_task_d12_calls import LinuxElf
from windows_machine import WindowsMachine

# Getter, append call, first conversion call in append, AsArg target.
SITES = {
    "linux": (0x4BA4A0, 0x4BAC3B, 0x3EB309, 0x8C04E0),
    "android": (0x4C0084, 0x4C0768, 0x41F4C8, 0x7CE430),
    "windows": (0x1800C9BB0, 0x1800CA374, 0x1800FD94E, 0x180CC8180),
    "x86_64": (0x142290, 0x142A2D, 0x8743B, 0x514470),
    "arm64": (0x1205C0, 0x120CA0, 0x1587F8, 0x448DDC),
}
# The deallocation may refer to different buffers along different paths.
# Only the Linux dynamic check attributes it to the text allocation.
TAGS = (
    "push_outline_color",
    "__rust_alloc",
    "append_text",
    "pop",
    "add_child_full",
    "__rust_dealloc",
    "unreference",
)
LINUX = (0x8B29D0, 0x528060, 0x3EB2F0, 0x8B2C80, 0x8AEFF0, 0x528070, 0x88D750)


def inspect(image, scan, names):
    start, append, first, convert = SITES[image]
    hits = []
    for pc, dst in scan(start):
        if names is None:
            tags = [TAGS[LINUX.index(dst)]] if dst in LINUX else []
        else:
            tags = [tag for tag in TAGS if any(tag in n for n in names[dst])]
        need(len(tags) <= 1, (image, pc, tags))
        if tags:
            hits.append((tags[0], pc, dst))
    (i,) = (i for i, (tag, _, _) in enumerate(hits) if tag == "append_text")
    need(i >= 2 and hits[i][1] == append, (image, hits))
    sequence = hits[i - 2 : i + 7]
    need(
        [t for t, _, _ in sequence] == [*TAGS[:3], "pop", "pop", *TAGS[3:]],
        (image, sequence),
    )
    target = hits[i][2]
    need(next(scan(target)) == (first, convert), (image, "conversion"))
    if names is not None:
        option = (
            "alloc..string..String"
            if image in ("windows", "android")
            else "alloc::string::String"
        )
        need(
            any(
                "get_entity_name_label" in n and "EntityDrawer" in n
                for n in names[start]
            ),
            image,
        )
        need(
            any("RichTextLabel" in n and "append_text" in n for n in names[target]),
            image,
        )
        need(
            any(
                ("RF$" + option in n or "&" + option in n)
                and "AsArg" in n
                and "into_arg" in n
                for n in names[convert]
            ),
            image,
        )
        if image in ("x86_64", "arm64"):
            need(
                any(
                    n.endswith("::append_text::<&alloc::string::String>")
                    for n in names[target]
                ),
                image,
            )
    print(
        image,
        hex(start),
        hex(append),
        "->",
        hex(target),
        "first",
        hex(first),
        "->",
        hex(convert),
    )
    print(" ".join(f"{tag}@{pc:x}" for tag, pc, _ in sequence))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.parse_args()
    if not __debug__:
        ap.error("use Python without -O")
    linux = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    need(
        (0x3C30C1, 0x3C2530) in direct(linux.disasm_fde(0x3C2BC0), linux), "GOT control"
    )
    inspect("linux", lambda pc: direct(linux.disasm_fde(pc), linux), None)
    x86 = Cs(CS_ARCH_X86, CS_MODE_64)
    arm = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    win = WindowsMachine()

    def windows(pc):
        end = min(p for p in win.text if p > pc)
        return direct(x86.disasm(win.rd(pc, end - pc), pc))

    inspect("windows", windows, win.text)
    android = Elf(find_so())
    need(
        sha256(android.data).hexdigest()
        == "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
        "Android SHA-256",
    )
    names, sizes = defaultdict(list), {}
    for name, pc, size in android.symbols():
        if size:
            names[pc].append(pretty(name))
            sizes[pc] = max(sizes.get(pc, 0), size)
    inspect(
        "android", lambda pc: direct(arm.disasm(android.read(pc, sizes[pc]), pc)), names
    )
    blobs = slices()
    need(set(blobs) == {"arm64", "x86_64"}, "both Mac slices required")
    for arch, blob in blobs.items():
        image = Mach(arch, blob, extra_crates=(b"godot", b"__rustc"))
        labels = defaultdict(list)
        for symbol, addrs in image.names.items():
            for addr in addrs:
                labels[addr].append(symbol)
        cs = x86 if arch == "x86_64" else arm
        inspect(arch, lambda pc: direct(cs.disasm(image.span(pc), pc)), labels)


if __name__ == "__main__":
    main()
