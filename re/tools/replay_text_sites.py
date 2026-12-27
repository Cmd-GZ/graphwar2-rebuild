#!/usr/bin/env python3
"""Verify replay row setter instantiations and the static cleanup tail in five original libraries.

Use replay_row_lifetime.py for dynamic branch, buffer and release-order checks.
"""

import argparse
from collections import defaultdict
from hashlib import sha256

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64, Cs

from arm64_sym import Elf, find_so, pretty
from linux_oracle import REF_DIR, SHA256, _require as check
from macos_symbols import Mach, slices
from setup_guard_paths import direct
from v2_task_d12_calls import LinuxElf
from windows_machine import WindowsMachine


def verify(tag, scan, process, label, button, convert, free, unref, rtti=None):
    rows = list(scan(process))
    sites = [(i, pc, dst) for i, (pc, dst) in enumerate(rows) if dst in (label, button)]
    check([t for _, _, t in sites] == [label, label, button], (tag, "setters", sites))
    check(label != button, "same target")
    for method in (label, button):
        pc, dst = next(scan(method))
        check(dst == convert, (tag, "AsArg", hex(pc), hex(dst)))
    # The scene release is preceded by an RTTI check. Static order alone
    # does not say which of the four conditional free calls actually run.
    i = sites[-1][0]
    tail = rows[i + 1 : i + 7]
    check([t for _, t in tail[:4]] == [free] * 4, (tag, "free", tail))
    check(len(tail) == 6 and tail[5][1] == unref, (tag, "scene", tail))
    if rtti is not None:
        check(tail[4][1] == rtti, (tag, "RTTI", tail))
    print(
        tag,
        hex(process),
        "set",
        [hex(pc) for _, pc, _ in sites],
        "into_arg",
        hex(convert),
        "free",
        [hex(pc) for pc, _ in tail[:4]],
        "unref",
        hex(tail[5][0]),
    )


def check_windows():
    win = WindowsMachine()
    md = Cs(CS_ARCH_X86, CS_MODE_64)

    def scan(pc):
        end = min(p for p in win.text if p > pc)
        return direct(md.disasm(win.rd(pc, end - pc), pc))

    for pc, suffix in [
        (0x180176190, "GraphwarReplayScreenControl::process"),
        (0x180145B70, "Label::set_text"),
        (0x1800FF220, "Button::set_text"),
        (0x1801E3160, "___rust_dealloc"),
        (0x1808E47B0, "RefCounted::unreference"),
        (0x180149010, "RawGd<T>::check_rtti"),
    ]:
        check(
            any(pretty(n).rsplit("::h", 1)[0].endswith(suffix) for n in win.text[pc]),
            ("Windows", hex(pc), suffix),
        )
    check(
        any(
            pretty(n).rsplit("::h", 1)[0]
            == "_<$RF$alloc..string..String as godot_core..meta..args..as_arg..AsArg<"
            "godot_core..builtin..strings..gstring..GString>>::into_arg"
            for n in win.text[0x180CC8180]
        ),
        "Windows &String",
    )
    verify(
        "windows",
        scan,
        0x180176190,
        0x180145B70,
        0x1800FF220,
        0x180CC8180,
        0x1801E3160,
        0x1808E47B0,
        rtti=0x180149010,
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.parse_args()
    if not __debug__:
        cli.error("run without -O")

    linux = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    check(sha256(linux.data).hexdigest() == SHA256, "Linux image")

    def x86(pc):
        return direct(linux.disasm_fde(pc), linux)

    check(
        linux.rel[0x9BAC98] == 0x3C2530 and (0x3C30C1, 0x3C2530) in x86(0x3C2BC0),
        "GOT positive control",
    )
    verify("linux", x86, 0x4C6F40, 0x3EC130, 0x3ECCA0, 0x8C04E0, 0x528070, 0x88D750)

    check_windows()
    a = Elf(find_so())
    check(
        sha256(a.data).hexdigest()
        == "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
        "Android image",
    )
    sizes, names = {}, defaultdict(list)
    for raw, pc, size in a.symbols():
        if size:
            sizes[pc] = max(sizes.get(pc, 0), size)
            names[pc].append(pretty(raw).rsplit("::h", 1)[0])
    for pc, suffix in [
        (0x4CB138, "GraphwarReplayScreenControl::process"),
        (0x42008C, "Label::set_text"),
        (0x42097C, "Button::set_text"),
        (0x4D93F4, "___rust_dealloc"),
        (0x7D3AA4, "RefCounted::unreference"),
    ]:
        check(
            any(n.endswith(suffix) for n in names[pc]), ("Android", hex(pc), names[pc])
        )
    check(
        any(
            n.startswith("_<$RF$alloc..string..String as ")
            and n.endswith("..gstring..GString>>::into_arg")
            for n in names[0x7CE430]
        ),
        "Android &String",
    )
    arm = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    verify(
        "android",
        lambda p: direct(arm.disasm(a.read(p, sizes[p]), p)),
        0x4CB138,
        0x42008C,
        0x42097C,
        0x7CE430,
        0x4D93F4,
        0x7D3AA4,
    )

    for cpu, blob in slices().items():
        mac = Mach(cpu, blob, extra_crates=(b"godot", b"___rustc"))
        md = Cs(CS_ARCH_X86, CS_MODE_64) if cpu == "x86_64" else arm

        def one(tail):
            (entry,) = {
                p
                for n, addresses in mac.names.items()
                if n.endswith(tail)
                for p in addresses
            }
            return entry

        verify(
            cpu,
            lambda pc: direct(md.disasm(mac.span(pc), pc)),
            one("::GraphwarReplayScreenControl>::process"),
            one("::Label>::set_text::<&alloc::string::String>"),
            one("::Button>::set_text::<&alloc::string::String>"),
            one(
                "<&alloc::string::String as godot_core::meta::args::as_arg::AsArg<godot_core::builtin::strings::gstring::GString>>::into_arg"
            ),
            one("__rustc::__rust_dealloc"),
            one("::RefCounted>::unreference"),
        )


if __name__ == "__main__":
    main()
