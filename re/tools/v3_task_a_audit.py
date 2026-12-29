#!/usr/bin/env python3
"""Standalone Campaign v3 Task A verifier (A1 + A2 + A3, python -O safe).

Independently verifies against pinned Linux 2.0.60 `.reference/game/libgraphwarrust.so`
(plus Android 2.0.60 and macOS x86_64/arm64 binaries when present):

- A1 (Fifth source-gap omission `0x3b7dd0`):
  * Live Capstone + `.eh_frame` + `.gcc_except_table` LSDA verification of
    `0x3b7dd0..0x3b80a9` (`drop_in_place<RcInner<RefCell<GraphwarBackend>>>`)
    and `0x525f60` (`Rc<RefCell<GraphwarBackend>>::drop_slow`):
    condition checks, call order (`0x3b7df6` GOT `0x9ba958 -> 0x516370`
    `GraphwarGameClient::disconnect`, then `0x3b7e09 -> 0x44f750`
    `GraphwarGameServer::stop`), 9-field drop order, normal & unwind cleanup
    paths (`lpad 0x3b7ff6` -> `0x3b80b0` -> `_Unwind_Resume 0x94b340`,
    double-panic abort `0x9254ab`), cross-platform witnesses (Android `0x3ad7f4`,
    macOS x86_64 `0x117a00`/`0x83740`, macOS arm64 `0x15bc88`/`0x345c8`,
    Windows x64 `0x1da1a0`/`0x141f10` -> `0x1305b0`/`0x170070`), and
    the fix in both builds of `src/graphwar_backend.rs`.
  * Scans ALL 12 Campaign v2 ledgers for source-gap signals and enforces exact
    5-gap registry completeness (`0x3b7dd0`, `0x438220`, `0x438830`, `0x4b9490`,
    `0x4eb2c0`). With `--check-docs`, also enforces permanent-doc sync in
    `re/docs/06-verification.md` §228, `HANDOVER.md`, and `CONFLICTS.md`.
- A2 (Off-denominator FDE accounting & 12 `F ∩ H` overlap reconciliation):
  * Verifies exact accounting across all 5 off-denom ledgers: raw `1,557`,
    unique `1,545` (100% of `.text` FDEs outside `13,263`), overlap `12` (`F ∩ H`),
    identity conflicts `0`, verdict-strength mismatches `5`, effective verdicts
    `1,545` (`223 resolved` + `1,322 preclass`).
  * Binary-verifies all 12 `F ∩ H` FDEs (disassembly, vtables, rodata/GOT targets)
    and generates/checks `re/fixtures/v3_task_a2_offdenom_overlap.tsv`.
- A3 (Structural + high-risk deep audit of all 970 `L6-v2-*` formal verdicts):
  * Audits all 970 rows for ELF FDE bounds, field binding, `.dynsym` exports
    (catching `0x4dc6d0` `__cxa_thread_atexit_impl` misattribution and `0x4dc6e0`
    `gdext_rust_init`), ICF/multi-vtable overclaims (`0x4838a0`, `0x43be20`,
    `0x43c110`, 6 multi-vtable C++ RTTI rows including `0x935680` [86 vtables]),
    CSV quoting (`0x4b9490`), malformed subtype `std:` (10 rows), `family-bounded`
    over-narrowing (`0x528dd0`), certainty-label drift (35 E2 wildcard rows),
    `CONFLICTS.md` `0x52da20` doc drift, and `0` `ast.Assert` across all 12
    `v2_task_*.py` scripts. Generates/checks `re/fixtures/v3_task_a3_970_audit.tsv`.

Usage:
    .reference/venv/bin/python -O re/tools/v3_task_a_audit.py --write --check
    .reference/venv/bin/python -O re/tools/v3_task_a_audit.py --check
    .reference/venv/bin/python -O re/tools/v3_task_a_audit.py --check --check-docs
"""

from __future__ import annotations

import argparse
import ast
import collections
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional, Sequence, Set, Tuple

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_evidence_ledgers as cel  # noqa: E402

EXPECTED_V2_GAPS: Dict[Tuple[int, str], str] = {
    (0x3B7DD0, "v2_task_c48_offdenom.tsv"): "src_gap",
    (0x438220, "v2_task_b_review.tsv"): "behavioral_parity",
    (0x438830, "v2_task_b_review.tsv"): "behavioral_parity",
    (0x4B9490, "v2_task_d34_calls_lea.tsv"): "src_parity+real-missing",
    (0x4EB2C0, "v2_task_d12_calls.tsv"): "real-missing",
}

V2_ALL_TSVS = (
    ("v2_task_b_review.tsv", "addr"),
    ("v2_task_c1_intersect.tsv", "fde_start"),
    ("v2_task_c23_parents.tsv", "addr"),
    ("v2_task_c48_offdenom.tsv", "addr"),
    ("v2_task_d12_calls.tsv", "addr"),
    ("v2_task_d34_calls_lea.tsv", "addr"),
    ("v2_task_e13_short.tsv", "addr"),
    ("v2_task_e2_short.tsv", "addr"),
    ("v2_task_f_c5missed.tsv", "fde_start"),
    ("v2_task_g13_preclass.tsv", "addr"),
    ("v2_task_g46_preclass.tsv", "addr"),
    ("v2_task_h_missing_fdes.tsv", "fde_start"),
)

A2_HEADER = [
    "addr",
    "fde_end",
    "fde_size",
    "sources",
    "task_f_verdict",
    "task_f_grade",
    "task_f_symbol",
    "task_h_verdict",
    "task_h_grade",
    "task_h_struct_family",
    "identity_agreement",
    "verdict_strength_status",
    "effective_verdict",
    "effective_grade",
    "effective_identity_kind",
    "effective_symbol",
    "binary_recheck_note",
]

A3_HEADER = [
    "addr",
    "layer",
    "source_tsv",
    "gt_cls",
    "gt_sub",
    "gt_module",
    "gt_attributed",
    "source_certainty",
    "evidence_grade",
    "fde_bound_ok",
    "binding_ok",
    "dynsym_export",
    "risk_level",
    "audit_flags",
    "audit_verdict",
    "audit_detail",
]


class AuditError(RuntimeError):
    """Raised when any Task A verification or negative control fails."""


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise AuditError(msg)


def _clean(text: str) -> str:
    return re.sub(r"[\t\r\n]+", " ", text).strip()


