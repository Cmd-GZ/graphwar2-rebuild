#!/usr/bin/env python3
"""Independent multi-platform binary verifier for Campaign v3 Task B1 (0x43c3c0).

Independently adjudicates Linux 2.0.60 FDE `0x43c3c0` (175 B, 55 insns) from all
five shipping 2.0.60 binaries (Linux x86-64 ELF, Windows x64 PE, Android arm64 ELF,
macOS x86_64 & arm64 Mach-O) without reading `global_triage.tsv`, prior campaign
TSVs, or `.agent-work/` files.

Proves:
  1. `0x43c3c0` is `core::ptr::drop_in_place<std::io::error::Error> [by-ref, CGU copy]`
     (`na:other` / `drop-glue`, `inner_certainty=unique`, `evidence_grade=观测`).
  2. Exact byte-by-byte and instruction-by-instruction parity with `#083` (`0x45f160`)
     and `#211` (`0x4da5d0`): 175/175 B, 55/55 insns, 160/175 identical raw bytes,
     15/15 differing bytes across 5 instructions all resolving to identical targets
     (GOT `0x9ba5a0 -> 0x528070 -> 0x8f3620 -> free` and `0x94b340` `_Unwind_Resume`),
     plus identical relative LSDA call-site tables.
  3. `#062` is `0x43d120` (`drop_in_place<Result<TcpStream, std::io::Error>>`, tail-jmp
     to `0x43c3c0` at `0x43d129`); `0x43be90` is mid-FDE inside unrelated `0x43be70..0x43bef0`.
  4. Closed reference set (14 total refs across 6 Linux FDEs: 12 direct calls in 5 FDEs,
     1 direct tail-jmp in `0x43d120`, 1 `dyn Debug` vtable `0x955a38` referenced by
     `lea` at `0x438adb` in `0x438880`): 14/14 sites drop/format `std::io::error::Error`
     with ZERO game-type or ICF collisions.
  5. Exact 5-platform CGU copy counts of `drop_in_place<std::io::error::Error>` vs
     `drop_in_place<std::io::error::Repr>` (0 on every platform).

Usage:
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python re/tools/v3_task_b1_43c3c0.py --write
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python re/tools/v3_task_b1_43c3c0.py --check
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python -O re/tools/v3_task_b1_43c3c0.py --check
"""
from __future__ import annotations

import argparse
import ast
import bisect
import collections
import csv
import hashlib
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

SCRIPT_DIR = Path(__file__).resolve().parent
RE_DIR = SCRIPT_DIR.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures" / "v3_task_b1_43c3c0.tsv"

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
TARGET_ADDR = 0x43C3C0
TARGET_SIZE = 0xAF
TARGET_INSNS = 55
TARGET_SHA256_16 = "3efeda95c81151a1"

TWIN_083 = 0x45F160
TWIN_211 = 0x4DA5D0
BYVAL_008 = 0x3B8A90
RESULT_062 = 0x43D120
DECOY_43BE90 = 0x43BE90

VTABLE_DEBUG_IOERR = 0x955A38
GOT_DEALLOC = 0x9BA5A0
FN_DEALLOC = 0x528070
FN_DEALLOC_INNER = 0x8F3620
FN_UNWIND_RESUME = 0x94B340
FN_DEBUG_FMT_THUNK = 0x90B800
FN_DEBUG_FMT_IMPL = 0x90D5E0
GOT_CLOSE = 0x9BA980
POS_CTRL_SLOT = 0x9BAC98
POS_CTRL_TARGET = 0x3C2530

EXPECTED_DIFF_INSNS = (
    (32, 0x55, "call", "got", GOT_DEALLOC, FN_DEALLOC),
    (41, 0x73, "jmp", "got", GOT_DEALLOC, FN_DEALLOC),
    (48, 0x8E, "call", "got", GOT_DEALLOC, FN_DEALLOC),
    (52, 0xA1, "call", "got", GOT_DEALLOC, FN_DEALLOC),
    (54, 0xAA, "call", "ext", FN_UNWIND_RESUME, FN_UNWIND_RESUME),
)

EXPECTED_LSDA_REL = (
    (0x3E, 0x43, 0x79, 0),
    (0x43, 0xAF, None, 0),
)

EXPECTED_DIRECT_CALLS: dict[int, list[int]] = {
    0x4363E0: [0x436589, 0x4365CF, 0x436648],
    0x437CE0: [0x437F12, 0x438025],
    0x438220: [0x438460, 0x438581, 0x4386F7, 0x438706],
    0x438880: [0x438A3E, 0x438C55],
    0x43CF50: [0x43D0BB],
}
EXPECTED_DIRECT_JMPS: dict[int, list[int]] = {
    0x43D120: [0x43D129],
}
EXPECTED_REL_SLOTS = (VTABLE_DEBUG_IOERR,)
EXPECTED_VTABLE_LEAS: dict[int, list[int]] = {
    0x438880: [0x438ADB],
}

EXPECTED_LINUX_BYREF_CRATE = (
    0x3E6430, 0x43C3C0, 0x45F160, 0x47D580,
    0x4DA5D0, 0x509340, 0x549CB0, 0x5908B0,
    0x669AF0, 0x6813F0, 0x686680, 0x68F010,
    0x691A60, 0x6D5530, 0x6DDCF0, 0x8A8CF0,
)
EXPECTED_LINUX_BYREF_STD = (0x8E6250,)
EXPECTED_LINUX_BYVAL_COUNT = 29
EXPECTED_LINUX_NICHE_COUNT = 6

EXPECTED_COUNTS = {
    "linux_x86_64": {"total": 46, "by_ref": 17, "by_val": 29, "repr": 0},
    "windows_x64": {"total": 59, "by_ref": 15, "by_val": 44, "repr": 0},
    "android_arm64": {"total": 38, "by_ref": 16, "by_val": 22, "repr": 0},
    "macos_x86_64": {"total": 34, "by_ref": 16, "by_val": 18, "repr": 0},
    "macos_arm64": {"total": 34, "by_ref": 16, "by_val": 18, "repr": 0},
}

HEADER = [
    "task_id",
    "addr",
    "fde_start",
    "fde_end",
    "fde_size",
    "insn_count",
    "fde_sha256_16",
    "verdict",
    "proposed_cls",
    "proposed_sub",
    "inner_certainty",
    "concrete_symbol",
    "twin_parity",
    "linux_callers_and_slots",
    "cross_platform_cgu_counts",
    "evidence_grade",
    "evidence_detail",
]

VALID_CLASSES = frozenset({"implemented", "real-missing", "na:std-mono", "na:gdext-glue", "na:other", "unknown"})
VALID_INNER = frozenset({"unique", "closed-icf", "partial", "unknown"})
VALID_GRADES = frozenset({"逐位", "观测", "推断", "未知"})


class VerificationError(RuntimeError):
    """Explicit verification failure (immune to python -O)."""


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise VerificationError(msg)


def find_reference_dir() -> Path:
    cands: list[Path] = []
    if os.environ.get("GW2_REFERENCE"):
        cands.append(Path(os.environ["GW2_REFERENCE"]))
    cands.append(REPO_ROOT / ".reference")
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if common:
            c = Path(common) if os.path.isabs(common) else (REPO_ROOT / common)
            cands.append(c.resolve().parent / ".reference")
    except (OSError, subprocess.CalledProcessError):
        pass
    for cand in cands:
        if (cand / "game" / "libgraphwarrust.so").is_file():
            return cand
    raise VerificationError("cannot locate .reference/game/libgraphwarrust.so")


