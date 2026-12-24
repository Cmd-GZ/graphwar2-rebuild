#!/usr/bin/env python3
"""Automated machine-evidence validator for Wave F reverse-engineering ledgers.

Verifies directly against the pinned Linux 2.0.60 `.reference/game/libgraphwarrust.so`
(`readelf -wf` `.eh_frame` FDEs + `re/tools/loc_xrefs.py` `.rela.dyn` & `panic::Location`
xrefs + Capstone-verified RIP-relative LEA code refs):

1. `re/fixtures/c08_adjudications.tsv` (261 rows):
   - Structured `fde_start`, `fde_end`, `fde_size`, `locations`, `got_slots`, `callers`
     match exact ELF ground truth;
   - `machine_evidence` `FDE=0x..0x..(0x..)` range and every `src/<file>.rs:<line>`
     (including comma-separated shorthand continuations) match the enclosing FDE.
2. `re/fixtures/triage_248_audit.tsv` (248 rows):
   - Structured `fde_start`, `fde_end`, `fde_size` match exact ELF FDEs;
   - `confirmed-fde-split` rows are strictly interior (`fde_start < addr < fde_end`);
     other rows satisfy `addr == fde_start`;
   - Any `FDE=` range or `src/<file>.rs:<line>` in `evidence_detail` matches ELF truth.
3. `re/fixtures/global_triage_entries.tsv` (132 rows):
   - `linux` is an exact FDE start and `end` is its exact exclusive FDE end;
   - Non-dash `hard` addresses lie inside `[linux, end)`.
4. Three-table cross-linkage (`global_triage.tsv` <-> `triage_248_audit.tsv` <->
   `global_triage_entries.tsv`):
   - The 248 historical starts partition into current candidates, verified
     library or compiler entries and three promoted game functions.
   - Level adapters match the parent, ordinal, slot and shared levels in
     `level_shims.tsv` and `campaign_callbacks.tsv`.
   - All 3 promoted game functions appear in `global_triage_entries.tsv` (132) and are
     classified `implemented / entry:no-loc / L6-entry` in `global_triage.tsv`;
   - All 132 `global_triage_entries.tsv` Linux starts exist in `global_triage.tsv`.
5. `re/fixtures/cross_platform_helpers.tsv` (24 rows):
   - Exact bucket breakdown (`2` target-2.0.60-standalone, `1` target-2.0.60-confirmed-inline,
     `16` inferred-still-present-inlined, `5` historical-standalone) with non-empty
     `evidence_grade`, `target_2060_support`, and `target_2060_counter_evidence`.
   - The source locations for retained methods still name the indicated definition and calls.
     This is a line reference check only. It cannot resolve the receiver's Rust type.

Usage:
    .reference/venv/bin/python re/tools/check_evidence_ledgers.py --check
    .reference/venv/bin/python re/tools/check_evidence_ledgers.py --check --fixtures-dir /path/to/fixtures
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
EXPECTED_GTE_ROWS = 132
EXPECTED_GT_ROWS = 13263
EXPECTED_NON_248_REAL_MISSING = frozenset({0x43C3C0, 0x4B9490, 0x4EB2C0})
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
EXPECTED_CPH_COUNTS = {
    "target-2.0.60-standalone": 2,
    "target-2.0.60-confirmed-inline": 1,
    "inferred-still-present-inlined": 16,
    "historical-standalone": 5,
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
    for addr, name in ban_sites.NAMES.items():
        row = gt_by_addr.get(addr, {})
        if (row.get("cls"), row.get("sub"), row.get("name"), row.get("attributed")) != (
            "na:std-mono", "spec-hash", name, "entry"
        ) or "tools/ban_lookup_oracle.py" not in row.get("evid", ""):
            errors.append(f"3-table linkage mismatch: incorrect library identity at {addr:#x}")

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
            errors.append(f"3-table linkage mismatch: incorrect collector identity at {addr:#x}")

    mutations = {addr for addr, row in gt_by_addr.items() if row["layer"] == "L6-mutation"}
    if mutations != set(mutation_sites.NAMES):
        errors.append(f"Unexpected L6-mutation starts: {sorted(hex(a) for a in mutations)}")
    for addr, name in mutation_sites.NAMES.items():
        row = gt_by_addr.get(addr, {})
        kind = ("na:std-mono", "spec-from-iter") if addr == mutation_sites.COLLECT else ("na:other", "drop-glue")
        if ((row.get("cls"), row.get("sub")) != kind or row.get("name") != name
                or row.get("attributed") != "entry" or "tools/function_mutation.py" not in row.get("evid", "")):
            errors.append(f"3-table linkage mismatch: incorrect mutation specialization at {addr:#x}")
    for addr, name in ARG_COLLECTORS.items():
        row = gt_by_addr.get(addr, {})
        if (row.get("name") != name or row.get("layer") != "L6-startup"
                or row.get("cls") != "na:std-mono" or row.get("sub") != "spec-from-iter"
                or "tools/root_arg_collectors.py" not in row.get("evid", "")):
            errors.append(f"3-table linkage mismatch: incorrect startup collector at {addr:#x}")
    for addr, name in argument_helpers.NAMES.items():
        row = gt_by_addr.get(addr, {})
        if (row.get("name") != name or row.get("layer") != "L6-startup"
                or row.get("cls") != "na:other" or row.get("sub") != argument_helpers.subtype(addr)
                or row.get("attributed") != "entry" or "tools/argument_helpers.py" not in row.get("evid", "")):
            errors.append(f"3-table linkage mismatch: incorrect clap helper at {addr:#x}")
    shims = {a for a, r in gt_by_addr.items() if r["layer"] == "L6-level-once"}
    if shims != level_shims.ARCHIVED:
        errors.append(f"Unexpected L6-level-once starts: {sorted(hex(a) for a in shims ^ level_shims.ARCHIVED)}")
    try:
        for addr, expected in level_shims.identities(global_triage_path.parent).items():
            current = gt_by_addr.get(addr, {})
            if any(current.get(k) != v for k, v in expected.items()):
                errors.append(f"3-table linkage mismatch: incorrect level adapter at {addr:#x}")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        errors.append(f"Invalid level adapters: {exc}")

    audit194_expected: Dict[int, Dict[str, str]] = {}
    for group, tsv_name, tool_path, exp_n in AUDIT194_GROUPS:
        tsv_path = global_triage_path.parent / tsv_name
        try:
            _, a_rows = read_tsv_rows(tsv_path)
        except (PrerequisiteError, OSError, ValueError) as exc:
            errors.append(f"3-table linkage mismatch: cannot read {tsv_name}: {exc}")
            continue
        if len(a_rows) != exp_n:
            errors.append(
                f"3-table linkage mismatch: {tsv_name} expected {exp_n} rows, got {len(a_rows)}"
            )
        for lineno, a_row in a_rows:
            key = f"{tsv_name}:{lineno}"
            try:
                addr = parse_hex(a_row["addr"], f"{key} addr")
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if addr in audit194_expected:
                errors.append(f"3-table linkage mismatch: duplicate audit194 addr {addr:#x} in {tsv_name}")
                continue
            if a_row.get("verdict") != "resolved":
                errors.append(f"3-table linkage mismatch: {key} {addr:#x} verdict != 'resolved'")
            if "unresolved_reason" in a_row and a_row["unresolved_reason"] != "-":
                errors.append(
                    f"3-table linkage mismatch: {key} {addr:#x} resolved row has unresolved_reason={a_row['unresolved_reason']!r} != '-'"
                )
            if a_row.get("proposed_cls") not in ("na:std-mono", "na:gdext-glue", "na:other"):
                errors.append(
                    f"3-table linkage mismatch: {key} {addr:#x} invalid proposed_cls={a_row.get('proposed_cls')!r}"
                )
            sub = a_row.get("proposed_sub", "").strip()
            if not sub:
                errors.append(f"3-table linkage mismatch: {key} {addr:#x} empty proposed_sub")
            grade = a_row.get("evidence_grade", "").strip()
            if grade not in ("逐位", "观测"):
                errors.append(
                    f"3-table linkage mismatch: {key} {addr:#x} invalid evidence_grade={grade!r}"
                )
            sym = a_row.get("concrete_symbol", "").strip()
            if not sym or sym in ("-", "—"):
                errors.append(f"3-table linkage mismatch: {key} {addr:#x} empty concrete_symbol")
            row_idx = a_row.get("idx", "").strip()
            owner = a_row.get("owner_or_caller", "").strip()
            if not row_idx or not owner:
                errors.append(f"3-table linkage mismatch: {key} {addr:#x} empty idx or owner_or_caller")
            if idx is not None:
                real_fs = idx.fde_of(addr)
                if real_fs is None:
                    errors.append(f"3-table linkage mismatch: {key} {addr:#x} not inside any ELF FDE")
                else:
                    real_fe = idx.frames[real_fs]
                    if group == "g3":
                        if not (real_fs < addr < real_fe):
                            errors.append(f"3-table linkage mismatch: {key} {addr:#x} g3 split is not FDE-interior")
                    elif addr != real_fs:
                        errors.append(f"3-table linkage mismatch: {key} {addr:#x} != ELF FDE start {real_fs:#x}")
            exp_evid = f"{grade} #{row_idx} {owner}；见 fixtures/{tsv_name} 与 {tool_path}"
            audit194_expected[addr] = {
                "group": group,
                "tsv": tsv_name,
                "cls": a_row["proposed_cls"],
                "sub": sub,
                "name": sym,
                "module": "—",
                "evid": exp_evid,
            }
    if len(audit194_expected) != EXPECTED_AUDIT194_ROWS:
        errors.append(
            f"3-table linkage mismatch: expected {EXPECTED_AUDIT194_ROWS} audit194 rows across 6 TSVs, "
            f"got {len(audit194_expected)}"
        )
    audit194_addrs = set(audit194_expected)
    if audit194_addrs & CONFIRMED_LIBRARY_STARTS:
        errors.append(
            "3-table linkage mismatch: audit194 overlaps prior CONFIRMED_LIBRARY_STARTS: "
            f"{sorted(hex(a) for a in audit194_addrs & CONFIRMED_LIBRARY_STARTS)}"
        )
    if audit194_addrs & EXPECTED_PROMOTED_GAME_FNS:
        errors.append(
            "3-table linkage mismatch: audit194 overlaps promoted game fns: "
            f"{sorted(hex(a) for a in audit194_addrs & EXPECTED_PROMOTED_GAME_FNS)}"
        )
    audit194_gt = {a for a, r in gt_by_addr.items() if r["layer"].startswith("L6-audit194-")}
    if audit194_gt != audit194_addrs:
        errors.append(
            "3-table linkage mismatch: unexpected L6-audit194 starts: "
            f"{sorted(hex(a) for a in audit194_gt ^ audit194_addrs)}"
        )
    for addr, exp in audit194_expected.items():
        gt_row = gt_by_addr.get(addr, {})
        want_attr = "fragment" if exp["sub"].startswith("dup:") else "entry"
        if (
            gt_row.get("cls") != exp["cls"]
            or gt_row.get("sub") != exp["sub"]
            or gt_row.get("layer") != f"L6-audit194-{exp['group']}"
            or gt_row.get("module") != exp["module"]
            or gt_row.get("name") != exp["name"]
            or gt_row.get("attributed") != want_attr
            or gt_row.get("evid") != exp["evid"]
        ):
            errors.append(
                f"3-table linkage mismatch: incorrect audit194 entry at {addr:#x} "
                f"(gt_name={gt_row.get('name')!r}, tsv_name={exp['name']!r})"
            )

    if gt_real_missing & (CONFIRMED_LIBRARY_STARTS | audit194_addrs):
        errors.append("3-table linkage mismatch: library addresses still in real-missing")
    t248_real_missing = gt_real_missing & t248_all
    non_248_real_missing = gt_real_missing - t248_all
    if non_248_real_missing != EXPECTED_NON_248_REAL_MISSING:
        errors.append(
            "3-table linkage mismatch: non-248 real-missing set "
            f"{sorted(hex(a) for a in non_248_real_missing)} != "
            f"expected {sorted(hex(a) for a in EXPECTED_NON_248_REAL_MISSING)}"
        )
    non_game = t248_real_missing | CONFIRMED_LIBRARY_STARTS | audit194_gt
    if t248_non_game != non_game:
        missing_in_gt = sorted(hex(a) for a in t248_non_game - non_game)
        extra_in_gt = sorted(hex(a) for a in non_game - t248_non_game)
        errors.append(
            "3-table linkage mismatch between triage_248_audit non-game (245) and "
            f"global_triage candidates + confirmed library + audit194: "
            f"missing_in_gt={missing_in_gt}, extra_in_gt={extra_in_gt}"
        )

    expected_union = non_game | EXPECTED_PROMOTED_GAME_FNS
    if t248_all != expected_union:
        errors.append(
            "3-table linkage mismatch: triage_248_audit != candidates U libraries U audit194 U "
            f"{{0x4581d0,0x4f8770,0x501d50}} (diff={sorted(hex(a) for a in t248_all ^ expected_union)})"
        )

    no_loc = t248_game | {ban_sites.LOOKUP}
    lookup = gt_by_addr.get(ban_sites.LOOKUP, {})
    if lookup.get("name") != "graphwar_ban_list.rs::GraphwarBanList::is_connection_banned":
        errors.append(f"3-table linkage mismatch: wrong game identity at {ban_sites.LOOKUP:#x}")
    if not no_loc.issubset(gte_addrs):
        errors.append(
            "3-table linkage mismatch: promoted game fns missing from global_triage_entries.tsv: "
            f"{sorted(hex(a) for a in no_loc - gte_addrs)}"
        )

    for addr in sorted(no_loc):
        gt_row = gt_by_addr.get(addr)
        if gt_row is None:
            errors.append(f"3-table linkage: promoted {addr:#x} missing from global_triage.tsv")
        elif (gt_row["cls"], gt_row["sub"], gt_row["layer"]) != (
            "implemented",
            "entry:no-loc",
            "L6-entry",
        ):
            errors.append(
                f"3-table linkage: promoted {addr:#x} has "
                f"({gt_row['cls']}, {gt_row['sub']}, {gt_row['layer']}) in global_triage.tsv, "
                "expected ('implemented', 'entry:no-loc', 'L6-entry')"
            )

    missing_gte = sorted(hex(a) for a in gte_addrs - set(gt_by_addr))
    if missing_gte:
        errors.append(
            f"3-table linkage: global_triage_entries starts absent from global_triage.tsv: {missing_gte}"
        )

    # Validate Task B (121) + Task C (264) = 385 resolved unknown-ledger rows against global_triage.tsv.
    # Layer 1 (cross-table consistency): exact 1-to-1 projection of cls/sub/layer/module/name/attributed/evid
    # plus ELF FDE bounds; Layer 2 (original binary truth) is enforced by each group's binary verifier.
    unknown_bc_expected: Dict[int, Dict[str, str]] = {}
    bc_specs = [
        ("b", group, tsv_name, tool_path, exp_n) for group, tsv_name, tool_path, exp_n in UNKNOWN_B_GROUPS
    ] + [
        ("c", group, tsv_name, tool_path, exp_n) for group, tsv_name, tool_path, exp_n in UNKNOWN_C_GROUPS
    ]
    b_addrs: Set[int] = set()
    c_addrs: Set[int] = set()
    for task, group, tsv_name, tool_path, exp_n in bc_specs:
        tsv_path = global_triage_path.parent / tsv_name
        try:
            _, u_rows = read_tsv_rows(tsv_path)
        except (PrerequisiteError, OSError, ValueError) as exc:
            errors.append(f"3-table linkage mismatch: cannot read {tsv_name}: {exc}")
            continue
        if len(u_rows) != exp_n:
            errors.append(
                f"3-table linkage mismatch: {tsv_name} expected {exp_n} rows, got {len(u_rows)}"
            )
        for lineno, u_row in u_rows:
            key = f"{tsv_name}:{lineno}"
            try:
                addr = parse_hex(u_row["addr"], f"{key} addr")
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if addr in unknown_bc_expected:
                errors.append(f"3-table linkage mismatch: duplicate unknown_bc addr {addr:#x} in {tsv_name}")
                continue
            if u_row.get("verdict") != "resolved":
                errors.append(f"3-table linkage mismatch: {key} {addr:#x} verdict != 'resolved'")
            if "unresolved_reason" in u_row and u_row["unresolved_reason"] != "-":
                errors.append(
                    f"3-table linkage mismatch: {key} {addr:#x} resolved row has unresolved_reason={u_row['unresolved_reason']!r} != '-'"
                )
            cls = (u_row.get("proposed_cls") or u_row.get("cls") or "").strip()
            sub = (u_row.get("proposed_sub") or u_row.get("sub") or "").strip()
            grade = (u_row.get("evidence_grade") or u_row.get("grade") or "").strip()
            if cls not in ("implemented", "na:std-mono", "na:gdext-glue", "na:other"):
                errors.append(f"3-table linkage mismatch: {key} {addr:#x} invalid cls={cls!r}")
            if not sub:
                errors.append(f"3-table linkage mismatch: {key} {addr:#x} empty sub")
            if grade not in ("逐位", "观测"):
                errors.append(f"3-table linkage mismatch: {key} {addr:#x} invalid grade={grade!r}")

            exp_mod = "—"
            if task == "b":
                sym = u_row.get("concrete_symbol", "").strip()
                owner = u_row.get("owner_or_caller", "").strip()
                if not sym or sym in ("-", "—"):
                    errors.append(f"3-table linkage mismatch: {key} {addr:#x} empty concrete_symbol")
                if not owner:
                    errors.append(f"3-table linkage mismatch: {key} {addr:#x} empty owner_or_caller")
                if sub == "closure:recovered":
                    m_mod = re.search(r"src/[a-z0-9_]+\.rs", owner)
                    if m_mod is None:
                        errors.append(
                            f"3-table linkage mismatch: {key} {addr:#x} closure:recovered missing src/<mod>.rs in owner_or_caller"
                        )
                    else:
                        exp_mod = m_mod.group(0)
                exp_name = sym
                exp_evid = f"{grade} {owner}；见 fixtures/{tsv_name} 与 {tool_path}"
                if idx is not None:
                    real_fs = idx.fde_of(addr)
                    if real_fs != addr:
                        errors.append(
                            f"3-table linkage mismatch: {key} {addr:#x} != ELF FDE start {real_fs}"
                        )
                    else:
                        real_fe = idx.frames[real_fs]
                        real_sz = real_fe - real_fs
                        if "fde_start" in u_row:
                            try:
                                fs = parse_hex(u_row["fde_start"], f"{key} fde_start")
                                fe = parse_hex(u_row["fde_end"], f"{key} fde_end")
                                if (fs, fe) != (real_fs, real_fe):
                                    errors.append(
                                        f"3-table linkage mismatch: {key} {addr:#x} FDE {fs:#x}..{fe:#x} != ELF {real_fs:#x}..{real_fe:#x}"
                                    )
                            except ValueError as exc:
                                errors.append(str(exc))
                        if "fde_size" in u_row:
                            try:
                                fsz_raw = u_row["fde_size"].strip()
                                fsz = int(fsz_raw, 16) if fsz_raw.startswith("0x") else int(fsz_raw)
                                if fsz != real_sz:
                                    errors.append(
                                        f"3-table linkage mismatch: {key} {addr:#x} fde_size={fsz:#x} != ELF {real_sz:#x}"
                                    )
                            except ValueError:
                                errors.append(f"3-table linkage mismatch: {key} {addr:#x} invalid fde_size={u_row['fde_size']!r}")
            elif group == "mid":
                pfs = u_row.get("parent_fde_lo", "").strip()
                pfe = u_row.get("parent_fde_hi", "").strip()
                enc_a = u_row.get("enc_insn_addr", "").strip()
                enc_d = u_row.get("enc_delta", "").strip()
                enc_sz = u_row.get("enc_insn_size", "").strip()
                pid = u_row.get("parent_identity", "").strip()
                exp_name = f"mid-insn({pfs}..{pfe}, +{enc_d}@{enc_a})"
                exp_evid = f"{grade} parent={pfs}..{pfe} ({pid})；见 fixtures/{tsv_name} 与 {tool_path}"
                if idx is not None:
                    real_fs = idx.fde_of(addr)
                    if real_fs is None or not (real_fs < addr < idx.frames[real_fs]):
                        errors.append(f"3-table linkage mismatch: {key} {addr:#x} not strictly inside an ELF FDE")
                    else:
                        real_fe = idx.frames[real_fs]
                        try:
                            lo_i = parse_hex(pfs, f"{key} parent_fde_lo")
                            hi_i = parse_hex(pfe, f"{key} parent_fde_hi")
                            ea_i = parse_hex(enc_a, f"{key} enc_insn_addr")
                            ed_i = int(enc_d)
                            esz_i = int(enc_sz)
                            if (lo_i, hi_i) != (real_fs, real_fe):
                                errors.append(
                                    f"3-table linkage mismatch: {key} {addr:#x} parent FDE {lo_i:#x}..{hi_i:#x} != ELF {real_fs:#x}..{real_fe:#x}"
                                )
                            if not (ea_i < addr and ed_i == addr - ea_i and 0 < ed_i < esz_i):
                                errors.append(
                                    f"3-table linkage mismatch: {key} {addr:#x} invalid mid-insn span enc={ea_i:#x}+{ed_i}/{esz_i}"
                                )
                        except ValueError as exc:
                            errors.append(str(exc))
            else:
                sym = u_row.get("concrete_symbol", "").strip()
                pf = u_row.get("parent_fde", "").strip()
                role = u_row.get("cfg_role", "").strip()
                pos_kind = u_row.get("pos_kind", "").strip()
                if not sym or sym in ("-", "—"):
                    errors.append(f"3-table linkage mismatch: {key} {addr:#x} empty concrete_symbol")
                exp_name = sym
                exp_evid = f"{grade} parent={pf} ({role})；见 fixtures/{tsv_name} 与 {tool_path}"
                if idx is not None:
                    real_fs = idx.fde_of(addr)
                    if pos_kind == "no_fde":
                        if real_fs is not None or pf != "-":
                            errors.append(
                                f"3-table linkage mismatch: {key} {addr:#x} no_fde mismatch (real_fs={real_fs}, parent_fde={pf!r})"
                            )
                    else:
                        if real_fs is None or not (real_fs < addr < idx.frames[real_fs]):
                            errors.append(f"3-table linkage mismatch: {key} {addr:#x} not strictly inside an ELF FDE")
                        else:
                            want_pf = f"{real_fs:#x}..{idx.frames[real_fs]:#x}"
                            if pf != want_pf:
                                errors.append(
                                    f"3-table linkage mismatch: {key} {addr:#x} parent_fde={pf!r} != ELF {want_pf!r}"
                                )

            unknown_bc_expected[addr] = {
                "layer": f"L6-unknown-{task}-{group}",
                "tsv": tsv_name,
                "cls": cls,
                "sub": sub,
                "module": exp_mod,
                "name": exp_name,
                "evid": exp_evid,
            }
            if task == "b":
                b_addrs.add(addr)
            else:
                c_addrs.add(addr)

    if len(b_addrs) != EXPECTED_UNKNOWN_B_ROWS:
        errors.append(
            f"3-table linkage mismatch: expected {EXPECTED_UNKNOWN_B_ROWS} unknown_b rows, got {len(b_addrs)}"
        )
    if len(c_addrs) != EXPECTED_UNKNOWN_C_ROWS:
        errors.append(
            f"3-table linkage mismatch: expected {EXPECTED_UNKNOWN_C_ROWS} unknown_c rows, got {len(c_addrs)}"
        )
    bc_addrs = set(unknown_bc_expected)
    if bc_addrs & audit194_addrs:
        errors.append(
            "3-table linkage mismatch: unknown_bc overlaps audit194: "
            f"{sorted(hex(a) for a in bc_addrs & audit194_addrs)}"
        )
    if bc_addrs & t248_all:
        errors.append(
            "3-table linkage mismatch: unknown_bc overlaps triage_248_audit: "
            f"{sorted(hex(a) for a in bc_addrs & t248_all)}"
        )
    unknown_b_gt = {a for a, r in gt_by_addr.items() if r["layer"].startswith("L6-unknown-b-")}
    unknown_c_gt = {a for a, r in gt_by_addr.items() if r["layer"].startswith("L6-unknown-c-")}
    expected_b_gt = b_addrs - V2_TASK_B_SUPERSEDED
    if unknown_b_gt != expected_b_gt:
        errors.append(
            "3-table linkage mismatch: unexpected L6-unknown-b starts: "
            f"{sorted(hex(a) for a in unknown_b_gt ^ expected_b_gt)}"
        )
    if unknown_c_gt != c_addrs:
        errors.append(
            "3-table linkage mismatch: unexpected L6-unknown-c starts: "
            f"{sorted(hex(a) for a in unknown_c_gt ^ c_addrs)}"
        )
    for addr, exp in unknown_bc_expected.items():
        if addr in V2_TASK_B_SUPERSEDED:
            continue
        gt_row = gt_by_addr.get(addr, {})
        if exp["sub"] == "dup:ghidra-split":
            want_attr = "fragment"
        elif exp["sub"] == "closure:recovered":
            want_attr = "closure"
        else:
            want_attr = "entry"
        if (
            gt_row.get("cls") != exp["cls"]
            or gt_row.get("sub") != exp["sub"]
            or gt_row.get("layer") != exp["layer"]
            or gt_row.get("module") != exp["module"]
            or gt_row.get("name") != exp["name"]
            or gt_row.get("attributed") != want_attr
            or gt_row.get("evid") != exp["evid"]
        ):
            errors.append(
                f"3-table linkage mismatch: incorrect unknown_bc entry at {addr:#x} "
                f"(gt_name={gt_row.get('name')!r}, tsv_name={exp['name']!r})"
            )

    v2_stats = _validate_v2_ledgers(
        global_triage_path.parent, gt_by_addr, errors, idx=idx
    )

    return {
        "gt_rows": len(rows),
        "gt_real_missing": len(gt_real_missing),
        "audit194_rows": len(audit194_gt),
        "unknown_b_rows": len(unknown_b_gt),
        "unknown_c_rows": len(unknown_c_gt),
        "v2_in_denom_rows": v2_stats["v2_in_denom_rows"],
        "v2_off_denom_rows": v2_stats["v2_off_denom_rows"],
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


def _validate_v2_ledgers(
    fixtures_dir: Path,
    gt_by_addr: Dict[int, Dict[str, str]],
    errors: List[str],
    idx: Optional[ElfEvidenceIndex] = None,
) -> Dict[str, int]:
    """Validate all 12 Campaign v2 ledgers (8 in-denominator formal layers + 5 off-denom sets)."""
    v2_expected: Dict[int, Dict[str, str]] = {}
    layer_expected_addrs: Dict[str, Set[int]] = collections.defaultdict(set)
    must_stay_unknown: Dict[int, str] = {}
    off_denom_total = 0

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
        layer_expected_addrs[layer].add(addr)

    # 1. v2_task_b_review.tsv (8 rows)
    tsv_name = "v2_task_b_review.tsv"
    _, rows = read_tsv_rows(fixtures_dir / tsv_name)
    if len(rows) != 8:
        errors.append(f"v2 ledger mismatch: {tsv_name} expected 8 rows, got {len(rows)}")
    for lineno, r in rows:
        key = f"{tsv_name}:{lineno}"
        addr = parse_hex(r["addr"], f"{key} addr")
        _check_text_fde_start(key, addr, idx, errors, fde_size_str=r.get("fde_size"))
        cls, sub = r["proposed_cls"].strip(), r["proposed_sub"].strip()
        sym = r["concrete_symbol"].strip()
        grade, tid, verdict = r["evidence_grade"].strip(), r["task_id"].strip(), r["verdict"].strip()
        callers_s = r["linux_callers_and_slots"].strip()
        if sub == "closure:recovered":
            m = re.search(r"graphwarrust::([a-z0-9_]+)::", sym)
            module = f"src/{m.group(1)}.rs" if m else "—"
            attributed = "closure"
        else:
            module, attributed = "—", "entry"
        evid = f"{grade} {tid} ({verdict}) {callers_s}；见 fixtures/{tsv_name} 与 tools/v2_task_b_review.py"
        record_in_denom("L6-v2-task-b", tsv_name, addr, cls, sub, module, sym, attributed, evid)

    # 2. v2_task_c23_parents.tsv (136 rows: 117 in-denom [7 prior L6 + 110 L6-v2-c23] + 19 off-denom)
    tsv_name = "v2_task_c23_parents.tsv"
    _, rows = read_tsv_rows(fixtures_dir / tsv_name)
    if len(rows) != 136:
        errors.append(f"v2 ledger mismatch: {tsv_name} expected 136 rows, got {len(rows)}")
    c23_off = 0
    for lineno, r in rows:
        key = f"{tsv_name}:{lineno}"
        addr = parse_hex(r["addr"], f"{key} addr")
        _check_text_fde_start(
            key, addr, idx, errors, fde_end_str=r.get("fde_end"), fde_size_str=r.get("fde_size")
        )
        if r.get("in_ghidra_13263") == "false":
            c23_off += 1
            if addr in gt_by_addr:
                errors.append(f"v2 off-denom leakage: {key} {addr:#x} present in global_triage.tsv")
            continue
        cls, sub = r["proposed_cls"].strip(), r["proposed_sub"].strip()
        sym = r["concrete_symbol"].strip()
        if addr in V2_C23_PRIOR_L6:
            gt_row = gt_by_addr.get(addr, {})
            if gt_row.get("cls") != cls or gt_row.get("sub") != sub or gt_row.get("layer") != "L6-unknown-b-std":
                errors.append(f"v2 ledger mismatch: {key} {addr:#x} prior L6-unknown-b-std mismatch")
            continue
        grade, subtask, owner = r["evidence_grade"].strip(), r["subtask"].strip(), r["owner_or_caller"].strip()
        evid = f"{grade} {subtask} {owner}；见 fixtures/{tsv_name} 与 tools/v2_task_c23_parents.py"
        record_in_denom("L6-v2-c23", tsv_name, addr, cls, sub, "—", sym, "entry", evid)
    if c23_off != 19:
        errors.append(f"v2 ledger mismatch: {tsv_name} expected 19 off-denom rows, got {c23_off}")
    off_denom_total += c23_off

    # 3. v2_task_d12_calls.tsv (95 rows)
    tsv_name = "v2_task_d12_calls.tsv"
    _, rows = read_tsv_rows(fixtures_dir / tsv_name)
    if len(rows) != 95:
        errors.append(f"v2 ledger mismatch: {tsv_name} expected 95 rows, got {len(rows)}")
    for lineno, r in rows:
        key = f"{tsv_name}:{lineno}"
        addr = parse_hex(r["addr"], f"{key} addr")
        _check_text_fde_start(
            key, addr, idx, errors, fde_end_str=r.get("fde_end"), fde_size_str=r.get("fde_size")
        )
        cls, sub = r["cls"].strip(), r["sub"].strip()
        sym = r["concrete_symbol"].strip()
        grade, part, owner = r["evidence_grade"].strip(), r["partition"].strip(), r["owner_or_caller"].strip()
        module = "—"
        if cls == "real-missing":
            m = re.search(r"graphwarrust::([a-z0-9_]+)::", sym)
            if m:
                module = f"src/{m.group(1)}.rs"
        evid = f"{grade} {part} {owner}；见 fixtures/{tsv_name} 与 tools/v2_task_d12_calls.py"
        record_in_denom("L6-v2-d12", tsv_name, addr, cls, sub, module, sym, "entry", evid)

    # 4. v2_task_d34_calls_lea.tsv (40 rows)
    tsv_name = "v2_task_d34_calls_lea.tsv"
    _, rows = read_tsv_rows(fixtures_dir / tsv_name)
    if len(rows) != 40:
        errors.append(f"v2 ledger mismatch: {tsv_name} expected 40 rows, got {len(rows)}")
    for lineno, r in rows:
        key = f"{tsv_name}:{lineno}"
        addr = parse_hex(r["addr"], f"{key} addr")
        _check_text_fde_start(key, addr, idx, errors, fde_size_str=r.get("fde_size"))
        cls, sub = r["proposed_cls"].strip(), r["proposed_sub"].strip()
        sym = r["concrete_symbol"].strip()
        grade, subtask, owner = r["evidence_grade"].strip(), r["subtask"].strip(), r["owner_or_caller"].strip()
        module = "—"
        if cls == "real-missing":
            m = re.search(r"graphwarrust::([a-z0-9_]+)::", sym)
            if m:
                module = f"src/{m.group(1)}.rs"
        evid = f"{grade} {subtask} {owner}；见 fixtures/{tsv_name} 与 tools/v2_task_d34_calls_lea.py"
        record_in_denom("L6-v2-d34", tsv_name, addr, cls, sub, module, sym, "entry", evid)

    # 5. v2_task_e13_short.tsv (286 rows: 280 resolved + 6 unknown)
    tsv_name = "v2_task_e13_short.tsv"
    _, rows = read_tsv_rows(fixtures_dir / tsv_name)
    if len(rows) != 286:
        errors.append(f"v2 ledger mismatch: {tsv_name} expected 286 rows, got {len(rows)}")
    for lineno, r in rows:
        key = f"{tsv_name}:{lineno}"
        addr = parse_hex(r["addr"], f"{key} addr")
        _check_text_fde_start(key, addr, idx, errors, fde_size_str=r.get("fde_size"))
        if r.get("verdict") != "resolved":
            must_stay_unknown[addr] = key
            continue
        cls, sub = r["proposed_cls"].strip(), r["proposed_sub"].strip()
        sym = r["concrete_symbol"].strip()
        grade, subtask, rbg = r["evidence_grade"].strip(), r["subtask"].strip(), r["raw_byte_group"].strip()
        evid = f"{grade} {subtask} {rbg}；见 fixtures/{tsv_name} 与 tools/v2_task_e13_short.py"
        record_in_denom("L6-v2-e13", tsv_name, addr, cls, sub, "—", sym, "entry", evid)

    # 6. v2_task_e2_short.tsv (273 rows: 265 resolved + 8 unknown)
    tsv_name = "v2_task_e2_short.tsv"
    _, rows = read_tsv_rows(fixtures_dir / tsv_name)
    if len(rows) != 273:
        errors.append(f"v2 ledger mismatch: {tsv_name} expected 273 rows, got {len(rows)}")
    for lineno, r in rows:
        key = f"{tsv_name}:{lineno}"
        addr = parse_hex(r["addr"], f"{key} addr")
        _check_text_fde_start(key, addr, idx, errors, fde_size_str=r.get("fde_size"))
        if r.get("verdict") != "resolved":
            must_stay_unknown[addr] = key
            continue
        cls, sub = r["proposed_cls"].strip(), r["proposed_sub"].strip()
        sym = r["concrete_symbol"].strip()
        grade, rbg = r["evidence_grade"].strip(), r["raw_byte_group"].strip()
        evid = f"{grade} E2 {rbg}；见 fixtures/{tsv_name} 与 tools/v2_task_e2_short.py"
        record_in_denom("L6-v2-e2", tsv_name, addr, cls, sub, "—", sym, "entry", evid)

    # 7. v2_task_g13_preclass.tsv (1,049 rows: 106 resolved + 943 preclass)
    tsv_name = "v2_task_g13_preclass.tsv"
    _, rows = read_tsv_rows(fixtures_dir / tsv_name)
    if len(rows) != 1049:
        errors.append(f"v2 ledger mismatch: {tsv_name} expected 1049 rows, got {len(rows)}")
    for lineno, r in rows:
        key = f"{tsv_name}:{lineno}"
        addr = parse_hex(r["addr"], f"{key} addr")
        _check_text_fde_start(key, addr, idx, errors, fde_size_str=r.get("fde_size"))
        if r.get("verdict") != "resolved":
            must_stay_unknown[addr] = key
            continue
        cls, fam = r["proposed_cls"].strip(), r["preclass_family"].strip()
        sub = V2_G13_FAMILY_SUB.get(fam, "")
        grade, bucket = r["evidence_grade"].strip(), r["bucket"].strip()
        bin_ev = r["binary_evidence"].strip()
        lead_ev = bin_ev.split(";")[0].strip() if bin_ev else fam
        sym = f"{fam} ({lead_ev})"
        evid = f"{grade} {bucket} {fam}；见 fixtures/{tsv_name} 与 tools/v2_task_g13_preclass.py"
        record_in_denom("L6-v2-g13", tsv_name, addr, cls, sub, "—", sym, "entry", evid)

    # 8. v2_task_g46_preclass.tsv (684 rows: 66 resolved + 618 preclass)
    tsv_name = "v2_task_g46_preclass.tsv"
    _, rows = read_tsv_rows(fixtures_dir / tsv_name)
    if len(rows) != 684:
        errors.append(f"v2 ledger mismatch: {tsv_name} expected 684 rows, got {len(rows)}")
    for lineno, r in rows:
        key = f"{tsv_name}:{lineno}"
        addr = parse_hex(r["addr"], f"{key} addr")
        _check_text_fde_start(key, addr, idx, errors, fde_size_str=r.get("fde_size"))
        if r.get("verdict") != "resolved":
            must_stay_unknown[addr] = key
            continue
        cls, fam = r["proposed_cls"].strip(), r["preclass_family"].strip()
        sub = V2_G46_FAMILY_SUB.get(fam, "")
        grade, bucket = r["evidence_grade"].strip(), r["bucket"].strip()
        sym = r["concrete_symbol"].strip()
        evid = f"{grade} {bucket} {fam}；见 fixtures/{tsv_name} 与 tools/v2_task_g46_preclass.py"
        record_in_denom("L6-v2-g46", tsv_name, addr, cls, sub, "—", sym, "entry", evid)

    # Verify exact 1-to-1 match of all L6-v2-* rows in global_triage.tsv
    v2_gt_addrs = {a for a, r in gt_by_addr.items() if r["layer"].startswith("L6-v2-")}
    if v2_gt_addrs != set(v2_expected):
        errors.append(
            "v2 ledger mismatch: unexpected L6-v2-* starts in global_triage.tsv: "
            f"{sorted(hex(a) for a in v2_gt_addrs ^ set(v2_expected))[:10]}"
        )
    for addr, exp in v2_expected.items():
        gt_row = gt_by_addr.get(addr, {})
        if (
            gt_row.get("cls") != exp["cls"]
            or gt_row.get("sub") != exp["sub"]
            or gt_row.get("layer") != exp["layer"]
            or gt_row.get("module") != exp["module"]
            or gt_row.get("name") != exp["name"]
            or gt_row.get("attributed") != exp["attributed"]
            or gt_row.get("evid") != exp["evid"]
        ):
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

    # 9-12. Off-denominator ledgers: ZERO overlap with 13,263 Ghidra starts & real .text FDE starts
    for off_tsv, key_col, exp_n in EXPECTED_V2_OFFDENOM_SPECS:
        _, off_rows = read_tsv_rows(fixtures_dir / off_tsv)
        if len(off_rows) != exp_n:
            errors.append(f"v2 off-denom mismatch: {off_tsv} expected {exp_n} rows, got {len(off_rows)}")
        seen_off: Set[int] = set()
        for lineno, r in off_rows:
            key = f"{off_tsv}:{lineno}"
            addr = parse_hex(r[key_col], f"{key} {key_col}")
            if addr in seen_off:
                errors.append(f"v2 off-denom mismatch: duplicate {addr:#x} in {off_tsv}")
                continue
            seen_off.add(addr)
            if addr in gt_by_addr:
                errors.append(f"v2 off-denom leakage: {key} {addr:#x} present in global_triage.tsv")
            _check_text_fde_start(
                key, addr, idx, errors,
                fde_end_str=r.get("fde_end"), fde_size_str=r.get("fde_size"),
            )
        off_denom_total += len(seen_off)

    return {"v2_in_denom_rows": len(v2_expected), "v2_off_denom_rows": off_denom_total}


def validate_cross_platform_helpers(path: Path, errors: List[str], *, root: Path) -> int:
    headers, rows = read_tsv_rows(path)
    required = {
        "classification",
        "evidence_grade",
        "target_2060_support",
        "target_2060_counter_evidence",
        "rebuild_status",
        "module",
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

    if dict(counts) != EXPECTED_CPH_COUNTS:
        errors.append(
            f"{path.name}: classification counts {dict(counts)} != expected {EXPECTED_CPH_COUNTS}"
        )
    return len(rows)


def validate_ledgers(
    fixtures_dir: Path, idx: ElfEvidenceIndex, *, root: Optional[Path] = None
) -> Tuple[List[str], Dict[str, int]]:
    errors: List[str] = []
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
        fixtures_dir / "cross_platform_helpers.tsv", errors, root=root or default_repo_root()
    )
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
    errors, summary = validate_ledgers(fixtures_dir, idx, root=root)
    print(
        f"Linux SHA-256 {idx.sha256}, {summary['fdes']} FDEs | "
        f"c08={summary['c08_rows']} (prose_locs={summary['c08_prose_locs']}), "
        f"triage_248={summary['t248_rows']}, entries={summary['gte_rows']}, "
        f"global_triage={summary['gt_rows']} (real_missing={summary['gt_real_missing']}, "
        f"audit194={summary['audit194_rows']}, unknown_b={summary['unknown_b_rows']}, "
        f"unknown_c={summary['unknown_c_rows']}, v2_in={summary['v2_in_denom_rows']}, "
        f"v2_off={summary['v2_off_denom_rows']}), "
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
