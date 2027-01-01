#!/usr/bin/env python3
"""Unified Source-Gap Registry & Checker (Campaign v3 Task G3).

Scans all Campaign v2 ledgers, global_triage.tsv, and cross_platform_helpers.tsv
for recorded source gaps, behavioral parity issues, accounting recommendations,
cross-ledger contradictions, and partial-platform evidence scopes, and verifies
every single triggered item against re/fixtures/v3_source_gaps.tsv.

Enforces two core architectural guarantees:
  1. Five orthogonal status axes are tracked independently:
       entry_attributed, source_boundary_recovered, behavior_aligned,
       prod_callchain_wired, platform_evidence_scope.
  2. Anti-NA-suppression invariant: classifying an address as `na:*` or
     `off-denom:na:*` (e.g. 0x3b7dd0 drop-glue or 0x438830 std backtrace thunk)
     NEVER suppresses a recorded game-behavior gap.

Zero ast.Assert statements (safe under `python -O`), zero `.agent-work/`
dependencies, and zero modification of repository files.

Usage:
  .reference/venv/bin/python re/tools/v3_source_gap_audit.py --check
  .reference/venv/bin/python -O re/tools/v3_source_gap_audit.py --check
  .reference/venv/bin/python re/tools/v3_source_gap_audit.py --report
"""

from __future__ import annotations

import argparse
import ast
import collections
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
DEFAULT_FIXTURES = REPO_ROOT / "re" / "fixtures"
DEFAULT_REGISTRY = DEFAULT_FIXTURES / "v3_source_gaps.tsv"

EXPECTED_COLS: Tuple[str, ...] = (
    "gap_id",
    "addr",
    "triage_cls",
    "triage_sub",
    "na_suppress_guard",
    "source_ledger",
    "trigger_field",
    "gap_kind",
    "status",
    "entry_attributed",
    "source_boundary_recovered",
    "behavior_aligned",
    "prod_callchain_wired",
    "platform_evidence_scope",
    "target_src_file",
    "concrete_symbol",
    "evidence_grade",
    "action_required",
)

SCANNED_LEDGERS: Tuple[str, ...] = (
    "v2_task_b_review.tsv",
    "v2_task_c1_intersect.tsv",
    "v2_task_c23_parents.tsv",
    "v2_task_c48_offdenom.tsv",
    "v2_task_d12_calls.tsv",
    "v2_task_d34_calls_lea.tsv",
    "v2_task_e13_short.tsv",
    "v2_task_e2_short.tsv",
    "v2_task_f_c5missed.tsv",
    "v2_task_g13_preclass.tsv",
    "v2_task_g46_preclass.tsv",
    "v2_task_h_missing_fdes.tsv",
    "global_triage.tsv",
    "cross_platform_helpers.tsv",
    "v3_task_b1_43c3c0.tsv",
    "v3_task_c134_splits_sort_gu.tsv",
    "v3_task_c2_reexposed.tsv",
    "v3_task_d_short14.tsv",
    "v3_task_e_openh264.tsv",
    "v3_task_e_cppabi.tsv",
    "v3_task_e_ruststd.tsv",
    "v3_task_e_gdext.tsv",
    "v3_task_e_net.tsv",
    "v3_task_e_ring.tsv",
    "v3_task_e_clap_regex.tsv",
    "v3_task_e_other.tsv",
    "v3_task_f1_hrest_2hop.tsv",
    "v3_task_f2_hrest_rest.tsv",
)

VALID_BOOL = frozenset({"true", "false"})
VALID_TRI = frozenset({"true", "false", "partial", "n/a"})
VALID_SCOPES = frozenset({
    "all_5_platforms",
    "linux_macos_android",
    "linux_win_old",
    "linux_only",
    "windows_2060_server_only",
    "win_old_and_win_2060_inlined",
    "win_old_only",
})
VALID_KINDS = frozenset({
    "src-behavior-missing",
    "src-behavior-divergence",
    "src-method-boundary-missing",
    "src-prod-wiring-missing",
    "ledger-false-real-missing",
    "ledger-accounting-resolved",
    "partial-platform-only-evidence",
})
VALID_STATUSES = frozenset({
    "open-src-fix",
    "open-ledger-fix",
    "open-platform-limited",
    "closed-in-3b9e203c",
    "closed-in-v3",
    "closed-after-v3",
})
VALID_GRADES = frozenset({"逐位", "观测", "推断", "未知"})
GRADE_RANK = {"未知": 0, "推断": 1, "观测": 2, "逐位": 3}
BENIGN_NONE = frozenset({"", "none", "n/a", "-", "—", "false"})

ACCOUNTING_TRIGGER_RE = re.compile(
    r"(gap|fix|diverg|reclassify|avoid-double-count|missing|unwired)", re.I
)


class GapAuditError(RuntimeError):
    """Raised when any source-gap registry invariant fails."""


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise GapAuditError(msg)


def read_tsv(path: Path) -> Tuple[List[str], List[Dict[str, str]]]:
    require(path.is_file(), f"missing ledger file: {path}")
    hdr: Optional[List[str]] = None
    rows: List[Dict[str, str]] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip() or raw.startswith("#"):
            continue
        cells = raw.split("\t")
        if hdr is None:
            hdr = cells
            continue
        require(
            len(cells) == len(hdr),
            f"{path.name}:{lineno}: expected {len(hdr)} columns, got {len(cells)}",
        )
        rows.append(dict(zip(hdr, cells)))
    require(hdr is not None, f"{path.name}: missing header row")
    return hdr, rows


def is_na_class(cls_str: str) -> bool:
    low = cls_str.strip().lower()
    return low.startswith("na:") or low.startswith("off-denom:na:")


def norm_addr(raw: str) -> str:
    s = raw.strip().lower()
    if s in ("", "-", "—"):
        return "—"
    require(s.startswith("0x"), f"invalid hex address: {raw!r}")
    return hex(int(s, 16))


class TriggerSignal:
    """One concrete gap/accounting/partial-platform signal extracted from a ledger."""

    def __init__(
        self,
        key: str,
        addr: str,
        ledger: str,
        trigger: str,
        triage_cls: str,
        symbol: str,
        is_game_behavior_gap: bool,
        is_na_surface: bool,
        evidence_grade: str = "",
        expected_sub: str = "",
    ) -> None:
        self.key = key
        self.addr = addr
        self.ledger = ledger
        self.trigger = trigger
        self.triage_cls = triage_cls
        self.symbol = symbol
        self.is_game_behavior_gap = is_game_behavior_gap
        self.is_na_surface = is_na_surface
        self.evidence_grade = evidence_grade
        self.expected_sub = expected_sub


