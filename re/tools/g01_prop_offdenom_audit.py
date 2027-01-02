#!/usr/bin/env python3
"""Audit remaining G01 denominator slices: 604 L4-prop + 671 non-F2 off-denom FDEs.

Directly inspects the original Linux 2.0.60 libgraphwarrust.so (with positive
GOT control 0x3c30c1 -> 0x9bac98 -> 0x3c2530) plus cross-platform Android 2.0.60
and Linux 2.0.50 .symtab anchors without altering any frozen denominator
(527 / 13,263 / 13,426 / 1,545).
"""

from __future__ import annotations

import argparse
import bisect
import collections
import csv
import hashlib
from pathlib import Path
import re
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
RE_DIR = HERE.parent
REPO_ROOT = RE_DIR.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from addr_probe import Ctx
from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_MEM, X86_REG_RIP
import g01_region_family_audit as region_audit
import loc_xrefs as lx

LINUX_SHA256 = region_audit.LINUX_SHA256
ANDROID_2060_SHA256 = region_audit.ANDROID_2060_SHA256
LINUX_2050_SHA256 = region_audit.LINUX_2050_SHA256

GAME_STR_RE = region_audit.GAME_STR_RE
ASSET_STR_RE = re.compile(rb"(?i)(res://|user://|level_\d|\.tscn|\.svg|\.mp3|\.wav)")

# Verified L4-prop entries directly called by implemented (559) functions.
EXPECTED_L4_IN_IMPL = {
    0x37B940,  # serde_json (na:other/prop:third)
    0x37BAB0,  # serde_json (na:other/prop:third)
    0x3BEE60,  # std mono (na:std-mono/prop:std)
    0x4014D0,  # std mono (na:std-mono/prop:std)
    0x401520,  # std mono (na:std-mono/prop:std)
    0x402A80,  # std mono (na:std-mono/prop:std)
    0x4041D0,  # std mono (na:std-mono/prop:std)
    0x404750,  # std mono (na:std-mono/prop:std)
    0x405B10,  # gdext glue (na:gdext-glue/prop:gdext)
    0x405C70,  # gdext glue (na:gdext-glue/prop:gdext)
    0x4060F0,  # gdext glue (na:gdext-glue/prop:gdext)
    0x406250,  # gdext glue (na:gdext-glue/prop:gdext)
    0x4063B0,  # gdext glue (na:gdext-glue/prop:gdext)
    0x406D20,  # gdext ClassName cache (na:gdext-glue/prop:gdext)
    0x406F60,  # gdext ClassName cache (na:gdext-glue/prop:gdext)
    0x407030,  # gdext ClassName cache (na:gdext-glue/prop:gdext)
    0x4072A0,  # gdext glue (na:gdext-glue/prop:gdext)
    0x407840,  # gdext glue (na:gdext-glue/prop:gdext)
    0x407BD0,  # gdext glue (na:gdext-glue/prop:gdext)
    0x43DA20,  # gdext glue (na:gdext-glue/prop:gdext)
    0x5011A0,  # gdext glue (na:gdext-glue/prop:gdext)
    0x5012E0,  # gdext glue (na:gdext-glue/prop:gdext)
    0x501B30,  # gdext glue (na:gdext-glue/prop:gdext)
}

# Verified non-game drop-glue off-denom targets called from <0x528000 L4-prop entries.
EXPECTED_L4_LOW_OFFDENOM = {
    0x3E63D0,  # f2_pre drop_in_place (medium, non_std=0)
    0x4025B0,  # f2_pre drop_in_place (medium, non_std=0)
    0x47D630,  # c48 drop_in_place<godot_cell::borrow_state::BorrowStateErr>
    0x4DA8A0,  # f2_pre drop_in_place (medium, non_std=0)
}

# Verified runtime globals read by L4-prop entries (zero writes to any shared global).
ALLOWED_L4_SHARED_READS = {
    0x9C3988,  # std::panicking::GLOBAL_PANIC_COUNT
    0x9C18F0,  # godot_ffi::BINDING interface table pointer
    0x9C10B0,  # gdext ClassName OnceLock slot (0x406d20)
    0x9C10B4,  # gdext ClassName OnceLock halfword (0x406d20)
    0x9C0EF8,  # gdext ClassName OnceLock slot (0x406f60)
    0x9C0EFC,  # gdext ClassName OnceLock halfword (0x406f60)
    0x9C0EF0,  # gdext ClassName OnceLock slot (0x407030)
    0x9C0EF4,  # gdext ClassName OnceLock halfword (0x407030)
}

# Sole non-game internal global write in L4-prop: OpenH264 C++ __cxa_guard_acquire singleton.
ALLOWED_L4_NON_SHARED_WRITES = {(0x70A0F0, 0x9C38C0)}

# Verified runtime global read by 671 non-F2 off-denom FDEs (0 writes).
ALLOWED_OFF671_SHARED_READS = {0x9C18F0}

# Exact expected disjoint partition sizes of the 671 non-F2 off-denom .text FDEs.
EXPECTED_OFF671_COUNTS = {
    "c1": 6,
    "c23": 19,
    "c48": 177,
    "f_c5": 21,
    "f1": 90,
    "f2_res": 358,
}

