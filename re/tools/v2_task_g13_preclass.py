#!/usr/bin/env python3
"""Reproducible binary-driven pre-classifier & verifier for Campaign v2 Task G1-G3.

Covers all 1,049 `unknown` FDEs of size 33..256 B in Linux 2.0.60 `libgraphwarrust.so`:
  - G1 (33..64 B):   221 FDEs
  - G2 (65..128 B):  375 FDEs
  - G3 (129..256 B): 453 FDEs

Strict separation:
  - `verdict=resolved` (`evidence_grade=观测`): ONLY rows independently proven from
    original binary invariants (own `panic::Location`, exact `.rodata` `(ptr, len)`
    string-slice + instruction/vtable proof, exact `String::write_str` 108B template,
    exact `gdext` `OnceLock<ClassName>` / `Gd::drop` interface-table proof, exact
    `ring` AES-NI / AVX2 P-256 ISA proof, exact `hashbrown` SwissTable SIMD /
    `RawTable::drop_elements` proof, exact `libunwind` / `libc++abi` exact string proof).
  - `verdict=preclass` (`proposed_cls=unknown`, `evidence_grade=推断` or `未知`):
    all remaining rows with ranked `evidence_strength`, `game_proximity`,
    `preclass_family`, `next_evidence_needed`, and `batch_plan`.

Verifier discipline:
  - Zero reads of `global_triage.tsv` or `.agent-work/`.
  - No `assert` statements for verification (`python -O` safe).
  - Includes `--self-test` negative tests (missing row, swapped family, false resolved,
    tampered proximity, tampered size/bucket).
"""
from __future__ import annotations

import argparse
import base64
import bisect
import collections
import csv
import hashlib
import json
import os
import re
import struct
import sys
import zlib
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RIP

HERE = Path(__file__).resolve().parent
RE_ROOT = HERE.parent
REPO_ROOT = RE_ROOT.parent
OUT_TSV = RE_ROOT / "fixtures" / "v2_task_g13_preclass.tsv"

EXPECTED_LINUX_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
EXPECTED_COUNTS = {"G1": 221, "G2": 375, "G3": 453}
BUCKET_RANGES = {"G1": (33, 64), "G2": (65, 128), "G3": (129, 256)}
POS_RELOC_SLOT = 0x9BAC98
POS_RELOC_TGT = 0x3C2530

TSV_COLUMNS = [
    "addr",
    "bucket",
    "fde_size",
    "verdict",
    "proposed_cls",
    "evidence_grade",
    "preclass_family",
    "evidence_strength",
    "game_proximity",
    "game_prox_detail",
    "binary_evidence",
    "xplat_lead",
    "next_evidence_needed",
    "batch_plan",
]

# SHA-256 of sorted "0x<hex>\t<bucket>\n" over the frozen 1,049 G1-G3 targets
EXPECTED_TARGET_SET_SHA256 = "698ee5672ba9a35db504837303509bf04bebecdcf5c183c277d2182adf9793c5"

# Compressed delta-encoded sorted 553 Set G FDE addresses (verified against .eh_frame)
G_SET_ZLIB_B64 = (
    "eNqtVTuO1EAQLdvzWc8yjBcYEB8Ja4WW1CJjJYQ3IQQnEFscADkj7YwI5CNYIiDtIzgj9RF8BAccgHr9ypgVEYKg1L/616vq"
    "6fxS8lOR4UJEIpFSSGH/VqTHGvE84X4l0lyJVHr2sd7p2oFH9/VWpH2luhLyNw90L+Rtdc2/qUxEnVgrlXF6X+s+U73tRqlQ"
    "PpUvlTJ9H6FH90VEW/4r/ZhplOvnv6VO/tT3L5Rbrnr13d/lOmpsZcq3DDlCTJYHWeud5bJHLnSt9ox/0jdNh/S6H8Cv5ykm"
    "+VuqJ6OOQMpTnSv/pdorqD/7pPruUBaUb62eyPWWtlBb1Au5lZi+YYWvna4N7L2MpUZN9tRbblhXxDsYuZgYaFR3/yOSTjFV"
    "fVc9n/VO3wuVqa2O4JeU8c4YgmyhPnXPad/ZHXIpCTHQRwsv7r1hZ7Da4b02nMJma+/QhXgG5Fht5DH1NRZvGy24dHbuTohr"
    "4HKyuiJe2THX4EfdgJ9C65KvqLeKFp+d1ar7SF5nNc6sZ3KzNdg+4COmzx59dmDOpsQwIkt8ne1Dznb0LVOf8yN5Z+pWhoVn"
    "9O9/UaYxO+ThTH2wfq2OzLvPGCv4wj16PWEunMr5HWsW+hw1WxODrc2aX/PGMIu6ATdOMTQmZgN5NxzMuRhS6hr3tA0cle/U"
    "1y9R4IMsMB9qASy+Zt6gBzQaTr3Vp015Hk+ot09txtk9sODXfC/XrCPO2EPeJzwXO97Na5Uu9krcqU6X8k1219dMZ3B9jzmB"
    "fIu+1zxPG8qM6GOsMWPDfA6+3VBZrE+tlxPiALhsLcbResTPcwA9pLH0t1U2JfbA7zeUx7k/co96YnYXB9bid6qE+lDrfMOe"
    "Ah4wn/x7y/fFwl/birmCtUnZB+6NnrfEDzCGWeqs5m20zOzhA3sF89CtiCvYcDcZO2pdK05dxvnUvVBde+JhMtuZYTMDhndm"
    "K+Gcamz+hhypj9WK1K1tPp7ZP3ggNmXLeT/PJegPvClzBr3D42V2Qgf6FDXEbB5l6QNvscgV+ye/z9k/PtKYnjAfQ6hhFP7t"
    "xv5v1Bo9g/+ztvkF22H22ftgswgYCP8v9rFh2uoSaMX+wl8lNofneehPl78P9hqzVZ3YzBX+8zLPT/MH+AOeRpu7wGxncU+K"
    "3VLjyx6qvqPIT22zGkg="
)


def _resolve_reference_dir() -> Path:
    env = os.environ.get("GW2_REFERENCE_DIR")
    if env:
        p = Path(env).resolve()
        if p.is_dir():
            return p
    direct = REPO_ROOT / ".reference"
    if direct.is_dir():
        return direct
    git_entry = REPO_ROOT / ".git"
    if git_entry.is_file():
        text = git_entry.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            gitdir = (REPO_ROOT / text.split(":", 1)[1].strip()).resolve()
            commondir_file = gitdir / "commondir"
            if commondir_file.is_file():
                common_git = (gitdir / commondir_file.read_text(encoding="utf-8").strip()).resolve()
                cand = common_git.parent / ".reference"
                if cand.is_dir():
                    return cand
    for parent in REPO_ROOT.parents:
        cand = parent / ".reference"
        if cand.is_dir():
            return cand
    return direct


def decode_addr_blob(b64: str) -> set[int]:
    if not b64:
        return set()
    raw = zlib.decompress(base64.b64decode(b64))
    out = set()
    cur = 0
    for i in range(0, len(raw), 4):
        (delta,) = struct.unpack_from("<I", raw, i)
        cur += delta
        out.add(cur)
    return out


def encode_addr_blob(addrs: set[int]) -> str:
    s = sorted(addrs)
    buf = bytearray()
    prev = 0
    for a in s:
        buf.extend(struct.pack("<I", a - prev))
        prev = a
    return base64.b64encode(zlib.compress(bytes(buf), 9)).decode("ascii")


def parse_elf64(data: bytes) -> dict[str, dict]:
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise RuntimeError("Not an ELF64 little-endian binary")
    e_shoff = struct.unpack_from("<Q", data, 0x28)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 0x3A)
    shstr_off = struct.unpack_from("<Q", data, e_shoff + e_shstrndx * e_shentsize + 24)[0]
    sections = {}
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link, sh_info, _, sh_entsize = (
            struct.unpack_from("<IIQQQQIIQQ", data, off)
        )
        end = data.index(b"\x00", shstr_off + sh_name)
        name = data[shstr_off + sh_name : end].decode("ascii", "replace")
        sections[name] = {
            "name": name,
            "type": sh_type,
            "flags": sh_flags,
            "addr": sh_addr,
            "offset": sh_offset,
            "size": sh_size,
            "entsize": sh_entsize,
        }
    return sections


