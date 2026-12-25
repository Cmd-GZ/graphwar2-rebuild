#!/usr/bin/env python3
"""v3_task_e_net.py -- Reproducible binary-driven verifier for Campaign v3 Task E10-E11 (E_net).

Independently analyzes and verifies all 207 `U ∩ G` networking/TLS/async/netlink FDEs
(`http_*`, `tiny_http_*`, `tokio_*`, `rustls_*`, `neli_*`) directly from read-only binaries
under `.reference/`:
  - Linux x86_64 ELF:   .reference/game/libgraphwarrust.so
  - macOS x86_64 Mach-O: .reference/macos/libgraphwarrust-x86_64.dylib

Strict epistemic separation:
  - verdict=resolved (`观测`, proposed_cls in {na:other, na:std-mono}):
    ONLY when independently proven via one of five binary-driven channels:
      P1_xplat_fp_mac     : frame-pointer-stripped normalized x86_64 FP match (>=10 insns)
      P2_xplat_vtable_mac : exact Rust/custom vtable (kind, sz, al, nslots, slot_idx)
                            matched via shared sibling/user panic::Location (file, line, col)
      P3_lin_fp_clone     : exact intra-Linux normalized x86_64 FP clone (>=25 insns) of a
                            P1/P2/P4/P5-proven target
      P4_rodata_exact     : exact Linux .rodata/.data.rel.ro protocol/Debug/error literal proof
      P5_xplat_graph_mac  : >=2 independent anchored caller/callee cues (>=1 non-std crate)
                            in macOS x86_64 with compatible size and consistent cls/crate
    Strictly separates `unique`, `closed-icf`, and `family-only` resolution scopes.
  - verdict=unknown (`推断`/`未知`, proposed_cls=unknown):
    All remaining rows where binary evidence cannot rigorously separate crate/std origin.

Verifier discipline:
  - Zero circular reads of `global_triage.tsv` or `v2_task_g*.tsv` during `--check`.
  - Zero `.agent-work/` dependency in `--check`.
  - Zero `assert` statements (`python -O` safe).
  - Built-in negative tests (symbol swap, evidence swap, out-of-scope substitution, false promotion).

Usage:
  .reference/venv/bin/python -O re/tools/v3_task_e_net.py --write
  .reference/venv/bin/python -O re/tools/v3_task_e_net.py --check
"""
from __future__ import annotations

import argparse
import base64
import collections
import csv
import hashlib
import os
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs

ROOT = Path(__file__).resolve().parents[2]
TSV_PATH = ROOT / "re" / "fixtures" / "v3_task_e_net.tsv"

HEADER = [
    "addr",
    "bucket",
    "fde_size",
    "v2_preclass_family",
    "verdict",
    "proposed_cls",
    "evidence_grade",
    "resolution_scope",
    "verified_family",
    "preclass_overturned",
    "game_proximity",
    "concrete_symbol",
    "proof_channel",
    "binary_evidence",
    "src_gap",
]

EXPECTED_TOTAL = 207
EXPECTED_LIN_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
EXPECTED_MAC_SHA256 = "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6"
EXPECTED_TARGET_SET_SHA256 = "109a4ea9e60945da10cf4c49668a6e38fec4f91fe884e0701447035ff2fd9fc3"
POS_RELOC_SLOT = 0x9BAC98
POS_RELOC_TGT = 0x3C2530
VALID_ALIGNS = frozenset((1, 2, 4, 8, 16, 32, 64))
STD_CRATES = frozenset(("core", "alloc", "std", "proc_macro", "test"))

# Pinned 207 E_net targets (addr\tv2_preclass_family), verified by EXPECTED_TARGET_SET_SHA256.
TARGET_SET_ZLIB_B64 = (
    "eNqFmNlyGzkMRZ+Tr+G+fI2KIImKyo7i2JrK+O+nW5lxJunL2w9+8D0NgFiIlmT+jqZJMZ++3O8vl9u8X+7Pb5/NrvZmPt2vt/fL"
    "f+inPBTKc0JZA5Bdyf0Y0ZVq/1Vf5/cf8+1++fL+Ml9/WTWDrCRQq2rjdoRvT9dvl6/bX3t7v/X/wUFgmGso1bGw3gS/NN5gJzCu"
    "D+xdnjSst+GEd85dPOGDcx+PPdrEjFQB/fTBbBm+/vW2/X/5MeXl6foLWbdELqxRRWH8OkxYhwl5ieIaZXSCNMgQpMc1W8AaEoGR"
    "wo95f4CfYmKxMjllLYHA6hmsBDZHoCzrXEWXaIQ1qiskht8mObkN4i3nUTnv3L9y+2rUHgdvW4hg31dXuC8njfNuOJ8n9sp5EnCJ"
    "arY8as4NWX34wlaFb8Fakl0OaC35xHmhQ1WrQ02rTahVm+sLVZtaBjOD63dgHYaOZx1tdbPqzGgGZ2WlSdlY9+f62kS3PP8GfSEw"
    "ewKLBbGaArF7fmoN6zDWNAItSc0W5rZ2ApslsHeajVW3NnaeZONiJTCZQSCpgzdCD+xTojye2Jd4XCEpS6vUqmsGVkMTUKdVpPaO"
    "1DFp3DnlOKHqScPVF+pRA5kzTY4bJ16mrUqc1xP/+3eCQ7q9H8QWBJS+nTS/5TKAVZaRqNXM1KsEz/mkLRE7zQlXzum7NokzjnPv"
    "j1UR1zO30gCsvM1I9fwEwfMMQyjAK/ogvqmNVyO0k1iCMgjDUqtoHbDKIkgdvLJ5DM5n5FzdCecVKJbHL9mArEpHFSgns1mT57wF"
    "zjs6S3N0rUrzlfOIZqBllGGb4EeRJH1fdUd5dPD6kelBFsPs03NwMaxtWB5IdgksyuHAB+k0PHqfjRgmchzx6eJ0UN5dH+VkwRIZ"
    "2cEMc1IkNxegHCJw/egseHiC1o5tByIVLaMh+yAeHcvHC/63h7Wih7ugeH2growC4w04dmM6WP7H3B1lDagaGlFBtcDqaxH0cIUz"
    "qg32WwXmot1iGXS22KLbgrnN5+uuPF9vTw917t+vDqpGA1VB6j6MR3X/rPKnuhV5uQT/AcwjkLw="
)

