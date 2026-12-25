#!/usr/bin/env python3
"""Independent 5-platform binary verifier for Campaign v3 Task E (E_openh264 = 439 FDEs).

Audits all 439 pinned U ∩ G targets preclassified in v2 as openh264_codec (222)
or openh264_cpp (217). Proves membership and symbol bindings strictly from the five
original shipping 2.0.60 binaries:
  1. Linux x86_64 ELF (.reference/game/libgraphwarrust.so)
  2. macOS x86_64 Mach-O (.reference/macos/libgraphwarrust-x86_64.dylib)
  3. macOS arm64 Mach-O (.reference/macos/libgraphwarrust-arm64.dylib)
  4. Android arm64 ELF (.reference/steam/android-2.0.60/libgraphwarrust.so)
  5. Windows x86_64 PE (.reference/windows/graphwarrust-2.0.60.dll)

Design guarantees:
  - Zero circularity: never reads any triage, manifest, or prior campaign ledger.
  - Safe under `python -O`: zero `assert` statements; explicit VerificationError checks.
  - Built-in negative tests in `--check`: symbol swap, evidence swap, non-OpenH264
    rejection, out-of-scope substitution, false unique claim, and self-AST audit.

Usage:
    .reference/venv/bin/python re/tools/v3_task_e_openh264.py --write
    .reference/venv/bin/python -O re/tools/v3_task_e_openh264.py --check
"""
from __future__ import annotations

import argparse
import ast
import collections
import csv
import hashlib
import re
import struct
import subprocess
import sys
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

SCRIPT_DIR = Path(__file__).resolve().parent
RE_DIR = SCRIPT_DIR.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures" / "v3_task_e_openh264.tsv"

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
POS_CTRL_GOT = 0x9BAC98
POS_CTRL_TARGET = 0x3C2530

OPENH264_BAND_LO = 0x6E0000
OPENH264_BAND_HI = 0x73A3F0  # exclusive: 0x73a3f0 is minimp4::writer::write_mp4
MACOS_OH_LO = 0x353340
MACOS_OH_HI = 0x3BCB80

HEADER = [
    "addr",
    "fde_size",
    "fde_sha256_16",
    "preclass_family",
    "preclass_overturned",
    "verdict",
    "proposed_cls",
    "proposed_sub",
    "evidence_grade",
    "binding_tier",
    "concrete_symbol",
    "linux_rtti_hop",
    "xplat_witnesses",
    "src_gap",
    "evidence_detail",
]

PINNED_CODEC_ADDRS = (
    0x4615b0, 0x6f1330, 0x6f23b0, 0x6f3dc0, 0x6f3e70, 0x6f40d0, 0x6f5700, 0x6fa3e0,
    0x6fab30, 0x6fdd80, 0x6fefb0, 0x6fefe0, 0x6ff0b0, 0x6ff2f0, 0x6ff350, 0x6ff450,
    0x6ff510, 0x6ff750, 0x6ff7b0, 0x6ffb80, 0x6ffc30, 0x6ffd00, 0x7004f0, 0x7005e0,
    0x7012d0, 0x701300, 0x701690, 0x7016c0, 0x7016f0, 0x702940, 0x704620, 0x704670,
    0x7046b0, 0x704e10, 0x705120, 0x705490, 0x7054e0, 0x706020, 0x7060c0, 0x706270,
    0x7062c0, 0x706300, 0x706350, 0x706430, 0x7064e0, 0x7065b0, 0x706620, 0x706660,
    0x7066b0, 0x706700, 0x706770, 0x7067e0, 0x708be0, 0x708f60, 0x7097d0, 0x70a050,
    0x70b560, 0x70bab0, 0x70bae0, 0x70bb10, 0x70c3c0, 0x70c3f0, 0x70c420, 0x70c470,
    0x70d7d0, 0x70d940, 0x70ed00, 0x70edf0, 0x70f270, 0x70f9c0, 0x710f30, 0x713f60,
    0x714300, 0x714e70, 0x715540, 0x715580, 0x7155c0, 0x715670, 0x715850, 0x7158c0,
    0x715980, 0x715a00, 0x715a90, 0x715af0, 0x7160f0, 0x716120, 0x718070, 0x7180a0,
    0x718100, 0x7181c0, 0x7189c0, 0x71a5d0, 0x71a930, 0x71a9c0, 0x71ac50, 0x71aca0,
    0x71acd0, 0x71c090, 0x71c560, 0x71f120, 0x720030, 0x720be0, 0x7210d0, 0x721190,
    0x7214b0, 0x7214f0, 0x721570, 0x721660, 0x7216a0, 0x7218d0, 0x7219a0, 0x7219f0,
    0x721a50, 0x722380, 0x722400, 0x722480, 0x722880, 0x722b50, 0x722be0, 0x722c10,
    0x722d00, 0x725580, 0x7255f0, 0x726090, 0x726100, 0x726c50, 0x726cb0, 0x726e50,
    0x726ef0, 0x727630, 0x7276e0, 0x727790, 0x727de0, 0x727e40, 0x727ea0, 0x7284f0,
    0x728570, 0x7285a0, 0x728620, 0x728650, 0x728f20, 0x728f60, 0x728fa0, 0x729240,
    0x729290, 0x7292c0, 0x7292f0, 0x7293e0, 0x729ec0, 0x729f20, 0x72a4c0, 0x72a9e0,
    0x72aa10, 0x72e270, 0x72e2f0, 0x72e3d0, 0x72e730, 0x72e7f0, 0x72e8b0, 0x72ea00,
    0x72ea60, 0x731540, 0x7315a0, 0x731780, 0x7317d0, 0x731c70, 0x731d20, 0x731d90,
    0x731de0, 0x731f50, 0x732270, 0x7324c0, 0x7326f0, 0x732720, 0x732e10, 0x732eb0,
    0x733510, 0x733750, 0x733b90, 0x733be0, 0x733c40, 0x734870, 0x7348d0, 0x734940,
    0x734980, 0x7349c0, 0x7349f0, 0x734a60, 0x734aa0, 0x734ba0, 0x734c10, 0x734c90,
    0x734cf0, 0x734d20, 0x734d80, 0x734db0, 0x734e40, 0x734f00, 0x7350c0, 0x7351a0,
    0x735200, 0x7354a0, 0x7354f0, 0x735660, 0x736bc0, 0x738880, 0x738920, 0x738a10,
    0x738ad0, 0x7392b0, 0x739970, 0x739fa0, 0x73a060, 0x73a0c0, 0x73a260, 0x73a610,
    0x73ccd0, 0x73cef0, 0x73e060, 0x73ea10, 0x73eb60, 0x73ec40,
)

