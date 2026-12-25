#!/usr/bin/env python3
"""Campaign v3 in-denominator formal verdict loaders for global_triage.py.

Loads strictly binary-verified (`逐位` / `观测`) formal verdicts from the 12
Campaign v3 in-denominator ledgers (Tasks B1, C1-C4, D, E1-E14 -> 1,632 rows)
plus the 34 binary-verified critical wrong-symbol errata from Task A3
(`L6-v3-a3-errata`, superseding broken `L6-v2-{e2,e13}` rows while leaving
all 12 frozen `v2_task_*.{tsv,py}` historical files untouched).

Rules enforced at load time (zero `assert` statements; safe under `python -O`):
- Strictly excludes the 121 `verdict=unknown` rows (`E_net` 118 + `E_clap` 3).
- Strictly excludes all off-denominator FDE ledgers (`v3_task_f1_hrest_2hop.tsv`,
  `v3_task_f2_hrest_rest.tsv`).
- Rejects any duplicate or unexpected collision with `cov`, `T93`, or prior L6
  layers (except the exact 34 `L6-v3-a3-errata` addresses).
"""

from __future__ import annotations

import csv
import os
from typing import Dict, Set, Tuple

CLS_STD = "na:std-mono"
CLS_GDX = "na:gdext-glue"
CLS_OTHER = "na:other"
ALLOWED_CLS = frozenset({CLS_STD, CLS_GDX, CLS_OTHER})
ALLOWED_GRADES = frozenset({"逐位", "观测"})

# Mapping of family names to normalized `sub` tags for E-ledgers without `proposed_sub`
V3_CPPABI_FAMILY_SUB: Dict[str, str] = {
    "libcxxabi_demangle": "dep:libc++abi",
    "libcxxabi_rtti_eh": "dep:libc++abi",
    "libunwind_runtime": "dep:libunwind",
    "compiler_builtins_libm": "spec-std",
}

V3_NET_FAMILY_SUB: Dict[str, str] = {
    "std_mono": "spec-std",
    "http_reqwest_hyper_net": "dep:reqwest",
    "tiny_http_net": "dep:tiny_http",
    "rustls_webpki_tls": "dep:rustls",
    "bytes_alloc_collections": "dep:bytes",
    "neli_netlink": "dep:neli",
    "url_encoding_net": "third-party",
    "tracing_log_diag": "dep:tracing",
    "tokio_mio_async_net": "dep:tokio",
}

V3_CLAP_FAMILY_SUB: Dict[str, str] = {
    "clap_builder": "dep:clap",
    "clap_lex": "dep:clap",
    "anstream": "dep:anstream",
    "regex_syntax": "dep:regex",
    "unicode_normalization": "third-party",
    "std_raw_vec": "spec-vec",
    "std_slice_sort": "spec-sort",
    "std_drop_glue": "drop-glue",
    "std_fmt_vtable": "spec-fmt",
    "std_panic_alloc": "spec-std",
    "std_sync_mutex": "spec-std",
}

