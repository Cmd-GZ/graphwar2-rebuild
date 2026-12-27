#!/usr/bin/env python3
"""Check Setup text arguments in four originals and optionally unstripped v0 players.

Static site order only. Use setup_row_handles.py and setup_chat_payload.py for
dynamic checks with synthetic Godot objects.
"""

import argparse
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64, Cs

from arm64_sym import Elf, find_so, pretty
from campaign_dispatch import calls
from linux_oracle import REF_DIR
from macos_symbols import Mach, slices
from player_machine import Machine
from setup_guard_paths import METHODS, direct, need
from v2_task_d12_calls import LinuxElf

# Linux, Android: classify by the actual conversion target. The two Mach-O
# slices and v0 players carry the Rust type in the symbol itself.
KEYS = {
    "update_name": (0x4C1E40, 0x4C6B9C),
    "process": METHODS["process"][:2],
    "force_title_update": METHODS["force_title_update"][:2],
    "leader": (0x4C2B90, 0x4C7840),
    "editable": (0x8B8290, 0x7B3AC4),
    "title": (0x3ED260, 0x421278),
    "label": (0x3EC130, 0x42008C),
    "label_slice": (0x3EC410, 0x420388),
    "string": (0x3EB2F0, 0x41F49C),
    "str": (0x3EB5D0, 0x41F19C),
}
SYMBOLS = {
    "leader": "GraphwarSetupControl>::is_leader_local",
    "editable": "::LineEdit>::set_editable",
    "title": "::LineEdit>::set_text::<&str>",
    "label": "::Label>::set_text::<&alloc::string::String>",
    "label_slice": "::Label>::set_text::<&str>",
    "string": "::RichTextLabel>::append_text::<&alloc::string::String>",
    "str": "::RichTextLabel>::append_text::<&str>",
    "gstring": "::RichTextLabel>::append_text::<&godot_core::builtin::strings::gstring::GString>",
}
PATTERNS = {
    "update_name": ["label"],
    "force_title_update": ["title"],
    "process": ["leader", "leader", "editable", "title", "string", "str", "str", "label"],
}


def check_calls(image, entries, scan, previous=False):
    labels = {pc: k for k, pc in entries.items() if k in SYMBOLS}
    need(len(labels) == len(entries) - len(PATTERNS), ("overlap", image))
    for method, pattern in PATTERNS.items():
        hits = [
            (pc, target, labels[target]) for pc, target in scan(entries[method]) if target in labels
        ]
        if previous and method == "process":
            pattern = pattern[:4] + ["gstring"] * 3 + pattern[7:]
        need([key for _, _, key in hits] == pattern, (image, method, hits))
        print(image, method, " ".join(f"{tag}@{pc:x}->{target:x}" for pc, target, tag in hits))


def check_legacy(idx, image, scan, android=None):
    entries = {key: choices[idx] for key, choices in KEYS.items()}
    conversions = {"str": (0x8B32C0, 0x7B5BE0)[idx], "string": (0x8C04E0, 0x7CE430)[idx]}
    for key, kind in [
        ("title", "str"),
        ("label", "string"),
        ("label_slice", "str"),
        ("string", "string"),
        ("str", "str"),
    ]:
        pc, target = next(scan(entries[key]))
        need(target == conversions[kind], (key, hex(pc), hex(target)))
    if android:
        for key in PATTERNS:
            need(
                any(
                    "GraphwarSetupControl" in n and n.endswith("::" + key)
                    for n in android[entries[key]]
                ),
                ("Android caller", key),
            )
        for key, suffix in [
            ("leader", "is_leader_local"),
            ("editable", "set_editable"),
            ("title", "LineEdit::set_text"),
            ("label", "Label::set_text"),
            ("label_slice", "Label::set_text"),
            ("string", "RichTextLabel::append_text"),
            ("str", "RichTextLabel::append_text"),
        ]:
            need(any(n.endswith(suffix) for n in android[entries[key]]), ("Android target", key))
        for kind, ty in [("str", "str"), ("string", "alloc..string..String")]:
            prefix = "_<$RF$" + ty + " as godot_core..meta..args..as_arg..AsArg<"
            need(
                any(
                    n.startswith(prefix) and n.endswith("gstring..GString>>::into_arg")
                    for n in android[conversions[kind]]
                ),
                ("Android AsArg", kind),
            )
    check_calls(image, entries, scan)


def check_v0(image, symbols, scan, previous=False):
    entries = {}
    for key in PATTERNS:
        hits = {pc for pc, n in symbols if "GraphwarSetupControl" in n and n.endswith("::" + key)}
        need(len(hits) == 1, (image, key, hits))
        entries[key] = hits.pop()
    for key, suffix in SYMBOLS.items():
        hits = {pc for pc, n in symbols if n.endswith(suffix)}
        if not hits and key in ("gstring", "label_slice"):
            continue
        need(len(hits) == 1, (image, key, hits))
        entries[key] = hits.pop()
    check_calls(image, entries, scan, previous)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument("--previous", type=Path, action="append", default=[])
    args = ap.parse_args()
    if not __debug__:
        ap.error("use Python without -O")
    linux = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    need(
        linux.rel[0x9BAC98] == 0x3C2530
        and (0x3C30C1, 0x3C2530) in direct(linux.disasm_fde(0x3C2BC0), linux),
        "GOT control",
    )
    check_legacy(0, "linux", lambda a: direct(linux.disasm_fde(a), linux))
    elf = Elf(find_so())
    need(
        sha256(elf.data).hexdigest()
        == "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
        "Android SHA-256",
    )
    names, sizes = defaultdict(list), {}
    for raw, pc, size in elf.symbols():
        if size:
            names[pc].append(pretty(raw).rsplit("::h", 1)[0])
            sizes[pc] = max(sizes.get(pc, 0), size)
    arm = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    check_legacy(1, "android", lambda a: direct(arm.disasm(elf.read(a, sizes[a]), a)), names)
    for cpu, blob in slices().items():
        mac = Mach(cpu, blob, extra_crates=(b"godot",))
        md = Cs(CS_ARCH_X86, CS_MODE_64) if cpu == "x86_64" else arm
        symbols = [(pc, name) for name, pcs in mac.names.items() for pc in pcs]
        check_v0(cpu, symbols, lambda a: direct(md.disasm(mac.span(a), a)))
    for paths, previous in [(args.player, False), (args.previous, True)]:
        for path in paths:
            m = Machine(path)
            check_v0(path, m.symbols, lambda a: ((pc, t) for pc, _, t in calls(m, a)), previous)


if __name__ == "__main__":
    main()