def scan_all_ledgers(
    fixtures_dir: Path,
) -> Tuple[Dict[str, List[TriggerSignal]], Dict[str, int]]:
    """Deterministically scan all 14 ledgers for every gap/parity/accounting signal.

    Returns:
      signals_by_key: dict mapping canonical key (hex addr or `non-linux:<symbol>`)
                      to list of TriggerSignal objects.
      ledger_counts : dict of row counts and open backlog counts per ledger.
    """
    signals: Dict[str, List[TriggerSignal]] = collections.defaultdict(list)
    counts: Dict[str, int] = {}

    def add_sig(sig: TriggerSignal) -> None:
        signals[sig.key].append(sig)

    # Track standalone 2.0.60 game methods discovered in D1/D2 & D3/D4 for cross-ledger check.
    standalone_2060_methods: Dict[str, Tuple[str, str]] = {}

    # 1. v2_task_b_review.tsv
    _, rows_b = read_tsv(fixtures_dir / "v2_task_b_review.tsv")
    counts["v2_task_b_review.tsv"] = len(rows_b)
    for r in rows_b:
        addr = norm_addr(r["addr"])
        cls_v = r["proposed_cls"].strip()
        bp = r["behavioral_parity"].strip()
        ar = r["accounting_recommendation"].strip()
        vd = r["verdict"].strip()
        sym = r["concrete_symbol"].strip()
        triggers = []
        is_beh_gap = False
        if bp not in ("n/a", "verified-live"):
            triggers.append(f"behavioral_parity={bp}")
            is_beh_gap = True
        if ACCOUNTING_TRIGGER_RE.search(ar):
            triggers.append(f"accounting_recommendation={ar}")
        if cls_v == "real-missing":
            triggers.append("proposed_cls=real-missing")
            is_beh_gap = True
        if "gap" in vd.lower() and not triggers:
            triggers.append(f"verdict={vd}")
            is_beh_gap = True
        if triggers:
            add_sig(
                TriggerSignal(
                    key=addr,
                    addr=addr,
                    ledger="v2_task_b_review.tsv",
                    trigger=";".join(triggers),
                    triage_cls=cls_v,
                    symbol=sym,
                    is_game_behavior_gap=is_beh_gap,
                    is_na_surface=is_na_class(cls_v),
                    evidence_grade=r["evidence_grade"].strip(),
                )
            )

    # 2. v2_task_c1_intersect.tsv
    _, rows_c1 = read_tsv(fixtures_dir / "v2_task_c1_intersect.tsv")
    counts["v2_task_c1_intersect.tsv"] = len(rows_c1)
    for r in rows_c1:
        addr = norm_addr(r["fde_start"])
        cls_v = r["proposed_cls"].strip()
        smb = r["src_missing_behavior"].strip()
        if smb.lower() not in BENIGN_NONE or cls_v == "real-missing":
            add_sig(
                TriggerSignal(
                    key=addr,
                    addr=addr,
                    ledger="v2_task_c1_intersect.tsv",
                    trigger=f"src_missing_behavior={smb};proposed_cls={cls_v}",
                    triage_cls=f"off-denom:{cls_v}" if r["in_ghidra_13263"] != "true" else cls_v,
                    symbol=r["concrete_symbol"].strip(),
                    is_game_behavior_gap=True,
                    is_na_surface=is_na_class(cls_v),
                    evidence_grade=r["evidence_grade"].strip(),
                )
            )

    # 3. v2_task_c23_parents.tsv
    _, rows_c23 = read_tsv(fixtures_dir / "v2_task_c23_parents.tsv")
    counts["v2_task_c23_parents.tsv"] = len(rows_c23)
    for r in rows_c23:
        cls_v = r["proposed_cls"].strip()
        if cls_v == "real-missing":
            addr = norm_addr(r["addr"])
            add_sig(
                TriggerSignal(
                    key=addr,
                    addr=addr,
                    ledger="v2_task_c23_parents.tsv",
                    trigger="proposed_cls=real-missing",
                    triage_cls=cls_v,
                    symbol=r["concrete_symbol"].strip(),
                    is_game_behavior_gap=True,
                    is_na_surface=False,
                    evidence_grade=r["evidence_grade"].strip(),
                )
            )

    # 4. v2_task_c48_offdenom.tsv (CRITICAL: kind=drop-glue MUST NEVER suppress src_gap!)
    _, rows_c48 = read_tsv(fixtures_dir / "v2_task_c48_offdenom.tsv")
    counts["v2_task_c48_offdenom.tsv"] = len(rows_c48)
    for r in rows_c48:
        sg = r["src_gap"].strip()
        new_h = r["is_new_game_helper"].strip().lower()
        kind = r["kind"].strip()
        if sg.lower() not in BENIGN_NONE or new_h == "true":
            addr = norm_addr(r["addr"])
            na_surf = kind in (
                "drop-glue",
                "vtable-call-once-shim",
                "weak-caller-vtable-shim",
                "rc-drop-slow",
                "rawtable-drop",
                "std-or-third-party-trait",
                "std-io-mono",
            )
            tcls = "off-denom:na:other" if na_surf else "off-denom:real-missing"
            trigs = []
            if sg.lower() not in BENIGN_NONE:
                trigs.append(f"src_gap={sg}")
            if new_h == "true":
                trigs.append("is_new_game_helper=true")
            add_sig(
                TriggerSignal(
                    key=addr,
                    addr=addr,
                    ledger="v2_task_c48_offdenom.tsv",
                    trigger=";".join(trigs),
                    triage_cls=tcls,
                    symbol=r["concrete_symbol"].strip(),
                    is_game_behavior_gap=True,
                    is_na_surface=na_surf,
                    evidence_grade=r["evidence_grade"].strip(),
                )
            )

    # 5. v2_task_d12_calls.tsv
    _, rows_d12 = read_tsv(fixtures_dir / "v2_task_d12_calls.tsv")
    counts["v2_task_d12_calls.tsv"] = len(rows_d12)
    for r in rows_d12:
        cls_v = r["cls"].strip()
        attr = r["attributed"].strip()
        sym = r["concrete_symbol"].strip()
        if cls_v == "real-missing" or attr == "independent-game-method":
            addr = norm_addr(r["addr"])
            standalone_2060_methods[sym] = (addr, "v2_task_d12_calls.tsv")
            add_sig(
                TriggerSignal(
                    key=addr,
                    addr=addr,
                    ledger="v2_task_d12_calls.tsv",
                    trigger=f"cls={cls_v};attributed={attr}",
                    triage_cls=cls_v,
                    symbol=sym,
                    is_game_behavior_gap=True,
                    is_na_surface=is_na_class(cls_v),
                    evidence_grade=r["evidence_grade"].strip(),
                )
            )

    # 6. v2_task_d34_calls_lea.tsv
    _, rows_d34 = read_tsv(fixtures_dir / "v2_task_d34_calls_lea.tsv")
    counts["v2_task_d34_calls_lea.tsv"] = len(rows_d34)
    for r in rows_d34:
        cls_v = r["proposed_cls"].strip()
        sp = r["src_parity"].strip()
        sym = r["concrete_symbol"].strip().strip('"').replace('""', '"')
        sp_is_gap = bool(sp) and not (sp.startswith("n/a") or sp.startswith("parity-ok"))
        if cls_v == "real-missing" or sp_is_gap:
            addr = norm_addr(r["addr"])
            standalone_2060_methods[sym] = (addr, "v2_task_d34_calls_lea.tsv")
            add_sig(
                TriggerSignal(
                    key=addr,
                    addr=addr,
                    ledger="v2_task_d34_calls_lea.tsv",
                    trigger=f"proposed_cls={cls_v};src_parity={sp}",
                    triage_cls=cls_v,
                    symbol=sym,
                    is_game_behavior_gap=True,
                    is_na_surface=is_na_class(cls_v),
                    evidence_grade=r["evidence_grade"].strip(),
                )
            )

    # 7 & 8. v2_task_e13_short.tsv & v2_task_e2_short.tsv
    for ename in ("v2_task_e13_short.tsv", "v2_task_e2_short.tsv"):
        _, erows = read_tsv(fixtures_dir / ename)
        counts[ename] = len(erows)
        for r in erows:
            cls_v = r["proposed_cls"].strip()
            if cls_v == "real-missing":
                addr = norm_addr(r["addr"])
                add_sig(
                    TriggerSignal(
                        key=addr,
                        addr=addr,
                        ledger=ename,
                        trigger="proposed_cls=real-missing",
                        triage_cls=cls_v,
                        symbol=r["concrete_symbol"].strip(),
                        is_game_behavior_gap=True,
                        is_na_surface=False,
                        evidence_grade=r["evidence_grade"].strip(),
                    )
                )

    # 9. v2_task_f_c5missed.tsv
    _, rows_f = read_tsv(fixtures_dir / "v2_task_f_c5missed.tsv")
    counts["v2_task_f_c5missed.tsv"] = len(rows_f)
    f_resolved_addrs: Set[str] = set()
    for r in rows_f:
        addr = norm_addr(r["fde_start"])
        f_resolved_addrs.add(addr)
        hms = r["has_missing_src_behavior"].strip().lower()
        if hms != "false":
            ik = r["identity_kind"].strip()
            na_surf = not (ik.startswith("game_") or ik.startswith("game-"))
            add_sig(
                TriggerSignal(
                    key=addr,
                    addr=addr,
                    ledger="v2_task_f_c5missed.tsv",
                    trigger=f"has_missing_src_behavior={hms}",
                    triage_cls="off-denom:na:std-mono" if na_surf else "off-denom:real-missing",
                    symbol=r["concrete_symbol"].strip(),
                    is_game_behavior_gap=True,
                    is_na_surface=na_surf,
                    evidence_grade=r["evidence_grade"].strip(),
                )
            )

    # 10 & 11. v2_task_g13_preclass.tsv & v2_task_g46_preclass.tsv
    for gname in ("v2_task_g13_preclass.tsv", "v2_task_g46_preclass.tsv"):
        _, grows = read_tsv(fixtures_dir / gname)
        counts[gname] = len(grows)
        for r in grows:
            cls_v = r["proposed_cls"].strip()
            if cls_v == "real-missing":
                addr = norm_addr(r["addr"])
                add_sig(
                    TriggerSignal(
                        key=addr,
                        addr=addr,
                        ledger=gname,
                        trigger="proposed_cls=real-missing",
                        triage_cls=cls_v,
                        symbol=r.get("concrete_symbol", r.get("preclass_family", "")).strip(),
                        is_game_behavior_gap=True,
                        is_na_surface=False,
                        evidence_grade=r["evidence_grade"].strip(),
                    )
                )

    # 12. v2_task_h_missing_fdes.tsv (cross-checked against v2_task_f_c5missed.tsv!)
    _, rows_h = read_tsv(fixtures_dir / "v2_task_h_missing_fdes.tsv")
    counts["v2_task_h_missing_fdes.tsv"] = len(rows_h)
    counts["v2_task_h_game_connected_unresolved"] = sum(
        1
        for r in rows_h
        if r["game_connected"] == "true"
        and r["verdict"] == "preclass"
        and norm_addr(r["fde_start"]) not in f_resolved_addrs
    )
    counts["v2_task_h_stale_preclass_resolved_by_f"] = sum(
        1
        for r in rows_h
        if r["game_connected"] == "true"
        and r["verdict"] == "preclass"
        and norm_addr(r["fde_start"]) in f_resolved_addrs
    )
    for r in rows_h:
        if r["verdict"].strip() == "real-missing":
            addr = norm_addr(r["fde_start"])
            add_sig(
                TriggerSignal(
                    key=addr,
                    addr=addr,
                    ledger="v2_task_h_missing_fdes.tsv",
                    trigger="verdict=real-missing",
                    triage_cls="off-denom:real-missing",
                    symbol=r["evidence_note"].strip()[:80],
                    is_game_behavior_gap=True,
                    is_na_surface=False,
                    evidence_grade=r["evidence_tier"].strip(),
                )
            )

    # 13. global_triage.tsv
    _, rows_gt = read_tsv(fixtures_dir / "global_triage.tsv")
    counts["global_triage.tsv"] = len(rows_gt)
    for r in rows_gt:
        if r["cls"].strip() == "real-missing":
            addr = norm_addr(r["addr"])
            add_sig(
                TriggerSignal(
                    key=addr,
                    addr=addr,
                    ledger="global_triage.tsv",
                    trigger=f"cls=real-missing;layer={r['layer'].strip()}",
                    triage_cls="real-missing",
                    symbol=r["name"].strip(),
                    is_game_behavior_gap=(r["layer"].strip() != "L4-prop"),
                    is_na_surface=False,
                )
            )

    # 14. cross_platform_helpers.tsv
    _, rows_cph = read_tsv(fixtures_dir / "cross_platform_helpers.tsv")
    counts["cross_platform_helpers.tsv"] = len(rows_cph)
    counts["cross_platform_inferred_inlined_client"] = 0
    for r in rows_cph:
        mod = r["module"].strip()
        own = r["owner"].strip()
        meth = r["method"].strip()
        full_sym = f"graphwarrust::{mod}::{own}::{meth}"
        short_sym = f"{mod}::{own}::{meth}"
        ce = r["target_2060_counter_evidence"].strip()
        cls_v = r["classification"].strip()
        rstat = r["rebuild_status"].strip()

        # Cross-ledger contradiction: marked historical/removed yet proved standalone in 2.0.60!
        if cls_v == "historical-standalone" and full_sym in standalone_2060_methods:
            addr, orig_ledger = standalone_2060_methods[full_sym]
            add_sig(
                TriggerSignal(
                    key=addr,
                    addr=addr,
                    ledger="cross_platform_helpers.tsv",
                    trigger=f"cross_ledger_contradiction=cross_platform_helpers.tsv:{short_sym}",
                    triage_cls="real-missing",
                    symbol=full_sym,
                    is_game_behavior_gap=True,
                    is_na_surface=False,
                    evidence_grade=r["evidence_grade"].strip(),
                )
            )
        # Active 2.0.60/inlined helper marked missing/removed/unrecognized in rebuild_status
        elif (
            cls_v in ("target-2.0.60-standalone", "target-2.0.60-confirmed-inline", "inferred-still-present-inlined")
            and rstat != "kept-wired"
        ) or rstat not in ("kept-wired", "removed-historical-or-unused"):
            add_sig(
                TriggerSignal(
                    key=f"non-linux:{full_sym}",
                    addr="—",
                    ledger="cross_platform_helpers.tsv",
                    trigger=f"classification={cls_v};rebuild_status={rstat}",
                    triage_cls="non-linux",
                    symbol=full_sym,
                    is_game_behavior_gap=True,
                    is_na_surface=False,
                    evidence_grade=r["evidence_grade"].strip(),
                    expected_sub=cls_v,
                )
            )
        # Keep request-server helpers in scope regardless of how the search limit is worded.
        elif (
            (mod, own) == ("server_broker_request_connection", "ServerBrokerRequestConnectionServer")
            or "server-only" in ce.lower()
            or "absent from linux/android/macos 2.0.60 client" in ce.lower()
        ):
            add_sig(
                TriggerSignal(
                    key=f"non-linux:{full_sym}",
                    addr="—",
                    ledger="cross_platform_helpers.tsv",
                    trigger=f"owner={own};classification={cls_v}",
                    triage_cls="non-linux",
                    symbol=full_sym,
                    is_game_behavior_gap=False,
                    is_na_surface=False,
                    evidence_grade=r["evidence_grade"].strip(),
                    expected_sub=cls_v,
                )
            )
        elif cls_v == "inferred-still-present-inlined" and rstat == "kept-wired":
            counts["cross_platform_inferred_inlined_client"] += 1

    # 15. v3_task_b1_43c3c0.tsv (reclassification closure of SG-06 0x43c3c0)
    b1_path = fixtures_dir / "v3_task_b1_43c3c0.tsv"
    if b1_path.is_file():
        _, rows_b1 = read_tsv(b1_path)
        counts["v3_task_b1_43c3c0.tsv"] = len(rows_b1)
        for r in rows_b1:
            if r["verdict"].strip() == "reclassify":
                addr = norm_addr(r["addr"])
                pcls = r["proposed_cls"].strip()
                psub = r["proposed_sub"].strip()
                add_sig(
                    TriggerSignal(
                        key=addr,
                        addr=addr,
                        ledger="v3_task_b1_43c3c0.tsv",
                        trigger=f"verdict=reclassify;proposed_cls={pcls};proposed_sub={psub}",
                        triage_cls=pcls,
                        symbol=r["concrete_symbol"].strip(),
                        is_game_behavior_gap=False,
                        is_na_surface=False,
                        evidence_grade=r["evidence_grade"].strip(),
                    )
                )

    # 16-28. Remaining Campaign v3 ledgers (11 in-denom + 2 off-denom F1/F2): guard against any new src_gap / real-missing
    v3_other_specs = (
        ("v3_task_c134_splits_sort_gu.tsv", "addr", False),
        ("v3_task_c2_reexposed.tsv", "addr", False),
        ("v3_task_d_short14.tsv", "addr", False),
        ("v3_task_e_openh264.tsv", "addr", False),
        ("v3_task_e_cppabi.tsv", "addr", False),
        ("v3_task_e_ruststd.tsv", "addr", False),
        ("v3_task_e_gdext.tsv", "addr", False),
        ("v3_task_e_net.tsv", "addr", False),
        ("v3_task_e_ring.tsv", "addr", False),
        ("v3_task_e_clap_regex.tsv", "addr", False),
        ("v3_task_e_other.tsv", "addr", False),
        ("v3_task_f1_hrest_2hop.tsv", "fde_start", True),
        ("v3_task_f2_hrest_rest.tsv", "fde_start", True),
    )
    for v3_name, addr_col, is_off in v3_other_specs:
        v3_path = fixtures_dir / v3_name
        if not v3_path.is_file():
            continue
        _, v3_rows = read_tsv(v3_path)
        counts[v3_name] = len(v3_rows)
        for r in v3_rows:
            gap_v = r.get("src_gap", "").strip()
            pcls = r.get("proposed_cls", "").strip()
            verdict_v = r.get("verdict", "").strip()
            is_gap = bool(gap_v) and gap_v.lower() not in BENIGN_NONE and not (
                verdict_v == "unknown" and gap_v == "needs_xplat_anchor_or_rodata_literal"
            )
            if is_gap or pcls == "real-missing":
                addr = norm_addr(r[addr_col])
                tcls = f"off-denom:{pcls or 'na:other'}" if is_off else (pcls or "na:other")
                trig = f"src_gap={gap_v}" if is_gap else "proposed_cls=real-missing"
                add_sig(
                    TriggerSignal(
                        key=addr,
                        addr=addr,
                        ledger=v3_name,
                        trigger=trig,
                        triage_cls=tcls,
                        symbol=r.get("concrete_symbol", r.get("crate_family", "")).strip(),
                        is_game_behavior_gap=True,
                        is_na_surface=is_na_class(tcls),
                        evidence_grade=r.get("evidence_grade", r.get("evidence_tier", "观测")).strip(),
                    )
                )

    for ledger in SCANNED_LEDGERS:
        require(counts.get(ledger, 0) > 0, f"missing or empty ledger: {ledger}")
    return signals, counts


