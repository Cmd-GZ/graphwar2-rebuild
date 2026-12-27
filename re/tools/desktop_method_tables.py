#!/usr/bin/env python3
"""Static gdext controls. No specimen is loaded by the OS or executed."""

import argparse
import json
import re
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

import capstone as cs
import win_names
from macos_history import load
from macos_symbols import Mach
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256

EARLY = "05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540"
CLASS = r"AudioStreamPlayer(?:>::|10)is_playing"
OBJECT = r"Object(?:>::|8)is_class"
CONTROL = r"Control(?:>::|15)grab_focus_full"
LOOKUP = r"hashbrown.*rustc_entry"
LOAD = r"godot_ffi.*toolbox(?:17|::)load_class_method"
INIT = r"^godot_ffi::initialize$|^_ZN9godot_ffi10initialize17h"
TOOLS = r"UtilityFunctionTable(?:>::|4)load"
LIFE = r"BuiltinLifecycleTable(?:>::|4)load"
KEY = r"godot_ffi::extras::lazy_keys::"
FULL = r"gdext-067f4b88e7bd088f/477501f/godot-ffi/src/binding/single_threaded.rs"
SIGNATURES = [
    ("AudioStreamPlayer", "is_playing"),
    ("Control", "grab_focus"),
    ("Object", "is_class"),
]


def one(xs):
    (x,) = xs
    return x


def api(sources, version):
    d = json.loads(
        (sources / f"prebuilt/src/{version}/extension_api.json").read_bytes()
    )
    keys = {
        (c["name"], m["name"]): m["hash"]
        for c in d["classes"]
        for m in c.get("methods", [])
        if "hash" in m
    }
    return [keys[k] for k in SIGNATURES], [
        m for m in d["utility_functions"] if m["name"] != "instance_from_id"
    ]


class Image:
    def __init__(self, specimen, win=False):
        self.arm = not win and specimen.arch == "arm64"
        self.md = (
            cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_LITTLE_ENDIAN)
            if self.arm
            else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        )
        self.md.detail = True
        self.names = defaultdict(set)
        if win:
            pe = win_names.PE(specimen)
            self.data = pe.data
            assert sha256(pe.data).hexdigest() == (
                ORIGINAL_SHA256 if specimen == DEFAULT_DLL else EARLY
            )
            assert pe.image_base == 0x180000000 and pe.machine == 0x8664
            text = pe.sec(".text")
            for name, offset, idx, *_ in pe.symbols():
                if idx == text["idx"]:
                    self.names[name].add(text["vaddr"] + offset)
            unwind = dict(pe.pdata_funcs())
            self.span = lambda a: pe.read(pe.image_base + a, unwind[a] - a)
            self.read = lambda a, n: pe.read(pe.image_base + a, n)
            self.rva = lambda off: pe.off2va(off) - pe.image_base
        else:
            m = Mach(specimen.arch, specimen.data, extra_crates=(b"godot",))
            self.data, self.names, self.span = m.data, m.names, m.span
            self.read = lambda a, n: self.data[a : a + n]
            self.rva = lambda off: off

    def find(self, pattern):
        return sorted(
            {a for n in self.names if re.search(pattern, n) for a in self.names[n]}
        )

    def ins(self, at):
        return list(self.md.disasm(self.span(at), at))

    def refs(self, block):
        for i, j in zip(block, block[1:]):
            if i.mnemonic == "lea" and i.operands[1].mem.base == cs.x86.X86_REG_RIP:
                yield i.address, i.address + i.size + i.operands[1].mem.disp
            if i.mnemonic == "adr":
                yield i.address, i.operands[1].imm
            if (
                i.mnemonic == "adrp"
                and j.mnemonic == "add"
                and j.operands[2].type == cs.CS_OP_IMM
                and i.operands[0].reg == j.operands[1].reg
            ):
                yield i.address, i.operands[1].imm + j.operands[2].imm

    def literal(self, block, s):
        return [(pc, p) for pc, p in self.refs(block) if self.read(p, len(s)) == s]

    def calls(self, block, pattern):
        targets = self.find(pattern)
        return [
            (i.address, i.operands[0].imm)
            for i in block
            if i.mnemonic in ("bl", "call")
            and i.operands[0].type == cs.CS_OP_IMM
            and i.operands[0].imm in targets
        ]

    def hash_at(self, block, h):
        hits = []
        for i, j in zip(block, block[1:]):
            if i.mnemonic != "mov" or i.operands[1].type != cs.CS_OP_IMM:
                continue
            value = i.operands[1].imm
            if (
                self.arm
                and j.mnemonic == "movk"
                and j.operands[0].reg == i.operands[0].reg
            ):
                value |= j.operands[1].imm << j.operands[1].shift.value
            if value == h:
                hits.append(i.address)
        return hits


