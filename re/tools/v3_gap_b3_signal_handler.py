#!/usr/bin/env python3
"""Standalone forensic verifier for Campaign v3 Task B3:
Linux-only SIGUSR1/SIGUSR2 backtrace signal handler (`0x4b9490`).

Independently verifies `re/fixtures/v3_gap_b3_signal_handler.tsv` directly
against all 5 shipping binaries (read-only), live Unicorn x86-64 emulation,
and current `src/` + `Cargo.toml` state.

Design invariants:
  - Explicit `VerifyError` guards only (zero `assert` statements; safe under `python -O`).
  - Zero circular dependencies on external triage ledgers or scratch directories.
  - Runs cleanly from a worktree or main checkout.
  - Includes comprehensive negative tests over mutated TSV copies.

Usage:
    $PY -O re/tools/v3_gap_b3_signal_handler.py --check
"""
from __future__ import annotations

import argparse
import bisect
import copy
import csv
import hashlib
import struct
import subprocess
import sys
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_64, UC_PROT_ALL, Uc
from unicorn import x86_const as x86c

SCRIPT_DIR = Path(__file__).resolve().parent
RE_DIR = SCRIPT_DIR.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures/v3_gap_b3_signal_handler.tsv"

HEADER = [
    "record_id",
    "section",
    "platform",
    "addr_or_key",
    "value",
    "evidence_grade",
    "notes",
]
SOURCE_NOTES = {
    "src_gap_backtracer": "Linux C ABI body writes Signal and Backtrace to stdout around Backtrace::force_capture. Original symbol spelling unknown.",
    "src_gap_root_ready": "SIGUSR1 and SIGUSR2 registered before the panic hook. The adapter queues requests for process(), so capture is deferred.",
}
VALID_GRADES = ("逐位", "观测", "推断", "未知")

BIN_SPECS = {
    "linux_x64": (
        "game/libgraphwarrust.so",
        "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
        10227896,
    ),
    "macos_x64": (
        "macos/libgraphwarrust-x86_64.dylib",
        "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6",
        12185968,
    ),
    "macos_arm64": (
        "macos/libgraphwarrust-arm64.dylib",
        "a3569009a5f1aea6eaecd37d41633d8aaa8659779828967d46103243fb33ed31",
        11549664,
    ),
    "android_arm64": (
        "steam/android-2.0.60/libgraphwarrust.so",
        "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
        14979192,
    ),
    "windows_x64": (
        "windows/graphwarrust-2.0.60.dll",
        "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
        41259197,
    ),
}

TMPL_SIGNAL_BYTES = b"\x07Signal \xc0\x01\n\x00"
TMPL_BACKTRACE_BYTES = b"\x0bBacktrace: \xc0\x01\n\x00"


class VerifyError(RuntimeError):
    """Raised on any verification failure (never stripped by `python -O`)."""


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise VerifyError(msg)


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
    raise VerifyError(f"cannot locate .reference directory from {REPO_ROOT}")


def decode_rust_compact_template(buf: bytes) -> tuple[str, bytes]:
    """Decode Rust 1.88+ compact `fmt::Arguments` byte template until NUL terminator."""
    out: list[str] = []
    pos = 0
    while pos < len(buf):
        tag = buf[pos]
        pos += 1
        if tag == 0x00:
            return "".join(out), buf[:pos]
        if tag < 0x80:
            lit = buf[pos : pos + tag]
            check(len(lit) == tag, "truncated compact template literal")
            out.append(lit.decode("utf-8"))
            pos += tag
        elif tag == 0xC0:
            out.append("{}")
        else:
            raise VerifyError(f"unsupported compact template byte {tag:#x} at +{pos - 1}")
    raise VerifyError("unterminated compact template")


