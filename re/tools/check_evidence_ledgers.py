#!/usr/bin/env python3
"""Automated machine-evidence validator for reverse-engineering ledgers.

Verifies `c08_adjudications.tsv`, `triage_248_audit.tsv`, `global_triage_entries.tsv`,
3-table linkage (audit194, unknown_b/c, Campaign v2 12 ledgers + A1 src_gap registry +
A2 global cross-table off-denom reconciliation), and `cross_platform_helpers.tsv`
directly against pinned Linux 2.0.60 `.reference/game/libgraphwarrust.so`.

Usage:
    .reference/venv/bin/python -O re/tools/check_evidence_ledgers.py --check
    .reference/venv/bin/python -O re/tools/check_evidence_ledgers.py --check --check-docs
"""

from __future__ import annotations

import argparse
import bisect
import collections
import dataclasses
import hashlib
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import argument_helpers
import ban_sites
import level_shims
import mutation_sites

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
EXPECTED_FDE_COUNT = 13430
POSITIVE_GOT_SLOT = 0x9BAC98
POSITIVE_GOT_TARGET = 0x3C2530
POSITIVE_LOC_FUNC = 0x4ED670
POSITIVE_LOC_ENTRY = ("src/math_function.rs", 75, 10)
POSITIVE_LEA_TARGET = 0x454420
POSITIVE_LEA_CALLER = 0x454770

EXPECTED_PROMOTED_GAME_FNS = {0x4581D0, 0x4F8770, 0x501D50}
ID_COLLECTORS = {
    0x3C03B0: ("GraphwarTurnData::get_current_turn_players", "tools/turn_lists.py"),
    0x3BEC50: ("GraphwarLevelManager", "tools/target_collectors.py"),
    0x3BE540: ("GraphwarFunctionManager::get_active_functions_on_tick", "tools/function_collectors.py"),
    0x3BF620: ("GraphwarFunctionManager::get_active_functions_on_tick_no_fade", "tools/function_collectors.py"),
    0x3BF010: ("FunctionDrawer::get_all_functions", "tools/line_collector.py"),
}
ARG_COLLECTORS = {
    0x3C0030: "Vec<String>::from_iter(std::env::Args)",
    0x3BFB50: "Vec<String>::from_iter(Chain<Once<String>, IntoIter<String>>)",
}
CONFIRMED_LIBRARY_STARTS = {
    0x47E180, *ID_COLLECTORS, *ARG_COLLECTORS, *mutation_sites.NAMES, *argument_helpers.ARCHIVED,
    *level_shims.ARCHIVED,
}
AUDIT194_GROUPS = (
    ("g1", "audit194_g1_typeid.tsv", "tools/audit194_g1_typeid.py", 25),
    ("g2", "audit194_g2_mgrdrop.tsv", "tools/audit194_g2_mgrdrop.py", 28),
    ("g3", "audit194_g3_fdesplit.tsv", "tools/audit194_g3_fdesplit.py", 17),
    ("g4", "audit194_g4_dropmutex.tsv", "tools/audit194_g4_dropmutex.py", 33),
    ("g5", "audit194_g5_hashbrown.tsv", "tools/audit194_g5_hashbrown.py", 23),
    ("g6", "audit194_g6_libs.tsv", "tools/audit194_g6_libs.py", 68),
)
EXPECTED_AUDIT194_ROWS = 194
UNKNOWN_B_GROUPS = (
    ("core", "unknown_b_core.tsv", "tools/unknown_b_core.py", 39),
    ("std", "unknown_b_std.tsv", "tools/unknown_b_std.py", 66),
    ("weak", "unknown_b_weak.tsv", "tools/unknown_b_weak.py", 16),
)
EXPECTED_UNKNOWN_B_ROWS = 121
UNKNOWN_C_GROUPS = (
    ("mid", "unknown_c_mid.tsv", "tools/unknown_c_mid.py", 167),
    ("edge", "unknown_c_edge.tsv", "tools/unknown_c_edge.py", 97),
)
EXPECTED_UNKNOWN_C_ROWS = 264
EXPECTED_C08_ROWS = 261
EXPECTED_T248_ROWS = 248
EXPECTED_GTE_ROWS = 133
EXPECTED_GT_ROWS = 13263
EXPECTED_NON_248_REAL_MISSING = frozenset()
EXPECTED_GT_REAL_MISSING = (
    EXPECTED_T248_ROWS
    - len(CONFIRMED_LIBRARY_STARTS)
    - len(EXPECTED_PROMOTED_GAME_FNS)
    - EXPECTED_AUDIT194_ROWS
    + len(EXPECTED_NON_248_REAL_MISSING)
)
V2_TASK_B_SUPERSEDED = frozenset({
    0x43D1C0, 0x460C20, 0x438220, 0x438780, 0x438830, 0x537C80,
})
V2_C23_PRIOR_L6 = frozenset({
    0x4846D0, 0x5091F0, 0x524520, 0x524920, 0x525830, 0x525A30, 0x526390,
})
V2_G13_FAMILY_SUB = {
    "std_fmt_write_string": "spec-fmt",
    "std_fmt_debug_error": "spec-fmt",
    "std_sync_tls_io": "spec-std",
    "hashbrown_swisstable": "spec-hash",
    "gdext_class_name_init": "godot-core",
    "gdext_drop_glue": "godot-core",
    "gdext_glue": "godot-core",
    "libcxxabi_demangle": "dep:libc++abi",
    "http_reqwest_hyper_net": "third-party",
    "libunwind_runtime": "dep:libunwind",
    "ring_crypto_asm": "dep:ring",
    "neli_netlink": "dep:neli",
    "openh264_codec": "dep:openh264",
    "clap_cli": "dep:clap",
    "bytes_alloc_collections": "third-party",
}
V2_G46_FAMILY_SUB = {
    "ring_crypto_asm": "dep:ring",
    "std_fmt_write_char": "spec-fmt",
    "std_thread_spawn_closure": "spec-std",
}
EXPECTED_V2_OFFDENOM_SPECS = (
    ("v2_task_c1_intersect.tsv", "fde_start", 6),
    ("v2_task_c48_offdenom.tsv", "addr", 177),
    ("v2_task_f_c5missed.tsv", "fde_start", 21),
    ("v2_task_h_missing_fdes.tsv", "fde_start", 1334),
)
EXPECTED_V2_OFFDENOM_RAW = 1557
EXPECTED_V2_OFFDENOM_UNIQUE = 1545
EXPECTED_V2_OFFDENOM_OVERLAP = 12
OVERLAP_LEDGER_NAME = "v3_task_a2_offdenom_overlap.tsv"
EXPECTED_V2_SRC_GAPS = frozenset({
    (0x3B7DD0, "v2_task_c48_offdenom.tsv"),
    (0x438220, "v2_task_b_review.tsv"),
    (0x438830, "v2_task_b_review.tsv"),
    (0x4B9490, "v2_task_d34_calls_lea.tsv"),
    (0x4EB2C0, "v2_task_d12_calls.tsv"),
})
EXPECTED_CPH_COUNTS = {
    "target-2.0.60-standalone": 3,
    "target-2.0.60-confirmed-inline": 1,
    "inferred-still-present-inlined": 16,
    "historical-standalone": 4,
}

HEX_RE = r"0x[0-9a-fA-F]+"
FDE_PROSE_RE = re.compile(
    r"\bFDE=(" + HEX_RE + r")\.\.(" + HEX_RE + r")\((?:sz=)?(" + HEX_RE + r")(?=[:)])"
)
LOC_PROSE_RE = re.compile(r"\b(src/\w+\.rs):([0-9]+)(?::(\d+)|\.\.(\d+))?")
LOC_CHAIN_RE = re.compile(r"\b(src/\w+\.rs):([0-9:.,]+)")


class PrerequisiteError(RuntimeError):
    """Raised when the pinned ELF sample, tool dependency, or positive control fails."""


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise PrerequisiteError(msg)


def parse_hex(text: str, ctx: str) -> int:
    s = text.strip()
    if not re.fullmatch(HEX_RE, s):
        raise ValueError(f"{ctx}: invalid hex literal {text!r}")
    return int(s, 16)


def read_tsv_rows(path: Path) -> Tuple[List[str], List[Tuple[int, Dict[str, str]]]]:
    if not path.is_file():
        raise PrerequisiteError(f"missing ledger file: {path}")
    headers: Optional[List[str]] = None
    rows: List[Tuple[int, Dict[str, str]]] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line != line.rstrip(" \t\r"):
            raise ValueError(f"{path.name}:{lineno} has trailing whitespace/tab (breaks git diff --check)")
        if not line.strip() or line.startswith("#"):
            continue
        cells = line.split("\t")
        if headers is None:
            headers = cells
            continue
        if len(cells) != len(headers):
            raise ValueError(
                f"{path.name}:{lineno} has {len(cells)} columns, expected {len(headers)}"
            )
        rows.append((lineno, dict(zip(headers, cells))))
    if headers is None:
        raise ValueError(f"{path.name}: missing header row")
    return headers, rows


@dataclasses.dataclass
class ElfEvidenceIndex:
    so_path: Path
    sha256: str
    frames: Dict[int, int]
    starts: List[int]
    locs_by_fde: Dict[int, Set[Tuple[str, int, int]]]
    reloc_slots: Dict[int, List[int]]
    direct_calls: Dict[int, List[int]]
    data_refs: Dict[int, List[Tuple]]
    text_va: int
    text_bytes: bytes

    def fde_of(self, addr: int) -> Optional[int]:
        idx = bisect.bisect_right(self.starts, addr) - 1
        if idx >= 0:
            fs = self.starts[idx]
            if addr < self.frames[fs]:
                return fs
        return None

    def scan_lea_callers(self, targets: Set[int]) -> Dict[int, Set[int]]:
        """Find external FDE starts executing RIP-relative `lea` targeting any addr in `targets`."""
        from capstone import CS_ARCH_X86, CS_MODE_64, Cs

        tbytes = self.text_bytes
        text_va = self.text_va
        candidates_by_fde: Dict[int, List[Tuple[int, int]]] = collections.defaultdict(list)
        n = len(tbytes)
        for i in range(n - 7):
            b0 = tbytes[i]
            if (b0 == 0x48 or b0 == 0x4C) and tbytes[i + 1] == 0x8D and (tbytes[i + 2] & 0xC7) == 0x05:
                disp = struct.unpack_from("<i", tbytes, i + 3)[0]
                tgt = text_va + i + 7 + disp
                if tgt in targets:
                    pc = text_va + i
                    cf = self.fde_of(pc)
                    if cf is not None:
                        candidates_by_fde[cf].append((pc, tgt))

        md = Cs(CS_ARCH_X86, CS_MODE_64)
        out: Dict[int, Set[int]] = collections.defaultdict(set)
        for cf, cands in candidates_by_fde.items():
            fe = self.frames[cf]
            want = {pc: tgt for pc, tgt in cands}
            chunk = tbytes[cf - text_va : fe - text_va]
            for ins in md.disasm(chunk, cf):
                tgt = want.get(ins.address)
                if tgt is not None and ins.mnemonic == "lea":
                    out[tgt].add(cf)
        return out


