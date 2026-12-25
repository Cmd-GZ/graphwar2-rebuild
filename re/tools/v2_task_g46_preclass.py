#!/usr/bin/env python3
"""v2_task_g46_preclass.py -- Reproducible binary-driven pre-classification & audit of 684 G4-G6 FDEs.

Independently analyzes the 684 larger unknown FDEs (G4: 257..512 B = 353, G5: 513..1024 B = 180,
G6: >1024 B = 151) directly from original read-only binaries under `.reference/`:
  - Linux x86_64 ELF: .reference/game/libgraphwarrust.so
  - macOS x86_64 Mach-O: .reference/macos/libgraphwarrust-x86_64.dylib

Strict separation:
  - verdict=resolved (proposed_cls in {na:other, na:std-mono}, evidence_grade=观测):
    ONLY when independently proven from original binaries (bijective 1-to-1 normalized
    mnemonic+operand match against macOS x86_64 function symbols, exact dyn core::fmt::Write
    vtable + UTF-8 0x80/0x800/0x10000 thresholds for String::write_char, or
    std::thread::Builder::spawn_unchecked_ FnOnce vtable proof).
  - verdict=preclass (proposed_cls=unknown, evidence_grade in {推断, 未知}):
    Binary-driven subsystem clustering, evidence strength ranking, and game proximity audit
    against the pinned 553-entry Set G under strict .data.rel.ro/.data Rust vtable boundaries.

Zero circular reads of global_triage.tsv, zero .agent-work dependency in --check, python -O safe.
Usage:
  python3 re/tools/v2_task_g46_preclass.py --check
  python3 re/tools/v2_task_g46_preclass.py --write [--manifest PATH]
"""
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
import subprocess
import zlib
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

ROOT = Path(__file__).resolve().parents[2]
TSV_PATH = ROOT / "re" / "fixtures" / "v2_task_g46_preclass.tsv"
HEADER = [
    "addr", "bucket", "fde_size", "verdict", "proposed_cls", "evidence_grade",
    "preclass_family", "evidence_strength", "game_proximity", "concrete_symbol",
    "call_in", "call_out", "vtable_owners", "evidence_detail", "next_evidence_needed",
]
EXPECTED_TOTAL = 684
EXPECTED_BUCKETS = {"G4": 353, "G5": 180, "G6": 151}
EXPECTED_LIN_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
EXPECTED_TARGET_SET_SHA256 = "4c2fa3dabaa47bb1c7b1d109c2f0fd49afe01956a690805759e4d91dd6c6a70f"
VALID_ALIGNS = frozenset((1, 2, 4, 8, 16, 32, 64))

# Frozen 553-entry Set G (from baseline HEAD fd0130d3); every entry is verified as a .text FDE start.
G_SET_ZLIB_B64 = (
    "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"
    "dWro2VX1u7HTv4O8ff1/QMarpL9"
)

RIP_DISP_RE = re.compile(r"\[rip\s*[+-]\s*0x[0-9a-f]+\]")
BRANCH_MNS = frozenset((
    "call", "jmp", "je", "jne", "ja", "jae", "jb", "jbe", "jg", "jge", "jl", "jle",
    "jo", "jno", "js", "jns", "jp", "jnp", "jcxz", "jecxz", "jrcxz", "loop", "loope", "loopne",
))
HEX_IMM_RE = re.compile(r"^0x[0-9a-f]+$")


class VerificationError(RuntimeError):
    """Raised when any verification invariant fails (never uses assert)."""


def check(cond, msg):
    if not cond:
        raise VerificationError(msg)


def decode_pinned_g_set():
    raw = zlib.decompress(base64.b64decode(G_SET_ZLIB_B64)).decode("ascii")
    out = {int(tok, 16) for tok in raw.split(",") if tok}
    check(len(out) == 553, f"decoded Set G count mismatch: {len(out)}")
    return out