# Exact 34 binary-verified critical wrong-symbol/wrong-crate/wrong-cls errata
# from Campaign v3 Task A3 (`v3_task_a3_970_audit.tsv` + `v3_task_a_audit.py`).
V3_A3_ERRATA_SPECS: Dict[int, Tuple[str, str, str]] = {
    0x435F40: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::read_exact"),
    0x435F50: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::read_to_end/read_to_string"),
    0x435F60: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::read_vectored"),
    0x435F70: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::read_buf_exact"),
    0x435F90: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::is_read_vectored"),
    0x435FA0: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::read"),
    0x435FB0: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::read_buf"),
    0x436010: (CLS_GDX, "godot-ffi", "godot_ffi::startup_func_extern_c (InitUserData+0x08 -> print_deferred_startup_messages)"),
    0x436020: (CLS_GDX, "godot-core", "godot_core::shutdown_func_extern_c (InitUserData+0x10 -> mark_engine_exiting)"),
    0x43D6F0: (CLS_STD, "spec-io", "<std::io::Cursor<alloc::vec::Vec<u8>> as std::io::Read>::is_read_vectored"),
    0x4DC6D0: (CLS_GDX, "godot-ffi", "__cxa_thread_atexit_impl (godot-ffi linux_reload_workaround::thread_atexit)"),
    0x537DA0: (CLS_STD, "spec-io", "<std::io::Cursor<alloc::vec::Vec<u8>> as std::io::BufRead>::read_line"),
    0x59AF00: (CLS_OTHER, "dep:reqwest", "reqwest::connect vtable slot+0x18 (vt 0x969fe8, sz=0x880, jmp 0x54f420)"),
    0x59B610: (CLS_OTHER, "dep:reqwest", "reqwest::connect vtable drop_in_place thunk (vt 0x96a188, sz=0x450, jmp 0x59b480)"),
    0x59B620: (CLS_OTHER, "dep:reqwest", "reqwest::connect vtable drop_in_place thunk (vt 0x96a278, sz=0x448, jmp 0x59b9b0)"),
    0x59BAD0: (CLS_OTHER, "dep:reqwest", "reqwest::connect vtable drop_in_place thunk (vt 0x96a368, sz=0x450, jmp 0x59b9b0)"),
    0x59DA80: (CLS_OTHER, "dep:reqwest", "reqwest::connect AsyncWrite::is_write_vectored (vt 0x96a098+0x30)"),
    0x59FCE0: (CLS_OTHER, "dep:reqwest", "reqwest::connect vtable slot+0x20 (vt 0x969fa8, sz=0x880, jmp 0x53a460)"),
    0x6BA6A0: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::read_exact"),
    0x6BA6B0: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::read_to_end/read_to_string"),
    0x6BA6C0: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::read_vectored"),
    0x6BA6D0: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::read_buf_exact"),
    0x6BA6F0: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::is_read_vectored"),
    0x6BA700: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::read"),
    0x6BA710: (CLS_STD, "spec-io", "<std::io::Empty as std::io::Read>::read_buf"),
    0x6BB360: (CLS_STD, "spec-io", "<std::io::Cursor<alloc::vec::Vec<u8>> as std::io::Read>::is_read_vectored"),
    0x9302A0: (CLS_STD, "spec-std", "libm::sqrtf"),
    0x930B20: (CLS_OTHER, "dep:libc++abi", "libc++abi::__cxa_get_globals"),
    0x9492C0: (CLS_OTHER, "dep:libc++abi", "libc++abi::__cxa_pure_virtual"),
    0x94B530: (CLS_OTHER, "dep:libunwind", "libunwind::_Unwind_SetGR"),
    0x94B540: (CLS_OTHER, "dep:libunwind", "libunwind::_Unwind_GetIP"),
    0x94BB60: (CLS_OTHER, "dep:libunwind", "libunwind::UnwindCursor::validReg (vt 0x9ba198[2])"),
    0x94BE40: (CLS_OTHER, "dep:libunwind", "libunwind::UnwindCursor::getInfo (vt 0x9ba198[10])"),
    0x94BE50: (CLS_OTHER, "dep:libunwind", "libunwind::UnwindCursor::isSignalFrame (vt 0x9ba198[11])"),
}

# Tuple: (layer, tsv_name, tool_relpath, total_rows, resolved_rows, ok_verdicts, sub_mode, tag_col)
V3_IN_DENOM_SPECS = (
    ("L6-v3-b1", "v3_task_b1_43c3c0.tsv", "tools/v3_task_b1_43c3c0.py", 1, 1, ("reclassify",), "proposed_sub", "task_id"),
    ("L6-v3-c134", "v3_task_c134_splits_sort_gu.tsv", "tools/v3_task_c134_splits_sort_gu.py", 41, 41, ("resolved",), "proposed_sub", "subtask"),
    ("L6-v3-c2", "v3_task_c2_reexposed.tsv", "tools/v3_task_c2_reexposed.py", 149, 149, ("resolved",), "proposed_sub", "address_band"),
    ("L6-v3-d", "v3_task_d_short14.tsv", "tools/v3_task_d_short14.py", 14, 14, ("resolved",), "proposed_sub", "raw_byte_group"),
    ("L6-v3-e-openh264", "v3_task_e_openh264.tsv", "tools/v3_task_e_openh264.py", 439, 439, ("resolved",), "proposed_sub", "binding_tier"),
    ("L6-v3-e-cppabi", "v3_task_e_cppabi.tsv", "tools/v3_task_e_cppabi.py", 261, 261, ("resolved",), "cppabi_map", "verified_family"),
    ("L6-v3-e-ruststd", "v3_task_e_ruststd.tsv", "tools/v3_task_e_ruststd.py", 336, 336, ("resolved",), "proposed_sub", "rule_id"),
    ("L6-v3-e-gdext", "v3_task_e_gdext.tsv", "tools/v3_task_e_gdext.py", 70, 70, ("resolved",), "sub", "inner_certainty"),
    ("L6-v3-e-net", "v3_task_e_net.tsv", "tools/v3_task_e_net.py", 207, 89, ("resolved",), "net_map", "verified_family"),
    ("L6-v3-e-ring", "v3_task_e_ring.tsv", "tools/v3_task_e_ring.py", 73, 73, ("resolved",), "proposed_sub", "match_method"),
    ("L6-v3-e-clap", "v3_task_e_clap_regex.tsv", "tools/v3_task_e_clap_regex.py", 126, 123, ("resolved",), "clap_map", "resolved_family"),
    ("L6-v3-e-other", "v3_task_e_other.tsv", "tools/v3_task_e_other.py", 36, 36, ("resolved",), "proposed_sub", "resolved_family"),
)

