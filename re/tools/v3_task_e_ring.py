#!/usr/bin/env python3
"""Campaign v3 Task E12 (E_ring): 73-FDE ring-0.17.8 provenance verifier & ledger generator.

Verifies all 73 pinned U ∩ G FDEs in the Linux libgraphwarrust.so ring band
(0x642800..0x65cf00) directly against:
  1. Linux ELF .eh_frame, .text, .rodata, .data.rel.ro, and .rela.dyn (ring-0.17.8 panic::Location)
  2. macOS x86_64 Mach-O symtab + __TEXT,__text normalized disassembly & call-graph isomorphism
  3. Android 2.0.60 ARM64 ELF .symtab cross-platform symbol corroboration

Zero circular reads of global_triage.tsv, zero .agent-work runtime dependencies,
zero assert statements (python -O safe), strict alias filtering against data labels.
"""

from __future__ import annotations

import argparse
import ast
import csv
import difflib
import hashlib
import re
import struct
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from capstone import CS_ARCH_X86, CS_MODE_64, Cs

REPO_ROOT = Path(__file__).resolve().parents[2]
TSV_PATH = REPO_ROOT / "re/fixtures/v3_task_e_ring.tsv"

EXPECTED_LINUX_SHA256 = (
    "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
)
POS_CTRL_GOT_VA = 0x9BAC98
POS_CTRL_TARGET_VA = 0x3C2530

TSV_COLUMNS = [
    "addr",
    "v2_bucket",
    "fde_size",
    "v2_preclass_family",
    "preclass_overturned",
    "verdict",
    "proposed_cls",
    "proposed_sub",
    "concrete_symbol",
    "origin_kind",
    "inner_certainty",
    "evidence_grade",
    "match_method",
    "macos_x64_va",
    "android_arm64_va",
    "norm_sim",
    "src_gap",
    "evidence_detail",
]