def rust_code(text: str) -> str:
    """Keep the player feature token while masking literals and nested comments."""
    from extract_annotations import lex_rust_comments

    text = re.sub(r'\bfeature\s*=\s*"player-build"', 'feature=PLAYER_BUILD', text)
    return "\n".join(lex_rust_comments(text)[0])


def verify_backend_drop_source(text: str) -> None:
    """Require the two shutdown paths even with the diagnostics guard compiled out."""
    code = rust_code(text)
    matches = list(re.finditer(
        r"(?ms)^[ \t]*((?:#\s*\[[^\]]+\]\s*)*)impl\s+Drop\s+for\s+GraphwarBackend\s*\{(.*?)^\}",
        code,
    ))
    require(len(matches) == 1 and "cfg" not in matches[0][1], "SG-01: backend Drop missing or gated")
    # stop_client() would clear the client before the server thread joins.
    body = "".join(matches[0][2].split())
    shutdown = re.fullmatch(
        r"fndrop\(&mutself\)\{"
        r"#\[cfg\(not\(feature=PLAYER_BUILD\)\)\]"
        r"let_diagnostics=self\.diagnostics_cleanup\(\);"
        r"ifletSome\((\w+)\)=&self\.client\{\1\.disconnect\(\);\}"
        r"ifletSome\((\w+)\)=(?:self\.server\.as_mut\(\)|&mutself\.server)\{\2\.stop\(\);\}\}",
        body,
    )
    require(shutdown is not None, "SG-01: only gate diagnostics, then disconnect and stop without clearing slots")