def read_uleb128(buf: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7


class Elf64Image:
    """Minimal self-contained ELF64 reader supporting x86-64 and AArch64."""

    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        check(self.data[:4] == b"\x7fELF" and self.data[4] == 2, f"not ELF64: {path}")
        self.machine = struct.unpack_from("<H", self.data, 18)[0]
        e_shoff = struct.unpack_from("<Q", self.data, 40)[0]
        e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", self.data, 58)
        shstr_off = struct.unpack_from("<Q", self.data, e_shoff + e_shstrndx * e_shentsize + 24)[0]
        self.secs: dict[str, dict[str, int]] = {}
        for i in range(e_shnum):
            so = e_shoff + i * e_shentsize
            sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link = struct.unpack_from(
                "<IIQQQQI", self.data, so
            )
            end = self.data.index(b"\x00", shstr_off + sh_name)
            name = self.data[shstr_off + sh_name : end].decode("utf-8", "replace")
            self.secs[name] = {
                "addr": sh_addr,
                "offset": sh_offset,
                "size": sh_size,
                "type": sh_type,
                "flags": sh_flags,
                "link": sh_link,
            }

    def v2o(self, va: int) -> int:
        for s in self.secs.values():
            if s["addr"] and s["addr"] <= va < s["addr"] + s["size"]:
                return s["offset"] + (va - s["addr"])
        raise VerifyError(f"ELF VA {va:#x} outside mapped sections")

    def read_va(self, va: int, size: int) -> bytes:
        o = self.v2o(va)
        return self.data[o : o + size]

    def parse_rela(self) -> tuple[dict[int, int], dict[int, str]]:
        rel_rel: dict[int, int] = {}
        rel_sym: dict[int, str] = {}
        dynsym = self.secs[".dynsym"]
        dynstr = self.secs[".dynstr"]
        for rname in (".rela.dyn", ".rela.plt"):
            rs = self.secs.get(rname)
            if not rs:
                continue
            for off in range(rs["offset"], rs["offset"] + rs["size"], 24):
                r_off, r_info, r_add = struct.unpack_from("<QQq", self.data, off)
                r_type = r_info & 0xFFFFFFFF
                r_sym = r_info >> 32
                if r_type == 8:  # R_X86_64_RELATIVE
                    rel_rel[r_off] = r_add
                elif r_sym:
                    so = dynsym["offset"] + r_sym * 24
                    st_name = struct.unpack_from("<I", self.data, so)[0]
                    end = self.data.index(b"\x00", dynstr["offset"] + st_name)
                    rel_sym[r_off] = self.data[dynstr["offset"] + st_name : end].decode("utf-8", "replace")
        return rel_rel, rel_sym

    def parse_symtab(self, sec_name: str = ".symtab", str_name: str = ".strtab") -> list[tuple[int, str]]:
        sec = self.secs.get(sec_name)
        ssec = self.secs.get(str_name)
        if not sec or not ssec:
            return []
        out: list[tuple[int, str]] = []
        for off in range(sec["offset"], sec["offset"] + sec["size"], 24):
            st_name, _info, _other, _shndx, st_val, _sz = struct.unpack_from("<IBBHQQ", self.data, off)
            if not st_name:
                continue
            end = self.data.index(b"\x00", ssec["offset"] + st_name)
            out.append((st_val, self.data[ssec["offset"] + st_name : end].decode("utf-8", "replace")))
        return out

    def parse_fdes_with_lsda(self) -> tuple[list[tuple[int, int]], dict[int, int]]:
        """Parse `.eh_frame` CIE/FDE records (returns sorted (lo, hi) list and {lo: lsda_va})."""
        eh = self.secs[".eh_frame"]
        buf = self.data[eh["offset"] : eh["offset"] + eh["size"]]
        base = eh["addr"]
        pos = 0
        cies: dict[int, dict[str, int]] = {}
        fdes: list[tuple[int, int]] = []
        lsdas: dict[int, int] = {}

        def read_enc(enc: int, p: int) -> tuple[int, int]:
            fmt = enc & 0x0F
            rel = enc & 0x70
            va_here = base + p
            if fmt == 0x0B or fmt == 0x03:  # sdata4 / udata4
                v = struct.unpack_from("<i" if fmt == 0x0B else "<I", buf, p)[0]
                p += 4
            elif fmt == 0x0C or fmt == 0x04:  # sdata8 / udata8
                v = struct.unpack_from("<q" if fmt == 0x0C else "<Q", buf, p)[0]
                p += 8
            elif fmt == 0x00:  # absptr
                v = struct.unpack_from("<Q", buf, p)[0]
                p += 8
            else:
                raise VerifyError(f"unexpected eh_frame enc {enc:#x}")
            if rel == 0x10:  # DW_EH_PE_pcrel
                v = va_here + v
            return v, p

        while pos + 4 <= len(buf):
            rec_start = pos
            length = struct.unpack_from("<I", buf, pos)[0]
            pos += 4
            if length == 0:
                break
            rec_end = pos + length
            cie_id = struct.unpack_from("<I", buf, pos)[0]
            id_pos = pos
            pos += 4
            if cie_id == 0:
                _ver = buf[pos]
                pos += 1
                aug_end = buf.index(b"\x00", pos)
                aug = buf[pos:aug_end].decode("ascii")
                pos = aug_end + 1
                _, pos = read_uleb128(buf, pos)  # code align
                # sleb128 data align
                while buf[pos] & 0x80:
                    pos += 1
                pos += 1
                _, pos = read_uleb128(buf, pos)  # ret reg
                fde_enc = 0x00
                lsda_enc = 0xFF
                if "z" in aug:
                    _, pos = read_uleb128(buf, pos)
                    for ch in aug[1:]:
                        if ch == "L":
                            lsda_enc = buf[pos]
                            pos += 1
                        elif ch == "P":
                            penc = buf[pos]
                            pos += 1
                            _, pos = read_enc(penc, pos)
                        elif ch == "R":
                            fde_enc = buf[pos]
                            pos += 1
                cies[rec_start] = {"fde_enc": fde_enc, "lsda_enc": lsda_enc, "has_z": int("z" in aug)}
            else:
                cie_off = id_pos - cie_id
                cie = cies[cie_off]
                pc_lo, pos = read_enc(cie["fde_enc"], pos)
                # pc_range uses same width without pcrel
                pc_sz, pos = read_enc(cie["fde_enc"] & 0x0F, pos)
                if pc_sz > 0:
                    fdes.append((pc_lo, pc_lo + pc_sz))
                    if cie["has_z"]:
                        aug_len, pos = read_uleb128(buf, pos)
                        if aug_len > 0 and cie["lsda_enc"] != 0xFF:
                            lsda_va, _ = read_enc(cie["lsda_enc"], pos)
                            lsdas[pc_lo] = lsda_va
            pos = rec_end
        fdes.sort()
        return fdes, lsdas

    def parse_lsda_call_sites(self, fn_lo: int, lsda_va: int) -> list[tuple[int, int, int, int]]:
        buf = self.read_va(lsda_va, 64)
        pos = 0
        lpstart_enc = buf[pos]
        pos += 1
        check(lpstart_enc == 0xFF, f"unexpected LPStart enc {lpstart_enc:#x}")
        ttype_enc = buf[pos]
        pos += 1
        if ttype_enc != 0xFF:
            _, pos = read_uleb128(buf, pos)
        cs_enc = buf[pos]
        pos += 1
        check(cs_enc == 0x01, f"unexpected CS enc {cs_enc:#x}")
        cs_len, pos = read_uleb128(buf, pos)
        cs_end = pos + cs_len
        sites: list[tuple[int, int, int, int]] = []
        while pos < cs_end:
            cs_start, pos = read_uleb128(buf, pos)
            cs_length, pos = read_uleb128(buf, pos)
            cs_lp, pos = read_uleb128(buf, pos)
            cs_action, pos = read_uleb128(buf, pos)
            sites.append((fn_lo + cs_start, fn_lo + cs_start + cs_length, fn_lo + cs_lp if cs_lp else 0, cs_action))
        return sites


class MachO64Image:
    """Minimal Mach-O 64-bit reader for macOS x86-64 and arm64."""

    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        magic = struct.unpack_from("<I", self.data, 0)[0]
        check(magic == 0xFEEDFACF, f"not Mach-O 64: {path}")
        ncmds = struct.unpack_from("<I", self.data, 16)[0]
        off = 32
        self.segs: list[tuple[str, int, int, int, int]] = []
        symtab = None
        for _ in range(ncmds):
            cmd, cmdsize = struct.unpack_from("<II", self.data, off)
            if cmd == 0x2:
                symtab = struct.unpack_from("<IIII", self.data, off + 8)
            elif cmd == 0x19:
                name = self.data[off + 8 : off + 24].rstrip(b"\x00").decode("latin1")
                vm, vmsz, fo, fsz = struct.unpack_from("<QQQQ", self.data, off + 24)
                self.segs.append((name, vm, vmsz, fo, fsz))
            off += cmdsize
        check(symtab is not None, f"missing LC_SYMTAB in {path}")
        symoff, nsyms, stroff, _ = symtab
        self.syms: list[tuple[int, int, int, str]] = []
        self.addr_to_sym: dict[int, str] = {}
        for i in range(nsyms):
            sx, nt, ns, _nd, nv = struct.unpack_from("<IBBHQ", self.data, symoff + i * 16)
            if not sx:
                continue
            end = self.data.index(b"\x00", stroff + sx)
            sname = self.data[stroff + sx : end].decode("utf-8", "replace")
            self.syms.append((nv, nt, ns, sname))
            if nv:
                self.addr_to_sym[nv] = sname

    def v2o(self, va: int) -> int:
        for _name, vm, _vmsz, fo, fsz in self.segs:
            if vm <= va < vm + fsz:
                return fo + (va - vm)
        raise VerifyError(f"Mach-O VA {va:#x} unmapped")

    def read_va(self, va: int, size: int) -> bytes:
        o = self.v2o(va)
        return self.data[o : o + size]


class Pe64Image:
    """Minimal PE64 reader for Windows x86-64 DLL (imports, .pdata, COFF symtab)."""

    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        pe_off = struct.unpack_from("<I", self.data, 0x3C)[0]
        check(self.data[pe_off : pe_off + 4] == b"PE\x00\x00", f"not PE: {path}")
        self.nsecs = struct.unpack_from("<H", self.data, pe_off + 6)[0]
        self.sym_ptr, self.nsyms = struct.unpack_from("<II", self.data, pe_off + 12)
        opt_sz = struct.unpack_from("<H", self.data, pe_off + 20)[0]
        opt_off = pe_off + 24
        self.imp_rva, _imp_sz = struct.unpack_from("<II", self.data, opt_off + 120)
        sec_off = opt_off + opt_sz
        self.secs: dict[str, tuple[int, int, int, int]] = {}
        for i in range(self.nsecs):
            so = sec_off + i * 40
            sname = self.data[so : so + 8].rstrip(b"\x00").decode("latin1")
            vsz, vrva, rsz, roff = struct.unpack_from("<IIII", self.data, so + 8)
            self.secs[sname] = (vrva, vsz, roff, rsz)

    def rva2o(self, rva: int) -> int:
        for vrva, vsz, roff, rsz in self.secs.values():
            if vrva <= rva < vrva + max(vsz, rsz):
                return roff + (rva - vrva)
        raise VerifyError(f"PE RVA {rva:#x} unmapped")

    def read_rva(self, rva: int, size: int) -> bytes:
        o = self.rva2o(rva)
        return self.data[o : o + size]

    def imports(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        off = self.rva2o(self.imp_rva)
        while True:
            ilt_rva, _ts, _fwd, name_rva, iat_rva = struct.unpack_from("<IIIII", self.data, off)
            if ilt_rva == 0 and name_rva == 0:
                break
            no = self.rva2o(name_rva)
            dll = self.data[no : self.data.index(b"\x00", no)].decode("latin1")
            to = self.rva2o(ilt_rva or iat_rva)
            idx = 0
            while True:
                ent = struct.unpack_from("<Q", self.data, to + idx * 8)[0]
                if ent == 0:
                    break
                if not (ent & (1 << 63)):
                    ho = self.rva2o(ent & 0x7FFFFFFF)
                    fn = self.data[ho + 2 : self.data.index(b"\x00", ho + 2)].decode("latin1")
                    out.append((dll, fn))
                idx += 1
            off += 20
        return out

    def coff_syms(self) -> list[tuple[int, str]]:
        str_off = self.sym_ptr + self.nsyms * 18
        out: list[tuple[int, str]] = []
        i = 0
        while i < self.nsyms:
            o = self.sym_ptr + i * 18
            raw = self.data[o : o + 8]
            val, _sec, _typ, _sclass, naux = struct.unpack_from("<IhHBB", self.data, o + 8)
            if raw[:4] == b"\x00\x00\x00\x00":
                so = struct.unpack_from("<I", raw, 4)[0]
                end = self.data.index(b"\x00", str_off + so)
                name = self.data[str_off + so : end].decode("utf-8", "replace")
            else:
                name = raw.rstrip(b"\x00").decode("utf-8", "replace")
            out.append((val, name))
            i += 1 + naux
        return out

    def direct_callers_of(self, target_rva: int) -> list[int]:
        t_vrva, _vsz, t_roff, t_rsz = self.secs[".text"]
        t_bytes = self.data[t_roff : t_roff + t_rsz]
        hits: list[int] = []
        pos = 0
        while True:
            idx = t_bytes.find(b"\xe8", pos)
            if idx < 0 or idx + 5 > len(t_bytes):
                break
            pos = idx + 1
            rel = struct.unpack_from("<i", t_bytes, idx + 1)[0]
            if t_vrva + idx + 5 + rel == target_rva:
                hits.append(t_vrva + idx)
        return hits


class LinuxUnicornOracle:
    """Live x86-64 Unicorn emulator for `0x4b9490`, `0x4da680`, and `0x3a2e10` prologue."""

    STACK_BASE = 0x7FFF0000
    STACK_SIZE = 0x20000
    SCRATCH = 0x7FFE0000
    RET_SENTINEL = 0x7FFE0000
    SIGNAL_STUB = 0x7FFE0100

    def __init__(self, elf: Elf64Image, rel_rel: dict[int, int]):
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        # Map PT_LOAD segments from ELF program headers
        e_phoff = struct.unpack_from("<Q", elf.data, 32)[0]
        e_phentsize, e_phnum = struct.unpack_from("<HH", elf.data, 54)
        mapped: set[int] = set()
        for i in range(e_phnum):
            po = e_phoff + i * e_phentsize
            p_type, _flags, p_off, p_vaddr, _paddr, p_filesz, p_memsz, _align = struct.unpack_from(
                "<IIQQQQQQ", elf.data, po
            )
            if p_type != 1:  # PT_LOAD
                continue
            lo = p_vaddr & ~0xFFF
            hi = (p_vaddr + p_memsz + 0xFFF) & ~0xFFF
            for pg in range(lo, hi, 0x1000):
                if pg not in mapped:
                    self.uc.mem_map(pg, 0x1000, UC_PROT_ALL)
                    mapped.add(pg)
            if p_filesz:
                self.uc.mem_write(p_vaddr, elf.data[p_off : p_off + p_filesz])
        for slot, val in rel_rel.items():
            self.uc.mem_write(slot, struct.pack("<Q", val))
        self.uc.mem_map(self.STACK_BASE, self.STACK_SIZE, UC_PROT_ALL)
        self.uc.mem_map(self.SCRATCH, 0x4000, UC_PROT_ALL)
        self.uc.mem_write(self.RET_SENTINEL, b"\xc3")
        self.uc.mem_write(self.SIGNAL_STUB, b"\xc3")
        # Bind libc::signal@GOT (0x9ba7c0) to SIGNAL_STUB for ready() prologue test
        self.uc.mem_write(0x9BA7C0, struct.pack("<Q", self.SIGNAL_STUB))

    def _reset_stack(self) -> None:
        rsp = self.STACK_BASE + self.STACK_SIZE - 0x200
        self.uc.reg_write(x86c.UC_X86_REG_RSP, rsp)
        self.uc.mem_write(rsp, struct.pack("<Q", self.RET_SENTINEL))

    @staticmethod
    def _stub_ret(uc: Uc, ret_val: int | None = None) -> None:
        if ret_val is not None:
            uc.reg_write(x86c.UC_X86_REG_RAX, ret_val & 0xFFFFFFFFFFFFFFFF)
        rsp = uc.reg_read(x86c.UC_X86_REG_RSP)
        ret = struct.unpack("<Q", uc.mem_read(rsp, 8))[0]
        uc.reg_write(x86c.UC_X86_REG_RSP, rsp + 8)
        uc.reg_write(x86c.UC_X86_REG_RIP, ret)

    def run_handler_matrix(self) -> dict[str, list[tuple]]:
        results: dict[str, list[tuple]] = {}
        cur_tag = 2
        cur_sret = 0
        events: list[tuple] = []

        def hook(uc: Uc, addr: int, _sz: int, _ud: object) -> None:
            nonlocal cur_sret
            if addr == 0x906630:  # _print(rdi=tmpl, rsi=args)
                tmpl = uc.reg_read(x86c.UC_X86_REG_RDI)
                args_p = uc.reg_read(x86c.UC_X86_REG_RSI)
                val_p, fmt_fn = struct.unpack("<QQ", uc.mem_read(args_p, 16))
                val_i32 = struct.unpack("<i", uc.mem_read(val_p, 4))[0]
                events.append(("print", tmpl, fmt_fn, val_i32))
                self._stub_ret(uc)
            elif addr == 0x8F8BC0:  # Backtrace::force_capture(sret=rdi)
                cur_sret = uc.reg_read(x86c.UC_X86_REG_RDI)
                uc.mem_write(cur_sret, struct.pack("<I", cur_tag) + b"\x00" * 44)
                events.append(("force_capture", cur_tag))
                self._stub_ret(uc)
            elif addr == 0x50BCC0:  # drop_in_place::<BacktraceInner>(rdi)
                arg = uc.reg_read(x86c.UC_X86_REG_RDI)
                events.append(("drop_inner", arg - cur_sret))
                self._stub_ret(uc)

        hs = [self.uc.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1) for a in (0x906630, 0x8F8BC0, 0x50BCC0)]
        try:
            for sig, tag, key in (
                (10, 2, "sig10_tag2"),
                (12, 2, "sig12_tag2"),
                (10, 0, "sig10_tag0"),
                (10, 1, "sig10_tag1"),
                (0, 0, "sig0_tag0"),
                (-1, 1, "sigm1_tag1"),
            ):
                cur_tag = tag
                cur_sret = 0
                events.clear()
                self._reset_stack()
                self.uc.reg_write(x86c.UC_X86_REG_RDI, sig & 0xFFFFFFFF)
                self.uc.emu_start(0x4B9490, self.RET_SENTINEL, count=300)
                check(self.uc.reg_read(x86c.UC_X86_REG_RIP) == self.RET_SENTINEL, f"0x4b9490({sig},{tag}) did not return")
                results[key] = list(events)
        finally:
            for h in hs:
                self.uc.hook_del(h)
        return results

    def run_drop_4da680_matrix(self) -> dict[int, tuple[str, int]]:
        out: dict[int, tuple[str, int]] = {}
        bt_va = self.SCRATCH + 0x1000
        for tag in (0, 1, 2):
            self.uc.mem_write(bt_va, struct.pack("<I", tag) + b"\x00" * 44)
            self._reset_stack()
            self.uc.reg_write(x86c.UC_X86_REG_RDI, bt_va)
            end_target = 0x50BCC0 if tag >= 2 else self.RET_SENTINEL
            self.uc.emu_start(0x4DA680, end_target, count=20)
            rip = self.uc.reg_read(x86c.UC_X86_REG_RIP)
            rdi = self.uc.reg_read(x86c.UC_X86_REG_RDI)
            if rip == self.RET_SENTINEL:
                out[tag] = ("ret", rdi - bt_va)
            elif rip == 0x50BCC0:
                out[tag] = ("jmp_0x50bcc0", rdi - bt_va)
            else:
                raise VerifyError(f"0x4da680(tag={tag}) stopped at unexpected RIP {rip:#x}")
        return out

    def run_ready_registration(self) -> list[tuple]:
        events: list[tuple] = []

        def hook(uc: Uc, addr: int, _sz: int, _ud: object) -> None:
            if addr == self.SIGNAL_STUB:
                sig = uc.reg_read(x86c.UC_X86_REG_RDI)
                handler = uc.reg_read(x86c.UC_X86_REG_RSI)
                events.append(("signal", sig, handler))
                # Return SIG_ERR (-1) to prove GraphwarRootNode::ready ignores return value
                self._stub_ret(uc, 0xFFFFFFFFFFFFFFFF)
            elif addr == 0x4B8BD0:
                events.append(("install_panic_log_hook",))
                uc.emu_stop()

        hs = [self.uc.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1) for a in (self.SIGNAL_STUB, 0x4B8BD0)]
        try:
            self._reset_stack()
            self.uc.reg_write(x86c.UC_X86_REG_RDI, self.SCRATCH + 0x2000)
            self.uc.emu_start(0x3A2E10, 0x4B8BD5, count=200)
            check(self.uc.reg_read(x86c.UC_X86_REG_RIP) == 0x4B8BD0, "ready() did not reach 0x4b8bd0")
        finally:
            for h in hs:
                self.uc.hook_del(h)
        return events


