#!/usr/bin/env python3
"""Locate the four raw-text calls and check references to the two PE-only getters.

Static evidence only. Missing out-of-line calls do not rule out inlining.
All PE addresses printed by this tool are preferred VAs.
"""

import argparse
from hashlib import sha256
import re
from struct import pack, unpack_from, iter_unpack
import subprocess

import capstone as cs
from linux_oracle import REF_DIR, SHA256, _require as check
from loc_xrefs import Elf, parse_eh_frame
from macos_symbols import Mach, slices
from module_container_oracle import ANDROID
from naming_android import Elf64
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256, PE

OLD = "05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540"
ROOT = "graphwarrust::graphwar_function_manager::"
DATA = ROOT + "GraphwarFunctionData::"
MGR = ROOT + "GraphwarFunctionManager::"
EXTRA = ("get_corrected_function_text", "get_function_update_tick")
RAW = MGR + "get_function_text"
CALLERS = (
    "<graphwarrust::graphwar_function_input::GraphwarFunctionInput as godot_core::gen::classes::line_edit::re_export::ILineEdit>::process",
    "graphwarrust::graphwar_play_screen_control::GraphwarPlayScreenControl::process",
    "graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager::fire_functions",
)
COLUMNS = (*CALLERS, RAW)
# Calls by input, play and fire. Then the owner's lookup and the selected string.
PINS = {
    "Linux": ((0x4FDB9C, 0x4FDC25, 0x3DD50C, 0x471173), (0x4566C4, 0x456700)),
    "Android": ((0x454D6C, 0x454DDC, 0x3E25C0, 0x4A7358), (0x48910C, 0x489158)),
    "x86_64": ((0xA2623, 0xA2800, 0x99E8D, 0x181A3A), (0x13F2FF, 0x13F33A)),
    "arm64": ((0xC9800, 0xC9994, 0xC1A94, 0x882D8), (0xA0C40, 0xA0C8C)),
    "Windows": (
        (0x1800425DA, 0x18004266B, 0x180195E3D, 0x180056763),
        (0x1800D939D, 0x1800D93E3),
    ),
    "early2026": (
        (0x18016F2FF, 0x18016F3CF, 0x1801099B9, 0x180058017),
        (0x18007D0FC, 0x18007D170),
    ),
}
X86 = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
ARM = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_LITTLE_ENDIAN)


def symbols(path):
    rows = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
    return [
        (int(a, 16), s)
        for a, s in re.findall(r"^([0-9a-f]+) [tT] (.*)$", rows, re.M)
        if "graphwarrust" in s
    ]


def inventory(label, table, pe=False):
    # Preserve aliases sharing a code address. Reject any newly found wrapper.
    wanted = {
        DATA + "get_function",
        DATA + "get_function_fade_on_tick",
        MGR + "get_function",
        *COLUMNS,
    }
    if pe:
        wanted.update(
            DATA + x for x in (*EXTRA, "get_function_text", "get_function_active_tick")
        )
    keep = {
        name: a for a, name in table if name in wanted or any(x in name for x in EXTRA)
    }
    check(set(keep) == wanted, (label, "methods", set(keep) ^ wanted))
    for name in wanted:
        check(sum(s == name for _, s in table) == 1, (label, name))
    return keep


def raw_calls(label, symbols, read):
    want, loads = PINS[label]
    dis = ARM if label in ("Android", "arm64") else X86
    body = symbols[RAW]
    calls = []
    for k, name in enumerate(CALLERS):
        start = symbols[name]
        found = tuple(
            a
            for a, _, op, x in dis.disasm_lite(read(start), start)
            if op in ("bl", "call") and x.lstrip("#") == hex(body)
        )
        check(found == (want[:2] if not k else (want[k + 1],)), (label, name, found))
        calls.extend(found)
    code = {a: op + " " + x for a, _, op, x in dis.disasm_lite(read(body), body)}
    check(
        any(
            s.startswith(("imul ", "mov w")) and s.endswith("0x78")
            for s in code.values()
        ),
        (label, "lookup stride"),
    )
    # Signed offsets from one past the 120-byte bucket. Raw string at +32.
    for pc, off in zip(loads, ("0x78", "0x58"), strict=True):
        check(re.search(r"\[[^\]]*-\s*" + off + r"\]", code[pc]), (label, pc, code[pc]))
    print(
        label, "raw", hex(body), "calls", *map(hex, calls), "key/text", *map(hex, loads)
    )
    return calls


def relative(blob, base, keys):
    """Every possible trailing disp32 targeting a known entry in this section."""
    # A span below 32 MiB limits the high byte to 00, 01, fe or ff.
    check(
        0 < len(blob) <= 0x2000000 and all(base <= p < base + len(blob) for p in keys),
        "PE text span",
    )
    hits = {pc: [] for pc in keys}
    for m in re.finditer(rb"[\x00\x01\xfe\xff]", blob):
        end = m.end()
        if end < 4:
            continue
        pc = base + end + unpack_from("<i", blob, end - 4)[0]
        if pc in hits:
            hits[pc].append(base + end - 4)
    return hits