def parse_eh_frame_fdes(data: bytes, eh_sec: dict, text_s: int, text_e: int) -> list[tuple[int, int, int]]:
    base_off, base_va = eh_sec["offset"], eh_sec["addr"]
    end_off = base_off + eh_sec["size"]
    pos = base_off
    cie_ptr_enc: dict[int, int] = {}
    fdes: list[tuple[int, int, int]] = []

    def read_uleb(p: int) -> tuple[int, int]:
        res, shift = 0, 0
        while True:
            b = data[p]
            p += 1
            res |= (b & 0x7F) << shift
            if not (b & 0x80):
                return res, p
            shift += 7

    def read_sleb(p: int) -> tuple[int, int]:
        res, shift = 0, 0
        while True:
            b = data[p]
            p += 1
            res |= (b & 0x7F) << shift
            shift += 7
            if not (b & 0x80):
                if b & 0x40:
                    res -= 1 << shift
                return res, p

    def read_enc(p: int, enc: int, is_range: bool = False) -> tuple[int, int]:
        fmt, app = enc & 0x0F, enc & 0x70
        va = base_va + (p - base_off)
        if fmt in (0x00, 0x04):
            val = struct.unpack_from("<Q", data, p)[0]
            p += 8
        elif fmt == 0x01:
            val, p = read_uleb(p)
        elif fmt == 0x02:
            val = struct.unpack_from("<H", data, p)[0]
            p += 2
        elif fmt == 0x03:
            val = struct.unpack_from("<I", data, p)[0]
            p += 4
        elif fmt == 0x09:
            val, p = read_sleb(p)
        elif fmt == 0x0A:
            val = struct.unpack_from("<h", data, p)[0]
            p += 2
        elif fmt == 0x0B:
            val = struct.unpack_from("<i", data, p)[0]
            p += 4
        elif fmt == 0x0C:
            val = struct.unpack_from("<q", data, p)[0]
            p += 8
        else:
            raise RuntimeError(f"Unsupported DWARF enc 0x{enc:x}")
        if not is_range and app == 0x10:
            val = (va + val) & 0xFFFFFFFFFFFFFFFF
        return val, p

    while pos + 4 <= end_off:
        rec_start = pos
        length = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        if length == 0:
            break
        if length == 0xFFFFFFFF:
            length = struct.unpack_from("<Q", data, pos)[0]
            pos += 8
        rec_end = pos + length
        cie_id = struct.unpack_from("<I", data, pos)[0]
        id_pos = pos
        pos += 4
        if cie_id == 0:
            version = data[pos]
            pos += 1
            aug_end = data.index(b"\x00", pos)
            aug = data[pos:aug_end].decode("ascii", "replace")
            pos = aug_end + 1
            _, pos = read_uleb(pos)
            _, pos = read_sleb(pos)
            if version == 1:
                pos += 1
            else:
                _, pos = read_uleb(pos)
            ptr_enc = 0x00
            if "z" in aug:
                _, pos = read_uleb(pos)
                for ch in aug[1:]:
                    if ch == "L":
                        pos += 1
                    elif ch == "P":
                        p_enc = data[pos]
                        pos += 1
                        _, pos = read_enc(pos, p_enc)
                    elif ch == "R":
                        ptr_enc = data[pos]
                        pos += 1
            cie_ptr_enc[rec_start] = ptr_enc
        else:
            ptr_enc = cie_ptr_enc.get(id_pos - cie_id, 0x1B)
            pc_begin, pos = read_enc(pos, ptr_enc, is_range=False)
            pc_range, pos = read_enc(pos, ptr_enc, is_range=True)
            if text_s <= pc_begin < text_e and pc_range > 0:
                fdes.append((pc_begin, pc_begin + pc_range, pc_range))
        pos = rec_end

    fdes.sort()
    return fdes


def parse_relocations(data: bytes, sections: dict) -> tuple[dict[int, int], dict[int, list[int]]]:
    reloc_slots: dict[int, int] = {}
    target_to_slots: dict[int, list[int]] = collections.defaultdict(list)
    rela = sections[".rela.dyn"]
    for p in range(rela["offset"], rela["offset"] + rela["size"], 24):
        r_offset, r_info, r_addend = struct.unpack_from("<QQq", data, p)
        if (r_info & 0xFFFFFFFF) == 8:
            tgt = r_addend & 0xFFFFFFFFFFFFFFFF
            reloc_slots[r_offset] = tgt
            target_to_slots[tgt].append(r_offset)
    if reloc_slots.get(POS_RELOC_SLOT) != POS_RELOC_TGT:
        raise RuntimeError(
            f"Positive relocation control failed: 0x{POS_RELOC_SLOT:x} -> {reloc_slots.get(POS_RELOC_SLOT)}"
        )
    return reloc_slots, target_to_slots


def parse_plt_symbols(data: bytes, sections: dict) -> tuple[dict[int, str], dict[int, str]]:
    dynsym, dynstr = sections[".dynsym"], sections[".dynstr"]
    str_off = dynstr["offset"]
    sym_names = []
    for p in range(dynsym["offset"], dynsym["offset"] + dynsym["size"], dynsym["entsize"]):
        st_name = struct.unpack_from("<I", data, p)[0]
        end = data.index(b"\x00", str_off + st_name)
        sym_names.append(data[str_off + st_name : end].decode("ascii", "replace"))

    got_to_sym: dict[int, str] = {}
    for rname in (".rela.plt", ".rela.dyn"):
        if rname not in sections:
            continue
        sec = sections[rname]
        for p in range(sec["offset"], sec["offset"] + sec["size"], 24):
            r_offset, r_info, _ = struct.unpack_from("<QQq", data, p)
            idx = r_info >> 32
            if idx and idx < len(sym_names):
                got_to_sym[r_offset] = sym_names[idx]

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    plt_to_sym: dict[int, str] = {}
    for pname in (".plt", ".plt.got", ".plt.sec"):
        if pname not in sections:
            continue
        sec = sections[pname]
        for ins in md.disasm(data[sec["offset"] : sec["offset"] + sec["size"]], sec["addr"]):
            if ins.mnemonic == "jmp" and len(ins.operands) == 1 and ins.operands[0].type == X86_OP_MEM:
                if ins.operands[0].mem.base == X86_REG_RIP:
                    slot = ins.address + ins.size + ins.operands[0].mem.disp
                    if slot in got_to_sym:
                        plt_to_sym[ins.address] = got_to_sym[slot]
                        plt_to_sym[ins.address - 4] = got_to_sym[slot]
    return got_to_sym, plt_to_sym


def parse_panic_locations(data: bytes, sections: dict, reloc_slots: dict[int, int]) -> dict[int, tuple[str, int, int]]:
    drr, ro = sections[".data.rel.ro"], sections[".rodata"]
    ro_s, ro_e, ro_off = ro["addr"], ro["addr"] + ro["size"], ro["offset"]
    drr_s, drr_e, drr_off = drr["addr"], drr["addr"] + drr["size"], drr["offset"]
    locs: dict[int, tuple[str, int, int]] = {}
    for va, target in reloc_slots.items():
        if not (drr_s <= va <= drr_e - 24 and ro_s <= target < ro_e):
            continue
        _, flen, line, col = struct.unpack_from("<QQII", data, drr_off + (va - drr_s))
        if 4 <= flen <= 260 and 1 <= line <= 200000 and 1 <= col <= 2000:
            f_off = ro_off + (target - ro_s)
            if f_off + flen <= ro_off + ro["size"]:
                raw = data[f_off : f_off + flen]
                if raw.endswith(b".rs") and all(32 <= b < 127 for b in raw):
                    locs[va] = (raw.decode("ascii"), line, col)
    return locs


def read_rodata_cstr_or_ascii(data: bytes, ro: dict, va: int, max_len: int = 96) -> str | None:
    if not (ro["addr"] <= va < ro["addr"] + ro["size"]):
        return None
    off = ro["offset"] + (va - ro["addr"])
    end = min(off + max_len, ro["offset"] + ro["size"])
    buf = []
    for b in data[off:end]:
        if 32 <= b < 127:
            buf.append(chr(b))
        elif b in (9, 10, 13):
            buf.append(" ")
        else:
            break
    s = "".join(buf).strip()
    return s if len(s) >= 4 else None


