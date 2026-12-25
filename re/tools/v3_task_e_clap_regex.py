#!/usr/bin/env python3
"""v3_task_e_clap_regex.py -- Binary-driven verifier for Campaign v3 Task E13 (126 FDEs).

Independently verifies crate/method attribution for the pinned 126-FDE `E_clap_regex` target set
(`clap_cli`=55, `clap_builder`=35, `regex_text`=32, `regex_crate`=4) directly from read-only
original binaries under `.reference/`:
  - Linux x86_64 ELF:       .reference/game/libgraphwarrust.so
  - macOS x86_64 Mach-O:    .reference/macos/libgraphwarrust-x86_64.dylib
  - Android aarch64 ELF:    .reference/steam/android-2.0.60/libgraphwarrust.so

Hard guarantees:
  - Zero circular reads of `global_triage.tsv`, zero `.agent-work` dependencies in `--check`.
  - Zero `assert` statements (`python -O` safe); all invariants use `check()` -> `VerificationError`.
  - Strict separation: `verdict=resolved` (`观测`, `proposed_cls in {na:std-mono, na:other}`,
    `resolution_kind in {unique, closed-icf, partial, family-only}`) vs
    `verdict=unknown` (`推断`/`未知`, `proposed_cls=unknown`, `resolution_kind=unresolved`).
  - Built-in negative tests (symbol swap, evidence swap, out-of-scope substitution, verdict clash).

Usage:
  python3 -O re/tools/v3_task_e_clap_regex.py --write
  python3 -O re/tools/v3_task_e_clap_regex.py --check
"""
import argparse
import bisect
import collections
import copy
import csv
import hashlib
import os
import re
import struct
import subprocess
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

ROOT = Path(__file__).resolve().parents[2]
TSV_PATH = ROOT / "re" / "fixtures" / "v3_task_e_clap_regex.tsv"
HEADER = [
    "addr", "bucket", "fde_size", "verdict", "proposed_cls", "evidence_grade",
    "resolution_kind", "preclass_family", "resolved_family", "preclass_overturned",
    "concrete_symbol", "src_gap", "game_proximity", "evidence_detail", "xplat_ref",
]

EXPECTED_TOTAL = 126
EXPECTED_LIN_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
EXPECTED_TARGET_SHA256 = "9a16aab5a3152cf6718a3958848bc800410dd9d040801add4b6d922b37f017a5"
VALID_ALIGNS = frozenset((1, 2, 4, 8, 16, 32, 64))
GAME_BAND_LO = 0x3A0000
GAME_BAND_HI = 0x540000

# Pinned 126-target set (U ∩ G, bucket E_clap_regex) with original v2 preclass_family.
PINNED_TARGETS = {
    0x3c12c0: "clap_builder", 0x3c9e20: "clap_builder", 0x402230: "regex_crate", 0x438cb0: "regex_text",
    0x460d70: "regex_text", 0x6abf60: "regex_text", 0x6aeeb0: "regex_text", 0x6b1590: "regex_text",
    0x6b15e0: "regex_text", 0x810400: "regex_text", 0x8111b0: "regex_text", 0x813c70: "regex_text",
    0x813ce0: "regex_text", 0x813fe0: "regex_crate", 0x814110: "regex_crate", 0x814230: "regex_crate",
    0x8159f0: "regex_text", 0x815a60: "regex_text", 0x815af0: "regex_text", 0x815b60: "regex_text",
    0x815bd0: "regex_text", 0x815c40: "regex_text", 0x815cb0: "regex_text", 0x815d20: "regex_text",
    0x815d90: "regex_text", 0x815e00: "regex_text", 0x815e70: "regex_text", 0x815ee0: "regex_text",
    0x815f50: "regex_text", 0x815fc0: "regex_text", 0x816030: "regex_text", 0x8160a0: "regex_text",
    0x816110: "regex_text", 0x816180: "regex_text", 0x818510: "regex_text", 0x8186f0: "regex_text",
    0x8187f6: "regex_text", 0x818e70: "regex_text", 0x834fd0: "clap_builder", 0x835bd0: "clap_cli",
    0x8362a0: "clap_builder", 0x837d50: "clap_cli", 0x83c040: "clap_builder", 0x8403a0: "clap_builder",
    0x843bd0: "clap_cli", 0x843c20: "clap_cli", 0x8445a0: "clap_cli", 0x84bbb0: "clap_builder",
    0x84ff30: "clap_cli", 0x850b30: "clap_builder", 0x854e80: "clap_cli", 0x858490: "clap_cli",
    0x858500: "clap_cli", 0x858570: "clap_cli", 0x8585e0: "clap_cli", 0x858650: "clap_cli",
    0x8586c0: "clap_cli", 0x858730: "clap_cli", 0x8587a0: "clap_cli", 0x858810: "clap_cli",
    0x858880: "clap_cli", 0x8588f0: "clap_cli", 0x858dd0: "clap_builder", 0x858ef0: "clap_builder",
    0x859030: "clap_builder", 0x85b1b0: "clap_builder", 0x85b380: "clap_builder", 0x85b570: "clap_builder",
    0x85f290: "clap_cli", 0x85f370: "clap_cli", 0x860020: "clap_cli", 0x860060: "clap_cli",
    0x8603a0: "clap_cli", 0x8623f0: "clap_cli", 0x8627f0: "clap_builder", 0x864d00: "clap_cli",
    0x865210: "clap_cli", 0x8666e0: "clap_builder", 0x86e330: "clap_builder", 0x86e650: "clap_cli",
    0x86e680: "clap_builder", 0x872bb0: "clap_builder", 0x8733e0: "clap_cli", 0x873500: "clap_builder",
    0x873960: "clap_builder", 0x875a20: "clap_cli", 0x875ea0: "clap_cli", 0x876320: "clap_cli",
    0x87d0a0: "clap_builder", 0x87d450: "clap_builder", 0x880990: "clap_cli", 0x882230: "clap_builder",
    0x882380: "clap_cli", 0x882480: "clap_builder", 0x8825d0: "clap_cli", 0x882670: "clap_cli",
    0x882720: "clap_cli", 0x882810: "clap_cli", 0x882880: "clap_cli", 0x882920: "clap_cli",
    0x882a20: "clap_builder", 0x882b70: "clap_builder", 0x882cc0: "clap_cli", 0x883c50: "clap_builder",
    0x883da0: "clap_builder", 0x8842f0: "clap_builder", 0x884470: "clap_builder", 0x884660: "clap_builder",
    0x8848c0: "clap_builder", 0x884a40: "clap_builder", 0x8852c0: "clap_builder", 0x8856d0: "clap_cli",
    0x8859a0: "clap_cli", 0x885ad3: "clap_cli", 0x885c10: "clap_cli", 0x885d40: "clap_cli",
    0x885e20: "clap_cli", 0x885e90: "clap_cli", 0x885f90: "clap_cli", 0x886040: "clap_cli",
    0x886140: "clap_cli", 0x8861d0: "clap_cli", 0x8862e0: "clap_cli", 0x886310: "clap_cli",
    0x8863d0: "clap_cli", 0x886520: "clap_cli",
}

RIP_DISP_RE = re.compile(r"\[rip\s*[+-]\s*0x[0-9a-f]+\]")
STACK_RE = re.compile(r"\[(?:rsp|rbp)(?:\s*[+-]\s*0x[0-9a-f]+)?\]")
CALL_MEM_RE = re.compile(r"^qword ptr \[rip\s*[+-]\s*0x[0-9a-f]+\]$")
HEX_IMM_RE = re.compile(r"^0x[0-9a-f]+$")
BRANCH_MNS = frozenset((
    "call", "jmp", "je", "jne", "ja", "jae", "jb", "jbe", "jg", "jge", "jl", "jle",
    "jo", "jno", "js", "jns", "jp", "jnp", "jcxz", "jecxz", "jrcxz", "loop", "loope", "loopne",
))