def target_set_sha256(rows):
    pairs = sorted((int(r["addr"], 16), r["bucket"]) for r in rows)
    payload = "\n".join(f"0x{a:06x}\t{b}" for a, b in pairs).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def norm_insn_fingerprint(cs_lite, code, addr):
    """Normalize x86_64 instructions keeping mnemonic + non-RIP/non-branch operands."""
    parts = []
    for _, _, mn, op_str in cs_lite.disasm_lite(code, addr):
        if mn in ("endbr64", "nop", "int3"):
            continue
        if mn in BRANCH_MNS and HEX_IMM_RE.match(op_str):
            norm_op = "IMM_TGT"
        else:
            norm_op = RIP_DISP_RE.sub("[rip+DISP]", op_str)
        parts.append(f"{mn} {norm_op}".rstrip())
    return hashlib.sha1("\n".join(parts).encode("ascii")).hexdigest()[:16], len(parts)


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
        pc_rel = self.rela.get(0x9BAC98)
        check(pc_rel is not None and pc_rel[0] == 8 and pc_rel[2] == 0x3C2530,
              f"positive control GOT slot 0x9bac98 failed: {pc_rel}")

        self.plt_syms = {}
        if ".plt" in self.secs and ".rela.plt" in self.secs:
            plt = self.secs[".plt"]
            md_tmp = Cs(CS_ARCH_X86, CS_MODE_64)
            md_tmp.detail = True
            for ins in md_tmp.disasm(self.rd(plt["addr"], plt["size"]), plt["addr"]):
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
        self.text = self.secs[".text"]
        self.rodata = self.secs[".rodata"]
        self.t_lo = self.text["addr"]
        self.t_hi = self.t_lo + self.text["size"]
        self.ro_lo = self.rodata["addr"]
        self.ro_hi = self.ro_lo + self.rodata["size"]
        self.vtable_ranges = [
            (self.secs[nm]["addr"], self.secs[nm]["addr"] + self.secs[nm]["size"])
            for nm in (".data.rel.ro", ".data") if nm in self.secs
        ]
        self.text_fdes = sorted(a for a in self.fdes if self.t_lo <= a < self.t_hi)
        check(len(self.text_fdes) == 13426, f"expected 13426 .text FDEs, got {len(self.text_fdes)}")
        self.fde_idx = {a: i for i, a in enumerate(self.text_fdes)}

    def in_vtable_sec(self, va):
        return any(lo <= va < hi for lo, hi in self.vtable_ranges)

    def rd(self, va, n):
        for v, o, f in self.segs:
            if v <= va < v + f:
                return self.d[o + va - v:o + va - v + n]
        return b""

    def u64(self, va):
        b = self.rd(va, 8)
        return int.from_bytes(b, "little") if len(b) == 8 else -1

    def is_text_reloc(self, va):
        r = self.rela.get(va)
        return bool(r and r[0] == 8 and self.t_lo <= r[2] < self.t_hi)

    def is_rust_vtable_header(self, va):
        """Check Rust vtable header (drop_or_0, size, align, method0) strictly inside .data.rel.ro/.data."""
        if (va & 7) != 0 or not self.in_vtable_sec(va) or not self.in_vtable_sec(va + 24):
            return False
        if (va + 8) in self.rela or (va + 16) in self.rela:
            return False
        drop_ok = self.is_text_reloc(va) or (va not in self.rela and self.u64(va) == 0)
        if not drop_ok:
            return False
        sz = self.u64(va + 8)
        al = self.u64(va + 16)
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

    def rodata_cstr(self, va, max_len=120):
        if not (self.ro_lo <= va < self.ro_hi):
            return None
        b = self.rd(va, min(max_len, self.ro_hi - va))
        out = []
        for ch in b:
            if ch == 0:
                break
            if 32 <= ch < 127:
                out.append(chr(ch))
            else:
                break
        s = "".join(out)
        return s if len(s) >= 5 else None


def select_macos_fn_symbol(names):
    """Select executable function symbol at a Mach-O address, filtering non-function data labels."""
    clean = [nm[1:] if nm.startswith("_") else nm for nm in names]
    fn_only = [nm for nm in clean if not nm.endswith(("_constants", "_table", "_data"))]
    cands = fn_only if fn_only else clean
    check(len(cands) == 1, f"ambiguous macOS function aliases: {names}")
    return cands[0]


def load_macos_x86_fingerprints(mac_path, target_fps):
    """Index macOS x86_64 named functions whose normalized (mnem, non-RIP-op) hash hits target_fps."""
    mac_d = Path(mac_path).read_bytes()
    magic, = struct.unpack_from("<I", mac_d, 0)
    check(magic == 0xFEEDFACF, f"expected Mach-O 64-bit magic, got 0x{magic:x}")
    ncmds, = struct.unpack_from("<I", mac_d, 16)
    pos = 32
    symtab = fn_starts_blob = None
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
            fn_starts_blob = mac_d[foff:foff + fsz]
        pos += sz
    check(symtab is not None and fn_starts_blob is not None and text_sz > 0, "incomplete Mach-O headers")

    mac_starts = []
    p = cur = 0
    while p < len(fn_starts_blob):
        val = shift = 0
        while p < len(fn_starts_blob):
            b = fn_starts_blob[p]
            p += 1
            val |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        if val == 0:
            break
        cur += val
        mac_starts.append(cur)
    mac_starts.sort()
    mac_ranges = {
        st: (st, mac_starts[i + 1] if i + 1 < len(mac_starts) else text_vm + text_sz)
        for i, st in enumerate(mac_starts)
    }
    symoff, nsyms, stroff, _ = symtab
    mac_syms = collections.defaultdict(list)
    for i in range(nsyms):
        n_strx, n_type, n_sect, _, n_value = struct.unpack_from("<IBBHQ", mac_d, symoff + i * 16)
        if (n_type & 0x0E) == 0x0E and n_sect == 1 and n_value in mac_ranges:
            end = mac_d.index(b"\0", stroff + n_strx)
            mac_syms[n_value].append(mac_d[stroff + n_strx:end].decode("utf-8", errors="replace"))

    cs_lite = Cs(CS_ARCH_X86, CS_MODE_64)
    cs_lite.detail = False
    by_fp = collections.defaultdict(list)
    for st, names in mac_syms.items():
        s, e = mac_ranges[st]
        if e - s < 220:
            continue
        code = mac_d[text_off + (s - text_vm):text_off + (e - text_vm)]
        fp, n_ins = norm_insn_fingerprint(cs_lite, code, s)
        if fp in target_fps:
            sym = select_macos_fn_symbol(names)
            by_fp[fp].append((st, sym, n_ins))
    return by_fp


