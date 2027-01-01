#!/usr/bin/env python3
"""Read ordinary method registrations in four supplied 2.0.60 images.

The class ledger supplies the callback starts. Verify the call sequence, wrapper
roles and both string slices in each wrapper. Windows addresses are VAs. The
upper bounds come from .pdata, symbol sizes or the next LC_FUNCTION_STARTS entry.
Only the straight-line registration path and its rejoining initializers are read.
"""

import argparse
import csv
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256

SPECS = {
    "graphwar_button": ("GraphwarButton", ("pressed", "button_up", "button_down")),
    "graphwar_root_node": (
        "GraphwarRootNode",
        (
            "request_permissions_result",
            "purchase_confirmed",
            "purchase_pending",
            "purchase_denied",
            "log",
        ),
    ),
    "graphwar_setup_control": (
        "GraphwarSetupControl",
        ("on_text_change", "on_visibility_change", "force_title_update", "on_chat_submitted"),
    ),
}
ORIGINAL = dict(SPECS.values())
BEFORE = {
    "GraphwarButton": ("button_down", "pressed", "button_up"),
    "GraphwarRootNode": (
        "request_permissions_result",
        "log",
        "purchase_confirmed",
        "purchase_pending",
        "purchase_denied",
    ),
    "GraphwarSetupControl": (
        "on_visibility_change",
        "on_text_change",
        "force_title_update",
        "on_chat_submitted",
    ),
}
ABI = {
    "windows": ("rcx", "edx", "r8", "r9"),
    "macos-x86_64": ("rdi", "esi", "rdx", "rcx"),
    "android": ("x0", "x1", "x1", "x2"),
    "macos-arm64": ("x0", "x1", "x1", "x2"),
}
INFO = "godot_core::registry::method::ClassMethodInfo"
INTERN = (
    "<godot_core::builtin::strings::string_name::StringName as core::str::traits::FromStr>::from_str"
)
FN = "core::ops::function::FnOnce"
ANDROID = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"


def check(ok, *why):
    if not ok:
        raise ValueError(why)


@dataclass
class Image:
    tag: str
    read: Callable[[int, int], bytes]
    ends: dict
    names: dict


def legacy(items):
    import arm64_sym

    names = defaultdict(set)
    for raw, va in items:
        if not any(
            k in raw
            for k in (*SPECS, "ClassMethodInfo", "string_name", "FnOnce9call_once", "OnceLock")
        ):
            continue
        name = arm64_sym.pretty(
            re.sub(r"17h[0-9a-f]{16}E$", "E", raw.partition(".llvm.")[0])
        ).replace("..", "::")
        name = name.removeprefix("_") if name.startswith("_<") else name
        names[name.replace("_{{closure}}", "{closure#0}")].add(va)
    return names


def images():
    import arm64_sym
    import macos_symbols
    import win_names
    from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256

    pe = win_names.PE(DEFAULT_DLL)
    check(sha256(pe.data).hexdigest() == ORIGINAL_SHA256, "Windows digest")
    base, text = pe.image_base, pe.sec(".text")
    names = legacy((n, base + text["vaddr"] + o) for n, o, s, *_ in pe.symbols() if s == text["idx"])
    yield Image("windows", pe.read, {base + a: base + b for a, b in pe.pdata_funcs()}, names)

    elf = arm64_sym.Elf(arm64_sym.find_so())
    check(sha256(elf.data).hexdigest() == ANDROID, "Android digest")
    names = legacy((n, a) for n, a, size in elf.symbols() if size)
    yield Image("android", elf.read, {a: a + size for _, a, size in elf.symbols() if size}, names)

    for arch, data in macos_symbols.slices().items():
        m = macos_symbols.Mach(arch, data, extra_crates=(b"godot_core",))
        yield Image(
            "macos-" + arch,
            lambda a, n, d=data: d[a : a + n],
            dict(zip(m.starts, m.starts[1:])),
            m.names,
        )


