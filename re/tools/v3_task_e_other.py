#!/usr/bin/env python3
"""Independent 5-platform binary verifier for Campaign v3 Task E14 (E_other = 36 FDEs).

Audits all 36 `U ∩ G` FDEs assigned to bucket `E_other`, including the 4 previously
`unattributed` FDEs (`0x501970`, `0x531f00`, `0x595320`, `0x59bca0`) and every row
in `serde_json`, `chrono_fmt`, `hound_wav`, `once_cell`, `other_crate`,
`minimp4_flate2`, and `anstyle_anstream`.

Design guarantees:
  1. Zero circularity: reads ONLY the 5 original shipping 2.0.60 binaries
     (Linux ELF x86_64, macOS Mach-O x86_64, macOS Mach-O arm64, Android ELF
     arm64 `.symtab`, Windows x86_64 PE) and its own TSV (`re/fixtures/v3_task_e_other.tsv`).
     Never reads any triage table or scratch directory.
  2. Safe under `python -O`: zero `assert` statements; all checks raise
     `VerificationError`.
  3. Built-in negative tests: symbol swap, evidence swap, out-of-scope target
     substitution, overturn/class tampering, size/hash tampering, and AST hygiene.

Usage:
    .reference/venv/bin/python re/tools/v3_task_e_other.py --write
    .reference/venv/bin/python -O re/tools/v3_task_e_other.py --check
"""
from __future__ import annotations

import argparse
import ast
import bisect
import collections
import copy
import csv
import hashlib
import os
import struct
import sys
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

SCRIPT_PATH = Path(__file__).resolve()
RE_DIR = SCRIPT_PATH.parent.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures" / "v3_task_e_other.tsv"

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
POS_CTRL_SLOT = 0x9BAC98
POS_CTRL_TARGET = 0x3C2530

TSV_HEADER = [
    "addr",
    "bucket",
    "fde_size",
    "fde_sha256_16",
    "old_preclass_family",
    "preclass_overturned",
    "verdict",
    "proposed_cls",
    "proposed_sub",
    "inner_certainty",
    "evidence_grade",
    "src_gap",
    "resolved_family",
    "concrete_symbol",
    "linux_evidence",
    "xplat_witnesses",
]

VALID_VERDICTS = frozenset({"resolved", "unknown"})
VALID_CLASSES = frozenset({
    "implemented",
    "real-missing",
    "na:std-mono",
    "na:gdext-glue",
    "na:other",
    "unknown",
})
VALID_INNER = frozenset({"unique", "closed-icf", "partial", "family-only", "n/a"})
VALID_GRADES = frozenset({"逐位", "观测", "推断", "未知"})

# Frozen 36-target set for Task E14 (addr, bucket, old_preclass_family)
PINNED_TARGETS: tuple[tuple[int, str, str], ...] = (
    (0x3CBAB0, "G3", "serde_json"),
    (0x3CBB80, "G4", "serde_json"),
    (0x3CBDB0, "G3", "serde_json"),
    (0x3CC260, "G3", "serde_json"),
    (0x3CC330, "G4", "serde_json"),
    (0x3E7310, "G3", "serde_json"),
    (0x41C720, "G6", "chrono_fmt"),
    (0x501970, "G4", "unattributed"),
    (0x509A90, "G4", "hound_wav"),
    (0x509BE0, "G5", "hound_wav"),
    (0x509F40, "G4", "hound_wav"),
    (0x50B7D0, "G4", "minimp4_flate2"),
    (0x531F00, "G4", "unattributed"),
    (0x595320, "G5", "unattributed"),
    (0x59BCA0, "G5", "unattributed"),
    (0x672EC0, "G4", "once_cell"),
    (0x6A8410, "G4", "other_crate"),
    (0x6A8540, "G4", "other_crate"),
    (0x6A8670, "G4", "other_crate"),
    (0x6AE2C0, "G4", "other_crate"),
    (0x6AE480, "G4", "other_crate"),
    (0x6B1790, "G5", "other_crate"),
    (0x739A10, "G4", "minimp4_flate2"),
    (0x739B60, "G4", "minimp4_flate2"),
    (0x739D10, "G5", "minimp4_flate2"),
    (0x73A130, "G4", "minimp4_flate2"),
    (0x73A2C0, "G4", "minimp4_flate2"),
    (0x73A6F0, "G4", "minimp4_flate2"),
    (0x73A870, "G4", "minimp4_flate2"),
    (0x73A9F0, "G6", "minimp4_flate2"),
    (0x73CBB0, "G4", "minimp4_flate2"),
    (0x73CFA0, "G6", "minimp4_flate2"),
    (0x73E130, "G5", "minimp4_flate2"),
    (0x73E520, "G5", "minimp4_flate2"),
    (0x73E830, "G4", "minimp4_flate2"),
    (0x885550, "G4", "anstyle_anstream"),
)

EXPECTED_TARGET_SET_SHA256 = hashlib.sha256(
    "".join(f"{a:#x}\t{b}\t{f}\n" for a, b, f in PINNED_TARGETS).encode("ascii")
).hexdigest()


class VerificationError(RuntimeError):
    """Raised when any binary invariant or ledger check fails."""


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise VerificationError(msg)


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


# ---------------------------------------------------------------------------
# Binary parsers (Linux ELF64, macOS Mach-O 64, Android ELF64, Windows PE)
# ---------------------------------------------------------------------------

def _read_uleb(buf: bytes, pos: int) -> tuple[int, int]:
    val, shift = 0, 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        shift += 7
        if not (b & 0x80):
            return val, pos


def _read_sleb(buf: bytes, pos: int) -> tuple[int, int]:
    val, shift = 0, 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        shift += 7
        if not (b & 0x80):
            if b & 0x40:
                val -= 1 << shift
            return val, pos


def _decode_eh_ptr(buf: bytes, pos: int, enc: int, pc_va: int) -> tuple[int, int]:
    fmt = enc & 0x0F
    app = enc & 0x70
    if fmt == 0x0B:
        v = struct.unpack_from("<i", buf, pos)[0]
        pos += 4
    elif fmt == 0x03:
        v = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
    elif fmt == 0x0C:
        v = struct.unpack_from("<q", buf, pos)[0]
        pos += 8
    elif fmt in (0x04, 0x00):
        v = struct.unpack_from("<Q", buf, pos)[0]
        pos += 8
    else:
        raise VerificationError(f"Unsupported .eh_frame encoding: {enc:#x}")
    if app == 0x10:
        v += pc_va
    return v, pos