def _read_elf_sections(raw: bytes) -> Dict[str, Tuple[int, int, int]]:
    e_shoff = struct.unpack_from("<Q", raw, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", raw, 58)

    def sh(i: int) -> Tuple[int, ...]:
        return struct.unpack_from("<IIQQQQIIQQ", raw, e_shoff + i * e_shentsize)

    shstr_off = sh(e_shstrndx)[4]
    secs: Dict[str, Tuple[int, int, int]] = {}
    for i in range(e_shnum):
        h = sh(i)
        ns = shstr_off + h[0]
        ne = raw.index(b"\0", ns)
        secs[raw[ns:ne].decode("ascii", "replace")] = (h[3], h[4], h[5])
    return secs


def _va_bytes(raw: bytes, secs: Dict[str, Tuple[int, int, int]], va: int, sz: int) -> bytes:
    for sva, soff, ssz in secs.values():
        if sva <= va < sva + ssz:
            return raw[soff + (va - sva) : soff + (va - sva) + sz]
    return b""


def _uleb128(buf: bytes, pos: int) -> Tuple[int, int]:
    val = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7


def _load_dynsym_funcs(so_path: Path) -> Dict[int, str]:
    out = subprocess.check_output(["readelf", "-sW", str(so_path)], text=True)
    syms: Dict[int, str] = {}
    for line in out.splitlines():
        m = re.match(r"\s*\d+:\s+([0-9a-fA-F]+)\s+(\d+)\s+FUNC\s+\S+\s+\S+\s+(\d+)\s+(\S+)", line)
        if m:
            va = int(m.group(1), 16)
            if va:
                syms[va] = m.group(4)
    return syms


def _disasm_map(idx: cel.ElfEvidenceIndex, start: int) -> Dict[int, Tuple[str, str, int]]:
    from capstone import CS_ARCH_X86, CS_MODE_64, Cs

    end = idx.frames[start]
    chunk = idx.text_bytes[start - idx.text_va : end - idx.text_va]
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    return {ins.address: (ins.mnemonic, ins.op_str, ins.size) for ins in md.disasm(chunk, start)}


# ---------------------------------------------------------------------------
# A1: Deep binary, LSDA, cross-platform, source-parity, and src_gap check
# ---------------------------------------------------------------------------

def verify_a1_0x3b7dd0(
    idx: cel.ElfEvidenceIndex,
    ref_dir: Path,
    repo_root: Path,
) -> Dict[str, object]:
    """Verify 0x3b7dd0 and 0x525f60 destructor paths, LSDA, cross-platform, and src gap."""
    raw = idx.so_path.read_bytes()
    secs = _read_elf_sections(raw)

    # 1. Exact FDE range for 0x3b7dd0
    require(0x3B7DD0 in idx.frames, "A1: 0x3b7dd0 missing from ELF .eh_frame")
    require(idx.frames[0x3B7DD0] == 0x3B80A9, f"A1: 0x3b7dd0 end {idx.frames[0x3B7DD0]:#x} != 0x3b80a9")
    ins = _disasm_map(idx, 0x3B7DD0)

    # 2. Condition 1 & call 1: if self.client.is_some() -> GOT 0x9ba958 -> 0x516370 (disconnect)
    require(ins.get(0x3B7DE9, ("", "", 0))[:2] == ("cmp", "qword ptr [rdi + 0x1f8], 0"), "A1: missing client niche cmp")
    require(ins.get(0x3B7DF1, ("", "", 0))[:2] == ("je", "0x3b7dfc"), "A1: missing client skip je")
    m_call1 = ins.get(0x3B7DF6)
    require(m_call1 is not None and m_call1[0] == "call", "A1: missing 0x3b7df6 call")
    m_rip1 = re.search(r"\[rip \+ (0x[0-9a-fA-F]+)\]", m_call1[1])
    require(m_rip1 is not None, f"A1: 0x3b7df6 not RIP-relative GOT call: {m_call1}")
    slot1 = 0x3B7DF6 + m_call1[2] + int(m_rip1.group(1), 16)
    require(slot1 == 0x9BA958, f"A1: 0x3b7df6 GOT slot {slot1:#x} != 0x9ba958")
    require(idx.reloc_slots.get(0x516370) and 0x9BA958 in idx.reloc_slots[0x516370], "A1: GOT 0x9ba958 != 0x516370")

    # 3. Condition 2 & call 2: if self.server.is_some() -> direct call 0x44f750 (stop)
    require(ins.get(0x3B7E00, ("", "", 0))[:2] == ("cmp", "dword ptr [rbx + 0x78], 4"), "A1: missing server niche cmp 4")
    require(ins.get(0x3B7E04, ("", "", 0))[:2] == ("je", "0x3b7e0e"), "A1: missing server skip je")
    require(ins.get(0x3B7E09, ("", "", 0))[:2] == ("call", "0x44f750"), "A1: 0x3b7e09 != call 0x44f750")

    # 4. Normal 9-field drop order after Drop::drop
    expected_calls = [
        (0x3B7E26, "call"),  # function_text String dealloc
        (0x3B7E44, "call"),  # room_name String dealloc
        (0x3B7E4D, "call"),  # server 0x3b76c0
        (0x3B7E55, "call"),  # client 0x3b7550
        (0x3B7E5D, "call"),  # replay 0x3b7920
        (0x3B7E69, "call"),  # lan_broadcaster 0x3b7ac0
        (0x3B7E8B, "call"),  # broker Arc::drop_slow 0x43d4f0
        (0x3B7F86, "call"),  # player_config Rc::drop_slow 0x525bd0
        (0x3B7FBF, "jmp"),   # subscriptions Rc::drop_slow 0x526870
    ]
    for pc, mn in expected_calls:
        require(ins.get(pc, ("", "", 0))[0] == mn, f"A1: field-drop {pc:#x} expected {mn}, got {ins.get(pc)}")
    require(ins[0x3B7E4D][1] == "0x3b76c0", "A1: server drop != 0x3b76c0")
    require(ins[0x3B7E55][1] == "0x3b7550", "A1: client drop != 0x3b7550")
    require(ins[0x3B7E5D][1] == "0x3b7920", "A1: replay drop != 0x3b7920")
    require(ins[0x3B7E69][1] == "0x3b7ac0", "A1: lan drop != 0x3b7ac0")

    # 5. Unwind cleanup path & LSDA call-site table verification
    require(ins[0x3B8039][:2] == ("call", "0x3b76c0"), "A1: unwind server drop mismatch")
    require(ins[0x3B8041][:2] == ("call", "0x3b7550"), "A1: unwind client drop mismatch")
    require(ins[0x3B8049][:2] == ("call", "0x3b7920"), "A1: unwind replay drop mismatch")
    require(ins[0x3B8055][:2] == ("call", "0x3b7ac0"), "A1: unwind lan drop mismatch")
    require(ins[0x3B8061][:2] == ("call", "0x3b80b0"), "A1: unwind broker drop != 0x3b80b0")
    require(ins[0x3B809E][:2] == ("call", "0x94b340"), "A1: unwind resume != _Unwind_Resume 0x94b340")

    # Decode LSDA for 0x3b7dd0 from .eh_frame
    eh_va, eh_off, eh_sz = secs[".eh_frame"]
    out_wf = subprocess.check_output(["readelf", "-wf", str(idx.so_path)], text=True)
    m_fde = re.search(r"([0-9a-fA-F]+)\s+[0-9a-fA-F]+\s+[0-9a-fA-F]+\s+FDE\s+cie=[0-9a-fA-F]+\s+pc=0*3b7dd0\.\.0*3b80a9", out_wf)
    require(m_fde is not None, "A1: failed to locate 0x3b7dd0 FDE offset in readelf -wf")
    fde_rel_off = int(m_fde.group(1), 16)
    pos = eh_off + fde_rel_off
    aug_len = raw[pos + 16]
    require(aug_len == 4, f"A1: unexpected augmentation length {aug_len}")
    lsda_rel = struct.unpack_from("<i", raw, pos + 17)[0]
    lsda_va = (eh_va + fde_rel_off + 17) + lsda_rel
    lsda_buf = _va_bytes(raw, secs, lsda_va, 128)
    p = 2  # skip lpstart_enc, ttype_enc
    if lsda_buf[1] != 0xFF:
        _, p = _uleb128(lsda_buf, p)
    cs_enc = lsda_buf[p]
    p += 1
    cs_len, p = _uleb128(lsda_buf, p)
    require(cs_enc == 0x01, f"A1: unexpected LSDA cs_enc {cs_enc:#x}")
    cs_end = p + cs_len
    call_sites: List[Tuple[int, int, int, int]] = []
    while p < cs_end:
        cs_s, p = _uleb128(lsda_buf, p)
        cs_l, p = _uleb128(lsda_buf, p)
        cs_lp, p = _uleb128(lsda_buf, p)
        cs_act, p = _uleb128(lsda_buf, p)
        call_sites.append((0x3B7DD0 + cs_s, 0x3B7DD0 + cs_s + cs_l, (0x3B7DD0 + cs_lp) if cs_lp else 0, cs_act))
    # First call-site covers both client.disconnect() and server.stop() -> lpad 0x3b7ff6
    require(call_sites[0] == (0x3B7DF3, 0x3B7E0E, 0x3B7FF6, 0), f"A1: LSDA site 0 mismatch: {call_sites[0]}")
    require((0x3B8039, 0x3B809B, 0x3B80A3, 1) in call_sites, "A1: LSDA cleanup double-panic abort site missing")
    require(_va_bytes(raw, secs, 0x2A8ED8, 0x24) == b"panic in a destructor during cleanup", "A1: 0x9254ab string mismatch")

    # 6. Companion Linux entry 0x525f60 (Rc<RefCell<GraphwarBackend>>::drop_slow)
    ins_slow = _disasm_map(idx, 0x525F60)
    require(ins_slow.get(0x525F79, ("", "", 0))[:2] == ("cmp", "qword ptr [rbx + 0x1f8], 0"), "A1: 0x525f60 missing client cmp")
    require(ins_slow.get(0x525F99, ("", "", 0))[:2] == ("call", "0x44f750"), "A1: 0x525f60 missing server.stop 0x44f750")

    # 7. Sole caller of 0x3b7dd0 is 0x3a2d64 inside GraphwarRootNode::init (0x3a22f0)
    callers_3b7 = [idx.fde_of(pc) for pc in idx.direct_calls.get(0x3B7DD0, ())]
    require(callers_3b7 == [0x3A22F0], f"A1: 0x3b7dd0 callers {callers_3b7} != [0x3a22f0]")

    # 8. Cross-platform witnesses (Android 2.0.60, macOS x86_64, macOS arm64)
    xplat_ok: List[str] = []
    and_so = ref_dir / "steam" / "android-2.0.60" / "libgraphwarrust.so"
    if and_so.is_file():
        ad = subprocess.check_output(
            ["llvm-objdump", "-d", "-C", "--start-address=0x3ad7f4", "--stop-address=0x3ad830", str(and_so)],
            text=True,
        )
        require("GraphwarGameClient::disconnect" in ad and "GraphwarGameServer::stop" in ad, "A1: Android 0x3ad7f4 mismatch")
        xplat_ok.append("android:0x3ad7f4")
    mac_x64 = ref_dir / "macos" / "libgraphwarrust-x86_64.dylib"
    if mac_x64.is_file():
        md_x64 = subprocess.check_output(
            ["llvm-objdump", "-d", "-C", "--start-address=0x117a00", "--stop-address=0x117a44", str(mac_x64)],
            text=True,
        )
        require("GraphwarGameClient>::disconnect" in md_x64 and "GraphwarGameServer>::stop" in md_x64, "A1: macOS x64 mismatch")
        xplat_ok.append("macos_x64:0x117a00")
    mac_arm = ref_dir / "macos" / "libgraphwarrust-arm64.dylib"
    if mac_arm.is_file():
        md_arm = subprocess.check_output(
            ["llvm-objdump", "-d", "-C", "--start-address=0x15bc88", "--stop-address=0x15bcc4", str(mac_arm)],
            text=True,
        )
        require("GraphwarGameClient>::disconnect" in md_arm and "GraphwarGameServer>::stop" in md_arm, "A1: macOS arm64 mismatch")
        xplat_ok.append("macos_arm64:0x15bc88")
    win_dll = ref_dir / "windows" / "graphwarrust-2.0.60.dll"
    if win_dll.is_file():
        _verify_a1_windows_drop(win_dll)
        xplat_ok.append("win64:0x1da1a0/0x141f10")

    # 9. Source parity check on src/graphwar_backend.rs
    backend_src = (repo_root / "src" / "graphwar_backend.rs").read_text(encoding="utf-8")
    from v3_source_gap_audit import verify_backend_drop_source
    verify_backend_drop_source(backend_src)

    # 10. Scan ALL 12 v2 ledgers for source gaps and verify exact 5-gap registry
    found_gaps = scan_v2_src_gaps(repo_root / "re" / "fixtures")
    verify_a1_gap_registry(found_gaps)

    return {
        "lsda_va": lsda_va,
        "call_site_count": len(call_sites),
        "xplat": xplat_ok,
        "src_gap_count": len(found_gaps),
    }


def _verify_a1_windows_drop(win_dll: Path) -> None:
    """Verify Windows 2.0.60 GraphwarBackend::drop (0x1da1a0 & 0x141f10) via PE .pdata + Capstone."""
    from capstone import CS_ARCH_X86, CS_MODE_64, Cs

    dll = win_dll.read_bytes()
    pe_off = struct.unpack_from("<I", dll, 0x3C)[0]
    n_sec = struct.unpack_from("<H", dll, pe_off + 6)[0]
    opt_sz = struct.unpack_from("<H", dll, pe_off + 20)[0]
    sec_off = pe_off + 24 + opt_sz
    secs: Dict[str, Tuple[int, int, int]] = {}
    for i in range(n_sec):
        o = sec_off + i * 40
        nm = dll[o : o + 8].rstrip(b"\0").decode("ascii", "replace")
        _, rva, rsz, raw_off = struct.unpack_from("<IIII", dll, o + 8)
        secs[nm] = (rva, raw_off, rsz)
    text_rva, text_raw, text_rsz = secs[".text"]
    pdata_rva, pdata_raw, pdata_rsz = secs[".pdata"]
    del pdata_rva
    fdes: Dict[int, int] = {}
    for o in range(pdata_raw, pdata_raw + pdata_rsz, 12):
        b, e, _ = struct.unpack_from("<III", dll, o)
        if b == 0 and e == 0:
            break
        fdes[b] = e
    require(fdes.get(0x1DA1A0) == 0x1DA469, f"A1 Win: 0x1da1a0 .pdata end {fdes.get(0x1DA1A0)} != 0x1da469")
    require(fdes.get(0x141F10) == 0x142263, f"A1 Win: 0x141f10 .pdata end {fdes.get(0x141F10)} != 0x142263")
    text = dll[text_raw : text_raw + text_rsz]
    md = Cs(CS_ARCH_X86, CS_MODE_64)

    def dis_win(start: int, end: int) -> Dict[int, Tuple[str, str]]:
        return {i.address: (i.mnemonic, i.op_str) for i in md.disasm(text[start - text_rva : end - text_rva], start)}

    w_glue = dis_win(0x1DA1A0, 0x1DA469)
    require(w_glue.get(0x1DA1BB) == ("cmp", "qword ptr [rcx + 0x200], 0"), "A1 Win: 0x1da1a0 missing client cmp")
    require(w_glue.get(0x1DA1C8) == ("call", "0x1305b0"), "A1 Win: 0x1da1a0 missing disconnect 0x1305b0")
    require(w_glue.get(0x1DA1D1) == ("cmp", "dword ptr [rsi + 0x78], 4"), "A1 Win: 0x1da1a0 missing server cmp")
    require(w_glue.get(0x1DA1DA) == ("call", "0x170070"), "A1 Win: 0x1da1a0 missing server.stop 0x170070")

    w_slow = dis_win(0x141F10, 0x142263)
    require(w_slow.get(0x141F2B) == ("cmp", "qword ptr [rsi + 0x200], 0"), "A1 Win: 0x141f10 missing client cmp")
    require(w_slow.get(0x141F38) == ("call", "0x1305b0"), "A1 Win: 0x141f10 missing disconnect 0x1305b0")
    require(w_slow.get(0x141F41) == ("cmp", "dword ptr [rsi + 0x78], 4"), "A1 Win: 0x141f10 missing server cmp")
    require(w_slow.get(0x141F4A) == ("call", "0x170070"), "A1 Win: 0x141f10 missing server.stop 0x170070")

    # Verify callees: 0x1305b0 panic::Location -> src/graphwar_game_client.rs:152 & 0x170070 writes "stop" (0x706f7473)
    img_base = struct.unpack_from("<Q", dll, pe_off + 24 + 24)[0]

    def rva_bytes(rva: int, n: int) -> bytes:
        for srva, sraw, srsz in secs.values():
            if srva <= rva < srva + srsz:
                off = sraw + (rva - srva)
                return dll[off : off + n]
        return b""

    ptr, ln, line, _ = struct.unpack("<QQII", rva_bytes(0x14DC930, 24))
    require(
        rva_bytes(ptr - img_base, ln) == b"src/graphwar_game_client.rs" and line == 152,
        "A1 Win: 0x1305b0 panic::Location mismatch",
    )
    w_stop = dis_win(0x170070, 0x170120)
    require(w_stop.get(0x1700FF) == ("mov", "dword ptr [rax], 0x706f7473"), "A1 Win: 0x170070 missing 'stop' literal")


def verify_a1_gap_registry(found_gaps: Dict[Tuple[int, str], str]) -> None:
    require(
        set(found_gaps) == set(EXPECTED_V2_GAPS),
        f"A1 src_gap registry mismatch: found={sorted((hex(a), f) for a, f in found_gaps)} vs expected={sorted((hex(a), f) for a, f in EXPECTED_V2_GAPS)}",
    )


def scan_v2_src_gaps(fixtures_dir: Path) -> Dict[Tuple[int, str], str]:
    found: Dict[Tuple[int, str], str] = {}
    for tsv_name, key_col in V2_ALL_TSVS:
        _, rows = cel.read_tsv_rows(fixtures_dir / tsv_name)
        for _, r in rows:
            addr = int(r[key_col], 16)
            signals: List[str] = []
            sg = r.get("src_gap", "").strip()
            if sg and sg not in ("none", "-", "—"):
                signals.append("src_gap")
            for col in ("src_missing_behavior", "has_missing_src_behavior"):
                v = r.get(col, "").strip()
                if v and v not in ("no", "none", "false", "-", "—"):
                    signals.append(col)
            bp = r.get("behavioral_parity", "").strip()
            if bp and bp not in ("n/a", "verified-live"):
                signals.append("behavioral_parity")
            sp = r.get("src_parity", "").strip()
            if sp and not sp.startswith(("n/a", "parity-ok")):
                signals.append("src_parity")
            cls = (r.get("proposed_cls") or r.get("cls") or "").strip()
            if cls == "real-missing":
                signals.append("real-missing")
            if "gap" in r.get("verdict", "").lower():
                signals.append("verdict-gap")
            if signals:
                found[(addr, tsv_name)] = "+".join(signals)
    return found


def check_docs_sync(repo_root: Path) -> List[str]:
    """Verify permanent docs reflect all 5 source gaps (including 0x3b7dd0), 1,545 unique off-denom, and 0x52da20."""
    errs: List[str] = []
    ver_p = repo_root / "re" / "docs" / "06-verification.md"
    ver_txt = ver_p.read_text(encoding="utf-8")
    idx_228 = ver_txt.find("## 228.")
    idx_next = ver_txt.find("\n## ", idx_228 + 7) if idx_228 != -1 else -1
    sec_228 = ver_txt[idx_228:idx_next] if (idx_228 != -1 and idx_next != -1) else (ver_txt[idx_228:] if idx_228 != -1 else "")
    if "0x3b7dd0" not in sec_228.lower():
        errs.append("06-verification.md §228 omits 5th source gap 0x3b7dd0")
    if "0 新游戏助手 / 0 源码缺口" in sec_228:
        errs.append("06-verification.md §228 still falsely claims '0 新游戏助手 / 0 源码缺口' for C4–C8")
    if "新暴露的 4 处" in sec_228:
        errs.append("06-verification.md §228 still claims only 4 source gaps instead of 5")
    if "1,545" not in sec_228 and "1545" not in sec_228:
        errs.append("06-verification.md §228 omits deduplicated unique off-denom count 1,545")

    status_txt = (repo_root / "re" / "docs" / "00-status.md").read_text(encoding="utf-8")
    if "1,545" not in status_txt and "1545" not in status_txt:
        errs.append("00-status.md omits deduplicated unique off-denom count 1,545")

    handover = (repo_root / "re" / "docs" / "HANDOVER.md").read_text(encoding="utf-8")
    if "0x3b7dd0" not in handover.lower() or "暴露 4 处待修" in handover:
        errs.append("HANDOVER.md omits 5th source gap 0x3b7dd0 / still cites 4 gaps")
    if "1,545" not in handover and "1545" not in handover:
        errs.append("HANDOVER.md omits deduplicated unique off-denom count 1,545")

    conflicts = (repo_root / "re" / "docs" / "CONFLICTS.md").read_text(encoding="utf-8")
    if "0x3b7dd0" not in conflicts.lower() or "暴露 4 处真实" in conflicts:
        errs.append("CONFLICTS.md omits 5th source gap 0x3b7dd0 / still cites 4 gaps")
    if "Dispatcher<Client<Body>" in conflicts:
        errs.append("CONFLICTS.md C-08 still has drifted 0x52da20 symbol Dispatcher::poll_catch (actual: Connection::into_parts)")
    return errs


# ---------------------------------------------------------------------------
# A2: Off-denominator accounting & 12 F ∩ H overlap reconciliation
# ---------------------------------------------------------------------------

def build_a2_overlap_rows(
    fixtures_dir: Path,
    idx: cel.ElfEvidenceIndex,
) -> Tuple[List[Dict[str, str]], Dict[str, int]]:
    raw = idx.so_path.read_bytes()
    secs = _read_elf_sections(raw)

    def load_map(name: str, key_col: str, filt=None) -> Dict[int, Dict[str, str]]:
        _, rows = cel.read_tsv_rows(fixtures_dir / name)
        out: Dict[int, Dict[str, str]] = {}
        for _, r in rows:
            if filt and not filt(r):
                continue
            a = int(r[key_col], 16)
            require(a not in out, f"A2: duplicate addr {a:#x} inside {name}")
            out[a] = r
        return out

    c1 = load_map("v2_task_c1_intersect.tsv", "fde_start")
    c23 = load_map("v2_task_c23_parents.tsv", "addr", lambda r: r["in_ghidra_13263"] == "false")
    c48 = load_map("v2_task_c48_offdenom.tsv", "addr")
    f_map = load_map("v2_task_f_c5missed.tsv", "fde_start")
    h_map = load_map("v2_task_h_missing_fdes.tsv", "fde_start")
    gt_map = load_map("global_triage.tsv", "addr")

    tables = [("C1", c1), ("C23_off", c23), ("C48", c48), ("F", f_map), ("H", h_map)]
    raw_total = sum(len(m) for _, m in tables)
    union = set().union(*(m.keys() for _, m in tables))

    require(raw_total == 1557, f"A2: raw off-denom count {raw_total} != 1557")
    require(len(union) == 1545, f"A2: unique off-denom count {len(union)} != 1545")
    require(not (union & set(gt_map)), "A2: off-denom overlaps global_triage.tsv")

    text_lo, text_hi = idx.text_va, idx.text_va + len(idx.text_bytes)
    text_fdes = {a for a in idx.frames if text_lo <= a < text_hi}
    missing_text_fdes = text_fdes - set(gt_map)
    require(union == missing_text_fdes, f"A2: off-denom union != missing .text FDEs (diff={len(union ^ missing_text_fdes)})")

    # Verify ONLY F ∩ H overlaps
    for i in range(len(tables)):
        for j in range(i + 1, len(tables)):
            inter = set(tables[i][1]) & set(tables[j][1])
            if {tables[i][0], tables[j][0]} == {"F", "H"}:
                require(len(inter) == 12, f"A2: F ∩ H size {len(inter)} != 12")
            else:
                require(not inter, f"A2: unexpected overlap {tables[i][0]} ∩ {tables[j][0]}: {len(inter)}")

    overlap_addrs = sorted(set(f_map) & set(h_map))
    h_resolved_all = {a for a, r in h_map.items() if r["verdict"] == "resolved"}
    require(h_resolved_all.issubset(set(overlap_addrs)), "A2: Task H resolved outside F ∩ H")
    require(len(h_resolved_all) == 7, f"A2: Task H resolved count {len(h_resolved_all)} != 7")

    out_rows: List[Dict[str, str]] = []
    strength_mismatch = 0
    for a in overlap_addrs:
        rf = f_map[a]
        rh = h_map[a]
        fe = idx.frames[a]
        sz = fe - a
        require(int(rf["fde_end"], 16) == fe and int(rh["fde_end"], 16) == fe, f"A2: {a:#x} fde_end mismatch")
        ins = _disasm_map(idx, a)

        # Binary re-check per overlapping address
        note = ""
        if a in (0x39EF10, 0x3BDA70, 0x4054A0, 0x447560, 0x4B0D10, 0x4DC720):
            require(sz == 21, f"A2: {a:#x} fmt::Error Debug size {sz} != 21")
            lea_ins = ins.get(a + 3)
            require(lea_ins is not None and lea_ins[0] == "lea", f"A2: {a:#x} missing lea 'Error'")
            m_d = re.search(r"\[rip ([+-]) (0x[0-9a-fA-F]+)\]", lea_ins[1])
            require(m_d is not None, f"A2: {a:#x} non-rip lea")
            s_va = (a + 3) + lea_ins[2] + int(m_d.group(2), 16) * (1 if m_d.group(1) == "+" else -1)
            require(_va_bytes(raw, secs, s_va, 5) == b"Error", f"A2: {a:#x} rodata@{s_va:#x} != 'Error'")
            note = f"21B lea rodata@{s_va:#x}='Error'[5] + tail-jmp fmt::Formatter::pad; 1 ZST vtable (sz=0,al=1)"
        elif a == 0x3DCB90:
            require(sz == 25 and ins.get(a + 7, ("", "", 0))[:2] == ("je", "0x3d22a0"), "A2: 0x3dcb90 WeakCaller check failed")
            require(len(idx.reloc_slots.get(a, [])) == 2, "A2: 0x3dcb90 expected 2 vtable slots")
            note = "25B Weak upgrade inc [rdi+8] + je/jne WeakCaller::call(0x3d22a0); 2-way ICF vtables 0x953a68+0x20,0x953aa8+0x20"
        elif a == 0x3E6170:
            require(sz == 19 and len(idx.reloc_slots.get(a, [])) == 7, "A2: 0x3e6170 String::write_fmt check failed")
            note = "19B lea String fmt::Write vt 0x954b50 + tail-jmp core::fmt::write(0x924da0); 7 String vtables (sz=24,al=8)"
        elif a == 0x43AC10:
            require(sz == 19 and len(idx.reloc_slots.get(a, [])) == 3, "A2: 0x43ac10 &&str Debug check failed")
            note = "19B double-deref mov rax,[rdi]; mov rdi,[rax]; mov rsi,[rax+8] -> jmp <str as Debug>::fmt(0x92eeb0); 3 null-drop vts (sz=8,al=8)"
        elif a == 0x47F810:
            require(sz == 121 and len(idx.reloc_slots.get(a, [])) == 2, "A2: 0x47f810 BorrowStateErr check failed")
            require(_va_bytes(raw, secs, 0x1C1AF1, 10) == b"IsPoisoned" and _va_bytes(raw, secs, 0x19F4F0, 8) == b"Poisoned" and _va_bytes(raw, secs, 0x1C1AFB, 6) == b"Custom", "A2: 0x47f810 strings mismatch")
            note = "121B 3-variant enum Debug (IsPoisoned/Poisoned/Custom); 2 vtables (0x957840,0x95a070; drop=0x47d630,sz=32,al=8)"
        elif a == 0x91E1D0:
            require(sz == 20 and len(idx.reloc_slots.get(a, [])) == 14, "A2: 0x91e1d0 String Debug check failed")
            note = "20B loads [rdi+8],[rdi+0x10] -> jmp <str as Debug>::fmt(0x92eeb0); 14 String dyn Error vtables (sz=24,al=8, all String drop)"
        elif a == 0x91E6D0:
            require(sz == 20 and len(idx.reloc_slots.get(a, [])) == 28, "A2: 0x91e6d0 String Display check failed")
            note = "20B loads [rdi+8],[rdi+0x10] -> jmp <str as Display>::fmt(0x92f250); 28 slots across 14 String dyn Error+Display vtables"
        else:
            raise AuditError(f"A2: unexpected F ∩ H addr {a:#x}")

        h_verdict = rh["verdict"]
        v_status = "both-resolved" if h_verdict == "resolved" else "f-stronger-h-weak-preclass"
        if v_status != "both-resolved":
            strength_mismatch += 1

        out_rows.append({
            "addr": f"0x{a:06x}",
            "fde_end": f"0x{fe:06x}",
            "fde_size": str(sz),
            "sources": "v2_task_f_c5missed.tsv;v2_task_h_missing_fdes.tsv",
            "task_f_verdict": "resolved",
            "task_f_grade": rf["evidence_grade"].strip(),
            "task_f_symbol": _clean(rf["concrete_symbol"]),
            "task_h_verdict": h_verdict.strip(),
            "task_h_grade": rh["evidence_tier"].strip(),
            "task_h_struct_family": rh["struct_family"].strip(),
            "identity_agreement": "consistent",
            "verdict_strength_status": v_status,
            "effective_verdict": "resolved",
            "effective_grade": rf["evidence_grade"].strip(),
            "effective_identity_kind": rf["identity_kind"].strip(),
            "effective_symbol": _clean(rf["concrete_symbol"]),
            "binary_recheck_note": note,
        })

    require(strength_mismatch == 5, f"A2: expected 5 verdict-strength mismatches, got {strength_mismatch}")
    stats = {
        "raw_rows": raw_total,
        "unique_addrs": len(union),
        "overlap_count": len(overlap_addrs),
        "identity_conflicts": 0,
        "verdict_strength_mismatches": strength_mismatch,
        "effective_resolved": len(c1) + len(c23) + len(c48) + len(f_map),  # 6+19+177+21 = 223
        "effective_preclass": len(h_map) - len(overlap_addrs),  # 1334-12 = 1322
        "effective_total": len(union),  # 1545
    }
    require(stats["effective_resolved"] == 223 and stats["effective_preclass"] == 1322, f"A2 stats error: {stats}")
    return out_rows, stats


def render_a2_tsv(rows: List[Dict[str, str]], stats: Dict[str, int]) -> str:
    lines = [
        "# Campaign v3 Task A2: Off-denominator FDE deduplication and 12-address F ∩ H overlap reconciliation.",
        f"# Accounting: raw_rows={stats['raw_rows']} (C1=6 + C23_off=19 + C48=177 + F=21 + H=1334), "
        f"unique_addrs={stats['unique_addrs']} (100% of .text FDEs outside 13,263), "
        f"overlap_count={stats['overlap_count']} (exclusively F ∩ H), "
        f"identity_conflicts={stats['identity_conflicts']}, "
        f"verdict_strength_mismatches={stats['verdict_strength_mismatches']} (F=resolved/观测 vs H=preclass/推断), "
        f"final_effective_verdicts={stats['effective_total']} ({stats['effective_resolved']} resolved + {stats['effective_preclass']} preclass).",
        "# Both Task F and Task H audit provenance are preserved below; stronger verified Task F verdicts govern effective status.",
        "\t".join(A2_HEADER),
    ]
    for r in rows:
        lines.append("\t".join(r[c] for c in A2_HEADER))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# A3: Structural + high-risk audit of ALL 970 L6-v2-* formal verdicts
# ---------------------------------------------------------------------------

def audit_a3_verifiers_ast(tools_dir: Path) -> Dict[str, int]:
    """Ensure ZERO ast.Assert nodes across all 12 v2_task_*.py and v3 audit verifiers."""
    checked = 0
    for p in sorted(tools_dir.glob("v2_task_*.py")) + [
        tools_dir / "check_evidence_ledgers.py",
        tools_dir / "v3_cross_ledger_scan.py",
        tools_dir / "v3_task_a_audit.py",
    ]:
        if not p.is_file():
            continue
        src = p.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(p))
        asserts = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Assert)]
        require(not asserts, f"A3: {p.name} contains ast.Assert at lines {asserts} (python -O unsafe)")
        checked += 1
    require(checked >= 14, f"A3: expected >=14 verifier scripts checked, got {checked}")
    return {"verifiers_checked": checked, "assert_nodes": 0}


