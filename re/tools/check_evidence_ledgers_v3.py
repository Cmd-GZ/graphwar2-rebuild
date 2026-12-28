#!/usr/bin/env python3
"""Campaign v3 ledger verification helper imported by check_evidence_ledgers.py.

Verifies:
1. Exact 1-to-1 binding of all 1,632 new L6-v3-* formal verdicts across the 12
   Campaign v3 in-denominator ledgers + 34 L6-v3-a3-errata overrides against
   the current ledger (1,654) and twelve superseded historical identities (1,666 total).
2. Zero leakage of the 121 `verdict=unknown` rows (`E_net` 118 + `E_clap` 3)
   into `L6-v3-*`. Later reviews require a separate pinned verdict for each promotion.
3. Strict off-denominator isolation and exact partition of `F1` (`90`) and `F2`
   (`1,232`) with `F ∩ H` (`12`) == `H_rest` (`1,334`), zero overlap with the
   frozen `13,263` Ghidra denominator, and zero unregistered `src_gap` flags.
4. Permanent doc sync for Campaign v3 (`--check-docs`).

Zero `assert` statements (`python -O` safe).
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Set

import global_triage_v3 as gtv3
import teamwork_followup as m6
import entry_review
import fde_review

EXPECTED_V3_IN_DENOM = gtv3.EXPECTED_V3_NEW_COUNT          # 1632
EXPECTED_V3_A3_ERRATA = gtv3.EXPECTED_V3_ERRATA_COUNT      # 34
EXPECTED_V3_TOTAL = gtv3.EXPECTED_V3_TOTAL_COUNT           # 1666
EXPECTED_V3_STILL_UNKNOWN = 121                            # 118 E_net + 3 E_clap
EXPECTED_V3_F1_ROWS = 90
EXPECTED_V3_F2_ROWS = 1232
EXPECTED_V3_OFFDENOM_TOTAL = EXPECTED_V3_F1_ROWS + EXPECTED_V3_F2_ROWS  # 1322
BENIGN_GAP = frozenset({"", "-", "—", "none", "n/a", "false"})


def validate_v3_ledgers(
    fixtures_dir: Path,
    gt_by_addr: Dict[int, Dict[str, str]],
    errors: List[str],
    cel,
    idx=None,
) -> Dict[str, int]:
    """Validate all 14 Campaign v3 task ledgers + 34 A3 errata against global_triage.tsv."""
    expected: Dict[int, Dict[str, str]] = {}
    must_stay_unknown: Dict[int, str] = {}
    v3_src_gaps: List[str] = []

    # 1. All 12 in-denominator Campaign v3 ledgers (1,632 resolved/reclassify + 121 unknown)
    for layer, tsv_name, tool_relpath, exp_total, exp_res, ok_verdicts, sub_mode, tag_col in gtv3.V3_IN_DENOM_SPECS:
        _, rows = cel.read_tsv_rows(fixtures_dir / tsv_name)
        if len(rows) != exp_total:
            errors.append(f"v3 ledger mismatch: {tsv_name} expected {exp_total} rows, got {len(rows)}")
        resolved_n = 0
        for lineno, r in rows:
            key = f"{tsv_name}:{lineno}"
            addr = cel.parse_hex(r["addr"], f"{key} addr")
            if addr in fde_review.CHANNELS and r.get("inner_certainty") != "partial":
                errors.append(f"v3 channel certainty mismatch at {addr:#x}")
            gap_v = r.get("src_gap", "").strip()
            verdict = r.get("verdict", "").strip()
            if gap_v.lower() not in BENIGN_GAP and not (
                verdict == "unknown" and gap_v == "needs_xplat_anchor_or_rodata_literal"
            ):
                v3_src_gaps.append(f"{tsv_name}:{addr:#x}:{gap_v}")
            if verdict not in ok_verdicts:
                if verdict != "unknown":
                    errors.append(f"v3 ledger mismatch: {key} unexpected verdict {verdict!r}")
                else:
                    must_stay_unknown[addr] = key
                continue
            try:
                _, entry = gtv3.build_v3_entry(r, layer, tsv_name, tool_relpath, sub_mode, tag_col)
            except ValueError as exc:
                errors.append(f"v3 ledger mismatch: {key}: {exc}")
                continue
            if addr in expected:
                errors.append(f"v3 ledger mismatch: duplicate in-denom addr {addr:#x} in {key}")
                continue
            if idx is not None and entry["sub"] != "dup:ghidra-split":
                cel._check_text_fde_start(key, addr, idx, errors, fde_size_str=r.get("fde_size"))
            expected[addr] = entry
            resolved_n += 1
        if resolved_n != exp_res:
            errors.append(f"v3 ledger mismatch: {tsv_name} expected {exp_res} resolved, got {resolved_n}")

    # 2. Exact 34 A3 critical wrong-symbol errata (`L6-v3-a3-errata`)
    _, a3_rows = cel.read_tsv_rows(fixtures_dir / "v3_task_a3_970_audit.tsv")
    if len(a3_rows) != 970:
        errors.append(f"v3 A3 mismatch: v3_task_a3_970_audit.tsv expected 970 rows, got {len(a3_rows)}")
    crit_a3: Dict[int, Dict[str, str]] = {}
    for lineno, r in a3_rows:
        if r.get("audit_verdict") == "defect_wrong_symbol":
            a = cel.parse_hex(r["addr"], f"v3_task_a3_970_audit.tsv:{lineno} addr")
            crit_a3[a] = r
    if set(crit_a3) != set(gtv3.V3_A3_ERRATA_SPECS):
        errors.append(
            f"v3 A3 errata mismatch: diff={sorted(hex(a) for a in set(crit_a3) ^ set(gtv3.V3_A3_ERRATA_SPECS))[:10]}"
        )
    for addr, (cls, sub, sym) in gtv3.V3_A3_ERRATA_SPECS.items():
        if addr in expected:
            errors.append(f"v3 A3 errata collision with new v3 row at {addr:#x}")
            continue
        old_layer = crit_a3.get(addr, {}).get("layer", "").strip()
        expected[addr] = dict(
            cls=cls,
            sub=sub,
            layer="L6-v3-a3-errata",
            module="—",
            name=sym,
            attributed="entry",
            evid=f"观测 A3勘误(取代 {old_layer})；见 fixtures/v3_task_a3_970_audit.tsv 与 tools/v3_task_a_audit.py",
        )

    # 3. Rebuild the full historical set. Later corrections have to
    # match both the superseded seven fields and the new observed projection.
    try:
        sites = fde_review.classify((fixtures_dir / fde_review.TSV).read_bytes())
        if sites.keys() & expected.keys() != fde_review.PRIOR.keys():
            errors.append("FDE review: incorrect v3 overlap")
        fde_review.check_projection(gt_by_addr, sites)
        if idx is not None:
            _, site_rows = cel.read_tsv_rows(fixtures_dir / fde_review.TSV)
            for _, r in site_rows:
                a, lo, hi = (int(r[k], 16) for k in ("addr", "fde_start", "fde_end"))
                cel._check_text_fde_start(fde_review.TSV, lo, idx, errors, fde_end_str=r["fde_end"])
                size = hex(hi - lo) if a == lo else "—"
                if idx.fde_of(a) != lo or gt_by_addr.get(a, {}).get("size_fde") != size:
                    errors.append(f"FDE review extent mismatch at {a:#x}")
    except (OSError, ValueError) as exc:
        errors.append(f"FDE review rejected: {exc}")
    live_v3 = expected.keys() - fde_review.PRIOR.keys()
    v3_gt_addrs = {a for a, r in gt_by_addr.items() if r["layer"].startswith("L6-v3-")}
    if v3_gt_addrs != live_v3:
        errors.append(
            "v3 ledger mismatch: unexpected L6-v3-* starts in global_triage.tsv: "
            f"{sorted(hex(a) for a in v3_gt_addrs ^ live_v3)[:10]}"
        )
    for addr, exp in expected.items():
        gt_row = fde_review.PRIOR.get(addr, gt_by_addr.get(addr, {}))
        if any(gt_row.get(k) != exp[k] for k in ("cls", "sub", "layer", "module", "name", "attributed", "evid")):
            errors.append(
                f"v3 ledger mismatch: incorrect {exp['layer']} entry at {addr:#x} "
                f"(gt=({gt_row.get('cls')},{gt_row.get('sub')},{gt_row.get('layer')}), "
                f"exp=({exp['cls']},{exp['sub']},{exp['layer']}))"
            )
    if len(must_stay_unknown) != EXPECTED_V3_STILL_UNKNOWN:
        errors.append(
            f"v3 unknown count mismatch: expected {EXPECTED_V3_STILL_UNKNOWN}, got {len(must_stay_unknown)}"
        )
    # Bind later verdicts independently, including rows that used to be exclusions.
    # A layer prefix alone never licenses a promotion out of the frozen v3 set.
    followups = {}
    try:
        followups = m6.classify((fixtures_dir / m6.TSV).read_bytes())
    except (OSError, ValueError) as exc:
        errors.append(f"M6 projection rejected: {exc}")
    live_m6 = {a for a, r in gt_by_addr.items() if r["layer"].startswith("L6-m6-")}
    if live_m6 != set(followups):
        errors.append("M6 projection address set differs from global_triage.tsv")
    promoted = {a for a, old in m6.EXTRAS.items() if old[0] == "unknown"}
    if set(followups) & set(must_stay_unknown) != promoted:
        errors.append("M6 promotion set does not match the frozen v3 baseline")
    for addr, exp in followups.items():
        if any(gt_by_addr.get(addr, {}).get(k) != v for k, v in exp.items()):
            errors.append(f"M6 ledger mismatch at {addr:#x}")

    # The second projection covers the screened C Godot remainder, three more
    # regional entries, and all v3 unknowns that did not already have an M6 review.
    # Keep the historical 121 intact, and bind promotions to their original sample.
    reviewed = {}
    try:
        reviewed = entry_review.classify((fixtures_dir / entry_review.TSV).read_bytes())
    except (OSError, ValueError) as exc:
        errors.append(f"Review projection rejected: {exc}")
    prefix = entry_review.PREFIX
    if {a for a, r in gt_by_addr.items() if r["layer"].startswith(prefix)} != set(reviewed):
        errors.append("Review projection address set differs from global_triage.tsv")
    if reviewed.keys() & (followups.keys() | expected.keys()):
        errors.append("Review projection overlaps M6 or a v3 verdict")
    for addr, exp in reviewed.items():
        if any(gt_by_addr.get(addr, {}).get(k) != v for k, v in exp.items()):
            errors.append(f"Review ledger mismatch at {addr:#x}")
        cohort = exp["layer"].removeprefix(prefix)
        original = must_stay_unknown.get(addr, "").split(":")[0]
        if entry_review.OLD[cohort][0] == "unknown":
            parent = "v3_task_e_clap_regex.tsv" if cohort == "clap" else "v3_task_e_net.tsv"
            if original != parent:
                errors.append(f"Review promotion at {addr:#x} is outside {parent}")
            promoted.add(addr)
        elif original:
            errors.append(f"Unexpected M6 C overlap with v3 unknown at {addr:#x}")
    if reviewed and idx is not None:
        _, review_rows = cel.read_tsv_rows(fixtures_dir / entry_review.TSV)
        for _, r in review_rows:
            cel._check_text_fde_start(entry_review.TSV, int(r["fde_start"], 16), idx, errors,
                                      fde_end_str=r["fde_end"])
            a, start, end = (int(r[k], 16) for k in ("addr", "fde_start", "fde_end"))
            size = hex(end - start) if a == start else "—"
            if gt_by_addr.get(a, {}).get("size_fde") != size:
                errors.append(f"Review FDE size mismatch at {a:#x}")
    if reviewed and promoted != must_stay_unknown.keys():
        errors.append("Review and M6 must partition all v3 unknowns")
    followups.update(reviewed)
    for addr, key in must_stay_unknown.items():
        gt_row = gt_by_addr.get(addr, {})
        if addr in followups and addr in promoted and all(gt_row.get(k) == v for k, v in followups[addr].items()):
            continue
        if (gt_row.get("cls"), gt_row.get("sub"), gt_row.get("layer")) != ("unknown", "no-evidence", "L-none"):
            errors.append(
                f"v3 unknown leakage: {key} {addr:#x} must stay unknown, got {gt_row.get('cls')}/{gt_row.get('layer')}"
            )

    # 4. Off-denominator F1 (90) + F2 (1,232) isolation & exact H_rest (1,334) partition
    f1_addrs: Set[int] = set()
    f2_addrs: Set[int] = set()
    for tsv_name, exp_n, target_set in (
        ("v3_task_f1_hrest_2hop.tsv", EXPECTED_V3_F1_ROWS, f1_addrs),
        ("v3_task_f2_hrest_rest.tsv", EXPECTED_V3_F2_ROWS, f2_addrs),
    ):
        _, off_rows = cel.read_tsv_rows(fixtures_dir / tsv_name)
        if len(off_rows) != exp_n:
            errors.append(f"v3 off-denom mismatch: {tsv_name} expected {exp_n} rows, got {len(off_rows)}")
        for lineno, r in off_rows:
            key = f"{tsv_name}:{lineno}"
            addr = cel.parse_hex(r["fde_start"], f"{key} fde_start")
            gap_v = r.get("src_gap", "").strip()
            if gap_v.lower() not in BENIGN_GAP:
                v3_src_gaps.append(f"{tsv_name}:{addr:#x}:{gap_v}")
            if addr in target_set:
                errors.append(f"v3 off-denom duplicate {addr:#x} in {tsv_name}")
            target_set.add(addr)
            if addr in gt_by_addr:
                errors.append(f"v3 off-denom leakage: {key} {addr:#x} present in global_triage.tsv")
            cel._check_text_fde_start(key, addr, idx, errors, fde_end_str=r.get("fde_end"), fde_size_str=r.get("fde_size"))

    if f1_addrs & f2_addrs:
        errors.append(f"v3 off-denom F1/F2 overlap: {len(f1_addrs & f2_addrs)} addrs")
    _, olap_rows = cel.read_tsv_rows(fixtures_dir / "v3_task_a2_offdenom_overlap.tsv")
    fh_addrs = {cel.parse_hex(r["addr"], "v3_task_a2_offdenom_overlap.tsv addr") for _, r in olap_rows}
    _, h_rows = cel.read_tsv_rows(fixtures_dir / "v2_task_h_missing_fdes.tsv")
    h_addrs = {cel.parse_hex(r["fde_start"], "v2_task_h_missing_fdes.tsv fde_start") for _, r in h_rows}
    if (f1_addrs | f2_addrs) & fh_addrs:
        errors.append("v3 off-denom F1/F2 overlaps F∩H 12 overlap set")
    if (f1_addrs | f2_addrs | fh_addrs) != h_addrs:
        errors.append(
            f"v3 off-denom partition mismatch: |F1∪F2∪(F∩H) ^ H_rest| = {len((f1_addrs | f2_addrs | fh_addrs) ^ h_addrs)}"
        )
    if v3_src_gaps:
        errors.append(f"v3 unregistered src_gap(s): {v3_src_gaps[:10]}")

    return {
        "v3_in_denom_rows": len(expected),
        "v3_live_rows": len(v3_gt_addrs),
        "fde_review_rows": sum(r["layer"].startswith(fde_review.PREFIX) for r in gt_by_addr.values()),
        "v3_new_rows": len(expected) - len(gtv3.V3_A3_ERRATA_SPECS),
        "v3_errata_rows": len(gtv3.V3_A3_ERRATA_SPECS),
        "v3_off_denom_rows": len(f1_addrs) + len(f2_addrs),
    }


def validate_v2_doc_sync(root: Path, expected_v2_src_gaps, errors: List[str]) -> None:
    """Verify permanent docs list all 5 v2 source gaps (incl. 0x3b7dd0), 1,545 unique off-denom, and 0x52da20."""
    docs = root / "re" / "docs"
    ver = (docs / "06-verification.md").read_text(encoding="utf-8")
    p228 = ver.find("## 228.")
    pnext = ver.find("\n## ", p228 + 7) if p228 != -1 else -1
    sec_228 = ver[p228:pnext] if (p228 != -1 and pnext != -1) else (ver[p228:] if p228 != -1 else "")
    for a, _ in sorted(expected_v2_src_gaps):
        if f"{a:#x}" not in sec_228.lower():
            errors.append(f"v2 doc_sync omission: 06-verification.md §228 omits source gap {a:#x}")
    if "0 新游戏助手 / 0 源码缺口" in sec_228 or "新暴露的 4 处" in sec_228:
        errors.append("v2 doc_sync omission: 06-verification.md §228 still claims 0 C4-C8 gaps or only 4 gaps")
    if "1,545" not in sec_228 and "1545" not in sec_228:
        errors.append("v2 doc_sync omission: 06-verification.md §228 omits 1,545 unique off-denom count")
    status_txt = (docs / "00-status.md").read_text(encoding="utf-8")
    if "1,545" not in status_txt and "1545" not in status_txt:
        errors.append("v2 doc_sync omission: 00-status.md omits 1,545 unique off-denom count")
    handover_txt = (docs / "HANDOVER.md").read_text(encoding="utf-8")
    if "0x3b7dd0" not in handover_txt.lower() or "暴露 4 处待修" in handover_txt:
        errors.append("v2 doc_sync omission: HANDOVER.md omits 5th source gap 0x3b7dd0")
    if "1,545" not in handover_txt and "1545" not in handover_txt:
        errors.append("v2 doc_sync omission: HANDOVER.md omits 1,545 unique off-denom count")
    conflicts_txt = (docs / "CONFLICTS.md").read_text(encoding="utf-8")
    if "0x3b7dd0" not in conflicts_txt.lower() or "暴露 4 处真实" in conflicts_txt:
        errors.append("v2 doc_sync omission: CONFLICTS.md omits 5th source gap 0x3b7dd0")
    if "Dispatcher<Client<Body>" in conflicts_txt:
        errors.append("v2 doc_sync drift: CONFLICTS.md 0x52da20 still says Dispatcher::poll_catch")


def validate_v3_doc_sync(root: Path, errors: List[str]) -> None:
    """Verify permanent docs sync for Campaign v3 §229, 0x43c3c0 closure, and 34 A3 errata."""
    docs = root / "re" / "docs"
    ver = (docs / "06-verification.md").read_text(encoding="utf-8")
    p229 = ver.find("## 229.")
    if p229 == -1:
        errors.append("v3 doc_sync omission: 06-verification.md missing §229 Campaign v3 section")
    else:
        sec_229 = ver[p229:].split("\n## ", 1)[0]
        for tok in ("1,666", "1,632", "34", "121", "0x43c3c0", "0x3b7dd0", "v3_source_gaps.tsv"):
            if tok not in sec_229:
                errors.append(f"v3 doc_sync omission: 06-verification.md §229 missing {tok!r}")
    status_txt = (docs / "00-status.md").read_text(encoding="utf-8")
    for tok in ("L6-v3-*", "1,666", "交付时保留 `121` 条 `unknown`"):
        if tok not in status_txt:
            errors.append(f"v3 doc_sync omission: 00-status.md missing {tok!r}")
    handover_txt = (docs / "HANDOVER.md").read_text(encoding="utf-8")
    for tok in ("Campaign v3", "0x43c3c0", "交付时保留 `121` 条 `unknown`"):
        if tok not in handover_txt:
            errors.append(f"v3 doc_sync omission: HANDOVER.md missing {tok!r}")
    conflicts_txt = (docs / "CONFLICTS.md").read_text(encoding="utf-8")
    for tok in ("0x43c3c0", "L6-v3-a3-errata"):
        if tok not in conflicts_txt:
            errors.append(f"v3 doc_sync omission: CONFLICTS.md missing {tok!r}")