def edge(xs):
    return "→".join(map(hex, xs))


def check(label, m, api46, utils, early=False, mac=False):
    a = one(m.find(CLASS))
    b = m.ins(a)
    assert m.literal(b, b"AudioStreamPlayer") and m.literal(b, b"is_playing")
    start, end = one(m.calls(b, LOOKUP)), one(m.calls(b, LOAD))
    cond = one(
        (i.address, i.operands[-1].imm)
        for i in b
        if start[0] < i.address < end[0]
        and i.mnemonic in ("je", "cbz")
        and end[0] < i.operands[-1].imm < a + len(m.span(a))
        and i.operands[-1].imm < next(x.address for x in b if x.mnemonic == "ret")
    )
    assert m.hash_at(b, api46[0])
    print(
        f"{label} is_playing={a:#x} lookup={edge(start)} hit={edge(cond)} miss={edge(end)}"
    )
    if early:
        assert (
            b"gdext-76630c89719e160c/71b869f/" in m.data
            and b"v4.2.stable.official" in m.data
        )
        return
    assert set(re.findall(rb"gdext-[a-f0-9]+/([a-f0-9]+)/", m.data)) == {b"477501f"}
    guard1, guard2 = m.calls(b, r"single_threaded.*ensure_main_thread")
    assert (
        guard1[0] < start[0] < cond[0] < guard2[0] < end[0] and guard1[1] == guard2[1]
    )
    if mac:
        assert start[1] in m.find(KEY + r"ClassMethodKey.*::rustc_entry$")
        builtins = m.find(KEY + r"BuiltinMethodKey.*::rustc_entry$")
        assert builtins and not m.find("fptr_by_index|load_AudioStreamPlayer_methods")
        print(
            "  BuiltinMethodKey",
            *map(hex, builtins),
            "fptr_by_key",
            *map(hex, m.find("fptr_by_key")),
        )
    else:
        assert b"lazy_keys" not in m.data
    for pattern, h in zip((CONTROL, OBJECT), api46[1:]):
        wrappers = m.find(pattern)
        assert wrappers
        for wrapper in wrappers:
            body = m.ins(wrapper)
            assert m.calls(body, LOAD) and m.hash_at(body, h)
        print(f"  {pattern} {h:#x}", *map(hex, wrappers))
    init = one(m.find(INIT))
    block = m.ins(init)
    api = one(m.literal(block, b"v4.6.stable.official"))
    balanced = one(m.literal(block, b"balanced"))
    fmt = one(m.literal(block, b"\x1bInitialize godot-rust"))
    assert api[0] < balanced[0] < fmt[0]
    life, utility = one(m.calls(block, LIFE)), one(m.calls(block, TOOLS))
    assert life[0] < utility[0] < api[0]
    u = m.ins(utility[1])
    fetch = m.calls(u, "StringCache.*fetch")
    via_reg = [
        i
        for i in u
        if i.mnemonic in ("call", "blr") and i.operands[0].type == cs.CS_OP_REG
    ]
    n = len(utils)
    assert len(fetch) == len(via_reg) == n and len({i.op_str for i in via_reg}) == 1
    assert not m.calls(u, LOAD)
    last = 0
    for (site, _), fptr, utility_fn in zip(fetch, via_reg, utils):
        assert last < site < fptr.address
        assert m.literal(
            [i for i in u if last < i.address < site], utility_fn["name"].encode()
        ), utility_fn["name"]
        last = fptr.address
    print(
        f"  init={init:#x} API={edge(api)} safeguards={edge(balanced)} fmt={edge(fmt)}"
    )
    print(
        f"  life={edge(life)} utilities={edge(utility)} fetch={edge(fetch[0])} indirect={via_reg[0].address:#x}×{n}"
    )
    markers = (
        FULL,
        "f528d5d/packages/minimp4/src/lib.rs",
        "openh264-0.6.1/src/",
        "rand-0.8.5/src/",
        "rand_chacha-0.3.1/src/",
    )
    print(
        "  gdext/minimp4/openh264/rand/rand_chacha",
        *(hex(m.rva(m.data.index(k.encode()))) for k in markers),
    )
    return set(
        x.decode()
        for x in re.findall(
            rb"/([A-Za-z0-9_-]+-\d+\.\d+\.\d+[A-Za-z0-9._-]*)/src/", m.data
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--sources",
        required=True,
        type=Path,
        help="directory prepared with gdext_probe_build.py",
    )
    parser.add_argument(
        "--early", action="store_true", help="also require the older Windows DLL"
    )
    args = parser.parse_args()
    sources = args.sources
    if not __debug__:
        raise RuntimeError("Run without -O")
    print("Checks use Mach-O slice VAs and Windows RVAs")
    api42, _ = api(sources, "4.2")
    api45, _ = api(sources, "4.5")
    api46, utils = api(sources, "4.6")
    api47, _ = api(sources, "4.7")
    assert (
        api42[0] == api45[0] == api46[0] == api47[0]
        and api45[1] != api46[1]
        and api46[2] != api47[2]
    )
    for v, values in [("4.5", api45), ("4.6", api46), ("4.7", api47)]:
        print(v, *map(hex, values))
    generator = sources / "gdext/godot-codegen/src"
    selected = (
        (generator / "special_cases/codegen_special_cases.rs")
        .read_text()
        .split("const SELECTED_CLASSES:")[1]
    )
    assert '"Object"' in selected and '"AudioStreamPlayer"' not in selected
    assert (
        'lazy-function-tables = ["godot-core/codegen-lazy-fptrs"]'
        in (sources / "gdext/godot/Cargo.toml").read_text()
    )
    methods = (generator / "generator/method_tables.rs").read_text()
    assert (
        "fn fptr_by_index" in methods
        and "fn fptr_by_key" in methods
        and "or_insert_with(||" in methods
    )
    assert len(utils) == 113
    versions, _ = load()
    assert len(versions) == 4 and all(len(m) == 2 for m in versions.values())
    apple = [
        check(f"{v} {arch}", Image(m), api46, utils, mac=True)
        for v, macs in versions.items()
        for arch, m in macs.items()
    ]
    win = check("2.0.60 PE", Image(DEFAULT_DLL, True), api46, utils)
    if args.early:
        check(
            "early2026 PE",
            Image(DEFAULT_DLL.parent / "graphwarrust-early2026.dll", True),
            api42,
            utils,
            early=True,
        )
    assert all(x == apple[0] for x in apple)
    print(
        "Apple source-path counts",
        *map(len, apple),
        "Windows",
        len(win),
        "shared",
        len(set.intersection(*apple, win)),
    )
    print(
        "All nine 477501f samples share",
        len(set.intersection(*apple, win)),
        "crate versions",
    )
    print("Always on Apple only", *sorted(set.intersection(*apple) - win))
    print("Windows only", *sorted(win - set.union(*apple)))
    print("OK")


if __name__ == "__main__":
    main()
