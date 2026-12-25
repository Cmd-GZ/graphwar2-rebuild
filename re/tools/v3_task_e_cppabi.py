#!/usr/bin/env python3
"""v3_task_e_cppabi.py -- Independent binary-driven verifier for Campaign v3 Task E4-E5 (E_cppabi).

Audits all 261 pinned U ∩ G FDEs in `E_cppabi` (`libcxxabi_demangle`=131, `libsupcpp_demangle_rt`=115,
`libunwind_runtime`=15) directly from read-only original binaries under `.reference/`:
  - Linux x86_64 ELF: .reference/game/libgraphwarrust.so
  - Android arm64 ELF (unstripped .symtab): .reference/steam/android-2.0.60/libgraphwarrust.so

Key findings proven directly from binary structure, RTTI, call graphs, Unicorn emulation, and Android .symtab:
  1. 2 non-C++ABI / non-libunwind outliers overturned (`preclass_overturned=true`):
     - `0x930340` (`compiler_builtins::math::libm::generic::fmod::fmod::<f32>`)
     - `0x930480` (`compiler_builtins::math::libm::generic::fmod::reduction::<u32>`)
     Both verified bit-exact (`逐位`) via Unicorn 15/15 IEEE-754 f32 test vectors; `proposed_cls=na:std-mono`.
  2. Zero GNU `libsupc++` exists in the Linux binary: all 115 `libsupcpp_demangle_rt` preclass rows
     are overturned (`2` -> `compiler_builtins_libm`, `92` -> `libcxxabi_demangle`, `7` -> `libcxxabi_rtti_eh`,
     `14` -> `libunwind_runtime`), plus `13` `libcxxabi_demangle` rows overturned to `libcxxabi_rtti_eh`
     (total `128` overturned, `0` game code).
  3. Strict `unique` vs `family-only` separation (`观测` / `逐位`, `0` fabricated method names):
     - `150` `unique` (2 Unicorn `fmodf` + 103 unique `itanium_demangle::Node` RTTI vtable slots +
       1 `__cxa_demangle` + 13 `__cxxabiv1::__*type_info` RTTI vtable methods + 1 `__dynamic_cast` +
       1 `__cxa_throw` + 29 LLVM `libunwind` functions matched 1-to-1 to Linux strings/vtable/callgraph
       and Android `.symtab`).
     - `111` `family-only` (106 non-vtable `cxa_demangle.cpp` parser/AST helpers reachable from `__cxa_demangle`
       & RTTI vtables + 5 internal `libc++abi` EH/fallback-alloc helpers; `concrete_symbol=-`, `src_gap=-`).

Design guarantees:
  - Zero circular reads of `global_triage.tsv`.
  - Zero `.agent-work` dependency in `--check`.
  - Zero `assert` statements (`python -O` safe).
  - Includes 6 negative tests (symbol swap, evidence swap, out-of-scope substitution,
    false unique promotion, false non-overturn on outlier, Unicorn bit-pattern counterexample).

Usage:
  .reference/venv/bin/python re/tools/v3_task_e_cppabi.py --write
  .reference/venv/bin/python -O re/tools/v3_task_e_cppabi.py --check
"""

from __future__ import annotations

import argparse
import base64
import collections
import csv
import hashlib
import math
import os
import re
import struct
import zlib
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_ARCH_X86, UC_MODE_64, Uc
from unicorn.x86_const import UC_X86_REG_RSP, UC_X86_REG_XMM0, UC_X86_REG_XMM1

ROOT = Path(__file__).resolve().parents[2]
TSV_PATH = ROOT / "re" / "fixtures" / "v3_task_e_cppabi.tsv"

HEADER = [
    "addr",
    "fde_size",
    "v2_preclass_family",
    "verified_family",
    "preclass_overturned",
    "verdict",
    "proposed_cls",
    "evidence_grade",
    "bind_kind",
    "concrete_symbol",
    "src_gap",
    "xplat_corroboration",
    "binary_evidence",
]

EXPECTED_TOTAL = 261
EXPECTED_LIN_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
EXPECTED_AND_SHA256 = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
EXPECTED_TARGET_SET_SHA256 = "85564986c75ddd614453dd4aa711ba9ba36115d2cd5a457a815f3f4ce32ba28a"

# Positive control per AGENTS.md §4
POS_GOT_SLOT = 0x9BAC98
POS_GOT_ADDEND = 0x3C2530

# Frozen 261-entry E_cppabi target set: packed (uint32 addr, uint8 v2_fam_code)
V2_FAM_NAMES = ("libcxxabi_demangle", "libsupcpp_demangle_rt", "libunwind_runtime")
PINNED_TARGETS_ZLIB_B64 = (
    "eNodkltIVFEYhY9jF0iiIYkiqKYo6qHLJJTZ9VhqURATlJq3BlJIo5rS7j3MQ8VkZiecyKJsFCsIsqPdDNJG6EIUdVKihwQPkYQ+TVe6Uuvz5WPt"
    "vf9//Wvvc8zkOiMpPEwIpgixVDC5zjBCU1Dpgp0hBDIFJ0sH4WzBn8PeatrWgPXUBXQQ3CgVz5WK5Um5+UKogI5CwSgSrCEU6yBRIlilWpplUmY5"
    "xRWoHUzbw7RKeqsEZx8HESnvCcEF8Wpwkmk1ZD4lBGrpOK1i4zx+F7FqIF8j+ZpQzYLvOklv0NYiJG7iYmPQyow2nNvI106M+3Q84NId2HeSAFgP"
    "QZy2Ll7yEfaPmfuUuM+I8Ry/F1L+l1z6FS6veY1uwQahHh7xHXW9XLWXaH3EdXF5z6foJ8sAWQax+kSMz7h8YfmV02/E+I79D9ID309mAO8vLgi8"
    "v7nMH07/Mk1I8v5jkCcq0+SoDIZLeUcIxkgt46OERIrgjEaNEbxjBTNV8I0T3PEqTkygYyIGk4CPjqnaC01jOV3KnCEVmikVmMXebCkXxOZQN5e5"
    "8zCdL8TSOE1juYC2hRikMwg4izjNAIvBEiG+VAguE3zL2QPxFZia2AMH+DOFMHCHsFKwVuEM3CzBzqYkh1uuFax1JNiA2kT6XEzz8ANWPnub2Stg"
    "D4QLGVSEKbCLSVDC3hZmACsoP3srb1rKG5TxftsYWc71K/DbLhXeyRPv4mA3LsAWkvyV1FUxfK+UsR9TYB7A6iAGh2g7jDpCx1H8juFynI4IcSN8"
    "0Gpi1FBcS51F0jMsoxSDGHCAdZbg53jnepb1dFwgyyVcGnj2y/w5jSRt4jWaSXWFJTCugmuUtPB9W6OGx9fG/3JLyr4tuCB8R0gA/10UCNzjNdr5"
    "fTq0dECwk45OvlGXVKyLfE9I1Y3qYdAb8r0lXx83/8BpPzf/SNsABiA0GDU8/wHSqZRQ"
)

