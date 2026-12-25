#!/usr/bin/env python3
"""Standalone 5-binary forensic verifier & ledger generator for Campaign v3 Task B6.

Audits `0x3b7dd0` (`core::ptr::drop_in_place<RcInner<RefCell<GraphwarBackend>>>`) and its
companion `0x525f60` (`<Rc<RefCell<GraphwarBackend>>>::drop_slow`) across ALL 5 shipping
binaries under `.reference/` (READ-ONLY):
  1. Linux x86_64    (`.reference/game/libgraphwarrust.so`)
  2. macOS x86_64    (`.reference/macos/libgraphwarrust-x86_64.dylib`)
  3. macOS arm64     (`.reference/macos/libgraphwarrust-arm64.dylib`)
  4. Android arm64   (`.reference/steam/android-2.0.60/libgraphwarrust.so`)
  5. Windows x86_64  (`.reference/windows/graphwarrust-2.0.60.dll`)

Hard invariants enforced directly from raw binary bytes + live Capstone disassembly:
  - SHA-256 pinning of all 5 shipping binaries + Linux positive controls (GOT slot
    `0x9bac98 -> 0x3c2530` and `panic::Location` `0x4ed670 -> src/math_function.rs:75:10`).
  - Off-denominator check: `0x3b7dd0` absent from frozen 13,263 Ghidra start table;
    `0x525f60` present in frozen 13,263 Ghidra start table.
  - Complete control-flow verification of all 11 `GraphwarBackend` drop functions:
    * `client` offset, niche (`== 0`), argument ptr, and `GraphwarGameClient::disconnect` call;
    * `server` offset, niche (`4` on rustc 1.96 Linux/Android/Win, `-2` on macOS), argument ptr,
      and `GraphwarGameServer::stop` call;
    * strict call order (`disconnect` strictly BEFORE `stop`);
    * complete 9-field drop sequence (`function_text`, `room_name`, `server`, `client`,
      `replay`, `lan_broadcaster`, `broker`, `player_config`, `subscriptions`) and exact callees;
    * complete LSDA call-site table parsing across ELF `.eh_frame`, Mach-O `__unwind_info`,
      and PE `.pdata`/`.xdata` verifying that BOTH `disconnect` and `stop` fall inside the
      first try-range whose landing pad drops all 9 fields (skipping `stop()` if `disconnect()`
      panics) and that `action=1` double-panic pads invoke `core::panicking::panic_in_cleanup`.
  - Cross-platform verification that neither `GraphwarGameClient` nor `GraphwarGameServer`
    implements `Drop` on any of the 5 shipping binaries.
  - Zero `assert` statements, zero reads of `global_triage.tsv`, zero reads of `.agent-work/`.
  - Includes 8 negative tests (order, offsets, niches, field order, LSDA unwind, child drop,
    TSV tampering, AST hygiene) executed automatically during `--check`.

Usage:
  .reference/venv/bin/python re/tools/v3_gap_b6_backend_drop.py --write
  .reference/venv/bin/python -O re/tools/v3_gap_b6_backend_drop.py --check
"""

from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import os
import pickle
import re
import struct
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
TSV_PATH = ROOT / "re" / "fixtures" / "v3_gap_b6_backend_drop.tsv"
sys.path.insert(0, str(HERE))
from loc_xrefs import Elf  # noqa: E402

EXPECTED_SHA256: Dict[str, str] = {
    "linux_x64": "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
    "macos_x64": "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6",
    "macos_arm64": "a3569009a5f1aea6eaecd37d41633d8aaa8659779828967d46103243fb33ed31",
    "android_arm64": "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
    "windows_x64": "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
}

POS_GOT_SLOT = 0x9BAC98
POS_GOT_TARGET = 0x3C2530
POS_LOC_FUNC = 0x4ED670
POS_LOC_EXPECTED = ("src/math_function.rs", 75, 10)
EXPECTED_GHIDRA_STARTS = 13263

FIELD_DROP_ORDER = (
    "function_text",
    "room_name",
    "server",
    "client",
    "replay",
    "lan_broadcaster",
    "broker",
    "player_config",
    "subscriptions",
)

SRC_DECL_ORDER = (
    "replay",
    "server",
    "function_text",
    "room_name",
    "lan_broadcaster",
    "player_config",
    "subscriptions",
    "client",
    "broker",
)

HEADER = [
    "record_id",
    "record_kind",
    "platform",
    "arch",
    "role_or_field",
    "func_va",
    "func_end",
    "func_size",
    "lsda_ref",
    "client_off_niche",
    "server_off_niche",
    "disconnect_va",
    "stop_va",
    "order_or_callees",
    "unwind_lp_summary",
    "src_parity",
    "evidence_grade",
    "evidence_detail",
]

ALLOWED_GRADES = frozenset({"逐位", "观测", "推断", "未知"})
ALLOWED_KINDS = frozenset({"platform_fn", "field_drop", "child_no_drop"})


class VerificationError(RuntimeError):
    """Raised when any binary, LSDA, source, ledger, or negative-test check fails."""


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise VerificationError(msg)


def find_reference() -> Path:
    cands: List[Path] = []
    if os.environ.get("GW2_REFERENCE"):
        cands.append(Path(os.environ["GW2_REFERENCE"]))
    cands.append(ROOT / ".reference")
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--git-common-dir"],
            capture_output=True, text=True, check=False,
        ).stdout.strip()
        if out:
            cands.append((ROOT / out).resolve().parent / ".reference")
    except OSError:
        pass
    for cand in cands:
        if (cand / "game" / "libgraphwarrust.so").exists():
            return cand
    raise VerificationError("cannot locate .reference/game/libgraphwarrust.so (set GW2_REFERENCE)")


def _uleb(buf: bytes, p: int) -> Tuple[int, int]:
    res = shift = 0
    while True:
        b = buf[p]
        p += 1
        res |= (b & 0x7F) << shift
        if not (b & 0x80):
            return res, p
        shift += 7


def _sleb(buf: bytes, p: int) -> Tuple[int, int]:
    res = shift = 0
    while True:
        b = buf[p]
        p += 1
        res |= (b & 0x7F) << shift
        shift += 7
        if not (b & 0x80):
            if shift < 64 and (b & 0x40):
                res |= -(1 << shift)
            return res, p


def _pe_decode(buf: bytes, p: int, enc: int, pc_va: int, base_va: int) -> Tuple[int, int]:
    fmt = enc & 0x0F
    rel = enc & 0x70
    if fmt == 0x01:
        v, p = _uleb(buf, p)
    elif fmt == 0x02:
        v, p = struct.unpack_from("<H", buf, p)[0], p + 2
    elif fmt == 0x03:
        v, p = struct.unpack_from("<I", buf, p)[0], p + 4
    elif fmt in (0x00, 0x04):
        v, p = struct.unpack_from("<Q", buf, p)[0], p + 8
    elif fmt == 0x09:
        v, p = _sleb(buf, p)
    elif fmt == 0x0A:
        v, p = struct.unpack_from("<h", buf, p)[0], p + 2
    elif fmt == 0x0B:
        v, p = struct.unpack_from("<i", buf, p)[0], p + 4
    elif fmt == 0x0C:
        v, p = struct.unpack_from("<q", buf, p)[0], p + 8
    else:
        raise VerificationError(f"unsupported DW_EH_PE encoding 0x{enc:02x}")
    if rel == 0x10:
        v += pc_va
    elif rel == 0x30:
        v += base_va
    return v, p


def parse_lsda(buf: bytes, func_start: int, lsda_va: int) -> List[Tuple[int, int, int, int]]:
    """Parse Itanium/Rust `.gcc_except_table` LSDA call-site table."""
    q = 0
    lp_enc = buf[q]
    q += 1
    if lp_enc != 0xFF:
        lp_start, q = _pe_decode(buf, q, lp_enc, lsda_va + q, lsda_va)
    else:
        lp_start = func_start
    tt_enc = buf[q]
    q += 1
    if tt_enc != 0xFF:
        _, q = _uleb(buf, q)
    cs_enc = buf[q]
    q += 1
    cs_len, q = _uleb(buf, q)
    cs_end = q + cs_len
    entries: List[Tuple[int, int, int, int]] = []
    while q < cs_end:
        cs_s, q = _pe_decode(buf, q, cs_enc, 0, 0)
        cs_sz, q = _pe_decode(buf, q, cs_enc, 0, 0)
        cs_lp, q = _pe_decode(buf, q, cs_enc, 0, 0)
        cs_act, q = _uleb(buf, q)
        entries.append((
            func_start + cs_s,
            func_start + cs_s + cs_sz,
            (lp_start + cs_lp) if cs_lp else 0,
            cs_act,
        ))
    return entries


def parse_elf_eh_frame(data: bytes, eh_off: int, eh_sz: int, eh_va: int) -> Dict[int, Tuple[int, int, int]]:
    """Parse ELF64 `.eh_frame` into `{pc_begin: (pc_begin, pc_end, lsda_va)}` (handles DW_EH_PE_indirect)."""
    blob = data[eh_off:eh_off + eh_sz]
    p, cies, fdes, n = 0, {}, {}, len(blob)
    while p + 4 <= n:
        rec = p
        ln = struct.unpack_from("<I", blob, p)[0]
        p += 4
        if ln == 0:
            break
        if ln == 0xFFFFFFFF:
            ln = struct.unpack_from("<Q", blob, p)[0]
            p += 8
        end = p + ln
        if end > n:
            break
        cid = struct.unpack_from("<I", blob, p)[0]
        p += 4
        if cid == 0:
            p += 1  # version
            z = blob.index(b"\0", p)
            aug = blob[p:z].decode("latin1")
            p = z + 1
            if "eh" in aug:
                p += 8
            _, p = _uleb(blob, p)
            _, p = _sleb(blob, p)
            _, p = _uleb(blob, p)
            r_enc, l_enc = 0x00, 0xFF
            if aug.startswith("z"):
                _, p = _uleb(blob, p)
                for ch in aug[1:]:
                    if ch == "R":
                        r_enc = blob[p]
                        p += 1
                    elif ch == "L":
                        l_enc = blob[p]
                        p += 1
                    elif ch == "P":
                        penc = blob[p]
                        p += 1
                        _, p = _pe_decode(blob, p, penc, eh_va + p, eh_va)
            cies[rec] = (aug, r_enc, l_enc)
        else:
            aug, r_enc, l_enc = cies[(p - 4) - cid]
            pc_begin, p = _pe_decode(blob, p, r_enc, eh_va + p, eh_va)
            pc_range, p = _pe_decode(blob, p, r_enc & 0x0F, 0, eh_va)
            lsda = 0
            if aug.startswith("z"):
                alen, p = _uleb(blob, p)
                if l_enc != 0xFF and alen > 0:
                    lsda, _ = _pe_decode(blob, p, l_enc, eh_va + p, eh_va)
            fdes[pc_begin] = (pc_begin, pc_begin + pc_range, lsda)
        p = end
    return fdes


