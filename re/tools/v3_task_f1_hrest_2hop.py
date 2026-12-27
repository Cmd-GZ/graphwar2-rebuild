#!/usr/bin/env python3
"""Standalone binary verifier & ledger generator for Campaign v3 Task F1.

Audits all 90 high-value off-denominator `game_2hop=true` `.text` FDEs in
`H_rest` (73 drop-related + 17 non-drop from `v2_task_h_missing_fdes.tsv`).

Hard invariants enforced directly from read-only binaries under `.reference/`:
  1. Strictly OFF-DENOMINATOR: all 90 addresses are exact `.text` FDE starts in
     `libgraphwarrust.so` (SHA-256 pinned), have 0 overlap with the frozen
     13,263 Ghidra start table (`funcstarts_ghidra_va.pkl`), and equal the
     exact 90 `game_2hop=true` rows of `re/fixtures/v2_task_h_missing_fdes.tsv`.
     Zero reads of `global_triage.tsv` and zero dependency on `.agent-work/`.
  2. Full live Capstone disassembly of every FDE body from `.eh_frame` start to
     end: checks every direct call/jmp, GOT/reloc call, DYNSYM call (`close`,
     `free`, `memcpy`), indirect call (cached GOT vs vtable vs Godot FFI),
     non-stack memory writes, `panic::Location`, `.rodata` strings, vtable
     slots, `TypeId` functions, and cross-platform symbols (macOS x86_64/arm64
     Mach-O Rust v0 symtabs, Android arm64 ELF `.symtab`, Windows x86_64 PE).
  3. Explicitly flags every non-trivial side effect beyond plain
     `__rust_dealloc`/`free`/refcount-dec (`has_custom_drop_or_side_effect`),
     including the 2 inlined custom game `Drop` impls (`0x43cc10`
     `FunctionAudioData` and `0x521f60` `Vec<EffectAudioData>` calling
     `is_instance_valid` -> `upcast_ref` -> `Node::queue_free`).
  4. Zero `assert` statements (verified by AST hygiene check under `python -O`);
     includes positive controls and 10 negative tests inside `--check`.

Usage:
  .reference/venv/bin/python re/tools/v3_task_f1_hrest_2hop.py --write
  .reference/venv/bin/python -O re/tools/v3_task_f1_hrest_2hop.py --check
"""

from __future__ import annotations

import argparse
import ast
import collections
import copy
import csv
import hashlib
import os
import pickle
import re
import struct
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RIP, X86_REG_RBP, X86_REG_RSP

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
TSV_PATH = ROOT / "re" / "fixtures" / "v3_task_f1_hrest_2hop.tsv"
TASK_H_TSV = ROOT / "re" / "fixtures" / "v2_task_h_missing_fdes.tsv"
sys.path.insert(0, str(HERE))
from loc_xrefs import Elf, _pe_decode, _uleb  # noqa: E402

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
EXPECTED_TOTAL_FDES = 13430
EXPECTED_TEXT_FDES = 13426
EXPECTED_GHIDRA_STARTS = 13263
EXPECTED_TOTAL = 90
EXPECTED_DROP = 73
EXPECTED_NONDROP = 17
EXPECTED_SIDE_EFFECT = 11

POS_GOT_SLOT = 0x9BAC98
POS_GOT_TARGET = 0x3C2530
POS_LOC_FUNC = 0x4ED670
POS_LOC_EXPECTED = ("src/math_function.rs", 75, 10)

DEALLOC_FN = 0x528070
UNWIND_RESUME_FN = 0x94B340
ABORT_NOUNWIND_FN = 0x9254AB
ABORT_NOUNWIND_ALT = 0x925623
FMT_PAD_FN = 0x9240F0
FMT_WRITE_STR_FN = 0x9245A0
FMT_WRITE_FN = 0x924DA0
FMT_STR_DBG_FN = 0x92EEB0
FMT_STR_DISP_FN = 0x92F250
GD_VALID_FN = 0x89B090
GD_UPCAST_FN = 0x4060F0
GD_QUEUE_FREE_FN = 0x8AEA80
EVQ_DROP_SLOW = 0x5248A0
MOD_WEAK_DROP = 0x527E80

HEADER = [
    "fde_start", "fde_end", "fde_size", "has_lsda", "h_struct_family", "is_drop_related",
    "crate", "owner", "identity_scope", "concrete_symbol", "has_custom_drop_or_side_effect",
    "side_effect_kind", "src_gap", "inner_certainty", "verdict", "evidence_grade",
    "in_refs", "out_sigs", "xplat_match", "evidence_detail",
]

ALLOWED_SCOPES = frozenset({"unique", "closed-icf"})
ALLOWED_CERT = frozenset({"proved", "proved-icf"})
ALLOWED_VERDICTS = frozenset({"resolved", "preclass", "unknown"})
ALLOWED_GRADES = frozenset({"逐位", "观测", "推断", "未知"})
ALLOWED_SE_KINDS = frozenset({
    "game_custom_drop_queue_free",
    "gdext_init_entrypoint",
    "reqwest_blocking_wait",
    "std_owned_fd_close",
    "godot_ffi_gstring_destroy",
    "std_thread_packet_drop",
    "std_joinhandle_mpmc_drop",
    "third_party_tiny_http_drop",
    "pure_dealloc_or_refcount",
    "polymorphic_vtable_drop",
    "std_fmt_stub",
    "libc_free_thunk",
})


class VerificationError(RuntimeError):
    pass


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise VerificationError(msg)


def find_reference() -> Path:
    env = os.environ.get("GW2_REFERENCE_DIR")
    if env and Path(env).is_dir():
        return Path(env)
    direct = ROOT / ".reference"
    if direct.is_dir():
        return direct
    try:
        common = subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        common_abs = Path(common) if Path(common).is_absolute() else (ROOT / common).resolve()
        cand = common_abs.parent / ".reference"
        if cand.is_dir():
            return cand
    except Exception:
        pass
    raise VerificationError(f"cannot locate .reference directory from {ROOT}")


def _demangle(names: List[str]) -> List[str]:
    if not names:
        return []
    proc = subprocess.run(
        ["c++filt", "--format", "rust"],
        input="\n".join(names) + "\n",
        text=True,
        capture_output=True,
        check=True,
    )
    out = proc.stdout.splitlines()
    require(len(out) == len(names), f"c++filt line mismatch: {len(out)} != {len(names)}")
    return [re.sub(r"(?<=\w)\[[0-9a-f]{1,16}\](?=::)", "", s) for s in out]


class CrossPlatformIndex:
    """Read-only symbol index over macOS x86_64/arm64 Mach-O, Android ELF .symtab, and Windows PE."""

    def __init__(self, ref: Path) -> None:
        self.macos_x64 = self._load_macho(ref / "macos" / "libgraphwarrust-x86_64.dylib")
        self.macos_arm64 = self._load_macho(ref / "macos" / "libgraphwarrust-arm64.dylib")
        self.android = self._load_android(ref / "steam" / "android-2.0.60" / "libgraphwarrust.so")
        self._verify_win_pe(ref / "windows" / "graphwarrust-2.0.60.dll")

    def _load_macho(self, path: Path) -> Set[str]:
        require(path.exists(), f"missing Mach-O binary {path}")
        d = path.read_bytes()
        require(struct.unpack_from("<I", d, 0)[0] == 0xFEEDFACF, f"not 64-bit Mach-O: {path}")
        ncmds = struct.unpack_from("<I", d, 16)[0]
        pos, symtab = 32, None
        for _ in range(ncmds):
            cmd, sz = struct.unpack_from("<II", d, pos)
            if cmd == 2:
                symtab = struct.unpack_from("<4I", d, pos + 8)
                break
            pos += sz
        require(symtab is not None, f"missing LC_SYMTAB in {path}")
        off, cnt, stroff, strsz = symtab
        raw = [
            d[stroff + strx : d.index(b"\0", stroff + strx, stroff + strsz)].decode("ascii", "replace")[1:]
            for i in range(cnt)
            for strx, ntype, nsect, _, _ in [struct.unpack_from("<IBBHQ", d, off + i * 16)]
            if (ntype & 0xEE) == 0x0E and nsect == 1
            and d[stroff + strx : stroff + strx + 3] in (b"__R", b"__Z")
        ]
        return set(_demangle(raw))

    def _load_android(self, path: Path) -> Set[str]:
        require(path.exists(), f"missing Android binary {path}")
        d = path.read_bytes()
        require(d[:4] == b"\x7fELF" and d[4] == 2, f"not ELF64: {path}")
        shoff = struct.unpack_from("<Q", d, 0x28)[0]
        shent, shnum, shstr = struct.unpack_from("<HHH", d, 0x3A)
        raw_secs = [struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * shent) for i in range(shnum)]
        st = d[raw_secs[shstr][4] : raw_secs[shstr][4] + raw_secs[shstr][5]]
        by = {st[r[0] : st.index(b"\0", r[0])].decode("latin1"): r for r in raw_secs}
        require(".symtab" in by and ".strtab" in by, f"Android binary missing .symtab: {path}")
        sym, strs = by[".symtab"], by[".strtab"]
        sb, tb = d[sym[4] : sym[4] + sym[5]], d[strs[4] : strs[4] + strs[5]]
        raw = [
            tb[st_name : tb.index(b"\0", st_name)].decode("utf-8", "replace")
            for o in range(0, len(sb), 24)
            for st_name, st_info, _, _, _, _ in [struct.unpack_from("<IBBHQQ", sb, o)]
            if (st_info & 0xF) == 2 and tb[st_name : st_name + 2] in (b"_R", b"_Z")
        ]
        return set(_demangle(raw))

    def _verify_win_pe(self, path: Path) -> None:
        require(path.exists(), f"missing Windows DLL {path}")
        d = path.read_bytes()
        require(d[:2] == b"MZ", f"bad DOS header in {path}")
        pe = struct.unpack_from("<I", d, 0x3C)[0]
        require(d[pe : pe + 4] == b"PE\0\0" and struct.unpack_from("<H", d, pe + 4)[0] == 0x8664, f"bad PE64 in {path}")

    def verify_key(self, key: str) -> str:
        require(bool(key) and len(key) >= 4, f"empty/short xplat key {key!r}")
        for tag, pool in (("macos_x64", self.macos_x64), ("macos_arm64", self.macos_arm64), ("android", self.android)):
            matches = [s for s in pool if key in s]
            if matches:
                return f"{tag}:{min(matches, key=lambda s: (len(s), s))}"
        raise VerificationError(f"xplat key {key!r} not found in macOS x64/arm64 or Android symtabs")