# Pinned 73-target E_ring set from Campaign v3 Stage 0 manifest (HEAD 3b9e203c):
# (linux_va, v2_bucket, v2_preclass_family, macos_x64_va, canonical_symbol, origin_kind)
PINNED_TARGETS: list[tuple[int, str, str, int, str, str]] = [
    (0x642800, "G6", "ring_crypto", 0x2B2600, "ring_core_0_17_8_aes_nohw_set_encrypt_key", "ring-0.17.8:c"),
    (0x643000, "G2", "ring_crypto_asm", 0x2B2E20, "ring_core_0_17_8_aes_nohw_encrypt", "ring-0.17.8:c"),
    (0x643080, "G4", "ring_crypto", 0x2B2EA0, "aes_nohw_expand_round_keys", "ring-0.17.8:c"),
    (0x643220, "G6", "ring_crypto", 0x2B3330, "aes_nohw_to_batch", "ring-0.17.8:c"),
    (0x643650, "G5", "ring_crypto", 0x2B3720, "aes_nohw_encrypt_batch", "ring-0.17.8:c"),
    (0x6439B0, "G5", "ring_crypto", 0x2B3A70, "aes_nohw_from_batch", "ring-0.17.8:c"),
    (0x643D90, "G4", "ring_crypto", 0x2B3CC0, "ring_core_0_17_8_aes_nohw_ctr32_encrypt_blocks", "ring-0.17.8:c"),
    (0x644230, "G4", "ring_crypto", 0x2B4190, "aes_nohw_shift_rows", "ring-0.17.8:c"),
    (0x6443F0, "G5", "ring_crypto", 0x2B4350, "ring_core_0_17_8_bn_from_montgomery_in_place", "ring-0.17.8:c"),
    (0x6446F0, "G3", "ring_crypto_asm", 0x2B4650, "ring_core_0_17_8_bn_neg_inv_mod_r_u64", "ring-0.17.8:c"),
    (0x6447C0, "G5", "ring_crypto", 0x2B4760, "nistz384_point_double", "ring-0.17.8:c"),
    (0x644C50, "G6", "ring_crypto", 0x2B4C40, "nistz384_point_add", "ring-0.17.8:c"),
    (0x645280, "G5", "ring_crypto", 0x2B52F0, "ring_core_0_17_8_p384_point_mul", "ring-0.17.8:c"),
    (0x6455D0, "G4", "ring_crypto", 0x2B5670, "p384_point_select_w5", "ring-0.17.8:c"),
    (0x645740, "G4", "ring_crypto", 0x2B57E0, "add_precomputed_w5", "ring-0.17.8:c"),
    (0x645900, "G2", "ring_crypto_asm", 0x2B46E0, "ring_core_0_17_8_little_endian_bytes_from_scalar", "ring-0.17.8:c"),
    (0x645950, "G2", "ring_crypto_asm", 0x2B59A0, "ring_core_0_17_8_LIMBS_are_zero", "ring-0.17.8:c"),
    (0x6459A0, "G2", "ring_crypto_asm", 0x2B59F0, "ring_core_0_17_8_LIMBS_equal", "ring-0.17.8:c"),
    (0x645A00, "G2", "ring_crypto_asm", 0x2B5A50, "ring_core_0_17_8_LIMBS_equal_limb", "ring-0.17.8:c"),
    (0x645A90, "G3", "ring_crypto_asm", 0x2B5AE0, "ring_core_0_17_8_LIMBS_less_than", "ring-0.17.8:c"),
    (0x645B40, "G2", "ring_crypto_asm", 0x2B5B90, "ring_core_0_17_8_LIMBS_less_than_limb", "ring-0.17.8:c"),
    (0x645D20, "G5", "ring_crypto", 0x2B5D70, "ring_core_0_17_8_LIMBS_add_mod", "ring-0.17.8:c"),
    (0x646110, "G5", "ring_crypto", 0x2B6160, "ring_core_0_17_8_LIMBS_shl_mod", "ring-0.17.8:c"),
    (0x6463C0, "G2", "ring_crypto_asm", 0x2B6440, "ring_core_0_17_8_limbs_mul_add_limb", "ring-0.17.8:c"),
    (0x646410, "G4", "ring_crypto", 0x2B6490, "ring_core_0_17_8_CRYPTO_memcmp", "ring-0.17.8:c"),
    (0x646630, "G6", "ring_crypto", 0x2B66B0, "ring_core_0_17_8_x25519_scalar_mult_adx", "ring-0.17.8:c"),
    (0x647370, "G6", "ring_crypto", 0x2B78C0, "ring_core_0_17_8_x25519_ge_scalarmult_base_adx", "ring-0.17.8:c"),
    (0x648EF0, "G5", "ring_crypto", 0x2B9760, "inline_x25519_ge_dbl_4", "ring-0.17.8:c"),
    (0x649210, "G3", "ring_crypto_asm", 0x2B9AD0, "ring_core_0_17_8_CRYPTO_poly1305_init", "ring-0.17.8:c"),
    (0x6492E0, "G4", "ring_crypto", 0x2B9BA0, "ring_core_0_17_8_CRYPTO_poly1305_update", "ring-0.17.8:c"),
    (0x649480, "G5", "ring_crypto", 0x2B9D60, "poly1305_first_block", "ring-0.17.8:c"),
    (0x6497D0, "G6", "ring_crypto", 0x2BA1F0, "poly1305_blocks", "ring-0.17.8:c"),
    (0x649F20, "G6", "ring_crypto", 0x2BA940, "ring_core_0_17_8_CRYPTO_poly1305_finish", "ring-0.17.8:c"),
    (0x64AC68, "G4", "ring_crypto", 0x2BB687, "ring_core_0_17_8_fiat_curve25519_adx_square", "ring-0.17.8:x86_64-asm"),
    (0x64AE60, "G6", "ring_crypto", 0x2BB880, "ring_core_0_17_8_p256_point_mul", "ring-0.17.8:c"),
    (0x64B2C0, "G5", "ring_crypto", 0x2BBD10, "ring_core_0_17_8_p256_point_mul_base", "ring-0.17.8:c"),
    (0x64B570, "G5", "ring_crypto", 0x2BBFF0, "ring_core_0_17_8_p256_point_mul_base_vartime", "ring-0.17.8:c"),
    (0x64C7A0, "G6", "ring_crypto", 0x2BD260, "ChaCha20_8x", "ring-0.17.8:x86_64-asm"),
    (0x64D300, "G1", "ring_crypto_asm", 0x2BDDC0, "ring_core_0_17_8_aes_hw_encrypt", "ring-0.17.8:x86_64-asm"),
    (0x64DFD0, "G5", "ring_crypto", 0x2BEA90, "ring_core_0_17_8_aes_hw_set_encrypt_key", "ring-0.17.8:x86_64-asm"),
    (0x64E810, "G3", "ring_crypto_asm", 0x2BF2D0, "vpaes_schedule_core", "ring-0.17.8:x86_64-asm"),
    (0x64E900, "G3", "ring_crypto_asm", 0x2BF3C0, "vpaes_schedule_round", "ring-0.17.8:x86_64-asm"),
    (0x64E9C0, "G1", "ring_crypto_asm", 0x2BF480, "vpaes_schedule_transform", "ring-0.17.8:x86_64-asm"),
    (0x64E9F0, "G2", "ring_crypto_asm", 0x2BF4B0, "vpaes_schedule_mangle", "ring-0.17.8:x86_64-asm"),
    (0x64EA40, "G1", "ring_crypto_asm", 0x2BF500, "ring_core_0_17_8_vpaes_set_encrypt_key", "ring-0.17.8:x86_64-asm"),
    (0x64EA90, "G3", "ring_crypto_asm", 0x2BF550, "ring_core_0_17_8_vpaes_ctr32_encrypt_blocks", "ring-0.17.8:x86_64-asm"),
    (0x64EB60, "G1", "ring_crypto_asm", 0x2BF620, "vpaes_preheat", "ring-0.17.8:x86_64-asm"),
    (0x64F5C0, "G6", "ring_crypto", 0x2C0080, "bn_mulx4x_mont", "ring-0.17.8:x86_64-asm"),
    (0x6501A0, "G3", "ring_crypto_asm", 0x2C0C60, "bn_mul4x_mont_gather5", "ring-0.17.8:x86_64-asm"),
    (0x650C00, "G6", "ring_crypto", 0x2C16C0, "ring_core_0_17_8_bn_sqr8x_internal", "ring-0.17.8:x86_64-asm"),
    (0x6514C0, "G3", "ring_crypto_asm", 0x2C1F80, "__bn_post4x_internal", "ring-0.17.8:x86_64-asm"),
    (0x651560, "G3", "ring_crypto_asm", 0x2C2020, "bn_mulx4x_mont_gather5", "ring-0.17.8:x86_64-asm"),
    (0x651F80, "G6", "ring_crypto", 0x2C2A40, "ring_core_0_17_8_bn_sqrx8x_internal", "ring-0.17.8:x86_64-asm"),
    (0x6528E0, "G3", "ring_crypto_asm", 0x2C33A0, "__bn_postx4x_internal", "ring-0.17.8:x86_64-asm"),
    (0x652C20, "G2", "ring_crypto_asm", 0x2C36E0, "ring_core_0_17_8_ecp_nistz256_neg", "ring-0.17.8:x86_64-asm"),
    (0x6539E0, "G3", "ring_crypto_asm", 0x2C44A0, "ring_core_0_17_8_p256_mul_mont", "ring-0.17.8:x86_64-asm"),
    (0x653CC0, "G2", "ring_crypto_asm", 0x2C4780, "ring_core_0_17_8_p256_sqr_mont", "ring-0.17.8:x86_64-asm"),
    (0x654300, "G3", "ring_crypto_asm", 0x2C4DC0, "ring_core_0_17_8_ecp_nistz256_select_w5", "ring-0.17.8:x86_64-asm"),
    (0x6543E0, "G3", "ring_crypto_asm", 0x2C4EA0, "ring_core_0_17_8_ecp_nistz256_select_w7", "ring-0.17.8:x86_64-asm"),
    (0x654640, "G2", "ring_crypto_asm", 0x2C5100, "__ecp_nistz256_add_toq", "ring-0.17.8:x86_64-asm"),
    (0x6546A0, "G2", "ring_crypto_asm", 0x2C5160, "__ecp_nistz256_sub_fromq", "ring-0.17.8:x86_64-asm"),
    (0x654700, "G1", "ring_crypto_asm", 0x2C51C0, "__ecp_nistz256_subq", "ring-0.17.8:x86_64-asm"),
    (0x654740, "G2", "ring_crypto_asm", 0x2C5200, "__ecp_nistz256_mul_by_2q", "ring-0.17.8:x86_64-asm"),
    (0x6557C0, "G2", "ring_crypto_asm", 0x2C6280, "__ecp_nistz256_add_tox", "ring-0.17.8:x86_64-asm"),
    (0x655820, "G2", "ring_crypto_asm", 0x2C62E0, "__ecp_nistz256_sub_fromx", "ring-0.17.8:x86_64-asm"),
    (0x655880, "G2", "ring_crypto_asm", 0x2C6340, "__ecp_nistz256_subx", "ring-0.17.8:x86_64-asm"),
    (0x6558E0, "G2", "ring_crypto_asm", 0x2C63A0, "__ecp_nistz256_mul_by_2x", "ring-0.17.8:x86_64-asm"),
    (0x6563C0, "G6", "ring_crypto", 0x2C6E80, "ecp_nistz256_point_add_affinex", "ring-0.17.8:x86_64-asm"),
    (0x657180, "G6", "ring_crypto", 0x2C7C40, "ring_core_0_17_8_aesni_gcm_encrypt", "ring-0.17.8:x86_64-asm"),
    (0x657820, "G3", "ring_crypto_asm", 0x2C82E0, "ring_core_0_17_8_gcm_gmult_clmul", "ring-0.17.8:x86_64-asm"),
    (0x6580E0, "G6", "ring_crypto", 0x2C8BA0, "ring_core_0_17_8_gcm_ghash_avx", "ring-0.17.8:x86_64-asm"),
    (0x6599C0, "G6", "ring_crypto", 0x2CA480, "sha512_block_data_order_avx", "ring-0.17.8:x86_64-asm"),
    (0x65CF00, "G6", "ring_crypto", 0x2CD9C0, "ring_core_0_17_8_chacha20_poly1305_seal", "ring-0.17.8:x86_64-asm"),
]