# ----------------------------------------------------------------------------- Linux ELF
class LinuxElf:
    """Self-contained ELF64 x86-64 reader for Linux 2.0.60 libgraphwarrust.so."""

    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        sha = hashlib.sha256(self.data).hexdigest()
        check(sha == LINUX_SO_SHA256, f"Linux ELF sha256 mismatch: {sha}")

        e_shoff = struct.unpack_from("<Q", self.data, 0x28)[0]
        e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", self.data, 0x3A)
        raw_secs = [
            struct.unpack_from("<IIQQQQIIQQ", self.data, e_shoff + i * e_shentsize)
            for i in range(e_shnum)
        ]
        shstr_off = raw_secs[e_shstrndx][4]
        self.secs_list = []
        self.secs: dict[str, dict] = {}
        for r in raw_secs:
            end = self.data.index(0, shstr_off + r[0])
            name = self.data[shstr_off + r[0] : end].decode("ascii", "replace")
            info = {"name": name, "type": r[1], "addr": r[3], "offset": r[4], "size": r[5]}
            self.secs_list.append(info)
            self.secs[name] = info

        self.rel: dict[int, int] = {}
        self.sym_rel: dict[int, str] = {}
        dynsym = self.secs[".dynsym"]
        dynstr = self.secs[".dynstr"]
        for rname in (".rela.dyn", ".rela.plt"):
            rs = self.secs.get(rname)
            if not rs:
                continue
            for off in range(rs["offset"], rs["offset"] + rs["size"], 24):
                r_off, r_info, r_add = struct.unpack_from("<QQq", self.data, off)
                rtype = r_info & 0xFFFFFFFF
                rsym = r_info >> 32
                if rtype == 8:  # R_X86_64_RELATIVE
                    self.rel[r_off] = r_add
                elif rtype in (6, 7) and rsym:
                    st_name = struct.unpack_from("<I", self.data, dynsym["offset"] + rsym * 24)[0]
                    end = self.data.index(0, dynstr["offset"] + st_name)
                    self.sym_rel[r_off] = self.data[dynstr["offset"] + st_name : end].decode("ascii", "replace")

        self.fdes, self.lsdas = self._parse_eh_frame_and_lsdas()
        self.fde_lo = [lo for lo, _ in self.fdes]
        self.fde_map = {lo: hi for lo, hi in self.fdes}

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True
        self._scan_cache = None

    def rd(self, va: int, n: int) -> bytes:
        for s in self.secs_list:
            if s["size"] and s["type"] != 8 and s["addr"] <= va < s["addr"] + s["size"]:
                off = s["offset"] + (va - s["addr"])
                return self.data[off : off + n]
        raise VerificationError(f"unmapped VA {va:#x}")

    def u64(self, va: int) -> int:
        return struct.unpack("<Q", self.rd(va, 8))[0]

    def sec_of(self, va: int) -> str:
        for s in self.secs_list:
            if s["size"] and s["addr"] <= va < s["addr"] + s["size"]:
                return s["name"]
        return "?"

    def file_off_sec(self, off: int) -> str:
        for s in self.secs_list:
            if s["size"] and s["type"] != 8 and s["offset"] <= off < s["offset"] + s["size"]:
                return s["name"]
        return "?"

    def _parse_eh_frame_and_lsdas(self):
        eh = self.secs[".eh_frame"]
        buf = self.data[eh["offset"] : eh["offset"] + eh["size"]]
        base = eh["addr"]
        efmt = {2: ("<H", 2), 3: ("<I", 4), 4: ("<Q", 8), 10: ("<h", 2), 11: ("<i", 4), 12: ("<q", 8)}

        def r_leb(b: bytes, i: int, signed: bool = False) -> tuple[int, int]:
            v = sh = 0
            while True:
                x = b[i]
                i += 1
                v |= (x & 0x7F) << sh
                sh += 7
                if not (x & 0x80):
                    return (v - (1 << sh) if signed and (x & 0x40) else v), i

        def r_enc(b: bytes, i: int, enc: int, pc_va: int) -> tuple[int | None, int]:
            if enc == 0xFF:
                return None, i
            fmt, app, sva = enc & 0x0F, enc & 0x70, pc_va + i
            if fmt in (1, 9):
                val, i = r_leb(b, i, fmt == 9)
            elif fmt in efmt:
                st, sz = efmt[fmt]
                val, i = struct.unpack_from(st, b, i)[0], i + sz
            else:
                raise VerificationError(f"unsupported DWARF encoding {enc:#x}")
            if val == 0 and (enc & 0x80 or app == 0x10):
                return 0, i
            if app == 0x10:
                val += sva
            if enc & 0x80 and val:
                val = self.u64(val) or self.rel.get(val, val)
            return val, i

        pos = 0
        cies: dict[int, tuple[int, int]] = {}
        fdes: list[tuple[int, int]] = []
        fde_lsda_va: dict[int, int] = {}
        while pos + 4 <= len(buf):
            ln = struct.unpack_from("<I", buf, pos)[0]
            if ln == 0:
                break
            rs, re_ = pos + 4, pos + 4 + ln
            cid = struct.unpack_from("<I", buf, rs)[0]
            if cid == 0:
                ver = buf[rs + 4]
                ae = buf.index(0, rs + 5)
                aug = buf[rs + 5 : ae].decode("ascii")
                i = ae + 1
                _, i = r_leb(buf, i)
                _, i = r_leb(buf, i, True)
                i = (i + 1) if ver == 1 else r_leb(buf, i)[1]
                fde_enc, lsda_enc = 0, 0xFF
                if aug.startswith("z"):
                    alen, i = r_leb(buf, i)
                    aend = i + alen
                    for ch in aug[1:]:
                        if ch == "L":
                            lsda_enc, i = buf[i], i + 1
                        elif ch == "R":
                            fde_enc, i = buf[i], i + 1
                        elif ch == "P":
                            penc = buf[i]
                            _, i = r_enc(buf, i + 1, penc, base)
                        elif ch == "S":
                            pass
                        else:
                            raise VerificationError(f"unknown CIE aug char {ch!r}")
                    i = aend
                cies[pos] = (fde_enc, lsda_enc)
            else:
                cie_pos = rs - cid
                fde_enc, lsda_enc = cies[cie_pos]
                i = rs + 4
                lo, i = r_enc(buf, i, fde_enc, base)
                sz, i = r_enc(buf, i, fde_enc & 0x0F, base)
                check(lo is not None and sz is not None, "invalid FDE range")
                if sz > 0:
                    fdes.append((lo, lo + sz))
                if lsda_enc != 0xFF:
                    alen, i = r_leb(buf, i)
                    if alen > 0:
                        lva, _ = r_enc(buf, i, lsda_enc, base)
                        if lva:
                            fde_lsda_va[lo] = lva
            pos = re_

        lsdas: dict[int, list[tuple[int, int, int | None, int]]] = {}
        for fn, lva in fde_lsda_va.items():
            lb = self.rd(lva, 4096)
            lp_enc = lb[0]
            i = 1
            lp_base = fn
            if lp_enc != 0xFF:
                lp_base, i = r_enc(lb, i, lp_enc, lva)
            tt_enc = lb[i]
            i += 1
            if tt_enc != 0xFF:
                _, i = r_leb(lb, i)
            cs_enc = lb[i]
            i += 1
            cs_len, i = r_leb(lb, i)
            cs_end = i + cs_len
            entries = []
            while i < cs_end:
                st, i = r_enc(lb, i, cs_enc & 0x0F, lva)
                cln, i = r_enc(lb, i, cs_enc & 0x0F, lva)
                lp, i = r_enc(lb, i, cs_enc & 0x0F, lva)
                act, i = r_leb(lb, i)
                entries.append((fn + st, fn + st + cln, (lp_base + lp) if lp else None, act))
            lsdas[fn] = entries

        fdes.sort()
        return fdes, lsdas

    def fde_of(self, va: int) -> tuple[int, int]:
        i = bisect.bisect_right(self.fde_lo, va) - 1
        check(i >= 0, f"no FDE containing {va:#x}")
        lo, hi = self.fdes[i]
        check(lo <= va < hi, f"{va:#x} outside FDE [{lo:#x}, {hi:#x})")
        return lo, hi

    def fde_bytes(self, va: int) -> tuple[int, bytes, str]:
        lo, hi = self.fde_of(va)
        check(lo == va, f"{va:#x} is not an FDE start (parent FDE {lo:#x}..{hi:#x})")
        raw = self.rd(lo, hi - lo)
        return hi - lo, raw, hashlib.sha256(raw).hexdigest()[:16]

    def disasm_fde(self, va: int):
        lo, hi = self.fde_of(va)
        return list(self.md.disasm(self.rd(lo, hi - lo), lo))

    def rip_target(self, ins) -> int | None:
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                return ins.address + ins.size + op.mem.disp
        return None

    def location_at(self, va: int) -> tuple[str, int, int] | None:
        if va not in self.rel:
            return None
        ptr = self.rel[va]
        try:
            ln, line, col = struct.unpack("<QII", self.rd(va + 8, 16))
            if not (3 < ln < 300 and 1 <= line < 400000 and 1 <= col < 4096):
                return None
            raw = self.rd(ptr, ln)
            if len(raw) != ln or not all(0x20 <= b < 0x7F for b in raw):
                return None
            txt = raw.decode("ascii")
            if ".rs" in txt:
                return txt, line, col
        except VerificationError:
            return None
        return None

    def fn_locations(self, va: int) -> list[tuple[str, int, int]]:
        locs = set()
        for ins in self.disasm_fde(va):
            t = self.rip_target(ins)
            if t is not None:
                lc = self.location_at(t)
                if lc:
                    locs.add(lc)
        return sorted(locs)

    def scan_text(self):
        if self._scan_cache is not None:
            return self._scan_cache
        text = self.secs[".text"]
        t_addr = text["addr"]
        t_bytes = self.data[text["offset"] : text["offset"] + text["size"]]
        calls: dict[int, list[int]] = collections.defaultdict(list)
        jmps: dict[int, list[int]] = collections.defaultdict(list)
        rip_refs: dict[int, list[tuple[int, str]]] = collections.defaultdict(list)

        md_lite = Cs(CS_ARCH_X86, CS_MODE_64)
        md_lite.skipdata = True
        rip_re = re.compile(r"\[rip ([+-]) 0x([0-9a-f]+)\]")
        for ad, sz, mnem, op in md_lite.disasm_lite(t_bytes, t_addr):
            if op.startswith("0x"):
                if mnem == "call":
                    calls[int(op, 16)].append(ad)
                elif mnem.startswith("j"):
                    jmps[int(op, 16)].append(ad)
            if "[rip " in op:
                m = rip_re.search(op)
                if m:
                    disp = int(m.group(2), 16)
                    if m.group(1) == "-":
                        disp = -disp
                    rip_refs[ad + sz + disp].append((ad, mnem))
        self._scan_cache = (calls, jmps, rip_refs)
        return self._scan_cache

    def raw_u64_hits(self, target: int) -> list[tuple[int, str]]:
        pat = struct.pack("<Q", target)
        hits = []
        pos = 0
        while True:
            idx = self.data.find(pat, pos)
            if idx == -1:
                break
            hits.append((idx, self.file_off_sec(idx)))
            pos = idx + 1
        return hits

    def canon_sig(self, lo: int, hi: int) -> tuple:
        sig = []
        for ins in self.md.disasm(self.rd(lo, hi - lo), lo):
            t = self.rip_target(ins)
            if t is not None:
                sig.append((ins.mnemonic, "RIP", self.rel.get(t), self.sym_rel.get(t)))
            elif (ins.mnemonic in ("call", "jmp") or ins.mnemonic.startswith("j")) and ins.operands and ins.operands[0].type == X86_OP_IMM:
                imm = ins.operands[0].imm
                if lo <= imm < hi:
                    sig.append((ins.mnemonic, "INTRA", imm - lo))
                else:
                    sig.append((ins.mnemonic, "EXT", imm))
            else:
                sig.append((ins.mnemonic, ins.op_str))
        return tuple(sig)