def norm_crate(path):
    if path.startswith("src/"):
        return "game:" + path
    m_c = re.search(r"cargo/registry/src/[^/]+/([^/]+)/", path)
    if m_c:
        return m_c.group(1)
    m_c = re.search(r"/rust/deps/([^/]+)/", path)
    if m_c:
        return m_c.group(1)
    m_c = re.search(r"/rustc/[0-9a-f]+/library/([^/]+)/", path)
    if m_c:
        return "std:" + m_c.group(1)
    if "godot-" in path or "gdext" in path:
        return "gdext"
    if "minimp4" in path:
        return "minimp4"
    return path


def crate_to_family(cr):
    if cr.startswith("game:"):
        return "game_crate"
    if cr == "gdext":
        return "gdext_glue"
    if cr.startswith("hashbrown"):
        return "hashbrown"
    if cr.startswith(("serde_json", "serde-")):
        return "serde_json"
    if cr.startswith("chrono"):
        return "chrono_fmt"
    if cr.startswith("hound"):
        return "hound_wav"
    if cr.startswith("openh264"):
        return "openh264_cpp"
    if cr.startswith(("minimp4", "flate2", "miniz_oxide")):
        return "minimp4_flate2"
    if cr.startswith(("reqwest", "hyper", "http", "url", "bytes", "tiny_http",
                      "chunked_transfer", "httpdate", "h2", "tokio-rustls", "rustls")):
        return "http_net_tls"
    if cr.startswith(("tokio", "futures-channel")):
        return "tokio_async"
    if cr.startswith("neli"):
        return "neli_netlink"
    if cr.startswith("clap"):
        return "clap_builder"
    if cr.startswith("regex"):
        return "regex_crate"
    if cr.startswith(("anstream", "anstyle")):
        return "anstyle_anstream"
    if cr.startswith("once_cell"):
        return "once_cell"
    if cr.startswith("std:"):
        return "std_mono"
    return "other_crate"


NEXT_EVIDENCE = {
    "openh264_cpp": "match_openh264_cpp_symbols_via_vtable_and_rodata",
    "libsupcpp_demangle_rt": "match_libsupcpp_demangle_symbols_via_gcc_static_lib",
    "ring_crypto": "match_ring_c_functions_via_macos_cfg_and_rodata",
    "hashbrown": "match_hashbrown_rawtable_monos_via_caller_type_layout",
    "http_net_tls": "match_http_reqwest_hyper_symbols_via_macos_v0_and_cfg",
    "std_mono": "match_std_core_alloc_monos_via_macos_v0_and_callers",
    "clap_builder": "match_clap_builder_symbols_via_macos_v0_and_rodata",
    "gdext_glue": "match_gdext_ffi_guard_symbols_via_macos_v0_and_vtables",
    "minimp4_flate2": "match_minimp4_flate2_symbols_via_macos_v0_and_callers",
    "regex_crate": "match_regex_automata_syntax_symbols_via_macos_v0",
    "hound_wav": "match_hound_wav_reader_symbols_via_macos_v0_and_rodata",
    "serde_json": "match_serde_json_symbols_via_macos_v0_and_callers",
    "tokio_async": "match_tokio_futures_symbols_via_macos_v0_and_vtables",
    "neli_netlink": "match_neli_netlink_symbols_via_android_or_rodata",
    "chrono_fmt": "match_chrono_formatting_symbol_via_macos_v0_caller_0x3cd650",
    "anstyle_anstream": "match_anstyle_anstream_symbols_via_macos_v0",
    "once_cell": "match_once_cell_symbol_via_macos_v0",
    "unattributed": "manual_disasm_and_cross_platform_cfg_audit",
}


def bucket_for_size(sz):
    if 257 <= sz <= 512:
        return "G4"
    if 513 <= sz <= 1024:
        return "G5"
    if sz > 1024:
        return "G6"
    raise VerificationError(f"size {sz} outside G4..G6 (>256 B)")