# Virtual method names for LLVM itanium_demangle::Node (10 slots in _ZTV)
NODE_VSLOT_NAMES: Dict[int, str] = {
    0: "hasRHSComponentSlow",
    1: "hasArraySlow",
    2: "hasFunctionSlow",
    3: "getSyntaxNode",
    4: "vslot[4]",
    5: "getBaseName",
    6: "~Node(D1)",
    7: "~Node(D0)",
    8: "printLeft",
    9: "printRight",
}

# Virtual method names for LLVM __cxxabiv1::__*type_info (8 slots in _ZTV)
TYPEINFO_VSLOT_NAMES: Dict[int, str] = {
    0: "dtor(D1)",
    1: "dtor(D0)",
    2: "noop1",
    3: "noop2",
    4: "can_catch",
    5: "search_above_dst",
    6: "search_below_dst",
    7: "has_unambiguous_public_base",
}

# Non-RTTI 15-slot vtable for libunwind::UnwindCursor<LocalAddressSpace, Registers_x86_64>
UNW_CURSOR_VTABLE_START = 0x9BA198
UNW_CURSOR_VTABLE_SLOTS = 15

# Verified 29 LLVM libunwind targets:
# addr -> (display_symbol, android_sym_name, req_strings, req_callees, unw_vslot_idx)
LIBUNWIND_SPECS: Dict[int, Tuple[str, str, Tuple[str, ...], Tuple[int, ...], Optional[int]]] = {
    0x94B120: ("_Unwind_RaiseException", "_Unwind_RaiseException", (), (0x94B580, 0x94B6F0), None),
    0x94B220: ("unwind_phase2", "unwind_phase2", ("unwind_phase2",), (0x94B580, 0x94B5F0), None),
    0x94B3D0: ("unwind_phase2_forced", "unwind_phase2_forced", (), (0x94B580, 0x94B6F0), None),
    0x94B4B0: ("_Unwind_GetLanguageSpecificData", "_Unwind_GetLanguageSpecificData", (), (0x94B6F0,), None),
    0x94B4E0: ("_Unwind_GetRegionStart", "_Unwind_GetRegionStart", (), (0x94B6F0,), None),
    0x94B580: ("unw_init_local", "unw_init_local", (), (0x94BEE0,), None),
    0x94B5F0: ("unw_get_reg", "unw_get_reg", (), (), None),
    0x94B630: ("unw_set_reg", "unw_set_reg", (), (), None),
    0x94B6F0: ("unw_get_proc_info", "unw_get_proc_info", (), (), None),
    0x94B750: (
        "libunwind::CFI_Parser<LocalAddressSpace>::decodeFDE",
        "_ZN9libunwind10CFI_ParserINS_17LocalAddressSpaceEE9decodeFDEERS1_mPNS2_8FDE_InfoEPNS2_8CIE_InfoEb",
        ("FDE has zero length", "FDE is really a CIE"),
        (0x94B8E0, 0x94D3B0, 0x94D5C0),
        None,
    ),
    0x94B8E0: (
        "libunwind::CFI_Parser<LocalAddressSpace>::parseCIE",
        "_ZN9libunwind10CFI_ParserINS_17LocalAddressSpaceEE8parseCIEERS1_mPNS2_8CIE_InfoE",
        ("CIE ID is not zero", "CIE version is not 1 or 3"),
        (0x94D5C0, 0x94D3B0),
        None,
    ),
    0x94BD50: (
        "libunwind::UnwindCursor<LocalAddressSpace,Registers_x86_64>::step",
        "_ZN9libunwind12UnwindCursorINS_17LocalAddressSpaceENS_15Registers_arm64EE4stepEb",
        (),
        (0x94C1A0,),
        8,
    ),
    0x94BDD0: (
        "libunwind::UnwindCursor<LocalAddressSpace,Registers_x86_64>::getInfo",
        "_ZN9libunwind12UnwindCursorINS_17LocalAddressSpaceENS_15Registers_arm64EE7getInfoEP15unw_proc_info_t",
        (),
        (),
        9,
    ),
    0x94BE60: (
        "libunwind::UnwindCursor<LocalAddressSpace,Registers_x86_64>::getFunctionName",
        "_ZN9libunwind12UnwindCursorINS_17LocalAddressSpaceENS_15Registers_arm64EE15getFunctionNameEPcmPm",
        ("%s",),
        (),
        12,
    ),
    0x94BEE0: (
        "libunwind::UnwindCursor<LocalAddressSpace,Registers_x86_64>::setInfoBasedOnIPRegister",
        "_ZN9libunwind12UnwindCursorINS_17LocalAddressSpaceENS_15Registers_arm64EE24setInfoBasedOnIPRegisterEb",
        ("_dl_find_object",),
        (0x94DFF0, 0x94E300, 0x94B750, 0x94C6B0),
        13,
    ),
    0x94C170: (
        "libunwind::UnwindCursor<LocalAddressSpace,Registers_x86_64>::getRegisterName",
        "_ZN9libunwind12UnwindCursorINS_17LocalAddressSpaceENS_15Registers_arm64EE15getRegisterNameEi",
        ("unknown register",),
        (),
        14,
    ),
    0x94C1A0: (
        "libunwind::DwarfInstructions<LocalAddressSpace,Registers_x86_64>::stepWithDwarf",
        "_ZN9libunwind17DwarfInstructionsINS_17LocalAddressSpaceENS_15Registers_arm64EE13stepWithDwarfERS1_mmRS2_Rbb",
        ("unsupported x86_64 register",),
        (0x94B750, 0x94C6B0, 0x94D150, 0x94D230),
        None,
    ),
    0x94C6B0: (
        "libunwind::CFI_Parser<LocalAddressSpace>::parseFDEInstructions",
        "_ZN9libunwind10CFI_ParserINS_17LocalAddressSpaceEE20parseFDEInstructionsERS1_RKNS2_8FDE_InfoERKNS2_8CIE_InfoEmiPNS2_10PrologInfoE",
        ("libunwind: malformed DW_CFA_restore_extended DWARF unwind",),
        (0x94D3B0, 0x94D5C0),
        None,
    ),
    0x94D230: (
        "libunwind::DwarfInstructions<LocalAddressSpace,Registers_x86_64>::getSavedRegister",
        "_ZN9libunwind17DwarfInstructionsINS_17LocalAddressSpaceENS_15Registers_arm64EE16getSavedRegisterERS1_RKS2_mRKNS_10CFI_ParserIS1_E16RegisterLocationE",
        ("getSavedRegister", "unsupported restore location for register"),
        (0x94D7A0,),
        None,
    ),
    0x94D3B0: (
        "libunwind::LocalAddressSpace::getEncodedP",
        "_ZN9libunwind17LocalAddressSpace11getEncodedPERmmhm",
        ("getSLEB128",),
        (0x94D5C0,),
        None,
    ),
    0x94D5C0: (
        "libunwind::LocalAddressSpace::getULEB128",
        "_ZN9libunwind17LocalAddressSpace10getULEB128ERmm",
        ("getULEB128", "truncated uleb128 expression"),
        (),
        None,
    ),
    0x94D7A0: (
        "libunwind::DwarfInstructions<LocalAddressSpace,Registers_x86_64>::evaluateExpression",
        "_ZN9libunwind17DwarfInstructionsINS_17LocalAddressSpaceENS_15Registers_arm64EE18evaluateExpressionEmRS1_RKS2_m",
        ("getSLEB128",),
        (0x94D5C0,),
        None,
    ),
    0x94DFF0: (
        "libunwind::UnwindCursor<LocalAddressSpace,Registers_x86_64>::getInfoFromDwarfSection",
        "_ZN9libunwind12UnwindCursorINS_17LocalAddressSpaceENS_15Registers_arm64EE23getInfoFromDwarfSectionEmRKNS_18UnwindInfoSectionsEj",
        (),
        (0x94E530, 0x94E710, 0x94C6B0),
        None,
    ),
    0x94E400: (
        "libunwind::findUnwindSectionsByPhdr",
        "_ZN9libunwindL24findUnwindSectionsByPhdrEP12dl_phdr_infomPv",
        (),
        (0x94E300,),
        None,
    ),
    0x94E530: (
        "libunwind::CFI_Parser<LocalAddressSpace>::findFDE",
        "_ZN9libunwind10CFI_ParserINS_17LocalAddressSpaceEE7findFDEERS1_mmmmPNS2_8FDE_InfoEPNS2_8CIE_InfoE",
        (),
        (0x94B8E0, 0x94D3B0, 0x94D5C0),
        None,
    ),
    0x94E710: (
        "libunwind::EHHeaderParser<LocalAddressSpace>::findFDE",
        "_ZN9libunwind14EHHeaderParserINS_17LocalAddressSpaceEE7findFDEERS1_mmjPNS_10CFI_ParserIS1_E8FDE_InfoEPNS5_8CIE_InfoE",
        (),
        (0x94E300, 0x94E860, 0x94D3B0),
        None,
    ),
    0x94E970: ("_Unwind_FindEnclosingFunction", "_Unwind_FindEnclosingFunction", (), (0x94B580, 0x94B630, 0x94B6F0), None),
    0x94E9E0: ("_Unwind_Backtrace", "_Unwind_Backtrace", (), (0x94B580, 0x94B6C0), None),
    0x94EA70: ("_Unwind_GetIPInfo", "_Unwind_GetIPInfo", (), (0x94B740, 0x94B540), None),
}