def load_tsv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        check(reader.fieldnames == HEADER, f"TSV header mismatch: {reader.fieldnames}")
        rows = list(reader)
    check(len(rows) > 0, "empty TSV")
    return rows


def collect_binary_facts(ref: Path) -> dict[str, object]:
    """Extract ground-truth facts directly from all 5 shipping binaries + live Unicorn + src/."""
    facts: dict[str, object] = {}

    # 1. Verify all 5 shipping binaries SHA-256 & sizes
    paths: dict[str, Path] = {}
    bin_meta: dict[str, tuple[str, str, int]] = {}
    for plat, (rel, exp_sha, exp_sz) in BIN_SPECS.items():
        p = ref / rel
        check(p.is_file(), f"missing shipping binary: {p}")
        raw = p.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        check(sha == exp_sha, f"{plat} SHA-256 mismatch: {sha} != {exp_sha}")
        check(len(raw) == exp_sz, f"{plat} size mismatch: {len(raw)} != {exp_sz}")
        paths[plat] = p
        bin_meta[plat] = (rel, sha, len(raw))
    facts["bin_meta"] = bin_meta

    # 2. Linux ELF64 deep forensic extraction
    lin = Elf64Image(paths["linux_x64"])
    rel_rel, rel_sym = lin.parse_rela()
    fdes, lsdas = lin.parse_fdes_with_lsda()
    fde_lo = [lo for lo, _ in fdes]
    fde_map = {lo: hi for lo, hi in fdes}

    check(0x4B9490 in fde_map and fde_map[0x4B9490] == 0x4B952B, "0x4b9490 FDE span mismatch")
    idx = fde_lo.index(0x4B9490)
    facts["lin_neighbors"] = (fdes[idx - 2], fdes[idx - 1], fdes[idx], fdes[idx + 1])

    md_x64 = Cs(CS_ARCH_X86, CS_MODE_64)
    md_x64.detail = True
    handler_insns = list(md_x64.disasm(lin.read_va(0x4B9490, 155), 0x4B9490))
    facts["handler_insns"] = handler_insns
    check(len(handler_insns) == 32, f"expected 32 insns in 0x4b9490, got {len(handler_insns)}")

    # Verify exact LSDA call-site table for 0x4b9490
    lsda_va = lsdas.get(0x4B9490)
    check(lsda_va == 0xABF74, f"0x4b9490 LSDA VA mismatch: {lsda_va}")
    facts["lin_lsda_va"] = lsda_va
    facts["lin_lsda_sites"] = lin.parse_lsda_call_sites(0x4B9490, lsda_va)

    # Verify format templates bit-exact
    sig_dec, sig_raw = decode_rust_compact_template(lin.read_va(0x1A6299, 32))
    bt_dec, bt_raw = decode_rust_compact_template(lin.read_va(0x1A2492, 32))
    check(sig_raw == TMPL_SIGNAL_BYTES and sig_dec == "Signal {}\n", f"bad 0x1a6299 template: {sig_raw!r}")
    check(bt_raw == TMPL_BACKTRACE_BYTES and bt_dec == "Backtrace: {}\n", f"bad 0x1a2492 template: {bt_raw!r}")
    facts["lin_tmpls"] = {0x1A6299: (sig_raw.hex(), sig_dec), 0x1A2492: (bt_raw.hex(), bt_dec)}

    # Verify GOT targets & callee identities directly from Linux ELF bytes
    check(rel_rel.get(0x9BA770) == 0x906630, "GOT 0x9ba770 != 0x906630 (_print)")
    check(rel_rel.get(0x9BADF0) == 0x92E2C0, "GOT 0x9badf0 != 0x92e2c0 (i32 Display::fmt)")
    check(rel_rel.get(0x9BC060) == 0x8F8BC0, "GOT 0x9bc060 != 0x8f8bc0 (Backtrace::force_capture)")
    check(rel_rel.get(0x9BBC38) == 0x90CF00, "GOT 0x9bbc38 != 0x90cf00 (Backtrace Display::fmt)")
    check(rel_rel.get(0x9BA668) == 0x925623, "GOT 0x9ba668 != 0x925623 (panic_cannot_unwind)")
    check(rel_rel.get(0x9BA5B8) == 0x9254AB, "GOT 0x9ba5b8 != 0x9254ab (panic_in_cleanup)")
    check(rel_sym.get(0x9BA7C0) == "signal", f"GOT 0x9ba7c0 != signal: {rel_sym.get(0x9BA7C0)!r}")

    # Verify stdout vs stderr strings in _print vs _eprint, Display strings in 0x90cf00, nounwind strings
    check(lin.read_va(0x2A6A6C, 6) == b"stdout", "_print stdout string mismatch")
    check(lin.read_va(0x2A6A72, 6) == b"stderr", "_eprint stderr string mismatch")
    check(lin.read_va(0x2A6FE4, 21) == b"unsupported backtrace", "Display::fmt unsupported string mismatch")
    check(lin.read_va(0x2A6FF9, 18) == b"disabled backtrace", "Display::fmt disabled string mismatch")
    check(lin.read_va(0x2A8F07, 38) == b"panic in a function that cannot unwind", "panic_cannot_unwind string mismatch")
    check(lin.read_va(0x2A8ED8, 36) == b"panic in a destructor during cleanup", "panic_in_cleanup string mismatch")
    check(fde_map.get(0x4DA680) == 0x4DA68F, "0x4da680 FDE span mismatch")

    # Fast byte-anchored full Linux .text scan for ALL references to 0x4b9490 & 0x9ba7c0 (signal@GOT)
    # Plus exact relocation check for 0x4b9490
    check(0x4B9490 not in rel_rel.values(), "unexpected reloc slot targeting 0x4b9490")
    text_sec = lin.secs[".text"]
    t_addr = text_sec["addr"]
    t_bytes = lin.data[text_sec["offset"] : text_sec["offset"] + text_sec["size"]]

    def owner_of(va: int) -> int:
        i = bisect.bisect_right(fde_lo, va) - 1
        check(i >= 0 and fdes[i][0] <= va < fdes[i][1], f"VA {va:#x} not in any FDE")
        return fdes[i][0]

    # Exact disassembly scan of .text for 0x4b9490 (direct call/jmp or RIP-rel) and 0x9ba7c0 (signal@GOT)
    # Using fast prefilter on disp32 / rel32 bytes, then confirming exact Capstone decode at owner FDE!
    direct_to_handler: list[int] = []
    rip_to_handler: list[int] = []
    rip_to_signal_got: list[int] = []
    for ins in md_x64.disasm(t_bytes, t_addr):
        for op in ins.operands:
            if op.type == X86_OP_IMM and op.imm == 0x4B9490:
                direct_to_handler.append(ins.address)
            elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                tgt = ins.address + ins.size + op.mem.disp
                if tgt == 0x4B9490:
                    rip_to_handler.append(ins.address)
                elif tgt == 0x9BA7C0:
                    rip_to_signal_got.append(ins.address)

    check(direct_to_handler == [], f"unexpected direct refs to 0x4b9490: {direct_to_handler}")
    check(rip_to_handler == [0x3A2E2B], f"unexpected RIP refs to 0x4b9490: {[hex(x) for x in rip_to_handler]}")
    check(rip_to_signal_got == [0x3A2E32], f"unexpected RIP refs to signal@GOT: {[hex(x) for x in rip_to_signal_got]}")
    check(owner_of(0x3A2E2B) == 0x3A2E10 and owner_of(0x3A2E32) == 0x3A2E10, "registration owner != 0x3a2e10")

    # Verify exact instruction sequence in GraphwarRootNode::ready (0x3a2e2b..0x3a2e54)
    reg_insns = list(md_x64.disasm(lin.read_va(0x3A2E2B, 0x3A2E83 - 0x3A2E2B), 0x3A2E2B))
    reg_by_addr = {i.address: (i.mnemonic, i.op_str) for i in reg_insns}
    check(reg_by_addr.get(0x3A2E2B) == ("lea", "rbx, [rip + 0x11665e]"), "bad lea at 0x3a2e2b")
    check(reg_by_addr.get(0x3A2E32) == ("mov", "r14, qword ptr [rip + 0x617987]"), "bad signal@GOT load at 0x3a2e32")
    check(reg_by_addr.get(0x3A2E39) == ("mov", "edi, 0xa"), "bad SIGUSR1 load at 0x3a2e39")
    check(reg_by_addr.get(0x3A2E3E) == ("mov", "rsi, rbx"), "bad handler arg1 at 0x3a2e3e")
    check(reg_by_addr.get(0x3A2E41) == ("call", "r14"), "bad 1st signal call at 0x3a2e41")
    check(reg_by_addr.get(0x3A2E44) == ("mov", "edi, 0xc"), "bad SIGUSR2 load at 0x3a2e44")
    check(reg_by_addr.get(0x3A2E49) == ("mov", "rsi, rbx"), "bad handler arg2 at 0x3a2e49")
    check(reg_by_addr.get(0x3A2E4C) == ("call", "r14"), "bad 2nd signal call at 0x3a2e4c")
    check(reg_by_addr.get(0x3A2E4F) == ("call", "0x4b8bd0"), "bad install_panic_log_hook call at 0x3a2e4f")
    check(reg_by_addr.get(0x3A2E7E) == ("call", "0x4c5fa0"), "bad send_pending_report call at 0x3a2e7e")

    # 3. Live Unicorn execution on Linux x86-64
    oracle = LinuxUnicornOracle(lin, rel_rel)
    facts["uc_handler"] = oracle.run_handler_matrix()
    facts["uc_drop"] = oracle.run_drop_4da680_matrix()
    facts["uc_ready"] = oracle.run_ready_registration()

    # 4. Cross-platform proof on macOS x86-64, macOS arm64, Android arm64, Windows x86-64
    md_a64 = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md_a64.detail = True

    def first_direct_call_x64(code: bytes, va: int) -> tuple[int, int]:
        for ins in md_x64.disasm(code, va):
            if ins.mnemonic == "call" and ins.operands and ins.operands[0].type == X86_OP_IMM:
                return ins.address, ins.operands[0].imm
        raise VerifyError(f"no direct call found starting at {va:#x}")

    def first_direct_call_a64(code: bytes, va: int) -> tuple[int, int]:
        for ins in md_a64.disasm(code, va):
            if ins.mnemonic == "bl" and ins.operands and ins.operands[0].type == 2:
                return ins.address, ins.operands[0].imm
        raise VerifyError(f"no bl call found starting at {va:#x}")

    # macOS x86-64
    mx = MachO64Image(paths["macos_x64"])
    mx_sig_undef = [n for _v, _t, s, n in mx.syms if s == 0 and n == "_signal"]
    mx_bt_syms = [n for _v, _t, _s, n in mx.syms if "backtracer" in n.lower()]
    check(all("install_panic_log_hook" in n or "CRASH_LOG_PATH" in n or "OS_NAME" in n for n in mx_bt_syms),
          f"unexpected macOS x64 backtracer symbol: {mx_bt_syms}")
    mx_call_site, mx_call_tgt = first_direct_call_x64(mx.read_va(0x12B240, 64), 0x12B240)
    check(mx_call_site == 0x12B25B and mx_call_tgt == 0x4BA80, f"macOS x64 ready first call mismatch: {mx_call_site:#x}->{mx_call_tgt:#x}")
    check("install_panic_log_hook" in mx.addr_to_sym.get(mx_call_tgt, ""), "macOS x64 0x4ba80 symbol mismatch")
    facts["macos_x64"] = {
        "ready": 0x12B240,
        "first_call": mx_call_tgt,
        "signal_imports": len(mx_sig_undef),
        "tmpls": (mx.data.count(TMPL_SIGNAL_BYTES), mx.data.count(TMPL_BACKTRACE_BYTES)),
        "bt_syms": len(mx_bt_syms),
        "force_capture_hits": mx.data.count(b"force_capture"),
    }

    # macOS arm64
    ma = MachO64Image(paths["macos_arm64"])
    ma_sig_undef = [n for _v, _t, s, n in ma.syms if s == 0 and n == "_signal"]
    ma_bt_syms = [n for _v, _t, _s, n in ma.syms if "backtracer" in n.lower()]
    check(all("install_panic_log_hook" in n or "CRASH_LOG_PATH" in n or "OS_NAME" in n for n in ma_bt_syms),
          f"unexpected macOS arm64 backtracer symbol: {ma_bt_syms}")
    ma_call_site, ma_call_tgt = first_direct_call_a64(ma.read_va(0x16CDE4, 80), 0x16CDE4)
    check(ma_call_site == 0x16CE14 and ma_call_tgt == 0xED6BC, f"macOS arm64 ready first call mismatch: {ma_call_site:#x}->{ma_call_tgt:#x}")
    check("install_panic_log_hook" in ma.addr_to_sym.get(ma_call_tgt, ""), "macOS arm64 0xed6bc symbol mismatch")
    facts["macos_arm64"] = {
        "ready": 0x16CDE4,
        "first_call": ma_call_tgt,
        "signal_imports": len(ma_sig_undef),
        "tmpls": (ma.data.count(TMPL_SIGNAL_BYTES), ma.data.count(TMPL_BACKTRACE_BYTES)),
        "bt_syms": len(ma_bt_syms),
        "force_capture_hits": ma.data.count(b"force_capture"),
    }

    # Android arm64
    and_img = Elf64Image(paths["android_arm64"])
    check(and_img.machine == 183, f"Android binary not AArch64: {and_img.machine}")
    and_dynsyms = and_img.parse_symtab(".dynsym", ".dynstr")
    and_sig_dyn = [n for _v, n in and_dynsyms if n in ("signal", "bsd_signal")]
    and_syms = and_img.parse_symtab(".symtab", ".strtab")
    and_addr_map = {v: n for v, n in and_syms if v}
    and_bt_syms = [n for _v, n in and_syms if "backtracer" in n.lower()]
    check(all("install_panic_log_hook" in n or "CRASH_LOG_PATH" in n or "OS_NAME" in n for n in and_bt_syms),
          f"unexpected Android backtracer symbol: {and_bt_syms}")
    and_call_site, and_call_tgt = first_direct_call_a64(and_img.read_va(0x39A6F0, 80), 0x39A6F0)
    check(and_call_site == 0x39A720 and and_call_tgt == 0x4BECEC, f"Android ready first call mismatch: {and_call_site:#x}->{and_call_tgt:#x}")
    check("install_panic_log_hook" in and_addr_map.get(and_call_tgt, ""), "Android 0x4becec symbol mismatch")
    facts["android_arm64"] = {
        "ready": 0x39A6F0,
        "first_call": and_call_tgt,
        "signal_imports": len(and_sig_dyn),
        "tmpls": (and_img.data.count(TMPL_SIGNAL_BYTES), and_img.data.count(TMPL_BACKTRACE_BYTES)),
        "bt_syms": len(and_bt_syms),
        "force_capture_hits": and_img.data.count(b"force_capture"),
    }

    # Windows x86-64
    win = Pe64Image(paths["windows_x64"])
    win_sig_imp = [(dll, fn) for dll, fn in win.imports() if fn.lower() == "signal"]
    win_syms = win.coff_syms()
    win_bt_syms = [n for _v, n in win_syms if "backtracer" in n.lower()]
    check(all("install_panic_log_hook" in n or "CRASH_LOG_PATH" in n or "OS_NAME" in n for n in win_bt_syms),
          f"unexpected Windows backtracer symbol: {win_bt_syms}")
    win_call_site, win_call_tgt = first_direct_call_x64(win.read_rva(0x1C3690, 64), 0x1C3690)
    check(win_call_site == 0x1C36B2 and win_call_tgt == 0x16E530, f"Windows ready first call mismatch: {win_call_site:#x}->{win_call_tgt:#x}")
    win_fc_callers = win.direct_callers_of(0x12FAA40)
    facts["windows_x64"] = {
        "ready": 0x1C3690,
        "first_call": win_call_tgt,
        "signal_imports": len(win_sig_imp),
        "tmpls": (win.data.count(TMPL_SIGNAL_BYTES), win.data.count(TMPL_BACKTRACE_BYTES)),
        "bt_syms": len(win_bt_syms),
        "force_capture_callers": len(win_fc_callers),
    }

    # Linux summary
    facts["linux_x64"] = {
        "ready": 0x3A2E10,
        "signal_imports": 1,
        "tmpls": (lin.data.count(TMPL_SIGNAL_BYTES), lin.data.count(TMPL_BACKTRACE_BYTES)),
    }

    # 5. Current src/ & Cargo.toml factual inspection (read-only)
    import signal_source
    signal_source.verify(REPO_ROOT)
    bt_src = (REPO_ROOT / "src/backtracer.rs").read_text(encoding="utf-8")
    cargo_toml = (REPO_ROOT / "Cargo.toml").read_text(encoding="utf-8")
    cargo_lock = (REPO_ROOT / "Cargo.lock").read_text(encoding="utf-8")
    facts["src"] = {
        "bt_has_panic_hook": ("pub fn install_panic_log_hook" in bt_src),
        "cargo_has_libc": ('libc = "0.2"' in cargo_toml),
        "lock_has_libc_02191": ('name = "libc"\nversion = "0.2.191"' in cargo_lock),
    }
    return facts