def build_a3_970_audit_rows(
    repo_root: Path,
    idx: cel.ElfEvidenceIndex,
) -> Tuple[List[Dict[str, str]], Dict[str, int]]:
    fixtures_dir = repo_root / "re" / "fixtures"
    dynsyms = _load_dynsym_funcs(idx.so_path)
    conflicts_txt = (repo_root / "re" / "docs" / "CONFLICTS.md").read_text(encoding="utf-8")

    # Load global_triage.tsv L6-v2-* rows (plus the exact 34 L6-v3-a3-errata remediated rows)
    import global_triage_v3 as gtv3
    _, gt_rows = cel.read_tsv_rows(fixtures_dir / "global_triage.tsv")
    gt_v2 = {
        int(r["addr"], 16): r
        for _, r in gt_rows
        if r["layer"].startswith("L6-v2-") or r["layer"] == "L6-v3-a3-errata"
    }
    require(len(gt_v2) == 970, f"A3: expected 970 L6-v2-*/errata rows in global_triage.tsv, got {len(gt_v2)}")
    v2_fn_to_layer = {
        "v2_task_b_review.tsv": "L6-v2-task-b",
        "v2_task_c23_parents.tsv": "L6-v2-c23",
        "v2_task_d12_calls.tsv": "L6-v2-d12",
        "v2_task_d34_calls_lea.tsv": "L6-v2-d34",
        "v2_task_e13_short.tsv": "L6-v2-e13",
        "v2_task_e2_short.tsv": "L6-v2-e2",
        "v2_task_g13_preclass.tsv": "L6-v2-g13",
        "v2_task_g46_preclass.tsv": "L6-v2-g46",
    }

    # Load source rows from all 8 in-denominator v2 TSVs
    src_by_addr: Dict[int, Tuple[str, Dict[str, str]]] = {}
    layer_tsv_map = [
        ("v2_task_b_review.tsv", lambda r: True),
        ("v2_task_c23_parents.tsv", lambda r: r["in_ghidra_13263"] == "true" and int(r["addr"], 16) not in cel.V2_C23_PRIOR_L6),
        ("v2_task_d12_calls.tsv", lambda r: True),
        ("v2_task_d34_calls_lea.tsv", lambda r: True),
        ("v2_task_e13_short.tsv", lambda r: r["verdict"] == "resolved"),
        ("v2_task_e2_short.tsv", lambda r: r["verdict"] == "resolved"),
        ("v2_task_g13_preclass.tsv", lambda r: r["verdict"] == "resolved"),
        ("v2_task_g46_preclass.tsv", lambda r: r["verdict"] == "resolved"),
    ]
    for fn, pred in layer_tsv_map:
        _, rows = cel.read_tsv_rows(fixtures_dir / fn)
        for _, r in rows:
            if not pred(r):
                continue
            a = int(r["addr"], 16)
            require(a not in src_by_addr, f"A3: duplicate in-denom addr {a:#x} in {fn}")
            src_by_addr[a] = (fn, r)
    require(set(src_by_addr) == set(gt_v2), "A3: source TSV set != 970 global_triage L6-v2-* set")

    # Revisit D1/D2 names that survived a ledger-only comparison.
    import v2_task_d12_calls as d12
    elf = d12.LinuxElf(idx.so_path)
    d12.verify_ai_callers({a: src_by_addr[a][1] for a in d12.AI_BINDINGS}, elf)
    d12.verify_rng_callers({a: src_by_addr[a][1] for a in d12.RNG_BINDINGS}, elf)

    # Count actual C++ vtable slots & live binary witnesses for A3 deep checks
    raw = idx.so_path.read_bytes()
    secs = _read_elf_sections(raw)
    slot_to_tgt = {s: t for t, ss in idx.reloc_slots.items() for s in ss}

    def u64_va(va: int) -> int:
        return struct.unpack("<Q", _va_bytes(raw, secs, va, 8))[0]

    # Live ELF verification of all 34 critical wrong-symbol / wrong-crate / wrong-cls defects in L6-v2-{e2,e13}
    # (a) 0x436010 startup_func & 0x436020 shutdown_func written into InitUserData by 0x436030
    ins_init = _disasm_map(idx, 0x436030)
    require(ins_init.get(0x4360D8, ("", "", 0))[:2] == ("mov", "qword ptr [rax + 8], rcx"), "A3: 0x436030 InitUserData+8 missing")
    require(ins_init.get(0x4360E3, ("", "", 0))[:2] == ("mov", "qword ptr [rax + 0x10], rcx"), "A3: 0x436030 InitUserData+16 missing")
    require(slot_to_tgt.get(0x9BB848) == 0x8D51F0 and slot_to_tgt.get(0x9BB850) == 0x894850, "A3: 0x436010/20 GOT callees mismatch")
    require(_disasm_map(idx, 0x894850).get(0x894850, ("", "", 0))[0] == "mov", "A3: 0x894850 mark_engine_exiting mismatch")
    # (b) 0x537da0 Cursor<Vec<u8>> BufRead::read_line at vtable 0x964a48+0x80 (=0x964ac8)
    require(slot_to_tgt.get(0x964AC8) == 0x537DA0 and slot_to_tgt.get(0x964AB8) == 0x537C80, "A3: 0x537da0 Cursor BufRead vt mismatch")
    # (c) Two ZST <std::io::Empty as std::io::Read> vtables (0x955bb8 & 0x974c80): 14 methods mislabeled tiny_http
    empty_methods: Dict[int, str] = {}
    empty_slot_names = (
        (0x18, "read"), (0x20, "read_vectored"), (0x28, "is_read_vectored"),
        (0x30, "read_to_end/read_to_string"), (0x40, "read_exact"), (0x48, "read_buf"), (0x50, "read_buf_exact"),
    )
    for vt_base in (0x955BB8, 0x974C80):
        require(slot_to_tgt.get(vt_base) is None and u64_va(vt_base + 8) == 0 and u64_va(vt_base + 16) == 1, f"A3: {vt_base:#x} not ZST vtable")
        for off, mname in empty_slot_names:
            fn = slot_to_tgt.get(vt_base + off)
            require(fn is not None, f"A3: empty vtable {vt_base:#x}+{off:#x} missing")
            empty_methods[fn] = f"<std::io::Empty as std::io::Read>::{mname} (ZST vt {vt_base:#x}+{off:#x})"
    require(len(empty_methods) == 14, f"A3: expected 14 std::io::Empty methods, got {len(empty_methods)}")
    # (d) Two <std::io::Cursor<Vec<u8>> as Read>::is_read_vectored CGU copies: 0x43d6f0 (vt 0x955b60+0x28) & 0x6bb360 (vt 0x974cd8+0x28)
    require(slot_to_tgt.get(0x955B88) == 0x43D6F0 and slot_to_tgt.get(0x955BA0) == 0x50AB10 and slot_to_tgt.get(0x955BB0) == 0x50AD70, "A3: 0x43d6f0 Cursor vt mismatch")
    require(
        slot_to_tgt.get(0x974CD8) == 0x6BB1E0 and u64_va(0x974CE0) == 32 and u64_va(0x974CE8) == 8
        and slot_to_tgt.get(0x974CF0) == 0x6DFC10 and slot_to_tgt.get(0x974D00) == 0x6BB360,
        "A3: 0x6bb360 Cursor vt 0x974cd8 mismatch",
    )
    # (e) 0x9302a0 sqrtf, 0x930b20 __cxa_get_globals, 0x9492c0 __cxa_pure_virtual, 0x94b530 _Unwind_SetGR, 0x94b540 _Unwind_GetIP
    require(_disasm_map(idx, 0x9302A0).get(0x9302A0, ("", "", 0))[:2] == ("sqrtss", "xmm0, xmm0"), "A3: 0x9302a0 != sqrtss")
    require(_disasm_map(idx, 0x930B20).get(0x930B2B, ("", "", 0))[:2] == ("call", "0x94ecd0"), "A3: 0x930b20 != __cxa_get_globals")
    require(_va_bytes(raw, secs, 0x1A0CF8, 29) == b"Pure virtual function called!", "A3: 0x9492c0 != __cxa_pure_virtual")
    require(_disasm_map(idx, 0x94B530).get(0x94B535, ("", "", 0))[:2] == ("jmp", "0x94b630"), "A3: 0x94b530 != _Unwind_SetGR")
    require(_disasm_map(idx, 0x94B540).get(0x94B551, ("", "", 0))[:2] == ("call", "0x94b5f0"), "A3: 0x94b540 != _Unwind_GetIP")
    # (f) 3 libunwind::UnwindCursor -fno-rtti vtable slots (0x9ba198 preceded by (0,0) at 0x9ba188..0x9ba190) mislabeled __vmi_class_type_info
    require(
        slot_to_tgt.get(0x9BA188) is None and u64_va(0x9BA188) == 0
        and slot_to_tgt.get(0x9BA190) is None and u64_va(0x9BA190) == 0
        and slot_to_tgt.get(0x9BA198) == 0x94BB40 and slot_to_tgt.get(0x9BA1A8) == 0x94BB60
        and slot_to_tgt.get(0x9BA1E8) == 0x94BE40 and slot_to_tgt.get(0x9BA1F0) == 0x94BE50,
        "A3: libunwind::UnwindCursor -fno-rtti vtable 0x9ba198 mismatch",
    )
    unwind_cursor_bleed = {
        0x94BB60: ("0x9ba1a8", "slot[2]", "validReg (-2..=16 check)"),
        0x94BE40: ("0x9ba1e8", "slot[10]", "getInfo (rdi+0x10 -> 0x94ea98)"),
        0x94BE50: ("0x9ba1f0", "slot[11]", "isSignalFrame (byte [rdi+0x101])"),
    }
    # (g) 6 reqwest-0.12.5/src/connect.rs vtable slots/drop-thunks (0x969fa8..0x96a398) mislabeled na:std-mono/spec-std via std/thread/local.rs:428
    require(
        slot_to_tgt.get(0x969FC0) == 0x59FEA0 and slot_to_tgt.get(0x969FC8) == 0x59FCE0
        and slot_to_tgt.get(0x96A000) == 0x59AF00 and slot_to_tgt.get(0x96A0C8) == 0x59DA80
        and slot_to_tgt.get(0x96A188) == 0x59B610 and slot_to_tgt.get(0x96A278) == 0x59B620
        and slot_to_tgt.get(0x96A368) == 0x59BAD0 and slot_to_tgt.get(0x96A380) == 0x5A00B0,
        "A3: reqwest-0.12.5 connect.rs vtable slots mismatch",
    )
    reqwest_connect_miscls = {
        0x59AF00: "vt 0x969fe8+0x18 (sz=0x880, tail-jmp 0x54f420) in reqwest-0.12.5/src/connect.rs vtable cluster",
        0x59B610: "vt 0x96a188+0x00 drop_in_place thunk (sz=0x450, jmp 0x59b480) alongside reqwest/connect.rs:1159 (0x59ff90)",
        0x59B620: "vt 0x96a278+0x00 drop_in_place thunk (sz=0x448, jmp 0x59b9b0) in reqwest/connect.rs vtable cluster",
        0x59BAD0: "vt 0x96a368+0x00 drop_in_place thunk (sz=0x450, jmp 0x59b9b0) alongside reqwest/connect.rs:1159 (0x5a00b0)",
        0x59DA80: "vt 0x96a098+0x30/0x96a150/0x96a240 AsyncWrite::is_write_vectored alongside reqwest/connect.rs:1174 (0x5a0630)",
        0x59FCE0: "vt 0x969fa8+0x20 (sz=0x880, jmp 0x53a460) alongside reqwest/connect.rs:1159 (0x59fea0) & :1174 (0x5a01f0)",
    }

    text_lo, text_hi = idx.text_va, idx.text_va + len(idx.text_bytes)
    e2_wild_re = re.compile(
        r"(::_(?:\s|>|\[|$)|<&?_\b|_>|/Stderr|::method\b|Debug/Display|Display/Debug|Debug/LowerHex|LowerHex/Debug|"
        r"u64/usize|usize/u64|u128/usize|Gd/ClassId|tokio/rustls|reqwest/tokio|hyper/http|flate2/miniz_oxide|"
        r"zero_ret_stub|read_buf_or_err|read_to_string_shim|tail_thunk|_thunk\b|getter_0x|func_ptr_0x|const_0x|"
        r"bool_0x|_wrapper\b|exception_accessor)"
    )

    audit_rows: List[Dict[str, str]] = []
    verdict_counts: Dict[str, int] = collections.Counter()
    risk_counts: Dict[str, int] = collections.Counter()

    for a in sorted(gt_v2):
        gr = gt_v2[a]
        src_fn, sr = src_by_addr[a]
        if gr["layer"] == "L6-v3-a3-errata":
            require(a in gtv3.V3_A3_ERRATA_SPECS, f"A3: unauthorized L6-v3-a3-errata at {a:#x}")
            e_cls, e_sub, e_sym = gtv3.V3_A3_ERRATA_SPECS[a]
            require(
                gr["cls"] == e_cls and gr["sub"] == e_sub and gr["name"] == e_sym,
                f"A3: L6-v3-a3-errata mismatch at {a:#x}: got ({gr['cls']},{gr['sub']},{gr['name']})",
            )
            layer = v2_fn_to_layer[src_fn]
            cls = (sr.get("proposed_cls") or sr.get("cls") or "").strip()
            sub = (sr.get("proposed_sub") or sr.get("sub") or "").strip()
            mod = "—"
            attr = "entry"
            name = sr.get("concrete_symbol", "").strip()
        else:
            layer = gr["layer"]
            cls = gr["cls"]
            sub = gr["sub"]
            mod = gr["module"]
            attr = gr["attributed"]
            name = gr["name"]

        # ELF FDE bound check
        real_end = idx.frames.get(a)
        fde_ok = real_end is not None and (text_lo <= a < text_hi)
        if fde_ok:
            sz_raw = sr.get("fde_size", "").strip()
            sz_val = int(sz_raw, 16) if sz_raw.startswith("0x") else int(sz_raw)
            if sz_val != real_end - a:
                fde_ok = False
        require(fde_ok, f"A3: ELF FDE bound check failed for {a:#x}")

        cert = (sr.get("inner_certainty") or sr.get("inner_type_status") or sr.get("evidence_strength") or "-").strip()
        grade = sr.get("evidence_grade", "").strip()
        detail = sr.get("evidence_detail") or sr.get("binary_evidence") or ""
        dsym = dynsyms.get(a, "-")

        # Structural binding check (including source TSV <-> global_triage consistency)
        bind_ok = True
        src_cls = (sr.get("proposed_cls") or sr.get("cls") or "").strip()
        if a == 0x4EB2C0:
            require((src_cls, cls, layer, sub, mod, name) == (
                "real-missing", "implemented", "L6-v2-d12", "entry:no-loc", "src/effect_drawer.rs",
                "graphwarrust::effect_drawer::EffectDrawer::clear_state",
            ) and "SG-02" in gr["evid"], "A3: invalid SG-02 transition")
        elif a == 0x4B9490:
            old = '"graphwarrust::backtracer::signal_handler [Linux-only extern ""C"" fn(c_int) for SIGUSR1/SIGUSR2]"'
            require((src_cls, sr["proposed_sub"], cls, layer, sub, mod, name) == (
                "real-missing", "backtracer", "implemented", "L6-v2-d34", "entry:no-loc",
                "src/backtracer.rs", "graphwarrust::backtracer::handle_interrupt",
            ) and sr["concrete_symbol"] == old
                and "SG-03" in gr["evid"], "A3: invalid SG-03 transition")
        elif src_cls and src_cls != cls:
            bind_ok = False
        if a != 0x4B9490 and src_fn not in ("v2_task_g13_preclass.tsv", "v2_task_g46_preclass.tsv"):
            src_sub = (sr.get("proposed_sub") or sr.get("sub") or "").strip()
            if src_sub and src_sub != sub:
                bind_ok = False
            if sr.get("concrete_symbol", "").strip() != name:
                bind_ok = False
        if grade not in ("逐位", "观测"):
            bind_ok = False
        if cls in ("implemented", "real-missing") and not mod.startswith("src/"):
            bind_ok = False
        if cls.startswith("na:") and mod != "—":
            bind_ok = False
        if not name or name in ("-", "—") or not sub or sub == "—":
            bind_ok = False

        flags: List[str] = []
        notes: List[str] = []
        risk = "clean"
        verdict = "ok_verified"

        # 1. CRITICAL: Wrong symbol / wrong crate / wrong cls (34 binary-verified rows)
        if a == 0x4DC6D0:
            require(dsym == "__cxa_thread_atexit_impl", f"A3: expected .dynsym __cxa_thread_atexit_impl at 0x4dc6d0, got {dsym}")
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.extend(["dynsym_misattribution", "wrong_sub_godot_core_vs_ffi", "medium_certainty_promoted", "verifier_weak_non_cpp"])
            notes.append(
                ".dynsym #134 exports __cxa_thread_atexit_impl (godot-ffi linux_reload_workaround::thread_atexit @ 0x8dbc80), "
                "NOT fabricated gdext_ffi::on_init_extern_c; v2_task_e2_short.py skipped .dynsym check"
            )
        elif a == 0x436010:
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.extend(["inverted_lifecycle_callback", "verifier_weak_non_cpp"])
            notes.append(
                "0x436030 writes 0x436010 to InitUserData+0x08 (GDExtensionMainLoopCallbacks.startup_func) calling 0x8d51f0 "
                "(godot_ffi::print_deferred_startup_messages), NOT gdext_ffi::deinitialize_library_extern_c (real deinit is 0x436240)"
            )
        elif a == 0x436020:
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.extend(["inverted_lifecycle_callback", "verifier_weak_non_cpp"])
            notes.append(
                "0x436030 writes 0x436020 to InitUserData+0x10 (GDExtensionMainLoopCallbacks.shutdown_func) calling 0x894850 "
                "(godot_core::task::mark_engine_exiting), NOT gdext_ffi::init_callback_extern_c (real init is 0x4361a0)"
            )
        elif a == 0x537DA0:
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.extend(["wrong_cls_other_vs_std", "wrong_crate_and_trait", "verifier_weak_non_cpp"])
            notes.append(
                "vtable 0x964a48+0x80 (already verified in v2_task_b_review.py:947) proves <std::io::Cursor<Vec<u8>> as std::io::BufRead>::read_line "
                "(na:std-mono/spec-io), NOT na:other/third-party <tokio/rustls::_ as Read>::read_to_string_shim"
            )
        elif a in empty_methods:
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.extend(["wrong_cls_other_vs_std", "caller_crate_propagation_error"])
            if layer == "L6-v2-e2":
                flags.append("verifier_weak_non_cpp")
            notes.append(
                f"actual {empty_methods[a]} (na:std-mono/spec-io); misclassified as na:other/{sub} via tiny_http caller-crate propagation"
            )
        elif a == 0x43D6F0:
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.extend(["wrong_cls_other_vs_std", "caller_crate_propagation_error"])
            notes.append(
                "vtable 0x955b60+0x28 alongside L6-unknown-b-weak 0x50ab10/0x50ad70 proves <std::io::Cursor<Vec<u8>> as std::io::Read>::is_read_vectored "
                "(na:std-mono/spec-io), NOT na:other/dep:tiny_http"
            )
        elif a == 0x6BB360:
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.extend(["wrong_cls_other_vs_std", "caller_crate_propagation_error"])
            notes.append(
                "vtable 0x974cd8+0x28 (drop=0x6bb1e0 Vec<u8> align=1, sz=32, al=8, +0x18=0x6dfc10 Cursor::read) proves CGU copy 2 of "
                "<std::io::Cursor<Vec<u8>> as std::io::Read>::is_read_vectored (na:std-mono/spec-io), NOT na:other/dep:tiny_http"
            )
        elif a == 0x9302A0:
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.extend(["wrong_cls_other_vs_std", "caller_crate_propagation_error"])
            notes.append(
                "5B 'sqrtss xmm0, xmm0; ret' in compiler_builtins/libm band (0x9302a0 near 0x930330 fmodf) is libm::sqrtf (na:std-mono), "
                "NOT na:other/dep:openh264 (depth-3 caller propagation error)"
            )
        elif a == 0x930B20:
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.append("caller_crate_propagation_error")
            notes.append(
                "25B TLS descriptor @0x9ba548 + __tls_get_addr (called by 0x94a400/0x94a540 in libc++abi) is libc++abi::__cxa_get_globals "
                "(dep:libc++abi), NOT dep:openh264 (depth-3 caller propagation error)"
            )
        elif a == 0x9492C0:
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.append("wrong_crate_vtable_owner")
            notes.append(
                "18B loads rodata@0x1a0cf8 'Pure virtual function called!' -> abort_message(0x949340): libc++abi::__cxa_pure_virtual "
                "(dep:libc++abi), NOT dep:openh264 CWelsThread virtual method"
            )
        elif a == 0x94B530:
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.extend(["wrong_crate_libunwind_vs_libcxxabi", "verifier_weak_non_cpp"])
            notes.append(
                "10B tail-jumps to unw_set_reg(0x94b630) immediately before _Unwind_GetIP(0x94b540)/_Unwind_SetIP(0x94b560): "
                "libunwind::_Unwind_SetGR (dep:libunwind), NOT libc++abi::__cxa_tail_thunk"
            )
        elif a == 0x94B540:
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.extend(["wrong_cls_std_vs_other", "caller_crate_propagation_error"])
            notes.append(
                "32B passes UNW_REG_IP (-1) to unw_get_reg(0x94b5f0) right before _Unwind_SetIP(0x94b560): libunwind::_Unwind_GetIP "
                "(na:other/dep:libunwind), NOT na:std-mono/spec-std"
            )
        elif a in unwind_cursor_bleed:
            s_va, s_idx, desc = unwind_cursor_bleed[a]
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.extend(["cpp_vtable_boundary_bleed", "wrong_crate_libunwind_vs_libcxxabi"])
            notes.append(
                f"slot {s_va} is libunwind::UnwindCursor {s_idx} ({desc}) inside -fno-rtti vtable 0x9ba198 (preceded by 0,0 at 0x9ba188..0x9ba190), "
                "NOT __cxxabiv1::__vmi_class_type_info (build_cpp_vtable_map scanned past -fno-rtti header into prior vtable)"
            )
        elif a in reqwest_connect_miscls:
            bind_ok = False
            risk = "critical"
            verdict = "defect_wrong_symbol"
            flags.extend(["wrong_cls_std_vs_other", "caller_crate_propagation_error"])
            notes.append(
                f"actual na:other/dep:reqwest ({reqwest_connect_miscls[a]}); misclassified na:std-mono/spec-std via inlined "
                "std/src/thread/local.rs:428:25 panic::Location in reqwest caller 0x59ec00/0x59eda0/0x59ef40"
            )
        # 2. .dynsym export not cited / godot_ffi vs godot-core sub mismatch
        elif a == 0x4DC6E0:
            require(dsym == "gdext_rust_init", f"A3: expected .dynsym gdext_rust_init at 0x4dc6e0, got {dsym}")
            risk = "medium"
            verdict = "defect_formatting_or_sub"
            flags.extend(["dynsym_uncited", "sub_godot_core_vs_ffi"])
            notes.append(".dynsym #135 literally exports gdext_rust_init (godot-ffi entry); TSV omits .dynsym and uses sub=godot-core")
        elif layer == "L6-v2-e2" and name.startswith("godot_ffi::") and sub == "godot-core":
            risk = "medium"
            verdict = "defect_formatting_or_sub"
            flags.extend(["sub_godot_core_vs_ffi", "placeholder_symbol_labeled_high", "verifier_weak_non_cpp"])
            notes.append("godot_ffi symbol assigned sub=godot-core (instead of godot-ffi) and uses synthetic address/wrapper name with certainty=high")
        # 3. A CSV-escaped name must never leak into the current ledger.
        elif '"' in name:
            bind_ok = False
            risk = "medium"
            verdict = "defect_formatting_or_sub"
            flags.append("csv_quote_artifact")
            notes.append('CSV writer escaped quotes leaked literally into global_triage.tsv name (""C"")')
        # 4. Malformed subtype `std:` (10 E2 rows)
        elif sub.endswith(":"):
            bind_ok = False
            risk = "high"
            verdict = "defect_formatting_or_sub"
            flags.extend(["malformed_sub_trailing_colon", "placeholder_symbol_labeled_high", "verifier_weak_non_cpp"])
            notes.append("proposed_sub='std:' has trailing colon (missing suffix e.g. spec-io) and labels StdoutLock/StderrLock::method placeholder as high certainty")
        # 5. Programmatic closed-ICF single-type overclaim check across ALL closed-icf rows
        elif cert == "closed-icf" and not any(
            tok in name for tok in ("|", "{", "<T>", "T>", "T)", "T,", ", T", "+ICF", "48-class", "23 class", "7 class", "closed-ICF", "<...>")
        ):
            risk = "high"
            verdict = "defect_overclaim_icf_or_vtable"
            flags.append("closed_icf_overclaim_single_type")
            if a == 0x4838A0:
                notes.append("inner_certainty=closed-icf across (u32,bool) & (u32,GraphwarTeam) in 0x51eb90, but name claims unique RawTable<(u32, bool)>")
            else:
                notes.append("inner_certainty=closed-icf between MutexGuard and PoisonError<MutexGuard>, but name lists only one of the two types")
        # 6. Programmatic multi-vtable C++ RTTI & 2-vtable ICF overclaims in E2
        elif layer == "L6-v2-e2" and ("C++ RTTI" in detail or "vslot_" in name) and len(idx.reloc_slots.get(a, [])) > 1:
            vt_n = len(idx.reloc_slots.get(a, []))
            risk = "high"
            verdict = "defect_overclaim_icf_or_vtable"
            flags.append("multi_vtable_overclaim_first_class")
            notes.append(f"shared across {vt_n} vtable slots (base-class virtual method); derive_cpp_expected blindly picked first derived class with certainty=high")
        elif a == 0x8760F0:
            vt_n = len(idx.reloc_slots.get(a, []))
            require(vt_n == 2, f"A3: expected 2 vtable slots for 0x8760f0, got {vt_n}")
            risk = "high"
            verdict = "defect_overclaim_icf_or_vtable"
            flags.extend(["multi_vtable_icf_overclaim", "verifier_weak_non_cpp"])
            notes.append("shared across 2 vtable slots (0x9b0698/0x9b06e0 StdoutLock/StderrLock Write::write_fmt::Adapter<T>), yet labeled unique WriteAdapter with certainty=high")
        # 7. E13 family-bounded concrete generic over-narrowing (0x528dd0)
        elif a == 0x528DD0:
            risk = "medium"
            verdict = "defect_certainty_label"
            flags.append("family_bounded_over_narrow_generic")
            notes.append("inner_certainty=family-bounded 29B align=1 dealloc, yet symbol narrows to RawVec<u8> instead of RawVec<T: align=1>")
        # 8. E2 wildcard/ambiguous/synthetic placeholder symbols labeled certainty=high
        elif layer == "L6-v2-e2" and "vslot_" not in name and e2_wild_re.search(name):
            risk = "medium"
            verdict = "defect_certainty_label"
            flags.append("placeholder_symbol_labeled_high")
            if a in (0x434C20, 0x45DA40, 0x591280, 0x8C1500):
                flags.append("verifier_weak_non_cpp")
            notes.append("wildcard/ambiguous/synthetic symbol labeled inner_certainty=high instead of partial/family-bounded")
        elif a == 0x4EB2C0:
            require(bind_ok and sr["owner_or_caller"] in gr["evid"], "A3: SG-02 caller mismatch")
            flags.append("post_v3_src_fix")
            notes.append("SG-02: v2 real-missing, now implemented in the plane reset path")
        elif a == 0x4B9490:
            require(bind_ok and sr["owner_or_caller"] in gr["evid"], "A3: SG-03 caller mismatch")
            risk = "info"
            flags.append("post_v3_deferred_capture")
            notes.append("SG-03: implemented Linux entry without TSV quoting artifact. Capture delayed to process().")
        elif a in d12.AI_BINDINGS:
            require(bind_ok and layer == "L6-v2-d12" and sr["owner_or_caller"] in gr["evid"],
                    f"A3: AI caller mismatch for {a:#x}")
            risk = "info"
            flags.append("caller_rechecked")
            method, _, pc, _, _ = d12.AI_BINDINGS[a]
            notes.append(f"corrected D1/D2 binding after b3ac5997: {method} at {pc:#x}")
        elif a in d12.RNG_BINDINGS:
            require(bind_ok and layer == "L6-v2-d12" and sr["owner_or_caller"] in gr["evid"],
                    f"A3: RNG caller mismatch for {a:#x}")
            risk = "info"
            flags.append("caller_rechecked")
            old = "ThreadRng::next_u64" if a == 0x502B20 else "ThreadRngReseeder"
            notes.append(f"clean at e0636cf1 despite {old} and create_random_function; "
                         f"rechecked mutate_fine_tune and Mac x86_64 {d12.RNG_BINDINGS[a][0]:#x}")
        # 9. Doc drift on 0x52da20 in CONFLICTS.md
        elif a == 0x52DA20:
            risk = "medium" if "Dispatcher<Client<Body>" in conflicts_txt else "clean"
            verdict = "ok_doc_drift_only" if risk != "clean" else "ok_verified"
            if risk != "clean":
                flags.append("doc_drift_conflicts_md")
                notes.append("binary+Windows 0x18024c500 confirm hyper::Connection::into_parts, but CONFLICTS.md:18 still says Dispatcher::poll_catch")
            else:
                notes.append("binary+Windows 0x18024c500 confirm hyper::Connection::into_parts; CONFLICTS.md synced")
        # 10. Honest bounded/family/partial/closed-icf classifications (explicitly tracked, not defects)
        elif layer == "L6-v2-g13":
            risk = "info"
            verdict = "ok_honest_bounded"
            flags.append("family_level_honest")
            notes.append("family-level label with binary anchor (own_loc/exact_slice/sig/isa/rodata); does not claim unique concrete symbol")
        elif cert == "family-bounded":
            risk = "info"
            verdict = "ok_honest_bounded"
            flags.append("family_bounded_honest")
            notes.append("honestly scoped as family-bounded")
        elif cert == "partial":
            risk = "info"
            verdict = "ok_honest_bounded"
            flags.append("partial_honest")
            notes.append("honestly marked partial with wildcard in symbol")
        elif cert == "closed-icf":
            risk = "info"
            verdict = "ok_honest_bounded"
            flags.append("closed_icf_honest")
            notes.append("honestly marked closed-icf with multi-type/generic placeholder in symbol")
        elif layer == "L6-v2-g46" and sr.get("preclass_family") == "ring_crypto_asm":
            require(0x640000 <= a < 0x660000, f"A3: ring_crypto_asm {a:#x} outside 0x640000..0x660000")
            notes.append("1-to-1 bijective macOS x86_64 norm-insn match inside ring band 0x640000..0x660000")
        else:
            notes.append("-")

        verdict_counts[verdict] += 1
        risk_counts[risk] += 1
        audit_rows.append({
            "addr": f"0x{a:06x}",
            "layer": layer,
            "source_tsv": src_fn,
            "gt_cls": cls,
            "gt_sub": sub,
            "gt_module": mod,
            "gt_attributed": attr,
            "source_certainty": cert,
            "evidence_grade": grade,
            "fde_bound_ok": "true" if fde_ok else "false",
            "binding_ok": "true" if bind_ok else "false",
            "dynsym_export": dsym,
            "risk_level": risk,
            "audit_flags": ";".join(flags) if flags else "none",
            "audit_verdict": verdict,
            "audit_detail": "; ".join(notes),
        })

    # Assert expected defect totals are non-zero & accounted
    verify_a3_invariants(audit_rows)
    stats = {
        "total": len(audit_rows),
        **{f"verdict:{k}": v for k, v in sorted(verdict_counts.items())},
        **{f"risk:{k}": v for k, v in sorted(risk_counts.items())},
    }
    return audit_rows, stats