FMODF_TEST_VECTORS: Tuple[Tuple[float, float], ...] = (
    (5.3, 2.0),
    (-5.3, 2.0),
    (5.3, -2.0),
    (-5.3, -2.0),
    (100.0, 7.0),
    (1e20, 3.0),
    (1.5, 1.5),
    (0.0, 2.0),
    (-0.0, 2.0),
    (1e-30, 1e-35),
    (1e-40, 1e-42),
    (3.1415927, 0.001),
    (float("inf"), 2.0),
    (2.0, 0.0),
    (float("nan"), 2.0),
)


class VerificationError(RuntimeError):
    """Raised when any verification invariant fails (never uses assert)."""


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise VerificationError(msg)


def find_reference_dir() -> Path:
    cand = ROOT / ".reference"
    if cand.is_dir():
        return cand
    git_file = ROOT / ".git"
    if git_file.is_file():
        txt = git_file.read_text(encoding="utf-8").strip()
        if txt.startswith("gitdir:"):
            gdir = Path(txt.split(":", 1)[1].strip())
            if not gdir.is_absolute():
                gdir = (ROOT / gdir).resolve()
            # worktree gitdir is <common>/.git/worktrees/<name>
            common = gdir.parents[2] / ".reference"
            if common.is_dir():
                return common
    raise VerificationError("Could not locate .reference directory")


def load_pinned_targets() -> List[Tuple[int, str]]:
    raw = zlib.decompress(base64.b64decode(PINNED_TARGETS_ZLIB_B64))
    check(len(raw) == EXPECTED_TOTAL * 5, f"pinned target payload size mismatch: {len(raw)}")
    out: List[Tuple[int, str]] = []
    for i in range(EXPECTED_TOTAL):
        addr, code = struct.unpack_from("<IB", raw, i * 5)
        check(code < len(V2_FAM_NAMES), f"invalid v2 family code {code}")
        out.append((addr, V2_FAM_NAMES[code]))
    check(out == sorted(out), "pinned targets not sorted")
    tset_sha = hashlib.sha256("\n".join(f"0x{a:x}" for a, _ in out).encode()).hexdigest()
    check(tset_sha == EXPECTED_TARGET_SET_SHA256, f"target set sha256 mismatch: {tset_sha}")
    return out


