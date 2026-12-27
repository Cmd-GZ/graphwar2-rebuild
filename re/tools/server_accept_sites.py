#!/usr/bin/env python3
"""Check original connection setup and the accept error format, without running a server.

Run from the repository root with --check.
Optional --previous/--player accept optimized, unstripped Linux x86-64 libraries.
"""

import argparse
import hashlib
import re
import struct
import subprocess
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs

from arm64_sym import Elf, find_so, pretty
from linux_oracle import REF_DIR, _require as check
from macos_grid_check import references
from macos_history import load
from setup_guard_paths import direct
from v2_task_d12_calls import LinuxElf
from win_names import PE

MODULE = "graphwar_server_connection_handler"
FILE = f"src/{MODULE}.rs".encode()
OWNER = f"graphwarrust::{MODULE}::GraphwarServerConnectionHandler"
LOC = """50:59 68:28 68:76 70:28 206:42 207:97 208:18 224:97 225:18
233:105 234:42 238:34 242:18 247:97 248:18 258:99 259:41 291:105 292:41
303:38 316:18 326:18 336:38 350:38""".split()
ANDROID = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
WINDOWS = "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"
INNER = b"\x0aIO error: \xc0\0"
OUTER = b"\x01[\xc0\x32] " + FILE + b":196 - \xc0\x01\n\0"
MERGED = b"\x01[\xc0\x3c] " + FILE + b":196 - IO error: \xc0\x01\n\0"
SUB = "subscribe_to_events_event_handler"


def locations(read, pairs):
    result = {}
    for s, p in pairs:
        if read(p, len(FILE)) == FILE:
            n, ln, col = struct.unpack("<QII", read(s + 8, 16))
            if n == len(FILE):
                result[s] = (ln, col)
    return result


def decode(data, addr, arm=False):
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    return list(md.disasm(data, addr))


def verify(tag, locs, code, read, arm=False):
    seen = [f"{n}:{c}" for n, c in sorted(locs.values())]
    check(seen == LOC, (tag, seen))
    sites = templates(code, read, arm)
    check([s for _, s in sites] == ["inner", "outer"], (tag, sites))
    print(
        tag,
        "24 Location slots, none at 71..205;",
        f"body={code[0].address:#x}",
        *(f"{k}={v:#x}" for v, k in sites),
    )


def templates(code, read, arm=False):
    return [
        (p, name)
        for p in references(code, arm)
        for name, pattern in (("inner", INNER), ("outer", OUTER), ("merged", MERGED))
        if read(p, len(pattern)) == pattern
    ]


def verify_borrows(code, sites):
    ops = {i.address: i for i in code}
    for p, name in zip(sites, ("mov", "inc", "mov", "inc"), strict=True):
        i = ops[p]
        check(i.mnemonic == name and " + 0x10]" in i.op_str, (hex(p), i.op_str))
        if name == "mov":
            check(i.op_str.endswith(", 0xffffffffffffffff"), (hex(p), i.op_str))
    print(
        "  exclusive borrow, release, exclusive borrow, release:",
        *(hex(p) for p in sites),
    )


