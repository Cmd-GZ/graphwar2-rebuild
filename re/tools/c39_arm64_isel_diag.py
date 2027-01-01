#!/usr/bin/env python3
"""Compare Android and macOS arm64 string loads with player code and optional compiler dumps.

Each --player checks machine code. Each --isel-log separately compares the
recorded CodeGen Prepare, selection and final load/store optimization dumps
of one dispatch function. No single-pass attribution or ELF/log pairing is
inferred from these observations.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import re
import subprocess
from unittest import TestCase

import capstone as cs

from itch_reference import require
from naming_android import Elf64

MD = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
TAGS = (
    (51, "GraphwarGraphicsManager", "set_skin_graphics"),
    (53, "GraphwarGraphicsManager", "set_face_graphics"),
    (55, "GraphwarGraphicsManager", "set_hat_graphics"),
    (60, "GraphwarNameManager", "set_name"),
)


def disasm(buf: bytes, va: int) -> list[tuple[int, str, str]]:
    return [(i.address, i.mnemonic, i.op_str) for i in MD.disasm(buf, va)]


def extract_elf_sites(path: Path, is_orig: bool) -> dict[int, list[tuple[int, str, str]]]:
    from parser_boundaries import ANDROID

    elf = Elf64(path)
    require((sha256(elf.data).hexdigest() == ANDROID) == is_orig, ("incorrect ELF role", path))
    out = subprocess.check_output(["nm", "-C", "--defined-only", str(path)], text=True)
    syms: dict[str, int] = {}
    relevant = ("::handle_server_remote_event", *(f"::{method}" for _, _, method in TAGS))
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[1] in ("t", "T"):
            name = parts[2]
            addr = int(parts[0], 16)
            if name.endswith(relevant):
                require(name not in syms or syms[name] == addr, ("ambiguous symbol", path, name))
            syms[name] = addr

    disp_hits = [
        v for k, v in syms.items()
        if k.endswith(("GraphwarRemoteEventHandler::handle_server_remote_event", "GraphwarRemoteEventHandler>::handle_server_remote_event"))
    ]
    require(len(disp_hits) == 1, ("handle_server_remote_event", path, disp_hits))
    disp = disp_hits[0]

    targets: dict[int, int] = {}
    for tag, cls, method in TAGS:
        suffixes = (f"{cls}::{method}", f"{cls}>::{method}")
        hits = [v for k, v in syms.items() if k.endswith(suffixes)]
        require(len(hits) == 1, (suffixes, path, hits))
        targets[hits[0]] = tag

    # Find end of handle_server_remote_event via next text symbol
    text_addrs = sorted(set(syms.values()))
    idx = text_addrs.index(disp)
    span = min((text_addrs[idx + 1] - disp) if idx + 1 < len(text_addrs) else 0x3000, 0x4000)
    ops = disasm(elf.read(disp, span), disp)

    sites: dict[int, list[tuple[int, str, str]]] = {}
    for i, (_, mn, op) in enumerate(ops):
        if mn == "bl" and op.startswith("#0x"):
            t = int(op[1:], 16)
            if t in targets:
                tag = targets[t]
                # Walk back to the pre-lookup bl (get_module_wk) and grab the 4 insns before mov x0, x2 / bl
                bl_idx = max(j for j in range(max(0, i - 25), i) if ops[j][1] == "bl")
                win = ops[bl_idx - 5 : bl_idx]
                require(tag not in sites, ("duplicate tag site", path, tag))
                sites[tag] = win
    require(sorted(sites) == [51, 53, 55, 60], ("missing tags", path, sorted(sites)))
    return sites


def extract_mac_sites() -> dict[int, list[tuple[int, str, str]]]:
    from macos_symbols import Mach, slices

    m = Mach("arm64", slices()["arm64"])
    [disp] = [a for n, addrs in m.names.items() if "handle_server_remote_event" in n for a in addrs]
    targets: dict[int, int] = {}
    for tag, cls, method in TAGS:
        suffix = f"{cls}>::{method}"
        [va] = [a for n, addrs in m.names.items() if n.endswith(suffix) for a in addrs]
        targets[va] = tag

    next_start = min(a for a in m.starts if a > disp)
    ops = disasm(m.data[disp:next_start], disp)
    sites: dict[int, list[tuple[int, str, str]]] = {}
    for i, (_, mn, op) in enumerate(ops):
        if mn == "bl" and op.startswith("#0x"):
            t = int(op[1:], 16)
            if t in targets:
                tag = targets[t]
                bl_idx = max(j for j in range(max(0, i - 25), i) if ops[j][1] == "bl")
                require(tag not in sites, ("duplicate mac tag site", tag))
                sites[tag] = ops[bl_idx - 5 : bl_idx]
    require(sorted(sites) == [51, 53, 55, 60], ("missing mac tags", sorted(sites)))
    return sites


def check_original_sites(label: str, sites: dict[int, list[tuple[int, str, str]]]) -> None:
    for tag in (51, 53, 55, 60):
        mn_ops = [(mn, op) for _, mn, op in sites[tag]]
        loads = [("ldr", "w20, [x19, #0x20]"), ("mov", "x26, x19")]
        require(mn_ops[-4:-2] in (loads, loads[::-1]), (label, tag, "id and event base", mn_ops))
        require(mn_ops[-2:] == [("ldp", "x21, x22, [x26, #8]!"), ("mov", "x0, x2")], (label, tag, mn_ops))


def check_player_sites(label: str, sites: dict[int, list[tuple[int, str, str]]]) -> None:
    for tag in (51, 53, 55, 60):
        mn_ops = [(mn, op) for _, mn, op in sites[tag]]
        require(mn_ops == [
            ("mov", "x26, x19"),
            ("ldr", "x21, [x26, #8]!"),
            ("ldr", "w20, [x26, #0x18]"),
            ("ldr", "x22, [x26, #8]"),
            ("mov", "x0, x2"),
        ], (label, tag, "capacity, id and pointer loads", mn_ops))


def parse_isel_log(log_path: Path) -> dict[str, tuple[list[int], list[str], list[str]]]:
    text = log_path.read_text(errors="replace")
    parts = re.split(r"(?=^(?:# )?\*\*\* IR Dump )", text, flags=re.M)
    cgp_parts = [p for p in parts if p.startswith("*** IR Dump After CodeGen Prepare")]
    isel_parts = [p for p in parts if p.startswith("# *** IR Dump After AArch64 Instruction Selection")]
    ldst_parts = [p for p in parts if p.startswith("# *** IR Dump After AArch64 load / store optimization pass")]
    require(len(cgp_parts) == len(isel_parts) == 1 and ldst_parts, ("expected one function per log", log_path))
    names = re.findall(r"^define [^@]*@(\w+)\(", cgp_parts[0], re.M)
    require(len(names) == 1 and "GraphwarRemoteEventHandler26handle_server_remote_event" in names[0], ("dispatch IR", names))
    for part in isel_parts + ldst_parts:
        require(f"# Machine code for function {names[0]}:" in part, ("mismatched MIR", log_path))
    after_cgp, after_isel, after_ldst = cgp_parts[-1], isel_parts[-1], ldst_parts[-1]

    blocks = dict(re.findall(r"^(\d+):[^\n]*\n((?:  .*\n)+)", after_cgp, re.M))
    records: dict[str, tuple[list[int], list[str], list[str]]] = {}
    for _, _, method in TAGS:
        inv_blks = [k for k, v in blocks.items() if method in v and "GraphwarRemoteEventHandler" not in v and "memcpy" in v]
        require(len(inv_blks) == 1, (method, inv_blks))
        inv = inv_blks[0]
        disp = None
        for k, v in blocks.items():
            if "get_module_wk" in v and "load i32, ptr" in v and "load i64, ptr" in v and "load ptr, ptr" in v:
                m = re.search(r"to label %(\d+)", v)
                if m and m.group(1) in blocks:
                    m2 = re.search(r"label %(\d+), !prof", blocks[m.group(1)])
                    if m2 and m2.group(1) in blocks and re.search(rf"label %{inv}\b", blocks[m2.group(1)]):
                        require(disp is None, ("ambiguous dispatch", method))
                        disp = k
        require(disp is not None, ("missing dispatch block for", method))
        geps = dict(re.findall(r"(%\d+) = getelementptr [^\n]+, ptr %0, i64 (\d+)", blocks[disp]))
        loads_ir = re.findall(r"load (?:i32|i64|ptr), ptr (%\d+)", blocks[disp])
        ir_offs = [int(geps[p]) for p in loads_ir if p in geps]
        # Verify %0 + 8 is live-out into memcpy(24) in inv block
        ptr8 = [p for p, off in geps.items() if off == "8"]
        require(len(ptr8) == 1, (method, "expected one live-out address", ptr8))
        require(any(
            "@llvm.memcpy." in line and re.search(rf" {ptr8[0]}, i64 24\b", line)
            for line in blocks[inv].splitlines()
        ), (method, "memcpy live-out"))

        def extract_ldrs(mir: str) -> list[str]:
            m = re.search(rf"bb\.\d+ \(%ir-block\.{disp}\):(.*?)(?=\nbb\.\d+|\Z)", mir, re.S)
            require(m is not None, (method, disp, "missing MIR bb"))
            return [line.strip() for line in m.group(1).splitlines() if re.search(r"\bLDR[WX](?:pre|ui)\b", line)]

        records[method] = (ir_offs, extract_ldrs(after_isel), extract_ldrs(after_ldst))
    return records


def check_isel_records(records: dict[str, tuple[list[int], list[str], list[str]]]) -> None:
    for _, _, method in TAGS:
        ir_offs, isel_ldrs, ldst_ldrs = records[method]
        require(ir_offs == [32, 8, 16], (method, "After-CGP IR order", ir_offs))
        require(len(isel_ldrs) == 3, (method, "After-ISel 3 loads", isel_ldrs))
        m0 = re.search(r"early-clobber (%\d+):\w+, %\d+:\w+ = LDRXpre %\d+:\w+\(tied-def 0\), 8\b", isel_ldrs[0])
        require(m0 is not None, (method, "After-ISel LDRXpre", isel_ldrs[0]))
        base = m0.group(1)
        require(f"= LDRWui {base}:" in isel_ldrs[1] and ", 6 ::" in isel_ldrs[1], (method, "After-ISel rebased LDRWui +24", isel_ldrs[1]))
        require(f"= LDRXui {base}:" in isel_ldrs[2] and ", 1 ::" in isel_ldrs[2], (method, "After-ISel rebased LDRXui +8", isel_ldrs[2]))
        expected = (
            "$x26, renamable $x21 = LDRXpre killed renamable $x26(tied-def 0), 8 ::",
            "$w20 = LDRWui renamable $x26, 6 ::",
            "$x22 = LDRXui renamable $x26, 1 ::",
        )
        require(len(ldst_ldrs) == 3 and all(a in b for a, b in zip(expected, ldst_ldrs)),
                (method, "After-LDST operands", ldst_ldrs))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--isel-log", type=Path, action="append", default=[])
    args = p.parse_args()

    from opening_player import AND

    and_sites = extract_elf_sites(AND, True)
    mac_sites = extract_mac_sites()
    check_original_sites("and60", and_sites)
    check_original_sites("mac60_arm64", mac_sites)

    neg = 0
    if args.negative:
        tc = TestCase()
        # 1. Swap entity_id and ldp in Android original tag 60
        mut_a = {**and_sites, 60: list(reversed(and_sites[60]))}
        with tc.assertRaises(ValueError):
            check_original_sites("and60", mut_a)
        # 2. Replace ldp with non-paired ldr in macOS original tag 51
        mut_m = {**mac_sites, 51: [(a, "ldr", "x21, [x26, #8]!") if mn == "ldp" else (a, mn, op) for a, mn, op in mac_sites[51]]}
        with tc.assertRaises(ValueError):
            check_original_sites("mac60_arm64", mut_m)
        neg += 2

    print("ORIGINALS OK: and60 + mac60_arm64 all 8 sites (tags 51/53/55/60) emit ldr w20,[x19,#0x20] before ldp [x26,#8]!")

    seen = set()
    for path in args.player:
        digest = sha256(path.read_bytes()).hexdigest()
        require(digest not in seen, ("duplicate player ELF", path))
        seen.add(digest)
        sites = extract_elf_sites(path, False)
        check_player_sites(path.name, sites)
        if args.negative:
            tc = TestCase()
            with tc.assertRaises(ValueError):
                check_original_sites(path.name, sites)
            mut_p = {**sites, 60: list(reversed(sites[60]))}
            with tc.assertRaises(ValueError):
                check_player_sites(path.name, mut_p)
            neg += 2
        print(f"PLAYER OK: {path.name} ({digest[:12]}) all 4 tags emit LDRXpre [x26,#8]! -> LDRWui [x26,#0x18] -> LDRXui [x26,#8]")

    for log in args.isel_log:
        digest = sha256(log.read_bytes()).hexdigest()
        require(digest not in seen, ("duplicate compiler dump", log))
        seen.add(digest)
        recs = parse_isel_log(log)
        check_isel_records(recs)
        if args.negative:
            tc = TestCase()
            # Swap After-CGP IR order to [8, 32, 16]
            ir0, is0, ld0 = recs["set_name"]
            with tc.assertRaises(ValueError):
                check_isel_records({**recs, "set_name": ([8, 32, 16], is0, ld0)})
            # Swap After-ISel LDRWui before LDRXpre
            with tc.assertRaises(ValueError):
                check_isel_records({**recs, "set_name": (ir0, [is0[1], is0[0], is0[2]], ld0)})
            # Break base dependency (rebase LDRWui back to original %641)
            with tc.assertRaises(ValueError):
                check_isel_records({**recs, "set_name": (ir0, [is0[0], is0[1].replace("LDRWui %", "LDRWui %99999"), is0[2]], ld0)})
            neg += 3
        print(f"ISEL LOG OK: {log.name} all 4 tags After-CGP=[32, 8, 16] -> After-ISel=LDRXpre(+8)->LDRWui(+32)->LDRXui(+16) -> After-LDST unchanged")

    if args.negative:
        print(f"NEGATIVE CONTROLS OK: {neg} rejected")


if __name__ == "__main__":
    main()