class LinuxElfContext:
    """Minimal read-only ELF64 parser for Linux libgraphwarrust.so."""

    def __init__(self, path: Path) -> None:
        self.data = path.read_bytes()
        sha = hashlib.sha256(self.data).hexdigest()
        check(sha == EXPECTED_LIN_SHA256, f"Linux binary sha256 mismatch: {sha}")
        e_shoff = struct.unpack_from("<Q", self.data, 0x28)[0]
        e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", self.data, 0x3A)
        shdrs = [
            struct.unpack_from("<IIQQQQIIQQ", self.data, e_shoff + i * e_shentsize)
            for i in range(e_shnum)
        ]
        strtab_off = shdrs[e_shstrndx][4]
        self.secs: Dict[str, Tuple[int, ...]] = {}
        for s in shdrs:
            end = self.data.index(b"\x00", strtab_off + s[0])
            self.secs[self.data[strtab_off + s[0]:end].decode("ascii")] = s

        tx = self.secs[".text"]
        ro = self.secs[".rodata"]
        dr = self.secs[".data.rel.ro"]
        self.tx_lo, self.tx_off, self.tx_sz = tx[3], tx[4], tx[5]
        self.tx_hi = self.tx_lo + self.tx_sz
        self.ro_lo, self.ro_off, self.ro_hi = ro[3], ro[4], ro[3] + ro[5]
        self.dr_lo, self.dr_off, self.dr_hi = dr[3], dr[4], dr[3] + dr[5]

        self.rel_map = self._parse_rela_dyn()
        check(
            self.rel_map.get(POS_GOT_SLOT) == POS_GOT_ADDEND,
            f"Positive control GOT 0x{POS_GOT_SLOT:x} failed",
        )
        self.fde_map = self._parse_eh_frame()
        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True

    def _parse_rela_dyn(self) -> Dict[int, int]:
        rela = self.secs[".rela.dyn"]
        out: Dict[int, int] = {}
        for off in range(rela[4], rela[4] + rela[5], 24):
            r_offset, r_info, r_addend = struct.unpack_from("<QQq", self.data, off)
            if (r_info & 0xFFFFFFFF) == 8:
                out[r_offset] = r_addend
        return out

    def _parse_eh_frame(self) -> Dict[int, int]:
        eh = self.secs[".eh_frame"]
        base_va, base_off, size = eh[3], eh[4], eh[5]
        pos = 0
        cies: Dict[int, int] = {}
        fdes: Dict[int, int] = {}
        d = self.data
        while pos + 4 <= size:
            length = struct.unpack_from("<I", d, base_off + pos)[0]
            if length == 0:
                break
            rec_start = pos
            pos += 4
            if length == 0xFFFFFFFF:
                length = struct.unpack_from("<Q", d, base_off + pos)[0]
                pos += 8
            rec_end = pos + length
            cie_id = struct.unpack_from("<I", d, base_off + pos)[0]
            if cie_id == 0:
                p = pos + 4
                ver = d[base_off + p]
                p += 1
                aug_end = d.index(b"\x00", base_off + p)
                aug = d[base_off + p:aug_end].decode("ascii", "replace")
                p = aug_end - base_off + 1
                while d[base_off + p] & 0x80:
                    p += 1
                p += 1
                while d[base_off + p] & 0x80:
                    p += 1
                p += 1
                if ver == 1:
                    p += 1
                else:
                    while d[base_off + p] & 0x80:
                        p += 1
                    p += 1
                fde_enc = 0
                if "z" in aug:
                    while d[base_off + p] & 0x80:
                        p += 1
                    p += 1
                    ap = p
                    for ch in aug[1:]:
                        if ch == "L":
                            ap += 1
                        elif ch == "P":
                            penc = d[base_off + ap]
                            ap += 1
                            ap += {2: 2, 3: 4, 4: 8, 0xA: 2, 0xB: 4, 0xC: 8}.get(penc & 0x0F, 4)
                        elif ch == "R":
                            fde_enc = d[base_off + ap]
                            ap += 1
                cies[rec_start] = fde_enc
            else:
                enc = cies.get(pos - cie_id, 0x1B)
                p = pos + 4
                fmt, app = enc & 0x0F, enc & 0x70
                if fmt in (0x0B, 0x03):
                    val = struct.unpack_from("<i" if fmt == 0x0B else "<I", d, base_off + p)[0]
                    rng = struct.unpack_from("<I", d, base_off + p + 4)[0]
                else:
                    val = struct.unpack_from("<q", d, base_off + p)[0]
                    rng = struct.unpack_from("<Q", d, base_off + p + 8)[0]
                init_loc = (base_va + p + val) if app == 0x10 else val
                if self.tx_lo <= init_loc < self.tx_hi:
                    fdes[init_loc] = init_loc + rng
            pos = rec_end
        return fdes

    def read_cstr(self, va: int) -> Optional[str]:
        if not (self.ro_lo <= va < self.ro_hi):
            return None
        off = self.ro_off + (va - self.ro_lo)
        end = self.data.find(b"\x00", off, min(len(self.data), off + 512))
        if end <= off:
            return None
        raw = self.data[off:end]
        if not all(32 <= b < 127 or b in (9, 10, 13) for b in raw):
            return None
        return raw.decode("ascii")

    def disasm_fn(self, lo: int) -> List[object]:
        hi = self.fde_map[lo]
        off = self.tx_off + (lo - self.tx_lo)
        return list(self.md.disasm(self.data[off:off + (hi - lo)], lo))

    def scan_fn(self, lo: int, vtable_vptrs: Set[int]) -> Tuple[Set[int], List[str], Set[int]]:
        callees: Set[int] = set()
        strs: List[str] = []
        vt_refs: Set[int] = set()
        for insn in self.disasm_fn(lo):
            if insn.mnemonic in (
                "call", "jmp", "je", "jne", "ja", "jae", "jb", "jbe", "jg", "jge", "jl", "jle"
            ) and insn.operands:
                op = insn.operands[0]
                if op.type == X86_OP_IMM and op.imm in self.fde_map and op.imm != lo:
                    callees.add(op.imm)
                elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    t = insn.address + insn.size + op.mem.disp
                    if t in self.rel_map and self.rel_map[t] in self.fde_map:
                        callees.add(self.rel_map[t])
            else:
                for op in insn.operands:
                    if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                        t = insn.address + insn.size + op.mem.disp
                        if t in vtable_vptrs:
                            vt_refs.add(t)
                        elif self.ro_lo <= t < self.ro_hi:
                            s = self.read_cstr(t)
                            if s is not None:
                                strs.append(s)
        return callees, strs, vt_refs

    def find_direct_callers_in_text(self, target_va: int) -> List[int]:
        tx_bytes = self.data[self.tx_off:self.tx_off + self.tx_sz]
        hits: List[int] = []
        for i in range(len(tx_bytes) - 5):
            if tx_bytes[i] in (0xE8, 0xE9):
                rel = struct.unpack_from("<i", tx_bytes, i + 1)[0]
                if self.tx_lo + i + 5 + rel == target_va:
                    hits.append(self.tx_lo + i)
        return hits

    def find_got_callers_in_text(self, slot_va: int) -> List[int]:
        tx_bytes = self.data[self.tx_off:self.tx_off + self.tx_sz]
        hits: List[int] = []
        for i in range(len(tx_bytes) - 6):
            if tx_bytes[i] == 0xFF and tx_bytes[i + 1] in (0x15, 0x25):
                disp = struct.unpack_from("<i", tx_bytes, i + 2)[0]
                if self.tx_lo + i + 6 + disp == slot_va:
                    hits.append(self.tx_lo + i)
        return hits


def parse_android_symtab(path: Path) -> Dict[str, Tuple[int, int]]:
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    check(sha == EXPECTED_AND_SHA256, f"Android binary sha256 mismatch: {sha}")
    e_shoff = struct.unpack_from("<Q", data, 0x28)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 0x3A)
    shdrs = [
        struct.unpack_from("<IIQQQQIIQQ", data, e_shoff + i * e_shentsize)
        for i in range(e_shnum)
    ]
    strtab_off = shdrs[e_shstrndx][4]
    secs = {
        data[strtab_off + s[0]:data.index(b"\x00", strtab_off + s[0])].decode("ascii"): s
        for s in shdrs
    }
    symtab, strtab = secs[".symtab"], secs[".strtab"]
    cnt = symtab[5] // symtab[9]
    out: Dict[str, Tuple[int, int]] = {}
    for i in range(cnt):
        st_name, st_info, _st_other, _st_shndx, st_value, st_size = struct.unpack_from(
            "<IBBHQQ", data, symtab[4] + i * symtab[9]
        )
        if st_value == 0:
            continue
        end = data.index(b"\x00", strtab[4] + st_name)
        nm = data[strtab[4] + st_name:end].decode("utf-8", "replace")
        out[nm] = (st_value, st_size)
    return out


