#!/usr/bin/env python3
"""Reusable cross-ledger unpropagated-evidence scanner (Campaign v3 Task A4).

Scans repository reverse-engineering verifiers (`re/tools/*.py`), module
annotations (`re/annotations/*.md`), and curated fixture tables
(`re/fixtures/*.tsv`) to find Linux 2.0.60 `.text` addresses that already carry
evidence in other artifacts while `re/fixtures/global_triage.tsv` still leaves
them as `unknown` or heuristic/unverified `real-missing` (such as `L4-prop`).

Important discipline:
- Every emitted row is strictly marked `candidate-only` and MUST undergo
  independent binary adjudication before any promotion into `global_triage.tsv`.
- Non-Linux address columns (`android*`, `arm64*`, `mac*`, `win*`, `2.0.5*`,
  `xplat*`, `cross_platform*`) and inline cross-platform address mentions
  (e.g. `Android 0x...`, `macOS 0x...`) are filtered out to prevent false
  cross-platform address collisions (such as Android `0x3b89a0`).
- The historical missing entry `0x43c3c0` is now classified as drop glue.
  Always simulate its old status and require the actual tool and fixture hits,
  even if the live table has no unresolved addresses.
- Zero `assert` statements (`python -O` safe).

Usage:
    .reference/venv/bin/python -O re/tools/v3_cross_ledger_scan.py --write
    .reference/venv/bin/python -O re/tools/v3_cross_ledger_scan.py --check
"""

from __future__ import annotations

import argparse
import collections
from pathlib import Path
import re
import sys
import tempfile
from typing import Dict, List, Optional, Sequence, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
RE_DIR = REPO_ROOT / "re"
FIXTURES_DIR = RE_DIR / "fixtures"
TOOLS_DIR = RE_DIR / "tools"
ANNOTATIONS_DIR = RE_DIR / "annotations"
DEFAULT_OUT = FIXTURES_DIR / "v3_task_a4_unpropagated.tsv"

POSITIVE_CONTROL_ADDR = 0x43C3C0
POSITIVE_CONTROL_TOOL = "audit194_g4_dropmutex.py"
POSITIVE_CONTROL_FIXTURE = "audit194_g4_dropmutex.tsv"
NEGATIVE_COLLISION_ADDR = 0x3B89A0  # Android GraphwarPlanePosManager::new (Linux is 0x3c6d30)
NEGATIVE_RANGE_END_ADDRS = (0x401190, 0x50ADF0)  # Exclusive FDE end boundaries (0x401160..0x401190, 0x50ad70..0x50adf0)

HEX6_RE = re.compile(r"\b0x([0-9a-fA-F]{6})\b")
XPLAT_BEFORE_RE = re.compile(
    r"(?:android|arm64|aarch64|安卓|macos|darwin|mach-o|windows|win64|win32|dll|2\.0\.5\d|addr\('[^']+','[^']+',\s*0x[0-9a-f]+,\s*)\s*[:=(,\[\"`'` ]{0,4}$",
    re.I,
)

SKIP_V3_PREFIXES = ("v3_task_", "v3_gap_", "v3_source_gaps")

SKIP_TOOLS = frozenset({
    "global_triage.py",
    "check_evidence_ledgers.py",
    "check_status.py",
    "v3_cross_ledger_scan.py",
    "v3_task_a_audit.py",
    "v2_task_e13_short.py",
    "v2_task_e2_short.py",
    "v2_task_g13_preclass.py",
    "v2_task_g46_preclass.py",
    "v2_task_h_missing_fdes.py",
})

