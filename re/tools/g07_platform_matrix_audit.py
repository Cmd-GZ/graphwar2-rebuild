#!/usr/bin/env python3
"""Exhaustive G07 Platform/Feature #[cfg], compat/, Cargo.toml & Feature-Swap Matrix Auditor.

Python -O safe: uses require() raising ValueError (zero bare assert statements).

Modes:
  --check-source         Exhaustively audit every #[cfg], #[cfg_attr], cfg!() across src/ and
                         compat/, every file in compat/, Cargo.toml target dependencies, and
                         approved runtime engineering exceptions against
                         re/fixtures/g07_platform_branches.tsv.
  --check-originals      Verify binary metadata, dynamic library dependencies, TLS stack, and
                         video-codec presence across all 6 original 2.0.60 binaries under
                         --ref-dir (Linux, Windows, Android, macOS x86_64/arm64, iOS arm64).
  --check-swap-matrix    Verify single-condition feature/link swaps on compiled Linux, Android,
                         and/or Windows player libraries against the 2.0.60 originals.
  --summary-json PATH    Write machine-readable audit summary JSON.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tomllib
import zipfile

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(REPO_ROOT / "build_support") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "build_support"))

DEFAULT_TSV = REPO_ROOT / "re/fixtures/g07_platform_branches.tsv"

VALID_CLASSIFICATIONS = frozenset({
    "exact-original-platform-branch",
    "toolchain-compat-adapter",
    "safety/privacy/unload-protection-exception",
    "optional-feature-gate",
    "research-only",
})
VALID_GRADES = frozenset({"逐位", "观测", "推断", "未知"})
VALID_KINDS = frozenset({
    "compat_file",
    "cargo_target_dep",
    "cfg",
    "cfg_attr",
    "cfg_macro",
    "runtime_exception",
    "runtime_os_branch",
})

# Tokens that force a #[cfg]/#[cfg_attr]/cfg!() predicate into the explicit G07 TSV registry.
PLATFORM_FEATURE_TOKENS = (
    "target_os",
    "target_arch",
    "target_env",
    "target_family",
    "target_abi",
    "target_endian",
    "target_vendor",
    "windows",
    "unix",
    "video-codecs",
    "gw2_portable_mingw",
)

# Closed allowlist of non-platform build-mode / test / 64-bit layout guard predicates in src/*.rs.
# Any new/unrecognized predicate outside this closed set causes --check-source to fail.
ALLOWED_BUILD_MODE_PREDICATES = frozenset({
    # Pure feature / test / standalone predicates
    '#[cfg(feature = "gdext-bindings")]',
    '#[cfg(not(feature = "gdext-bindings"))]',
    '#[cfg(feature = "player-build")]',
    '#[cfg(not(feature = "player-build"))]',
    '#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]',
    '#[cfg(test)]',
    '#[cfg(all(test, not(feature = "player-build")))]',
    '#[cfg(any(test, not(feature = "player-build")))]',
    '#[cfg(any(not(test), feature = "player-build"))]',
    '#[cfg(all(feature = "gdext-bindings", test, not(feature = "player-build")))]',
    '#[cfg(all(test, feature = "gdext-bindings", not(feature = "player-build")))]',
    '#[cfg(all(test, not(feature = "player-build"), feature = "gdext-bindings"))]',
    '#[cfg(all(test, not(feature = "standalone")))]',
    '#[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]',
    '#[cfg(all(feature = "player-build", any(not(test), feature = "standalone")))]',
    'cfg!(feature = "player-build")',
    # Compile-time 64-bit layout assertions and debug/release guards
    '#[cfg(target_pointer_width = "64")]',
    '#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]',
    '#[cfg(all(test, not(feature = "player-build"), target_pointer_width = "64"))]',
    '#[cfg(all( test, not(feature = "player-build"), feature = "gdext-bindings", target_pointer_width = "64" ))]',
    '#[cfg(all( feature = "gdext-bindings", target_pointer_width = "64", not(debug_assertions) ))]',
    'cfg!(debug_assertions)',
    # Build-mode cfg_attr decorators
    '#[cfg_attr(feature = "player-build", godot_api)]',
    '#[cfg_attr(feature = "gdext-bindings", godot_api)]',
    '#[cfg_attr(feature = "player-build", inline(always))]',
    '#[cfg_attr(all(feature = "player-build", any(not(test), feature = "standalone")), inline(always))]',
    '#[cfg_attr(not(debug_assertions), inline(always))]',
    '#[cfg_attr(not(feature = "player-build"), derive(Default))]',
    '#[cfg_attr(not(feature = "player-build"), derive(Clone, Default))]',
    '#[cfg_attr(not(feature = "player-build"), derive(Clone))]',
    '#[cfg_attr(not(feature = "player-build"), export)]',
    '#[cfg_attr(not(feature = "player-build"), repr(C))]',
    '#[cfg_attr(not(feature = "player-build"), var(get = get_show_global, set = set_show_global))]',
})

# Anchors checked in source for runtime engineering exceptions and runtime OS branches.
RUNTIME_ANCHORS = {
    "RT-01": ("src/graphwar_crash_reporter.rs", ('std::env::var("GW2_CRASH_REPORTS")',)),
    "RT-02": ("src/graphwar_root_node.rs", ('std::env::var("GW2_BROKER_ADDR")', 'std::env::var("GW2_BROKER_URL")', 'DisplayServer::singleton().get_name() == "headless"')),
    "RT-03": ("src/lib.rs", ("bot_workers::WORKERS.start();", "bot_workers::WORKERS.shutdown();")),
    "RT-04": ("src/graphwar_computer_player_manager.rs", ("crate::bot_workers::WORKERS.retire(handle);",)),
    "RT-05": ("src/graphwar_crash_reporter.rs", ("crate::bot_workers::WORKERS.retire(handle);",)),
    "RT-06": ("src/graphwar_function_evolutionator.rs", ("crate::bot_workers::WORKERS.is_closing()",)),
    "RT-07": ("src/graphwar_server_broker_handler.rs", ("std::env::consts::OS",)),
    "RT-08": ("src/graphwar_root_node.rs", ("Os::singleton().get_name()",)),
}

# Verified 2.0.60 original SHA-256 fingerprints.
ORIGINAL_FINGERPRINTS = {
    "linux_x86_64": ("game/libgraphwarrust.so", "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"),
    "android_arm64": ("steam/android-2.0.60/libgraphwarrust.so", "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"),
    "windows_x86_64": ("windows/graphwarrust-2.0.60.dll", "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"),
    "macos_x86_64": ("macos/libgraphwarrust-x86_64.dylib", "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6"),
    "macos_arm64": ("macos/libgraphwarrust-arm64.dylib", "a3569009a5f1aea6eaecd37d41633d8aaa8659779828967d46103243fb33ed31"),
    "ios_arm64": ("ios/2.0.60/gw2.ipa", "f665b652c562f21a4dc3b622ef9d81154a882326186df61f8aaa774714237c10"),
}

ANDROID_AD_UNIT_ID = b"ca-app-pub-2005941169362714/5433871375"
DESKTOP_AD_UNIT_ID = b"ca-app-pub-3940256099942544/6300978111"


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise ValueError(msg)


def strip_comments_and_mask_strings(src: str) -> tuple[str, str]:
    """Return (clean_code_keeping_strings, masked_code_blanking_strings).

    Both returned strings preserve exact character offsets and line numbers of `src`.
    Line comments (//) and nested block comments (/* ... */) are blanked in both.
    String/raw-string/char contents are preserved in `clean` (so cfg predicates keep their
    quoted feature/OS strings) and blanked in `masked` (so regex search never matches inside
    a string literal).
    """
    n = len(src)
    clean = list(src)
    masked = list(src)
    i = 0

    def blank(buf: list[str], start: int, end: int) -> None:
        for k in range(start, end):
            if buf[k] != "\n":
                buf[k] = " "

    while i < n:
        c = src[i]
        # Line comment
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = i + 2
            while j < n and src[j] != "\n":
                j += 1
            blank(clean, i, j)
            blank(masked, i, j)
            i = j
            continue
        # Nested block comment
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if src[j] == "/" and j + 1 < n and src[j + 1] == "*":
                    depth += 1
                    j += 2
                elif src[j] == "*" and j + 1 < n and src[j + 1] == "/":
                    depth -= 1
                    j += 2
                else:
                    j += 1
            blank(clean, i, j)
            blank(masked, i, j)
            i = j
            continue
        # Raw string literal: r#"..."#, br#"..."#, cr#"..."#
        if c in ("r", "b", "c") and (i == 0 or not (src[i - 1].isalnum() or src[i - 1] == "_")):
            m_raw = re.match(r'(?:b|c)?r(#*)"', src[i:])
            if m_raw:
                hashes = m_raw.group(1)
                prefix_len = len(m_raw.group(0))
                closer = '"' + hashes
                end = src.find(closer, i + prefix_len)
                end_pos = n if end < 0 else end + len(closer)
                blank(masked, i + prefix_len - 1, end_pos)
                i = end_pos
                continue
        # Byte/C string literal prefix
        if c in ("b", "c") and i + 1 < n and src[i + 1] == '"' and (
            i == 0 or not (src[i - 1].isalnum() or src[i - 1] == "_")
        ):
            j = i + 2
            while j < n:
                if src[j] == "\\" and j + 1 < n:
                    j += 2
                elif src[j] == '"':
                    j += 1
                    break
                else:
                    j += 1
            blank(masked, i + 1, j)
            i = j
            continue
        # Regular string literal
        if c == '"':
            j = i + 1
            while j < n:
                if src[j] == "\\" and j + 1 < n:
                    j += 2
                elif src[j] == '"':
                    j += 1
                    break
                else:
                    j += 1
            blank(masked, i, j)
            i = j
            continue
        # Char literal ('x' or '\n' or '\u{...}'), avoiding lifetimes ('a)
        if c == "'":
            if i + 2 < n and src[i + 1] == "\\":
                j = i + 2
                while j < n and src[j] != "'" and src[j] != "\n":
                    j += 1
                if j < n and src[j] == "'":
                    blank(masked, i, j + 1)
                    i = j + 1
                    continue
            elif i + 2 < n and src[i + 2] == "'" and src[i + 1] != "\n":
                blank(masked, i, i + 3)
                i += 3
                continue
        i += 1
    return "".join(clean), "".join(masked)


def scan_rust_cfgs(path: Path, rel: str) -> list[dict[str, object]]:
    """Extract every #[cfg(...)], #[cfg_attr(...)], and cfg!(...) in a Rust source file."""
    raw = path.read_text(encoding="utf-8")
    clean, masked = strip_comments_and_mask_strings(raw)
    n = len(masked)
    hits: list[dict[str, object]] = []

    for m in re.finditer(r"#\s*\[\s*(cfg|cfg_attr)\s*\(", masked):
        i = m.end() - 1
        depth = 0
        while i < n:
            if masked[i] == "(":
                depth += 1
            elif masked[i] == ")":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        require(depth == 0, f"{rel}: unbalanced parentheses in attribute at offset {m.start()}")
        end = masked.find("]", i)
        require(end > i, f"{rel}: unterminated attribute bracket at offset {m.start()}")
        expr = " ".join(clean[m.start() : end + 1].split())
        lineno = clean.count("\n", 0, m.start()) + 1
        hits.append({
            "file": rel,
            "line": lineno,
            "kind": m.group(1),
            "predicate": expr,
        })

    for m in re.finditer(r"\bcfg!\s*\(", masked):
        i = m.end() - 1
        depth = 0
        while i < n:
            if masked[i] == "(":
                depth += 1
            elif masked[i] == ")":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        require(depth == 0, f"{rel}: unbalanced parentheses in cfg! macro at offset {m.start()}")
        expr = " ".join(clean[m.start() : i + 1].split())
        lineno = clean.count("\n", 0, m.start()) + 1
        hits.append({
            "file": rel,
            "line": lineno,
            "kind": "cfg_macro",
            "predicate": expr,
        })

    hits.sort(key=lambda r: (r["line"], r["kind"], r["predicate"]))
    return hits


def scan_cargo_target_deps(cargo_toml: Path) -> list[tuple[str, tuple[str, ...]]]:
    """Parse Cargo.toml via tomllib and return all (target_header, sorted_crate_names) pairs.

    Using tomllib closes all TOML subtable and dotted-key bypasses such as
    [target.'cfg(...)'.dependencies.foo] or target.'cfg(...)'.dependencies.foo = "1".
    """
    data = tomllib.loads(cargo_toml.read_text(encoding="utf-8"))
    target_tbl = data.get("target", {})
    require(isinstance(target_tbl, dict), "Cargo.toml [target] must be a table")
    entries: list[tuple[str, tuple[str, ...]]] = []
    for target_key, body in sorted(target_tbl.items()):
        require(isinstance(body, dict), f"Cargo.toml [target.{target_key!r}] must be a table")
        for section, deps in sorted(body.items()):
            header = f"[target.'{target_key}'.{section}]"
            if isinstance(deps, dict):
                crates = tuple(sorted(deps.keys()))
            else:
                crates = ()
            entries.append((header, crates))
    return entries


def load_tsv(tsv_path: Path) -> list[dict[str, str]]:
    require(tsv_path.is_file(), f"missing G07 branch registry: {tsv_path}")
    raw_text = tsv_path.read_text(encoding="utf-8")
    require(
        ("." + "agent-work") not in raw_text,
        f"forbidden scratch-dir reference in raw TSV (including comments): {tsv_path}",
    )
    lines = [
        line for line in raw_text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    require(len(lines) >= 2, f"empty G07 branch registry: {tsv_path}")
    rows = list(csv.DictReader(lines, delimiter="\t"))
    required_cols = {
        "id", "kind", "file", "occ", "symbol_or_item", "predicate",
        "target_scope", "classification", "observable_impact",
        "verification_anchor", "evidence_grade",
    }
    require(set(rows[0].keys()) == required_cols, f"unexpected TSV columns: {sorted(rows[0].keys())}")
    seen_ids: set[str] = set()
    for row in rows:
        rid = row["id"].strip()
        require(bool(rid) and rid not in seen_ids, f"duplicate or empty id: {rid!r}")
        seen_ids.add(rid)
        require(row["kind"] in VALID_KINDS, f"{rid}: invalid kind {row['kind']!r}")
        require(row["classification"] in VALID_CLASSIFICATIONS, f"{rid}: invalid classification {row['classification']!r}")
        require(row["evidence_grade"] in VALID_GRADES, f"{rid}: invalid evidence_grade {row['evidence_grade']!r}")
        require(row["occ"].isdigit() and int(row["occ"]) >= 1, f"{rid}: invalid occ {row['occ']!r}")
        for col in ("file", "symbol_or_item", "predicate", "target_scope", "observable_impact", "verification_anchor"):
            require(bool(row[col].strip()), f"{rid}: empty {col}")
            require(("." + "agent-work") not in row[col], f"{rid}: forbidden scratch-dir reference in {col}")
    return rows


def check_source_registry(repo_root: Path, tsv_path: Path) -> dict[str, object]:
    """Verify exhaustive 1-to-1 coverage of src/, compat/, Cargo.toml, and runtime exceptions."""
    rows = load_tsv(tsv_path)
    src_dir = repo_root / "src"
    compat_dir = repo_root / "compat"
    cargo_toml = repo_root / "Cargo.toml"
    require(src_dir.is_dir() and compat_dir.is_dir() and cargo_toml.is_file(),
            f"invalid repo root: {repo_root}")

    # 1. Exact 1-to-1 bijection of all files in compat/ (no duplicates)
    actual_compat_files = sorted(
        p.relative_to(repo_root).as_posix()
        for p in compat_dir.rglob("*")
        if p.is_file()
    )
    tsv_compat_raw = [r["file"] for r in rows if r["kind"] == "compat_file"]
    require(
        len(tsv_compat_raw) == len(set(tsv_compat_raw)),
        f"duplicate compat_file rows in TSV: {tsv_compat_raw}",
    )
    tsv_compat_files = sorted(tsv_compat_raw)
    require(
        actual_compat_files == tsv_compat_files,
        f"compat/ file mismatch: actual={actual_compat_files} tsv={tsv_compat_files}",
    )

    # 2. Exact 1-to-1 bijection of Cargo.toml target-specific dependency tables & crate names
    actual_cargo_entries = scan_cargo_target_deps(cargo_toml)
    tsv_cargo_rows = [r for r in rows if r["kind"] == "cargo_target_dep"]
    tsv_cargo_headers = [r["predicate"] for r in tsv_cargo_rows]
    require(
        len(tsv_cargo_headers) == len(set(tsv_cargo_headers)),
        f"duplicate cargo_target_dep rows in TSV: {tsv_cargo_headers}",
    )
    tsv_cargo_entries = sorted(
        (r["predicate"], (r["symbol_or_item"].split()[0],))
        for r in tsv_cargo_rows
    )
    require(
        actual_cargo_entries == tsv_cargo_entries,
        f"Cargo.toml target deps mismatch: actual={actual_cargo_entries} tsv={tsv_cargo_entries}",
    )

    # 3. Exhaustive scan of every #[cfg], #[cfg_attr], and cfg!() across src/ and compat/
    src_files = sorted(src_dir.rglob("*.rs"))
    compat_rs_files = sorted(compat_dir.rglob("*.rs"))
    require(len(src_files) == 83, f"expected 83 src/*.rs files (lib.rs + 82 modules), found {len(src_files)}")

    scanned_registry_keys: list[tuple[str, str, str, int]] = []
    build_mode_counts: Counter[str] = Counter()
    total_cfg_hits = 0

    for root_files, is_compat in ((src_files, False), (compat_rs_files, True)):
        for p in root_files:
            rel = p.relative_to(repo_root).as_posix()
            hits = scan_rust_cfgs(p, rel)
            occ_counter: Counter[tuple[str, str]] = Counter()
            for h in hits:
                total_cfg_hits += 1
                kind = str(h["kind"])
                pred = str(h["predicate"])
                needs_registry = is_compat or any(tok in pred for tok in PLATFORM_FEATURE_TOKENS)
                if needs_registry:
                    occ_counter[(kind, pred)] += 1
                    scanned_registry_keys.append((rel, kind, pred, occ_counter[(kind, pred)]))
                else:
                    require(
                        pred in ALLOWED_BUILD_MODE_PREDICATES,
                        f"undocumented cfg predicate in {rel}:{h['line']}: {pred}",
                    )
                    build_mode_counts[pred] += 1

    tsv_cfg_keys = [
        (r["file"], r["kind"], r["predicate"], int(r["occ"]))
        for r in rows
        if r["kind"] in ("cfg", "cfg_attr", "cfg_macro")
    ]
    dup_tsv_keys = [k for k, cnt in Counter(tsv_cfg_keys).items() if cnt > 1]
    require(not dup_tsv_keys, f"duplicate TSV cfg registry keys: {dup_tsv_keys}")
    require(
        Counter(scanned_registry_keys) == Counter(tsv_cfg_keys),
        f"platform/compat cfg registry mismatch: "
        f"missing={sorted(set(scanned_registry_keys) - set(tsv_cfg_keys))} "
        f"extra={sorted(set(tsv_cfg_keys) - set(scanned_registry_keys))}",
    )

    # 4. Verify runtime engineering-exception and OS-branch anchors
    tsv_runtime_ids = {r["id"]: r for r in rows if r["kind"] in ("runtime_exception", "runtime_os_branch")}
    require(
        set(tsv_runtime_ids) == set(RUNTIME_ANCHORS),
        f"runtime anchor IDs mismatch: tsv={sorted(tsv_runtime_ids)} expected={sorted(RUNTIME_ANCHORS)}",
    )
    for rid, (rel_file, needles) in RUNTIME_ANCHORS.items():
        require(tsv_runtime_ids[rid]["file"] == rel_file, f"{rid}: TSV file mismatch")
        clean_src, _ = strip_comments_and_mask_strings((repo_root / rel_file).read_text(encoding="utf-8"))
        for needle in needles:
            require(needle in clean_src, f"{rid}: missing runtime anchor {needle!r} in {rel_file}")

    class_counts = Counter(r["classification"] for r in rows)
    grade_counts = Counter(r["evidence_grade"] for r in rows)
    kind_counts = Counter(r["kind"] for r in rows)
    return {
        "src_rs_files": len(src_files),
        "compat_files": len(actual_compat_files),
        "total_cfg_hits_scanned": total_cfg_hits,
        "registry_cfg_hits": len(scanned_registry_keys),
        "build_mode_cfg_hits": sum(build_mode_counts.values()),
        "build_mode_unique_predicates": len(build_mode_counts),
        "tsv_total_rows": len(rows),
        "tsv_by_kind": dict(sorted(kind_counts.items())),
        "tsv_by_classification": dict(sorted(class_counts.items())),
        "tsv_by_grade": dict(sorted(grade_counts.items())),
    }


# ---------------------------------------------------------------------------
# Binary inspection helpers (ELF / PE / Mach-O)
# ---------------------------------------------------------------------------

def elf_dynamic_info(path: Path) -> dict[str, object]:
    """Parse ELF DT_NEEDED, defined dynamic exports, undefined imports, and codec symbols."""
    require(path.is_file(), f"missing ELF file: {path}")
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    env = dict(os.environ, LC_ALL="C")

    dyn_out = subprocess.check_output(["readelf", "-d", "-W", str(path)], text=True, env=env)
    needed = re.findall(r"\(NEEDED\)\s+Shared library:\s+\[([^\]]+)\]", dyn_out)

    syms_out = subprocess.check_output(["readelf", "--dyn-syms", "-W", str(path)], text=True, env=env)
    defined_exports: list[str] = []
    und_imports: list[str] = []
    for line in syms_out.splitlines():
        parts = line.split()
        if len(parts) >= 8 and parts[0].endswith(":"):
            ndx = parts[6]
            name = parts[7]
            if ndx == "UND":
                und_imports.append(name)
            elif parts[4] in ("GLOBAL", "WEAK"):
                defined_exports.append(name.split("@", 1)[0])

    nm_out = subprocess.check_output(["nm", "--defined-only", str(path)], text=True, env=env, stderr=subprocess.DEVNULL) \
        if b".symtab" in data else ""
    defined_text: set[str] = set()
    for line in nm_out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[1] in ("t", "T"):
            defined_text.add(parts[2])

    return {
        "path": str(path),
        "size": len(data),
        "sha256": digest,
        "dt_needed": needed,
        "defined_dyn_exports": sorted(set(defined_exports)),
        "und_dyn_count": len(und_imports),
        "und_dyn_imports": sorted(set(und_imports)),
        "has_wels_create": "WelsCreateSVCEncoder" in defined_text,
        "has_mp4_write_nal": "mp4_h26x_write_nal" in defined_text,
        "has_android_ad_id": ANDROID_AD_UNIT_ID in data,
        "has_desktop_ad_id": DESKTOP_AD_UNIT_ID in data,
        "str_openh264": data.count(b"openh264"),
        "str_minimp4": data.count(b"minimp4"),
        "str_rustls": data.count(b"rustls"),
        "str_native_tls": data.count(b"native_tls") + data.count(b"native-tls"),
    }


def pe_iat_info(path: Path) -> dict[str, object]:
    """Parse PE32+ IAT grouped by DLL and inspect codec/TLS/ad markers."""
    import windows_pe_check as pe
    import win_names

    require(path.is_file(), f"missing PE file: {path}")
    p = pe.PE(path)
    by_dll: dict[str, list[str]] = {}
    for dll, fn, _ in p.imports():
        by_dll.setdefault(dll.lower(), []).append(fn)
    iat = {k: sorted(set(v)) for k, v in sorted(by_dll.items())}

    coff = win_names.PE(path)
    sym_names = {name for name, _, sec, *_ in coff.symbols() if sec > 0}
    data = p.data
    return {
        "path": str(path),
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "iat_dlls": {k: len(v) for k, v in iat.items()},
        "iat": iat,
        "has_wels_create": "WelsCreateSVCEncoder" in sym_names,
        "has_mp4_write_nal": "mp4_h26x_write_nal" in sym_names,
        "has_android_ad_id": ANDROID_AD_UNIT_ID in data,
        "has_desktop_ad_id": DESKTOP_AD_UNIT_ID in data,
        "str_openh264": data.count(b"openh264"),
        "str_minimp4": data.count(b"minimp4"),
        "str_rustls": data.count(b"rustls"),
        "str_schannel": data.count(b"schannel"),
    }


def macho_header_info(data: bytes) -> dict[str, object]:
    """Parse Mach-O 64-bit load commands for LC_LOAD_DYLIB, LC_BUILD_VERSION, and cryptid."""
    require(len(data) >= 32, "truncated Mach-O")
    magic, cputype, _, filetype, ncmds, sizeofcmds, _, _ = struct.unpack_from("<IIIIIIII", data, 0)
    require(magic == 0xFEEDFACF, f"expected 64-bit Mach-O magic, got {magic:#x}")
    pos = 32
    dylibs: list[str] = []
    cryptid = 0
    platform_ver = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, pos)
        if cmd in (0xC, 0x80000018):  # LC_LOAD_DYLIB / LC_LOAD_WEAK_DYLIB
            name_off = struct.unpack_from("<I", data, pos + 8)[0]
            end = data.find(b"\0", pos + name_off, pos + cmdsize)
            dylibs.append(data[pos + name_off : end].decode("utf-8", errors="replace"))
        elif cmd == 0x2C:  # LC_ENCRYPTION_INFO_64
            _, _, cryptid = struct.unpack_from("<III", data, pos + 8)
        elif cmd == 0x32:  # LC_BUILD_VERSION
            plat, minos, sdk = struct.unpack_from("<III", data, pos + 8)
            platform_ver = {
                "platform": plat,
                "minos": f"{minos >> 16}.{(minos >> 8) & 0xff}.{minos & 0xff}",
                "sdk": f"{sdk >> 16}.{(sdk >> 8) & 0xff}.{sdk & 0xff}",
            }
        pos += cmdsize
    return {
        "cputype": hex(cputype),
        "filetype": filetype,
        "dylibs": dylibs,
        "cryptid": cryptid,
        "build_version": platform_ver,
        "str_openh264": data.count(b"openh264"),
        "str_minimp4": data.count(b"minimp4"),
        "str_rustls": data.count(b"rustls"),
    }


def dep_info_counts(dep_path: Path, repo_root: Path) -> dict[str, object]:
    """Count src/, compat/, and re/ Rust inputs from a Cargo .d file."""
    require(dep_path.is_file(), f"missing dep-info file: {dep_path}")
    text = dep_path.read_text(encoding="utf-8")
    files: set[str] = set()
    root_str = str(repo_root.resolve()) + "/"
    for line in text.splitlines():
        if ":" not in line:
            continue
        _, rhs = line.split(":", 1)
        for tok in rhs.split():
            if not tok.endswith(".rs"):
                continue
            if tok.startswith(root_str):
                rel = tok[len(root_str):]
            elif Path(tok).is_absolute():
                continue
            else:
                rel = tok
            files.add(rel)
    src_rs = sorted(f for f in files if f.startswith("src/"))
    compat_rs = sorted(f for f in files if f.startswith("compat/"))
    re_rs = sorted(f for f in files if f.startswith("re/"))
    return {
        "src_count": len(src_rs),
        "compat_files": compat_rs,
        "compat_count": len(compat_rs),
        "re_count": len(re_rs),
        "has_video_writer": "src/graphwar_video_writer.rs" in src_rs,
    }


def check_originals(ref_dir: Path) -> dict[str, object]:
    """Verify all 6 original 2.0.60 binaries (Linux, Windows, Android, macOS x64/arm64, iOS)."""
    out: dict[str, object] = {}

    # Linux 2.0.60
    lin_p = ref_dir / ORIGINAL_FINGERPRINTS["linux_x86_64"][0]
    lin = elf_dynamic_info(lin_p)
    require(lin["sha256"] == ORIGINAL_FINGERPRINTS["linux_x86_64"][1], "Linux original SHA-256 mismatch")
    require(lin["defined_dyn_exports"] == ["__cxa_thread_atexit_impl", "gdext_rust_init"],
            f"unexpected Linux original exports: {lin['defined_dyn_exports']}")
    require("libstdc++.so.6" not in lin["dt_needed"], "Linux original unexpectedly imports libstdc++.so.6")
    for fn in ("log@GLIBC_2.2.5", "exp@GLIBC_2.2.5", "pow@GLIBC_2.2.5"):
        require(fn in lin["und_dyn_imports"], f"Linux original missing {fn}")
    require(lin["str_openh264"] > 0 and lin["str_minimp4"] > 0 and lin["str_rustls"] > 0,
            "Linux original missing expected openh264/minimp4/rustls markers")
    out["linux_x86_64"] = {k: lin[k] for k in ("size", "sha256", "dt_needed", "defined_dyn_exports", "und_dyn_count", "str_openh264", "str_minimp4", "str_rustls")}

    # Android 2.0.60
    and_p = ref_dir / ORIGINAL_FINGERPRINTS["android_arm64"][0]
    andr = elf_dynamic_info(and_p)
    require(andr["sha256"] == ORIGINAL_FINGERPRINTS["android_arm64"][1], "Android original SHA-256 mismatch")
    require(andr["dt_needed"] == ["libc++_shared.so", "libdl.so", "libm.so", "libc.so"],
            f"unexpected Android original DT_NEEDED: {andr['dt_needed']}")
    require(andr["und_dyn_count"] == 126, f"expected 126 Android original UND imports, got {andr['und_dyn_count']}")
    require(andr["has_wels_create"] and andr["has_mp4_write_nal"], "Android original missing video codec symbols")
    require(andr["has_android_ad_id"] and not andr["has_desktop_ad_id"], "Android original ad unit ID mismatch")
    out["android_arm64"] = {k: andr[k] for k in ("size", "sha256", "dt_needed", "und_dyn_count", "has_wels_create", "has_mp4_write_nal", "has_android_ad_id", "str_rustls")}

    # Windows 2.0.60
    win_p = ref_dir / ORIGINAL_FINGERPRINTS["windows_x86_64"][0]
    win = pe_iat_info(win_p)
    require(win["sha256"] == ORIGINAL_FINGERPRINTS["windows_x86_64"][1], "Windows original SHA-256 mismatch")
    require("libstdc++-6.dll" in win["iat_dlls"] and win["iat_dlls"]["libstdc++-6.dll"] == 12,
            f"Windows original libstdc++-6.dll mismatch: {win['iat_dlls']}")
    require("msvcrt.dll" in win["iat_dlls"] and win["iat_dlls"]["msvcrt.dll"] == 58,
            f"Windows original msvcrt.dll mismatch: {win['iat_dlls']}")
    require("crypt32.dll" not in win["iat_dlls"] and "secur32.dll" not in win["iat_dlls"],
            "Windows original unexpectedly imports Schannel/native-tls DLLs")
    require(win["str_rustls"] > 0 and win["str_schannel"] == 0, "Windows original TLS stack mismatch")
    require(win["has_wels_create"] and win["has_mp4_write_nal"], "Windows original missing video codec symbols")
    require(win["has_desktop_ad_id"] and not win["has_android_ad_id"], "Windows original ad unit ID mismatch")
    out["windows_x86_64"] = {k: win[k] for k in ("size", "sha256", "iat_dlls", "has_wels_create", "has_mp4_write_nal", "str_rustls", "str_schannel")}

    # macOS 2.0.60 x86_64 & arm64
    for key in ("macos_x86_64", "macos_arm64"):
        mp = ref_dir / ORIGINAL_FINGERPRINTS[key][0]
        require(mp.is_file(), f"missing {key}: {mp}")
        mdata = mp.read_bytes()
        mdigest = hashlib.sha256(mdata).hexdigest()
        require(mdigest == ORIGINAL_FINGERPRINTS[key][1], f"{key} SHA-256 mismatch")
        minfo = macho_header_info(mdata)
        require("/usr/lib/libc++.1.dylib" in minfo["dylibs"], f"{key}: missing libc++.1.dylib")
        require(minfo["cryptid"] == 0, f"{key}: unexpected encryption")
        require(minfo["str_openh264"] > 0 and minfo["str_minimp4"] > 0 and minfo["str_rustls"] > 0,
                f"{key}: missing expected video/rustls markers")
        out[key] = {"size": len(mdata), "sha256": mdigest, **minfo}

    # iOS 2.0.60 (from gw2.ipa)
    ipa_p = ref_dir / ORIGINAL_FINGERPRINTS["ios_arm64"][0]
    require(ipa_p.is_file(), f"missing iOS 2.0.60 IPA: {ipa_p}")
    ipa_digest = hashlib.sha256(ipa_p.read_bytes()).hexdigest()
    require(ipa_digest == ORIGINAL_FINGERPRINTS["ios_arm64"][1], "iOS 2.0.60 IPA SHA-256 mismatch")
    with zipfile.ZipFile(ipa_p) as zf:
        fw_data = zf.read("Payload/Graphwar.app/Frameworks/libgraphwarrust.framework/libgraphwarrust")
    iinfo = macho_header_info(fw_data)
    require(iinfo["cryptid"] == 1, f"expected FairPlay cryptid=1 on iOS 2.0.60, got {iinfo['cryptid']}")
    require("/usr/lib/libc++.1.dylib" in iinfo["dylibs"], "iOS 2.0.60 missing libc++.1.dylib")
    out["ios_arm64"] = {"ipa_sha256": ipa_digest, "size": len(fw_data), "sha256": hashlib.sha256(fw_data).hexdigest(), **iinfo}

    return out


# ---------------------------------------------------------------------------
# Feature-swap matrix verification (single-condition swaps)
# ---------------------------------------------------------------------------

def verify_linux_swap(
    plain: dict[str, object],
    video: dict[str, object],
    plain_d: dict[str, object] | None = None,
    video_d: dict[str, object] | None = None,
) -> dict[str, object]:
    """Validate Linux x86_64 player-build vs player-build,video-codecs single-condition swap."""
    require(plain["sha256"] != video["sha256"], "Linux plain and video images must differ")
    for label, img in (("plain", plain), ("video", video)):
        require(img["defined_dyn_exports"] == ["__cxa_thread_atexit_impl", "gdext_rust_init"],
                f"Linux {label} exports mismatch: {img['defined_dyn_exports']}")
        for fn in ("log@GLIBC_2.2.5", "exp@GLIBC_2.2.5", "pow@GLIBC_2.2.5"):
            require(fn in img["und_dyn_imports"], f"Linux {label} missing {fn}")
        require(img["has_desktop_ad_id"] and not img["has_android_ad_id"],
                f"Linux {label} ad unit ID mismatch")

    require("libstdc++.so.6" not in plain["dt_needed"], "Linux plain unexpectedly needs libstdc++.so.6")
    require("libstdc++.so.6" in video["dt_needed"], "Linux video missing libstdc++.so.6")
    require(not plain["has_wels_create"] and not plain["has_mp4_write_nal"],
            "Linux plain leaked video codec symbols")
    require(video["has_wels_create"] and video["has_mp4_write_nal"],
            "Linux video missing openh264/minimp4 symbols")

    if plain_d is not None:
        require(plain_d["src_count"] == 82 and plain_d["compat_count"] == 4 and plain_d["re_count"] == 0,
                f"Linux plain dep-info mismatch: {plain_d}")
        require(not plain_d["has_video_writer"], "Linux plain dep-info unexpectedly includes video writer")
    if video_d is not None:
        require(video_d["src_count"] == 83 and video_d["compat_count"] == 4 and video_d["re_count"] == 0,
                f"Linux video dep-info mismatch: {video_d}")
        require(video_d["has_video_writer"], "Linux video dep-info missing video writer")

    return {
        "plain_dt_needed": plain["dt_needed"],
        "video_dt_needed": video["dt_needed"],
        "added_dt_needed": sorted(set(video["dt_needed"]) - set(plain["dt_needed"])),
        "plain_und_count": plain["und_dyn_count"],
        "video_und_count": video["und_dyn_count"],
        "plain_dep": plain_d,
        "video_dep": video_d,
    }


def verify_android_swap(
    plain: dict[str, object],
    video29: dict[str, object],
    video21: dict[str, object] | None = None,
    plain_d: dict[str, object] | None = None,
    video29_d: dict[str, object] | None = None,
) -> dict[str, object]:
    """Validate Android arm64 player-build vs video-codecs (API 29 & optional API 21) swap."""
    require(plain["sha256"] != video29["sha256"], "Android plain and video29 images must differ")
    require(plain["dt_needed"] == ["libdl.so", "libm.so", "libc.so"],
            f"Android plain DT_NEEDED mismatch: {plain['dt_needed']}")
    require(video29["dt_needed"] == ["libc++_shared.so", "libdl.so", "libm.so", "libc.so"],
            f"Android video29 DT_NEEDED mismatch: {video29['dt_needed']}")
    require(not plain["has_wels_create"] and not plain["has_mp4_write_nal"],
            "Android plain leaked codec symbols")
    require(video29["has_wels_create"] and video29["has_mp4_write_nal"],
            "Android video29 missing codec symbols")
    require("stderr@LIBC" in video29["und_dyn_imports"],
            "Android video29 missing stderr@LIBC (API 23+ stdio expansion)")
    for label, img in (("plain", plain), ("video29", video29)):
        require(img["has_android_ad_id"] and not img["has_desktop_ad_id"],
                f"Android {label} ad unit ID mismatch")

    if video21 is not None:
        require(video21["sha256"] != video29["sha256"], "Android video21 and video29 must differ")
        require(video21["dt_needed"] == ["libc++_shared.so", "libdl.so", "libm.so", "libc.so"],
                f"Android video21 DT_NEEDED mismatch: {video21['dt_needed']}")
        require(video21["und_dyn_count"] == 126 and video29["und_dyn_count"] == 127,
                f"Android video UND import counts expected 126/127, got {video21['und_dyn_count']}/{video29['und_dyn_count']}")
        require("__sF@LIBC" in video21["und_dyn_imports"] and "stderr@LIBC" not in video21["und_dyn_imports"],
                "Android video21 stdio import must use __sF@LIBC without stderr@LIBC")

    if plain_d is not None:
        require(
            plain_d["src_count"] == 82
            and plain_d["compat_files"] == ["compat/runtime/bot_workers.rs"]
            and plain_d["re_count"] == 0,
            f"Android plain dep-info mismatch: {plain_d}",
        )
    if video29_d is not None:
        require(
            video29_d["src_count"] == 83
            and video29_d["compat_files"] == ["compat/runtime/bot_workers.rs"]
            and video29_d["re_count"] == 0,
            f"Android video dep-info mismatch: {video29_d}",
        )

    return {
        "plain_dt_needed": plain["dt_needed"],
        "video29_dt_needed": video29["dt_needed"],
        "plain_und_count": plain["und_dyn_count"],
        "video29_und_count": video29["und_dyn_count"],
        "video21_und_count": video21["und_dyn_count"] if video21 else None,
        "video29_vs_video21_added_imports": (
            sorted(set(video29["und_dyn_imports"]) - set(video21["und_dyn_imports"]))
            if video21 else None
        ),
        "plain_dep": plain_d,
        "video29_dep": video29_d,
    }


def verify_windows_swap(
    plain: dict[str, object],
    video: dict[str, object],
    plain_d: dict[str, object] | None = None,
    video_d: dict[str, object] | None = None,
) -> dict[str, object]:
    """Validate Windows x86_64 player-build vs player-build,video-codecs single-condition swap."""
    require(plain["sha256"] != video["sha256"], "Windows plain and video DLLs must differ")
    p_iat = plain["iat"]
    v_iat = video["iat"]

    require("libc++.dll" not in p_iat, "Windows plain unexpectedly imports libc++.dll")
    require("libc++.dll" in v_iat, "Windows video missing libc++.dll")
    require(not plain["has_wels_create"] and not plain["has_mp4_write_nal"],
            "Windows plain leaked codec symbols")
    require(video["has_wels_create"] and video["has_mp4_write_nal"],
            "Windows video missing openh264/minimp4 symbols")

    # Both UCRT adapter builds use native-tls (secur32/crypt32/ncrypt) and kernel32!LoadLibraryExA
    for label, img in (("plain", plain), ("video", video)):
        iat = img["iat"]
        require("LoadLibraryExA" in iat.get("kernel32.dll", []),
                f"Windows {label} adapter build missing kernel32!LoadLibraryExA")
        require("crypt32.dll" in iat and "secur32.dll" in iat,
                f"Windows {label} missing native-tls Schannel DLLs (crypt32/secur32)")
        require("msvcrt.dll" not in iat,
                f"Windows {label} UCRT adapter build unexpectedly links static msvcrt.dll")
        require(img["has_desktop_ad_id"] and not img["has_android_ad_id"],
                f"Windows {label} ad unit ID mismatch")

    p_flat = {(d, f) for d, fns in p_iat.items() for f in fns}
    v_flat = {(d, f) for d, fns in v_iat.items() for f in fns}
    added = sorted(v_flat - p_flat)
    removed = sorted(p_flat - v_flat)
    require(("api-ms-win-crt-math-l1-1-0.dll", "log10") in v_flat - p_flat,
            "Windows video missing expected openh264 UCRT log10 import")

    if plain_d is not None:
        require(
            plain_d["src_count"] == 82
            and plain_d["compat_files"] == [
                "compat/math/mod.rs",
                "compat/math/windows_math.rs",
                "compat/runtime/bot_workers.rs",
            ]
            and plain_d["re_count"] == 0,
            f"Windows plain dep-info mismatch: {plain_d}",
        )
    if video_d is not None:
        require(
            video_d["src_count"] == 83
            and video_d["compat_files"] == [
                "compat/math/mod.rs",
                "compat/math/windows_math.rs",
                "compat/runtime/bot_workers.rs",
            ]
            and video_d["re_count"] == 0,
            f"Windows video dep-info mismatch: {video_d}",
        )

    return {
        "plain_iat_dlls": plain["iat_dlls"],
        "video_iat_dlls": video["iat_dlls"],
        "added_imports": [f"{d}!{f}" for d, f in added],
        "removed_imports": [f"{d}!{f}" for d, f in removed],
        "plain_dep": plain_d,
        "video_dep": video_d,
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    p.add_argument("--tsv", type=Path, default=DEFAULT_TSV)
    p.add_argument("--ref-dir", type=Path, default=REPO_ROOT / ".reference")
    p.add_argument("--check-source", action="store_true")
    p.add_argument("--check-originals", action="store_true")
    p.add_argument("--check-swap-matrix", action="store_true")
    p.add_argument("--linux-plain", type=Path)
    p.add_argument("--linux-video", type=Path)
    p.add_argument("--linux-plain-d", type=Path)
    p.add_argument("--linux-video-d", type=Path)
    p.add_argument("--android-plain", type=Path)
    p.add_argument("--android-video29", type=Path)
    p.add_argument("--android-video21", type=Path)
    p.add_argument("--android-plain-d", type=Path)
    p.add_argument("--android-video29-d", type=Path)
    p.add_argument("--win-plain", type=Path)
    p.add_argument("--win-video", type=Path)
    p.add_argument("--win-plain-d", type=Path)
    p.add_argument("--win-video-d", type=Path)
    p.add_argument("--summary-json", type=Path)
    args = p.parse_args()

    if not (args.check_source or args.check_originals or args.check_swap_matrix):
        args.check_source = True

    report: dict[str, object] = {}
    if args.check_source:
        src_res = check_source_registry(args.repo_root.resolve(), args.tsv.resolve())
        report["source"] = src_res
        print(
            f"G07 SOURCE PASS: {src_res['src_rs_files']} src/*.rs, "
            f"{src_res['compat_files']} compat/ files, "
            f"{src_res['total_cfg_hits_scanned']} total cfg hits "
            f"({src_res['registry_cfg_hits']} platform/compat in TSV + "
            f"{src_res['build_mode_cfg_hits']} allowlisted build-mode across "
            f"{src_res['build_mode_unique_predicates']} predicates), "
            f"{src_res['tsv_total_rows']} TSV rows verified"
        )

    if args.check_originals:
        orig_res = check_originals(args.ref_dir.resolve())
        report["originals"] = orig_res
        print(
            "G07 ORIGINALS PASS: 6/6 original 2.0.60 binaries verified "
            "(Linux, Android, Windows, macOS x86_64/arm64, iOS arm64)"
        )

    if args.check_swap_matrix:
        swap_res: dict[str, object] = {}
        ran_any = False
        if args.linux_plain or args.linux_video:
            require(bool(args.linux_plain and args.linux_video),
                    "pass both --linux-plain and --linux-video")
            swap_res["linux"] = verify_linux_swap(
                elf_dynamic_info(args.linux_plain),
                elf_dynamic_info(args.linux_video),
                dep_info_counts(args.linux_plain_d, args.repo_root) if args.linux_plain_d else None,
                dep_info_counts(args.linux_video_d, args.repo_root) if args.linux_video_d else None,
            )
            print(f"G07 SWAP LINUX PASS: added DT_NEEDED={swap_res['linux']['added_dt_needed']}")
            ran_any = True
        if args.android_plain or args.android_video29:
            require(bool(args.android_plain and args.android_video29),
                    "pass both --android-plain and --android-video29")
            swap_res["android"] = verify_android_swap(
                elf_dynamic_info(args.android_plain),
                elf_dynamic_info(args.android_video29),
                elf_dynamic_info(args.android_video21) if args.android_video21 else None,
                dep_info_counts(args.android_plain_d, args.repo_root) if args.android_plain_d else None,
                dep_info_counts(args.android_video29_d, args.repo_root) if args.android_video29_d else None,
            )
            print(
                f"G07 SWAP ANDROID PASS: UND plain={swap_res['android']['plain_und_count']} "
                f"video29={swap_res['android']['video29_und_count']} "
                f"video21={swap_res['android']['video21_und_count']}"
            )
            ran_any = True
        if args.win_plain or args.win_video:
            require(bool(args.win_plain and args.win_video),
                    "pass both --win-plain and --win-video")
            swap_res["windows"] = verify_windows_swap(
                pe_iat_info(args.win_plain),
                pe_iat_info(args.win_video),
                dep_info_counts(args.win_plain_d, args.repo_root) if args.win_plain_d else None,
                dep_info_counts(args.win_video_d, args.repo_root) if args.win_video_d else None,
            )
            print(
                f"G07 SWAP WINDOWS PASS: added_imports={len(swap_res['windows']['added_imports'])} "
                f"removed_imports={len(swap_res['windows']['removed_imports'])}"
            )
            ran_any = True
        require(ran_any, "--check-swap-matrix requires at least one platform pair (--linux-*, --android-*, --win-*)")
        report["swap_matrix"] = swap_res

    if args.summary_json:
        args.summary_json.parent.mkdir(parents=True, exist_ok=True)
        args.summary_json.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