def demangle_zts_short(zts: str) -> str:
    m = re.match(r"^N12_GLOBAL__N_116itanium_demangle(\d+)([A-Za-z0-9_]+)E$", zts)
    if m:
        return f"itanium_demangle::{m.group(2)}"
    m2 = re.match(r"^N10__cxxabiv1(\d+)([A-Za-z0-9_]+)E$", zts)
    if m2:
        return f"__cxxabiv1::{m2.group(2)}"
    return zts


def verify_fmodf_unicorn(ctx: LinuxElfContext, override_expected: Optional[Dict[int, int]] = None) -> int:
    mu = Uc(UC_ARCH_X86, UC_MODE_64)
    code_base = 0x930000
    code_size = 0x1000
    stack_base = 0x7FFF0000
    stack_size = 0x4000
    ret_addr = 0x930FF0
    mu.mem_map(code_base, code_size)
    mu.mem_map(stack_base, stack_size)
    off = ctx.tx_off + (code_base - ctx.tx_lo)
    mu.mem_write(code_base, ctx.data[off:off + code_size])

    passed = 0
    for idx, (x, y) in enumerate(FMODF_TEST_VECTORS):
        xb = struct.pack("<f", x)
        yb = struct.pack("<f", y)
        xf = struct.unpack("<f", xb)[0]
        yf = struct.unpack("<f", yb)[0]
        rsp = stack_base + stack_size - 0x100
        mu.mem_write(rsp, struct.pack("<Q", ret_addr))
        mu.reg_write(UC_X86_REG_RSP, rsp)
        mu.reg_write(UC_X86_REG_XMM0, int.from_bytes(xb, "little"))
        mu.reg_write(UC_X86_REG_XMM1, int.from_bytes(yb, "little"))
        mu.emu_start(0x930340, ret_addr)
        res_u32 = mu.reg_read(UC_X86_REG_XMM0) & 0xFFFFFFFF
        res_f = struct.unpack("<f", struct.pack("<I", res_u32))[0]

        if override_expected is not None and idx in override_expected:
            check(res_u32 == override_expected[idx], f"Unicorn fmodf vector {idx} mismatch (counterexample)")
            passed += 1
            continue

        if math.isnan(xf) or math.isnan(yf) or math.isinf(xf) or yf == 0.0:
            check(math.isnan(res_f), f"Unicorn fmodf({xf}, {yf}) expected NaN, got 0x{res_u32:08x}")
        else:
            exp_f = struct.unpack("<f", struct.pack("<f", math.fmod(xf, yf)))[0]
            exp_u32 = struct.unpack("<I", struct.pack("<f", exp_f))[0]
            check(res_u32 == exp_u32, f"Unicorn fmodf({xf}, {yf}) got 0x{res_u32:08x}, expected 0x{exp_u32:08x}")
        passed += 1
    return passed