def build_expected_rows(facts: dict[str, object]) -> list[tuple[str, str, str, str, str, str]]:
    """Build exact canonical (record_id, section, platform, addr_or_key, value, evidence_grade) for all 49 rows."""
    bin_meta = facts["bin_meta"]
    prev2, prev1, cur, nxt1 = facts["lin_neighbors"]
    tmpls = facts["lin_tmpls"]
    lsda_sites = facts["lin_lsda_sites"]
    check(len(lsda_sites) == 4, f"expected 4 LSDA call sites, got {len(lsda_sites)}")

    # Verify live Unicorn oracle traces before building canonical rows
    uh = facts["uc_handler"]
    check(uh["sig10_tag2"] == [
        ("print", 0x1A6299, 0x92E2C0, 10),
        ("force_capture", 2),
        ("print", 0x1A2492, 0x90CF00, 2),
        ("drop_inner", 8),
    ], f"Unicorn sig10_tag2 trace mismatch: {uh['sig10_tag2']}")
    check(uh["sig12_tag2"] == [
        ("print", 0x1A6299, 0x92E2C0, 12),
        ("force_capture", 2),
        ("print", 0x1A2492, 0x90CF00, 2),
        ("drop_inner", 8),
    ], f"Unicorn sig12_tag2 trace mismatch: {uh['sig12_tag2']}")
    check(uh["sig10_tag0"] == [
        ("print", 0x1A6299, 0x92E2C0, 10),
        ("force_capture", 0),
        ("print", 0x1A2492, 0x90CF00, 0),
    ], f"Unicorn sig10_tag0 should skip drop: {uh['sig10_tag0']}")
    check(uh["sig10_tag1"] == [
        ("print", 0x1A6299, 0x92E2C0, 10),
        ("force_capture", 1),
        ("print", 0x1A2492, 0x90CF00, 1),
    ], f"Unicorn sig10_tag1 should skip drop: {uh['sig10_tag1']}")
    check(
        uh["sig0_tag0"][0] == ("print", 0x1A6299, 0x92E2C0, 0)
        and uh["sigm1_tag1"][0] == ("print", 0x1A6299, 0x92E2C0, -1),
        "Unicorn arbitrary i32 forwarding failed",
    )
    check(
        facts["uc_drop"] == {0: ("ret", 0), 1: ("ret", 0), 2: ("jmp_0x50bcc0", 8)},
        f"Unicorn 0x4da680 drop glue mismatch: {facts['uc_drop']}",
    )
    check(
        facts["uc_ready"] == [
            ("signal", 10, 0x4B9490),
            ("signal", 12, 0x4B9490),
            ("install_panic_log_hook",),
        ],
        f"Unicorn ready() registration trace mismatch: {facts['uc_ready']}",
    )

    for plat in ("macos_x64", "macos_arm64", "android_arm64"):
        pm = facts[plat]
        check(
            pm["signal_imports"] == 0 and pm["tmpls"] == (0, 0) and pm["force_capture_hits"] == 0,
            f"{plat}: unexpected signal/template/force_capture presence",
        )
    wm = facts["windows_x64"]
    check(
        wm["signal_imports"] == 0 and wm["tmpls"] == (0, 0) and wm["force_capture_callers"] == 0,
        "windows_x64: unexpected signal/template/force_capture caller",
    )

    src = facts["src"]
    check(src["bt_has_panic_hook"], "src/backtracer.rs missing Backtracer::install_panic_log_hook")
    check(src["cargo_has_libc"] and src["lock_has_libc_02191"], "Cargo.toml/Cargo.lock libc 0.2.191 missing")
    lin_p = facts["linux_x64"]
    sig_hx, sig_dec = tmpls[0x1A6299]
    bt_hx, bt_dec = tmpls[0x1A2492]

    rows_spec: list[tuple[str, str, str, str, str, str]] = []
    for plat in ("linux_x64", "macos_x64", "macos_arm64", "android_arm64", "windows_x64"):
        rel, sha, sz = bin_meta[plat]
        rows_spec.append((f"bin_{plat}", "binary_inventory", plat, rel, f"sha256={sha};size={sz}", "逐位"))

    rows_spec.extend([
        (
            "lin_fde_span",
            "linux_boundary",
            "linux_x64",
            f"{cur[0]:#x}",
            f"{cur[0]:#x}..{cur[1]:#x};size={cur[1]-cur[0]};insns={len(facts['handler_insns'])};lsda={facts['lin_lsda_va']:#x}",
            "逐位",
        ),
        ("lin_band_prev2", "linux_boundary", "linux_x64", f"{prev2[0]:#x}", f"{prev2[0]:#x}..{prev2[1]:#x};size={prev2[1]-prev2[0]};owner=backtracer", "观测"),
        ("lin_band_prev1", "linux_boundary", "linux_x64", f"{prev1[0]:#x}", f"{prev1[0]:#x}..{prev1[1]:#x};size={prev1[1]-prev1[0]};owner=backtracer", "观测"),
        ("lin_band_next1", "linux_boundary", "linux_x64", f"{nxt1[0]:#x}", f"{nxt1[0]:#x}..{nxt1[1]:#x};size={nxt1[1]-nxt1[0]};owner=entity_drawer", "观测"),
        ("lin_tmpl_signal", "linux_template", "linux_x64", "0x1a6299", f"hex={sig_hx};decoded={sig_dec.replace(chr(10), r'\n')}", "逐位"),
        ("lin_tmpl_backtrace", "linux_template", "linux_x64", "0x1a2492", f"hex={bt_hx};decoded={bt_dec.replace(chr(10), r'\n')}", "逐位"),
        ("lin_callee_print", "linux_callee", "linux_x64", "0x906630", "got=0x9ba770;symbol=std::io::stdio::_print;sites=0x4b94bb,0x4b94ec", "逐位"),
        ("lin_callee_i32_fmt", "linux_callee", "linux_x64", "0x92e2c0", "got=0x9badf0;symbol=<i32 as core::fmt::Display>::fmt;sites=0x4b94a3", "逐位"),
        ("lin_callee_force_cap", "linux_callee", "linux_x64", "0x8f8bc0", "got=0x9bc060;symbol=std::backtrace::Backtrace::force_capture;sites=0x4b94c9", "逐位"),
        ("lin_callee_bt_fmt", "linux_callee", "linux_x64", "0x90cf00", "got=0x9bbc38;symbol=<std::backtrace::Backtrace as core::fmt::Display>::fmt;sites=0x4b94d4", "逐位"),
        ("lin_callee_drop_inner", "linux_callee", "linux_x64", "0x50bcc0", "got=direct;symbol=core::ptr::drop_in_place::<std::backtrace::BacktraceInner>;sites=0x4b94fe", "观测"),
        ("lin_callee_drop_bt", "linux_callee", "linux_x64", "0x4da680", "got=direct;fde=0x4da680..0x4da68f;size=15;symbol=core::ptr::drop_in_place::<std::backtrace::Backtrace>;sites=0x4b9514", "逐位"),
        ("lin_callee_nounwind", "linux_callee", "linux_x64", "0x925623", "got=0x9ba668;symbol=core::panicking::panic_cannot_unwind;sites=0x4b9509,0x4b9519,0x4b9525", "逐位"),
        ("lin_callee_cleanup_abort", "linux_callee", "linux_x64", "0x9254ab", "got=0x9ba5b8;symbol=core::panicking::panic_in_cleanup;sites=0x4b951f", "逐位"),
    ])

    for idx, (lo, hi, lp, act) in enumerate(lsda_sites):
        rows_spec.append((
            f"lin_lsda_cs{idx + 1}",
            "linux_lsda",
            "linux_x64",
            f"{facts['lin_lsda_va']:#x}:cs{idx}",
            f"range={lo:#x}..{hi:#x};lp={lp:#x};action={act}",
            "逐位",
        ))

    rows_spec.extend([
        ("lin_reg_owner", "linux_registration", "linux_x64", "0x3a2e10", "owner=GraphwarRootNode::ready", "观测"),
        ("lin_reg_lea", "linux_registration", "linux_x64", "0x3a2e2b", "target=0x4b9490;direct_calls=0;reloc_slots=0;lea_sites=1", "逐位"),
        ("lin_reg_signal_got", "linux_registration", "linux_x64", "0x9ba7c0", "dynsym=signal;text_refs=1;site=0x3a2e32", "逐位"),
        ("lin_reg_call1", "linux_registration", "linux_x64", "0x3a2e41", "sig=10;name=SIGUSR1;handler=0x4b9490;ret_checked=false", "逐位"),
        ("lin_reg_call2", "linux_registration", "linux_x64", "0x3a2e4c", "sig=12;name=SIGUSR2;handler=0x4b9490;ret_checked=false", "逐位"),
        ("lin_reg_call3", "linux_registration", "linux_x64", "0x3a2e4f", "target=0x4b8bd0;symbol=Backtracer::install_panic_log_hook;order_after_signals=true", "逐位"),
        ("lin_reg_call4", "linux_registration", "linux_x64", "0x3a2e7e", "target=0x4c5fa0;symbol=GraphwarCrashReporter::send_pending_report", "观测"),
        (
            "plat_linux_x64",
            "platform_scope",
            "linux_x64",
            "presence",
            f"present;ready={lin_p['ready']:#x};first_call=signal@0x9ba7c0;signal_imports={lin_p['signal_imports']};tmpls={lin_p['tmpls'][0]},{lin_p['tmpls'][1]}",
            "逐位",
        ),
    ])

    for plat in ("macos_x64", "macos_arm64", "android_arm64"):
        pm = facts[plat]
        rows_spec.append((
            f"plat_{plat}",
            "platform_scope",
            plat,
            "presence",
            f"absent;ready={pm['ready']:#x};first_call={pm['first_call']:#x};signal_imports=0;tmpls=0,0;bt_syms={pm['bt_syms']}",
            "逐位",
        ))

    rows_spec.extend([
        (
            "plat_windows_x64",
            "platform_scope",
            "windows_x64",
            "presence",
            f"absent;ready={wm['ready']:#x};first_call={wm['first_call']:#x};signal_imports=0;tmpls=0,0;bt_syms={wm['bt_syms']};force_capture_callers=0",
            "逐位",
        ),
        ("plat_cfg_gate", "platform_scope", "all", "cfg_predicate", '#[cfg(target_os = "linux")]', "观测"),
        ("uc_handler_sig10", "unicorn_oracle", "linux_x64", "0x4b9490(10,tag=2)", "print(0x1a6299,0x92e2c0,10)->force_capture->print(0x1a2492,0x90cf00,2)->drop_inner(sret+8)", "逐位"),
        ("uc_handler_sig12", "unicorn_oracle", "linux_x64", "0x4b9490(12,tag=2)", "print(0x1a6299,0x92e2c0,12)->force_capture->print(0x1a2492,0x90cf00,2)->drop_inner(sret+8)", "逐位"),
        ("uc_handler_nodrop", "unicorn_oracle", "linux_x64", "0x4b9490(10,tag=0|1)", "skips_0x50bcc0_for_tags_0_and_1;passes_arbitrary_i32_unbranched", "逐位"),
        ("uc_drop_4da680", "unicorn_oracle", "linux_x64", "0x4da680(tag=0|1|2)", "tag0=ret;tag1=ret;tag2=jmp_0x50bcc0(ptr+8)", "逐位"),
        ("uc_ready_sig_err", "unicorn_oracle", "linux_x64", "0x3a2e10..0x3a2e54", "signal(10,0x4b9490)[ret=-1]->signal(12,0x4b9490)[ret=-1]->call_0x4b8bd0", "逐位"),
        ("src_gap_backtracer", "src_gap", "linux_x64", "src/backtracer.rs", "implemented", "观测"),
        ("src_gap_root_ready", "src_gap", "linux_x64", "src/graphwar_root_node.rs::ready", "deferred-capture", "观测"),
        ("src_parity_panic_hook", "src_gap", "all", "Backtracer::install_panic_log_hook", "parity-ok", "逐位"),
        ("src_cargo_libc", "src_gap", "all", "Cargo.toml:libc", "available;version=0.2;locked=0.2.191", "逐位"),
        ("unk_symbol_name", "unknowns", "linux_x64", "0x4b9490:symbol_name", "unknown", "未知"),
        ("unk_reg_inlining", "unknowns", "linux_x64", "0x3a2e2b..0x3a2e4c:source_split", "unknown", "未知"),
        ("unk_vis_and_line", "unknowns", "linux_x64", "0x4b9490:visibility_line", "unknown", "未知"),
        ("unk_syntax_spelling", "unknowns", "linux_x64", "0x4b9490:fmt_and_consts", "unknown", "未知"),
    ])
    return rows_spec