SKIP_TSVS = frozenset({
    "global_triage.tsv",
    "global_triage_refresh_diff.tsv",
    "global_triage_sampling.tsv",
    "callgraph_fingerprint.tsv",
    "callgraph_fingerprint_gpu_ctl348.tsv",
    "callgraph_fingerprint_gpu_ctl348_scal05.tsv",
    "callgraph_indirect.tsv",
    "callgraph_roles.tsv",
    "callgraph_roles_control.tsv",
    "hybrid_names.tsv",
    "seq_align.tsv",
    "seq_align_conv93.tsv",
    "v2_task_g13_preclass.tsv",
    "v2_task_g46_preclass.tsv",
    "v2_task_e13_short.tsv",
    "v2_task_e2_short.tsv",
    "v2_task_h_missing_fdes.tsv",
    "v3_task_a2_offdenom_overlap.tsv",
    "v3_task_a3_970_audit.tsv",
    "v3_task_a4_unpropagated.tsv",
    "tag_sites83.tsv",
    "tag_sites91.tsv",
})

NON_LINUX_COL_SUBSTRS = (
    "android", "arm64", "mac", "win", "2.0.5", "xplat", "cross_platform",
    "cpu_top", "gpu_top", "cand_addr", "l轴地址", "安卓",
)
END_BOUNDARY_COLS = frozenset({"end", "fde_end", "fde_hi", "parent_fde_hi", "linux_end"})

PROVED_VERIFIER_PREFIXES = (
    "audit194_", "unknown_b_", "unknown_c_", "v2_task_b", "v2_task_c",
    "v2_task_d", "v2_task_f",
)
ORACLE_SUFFIXES = ("_oracle.py", "_audit.py", "_capture.py", "_sites.py")

TSV_HEADER = [
    "addr",
    "gt_cls",
    "gt_sub",
    "gt_layer",
    "fde_size",
    "adjudication_status",
    "signal_tier",
    "source_categories",
    "distinct_files",
    "tool_sources",
    "annotation_sources",
    "fixture_sources",
    "sample_evidence_snippet",
]


class ScanError(RuntimeError):
    """Raised when verification or negative tests fail."""


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise ScanError(msg)


def _is_non_linux_col(col_name: str, file_name: str) -> bool:
    low = col_name.strip().lower()
    if low in END_BOUNDARY_COLS:
        return True
    if any(tok in low for tok in NON_LINUX_COL_SUBSTRS):
        return True
    if file_name.startswith("windows_") and low == "func_va":
        return True
    if file_name == "denom_outside.tsv" and low in ("addr", "va", "android_va"):
        return True
    if file_name == "sym_match.tsv" and low == "arm64_addr":
        return True
    return False


def _is_xplat_context(line: str, match_start: int) -> bool:
    # Skip exclusive FDE end boundaries written as `start..0xXXXXXX`
    if match_start >= 2 and line[match_start - 2 : match_start] == "..":
        return True
    prefix = line[max(0, match_start - 48) : match_start]
    if XPLAT_BEFORE_RE.search(prefix):
        return True
    # Common Python helper patterns: (linux_va, xplat_va, ...)
    if any(tok in line for tok in ("self.addr(", ".hook(", "mac_sim(", "and_sim(")) and line.count("0x") >= 2:
        first = HEX6_RE.search(line)
        if first and first.start() < match_start:
            return True
    return False


def _clean_snippet(text: str, limit: int = 160) -> str:
    s = re.sub(r"[\t\r\n]+", " ", text).strip()
    s = re.sub(r"\s{2,}", " ", s)
    return s[:limit].rstrip()


def load_global_triage(path: Path) -> Dict[int, Dict[str, str]]:
    require(path.is_file(), f"missing global_triage.tsv: {path}")
    gt: Dict[int, Dict[str, str]] = {}
    hdr: Optional[List[str]] = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        cells = line.split("\t")
        if hdr is None:
            hdr = cells
            continue
        row = dict(zip(hdr, cells))
        gt[int(row["addr"], 16)] = row
    require(len(gt) == 13263, f"expected 13263 rows in global_triage.tsv, got {len(gt)}")
    return gt