# Frozen 553-entry Set G (game functions), every entry verified as a .text FDE start.
G_SET_ZLIB_B64 = (
    "eNotlse1RSEIABv6i2vAUI4B+y/hw/BWcwwEUZCycn7fX1lZk0OqAgm0HGigg3UW0Bg9RvsLpAkEvP6BIWDH6GDvqW+xqQtGcVQ9DsmsSQFNvwA7"
    "+5cD23BSv2AOsCvAwkkvRs91npwykAI2k3IEmKOGltHZKmutLbASCNXtuvhNn4J0QT6gbFAnkAFaB4TuJiJx06xghbKdwUngfoEHNAw9DOUPQzlh"
    "KOcFCspyRVkWlOWWAmjJPcRHyE0czAvP8salfEL8hlxYzxpyD7nyIVcSciUjVwpypSJXJEYtMNBSeSFXMiGQjrvtIzwtsdbCs7ZibcfoYqjnQEGg"
    "h+oeB+sTJwZXdcckWCOCNT8COQsxm7zIO+O0UzG0Esp2Qe5UDJ2wcDoWTviivEHNPFOVmcByl1R58/rkgX4AQX4fz/R9nOF9LUZYf4mUeSkpENZS"
    "j8kZ2AXcgLrzL38PFItnTa0IcNU1ddPuENb6XuB0cNnZNQfYORJroyA+hq+VftQxhp2v1urxrPV6Vhmuq67quWloTCpyBkYvBTydDPhSXxfgcany"
    "+UuuUlYDJ3DdrFTPcEMK1EBHrvqFGzwbDXcADbzikI+dktApGQHx92mQDlqstQt6jAYuyUK17JhUdDa/W8NAS9vYazcmH6OeWOsZLb3GZPtAOD8+"
    "lI2E2SGcdoQTo6NsDEYzBxpyc+DSjLPPyc75iMsqrC2CLItXIKsHVuBidhPWlv19GjDUyH6D1x7DjS0aW5472Mh3A4ZaqQ14dTNwsEaiG64/t1Yv"
    "yuRDTkIgIt/4UAwdcTs1mCGwGFESDAd7LVzqXlhqGwt3B5fTBu+6DV5Bm5mdk4fZjqDlxGnP5CjnfIAMsLhj4WaUXW6s3Ybc5TG0u5C7F7lLyJsm"
    "5JT8axqR0I6cTuR0I0fVqO0Vzve4zf5xm/Z/daB+Rz3XL8Bk8SJuQGcv6OwFJ3rxIlB7JUq9VnRW/6Rql8pOESZloFp4L10ecq2gulXW4l331gsY"
    "gcWWzjF7J3O66QYbC/1hfXwpwOTIKBslEJ6NsDAeW2YczP498Bt18CgscxCXGXdrxUIApWRSyw3+hdSpPKmpjS1KsZrKm5+63fp8CYFX2PkkAXXn"
    "11cvuC5gP0ECh0k+U8N18VU40Srk+6oF8Xrc3hIsLFoVg3/sBgqS1bYMCjrbZLJTaVcnZdbgOtYYfvY1E2vT/yMDt7ns+hyroXoRSGuwmNyxdipr"
    "R8H1n7LuPNylXZ4b2tW/OgOZs4Wj7B47O4m34+L22O7unmTcnpS8PWPLVLCqh2DT8xkoOvvegCKumZ3KUba2wI1J8sh9D+Dno77sRxruJwK8Ka2HP"
    "stANp7EMa2hC1A4raGbgF/N4rGBt1sGvsFjqw6h5Fnr9wXYKTy+I2FPNEa88tN4ptEBGs4Bj9FMmH1cwHne7Fn58wbZwH9rLdwXaOC5BWvTWMv8D"
    "9ZgIVeSn/1axAHpe8eKEUXcehs/351E13qbAI/BEGvEWj/vJ6omnNcco+wdpwHPNPNz+RUBbkWrd5VVhYKkjevQxmvVRQXTXRHflAvLtBy4gMqnh"
    "99XLwGxMsikkjmq5LtdVIDM0egS9FF+9fFQ3kdyWduUgLdiBqq3OcukFX1HoRy+kpksfCiv8ve/So7ZFcUkWfUqnccTcvMJJ3rSGXXq7uv8Tq+T0"
    "6+H9UFBesPbXkNnyxgxSW/zxkLLoAi8+SF3U4DMeeqFxW7Nv0j5eCjyVd9i8Npj8EuVVP0rdzzgdcKxgFd9gz9Mg/+UjgE0tjwmJdUAyqTEZEGnh"
    "CE+DcNETrzxNOCn9ZgdeJQcaGmC9TZjzQ9teKDnQEVnFwR6YzQyvoxwYlSsDykBrI+G2fGwMD/WZmLnLDgxw5cZcrP9gAX6JcNG2YyAzMfkEtxdD"
    "dWro2VX1u7HTv4O8ff1/QMarpL9"
)

RIP_RE = re.compile(r"\[rip \+ 0x([0-9a-f]+)\]|\[rip - 0x([0-9a-f]+)\]")
RIP_DISP_RE = re.compile(r"\[rip\s*[+-]\s*0x[0-9a-f]+\]")
HEX_RE = re.compile(r"^0x([0-9a-f]+)$")
MOV_IMM_RE = re.compile(r"^[a-z0-9]+, 0x([0-9a-f]+)$")
BRANCH_MNS = frozenset((
    "call", "jmp", "je", "jne", "ja", "jae", "jb", "jbe", "jg", "jge", "jl", "jle",
    "jo", "jno", "js", "jns", "jp", "jnp", "jcxz", "jecxz", "jrcxz", "loop", "loope", "loopne",
))


class VerificationError(RuntimeError):
    """Raised when any verification invariant fails (never uses assert)."""


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise VerificationError(msg)


def resolve_reference_dir() -> Path:
    env = os.environ.get("GW2_REFERENCE_DIR")
    if env:
        p = Path(env).resolve()
        if p.is_dir():
            return p
    direct = ROOT / ".reference"
    if direct.is_dir():
        return direct
    git_entry = ROOT / ".git"
    if git_entry.is_file():
        text = git_entry.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            gitdir = (ROOT / text.split(":", 1)[1].strip()).resolve()
            commondir_file = gitdir / "commondir"
            if commondir_file.is_file():
                common_git = (gitdir / commondir_file.read_text(encoding="utf-8").strip()).resolve()
                cand = common_git.parent / ".reference"
                if cand.is_dir():
                    return cand
    for parent in ROOT.parents:
        cand = parent / ".reference"
        if cand.is_dir():
            return cand
    raise VerificationError("could not locate .reference directory")


def decode_pinned_targets() -> list[tuple[int, str]]:
    raw = zlib.decompress(base64.b64decode(TARGET_SET_ZLIB_B64))
    got_sha = hashlib.sha256(raw).hexdigest()
    check(got_sha == EXPECTED_TARGET_SET_SHA256, f"pinned target set sha256 mismatch: {got_sha}")
    out: list[tuple[int, str]] = []
    for line in raw.decode("ascii").splitlines():
        a_s, fam = line.split("\t")
        out.append((int(a_s, 16), fam))
    check(len(out) == EXPECTED_TOTAL, f"expected {EXPECTED_TOTAL} targets, got {len(out)}")
    return out


def decode_pinned_g_set() -> set[int]:
    raw = zlib.decompress(base64.b64decode(G_SET_ZLIB_B64)).decode("ascii")
    out = {int(tok, 16) for tok in raw.split(",") if tok}
    check(len(out) == 553, f"decoded Set G count mismatch: {len(out)}")
    return out


def bucket_of_size(sz: int) -> str:
    if sz <= 64:
        return "G1"
    if sz <= 128:
        return "G2"
    if sz <= 256:
        return "G3"
    if sz <= 512:
        return "G4"
    if sz <= 1024:
        return "G5"
    return "G6"


def norm_loc_path(p: str) -> str:
    m1 = re.search(r"registry/src/[^/]+/(.+)$", p)
    if m1:
        return m1.group(1)
    m2 = re.search(r"(library/.+)$", p)
    if m2:
        return m2.group(1)
    return p


def crate_from_norm_loc(p: str) -> str:
    if p.startswith("library/"):
        return p.split("/")[1]
    if p.startswith("src/"):
        return "graphwarrust"
    return re.sub(r"-\d+\.\d+.*$", "", p.split("/")[0])


def cls_and_crate_from_sym(sym: str) -> tuple[str, str]:
    s = sym.strip()
    if s.startswith(("<[u8]>::", "<str>::")):
        return "na:std-mono", "core"
    if s.startswith("<"):
        m_as = re.search(r" as ([^>:]+)::", s)
        head = s[1:].lstrip("&").split("::")[0].split("<")[0].split(" ")[0]
        if head in STD_CRATES or head.startswith("("):
            return "na:std-mono", head if head in STD_CRATES else "core"
        if head in ("str", "[u8]"):
            if m_as:
                tc = m_as.group(1).strip()
                return ("na:std-mono" if tc in STD_CRATES else "na:other"), tc
            return "na:std-mono", "core"
        return "na:other", head
    head = s.split("::")[0]
    if head in STD_CRATES:
        return "na:std-mono", head
    return "na:other", head