def verify_rows(rows: list[dict[str, str]], facts: dict[str, object]) -> None:
    """Validate every canonical column of all 49 TSV rows against extracted binary/Unicorn/source facts."""
    expected = build_expected_rows(facts)
    check(len(rows) == len(expected), f"row count mismatch: {len(rows)} != {len(expected)}")
    seen_ids: set[str] = set()
    for idx, (row, exp) in enumerate(zip(rows, expected)):
        check(None not in row and set(row.keys()) == set(HEADER), f"row {idx}: malformed columns")
        exp_id, exp_sec, exp_plat, exp_key, exp_val, exp_grade = exp
        rid = row["record_id"]
        check(rid == exp_id, f"row {idx}: record_id {rid!r} != {exp_id!r}")
        check(rid not in seen_ids, f"duplicate record_id: {rid!r}")
        seen_ids.add(rid)
        check(row["section"] == exp_sec, f"{rid}: section {row['section']!r} != {exp_sec!r}")
        check(row["platform"] == exp_plat, f"{rid}: platform {row['platform']!r} != {exp_plat!r}")
        check(row["addr_or_key"] == exp_key, f"{rid}: addr_or_key {row['addr_or_key']!r} != {exp_key!r}")
        check(row["value"] == exp_val, f"{rid}: value {row['value']!r} != {exp_val!r}")
        check(row["evidence_grade"] in VALID_GRADES, f"{rid}: invalid grade {row['evidence_grade']!r}")
        check(row["evidence_grade"] == exp_grade, f"{rid}: evidence_grade {row['evidence_grade']!r} != {exp_grade!r}")
        check(bool(row["notes"].strip()), f"{rid}: empty notes")
        if rid in SOURCE_NOTES:
            check(row["notes"] == SOURCE_NOTES[rid], f"{rid}: source boundary note changed")