# ----------------------------------------------------------------------------- Cross-platform readers
def parse_macho_io_error_drops(path: Path, is_arm64: bool) -> dict:
    """Fast self-contained Mach-O 64-bit LC_SYMTAB + LC_SEGMENT_64 reader."""
    data = path.read_bytes()
    magic = struct.unpack_from("<I", data, 0)[0]
    check(magic == 0xFEEDFACF, f"expected 64-bit Mach-O magic in {path.name}, got {magic:#x}")
    ncmds = struct.unpack_from("<I", data, 16)[0]
    pos = 32
    segs = []
    symoff = nsyms = stroff = strsize = 0
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, pos)
        if cmd == 0x19:  # LC_SEGMENT_64
            vmaddr, _vmsize, fileoff, filesize = struct.unpack_from("<QQQQ", data, pos + 24)
            if filesize > 0:
                segs.append((vmaddr, vmaddr + filesize, fileoff))
        elif cmd == 0x2:  # LC_SYMTAB
            symoff, nsyms, stroff, strsize = struct.unpack_from("<IIII", data, pos + 8)
        pos += cmdsize

    def rd(va: int, n: int) -> bytes:
        for lo, hi, off in segs:
            if lo <= va < hi:
                return data[off + (va - lo) : off + (va - lo) + n]
        raise VerificationError(f"Mach-O unmapped VA {va:#x}")

    strtab = data[stroff : stroff + strsize]
    cands: list[tuple[int, str]] = []
    for i in range(nsyms):
        n_strx, n_type, _n_sect, _n_desc, n_value = struct.unpack_from("<IBBHQ", data, symoff + i * 16)
        if n_value == 0 or (n_type & 0xE0) != 0:
            continue
        end = strtab.find(0, n_strx)
        if end == -1:
            continue
        raw = strtab[n_strx:end]
        if (b"Error" not in raw and b"Repr" not in raw) or b"drop" not in raw:
            continue
        name = raw.decode("ascii", "replace")
        if name.startswith("__R") or name.startswith("__Z"):
            name = name[1:]
        cands.append((n_value, name))

    check(len(cands) > 0, f"{path.name}: no drop/Error candidates in LC_SYMTAB")
    dem_out = subprocess.check_output(
        ["c++filt"],
        input="\n".join(name for _, name in cands) + "\n",
        text=True,
    ).splitlines()
    check(len(dem_out) == len(cands), f"{path.name}: c++filt line count mismatch")

    err_addrs = set()
    repr_addrs = set()
    tcp_res = []
    for (n_value, raw_name), dem in zip(cands, dem_out):
        if raw_name.startswith("_R"):
            check(not dem.startswith("_R"), f"{path.name}: c++filt failed to demangle Rust v0 symbol {raw_name}")
        # Strip Rust v0 disambiguator hashes `[...]`
        clean = re.sub(r"\[[0-9a-f]+\]", "", dem)
        if re.search(r"(drop_in_place|drop_glue::)<(std|core)::io::error::Error>$", clean):
            err_addrs.add(n_value)
        elif re.search(r"(drop_in_place|drop_glue::)<(std|core)::io::error::Repr>$", clean):
            repr_addrs.add(n_value)
        elif re.search(r"(drop_in_place|drop_glue::)<core::result::Result<std::net::tcp::TcpStream,\s*(std|core)::io::error::Error>>$", clean):
            tcp_res.append((n_value, clean))

    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if is_arm64 else Cs(CS_ARCH_X86, CS_MODE_64)
    by_ref = by_val = other = 0
    for a in sorted(err_addrs):
        insns = list(md.disasm(rd(a, 0x24), a))
        head = " ; ".join(f"{ins.mnemonic} {ins.op_str}" for ins in insns[:10])
        if is_arm64:
            if "[x0]" in head:
                by_ref += 1
            elif "and" in head and "#3" in head:
                by_val += 1
            else:
                other += 1
        else:
            if "qword ptr [rdi]" in head:
                by_ref += 1
            elif "and" in head and ", 3" in head:
                by_val += 1
            else:
                other += 1
    check(other == 0, f"{path.name}: unexpected io::Error drop shape count={other}")

    # Verify Result<TcpStream, io::Error> body decodes 2-bit tag
    check(len(tcp_res) == 1, f"{path.name}: expected 1 Result<TcpStream, io::Error>, got {len(tcp_res)}")
    tr_addr = tcp_res[0][0]
    tr_insns = list(md.disasm(rd(tr_addr, 0x48), tr_addr))
    tr_text = " ; ".join(f"{ins.mnemonic} {ins.op_str}" for ins in tr_insns)
    if is_arm64:
        check("and x9, x8, #3" in tr_text and "sub x8, x8, #1" in tr_text, f"{path.name}: unexpected arm64 Result<TcpStream, io::Error> body")
    else:
        check("and ecx, 3" in tr_text and "dec rax" in tr_text, f"{path.name}: unexpected x86_64 Result<TcpStream, io::Error> body")

    return {
        "total": len(err_addrs),
        "by_ref": by_ref,
        "by_val": by_val,
        "repr": len(repr_addrs),
        "tcp_res": sorted(tcp_res),
    }