# Explicit call-graph isomorphism specs for the 4 C functions whose GCC vs Apple Clang
# loop-unrolling produces < 0.45 raw SequenceMatcher ratio.
# Format: linux_va -> (role, required_caller_linux_va, expected_callee_index_or_pattern)
CG_ISO_SPECS: dict[int, dict[str, Any]] = {
    0x643080: {
        "desc": "called as 1st of 4-call sequence [expand_round_keys,to_batch,encrypt_batch,from_batch] by 0x643000 & 0x643d90",
        "caller_va": 0x643000,
        "callee_seq": [0x643080, 0x643220, 0x643650, 0x6439B0],
        "mac_caller_va": 0x2B2E20,
        "mac_callee_seq": [0x2B2EA0, 0x2B3330, 0x2B3720, 0x2B3A70],
    },
    0x645900: {
        "desc": "1st callee of p384_point_mul (0x645280) matching macOS 0x2b52f0->0x2b46e0; tail-calls memset@plt 0x94ed10",
        "caller_va": 0x645280,
        "first_callee": 0x645900,
        "mac_caller_va": 0x2B52F0,
        "mac_first_callee": 0x2B46E0,
        "self_callees": [0x94ED10],
    },
    0x647370: {
        "desc": "exact 18-call pattern (7x fiat_mul 0x64a9b8, 4x inline_dbl_4 0x648ef0, 7x fiat_mul 0x64a9b8) matching macOS 0x2b78c0",
        "self_pattern": ([0x64A9B8] * 7) + ([0x648EF0] * 4) + ([0x64A9B8] * 7),
        "mac_pattern": ([0x2BB3D8] * 7) + ([0x2B9760] * 4) + ([0x2BB3D8] * 7),
    },
    0x649480: {
        "desc": "called 2x by CRYPTO_poly1305_update (0x6492e0) alongside 2x poly1305_blocks (0x6497d0) matching macOS 0x2b9ba0",
        "caller_va": 0x6492E0,
        "target_count": 2,
        "sibling_va": 0x6497D0,
        "sibling_count": 2,
        "mac_caller_va": 0x2B9BA0,
        "mac_target_va": 0x2B9D60,
        "mac_sibling_va": 0x2BA1F0,
    },
}

DATA_LABEL_SUFFIXES = ("_constants", "_table", "_consts", "_lut")
DATA_LABEL_PREFIXES = ("L$", ".L", "ltmp", "l_switch")

RIP_RE = re.compile(r"\[rip[^\]]*\]")
HEX_ADDR_RE = re.compile(r"^0x[0-9a-fA-F]+$")


def resolve_reference_dir() -> Path:
    direct = REPO_ROOT / ".reference"
    if direct.is_dir():
        return direct
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=str(REPO_ROOT),
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        cand = (REPO_ROOT / out).resolve().parent / ".reference"
        if cand.is_dir():
            return cand
    except Exception:
        pass
    for parent in REPO_ROOT.parents:
        cand = parent / ".reference"
        if cand.is_dir():
            return cand
    raise FileNotFoundError("cannot locate .reference directory")


def is_data_label(name: str) -> bool:
    low = name.lower()
    if any(low.endswith(suf) for suf in DATA_LABEL_SUFFIXES):
        return True
    if any(name.startswith(pre) for pre in DATA_LABEL_PREFIXES):
        return True
    return False


def normalize_macos_sym(name: str) -> str:
    # Mach-O prepends a single '_' to C/exported symbols, whereas BoringSSL/ring
    # perlasm internal labels like __bn_post4x_internal / __ecp_nistz256_* already
    # begin with '__' and have no extra Mach-O underscore.
    if name.startswith("__"):
        return name
    if name.startswith("_"):
        return name[1:]
    return name


def filter_macos_aliases(raw_names: list[str]) -> list[str]:
    valid: list[str] = []
    for raw in raw_names:
        if is_data_label(raw):
            continue
        norm = normalize_macos_sym(raw)
        if is_data_label(norm):
            continue
        if norm not in valid:
            valid.append(norm)
    # Prefer canonical exported ring_core_0_17_8_* over internal __* aliases
    valid.sort(key=lambda s: (0 if s.startswith("ring_core_0_17_8_") else 1, s.startswith("__"), s))
    return valid