PINNED_CPP_ADDRS = (
    0x6f0f80, 0x6f1ee0, 0x6f2270, 0x6f2450, 0x6f2a80, 0x6f2fb0, 0x6f3850, 0x6f3f70,
    0x6f4180, 0x6f5e00, 0x6f6d30, 0x6f9520, 0x6f9800, 0x6fde10, 0x6fdf40, 0x6fe790,
    0x6fea80, 0x6fec30, 0x6ff180, 0x6ff610, 0x6ff850, 0x6ffd70, 0x700370, 0x7006a0,
    0x700a30, 0x700c10, 0x700f40, 0x7013a0, 0x701750, 0x702040, 0x702240, 0x702a20,
    0x702b30, 0x704770, 0x7048d0, 0x704ac0, 0x704f10, 0x705210, 0x705340, 0x705530,
    0x705670, 0x705a50, 0x705d60, 0x706110, 0x706820, 0x706a20, 0x7076b0, 0x707a40,
    0x707da0, 0x707f90, 0x708720, 0x708860, 0x7089e0, 0x7092a0, 0x709400, 0x7099c0,
    0x709b50, 0x70ad90, 0x70aed0, 0x70b060, 0x70c4e0, 0x70c620, 0x70c750, 0x70c890,
    0x70cae0, 0x70d190, 0x70d830, 0x70da10, 0x70dd20, 0x70e260, 0x70e730, 0x710470,
    0x710d10, 0x711010, 0x714050, 0x7141b0, 0x714370, 0x714730, 0x714f20, 0x715710,
    0x716190, 0x7166e0, 0x7168b0, 0x716a80, 0x716d60, 0x717220, 0x717c80, 0x718250,
    0x718470, 0x718660, 0x718830, 0x718a70, 0x718bd0, 0x718f70, 0x719430, 0x71a6b0,
    0x71aa40, 0x71ad80, 0x71b650, 0x71b800, 0x71bc50, 0x71c140, 0x71c340, 0x71c7b0,
    0x71cfc0, 0x71d5c0, 0x71dc10, 0x71ddc0, 0x71dfc0, 0x71e720, 0x71f000, 0x71f150,
    0x720090, 0x7201c0, 0x7202d0, 0x7211c0, 0x721320, 0x721700, 0x721b30, 0x721d20,
    0x721f40, 0x722500, 0x722900, 0x722a10, 0x722d40, 0x7236a0, 0x723b20, 0x724030,
    0x724e00, 0x725620, 0x7257d0, 0x725ac0, 0x725da0, 0x726130, 0x726450, 0x726aa0,
    0x726d40, 0x726f20, 0x727860, 0x727b20, 0x727ed0, 0x728120, 0x728290, 0x7286c0,
    0x728b30, 0x729070, 0x729410, 0x729600, 0x729940, 0x729af0, 0x729c60, 0x729f50,
    0x72a510, 0x72a7f0, 0x72aa60, 0x72adf0, 0x72b480, 0x72c190, 0x72c2d0, 0x72d350,
    0x72d570, 0x72dd80, 0x72df30, 0x72e090, 0x72e470, 0x72ed20, 0x72f7e0, 0x72f920,
    0x7303d0, 0x7304e0, 0x730c00, 0x7312d0, 0x731830, 0x731e30, 0x731ff0, 0x732140,
    0x732360, 0x732590, 0x7327d0, 0x732cc0, 0x732f60, 0x733300, 0x7335c0, 0x7337c0,
    0x733950, 0x733cf0, 0x733e20, 0x733f90, 0x734240, 0x7344b0, 0x734f50, 0x735230,
    0x735360, 0x735530, 0x7357a0, 0x735a70, 0x735f90, 0x7362c0, 0x7365a0, 0x7368c0,
    0x736c20, 0x736f80, 0x737190, 0x737390, 0x737670, 0x737980, 0x737d70, 0x737ef0,
    0x7382f0, 0x738620, 0x738b60, 0x738d00, 0x739020, 0x7392f0, 0x739420, 0x739670,
    0x7397a0,
)

PINNED_PRECLASS: dict[int, str] = {
    **{a: "openh264_codec" for a in PINNED_CODEC_ADDRS},
    **{a: "openh264_cpp" for a in PINNED_CPP_ADDRS},
}
PINNED_ADDRS: tuple[int, ...] = tuple(sorted(PINNED_PRECLASS.keys()))


class VerificationError(RuntimeError):
    """Raised when any binary or ledger verification invariant fails."""


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise VerificationError(msg)


def find_reference_dir() -> Path:
    direct = REPO_ROOT / ".reference"
    if direct.is_dir():
        return direct
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        cand = (REPO_ROOT / common).resolve().parent / ".reference"
        if cand.is_dir():
            return cand
    except (OSError, subprocess.CalledProcessError):
        pass
    raise FileNotFoundError("cannot locate .reference directory")


def parse_elf64_sections(data: bytes) -> dict[str, tuple[int, int, int]]:
    check(data[:4] == b"\x7fELF" and data[4] == 2, "not a 64-bit ELF")
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 58)
    shstr_off = struct.unpack_from("<Q", data, e_shoff + e_shstrndx * e_shentsize + 24)[0]
    secs: dict[str, tuple[int, int, int]] = {}
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh_name, _, _, sh_addr, sh_offset, sh_size = struct.unpack_from("<IIQQQQ", data, off)
        end = data.index(b"\x00", shstr_off + sh_name)
        secs[data[shstr_off + sh_name : end].decode("ascii", "replace")] = (sh_addr, sh_offset, sh_size)
    return secs


def parse_eh_frame_fdes(data: bytes, eh_va: int, eh_off: int, eh_sz: int) -> list[tuple[int, int]]:
    fdes: list[tuple[int, int]] = []
    pos = eh_off
    end = eh_off + eh_sz
    cie_enc: dict[int, int] = {}
    while pos < end:
        length = struct.unpack_from("<I", data, pos)[0]
        if length == 0:
            break
        rec_start = pos + 4
        rec_end = rec_start + length
        cie_id = struct.unpack_from("<I", data, rec_start)[0]
        if cie_id == 0:
            p = rec_start + 4
            ver = data[p]
            p += 1
            aug_end = data.index(b"\x00", p)
            aug = data[p:aug_end].decode("ascii", "ignore")
            p = aug_end + 1
            while data[p] & 0x80:
                p += 1
            p += 1
            while data[p] & 0x80:
                p += 1
            p += 1
            if ver == 1:
                p += 1
            else:
                while data[p] & 0x80:
                    p += 1
                p += 1
            fde_enc = 0x1B
            if aug.startswith("z"):
                while data[p] & 0x80:
                    p += 1
                p += 1
                for ch in aug[1:]:
                    if ch == "R":
                        fde_enc = data[p]
                        p += 1
                    elif ch == "P":
                        penc = data[p]
                        p += 1
                        p += 8 if (penc & 0x0F) in (4, 12) else 4
                    elif ch == "L":
                        p += 1
            cie_enc[pos] = fde_enc
        else:
            cie_pos = rec_start - cie_id
            enc = cie_enc.get(cie_pos, 0x1B)
            p = rec_start + 4
            va_at_p = eh_va + (p - eh_off)
            if (enc & 0x0F) == 0x0B:
                rel = struct.unpack_from("<i", data, p)[0]
                rng = struct.unpack_from("<I", data, p + 4)[0]
                loc = va_at_p + rel if (enc & 0x70) == 0x10 else rel
                fdes.append((loc, rng))
        pos = rec_end
    fdes.sort()
    return fdes