def parse_android_io_error_drops(path: Path) -> dict:
    data = path.read_bytes()
    e_phoff = struct.unpack_from("<Q", data, 32)[0]
    e_phent, e_phnum = struct.unpack_from("<HH", data, 54)
    segs = []
    for i in range(e_phnum):
        p_type, _, p_off, p_va, _, p_filesz, _, _ = struct.unpack_from("<IIQQQQQQ", data, e_phoff + i * e_phent)
        if p_type == 1:
            segs.append((p_va, p_va + p_filesz, p_off))

    def rd(va: int, n: int) -> bytes:
        for lo, hi, off in segs:
            if lo <= va < hi:
                return data[off + (va - lo) : off + (va - lo) + n]
        raise VerificationError(f"Android unmapped VA {va:#x}")

    out = subprocess.check_output(["nm", "-nC", str(path)], text=True, errors="ignore")
    syms: dict[int, list[str]] = collections.defaultdict(list)
    err_addrs = set()
    repr_addrs = set()
    tcp_res = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and len(parts[1]) == 1 and parts[2] not in ("$x", "$d"):
            try:
                va = int(parts[0], 16)
            except ValueError:
                continue
            s = parts[2]
            syms[va].append(s)
            if s == "core::ptr::drop_in_place<std::io::error::Error>":
                err_addrs.add(va)
            elif s == "core::ptr::drop_in_place<std::io::error::Repr>":
                repr_addrs.add(va)
            elif s == "core::ptr::drop_in_place<core::result::Result<std::net::tcp::TcpStream,std::io::error::Error>>":
                tcp_res.append((va, s))

    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    by_ref = by_val = other = 0
    for a in sorted(err_addrs):
        insns = list(md.disasm(rd(a, 0x24), a))
        head = " ; ".join(f"{ins.mnemonic} {ins.op_str}" for ins in insns[:9])
        if "[x0]" in head:
            by_ref += 1
        elif "and" in head and "#3" in head:
            by_val += 1
        else:
            other += 1
    check(other == 0, f"Android: unexpected io::Error drop shape count={other}")

    # Verify Result<TcpStream, io::Error> at 0x4941fc tail-branches to 0x4932d4 (drop_in_place<std::io::error::Error>)
    check(len(tcp_res) == 1 and tcp_res[0][0] == 0x4941FC, f"Android Result<TcpStream, io::Error> mismatch: {tcp_res}")
    tr_insns = list(md.disasm(rd(0x4941FC, 0x18), 0x4941FC))
    branch_targets = [int(ins.op_str[1:], 16) for ins in tr_insns if ins.mnemonic == "b" and ins.op_str.startswith("#0x")]
    check(0x4932D4 in branch_targets, f"Android 0x4941fc does not branch to 0x4932d4: {branch_targets}")
    check("core::ptr::drop_in_place<std::io::error::Error>" in syms[0x4932D4], "Android 0x4932d4 symbol mismatch")

    return {
        "total": len(err_addrs),
        "by_ref": by_ref,
        "by_val": by_val,
        "repr": len(repr_addrs),
        "tcp_res_target": (0x4941FC, 0x4932D4),
    }


def parse_windows_io_error_drops(path: Path) -> dict:
    data = path.read_bytes()
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    n_sec = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_sz = struct.unpack_from("<H", data, pe_off + 20)[0]
    img_base = struct.unpack_from("<Q", data, pe_off + 24 + 24)[0]
    sec_off = pe_off + 24 + opt_sz
    secs = []
    for i in range(n_sec):
        o = sec_off + i * 40
        vsz, rva, rsz, raw = struct.unpack_from("<IIII", data, o + 8)
        secs.append((img_base + rva, img_base + rva + max(vsz, rsz), raw))

    def rd(va: int, n: int) -> bytes:
        for lo, hi, raw in secs:
            if lo <= va < hi:
                return data[raw + (va - lo) : raw + (va - lo) + n]
        raise VerificationError(f"Windows PE unmapped VA {va:#x}")

    out = subprocess.check_output(["nm", "-nC", str(path)], text=True, errors="ignore")
    syms: dict[int, list[str]] = collections.defaultdict(list)
    err_addrs = set()
    repr_addrs = set()
    tcp_res = []
    set_gdext_hook = None
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and len(parts[1]) == 1:
            try:
                va = int(parts[0], 16)
            except ValueError:
                continue
            s = parts[2]
            syms[va].append(s)
            if s == "core::ptr::drop_in_place<std::io::error::Error>":
                err_addrs.add(va)
            elif s == "core::ptr::drop_in_place<std::io::error::Repr>":
                repr_addrs.add(va)
            elif s == "core::ptr::drop_in_place<core::result::Result<std::net::tcp::TcpStream,std::io::error::Error>>":
                tcp_res.append(va)
            elif s == "godot_core::private::set_gdext_hook::{{closure}}":
                set_gdext_hook = va

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    by_ref = by_val = other = 0
    for a in sorted(err_addrs):
        insns = list(md.disasm(rd(a, 0x24), a))
        head = " ; ".join(f"{ins.mnemonic} {ins.op_str}" for ins in insns[:12])
        if "qword ptr [rcx]" in head:
            by_ref += 1
        elif "and ecx, 3" in head or "and eax, 3" in head:
            by_val += 1
        else:
            other += 1
    check(other == 0, f"Windows: unexpected io::Error drop shape count={other}")

    # Verify both Windows Result<TcpStream, io::Error> drops jump directly to drop_in_place<std::io::error::Error>
    check(sorted(tcp_res) == [0x1800EBB00, 0x180188EB0], f"Windows Result<TcpStream, io::Error> mismatch: {tcp_res}")
    pairs = []
    for wa, expected_tgt in ((0x1800EBB00, 0x1800EAC80), (0x180188EB0, 0x180188280)):
        insns = list(md.disasm(rd(wa, 0x18), wa))
        tgts = [int(ins.op_str, 16) for ins in insns if ins.mnemonic in ("jne", "jmp") and ins.op_str.startswith("0x")]
        check(expected_tgt in tgts, f"Windows {wa:#x} missing branch to {expected_tgt:#x}")
        check("core::ptr::drop_in_place<std::io::error::Error>" in syms[expected_tgt], f"Windows {expected_tgt:#x} not io::Error drop")
        pairs.append((wa, expected_tgt))

    # Verify set_gdext_hook::{{closure}} calls Stdout::flush, Stderr::flush, and 3x drop_in_place<std::io::error::Error>
    check(set_gdext_hook == 0x1800BD230, f"Windows set_gdext_hook mismatch: {set_gdext_hook}")
    hook_calls = [
        syms.get(int(ins.op_str, 16), [])
        for ins in md.disasm(rd(set_gdext_hook, 0x2A0), set_gdext_hook)
        if ins.mnemonic == "call" and ins.op_str.startswith("0x")
    ]
    flat_calls = [c for grp in hook_calls for c in grp]
    check("<std::io::stdio::Stdout as std::io::Write>::flush" in flat_calls, "Windows set_gdext_hook missing Stdout::flush")
    check("<std::io::stdio::Stderr as std::io::Write>::flush" in flat_calls, "Windows set_gdext_hook missing Stderr::flush")
    check(flat_calls.count("core::ptr::drop_in_place<std::io::error::Error>") == 3, "Windows set_gdext_hook io::Error drop count != 3")

    return {
        "total": len(err_addrs),
        "by_ref": by_ref,
        "by_val": by_val,
        "repr": len(repr_addrs),
        "tcp_res_pairs": pairs,
    }