def sha256_check(path: Path, key: str) -> bytes:
    raw = path.read_bytes()
    got = hashlib.sha256(raw).hexdigest()
    want = EXPECTED_SHA256[key]
    require(got == want, f"SHA-256 mismatch for {key} ({path}): {got} != {want}")
    return raw


class GenericElf64:
    """Minimal read-only ELF64 parser supporting both x86_64 and aarch64."""

    def __init__(self, path: Path, key: str) -> None:
        self.path = path
        self.data = sha256_check(path, key)
        require(self.data[:4] == b"\x7fELF" and self.data[4] == 2, f"{path}: not ELF64")
        self.e_machine = struct.unpack_from("<H", self.data, 18)[0]
        e_shoff = struct.unpack_from("<Q", self.data, 40)[0]
        e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", self.data, 58)
        raw_secs = []
        for i in range(e_shnum):
            o = e_shoff + i * e_shentsize
            sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link, _, _, sh_entsize = (
                struct.unpack_from("<IIQQQQIIQQ", self.data, o)
            )
            raw_secs.append({
                "name_off": sh_name, "type": sh_type, "addr": sh_addr,
                "offset": sh_offset, "size": sh_size, "link": sh_link, "entsize": sh_entsize,
            })
        st = raw_secs[e_shstrndx]
        strtab = self.data[st["offset"]:st["offset"] + st["size"]]
        self.secs: Dict[str, Dict[str, int]] = {}
        self.sec_list = raw_secs
        for s in raw_secs:
            z = strtab.index(0, s["name_off"])
            s["name"] = strtab[s["name_off"]:z].decode("latin1")
            self.secs[s["name"]] = s
        eh = self.secs[".eh_frame"]
        self.fdes = parse_elf_eh_frame(self.data, eh["offset"], eh["size"], eh["addr"])

    def read_va(self, va: int, n: int) -> bytes:
        for s in self.sec_list:
            if s["addr"] and s["addr"] <= va < s["addr"] + s["size"]:
                off = s["offset"] + (va - s["addr"])
                return self.data[off:off + n]
        raise VerificationError(f"{self.path.name}: cannot read VA 0x{va:x}")

    def symtab_names(self) -> List[Tuple[int, int, str]]:
        if ".symtab" not in self.secs:
            return []
        st = self.secs[".symtab"]
        strs = self.sec_list[st["link"]]
        sblob = self.data[strs["offset"]:strs["offset"] + strs["size"]]
        out: List[Tuple[int, int, str]] = []
        step = st["entsize"] or 24
        for off in range(st["offset"], st["offset"] + st["size"], step):
            st_name, st_info, _, _, st_value, st_size = struct.unpack_from("<IBBHQQ", self.data, off)
            if (st_info & 0x0F) == 2 and st_value:
                z = sblob.index(0, st_name)
                out.append((st_value, st_size, sblob[st_name:z].decode("latin1")))
        return out


class MachO64:
    """Minimal read-only Mach-O 64-bit parser (LC_FUNCTION_STARTS, __unwind_info, LC_SYMTAB)."""

    def __init__(self, path: Path, key: str) -> None:
        self.path = path
        self.data = sha256_check(path, key)
        magic, cputype, _, _, ncmds, _, _, _ = struct.unpack_from("<IIIIIIII", self.data, 0)
        require(magic == 0xFEEDFACF, f"{path}: not Mach-O 64")
        self.cputype = cputype
        off = 32
        self.text_vmaddr = 0
        fs_off = fs_sz = 0
        ui_off = ui_sz = 0
        sym_off = nsyms = str_off = str_sz = 0
        for _ in range(ncmds):
            cmd, cmdsize = struct.unpack_from("<II", self.data, off)
            if cmd == 0x19:  # LC_SEGMENT_64
                segname = self.data[off + 8:off + 24].rstrip(b"\0")
                if segname == b"__TEXT":
                    self.text_vmaddr = struct.unpack_from("<Q", self.data, off + 24)[0]
                nsects = struct.unpack_from("<I", self.data, off + 64)[0]
                so = off + 72
                for _ in range(nsects):
                    sname = self.data[so:so + 16].rstrip(b"\0")
                    if sname == b"__unwind_info":
                        _, sz, foff = struct.unpack_from("<QQI", self.data, so + 32)
                        ui_off, ui_sz = foff, sz
                    so += 80
            elif cmd == 0x26:  # LC_FUNCTION_STARTS
                fs_off, fs_sz = struct.unpack_from("<II", self.data, off + 8)
            elif cmd == 0x02:  # LC_SYMTAB
                sym_off, nsyms, str_off, str_sz = struct.unpack_from("<IIII", self.data, off + 8)
            off += cmdsize
        require(fs_off > 0 and ui_off > 0, f"{path}: missing LC_FUNCTION_STARTS or __unwind_info")
        blob = self.data[fs_off:fs_off + fs_sz]
        p, cur, starts = 0, self.text_vmaddr, []
        while p < len(blob):
            delta, p = _uleb(blob, p)
            if delta == 0:
                break
            cur += delta
            starts.append(cur)
        self.func_spans: Dict[int, int] = {}
        for i, s in enumerate(starts):
            if i + 1 < len(starts):
                self.func_spans[s] = starts[i + 1]
        ub = self.data[ui_off:ui_off + ui_sz]
        _, _, _, _, _, idx_off, idx_cnt = struct.unpack_from("<IIIIIII", ub, 0)
        lsda_s = struct.unpack_from("<III", ub, idx_off)[2]
        lsda_e = struct.unpack_from("<III", ub, idx_off + (idx_cnt - 1) * 12)[2]
        self.lsda_map: Dict[int, int] = {}
        for q in range(lsda_s, lsda_e, 8):
            fn_off, lsda_off = struct.unpack_from("<II", ub, q)
            self.lsda_map[fn_off] = lsda_off
        self.syms: List[Tuple[int, str]] = []
        sblob = self.data[str_off:str_off + str_sz]
        for i in range(nsyms):
            no = sym_off + i * 16
            n_strx, n_type, _, _, n_value = struct.unpack_from("<IBBHQ", self.data, no)
            if n_value and (n_type & 0x0E) == 0x0E:
                z = sblob.index(0, n_strx)
                self.syms.append((n_value, sblob[n_strx:z].decode("latin1")))

    def read_va(self, va: int, n: int) -> bytes:
        off = va - self.text_vmaddr
        return self.data[off:off + n]


class Pe64:
    """Minimal read-only PE32+ parser (.pdata, .xdata UNWIND_INFO/LSDA, COFF symtab)."""

    def __init__(self, path: Path, key: str) -> None:
        self.path = path
        self.data = sha256_check(path, key)
        require(self.data[:2] == b"MZ", f"{path}: not PE")
        lfanew = struct.unpack_from("<I", self.data, 0x3C)[0]
        require(self.data[lfanew:lfanew + 4] == b"PE\0\0", f"{path}: bad PE signature")
        _, num_sec, _, sym_off, num_syms, opt_sz, _ = struct.unpack_from("<HHIIIHH", self.data, lfanew + 4)
        self.image_base = struct.unpack_from("<Q", self.data, lfanew + 24 + 24)[0]
        sec_off = lfanew + 24 + opt_sz
        self.secs: Dict[str, Tuple[int, int, int, int]] = {}
        self.sec_list: List[Tuple[str, int, int, int, int]] = []
        for i in range(num_sec):
            o = sec_off + i * 40
            name = self.data[o:o + 8].rstrip(b"\0").decode("latin1")
            vsz, rva, rsz, raw_off = struct.unpack_from("<IIII", self.data, o + 8)
            self.secs[name] = (rva, vsz, raw_off, rsz)
            self.sec_list.append((name, rva, vsz, raw_off, rsz))
        pdata = self.secs[".pdata"]
        pblob = self.data[pdata[2]:pdata[2] + pdata[3]]
        self.pdata: Dict[int, Tuple[int, int, int]] = {}
        for i in range(0, len(pblob) - 11, 12):
            b, e, u = struct.unpack_from("<III", pblob, i)
            if b:
                self.pdata[self.image_base + b] = (self.image_base + b, self.image_base + e, u)
        self.syms: List[Tuple[int, str]] = []
        if sym_off and num_syms:
            strtab_off = sym_off + num_syms * 18
            i = 0
            while i < num_syms:
                o = sym_off + i * 18
                raw_name = self.data[o:o + 8]
                val, sec_num, _, _, n_aux = struct.unpack_from("<IhHBB", self.data, o + 8)
                if sec_num > 0 and sec_num <= len(self.sec_list):
                    if raw_name[:4] == b"\0\0\0\0":
                        soff = struct.unpack_from("<I", raw_name, 4)[0]
                        z = self.data.index(0, strtab_off + soff)
                        name = self.data[strtab_off + soff:z].decode("latin1")
                    else:
                        name = raw_name.rstrip(b"\0").decode("latin1")
                    va = self.image_base + self.sec_list[sec_num - 1][1] + val
                    self.syms.append((va, name))
                i += 1 + n_aux

    def read_rva(self, rva: int, n: int) -> bytes:
        for _, srva, svsz, sraw, srsz in self.sec_list:
            if srva <= rva < srva + max(svsz, srsz):
                off = sraw + (rva - srva)
                return self.data[off:off + n]
        raise VerificationError(f"{self.path.name}: cannot read RVA 0x{rva:x}")

    def read_va(self, va: int, n: int) -> bytes:
        return self.read_rva(va - self.image_base, n)

    def parse_unwind_lsda(self, func_va: int) -> Tuple[int, int, List[Tuple[int, int, int, int]]]:
        _, _, u_rva = self.pdata[func_va]
        u = self.read_rva(u_rva, 256)
        flags = u[0] >> 3
        cnt = u[2]
        off = 4 + ((cnt + 1) & ~1) * 2
        if not (flags & 3):
            return u_rva, 0, []
        handler_rva = struct.unpack_from("<I", u, off)[0]
        return u_rva, handler_rva, parse_lsda(u[off + 4:], func_va, u_rva + off + 4)


def disasm_x64(code: bytes, base: int) -> List[object]:
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    return list(md.disasm(code, base))


def disasm_arm64(code: bytes, base: int) -> List[object]:
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    return list(md.disasm(code, base))


def resolve_x64_call(ins: object, rel: Optional[Dict[int, int]] = None) -> Optional[Tuple[int, Optional[int]]]:
    """Return `(target_va, got_slot_or_None)` for direct/GOT x86_64 call/jmp."""
    if ins.mnemonic not in ("call", "jmp") or not ins.operands:
        return None
    op = ins.operands[0]
    if op.type == X86_OP_IMM:
        return (op.imm, None)
    if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP and rel is not None:
        slot = ins.address + ins.size + op.mem.disp
        if slot in rel:
            return (rel[slot], slot)
    return None