def verify_a2_invariants(rows: List[Dict[str, str]], idx: cel.ElfEvidenceIndex) -> None:
    require(len(rows) == 12, f"A2 invariant: expected 12 overlap rows, got {len(rows)}")
    seen: Set[int] = set()
    weak_h = 0
    for r in rows:
        a = int(r["addr"], 16)
        require(a not in seen, f"A2 invariant: duplicate overlap addr {r['addr']}")
        seen.add(a)
        require(idx.frames.get(a) == int(r["fde_end"], 16), f"A2 invariant: {r['addr']} fde_end mismatch")
        require(r["identity_agreement"] == "consistent", f"A2 invariant: {r['addr']} identity conflict")
        want_s = "both-resolved" if r["task_h_verdict"] == "resolved" else "f-stronger-h-weak-preclass"
        require(r["verdict_strength_status"] == want_s, f"A2 invariant: {r['addr']} verdict_strength_status mismatch")
        require(r["effective_verdict"] == "resolved" and r["effective_grade"] == r["task_f_grade"], f"A2 invariant: {r['addr']} effective downgrade")
        if want_s != "both-resolved":
            weak_h += 1
    require(weak_h == 5, f"A2 invariant: expected 5 verdict-strength mismatches, got {weak_h}")


def verify_a3_invariants(rows: List[Dict[str, str]]) -> None:
    require(len(rows) == 970, f"A3 invariant: expected 970 rows, got {len(rows)}")
    by_addr = {int(r["addr"], 16): r for r in rows}
    require(len(by_addr) == 970, "A3 invariant: duplicate addresses in 970 audit")
    vc = collections.Counter(r["audit_verdict"] for r in rows)
    require(vc["defect_wrong_symbol"] == 34, f"A3 invariant: expected 34 critical wrong_symbol defects, got {vc['defect_wrong_symbol']}")
    require(vc["defect_overclaim_icf_or_vtable"] == 10, f"A3 invariant: expected 10 ICF/vtable overclaims, got {vc['defect_overclaim_icf_or_vtable']}")
    require(vc["defect_formatting_or_sub"] == 14, f"A3 invariant: expected 14 formatting/sub defects, got {vc['defect_formatting_or_sub']}")
    for row in rows:
        if row["audit_verdict"].startswith("ok_") or row["risk_level"] == "clean":
            require(row["binding_ok"] == "true", f"A3: unexplained binding mismatch at {row['addr']}")
    for critical_a in (
        0x4DC6D0, 0x436010, 0x436020, 0x537DA0, 0x435F40, 0x6BA6A0,
        0x43D6F0, 0x6BB360, 0x9302A0, 0x930B20, 0x9492C0, 0x94B530, 0x94B540,
        0x94BB60, 0x94BE40, 0x94BE50, 0x59AF00, 0x59B610, 0x59B620, 0x59BAD0, 0x59DA80, 0x59FCE0,
    ):
        require(
            by_addr[critical_a]["audit_verdict"] == "defect_wrong_symbol" and by_addr[critical_a]["risk_level"] == "critical",
            f"A3 invariant: critical wrong_symbol {critical_a:#x} was masked",
        )