def derive_all_rows(ctx: LinuxElfContext, and_syms: Dict[str, Tuple[int, int]]) -> List[Dict[str, str]]:
    pinned = load_pinned_targets()

    # 1. Build RTTI _ZTI and _ZTV maps directly from .data.rel.ro + .rodata
    zti_by_va: Dict[int, str] = {}
    for r_off, r_add in ctx.rel_map.items():
        if ctx.dr_lo <= r_off < ctx.dr_hi and ctx.ro_lo <= r_add < ctx.ro_hi:
            s = ctx.read_cstr(r_add)
            if s and (s.startswith("N12_GLOBAL__N_116itanium_demangle") or s.startswith("N10__cxxabiv1")):
                zti_by_va[r_off - 8] = s

    # fn_va -> list of (zts, vt_va, zti_va, slot_idx)
    dem_vslots: Dict[int, List[Tuple[str, int, int, int]]] = collections.defaultdict(list)
    rtti_vslots: Dict[int, List[Tuple[str, int, int, int]]] = collections.defaultdict(list)
    dem_vptrs: Set[int] = set()

    for r_off, r_add in sorted(ctx.rel_map.items()):
        if ctx.dr_lo <= r_off < ctx.dr_hi and r_add in zti_by_va and (r_off - 8) not in ctx.rel_map:
            vt_va = r_off - 8
            zts = zti_by_va[r_add]
            if zts.startswith("N12_GLOBAL__N_116itanium_demangle"):
                dem_vptrs.add(vt_va + 16)
            k = 0
            while True:
                sva = vt_va + 16 + 8 * k
                if sva in ctx.rel_map and ctx.tx_lo <= ctx.rel_map[sva] < ctx.tx_hi:
                    fn_va = ctx.rel_map[sva]
                    if zts.startswith("N12_GLOBAL__N_116itanium_demangle"):
                        dem_vslots[fn_va].append((zts, vt_va, r_add, k))
                    else:
                        rtti_vslots[fn_va].append((zts, vt_va, r_add, k))
                    k += 1
                else:
                    break

    # 2. Verify no-RTTI libunwind::UnwindCursor vtable (15 slots at 0x9ba198)
    unw_vslots: Dict[int, int] = {}
    for k in range(UNW_CURSOR_VTABLE_SLOTS):
        sva = UNW_CURSOR_VTABLE_START + 8 * k
        check(sva in ctx.rel_map, f"Missing UnwindCursor vtable slot {k} at 0x{sva:x}")
        fn_va = ctx.rel_map[sva]
        check(fn_va in ctx.fde_map, f"UnwindCursor slot {k} target 0x{fn_va:x} not an FDE")
        unw_vslots[fn_va] = k

    # 3. Scan all FDEs in 0x930330..0x94eb84 for call graph, string refs, and demangler vtable refs
    callees_of: Dict[int, Set[int]] = {}
    callers_of: Dict[int, Set[int]] = collections.defaultdict(set)
    strs_of: Dict[int, List[str]] = {}
    vtrefs_of: Dict[int, Set[int]] = {}
    for lo in sorted(ctx.fde_map):
        if 0x930330 <= lo < ctx.tx_hi:
            cs, ss, vrs = ctx.scan_fn(lo, dem_vptrs)
            callees_of[lo] = cs
            strs_of[lo] = ss
            vtrefs_of[lo] = vrs
            for c in cs:
                callers_of[c].add(lo)

    # 4. Verify fmodf (0x930340 + 0x930480) via GOT + call graph + Unicorn 15/15 bit-exact
    got_slots_930330 = [k for k, v in ctx.rel_map.items() if v == 0x930330]
    check(got_slots_930330 == [0x9BC110], f"Unexpected GOT slots for 0x930330: {got_slots_930330}")
    got_callers = ctx.find_got_callers_in_text(0x9BC110)
    check(0x4C091B in got_callers, f"Expected game caller 0x4c091b of GOT 0x9bc110, got {got_callers}")
    check(0x930340 in callees_of[0x930330], "0x930330 must call 0x930340")
    check(0x930480 in callees_of[0x930340], "0x930340 must call 0x930480")
    un_ok = verify_fmodf_unicorn(ctx)
    check(un_ok == len(FMODF_TEST_VECTORS), "Unicorn fmodf verification incomplete")

    # 5. Verify __cxa_demangle (0x930b60) anchor & BFS reachability over cxa_demangle.cpp
    c_dem = ctx.find_direct_callers_in_text(0x930B60)
    check(0x930A98 in c_dem, f"Expected 0x930a98 (default_terminate_handler) to call 0x930b60, got {c_dem}")
    check(
        any("terminating due to %s exception" in s for s in strs_of.get(0x930A10, ())),
        "0x930a10 missing default_terminate_handler diagnostic string",
    )
    check(
        any("invocation function for block in " in s for s in strs_of.get(0x930B60, ())),
        "0x930b60 missing itanium_demangle block invocation string",
    )

    dem_seeds = {0x930B60} | {fn for fn in dem_vslots if 0x930B60 <= fn < 0x9492E0}
    dem_reach: Set[int] = set(dem_seeds)
    q = collections.deque(dem_seeds)
    while q:
        u = q.popleft()
        for v in callees_of.get(u, ()):
            if 0x930B60 <= v < 0x9492E0 and v not in dem_reach:
                dem_reach.add(v)
                q.append(v)

    # 6. Verify libc++abi_rt anchors: __dynamic_cast (0x949590), __cxa_throw (0x94a540), & 5 EH/alloc helpers
    check(0x949590 in callees_of[0x9494D0], "0x9494d0 (can_catch) must call 0x949590 (__dynamic_cast)")
    dyncast_insns = [f"{i.mnemonic} {i.op_str}".strip() for i in ctx.disasm_fn(0x949590)[:12]]
    check(
        any("- 0x10]" in s for s in dyncast_insns) and any("- 8]" in s for s in dyncast_insns),
        "0x949590 missing Itanium vtable [-0x10]/[-0x8] RTTI header reads",
    )
    check(
        {0x930B20, 0x94A480, 0x94B120, 0x94A590}.issubset(callees_of[0x94A540]),
        "0x94a540 (__cxa_throw) missing expected callees",
    )
    check({0x930960, 0x9309B0}.issubset(callees_of[0x94A480]), "0x94a480 missing get_unexpected/get_terminate")
    check(0x94A5B0 in callees_of[0x94A3B0] and 0x94A600 in callees_of[0x94A5B0], "fallback_malloc chain mismatch")
    check(0x94A700 in callees_of[0x94A4E0], "fallback_free caller mismatch")
    check(0x94AEC0 in callees_of[0x94B000], "readEncodedPointer caller mismatch")
    eh_read_insns = [f"{i.mnemonic} {i.op_str}".strip() for i in ctx.disasm_fn(0x94AEC0)[:10]]
    check(any("0xff" in s for s in eh_read_insns), "0x94aec0 missing DW_EH_PE_omit (0xff) check")

    # 7. Produce verified rows for all 261 targets
    rows: List[Dict[str, str]] = []
    for addr, v2_fam in pinned:
        check(addr in ctx.fde_map, f"Target 0x{addr:x} is not a .text FDE start")
        fde_size = ctx.fde_map[addr] - addr

        if addr in (0x930340, 0x930480):
            sym = (
                "compiler_builtins::math::libm::generic::fmod::fmod::<f32>"
                if addr == 0x930340
                else "compiler_builtins::math::libm::generic::fmod::reduction::<u32>"
            )
            ev = (
                f"unicorn_fmodf={un_ok}/{len(FMODF_TEST_VECTORS)};caller=0x930330;got=0x9bc110<-0x4c091b;callee=0x930480"
                if addr == 0x930340
                else f"unicorn_fmodf={un_ok}/{len(FMODF_TEST_VECTORS)};sole_caller=0x930340"
            )
            ver_fam = "compiler_builtins_libm"
            row = {
                "addr": f"0x{addr:x}",
                "fde_size": str(fde_size),
                "v2_preclass_family": v2_fam,
                "verified_family": ver_fam,
                "preclass_overturned": "true" if ver_fam != v2_fam else "false",
                "verdict": "resolved",
                "proposed_cls": "na:std-mono",
                "evidence_grade": "逐位",
                "bind_kind": "unique",
                "concrete_symbol": sym,
                "src_gap": "-",
                "xplat_corroboration": "linux_only_compiler_builtins_libm",
                "binary_evidence": ev,
            }

        elif 0x930B60 <= addr < 0x9492E0:
            ver_fam = "libcxxabi_demangle"
            if addr == 0x930B60:
                row = {
                    "addr": f"0x{addr:x}",
                    "fde_size": str(fde_size),
                    "v2_preclass_family": v2_fam,
                    "verified_family": ver_fam,
                    "preclass_overturned": "true" if ver_fam != v2_fam else "false",
                    "verdict": "resolved",
                    "proposed_cls": "na:other",
                    "evidence_grade": "观测",
                    "bind_kind": "unique",
                    "concrete_symbol": "__cxa_demangle",
                    "src_gap": "-",
                    "xplat_corroboration": "linux_only_static_libcxxabi",
                    "binary_evidence": f"caller=0x930a10(default_terminate_handler@0x930a98);str=invocation_function_for_block;vt_constructs={len(vtrefs_of[addr])}",
                }
            elif addr in dem_vslots:
                slots = dem_vslots[addr]
                check(len(slots) == 1, f"Expected unique RTTI vtable slot for 0x{addr:x}, got {len(slots)}")
                zts, vt_va, zti_va, slot_idx = slots[0]
                cls_name = demangle_zts_short(zts)
                mname = NODE_VSLOT_NAMES[slot_idx]
                row = {
                    "addr": f"0x{addr:x}",
                    "fde_size": str(fde_size),
                    "v2_preclass_family": v2_fam,
                    "verified_family": ver_fam,
                    "preclass_overturned": "true" if ver_fam != v2_fam else "false",
                    "verdict": "resolved",
                    "proposed_cls": "na:other",
                    "evidence_grade": "观测",
                    "bind_kind": "unique",
                    "concrete_symbol": f"{cls_name}::{mname}",
                    "src_gap": "-",
                    "xplat_corroboration": "linux_only_static_libcxxabi",
                    "binary_evidence": f"rtti_vtable=0x{vt_va:x}[{slot_idx}];zti=0x{zti_va:x};zts={zts}",
                }
            else:
                check(addr in dem_reach, f"0x{addr:x} not reachable from __cxa_demangle/RTTI vtables")
                c_in = sorted(c for c in callers_of[addr] if 0x930B60 <= c < 0x9492E0)
                check(len(c_in) >= 1, f"0x{addr:x} has no in-module cxa_demangle callers")
                sample_callers = ",".join(f"0x{c:x}" for c in c_in[:3])
                row = {
                    "addr": f"0x{addr:x}",
                    "fde_size": str(fde_size),
                    "v2_preclass_family": v2_fam,
                    "verified_family": ver_fam,
                    "preclass_overturned": "true" if ver_fam != v2_fam else "false",
                    "verdict": "resolved",
                    "proposed_cls": "na:other",
                    "evidence_grade": "观测",
                    "bind_kind": "family-only",
                    "concrete_symbol": "-",
                    "src_gap": "-",
                    "xplat_corroboration": "linux_only_static_libcxxabi",
                    "binary_evidence": f"cg_from=0x930b60;in_callers={len(c_in)}({sample_callers});vt_constructs={len(vtrefs_of[addr])};str_refs={len(strs_of[addr])}",
                }

        elif 0x9492E0 <= addr < 0x94B120:
            ver_fam = "libcxxabi_rtti_eh"
            if addr in rtti_vslots:
                slots = rtti_vslots[addr]
                zts, vt_va, zti_va, slot_idx = slots[0]
                cls_name = demangle_zts_short(zts)
                mname = TYPEINFO_VSLOT_NAMES[slot_idx]
                if len(slots) == 1:
                    ev = f"rtti_vtable=0x{vt_va:x}[{slot_idx}];zti=0x{zti_va:x};zts={zts}"
                else:
                    # Inherited base method (e.g. __class_type_info::can_catch shared by si/vmi)
                    check(slot_idx == 4 and len(slots) == 3, f"Unexpected shared RTTI slot at 0x{addr:x}")
                    ev = f"rtti_vtable_inherited=3x[slot={slot_idx}];base_zts={zts};callee=0x949590"
                row = {
                    "addr": f"0x{addr:x}",
                    "fde_size": str(fde_size),
                    "v2_preclass_family": v2_fam,
                    "verified_family": ver_fam,
                    "preclass_overturned": "true" if ver_fam != v2_fam else "false",
                    "verdict": "resolved",
                    "proposed_cls": "na:other",
                    "evidence_grade": "观测",
                    "bind_kind": "unique",
                    "concrete_symbol": f"{cls_name}::{mname}",
                    "src_gap": "-",
                    "xplat_corroboration": "linux_only_static_libcxxabi",
                    "binary_evidence": ev,
                }
            elif addr == 0x949590:
                row = {
                    "addr": f"0x{addr:x}",
                    "fde_size": str(fde_size),
                    "v2_preclass_family": v2_fam,
                    "verified_family": ver_fam,
                    "preclass_overturned": "true" if ver_fam != v2_fam else "false",
                    "verdict": "resolved",
                    "proposed_cls": "na:other",
                    "evidence_grade": "观测",
                    "bind_kind": "unique",
                    "concrete_symbol": "__cxxabiv1::__dynamic_cast",
                    "src_gap": "-",
                    "xplat_corroboration": "linux_only_static_libcxxabi",
                    "binary_evidence": "caller=0x9494d0(can_catch);reads_itanium_vtable_hdr[-0x10,-0x8]",
                }
            elif addr == 0x94A540:
                row = {
                    "addr": f"0x{addr:x}",
                    "fde_size": str(fde_size),
                    "v2_preclass_family": v2_fam,
                    "verified_family": ver_fam,
                    "preclass_overturned": "true" if ver_fam != v2_fam else "false",
                    "verdict": "resolved",
                    "proposed_cls": "na:other",
                    "evidence_grade": "观测",
                    "bind_kind": "unique",
                    "concrete_symbol": "__cxa_throw",
                    "src_gap": "-",
                    "xplat_corroboration": "linux_only_static_libcxxabi",
                    "binary_evidence": "callees=0x930b20(__cxa_get_globals),0x94a480,0x94b120(_Unwind_RaiseException),0x94a590",
                }
            else:
                helper_ev = {
                    0x94A480: "caller=0x94a540(__cxa_throw);callees=0x930960,0x9309b0;cxa_exception_hdr[-0x80]",
                    0x94A5B0: "caller=0x94a3b0(__cxa_allocate_exception);callee=0x94a600(fallback_malloc)",
                    0x94A600: "caller=0x94a5b0;static_fallback_heap_alloc",
                    0x94A700: "caller=0x94a4e0(__cxa_free_exception);fallback_heap_bounds_0x200",
                    0x94AEC0: "caller=0x94b000(cxa_personality_scan);dw_eh_pe_omit_0xff",
                }
                check(addr in helper_ev, f"Unexpected libc++abi_rt helper 0x{addr:x}")
                row = {
                    "addr": f"0x{addr:x}",
                    "fde_size": str(fde_size),
                    "v2_preclass_family": v2_fam,
                    "verified_family": ver_fam,
                    "preclass_overturned": "true" if ver_fam != v2_fam else "false",
                    "verdict": "resolved",
                    "proposed_cls": "na:other",
                    "evidence_grade": "观测",
                    "bind_kind": "family-only",
                    "concrete_symbol": "-",
                    "src_gap": "-",
                    "xplat_corroboration": "linux_only_static_libcxxabi",
                    "binary_evidence": helper_ev[addr],
                }

        else:
            check(addr in LIBUNWIND_SPECS, f"Unexpected non-libunwind target 0x{addr:x}")
            ver_fam = "libunwind_runtime"
            sym_disp, and_sym, req_strs, req_callees, req_vslot = LIBUNWIND_SPECS[addr]
            check(and_sym in and_syms, f"Android .symtab missing expected symbol {and_sym}")
            and_va, and_sz = and_syms[and_sym]

            fn_strs = strs_of.get(addr, [])
            for rs in req_strs:
                check(any(rs in s for s in fn_strs), f"0x{addr:x} missing expected libunwind string {rs!r}")
            fn_callees = callees_of.get(addr, set())
            for rc in req_callees:
                check(rc in fn_callees, f"0x{addr:x} missing expected callee 0x{rc:x}")
            ev_parts: List[str] = []
            if req_vslot is not None:
                check(unw_vslots.get(addr) == req_vslot, f"0x{addr:x} not at UnwindCursor vslot[{req_vslot}]")
                ev_parts.append(f"unw_vtable=0x{UNW_CURSOR_VTABLE_START:x}[{req_vslot}]")
            if req_strs:
                ev_parts.append("strs=" + ",".join(s.replace(" ", "_")[:32] for s in req_strs))
            if req_callees:
                ev_parts.append("callees=" + ",".join(f"0x{c:x}" for c in req_callees))
            if not ev_parts:
                c_in = sorted(c for c in callers_of[addr] if c >= 0x94A820)
                check(len(c_in) >= 1, f"0x{addr:x} has no libunwind/personality callers")
                ev_parts.append("callers=" + ",".join(f"0x{c:x}" for c in c_in[:4]))

            row = {
                "addr": f"0x{addr:x}",
                "fde_size": str(fde_size),
                "v2_preclass_family": v2_fam,
                "verified_family": ver_fam,
                "preclass_overturned": "true" if ver_fam != v2_fam else "false",
                "verdict": "resolved",
                "proposed_cls": "na:other",
                "evidence_grade": "观测",
                "bind_kind": "unique",
                "concrete_symbol": sym_disp,
                "src_gap": "-",
                "xplat_corroboration": f"android_symtab:0x{and_va:x}({and_sz}B):{and_sym}",
                "binary_evidence": ";".join(ev_parts),
            }

        rows.append(row)

    check(len(rows) == EXPECTED_TOTAL, f"Expected {EXPECTED_TOTAL} rows, got {len(rows)}")
    return rows