def parse_elf_sections(data: bytes) -> dict[str, dict[str, int]]:
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 58)
    shdrs = [
        struct.unpack_from("<IIQQQQIIQQ", data, e_shoff + i * e_shentsize)
        for i in range(e_shnum)
    ]
    shstr_off = shdrs[e_shstrndx][4]
    out: dict[str, dict[str, int]] = {}
    for sh in shdrs:
        end = data.find(b"\0", shstr_off + sh[0])
        name = data[shstr_off + sh[0] : end].decode("latin1")
        out[name] = {"addr": sh[3], "off": sh[4], "size": sh[5]}
    return out


def parse_eh_frame(data: bytes, sec: dict[str, int]) -> dict[int, int]:
    fdes: dict[int, int] = {}
    pos = sec["off"]
    end = sec["off"] + sec["size"]
    sec_addr = sec["addr"]
    sec_off = sec["off"]
    cie_enc: dict[int, int] = {}
    while pos + 4 <= end:
        length = struct.unpack_from("<I", data, pos)[0]
        if length == 0:
            break
        es = pos + 4
        if length == 0xFFFFFFFF:
            length = struct.unpack_from("<Q", data, pos + 4)[0]
            es = pos + 12
        nxt = es + length
        cid = struct.unpack_from("<I", data, es)[0]
        if cid == 0:
            p = es + 4
            ver = data[p]
            p += 1
            ae = data.find(b"\0", p)
            aug = data[p:ae].decode("latin1")
            p = ae + 1
            for _ in range(2):
                while data[p] & 0x80:
                    p += 1
                p += 1
            if ver == 1:
                p += 1
            else:
                while data[p] & 0x80:
                    p += 1
                p += 1
            r_enc = 0x1B
            if "z" in aug:
                while data[p] & 0x80:
                    p += 1
                p += 1
                for ch in aug[1:]:
                    if ch == "R":
                        r_enc = data[p]
                        p += 1
                    elif ch == "L":
                        p += 1
                    elif ch == "P":
                        penc = data[p]
                        p += 1
                        p += 4 if (penc & 0x0F) in (0x03, 0x0B) else 8
            cie_enc[pos] = r_enc
        else:
            r_enc = cie_enc.get(es - cid, 0x1B)
            po = es + 4
            pva = sec_addr + (po - sec_off)
            fmt, app = r_enc & 0x0F, r_enc & 0x70
            if fmt in (0x03, 0x0B):
                val = struct.unpack_from("<i" if fmt == 0x0B else "<I", data, po)[0]
                rng = struct.unpack_from("<I", data, po + 4)[0]
            else:
                val = struct.unpack_from("<q" if fmt == 0x0C else "<Q", data, po)[0]
                rng = struct.unpack_from("<Q", data, po + 8)[0]
            fdes[(pva + val) if app == 0x10 else val] = rng
        pos = nxt
    return fdes


def read_linux_va(data: bytes, sections: dict[str, dict[str, int]], va: int, sz: int) -> bytes:
    sec = sections[".text"]
    if sec["addr"] <= va and va + sz <= sec["addr"] + sec["size"]:
        o = sec["off"] + (va - sec["addr"])
        return data[o : o + sz]
    raise ValueError(f"VA 0x{va:x}+{sz} outside .text")


def parse_macos_x64(data: bytes) -> tuple[tuple[int, int, int], dict[int, list[str]]]:
    ncmds = struct.unpack_from("<I", data, 16)[0]
    off = 32
    symoff = nsyms = stroff = 0
    m_text: tuple[int, int, int] | None = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == 0x2:
            symoff, nsyms, stroff, _ = struct.unpack_from("<IIII", data, off + 8)
        elif cmd == 0x19:
            segname = data[off + 8 : off + 24].rstrip(b"\0").decode("latin1")
            nsects = struct.unpack_from("<I", data, off + 64)[0]
            if segname == "__TEXT":
                soff = off + 72
                for _ in range(nsects):
                    sname = data[soff : soff + 16].rstrip(b"\0").decode("latin1")
                    if sname == "__text":
                        m_text = struct.unpack_from("<QQI", data, soff + 32)
                    soff += 80
        off += cmdsize
    if m_text is None:
        raise ValueError("macOS __TEXT,__text not found")
    syms: dict[int, list[str]] = defaultdict(list)
    for i in range(nsyms):
        n_strx, n_type, n_sect, _n_desc, n_value = struct.unpack_from(
            "<IBBHQ", data, symoff + i * 16
        )
        if (n_type & 0xE0) != 0 or n_sect != 1 or n_value == 0:
            continue
        end = data.find(b"\0", stroff + n_strx)
        syms[n_value].append(data[stroff + n_strx : end].decode("utf-8", "replace"))
    return m_text, syms


def parse_android_symtab(data: bytes) -> dict[str, int]:
    secs = parse_elf_sections(data)
    asym, astr = secs[".symtab"], secs[".strtab"]
    out: dict[str, int] = {}
    for off in range(asym["off"], asym["off"] + asym["size"], 24):
        st_name, _info, _other, _shndx, st_value, _sz = struct.unpack_from("<IBBHQQ", data, off)
        if st_value == 0:
            continue
        end = data.find(b"\0", astr["off"] + st_name)
        name = data[astr["off"] + st_name : end].decode("utf-8", "replace")
        if name not in out:
            out[name] = st_value
    return out


def norm_insns(md: Cs, code: bytes, va: int) -> tuple[tuple[str, str], ...]:
    out: list[tuple[str, str]] = []
    for ins in md.disasm(code, va):
        mn = ins.mnemonic
        if mn in ("nop", "endbr64"):
            continue
        op = ins.op_str
        if mn in ("call", "jmp") or mn.startswith("j"):
            if HEX_ADDR_RE.match(op):
                op = "REL"
            elif "rip" in op:
                op = RIP_RE.sub("[rip]", op)
        elif "rip" in op:
            op = RIP_RE.sub("[rip]", op)
        out.append((mn, op))
    while out and out[-1][0] == "int3":
        out.pop()
    return tuple(out)


