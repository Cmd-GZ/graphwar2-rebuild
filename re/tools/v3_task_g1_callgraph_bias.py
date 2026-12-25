#!/usr/bin/env python3
"""Empirical Call-Graph Attribution Bias Benchmark & Verifier (Campaign v3 Task G1).

Evaluates all 8 systemic bias factors of `re/tools/global_triage.py`'s call-graph,
L4 propagation, L5 64 KiB region inference, and L6 cascade pipeline using strictly
independently verified binary ground truth (NEVER circular with `global_triage.tsv`
and NEVER reading/writing `.agent-work/`):

  1. Direct call-site count (`callers`) vs distinct caller functions (`caller_fns`)
  2. Indirect GOT calls, `.rela.dyn` vtable/data slots, and RIP-relative LEA refs
  3. Cross-FDE direct tail calls (`jmp rel32`) and true ELF FDE vs Ghidra boundaries
  4. Identical Code Folding (ICF) multi-family caller pollution
  5. Exception cleanup / LSDA landing-pad call sites (`.eh_frame` + `.gcc_except_table`)
  6. Duplicate-edge / site-weighted multiset voting, undirected vs directed asymmetry,
     and in-place Gauss-Seidel order dependence vs synchronous Jacobi rounds
  7. L4 <-> L5 interaction (covariate-shift collapse on no-Location functions,
     L5-seeded L4 error amplification, and the L5 priority regression for L2/L3)
  8. Incremental cascade impact of L6 ground-truth verdicts fed before L5 & L4

Zero `ast.Assert` statements (verified by AST self-check; passes `python -O`),
zero `.agent-work/` dependency, zero circular reads of `global_triage.tsv`.

Usage:
  .reference/venv/bin/python re/tools/v3_task_g1_callgraph_bias.py --write
  .reference/venv/bin/python re/tools/v3_task_g1_callgraph_bias.py --check
  .reference/venv/bin/python -O re/tools/v3_task_g1_callgraph_bias.py --check
  .reference/venv/bin/python re/tools/v3_task_g1_callgraph_bias.py --report
"""

from __future__ import annotations

import argparse
import ast
import bisect
import collections
import copy
import hashlib
import os
import pickle
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

from capstone import CS_ARCH_X86, CS_MODE_64, Cs

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
FIXTURES_DIR = REPO_ROOT / "re" / "fixtures"
TSV_PATH = FIXTURES_DIR / "v3_task_g1_holdout.tsv"

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import addr_probe as ap  # noqa: E402
import global_triage as gt  # noqa: E402
from unknown_c_mid import parse_eh_frame_with_lsda  # noqa: E402
from v2_task_c1_intersect import parse_lsda_callsites  # noqa: E402

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
EXPECTED_GHIDRA_STARTS = 13263
POS_GOT_SLOT = 0x9BAC98
POS_GOT_TARGET = 0x3C2530
POS_GOT_SITE = 0x3C30C1
POS_DIRECT_CALL_SITE = 0x3C262F
POS_DIRECT_CALL_TARGET = 0x4EB9D0
POS_LOC_FUNC = 0x4ED670

RIP_RE = re.compile(r"\[rip ([+-]) (0x[0-9a-f]+)\]")
BORROW_RE = re.compile(r"\+ 0x10\], (?:-1|0xffffffffffffffff)$")
IMUL_RE = re.compile(r",\s*(0x[0-9a-f]+|\d+)$")

TSV_COLS: Tuple[str, ...] = (
    "record_type",
    "factor_id",
    "benchmark_id",
    "addr_or_scope",
    "truth_family",
    "pred_or_value",
    "numerator",
    "denominator",
    "rate_pct",
    "extra_metric",
    "evidence_grade",
    "detail",
)


class BiasBenchError(RuntimeError):
    """Raised when any live-binary verification invariant fails."""


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise BiasBenchError(msg)


def find_reference_dir() -> Path:
    env = os.environ.get("GW2_REFERENCE")
    cands = ([Path(env)] if env else []) + [REPO_ROOT / ".reference"]
    try:
        out = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if out:
            cands.append((REPO_ROOT / out).resolve().parent / ".reference")
    except (OSError, subprocess.CalledProcessError):
        pass
    for c in cands:
        if (c / "steam" / "2026-08-28" / "libgraphwarrust.so").is_file():
            return c
    raise BiasBenchError("cannot locate .reference/steam/2026-08-28/libgraphwarrust.so")


def parse_tsv_text(
    text: str,
    expected_cols: Optional[Sequence[str]] = None,
    src_name: str = "<tsv>",
) -> List[Dict[str, str]]:
    hdr: Optional[List[str]] = None
    out: List[Dict[str, str]] = []
    for lineno, ln in enumerate(text.splitlines(), 1):
        if not ln.strip() or ln.startswith("#"):
            continue
        p = ln.split("\t")
        if hdr is None:
            hdr = p
            if expected_cols is not None:
                require(
                    tuple(hdr) == tuple(expected_cols),
                    f"{src_name}:{lineno}: header mismatch: expected {list(expected_cols)}, got {hdr}",
                )
            continue
        if expected_cols is not None:
            require(
                len(p) == len(hdr),
                f"{src_name}:{lineno}: expected {len(hdr)} columns, got {len(p)}",
            )
        out.append(dict(zip(hdr, p)))
    if expected_cols is not None:
        require(hdr is not None, f"{src_name}: missing TSV header row")
    return out


def read_tsv_dicts(
    path: Path,
    expected_cols: Optional[Sequence[str]] = None,
) -> List[Dict[str, str]]:
    return parse_tsv_text(path.read_text(encoding="utf-8"), expected_cols=expected_cols, src_name=path.name)