class LinuxElf:
    """Self-contained parser for Linux 2.0.60 libgraphwarrust.so."""

    def __init__(self, path: Path) -> None:
        _require(path.is_file(), f"Missing Linux binary: {path}")
        self.data = path.read_bytes()
        sha = hashlib.sha256(self.data).hexdigest()
        _require(sha == LINUX_SO_SHA256, f"Linux .so sha256 mismatch: {sha}")

        e_shoff = struct.unpack_from("<Q", self.data, 40)[0]
        e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", self.data, 58)
        shstr_off = struct.unpack_from("<Q", self.data, e_shoff + e_shstrndx * e_shentsize + 24)[0]

        self.sections: dict[str, tuple[int, int, int, int]] = {}
        for i in range(e_shnum):
            off = e_shoff + i * e_shentsize
            sh_name, _, _, sh_addr, sh_offset, sh_size, _, _, _, sh_entsize = struct.unpack_from(
                "<IIQQQQIIQQ", self.data, off
            )
            end = self.data.index(b"\x00", shstr_off + sh_name)
            name = self.data[shstr_off + sh_name : end].decode("ascii", "replace")
            self.sections[name] = (sh_addr, sh_offset, sh_size, sh_entsize)

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True

        self.rel_ptr: dict[int, int] = {}
        self.rel_sym: dict[int, str] = {}
        self.ptr_slots: dict[int, list[int]] = collections.defaultdict(list)
        self._parse_relocs()
        _require(
            self.rel_ptr.get(POS_CTRL_SLOT) == POS_CTRL_TARGET,
            f"Positive control GOT {POS_CTRL_SLOT:#x} -> {self.rel_ptr.get(POS_CTRL_SLOT)} != {POS_CTRL_TARGET:#x}",
        )

        self.plt_map: dict[int, str] = {}
        self._parse_plt()

        self.fdes: list[tuple[int, int]] = []
        self.fde_map: dict[int, int] = {}
        self.fde_starts: list[int] = []
        self._parse_eh_frame()

        self.loc_map: dict[int, tuple[str, int, int]] = {}
        self._parse_locations()

        self._fn_cache: dict[int, dict[str, object]] = {}
        self._direct_callers: dict[int, set[int]] = collections.defaultdict(set)
        self._got_callers: dict[int, set[int]] = collections.defaultdict(set)
        self._build_reverse_index({a for a, _, _ in PINNED_TARGETS} | {
            0x5013B0, 0x501560, 0x3E9520, 0x5340E0, 0x596110, 0x59C8A0, 0x54BD40, 0x671F20,
        })

    def v2o(self, va: int) -> int | None:
        for addr, off, sz, _ in self.sections.values():
            if addr and addr <= va < addr + sz:
                return off + (va - addr)
        return None

    def read_va(self, va: int, n: int) -> bytes | None:
        o = self.v2o(va)
        if o is None or o + n > len(self.data):
            return None
        return self.data[o : o + n]

    def _parse_relocs(self) -> None:
        ds_a, ds_o, ds_sz, ds_ent = self.sections[".dynsym"]
        str_a, str_o, str_sz, _ = self.sections[".dynstr"]
        dynsyms: list[str] = []
        for i in range(ds_sz // ds_ent):
            st_name = struct.unpack_from("<I", self.data, ds_o + i * ds_ent)[0]
            end = self.data.index(b"\x00", str_o + st_name)
            dynsyms.append(self.data[str_o + st_name : end].decode("ascii", "replace"))
        for rname in (".rela.dyn", ".rela.plt"):
            if rname not in self.sections:
                continue
            _, ro, rsz, rent = self.sections[rname]
            for i in range(rsz // rent):
                r_offset, r_info, r_addend = struct.unpack_from("<QQq", self.data, ro + i * rent)
                rtype = r_info & 0xFFFFFFFF
                rsym = r_info >> 32
                if rtype == 8:
                    self.rel_ptr[r_offset] = r_addend
                    self.ptr_slots[r_addend].append(r_offset)
                elif rsym < len(dynsyms):
                    self.rel_sym[r_offset] = dynsyms[rsym]

    def _parse_plt(self) -> None:
        for pname in (".plt", ".plt.got", ".plt.sec"):
            if pname not in self.sections:
                continue
            pa, po, psz, _ = self.sections[pname]
            for insn in self.md.disasm(self.data[po : po + psz], pa):
                if (
                    insn.mnemonic == "jmp"
                    and insn.operands
                    and insn.operands[0].type == X86_OP_MEM
                    and insn.operands[0].mem.base == X86_REG_RIP
                ):
                    slot = insn.address + insn.size + insn.operands[0].mem.disp
                    if slot in self.rel_sym:
                        self.plt_map[insn.address] = self.rel_sym[slot]
                        if insn.address - 4 >= pa:
                            self.plt_map[insn.address - 4] = self.rel_sym[slot]

    def _parse_eh_frame(self) -> None:
        eh_a, eh_o, eh_sz, _ = self.sections[".eh_frame"]
        eh_b = self.data[eh_o : eh_o + eh_sz]
        cies: dict[int, int] = {}
        pos = 0
        while pos + 4 <= len(eh_b):
            rec_start = pos
            length = struct.unpack_from("<I", eh_b, pos)[0]
            pos += 4
            if length == 0:
                break
            rec_end = pos + length
            cie_id = struct.unpack_from("<I", eh_b, pos)[0]
            if cie_id == 0:
                p = pos + 4
                ver = eh_b[p]
                p += 1
                aug_end = eh_b.index(b"\x00", p)
                aug = eh_b[p:aug_end].decode("ascii")
                p = aug_end + 1
                _, p = _read_uleb(eh_b, p)
                _, p = _read_sleb(eh_b, p)
                p = p + 1 if ver == 1 else _read_uleb(eh_b, p)[1]
                fde_enc = 0
                if "z" in aug:
                    _, p = _read_uleb(eh_b, p)
                    for ch in aug[1:]:
                        if ch == "R":
                            fde_enc = eh_b[p]
                            p += 1
                        elif ch == "L":
                            p += 1
                        elif ch == "P":
                            penc = eh_b[p]
                            p += 1
                            _, p = _decode_eh_ptr(eh_b, p, penc, eh_a + p)
                cies[rec_start] = fde_enc
            else:
                enc = cies[pos - cie_id]
                p = pos + 4
                start_va, p = _decode_eh_ptr(eh_b, p, enc, eh_a + p)
                size_val, p = _decode_eh_ptr(eh_b, p, enc & 0x0F, 0)
                self.fdes.append((start_va, size_val))
            pos = rec_end
        self.fdes.sort()
        self.fde_starts = [x[0] for x in self.fdes]
        self.fde_map = dict(self.fdes)

    def _parse_locations(self) -> None:
        ro_a, _, ro_sz, _ = self.sections[".rodata"]
        dr_a, dr_o, dr_sz, _ = self.sections[".data.rel.ro"]
        for off in range(0, dr_sz - 24, 8):
            va = dr_a + off
            sva = self.rel_ptr.get(va)
            if sva is not None and ro_a <= sva < ro_a + ro_sz:
                slen, line, col = struct.unpack_from("<QII", self.data, dr_o + off + 8)
                if 4 <= slen <= 300 and 1 <= line <= 500000 and 1 <= col <= 5000:
                    sb = self.read_va(sva, slen)
                    if sb and all(32 <= c < 127 for c in sb):
                        s = sb.decode("ascii")
                        if ".rs" in s:
                            self.loc_map[va] = (s, line, col)

    def find_fde(self, va: int) -> int | None:
        i = bisect.bisect_right(self.fde_starts, va) - 1
        if i >= 0 and self.fdes[i][0] <= va < self.fdes[i][0] + self.fdes[i][1]:
            return self.fdes[i][0]
        return None

    def _build_reverse_index(self, watch: set[int]) -> None:
        slot_to_tgt: dict[int, int] = {}
        for t in watch:
            for sl in self.ptr_slots.get(t, []):
                slot_to_tgt[sl] = t
        ta, to, tsz, _ = self.sections[".text"]
        tb = self.data[to : to + tsz]
        for i in range(len(tb) - 6):
            b = tb[i]
            if b in (0xE8, 0xE9):
                dst = ta + i + 5 + struct.unpack_from("<i", tb, i + 1)[0]
                if dst in watch:
                    cf = self.find_fde(ta + i)
                    if cf is not None:
                        self._direct_callers[dst].add(cf)
            elif b == 0xFF and tb[i + 1] in (0x15, 0x25):
                sl = ta + i + 6 + struct.unpack_from("<i", tb, i + 2)[0]
                if sl in slot_to_tgt:
                    cf = self.find_fde(ta + i)
                    if cf is not None:
                        self._got_callers[slot_to_tgt[sl]].add(cf)

    def fde_info(self, va: int) -> tuple[int, str]:
        _require(va in self.fde_map, f"{va:#x} is not an .eh_frame FDE start")
        sz = self.fde_map[va]
        raw = self.read_va(va, sz)
        _require(raw is not None and len(raw) == sz, f"Cannot read FDE bytes for {va:#x}")
        return sz, hashlib.sha256(raw).hexdigest()[:16]

    def analyze_fn(self, va: int) -> dict[str, object]:
        if va in self._fn_cache:
            return self._fn_cache[va]
        _require(va in self.fde_map, f"Missing FDE {va:#x}")
        sz = self.fde_map[va]
        raw = self.read_va(va, sz)
        _require(raw is not None, f"Unreadable FDE {va:#x}")

        ro_a, _, ro_sz, _ = self.sections[".rodata"]
        direct_calls: list[int] = []
        tail_jmps: list[int] = []
        got_calls: list[tuple[int, int]] = []
        plt_calls: list[str] = []
        ext_calls: list[str] = []
        locs: list[str] = []
        ro_blobs: list[bytes] = []
        ro_vas: list[int] = []
        imms: set[int] = set()
        rip_loads: list[tuple[int, int]] = []
        insns = list(self.md.disasm(raw, va))

        for insn in insns:
            mn = insn.mnemonic
            ops = insn.operands
            for op in ops:
                if op.type == X86_OP_IMM:
                    imms.add(op.imm & 0xFFFFFFFFFFFFFFFF)
            if mn in ("call", "jmp") and ops:
                op = ops[0]
                if op.type == X86_OP_IMM:
                    dst = op.imm
                    if not (va <= dst < va + sz):
                        if dst in self.plt_map:
                            plt_calls.append(self.plt_map[dst])
                        elif mn == "call":
                            direct_calls.append(dst)
                        else:
                            tail_jmps.append(dst)
                elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    slot = insn.address + insn.size + op.mem.disp
                    if slot in self.rel_ptr:
                        got_calls.append((slot, self.rel_ptr[slot]))
                    elif slot in self.rel_sym:
                        ext_calls.append(self.rel_sym[slot])
            else:
                for op in ops:
                    if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                        tva = insn.address + insn.size + op.mem.disp
                        if tva in self.loc_map:
                            locs.append(self.loc_map[tva][0])
                        elif tva in self.rel_ptr:
                            rip_loads.append((tva, self.rel_ptr[tva]))
                        elif ro_a <= tva < ro_a + ro_sz:
                            ro_vas.append(tva)
                            b = self.read_va(tva, 96)
                            if b:
                                ro_blobs.append(b)

        info = {
            "size": sz,
            "raw": raw,
            "insns": insns,
            "direct_calls": direct_calls,
            "tail_jmps": tail_jmps,
            "got_calls": got_calls,
            "plt_calls": plt_calls,
            "ext_calls": ext_calls,
            "locs": sorted(set(locs)),
            "ro_blobs": ro_blobs,
            "ro_vas": ro_vas,
            "imms": imms,
            "rip_loads": rip_loads,
        }
        self._fn_cache[va] = info
        return info

    def wels_init_table(self, va: int) -> dict[int, int]:
        """Extract [rdi + off] = lea_target table from Linux WelsInitEncodingFuncs."""
        info = self.analyze_fn(va)
        insns = info["insns"]
        cur_rax: int | None = None
        table: dict[int, int] = {}
        for insn in insns:
            if (
                insn.mnemonic == "lea"
                and len(insn.operands) == 2
                and insn.operands[1].type == X86_OP_MEM
                and insn.operands[1].mem.base == X86_REG_RIP
            ):
                cur_rax = insn.address + insn.size + insn.operands[1].mem.disp
            elif (
                insn.mnemonic == "mov"
                and cur_rax is not None
                and len(insn.operands) == 2
                and insn.operands[0].type == X86_OP_MEM
            ):
                disp = insn.operands[0].mem.disp
                if 0x300 <= disp <= 0x400:
                    table[disp] = cur_rax
        return table


class MachoSymbols:
    """Minimal Mach-O 64 LC_SYMTAB + __TEXT,__text reader for macOS binaries."""

    def __init__(self, path: Path) -> None:
        _require(path.is_file(), f"Missing Mach-O binary: {path}")
        self.data = path.read_bytes()
        _, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IIIIIIII", self.data, 0)
        pos = 32
        sym_info = None
        text_sec = None
        for _ in range(ncmds):
            cmd, cmdsize = struct.unpack_from("<II", self.data, pos)
            if cmd == 0x19:
                segname = self.data[pos + 8 : pos + 24].split(b"\x00", 1)[0].decode("ascii", "replace")
                nsects = struct.unpack_from("<I", self.data, pos + 64)[0]
                spos = pos + 72
                for _ in range(nsects):
                    secname = self.data[spos : spos + 16].split(b"\x00", 1)[0].decode("ascii", "replace")
                    saddr, ssize, soff = struct.unpack_from("<QQI", self.data, spos + 32)
                    if segname == "__TEXT" and secname == "__text":
                        text_sec = (saddr, ssize, soff)
                    spos += 80
            elif cmd == 0x2:
                sym_info = struct.unpack_from("<IIII", self.data, pos + 8)
            pos += cmdsize
        _require(sym_info is not None and text_sec is not None, f"Invalid Mach-O: {path}")
        symoff, nsyms, stroff, _ = sym_info
        self.text_lo, self.text_sz, self.text_foff = text_sec
        text_hi = self.text_lo + self.text_sz

        by_addr: dict[int, list[str]] = collections.defaultdict(list)
        for i in range(nsyms):
            n_strx, n_type, _, _, n_value = struct.unpack_from("<IBBHQ", self.data, symoff + i * 16)
            if (n_type & 0xE0) == 0 and (n_type & 0x0E) == 0x0E and self.text_lo <= n_value < text_hi:
                end = self.data.index(b"\x00", stroff + n_strx)
                name = self.data[stroff + n_strx : end].decode("ascii", "replace")
                if name not in by_addr[n_value]:
                    by_addr[n_value].append(name)
        self.addrs = sorted(by_addr.keys())
        self.by_addr = by_addr
        self.sizes: dict[int, int] = {}
        for idx, a in enumerate(self.addrs):
            nxt = self.addrs[idx + 1] if idx + 1 < len(self.addrs) else text_hi
            self.sizes[a] = nxt - a

    def find(self, terms: tuple[str, ...]) -> list[tuple[int, int, str]]:
        hits: list[tuple[int, int, str]] = []
        for a in self.addrs:
            for nm in self.by_addr[a]:
                if all(t in nm for t in terms):
                    hits.append((a, self.sizes[a], nm))
                    break
        return hits

    def wels_init_table_x64(self, addr: int) -> dict[int, str]:
        """Extract [rdi + off] = target_sym_name from macOS x86_64 WelsInitEncodingFuncs."""
        sz = self.sizes[addr]
        raw = self.data[self.text_foff + (addr - self.text_lo) : self.text_foff + (addr - self.text_lo) + sz]
        md = Cs(CS_ARCH_X86, CS_MODE_64)
        md.detail = True
        cur_sym: str | None = None
        table: dict[int, str] = {}
        for insn in md.disasm(raw, addr):
            if (
                insn.mnemonic == "lea"
                and len(insn.operands) == 2
                and insn.operands[1].type == X86_OP_MEM
                and insn.operands[1].mem.base == X86_REG_RIP
            ):
                dst = insn.address + insn.size + insn.operands[1].mem.disp
                cur_sym = self.by_addr[dst][0] if dst in self.by_addr else None
            elif (
                insn.mnemonic == "mov"
                and cur_sym is not None
                and len(insn.operands) == 2
                and insn.operands[0].type == X86_OP_MEM
            ):
                disp = insn.operands[0].mem.disp
                if 0x300 <= disp <= 0x400:
                    table[disp] = cur_sym
        return table

    def count_calls_x64(self, addr: int) -> tuple[int, list[str]]:
        """Return (call_or_tailjmp_count, callee_symbol_names) for macOS x86_64 function."""
        sz = self.sizes[addr]
        raw = self.data[self.text_foff + (addr - self.text_lo) : self.text_foff + (addr - self.text_lo) + sz]
        md = Cs(CS_ARCH_X86, CS_MODE_64)
        md.detail = True
        callees: list[str] = []
        for insn in md.disasm(raw, addr):
            if insn.mnemonic in ("call", "jmp") and insn.operands and insn.operands[0].type == X86_OP_IMM:
                dst = insn.operands[0].imm
                if not (addr <= dst < addr + sz):
                    callees.append(self.by_addr[dst][0] if dst in self.by_addr else f"stub_{dst:#x}")
        return len(callees), callees


class AndroidSymbols:
    """Minimal ELF64 .symtab reader for Android arm64 libgraphwarrust.so."""

    def __init__(self, path: Path) -> None:
        _require(path.is_file(), f"Missing Android binary: {path}")
        b = path.read_bytes()
        e_shoff = struct.unpack_from("<Q", b, 40)[0]
        e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", b, 58)
        shstr_off = struct.unpack_from("<Q", b, e_shoff + e_shstrndx * e_shentsize + 24)[0]
        secs: dict[str, tuple[int, int, int, int]] = {}
        for i in range(e_shnum):
            off = e_shoff + i * e_shentsize
            sh_name, _, _, sh_addr, sh_offset, sh_size, _, _, _, sh_entsize = struct.unpack_from(
                "<IIQQQQIIQQ", b, off
            )
            end = b.index(b"\x00", shstr_off + sh_name)
            secs[b[shstr_off + sh_name : end].decode("ascii", "replace")] = (
                sh_addr,
                sh_offset,
                sh_size,
                sh_entsize,
            )
        _, sym_o, sym_sz, sym_ent = secs[".symtab"]
        _, str_o, _, _ = secs[".strtab"]
        self.entries: list[tuple[int, int, str]] = []
        for i in range(sym_sz // sym_ent):
            st_name, st_info, _, _, st_value, st_size = struct.unpack_from("<IBBHQQ", b, sym_o + i * sym_ent)
            if (st_info & 0xF) == 2 and st_size > 0:
                end = b.index(b"\x00", str_o + st_name)
                self.entries.append((st_value, st_size, b[str_o + st_name : end].decode("ascii", "replace")))

    def find(self, terms: tuple[str, ...]) -> list[tuple[int, int, str]]:
        return [(a, sz, nm) for a, sz, nm in self.entries if all(t in nm for t in terms)]


class WindowsPeProbe:
    """Direct string/marker probe for Windows x86_64 graphwarrust-2.0.60.dll."""

    def __init__(self, path: Path) -> None:
        _require(path.is_file(), f"Missing Windows PE binary: {path}")
        self.data = path.read_bytes()
        _require(self.data[:2] == b"MZ", "Invalid Windows PE magic")

    def find_marker(self, needle: bytes) -> int:
        idx = self.data.find(needle)
        _require(idx != -1, f"Windows PE missing expected marker {needle!r}")
        return idx


# ---------------------------------------------------------------------------
# Per-row verification specifications (all 36 E_other targets)
# ---------------------------------------------------------------------------

def _has_loc(elf: LinuxElf, fn_va: int, substr: str) -> bool:
    return any(substr in loc for loc in elf.analyze_fn(fn_va)["locs"])


def _has_ro(elf: LinuxElf, fn_va: int, needle: bytes) -> bool:
    return any(needle in blob for blob in elf.analyze_fn(fn_va)["ro_blobs"])


def _has_got_target(elf: LinuxElf, fn_va: int, target_va: int) -> bool:
    return any(t == target_va for _, t in elf.analyze_fn(fn_va)["got_calls"])


def _verify_all_36(
    elf: LinuxElf,
    mac_x64: MachoSymbols,
    mac_arm: MachoSymbols,
    and_arm: AndroidSymbols,
    win_pe: WindowsPeProbe,
) -> list[dict[str, str]]:
    """Run direct 5-platform binary proofs for all 36 E_other FDEs and build rows."""
    # Pre-verify shared cross-platform structural tables (WelsInitEncodingFuncs 1-to-1 offset map)
    linux_wels_tbl = elf.wels_init_table(0x73A2C0)
    mac_wels_hits = mac_x64.find(("WelsInitEncodingFuncs",))
    _require(len(mac_wels_hits) == 1, f"Expected 1 macOS x86_64 WelsInitEncodingFuncs, got {len(mac_wels_hits)}")
    mac_wels_tbl = mac_x64.wels_init_table_x64(mac_wels_hits[0][0])
    _require(len(linux_wels_tbl) >= 20, f"Expected >=20 WelsInitEncodingFuncs slots on Linux, got {len(linux_wels_tbl)}")
    _require(
        set(linux_wels_tbl.keys()) == set(mac_wels_tbl.keys()),
        "Linux 0x73a2c0 and macOS x86_64 WelsInitEncodingFuncs struct offset sets differ",
    )

    # Pre-verify Linux panic::Location anchor functions used by call-graph chains
    _require(_has_loc(elf, 0x3BDF00, "serde_json-1.0.121/src/ser.rs"), "0x3bdf00 missing serde_json ser.rs Location")
    _require(_has_loc(elf, 0x3E73A0, "serde-1.0.204/src/ser/impls.rs"), "0x3e73a0 missing serde ser/impls.rs Location")
    _require(_has_loc(elf, 0x3CD650, "chrono-0.4.38/src/format/formatting.rs"), "0x3cd650 missing chrono formatting.rs Location")
    _require(_has_loc(elf, 0x4ED670, "regex-automata-0.4.7/src/util/pool.rs"), "0x4ed670 missing regex-automata pool.rs Location")
    _require(_has_loc(elf, 0x4ED670, "src/math_function.rs"), "0x4ed670 missing src/math_function.rs Location")
    _require(_has_loc(elf, 0x50A080, "hound-3.5.1/src/read.rs"), "0x50a080 missing hound read.rs Location")
    _require(_has_loc(elf, 0x3E9640, "std/src/sync/mpmc/waker.rs"), "0x3e9640 missing std mpmc/waker.rs Location")
    _require(_has_loc(elf, 0x672DD0, "once_cell-1.19.0/src/imp_std.rs"), "0x672dd0 missing once_cell imp_std.rs Location")
    _require(_has_loc(elf, 0x55DE70, "reqwest-0.12.5/src/async_impl/client.rs"), "0x55de70 missing reqwest client.rs Location")
    _require(_has_loc(elf, 0x6720A0, "tracing-core-0.1.32/src/callsite.rs"), "0x6720a0 missing tracing-core callsite.rs Location")
    _require(_has_loc(elf, 0x6B0A20, "unicode-normalization-0.1.23/src/decompose.rs"), "0x6b0a20 missing unicode-normalization Location")
    _require(_has_loc(elf, 0x6B11A0, "unicode-normalization-0.1.23/src/decompose.rs"), "0x6b11a0 missing unicode-normalization Location")
    _require(_has_loc(elf, 0x6AEF10, "unicode-normalization-0.1.23/src/decompose.rs"), "0x6aef10 missing unicode-normalization Location")
    _require(_has_loc(elf, 0x6AEC80, "unicode-normalization-0.1.23/src/decompose.rs"), "0x6aec80 missing unicode-normalization Location")
    _require(_has_loc(elf, 0x6AE880, "idna-0.5.0/src/uts46.rs"), "0x6ae880 missing idna uts46.rs Location")
    _require(_has_loc(elf, 0x6B03C0, "idna-0.5.0/src/punycode.rs"), "0x6b03c0 missing idna punycode.rs Location")
    _require(_has_loc(elf, 0x6ADDB0, "idna-0.5.0/src/uts46.rs"), "0x6addb0 missing idna uts46.rs Location")
    _require(_has_loc(elf, 0x6AC4A0, "core/src/str/pattern.rs"), "0x6ac4a0 missing core str/pattern.rs Location")
    _require(_has_loc(elf, 0x73A3F0, "minimp4/src/writer.rs"), "0x73a3f0 missing minimp4 writer.rs Location")
    _require(_has_loc(elf, 0x885750, "anstream-0.6.15/src/adapter/strip.rs"), "0x885750 missing anstream strip.rs Location")

    rows: list[dict[str, str]] = []

    def add_row(
        va: int,
        bucket: str,
        old_fam: str,
        overturned: bool,
        cls: str,
        sub: str,
        resolved_fam: str,
        sym: str,
        lin_ev: str,
        xplat: str,
    ) -> None:
        sz, sha16 = elf.fde_info(va)
        rows.append({
            "addr": f"{va:#x}",
            "bucket": bucket,
            "fde_size": str(sz),
            "fde_sha256_16": sha16,
            "old_preclass_family": old_fam,
            "preclass_overturned": "true" if overturned else "false",
            "verdict": "resolved",
            "proposed_cls": cls,
            "proposed_sub": sub,
            "inner_certainty": "unique",
            "evidence_grade": "观测",
            "src_gap": "-",
            "resolved_family": resolved_fam,
            "concrete_symbol": sym,
            "linux_evidence": lin_ev,
            "xplat_witnesses": xplat,
        })

    # 1. 0x3cbab0: serde_json Compound::serialize_field::<SocketAddr>
    fn = elf.analyze_fn(0x3CBAB0)
    _require(0x3BDF00 in fn["direct_calls"] and 0x3E73A0 in fn["tail_jmps"], "0x3cbab0 missing serde_json/SocketAddr calls")
    _require({0x5060D0, 0x511DE0}.issubset(elf._direct_callers[0x3CBAB0]), "0x3cbab0 callers mismatch")
    _require(_has_ro(elf, 0x3E73A0, b"must be valid UTF-8"), "0x3e73a0 missing SocketAddr UTF-8 marker")
    _require(_has_ro(elf, 0x511DE0, b"game_address"), "0x511de0 missing game_address key")
    ma_hit = mac_arm.find(("10serde_json", "15serialize_entry", "10SocketAddr"))
    _require(len(ma_hit) == 1, "macOS arm64 missing serialize_entry<str, SocketAddr>")
    mx_ser = mac_x64.find(("10SocketAddr", "9Serialize9serialize"))
    _require(len(mx_ser) >= 1, "macOS x86_64 missing SocketAddr::serialize")
    add_row(
        0x3CBAB0, "G3", "serde_json", False, "na:other", "spec:serde-json", "serde_json",
        "<serde_json::ser::Compound<&mut alloc::vec::Vec<u8>, serde_json::ser::CompactFormatter> as serde::ser::SerializeStruct>::serialize_field::<core::net::socket_addr::SocketAddr>",
        "call 0x3bdf00(serde_json/ser.rs); tailjmp 0x3e73a0(serde/ser/impls.rs SocketAddr::serialize); callers 0x5060d0(GameInfo.address),0x511de0(GameRemovedEvent.game_address)",
        f"mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B serialize_entry<str,SocketAddr>); mac_x64_callee={mx_ser[0][0]:#x}(SocketAddr::serialize)",
    )

    # 2. 0x3cbb80: serde_json Compound::serialize_field::<bool>
    fn = elf.analyze_fn(0x3CBB80)
    _require(0x3BDF00 in fn["direct_calls"], "0x3cbb80 missing 0x3bdf00 call")
    _require({0x2C, 0x3A, 0x65757274, 0x736C6166}.issubset(fn["imms"]), "0x3cbb80 missing ','/':'/'true'/'fals' immediates")
    _require({0x5060D0, 0x50CA30, 0x50E420, 0x511A20}.issubset(elf._direct_callers[0x3CBB80]), "0x3cbb80 callers mismatch")
    mx_hit = mac_x64.find(("10serde_json", "15serialize_fieldbE"))
    ma_hit = mac_arm.find(("10serde_json", "15serialize_entryebE"))
    _require(len(mx_hit) == 1 and len(ma_hit) == 1, "macOS missing serialize_field/entry<bool>")
    add_row(
        0x3CBB80, "G4", "serde_json", False, "na:other", "spec:serde-json", "serde_json",
        "<serde_json::ser::Compound<&mut alloc::vec::Vec<u8>, serde_json::ser::CompactFormatter> as serde::ser::SerializeStruct>::serialize_field::<bool>",
        "call 0x3bdf00(serde_json/ser.rs); imms 0x2c(','),0x3a(':'),0x65757274('true'),0x736c6166('fals')+0x65('e'); callers 0x5060d0,0x50ca30,0x50e420,0x511a20",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B)",
    )

    # 3. 0x3cbdb0: serde_json Compound::serialize_field::<GameInfo>
    fn = elf.analyze_fn(0x3CBDB0)
    _require(0x3BDF00 in fn["direct_calls"] and 0x5060D0 in fn["tail_jmps"], "0x3cbdb0 missing 0x3bdf00/0x5060d0")
    _require(0x50FF30 in elf._direct_callers[0x3CBDB0], "0x3cbdb0 missing caller 0x50ff30")
    _require(_has_ro(elf, 0x5060D0, b"room_name") and _has_ro(elf, 0x50FF30, b"game_info"), "0x5060d0/0x50ff30 missing GameInfo keys")
    mx_gi = mac_x64.find(("8GameInfo", "9Serialize9serialize"))
    _require(len(mx_gi) >= 1, "macOS x86_64 missing GameInfo::serialize")
    add_row(
        0x3CBDB0, "G3", "serde_json", False, "na:other", "spec:serde-json", "serde_json",
        "<serde_json::ser::Compound<&mut alloc::vec::Vec<u8>, serde_json::ser::CompactFormatter> as serde::ser::SerializeStruct>::serialize_field::<graphwarrust::graphwar_game_info::GameInfo>",
        "call 0x3bdf00(serde_json/ser.rs); tailjmp 0x5060d0(GameInfo::serialize refs 'room_name','locked'); caller 0x50ff30(GameInfoEvent refs 'game_info')",
        f"mac_x64_callee={mx_gi[0][0]:#x}(GameInfo::serialize; caller inlined Compound wrapper)",
    )

    # 4. 0x3cc260: serde_json Compound::serialize_field::<GraphwarGameState>
    fn = elf.analyze_fn(0x3CC260)
    _require(0x3BDF00 in fn["direct_calls"] and 0x46F020 in fn["tail_jmps"], "0x3cc260 missing 0x3bdf00/0x46f020")
    _require({0x5060D0, 0x512E50}.issubset(elf._direct_callers[0x3CC260]), "0x3cc260 callers mismatch")
    _require(_has_ro(elf, 0x512E50, b"game_state"), "0x512e50 missing game_state key")
    ma_hit = mac_arm.find(("10serde_json", "15serialize_entry", "17GraphwarGameState"))
    _require(len(ma_hit) == 1, "macOS arm64 missing serialize_entry<str, GraphwarGameState>")
    add_row(
        0x3CC260, "G3", "serde_json", False, "na:other", "spec:serde-json", "serde_json",
        "<serde_json::ser::Compound<&mut alloc::vec::Vec<u8>, serde_json::ser::CompactFormatter> as serde::ser::SerializeStruct>::serialize_field::<graphwarrust::graphwar_game_state_manager::GraphwarGameState>",
        "call 0x3bdf00(serde_json/ser.rs); tailjmp 0x46f020(GraphwarGameState::serialize); callers 0x5060d0(GameInfo),0x512e50(GameStateInfoEvent refs 'game_state')",
        f"mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B serialize_entry<str,GraphwarGameState>)",
    )

    # 5. 0x3cc330: serde_json Compound::serialize_entry::<str, u8>
    fn = elf.analyze_fn(0x3CC330)
    _require(0x3BDF00 in fn["direct_calls"], "0x3cc330 missing 0x3bdf00 call")
    _require(_has_ro(elf, 0x3CC330, b"00010203040506070809101112131415"), "0x3cc330 missing itoa digit table")
    _require(any(i.mnemonic == "movzx" and "byte ptr" in i.op_str for i in fn["insns"]), "0x3cc330 missing u8 movzx byte load")
    _require(0x464C00 in elf._direct_callers[0x3CC330] and _has_ro(elf, 0x464C00, b"rgb"), "0x3cc330 missing GraphwarColor caller")
    mx_hit = mac_x64.find(("10serde_json", "15serialize_entryehE"))
    ma_hit = mac_arm.find(("10serde_json", "15serialize_entryehE"))
    wp = win_pe.find_marker(b"00010203040506070809101112131415")
    _require(len(mx_hit) == 1 and len(ma_hit) == 1, "macOS missing serialize_entry<str, u8>")
    add_row(
        0x3CC330, "G4", "serde_json", False, "na:other", "spec:serde-json", "serde_json",
        "<serde_json::ser::Compound<&mut alloc::vec::Vec<u8>, serde_json::ser::CompactFormatter> as serde::ser::SerializeMap>::serialize_entry::<str, u8>",
        "call 0x3bdf00; movzx u8 byte load + itoa table '00010203...'; caller 0x464c00(GraphwarColor::serialize r/g/b x3)",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); win_pe_itoa={wp:#x}",
    )

    # 6. 0x3e7310: <serde_json::error::Error as serde::de::Error>::unknown_variant
    fn = elf.analyze_fn(0x3E7310)
    _require(_has_ro(elf, 0x3E7310, b"unknown variant `"), "0x3e7310 missing unknown variant string")
    _require(_has_ro(elf, 0x3E7310, b", there are no variants"), "0x3e7310 missing no-variants string")
    _require(0x3E7710 in fn["direct_calls"] and len(elf._direct_callers[0x3E7310]) >= 8, "0x3e7310 callers/callee mismatch")
    mx_hit = mac_x64.find(("10serde_json", "15unknown_variant"))
    ma_hit = mac_arm.find(("10serde_json", "15unknown_variant"))
    an_hit = and_arm.find(("15unknown_variant",))
    wp = win_pe.find_marker(b"unknown variant `")
    _require(len(mx_hit) == 1 and len(ma_hit) == 1 and len(an_hit) == 1, "xplat missing unknown_variant")
    add_row(
        0x3E7310, "G3", "serde_json", False, "na:other", "spec:serde-json", "serde_json",
        "<serde_json::error::Error as serde::de::Error>::unknown_variant",
        f"rodata 'unknown variant `' + ', there are no variants' + ', expected '; call 0x3e7710; {len(elf._direct_callers[0x3E7310])} derive(Deserialize) callers",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B); win_pe_str={wp:#x}",
    )

    # 7. 0x41c720: chrono::format::formatting::OffsetFormat::format::<String>
    fn = elf.analyze_fn(0x41C720)
    _require(0x3CD650 in elf._direct_callers[0x41C720], "0x41c720 missing caller 0x3cd650")
    _require({0x3A, 0x5A, 0x30, 0x3C}.issubset(fn["imms"]), "0x41c720 missing offset-format immediates ':'/'Z'/'0'/60")
    mx_hit = mac_x64.find(("12OffsetFormat6format",))
    ma_hit = mac_arm.find(("12OffsetFormat6format",))
    an_hit = and_arm.find(("OffsetFormat", "6format"))
    wp = win_pe.find_marker(b"chrono-0.4.38")
    _require(len(mx_hit) == 1 and len(ma_hit) == 1 and len(an_hit) == 1, "xplat missing OffsetFormat::format")
    add_row(
        0x41C720, "G6", "chrono_fmt", False, "na:other", "third-party", "chrono",
        "chrono::format::formatting::OffsetFormat::format::<alloc::string::String>",
        "called 6x by 0x3cd650(chrono-0.4.38/src/format/formatting.rs:210,213,571); imms 0x3a(':'),0x5a('Z'),0x30('0'),60",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B); win_pe_crate={wp:#x}",
    )

    # 8. 0x501970: OVERTURN unattributed -> drop_in_place<regex_automata::meta::regex::Cache>
    fn = elf.analyze_fn(0x501970)
    _require(0x5013B0 in elf._direct_callers[0x501970], "0x501970 missing caller 0x5013b0")
    _require(0x501560 in elf._direct_callers[0x5013B0] and 0x4ED670 in elf._direct_callers[0x501560], "0x501970 broken Pool->Regex->math_function chain")
    _require(
        _has_got_target(elf, 0x501970, 0x7A2950)
        and _has_got_target(elf, 0x501970, 0x528070)
        and {0x5020C0, 0x5015F0, 0x5024D0, 0x502070, 0x94B340}.issubset(set(fn["direct_calls"]))
        and fn["direct_calls"].count(0x5015F0) == 4 and fn["tail_jmps"].count(0x5015F0) == 1,
        "0x501970 missing meta::regex::Cache drop topology",
    )
    mx_hit = [h for h in mac_x64.find(("drop_glue", "regex_automata", "4meta5regex5Cache")) if "UnsafeCell" not in h[2] and "3Box" not in h[2] and "3Vec" not in h[2] and "4Pool" not in h[2]]
    ma_hit = [h for h in mac_arm.find(("drop_glue", "regex_automata", "4meta5regex5Cache")) if "UnsafeCell" not in h[2] and "3Box" not in h[2] and "3Vec" not in h[2] and "4Pool" not in h[2]]
    an_hit = [h for h in and_arm.find(("55drop_in_place$LT$regex_automata..meta..regex..Cache$GT$",))]
    wp = win_pe.find_marker(b"regex-automata")
    _require(len(mx_hit) >= 1 and len(ma_hit) >= 1 and len(an_hit) >= 1, "xplat missing meta::regex::Cache drop")
    mx_ncalls, mx_callees = mac_x64.count_calls_x64(mx_hit[0][0])
    lin_ncalls = len(fn["direct_calls"]) + len(fn["tail_jmps"]) + len(fn["got_calls"])
    _require(lin_ncalls == mx_ncalls == 19, f"0x501970 call count {lin_ncalls} != macOS {mx_ncalls}")
    _require(any("hybrid3dfa5Cache" in c for c in mx_callees) and any("11PikeVMCache" in c for c in mx_callees), "macOS Cache callees mismatch")
    add_row(
        0x501970, "G4", "unattributed", True, "na:other", "drop-glue", "regex_automata",
        "core::ptr::drop_in_place<regex_automata::meta::regex::Cache>",
        "OVERTURNED unattributed: 19-call drop topology (GroupInfoInner Arc 0x7a2950, __rust_dealloc 0x528070, PikeVMCache 0x5020c0, hybrid::dfa::Cache 0x5015f0 (4 call sites + 1 tail jump across normal and cleanup paths), BoundedBacktrackerCache 0x5024d0, HybridCache 0x502070); chain 0x501970<-0x5013b0(Pool)<-0x501560(Regex)<-0x4ed670(regex-automata/pool.rs+math_function.rs)",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B,19-call match); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B); win_pe_crate={wp:#x}",
    )

    # 9-11. 0x509a90, 0x509be0, 0x509f40: hound::read::WavReader<&&[u8]>::read_wave_format_{pcm,extensible,ieee_float}
    hound_specs = [
        (0x509A90, "G4", b"bits per sample is not 8 or 16", "20read_wave_format_pcm", "hound::read::WavReader<&&[u8]>::read_wave_format_pcm"),
        (0x509BE0, "G5", b"unexpected WAVEFORMATEXTENSIBLE size", "27read_wave_format_extensible", "hound::read::WavReader<&&[u8]>::read_wave_format_extensible"),
        (0x509F40, "G4", b"bits per sample is not 32", "27read_wave_format_ieee_float", "hound::read::WavReader<&&[u8]>::read_wave_format_ieee_float"),
    ]
    for va, bkt, needle, sym_tok, full_sym in hound_specs:
        _require(0x50A080 in elf._direct_callers[va], f"{va:#x} missing hound caller 0x50a080")
        _require(_has_ro(elf, va, needle), f"{va:#x} missing rodata {needle!r}")
        mx_hit = mac_x64.find((sym_tok,))
        ma_hit = mac_arm.find((sym_tok,))
        an_hit = and_arm.find((sym_tok,))
        wp = win_pe.find_marker(needle)
        _require(len(mx_hit) == 1 and len(ma_hit) == 1 and len(an_hit) == 1, f"xplat missing {sym_tok}")
        add_row(
            va, bkt, "hound_wav", False, "na:other", "third-party", "hound", full_sym,
            f"caller 0x50a080(hound-3.5.1/src/read.rs:600,615); rodata {needle.decode('ascii')!r}",
            f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B); win_pe_str={wp:#x}",
        )

    # 12. 0x50b7d0: OVERTURN minimp4_flate2 -> <alloc::vec::drain::Drain<std::sync::mpmc::waker::Entry> as Drop>::drop
    fn = elf.analyze_fn(0x50B7D0)
    _require(elf._direct_callers[0x50B7D0] == {0x3E9520}, "0x50b7d0 caller must be 0x3e9520")
    _require(0x3E9640 in elf._direct_callers[0x3E9520], "0x3e9520 missing std/sync/mpmc/waker.rs caller 0x3e9640")
    _require(0x509280 in fn["direct_calls"] and 0x94B340 in fn["direct_calls"] and "memmove" in fn["ext_calls"], "0x50b7d0 missing Drain::drop callees")
    _require(any("0x18" in i.op_str for i in elf.analyze_fn(0x3E9520)["insns"]), "0x3e9520 missing 24B Entry stride")
    mx_hit = [h for h in mac_x64.find(("5Drain", "5waker5Entry", "4Drop4drop")) if "DropGuard" not in h[2]]
    ma_hit = [h for h in mac_arm.find(("5Drain", "5waker5Entry", "4Drop4drop")) if "DropGuard" not in h[2]]
    _require(len(mx_hit) >= 1 and len(ma_hit) >= 1, "macOS missing Drain<mpmc::waker::Entry>::drop")
    add_row(
        0x50B7D0, "G4", "minimp4_flate2", True, "na:std-mono", "spec-std", "std_alloc_vec_drain",
        "<alloc::vec::drain::Drain<std::sync::mpmc::waker::Entry> as core::ops::drop::Drop>::drop",
        "OVERTURNED minimp4_flate2->na:std-mono: sole caller 0x3e9520(24B mpmc::waker::Entry loop <- 0x3e9640 std/src/sync/mpmc/waker.rs); calls memmove, 0x509280(DropGuard), _Unwind_Resume",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B)",
    )

    # 13. 0x531f00: OVERTURN unattributed -> drop_in_place<rustls::msgs::handshake::ServerExtension>
    fn = elf.analyze_fn(0x531F00)
    _require(0x5340E0 in elf._direct_callers[0x531F00], "0x531f00 missing caller 0x5340e0")
    _require(0x532120 in fn["direct_calls"] and _has_got_target(elf, 0x531F00, 0x528070), "0x531f00 missing EchConfigPayload/dealloc callees")
    _require(len(fn["ro_vas"]) >= 1, "0x531f00 missing jump table in .rodata")
    mx_hit = [h for h in mac_x64.find(("drop_glue", "15ServerExtension")) if "3Vec" not in h[2]]
    ma_hit = [h for h in mac_arm.find(("drop_glue", "15ServerExtension")) if "3Vec" not in h[2]]
    an_hit = and_arm.find(("61drop_in_place$LT$rustls..msgs..handshake..ServerExtension$GT$",))
    _require(len(mx_hit) >= 1 and len(ma_hit) >= 1 and len(an_hit) >= 1, "xplat missing ServerExtension drop")
    mx_ncalls, mx_callees = mac_x64.count_calls_x64(mx_hit[0][0])
    _require(any("16EchConfigPayload" in c for c in mx_callees), "macOS ServerExtension missing EchConfigPayload callee")
    add_row(
        0x531F00, "G4", "unattributed", True, "na:other", "drop-glue", "rustls",
        "core::ptr::drop_in_place<rustls::msgs::handshake::ServerExtension>",
        "OVERTURNED unattributed: .rodata enum jump table + call 0x532120(EchConfigPayload drop) + tailjmp __rust_dealloc(0x528070); caller 0x5340e0(Vec<ServerExtension> drop)",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B,{mx_ncalls}-call match); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B)",
    )

    # 14. 0x595320: OVERTURN unattributed -> drop_in_place<reqwest::tls::TlsBackend>
    fn = elf.analyze_fn(0x595320)
    _require(0x596110 in elf._direct_callers[0x595320], "0x595320 missing caller 0x596110")
    _require(
        _has_got_target(elf, 0x595320, 0x528070)
        and _has_got_target(elf, 0x595320, 0x60B5D0)
        and _has_got_target(elf, 0x595320, 0x60BA80)
        and _has_got_target(elf, 0x595320, 0x60B930)
        and 0x596B90 in fn["tail_jmps"]
        and 0x596B90 in fn["direct_calls"],
        "0x595320 missing TlsBackend drop topology",
    )
    mx_hit = mac_x64.find(("drop_glue", "7reqwest3tls10TlsBackend"))
    ma_hit = mac_arm.find(("drop_glue", "7reqwest3tls10TlsBackend"))
    an_hit = and_arm.find(("drop_in_place$LT$reqwest..tls..TlsBackend$GT$",))
    _require(len(mx_hit) >= 1 and len(ma_hit) >= 1 and len(an_hit) >= 1, "xplat missing TlsBackend drop")
    mx_ncalls, mx_callees = mac_x64.count_calls_x64(mx_hit[0][0])
    lin_ncalls = len(fn["direct_calls"]) + len(fn["tail_jmps"]) + len(fn["got_calls"])
    _require(lin_ncalls == 22 and mx_ncalls == 23, f"0x595320 call counts unexpected: linux={lin_ncalls}, macOS={mx_ncalls}")
    _require(
        any("14CryptoProvider" in c for c in mx_callees)
        and any("16CompressionCache" in c for c in mx_callees)
        and any("18ResolvesServerCert" in c for c in mx_callees)
        and any("7EchMode" in c for c in mx_callees),
        "macOS TlsBackend callees mismatch",
    )
    add_row(
        0x595320, "G5", "unattributed", True, "na:other", "drop-glue", "reqwest",
        "core::ptr::drop_in_place<reqwest::tls::TlsBackend>",
        "OVERTURNED unattributed: 22-call drop topology (__rust_dealloc, Arc drop_slows 0x60b5d0/0x60ba80/0x60b930, tailjmp+unwind 0x596b90 Option<EchMode>); caller 0x596110",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B,{mx_ncalls}-call topology match); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B)",
    )

    # 15. 0x59bca0: OVERTURN unattributed -> drop_in_place<rustls::quic::Quic>
    fn = elf.analyze_fn(0x59BCA0)
    _require(0x59C8A0 in elf._direct_callers[0x59BCA0], "0x59bca0 missing caller 0x59c8a0")
    _require(
        _has_got_target(elf, 0x59BCA0, 0x528070)
        and _has_got_target(elf, 0x59BCA0, 0x618910)
        and 0x59CE20 in fn["direct_calls"]
        and 0x94B340 in fn["direct_calls"],
        "0x59bca0 missing rustls::quic::Quic drop topology",
    )
    mx_hit = mac_x64.find(("drop_glue", "6rustls4quic4QuicE"))
    ma_hit = mac_arm.find(("drop_glue", "6rustls4quic4QuicE"))
    an_hit = and_arm.find(("drop_in_place$LT$rustls..quic..Quic$GT$",))
    _require(len(mx_hit) >= 1 and len(ma_hit) >= 1 and len(an_hit) >= 1, "xplat missing rustls::quic::Quic drop")
    mx_ncalls, mx_callees = mac_x64.count_calls_x64(mx_hit[0][0])
    _require(any("8OkmBlock" in c for c in mx_callees) and any("7Secrets" in c for c in mx_callees), "macOS Quic callees mismatch")
    add_row(
        0x59BCA0, "G5", "unattributed", True, "na:other", "drop-glue", "rustls",
        "core::ptr::drop_in_place<rustls::quic::Quic>",
        "OVERTURNED unattributed: 15-call drop topology (__rust_dealloc, OkmBlock::drop 0x618910 x7, Option<quic::Secrets> 0x59ce20 x2, _Unwind_Resume); caller 0x59c8a0",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B,{mx_ncalls}-call match); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B)",
    )

    # 16. 0x672ec0: once_cell::imp::initialize_or_wait
    fn = elf.analyze_fn(0x672EC0)
    _require(0x9BC9D0 in elf.ptr_slots[0x672EC0], "0x672ec0 missing GOT 0x9bc9d0")
    _require({0x54BD40, 0x671F20}.issubset(elf._got_callers[0x672EC0]), "0x672ec0 missing GOT callers")
    _require(0x55DE70 in elf._direct_callers[0x54BD40] and 0x6720A0 in elf._direct_callers[0x671F20], "0x672ec0 caller chain broken")
    _require(_has_got_target(elf, 0x672EC0, 0x672DD0), "0x672ec0 missing once_cell Guard::drop callee 0x672dd0")
    mx_hit = mac_x64.find(("9once_cell3imp18initialize_or_wait",))
    ma_hit = mac_arm.find(("9once_cell3imp18initialize_or_wait",))
    an_hit = and_arm.find(("once_cell", "18initialize_or_wait"))
    wp = win_pe.find_marker(b"once_cell-1.19.0")
    _require(len(mx_hit) == 1 and len(ma_hit) == 1 and len(an_hit) == 1, "xplat missing once_cell::imp::initialize_or_wait")
    add_row(
        0x672EC0, "G4", "once_cell", False, "na:other", "third-party", "once_cell",
        "once_cell::imp::initialize_or_wait",
        "GOT 0x9bc9d0 <- 0x54bd40(<-0x55de70 reqwest/client.rs),0x671f20(<-0x6720a0 tracing-core/callsite.rs); calls 0x672dd0(once_cell-1.19.0/src/imp_std.rs:155,161)",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B); win_pe_crate={wp:#x}",
    )

    # 17-19. 0x6a8410, 0x6a8540, 0x6a8670: OVERTURN other_crate -> core::slice::sort::stable::driftsort_main (na:std-mono)
    # Disambiguate 0x6a8410 (Chars) vs 0x6a8540 (uts46::Mapper) via 0x6ae880 (uts46.rs) call edge in 0x6aef10 vs absence in 0x6b0a20!
    _require(_has_got_target(elf, 0x6AEF10, 0x6AE880), "0x6aef10 must call 0x6ae880 (uts46::Mapper::next)")
    _require(not _has_got_target(elf, 0x6B0A20, 0x6AE880), "0x6b0a20 must NOT call 0x6ae880")
    driftsort_specs = [
        (
            0x6A8410, 0x9BDFB0, {0x6B0A20, 0x6B11A0}, 0x6A95B0,
            ("14driftsort_main", "14Decompositions", "5Chars"),
            "core::slice::sort::stable::driftsort_main<(u8, char), <[(u8, char)]>::sort_by_key<u8, unicode_normalization::decompose::Decompositions<core::str::iter::Chars>::sort_pending::{closure#0}>::{closure#0}, alloc::vec::Vec<(u8, char)>>",
            "OVERTURNED other_crate->na:std-mono: GOT 0x9bdfb0 <- 0x6b0a20,0x6b11a0(unicode-normalization/decompose.rs, no uts46::Mapper call); calls __rust_alloc, 0x6a95b0, __rust_dealloc",
        ),
        (
            0x6A8540, 0x9BDFB8, {0x6AEC80, 0x6AEF10}, 0x6A88D0,
            ("14driftsort_main", "14Decompositions", "6Mapper"),
            "core::slice::sort::stable::driftsort_main<(u8, char), <[(u8, char)]>::sort_by_key<u8, unicode_normalization::decompose::Decompositions<idna::uts46::Mapper>::sort_pending::{closure#0}>::{closure#0}, alloc::vec::Vec<(u8, char)>>",
            "OVERTURNED other_crate->na:std-mono: GOT 0x9bdfb8 <- 0x6aec80,0x6aef10(unicode-normalization/decompose.rs + calls 0x6ae880 idna/uts46.rs Mapper::next); calls __rust_alloc, 0x6a88d0, __rust_dealloc",
        ),
        (
            0x6A8670, 0x9BDFC0, {0x6B03C0}, 0x6A8F10,
            ("14driftsort_main", "8punycode", "6decode"),
            "core::slice::sort::stable::driftsort_main<(usize, char), <[(usize, char)]>::sort_by_key<usize, idna::punycode::Decoder::decode::{closure#0}>::{closure#0}, alloc::vec::Vec<(usize, char)>>",
            "OVERTURNED other_crate->na:std-mono: GOT 0x9bdfc0 <- 0x6b03c0(idna-0.5.0/src/punycode.rs); calls __rust_alloc, 0x6a8f10, __rust_dealloc",
        ),
    ]
    an_ds = and_arm.find(("14driftsort_main",))
    _require(len(an_ds) >= 3, "Android missing driftsort_main instances")
    for va, slot, exp_callers, sort_callee, mterms, full_sym, lin_ev in driftsort_specs:
        fn = elf.analyze_fn(va)
        _require(slot in elf.ptr_slots[va], f"{va:#x} missing GOT slot {slot:#x}")
        _require(exp_callers.issubset(elf._got_callers[va]), f"{va:#x} GOT callers mismatch")
        _require(sort_callee in fn["direct_calls"] and _has_got_target(elf, va, 0x528060) and _has_got_target(elf, va, 0x528070), f"{va:#x} missing sort/alloc callees")
        mx_hit = mac_x64.find(mterms)
        ma_hit = mac_arm.find(mterms)
        _require(len(mx_hit) == 1 and len(ma_hit) == 1, f"macOS missing {mterms}")
        add_row(
            va, "G4", "other_crate", True, "na:std-mono", "spec-sort", "core_slice_sort", full_sym, lin_ev,
            f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android_driftsort_family={len(an_ds)}x",
        )

    # 20. 0x6ae2c0: idna::uts46::Idna::to_ascii
    fn = elf.analyze_fn(0x6AE2C0)
    _require(0x9BDF68 in elf.ptr_slots[0x6AE2C0] and 0x6AE480 in elf._got_callers[0x6AE2C0], "0x6ae2c0 GOT/caller mismatch")
    _require(_has_got_target(elf, 0x6AE2C0, 0x6ADDB0) and 0x6AC4A0 in fn["direct_calls"], "0x6ae2c0 missing uts46/pattern callees")
    mx_hit = mac_x64.find(("4idna5uts46", "4Idna8to_ascii"))
    ma_hit = mac_arm.find(("4idna5uts46", "4Idna8to_ascii"))
    an_hit = and_arm.find(("4idna5uts464Idna8to_ascii",))
    wp = win_pe.find_marker(b"idna-0.5.0")
    _require(len(mx_hit) == 1 and len(ma_hit) == 1 and len(an_hit) == 1, "xplat missing Idna::to_ascii")
    add_row(
        0x6AE2C0, "G4", "other_crate", False, "na:other", "third-party", "idna",
        "idna::uts46::Idna::to_ascii",
        "GOT 0x9bdf68 <- 0x6ae480(Config::to_ascii); calls 0x6addb0(idna-0.5.0/src/uts46.rs:471) & 0x6ac4a0(core/str/pattern.rs)",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B); win_pe_crate={wp:#x}",
    )

    # 21. 0x6ae480: idna::uts46::Config::to_ascii
    fn = elf.analyze_fn(0x6AE480)
    _require(0x9BDF70 in elf.ptr_slots[0x6AE480] and 0x6A87A0 in elf._got_callers[0x6AE480], "0x6ae480 GOT/caller mismatch")
    _require(_has_got_target(elf, 0x6AE480, 0x6AE2C0) and _has_got_target(elf, 0x6AE480, 0x528060), "0x6ae480 missing Idna::to_ascii/alloc callees")
    mx_hit = mac_x64.find(("4idna5uts46", "6Config8to_ascii"))
    ma_hit = mac_arm.find(("4idna5uts46", "6Config8to_ascii"))
    an_hit = and_arm.find(("4idna5uts466Config8to_ascii",))
    _require(len(mx_hit) == 1 and len(ma_hit) == 1 and len(an_hit) == 1, "xplat missing Config::to_ascii")
    add_row(
        0x6AE480, "G4", "other_crate", False, "na:other", "third-party", "idna",
        "idna::uts46::Config::to_ascii",
        "GOT 0x9bdf70 <- 0x6a87a0(url::parser thunk); calls 0x6ae2c0(Idna::to_ascii) + __rust_alloc/__rust_dealloc",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B); win_pe_crate={wp:#x}",
    )

    # 22. 0x6b1790: unicode_normalization::normalize::compose
    fn = elf.analyze_fn(0x6B1790)
    _require(0x9BDFF0 in elf.ptr_slots[0x6B1790] and {0x6AEF10, 0x6B0A20}.issubset(elf._got_callers[0x6B1790]), "0x6b1790 GOT/callers mismatch")
    _require(not fn["direct_calls"] and not fn["got_calls"] and len(fn["ro_vas"]) >= 2, "0x6b1790 must be leaf with >=2 .rodata tables")
    mx_hit = mac_x64.find(("21unicode_normalization9normalize7compose",))
    ma_hit = mac_arm.find(("21unicode_normalization9normalize7compose",))
    an_hit = and_arm.find(("21unicode_normalization9normalize7compose",))
    wp = win_pe.find_marker(b"unicode-normalization-0.1.23")
    _require(len(mx_hit) == 1 and len(ma_hit) == 1 and len(an_hit) == 1, "xplat missing unicode_normalization::normalize::compose")
    add_row(
        0x6B1790, "G5", "other_crate", False, "na:other", "third-party", "unicode_normalization",
        "unicode_normalization::normalize::compose",
        "GOT 0x9bdff0 <- 0x6aef10,0x6b0a20(unicode-normalization-0.1.23/src/decompose.rs); leaf function reading 2 .rodata composition lookup tables",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B); win_pe_crate={wp:#x}",
    )

    # 23-27. 0x739a10, 0x739b60, 0x739d10, 0x73a130, 0x73a2c0: OVERTURN minimp4_flate2 -> openh264 (WelsEnc::*)
    wels_specs = [
        (0x739A10, "G4", 0x3C0, "WelsHadamardQuant2x2_c", "WelsEnc::WelsHadamardQuant2x2_c(short*, short, short, short*, short*)"),
        (0x739B60, "G4", 0x3D0, "WelsHadamardT4Dc_c", "WelsEnc::WelsHadamardT4Dc_c(short*, short*)"),
        (0x739D10, "G5", 0x378, "WelsDctT4_c", "WelsEnc::WelsDctT4_c(short*, unsigned char*, int, unsigned char*, int)"),
        (0x73A130, "G4", 0x388, "WelsCalculateSingleCtr4x4_c", "WelsEnc::WelsCalculateSingleCtr4x4_c(short*)"),
    ]
    for va, bkt, struct_off, sym_tok, full_sym in wels_specs:
        _require(linux_wels_tbl.get(struct_off) == va, f"0x73a2c0 [rdi+{struct_off:#x}] != {va:#x}")
        _require(sym_tok in mac_wels_tbl.get(struct_off, ""), f"macOS WelsInitEncodingFuncs [rdi+{struct_off:#x}] != {sym_tok}")
        mx_hit = mac_x64.find((sym_tok,))
        ma_hit = mac_arm.find((sym_tok,))
        an_hit = and_arm.find((sym_tok,))
        _require(len(mx_hit) == 1 and len(ma_hit) == 1 and len(an_hit) == 1, f"xplat missing {sym_tok}")
        add_row(
            va, bkt, "minimp4_flate2", True, "na:other", "third-party", "openh264", full_sym,
            f"OVERTURNED minimp4_flate2->openh264: stored by 0x73a2c0(WelsInitEncodingFuncs) at TagWelsFuncPointerList+{struct_off:#x} (1-to-1 match with macOS x86_64 {mac_wels_hits[0][0]:#x}+{struct_off:#x})",
            f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B)",
        )

    # 27. 0x73a2c0: WelsEnc::WelsInitEncodingFuncs
    _require(0x7315F0 in elf._direct_callers[0x73A2C0], "0x73a2c0 missing caller 0x7315f0")
    ma_hit = mac_arm.find(("WelsInitEncodingFuncs",))
    an_hit = and_arm.find(("WelsInitEncodingFuncs",))
    _require(len(ma_hit) == 1 and len(an_hit) == 1, "xplat missing WelsInitEncodingFuncs")
    add_row(
        0x73A2C0, "G4", "minimp4_flate2", True, "na:other", "third-party", "openh264",
        "WelsEnc::WelsInitEncodingFuncs(WelsEnc::TagWelsFuncPointerList*, unsigned int)",
        f"OVERTURNED minimp4_flate2->openh264: populates all {len(linux_wels_tbl)} TagWelsFuncPointerList offsets 0x338..0x3d8 matching macOS x86_64 {mac_wels_hits[0][0]:#x} 1-to-1; caller 0x7315f0",
        f"mac_x64={mac_wels_hits[0][0]:#x}({mac_wels_hits[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B)",
    )

    # 28-35. 8 minimp4 C functions rooted at 0x73a3f0 (minimp4/src/writer.rs) and 0x73afa0 (mp4e_flush_index)
    w_loads = elf.analyze_fn(0x73A3F0)["rip_loads"]
    _require((0x9BE238, 0x73CFA0) in w_loads, "0x73a3f0 (minimp4/writer.rs) missing GOT load 0x9be238 -> 0x73cfa0")
    flush_raw = elf.analyze_fn(0x73AFA0)["raw"]
    for fcc in (b"moov", b"trak", b"mdia", b"stsd", b"mvhd"):
        _require(
            fcc in flush_raw or struct.pack("<I", struct.unpack(">I", fcc)[0]) in flush_raw,
            f"0x73afa0 missing MP4 FourCC {fcc!r}",
        )
    wp_mp4 = win_pe.find_marker(b"minimp4")

    minimp4_specs = [
        (
            0x73A6F0, "G4", "MP4E_add_track",
            lambda: 0x73CEF0 in elf._direct_callers[0x73A6F0] and {"malloc", "realloc"}.issubset(set(elf.analyze_fn(0x73A6F0)["plt_calls"])),
            "called by 0x73cef0(mp4_h26x_write_init); PLT malloc,realloc; adjacent to 0x73a3f0(minimp4/src/writer.rs)",
        ),
        (
            0x73A870, "G4", "append_mem",
            lambda: 0x73CFA0 in elf._direct_callers[0x73A870] and {"bcmp", "malloc", "realloc"}.issubset(set(elf.analyze_fn(0x73A870)["plt_calls"])),
            "called 5x by 0x73cfa0(mp4_h26x_write_nal); PLT bcmp,malloc,realloc + call 0x73ccd0",
        ),
        (
            0x73A9F0, "G6", "MP4E_put_sample",
            lambda: 0x73CFA0 in elf._direct_callers[0x73A9F0] and {0x73AFA0, 0x73CBB0}.issubset(set(elf.analyze_fn(0x73A9F0)["direct_calls"])),
            "called 2x by 0x73cfa0(mp4_h26x_write_nal); calls 0x73afa0(mp4e_flush_index w/ moov/trak/mdia/stsd/mvhd) & 0x73cbb0(write_pending_data)",
        ),
        (
            0x73CBB0, "G4", "write_pending_data",
            lambda: {0x73A9F0, 0x73AFA0}.issubset(elf._direct_callers[0x73CBB0]) and {"malloc", "realloc"}.issubset(set(elf.analyze_fn(0x73CBB0)["plt_calls"])),
            "called by 0x73a9f0(MP4E_put_sample) & 0x73afa0(mp4e_flush_index); PLT malloc,realloc",
        ),
        (
            0x73CFA0, "G6", "mp4_h26x_write_nal",
            lambda: 0x9BE238 in elf.ptr_slots[0x73CFA0] and {0x73A870, 0x73A9F0, 0x73E130, 0x73E520, 0x73E830}.issubset(set(elf.analyze_fn(0x73CFA0)["direct_calls"])),
            "GOT 0x9be238 loaded by 0x73a3f0(minimp4/src/writer.rs:15,18); calls append_mem(0x73a870),MP4E_put_sample(0x73a9f0),change_sps_id(0x73e130),patch_pps(0x73e520),copy_bits(0x73e830)",
        ),
        (
            0x73E130, "G5", "change_sps_id",
            lambda: 0x73CFA0 in elf._direct_callers[0x73E130] and 0x73E830 in elf.analyze_fn(0x73E130)["direct_calls"],
            "called 2x by 0x73cfa0(mp4_h26x_write_nal); calls 0x73e830(copy_bits)",
        ),
        (
            0x73E520, "G5", "patch_pps",
            lambda: 0x73CFA0 in elf._direct_callers[0x73E520] and 0x73E830 in elf.analyze_fn(0x73E520)["direct_calls"],
            "called 2x by 0x73cfa0(mp4_h26x_write_nal); calls 0x73e830(copy_bits)",
        ),
        (
            0x73E830, "G4", "copy_bits",
            lambda: {0x73CFA0, 0x73E130, 0x73E520}.issubset(elf._direct_callers[0x73E830]) and not elf.analyze_fn(0x73E830)["direct_calls"],
            "leaf bit-copy helper called by 0x73cfa0(mp4_h26x_write_nal), 0x73e130(change_sps_id), 0x73e520(patch_pps)",
        ),
    ]
    for va, bkt, cname, check_fn, lin_ev in minimp4_specs:
        _require(check_fn(), f"minimp4 check failed for {va:#x} ({cname})")
        mx_hit = [h for h in mac_x64.find((cname,)) if h[2] in (f"_{cname}", cname)]
        ma_hit = [h for h in mac_arm.find((cname,)) if h[2] in (f"_{cname}", cname)]
        an_hit = [h for h in and_arm.find((cname,)) if h[2] == cname]
        _require(len(mx_hit) == 1 and len(ma_hit) == 1 and len(an_hit) == 1, f"xplat missing exact C symbol {cname}")
        add_row(
            va, bkt, "minimp4_flate2", False, "na:other", "third-party", "minimp4", cname, lin_ev,
            f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B); win_pe_crate={wp_mp4:#x}",
        )

    # 36. 0x885550: anstream::adapter::strip::Utf8Parser::add
    fn = elf.analyze_fn(0x885550)
    _require(0x9BF048 in elf.ptr_slots[0x885550] and 0x885750 in elf._got_callers[0x885550], "0x885550 GOT/caller mismatch")
    _require(not fn["direct_calls"] and not fn["got_calls"] and len(fn["ro_vas"]) >= 2, "0x885550 must be leaf with 2 jump tables")
    mx_hit = mac_x64.find(("8anstream7adapter5strip", "10Utf8Parser3add"))
    ma_hit = mac_arm.find(("8anstream7adapter5strip", "10Utf8Parser3add"))
    an_hit = and_arm.find(("anstream", "10Utf8Parser3add"))
    wp = win_pe.find_marker(b"anstream-0.6.15")
    _require(len(mx_hit) == 1 and len(ma_hit) == 1 and len(an_hit) == 1, "xplat missing anstream Utf8Parser::add")
    add_row(
        0x885550, "G4", "anstyle_anstream", False, "na:other", "third-party", "anstream",
        "anstream::adapter::strip::Utf8Parser::add",
        "GOT 0x9bf048 <- 0x885750(anstream-0.6.15/src/adapter/strip.rs:300,322 x2); leaf function with 2 .rodata UTF-8 state-machine jump tables",
        f"mac_x64={mx_hit[0][0]:#x}({mx_hit[0][1]}B); mac_arm={ma_hit[0][0]:#x}({ma_hit[0][1]}B); android={an_hit[0][0]:#x}({an_hit[0][1]}B); win_pe_crate={wp:#x}",
    )

    _require(len(rows) == 36, f"Expected 36 rows, built {len(rows)}")
    return rows