# Verified non-weak-shim off-denom entries calling implemented game functions.
EXPECTED_OFF671_SPECIAL_OUT_IMPL = {
    0x3B7DD0: "SG-01 GraphwarBackend::drop (closed-after-v3)",
    0x3DCB90: "f_c5 game_closure_icf (GraphwarPlayScreenControl::new::{closure#2}, no src gap)",
}

# Allowed string-hit categories among the 671 non-F2 off-denom FDEs.
ALLOWED_OFF671_STR_GROUPS = {
    ("f1", "godot_init_or_glue"),
    ("f2_res", "tiny_fmt_write_str_stub"),
    ("f2_res", "general_body_gt32"),
    ("f2_res", "fmt_debug_display_impl"),
    ("f2_res", "tiny_fmt_delegate_stub"),
    ("f_c5", "std_fmt_impl"),
    ("f_c5", "third_party_fmt_impl"),
}

XPLAT_CRATE_CHECKS = (
    ("serde_json", ("serde_json",), ("serde_json",), True),
    ("gdext", ("godot_core", "godot_ffi"), ("godot_core", "godot_ffi"), True),
    ("http_async", ("reqwest", "hyper", "tokio"), ("reqwest", "hyper", "tokio"), True),
    ("tls_crypto", ("rustls", "ring"), ("rustls", "ring"), True),
    ("openh264", ("WelsEnc", "openh264"), ("WelsEnc", "openh264"), True),
    ("clap", ("clap_builder",), ("clap_builder",), False),  # Added after 2.0.50; 337 funcs in Android 2.0.60
    ("rust_std_fmt", ("std", "core", "alloc"), ("std", "core", "alloc"), True),
)


