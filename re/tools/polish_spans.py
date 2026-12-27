#!/usr/bin/env python3
"""Check the closed bounds, selected roots, and writes of the infix converter.

Preallocated output keeps the sample inside reorder_recursive. Inputs are
normalized vectors from the original, not independent lexical test cases.
"""

import argparse
import json
import re
import struct
from hashlib import sha256
from pathlib import Path

from unicorn import (
    UC_ARCH_ARM64,
    UC_ARCH_X86,
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MODE_ARM,
    UC_MODE_64,
    UC_MEM_WRITE,
    Uc,
    arm64_const as a,
    x86_const as x,
)

from linux_oracle import ROOT, REF_DIR, SHA256, _require as check
from macos_history import load
from macos_machine import load_segments
from macos_parser import CONVERT
from module_container_oracle import ANDROID
from naming_android import Side
from win_names import PE

DLL = {
    "early2026": "05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540",
    "2.0.60": "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
}
PATH = b"src/polish_notation_converter.rs"
CASES = (
    "x",
    "sin(-x)",
    "sin(cos(x))",
    "ln(exp(2))",
    "(x+y)(x-y)",
    "2(x)y",
    "2^3^2",
    "-x^2",
    "x^-y",
    "2/(-3)",
    "sinx^2",
    "2^3",
    "x--y",
)


def tokens(line):
    result = []
    for word in line.split():
        t, _, bits = word.partition(":")
        check(bool(bits) == (t == "17"))
        result.append((int(t), int(bits, 16) if bits else None))
    return result


def cases():
    doc = ROOT / "fixtures/math_function_truth.jsonl"
    rows = [
        row for row in map(json.loads, doc.read_text().splitlines()) if row.get("text") in CASES
    ]
    check(sorted(row["text"] for row in rows) == sorted(CASES))
    return [(r["text"], tokens(r["infix"]), tokens(r["prefix"])) for r in rows]


def locations(data, va):
    records = {}
    for m in re.finditer(re.escape(PATH), data):
        p = va(m.start())
        if p is not None:
            for r in re.finditer(re.escape(pack(p, len(PATH))), data):
                records[va(r.start())] = struct.unpack_from("<II", data, r.start() + 16)
    return records


def addr(entries):
    [pc] = [
        pc
        for name, pc in entries
        if "25polish_notation_converter" in name
        and "23PolishNotationConverter17reorder_recursive" in name
    ]
    return pc


def vm(arm):
    return Uc(UC_ARCH_ARM64, UC_MODE_ARM) if arm else Uc(UC_ARCH_X86, UC_MODE_64)


def pack(*words):
    return struct.pack(f"<{len(words)}Q", *words)


def check_linux(u, records):
    # Separate the two index expressions without executing a panic path.
    for branch, failure, expected in (
        (0x4F54FA, 0x4F577C, (116, 55)),
        (0x4F5621, 0x4F5789, (36, 52)),
    ):
        code = u.mem_read(branch, 6)
        check(
            code[:2] == b"\x0f\x83"
            and branch + 6 + struct.unpack_from("<i", code, 2)[0] == failure
        )
        load_site = u.mem_read(failure, 7)
        check(load_site[:3] == b"\x48\x8d\x15")
        slot = failure + 7 + struct.unpack_from("<i", load_site, 3)[0]
        check(records[slot] == expected, (slot, records[slot]))
    check(u.mem_read(0x4F554C, 3) == b"\x4d\x8b\x08", "candidate pointer")


def elf(path, digest=None):
    side = Side(path, "polish")
    e = side.elf
    if digest:
        check(sha256(e.data).hexdigest() == digest, path)
    records = {
        loc: struct.unpack("<2I", e.read(loc + 16, 8))
        for loc, (t, p) in side.rel.items()
        if t == side.relk
        and e.read(loc + 8, 8) == pack(len(PATH))
        and e.read(p, len(PATH)) == PATH
    }
    arm = e.em == 183
    u = vm(arm)
    pc = (
        0x4F5450
        if digest == SHA256
        else addr((s["name"], s["value"]) for s in e.symtab() if s["type"] == 2)
    )
    secs = [s for s in e.secs if s["flags"] & 2 and s["type"] != 8 and s["size"]]
    end = max(s["addr"] + s["size"] for s in secs)
    check(end < 0x8000000)
    u.mem_map(0, (end + 4095) & -4096)
    for s in secs:
        u.mem_write(s["addr"], e.data[s["offset"] : s["offset"] + s["size"]])
    for loc, (t, p) in side.rel.items():
        if t == side.relk and loc + 8 <= end:
            u.mem_write(loc, pack(p))
    if digest == SHA256:
        check_linux(u, records)
    return u, pc, arm, False, records