# ---------------------------------------------------------------------------
# Ledger validation & built-in negative tests
# ---------------------------------------------------------------------------

def _validate_rows(rows: list[dict[str, str]], expected_rows: list[dict[str, str]]) -> None:
    _require(len(rows) == 36, f"Row count {len(rows)} != 36")
    pinned_addrs = [f"{a:#x}" for a, _, _ in PINNED_TARGETS]
    got_addrs = [r.get("addr", "") for r in rows]
    _require(got_addrs == pinned_addrs, "Address set/order does not match frozen 36-target set")
    got_sha = hashlib.sha256(
        "".join(f"{r['addr']}\t{r['bucket']}\t{r['old_preclass_family']}\n" for r in rows).encode("ascii")
    ).hexdigest()
    _require(got_sha == EXPECTED_TARGET_SET_SHA256, f"Target set SHA256 mismatch: {got_sha}")

    exp_by_addr = {r["addr"]: r for r in expected_rows}
    for r in rows:
        _require(set(r.keys()) == set(TSV_HEADER), f"Schema mismatch on row {r.get('addr')}")
        _require(r["verdict"] in VALID_VERDICTS, f"Invalid verdict: {r['verdict']}")
        _require(r["proposed_cls"] in VALID_CLASSES, f"Invalid proposed_cls: {r['proposed_cls']}")
        _require(r["inner_certainty"] in VALID_INNER, f"Invalid inner_certainty: {r['inner_certainty']}")
        _require(r["evidence_grade"] in VALID_GRADES, f"Invalid evidence_grade: {r['evidence_grade']}")
        _require(r["preclass_overturned"] in ("true", "false"), f"Invalid preclass_overturned: {r['preclass_overturned']}")
        if r["verdict"] == "resolved":
            _require(r["evidence_grade"] in ("逐位", "观测"), f"Resolved row {r['addr']} has non-proven grade {r['evidence_grade']}")
            _require(r["proposed_cls"] != "unknown", f"Resolved row {r['addr']} cannot have proposed_cls=unknown")
        else:
            _require(r["evidence_grade"] in ("推断", "未知"), f"Unknown row {r['addr']} has invalid grade {r['evidence_grade']}")
            _require(r["proposed_cls"] == "unknown", f"Unknown row {r['addr']} must have proposed_cls=unknown")

        exp = exp_by_addr[r["addr"]]
        for col in TSV_HEADER:
            _require(r[col] == exp[col], f"Mismatch on {r['addr']}.{col}: got {r[col]!r}, expected {exp[col]!r}")