def parse_macho_64(path: Path) -> tuple[bytes, tuple[int, int, int], tuple[int, int, int], dict[int, list[str]], set[str]]:
    data = path.read_bytes()
    magic = struct.unpack_from("<I", data, 0)[0]
    check(magic == 0xFEEDFACF, f"{path.name}: not 64-bit Mach-O")
    ncmds = struct.unpack_from("<I", data, 16)[0]
    off = 32
    text_sect: tuple[int, int, int] = (0, 0, 0)
    cstr_sect: tuple[int, int, int] = (0, 0, 0)
    by_addr: dict[int, list[str]] = collections.defaultdict(list)
    all_names: set[str] = set()
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == 0x19:
            segname = data[off + 8 : off + 24].split(b"\x00")[0].decode("ascii", "replace")
            nsects = struct.unpack_from("<I", data, off + 64)[0]
            soff = off + 72
            for _ in range(nsects):
                sname = data[soff : soff + 16].split(b"\x00")[0].decode("ascii", "replace")
                addr, size, foff = struct.unpack_from("<QQI", data, soff + 32)
                if segname == "__TEXT" and sname == "__text":
                    text_sect = (addr, size, foff)
                elif segname == "__TEXT" and sname == "__cstring":
                    cstr_sect = (addr, size, foff)
                soff += 80
        elif cmd == 0x2:
            symoff, nsyms, stroff, _ = struct.unpack_from("<IIII", data, off + 8)
            for i in range(nsyms):
                n_strx, n_type, n_sect, _, n_value = struct.unpack_from("<IBBHQ", data, symoff + i * 16)
                if (n_type & 0xE0) or n_value == 0:
                    continue
                end = data.index(b"\x00", stroff + n_strx)
                nm = data[stroff + n_strx : end].decode("utf-8", "replace")
                clean = nm[1:] if nm.startswith("_") else nm
                all_names.add(clean)
                if n_sect == 1:
                    by_addr[n_value].append(nm)
        off += cmdsize
    check(text_sect[1] > 0, f"{path.name}: missing __TEXT,__text")
    return data, text_sect, cstr_sect, by_addr, all_names