def win(path, digest=None):
    dll = PE(path)
    if digest:
        check(sha256(dll.data).hexdigest() == digest)
    sec = dll.sec(".text")
    b = dll.image_base
    pc = addr((s, b + sec["vaddr"] + off) for s, off, i, *_ in dll.symbols() if i == sec["idx"])
    u = vm(False)
    end = max(s["vaddr"] + s["rawsize"] for s in dll.sections if s["rawsize"])
    u.mem_map(b, (end + 4095) & -4096)
    for s in dll.sections:
        if s["rawsize"]:
            u.mem_write(b + s["vaddr"], dll.data[s["rawptr"] : s["rawptr"] + s["rawsize"]])
    return u, pc, False, True, locations(dll.data, dll.off2va)


def mac(img):
    arm = img.arch == "arm64"
    u = vm(arm)
    load_segments(u, img.data)
    return u, img.one(CONVERT), arm, False, locations(img.data, lambda x: x)


# Only these right branches were entered through a loop in the previous
# builds. The third field is the output length at entry, not a byte offset.
PREVIOUS_TAIL = {
    "(x+y)(x-y)": {(6, 10, 4)},
    "-x^2": {(3, 3, 3)},
    "2(x)y": {(6, 6, 4), (2, 4, 3)},
    "2/(-3)": {(2, 5, 2)},
    "2^3": {(2, 2, 2)},
    "2^3^2": {(2, 2, 3), (4, 4, 4)},
    "sinx^2": {(3, 3, 3)},
    "x^-y": {(2, 3, 2)},
}