def _read_text_section(raw: bytes) -> Tuple[int, bytes]:
    e_shoff = struct.unpack_from("<Q", raw, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", raw, 58)

    def sec_hdr(i: int) -> Tuple[int, ...]:
        return struct.unpack_from("<IIQQQQIIQQ", raw, e_shoff + i * e_shentsize)

    shstr_off = sec_hdr(e_shstrndx)[4]
    for i in range(e_shnum):
        h = sec_hdr(i)
        name_start = shstr_off + h[0]
        name_end = raw.index(b"\0", name_start)
        if raw[name_start:name_end] == b".text":
            va, off, sz = h[3], h[4], h[5]
            return va, raw[off : off + sz]
    raise PrerequisiteError("failed to locate .text section in Linux ELF")


def load_elf_index(so_path: Path, tools_dir: Path) -> ElfEvidenceIndex:
    so_path = so_path.resolve()
    require(so_path.is_file(), f"Linux reference library not found: {so_path}")
    raw = so_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    require(digest == LINUX_SO_SHA256, f"wrong Linux sample SHA-256: {digest} != {LINUX_SO_SHA256}")

    out = subprocess.check_output(
        ["readelf", "-wf", str(so_path)],
        text=True,
        env={**os.environ, "LC_ALL": "C"},
    )
    pairs = re.findall(r"\bFDE cie=[0-9a-fA-F]+ pc=([0-9a-fA-F]+)\.\.([0-9a-fA-F]+)", out)
    frames = {int(s, 16): int(e, 16) for s, e in pairs}
    require(
        len(frames) == len(pairs) == EXPECTED_FDE_COUNT,
        f"unexpected readelf FDE count: {len(frames)} (pairs={len(pairs)})",
    )
    starts = sorted(frames)

    tools_str = str(tools_dir.resolve())
    if tools_str not in sys.path:
        sys.path.insert(0, tools_str)
    import loc_xrefs  # noqa: E402

    ix = loc_xrefs.LocXrefs(str(so_path), verbose=False)
    require(
        ix.relocs.get(POSITIVE_GOT_SLOT) == POSITIVE_GOT_TARGET,
        f"positive GOT control failed: {POSITIVE_GOT_SLOT:#x} -> {ix.relocs.get(POSITIVE_GOT_SLOT)}",
    )

    locs_by_fde: Dict[int, Set[Tuple[str, int, int]]] = collections.defaultdict(set)
    for slot, loc in ix.locs.items():
        if not loc[0].startswith("src/"):
            continue
        for off in (0, 8, 16):
            for pc, *_ in ix.refs.get(slot + off, ()):
                k = bisect.bisect_right(starts, pc) - 1
                if k >= 0 and pc < frames[starts[k]]:
                    locs_by_fde[starts[k]].add(loc)

    require(
        POSITIVE_LOC_ENTRY in locs_by_fde[POSITIVE_LOC_FUNC],
        f"positive Location control failed for {POSITIVE_LOC_FUNC:#x}",
    )

    reloc_slots: Dict[int, List[int]] = collections.defaultdict(list)
    for slot, tgt in ix.relocs.items():
        reloc_slots[tgt].append(slot)
    for tgt in reloc_slots:
        reloc_slots[tgt].sort()

    text_va, text_bytes = _read_text_section(raw)
    idx = ElfEvidenceIndex(
        so_path=so_path,
        sha256=digest,
        frames=frames,
        starts=starts,
        locs_by_fde=locs_by_fde,
        reloc_slots=reloc_slots,
        direct_calls=ix.calls,
        data_refs=ix.refs,
        text_va=text_va,
        text_bytes=text_bytes,
    )
    lea_ctrl = idx.scan_lea_callers({POSITIVE_LEA_TARGET})
    require(
        POSITIVE_LEA_CALLER in lea_ctrl.get(POSITIVE_LEA_TARGET, set()),
        f"positive LEA scanner control failed for {POSITIVE_LEA_TARGET:#x}",
    )
    return idx


def _format_hex_list(addrs: Iterable[int]) -> str:
    vals = sorted(set(addrs))
    return ",".join(f"{a:#x}" for a in vals) if vals else "-"


def _format_loc_list(locs: Iterable[Tuple[str, int, int]]) -> str:
    vals = sorted(set(locs))
    return ",".join(f"{p}:{ln}:{col}" for p, ln, col in vals) if vals else "-"


def _check_prose_locations(
    key: str,
    addr: int,
    text: str,
    real_locs: Set[Tuple[str, int, int]],
    errors: List[str],
) -> int:
    """Validate explicit `src/<file>.rs:...` refs and shorthand continuations against `real_locs`."""
    checked = 0
    for path, lo_s, col_s, hi_s in LOC_PROSE_RE.findall(text):
        checked += 1
        lo = int(lo_s)
        hi = int(hi_s) if hi_s else lo
        col = int(col_s) if col_s else None
        ok = any(
            p == path and lo <= ln <= hi and (col is None or c == col)
            for p, ln, c in real_locs
        )
        if not ok:
            suffix = f":{col_s}" if col_s else (f"..{hi_s}" if hi_s else "")
            errors.append(
                f"{key} {addr:#x}: prose Location {path}:{lo_s}{suffix} not in ELF FDE "
                f"(found {sorted(real_locs)})"
            )

    # Also verify comma-separated shorthand continuations (e.g. src/foo.rs:658:60,:660:38)
    for m in LOC_CHAIN_RE.finditer(text):
        path, spec = m.group(1), m.group(2)
        real_lines = {ln for p, ln, _ in real_locs if p == path}
        real_lc = {(ln, c) for p, ln, c in real_locs if p == path}
        for tok in spec.split(","):
            tok = tok.lstrip(":").rstrip(".,")
            if not tok:
                continue
            if ".." in tok:
                lo_s, hi_s = tok.split("..", 1)
                lo, hi = int(lo_s), int(hi_s)
                if lo not in real_lines or hi not in real_lines:
                    errors.append(
                        f"{key} {addr:#x}: shorthand range {path}:{tok} endpoints not in "
                        f"ELF FDE lines {sorted(real_lines)}"
                    )
            elif ":" in tok:
                ln_s, col_s = tok.split(":", 1)
                if (int(ln_s), int(col_s)) not in real_lc:
                    errors.append(
                        f"{key} {addr:#x}: shorthand Location {path}:{ln_s}:{col_s} not in "
                        f"ELF FDE {sorted(real_lc)}"
                    )
            else:
                if int(tok) not in real_lines:
                    errors.append(
                        f"{key} {addr:#x}: shorthand line {path}:{tok} not in "
                        f"ELF FDE lines {sorted(real_lines)}"
                    )
    return checked


def validate_c08_adjudications(
    path: Path, idx: ElfEvidenceIndex, errors: List[str]
) -> Dict[str, int]:
    headers, rows = read_tsv_rows(path)
    required_cols = {
        "x86_addr",
        "verdict",
        "fde_start",
        "fde_end",
        "fde_size",
        "locations",
        "got_slots",
        "callers",
        "machine_evidence",
    }
    missing = required_cols - set(headers)
    if missing:
        errors.append(f"{path.name}: missing required structured columns {sorted(missing)}")
        return {"rows": len(rows), "prose_locs": 0}

    if len(rows) != EXPECTED_C08_ROWS:
        errors.append(f"{path.name}: expected {EXPECTED_C08_ROWS} rows, got {len(rows)}")

    addrs: Set[int] = set()
    parsed_rows: List[Tuple[int, Dict[str, str], int]] = []
    for lineno, row in rows:
        key = f"{path.name}:{lineno}"
        try:
            addr = parse_hex(row["x86_addr"], f"{key} x86_addr")
        except ValueError as e:
            errors.append(str(e))
            continue
        if addr in addrs:
            errors.append(f"{key}: duplicate x86_addr {addr:#x}")
            continue
        addrs.add(addr)
        parsed_rows.append((lineno, row, addr))

    lea_callers = idx.scan_lea_callers(addrs)
    prose_locs = 0

    for lineno, row, addr in parsed_rows:
        key = f"{path.name}:{lineno}"
        try:
            fs = parse_hex(row["fde_start"], f"{key} fde_start")
            fe = parse_hex(row["fde_end"], f"{key} fde_end")
            sz = parse_hex(row["fde_size"], f"{key} fde_size")
        except ValueError as e:
            errors.append(str(e))
            continue

        real_fs = idx.fde_of(addr)
        if real_fs is None:
            errors.append(f"{key} {addr:#x}: address not inside any ELF FDE")
            continue
        real_fe = idx.frames[real_fs]
        real_sz = real_fe - real_fs

        if (fs, fe, sz) != (real_fs, real_fe, real_sz):
            errors.append(
                f"{key} {addr:#x}: structured FDE {fs:#x}..{fe:#x}({sz:#x}) != "
                f"ELF {real_fs:#x}..{real_fe:#x}({real_sz:#x})"
            )

        is_mid = row["verdict"] == "not_a_func_start"
        if is_mid:
            if not (real_fs < addr < real_fe):
                errors.append(f"{key} {addr:#x}: verdict=not_a_func_start but addr is FDE start")
        elif addr != real_fs:
            errors.append(f"{key} {addr:#x}: addr != FDE start {real_fs:#x} without not_a_func_start")

        real_locs = idx.locs_by_fde.get(real_fs, set())
        want_locs = _format_loc_list(real_locs)
        if row["locations"] != want_locs:
            errors.append(
                f"{key} {addr:#x}: structured locations={row['locations']!r} != ELF {want_locs!r}"
            )

        slots = idx.reloc_slots.get(addr, [])
        want_slots = _format_hex_list(slots)
        if row["got_slots"] != want_slots:
            errors.append(
                f"{key} {addr:#x}: structured got_slots={row['got_slots']!r} != ELF {want_slots!r}"
            )

        callers: Set[int] = set()
        for pc in idx.direct_calls.get(addr, ()):
            cf = idx.fde_of(pc)
            if cf is not None and cf != real_fs:
                callers.add(cf)
        for s in slots:
            for pc, *_ in idx.data_refs.get(s, ()):
                cf = idx.fde_of(pc)
                if cf is not None and cf != real_fs:
                    callers.add(cf)
        for cf in lea_callers.get(addr, ()):
            if cf != real_fs:
                callers.add(cf)
        want_callers = _format_hex_list(callers)
        if row["callers"] != want_callers:
            errors.append(
                f"{key} {addr:#x}: structured callers={row['callers']!r} != ELF {want_callers!r}"
            )

        ev = row["machine_evidence"]
        m = FDE_PROSE_RE.search(ev)
        if not m:
            errors.append(f"{key} {addr:#x}: machine_evidence missing FDE=0x..0x..(0x..)")
        else:
            pfs, pfe, psz = (int(g, 16) for g in m.groups())
            if (pfs, pfe, psz) != (real_fs, real_fe, real_sz):
                errors.append(
                    f"{key} {addr:#x}: machine_evidence FDE={pfs:#x}..{pfe:#x}({psz:#x}) != "
                    f"ELF {real_fs:#x}..{real_fe:#x}({real_sz:#x})"
                )

        prose_locs += _check_prose_locations(key, addr, ev, real_locs, errors)

    return {"rows": len(rows), "prose_locs": prose_locs}


def validate_triage_248(
    path: Path, idx: ElfEvidenceIndex, errors: List[str]
) -> Tuple[Set[int], Set[int], Set[int]]:
    _, rows = read_tsv_rows(path)
    if len(rows) != EXPECTED_T248_ROWS:
        errors.append(f"{path.name}: expected {EXPECTED_T248_ROWS} rows, got {len(rows)}")

    all_addrs: Set[int] = set()
    game_fns: Set[int] = set()
    non_game: Set[int] = set()
    buckets: Dict[str, int] = collections.Counter()

    for lineno, row in rows:
        key = f"{path.name}:{lineno}"
        try:
            addr = parse_hex(row["addr"], f"{key} addr")
            fs = parse_hex(row["fde_start"], f"{key} fde_start")
            fe = parse_hex(row["fde_end"], f"{key} fde_end")
            sz = parse_hex(row["fde_size"], f"{key} fde_size")
        except ValueError as e:
            errors.append(str(e))
            continue

        if addr in all_addrs:
            errors.append(f"{key}: duplicate addr {addr:#x}")
            continue
        all_addrs.add(addr)

        bucket = row["bucket"]
        if addr in CONFIRMED_LIBRARY_STARTS and bucket != "confirmed-std-or-3p":
            errors.append(f"{key} {addr:#x}: expected an audited library entry")
        buckets[bucket] += 1
        if bucket == "confirmed-game-fn":
            game_fns.add(addr)
        else:
            non_game.add(addr)

        real_fs = idx.fde_of(addr)
        if real_fs is None:
            errors.append(f"{key} {addr:#x}: not inside any ELF FDE")
            continue
        real_fe = idx.frames[real_fs]
        real_sz = real_fe - real_fs
        if (fs, fe, sz) != (real_fs, real_fe, real_sz):
            errors.append(
                f"{key} {addr:#x}: FDE {fs:#x}..{fe:#x}({sz:#x}) != "
                f"ELF {real_fs:#x}..{real_fe:#x}({real_sz:#x})"
            )

        if bucket == "confirmed-fde-split":
            if not (real_fs < addr < real_fe):
                errors.append(f"{key} {addr:#x}: confirmed-fde-split is not interior to FDE")
        elif addr != real_fs:
            errors.append(f"{key} {addr:#x}: bucket={bucket} but addr != FDE start {real_fs:#x}")

        detail = row.get("evidence_detail", "")
        m = FDE_PROSE_RE.search(detail)
        if m:
            pfs, pfe, psz = (int(g, 16) for g in m.groups())
            if (pfs, pfe, psz) != (real_fs, real_fe, real_sz):
                errors.append(
                    f"{key} {addr:#x}: evidence_detail FDE={pfs:#x}..{pfe:#x}({psz:#x}) != "
                    f"ELF {real_fs:#x}..{real_fe:#x}({real_sz:#x})"
                )
        _check_prose_locations(key, addr, detail, idx.locs_by_fde.get(real_fs, set()), errors)

    if game_fns != EXPECTED_PROMOTED_GAME_FNS:
        errors.append(
            f"{path.name}: confirmed-game-fn set {sorted(hex(a) for a in game_fns)} != "
            f"expected {sorted(hex(a) for a in EXPECTED_PROMOTED_GAME_FNS)}"
        )
    if buckets.get("confirmed-fde-split", 0) != 17 or buckets.get("confirmed-std-or-3p", 0) != 228:
        errors.append(f"{path.name}: unexpected bucket counts {dict(buckets)}")

    return all_addrs, game_fns, non_game


def validate_global_triage_entries(
    path: Path, idx: ElfEvidenceIndex, errors: List[str]
) -> Set[int]:
    _, rows = read_tsv_rows(path)
    if len(rows) != EXPECTED_GTE_ROWS:
        errors.append(f"{path.name}: expected {EXPECTED_GTE_ROWS} rows, got {len(rows)}")

    addrs: Set[int] = set()
    for lineno, row in rows:
        key = f"{path.name}:{lineno}"
        try:
            start = parse_hex(row["linux"], f"{key} linux")
            end = parse_hex(row["end"], f"{key} end")
        except ValueError as e:
            errors.append(str(e))
            continue

        if start in addrs:
            errors.append(f"{key}: duplicate linux start {start:#x}")
            continue
        addrs.add(start)

        if start == ban_sites.LOOKUP and (
            row["android"], row["module"], row["owner"], row["method"], row["probe"]
        ) != ("0x408460", "graphwar_ban_list", "GraphwarBanList", "is_connection_banned",
              "tools/ban_lookup_oracle.py"):
            errors.append(f"{key} {start:#x}: wrong ban lookup identity")

        real_end = idx.frames.get(start)
        if real_end is None:
            errors.append(f"{key} {start:#x}: linux address is not an ELF FDE start")
        elif real_end != end:
            errors.append(
                f"{key} {start:#x}: end={end:#x} != ELF FDE end {real_end:#x}"
            )

        hard = row.get("hard", "—").strip()
        if hard not in ("", "—", "-"):
            for tok in re.findall(HEX_RE, hard):
                haddr = int(tok, 16)
                if real_end is not None and not (start <= haddr < real_end):
                    errors.append(
                        f"{key} {start:#x}: hard anchor {haddr:#x} outside FDE {start:#x}..{real_end:#x}"
                    )

    return addrs


def validate_three_table_linkage(
    global_triage_path: Path,
    t248_all: Set[int],
    t248_game: Set[int],
    t248_non_game: Set[int],
    gte_addrs: Set[int],
    errors: List[str],
    idx: Optional[ElfEvidenceIndex] = None,
) -> Dict[str, int]:
    _, rows = read_tsv_rows(global_triage_path)
    if len(rows) != EXPECTED_GT_ROWS:
        errors.append(
            f"{global_triage_path.name}: expected {EXPECTED_GT_ROWS} rows, got {len(rows)}"
        )

    gt_by_addr: Dict[int, Dict[str, str]] = {}
    gt_real_missing: Set[int] = set()
    for lineno, row in rows:
        key = f"{global_triage_path.name}:{lineno}"
        try:
            addr = parse_hex(row["addr"], f"{key} addr")
        except ValueError as e:
            errors.append(str(e))
            continue
        if addr in gt_by_addr:
            errors.append(f"{key}: duplicate addr {addr:#x}")
            continue
        gt_by_addr[addr] = row
        if row["cls"] == "real-missing":
            gt_real_missing.add(addr)

    if len(gt_real_missing) != EXPECTED_GT_REAL_MISSING:
        errors.append(
            f"{global_triage_path.name}: expected {EXPECTED_GT_REAL_MISSING} real-missing rows, "
            f"got {len(gt_real_missing)}"
        )

    libraries = {addr for addr, row in gt_by_addr.items() if row["layer"] == "L6-ban"}
    if libraries != set(ban_sites.NAMES):
        errors.append(f"Unexpected L6-ban starts: {sorted(hex(a) for a in libraries ^ set(ban_sites.NAMES))}")
    def link_err(msg: str) -> None:
        errors.append(f"3-table linkage mismatch: {msg}")

    for addr, name in ban_sites.NAMES.items():
        row = gt_by_addr.get(addr, {})
        if (row.get("cls"), row.get("sub"), row.get("name"), row.get("attributed")) != (
            "na:std-mono", "spec-hash", name, "entry"
        ) or "tools/ban_lookup_oracle.py" not in row.get("evid", ""):
            link_err(f"incorrect library identity at {addr:#x}")

    collectors = {addr for addr, row in gt_by_addr.items() if row["layer"] == "L6-collect"}
    expected = {0x3BF230, *ID_COLLECTORS}
    if collectors != expected:
        errors.append(f"Unexpected L6-collect starts: {sorted(hex(a) for a in collectors ^ expected)}")
    for addr in expected:
        row = gt_by_addr.get(addr, {})
        owner, source = ID_COLLECTORS.get(addr, (None, "fixtures/owner_queries.tsv"))
        if (row.get("name") != "alloc::vec::spec_from_iter_nested::SpecFromIterNested::from_iter"
                or row.get("cls") != "na:std-mono" or row.get("sub") != "spec-from-iter"
                or source not in row.get("evid", "")
                or (owner and owner + " 的" not in row.get("evid", ""))):
            link_err(f"incorrect collector identity at {addr:#x}")

    mutations = {addr for addr, row in gt_by_addr.items() if row["layer"] == "L6-mutation"}
    if mutations != set(mutation_sites.NAMES):
        errors.append(f"Unexpected L6-mutation starts: {sorted(hex(a) for a in mutations)}")
    for addr, name in mutation_sites.NAMES.items():
        row = gt_by_addr.get(addr, {})
        kind = ("na:std-mono", "spec-from-iter") if addr == mutation_sites.COLLECT else ("na:other", "drop-glue")
        if ((row.get("cls"), row.get("sub")) != kind or row.get("name") != name
                or row.get("attributed") != "entry" or "tools/function_mutation.py" not in row.get("evid", "")):
            link_err(f"incorrect mutation specialization at {addr:#x}")
    for addr, name in ARG_COLLECTORS.items():
        row = gt_by_addr.get(addr, {})
        if (row.get("name") != name or row.get("layer") != "L6-startup"
                or row.get("cls") != "na:std-mono" or row.get("sub") != "spec-from-iter"
                or "tools/root_arg_collectors.py" not in row.get("evid", "")):
            link_err(f"incorrect startup collector at {addr:#x}")
    for addr, name in argument_helpers.NAMES.items():
        row = gt_by_addr.get(addr, {})
        if (row.get("name") != name or row.get("layer") != "L6-startup"
                or row.get("cls") != "na:other" or row.get("sub") != argument_helpers.subtype(addr)
                or row.get("attributed") != "entry" or "tools/argument_helpers.py" not in row.get("evid", "")):
            link_err(f"incorrect clap helper at {addr:#x}")
    shims = {a for a, r in gt_by_addr.items() if r["layer"] == "L6-level-once"}
    if shims != level_shims.ARCHIVED:
        errors.append(f"Unexpected L6-level-once starts: {sorted(hex(a) for a in shims ^ level_shims.ARCHIVED)}")
    try:
        for addr, expected in level_shims.identities(global_triage_path.parent).items():
            current = gt_by_addr.get(addr, {})
            if any(current.get(k) != v for k, v in expected.items()):
                link_err(f"incorrect level adapter at {addr:#x}")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        errors.append(f"Invalid level adapters: {exc}")

    audit194_expected: Dict[int, Dict[str, str]] = {}
    for group, tsv_name, tool_path, exp_n in AUDIT194_GROUPS:
        tsv_path = global_triage_path.parent / tsv_name
        try:
            _, a_rows = read_tsv_rows(tsv_path)
        except (PrerequisiteError, OSError, ValueError) as exc:
            link_err(f"cannot read {tsv_name}: {exc}")
            continue
        if len(a_rows) != exp_n:
            link_err(f"{tsv_name} expected {exp_n} rows, got {len(a_rows)}")
        for lineno, a_row in a_rows:
            key = f"{tsv_name}:{lineno}"
            try:
                addr = parse_hex(a_row["addr"], f"{key} addr")
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if addr in audit194_expected:
                link_err(f"duplicate audit194 addr {addr:#x} in {tsv_name}")
                continue
            if a_row.get("verdict") != "resolved":
                link_err(f"{key} {addr:#x} verdict != 'resolved'")
            if "unresolved_reason" in a_row and a_row["unresolved_reason"] != "-":
                link_err(f"{key} {addr:#x} resolved row has unresolved_reason={a_row['unresolved_reason']!r} != '-'")
            if a_row.get("proposed_cls") not in ("na:std-mono", "na:gdext-glue", "na:other"):
                link_err(f"{key} {addr:#x} invalid proposed_cls={a_row.get('proposed_cls')!r}")
            sub = a_row.get("proposed_sub", "").strip()
            if not sub:
                link_err(f"{key} {addr:#x} empty proposed_sub")
            grade = a_row.get("evidence_grade", "").strip()
            if grade not in ("逐位", "观测"):
                link_err(f"{key} {addr:#x} invalid evidence_grade={grade!r}")
            sym = a_row.get("concrete_symbol", "").strip()
            if not sym or sym in ("-", "—"):
                link_err(f"{key} {addr:#x} empty concrete_symbol")
            row_idx = a_row.get("idx", "").strip()
            owner = a_row.get("owner_or_caller", "").strip()
            if not row_idx or not owner:
                link_err(f"{key} {addr:#x} empty idx or owner_or_caller")
            if idx is not None:
                real_fs = idx.fde_of(addr)
                if real_fs is None:
                    link_err(f"{key} {addr:#x} not inside any ELF FDE")
                else:
                    real_fe = idx.frames[real_fs]
                    if group == "g3":
                        if not (real_fs < addr < real_fe):
                            link_err(f"{key} {addr:#x} g3 split is not FDE-interior")
                    elif addr != real_fs:
                        link_err(f"{key} {addr:#x} != ELF FDE start {real_fs:#x}")
            exp_evid = f"{grade} #{row_idx} {owner}；见 fixtures/{tsv_name} 与 {tool_path}"
            audit194_expected[addr] = {
                "group": group, "tsv": tsv_name, "cls": a_row["proposed_cls"],
                "sub": sub, "name": sym, "module": "—", "evid": exp_evid,
            }
    if len(audit194_expected) != EXPECTED_AUDIT194_ROWS:
        link_err(f"expected {EXPECTED_AUDIT194_ROWS} audit194 rows across 6 TSVs, got {len(audit194_expected)}")
    audit194_addrs = set(audit194_expected)
    if audit194_addrs & CONFIRMED_LIBRARY_STARTS:
        link_err(f"audit194 overlaps prior CONFIRMED_LIBRARY_STARTS: {sorted(hex(a) for a in audit194_addrs & CONFIRMED_LIBRARY_STARTS)}")
    if audit194_addrs & EXPECTED_PROMOTED_GAME_FNS:
        link_err(f"audit194 overlaps promoted game fns: {sorted(hex(a) for a in audit194_addrs & EXPECTED_PROMOTED_GAME_FNS)}")
    audit194_gt = {a for a, r in gt_by_addr.items() if r["layer"].startswith("L6-audit194-")}
    if audit194_gt != audit194_addrs:
        link_err(f"unexpected L6-audit194 starts: {sorted(hex(a) for a in audit194_gt ^ audit194_addrs)}")
    for addr, exp in audit194_expected.items():
        gt_row = gt_by_addr.get(addr, {})
        want_attr = "fragment" if exp["sub"].startswith("dup:") else "entry"
        if (
            gt_row.get("cls") != exp["cls"] or gt_row.get("sub") != exp["sub"]
            or gt_row.get("layer") != f"L6-audit194-{exp['group']}" or gt_row.get("module") != exp["module"]
            or gt_row.get("name") != exp["name"] or gt_row.get("attributed") != want_attr
            or gt_row.get("evid") != exp["evid"]
        ):
            link_err(f"incorrect audit194 entry at {addr:#x} (gt_name={gt_row.get('name')!r}, tsv_name={exp['name']!r})")

    if gt_real_missing & (CONFIRMED_LIBRARY_STARTS | audit194_addrs):
        link_err("library addresses still in real-missing")
    t248_real_missing = gt_real_missing & t248_all
    non_248_real_missing = gt_real_missing - t248_all
    if non_248_real_missing != EXPECTED_NON_248_REAL_MISSING:
        link_err(f"non-248 real-missing set {sorted(hex(a) for a in non_248_real_missing)} != expected {sorted(hex(a) for a in EXPECTED_NON_248_REAL_MISSING)}")
    non_game = t248_real_missing | CONFIRMED_LIBRARY_STARTS | audit194_gt
    if t248_non_game != non_game:
        missing_in_gt = sorted(hex(a) for a in t248_non_game - non_game)
        extra_in_gt = sorted(hex(a) for a in non_game - t248_non_game)
        errors.append(
            f"3-table linkage mismatch between triage_248_audit non-game (245) and global_triage candidates + confirmed library + audit194: missing_in_gt={missing_in_gt}, extra_in_gt={extra_in_gt}"
        )

    expected_union = non_game | EXPECTED_PROMOTED_GAME_FNS
    if t248_all != expected_union:
        link_err(f"triage_248_audit != candidates U libraries U audit194 U {{0x4581d0,0x4f8770,0x501d50}} (diff={sorted(hex(a) for a in t248_all ^ expected_union)})")

    no_loc = t248_game | {ban_sites.LOOKUP}
    lookup = gt_by_addr.get(ban_sites.LOOKUP, {})
    if lookup.get("name") != "graphwar_ban_list.rs::GraphwarBanList::is_connection_banned":
        link_err(f"wrong game identity at {ban_sites.LOOKUP:#x}")
    if not no_loc.issubset(gte_addrs):
        link_err(f"promoted game fns missing from global_triage_entries.tsv: {sorted(hex(a) for a in no_loc - gte_addrs)}")

    for addr in sorted(no_loc):
        gt_row = gt_by_addr.get(addr)
        if gt_row is None:
            errors.append(f"3-table linkage: promoted {addr:#x} missing from global_triage.tsv")
        elif (gt_row["cls"], gt_row["sub"], gt_row["layer"]) != ("implemented", "entry:no-loc", "L6-entry"):
            errors.append(f"3-table linkage: promoted {addr:#x} has ({gt_row['cls']}, {gt_row['sub']}, {gt_row['layer']}) in global_triage.tsv, expected ('implemented', 'entry:no-loc', 'L6-entry')")

    missing_gte = sorted(hex(a) for a in gte_addrs - set(gt_by_addr))
    if missing_gte:
        errors.append(f"3-table linkage: global_triage_entries starts absent from global_triage.tsv: {missing_gte}")

    # Validate Task B (121) + Task C (264) = 385 resolved unknown-ledger rows against global_triage.tsv.
    unknown_bc_expected: Dict[int, Dict[str, str]] = {}
    bc_specs = [("b", *x) for x in UNKNOWN_B_GROUPS] + [("c", *x) for x in UNKNOWN_C_GROUPS]
    b_addrs: Set[int] = set()
    c_addrs: Set[int] = set()
    for task, group, tsv_name, tool_path, exp_n in bc_specs:
        tsv_path = global_triage_path.parent / tsv_name
        try:
            _, u_rows = read_tsv_rows(tsv_path)
        except (PrerequisiteError, OSError, ValueError) as exc:
            link_err(f"cannot read {tsv_name}: {exc}")
            continue
        if len(u_rows) != exp_n:
            link_err(f"{tsv_name} expected {exp_n} rows, got {len(u_rows)}")
        for lineno, u_row in u_rows:
            key = f"{tsv_name}:{lineno}"
            try:
                addr = parse_hex(u_row["addr"], f"{key} addr")
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if addr in unknown_bc_expected:
                link_err(f"duplicate unknown_bc addr {addr:#x} in {tsv_name}")
                continue
            if u_row.get("verdict") != "resolved":
                link_err(f"{key} {addr:#x} verdict != 'resolved'")
            if "unresolved_reason" in u_row and u_row["unresolved_reason"] != "-":
                link_err(f"{key} {addr:#x} resolved row has unresolved_reason={u_row['unresolved_reason']!r} != '-'")
            cls = (u_row.get("proposed_cls") or u_row.get("cls") or "").strip()
            sub = (u_row.get("proposed_sub") or u_row.get("sub") or "").strip()
            grade = (u_row.get("evidence_grade") or u_row.get("grade") or "").strip()
            if cls not in ("implemented", "na:std-mono", "na:gdext-glue", "na:other"):
                link_err(f"{key} {addr:#x} invalid cls={cls!r}")
            if not sub:
                link_err(f"{key} {addr:#x} empty sub")
            if grade not in ("逐位", "观测"):
                link_err(f"{key} {addr:#x} invalid grade={grade!r}")

            exp_mod = "—"
            if task == "b":
                sym = u_row.get("concrete_symbol", "").strip()
                owner = u_row.get("owner_or_caller", "").strip()
                if not sym or sym in ("-", "—"):
                    link_err(f"{key} {addr:#x} empty concrete_symbol")
                if not owner:
                    link_err(f"{key} {addr:#x} empty owner_or_caller")
                if sub == "closure:recovered":
                    m_mod = re.search(r"src/[a-z0-9_]+\.rs", owner)
                    if m_mod is None:
                        link_err(f"{key} {addr:#x} closure:recovered missing src/<mod>.rs in owner_or_caller")
                    else:
                        exp_mod = m_mod.group(0)
                exp_name = sym
                exp_evid = f"{grade} {owner}；见 fixtures/{tsv_name} 与 {tool_path}"
                if idx is not None:
                    real_fs = idx.fde_of(addr)
                    if real_fs != addr:
                        link_err(f"{key} {addr:#x} != ELF FDE start {real_fs}")
                    else:
                        real_fe = idx.frames[real_fs]
                        real_sz = real_fe - real_fs
                        if "fde_start" in u_row:
                            try:
                                fs, fe = parse_hex(u_row["fde_start"], f"{key} fde_start"), parse_hex(u_row["fde_end"], f"{key} fde_end")
                                if (fs, fe) != (real_fs, real_fe):
                                    link_err(f"{key} {addr:#x} FDE {fs:#x}..{fe:#x} != ELF {real_fs:#x}..{real_fe:#x}")
                            except ValueError as exc:
                                errors.append(str(exc))
                        if "fde_size" in u_row:
                            try:
                                fsz_raw = u_row["fde_size"].strip()
                                fsz = int(fsz_raw, 16) if fsz_raw.startswith("0x") else int(fsz_raw)
                                if fsz != real_sz:
                                    link_err(f"{key} {addr:#x} fde_size={fsz:#x} != ELF {real_sz:#x}")
                            except ValueError:
                                link_err(f"{key} {addr:#x} invalid fde_size={u_row['fde_size']!r}")
            elif group == "mid":
                pfs, pfe = u_row.get("parent_fde_lo", "").strip(), u_row.get("parent_fde_hi", "").strip()
                enc_a, enc_d, enc_sz = u_row.get("enc_insn_addr", "").strip(), u_row.get("enc_delta", "").strip(), u_row.get("enc_insn_size", "").strip()
                pid = u_row.get("parent_identity", "").strip()
                exp_name = f"mid-insn({pfs}..{pfe}, +{enc_d}@{enc_a})"
                exp_evid = f"{grade} parent={pfs}..{pfe} ({pid})；见 fixtures/{tsv_name} 与 {tool_path}"
                if idx is not None:
                    real_fs = idx.fde_of(addr)
                    if real_fs is None or not (real_fs < addr < idx.frames[real_fs]):
                        link_err(f"{key} {addr:#x} not strictly inside an ELF FDE")
                    else:
                        real_fe = idx.frames[real_fs]
                        try:
                            lo_i, hi_i = parse_hex(pfs, f"{key} parent_fde_lo"), parse_hex(pfe, f"{key} parent_fde_hi")
                            ea_i, ed_i, esz_i = parse_hex(enc_a, f"{key} enc_insn_addr"), int(enc_d), int(enc_sz)
                            if (lo_i, hi_i) != (real_fs, real_fe):
                                link_err(f"{key} {addr:#x} parent FDE {lo_i:#x}..{hi_i:#x} != ELF {real_fs:#x}..{real_fe:#x}")
                            if not (ea_i < addr and ed_i == addr - ea_i and 0 < ed_i < esz_i):
                                link_err(f"{key} {addr:#x} invalid mid-insn span enc={ea_i:#x}+{ed_i}/{esz_i}")
                        except ValueError as exc:
                            errors.append(str(exc))
            else:
                sym = u_row.get("concrete_symbol", "").strip()
                pf, role, pos_kind = u_row.get("parent_fde", "").strip(), u_row.get("cfg_role", "").strip(), u_row.get("pos_kind", "").strip()
                if not sym or sym in ("-", "—"):
                    link_err(f"{key} {addr:#x} empty concrete_symbol")
                exp_name = sym
                exp_evid = f"{grade} parent={pf} ({role})；见 fixtures/{tsv_name} 与 {tool_path}"
                if idx is not None:
                    real_fs = idx.fde_of(addr)
                    if pos_kind == "no_fde":
                        if real_fs is not None or pf != "-":
                            link_err(f"{key} {addr:#x} no_fde mismatch (real_fs={real_fs}, parent_fde={pf!r})")
                    else:
                        if real_fs is None or not (real_fs < addr < idx.frames[real_fs]):
                            link_err(f"{key} {addr:#x} not strictly inside an ELF FDE")
                        else:
                            want_pf = f"{real_fs:#x}..{idx.frames[real_fs]:#x}"
                            if pf != want_pf:
                                link_err(f"{key} {addr:#x} parent_fde={pf!r} != ELF {want_pf!r}")

            unknown_bc_expected[addr] = {
                "layer": f"L6-unknown-{task}-{group}", "tsv": tsv_name, "cls": cls,
                "sub": sub, "module": exp_mod, "name": exp_name, "evid": exp_evid,
            }
            (b_addrs if task == "b" else c_addrs).add(addr)

    if len(b_addrs) != EXPECTED_UNKNOWN_B_ROWS:
        link_err(f"expected {EXPECTED_UNKNOWN_B_ROWS} unknown_b rows, got {len(b_addrs)}")
    if len(c_addrs) != EXPECTED_UNKNOWN_C_ROWS:
        link_err(f"expected {EXPECTED_UNKNOWN_C_ROWS} unknown_c rows, got {len(c_addrs)}")
    bc_addrs = set(unknown_bc_expected)
    if bc_addrs & audit194_addrs:
        link_err(f"unknown_bc overlaps audit194: {sorted(hex(a) for a in bc_addrs & audit194_addrs)}")
    if bc_addrs & t248_all:
        link_err(f"unknown_bc overlaps triage_248_audit: {sorted(hex(a) for a in bc_addrs & t248_all)}")
    unknown_b_gt = {a for a, r in gt_by_addr.items() if r["layer"].startswith("L6-unknown-b-")}
    unknown_c_gt = {a for a, r in gt_by_addr.items() if r["layer"].startswith("L6-unknown-c-")}
    expected_b_gt = b_addrs - V2_TASK_B_SUPERSEDED
    if unknown_b_gt != expected_b_gt:
        link_err(f"unexpected L6-unknown-b starts: {sorted(hex(a) for a in unknown_b_gt ^ expected_b_gt)}")
    if unknown_c_gt != c_addrs:
        link_err(f"unexpected L6-unknown-c starts: {sorted(hex(a) for a in unknown_c_gt ^ c_addrs)}")
    for addr, exp in unknown_bc_expected.items():
        if addr in V2_TASK_B_SUPERSEDED:
            continue
        gt_row = gt_by_addr.get(addr, {})
        want_attr = "fragment" if exp["sub"] == "dup:ghidra-split" else ("closure" if exp["sub"] == "closure:recovered" else "entry")
        if (
            gt_row.get("cls") != exp["cls"] or gt_row.get("sub") != exp["sub"]
            or gt_row.get("layer") != exp["layer"] or gt_row.get("module") != exp["module"]
            or gt_row.get("name") != exp["name"] or gt_row.get("attributed") != want_attr
            or gt_row.get("evid") != exp["evid"]
        ):
            link_err(f"incorrect unknown_bc entry at {addr:#x} (gt_name={gt_row.get('name')!r}, tsv_name={exp['name']!r})")

    v2_stats = _validate_v2_ledgers(
        global_triage_path.parent, gt_by_addr, errors, idx=idx
    )
    import check_evidence_ledgers_v3 as cel_v3
    v3_stats = cel_v3.validate_v3_ledgers(
        global_triage_path.parent, gt_by_addr, errors, sys.modules[__name__], idx=idx
    )

    return {
        "gt_rows": len(rows),
        "gt_real_missing": len(gt_real_missing),
        "audit194_rows": len(audit194_gt),
        "unknown_b_rows": len(unknown_b_gt),
        "unknown_c_rows": len(unknown_c_gt),
        "v2_in_denom_rows": v2_stats["v2_in_denom_rows"],
        "v2_off_denom_rows": v2_stats["v2_off_denom_rows"],
        "v2_off_denom_unique_rows": v2_stats["v2_off_denom_unique_rows"],
        "v2_off_denom_overlap_rows": v2_stats["v2_off_denom_overlap_rows"],
        "v2_src_gaps": v2_stats["v2_src_gaps"],
        "v3_in_denom_rows": v3_stats["v3_in_denom_rows"],
        "v3_live_rows": v3_stats["v3_live_rows"],
        "fde_review_rows": v3_stats["fde_review_rows"],
        "v3_off_denom_rows": v3_stats["v3_off_denom_rows"],
    }


def _check_text_fde_start(
    key: str, addr: int, idx: Optional[ElfEvidenceIndex], errors: List[str],
    *, fde_end_str: Optional[str] = None, fde_size_str: Optional[str] = None,
) -> None:
    if idx is None:
        return
    text_end = idx.text_va + len(idx.text_bytes)
    if not (idx.text_va <= addr < text_end):
        errors.append(f"v2 ledger mismatch: {key} {addr:#x} not inside .text")
        return
    real_end = idx.frames.get(addr)
    if real_end is None:
        errors.append(f"v2 ledger mismatch: {key} {addr:#x} is not an ELF FDE start")
        return
    if fde_end_str is not None:
        try:
            fe = parse_hex(fde_end_str, f"{key} fde_end")
            if fe != real_end:
                errors.append(f"v2 ledger mismatch: {key} {addr:#x} fde_end={fe:#x} != ELF {real_end:#x}")
        except ValueError as exc:
            errors.append(str(exc))
    if fde_size_str is not None:
        try:
            raw = fde_size_str.strip()
            fsz = int(raw, 16) if raw.startswith("0x") else int(raw)
            if fsz != real_end - addr:
                errors.append(
                    f"v2 ledger mismatch: {key} {addr:#x} fde_size={fsz:#x} != ELF {real_end - addr:#x}"
                )
        except ValueError:
            errors.append(f"v2 ledger mismatch: {key} {addr:#x} invalid fde_size={fde_size_str!r}")


def _record_v2_src_gap(
    tsv_name: str, addr: int, r: Dict[str, str], found_gaps: Set[Tuple[int, str]]
) -> None:
    sg = r.get("src_gap", "").strip()
    bp = r.get("behavioral_parity", "").strip()
    sp = r.get("src_parity", "").strip()
    cls = (r.get("proposed_cls") or r.get("cls") or "").strip()
    has_missing = any(
        r.get(c, "").strip() not in ("", "no", "none", "false", "-", "—")
        for c in ("src_missing_behavior", "has_missing_src_behavior")
    )
    if (
        (sg and sg not in ("none", "-", "—"))
        or has_missing
        or (bp and bp not in ("n/a", "verified-live"))
        or (sp and not sp.startswith(("n/a", "parity-ok")))
        or cls == "real-missing"
        or "gap" in r.get("verdict", "").lower()
    ):
        found_gaps.add((addr, tsv_name))


def _check_overlap_consistency(
    addr: int,
    recs: List[Tuple[str, Dict[str, str]]],
    olap: Dict[str, str],
    errors: List[str],
    idx: Optional[ElfEvidenceIndex] = None,
) -> None:
    _check_text_fde_start(
        f"{OVERLAP_LEDGER_NAME}:{addr:#x}", addr, idx, errors,
        fde_end_str=olap.get("fde_end"), fde_size_str=olap.get("fde_size"),
    )
    if olap.get("identity_agreement") != "consistent":
        errors.append(f"v2 off-denom contradictory attribution: {addr:#x} identity_agreement={olap.get('identity_agreement')!r}")
        return
    by_tsv = {t: r for t, r in recs}
    rf = by_tsv.get("v2_task_f_c5missed.tsv")
    rh = by_tsv.get("v2_task_h_missing_fdes.tsv")
    if rf is None or rh is None:
        errors.append(f"v2 off-denom cross-table duplicate: {addr:#x} sources={sorted(by_tsv)} != F∩H")
        return
    f_sym, f_kind, f_grade = rf["concrete_symbol"].strip(), rf["identity_kind"].strip(), rf["evidence_grade"].strip()
    h_verdict, h_grade, h_fam = rh["verdict"].strip(), rh["evidence_tier"].strip(), rh["struct_family"].strip()
    want_strength = "both-resolved" if h_verdict == "resolved" else "f-stronger-h-weak-preclass"
    if (
        olap.get("task_f_verdict") != "resolved"
        or f_sym != olap.get("task_f_symbol")
        or f_grade != olap.get("task_f_grade")
        or h_verdict != olap.get("task_h_verdict")
        or h_grade != olap.get("task_h_grade")
        or h_fam != olap.get("task_h_struct_family")
        or olap.get("verdict_strength_status") != want_strength
        or olap.get("effective_verdict") != "resolved"
        or olap.get("effective_grade") != f_grade
        or olap.get("effective_identity_kind") != f_kind
        or olap.get("effective_symbol") != f_sym
    ):
        errors.append(
            f"v2 off-denom contradictory attribution: {addr:#x} F/H or effective verdict diverges from {OVERLAP_LEDGER_NAME} "
            f"(F={f_sym!r}/{f_grade}, H={h_verdict}/{h_fam}, strength={olap.get('verdict_strength_status')!r}, eff={olap.get('effective_verdict')!r})"
        )
        return
    want_h_fam = (
        "tiny_fmt_write_str_stub" if "fmt::Error" in f_sym
        else "weak_caller_vtable_fn" if f_kind == "game_closure_icf"
        else "fmt_debug_display_impl" if f_kind == "third_party_fmt_impl"
        else "tiny_fmt_delegate_stub"
    )
    if h_fam != want_h_fam:
        errors.append(
            f"v2 off-denom contradictory attribution: {addr:#x} Task F ({f_kind}) conflicts with Task H struct_family={h_fam!r} (expected {want_h_fam!r})"
        )


def _validate_v2_ledgers(
    fixtures_dir: Path,
    gt_by_addr: Dict[int, Dict[str, str]],
    errors: List[str],
    idx: Optional[ElfEvidenceIndex] = None,
) -> Dict[str, int]:
    """Validate all 12 Campaign v2 ledgers (8 in-denom formal layers, 5 off-denom sets, src_gap & A2 overlap)."""
    v2_expected: Dict[int, Dict[str, str]] = {}
    must_stay_unknown: Dict[int, str] = {}
    found_gaps: Set[Tuple[int, str]] = set()
    global_off: Dict[int, List[Tuple[str, Dict[str, str]]]] = collections.defaultdict(list)
    off_denom_raw = 0

    def record_in_denom(
        layer: str, tsv_name: str, addr: int, cls: str, sub: str,
        module: str, name: str, attributed: str, evid: str,
    ) -> None:
        if addr in v2_expected:
            errors.append(f"v2 ledger mismatch: duplicate in-denom addr {addr:#x} in {tsv_name}")
            return
        v2_expected[addr] = {
            "layer": layer, "tsv": tsv_name, "cls": cls, "sub": sub,
            "module": module, "name": name, "attributed": attributed, "evid": evid,
        }

    def load_v2(tsv_name: str, exp_n: int) -> List[Tuple[int, Dict[str, str]]]:
        _, rows = read_tsv_rows(fixtures_dir / tsv_name)
        if len(rows) != exp_n:
            errors.append(f"v2 ledger mismatch: {tsv_name} expected {exp_n} rows, got {len(rows)}")
        return rows

    # 1. v2_task_b_review.tsv (8)
    tsv_name = "v2_task_b_review.tsv"
    for lineno, r in load_v2(tsv_name, 8):
        key = f"{tsv_name}:{lineno}"
        addr = parse_hex(r["addr"], f"{key} addr")
        _check_text_fde_start(key, addr, idx, errors, fde_size_str=r.get("fde_size"))
        _record_v2_src_gap(tsv_name, addr, r, found_gaps)
        cls, sub, sym = r["proposed_cls"].strip(), r["proposed_sub"].strip(), r["concrete_symbol"].strip()
        if sub == "closure:recovered":
            m = re.search(r"graphwarrust::([a-z0-9_]+)::", sym)
            module, attributed = (f"src/{m.group(1)}.rs" if m else "—"), "closure"
        else:
            module, attributed = "—", "entry"
        evid = f"{r['evidence_grade'].strip()} {r['task_id'].strip()} ({r['verdict'].strip()}) {r['linux_callers_and_slots'].strip()}；见 fixtures/{tsv_name} 与 tools/v2_task_b_review.py"
        record_in_denom("L6-v2-task-b", tsv_name, addr, cls, sub, module, sym, attributed, evid)

    # 2. v2_task_c23_parents.tsv (136: 117 in-denom [7 prior L6 + 110 L6-v2-c23] + 19 off-denom)
    tsv_name = "v2_task_c23_parents.tsv"
    c23_off_seen: Set[int] = set()
    for lineno, r in load_v2(tsv_name, 136):
        key = f"{tsv_name}:{lineno}"
        addr = parse_hex(r["addr"], f"{key} addr")
        _check_text_fde_start(key, addr, idx, errors, fde_end_str=r.get("fde_end"), fde_size_str=r.get("fde_size"))
        _record_v2_src_gap(tsv_name, addr, r, found_gaps)
        if r.get("in_ghidra_13263") == "false":
            if addr in c23_off_seen:
                errors.append(f"v2 off-denom mismatch: duplicate {addr:#x} in {tsv_name}")
            else:
                c23_off_seen.add(addr)
                global_off[addr].append((tsv_name, r))
                off_denom_raw += 1
            if addr in gt_by_addr:
                errors.append(f"v2 off-denom leakage: {key} {addr:#x} present in global_triage.tsv")
            continue
        cls, sub, sym = r["proposed_cls"].strip(), r["proposed_sub"].strip(), r["concrete_symbol"].strip()
        if addr in V2_C23_PRIOR_L6:
            gt_row = gt_by_addr.get(addr, {})
            if gt_row.get("cls") != cls or gt_row.get("sub") != sub or gt_row.get("layer") != "L6-unknown-b-std":
                errors.append(f"v2 ledger mismatch: {key} {addr:#x} prior L6-unknown-b-std mismatch")
            continue
        evid = f"{r['evidence_grade'].strip()} {r['subtask'].strip()} {r['owner_or_caller'].strip()}；见 fixtures/{tsv_name} 与 tools/v2_task_c23_parents.py"
        record_in_denom("L6-v2-c23", tsv_name, addr, cls, sub, "—", sym, "entry", evid)
    if len(c23_off_seen) != 19:
        errors.append(f"v2 ledger mismatch: {tsv_name} expected 19 off-denom rows, got {len(c23_off_seen)}")

    # 3-4. v2_task_d12_calls.tsv (95) & v2_task_d34_calls_lea.tsv (40)
    for tsv_name, exp_n, layer, cls_k, sub_k, tag_k, has_end in (
        ("v2_task_d12_calls.tsv", 95, "L6-v2-d12", "cls", "sub", "partition", True),
        ("v2_task_d34_calls_lea.tsv", 40, "L6-v2-d34", "proposed_cls", "proposed_sub", "subtask", False),
    ):
        tool_name = tsv_name.replace(".tsv", ".py")
        for lineno, r in load_v2(tsv_name, exp_n):
            key = f"{tsv_name}:{lineno}"
            addr = parse_hex(r["addr"], f"{key} addr")
            _check_text_fde_start(key, addr, idx, errors, fde_end_str=(r.get("fde_end") if has_end else None), fde_size_str=r.get("fde_size"))
            _record_v2_src_gap(tsv_name, addr, r, found_gaps)
            cls, sub, sym = r[cls_k].strip(), r[sub_k].strip(), r["concrete_symbol"].strip()
            module = "—"
            if cls == "real-missing":
                m = re.search(r"graphwarrust::([a-z0-9_]+)::", sym)
                if m:
                    module = f"src/{m.group(1)}.rs"
            evid = f"{r['evidence_grade'].strip()} {r[tag_k].strip()} {r['owner_or_caller'].strip()}；见 fixtures/{tsv_name} 与 tools/{tool_name}"
            if addr == 0x4EB2C0:
                if (cls, sub, sym) != ("real-missing", "entry:no-loc", "graphwarrust::effect_drawer::EffectDrawer::clear_state"):
                    errors.append(f"{key}: {layer} entry at {addr:#x} changed the historical SG-02 signal")
                cls = "implemented"
                evid += "；SG-02 已接入，见 fixtures/v3_gap_b2_effect_drawer.tsv"
            if addr == 0x4B9490:
                old = '"graphwarrust::backtracer::signal_handler [Linux-only extern ""C"" fn(c_int) for SIGUSR1/SIGUSR2]"'
                if (cls, sub, sym) != ("real-missing", "backtracer", old):
                    errors.append(f"{key}: {layer} entry at {addr:#x} changed the historical SG-03 signal")
                cls, sub, sym = "implemented", "entry:no-loc", "graphwarrust::backtracer::handle_interrupt"
                evid += "；SG-03 名称据 Linux 2.0.50 推断，抓栈延后，见 docs/06-verification.md §235 与 fixtures/v3_gap_b3_signal_handler.tsv"
            record_in_denom(layer, tsv_name, addr, cls, sub, module, sym, "entry", evid)

    # 5-6. v2_task_e13_short.tsv (286) & v2_task_e2_short.tsv (273)
    for tsv_name, exp_n, layer, fixed_tag in (
        ("v2_task_e13_short.tsv", 286, "L6-v2-e13", None),
        ("v2_task_e2_short.tsv", 273, "L6-v2-e2", "E2"),
    ):
        tool_name = tsv_name.replace(".tsv", ".py")
        for lineno, r in load_v2(tsv_name, exp_n):
            key = f"{tsv_name}:{lineno}"
            addr = parse_hex(r["addr"], f"{key} addr")
            _check_text_fde_start(key, addr, idx, errors, fde_size_str=r.get("fde_size"))
            _record_v2_src_gap(tsv_name, addr, r, found_gaps)
            if r.get("verdict") != "resolved":
                must_stay_unknown[addr] = key
                continue
            tag = fixed_tag or r["subtask"].strip()
            evid = f"{r['evidence_grade'].strip()} {tag} {r['raw_byte_group'].strip()}；见 fixtures/{tsv_name} 与 tools/{tool_name}"
            record_in_denom(layer, tsv_name, addr, r["proposed_cls"].strip(), r["proposed_sub"].strip(), "—", r["concrete_symbol"].strip(), "entry", evid)

    # 7-8. v2_task_g13_preclass.tsv (1,049) & v2_task_g46_preclass.tsv (684)
    for tsv_name, exp_n, layer, fam_map, use_bin_ev in (
        ("v2_task_g13_preclass.tsv", 1049, "L6-v2-g13", V2_G13_FAMILY_SUB, True),
        ("v2_task_g46_preclass.tsv", 684, "L6-v2-g46", V2_G46_FAMILY_SUB, False),
    ):
        tool_name = tsv_name.replace(".tsv", ".py")
        for lineno, r in load_v2(tsv_name, exp_n):
            key = f"{tsv_name}:{lineno}"
            addr = parse_hex(r["addr"], f"{key} addr")
            _check_text_fde_start(key, addr, idx, errors, fde_size_str=r.get("fde_size"))
            _record_v2_src_gap(tsv_name, addr, r, found_gaps)
            if r.get("verdict") != "resolved":
                must_stay_unknown[addr] = key
                continue
            fam = r["preclass_family"].strip()
            if use_bin_ev:
                bin_ev = r["binary_evidence"].strip()
                sym = f"{fam} ({bin_ev.split(';')[0].strip() if bin_ev else fam})"
            else:
                sym = r["concrete_symbol"].strip()
            evid = f"{r['evidence_grade'].strip()} {r['bucket'].strip()} {fam}；见 fixtures/{tsv_name} 与 tools/{tool_name}"
            record_in_denom(layer, tsv_name, addr, r["proposed_cls"].strip(), fam_map.get(fam, ""), "—", sym, "entry", evid)

    # Verify exact 1-to-1 match of all L6-v2-* rows (allowing exact 34 L6-v3-a3-errata overrides)
    import global_triage_v3 as gtv3
    errata_addrs = set(gtv3.V3_A3_ERRATA_SPECS)
    v2_gt_addrs = {a for a, r in gt_by_addr.items() if r["layer"].startswith("L6-v2-")}
    v2_errata_gt = {a for a, r in gt_by_addr.items() if r["layer"] == "L6-v3-a3-errata"}
    if v2_errata_gt != errata_addrs or (v2_gt_addrs | v2_errata_gt) != set(v2_expected):
        errors.append(
            "v2 ledger mismatch: unexpected L6-v2-*/errata starts in global_triage.tsv: "
            f"{sorted(hex(a) for a in (v2_gt_addrs | v2_errata_gt) ^ set(v2_expected))[:10]}"
        )
    for addr, exp in v2_expected.items():
        if addr in errata_addrs:
            continue
        gt_row = gt_by_addr.get(addr, {})
        if any(gt_row.get(k) != exp[k] for k in ("cls", "sub", "layer", "module", "name", "attributed", "evid")):
            errors.append(
                f"v2 ledger mismatch: incorrect {exp['layer']} entry at {addr:#x} "
                f"(gt=({gt_row.get('cls')},{gt_row.get('sub')},{gt_row.get('layer')}), "
                f"exp=({exp['cls']},{exp['sub']},{exp['layer']}))"
            )
    for addr, key in must_stay_unknown.items():
        gt_row = gt_by_addr.get(addr, {})
        if gt_row.get("layer", "").startswith("L6-v2-"):
            errors.append(
                f"v2 preclass/unknown leakage: {key} {addr:#x} must not be wired into L6-v2-*, "
                f"got {gt_row.get('cls')}/{gt_row.get('layer')}"
            )

    # 9-12. Off-denominator ledgers with GLOBAL cross-table tracking (A2 seen_off fix)
    for off_tsv, key_col, exp_n in EXPECTED_V2_OFFDENOM_SPECS:
        _, off_rows = read_tsv_rows(fixtures_dir / off_tsv)
        if len(off_rows) != exp_n:
            errors.append(f"v2 off-denom mismatch: {off_tsv} expected {exp_n} rows, got {len(off_rows)}")
        seen_in_table: Set[int] = set()
        for lineno, r in off_rows:
            key = f"{off_tsv}:{lineno}"
            addr = parse_hex(r[key_col], f"{key} {key_col}")
            _record_v2_src_gap(off_tsv, addr, r, found_gaps)
            if addr in seen_in_table:
                errors.append(f"v2 off-denom mismatch: duplicate {addr:#x} in {off_tsv}")
                continue
            seen_in_table.add(addr)
            global_off[addr].append((off_tsv, r))
            off_denom_raw += 1
            if addr in gt_by_addr:
                errors.append(f"v2 off-denom leakage: {key} {addr:#x} present in global_triage.tsv")
            _check_text_fde_start(key, addr, idx, errors, fde_end_str=r.get("fde_end"), fde_size_str=r.get("fde_size"))

    # A2: Global off-denom counts, full .text FDE partition, and F ∩ H overlap reconciliation
    if off_denom_raw != EXPECTED_V2_OFFDENOM_RAW:
        errors.append(f"v2 off-denom mismatch: raw total {off_denom_raw} != {EXPECTED_V2_OFFDENOM_RAW}")
    if len(global_off) != EXPECTED_V2_OFFDENOM_UNIQUE:
        errors.append(f"v2 off-denom mismatch: unique addrs {len(global_off)} != {EXPECTED_V2_OFFDENOM_UNIQUE}")
    if idx is not None:
        text_hi = idx.text_va + len(idx.text_bytes)
        want_off = {a for a in idx.frames if idx.text_va <= a < text_hi} - set(gt_by_addr)
        if set(global_off) != want_off:
            errors.append(f"v2 off-denom partition mismatch: diff vs missing .text FDEs = {len(set(global_off) ^ want_off)}")

    actual_overlaps = {a: recs for a, recs in global_off.items() if len(recs) > 1}
    olap_path = fixtures_dir / OVERLAP_LEDGER_NAME
    reconciled: Dict[int, Dict[str, str]] = {}
    try:
        _, olap_rows = read_tsv_rows(olap_path)
        for lineno, r in olap_rows:
            a = parse_hex(r["addr"], f"{OVERLAP_LEDGER_NAME}:{lineno} addr")
            if a in reconciled:
                errors.append(f"v2 off-denom overlap mismatch: duplicate {a:#x} in {OVERLAP_LEDGER_NAME}")
            reconciled[a] = r
    except (PrerequisiteError, OSError, ValueError) as exc:
        errors.append(f"v2 off-denom overlap ledger error: {exc}")

    if len(actual_overlaps) != EXPECTED_V2_OFFDENOM_OVERLAP:
        errors.append(f"v2 off-denom cross-table duplicate: expected {EXPECTED_V2_OFFDENOM_OVERLAP} overlaps, got {len(actual_overlaps)}")
    for a, recs in sorted(actual_overlaps.items()):
        tables = sorted(t for t, _ in recs)
        if a not in reconciled:
            errors.append(f"v2 off-denom cross-table duplicate: unexpected overlap {a:#x} across {tables}")
        else:
            exp_tables = sorted(reconciled[a]["sources"].split(";"))
            if tables != exp_tables:
                errors.append(f"v2 off-denom cross-table duplicate: {a:#x} in {tables}, expected {exp_tables}")
            else:
                _check_overlap_consistency(a, recs, reconciled[a], errors, idx=idx)
    for a in sorted(set(reconciled) - set(actual_overlaps)):
        errors.append(f"v2 off-denom overlap ledger stale: {a:#x} not overlapping across tables")

    # A1: Source-gap omission guard across ALL 12 v2 ledgers
    extra_gaps = found_gaps - EXPECTED_V2_SRC_GAPS
    missing_gaps = EXPECTED_V2_SRC_GAPS - found_gaps
    if extra_gaps:
        errors.append(f"v2 src_gap omission: unregistered source gap(s) {sorted((hex(a), fn) for a, fn in extra_gaps)}")
    if missing_gaps:
        errors.append(f"v2 src_gap registry stale: missing registered gap(s) {sorted((hex(a), fn) for a, fn in missing_gaps)}")

    return {
        "v2_in_denom_rows": len(v2_expected),
        "v2_off_denom_rows": off_denom_raw,
        "v2_off_denom_unique_rows": len(global_off),
        "v2_off_denom_overlap_rows": len(actual_overlaps),
        "v2_src_gaps": len(found_gaps),
    }


def validate_v2_doc_sync(root: Path, errors: List[str]) -> None:
    """Verify permanent docs list all 5 v2 source gaps (incl. 0x3b7dd0), 1,545 unique off-denom, and 0x52da20."""
    import check_evidence_ledgers_v3 as cel_v3
    cel_v3.validate_v2_doc_sync(root, EXPECTED_V2_SRC_GAPS, errors)


def validate_cross_platform_helpers(path: Path, errors: List[str], *, root: Path) -> int:
    headers, rows = read_tsv_rows(path)
    required = {
        "classification",
        "evidence_grade",
        "target_2060_support",
        "target_2060_counter_evidence",
        "rebuild_status",
        "module",
        "owner",
        "method",
        "rebuild_call_sites",
        "notes",
    }
    missing = required - set(headers)
    if missing:
        errors.append(f"{path.name}: missing required audit columns {sorted(missing)}")
        return len(rows)

    files = {}

    def source_line(ref: str) -> str:
        match = re.fullmatch(r"((?:src|re/scaffold)/\w+\.rs):([1-9]\d*)", ref)
        if not match:
            return ""
        filename, number = match.groups()
        if filename not in files:
            source = root / filename
            files[filename] = source.read_text(encoding="utf-8").splitlines() if source.is_file() else []
        lines = files[filename]
        if int(number) > len(lines):
            return ""
        return lines[int(number) - 1].split("//", 1)[0]

    counts: Dict[str, int] = collections.Counter()
    for lineno, row in rows:
        key = f"{path.name}:{lineno}"
        cls = row["classification"]
        counts[cls] += 1
        if cls == "inferred-still-present-inlined" and row["evidence_grade"] != "推断":
            errors.append(f"{key}: inferred-still-present-inlined must carry evidence_grade='推断'")
        if not row["target_2060_support"].strip() or row["target_2060_support"].strip() in ("-", "—"):
            errors.append(f"{key}: empty target_2060_support")
        if (
            not row["target_2060_counter_evidence"].strip()
            or row["target_2060_counter_evidence"].strip() in ("-", "—")
        ):
            errors.append(f"{key}: empty target_2060_counter_evidence")
        historical = cls == "historical-standalone"
        status = "removed-historical-or-unused" if historical else "kept-wired"
        if row["rebuild_status"] != status:
            errors.append(f"{key}: {cls} requires rebuild_status={status} in this ledger")
        if not historical:
            name = re.escape(row["method"])
            definition = re.search(rf"src/{re.escape(row['module'])}\.rs:\d+", row["notes"])
            if not definition or not re.search(rf"\bfn\s+{name}\s*\(", source_line(definition[0])):
                errors.append(f"{key}: stale definition for {row['method']} in notes")
            for site in row["rebuild_call_sites"].split(","):
                if not re.search(rf"(?:\.|::){name}\s*\(", source_line(site.strip())):
                    errors.append(f"{key}: stale call to {row['method']} at {site.strip()}")
                elif name == "get_data":
                    # All six workers share a method name. Check the manager
                    # requested in this statement, including local type aliases.
                    filename, n = site.strip().split(":")
                    code = "\n".join(s.split("//", 1)[0] for s in files[filename][:int(n)])
                    statement = code.rstrip().removesuffix(";").rsplit(";", 1)[-1]
                    lookup = re.search(
                        r"\bget_module_wk\s*::\s*<\s*(\w+)\s*>\s*\([^;]*?\)"
                        r"\s*\.unwrap\(\)\s*\.borrow\(\)\s*\.get_data\(\)\s*$",
                        statement,
                    )
                    module = "\n".join(files.get(f"src/{row['module']}.rs", []))
                    owner = re.escape(row["owner"])
                    aliases = re.findall(rf"^\s*pub type (\w+)\s*=\s*{owner};", module, re.M)
                    if not lookup or lookup[1] not in (row["owner"], *aliases):
                        errors.append(f"{key}: wrong get_data receiver for {row['owner']} at {site.strip()}")

    if dict(counts) != EXPECTED_CPH_COUNTS:
        errors.append(
            f"{path.name}: classification counts {dict(counts)} != expected {EXPECTED_CPH_COUNTS}"
        )
    return len(rows)


def validate_ledgers(
    fixtures_dir: Path, idx: ElfEvidenceIndex, *, root: Optional[Path] = None, check_docs: bool = False
) -> Tuple[List[str], Dict[str, int]]:
    errors: List[str] = []
    repo_root = root or default_repo_root()
    c08_stats = validate_c08_adjudications(fixtures_dir / "c08_adjudications.tsv", idx, errors)
    t248_all, t248_game, t248_non_game = validate_triage_248(
        fixtures_dir / "triage_248_audit.tsv", idx, errors
    )
    gte_addrs = validate_global_triage_entries(
        fixtures_dir / "global_triage_entries.tsv", idx, errors
    )
    link_stats = validate_three_table_linkage(
        fixtures_dir / "global_triage.tsv",
        t248_all,
        t248_game,
        t248_non_game,
        gte_addrs,
        errors,
        idx=idx,
    )
    cph_rows = validate_cross_platform_helpers(
        fixtures_dir / "cross_platform_helpers.tsv", errors, root=repo_root
    )
    if check_docs:
        validate_v2_doc_sync(repo_root, errors)
        import check_evidence_ledgers_v3 as cel_v3
        cel_v3.validate_v3_doc_sync(repo_root, errors)
    summary = {
        "fdes": len(idx.frames),
        "c08_rows": c08_stats["rows"],
        "c08_prose_locs": c08_stats["prose_locs"],
        "t248_rows": len(t248_all),
        "gte_rows": len(gte_addrs),
        "gt_rows": link_stats["gt_rows"],
        "gt_real_missing": link_stats["gt_real_missing"],
        "audit194_rows": link_stats["audit194_rows"],
        "unknown_b_rows": link_stats["unknown_b_rows"],
        "unknown_c_rows": link_stats["unknown_c_rows"],
        "v2_in_denom_rows": link_stats["v2_in_denom_rows"],
        "v2_off_denom_rows": link_stats["v2_off_denom_rows"],
        "v2_off_denom_unique_rows": link_stats["v2_off_denom_unique_rows"],
        "v2_off_denom_overlap_rows": link_stats["v2_off_denom_overlap_rows"],
        "v2_src_gaps": link_stats["v2_src_gaps"],
        "v3_in_denom_rows": link_stats["v3_in_denom_rows"],
        "v3_live_rows": link_stats["v3_live_rows"],
        "fde_review_rows": link_stats["fde_review_rows"],
        "v3_off_denom_rows": link_stats["v3_off_denom_rows"],
        "cph_rows": cph_rows,
    }
    return errors, summary


def default_repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def default_reference_dir(root: Optional[Path] = None) -> Path:
    env = os.environ.get("GW2_REFERENCE_DIR") or os.environ.get("GW2_REFERENCE")
    if env:
        p = Path(env)
        if p.is_dir():
            return p.resolve()
    base = (root or default_repo_root()).resolve()
    local = base / ".reference"
    if local.is_dir():
        return local
    try:
        common = subprocess.check_output(
            ["git", "-C", str(base), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        cand = (base / common).resolve().parent / ".reference"
        if cand.is_dir():
            return cand
    except (OSError, subprocess.CalledProcessError):
        pass
    return local


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=(
            "Validate C-08, triage-248, global_triage_entries, 3-table linkage, and "
            "cross_platform_helpers ledgers against pinned Linux 2.0.60 libgraphwarrust.so."
        )
    )
    ap.add_argument(
        "--check",
        action="store_true",
        help="run full ledger verification and exit non-zero on any discrepancy",
    )
    ap.add_argument(
        "--check-docs",
        action="store_true",
        help="also verify permanent docs sync (all 5 v2 source gaps, 1,545 unique off-denom, 0x52da20)",
    )
    ap.add_argument(
        "--root",
        type=Path,
        default=default_repo_root(),
        help="repository root (default: derived from script path)",
    )
    ap.add_argument(
        "--fixtures-dir",
        type=Path,
        default=None,
        help="override fixtures directory (default: <root>/re/fixtures)",
    )
    ap.add_argument(
        "--so",
        type=Path,
        default=None,
        help="override Linux libgraphwarrust.so path (default: <root>/.reference/game/libgraphwarrust.so)",
    )
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = build_arg_parser()
    args = ap.parse_args(argv)
    if not args.check:
        ap.print_help()
        return 0

    root = args.root.resolve()
    fixtures_dir = (args.fixtures_dir or (root / "re" / "fixtures")).resolve()
    so_path = (args.so or (default_reference_dir(root) / "game" / "libgraphwarrust.so")).resolve()
    tools_dir = Path(__file__).resolve().parent

    idx = load_elf_index(so_path, tools_dir)
    errors, summary = validate_ledgers(fixtures_dir, idx, root=root, check_docs=args.check_docs)
    print(
        f"Linux SHA-256 {idx.sha256}, {summary['fdes']} FDEs | "
        f"c08={summary['c08_rows']} (prose_locs={summary['c08_prose_locs']}), "
        f"triage_248={summary['t248_rows']}, entries={summary['gte_rows']}, "
        f"global_triage={summary['gt_rows']} (real_missing={summary['gt_real_missing']}, "
        f"audit194={summary['audit194_rows']}, unknown_b={summary['unknown_b_rows']}, "
        f"unknown_c={summary['unknown_c_rows']}, v2_in={summary['v2_in_denom_rows']}, "
        f"v2_off_raw={summary['v2_off_denom_rows']}/uniq={summary['v2_off_denom_unique_rows']}/overlap={summary['v2_off_denom_overlap_rows']}, "
        f"v2_src_gaps={summary['v2_src_gaps']}, v3_in={summary['v3_in_denom_rows']}, "
        f"v3_live={summary['v3_live_rows']}, fde_review={summary['fde_review_rows']}, v3_off={summary['v3_off_denom_rows']}), "
        f"cross_platform_helpers={summary['cph_rows']}"
    )
    if errors:
        for err in errors:
            print(f"FAIL: {err}", file=sys.stderr)
        print(f"check_evidence_ledgers: {len(errors)} failure(s)", file=sys.stderr)
        return 1
    print("check_evidence_ledgers: OK (0 discrepancies)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (PrerequisiteError, OSError, ValueError, KeyError, ImportError, subprocess.CalledProcessError) as exc:
        print(f"Cannot validate: {exc}", file=sys.stderr)
        sys.exit(2)