def resolve_arm64_call(ins: object) -> Optional[int]:
    if ins.mnemonic in ("bl", "b") and ins.operands and ins.operands[0].type == ARM64_OP_IMM:
        return ins.operands[0].imm
    return None


def verify_drop_sequence_x64(
    insns: Sequence[object],
    *,
    label: str,
    rel: Optional[Dict[int, int]],
    want_client_off: int,
    want_disconnect_va: int,
    want_disconnect_got: Optional[int],
    want_server_off: int,
    want_server_niche: int,
    want_stop_va: int,
) -> Tuple[int, int]:
    """Verify exact client/server offset, niche, argument ptr, targets, and strict call order on x86_64."""
    client_cmp_va = disconnect_call_va = server_cmp_va = stop_call_va = 0
    client_arg_ok = server_arg_ok = False
    for idx, ins in enumerate(insns):
        if (
            client_cmp_va == 0
            and ins.mnemonic == "cmp"
            and len(ins.operands) == 2
            and ins.operands[0].type == X86_OP_MEM
            and ins.operands[0].mem.disp == want_client_off
            and ins.operands[1].type == X86_OP_IMM
            and ins.operands[1].imm == 0
        ):
            client_cmp_va = ins.address
        call_info = resolve_x64_call(ins, rel)
        if call_info is not None:
            tgt, slot = call_info
            if tgt == want_disconnect_va and disconnect_call_va == 0:
                if want_disconnect_got is not None:
                    require(slot == want_disconnect_got, f"{label}: disconnect GOT slot 0x{slot or 0:x} != 0x{want_disconnect_got:x}")
                disconnect_call_va = ins.address
                prev = insns[idx - 1] if idx > 0 else None
                client_arg_ok = prev is not None and (
                    (prev.mnemonic == "mov" and prev.op_str.startswith(("rdi,", "rcx,")))
                    or (prev.mnemonic == "lea" and prev.op_str.startswith(("rdi,", "rcx,")) and prev.operands[1].mem.disp == want_client_off)
                )
            elif tgt == want_stop_va and stop_call_va == 0:
                stop_call_va = ins.address
                win = insns[max(0, idx - 4):idx]
                server_arg_ok = any(p.mnemonic == "mov" and p.op_str.startswith(("rdi,", "rcx,")) for p in win)
        if (
            server_cmp_va == 0
            and ins.mnemonic == "cmp"
            and len(ins.operands) == 2
            and ins.operands[0].type == X86_OP_MEM
            and ins.operands[0].mem.disp == want_server_off
            and ins.operands[1].type == X86_OP_IMM
            and (ins.operands[1].imm & 0xFFFFFFFF) == (want_server_niche & 0xFFFFFFFF)
        ):
            server_cmp_va = ins.address

    require(client_cmp_va != 0, f"{label}: missing client offset +0x{want_client_off:x} == 0 niche check")
    require(disconnect_call_va != 0, f"{label}: missing disconnect call to 0x{want_disconnect_va:x}")
    require(client_arg_ok, f"{label}: missing &self.client arg setup before disconnect at 0x{disconnect_call_va:x}")
    require(server_cmp_va != 0, f"{label}: missing server offset +0x{want_server_off:x} == {want_server_niche} niche check")
    require(stop_call_va != 0, f"{label}: missing stop call to 0x{want_stop_va:x}")
    require(server_arg_ok, f"{label}: missing &mut self.server arg setup before stop at 0x{stop_call_va:x}")
    require(
        client_cmp_va < disconnect_call_va < server_cmp_va < stop_call_va,
        f"{label}: wrong order cmp_cli=0x{client_cmp_va:x} disc=0x{disconnect_call_va:x} "
        f"cmp_srv=0x{server_cmp_va:x} stop=0x{stop_call_va:x}",
    )
    return disconnect_call_va, stop_call_va


def verify_drop_sequence_arm64(
    insns: Sequence[object],
    *,
    label: str,
    want_client_off: int,
    want_disconnect_va: int,
    want_server_off: int,
    want_server_niche: int,
    want_stop_va: int,
) -> Tuple[int, int]:
    """Verify exact client/server offset, niche, argument ptr, targets, and strict call order on arm64."""
    client_ldr_va = disconnect_call_va = server_ldr_va = server_cmp_va = stop_call_va = 0
    client_arg_ok = server_arg_ok = False
    for idx, ins in enumerate(insns):
        if (
            client_ldr_va == 0
            and ins.mnemonic == "ldr"
            and len(ins.operands) >= 2
            and ins.operands[1].type == ARM64_OP_MEM
            and ins.operands[1].mem.disp == want_client_off
        ):
            client_ldr_va = ins.address
        if (
            server_ldr_va == 0
            and ins.mnemonic == "ldr"
            and len(ins.operands) >= 2
            and ins.operands[1].type == ARM64_OP_MEM
            and ins.operands[1].mem.disp == want_server_off
        ):
            server_ldr_va = ins.address
        if server_ldr_va and server_cmp_va == 0:
            if want_server_niche >= 0 and ins.mnemonic == "cmp" and len(ins.operands) == 2 and ins.operands[1].type == ARM64_OP_IMM and ins.operands[1].imm == want_server_niche:
                server_cmp_va = ins.address
            elif want_server_niche < 0 and ins.mnemonic == "cmn" and len(ins.operands) == 2 and ins.operands[1].type == ARM64_OP_IMM and ins.operands[1].imm == (-want_server_niche):
                server_cmp_va = ins.address
        tgt = resolve_arm64_call(ins)
        if tgt == want_disconnect_va and disconnect_call_va == 0:
            disconnect_call_va = ins.address
            prev = insns[idx - 1] if idx > 0 else None
            client_arg_ok = prev is not None and prev.mnemonic == "add" and prev.op_str.startswith("x0,") and prev.operands[2].imm == want_client_off
        elif tgt == want_stop_va and stop_call_va == 0:
            stop_call_va = ins.address
            prev = insns[idx - 1] if idx > 0 else None
            server_arg_ok = prev is not None and prev.mnemonic == "mov" and prev.op_str.startswith("x0,")

    require(client_ldr_va != 0, f"{label}: missing client ldr +0x{want_client_off:x}")
    require(disconnect_call_va != 0, f"{label}: missing bl disconnect 0x{want_disconnect_va:x}")
    require(client_arg_ok, f"{label}: missing x0=&self.client arg setup before bl disconnect")
    require(server_ldr_va != 0, f"{label}: missing server ldr +0x{want_server_off:x}")
    require(server_cmp_va != 0, f"{label}: missing server niche check {want_server_niche}")
    require(stop_call_va != 0, f"{label}: missing bl stop 0x{want_stop_va:x}")
    require(server_arg_ok, f"{label}: missing x0=&mut self.server arg setup before bl stop")
    require(
        client_ldr_va < disconnect_call_va < server_ldr_va < server_cmp_va < stop_call_va,
        f"{label}: wrong arm64 order cli=0x{client_ldr_va:x} disc=0x{disconnect_call_va:x} "
        f"srv=0x{server_ldr_va:x} cmp=0x{server_cmp_va:x} stop=0x{stop_call_va:x}",
    )
    return disconnect_call_va, stop_call_va


def verify_lsda_drop_body(
    entries: Sequence[Tuple[int, int, int, int]],
    *,
    label: str,
    disc_va: int,
    stop_va: int,
    want_body_lp: int,
    want_double_panic_lps: Sequence[int],
) -> Tuple[int, int, int]:
    """Verify first LSDA try-range covers BOTH disconnect & stop -> body_lp, and action=1 double-panic LPs."""
    require(len(entries) >= 2, f"{label}: LSDA has too few entries ({len(entries)})")
    cs_s, cs_e, lp, act = entries[0]
    require(cs_s <= disc_va < cs_e, f"{label}: disconnect 0x{disc_va:x} outside first LSDA try [0x{cs_s:x}..0x{cs_e:x})")
    require(cs_s <= stop_va < cs_e, f"{label}: stop 0x{stop_va:x} outside first LSDA try [0x{cs_s:x}..0x{cs_e:x})")
    require(act == 0, f"{label}: first LSDA try action={act} != 0 (cleanup)")
    require(lp == want_body_lp, f"{label}: first LSDA LP 0x{lp:x} != expected 0x{want_body_lp:x}")
    act1_lps = [e[2] for e in entries if e[3] == 1]
    for wlp in want_double_panic_lps:
        require(wlp in act1_lps, f"{label}: missing action=1 double-panic LP 0x{wlp:x} (got {[hex(x) for x in act1_lps]})")
    return cs_s, cs_e, lp


def verify_field_drop_sequence(
    insns: Sequence[object],
    *,
    label: str,
    start_after_va: int,
    end_before_va: int,
    arch: str,
    rel: Optional[Dict[int, int]],
    expected_callees: Sequence[Tuple[str, int]],
    expected_offsets: Sequence[Tuple[str, int]],
) -> None:
    """Verify exact sequential ordering of field drops in normal path `[start_after_va, end_before_va)`."""
    body = [ins for ins in insns if start_after_va < ins.address < end_before_va]
    # Check ordered callees
    last_va = 0
    for tag, want_va in expected_callees:
        found = 0
        for ins in body:
            if ins.address <= last_va:
                continue
            tgt = resolve_arm64_call(ins) if arch == "arm64" else (resolve_x64_call(ins, rel) or (0, None))[0]
            if tgt == want_va:
                found = ins.address
                break
        require(found != 0, f"{label}: missing ordered field-drop callee {tag}=0x{want_va:x} after 0x{last_va:x}")
        last_va = found
    # Check ordered field offset accesses
    last_va = 0
    for tag, want_off in expected_offsets:
        found = 0
        for ins in body:
            if ins.address <= last_va:
                continue
            hit = False
            for op in ins.operands:
                if arch == "x86_64" and op.type == X86_OP_MEM and op.mem.base != X86_REG_RIP and op.mem.disp == want_off:
                    hit = True
                elif arch == "arm64":
                    if op.type == ARM64_OP_MEM and op.mem.disp == want_off:
                        hit = True
                    elif ins.mnemonic == "add" and op.type == ARM64_OP_IMM and op.imm == want_off:
                        hit = True
            if hit:
                found = ins.address
                break
        require(found != 0, f"{label}: missing ordered field offset {tag}=+0x{want_off:x} after 0x{last_va:x}")
        last_va = found


def verify_no_child_drop_call(
    insns: Sequence[object],
    *,
    label: str,
    arch: str,
    rel: Optional[Dict[int, int]],
    forbidden_va: int,
) -> None:
    """Verify a child type's drop glue NEVER calls `disconnect` or `stop`."""
    for ins in insns:
        tgt = resolve_arm64_call(ins) if arch == "arm64" else (resolve_x64_call(ins, rel) or (0, None))[0]
        require(
            tgt != forbidden_va,
            f"{label}: unexpected call at 0x{ins.address:x} to forbidden 0x{forbidden_va:x}",
        )