def req(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def resolve_originals(explicit: Path | None) -> Path:
    return region_audit.resolve_originals(explicit)


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as fh:
        lines = [line for line in fh if line.strip() and not line.startswith("#")]
    req(bool(lines), f"empty TSV: {path}")
    return list(csv.DictReader(lines, delimiter="\t"))


def _extract_ascii(ctx: Ctx, va: int, ro_lo: int, ro_hi: int, maxlen: int = 120) -> bytes:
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


def _check_xplat_anchors(ref_dir: Path) -> dict[str, dict[str, int]]:
    android_funcs = region_audit._read_elf64_symtab_funcs(
        ref_dir / "steam" / "android-2.0.60" / "libgraphwarrust.so",
        ANDROID_2060_SHA256,
    )
    linux50_funcs = region_audit._read_elf64_symtab_funcs(
        ref_dir / "steam" / "history" / "3066841" / "4723880696326450501" / "libgraphwarrust.so",
        LINUX_2050_SHA256,
    )
    summary: dict[str, dict[str, int]] = {}
    for domain, and_kws, l50_kws, require_l50 in XPLAT_CRATE_CHECKS:
        a_sum = sum(region_audit._count_crate_funcs(android_funcs, kw) for kw in and_kws)
        l_sum = sum(region_audit._count_crate_funcs(linux50_funcs, kw) for kw in l50_kws)
        summary[domain] = {
            "android_2060": a_sum,
            "linux_2050": l_sum,
            "require_linux_2050": require_l50,
        }
    # Also verify GraphwarBackend drop/type anchor exists in both unstripped .symtab files.
    and_backend = sum(
        1 for names in android_funcs.values() for n in names if "GraphwarBackend" in n
    )
    l50_backend = sum(
        1 for names in linux50_funcs.values() for n in names if "GraphwarBackend" in n
    )
    summary["graphwar_backend"] = {
        "android_2060": and_backend,
        "linux_2050": l50_backend,
        "require_linux_2050": True,
    }
    return summary


def scan_prop_and_offdenom(ref_dir: Path) -> dict:
    so_path = ref_dir / "game" / "libgraphwarrust.so"
    req(so_path.is_file(), f"missing Linux original: {so_path}")
    ctx = Ctx(str(so_path))
    req(hashlib.sha256(ctx.elf.data).hexdigest() == LINUX_SHA256, "Linux SHA-256 mismatch")

    gt_rows = read_tsv(RE_DIR / "fixtures" / "global_triage.tsv")
    tc_rows = read_tsv(RE_DIR / "fixtures" / "teamwork_coverage.tsv")
    sg_rows = read_tsv(RE_DIR / "fixtures" / "v3_source_gaps.tsv")
    req(len(gt_rows) == 13263, f"expected 13263 global_triage rows, got {len(gt_rows)}")
    req(len(tc_rows) == 6099, f"expected 6099 teamwork_coverage rows, got {len(tc_rows)}")

    gt = {int(r["addr"], 16): r for r in gt_rows}
    tc = {int(r["addr"], 16): r for r in tc_rows}
    sg = {r["gap_id"]: r for r in sg_rows}
    req(len(gt) == 13263 and len(tc) == 6099 and len(sg) == len(sg_rows), "duplicate key in ledger")

    impl_addrs = {a for a, r in gt.items() if r["cls"] == "implemented"}
    req(len(impl_addrs) == 559, f"expected 559 implemented entries, got {len(impl_addrs)}")
    impl_fdes = {ctx.owner(a) or a for a in impl_addrs}

    l4_addrs = sorted(a for a, r in gt.items() if r["layer"] == "L4-prop")
    l4_set = set(l4_addrs)
    req(len(l4_addrs) == 604, f"expected 604 L4-prop entries, got {len(l4_addrs)}")

    # Load all 6 non-F2 off-denom tables + F2 preclass set to verify the exact 1,545 = 671 + 874 split.
    off_specs = (
        ("c1", "v2_task_c1_intersect.tsv", "fde_start"),
        ("c23", "v2_task_c23_parents.tsv", "addr"),
        ("c48", "v2_task_c48_offdenom.tsv", "addr"),
        ("f_c5", "v2_task_f_c5missed.tsv", "fde_start"),
        ("f1", "v3_task_f1_hrest_2hop.tsv", "fde_start"),
        ("f2_res", "v3_task_f2_hrest_rest.tsv", "fde_start"),
    )
    off_groups: dict[str, dict[int, dict[str, str]]] = {}
    off_dup_keys: list[tuple[str, int]] = []
    f2_pre_set: set[int] = set()
    for gname, fname, kcol in off_specs:
        rows = read_tsv(RE_DIR / "fixtures" / fname)
        if gname == "c23":
            rows = [r for r in rows if int(r[kcol], 16) not in gt]
        elif gname == "f2_res":
            pre_rows = [r for r in rows if r["verdict"] == "preclass"]
            f2_pre_set = {int(r[kcol], 16) for r in pre_rows}
            req(len(f2_pre_set) == len(pre_rows), "duplicate key in v3_task_f2_hrest_rest preclass")
            rows = [r for r in rows if r["verdict"] == "resolved"]
        mapping: dict[int, dict[str, str]] = {}
        for r in rows:
            addr = int(r[kcol], 16)
            if addr in mapping:
                off_dup_keys.append((gname, addr))
            mapping[addr] = r
        off_groups[gname] = mapping

    off671_owner: dict[int, tuple[str, dict[str, str]]] = {}
    off671_overlaps: list[tuple[int, str, str]] = []
    for gname, mapping in off_groups.items():
        for a, row in mapping.items():
            if a in off671_owner:
                off671_overlaps.append((a, off671_owner[a][0], gname))
            off671_owner[a] = (gname, row)
    off671_set = set(off671_owner)

    secs = {s["name"]: s for s in ctx.elf.secs}
    tx_lo, tx_hi = secs[".text"]["addr"], secs[".text"]["addr"] + secs[".text"]["size"]
    ro_lo, ro_hi = secs[".rodata"]["addr"], secs[".rodata"]["addr"] + secs[".rodata"]["size"]
    dr_lo, dr_hi = (
        secs[".data.rel.ro"]["addr"],
        secs[".data.rel.ro"]["addr"] + secs[".data.rel.ro"]["size"],
    )
    da_lo, da_hi = secs[".data"]["addr"], secs[".data"]["addr"] + secs[".data"]["size"]
    bs_lo, bs_hi = secs[".bss"]["addr"], secs[".bss"]["addr"] + secs[".bss"]["size"]

    fde_map = {p: (p, p + n) for p, n in ctx.fde_ranges if tx_lo <= p < tx_hi}
    req(len(fde_map) == 13426, f"expected 13426 .text FDEs, got {len(fde_map)}")

    outside_fdes = set(fde_map) - set(gt)
    req(len(outside_fdes) == 1545, f"expected 1545 outside-Ghidra .text FDEs, got {len(outside_fdes)}")

    # Positive GOT control (AGENTS.md §4).
    got_control_ok = (
        ctx.rel.get(0x9BAC98) == 0x3C2530
        and ctx.read(0x3C30C1, 6) == b"\xff\x15" + struct.pack("<i", 0x9BAC98 - 0x3C30C7)
    )

    ix = lx.LocXrefs(str(so_path))
    fde_locs: dict[int, list[tuple[str, int, int]]] = collections.defaultdict(list)
    for slot, loc in ix.locs.items():
        for owner in ix.funcs_of_loc(slot):
            fde_locs[owner].append(loc)

    cs_lite = Cs(CS_ARCH_X86, CS_MODE_64)
    cs_det = Cs(CS_ARCH_X86, CS_MODE_64)
    cs_det.detail = True

    l4_non_fde = sorted(a for a in l4_addrs if a not in fde_map)
    off671_non_fde = sorted(a for a in off671_set if a not in fde_map)
    off671_bad_extents: list[tuple[int, int, int]] = []
    for a, (_gname, row) in off671_owner.items():
        if a in fde_map:
            lo, hi = fde_map[a]
            rec_end = int(row["fde_end"], 16)
            if rec_end != hi:
                off671_bad_extents.append((a, rec_end, hi))

    out_g: dict[int, set[int]] = collections.defaultdict(set)
    in_g: dict[int, set[int]] = collections.defaultdict(set)
    dr_heads: set[int] = set()
    fde_dr_refs: dict[int, set[int]] = collections.defaultdict(set)
    fde_data_refs: dict[int, set[int]] = collections.defaultdict(set)

    game_globals: set[int] = set()
    l4_out_impl: list[tuple[int, int]] = []
    l4_out_low_unverified: list[tuple[int, int, str]] = []
    l4_out_low_offdenom: set[int] = set()
    l4_in_impl: dict[int, set[int]] = collections.defaultdict(set)
    l4_global_reads: list[tuple[int, int]] = []
    l4_global_writes: list[tuple[int, int]] = []
    l4_game_strings: list[tuple[int, int, bytes]] = []

    off_out_impl: dict[int, set[int]] = collections.defaultdict(set)
    off_in_impl: dict[int, set[int]] = collections.defaultdict(set)
    off_global_reads: list[tuple[int, int]] = []
    off_global_writes: list[tuple[int, int]] = []
    off_string_hits: dict[int, list[tuple[int, bytes]]] = collections.defaultdict(list)
    off_asset_strings: list[tuple[int, int, bytes]] = []

    for p, (lo, hi) in fde_map.items():
        is_game = (p in impl_fdes) or (p < 0x528000 and p not in l4_set and p not in off671_set)
        is_l4 = p in l4_set
        is_off = p in off671_set
        raw = ctx.read(lo, hi - lo)
        insns = list(cs_lite.disasm_lite(raw, lo))
        for pc, sz, mn, op in insns:
            targets: list[int] = []
            if (mn == "call" or mn.startswith("j")) and op.startswith("0x"):
                t = int(op, 16)
                if tx_lo <= t < tx_hi and not (lo <= t < hi):
                    targets.append(t)
            elif "rip" in op:
                [ins] = cs_det.disasm(raw[pc - lo : pc - lo + sz], pc)
                for op_idx, v in enumerate(ins.operands):
                    if v.type != X86_OP_MEM or v.mem.base != X86_REG_RIP:
                        continue
                    slot = pc + sz + v.mem.disp
                    cand = ctx.rel.get(slot, slot)
                    if tx_lo <= cand < tx_hi and not (lo <= cand < hi):
                        targets.append(cand)
                    else:
                        if dr_lo <= slot < dr_hi:
                            dr_heads.add(slot)
                            fde_dr_refs[p].add(slot)
                        if da_lo <= slot < da_hi:
                            fde_data_refs[p].add(slot)
                        if da_lo <= cand < da_hi:
                            fde_data_refs[p].add(cand)
                        if is_game and (da_lo <= cand < da_hi or bs_lo <= cand < bs_hi):
                            game_globals.add(cand)
                        if is_l4 or is_off:
                            if da_lo <= cand < da_hi or bs_lo <= cand < bs_hi:
                                is_write = (op_idx == 0 and mn not in ("lea", "cmp", "test")) or mn in (
                                    "xchg",
                                    "lock xchg",
                                )
                                if is_l4:
                                    (l4_global_writes if is_write else l4_global_reads).append((p, cand))
                                if is_off:
                                    (off_global_writes if is_write else off_global_reads).append((p, cand))
                            if ro_lo <= cand < ro_hi:
                                txt = _extract_ascii(ctx, cand, ro_lo, ro_hi)
                                if len(txt) >= 4 and GAME_STR_RE.search(txt):
                                    if is_l4:
                                        l4_game_strings.append((p, cand, txt[:80]))
                                    if is_off:
                                        off_string_hits[p].append((cand, txt[:80]))
                                if is_off and len(txt) >= 4 and ASSET_STR_RE.search(txt):
                                    off_asset_strings.append((p, cand, txt[:80]))
            for tgt in targets:
                own = ctx.owner(tgt) or tgt
                if own != p:
                    out_g[p].add(own)
                    in_g[own].add(p)
                if is_l4:
                    if own in impl_addrs or own in impl_fdes:
                        l4_out_impl.append((p, own))
                    elif own < 0x528000:
                        if own in gt:
                            if not gt[own]["cls"].startswith("na:"):
                                l4_out_low_unverified.append((p, own, gt[own]["cls"]))
                        else:
                            l4_out_low_offdenom.add(own)
                if is_off and (own in impl_addrs or own in impl_fdes):
                    off_out_impl[p].add(own)
                if p in impl_fdes:
                    if own in l4_set:
                        l4_in_impl[own].add(p)
                    if own in off671_set:
                        off_in_impl[own].add(p)

    # Link .data.rel.ro vtables/tables loaded by code to .text relocations inside each table.
    rel_text_sorted = sorted(
        (slot, tgt) for slot, tgt in ctx.rel.items() if tx_lo <= tgt < tx_hi
    )
    rel_slots_list = [s for s, _ in rel_text_sorted]
    dr_heads_sorted = sorted(dr_heads)
    vt_edges: dict[int, set[int]] = collections.defaultdict(set)
    for p, heads in fde_dr_refs.items():
        for h in heads:
            idx = bisect.bisect_right(dr_heads_sorted, h)
            limit = min(
                h + 0x200,
                dr_heads_sorted[idx] if idx < len(dr_heads_sorted) else h + 0x200,
            )
            lo_i = bisect.bisect_left(rel_slots_list, h)
            hi_i = bisect.bisect_left(rel_slots_list, limit)
            for k in range(lo_i, hi_i):
                o = ctx.owner(rel_text_sorted[k][1])
                if o and o != p:
                    vt_edges[p].add(o)
                    vt_edges[o].add(p)

    # Verified non-game binary anchors (strictly excluding L4-prop, L5-region, and game code).
    non_game_anchors: set[int] = set()
    for p in fde_map:
        r = gt.get(p)
        if r is not None and r["cls"].startswith("na:") and r["layer"] not in ("L4-prop", "L5-region"):
            non_game_anchors.add(p)
        elif p in fde_locs and not any(path.startswith("src/") for path, _, _ in fde_locs[p]):
            non_game_anchors.add(p)

    # Non-game call+vtable connectivity from verified non-game anchors (strictly excluding impl_fdes).
    q = collections.deque(non_game_anchors)
    linked_non_game = set(non_game_anchors)
    while q:
        u = q.popleft()
        for v in out_g[u] | in_g[u] | vt_edges[u]:
            if v not in linked_non_game and v not in impl_fdes:
                linked_non_game.add(v)
                q.append(v)

    l4_unlinked = sorted(l4_set - linked_non_game)

    # Reverse-BFS on outgoing edges to count how many L4-prop reach a non-game anchor purely via callees.
    q_rev = collections.deque(non_game_anchors)
    reaches_anchor_out = set(non_game_anchors)
    while q_rev:
        u = q_rev.popleft()
        for caller in in_g[u]:
            if caller not in reaches_anchor_out and caller not in impl_fdes:
                reaches_anchor_out.add(caller)
                q_rev.append(caller)
    l4_out_anchored = len(l4_set & reaches_anchor_out)

    # Classify L4-prop locations, globals, and teamwork verdicts.
    l4_game_locs: list[tuple[int, str]] = []
    l4_nongame_locs: list[tuple[int, str]] = []
    for a in l4_addrs:
        for path, _line, _col in fde_locs.get(a, []):
            if path.startswith("src/") or "graphwar" in path.lower():
                l4_game_locs.append((a, path))
            else:
                l4_nongame_locs.append((a, path))

    l4_shared_reads = [(p, g) for p, g in l4_global_reads if g in game_globals]
    l4_shared_writes = [(p, g) for p, g in l4_global_writes if g in game_globals]
    l4_non_shared_writes = [(p, g) for p, g in l4_global_writes if g not in game_globals]

    # Classify 671 off-denom locations, globals, impl-callers, strings, and ledger flags.
    off_game_locs: list[tuple[int, str]] = []
    off_nongame_loc_addrs: set[int] = set()
    for a in sorted(off671_set):
        for path, _line, _col in fde_locs.get(a, []):
            if path.startswith("src/") or "graphwar" in path.lower():
                off_game_locs.append((a, path))
            else:
                off_nongame_loc_addrs.add(a)

    off_shared_reads = [(p, g) for p, g in off_global_reads if g in game_globals]
    off_shared_writes = [(p, g) for p, g in off_global_writes if g in game_globals]

    off_out_impl_weak_shims = 0
    off_out_impl_call_once = 0
    off_out_impl_special: dict[int, tuple[str, str, list[int]]] = {}
    for a, targets in sorted(off_out_impl.items()):
        gname, row = off671_owner[a]
        kind = row.get("kind") or row.get("identity_kind") or row.get("h_struct_family") or ""
        if gname == "c48" and kind == "weak-caller-vtable-shim":
            off_out_impl_weak_shims += 1
        elif gname == "c48" and kind == "vtable-call-once-shim":
            off_out_impl_call_once += 1
        else:
            off_out_impl_special[a] = (gname, kind, sorted(targets))

    off_unexpected_strings: list[tuple[int, str, str, bytes]] = []
    for a, hits in sorted(off_string_hits.items()):
        gname, row = off671_owner[a]
        kind = row.get("h_struct_family") or row.get("identity_kind") or row.get("kind") or ""
        if (gname, kind) not in ALLOWED_OFF671_STR_GROUPS:
            off_unexpected_strings.append((a, gname, kind, hits[0][1]))

    # Check ledger gap/helper flags across all 671 off-denom rows.
    off_new_helpers: list[int] = []
    off_open_src_gaps: list[tuple[int, str, str]] = []
    for a, (gname, row) in sorted(off671_owner.items()):
        if row.get("is_new_game_helper") not in (None, "", "false", "no"):
            off_new_helpers.append(a)
        for col in ("src_gap", "src_missing_behavior", "has_missing_src_behavior"):
            val = row.get(col)
            if val is None or val in ("", "none", "no", "false", "0", "-", "—"):
                continue
            if a == 0x3B7DD0 and gname == "c48" and col == "src_gap":
                continue  # Verified below against SG-01 closed-after-v3 + src/graphwar_backend.rs
            off_open_src_gaps.append((a, gname, f"{col}={val}"))

    backend_rs = (REPO_ROOT / "src" / "graphwar_backend.rs").read_text(encoding="utf-8")
    sg01_closed = (
        "SG-01" in sg
        and sg["SG-01"]["addr"] == "0x3b7dd0"
        and sg["SG-01"]["status"] == "closed-after-v3"
        and "impl Drop for GraphwarBackend" in backend_rs
    )

    xplat = _check_xplat_anchors(ref_dir)

    return {
        "got_control_ok": got_control_ok,
        "xplat": xplat,
        "l4": {
            "count": len(l4_addrs),
            "cls_counts": dict(collections.Counter(gt[a]["cls"] for a in l4_addrs)),
            "sub_counts": dict(collections.Counter(gt[a]["sub"] for a in l4_addrs)),
            "low_band_count": sum(1 for a in l4_addrs if a < 0x528000),
            "tc_verdicts": dict(collections.Counter(tc[a]["audit_verdict"] for a in l4_addrs if a in tc)),
            "tc_risks": dict(collections.Counter(tc[a]["risk_tier"] for a in l4_addrs if a in tc)),
            "non_fde": l4_non_fde,
            "out_impl": l4_out_impl,
            "out_low_unverified": l4_out_low_unverified,
            "out_low_offdenom": sorted(l4_out_low_offdenom),
            "in_impl": {k: sorted(v) for k, v in sorted(l4_in_impl.items())},
            "shared_reads": l4_shared_reads,
            "shared_writes": l4_shared_writes,
            "non_shared_writes": l4_non_shared_writes,
            "game_strings": l4_game_strings,
            "game_locs": l4_game_locs,
            "nongame_loc_addrs": sorted({a for a, _ in l4_nongame_locs}),
            "unlinked": l4_unlinked,
            "out_anchored": l4_out_anchored,
            "member_sha256": hashlib.sha256(
                "".join(f"{hex(a)}\n" for a in l4_addrs).encode("utf-8")
            ).hexdigest(),
        },
        "off671": {
            "outside_fdes_total": len(outside_fdes),
            "f2_pre_count": len(f2_pre_set),
            "count": len(off671_set),
            "partition_exact": (off671_set | f2_pre_set == outside_fdes) and not (off671_set & f2_pre_set),
            "group_counts": {g: len(d) for g, d in off_groups.items()},
            "dup_keys": off_dup_keys,
            "overlaps": off671_overlaps,
            "non_fde": off671_non_fde,
            "bad_extents": off671_bad_extents,
            "out_impl_total": len(off_out_impl),
            "out_impl_weak_shims": off_out_impl_weak_shims,
            "out_impl_call_once": off_out_impl_call_once,
            "out_impl_special": off_out_impl_special,
            "in_impl_count": len(off_in_impl),
            "all_writes": off_global_writes,
            "shared_writes": off_shared_writes,
            "shared_reads": off_shared_reads,
            "game_locs": off_game_locs,
            "nongame_loc_count": len(off_nongame_loc_addrs),
            "string_hit_fdes": len(off_string_hits),
            "unexpected_strings": off_unexpected_strings,
            "asset_strings": off_asset_strings,
            "new_helpers": off_new_helpers,
            "open_src_gaps": off_open_src_gaps,
            "sg01_closed": sg01_closed,
            "member_sha256": hashlib.sha256(
                "".join(f"{hex(a)}\n" for a in sorted(off671_set)).encode("utf-8")
            ).hexdigest(),
        },
    }


def verify_audit(result: dict) -> None:
    req(result["got_control_ok"], "positive GOT control 0x3c30c1 -> 0x9bac98 -> 0x3c2530 failed")
    for domain, counts in result["xplat"].items():
        req(
            counts["android_2060"] > 0
            and (not counts.get("require_linux_2050", True) or counts["linux_2050"] > 0),
            f"missing cross-platform .symtab anchor for {domain}: {counts}",
        )

    l4 = result["l4"]
    req(l4["count"] == 604, f"L4-prop count != 604: {l4['count']}")
    req(
        l4["cls_counts"] == {"na:other": 477, "na:gdext-glue": 85, "na:std-mono": 42},
        f"unexpected L4-prop class split: {l4['cls_counts']}",
    )
    req(l4["low_band_count"] == 108, f"unexpected L4-prop <0x528000 count: {l4['low_band_count']}")
    req(
        l4["tc_verdicts"] == {"confirmed-non-game": 604},
        f"L4-prop teamwork verdict mismatch: {l4['tc_verdicts']}",
    )
    req(not l4["non_fde"], f"L4-prop non-FDE interior found: {l4['non_fde'][:5]}")
    req(not l4["out_impl"], f"L4-prop calls implemented function: {l4['out_impl'][:5]}")
    req(
        not l4["out_low_unverified"],
        f"L4-prop calls unverified <0x528000 target: {l4['out_low_unverified'][:5]}",
    )
    req(
        set(l4["out_low_offdenom"]) == EXPECTED_L4_LOW_OFFDENOM,
        f"unexpected L4-prop <0x528000 off-denom targets: {sorted(hex(x) for x in set(l4['out_low_offdenom']) ^ EXPECTED_L4_LOW_OFFDENOM)}",
    )
    req(
        set(l4["in_impl"]) == EXPECTED_L4_IN_IMPL,
        f"unexpected implemented->L4-prop callees: {sorted(hex(x) for x in set(l4['in_impl']) ^ EXPECTED_L4_IN_IMPL)}",
    )
    req(not l4["shared_writes"], f"L4-prop writes shared global: {l4['shared_writes'][:5]}")
    req(
        set(l4["non_shared_writes"]) == ALLOWED_L4_NON_SHARED_WRITES,
        f"unexpected L4-prop global writes: {l4['non_shared_writes'][:5]}",
    )
    l4_read_globals = {g for _, g in l4["shared_reads"]}
    req(
        l4_read_globals <= ALLOWED_L4_SHARED_READS and len(l4_read_globals) == len(ALLOWED_L4_SHARED_READS),
        f"unexpected L4-prop shared global reads: {sorted(hex(x) for x in l4_read_globals ^ ALLOWED_L4_SHARED_READS)}",
    )
    req(not l4["game_strings"], f"L4-prop references game string: {l4['game_strings'][:5]}")
    req(not l4["game_locs"], f"L4-prop has src/ game panic::Location: {l4['game_locs'][:5]}")
    req(
        l4["nongame_loc_addrs"] == [0x5085C0, 0x677870],
        f"unexpected L4-prop panic::Location owners: {[hex(x) for x in l4['nongame_loc_addrs']]}",
    )
    req(not l4["unlinked"], f"unlinked L4-prop entries: {[hex(x) for x in l4['unlinked'][:5]]}")

    off = result["off671"]
    req(off["outside_fdes_total"] == 1545, f"outside FDEs != 1545: {off['outside_fdes_total']}")
    req(off["f2_pre_count"] == 874, f"F2 preclass != 874: {off['f2_pre_count']}")
    req(off["count"] == 671, f"non-F2 off-denom count != 671: {off['count']}")
    req(off["partition_exact"], "off-denom 671 + 874 partition does not equal 1545 outside .text FDEs")
    req(
        off["group_counts"] == EXPECTED_OFF671_COUNTS,
        f"off-denom 671 group counts mismatch: {off['group_counts']}",
    )
    req(not off["dup_keys"], f"duplicate key inside off-denom TSV: {off['dup_keys'][:5]}")
    req(not off["overlaps"], f"overlapping non-F2 off-denom tables: {off['overlaps'][:5]}")
    req(not off["non_fde"], f"non-FDE address in off-denom 671: {off['non_fde'][:5]}")
    req(not off["bad_extents"], f"FDE extent mismatch in off-denom 671: {off['bad_extents'][:5]}")
    req(not off["all_writes"], f"off-denom 671 .data/.bss write found: {off['all_writes'][:5]}")
    req(not off["shared_writes"], f"off-denom 671 shared global write found: {off['shared_writes'][:5]}")
    off_read_globals = {g for _, g in off["shared_reads"]}
    off_read_funcs = {p for p, _ in off["shared_reads"]}
    req(
        off_read_globals == ALLOWED_OFF671_SHARED_READS
        and len(off["shared_reads"]) == 12
        and len(off_read_funcs) == 4,
        f"unexpected off-denom 671 shared reads: {off_read_globals} (sites={len(off['shared_reads'])}, funcs={len(off_read_funcs)})",
    )
    req(not off["game_locs"], f"off-denom 671 has src/ game panic::Location: {off['game_locs'][:5]}")
    req(off["nongame_loc_count"] == 29, f"expected 29 non-game loc FDEs in off-denom 671, got {off['nongame_loc_count']}")
    req(
        off["out_impl_weak_shims"] == 58 and off["out_impl_call_once"] == 3,
        f"unexpected weak/call_once shim counts: weak={off['out_impl_weak_shims']} call_once={off['out_impl_call_once']}",
    )
    req(
        set(off["out_impl_special"]) == set(EXPECTED_OFF671_SPECIAL_OUT_IMPL),
        f"unexpected off-denom 671 -> impl entries: {sorted(hex(x) for x in set(off['out_impl_special']) ^ set(EXPECTED_OFF671_SPECIAL_OUT_IMPL))}",
    )
    req(
        not off["unexpected_strings"],
        f"unexpected game/protocol string ref in off-denom 671: {off['unexpected_strings'][:5]}",
    )
    req(
        not off["asset_strings"],
        f"asset/resource string ref in off-denom 671: {off['asset_strings'][:5]}",
    )
    req(not off["new_helpers"], f"unattributed game helper in off-denom 671: {off['new_helpers'][:5]}")
    req(not off["open_src_gaps"], f"open src gap in off-denom 671: {off['open_src_gaps'][:5]}")
    req(off["sg01_closed"], "SG-01 (0x3b7dd0 GraphwarBackend::drop) closure verification failed")


def run_negative_controls(result: dict) -> int:
    def expect_fail(label: str, fn) -> None:
        try:
            fn()
        except ValueError:
            return
        raise RuntimeError(f"negative control {label} unexpectedly passed")

    def clone_res() -> dict:
        return {
            "got_control_ok": result["got_control_ok"],
            "xplat": {k: dict(v) for k, v in result["xplat"].items()},
            "l4": dict(result["l4"]),
            "off671": dict(result["off671"]),
        }

    # N1: Missing positive GOT control
    m1 = clone_res()
    m1["got_control_ok"] = False
    expect_fail("N1_missing_got_control", lambda: verify_audit(m1))

    # N2: L4-prop outgoing edge to implemented game function
    m2 = clone_res()
    m2["l4"]["out_impl"] = [(0x37B940, 0x3C2530)]
    expect_fail("N2_l4_calls_impl", lambda: verify_audit(m2))

    # N3: L4-prop writes shared global 0x9c3988
    m3 = clone_res()
    m3["l4"]["shared_writes"] = [(0x400D00, 0x9C3988)]
    expect_fail("N3_l4_shared_write", lambda: verify_audit(m3))

    # N4: L4-prop references game string literal
    m4 = clone_res()
    m4["l4"]["game_strings"] = [(0x37B940, 0x1BF7D7, b"user://replays/")]
    expect_fail("N4_l4_game_string", lambda: verify_audit(m4))

    # N5: Unlinked L4-prop entry
    m5 = clone_res()
    m5["l4"]["unlinked"] = [0x37B940]
    expect_fail("N5_l4_unlinked", lambda: verify_audit(m5))

    # N6: Off-denom 671 partition broken
    m6 = clone_res()
    m6["off671"]["partition_exact"] = False
    expect_fail("N6_off671_partition", lambda: verify_audit(m6))

    # N7: Off-denom 671 unexpected call into implemented game function
    m7 = clone_res()
    m7["off671"]["out_impl_special"] = dict(result["off671"]["out_impl_special"])
    m7["off671"]["out_impl_special"][0x3B80B0] = ("f1", "dealloc_drop_glue_gt64", [0x3C2530])
    expect_fail("N7_off671_hidden_game_caller", lambda: verify_audit(m7))

    # N8: Off-denom 671 .data/.bss write
    m8 = clone_res()
    m8["off671"]["all_writes"] = [(0x3B7DD0, 0x9C3988)]
    expect_fail("N8_off671_data_write", lambda: verify_audit(m8))

    # N9: Off-denom 671 src/ panic::Location
    m9 = clone_res()
    m9["off671"]["game_locs"] = [(0x3B7DD0, "src/graphwar_backend.rs")]
    expect_fail("N9_off671_game_loc", lambda: verify_audit(m9))

    # N10: SG-01 closure broken
    m10 = clone_res()
    m10["off671"]["sg01_closed"] = False
    expect_fail("N10_sg01_unclosed", lambda: verify_audit(m10))

    # N11: Duplicate key inside an off-denom TSV
    m11 = clone_res()
    m11["off671"]["dup_keys"] = [("c48", 0x3B7DD0)]
    expect_fail("N11_off671_dup_key", lambda: verify_audit(m11))

    # N12: Real resource/asset string inside an allowed off-denom stub
    m12 = clone_res()
    m12["off671"]["asset_strings"] = [(0x47A910, 0x1C1A7E, b"res://scenes/main.tscn")]
    expect_fail("N12_off671_asset_string", lambda: verify_audit(m12))

    return 12


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", help="verify 604 L4-prop and 671 non-F2 off-denom FDEs")
    parser.add_argument("--negative", action="store_true", help="run 10 synthetic negative tamper controls")
    parser.add_argument("--originals", type=Path, default=None, help="path to .reference directory")
    args = parser.parse_args(argv)
    if not args.check and not args.negative:
        args.check = True

    ref_dir = resolve_originals(args.originals)
    result = scan_prop_and_offdenom(ref_dir)
    verify_audit(result)

    l4 = result["l4"]
    off = result["off671"]
    print(
        f"PASS G01 L4-prop audit: {l4['count']}/604 FDE starts "
        f"(108 <0x528000, 496 >=0x528000; 477 third + 85 gdext + 42 std; "
        f"604/604 linked to verified non-game anchors, 0->impl, 0 shared writes, "
        f"0 game strings, 0 src/ locs, {len(l4['in_impl'])} impl->L4 callees verified; "
        f"sha256={l4['member_sha256'][:16]})"
    )
    print(
        f"PASS G01 non-F2 off-denom audit: {off['count']}/671 FDEs "
        f"(6 c1 + 19 c23 + 177 c48 + 21 f_c5 + 90 f1 + 358 f2_res; "
        f"+ 874 f2_pre = 1545/1545 outside .text FDEs; 0 data/bss writes, "
        f"0 src/ locs, 63->impl accounted [58 weak-shim + 3 call_once + 0x3b7dd0 SG-01 closed + 0x3dcb90 ICF], "
        f"0 unexplained; sha256={off['member_sha256'][:16]})"
    )
    if args.negative:
        neg_n = run_negative_controls(result)
        print(f"PASS {neg_n} negative tamper controls rejected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