def select_unpropagated_targets(gt: Dict[int, Dict[str, str]]) -> Dict[int, Dict[str, str]]:
    """Select addresses in global_triage.tsv lacking verified L6/L1 attribution:
    - all `cls == 'unknown'` rows;
    - heuristic `real-missing` rows (layer NOT in verified L6-entry/L6-v2-*)."""
    out: Dict[int, Dict[str, str]] = {}
    for addr, row in gt.items():
        cls = row["cls"]
        layer = row["layer"]
        if cls == "unknown":
            out[addr] = row
        elif cls == "real-missing" and not layer.startswith("L6-"):
            out[addr] = row
    return out


def scan_repository(
    repo_root: Path,
    targets: Dict[int, Dict[str, str]],
) -> List[Dict[str, str]]:
    if not targets:
        return []
    tools_dir = repo_root / "re" / "tools"
    ann_dir = repo_root / "re" / "annotations"
    fix_dir = repo_root / "re" / "fixtures"

    hits: Dict[int, Dict[str, List[Tuple[str, int, str]]]] = collections.defaultdict(
        lambda: {"tools": [], "annotations": [], "fixtures": []}
    )

    # 1. Scan re/tools/*.py
    for p in sorted(tools_dir.glob("*.py")):
        if p.name.startswith("test_") or p.name in SKIP_TOOLS or p.name.startswith(SKIP_V3_PREFIXES):
            continue
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        for lineno, line in enumerate(lines, 1):
            # Skip raw Android-only address arrays in constructor oracles
            if "android" in line.lower() and "linux" not in line.lower() and not re.search(r"0x[0-9a-f]{6}.*0x[0-9a-f]{6}", line, re.I):
                continue
            for m in HEX6_RE.finditer(line):
                a = int(m.group(1), 16)
                if a not in targets:
                    continue
                if _is_xplat_context(line, m.start()):
                    continue
                # Guard manager_constructor_oracle raw Android arm64 address lists
                if p.name == "manager_constructor_oracle.py" and lineno <= 45:
                    continue
                hits[a]["tools"].append((p.name, lineno, _clean_snippet(line)))

    # 2. Scan re/annotations/*.md (column-aware for Markdown tables to drop arm64/Android/macOS/Windows cols)
    for p in sorted(ann_dir.glob("*.md")):
        if p.name == "README.md":
            continue
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        md_non_linux_cols: Set[int] = set()
        for lineno, line in enumerate(lines, 1):
            stripped = re.sub(r"^\s*(?://!|///)\s*", "", line).strip()
            if stripped.startswith("|") and stripped.endswith("|"):
                cells = [c.strip() for c in stripped.strip("|").split("|")]
                if any(re.search(r"arm64|android|安卓|macos|windows|win64", c, re.I) for c in cells) and any(
                    re.search(r"linux|x86|函数|方法|符号", c, re.I) for c in cells
                ):
                    md_non_linux_cols = {
                        ci for ci, c in enumerate(cells)
                        if re.search(r"arm64|android|安卓|macos|windows|win64", c, re.I)
                        and not re.search(r"linux|x86", c, re.I)
                    }
                    continue
                if all(re.fullmatch(r"[:\-\s]+", c) for c in cells if c):
                    continue
                if md_non_linux_cols:
                    for ci, cell in enumerate(cells):
                        if ci in md_non_linux_cols:
                            continue
                        for m in HEX6_RE.finditer(cell):
                            a = int(m.group(1), 16)
                            if a in targets and not _is_xplat_context(cell, m.start()):
                                hits[a]["annotations"].append((p.name, lineno, _clean_snippet(line)))
                    continue
            else:
                md_non_linux_cols = set()
            for m in HEX6_RE.finditer(line):
                a = int(m.group(1), 16)
                if a not in targets:
                    continue
                if _is_xplat_context(line, m.start()):
                    continue
                hits[a]["annotations"].append((p.name, lineno, _clean_snippet(line)))

    # 3. Scan re/fixtures/*.tsv (strictly Linux-capable columns)
    for p in sorted(fix_dir.glob("*.tsv")):
        if p.name in SKIP_TSVS or p.name.startswith(SKIP_V3_PREFIXES):
            continue
        raw_lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        hdr: Optional[List[str]] = None
        linux_cols: List[int] = []
        for lineno, line in enumerate(raw_lines, 1):
            if not line.strip() or line.startswith("#"):
                continue
            cells = line.split("\t")
            if hdr is None:
                hdr = cells
                linux_cols = [
                    i for i, col in enumerate(hdr) if not _is_non_linux_col(col, p.name)
                ]
                continue
            for ci in linux_cols:
                if ci >= len(cells):
                    continue
                cell = cells[ci]
                if "0x" not in cell and "0X" not in cell:
                    continue
                for m in HEX6_RE.finditer(cell):
                    a = int(m.group(1), 16)
                    if a not in targets:
                        continue
                    if _is_xplat_context(cell, m.start()):
                        continue
                    col_name = hdr[ci] if ci < len(hdr) else f"col{ci}"
                    snippet = f"{col_name}={_clean_snippet(cell, 120)}"
                    hits[a]["fixtures"].append((p.name, lineno, snippet))

    # Build deterministic candidate rows
    rows: List[Dict[str, str]] = []
    for addr in sorted(hits):
        d = hits[addr]
        tool_files = sorted({fn for fn, _, _ in d["tools"]})
        ann_files = sorted({fn for fn, _, _ in d["annotations"]})
        fix_files = sorted({fn for fn, _, _ in d["fixtures"]})
        cats = [k for k, fl in (("tools", tool_files), ("annotations", ann_files), ("fixtures", fix_files)) if fl]
        if not cats:
            continue
        distinct_files = len(tool_files) + len(ann_files) + len(fix_files)
        has_proved_verifier = any(fn.startswith(PROVED_VERIFIER_PREFIXES) for fn in tool_files)
        has_oracle = any(fn.endswith(ORACLE_SUFFIXES) for fn in tool_files)
        has_proved_fixture = any(
            fn.startswith(("audit194_", "unknown_b_", "unknown_c_", "v2_task_", "triage_248_"))
            for fn in fix_files
        )

        if has_proved_verifier or (has_oracle and (ann_files or fix_files)) or (targets[addr]["cls"] == "real-missing" and (tool_files or fix_files)):
            tier = "tier1_verifier_or_oracle"
        elif has_oracle or ann_files or has_proved_fixture:
            tier = "tier2_annotation_or_audit_ledger"
        else:
            tier = "tier3_fixture_crossref"

        # Prefer tool snippet, then annotation, then fixture
        sample = ""
        for bucket in ("tools", "annotations", "fixtures"):
            if d[bucket]:
                fn, ln, snip = d[bucket][0]
                sample = f"{fn}:{ln}: {snip}"
                break

        gt_row = targets[addr]
        rows.append({
            "addr": f"0x{addr:06x}",
            "gt_cls": gt_row["cls"],
            "gt_sub": gt_row["sub"],
            "gt_layer": gt_row["layer"],
            "fde_size": gt_row.get("size_fde", "-"),
            "adjudication_status": "candidate-only",
            "signal_tier": tier,
            "source_categories": ",".join(cats),
            "distinct_files": str(distinct_files),
            "tool_sources": ",".join(tool_files) if tool_files else "-",
            "annotation_sources": ",".join(ann_files) if ann_files else "-",
            "fixture_sources": ",".join(fix_files) if fix_files else "-",
            "sample_evidence_snippet": _clean_snippet(sample, 160),
        })
    return rows