V3_LAYER_TSV_MAP: Dict[str, str] = {
    **{spec[0]: spec[1] for spec in V3_IN_DENOM_SPECS},
    "L6-v3-a3-errata": "v3_task_a3_970_audit.tsv",
}

EXPECTED_V3_NEW_COUNT = 1632
EXPECTED_V3_ERRATA_COUNT = 34
EXPECTED_V3_TOTAL_COUNT = EXPECTED_V3_NEW_COUNT + EXPECTED_V3_ERRATA_COUNT


def _read_tsv_dicts(path: str):
    with open(path, encoding="utf-8") as fh:
        lines = [line for line in fh if line.strip() and not line.startswith("#")]
    return list(csv.DictReader(lines, delimiter="\t"))


def _check_clean(tsv_name: str, addr: int, *fields: str) -> None:
    for field in fields:
        if "\t" in field or "\n" in field or "\r" in field:
            raise ValueError(f"{tsv_name} {addr:#x}: control character in field")


def resolve_v3_sub(row: Dict[str, str], sub_mode: str, tsv_name: str, addr: int) -> str:
    if sub_mode == "proposed_sub":
        sub = row["proposed_sub"].strip()
    elif sub_mode == "sub":
        sub = row["sub"].strip()
    elif sub_mode == "cppabi_map":
        sub = V3_CPPABI_FAMILY_SUB.get(row["verified_family"].strip(), "")
    elif sub_mode == "net_map":
        sub = V3_NET_FAMILY_SUB.get(row["verified_family"].strip(), "")
    elif sub_mode == "clap_map":
        sub = V3_CLAP_FAMILY_SUB.get(row["resolved_family"].strip(), "")
    else:
        raise ValueError(f"unknown sub_mode {sub_mode!r}")
    if not sub or sub in ("-", "—"):
        raise ValueError(f"{tsv_name} {addr:#x}: empty sub (mode={sub_mode})")
    return sub


def build_v3_entry(
    row: Dict[str, str],
    layer: str,
    tsv_name: str,
    tool_relpath: str,
    sub_mode: str,
    tag_col: str,
) -> Tuple[int, Dict[str, str]]:
    addr = int(row["addr"], 16)
    cls = row["proposed_cls"].strip()
    sub = resolve_v3_sub(row, sub_mode, tsv_name, addr)
    grade = row["evidence_grade"].strip()
    sym = row["concrete_symbol"].strip()
    tag = row.get(tag_col, "").strip() or layer
    if cls not in ALLOWED_CLS:
        raise ValueError(f"{tsv_name} {addr:#x}: disallowed cls {cls!r}")
    if grade not in ALLOWED_GRADES:
        raise ValueError(f"{tsv_name} {addr:#x}: disallowed grade {grade!r}")
    if not sym or sym in ("-", "—"):
        tier = (row.get("bind_kind") or row.get("binding_tier") or "").strip()
        if tier == "family-only":
            fam = (row.get("verified_family") or row.get("proposed_sub") or sub).strip()
            sym = f"{fam} (family-only)"
        else:
            raise ValueError(f"{tsv_name} {addr:#x}: empty concrete_symbol on tier={tier!r}")
    _check_clean(tsv_name, addr, cls, sub, grade, sym, tag)
    attributed = "fragment" if sub == "dup:ghidra-split" else "entry"
    evid = f"{grade} {tag}；见 fixtures/{tsv_name} 与 {tool_relpath}"
    return addr, dict(
        cls=cls,
        sub=sub,
        layer=layer,
        module="—",
        name=sym,
        attributed=attributed,
        evid=evid,
    )