def pe_edges(label, pe, table, key, calls, spans, old):
    base = pe.image_base

    def va(pc, n):
        return pe.read(pc - base, n)

    direct = key[RAW]
    callbacks = "graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager::handle_function_points"
    [callback] = [p for p, name in table if name == callbacks]
    [drop] = [
        p
        for p, name in table
        if name == "core::ptr::drop_in_place<core::cell::RefCell<" + MGR[:-2] + ">>"
    ]
    extras = [
        key[DATA + x] for x in (*EXTRA, "get_function_text", "get_function_active_tick")
    ]
    check(
        extras
        == (
            [0x18007C0D0, 0x18007C2C0, 0x18007BFD0, 0x18007C390]
            if old
            else [0x1800D8840, 0x1800D8650, 0x1800D83A0, 0x1800D8580]
        ),
        label,
    )
    sections = {
        s["name"]: (base + s["vaddr"], pe.read(s["vaddr"], s["rawsize"]))
        for s in pe.sections
        if s["rawsize"]
    }
    addr, text = sections[".text"]
    rel = relative(text, addr, [direct, callback, *extras])
    check(rel[direct] == sorted(p + 1 for p in calls), "direct positive")
    lea = (0x18004823C, 0x180054852) if old else (0x18005CC02, 0x1800620BC)
    check(
        rel[callback] == [p + 3 for p in lea]
        and all(va(p, 3) == b"\x48\x8d\x15" for p in lea),
        "LEA positive",
    )

    def refs(value):
        return [
            (name, a + m.start())
            for name, (a, data) in sections.items()
            for m in re.finditer(re.escape(value), data)
        ]

    slot = 0x181593550 if old else 0x1814CC140
    check(refs(pack("<Q", drop)) == [(".rdata", slot)], "data pointer positive")
    for pc in extras:
        # Padding between neighboring unwind ranges can end with a zero dword.
        prev = max(v for v in spans.values() if v <= pc)
        gap = va(prev, pc - prev) if prev < pc else b""
        if rel[pc]:
            check(
                rel[pc] == [pc - 4]
                and len(gap) >= 4
                and [(size, op) for _, size, op, _ in X86.disasm_lite(gap, prev)]
                == [(len(gap), "nop")],
                ("unexpected rel32", pc, rel[pc]),
            )
        check(
            not any(
                va(p, 2) == bytes((0xEB, (pc - p - 2) & 255))
                for p in range(pc - 129, pc + 127)
            ),
            ("short jump", pc),
        )
        check(not refs(pack("<Q", pc)), ("absolute", pc))
        # All section-relative hits must be .pdata begin/end addresses.
        rvas = refs(pack("<I", pc - base))
        check(
            pc in spans
            and rvas
            and all(
                name == ".pdata" and (site - sections[name][0]) % 12 in (0, 4)
                for name, site in rvas
            ),
            ("RVA", pc, rvas),
        )
    print(
        label,
        "no matching calls, trailing disp32 or VA64 pointers to",
        *map(hex, extras),
        "controls",
        hex(callback),
        hex(slot),
    )


def windows(old):
    path = DEFAULT_DLL.with_name("graphwarrust-early2026.dll") if old else DEFAULT_DLL
    pe = PE(path)
    check(sha256(pe.data).hexdigest() == (OLD if old else ORIGINAL_SHA256), path)
    name = "early2026" if old else "Windows"
    table = symbols(path)
    key = inventory(name, table, pe=True)
    base = pe.image_base
    spans = {
        a + base: b + base for a, b, _ in iter_unpack("<III", pe.read(*pe.data_dirs[3]))
    }
    calls = raw_calls(name, key, lambda p: pe.read(p - base, spans[p] - p))
    pe_edges(name, pe, table, key, calls, spans, old)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    for old in (False, True):
        windows(old)
    arm = REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"
    el = Elf64(arm)
    check(sha256(el.data).hexdigest() == ANDROID, arm)
    table = inventory("Android", symbols(arm))
    sizes = {r["value"]: r["size"] for r in el.symtab() if r["size"]}
    raw_calls("Android", table, lambda p: el.read(p, sizes[p]))
    for arch, d in slices().items():
        m = Mach(arch, d)
        names = [
            (v, re.sub(r"^<(graphwarrust::[\w:]+)>::", r"\1::", s))
            for s, values in m.names.items()
            for v in values
        ]
        raw_calls(arch, inventory(arch, names), m.span)
    # No symbol claim for the stripped Linux build. Bound the same four entries by FDE.
    so = REF_DIR / "upstream/libgraphwarrust.so"
    el = Elf(so)
    check(sha256(el.data).hexdigest() == SHA256, so)
    s = el.sec(".eh_frame")
    spans = dict(parse_eh_frame(el.read(s["addr"], s["size"]), s["addr"]))
    got = el.relative_relocs()
    insn = el.read(0x3C30C1, 6)
    slot = 0x3C30C7 + unpack_from("<i", insn, 2)[0]
    check(
        insn[:2] == b"\xff\x15" and slot == 0x9BAC98 and got[slot] == 0x3C2530,
        "GOT positive",
    )
    check(0x4565F0 not in got.values(), "review indirect references")
    table = dict(zip(COLUMNS, (0x4FD4A0, 0x3DCBB0, 0x470EB0, 0x4565F0), strict=True))
    raw_calls("Linux", table, lambda p: el.read(p, spans[p]))


if __name__ == "__main__":
    main()