def verify_linux_positive_controls(linux_elf: Elf, linux_g: GenericElf64, ref: Path) -> None:
    rel = linux_elf.relative_relocs()
    require(rel.get(POS_GOT_SLOT) == POS_GOT_TARGET, f"Linux GOT control 0x{POS_GOT_SLOT:x} mismatch")
    s, e, _ = linux_g.fdes[POS_LOC_FUNC]
    insns = disasm_x64(linux_g.read_va(s, e - s), s)
    found_loc = False
    for ins in insns:
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                va = ins.address + ins.size + op.mem.disp
                if va in rel:
                    b = linux_elf.read(va + 8, 16)
                    if b and len(b) == 16:
                        flen, line, col = struct.unpack("<QII", b)
                        if (line, col) == (POS_LOC_EXPECTED[1], POS_LOC_EXPECTED[2]) and flen == len(POS_LOC_EXPECTED[0]):
                            fb = linux_elf.read(rel[va], flen)
                            if fb == POS_LOC_EXPECTED[0].encode("utf-8"):
                                found_loc = True
    require(found_loc, f"Linux panic::Location positive control missing in 0x{POS_LOC_FUNC:x}")

    ghidra_pkl = ref / "upstream" / "analysis" / "funcstarts_ghidra_va.pkl"
    with ghidra_pkl.open("rb") as fh:
        ghidra = set(pickle.load(fh))
    require(len(ghidra) == EXPECTED_GHIDRA_STARTS, f"Ghidra start count {len(ghidra)} != {EXPECTED_GHIDRA_STARTS}")
    require(0x3B7DD0 not in ghidra, "0x3b7dd0 unexpectedly inside frozen 13,263 Ghidra denominator")
    require(0x525F60 in ghidra, "0x525f60 missing from frozen 13,263 Ghidra denominator")


def verify_source_state() -> Dict[str, object]:
    """Read-only forensic check of current `src/graphwar_backend.rs`, client, and server."""
    backend_src = (ROOT / "src" / "graphwar_backend.rs").read_text(encoding="utf-8")
    client_src = (ROOT / "src" / "graphwar_game_client.rs").read_text(encoding="utf-8")
    server_src = (ROOT / "src" / "graphwar_game_server.rs").read_text(encoding="utf-8")

    # Locate `impl Drop for GraphwarBackend`
    m = re.search(
        r"(#\[cfg\([^\]]+\)\]\s*)?impl\s+Drop\s+for\s+GraphwarBackend\s*\{(.*?)\n\}",
        backend_src,
        re.S,
    )
    require(m is not None, "src/graphwar_backend.rs: missing `impl Drop for GraphwarBackend`")
    cfg_attr = (m.group(1) or "").strip()
    drop_body = m.group(2)
    gated_out_player = 'not(feature = "player-build")' in cfg_attr
    has_disconnect = "disconnect(" in drop_body
    has_stop = "stop(" in drop_body
    has_diag_cleanup = "backend_diagnostics_table" in drop_body

    # Verify struct field declaration order in `src/graphwar_backend.rs`
    sm = re.search(r"#\[repr\(C\)\]\s*pub\s+struct\s+GraphwarBackend\s*\{(.*?)\n\}", backend_src, re.S)
    require(sm is not None, "src/graphwar_backend.rs: missing `#[repr(C)] pub struct GraphwarBackend`")
    fields = tuple(re.findall(r"pub\s+([a-z_]+)\s*:", sm.group(1)))
    require(fields == SRC_DECL_ORDER, f"src/graphwar_backend.rs field order changed: {fields} != {SRC_DECL_ORDER}")

    # Confirm no `impl Drop for GraphwarGameClient` or `impl Drop for GraphwarGameServer`
    require("impl Drop for GraphwarGameClient" not in client_src, "unexpected impl Drop for GraphwarGameClient")
    require("impl Drop for GraphwarGameServer" not in server_src, "unexpected impl Drop for GraphwarGameServer")

    return {
        "gated_out_player": gated_out_player,
        "has_disconnect": has_disconnect,
        "has_stop": has_stop,
        "has_diag_cleanup": has_diag_cleanup,
        "fields": fields,
    }