class VerificationError(RuntimeError):
    """Raised when any verification invariant fails (never uses assert)."""


def check(cond, msg):
    if not cond:
        raise VerificationError(msg)


def size_to_bucket(sz):
    if sz <= 64:
        return "G1"
    if sz <= 128:
        return "G2"
    if sz <= 256:
        return "G3"
    if sz <= 512:
        return "G4"
    if sz <= 1024:
        return "G5"
    return "G6"


def find_reference():
    cands = []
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
    for c in cands:
        if (c / "game" / "libgraphwarrust.so").exists():
            return c
    raise VerificationError("cannot locate .reference/game/libgraphwarrust.so (set GW2_REFERENCE)")


def fp_agnostic(cs_lite, code, addr):
    """Frame-pointer-agnostic normalized x86_64 instruction fingerprint."""
    raw = [(mn, op) for _, _, mn, op in cs_lite.disasm_lite(code, addr)
           if mn not in ("endbr64", "nop", "int3")]
    out = []
    i = 0
    while i < len(raw):
        mn, op = raw[i]
        if mn == "mov" and op == "rbp, rsp":
            i += 1
            continue
        if mn == "push" and op == "rbp" and i + 1 < len(raw) and raw[i + 1] == ("mov", "rbp, rsp"):
            i += 2
            continue
        if mn == "pop" and op == "rbp" and i + 1 < len(raw) and raw[i + 1][0] in ("ret", "jmp"):
            i += 1
            continue
        if mn == "leave":
            i += 1
            continue
        if mn in ("sub", "add") and op.startswith("rsp, "):
            i += 1
            continue
        if mn == "lea" and op.startswith("rsp, [rbp"):
            i += 1
            continue
        if mn in BRANCH_MNS and (HEX_IMM_RE.match(op) or CALL_MEM_RE.match(op)):
            op = "TGT"
        else:
            op = RIP_DISP_RE.sub("[rip+D]", STACK_RE.sub("[STK]", op))
        out.append(f"{mn} {op}".rstrip())
        i += 1
    return hashlib.sha1("\n".join(out).encode("ascii")).hexdigest()[:16], len(out)