def v3_a3_errata_entries(
    root: str,
    starts_set: Set[int],
    previous: Dict[int, Dict[str, str]],
) -> Dict[int, Dict[str, str]]:
    """Load the 34 binary-verified critical L6-v2 wrong-symbol errata overrides."""
    tsv_name = "v3_task_a3_970_audit.tsv"
    tool_relpath = "tools/v3_task_a_audit.py"
    rows = _read_tsv_dicts(os.path.join(root, "fixtures", tsv_name))
    if len(rows) != 970:
        raise ValueError(f"{tsv_name}: expected 970 rows, got {len(rows)}")
    crit_rows = [r for r in rows if r.get("audit_verdict") == "defect_wrong_symbol"]
    crit_addrs = {int(r["addr"], 16) for r in crit_rows}
    if crit_addrs != set(V3_A3_ERRATA_SPECS):
        raise ValueError(
            f"{tsv_name}: critical defect_wrong_symbol set mismatch: "
            f"diff={sorted(hex(a) for a in crit_addrs ^ set(V3_A3_ERRATA_SPECS))[:10]}"
        )
    out: Dict[int, Dict[str, str]] = {}
    for r in crit_rows:
        addr = int(r["addr"], 16)
        if addr not in starts_set:
            raise ValueError(f"{tsv_name} {addr:#x}: not in Ghidra starts")
        prev = previous.get(addr)
        if not prev or not prev["layer"].startswith("L6-v2-"):
            raise ValueError(f"{tsv_name} {addr:#x}: expected prior L6-v2-* layer, got {prev}")
        cls, sub, sym = V3_A3_ERRATA_SPECS[addr]
        old_layer = r["layer"].strip()
        _check_clean(tsv_name, addr, cls, sub, sym, old_layer)
        evid = f"观测 A3勘误(取代 {old_layer})；见 fixtures/{tsv_name} 与 {tool_relpath}"
        out[addr] = dict(
            cls=cls,
            sub=sub,
            layer="L6-v3-a3-errata",
            module="—",
            name=sym,
            attributed="entry",
            evid=evid,
        )
    if len(out) != EXPECTED_V3_ERRATA_COUNT:
        raise ValueError(f"expected {EXPECTED_V3_ERRATA_COUNT} A3 errata, got {len(out)}")
    return out


def v3_entries(
    root: str,
    starts,
    cov,
    previous: Dict[int, Dict[str, str]],
    t93_manual_na,
) -> Dict[int, Dict[str, str]]:
    """Load all 1,632 Campaign v3 new formal verdicts + 34 A3 errata overrides."""
    starts_set = set(starts)
    out: Dict[int, Dict[str, str]] = {}
    for layer, tsv_name, tool_relpath, exp_total, exp_res, ok_verdicts, sub_mode, tag_col in V3_IN_DENOM_SPECS:
        rows = _read_tsv_dicts(os.path.join(root, "fixtures", tsv_name))
        if len(rows) != exp_total:
            raise ValueError(f"{tsv_name}: expected {exp_total} rows, got {len(rows)}")
        loaded = 0
        for row in rows:
            verdict = row.get("verdict", "").strip()
            if verdict not in ok_verdicts:
                if verdict != "unknown":
                    raise ValueError(f"{tsv_name} {row.get('addr')}: unexpected non-resolved verdict {verdict!r}")
                continue
            addr, entry = build_v3_entry(row, layer, tsv_name, tool_relpath, sub_mode, tag_col)
            if addr not in starts_set:
                raise ValueError(f"{tsv_name} {addr:#x}: not in Ghidra 13,263 starts")
            if addr in cov or addr in previous or addr in t93_manual_na or addr in out:
                raise ValueError(f"{tsv_name} {addr:#x}: unexpected address collision")
            out[addr] = entry
            loaded += 1
        if loaded != exp_res:
            raise ValueError(f"{tsv_name}: expected {exp_res} resolved rows, got {loaded}")
    if len(out) != EXPECTED_V3_NEW_COUNT:
        raise ValueError(f"expected {EXPECTED_V3_NEW_COUNT} new v3 rows, got {len(out)}")

    errata = v3_a3_errata_entries(root, starts_set, previous)
    overlap = set(out) & set(errata)
    if overlap:
        raise ValueError(f"v3 overlap with A3 errata: {sorted(hex(a) for a in overlap)[:5]}")
    out.update(errata)
    return out