def _check_script_hygiene() -> None:
    src = SCRIPT_PATH.read_text(encoding="utf-8")
    _require("\r" not in src, "CRLF detected in verifier script")
    _require(len(src.encode("utf-8")) < 75 * 1024, "Verifier script exceeds 75 KB limit")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        _require(not isinstance(node, ast.Assert), f"Forbidden assert statement at line {getattr(node, 'lineno', '?')}")
    # Ensure zero circular references to triage TSVs or scratch dirs in code literals
    forbidden = ("global" + "_triage.tsv", ".agent" + "-work", "v2_task_" + "g13", "v2_task_" + "g46")
    for tok in forbidden:
        _require(tok not in src, f"Forbidden circular/scratch reference detected: {tok}")


def _run_negative_tests(expected_rows: list[dict[str, str]]) -> int:
    """Prove tampered TSVs are reliably rejected by _validate_rows."""
    cases: list[tuple[str, list[dict[str, str]]]] = []

    # 1. Symbol swap (0x739a10 <-> 0x739b60)
    r1 = copy.deepcopy(expected_rows)
    i_a = next(i for i, r in enumerate(r1) if r["addr"] == "0x739a10")
    i_b = next(i for i, r in enumerate(r1) if r["addr"] == "0x739b60")
    r1[i_a]["concrete_symbol"], r1[i_b]["concrete_symbol"] = r1[i_b]["concrete_symbol"], r1[i_a]["concrete_symbol"]
    cases.append(("symbol_swap", r1))

    # 2. Evidence swap (0x6a8410 <-> 0x6a8540)
    r2 = copy.deepcopy(expected_rows)
    i_a = next(i for i, r in enumerate(r2) if r["addr"] == "0x6a8410")
    i_b = next(i for i, r in enumerate(r2) if r["addr"] == "0x6a8540")
    r2[i_a]["linux_evidence"], r2[i_b]["linux_evidence"] = r2[i_b]["linux_evidence"], r2[i_a]["linux_evidence"]
    cases.append(("evidence_swap", r2))

    # 3. Out-of-scope substitution (replace 0x501970 with out-of-scope 0x5015f0)
    r3 = copy.deepcopy(expected_rows)
    i_a = next(i for i, r in enumerate(r3) if r["addr"] == "0x501970")
    r3[i_a]["addr"] = "0x5015f0"
    cases.append(("out_of_scope_substitution", r3))

    # 4. Overturn flag / class tampering (revert 0x50b7d0 to na:other / false)
    r4 = copy.deepcopy(expected_rows)
    i_a = next(i for i, r in enumerate(r4) if r["addr"] == "0x50b7d0")
    r4[i_a]["preclass_overturned"] = "false"
    r4[i_a]["proposed_cls"] = "na:other"
    cases.append(("overturn_tamper", r4))

    # 5. Size / sha256 tampering on 0x595320
    r5 = copy.deepcopy(expected_rows)
    i_a = next(i for i, r in enumerate(r5) if r["addr"] == "0x595320")
    r5[i_a]["fde_sha256_16"] = "0000000000000000"
    cases.append(("sha_tamper", r5))

    for name, mutated in cases:
        rejected = False
        try:
            _validate_rows(mutated, expected_rows)
        except VerificationError:
            rejected = True
        _require(rejected, f"Negative test {name!r} was NOT rejected!")
    return len(cases)


