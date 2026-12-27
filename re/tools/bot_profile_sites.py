#!/usr/bin/env python3
"""Check the computer-player file's empty interval and the five profile borrow sites."""

import argparse
import hashlib
import re
import struct
from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from arm64_sym import Elf, find_so, pretty
from linux_oracle import REF_DIR, SHA256, _require as check
from macos_history import load
from macos_grid_check import references
from setup_guard_paths import direct
from v2_task_d12_calls import LinuxElf
from win_names import PE
from entity_source_gap import ANDROID, WINDOWS

MODULE = "graphwar_computer_player_manager"
FILE = f"src/{MODULE}.rs".encode()
OWNER = f"graphwarrust::{MODULE}::GraphwarComputerPlayerManager"
ADD = "add_computer_player"
PROFILE = [(i, 26) for i in range(195, 204, 2)]
BASE = """84:33 195:26 197:26 199:26 201:26 203:26 221:72 245:42 246:42 248:48
276:126 276:135 277:71 278:121 278:130 279:118 279:127 280:118 280:127
281:126 281:135 282:118 282:127 283:122 283:131 321:18 331:18""".split()
REMOTE = "<graphwarrust::graphwar_remote_event_handler::GraphwarRemoteEventHandler>::handle_server_remote_event"
METHODS = {
    ADD,
    "is_computer_player",
    "new",
    "handle_tick",
    "handle_turn_info_event",
    "computer_function_thread",
    "handle_entity_removed_event",
    "subscribe_to_events_event_handler",
}


def locations(read, pairs):
    result = {}
    for s, p in pairs:
        if read(p, len(FILE)) == FILE:
            n, line, col = struct.unpack("<QII", read(s + 8, 16))
            if n == len(FILE):
                result[s] = (line, col)
    return result


def decode(data, addr, arm=False):
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    return list(md.disasm(data, addr))


def audit(label, locs, ops, arm=False):
    refs = [locs[t] for t in references(ops, arm) if t in locs]
    extra = label.startswith(("Mac-2.0.53", "Mac-2.0.54", "win-early"))
    seen = [f"{i}:{j}" for i, j in sorted(locs.values())]
    check(seen == BASE + ["369:35"] * int(extra), (label, seen))
    check(sorted(refs) == PROFILE, (label, refs))
    print(label, hex(ops[0].address), len(locs), "locations, five profile slots", refs)


def linux():
    e = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    check(hashlib.sha256(e.data).hexdigest() == SHA256)
    lits = {
        lo + m.start()
        for lo, hi, off, _ in e.segs
        for m in re.finditer(re.escape(FILE), e.data[off : off + hi - lo])
    }
    locs = locations(e.rd, ((p, q) for p, q in e.rel.items() if q in lits))
    ops = list(e.disasm_fde(0x478FC0))
    audit("Linux", locs, ops)
    check(
        e.rel[0x9BAC98] == 0x3C2530
        and (0x3C30C1, 0x3C2530) in direct(e.disasm_fde(0x3C2BC0), e)
    )
    check(
        [p for p, t in direct(ops, e) if t == 0x3D3530]
        == [0x4791F9, 0x479271, 0x4792EC, 0x479366, 0x4793A6]
    )
    # Two ambiguous compiler-generated drop candidates share a fingerprint
    # but their vtables point to different thread tasks.
    for slot, drop, size, run, site, inner in (
        (0x955950, 0x43C300, 176, 0x43B3B0, 0x43B49F, 0x438780),
        (0x968C78, 0x57C030, 848, 0x57AF20, 0x57AFC8, 0x57A150),
    ):
        check(e.rel[slot] == drop and e.rel[slot + 24] == run)
        check(struct.unpack("<QQ", e.rd(slot + 8, 16)) == (size, 8))
        check((site, inner) in direct(e.disasm_fde(run), e))
        print(
            "vtable",
            hex(slot),
            "drop",
            hex(drop),
            size,
            "bytes, call",
            hex(run),
            "->",
            hex(inner),
        )
    check((0x438810, 0x47A300) in direct(e.disasm_fde(0x438780), e))
    reqwest = []
    for i in e.disasm_fde(0x57A150):
        if i.mnemonic != "lea" or "rip" not in i.op_str:
            continue
        p = e.rip_target(i)
        if p in e.rel:
            length = struct.unpack("<Q", e.rd(p + 8, 8))[0]
            if 0 < length < 256 and e.rd(e.rel[p], length).endswith(
                b"/reqwest-0.12.5/src/blocking/client.rs"
            ):
                reqwest.append(i.address)
    check(reqwest == [0x57A287, 0x57A32B, 0x57A3D9, 0x57A4BB, 0x57A588], reqwest)
    print("0x57a150 reqwest blocking client locations", *[hex(i) for i in reqwest])


