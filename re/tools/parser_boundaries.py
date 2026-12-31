#!/usr/bin/env python3
"""Locate math_function.rs panic records and exercise the private evaluator ABI.

Linux, Android, Windows and both macOS slices are checked from the originals.
Earlier Windows and Mac builds are controls. All game code runs in Unicorn.
"""

import argparse
import re
import struct
from hashlib import sha256
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_MEM, X86_REG_RIP
from unicorn import (
    UC_ARCH_ARM64,
    UC_ARCH_X86,
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_MODE_ARM,
    UC_MODE_64,
    Uc,
    UcError,
    arm64_const as arm,
    x86_const as x86,
)

from addr_probe import Ctx
from itch_reference import REF
from linux_oracle import SHA256, _require as check
from macos_history import load
from macos_machine import load_segments
from macos_parser import methods as parser_calls
from naming_android import Side
from win_names import PE

FILE = b"src/math_function.rs"
ANDROID = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
WIN = {
    "early2026": "05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540",
    "2.0.60": "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
}
SITES = [(52, 43), (53, 43), (75, 10), (184, 24), (285, 28), (452, 44), (454, 44)]
SITES += [(458, 41), (461, 49), (463, 49), (466, 45), (470, 41), (473, 49), (475, 49), (478, 45)]
GAPS = [(76, 183), (185, 284), (286, 451)]
METHODS = (
    "remove_offset",
    "evaluate_token",
    "evaluate_recursive",
    "simplify_recursive",
    "to_string_recursive",
    "new",
)
LINUX = (0x4EB830, 0x4EB920, 0x4EB9D0, 0x4EBBE0, 0x4EC160, 0x4ED670)
ENDS = (0x4EB920, 0x4EB9CB, 0x4EBBE0, 0x4EC154, 0x4ED66E, 0x4EE0DA)
TOKEN, EVAL = METHODS[1:3]


def slots(data, va):
    """Read every absolute pointer and exact file length, not a line list."""
    for m in re.finditer(re.escape(FILE), data):
        path = va(m.start())
        if path is not None:
            for r in re.finditer(re.escape(struct.pack("<QQ", path, len(FILE))), data):
                yield va(r.start()), struct.unpack_from("<II", data, r.start() + 16)


def records(tag, found):
    expected = SITES[:7] if tag == "early2026" else SITES
    check(len(dict(found)) == len(found) and sorted(v for k, v in found) == expected, (tag, found))
    check(not any(a <= n <= b for _, (n, _) in found for a, b in GAPS), tag)
    print(tag, len(found), "locations", " ".join(f"{n}:{col}@{p:#x}" for p, (n, col) in found if n <= 452))


def methods(names, project, with_token=False):
    result = {}
    selected = (EVAL, TOKEN, "simplify_recursive") if with_token else (EVAL,)
    for f in METHODS:
        match = f"12MathFunction{len(f)}{f}"
        hits = {pc for s, pc in names if f"{project}13math_function" in s and match in s}
        if project == "11gw2_rebuild" and f not in selected:
            continue
        [result[f]] = hits
    return result


def machine(is_arm):
    return Uc(UC_ARCH_ARM64, UC_MODE_ARM) if is_arm else Uc(UC_ARCH_X86, UC_MODE_64)


def refs64(image, start, stop, sites):
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    refs, targets = [], set()
    for ins in md.disasm(image.read(start, stop - start), start):
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                slot = ins.address + ins.size + op.mem.disp
                targets.add(slot)
                if slot in sites:
                    refs.append((ins.address, sites[slot][0]))
    check(ins.address + ins.size == stop, start)
    return refs, targets