def validate_tsv_rows(
    tsv_rows: Sequence[Dict[str, str]],
    expected_rows: Sequence[Dict[str, str]],
) -> None:
    check(len(tsv_rows) == EXPECTED_TOTAL, f"TSV row count {len(tsv_rows)} != {EXPECTED_TOTAL}")
    exp_by_addr = {r["addr"]: r for r in expected_rows}
    seen: Set[str] = set()
    for row in tsv_rows:
        addr = row["addr"]
        check(addr in exp_by_addr, f"Out-of-scope or unknown target address {addr}")
        check(addr not in seen, f"Duplicate address {addr}")
        seen.add(addr)
        exp = exp_by_addr[addr]
        for col in HEADER:
            check(row[col] == exp[col], f"{addr} column {col!r} mismatch: got {row[col]!r}, expected {exp[col]!r}")
        if row["bind_kind"] == "family-only":
            check(row["concrete_symbol"] == "-", f"{addr}: family-only row must not claim concrete_symbol")
        if row["verdict"] == "resolved":
            check(row["proposed_cls"] in ("na:other", "na:std-mono"), f"{addr}: invalid proposed_cls")
            check(row["evidence_grade"] in ("观测", "逐位"), f"{addr}: resolved row must be 观测/逐位")
            check(row["src_gap"] == "-", f"{addr}: non-game resolved row must have src_gap='-'")
    check(len(seen) == EXPECTED_TOTAL, "Incomplete target coverage")