def android():
    a = Elf(find_so())
    check(hashlib.sha256(a.data).hexdigest() == ANDROID)
    s = a.secs[".rela.dyn"]
    rows = struct.iter_unpack("<QQq", a.data[s["off"] : s["off"] + s["size"]])
    locs = locations(a.read, ((p, q) for p, t, q in rows if t == 1027))
    names = [(pretty(n), p, size) for n, p, size in a.symbols() if MODULE in n]
    [(pc, size)] = [
        (p, size) for n, p, size in names if n.startswith(OWNER + "::" + ADD + "::")
    ]
    audit("Android", locs, decode(a.read(pc, size), pc, True), True)
    return {
        n[len(OWNER) + 2 :].split("::")[0]
        for n, _, _ in names
        if n.startswith(OWNER + "::")
    }


def win(ver):
    p = PE(REF_DIR / "windows" / f"graphwarrust-{ver}.dll")
    check(hashlib.sha256(p.data).hexdigest() == WINDOWS[ver])
    locs = locations(p.read, ((s, p.u64(s)) for t, s in p.relocs() if t == 10))
    sec = p.sec(".text")
    names = {
        pc + sec["vaddr"] + p.image_base: pretty(n)
        for n, pc, idx, *_ in p.symbols()
        if idx == sec["idx"] and MODULE in n
    }
    sizes = {p.image_base + x: y - x for x, y in p.pdata_funcs()}
    [entry] = [pc for pc, n in names.items() if n.startswith(OWNER + "::" + ADD + "::")]
    audit("win-" + ver, locs, decode(p.read(entry, sizes[entry]), entry))
    return {
        n[len(OWNER) + 2 :].split("::")[0]
        for n in names.values()
        if n.startswith(OWNER + "::")
    }


def mac():
    prefix = f"<{OWNER}>::"
    names = set()
    history = load()[0]
    check(set(history) == {"2.0.53", "2.0.54", "2.0.57", "2.0.60"})
    for ver, images in history.items():
        check(set(images) == {"arm64", "x86_64"})
        for arch, m in images.items():
            locs = {}
            for s in re.finditer(re.escape(FILE), m.data):
                for p in re.finditer(
                    re.escape(struct.pack("<QQ", s.start(), len(FILE))), m.data
                ):
                    locs[p.start()] = struct.unpack_from("<II", m.data, p.start() + 16)
            standalone = ver in ("2.0.53", "2.0.54")
            check((prefix + ADD in m.names) == standalone)
            pc = m.one(prefix + ADD if standalone else REMOTE)
            arm = arch == "arm64"
            method = ADD if standalone else "handle_server_remote_event"
            audit(f"Mac-{ver}-{arch} {method}", locs, decode(m.span(pc), pc, arm), arm)
            names.update(
                n[len(prefix) :].split("::")[0] for n in m.names if n.startswith(prefix)
            )
    return names


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.parse_args()
    linux()
    names = android()
    for ver in WINDOWS:
        names.update(win(ver))
    names.update(mac())
    check(names == METHODS, sorted(names))
    print("direct names or closure parents:", *sorted(names))