def build_live_index(ref_dir: Path) -> Tuple[ap.Ctx, List[int], Dict[str, object]]:
    """Build exact cache-free binary index using single-pass disasm_lite (~2.8s)."""
    so_path = ref_dir / "steam" / "2026-08-28" / "libgraphwarrust.so"
    raw_so = so_path.read_bytes()
    require(
        hashlib.sha256(raw_so).hexdigest() == LINUX_SO_SHA256,
        f"unexpected Linux ELF SHA-256: {hashlib.sha256(raw_so).hexdigest()}",
    )
    fs_path = ref_dir / "upstream" / "analysis" / "funcstarts_ghidra_va.pkl"
    require(fs_path.is_file(), f"missing {fs_path}")
    with fs_path.open("rb") as fh:
        raw_starts = pickle.load(fh)
    starts = sorted(int(x, 16) if isinstance(x, str) else int(x) for x in raw_starts)
    require(len(starts) == EXPECTED_GHIDRA_STARTS, f"expected {EXPECTED_GHIDRA_STARTS} starts")

    ctx = ap.Ctx(str(so_path))
    starts_set = set(starts)
    fde_set = set(ctx.fde_lo)
    tsec = ctx.elf.sec(".text")
    t_lo, t_hi = tsec["addr"], tsec["addr"] + tsec["size"]

    # Positive control 1: GOT slot 0x9bac98 -> 0x3c2530
    require(
        ctx.rel.get(POS_GOT_SLOT) == POS_GOT_TARGET,
        f"positive control GOT slot {POS_GOT_SLOT:#x} mismatch",
    )

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    units = gt._build_code_units(ctx, starts)
    no_fde_ranges = [(u_lo, u_hi) for u_lo, u_hi, _, uk in units if uk == "no_fde"]

    valid_insn_unit: Dict[int, int] = {}
    unit_direct: List[Tuple[int, int, int]] = []
    unit_tail: List[Tuple[int, int, int]] = []
    unit_indirect: List[Tuple[int, int, int, int, str]] = []
    unit_lea: List[Tuple[int, int, int]] = []
    pos_got_seen = False
    pos_dir_seen = False

    for u_lo, u_hi, _u_sec, _u_kind in units:
        blob = ctx.read(u_lo, u_hi - u_lo)
        if not blob:
            continue
        for ad, sz, m, o in md.disasm_lite(blob, u_lo):
            valid_insn_unit[ad] = u_lo
            if m == "call":
                if o.startswith("0x"):
                    tgt = int(o, 16)
                    unit_direct.append((u_lo, ad, tgt))
                    if ad == POS_DIRECT_CALL_SITE and tgt == POS_DIRECT_CALL_TARGET:
                        pos_dir_seen = True
                elif "rip" in o:
                    rm = RIP_RE.search(o)
                    if rm:
                        d = int(rm.group(2), 16) * (1 if rm.group(1) == "+" else -1)
                        sl = ad + sz + d
                        if sl == POS_GOT_SLOT and ad == POS_GOT_SITE:
                            pos_got_seen = True
                        if sl in ctx.rel:
                            unit_indirect.append((u_lo, ad, sl, ctx.rel[sl], m))
            elif m == "jmp":
                if o.startswith("0x"):
                    tgt = int(o, 16)
                    if not (u_lo <= tgt < u_hi):
                        unit_tail.append((u_lo, ad, tgt))
                elif "rip" in o:
                    rm = RIP_RE.search(o)
                    if rm:
                        d = int(rm.group(2), 16) * (1 if rm.group(1) == "+" else -1)
                        sl = ad + sz + d
                        if sl == POS_GOT_SLOT and ad == POS_GOT_SITE:
                            pos_got_seen = True
                        if sl in ctx.rel:
                            unit_indirect.append((u_lo, ad, sl, ctx.rel[sl], m))
            elif m == "lea" and "rip" in o:
                rm = RIP_RE.search(o)
                if rm:
                    d = int(rm.group(2), 16) * (1 if rm.group(1) == "+" else -1)
                    unit_lea.append((u_lo, ad, ad + sz + d))

    require(pos_got_seen, f"positive control GOT call site {POS_GOT_SITE:#x} not found")
    require(pos_dir_seen, f"positive control direct call site {POS_DIRECT_CALL_SITE:#x} not found")

    # Per-Ghidra-start L1/L2/L3 feature extraction (matches global_triage.py 13,263/13,263)
    funcs: Dict[int, Dict[str, object]] = {}
    for i, s in enumerate(starts):
        nxt = starts[i + 1] if i + 1 < len(starts) else (t_hi if s < t_hi else s + 16)
        ex = ctx.fde_extent(s)
        size_fde = (ex[1] - ex[0]) if (ex and s in fde_set) else 0
        blob = ctx.read(s, nxt - s)
        f: Dict[str, object] = dict(
            size=nxt - s,
            size_fde=size_fde,
            n_insn=0,
            self_calls=0,
            strides=[],
            ucomisd=0,
            jp=0,
            bulk=0,
            cmov=0,
            atomics=[],
            borrow=[],
            rips=[],
        )
        rips: Set[int] = set()
        for ad, sz, m, o in md.disasm_lite(blob, s):
            f["n_insn"] = int(f["n_insn"]) + 1
            if m in ("imul", "mul") and o.count(",") == 2:
                im = IMUL_RE.search(o)
                if im:
                    v = int(im.group(1), 0)
                    if 0x20 <= v <= 0x10000:
                        f["strides"].append(v)
            elif m.startswith("ucomis") or m in ("comisd", "comiss"):
                f["ucomisd"] = int(f["ucomisd"]) + 1
            elif m in ("jp", "jpe", "jnp", "jpo"):
                f["jp"] = int(f["jp"]) + 1
            elif m in ("movups", "movaps", "movdqu", "movdqa"):
                f["bulk"] = int(f["bulk"]) + 1
            elif m.startswith("cmov"):
                f["cmov"] = int(f["cmov"]) + 1
            elif m.startswith("lock ") and "cmpxchg" in m and "rip" in o:
                rm = RIP_RE.search(o)
                if rm:
                    d = int(rm.group(2), 16) * (1 if rm.group(1) == "+" else -1)
                    t = ad + sz + d
                    if gt._sec_of(ctx, t) in (".data", ".bss", ".got", ".data.rel.ro"):
                        if t not in f["atomics"]:
                            f["atomics"].append(t)
            elif m == "mov" and "+ 0x10]," in o and BORROW_RE.search(o):
                f["borrow"].append(ad)
            if "rip" in o:
                rm = RIP_RE.search(o)
                if rm:
                    d = int(rm.group(2), 16) * (1 if rm.group(1) == "+" else -1)
                    rips.add(ad + sz + d)
        f["rips"] = sorted(rips)
        funcs[s] = f

    rev_slots: Dict[int, List[int]] = collections.defaultdict(list)
    for sl, tg in ctx.rel.items():
        rev_slots[tg].append(sl)
    for s, f in funcs.items():
        f["slots"] = rev_slots.get(s, [])

    callers: Dict[int, List[int]] = collections.defaultdict(list)
    direct_call_sites: Dict[int, List[Tuple[int, int]]] = collections.defaultdict(list)
    direct_target_kinds: collections.Counter = collections.Counter()
    for u_lo, pc, tgt in unit_direct:
        owner, kind, _ = gt.resolve_call_target(ctx, starts_set, tgt, valid_insn_unit, no_fde_ranges)
        direct_target_kinds[kind] += 1
        if owner == u_lo:
            if u_lo in funcs:
                funcs[u_lo]["self_calls"] = int(funcs[u_lo]["self_calls"]) + 1
        elif owner is not None:
            callers[owner].append(u_lo)
            direct_call_sites[owner].append((u_lo, pc))

    indirect_call_sites: Dict[int, List[Tuple[int, int, int, str]]] = collections.defaultdict(list)
    indirect_target_kinds: collections.Counter = collections.Counter()
    for u_lo, pc, sl, tgt, mnem in unit_indirect:
        owner, kind, _ = gt.resolve_call_target(ctx, starts_set, tgt, valid_insn_unit, no_fde_ranges)
        indirect_target_kinds[kind] += 1
        if owner is not None and owner != u_lo:
            indirect_call_sites[owner].append((u_lo, pc, sl, mnem))

    tail_edges_in: Dict[int, Set[int]] = collections.defaultdict(set)
    tail_stats = collections.Counter()
    for u_lo, pc, tgt in unit_tail:
        sec = gt._sec_of(ctx, tgt)
        if sec in (".plt", ".plt.sec", ".plt.got"):
            tail_stats["plt"] += 1
        elif tgt in fde_set:
            tail_stats["fde_total"] += 1
            if u_lo in starts_set and tgt in starts_set:
                tail_stats["in_denom"] += 1
                tail_edges_in[u_lo].add(tgt)
            else:
                tail_stats["off_denom"] += 1

    lea_to_code: Dict[int, List[Tuple[int, int]]] = collections.defaultdict(list)
    for u_lo, pc, tgt in unit_lea:
        if tgt in starts_set:
            lea_to_code[tgt].append((u_lo, pc))

    # Positive control 2: panic::Location on 0x4ed670 -> src/math_function.rs
    strcache: Dict[int, Tuple[str, Optional[str]]] = {}
    for s, f in funcs.items():
        for t in f["rips"]:
            if t not in strcache:
                gt.resolve_target(ctx, t, strcache)
    loc_4ed = [
        strcache[t][1]
        for t in funcs[POS_LOC_FUNC]["rips"]
        if strcache.get(t, ("", None))[0] == "loc"
    ]
    require(
        any(x == "src/math_function.rs" for x in loc_4ed),
        f"positive control Location for {POS_LOC_FUNC:#x} failed: {loc_4ed}",
    )

    # Parse LSDA unwind tails (.eh_frame + .gcc_except_table)
    fde_lsda = {lo: (hi, lsda) for lo, hi, lsda in parse_eh_frame_with_lsda(ctx.elf)}
    min_lpad: Dict[int, int] = {}
    lsda_entries: Dict[int, List[Tuple[int, int, Optional[int], int]]] = {}
    for lo, (_hi, lsda) in fde_lsda.items():
        if lsda is None:
            continue
        try:
            entries = parse_lsda_callsites(ctx.elf, lo, lsda)
        except Exception:
            continue
        lsda_entries[lo] = entries
        lpads = [lp for _s, _e, lp, _a in entries if lp is not None]
        if lpads:
            min_lpad[lo] = min(lpads)

    data = dict(
        funcs=funcs,
        callers=dict(callers),
        direct_call_sites=dict(direct_call_sites),
        direct_caller_fns={k: sorted(set(v)) for k, v in callers.items()},
        indirect_call_sites=dict(indirect_call_sites),
        indirect_caller_fns={k: sorted({c for c, _, _, _ in v}) for k, v in indirect_call_sites.items()},
        direct_target_kinds=dict(direct_target_kinds),
        indirect_target_kinds=dict(indirect_target_kinds),
        tail_edges_in=dict(tail_edges_in),
        tail_stats=dict(tail_stats),
        lea_to_code=dict(lea_to_code),
        targets=strcache,
        fde_lsda=fde_lsda,
        min_lpad=min_lpad,
        lsda_entries=lsda_entries,
        t_lo=t_lo,
        t_hi=t_hi,
    )
    return ctx, starts, data


