#!/usr/bin/env python3
"""Recheck the apparent root 905..1245 gap on pinned originals only.

Run from re/tools or set PYTHONPATH=re/tools. No tables are written.
"""

import argparse
from bisect import bisect_right
from hashlib import sha256
import re
import struct

import capstone as cs
from capstone.arm64_const import ARM64_OP_IMM
from capstone.x86_const import X86_REG_RIP

import file_structure
import win_names
from linux_oracle import REF_DIR, SHA256
from loc_xrefs import LocXrefs
from macos_history import load
from macos_symbols import Mach, images
from media_capture_oracle import Capture
from naming_android import Side
from replay_capture_oracle import rows as video_rows
from root_args_oracle import Arguments, CASES, DI


PATH = b"src/graphwar_root_node.rs"
INODE = "<graphwarrust::graphwar_root_node::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::"
TAG = "graphwar_root_node..GraphwarRootNode$u20$as$u20$godot_core..gen..classes..node..re_export..INode$GT$"
MEDIA = {939, 1022, 1096}
MAC_MORE = {(965, 59), (1047, 67), (1121, 59)}
INIT = {1215: "command line arguments", 1223: "--broker_address", 1234: "--crash_report_address"}
LIMITS = (904, 1246)  # both exclusive
# Linux line/column pairs. Compare every pair, not just the count.
BASE = {
    tuple(map(int, s.split(":")))
    for s in (
        "929:68 929:91 929:112 934:104 939:29 956:53 958:57 960:57 968:49 981:41 982:41 "
        "996:68 996:91 996:112 1004:74 1009:61 1017:104 1022:29 1040:53 1042:66 1043:67 1049:53 1055:42 "
        "1070:60 1070:83 1070:104 1078:66 1083:53 1091:96 1096:21 1114:45 1116:58 1117:59 1123:45 1126:39 1129:34"
    ).split()
}
METHODS = ("init", "process")
LINUX = {"init": (0x3A22F0, 0x3A2E0E), "process": (0x3A5760, 0x3AA696)}


def verify(path, expected):
    path = REF_DIR / path
    assert sha256(path.read_bytes()).hexdigest() == expected, path
    return path


def legacy(sym):
    for method in METHODS:
        if TAG + str(len(method)) + method + "17h" in sym:
            return method


def elf(path, arm):
    e = Side(path, "android" if arm else "linux")
    locs = {}
    for slot, (kind, v) in e.rel.items():
        if (
            kind == e.relk
            and e.elf.read(v, len(PATH)) == PATH
            and e.elf.read(slot + 8, 8) == struct.pack("<Q", len(PATH))
        ):
            locs[slot] = struct.unpack("<II", e.elf.read(slot + 16, 8))
    if arm:
        bodies = {
            legacy(s["name"]): (s["value"], e.elf.read(s["value"], s["size"]))
            for s in e.elf.symtab(".symtab")
            if legacy(s["name"])
        }
    else:
        bodies = {k: (a, e.elf.read(a, b - a)) for k, (a, b) in LINUX.items()}
    return locs, bodies, e.elf.read


def windows():
    pe = win_names.PE(
        verify(
            "windows/graphwarrust-2.0.60.dll",
            "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
        )
    )
    locs = {
        p: (line, c)
        for p, (f, line, c) in win_names.find_locations(pe, False).items()
        if f == PATH.decode()
    }
    ta = pe.sec(".text")
    starts = win_names.function_starts(pe, False)
    bodies = {}
    for n, x, sec, *_ in pe.symbols():
        if sec == ta["idx"] and (method := legacy(n)):
            p = pe.image_base + ta["vaddr"] + x
            bodies[method] = (p, pe.read(p, starts[bisect_right(starts, p)] - p))
    return locs, bodies, pe.read


def mac(im):
    raw = im.data
    locs = {}
    for pos in re.finditer(re.escape(PATH + b"\0"), raw):
        pat = re.escape(struct.pack("<QQ", pos.start(), len(PATH)))
        for m in re.finditer(pat, raw):
            locs[m.start()] = struct.unpack_from("<II", raw, m.start() + 16)
    bodies = {k: (im.one(INODE + k), im.span(im.one(INODE + k))) for k in METHODS}
    return locs, bodies, lambda a, n: raw[a : a + n]


def instructions(arm, raw, start):
    d = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM) if arm else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    d.detail = True
    return list(d.disasm(raw, start))


