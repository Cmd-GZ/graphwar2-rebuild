#!/usr/bin/env python3
"""Check the setup controller's static call sites in four original 2.0.60 images.

Address order includes alternative branches and unwind paths. It is not a trace.
"""

import argparse
import re
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64, Cs

from linux_oracle import REF_DIR
from arm64_sym import Elf, find_so, pretty
from macos_symbols import Mach, slices
from v2_task_d12_calls import LinuxElf

# Linux x86_64, Android arm64, macOS x86_64, macOS arm64
METHODS = {
    "on_text_change": (0x4C27F0, 0x4C74E0, 0x144930, 0x122898),
    "on_chat_submitted": (0x4C44B0, 0x4C8AEC, 0x146510, 0x123E9C),
    "force_title_update": (0x4C4850, 0x4C8E54, 0x1468A0, 0x124204),
    "on_visibility_change": (0x4C4BA0, 0x4C91E4, 0x146BF0, 0x124584),
    "connect_entry_buttons": (0x4C4C20, 0x4C9270, 0x146C70, 0x124610),
    "ready": (0x4CF670, 0x4CCEB8, 0x152ED0, 0x12EFE4),
    "process": (0x4D3180, 0x4D00A8, 0x155750, 0x130E80),
}
SYMS = {
    "base_mut": (0x4B1640, 0x4B5710, 0x160F80, 0x13AF80),
    "guard_drop": (0x47FB90, 0x4B490C, 0x196080, 0x378D0),
    "owned_cast": (0x447E20, 0x47D134, 0x242A0, 0x13DD60),
    "root": (0x3AB590, 0x3A238C, 0x111040, 0x154384),
    "root_bind": (0x4095A0, 0x385D38, 0x6B580, 0x5BE34),
    "defer": (0x39FE10, 0x36BA98, 0x5D510, 0x52044),
    "variant_drop": (0x8AA2C0, 0x7D2980, 0x513390, 0x447C68),
    "weak": (0x44AC60, 0x47F67C, 0x39610, 0x14F7D4),
    "make": (0x4362F0, 0x36DB18, 0xE9560, 0x1586C8),
    "connect": (0x3A0FB0, 0x36DDD8, 0x59630, 0x4E3F0),
    "cast": (0x44C270, 0x480264, 0x24DA0, 0x13E72C),
    "team": (0x3AAFA0, 0x3A2014, 0x111420, 0x1546FC),
    "list": (0x3AB890, 0x3A1E4C, 0x111220, 0x154534),
    "ip": (0x3AB290, 0x3A2554, 0x111520, 0x1547E0),
}
FRAGMENTS = {
    "base_mut": ["WithBaseField", "::base_mut"],
    "guard_drop": ["InaccessibleGuard<", "Drop>::drop"],
    "owned_cast": ["Gd<", "::owned_cast"],
    "root": ["GraphwarNodes", "::get_node_by_name"],
    "root_bind": ["RawGd<", ">::bind"],
    "defer": ["Object", "::call_deferred"],
    "variant_drop": ["Variant", "Drop>::drop"],
    "weak": ["Gd<", "::from_obj_sys_weak"],
    "make": ["Callable", "::from_object_method"],
    "connect": ["Object", "::connect"],
    "cast": ["Gd<", "::cast"],
}
for tag in ["team", "list", "ip"]:
    FRAGMENTS[tag] = FRAGMENTS["root"]
MAC_EXTRA = {
    "base_mut": "GraphwarSetupControl as",
    "guard_drop": "GraphwarSetupControl>",
    "root": "GraphwarRootNode>",
    "root_bind": "GraphwarRootNode>",
    "defer": "::<&str>",
    "make": "Control, &str>",
    "weak": "Control>",
    "owned_cast": "Node>",
    "cast": "GraphwarSetupControl>",
    "team": "VBoxContainer>",
    "list": "HBoxContainer>",
    "ip": "Label>",
}
PREFIX = "base_mut owned_cast root guard_drop root_bind"
PATTERNS = {
    "on_visibility_change": "base_mut defer variant_drop guard_drop guard_drop",
    "connect_entry_buttons": PREFIX + " owned_cast" * 4 + " guard_drop",
    "ready": "base_mut guard_drop owned_cast root root_bind root_bind owned_cast "
    "weak make connect weak make base_mut connect guard_drop"
    + " owned_cast" * 7
    + " cast weak weak weak weak make connect cast cast guard_drop guard_drop",
    "process": PREFIX + " root_bind weak base_mut base_mut owned_cast team guard_drop "
    "owned_cast owned_cast team guard_drop owned_cast base_mut owned_cast list guard_drop "
    "weak base_mut owned_cast ip" + " guard_drop" * 6,
}


def need(cond, detail):
    if not cond:
        raise ValueError(detail)


def ready_callbacks(symbols):
    """Match direct ready closures only, excluding glue and nested adapters."""
    slots = defaultdict(set)
    for pc, name in symbols:
        if "GraphwarSetupControl" not in name:
            continue
        match = re.search(r">::ready::\{closure#(\d+)\}$", name)
        if match:
            slots[int(match[1])].add(pc)
    if set(slots) != set(range(8)) or any(len(pcs) != 1 for pcs in slots.values()):
        raise ValueError(f"expected one setup ready callback per ordinal 0..7, got {dict(slots)}")
    callbacks = [next(iter(slots[i])) for i in range(8)]
    if len(set(callbacks)) != 8:
        raise ValueError(f"setup ready callbacks share addresses: {callbacks}")
    return callbacks