class LinuxBinary:
    """Read-only ELF64 analyzer for `.reference/game/libgraphwarrust.so`."""

    def __init__(self, path: Path) -> None:
        require(path.exists(), f"missing Linux binary {path}")
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        require(sha == LINUX_SO_SHA256, f"Linux .so SHA-256 mismatch: {sha} != {LINUX_SO_SHA256}")
        self.elf = Elf(str(path))
        self.text_sec = self.elf.sec(".text")
        self.text_va = self.text_sec["addr"]
        self.text_end = self.text_va + self.text_sec["size"]
        self.text_bytes = self.elf.read(self.text_va, self.text_sec["size"])
        self.drro_sec = self.elf.sec(".data.rel.ro")
        self.drro_va = self.drro_sec["addr"]
        self.drro_end = self.drro_va + self.drro_sec["size"]
        self.got_sec = self.elf.sec(".got")
        self.got_va = self.got_sec["addr"]
        self.got_end = self.got_va + self.got_sec["size"]
        self.rodata_sec = self.elf.sec(".rodata")
        self.rodata_va = self.rodata_sec["addr"]
        self.rodata_end = self.rodata_va + self.rodata_sec["size"]

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True
        self.fde_by_start = self._parse_eh_frame()
        self.text_fdes = sorted(a for a in self.fde_by_start if self.text_va <= a < self.text_end)
        require(len(self.fde_by_start) == EXPECTED_TOTAL_FDES, f"total FDEs {len(self.fde_by_start)} != {EXPECTED_TOTAL_FDES}")
        require(len(self.text_fdes) == EXPECTED_TEXT_FDES, f"text FDEs {len(self.text_fdes)} != {EXPECTED_TEXT_FDES}")

        self.relocs, self.sym_relocs = self._parse_relocs()
        require(self.relocs.get(POS_GOT_SLOT) == POS_GOT_TARGET, "positive control GOT 0x9bac98 -> 0x3c2530 failed")
        self.target_to_relocs: Dict[int, List[int]] = collections.defaultdict(list)
        for sl, tgt in self.relocs.items():
            self.target_to_relocs[tgt].append(sl)

        pos_info = self.analyze_fde(POS_LOC_FUNC)
        require(POS_LOC_EXPECTED in pos_info["locs"], f"positive control panic::Location on 0x{POS_LOC_FUNC:x} failed")

    def _parse_eh_frame(self) -> Dict[int, Tuple[int, int, bool]]:
        sec = self.elf.sec(".eh_frame")
        va0, off0, sz0 = sec["addr"], sec["offset"], sec["size"]
        data = self.elf.data[off0 : off0 + sz0]
        cies: Dict[int, Tuple[int, int, bool]] = {}
        fdes: Dict[int, Tuple[int, int, bool]] = {}
        pos = 0
        while pos + 4 <= sz0:
            length = struct.unpack_from("<I", data, pos)[0]
            if length == 0:
                break
            start, pos = pos, pos + 4
            if length == 0xFFFFFFFF:
                length, pos = struct.unpack_from("<Q", data, pos)[0], pos + 8
            end = pos + length
            cie_id, pos = struct.unpack_from("<I", data, pos)[0], pos + 4
            if cie_id == 0:
                ver, pos = data[pos], pos + 1
                z = data.index(0, pos)
                aug, pos = data[pos:z].decode("ascii", "replace"), z + 1
                if ver >= 4:
                    pos += 2
                _, pos = _uleb(data, pos)
                while data[pos] & 0x80:
                    pos += 1
                pos += 2 if ver == 1 else 1
                if ver != 1:
                    _, pos = _uleb(data, pos)
                fde_enc, lsda_enc, has_z = 0, 0xFF, aug.startswith("z")
                if has_z:
                    aug_len, pos = _uleb(data, pos)
                    aend = pos + aug_len
                    for ch in aug[1:]:
                        if ch == "L":
                            lsda_enc, pos = data[pos], pos + 1
                        elif ch == "P":
                            penc = data[pos]
                            _, pos = _pe_decode(data, pos + 1, penc, va0 + pos + 1, va0)
                        elif ch == "R":
                            fde_enc, pos = data[pos], pos + 1
                    pos = aend
                cies[start] = (fde_enc, lsda_enc, has_z)
            else:
                fde_enc, lsda_enc, has_z = cies[(pos - 4) - cie_id]
                pc_begin, pos = _pe_decode(data, pos, fde_enc, va0 + pos, va0)
                pc_range, pos = _pe_decode(data, pos, fde_enc & 0x0F, va0 + pos, va0)
                lsda = 0
                if has_z:
                    aug_len, pos = _uleb(data, pos)
                    if lsda_enc != 0xFF and aug_len > 0:
                        lsda, _ = _pe_decode(data, pos, lsda_enc, va0 + pos, va0)
                fdes[pc_begin] = (pc_begin + pc_range, pc_range, lsda != 0)
            pos = end
        return fdes

    def _parse_relocs(self) -> Tuple[Dict[int, int], Dict[int, str]]:
        dynsym: Dict[int, str] = {}
        ds = self.elf.sec(".dynsym")
        dstr = self.elf.sec(".dynstr")
        sb = self.elf.data[dstr["offset"] : dstr["offset"] + dstr["size"]]
        for i in range(ds["size"] // 24):
            st_name, *_ = struct.unpack_from("<IBBHQQ", self.elf.data, ds["offset"] + i * 24)
            dynsym[i] = sb[st_name : sb.index(0, st_name)].decode("utf-8", "replace")
        relocs: Dict[int, int] = {}
        sym_relocs: Dict[int, str] = {}
        for sname in (".rela.dyn", ".rela.plt"):
            if sname not in self.elf.by:
                continue
            sec = self.elf.sec(sname)
            for off in range(sec["offset"], sec["offset"] + sec["size"], 24):
                r_off, r_info, r_add = struct.unpack_from("<QQq", self.elf.data, off)
                rt = r_info & 0xFFFFFFFF
                rs = r_info >> 32
                if rt == 8:
                    relocs[r_off] = r_add
                elif rt in (6, 7):
                    sym_relocs[r_off] = dynsym.get(rs, "?")
        return relocs, sym_relocs

    def read_loc(self, va: int) -> Optional[Tuple[str, int, int]]:
        ptr = self.relocs.get(va)
        if ptr is None:
            return None
        raw = self.elf.read(va, 24)
        if not raw or len(raw) < 24:
            return None
        _, slen, line, col = struct.unpack("<QQII", raw)
        if not (3 <= slen <= 300 and 1 <= line <= 50000 and 1 <= col <= 500):
            return None
        sb = self.elf.read(ptr, slen)
        if not sb:
            return None
        try:
            s = sb.decode("ascii")
        except UnicodeDecodeError:
            return None
        return (s, line, col) if ".rs" in s else None

    def read_rodata_ascii(self, va: int, n: int = 48) -> Optional[str]:
        if not (self.rodata_va <= va < self.rodata_end):
            return None
        b = self.elf.read(va, n)
        if not b:
            return None
        out = []
        for ch in b:
            if 32 <= ch < 127:
                out.append(chr(ch))
            else:
                break
        s = "".join(out)
        return s if len(s) >= 2 else None

    def analyze_fde(self, addr: int) -> Dict[str, object]:
        end, sz, lsda = self.fde_by_start[addr]
        chunk = self.text_bytes[addr - self.text_va : end - self.text_va]
        insns = list(self.md.disasm(chunk, addr))
        dcalls: List[int] = []
        rcalls: List[int] = []
        symcalls: List[str] = []
        ind_calls: List[str] = []
        cached_got: Dict[str, int] = {}
        cached_sym: Dict[str, str] = {}
        locs: List[Tuple[str, int, int]] = []
        strings: List[str] = []
        imm_esi: List[int] = []
        non_rc_stores: List[str] = []
        has_simd = False
        has_vcall_rax = False
        has_bytes_vt18 = False
        has_godot_ffi_destroy = False

        for ins in insns:
            mn = ins.mnemonic
            if mn == "pmovmskb":
                has_simd = True
            if mn == "mov" and len(ins.operands) == 2:
                o0, o1 = ins.operands
                if o0.type == X86_OP_REG and o1.type == X86_OP_IMM and ins.reg_name(o0.reg) in ("esi", "rsi"):
                    imm_esi.append(o1.imm)
                if o0.type == X86_OP_REG and o1.type == X86_OP_MEM and o1.mem.base == X86_REG_RIP:
                    sl = ins.address + ins.size + o1.mem.disp
                    rn = ins.reg_name(o0.reg)
                    if sl in self.relocs:
                        cached_got[rn] = self.relocs[sl]
                    elif sl in self.sym_relocs:
                        cached_sym[rn] = self.sym_relocs[sl]
            if mn in ("call", "jmp") and len(ins.operands) == 1:
                op = ins.operands[0]
                if op.type == X86_OP_IMM:
                    if not (addr <= op.imm < end):
                        dcalls.append(op.imm)
                elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    sl = ins.address + ins.size + op.mem.disp
                    if sl in self.relocs:
                        rcalls.append(self.relocs[sl])
                    elif sl in self.sym_relocs:
                        symcalls.append(self.sym_relocs[sl])
                elif op.type == X86_OP_REG:
                    rn = ins.reg_name(op.reg)
                    if rn in cached_got:
                        rcalls.append(cached_got[rn])
                    elif rn in cached_sym:
                        symcalls.append(cached_sym[rn])
                    else:
                        ind_calls.append(f"{mn} {rn}")
                        if rn == "rax":
                            has_vcall_rax = True
                elif op.type == X86_OP_MEM:
                    ind_calls.append(f"{mn} {ins.op_str}")
                    if "+ 0x18]" in ins.op_str:
                        has_bytes_vt18 = True
                    if "+ 0x11e0]" in ins.op_str:
                        has_godot_ffi_destroy = True
            else:
                if (
                    len(ins.operands) >= 1
                    and ins.operands[0].type == X86_OP_MEM
                    and ins.operands[0].mem.base not in (X86_REG_RSP, X86_REG_RBP)
                    and mn not in ("cmp", "test", "push", "nop", "lea", "prefetcht0", "prefetchnta", "bt", "dec")
                    and not mn.startswith("j")
                    and not (mn == "lock dec")
                ):
                    if "dec " not in f"{mn} {ins.op_str}":
                        non_rc_stores.append(f"{mn} {ins.op_str}")
                for op in ins.operands:
                    if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                        tgt = ins.address + ins.size + op.mem.disp
                        if self.drro_va <= tgt < self.drro_end:
                            loc = self.read_loc(tgt)
                            if loc:
                                locs.append(loc)
                        s = self.read_rodata_ascii(tgt)
                        if s:
                            strings.append(s)

        return {
            "addr": addr, "end": end, "size": sz, "lsda": lsda, "insns": insns,
            "dcalls": dcalls, "rcalls": rcalls, "symcalls": symcalls, "ind_calls": ind_calls,
            "locs": locs, "strings": strings, "imm_esi": imm_esi, "non_rc_stores": non_rc_stores,
            "simd": has_simd, "vcall_rax": has_vcall_rax, "bytes_vt18": has_bytes_vt18,
            "godot_ffi_destroy": has_godot_ffi_destroy,
        }

    def scan_incoming(self, targets: Set[int]) -> Tuple[Dict[int, Set[int]], Dict[int, Set[int]]]:
        callers: Dict[int, Set[int]] = {t: set() for t in targets}
        leas: Dict[int, Set[int]] = {t: set() for t in targets}
        got_for_targets = {sl: tgt for sl, tgt in self.relocs.items() if tgt in targets and self.got_va <= sl < self.got_end}
        for s in self.text_fdes:
            e, _, _ = self.fde_by_start[s]
            chunk = self.text_bytes[s - self.text_va : e - self.text_va]
            for ins in self.md.disasm(chunk, s):
                mn = ins.mnemonic
                if mn in ("call", "jmp") and len(ins.operands) == 1:
                    op = ins.operands[0]
                    if op.type == X86_OP_IMM and op.imm in targets and not (s <= op.imm < e):
                        callers[op.imm].add(s)
                    elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                        sl = ins.address + ins.size + op.mem.disp
                        if sl in got_for_targets:
                            callers[got_for_targets[sl]].add(s)
                elif mn in ("lea", "mov"):
                    for op in ins.operands:
                        if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                            tgt = ins.address + ins.size + op.mem.disp
                            if tgt in targets:
                                leas[tgt].add(s)
                            elif tgt in got_for_targets:
                                leas[got_for_targets[tgt]].add(s)
        return callers, leas

    def inspect_vtable_slots(self, addr: int) -> List[Tuple[int, int, int, int, int]]:
        """Return (vt_base, delta, size, align, m1_fn) for .data.rel.ro vtable hits."""
        out: List[Tuple[int, int, int, int, int]] = []
        valid_aligns = {1, 2, 4, 8, 16, 32}
        for sl in sorted(self.target_to_relocs.get(addr, [])):
            if not (self.drro_va <= sl < self.drro_end):
                continue
            for delta in (0, 0x18, 0x20, 0x28):
                base = sl - delta
                if base < self.drro_va:
                    continue
                sz = self.elf.u64(base + 8)
                al = self.elf.u64(base + 16)
                if (
                    al in valid_aligns
                    and sz is not None
                    and sz <= 4096
                    and (base + 8) not in self.relocs
                    and (base + 16) not in self.relocs
                    and (base + 24) in self.relocs
                ):
                    drop_slot = self.relocs.get(base, self.elf.u64(base))
                    if delta == 0 or drop_slot == 0 or (self.text_va <= (drop_slot or 0) < self.text_end):
                        m1 = self.relocs.get(base + 24, 0)
                        out.append((base, delta, sz, al, m1))
                        break
        return out


GW = "graphwarrust::"
DT = "core::ops::drop::Drop"
_STR = "alloc::string::String"
_VEC = "alloc::vec::Vec"
_BOX = "alloc::boxed::Box"
_OPT = "core::option::Option"
_RES = "core::result::Result"
_DG = "drop_glue::<"
_WD = ">> as core::ops::drop::Drop"
_ND = "; no custom Drop"
_TH = "tiny_http::"
_RQ = "reqwest::"
_FMT = "core::fmt::"
FM_EV = f"dyn for<'a> core::ops::function::FnMut<(&'a {GW}graphwar_event::GraphwarEvent,), Output = ()>"
FM_GSM = f"dyn for<'a> core::ops::function::FnMut<(&'a mut {GW}graphwar_game_state_manager::GraphwarGameStateManager,), Output = ()>"
_U, _I, _P, _PI = "unique", "closed-icf", "proved", "proved-icf"
_PD, _PV, _SF = "pure_dealloc_or_refcount", "polymorphic_vtable_drop", "std_fmt_stub"


def _dip(t: str) -> str:
    return f"core::ptr::drop_in_place<{t}>"


def _rcell(mod_cls: str) -> str:
    return f"core::cell::RefCell<{GW}{mod_cls}>"


def _wdrop(mod_cls: str) -> str:
    return _dip(f"alloc::rc::Weak<{_rcell(mod_cls)}>")


# 19 RefCell<Graphwar*Manager> Any vtable +0x0 drop-glues (21 managers; 0x47bab0 is 3-way ICF)
MGR_SPECS: List[Tuple[int, str, str, List[int], int, List[int], bool, str, str, Dict[str, object], str]] = [
    (0x47B700, "graphwar_life_manager", "GraphwarLifeManager", [0x9584D8], 0x50, [0x47AB60], False, _PD,
     "GraphwarLifeManager>>>::drop_slow", {"dcalls": [0x4845D0], "rcalls": [EVQ_DROP_SLOW, 0x43D380, DEALLOC_FN]},
     f"Any vt 0x9584d8+0x0(sz=0x50); drops Weak+Rc<EventQueue>+Arc<Mutex<LifeData>>(0x43d380)+RawTable<(u32,Vec<u32>)>(0x4845d0){_ND}"),
    (0x47B890, "graphwar_mode_manager", "GraphwarModeManager", [0x9584B8], 0x28, [0x47ABC0], False, _PD,
     f"GraphwarModeManager{_WD}", {"dcalls": [MOD_WEAK_DROP], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN]},
     f"Any vt 0x9584b8+0x0(sz=0x28); drops Weak(0x38)+Rc<EventQueue>+Weak<Mod>(0x48){_ND}"),
    (0x47B920, "graphwar_name_manager", "GraphwarNameManager", [0x958658], 0x50, [0x47AC20], False, _PD,
     "GraphwarNameManager>>", {"dcalls": [MOD_WEAK_DROP, 0x484840], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN]},
     f"Any vt 0x958658+0x0(sz=0x50); drops Weak(0x60)+Rc<EventQueue>+Weak<Mod>+RawTable<(u32,String)>(0x484840){_ND}"),
    (0x47BAB0, "graphwar_{rank|player|soldier}_manager", "Graphwar{Rank|Player|Soldier}Manager",
     [0x958598, 0x9585B8, 0x958618], 0x50, [0x47AAF0, 0x47AB90, 0x47ABF0], False, _PD,
     f"{_DG}core::cell::RefCell<{GW}graphwar_rank_manager::GraphwarRankManager>>",
     {"dcalls": [MOD_WEAK_DROP, 0x4841D0], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN]},
     f"3-way ICF Any vts 0x958598/b8/618+0x0(sz=0x50) for Rank/Player/SoldierManager; drops Weak+Rc<EventQueue>+Weak<Mod>+RawTable<(u32,T)>{_ND}"),
    (0x47BC50, "graphwar_tick_handler", "GraphwarTickHandler", [0x958438], 0x50, [0x47AB30], False, _PD,
     f"GraphwarTickHandler{_WD}", {"rcalls": [EVQ_DROP_SLOW, DEALLOC_FN]},
     f"Any vt 0x958438+0x0(sz=0x50); drops Weak(0x60)+Rc<EventQueue>{_ND}"),
    (0x47BCA0, "graphwar_turn_manager", "GraphwarTurnManager", [0x9585D8], 0x28, [0x47AC40], False, _PD,
     f"GraphwarTurnManager{_WD}", {"dcalls": [MOD_WEAK_DROP], "rcalls": [EVQ_DROP_SLOW, 0x43D530, DEALLOC_FN]},
     f"Any vt 0x9585d8+0x0(sz=0x28); drops Weak(0x38)+Rc<EventQueue>+Weak<Mod>+Arc<Mutex<TurnData>>(0x43d530){_ND}"),
    (0x47BE00, "graphwar_color_manager", "GraphwarColorManager", [0x9583B8], 0x80, [0x47ABD0], False, _PD,
     f"GraphwarColorManager{_WD}", {"dcalls": [MOD_WEAK_DROP, 0x4841D0, 0x4857A0], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN]},
     f"Any vt 0x9583b8+0x0(sz=0x80); drops Weak(0x90)+Rc<EventQueue>+Weak<Mod>+2 RawTables(0x4841d0,0x4857a0){_ND}"),
    (0x47BFC0, "graphwar_game_recorder", "GraphwarGameRecorder", [0x958518], 0x40, [0x47AB80], False, _PD,
     f"GraphwarGameRecorder{_WD}", {"dcalls": [0x3C9950, MOD_WEAK_DROP, 0x47D820], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN]},
     f"Any vt 0x958518+0x0(sz=0x40); drops Weak(0x50)+Rc<EventQueue>+Weak<Mod>+Vec<EventInfo>(0x3c9950/0x47d820){_ND}"),
    (0x47C170, "graphwar_effect_manager", "GraphwarEffectManager", [0x9583D8], 0x50, [0x47AB10], False, _PD,
     f"GraphwarEffectManager{_WD}", {"dcalls": [MOD_WEAK_DROP, 0x484940], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN]},
     f"Any vt 0x9583d8+0x0(sz=0x50); drops Weak(0x60)+Rc<EventQueue>+Weak<Mod>+RawTable<(u32,EffectState)>(0x484940){_ND}"),
    (0x47C240, "graphwar_target_manager", "GraphwarTargetManager", [0x958678], 0x50, [0x47ABA0], False, _PD,
     f"GraphwarTargetManager{_WD}", {"dcalls": [MOD_WEAK_DROP, 0x484D10], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN]},
     f"Any vt 0x958678+0x0(sz=0x50); drops Weak(0x60)+Rc<EventQueue>+Weak<Mod>+HashSet<u32>(0x484d10){_ND}"),
    (0x47C310, "function_history_recorder", "FunctionHistoryRecorder", [0x9584F8], 0x38, [0x47ABE0], False, _PD,
     f"FunctionHistoryRecorder{_WD}", {"dcalls": [MOD_WEAK_DROP, 0x47D970], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN]},
     f"Any vt 0x9584f8+0x0(sz=0x38); drops Weak(0x48)+Rc<EventQueue>+Weak<Mod>+Vec<function_history_recorder::FunctionData>(0x47d970){_ND}"),
    (0x47C410, "graphwar_function_manager", "GraphwarFunctionManager", [0x958558], 0x28, [0x47AC60], False, _PD,
     "GraphwarFunctionManager", {"dcalls": [MOD_WEAK_DROP], "rcalls": [EVQ_DROP_SLOW, 0x43D1F0, DEALLOC_FN]},
     f"Any vt 0x958558+0x0(sz=0x28); drops Weak(0x38)+Rc<EventQueue>+Weak<Mod>+Arc<Mutex<FunctionData>>(0x43d1f0){_ND}"),
    (0x47C4E0, "graphwar_graphics_manager", "GraphwarGraphicsManager", [0x958458], 0xB0, [0x47ABB0], False, _PD,
     "GraphwarGraphicsManager", {"dcalls": [MOD_WEAK_DROP, 0x484840], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN]},
     f"Any vt 0x958458+0x0(sz=0xb0); drops Weak(0xc0)+Rc<EventQueue>+Weak<Mod>+3x RawTable<(u32,String)>(0x484840){_ND}"),
    (0x47C830, "graphwar_obstacle_manager", "GraphwarObstacleManager", [0x958698], 0x58, [0x47AB40], False, _PD,
     f"GraphwarObstacleManager{_WD}", {"dcalls": [MOD_WEAK_DROP, 0x485110], "rcalls": [EVQ_DROP_SLOW, 0x43D410, DEALLOC_FN]},
     f"Any vt 0x958698+0x0(sz=0x58); drops Weak(0x68)+Rc<EventQueue>+Weak<Mod>+Arc<Mutex>(0x43d410)+RawTable(0x485110){_ND}"),
    (0x47CA10, "graphwar_plane_pos_manager", "GraphwarPlanePosManager", [0x9585F8], 0x20, [0x47AAE0], False, _PD,
     f"GraphwarPlanePosManager{_WD}", {"rcalls": [EVQ_DROP_SLOW, 0x43D490, DEALLOC_FN]},
     f"Any vt 0x9585f8+0x0(sz=0x20); drops Weak(0x30)+Rc<EventQueue>+Arc<Mutex<PlanePosData>>(0x43d490){_ND}"),
    (0x47CEF0, "graphwar_entity_effect_manager", "GraphwarEntityEffectManager", [0x958538], 0x50, [0x47AB70], False, _PD,
     "GraphwarEntityEffectManager", {"dcalls": [MOD_WEAK_DROP, 0x4841D0], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN]},
     f"Any vt 0x958538+0x0(sz=0x50); drops Weak(0x60)+Rc<EventQueue>+Weak<Mod>+RawTable<(u32,T)>(0x4841d0){_ND}"),
    (0x47CFC0, "graphwar_computer_player_manager", "GraphwarComputerPlayerManager", [0x958578], 0x50, [0x47AC30], True, "std_joinhandle_mpmc_drop",
     f"GraphwarComputerPlayerManager{_WD}", {"dcalls": [0x480820, MOD_WEAK_DROP, 0x484D40], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN]},
     f"Any vt 0x958578+0x0(sz=0x50); drops RawTable<(u32,BotData)> via 0x480820 (pthread_detach 0x90c7f0 + mpmc::Receiver::drop 0x404df0){_ND}"),
    (0x47D290, "graphwar_server_connection_handler", "GraphwarServerConnectionHandler", [0x9583F8], 0x88, [0x47AC10], True, "std_owned_fd_close",
     f"GraphwarServerConnectionHandler{_WD}", {"dcalls": [MOD_WEAK_DROP], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN], "symcalls": ["close"]},
     "Any vt 0x9583f8+0x0(sz=0x88); closes TcpListener(+0x80) & HashMap<u32,TcpStream>(+0x10) fds via libc::close (std OwnedFd::drop); matches src/graphwar_server_connection_handler.rs"),
    (0x47D8F0, "graphwar_ban_list", "GraphwarBanList", [0x958498], 0x68, [0x47AB00], False, _PD,
     "GraphwarBanList", {"rcalls": [DEALLOC_FN], "pure_dealloc": True},
     f"Any vt 0x958498+0x0(sz=0x68); deallocs 2 RawTables via __rust_dealloc only{_ND}"),
]