def verify_server_source(server: str, connection: str, backend: str) -> None:
    """Check the live call chain of SG-05 separately from the historical B5 findings."""
    def impl_body(code: str, signature: str) -> str:
        blocks = [m[2] for m in re.finditer(r"(?ms)^((?:#\s*\[[^\]]+\]\s*)*impl\b[^{]*)\{(.*?)^\}", code)
                  if "".join(m[1].split()) == signature]
        require(len(blocks) == 1, f"SG-05: missing or ambiguous {signature}")
        return blocks[0]

    def body(code: str, name: str, signature: Optional[str] = None) -> str:
        matches = list(re.finditer(
            rf"(?ms)^([ \t]*)((?:#\s*\[[^\]]+\]\s*)*(?:pub(?:\(crate\))?\s+)?fn\s+{name}\b[^{{]*)\{{(.*?)^\1\}}",
            code,
        ))
        require(len(matches) == 1, f"SG-05: missing or ambiguous {name}")
        if signature is not None:
            declaration = "".join(matches[0][2].split())
            declaration = declaration.removeprefix("#[inline(always)]").removeprefix(
                "#[cfg_attr(feature=PLAYER_BUILD,inline(always))]")
            require(declaration == signature, f"SG-05: wrong signature or cfg for {name}")
        return "".join(matches[0][3].split())

    def ordered(code: str, *operations: str) -> None:
        offset = 0
        for op in operations:
            pos = code.find(op, offset)
            require(pos >= 0, f"SG-05: missing or reordered {op}")
            offset = pos + len(op)

    server_code, connection_code = rust_code(server), rust_code(connection)
    start = body(server_code, "start_on")
    ordered(start, "self.to_server=Some(to_server);", "self.from_server=Some(from_server);",
            "self.port_rx=Some(port_rx);", "self.cached_port=None;", "self.room_info.clone()",
            ".spawn(", "self.thread=Some(handle);")
    require("game_server_thread(channels)" in body(server_code, "start"), "SG-05: worker unwired")
    # The player uses the same concrete type in both modules. Research must
    # carry the injected listener through every TypeId lookup, including the closure.
    player = "#[cfg(feature=PLAYER_BUILD)]"
    research = "#[cfg(not(feature=PLAYER_BUILD))]"
    listener = f"<{research}L:ServerListener>"
    probe = f"{research}mutprobe:Option<&mutWorkerProbe<'_>>,"
    for code in (server_code, connection_code):
        aliases = re.findall(r"(?ms)^((?:#\s*\[[^\]]+\]\s*)*type\s+L\b[^;]*;)", code)
        require(["".join(alias.split()) for alias in aliases] == [player + "typeL=TcpListener;"],
                "SG-05: player listener")
    data = impl_body(server_code, "implGameServerData")
    handler = impl_body(connection_code, f"impl{listener}GraphwarServerConnectionHandler<L>")
    for name in ("new", "get_client_id"):
        require(len(re.findall(rf"\bfn\s+{name}\b", connection_code)) == 1,
                f"SG-05: missing or ambiguous connection {name}")
    ordered("".join(connection_code.split()), "pubstructGraphwarServerConnectionHandler<L:ServerListener=TcpListener>{",
            "pubtcp_listener:L,"
            f"{player}pubconnections:HashMap<u32,ConnectionInfo>,"
            f"{research}pubconnections:HashMap<u32,ConnectionInfo<L::Stream>>,",
            "pubstructConnectionInfo<S=TcpStream>{")
    thread = body(server_code, "game_server_thread", "pubfngame_server_thread(channels:ServerThreadChannels)")
    require(thread == f"{player}run_server(channels);"
                      f"{research}run_server(channels,|addr|TcpListener::bind(addr),None);",
            "SG-05: wrong worker dispatch")
    worker = body(server_code, "run_server",
                  f"pub(crate)fnrun_server{listener}(channels:ServerThreadChannels,"
                  f"{research}bind:implFnOnce(&str)->std::io::Result<L>,{probe})")
    ordered(worker, "letmutgame_server_data=GameServerData::new(",
            "letresult=game_server_data.assemble("
            f"{player}channels.requested_port,{research}||matchchannels.requested_port{{"
            'Some(port)=>bind(&format!("")),None=>bind(default_addr),},channels.check_single_connection,)',
            "matchresult{", "Ok(_local_addr)=>{",
            "game_server_data.modules.borrow().get_module::<GraphwarServerConnectionHandler<L>>().unwrap().borrow().local_port",
            "channels.port_tx.send(Ok(port))",
            f"game_server_data.run::<L>(channels.inbound,channels.outbound,{research}probe,);",
            "Err(error)=>{letdata=game_server_data;",
            "drop((data.modules,data.event_handler,data.event_queue,data.state,data.room_info));",
            "channels.port_tx.send(Err(error))", "drop(channels.outbound);drop(channels.inbound);")
    # On success the loop owns both channel halves. Arguments are dropped
    # in reverse order before returning to the owner of the room and port.
    run = body(data, "run", "fnrun<L:ServerListener>(&mutself,inbound:mpsc::Receiver<RxTxData>,"
               f"_outbound:mpsc::Sender<RxTxData>,{probe})")
    commands = body(data, "process_commands",
                    f"fnprocess_commands{listener}(&mutself,inbound:&mpsc::Receiver<RxTxData>,{probe})")
    tick = body(data, "dispatch_tick", "fndispatch_tick<L:ServerListener>(&mutself,"
                f"{research}probe:Option<&mutWorkerProbe<'_>>)")
    ordered(run, "whileself.running{",
            "iftick_handler.borrow_mut().should_tick(){"
            f"tick_handler.borrow_mut().tick();self.dispatch_tick::<L>({research}probe.as_deref_mut());"
            "}else{"
            f"{player}self.process_commands(&inbound);"
            f"{research}self.process_commands::<L>(&inbound,probe.as_deref_mut());"
            f"{research}letsleep=WorkerProbe::prepare_wait(probe.as_deref_mut(),&tick_handler);"
            "ifletSome(t)=tick_handler.borrow_mut().get_time_to_tick(){sleep(t);}}",
            "room_log!(SERVER_STOP_LOG_MSG.to_owned());",
            "game_state_manager.borrow_mut().remove_all_players();", "self.event_handler.process_events();")
    require(run.count("self.process_commands") == 2, "SG-05: expected one command drain per build")
    lookup = "modules.borrow().get_module::<GraphwarServerConnectionHandler<L>>().unwrap();"
    ordered(commands, "loop{matchinbound.try_recv(){Ok(RxTxData(command))=>{",
            "matchcommand.as_str(){SERVER_STOP_CMD=>self.running=false,",
            "sifs.starts_with(SERVER_LEVEL_PREFIX)=>{"
            f"letserver_connection_handler=self.{lookup}"
            "letclient_id=server_connection_handler.borrow().get_client_id();"
            "ifletSome(id)=client_id{_started=GraphwarLevelManager::setup_level(&command,id,"
            "&self.modules,&self.event_queue,&mutself.event_handler);}}",
            "sifs.starts_with(SERVER_NAME_PREFIX)", "s.strip_prefix(SERVER_NAME_PREFIX).unwrap()",
            "self.default_name=name.to_owned();", "set_name(name.to_owned());",
            "SERVER_RESET_MODES_CMD", "Err(_)=>break,")
    ordered(tick, "self.event_handler.process_events();", "current_tick()",
            "current_tick%SERVER_PERIODIC_TICK_MODULO==0", "if!periodic{return;}",
            "get_num_players()", "ifplayer_count==0{return;}",
            f"letserver_connection_handler=self.{lookup}letconnections=server_connection_handler.borrow();",
            "game_state_manager.borrow()")
    require((run + commands + tick).count("self.running=") == 1 and
            commands.count(".try_recv()") == 1 and commands.count("break") == 1 and
            "return" not in commands and "drop(inbound)" not in run and "drop(_outbound)" not in run,
            "SG-05: a receive error ends only the drain, stop drains before shutdown")
    ordered(body(data, "new"), "GraphwarEventQueue::new()", "GraphwarEventHandler::new(",
            "GraphwarModuleContainer::new()")
    assemble = body(data, "assemble", f"pubfnassemble{listener}(&mutself,{player}bind:Option<u16>,"
                    f"{research}bind:implFnOnce()->std::io::Result<L>,"
                    "check_single_connection:bool,)->Result<BoundAddress,String>")
    ordered(assemble,
            "letlisten=|handler|{letserver=GraphwarServerConnectionHandler::<L>::new("
            "handler,queue.clone(),Rc::downgrade(modules),bind,check_single_connection,)"
            ".map_err(|error|error.to_string())?;"
            f"{player}letserver=(server,());Ok::<_,String>(server)",
            "GraphwarTickHandler::new(", "GraphwarBanList::new()",
            "modules.borrow_mut().add_module({let(server,addr)=listen(handler)?;local_addr=addr;server})",
            "GraphwarRankManager::new(handler,queue.clone(),Rc::downgrade(modules)));"
            f"{player}self.subscribe_to_room_info_updates();"
            f"{research}self.subscribe_to_room_info_updates::<L>();Ok(local_addr)")
    require(assemble.count("self.subscribe_to_room_info_updates") == 2,
            "SG-05: expected one room subscription per build")
    subscribe = body(data, "subscribe_to_room_info_updates",
                     f"fnsubscribe_to_room_info_updates{listener}(&mutself)")
    ordered(subscribe, "letmodules=self.modules.clone();", "letupdate=Box::new(move|_:&GraphwarEvent|{",
            f"letserver_connection_handler={lookup}letserver_port=server_connection_handler.borrow().local_port;",
            'room_info.address=SocketAddr::new("".parse().unwrap(),server_port);',
            "fornameinROOM_INFO_UPDATE_EVENTS{self.event_handler.subscribe_to_event(name,update.clone());}")
    for path in (worker, subscribe, tick, commands):
        require(path.count("get_module::<GraphwarServerConnectionHandler") == 1,
                "SG-05: duplicate listener lookup")
    ctor = body(handler, "new",
                "pubfnnew(handler:&mutGraphwarEventHandler,event_queue:Rc<RefCell<GraphwarEventQueue>>,"
                "modules:Weak<RefCell<GraphwarModuleContainer>>,"
                f"{player}requested_port:Option<u16>,{research}bind:implFnOnce()->io::Result<L>,"
                "check_single_connection:bool,)->io::Result<BoundServer<Self>>")
    require(body(handler, "get_client_id", "pubfnget_client_id(&self)->Option<u32>") ==
            "self.connections.keys().next().copied()", "SG-05: expected first connection in map order")
    ordered(ctor,
            f"{player}lettcp_listener=matchrequested_port{{"
            'Some(port)=>L::bind("".to_owned()+&port.to_string()),'
            "None=>L::bind(crate::graphwar_game_server::SERVER_DEFAULT_BIND_ADDR),}?;"
            f"{research}lettcp_listener=bind()?;",
            "letlistening_address=tcp_listener.local_addr().unwrap()", "Rc::new_cyclic(",
            "connections:HashMap::new()", "last_received:HashMap::new()", ".set_nonblocking(true)",
            f"{research}letconnection_handler=(connection_handler,listening_address);",
            "Ok(connection_handler)")
    require(".map_err(" not in ctor and ctor.count("L::bind(") == 2,
            "SG-05: return the bind error intact to the room worker")
    require((worker + ctor).count(".local_addr()") == 1, "SG-05: expected one listener address read")
    # Construct all four owned messages after taking the timestamp.
    template = ('macro_rules!room_log{($message:expr)=>{'
                'println!(concat!("",line!(),""),Utc::now(),$message)};}')
    require("".join(server_code.split()).count(template) == 1,
            "SG-05: room_log must timestamp before evaluating the message on stdout")
    # The macro emits line!() at its caller. Keep both the real call
    # location and the literal text, which rust_code masks by design.
    from extract_annotations import lex_rust_comments
    _, connection_text, *_ = lex_rust_comments(connection)
    require(sum('L::bind("[::]:".to_owned() + &port.to_string())' in line
                for line in connection_text) == 1, "SG-05: wrong explicit bind address")
    lines, display, *_ = lex_rust_comments(server)
    require(sum('SERVER_DEFAULT_BIND_ADDR: &str = "[::]:0";' in line
                for line in display) == 1, "SG-05: wrong default bind address")
    require(len(lines) >= 336 and
            "".join(lines[335].split()) == "room_log!(SERVER_STOP_LOG_MSG.to_owned());",
            "SG-05: shutdown log must originate on line 336")
    formats = [display[i] for i, line in enumerate(lines) if "println!(concat!(" in "".join(line.split())]
    require(len(formats) == 1 and
            'concat!("[{}] src/graphwar_game_server.rs:", line!(), " - {}")' in formats[0],
            "SG-05: wrong room log format")
    starts = [i for i, line in enumerate(lines) if "pubconstSERVER_STOP_LOG_MSG:" in "".join(line.split())]
    require(len(starts) == 1, "SG-05: missing or ambiguous shutdown message")
    message = " ".join(display[starts[0]:starts[0] + 2])
    require(re.search(r'pub const SERVER_STOP_LOG_MSG: &str\s*=\s*'
                      r'"Game server thread stopping normally \(self\.running set to false\)\.";', message) is not None,
            "SG-05: wrong shutdown message")
    port = body(server_code, "get_server_port")
    stop = body(server_code, "stop")
    ordered(port, "self.cached_port.is_none()", "self.port_rx.take()?", "rx.recv()",
            "Ok(Ok(port))=>self.cached_port=Some(port)",
            'Ok(Err(err))=>room_log!(format!(""))', "Err(_)=>room_log!(SERVER_THREAD_DIED.to_owned())")
    ordered(stop, "thread.join()", "room_log!(SERVER_JOIN_FAILED_MSG.to_owned())")
    require(port.count("room_log!(") == 2 and stop.count("room_log!(") == 1 and
            "println!(" not in port + stop and "Utc::now()" not in port + stop,
            "SG-05: unexpected duplicate room logs or timestamp")
    require(run.count("room_log!(") == 1 and "println!(" not in run and "Utc::now()" not in run,
            "SG-05: duplicate stop log or timestamp")
    local = body(rust_code(backend), "start_client_to_local_server")
    require(local.count("println!(") == 1 and "eprintln!(" not in local and
            local.count("Utc::now()") == 1, "SG-05: missing UTC stdout in start_client_to_local_server")