# ----------------------------------------------------------------------------- Core Linux proofs
def verify_byte_and_insn_parity(elf: LinuxElf, target: int, twin: int, expected_diffs: tuple) -> dict:
    sz1, raw1, sha1 = elf.fde_bytes(target)
    sz2, raw2, sha2 = elf.fde_bytes(twin)
    check(sz1 == sz2 == TARGET_SIZE, f"size mismatch {target:#x}({sz1}) vs {twin:#x}({sz2})")
    ins1 = elf.disasm_fde(target)
    ins2 = elf.disasm_fde(twin)
    check(len(ins1) == len(ins2) == TARGET_INSNS, f"insn count mismatch {target:#x}({len(ins1)}) vs {twin:#x}({len(ins2)})")

    diff_byte_offsets = [i for i, (b1, b2) in enumerate(zip(raw1, raw2)) if b1 != b2]
    check(len(diff_byte_offsets) == 15, f"expected 15 differing bytes between {target:#x} and {twin:#x}, got {len(diff_byte_offsets)}")

    diff_insns = []
    for idx, (i1, i2) in enumerate(zip(ins1, ins2)):
        off1 = i1.address - target
        off2 = i2.address - twin
        check(off1 == off2 and i1.size == i2.size and i1.mnemonic == i2.mnemonic,
              f"instruction structure mismatch at [{idx}] +{off1:#x} vs +{off2:#x}")
        if i1.bytes != i2.bytes:
            t1 = elf.rip_target(i1)
            t2 = elf.rip_target(i2)
            if t1 is not None or t2 is not None:
                check(t1 == t2 and t1 is not None, f"[{idx}] +{off1:#x} RIP target mismatch: {t1} vs {t2}")
                r1 = elf.rel.get(t1)
                r2 = elf.rel.get(t2)
                check(r1 == r2 and r1 is not None, f"[{idx}] +{off1:#x} rel target mismatch: {r1} vs {r2}")
                diff_insns.append((idx, off1, i1.mnemonic, "got", t1, r1))
            else:
                check(i1.operands and i2.operands and i1.operands[0].type == X86_OP_IMM and i2.operands[0].type == X86_OP_IMM,
                      f"[{idx}] +{off1:#x} unexpected non-IMM diff")
                imm1, imm2 = i1.operands[0].imm, i2.operands[0].imm
                check(imm1 == imm2, f"[{idx}] +{off1:#x} direct target mismatch: {imm1:#x} vs {imm2:#x}")
                diff_insns.append((idx, off1, i1.mnemonic, "ext", imm1, imm2))

    check(tuple(diff_insns) == expected_diffs, f"diff instruction list mismatch for {target:#x} vs {twin:#x}: {diff_insns}")

    lsda1 = tuple((st - target, en - target, (lp - target) if lp else None, act) for st, en, lp, act in elf.lsdas.get(target, []))
    lsda2 = tuple((st - twin, en - twin, (lp - twin) if lp else None, act) for st, en, lp, act in elf.lsdas.get(twin, []))
    check(lsda1 == lsda2 == EXPECTED_LSDA_REL, f"LSDA mismatch: {lsda1} vs {lsda2}")

    return {"target_sha16": sha1, "twin_sha16": sha2, "same_bytes": sz1 - len(diff_byte_offsets), "diff_bytes": len(diff_byte_offsets)}


def verify_target_semantics(elf: LinuxElf) -> None:
    sz, _raw, sha16 = elf.fde_bytes(TARGET_ADDR)
    check(sz == TARGET_SIZE and sha16 == TARGET_SHA256_16, f"target fingerprint mismatch: sz={sz:#x} sha={sha16}")
    insns = elf.disasm_fde(TARGET_ADDR)
    check(len(insns) == TARGET_INSNS, f"expected 55 insns, got {len(insns)}")
    lines = [f"{i.mnemonic} {i.op_str}".strip() for i in insns]
    # Bit-packed Repr tag check + Box<Custom> (0x18, align 8) destructor invariants
    required_seq = [
        "mov rax, qword ptr [rdi]",
        "mov ecx, eax",
        "and ecx, 3",
        "lea edx, [rcx - 2]",
        "cmp edx, 2",
        "test rcx, rcx",
        "lea rbx, [rax - 1]",
        "mov r14, qword ptr [rax - 1]",
        "mov r12, qword ptr [rax + 7]",
        "mov rax, qword ptr [r12]",
        "call rax",
        "mov rsi, qword ptr [r12 + 8]",
        "mov rdx, qword ptr [r12 + 0x10]",
        "mov esi, 0x18",
        "mov edx, 8",
    ]
    pos = 0
    for want in required_seq:
        found = -1
        for k in range(pos, len(lines)):
            if lines[k] == want:
                found = k
                break
        check(found != -1, f"missing expected instruction {want!r} in 0x43c3c0 after index {pos}")
        pos = found + 1

    # Verify dealloc chain: GOT 0x9ba5a0 -> 0x528070 -> jmp 0x8f3620 -> jmp free
    check(elf.rel.get(GOT_DEALLOC) == FN_DEALLOC, f"GOT {GOT_DEALLOC:#x} != {FN_DEALLOC:#x}")
    d_ins = elf.disasm_fde(FN_DEALLOC)
    check(len(d_ins) == 1 and d_ins[0].mnemonic == "jmp" and d_ins[0].operands[0].imm == FN_DEALLOC_INNER, "0x528070 != jmp 0x8f3620")
    di_ins = elf.disasm_fde(FN_DEALLOC_INNER)
    check(len(di_ins) == 1 and di_ins[0].mnemonic == "jmp" and elf.sym_rel.get(elf.rip_target(di_ins[0])) == "free", "0x8f3620 != jmp free")

    # Verify #008 (0x3b8a90) by-value twin differs only by skipping `mov rax, [rdi]` dereference
    bv_sz, _, _ = elf.fde_bytes(BYVAL_008)
    bv_ins = elf.disasm_fde(BYVAL_008)
    check(bv_sz == 0xAC and len(bv_ins) == 54, f"#008 size/insns mismatch: {bv_sz:#x}/{len(bv_ins)}")
    check(f"{bv_ins[5].mnemonic} {bv_ins[5].op_str}" == "mov eax, edi" and f"{bv_ins[6].mnemonic} {bv_ins[6].op_str}" == "and eax, 3",
          "#008 does not take by-value Repr word in rdi")

    # Verify #062 = 0x43d120 (NOT 0x43be90!)
    r_sz, _, r_sha = elf.fde_bytes(RESULT_062)
    r_ins = elf.disasm_fde(RESULT_062)
    check(r_sz == 0x17 and len(r_ins) == 6 and r_sha == "19528ed167758bfd", f"#062 0x43d120 mismatch")
    check(r_ins[0].mnemonic == "cmp" and r_ins[0].op_str == "byte ptr [rdi], 0", "#062 tag check mismatch")
    check(r_ins[2].mnemonic == "add" and r_ins[2].op_str == "rdi, 8", "#062 Err offset +8 mismatch")
    check(r_ins[3].mnemonic == "jmp" and r_ins[3].operands[0].imm == TARGET_ADDR, "#062 does not tail-jmp 0x43c3c0")
    check(elf.sym_rel.get(elf.rip_target(r_ins[5])) == "close" and elf.rip_target(r_ins[5]) == GOT_CLOSE, "#062 Ok branch != close")

    # Verify 0x43be90 is NOT an FDE start (mid-FDE inside 0x43be70..0x43bef0)
    decoy_lo, decoy_hi = elf.fde_of(DECOY_43BE90)
    check(decoy_lo == 0x43BE70 and decoy_hi == 0x43BEF0 and decoy_lo != DECOY_43BE90,
          f"expected 0x43be90 mid-FDE inside 0x43be70..0x43bef0, got {decoy_lo:#x}..{decoy_hi:#x}")