def render_tsv(rows: List[Dict[str, str]]) -> str:
    by_tier = collections.Counter(r["signal_tier"] for r in rows)
    rm_cnt = sum(1 for r in rows if r["gt_cls"] == "real-missing")
    unk_cnt = sum(1 for r in rows if r["gt_cls"] == "unknown")
    lines = [
        "# Campaign v3 Task A4: Cross-ledger unpropagated evidence candidates (CANDIDATE-ONLY; NOT formal verdicts).",
        f"# Total candidates={len(rows)} (real-missing={rm_cnt}, unknown={unk_cnt}) | "
        f"tier1={by_tier['tier1_verifier_or_oracle']}, "
        f"tier2={by_tier['tier2_annotation_or_audit_ledger']}, "
        f"tier3={by_tier['tier3_fixture_crossref']}.",
        "# Positive control 0x43c3c0 verified caught from audit194_g4_dropmutex.{py,tsv}.",
        "# Every row requires independent binary adjudication before any promotion to global_triage.tsv.",
        "\t".join(TSV_HEADER),
    ]
    for r in rows:
        lines.append("\t".join(r[c] for c in TSV_HEADER))
    return "\n".join(lines) + "\n"


def read_tsv(path: Path) -> List[Dict[str, str]]:
    require(path.is_file(), f"missing candidate TSV: {path}")
    hdr: Optional[List[str]] = None
    rows: List[Dict[str, str]] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        require(line == line.rstrip(" \t\r"), f"{path.name}:{lineno} has trailing whitespace")
        if not line.strip() or line.startswith("#"):
            continue
        cells = line.split("\t")
        if hdr is None:
            require(cells == TSV_HEADER, f"{path.name} header mismatch: {cells}")
            hdr = cells
            continue
        require(len(cells) == len(hdr), f"{path.name}:{lineno} column count mismatch")
        rows.append(dict(zip(hdr, cells)))
    require(hdr is not None, f"{path.name}: missing header")
    return rows