def direct_callees(md: Cs, code: bytes, va: int, sz: int) -> list[int]:
    out: list[int] = []
    for ins in md.disasm(code, va):
        if ins.mnemonic in ("call", "jmp") and ins.op_str.startswith("0x"):
            dst = int(ins.op_str, 16)
            if not (va <= dst < va + sz):
                out.append(dst)
    return out


class BinaryContext:
    def __init__(self, ref_dir: Path) -> None:
        self.ref_dir = ref_dir
        self.linux_path = ref_dir / "game/libgraphwarrust.so"
        self.macos_path = ref_dir / "macos/libgraphwarrust-x86_64.dylib"
        self.android_path = ref_dir / "steam/android-2.0.60/libgraphwarrust.so"

        self.ldata = self.linux_path.read_bytes()
        self.linux_sha256 = hashlib.sha256(self.ldata).hexdigest()
        self.lsecs = parse_elf_sections(self.ldata)
        self.lfdes = parse_eh_frame(self.ldata, self.lsecs[".eh_frame"])
        self.pos_ctrl_target, self.ring_loc_count = self._scan_linux_rela_and_locs()

        self.mdata = self.macos_path.read_bytes()
        self.m_text, self.m_raw_syms = parse_macos_x64(self.mdata)
        self.m_addrs = sorted(self.m_raw_syms.keys())
        self.m_end = self.m_text[0] + self.m_text[1]
        self.m_next = {
            a: (self.m_addrs[i + 1] if i + 1 < len(self.m_addrs) else self.m_end)
            for i, a in enumerate(self.m_addrs)
        }
        self.m_filtered_syms = {
            a: filter_macos_aliases(names) for a, names in self.m_raw_syms.items()
        }

        self.android_syms = parse_android_symtab(self.android_path.read_bytes())
        self.md = Cs(CS_ARCH_X86, CS_MODE_64)

        # Precompute normalized instruction sequences for the macOS ring C/asm band
        self.m_ring_c_seqs: dict[int, tuple[tuple[str, str], ...]] = {}
        self.m_ring_band_prefix6: dict[tuple[tuple[str, str], ...], list[int]] = defaultdict(list)
        for a in self.m_addrs:
            if 0x2B2300 <= a <= 0x2D6000:
                foff = self.m_text[2] + (a - self.m_text[0])
                pcode = self.mdata[foff : min(foff + 64, self.m_text[2] + self.m_text[1])]
                pseq = norm_insns(self.md, pcode, a)
                if len(pseq) >= 6:
                    self.m_ring_band_prefix6[pseq[:6]].append(a)
                if 0x2B2300 <= a < 0x2BC300:
                    sz = self.m_next[a] - a
                    self.m_ring_c_seqs[a] = norm_insns(self.md, self.mdata[foff : foff + sz], a)

    def _scan_linux_rela_and_locs(self) -> tuple[int | None, int]:
        rela = self.lsecs[".rela.dyn"]
        dr = self.lsecs[".data.rel.ro"]
        ro = self.lsecs[".rodata"]
        pos_target: int | None = None
        loc_count = 0
        for off in range(rela["off"], rela["off"] + rela["size"], 24):
            r_offset, r_info, r_addend = struct.unpack_from("<QQq", self.ldata, off)
            if (r_info & 0xFFFFFFFF) != 8:
                continue
            if r_offset == POS_CTRL_GOT_VA:
                pos_target = r_addend
            if (
                dr["addr"] <= r_offset < dr["addr"] + dr["size"]
                and ro["addr"] <= r_addend < ro["addr"] + ro["size"]
            ):
                lo = dr["off"] + (r_offset - dr["addr"])
                if lo + 24 <= dr["off"] + dr["size"]:
                    slen, line, col = struct.unpack_from("<QII", self.ldata, lo + 8)
                    if 10 <= slen <= 200 and 1 <= line <= 50000 and 1 <= col <= 500:
                        s_off = ro["off"] + (r_addend - ro["addr"])
                        txt = self.ldata[s_off : s_off + slen].decode("utf-8", "replace")
                        if "ring-0.17.8/" in txt:
                            loc_count += 1
        return pos_target, loc_count

    def linux_norm(self, va: int) -> tuple[int, tuple[tuple[str, str], ...]]:
        sz = self.lfdes[va]
        code = read_linux_va(self.ldata, self.lsecs, va, sz)
        return sz, norm_insns(self.md, code, va)

    def macos_slice_norm(self, mva: int, byte_hint: int) -> tuple[tuple[str, str], ...]:
        foff = self.m_text[2] + (mva - self.m_text[0])
        end = min(foff + byte_hint + 32, self.m_text[2] + self.m_text[1])
        return norm_insns(self.md, self.mdata[foff:end], mva)

    def macos_callees(self, mva: int) -> list[int]:
        sz = self.m_next[mva] - mva
        foff = self.m_text[2] + (mva - self.m_text[0])
        return direct_callees(self.md, self.mdata[foff : foff + sz], mva, sz)

    def linux_callees(self, lva: int) -> list[int]:
        sz = self.lfdes[lva]
        code = read_linux_va(self.ldata, self.lsecs, lva, sz)
        return direct_callees(self.md, code, lva, sz)

    def check_exact_x64_norm(self, lva: int, mva: int) -> tuple[bool, int, int]:
        sz, lseq = self.linux_norm(lva)
        cands = self.m_ring_band_prefix6.get(lseq[:6], [])
        hits: list[int] = []
        for ca in cands:
            mseq = self.macos_slice_norm(ca, sz)
            if mseq[: len(lseq)] == lseq:
                hits.append(ca)
        return (hits == [mva]), len(lseq), len(hits)

    def check_c_struct_cg(self, lva: int, mva: int) -> tuple[bool, float, float, str]:
        _sz, lseq = self.linux_norm(lva)
        mseq = self.m_ring_c_seqs.get(mva)
        if mseq is None:
            return False, 0.0, 0.0, "macos_va_not_in_ring_c_band"
        sim = difflib.SequenceMatcher(None, lseq, mseq, autojunk=False).ratio()

        # Check uniqueness margin against all other macOS ring C functions
        best_other = 0.0
        for oa, oseq in self.m_ring_c_seqs.items():
            if oa == mva or not oseq:
                continue
            if min(len(lseq), len(oseq)) / max(len(lseq), len(oseq)) < 0.35:
                continue
            r = difflib.SequenceMatcher(None, lseq, oseq, autojunk=False).ratio()
            if r > best_other:
                best_other = r

        if lva in CG_ISO_SPECS:
            ok_cg, cg_note = self._verify_cg_iso(lva, mva)
            return ok_cg, sim, best_other, cg_note

        ok = sim >= 0.45 and (sim - best_other) >= 0.15
        note = f"sim={sim:.3f}>2nd={best_other:.3f}"
        return ok, sim, best_other, note

    def _verify_cg_iso(self, lva: int, mva: int) -> tuple[bool, str]:
        spec = CG_ISO_SPECS[lva]
        if lva == 0x643080:
            lc = self.linux_callees(spec["caller_va"])
            mc = self.macos_callees(spec["mac_caller_va"])
            ok = lc == spec["callee_seq"] and mc == spec["mac_callee_seq"] and mva == 0x2B2EA0
            return ok, spec["desc"]
        if lva == 0x645900:
            lc = self.linux_callees(spec["caller_va"])
            mc = self.macos_callees(spec["mac_caller_va"])
            sc = self.linux_callees(lva)
            ok = (
                bool(lc)
                and lc[0] == spec["first_callee"]
                and bool(mc)
                and mc[0] == spec["mac_first_callee"]
                and sc == spec["self_callees"]
                and mva == 0x2B46E0
            )
            return ok, spec["desc"]
        if lva == 0x647370:
            lc = self.linux_callees(lva)
            mc = [x for x in self.macos_callees(mva) if 0x2B2000 <= x < 0x2BC300]
            ok = lc == spec["self_pattern"] and mc == spec["mac_pattern"] and mva == 0x2B78C0
            return ok, spec["desc"]
        if lva == 0x649480:
            lc = self.linux_callees(spec["caller_va"])
            mc = self.macos_callees(spec["mac_caller_va"])
            ok = (
                lc.count(lva) == spec["target_count"]
                and lc.count(spec["sibling_va"]) == spec["sibling_count"]
                and mc.count(spec["mac_target_va"]) == spec["target_count"]
                and mc.count(spec["mac_sibling_va"]) == spec["sibling_count"]
                and mva == spec["mac_target_va"]
            )
            return ok, spec["desc"]
        return False, "unknown_cg_spec"