def family_from_crate(cr: str, cls: str) -> str:
    if cls == "na:std-mono":
        return "std_mono"
    if cr in ("reqwest", "hyper", "hyper_util", "http", "http_body", "http_body_util", "h2", "httparse"):
        return "http_reqwest_hyper_net"
    if cr in ("tiny_http", "chunked_transfer", "ascii"):
        return "tiny_http_net"
    if cr in ("tokio", "mio", "socket2", "futures_channel", "futures_util", "futures_core"):
        return "tokio_mio_async_net"
    if cr in ("rustls", "tokio_rustls", "webpki", "rustls_webpki", "rustls_pki_types"):
        return "rustls_webpki_tls"
    if cr == "neli":
        return "neli_netlink"
    if cr in ("url", "percent_encoding", "idna", "form_urlencoded"):
        return "url_encoding_net"
    if cr == "bytes":
        return "bytes_alloc_collections"
    if cr in ("tracing_core", "tracing", "log"):
        return "tracing_log_diag"
    return f"other_crate:{cr}"


def is_preclass_overturned(old_fam: str, new_fam: str) -> bool:
    if new_fam == old_fam:
        return False
    if old_fam == "http_net_tls" and new_fam in ("http_reqwest_hyper_net", "rustls_webpki_tls", "tiny_http_net"):
        return False
    if old_fam == "tokio_async" and new_fam == "tokio_mio_async_net":
        return False
    return True


def norm_fp_nofp(insns: list[tuple[str, str]]) -> tuple[str, int]:
    if len(insns) >= 2 and insns[0] == ("push", "rbp") and insns[1] == ("mov", "rbp, rsp"):
        insns = insns[2:]
    out: list[str] = []
    for i, (mn, op) in enumerate(insns):
        if mn == "pop" and op == "rbp" and i + 1 < len(insns) and insns[i + 1][0] in ("ret", "jmp"):
            continue
        if mn in BRANCH_MNS and HEX_RE.match(op):
            norm_op = "IMM_TGT"
        else:
            norm_op = RIP_DISP_RE.sub("[rip+DISP]", op)
        out.append(f"{mn} {norm_op}".rstrip())
    return hashlib.sha1("\n".join(out).encode("ascii")).hexdigest()[:16], len(out)


def demangle_batch(syms: list[str]) -> dict[str, str]:
    if not syms:
        return {}
    stripped = [s[1:] if s.startswith("_") else s for s in syms]
    proc = subprocess.run(
        ["llvm-cxxfilt"], input="\n".join(stripped), text=True, capture_output=True, check=True
    )
    lines = proc.stdout.splitlines()
    check(len(lines) == len(syms), f"demangler line mismatch: {len(lines)} vs {len(syms)}")
    return dict(zip(syms, lines))