def calls(im, at, wrapper=False):
    """Track literals and adjacent stack words. Forget the state at every call."""
    import capstone as cs

    arm = im.tag in ("android", "macos-arm64")
    md = cs.Cs(cs.CS_ARCH_ARM64 if arm else cs.CS_ARCH_X86, 0 if arm else cs.CS_MODE_64)
    md.detail = True
    end = im.ends[at]
    values, slots = {}, defaultdict(dict)
    result, branches = [], []
    for i in md.disasm(im.read(at, end - at), at):
        op, m = i.operands, i.mnemonic

        def reg(a):
            return re.sub(r"^w(?=\d+$)", "x", i.reg_name(a.reg))

        def value(a):
            if a.type == cs.CS_OP_IMM:
                return a.imm
            if a.type == cs.CS_OP_REG:
                return values.get(reg(a))

        def save(a, offset, x):
            base = i.reg_name(a.mem.base)
            if base in ("rsp", "rbp", "sp", "fp", "x29"):
                slots[base][a.mem.disp + offset] = value(x)

        if m in ("call", "bl"):
            check(op[0].type == cs.CS_OP_IMM, "indirect call", hex(i.address))
            if wrapper:
                return slots
            result.append((i.address, op[0].imm, values, slots))
            values, slots = {}, defaultdict(dict)
        elif i.group(cs.CS_GRP_JUMP):
            # The only conditional detours initialize a OnceLock, then rejoin immediately.
            target = op[-1].imm
            check(m in ("jne", "cbnz") and i.address < target < end, "branch", hex(i.address))
            pattern = ["adrp", "add", "bl", "b"] if arm else ["call", "jmp"]
            side = list(md.disasm(im.read(target, end - target), target, count=len(pattern)))
            check(
                [j.mnemonic for j in side] == pattern
                and side[-1].operands[0].imm == i.address + i.size
                and any(
                    "OnceLock" in key
                    and "::initialize" in key
                    and side[-2].operands[0].imm in addresses
                    for key, addresses in im.names.items()
                ),
                "initializer",
                hex(target),
            )
            branches.append(target)
            values, slots = {}, defaultdict(dict)
        elif m in ("adr", "adrp"):
            values[reg(op[0])] = op[1].imm
        elif arm and m == "add":
            base = value(op[1])
            values[reg(op[0])] = (
                base + op[2].imm if base is not None and op[2].type == cs.CS_OP_IMM else None
            )
        elif m == "lea":
            values[reg(op[0])] = (
                i.address + i.size + op[1].mem.disp if i.reg_name(op[1].mem.base) == "rip" else None
            )
        elif m in ("mov", "movabs"):
            if op[0].type == cs.CS_OP_REG:
                values[reg(op[0])] = value(op[1])
            elif op[0].type == cs.CS_OP_MEM:
                save(op[0], 0, op[1])
        elif m == "stp":
            save(op[2], 0, op[0])
            save(op[2], 8, op[1])
        elif m in ("str", "stur"):
            save(op[1], 0, op[0])
        elif m == "ret":
            check(not wrapper and all(t > i.address for t in branches), "unexpected return", hex(at))
            return result, len(branches)
        else:
            check(not i.group(cs.CS_GRP_CALL), "other call", hex(i.address))
            for written in i.regs_access()[1]:
                values.pop(re.sub(r"^w(?=\d+$)", "x", i.reg_name(written)), None)
    raise ValueError(("function boundary", im.tag, hex(at), hex(end)))


def literal_pair(read, slots, cls, address, method):
    """Require one contiguous (class pointer, size, method pointer, size) tuple."""
    matches = [
        v
        for block in slots.values()
        for k, v in block.items()
        if v
        and block.get(k + 8) == len(cls)
        and block.get(k + 16) == address
        and block.get(k + 24) == len(method)
    ]
    check(
        len(matches) == 1 and read(matches[0], len(cls)) == cls.encode(),
        "wrapper literals",
        cls,
        method,
    )