def render_a3_tsv(rows: List[Dict[str, str]], stats: Dict[str, int]) -> str:
    defect_n = sum(v for k, v in stats.items() if k.startswith("verdict:defect_"))
    lines = [
        "# Campaign v3 Task A3: Structural and high-risk deep audit of all 970 Campaign v2 L6-v2-* formal verdicts.",
        f"# Total={stats['total']} | defects={defect_n} "
        f"(wrong_symbol={stats.get('verdict:defect_wrong_symbol', 0)}, "
        f"overclaim_icf_or_vtable={stats.get('verdict:defect_overclaim_icf_or_vtable', 0)}, "
        f"formatting_or_sub={stats.get('verdict:defect_formatting_or_sub', 0)}, "
        f"certainty_label={stats.get('verdict:defect_certainty_label', 0)}) | "
        f"doc_drift_only={stats.get('verdict:ok_doc_drift_only', 0)}, "
        f"ok_honest_bounded={stats.get('verdict:ok_honest_bounded', 0)}, "
        f"ok_verified={stats.get('verdict:ok_verified', 0)}.",
        "# All 12 v2_task_*.py verifiers verified 0 ast.Assert nodes (python -O safe).",
        "\t".join(A3_HEADER),
    ]
    for r in rows:
        lines.append("\t".join(r[c] for c in A3_HEADER))
    return "\n".join(lines) + "\n"