def verify_effect_clear_source(drawer: str, plane: str) -> None:
    """Only the live nodes may satisfy the SG-02 method and caller checks."""
    def clear_body(text: str, owner: str) -> str:
        code = rust_code(text)
        blocks = re.finditer(
            rf"(?ms)^([ \t]*)impl\s+{owner}\s*\{{(.*?)^\1\}}", code,
        )
        methods = [
            method[1]
            for block in blocks
            for method in re.finditer(
                r"(?:^|\})pub(?:\(crate\))?fnclear_state\(&mutself\)\{([^{}]*)\}",
                "".join(block[2].split()),
            )
        ]
        require(len(methods) == 1, f"SG-02: expected a single unconditional {owner}::clear_state")
        return methods[0]

    require("typeGroups=HashMap<u32,EffectData>;" in "".join(rust_code(drawer).split()),
            "SG-02: expected a map of particle groups")
    require(clear_body(drawer, "EffectDrawer") == "self.groups=Groups::new();",
            "SG-02: replace the active groups map and leave pending effects intact")
    before = "self.update_entities();"
    call = "self.effect_drawer.bind_mut().clear_state();"
    after = "self.function_drawer.clear_functions();"
    body = clear_body(plane, "GraphwarPlane")
    require(body.startswith(before + call + after) and body.count("self.effect_drawer") == 1,
            "SG-02: expected one call between entity and function resets")


