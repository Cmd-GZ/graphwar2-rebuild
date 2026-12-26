#!/usr/bin/env python3
"""Task H: Independent off-denominator pre-classification & blind-spot scanner
for the 1,334 Ghidra-omitted Linux .text FDEs (H_rest).

Hard invariants:
  - Strictly OFF-DENOMINATOR: all 1,334 FDEs are disjoint from the frozen
    13,263 Ghidra denominator (funcstarts_ghidra_va.pkl), P, H (C5), and F (9).
  - Independent ELF scanner: parses .eh_frame (with LSDA), .rela.dyn, .text,
    .plt, __lcxx_override, .init_array/.fini_array, .data.rel.ro/.data Rust
    vtables (both non-null-drop and null-drop=0, strictly bounded against
    adjacent vtable bleeds and .got), panic::Location, and .rodata.
  - Programmatic binary proof for all `verdict=resolved` rows (`观测`); all
    heuristic `verdict=preclass` rows carry `推断` per AGENTS.md §0.3.
  - Zero reads of global_triage.tsv; zero .agent-work/ dependency.
  - Zero `assert` statements (fully `python -O` safe).
  - Includes built-in positive controls and 8 negative tests under `--check`.

Usage:
  .reference/venv/bin/python re/tools/v2_task_h_missing_fdes.py --write
  .reference/venv/bin/python -O re/tools/v2_task_h_missing_fdes.py --check
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import os
import pickle
import struct
import subprocess
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(SCRIPT_DIR))
RE_FIXTURES = os.path.join(REPO_ROOT, "re", "fixtures")
OUT_TSV = os.path.join(RE_FIXTURES, "v2_task_h_missing_fdes.tsv")

EXPECTED_SO_SHA256 = (
    "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
)
POS_GOT_SLOT = 0x9BAC98
POS_GOT_TARGET = 0x3C2530

# Frozen Set F (9 entries, disjoint from H_rest)
SET_F_FROZEN: Set[int] = {
    0x39F0B0,
    0x3D0C60,
    0x3E7880,
    0x435FC0,
    0x43AE00,
    0x4477B0,
    0x497500,
    0x4B0F00,
    0x504090,
}

# Current F1 + entry seeds after the corrections below, also checked by address.
# See §247 for the 553 -> 554 transition.
EXPECTED_G_COUNT = 554
EXPECTED_G_SHA256 = "355db45d4371a6d6f35e23e2835dbcae25a6419618d3fa95103d4e27c68d5862"


def g_fingerprint(addresses: Set[int]) -> str:
    return hashlib.sha256(b"".join(struct.pack("<Q", a) for a in sorted(addresses))).hexdigest()


# Frozen Set G adjustments (C-23 refuted + line-anchor to FDE-start mapping)
G_C23_REFUTED: Set[int] = {0x4DEC00, 0x5005B0}
G_LINE_ANCHOR_REPL: Dict[int, int] = {
    0x4EB86A: 0x4EB830,
    0x4ECCB3: 0x4EC160,
}

# Well-known runtime/std targets verified from .rela.dyn GOT / disassembly
DEALLOC_VA = 0x528070         # __rust_dealloc (GOT 0x9ba5a0)
FMT_WRITE_STR_VA = 0x9245A0   # core::fmt::Formatter::write_str / pad (GOT 0x9ba640)
FMT_DBG_TUPLE_VA = 0x923430   # Formatter::debug_tuple_field1_finish (GOT 0x9ba650)
FMT_WRITE_FMT_VA = 0x924DA0   # core::fmt::write (GOT 0x9badc0)
FMT_STR_DBG_VA = 0x92EEB0     # <str as core::fmt::Debug>::fmt (GOT 0x9bae38)
FMT_STR_DISP_VA = 0x92F250    # <str as core::fmt::Display>::fmt (GOT 0x9ba648)
WEAK_CALLER_CALL_VA = 0x3D22A0  # weak_caller::WeakCaller::call (in G)

VALID_ALIGNS: Set[int] = {1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 4096}

TSV_COLUMNS: List[str] = [
    "fde_start",
    "fde_end",
    "fde_size",
    "size_bucket",
    "addr_region",
    "has_lsda",
    "ref_kinds",
    "primary_ref",
    "direct_caller_cnt",
    "reloc_slot_cnt",
    "vtable_base_cnt",
    "game_connected",
    "game_conn_mode",
    "game_2hop",
    "g_neighbors",
    "loc_family",
    "struct_family",
    "verdict",
    "evidence_tier",
    "evidence_note",
]

# Observed context notes for the 5 preclass game-connected vtable-only entries
# (the other 7 game-connected entries are programmatically verified as resolved)
GAME_PRECLASS_NOTES: Dict[int, str] = {
    0x3E6170: (
        "vtable +0x28 fmt::Write::write_fmt shim (7 vtables incl. 0x952530 in "
        "GraphwarRootNode::ready/process); tail-jmp 0x924da0 core::fmt::write"
    ),
    0x43AC10: (
        "null-drop vtable 0x95eb80+0x18 (size=8,align=8, ref by 0x4bf550); "
        "loads &str from **rdi and tail-jmp 0x92eeb0 <str as Debug>::fmt"
    ),
    0x47F810: (
        "vtable 0x95a070+0x18,0x957840+0x18 (ref by GraphwarRootNode::ready/process); "
        "Debug::fmt for 32B 3-variant enum {Poisoned, IsPoisoned, Custom}"
    ),
    0x91E1D0: (
        "vtable +0x18 (14 vtables incl. 0x9534e8 in GraphwarStreamBuffer::read_event/write_event); "
        "loads [rdi+8],[rdi+0x10] and tail-jmp 0x92eeb0 <str as Debug>::fmt"
    ),
    0x91E6D0: (
        "vtable +0x20 (28 vtables incl. 0x9534e8 in GraphwarStreamBuffer::read_event/write_event); "
        "loads [rdi+8],[rdi+0x10] and tail-jmp 0x92f250 <str as Display>::fmt"
    ),
}


def resolve_reference_dir() -> str:
    """Locate .reference/ cleanly in a normal checkout or git worktree."""
    env = os.environ.get("GW2_REFERENCE_DIR")
    if env and os.path.isdir(env):
        return env
    direct = os.path.join(REPO_ROOT, ".reference")
    if os.path.isdir(direct):
        return direct
    try:
        common = subprocess.check_output(
            ["git", "-C", REPO_ROOT, "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        common_abs = (
            common
            if os.path.isabs(common)
            else os.path.normpath(os.path.join(REPO_ROOT, common))
        )
        main_root = os.path.dirname(common_abs)
        cand = os.path.join(main_root, ".reference")
        if os.path.isdir(cand):
            return cand
    except Exception:
        pass
    raise FileNotFoundError(f"Could not locate .reference/ from {REPO_ROOT}")


class SimpleElf64:
    """Minimal self-contained ELF64 little-endian reader (independent of C5)."""

    def __init__(self, path: str) -> None:
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()
        if self.data[:4] != b"\x7fELF" or self.data[4] != 2 or self.data[5] != 1:
            raise ValueError(f"Not an ELF64-LE file: {path}")
        e_shoff = struct.unpack_from("<Q", self.data, 40)[0]
        e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", self.data, 58)
        shstr_off = struct.unpack_from(
            "<Q", self.data, e_shoff + e_shstrndx * e_shentsize + 24
        )[0]
        self.secs: Dict[str, Dict[str, int]] = {}
        self.alloc_secs: List[Tuple[int, int, int]] = []
        for i in range(e_shnum):
            base = e_shoff + i * e_shentsize
            sh_name, sh_type, sh_flags, sh_addr, sh_off, sh_size = struct.unpack_from(
                "<IIQQQQ", self.data, base
            )
            z = self.data.index(0, shstr_off + sh_name)
            name = self.data[shstr_off + sh_name : z].decode("ascii", "replace")
            self.secs[name] = {
                "addr": sh_addr,
                "offset": sh_off,
                "size": sh_size,
                "type": sh_type,
                "flags": sh_flags,
            }
            if sh_size > 0 and sh_addr > 0 and sh_type != 8:
                self.alloc_secs.append((sh_addr, sh_addr + sh_size, sh_off))
        self.alloc_secs.sort()

    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    def read(self, va: int, size: int) -> Optional[bytes]:
        if size <= 0:
            return b""
        for lo, hi, off in self.alloc_secs:
            if lo <= va and va + size <= hi:
                fo = off + (va - lo)
                return self.data[fo : fo + size]
        return None


def parse_eh_frame_with_lsda(
    data: bytes, base_va: int
) -> List[Tuple[int, int, bool, Optional[int]]]:
    """Independent DWARF .eh_frame parser returning (start, end, has_lsda, lsda_va)."""
    pos, n = 0, len(data)
    cies: Dict[int, Tuple[str, int, int]] = {}
    fdes: List[Tuple[int, int, bool, Optional[int]]] = []

    def uleb(buf: bytes, p: int) -> Tuple[int, int]:
        res = sh = 0
        while True:
            b = buf[p]
            p += 1
            res |= (b & 0x7F) << sh
            if not (b & 0x80):
                return res, p
            sh += 7

    def sleb(buf: bytes, p: int) -> Tuple[int, int]:
        res = sh = 0
        while True:
            b = buf[p]
            p += 1
            res |= (b & 0x7F) << sh
            sh += 7
            if not (b & 0x80):
                if b & 0x40:
                    res -= 1 << sh
                return res, p

    def renc(buf: bytes, p: int, enc: int, va: int) -> Tuple[Optional[int], int]:
        if enc == 0xFF:
            return None, p
        fmt, rel = enc & 0x0F, enc & 0x70
        if fmt in (0x00, 0x04):
            val = struct.unpack_from("<Q", buf, p)[0]
            p += 8
        elif fmt == 0x01:
            val, p = uleb(buf, p)
        elif fmt == 0x02:
            val = struct.unpack_from("<H", buf, p)[0]
            p += 2
        elif fmt == 0x03:
            val = struct.unpack_from("<I", buf, p)[0]
            p += 4
        elif fmt == 0x09:
            val, p = sleb(buf, p)
        elif fmt == 0x0A:
            val = struct.unpack_from("<h", buf, p)[0]
            p += 2
        elif fmt == 0x0B:
            val = struct.unpack_from("<i", buf, p)[0]
            p += 4
        elif fmt == 0x0C:
            val = struct.unpack_from("<q", buf, p)[0]
            p += 8
        else:
            raise ValueError(f"Unsupported DWARF encoding 0x{enc:x}")
        if val == 0 and rel == 0x10 and fmt in (0x03, 0x04, 0x0B, 0x0C):
            return 0, p
        if rel == 0x10:
            val = (va + val) & 0xFFFFFFFFFFFFFFFF
        return val, p

    while pos + 4 <= n:
        entry_off = pos
        ln = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        if ln == 0:
            break
        if ln == 0xFFFFFFFF:
            ln = struct.unpack_from("<Q", data, pos)[0]
            pos += 8
        end_pos = pos + ln
        cid_off = pos
        cid = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        if cid == 0:
            ver = data[pos]
            pos += 1
            ze = data.index(0, pos)
            aug = data[pos:ze].decode("ascii", "replace")
            pos = ze + 1
            _, pos = uleb(data, pos)
            _, pos = sleb(data, pos)
            if ver == 1:
                pos += 1
            else:
                _, pos = uleb(data, pos)
            fe, le = 0x00, 0xFF
            if aug.startswith("z"):
                al, pos = uleb(data, pos)
                ae = pos + al
                for ch in aug[1:]:
                    if ch == "R":
                        fe = data[pos]
                        pos += 1
                    elif ch == "L":
                        le = data[pos]
                        pos += 1
                    elif ch == "P":
                        pe = data[pos]
                        pos += 1
                        _, pos = renc(data, pos, pe, base_va + pos)
                pos = ae
            cies[entry_off] = (aug, fe, le)
        else:
            aug, fe, le = cies[cid_off - cid]
            loc, pos = renc(data, pos, fe, base_va + pos)
            rng, pos = renc(data, pos, fe & 0x0F, base_va + pos)
            lva: Optional[int] = None
            if aug.startswith("z"):
                al, pos = uleb(data, pos)
                if le != 0xFF and al > 0:
                    lva, _ = renc(data, pos, le, base_va + pos)
                    if lva == 0:
                        lva = None
            if loc is not None and rng is not None:
                fdes.append((loc, loc + rng, lva is not None, lva))
        pos = end_pos
    return fdes


def size_bucket_label(sz: int) -> str:
    if sz <= 8:
        return "1..8"
    if sz <= 16:
        return "9..16"
    if sz <= 32:
        return "17..32"
    if sz <= 64:
        return "33..64"
    if sz <= 128:
        return "65..128"
    if sz <= 256:
        return "129..256"
    if sz <= 512:
        return "257..512"
    if sz <= 1024:
        return "513..1024"
    return ">1024"


def addr_region_label(va: int) -> str:
    if va < 0x528000:
        return "game_gdext_lt_528k"
    if va < 0x700000:
        return "net_tls_528k_700k"
    if va < 0x8E0000:
        return "third_party_700k_8e0k"
    return "std_core_ge_8e0k"


def load_primary_sets(
    ref_dir: str,
) -> Tuple[Set[int], Set[int], Dict[int, str], Set[int], Set[int]]:
    """Derive Ghidra(13263), current G, P, and H without reading global_triage.tsv."""
    pkl_path = os.path.join(
        ref_dir, "upstream", "analysis", "funcstarts_ghidra_va.pkl"
    )
    with open(pkl_path, "rb") as f:
        gh_set: Set[int] = set(pickle.load(f))

    fc_f1: Set[int] = set()
    names: Dict[int, str] = {}
    with open(
        os.path.join(RE_FIXTURES, "function_coverage.tsv"), "r", encoding="utf-8"
    ) as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            p = line.rstrip("\n").split("\t")
            a = int(p[0], 16)
            names[a] = p[1]
            if p[6] == "F1":
                fc_f1.add(a)

    gte: Set[int] = set()
    with open(
        os.path.join(RE_FIXTURES, "global_triage_entries.tsv"), "r", encoding="utf-8"
    ) as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            p = line.rstrip("\n").split("\t")
            if p[0].startswith("0x"):
                a = int(p[0], 16)
                gte.add(a)
                if a not in names:
                    names[a] = f"{p[3]}.rs::{p[4]}::{p[5]}"

    g_set: Set[int] = {
        G_LINE_ANCHOR_REPL.get(a, a) for a in (fc_f1 | gte) - G_C23_REFUTED
    }

    p_set: Set[int] = set()
    with open(
        os.path.join(RE_FIXTURES, "unknown_c_mid.tsv"), "r", encoding="utf-8"
    ) as f:
        for r in csv.DictReader(f, delimiter="\t"):
            if (
                r["proposed_sub"] == "dup:ghidra-split"
                and r["parent_identity_unknown"] == "true"
            ):
                p_set.add(int(r["parent_fde_lo"], 16))
    with open(
        os.path.join(RE_FIXTURES, "unknown_c_edge.tsv"), "r", encoding="utf-8"
    ) as f:
        for r in csv.DictReader(f, delimiter="\t"):
            if (
                r["proposed_sub"] == "dup:ghidra-split"
                and r["parent_identity_unknown"] == "true"
            ):
                p_set.add(int(r["parent_fde"].split("..")[0], 16))

    h_set: Set[int] = set()
    with open(
        os.path.join(RE_FIXTURES, "c5_missing_fde_preaudit.tsv"), "r", encoding="utf-8"
    ) as f:
        for r in csv.DictReader(f, delimiter="\t"):
            h_set.add(int(r["fde_start"], 16))

    return gh_set, g_set, names, p_set, h_set


def find_panic_locations(
    elf: SimpleElf64, relocs: Dict[int, int]
) -> Dict[int, Tuple[str, int, int]]:
    dro = elf.secs[".data.rel.ro"]
    dro_lo, dro_hi = dro["addr"], dro["addr"] + dro["size"]
    ro = elf.secs[".rodata"]
    ro_lo, ro_hi = ro["addr"], ro["addr"] + ro["size"]
    locs: Dict[int, Tuple[str, int, int]] = {}
    for slot, tgt in relocs.items():
        if not (dro_lo <= slot <= dro_hi - 24):
            continue
        if not (ro_lo <= tgt < ro_hi):
            continue
        raw = elf.read(slot + 8, 16)
        if not raw or len(raw) != 16:
            continue
        slen, line, col = struct.unpack("<QII", raw)
        if not (4 <= slen <= 256 and 1 <= line <= 500000 and 1 <= col <= 5000):
            continue
        b = elf.read(tgt, slen)
        if not b or len(b) != slen or not b.endswith(b".rs"):
            continue
        try:
            txt = b.decode("ascii")
        except UnicodeDecodeError:
            continue
        if all(32 <= ord(c) < 127 for c in txt):
            locs[slot] = (txt, line, col)
    return locs


def is_vtable_drop_header(
    elf: SimpleElf64,
    relocs: Dict[int, int],
    t_lo: int,
    t_hi: int,
    va: int,
) -> bool:
    """Return True iff `va` is itself a valid Rust vtable +0x00 header (non-null drop).

    Checking this prevents walking backwards across a preceding 1-method vtable
    boundary when `slot_va` is already the +0x00 drop slot of its own vtable.
    """
    if va not in relocs or not (t_lo <= relocs[va] < t_hi):
        return False
    if (va + 8) in relocs or (va + 16) in relocs:
        return False
    raw_sa = elf.read(va + 8, 16)
    if not raw_sa or len(raw_sa) != 16:
        return False
    sz_v, al_v = struct.unpack("<QQ", raw_sa)
    if not (al_v in VALID_ALIGNS and sz_v < 0x100000):
        return False
    return (va + 24) in relocs and (t_lo <= relocs[va + 24] < t_hi)


def is_rust_vtable_header(
    elf: SimpleElf64,
    relocs: Dict[int, int],
    t_lo: int,
    t_hi: int,
    cand_va: int,
    slot_va: int,
) -> bool:
    """Verify Rust vtable header at cand_va covering method slot_va (>= cand_va+24).

    Handles both non-null drop_in_place (reloc -> .text) and null-drop (raw == 0).
    Strictly rejects adjacent objects (panic::Location, strings, adjacent vtables).
    """
    if slot_va == cand_va:
        return True
    if slot_va < cand_va + 24 or (slot_va - cand_va) % 8 != 0:
        return False
    if cand_va in relocs:
        if not (t_lo <= relocs[cand_va] < t_hi):
            return False
    else:
        raw0 = elf.read(cand_va, 8)
        if not raw0 or len(raw0) != 8 or struct.unpack("<Q", raw0)[0] != 0:
            return False
    if (cand_va + 8) in relocs or (cand_va + 16) in relocs:
        return False
    raw_sa = elf.read(cand_va + 8, 16)
    if not raw_sa or len(raw_sa) != 16:
        return False
    sz_v, al_v = struct.unpack("<QQ", raw_sa)
    if not (al_v in VALID_ALIGNS and sz_v < 0x100000):
        return False
    for p in range(cand_va + 24, slot_va + 1, 8):
        if p not in relocs or not (t_lo <= relocs[p] < t_hi):
            return False
    return True


def trace_slot_vtables(
    elf: SimpleElf64,
    relocs: Dict[int, int],
    data_refs: Dict[int, Set[int]],
    data_ptr_to_slots: Dict[int, List[int]],
    t_lo: int,
    t_hi: int,
    dro_lo: int,
    dro_hi: int,
    dat_lo: int,
    dat_hi: int,
    slot_va: int,
) -> List[Tuple[int, int, int, str]]:
    """Trace a .data.rel.ro/.data slot to owning code functions via Rust vtables.

    NEVER walks inside .got, and NEVER walks backwards when `slot_va` is itself
    a valid +0x00 vtable drop header (preventing adjacent-vtable +0x20 bleeds).
    Returns [(func_va, vtable_base, offset, kind)].
    """
    if dro_lo <= slot_va < dro_hi:
        sec_lo = dro_lo
    elif dat_lo <= slot_va < dat_hi:
        sec_lo = dat_lo
    else:
        return []
    owners: List[Tuple[int, int, int, str]] = []
    # Case 1: slot_va itself is referenced as +0x00 drop_in_place
    for fn in data_refs.get(slot_va, ()):
        owners.append((fn, slot_va, 0, "vtable_drop"))
    for p2 in data_ptr_to_slots.get(slot_va, ()):
        for fn in data_refs.get(p2, ()):
            owners.append((fn, slot_va, 0, "vtable_drop"))
    # Boundary stop: if slot_va is itself a +0x00 vtable drop header (or directly
    # referenced as a vtable base), do NOT walk backwards into a preceding vtable!
    if owners or is_vtable_drop_header(elf, relocs, t_lo, t_hi, slot_va):
        return owners
    # Case 2: slot_va is a method at +24, +32, ... of a preceding vtable header
    for back in range(24, 520, 8):
        cand = slot_va - back
        if cand < sec_lo:
            break
        if is_rust_vtable_header(elf, relocs, t_lo, t_hi, cand, slot_va):
            kind = "vtable_method" if cand in relocs else "vtable_nulldrop_method"
            for fn in data_refs.get(cand, ()):
                owners.append((fn, cand, back, kind))
            for p2 in data_ptr_to_slots.get(cand, ()):
                for fn in data_refs.get(p2, ()):
                    owners.append((fn, cand, back, kind))
            break
    return owners


def prove_resolved_from_binary(
    h: int,
    code: bytes,
    insns: List[Any],
    elf: SimpleElf64,
    relocs: Dict[int, int],
    vt_owners: List[Tuple[int, int, int, str]],
    g_set: Set[int],
    names: Dict[int, str],
) -> Optional[Tuple[str, str]]:
    """Programmatically prove exact resolved identities from raw binary evidence.

    Returns (struct_family, evidence_note) iff ALL binary proof predicates pass;
    otherwise returns None (row stays `verdict=preclass`, `evidence_tier=推断`).
    """
    sz = len(code)

    # Proof 1: WeakCaller Fn::call / FnMut::call_mut closure shim
    # Exact 6-instruction body:
    #   mov rdi, [rdi]; cmp rdi, -1; je WeakCaller::call;
    #   inc qword ptr [rdi+8]; jne WeakCaller::call; ud2
    # Plus +0x20 method slot on >=1 non-null-drop vtable owned by Set G.
    if sz == 25 and len(insns) == 6:
        mns = [i.mnemonic for i in insns]
        if mns == ["mov", "cmp", "je", "inc", "jne", "ud2"]:
            je_dst = insns[2].operands[0].imm if insns[2].operands[0].type == X86_OP_IMM else None
            jne_dst = insns[4].operands[0].imm if insns[4].operands[0].type == X86_OP_IMM else None
            g_vt_20 = sorted(
                {
                    (b, fn)
                    for fn, b, off, k in vt_owners
                    if fn in g_set and off == 0x20 and k == "vtable_method"
                }
            )
            if (
                je_dst == WEAK_CALLER_CALL_VA
                and jne_dst == WEAK_CALLER_CALL_VA
                and "[rdi + 8]" in insns[3].op_str
                and g_vt_20
            ):
                vt_str = ",".join(f"0x{b:x}+0x20" for b, _ in g_vt_20)
                owner_fn = g_vt_20[0][1]
                owner_nm = names.get(owner_fn, f"0x{owner_fn:x}").split("::")[-1]
                return (
                    "weak_caller_vtable_fn",
                    f"PROVED WeakCaller Fn::call/FnMut::call_mut at vtables {vt_str} "
                    f"(0x{owner_fn:x}:{owner_nm}); 25B inc [rdi+8] + je/jne 0x{WEAK_CALLER_CALL_VA:x}",
                )

    # Proof 2: <core::fmt::Error as core::fmt::Debug>::fmt monomorph
    # Exact 4-instruction 21B body:
    #   mov rdi, rsi; lea rsi, [rip + disp] (5B "Error"); mov edx, 5; jmp [GOT -> 0x9245a0]
    # Plus +0x18 method slot on a null-drop ZST vtable (drop=0, size=0, align=1) owned by Set G.
    if sz == 21 and len(insns) == 4:
        mns = [i.mnemonic for i in insns]
        if (
            mns == ["mov", "lea", "mov", "jmp"]
            and insns[0].op_str == "rdi, rsi"
            and insns[2].op_str == "edx, 5"
        ):
            lea_op = insns[1].operands[1]
            jmp_op = insns[3].operands[0]
            if (
                lea_op.type == X86_OP_MEM
                and lea_op.mem.base == X86_REG_RIP
                and jmp_op.type == X86_OP_MEM
                and jmp_op.mem.base == X86_REG_RIP
            ):
                str_va = insns[1].address + insns[1].size + lea_op.mem.disp
                got_va = insns[3].address + insns[3].size + jmp_op.mem.disp
                str_bytes = elf.read(str_va, 5)
                got_tgt = relocs.get(got_va)
                g_zst_vts = []
                for fn, b, off, k in vt_owners:
                    if fn in g_set and off == 0x18 and k == "vtable_nulldrop_method":
                        raw_hdr = elf.read(b, 24)
                        if raw_hdr and len(raw_hdr) == 24:
                            d0, sz0, al0 = struct.unpack("<QQQ", raw_hdr)
                            if d0 == 0 and sz0 == 0 and al0 == 1:
                                g_zst_vts.append(b)
                if str_bytes == b"Error" and got_tgt == FMT_WRITE_STR_VA and g_zst_vts:
                    vt_str = ",".join(f"0x{b:x}+0x18" for b in sorted(set(g_zst_vts)))
                    return (
                        "tiny_fmt_write_str_stub",
                        f"PROVED <core::fmt::Error as core::fmt::Debug>::fmt "
                        f"(null-drop ZST vtable {vt_str}; rodata 0x{str_va:x}='Error'[5] "
                        f"-> jmp 0x{FMT_WRITE_STR_VA:x})",
                    )

    return None


def analyze_h_rest(ref_dir: str) -> Tuple[List[Dict[str, str]], Dict[str, Any]]:
    so_path = os.path.join(ref_dir, "game", "libgraphwarrust.so")
    elf = SimpleElf64(so_path)
    so_sha = elf.sha256()

    t_sec = elf.secs[".text"]
    t_lo, t_hi = t_sec["addr"], t_sec["addr"] + t_sec["size"]
    dro = elf.secs[".data.rel.ro"]
    dro_lo, dro_hi = dro["addr"], dro["addr"] + dro["size"]
    dat = elf.secs[".data"]
    dat_lo, dat_hi = dat["addr"], dat["addr"] + dat["size"]

    eh = elf.secs[".eh_frame"]
    eh_bytes = elf.read(eh["addr"], eh["size"])
    if eh_bytes is None:
        raise RuntimeError("Failed to read .eh_frame")
    all_fdes = parse_eh_frame_with_lsda(eh_bytes, eh["addr"])
    text_fdes: Dict[int, int] = {}
    fde_lsda: Dict[int, bool] = {}
    for s, e, hl, _ in all_fdes:
        if t_lo <= s < t_hi:
            text_fdes[s] = e
            fde_lsda[s] = hl

    gh_set, g_set, names, p_set, h_set = load_primary_sets(ref_dir)
    hrest_set: Set[int] = set(text_fdes.keys()) - gh_set - p_set - h_set - SET_F_FROZEN

    relocs: Dict[int, int] = {}
    relocs_rev: Dict[int, List[int]] = collections.defaultdict(list)
    rela = elf.secs[".rela.dyn"]
    rela_data = elf.read(rela["addr"], rela["size"])
    if rela_data is None:
        raise RuntimeError("Failed to read .rela.dyn")
    for off in range(0, len(rela_data), 24):
        r_offset, r_info, r_addend = struct.unpack_from("<QQq", rela_data, off)
        if (r_info & 0xFFFFFFFF) == 8:
            relocs[r_offset] = r_addend
            relocs_rev[r_addend].append(r_offset)

    init_fini_hits: Set[int] = set()
    for sname in (".init_array", ".fini_array"):
        sc = elf.secs.get(sname)
        if sc:
            for sl in range(sc["addr"], sc["addr"] + sc["size"], 8):
                tgt = relocs.get(sl)
                if tgt is None:
                    raw = elf.read(sl, 8)
                    if raw and len(raw) == 8:
                        tgt = struct.unpack("<Q", raw)[0]
                if tgt in hrest_set:
                    init_fini_hits.add(tgt)

    locs = find_panic_locations(elf, relocs)

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True

    in_direct_call: Dict[int, Set[int]] = collections.defaultdict(set)
    in_direct_jmp: Dict[int, Set[int]] = collections.defaultdict(set)
    in_direct_jcc: Dict[int, Set[int]] = collections.defaultdict(set)
    in_direct_lea: Dict[int, Set[int]] = collections.defaultdict(set)
    in_slot_call: Dict[int, Set[int]] = collections.defaultdict(set)
    in_slot_lea: Dict[int, Set[int]] = collections.defaultdict(set)
    out_edges: Dict[int, Set[Tuple[int, str]]] = collections.defaultdict(set)
    in_any_code: Dict[int, Set[int]] = collections.defaultdict(set)
    data_refs: Dict[int, Set[int]] = collections.defaultdict(set)
    h_loc_files: Dict[int, Set[str]] = collections.defaultdict(set)
    h_callees: Dict[int, Set[int]] = collections.defaultdict(set)
    h_has_lock: Set[int] = set()
    h_last_mn: Dict[int, str] = {}
    h_is_noop_ret: Set[int] = set()
    h_code: Dict[int, bytes] = {}
    h_insns: Dict[int, List[Any]] = {}

    hrest_slots: Dict[int, int] = {}
    for h in hrest_set:
        for sl in relocs_rev.get(h, ()):
            hrest_slots[sl] = h

    for fde_start in sorted(text_fdes.keys()):
        fde_end = text_fdes[fde_start]
        code = elf.read(fde_start, fde_end - fde_start)
        if code is None:
            continue
        is_h = fde_start in hrest_set
        if is_h:
            h_code[fde_start] = code
            if code == b"\xc3":
                h_is_noop_ret.add(fde_start)
        ins_list: List[Any] = []
        last_mn = ""
        for ins in md.disasm(code, fde_start):
            if is_h:
                ins_list.append(ins)
            mn = ins.mnemonic
            last_mn = mn
            next_ip = ins.address + ins.size
            ops = ins.operands
            if is_h and ins.bytes[:1] == b"\xf0":
                h_has_lock.add(fde_start)
            if mn == "call" and len(ops) == 1:
                op0 = ops[0]
                if op0.type == X86_OP_IMM:
                    dst = op0.imm
                    if dst in hrest_set:
                        in_direct_call[dst].add(fde_start)
                    if dst in text_fdes:
                        out_edges[fde_start].add((dst, "call"))
                        in_any_code[dst].add(fde_start)
                        if is_h:
                            h_callees[fde_start].add(dst)
                elif op0.type == X86_OP_MEM and op0.mem.base == X86_REG_RIP:
                    slot = next_ip + op0.mem.disp
                    tgt = relocs.get(slot)
                    if tgt in hrest_set:
                        in_slot_call[tgt].add(fde_start)
                    if tgt in text_fdes:
                        out_edges[fde_start].add((tgt, "reloc_call"))
                        in_any_code[tgt].add(fde_start)
                        if is_h:
                            h_callees[fde_start].add(tgt)
                    if (dro_lo <= slot < dro_hi) or (dat_lo <= slot < dat_hi):
                        data_refs[slot].add(fde_start)
            elif mn == "jmp" and len(ops) == 1:
                op0 = ops[0]
                if op0.type == X86_OP_IMM:
                    dst = op0.imm
                    if dst != fde_start:
                        if dst in hrest_set:
                            in_direct_jmp[dst].add(fde_start)
                        if dst in text_fdes and not (fde_start <= dst < fde_end):
                            out_edges[fde_start].add((dst, "jmp"))
                            in_any_code[dst].add(fde_start)
                            if is_h:
                                h_callees[fde_start].add(dst)
                elif op0.type == X86_OP_MEM and op0.mem.base == X86_REG_RIP:
                    slot = next_ip + op0.mem.disp
                    tgt = relocs.get(slot)
                    if tgt in hrest_set:
                        in_slot_call[tgt].add(fde_start)
                    if tgt in text_fdes:
                        out_edges[fde_start].add((tgt, "reloc_jmp"))
                        in_any_code[tgt].add(fde_start)
                        if is_h:
                            h_callees[fde_start].add(tgt)
                    if (dro_lo <= slot < dro_hi) or (dat_lo <= slot < dat_hi):
                        data_refs[slot].add(fde_start)
            elif mn.startswith("j") and len(ops) == 1 and ops[0].type == X86_OP_IMM:
                dst = ops[0].imm
                if not (fde_start <= dst < fde_end):
                    if dst in hrest_set:
                        in_direct_jcc[dst].add(fde_start)
                    if dst in text_fdes:
                        out_edges[fde_start].add((dst, "jcc"))
                        in_any_code[dst].add(fde_start)
                        if is_h:
                            h_callees[fde_start].add(dst)
            else:
                for op in ops:
                    if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                        tgt = next_ip + op.mem.disp
                        if tgt in hrest_set:
                            in_direct_lea[tgt].add(fde_start)
                        if tgt in hrest_slots:
                            in_slot_lea[hrest_slots[tgt]].add(fde_start)
                        if tgt in text_fdes:
                            out_edges[fde_start].add((tgt, f"rip_{mn}"))
                            in_any_code[tgt].add(fde_start)
                            if is_h:
                                h_callees[fde_start].add(tgt)
                        elif tgt in relocs and relocs[tgt] in text_fdes:
                            rt = relocs[tgt]
                            out_edges[fde_start].add((rt, f"reloc_{mn}"))
                            in_any_code[rt].add(fde_start)
                            if is_h:
                                h_callees[fde_start].add(rt)
                        if is_h:
                            for delta in (0, -8, -16):
                                if (tgt + delta) in locs:
                                    h_loc_files[fde_start].add(locs[tgt + delta][0])
                        if (dro_lo <= tgt < dro_hi) or (dat_lo <= tgt < dat_hi):
                            data_refs[tgt].add(fde_start)
        if is_h:
            h_last_mn[fde_start] = last_mn
            h_insns[fde_start] = ins_list

    non_fde_exec_hits = 0
    for sname in (".plt", "__lcxx_override"):
        sc = elf.secs.get(sname)
        if not sc:
            continue
        raw = elf.read(sc["addr"], sc["size"])
        if not raw:
            continue
        for ins in md.disasm(raw, sc["addr"]):
            nip = ins.address + ins.size
            for op in ins.operands:
                if op.type == X86_OP_IMM and op.imm in hrest_set:
                    non_fde_exec_hits += 1
                elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    t = nip + op.mem.disp
                    if t in hrest_set or relocs.get(t) in hrest_set:
                        non_fde_exec_hits += 1

    data_ptr_to_slots: Dict[int, List[int]] = collections.defaultdict(list)
    for sl, addend in relocs.items():
        if (dro_lo <= addend < dro_hi) or (dat_lo <= addend < dat_hi):
            data_ptr_to_slots[addend].append(sl)

    rows: List[Dict[str, str]] = []
    for h in sorted(hrest_set):
        end = text_fdes[h]
        sz = end - h
        slots = relocs_rev.get(h, [])
        vt_owners: List[Tuple[int, int, int, str]] = []
        for sl in slots:
            vt_owners.extend(
                trace_slot_vtables(
                    elf,
                    relocs,
                    data_refs,
                    data_ptr_to_slots,
                    t_lo,
                    t_hi,
                    dro_lo,
                    dro_hi,
                    dat_lo,
                    dat_hi,
                    sl,
                )
            )
        vt_bases = {b for _, b, _, _ in vt_owners}
        vt_fns = {fn for fn, _, _, _ in vt_owners}
        vt_kinds = {k for _, _, _, k in vt_owners}

        rk: Set[str] = set()
        if in_direct_call[h]:
            rk.add("direct_call")
        if in_direct_jmp[h]:
            rk.add("direct_jmp")
        if in_direct_jcc[h]:
            rk.add("direct_jcc")
        if in_direct_lea[h]:
            rk.add("direct_lea_mov")
        if in_slot_call[h]:
            rk.add("reloc_call_jmp")
        if in_slot_lea[h]:
            rk.add("reloc_lea_mov")
        rk.update(vt_kinds)
        if slots and not (vt_kinds or in_slot_call[h] or in_slot_lea[h]):
            rk.add("data_slot_other")
        if h in init_fini_hits:
            rk.add("init_fini")
        ref_kinds_str = ",".join(sorted(rk)) if rk else "none"

        direct_callers = in_direct_call[h] | in_direct_jmp[h] | in_direct_jcc[h]
        if direct_callers:
            primary_ref = "direct_call"
        elif slots:
            primary_ref = "reloc_slot"
        elif in_direct_lea[h]:
            primary_ref = "lea_ptr"
        else:
            primary_ref = "unreferenced"

        g_dc = direct_callers & g_set
        g_dlea = in_direct_lea[h] & g_set
        g_sc = in_slot_call[h] & g_set
        g_slea = in_slot_lea[h] & g_set
        g_vt = vt_fns & g_set
        g_out = {dst for dst, _ in out_edges[h] if dst in g_set}
        g_all = g_dc | g_dlea | g_sc | g_slea | g_vt | g_out
        game_connected = bool(g_all)

        if not game_connected:
            game_conn_mode = "none"
        elif g_dc:
            game_conn_mode = "direct_g"
        elif g_vt and g_out and not direct_callers:
            game_conn_mode = "vtable_and_jcc_to_g_zero_direct"
        elif (g_vt or g_dlea or g_sc or g_slea) and not direct_callers:
            game_conn_mode = "vtable_only_zero_direct"
        elif g_out:
            game_conn_mode = "callee_to_g"
        else:
            game_conn_mode = "indirect_g"

        game_2hop = False
        if not game_connected:
            all_in = (
                direct_callers
                | in_direct_lea[h]
                | in_slot_call[h]
                | in_slot_lea[h]
                | vt_fns
            )
            via_in = any(bool(in_any_code[x] & g_set) for x in all_in)
            via_out = any(
                any(d in g_set for d, _ in out_edges[c]) for c in h_callees[h]
            )
            game_2hop = via_in or via_out

        if g_all:
            gn_list = []
            for ga in sorted(g_all)[:4]:
                nm = names.get(ga, "").split("::")[-1]
                gn_list.append(f"0x{ga:x}:{nm}" if nm else f"0x{ga:x}")
            g_neighbors_str = ",".join(gn_list)
        else:
            g_neighbors_str = "-"

        lfiles = h_loc_files.get(h, set())
        if not lfiles:
            loc_family = "none"
        elif any(fn.startswith("src/") for fn in lfiles):
            loc_family = "src"
        elif any("godot" in fn for fn in lfiles):
            loc_family = "godot"
        elif any(fn.startswith("library/") or "/rustc/" in fn for fn in lfiles):
            loc_family = "std"
        else:
            loc_family = "third_party"

        # Programmatic binary proof check for verdict=resolved
        proven = prove_resolved_from_binary(
            h, h_code[h], h_insns[h], elf, relocs, vt_owners, g_set, names
        )
        tgts = h_callees[h]
        if proven is not None:
            struct_family, evidence_note = proven
            verdict = "resolved"
            evidence_tier = "观测"
        else:
            verdict = "preclass"
            evidence_tier = "推断"
            # Heuristic structural pre-classification (strictly `推断`):
            # Never label panic::Location-bearing functions (like godot init or
            # async HTTP/TLS futures) as pure dealloc_drop_glue!
            if loc_family == "godot":
                struct_family = "godot_init_or_glue"
            elif lfiles:
                struct_family = "loc_anchored_crate_body"
            elif h in h_is_noop_ret:
                struct_family = "noop_ret_1B"
            elif sz <= 32 and FMT_WRITE_STR_VA in tgts:
                struct_family = "tiny_fmt_write_str_stub"
            elif sz <= 32 and (
                FMT_STR_DBG_VA in tgts
                or FMT_STR_DISP_VA in tgts
                or FMT_WRITE_FMT_VA in tgts
            ):
                struct_family = "tiny_fmt_delegate_stub"
            elif DEALLOC_VA in tgts and sz <= 64:
                struct_family = "dealloc_drop_glue_le64"
            elif DEALLOC_VA in tgts:
                struct_family = "dealloc_drop_glue_gt64"
            elif h in h_has_lock:
                struct_family = "atomic_arc_drop_or_sync"
            elif sz <= 32 and h_last_mn.get(h) == "jmp":
                struct_family = "tiny_tailjmp_thunk_le32"
            elif sz <= 32:
                struct_family = "tiny_other_le32"
            elif (
                FMT_WRITE_STR_VA in tgts
                or FMT_DBG_TUPLE_VA in tgts
                or FMT_WRITE_FMT_VA in tgts
            ):
                struct_family = "fmt_debug_display_impl"
            else:
                struct_family = "general_body_gt32"

            if h in GAME_PRECLASS_NOTES:
                evidence_note = GAME_PRECLASS_NOTES[h]
            elif lfiles:
                short_locs = sorted({os.path.basename(x) for x in lfiles})[:3]
                evidence_note = f"loc={','.join(short_locs)}"
            elif vt_bases:
                vlist = ",".join(f"0x{b:x}" for b in sorted(vt_bases)[:2])
                evidence_note = f"vt={vlist}"
            else:
                evidence_note = "-"

        rows.append(
            {
                "fde_start": f"0x{h:x}",
                "fde_end": f"0x{end:x}",
                "fde_size": str(sz),
                "size_bucket": size_bucket_label(sz),
                "addr_region": addr_region_label(h),
                "has_lsda": "true" if fde_lsda[h] else "false",
                "ref_kinds": ref_kinds_str,
                "primary_ref": primary_ref,
                "direct_caller_cnt": str(len(direct_callers)),
                "reloc_slot_cnt": str(len(slots)),
                "vtable_base_cnt": str(len(vt_bases)),
                "game_connected": "true" if game_connected else "false",
                "game_conn_mode": game_conn_mode,
                "game_2hop": "true" if game_2hop else "false",
                "g_neighbors": g_neighbors_str,
                "loc_family": loc_family,
                "struct_family": struct_family,
                "verdict": verdict,
                "evidence_tier": evidence_tier,
                "evidence_note": evidence_note,
            }
        )

    meta: Dict[str, Any] = {
        "so_sha256": so_sha,
        "text_fdes_count": len(text_fdes),
        "ghidra_count": len(gh_set),
        "g_count": len(g_set),
        "g_sha256": g_fingerprint(g_set),
        "hrest_count": len(hrest_set),
        "reloc_count": len(relocs),
        "pos_got_target": relocs.get(POS_GOT_SLOT, 0),
        "init_fini_hits": len(init_fini_hits),
        "non_fde_exec_hits": non_fde_exec_hits,
        "elf": elf,
        "relocs": relocs,
        "data_refs": data_refs,
        "data_ptr_to_slots": data_ptr_to_slots,
        "t_lo": t_lo,
        "t_hi": t_hi,
        "dro_lo": dro_lo,
        "dro_hi": dro_hi,
        "dat_lo": dat_lo,
        "dat_hi": dat_hi,
        "gh_set": gh_set,
        "g_set": g_set,
        "hrest_set": hrest_set,
    }
    return rows, meta


def validate_rows(
    rows: List[Dict[str, str]],
    expected_rows: List[Dict[str, str]],
    gh_set: Set[int],
) -> List[str]:
    """Validate ALL 20 TSV columns against independent recomputation (no assert!)."""
    errs: List[str] = []
    if len(rows) != 1334:
        errs.append(f"Expected 1334 rows, got {len(rows)}")
    seen: Set[int] = set()
    for i, r in enumerate(rows):
        a = int(r["fde_start"], 16)
        if a in seen:
            errs.append(f"Row {i}: duplicate fde_start 0x{a:x}")
        seen.add(a)
        if a in gh_set:
            errs.append(f"Row {i}: OFF-DENOMINATOR VIOLATION 0x{a:x} in Ghidra 13263")
        if r["verdict"] not in ("preclass", "resolved"):
            errs.append(f"Row {i}: invalid verdict {r['verdict']!r}")
        if r["verdict"] == "preclass" and r["evidence_tier"] != "推断":
            errs.append(f"Row {i}: preclass row must have evidence_tier='推断'")
        if r["verdict"] == "resolved" and r["evidence_tier"] != "观测":
            errs.append(f"Row {i}: resolved row must have evidence_tier='观测'")
        if r["game_connected"] not in ("true", "false"):
            errs.append(f"Row {i}: invalid game_connected {r['game_connected']!r}")
    if len(rows) == len(expected_rows):
        for i, (got, exp) in enumerate(zip(rows, expected_rows)):
            if got != exp:
                diff_k = [k for k in TSV_COLUMNS if got.get(k) != exp.get(k)]
                errs.append(f"Row {i} ({got.get('fde_start')}): mismatch in {diff_k}")
                if len(errs) >= 15:
                    break
    return errs


def run_negative_tests(
    expected_rows: List[Dict[str, str]], meta: Dict[str, Any]
) -> List[str]:
    """Built-in negative tests proving the validator & vtable tracer reject bad data."""
    errs: List[str] = []
    elf: SimpleElf64 = meta["elf"]
    relocs: Dict[int, int] = meta["relocs"]
    data_refs: Dict[int, Set[int]] = meta["data_refs"]
    data_ptr_to_slots: Dict[int, List[int]] = meta["data_ptr_to_slots"]
    gh_set: Set[int] = meta["gh_set"]
    g_set: Set[int] = meta["g_set"]

    # Neg-1: Corrupting game_connected on 0x3dcb90 must fail validation
    bad1 = [dict(r) for r in expected_rows]
    for r in bad1:
        if r["fde_start"] == "0x3dcb90":
            r["game_connected"] = "false"
            break
    if not validate_rows(bad1, expected_rows, gh_set):
        errs.append("NEG-1 FAILED: flipping game_connected on 0x3dcb90 was not caught")

    # Neg-2: Injecting a Ghidra-denominator address must trigger off-denominator error
    bad2 = [dict(r) for r in expected_rows]
    bad2[0]["fde_start"] = f"0x{min(gh_set):x}"
    v2 = validate_rows(bad2, expected_rows, gh_set)
    if not any("OFF-DENOMINATOR VIOLATION" in e for e in v2):
        errs.append("NEG-2 FAILED: Ghidra denominator injection was not caught")

    # Neg-3: .got slot (0x9bc3b0 -> 0x74f5a0) MUST return [] from trace_slot_vtables
    got_owners = trace_slot_vtables(
        elf,
        relocs,
        {0x9BC378: {0x4FEDC0}},
        {},
        meta["t_lo"],
        meta["t_hi"],
        meta["dro_lo"],
        meta["dro_hi"],
        meta["dat_lo"],
        meta["dat_hi"],
        0x9BC3B0,
    )
    if got_owners:
        errs.append(f"NEG-3 FAILED: .got slot walk returned false owners {got_owners}")

    # Neg-4: panic::Location at 0x957568 preceding vtable slot 0x9575d8 (+0x70)
    # MUST NOT be accepted as a Rust vtable header!
    if is_rust_vtable_header(
        elf, relocs, meta["t_lo"], meta["t_hi"], 0x957568, 0x9575D8
    ):
        errs.append("NEG-4 FAILED: panic::Location 0x957568 misclassified as vtable")

    # Neg-5: Invalid verdict value must fail validation
    bad5 = [dict(r) for r in expected_rows]
    bad5[0]["verdict"] = "implemented"
    if not validate_rows(bad5, expected_rows, gh_set):
        errs.append("NEG-5 FAILED: invalid verdict 'implemented' was not caught")

    # Neg-6: Adjacent-vtable +0x20 bleed check on 0x955a58 (0x43c730) and 0x957510 (0x45f210)
    # Both are +0x00 drop headers of their OWN vtables and must NOT bleed into G!
    for sl, forbidden_base in ((0x955A58, 0x955A38), (0x957510, 0x9574F0)):
        owners = trace_slot_vtables(
            elf,
            relocs,
            data_refs,
            data_ptr_to_slots,
            meta["t_lo"],
            meta["t_hi"],
            meta["dro_lo"],
            meta["dro_hi"],
            meta["dat_lo"],
            meta["dat_hi"],
            sl,
        )
        if any(b == forbidden_base for _, b, _, _ in owners):
            errs.append(f"NEG-6 FAILED: slot 0x{sl:x} bled into 0x{forbidden_base:x}")
        if any(fn in g_set for fn, _, _, _ in owners):
            errs.append(f"NEG-6 FAILED: slot 0x{sl:x} produced false G owner")

    # Neg-7: Overclaiming evidence_tier='观测' on a preclass row must fail validation
    bad7 = [dict(r) for r in expected_rows]
    for r in bad7:
        if r["verdict"] == "preclass":
            r["evidence_tier"] = "观测"
            break
    if not validate_rows(bad7, expected_rows, gh_set):
        errs.append("NEG-7 FAILED: evidence_tier='观测' on preclass row was not caught")

    # Neg-8: Swapping evidence_note between two resolved rows must fail validation
    bad8 = [dict(r) for r in expected_rows]
    res_idx = [i for i, r in enumerate(bad8) if r["verdict"] == "resolved"]
    if len(res_idx) >= 2:
        i0, i1 = res_idx[0], res_idx[1]
        bad8[i0]["evidence_note"], bad8[i1]["evidence_note"] = (
            bad8[i1]["evidence_note"],
            bad8[i0]["evidence_note"],
        )
        if not validate_rows(bad8, expected_rows, gh_set):
            errs.append("NEG-8 FAILED: swapping evidence_note on resolved rows not caught")

    return errs


def write_tsv(path: str, rows: List[Dict[str, str]]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TSV_COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def read_tsv(path: str) -> List[Dict[str, str]]:
    with open(path, "r", encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Task H off-denominator H_rest scanner/verifier"
    )
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--write",
        action="store_true",
        help="Generate re/fixtures/v2_task_h_missing_fdes.tsv",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="Recompute, verify TSV, and run negative tests",
    )
    args = ap.parse_args()

    ref_dir = resolve_reference_dir()
    rows, meta = analyze_h_rest(ref_dir)

    ctrl_errs: List[str] = []
    if meta["so_sha256"] != EXPECTED_SO_SHA256:
        ctrl_errs.append(f"SO sha256 mismatch: {meta['so_sha256']}")
    if meta["pos_got_target"] != POS_GOT_TARGET:
        ctrl_errs.append(f"POS GOT 0x{POS_GOT_SLOT:x} -> 0x{meta['pos_got_target']:x}")
    if meta["text_fdes_count"] != 13426:
        ctrl_errs.append(f"Expected 13426 .text FDEs, got {meta['text_fdes_count']}")
    if meta["ghidra_count"] != 13263:
        ctrl_errs.append(f"Expected 13263 Ghidra starts, got {meta['ghidra_count']}")
    if meta["g_count"] != EXPECTED_G_COUNT or meta["g_sha256"] != EXPECTED_G_SHA256:
        ctrl_errs.append(
            f"Expected {EXPECTED_G_COUNT} Set G entries {EXPECTED_G_SHA256}, "
            f"got {meta['g_count']} entries {meta['g_sha256']}"
        )
    if meta["hrest_count"] != 1334:
        ctrl_errs.append(f"Expected 1334 H_rest entries, got {meta['hrest_count']}")
    if ctrl_errs:
        for e in ctrl_errs:
            print(f"[FAIL] {e}", file=sys.stderr)
        return 1

    if args.write:
        write_tsv(OUT_TSV, rows)
        gc = sum(1 for r in rows if r["game_connected"] == "true")
        res = sum(1 for r in rows if r["verdict"] == "resolved")
        print(
            f"[OK] Wrote {OUT_TSV}: {len(rows)} rows "
            f"(game_connected={gc}, resolved={res}, preclass={len(rows)-res})"
        )
        return 0

    if not os.path.isfile(OUT_TSV):
        print(f"[FAIL] Missing {OUT_TSV}", file=sys.stderr)
        return 1
    disk_rows = read_tsv(OUT_TSV)
    errs = validate_rows(disk_rows, rows, meta["gh_set"])
    errs.extend(run_negative_tests(rows, meta))

    by_addr = {r["fde_start"]: r for r in disk_rows}
    if by_addr.get("0x3dcb90", {}).get("game_connected") != "true":
        errs.append("POS-CTRL FAILED: 0x3dcb90 must be game_connected=true")
    if by_addr.get("0x39ef10", {}).get("game_connected") != "true":
        errs.append("POS-CTRL FAILED: 0x39ef10 must be game_connected=true")
    if by_addr.get("0x47f810", {}).get("game_connected") != "true":
        errs.append("POS-CTRL FAILED: 0x47f810 must be game_connected=true")
    if by_addr.get("0x43c730", {}).get("game_connected") != "false":
        errs.append("POS-CTRL FAILED: 0x43c730 must be game_connected=false")
    if by_addr.get("0x45f210", {}).get("game_connected") != "false":
        errs.append("POS-CTRL FAILED: 0x45f210 must be game_connected=false")

    if errs:
        for e in errs:
            print(f"[FAIL] {e}", file=sys.stderr)
        return 1

    gc = sum(1 for r in disk_rows if r["game_connected"] == "true")
    g2 = sum(1 for r in disk_rows if r["game_2hop"] == "true")
    res = sum(1 for r in disk_rows if r["verdict"] == "resolved")
    print(
        f"[PASS] v2_task_h_missing_fdes.tsv verified: {len(disk_rows)} rows "
        f"(0 Ghidra-denom overlap, game_connected={gc}, game_2hop={g2}, "
        f"resolved={res}, preclass={len(disk_rows)-res}, "
        f"init_fini={meta['init_fini_hits']}, non_fde_exec={meta['non_fde_exec_hits']}, "
        f"8/8 negative tests passed)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