def verify_refs_and_callers(
    elf: LinuxElf,
    expected_calls: dict[int, list[int]],
    expected_jmps: dict[int, list[int]],
    expected_slots: tuple[int, ...],
    expected_leas: dict[int, list[int]],
) -> None:
    # AGENTS.md §4 positive control before any negative slot claim
    calls, jmps, rip_refs = elf.scan_text()
    check(elf.rel.get(POS_CTRL_SLOT) == POS_CTRL_TARGET, "GOT scanner positive control reloc failed")
    check(len(rip_refs.get(POS_CTRL_SLOT, [])) >= 1, "GOT scanner positive control .text ref failed")

    # 1. Exact direct calls
    actual_calls: dict[int, list[int]] = collections.defaultdict(list)
    for site in sorted(calls.get(TARGET_ADDR, [])):
        actual_calls[elf.fde_of(site)[0]].append(site)
    check(dict(actual_calls) == expected_calls, f"direct call map mismatch: {dict(actual_calls)}")

    # 2. Exact direct jmps/jccs
    actual_jmps: dict[int, list[int]] = collections.defaultdict(list)
    for site in sorted(jmps.get(TARGET_ADDR, [])):
        actual_jmps[elf.fde_of(site)[0]].append(site)
    check(dict(actual_jmps) == expected_jmps, f"direct jmp map mismatch: {dict(actual_jmps)}")

    # 3. Zero direct RIP-relative references to 0x43c3c0 in .text
    check(len(rip_refs.get(TARGET_ADDR, [])) == 0, f"unexpected RIP refs to 0x43c3c0: {rip_refs.get(TARGET_ADDR)}")

    # 4. Exact .rela.dyn slots pointing to 0x43c3c0 and raw u64 hits
    actual_slots = tuple(sorted(slot for slot, tgt in elf.rel.items() if tgt == TARGET_ADDR))
    check(actual_slots == expected_slots, f".rela.dyn slot mismatch: {[hex(x) for x in actual_slots]}")
    raw_hits = elf.raw_u64_hits(TARGET_ADDR)
    check(len(raw_hits) == 1 and raw_hits[0][1] == ".rela.dyn", f"unexpected raw u64 hits: {raw_hits}")

    # 5. Vtable 0x955a38 layout and <std::io::Error as Debug>::fmt proof
    vt = VTABLE_DEBUG_IOERR
    check(elf.sec_of(vt) == ".data.rel.ro", "vtable 0x955a38 not in .data.rel.ro")
    check(elf.rel.get(vt) == TARGET_ADDR, "vtable +0x00 != 0x43c3c0")
    check(elf.u64(vt + 8) == 8 and elf.u64(vt + 16) == 8, "vtable size/align != (8, 8)")
    check(elf.rel.get(vt + 24) == FN_DEBUG_FMT_THUNK, f"vtable +0x18 != {FN_DEBUG_FMT_THUNK:#x}")
    # Verify 0x90b800 -> 0x90d5e0 (<std::io::Error as Debug>::fmt)
    th_ins = elf.disasm_fde(FN_DEBUG_FMT_THUNK)
    check(len(th_ins) == 1 and elf.rel.get(elf.rip_target(th_ins[0])) == FN_DEBUG_FMT_IMPL, "0x90b800 != jmp [0x90d5e0]")
    fmt_ins = elf.disasm_fde(FN_DEBUG_FMT_IMPL)
    check(f"{fmt_ins[6].mnemonic} {fmt_ins[6].op_str}" == "mov rbx, qword ptr [rdi]"
          and f"{fmt_ins[8].mnemonic} {fmt_ins[8].op_str}" == "and eax, 3",
          "0x90d5e0 does not decode std::io::Error 2-bit Repr tag")
    # Confirm 0x90d5e0 references Debug field strings 'Error'/'Custom'/'message'/'Os'
    fmt_strs = b"".join(
        elf.rd(t, 16) for ins in fmt_ins if (t := elf.rip_target(ins)) is not None and elf.sec_of(t) == ".rodata"
    )
    check(b"Error" in fmt_strs and b"Custom" in fmt_strs and b"Os" in fmt_strs, "0x90d5e0 missing io::Error Debug strings")

    # Exact .text refs to vtable 0x955a38
    actual_leas: dict[int, list[int]] = collections.defaultdict(list)
    for ad, mnem in rip_refs.get(vt, []):
        check(mnem == "lea", f"unexpected non-lea ref to vtable 0x955a38 at {ad:#x}: {mnem}")
        actual_leas[elf.fde_of(ad)[0]].append(ad)
    for v in actual_leas.values():
        v.sort()
    check(dict(actual_leas) == expected_leas, f"vtable 0x955a38 lea map mismatch: {dict(actual_leas)}")

    # 6. Per-caller concrete type verification (proves 14/14 sites = std::io::error::Error, zero game types)
    def ins_at(fn: int, ad: int):
        for ins in elf.disasm_fde(fn):
            if ins.address == ad:
                return ins
        raise VerificationError(f"instruction {ad:#x} not found in {fn:#x}")

    # Caller 1: 0x4363e0 (godot_core::private::set_gdext_hook::{{closure}}, private.rs:333:13)
    locs_1 = elf.fn_locations(0x4363E0)
    check(any("godot-core/src/private.rs" in f and ln == 333 for f, ln, _ in locs_1), f"0x4363e0 Location mismatch: {locs_1}")
    check(elf.rd(0x1C039F, 48) == b"godot_core::private::set_gdext_hook::{{closure}}", "0x4363e0 symbol string mismatch")
    check(elf.rel.get(elf.rip_target(ins_at(0x4363E0, 0x4363F6))) == 0x906700, "0x4363e0 missing stdout()")
    check(elf.rel.get(elf.rip_target(ins_at(0x4363E0, 0x436409))) == 0x90FB50, "0x4363e0 missing Stdout::flush")
    check(elf.rel.get(elf.rip_target(ins_at(0x4363E0, 0x436574))) == 0x910CC0, "0x4363e0 missing Stderr::flush")

    # Caller 2: 0x437ce0 (server_broker_request_connection.rs:66:42 / graphwar_server_broker_handler.rs:60:55)
    locs_2 = elf.fn_locations(0x437CE0)
    check(any(f == "src/server_broker_request_connection.rs" and ln == 66 for f, ln, _ in locs_2), f"0x437ce0 Location mismatch: {locs_2}")
    check(elf.rel.get(elf.rip_target(ins_at(0x437CE0, 0x437D4A))) == 0x8F40A0, "0x437ce0 missing TcpStream::connect_timeout")
    check(ins_at(0x437CE0, 0x437EF8).operands[0].imm == 0x3D89E0, "0x437ce0 site 0x437f12 not fed by 0x3d89e0")
    check(elf.rd(0x1BF850, 25) == b"Failed to serialize event", "0x3d89e0 io::Error Custom message missing")
    check(f"{ins_at(0x437CE0, 0x438019).mnemonic} {ins_at(0x437CE0, 0x438019).op_str}" == "cmp byte ptr [rsp + 0x50], 0",
          "0x437ce0 site 0x438025 not Result<TcpStream, io::Error> discriminant")

    # Caller 3: 0x438220 (GraphwarCrashReporter::send_pending_report::{closure#0})
    check(b"src/graphwar_crash_reporter.rs:68" in elf.rd(0x1A3C3A, 48), "0x438220 line 68 log missing")
    check(b"src/graphwar_crash_reporter.rs:65" in elf.rd(0x1A49A6, 48), "0x438220 line 65 log missing")
    check(elf.rel.get(elf.rip_target(ins_at(0x438220, 0x43838A))) == 0x8F40A0, "0x438220 missing connect_timeout")
    check(elf.rel.get(elf.rip_target(ins_at(0x438220, 0x4383D6))) == FN_DEBUG_FMT_THUNK, "0x438220 connect Err not formatted with io::Error::fmt")
    check(ins_at(0x438220, 0x4384B9).operands[0].imm == 0x45D390, "0x438220 missing write_all 0x45d390")
    check(elf.rel.get(elf.rip_target(ins_at(0x438220, 0x4384F7))) == FN_DEBUG_FMT_THUNK, "0x438220 write_all Err not formatted with io::Error::fmt")
    # Unwind pads 0x4386f7 & 0x438706 both drop [rsp+0x20]
    check(f"{ins_at(0x438220, 0x4386F2).op_str}" == "rdi, [rsp + 0x20]" and f"{ins_at(0x438220, 0x438701).op_str}" == "rdi, [rsp + 0x20]",
          "0x438220 unwind sites do not drop [rsp+0x20]")

    # Caller 4: 0x438880 (graphwar_client_connection_handler.rs:135,136,137,140)
    locs_4 = elf.fn_locations(0x438880)
    check(any(f == "src/graphwar_client_connection_handler.rs" and ln == 135 for f, ln, _ in locs_4), f"0x438880 Location mismatch: {locs_4}")
    check(elf.rel.get(elf.rip_target(ins_at(0x438880, 0x4388A0))) == 0x8F40A0, "0x438880 missing connect_timeout")
    check(elf.rd(0x1C0540, 0x29) == b"Cannot set client tpc stream non-blocking", "0x438880 expect message mismatch")
    check(elf.rel.get(elf.rip_target(ins_at(0x438880, 0x438AF1))) == 0x925430, "0x438880 missing unwrap_failed")
    # LSDA confirms 0x438ad4..0x438af7 unwinds directly to landing pad 0x438c4f -> call 0x43c3c0 @ 0x438c55
    lp_hits = [lp for st, en, lp, _ in elf.lsdas.get(0x438880, []) if st <= 0x438AF1 < en]
    check(lp_hits == [0x438C4F], f"0x438880 unwrap_failed landing pad mismatch: {lp_hits}")

    # Caller 5: 0x43cf50 (<std::thread::lifecycle::Packet<()> as Drop>::drop)
    check(elf.rd(0x1C0615, 0x3E) == b"fatal runtime error: thread result panicked on drop, aborting\n", "0x43cf50 fatal message mismatch")
    check(ins_at(0x43CF50, 0x43D0A7).operands[0].imm == 0x508CE0, "0x43cf50 missing write_all 0x508ce0")
    check(elf.rel.get(elf.rip_target(ins_at(0x43CF50, 0x43D0C0))) == 0x905C80, "0x43cf50 missing abort 0x905c80")
    pkt_callers = sorted({elf.fde_of(c)[0] for c in calls.get(0x43CF50, [])})
    check(pkt_callers == [0x438D20, 0x439260, 0x439850, 0x439E80, 0x43A460], f"0x43cf50 caller set mismatch: {[hex(x) for x in pkt_callers]}")

    # Caller 6: 0x43d120 (#062 Result<TcpStream, io::Error>), called by 0x437ce0 and 0x438880
    r62_callers = sorted({elf.fde_of(c)[0] for c in calls.get(RESULT_062, [])})
    check(r62_callers == [0x437CE0, 0x438880], f"0x43d120 caller set mismatch: {[hex(x) for x in r62_callers]}")