def analyze_all(elf, mac_path, targets):
    """Run full independent binary analysis over all 13,426 FDEs and classify targets."""
    G_set = decode_pinned_g_set()
    for g in G_set:
        check(g in elf.fdes and elf.t_lo <= g < elf.t_hi, f"pinned Set G entry 0x{g:x} not a .text FDE")

    target_set = set(targets)
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    cs_lite = Cs(CS_ARCH_X86, CS_MODE_64)
    cs_lite.detail = False

    call_out = collections.defaultdict(set)
    call_in = collections.defaultdict(set)
    lea_out = collections.defaultdict(set)
    lea_in = collections.defaultdict(set)
    plt_out = collections.defaultdict(set)
    panic_crates = collections.defaultdict(set)
    data_refs = collections.defaultdict(set)
    ro_strs = collections.defaultdict(list)
    has_hashbrown_sse = set()
    mnem_fps = {}

    for fde in elf.text_fdes:
        s, e = elf.fdes[fde]
        code = elf.rd(s, e - s)
        if not code:
            continue
        is_t = fde in target_set
        saw_pmovmskb = saw_movdqa = saw_not = False
        for ins in md.disasm(code, s):
            mn = ins.mnemonic
            if is_t:
                if mn == "pmovmskb":
                    saw_pmovmskb = True
                elif mn == "movdqa":
                    saw_movdqa = True
                elif mn == "not":
                    saw_not = True
            if not ins.operands:
                continue
            op0 = ins.operands[0]
            if mn in ("call", "jmp"):
                if op0.type == X86_OP_IMM:
                    dst = op0.imm
                    if elf.t_lo <= dst < elf.t_hi:
                        df = elf.fn_of(dst)
                        if df and df != fde:
                            call_out[fde].add(df)
                            call_in[df].add(fde)
                    elif dst in elf.plt_syms:
                        plt_out[fde].add(elf.plt_syms[dst])
                elif op0.type == X86_OP_MEM and op0.mem.base == X86_REG_RIP:
                    slot = ins.address + ins.size + op0.mem.disp
                    r = elf.rela.get(slot)
                    if r:
                        if r[0] == 8 and elf.t_lo <= r[2] < elf.t_hi:
                            df = elf.fn_of(r[2])
                            if df and df != fde:
                                call_out[fde].add(df)
                                call_in[df].add(fde)
                        elif r[1]:
                            plt_out[fde].add(r[1])
            else:
                for op in ins.operands:
                    if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                        va = ins.address + ins.size + op.mem.disp
                        if elf.t_lo <= va < elf.t_hi:
                            df = elf.fn_of(va)
                            if df and df != fde:
                                lea_out[fde].add(df)
                                lea_in[df].add(fde)
                        else:
                            loc = elf.panic_loc(va)
                            if loc:
                                panic_crates[fde].add(norm_crate(loc[0]))
                            r = elf.rela.get(va)
                            if r and r[0] == 8 and elf.t_lo <= r[2] < elf.t_hi:
                                df = elf.fn_of(r[2])
                                if df and df != fde:
                                    lea_out[fde].add(df)
                                    lea_in[df].add(fde)
                            data_refs[fde].add(va)
                            if elf.ro_lo <= va < elf.ro_hi:
                                sp = elf.rodata_cstr(va)
                                if sp and (is_t or "RUST_MIN_STACK" in sp or "broker_address" in sp):
                                    ro_strs[fde].append(sp)
        if is_t:
            mnem_fps[fde] = norm_insn_fingerprint(cs_lite, code, s)
            if saw_pmovmskb and saw_movdqa and saw_not:
                has_hashbrown_sse.add(fde)

    # Strict .data.rel.ro/.data vtable ownership (NEVER walk inside .got; stop at +0x00 vtable headers)
    va_to_ref = collections.defaultdict(set)
    for fde, vas in data_refs.items():
        for va in vas:
            va_to_ref[va].add(fde)

    vtable_owners = collections.defaultdict(set)
    for t in targets:
        for slot in elf.reloc_by_target.get(t, []):
            if not elf.in_vtable_sec(slot):
                continue
            if elf.is_rust_vtable_header(slot) or slot in va_to_ref:
                vtable_owners[t].update(va_to_ref.get(slot, ()))
                continue
            # Walk back across contiguous .text method pointers to a valid Rust vtable header
            for off in range(24, 0x200, 8):
                base = slot - off
                if not elf.in_vtable_sec(base):
                    break
                # Every method entry between base+24 and slot must be a .text reloc
                if off > 24 and not elf.is_text_reloc(base + 24):
                    break
                if elf.is_rust_vtable_header(base):
                    vtable_owners[t].update(va_to_ref.get(base, ()))
                    break

    # Directed proximity from/to pinned Set G (553) via calls + lea + strict vtable ownership
    dir_out = collections.defaultdict(set)
    dir_in = collections.defaultdict(set)
    for u, vs in call_out.items():
        dir_out[u].update(vs)
        for v in vs:
            dir_in[v].add(u)
    for u, vs in lea_out.items():
        dir_out[u].update(vs)
        for v in vs:
            dir_in[v].add(u)
    for t, owners in vtable_owners.items():
        for o in owners:
            dir_out[o].add(t)
            dir_in[t].add(o)

    def bfs_dist(seeds, adj, max_d=3):
        dist = {g: 0 for g in seeds}
        q = collections.deque(seeds)
        while q:
            u = q.popleft()
            d_u = dist[u]
            if d_u >= max_d:
                continue
            for v in adj[u]:
                if v not in dist:
                    dist[v] = d_u + 1
                    q.append(v)
        return dist

    dist_from_G = bfs_dist(G_set, dir_out, 3)
    dist_to_G = bfs_dist(G_set, dir_in, 3)

    # Cross-platform macOS x86_64 bijective 1-to-1 normalized (mnem, non-RIP-op) matches
    lin_fp_counts = collections.Counter(fp for fp, _ in mnem_fps.values())
    mac_by_fp = load_macos_x86_fingerprints(mac_path, set(lin_fp_counts))

    rows = []
    for t in sorted(targets):
        s, e = elf.fdes[t]
        sz = e - s
        bucket = bucket_for_size(sz)
        fp, n_ins = mnem_fps[t]
        dfg = dist_from_G.get(t, -1)
        dtg = dist_to_G.get(t, -1)
        if dfg == 1:
            gprox = "1-hop:vtable" if (vtable_owners[t] & G_set) else "1-hop:call_lea"
        elif dfg == 2 and dtg == 2:
            gprox = "2-hop:bidir"
        elif dfg == 2:
            gprox = "2-hop:from_G"
        elif dtg == 2:
            gprox = "2-hop:to_G"
        elif dfg == 3:
            gprox = "3-hop:from_G"
        elif dtg == 3:
            gprox = "3-hop:to_G"
        else:
            gprox = "none"

        verdict = "preclass"
        proposed_cls = "unknown"
        evidence_grade = "推断"
        concrete_symbol = "-"
        ev_strength = "none"
        fam = "unattributed"
        ev_detail = ""

        # Proof 1: Exact 270B <alloc::string::String as core::fmt::Write>::write_char
        is_write_char = False
        vt_slots = [sl for sl in elf.reloc_by_target.get(t, []) if elf.in_vtable_sec(sl)]
        if sz == 270 and len(vt_slots) == 1:
            sl = vt_slots[0]
            sz_q = elf.u64(sl - 24)
            al_q = elf.u64(sl - 16)
            head = elf.rd(s, 64)
            if (sz_q == 24 and al_q == 8 and
                    b"\x81\xfe\x80\x00\x00\x00" in head and
                    b"\x81\xfe\x00\x08\x00\x00" in head and
                    b"\x81\xfe\x00\x00\x01\x00" in head):
                is_write_char = True
                verdict = "resolved"
                proposed_cls = "na:std-mono"
                evidence_grade = "观测"
                fam = "std_fmt_write_char"
                ev_strength = "high"
                concrete_symbol = "<alloc::string::String as core::fmt::Write>::write_char"
                ev_detail = f"vtable_slot=0x{sl:x}(+32,sz=24,al=8) utf8_cmp=0x80/0x800/0x10000 fde_270B"

        # Proof 2: Bijective 1-to-1 macOS x86_64 normalized (mnem, non-RIP-op) match
        if not is_write_char and lin_fp_counts[fp] == 1 and len(mac_by_fp.get(fp, [])) == 1:
            mac_va, mac_sym, _ = mac_by_fp[fp][0]
            verdict = "resolved"
            proposed_cls = "na:other"
            evidence_grade = "观测"
            fam = "ring_crypto_asm"
            ev_strength = "high"
            concrete_symbol = mac_sym
            ev_detail = f"macos_x86_64=0x{mac_va:x} norm_insn_sha1={fp} ins={n_ins} bijective_1to1"

        # Proof 3: std::thread::Builder::spawn_unchecked_::{{closure}} (FnOnce vtable + RUST_MIN_STACK owner)
        if verdict == "preclass" and len(vt_slots) == 1 and len(vtable_owners[t]) == 1:
            owner = next(iter(vtable_owners[t]))
            owner_ro = " ".join(ro_strs[owner])
            sl = vt_slots[0]
            al_q = elf.u64(sl - 8)
            if al_q == 8 and "RUST_MIN_STACK" in owner_ro and "threads should not terminate" in owner_ro:
                verdict = "resolved"
                proposed_cls = "na:std-mono"
                evidence_grade = "观测"
                fam = "std_thread_spawn_closure"
                ev_strength = "high"
                concrete_symbol = "std::thread::Builder::spawn_unchecked_::{{closure}}"
                ev_detail = f"vtable_slot=0x{sl:x}(+24,al=8) sole_owner=0x{owner:x}(RUST_MIN_STACK)"

        # Pre-classification clustering for remaining FDEs
        if verdict == "preclass":
            has_hb_edge = any("hashbrown" in cr for c in (call_out[t] | call_in[t]) for cr in panic_crates[c])
            if 0x640000 <= t < 0x660000:
                fam = "ring_crypto"
                has_ring_nbr = any(
                    lin_fp_counts.get(mnem_fps.get(c, ("", 0))[0], 0) == 1 and
                    len(mac_by_fp.get(mnem_fps.get(c, ("", 0))[0], [])) == 1
                    for c in (call_out[t] | call_in[t])
                )
                ev_strength = "high" if (ro_strs[t] or has_ring_nbr) else "medium"
                ev_detail = f"ring_band=0x640000..0x65ffff ring_asm_nbr={int(has_ring_nbr)} ro={len(ro_strs[t])}"
            elif 0x6E0000 <= t < 0x73C000:
                idx = elf.fde_idx[t]
                near_minimp4 = any(
                    "minimp4" in cr or "flate2" in cr or "miniz_oxide" in cr
                    for j in range(max(0, idx - 10), min(len(elf.text_fdes), idx + 11))
                    for cr in panic_crates[elf.text_fdes[j]]
                )
                if near_minimp4:
                    fam = "minimp4_flate2"
                    ev_strength = "medium"
                    ev_detail = f"band=0x739000..0x73c000 nbr_minimp4_flate2 plt={','.join(sorted(plt_out[t])) or '-'}"
                else:
                    fam = "openh264_cpp"
                    has_chk = "__stack_chk_fail" in plt_out[t]
                    ev_strength = "high" if (has_chk or ro_strs[t]) else "medium"
                    ro_hint = ro_strs[t][0][:32].replace("\t", " ") if ro_strs[t] else "-"
                    ev_detail = f"openh264_band plt={','.join(sorted(plt_out[t])) or '-'} ro={ro_hint}"
            elif 0x920000 <= t < 0x950000:
                fam = "libsupcpp_demangle_rt"
                has_cpp_plt = bool(plt_out[t] & {"abort", "realloc", "malloc"})
                ev_strength = "high" if (ro_strs[t] or has_cpp_plt) else "medium"
                ro_hint = ro_strs[t][0][:32].replace("\t", " ") if ro_strs[t] else "-"
                ev_detail = f"libsupcpp_band plt={','.join(sorted(plt_out[t])) or '-'} ro={ro_hint}"
            elif t in has_hashbrown_sse or has_hb_edge:
                fam = "hashbrown"
                ev_strength = "high"
                ev_detail = f"hashbrown_sse_not={int(t in has_hashbrown_sse)} hashbrown_edge={int(has_hb_edge)}"
            else:
                votes = collections.Counter()
                for cr in panic_crates[t]:
                    votes[crate_to_family(cr)] += 10
                for c in (call_in[t] | lea_in[t] | vtable_owners[t]):
                    for cr in panic_crates[c]:
                        votes[crate_to_family(cr)] += 3
                for c in (call_out[t] | lea_out[t]):
                    for cr in panic_crates[c]:
                        votes[crate_to_family(cr)] += 2
                if votes:
                    fam, top_w = sorted(votes.items(), key=lambda kv: (-kv[1], kv[0] == "std_mono", kv[0]))[0]
                    ev_strength = "high" if top_w >= 6 else "medium"
                    ev_detail = f"graph_crate_votes={fam}:{top_w} direct_loc={len(panic_crates[t])}"
                else:
                    joined = " ".join(ro_strs[t])
                    caller_ro = " ".join(s_c for c in call_in[t] for s_c in ro_strs[c])
                    if "WAVEFORMATEXTENSIBLE" in joined or "Failed to read enough bytes" in joined:
                        fam, ev_strength, ev_detail = "hound_wav", "high", "rodata=WAVEFORMATEXTENSIBLE/hound"
                    elif "builder error" in joined or "error sending request" in joined:
                        fam, ev_strength, ev_detail = "http_net_tls", "high", "rodata=reqwest_error_strings"
                    elif "NewlinkDellink" in joined or "DelmdbGetmdb" in joined:
                        fam, ev_strength, ev_detail = "neli_netlink", "high", "rodata=neli_netlink_enum"
                    elif "can't cast loaded resource" in joined or "bool_to_variant" in joined:
                        fam, ev_strength, ev_detail = "gdext_glue", "high", "rodata=gdext_resource_strings"
                    elif "broker_address" in caller_ro and any(0x840000 <= c < 0x880000 for c in call_out[t]):
                        fam, ev_strength, ev_detail = "clap_builder", "high", "caller_ro=broker_address(Args_augment_args) callee_in_clap_band"
                    else:
                        idx = elf.fde_idx[t]
                        nv = collections.Counter()
                        for j in range(max(0, idx - 15), min(len(elf.text_fdes), idx + 16)):
                            for cr in panic_crates[elf.text_fdes[j]]:
                                f_nb = crate_to_family(cr)
                                if f_nb != "game_crate":
                                    nv[f_nb] += 1
                        if nv:
                            fam, cnt = sorted(nv.items(), key=lambda kv: (-kv[1], kv[0] == "std_mono", kv[0]))[0]
                            ev_strength = "low"
                            ev_detail = f"neighbor_fde_window_votes={fam}:{cnt}"
                        else:
                            fam = "unattributed"
                            ev_strength = "none"
                            evidence_grade = "未知"
                            ev_detail = f"no_direct_crate_or_rodata in={len(call_in[t])} out={len(call_out[t])}"

        next_ev = "none" if verdict == "resolved" else NEXT_EVIDENCE.get(fam, "manual_disasm_and_cross_platform_cfg_audit")
        rows.append({
            "addr": f"0x{t:06x}",
            "bucket": bucket,
            "fde_size": str(sz),
            "verdict": verdict,
            "proposed_cls": proposed_cls,
            "evidence_grade": evidence_grade,
            "preclass_family": fam,
            "evidence_strength": ev_strength,
            "game_proximity": gprox,
            "concrete_symbol": concrete_symbol,
            "call_in": str(len(call_in[t])),
            "call_out": str(len(call_out[t])),
            "vtable_owners": str(len(vtable_owners[t])),
            "evidence_detail": ev_detail,
            "next_evidence_needed": next_ev,
        })
    return rows