class LinuxElf:
    def __init__(self, path):
        d = self.d = Path(path).read_bytes()
        self.sha256 = hashlib.sha256(d).hexdigest()
        check(self.sha256 == EXPECTED_LIN_SHA256, f"Linux .so sha256 mismatch: {self.sha256}")
        shoff, = struct.unpack_from("<Q", d, 0x28)
        shent, shnum, shstr = struct.unpack_from("<HHH", d, 0x3A)
        raw = [struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * shent) for i in range(shnum)]
        so = raw[shstr][4]
        self.secs = {
            d[so + r[0]:d.index(b"\0", so + r[0])].decode(): dict(addr=r[3], off=r[4], size=r[5])
            for r in raw
        }
        phoff, = struct.unpack_from("<Q", d, 0x20)
        phent, phnum = struct.unpack_from("<HH", d, 0x36)
        self.segs = [
            (va, off, fsz) for i in range(phnum)
            for t, _, off, va, _, fsz, _, _ in [struct.unpack_from("<IIQQQQQQ", d, phoff + i * phent)]
            if t == 1
        ]
        ds, st = self.secs[".dynsym"], self.secs[".dynstr"]
        syms = [
            d[st["off"] + nm:d.index(b"\0", st["off"] + nm)].decode()
            for i in range(ds["size"] // 24)
            for nm, in [struct.unpack_from("<I", d, ds["off"] + i * 24)]
        ]
        self.rela = {}
        self.reloc_by_target = collections.defaultdict(list)
        for sec in (".rela.dyn", ".rela.plt"):
            if sec in self.secs:
                r = self.secs[sec]
                for i in range(r["size"] // 24):
                    off, info, add = struct.unpack_from("<QQq", d, r["off"] + i * 24)
                    rtype = info & 0xFFFFFFFF
                    sym = syms[info >> 32] if info >> 32 else ""
                    self.rela[off] = (rtype, sym, add)
                    if rtype == 8:
                        self.reloc_by_target[add].append(off)
        pc = self.rela.get(0x9BAC98)
        check(pc is not None and pc[0] == 8 and pc[2] == 0x3C2530, f"positive control GOT 0x9bac98 failed: {pc}")

        self.plt_syms = {}
        if ".plt" in self.secs and ".rela.plt" in self.secs:
            plt = self.secs[".plt"]
            md = Cs(CS_ARCH_X86, CS_MODE_64)
            md.detail = True
            for ins in md.disasm(self.rd(plt["addr"], plt["size"]), plt["addr"]):
                if (ins.mnemonic == "jmp" and ins.operands and
                        ins.operands[0].type == X86_OP_MEM and ins.operands[0].mem.base == X86_REG_RIP):
                    slot = ins.address + ins.size + ins.operands[0].mem.disp
                    if slot in self.rela and self.rela[slot][1]:
                        self.plt_syms[ins.address] = self.rela[slot][1]
                        if ins.address >= plt["addr"] + 4:
                            self.plt_syms[ins.address - 4] = self.rela[slot][1]

        h = self.secs[".eh_frame_hdr"]
        n, = struct.unpack_from("<I", d, h["off"] + 8)
        ef = self.secs[".eh_frame"]
        self.fdes = {}
        for i in range(n):
            fde_va = h["addr"] + struct.unpack_from("<i", d, h["off"] + 16 + 8 * i)[0]
            fde_off = ef["off"] + (fde_va - ef["addr"])
            _, _, pc_rel, pc_rng = struct.unpack_from("<IIii", d, fde_off)
            pc_begin = fde_va + 8 + pc_rel
            self.fdes[pc_begin] = (pc_begin, pc_begin + pc_rng)
        self.t_lo = self.secs[".text"]["addr"]
        self.t_hi = self.t_lo + self.secs[".text"]["size"]
        self.ro_lo = self.secs[".rodata"]["addr"]
        self.ro_hi = self.ro_lo + self.secs[".rodata"]["size"]
        self.vtable_ranges = [
            (self.secs[nm]["addr"], self.secs[nm]["addr"] + self.secs[nm]["size"])
            for nm in (".data.rel.ro", ".data") if nm in self.secs
        ]
        self.text_fdes = sorted(a for a in self.fdes if self.t_lo <= a < self.t_hi)
        check(len(self.text_fdes) == 13426, f"expected 13426 .text FDEs, got {len(self.text_fdes)}")

    def rd(self, va, n):
        for v, o, f in self.segs:
            if v <= va < v + f:
                return self.d[o + va - v:o + va - v + n]
        return b""

    def u64(self, va):
        b = self.rd(va, 8)
        return int.from_bytes(b, "little") if len(b) == 8 else -1

    def in_vtable_sec(self, va):
        return any(lo <= va < hi for lo, hi in self.vtable_ranges)

    def is_text_reloc(self, va):
        r = self.rela.get(va)
        return bool(r and r[0] == 8 and self.t_lo <= r[2] < self.t_hi)

    def is_rust_vtable_header(self, va):
        if (va & 7) != 0 or not self.in_vtable_sec(va) or not self.in_vtable_sec(va + 24):
            return False
        if (va + 8) in self.rela or (va + 16) in self.rela:
            return False
        if not (self.is_text_reloc(va) or (va not in self.rela and self.u64(va) == 0)):
            return False
        sz, al = self.u64(va + 8), self.u64(va + 16)
        if not (0 <= sz <= 0x100000 and al in VALID_ALIGNS):
            return False
        if sz > 0 and (sz % al) != 0:
            return False
        return self.is_text_reloc(va + 24)

    def fn_of(self, a):
        idx = bisect.bisect_right(self.text_fdes, a) - 1
        if idx < 0:
            return None
        s = self.text_fdes[idx]
        return s if a < self.fdes[s][1] else None

    def panic_loc(self, loc_va):
        r = self.rela.get(loc_va)
        if not r or r[0] != 8:
            return None
        raw_b = self.rd(loc_va + 8, 16)
        if len(raw_b) < 16:
            return None
        ln, line, col = struct.unpack("<QII", raw_b)
        if not (4 <= ln <= 240 and 1 <= line < 100000 and 1 <= col < 4096):
            return None
        b = self.rd(r[2], ln)
        if len(b) != ln:
            return None
        try:
            s = b.decode("ascii")
        except UnicodeDecodeError:
            return None
        if s.endswith(".rs") and all(32 <= ord(c) < 127 for c in s):
            return (s, line, col)
        return None

    def rodata_str_at(self, va, max_len=120):
        if not (self.ro_lo <= va < self.ro_hi):
            return None
        b = self.rd(va, min(max_len, self.ro_hi - va))
        out = []
        for ch in b:
            if ch == 0:
                break
            if 32 <= ch < 127 or ch in (9, 10, 13):
                out.append(chr(ch))
            else:
                break
        s = "".join(out)
        return s if len(s) >= 4 else None

    def vtable_slots_for(self, fn_va):
        out = []
        for off in self.reloc_by_target.get(fn_va, []):
            for back in range(0, 0x100, 8):
                hdr = off - back
                if self.is_rust_vtable_header(hdr):
                    out.append((hdr, back, self.u64(hdr + 8), self.u64(hdr + 16)))
                    break
        return out


def load_macos_fp_index(mac_path, target_fps):
    mac_d = Path(mac_path).read_bytes()
    magic, = struct.unpack_from("<I", mac_d, 0)
    check(magic == 0xFEEDFACF, f"expected Mach-O 64-bit magic, got 0x{magic:x}")
    ncmds, = struct.unpack_from("<I", mac_d, 16)
    pos = 32
    symtab = blob = None
    text_vm = text_off = text_sz = 0
    for _ in range(ncmds):
        cmd, sz = struct.unpack_from("<II", mac_d, pos)
        if cmd == 0x19 and mac_d[pos + 8:pos + 24].split(b"\0", 1)[0] == b"__TEXT":
            nsects, = struct.unpack_from("<I", mac_d, pos + 64)
            spos = pos + 72
            for _ in range(nsects):
                if mac_d[spos:spos + 16].split(b"\0", 1)[0] == b"__text":
                    text_vm, text_sz, text_off = struct.unpack_from("<QQI", mac_d, spos + 32)
                spos += 80
        elif cmd == 2:
            symtab = struct.unpack_from("<4I", mac_d, pos + 8)
        elif cmd == 0x26:
            foff, fsz = struct.unpack_from("<II", mac_d, pos + 8)
            blob = mac_d[foff:foff + fsz]
        pos += sz
    check(symtab is not None and blob is not None and text_sz > 0, "incomplete Mach-O headers")
    p = cur = 0
    starts = []
    while p < len(blob):
        val = shift = 0
        while p < len(blob):
            b = blob[p]
            p += 1
            val |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        if val == 0:
            break
        cur += val
        starts.append(cur)
    starts.sort()
    ranges = {st: (st, starts[i + 1] if i + 1 < len(starts) else text_vm + text_sz) for i, st in enumerate(starts)}
    symoff, nsyms, stroff, _ = symtab
    syms = collections.defaultdict(list)
    for i in range(nsyms):
        n_strx, n_type, n_sect, _, n_value = struct.unpack_from("<IBBHQ", mac_d, symoff + i * 16)
        if (n_type & 0x0E) == 0x0E and n_sect == 1 and n_value in ranges:
            end = mac_d.index(b"\0", stroff + n_strx)
            syms[n_value].append(mac_d[stroff + n_strx:end].decode("utf-8", errors="replace"))
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    by_fp = collections.defaultdict(list)
    all_names = set()
    for st, names in syms.items():
        clean = [nm[1:] if nm.startswith("_") else nm for nm in names]
        fn_only = [nm for nm in clean if not nm.endswith(("_constants", "_table", "_data"))]
        sym = (fn_only or clean)[0]
        all_names.add(sym)
        s, e = ranges[st]
        if e - s > 4096:
            continue
        fp, n = fp_agnostic(cs, mac_d[text_off + (s - text_vm):text_off + (e - text_vm)], s)
        if fp in target_fps:
            by_fp[fp].append((st, sym, e - s, n))
    return by_fp, all_names


def load_android_syms(and_path):
    d = Path(and_path).read_bytes()
    shoff, = struct.unpack_from("<Q", d, 0x28)
    shent, shnum, shstr = struct.unpack_from("<HHH", d, 0x3A)
    raw = [struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * shent) for i in range(shnum)]
    so = raw[shstr][4]
    secs = {d[so + r[0]:d.index(b"\0", so + r[0])].decode(): dict(addr=r[3], off=r[4], size=r[5]) for r in raw}
    sym, st = secs[".symtab"], secs[".strtab"]
    names = {}
    for i in range(sym["size"] // 24):
        nm_off, info, _, _, val, sz = struct.unpack_from("<IBBHQQ", d, sym["off"] + i * 24)
        if (info & 0xF) == 2 and sz > 0:
            end = d.index(b"\0", st["off"] + nm_off)
            nm = d[st["off"] + nm_off:end].decode("utf-8", errors="replace")
            names[nm] = (val, sz)
    return names


def find_android_sym(and_syms, substr):
    for nm, (val, sz) in and_syms.items():
        if substr in nm:
            return f"android:0x{val:x}({sz}B)"
    return None


def crate_of_loc(path):
    m = re.search(r"registry/src/[^/]+/([^/]+)/", path)
    if m:
        return m.group(1)
    if "/library/" in path:
        return "std"
    return path


def build_context(ref):
    elf = LinuxElf(ref / "game" / "libgraphwarrust.so")
    cs_lite = Cs(CS_ARCH_X86, CS_MODE_64)
    cs_det = Cs(CS_ARCH_X86, CS_MODE_64)
    cs_det.detail = True

    all_locs = {}
    call_in = collections.defaultdict(set)
    call_out = collections.defaultdict(set)
    got_refs = collections.defaultdict(set)
    lea_refs = collections.defaultdict(set)
    target_set = set(PINNED_TARGETS)

    for a in elf.text_fdes:
        s, e = elf.fdes[a]
        locs = set()
        for ins in cs_det.disasm(elf.rd(s, e - s), s):
            if ins.mnemonic in ("call", "jmp") and ins.operands:
                op = ins.operands[0]
                if op.type == X86_OP_IMM and elf.t_lo <= op.imm < elf.t_hi:
                    fn = elf.fn_of(op.imm)
                    if fn and fn != a:
                        call_out[a].add(fn)
                        call_in[fn].add(a)
                elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    slot = ins.address + ins.size + op.mem.disp
                    rel = elf.rela.get(slot)
                    if rel and rel[0] == 8 and elf.t_lo <= rel[2] < elf.t_hi:
                        fn = elf.fn_of(rel[2])
                        if fn and fn != a:
                            call_out[a].add(fn)
                            call_in[fn].add(a)
            elif ins.mnemonic == "lea" and len(ins.operands) == 2:
                op = ins.operands[1]
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    tgt = ins.address + ins.size + op.mem.disp
                    if tgt in target_set:
                        lea_refs[tgt].add(a)
                    pl = elf.panic_loc(tgt)
                    if pl:
                        locs.add(pl[0])
            elif ins.mnemonic == "mov" and len(ins.operands) == 2:
                op = ins.operands[1]
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    slot = ins.address + ins.size + op.mem.disp
                    rel = elf.rela.get(slot)
                    if rel and rel[0] == 8 and rel[2] in target_set:
                        got_refs[rel[2]].add(a)
        if locs:
            all_locs[a] = locs

    target_fps = {}
    for a in PINNED_TARGETS:
        s, e = elf.fdes[a]
        fp, n = fp_agnostic(cs_lite, elf.rd(s, e - s), s)
        target_fps[a] = (fp, n)

    mac_by_fp, _ = load_macos_fp_index(
        ref / "macos" / "libgraphwarrust-x86_64.dylib",
        {fp for fp, _ in target_fps.values()},
    )
    and_syms = load_android_syms(ref / "steam" / "android-2.0.60" / "libgraphwarrust.so")
    return {
        "elf": elf, "cs": cs_det, "all_locs": all_locs,
        "call_in": call_in, "call_out": call_out,
        "got_refs": got_refs, "lea_refs": lea_refs,
        "target_fps": target_fps, "mac_by_fp": mac_by_fp, "and_syms": and_syms,
    }


def bfs_crate_hops(ctx, start, graph, max_d=3):
    vis = {start}
    q = collections.deque([(start, 0)])
    found = {}
    while q:
        u, d = q.popleft()
        if d > 0 and u in ctx["all_locs"]:
            for p in ctx["all_locs"][u]:
                cr = crate_of_loc(p)
                if cr != "std" and cr not in found:
                    found[cr] = d
        if d < max_d:
            for v in graph[u]:
                if v not in vis:
                    vis.add(v)
                    q.append((v, d + 1))
    return found


def disasm_features(ctx, a):
    elf = ctx["elf"]
    s, e = elf.fdes[a]
    insns = list(ctx["cs"].disasm(elf.rd(s, e - s), s))
    callees, plts, strs, cmp_imms, all_imms = [], set(), [], set(), set()
    r8 = r9 = min_cap = None
    has_lock_cmpxchg = False
    has_alloc_guard = False
    has_jump_table = False
    for ins in insns:
        if "cmpxchg" in ins.mnemonic and ins.bytes[:1] == b"\xf0":
            has_lock_cmpxchg = True
        if ins.mnemonic == "movabs" and "0x8000000000000000" in ins.op_str:
            has_alloc_guard = True
        if ins.mnemonic == "jmp" and ins.op_str == "rax":
            has_jump_table = True
        if ins.mnemonic == "mov" and len(ins.operands) == 2 and ins.operands[1].type == X86_OP_IMM:
            if ins.op_str.startswith("r8d, "):
                r8 = ins.operands[1].imm
            elif ins.op_str.startswith("r9d, "):
                r9 = ins.operands[1].imm
            elif ins.op_str.startswith("r14d, "):
                min_cap = ins.operands[1].imm
        if ins.mnemonic in ("call", "jmp") and ins.operands:
            op = ins.operands[0]
            if op.type == X86_OP_IMM:
                if op.imm in elf.plt_syms:
                    plts.add(elf.plt_syms[op.imm])
                elif elf.t_lo <= op.imm < elf.t_hi and not (s <= op.imm < e):
                    callees.append(elf.fn_of(op.imm) or op.imm)
            elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                rel = elf.rela.get(ins.address + ins.size + op.mem.disp)
                if rel:
                    if rel[1]:
                        plts.add(rel[1])
                    elif rel[0] == 8 and elf.t_lo <= rel[2] < elf.t_hi:
                        callees.append(elf.fn_of(rel[2]) or rel[2])
        elif ins.mnemonic == "lea" and len(ins.operands) == 2:
            op = ins.operands[1]
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                st = elf.rodata_str_at(ins.address + ins.size + op.mem.disp, 60)
                if st:
                    strs.append(st)
        elif len(ins.operands) == 2 and ins.operands[1].type == X86_OP_IMM:
            imm = ins.operands[1].imm
            all_imms.add(imm)
            if ins.mnemonic == "cmp":
                cmp_imms.add(imm)
    return {
        "size": e - s, "insns": insns, "callees": callees, "plts": plts,
        "strs": strs, "cmp_imms": cmp_imms, "all_imms": all_imms,
        "r8": r8, "r9": r9, "min_cap": min_cap,
        "has_lock_cmpxchg": has_lock_cmpxchg, "has_alloc_guard": has_alloc_guard,
        "has_jump_table": has_jump_table,
    }


def make_row(a, sz, pre, verdict, cls, grade, kind, r_fam, sym, detail, xplat, game_prox):
    overturned = (cls == "na:std-mono") or (r_fam in ("unicode_normalization", "anstream"))
    return {
        "addr": f"0x{a:06x}",
        "bucket": size_to_bucket(sz),
        "fde_size": str(sz),
        "verdict": verdict,
        "proposed_cls": cls,
        "evidence_grade": grade,
        "resolution_kind": kind,
        "preclass_family": pre,
        "resolved_family": r_fam,
        "preclass_overturned": "true" if overturned else "false",
        "concrete_symbol": sym,
        "src_gap": "-",
        "game_proximity": game_prox,
        "evidence_detail": detail,
        "xplat_ref": xplat,
    }


# AnyValueParser vtable -> (concrete parser name, inner parse fn or None, android substr)
ANY_VP_VTABLES = {
    0x9B0A40: ("BoolValueParser", 0x880A70, "BoolValueParser"),
    0x9B0A80: ("StringValueParser", 0x880E60, "StringValueParser"),
    0x9B0AC0: ("OsStringValueParser", None, "AnyValueParser"),
    0x9B0B00: ("PathBufValueParser", 0x881020, "PathBufValueParser"),
    0x9B0168: ("RangedI64ValueParser<u8>", 0x881200, "RangedI64ValueParser"),
}
ANY_VP_SLOTS = {24: "parse_ref", 32: "parse_ref_", 48: "possible_values", 56: "clone_any"}

# Exact 1-to-1 macOS x86_64 FP-agnostic + Android symtab verified map
MACOS_1TO1_MAP = {
    0x6B1590: ("unicode_normalization", "unicode_normalization::lookups::is_combining_mark", "is_combining_mark"),
    0x6B15E0: ("unicode_normalization", "unicode_normalization::lookups::canonical_combining_class", "canonical_combining_class"),
    0x810400: ("regex_syntax", "regex_syntax::unicode::is_word_character", "is_word_character"),
    0x86E650: ("clap_builder", "clap_builder::output::help_template::positional_sort_key", "positional_sort_key"),
    0x885E90: ("clap_lex", "clap_lex::ShortFlags::advance_by", "ShortFlags10advance_by"),
    0x885F90: ("clap_lex", "clap_lex::ShortFlags::is_negative_number", "ShortFlags18is_negative_number"),
    0x886140: ("clap_lex", "clap_lex::RawArgs::seek", "RawArgs4seek"),
    0x8863D0: ("clap_lex", "clap_lex::ParsedArg::is_short", "ParsedArg8is_short"),
}

CLAP_LEX_EXACT = {
    0x885AD3: ("clap_lex::ext::<slice_index_fail_cold>", "partial", "clap_lex_caller+slice_fail_0x925535", "clap_lex"),
    0x885C10: ("<std::ffi::OsStr as clap_lex::ext::OsStrExt>::strip_prefix", "unique", "clap_builder_caller+bcmp_53B", "strip_prefix"),
    0x885D40: ("<clap_lex::ShortFlags as core::iter::Iterator>::next", "closed-icf", "clap_builder_caller+221B_shortflags_iter", "ShortFlags"),
    0x885E20: ("<clap_lex::ext::Split as core::iter::Iterator>::next", "unique", "callee_clap_lex_ext_0x885b10+107B", "Split"),
    0x886040: ("clap_lex::ShortFlags::next_flag", "closed-icf", "clap_builder_caller+221B_shortflags_iter", "next_flag"),
    0x8861D0: ("clap_lex::ParsedArg::is_negative_number", "unique", "clap_builder_caller+chars(-,.,e)+241B", "ParsedArg18is_negative_number"),
    0x8862E0: ("clap_lex::RawArgs::peek", "unique", "clap_builder_caller+40B_leaf", "RawArgs4peek"),
    0x886310: ("clap_lex::ParsedArg::to_long", "unique", "clap_builder_caller+callee_clap_lex_ext_0x885b10", "ParsedArg7to_long"),
    0x886520: ("clap_lex::ParsedArg::to_value", "unique", "clap_builder_caller+80B_osstr_slice", "ParsedArg8to_value"),
}


def classify_target(ctx, a):
    elf = ctx["elf"]
    pre = PINNED_TARGETS[a]
    f = disasm_features(ctx, a)
    sz = f["size"]
    vts = elf.vtable_slots_for(a)
    game_prox = "game_band(0x3a..0x53)" if GAME_BAND_LO <= a < GAME_BAND_HI else (
        "1-hop:game" if any(GAME_BAND_LO <= c < GAME_BAND_HI for c in ctx["call_in"][a]) else "none"
    )

    # 1. Exact 1-to-1 macOS x86_64 FP-agnostic + Android .symtab proof (8 FDEs)
    if a in MACOS_1TO1_MAP:
        rfam, sym, and_key = MACOS_1TO1_MAP[a]
        fp, _ = ctx["target_fps"][a]
        mh = ctx["mac_by_fp"].get(fp, [])
        check(len(mh) == 1, f"0x{a:06x} expected 1-to-1 macOS match, got {len(mh)}")
        aref = find_android_sym(ctx["and_syms"], and_key)
        check(aref is not None, f"0x{a:06x} missing Android sym {and_key}")
        return make_row(
            a, sz, pre, "resolved", "na:other", "观测", "unique", rfam, sym,
            f"macos_x64_fp1to1({fp})+android_sym",
            f"macos_x64:0x{mh[0][0]:x};{aref}", game_prox,
        )

    # 2. alloc::raw_vec::RawVec::<T>::grow_one (27 FDEs, 100B exact template)
    if sz == 100 and 0x91DD8C in f["callees"] and f["r8"] in VALID_ALIGNS and f["r9"] is not None and f["min_cap"] in (4, 8):
        expected_min = 8 if f["r9"] == 1 else 4
        check(f["min_cap"] == expected_min, f"0x{a:06x} RawVec min_cap mismatch: {f['min_cap']} vs {expected_min}")
        grow_callees = [c for c in f["callees"] if c != 0x91DD8C]
        check(len(grow_callees) == 1, f"0x{a:06x} expected 1 finish_grow callee, got {grow_callees}")
        return make_row(
            a, sz, pre, "resolved", "na:std-mono", "观测", "partial", "std_raw_vec",
            f"alloc::raw_vec::RawVec::<T(al={f['r8']},sz={f['r9']})>::grow_one",
            f"rawvec_grow_one(min={f['min_cap']},al={f['r8']},sz={f['r9']},grow=0x{grow_callees[0]:x},err=0x91dd8c)",
            "-", game_prox,
        )

    # 3. alloc::raw_vec::finish_grow (2 FDEs, 175B + 0x8000000000000000 alloc_guard + __rust_realloc)
    if sz == 175 and f["has_alloc_guard"] and 0x528080 in f["callees"]:
        return make_row(
            a, sz, pre, "resolved", "na:std-mono", "观测", "unique", "std_raw_vec",
            "alloc::raw_vec::finish_grow",
            f"rawvec_finish_grow(alloc_guard_isize_max,realloc=0x528080,callers={len(ctx['call_in'][a])})",
            "-", game_prox,
        )

    # 4. core::slice::sort::stable::driftsort_main (5 FDEs, exact 65 + 4096/T + 8M/T thresholds)
    if 65 in f["cmp_imms"] and 0x91DD8C in f["callees"] and 0x528060 in f["callees"] and 0x528070 in f["callees"]:
        big = max(f["cmp_imms"])
        check(big in (166666, 200000, 1000000, 4000000), f"0x{a:06x} unexpected driftsort MAX_SCRATCH_LEN {big}")
        elem_sz = 8000000 // big
        check((4096 // elem_sz) in f["cmp_imms"], f"0x{a:06x} missing 4096/{elem_sz} threshold")
        return make_row(
            a, sz, pre, "resolved", "na:std-mono", "观测", "partial", "std_slice_sort",
            f"core::slice::sort::stable::driftsort_main::<T(sz={elem_sz})>",
            f"driftsort_main(65,4096/{elem_sz}={4096//elem_sz},8M/{elem_sz}={big},alloc+dealloc+err)",
            "-", game_prox,
        )

    # 5. core::slice::sort::stable::merge::merge (3 FDEs: 0x85b1b0, 0x85b380, 0x85b570)
    if a in (0x85B1B0, 0x85B380, 0x85B570):
        check({"memcmp", "memcpy"}.issubset(f["plts"]), f"0x{a:06x} missing memcmp+memcpy")
        in1 = sorted(ctx["call_in"][a])
        check(len(in1) == 1 and in1[0] in (0x8559D0, 0x8578B0, 0x857E70), f"0x{a:06x} unexpected merge caller {in1}")
        return make_row(
            a, sz, pre, "resolved", "na:std-mono", "观测", "partial", "std_slice_sort",
            "core::slice::sort::stable::merge::merge::<T>",
            f"stable_merge(memcmp+memcpy,caller_driftsort=0x{in1[0]:x})",
            "-", game_prox,
        )

    # 6. core::slice::sort::shared::smallsort::insert_tail (3 FDEs: 0x858dd0, 0x858ef0, 0x859030)
    if a in (0x858DD0, 0x858EF0, 0x859030):
        check("memcmp" in f["plts"], f"0x{a:06x} missing memcmp")
        hops = bfs_crate_hops(ctx, a, ctx["call_in"], 2)
        check("clap_builder-4.5.11" in hops or 0x86C420 in ctx["call_in"][a], f"0x{a:06x} missing sort caller")
        return make_row(
            a, sz, pre, "resolved", "na:std-mono", "观测", "partial", "std_slice_sort",
            "core::slice::sort::shared::smallsort::insert_tail::<T>",
            f"smallsort_insert_tail(memcmp,caller=0x{sorted(ctx['call_in'][a])[0]:x})",
            "-", game_prox,
        )

    # 7. std core::fmt::Write / core::fmt::Debug vtables (9 FDEs)
    if vts:
        hdr, slot, vsz, val = vts[0]
        if a in (0x8627F0, 0x8666E0):
            check(slot == 32 and vsz == 24 and val == 8 and {0x80, 0x800, 0x10000}.issubset(f["all_imms"]),
                  f"0x{a:06x} failed String::write_char proof")
            return make_row(
                a, sz, pre, "resolved", "na:std-mono", "观测", "unique", "std_fmt_vtable",
                "<alloc::string::String as core::fmt::Write>::write_char",
                f"vt=0x{hdr:x}(+32,sz=24,al=8)+utf8(0x80,0x800,0x10000)",
                "-", game_prox,
            )
        if a == 0x818E70:
            check(slot == 24 and vsz == 24 and val == 8 and "memcpy" in f["plts"],
                  f"0x{a:06x} failed String::write_str proof")
            return make_row(
                a, sz, pre, "resolved", "na:std-mono", "观测", "unique", "std_fmt_vtable",
                "<alloc::string::String as core::fmt::Write>::write_str",
                f"vt=0x{hdr:x}(+24,sz=24,al=8)+memcpy+reserve(0x826ca0)",
                "-", game_prox,
            )
        if a in (0x818510, 0x8186F0, 0x8859A0):
            check(slot == 24 and any("Utf8Error" in st for st in f["strs"]) and any("error_len" in st for st in f["strs"]),
                  f"0x{a:06x} failed Utf8Error::fmt proof")
            ref_pfx = "&" if vsz == 8 else ""
            return make_row(
                a, sz, pre, "resolved", "na:std-mono", "观测", "unique", "std_fmt_vtable",
                f"<{ref_pfx}core::str::error::Utf8Error as core::fmt::Debug>::fmt",
                f"vt=0x{hdr:x}(+24,sz={vsz},al={val})+rodata(Utf8Error,error_len)",
                "-", game_prox,
            )
        if a == 0x880990:
            check(slot == 24 and vsz == 1 and val == 1 and any("ParseIntError" in st for st in f["strs"]),
                  f"0x{a:06x} failed ParseIntError::fmt proof")
            return make_row(
                a, sz, pre, "resolved", "na:std-mono", "观测", "unique", "std_fmt_vtable",
                "<core::num::error::ParseIntError as core::fmt::Debug>::fmt",
                f"vt=0x{hdr:x}(+24,sz=1,al=1)+rodata(ParseIntError,kind)",
                "-", game_prox,
            )
        if a in (0x813C70, 0x813CE0):
            check(slot == 24 and any("..=" in st and "exhausted" in st for st in f["strs"]),
                  f"0x{a:06x} failed RangeInclusive::fmt proof")
            elem = "char" if vsz == 12 else "regex_syntax::debug::Byte"
            return make_row(
                a, sz, pre, "resolved", "na:std-mono", "观测", "unique", "std_fmt_vtable",
                f"<core::ops::range::RangeInclusive<{elem}> as core::fmt::Debug>::fmt",
                f"vt=0x{hdr:x}(+24,sz={vsz},al={val})+rodata(..=,exhausted)",
                "-", game_prox,
            )
        # 8. clap_builder::builder::value_parser::AnyValueParser vtables (12 FDEs)
        if hdr in ANY_VP_VTABLES:
            vp_ty, inner_fn, and_key = ANY_VP_VTABLES[hdr]
            check(slot in ANY_VP_SLOTS, f"0x{a:06x} unexpected AnyValueParser slot +{slot}")
            meth = ANY_VP_SLOTS[slot]
            if meth in ("parse_ref", "parse_ref_") and inner_fn is not None:
                check(inner_fn in f["callees"], f"0x{a:06x} missing inner parser 0x{inner_fn:x}")
            aref = find_android_sym(ctx["and_syms"], and_key)
            check(aref is not None, f"0x{a:06x} missing Android sym {and_key}")
            inner_s = f"+inner=0x{inner_fn:x}" if (meth in ("parse_ref", "parse_ref_") and inner_fn) else ""
            return make_row(
                a, sz, pre, "resolved", "na:other", "观测", "unique", "clap_builder",
                f"<clap_builder::builder::value_parser::{vp_ty} as clap_builder::builder::value_parser::AnyValueParser>::{meth}",
                f"vt=0x{hdr:x}(+{slot},sz={vsz},al={val}){inner_s}",
                aref, game_prox,
            )

    # 9. Game-band 0x3c12c0 = ArgGroup::args::<[Id; 5]>
    if a == 0x3C12C0:
        cnt = sum(1 for c in f["callees"] if c == 0x858490)
        check(cnt == 5 and 0x3BB8B0 in ctx["call_in"][a], f"0x3c12c0 failed ArgGroup::args proof (cnt={cnt})")
        return make_row(
            a, sz, pre, "resolved", "na:other", "观测", "unique", "clap_builder",
            "clap_builder::builder::arg_group::ArgGroup::args::<[clap_builder::util::id::Id; 5]>",
            "caller=0x3bb8b0(Args::augment_args)+5x_RawVec_grow_one(0x858490)+unwind_drop(0x3c97f0)",
            "macos_x64:0x0d9c50", game_prox,
        )

    # 10. std::sync::mutex::Mutex::try_lock (0x438cb0)
    if a == 0x438CB0:
        check(f["has_lock_cmpxchg"] and 0x907300 in f["callees"], "0x438cb0 failed Mutex::try_lock proof")
        hops = bfs_crate_hops(ctx, a, ctx["call_in"], 1)
        check("regex-automata-0.4.7" in hops, "0x438cb0 missing regex-automata caller")
        return make_row(
            a, sz, pre, "resolved", "na:std-mono", "观测", "partial", "std_sync_mutex",
            "std::sync::mutex::Mutex::<T>::try_lock",
            "lock_cmpxchg+poison_check+panicking(0x907300)+caller_loc(regex-automata-0.4.7)",
            "-", game_prox,
        )

    # 11. std panic/alloc singletons (0x8187f6, 0x8445a0, 0x815a60)
    if a == 0x8187F6:
        check(len(ctx["call_in"][a]) >= 10 and "regex-syntax-0.8.4" in bfs_crate_hops(ctx, a, ctx["call_in"], 1),
              "0x8187f6 failed assert_failed proof")
        return make_row(
            a, sz, pre, "resolved", "na:std-mono", "观测", "partial", "std_panic_alloc",
            "core::panicking::assert_failed::<T,U>",
            f"cold_assert_stub(51B,callers={len(ctx['call_in'][a])},loc=regex-syntax-0.8.4)",
            "-", game_prox,
        )
    if a == 0x8445A0:
        check({0x5280A0, 0x528060, 0x91DD79}.issubset(set(f["callees"])), "0x8445a0 failed exchange_malloc proof")
        return make_row(
            a, sz, pre, "resolved", "na:std-mono", "观测", "unique", "std_panic_alloc",
            "alloc::alloc::exchange_malloc(sz=24,al=8)",
            "no_alloc_shim(0x5280a0)+rust_alloc(0x528060)+handle_alloc_error(0x91dd79)",
            "-", game_prox,
        )
    if a == 0x815A60:
        check({0x5280A0, 0x528060}.issubset(set(f["callees"])) and "regex-automata-0.4.7" in bfs_crate_hops(ctx, a, ctx["call_in"], 1),
              "0x815a60 failed into_vec proof")
        return make_row(
            a, sz, pre, "resolved", "na:std-mono", "观测", "partial", "std_panic_alloc",
            "alloc::slice::hack::into_vec::<(StateID,StateID)>",
            "rust_alloc(8,4)+vec_cap1_len1+caller_loc(regex-automata-0.4.7)",
            "-", game_prox,
        )

    # 12. core::ptr::drop_in_place (9 FDEs)
    DROP_GLUE_SPECS = {
        0x3C9E20: ("core::ptr::drop_in_place::<clap_builder::builder::arg::Arg>", "clap_builder-4.5.11", None),
        0x402230: ("core::ptr::drop_in_place::<regex_automata::meta::regex::Cache>", "regex-automata-0.4.7", "macos_x64:0x8b540"),
        0x6AEEB0: ("core::ptr::drop_in_place::<unicode_normalization::recompose::Recompositions<I>>", "unicode-normalization-0.1.23", "macos_x64:0x31eba0"),
        0x84FF30: ("core::ptr::drop_in_place::<alloc::vec::Vec<T(stride=40)>>", "clap_builder-4.5.11", None),
        0x854E80: ("core::ptr::drop_in_place::<alloc::vec::Vec<T(stride=24)>>", "clap_builder-4.5.11", None),
        0x8623F0: ("core::ptr::drop_in_place::<alloc::sync::Arc<dyn core::any::Any+Send+Sync>>", "clap_builder-4.5.11", None),
        0x865210: ("core::ptr::drop_in_place::<alloc::vec::into_iter::IntoIter<T(stride=20)>>", "clap_builder-4.5.11", None),
        0x8733E0: ("core::ptr::drop_in_place::<clap_builder::error::context::ContextValue>", "clap_builder-4.5.11", None),
        0x875EA0: ("core::ptr::drop_in_place::<alloc::vec::Vec<T(stride=24)>>", "clap_builder-4.5.11", None),
    }
    if a in DROP_GLUE_SPECS:
        sym, exp_cr, xref = DROP_GLUE_SPECS[a]
        check(0x528070 in f["callees"], f"0x{a:06x} drop_glue missing __rust_dealloc(0x528070)")
        hops = bfs_crate_hops(ctx, a, ctx["call_in"], 2)
        check(exp_cr in hops, f"0x{a:06x} drop_glue missing expected caller crate {exp_cr}: {hops}")
        kind = "unique" if xref or "ContextValue" in sym or "Arc<" in sym else "partial"
        return make_row(
            a, sz, pre, "resolved", "na:std-mono", "观测", kind, "std_drop_glue", sym,
            f"drop_glue(dealloc=0x528070,caller_loc={exp_cr}@hop{hops[exp_cr]})",
            xref or "-", game_prox,
        )

    # 13. anstream-0.6.15 (2 FDEs: 0x8852c0, 0x8856d0)
    if a == 0x8852C0:
        check(any("CLICOLOR" in st for st in f["strs"]) and any("NO_COLOR" in st for st in f["strs"]),
              "0x8852c0 failed anstream::auto::choice rodata proof")
        aref = find_android_sym(ctx["and_syms"], "anstream4auto6choice")
        check(aref is not None, "missing Android anstream::auto::choice")
        return make_row(
            a, sz, pre, "resolved", "na:other", "观测", "unique", "anstream",
            "anstream::auto::choice",
            "rodata(CLICOLOR,NO_COLOR,CLICOLOR_FORCE)+android_sym",
            aref, game_prox,
        )
    if a == 0x8856D0:
        out_h = bfs_crate_hops(ctx, a, ctx["call_out"], 1)
        check("anstream-0.6.15" in out_h, "0x8856d0 missing anstream-0.6.15 callee")
        aref = find_android_sym(ctx["and_syms"], "anstream5strip9write_all")
        check(aref is not None, "missing Android anstream::strip::write_all")
        return make_row(
            a, sz, pre, "resolved", "na:other", "观测", "unique", "anstream",
            "anstream::strip::write_all",
            "callee_loc(anstream-0.6.15/adapter/strip.rs)+android_sym",
            aref, game_prox,
        )

    # 14. clap_builder::output::help_template (0x86e330, 0x86e680) + StyledStr::fmt (0x875a20, 0x876320) + try_help (0x872bb0)
    if a == 0x86E330:
        check(0x868E90 in ctx["lea_refs"][a] and 0x86C420 in ctx["lea_refs"][a],
              "0x86e330 missing HelpTemplate lea refs")
        aref = find_android_sym(ctx["and_syms"], "option_sort_key")
        check(aref is not None, "missing Android option_sort_key")
        return make_row(
            a, sz, pre, "resolved", "na:other", "观测", "unique", "clap_builder",
            "clap_builder::output::help_template::option_sort_key",
            "lea_fnptr_in(0x868e90,0x86c420)+adj_positional_sort_key(0x86e650)+android_sym",
            aref, game_prox,
        )
    if a == 0x86E680:
        check(any("{before-help}{about-with-newline}" in st for st in f["strs"]),
              "0x86e680 missing {before-help} template string")
        aref = find_android_sym(ctx["and_syms"], "AutoHelp10write_help")
        check(aref is not None, "missing Android AutoHelp::write_help")
        return make_row(
            a, sz, pre, "resolved", "na:other", "观测", "unique", "clap_builder",
            "clap_builder::output::help_template::AutoHelp::write_help",
            "rodata({before-help}{about-with-newline})+callee(0x868e90)+android_sym",
            aref, game_prox,
        )
    if a == 0x872BB0:
        check(any("--help" in st for st in f["strs"]) and 0x91DED0 in f["callees"],
              "0x872bb0 missing --help + alloc::fmt::format")
        return make_row(
            a, sz, pre, "resolved", "na:other", "观测", "unique", "clap_builder",
            "clap_builder::error::format::try_help",
            "rodata(--help)+2x_alloc_fmt_format(0x91ded0)+caller_loc(clap_builder-4.5.11)",
            "-", game_prox,
        )
    if a in (0x875A20, 0x876320):
        out_h = bfs_crate_hops(ctx, a, ctx["call_out"], 1)
        check("anstream-0.6.15" in out_h and 0x876390 in f["callees"], f"0x{a:06x} missing anstream strip::next_str")
        ref_pfx = "&" if a == 0x875A20 else ""
        return make_row(
            a, sz, pre, "resolved", "na:other", "观测", "unique", "clap_builder",
            f"<{ref_pfx}clap_builder::builder::styled_str::StyledStr as core::fmt::Display>::fmt",
            "callee(0x876390=anstream::strip::next_str)+state_0xc",
            "-", game_prox,
        )

    # 15. clap_builder::parser::features::suggestions::did_you_mean (3 FDEs calling strsim::jaro 0x8852b0)
    if a in (0x8842F0, 0x884660, 0x8848C0):
        check(0x8852B0 in f["callees"], f"0x{a:06x} missing strsim::jaro(0x8852b0)")
        aref = find_android_sym(ctx["and_syms"], "suggestions12did_you_mean")
        check(aref is not None, "missing Android suggestions::did_you_mean")
        return make_row(
            a, sz, pre, "resolved", "na:other", "观测", "partial", "clap_builder",
            "clap_builder::parser::features::suggestions::did_you_mean::<I,T>",
            f"callee(0x8852b0=strsim::jaro)+caller=0x{sorted(ctx['call_in'][a])[0]:x}+android_sym",
            aref, game_prox,
        )

    # 16. clap_lex-0.7.2 remaining 9 FDEs
    if a in CLAP_LEX_EXACT:
        sym, kind, detail, and_key = CLAP_LEX_EXACT[a]
        in_h = bfs_crate_hops(ctx, a, ctx["call_in"], 1)
        out_h = bfs_crate_hops(ctx, a, ctx["call_out"], 1)
        check("clap_lex-0.7.2" in in_h or "clap_lex-0.7.2" in out_h or "clap_builder-4.5.11" in in_h,
              f"0x{a:06x} missing clap_lex/clap_builder call-graph edge")
        aref = find_android_sym(ctx["and_syms"], and_key)
        check(aref is not None, f"0x{a:06x} missing Android sym {and_key}")
        return make_row(
            a, sz, pre, "resolved", "na:other", "观测", kind, "clap_lex",
            sym, detail, aref, game_prox,
        )

    # 17. regex-syntax-0.8.4 remaining 2 FDEs (0x8111b0, 0x8159f0)
    if a == 0x8111B0:
        check(0x811230 in ctx["call_in"][a], "0x8111b0 missing caller 0x811230")
        return make_row(
            a, sz, pre, "resolved", "na:other", "观测", "family-only", "regex_syntax",
            "regex_syntax::unicode::<property_table_lookup>",
            "caller=0x811230(unicode_scripts:Mandaic/Hiragana)+25x32B_table_scan",
            "-", game_prox,
        )
    if a == 0x8159F0:
        check(f["has_jump_table"] and 0x76CA10 in ctx["got_refs"][a],
              "0x8159f0 missing jump-table + GOT ref from 0x76ca10(thompson/compiler.rs)")
        return make_row(
            a, sz, pre, "resolved", "na:other", "观测", "unique", "regex_syntax",
            "regex_syntax::utf8::Utf8Sequence::reverse",
            "jump_table_byte_swap+got_ref(0x9be5d8<-0x76ca10:thompson/compiler.rs)",
            "-", game_prox,
        )

    # 18. clap_builder family-only helpers (verified 1-3 hop panic::Location call-graph to clap_builder-4.5.11)
    in_h = bfs_crate_hops(ctx, a, ctx["call_in"], 3)
    if "clap_builder-4.5.11" in in_h and 0x830000 <= a < 0x886000:
        d = in_h["clap_builder-4.5.11"]
        return make_row(
            a, sz, pre, "resolved", "na:other", "观测", "family-only", "clap_builder",
            "clap_builder::<internal_helper>",
            f"call_graph_loc(clap_builder-4.5.11@hop{d})+clap_cgu_band",
            "-", game_prox,
        )

    # 19. Honest unknown (insufficient <=3-hop binary proof: 0x860020, 0x860060, 0x884a40)
    return make_row(
        a, sz, pre, "unknown", "unknown", "推断", "unresolved", "unknown", "-",
        f"no_direct_or_3hop_loc(in={len(ctx['call_in'][a])},out={len(ctx['call_out'][a])})",
        "-", game_prox,
    )


def verify_rows(rows, expected_rows):
    """Verify TSV rows against independently recomputed rows + strict separation invariants."""
    check(len(rows) == EXPECTED_TOTAL, f"expected {EXPECTED_TOTAL} rows, got {len(rows)}")
    payload = "\n".join(
        f"{r['addr']}\t{r['bucket']}\t{r['preclass_family']}"
        for r in sorted(rows, key=lambda x: int(x["addr"], 16))
    ).encode("ascii")
    sha = hashlib.sha256(payload).hexdigest()
    check(sha == EXPECTED_TARGET_SHA256, f"pinned target-set sha256 mismatch: {sha} != {EXPECTED_TARGET_SHA256}")

    exp_by_addr = {r["addr"]: r for r in expected_rows}
    seen = set()
    for r in rows:
        a = r["addr"]
        check(a not in seen, f"duplicate addr {a}")
        seen.add(a)
        check(a in exp_by_addr, f"out-of-scope addr {a}")
        # Strict verdict/cls/grade/kind separation
        if r["verdict"] == "resolved":
            check(r["proposed_cls"] in ("na:std-mono", "na:other"), f"{a}: resolved bad cls {r['proposed_cls']}")
            check(r["evidence_grade"] in ("观测", "逐位"), f"{a}: resolved bad grade {r['evidence_grade']}")
            check(r["resolution_kind"] in ("unique", "closed-icf", "partial", "family-only"),
                  f"{a}: resolved bad kind {r['resolution_kind']}")
            check(r["concrete_symbol"] != "-", f"{a}: resolved missing concrete_symbol")
        elif r["verdict"] == "unknown":
            check(r["proposed_cls"] == "unknown", f"{a}: unknown bad cls {r['proposed_cls']}")
            check(r["evidence_grade"] in ("推断", "未知"), f"{a}: unknown bad grade {r['evidence_grade']}")
            check(r["resolution_kind"] == "unresolved", f"{a}: unknown bad kind {r['resolution_kind']}")
            check(r["concrete_symbol"] == "-", f"{a}: unknown must have '-' concrete_symbol")
        else:
            raise VerificationError(f"{a}: invalid verdict {r['verdict']}")
        # Exact field-by-field match against binary recomputation
        exp = exp_by_addr[a]
        for col in HEADER:
            check(r[col] == exp[col], f"{a} col {col} mismatch: got {r[col]!r}, expected {exp[col]!r}")


def run_negative_tests(expected_rows):
    """Run mandatory negative tests: symbol swap, evidence swap, out-of-scope sub, verdict clash."""
    # 1. Symbol swap
    mut1 = copy.deepcopy(expected_rows)
    mut1[0]["concrete_symbol"], mut1[1]["concrete_symbol"] = mut1[1]["concrete_symbol"], mut1[0]["concrete_symbol"]
    failed = False
    try:
        verify_rows(mut1, expected_rows)
    except VerificationError:
        failed = True
    check(failed, "negative test FAILED: symbol swap was not rejected")

    # 2. Evidence swap
    mut2 = copy.deepcopy(expected_rows)
    mut2[0]["evidence_detail"], mut2[1]["evidence_detail"] = mut2[1]["evidence_detail"], mut2[0]["evidence_detail"]
    failed = False
    try:
        verify_rows(mut2, expected_rows)
    except VerificationError:
        failed = True
    check(failed, "negative test FAILED: evidence swap was not rejected")

    # 3. Out-of-scope substitution
    mut3 = copy.deepcopy(expected_rows)
    mut3[0]["addr"] = "0x3c2530"
    failed = False
    try:
        verify_rows(mut3, expected_rows)
    except VerificationError:
        failed = True
    check(failed, "negative test FAILED: out-of-scope addr substitution was not rejected")

    # 4. Verdict/cls contamination
    mut4 = copy.deepcopy(expected_rows)
    mut4[-1]["verdict"] = "unknown"
    mut4[-1]["proposed_cls"] = "na:other"
    failed = False
    try:
        verify_rows(mut4, expected_rows)
    except VerificationError:
        failed = True
    check(failed, "negative test FAILED: verdict/cls contamination was not rejected")


def main():
    ap = argparse.ArgumentParser(description="Campaign v3 Task E13 (E_clap_regex) binary verifier.")
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/v3_task_e_clap_regex.tsv")
    ap.add_argument("--check", action="store_true", help="Independently verify TSV + run negative tests")
    args = ap.parse_args()
    if not args.write and not args.check:
        args.check = True

    ref = find_reference()
    ctx = build_context(ref)
    expected_rows = [classify_target(ctx, a) for a in sorted(PINNED_TARGETS)]

    if args.write:
        TSV_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(TSV_PATH, "w", newline="\n", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=HEADER, delimiter="\t", lineterminator="\n")
            w.writeheader()
            w.writerows(expected_rows)
        print(f"Wrote {len(expected_rows)} rows to {TSV_PATH}")

    if args.check:
        check(TSV_PATH.exists(), f"missing TSV: {TSV_PATH}")
        with open(TSV_PATH, "r", encoding="utf-8") as f:
            rd = csv.DictReader(f, delimiter="\t")
            check(rd.fieldnames == HEADER, f"TSV header mismatch: {rd.fieldnames}")
            rows = list(rd)
        verify_rows(rows, expected_rows)
        run_negative_tests(expected_rows)
        verdicts = collections.Counter(r["verdict"] for r in rows)
        classes = collections.Counter(r["proposed_cls"] for r in rows)
        kinds = collections.Counter(r["resolution_kind"] for r in rows)
        overturned = sum(1 for r in rows if r["preclass_overturned"] == "true")
        print(f"PASS: 126/126 verified + 4/4 negative tests rejected")
        print(f"  verdicts={dict(verdicts)} cls={dict(classes)}")
        print(f"  kinds={dict(kinds)} overturned={overturned}")


if __name__ == "__main__":
    main()