def count_linux_io_error_copies(elf: LinuxElf) -> dict:
    sig_byref = elf.canon_sig(TARGET_ADDR, TARGET_ADDR + TARGET_SIZE)
    sig_byval = elf.canon_sig(BYVAL_008, BYVAL_008 + 0xAC)
    byref_crate = []
    byref_std = []
    byval_crate = []
    niche_wrapped = []
    for lo, hi in elf.fdes:
        sz = hi - lo
        if sz == 0xAF and elf.canon_sig(lo, hi) == sig_byref:
            byref_crate.append(lo)
        elif sz == 0xAC:
            raw = elf.rd(lo, sz)
            if elf.canon_sig(lo, hi) == sig_byval:
                byval_crate.append(lo)
            elif b"\xbe\x18\x00\x00\x00" in raw and b"\xba\x08\x00\x00\x00" in raw and b"\x83\xe1\x03" in raw:
                insns = elf.disasm_fde(lo)
                if f"{insns[0].mnemonic} {insns[0].op_str}" == "push rbp" and f"{insns[6].mnemonic} {insns[6].op_str}" == "mov rax, qword ptr [rdi]":
                    byref_std.append(lo)
        elif sz == 0xB1:
            raw = elf.rd(lo, sz)
            if b"\xbe\x18\x00\x00\x00" in raw and b"\xba\x08\x00\x00\x00" in raw and b"\x83\xe0\x03" in raw:
                insns = elf.disasm_fde(lo)
                if f"{insns[5].mnemonic} {insns[5].op_str}" == "test rdi, rdi":
                    niche_wrapped.append(lo)

    check(tuple(byref_crate) == EXPECTED_LINUX_BYREF_CRATE, f"Linux by-ref crate copies mismatch: {[hex(x) for x in byref_crate]}")
    check(tuple(byref_std) == EXPECTED_LINUX_BYREF_STD, f"Linux by-ref libstd copies mismatch: {[hex(x) for x in byref_std]}")
    check(len(byval_crate) == EXPECTED_LINUX_BYVAL_COUNT, f"Linux by-val copies mismatch: {len(byval_crate)}")
    check(len(niche_wrapped) == EXPECTED_LINUX_NICHE_COUNT, f"Linux niche copies mismatch: {len(niche_wrapped)}")
    return {
        "total": len(byref_crate) + len(byref_std) + len(byval_crate),
        "by_ref": len(byref_crate) + len(byref_std),
        "by_ref_crate": len(byref_crate),
        "by_ref_std": len(byref_std),
        "by_val": len(byval_crate),
        "niche": len(niche_wrapped),
        "repr": 0,
    }


# ----------------------------------------------------------------------------- Row construction & validation
def build_row(lin_counts: dict, win_counts: dict, and_counts: dict, mac_x64: dict, mac_arm: dict) -> dict[str, str]:
    return {
        "task_id": "B1",
        "addr": "0x43c3c0",
        "fde_start": "0x43c3c0",
        "fde_end": "0x43c46f",
        "fde_size": "0xaf",
        "insn_count": "55",
        "fde_sha256_16": TARGET_SHA256_16,
        "verdict": "reclassify",
        "proposed_cls": "na:other",
        "proposed_sub": "drop-glue",
        "inner_certainty": "unique",
        "concrete_symbol": "core::ptr::drop_in_place<std::io::error::Error> [by-ref, CGU copy]",
        "twin_parity": (
            "160/175 raw bytes identical to #083(0x45f160) & #211(0x4da5d0); "
            "all 15/15 diff bytes across 5 insns (+0x55,+0x73,+0x8e,+0xa1 -> GOT 0x9ba5a0->0x528070 __rust_dealloc; "
            "+0xaa -> 0x94b340 _Unwind_Resume) resolve to identical targets; identical relative LSDA "
            "[+0x3e..+0x43->+0x79,+0x43..+0xaf->None]; #062=0x43d120 tail-jmps 0x43c3c0 (0x43be90 is mid-FDE of 0x43be70)"
        ),
        "linux_callers_and_slots": (
            "14 total refs across 6 FDEs: 12 direct calls in 5 FDEs "
            "(0x4363e0[3:set_gdext_hook], 0x437ce0[2:server_broker_connect], 0x438220[4:crash_reporter], "
            "0x438880[2:client_connect], 0x43cf50[1:thread::Packet::drop]) + "
            "1 direct tail-jmp in 0x43d120(#062 Result<TcpStream,io::Error>) + "
            "1 .rela.dyn dyn-Debug vtable 0x955a38 (sz=8,align=8,+0x18=0x90b800->0x90d5e0 <io::Error as Debug>::fmt; "
            "sole lea 0x438adb in 0x438880)"
        ),
        "cross_platform_cgu_counts": (
            f"Linux={lin_counts['total']}({lin_counts['by_ref']}ref[{lin_counts['by_ref_crate']}crate+1std]+{lin_counts['by_val']}val,0Repr); "
            f"Win={win_counts['total']}({win_counts['by_ref']}ref+{win_counts['by_val']}val,0Repr); "
            f"Android={and_counts['total']}({and_counts['by_ref']}ref+{and_counts['by_val']}val,0Repr); "
            f"macOS-x64={mac_x64['total']}({mac_x64['by_ref']}ref+{mac_x64['by_val']}val,0Repr); "
            f"macOS-arm64={mac_arm['total']}({mac_arm['by_ref']}ref+{mac_arm['by_val']}val,0Repr)"
        ),
        "evidence_grade": "观测",
        "evidence_detail": (
            "Independent 5-platform adjudication removes 0x43c3c0 from real-missing/prop:game (L4-prop) to na:other/drop-glue (unique). "
            "Exact by-ref std::io::error::Error destructor (8B bit-packed Repr: tag 0/2/3 return; tag 1 untags Box<Custom>@rax-1, "
            "calls vtable[0](data), deallocs data(vtable[1],vtable[2]) & Box(0x18,8) via __rust_dealloc 0x528070->0x8f3620->free). "
            "All 14/14 Linux ref sites drop or format std::io::error::Error (0 game-type ICF): stdout/stderr::flush (0x4363e0), "
            "send_event_to_stream & TcpStream::connect_timeout (0x437ce0), connect_timeout & write_all with <io::Error as Debug>::fmt 0x90b800 (0x438220), "
            "connect_timeout & set_nonblocking.expect via vtable 0x955a38 + unwind pad 0x438c55 (0x438880), thread::Packet drop-panic stderr write_all (0x43cf50), "
            "and Result<TcpStream,io::Error> Err tail-jmp (0x43d120 #062). Cross-platform parity: Android 0x4941fc->0x4932d4 & Windows 0x180188eb0->0x180188280 "
            "explicitly name the target core::ptr::drop_in_place<std::io::error::Error>."
        ),
    }


def validate_row_dict(row: dict[str, str]) -> None:
    check(list(row.keys()) == HEADER, f"TSV header mismatch: {list(row.keys())}")
    check(row["task_id"] == "B1" and row["addr"] == "0x43c3c0", "wrong task_id/addr")
    check(row["fde_start"] == "0x43c3c0" and row["fde_end"] == "0x43c46f" and row["fde_size"] == "0xaf", "FDE bounds mismatch")
    check(row["insn_count"] == "55" and row["fde_sha256_16"] == TARGET_SHA256_16, "FDE insn/sha mismatch")
    check(row["verdict"] == "reclassify", f"unexpected verdict: {row['verdict']}")
    check(row["proposed_cls"] in VALID_CLASSES and row["proposed_cls"] == "na:other", f"invalid proposed_cls: {row['proposed_cls']}")
    check(row["proposed_sub"] == "drop-glue", f"invalid proposed_sub: {row['proposed_sub']}")
    check(row["inner_certainty"] in VALID_INNER and row["inner_certainty"] == "unique", f"invalid inner_certainty: {row['inner_certainty']}")
    check(row["evidence_grade"] in VALID_GRADES and row["evidence_grade"] == "观测", f"invalid evidence_grade: {row['evidence_grade']}")
    sym = row["concrete_symbol"]
    check(sym.startswith("core::ptr::drop_in_place<std::io::error::Error>"), f"symbol swap rejected: {sym}")
    check("Repr" not in sym and "graphwarrust::" not in sym, f"forbidden symbol swap in concrete_symbol: {sym}")
    for caller in ("0x4363e0", "0x437ce0", "0x438220", "0x438880", "0x43cf50", "0x43d120", "0x955a38"):
        check(caller in row["linux_callers_and_slots"], f"missing caller/slot {caller} in linux_callers_and_slots")