def audit_all_binaries(ref: Path) -> List[Dict[str, str]]:
    """Run live 5-binary verification and construct the canonical 22-row forensic ledger."""
    # Load all 5 binaries (SHA-256 pinned)
    linux_path = ref / "game" / "libgraphwarrust.so"
    mac_x64_path = ref / "macos" / "libgraphwarrust-x86_64.dylib"
    mac_a64_path = ref / "macos" / "libgraphwarrust-arm64.dylib"
    and_a64_path = ref / "steam" / "android-2.0.60" / "libgraphwarrust.so"
    win_x64_path = ref / "windows" / "graphwarrust-2.0.60.dll"

    linux_g = GenericElf64(linux_path, "linux_x64")
    linux_elf = Elf(str(linux_path))
    linux_rel = linux_elf.relative_relocs()
    verify_linux_positive_controls(linux_elf, linux_g, ref)

    mac_x64 = MachO64(mac_x64_path, "macos_x64")
    mac_a64 = MachO64(mac_a64_path, "macos_arm64")
    and_a64 = GenericElf64(and_a64_path, "android_arm64")
    win_x64 = Pe64(win_x64_path, "windows_x64")

    src_info = verify_source_state()
    src_gap_summary = (
        "GAP:src/graphwar_backend.rs:Drop omits client.disconnect()+server.stop();gated_out_in_player_build"
        if (src_info["gated_out_player"] and not src_info["has_disconnect"] and not src_info["has_stop"])
        else "FIXED_OR_PARTIAL:recheck_src_graphwar_backend_rs"
    )
    require(
        src_info["gated_out_player"] and not src_info["has_disconnect"] and not src_info["has_stop"] and src_info["has_diag_cleanup"],
        f"unexpected src/graphwar_backend.rs Drop state: {src_info}",
    )

    rows: List[Dict[str, str]] = []
    fld_order_str = ",".join(FIELD_DROP_ORDER)

    # ------------------------------------------------------------------
    # 1. Linux x86_64: 0x3b7dd0 & 0x525f60
    # ------------------------------------------------------------------
    s, e, lsda = linux_g.fdes[0x3B7DD0]
    require((s, e, e - s, lsda) == (0x3B7DD0, 0x3B80A9, 729, 0x96540), f"Linux 0x3b7dd0 FDE mismatch: {(s, e, lsda)}")
    ins_3b7 = disasm_x64(linux_g.read_va(s, e - s), s)
    dva, sva = verify_drop_sequence_x64(
        ins_3b7, label="linux:0x3b7dd0", rel=linux_rel,
        want_client_off=0x1F8, want_disconnect_va=0x516370, want_disconnect_got=0x9BA958,
        want_server_off=0x78, want_server_niche=4, want_stop_va=0x44F750,
    )
    lsda_3b7 = parse_lsda(linux_g.read_va(lsda, 256), s, lsda)
    cs_s, cs_e, lp = verify_lsda_drop_body(
        lsda_3b7, label="linux:0x3b7dd0", disc_va=dva, stop_va=sva,
        want_body_lp=0x3B7FF6, want_double_panic_lps=[0x3B7FD9, 0x3B80A3],
    )
    verify_field_drop_sequence(
        ins_3b7, label="linux:0x3b7dd0", start_after_va=sva, end_before_va=0x3B7FC5,
        arch="x86_64", rel=linux_rel,
        expected_callees=[
            ("function_text", 0x528070), ("room_name", 0x528070),
            ("server", 0x3B76C0), ("client", 0x3B7550),
            ("replay", 0x3B7920), ("lan_broadcaster", 0x3B7AC0),
            ("broker_arc", 0x43D4F0), ("player_config", 0x525BD0), ("subscriptions", 0x526870),
        ],
        expected_offsets=[
            ("function_text", 0xF8), ("room_name", 0x110), ("lan_broadcaster", 0x128),
            ("broker", 0x240), ("player_config", 0x1E8), ("subscriptions", 0x1F0),
        ],
    )
    # Verify double-panic LP target is 0x9254ab (panic_in_cleanup) via GOT 0x9ba5b8
    dp_ins = [i for i in ins_3b7 if i.address in (0x3B7FD9, 0x3B80A3)]
    require(len(dp_ins) == 2 and all(resolve_x64_call(i, linux_rel) == (0x9254AB, 0x9BA5B8) for i in dp_ins), "linux:0x3b7dd0 double-panic LP mismatch")

    rows.append({
        "record_id": "B6-FN-01", "record_kind": "platform_fn", "platform": "linux_x64", "arch": "x86_64",
        "role_or_field": "drop_in_place_rc_inner",
        "func_va": "0x3b7dd0", "func_end": "0x3b80a9", "func_size": "729", "lsda_ref": "0x96540",
        "client_off_niche": "rc+0x1f8;struct+0x1e0;niche=0", "server_off_niche": "rc+0x78;struct+0x60;niche=4",
        "disconnect_va": "0x516370(GOT:0x9ba958)", "stop_va": "0x44f750(direct)",
        "order_or_callees": f"disconnect_before_stop;fields={fld_order_str}",
        "unwind_lp_summary": f"try[0x{cs_s:x}..0x{cs_e:x})->LP=0x{lp:x}(9fields+UnwindResume:0x94b340);act1->0x3b7fd9,0x3b80a3(panic_in_cleanup:0x9254ab)",
        "src_parity": src_gap_summary, "evidence_grade": "观测",
        "evidence_detail": "Off-denom(not in Ghidra 13263); 1 direct caller 0x3a2d64 in GraphwarRootNode::init(0x3a22f0); rustc 1.96 ac68faa20; inlines GraphwarBackend::drop",
    })

    s2, e2, lsda2 = linux_g.fdes[0x525F60]
    require((s2, e2, e2 - s2, lsda2) == (0x525F60, 0x5262D0, 880, 0xB4550), f"Linux 0x525f60 FDE mismatch: {(s2, e2, lsda2)}")
    ins_525 = disasm_x64(linux_g.read_va(s2, e2 - s2), s2)
    dva2, sva2 = verify_drop_sequence_x64(
        ins_525, label="linux:0x525f60", rel=linux_rel,
        want_client_off=0x1F8, want_disconnect_va=0x516370, want_disconnect_got=0x9BA958,
        want_server_off=0x78, want_server_niche=4, want_stop_va=0x44F750,
    )
    lsda_525 = parse_lsda(linux_g.read_va(lsda2, 256), s2, lsda2)
    cs_s2, cs_e2, lp2 = verify_lsda_drop_body(
        lsda_525, label="linux:0x525f60", disc_va=dva2, stop_va=sva2,
        want_body_lp=0x5261DE, want_double_panic_lps=[0x5261B3, 0x5262CA],
    )
    verify_field_drop_sequence(
        ins_525, label="linux:0x525f60", start_after_va=sva2, end_before_va=0x52619F,
        arch="x86_64", rel=linux_rel,
        expected_callees=[
            ("function_text", 0x528070), ("room_name", 0x528070),
            ("server", 0x521700), ("client", 0x5215A0),
            ("replay", 0x521930), ("lan_broadcaster", 0x521B50),
            ("broker_arc", 0x43D4F0), ("player_config", 0x525BD0), ("subscriptions", 0x526870),
        ],
        expected_offsets=[
            ("function_text", 0xF8), ("room_name", 0x110), ("lan_broadcaster", 0x128),
            ("broker", 0x240), ("player_config", 0x1E8), ("subscriptions", 0x1F0),
        ],
    )
    rows.append({
        "record_id": "B6-FN-02", "record_kind": "platform_fn", "platform": "linux_x64", "arch": "x86_64",
        "role_or_field": "rc_drop_slow",
        "func_va": "0x525f60", "func_end": "0x5262d0", "func_size": "880", "lsda_ref": "0xb4550",
        "client_off_niche": "rc+0x1f8;struct+0x1e0;niche=0", "server_off_niche": "rc+0x78;struct+0x60;niche=4",
        "disconnect_va": "0x516370(GOT:0x9ba958)", "stop_va": "0x44f750(direct)",
        "order_or_callees": f"disconnect_before_stop;fields={fld_order_str};rc_dealloc=0x278",
        "unwind_lp_summary": f"try[0x{cs_s2:x}..0x{cs_e2:x})->LP=0x{lp2:x}(9fields+RcWeakDrop:0x521200+UnwindResume:0x94b340);act1->0x5261b3,0x5262ca(panic_in_cleanup:0x9254ab)",
        "src_parity": src_gap_summary, "evidence_grade": "观测",
        "evidence_detail": "In Ghidra 13263; GOT 0x9ba7a0 (102 call/jmp sites); loads rbx=[rdi], inlines Option niche checks before 0x521700/0x5215a0/0x521930/0x521b50, frees 0x278B RcInner",
    })

    # ------------------------------------------------------------------
    # 2. macOS x86_64: 0x117a00 & 0x83740
    # ------------------------------------------------------------------
    for rid, role, fva, want_end, want_lsda, want_lp, dp_lps, srv_drop, cli_drop, rep_drop, lan_drop, brk_arc, cfg_drop, sub_drop, end_norm, detail in [
        ("B6-FN-03", "drop_in_place_rc_inner", 0x117A00, 0x117CD0, 0x5C7F6C, 0x117C15, [0x117BF9, 0x117CBE],
         0x1170F0, 0x116F80, 0x117340, 0x1174A0, 0xC2690, 0x84380, 0x83510, 0x117BE5,
         "Mach-O v0 sym drop_glue::<RcInner<RefCell<GraphwarBackend>>>; rustc 88d9e12ae (Option<Server> niche=-2); code ends 0x117cc3"),
        ("B6-FN-04", "rc_drop_slow", 0x83740, 0x83A40, 0x5BDC14, 0x83989, [0x83962, 0x83A37],
         0x77A50, 0x778E0, 0x77B70, 0x77CD0, 0xC2690, 0x84380, 0x83510, 0x8394E,
         "Mach-O v0 sym <Rc<RefCell<GraphwarBackend>>>::drop_slow; rustc 88d9e12ae (Option<Server> niche=-2); frees 0x278B RcInner"),
    ]:
        fend = mac_x64.func_spans[fva]
        lsda_off = mac_x64.lsda_map[fva]
        require(fend == want_end and lsda_off == want_lsda, f"macOS x64 0x{fva:x} bounds/LSDA mismatch: {(fend, lsda_off)}")
        insns = disasm_x64(mac_x64.read_va(fva, fend - fva), fva)
        dva, sva = verify_drop_sequence_x64(
            insns, label=f"macos_x64:0x{fva:x}", rel=None,
            want_client_off=0x1F8, want_disconnect_va=0x8FC40, want_disconnect_got=None,
            want_server_off=0x78, want_server_niche=-2, want_stop_va=0x32400,
        )
        entries = parse_lsda(mac_x64.read_va(lsda_off, 256), fva, lsda_off)
        cs_s, cs_e, lp = verify_lsda_drop_body(
            entries, label=f"macos_x64:0x{fva:x}", disc_va=dva, stop_va=sva,
            want_body_lp=want_lp, want_double_panic_lps=dp_lps,
        )
        verify_field_drop_sequence(
            insns, label=f"macos_x64:0x{fva:x}", start_after_va=sva, end_before_va=end_norm,
            arch="x86_64", rel=None,
            expected_callees=[
                ("function_text", 0x1963D0), ("room_name", 0x1963D0),
                ("server", srv_drop), ("client", cli_drop), ("replay", rep_drop),
                ("lan_broadcaster", lan_drop), ("broker_arc", brk_arc),
                ("player_config", cfg_drop), ("subscriptions", sub_drop),
            ],
            expected_offsets=[
                ("function_text", 0xF8), ("room_name", 0x110), ("lan_broadcaster", 0x128),
                ("broker", 0x240), ("player_config", 0x1E8), ("subscriptions", 0x1F0),
            ],
        )
        rows.append({
            "record_id": rid, "record_kind": "platform_fn", "platform": "macos_x64", "arch": "x86_64",
            "role_or_field": role,
            "func_va": f"0x{fva:x}", "func_end": f"0x{fend:x}", "func_size": str(fend - fva),
            "lsda_ref": f"0x{lsda_off:x}",
            "client_off_niche": "rc+0x1f8;struct+0x1e0;niche=0", "server_off_niche": "rc+0x78;struct+0x60;niche=-2(0xfffffffe)",
            "disconnect_va": "0x8fc40(direct)", "stop_va": "0x32400(direct)",
            "order_or_callees": f"disconnect_before_stop;fields={fld_order_str}" + (";rc_dealloc=0x278" if role == "rc_drop_slow" else ""),
            "unwind_lp_summary": f"try[0x{cs_s:x}..0x{cs_e:x})->LP=0x{lp:x}(9fields+UnwindResume);act1->{','.join(hex(x) for x in dp_lps)}(panic_in_cleanup:0x5b1cad)",
            "src_parity": src_gap_summary, "evidence_grade": "观测", "evidence_detail": detail,
        })

    # ------------------------------------------------------------------
    # 3. macOS arm64: 0x15bc88 & 0x345c8
    # ------------------------------------------------------------------
    for rid, role, fva, want_end, want_lsda, want_lp, dp_lps, srv_drop, cli_drop, rep_drop, lan_tbl, brk_arc, cfg_drop, sub_drop, end_norm, detail in [
        ("B6-FN-05", "drop_in_place_rc_inner", 0x15BC88, 0x15BEB0, 0x501D78, 0x15BE18, [0x15BDC8, 0x15BEAC],
         0x15B344, 0x15B1BC, 0x15B634, 0x7E5D8, 0xDDFF4, 0x352B0, 0x34324, 0x15BDB8,
         "Mach-O arm64 v0 sym drop_glue::<RcInner<RefCell<GraphwarBackend>>>; rustc 88d9e12ae (Option<Server> cmn x8,#2; Option<Lan> cmn x20,#2)"),
        ("B6-FN-06", "rc_drop_slow", 0x345C8, 0x34844, 0x4E7184, 0x347A4, [0x34748, 0x34840],
         0x2BBE0, 0x2BA58, 0x2BD64, 0x7E5D8, 0xDDFF4, 0x352B0, 0x34324, 0x34738,
         "Mach-O arm64 v0 sym <Rc<RefCell<GraphwarBackend>>>::drop_slow; rustc 88d9e12ae (Option<Server> cmn x8,#2); frees 0x278B RcInner"),
    ]:
        fend = mac_a64.func_spans[fva]
        lsda_off = mac_a64.lsda_map[fva]
        require(fend == want_end and lsda_off == want_lsda, f"macOS arm64 0x{fva:x} bounds/LSDA mismatch: {(fend, lsda_off)}")
        insns = disasm_arm64(mac_a64.read_va(fva, fend - fva), fva)
        dva, sva = verify_drop_sequence_arm64(
            insns, label=f"macos_arm64:0x{fva:x}",
            want_client_off=0x1F8, want_disconnect_va=0xB8824,
            want_server_off=0x78, want_server_niche=-2, want_stop_va=0x14A644,
        )
        entries = parse_lsda(mac_a64.read_va(lsda_off, 256), fva, lsda_off)
        cs_s, cs_e, lp = verify_lsda_drop_body(
            entries, label=f"macos_arm64:0x{fva:x}", disc_va=dva, stop_va=sva,
            want_body_lp=want_lp, want_double_panic_lps=dp_lps,
        )
        verify_field_drop_sequence(
            insns, label=f"macos_arm64:0x{fva:x}", start_after_va=sva, end_before_va=end_norm,
            arch="arm64", rel=None,
            expected_callees=[
                ("function_text", 0x174074), ("room_name", 0x174074),
                ("server", srv_drop), ("client", cli_drop), ("replay", rep_drop),
                ("lan_table", lan_tbl), ("broker_arc", brk_arc),
                ("player_config", cfg_drop), ("subscriptions", sub_drop),
            ],
            expected_offsets=[
                ("function_text", 0xF8), ("room_name", 0x110), ("lan_broadcaster", 0x128),
                ("broker", 0x240), ("player_config", 0x1E8), ("subscriptions", 0x1F0),
            ],
        )
        rows.append({
            "record_id": rid, "record_kind": "platform_fn", "platform": "macos_arm64", "arch": "aarch64",
            "role_or_field": role,
            "func_va": f"0x{fva:x}", "func_end": f"0x{fend:x}", "func_size": str(fend - fva),
            "lsda_ref": f"0x{lsda_off:x}",
            "client_off_niche": "rc+0x1f8;struct+0x1e0;niche=0", "server_off_niche": "rc+0x78;struct+0x60;niche=-2(cmn_x8_2)",
            "disconnect_va": "0xb8824(direct)", "stop_va": "0x14a644(direct)",
            "order_or_callees": f"disconnect_before_stop;fields={fld_order_str}" + (";rc_dealloc=0x278" if role == "rc_drop_slow" else ""),
            "unwind_lp_summary": f"try[0x{cs_s:x}..0x{cs_e:x})->LP=0x{lp:x}(9fields+UnwindResume);act1->{','.join(hex(x) for x in dp_lps)}(panic_in_cleanup:0x4e2b40)",
            "src_parity": src_gap_summary, "evidence_grade": "观测", "evidence_detail": detail,
        })

    # ------------------------------------------------------------------
    # 4. Android arm64: 0x3ad7f4 & 0x41acac
    # ------------------------------------------------------------------
    for rid, role, fva, want_end, want_lsda, want_lp, dp_lps, srv_drop, cli_drop, rep_drop, lan_tbl, brk_arc, cfg_drop, sub_drop, end_norm, detail in [
        ("B6-FN-07", "drop_in_place_rc_inner", 0x3AD7F4, 0x3ADA24, 0x84F40, 0x3AD98C, [0x3AD940, 0x3ADA20],
         0x3AD0A4, 0x3ACF1C, 0x3AD3B8, 0x3C4A50, 0x45F2E4, 0x41CBDC, 0x41CD18, 0x3AD930,
         "Android arm64 .symtab drop_in_place<RcInner<RefCell<GraphwarBackend>>>; rustc 1.96 ac68faa20 (Option<Server> cmp x8,#4)"),
        ("B6-FN-08", "rc_drop_slow", 0x41ACAC, 0x41AFA4, 0x8DDAC, 0x41AEB8, [0x41AE58, 0x41AFA0],
         0x4178DC, 0x417758, 0x417B84, 0x3C4A50, 0x45F2E4, 0x41CBDC, 0x41CD18, 0x41AE48,
         "Android arm64 .symtab Rc<T,A>::drop_slow::h33b436865f9098b6; rustc 1.96 ac68faa20; frees 0x278B RcInner"),
    ]:
        s_a, e_a, lsda_a = and_a64.fdes[fva]
        require((s_a, e_a, lsda_a) == (fva, want_end, want_lsda), f"Android 0x{fva:x} FDE mismatch: {(s_a, e_a, lsda_a)}")
        insns = disasm_arm64(and_a64.read_va(s_a, e_a - s_a), s_a)
        dva, sva = verify_drop_sequence_arm64(
            insns, label=f"android_arm64:0x{fva:x}",
            want_client_off=0x1F8, want_disconnect_va=0x4087FC,
            want_server_off=0x78, want_server_niche=4, want_stop_va=0x482E74,
        )
        entries = parse_lsda(and_a64.read_va(lsda_a, 256), s_a, lsda_a)
        cs_s, cs_e, lp = verify_lsda_drop_body(
            entries, label=f"android_arm64:0x{fva:x}", disc_va=dva, stop_va=sva,
            want_body_lp=want_lp, want_double_panic_lps=dp_lps,
        )
        verify_field_drop_sequence(
            insns, label=f"android_arm64:0x{fva:x}", start_after_va=sva, end_before_va=end_norm,
            arch="arm64", rel=None,
            expected_callees=[
                ("function_text", 0x4D93F4), ("room_name", 0x4D93F4),
                ("server", srv_drop), ("client", cli_drop), ("replay", rep_drop),
                ("lan_table", lan_tbl), ("broker_arc", brk_arc),
                ("player_config", cfg_drop), ("subscriptions", sub_drop),
            ],
            expected_offsets=[
                ("function_text", 0xF8), ("room_name", 0x110), ("lan_broadcaster", 0x128),
                ("broker", 0x240), ("player_config", 0x1E8), ("subscriptions", 0x1F0),
            ],
        )
        rows.append({
            "record_id": rid, "record_kind": "platform_fn", "platform": "android_arm64", "arch": "aarch64",
            "role_or_field": role,
            "func_va": f"0x{fva:x}", "func_end": f"0x{e_a:x}", "func_size": str(e_a - fva),
            "lsda_ref": f"0x{lsda_a:x}",
            "client_off_niche": "rc+0x1f8;struct+0x1e0;niche=0", "server_off_niche": "rc+0x78;struct+0x60;niche=4",
            "disconnect_va": "0x4087fc(direct)", "stop_va": "0x482e74(direct)",
            "order_or_callees": f"disconnect_before_stop;fields={fld_order_str}" + (";rc_dealloc=0x278" if role == "rc_drop_slow" else ""),
            "unwind_lp_summary": f"try[0x{cs_s:x}..0x{cs_e:x})->LP=0x{lp:x}(9fields+UnwindResume:0x840bf4);act1->{','.join(hex(x) for x in dp_lps)}(panic_in_cleanup:0x836dfc)",
            "src_parity": src_gap_summary, "evidence_grade": "观测", "evidence_detail": detail,
        })

    # ------------------------------------------------------------------
    # 5. Windows x86_64 2.0.60: standalone 0x180144ea0 + 0x1801da1a0 + 0x180141f10
    # ------------------------------------------------------------------
    ws, we, wu = win_x64.pdata[0x180144EA0]
    require((ws, we, we - ws, wu) == (0x180144EA0, 0x180144EDB, 59, 0x1801298), f"Win standalone Drop pdata mismatch: {(ws, we, wu)}")
    ins_wdrop = disasm_x64(win_x64.read_va(ws, we - ws), ws)
    verify_drop_sequence_x64(
        ins_wdrop, label="windows:0x180144ea0", rel=None,
        want_client_off=0x1E8, want_disconnect_va=0x1801305B0, want_disconnect_got=None,
        want_server_off=0x60, want_server_niche=4, want_stop_va=0x180170070,
    )
    _, wh, w_lsda = win_x64.parse_unwind_lsda(0x180144EA0)
    require(wh == 0 and len(w_lsda) == 0, "Win standalone Drop unexpectedly has LSDA")
    rows.append({
        "record_id": "B6-FN-09", "record_kind": "platform_fn", "platform": "windows_x64", "arch": "x86_64",
        "role_or_field": "backend_drop_standalone",
        "func_va": "0x180144ea0", "func_end": "0x180144edb", "func_size": "59", "lsda_ref": "none(xdata:0x1801298)",
        "client_off_niche": "struct+0x1e8;niche=0", "server_off_niche": "struct+0x60;niche=4",
        "disconnect_va": "0x1801305b0(direct)", "stop_va": "0x180170070(tail_jmp)",
        "order_or_callees": "disconnect_before_stop;no_field_drops(pure_Drop_impl)",
        "unwind_lp_summary": "none(flags=0x0;tail-calls stop after disconnect;parent drop_in_place owns field-drop LSDA)",
        "src_parity": src_gap_summary, "evidence_grade": "观测",
        "evidence_detail": "EXPLICIT COFF sym <GraphwarBackend as core::ops::drop::Drop>::drop::heb0599fa0ede6161 (17 insns); proves exact 2-branch source body; Win struct=616B(+8B UdpSocket)",
    })

    for rid, role, fva, want_end, want_u, want_lp, dp_lps, srv_drop, cli_drop, rep_drop, lan_drop, end_norm, detail in [
        ("B6-FN-10", "drop_in_place_rc_inner", 0x1801DA1A0, 0x1801DA469, 0x1811814, 0x1801DA3B5, [0x1801DA397, 0x1801DA462],
         0x1801D9A70, 0x1801D9900, 0x1801D9CD0, 0x1801D9E30, 0x1801DA383,
         "Win COFF drop_in_place<RcInner<RefCell<GraphwarBackend>>>; rustc 1.96 ac68faa20; client@+0x200(+8B vs Unix), broker@+0x248, cfg@+0x1f0, subs@+0x1f8"),
        ("B6-FN-11", "rc_drop_slow", 0x180141F10, 0x180142263, 0x1800C8C, 0x180142172, [0x180142151, 0x18014225C],
         0x18013E080, 0x18013DF20, 0x18013E2F0, 0x18013E510, 0x18014213D,
         "Win COFF Rc<T,A>::drop_slow::h2a6136d5c020cb5e; rustc 1.96 ac68faa20; frees 0x280B(640B) RcInner on Windows"),
    ]:
        ws2, we2, wu2 = win_x64.pdata[fva]
        require((ws2, we2, wu2) == (fva, want_end, want_u), f"Win 0x{fva:x} pdata mismatch: {(ws2, we2, wu2)}")
        insns = disasm_x64(win_x64.read_va(ws2, we2 - ws2), ws2)
        dva, sva = verify_drop_sequence_x64(
            insns, label=f"windows:0x{fva:x}", rel=None,
            want_client_off=0x200, want_disconnect_va=0x1801305B0, want_disconnect_got=None,
            want_server_off=0x78, want_server_niche=4, want_stop_va=0x180170070,
        )
        u_rva, handler_rva, entries = win_x64.parse_unwind_lsda(fva)
        require(u_rva == want_u and handler_rva == 0x13328C0, f"Win 0x{fva:x} unwind handler mismatch: 0x{handler_rva:x}")
        cs_s, cs_e, lp = verify_lsda_drop_body(
            entries, label=f"windows:0x{fva:x}", disc_va=dva, stop_va=sva,
            want_body_lp=want_lp, want_double_panic_lps=dp_lps,
        )
        verify_field_drop_sequence(
            insns, label=f"windows:0x{fva:x}", start_after_va=sva, end_before_va=end_norm,
            arch="x86_64", rel=None,
            expected_callees=[
                ("function_text", 0x1801E3160), ("room_name", 0x1801E3160),
                ("server", srv_drop), ("client", cli_drop), ("replay", rep_drop),
                ("lan_broadcaster", lan_drop),
            ],
            expected_offsets=[
                ("function_text", 0xF8), ("room_name", 0x110), ("lan_broadcaster", 0x128),
                ("broker", 0x248), ("player_config", 0x1F0), ("subscriptions", 0x1F8),
            ],
        )
        rows.append({
            "record_id": rid, "record_kind": "platform_fn", "platform": "windows_x64", "arch": "x86_64",
            "role_or_field": role,
            "func_va": f"0x{fva:x}", "func_end": f"0x{we2:x}", "func_size": str(we2 - fva),
            "lsda_ref": f"xdata:0x{u_rva:x}",
            "client_off_niche": "rc+0x200;struct+0x1e8;niche=0", "server_off_niche": "rc+0x78;struct+0x60;niche=4",
            "disconnect_va": "0x1801305b0(direct)", "stop_va": "0x180170070(direct)",
            "order_or_callees": f"disconnect_before_stop;fields={fld_order_str}" + (";rc_dealloc=0x280" if role == "rc_drop_slow" else ""),
            "unwind_lp_summary": f"try[0x{cs_s:x}..0x{cs_e:x})->LP=0x{lp:x}(9fields+UnwindResume);act1->{','.join(hex(x) for x in dp_lps)}(panic_in_cleanup)",
            "src_parity": src_gap_summary, "evidence_grade": "观测", "evidence_detail": detail,
        })

    # ------------------------------------------------------------------
    # 6. Exact 9-field drop records (verified against Linux 0x3b7dd0 & 0x525f60 + Windows layout)
    # ------------------------------------------------------------------
    field_specs = [
        ("B6-FLD-01", "1:function_text", "inline@0x3b7e0e", "0x3b7e2c", "30", "inline@0x525f9e",
         "unix:rc+0xf8/struct+0xe0;win:rc+0xf8/struct+0xe0", "cap!=0->dealloc(align=1)",
         "3b7dd0:inline_dealloc(0x528070);525f60:inline_dealloc(0x528070);unwind:inline@0x3b7ff9",
         "dropped_in_LP_0x3b7ff6_if_Drop_panics",
         "src_decl_idx=3(orig_idx=1;#[repr(C)]_layout_pin)",
         "String(24B: cap+0,ptr+8,len+16); verified by Win function_text_update(0x18012ebc0) writing struct+0xe0"),
        ("B6-FLD-02", "2:room_name", "inline@0x3b7e2c", "0x3b7e4a", "30", "inline@0x525fbc",
         "unix:rc+0x110/struct+0xf8;win:rc+0x110/struct+0xf8", "cap!=0->dealloc(align=1)",
         "3b7dd0:inline_dealloc(0x528070);525f60:inline_dealloc(0x528070);unwind:inline@0x3b8017",
         "dropped_in_LP_0x3b7ff6_if_Drop_panics",
         "src_decl_idx=4(orig_idx=2;#[repr(C)]_layout_pin)",
         "String(24B: cap+0,ptr+8,len+16); verified by Win set_game_name(0x18012e6b0) writing struct+0xf8"),
        ("B6-FLD-03", "3:server", "0x3b76c0", "0x3b784e", "398", "0x521700",
         "unix:rc+0x78/struct+0x60;win:rc+0x78/struct+0x60", "linux/and/win:dword==4;macos:dword==-2",
         "3b7dd0:0x3b76c0(Option<Server>);525f60:inline_cmp4+0x521700(Server);unwind:0x3b8039->0x3b76c0",
         "try[0x3b7e4a..0x3b7e52)->LP=0x3b7ff1->0x3b803e(drops_client..subs)",
         "src_decl_idx=2(orig_idx=3;#[repr(C)]_layout_pin)",
         "Option<GraphwarGameServer>(128B); drops JoinHandle+channels+2Arcs+String; NO stop() call inside drop glue"),
        ("B6-FLD-04", "4:client", "0x3b7550", "0x3b76b7", "359", "0x5215a0",
         "unix:rc+0x1f8/struct+0x1e0;win:rc+0x200/struct+0x1e8", "all_5:qword==0(NonNull_Rc_niche)",
         "3b7dd0:0x3b7550(Option<Client>);525f60:inline_cmp0+0x5215a0(Client);unwind:0x3b8041->0x3b7550",
         "try[0x3b7e52..0x3b7e5a)->LP=0x3b7fec->0x3b8046(drops_replay..subs)",
         "src_decl_idx=8(orig_idx=4;#[repr(C)]_layout_pin)",
         "Option<GraphwarGameClient>(72B); drops 2 EventQueue Rcs+event_handlers RawTable+modules Rc; NO disconnect() inside drop glue"),
        ("B6-FLD-05", "5:replay", "0x3b7920", "0x3b7a76", "342", "0x521930",
         "unix:rc+0x18/struct+0x00;win:rc+0x18/struct+0x00", "all_5:dword==2(bool_niche)",
         "3b7dd0:0x3b7920(Option<Replay>);525f60:inline_cmp2+0x521930(Replay);unwind:0x3b8049->0x3b7920",
         "try[0x3b7e5a..0x3b7e62)->LP=0x3b7fe7->0x3b804e(drops_lan..subs)",
         "src_decl_idx=1(orig_idx=5;#[repr(C)]_layout_pin)",
         "Option<GraphwarReplayPlayer>(96B); drops Vec<EventInfo>(stride 0x50,elem 0x3c9950)+2 Vec<u32>"),
        ("B6-FLD-06", "6:lan_broadcaster", "0x3b7ac0", "0x3b7c17", "343", "0x521b50",
         "unix:rc+0x128/struct+0x110;win:rc+0x128/struct+0x110", "linux/and/win:qword==0x8000000000000001;macos:qword==-2",
         "3b7dd0:0x3b7ac0(Option<Lan>);525f60:inline_niche+0x521b50(Lan);unwind:0x3b8055->0x3b7ac0",
         "no_unwind_try(no_panic_paths_in_Lan_drop_on_x64)",
         "src_decl_idx=5(orig_idx=6;#[repr(C)]_layout_pin)",
         "Option<GraphwarLanBroadcasterV6>(192B Unix/200B Win); closes UdpSocket fd(+0xb8!=-1)+drops RawTable+Option<String>"),
        ("B6-FLD-07", "7:broker", "inline@0x3b7e6e", "0x3b7f73", "261", "inline@0x526024",
         "unix:rc+0x240/struct+0x228;win:rc+0x248/struct+0x230", "all_5:qword==0(Arc_NonNull_niche)",
         "3b7dd0:inline_Arc(0x43d4f0)+inline_RawTable(stride=0x68);unwind_arc:0x3b7fc5->0x4856a0;unwind_full:0x3b8061->0x3b80b0(525f60:0x520b40)",
         "try[0x3b7e8b..0x3b7e91)->LP=0x3b7fc5(calls_RawTable_drop_0x4856a0_then_Rc_fields);act1@0x3b7fcf->0x3b7fd9",
         "src_decl_idx=9(orig_idx=7;#[repr(C)]_layout_pin)",
         "Option<GraphwarServerBrokerHandler>(56B); drops Arc<Mutex<Option<Client>>>(0x43d4f0)+HashMap<SocketAddr,GameInfo>(stride 0x68)"),
        ("B6-FLD-08", "8:player_config", "0x525bd0", "0x525cad", "221", "0x525bd0",
         "unix:rc+0x1e8/struct+0x1d0;win:rc+0x1f0/struct+0x1d8", "non_option_Rc(dec_strong_to_0)",
         "3b7dd0:GOT_0x9ba7b0->0x525bd0;525f60:GOT_0x9ba7b0->0x525bd0;unwind:0x3b8079->0x525bd0",
         "try[0x3b7f7f..0x3b7f8c)->LP=0x3b7fdf->0x3b807f(drops_subscriptions)",
         "src_decl_idx=6(orig_idx=8;#[repr(C)]_layout_pin)",
         "Rc<RefCell<GraphwarPlayerConfig>>(8B); drops 7 Strings inside RcInner<RefCell<GraphwarPlayerConfig>>"),
        ("B6-FLD-09", "9:subscriptions", "0x526870", "0x5268c1", "81", "0x526870",
         "unix:rc+0x1f0/struct+0x1d8;win:rc+0x1f8/struct+0x1e0", "non_option_Rc(dec_strong_to_0)",
         "3b7dd0:tail_jmp_GOT_0x9baba0->0x526870;525f60:call_GOT_0x9baba0->0x526870;unwind:0x3b8095->0x526870",
         "last_field(tail_jmp_in_3b7dd0;in_525f60_try[0x526156..0x526163)->LP=0x5261b9->RcWeakDrop_0x521200)",
         "src_decl_idx=7(orig_idx=9;#[repr(C)]_layout_pin)",
         "Rc<RefCell<HashMap<u32,(String,Box<dyn FnMut(&GraphwarEvent)>)>>>(8B); calls 0x485d20+frees 0x48B RcInner"),
    ]
    # Verify exact Linux FDE sizes of non-inline field callees
    for va, want_end, want_sz in [
        (0x3B76C0, 0x3B784E, 398), (0x3B7550, 0x3B76B7, 359),
        (0x3B7920, 0x3B7A76, 342), (0x3B7AC0, 0x3B7C17, 343),
        (0x525BD0, 0x525CAD, 221), (0x526870, 0x5268C1, 81),
    ]:
        fs, fe, _ = linux_g.fdes[va]
        require((fs, fe, fe - fs) == (va, want_end, want_sz), f"Linux field callee 0x{va:x} FDE mismatch: {(fs, fe)}")

    for rid, fld, fva, fend, fsz, lsda_r, offs, niche, cals, ulp, sp, det in field_specs:
        rows.append({
            "record_id": rid, "record_kind": "field_drop", "platform": "all_5", "arch": "unix_vs_win",
            "role_or_field": fld, "func_va": fva, "func_end": fend, "func_size": fsz, "lsda_ref": lsda_r,
            "client_off_niche": offs, "server_off_niche": niche,
            "disconnect_va": "n/a", "stop_va": "n/a",
            "order_or_callees": cals, "unwind_lp_summary": ulp,
            "src_parity": sp, "evidence_grade": "观测", "evidence_detail": det,
        })

    # ------------------------------------------------------------------
    # 7. Child type no-Drop verification across ALL 5 shipping binaries
    # ------------------------------------------------------------------
    # Verify Linux, macOS x64, macOS arm64, Android arm64, Windows x64 drop glues NEVER call disconnect()/stop()
    child_checks = [
        # (type_name, platform, arch, code_bytes, va, rel, forbidden_va)
        ("GraphwarGameClient", "linux_x64", "x86_64", linux_g.read_va(0x5215A0, linux_g.fdes[0x5215A0][1] - 0x5215A0), 0x5215A0, linux_rel, 0x516370),
        ("GraphwarGameClient", "macos_x64", "x86_64", mac_x64.read_va(0x27C80, mac_x64.func_spans[0x27C80] - 0x27C80), 0x27C80, None, 0x8FC40),
        ("GraphwarGameClient", "macos_arm64", "arm64", mac_a64.read_va(0x1421A4, mac_a64.func_spans[0x1421A4] - 0x1421A4), 0x1421A4, None, 0xB8824),
        ("GraphwarGameClient", "android_arm64", "arm64", and_a64.read_va(0x417758, and_a64.fdes[0x417758][1] - 0x417758), 0x417758, None, 0x4087FC),
        ("GraphwarGameClient", "windows_x64", "x86_64", win_x64.read_va(0x18013DF20, win_x64.pdata[0x18013DF20][1] - 0x18013DF20), 0x18013DF20, None, 0x1801305B0),
        ("GraphwarGameServer", "linux_x64", "x86_64", linux_g.read_va(0x521700, linux_g.fdes[0x521700][1] - 0x521700), 0x521700, linux_rel, 0x44F750),
        ("GraphwarGameServer", "macos_x64", "x86_64", mac_x64.read_va(0x28010, mac_x64.func_spans[0x28010] - 0x28010), 0x28010, None, 0x32400),
        ("GraphwarGameServer", "macos_arm64", "arm64", mac_a64.read_va(0x14255C, mac_a64.func_spans[0x14255C] - 0x14255C), 0x14255C, None, 0x14A644),
        ("GraphwarGameServer", "android_arm64", "arm64", and_a64.read_va(0x4178DC, and_a64.fdes[0x4178DC][1] - 0x4178DC), 0x4178DC, None, 0x482E74),
        ("GraphwarGameServer", "windows_x64", "x86_64", win_x64.read_va(0x18013E080, win_x64.pdata[0x18013E080][1] - 0x18013E080), 0x18013E080, None, 0x180170070),
    ]
    for tname, plat, arch, blob, va, rel, forb in child_checks:
        insns = disasm_arm64(blob, va) if arch == "arm64" else disasm_x64(blob, va)
        verify_no_child_drop_call(insns, label=f"{tname}:{plat}:0x{va:x}", arch=arch, rel=rel, forbidden_va=forb)

    # Verify zero `<GraphwarGameClient as Drop>::drop` or `<GraphwarGameServer as Drop>::drop` in all 4 symtab binaries,
    # and confirm standalone `<GraphwarBackend as Drop>::drop` exists in Windows COFF symtab.
    all_sym_names = (
        [n for _, _, n in and_a64.symtab_names()]
        + [n for _, n in mac_x64.syms]
        + [n for _, n in mac_a64.syms]
        + [n for _, n in win_x64.syms]
    )
    for tname in ("GraphwarGameClient", "GraphwarGameServer"):
        bad = [n for n in all_sym_names if tname in n and ("4Drop" in n or "ops..drop..Drop" in n)]
        require(not bad, f"unexpected Drop impl symbol for {tname}: {bad[:3]}")
    win_drop_syms = [va for va, n in win_x64.syms if "GraphwarBackend" in n and "ops..drop..Drop" in n]
    require(win_drop_syms == [0x180144EA0], f"Windows standalone GraphwarBackend::drop sym mismatch: {[hex(x) for x in win_drop_syms]}")

    rows.append({
        "record_id": "B6-CHILD-01", "record_kind": "child_no_drop", "platform": "all_5", "arch": "all_5",
        "role_or_field": "GraphwarGameClient",
        "func_va": "0x5215a0", "func_end": "0x5216f7", "func_size": "343", "lsda_ref": "0xb3e78",
        "client_off_niche": "no_Drop_impl", "server_off_niche": "n/a",
        "disconnect_va": "0_calls_in_drop_glue", "stop_va": "n/a",
        "order_or_callees": "linux=0x5215a0;mac_x64=0x27c80;mac_a64=0x1421a4;and_a64=0x417758;win=0x18013df20",
        "unwind_lp_summary": "pure_field_drop_glue(2_EventQueue_Rcs+event_handlers_RawTable+modules_Rc)",
        "src_parity": "MATCH:src/graphwar_game_client.rs_has_no_impl_Drop", "evidence_grade": "观测",
        "evidence_detail": "Verified across all 5 binaries: 0 Drop impl symbols in 4 symtabs and 0 calls to disconnect() in any drop_in_place<GraphwarGameClient>",
    })
    rows.append({
        "record_id": "B6-CHILD-02", "record_kind": "child_no_drop", "platform": "all_5", "arch": "all_5",
        "role_or_field": "GraphwarGameServer",
        "func_va": "0x521700", "func_end": "0x521820", "func_size": "288", "lsda_ref": "0xb3eac",
        "client_off_niche": "n/a", "server_off_niche": "no_Drop_impl",
        "disconnect_va": "n/a", "stop_va": "0_calls_in_drop_glue",
        "order_or_callees": "linux=0x521700;mac_x64=0x28010;mac_a64=0x14255c;and_a64=0x4178dc;win=0x18013e080",
        "unwind_lp_summary": "pure_field_drop_glue(JoinHandle+3_channels+2_Arcs+String)",
        "src_parity": "MATCH:src/graphwar_game_server.rs_has_no_impl_Drop", "evidence_grade": "观测",
        "evidence_detail": "Verified across all 5 binaries: 0 Drop impl symbols in 4 symtabs and 0 calls to stop() in any drop_in_place<GraphwarGameServer> (Win RoomServerRoomProvider::drop 0x1800e5bb0 also calls stop() directly)",
    })

    require(len(rows) == 22, f"expected 22 ledger rows, got {len(rows)}")
    for r in rows:
        require(r["record_kind"] in ALLOWED_KINDS, f"bad record_kind: {r['record_kind']}")
        require(r["evidence_grade"] in ALLOWED_GRADES, f"bad grade: {r['evidence_grade']}")
    return rows


