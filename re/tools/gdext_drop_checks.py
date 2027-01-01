#!/usr/bin/env python3
"""Audit RefCounted drop checks and method-table access, independently.

Use the supplied 2.0.60 ELF files, optionally adding optimized symbolized
players as --eager, --lazy (both gdext 0.5.5) and --old-eager/--old-lazy (477501f).
Layout checks emulate short initialization blocks. No native player is loaded.
"""

import argparse
import hashlib
import struct
import subprocess
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from capstone.x86_const import X86_OP_MEM, X86_REG_RIP
from crossarch_emu import SO_ANDROID, SO_LINUX, elf_sections
from gdext_layout import player_layout
from player_grid_methods import connect, matches


def need(test, detail):
    if not test:
        raise ValueError(detail)


class Image:
    def __init__(self, path):
        self.path = path
        self.raw = path.read_bytes()
        self.sha = hashlib.sha256(self.raw).hexdigest()
        need(self.raw[:6] == b"\x7fELF\x02\x01", "not little-endian ELF64")
        (arch,) = struct.unpack_from("<H", self.raw, 18)
        need(arch in (62, 183), "unsupported architecture")
        self.arm = arch == 183
        self.md = (
            Cs(CS_ARCH_ARM64, CS_MODE_ARM) if self.arm else Cs(CS_ARCH_X86, CS_MODE_64)
        )
        self.md.detail = True
        self.sec = {s["name"]: s for s in elf_sections(self.raw)}
        self.ro = self.part(".rodata")
        need(b"v4.6.stable.official" in self.ro, "other API")
        self.rel = {
            a: v
            for a, info, v in struct.iter_unpack("<QQq", self.part(".rela.dyn"))
            if info == (1027 if self.arm else 8)
        }

    def part(self, name):
        sec = self.sec[name]
        return self.raw[sec["off"] : sec["off"] + sec["size"]]

    def code(self, at, n):
        sec = self.sec[".text"]
        start = at - sec["va"] + sec["off"]
        return list(self.md.disasm(self.raw[start : start + n], at))

    def calls(self, at, n):
        result = {}
        for i in self.code(at, n):
            if i.mnemonic == "bl":
                result[i.address] = i.operands[0].imm
            if i.mnemonic == "call":
                op = i.operands[0]
                if op.type == X86_OP_MEM:
                    if op.mem.base == X86_REG_RIP:
                        result[i.address] = self.rel.get(
                            i.address + i.size + op.mem.disp, 0
                        )
                elif i.op_str.startswith("0x"):
                    result[i.address] = op.imm
        return result

    def string_at(self, at, expected):
        if self.arm:
            x, y = self.code(at, 8)
            need(x.mnemonic == "adrp" and y.mnemonic == "add", hex(at))
            need(
                x.operands[0].reg == y.operands[1].reg == y.operands[0].reg,
                "page register",
            )
            a = x.operands[1].imm + y.operands[2].imm
        else:
            x = self.code(at, 12)[0]
            need(x.mnemonic == "lea" and x.operands[1].mem.base == X86_REG_RIP, hex(at))
            a = at + x.size + x.operands[1].mem.disp
        offset = a - self.sec[".rodata"]["va"]
        need(
            offset >= 0 and self.ro[offset : offset + len(expected)] == expected,
            (hex(at), expected),
        )


def table_layout(m, lazy):
    rows = {}
    binding = None
    for line in subprocess.check_output(
        ["nm", "-nSC", str(m.path.resolve())], text=True
    ).splitlines():
        part = line.split(None, 3)
        if len(part) != 4:
            continue
        name = part[3]
        if "BindingStorage" in name and name.endswith("::storage::BINDING"):
            binding = int(part[1], 16)
        if name.startswith("godot_ffi::binding::initialize_class_") and name.endswith(
            "_method_table"
        ):
            rows[name.split("initialize_class_")[1].split("_")[0]] = (
                int(part[0], 16),
                int(part[1], 16),
            )
    stride = 0x80 if lazy else 0x18
    expected = 0x1268 + 5 * stride + 0x10
    need(binding == expected, ("binding", binding, expected))
    for j, key in enumerate(["core", "server", "scene", "editor"]):
        code = [i.op_str for i in m.code(*rows[key])]
        a = 0x1268 + j * stride
        for off in [binding - 8, a, a + stride - 8]:
            need(any(hex(off) in s for s in code), (key, hex(off)))
    print(
        f"BINDING={binding:#x}, live={binding - 8:#x}, class table stride={stride:#x}"
    )