def validate_rows(rows, expected_rows):
    """Verify ALL 15 TSV columns & pinned target-set SHA-256 against binary truth (python -O safe)."""
    check(len(rows) == EXPECTED_TOTAL, f"expected {EXPECTED_TOTAL} rows, got {len(rows)}")
    addrs = [r["addr"] for r in rows]
    check(len(set(addrs)) == EXPECTED_TOTAL, "duplicate addresses in TSV")
    check(addrs == sorted(addrs, key=lambda x: int(x, 16)), "addresses not sorted ascending")

    b_counts = collections.Counter(r["bucket"] for r in rows)
    check(dict(b_counts) == EXPECTED_BUCKETS, f"bucket counts mismatch: {dict(b_counts)}")
    got_sha = target_set_sha256(rows)
    check(got_sha == EXPECTED_TARGET_SET_SHA256,
          f"target-set SHA-256 mismatch: {got_sha} != {EXPECTED_TARGET_SET_SHA256}")

    exp_by_addr = {r["addr"]: r for r in expected_rows}
    check(set(addrs) == set(exp_by_addr), "address set mismatch vs expected")

    for r in rows:
        e = exp_by_addr[r["addr"]]
        check(r["verdict"] in ("resolved", "preclass"), f"{r['addr']}: invalid verdict {r['verdict']}")
        if r["verdict"] == "preclass":
            check(r["proposed_cls"] == "unknown", f"{r['addr']}: preclass must have proposed_cls=unknown")
            check(r["evidence_grade"] in ("推断", "未知"), f"{r['addr']}: invalid preclass grade {r['evidence_grade']}")
            check(r["concrete_symbol"] == "-", f"{r['addr']}: preclass must have concrete_symbol='-'")
            check(r["next_evidence_needed"] != "none", f"{r['addr']}: preclass needs next_evidence_needed")
        else:
            check(r["proposed_cls"] in ("na:other", "na:std-mono", "na:gdext-glue"),
                  f"{r['addr']}: invalid resolved cls {r['proposed_cls']}")
            check(r["evidence_grade"] in ("观测", "逐位"), f"{r['addr']}: invalid resolved grade {r['evidence_grade']}")
            check(r["concrete_symbol"] != "-", f"{r['addr']}: resolved must have concrete_symbol")
            check(r["next_evidence_needed"] == "none", f"{r['addr']}: resolved must have next_evidence_needed=none")
        for k in HEADER:
            check(r[k] == e[k], f"{r['addr']}: field {k} mismatch ({r[k]!r} != {e[k]!r})")

    # Regression controls from adversarial audit R4
    by_addr = {r["addr"]: r for r in rows}
    check(by_addr["0x65ab40"]["concrete_symbol"] == "poly_hash_ad_internal",
          f"0x65ab40 alias regression: {by_addr['0x65ab40']['concrete_symbol']}")
    check(by_addr["0x8d51f0"]["vtable_owners"] == "0" and by_addr["0x8d51f0"]["game_proximity"] == "none",
          f"0x8d51f0 .got-bleed regression: {by_addr['0x8d51f0']}")
    check(by_addr["0x4054c0"]["game_proximity"] == "1-hop:vtable",
          f"0x4054c0 1-hop:vtable regression: {by_addr['0x4054c0']['game_proximity']}")
    check(by_addr["0x3ee030"]["preclass_family"] != "hashbrown",
          f"0x3ee030 false hashbrown regression: {by_addr['0x3ee030']['preclass_family']}")