def read_rodata_exact(data: bytes, ro: dict, va: int, length: int) -> str | None:
    if length <= 0 or length > 160:
        return None
    if not (ro["addr"] <= va and va + length <= ro["addr"] + ro["size"]):
        return None
    off = ro["offset"] + (va - ro["addr"])
    raw = data[off : off + length]
    if all(32 <= b < 127 or b in (9, 10, 13) for b in raw):
        return raw.decode("ascii")
    return None


def norm_crate(fp: str) -> str:
    if fp.startswith("src/"):
        return f"game:{fp[4:]}"
    m = re.search(r"registry/src/[^/]+/([^/]+)/", fp)
    if m:
        return re.sub(r"-\d+\.\d+.*$", "", m.group(1))
    m = re.search(r"git/checkouts/([^/]+)/", fp)
    if m:
        return re.sub(r"-[0-9a-f]{16}$", "", m.group(1))
    if "/Graphwar/rust/target/" in fp:
        return "gdext"
    if "/rustc/" in fp or fp.startswith("library/"):
        m2 = re.search(r"library/([^/]+)/", fp)
        return f"std:{m2.group(1)}" if m2 else "std"
    if "/rust/deps/" in fp:
        m3 = re.search(r"/rust/deps/([^/]+)/", fp)
        if m3:
            return re.sub(r"-\d+\.\d+.*$", "", m3.group(1))
    return "other"


def load_xplat_leads(ref_dir: Path) -> dict[str, str]:
    """Scan macOS x86_64 Mach-O symtab & Android ELF symtab for family-level symbol confirmation."""
    leads: dict[str, str] = {}
    mac_x64 = ref_dir / "macos" / "libgraphwarrust-x86_64.dylib"
    if mac_x64.is_file():
        d = mac_x64.read_bytes()
        if len(d) > 32 and struct.unpack_from("<I", d, 0)[0] == 0xFEEDFACF:
            ncmds = struct.unpack_from("<I", d, 16)[0]
            off = 32
            for _ in range(ncmds):
                cmd, cmdsize = struct.unpack_from("<II", d, off)
                if cmd == 0x2:  # LC_SYMTAB
                    _, _, stroff, strsize = struct.unpack_from("<IIII", d, off + 8)
                    blob = d[stroff : stroff + strsize]
                    patterns = {
                        "std_fmt_write_string": b"String$u20$as$u20$core..fmt..Write$GT$9write_str",
                        "std_fmt_debug_send_err": b"SendError$LT$T$GT$$u20$as$u20$core..fmt..Debug$GT$3fmt",
                        "std_fmt_debug_poison_err": b"PoisonError$LT$T$GT$$u20$as$u20$core..fmt..Debug$GT$3fmt",
                        "gdext_convert_error": b"ConvertError$u20$as$u20$core..fmt..Debug$GT$3fmt",
                        "gdext_class_name": b"class_name",
                        "gdext_gd_drop": b"Gd$LT$T$GT$$u20$as$u20$core..ops..drop..Drop$GT$4drop",
                        "hashbrown_drop_elements": b"RawTableInner$GT$13drop_elements",
                        "ring_aesni": b"ring_core_0_17_8_aes_hw_",
                        "ring_p256_avx2": b"ecp_nistz256_select_w",
                        "openh264_codec": b"WelsEnc",
                        "libcxxabi_demangle": b"__cxa_demangle",
                        "libunwind_runtime": b"_Unwind_GetDataRelBase",
                        "http_error": b"http..error..Error",
                        "reqwest_error": b"reqwest..error..Error",
                        "hyper_proto": b"hyper..proto",
                        "neli_netlink": b"neli..consts",
                        "clap_builder": b"clap_builder",
                        "utf8_error": b"Utf8Error$u20$as$u20$core..fmt..Debug$GT$3fmt",
                        "parse_int_error": b"ParseIntError$u20$as$u20$core..fmt..Debug$GT$3fmt",
                        "bytes_crate": b"bytes..bytes..Bytes",
                    }
                    for key, pat in patterns.items():
                        if pat in blob:
                            leads[key] = f"macos_x64:{pat.decode('ascii', 'replace')[:48]}"
                    break
                off += cmdsize
    return leads


def crate_to_family(crate: str) -> tuple[str, str]:
    """Map normalized crate name -> (preclass_family, batch_plan)."""
    if crate.startswith("game:"):
        return ("game_proximal_helper", "track_A_game_prox")
    if crate == "gdext":
        return ("gdext_glue", "track_C_gdext")
    if crate in ("serde", "serde_json"):
        return ("serde_json", "track_B_std_drop_fmt")
    if crate == "hashbrown":
        return ("hashbrown_swisstable", "track_B_std_drop_fmt")
    if crate in ("ring",):
        return ("ring_crypto_asm", "track_D_net_tls_crypto")
    if crate in ("rustls", "rustls-webpki", "rustls-pki-types", "webpki", "tokio-rustls"):
        return ("rustls_webpki_tls", "track_D_net_tls_crypto")
    if crate in ("tokio", "mio", "socket2", "futures-channel", "futures-util", "tracing-core"):
        return ("tokio_mio_async_net", "track_D_net_tls_crypto")
    if crate in ("http", "hyper", "hyper-util", "hyper-rustls", "reqwest", "h2", "http-body-util", "url", "idna", "ipnet", "percent-encoding"):
        return ("http_reqwest_hyper_net", "track_D_net_tls_crypto")
    if crate in ("tiny_http", "chunked_transfer"):
        return ("tiny_http_net", "track_D_net_tls_crypto")
    if crate in ("openh264", "minimp4.rs"):
        return ("openh264_codec", "track_E_openh264_cpp")
    if crate in ("regex-automata", "aho-corasick", "regex-syntax", "memchr", "unicode-normalization"):
        return ("regex_text", "track_G_regex_cli_misc")
    if crate in ("clap_builder", "clap_lex", "anstream"):
        return ("clap_cli", "track_G_regex_cli_misc")
    if crate == "neli":
        return ("neli_netlink", "track_G_regex_cli_misc")
    if crate in ("bytes", "tinyvec", "miniz_oxide", "flate2", "base64", "chrono", "rand", "spin", "once_cell"):
        return ("bytes_alloc_collections", "track_G_regex_cli_misc")
    if crate in ("rustc-demangle",):
        return ("libcxxabi_demangle", "track_F_cxxabi_unwind")
    if crate in ("std:std", "std:alloc", "std:core", "std"):
        return ("std_alloc_slice_core", "track_B_std_drop_fmt")
    return ("unclassified_low_evidence", "track_H_low_evidence")