def original(m):
    arm = m.arm
    need(
        m.sha
        == (
            "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
            if arm
            else "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
        ),
        m.sha,
    )
    if arm:
        table_layout(m, True)
    for module, count in ((b"core", 35), (b"ffi", 8)):
        need(
            m.ro.count(b"gdext-067f4b88e7bd088f/477501f/godot-" + module + b"/src/")
            == count,
            module,
        )
    if arm:
        samples = [0x44E278, 0x44E6A4, 0x44E6F0, 0x44EB00, 0x44EB4C]
        drop, outer, inner, alive = 0x7D3AA4, 0x3835D8, 0x7AE49C, 0x7BEE74
        get, load, validate, dispatch = 0x7D3B28, 0x7D3B8C, 0x7D3C38, 0x7D3C50
        targets = [0x7E29EC, 0x7F1E04, inner, 0x7AD324]
        sites = [0x383604, 0x7D3C20, 0x7D3B64, 0x7D3B70]
        key = m.code(0x7D3B5C, 20)
        need(
            key[0].op_str == "w8, #0x96d4" and key[4].op_str == "w8, #0x8591, lsl #16",
            "method hash",
        )
    else:
        samples = [0x4F5D5F, 0x4F6392, 0x4F6409, 0x4F6A5F, 0x4F6AD6]
        drop, outer, inner, alive = 0x88D750, 0x405D20, 0x889180, 0x8A3BF0
        get, load, validate, dispatch = 0x88D7E4, 0x88D863, 0x88D91C, 0x88D965
        targets = [0x8C68E0, 0x8D62E0, inner, 0x8B9970]
        sites = [0x405D59, 0x88D908, 0x88D850, 0x88D7B4]
        for loc in (0x88D7C9, 0x88D844):
            need(m.code(loc, 5)[0].operands[1].imm == 2240911060, "method hash")
    for sample in samples:
        before = sample - (8 if arm else 10)
        calls = m.calls(before, sample - before + 6)
        need([calls[before], calls[sample]] == [outer, drop], ("drop", hex(sample)))
    calls = m.calls(drop, dispatch - drop + 6)
    need(
        [calls[p] for p in (get, load, validate, dispatch)] == targets,
        "method lookup + validation",
    )
    for at, word in zip(
        sites, (b"upcast_ref", b"validated_object", b"RefCounted", b"unreference")
    ):
        m.string_at(at, word)
    for at in (outer, inner):
        need(alive in m.calls(at, 0x78).values(), ("liveness", hex(at)))
    print(
        "Android" if arm else "Linux",
        "477501f: five static normal-path drop sites, upcast_ref,",
        "lookup(RefCounted, unreference, 2240911060), validated_object, dispatch",
    )