def verify_candidates(
    disk_rows: List[Dict[str, str]],
    live_rows: List[Dict[str, str]],
    targets: Dict[int, Dict[str, str]],
    *,
    root: Optional[Path] = None,
    gt: Optional[Dict[int, Dict[str, str]]] = None,
) -> None:
    require(len(disk_rows) == len(live_rows), f"row count mismatch: disk={len(disk_rows)} vs live={len(live_rows)}")
    seen: Set[int] = set()
    by_addr: Dict[int, Dict[str, str]] = {}
    for r in disk_rows:
        a = int(r["addr"], 16)
        require(a not in seen, f"duplicate candidate addr {r['addr']}")
        seen.add(a)
        by_addr[a] = r
        require(a in targets, f"non-unpropagated addr leaked into candidate table: {r['addr']}")
        require(
            r["adjudication_status"] == "candidate-only",
            f"{r['addr']}: adjudication_status must be 'candidate-only', got {r['adjudication_status']!r}",
        )
        require(
            r["signal_tier"] in ("tier1_verifier_or_oracle", "tier2_annotation_or_audit_ledger", "tier3_fixture_crossref"),
            f"{r['addr']}: invalid signal_tier {r['signal_tier']!r}",
        )

    # Positive control: 0x43c3c0.
    # Pre-v3 (still unpropagated in targets): must be in by_addr as tier1.
    # Post-v3 (propagated to L6-v3-b1 na:other/drop-glue): must NOT be in by_addr,
    # AND live scan_repository(root, simulated_unpropagated_0x43c3c0) must still catch it!
    if POSITIVE_CONTROL_ADDR in targets:
        require(POSITIVE_CONTROL_ADDR in by_addr, f"positive control {POSITIVE_CONTROL_ADDR:#x} NOT caught!")
        ctrl = by_addr[POSITIVE_CONTROL_ADDR]
        require(ctrl["gt_cls"] == "real-missing" and ctrl["gt_layer"] == "L4-prop", f"unexpected 0x43c3c0 gt status: {ctrl}")
        require(ctrl["signal_tier"] == "tier1_verifier_or_oracle", f"0x43c3c0 expected tier1, got {ctrl['signal_tier']}")
        require(POSITIVE_CONTROL_TOOL in ctrl["tool_sources"], f"0x43c3c0 missing {POSITIVE_CONTROL_TOOL}")
        require(POSITIVE_CONTROL_FIXTURE in ctrl["fixture_sources"], f"0x43c3c0 missing {POSITIVE_CONTROL_FIXTURE}")
    else:
        require(POSITIVE_CONTROL_ADDR not in by_addr, f"propagated {POSITIVE_CONTROL_ADDR:#x} leaked into candidates")
        if gt is not None:
            gt_ctrl = gt.get(POSITIVE_CONTROL_ADDR, {})
            require(
                gt_ctrl.get("cls") == "na:other" and gt_ctrl.get("layer") == "L6-v3-b1",
                f"expected 0x43c3c0 propagated to L6-v3-b1 na:other, got {gt_ctrl}",
            )
        if root is not None:
            sim_targets = {
                POSITIVE_CONTROL_ADDR: {"cls": "real-missing", "sub": "prop:game", "layer": "L4-prop", "size_fde": "0xaf"}
            }
            sim_rows = scan_repository(root, sim_targets)
            require(len(sim_rows) == 1, f"live positive control 0x43c3c0 failed: got {len(sim_rows)} rows")
            ctrl = sim_rows[0]
            require(ctrl["signal_tier"] == "tier1_verifier_or_oracle", f"0x43c3c0 expected tier1, got {ctrl['signal_tier']}")
            require(POSITIVE_CONTROL_TOOL in ctrl["tool_sources"], f"0x43c3c0 missing {POSITIVE_CONTROL_TOOL}")
            require(POSITIVE_CONTROL_FIXTURE in ctrl["fixture_sources"], f"0x43c3c0 missing {POSITIVE_CONTROL_FIXTURE}")

    # Negative cross-platform collision & range-end boundary controls
    require(
        NEGATIVE_COLLISION_ADDR not in by_addr,
        f"Android cross-platform collision {NEGATIVE_COLLISION_ADDR:#x} falsely leaked into Linux candidates!",
    )
    for end_a in NEGATIVE_RANGE_END_ADDRS:
        require(
            end_a not in by_addr,
            f"Exclusive FDE range-end {end_a:#x} falsely leaked into Linux candidates!",
        )

    # Exact row-for-row reproducibility
    require(disk_rows == live_rows, "on-disk v3_task_a4_unpropagated.tsv differs from live repository scan")