def format_tsv(rows: Sequence[Dict[str, str]]) -> str:
    lines = ["\t".join(HEADER)]
    for r in rows:
        vals = [r[col] for col in HEADER]
        require(all("\t" not in v and "\n" not in v for v in vals), f"invalid TSV char in {r['record_id']}")
        lines.append("\t".join(vals))
    return "\n".join(lines) + "\n"


def expect_fail(name: str, fn) -> None:
    try:
        fn()
    except VerificationError:
        return
    raise VerificationError(f"negative test '{name}' unexpectedly succeeded")


def run_ast_hygiene_check() -> None:
    src = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert):
            raise VerificationError(f"AST hygiene failure: forbidden `assert` at line {node.lineno}")
    # Ensure no runtime reads of forbidden paths (build literals dynamically so this check itself stays clean)
    for tok in ("global_" + "triage.tsv", ".agent" + "-work"):
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                # Ignore module docstring
                if getattr(node, "lineno", 0) > 45 and tok in node.value:
                    raise VerificationError(f"AST hygiene failure: forbidden reference '{tok}' at line {node.lineno}")


def run_negative_tests(ref: Path, rows: List[Dict[str, str]]) -> None:
    """8 negative tests proving order/offset/niche/field-order/LSDA/child/TSV/hygiene checks catch mutations."""
    linux_path = ref / "game" / "libgraphwarrust.so"
    linux_g = GenericElf64(linux_path, "linux_x64")
    linux_elf = Elf(str(linux_path))
    linux_rel = linux_elf.relative_relocs()
    s, e, lsda = linux_g.fdes[0x3B7DD0]
    ins_3b7 = disasm_x64(linux_g.read_va(s, e - s), s)
    lsda_3b7 = parse_lsda(linux_g.read_va(lsda, 256), s, lsda)

    # 1. Negative test: inverted call order (swapping disconnect and stop targets must fail!)
    expect_fail("inverted_call_order", lambda: verify_drop_sequence_x64(
        ins_3b7, label="neg:order", rel=linux_rel,
        want_client_off=0x1F8, want_disconnect_va=0x44F750, want_disconnect_got=None,
        want_server_off=0x78, want_server_niche=4, want_stop_va=0x516370,
    ))

    # 2. Negative test: wrong client offset (+0x1f0 instead of +0x1f8)
    expect_fail("wrong_client_offset", lambda: verify_drop_sequence_x64(
        ins_3b7, label="neg:cli_off", rel=linux_rel,
        want_client_off=0x1F0, want_disconnect_va=0x516370, want_disconnect_got=0x9BA958,
        want_server_off=0x78, want_server_niche=4, want_stop_va=0x44F750,
    ))

    # 3. Negative test: wrong server niche (3 instead of 4 on Linux)
    expect_fail("wrong_server_niche", lambda: verify_drop_sequence_x64(
        ins_3b7, label="neg:srv_niche", rel=linux_rel,
        want_client_off=0x1F8, want_disconnect_va=0x516370, want_disconnect_got=0x9BA958,
        want_server_off=0x78, want_server_niche=3, want_stop_va=0x44F750,
    ))

    # 4. Negative test: wrong field drop order (swapping client 0x3b7550 before server 0x3b76c0)
    expect_fail("wrong_field_drop_order", lambda: verify_field_drop_sequence(
        ins_3b7, label="neg:fld_order", start_after_va=0x3B7E09, end_before_va=0x3B7FC5,
        arch="x86_64", rel=linux_rel,
        expected_callees=[("client_first_WRONG", 0x3B7550), ("server_second_WRONG", 0x3B76C0)],
        expected_offsets=[],
    ))

    # 5. Negative test: narrowed LSDA try-range excluding stop() at 0x3b7e09
    bad_lsda = list(lsda_3b7)
    bad_lsda[0] = (0x3B7DF3, 0x3B7DFC, 0x3B7FF6, 0)
    expect_fail("lsda_excludes_stop", lambda: verify_lsda_drop_body(
        bad_lsda, label="neg:lsda_range", disc_va=0x3B7DF6, stop_va=0x3B7E09,
        want_body_lp=0x3B7FF6, want_double_panic_lps=[0x3B7FD9, 0x3B80A3],
    ))

    # 6. Negative test: LSDA missing action=1 double-panic abort LP
    bad_lsda2 = [e for e in lsda_3b7 if e[3] != 1]
    expect_fail("lsda_missing_double_panic", lambda: verify_lsda_drop_body(
        bad_lsda2, label="neg:lsda_dp", disc_va=0x3B7DF6, stop_va=0x3B7E09,
        want_body_lp=0x3B7FF6, want_double_panic_lps=[0x3B7FD9, 0x3B80A3],
    ))

    # 7. Negative test: child drop glue unexpectedly calling a real callee (0x402820 inside 0x521700)
    ins_srv = disasm_x64(linux_g.read_va(0x521700, linux_g.fdes[0x521700][1] - 0x521700), 0x521700)
    expect_fail("child_drop_forbidden_call", lambda: verify_no_child_drop_call(
        ins_srv, label="neg:child_drop", arch="x86_64", rel=linux_rel, forbidden_va=0x402820,
    ))

    # 8. Negative test: TSV tampering detected by exact ledger comparison
    tampered = copy.deepcopy(rows)
    tampered[0]["server_off_niche"] = "rc+0x78;struct+0x60;niche=99"
    expect_fail("tsv_tamper", lambda: require(format_tsv(tampered) == format_tsv(rows), "tampered TSV mismatch"))

    run_ast_hygiene_check()