def run(label, image, ref=None, mode="original"):
    u, pc, arm, windows, records = image
    args = (
        (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2)
        if arm
        else (x.UC_X86_REG_RCX, x.UC_X86_REG_RDX, x.UC_X86_REG_R8)
        if windows
        else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX)
    )
    ip = a.UC_ARM64_REG_PC if arm else x.UC_X86_REG_RIP
    base = 0x10000000
    inp, out, end, sp = (base + i for i in (0x1000, 0x2000, 0x3000, 0x1F000))
    u.mem_map(base, 0x20000)
    if arm:
        u.reg_write(a.UC_ARM64_REG_SP, sp)
    else:
        sp -= 8
        u.reg_write(x.UC_X86_REG_RSP, sp)
    calls = []
    events = []

    def entry(uc, *_):
        vec, start, last = (uc.reg_read(r) for r in args)
        check(vec == base and 0 <= start <= last < n, (label, vec, start, last, n))
        (current,) = struct.unpack("<Q", uc.mem_read(base + 40, 8))
        check(current == sum(e[0] == "write" for e in events), (label, start, last, current))
        calls.append((start, last, current))
        events.append(("entry", start, uc.reg_read(ip)))

    # In the controls below only, change the root tag in guest memory
    # after its output token has been copied but before the next read.
    replace = None

    def access(uc, op, ad, size, v, _):
        loc = uc.reg_read(ip)
        if op == UC_MEM_WRITE:
            if ad == base + 40:
                check(size == 8 and 0 < v <= len(expected))
                events.append(("write", v, loc))
                if v == 1 and replace is not None:
                    root, tag = replace
                    check(uc.mem_read(out, 8) == pack(source[root][0]), (label, name, "copy"))
                    uc.mem_write(inp + 16 * root, pack(tag))
            return
        if inp <= ad < out:
            check(ad + size <= inp + n * 16, (name, ad, size))
            events.append(("tag" if (ad - inp) % 16 == 0 else "payload", (ad - inp) // 16, loc))
        elif ad < inp:
            events.append(("arg", ad - base, loc))

    # The next event is a recursive entry, a vector/input read, or another
    # length update. Stack traffic and output bytes are deliberately excluded.
    u.hook_add(UC_HOOK_CODE, entry, begin=pc, end=pc)
    u.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access, begin=base, end=out + 0xFFF)
    data = {}
    saved_sites = set()
    # Distinguish the tag used for arity from the one used for zero padding.
    controls = (
        ((0, 3, 1), 1, 0, (3, 0, 1), (3,)),
        ((0, 3, 1), 1, 5, (3, 0, 1), (3, 1)),
        ((0, 3, 1), 1, 9, (3, 0, 1), (3, 1)),
        ((3, 0), 0, 6, (3, 17, 0), (3, 17, 0)),
        ((6, 0), 0, 3, (6, 0), (6, 0)),
    )
    regular = [(n, src, dst, None) for n, src, dst in cases()]
    probes = [
        (f"replace {src} at {root} with {tag}",
         [(t, None) for t in src],
         [(t, 0 if t == 17 else None) for t in (old if mode == "previous" else current)],
         (root, tag))
        for src, root, tag, old, current in controls
    ]
    for name, source, expected, replace in regular + probes:
        n = len(source)
        check(0 < n <= 32 and 0 < len(expected) <= 32)
        calls.clear()
        events.clear()
        original = b"".join(pack(t, b or 0) for t, b in source)
        u.mem_write(inp, original)
        u.mem_write(out, b"\xa5" * 512)
        u.mem_write(base, pack(n, inp, n, 32, out, 0))
        if arm:
            u.reg_write(a.UC_ARM64_REG_LR, end)
        else:
            u.reg_write(x.UC_X86_REG_RSP, sp)
            u.mem_write(sp, pack(end))
        for r, v in zip(args, (base, 0, n - 1), strict=True):
            u.reg_write(r, v)
        u.emu_start(pc, end, count=100000)
        check(u.reg_read(ip) == end, (label, name))
        check(u.mem_read(base, 48) == pack(n, inp, n, 32, out, len(expected)))
        if replace is not None:
            root, tag = replace
            original = original[:16 * root] + pack(tag) + original[16 * root + 8:]
        check(u.mem_read(inp, n * 16) == original)
        src = [
            (t, b if t == 17 else None)
            for t, b in struct.iter_unpack("<QQ", u.mem_read(out, len(expected) * 16))
        ]
        check(src == expected, (name, src, expected))
        writes = [i for i, e in enumerate(events) if e[0] == "write"]
        check([events[i][1] for i in writes] == list(range(1, len(expected) + 1)), (name, writes))
        if replace is not None:
            continue
        post = []
        for i in writes:
            ev = events[i + 1 : i + 2]
            if ev and ev[0][0] == "tag":
                post.append(ev[0][1])
        data[name] = (tuple(calls), tuple(post), len(writes))
        saved_sites.update(
            events[i + 1][2] for i in writes if i + 1 < len(events) and events[i + 1][0] == "tag"
        )
        if mode == "original":
            check([source[k] for k in post] == expected, (label, name, post, expected))
    summary = (
        len(data),
        sum(len(r[0]) for r in data.values()),
        sum(len(r[1]) for r in data.values()),
        sum(r[2] for r in data.values()),
    )
    print(
        label,
        hex(pc),
        "cases/entries/reloads/writes",
        *summary,
        "sites",
        *(hex(k) for k in sorted(saved_sites)),
        "controls",
        len(probes),
        "locations",
        *(f"{n}:{c}" for n, c in sorted(records.values())),
    )
    if mode == "original":
        check(len(saved_sites) == 1, (label, saved_sites))
        check(sorted(records.values()) == [(36, 52), (116, 55)], (label, records))
        check(summary == (13, 39, 50, 50), summary)
        check(
            data["(x+y)(x-y)"]
            == (
                ((0, 10, 0), (0, 4, 1), (0, 1, 2), (3, 4, 3), (6, 10, 4), (6, 7, 5), (9, 10, 6)),
                (5, 2, 1, 3, 8, 7, 9),
                7,
            )
        )
        check(data["sin(cos(x))"] == (((0, 6, 0),), (0, 2, 4), 3))
        check(data["2^3"] == (((0, 2, 0), (0, 0, 1), (2, 2, 2)), (1, 0, 2), 3))
    if mode == "previous":
        for name, source, _ in cases():
            for start, last, current in PREVIOUS_TAIL.get(name, ()):
                check(
                    (start, last, current) in ref[name][0] and source[start - 1][0] in (6, 7, 8),
                    name,
                )
        check(len(records) == 3 and summary == (13, 29, 0, 50), (label, records, summary))
        ref = {
            n: (tuple(row for row in c if row not in PREVIOUS_TAIL.get(n, ())), (), w)
            for n, (c, _, w) in ref.items()
        }
    if ref is not None:
        for name in CASES:
            check(data[name] == ref[name], (label, name, data[name], ref[name]))
    if mode == "player":
        check(len(records) == 2, (label, records))
    return data


def main():
    if not __debug__:
        raise SystemExit("Image readers expect assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    args = parser.parse_args()
    ref = run("linux", elf(REF_DIR / "game/libgraphwarrust.so", SHA256))
    run("android", elf(REF_DIR / "steam/android-2.0.60/libgraphwarrust.so", ANDROID), ref)
    for ver, digest in DLL.items():
        run("win" + ver, win(REF_DIR / f"windows/graphwarrust-{ver}.dll", digest), ref)
    for ver, imgs in load()[0].items():
        for arch, img in imgs.items():
            run("mac" + ver + arch, mac(img), ref)
    check(
        len(set(args.previous + args.player)) == len(args.previous + args.player),
        "duplicate image",
    )
    for mode, paths in (("previous", args.previous), ("player", args.player)):
        for path in paths:
            run(
                f"{mode} {path.parent.name}",
                (win if path.suffix == ".dll" else elf)(path),
                ref,
                mode,
            )


if __name__ == "__main__":
    main()