def owners(ctx, found):
    sites = dict(found)
    check(ctx.read(0x1C4745, 43) == b"called `Result::unwrap()` on an `Err` value")
    check(ctx.read(0x1A24A2, 15) == b"\x0eInvalid token ")
    check(ctx.rel[0x9BA678] == 0x925430 and ctx.rel[0x9BA698] == 0x925680)
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    lines = ([52, 53], [184], [184], [184], [285], [75], [n for n, _ in SITES[5:]])
    for name, start, stop, expect in zip(
        METHODS + ("mutate_fine_tune",), LINUX + (0x4EE720,), ENDS + (0x4EF020,), lines, strict=True
    ):
        check(ctx.fde_extent(start) == (start, stop), ctx.fde_extent(start))
        refs, targets = refs64(ctx, start, stop, sites)
        check(sorted(n for _, n in refs) == expect, refs)
        if name == "new":
            check({0x1C4745, 0x9BA678} <= targets, name)
        if expect in ([184], [285]):
            check({0x1A24A2, 0x9BA698} <= targets, name)
        print(name, hex(start), hex(stop), *(f"{pc:#x}->{line}" for pc, line in refs))
    # The hybrid-name candidate list is file-wide, not evidence for any gap.
    for pc, owner in [
        (0x4EB559, 0x4EB450),
        (0x4EB86A, LINUX[0]),
        (0x4EE0E0, 0x4EE0E0),
        (0x4EE3A0, 0x4EE3A0),
        (0x4EF020, 0x4EF020),
        (0x5DC562, 0x5DC1A0),
        (0x4EB94B, LINUX[1]),
        (0x4EBB68, LINUX[2]),
        (0x4ECCB3, LINUX[4]),
    ]:
        check(ctx.fde_extent(pc)[0] == owner, pc)
        [ins] = [
            i.address
            for i in md.disasm(ctx.read(owner, pc - owner + 16), owner)
            if i.address <= pc < i.address + i.size
        ]
        print(f"{pc:#x} FDE={owner:#x} instruction={ins:#x}+{pc - ins}")


def windows_calls(dll, version, pcs, sites):
    # On the older build the recursive evaluator calls the shared helper
    # instead of containing a third inlined reference to line 184.
    frames = dict(dll.pdata_funcs())
    for name, expected in zip(METHODS, [[52, 53], [184], [184], [184], [285], [75]], strict=True):
        start = pcs[name]
        stop = dll.image_base + frames[start - dll.image_base]
        refs, _ = refs64(dll, start, stop, sites)
        got = [n for _, n in refs]
        check(
            sorted(got) == ([] if name == EVAL and version == "early2026" else expected), (version, name, got)
        )
    # Compare two specialized call sites inside simplify_recursive. Both
    # prepare the operands before calling a named evaluate_token symbol.
    if version == "early2026":
        start = 0x18009487A
        code = "f20f114c2428 f20f11442420 488d4c2450 0f57c9 0f57d2 0f57db"
    else:
        start = 0x18002D063
        code = "f20f104f08 f2410f105608 488d4c2478"
    prefix = bytes.fromhex(code + " e8")
    check(dll.read(start, len(prefix)) == prefix, version)
    rel = start + len(prefix)
    check(rel + 4 + struct.unpack("<i", dll.read(rel, 4))[0] == pcs[TOKEN])
    check(pcs["simplify_recursive"] <= start < pcs["simplify_recursive"] + 0x300)


def elf(path, tag, previous=False, token_probe=None):
    parent = tag in ("linux", "android")
    image = Side(path, tag)
    e = image.elf
    a64 = e.em == 183
    if parent:
        check(sha256(e.data).hexdigest() == (ANDROID if a64 else SHA256), path)
        found = []
        for slot, (typ, addr) in image.rel.items():
            if (
                typ == image.relk
                and e.read(slot + 8, 8) == struct.pack("<Q", len(FILE))
                and e.read(addr, len(FILE)) == FILE
            ):
                found.append((slot, struct.unpack("<II", e.read(slot + 16, 8))))
        records(tag, found)
    if tag == "linux":
        ctx = Ctx(path)
        owners(ctx, found)
        check(ctx.rel[0x9BAC98] == 0x3C2530, "GOT control")
        pcs = dict(zip(METHODS, LINUX, strict=True))
    else:
        names = [(sym["name"], sym["value"]) for sym in e.symtab() if sym["type"] == 2]
        pcs = methods(names, "12graphwarrust" if parent else "11gw2_rebuild", token_probe is not None)
    u = map_elf(image)
    (token_probe or execute)(tag, u, pcs, a64=a64, previous=previous)