def check_names(names, arch):
    if arch >= 2:
        cbs = ready_callbacks((pc, name) for pc, group in names.items() for name in group)
        pair = ((0x138300, 0x138B70), (0x1157B0, 0x115F08))[arch - 2]
        need((cbs[5], cbs[7]) == pair, (arch, cbs))
    for method, pcs in METHODS.items():
        need(
            any("GraphwarSetupControl" in s and s.endswith("::" + method) for s in names[pcs[arch]]),
            (method, arch),
        )
    for key, addrs in SYMS.items():
        parts = FRAGMENTS[key] + ([MAC_EXTRA[key]] if arch >= 2 and key in MAC_EXTRA else [])
        names_here = names[addrs[arch]]
        need(any(all(p in s for p in parts) for s in names_here), (key, arch, names_here))
        if key == "guard_drop":
            need(
                len(names_here) == 11 and all("InaccessibleGuard" in s for s in names_here),
                ("guard aliases", arch),
            )
            if arch >= 2:
                need(len(set(names_here)) == 11, ("distinct guard types", arch))


def direct(code, elf=None):
    for i in code:
        if i.mnemonic not in ("call", "bl"):
            continue
        if i.op_str.lstrip("#").startswith("0x"):
            yield i.address, int(i.op_str.lstrip("#"), 16)
        elif elf and (slot := elf.rip_target(i)) is not None and slot in elf.rel:
            yield i.address, elf.rel[slot]


def check_linux(elf):
    need(
        elf.rel[0x9BAC98] == 0x3C2530 and (0x3C30C1, 0x3C2530) in direct(elf.disasm_fde(0x3C2BC0), elf),
        "GOT control",
    )
    need(elf.rel[0x9BA720] == SYMS["variant_drop"][0], "Variant drop slot")
    need(0x462330 in elf.callees_of(0x4B1640), "guard acquisition")
    need(
        {(Path(p).name, line) for p, line, _ in elf.fn_locations(0x4B1640)} == {("traits.rs", 521)},
        "base_mut source",
    )
    need(
        {(Path(p).name, line) for p, line, _ in elf.fn_locations(0x47FB90)}
        == {("guards.rs", 250), ("guards.rs", 252)},
        "guard_drop source",
    )

    def literals(pc, call, values):
        code = elf.disasm_fde(pc)
        for site, val in zip([p for p, dst in direct(code, elf) if dst == call], values, strict=True):
            need(
                any(
                    site - 64 < i.address < site
                    and i.mnemonic == "lea"
                    and (src := elf.rip_target(i))
                    and elf.rd(src, len(val)) == val
                    for i in code
                ),
                (hex(site), val),
            )

    literals(0x4C4BA0, 0x39FE10, [b"force_title_update"])
    literals(0x4CF670, 0x4362F0, [b"on_text_change", b"on_visibility_change", b"on_chat_submitted"])
    literals(0x4CF670, 0x3A0FB0, [b"text_changed", b"visibility_changed", b"text_submitted"])
    literals(0x4D3180, 0x3AAFA0, [b"Team1Container", b"Team2Container"])
    literals(0x4D3180, 0x3AB890, [b"PlayerListContainer"])
    literals(0x4D3180, 0x3AB290, [b"GameIpLabel"])
    for method, pcs in METHODS.items():
        if method != "on_visibility_change":
            literals(pcs[0], 0x3AB590, [b"GraphwarRootNode"])
    need(
        any(
            i.mnemonic == "lea" and (p := elf.rip_target(i)) and elf.rd(p, 19) == b"Objectcall_deferred"
            for i in elf.disasm_fde(0x39FE10)
        ),
        "Object::call_deferred",
    )


def verify(arch, label, disasm, elf=None, *, trace=False):
    symbols = {v[arch]: k for k, v in SYMS.items()}
    total, bases = 0, 0
    for name, pcs in METHODS.items():
        calls = [(pc, symbols[t]) for pc, t in direct(disasm(pcs[arch]), elf) if t in symbols]
        keys = [k for _, k in calls]
        need(keys == PATTERNS.get(name, PREFIX + " guard_drop").split(), (label, name, keys))
        total += len(calls)
        bases += keys.count("base_mut")
        if trace:
            print(label, name, hex(pcs[arch]), " ".join(f"{tag}@{pc:x}" for pc, tag in calls), sep="\t")
    need((total, bases) == (97, 12), (label, total, bases))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    elf = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    check_linux(elf)
    verify(0, "linux", elf.disasm_fde, elf, trace=args.trace)
    android = Elf(find_so())
    need(
        sha256(android.data).hexdigest()
        == "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
        "Android SHA-256",
    )
    names, lengths = defaultdict(list), {}
    for raw, va, length in android.symbols():
        if length:
            names[va].append(pretty(raw).rsplit("::h", 1)[0])
            lengths[va] = max(lengths.get(va, 0), length)
    check_names(names, 1)
    arm = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    verify(1, "android", lambda a: arm.disasm(android.read(a, lengths[a]), a), trace=args.trace)
    both = slices()
    for idx, cpu in enumerate(("x86_64", "arm64"), 2):
        mac = Mach(cpu, both[cpu], extra_crates=(b"godot",))
        names = defaultdict(list)
        for symbol, pcs in mac.names.items():
            for pc in pcs:
                names[pc].append(symbol)
        check_names(names, idx)
        md = Cs(CS_ARCH_X86, CS_MODE_64) if idx == 2 else arm
        verify(idx, "mac-" + cpu, lambda a, md=md, mac=mac: md.disasm(mac.span(a), a), trace=args.trace)
    if not args.trace:
        print(
            "OK each of 4 images has 7 methods and 97 selected static call sites, including 12 base_mut"
        )


if __name__ == "__main__":
    main()