def verify_live_source_reality(
    repo_root: Path,
    fixtures_dir: Path,
    reg_by_id: Dict[str, Dict[str, str]],
) -> None:
    """Verify open-src-fix gaps still exist in live src/ and closed items are genuinely closed."""
    src_dir = repo_root / "src"

    def check_exists(rel_list: str, gid: str) -> None:
        for rel in rel_list.split(";"):
            rel = rel.strip()
            require(
                (repo_root / rel).is_file(),
                f"{gid}: target file does not exist: {rel}",
            )

    for gid, row in reg_by_id.items():
        check_exists(row["target_src_file"], gid)

    # Live src/*.rs checks for SG-01..SG-05 in BOTH directions:
    # - open-src-fix must match current unfixed reality (alerts immediately on any partial fix)
    # - closed-* MUST prove every sub-gap is genuinely fixed in live src/*.rs (blocks silent closure!)
    if "SG-01" in reg_by_id:
        require(reg_by_id["SG-01"]["status"] == "closed-after-v3",
                "SG-01: preserve original v2 trigger and record post-v3 closure")
        verify_backend_drop_source((src_dir / "graphwar_backend.rs").read_text(encoding="utf-8"))

    if "SG-02" in reg_by_id:
        row = reg_by_id["SG-02"]
        require(row["status"] == "closed-after-v3" and row["triage_cls"] == "implemented",
                "SG-02: record the post-v3 implementation and retain the v2 trigger")
        verify_effect_clear_source(
            (src_dir / "effect_drawer.rs").read_text(encoding="utf-8"),
            (src_dir / "graphwar_plane.rs").read_text(encoding="utf-8"),
        )

    if "SG-03" in reg_by_id:
        import signal_source

        row = reg_by_id["SG-03"]
        require((row["status"], row["triage_cls"], row["triage_sub"], row["source_boundary_recovered"],
                 row["behavior_aligned"], row["prod_callchain_wired"]) ==
                ("open-src-fix", "implemented", "entry:no-loc", "true", "partial", "true"),
                "SG-03: preserve the deferred capture difference and the implemented entry")
        try:
            signal_source.verify(repo_root)
        except (ValueError, OSError) as exc:
            raise GapAuditError(f"SG-03: invalid Linux signal path: {exc}") from exc

    if "SG-04" in reg_by_id:
        import crash_source

        row = reg_by_id["SG-04"]
        require((row["status"], row["triage_cls"], row["triage_sub"], row["source_boundary_recovered"],
                 row["behavior_aligned"], row["prod_callchain_wired"]) ==
                ("open-src-fix", "implemented", "closure:recovered", "true", "partial", "true"),
                "SG-04: retain the opt-in and thread lifetime differences")
        try:
            crash_source.verify(repo_root)
        except (ValueError, OSError) as exc:
            raise GapAuditError(f"SG-04: invalid startup report path: {exc}") from exc

    if "SG-05" in reg_by_id:
        row = reg_by_id["SG-05"]
        require(row["status"] == "closed-after-v3" and row["na_suppress_guard"] == "true",
                "SG-05: retain the v2 wrapper finding and record a post-v3 fix")
        verify_server_source(*(
            (src_dir / name).read_text(encoding="utf-8") for name in
            ("graphwar_game_server.rs", "graphwar_server_connection_handler.rs", "graphwar_backend.rs")
        ))

    # Closed items must genuinely be closed in global_triage.tsv & CONFLICTS.md
    _, gt_rows = read_tsv(fixtures_dir / "global_triage.tsv")
    gt_by_addr = {norm_addr(r["addr"]): r for r in gt_rows}
    if "SG-06" in reg_by_id:
        st06 = reg_by_id["SG-06"]["status"]
        gt_06 = gt_by_addr.get("0x43c3c0")
        if st06 == "open-ledger-fix":
            require(
                gt_06 is not None and gt_06["cls"] == "real-missing" and gt_06["layer"] == "L4-prop",
                "SG-06 (0x43c3c0): global_triage.tsv changed from real-missing/L4-prop -- update v3_source_gaps.tsv!",
            )
        else:
            require(
                gt_06 is not None and gt_06["cls"] != "real-missing" and gt_06["layer"] != "L4-prop",
                f"SG-06 (0x43c3c0): status={st06} yet global_triage.tsv is still {gt_06}",
            )
    for gid, expected_cls in (("SG-07", "na:std-mono"), ("SG-08", "na:std-mono")):
        row = reg_by_id.get(gid)
        if row and row["status"] == "closed-in-3b9e203c":
            addr = norm_addr(row["addr"])
            gt_row = gt_by_addr.get(addr)
            require(
                gt_row is not None and gt_row["cls"] == expected_cls,
                f"{gid} ({addr}): expected global_triage cls={expected_cls}, got {gt_row}",
            )
    conflicts_md = repo_root / "re" / "docs" / "CONFLICTS.md"
    if reg_by_id.get("SG-08", {}).get("status") == "closed-in-3b9e203c" and conflicts_md.is_file():
        ctext = conflicts_md.read_text(encoding="utf-8")
        require(
            "**C-08（已关闭" in ctext and "202/202" in ctext,
            "SG-08: CONFLICTS.md C-08 is not marked closed 202/202",
        )