def map_elf(image):
    """Map a Side and its relative relocations for an offline trace."""
    e = image.elf
    u = machine(e.em == 183)
    regions = [s for s in e.secs if s["flags"] & 2 and s["size"] > 0]
    end = max(s["addr"] + s["size"] for s in regions)
    check(0 < end < 0x8000000)
    u.mem_map(0, (end + 4095) & -4096)
    for s in regions:
        if s["type"] == 8:  # SHT_NOBITS extends the mapping without file bytes.
            continue
        u.mem_write(s["addr"], e.data[s["offset"] : s["offset"] + s["size"]])
    for slot, (kind, addr) in image.rel.items():
        if kind == image.relk and slot + 8 <= end:
            u.mem_write(slot, struct.pack("<Q", addr))
    return u


def pe_machine(dll):
    base = dll.image_base
    sections = [s for s in dll.sections if s["rawsize"]]
    end = max(s["vaddr"] + s["rawsize"] for s in sections)
    u = machine(False)
    u.mem_map(base, (end + 4095) & -4096)
    for s in sections:
        u.mem_write(base + s["vaddr"], dll.data[s["rawptr"] : s["rawptr"] + s["rawsize"]])
    return u


def windows(path, version, previous=False, token_probe=None, *, xy_only=False):
    dll = PE(path)
    if version in WIN:
        check(sha256(dll.data).hexdigest() == WIN[version], path)
        found = list(slots(dll.data, dll.off2va))
        records(version, found)
    sec = dll.sec(".text")
    base = dll.image_base
    names = [(name, base + sec["vaddr"] + off) for name, off, j, *_ in dll.symbols() if j == sec["idx"]]
    pcs = methods(names, "12graphwarrust" if version in WIN else "11gw2_rebuild", token_probe is not None)
    if version in WIN:
        windows_calls(dll, version, pcs, dict(found))
    u = pe_machine(dll)
    if xy_only:
        check(token_probe is None and not previous and version not in WIN, version)
        execute(version, u, pcs, win=True, xy_only=True)
    else:
        (token_probe or execute)(version, u, pcs, win=True, previous=previous)


def mac(token_probe=None):
    versions, _ = load()
    for version, images in versions.items():
        for arch, image in images.items():
            name = f"{version} {arch}"
            records(name, list(slots(image.data, lambda a: a)))
            pcs = {f: image.one(f"<graphwarrust::math_function::MathFunction>::{f}") for f in METHODS}
            start, calls, _ = parser_calls(image)
            check(start == pcs["new"])
            print(name, "collect/token/drop/convert", *map(hex, calls))
            u = machine(arch == "arm64")
            load_segments(u, image.data)
            (token_probe or execute)(name, u, pcs, a64=arch == "arm64")


def raw(x):
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def q(*words):
    return struct.pack(f"<{len(words)}Q", *words)