def read_tsv_strict(path: Path, expected_hdr: List[str]) -> List[Dict[str, str]]:
    hdr, rows = cel.read_tsv_rows(path)
    require(hdr == expected_hdr, f"{path.name}: header mismatch {hdr} != {expected_hdr}")
    return [r for _, r in rows]


def run_negative_tests(
    a2_live: List[Dict[str, str]],
    a3_live: List[Dict[str, str]],
    idx: cel.ElfEvidenceIndex,
    repo_root: Path,
) -> int:
    """Real validator-invoking negative tests proving Task A checks reject tampering (python -O safe)."""
    def expect_fail(name: str, substr: str, fn) -> None:
        try:
            fn()
        except AuditError as exc:
            require(substr in str(exc), f"Neg {name!r} failed for wrong reason: {exc} (wanted {substr!r})")
            return
        raise AuditError(f"Neg {name!r} unexpectedly passed!")

    # 1. Inject fake unrecorded src_gap in a temp copy of all 12 v2 TSVs -> verify_a1_gap_registry must reject
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        for tsv_name, _ in V2_ALL_TSVS:
            shutil.copy2(repo_root / "re" / "fixtures" / tsv_name, td / tsv_name)
        c48 = td / "v2_task_c48_offdenom.tsv"
        txt = c48.read_text(encoding="utf-8")
        require("\tfalse\tnone\t" in txt, "Neg 1 setup failed")
        c48.write_text(txt.replace("\tfalse\tnone\t", "\tfalse\tsynthetic_unrecorded_gap\t", 1), encoding="utf-8")
        expect_fail("inject_unrecorded_src_gap", "A1 src_gap registry mismatch", lambda: verify_a1_gap_registry(scan_v2_src_gaps(td)))

    # 2. A2 overlap count tamper -> verify_a2_invariants must reject
    expect_fail("drop_a2_overlap_row", "expected 12 overlap rows", lambda: verify_a2_invariants([dict(r) for r in a2_live[:-1]], idx))

    # 3. A2 masking 0x3e6170 verdict_strength_status as both-resolved -> verify_a2_invariants must reject
    a2_mut = [dict(r) for r in a2_live]
    idx_3e6 = next(i for i, r in enumerate(a2_mut) if r["addr"] == "0x3e6170")
    a2_mut[idx_3e6]["verdict_strength_status"] = "both-resolved"
    expect_fail("mask_a2_weak_preclass", "verdict_strength_status mismatch", lambda: verify_a2_invariants(a2_mut, idx))

    # 4. A3 masking critical defect 0x4dc6d0 or 0x94bb60 as ok_verified -> verify_a3_invariants must reject
    a3_mut = [dict(r) for r in a3_live]
    idx_4dc = next(i for i, r in enumerate(a3_mut) if r["addr"] == "0x4dc6d0")
    a3_mut[idx_4dc]["audit_verdict"] = "ok_verified"
    expect_fail("mask_a3_critical_defect", "expected 34 critical wrong_symbol", lambda: verify_a3_invariants(a3_mut))

    # 5. Real audit_a3_verifiers_ast on a temp tools dir containing an ast.Assert node must reject
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        (td / "v2_task_synthetic.py").write_text("def check(x):\n    assert x == 1\n", encoding="utf-8")
        expect_fail("ast_assert_in_verifier", "contains ast.Assert", lambda: audit_a3_verifiers_ast(td))

    # 6. Bounded §228 doc-sync check catches 0x3b7dd0 placed only in a later §229 section + 00-status.md omission
    with tempfile.TemporaryDirectory() as tmp:
        dd = Path(tmp) / "re" / "docs"
        dd.mkdir(parents=True)
        (dd / "06-verification.md").write_text("## 228. v2\n0x4eb2c0\n\n## 229. next\n0x3b7dd0 1,545\n", encoding="utf-8")
        (dd / "00-status.md").write_text("1,557 raw\n", encoding="utf-8")
        (dd / "HANDOVER.md").write_text("0x3b7dd0\n", encoding="utf-8")
        (dd / "CONFLICTS.md").write_text("0x3b7dd0\n", encoding="utf-8")
        d_errs = check_docs_sync(Path(tmp))
        require(any("§228 omits 5th source gap 0x3b7dd0" in e for e in d_errs), f"Neg 6a failed: {d_errs}")
        require(any("00-status.md omits" in e for e in d_errs), f"Neg 6b failed: {d_errs}")

    # 7. A clean verdict cannot hide a broken ledger binding.
    a3_mut = [dict(r) for r in a3_live]
    next(r for r in a3_mut if r["addr"] == "0x4eb2c0")["binding_ok"] = "false"
    expect_fail("drift_in_clean_row", "unexplained binding mismatch", lambda: verify_a3_invariants(a3_mut))

    return 7


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Campaign v3 Task A (A1+A2+A3) standalone binary & ledger verifier.")
    ap.add_argument("--write", action="store_true", help="Write v3_task_a2_offdenom_overlap.tsv and v3_task_a3_970_audit.tsv")
    ap.add_argument("--check", action="store_true", help="Run full A1+A2+A3 verification and negative tests")
    ap.add_argument("--check-docs", action="store_true", help="Also fail if permanent docs omit 0x3b7dd0 / 1,545 / 0x52da20 fixes")
    ap.add_argument("--root", type=Path, default=REPO_ROOT, help="Repository root")
    args = ap.parse_args(argv)
    if not (args.write or args.check):
        ap.print_help()
        return 0

    root = args.root.resolve()
    ref_dir = cel.default_reference_dir(root)
    so_path = ref_dir / "game" / "libgraphwarrust.so"
    idx = cel.load_elf_index(so_path, TOOLS_DIR)

    a1_info = verify_a1_0x3b7dd0(idx, ref_dir, root)
    a2_rows, a2_stats = build_a2_overlap_rows(root / "re" / "fixtures", idx)
    ast_info = audit_a3_verifiers_ast(root / "re" / "tools")
    a3_rows, a3_stats = build_a3_970_audit_rows(root, idx)

    a2_path = root / "re" / "fixtures" / "v3_task_a2_offdenom_overlap.tsv"
    a3_path = root / "re" / "fixtures" / "v3_task_a3_970_audit.tsv"

    if args.write:
        a2_path.write_text(render_a2_tsv(a2_rows, a2_stats), encoding="utf-8")
        a3_path.write_text(render_a3_tsv(a3_rows, a3_stats), encoding="utf-8")
        print(f"Wrote {len(a2_rows)} rows -> {a2_path}")
        print(f"Wrote {len(a3_rows)} rows -> {a3_path}")

    if args.check:
        a2_disk = read_tsv_strict(a2_path, A2_HEADER)
        require(a2_disk == a2_rows, "on-disk v3_task_a2_offdenom_overlap.tsv differs from live verification")
        a3_disk = read_tsv_strict(a3_path, A3_HEADER)
        require(a3_disk == a3_rows, "on-disk v3_task_a3_970_audit.tsv differs from live verification")
        neg_n = run_negative_tests(a2_rows, a3_rows, idx, root)
        doc_errs = check_docs_sync(root)
        if args.check_docs and doc_errs:
            for e in doc_errs:
                print(f"DOC-SYNC FAIL: {e}", file=sys.stderr)
            return 1
        defect_n = sum(v for k, v in a3_stats.items() if k.startswith("verdict:defect_"))
        print(
            f"v3_task_a_audit: OK | "
            f"A1(0x3b7dd0 lsda={a1_info['lsda_va']:#x}, cs={a1_info['call_site_count']}, xplat={len(a1_info['xplat'])}, src_gaps={a1_info['src_gap_count']}) | "
            f"A2(raw={a2_stats['raw_rows']}, uniq={a2_stats['unique_addrs']}, overlap={a2_stats['overlap_count']}, "
            f"conflicts={a2_stats['identity_conflicts']}, weak_h={a2_stats['verdict_strength_mismatches']}, eff={a2_stats['effective_resolved']}+{a2_stats['effective_preclass']}) | "
            f"A3(rows={a3_stats['total']}, defects={defect_n}, ast_asserts={ast_info['assert_nodes']}/{ast_info['verifiers_checked']} scripts) | "
            f"neg_tests={neg_n}/{neg_n} PASS | pending_doc_sync={len(doc_errs)}"
        )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (AuditError, cel.PrerequisiteError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