def references(arm, instructions):
    pages = {}
    for j, i in enumerate(instructions):
        op = i.operands
        if not arm:
            if i.mnemonic == "lea" and op[1].mem.base == X86_REG_RIP:
                yield j, i.address + i.size + op[1].mem.disp
        else:
            if (
                i.mnemonic == "add"
                and op[1].reg in pages
                and op[2].type == ARM64_OP_IMM
                and op[2].shift.value == 0
            ):
                yield j, pages[op[1].reg] + op[2].imm
            if i.mnemonic == "adr":
                yield j, op[1].imm
            for reg in i.regs_access()[1]:
                pages.pop(reg, None)
            if i.mnemonic == "adrp":
                pages[op[0].reg] = op[1].imm


def deadline(arm, inst, j, symbols):
    # Match the full sequence between now() and the write of the new instant.
    now = symbols.one("<std::time::Instant>::now")
    add = symbols.one("<std::time::Instant as core::ops::arith::Add<core::time::Duration>>::add")
    if arm:
        first, last = inst[j - 2], inst[j + 3]
        assert first.mnemonic == last.mnemonic == "bl"
        assert inst[j].op_str.startswith("x4, x4, #")
        assert [(i.mnemonic, i.op_str) for i in inst[j + 1 : j + 3]] == [
            ("mov", "w2, #3"),
            ("mov", "w3, #0"),
        ]
        assert inst[j + 4].op_str == "x0, [x19, #0x15d0]"
    else:
        first, last = inst[j - 2], inst[j + 4]
        assert first.mnemonic == last.mnemonic == "call"
        assert inst[j - 1].op_str == "esi, edx" and inst[j].op_str.startswith("r8, [rip + ")
        assert [(i.mnemonic, i.op_str) for i in inst[j + 1 : j + 4]] == [
            ("mov", "edx, 3"),
            ("mov", "rdi, rax"),
            ("xor", "ecx, ecx"),
        ]
        assert inst[j + 5].op_str == "qword ptr [rbx + 0x15d0], rax"
    assert (first.operands[0].imm, last.operands[0].imm) == (now, add)
    return last.address


def inspect(name, arm, sample, *, shift=0, symbols=None, startup=set(INIT)):
    locs, bodies, read = sample
    target = BASE | (MAC_MORE if name.startswith("mac") else set())
    # Historical shifts apply only within the observed media block.
    lo, hi = (928, 1130) if shift else LIMITS
    found = {(line + shift, col) for line, col in locs.values() if lo < line + shift < hi}
    assert found == target, (name, found ^ target)
    assert sorted(bodies) == list(METHODS)
    logs = {}
    for method, (start, raw) in bodies.items():
        inst = instructions(arm, raw, start)
        seen = []
        calls = {}
        formats = {}
        for j, tgt in references(arm, inst):
            if tgt in locs:
                line, c = locs[tgt]
                if lo < line + shift < hi:
                    seen.append((line + shift, c))
                    if symbols and (line, c) in MAC_MORE:
                        calls[line] = deadline(arm, inst, j, symbols)
            # Match exactly the start of the Rust format string, never a substring
            # of the next constant in a pool of tightly packed literals.
            b = read(tgt, 48) or b""
            if b.startswith(b"\x01[\xc0"):
                m = re.match(rb"] " + re.escape(PATH) + rb":(\d+) - ", b[4:])
                if m and b[3] == m.end() and b[4 + m.end()] in (0, 192):
                    formats[tgt] = int(m[1])
        expect = sorted(target) if method == "process" else []
        assert sorted(seen) == expect, (name, method, seen)
        want_logs = {line - shift for line in MEDIA} if method == "process" else startup
        assert sorted(formats.values()) == sorted(want_logs), (name, method, formats)
        if method == "process" and symbols:
            assert set(calls) == {line for line, c in MAC_MORE}
        print(
            name,
            method,
            hex(start),
            "slots",
            len(seen),
            "formats",
            sorted(formats.values()),
            "add",
            sorted((line, hex(p)) for line, p in calls.items()),
        )
        logs[method] = formats
    return logs