def verify(im, mod, cb):
    tag, names = im.tag, im.names
    cls, order = SPECS[mod]
    mac = tag.startswith("macos-")
    clo = f"graphwarrust::{mod}::_::__init::__inner_init::{{closure#0}}"
    if mac:
        check(names.get(f"<{clo} as {FN}<()>>::call_once") == {cb}, "callback", tag, cls)
    else:
        check(cb in names[FN + "::call_once"], "legacy callback", tag, cls)
    info = f"<{INFO}>" if mac else INFO
    (sink,) = names[info + "::register_extension_class_method"]
    (intern,) = names[INTERN]
    ctor = info + "::from_signature" + (f"::<graphwarrust::{mod}::{cls}," if mac else "")
    helpers = {p for k, a in names.items() if k.startswith(ctor) for p in a} if mac else names[ctor]
    drops = names[f"core::ptr::drop_glue::<{INFO}>" if mac else f"core::ptr::drop_in_place<{INFO}>"]
    seq, branches = calls(im, cb)
    sites = [c[0] for c in seq]
    check(
        sites and cb <= sites[0] and sites[-1] < im.ends[cb] and sites == sorted(set(sites)),
        "call range",
        tag,
        cls,
    )
    direct = mod == "graphwar_root_node" and tag in ("windows", "macos-arm64")
    check(branches == (2 if direct else 0), "branch count", tag, cls)
    nr, lr, vr, pr = ABI[tag]
    if (tag, cls) in (("android", "GraphwarButton"), ("macos-arm64", "GraphwarRootNode")):
        vr, pr = "x2", "x3"
    rows = []
    start = 0
    for index, name in enumerate(order):
        inline = direct and index in (0, len(order) - 1)
        stop = start + (6 if inline else 4)
        group = seq[start:stop]
        check(
            len(group) == stop - start
            and group[0][1] == intern
            and group[-2][1] == sink
            and group[-1][1] in drops
            and not {intern, sink}.intersection(c[1] for c in group[1:-2]),
            "registration calls",
            tag,
            cls,
            name,
        )
        start = stop
        load_at, _, args, _ = group[0]
        reg_at, _, _, slot = group[-2]
        address = args[nr]
        check(
            args[lr] == len(name) and im.read(address, len(name)) == name.encode(),
            "method name",
            tag,
            cls,
            name,
        )
        if inline:
            base, off = ("rsp", 0x108) if tag == "windows" else ("sp", 0x78)
            var, ptr = slot[base][off], slot[base][off + 8]
        else:
            check(group[1][1] in helpers, "constructor", tag, cls, name)
            var, ptr = group[1][2][vr], group[1][2][pr]
        for role, addr in (("varcall_fn", var), ("ptrcall_fn", ptr)):
            addresses = names[clo + "::" + role]
            check(
                addr in addresses and len(addresses) == len(order),
                "wrapper role",
                tag,
                cls,
                name,
                role,
            )
            literal_pair(im.read, calls(im, addr, True), cls, address, name)
        rows.append(
            (
                tag,
                cls,
                cb,
                im.ends[cb],
                name,
                address,
                load_at,
                reg_at,
                sink,
                var,
                ptr,
                "direct_stores" if inline else "helper",
            )
        )
    check(
        start == len(seq) and len({p for r in rows for p in r[9:11]}) == len(rows) * 2,
        "extra call or repeated wrapper",
        tag,
        cls,
    )
    return rows


def inspect(ledger, targets):
    starts = {}
    for row in csv.reader(ledger, delimiter="\t"):
        if len(row) > 1 and row[0] in ABI and row[1] in SPECS:
            key = tuple(row[:2])
            check(len(row) == 20 and row[2] == SPECS[row[1]][0] and key not in starts, "ledger", key)
            starts[key] = int(row[11], 16)
    check(set(starts) == {(t, m) for t in ABI for m in SPECS}, "incomplete callback ledger")
    rows = [r for im in targets for mod in SPECS for r in verify(im, mod, starts[im.tag, mod])]
    check(len(rows) == 48 and {r[0] for r in rows} == set(ABI), "missing image")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="verify all images without dumping sites"
    )
    args = parser.parse_args()
    from macos_symbols import ROOT

    try:
        with (ROOT / "fixtures/gdext_registration.tsv").open(encoding="utf-8") as ledger:
            rows = inspect(ledger, images())
    except (OSError, KeyError, ValueError) as e:
        raise SystemExit(f"ordinary method check failed: {e}") from e
    if args.check:
        print(f"{len(rows)} registrations, {len(rows) * 2} wrappers in {len(ABI)} images")
    else:
        print(
            "image",
            "class",
            "callback",
            "upper_bound",
            "name",
            "name_ref",
            "intern",
            "register",
            "sink",
            "varcall",
            "ptrcall",
            "pair_input",
            sep="\t",
        )
        for row in rows:
            print(*(hex(x) if isinstance(x, int) else x for x in row), sep="\t")


if __name__ == "__main__":
    main()