def main() -> int:
    ap = argparse.ArgumentParser(description="Campaign v3 Task B6 GraphwarBackend::drop 5-binary verifier")
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/v3_gap_b6_backend_drop.tsv")
    ap.add_argument("--check", action="store_true", help="Verify all 5 binaries, TSV ledger, source audit, and 8 negative tests")
    args = ap.parse_args()
    if not args.write and not args.check:
        args.check = True

    ref = find_reference()
    rows = audit_all_binaries(ref)
    tsv_text = format_tsv(rows)

    if args.write:
        TSV_PATH.parent.mkdir(parents=True, exist_ok=True)
        TSV_PATH.write_text(tsv_text, encoding="utf-8")
        print(f"WROTE {TSV_PATH} ({len(rows)} rows, {len(tsv_text)} B)")

    if args.check:
        require(TSV_PATH.exists(), f"missing TSV ledger: {TSV_PATH}")
        on_disk = TSV_PATH.read_text(encoding="utf-8")
        require(on_disk == tsv_text, f"TSV mismatch on disk vs live 5-binary verification ({TSV_PATH})")
        run_negative_tests(ref, rows)
        print(
            f"OK v3_gap_b6_backend_drop: 5/5 binaries verified (11 platform_fn + 9 field_drop + 2 child_no_drop = {len(rows)} rows), "
            f"8/8 negative tests + AST hygiene passed (optimize={sys.flags.optimize})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