def load_independent_ground_truth(
    starts_set: Set[int], cov: Dict[int, Dict[str, str]]
) -> Tuple[Dict[int, Dict[str, object]], Dict[int, str]]:
    """Load strictly independently verified binary ground truth directly from audited TSVs.

    NEVER reads `global_triage.tsv` and NEVER touches `.agent-work/`.
    Returns:
      truth: addr -> dict(cls, sub, wave, family, source)
      icf_map: addr -> source ledger (known ICF addresses in Ghidra 13,263)
    """
    truth: Dict[int, Dict[str, object]] = {}
    icf_map: Dict[int, str] = {}

    def put(addr: int, cls: str, sub: str, wave: int, src: str, override: bool = False) -> None:
        if addr not in starts_set or addr in cov:
            return
        if addr in truth and not override:
            return
        fam = gt.family_of({"cls": cls, "sub": sub})
        truth[addr] = dict(cls=cls, sub=sub, wave=wave, family=fam, source=src)

    # Wave 1: Pre-Campaign-v1 audited binary tables + T93
    for r in read_tsv_dicts(FIXTURES_DIR / "global_triage_entries.tsv"):
        a = int(r["linux"], 16)
        hard = None if r["hard"] == "—" else int(r["hard"], 16)
        if hard is None:
            put(a, gt.CLS_IMPL, "entry:no-loc", 1, "global_triage_entries.tsv")
        elif hard != a:
            hc = cov.get(hard)
            if hc is not None and hc["bucket"] == "F3" and hc["na_category"] == "na:ghidra-split":
                put(a, gt.CLS_IMPL, "entry:split-loc", 1, "global_triage_entries.tsv")
            else:
                put(a, gt.CLS_OTHER, "dup:represented", 1, "global_triage_entries.tsv")
    for r in read_tsv_dicts(FIXTURES_DIR / "gap_modcontainer.tsv"):
        if r["linux_addr"] in ("", "—") or r["group"].startswith("C"):
            continue
        put(int(r["linux_addr"], 16), gt.CLS_OTHER, r["subclass"], 1, "gap_modcontainer.tsv")
    for r in read_tsv_dicts(FIXTURES_DIR / "classdb_bindings.tsv"):
        a = int(r["addr"], 16)
        put(a, gt.CLS_GDX, "classdb:" + r["role"], 1, "classdb_bindings.tsv")
        if r["registrar"].startswith("0x"):
            put(int(r["registrar"], 16), gt.CLS_GDX, "classdb:register", 1, "classdb_bindings.tsv")
    for fn, bcol, ocol in (
        ("manager_callbacks.tsv", "linux_body", "linux_once"),
        ("drawer_callbacks.tsv", "linux_body", "linux_once"),
        ("subscriber_slots.tsv", "linux_body", "linux_once"),
        ("weak_callbacks.tsv", "linux_body", "linux_once"),
        ("button_callbacks.tsv", "linux_body", "linux_once"),
        ("replay_callback.tsv", "linux_body", "linux_once"),
    ):
        for r in read_tsv_dicts(FIXTURES_DIR / fn):
            put(int(r[bcol], 16), gt.CLS_OTHER, "closure-in-fn", 1, fn)
            put(int(r[ocol], 16), gt.CLS_OTHER, "vtable-shim", 1, fn)
    for r in read_tsv_dicts(FIXTURES_DIR / "level_shims.tsv"):
        put(int(r["linux_once"], 16), gt.CLS_OTHER, "vtable-shim", 1, "level_shims.tsv")
    for r in read_tsv_dicts(FIXTURES_DIR / "campaign_callbacks.tsv"):
        if r["linux"].startswith("0x"):
            put(int(r["linux"], 16), gt.CLS_OTHER, "closure-in-fn", 1, "campaign_callbacks.tsv")
    for fn, sub in (
        ("retain_sites.tsv", "spec-retain"),
        ("cyclic_sites.tsv", "spec-rc"),
        ("contact_sites.tsv", "spec-hash"),
        ("turn_sites.tsv", "spec-hash"),
    ):
        for r in read_tsv_dicts(FIXTURES_DIR / fn):
            put(int(r["linux"], 16), gt.CLS_STD, sub, 1, fn)
    put(0x3BF230, gt.CLS_STD, "spec-from-iter", 1, "owner_queries.tsv")
    put(0x500810, gt.CLS_GDX, "register:methods", 1, "room_registration")

    # Wave 2: audit194 (194 rows)
    for _g, tsv_name, _tp in gt.AUDIT194_GROUPS:
        for r in read_tsv_dicts(FIXTURES_DIR / tsv_name):
            a = int(r["addr"], 16)
            put(a, r["proposed_cls"].strip(), r["proposed_sub"].strip(), 2, tsv_name)
            if "icf" in (r.get("evidence_detail", "") + r.get("concrete_symbol", "")).lower():
                if a in starts_set:
                    icf_map[a] = tsv_name

    # Wave 3: unknown_b (121) + unknown_c (264)
    for _g, tsv_name, _tp, _n in gt.UNKNOWN_B_GROUPS:
        for r in read_tsv_dicts(FIXTURES_DIR / tsv_name):
            if r.get("verdict") != "resolved":
                continue
            a = int(r["addr"], 16)
            cls_v = (r.get("proposed_cls") or r.get("cls") or "").strip()
            sub_v = (r.get("proposed_sub") or r.get("sub") or "").strip()
            put(a, cls_v, sub_v, 3, tsv_name)
            cert = r.get("inner_certainty", "") + " " + r.get("inner_type_status", "")
            if "icf" in (cert + " " + r.get("evidence_detail", "")).lower() and a in starts_set:
                icf_map[a] = tsv_name
    for _g, tsv_name, _tp, _n in gt.UNKNOWN_C_GROUPS:
        for r in read_tsv_dicts(FIXTURES_DIR / tsv_name):
            if r.get("verdict") != "resolved":
                continue
            a = int(r["addr"], 16)
            put(a, r["proposed_cls"].strip(), r["proposed_sub"].strip(), 3, tsv_name)

    # Wave 4: Campaign v2 L6-v2-* (strictly resolved rows only; zero preclass!)
    for r in read_tsv_dicts(FIXTURES_DIR / "v2_task_b_review.tsv"):
        a = int(r["addr"], 16)
        put(a, r["proposed_cls"].strip(), r["proposed_sub"].strip(), 4, "v2_task_b_review.tsv", override=True)
        if "icf" in (r.get("inner_certainty", "") + " " + r.get("evidence_detail", "")).lower():
            icf_map[a] = "v2_task_b_review.tsv"
    for r in read_tsv_dicts(FIXTURES_DIR / "v2_task_c23_parents.tsv"):
        if r.get("in_ghidra_13263") == "true" and r.get("verdict") == "resolved":
            a = int(r["addr"], 16)
            put(a, r["proposed_cls"].strip(), r["proposed_sub"].strip(), 4, "v2_task_c23_parents.tsv")
            if "icf" in (r.get("inner_certainty", "") + " " + r.get("evidence_detail", "")).lower():
                icf_map[a] = "v2_task_c23_parents.tsv"
    for r in read_tsv_dicts(FIXTURES_DIR / "v2_task_d12_calls.tsv"):
        a = int(r["addr"], 16)
        put(a, r["cls"].strip(), r["sub"].strip(), 4, "v2_task_d12_calls.tsv")
        if "icf" in (r.get("inner_certainty", "") + " " + r.get("evidence_detail", "")).lower():
            icf_map[a] = "v2_task_d12_calls.tsv"
    for r in read_tsv_dicts(FIXTURES_DIR / "v2_task_d34_calls_lea.tsv"):
        if r.get("verdict") == "resolved":
            a = int(r["addr"], 16)
            put(a, r["proposed_cls"].strip(), r["proposed_sub"].strip(), 4, "v2_task_d34_calls_lea.tsv")
            if "icf" in (r.get("inner_type_status", "") + " " + r.get("evidence_detail", "")).lower():
                icf_map[a] = "v2_task_d34_calls_lea.tsv"
    for fn in ("v2_task_e13_short.tsv", "v2_task_e2_short.tsv"):
        for r in read_tsv_dicts(FIXTURES_DIR / fn):
            if r.get("verdict") == "resolved":
                a = int(r["addr"], 16)
                put(a, r["proposed_cls"].strip(), r["proposed_sub"].strip(), 4, fn)
                if "icf" in (r.get("inner_certainty", "") + " " + r.get("evidence_detail", "")).lower():
                    icf_map[a] = fn
    for fn, fmap in (("v2_task_g13_preclass.tsv", gt.V2_G13_FAMILY_SUB), ("v2_task_g46_preclass.tsv", gt.V2_G46_FAMILY_SUB)):
        for r in read_tsv_dicts(FIXTURES_DIR / fn):
            if r.get("verdict") == "resolved":
                a = int(r["addr"], 16)
                put(a, r["proposed_cls"].strip(), fmap[r["preclass_family"].strip()], 4, fn)

    return truth, icf_map


def run_prop(
    nbr: Dict[int, Sequence[int]],
    seeds: Dict[int, str],
    mode: str = "gs",
    rounds: int = gt.PROP_ROUNDS,
    min_edges: int = gt.PROP_MIN_EDGES,
    majority: float = gt.PROP_MAJORITY,
    order: Optional[Sequence[int]] = None,
) -> Dict[int, str]:
    label = dict(seeds)
    keys = list(nbr.keys()) if order is None else list(order)
    for _ in range(rounds):
        if mode == "jacobi":
            updates: Dict[int, str] = {}
            for a in keys:
                if a in label:
                    continue
                votes = collections.Counter(label[n] for n in nbr[a] if n in label)
                if not votes:
                    continue
                tot = sum(votes.values())
                mod, v = votes.most_common(1)[0]
                if tot >= min_edges and v / tot >= majority:
                    updates[a] = mod
            if not updates:
                break
            label.update(updates)
        else:
            newly = 0
            for a in keys:
                if a in label:
                    continue
                votes = collections.Counter(label[n] for n in nbr[a] if n in label)
                if not votes:
                    continue
                tot = sum(votes.values())
                mod, v = votes.most_common(1)[0]
                if tot >= min_edges and v / tot >= majority:
                    label[a] = mod
                    newly += 1
            if not newly:
                break
    return label