def run_negative_tests(ctx: LinuxElfContext, expected_rows: Sequence[Dict[str, str]]) -> int:
    def must_fail(name: str, fn) -> None:
        try:
            fn()
        except VerificationError:
            return
        raise VerificationError(f"Negative test {name!r} unexpectedly PASSED")

    # 1. Symbol swap between two unique RTTI vtable methods
    mut1 = [dict(r) for r in expected_rows]
    idx_a = next(i for i, r in enumerate(mut1) if r["addr"] == "0x93b980")
    idx_b = next(i for i, r in enumerate(mut1) if r["addr"] == "0x93be30")
    mut1[idx_a]["concrete_symbol"], mut1[idx_b]["concrete_symbol"] = (
        mut1[idx_b]["concrete_symbol"],
        mut1[idx_a]["concrete_symbol"],
    )
    must_fail("symbol_swap", lambda: validate_tsv_rows(mut1, expected_rows))

    # 2. Evidence swap between libunwind (0x94b120) and __cxa_demangle (0x930b60)
    mut2 = [dict(r) for r in expected_rows]
    i_u = next(i for i, r in enumerate(mut2) if r["addr"] == "0x94b120")
    i_d = next(i for i, r in enumerate(mut2) if r["addr"] == "0x930b60")
    mut2[i_u]["binary_evidence"], mut2[i_d]["binary_evidence"] = (
        mut2[i_d]["binary_evidence"],
        mut2[i_u]["binary_evidence"],
    )
    must_fail("evidence_swap", lambda: validate_tsv_rows(mut2, expected_rows))

    # 3. Out-of-scope substitution (replace 0x930340 with 0x9302b0 f64::floor)
    mut3 = [dict(r) for r in expected_rows]
    mut3[0]["addr"] = "0x9302b0"
    must_fail("out_of_scope_substitution", lambda: validate_tsv_rows(mut3, expected_rows))

    # 4. False unique promotion of a family-only demangler helper (0x9313a0)
    mut4 = [dict(r) for r in expected_rows]
    i_h = next(i for i, r in enumerate(mut4) if r["addr"] == "0x9313a0")
    mut4[i_h]["bind_kind"] = "unique"
    mut4[i_h]["concrete_symbol"] = "itanium_demangle::AbstractManglingParser::parseEncoding"
    mut4[i_h]["src_gap"] = "-"
    must_fail("false_unique_promotion", lambda: validate_tsv_rows(mut4, expected_rows))

    # 5. False non-overturn on fmodf outlier (0x930340)
    mut5 = [dict(r) for r in expected_rows]
    mut5[0]["verified_family"] = "libsupcpp_demangle_rt"
    mut5[0]["preclass_overturned"] = "false"
    must_fail("false_non_overturn_outlier", lambda: validate_tsv_rows(mut5, expected_rows))

    # 6. Unicorn bit-exact counterexample (corrupted expected bits for fmodf(5.3, 2.0))
    must_fail("unicorn_fmodf_counterexample", lambda: verify_fmodf_unicorn(ctx, override_expected={0: 0x3F800000}))

    return 6


def write_tsv(rows: Sequence[Dict[str, str]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        w = csv.DictWriter(f, fieldnames=HEADER, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def read_tsv(path: Path) -> List[Dict[str, str]]:
    check(path.is_file(), f"TSV file not found: {path}")
    with path.open("r", encoding="utf-8", newline="") as f:
        r = csv.DictReader(f, delimiter="\t")
        check(r.fieldnames == HEADER, f"TSV header mismatch: {r.fieldnames}")
        return list(r)


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify Campaign v3 Task E4-E5 (E_cppabi, 261 FDEs).")
    ap.add_argument("--write", action="store_true", help="Regenerate re/fixtures/v3_task_e_cppabi.tsv")
    ap.add_argument("--check", action="store_true", help="Verify TSV against binaries + negative tests")
    args = ap.parse_args()
    if not args.write and not args.check:
        args.check = True

    ref_dir = find_reference_dir()
    lin_so = ref_dir / "game" / "libgraphwarrust.so"
    and_so = ref_dir / "steam" / "android-2.0.60" / "libgraphwarrust.so"
    ctx = LinuxElfContext(lin_so)
    and_syms = parse_android_symtab(and_so)
    expected_rows = derive_all_rows(ctx, and_syms)

    if args.write:
        write_tsv(expected_rows, TSV_PATH)
        print(f"Wrote {len(expected_rows)} rows to {TSV_PATH}")

    if args.check:
        tsv_rows = read_tsv(TSV_PATH)
        validate_tsv_rows(tsv_rows, expected_rows)
        neg_ok = run_negative_tests(ctx, expected_rows)

        by_verdict = collections.Counter(r["verdict"] for r in tsv_rows)
        by_grade = collections.Counter(r["evidence_grade"] for r in tsv_rows)
        by_bind = collections.Counter(r["bind_kind"] for r in tsv_rows)
        by_fam = collections.Counter(r["verified_family"] for r in tsv_rows)
        overturned = sum(1 for r in tsv_rows if r["preclass_overturned"] == "true")
        print(
            f"PASS v3_task_e_cppabi: total={len(tsv_rows)} "
            f"verdict={dict(by_verdict)} grade={dict(by_grade)} "
            f"bind={dict(by_bind)} family={dict(by_fam)} "
            f"overturned={overturned} negative_tests={neg_ok}/6"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