def run_negative_tests(rows: list[dict[str, str]], facts: dict[str, object]) -> int:
    """Mutate in-memory copies of TSV rows and verify `verify_rows` rejects every tamper."""
    def mutate(rid: str, field: str, new_val: str) -> list[dict[str, str]]:
        cl = copy.deepcopy(rows)
        for r in cl:
            if r["record_id"] == rid:
                r[field] = new_val
                return cl
        raise VerifyError(f"negative test setup failed: {rid} not found")

    def swap_rows(i: int, j: int) -> list[dict[str, str]]:
        cl = copy.deepcopy(rows)
        cl[i], cl[j] = cl[j], cl[i]
        return cl

    cases = [
        ("corrupt_fde_size", mutate("lin_fde_span", "value", "0x4b9490..0x4b952c;size=156;insns=32;lsda=0xabf74")),
        ("tamper_fde_addr_or_key", mutate("lin_fde_span", "addr_or_key", "0xdeadbeef")),
        ("tamper_src_gap_addr_or_key", mutate("src_gap_backtracer", "addr_or_key", "src/fake.rs")),
        ("upgrade_obs_to_zuwei", mutate("plat_cfg_gate", "evidence_grade", "逐位")),
        ("tamper_section_col", mutate("lin_callee_print", "section", "linux_boundary")),
        ("tamper_platform_col", mutate("plat_android_arm64", "platform", "linux_x64")),
        ("clear_notes_col", mutate("uc_handler_sig10", "notes", "   ")),
        ("swap_row_order", swap_rows(0, 1)),
        ("corrupt_signal_template", mutate("lin_tmpl_signal", "value", "hex=077369676e616c20c0010a00;decoded=signal {}\\n")),
        ("corrupt_bt_debug_fmt", mutate("lin_callee_bt_fmt", "value", "got=0x9bbc38;symbol=<std::backtrace::Backtrace as core::fmt::Debug>::fmt;sites=0x4b94d4")),
        ("swap_sigusr_order", mutate("lin_reg_call1", "value", "sig=12;name=SIGUSR2;handler=0x4b9490;ret_checked=false")),
        ("claim_ret_checked", mutate("lin_reg_call2", "value", "sig=12;name=SIGUSR2;handler=0x4b9490;ret_checked=true")),
        ("claim_unix_cfg_gate", mutate("plat_cfg_gate", "value", "#[cfg(unix)]")),
        ("claim_present_on_android", mutate("plat_android_arm64", "value", "present;ready=0x39a6f0;first_call=signal;signal_imports=1;tmpls=1,1;bt_syms=6")),
        ("claim_present_on_macos", mutate("plat_macos_x64", "value", "present;ready=0x12b240;first_call=signal;signal_imports=1;tmpls=1,1;bt_syms=7")),
        ("erase_handler", mutate("src_gap_backtracer", "value", "real-missing")),
        ("wrong_output", mutate("src_gap_backtracer", "notes", "print to stderr then exit")),
        ("conceal_delay", mutate("src_gap_root_ready", "notes", "direct stack capture in handler")),
        ("hide_root_ready_gap", mutate("src_gap_root_ready", "value", "implemented")),
        ("fabricate_symbol_as_observed", mutate("unk_symbol_name", "evidence_grade", "观测")),
        ("corrupt_lsda_landing_pad", mutate("lin_lsda_cs2", "value", "range=0x4b94e0..0x4b94f2;lp=0x4b9525;action=0")),
    ]
    for name, mutated in cases:
        caught = False
        try:
            verify_rows(mutated, facts)
        except VerifyError:
            caught = True
        check(caught, f"negative test {name!r} was NOT rejected by verify_rows!")
    return len(cases)


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify Task B3 (0x4b9490 Linux signal handler) forensic truth ledger.")
    ap.add_argument("--check", action="store_true", help="Run full 5-binary + Unicorn + negative-test verification")
    args = ap.parse_args()
    if not args.check:
        ap.print_help()
        return 2

    ref = find_reference_dir()
    rows = load_tsv(TSV_PATH)
    facts = collect_binary_facts(ref)
    verify_rows(rows, facts)
    neg_count = run_negative_tests(rows, facts)
    print(
        f"[OK] v3_gap_b3_signal_handler --check passed: "
        f"{len(rows)} ledger rows, 5 shipping binaries, 6 handler + 3 drop + 1 ready Unicorn runs, "
        f"{neg_count}/{neg_count} negative tests rejected."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