def player(m, mode):
    lazy = mode.endswith("lazy")
    checkout = mode.startswith("old")
    layout = player_layout(m.raw, mode="lazy" if lazy else "eager")
    print(
        f"BINDING={layout.size:#x}, live={layout.live:#x}, class table stride={layout.stride:#x}"
    )
    symbols = {}
    for line in subprocess.check_output(
        ["nm", "-nSC", str(m.path.resolve())], text=True
    ).splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and parts[2] in ("t", "T"):
            symbols[int(parts[0], 16)] = (parts[3], int(parts[1], 16))

    def only(name):
        (pc,) = [a for a, (s, _) in symbols.items() if name in s]
        return pc

    def grid(method):
        return [pc for pc, (name, _) in symbols.items() if matches(name, method)]

    loads = grid("load_items")
    inlined = not loads
    if inlined:
        # Optimization can fold load_items and even the constructor into ready.
        (ready,) = [
            pc
            for pc, (name, _) in symbols.items()
            if "::GraphwarRootNode as " in name and name.endswith("::INode>::ready")
        ]
        edges = m.calls(ready, symbols[ready][1])
        ctor = "::GraphwarPlayerScreenControl>::new"
        begin = only(
            ctor
            if any(ctor in name for name, _ in symbols.values())
            else "::PlayerScreenHost>::new_button"
        )
        (finish,) = grid("update_buttons_background")
        (load,) = [p for p, t in edges.items() if t == begin]
        (end,) = [p for p, t in edges.items() if t == finish]
        calls = {p: t for p, t in edges.items() if load < p < end}
        handlers = [
            symbols[t][0]
            for t in calls.values()
            if t in symbols and "::PlayerScreenHost>::connect::" in symbols[t][0]
        ]
        need(
            len(handlers) == 3
            and all(
                connect(s, "load_" + group)
                for group, s in zip(("skins", "faces", "hats"), handlers)
            ),
            "inlined grid callbacks",
        )
    else:
        (load,) = loads
        calls = m.calls(load, symbols[load][1])
    drop = only("::RefCounted>::unreference")
    body = m.code(drop, symbols[drop][1])
    call_names = [(a, symbols.get(t, ("?", 0))[0]) for a, t in calls.items()]
    need(any("::Node>>::check_rtti" in n for _, n in call_names), "positive RTTI")
    drops = [a for a, t in calls.items() if t == drop]
    need(len(drops) >= 5, ("drop count", len(drops)))
    outer = [
        a
        for (a, s), (b, _) in zip(call_names, call_names[1:])
        if b in drops and s.endswith("::check_rtti") and "::RefCounted>" in s
    ]
    dispatch = [
        symbols.get(t, ("?", 0))[0] for t in m.calls(drop, symbols[drop][1]).values()
    ]
    inner = any(n.endswith("::check_rtti") and "::RefCounted>" in n for n in dispatch)
    by_key = any("::load_class_method" in n for n in dispatch)
    indexed = any("0x6f8]" in i.op_str for i in body)
    print(
        m.sha[:12],
        f"grid={load:#x}, inlined={inlined}, unreference={drop:#x},",
        f"drop sites={len(drops)}, outer={len(outer)}, inner={inner}, lazy={by_key}, eager={indexed}",
    )
    need((by_key, indexed) == (lazy, not lazy), "method tables")
    need(
        (len(outer), inner) == ((len(drops), True) if checkout else (0, False)),
        "drop checks",
    )
    if m.arm:
        return

    def refers(code, word):
        for i in code:
            if i.mnemonic == "lea" and i.operands[1].mem.base == X86_REG_RIP:
                start = (
                    i.address + i.size + i.operands[1].mem.disp - m.sec[".rodata"]["va"]
                )
                if start >= 0 and m.ro[start : start + len(word)] == word:
                    return True
        return False

    need(refers(body, b"validated_object") == checkout, "inner context")
    need(all(refers(body, w) for w in (b"RefCounted", b"unreference")) == lazy, "key")
    if lazy:
        need(any("0x859196d4" in i.op_str for i in body), "method hash")
    if checkout:
        alive = only("::class_runtime::ensure_object_alive")
        for at in set(calls[a] for a in outer):
            need(refers(m.code(at, symbols[at][1]), b"upcast_ref"), "outer context")
            need(alive in m.calls(at, symbols[at][1]).values(), "outer liveness")
        (inside,) = [
            dest
            for dest in m.calls(drop, symbols[drop][1]).values()
            if "::RefCounted>>::check_rtti" in symbols.get(dest, ("?", 0))[0]
        ]
        need(alive in m.calls(inside, symbols[inside][1]).values(), "inner liveness")


def generated(source):
    body = source.read_text().split("fn unreference(", 1)[1].split("        }\n", 1)[0]
    key = 'class_name: "RefCounted", method_name: "unreference", hash: 2240911060i64,'
    validated = "Some(self.__validated_obj())" in body
    lazy = "fptr_by_key(" in body
    need(
        "::class_core_api()" in body and "out_class_ptrcall(" in body,
        "not a method wrapper",
    )
    need(
        (key in body, "fptr_by_index(223usize)" in body) == (lazy, not lazy),
        "lookup signature",
    )
    need(validated != ("ValidatedObject::unvalidated(" in body), "object validation")
    print(source.parents[2].name, "generated: lazy=", lazy, "validated=", validated)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("eager", "lazy", "old-eager", "old-lazy"):
        parser.add_argument("--" + name, type=Path, action="append", default=[])
    parser.add_argument("--generated", action="append", type=Path, default=[])
    opts = parser.parse_args()
    for source in opts.generated:
        generated(source)
    del opts.generated
    for f in (SO_LINUX, SO_ANDROID):
        original(Image(Path(f)))
    for k, paths in vars(opts).items():
        for path in paths:
            player(Image(path), k)
