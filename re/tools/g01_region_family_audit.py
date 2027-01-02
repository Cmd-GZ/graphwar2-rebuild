#!/usr/bin/env python3
"""Audit all 3,385 L5-region (regional-screening-only) Linux .text entries for G01.

Scans every entry directly against the original Linux 2.0.60 libgraphwarrust.so
(disassembly, direct/GOT/vtable/.data edges, .rodata string xrefs, .data/.bss
state accesses, .eh_frame FDE boundaries, and binary panic::Location anchors),
live-verifies cross-platform ELF .symtab crate anchors against the original
Android 2.0.60 and Linux 2.0.50 libraries, and verifies a reproducible
10-family exclusion registry without altering any frozen denominator
(527 / 13,263 / 13,426).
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
import loc_xrefs as lx

LINUX_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
ANDROID_2060_SHA256 = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
LINUX_2050_SHA256 = "6eee7bb855d7fc46f6c9e9bb90bb233100b157e10b27c06c8fb9ba07e510db29"
REGISTRY_PATH = RE_DIR / "fixtures" / "g01_region_families.tsv"

GAME_STR_RE = re.compile(
    rb"(?i)(graphwar|res://|user://|soldier|obstacle|campaign|level_\d|replay|broker|"
    rb"turnmode|functionmode|axismode|timemode|gameinfo|gamestate|playerinfo|"
    rb"godot|gdextension|\.tscn|\.svg|\.mp3|\.wav)"
)

# Verified 16-byte non-null-terminated stdlib .rodata literals adjacent to game strings.
ADJACENT_STD_LITERALS = {
    0x19D040: b"{invalid syntax}",
    0x19C5E0: b"0123456789ABCDEF",
}

# Verified shared read-only stdlib global (std::panicking::GLOBAL_PANIC_COUNT).
ALLOWED_SHARED_GLOBALS = {0x9C3988}

# Expected non-std screened targets directly called by implemented (559) functions.
EXPECTED_IMPL_CALLED_THIRD = {
    0x5A97E0: "std::io::Error::new (called by GraphwarVideoWriter::write_video)",
    0x696570: "tokio/reqwest Arc drop (called by GraphwarCrashReporter::send_pending_report)",
    0x6E1340: "openh264 Encoder init wrapper (called by GraphwarVideoWriter::new)",
    0x74B4F0: "chrono::format 3-byte literal writer (called by GraphwarReplayScreenControl::process)",
    0x74B630: "chrono NaiveDateTime 86400s calendar math (called by GraphwarReplayScreenControl::process)",
    0x750270: "rand ReseedingRng::reseed getrandom(32) (called by FunctionRandomizer)",
    0x750700: "rand THREAD_RNG_KEY TLS accessor (called by FunctionRandomizer)",
    0x750710: "rand ThreadRng Rc<0x170> deallocator (called by 75 game sites)",
    0x7547F0: "regex::Regex::new compiler entry (called by MathFunction::new)",
    0x82FE80: "alloc::raw_vec::RawVec<4B>::grow_one (called by 26 game sites)",
}

FAMILY_SPECS = (
    (
        "F01_http_reqwest_hyper_async",
        "0x5280a0..0x5ab000",
        ((0x5280A0, 0x5AB000),),
        "FDE start in [0x5280a0,0x5ab000) linked by call/GOT/vtable to L1-location/L3/L6 anchors in reqwest/hyper/http/futures/tokio/base64, or strict FDE interior owned by such FDE",
        (("reqwest", "hyper", "tokio"), ("reqwest", "hyper", "tokio"), ()),
        "Inject outgoing edge from 0x540530 to implemented 0x3c2530 or orphan unlinked FDE -> audit rejects",
        "Reopen if any member calls <0x528000, writes game state, loads game/protocol .rodata, or drops linkage to verified HTTP/async anchors",
    ),
    (
        "F02_tls_rustls",
        "0x5ab000..0x618a00",
        ((0x5AB000, 0x618A00),),
        "FDE start in [0x5ab000,0x618a00) linked by call/GOT/vtable to L1-location/L3/L6 anchors in rustls-0.23.12/ipnet/ring, or strict FDE interior owned by such FDE",
        (("rustls",), ("rustls",), ((0x2BD240, "Ed25519SigningKey"),)),
        "Inject external direct call targeting an FDE interior in 0x5ab000..0x618a00 -> audit rejects",
        "Reopen if any member calls <0x528000, gains external entry into an interior split, or references game/protocol literals",
    ),
    (
        "F03_crypto_ring_webpki",
        "0x618a00..0x667990",
        ((0x618A00, 0x667990),),
        "FDE start in [0x618a00,0x667990) linked by call/GOT/vtable to L1-location/L3/L6 anchors in ring-0.17.8/rustls-webpki/spin/untrusted (incl. ring asm 0x661740..0x667990), or strict FDE interior",
        (("ring", "ring_core", "webpki"), ("ring", "ring_core", "webpki"), ()),
        "Shrink upper bound to 0x660000 leaving 0x661740..0x666a80 unlinked -> audit rejects",
        "Reopen if any member calls <0x528000, writes writable game state, or disconnects from ring/webpki anchors",
    ),
    (
        "F04_tokio_hyper_util_url",
        "0x667990..0x6b2200",
        ((0x667990, 0x6B2200),),
        "FDE start in [0x667990,0x6b2200) linked by call/GOT/vtable to L1-location/L3/L6 anchors in tokio/hyper-util/url/idna/tracing-core (or verified F01/F02 non-game vtables), or strict FDE interior",
        (("hyper_util", "tokio", "url"), ("hyper_util", "tokio", "url"), ()),
        "Inject writable .bss store to 0x9c3988 inside a tokio drop/poll routine -> audit rejects",
        "Reopen if any member calls <0x528000, mutates game-shared globals, or exposes a non-std/non-async side effect",
    ),
    (
        "F05_std_sync_tiny_http",
        "0x6b2200..0x6e0b40",
        ((0x6B2200, 0x6E0B40),),
        "FDE start in [0x6b2200,0x6e0b40) linked by call/GOT/vtable to L1-location/L3/L6 anchors in tiny_http-0.12.0/httpdate/http/bytes/ruststd, or strict FDE interior",
        (("tiny_http",), ("tiny_http",), ((0x3DB0E0, "SequentialReaderBuilder"),)),
        "Alter member digest by dropping 0x6e0970/0x6e0990 or shifting boundary to 0x6e0800 -> audit rejects",
        "Reopen if any member calls <0x528000, handles game protocol events directly, or loses tiny_http/std anchor linkage",
    ),
    (
        "F06_openh264_minimp4_video",
        "0x6e0b40..0x73ec00",
        ((0x6E0B40, 0x73EC00),),
        "FDE start in [0x6e0b40,0x73ec00) linked by call/GOT/C++ vtable to L1-location openh264-0.6.1/minimp4 and L6-v3-e-openh264 (439 verified C++/asm anchors)",
        (("WelsEnc", "openh264", "minimp4"), ("WelsEnc", "openh264", "minimp4"), ()),
        "Disconnect 0x6e1800..0x6ef7f0 from 0x6f0000..0x73a3f0 L6-v3-e-openh264 anchors -> 94 entries fail linkage",
        "Reopen if any member calls <0x528000, accesses Godot/game structs outside GraphwarVideoWriter::new->0x6e1340, or fails C++ vtable/call linkage",
    ),
    (
        "F07_flate2_chrono_serde_rand",
        "0x73ec00..0x753ec0",
        ((0x73EC00, 0x753EC0),),
        "FDE start in [0x73ec00,0x753ec0) linked by call/GOT/vtable to L1-location/L3/L6 anchors in flate2/miniz_oxide/chrono/serde_json/rand/rand_chacha",
        (("serde_json", "flate2", "chrono", "rand"), ("serde_json", "flate2", "chrono", "rand"), ()),
        "Add an unaccounted implemented->screened callee in [0x73ec00,0x753ec0) -> audit rejects",
        "Reopen if any member besides verified 0x74b4f0/0x74b630/0x750270/0x750700/0x750710 is called by implemented code or references game types",
    ),
    (
        "F08_regex_automata_syntax_ac",
        "0x753ec0..0x819000",
        ((0x753EC0, 0x819000),),
        "FDE start in [0x753ec0,0x819000) linked by call/GOT/vtable or .data CPUID AtomicPtr dispatch (0x9c1520..0x9c1538) to L1-location/L3/L6 anchors in regex/regex-automata/regex-syntax/aho-corasick/memchr, or strict FDE interior",
        (("regex_automata", "regex_syntax", "aho_corasick", "memchr"), ("regex_automata", "regex_syntax", "aho_corasick", "memchr"), ()),
        "Disable .data CPUID dispatch linkage (0x9c1520..0x9c1538) -> 19 memchr AVX2/SSE2 entries fail same-family linkage",
        "Reopen if any member calls <0x528000, holds game-specific parser semantics beyond regex::Regex::new (0x7547f0), or fails linkage",
    ),
    (
        "F09_neli_local_ip",
        "0x819000..0x830800",
        ((0x819000, 0x830800),),
        "FDE start in [0x819000,0x830800) linked by call/GOT/vtable to L1-location/L3/L6 anchors in neli-0.6.4/log/alloc (incl. 0x82fe80 RawVec<4B>::grow_one)",
        (("local_ip_address",), ("neli", "local_ip_address"), ((0x547390, "local_ip_impl"),)),
        "Mutate 0x82fe80 caller/target allowlist or inject <0x528000 outgoing call -> audit rejects",
        "Reopen if any member calls <0x528000, inspects non-netlink game state, or drops linkage to neli/alloc anchors",
    ),
    (
        "F10_rust_std_core_alloc_unwind",
        "0x528060..0x5280a0;0x8dc500..0x94eb84",
        ((0x528060, 0x5280A0), (0x8DC500, 0x94EB84)),
        "FDE start in [0x8dc500,0x94eb84) linked by call/GOT/vtable to L1-location /rustc/ std/core/alloc, /rust/deps/ addr2line/gimli/rustc-demangle/miniz_oxide, L6-v3-e-ruststd/cppabi, or __rust_alloc thunks (0x528060..0x528090), or strict FDE interior",
        (("std", "core", "alloc", "gimli", "addr2line"), ("std", "core", "alloc", "gimli", "addr2line"), ()),
        "Inject unbounded game string literal (len > 16) at 0x914cc3/0x92de90 -> string-adjacency bound check rejects",
        "Reopen if any string xref reads past the 16-byte std literal boundary, any member calls <0x528000, or any non-std symbol enters [0x8dc500,0x94eb84)",
    ),
)

HEADER = (
    "family_id",
    "addr_range",
    "total_screened",
    "fde_starts_same_fam",
    "fde_starts_cross_fam",
    "fde_interiors_mid",
    "fde_interiors_aligned",
    "unexplained_exceptions",
    "risk_medium",
    "risk_low",
    "verified_anchors_in_band",
    "member_sha256",
    "membership_rule",
    "positive_anchors_linux",
    "cross_platform_anchors",
    "negative_counterexample",
    "falsification_reopen",
)


def req(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def resolve_originals(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit.resolve(strict=True)
    direct = REPO_ROOT / ".reference"
    if direct.is_dir():
        return direct.resolve(strict=True)
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        common = ""
    if common:
        cand = (REPO_ROOT / common).resolve().parent / ".reference"
        if cand.is_dir():
            return cand.resolve(strict=True)
    raise FileNotFoundError("cannot locate .reference directory; pass --originals")


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as fh:
        lines = [line for line in fh if line.strip() and not line.startswith("#")]
    req(bool(lines), f"empty TSV: {path}")
    return list(csv.DictReader(lines, delimiter="\t"))


def family_of_addr(addr: int) -> str:
    for fid, _label, ranges, *_rest in FAMILY_SPECS:
        for lo, hi in ranges:
            if lo <= addr < hi:
                return fid
    if 0x830800 <= addr < 0x887000:
        return "F_clap_audited"
    if 0x887000 <= addr < 0x8DC500:
        return "F_gdext_audited"
    return "F_other"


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


def _verify_adjacent_literal_bound(insns: list[tuple[int, int, str, str]], idx: int, tgt: int) -> bool:
    """Confirm that an adjacent stdlib literal ref strictly accesses bytes within [0..16)."""
    window = insns[idx : min(len(insns), idx + 8)]
    ops_text = [(mn, op) for _, _, mn, op in window]
    if tgt == 0x19D040:
        # Either `mov esi, 0x10` directly or `cmovne rdi, ...; lea rsi, [rax + rax*8]; add rsi, 0x10`.
        has_imm16 = any(mn == "mov" and op == "esi, 0x10" for mn, op in ops_text)
        has_cmov_add16 = (
            any(mn == "cmovne" and op.startswith("rdi, ") for mn, op in ops_text)
            and any(mn == "add" and op == "rsi, 0x10" for mn, op in ops_text)
        )
        return has_imm16 or has_cmov_add16
    if tgt == 0x19C5E0:
        # UpperHex nibble lookup strictly masked with `& 0xf` and shifted by 4.
        has_mask = any(mn == "and" and op.endswith(", 0xf") for mn, op in ops_text)
        has_shr4 = any(mn == "shr" and op.endswith(", 4") for mn, op in ops_text)
        return has_mask and has_shr4
    return False


def _read_elf64_symtab_funcs(path: Path, expected_sha256: str) -> dict[int, list[str]]:
    """Parse defined STT_FUNC symbols from an ELF64 LE binary (.symtab) after SHA-256 check."""
    req(path.is_file(), f"missing cross-platform binary: {path}")
    data = path.read_bytes()
    req(hashlib.sha256(data).hexdigest() == expected_sha256, f"SHA-256 mismatch: {path}")
    req(data[:5] == b"\x7fELF\x02\x01"[:5] and data[4] == 2 and data[5] == 1, f"not ELF64 LE: {path}")
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 58)
    secs = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh_name, sh_type, _flags, _addr, sh_offset, sh_size, sh_link = struct.unpack_from(
            "<IIQQQQI", data, off
        )
        secs.append((sh_name, sh_type, sh_offset, sh_size, sh_link))
    shstr_off = secs[e_shstrndx][2]
    by_name: dict[str, tuple[int, int, int, int]] = {}
    for sh_name, sh_type, sh_offset, sh_size, sh_link in secs:
        end = data.find(b"\x00", shstr_off + sh_name)
        nm = data[shstr_off + sh_name : end].decode("ascii", "replace")
        by_name[nm] = (sh_type, sh_offset, sh_size, sh_link)
    req(".symtab" in by_name, f"missing .symtab in {path}")
    _, st_off, st_sz, st_link = by_name[".symtab"]
    _, str_off, str_sz, _ = secs[st_link][1:5]
    strbuf = data[str_off : str_off + str_sz]
    symbuf = data[st_off : st_off + st_sz]
    funcs: dict[int, list[str]] = collections.defaultdict(list)
    for off in range(0, len(symbuf), 24):
        st_name, st_info, _other, st_shndx, st_val, st_size = struct.unpack_from(
            "<IBBHQQ", symbuf, off
        )
        if (st_info & 0xF) == 2 and st_shndx != 0 and st_size > 0:
            end = strbuf.find(b"\x00", st_name)
            funcs[st_val].append(strbuf[st_name:end].decode("utf-8", "replace"))
    return funcs


def _count_crate_funcs(funcs: dict[int, list[str]], kw: str) -> int:
    if kw == "ring_core":
        return sum(1 for names in funcs.values() for n in names if n.startswith("ring_core_"))
    pat_seg = re.compile(rf"(?:^|[^0-9]){len(kw)}{re.escape(kw)}(?:[^A-Za-z_]|$)")
    pat_gen = re.compile(rf"(?:^|[^A-Za-z0-9_]){re.escape(kw)}\.\.")
    total = 0
    for names in funcs.values():
        for n in names:
            if (f"{len(kw)}{kw}" in n and pat_seg.search(n)) or (
                f"{kw}.." in n and pat_gen.search(n)
            ):
                total += 1
    return total


def _build_cross_platform_anchors(ref_dir: Path) -> tuple[dict[str, str], bool]:
    android_funcs = _read_elf64_symtab_funcs(
        ref_dir / "steam" / "android-2.0.60" / "libgraphwarrust.so",
        ANDROID_2060_SHA256,
    )
    linux50_funcs = _read_elf64_symtab_funcs(
        ref_dir / "steam" / "history" / "3066841" / "4723880696326450501" / "libgraphwarrust.so",
        LINUX_2050_SHA256,
    )
    out: dict[str, str] = {}
    all_ok = True
    for fid, _label, _ranges, _rule, (and_kws, l50_kws, l50_examples), _neg, _reopen in FAMILY_SPECS:
        and_parts = []
        for kw in and_kws:
            cnt = _count_crate_funcs(android_funcs, kw)
            if cnt <= 0:
                all_ok = False
            and_parts.append(f"{kw} {cnt}")
        l50_parts = []
        for kw in l50_kws:
            cnt = _count_crate_funcs(linux50_funcs, kw)
            if cnt <= 0:
                all_ok = False
            l50_parts.append(f"{kw} {cnt}")
        ex_parts = []
        for va, needle in l50_examples:
            names = linux50_funcs.get(va, [])
            if not any(needle in n for n in names):
                all_ok = False
            ex_parts.append(f"{hex(va)} {needle}")
        l50_txt = ", ".join(l50_parts) + (f"; e.g. {', '.join(ex_parts)}" if ex_parts else "")
        and_txt = ", ".join(and_parts)
        if fid == "F09_neli_local_ip":
            out[fid] = (
                f"Linux 2.0.50 .symtab STT_FUNC ({l50_txt}); "
                f"Android 2.0.60 .symtab STT_FUNC (unix getifaddrs: {and_txt})"
            )
        else:
            out[fid] = (
                f"Android 2.0.60 .symtab STT_FUNC ({and_txt}); "
                f"Linux 2.0.50 .symtab STT_FUNC ({l50_txt})"
            )
    return out, all_ok


def scan_binary(ref_dir: Path) -> dict:
    so_path = ref_dir / "game" / "libgraphwarrust.so"
    req(so_path.is_file(), f"missing Linux original: {so_path}")
    ctx = Ctx(str(so_path))
    req(hashlib.sha256(ctx.elf.data).hexdigest() == LINUX_SHA256, "Linux SHA-256 mismatch")

    gt_rows = read_tsv(RE_DIR / "fixtures" / "global_triage.tsv")
    tc_rows = read_tsv(RE_DIR / "fixtures" / "teamwork_coverage.tsv")
    req(len(gt_rows) == 13263, f"expected 13263 global_triage rows, got {len(gt_rows)}")
    req(len(tc_rows) == 6099, f"expected 6099 teamwork_coverage rows, got {len(tc_rows)}")

    gt = {int(r["addr"], 16): r for r in gt_rows}
    tc = {int(r["addr"], 16): r for r in tc_rows}
    req(len(gt) == 13263 and len(tc) == 6099, "duplicate address in ledger")

    impl_addrs = {a for a, r in gt.items() if r["cls"] == "implemented"}
    req(len(impl_addrs) == 559, f"expected 559 implemented entries, got {len(impl_addrs)}")

    weak_addrs = {a for a, r in gt.items() if r["layer"] in ("L4-prop", "L5-region")}
    req(weak_addrs <= tc.keys(), "weak entries missing from teamwork_coverage.tsv")
    screened = sorted(
        a for a in weak_addrs if tc[a]["audit_verdict"] == "unverified-screened"
    )
    screened_set = set(screened)
    req(len(screened) == 3385, f"expected 3385 screened entries, got {len(screened)}")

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

    # Positive GOT scanner control (AGENTS.md §4).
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

    rel_text_sorted = sorted(
        (slot, tgt) for slot, tgt in ctx.rel.items() if tx_lo <= tgt < tx_hi
    )
    rel_slots_list = [s for s, _ in rel_text_sorted]
    rel_targets_set = set(ctx.rel.values())

    # Classify FDE interiors among the 3,385 screened entries.
    interiors_mid: dict[int, int] = {}
    interiors_aligned: dict[int, int] = {}
    for a in screened:
        if a in fde_map:
            continue
        ext = ctx.fde_extent(a)
        req(ext is not None, f"screened entry {hex(a)} has no FDE")
        lo, hi = ext
        raw = ctx.read(lo, hi - lo)
        ins = list(cs_lite.disasm_lite(raw, lo))
        hit = [x for x in ins if x[0] <= a < x[0] + x[1]]
        req(len(hit) == 1, f"failed interior decode for {hex(a)}")
        pc = hit[0][0]
        if a == pc:
            interiors_aligned[a] = lo
        else:
            interiors_mid[a] = lo

    interior_set = set(interiors_mid) | set(interiors_aligned)
    interior_reloc_hits = sorted(a for a in interior_set if a in rel_targets_set)
    interior_ext_branch_hits: list[tuple[int, int, str, int]] = []

    out_g: dict[int, set[int]] = collections.defaultdict(set)
    in_g: dict[int, set[int]] = collections.defaultdict(set)
    dr_heads: set[int] = set()
    fde_dr_refs: dict[int, set[int]] = collections.defaultdict(set)
    fde_data_refs: dict[int, set[int]] = collections.defaultdict(set)

    out_to_game: list[tuple[int, int]] = []
    out_to_low: list[tuple[int, int]] = []
    in_from_impl: dict[int, set[int]] = collections.defaultdict(set)
    game_globals: set[int] = set()
    screened_global_reads: list[tuple[int, int]] = []
    screened_global_writes: list[tuple[int, int]] = []
    adjacent_literal_sites: list[tuple[int, int, bool]] = []
    unbounded_game_strings: list[tuple[int, int, bytes]] = []

    screened_fdes = {a for a in screened if a in fde_map}

    for p, (lo, hi) in fde_map.items():
        is_game = (p in impl_addrs) or (p < 0x528000)
        is_scr = p in screened_fdes
        raw = ctx.read(lo, hi - lo)
        insns = list(cs_lite.disasm_lite(raw, lo))
        for idx, (pc, sz, mn, op) in enumerate(insns):
            if (mn == "call" or mn.startswith("j")) and op.startswith("0x"):
                tgt = int(op, 16)
                if tx_lo <= tgt < tx_hi and not (lo <= tgt < hi):
                    if tgt in interior_set:
                        interior_ext_branch_hits.append((p, pc, mn, tgt))
                    if is_scr:
                        if tgt in impl_addrs:
                            out_to_game.append((p, tgt))
                        elif tgt < 0x528000:
                            out_to_low.append((p, tgt))
                    if p in impl_addrs and tgt in screened_set:
                        in_from_impl[tgt].add(p)
                    if p >= 0x528000 and tgt >= 0x528000:
                        t_lo = ctx.owner(tgt)
                        if t_lo and t_lo >= 0x528000 and t_lo != p:
                            out_g[p].add(t_lo)
                            in_g[t_lo].add(p)
            elif "rip" in op:
                [ins] = cs_det.disasm(raw[pc - lo : pc - lo + sz], pc)
                for op_idx, v in enumerate(ins.operands):
                    if v.type != X86_OP_MEM or v.mem.base != X86_REG_RIP:
                        continue
                    slot = pc + sz + v.mem.disp
                    cand = ctx.rel.get(slot, slot)
                    if tx_lo <= cand < tx_hi and not (lo <= cand < hi):
                        if cand in interior_set:
                            interior_ext_branch_hits.append((p, pc, mn, cand))
                        if is_scr:
                            if cand in impl_addrs:
                                out_to_game.append((p, cand))
                            elif cand < 0x528000:
                                out_to_low.append((p, cand))
                        if p in impl_addrs and cand in screened_set:
                            in_from_impl[cand].add(p)
                        if p >= 0x528000 and cand >= 0x528000:
                            t_lo = ctx.owner(cand)
                            if t_lo and t_lo >= 0x528000 and t_lo != p:
                                out_g[p].add(t_lo)
                                in_g[t_lo].add(p)
                    else:
                        if p >= 0x528000:
                            if dr_lo <= slot < dr_hi:
                                dr_heads.add(slot)
                                fde_dr_refs[p].add(slot)
                            if da_lo <= slot < da_hi:
                                fde_data_refs[p].add(slot)
                            if da_lo <= cand < da_hi:
                                fde_data_refs[p].add(cand)
                        if is_game and (da_lo <= cand < da_hi or bs_lo <= cand < bs_hi):
                            game_globals.add(cand)
                        if is_scr:
                            if da_lo <= cand < da_hi or bs_lo <= cand < bs_hi:
                                is_write = (op_idx == 0 and mn not in ("lea", "cmp", "test")) or mn in (
                                    "xchg",
                                    "lock xchg",
                                )
                                if is_write:
                                    screened_global_writes.append((p, cand))
                                else:
                                    screened_global_reads.append((p, cand))
                            if ro_lo <= cand < ro_hi:
                                text = _extract_ascii(ctx, cand, ro_lo, ro_hi)
                                if len(text) >= 4 and GAME_STR_RE.search(text):
                                    if cand in ADJACENT_STD_LITERALS:
                                        lit = ADJACENT_STD_LITERALS[cand]
                                        req(ctx.read(cand, len(lit)) == lit, f"literal changed at {hex(cand)}")
                                        bounded = _verify_adjacent_literal_bound(insns, idx, cand)
                                        adjacent_literal_sites.append((p, cand, bounded))
                                        if not bounded:
                                            unbounded_game_strings.append((p, cand, text[:80]))
                                    else:
                                        unbounded_game_strings.append((p, cand, text[:80]))

    shared_reads = [(p, g) for p, g in screened_global_reads if g in game_globals]
    shared_writes = [(p, g) for p, g in screened_global_writes if g in game_globals]

    # Link .data function-pointer dispatch slots (including GOT-indirect memchr CPUID slots).
    data_edges: dict[int, set[int]] = collections.defaultdict(set)
    for p, dslots in fde_data_refs.items():
        for ds in dslots:
            tgt = ctx.rel.get(ds)
            if tgt and tx_lo <= tgt < tx_hi and tgt >= 0x528000:
                t_lo = ctx.owner(tgt)
                if t_lo and t_lo >= 0x528000 and t_lo != p:
                    data_edges[p].add(t_lo)
                    data_edges[t_lo].add(p)

    # Link .data.rel.ro vtables/tables loaded by code to every .text relocation inside that table.
    dr_heads_sorted = sorted(dr_heads)
    vtable_edges: dict[int, set[int]] = collections.defaultdict(set)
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
                tgt = rel_text_sorted[k][1]
                t_lo = ctx.owner(tgt)
                if t_lo and t_lo >= 0x528000 and t_lo != p:
                    vtable_edges[p].add(t_lo)
                    vtable_edges[t_lo].add(p)

    # Co-membership edges for slots within 0x40 bytes inside the same .data.rel.ro vtable.
    for i, (s1, t1) in enumerate(rel_text_sorted):
        o1 = ctx.owner(t1)
        if not o1 or o1 < 0x528000:
            continue
        for j in range(i + 1, len(rel_text_sorted)):
            s2, t2 = rel_text_sorted[j]
            if s2 - s1 > 0x40:
                break
            o2 = ctx.owner(t2)
            if o2 and o2 >= 0x528000 and o2 != o1:
                vtable_edges[o1].add(o2)
                vtable_edges[o2].add(o1)

    # Verified non-game binary anchors (>= 0x528000): L1-location, L3-str, L6-*, allocator thunks.
    anchors: set[int] = set()
    for p in fde_map:
        if p < 0x528000:
            continue
        r = gt.get(p)
        if (
            p in fde_locs
            or (0x528060 <= p < 0x5280A0)
            or (r is not None and (r["layer"] in ("L1-location", "L3-str") or r["layer"].startswith("L6-")))
        ):
            anchors.add(p)

    # Same-family BFS from verified anchors.
    same_fam_linked: set[int] = set()
    for fid, *_ in FAMILY_SPECS:
        seeds = [p for p in anchors if family_of_addr(p) == fid]
        q = collections.deque(seeds)
        seen = set(seeds)
        while q:
            u = q.popleft()
            for v in out_g[u] | in_g[u] | vtable_edges[u] | data_edges[u]:
                if v not in seen and family_of_addr(v) == fid:
                    seen.add(v)
                    q.append(v)
        same_fam_linked.update(seen)

    # Non-game cross-family BFS for entries bridging adjacent non-game crates (e.g. tokio<->reqwest).
    q_all = collections.deque(anchors)
    all_non_game_linked = set(anchors)
    while q_all:
        u = q_all.popleft()
        for v in out_g[u] | in_g[u] | vtable_edges[u] | data_edges[u]:
            if v not in all_non_game_linked and v >= 0x528000:
                all_non_game_linked.add(v)
                q_all.append(v)

    # Summarize positive binary L1-location anchors per family.
    pos_anchors_by_fam: dict[str, str] = {}
    for fid, *_ in FAMILY_SPECS:
        seen_cr: set[str] = set()
        picks: list[str] = []
        for owner in sorted(fde_locs):
            if family_of_addr(owner) != fid:
                continue
            path, line, _col = fde_locs[owner][0]
            if ".cargo/registry/src/" in path:
                short = path.split(".cargo/registry/src/", 1)[1].split("/", 1)[1]
                cr = short.split("/", 1)[0]
            elif ".cargo/git/checkouts/" in path:
                short = path.split(".cargo/git/checkouts/", 1)[1]
                cr = short.split("/", 1)[0]
            elif "/library/" in path:
                short = "rustc/" + path.split("/library/", 1)[1]
                cr = "rustc/" + path.split("/library/", 1)[1].split("/", 1)[0]
            elif path.startswith("/rust/deps/"):
                short = path.removeprefix("/rust/deps/")
                cr = short.split("/", 1)[0]
            else:
                short = path.lstrip("/")
                cr = short.split("/", 1)[0]
            if cr not in seen_cr:
                seen_cr.add(cr)
                picks.append(f"{hex(owner)}@{short}:{line}")
            if len(picks) >= 3:
                break
        if fid == "F06_openh264_minimp4_video":
            picks.append("L6-v3-e-openh264(439)")
        if fid == "F10_rust_std_core_alloc_unwind":
            picks.append("0x528060..0x528090(__rust_alloc)")
        pos_anchors_by_fam[fid] = "; ".join(picks)

    # Partition all 3,385 screened entries into F01..F10.
    by_fam: dict[str, list[int]] = collections.defaultdict(list)
    unassigned: list[int] = []
    for a in screened:
        fid = family_of_addr(a)
        if fid.startswith("F") and fid[1:3].isdigit():
            by_fam[fid].append(a)
        else:
            unassigned.append(a)

    xplat_by_fam, xplat_anchors_ok = _build_cross_platform_anchors(ref_dir)

    family_rows: list[dict[str, str]] = []
    unlinked_fdes: list[tuple[str, int]] = []
    interior_bad_parent: list[tuple[int, int]] = []

    for (
        fid,
        addr_range,
        _ranges,
        rule,
        _xplat_spec,
        neg_example,
        reopen,
    ) in FAMILY_SPECS:
        members = sorted(by_fam[fid])
        n_same = 0
        n_cross = 0
        n_mid = 0
        n_aligned = 0
        n_unlinked = 0
        for a in members:
            if a in interiors_mid:
                n_mid += 1
                if family_of_addr(interiors_mid[a]) != fid:
                    interior_bad_parent.append((a, interiors_mid[a]))
            elif a in interiors_aligned:
                n_aligned += 1
                if family_of_addr(interiors_aligned[a]) != fid:
                    interior_bad_parent.append((a, interiors_aligned[a]))
            elif a in same_fam_linked:
                n_same += 1
            elif a in all_non_game_linked:
                n_cross += 1
            else:
                n_unlinked += 1
                unlinked_fdes.append((fid, a))

        n_med = sum(1 for a in members if tc[a]["risk_tier"] == "medium")
        n_low = sum(1 for a in members if tc[a]["risk_tier"] == "low")
        n_band_anchors = sum(1 for p in anchors if family_of_addr(p) == fid)
        digest = hashlib.sha256(
            "".join(f"{hex(a)}\n" for a in members).encode("utf-8")
        ).hexdigest()
        family_rows.append(
            {
                "family_id": fid,
                "addr_range": addr_range,
                "total_screened": str(len(members)),
                "fde_starts_same_fam": str(n_same),
                "fde_starts_cross_fam": str(n_cross),
                "fde_interiors_mid": str(n_mid),
                "fde_interiors_aligned": str(n_aligned),
                "unexplained_exceptions": str(n_unlinked),
                "risk_medium": str(n_med),
                "risk_low": str(n_low),
                "verified_anchors_in_band": str(n_band_anchors),
                "member_sha256": digest,
                "membership_rule": rule,
                "positive_anchors_linux": pos_anchors_by_fam[fid],
                "cross_platform_anchors": xplat_by_fam[fid],
                "negative_counterexample": neg_example,
                "falsification_reopen": reopen,
            }
        )

    return {
        "got_control_ok": got_control_ok,
        "xplat_anchors_ok": xplat_anchors_ok,
        "screened_count": len(screened),
        "screened_medium": sum(1 for a in screened if tc[a]["risk_tier"] == "medium"),
        "screened_low": sum(1 for a in screened if tc[a]["risk_tier"] == "low"),
        "unassigned": unassigned,
        "out_to_game": out_to_game,
        "out_to_low": out_to_low,
        "in_from_impl": {k: sorted(v) for k, v in sorted(in_from_impl.items())},
        "shared_reads": shared_reads,
        "shared_writes": shared_writes,
        "adjacent_literal_sites": adjacent_literal_sites,
        "unbounded_game_strings": unbounded_game_strings,
        "interiors_mid_count": len(interiors_mid),
        "interiors_aligned_count": len(interiors_aligned),
        "interior_reloc_hits": interior_reloc_hits,
        "interior_ext_branch_hits": interior_ext_branch_hits,
        "interior_bad_parent": interior_bad_parent,
        "unlinked_fdes": unlinked_fdes,
        "family_rows": family_rows,
        "gt": gt,
    }


def verify_audit(result: dict) -> None:
    req(result["got_control_ok"], "positive GOT control 0x3c30c1 -> 0x9bac98 -> 0x3c2530 failed")
    req(result["xplat_anchors_ok"], "cross-platform Android 2.0.60 / Linux 2.0.50 .symtab anchor check failed")
    req(result["screened_count"] == 3385, f"screened count != 3385: {result['screened_count']}")
    req(
        result["screened_medium"] == 1188 and result["screened_low"] == 2197,
        f"unexpected risk split: med={result['screened_medium']} low={result['screened_low']}",
    )
    req(not result["unassigned"], f"unassigned screened entries: {result['unassigned'][:5]}")
    req(not result["out_to_game"], f"screened->implemented edge found: {result['out_to_game'][:5]}")
    req(not result["out_to_low"], f"screened-><0x528000 edge found: {result['out_to_low'][:5]}")
    req(not result["shared_writes"], f"screened writes shared global: {result['shared_writes'][:5]}")

    shared_read_globals = {g for _, g in result["shared_reads"]}
    req(
        shared_read_globals == ALLOWED_SHARED_GLOBALS and len(result["shared_reads"]) == 30,
        f"unexpected shared global reads: {shared_read_globals} ({len(result['shared_reads'])})",
    )
    req(
        not result["unbounded_game_strings"],
        f"unbounded game/protocol string ref: {result['unbounded_game_strings'][:5]}",
    )
    req(
        len(result["adjacent_literal_sites"]) == 19
        and all(bounded for _, _, bounded in result["adjacent_literal_sites"]),
        f"expected 19 bounded adjacent literal refs across 18 functions, got {len(result['adjacent_literal_sites'])}",
    )

    # Check all implemented -> screened callees against verified third-party / ruststd sets.
    in_impl = result["in_from_impl"]
    third_called = {a for a in in_impl if a < 0x8DC500}
    std_called = {a for a in in_impl if a >= 0x8DC500}
    req(
        third_called == set(EXPECTED_IMPL_CALLED_THIRD),
        f"unexpected implemented->third-party screened targets: {sorted(hex(x) for x in third_called ^ set(EXPECTED_IMPL_CALLED_THIRD))}",
    )
    req(
        len(std_called) == 67 and all(result["gt"][a]["sub"] == "region:std" for a in std_called),
        f"unexpected implemented->std screened targets: count={len(std_called)}",
    )

    # FDE interiors must have 0 external entry edges and same-family parent FDEs.
    req(
        result["interiors_mid_count"] == 238 and result["interiors_aligned_count"] == 53,
        f"unexpected FDE interior split: mid={result['interiors_mid_count']} aligned={result['interiors_aligned_count']}",
    )
    req(not result["interior_reloc_hits"], f"relocation to FDE interior: {result['interior_reloc_hits'][:5]}")
    req(not result["interior_ext_branch_hits"], f"external call/jump to FDE interior: {result['interior_ext_branch_hits'][:5]}")
    req(not result["interior_bad_parent"], f"FDE interior crosses family: {result['interior_bad_parent'][:5]}")
    req(not result["unlinked_fdes"], f"unlinked screened FDE starts: {result['unlinked_fdes'][:5]}")

    rows = result["family_rows"]
    req(len(rows) == 10, f"expected 10 families, got {len(rows)}")
    total = sum(int(r["total_screened"]) for r in rows)
    req(total == 3385, f"family total != 3385: {total}")
    for r in rows:
        parts = (
            int(r["fde_starts_same_fam"])
            + int(r["fde_starts_cross_fam"])
            + int(r["fde_interiors_mid"])
            + int(r["fde_interiors_aligned"])
            + int(r["unexplained_exceptions"])
        )
        req(parts == int(r["total_screened"]), f"row sum mismatch for {r['family_id']}")
        req(int(r["unexplained_exceptions"]) == 0, f"unexplained exceptions in {r['family_id']}")
        req(int(r["verified_anchors_in_band"]) > 0, f"no verified anchors in {r['family_id']}")
        req(bool(r["positive_anchors_linux"].strip()), f"empty positive anchors in {r['family_id']}")
        req(bool(r["negative_counterexample"].strip()), f"empty negative example in {r['family_id']}")
        req(bool(r["falsification_reopen"].strip()), f"empty reopen criteria in {r['family_id']}")


def render_registry(rows: list[dict[str, str]]) -> str:
    comments = [
        "# g01_region_families.tsv -- Reproducible G01 exclusion family registry for all 3,385 L5-region (regional-screening-only) Linux .text entries",
        "# Generated by: re/tools/g01_region_family_audit.py --write",
        "# Verified by:  re/tools/g01_region_family_audit.py --check --negative",
        "# Frozen denominators untouched: 527 hard-Location / 13,263 Linux .text / 13,426 .text FDEs / 3,385 unverified-screened (1,188 medium + 2,197 low).",
    ]
    lines = [*comments, "\t".join(HEADER)]
    for r in rows:
        lines.append("\t".join(r[col] for col in HEADER))
    return "\n".join(lines) + "\n"


def verify_registry_bytes(expected_text: str, actual_text: str) -> None:
    req(actual_text == expected_text, "g01_region_families.tsv does not match binary audit output")


def run_negative_controls(result: dict, expected_tsv: str) -> int:
    def expect_fail(label: str, fn) -> None:
        try:
            fn()
        except ValueError:
            return
        raise RuntimeError(f"negative control {label} unexpectedly passed")

    # N1: Missing positive GOT control
    m1 = dict(result, got_control_ok=False)
    expect_fail("N1_missing_got_control", lambda: verify_audit(m1))

    # N2: Outgoing edge to implemented game function
    m2 = dict(result, out_to_game=[(0x540530, 0x3C2530)])
    expect_fail("N2_outgoing_game_edge", lambda: verify_audit(m2))

    # N3: Writable store to shared global 0x9c3988
    m3 = dict(result, shared_writes=[(0x54FC90, 0x9C3988)])
    expect_fail("N3_shared_global_write", lambda: verify_audit(m3))

    # N4: Unbounded game/protocol string reference
    m4 = dict(result, unbounded_game_strings=[(0x914CC3, 0x19D040, b"res://scenes/main.tscn")])
    expect_fail("N4_unbounded_game_string", lambda: verify_audit(m4))

    # N5: External direct call into one of the 291 FDE interiors
    m5 = dict(result, interior_ext_branch_hits=[(0x548300, 0x548310, "call", 0x548314)])
    expect_fail("N5_external_call_to_interior", lambda: verify_audit(m5))

    # N6: Unlinked orphan FDE start
    m6 = dict(result, unlinked_fdes=[("F06_openh264_minimp4_video", 0x6E17B0)])
    expect_fail("N6_unlinked_orphan_fde", lambda: verify_audit(m6))

    # N7: Tampered registry digest / member count
    bad_tsv = expected_tsv.replace("F01_http_reqwest_hyper_async\t0x5280a0..0x5ab000\t519", "F01_http_reqwest_hyper_async\t0x5280a0..0x5ab000\t518", 1)
    req(bad_tsv != expected_tsv, "N7 mutation had no effect")
    expect_fail("N7_tampered_registry", lambda: verify_registry_bytes(expected_tsv, bad_tsv))

    # N8: Failed cross-platform Android 2.0.60 / Linux 2.0.50 .symtab anchor check
    m8 = dict(result, xplat_anchors_ok=False)
    expect_fail("N8_missing_xplat_anchor", lambda: verify_audit(m8))

    return 8


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="verify binary audit and registry TSV")
    mode.add_argument("--write", action="store_true", help="write registry TSV after binary audit")
    parser.add_argument("--negative", action="store_true", help="run 8 synthetic negative controls")
    parser.add_argument("--originals", type=Path, default=None, help="path to .reference directory")
    args = parser.parse_args(argv)

    ref_dir = resolve_originals(args.originals)
    result = scan_binary(ref_dir)
    verify_audit(result)
    rendered = render_registry(result["family_rows"])

    if args.write:
        REGISTRY_PATH.write_text(rendered, encoding="utf-8")
    else:
        req(REGISTRY_PATH.is_file(), f"missing registry file: {REGISTRY_PATH}")
        verify_registry_bytes(rendered, REGISTRY_PATH.read_text(encoding="utf-8"))

    neg_n = 0
    if args.negative:
        neg_n = run_negative_controls(result, rendered)

    same_tot = sum(int(r["fde_starts_same_fam"]) for r in result["family_rows"])
    cross_tot = sum(int(r["fde_starts_cross_fam"]) for r in result["family_rows"])
    print(
        f"PASS G01 region family audit: 3385 screened (1188 medium, 2197 low) -> "
        f"10 families ({same_tot} same-family + {cross_tot} cross-family FDE starts, "
        f"{result['interiors_mid_count']} mid-insn + {result['interiors_aligned_count']} aligned interiors, "
        f"0 unexplained, 0 outgoing->game, 0 global writes, 0 unbounded game strings, "
        f"{len(result['in_from_impl'])} impl->screened callees verified)"
    )
    if args.negative:
        print(f"PASS {neg_n} negative tamper controls rejected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