def execute(tag, u, pcs, *, win=False, a64=False, previous=False, xy_only=False, historical_full=False):
    # Give the slice, Vec and index separate locations. Track reads instead of
    # relying on a faulty address to cause an emulation failure.
    vec, data, cur, end = (0x10000000 + n for n in (0, 64, 32, 0x2000))
    u.mem_map(vec, 0x20000)
    sp = vec + 0x1F000 - (0 if a64 else 8)
    size = (1 << 64) - 1
    fp = arm.UC_ARM64_REG_D0 if a64 else x86.UC_X86_REG_XMM0
    if a64:
        args = arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2
    elif win:
        args = x86.UC_X86_REG_RCX, x86.UC_X86_REG_RDX, x86.UC_X86_REG_R8
    else:
        args = x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX
    incoming, reads = [], []

    def entry(uc, _, __, ___):
        received = tuple(uc.reg_read(r) for r in args)
        if not previous:
            check(received[0] == vec, received)
            if xy_only:
                check(uc.reg_read(x86.UC_X86_REG_R9) == cur, tag)
            elif win:
                frame = uc.reg_read(x86.UC_X86_REG_RSP)
                check(uc.mem_read(frame + 40, 8) == q(cur))
            else:
                check(received[1] == cur, received)
        else:
            check(received == (data, len(tags), cur), received)
        incoming.append(struct.unpack("<Q", uc.mem_read(cur, 8))[0])

    def access(uc, op, address, n, value, user):
        reads.append((address - vec, n))

    def old_call(uc, *_):
        t = uc.reg_read(args[0])
        check(bytes(uc.mem_read(t, 8)) == q(tags[(t - data) // 16]))
        values = tuple(uc.reg_read(fp + int(win) + n) & size for n in range(5))
        check(values[:3] == xyz, "early x/y/dy")
        if win:
            current = uc.reg_read(x86.UC_X86_REG_RSP)
            site = 0x1800944C1 if tag == "early2026" else pcs[EVAL] + 0xE1
            check(uc.mem_read(current, 8) == q(site), "early caller")
            operands = struct.unpack("<QQ", uc.mem_read(current + 40, 16))
        else:
            operands = values[3:]
        calls.append((tags[(t - data) // 16], *operands))

    start = pcs[EVAL]
    u.hook_add(UC_HOOK_CODE, entry, begin=start, end=start)
    u.hook_add(UC_HOOK_MEM_READ, access, begin=vec, end=vec + 23)
    check(not historical_full or not (previous or xy_only), tag)
    old = tag == "early2026" or historical_full
    if TOKEN in pcs and not old:

        def unexpected(*args):
            raise AssertionError(f"{tag}: unexpected standalone token dispatch")

        handle = u.hook_add(UC_HOOK_CODE, unexpected, begin=pcs[TOKEN], end=pcs[TOKEN])
    if old:
        if tag == "early2026":
            check(pcs[TOKEN] == 0x1800944E0)
        handle = u.hook_add(UC_HOOK_CODE, old_call, begin=pcs[TOKEN], end=pcs[TOKEN])
    if TOKEN in pcs:
        print(tag, "symbols" if tag != "linux" else "entries", *(f"{name}={pc:#x}" for name, pc in pcs.items()))
    # In the Windows cdylib-only control, all callers set dy to +0.
    # Keep the poison value in XMM3 even when the optimized ABI drops dy.
    dy = 0.0 if xy_only else -3.0
    cases = [
        ([], 0, 0, 0),
        ([0], 2, 2, 0),
        ([0], 0, 1, -0.0),
        ([1], 0, 1, 7.5),
        ([2], 0, 1, dy),
        ([17], 0, 1, 13.0),
        ([5, 2, 1], 0, 2, -dy),
        ([17, 4, 1, 5, 2, 17], 1, 5, 7.5 + dy),
        ([3, 17], 0, 2, 13.0),
    ]
    for tags, index, stop, value in cases:
        calls = []
        incoming.clear()
        reads.clear()
        xyz = tuple(map(raw, (-0.0, 7.5, -3.0)))
        u.mem_write(cur, q(index))
        u.mem_write(data, b"".join(q(t, raw(13)) for t in tags))
        u.mem_write(vec, q(16, data, len(tags)))
        if a64:
            u.reg_write(arm.UC_ARM64_REG_SP, sp)
            u.reg_write(arm.UC_ARM64_REG_LR, end)
        else:
            u.reg_write(x86.UC_X86_REG_RSP, sp)
            u.mem_write(sp, q(end))
        if previous:
            for r, value_ in zip(args, (data, len(tags), cur), strict=True):
                u.reg_write(r, value_)
        else:
            u.reg_write(args[0], vec)
            if not win:
                u.reg_write(args[1], cur)
        if win and previous:
            u.reg_write(fp + 3, xyz[0])
            u.mem_write(sp + 40, q(*xyz[1:]))
        else:
            for j, v in enumerate(xyz, int(win)):
                u.reg_write(fp + j, v)
            if xy_only:
                u.reg_write(x86.UC_X86_REG_R9, cur)
                u.mem_write(sp + 40, q(0))
            elif win:
                u.mem_write(sp + 40, q(cur))
        try:
            u.emu_start(start, end, count=5000)
        except UcError as err:
            layout = "slice" if previous else "Vec"
            raise RuntimeError(f"{tag} failed {layout} ABI, tokens={tags} cursor={index}: {err}") from err
        check(u.reg_read(arm.UC_ARM64_REG_PC if a64 else x86.UC_X86_REG_RIP) == end)
        check((u.reg_read(fp) & size, bytes(u.mem_read(cur, 8))) == (raw(value), q(stop)), (tag, tags, value))
        check(incoming == list(range(index, max(index + 1, stop + int(tags == [3, 17])))), incoming)
        if previous:
            check(not reads, reads)
        else:
            check((16, 8) in reads and (index >= len(tags) or (8, 8) in reads), (tag, reads))
        if old:
            check(
                [c[0] for c in calls] == list(reversed(tags[index:stop]))
                if len(tags) < 4
                else [c[0] for c in calls] == [1, 2, 5, 4],
                (tag, tags, calls),
            )
            if len(tags) == 6:
                check(calls == [(1, 0, 0), (2, 0, 0), (5, raw(-3), 0), (4, raw(7.5), raw(3))], calls)
    if TOKEN in pcs:
        u.hook_del(handle)
        vars_ = xyz if old else (0, 0, 0)
        for t, expected in enumerate((*vars_, raw(12.0), raw(6.0))):
            u.mem_write(data, q(t, raw(13)))
            u.reg_write(args[0], data)
            if a64:
                u.reg_write(arm.UC_ARM64_REG_SP, sp)
                u.reg_write(arm.UC_ARM64_REG_LR, end)
            else:
                u.reg_write(x86.UC_X86_REG_RSP, sp)
                u.mem_write(sp, q(end))
            doubles = raw(9), raw(3), raw(8)
            if old:
                if win:
                    u.mem_write(sp + 40, q(*doubles[:2]))
                doubles = xyz if win else (*xyz, *doubles[:2])
            for j, v in enumerate(doubles, int(win)):
                u.reg_write(fp + j, v)
            u.emu_start(pcs[TOKEN], end, count=300)
            check(u.reg_read(arm.UC_ARM64_REG_PC if a64 else x86.UC_X86_REG_RIP) == end)
            check((u.reg_read(fp) & size) == expected, (tag, "single", t, hex(u.reg_read(fp) & size)))
        print(tag, hex(pcs[TOKEN]), "5 token", "coords" if old else "fold", "OK")
    label = "xy-only control" if xy_only else ("slice" if previous else "vec")
    print(tag, hex(start), len(cases), label, "OK")


def main():
    if not __debug__:
        raise SystemExit("Run without -O for the imported image loaders")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", required=True, action="store_true")
    for flag, abi in (("--player", "Vec"), ("--previous", "slice")):
        ap.add_argument(
            flag,
            type=Path,
            action="append",
            default=[],
            help=f"unstripped player ELF or AMD64 DLL with {abi} input, repeatable",
        )
    ap.add_argument("--windows-xy", type=Path, action="append", default=[],
                    help="Windows cdylib-only control, dy optimized out and cursor in R9")
    opts = ap.parse_args()
    paths = opts.player + opts.previous + opts.windows_xy
    check(len(paths) == len({p.resolve(strict=True) for p in paths}), "duplicate player")
    elf(REF / "game/libgraphwarrust.so", "linux")
    elf(REF / "steam/android-2.0.60/libgraphwarrust.so", "android")
    for name in WIN:
        windows(REF / f"windows/graphwarrust-{name}.dll", name)
    mac()
    for path in opts.windows_xy:
        check(path.suffix == ".dll", path)
        windows(path, str(path), xy_only=True)
    for paths, prev in ((opts.player, False), (opts.previous, True)):
        for path in paths:
            (windows if path.suffix == ".dll" else elf)(path, str(path), prev)


if __name__ == "__main__":
    main()