def linux_bind(logs):
    observed = {}

    class Arg(Arguments):
        def log(self, uc):
            super().log(uc)
            observed[logs["init"][uc.reg_read(DI)]] = self.row["logs"][-1].split(":")[0]

    for case in ("bad_port", "bad_addresses"):
        Arg(["Graphwar.x86_64", *CASES[case]]).run()
    assert observed == {line: "Failed to parse " + arg for line, arg in INIT.items()}, observed
    shots = [("screenshot", Capture().run("Linux", "/pictures", 7, 0)["logs"])]
    shots.extend((r["name"], r["logs"]) for r in video_rows())
    media = set()
    for action, lines in shots:
        for line in lines:
            m = re.search(re.escape(PATH.decode()) + r":(\d+) - saving ", line)
            if m:
                media.add((int(m[1]), action))
    assert media == {(939, "screenshot"), (1022, "save_summary"), (1096, "save_clip")}, media
    print("Linux emulated", sorted(media | set(observed.items())))


def linux_clusters(path, slots):
    ix = LocXrefs(path, verbose=False)
    assert {p: (line, c) for p, (f, line, c) in ix.locs.items() if f == PATH.decode()} == slots
    per_func, by_line, _, _ = file_structure.collect_anchors(ix, False)
    groups = file_structure.module_clusters(
        file_structure.group_by_module(per_func)[PATH.decode()]
    )
    a, b = next((a, b) for a, b in zip(groups, groups[1:]) if (a["hi"], b["lo"]) == LIMITS)
    assert a["addrs"] == [0x3B00D0] and b["addrs"] == [0x3B56C0]
    p = next(g for g in groups if LINUX["process"][0] in g["addrs"])
    assert p["pos"] < a["pos"] and (p["lo"], p["hi"], p["n"]) == (635, 1445, 47)
    lines = {line for (f, line) in by_line if f == PATH.decode() and LIMITS[0] < line < LIMITS[1]}
    assert lines == {line for line, _ in BASE}
    assert all(
        set(ix.funcs_of_loc(s)) == {LINUX["process"][0]}
        for s, (line, c) in slots.items()
        if line in lines
    )

    def widest(interior):
        marks = sorted(set(LIMITS) | interior)
        return max((b - a - 1, a + 1, b - 1) for a, b in zip(marks, marks[1:]))

    assert widest(lines) == (116, 1130, 1245)
    assert widest(lines | set(INIT)) == (85, 1130, 1214)
    print(
        "Linux group positions process/A/B",
        p["pos"],
        a["pos"],
        b["pos"],
        "anchored lines",
        len(lines),
        "widest",
        widest(lines),
        "incl. formats",
        widest(lines | set(INIT)),
    )


def historical_log(im, arm, locs, version):
    # Deliberately independent of media offsets. No extrapolation to 2.0.60.
    name = "<graphwarrust::graphwar_root_node::GraphwarRootNode>::log"
    if version == "2.0.60":
        assert name not in im.names
        return
    addr = im.one(name)
    spots = [
        locs[t] for _, t in references(arm, instructions(arm, im.span(addr), addr)) if t in locs
    ]
    assert spots == [(1122 if version == "2.0.57" else 1098, 9)], spots
    print("mac", version, "arm64" if arm else "x86_64", "log", hex(addr), spots)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--history", action="store_true", help="also check historical macOS archives")
    args = ap.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O; all assertions are required")
    path = verify("game/libgraphwarrust.so", SHA256)
    linux = elf(path, False)
    linux_bind(inspect("linux", False, linux))
    inspect("windows", False, windows())
    android = verify(
        "steam/android-2.0.60/libgraphwarrust.so",
        "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
    )
    inspect("android", True, elf(android, True))
    versions = load()[0] if args.history else {"2.0.60": images()}
    deltas = {
        "2.0.53": (39, {1143}),
        "2.0.54": (39, {1143}),
        "2.0.57": (15, {1169, 1179}),
        "2.0.60": (0, set(INIT)),
    }
    if args.history:
        assert set(versions) == set(deltas)
    for v, pair in versions.items():
        assert set(pair) == {"arm64", "x86_64"}
        shift, startup = deltas[v]
        for arch, im in pair.items():
            symbols = (
                Mach(arch, im.data, extra_crates=(b"7Instant3now", b"8DurationE3add"))
                if not shift
                else None
            )
            sample = mac(im)
            historical_log(im, arch == "arm64", sample[0], v)
            inspect(
                "mac " + v + " " + arch,
                arch == "arm64",
                sample,
                shift=shift,
                symbols=symbols,
                startup=startup,
            )
    linux_clusters(path, linux[0])


if __name__ == "__main__":
    main()