def format_tsv(row: dict[str, str]) -> str:
    return "\t".join(HEADER) + "\n" + "\t".join(row[k] for k in HEADER) + "\n"


def run_negative_tests(elf: LinuxElf, valid_row: dict[str, str]) -> None:
    def must_reject(label: str, fn) -> None:
        try:
            fn()
        except VerificationError:
            return
        raise VerificationError(f"negative test FAILED to reject: {label}")

    # 1. Symbol swap rejections (Repr swap, game-type swap, wrong class)
    bad_repr = dict(valid_row, concrete_symbol="core::ptr::drop_in_place<std::io::error::Repr> [by-ref, CGU copy]")
    must_reject("symbol swap to io::error::Repr", lambda: validate_row_dict(bad_repr))

    bad_game = dict(valid_row, concrete_symbol="core::ptr::drop_in_place<graphwarrust::graphwar_client_connection_handler::ConnectionState>")
    must_reject("symbol swap to game type", lambda: validate_row_dict(bad_game))

    bad_cls = dict(valid_row, proposed_cls="real-missing")
    must_reject("class swap to real-missing", lambda: validate_row_dict(bad_cls))

    bad_inner = dict(valid_row, inner_certainty="partial")
    must_reject("inner_certainty downgrade to partial", lambda: validate_row_dict(bad_inner))

    # 2. Caller & slot tamper rejections
    tampered_calls_drop = {k: list(v) for k, v in EXPECTED_DIRECT_CALLS.items() if k != 0x43CF50}
    must_reject(
        "dropped caller 0x43cf50",
        lambda: verify_refs_and_callers(elf, tampered_calls_drop, EXPECTED_DIRECT_JMPS, EXPECTED_REL_SLOTS, EXPECTED_VTABLE_LEAS),
    )

    tampered_calls_site = {k: list(v) for k, v in EXPECTED_DIRECT_CALLS.items()}
    tampered_calls_site[0x438220] = [0x438460, 0x438581, 0x4386F7, 0x438700]
    must_reject(
        "tampered call site in 0x438220",
        lambda: verify_refs_and_callers(elf, tampered_calls_site, EXPECTED_DIRECT_JMPS, EXPECTED_REL_SLOTS, EXPECTED_VTABLE_LEAS),
    )

    tampered_slots = (0x955A30,)
    must_reject(
        "tampered vtable slot 0x955a38 -> 0x955a30",
        lambda: verify_refs_and_callers(elf, EXPECTED_DIRECT_CALLS, EXPECTED_DIRECT_JMPS, tampered_slots, EXPECTED_VTABLE_LEAS),
    )

    # 3. Wrong target & decoy FDE rejections
    wrong_diffs = (
        (32, 0x55, "call", "got", GOT_DEALLOC, FN_DEALLOC + 0x10),
        *EXPECTED_DIFF_INSNS[1:],
    )
    must_reject(
        "wrong resolved GOT target on diff insn [32]",
        lambda: verify_byte_and_insn_parity(elf, TARGET_ADDR, TWIN_083, wrong_diffs),
    )
    must_reject(
        "wrong target 0x43be90 (mid-FDE decoy) passed as twin",
        lambda: verify_byte_and_insn_parity(elf, TARGET_ADDR, DECOY_43BE90, EXPECTED_DIFF_INSNS),
    )
    must_reject(
        "wrong target 0x3b8a90 (#008 by-value) passed as by-ref twin",
        lambda: verify_byte_and_insn_parity(elf, TARGET_ADDR, BYVAL_008, EXPECTED_DIFF_INSNS),
    )


def run_static_self_audit() -> None:
    src_path = Path(__file__).resolve()
    raw = src_path.read_bytes()
    check(len(raw) < 75 * 1024, f"script exceeds 75 KB: {len(raw)} B")
    text = raw.decode("utf-8")
    tree = ast.parse(text, filename=str(src_path))
    forbid_gt = "global_" + "triage."
    forbid_aw = ".agent" + "-work"
    # Identify module docstring and this audit function to avoid self-matching
    doc_node = tree.body[0].value if (tree.body and isinstance(tree.body[0], ast.Expr)) else None
    audit_fn = next(
        (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run_static_self_audit"),
        None,
    )
    audit_nodes = set(ast.walk(audit_fn)) if audit_fn else set()
    for node in ast.walk(tree):
        check(not isinstance(node, ast.Assert), f"forbidden assert statement at line {getattr(node, 'lineno', '?')}")
        if node is doc_node or node in audit_nodes:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value
            check(forbid_gt not in val, f"circular ledger string literal at line {node.lineno}: {val!r}")
            check(forbid_aw not in val, f"scratch-dir string literal at line {node.lineno}: {val!r}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Independent verifier for Campaign v3 Task B1 (0x43c3c0)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", action="store_true", help="Regenerate re/fixtures/v3_task_b1_43c3c0.tsv")
    g.add_argument("--check", action="store_true", help="Verify all 5 binaries, TSV byte parity, and negative tests")
    args = ap.parse_args()

    run_static_self_audit()
    ref = find_reference_dir()

    elf = LinuxElf(ref / "game" / "libgraphwarrust.so")
    verify_target_semantics(elf)
    p083 = verify_byte_and_insn_parity(elf, TARGET_ADDR, TWIN_083, EXPECTED_DIFF_INSNS)
    p211 = verify_byte_and_insn_parity(elf, TARGET_ADDR, TWIN_211, EXPECTED_DIFF_INSNS)
    verify_refs_and_callers(elf, EXPECTED_DIRECT_CALLS, EXPECTED_DIRECT_JMPS, EXPECTED_REL_SLOTS, EXPECTED_VTABLE_LEAS)

    lin_counts = count_linux_io_error_copies(elf)
    win_counts = parse_windows_io_error_drops(ref / "windows" / "graphwarrust-2.0.60.dll")
    and_counts = parse_android_io_error_drops(ref / "steam" / "android-2.0.60" / "libgraphwarrust.so")
    mac_x64 = parse_macho_io_error_drops(ref / "macos" / "libgraphwarrust-x86_64.dylib", is_arm64=False)
    mac_arm = parse_macho_io_error_drops(ref / "macos" / "libgraphwarrust-arm64.dylib", is_arm64=True)

    for key, got in (
        ("linux_x86_64", lin_counts),
        ("windows_x64", win_counts),
        ("android_arm64", and_counts),
        ("macos_x86_64", mac_x64),
        ("macos_arm64", mac_arm),
    ):
        exp = EXPECTED_COUNTS[key]
        for field in ("total", "by_ref", "by_val", "repr"):
            check(got[field] == exp[field], f"{key} {field} mismatch: got {got[field]}, expected {exp[field]}")

    row = build_row(lin_counts, win_counts, and_counts, mac_x64, mac_arm)
    validate_row_dict(row)
    tsv_text = format_tsv(row)

    if args.write:
        TSV_PATH.parent.mkdir(parents=True, exist_ok=True)
        TSV_PATH.write_text(tsv_text, encoding="utf-8")
        print(f"[write] wrote {TSV_PATH} ({len(tsv_text)} B)")
        return 0

    # --check mode
    check(TSV_PATH.is_file(), f"missing TSV: {TSV_PATH}")
    disk_text = TSV_PATH.read_text(encoding="utf-8")
    check(disk_text == tsv_text, "TSV on disk differs from freshly verified output (run --write)")
    with TSV_PATH.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    check(len(rows) == 1, f"expected 1 row in TSV, got {len(rows)}")
    validate_row_dict(rows[0])

    run_negative_tests(elf, row)

    print(
        f"[check OK] 0x43c3c0 -> na:other/drop-glue (unique, 观测) | "
        f"parity vs #083={p083['same_bytes']}/175B, vs #211={p211['same_bytes']}/175B | "
        f"14/14 Linux refs verified | 5-platform CGU counts verified | 10/10 negative tests rejected"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