def run_negative_tests(live_rows: List[Dict[str, str]], targets: Dict[int, Dict[str, str]]) -> int:
    # Test the scanner with the distractors in its target set. Otherwise the
    # column and range filters would never have to reject them.
    with tempfile.TemporaryDirectory() as tmp:
        tr = Path(tmp)
        for sub in ("tools", "annotations", "fixtures"):
            (tr / "re" / sub).mkdir(parents=True)
        (tr / "re" / "tools" / POSITIVE_CONTROL_TOOL).write_text(
            "ANDROID_ADDR = 'Android 0x3b89a0'\n"
            "RANGE_NOTE = 'FDE=0x401160..0x401190'\n"
            "LINUX_PROVED = 0x43c3c0\n",
            encoding="utf-8",
        )
        (tr / "re" / "fixtures" / POSITIVE_CONTROL_FIXTURE).write_text(
            "addr\tandroid_va\tfde_end\tnotes\n"
            "0x43c3c0\t0x3b89a0\t0x50adf0\tFDE=0x50ad70..0x50adf0\n",
            encoding="utf-8",
        )
        syn_targets = {
            a: {"cls": "unknown", "sub": "no-evidence", "layer": "L-none", "size_fde": "0x10"}
            for a in (NEGATIVE_COLLISION_ADDR, *NEGATIVE_RANGE_END_ADDRS)
        }
        syn_targets[POSITIVE_CONTROL_ADDR] = {
            "cls": "real-missing", "sub": "prop:game", "layer": "L4-prop", "size_fde": "0xaf"
        }
        syn_rows = scan_repository(tr, syn_targets)
        syn_addrs = {int(r["addr"], 16) for r in syn_rows}
        require(syn_addrs == {POSITIVE_CONTROL_ADDR}, f"synthetic scan filter mismatch: got {[hex(a) for a in sorted(syn_addrs)]}")
        verify_candidates(syn_rows, syn_rows, syn_targets)

    # An empty live ledger still has to reject additions, and must not turn
    # dropping a row or promoting a candidate into a vacuous test.
    def must_fail(name, mutated, expected, selected, message):
        try:
            verify_candidates(mutated, expected, selected)
        except ScanError as e:
            require(message in str(e), f"{name}: unexpected rejection: {e}")
            return
        raise ScanError(f"negative test {name!r} unexpectedly passed")

    must_fail("spurious candidate", [*live_rows, syn_rows[0]], live_rows, targets, "row count mismatch")
    exercise = [(syn_rows, syn_targets)]
    if live_rows:
        exercise.append((live_rows, targets))
    for rows, selected in exercise:
        first, *rest = rows
        must_fail("missing row", rest, rows, selected, "row count mismatch")
        must_fail("promotion", [dict(first, adjudication_status="resolved"), *rest],
                  rows, selected, "adjudication_status")
        must_fail("attributed", [dict(first, addr="0x3a22f0"), *rest],
                  rows, selected, "non-unpropagated addr")
        collision = dict(first, addr=f"0x{NEGATIVE_COLLISION_ADDR:06x}")
        must_fail("collision", [*rows, collision], [*rows, collision],
                  {**selected, NEGATIVE_COLLISION_ADDR: {}}, "falsely leaked")
    return 2 + 4 * len(exercise)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Campaign v3 Task A4 cross-ledger unpropagated evidence scanner.")
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/v3_task_a4_unpropagated.tsv")
    ap.add_argument("--check", action="store_true", help="Verify candidate TSV + positive/negative controls")
    ap.add_argument("--root", type=Path, default=REPO_ROOT, help="Repository root")
    ap.add_argument("--out", type=Path, default=None, help="Override output TSV path")
    args = ap.parse_args(argv)
    if not (args.write or args.check):
        ap.print_help()
        return 0

    root = args.root.resolve()
    out_path = (args.out or (root / "re" / "fixtures" / "v3_task_a4_unpropagated.tsv")).resolve()
    gt = load_global_triage(root / "re" / "fixtures" / "global_triage.tsv")
    targets = select_unpropagated_targets(gt)
    live_rows = scan_repository(root, targets)

    if args.write:
        out_path.write_text(render_tsv(live_rows), encoding="utf-8")
        print(f"Wrote {len(live_rows)} candidate-only rows to {out_path}")

    if args.check:
        disk_rows = read_tsv(out_path)
        verify_candidates(disk_rows, live_rows, targets, root=root, gt=gt)
        require(out_path.read_bytes() == render_tsv(live_rows).encode("utf-8"),
                f"{out_path.name}: stale counts, header, or formatting")
        neg_n = run_negative_tests(live_rows, targets)
        by_tier = collections.Counter(r["signal_tier"] for r in disk_rows)
        print(
            f"v3_cross_ledger_scan: OK ({len(disk_rows)} candidate-only rows: "
            f"tier1={by_tier['tier1_verifier_or_oracle']}, "
            f"tier2={by_tier['tier2_annotation_or_audit_ledger']}, "
            f"tier3={by_tier['tier3_fixture_crossref']}; "
            f"pos_ctrl=0x43c3c0 PASS; neg_tests={neg_n}/{neg_n} PASS)"
        )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ScanError, OSError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