def linux():
    e = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    check(
        e.rel[0x9BAC98] == 0x3C2530
        and (0x3C30C1, 0x3C2530) in direct(e.disasm_fde(0x3C2BC0), e),
        "GOT control",
    )
    lits = {
        lo + m.start()
        for lo, hi, off, _ in e.segs
        for m in re.finditer(re.escape(FILE), e.data[off : off + hi - lo])
    }
    locs = locations(e.rd, ((s, p) for s, p in e.rel.items() if p in lits))
    new, tick = map(e.disasm_fde, (0x4500C0, 0x45B020))
    verify("Linux 2.0.60", locs, tick, e.rd)
    verify_borrows(new, (0x4507CB, 0x4507F2, 0x450802, 0x450F3A))
    ops = {i.address: i for i in new + tick}
    for p, text in {
        0x4507B5: "mov r12, rax",
        0x4507C0: "cmp qword ptr [rax + 0x10], 0",
        0x4507C5: "jne 0x452bbd",
        0x4507F7: "jne 0x452bfb",
        0x452BC4: "jmp 0x452c02",
        0x450A32: "mov qword ptr [rsp + 0xd0], r12",
        0x450F32: "mov rax, qword ptr [rsp + 0xd0]",
        0x450F23: "cmp r15, 0x26",
        0x45B07C: "cmp al, 0xd",
        0x45B07E: "jne 0x45b230",
        0x45B08C: "jmp 0x45b2f1",
        0x45B10B: "jne 0x45b6d2",
        0x45B2D7: "je 0x45b2ec",
    }.items():
        i = ops[p]
        check(i.mnemonic + " " + i.op_str == text, (hex(p), i.mnemonic, i.op_str))
    check(ops[0x45B0F0].mnemonic == "lock xadd")
    for p, target in {
        0x452BBD: (68, 28),
        0x452BDC: (68, 76),
        0x452BFB: (70, 28),
        0x45B6E5: (206, 42),
    }.items():
        check(locs[e.rip_target(ops[p])] == target)
    calls = dict(direct(new + tick, e))
    for p, target in {
        0x4507E3: 0x8F44F0,
        0x452C02: 0x9252F0,
        0x45B057: 0x8FCB70,
        0x45B0BB: 0x8FCB70,
        0x45B077: 0x447470,
        0x45B102: 0x8F44F0,
        0x45B23D: 0x74B510,
        0x45B276: 0x91DED0,
        0x45B2C6: 0x906630,
        0x45B2E6: 0x528070,
        0x45B2F1: 0x45F160,
    }.items():
        check(calls[p] == target, (hex(p), hex(calls[p])))
    for p, target in {
        0x45B25F: 0x1A1A58,
        0x45B29D: 0x4DC3F0,
        0x45B2AE: 0x4477B0,
        0x45B2BA: 0x1B1CCC,
    }.items():
        check(e.rip_target(ops[p]) == target)
    vtables = [
        e.rip_target(i)
        for i in new
        if 0x450802 < i.address < 0x450F3A
        and i.mnemonic == "lea"
        and i.op_str.startswith("r8, [rip ")
    ]
    check(vtables == [*range(0x956F28, 0x957019, 40), 0x957018], vtables)
    check(
        [e.rel[p + 32] for p in vtables[:-1]]
        == [0x45ACD0, 0x45ACF0, 0x45ACB0, 0x45AD10, 0x45AC70, 0x45AC70, 0x45AC90]
    )
    print(
        "  7 subscription vtables, 6 bodies; log path UTC -> format -> print -> dealloc -> drop"
    )


def android():
    a = Elf(find_so())
    check(hashlib.sha256(a.data).hexdigest() == ANDROID)
    s = a.secs[".rela.dyn"]
    rows = struct.iter_unpack("<QQq", a.data[s["off"] : s["off"] + s["size"]])
    locs = locations(a.read, ((p, q) for p, t, q in rows if t == 1027))
    names = [(pretty(n), p, size) for n, p, size in a.symbols() if MODULE in n]
    [(pc, size)] = [
        (p, size) for n, p, size in names if n.startswith(OWNER + "::tick::")
    ]
    check(pc == 0x48C644)
    verify(
        "Android arm64 2.0.60", locs, decode(a.read(pc, size), pc, True), a.read, True
    )
    return {
        n[len(OWNER) + 2 :].split("::")[0]
        for n, _, _ in names
        if n.startswith(OWNER + "::")
    }


def windows():
    p = PE(REF_DIR / "windows/graphwarrust-2.0.60.dll")
    check(hashlib.sha256(p.data).hexdigest() == WINDOWS)
    locs = locations(p.read, ((s, p.u64(s)) for t, s in p.relocs() if t == 10))
    sec = p.sec(".text")
    names = {
        pc + sec["vaddr"] + p.image_base: pretty(n)
        for n, pc, idx, *_ in p.symbols()
        if idx == sec["idx"] and MODULE in n
    }
    sizes = {p.image_base + x: y - x for x, y in p.pdata_funcs()}

    def body(pc, method):
        check(names[pc].startswith(f"{OWNER}::{method}::"), names[pc])
        return decode(p.read(pc, sizes[pc]), pc)

    # The Windows tick body is inlined into the first subscription.
    verify("Windows x64 2.0.60 (subscription)", locs, body(0x18019FE00, SUB), p.read)
    verify_borrows(
        body(0x1801A0B90, "new"), (0x1801A0E1B, 0x1801A0E3A, 0x1801A0E44, 0x1801A1533)
    )
    check(names[0x18019F6B0].startswith(OWNER + "::get_client_id::"))
    return {
        n[len(OWNER) + 2 :].split("::")[0]
        for n in names.values()
        if n.startswith(OWNER + "::")
    }