# 54 remaining drop-related FDEs (total drop = 19 + 54 = 73)
DROP_SPECS: List[Tuple[int, str, str, str, str, bool, str, str, Dict[str, object], str]] = [
    (0x3B80B0, "graphwarrust", "graphwar_server_broker_handler::GraphwarServerBrokerHandler", _U,
     _dip(f"{_OPT}<{GW}graphwar_server_broker_handler::GraphwarServerBrokerHandler>"), True, "std_owned_fd_close",
     "GraphwarServerBrokerHandler", {"callers": [0x3B7DD0], "dcalls": [0x4856A0], "rcalls": [0x43D4F0, DEALLOC_FN], "simd": True},
     f"called by GraphwarBackend::drop(0x3b7dd0); drops Arc<UdpSocket>(0x43d4f0->libc::close)+RawTable<(SocketAddr,GameInfo)>(0x4856a0){_ND}"),
    (0x3B8830, "clap_builder", "clap_builder::error::ErrorInner", _U,
     _dip(f"{_OPT}<{_BOX}<dyn core::error::Error + core::marker::Send + core::marker::Sync>>"), False, _PV,
     f"{_DG}clap_builder::error::ErrorInner>", {"callers": [0x3B8B40, 0x3BB1D0], "rcalls": [DEALLOC_FN], "vcall": True},
     "null-checked Box<dyn Error+Send+Sync> drop called by clap ErrorInner drop(0x3b8b40,0x3bb1d0)"),
    (0x3BACC0, "clap_builder", "clap_builder::error::context::ContextValue", _U,
     _dip("clap_builder::error::context::ContextValue"), False, _PD,
     f"{_DG}clap_builder::error::context::ContextValue>", {"callers": [0x3B8B40], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by clap ErrorInner drop(0x3b8b40); tag!=2 deallocs String(align 1)"),
    (0x3C73F0, "godot_core", "godot_core::builtin::GString", _U,
     _dip("alloc::vec::into_iter::IntoIter<godot_core::builtin::strings::gstring::GString>"), True, "godot_ffi_gstring_destroy",
     f"{_DG}alloc::vec::into_iter::IntoIter<godot_core::builtin::strings::gstring::GString>>",
     {"callers": [0x3BF8A0], "rcalls": [0x8CF4B0, DEALLOC_FN], "godot_ffi_destroy": True},
     "called by ReplayReader::load_games(0x3bf8a0); loops Godot FFI [0x9c18f0+0x11e0](string_destroy)+guard(0x8cf4b0)"),
    (0x3C7AF0, "alloc", "alloc::boxed::Box<dyn FnMut>", _I,
     _dip(f"{_BOX}<dyn FnMut(...)> [ICF: {FM_GSM} | FnMut(&str)]"), False, _PV,
     "GraphwarGameStateManager", {"callers": [0x3C8590, 0x3CC9D0, 0x3CCA90], "rcalls": [DEALLOC_FN], "vcall": True},
     "ICF fat-ptr Box<dyn FnMut> drop across GameStateManager IntoIter & ButtonManager subscribers"),
    (0x3C7BE0, "core", "core::iter::adapters::chain::Chain", _U,
     _dip(f"core::iter::adapters::chain::Chain<core::iter::sources::once::Once<{_STR}>, alloc::vec::into_iter::IntoIter<{_STR}>>"), False, _PD,
     f"{_DG}core::iter::adapters::chain::Chain<core::iter::sources::once::Once<{_STR}>, alloc::vec::into_iter::IntoIter<{_STR}>>>",
     {"callers": [0x3BFB50], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by RootNode::user_args(0x3bfb50); niche 0x8000000000000002 Once<String>+IntoIter<String>"),
    (0x3C87A0, "chrono", "chrono::format::Item", _U,
     _dip("chrono::format::Item"), False, _PD,
     f"{_DG}chrono::format::Item>", {"callers": [0x3CD650], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by chrono(0x3cd650) from ReplayScreenControl; tag 1|3 deallocs String(align 1)"),
    (0x3C9B70, "alloc", "alloc::vec::Vec<String|OsString>", _I,
     _dip(f"{_VEC}<{_STR}> | {_VEC}<std::ffi::os_str::OsString>"), False, _PD,
     f"{_DG}{_VEC}<{_STR}>>", {"callers": [0x3BF8A0, 0x3BFB50, 0x3C0030], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "ICF Vec<String>/Vec<OsString> drop (stride 0x18) across ReplayReader & RootNode::user_args"),
    (0x3CA490, "alloc", "alloc::vec::into_iter::IntoIter<String>", _U,
     f"<alloc::vec::into_iter::IntoIter<{_STR}> as {DT}>::drop", False, _PD,
     f"<alloc::vec::into_iter::IntoIter<{_STR}> as {DT}>::drop",
     {"callers": [0x3C0030, 0x3CCB50], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "IntoIter<String> drop (div-by-24, stride 0x18) called by user_args/Splice"),
    (0x3CD3F0, "tiny_http", "tiny_http::common::Header", _U,
     f"<alloc::vec::into_iter::IntoIter<{_TH}common::Header> as {DT}>::drop", False, _PD,
     f"<alloc::vec::into_iter::IntoIter<{_TH}common::Header> as {DT}>::drop",
     {"callers": [0x446F70], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by tiny_http/src/response.rs:534(0x446f70); IntoIter<Header> stride 0x30"),
    (0x400A40, "graphwarrust", "graphwar_function_evolutionator::FunctionResult", _U,
     _dip(f"{_VEC}<{GW}graphwar_function_evolutionator::FunctionResult>"), False, _PD,
     f"{_DG}{_VEC}<{GW}graphwar_function_evolutionator::FunctionResult>>",
     {"callers": [0x3F27D0, 0x3F99E0], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "mpmc channel Vec<FunctionResult> drop (stride 0x30) for ComputerPlayerManager workers"),
    (0x401AE0, "std", "std::sync::mpmc::error::TrySendError", _U,
     _dip(f"{_RES}<(), std::sync::mpmc::error::TrySendError<{_VEC}<{GW}graphwar_function_evolutionator::FunctionResult>>>"), False, _PD,
     f"SendTimeoutError<{_VEC}<{GW}graphwar_function_evolutionator::FunctionResult>>",
     {"callers": [0x3F27D0], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by mpmc::mod.rs:401(0x3f27d0); 3-variant Result/TrySendError dropping Vec<FunctionResult>(stride 0x30)"),
    (0x402700, "graphwarrust", "graphwar_game_recorder::EventInfo", _U,
     _dip(f"{_VEC}<{GW}graphwar_game_recorder::EventInfo>"), False, _PD,
     f"{_DG}{_VEC}<{GW}graphwar_game_recorder::EventInfo>>",
     {"callers": [0x3F7770, 0x3FA4A0], "dcalls": [0x3C9950], "rcalls": [DEALLOC_FN]},
     "mpmc channel Vec<EventInfo> drop (stride 0x50, elem GraphwarEvent 0x3c9950)"),
    (0x43B940, "tiny_http", "tiny_http::response::Response", _U,
     _dip(f"{_TH}response::Response<std::io::cursor::Cursor<{_VEC}<u8>>>"), False, _PD,
     f"{_DG}{_TH}response::Response<core::io::cursor::Cursor<{_VEC}<u8>>>>",
     {"callers": [0x446F70], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "CGU#1 called by tiny_http/src/response.rs:534(0x446f70); body Vec<u8>+headers Vec<Header>(stride 0x30)"),
    (0x43BA50, "graphwarrust", "graphwar_crash_reporter::GraphwarCrashReporter", _U,
     _dip(f"<{GW}graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{{closure#0}}"), False, _PD,
     f"{_DG}<{GW}graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{{closure#0}}>",
     {"callers": [0x438220, 0x439850], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by __rust_begin_short_backtrace(0x438220) & spawn_unchecked(0x439850); drops 2 captured Strings"),
    (0x43BDC0, "alloc", "alloc::boxed::Box<dyn ...>", _I,
     _dip(f"{_BOX}<dyn ...> [ICF: FnOnce() thread closure | {FM_EV}]"), False, _PV,
     f"{_DG}{_BOX}<std::thread::lifecycle::ThreadInit>>",
     {"callers": [0x43C6A0, 0x43DFC0], "rcalls": [DEALLOC_FN], "vcall": True},
     "ICF fat-ptr Box<dyn> drop shared by ThreadInit(0x43c6a0) & HashMap<u32,Box<dyn FnMut>>::insert(0x43dfc0)"),
    (0x43C090, "graphwarrust", "graphwar_backend::GraphwarBackend", _U,
     _dip(f"({_STR}, {_BOX}<{FM_EV}>)"), False, _PV,
     "GraphwarBackend>::subscribe_to_event_with_id", {"callers": [0x4439A0], "rcalls": [DEALLOC_FN], "vcall": True},
     "called by HashMap::insert(0x4439a0<-Backend 0x514b40); drops String(+0)+Box<dyn FnMut>(+0x18)"),
    (0x43C6A0, "std", "std::thread::lifecycle::ThreadInit", _U,
     _dip("std::thread::lifecycle::ThreadInit"), False, _PV,
     f"{_DG}std::thread::lifecycle::ThreadInit>", {"callers": [0x438D20, 0x439260], "dcalls": [0x43BDC0], "rcalls": [0x904590, DEALLOC_FN], "vcall": True},
     "called by std::thread::Builder::spawn_unchecked_(0x438d20/0x439260); drops Arc<ThreadInner>+Box<dyn FnOnce()>"),
    (0x43C8E0, "graphwarrust", "graphwar_level_manager::LevelData", _U,
     _dip(f"{GW}graphwar_level_manager::LevelData"), False, _PD,
     f"{_DG}{GW}graphwar_level_manager::LevelData>", {"callers": [0x442AA0], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by HashMap<String,LevelData>::insert(0x442aa0<-LevelManager::new); drops title+description Strings"),
    (0x43CB70, "graphwarrust", "graphwar_function_manager::FunctionState", _U,
     _dip(f"{GW}graphwar_function_manager::FunctionState"), False, _PD,
     "graphwar_function_manager::FunctionState", {"callers": [0x4413B0], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by HashMap<u32,FunctionState>::insert(0x4413b0); drops MathFunction Vec+2 Option<String>+Option<Vec>"),
    (0x43CDA0, "graphwarrust", "graphwar_computer_player_manager::SoldierBotData", _U,
     _dip(f"{GW}graphwar_computer_player_manager::SoldierBotData"), False, _PD,
     f"{_DG}{GW}graphwar_computer_player_manager::SoldierBotData>", {"callers": [0x43E500], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by HashMap<u32,SoldierBotData>::insert(0x43e500); drops winner Vec+population Vec<graphwar_function_evolutionator::FunctionResult>(stride 0x30)"),
    (0x43CF50, "alloc", "alloc::sync::ArcInner<std::thread::lifecycle::Packet<()>>", _U,
     _dip("alloc::sync::ArcInner<std::thread::lifecycle::Packet<()>>"), True, "std_thread_packet_drop",
     f"{_DG}alloc::sync::ArcInner<std::thread::lifecycle::Packet<()>>>",
     {"callers": [0x438D20, 0x439260, 0x439850, 0x439E80, 0x43A460], "dcalls": [0x508CE0, 0x43C3C0, 0x43B9F0, 0x43BFA0], "rcalls": [0x8F4750, 0x696410, 0x90B601, 0x905C80, DEALLOC_FN], "vcall": True},
     "5 spawn allocation pads: ArcInner strong/weak at +0/+8, Packet scope +16, result +24; inlined Packet::drop, abort on payload drop panic"),
    (0x45E400, "graphwarrust", "graphwar_shot_calculator::GraphwarShotResult", _U,
     _dip(f"{_VEC}<{GW}graphwar_shot_calculator::GraphwarShotResult>"), False, _PD,
     f"{_DG}{_VEC}<{GW}graphwar_shot_calculator::GraphwarShotResult>>",
     {"callers": [0x460720], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by 0x460720(<-calculate_shot_results); stride 0x20 Option<Vec<(f64,f64)>> dealloc"),
    (0x45E490, "graphwarrust", "graphwar_function_evolutionator::FunctionResult", _U,
     _dip(f"{_VEC}<{GW}graphwar_function_evolutionator::FunctionResult>"), False, _PD,
     f"{_DG}{_VEC}<{GW}graphwar_function_evolutionator::FunctionResult>>",
     {"callers": [0x4604C0, 0x4605F0], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by driftsort_main<FunctionResult>(0x4604c0/0x4605f0); sort scratch Vec(stride 0x30)"),
    (0x45E8D0, "http", "http::header::map::HeaderMap", _U,
     _dip(f"{_VEC}<http::header::map::Bucket<http::header::value::HeaderValue>>"), False, _PV,
     f"{_DG}http::header::map::Bucket<http::header::value::HeaderValue>>",
     {"callers": [0x45E5D0], "rcalls": [DEALLOC_FN], "bytes_vt18": True},
     "CGU#1 called by Result<reqwest::Response,Error> drop(0x45e5d0); stride 0x48 calls bytes::Bytes vtable+0x18"),
    (0x45E9A0, "tiny_http", "tiny_http::response::Response", _U,
     _dip(f"{_TH}response::Response<std::io::cursor::Cursor<{_VEC}<u8>>>"), False, _PD,
     f"{_DG}{_TH}response::Response<core::io::cursor::Cursor<{_VEC}<u8>>>>",
     {"callers": [0x461890], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "CGU#2 called by tiny_http/src/request.rs:438(0x461890); body Vec<u8>+headers Vec<Header>(stride 0x30)"),
    (0x45EAB0, "reqwest", "reqwest|tiny_http Option<Box<dyn ...>>", _I,
     _dip(f"{_OPT}<{_BOX}<dyn ...>> [ICF: reqwest Error source | tiny_http Request reader]"), False, _PV,
     f"{_DG}{_TH}request::Request>", {"callers": [0x45E5D0, 0x45F230], "rcalls": [DEALLOC_FN], "vcall": True},
     "ICF null-checked Option<Box<dyn>> drop shared by Result<reqwest::Response,Error> & tiny_http::Request"),
    (0x45F210, "alloc", _STR, _U,
     _dip(_STR), False, _PD, f"{_DG}{_STR}>", {"vt_base": 0x957510, "vt_delta": 0, "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "24B String drop at vt 0x957510+0x0(sz=24,al=8) ref by minimp4/client(0x461470)"),
    (0x45F490, "http", "http::extensions::Extensions", _U,
     _dip("http::extensions::Extensions"), False, _PD,
     f"{_DG}http::extensions::Extensions>", {"callers": [0x45E5D0], "dcalls": [0x4843B0], "rcalls": [DEALLOC_FN], "dealloc_sz": 0x20},
     "CGU#1 called by Result<reqwest::Response,Error> drop(0x45e5d0); Extensions AnyMap(0x4843b0)+Box(0x20,8)"),
    (0x45F4F0, "url", "url::Url", _U,
     _dip(f"{_BOX}<url::Url>"), False, _PD,
     "url::Url", {"callers": [0x45E5D0], "rcalls": [DEALLOC_FN], "dealloc_sz": 0x58, "pure_dealloc": True},
     "CGU#1 called by Result<reqwest::Response,Error> drop(0x45e5d0); Url String+Box(0x58,8)"),
    (0x45F610, "reqwest", "reqwest|tiny_http Box<dyn ...>", _I,
     _dip(f"{_BOX}<dyn ...> [ICF: reqwest Body/Error | tiny_http Read]"), False, _PV,
     f"{_DG}{_RQ}async_impl::body::Body>", {"callers": [0x45E5D0, 0x461890], "rcalls": [DEALLOC_FN], "vcall": True},
     "ICF non-null Box<dyn> drop shared by Result<reqwest::Response,Error> & tiny_http Request::respond"),
    (0x45F7A0, "tiny_http", "tiny_http::common::Header", _U,
     _dip(f"{_VEC}<{_TH}common::Header>"), False, _PD,
     f"{_DG}{_VEC}<{_TH}common::Header>>", {"callers": [0x45F230], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by drop_in_place<tiny_http::Request>(0x45f230); drops Vec<Header>(stride 0x30)"),
    (0x45FDA0, "tiny_http", "tiny_http::response::Response", _U,
     _dip(f"{_TH}response::Response<std::io::util::Empty>"), False, _PD,
     f"{_DG}{_TH}response::Response<core::io::util::Empty>>", {"callers": [0x461AA0], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by tiny_http/src/request.rs:438(0x461aa0); drops headers Vec<Header>(+0x20,stride 0x30)"),
    (0x45FE40, "graphwarrust", "graphwar_event_handler::GraphwarEventHandler", _U,
     _dip(f"{GW}graphwar_event_handler::GraphwarEventHandler"), False, _PD,
     f"RawTable<(core::mem::Discriminant<{GW}graphwar_event::GraphwarEvent>",
     {"callers": [0x45F9D0], "dcalls": [0x484A80, 0x485990], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN], "simd": True},
     f"called by drop_in_place<GameServerData>(0x45f9d0); drops Rc<EventQueue>+subscriber RawTable{_ND}"),
    (0x4803A0, "graphwarrust", "graphwar_computer_player_manager::SoldierBotData", _U,
     f"<hashbrown::raw::RawTable<(u32, {GW}graphwar_computer_player_manager::SoldierBotData)> as {DT}>::drop", False, _PD,
     f"<hashbrown::raw::RawTable<(u32, {GW}graphwar_computer_player_manager::SoldierBotData)> as {DT}>::drop",
     {"callers": [0x480820], "rcalls": [DEALLOC_FN], "simd": True, "pure_dealloc": True},
     "called by drop_in_place<(u32,BotData)>(0x480820); SIMD RawTable stride 0x58 deallocating SoldierBotData Vecs"),
    (0x4DA0C0, "http", "http::header::map::HeaderMap", _U,
     _dip(f"{_VEC}<http::header::map::Bucket<http::header::value::HeaderValue>>"), False, _PV,
     f"{_DG}http::header::map::Bucket<http::header::value::HeaderValue>>",
     {"callers": [0x4D9D60], "rcalls": [DEALLOC_FN], "bytes_vt18": True},
     "CGU#2 called by Result<reqwest::Response,Error> drop(0x4d9d60<-CrashReporter); stride 0x48 bytes::Bytes vtable+0x18"),
    (0x4DA690, "http", "http::extensions::Extensions", _U,
     _dip("http::extensions::Extensions"), False, _PD,
     f"{_DG}http::extensions::Extensions>", {"callers": [0x4D9D60], "dcalls": [0x4843B0], "rcalls": [DEALLOC_FN], "dealloc_sz": 0x20},
     "CGU#2 called by Result<reqwest::Response,Error> drop(0x4d9d60<-CrashReporter); Extensions AnyMap(0x4843b0)+Box(0x20,8)"),
    (0x4DA6F0, "url", "url::Url", _U,
     _dip(f"{_BOX}<url::Url>"), False, _PD,
     "url::Url", {"callers": [0x4D9D60], "rcalls": [DEALLOC_FN], "dealloc_sz": 0x58, "pure_dealloc": True},
     "CGU#2 called by Result<reqwest::Response,Error> drop(0x4d9d60<-CrashReporter); Url String+Box(0x58,8)"),
    (0x520E90, "graphwarrust", "graphwar_obstacle_manager::GraphwarObstacleManager", _U,
     _wdrop("graphwar_obstacle_manager::GraphwarObstacleManager"), False, _PD,
     f"GraphwarObstacleManager{_WD}", {"callers": [0x523020], "rcalls": [DEALLOC_FN], "dealloc_sz": 0x68, "pure_dealloc": True},
     "29B Weak::drop unwind helper called by Rc::new_cyclic<ObstacleManager>(0x523020); deallocs(0x68,8)"),
    (0x520EB0, "graphwarrust", "graphwar_plane_pos_manager::GraphwarPlanePosManager", _U,
     _wdrop("graphwar_plane_pos_manager::GraphwarPlanePosManager"), False, _PD,
     f"GraphwarPlanePosManager{_WD}", {"callers": [0x523250], "rcalls": [DEALLOC_FN], "dealloc_sz": 0x30, "pure_dealloc": True},
     "29B Weak::drop unwind helper called by Rc::new_cyclic<PlanePosManager>(0x523250); deallocs(0x30,8)"),
    (0x520F30, "graphwarrust", "graphwar_server_connection_handler::GraphwarServerConnectionHandler", _U,
     _dip(f"<{GW}graphwar_server_connection_handler::GraphwarServerConnectionHandler>::new::{{closure#0}}"), True, "std_owned_fd_close",
     f"{_DG}<{GW}graphwar_server_connection_handler::GraphwarServerConnectionHandler>::new::{{closure#0}}>",
     {"callers": [0x5229D0], "dcalls": [0x520E70], "rcalls": [EVQ_DROP_SLOW, DEALLOC_FN], "symcalls": ["close"]},
     f"called by Rc::new_cyclic<ServerConnectionHandler>(0x5229d0); closes TcpListener fd(+0x20) via libc::close+Rc<EventQueue>+Weak<Mod>{_ND}"),
    (0x521000, "graphwarrust", "button_manager::ButtonManager", _U,
     _wdrop("button_manager::ButtonManager"), False, _PD,
     "ButtonManager", {"callers": [0x524F70], "rcalls": [DEALLOC_FN], "dealloc_sz": 0x40, "pure_dealloc": True},
     "29B Weak::drop called by Rc<RefCell<ButtonManager>>::drop_slow(0x524f70); deallocs(0x40,8)"),
    (0x521280, "graphwarrust", "graphwar_{8_0x60B_managers}", _I,
     _wdrop("{Name|Rank|Soldier|Player|Life|Target|Effect|EntityEffect|TickHandler|ComputerPlayer}Manager"), False, _PD,
     f"GraphwarTargetManager{_WD}", {"callers": [0x525050, 0x525530, 0x5272B0], "rcalls": [DEALLOC_FN], "dealloc_sz": 0x60, "pure_dealloc": True},
     "29B ICF Weak::drop called by 8 0x60B manager Rc::drop_slow fns; deallocs(0x60,8)"),
    (0x5212E0, "graphwarrust", "graphwar_color_manager::GraphwarColorManager", _U,
     _wdrop("graphwar_color_manager::GraphwarColorManager"), False, _PD,
     f"GraphwarColorManager{_WD}", {"callers": [0x524660], "rcalls": [DEALLOC_FN], "dealloc_sz": 0x90, "pure_dealloc": True},
     "29B Weak::drop called by Rc<RefCell<ColorManager>>::drop_slow(0x524660); deallocs(0x90,8)"),
    (0x521450, "graphwarrust", "graphwar_play_screen_control::GraphwarPlayScreenControl", _U,
     _wdrop("graphwar_play_screen_control::GraphwarPlayScreenControl"), False, _PD,
     f"GraphwarPlayScreenControl{_WD}", {"callers": [0x527740], "rcalls": [DEALLOC_FN], "dealloc_sz": 0xA8, "pure_dealloc": True},
     "29B Weak::drop called by Rc<RefCell<PlayScreenControl>>::drop_slow(0x527740); deallocs(0xa8,8)"),
    (0x521470, "graphwarrust", "graphwar_client_connection_handler::GraphwarClientConnectionHandler", _U,
     _wdrop("graphwar_client_connection_handler::GraphwarClientConnectionHandler"), False, _PD,
     f"GraphwarClientConnectionHandler{_WD}", {"callers": [0x524520], "rcalls": [DEALLOC_FN], "dealloc_sz": 0x88, "pure_dealloc": True},
     "29B Weak::drop called by Rc<RefCell<ClientConnectionHandler>>::drop_slow(0x524520); deallocs(0x88,8)"),
    (0x521D70, "alloc", "alloc::rc::Weak<dyn core::any::Any>", _U,
     f"<alloc::rc::Weak<dyn core::any::Any> as {DT}>::drop", False, _PD,
     "<alloc::rc::Rc<dyn core::any::Any>>::drop_slow", {"callers": [0x526CF0], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "58B Weak<dyn Any>::drop called by Rc<dyn Any>::drop_slow(0x526cf0); dynamic RcInner layout + __rust_dealloc"),
    (0x521F60, "graphwarrust", "graphwar_audio_control::EffectAudioData", _U,
     _dip(f"{_VEC}<{GW}graphwar_audio_control::EffectAudioData>"), True, "game_custom_drop_queue_free",
     f"{_DG}{_VEC}<{GW}graphwar_audio_control::EffectAudioData>>",
     {"callers": [0x5268D0], "dcalls": [GD_UPCAST_FN, 0x3C9DE0], "rcalls": [GD_VALID_FN, GD_QUEUE_FREE_FN, DEALLOC_FN], "strings": ["upcast_ref"]},
     "INLINED CUSTOM GAME Drop (EffectAudioData::drop): AudioControl::drop_slow(0x5268d0) loops stride 0x18 calling is_instance_valid->upcast_ref->Node::queue_free; ALREADY IMPL in src/graphwar_audio_control.rs:382"),
    (0x5A9940, "alloc", _STR, _U,
     _dip(_STR), False, _PD, f"{_DG}{_STR}>", {"vt_base": 0x96A560, "vt_delta": 0, "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "24B String drop CGU copy at vt 0x96a560+0x0(sz=24,al=8) in reqwest/hyper"),
    (0x6DD790, "tiny_http", "tiny_http::util::messages_queue::MessagesQueue", _U,
     _dip(f"{_TH}util::messages_queue::MessagesQueue<{_TH}Message>"), True, "third_party_tiny_http_drop",
     f"MessagesQueue<{_TH}Message>", {"callers": [0x6DE750], "dcalls": [0x6DE3F0], "rcalls": [DEALLOC_FN]},
     "called by tiny_http::Server::new(0x6de750); drops VecDeque<Message>(0x6de3f0->0x6dda80->Request::drop 0x6d3b80) + dealloc(cap*0xb0,8)"),
    (0x6DDA60, "alloc", _STR, _U,
     _dip(_STR), False, _PD, f"{_DG}{_STR}>", {"vt_base": 0x975D78, "vt_delta": 0, "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "24B String drop CGU copy at vt 0x975d78+0x0(sz=24,al=8) in tiny_http"),
    (0x6DDDA0, "tiny_http", "tiny_http::connection::ConfigListenAddr", _U,
     _dip(f"{_TH}connection::ConfigListenAddr"), False, _PD,
     f"{_DG}{_TH}connection::ConfigListenAddr>", {"callers": [0x6DE750], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by tiny_http::Server::new(0x6de750); tag=0 Vec<SocketAddr>(stride 0x20,al 4) else String(al 1)"),
    (0x6DDE80, "tiny_http", "tiny_http::common::Header", _U,
     _dip(f"{_OPT}<{_TH}common::Header>"), False, _PD,
     f"{_DG}{_TH}common::Header>", {"callers": [0x6DE750], "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "called by tiny_http::Server::new(0x6de750); niche neg/jo on Header field+value AsciiStrings"),
    (0x91D6F0, "alloc", _STR, _U,
     _dip(_STR), False, _PD, f"{_DG}{_STR}>", {"vt_base": 0x9B6710, "vt_delta": 0, "rcalls": [DEALLOC_FN], "pure_dealloc": True},
     "24B String drop (alloc/fmt CGU) at vt 0x9b6710+0x0(sz=24,al=8) for <String as fmt::Write>"),
]

# 17 non-drop FDEs (0x43cc10 was misclassified general_body_gt32 in Task H; actually FunctionAudioData drop glue)
NONDROP_SPECS: List[Tuple[int, str, str, str, str, bool, str, str, Dict[str, object], str]] = [
    (0x3E6110, "core", "core::fmt::Debug<&String>", _U, f"<&{_STR} as {_FMT}Debug>::fmt", False, _SF,
     f"<&{_STR} as {_FMT}Debug>::fmt", {"vt_base": 0x954D30, "vt_delta": 0x18, "rcalls": [FMT_STR_DBG_FN]},
     "20B fmt delegate at 5 vts+0x18(incl. 0x954d30) -> tail-jmp <str as Debug>::fmt(0x92eeb0)"),
    (0x3E6150, "core", "core::fmt::Display<&String>", _U, f"<&{_STR} as {_FMT}Display>::fmt", False, _SF,
     f"<&{_STR} as {_FMT}Display>::fmt", {"leas": [0x3CD650], "rcalls": [FMT_STR_DISP_FN]},
     "20B fmt fn-ptr taken by chrono(0x3cd650) -> tail-jmp <str as Display>::fmt(0x92f250)"),
    (0x435FE0, "core", "core::fmt::Debug<()>", _U, f"<() as {_FMT}Debug>::fmt", False, _SF,
     f"<&() as {_FMT}Debug>::fmt", {"vt_base": 0x955AB8, "vt_delta": 0x18, "rcalls": [FMT_PAD_FN], "strings": ["()"]},
     "21B fmt stub CGU#1 at ZST vt 0x955ab8+0x18(sz=0,al=1); writes '()'[2] -> tail-jmp Formatter::pad(0x9240f0)"),
    (0x4361A0, "godot_core", "godot_core::init::GraphwarExtension", _U,
     f"godot_core::init::ffi_initialize_layer::<{GW}GraphwarExtension>", True, "gdext_init_entrypoint",
     f"godot_core::init::ffi_initialize_layer::<{GW}GraphwarExtension>",
     {"leas": [0x436030], "dcalls": [0x420F10], "rcalls": [0x8DBC30, 0x925410, DEALLOC_FN], "loc_sub": "godot-core/src/init/mod.rs"},
     "gdext C FFI initialize callback reg by gdext_rust_init(0x436030); invokes 0x420f10->0x3b5290(on_level_init); ALREADY IMPL in src/lib.rs:95"),
    (0x43AC80, "core", "core::fmt::Debug<&()>", _U, f"<&() as {_FMT}Debug>::fmt", False, _SF,
     f"<&() as {_FMT}Debug>::fmt", {"vt_base": 0x952678, "vt_delta": 0x18, "rcalls": [FMT_PAD_FN], "strings": ["()"]},
     "21B fmt stub CGU#2 at 5 vts+0x18(incl. 0x952678,sz=8,al=8); writes '()'[2] -> tail-jmp Formatter::pad(0x9240f0)"),
    (0x43CC10, "graphwarrust", "graphwar_audio_control::FunctionAudioData", _U,
     _dip(f"{GW}graphwar_audio_control::FunctionAudioData"), True, "game_custom_drop_queue_free",
     f"{_DG}{GW}graphwar_audio_control::FunctionAudioData>",
     {"callers": [0x443780], "dcalls": [GD_UPCAST_FN], "rcalls": [GD_VALID_FN, GD_QUEUE_FREE_FN, 0x524850], "strings": ["upcast_ref"]},
     "INLINED CUSTOM GAME Drop (FunctionAudioData::drop; misclassified non-drop in Task H): HashMap::insert(0x443780) calls is_instance_valid->upcast_ref->Node::queue_free+Rc<Vec<i16>>::drop_slow; ALREADY IMPL in src/graphwar_audio_control.rs:424"),
    (0x5812D0, "reqwest", "reqwest::blocking::wait::timeout", _U,
     f"{_RQ}blocking::wait::timeout::<<{_RQ}async_impl::response::Response>::text::{{closure#0}}, {_STR}, {_RQ}error::Error>", True, "reqwest_blocking_wait",
     f"{_RQ}blocking::wait::timeout::<<{_RQ}async_impl::response::Response>::text::{{closure#0}}, {_STR}, {_RQ}error::Error>",
     {"callers": [0x52F450], "loc_sub": "reqwest-0.12.5/src/blocking/wait.rs", "strings": ["reqwest::blocking::wait"]},
     "2150B reqwest blocking wait/poll loop called by Response::text(0x52f450); third-party HTTP crate"),
    (0x5916E0, "reqwest", "reqwest::error::TimedOut", _U, f"<{_RQ}error::TimedOut as {_FMT}Display>::fmt", False, _SF,
     f"<{_RQ}error::TimedOut as core::error::Error>",
     {"vt_base": 0x964870, "vt_delta": 0x20, "rcalls": [FMT_WRITE_STR_FN], "strings": ["operation timed out"]},
     "21B fmt stub at 4 reqwest vts(incl. 0x964870+0x20); writes 'operation timed out'[19] -> tail-jmp write_str(0x9245a0)"),
    (0x8DBD90, "godot_ffi", "core::fmt::Display<&str>", _U, f"<&str as {_FMT}Display>::fmt", False, _SF,
     f"<&&str as {_FMT}Display>::fmt", {"leas": [0x8CC640, 0x8CCB50], "rcalls": [FMT_STR_DISP_FN]},
     "19B fmt fn-ptr (godot-ffi CGU, 7 lea sites) -> tail-jmp <str as Display>::fmt(0x92f250)"),
    (0x8F3620, "std", "std::alloc::System", _U, "<std::alloc::System as core::alloc::global::GlobalAlloc>::dealloc", False, "libc_free_thunk",
     "std::alloc::System", {"callers": [DEALLOC_FN], "symcalls": ["free"]},
     "6B tail-jmp thunk (`jmp [free]`) called exclusively by __rust_dealloc(0x528070)"),
    (0x90CBC0, "std", "core::fmt::Display<&str>", _U, f"<&str as {_FMT}Display>::fmt", False, _SF,
     f"<&&str as {_FMT}Display>::fmt", {"leas": [0x8F1E70, 0x90DCC0], "rcalls": [FMT_STR_DISP_FN]},
     "19B fmt fn-ptr (std CGU, 10 lea sites) -> tail-jmp <str as Display>::fmt(0x92f250)"),
    (0x911000, "std", "core::fmt::Display<String>", _U, f"<{_STR} as {_FMT}Display>::fmt", False, _SF,
     f"<&{_STR} as {_FMT}Display>::fmt", {"leas": [0x90DCC0], "rcalls": [FMT_STR_DISP_FN]},
     "20B fmt fn-ptr (std unix.rs:178) -> tail-jmp <str as Display>::fmt(0x92f250)"),
    (0x91E360, "core", "core::fmt::Error", _U, f"<{_FMT}Error as {_FMT}Debug>::fmt", False, _SF,
     f"{_FMT}Error", {"vt_base": 0x9B66A8, "vt_delta": 0x18, "rcalls": [FMT_WRITE_STR_FN], "strings": ["Error"]},
     "21B fmt stub (alloc/fmt CGU) at vt 0x9b66a8+0x18; writes 'Error'[5] -> tail-jmp write_str(0x9245a0)"),
    (0x91E840, "alloc", _STR, _U, f"<{_STR} as {_FMT}Write>::write_fmt", False, _SF,
     f"<{_STR} as {_FMT}Write>::write_fmt", {"vt_base": 0x9B6710, "vt_delta": 0x28, "rcalls": [FMT_WRITE_FN]},
     "19B fmt::Write::write_fmt shim at vt 0x9b6710+0x28 -> tail-jmp core::fmt::write(0x924da0)"),
    (0x92C1F0, "core", "core::fmt::Display<&str>", _U, f"<&str as {_FMT}Display>::fmt", False, _SF,
     f"<&&str as {_FMT}Display>::fmt", {"leas": [0x920850, 0x925430], "rcalls": [FMT_PAD_FN]},
     "19B fmt fn-ptr (core CGU, 4 lea sites) -> tail-jmp Formatter::pad(0x9240f0)"),
    (0x92FD00, "core", "core::cell::BorrowError", _U, f"<core::cell::BorrowError as {_FMT}Display>::fmt", False, _SF,
     "core::cell::RefCell", {"leas": [0x925320], "rcalls": [FMT_PAD_FN], "strings": ["RefCell already mutably borrowed"]},
     "21B fmt fn-ptr (GOT 0x9bfb20, taken by 0x925320); writes 'RefCell already mutably borrowed'[32] -> Formatter::pad"),
    (0x92FD20, "core", "core::cell::BorrowMutError", _U, f"<core::cell::BorrowMutError as {_FMT}Display>::fmt", False, _SF,
     "core::cell::RefCell", {"leas": [0x9252F0], "rcalls": [FMT_PAD_FN], "strings": ["RefCell already borrowed"]},
     "21B fmt fn-ptr (GOT 0x9bfb18, taken by 0x9252f0); writes 'RefCell already borrowed'[24] -> Formatter::pad"),
]


def _fmt_refs(callers: Set[int], leas: Set[int], vts: List[Tuple[int, int, int, int, int]]) -> str:
    vt_s = ",".join(f"0x{b:x}+0x{d:x}" for b, d, _, _, _ in vts[:4])
    if len(vts) > 4:
        vt_s += f",...(+{len(vts) - 4})"
    base = f"calls={len(callers)};leas={len(leas)};vts={len(vts)}"
    return f"{base}@{vt_s}" if vts else base


def _fmt_outs(info: Dict[str, object]) -> str:
    parts: List[str] = []
    if info["dcalls"]:
        parts.append("d=" + ",".join(f"0x{x:x}" for x in sorted(set(info["dcalls"]))[:4]))
    if info["rcalls"]:
        parts.append("r=" + ",".join(f"0x{x:x}" for x in sorted(set(info["rcalls"]))[:4]))
    if info["symcalls"]:
        parts.append("sym=" + ",".join(sorted(set(info["symcalls"]))))
    if info["vcall_rax"]:
        parts.append("vcall_rax")
    if info["bytes_vt18"]:
        parts.append("bytes_vt18")
    if info["godot_ffi_destroy"]:
        parts.append("godot_ffi_11e0")
    if info["simd"]:
        parts.append("simd")
    return ";".join(parts) or "leaf"


def load_task_h_2hop() -> Dict[int, str]:
    """Read the exact 90 `game_2hop=true` FDEs and their `struct_family` from Task H TSV."""
    require(TASK_H_TSV.exists(), f"missing Task H fixture {TASK_H_TSV}")
    out: Dict[int, str] = {}
    with TASK_H_TSV.open("r", encoding="utf-8") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            if row.get("game_2hop") == "true":
                out[int(row["fde_start"], 16)] = row["struct_family"]
    require(len(out) == EXPECTED_TOTAL, f"Task H game_2hop count {len(out)} != {EXPECTED_TOTAL}")
    return out


def verify_checks(
    addr: int,
    info: Dict[str, object],
    chk: Dict[str, object],
    callers: Set[int],
    leas: Set[int],
    vts: List[Tuple[int, int, int, int, int]],
) -> None:
    for c in chk.get("callers", []):
        require(c in callers, f"0x{addr:x}: expected caller 0x{c:x} missing (got {[hex(x) for x in callers]})")
    for slot in chk.get("leas", []):
        require(slot in leas, f"0x{addr:x}: expected lea taker 0x{slot:x} missing")
    for d in chk.get("dcalls", []):
        require(d in info["dcalls"], f"0x{addr:x}: expected direct call 0x{d:x} missing")
    for r in chk.get("rcalls", []):
        require(r in info["rcalls"], f"0x{addr:x}: expected reloc/cached call 0x{r:x} missing")
    for sc in chk.get("symcalls", []):
        require(sc in info["symcalls"], f"0x{addr:x}: expected dynsym call {sc!r} missing")
    if "dealloc_sz" in chk:
        require(chk["dealloc_sz"] in info["imm_esi"], f"0x{addr:x}: dealloc size 0x{chk['dealloc_sz']:x} missing")
    if "vt_base" in chk:
        vb, vd = chk["vt_base"], chk["vt_delta"]
        require(any(b == vb and d == vd for b, d, _, _, _ in vts), f"0x{addr:x}: vtable 0x{vb:x}+0x{vd:x} missing")
    if chk.get("simd"):
        require(bool(info["simd"]), f"0x{addr:x}: expected SIMD pmovmskb")
    if chk.get("vcall"):
        require(bool(info["vcall_rax"]), f"0x{addr:x}: expected indirect vtable 'call rax'")
    if chk.get("bytes_vt18"):
        require(bool(info["bytes_vt18"]), f"0x{addr:x}: expected bytes::Bytes [reg+0x18] drop call")
    if chk.get("godot_ffi_destroy"):
        require(bool(info["godot_ffi_destroy"]), f"0x{addr:x}: expected Godot FFI [+0x11e0] string_destroy call")
    if chk.get("pure_dealloc"):
        bad_d = [x for x in info["dcalls"] if x != UNWIND_RESUME_FN]
        bad_r = [x for x in info["rcalls"] if x not in (DEALLOC_FN, ABORT_NOUNWIND_FN, ABORT_NOUNWIND_ALT)]
        require(not bad_d and not bad_r and not info["symcalls"] and not info["ind_calls"],
                f"0x{addr:x}: pure_dealloc violated (d={bad_d}, r={bad_r}, sym={info['symcalls']}, ind={info['ind_calls']})")
    if "loc_sub" in chk:
        sub = str(chk["loc_sub"])
        require(any(sub in fn for fn, _, _ in info["locs"]), f"0x{addr:x}: panic::Location {sub!r} missing")
    for needle in chk.get("strings", []):
        require(any(needle in s for s in info["strings"]), f"0x{addr:x}: rodata {needle!r} missing")


def _make_row(
    addr: int, info: Dict[str, object], fam: str, is_drop: bool, crate: str, owner: str,
    scope: str, sym: str, has_se: bool, se_kind: str, in_refs: str, out_sigs: str,
    xmatch: str, detail: str,
) -> Dict[str, str]:
    return {
        "fde_start": f"0x{addr:x}", "fde_end": f"0x{info['end']:x}", "fde_size": str(info["size"]),
        "has_lsda": "true" if info["lsda"] else "false", "h_struct_family": fam,
        "is_drop_related": "true" if is_drop else "false", "crate": crate, "owner": owner,
        "identity_scope": scope, "concrete_symbol": sym,
        "has_custom_drop_or_side_effect": "true" if has_se else "false", "side_effect_kind": se_kind,
        "src_gap": "-", "inner_certainty": _PI if scope == _I else _P, "verdict": "resolved",
        "evidence_grade": "观测", "in_refs": in_refs, "out_sigs": out_sigs,
        "xplat_match": xmatch, "evidence_detail": detail,
    }


def build_and_verify_rows(
    bin_elf: LinuxBinary, xplat: CrossPlatformIndex, ghidra_starts: Set[int], h_2hop: Dict[int, str]
) -> List[Dict[str, str]]:
    all_addrs = [r[0] for r in MGR_SPECS] + [r[0] for r in DROP_SPECS] + [r[0] for r in NONDROP_SPECS]
    target_set = set(all_addrs)
    require(len(all_addrs) == EXPECTED_TOTAL and len(target_set) == EXPECTED_TOTAL,
            f"spec count {len(all_addrs)}/{len(target_set)} != {EXPECTED_TOTAL}")
    require(target_set == set(h_2hop.keys()), "pinned 90 F1 targets do not match Task H game_2hop=true set")
    for a in target_set:
        require(a in bin_elf.fde_by_start and bin_elf.text_va <= a < bin_elf.text_end, f"0x{a:x} not a .text FDE start")
        require(a not in ghidra_starts, f"0x{a:x} overlaps frozen 13,263 Ghidra denominator")

    inc_call, inc_lea = bin_elf.scan_incoming(target_set)
    vts_by_addr = {a: bin_elf.inspect_vtable_slots(a) for a in target_set}
    rows: List[Dict[str, str]] = []

    for addr, mod, cls, vt_list, vt_sz, tid_list, has_se, se_kind, xkey, chk, detail in MGR_SPECS:
        info = bin_elf.analyze_fde(addr)
        vts = [v for v in vts_by_addr[addr] if v[1] == 0]
        require(sorted(v[0] for v in vts) == sorted(vt_list), f"0x{addr:x}: vtable bases mismatch")
        require(all(v[2] == vt_sz and v[3] == 8 for v in vts), f"0x{addr:x}: vtable size/align mismatch")
        require(sorted(v[4] for v in vts) == sorted(tid_list), f"0x{addr:x}: TypeId fn mismatch")
        require(not info["non_rc_stores"], f"0x{addr:x}: unexpected non-rc store {info['non_rc_stores']}")
        verify_checks(addr, info, chk, inc_call[addr], inc_lea[addr], vts)
        fam = h_2hop[addr]
        require(fam.startswith("dealloc_drop_glue"), f"0x{addr:x}: unexpected Task H family {fam}")
        rows.append(_make_row(
            addr, info, fam, True, "graphwarrust", f"{mod}::{cls}", _I if len(vt_list) > 1 else _U,
            _dip(_rcell(f"{mod}::{cls}")), has_se, se_kind, _fmt_refs(inc_call[addr], inc_lea[addr], vts),
            _fmt_outs(info), xplat.verify_key(xkey), detail,
        ))

    for is_drop, specs in ((True, DROP_SPECS), (False, NONDROP_SPECS)):
        for addr, crate, owner, scope, sym, has_se, se_kind, xkey, chk, detail in specs:
            info = bin_elf.analyze_fde(addr)
            vts = vts_by_addr[addr]
            verify_checks(addr, info, chk, inc_call[addr], inc_lea[addr], vts)
            if is_drop and not has_se:
                require(not info["non_rc_stores"], f"0x{addr:x}: unexpected non-rc store {info['non_rc_stores']}")
                require(not info["symcalls"], f"0x{addr:x}: unexpected dynsym call {info['symcalls']}")
            fam = h_2hop[addr]
            require(fam.startswith("dealloc_drop_glue") == is_drop, f"0x{addr:x}: Task H family {fam} mismatch")
            rows.append(_make_row(
                addr, info, fam, is_drop, crate, owner, scope, sym, has_se, se_kind,
                _fmt_refs(inc_call[addr], inc_lea[addr], vts), _fmt_outs(info), xplat.verify_key(xkey), detail,
            ))

    rows.sort(key=lambda r: int(r["fde_start"], 16))
    return rows


def render_tsv(rows: List[Dict[str, str]]) -> str:
    return "\n".join(["\t".join(HEADER)] + ["\t".join(r[c] for c in HEADER) for r in rows]) + "\n"


def validate_ledger_rows(rows: List[Dict[str, str]], expected: List[Dict[str, str]], xplat: CrossPlatformIndex) -> None:
    require(len(rows) == EXPECTED_TOTAL, f"row count {len(rows)} != {EXPECTED_TOTAL}")
    exp_by_addr = {r["fde_start"]: r for r in expected}
    seen: Set[str] = set()
    drop_cnt = nondrop_cnt = se_cnt = 0
    for r in rows:
        addr = r.get("fde_start", "")
        require(addr in exp_by_addr and addr not in seen, f"unexpected/duplicate address {addr}")
        seen.add(addr)
        require(r["identity_scope"] in ALLOWED_SCOPES, f"{addr}: bad scope {r['identity_scope']}")
        require(r["inner_certainty"] in ALLOWED_CERT, f"{addr}: bad certainty {r['inner_certainty']}")
        require(r["verdict"] in ALLOWED_VERDICTS, f"{addr}: bad verdict {r['verdict']}")
        require(r["evidence_grade"] in ALLOWED_GRADES, f"{addr}: bad grade {r['evidence_grade']}")
        require(r["side_effect_kind"] in ALLOWED_SE_KINDS, f"{addr}: bad side_effect_kind {r['side_effect_kind']}")
        require(r["is_drop_related"] in ("true", "false"), f"{addr}: bad is_drop_related")
        require(r["has_custom_drop_or_side_effect"] in ("true", "false"), f"{addr}: bad has_custom_drop_or_side_effect")
        require(":" in r["xplat_match"], f"{addr}: bad xplat_match")
        xplat.verify_key(r["xplat_match"].split(":", 1)[1])
        if r["is_drop_related"] == "true":
            drop_cnt += 1
        else:
            nondrop_cnt += 1
        if r["has_custom_drop_or_side_effect"] == "true":
            se_cnt += 1
        exp = exp_by_addr[addr]
        for col in HEADER:
            require(r[col] == exp[col], f"{addr}: col {col} mismatch: {r[col]!r} != {exp[col]!r}")
    require(drop_cnt == EXPECTED_DROP and nondrop_cnt == EXPECTED_NONDROP,
            f"drop/nondrop counts {drop_cnt}/{nondrop_cnt} != {EXPECTED_DROP}/{EXPECTED_NONDROP}")
    require(se_cnt == EXPECTED_SIDE_EFFECT, f"side_effect count {se_cnt} != {EXPECTED_SIDE_EFFECT}")


def check_verifier_hygiene() -> None:
    """AST self-check: zero `assert` statements and zero circular triage/scratch refs."""
    src = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(src, filename=__file__)
    asserts = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Assert)]
    require(not asserts, f"forbidden assert statements at lines {asserts}")
    b1, b2 = "global_" + "triage", ".agent-" + "work"
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.lineno > 35:
            val = node.value
            require(b1 not in val and b2 not in val, f"forbidden circular ref at line {node.lineno}")


def run_negative_tests(expected: List[Dict[str, str]], xplat: CrossPlatformIndex) -> None:
    def expect_fail(name: str, mutated: List[Dict[str, str]]) -> None:
        try:
            validate_ledger_rows(mutated, expected, xplat)
        except VerificationError:
            return
        raise VerificationError(f"negative test {name!r} unexpectedly PASSED")

    def mutate_addr(addr: str, col: str, val: str) -> List[Dict[str, str]]:
        m = copy.deepcopy(expected)
        for r in m:
            if r["fde_start"] == addr:
                r[col] = val
        return m

    expect_fail("missing_row", copy.deepcopy(expected[:-1]))
    m2 = copy.deepcopy(expected)
    m2[0]["concrete_symbol"], m2[1]["concrete_symbol"] = m2[1]["concrete_symbol"], m2[0]["concrete_symbol"]
    expect_fail("symbol_swap", m2)
    expect_fail("hide_custom_drop_0x43cc10", mutate_addr("0x43cc10", "has_custom_drop_or_side_effect", "false"))
    expect_fail("hide_custom_drop_0x521f60", mutate_addr("0x521f60", "has_custom_drop_or_side_effect", "false"))
    expect_fail("icf_downgrade_0x47bab0", mutate_addr("0x47bab0", "identity_scope", "unique"))
    expect_fail("invalid_evidence_grade", mutate_addr(expected[0]["fde_start"], "evidence_grade", "verified"))
    expect_fail("tampered_fde_size", mutate_addr(expected[5]["fde_start"], "fde_size", "9999"))
    expect_fail("fake_xplat_symbol", mutate_addr(expected[0]["fde_start"], "xplat_match", "macos_x64:graphwarrust::nonexistent::BogusDrop"))
    expect_fail("tampered_src_gap", mutate_addr(expected[0]["fde_start"], "src_gap", "FABRICATED_GAP"))
    expect_fail("flip_drop_related", mutate_addr(expected[0]["fde_start"], "is_drop_related", "false"))


def parse_tsv(path: Path) -> List[Dict[str, str]]:
    require(path.exists(), f"missing TSV ledger {path}")
    lines = path.read_text(encoding="utf-8").splitlines()
    require(bool(lines) and lines[0].split("\t") == HEADER, f"bad TSV header in {path}")
    rows: List[Dict[str, str]] = []
    for idx, ln in enumerate(lines[1:], start=2):
        parts = ln.split("\t")
        require(len(parts) == len(HEADER), f"line {idx}: {len(parts)} cols != {len(HEADER)}")
        rows.append(dict(zip(HEADER, parts)))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = ap.parse_args()

    check_verifier_hygiene()
    ref = find_reference()
    gh_pkl = ref / "upstream" / "analysis" / "funcstarts_ghidra_va.pkl"
    require(gh_pkl.exists(), f"missing frozen Ghidra starts pickle {gh_pkl}")
    with gh_pkl.open("rb") as f:
        ghidra_starts = set(pickle.load(f))
    require(len(ghidra_starts) == EXPECTED_GHIDRA_STARTS, f"Ghidra starts {len(ghidra_starts)} != {EXPECTED_GHIDRA_STARTS}")

    h_2hop = load_task_h_2hop()
    bin_elf = LinuxBinary(ref / "game" / "libgraphwarrust.so")
    xplat = CrossPlatformIndex(ref)
    rows = build_and_verify_rows(bin_elf, xplat, ghidra_starts, h_2hop)

    if args.write:
        validate_ledger_rows(rows, rows, xplat)
        TSV_PATH.write_text(render_tsv(rows), encoding="utf-8")
        print(f"Wrote {TSV_PATH} ({len(rows)} off-denominator rows verified)")
        return 0

    disk_rows = parse_tsv(TSV_PATH)
    validate_ledger_rows(disk_rows, rows, xplat)
    require(TSV_PATH.read_text(encoding="utf-8") == render_tsv(rows), "TSV byte content differs")
    run_negative_tests(rows, xplat)

    by_se = dict(sorted(collections.Counter(r["side_effect_kind"] for r in rows).items()))
    by_gr = dict(sorted(collections.Counter(r["evidence_grade"] for r in rows).items()))
    print(
        f"PASS: {len(rows)} off-denominator F1 FDEs verified (0 Ghidra-denom overlap, "
        f"drop={EXPECTED_DROP}, non_drop={EXPECTED_NONDROP}, side_effect={EXPECTED_SIDE_EFFECT}, "
        f"grades={by_gr}, side_effect_kinds={by_se}, 10/10 negative tests + AST hygiene OK)"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VerificationError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