def check_self_no_assert() -> None:
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"), filename=str(__file__))
    bad = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Assert)]
    require(not bad, f"{Path(__file__).name}: forbidden ast.Assert at lines {bad}")


def validate_registry(
    fixtures_dir: Path = DEFAULT_FIXTURES,
    registry_path: Path = DEFAULT_REGISTRY,
    repo_root: Path = REPO_ROOT,
    check_live_src: bool = True,
) -> Tuple[List[Dict[str, str]], Dict[str, List[TriggerSignal]], Dict[str, int]]:
    """Run all 7 verification invariants on the Source-Gap Registry."""
    check_self_no_assert()
    hdr, reg_rows = read_tsv(registry_path)
    require(
        tuple(hdr) == EXPECTED_COLS,
        f"header mismatch in {registry_path.name}: got {hdr}",
    )
    require(len(reg_rows) > 0, "v3_source_gaps.tsv must not be empty")

    # I1: Per-row schema, enum, and 5-axis validation
    seen_ids: Set[str] = set()
    reg_by_key: Dict[str, Dict[str, str]] = {}
    reg_by_id: Dict[str, Dict[str, str]] = {}
    for row in reg_rows:
        gid = row["gap_id"].strip()
        require(bool(re.match(r"^SG-\d{2,}$", gid)), f"bad gap_id: {gid!r}")
        require(gid not in seen_ids, f"duplicate gap_id: {gid}")
        seen_ids.add(gid)
        reg_by_id[gid] = row

        addr = norm_addr(row["addr"])
        sym = row["concrete_symbol"].strip()
        require(bool(sym), f"{gid}: empty concrete_symbol")
        key = addr if addr != "—" else f"non-linux:{sym}"
        require(key not in reg_by_key, f"duplicate registry key: {key}")
        reg_by_key[key] = row

        require(row["na_suppress_guard"] in VALID_BOOL, f"{gid}: bad na_suppress_guard")
        require(row["gap_kind"] in VALID_KINDS, f"{gid}: bad gap_kind={row['gap_kind']!r}")
        require(row["status"] in VALID_STATUSES, f"{gid}: bad status={row['status']!r}")
        require(row["entry_attributed"] in VALID_BOOL, f"{gid}: bad entry_attributed")
        require(
            row["source_boundary_recovered"] in VALID_TRI,
            f"{gid}: bad source_boundary_recovered",
        )
        require(row["behavior_aligned"] in VALID_TRI, f"{gid}: bad behavior_aligned")
        require(row["prod_callchain_wired"] in VALID_TRI, f"{gid}: bad prod_callchain_wired")
        require(
            row["platform_evidence_scope"] in VALID_SCOPES,
            f"{gid}: bad platform_evidence_scope={row['platform_evidence_scope']!r}",
        )
        require(row["evidence_grade"] in VALID_GRADES, f"{gid}: bad evidence_grade")
        require(bool(row["action_required"].strip()), f"{gid}: empty action_required")

        # I5: 5-axis logical consistency & status <-> gap_kind coherence
        src_axes = (
            row["source_boundary_recovered"],
            row["behavior_aligned"],
            row["prod_callchain_wired"],
        )
        if row["status"] == "open-src-fix":
            require(
                row["gap_kind"].startswith("src-"),
                f"{gid}: status=open-src-fix requires src-* gap_kind, got {row['gap_kind']!r}",
            )
            require(
                any(a != "true" for a in src_axes),
                f"{gid}: status=open-src-fix yet all 3 src axes are true",
            )
        elif row["status"] == "open-ledger-fix":
            require(
                row["gap_kind"].startswith("ledger-"),
                f"{gid}: status=open-ledger-fix requires ledger-* gap_kind, got {row['gap_kind']!r}",
            )
        elif row["status"] == "open-platform-limited":
            require(
                row["gap_kind"] == "partial-platform-only-evidence",
                f"{gid}: status=open-platform-limited requires gap_kind=partial-platform-only-evidence, got {row['gap_kind']!r}",
            )
            require(
                row["platform_evidence_scope"] != "all_5_platforms",
                f"{gid}: status=open-platform-limited cannot have all_5_platforms",
            )
        elif row["status"].startswith("closed"):
            if row["status"] == "closed-after-v3":
                require(row["gap_kind"].startswith("src-"), f"{gid}: preserve original src-* gap_kind")
            require(
                all(a in ("true", "n/a") for a in src_axes),
                f"{gid}: status={row['status']} silently closed while src axes remain unfixed: {src_axes}",
            )
        if row["na_suppress_guard"] == "true":
            require(
                is_na_class(row["triage_cls"]),
                f"{gid}: na_suppress_guard=true requires triage_cls starting with na: or off-denom:na:",
            )

    # I2 & I3 & I4: Scan all declared ledgers and verify exact bijection + anti-NA-suppression
    signals_by_key, counts = scan_all_ledgers(fixtures_dir)

    missing_keys = sorted(set(signals_by_key) - set(reg_by_key))
    require(
        not missing_keys,
        "UNREGISTERED SOURCE/ACCOUNTING GAP(S) DETECTED: "
        + ", ".join(
            f"{k} [{'; '.join(f'{s.ledger}:{s.trigger}' for s in signals_by_key[k])}]"
            for k in missing_keys
        ),
    )

    ghost_keys = sorted(set(reg_by_key) - set(signals_by_key))
    require(
        not ghost_keys,
        f"STALE/GHOST REGISTRY ENTRIES NOT BACKED BY ANY LEDGER SIGNAL: {ghost_keys}",
    )

    # I6: Verify every registry row's triage_cls & triage_sub stays synchronized with live global_triage.tsv
    _, gt_rows = read_tsv(fixtures_dir / "global_triage.tsv")
    gt_by_addr = {norm_addr(r["addr"]): r for r in gt_rows}
    for row in reg_rows:
        gid = row["gap_id"].strip()
        addr = norm_addr(row["addr"])
        tcls = row["triage_cls"].strip()
        tsub = row["triage_sub"].strip()
        if addr == "—":
            continue
        if tcls.startswith("off-denom:"):
            require(
                addr not in gt_by_addr,
                f"{gid} ({addr}): marked {tcls} but address is present in global_triage.tsv",
            )
        else:
            gt_row = gt_by_addr.get(addr)
            require(
                gt_row is not None,
                f"{gid} ({addr}): expected in global_triage.tsv (not marked off-denom:*)",
            )
            require(
                gt_row["cls"].strip() == tcls and gt_row["sub"].strip() == tsub,
                f"{gid} ({addr}): global_triage.tsv drift: registry={tcls}/{tsub} vs live={gt_row['cls']}/{gt_row['sub']}",
            )

    na_guarded_count = 0
    for key, sigs in sorted(signals_by_key.items()):
        row = reg_by_key[key]
        gid = row["gap_id"]

        # Verify every triggered ledger is cited in source_ledger
        reg_ledgers = {x.strip() for x in row["source_ledger"].split(";") if x.strip()}
        sig_ledgers = {s.ledger for s in sigs}
        missing_led = sorted(sig_ledgers - reg_ledgers)
        require(
            not missing_led,
            f"{gid} ({key}): triggered by {missing_led} but missing from source_ledger={row['source_ledger']}",
        )
        extra_led = sorted(reg_ledgers - sig_ledgers)
        require(
            not extra_led,
            f"{gid} ({key}): lists source_ledger {extra_led} that did not trigger",
        )

        # Verify cross-ledger contradictions are explicitly noted in trigger_field
        for s in sigs:
            if "cross_ledger_contradiction=" in s.trigger:
                require(
                    "cross_ledger_contradiction=" in row["trigger_field"],
                    f"{gid} ({key}): cross-ledger contradiction not recorded in trigger_field",
                )

        # Verify trigger_field tokens match live extracted ledger signals (blocks fabrication & omission)
        reg_trig_toks = [t.strip() for t in row["trigger_field"].split(";") if t.strip()]
        all_sig_toks = {t.strip() for s in sigs for t in s.trigger.split(";") if t.strip()}
        primary_sig_toks = {
            t.strip()
            for s in sigs
            if s.ledger != "global_triage.tsv"
            for t in s.trigger.split(";")
            if t.strip()
        } or all_sig_toks
        require(bool(reg_trig_toks), f"{gid} ({key}): empty trigger_field")
        bogus_trigs = sorted(set(reg_trig_toks) - all_sig_toks)
        require(
            not bogus_trigs,
            f"{gid} ({key}): trigger_field drift/fabrication not backed by ledgers: {bogus_trigs}",
        )
        missing_trigs = sorted(primary_sig_toks - set(reg_trig_toks))
        require(
            not missing_trigs,
            f"{gid} ({key}): trigger_field missing live ledger trigger(s): {missing_trigs}",
        )

        # I7: Exact evidence_grade sync (anti-inflation & anti-downgrade), concrete_symbol sync,
        # entry_attributed sync for L4-prop-only items, and non-linux triage_sub sync
        backing_grades = [s.evidence_grade for s in sigs if s.evidence_grade in GRADE_RANK]
        reg_grade = row["evidence_grade"].strip()
        if backing_grades:
            max_rank = max(GRADE_RANK[g] for g in backing_grades)
            require(
                GRADE_RANK[reg_grade] == max_rank,
                f"{gid} ({key}): evidence_grade={reg_grade} drifts from backing ledger grade ceiling {backing_grades}",
            )
        else:
            require(
                reg_grade == "观测",
                f"{gid} ({key}): evidence_grade={reg_grade} must be 观测 when backed only by global_triage.tsv",
            )

        backing_syms = {s.symbol for s in sigs if s.ledger != "global_triage.tsv" and s.symbol}
        if backing_syms:
            require(
                row["concrete_symbol"].strip() in backing_syms,
                f"{gid} ({key}): concrete_symbol drift: registry={row['concrete_symbol']!r} not in {sorted(backing_syms)}",
            )
        else:
            gt_row = gt_by_addr.get(norm_addr(row["addr"]))
            if gt_row is not None and gt_row["layer"].strip() == "L4-prop" and not gt_row["name"].strip():
                require(
                    row["entry_attributed"] == "false",
                    f"{gid} ({key}): unattributed L4-prop row cannot claim entry_attributed=true",
                )
            if norm_addr(row["addr"]) == "0x43c3c0":
                require(
                    "drop_in_place<std::io::error::Error>" in row["concrete_symbol"],
                    f"{gid} ({key}): concrete_symbol drift on 0x43c3c0: {row['concrete_symbol']!r}",
                )

        if row["addr"].strip() in ("", "-", "—"):
            require(
                row["triage_cls"].strip() == "non-linux",
                f"{gid} ({key}): non-linux row must have triage_cls=non-linux",
            )
            exp_subs = {s.expected_sub for s in sigs if s.expected_sub}
            if exp_subs:
                require(
                    row["triage_sub"].strip() in exp_subs,
                    f"{gid} ({key}): non-linux triage_sub drift: registry={row['triage_sub']!r} not in {sorted(exp_subs)}",
                )

        # I3: HARD ANTI-SILENT-CLOSURE & ANTI-NA-SUPPRESSION GATES
        has_behavior_gap = any(s.is_game_behavior_gap for s in sigs)
        if has_behavior_gap:
            require(
                row["status"] == "open-src-fix"
                or (
                    row["status"] == "closed-after-v3"
                    and row["source_boundary_recovered"] == "true"
                    and row["behavior_aligned"] == "true"
                    and row["prod_callchain_wired"] == "true"
                ),
                f"{gid} ({key}): game-behavior gap was silently closed without a post-v3 fix on all src axes!",
            )
        has_na_behavior_gap = any(s.is_na_surface and s.is_game_behavior_gap for s in sigs)
        if has_na_behavior_gap:
            na_guarded_count += 1
            require(
                row["na_suppress_guard"] == "true",
                f"{gid} ({key}): NA-classified row carries game-behavior gap yet na_suppress_guard != true!",
            )
            require(
                is_na_class(row["triage_cls"]),
                f"{gid} ({key}): NA-classified gap must retain na:* / off-denom:na:* triage_cls",
            )

    require(
        na_guarded_count >= 2,
        f"expected >=2 explicit NA-suppression guard rows (0x3b7dd0, 0x438830), got {na_guarded_count}",
    )

    if check_live_src:
        verify_live_source_reality(repo_root, fixtures_dir, reg_by_id)

    return reg_rows, signals_by_key, counts