def run_negative_tests(rows, expected_rows):
    """Adversarial negative tests proving validate_rows rejects tampering (python -O safe)."""
    cases = []

    # 1. Missing row
    cases.append(("missing_row", [dict(r) for r in rows[:-1]]))

    # 2. Bucket mismatch
    t2 = [dict(r) for r in rows]
    t2[0]["bucket"] = "G5" if t2[0]["bucket"] == "G4" else "G4"
    cases.append(("bucket_mismatch", t2))

    # 3. Swapped concrete_symbol between two resolved ring rows
    res_idx = [i for i, r in enumerate(rows) if r["preclass_family"] == "ring_crypto_asm"]
    check(len(res_idx) >= 2, "need >=2 resolved ring rows for swap negative test")
    t3 = [dict(r) for r in rows]
    i0, i1 = res_idx[0], res_idx[1]
    t3[i0]["concrete_symbol"], t3[i1]["concrete_symbol"] = t3[i1]["concrete_symbol"], t3[i0]["concrete_symbol"]
    cases.append(("swapped_ring_symbol", t3))

    # 4. Unproven promotion of preclass -> resolved
    pre_idx = next(i for i, r in enumerate(rows) if r["verdict"] == "preclass")
    t4 = [dict(r) for r in rows]
    t4[pre_idx]["verdict"] = "resolved"
    t4[pre_idx]["proposed_cls"] = "na:other"
    t4[pre_idx]["evidence_grade"] = "观测"
    t4[pre_idx]["concrete_symbol"] = "fake::symbol"
    t4[pre_idx]["next_evidence_needed"] = "none"
    cases.append(("unproven_promotion", t4))

    # 5. Preclass proposed_cls discipline violation
    t5 = [dict(r) for r in rows]
    t5[pre_idx]["proposed_cls"] = "na:other"
    cases.append(("preclass_cls_leak", t5))

    # 6. Corrupted preclass_family
    t6 = [dict(r) for r in rows]
    t6[pre_idx]["preclass_family"] = "bogus_family"
    cases.append(("corrupted_family", t6))

    # 7. Non-FDE address mutation
    t7 = [dict(r) for r in rows]
    t7[0]["addr"] = f"0x{int(t7[0]['addr'], 16) + 1:06x}"
    cases.append(("non_fde_addr", t7))

    # 8. Target-set substitution with out-of-scope FDE (0x37b940)
    t8 = [dict(r) for r in rows]
    t8[0]["addr"] = "0x37b940"
    cases.append(("target_set_substitution", t8))

    # 9. Tampered evidence_detail on a resolved row
    t9 = [dict(r) for r in rows]
    t9[i0]["evidence_detail"] = "FABRICATED_FAKE_PROOF"
    cases.append(("tampered_evidence_detail", t9))

    for name, mutated in cases:
        rejected = False
        try:
            validate_rows(mutated, expected_rows)
        except VerificationError:
            rejected = True
        check(rejected, f"negative test {name!r} was NOT rejected!")
    return len(cases)