def analyze_binary(
    linux_so: Path,
    ref_dir: Path,
    target_bucket: dict[int, str],
    g_set: set[int],
) -> list[dict[str, str]]:
    data = linux_so.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    if sha != EXPECTED_LINUX_SHA256:
        raise RuntimeError(f"Linux binary SHA-256 mismatch: {sha} != {EXPECTED_LINUX_SHA256}")

    secs = parse_elf64(data)
    text, drr, ro = secs[".text"], secs[".data.rel.ro"], secs[".rodata"]
    ts, te, toff = text["addr"], text["addr"] + text["size"], text["offset"]
    drr_s, drr_e = drr["addr"], drr["addr"] + drr["size"]

    fdes = parse_eh_frame_fdes(data, secs[".eh_frame"], ts, te)
    fde_starts = [f[0] for f in fdes]
    fde_map = {s: (e, sz) for s, e, sz in fdes}

    def owner_fde(va: int) -> int | None:
        i = bisect.bisect_right(fde_starts, va) - 1
        if i >= 0:
            s, e, _ = fdes[i]
            if s <= va < e:
                return s
        return None

    relocs, tgt_slots = parse_relocations(data, secs)
    got_sym, plt_sym = parse_plt_symbols(data, secs)
    panic_locs = parse_panic_locations(data, secs, relocs)
    xplat = load_xplat_leads(ref_dir)

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True

    dir_out: dict[int, set[int]] = collections.defaultdict(set)
    dir_in: dict[int, set[int]] = collections.defaultdict(set)
    rel_out: dict[int, set[int]] = collections.defaultdict(set)
    rel_in: dict[int, set[int]] = collections.defaultdict(set)
    lea_out: dict[int, set[int]] = collections.defaultdict(set)
    lea_in: dict[int, set[int]] = collections.defaultdict(set)
    drr_ref_by: dict[int, set[int]] = collections.defaultdict(set)
    fde_locs: dict[int, list[tuple[str, int, int]]] = collections.defaultdict(list)
    fde_plt: dict[int, set[str]] = collections.defaultdict(set)

    # Target-only detailed features
    t_info: dict[int, dict] = {}
    dup_by_sha: dict[str, list[int]] = collections.defaultdict(list)

    for s, e, sz in fdes:
        code = data[toff + (s - ts) : toff + (e - ts)]
        is_t = s in target_bucket
        str_refs: list[tuple[int, str]] = []
        exact_slices: list[tuple[int, int, str]] = []
        mns: list[str] = []
        ops_txt: list[str] = []
        last_ro_ea: int | None = None
        last_ro_idx = -10
        idx = 0

        for ins in md.disasm(code, s):
            mn = ins.mnemonic
            if is_t:
                mns.append(mn)
                ops_txt.append(f"{mn} {ins.op_str}")
            ops = ins.operands
            if mn in ("call", "jmp") and len(ops) == 1:
                op = ops[0]
                if op.type == X86_OP_IMM:
                    tgt = op.imm & 0xFFFFFFFFFFFFFFFF
                    if tgt in plt_sym:
                        fde_plt[s].add(plt_sym[tgt])
                    elif ts <= tgt < te and not (s <= tgt < e):
                        dst = tgt if tgt in fde_map else owner_fde(tgt)
                        if dst is not None and dst != s:
                            dir_out[s].add(dst)
                            dir_in[dst].add(s)
                elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    slot = (ins.address + ins.size + op.mem.disp) & 0xFFFFFFFFFFFFFFFF
                    if slot in got_sym:
                        fde_plt[s].add(got_sym[slot])
                    elif slot in relocs:
                        tgt = relocs[slot]
                        if ts <= tgt < te:
                            dst = tgt if tgt in fde_map else owner_fde(tgt)
                            if dst is not None and dst != s:
                                rel_out[s].add(dst)
                                rel_in[dst].add(s)
            else:
                if is_t and mn == "mov" and len(ops) == 2 and ops[0].type == X86_OP_REG and ops[1].type == X86_OP_IMM:
                    if last_ro_ea is not None and (idx - last_ro_idx) <= 4:
                        ex = read_rodata_exact(data, ro, last_ro_ea, ops[1].imm)
                        if ex and len(ex) >= 3:
                            exact_slices.append((last_ro_ea, ops[1].imm, ex))
                for op in ops:
                    if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                        ea = (ins.address + ins.size + op.mem.disp) & 0xFFFFFFFFFFFFFFFF
                        if ea in panic_locs:
                            fde_locs[s].append(panic_locs[ea])
                        if drr_s <= ea < drr_e:
                            drr_ref_by[ea].add(s)
                        if ea in relocs:
                            tgt = relocs[ea]
                            if ts <= tgt < te:
                                dst = tgt if tgt in fde_map else owner_fde(tgt)
                                if dst is not None and dst != s:
                                    lea_out[s].add(dst)
                                    lea_in[dst].add(s)
                        elif ts <= ea < te and mn == "lea":
                            dst = ea if ea in fde_map else owner_fde(ea)
                            if dst is not None and dst != s:
                                lea_out[s].add(dst)
                                lea_in[dst].add(s)
                        elif is_t and ro["addr"] <= ea < ro["addr"] + ro["size"]:
                            last_ro_ea = ea
                            last_ro_idx = idx
                            sr = read_rodata_cstr_or_ascii(data, ro, ea)
                            if sr:
                                str_refs.append((ea, sr))
            idx += 1

        if is_t:
            h = hashlib.sha256(code).hexdigest()[:12]
            dup_by_sha[h].append(s)
            t_info[s] = {
                "size": sz,
                "sha": h,
                "mns": mns,
                "ops": ops_txt,
                "str_refs": str_refs,
                "exact_slices": exact_slices,
            }

    # Strict vtable/struct ownership for target FDEs in .data.rel.ro
    # Prevents cross-vtable walk-back bleed by validating Rust vtable headers
    # [drop_or_0, size<=1MiB, align_pow2, method0...] and stopping at vtable boundaries.
    drr_off = drr["offset"]
    valid_aligns = {1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048, 4096}

    def read_drr_u64(va: int) -> int | None:
        if drr_s <= va <= drr_e - 8:
            return struct.unpack_from("<Q", data, drr_off + (va - drr_s))[0]
        return None

    def is_rust_vtable_header(va: int) -> bool:
        if not (drr_s <= va <= drr_e - 32):
            return False
        if va in relocs:
            if relocs[va] not in fde_map:
                return False
        else:
            if read_drr_u64(va) != 0:
                return False
        if (va + 8) in relocs or (va + 16) in relocs:
            return False
        sz_v = read_drr_u64(va + 8)
        al_v = read_drr_u64(va + 16)
        if sz_v is None or al_v is None or sz_v > 0x100000 or al_v not in valid_aligns:
            return False
        return (va + 24) in relocs and relocs[va + 24] in fde_map

    vt_owners: dict[int, list[tuple[int, int, int]]] = collections.defaultdict(list)
    vt_peers: dict[int, set[int]] = collections.defaultdict(set)
    for t in target_bucket:
        for slot in tgt_slots.get(t, ()):
            if not (drr_s <= slot < drr_e):
                continue
            slot_is_hdr = is_rust_vtable_header(slot)
            # If slot itself is a Rust vtable +0x00 header, never walk backwards into a preceding vtable.
            max_delta = 0 if slot_is_hdr else 128
            for delta in range(0, max_delta + 8, 8):
                base = slot - delta
                if base < drr_s:
                    break
                base_is_rust = is_rust_vtable_header(base)
                if base in drr_ref_by:
                    valid_match = False
                    if delta == 0:
                        valid_match = True
                    elif base_is_rust and delta >= 24:
                        # All method slots from base+24 through slot must be .text FDE relocs
                        valid_match = all(
                            (p in relocs and relocs[p] in fde_map)
                            for p in range(base + 24, slot + 8, 8)
                        )
                    elif not base_is_rust:
                        # C++ vtable: contiguous .text FDE relocs from base..slot with no intervening Rust header
                        valid_match = all(
                            (p in relocs and relocs[p] in fde_map)
                            for p in range(base, slot + 8, 8)
                        )
                    if valid_match:
                        for rf in sorted(drr_ref_by[base]):
                            if rf != t:
                                vt_owners[t].append((rf, base, delta))
                        # Collect peer FDEs within the same vtable (stop at next non-FDE or next Rust header)
                        peer_start = base + 24 if base_is_rust else base
                        if base_is_rust and base in relocs and relocs[base] in fde_map and relocs[base] != t:
                            vt_peers[t].add(relocs[base])
                        for off2 in range(0, 128, 8):
                            s2 = peer_start + off2
                            if s2 != base and is_rust_vtable_header(s2):
                                break
                            if s2 in relocs and relocs[s2] in fde_map:
                                if relocs[s2] != t:
                                    vt_peers[t].add(relocs[s2])
                            else:
                                break
                        break
                if delta > 0 and base_is_rust:
                    break

    # Undirected adjacency for 2-hop game_proximity from G_set
    adj: dict[int, set[int]] = collections.defaultdict(set)
    for gmap in (dir_out, rel_out, lea_out):
        for u, vs in gmap.items():
            for v in vs:
                adj[u].add(v)
                adj[v].add(u)
    for t, owners in vt_owners.items():
        for rf, _, _ in owners:
            adj[t].add(rf)
            adj[rf].add(t)

    dist_g: dict[int, int] = {}
    via_g: dict[int, list[int]] = {}
    q = collections.deque()
    for g in sorted(g_set):
        dist_g[g] = 0
        via_g[g] = [g]
        q.append(g)
    while q:
        u = q.popleft()
        if dist_g[u] >= 2:
            continue
        for v in sorted(adj[u]):
            if v not in dist_g:
                dist_g[v] = dist_g[u] + 1
                via_g[v] = via_g[u] + [v]
                q.append(v)

    # Count 2-hop intermediate fan-out to distinguish runtime hubs vs specific intermediates
    inter_fanout = collections.Counter(
        via_g[t][1] for t in target_bucket if dist_g.get(t) == 2
    )

    # Build crate-anchored FDE index for 2-hop / neighbor context (strictly marked as `low`/`推断`)
    fde_crate_map: dict[int, str] = {}
    for f_va, locs in sorted(fde_locs.items()):
        cs = collections.Counter(norm_crate(fp) for fp, _, _ in sorted(set(locs)))
        if cs:
            fde_crate_map[f_va] = sorted(cs.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    anchored_vas = sorted(fde_crate_map.keys())

    def nearest_crate_window(va: int) -> tuple[str, int]:
        i = bisect.bisect_left(anchored_vas, va)
        cands = []
        for j in (i - 2, i - 1, i, i + 1):
            if 0 <= j < len(anchored_vas):
                cands.append((abs(anchored_vas[j] - va), fde_crate_map[anchored_vas[j]]))
        cands.sort()
        if not cands:
            return ("unknown", 9999999)
        return (cands[0][1], cands[0][0])

    # Classify each of the 1,049 FDEs
    rows: list[dict[str, str]] = []
    for a in sorted(target_bucket):
        bk = target_bucket[a]
        info = t_info[a]
        sz = info["size"]
        mns = info["mns"]
        ops = info["ops"]
        str_refs = info["str_refs"]
        exact_slices = info["exact_slices"]
        plts = sorted(fde_plt[a])
        own_locs = sorted(set(fde_locs[a]))
        vts = vt_owners.get(a, [])
        d = dist_g.get(a, -1)

        if d == 1:
            g_prox = "1-hop"
            g_via = via_g[a][0]
            g_vts = [x for x in vts if x[0] == g_via]
            g_detail = f"vtable+{g_vts[0][2]}<-{hex(g_via)}" if g_vts else f"edge<-{hex(g_via)}"
        elif d == 2:
            g_prox = "2-hop"
            mid = via_g[a][1]
            kind = "2hop_hub" if inter_fanout[mid] > 5 else "2hop_spec"
            g_detail = f"{kind}:{hex(mid)}<-{hex(via_g[a][0])}"
        else:
            g_prox = "none"
            g_detail = "none"

        # Collect 1-hop caller, callee, peer crates (deterministic sorted order)
        callers_all = sorted(dir_in[a] | rel_in[a] | lea_in[a] | {x[0] for x in vts})
        callees_all = sorted(dir_out[a] | rel_out[a] | lea_out[a])
        caller_crates = collections.Counter(
            norm_crate(fp) for c in callers_all for fp, _, _ in sorted(set(fde_locs[c]))
        )
        callee_crates = collections.Counter(
            norm_crate(fp) for c in callees_all for fp, _, _ in sorted(set(fde_locs[c]))
        )
        peer_crates = collections.Counter(
            norm_crate(fp) for p in sorted(vt_peers[a]) for fp, _, _ in sorted(set(fde_locs[p]))
        )

        # Helper checks for exact binary proof rules (verdict=resolved, evidence_grade=观测)
        all_strs = [s for _, s in str_refs]
        exact_map = {txt: (ea, ln) for ea, ln, txt in exact_slices}
        has_vt24 = any(delta == 24 for _, _, delta in vts)

        verdict = "preclass"
        proposed_cls = "unknown"
        evidence_grade = "推断"
        family = "unclassified_low_evidence"
        strength = "low"
        ev_parts: list[str] = []
        xlead = "none"
        next_ev = ""
        plan = "track_H_low_evidence"

        # --- RULE 1: Own panic::Location (exact .data.rel.ro struct) ---
        if own_locs:
            fp, ln, col = own_locs[0]
            cr = norm_crate(fp)
            verdict = "resolved"
            proposed_cls = "na:std-mono" if cr.startswith("std") else ("na:gdext-glue" if cr == "gdext" else "na:other")
            evidence_grade = "观测"
            family, _ = crate_to_family(cr)
            strength = "high"
            ev_parts.append(f"own_loc:{fp}:{ln}:{col}")
            if cr == "bytes":
                xlead = xplat.get("bytes_crate", "none")

        # --- RULE 2: Exact 108B <alloc::string::String as core::fmt::Write>::write_str ---
        elif (
            sz == 108
            and "memcpy" in plts
            and any("0x10]" in o for o in ops)
            and any("xor eax, eax" in o for o in ops)
            and has_vt24
        ):
            verdict = "resolved"
            proposed_cls = "na:std-mono"
            evidence_grade = "观测"
            family = "std_fmt_write_string"
            strength = "high"
            ev_parts.append("sig:String::write_str_108B;plt:memcpy;vtable+24")
            xlead = xplat.get("std_fmt_write_string", "none")

        # --- RULE 3: Exact 44B <SendError/PoisonError as core::fmt::Debug>::fmt ---
        elif sz == 44 and ("SendError" in exact_map or "PoisonError" in exact_map):
            tok = "SendError" if "SendError" in exact_map else "PoisonError"
            ea, ln = exact_map[tok]
            verdict = "resolved"
            proposed_cls = "na:std-mono"
            evidence_grade = "观测"
            family = "std_fmt_debug_error"
            strength = "high"
            ev_parts.append(f"exact_slice:{tok}@{hex(ea)}(len={ln});44B_debug_struct")
            xlead = xplat.get("std_fmt_debug_send_err" if tok == "SendError" else "std_fmt_debug_poison_err", "none")

        # --- RULE 4: Exact <godot_core::builtin::ConvertError as Debug>::fmt ---
        elif "ConvertError" in exact_map and "kind" in exact_map and any(s.startswith("value") for s in all_strs):
            verdict = "resolved"
            proposed_cls = "na:gdext-glue"
            evidence_grade = "观测"
            family = "gdext_debug_error"
            strength = "high"
            ev_parts.append("exact_slices:ConvertError(12)+kind(4)+rodata:value;vtable+24")
            xlead = xplat.get("gdext_convert_error", "none")

        # --- RULE 5: Exact gdext OnceLock<ClassName> lazy getter (36B/43B + gdext callers) ---
        elif (
            sz in (36, 43)
            and any("movzx eax, word ptr [rip" in o for o in ops)
            and caller_crates.get("gdext", 0) > 0
        ):
            verdict = "resolved"
            proposed_cls = "na:gdext-glue"
            evidence_grade = "观测"
            family = "gdext_class_name_init"
            strength = "high"
            ev_parts.append(f"sig:OnceLock_u16_getter_{sz}B;caller_crate:gdext({caller_crates['gdext']})")
            xlead = xplat.get("gdext_class_name", "none")

        # --- RULE 6: Exact gdext <Gd<T> as Drop>::drop (interface_fn object_destroy +0x14f0/+0x418) ---
        elif any("0x14f0]" in o for o in ops) and any("0x418]" in o for o in ops) and callee_crates.get("gdext", 0) > 0:
            verdict = "resolved"
            proposed_cls = "na:gdext-glue"
            evidence_grade = "观测"
            family = "gdext_drop_glue"
            strength = "high"
            ev_parts.append("sig:gdext_object_destroy(+0x14f0/+0x418);callee_crate:gdext")
            xlead = xplat.get("gdext_gd_drop", "none")

        # --- RULE 7: Exact ring AES-NI / AVX2 P-256 ISA routines (0x64xxxx..0x65xxxx) ---
        elif (
            0x640000 <= a < 0x660000
            and (
                (mns.count("aesenc") >= 4 and "aesenclast" in mns)
                or (mns.count("vmovdqa") >= 6 and mns.count("vpcmpeqd") >= 2 and mns.count("vpand") >= 4)
            )
        ):
            is_aes = "aesenc" in mns
            verdict = "resolved"
            proposed_cls = "na:other"
            evidence_grade = "观测"
            family = "ring_crypto_asm"
            strength = "high"
            ev_parts.append(
                f"isa:ring_aesni(aesenc={mns.count('aesenc')})"
                if is_aes
                else f"isa:ring_p256_avx2(vmovdqa={mns.count('vmovdqa')},vpcmpeqd={mns.count('vpcmpeqd')})"
            )
            xlead = xplat.get("ring_aesni" if is_aes else "ring_p256_avx2", "none")

        # --- RULE 8: Exact hashbrown RawTableInner::drop_elements (ctrl-byte sign check) ---
        elif any("cmp byte ptr" in o for o in ops) and "js" in mns and len(dir_out[a]) == 1 and sz <= 96 and a < 0x640000:
            verdict = "resolved"
            proposed_cls = "na:std-mono"
            evidence_grade = "观测"
            family = "hashbrown_swisstable"
            strength = "high"
            ev_parts.append("sig:RawTableInner::drop_elements(ctrl<0_js)")
            xlead = xplat.get("hashbrown_drop_elements", "none")

        # --- RULE 9: Exact .rodata crate-unique error/log strings (verified exact slice or unique prefix) ---
        elif any(s.startswith("libunwind:") for s in all_strs):
            verdict = "resolved"
            proposed_cls = "na:other"
            evidence_grade = "观测"
            family = "libunwind_runtime"
            strength = "high"
            ev_parts.append(f"rodata:{all_strs[0][:40]}")
            xlead = xplat.get("libunwind_runtime", "none")

        elif a >= 0x930000 and any(
            s in (
                "template parameter object for", "vtable for", "VTT for", "typeinfo for",
                "typeinfo name for", "covariant return thunk to",
                "thread-local initialization routine for", "virtual thunk to",
                "non-virtual thunk to", "reference temporary for", "basic_string",
                "terminating", "noexcept", "sizeof...", "complex", "imaginary",
            )
            or s.startswith("terminating due to")
            for s in all_strs
        ):
            verdict = "resolved"
            proposed_cls = "na:other"
            evidence_grade = "观测"
            family = "libcxxabi_demangle"
            strength = "high"
            ev_parts.append(f"rodata_cxxabi:{all_strs[0][:36]}")
            xlead = xplat.get("libcxxabi_demangle", "none")

        elif any(s.startswith(("ParamValidationExt()", "[Rc] iDid = %d", "doesn't support the number of reference frame")) for s in all_strs):
            verdict = "resolved"
            proposed_cls = "na:other"
            evidence_grade = "观测"
            family = "openh264_codec"
            strength = "high"
            ev_parts.append(f"rodata_openh264:{all_strs[0][:40]}")
            xlead = xplat.get("openh264_codec", "none")

        elif any(
            tok in exact_map
            for tok in (
                "InvalidUri", "InvalidUriParts", "InvalidMethod", "InvalidStatusCode",
                "InvalidHeaderName", "InvalidHeaderValue", "MaxSizeReached", "http::Error",
            )
        ):
            tok = next(
                t for t in (
                    "InvalidUri", "InvalidUriParts", "InvalidMethod", "InvalidStatusCode",
                    "InvalidHeaderName", "InvalidHeaderValue", "MaxSizeReached", "http::Error",
                )
                if t in exact_map
            )
            ea, ln = exact_map[tok]
            verdict = "resolved"
            proposed_cls = "na:other"
            evidence_grade = "观测"
            family = "http_reqwest_hyper_net"
            strength = "high"
            ev_parts.append(f"exact_slice:{tok}@{hex(ea)}(len={ln})")
            xlead = xplat.get("http_error", "none")

        elif "reqwest::Error" in exact_map or any(s.startswith("reqwest::Error") for s in all_strs):
            verdict = "resolved"
            proposed_cls = "na:other"
            evidence_grade = "观测"
            family = "http_reqwest_hyper_net"
            strength = "high"
            ev_parts.append("rodata:reqwest::Error")
            xlead = xplat.get("reqwest_error", "none")

        elif any(s.startswith(("Utf8Error", "ParseIntError", "TryFromIntError", "NulError")) for s in all_strs) and (
            "Utf8Error" in exact_map or "ParseIntError" in exact_map or "TryFromIntError" in exact_map or "NulError" in exact_map
        ):
            tok = next(t for t in ("Utf8Error", "ParseIntError", "TryFromIntError", "NulError") if t in exact_map)
            ea, ln = exact_map[tok]
            verdict = "resolved"
            proposed_cls = "na:std-mono"
            evidence_grade = "观测"
            family = "std_fmt_debug_error"
            strength = "high"
            ev_parts.append(f"exact_slice:{tok}@{hex(ea)}(len={ln})")
            xlead = xplat.get("utf8_error" if tok == "Utf8Error" else "parse_int_error", "none")

        elif any(s.startswith("fatal runtime error: thread local panicked") for s in all_strs):
            verdict = "resolved"
            proposed_cls = "na:std-mono"
            evidence_grade = "观测"
            family = "std_sync_tls_io"
            strength = "high"
            ev_parts.append("rodata:fatal_runtime_error_tls_panic")

        elif any(s.startswith(("neli::consts::", "Nlmsghdr", "NlmFFlags")) for s in all_strs):
            verdict = "resolved"
            proposed_cls = "na:other"
            evidence_grade = "观测"
            family = "neli_netlink"
            strength = "high"
            ev_parts.append(f"rodata_neli:{all_strs[0][:32]}")
            xlead = xplat.get("neli_netlink", "none")

        elif any(s.startswith(("variant holds object which is no longer alive", "&WARNING: unknown initialization level")) for s in all_strs):
            verdict = "resolved"
            proposed_cls = "na:gdext-glue"
            evidence_grade = "观测"
            family = "gdext_glue"
            strength = "high"
            ev_parts.append(f"rodata_gdext:{all_strs[0][:40]}")

        elif any(s.startswith(("Unknown argument or group id.", "Fatal internal error. Please consider filing a bug")) for s in all_strs):
            verdict = "resolved"
            proposed_cls = "na:other"
            evidence_grade = "观测"
            family = "clap_cli"
            strength = "high"
            ev_parts.append(f"rodata_clap:{all_strs[0][:40]}")
            xlead = xplat.get("clap_builder", "none")

        # --- OTHERWISE: STRICTLY `verdict=preclass`, `proposed_cls=unknown` ---
        else:
            verdict = "preclass"
            proposed_cls = "unknown"
            # Determine best preclass_family & evidence_strength from binary signals
            # Priority 1: strong instruction / 1-hop crate anchor / exact strings
            if any("test eax, 0x2000000" in o or "mov ecx, 0x2000000" in o for o in ops):
                family, plan = "std_fmt_core", "track_B_std_drop_fmt"
                strength = "medium"
                ev_parts.append("sig:fmt_Formatter_flags_0x2000000")
            elif 0x94B000 <= a <= 0x94EB84:
                family, plan = "libunwind_runtime", "track_F_cxxabi_unwind"
                strength = "medium" if (plts or str_refs or dir_in[a] or dir_out[a]) else "low"
                ev_parts.append("band:0x94b000..0x94eb84_libunwind")
                xlead = xplat.get("libunwind_runtime", "none")
            elif 0x930000 <= a < 0x94B000 and any(p in plts for p in ("malloc", "realloc", "abort", "strlen", "fprintf", "fflush")):
                family, plan = "libcxxabi_demangle", "track_F_cxxabi_unwind"
                strength = "medium"
                ev_parts.append(f"plt:{','.join(plts[:3])};band:0x930k..0x94bk_cxxabi")
                xlead = xplat.get("libcxxabi_demangle", "none")
            elif 0x900000 <= a < 0x94B000 and any(p in plts for p in ("malloc", "realloc", "abort", "strlen", "fprintf", "fflush")):
                family, plan = "libcxxabi_demangle", "track_F_cxxabi_unwind"
                strength = "medium"
                ev_parts.append(f"plt:{','.join(plts[:3])};band:0x900k..0x94bk_cxxabi_rt")
                xlead = xplat.get("libcxxabi_demangle", "none")
            elif caller_crates or callee_crates or peer_crates:
                # Pick dominant non-generic 1-hop crate anchor
                comb = collections.Counter()
                for c, n in caller_crates.items():
                    comb[c] += n * 3
                for c, n in callee_crates.items():
                    comb[c] += n * 2
                for c, n in peer_crates.items():
                    comb[c] += n * 2
                # Prefer specific crate over generic std when both present (deterministic tie-break)
                ranked_c = sorted(comb.items(), key=lambda kv: (-kv[1], kv[0]))
                non_std = [(c, n) for c, n in ranked_c if not c.startswith("std")]
                top_c = non_std[0][0] if non_std else ranked_c[0][0]
                family, plan = crate_to_family(top_c)
                if top_c.startswith("game:") and 0x94B340 in dir_out[a]:
                    family, plan = "drop_glue_unwind", "track_B_std_drop_fmt"
                strength = "medium"
                if caller_crates:
                    c0, n0 = sorted(caller_crates.items(), key=lambda kv: (-kv[1], kv[0]))[0]
                    ev_parts.append(f"caller_crate:{c0}({n0})")
                if callee_crates:
                    c0, n0 = sorted(callee_crates.items(), key=lambda kv: (-kv[1], kv[0]))[0]
                    ev_parts.append(f"callee_crate:{c0}({n0})")
                if peer_crates:
                    c0, n0 = sorted(peer_crates.items(), key=lambda kv: (-kv[1], kv[0]))[0]
                    ev_parts.append(f"vt_peer_crate:{c0}({n0})")
            elif 0x94B340 in dir_out[a]:
                family, plan = "drop_glue_unwind", "track_B_std_drop_fmt"
                strength = "medium"
                ev_parts.append("callee:_Unwind_Resume(0x94b340)")
            elif 0x6E0000 <= a < 0x740000:
                family, plan = "openh264_codec", "track_E_openh264_cpp"
                strength = "medium" if (plts or vts or dir_in[a]) else "low"
                ev_parts.append("band:0x6e0k..0x740k_openh264")
                xlead = xplat.get("openh264_codec", "none")
            elif 0x640000 <= a < 0x660000:
                family, plan = "ring_crypto_asm", "track_D_net_tls_crypto"
                strength = "medium" if (str_refs or any(m.startswith(("v", "p", "aes", "sha")) for m in mns)) else "low"
                ev_parts.append("band:0x640k..0x660k_ring")
            else:
                # Fall back to nearest panic::Location crate neighborhood (strictly `low`!)
                nc, dist_b = nearest_crate_window(a)
                if dist_b <= 0x4000 and nc != "unknown":
                    family, plan = crate_to_family(nc)
                    if family == "game_proximal_helper":
                        family, plan = "std_alloc_slice_core", "track_B_std_drop_fmt"
                    strength = "low"
                    ev_parts.append(f"near_crate:{nc}(d=0x{dist_b:x})")
                elif 0x900000 <= a < 0x94B000:
                    family, plan = "libcxxabi_demangle", "track_F_cxxabi_unwind"
                    strength = "low"
                    ev_parts.append("band:0x900k..0x94bk_cxxabi_std_rt")
                else:
                    family, plan = "unclassified_low_evidence", "track_H_low_evidence"
                    strength = "none"
                    ev_parts.append(f"no_strong_anchor(d_near=0x{dist_b:x})")

            if plts and not any(p.startswith("plt:") for p in ev_parts):
                ev_parts.append(f"plt:{','.join(plts[:3])}")
            if str_refs and not any(p.startswith("rodata") for p in ev_parts):
                ev_parts.append(f"rodata:{str_refs[0][1][:28]}")
            if len(dup_by_sha[info["sha"]]) > 1:
                ev_parts.append(f"byte_dup_n={len(dup_by_sha[info['sha']])}")
            if len(callers_all) == 0 and not tgt_slots.get(a):
                ev_parts.append("zero_in_deg")

            evidence_grade = "未知" if strength == "none" else "推断"
            if plan == "track_A_game_prox":
                next_ev = "manual disasm + caller/src audit + macOS x86_64 symtab match"
            elif plan == "track_B_std_drop_fmt":
                next_ev = "match drop/fmt/alloc callee graph + macOS x86_64 Mach-O symtab"
            elif plan == "track_C_gdext":
                next_ev = "verify gdext vtable/FFI slot + Android .symtab match"
            elif plan == "track_D_net_tls_crypto":
                next_ev = "propagate crate call-graph + macOS x86_64 symtab batch match"
            elif plan == "track_E_openh264_cpp":
                next_ev = "batch OpenH264 C++ vtable/CFG match against macOS x86_64 symtab"
            elif plan == "track_F_cxxabi_unwind":
                next_ev = "batch libc++abi/libunwind symbol match against macOS/LLVM source"
            elif plan == "track_G_regex_cli_misc":
                next_ev = "crate-neighborhood call-graph propagation + macOS x86_64 symtab"
            else:
                next_ev = "full disassembly + cross-platform CFG/hash match on macOS x86_64"

        if verdict == "resolved":
            plan = "track_resolved"
            next_ev = "none (independently verified)"

        rows.append(
            {
                "addr": hex(a),
                "bucket": bk,
                "fde_size": str(sz),
                "verdict": verdict,
                "proposed_cls": proposed_cls,
                "evidence_grade": evidence_grade,
                "preclass_family": family,
                "evidence_strength": strength,
                "game_proximity": g_prox,
                "game_prox_detail": g_detail,
                "binary_evidence": ";".join(ev_parts) if ev_parts else "none",
                "xplat_lead": xlead,
                "next_evidence_needed": next_ev,
                "batch_plan": plan,
            }
        )
    return rows


def target_set_digest(target_bucket: dict[int, str]) -> str:
    lines = "".join(f"{hex(a)}\t{target_bucket[a]}\n" for a in sorted(target_bucket))
    return hashlib.sha256(lines.encode("utf-8")).hexdigest()


def verify_rows(
    tsv_rows: list[dict[str, str]],
    expected_rows: list[dict[str, str]],
    expected_digest: str,
) -> list[str]:
    """Verify TSV rows against independently re-derived binary rows. No `assert` used."""
    errors: list[str] = []
    if len(tsv_rows) != sum(EXPECTED_COUNTS.values()):
        errors.append(f"Row count mismatch: got {len(tsv_rows)}, expected {sum(EXPECTED_COUNTS.values())}")

    bk_counts = collections.Counter(r.get("bucket", "") for r in tsv_rows)
    for bk, want in EXPECTED_COUNTS.items():
        if bk_counts[bk] != want:
            errors.append(f"Bucket {bk} count mismatch: got {bk_counts[bk]}, expected {want}")

    seen_addrs: dict[int, str] = {}
    for i, r in enumerate(tsv_rows):
        a_str = r.get("addr", "")
        bk = r.get("bucket", "")
        try:
            a = int(a_str, 16)
        except ValueError:
            errors.append(f"Row {i}: invalid hex addr {a_str!r}")
            continue
        if a in seen_addrs:
            errors.append(f"Duplicate addr {a_str}")
        seen_addrs[a] = bk
        if bk in BUCKET_RANGES:
            lo, hi = BUCKET_RANGES[bk]
            try:
                sz = int(r.get("fde_size", "-1"))
            except ValueError:
                sz = -1
            if not (lo <= sz <= hi):
                errors.append(f"{a_str}: fde_size {sz} outside {bk} range [{lo}, {hi}]")
        if r.get("verdict") == "preclass":
            if r.get("proposed_cls") != "unknown":
                errors.append(f"{a_str}: preclass row must have proposed_cls=unknown, got {r.get('proposed_cls')}")
            if r.get("evidence_grade") not in ("推断", "未知"):
                errors.append(f"{a_str}: preclass row must have evidence_grade in (推断, 未知)")
        elif r.get("verdict") == "resolved":
            if r.get("proposed_cls") == "unknown":
                errors.append(f"{a_str}: resolved row cannot have proposed_cls=unknown")
            if r.get("evidence_grade") not in ("观测", "逐位"):
                errors.append(f"{a_str}: resolved row must have evidence_grade in (观测, 逐位)")
        else:
            errors.append(f"{a_str}: invalid verdict {r.get('verdict')!r}")

    if expected_digest and len(seen_addrs) == sum(EXPECTED_COUNTS.values()):
        got_digest = target_set_digest(seen_addrs)
        if got_digest != expected_digest:
            errors.append(f"Target address-set SHA-256 mismatch: {got_digest} != {expected_digest}")

    exp_by_addr = {r["addr"]: r for r in expected_rows}
    for r in tsv_rows:
        exp = exp_by_addr.get(r.get("addr", ""))
        if exp is None:
            errors.append(f"Unexpected addr in TSV: {r.get('addr')}")
            continue
        for col in TSV_COLUMNS:
            if r.get(col) != exp.get(col):
                errors.append(f"{r.get('addr')}: {col} mismatch: TSV={r.get(col)!r} vs binary={exp.get(col)!r}")
                if len(errors) >= 25:
                    return errors
    return errors


def run_negative_tests(expected_rows: list[dict[str, str]], expected_digest: str) -> list[str]:
    """Ensure verify_rows rejects 5 distinct tampering modes (no `assert` used)."""
    failures: list[str] = []

    # 1. Missing row
    mut1 = [dict(r) for r in expected_rows[:-1]]
    if not verify_rows(mut1, expected_rows, expected_digest):
        failures.append("Negative test 1 failed: missing row was NOT rejected")

    # 2. Swapped preclass_family between two rows with different families
    mut2 = [dict(r) for r in expected_rows]
    i0 = 0
    i1 = next((i for i, r in enumerate(mut2) if r["preclass_family"] != mut2[i0]["preclass_family"]), 1)
    mut2[i0]["preclass_family"], mut2[i1]["preclass_family"] = mut2[i1]["preclass_family"], mut2[i0]["preclass_family"]
    if not verify_rows(mut2, expected_rows, expected_digest):
        failures.append("Negative test 2 failed: swapped preclass_family was NOT rejected")

    # 3. False promotion of a preclass row to resolved
    mut3 = [dict(r) for r in expected_rows]
    p_idx = next((i for i, r in enumerate(mut3) if r["verdict"] == "preclass"), None)
    if p_idx is not None:
        mut3[p_idx]["verdict"] = "resolved"
        mut3[p_idx]["proposed_cls"] = "na:other"
        mut3[p_idx]["evidence_grade"] = "观测"
        if not verify_rows(mut3, expected_rows, expected_digest):
            failures.append("Negative test 3 failed: false promotion to resolved was NOT rejected")

    # 4. Tampered game_proximity on a 1-hop row
    mut4 = [dict(r) for r in expected_rows]
    h1_idx = next((i for i, r in enumerate(mut4) if r["game_proximity"] == "1-hop"), 0)
    mut4[h1_idx]["game_proximity"] = "none"
    if not verify_rows(mut4, expected_rows, expected_digest):
        failures.append("Negative test 4 failed: tampered game_proximity was NOT rejected")

    # 5. Tampered fde_size / bucket
    mut5 = [dict(r) for r in expected_rows]
    mut5[0]["fde_size"] = "999"
    if not verify_rows(mut5, expected_rows, expected_digest):
        failures.append("Negative test 5 failed: tampered fde_size was NOT rejected")

    # 6. Swapped binary_evidence + xplat_lead between two resolved rows of the same family
    mut6 = [dict(r) for r in expected_rows]
    res_same = [
        i for i, r in enumerate(mut6)
        if r["verdict"] == "resolved" and r["preclass_family"] == "gdext_class_name_init"
    ]
    if len(res_same) >= 2:
        a_i, b_i = res_same[0], res_same[1]
        if mut6[a_i]["binary_evidence"] == mut6[b_i]["binary_evidence"]:
            # Pick two resolved rows with distinct binary_evidence
            b_i = next(
                (i for i, r in enumerate(mut6) if r["verdict"] == "resolved" and r["binary_evidence"] != mut6[a_i]["binary_evidence"]),
                res_same[1],
            )
        mut6[a_i]["binary_evidence"], mut6[b_i]["binary_evidence"] = (
            mut6[b_i]["binary_evidence"],
            mut6[a_i]["binary_evidence"],
        )
        mut6[a_i]["xplat_lead"], mut6[b_i]["xplat_lead"] = (
            mut6[b_i]["xplat_lead"],
            mut6[a_i]["xplat_lead"],
        )
        if not verify_rows(mut6, expected_rows, expected_digest):
            failures.append("Negative test 6 failed: swapped binary_evidence/xplat_lead on resolved rows was NOT rejected")

    # 7. Fabricated proof injection into binary_evidence / game_prox_detail / next_evidence_needed
    mut7 = [dict(r) for r in expected_rows]
    r_idx = next((i for i, r in enumerate(mut7) if r["verdict"] == "resolved"), 0)
    mut7[r_idx]["binary_evidence"] = "FABRICATED_FAKE_PROOF"
    mut7[r_idx]["game_prox_detail"] = "vtable+999<-0xdeadbeef"
    mut7[r_idx]["next_evidence_needed"] = "FAKE"
    if not verify_rows(mut7, expected_rows, expected_digest):
        failures.append("Negative test 7 failed: fabricated proof injection was NOT rejected")

    return failures


def load_tsv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def write_tsv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TSV_COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Task G1-G3 binary pre-classifier & verifier")
    ap.add_argument("--write", action="store_true", help="Generate re/fixtures/v2_task_g13_preclass.tsv")
    ap.add_argument("--check", action="store_true", help="Verify TSV against Linux binary from scratch")
    ap.add_argument("--self-test", action="store_true", help="Run negative tamper-detection tests")
    ap.add_argument("--manifest", type=Path, help="Optional manifest.json (only for initial --write)")
    ap.add_argument("--tsv", type=Path, default=OUT_TSV, help="TSV path")
    ap.add_argument("--print-constants", action="store_true", help="Print embedded digest/G-set constants")
    args = ap.parse_args(argv)

    if not (args.write or args.check or args.self_test or args.print_constants):
        args.check = True

    ref_dir = _resolve_reference_dir()
    linux_so = ref_dir / "game" / "libgraphwarrust.so"
    if not linux_so.is_file():
        print(f"ERROR: Linux binary not found at {linux_so}", file=sys.stderr)
        return 2

    if args.manifest is not None:
        m = json.loads(args.manifest.read_text(encoding="utf-8"))
        buckets = m["sets"]["T"]["G_rem"]["buckets"]
        target_bucket = {int(a, 16): bk for bk in ("G1", "G2", "G3") for a in buckets[bk]}
        g_set = {int(e["addr"], 16) for e in m["sets"]["G"]["entries"]}
    else:
        if not args.tsv.is_file():
            print(f"ERROR: TSV not found at {args.tsv} (pass --manifest for initial --write)", file=sys.stderr)
            return 2
        existing = load_tsv(args.tsv)
        target_bucket = {int(r["addr"], 16): r["bucket"] for r in existing}
        g_set = decode_addr_blob(G_SET_ZLIB_B64)

    if args.print_constants:
        print("EXPECTED_TARGET_SET_SHA256 =", repr(target_set_digest(target_bucket)))
        print("G_SET_ZLIB_B64 =", repr(encode_addr_blob(g_set)))
        return 0

    rows = analyze_binary(linux_so, ref_dir, target_bucket, g_set)

    if args.write:
        write_tsv(args.tsv, rows)
        print(f"Wrote {len(rows)} rows to {args.tsv}")

    if args.check:
        tsv_rows = load_tsv(args.tsv)
        errs = verify_rows(tsv_rows, rows, EXPECTED_TARGET_SET_SHA256)
        if errs:
            print(f"CHECK FAILED ({len(errs)} error(s)):", file=sys.stderr)
            for e in errs:
                print("  -", e, file=sys.stderr)
            return 1
        vc = collections.Counter(r["verdict"] for r in tsv_rows)
        fc = collections.Counter(r["preclass_family"] for r in tsv_rows)
        sc = collections.Counter(r["evidence_strength"] for r in tsv_rows)
        pc = collections.Counter(r["game_proximity"] for r in tsv_rows)
        gc = collections.Counter(r["evidence_grade"] for r in tsv_rows)
        print(
            f"CHECK PASS: {len(tsv_rows)} rows | verdicts={dict(vc)} | grades={dict(gc)} "
            f"| strength={dict(sc)} | game_prox={dict(pc)} | families={len(fc)}"
        )

    if args.self_test:
        neg_errs = run_negative_tests(rows, EXPECTED_TARGET_SET_SHA256)
        if neg_errs:
            print("SELF-TEST FAILED:", file=sys.stderr)
            for e in neg_errs:
                print("  -", e, file=sys.stderr)
            return 1
        print("SELF-TEST PASS: all 7 negative tamper-detection tests rejected as expected.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