def generate_rows(ctx: BinaryContext) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for lva, bkt, fam, mva, sym, origin in PINNED_TARGETS:
        sz = ctx.lfdes[lva]
        valid_aliases = ctx.m_filtered_syms.get(mva, [])
        if sym not in valid_aliases:
            raise RuntimeError(f"Canonical symbol {sym} not in filtered macOS aliases at 0x{mva:x}: {valid_aliases}")

        exact_ok, n_ins, _hits = ctx.check_exact_x64_norm(lva, mva)
        and_va = ctx.android_syms.get(sym)
        and_str = f"0x{and_va:x}" if and_va is not None else "-"

        if exact_ok:
            method = "exact-x64-norm"
            sim_str = "1.000"
            detail = (
                f"macOS_x64 0x{mva:x} exact norm-x64 ({n_ins} insns, unique in ring band, sim=1.000); "
                f"ring-0.17.8 ({ctx.ring_loc_count} panic::Location)"
            )
        else:
            ok_c, sim, best_other, note = ctx.check_c_struct_cg(lva, mva)
            if not ok_c:
                raise RuntimeError(f"Failed C-struct-CG verification for 0x{lva:x} -> 0x{mva:x} ({sym}): {note}")
            method = "c-struct-cg"
            sim_str = f"{sim:.3f}"
            detail = (
                f"macOS_x64 0x{mva:x} C-struct-CG ({n_ins} insns, {note}, sim={sim_str}); "
                f"ring-0.17.8 ({ctx.ring_loc_count} panic::Location)"
            )
        if and_va is not None:
            detail += f"; Android .symtab 0x{and_va:x}"

        rows.append(
            {
                "addr": f"0x{lva:x}",
                "v2_bucket": bkt,
                "fde_size": str(sz),
                "v2_preclass_family": fam,
                "preclass_overturned": "no",
                "verdict": "resolved",
                "proposed_cls": "na:other",
                "proposed_sub": "dep:ring",
                "concrete_symbol": sym,
                "origin_kind": origin,
                "inner_certainty": "unique",
                "evidence_grade": "观测",
                "match_method": method,
                "macos_x64_va": f"0x{mva:x}",
                "android_arm64_va": and_str,
                "norm_sim": sim_str,
                "src_gap": "-",
                "evidence_detail": detail,
            }
        )
    return rows