def _write_tsv(rows: list[dict[str, str]]) -> None:
    TSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with TSV_PATH.open("w", encoding="utf-8", newline="\n") as f:
        writer = csv.DictWriter(f, fieldnames=TSV_HEADER, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _read_tsv() -> list[dict[str, str]]:
    _require(TSV_PATH.is_file(), f"Missing TSV: {TSV_PATH}")
    raw = TSV_PATH.read_bytes()
    _require(b"\r" not in raw, f"CRLF detected in {TSV_PATH}")
    with TSV_PATH.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        _require(reader.fieldnames == TSV_HEADER, f"Unexpected TSV header: {reader.fieldnames}")
        return list(reader)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Campaign v3 Task E14 (E_other) 5-platform verifier.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="Verify binaries and write re/fixtures/v3_task_e_other.tsv")
    mode.add_argument("--check", action="store_true", help="Verify binaries, TSV, hygiene, and negative tests")
    args = parser.parse_args(argv)

    _check_script_hygiene()
    ref = _resolve_reference_dir()
    elf = LinuxElf(ref / "game" / "libgraphwarrust.so")
    mac_x64 = MachoSymbols(ref / "macos" / "libgraphwarrust-x86_64.dylib")
    mac_arm = MachoSymbols(ref / "macos" / "libgraphwarrust-arm64.dylib")
    and_arm = AndroidSymbols(ref / "steam" / "android-2.0.60" / "libgraphwarrust.so")
    win_pe = WindowsPeProbe(ref / "windows" / "graphwarrust-2.0.60.dll")

    expected_rows = _verify_all_36(elf, mac_x64, mac_arm, and_arm, win_pe)

    if args.write:
        _write_tsv(expected_rows)
        rows = _read_tsv()
        _validate_rows(rows, expected_rows)
        neg_passed = _run_negative_tests(expected_rows)
        print(f"WROTE {TSV_PATH} ({len(rows)} rows, {neg_passed} negative tests passed)")
        return 0

    rows = _read_tsv()
    _validate_rows(rows, expected_rows)
    neg_passed = _run_negative_tests(expected_rows)

    cls_counts = collections.Counter(r["proposed_cls"] for r in rows)
    overturned = sum(1 for r in rows if r["preclass_overturned"] == "true")
    gaps = sum(1 for r in rows if r["src_gap"] != "-")
    print(
        f"PASS v3_task_e_other: 36/36 verified | resolved=36 unknown=0 | "
        f"unique=36 | overturned={overturned} | src_gap={gaps} | "
        f"cls={dict(sorted(cls_counts.items()))} | neg_tests={neg_passed}/5 | target_sha={EXPECTED_TARGET_SET_SHA256[:16]}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except VerificationError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        raise SystemExit(1)