def load_tsv(path):
    with open(path, newline="", encoding="utf-8") as f:
        rdr = csv.DictReader(f, delimiter="\t")
        check(rdr.fieldnames == HEADER, f"TSV header mismatch: {rdr.fieldnames}")
        return list(rdr)


def write_tsv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HEADER, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser(description="Reproducible pre-classification & audit of 684 G4-G6 FDEs")
    ap.add_argument("--check", action="store_true", help="Verify TSV against original binaries + run negative tests")
    ap.add_argument("--write", action="store_true", help="Regenerate re/fixtures/v2_task_g46_preclass.tsv")
    ap.add_argument("--manifest", type=Path, default=None, help="Optional manifest.json for initial --write seeding")
    ap.add_argument("--tsv", type=Path, default=TSV_PATH, help="Optional alternate TSV path for --check")
    args = ap.parse_args()
    if not (args.check or args.write):
        ap.error("specify --check or --write")

    ref = find_reference()
    elf = LinuxElf(ref / "game" / "libgraphwarrust.so")
    mac_path = ref / "macos" / "libgraphwarrust-x86_64.dylib"
    check(mac_path.exists(), f"missing macOS x86_64 dylib: {mac_path}")

    if args.write:
        if args.manifest is not None:
            m = json.loads(args.manifest.read_text(encoding="utf-8"))
            targets = sorted(
                int(a, 16) for b in ("G4", "G5", "G6") for a in m["sets"]["T"]["G_rem"]["buckets"][b]
            )
        else:
            existing = load_tsv(args.tsv)
            targets = sorted(int(r["addr"], 16) for r in existing)
        for t in targets:
            check(t in elf.fdes and elf.t_lo <= t < elf.t_hi, f"0x{t:x} is not a .text FDE start")
        rows = analyze_all(elf, mac_path, targets)
        validate_rows(rows, rows)
        write_tsv(args.tsv, rows)
        res_cnt = sum(1 for r in rows if r["verdict"] == "resolved")
        pre_cnt = sum(1 for r in rows if r["verdict"] == "preclass")
        print(f"Wrote {len(rows)} rows to {args.tsv} (resolved={res_cnt}, preclass={pre_cnt})")

    if args.check:
        rows = load_tsv(args.tsv)
        check(target_set_sha256(rows) == EXPECTED_TARGET_SET_SHA256,
              "input TSV target-set SHA-256 does not match frozen 684-FDE manifest")
        targets = [int(r["addr"], 16) for r in rows]
        for t in targets:
            check(t in elf.fdes and elf.t_lo <= t < elf.t_hi, f"0x{t:x} is not a .text FDE start")
        expected = analyze_all(elf, mac_path, targets)
        validate_rows(rows, expected)
        n_neg = run_negative_tests(rows, expected)
        res_cnt = sum(1 for r in rows if r["verdict"] == "resolved")
        pre_cnt = sum(1 for r in rows if r["verdict"] == "preclass")
        fams = collections.Counter(r["preclass_family"] for r in rows)
        print(f"PASS: {len(rows)} rows verified (G4=353, G5=180, G6=151; resolved={res_cnt}, preclass={pre_cnt}; {n_neg}/{n_neg} negative tests rejected)")
        print("Families:", dict(fams.most_common()))


if __name__ == "__main__":
    main()