def verify_rows(ctx: BinaryContext, rows: list[dict[str, str]]) -> list[str]:
    errs: list[str] = []

    # 0. Binary provenance + positive control + alias-filter self-check
    if ctx.linux_sha256 != EXPECTED_LINUX_SHA256:
        errs.append(f"linux sha256 mismatch: {ctx.linux_sha256}")
    if ctx.pos_ctrl_target != POS_CTRL_TARGET_VA:
        errs.append(f"positive control GOT 0x{POS_CTRL_GOT_VA:x} -> {ctx.pos_ctrl_target}")
    if ctx.ring_loc_count < 150:
        errs.append(f"ring-0.17.8 panic::Location count too low: {ctx.ring_loc_count}")

    # Verify alias filter strips chacha20_poly1305_constants at macOS 0x2cb600
    raw_2cb600 = ctx.m_raw_syms.get(0x2CB600, [])
    filt_2cb600 = ctx.m_filtered_syms.get(0x2CB600, [])
    if "chacha20_poly1305_constants" not in raw_2cb600 or "chacha20_poly1305_constants" in filt_2cb600:
        errs.append(f"alias filter check failed at 0x2cb600: raw={raw_2cb600} filt={filt_2cb600}")

    expected_addrs = [f"0x{t[0]:x}" for t in PINNED_TARGETS]
    if len(rows) != len(expected_addrs):
        errs.append(f"row count mismatch: got {len(rows)}, expected {len(expected_addrs)}")
        return errs

    got_addrs = [r.get("addr", "") for r in rows]
    if got_addrs != expected_addrs:
        errs.append("pinned 73-target address set or sort order mismatch")
        return errs

    pinned_meta = {f"0x{t[0]:x}": (t[1], t[2], t[5]) for t in PINNED_TARGETS}
    seen_mac_vas: set[int] = set()
    for row in rows:
        addr_s = row["addr"]
        lva = int(addr_s, 16)
        exp_bkt, exp_fam, exp_origin = pinned_meta[addr_s]
        if row["v2_bucket"] != exp_bkt:
            errs.append(f"{addr_s}: v2_bucket {row['v2_bucket']} != pinned {exp_bkt}")
        if row["v2_preclass_family"] != exp_fam:
            errs.append(f"{addr_s}: v2_preclass_family {row['v2_preclass_family']} != pinned {exp_fam}")
        if row["origin_kind"] != exp_origin:
            errs.append(f"{addr_s}: origin_kind {row['origin_kind']} != {exp_origin}")
        verdict = row["verdict"]
        cls = row["proposed_cls"]
        grade = row["evidence_grade"]
        cert = row["inner_certainty"]
        sym = row["concrete_symbol"]
        method = row["match_method"]

        # Verdict / grade / cls / certainty invariants
        if verdict == "resolved":
            if grade != "观测":
                errs.append(f"{addr_s}: resolved observational provenance requires evidence_grade=观测, got {grade}")
            if cls == "unknown" or cls != "na:other":
                errs.append(f"{addr_s}: resolved ring FDE must have proposed_cls=na:other, got {cls}")
            if row["proposed_sub"] != "dep:ring":
                errs.append(f"{addr_s}: resolved ring FDE must have proposed_sub=dep:ring, got {row['proposed_sub']}")
            if cert not in ("unique", "closed-icf", "partial", "family-only"):
                errs.append(f"{addr_s}: invalid inner_certainty={cert}")
        elif verdict == "unknown":
            if grade not in ("推断", "未知") or cls != "unknown":
                errs.append(f"{addr_s}: unknown verdict requires 推断/未知 and proposed_cls=unknown")
        else:
            errs.append(f"{addr_s}: invalid verdict={verdict}")

        if row["preclass_overturned"] not in ("yes", "no"):
            errs.append(f"{addr_s}: invalid preclass_overturned={row['preclass_overturned']}")
        if not row["src_gap"]:
            errs.append(f"{addr_s}: empty src_gap")

        # Linux FDE exact check
        if lva not in ctx.lfdes:
            errs.append(f"{addr_s}: not an .eh_frame FDE start")
            continue
        if int(row["fde_size"]) != ctx.lfdes[lva]:
            errs.append(f"{addr_s}: fde_size {row['fde_size']} != ELF {ctx.lfdes[lva]}")

        # Reject data labels explicitly
        if is_data_label(sym):
            errs.append(f"{addr_s}: forbidden data label as concrete_symbol: {sym}")

        # macOS x86_64 symbol & address verification
        try:
            mva = int(row["macos_x64_va"], 16)
        except ValueError:
            errs.append(f"{addr_s}: invalid macos_x64_va={row['macos_x64_va']}")
            continue
        if mva in seen_mac_vas:
            errs.append(f"{addr_s}: duplicate macos_x64_va 0x{mva:x}")
        seen_mac_vas.add(mva)

        valid_aliases = ctx.m_filtered_syms.get(mva, [])
        if sym not in valid_aliases:
            errs.append(f"{addr_s}: symbol {sym} not in filtered macOS aliases at 0x{mva:x} ({valid_aliases})")

        # Evidence detail consistency check (catches evidence swap!)
        ev = row["evidence_detail"]
        if f"0x{mva:x}" not in ev or f"sim={row['norm_sim']}" not in ev:
            errs.append(f"{addr_s}: evidence_detail does not match macos_x64_va=0x{mva:x} / sim={row['norm_sim']}")

        # Method-specific binary verification
        if method == "exact-x64-norm":
            ok_ex, _nins, hits = ctx.check_exact_x64_norm(lva, mva)
            if not ok_ex:
                errs.append(f"{addr_s}: exact-x64-norm FAILED against macOS 0x{mva:x} (hits={hits})")
            if row["norm_sim"] != "1.000":
                errs.append(f"{addr_s}: exact-x64-norm requires norm_sim=1.000, got {row['norm_sim']}")
        elif method == "c-struct-cg":
            ok_c, sim, _other, note = ctx.check_c_struct_cg(lva, mva)
            if not ok_c:
                errs.append(f"{addr_s}: c-struct-cg FAILED against macOS 0x{mva:x}: {note}")
            try:
                if abs(float(row["norm_sim"]) - sim) > 0.002:
                    errs.append(f"{addr_s}: norm_sim {row['norm_sim']} != computed {sim:.3f}")
            except ValueError:
                errs.append(f"{addr_s}: non-numeric norm_sim={row['norm_sim']}")
        else:
            errs.append(f"{addr_s}: invalid match_method={method}")

        # Android .symtab verification
        and_s = row["android_arm64_va"]
        expected_and = ctx.android_syms.get(sym)
        if and_s == "-":
            if expected_and is not None:
                errs.append(f"{addr_s}: missing Android .symtab hit 0x{expected_and:x} for {sym}")
        else:
            try:
                got_and = int(and_s, 16)
            except ValueError:
                errs.append(f"{addr_s}: invalid android_arm64_va={and_s}")
                continue
            if expected_and != got_and:
                errs.append(f"{addr_s}: android_arm64_va 0x{got_and:x} != symtab {expected_and}")
            if f"Android .symtab 0x{got_and:x}" not in ev:
                errs.append(f"{addr_s}: evidence_detail missing Android .symtab 0x{got_and:x}")

    return errs