def compute_benchmark(ref_dir: Path) -> List[Dict[str, str]]:
    """Run all 8 G1 bias experiments + holdouts + counterexamples from live binary."""
    ctx, starts, data = build_live_index(ref_dir)
    starts_set = set(starts)
    funcs = data["funcs"]
    callers = data["callers"]
    direct_call_sites = data["direct_call_sites"]
    direct_caller_fns = data["direct_caller_fns"]
    indirect_call_sites = data["indirect_call_sites"]
    indirect_caller_fns = data["indirect_caller_fns"]
    tail_edges_in = data["tail_edges_in"]
    tail_stats = data["tail_stats"]
    lea_to_code = data["lea_to_code"]
    strcache = data["targets"]
    min_lpad = data["min_lpad"]
    lsda_entries = data["lsda_entries"]
    fde_lsda = data["fde_lsda"]
    t_lo, t_hi = data["t_lo"], data["t_hi"]

    bnd = gt.read_boundary()
    cov = {int(r["addr"], 16): r for r in gt.read_cov()}
    size_freq = collections.Counter(f["size"] for f in funcs.values())
    owners: Dict[str, Set[int]] = collections.defaultdict(set)
    for s, f in funcs.items():
        if ((cov.get(s) or {}).get("name_src") or "").startswith("v2"):
            continue
        for t in f["rips"]:
            k = strcache.get(t)
            if k and k[0] == "loc" and k[1].startswith("src/"):
                loc = gt.any_location(ctx, t)
                if loc:
                    owners["%s:%d:%d" % loc].add(s)
    shared = {k for k, ss in owners.items() if len(ss) >= 2}

    # Exact base L1-L3 rows
    base_rows = []
    for s in starts:
        r = gt.classify(ctx, s, funcs[s], callers, bnd, cov, strcache, size_freq, shared)
        base_rows.append(dict(addr="%#x" % s, cls=r["cls"], sub=r["sub"], layer=r["layer"], evid=r["evid"]))
    base_map = {int(r["addr"], 16): r for r in base_rows}

    # Independent L6 + T93 truth (NEVER from global_triage.tsv!)
    truth_l6, icf_map = load_independent_ground_truth(starts_set, cov)

    # Current L5-only and L5->L4 (before L6)
    r_l5 = copy.deepcopy(base_rows)
    gt.apply_region_prior(r_l5, verbose=False)
    l5_map = {int(r["addr"], 16): r for r in r_l5}

    r_l5l4 = copy.deepcopy(r_l5)
    gt.apply_propagation(r_l5l4, data, verbose=False)
    l5l4_map = {int(r["addr"], 16): r for r in r_l5l4}

    r_l4only = copy.deepcopy(base_rows)
    gt.apply_propagation(r_l4only, data, verbose=False)
    l4only_map = {int(r["addr"], 16): r for r in r_l4only}

    # L4 -> L5 reversed order (L4 from hard seeds only, then L5 on remaining unknowns, no L5->L4 feedback)
    r_l4l5 = copy.deepcopy(r_l4only)
    l5_reg_votes: Dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
    for r in base_rows:
        if r["layer"] in gt.HARD_LAYERS and gt.family_of(r):
            l5_reg_votes[int(r["addr"], 16) // gt.REGION][gt.family_of(r)] += 1
    l5_good = {}
    for reg, c in l5_reg_votes.items():
        tot = sum(c.values())
        fam, v = c.most_common(1)[0]
        if tot >= gt.REGION_MIN and v / tot >= gt.REGION_MAJORITY:
            l5_good[reg] = fam
    for r in r_l4l5:
        if r["cls"] == gt.CLS_UNK:
            fam = l5_good.get(int(r["addr"], 16) // gt.REGION)
            if fam:
                r["cls"] = gt.FAMILY_CLS[fam]
                r["sub"] = "region:" + fam
                r["layer"] = "L5-region"
    l4l5_map = {int(r["addr"], 16): r for r in r_l4l5}

    # Adjacency graph variants
    nbr_undir = gt._adjacency(data)
    nbr_multiset: Dict[int, List[int]] = collections.defaultdict(list)
    nbr_callers_only: Dict[int, Set[int]] = collections.defaultdict(set)
    nbr_callees_only: Dict[int, Set[int]] = collections.defaultdict(set)
    for tgt, cs in callers.items():
        for c in cs:
            if tgt in funcs and c in funcs:
                nbr_multiset[c].append(tgt)
                nbr_multiset[tgt].append(c)
                nbr_callers_only[tgt].add(c)
                nbr_callees_only[c].add(tgt)

    nbr_no_unwind: Dict[int, Set[int]] = collections.defaultdict(set)
    for tgt, sites in direct_call_sites.items():
        for u_lo, pc in sites:
            if tgt not in funcs or u_lo not in funcs:
                continue
            ml = min_lpad.get(u_lo)
            if ml is not None and pc >= ml:
                continue
            nbr_no_unwind[u_lo].add(tgt)
            nbr_no_unwind[tgt].add(u_lo)

    nbr_plus_got: Dict[int, Set[int]] = collections.defaultdict(set, {k: set(v) for k, v in nbr_undir.items()})
    for tgt, sites in indirect_call_sites.items():
        for u_lo, _pc, _sl, _m in sites:
            if tgt in funcs and u_lo in funcs:
                nbr_plus_got[u_lo].add(tgt)
                nbr_plus_got[tgt].add(u_lo)

    nbr_plus_tail: Dict[int, Set[int]] = collections.defaultdict(set, {k: set(v) for k, v in nbr_undir.items()})
    for src_fn, tgts in tail_edges_in.items():
        for tgt in tgts:
            nbr_plus_tail[src_fn].add(tgt)
            nbr_plus_tail[tgt].add(src_fn)

    seeds_hard = {
        int(r["addr"], 16): gt.family_of(r)
        for r in base_rows
        if r["layer"] in gt.HARD_LAYERS and gt.family_of(r)
    }
    seeds_curr = {
        int(r["addr"], 16): gt.family_of(r)
        for r in r_l5
        if r["layer"] in gt.HARD_LAYERS + ("L5-region",) and gt.family_of(r)
    }

    rows_out: List[Dict[str, str]] = []

    def emit(
        rtype: str,
        fid: str,
        bid: str,
        scope: str,
        tfam: str,
        val: str,
        num: int,
        den: int,
        extra: str,
        grade: str,
        detail: str,
    ) -> None:
        pct = f"{100.0 * num / den:.2f}" if den > 0 else "0.00"
        rows_out.append(
            dict(
                record_type=rtype,
                factor_id=fid,
                benchmark_id=bid,
                addr_or_scope=scope,
                truth_family=tfam,
                pred_or_value=val,
                numerator=str(num),
                denominator=str(den),
                rate_pct=pct,
                extra_metric=extra,
                evidence_grade=grade,
                detail=detail,
            )
        )

    # ---- Factor 1: Direct call sites vs distinct caller functions ----
    diff_callers = 0
    max_ratio = (0.0, 0, 0, 0)
    for s in starts:
        ns = len(callers.get(s, ()))
        nf = len(direct_caller_fns.get(s, ()))
        if ns != nf:
            diff_callers += 1
            if ns / max(nf, 1) > max_ratio[0]:
                max_ratio = (ns / max(nf, 1), s, ns, nf)
    emit(
        "metric", "F1_call_sites_vs_callers", "site_vs_fn_divergence",
        "all_13263", "all", f"max={max_ratio[0]:.1f}x@{max_ratio[1]:#x}",
        diff_callers, len(starts),
        f"max_sites={max_ratio[2]};max_fns={max_ratio[3]}", "观测",
        "Functions where direct call-site count exceeds distinct caller count (callers != caller_fns)",
    )

    # ---- Factor 2: Indirect GOT calls / vtable slots / LEA refs ----
    has_dir = sum(1 for s in starts if callers.get(s))
    has_got = sum(1 for s in starts if indirect_call_sites.get(s))
    zero_dir_has_got = sum(1 for s in starts if not callers.get(s) and indirect_call_sites.get(s))
    zero_dir_has_slot = sum(1 for s in starts if not callers.get(s) and funcs[s]["slots"])
    zero_dir_zero_got_lea = sum(
        1 for s in starts if not callers.get(s) and not indirect_call_sites.get(s) and lea_to_code.get(s)
    )
    emit(
        "metric", "F2_indirect_got_vtable", "got_blindspot_no_direct",
        "all_13263", "all", f"got_only={zero_dir_has_got}",
        zero_dir_has_got, has_got,
        f"has_direct={has_dir};has_got={has_got};got_sites={sum(len(v) for v in indirect_call_sites.values())}",
        "观测",
        "GOT-called functions with ZERO direct call rel32 sites (100% invisible to L4 _adjacency)",
    )
    emit(
        "metric", "F2_indirect_got_vtable", "rela_slot_blindspot_no_direct",
        "all_13263", "all", f"slot_only={zero_dir_has_slot}",
        zero_dir_has_slot, len(starts),
        f"lea_only_no_dir_no_got={zero_dir_zero_got_lea}", "观测",
        "Functions referenced via .rela.dyn data/vtable slots with ZERO direct call sites",
    )

    # ---- Factor 3: Tail calls & true FDE vs Ghidra boundaries ----
    text_fdes = sum(1 for lo in ctx.fde_lo if t_lo <= lo < t_hi)
    off_denom_fdes = sum(1 for lo in ctx.fde_lo if t_lo <= lo < t_hi and lo not in starts_set)
    interior_splits = sum(1 for s in starts if (ex := ctx.fde_extent(s)) is not None and ex[0] != s)
    dropped_from_off = sum(1 for _tgt, cs in callers.items() for c in cs if c not in funcs)
    dropped_to_off = data["direct_target_kinds"].get("missing_fde_start", 0)
    emit(
        "metric", "F3_tail_calls_boundaries", "cross_fde_tail_jmps",
        "all_text_fdes", "all", f"tail_to_fde={tail_stats.get('fde_total', 0)}",
        tail_stats.get("in_denom", 0), tail_stats.get("fde_total", 0),
        f"off_denom_tail={tail_stats.get('off_denom', 0)};plt_tail={tail_stats.get('plt', 0)}", "观测",
        "Cross-FDE direct jmp rel32 tail calls completely omitted by call-only _adjacency",
    )
    emit(
        "metric", "F3_tail_calls_boundaries", "off_denom_fde_and_severed_edges",
        "all_text_fdes", "all", f"severed_sites={dropped_from_off + dropped_to_off}",
        off_denom_fdes, text_fdes,
        f"interior_splits={interior_splits};from_off={dropped_from_off};to_off={dropped_to_off}", "观测",
        "True .text FDEs missing from 13,263 Ghidra starts and direct call sites severed across boundary",
    )

    # ---- Factor 4: Identical Code Folding (ICF) ----
    icf_multi_fam = 0
    icf_base_unk_cov = icf_base_unk_ok = icf_false_game = 0
    for a in sorted(icf_map):
        nfams = collections.Counter()
        for c in list(direct_caller_fns.get(a, ())) + list(indirect_caller_fns.get(a, ())):
            crow = truth_l6.get(c) or base_map.get(c)
            if crow and gt.family_of(crow):
                nfams[gt.family_of(crow)] += 1
        if len(nfams) >= 2:
            icf_multi_fam += 1
        if a in truth_l6 and base_map[a]["cls"] == gt.CLS_UNK:
            pf = gt.family_of(l5l4_map[a])
            tf = truth_l6[a]["family"]
            if pf is not None:
                icf_base_unk_cov += 1
                if pf == tf:
                    icf_base_unk_ok += 1
                if pf == "game" and tf != "game":
                    icf_false_game += 1
    emit(
        "metric", "F4_icf_folding", "icf_multi_family_callers",
        "audited_icf_in_13263", "non-game", f"multi_fam={icf_multi_fam}",
        icf_multi_fam, len(icf_map),
        f"l5l4_cov={icf_base_unk_cov};l5l4_ok={icf_base_unk_ok};false_game={icf_false_game}", "观测",
        "Audited ICF functions in 13,263 whose direct+GOT callers span >=2 distinct families",
    )

    # ---- Factor 5: Exception cleanup / LSDA landing-pad paths ----
    tot_dir_sites = sum(len(v) for v in direct_call_sites.values())
    cleanup_sites = 0
    lsda_confirmed_cleanup = 0
    lsda_nested_act0 = 0
    unwind_only_targets: Set[int] = set()
    unwind_only_l6_game_addrs: List[int] = []
    unwind_only_l6_total = 0
    for tgt, sites in direct_call_sites.items():
        cs_cnt = 0
        for u_lo, pc in sites:
            ml = min_lpad.get(u_lo)
            if ml is not None and pc >= ml:
                cs_cnt += 1
                cleanup_sites += 1
                # Cross-check exact LSDA call-site table: lp==None / outside_cs / action!=0 (panic_in_cleanup abort)
                # are confirmed unwind/cleanup calls; only lp!=None & action==0 could be nested try code.
                hit_act0 = False
                for cs_s, cs_e, lp, act in lsda_entries.get(u_lo, ()):
                    if cs_s <= pc < cs_e:
                        if lp is not None and act == 0:
                            hit_act0 = True
                        break
                if hit_act0:
                    lsda_nested_act0 += 1
                else:
                    lsda_confirmed_cleanup += 1
        if sites and cs_cnt == len(sites):
            unwind_only_targets.add(tgt)
            if tgt in truth_l6 and truth_l6[tgt]["family"] is not None:
                unwind_only_l6_total += 1
                if truth_l6[tgt]["family"] == "game":
                    unwind_only_l6_game_addrs.append(tgt)
    unwind_only_l6_game_addrs.sort()
    unwind_only_l6_game = len(unwind_only_l6_game_addrs)
    unwind_game_tag = ",".join(f"{a:#x}" for a in unwind_only_l6_game_addrs) or "none"
    emit(
        "metric", "F5_exception_cleanup", "unwind_tail_call_sites",
        "all_direct_sites", "all", f"fdes_with_lpad={len(min_lpad)}/{len(fde_lsda)}",
        cleanup_sites, tot_dir_sites,
        (
            f"unwind_only_targets={len(unwind_only_targets)};"
            f"l6_game_in_unwind_only={unwind_only_l6_game}/{unwind_only_l6_total};"
            f"lsda_confirmed={lsda_confirmed_cleanup}/{cleanup_sites};act0_nested={lsda_nested_act0}"
        ),
        "观测",
        (
            f"Direct call sites in LSDA unwind tails (pc >= min_lpad; "
            f"{100.0 * lsda_confirmed_cleanup / cleanup_sites:.2f}% LSDA-confirmed lp=0 or panic_in_cleanup abort); "
            f"{unwind_only_l6_total - unwind_only_l6_game}/{unwind_only_l6_total} unwind-only L6 targets are na:* cleanup + {unwind_only_l6_game} explicit Drop ({unwind_game_tag})"
        ),
    )

    # ---- Factor 6: Duplicate edges / multiset / Gauss-Seidel order dependence ----
    lab_gs = run_prop(nbr_undir, seeds_curr, mode="gs")
    lab_gs_rev = run_prop(nbr_undir, seeds_curr, mode="gs", order=list(reversed(list(nbr_undir.keys()))))
    lab_jac = run_prop(nbr_undir, seeds_curr, mode="jacobi")
    lab_ms = run_prop(nbr_multiset, seeds_curr, mode="jacobi")
    unk_l5 = {int(r["addr"], 16) for r in r_l5 if r["cls"] == gt.CLS_UNK}
    gs_jac_diffs = [a for a in unk_l5 if lab_gs.get(a) != lab_jac.get(a)]
    gs_rev_diffs = [a for a in unk_l5 if lab_gs.get(a) != lab_gs_rev.get(a)]
    set_ms_diffs = [a for a in unk_l5 if lab_jac.get(a) != lab_ms.get(a)]
    gs_jac_flips = [a for a in gs_jac_diffs if a in lab_gs and a in lab_jac]
    gs_rev_flips = [a for a in gs_rev_diffs if a in lab_gs and a in lab_gs_rev]
    set_ms_flips = [a for a in set_ms_diffs if a in lab_jac and a in lab_ms]
    emit(
        "metric", "F6_duplicate_edges_order", "gauss_seidel_vs_jacobi",
        "post_l5_unknowns", "all", f"diffs={len(gs_jac_diffs)}",
        len(gs_jac_diffs), len(unk_l5),
        f"class_flips={len(gs_jac_flips)};fwd_vs_rev_diffs={len(gs_rev_diffs)};fwd_vs_rev_flips={len(gs_rev_flips)}",
        "观测",
        "In-place Gauss-Seidel L4 propagation differs from synchronous Jacobi and depends on dict traversal order",
    )
    emit(
        "metric", "F6_duplicate_edges_order", "multiset_vs_unique_caller",
        "post_l5_unknowns", "all", f"diffs={len(set_ms_diffs)}",
        len(set_ms_diffs), len(unk_l5),
        f"class_flips={len(set_ms_flips)};extra_multiset={sum(1 for a in set_ms_diffs if a in lab_ms and a not in lab_jac)}",
        "观测",
        "Call-site multiset voting creates false majorities and artificially satisfies min_edges=2 from single multi-site callers",
    )

    # ---- Factor 7: L4 <-> L5 interaction & Holdout Benchmarks ----
    # Overwrite bug check: L5 overwriting L2/L3 hard layers
    l5_overwrites = [
        (b["addr"], b["layer"], b["cls"], a["cls"], a["sub"])
        for b, a in zip(base_rows, r_l5)
        if b["layer"] in ("L2-struct", "L3-str") and b["cls"] != gt.CLS_UNK and a["layer"] == "L5-region"
    ]
    emit(
        "metric", "F7_l4_l5_interaction", "l5_overwrites_l2_l3",
        "all_13263", "all", f"overwritten={len(l5_overwrites)}",
        len(l5_overwrites), sum(1 for b in base_rows if b["layer"] in ("L2-struct", "L3-str") and b["cls"] != gt.CLS_UNK),
        "addrs=" + (",".join(x[0] for x in l5_overwrites) or "-"), "观测",
        "L5 cannot overwrite an assigned L2/L3 family, even when the region votes game",
    )

    # Benchmark A: Independent L6 + T93 natural holdout (base=unknown, non-dup)
    eval_l6 = {
        a: d["family"]
        for a, d in truth_l6.items()
        if d["family"] is not None and base_map[a]["cls"] == gt.CLS_UNK
    }

    def eval_preds(
        bid: str,
        fid: str,
        pred_map: Dict[int, Optional[str]],
        eval_dict: Dict[int, str],
        desc: str,
    ) -> None:
        cov_n = ok_n = g_tp = g_fp = g_fn = 0
        for a, tf in eval_dict.items():
            pf = pred_map.get(a)
            if pf is not None:
                cov_n += 1
                if pf == tf:
                    ok_n += 1
            if pf == "game" and tf == "game":
                g_tp += 1
            elif pf == "game" and tf != "game":
                g_fp += 1
            elif pf != "game" and tf == "game":
                g_fn += 1
        g_prec = 100.0 * g_tp / max(g_tp + g_fp, 1)
        g_rec = 100.0 * g_tp / max(g_tp + g_fn, 1)
        emit(
            "metric", fid, bid, f"holdout_N={len(eval_dict)}", "all",
            f"cov={cov_n}/{len(eval_dict)}", ok_n, cov_n,
            f"game_P={g_tp}/{g_tp+g_fp}({g_prec:.1f}%);game_R={g_tp}/{g_tp+g_fn}({g_rec:.1f}%)",
            "观测", desc,
        )

    eval_preds(
        "l6_holdout_L5_only", "F7_l4_l5_interaction",
        {a: gt.family_of(l5_map[a]) for a in eval_l6}, eval_l6,
        "L5 64KiB region prior alone on independent no-Location L6+T93 holdout (severe observability bias)",
    )
    eval_preds(
        "l6_holdout_L4_only_hard", "F7_l4_l5_interaction",
        {a: gt.family_of(l4only_map[a]) for a in eval_l6}, eval_l6,
        "L4 call-graph propagation from L1-L3 hard seeds only (without L5 seeds)",
    )
    eval_preds(
        "l6_holdout_L5_then_L4_curr", "F7_l4_l5_interaction",
        {a: gt.family_of(l5l4_map[a]) for a in eval_l6}, eval_l6,
        "Current global_triage pipeline (L5 feeds into L4 seeds -> amplifies L5 region:game false positives)",
    )
    eval_preds(
        "l6_holdout_L4_then_L5_isolated", "F7_l4_l5_interaction",
        {a: gt.family_of(l4l5_map[a]) for a in eval_l6}, eval_l6,
        "L4 (hard seeds only) followed by L5 on remaining unknowns without L5->L4 feedback",
    )

    # Edge-model ablations on independent L6+T93 holdout (hard seeds, synchronous Jacobi)
    for bid, fid, nbr_m, desc in (
        ("l6_ablation_undir_jacobi", "F6_duplicate_edges_order", nbr_undir, "Direct undirected unique-neighbor (Jacobi, hard seeds)"),
        ("l6_ablation_multiset_jacobi", "F6_duplicate_edges_order", nbr_multiset, "Direct undirected call-site multiset (Jacobi, hard seeds)"),
        ("l6_ablation_callers_only", "F6_duplicate_edges_order", nbr_callers_only, "Directed callers-only (asymmetric game->lib DAG destroys precision)"),
        ("l6_ablation_callees_only", "F6_duplicate_edges_order", nbr_callees_only, "Directed callees-only (100% game precision: only game calls game)"),
        ("l6_ablation_no_unwind", "F5_exception_cleanup", nbr_no_unwind, "Direct undirected minus LSDA unwind-tail call sites"),
        ("l6_ablation_plus_got", "F2_indirect_got_vtable", nbr_plus_got, "Direct undirected plus GOT indirect call edges"),
        ("l6_ablation_plus_tail", "F3_tail_calls_boundaries", nbr_plus_tail, "Direct undirected plus cross-FDE direct tail jumps"),
    ):
        lab = run_prop(nbr_m, seeds_hard, mode="jacobi")
        eval_preds(bid, fid, {a: lab.get(a) for a in eval_l6}, eval_l6, desc)

    # Benchmark B: Stratified 5-fold masked holdout on ALL L1-location functions (N=3,005)
    l1_nodes = sorted(
        int(r["addr"], 16)
        for r in base_rows
        if r["layer"] == "L1-location" and gt.family_of(r) is not None
    )
    by_fam: Dict[str, List[int]] = collections.defaultdict(list)
    for a in l1_nodes:
        by_fam[gt.family_of(base_map[a])].append(a)
    folds: List[Set[int]] = [set() for _ in range(5)]
    for _fam, addrs in sorted(by_fam.items()):
        for idx_i, a in enumerate(addrs):
            folds[idx_i % 5].add(a)
    l1_truth = {a: gt.family_of(base_map[a]) for a in l1_nodes}

    for vname, fid, desc in (
        ("L5-only", "F7_l4_l5_interaction", "5-fold masked L1-location holdout: L5-only (deceptively high 96% due to Location selection bias)"),
        ("L4-only(hard)", "F7_l4_l5_interaction", "5-fold masked L1-location holdout: L4 hard-seeds only"),
        ("L5->L4(curr)", "F7_l4_l5_interaction", "5-fold masked L1-location holdout: current L5->L4 pipeline"),
        ("L4-callees-only", "F6_duplicate_edges_order", "5-fold masked L1-location holdout: directed callees-only (100% game precision)"),
        ("L4+GOT", "F2_indirect_got_vtable", "5-fold masked L1-location holdout: direct + GOT indirect edges"),
    ):
        pred_all: Dict[int, Optional[str]] = {}
        for fi in range(5):
            masked = folds[fi]
            m_rows = [
                dict(addr=r["addr"], cls=gt.CLS_UNK, sub="masked", layer="L-none", evid="")
                if int(r["addr"], 16) in masked
                else dict(r)
                for r in base_rows
            ]
            if vname in ("L5-only", "L5->L4(curr)"):
                gt.apply_region_prior(m_rows, verbose=False)
            if vname == "L5-only":
                for r in m_rows:
                    a = int(r["addr"], 16)
                    if a in masked and r["cls"] != gt.CLS_UNK:
                        pred_all[a] = gt.family_of(r)
            else:
                s_layers = gt.HARD_LAYERS + (("L5-region",) if vname == "L5->L4(curr)" else ())
                sd = {
                    int(r["addr"], 16): gt.family_of(r)
                    for r in m_rows
                    if r["layer"] in s_layers and gt.family_of(r)
                }
                nbr_use = {
                    "L4-only(hard)": nbr_undir,
                    "L5->L4(curr)": nbr_undir,
                    "L4-callees-only": nbr_callees_only,
                    "L4+GOT": nbr_plus_got,
                }[vname]
                lab = run_prop(nbr_use, sd, mode="gs" if vname in ("L4-only(hard)", "L5->L4(curr)") else "jacobi")
                for r in m_rows:
                    a = int(r["addr"], 16)
                    if a not in masked:
                        continue
                    if vname == "L5->L4(curr)" and r["cls"] != gt.CLS_UNK:
                        pred_all[a] = gt.family_of(r)
                    elif a in lab:
                        pred_all[a] = lab[a]
        eval_preds("l1_5fold_" + re.sub(r"[^A-Za-z0-9]+", "_", vname).strip("_"), fid, pred_all, l1_truth, desc)

    # ---- Factor 8: Incremental L6 Cascade Impact ----
    r_curr_full = copy.deepcopy(r_l5l4)
    for r in r_curr_full:
        a = int(r["addr"], 16)
        if a in truth_l6:
            r["cls"] = truth_l6[a]["cls"]
            r["sub"] = truth_l6[a]["sub"]
    non_l6 = {int(r["addr"], 16) for r in r_curr_full if int(r["addr"], 16) not in truth_l6}
    curr_non_l6 = {int(r["addr"], 16): r["cls"] for r in r_curr_full if int(r["addr"], 16) in non_l6}

    def reg_winners(rows_in: List[Dict[str, str]]) -> Dict[int, Optional[str]]:
        vv: Dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
        for r in rows_in:
            if r["layer"] in gt.HARD_LAYERS and gt.family_of(r):
                vv[int(r["addr"], 16) // gt.REGION][gt.family_of(r)] += 1
        out_w: Dict[int, Optional[str]] = {}
        for reg, c in vv.items():
            tot = sum(c.values())
            fam, cnt = c.most_common(1)[0]
            out_w[reg] = fam if (tot >= gt.REGION_MIN and cnt / tot >= gt.REGION_MAJORITY) else None
        return out_w

    base_reg_w = reg_winners(base_rows)
    wave_43c_cls: Dict[int, str] = {}
    for max_w, wlabel in (
        (1, "cascade_wave1_prev1_t93"),
        (2, "cascade_wave2_plus_audit194"),
        (3, "cascade_wave3_plus_unknown_bc"),
        (4, "cascade_wave4_plus_v2"),
    ):
        r_sim = copy.deepcopy(base_rows)
        inj = 0
        for r in r_sim:
            a = int(r["addr"], 16)
            if a in truth_l6 and truth_l6[a]["wave"] <= max_w:
                r["cls"] = truth_l6[a]["cls"]
                r["sub"] = truth_l6[a]["sub"]
                r["layer"] = "L1-location"
                inj += 1
        sim_reg_w = reg_winners(r_sim)
        reg_flips = sum(
            1 for reg in set(base_reg_w) | set(sim_reg_w) if base_reg_w.get(reg) != sim_reg_w.get(reg)
        )
        gt.apply_region_prior(r_sim, verbose=False)
        gt.apply_propagation(r_sim, data, verbose=False)
        sim_map = {int(r["addr"], 16): r for r in r_sim}
        unk_to_cls = cls_to_unk = cls_to_cls = 0
        for a in non_l6:
            o_c = curr_non_l6[a]
            n_c = sim_map[a]["cls"]
            if o_c != n_c:
                if o_c == gt.CLS_UNK:
                    unk_to_cls += 1
                elif n_c == gt.CLS_UNK:
                    cls_to_unk += 1
                else:
                    cls_to_cls += 1
        tot_chg = unk_to_cls + cls_to_unk + cls_to_cls
        wave_43c_cls[max_w] = sim_map[0x43C3C0]["cls"]
        c_43c = sim_map[0x43C3C0]["cls"] + "/" + sim_map[0x43C3C0]["layer"]
        emit(
            "metric", "F8_l6_cascade", wlabel, f"non_l6_N={len(non_l6)}", "all",
            f"injected={inj};0x43c3c0={c_43c}", tot_chg, len(non_l6),
            f"unk2cls={unk_to_cls};cls2unk={cls_to_unk};cls2cls={cls_to_cls};reg_flips={reg_flips}",
            "观测",
            f"Non-L6 classification cascade when L6 waves 1..{max_w} are injected as hard seeds before L5 & L4",
        )

    # ---- Concrete Counterexamples (covering ALL 8 bias factors, 100% live-computed!) ----
    gs_flip_addr = min(gs_jac_flips) if gs_jac_flips else min(gs_jac_diffs)
    require(bool(gs_rev_flips), "expected at least one forward-vs-reverse Gauss-Seidel class flip")
    gs_rev_flip_addr = min(gs_rev_flips)
    ms_flip_addr = min(set_ms_flips) if set_ms_flips else min(set_ms_diffs)
    unwind_fp_cands = sorted(
        a for a in unwind_only_targets
        if a in eval_l6 and eval_l6[a] != "game" and gt.family_of(l5l4_map[a]) == "game"
    )
    require(bool(unwind_fp_cands), "expected at least one 100%-unwind-tail false-game counterexample")
    unwind_fp_addr = unwind_fp_cands[0]

    # Live computation for 0x3b7dd0 (off-denominator FDE severed direct edges)
    in_denom_3b7dd0 = 0x3B7DD0 in starts_set
    require(not in_denom_3b7dd0, "expected 0x3b7dd0 to be off-denominator")
    callees_3b7dd0 = sorted(
        tgt for tgt, cs in callers.items() if 0x3B7DD0 in cs and tgt in starts_set
    )
    sites_3b7dd0 = sum(
        cs.count(0x3B7DD0) for tgt, cs in callers.items() if 0x3B7DD0 in cs and tgt in starts_set
    )
    require(len(callees_3b7dd0) > 0, "expected severed in-denom callees from 0x3b7dd0")

    # Live computation for 0x4362f0 (4-way ICF Callable::from_object_method)
    callers_436 = direct_caller_fns.get(0x4362F0, ())
    game_callers_436 = sum(1 for c in callers_436 if gt.family_of(l5_map[c]) == "game")

    # Live computation for 0x43c3c0 (Wave 3 cascade & unwind/GOT/direct telemetry)
    sites_43c = direct_call_sites.get(0x43C3C0, ())
    unwind_43c = sum(1 for u, pc in sites_43c if u in min_lpad and pc >= min_lpad[u])
    got_callees_43c = sorted(
        {tgt for tgt, sites in indirect_call_sites.items() for u, _pc, _sl, _m in sites if u == 0x43C3C0}
    )
    dir_callees_43c = sorted({tgt for tgt, cs in callers.items() if 0x43C3C0 in cs})

    # Live verification of zero-direct-call & L5-overwrite counterexample preconditions
    require(not callers.get(0x4B9490) and not indirect_call_sites.get(0x4B9490), "expected 0 direct/GOT calls on 0x4b9490")
    require(not callers.get(0x438220), "expected 0 direct calls on 0x438220")
    require(not callers.get(0x4AF928), "expected 0 direct calls on 0x4af928")
    require(not any(0x537C80 in cs for cs in callers.values()), "expected 0 outgoing direct calls from 0x537c80")
    require(not l5_overwrites, f"L5 overwrote L2/L3 assignments: {l5_overwrites}")
    # Reconstruct the pre-fix guard independently from the raw region votes.
    old_conflicts = [
        a for a, row in base_map.items()
        if row["layer"] in ("L2-struct", "L3-str") and gt.family_of(row) not in (None, "game")
        and l5_good.get(a // gt.REGION) == "game"
    ]
    require(old_conflicts == [0x5186C0], f"unexpected historical region conflicts: {old_conflicts}")
    require(l5_map[0x5186C0] == base_map[0x5186C0] and truth_l6[0x5186C0]["family"] == "game",
            "expected L5 to preserve the L2 false positive until the L6 correction")

    # Live computation for ms_flip_addr (multiset vs unique-caller vote breakdown)
    ms_votes_set = collections.Counter(seeds_curr[n] for n in nbr_undir[ms_flip_addr] if n in seeds_curr)
    ms_votes_mul = collections.Counter(seeds_curr[n] for n in nbr_multiset[ms_flip_addr] if n in seeds_curr)

    counterexamples = [
        (
            "F1_call_sites_vs_callers", "ce_max_site_inflation", f"{max_ratio[1]:#x}",
            str(truth_l6.get(max_ratio[1], {}).get("family") or gt.family_of(base_map[max_ratio[1]]) or "unknown"),
            f"sites={max_ratio[2]}/fns={max_ratio[3]}", max_ratio[2], max_ratio[3],
            f"ratio={max_ratio[0]:.1f}x", "观测",
            f"Extreme site-vs-caller inflation: {max_ratio[2]} direct call sites all originating from {max_ratio[3]} single caller function",
        ),
        (
            "F2_indirect_got_vtable", "ce_lea_only_signal_handler", "0x4b9490",
            "game", f"dir=0;got=0;lea={len(lea_to_code.get(0x4b9490, ()))}",
            0, len(lea_to_code.get(0x4b9490, ())),
            f"l5l4={l5l4_map[0x4b9490]['cls']}", "观测",
            "backtracer::signal_handler has 0 direct/GOT calls; only RIP-relative lea at 0x3a2e2b -> libc::signal",
        ),
        (
            "F2_indirect_got_vtable", "ce_got_only_crash_reporter", "0x438220",
            "game", f"dir=0;got={len(indirect_call_sites.get(0x438220, ()))};slots={len(funcs[0x438220]['slots'])}",
            0, len(indirect_call_sites.get(0x438220, ())),
            f"l5l4={l5l4_map[0x438220]['cls']}", "观测",
            "GraphwarCrashReporter::send_pending_report incoming GOT caller 0x9bb918 invisible to L4 (L4 saw only outgoing callees)",
        ),
        (
            "F2_indirect_got_vtable", "ce_got_only_assert_failed", "0x4af928",
            "std", f"dir=0;got={len(indirect_call_sites.get(0x4af928, ()))};slots={len(funcs[0x4af928]['slots'])}",
            0, len(indirect_call_sites.get(0x4af928, ())),
            f"l4only={l4only_map[0x4af928]['cls']};l5l4={l5l4_map[0x4af928]['cls']}/{l5l4_map[0x4af928]['sub']}", "观测",
            "#209 assert_failed has 0 direct callers, 2 GOT callers (0x9bbfd8), 0 direct callees -> isolated (unknown) in L4, then poisoned to real-missing/region:game by L5 region 0x4a0000",
        ),
        (
            "F3_tail_calls_boundaries", "ce_tail_jmp_cursor_read_until", "0x537c80",
            "std", f"dir_calls_out=0;tail_jmps_out={len(tail_edges_in.get(0x537c80, ()))}",
            len(tail_edges_in.get(0x537c80, ())), 1,
            f"slots={len(funcs[0x537c80]['slots'])};l5l4={l5l4_map[0x537c80]['cls']}", "观测",
            "5B thunk <Cursor<Vec<u8>> as BufRead>::read_until tail-jumps 0x58e370; invisible to call-only scanner",
        ),
        (
            "F3_tail_calls_boundaries", "ce_off_denom_caller_severed", "0x3b7dd0",
            "third", f"in_ghidra_13263=false;callees_in_denom={len(callees_3b7dd0)};sites={sites_3b7dd0}",
            len(callees_3b7dd0), len(callees_3b7dd0),
            "children=" + ",".join(f"{x:#x}" for x in callees_3b7dd0), "观测",
            f"Off-denominator FDE drop_in_place<RcInner<RefCell<GraphwarBackend>>> has all {len(callees_3b7dd0)} in-denom direct callees ({sites_3b7dd0} sites) dropped by _adjacency",
        ),
        (
            "F4_icf_folding", "ce_icf_3type_arc_drop_slow", "0x43d1c0",
            "std", f"got_sites={len(indirect_call_sites.get(0x43d1c0, ()))};got_fns={len(indirect_caller_fns.get(0x43d1c0, ()))}",
            len(indirect_caller_fns.get(0x43d1c0, ())), len(indirect_call_sites.get(0x43d1c0, ())),
            f"l5l4={l5l4_map[0x43d1c0]['cls']};types=3(game+std+3rd)", "观测",
            "3-type closed ICF Arc<Mutex<bool>|Mutex<ConnectionState>|u16>::drop_slow spans game, std, and clap_builder",
        ),
        (
            "F4_icf_folding", "ce_icf_6type_rawvec_grow_one", "0x460c20",
            "std", f"got_sites={len(indirect_call_sites.get(0x460c20, ()))};got_fns={len(indirect_caller_fns.get(0x460c20, ()))}",
            len(indirect_caller_fns.get(0x460c20, ())), len(indirect_call_sites.get(0x460c20, ())),
            f"l5l4={l5l4_map[0x460c20]['cls']};types=6(game+gdext+3rd)", "观测",
            "6-type closed ICF RawVec<T>::grow_one spans game, gdext Gd<Button>, minimp4 CString, and Vector2D<f64>",
        ),
        (
            "F4_icf_folding", "ce_icf_4way_callable_false_game", "0x4362f0",
            "gdext", f"l5l4={l5l4_map[0x4362f0]['cls']}/{l5l4_map[0x4362f0]['sub']}",
            game_callers_436, len(callers_436),
            f"l4only={l4only_map[0x4362f0]['cls']};sites={len(callers.get(0x4362f0, ()))}", "观测",
            f"4-way ICF Callable::from_object_method falsely propagated as real-missing/prop:game by {game_callers_436}/{len(callers_436)} game-labeled callers ({len(callers.get(0x4362f0, ()))} sites)",
        ),
        (
            "F5_exception_cleanup", "ce_unwind_only_false_game", f"{unwind_fp_addr:#x}",
            str(eval_l6[unwind_fp_addr]), f"l5l4={l5l4_map[unwind_fp_addr]['cls']}/{l5l4_map[unwind_fp_addr]['sub']}",
            len(direct_call_sites.get(unwind_fp_addr, ())), len(direct_call_sites.get(unwind_fp_addr, ())),
            f"truth={truth_l6[unwind_fp_addr]['cls']}/{truth_l6[unwind_fp_addr]['sub']}", "观测",
            "100% unwind-tail target (every direct call sits at pc >= min_lpad) falsely classified as game by L5->L4",
        ),
        (
            "F6_duplicate_edges_order", "ce_gauss_seidel_order_flip", f"{gs_flip_addr:#x}",
            str(truth_l6.get(gs_flip_addr, {}).get("family") or "unknown"),
            f"gs={lab_gs.get(gs_flip_addr)};jacobi={lab_jac.get(gs_flip_addr)}",
            1, 1,
            f"gs_rev={lab_gs_rev.get(gs_flip_addr)}", "观测",
            "Concrete node whose L4 family flips between in-place Gauss-Seidel and synchronous Jacobi propagation",
        ),
        (
            "F6_duplicate_edges_order", "ce_gauss_seidel_fwd_rev_flip", f"{gs_rev_flip_addr:#x}",
            str(truth_l6.get(gs_rev_flip_addr, {}).get("family") or "unknown"),
            f"gs_fwd={lab_gs.get(gs_rev_flip_addr)};gs_rev={lab_gs_rev.get(gs_rev_flip_addr)}",
            1, 1,
            f"jacobi={lab_jac.get(gs_rev_flip_addr)}", "观测",
            "Concrete node whose L4 family flips solely from reversing dict iteration order in Gauss-Seidel propagation",
        ),
        (
            "F6_duplicate_edges_order", "ce_multiset_false_majority", f"{ms_flip_addr:#x}",
            str(truth_l6.get(ms_flip_addr, {}).get("family") or "unknown"),
            f"set={lab_jac.get(ms_flip_addr)};multiset={lab_ms.get(ms_flip_addr)}",
            len(callers.get(ms_flip_addr, ())), max(len(direct_caller_fns.get(ms_flip_addr, ())), 1),
            (
                f"sites={len(callers.get(ms_flip_addr, ()))};fns={len(direct_caller_fns.get(ms_flip_addr, ()))};"
                f"r1_set={dict(sorted(ms_votes_set.items()))};r1_ms={dict(sorted(ms_votes_mul.items()))}"
            ),
            "观测",
            "Concrete node whose L4 majority flips when duplicate call sites are counted instead of unique neighbors",
        ),
        (
            "F7_l4_l5_interaction", "ce_l5_preserves_l2_struct", "0x5186c0",
            str(truth_l6[0x5186C0]["family"]),
            f"base={base_map[0x5186c0]['cls']}/{base_map[0x5186c0]['layer']}->l5={l5_map[0x5186c0]['cls']}/{l5_map[0x5186c0]['sub']}",
            1, 1,
            f"reg=0x510000;borrow_sites={len(funcs[0x5186c0]['borrow'])}", "观测",
            "Before the fix, 0x5186c0 was overwritten by region:game. L5 now preserves L2-struct na:gdext-glue until L6 corrects this G2 false positive (GraphwarModeManager::new)",
        ),
        (
            "F7_l4_l5_interaction", "ce_l5_seeded_l4_poison_serde", "0x37f7f0",
            "third", f"l4only={l4only_map[0x37f7f0]['cls']}/{l4only_map[0x37f7f0]['sub']}->l5l4={l5l4_map[0x37f7f0]['cls']}/{l5l4_map[0x37f7f0]['sub']}",
            len(direct_caller_fns.get(0x37f7f0, ())), len(callers.get(0x37f7f0, ())),
            f"l5={l5_map[0x37f7f0]['cls']};truth=na:other/spec:serde-json", "观测",
            "L5->L4 error amplification: L4-only correctly labels 0x37f7f0 na:other/prop:third, but L5-region seeds flip it to false real-missing/prop:game",
        ),
        (
            "F8_l6_cascade", "ce_0x43c3c0_false_prop_game_cascade", "0x43c3c0",
            "third", f"curr={l5l4_map[0x43c3c0]['cls']}/{l5l4_map[0x43c3c0]['sub']}->wave3={wave_43c_cls[3]}",
            unwind_43c, len(sites_43c),
            (
                f"unwind_sites={unwind_43c}/{len(sites_43c)};"
                f"got_callees={','.join(f'{x:#x}' for x in got_callees_43c)};"
                f"dir_callees={','.join(f'{x:#x}' for x in dir_callees_43c)}"
            ),
            "观测",
            "drop_in_place<std::io::Error> CGU copy #3 falsely prop:game (2/3 game); Wave-3 resolving _Unwind_Resume breaks false majority",
        ),
    ]
    for ce in counterexamples:
        emit("counterexample", *ce)

    return rows_out


def render_tsv(rows: Sequence[Dict[str, str]]) -> str:
    lines = [
        "# v3_task_g1_holdout.tsv -- Campaign v3 Task G1 Call-Graph Attribution Bias Holdout & Counterexamples",
        "# Generated and verified by: re/tools/v3_task_g1_callgraph_bias.py --check",
        "# Zero circularity with global_triage.tsv; zero .agent-work/ dependency; passes python -O.",
        "\t".join(TSV_COLS),
    ]
    for r in rows:
        lines.append("\t".join(r[c] for c in TSV_COLS))
    return "\n".join(lines) + "\n"


def check_self_no_assert() -> None:
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"), filename=str(__file__))
    bad = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Assert)]
    require(not bad, f"{Path(__file__).name}: forbidden ast.Assert at lines {bad}")


def run_negative_control(rows: Sequence[Dict[str, str]]) -> None:
    """Prove serialized TSV tamper modes (cell, header, extra/reordered cols, row drop/swap) are rejected."""
    base_tsv = render_tsv(rows)
    base_lines = base_tsv.splitlines()
    hdr_idx = next(i for i, ln in enumerate(base_lines) if ln.strip() and not ln.startswith("#"))

    def mutate_text_case(label: str, bad_text: str) -> None:
        caught = False
        try:
            parsed = parse_tsv_text(bad_text, expected_cols=TSV_COLS, src_name=label)
            compare_rows(rows, parsed)
        except BiasBenchError:
            caught = True
        require(caught, f"negative control failed to reject {label}")

    # 1-3: Single-cell mutations (numerator, evidence_grade, detail)
    for col, val in (
        ("numerator", str(int(rows[0]["numerator"]) + 1)),
        ("evidence_grade", "逐位"),
        ("detail", "tampered detail"),
    ):
        mutated = [dict(r) for r in rows]
        mutated[0][col] = val
        mutate_text_case(f"cell_{col}", render_tsv(mutated))

    # 4: Mutated header column name
    l_hdr = list(base_lines)
    hc = l_hdr[hdr_idx].split("\t")
    hc[0] = "bogus_col"
    l_hdr[hdr_idx] = "\t".join(hc)
    mutate_text_case("header_rename", "\n".join(l_hdr) + "\n")

    # 5: Extra appended column on header + rows
    l_extra = list(base_lines)
    for i in range(hdr_idx, len(l_extra)):
        l_extra[i] += "\textra"
    mutate_text_case("extra_column", "\n".join(l_extra) + "\n")

    # 6: Reordered columns
    l_reord = list(base_lines)
    for i in range(hdr_idx, len(l_reord)):
        cs = l_reord[i].split("\t")
        cs[0], cs[1] = cs[1], cs[0]
        l_reord[i] = "\t".join(cs)
    mutate_text_case("reordered_columns", "\n".join(l_reord) + "\n")

    # 7: Trailing tab on data row
    l_tab = list(base_lines)
    l_tab[hdr_idx + 1] += "\tgarbage"
    mutate_text_case("trailing_tab", "\n".join(l_tab) + "\n")

    # 8: Deleted row
    l_del = list(base_lines)
    del l_del[hdr_idx + 1]
    mutate_text_case("deleted_row", "\n".join(l_del) + "\n")

    # 9: Swapped rows
    l_swap = list(base_lines)
    l_swap[hdr_idx + 1], l_swap[hdr_idx + 2] = l_swap[hdr_idx + 2], l_swap[hdr_idx + 1]
    mutate_text_case("swapped_rows", "\n".join(l_swap) + "\n")


def compare_rows(expected: Sequence[Dict[str, str]], actual: Sequence[Dict[str, str]]) -> None:
    require(
        len(expected) == len(actual),
        f"row count mismatch: live={len(expected)} vs tsv={len(actual)}",
    )
    for idx, (e, a) in enumerate(zip(expected, actual), 1):
        for col in TSV_COLS:
            require(
                col in a and e[col] == a[col],
                f"row {idx} ({e['benchmark_id']}) col {col} mismatch: live={e[col]!r} vs tsv={a.get(col)!r}",
            )


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap_cli = argparse.ArgumentParser(description="Call-Graph Attribution Bias Holdout & Verifier (Task G1)")
    ap_cli.add_argument("--write", action="store_true", help="Write re/fixtures/v3_task_g1_holdout.tsv")
    ap_cli.add_argument("--check", action="store_true", help="Recompute live and verify v3_task_g1_holdout.tsv")
    ap_cli.add_argument("--report", action="store_true", help="Print formatted summary tables")
    ap_cli.add_argument("--tsv", type=Path, default=TSV_PATH, help="Fixture TSV path (default: v3_task_g1_holdout.tsv)")
    args = ap_cli.parse_args(argv)

    if not (args.write or args.check or args.report):
        args.check = True

    check_self_no_assert()
    ref_dir = find_reference_dir()
    live_rows = compute_benchmark(ref_dir)

    if args.write:
        args.tsv.write_text(render_tsv(live_rows), encoding="utf-8")
        print(f"Wrote {len(live_rows)} rows to {args.tsv}")

    if args.report:
        print("=== Campaign v3 Task G1: Call-Graph Attribution Bias Summary ===")
        for r in live_rows:
            print(
                f"[{r['record_type']:14s}] {r['factor_id']:24s} | {r['benchmark_id']:32s} | "
                f"{r['addr_or_scope']:14s} | {r['pred_or_value']:28s} | "
                f"{r['numerator']}/{r['denominator']} ({r['rate_pct']}%) | {r['extra_metric']}"
            )

    if args.check:
        require(args.tsv.is_file(), f"missing fixture {args.tsv}; run with --write first")
        disk_rows = read_tsv_dicts(args.tsv, expected_cols=TSV_COLS)
        compare_rows(live_rows, disk_rows)
        run_negative_control(live_rows)
        n_m = sum(1 for r in live_rows if r["record_type"] == "metric")
        n_c = sum(1 for r in live_rows if r["record_type"] == "counterexample")
        factors = len({r["factor_id"] for r in live_rows})
        print(
            f"OK v3_task_g1_callgraph_bias: {len(live_rows)} rows verified live "
            f"({n_m} metrics + {n_c} counterexamples across {factors}/8 bias factors; "
            f"0 ast.Assert; 0 .agent-work deps; 9/9 negative controls passed)"
        )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BiasBenchError as exc:
        print(f"FAIL v3_task_g1_callgraph_bias: {exc}", file=sys.stderr)
        sys.exit(1)