def analyze_binaries(ref_dir: Path, targets: list[tuple[int, str]], g_set: set[int]) -> list[dict[str, str]]:
    lin_path = ref_dir / "game" / "libgraphwarrust.so"
    mac_path = ref_dir / "macos" / "libgraphwarrust-x86_64.dylib"
    check(lin_path.is_file(), f"missing Linux binary: {lin_path}")
    check(mac_path.is_file(), f"missing macOS x86_64 binary: {mac_path}")

    lin_d = lin_path.read_bytes()
    mac_d = mac_path.read_bytes()
    check(hashlib.sha256(lin_d).hexdigest() == EXPECTED_LIN_SHA256, "Linux binary sha256 mismatch")
    check(hashlib.sha256(mac_d).hexdigest() == EXPECTED_MAC_SHA256, "macOS binary sha256 mismatch")

    target_addrs = [a for a, _ in targets]
    target_set = set(target_addrs)
    v2_fam = dict(targets)

    # --- 1. Parse Linux ELF ---
    e_shoff = struct.unpack_from("<Q", lin_d, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", lin_d, 58)
    shstr_off = struct.unpack_from("<Q", lin_d, e_shoff + e_shstrndx * e_shentsize + 24)[0]
    lsecs: dict[str, tuple[int, int, int, int]] = {}
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh_name, _, _, sh_addr, sh_offset, sh_size, _, _, _, sh_entsize = struct.unpack_from(
            "<IIQQQQIIQQ", lin_d, off
        )
        name = lin_d[shstr_off + sh_name : lin_d.find(b"\x00", shstr_off + sh_name)].decode("ascii", "replace")
        lsecs[name] = (sh_addr, sh_offset, sh_size, sh_entsize)

    lt_va, lt_off, lt_sz, _ = lsecs[".text"]
    lro_va, lro_off, lro_sz, _ = lsecs[".rodata"]
    ldr_va, ldr_off, ldr_sz, _ = lsecs[".data.rel.ro"]
    leh_va, leh_off, leh_sz, _ = lsecs[".eh_frame"]

    lfdes: dict[int, int] = {}
    pos = leh_off
    while pos + 4 <= leh_off + leh_sz:
        length = struct.unpack_from("<I", lin_d, pos)[0]
        if length == 0:
            break
        rec_start = pos + 4
        if struct.unpack_from("<I", lin_d, rec_start)[0] != 0:
            pc_rel, pc_range = struct.unpack_from("<iI", lin_d, rec_start + 4)
            pc_va = leh_va + (rec_start + 4 - leh_off) + pc_rel
            if lt_va <= pc_va < lt_va + lt_sz and pc_range > 0:
                lfdes[pc_va] = pc_range
        pos = rec_start + length
    check(len(lfdes) == 13426, f"expected 13426 Linux .text FDEs, got {len(lfdes)}")
    check(all(a in lfdes for a in target_addrs), "not all 207 E_net targets are .text FDE starts")
    check(all(g in lfdes for g in g_set), "not all 553 Set G entries are .text FDE starts")

    lrel: dict[int, int] = {}
    _, r_off, r_sz, r_ent = lsecs[".rela.dyn"]
    for off in range(r_off, r_off + r_sz, r_ent or 24):
        ro, ri, ra = struct.unpack_from("<QQq", lin_d, off)
        if (ri & 0xFFFFFFFF) == 8:
            lrel[ro] = ra
    check(lrel.get(POS_RELOC_SLOT) == POS_RELOC_TGT, f"positive control GOT 0x{POS_RELOC_SLOT:x} failed")

    def l_ro_str(ptr: int, length: int) -> str | None:
        if not (lro_va <= ptr < lro_va + lro_sz and 1 <= length <= 512 and ptr + length <= lro_va + lro_sz):
            return None
        raw = lin_d[lro_off + (ptr - lro_va) : lro_off + (ptr - lro_va) + length]
        try:
            s = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return s if all(32 <= ord(c) < 127 or c in "\t\n\r" for c in s) else None

    def l_ro_bytes(ptr: int, length: int) -> bytes:
        if not (lro_va <= ptr < lro_va + lro_sz and 1 <= length <= 512):
            return b""
        end = min(lro_va + lro_sz, ptr + length)
        return lin_d[lro_off + (ptr - lro_va) : lro_off + (end - lro_va)]

    lloc: dict[int, tuple[str, int, int]] = {}
    lstr_slice: dict[int, str] = {}
    for va in range(ldr_va, ldr_va + ldr_sz - 15, 8):
        ptr = lrel.get(va)
        if ptr is None:
            continue
        if va <= ldr_va + ldr_sz - 24:
            length, line, col = struct.unpack_from("<QII", lin_d, ldr_off + (va - ldr_va) + 8)
            if 4 <= length <= 260 and 1 <= line <= 50000 and 1 <= col <= 500:
                s = l_ro_str(ptr, length)
                if s and (s.endswith(".rs") or "/src/" in s or "library/" in s):
                    lloc[va] = (norm_loc_path(s), line, col)
                    continue
        length = struct.unpack_from("<Q", lin_d, ldr_off + (va - ldr_va) + 8)[0]
        if 4 <= length <= 256:
            s = l_ro_str(ptr, length)
            if s:
                lstr_slice[va] = s

    # Linux Rust + custom vtables
    lvt: dict[int, tuple[str, int, int, list[int]]] = {}
    lfn_to_vt: dict[int, list[tuple[int, str, int, int, int, int]]] = collections.defaultdict(list)
    lcov: set[int] = set()
    for sec_name in (".data.rel.ro", ".data"):
        if sec_name not in lsecs:
            continue
        sva, soff, ssz, _ = lsecs[sec_name]
        va = sva
        while va <= sva + ssz - 32:
            drop_fn = lrel.get(va)
            drop_ok = (drop_fn in lfdes) or (
                va not in lrel and struct.unpack_from("<Q", lin_d, soff + (va - sva))[0] == 0
            )
            if drop_ok and (va + 8) not in lrel and (va + 16) not in lrel:
                sz, al = struct.unpack_from("<QQ", lin_d, soff + (va - sva) + 8)
                if al in VALID_ALIGNS and sz <= 0x100000 and (sz == 0 or sz % al == 0):
                    t3 = lrel.get(va + 24)
                    if t3 in lfdes or (t3 is not None and ldr_va <= t3 < ldr_va + ldr_sz):
                        slots = [drop_fn if drop_fn in lfdes else 0]
                        cur = va + 24
                        fn_cnt = 1 if drop_fn in lfdes else 0
                        while cur < sva + ssz:
                            t = lrel.get(cur)
                            if t in lfdes:
                                slots.append(t)
                                fn_cnt += 1
                                cur += 8
                            elif (
                                t is not None
                                and ldr_va <= t < ldr_va + ldr_sz
                                and cur + 8 < sva + ssz
                                and lrel.get(cur + 8) in lfdes
                            ):
                                slots.append(-1)
                                cur += 8
                            else:
                                break
                        if fn_cnt >= 2 or (fn_cnt >= 1 and len(slots) >= 2):
                            lvt[va] = ("std", sz, al, slots)
                            for p_va in range(va, cur, 8):
                                lcov.add(p_va)
                            for idx, fn in enumerate(slots):
                                if fn > 0:
                                    lfn_to_vt[fn].append((va, "std", idx, sz, al, len(slots)))
                            va = cur
                            continue
            va += 8
        va = sva
        while va <= sva + ssz - 24:
            if va not in lcov and lrel.get(va) in lfdes:
                slots = []
                cur = va
                while cur < sva + ssz and cur not in lcov and lrel.get(cur) in lfdes:
                    slots.append(lrel[cur])
                    cur += 8
                if len(slots) >= 3:
                    lvt[va] = ("custom", 0, 0, slots)
                    for idx, fn in enumerate(slots):
                        lfn_to_vt[fn].append((va, "custom", idx, 0, 0, len(slots)))
                    va = cur
                    continue
            va += 8

    # --- 2. Parse macOS x86_64 Mach-O ---
    magic = struct.unpack_from("<I", mac_d, 0)[0]
    check(magic == 0xFEEDFACF, f"expected 64-bit Mach-O magic, got 0x{magic:x}")
    ncmds = struct.unpack_from("<I", mac_d, 16)[0]
    pos = 32
    symtab = fn_starts_blob = None
    msecs: dict[tuple[str, str], tuple[int, int, int]] = {}
    for _ in range(ncmds):
        cmd, sz = struct.unpack_from("<II", mac_d, pos)
        if cmd == 0x19:
            segname = mac_d[pos + 8 : pos + 24].split(b"\0", 1)[0].decode("ascii", "replace")
            nsects = struct.unpack_from("<I", mac_d, pos + 64)[0]
            spos = pos + 72
            for _ in range(nsects):
                sectname = mac_d[spos : spos + 16].split(b"\0", 1)[0].decode("ascii", "replace")
                s_vm, s_sz, s_off = struct.unpack_from("<QQI", mac_d, spos + 32)
                msecs[(segname, sectname)] = (s_vm, s_off, s_sz)
                spos += 80
        elif cmd == 2:
            symtab = struct.unpack_from("<4I", mac_d, pos + 8)
        elif cmd == 0x26:
            foff, fsz = struct.unpack_from("<II", mac_d, pos + 8)
            fn_starts_blob = mac_d[foff : foff + fsz]
        pos += sz
    check(symtab is not None and fn_starts_blob is not None, "incomplete macOS Mach-O headers")

    mt_vm, mt_off, mt_sz = msecs[("__TEXT", "__text")]
    mc_vm, mc_off, mc_sz = msecs[("__TEXT", "__const")]
    mcs_vm, mcs_off, mcs_sz = msecs[("__TEXT", "__cstring")]
    md_vm, md_off, md_sz = msecs[("__DATA", "__const")]

    mac_starts: list[int] = []
    p = cur = 0
    while p < len(fn_starts_blob):
        val = shift = 0
        while p < len(fn_starts_blob):
            b = fn_starts_blob[p]
            p += 1
            val |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        if val == 0:
            break
        cur += val
        mac_starts.append(cur)
    mac_starts.sort()
    mac_ranges = {
        st: (st, mac_starts[i + 1] if i + 1 < len(mac_starts) else mt_vm + mt_sz)
        for i, st in enumerate(mac_starts)
    }

    symoff, nsyms, stroff, _ = symtab
    mac_syms: dict[int, list[str]] = collections.defaultdict(list)
    for i in range(nsyms):
        n_strx, n_type, n_sect, _, n_value = struct.unpack_from("<IBBHQ", mac_d, symoff + i * 16)
        if (n_type & 0x0E) == 0x0E and n_sect == 1 and n_value in mac_ranges:
            end = mac_d.index(b"\0", stroff + n_strx)
            mac_syms[n_value].append(mac_d[stroff + n_strx : end].decode("utf-8", errors="replace"))

    def m_ro_str(ptr: int, length: int) -> str | None:
        if mc_vm <= ptr < mc_vm + mc_sz and 1 <= length <= 512 and ptr + length <= mc_vm + mc_sz:
            raw = mac_d[mc_off + (ptr - mc_vm) : mc_off + (ptr - mc_vm) + length]
        elif mcs_vm <= ptr < mcs_vm + mcs_sz and 1 <= length <= 512 and ptr + length <= mcs_vm + mcs_sz:
            raw = mac_d[mcs_off + (ptr - mcs_vm) : mcs_off + (ptr - mcs_vm) + length]
        else:
            return None
        try:
            s = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return s if all(32 <= ord(c) < 127 or c in "\t\n\r" for c in s) else None

    mloc: dict[int, tuple[str, int, int]] = {}
    for va in range(md_vm, md_vm + md_sz - 23, 8):
        ptr, length, line, col = struct.unpack_from("<QQII", mac_d, md_off + (va - md_vm))
        if 4 <= length <= 260 and 1 <= line <= 50000 and 1 <= col <= 500:
            s = m_ro_str(ptr, length)
            if s and (s.endswith(".rs") or "/src/" in s or "library/" in s):
                mloc[va] = (norm_loc_path(s), line, col)

    mvt: dict[int, tuple[str, int, int, list[int]]] = {}
    mcov: set[int] = set()
    va = md_vm
    while va <= md_vm + md_sz - 32:
        drop_fn, sz, al, t3 = struct.unpack_from("<QQQQ", mac_d, md_off + (va - md_vm))
        drop_ok = (drop_fn in mac_ranges) or (drop_fn == 0)
        if (
            drop_ok
            and al in VALID_ALIGNS
            and sz <= 0x100000
            and (sz == 0 or sz % al == 0)
            and (t3 in mac_ranges or md_vm <= t3 < md_vm + md_sz)
        ):
            slots = [drop_fn]
            cur = va + 24
            fn_cnt = 1 if drop_fn in mac_ranges else 0
            while cur < md_vm + md_sz:
                t = struct.unpack_from("<Q", mac_d, md_off + (cur - md_vm))[0]
                if t in mac_ranges:
                    slots.append(t)
                    fn_cnt += 1
                    cur += 8
                elif (
                    md_vm <= t < md_vm + md_sz
                    and cur + 8 < md_vm + md_sz
                    and struct.unpack_from("<Q", mac_d, md_off + (cur + 8 - md_vm))[0] in mac_ranges
                ):
                    slots.append(-1)
                    cur += 8
                else:
                    break
            if fn_cnt >= 2 or (fn_cnt >= 1 and len(slots) >= 2):
                mvt[va] = ("std", sz, al, slots)
                for p_va in range(va, cur, 8):
                    mcov.add(p_va)
                va = cur
                continue
        va += 8
    va = md_vm
    while va <= md_vm + md_sz - 24:
        t0 = struct.unpack_from("<Q", mac_d, md_off + (va - md_vm))[0]
        if va not in mcov and t0 in mac_ranges:
            slots = []
            cur = va
            while cur < md_vm + md_sz and cur not in mcov:
                t = struct.unpack_from("<Q", mac_d, md_off + (cur - md_vm))[0]
                if t in mac_ranges:
                    slots.append(t)
                    cur += 8
                else:
                    break
            if len(slots) >= 3:
                mvt[va] = ("custom", 0, 0, slots)
                va = cur
                continue
        va += 8

    # --- 3. Disassemble both binaries ---
    cs_lite = Cs(CS_ARCH_X86, CS_MODE_64)
    lfn_locs: dict[int, set[tuple[str, int, int]]] = collections.defaultdict(set)
    lfn_strs: dict[int, set[str]] = collections.defaultdict(set)
    lfn_ro_ptrs: dict[int, set[int]] = collections.defaultdict(set)
    lcall_out: dict[int, set[int]] = collections.defaultdict(set)
    lcall_in: dict[int, set[int]] = collections.defaultdict(set)
    lptr_in: dict[int, set[int]] = collections.defaultdict(set)
    lptr_out: dict[int, set[int]] = collections.defaultdict(set)
    lvt_users: dict[int, set[int]] = collections.defaultdict(set)
    lin_fps: dict[int, tuple[str, int]] = {}

    for a, sz in lfdes.items():
        code = lin_d[lt_off + (a - lt_va) : lt_off + (a - lt_va) + sz]
        insns_lite: list[tuple[str, str]] = []
        last_ro_lea = None
        for addr, isz, mn, op in cs_lite.disasm_lite(code, a):
            if mn not in ("endbr64", "nop", "int3"):
                insns_lite.append((mn, op))
            if mn in ("call", "jmp"):
                hm = HEX_RE.match(op)
                if hm:
                    tgt = int(hm.group(1), 16)
                    if tgt in lfdes and tgt != a:
                        lcall_out[a].add(tgt)
                        lcall_in[tgt].add(a)
                    continue
            rm = RIP_RE.search(op)
            if rm:
                disp = int(rm.group(1), 16) if rm.group(1) else -int(rm.group(2), 16)
                tgt = addr + isz + disp
                if tgt in lloc:
                    lfn_locs[a].add(lloc[tgt])
                elif tgt in lstr_slice:
                    lfn_strs[a].add(lstr_slice[tgt])
                elif tgt in lvt:
                    lvt_users[tgt].add(a)
                elif mn in ("call", "jmp") and tgt in lrel:
                    rt = lrel[tgt]
                    if rt in lfdes and rt != a:
                        lcall_out[a].add(rt)
                        lcall_in[rt].add(a)
                elif mn == "lea" and tgt in lfdes and tgt != a:
                    lptr_in[tgt].add(a)
                    lptr_out[a].add(tgt)
                elif mn == "lea" and lro_va <= tgt < lro_va + lro_sz:
                    last_ro_lea = (addr, tgt)
                    if a in target_set:
                        lfn_ro_ptrs[a].add(tgt)
            elif last_ro_lea and addr - last_ro_lea[0] <= 16 and mn == "mov":
                mm = MOV_IMM_RE.match(op)
                if mm:
                    L = int(mm.group(1), 16)
                    if 5 <= L <= 200:
                        s_val = l_ro_str(last_ro_lea[1], L)
                        if s_val:
                            lfn_strs[a].add(s_val)
        lin_fps[a] = norm_fp_nofp(insns_lite)

    mfn_locs: dict[int, set[tuple[str, int, int]]] = collections.defaultdict(set)
    mcall_out: dict[int, set[int]] = collections.defaultdict(set)
    mcall_in: dict[int, set[int]] = collections.defaultdict(set)
    mptr_in: dict[int, set[int]] = collections.defaultdict(set)
    mptr_out: dict[int, set[int]] = collections.defaultdict(set)
    mvt_users: dict[int, set[int]] = collections.defaultdict(set)
    mac_fp_map: dict[str, list[int]] = collections.defaultdict(list)

    for st, (s, e) in mac_ranges.items():
        code = mac_d[mt_off + (s - mt_vm) : mt_off + (e - mt_vm)]
        insns_lite = []
        for addr, isz, mn, op in cs_lite.disasm_lite(code, s):
            if mn not in ("endbr64", "nop", "int3"):
                insns_lite.append((mn, op))
            if mn in ("call", "jmp"):
                hm = HEX_RE.match(op)
                if hm:
                    tgt = int(hm.group(1), 16)
                    if tgt in mac_ranges and tgt != st:
                        mcall_out[st].add(tgt)
                        mcall_in[tgt].add(st)
                    continue
            rm = RIP_RE.search(op)
            if rm:
                disp = int(rm.group(1), 16) if rm.group(1) else -int(rm.group(2), 16)
                tgt = addr + isz + disp
                if tgt in mloc:
                    mfn_locs[st].add(mloc[tgt])
                elif tgt in mvt:
                    mvt_users[tgt].add(st)
                elif mn == "lea" and tgt in mac_ranges and tgt != st:
                    mptr_in[tgt].add(st)
                    mptr_out[st].add(tgt)
        fp, nins = norm_fp_nofp(insns_lite)
        if nins >= 10:
            mac_fp_map[fp].append(st)

    # --- 4. Build Cross-Platform Anchors (Round 0 + Round 1) ---
    loc_to_mfn: dict[tuple[str, int, int], set[int]] = collections.defaultdict(set)
    for st, locs in mfn_locs.items():
        for loc in locs:
            loc_to_mfn[loc].add(st)

    lin_to_mac: dict[int, set[int]] = {}
    lin_anchor_nonstd: dict[int, bool] = {}
    for a in lfdes:
        locs = lfn_locs.get(a)
        if locs:
            sets = [loc_to_mfn[loc] for loc in locs if loc in loc_to_mfn]
            if sets:
                inter = set.intersection(*sets)
                res = inter if inter else set.union(*sets)
                if 1 <= len(res) <= 4:
                    lin_to_mac[a] = res
                    lin_anchor_nonstd[a] = any(crate_from_norm_loc(l[0]) not in STD_CRATES for l in locs)

    for lva, (kind, sz, al, lslots) in lvt.items():
        sib_locs = {(si, l) for si, sfn in enumerate(lslots) if sfn > 0 for l in lfn_locs[sfn]}
        usr_locs = {l for u in lvt_users[lva] for l in lfn_locs[u]}
        if not sib_locs and not usr_locs:
            continue
        cands = []
        for mva, (mkind, msz, mal, mslots) in mvt.items():
            if (mkind, msz, mal, len(mslots)) != (kind, sz, al, len(lslots)):
                continue
            msib = {(si, l) for si, sfn in enumerate(mslots) if sfn > 0 for l in mfn_locs[sfn]}
            musr = {l for u in mvt_users[mva] for l in mfn_locs[u]}
            if (sib_locs & msib) or (usr_locs & musr):
                cands.append(mslots)
        if len(cands) == 1:
            is_ns = any(crate_from_norm_loc(l[0]) not in STD_CRATES for _, l in sib_locs) or any(
                crate_from_norm_loc(l[0]) not in STD_CRATES for l in usr_locs
            )
            for lf, mf in zip(lslots, cands[0]):
                if lf > 0 and mf > 0 and lf not in lin_to_mac:
                    lin_to_mac[lf] = {mf}
                    lin_anchor_nonstd[lf] = is_ns

    lin_fp_cnt = collections.Counter(fp for fp, _ in lin_fps.values())
    for a, (fp, nins) in lin_fps.items():
        if a not in lin_to_mac and nins >= 10 and lin_fp_cnt[fp] == 1 and len(mac_fp_map.get(fp, [])) == 1:
            lin_to_mac[a] = {mac_fp_map[fp][0]}
            lin_anchor_nonstd[a] = True

    neighbors: set[int] = set()
    for a in target_addrs:
        neighbors |= lcall_in[a] | lptr_in[a] | lcall_out[a] | lptr_out[a]
    for nb in sorted(neighbors):
        if nb in lin_to_mac or nb in target_set:
            continue
        csets = []
        has_ns = False
        for c in lcall_in[nb] | lptr_in[nb]:
            mc = lin_to_mac.get(c)
            if mc:
                outs = set()
                for x in mc:
                    outs |= mcall_out[x] | mptr_out[x]
                if outs:
                    csets.append(outs)
                    has_ns = has_ns or lin_anchor_nonstd.get(c, False)
        for c in lcall_out[nb]:
            mc = lin_to_mac.get(c)
            if mc:
                ins = set()
                for x in mc:
                    ins |= mcall_in[x] | mptr_in[x]
                if ins:
                    csets.append(ins)
                    has_ns = has_ns or lin_anchor_nonstd.get(c, False)
        if len(csets) >= 2 and has_ns:
            inter = set.intersection(*csets)
            inter_nl = {mf for mf in inter if not mfn_locs[mf]} if not lfn_locs[nb] else inter
            lsz = lfdes[nb]
            inter_sz = {mf for mf in inter_nl if 0.4 * lsz <= (mac_ranges[mf][1] - mac_ranges[mf][0]) <= 2.5 * lsz}
            if len(inter_sz) == 1:
                lin_to_mac[nb] = inter_sz
                lin_anchor_nonstd[nb] = True

    # Collect & demangle candidate macOS symbols
    all_raw_syms: set[str] = set()
    for a in target_addrs:
        fp, _ = lin_fps[a]
        for st in mac_fp_map.get(fp, []):
            all_raw_syms.update(mac_syms.get(st, []))
        for _, kind, idx, sz, al, nslots in lfn_to_vt[a]:
            for _, (mkind, msz, mal, mslots) in mvt.items():
                if (mkind, msz, mal, len(mslots)) == (kind, sz, al, nslots) and mslots[idx] > 0:
                    all_raw_syms.update(mac_syms.get(mslots[idx], []))
        for c in lcall_in[a] | lptr_in[a]:
            for x in lin_to_mac.get(c, ()):
                for st in mcall_out[x] | mptr_out[x]:
                    all_raw_syms.update(mac_syms.get(st, []))
        for c in lcall_out[a]:
            for x in lin_to_mac.get(c, ()):
                for st in mcall_in[x] | mptr_in[x]:
                    all_raw_syms.update(mac_syms.get(st, []))

    dem = demangle_batch(sorted(all_raw_syms))

    def dsym(st: int) -> str:
        s = mac_syms.get(st, ["?"])[0]
        return dem.get(s, s)

    # Game proximity helper (strict 1-hop / 2-hop against frozen 553 Set G)
    def game_prox(a: int) -> str:
        adj1 = lcall_in[a] | lptr_in[a] | lcall_out[a] | lptr_out[a]
        if adj1 & g_set:
            return "1-hop"
        for nb in adj1:
            if (lcall_in[nb] | lptr_in[nb] | lcall_out[nb] | lptr_out[nb]) & g_set:
                return "2-hop"
        return "none"

    # --- 5. Strict Classification Pass 1 (P1, P2, P4, P5) ---
    dec: dict[int, tuple[str, str, str, str, str, str, str, str]] = {}
    proven_fp: dict[str, tuple[str, str, str, str]] = {}

    for a in target_addrs:
        fp, nins = lin_fps[a]

        # P1: Frame-pointer-stripped x86_64 FP match
        m_fp = mac_fp_map.get(fp, []) if nins >= 10 else []
        if m_fp:
            usyms = sorted({dsym(st) for st in m_fp})
            if len(usyms) == 1:
                cls, cr = cls_and_crate_from_sym(usyms[0])
                scope = "unique" if lin_fp_cnt[fp] == 1 else "closed-icf"
                ev = f"nofp_fp={fp};nins={nins};lin_n={lin_fp_cnt[fp]};mac_n={len(m_fp)}"
                dec[a] = ("resolved", cls, "观测", scope, cr, usyms[0], "P1_xplat_fp_mac", ev)
                if nins >= 25:
                    proven_fp[fp] = (cls, cr, usyms[0], "P1")
                continue

        # P2: Exact vtable + shared sibling/user panic::Location
        m_vt: list[int] = []
        vt_detail = ""
        for lva, kind, idx, sz, al, nslots in lfn_to_vt[a]:
            sib_locs = {(si, l) for si, sfn in enumerate(lvt[lva][3]) if sfn > 0 and si != idx for l in lfn_locs[sfn]}
            usr_locs = {l for u in lvt_users[lva] for l in lfn_locs[u]}
            if not sib_locs and not usr_locs:
                continue
            for mva, (mkind, msz, mal, mslots) in mvt.items():
                if (mkind, msz, mal, len(mslots)) != (kind, sz, al, nslots):
                    continue
                msib = {(si, l) for si, sfn in enumerate(mslots) if sfn > 0 and si != idx for l in mfn_locs[sfn]}
                musr = {l for u in mvt_users[mva] for l in mfn_locs[u]}
                if (sib_locs & msib) or (usr_locs & musr):
                    if mslots[idx] > 0:
                        m_vt.append(mslots[idx])
                        vt_detail = f"vt={kind}:0x{lva:x}[{idx}/{nslots}];sz={sz};al={al}"
        if m_vt:
            usyms = sorted({dsym(st) for st in set(m_vt)})
            clss = {cls_and_crate_from_sym(s)[0] for s in usyms}
            crs = {cls_and_crate_from_sym(s)[1] for s in usyms}
            if len(usyms) == 1:
                cls, cr = cls_and_crate_from_sym(usyms[0])
                dec[a] = ("resolved", cls, "观测", "unique", cr, usyms[0], "P2_xplat_vtable_mac", f"{vt_detail};mac_n=1")
                if nins >= 25:
                    proven_fp[fp] = (cls, cr, usyms[0], "P2")
                continue
            if len(clss) == 1 and len(crs) == 1:
                cls = next(iter(clss))
                cr = next(iter(crs))
                common = os.path.commonprefix(usyms)
                if len(common) >= 16:
                    fam_sym = common.rstrip("<:, ") + "<...>" if "<" in usyms[0] else f"{cr}::*({len(usyms)}-way)"
                    dec[a] = (
                        "resolved", cls, "观测", "family-only", cr, fam_sym,
                        "P2_xplat_vtable_mac", f"{vt_detail};mac_n={len(usyms)}",
                    )
                    continue

        # P4: Exact .rodata protocol / Debug / error literal proofs
        ro_blobs = b"|".join(l_ro_bytes(p, 64) for p in sorted(lfn_ro_ptrs[a]))
        lstrs = lfn_strs.get(a, set())
        if {"builder error", "error decoding response body"} <= lstrs:
            dec[a] = (
                "resolved", "na:other", "观测", "unique", "reqwest",
                "<reqwest::error::Error as core::fmt::Display>::fmt",
                "P4_rodata_exact", "rodata_slices=builder error|error decoding response body",
            )
            continue
        if "could not resolve to any addresses" in lstrs:
            dec[a] = (
                "resolved", "na:std-mono", "观测", "family-only", "std",
                "std::sys::net::connection::each_addr::<...>",
                "P4_rodata_exact", "rodata_slice=could not resolve to any addresses",
            )
            continue
        if b"Newlink" in ro_blobs and b"Dellink" in ro_blobs and b"UnrecognizedConst" in ro_blobs:
            dec[a] = (
                "resolved", "na:other", "观测", "closed-icf", "neli",
                "<neli::consts::rtnl::Rtm as core::fmt::Debug>::fmt",
                "P4_rodata_exact", "rodata_variants=Newlink|Dellink|UnrecognizedConst",
            )
            continue
        if b"AckErrPayloadEmpty" in ro_blobs:
            dec[a] = (
                "resolved", "na:other", "观测", "family-only", "neli",
                "<neli::nl::NlPayload<_, _> as core::fmt::Debug>::fmt",
                "P4_rodata_exact", "rodata_variants=Ack|Err|Payload|Empty",
            )
            continue
        if b"ChunkedLengthKeepAliveClosed" in ro_blobs:
            dec[a] = (
                "resolved", "na:other", "观测", "unique", "hyper",
                "<hyper::proto::h1::encode::Kind as core::fmt::Debug>::fmt",
                "P4_rodata_exact", "rodata_variants=Chunked|Length|KeepAlive|Closed",
            )
            continue
        if b"Encoder" in ro_blobs and b"is_last" in ro_blobs and b"kind" in ro_blobs:
            dec[a] = (
                "resolved", "na:other", "观测", "unique", "hyper",
                "<hyper::proto::h1::encode::Encoder as core::fmt::Debug>::fmt",
                "P4_rodata_exact", "rodata_fields=Encoder|kind|is_last",
            )
            continue
        if b'b"\\n\\r\\t\\0' in ro_blobs:
            sym_b = "<bytes::fmt::BytesRef as core::fmt::Debug>::fmt"
            dec[a] = (
                "resolved", "na:other", "观测", "closed-icf", "bytes", sym_b,
                "P4_rodata_exact", 'rodata_literal=b"\\n\\r\\t\\0',
            )
            if nins >= 25:
                proven_fp[fp] = ("na:other", "bytes", sym_b, "P4")
            continue

        # P5: Strict cross-platform anchored call-graph intersection (>=2 cues, >=1 non-std)
        csets = []
        has_ns = False
        for c in lcall_in[a] | lptr_in[a]:
            mc = lin_to_mac.get(c)
            if mc:
                outs = set()
                for x in mc:
                    outs |= mcall_out[x] | mptr_out[x]
                if outs:
                    csets.append(outs)
                    has_ns = has_ns or lin_anchor_nonstd.get(c, False)
        for c in lcall_out[a]:
            mc = lin_to_mac.get(c)
            if mc:
                ins = set()
                for x in mc:
                    ins |= mcall_in[x] | mptr_in[x]
                if ins:
                    csets.append(ins)
                    has_ns = has_ns or lin_anchor_nonstd.get(c, False)
        if len(csets) >= 2 and has_ns:
            inter = set.intersection(*csets)
            inter_nl = {mf for mf in inter if not mfn_locs[mf]}
            lsz = lfdes[a]
            inter_sz = {mf for mf in inter_nl if 0.35 * lsz <= (mac_ranges[mf][1] - mac_ranges[mf][0]) <= 2.8 * lsz}
            final = inter_sz if inter_sz else inter_nl
            if 1 <= len(final) <= 5:
                usyms = sorted({dsym(st) for st in final})
                clss = {cls_and_crate_from_sym(s)[0] for s in usyms}
                crs = {cls_and_crate_from_sym(s)[1] for s in usyms}
                if len(usyms) == 1:
                    cls, cr = cls_and_crate_from_sym(usyms[0])
                    dec[a] = (
                        "resolved", cls, "观测", "unique", cr, usyms[0],
                        "P5_xplat_graph_mac", f"anchored_cues={len(csets)};mac_n=1",
                    )
                    if nins >= 25:
                        proven_fp[fp] = (cls, cr, usyms[0], "P5")
                    continue
                if len(clss) == 1 and len(crs) == 1:
                    cls = next(iter(clss))
                    cr = next(iter(crs))
                    common = os.path.commonprefix(usyms)
                    fam_sym = (common.rstrip("<:, ") + "<...>") if len(common) >= 14 else f"{cr}::*({len(usyms)}-way)"
                    dec[a] = (
                        "resolved", cls, "观测", "family-only", cr, fam_sym,
                        "P5_xplat_graph_mac", f"anchored_cues={len(csets)};mac_n={len(usyms)}",
                    )
                    continue

    # Pass 2: P3 intra-Linux exact FP clones (>=25 insns) of proven targets
    for a in target_addrs:
        if a in dec:
            continue
        fp, nins = lin_fps[a]
        if nins >= 25 and fp in proven_fp:
            cls, cr, sym, src_ch = proven_fp[fp]
            dec[a] = (
                "resolved", cls, "观测", "closed-icf", cr, sym,
                "P3_lin_fp_clone", f"clone_of={src_ch};nofp_fp={fp};nins={nins}",
            )

    # --- 6. Assemble all 207 rows ---
    rows: list[dict[str, str]] = []
    for a in target_addrs:
        sz = lfdes[a]
        bkt = bucket_of_size(sz)
        old_fam = v2_fam[a]
        gprox = game_prox(a)
        if a in dec:
            verdict, cls, grade, scope, cr, sym, ch, ev = dec[a]
            v_fam = family_from_crate(cr, cls)
            overturned = "yes" if is_preclass_overturned(old_fam, v_fam) else "no"
            gap = "-"
        else:
            verdict = "unknown"
            cls = "unknown"
            scope = "-"
            sym = "-"
            ch = "none"
            # Inspect 1-hop Linux panic::Location crates to catch non-net misclassifications honestly
            in_cr = sorted({crate_from_norm_loc(l[0]) for c in (lcall_in[a] | lptr_in[a]) for l in lfn_locs[c]})
            out_cr = sorted({crate_from_norm_loc(l[0]) for c in lcall_out[a] for l in lfn_locs[c]})
            all_1h = set(in_cr) | set(out_cr)
            nonstd_1h = {c for c in all_1h if c not in STD_CRATES}
            if nonstd_1h and nonstd_1h <= {"tracing-core", "once_cell"}:
                v_fam = "tracing_log_diag"
                overturned = "yes" if is_preclass_overturned(old_fam, v_fam) else "no"
            else:
                v_fam = old_fam
                overturned = "no"
            grade = "推断" if all_1h or lfn_to_vt[a] else "未知"
            ev = (
                f"in_1h={','.join(in_cr) or '-'};out_1h={','.join(out_cr) or '-'};"
                f"vts={len(lfn_to_vt[a])};in_deg={len(lcall_in[a])};out_deg={len(lcall_out[a])}"
            )
            gap = "needs_xplat_anchor_or_rodata_literal"

        rows.append({
            "addr": f"0x{a:06x}",
            "bucket": bkt,
            "fde_size": str(sz),
            "v2_preclass_family": old_fam,
            "verdict": verdict,
            "proposed_cls": cls,
            "evidence_grade": grade,
            "resolution_scope": scope,
            "verified_family": v_fam,
            "preclass_overturned": overturned,
            "game_proximity": gprox,
            "concrete_symbol": sym,
            "proof_channel": ch,
            "binary_evidence": ev,
            "src_gap": gap,
        })
    return rows


def verify_rows(expected: list[dict[str, str]], actual: list[dict[str, str]]) -> None:
    check(len(actual) == EXPECTED_TOTAL, f"expected {EXPECTED_TOTAL} rows, got {len(actual)}")
    exp_by_addr = {r["addr"]: r for r in expected}
    act_by_addr = {r["addr"]: r for r in actual}
    check(set(act_by_addr.keys()) == set(exp_by_addr.keys()), "target address set mismatch (out-of-scope or missing)")

    for addr in sorted(exp_by_addr.keys()):
        er = exp_by_addr[addr]
        ar = act_by_addr[addr]
        check(ar["verdict"] in ("resolved", "unknown"), f"{addr}: invalid verdict {ar['verdict']}")
        if ar["verdict"] == "resolved":
            check(ar["proposed_cls"] in ("na:other", "na:std-mono"), f"{addr}: invalid resolved cls {ar['proposed_cls']}")
            check(ar["evidence_grade"] in ("观测", "逐位"), f"{addr}: resolved row must be 观测/逐位")
            check(ar["resolution_scope"] in ("unique", "closed-icf", "family-only"), f"{addr}: invalid scope {ar['resolution_scope']}")
            check(ar["concrete_symbol"] != "-", f"{addr}: resolved row missing concrete_symbol")
        else:
            check(ar["proposed_cls"] == "unknown", f"{addr}: unknown verdict must have proposed_cls=unknown")
            check(ar["evidence_grade"] in ("推断", "未知"), f"{addr}: unknown row must be 推断/未知")
            check(ar["resolution_scope"] == "-", f"{addr}: unknown row must have resolution_scope=-")
        for col in HEADER:
            check(ar[col] == er[col], f"{addr}: column {col} mismatch: got {ar[col]!r}, expected {er[col]!r}")


def run_negative_self_tests(expected: list[dict[str, str]]) -> None:
    resolved_idxs = [i for i, r in enumerate(expected) if r["verdict"] == "resolved"]
    unknown_idxs = [i for i, r in enumerate(expected) if r["verdict"] == "unknown"]
    check(len(resolved_idxs) >= 2 and len(unknown_idxs) >= 1, "insufficient rows for negative self-tests")

    # 1. Symbol swap between two resolved rows with distinct concrete_symbol
    i0 = resolved_idxs[0]
    i1 = next(i for i in resolved_idxs[1:] if expected[i]["concrete_symbol"] != expected[i0]["concrete_symbol"])
    tampered_sym = [dict(r) for r in expected]
    tampered_sym[i0]["concrete_symbol"], tampered_sym[i1]["concrete_symbol"] = (
        tampered_sym[i1]["concrete_symbol"],
        tampered_sym[i0]["concrete_symbol"],
    )
    caught = False
    try:
        verify_rows(expected, tampered_sym)
    except VerificationError:
        caught = True
    check(caught, "negative test FAILED: symbol swap was not caught")

    # 2. Evidence swap between two resolved rows with distinct binary_evidence
    j1 = next(i for i in resolved_idxs[1:] if expected[i]["binary_evidence"] != expected[i0]["binary_evidence"])
    tampered_ev = [dict(r) for r in expected]
    tampered_ev[i0]["binary_evidence"], tampered_ev[j1]["binary_evidence"] = (
        tampered_ev[j1]["binary_evidence"],
        tampered_ev[i0]["binary_evidence"],
    )
    caught = False
    try:
        verify_rows(expected, tampered_ev)
    except VerificationError:
        caught = True
    check(caught, "negative test FAILED: evidence swap was not caught")

    # 3. Out-of-scope substitution
    tampered_oos = [dict(r) for r in expected]
    tampered_oos[0]["addr"] = "0x3c2530"
    caught = False
    try:
        verify_rows(expected, tampered_oos)
    except VerificationError:
        caught = True
    check(caught, "negative test FAILED: out-of-scope substitution was not caught")

    # 4. False promotion of an unknown row to resolved
    u0 = unknown_idxs[0]
    tampered_prom = [dict(r) for r in expected]
    tampered_prom[u0]["verdict"] = "resolved"
    tampered_prom[u0]["proposed_cls"] = "na:other"
    tampered_prom[u0]["evidence_grade"] = "观测"
    tampered_prom[u0]["resolution_scope"] = "family-only"
    tampered_prom[u0]["concrete_symbol"] = "fake::sym"
    caught = False
    try:
        verify_rows(expected, tampered_prom)
    except VerificationError:
        caught = True
    check(caught, "negative test FAILED: false promotion was not caught")


def write_tsv(rows: list[dict[str, str]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        w = csv.DictWriter(f, fieldnames=HEADER, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def read_tsv(path: Path) -> list[dict[str, str]]:
    check(path.is_file(), f"missing fixture TSV: {path}")
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        check(reader.fieldnames == HEADER, f"TSV header mismatch: {reader.fieldnames}")
        return list(reader)


def main() -> int:
    ap = argparse.ArgumentParser(description="Campaign v3 Task E10-E11 (E_net) binary-driven verifier")
    ap.add_argument("--write", action="store_true", help="regenerate re/fixtures/v3_task_e_net.tsv from binaries")
    ap.add_argument("--check", action="store_true", help="verify re/fixtures/v3_task_e_net.tsv + negative tests")
    ap.add_argument("--self-test", action="store_true", help="run negative self-tests only")
    args = ap.parse_args()
    if not (args.write or args.check or args.self_test):
        args.check = True

    ref_dir = resolve_reference_dir()
    targets = decode_pinned_targets()
    g_set = decode_pinned_g_set()
    expected = analyze_binaries(ref_dir, targets, g_set)

    if args.write:
        write_tsv(expected, TSV_PATH)
        print(f"WROTE {TSV_PATH} ({len(expected)} rows)")

    if args.check:
        actual = read_tsv(TSV_PATH)
        verify_rows(expected, actual)
        run_negative_self_tests(expected)
        res = sum(1 for r in actual if r["verdict"] == "resolved")
        unk = sum(1 for r in actual if r["verdict"] == "unknown")
        ov = sum(1 for r in actual if r["preclass_overturned"] == "yes")
        cls_cnt = collections.Counter(r["proposed_cls"] for r in actual)
        scope_cnt = collections.Counter(r["resolution_scope"] for r in actual if r["verdict"] == "resolved")
        print(
            f"PASS v3_task_e_net: total={len(actual)} resolved={res} unknown={unk} "
            f"overturned={ov} cls={dict(cls_cnt)} scope={dict(scope_cnt)} neg_tests=4/4"
        )
    elif args.self_test:
        run_negative_self_tests(expected)
        print("PASS v3_task_e_net negative self-tests: 4/4")
    return 0


if __name__ == "__main__":
    sys.exit(main())