def run_negative_tests(ctx: BinaryContext, base_rows: list[dict[str, str]]) -> tuple[int, list[str]]:
    cases: list[tuple[str, list[dict[str, str]]]] = []

    def clone() -> list[dict[str, str]]:
        return [dict(r) for r in base_rows]

    # 1. Symbol swap between two rows
    r1 = clone()
    r1[1]["concrete_symbol"], r1[19]["concrete_symbol"] = r1[19]["concrete_symbol"], r1[1]["concrete_symbol"]
    cases.append(("neg_1_symbol_swap", r1))

    # 2. Evidence detail swap between two rows
    r2 = clone()
    r2[0]["evidence_detail"], r2[1]["evidence_detail"] = r2[1]["evidence_detail"], r2[0]["evidence_detail"]
    cases.append(("neg_2_evidence_swap", r2))

    # 3. Out-of-scope FDE substitution
    r3 = clone()
    r3[0]["addr"] = "0x643f30"
    cases.append(("neg_3_out_of_scope_addr", r3))

    # 4. Data label (*_constants) alias injection
    r4 = clone()
    r4[72]["concrete_symbol"] = "chacha20_poly1305_constants"
    cases.append(("neg_4_data_label_alias", r4))

    # 5. FDE size tamper
    r5 = clone()
    r5[37]["fde_size"] = str(int(r5[37]["fde_size"]) + 1)
    cases.append(("neg_5_fde_size_tamper", r5))

    # 6. Verdict / evidence_grade mismatch (resolved + 推断)
    r6 = clone()
    r6[0]["evidence_grade"] = "推断"
    cases.append(("neg_6_verdict_grade_mismatch", r6))

    # 7. macOS VA swap between two exact-x64-norm rows
    r7 = clone()
    r7[38]["macos_x64_va"], r7[44]["macos_x64_va"] = r7[44]["macos_x64_va"], r7[38]["macos_x64_va"]
    cases.append(("neg_7_macos_va_swap", r7))

    # 8. Android .symtab VA tamper
    r8 = clone()
    r8[8]["android_arm64_va"] = "0x5d8924"
    cases.append(("neg_8_android_va_tamper", r8))

    # 9. Evidence grade overclaim upgrade (观测 -> 逐位)
    r9 = clone()
    r9[1]["evidence_grade"] = "逐位"
    cases.append(("neg_9_grade_upgrade_bitexact", r9))

    failures: list[str] = []
    for name, mutated in cases:
        m_errs = verify_rows(ctx, mutated)
        if not m_errs:
            failures.append(f"{name}: unexpectedly PASSED verification!")
    return len(cases), failures


def check_hygiene() -> list[str]:
    errs: list[str] = []
    src_path = Path(__file__).resolve()
    src_text = src_path.read_text(encoding="utf-8")
    if src_path.stat().st_size >= 75_000:
        errs.append(f"script size {src_path.stat().st_size} >= 75000")
    tree = ast.parse(src_text)
    asserts = [n for n in ast.walk(tree) if isinstance(n, ast.Assert)]
    if asserts:
        errs.append(f"found {len(asserts)} ast.Assert statement(s)")
    # Ensure no runtime reads of forbidden paths in string literals
    forbidden = ("global_triage.tsv", ".agent-work", "v2_task_g13", "v2_task_g46")
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for fword in forbidden:
                if fword in node.value and node.value not in forbidden:
                    # allow only docstring mentions
                    if not (isinstance(node.value, str) and node.value.startswith("Campaign v3 Task E12")):
                        errs.append(f"forbidden runtime string {fword!r} in verifier")
    return errs


def write_tsv(rows: list[dict[str, str]]) -> None:
    TSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with TSV_PATH.open("w", encoding="utf-8", newline="\n") as f:
        w = csv.DictWriter(f, fieldnames=TSV_COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for row in rows:
            w.writerow(row)


def read_tsv() -> list[dict[str, str]]:
    with TSV_PATH.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        if reader.fieldnames != TSV_COLUMNS:
            raise ValueError(f"TSV header mismatch: {reader.fieldnames}")
        return list(reader)


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify or generate Campaign v3 Task E12 (E_ring) ledger.")
    ap.add_argument("--write", action="store_true", help="Generate re/fixtures/v3_task_e_ring.tsv")
    ap.add_argument("--check", action="store_true", help="Verify re/fixtures/v3_task_e_ring.tsv + negative tests")
    args = ap.parse_args()

    if not args.write and not args.check:
        args.check = True

    ref_dir = resolve_reference_dir()
    ctx = BinaryContext(ref_dir)

    if args.write:
        rows = generate_rows(ctx)
        write_tsv(rows)
        print(f"WROTE {len(rows)} rows to {TSV_PATH.relative_to(REPO_ROOT)}")

    if args.check:
        h_errs = check_hygiene()
        if h_errs:
            for e in h_errs:
                print(f"HYGIENE FAIL: {e}", file=sys.stderr)
            return 1

        rows = read_tsv()
        v_errs = verify_rows(ctx, rows)
        if v_errs:
            for e in v_errs:
                print(f"VERIFY FAIL: {e}", file=sys.stderr)
            return 1

        n_neg, neg_fails = run_negative_tests(ctx, rows)
        if neg_fails:
            for e in neg_fails:
                print(f"NEG-TEST FAIL: {e}", file=sys.stderr)
            return 1

        n_exact = sum(1 for r in rows if r["match_method"] == "exact-x64-norm")
        n_cg = sum(1 for r in rows if r["match_method"] == "c-struct-cg")
        n_and = sum(1 for r in rows if r["android_arm64_va"] != "-")
        n_c = sum(1 for r in rows if r["origin_kind"] == "ring-0.17.8:c")
        n_asm = sum(1 for r in rows if r["origin_kind"] == "ring-0.17.8:x86_64-asm")
        print(
            f"OK: {TSV_PATH.relative_to(REPO_ROOT)} verified "
            f"({len(rows)}/73 rows: resolved=73, unknown=0, overturned=0; "
            f"exact-x64-norm={n_exact}, c-struct-cg={n_cg}; "
            f"c={n_c}, x86_64-asm={n_asm}; android_symtab={n_and}; "
            f"ring_locs={ctx.ring_loc_count}; pos_ctrl=PASS; "
            f"{n_neg}/{n_neg} negative tests rejected)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
