#!/usr/bin/env python3
"""Per-key disposition audit for R04 (C-23, 32 shared pins / 148 rows,
file_structure out-of-order keys, and 682 low-FDE binary side-effect checks).

Verifies every disposition directly against the original Linux 2.0.60
libgraphwarrust.so and the repository ledgers without altering any frozen
denominator (527 / 13,263 / 13,426 / 682). Strictly python -O safe.
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
from pathlib import Path
import re
import struct
import sys

HERE = Path(__file__).resolve().parent
RE_DIR = HERE.parent
REPO_ROOT = RE_DIR.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from addr_probe import Ctx
from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_MEM, X86_REG_RIP
from g01_region_family_audit import (
    GAME_STR_RE,
    LINUX_SHA256,
    read_tsv,
    req,
    resolve_originals,
)
import loc_xrefs as lx
import shared_entries as se

EXPECTED_C23_REGISTRATIONS = {0x4DEC00, 0x5005B0}
EXPECTED_C23_CLOSURES = {0x4F01C0: 32, 0x500070: 24}
EXPECTED_SHARED_ROLES = {
    "generic": 65,
    "closure": 23,
    "fn-mut": 22,
    "method": 20,
    "fn-once": 15,
    "registration": 2,
    "retain": 1,
}
EXPECTED_GAP_KINDS = {
    "G1": 1,
    "G1(灵敏度 τ=100)": 9,
    "G1(灵敏度 τ=200)": 1,
    "G2": 50,
    "G3": 6,
    "G4": 12,
    "连续段(跨度内)": 6,
    "连续段(跨度外)": 2,
}
EXPECTED_LOW_FDE_INCOMING_LOW = [
    (0x3BDC10, 0x3BDEAD, "mov", 0x7805E0),
    (0x3ED890, 0x3EDAA3, "mov", 0x8D5670),
    (0x3EDB00, 0x3EDC86, "mov", 0x8D5670),
    (0x3EDCE0, 0x3EDE4E, "mov", 0x8D5670),
    (0x47AC80, 0x47AC83, "jmp", 0x8D5670),
]

# Expected exact 12 adjacent out-of-order pairs in file_structure.tsv (10 primary S/W + 2 extended +A).
EXPECTED_OUT_OF_ORDER = {
    ("src/graphwar_game_state_manager.rs", 0x477140, 0x4780C0): ("SW", "span-overlap-inline"),
    ("src/graphwar_game_state_manager.rs", 0x477540, 0x474A10): ("SW", "span-overlap-inline"),
    ("src/graphwar_root_node.rs", 0x3A5760, 0x3AFCF0): ("SW", "span-overlap-inline"),
    ("src/graphwar_remote_event_handler.rs", 0x3E5910, 0x3DEE00): ("SW", "true-source-order-diff"),
    ("src/graphwar_setup_control.rs", 0x4D3180, 0x4C1E40): ("SW", "span-overlap-inline"),
    ("src/entity_drawer.rs", 0x4B4B60, 0x4B9530): ("SW", "span-overlap-inline"),
    ("src/entity_drawer.rs", 0x4B2890, 0x4BB6B0): ("SW", "span-overlap-inline"),
    ("src/graphwar_server_connection_handler.rs", 0x45A7B0, 0x45AD30): ("SW", "span-overlap-inline"),
    ("src/graphwar_plane.rs", 0x4B5DF0, 0x4BE3E0): ("SW", "span-overlap-inline"),
    ("src/player_showcase.rs", 0x4E6480, 0x4EFD70): ("SW", "span-overlap-inline"),
    ("src/graphwar_game_state_manager.rs", 0x477FA0, 0x474490): ("+A", "true-source-order-diff"),
    ("src/graphwar_game_client.rs", 0x517490, 0x5175B0): ("+A", "span-overlap-inline"),
}


def _extract_ascii(ctx: Ctx, va: int, ro_lo: int, ro_hi: int, maxlen: int = 160) -> bytes:
    if not (ro_lo <= va < ro_hi):
        return b""
    buf = ctx.read(va, min(maxlen, ro_hi - va))
    out = bytearray()
    for b in buf:
        if 0x20 <= b < 0x7F or b in (9, 10, 13):
            out.append(b)
        else:
            break
    return bytes(out)


def audit_all(ref_dir: Path) -> dict:
    so_path = ref_dir / "game" / "libgraphwarrust.so"
    req(so_path.is_file(), f"missing Linux original: {so_path}")
    ctx = Ctx(str(so_path))
    req(hashlib.sha256(ctx.elf.data).hexdigest() == LINUX_SHA256, "Linux SHA-256 mismatch")

    ix = lx.LocXrefs(str(so_path))
    secs = {s["name"]: s for s in ctx.elf.secs}
    tx_lo, tx_hi = secs[".text"]["addr"], secs[".text"]["addr"] + secs[".text"]["size"]
    ro_lo, ro_hi = secs[".rodata"]["addr"], secs[".rodata"]["addr"] + secs[".rodata"]["size"]
    da_lo, da_hi = secs[".data"]["addr"], secs[".data"]["addr"] + secs[".data"]["size"]
    bs_lo, bs_hi = secs[".bss"]["addr"], secs[".bss"]["addr"] + secs[".bss"]["size"]
    fde_map = {p: (p, p + n) for p, n in ctx.fde_ranges if tx_lo <= p < tx_hi}
    req(len(fde_map) == 13426, f"expected 13426 .text FDEs, got {len(fde_map)}")

    got_control_ok = (
        ctx.rel.get(0x9BAC98) == 0x3C2530
        and ctx.read(0x3C30C1, 6) == b"\xff\x15" + struct.pack("<i", 0x9BAC98 - 0x3C30C7)
    )

    gt_rows = read_tsv(RE_DIR / "fixtures" / "global_triage.tsv")
    gt = {int(r["addr"], 16): r for r in gt_rows}
    req(len(gt) == 13263, f"expected 13263 global_triage rows, got {len(gt)}")
    impl_addrs = {a for a, r in gt.items() if r["cls"] == "implemented"}

    fc_rows = se.fc.read_rows("fixtures/function_coverage.tsv")
    req(len(fc_rows) == 527, f"expected 527 function_coverage rows, got {len(fc_rows)}")
    f1_rows = [r for r in fc_rows if r[6] == "F1"]
    req(len(f1_rows) == 426, f"expected 426 F1 rows, got {len(f1_rows)}")

    # --- Section 1: C-23 binary & ledger audit ---
    loc_9600b0 = ix.locs.get(0x9600B0)
    slice_ptr = ctx.rel.get(0x9600A0)
    slice_len = int.from_bytes(ctx.read(0x9600A8, 8), "little")
    slice_bytes = ctx.read(slice_ptr, slice_len) if slice_ptr else b""
    refs_9600a0 = {ix.func_of(pc) for pc, *_ in ix.refs_to(0x9600A0)}
    refs_9600b0 = {ix.func_of(pc) for pc, *_ in ix.refs_to(0x9600B0)}
    c23_vtables = {
        vt: {24: ctx.rel.get(vt + 24), 32: ctx.rel.get(vt + 32)}
        for vt in (0x9601E8, 0x960210)
    }
    # Confirm 0x500810 calls 0x4dec00 twice (on_text_change & on_text_submitted).
    cs_lite = Cs(CS_ARCH_X86, CS_MODE_64)
    lo_500810, hi_500810 = fde_map[0x500810]
    calls_500810_to_4dec00 = [
        pc
        for pc, _sz, mn, op in cs_lite.disasm_lite(ctx.read(lo_500810, hi_500810 - lo_500810), lo_500810)
        if mn == "call" and op == "0x4dec00"
    ]
    c23 = {
        "loc_9600b0": loc_9600b0,
        "slice_bytes": slice_bytes,
        "refs_9600a0": refs_9600a0,
        "refs_9600b0": refs_9600b0,
        "vtables": c23_vtables,
        "calls_500810_to_4dec00": calls_500810_to_4dec00,
        "triage_500810": (gt[0x500810]["layer"], gt[0x500810]["cls"], gt[0x500810]["sub"]),
    }

    # --- Section 2: All 32 shared pins / 148 rows ---
    se.check()
    shared_rows = read_tsv(RE_DIR / "fixtures" / "shared_entries.tsv")
    shared_non_fde = [
        r["addr"] for r in shared_rows if int(r["addr"], 16) not in fde_map
    ]
    vtable_checks: list[tuple[str, str, int, int, int | None]] = []
    missing_evidence: list[str] = []
    for r in shared_rows:
        if not (RE_DIR / r["evidence"]).is_file():
            missing_evidence.append(r["evidence"])
        if r["role"] in ("fn-mut", "fn-once"):
            slot_off = 32 if r["role"] == "fn-mut" else 24
            vts = [int(x, 16) for x in re.findall(r"0x[0-9a-f]{6}", r["detail"])]
            req(bool(vts), f"missing vtable hex in shared row {r['addr']}")
            for vt in vts:
                vtable_checks.append((r["addr"], r["role"], vt, slot_off, ctx.rel.get(vt + slot_off)))
    shared_info = {
        "row_count": len(shared_rows),
        "pin_count": len({r["pin"] for r in shared_rows}),
        "roles": dict(collections.Counter(r["role"] for r in shared_rows)),
        "c23_conflicts": sorted(
            (int(r["addr"], 16), r["role"], r["conflict"])
            for r in shared_rows
            if r["conflict"] != "—"
        ),
        "non_fde": shared_non_fde,
        "vtable_checks": vtable_checks,
        "missing_evidence": missing_evidence,
    }

    # --- Section 3: file_structure.tsv & file_structure_gaps.tsv out-of-order keys ---
    fde_lines: dict[int, dict[str, set[int]]] = collections.defaultdict(
        lambda: collections.defaultdict(set)
    )
    for slot, (f, line, _col) in ix.locs.items():
        for owner in ix.funcs_of_loc(slot):
            fde_lines[owner][f].add(line)

    fs_rows = read_tsv(RE_DIR / "fixtures" / "file_structure.tsv")
    by_mod: dict[str, list[dict[str, str]]] = collections.defaultdict(list)
    for r in fs_rows:
        by_mod[r["原版文件"]].append(r)

    sw_ok = sw_rev_cnt = sw_lo_ties = sw_line_ties = 0
    observed_out_of_order: dict[tuple[str, int, int], dict] = {}

    for mod, rows in by_mod.items():
        sw = [r for r in rows if r["定序"] == "是" and r["匹配档"] in ("S", "W")]
        for a, b in zip(sw, sw[1:]):
            la, lb = int(a["行号"]), int(b["行号"])
            oa, ob = int(a["我方文件:行"].split(":")[1]), int(b["我方文件:行"].split(":")[1])
            if la == lb:
                sw_lo_ties += 1
            elif oa == ob:
                sw_line_ties += 1
            elif oa < ob:
                sw_ok += 1
            else:
                sw_rev_cnt += 1
                aa = int(a["函数地址(代表+组内)"].split(",")[0], 16)
                bb = int(b["函数地址(代表+组内)"].split(",")[0], 16)
                lines_a = sorted(fde_lines[aa].get(mod, ()))
                lines_b = sorted(fde_lines[bb].get(mod, ()))
                req(bool(lines_a) and bool(lines_b), f"missing binary lines for {hex(aa)}/{hex(bb)}")
                kind = "span-overlap-inline" if lines_b[0] <= lines_a[-1] else "true-source-order-diff"
                observed_out_of_order[(mod, aa, bb)] = {
                    "tier": "SW",
                    "kind": kind,
                    "lines_a": lines_a,
                    "lines_b": lines_b,
                    "our_a": f"{a['我方函数']}:{oa}",
                    "our_b": f"{b['我方函数']}:{ob}",
                }

        ext = [
            r
            for r in rows
            if r["定序"] == "是"
            and (
                r["匹配档"] in ("S", "W")
                or (r["匹配档"] == "A" and r["我方文件:行"].startswith(mod + ":"))
            )
        ]
        for a, b in zip(ext, ext[1:]):
            la, lb = int(a["行号"]), int(b["行号"])
            oa, ob = int(a["我方文件:行"].split(":")[1]), int(b["我方文件:行"].split(":")[1])
            if la != lb and oa > ob:
                aa = int(a["函数地址(代表+组内)"].split(",")[0], 16)
                bb = int(b["函数地址(代表+组内)"].split(",")[0], 16)
                if (mod, aa, bb) in observed_out_of_order:
                    continue
                lines_a = sorted(fde_lines[aa].get(mod, ()))
                lines_b = sorted(fde_lines[bb].get(mod, ()))
                req(bool(lines_a) and bool(lines_b), f"missing binary lines for {hex(aa)}/{hex(bb)}")
                kind = "span-overlap-inline" if lines_b[0] <= lines_a[-1] else "true-source-order-diff"
                observed_out_of_order[(mod, aa, bb)] = {
                    "tier": "+A",
                    "kind": kind,
                    "lines_a": lines_a,
                    "lines_b": lines_b,
                    "our_a": f"{a['我方函数']}:{oa}",
                    "our_b": f"{b['我方函数']}:{ob}",
                }

    gap_rows = read_tsv(RE_DIR / "fixtures" / "file_structure_gaps.tsv")
    lan_g4_rows = [
        r
        for r in gap_rows
        if r["原版文件"] == "src/graphwar_lan_vbox.rs" and r["形态"] == "G4" and r["行号区间"] == "59..59"
    ]
    lan_g4_addrs = (
        {int(x, 16) for x in re.findall(r"0x[0-9a-f]{6}", lan_g4_rows[0]["边界或引用起点"])}
        if len(lan_g4_rows) == 1
        else set()
    )

    fs_info = {
        "module_count": len(by_mod),
        "sw_ok": sw_ok,
        "sw_rev": sw_rev_cnt,
        "sw_lo_ties": sw_lo_ties,
        "sw_line_ties": sw_line_ties,
        "out_of_order": observed_out_of_order,
        "gap_count": len(gap_rows),
        "gap_kinds": dict(collections.Counter(r["形态"] for r in gap_rows)),
        "lan_g4_59_addrs": lan_g4_addrs,
    }

    # --- Section 4: 682 low-FDE independent binary side-effect & boundary check ---
    probe_rows = read_tsv(RE_DIR / "fixtures" / "low_fde_probes.tsv")
    f2_rows = read_tsv(RE_DIR / "fixtures" / "v3_task_f2_hrest_rest.tsv")
    low_f2_set = {
        int(r["fde_start"], 16)
        for r in f2_rows
        if r["risk_tier"] == "low" and r["verdict"] == "preclass"
    }
    low_set = {int(r["fde_start"], 16) for r in probe_rows}
    low_extent_ok = all(
        fde_map.get(int(r["fde_start"], 16)) == (int(r["fde_start"], 16), int(r["fde_end"], 16))
        for r in probe_rows
    )

    cs_det = Cs(CS_ARCH_X86, CS_MODE_64)
    cs_det.detail = True

    low_out_to_low: list[tuple[int, int, str, int]] = []
    low_in_from_low: list[tuple[int, int, str, int]] = []
    low_in_from_impl: list[tuple[int, int, str, int]] = []
    low_data_writes: list[tuple[int, int, str, int]] = []
    low_unbounded_strings: list[tuple[int, int, bytes]] = []
    bounded_borrow_err_8cb1d0 = False

    for p, (lo, hi) in fde_map.items():
        is_low = p in low_set
        raw = ctx.read(lo, hi - lo)
        insns = list(cs_lite.disasm_lite(raw, lo))
        for idx, (pc, sz, mn, op) in enumerate(insns):
            if (mn == "call" or mn.startswith("j")) and op.startswith("0x"):
                tgt = int(op, 16)
                if tx_lo <= tgt < tx_hi and not (lo <= tgt < hi):
                    if is_low and (tgt < 0x528000 or tgt in impl_addrs):
                        low_out_to_low.append((p, pc, mn, tgt))
                    if tgt in low_set:
                        if p in impl_addrs:
                            low_in_from_impl.append((p, pc, mn, tgt))
                        if p < 0x528000:
                            low_in_from_low.append((p, pc, mn, tgt))
            elif "rip" in op:
                [ins] = cs_det.disasm(raw[pc - lo : pc - lo + sz], pc)
                for op_idx, v in enumerate(ins.operands):
                    if v.type != X86_OP_MEM or v.mem.base != X86_REG_RIP:
                        continue
                    slot = pc + sz + v.mem.disp
                    cand = ctx.rel.get(slot, slot)
                    if tx_lo <= cand < tx_hi and not (lo <= cand < hi):
                        if is_low and (cand < 0x528000 or cand in impl_addrs):
                            low_out_to_low.append((p, pc, mn, cand))
                        if cand in low_set:
                            if p in impl_addrs:
                                low_in_from_impl.append((p, pc, mn, cand))
                            if p < 0x528000:
                                low_in_from_low.append((p, pc, mn, cand))
                    elif is_low:
                        if da_lo <= cand < da_hi or bs_lo <= cand < bs_hi:
                            if (op_idx == 0 and mn not in ("lea", "cmp", "test")) or mn in (
                                "xchg",
                                "lock xchg",
                            ):
                                low_data_writes.append((p, pc, mn, cand))
                        if ro_lo <= cand < ro_hi:
                            text = _extract_ascii(ctx, cand, ro_lo, ro_hi)
                            if len(text) >= 4 and GAME_STR_RE.search(text):
                                # Check exact 28-byte bound on 0x8cb1d0 -> 0x2a01e1 ("the borrow state is poisoned").
                                if (
                                    p == 0x8CB1D0
                                    and cand == 0x2A01E1
                                    and ctx.read(0x2A01E1, 28) == b"the borrow state is poisoned"
                                    and idx + 1 < len(insns)
                                    and insns[idx + 1][2] == "mov"
                                    and insns[idx + 1][3] == "edx, 0x1c"
                                ):
                                    bounded_borrow_err_8cb1d0 = True
                                else:
                                    low_unbounded_strings.append((p, cand, text[:80]))

    low_fde_info = {
        "count": len(low_set),
        "matches_f2_low": low_set == low_f2_set,
        "disjoint_from_13263": not bool(low_set & gt.keys()),
        "extent_ok": low_extent_ok,
        "out_to_low": low_out_to_low,
        "in_from_low": sorted(low_in_from_low),
        "in_from_impl": low_in_from_impl,
        "data_writes": low_data_writes,
        "unbounded_strings": low_unbounded_strings,
        "bounded_borrow_err_8cb1d0": bounded_borrow_err_8cb1d0,
    }

    return {
        "got_control_ok": got_control_ok,
        "c23": c23,
        "shared": shared_info,
        "file_structure": fs_info,
        "low_fde": low_fde_info,
    }


def verify_all(res: dict) -> None:
    req(res["got_control_ok"], "positive GOT control 0x3c30c1 -> 0x9bac98 -> 0x3c2530 failed")

    # 1. C-23
    c23 = res["c23"]
    req(c23["loc_9600b0"] == ("src/graphwar_lan_vbox.rs", 59, 40), f"0x9600b0 loc changed: {c23['loc_9600b0']}")
    req(c23["slice_bytes"] == b"text", f"0x9600a0 slice changed: {c23['slice_bytes']!r}")
    req(c23["refs_9600a0"] == EXPECTED_C23_REGISTRATIONS, f"0x9600a0 refs changed: {c23['refs_9600a0']}")
    req(
        c23["refs_9600b0"] == (EXPECTED_C23_REGISTRATIONS | set(EXPECTED_C23_CLOSURES)),
        f"0x9600b0 refs changed: {c23['refs_9600b0']}",
    )
    for vt in (0x9601E8, 0x960210):
        req(
            c23["vtables"][vt] == {24: 0x500070, 32: 0x4F01C0},
            f"C-23 vtable {hex(vt)} mismatch: {c23['vtables'][vt]}",
        )
    req(
        len(c23["calls_500810_to_4dec00"]) == 2,
        f"expected 2 calls from 0x500810 to 0x4dec00, got {c23['calls_500810_to_4dec00']}",
    )
    req(
        c23["triage_500810"] == ("L6-register", "na:gdext-glue", "register:methods"),
        f"0x500810 triage changed: {c23['triage_500810']}",
    )

    # 2. Shared entries (32 pins / 148 rows)
    sh = res["shared"]
    req(sh["pin_count"] == 32 and sh["row_count"] == 148, f"shared counts changed: {sh['pin_count']}/{sh['row_count']}")
    req(sh["roles"] == EXPECTED_SHARED_ROLES, f"shared role histogram changed: {sh['roles']}")
    req(
        sh["c23_conflicts"] == [(0x4DEC00, "registration", "C-23"), (0x5005B0, "registration", "C-23")],
        f"C-23 conflict rows changed: {sh['c23_conflicts']}",
    )
    req(not sh["non_fde"], f"shared entries not FDE starts: {sh['non_fde']}")
    req(not sh["missing_evidence"], f"missing shared evidence files: {sh['missing_evidence']}")
    req(len(sh["vtable_checks"]) == 39, f"expected 39 vtable slot checks, got {len(sh['vtable_checks'])}")
    bad_vt = [x for x in sh["vtable_checks"] if x[4] != int(x[0], 16)]
    req(not bad_vt, f"shared vtable slot mismatch: {bad_vt[:5]}")

    # 3. file_structure out-of-order keys & gaps
    fs = res["file_structure"]
    req(fs["module_count"] == 21, f"expected 21 file_structure modules, got {fs['module_count']}")
    req(
        (fs["sw_ok"], fs["sw_rev"], fs["sw_lo_ties"], fs["sw_line_ties"]) == (126, 10, 6, 13),
        f"file_structure S/W counts changed: {fs}",
    )
    got_oo = {k: (v["tier"], v["kind"]) for k, v in fs["out_of_order"].items()}
    req(got_oo == EXPECTED_OUT_OF_ORDER, f"out-of-order key disposition mismatch: {got_oo}")
    req(fs["gap_count"] == 87, f"expected 87 gap rows, got {fs['gap_count']}")
    req(fs["gap_kinds"] == EXPECTED_GAP_KINDS, f"gap kinds changed: {fs['gap_kinds']}")
    req(
        fs["lan_g4_59_addrs"] == (EXPECTED_C23_REGISTRATIONS | set(EXPECTED_C23_CLOSURES)),
        f"lan_vbox:59 G4 set mismatch: {fs['lan_g4_59_addrs']}",
    )

    # 4. 682 low-FDE binary side-effect & boundary check
    lf = res["low_fde"]
    req(
        lf["count"] == 682 and lf["matches_f2_low"] and lf["disjoint_from_13263"] and lf["extent_ok"],
        f"low FDE scope mismatch: {lf}",
    )
    req(not lf["out_to_low"], f"low FDE outgoing edge to <0x528000/impl: {lf['out_to_low'][:5]}")
    req(not lf["in_from_impl"], f"implemented caller into low FDE: {lf['in_from_impl'][:5]}")
    req(
        lf["in_from_low"] == EXPECTED_LOW_FDE_INCOMING_LOW,
        f"unexpected <0x528000 incoming edge to low FDE: {lf['in_from_low']}",
    )
    req(not lf["data_writes"], f"low FDE writes .data/.bss: {lf['data_writes'][:5]}")
    req(not lf["unbounded_strings"], f"low FDE unbounded game string: {lf['unbounded_strings'][:5]}")
    req(lf["bounded_borrow_err_8cb1d0"], "missing bounded 28-byte borrow-error control at 0x8cb1d0")


def run_negative_controls(res: dict) -> int:
    def expect_fail(label: str, fn) -> None:
        try:
            fn()
        except ValueError:
            return
        raise RuntimeError(f"negative control {label} unexpectedly passed")

    # R1: Swapped C-23 vtable +24/+32 closures
    m1 = dict(res, c23=dict(res["c23"], vtables={0x9601E8: {24: 0x4F01C0, 32: 0x500070}, 0x960210: {24: 0x500070, 32: 0x4F01C0}}))
    expect_fail("R1_swapped_c23_vtable", lambda: verify_all(m1))

    # R2: Missing slice-start ref on 0x4dec00
    m2 = dict(res, c23=dict(res["c23"], refs_9600a0={0x5005B0}))
    expect_fail("R2_missing_c23_slice_ref", lambda: verify_all(m2))

    # R3: Corrupted shared vtable target
    bad_vts = list(res["shared"]["vtable_checks"])
    bad_vts[0] = (*bad_vts[0][:4], 0x3C2530)
    m3 = dict(res, shared=dict(res["shared"], vtable_checks=bad_vts))
    expect_fail("R3_corrupted_shared_vtable", lambda: verify_all(m3))

    # R4: Dropped shared row
    m4 = dict(res, shared=dict(res["shared"], row_count=147))
    expect_fail("R4_dropped_shared_row", lambda: verify_all(m4))

    # R5: Misclassified file_structure out-of-order pair
    bad_oo = dict(res["file_structure"]["out_of_order"])
    k = ("src/graphwar_remote_event_handler.rs", 0x3E5910, 0x3DEE00)
    bad_oo[k] = dict(bad_oo[k], kind="span-overlap-inline")
    m5 = dict(res, file_structure=dict(res["file_structure"], out_of_order=bad_oo))
    expect_fail("R5_misclassified_order_pair", lambda: verify_all(m5))

    # R6: Outgoing game call from a low-FDE interval
    m6 = dict(res, low_fde=dict(res["low_fde"], out_to_low=[(0x5A4D20, 0x5A4D30, "call", 0x3C2530)]))
    expect_fail("R6_low_fde_outgoing_game_call", lambda: verify_all(m6))

    # R7: Data/BSS write inside a low-FDE interval
    m7 = dict(res, low_fde=dict(res["low_fde"], data_writes=[(0x5A4D20, 0x5A4D40, "mov", 0x9C3988)]))
    expect_fail("R7_low_fde_data_write", lambda: verify_all(m7))

    # R8: Unbounded game string inside a low-FDE interval
    m8 = dict(res, low_fde=dict(res["low_fde"], unbounded_strings=[(0x8CB1D0, 0x2A01E1, b"godot")]))
    expect_fail("R8_low_fde_unbounded_string", lambda: verify_all(m8))

    return 8


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true", help="run 8 synthetic negative controls")
    parser.add_argument("--originals", type=Path, default=None, help="path to .reference directory")
    args = parser.parse_args(argv)

    ref_dir = resolve_originals(args.originals)
    res = audit_all(ref_dir)
    verify_all(res)

    neg_n = 0
    if args.negative:
        neg_n = run_negative_controls(res)

    oo = res["file_structure"]["out_of_order"]
    n_ov = sum(1 for v in oo.values() if v["kind"] == "span-overlap-inline")
    n_sep = sum(1 for v in oo.values() if v["kind"] == "true-source-order-diff")
    print(
        "PASS R04 per-key audit: "
        f"C-23 (2 reg 0x4dec00/0x5005b0 + 2 Join 0x4f01c0/0x500070 + 0x500810) | "
        f"shared {res['shared']['pin_count']} pins / {res['shared']['row_count']} rows (39/39 vtable slots, 148/148 FDE starts) | "
        f"file_structure 126/136 S/W + 12 out-of-order ({n_ov} span-overlap-inline, {n_sep} true-source-order-diff) + 87 gaps | "
        f"low-FDE 682 (0 out->game, 0 data writes, 5/5 <0x528000 incoming, 0 impl callers)"
    )
    if args.negative:
        print(f"PASS {neg_n} negative tamper controls rejected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