def print_report(
    reg_rows: Sequence[Dict[str, str]],
    counts: Dict[str, int],
) -> None:
    by_status = collections.Counter(r["status"] for r in reg_rows)
    na_guards = [r for r in reg_rows if r["na_suppress_guard"] == "true"]
    print("=== Campaign v3 Task G3: Unified Source-Gap & Accounting Audit ===")
    print(f"Scanned {len(SCANNED_LEDGERS)} ledgers ({sum(counts[k] for k in SCANNED_LEDGERS):,} total rows):")
    print(f"  Registry items : {len(reg_rows)}")
    for st, cnt in sorted(by_status.items()):
        print(f"    {st:24s}: {cnt}")
    print(
        f"  Anti-NA-suppression guard active on {len(na_guards)} rows: "
        + ", ".join(f"{r['gap_id']}({r['addr']} {r['triage_cls']}/{r['triage_sub']})" for r in na_guards)
    )
    print(
        f"  Open audit backlog (not confirmed src gaps): "
        f"v2_task_h game_connected truly unresolved={counts['v2_task_h_game_connected_unresolved']} "
        f"({counts['v2_task_h_stale_preclass_resolved_by_f']} stale preclass already resolved in v2_task_f_c5missed.tsv), "
        f"cross_platform_helpers inferred-inlined client={counts['cross_platform_inferred_inlined_client']}"
    )
    print("\n| ID | Addr | Triage Cls | NA Guard | Status | Entry | Boundary | Behavior | Prod Wired | Platform Scope | Target |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in reg_rows:
        print(
            f"| {r['gap_id']} | {r['addr']} | {r['triage_cls']}/{r['triage_sub']} | {r['na_suppress_guard']} "
            f"| {r['status']} | {r['entry_attributed']} | {r['source_boundary_recovered']} "
            f"| {r['behavior_aligned']} | {r['prod_callchain_wired']} | {r['platform_evidence_scope']} "
            f"| {r['target_src_file']} |"
        )


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Unified Source-Gap Registry & Checker (Task G3)")
    ap.add_argument("--check", action="store_true", help="Verify all invariants against ledgers & src/")
    ap.add_argument("--report", action="store_true", help="Print unified checklist & 5-axis table")
    ap.add_argument("--fixtures-dir", type=Path, default=DEFAULT_FIXTURES)
    ap.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    ap.add_argument("--skip-live-src", action="store_true", help="Skip live src/*.rs checks (for isolated ledger tests)")
    args = ap.parse_args(argv)

    if not args.check and not args.report:
        args.check = True

    reg_rows, _sigs, counts = validate_registry(
        fixtures_dir=args.fixtures_dir,
        registry_path=args.registry,
        repo_root=args.repo_root,
        check_live_src=not args.skip_live_src,
    )
    if args.report:
        print_report(reg_rows, counts)
    if args.check:
        open_src = sum(1 for r in reg_rows if r["status"] == "open-src-fix")
        open_led = sum(1 for r in reg_rows if r["status"] == "open-ledger-fix")
        open_plat = sum(1 for r in reg_rows if r["status"] == "open-platform-limited")
        closed = sum(1 for r in reg_rows if r["status"].startswith("closed"))
        na_g = sum(1 for r in reg_rows if r["na_suppress_guard"] == "true")
        print(
            f"OK v3_source_gap_audit: {len(reg_rows)} registry items verified across "
            f"{len(SCANNED_LEDGERS)} ledgers (open_src={open_src}, open_ledger={open_led}, "
            f"open_platform_limited={open_plat}, closed={closed}, na_suppress_guard={na_g})"
        )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except GapAuditError as exc:
        print(f"FAIL v3_source_gap_audit: {exc}", file=sys.stderr)
        sys.exit(1)