def mac():
    methods = set()
    prefix = f"<{OWNER}>::"
    for ver, images in load()[0].items():
        for arch, m in images.items():
            locs = {}
            for s in re.finditer(re.escape(FILE), m.data):
                for p in re.finditer(
                    re.escape(struct.pack("<QQ", s.start(), len(FILE))), m.data
                ):
                    locs[p.start()] = struct.unpack_from("<II", m.data, p.start() + 16)
            pc = m.one(prefix + "tick")
            arm = arch == "arm64"
            verify(
                f"macOS {arch} {ver}",
                locs,
                decode(m.span(pc), pc, arm),
                lambda p, n: m.data[p : p + n],
                arm,
            )
            if ver == "2.0.60" and not arm:
                p = m.one(prefix + "new")
                check(p == 0x52860)
                verify_borrows(
                    decode(m.span(p), p), (0x52AF6, 0x52B1B, 0x52B25, 0x531C6)
                )
            methods.update(
                n[len(prefix) :].split("::")[0] for n in m.names if n.startswith(prefix)
            )
    return methods


def player(path, previous):
    data = path.read_bytes()
    check(
        data[:6] == b"\x7fELF\x02\x01" and struct.unpack_from("<H", data, 18)[0] == 62,
        "expected Linux x86-64 ELF",
    )
    phoff = struct.unpack_from("<Q", data, 32)[0]
    entsize, count = struct.unpack_from("<HH", data, 54)
    segments = []
    for i in range(count):
        typ, _, off, lo, _, n = struct.unpack_from("<IIQQQQ", data, phoff + i * entsize)
        if typ == 1:
            segments.append((lo, lo + n, off))

    def read(p, n):
        for lo, hi, off in segments:
            if lo <= p and p + n <= hi:
                return data[off + p - lo : off + p - lo + n]
        return b""

    symbols = {}
    for line in subprocess.check_output(
        ["nm", "-n", "-S", "-C", str(path.resolve())], text=True
    ).splitlines():
        pieces = line.split(None, 3)
        if len(pieces) != 4:
            continue
        m = re.match(
            r"<?gw2_rebuild::graphwar_server_connection_handler::GraphwarServerConnectionHandler(?:<L>)?>?::(new|tick)(?:::<.*>)?$",
            pieces[3],
        )
        if not m:
            continue
        pc, size = int(pieces[0], 16), int(pieces[1], 16)
        check(m[1] not in symbols, pieces[3])
        symbols[m[1]] = decode(read(pc, size), pc)
    check(
        set(symbols) == {"new", "tick"},
        f"{path}: expected unstripped, optimized new and tick",
    )
    tick, new = symbols["tick"], symbols["new"]
    sites = templates(tick, read)
    check(
        [k for _, k in sites] == (["merged"] if previous else ["inner", "outer"]), sites
    )
    exclusive = [
        i.address
        for i in new
        if i.mnemonic == "mov"
        and "[rsp " not in i.op_str
        and " + 0x10], 0xffffffffffffffff" in i.op_str
    ]
    print(
        path.parent.name,
        path.name,
        hashlib.sha256(data).hexdigest(),
        f"new={new[0].address:#x}",
        f"tick={tick[0].address:#x}",
        *(f"{k}={v:#x}" for v, k in sites),
    )
    if previous:
        limits = [
            i.address
            for i in new
            if i.mnemonic == "movabs" and i.op_str.endswith(", 0x7fffffffffffffff")
        ]
        check(limits and not exclusive, (limits, exclusive))
        print("  shared borrow limit at", hex(limits[0]))
    else:
        check(len(exclusive) == 2, ("expected two -1 stores", exclusive))
        x, y = exclusive
        releases = [
            i.address
            for i in new
            if i.mnemonic == "inc"
            and i.op_str.startswith("qword ptr [")
            and "[rsp " not in i.op_str
            and i.op_str.endswith(" + 0x10]")
        ]
        verify_borrows(
            new,
            (
                x,
                next(p for p in releases if x < p < y),
                y,
                next(p for p in releases if p > y),
            ),
        )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", action="append", type=Path, default=[])
    ap.add_argument("--player", action="append", type=Path, default=[])
    args = ap.parse_args()
    linux()
    names = android() | windows() | mac()
    check(
        names
        == {
            "new",
            "tick",
            "get_client_id",
            SUB,
            "handle_connection_removed_event",
            "handle_ban_connection_request_event",
            "handle_clear_bans_request_event",
            "forward_connection_specific_event",
            "forward_event",
        },
        names,
    )
    print("Visible owner methods or closure parents:", ", ".join(sorted(names)))
    for p in args.previous:
        player(p, True)
    for p in args.player:
        player(p, False)


if __name__ == "__main__":
    main()