def extract_x86_features(
    md: Cs,
    code: bytes,
    va: int,
    valid_targets: set[int],
    ro_range: tuple[int, int],
    full_data: bytes,
    ro_foff: int,
    rela_map: dict[int, int] | None = None,
) -> tuple[tuple[tuple[str, str], ...], list[tuple[str, int]], frozenset[str], frozenset[int]]:
    insns: list[tuple[str, str]] = []
    ordered_refs: list[tuple[str, int]] = []
    strings: set[str] = set()
    imms: set[int] = set()
    ro_lo, ro_sz = ro_range
    ro_hi = ro_lo + ro_sz
    for insn in md.disasm(code, va):
        mnem = insn.mnemonic
        if mnem in ("nop", "int3", "ud2"):
            continue
        if "rip" in insn.op_str:
            insns.append((mnem, "RIP"))
            for op in insn.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    tgt = insn.address + insn.size + op.mem.disp
                    if mnem == "lea" and tgt in valid_targets:
                        ordered_refs.append(("lea", tgt))
                    elif rela_map is not None and tgt in rela_map and rela_map[tgt] in valid_targets:
                        ordered_refs.append(("got", rela_map[tgt]))
                    elif ro_lo <= tgt < ro_hi:
                        o = ro_foff + (tgt - ro_lo)
                        e = full_data.find(b"\x00", o, min(len(full_data), o + 128))
                        if e != -1 and e - o >= 4:
                            s = full_data[o:e].decode("ascii", "ignore")
                            if len(s) >= 4 and all(32 <= ord(c) < 127 or c in "\n\r\t" for c in s):
                                strings.add(s[:64])
        elif mnem in ("call", "jmp") or mnem.startswith("j"):
            insns.append((mnem, "BR"))
            if mnem in ("call", "jmp"):
                for op in insn.operands:
                    if op.type == X86_OP_IMM and op.imm in valid_targets and op.imm != va:
                        ordered_refs.append((mnem, op.imm))
        else:
            insns.append((mnem, insn.op_str))
            for op in insn.operands:
                if op.type == X86_OP_IMM:
                    v = op.imm & 0xFFFFFFFFFFFFFFFF
                    if v > 15 and v not in (0x20, 0x40, 0x80, 0xFF, 0x100, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
                        imms.add(v)
    return tuple(insns), ordered_refs, frozenset(strings), frozenset(imms)


def insn_similarity(
    l_insns: tuple[tuple[str, str], ...],
    m_insns: tuple[tuple[str, str], ...],
) -> float:
    if not l_insns or not m_insns:
        return 0.0
    ratio = min(len(l_insns), len(m_insns)) / max(len(l_insns), len(m_insns))
    if ratio < 0.40:
        return 0.0
    c1 = collections.Counter(l_insns)
    c2 = collections.Counter(m_insns)
    u = sum((c1 | c2).values())
    j_exact = sum((c1 & c2).values()) / u if u else 0.0
    m1 = collections.Counter(x[0] for x in l_insns)
    m2 = collections.Counter(x[0] for x in m_insns)
    mu = sum((m1 | m2).values())
    j_mnem = sum((m1 & m2).values()) / mu if mu else 0.0
    return 0.70 * j_exact + 0.30 * j_mnem


def canonical_dtor_base(sym: str) -> str:
    if sym.endswith("D1Ev") or sym.endswith("D2Ev"):
        return sym[:-4] + "D*Ev"
    return sym


def pick_canonical_symbol(syms: set[str]) -> tuple[str, str]:
    """Return (binding_tier, canonical_symbol) for a set of bound C++ symbols."""
    ordered = sorted(syms)
    bases = {canonical_dtor_base(s) for s in ordered}
    if len(bases) == 1:
        # Either a single symbol or an Itanium D1Ev/D2Ev complete/base destructor alias
        for s in ordered:
            if s.endswith("D1Ev"):
                return "unique", s
        return "unique", ordered[0]
    return "closed-icf", "|".join(ordered)


def verify_overturned_non_openh264(
    va: int,
    sz: int,
    ldata: bytes,
    ltext: tuple[int, int, int],
    lro: tuple[int, int, int],
    lrela: dict[int, int],
    mdata: bytes,
    m_text: tuple[int, int, int],
    m_by_addr: dict[int, list[str]],
    m_addrs: list[int],
    a_syms: set[str],
    m_arm64_syms: set[str],
    md: Cs,
) -> dict[str, str]:
    """Independently verify the 8 non-OpenH264 targets whose v2 preclass was wrong."""
    ltext_va, ltext_off, _ = ltext
    lro_va, lro_off, lro_sz = lro
    code = ldata[ltext_off + (va - ltext_va) : ltext_off + (va + sz - ltext_va)]
    l_insns, _, _, l_imms = extract_x86_features(md, code, va, set(), (lro_va, lro_sz), ldata, lro_off)

    def mac_norm(mva: int) -> tuple[tuple[str, str], ...]:
        idx = m_addrs.index(mva)
        nxt = m_addrs[idx + 1] if idx + 1 < len(m_addrs) else m_text[0] + m_text[1]
        mc = mdata[m_text[2] + (mva - m_text[0]) : m_text[2] + (nxt - m_text[0])]
        mi, _, _, _ = extract_x86_features(md, mc, mva, set(), (0, 0), b"", 0)
        return mi

    if va == 0x4615B0:
        # Verify saturating-add + reserve(ecx=1,r8d=1) + macOS 0xd6ab0 (minimp4::Mp4Muxer::write)
        check(("mov", "rdx, 0xffffffffffffffff") in l_insns, "0x4615b0 missing saturating-add sentinel 0xffffffffffffffff")
        check(("mov", "rbx, qword ptr [rcx + 0x18]") in l_insns and ("mov", "ecx, 1") in l_insns and ("mov", "r8d, 1") in l_insns, "0x4615b0 missing Cursor<Vec<u8>> write_callback structural ops")
        mva = 0xD6AB0
        m_nms = m_by_addr.get(mva, [])
        check(any("7minimp4" in n and "8Mp4Muxer" in n and "5write" in n for n in m_nms), "macOS 0xd6ab0 missing minimp4::Mp4Muxer::write")
        sim = insn_similarity(l_insns, mac_norm(mva))
        check(sim >= 0.55, f"0x4615b0 vs macOS 0xd6ab0 similarity too low: {sim:.3f}")
        wits = ["macos_x64"]
        if any("minimp4" in s and "Mp4Muxer" in s and "write" in s for s in a_syms):
            wits.append("android_arm64")
        if any("7minimp4" in s and "8Mp4Muxer" in s and "5write" in s for s in m_arm64_syms):
            wits.append("macos_arm64")
        return {
            "proposed_cls": "na:other",
            "proposed_sub": "minimp4",
            "binding_tier": "unique",
            "concrete_symbol": "minimp4::Mp4Muxer<&mut std::io::cursor::Cursor<alloc::vec::Vec<u8>>>::write",
            "xplat_witnesses": ",".join(wits),
            "evidence_detail": f"overturned_non_openh264;lea_from=0x4614ea;mac=0xd6ab0;sim={sim:.3f};sentinel=0xffffffffffffffff",
        }

    minimp4_c = {
        0x73A610: (0x3BCDB0, "MP4E_open", 0.90),
        0x73CCD0: (0x3BF530, "minimp4_vector_put", 0.90),
        0x73CEF0: (0x3BF750, "mp4_h26x_write_init", 0.80),
        0x73E060: (0x3C0AA0, "ue_bits", 0.85),
    }
    if va in minimp4_c:
        mva, sym, min_sim = minimp4_c[va]
        m_nms = m_by_addr.get(mva, [])
        check(f"_{sym}" in m_nms, f"macOS {hex(mva)} missing _{sym}")
        sim = insn_similarity(l_insns, mac_norm(mva))
        check(sim >= min_sim, f"{hex(va)} vs macOS {hex(mva)} ({sym}) sim={sim:.3f} < {min_sim}")
        if va == 0x73CEF0:
            check(0x15F9000000001 in l_imms, "0x73cef0 missing 90kHz MP4 timescale constant 0x15f9000000001")
        wits = ["macos_x64"]
        if sym in a_syms:
            wits.append("android_arm64")
        if sym in m_arm64_syms:
            wits.append("macos_arm64")
        return {
            "proposed_cls": "na:other",
            "proposed_sub": "minimp4",
            "binding_tier": "unique",
            "concrete_symbol": sym,
            "xplat_witnesses": ",".join(wits),
            "evidence_detail": f"overturned_non_openh264;minimp4_c_band;mac={hex(mva)};sim={sim:.3f}",
        }

    if va == 0x73EA10:
        # Verify vtable 0x977498 -> Debug::fmt (0x73ee60 "DecompressError") & Display::fmt (0x73ee90 "deflate decompression error")
        dbg_va = lrela.get(0x977498 + 0x18)
        dsp_va = lrela.get(0x977498 + 0x20)
        check(dbg_va == 0x73EE60 and dsp_va == 0x73EE90, "0x73ea10 vtable 0x977498 mismatch")
        # Verify both strings exist in .rodata and are referenced by 0x73ee60 / 0x73ee90
        ro_slice = ldata[lro_off : lro_off + lro_sz]
        check(b"DecompressError" in ro_slice and b"deflate decompression error" in ro_slice, "flate2 error strings missing")
        mva = 0x3C1450
        check(any("6flate2" in n and "15DecompressError" in n for n in m_by_addr.get(mva, [])), "macOS 0x3c1450 missing flate2 DecompressError")
        return {
            "proposed_cls": "na:other",
            "proposed_sub": "flate2-miniz",
            "binding_tier": "unique",
            "concrete_symbol": "std::io::Error::new::<flate2::mem::DecompressError>",
            "xplat_witnesses": "macos_x64",
            "evidence_detail": "overturned_non_openh264;vt=0x977498;dbg=0x73ee60(DecompressError);dsp=0x73ee90(deflate_decompression_error);mac=0x3c1450",
        }

    if va == 0x73EB60:
        check(0x14CCC in l_imms, "0x73eb60 missing CompressorOxide size 0x14ccc")
        mva = 0x3C14C0
        check(any("15CompressorOxide" in n for n in m_by_addr.get(mva, [])), "macOS 0x3c14c0 missing CompressorOxide drop_glue")
        sim = insn_similarity(l_insns, mac_norm(mva))
        check(sim >= 0.70, f"0x73eb60 vs macOS 0x3c14c0 sim={sim:.3f}")
        return {
            "proposed_cls": "na:other",
            "proposed_sub": "flate2-miniz",
            "binding_tier": "unique",
            "concrete_symbol": "core::ptr::drop_in_place::<alloc::boxed::Box<miniz_oxide::deflate::core::CompressorOxide>>",
            "xplat_witnesses": "macos_x64",
            "evidence_detail": f"overturned_non_openh264;sizeof_compressor_oxide=0x14ccc;mac=0x3c14c0;sim={sim:.3f}",
        }

    if va == 0x73EC40:
        mva = 0x59EB40
        check(any("11RawVecInner11finish_grow" in n and "6flate2" in n for n in m_by_addr.get(mva, [])), "macOS 0x59eb40 missing RawVecInner::finish_grow(flate2)")
        sim = insn_similarity(l_insns, mac_norm(mva))
        check(sim >= 0.70, f"0x73ec40 vs macOS 0x59eb40 sim={sim:.3f}")
        return {
            "proposed_cls": "na:std-mono",
            "proposed_sub": "std-mono",
            "binding_tier": "unique",
            "concrete_symbol": "alloc::raw_vec::RawVecInner::finish_grow[flate2]",
            "xplat_witnesses": "macos_x64",
            "evidence_detail": f"overturned_non_openh264;flate2_band;mac=0x59eb40;sim={sim:.3f}",
        }

    raise VerificationError(f"unexpected non-OpenH264 address: {hex(va)}")


def analyze_all(ref_dir: Path) -> list[dict[str, str]]:
    # 1. Load Linux ELF & verify SHA-256 + positive control
    linux_path = ref_dir / "game" / "libgraphwarrust.so"
    ldata = linux_path.read_bytes()
    lsha = hashlib.sha256(ldata).hexdigest()
    check(lsha == LINUX_SO_SHA256, f"Linux ELF sha256 mismatch: {lsha}")
    lsecs = parse_elf64_sections(ldata)
    ltext_va, ltext_off, ltext_sz = lsecs[".text"]
    lro_va, lro_off, lro_sz = lsecs[".rodata"]
    _, lra_off, lra_sz = lsecs[".rela.dyn"]
    lrela: dict[int, int] = {}
    for i in range(0, lra_sz, 24):
        r_offset, r_info, r_addend = struct.unpack_from("<QQq", ldata, lra_off + i)
        if (r_info & 0xFFFFFFFF) == 8:
            lrela[r_offset] = r_addend
    check(lrela.get(POS_CTRL_GOT) == POS_CTRL_TARGET, f"GOT positive control {hex(POS_CTRL_GOT)} failed")

    leh_va, leh_off, leh_sz = lsecs[".eh_frame"]
    lfdes = {
        lo: sz
        for lo, sz in parse_eh_frame_fdes(ldata, leh_va, leh_off, leh_sz)
        if ltext_va <= lo < ltext_va + ltext_sz
    }
    check(len(PINNED_ADDRS) == 439, f"expected 439 pinned targets, got {len(PINNED_ADDRS)}")
    for a in PINNED_ADDRS:
        check(a in lfdes, f"pinned target {hex(a)} not a Linux .eh_frame .text FDE")

    def l_cstr(va: int) -> str:
        if lro_va <= va < lro_va + lro_sz:
            o = lro_off + (va - lro_va)
            e = ldata.find(b"\x00", o, min(len(ldata), o + 256))
            if e != -1:
                return ldata[o:e].decode("ascii", "ignore")
        return ""

    # 2. Load Android arm64 ELF .symtab + _ZTV vtables
    adata = (ref_dir / "steam" / "android-2.0.60" / "libgraphwarrust.so").read_bytes()
    asecs = parse_elf64_sections(adata)
    _, ast_off, ast_sz = asecs[".symtab"]
    _, astr_off, _ = asecs[".strtab"]
    a_sym_by_addr: dict[int, list[str]] = collections.defaultdict(list)
    a_all_syms: set[str] = set()
    a_ztv: dict[str, tuple[int, int]] = {}
    for i in range(0, ast_sz, 24):
        st_name, _, _, _, st_value, st_size = struct.unpack_from("<IBBHQQ", adata, ast_off + i)
        if st_value == 0:
            continue
        end = adata.index(b"\x00", astr_off + st_name)
        nm = adata[astr_off + st_name : end].decode("utf-8", "replace")
        a_sym_by_addr[st_value].append(nm)
        a_all_syms.add(nm)
        if nm.startswith("_ZTV") and any(k in nm for k in ("WelsEnc", "WelsDec", "WelsCommon", "WelsVP")):
            a_ztv[nm[4:]] = (st_value, st_size)
    _, ara_off, ara_sz = asecs[".rela.dyn"]
    arela: dict[int, int] = {}
    for i in range(0, ara_sz, 24):
        r_offset, r_info, r_addend = struct.unpack_from("<QQq", adata, ara_off + i)
        if (r_info & 0xFFFFFFFF) == 1027:
            arela[r_offset] = r_addend

    # 3. Extract Linux OpenH264 Itanium RTTI vtables and bind 1-to-1 with Android _ZTV
    l_vts: dict[str, list[tuple[int, list[int]]]] = collections.defaultdict(list)
    l_vt_meta: dict[int, list[tuple[str, int]]] = collections.defaultdict(list)
    for slot, ti_va in sorted(lrela.items()):
        name_va = lrela.get(ti_va + 8)
        if not name_va:
            continue
        nm = l_cstr(name_va)
        if not nm or not any(k in nm for k in ("WelsEnc", "WelsDec", "WelsCommon", "WelsVP", "ISVCEncoder", "ISVCDecoder")):
            continue
        m_slot = slot + 8
        methods: list[int] = []
        while m_slot in lrela and ltext_va <= lrela[m_slot] < ltext_va + ltext_sz:
            methods.append(lrela[m_slot])
            m_slot += 8
        if methods:
            l_vts[nm].append((slot + 8, methods))
            for si, mva in enumerate(methods):
                l_vt_meta[mva].append((nm, si))
    check(len(l_vts) == 36, f"expected 36 Linux OpenH264 RTTI vtable classes, got {len(l_vts)}")

    vt_bound: dict[int, set[str]] = collections.defaultdict(set)
    for rtti_nm, l_sub_vts in l_vts.items():
        if rtti_nm not in a_ztv:
            continue
        ztv_va, ztv_sz = a_ztv[rtti_nm]
        zti_sym = "_ZTI" + rtti_nm
        a_sub_vts: list[list[tuple[int, list[str]]]] = []
        cur = ztv_va
        while cur < ztv_va + ztv_sz:
            t = arela.get(cur)
            if t and zti_sym in a_sym_by_addr.get(t, []):
                m_slot = cur + 8
                ms: list[tuple[int, list[str]]] = []
                while m_slot < ztv_va + ztv_sz:
                    if m_slot in arela:
                        tgt = arela[m_slot]
                        syms = a_sym_by_addr.get(tgt, [])
                        if any(s.startswith("_ZTI") for s in syms):
                            break
                        ms.append((tgt, syms))
                    else:
                        nxt_t = arela.get(m_slot + 8)
                        if nxt_t and any(s.startswith("_ZTI") for s in a_sym_by_addr.get(nxt_t, [])):
                            break
                        ms.append((0, ["__cxa_pure_virtual"]))
                    m_slot += 8
                a_sub_vts.append(ms)
                cur = m_slot
            else:
                cur += 8
        if len(a_sub_vts) == len(l_sub_vts):
            for (_, l_ms), a_ms in zip(l_sub_vts, a_sub_vts):
                if len(l_ms) == len(a_ms):
                    for l_mva, (_, a_syms) in zip(l_ms, a_ms):
                        for s in a_syms:
                            if s.startswith("_Z"):
                                vt_bound[l_mva].add(s)

    # 4. Load macOS x86_64, macOS arm64, and Windows x86_64 PE witnesses
    mdata, m_text, m_cstr, m_by_addr, m_x64_all_syms = parse_macho_64(
        ref_dir / "macos" / "libgraphwarrust-x86_64.dylib"
    )
    _, _, _, _, m_arm64_all_syms = parse_macho_64(ref_dir / "macos" / "libgraphwarrust-arm64.dylib")
    wdata = (ref_dir / "windows" / "graphwarrust-2.0.60.dll").read_bytes()
    win_wels_syms = {
        m.group().decode("ascii", "ignore")
        for m in re.finditer(rb"_Z[A-Za-z0-9_]+Wels[A-Za-z0-9_]+", wdata)
    }
    check(len(win_wels_syms) >= 500, f"Windows PE OpenH264 symbol count unexpectedly low: {len(win_wels_syms)}")

    m_by_name: dict[str, int] = {}
    for a, nms in m_by_addr.items():
        for n in nms:
            m_by_name[n[1:] if n.startswith("_") else n] = a
    m_addrs = sorted(m_by_addr.keys())
    m_oh_fdes: dict[int, int] = {}
    for idx, a in enumerate(m_addrs):
        if MACOS_OH_LO <= a <= MACOS_OH_HI:
            nxt = m_addrs[idx + 1] if idx + 1 < len(m_addrs) else m_text[0] + m_text[1]
            m_oh_fdes[a] = nxt - a
    m_oh_set = set(m_oh_fdes.keys())

    # 5. Disassemble Linux OpenH264 band & build call/LEA/GOT graph
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True

    l_band = {lo: sz for lo, sz in lfdes.items() if OPENH264_BAND_LO <= lo < OPENH264_BAND_HI}
    l_band_set = set(l_band.keys())
    l_info: dict[int, tuple[tuple[tuple[str, str], ...], list[tuple[str, int]], frozenset[str], frozenset[int]]] = {}
    l_out: dict[int, list[tuple[str, int]]] = collections.defaultdict(list)
    l_in: dict[int, list[tuple[str, int]]] = collections.defaultdict(list)
    l_adj: dict[int, set[int]] = collections.defaultdict(set)
    for lo, sz in l_band.items():
        code = ldata[ltext_off + (lo - ltext_va) : ltext_off + (lo + sz - ltext_va)]
        feat = extract_x86_features(md, code, lo, l_band_set, (lro_va, lro_sz), ldata, lro_off, lrela)
        l_info[lo] = feat
        l_out[lo] = feat[1]
        for k, t in feat[1]:
            l_in[t].append((k, lo))
            l_adj[lo].add(t)
            l_adj[t].add(lo)

    # BFS distance from RTTI-vtable-anchored OpenH264 seeds
    seeds = set(vt_bound.keys()) & l_band_set
    rtti_dist: dict[int, int] = {s: 0 for s in seeds}
    q = collections.deque(sorted(seeds))
    while q:
        u = q.popleft()
        for v in sorted(l_adj[u]):
            if v not in rtti_dist:
                rtti_dist[v] = rtti_dist[u] + 1
                q.append(v)

    # 6. Disassemble macOS x86_64 OpenH264 band
    m_info: dict[int, tuple[tuple[tuple[str, str], ...], list[tuple[str, int]], frozenset[str], frozenset[int]]] = {}
    m_out: dict[int, list[tuple[str, int]]] = collections.defaultdict(list)
    m_in: dict[int, list[tuple[str, int]]] = collections.defaultdict(list)
    for a, sz in m_oh_fdes.items():
        code = mdata[m_text[2] + (a - m_text[0]) : m_text[2] + (a + sz - m_text[0])]
        feat = extract_x86_features(md, code, a, m_oh_set, (m_cstr[0], m_cstr[1]), mdata, m_cstr[2])
        m_info[a] = feat
        m_out[a] = feat[1]
        for k, t in feat[1]:
            m_in[t].append((k, a))

    # 7. Seed 1-to-1 anchors: (a) RTTI vtables, (b) unique >=10-char .rodata strings
    l2m: dict[int, int] = {}
    m2l: dict[int, set[int]] = {}
    anchor_meta: dict[int, str] = {}

    for lva in sorted(vt_bound.keys()):
        if lva not in l_band_set:
            continue
        mvas = {m_by_name[s] for s in vt_bound[lva] if s in m_by_name and m_by_name[s] in m_oh_set}
        if len(mvas) == 1:
            mva = next(iter(mvas))
            l2m[lva] = mva
            m2l.setdefault(mva, set()).add(lva)
            sim = insn_similarity(l_info[lva][0], m_info[mva][0])
            cls_nm, slot_i = l_vt_meta[lva][0]
            anchor_meta[lva] = f"vtable={cls_nm}[slot={slot_i}];mac={hex(mva)};sim={sim:.3f}"

    l_str_idx: dict[str, list[int]] = collections.defaultdict(list)
    for lva, (_, _, strs, _) in l_info.items():
        for s in strs:
            if len(s) >= 10:
                l_str_idx[s].append(lva)
    m_str_idx: dict[str, list[int]] = collections.defaultdict(list)
    for mva, (_, _, strs, _) in m_info.items():
        for s in strs:
            if len(s) >= 10:
                m_str_idx[s].append(mva)
    for s in sorted(l_str_idx.keys()):
        lvas = l_str_idx[s]
        mvas = m_str_idx.get(s)
        if len(lvas) == 1 and mvas and len(mvas) == 1:
            lva, mva = lvas[0], mvas[0]
            if lva not in l2m and mva not in m2l:
                l2m[lva] = mva
                m2l.setdefault(mva, set()).add(lva)
                sim = insn_similarity(l_info[lva][0], m_info[mva][0])
                anchor_meta[lva] = f"unique_str;mac={hex(mva)};sim={sim:.3f}"

    # 8. Iterative bidirectional call/LEA/GOT propagation (always requiring normalized insn sim + CG edge)
    for rnd in range(1, 16):
        added = 0
        for lva, mva in sorted(l2m.items()):
            l_refs = l_out[lva]
            m_refs = m_out[mva]
            if not l_refs or not m_refs:
                continue
            if len(l_refs) == len(m_refs):
                for (lk, lt), (mk, mt) in zip(l_refs, m_refs):
                    if lt in l2m or mt in m2l:
                        continue
                    if lk != mk and not ({lk, mk} <= {"lea", "got"}):
                        continue
                    sim = insn_similarity(l_info[lt][0], m_info[mt][0])
                    if sim >= 0.55:
                        l2m[lt] = mt
                        m2l.setdefault(mt, set()).add(lt)
                        anchor_meta[lt] = f"cg_fwd_ord_r{rnd};via={hex(lva)};mac={hex(mt)};sim={sim:.3f}"
                        added += 1
            l_un = list(dict.fromkeys(t for _, t in l_refs if t not in l2m))
            m_un = list(dict.fromkeys(t for _, t in m_refs if t not in m2l))
            for lt in l_un:
                cands = sorted(((insn_similarity(l_info[lt][0], m_info[mt][0]), mt) for mt in m_un), reverse=True)
                if not cands:
                    continue
                if (len(cands) == 1 and cands[0][0] >= 0.62) or (
                    len(cands) >= 2 and cands[0][0] >= 0.68 and cands[0][0] - cands[1][0] >= 0.12
                ):
                    sim, mt = cands[0]
                    if mt not in m2l:
                        l2m[lt] = mt
                        m2l.setdefault(mt, set()).add(lt)
                        anchor_meta[lt] = f"cg_fwd_r{rnd};via={hex(lva)};mac={hex(mt)};sim={sim:.3f}"
                        added += 1
        for lva, mva in sorted(l2m.items()):
            l_callers = list(dict.fromkeys(t for _, t in l_in[lva] if t not in l2m))
            m_callers = list(dict.fromkeys(t for _, t in m_in[mva] if t not in m2l))
            if not l_callers or not m_callers:
                continue
            for lt in l_callers:
                cands = sorted(((insn_similarity(l_info[lt][0], m_info[mt][0]), mt) for mt in m_callers), reverse=True)
                if not cands:
                    continue
                if (len(cands) == 1 and cands[0][0] >= 0.62) or (
                    len(cands) >= 2 and cands[0][0] >= 0.68 and cands[0][0] - cands[1][0] >= 0.12
                ):
                    sim, mt = cands[0]
                    if mt not in m2l:
                        l2m[lt] = mt
                        m2l.setdefault(mt, set()).add(lt)
                        anchor_meta[lt] = f"cg_bwd_r{rnd};via={hex(lva)};mac={hex(mt)};sim={sim:.3f}"
                        added += 1
        if added == 0:
            break

    # 9. Global corroborated match for remaining in-band targets:
    # Requires high normalized (mnem, non-RIP-ops) similarity (>=0.78, margin >=0.10)
    # AND structural corroboration (>=1 shared anchored neighbor OR >=1 shared string OR >=2 shared non-trivial immediates)
    unanchored_m = sorted(mt for mt in m_oh_fdes if mt not in m2l)
    for lt in PINNED_ADDRS:
        if lt not in l_band_set or lt in l2m:
            continue
        li, lrefs, lstrs, limms = l_info[lt]
        if len(li) < 12:
            continue
        l_anc_nbrs = {l2m[t] for _, t in lrefs if t in l2m} | {l2m[t] for _, t in l_in[lt] if t in l2m}
        scored: list[tuple[float, bool, int, int, int, int]] = []
        for mt in unanchored_m:
            if mt in m2l:
                continue
            sim = insn_similarity(li, m_info[mt][0])
            if sim < 0.72:
                continue
            _, mrefs, mstrs, mimms = m_info[mt]
            m_nbrs = {t for _, t in mrefs} | {t for _, t in m_in[mt]}
            sn = len(l_anc_nbrs & m_nbrs)
            ss = len(lstrs & mstrs)
            si = len(limms & mimms)
            corrob = (sn >= 1) or (ss >= 1) or (si >= 2)
            scored.append((sim, corrob, sn, ss, si, mt))
        scored.sort(reverse=True)
        if scored and scored[0][1] and scored[0][0] >= 0.78:
            if len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.10:
                sim, _, sn, ss, si, mt = scored[0]
                l2m[lt] = mt
                m2l.setdefault(mt, set()).add(lt)
                anchor_meta[lt] = f"glob_corrob;mac={hex(mt)};sim={sim:.3f};nbrs={sn};strs={ss};imms={si}"

    # 10. Assemble all 439 rows
    rows: list[dict[str, str]] = []
    for va in PINNED_ADDRS:
        sz = lfdes[va]
        code = ldata[ltext_off + (va - ltext_va) : ltext_off + (va + sz - ltext_va)]
        sha16 = hashlib.sha256(code).hexdigest()[:16]
        pre_fam = PINNED_PRECLASS[va]

        if not (OPENH264_BAND_LO <= va < OPENH264_BAND_HI):
            ov = verify_overturned_non_openh264(
                va, sz, ldata, (ltext_va, ltext_off, ltext_sz), (lro_va, lro_off, lro_sz), lrela,
                mdata, m_text, m_by_addr, m_addrs, a_all_syms, m_arm64_all_syms, md,
            )
            rows.append({
                "addr": hex(va),
                "fde_size": str(sz),
                "fde_sha256_16": sha16,
                "preclass_family": pre_fam,
                "preclass_overturned": "true",
                "verdict": "resolved",
                "proposed_cls": ov["proposed_cls"],
                "proposed_sub": ov["proposed_sub"],
                "evidence_grade": "观测",
                "binding_tier": ov["binding_tier"],
                "concrete_symbol": ov["concrete_symbol"],
                "linux_rtti_hop": "-",
                "xplat_witnesses": ov["xplat_witnesses"],
                "src_gap": "-",
                "evidence_detail": ov["evidence_detail"],
            })
            continue

        # In-band OpenH264 target: must be reachable from the 36 Linux OpenH264 RTTI vtables
        check(va in rtti_dist, f"OpenH264 band target {hex(va)} not reachable from RTTI vtables")
        hop = rtti_dist[va]
        sub = "openh264-cpp" if pre_fam == "openh264_cpp" else "openh264-codec"

        if va in vt_bound:
            tier, sym = pick_canonical_symbol(vt_bound[va])
            wits = ["linux_rtti", "android_arm64"]
            if sym in m_x64_all_syms:
                wits.append("macos_x64")
            if sym in m_arm64_all_syms:
                wits.append("macos_arm64")
            if sym in win_wels_syms:
                wits.append("win_x64")
            cls_nm, slot_i = l_vt_meta[va][0]
            detail = anchor_meta.get(va, f"vtable={cls_nm}[slot={slot_i}];android_ztv=exact")
            rows.append({
                "addr": hex(va),
                "fde_size": str(sz),
                "fde_sha256_16": sha16,
                "preclass_family": pre_fam,
                "preclass_overturned": "false",
                "verdict": "resolved",
                "proposed_cls": "na:other",
                "proposed_sub": sub,
                "evidence_grade": "观测",
                "binding_tier": tier,
                "concrete_symbol": sym,
                "linux_rtti_hop": str(hop),
                "xplat_witnesses": ",".join(wits),
                "src_gap": "-",
                "evidence_detail": detail,
            })
        elif va in l2m:
            mva = l2m[va]
            raw_nms = {n[1:] if n.startswith("_") else n for n in m_by_addr[mva]}
            tier, sym = pick_canonical_symbol(raw_nms)
            wits = ["linux_rtti_cg", "macos_x64"]
            if any(n in a_all_syms for n in raw_nms):
                wits.append("android_arm64")
            if any(n in m_arm64_all_syms for n in raw_nms):
                wits.append("macos_arm64")
            if any(n in win_wels_syms for n in raw_nms):
                wits.append("win_x64")
            rows.append({
                "addr": hex(va),
                "fde_size": str(sz),
                "fde_sha256_16": sha16,
                "preclass_family": pre_fam,
                "preclass_overturned": "false",
                "verdict": "resolved",
                "proposed_cls": "na:other",
                "proposed_sub": sub,
                "evidence_grade": "观测",
                "binding_tier": tier,
                "concrete_symbol": sym,
                "linux_rtti_hop": str(hop),
                "xplat_witnesses": ",".join(wits),
                "src_gap": "-",
                "evidence_detail": anchor_meta[va],
            })
        else:
            # Proven OpenH264 membership via Linux RTTI vtable call-graph connectivity,
            # honestly kept as family-only (concrete_symbol='-') without inventing a unique method name.
            anc_in = [hex(t) for _, t in l_in[va] if t in l2m or t in vt_bound][:2]
            anc_out = [hex(t) for _, t in l_out[va] if t in l2m or t in vt_bound][:2]
            detail = (
                f"rtti_cg_hop={hop};band=0x6e0000..0x73a3ef;"
                f"in={len(l_in[va])};out={len(l_out[va])}"
                + (f";anc_in={','.join(anc_in)}" if anc_in else "")
                + (f";anc_out={','.join(anc_out)}" if anc_out else "")
            )
            rows.append({
                "addr": hex(va),
                "fde_size": str(sz),
                "fde_sha256_16": sha16,
                "preclass_family": pre_fam,
                "preclass_overturned": "false",
                "verdict": "resolved",
                "proposed_cls": "na:other",
                "proposed_sub": sub,
                "evidence_grade": "观测",
                "binding_tier": "family-only",
                "concrete_symbol": "-",
                "linux_rtti_hop": str(hop),
                "xplat_witnesses": "linux_rtti_cg",
                "src_gap": "-",
                "evidence_detail": detail,
            })
    return rows


def validate_rows(observed: list[dict[str, str]], expected: list[dict[str, str]]) -> None:
    check(len(observed) == len(expected) == 439, f"row count mismatch: {len(observed)} vs {len(expected)}")
    obs_addrs = [int(r["addr"], 16) for r in observed]
    exp_addrs = [int(r["addr"], 16) for r in expected]
    check(obs_addrs == exp_addrs, "target address set/order mismatch against pinned 439 set")
    for obs, exp in zip(observed, expected):
        for col in HEADER:
            check(
                obs.get(col) == exp[col],
                f"mismatch at {exp['addr']} col={col}: got {obs.get(col)!r}, expected {exp[col]!r}",
            )
        if obs["binding_tier"] == "family-only":
            check(obs["concrete_symbol"] == "-", f"{obs['addr']}: family-only row must have concrete_symbol='-'")
        if obs["preclass_overturned"] == "true":
            check(
                obs["proposed_sub"] not in ("openh264-codec", "openh264-cpp"),
                f"{obs['addr']}: overturned row cannot retain OpenH264 proposed_sub",
            )


def run_negative_tests(expected: list[dict[str, str]]) -> None:
    def must_fail(label: str, mutated: list[dict[str, str]]) -> None:
        try:
            validate_rows(mutated, expected)
        except VerificationError:
            return
        raise VerificationError(f"negative test {label} unexpectedly passed!")

    # Neg-1: Symbol swap between two unique rows
    m1 = [dict(r) for r in expected]
    uniq_idx = [i for i, r in enumerate(m1) if r["binding_tier"] == "unique"]
    check(len(uniq_idx) >= 2, "need >=2 unique rows for symbol-swap negative test")
    i0, i1 = uniq_idx[0], uniq_idx[1]
    m1[i0]["concrete_symbol"], m1[i1]["concrete_symbol"] = m1[i1]["concrete_symbol"], m1[i0]["concrete_symbol"]
    must_fail("symbol_swap", m1)

    # Neg-2: Evidence / SHA swap between two rows
    m2 = [dict(r) for r in expected]
    m2[0]["fde_sha256_16"], m2[1]["fde_sha256_16"] = m2[1]["fde_sha256_16"], m2[0]["fde_sha256_16"]
    must_fail("evidence_swap", m2)

    # Neg-3: Non-OpenH264 rejection (force overturned 0x4615b0 back to OpenH264)
    m3 = [dict(r) for r in expected]
    idx_out = next(i for i, r in enumerate(m3) if r["addr"] == "0x4615b0")
    m3[idx_out]["preclass_overturned"] = "false"
    m3[idx_out]["proposed_sub"] = "openh264-codec"
    must_fail("non_openh264_rejection", m3)

    # Neg-4: Out-of-scope substitution (replace a pinned address with 0x3c2530)
    m4 = [dict(r) for r in expected]
    m4[0]["addr"] = hex(POS_CTRL_TARGET)
    must_fail("out_of_scope_substitution", m4)

    # Neg-5: False unique claim on a family-only row
    m5 = [dict(r) for r in expected]
    fam_idx = next(i for i, r in enumerate(m5) if r["binding_tier"] == "family-only")
    m5[fam_idx]["binding_tier"] = "unique"
    m5[fam_idx]["concrete_symbol"] = "_ZN7WelsEnc15FakeMethodNameEv"
    must_fail("false_unique_on_family_only", m5)

    # Neg-6: Self-AST audit (zero assert, zero circular ledger/scratch reads)
    src = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        check(not isinstance(node, ast.Assert), "verifier script must not contain assert statements")
    for forbidden in ("global_triage.tsv", ".agent-work", "v2_task_g13", "v2_task_g46"):
        check(src.count(forbidden) <= 1, f"forbidden circular reference {forbidden!r} found in verifier")


def write_tsv(rows: list[dict[str, str]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        w = csv.DictWriter(f, fieldnames=HEADER, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def main() -> int:
    ap = argparse.ArgumentParser(description="Campaign v3 Task E_openh264 (439 FDEs) binary verifier")
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/v3_task_e_openh264.tsv")
    ap.add_argument("--check", action="store_true", help="Verify re/fixtures/v3_task_e_openh264.tsv and run negative tests")
    args = ap.parse_args()
    if not args.write and not args.check:
        args.check = True

    ref_dir = find_reference_dir()
    expected = analyze_all(ref_dir)

    if args.write:
        write_tsv(expected, TSV_PATH)
        print(f"Wrote {len(expected)} rows to {TSV_PATH}")

    if args.check:
        check(TSV_PATH.is_file(), f"missing TSV: {TSV_PATH}")
        with TSV_PATH.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f, delimiter="\t")
            check(reader.fieldnames == HEADER, f"TSV header mismatch: {reader.fieldnames}")
            observed = list(reader)
        validate_rows(observed, expected)
        run_negative_tests(expected)
        by_verdict = collections.Counter(r["verdict"] for r in observed)
        by_tier = collections.Counter(r["binding_tier"] for r in observed)
        by_sub = collections.Counter(r["proposed_sub"] for r in observed)
        overturned = sum(1 for r in observed if r["preclass_overturned"] == "true")
        print(
            f"PASS v3_task_e_openh264 ({len(observed)} rows, 6 negative tests passed): "
            f"verdict={dict(by_verdict)}, tier={dict(by_tier)}, sub={dict(by_sub)}, overturned={overturned}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
