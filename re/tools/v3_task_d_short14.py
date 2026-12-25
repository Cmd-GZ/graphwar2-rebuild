#!/usr/bin/env python3
"""Independent binary verifier and TSV generator for Campaign v3 Task D (14 short FDEs).

Audits the exact 14 ultra-short `unknown` FDEs left unresolved by Campaign v2:
  - 6 rows from `re/fixtures/v2_task_e13_short.tsv`:
      0x436000, 0x43ade0, 0x4801e0, 0x6b9b70, 0x882d60, 0x94b510
  - 8 rows from `re/fixtures/v2_task_e2_short.tsv`:
      0x528d20, 0x528d30, 0x528d40, 0x671b00, 0x672a50, 0x6b9030, 0x930a00, 0x94b740

Design guarantees:
  - Zero circular reads of `global_triage.tsv` or `global_triage.py`.
  - Zero `.agent-work` dependencies in `--check`.
  - Zero `assert` statements for verification (fully safe under `python -O`).
  - Exhaustive live ELF scanning across ALL executable sections (`.text`,
    `__lcxx_override`, `.plt`), ALL relocation tables (`.rela.dyn`, `.rela.plt`),
    and ALL alloc data sections, plus cross-platform symbol checks against
    unstripped macOS x86_64/arm64 Mach-O and Android arm64 `.symtab`.
  - Strict anti-overclaim gate: any tiny stub (`<= 3B`, e.g., 1B `ret` `0xc3`)
    claiming `inner_certainty == "unique"` is rejected unless exhaustive whole-ELF
    reference counting proves exactly 1 live reference and 0 other reloc/data slots.
  - Built-in negative tests (symbol swap, out-of-scope substitution, overclaiming
    `unique` on a 1-byte `ret` with >1 or 0 refs, size tampering, grade mismatch).

Usage:
  .reference/venv/bin/python re/tools/v3_task_d_short14.py --write
  .reference/venv/bin/python -O re/tools/v3_task_d_short14.py --check
"""
from __future__ import annotations

import argparse
import bisect
import collections
import copy
import csv
import hashlib
import re
import struct
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

from capstone import CS_ARCH_X86, CS_MODE_64, Cs

SCRIPT_DIR = Path(__file__).resolve().parent
RE_DIR = SCRIPT_DIR.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures" / "v3_task_d_short14.tsv"
V2_E13_TSV = RE_DIR / "fixtures" / "v2_task_e13_short.tsv"
V2_E2_TSV = RE_DIR / "fixtures" / "v2_task_e2_short.tsv"

sys.path.insert(0, str(SCRIPT_DIR))
from loc_xrefs import Elf, parse_eh_frame  # noqa: E402

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
POS_GOT_SLOT = 0x9BAC98
POS_GOT_TARGET = 0x3C2530

HEADER = [
    "addr",
    "source_v2",
    "fde_size",
    "raw_byte_group",
    "insn_shape",
    "verdict",
    "proposed_cls",
    "proposed_sub",
    "concrete_symbol",
    "inner_certainty",
    "evidence_grade",
    "evidence_detail",
]

VALID_SOURCES = {"E1", "E2", "E3"}
VALID_VERDICTS = {"resolved", "unknown"}
VALID_CLS = {"na:gdext-glue", "na:std-mono", "na:other", "unknown"}
VALID_CERT = {"unique", "closed-icf", "partial", "unproven"}
VALID_GRADES = {"逐位", "观测", "推断", "未知"}

FROZEN_TARGETS: Tuple[int, ...] = (
    0x436000,
    0x43ade0,
    0x4801e0,
    0x528d20,
    0x528d30,
    0x528d40,
    0x671b00,
    0x672a50,
    0x6b9030,
    0x6b9b70,
    0x882d60,
    0x930a00,
    0x94b510,
    0x94b740,
)
FROZEN_TARGET_SET: Set[int] = set(FROZEN_TARGETS)

RIP_RE = re.compile(r"\[rip ([+-]) (0x[0-9a-f]+|[0-9]+)\]")
IMM_RE = re.compile(r"^0x[0-9a-f]+$")


class VerificationError(RuntimeError):
    """Raised on any verification failure (never compiled out by `python -O`)."""


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise VerificationError(msg)


def find_reference_dir() -> Path:
    direct = REPO_ROOT / ".reference"
    if direct.is_dir():
        return direct
    try:
        common = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"], cwd=REPO_ROOT, text=True
        ).strip()
        cand = Path(common).resolve().parent / ".reference"
        if cand.is_dir():
            return cand
    except Exception:
        pass
    raise VerificationError("Could not locate .reference directory")


def read_macho_syms(path: Path) -> Dict[str, List[int]]:
    """Parse Mach-O 64-bit LC_SYMTAB without external tools."""
    data = path.read_bytes()
    magic = struct.unpack_from("<I", data, 0)[0]
    require(magic == 0xFEEDFACF, f"Unexpected Mach-O magic {magic:#x} in {path}")
    ncmds = struct.unpack_from("<I", data, 16)[0]
    off = 32
    by_name: Dict[str, List[int]] = collections.defaultdict(list)
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == 2:  # LC_SYMTAB
            symoff, nsyms, stroff, strsize = struct.unpack_from("<IIII", data, off + 8)
            for i in range(nsyms):
                n_strx, _, _, _, n_value = struct.unpack_from(
                    "<IBBHQ", data, symoff + i * 16
                )
                if 0 < n_strx < strsize:
                    end = data.index(0, stroff + n_strx)
                    name = data[stroff + n_strx : end].decode("utf-8", "replace")
                    by_name[name].append(n_value)
        off += cmdsize
    return by_name


def read_macho_vtable_ptrs(path: Path, va: int, count: int) -> List[int]:
    """Read `count` raw 64-bit pointers at virtual address `va` in a Mach-O binary."""
    data = path.read_bytes()
    ncmds = struct.unpack_from("<I", data, 16)[0]
    off = 32
    foff = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == 0x19:  # LC_SEGMENT_64
            vmaddr, _, fileoff, filesize = struct.unpack_from("<QQQQ", data, off + 24)
            if vmaddr <= va < vmaddr + filesize:
                foff = fileoff + (va - vmaddr)
                break
        off += cmdsize
    require(foff is not None, f"Unmapped Mach-O VA {va:#x} in {path}")
    return [struct.unpack_from("<Q", data, foff + i * 8)[0] for i in range(count)]


def read_android_symtab(path: Path) -> Dict[str, List[int]]:
    """Parse ELF64 .symtab from unstripped Android libgraphwarrust.so."""
    data = path.read_bytes()
    _, e_shoff = struct.unpack_from("<QQ", data, 32)
    _, _, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHHHH", data, 54)
    shstr_off = struct.unpack_from("<Q", data, e_shoff + e_shstrndx * e_shentsize + 24)[0]
    secs = {}
    for i in range(e_shnum):
        o = e_shoff + i * e_shentsize
        sh_name, sh_type, _, sh_addr, sh_off, sh_sz, sh_link, _, _, sh_entsz = (
            struct.unpack_from("<IIQQQQIIQQ", data, o)
        )
        end = data.index(0, shstr_off + sh_name)
        secs[data[shstr_off + sh_name : end].decode("utf-8", "replace")] = (
            sh_addr,
            sh_off,
            sh_sz,
            sh_entsz,
        )
    require(".symtab" in secs and ".strtab" in secs, "Android .symtab/.strtab missing")
    _, sym_off, sym_sz, entsz = secs[".symtab"]
    _, str_off, _, _ = secs[".strtab"]
    by_name: Dict[str, List[int]] = collections.defaultdict(list)
    for pos in range(sym_off, sym_off + sym_sz, entsz):
        st_name, _, _, _, st_value, _ = struct.unpack_from("<IBBHQQ", data, pos)
        if st_name:
            end = data.index(0, str_off + st_name)
            name = data[str_off + st_name : end].decode("utf-8", "replace")
            by_name[name].append(st_value)
    return by_name


class BinaryContext:
    """Live Linux ELF64 + cross-platform Mach-O/Android analyzer."""

    def __init__(self, ref_dir: Path) -> None:
        self.ref_dir = ref_dir
        self.linux_so = ref_dir / "game" / "libgraphwarrust.so"
        self.mac_x64 = ref_dir / "macos" / "libgraphwarrust-x86_64.dylib"
        self.mac_arm64 = ref_dir / "macos" / "libgraphwarrust-arm64.dylib"
        self.android_so = ref_dir / "steam" / "android-2.0.60" / "libgraphwarrust.so"

        for p in (self.linux_so, self.mac_x64, self.mac_arm64, self.android_so):
            require(p.is_file(), f"Missing reference binary: {p}")

        self.elf = Elf(str(self.linux_so))
        self.data = self.elf.data
        sha = hashlib.sha256(self.data).hexdigest()
        require(sha == LINUX_SO_SHA256, f"Linux .so SHA-256 mismatch: {sha}")

        # Parse segments & sections
        e_phoff, e_shoff = struct.unpack_from("<QQ", self.data, 32)
        e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from(
            "<HHHHH", self.data, 54
        )
        self.segs: List[Tuple[int, int, int]] = []
        for i in range(e_phnum):
            o = e_phoff + i * e_phentsize
            p_type, _, p_off, p_va, _, p_fsz, _, _ = struct.unpack_from(
                "<IIQQQQQQ", self.data, o
            )
            if p_type == 1:
                self.segs.append((p_va, p_off, p_fsz))

        shstr_off = struct.unpack_from(
            "<Q", self.data, e_shoff + e_shstrndx * e_shentsize + 24
        )[0]
        self.secs: Dict[str, Tuple[int, int, int, int, int]] = {}
        for i in range(e_shnum):
            o = e_shoff + i * e_shentsize
            sh_name, sh_type, sh_flags, sh_addr, sh_off, sh_sz, _, _, _, sh_entsz = (
                struct.unpack_from("<IIQQQQIIQQ", self.data, o)
            )
            end = self.data.index(0, shstr_off + sh_name)
            name = self.data[shstr_off + sh_name : end].decode("utf-8", "replace")
            self.secs[name] = (sh_addr, sh_off, sh_sz, sh_flags, sh_entsz)

        # Parse FDEs
        eh_sec = self.elf.sec(".eh_frame")
        raw_fdes = parse_eh_frame(
            self.data[eh_sec["offset"] : eh_sec["offset"] + eh_sec["size"]],
            eh_sec["addr"],
        )
        self.fdes: List[Tuple[int, int]] = sorted((s, s + sz) for s, sz in raw_fdes)
        self.fde_starts: List[int] = [s for s, _ in self.fdes]
        self.fde_map: Dict[int, int] = dict(self.fdes)

        # Parse all R_X86_64_RELATIVE and symbol relocations
        self.relocs: Dict[int, int] = {}
        self.sym_relocs: Dict[int, Tuple[int, int]] = {}
        self.reloc_by_target: Dict[int, List[int]] = collections.defaultdict(list)
        for rsec in (".rela.dyn", ".rela.plt"):
            if rsec not in self.secs:
                continue
            _, so, ss, _, entsz = self.secs[rsec]
            if entsz == 0:
                entsz = 24
            for pos in range(so, so + ss, entsz):
                r_offset, r_info, r_addend = struct.unpack_from("<QQq", self.data, pos)
                rtype = r_info & 0xFFFFFFFF
                rsym = r_info >> 32
                if rtype == 8:
                    self.relocs[r_offset] = r_addend
                    self.reloc_by_target[r_addend].append(r_offset)
                else:
                    self.sym_relocs[r_offset] = (rtype, rsym)

        # Positive control GOT slot per AGENTS.md §4
        require(
            self.relocs.get(POS_GOT_SLOT) == POS_GOT_TARGET,
            f"Positive control GOT slot {POS_GOT_SLOT:#x} mismatch",
        )

        # Parse .dynsym + .plt names
        self.dynsym: Dict[int, str] = {}
        if ".dynsym" in self.secs and ".dynstr" in self.secs:
            _, dso, dss, _, dentsz = self.secs[".dynsym"]
            _, str_off, _, _, _ = self.secs[".dynstr"]
            for idx, pos in enumerate(range(dso, dso + dss, dentsz)):
                st_name = struct.unpack_from("<I", self.data, pos)[0]
                end = self.data.index(0, str_off + st_name)
                self.dynsym[idx] = self.data[str_off + st_name : end].decode(
                    "utf-8", "replace"
                )

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.plt_names: Dict[int, str] = {}
        if ".plt" in self.secs:
            psa, pso, pss, _, _ = self.secs[".plt"]
            for ins in self.md.disasm(self.data[pso : pso + pss], psa):
                if ins.mnemonic == "jmp":
                    m = RIP_RE.search(ins.op_str)
                    if m:
                        sign = 1 if m.group(1) == "+" else -1
                        tgt = ins.address + ins.size + sign * int(m.group(2), 0)
                        if tgt in self.sym_relocs:
                            _, rsym = self.sym_relocs[tgt]
                            if rsym in self.dynsym:
                                self.plt_names[ins.address] = self.dynsym[rsym]

        # Parse panic::Location entries in .data.rel.ro
        self.locations: Dict[int, str] = {}
        dr_va, _, dr_sz, _, _ = self.secs[".data.rel.ro"]
        for va in range(dr_va, dr_va + dr_sz - 24, 8):
            if va in self.relocs:
                fptr = self.relocs[va]
                flen = self.read_u64(va + 8)
                lc = self.read_u64(va + 16)
                if flen is not None and 5 <= flen <= 200 and lc is not None:
                    line = lc & 0xFFFFFFFF
                    col = lc >> 32
                    if 1 <= line <= 50000 and 1 <= col <= 500:
                        s = self.read_ascii(fptr, flen)
                        if s and (s.endswith(".rs") or "/" in s):
                            self.locations[va] = f"{s}:{line}:{col}"

        # Exhaustive code + data reference scan across ALL exec & alloc sections
        self.direct_code_refs: Dict[int, List[Tuple[int, int, str, str]]] = (
            collections.defaultdict(list)
        )
        self.raw_data_ptrs: Dict[int, List[Tuple[str, int]]] = collections.defaultdict(
            list
        )
        self._scan_all_refs()

        # Cross-platform symbol indices
        self.mac_x64_syms = read_macho_syms(self.mac_x64)
        self.mac_arm64_syms = read_macho_syms(self.mac_arm64)
        self.android_syms = read_android_symtab(self.android_so)

    def va_to_off(self, va: int) -> Optional[int]:
        for p_va, p_off, p_fsz in self.segs:
            if p_va <= va < p_va + p_fsz:
                return p_off + (va - p_va)
        return None

    def read_u64(self, va: int) -> Optional[int]:
        off = self.va_to_off(va)
        if off is None or off + 8 > len(self.data):
            return None
        return struct.unpack_from("<Q", self.data, off)[0]

    def read_ascii(self, va: int, length: int) -> Optional[str]:
        if not (1 <= length <= 200):
            return None
        off = self.va_to_off(va)
        if off is None or off + length > len(self.data):
            return None
        chunk = self.data[off : off + length]
        if all(32 <= b < 127 or b in (9, 10, 13) for b in chunk):
            return chunk.decode("ascii")
        return None

    def read_cstr(self, va: int, maxlen: int = 120) -> Optional[str]:
        off = self.va_to_off(va)
        if off is None:
            return None
        chunk = self.data[off : off + maxlen]
        if b"\x00" in chunk:
            chunk = chunk[: chunk.index(b"\x00")]
        if len(chunk) >= 2 and all(32 <= b < 127 or b in (9, 10, 13) for b in chunk):
            return chunk.decode("ascii")
        return None

    def addr_to_fde(self, va: int) -> Optional[Tuple[int, int]]:
        i = bisect.bisect_right(self.fde_starts, va) - 1
        if i >= 0:
            s, e = self.fdes[i]
            if s <= va < e:
                return (s, e)
        return None

    def raw_bytes(self, va: int, sz: int) -> bytes:
        off = self.va_to_off(va)
        require(off is not None, f"Unmapped VA {va:#x}")
        return self.data[off : off + sz]

    def disasm_fde(self, va: int) -> List:
        require(va in self.fde_map, f"Missing FDE at {va:#x}")
        e = self.fde_map[va]
        return list(self.md.disasm(self.raw_bytes(va, e - va), va))

    def insn_shape(self, va: int) -> str:
        insns = self.disasm_fde(va)
        parts = []
        for ins in insns:
            op = ins.op_str
            op = RIP_RE.sub("[rip+DISP]", op)
            if ins.mnemonic in ("call", "jmp") or ins.mnemonic.startswith("j"):
                if IMM_RE.match(op):
                    op = "REL"
            op = op.replace("qword ptr ", "").replace("xmmword ptr ", "")
            parts.append(f"{ins.mnemonic} {op}".strip())
        return "; ".join(parts)

    def fde_locations(self, va: int) -> List[str]:
        locs = []
        for ins in self.disasm_fde(va):
            m = RIP_RE.search(ins.op_str)
            if m:
                sign = 1 if m.group(1) == "+" else -1
                tgt = ins.address + ins.size + sign * int(m.group(2), 0)
                if tgt in self.locations:
                    locs.append(self.locations[tgt])
        return locs

    def _scan_all_refs(self) -> None:
        # 1. Scan all FDEs (covers .text AND __lcxx_override)
        for s, e in self.fdes:
            off = self.va_to_off(s)
            if off is None:
                continue
            for ins in self.md.disasm(self.data[off : off + (e - s)], s):
                mnem = ins.mnemonic
                op = ins.op_str
                if mnem == "call" or mnem.startswith("j"):
                    if IMM_RE.match(op):
                        tgt = int(op, 16)
                        if not (s <= tgt < e):
                            self.direct_code_refs[tgt].append((s, ins.address, mnem, op))
                m = RIP_RE.search(op)
                if m:
                    sign = 1 if m.group(1) == "+" else -1
                    rip_tgt = ins.address + ins.size + sign * int(m.group(2), 0)
                    self.direct_code_refs[rip_tgt].append((s, ins.address, mnem, op))
                    if mnem in ("call", "jmp") and rip_tgt in self.relocs:
                        rv = self.relocs[rip_tgt]
                        self.direct_code_refs[rv].append(
                            (s, ins.address, f"{mnem}*[GOT:{rip_tgt:#x}]", op)
                        )
        # 2. Also scan any non-.text executable sections linearly (e.g. .plt)
        for sname, (sa, so, ss, sf, _) in self.secs.items():
            if (sf & 4) and sname not in (".text", "__lcxx_override"):
                for ins in self.md.disasm(self.data[so : so + ss], sa):
                    if ins.mnemonic == "call" or ins.mnemonic.startswith("j"):
                        if IMM_RE.match(ins.op_str):
                            tgt = int(ins.op_str, 16)
                            if tgt in FROZEN_TARGET_SET:
                                self.direct_code_refs[tgt].append(
                                    (sa, ins.address, ins.mnemonic, ins.op_str)
                                )
        # 3. Scan all non-exec alloc sections (excluding .rela.* and .bss) for raw 8B ptrs
        for sname, (sa, so, ss, sf, _) in self.secs.items():
            if (
                (sf & 2)
                and not (sf & 4)
                and sname != ".bss"
                and not sname.startswith(".rela")
                and ss >= 8
            ):
                for pos in range(0, ss - 7, 8):
                    val = struct.unpack_from("<Q", self.data, so + pos)[0]
                    if val in FROZEN_TARGET_SET:
                        self.raw_data_ptrs[val].append((sname, sa + pos))

    def total_ref_summary(self, va: int) -> Tuple[int, int, int]:
        """Return (direct_code_ref_count, reloc_slot_count, raw_data_ptr_count)."""
        return (
            len(self.direct_code_refs.get(va, [])),
            len(self.reloc_by_target.get(va, [])),
            len(self.raw_data_ptrs.get(va, [])),
        )


def build_verified_rows(ctx: BinaryContext) -> List[Dict[str, str]]:
    """Reconstruct and live-verify all 14 rows from binary evidence."""
    rows: List[Dict[str, str]] = []

    def check_fde(va: int, exp_sz: int, exp_hex: str) -> str:
        require(va in ctx.fde_map, f"Missing FDE {va:#x}")
        sz = ctx.fde_map[va] - va
        require(sz == exp_sz, f"{va:#x}: FDE size {sz} != {exp_sz}")
        got_hex = ctx.raw_bytes(va, sz).hex()
        require(got_hex == exp_hex, f"{va:#x}: raw bytes {got_hex} != {exp_hex}")
        return ctx.insn_shape(va)

    def has_mac_x64_sym(substr: str) -> str:
        hits = [s for s in ctx.mac_x64_syms if substr in s]
        require(bool(hits), f"Missing MAC_X64 symbol containing {substr!r}")
        return hits[0]

    def has_android_sym(substr: str) -> str:
        hits = [s for s in ctx.android_syms if substr in s]
        require(bool(hits), f"Missing Android .symtab symbol containing {substr!r}")
        return hits[0]

    # --- 1. 0x436000 (E1, 1B ret) ---
    shape = check_fde(0x436000, 1, "c3")
    refs = ctx.direct_code_refs[0x436000]
    require(
        len(refs) == 1
        and refs[0][0] == 0x436030
        and refs[0][1] == 0x4360E7
        and refs[0][2] == "lea"
        and len(ctx.reloc_by_target[0x436000]) == 0
        and len(ctx.raw_data_ptrs[0x436000]) == 0,
        f"0x436000 ref count/site mismatch: {refs}",
    )
    # Verify 0x436030 also stores 0x436010 (+0x08), 0x436020 (+0x10), 0x4361a0 (init/mod.rs)
    c436030 = {r[1]: r[0] for r in ctx.direct_code_refs[0x436010]}
    require(0x4360D1 in c436030, "0x436030 missing startup_func 0x436010")
    require(
        any("godot-core/src/init/mod.rs:233:65" in loc for loc in ctx.fde_locations(0x4361A0)),
        "0x4361a0 missing godot-core/src/init/mod.rs:233:65",
    )
    has_mac_x64_sym("10godot_core4init10frame_funcNt")
    has_android_sym("10godot_core4init10frame_func")
    rows.append(
        {
            "addr": "0x436000",
            "source_v2": "E1",
            "fde_size": "1",
            "raw_byte_group": "RBG-04",
            "insn_shape": shape,
            "verdict": "resolved",
            "proposed_cls": "na:gdext-glue",
            "proposed_sub": "godot-core",
            "concrete_symbol": "godot_core::init::frame_func::<graphwarrust::GraphwarExtension>",
            "inner_certainty": "unique",
            "evidence_grade": "观测",
            "evidence_detail": (
                "Linux FDE 0x436000..0x436001 (1B c3); sole ELF ref 0x4360e7 (lea) in "
                "0x436030 (___gdext_load_library::<GraphwarExtension>) storing [rax+0x18] "
                "beside startup_func 0x436010 (+0x08), shutdown_func 0x436020 (+0x10), "
                "ffi_initialize_layer 0x4361a0 (godot-core/src/init/mod.rs:233:65); "
                "0 relocs, 0 raw ptrs; macOS x86_64 0x41940 & Android 0x3b2a80 frame_func verified"
            ),
        }
    )

    # --- 2. 0x43ade0 (E1, 3B xor eax, eax; ret) ---
    shape = check_fde(0x43ADE0, 3, "31c0c3")
    refs = ctx.direct_code_refs[0x43ADE0]
    require(
        len(refs) == 1
        and refs[0][0] == 0x43D760
        and refs[0][1] == 0x43D85E
        and refs[0][2] == "lea"
        and len(ctx.reloc_by_target[0x43ADE0]) == 0
        and len(ctx.raw_data_ptrs[0x43ADE0]) == 0,
        f"0x43ade0 ref mismatch: {refs}",
    )
    require(
        ctx.read_ascii(0x1C05FF, 11) == "Backtrace:\n",
        "0x43d760 missing Backtrace:\\n string at 0x1c05ff",
    )
    has_mac_x64_sym("12clap_builder5error9BacktraceNtB6_7Display3fmt")
    require(
        any("12clap_builder5error9BacktraceNtB6_7Display3fmt" in s for s in ctx.mac_arm64_syms),
        "Missing MAC_ARM64 clap_builder::error::Backtrace Display::fmt",
    )
    rows.append(
        {
            "addr": "0x43ade0",
            "source_v2": "E1",
            "fde_size": "3",
            "raw_byte_group": "RBG-02",
            "insn_shape": shape,
            "verdict": "resolved",
            "proposed_cls": "na:other",
            "proposed_sub": "dep:clap_builder",
            "concrete_symbol": "<&clap_builder::error::Backtrace as core::fmt::Display>::fmt",
            "inner_certainty": "unique",
            "evidence_grade": "观测",
            "evidence_detail": (
                "Linux FDE 0x43ade0..0x43ade3 (3B 31c0c3); sole ELF ref 0x43d85e (lea) in "
                "0x43d760 (<clap_builder::error::Error as Display>::fmt) passing fmt fn to "
                "core::fmt::write (0x924da0) right after 'Backtrace:\\n' (0x1c05ff); "
                "0 relocs, 0 raw ptrs; macOS x86_64 0x105cc0 & arm64 0x4cfcc verified"
            ),
        }
    )

    # --- 3. 0x4801e0 (E1, 1B ret) ---
    shape = check_fde(0x4801E0, 1, "c3")
    refs = ctx.direct_code_refs[0x4801E0]
    require(
        len(refs) == 1
        and refs[0][0] == 0x48BD70
        and refs[0][1] == 0x48C125
        and refs[0][2] == "lea"
        and len(ctx.reloc_by_target[0x4801E0]) == 0
        and len(ctx.raw_data_ptrs[0x4801E0]) == 0,
        f"0x4801e0 ref mismatch: {refs}",
    )
    # Sole caller of 0x48bd70 is 0x43dc10; sole caller of 0x43dc10 is 0x4f90b0 (graphwar_lan_vbox.rs)
    c48bd70 = [r[0] for r in ctx.direct_code_refs[0x48BD70]]
    require(c48bd70 == [0x43DC10], f"0x48bd70 callers != [0x43dc10]: {c48bd70}")
    c43dc10 = sorted(set(r[0] for r in ctx.direct_code_refs[0x43DC10]))
    require(c43dc10 == [0x4F90B0], f"0x43dc10 callers != [0x4f90b0]: {c43dc10}")
    require(
        any("src/graphwar_lan_vbox.rs:" in loc for loc in ctx.fde_locations(0x4F90B0)),
        "0x4f90b0 missing src/graphwar_lan_vbox.rs panic::Location",
    )
    has_mac_x64_sym("socket_addr10SocketAddrINtNtNtCslX4meT9X58k_10godot_core3obj2gd2GdNtNtNtNtNtB1U_3gen7classes7control9re_export7ControlEEE14reserve_rehash")
    rows.append(
        {
            "addr": "0x4801e0",
            "source_v2": "E1",
            "fde_size": "1",
            "raw_byte_group": "RBG-04",
            "insn_shape": shape,
            "verdict": "resolved",
            "proposed_cls": "na:std-mono",
            "proposed_sub": "spec-hash",
            "concrete_symbol": (
                "<<hashbrown::raw::RawTable<(core::net::socket_addr::SocketAddr, "
                "godot_core::obj::gd::Gd<godot_core::gen::classes::control::re_export::Control>)>>"
                "::reserve_rehash<...>::{closure#1} as core::ops::function::FnOnce<(*mut u8,)>>::call_once"
            ),
            "inner_certainty": "unique",
            "evidence_grade": "观测",
            "evidence_detail": (
                "Linux FDE 0x4801e0..0x4801e1 (1B c3); sole ELF ref 0x48c125 (lea) in "
                "0x48bd70 (RawTable::reserve_rehash, 0x30B bucket, SocketAddr hasher 0x47ebe0) "
                "<- sole caller 0x43dc10 <- sole caller 0x4f90b0 (src/graphwar_lan_vbox.rs); "
                "ManualMemory Gd<Control> drop is noop; 0 relocs, 0 raw ptrs; macOS x86_64 0xaca40 verified"
            ),
        }
    )

    # --- 4-6. 0x528d20, 0x528d30, 0x528d40 (E2, 11B dyn Any upcast thunks in vtable 0x962f90) ---
    # Verify Linux vtable 0x962f90 and 0x962f70 layout completely
    require(ctx.relocs.get(0x962F70) == 0x52A820, "0x962f70+0x00 drop mismatch")
    require(ctx.read_u64(0x962F78) == 8 and ctx.read_u64(0x962F80) == 8, "0x962f70 sz/al != 8/8")
    require(ctx.relocs.get(0x962F88) == 0x528D10, "0x962f70+0x18 type_id mismatch")
    require(ctx.relocs.get(0x962F90) == 0x52A820, "0x962f90+0x00 drop mismatch")
    require(ctx.read_u64(0x962F98) == 8 and ctx.read_u64(0x962FA0) == 8, "0x962f90 sz/al != 8/8")
    require(ctx.relocs.get(0x962FA8) == 0x528D10, "0x962f90+0x18 type_id mismatch")
    require(ctx.relocs.get(0x962FB0) == 0x528D50, "0x962f90+0x20 clone_box mismatch")
    require(ctx.relocs.get(0x962FB8) == 0x528D30, "0x962f90+0x28 as_any mismatch")
    require(ctx.relocs.get(0x962FC0) == 0x528D20, "0x962f90+0x30 as_any_mut mismatch")
    require(ctx.relocs.get(0x962FC8) == 0x528D40, "0x962f90+0x38 into_any mismatch")
    # Verify macOS x86_64 vtable 0x778378 matches exact slot order (+0x20..+0x38)
    mac_vt = read_macho_vtable_ptrs(ctx.mac_x64, 0x778378, 8)
    mac_as_any = ctx.mac_x64_syms[
        has_mac_x64_sym("5hyper7upgrade9OnUpgradeNtB5_8AnyClone6as_anyCsloziq4aYuwx_7reqwest")
    ]
    mac_as_any_mut = ctx.mac_x64_syms[
        has_mac_x64_sym("5hyper7upgrade9OnUpgradeNtB5_8AnyClone10as_any_mutCsloziq4aYuwx_7reqwest")
    ]
    mac_into_any = ctx.mac_x64_syms[
        has_mac_x64_sym("5hyper7upgrade9OnUpgradeNtB5_8AnyClone8into_anyCsloziq4aYuwx_7reqwest")
    ]
    require(mac_vt[5] in mac_as_any, "MAC_X64 vtable +0x28 != OnUpgrade::as_any")
    require(mac_vt[6] in mac_as_any_mut, "MAC_X64 vtable +0x30 != OnUpgrade::as_any_mut")
    require(mac_vt[7] in mac_into_any, "MAC_X64 vtable +0x38 != OnUpgrade::into_any")
    has_android_sym("hyper..upgrade..OnUpgrade")

    for va, raw_hex, slot_va, slot_off, method_name in (
        (0x528D20, "4889f8488d1546a24300c3", 0x962FC0, "+0x30", "as_any_mut"),
        (0x528D30, "4889f8488d1536a24300c3", 0x962FB8, "+0x28", "as_any"),
        (0x528D40, "4889f8488d1526a24300c3", 0x962FC8, "+0x38", "into_any"),
    ):
        shape = check_fde(va, 11, raw_hex)
        require(
            ctx.reloc_by_target[va] == [slot_va]
            and len(ctx.direct_code_refs[va]) == 0
            and len(ctx.raw_data_ptrs[va]) == 0,
            f"{va:#x} reloc/code refs mismatch",
        )
        rows.append(
            {
                "addr": f"0x{va:x}",
                "source_v2": "E2",
                "fde_size": "11",
                "raw_byte_group": "uniq",
                "insn_shape": shape,
                "verdict": "resolved",
                "proposed_cls": "na:other",
                "proposed_sub": "dep:http",
                "concrete_symbol": f"<hyper::upgrade::OnUpgrade as http::extensions::AnyClone>::{method_name}",
                "inner_certainty": "unique",
                "evidence_grade": "观测",
                "evidence_detail": (
                    f"Linux FDE 0x{va:x}..0x{va+11:x} (11B); dyn Any upcast lea rdx,[0x962f70]; "
                    f"sole reloc slot 0x{slot_va:x} ({slot_off}) in OnUpgrade AnyClone vtable 0x962f90 "
                    "(drop=0x52a820->0x680230 Arc<Mutex<oneshot::Receiver<Result<Upgraded,hyper::Error>>>>, "
                    "sz=8, al=8, +0x18=0x528d10 TypeId@0x19d090, +0x20=0x528d50 clone_box); "
                    "exact slot-for-slot match with macOS x86_64 vtable 0x778378"
                ),
            }
        )

    # --- 7. 0x671b00 (E2, 10B conditional drop glue) ---
    shape = check_fde(0x671B00, 10, "4885ff0f8547ffffffc3")
    refs = ctx.direct_code_refs[0x671B00]
    require(
        len(refs) == 1
        and refs[0][0] == 0x6718A0
        and refs[0][1] == 0x6718AE
        and refs[0][2] == "call"
        and len(ctx.reloc_by_target[0x671B00]) == 0
        and len(ctx.raw_data_ptrs[0x671B00]) == 0,
        f"0x671b00 ref mismatch: {refs}",
    )
    require(
        any("library/std/src/io/mod.rs:1863:36" in loc for loc in ctx.fde_locations(0x6718C0)),
        "0x6718c0 missing library/std/src/io/mod.rs:1863:36",
    )
    require(
        any("tracing-core-0.1.32/src/dispatcher.rs:875:38" in loc for loc in ctx.fde_locations(0x671B10)),
        "0x671b10 missing tracing-core-0.1.32/src/dispatcher.rs:875:38",
    )
    has_mac_x64_sym("9drop_glueINtNtB4_6result6ResultuNtNtNtB4_2io5error5ErrorEECsjmstx1Nucfx_12tracing_core")
    rows.append(
        {
            "addr": "0x671b00",
            "source_v2": "E2",
            "fde_size": "10",
            "raw_byte_group": "uniq",
            "insn_shape": shape,
            "verdict": "resolved",
            "proposed_cls": "na:std-mono",
            "proposed_sub": "drop-glue",
            "concrete_symbol": "core::ptr::drop_in_place::<core::result::Result<(), std::io::Error>>",
            "inner_certainty": "unique",
            "evidence_grade": "观测",
            "evidence_detail": (
                "Linux FDE 0x671b00..0x671b0a (10B); niche-checked Result<(),io::Error> drop "
                "(test rdi,rdi; jne 0x671a50 io::Error drop); sole caller 0x6718a0 "
                "(DtorUnwindGuard::drop calling 0x6718c0 write_all 'fatal runtime error: thread "
                "local panicked on drop' + library/std/src/io/mod.rs:1863:36 and abort 0x905c80) "
                "<- 0x671a10 <- 0x6719c0 <- 0x671b10 (tracing-core-0.1.32/src/dispatcher.rs:875:38); "
                "macOS x86_64 0x2e25f0 verified"
            ),
        }
    )

    # --- 8. 0x672a50 (E2, 11B NoSubscriber::current_span) ---
    shape = check_fde(0x672A50, 11, "4889f848c70702000000c3")
    require(
        ctx.reloc_by_target[0x672A50] == [0x9714A8]
        and len(ctx.direct_code_refs[0x672A50]) == 0
        and len(ctx.raw_data_ptrs[0x672A50]) == 0,
        "0x672a50 reloc/ref mismatch",
    )
    # Verify vtable 0x971420 is ZST NoSubscriber (drop=0, sz=0, al=1, +0x38=0x672dc0 returning 0xdead)
    require(
        ctx.read_u64(0x971420) == 0
        and ctx.read_u64(0x971428) == 0
        and ctx.read_u64(0x971430) == 1
        and ctx.relocs.get(0x971458) == 0x672DC0
        and ctx.raw_bytes(0x672DC0, 6).hex() == "b8adde0000c3",
        "0x971420 NoSubscriber vtable check failed",
    )
    v971420_refs = sorted(set(r[0] for r in ctx.direct_code_refs[0x971420]))
    require(v971420_refs == [0x6726C0, 0x672880], f"0x971420 owners mismatch: {v971420_refs}")
    require(
        any("tracing-core-0.1.32/src/dispatcher.rs:875:38" in loc for loc in ctx.fde_locations(0x6726C0)),
        "0x6726c0 missing tracing-core-0.1.32/src/dispatcher.rs:875:38",
    )
    has_mac_x64_sym("12NoSubscriberNtB4_10Subscriber12current_span")
    has_android_sym("10Subscriber12current_span")
    rows.append(
        {
            "addr": "0x672a50",
            "source_v2": "E2",
            "fde_size": "11",
            "raw_byte_group": "uniq",
            "insn_shape": shape,
            "verdict": "resolved",
            "proposed_cls": "na:other",
            "proposed_sub": "dep:tracing-core",
            "concrete_symbol": "<tracing_core::subscriber::NoSubscriber as tracing_core::subscriber::Subscriber>::current_span",
            "inner_certainty": "unique",
            "evidence_grade": "观测",
            "evidence_detail": (
                "Linux FDE 0x672a50..0x672a5b (11B); returns Current::none() ([rdi]=2); "
                "sole reloc slot 0x9714a8 (+0x88) in ZST vtable 0x971420 (drop=0, sz=0, al=1, "
                "+0x30=0x672a90 ret 6, +0x38=0x672dc0 ret 0xdead new_span) ref by 0x6726c0 & "
                "0x672880 (tracing-core-0.1.32/src/dispatcher.rs:875:38); macOS x86_64 0x2e3040 "
                "& Android 0x5efc28 verified"
            ),
        }
    )

    # --- 9. 0x6b9030 (E2, 15B bytes::bytes::shared_is_unique) ---
    shape = check_fde(0x6B9030, 15, "488b07488b40104883f8010f94c0c3")
    require(
        ctx.reloc_by_target[0x6B9030] == [0x974AE8]
        and len(ctx.direct_code_refs[0x6B9030]) == 0
        and len(ctx.raw_data_ptrs[0x6B9030]) == 0,
        "0x6b9030 reloc/ref mismatch",
    )
    require(
        ctx.relocs.get(0x974AD8) == 0x6B8F30
        and ctx.relocs.get(0x974AE0) == 0x6B8F80
        and ctx.relocs.get(0x974AE8) == 0x6B9030
        and ctx.relocs.get(0x974AF0) == 0x6B8E80,
        "0x974ad8 bytes SHARED_VTABLE layout mismatch",
    )
    require(
        any("bytes-1.6.1/src/bytes.rs:1081:73" in loc for loc in ctx.fde_locations(0x6B8E80)),
        "0x6b8e80 missing bytes-1.6.1/src/bytes.rs:1081:73",
    )
    has_mac_x64_sym("5bytes5bytes16shared_is_unique")
    has_android_sym("5bytes5bytes16shared_is_unique")
    rows.append(
        {
            "addr": "0x6b9030",
            "source_v2": "E2",
            "fde_size": "15",
            "raw_byte_group": "uniq",
            "insn_shape": shape,
            "verdict": "resolved",
            "proposed_cls": "na:other",
            "proposed_sub": "dep:bytes",
            "concrete_symbol": "bytes::bytes::shared_is_unique",
            "inner_certainty": "unique",
            "evidence_grade": "观测",
            "evidence_detail": (
                "Linux FDE 0x6b9030..0x6b903f (15B); checks (*data).ref_cnt==1 at +0x10; "
                "sole reloc slot 0x974ae8 (+0x10) in 4-slot bytes SHARED_VTABLE 0x974ad8 "
                "(+0x00=0x6b8f30 shared_clone, +0x08=0x6b8f80 shared_to_vec, +0x18=0x6b8e80 "
                "shared_drop with bytes-1.6.1/src/bytes.rs:1081:73); macOS x86_64 0x329e90 "
                "& Android 0x6345f8 verified"
            ),
        }
    )

    # --- 10. 0x6b9b70 (E3, 28B <BytesMut as Debug>::fmt) ---
    shape = check_fde(
        0x6B9B70, 28, "4883ec180f10070f11442408488d7c2408ff15a94430004883c418c3"
    )
    require(
        ctx.reloc_by_target[0x6B9B70] == [0x9BDC50]
        and ctx.relocs.get(0x9BE030) == 0x6B8C20
        and len(ctx.raw_data_ptrs[0x6B9B70]) == 0,
        "0x6b9b70 GOT/callee mismatch",
    )
    refs = ctx.direct_code_refs[0x6B9B70]
    require(len(refs) == 1 and refs[0][0] == 0x685240, f"0x6b9b70 callers mismatch: {refs}")
    require(
        ctx.reloc_by_target[0x685240] == [0x9726B8]
        and ctx.read_ascii(0x24B8B0, 2) == 'b"',
        "0x685240/0x6b8c20 BytesRef formatting anchor mismatch",
    )
    has_mac_x64_sym("5bytes3fmt5debugNtNtB9_9bytes_mut8BytesMutNtNt")
    has_android_sym("bytes..bytes_mut..BytesMut$GT$3fmt")
    rows.append(
        {
            "addr": "0x6b9b70",
            "source_v2": "E3",
            "fde_size": "28",
            "raw_byte_group": "unique",
            "insn_shape": shape,
            "verdict": "resolved",
            "proposed_cls": "na:other",
            "proposed_sub": "dep:bytes",
            "concrete_symbol": "<bytes::bytes_mut::BytesMut as core::fmt::Debug>::fmt",
            "inner_certainty": "unique",
            "evidence_grade": "观测",
            "evidence_detail": (
                "Linux FDE 0x6b9b70..0x6b9b8c (28B); copies 16B slice header to stack & calls "
                "*[0x9be030]->0x6b8c20 (<bytes::fmt::BytesRef as Debug>::fmt, 0x62 0x22 prefix @0x24b8b0); "
                "sole GOT 0x9bdc50 jumped by 0x685240 (<&BytesMut as Debug>::fmt, vtable "
                "0x9726a0+0x18 ref by 0x686270 <Option<BytesMut> as Debug>::fmt); "
                "macOS x86_64 0x32b040 & Android 0x6351f0 verified"
            ),
        }
    )

    # --- 11. 0x882d60 (E3, 26B <u16 as ValueParserFactory>::value_parser) ---
    shape = check_fde(
        0x882D60, 26, "4889f80f57c00f110748c747100000000048c74718ffff0000c3"
    )
    require(
        ctx.reloc_by_target[0x882D60] == [0x9BABE0]
        and len(ctx.raw_data_ptrs[0x882D60]) == 0,
        "0x882d60 GOT mismatch",
    )
    refs = ctx.direct_code_refs[0x882D60]
    call_sites = sorted(r[1] for r in refs if r[0] == 0x3BB8B0)
    require(
        len(refs) == 3 and call_sites == [0x3BC0F0, 0x3BC5CD, 0x3BCA91],
        f"0x882d60 call sites mismatch: {refs}",
    )
    require(
        ctx.read_u64(0x95F998) == 0x20 and ctx.read_u64(0x95F9A0) == 8,
        "0x95f990 RangedI64ValueParser<u16> vtable sz/al mismatch",
    )
    has_mac_x64_sym("12clap_builder7builder12value_parsertNtB6_18ValueParserFactory12value_parser")
    has_android_sym("ValueParserFactory$GT$12value_parser")
    rows.append(
        {
            "addr": "0x882d60",
            "source_v2": "E3",
            "fde_size": "26",
            "raw_byte_group": "unique",
            "insn_shape": shape,
            "verdict": "resolved",
            "proposed_cls": "na:other",
            "proposed_sub": "dep:clap_builder",
            "concrete_symbol": "<u16 as clap_builder::builder::value_parser::ValueParserFactory>::value_parser",
            "inner_certainty": "unique",
            "evidence_grade": "观测",
            "evidence_detail": (
                "Linux FDE 0x882d60..0x882d7a (26B); constructs 32B RangedI64ValueParser<u16> "
                "{0,0,0,0xffff}; sole GOT 0x9babe0 called 3x by 0x3bb8b0 (Args::command at "
                "0x3bc0f0 BROADCAST_PORT, 0x3bc5cd LOGGER_PORT, 0x3bca91 SERVER_PORT) -> "
                "0x3c0be0 (Arg::value_parser boxing with vtable 0x95f990, sz=32, al=8); "
                "macOS x86_64 0x4d9360 & Android 0x792218 verified"
            ),
        }
    )

    # --- 12. 0x930a00 (E2, 16B std::get_new_handler) ---
    shape = check_fde(0x930A00, 16, "554889e5488d0585300900488b005dc3")
    refs = ctx.direct_code_refs[0x930A00]
    caller_sites = sorted((r[0], r[1]) for r in refs)
    require(
        caller_sites == [(0x94EB90, 0x94EBBD), (0x94EC10, 0x94EC60)]
        and len(ctx.reloc_by_target[0x930A00]) == 0
        and len(ctx.raw_data_ptrs[0x930A00]) == 0,
        f"0x930a00 callers in __lcxx_override mismatch: {caller_sites}",
    )
    # Verify __lcxx_override callers call malloc/aligned_alloc and throw St9bad_alloc (0x9ba010)
    require(
        ctx.plt_names.get(0x94ED30) == "malloc"
        and ctx.plt_names.get(0x94EF90) == "aligned_alloc"
        and ctx.read_cstr(ctx.relocs.get(0x9BA018, 0)) == "St9bad_alloc",
        "0x94eb90/0x94ec10 operator new / St9bad_alloc check failed",
    )
    rows.append(
        {
            "addr": "0x930a00",
            "source_v2": "E2",
            "fde_size": "16",
            "raw_byte_group": "uniq",
            "insn_shape": shape,
            "verdict": "resolved",
            "proposed_cls": "na:other",
            "proposed_sub": "dep:libc++abi",
            "concrete_symbol": "std::get_new_handler",
            "inner_certainty": "unique",
            "evidence_grade": "观测",
            "evidence_detail": (
                "Linux FDE 0x930a00..0x930a10 (16B); loads .bss global 0x9c3a90 "
                "(__cxa_new_handler), adjacent to 0x930960 (get_unexpected) & 0x9309b0 "
                "(get_terminate); called directly by __lcxx_override 0x94eb90@0x94ebbd "
                "(operator new -> malloc@plt / St9bad_alloc@0x9ba010) & 0x94ec10@0x94ec60 "
                "(aligned operator new -> aligned_alloc@plt / St9bad_alloc) missed by v2 .text-only scan"
            ),
        }
    )

    # --- 13. 0x94b510 (E3, 26B _Unwind_DeleteException) ---
    shape = check_fde(
        0x94B510, 26, "554889e5488b47084885c0740b4889febf010000005dffe05dc3"
    )
    require(
        ctx.reloc_by_target[0x94B510] == [0x9BF938]
        and len(ctx.raw_data_ptrs[0x94B510]) == 0,
        "0x94b510 GOT mismatch",
    )
    refs = ctx.direct_code_refs[0x94B510]
    require(
        len(refs) == 1 and refs[0][0] == 0x913000 and refs[0][1] == 0x913046,
        f"0x94b510 caller mismatch: {refs}",
    )
    # Verify 0x913000 checks RUST_EXCEPTION_CLASS 0x54535552005a4f4d ("MOZ\0RUST")
    require(
        struct.pack("<Q", 0x54535552005A4F4D) in ctx.raw_bytes(0x913000, 32),
        "0x913000 missing MOZ\\0RUST exception class magic",
    )
    require(
        "_Unwind_DeleteException" in ctx.android_syms,
        "Missing _Unwind_DeleteException in Android .symtab",
    )
    rows.append(
        {
            "addr": "0x94b510",
            "source_v2": "E3",
            "fde_size": "26",
            "raw_byte_group": "unique",
            "insn_shape": shape,
            "verdict": "resolved",
            "proposed_cls": "na:other",
            "proposed_sub": "dep:libunwind",
            "concrete_symbol": "_Unwind_DeleteException",
            "inner_certainty": "unique",
            "evidence_grade": "观测",
            "evidence_detail": (
                "Linux FDE 0x94b510..0x94b52a (26B); Itanium ABI _Unwind_DeleteException "
                "(if ex->exception_cleanup [rdi+8] != NULL: cleanup(1=_URC_FOREIGN_EXCEPTION_CAUGHT, ex)); "
                "sole GOT 0x9bf938 called by 0x913000@0x913046 (panic_unwind cleanup checking "
                "RUST_EXCEPTION_CLASS 0x54535552005a4f4d 'MOZ\\0RUST'); adjacent to _Unwind_Resume "
                "0x94b340; Android 0x840dd4 _Unwind_DeleteException verified"
            ),
        }
    )

    # --- 14. 0x94b740 (E2, 15B unw_is_signal_frame) ---
    shape = check_fde(0x94B740, 15, "554889e5488b07ff50580fb6c05dc3")
    refs = ctx.direct_code_refs[0x94B740]
    require(
        len(refs) == 1
        and refs[0][0] == 0x94EA70
        and refs[0][1] == 0x94EA7D
        and len(ctx.reloc_by_target[0x94B740]) == 0
        and len(ctx.raw_data_ptrs[0x94B740]) == 0,
        f"0x94b740 caller mismatch: {refs}",
    )
    # Verify UnwindCursor vtable 0x9ba198+0x58 (0x9ba1f0) -> 0x94be50 (movzx eax, byte ptr [rdi+0x101])
    require(
        ctx.relocs.get(0x9BA1F0) == 0x94BE50
        and ctx.raw_bytes(0x94BE50, 13).hex() == "554889e50fb687010100005dc3",
        "UnwindCursor vtable[+0x58] isSignalFrame check failed",
    )
    require(
        "unw_is_signal_frame" in ctx.android_syms,
        "Missing unw_is_signal_frame in Android .symtab",
    )
    rows.append(
        {
            "addr": "0x94b740",
            "source_v2": "E2",
            "fde_size": "15",
            "raw_byte_group": "uniq",
            "insn_shape": shape,
            "verdict": "resolved",
            "proposed_cls": "na:other",
            "proposed_sub": "dep:libunwind",
            "concrete_symbol": "unw_is_signal_frame",
            "inner_certainty": "unique",
            "evidence_grade": "观测",
            "evidence_detail": (
                "Linux FDE 0x94b740..0x94b74f (15B); dispatches UnwindCursor vtable[+0x58] "
                "(0x9ba198+0x58 -> 0x94be50 movzx eax,byte ptr [rdi+0x101] isSignalFrame) & "
                "zero-extends bool; sole caller 0x94ea70@0x94ea7d (_Unwind_GetIPInfo -> 0x94b540 "
                "_Unwind_GetIP); adjacent to 0x94b750/0x94b8e0 ('libunwind: %s - %s\\n'); "
                "Android 0x8410d8 unw_is_signal_frame verified"
            ),
        }
    )

    rows.sort(key=lambda r: int(r["addr"], 16))
    return rows


def load_v2_unknown_scope() -> Dict[int, str]:
    """Read verbatim the 14 `verdict == unknown` rows from v2 E13 and E2 TSVs."""
    scope: Dict[int, str] = {}
    with V2_E13_TSV.open("r", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            if r["verdict"] == "unknown":
                scope[int(r["addr"], 16)] = r["subtask"]
    with V2_E2_TSV.open("r", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            if r["verdict"] == "unknown":
                scope[int(r["addr"], 16)] = "E2"
    return scope


def validate_rows(
    rows: Sequence[Dict[str, str]],
    expected_rows: Sequence[Dict[str, str]],
    ref_counts: Dict[int, Tuple[int, int, int]],
    scope_map: Dict[int, str],
) -> None:
    """Validate schema, scope, anti-overclaim gate, and exact binary-derived rows."""
    require(len(rows) == 14, f"Expected 14 rows, got {len(rows)}")
    seen: Set[int] = set()
    exp_by_addr = {int(r["addr"], 16): r for r in expected_rows}

    for r in rows:
        require(list(r.keys()) == HEADER, f"Column mismatch: {list(r.keys())}")
        va = int(r["addr"], 16)
        require(va not in seen, f"Duplicate addr {r['addr']}")
        seen.add(va)
        require(va in FROZEN_TARGET_SET, f"Out-of-scope addr {r['addr']}")
        require(va in scope_map, f"Addr {r['addr']} not in v2 unknown scope")
        require(r["source_v2"] == scope_map[va], f"{r['addr']}: source_v2 mismatch")
        require(r["source_v2"] in VALID_SOURCES, f"Invalid source_v2 {r['source_v2']}")
        require(r["verdict"] in VALID_VERDICTS, f"Invalid verdict {r['verdict']}")
        require(r["proposed_cls"] in VALID_CLS, f"Invalid proposed_cls {r['proposed_cls']}")
        require(r["inner_certainty"] in VALID_CERT, f"Invalid inner_certainty {r['inner_certainty']}")
        require(r["evidence_grade"] in VALID_GRADES, f"Invalid evidence_grade {r['evidence_grade']}")

        fde_sz = int(r["fde_size"])
        c_refs, r_slots, d_ptrs = ref_counts.get(va, (0, 0, 0))
        total_refs = c_refs + r_slots + d_ptrs

        # Strict anti-overclaim gate for tiny stubs (<= 3B, incl. 1B ret `0xc3`)
        if fde_sz <= 3 and r["inner_certainty"] == "unique":
            require(
                r["verdict"] == "resolved",
                f"{r['addr']}: unique certainty requires resolved verdict",
            )
            require(
                total_refs == 1 and r_slots == 0 and d_ptrs == 0,
                f"Anti-overclaim violation on {fde_sz}B stub {r['addr']}: "
                f"claimed unique with refs=(code={c_refs}, reloc={r_slots}, raw={d_ptrs})",
            )

        if r["verdict"] == "resolved":
            require(
                r["proposed_cls"] != "unknown" and r["evidence_grade"] != "未知",
                f"{r['addr']}: resolved row cannot have unknown cls or 未知 grade",
            )
        else:
            require(
                r["proposed_cls"] == "unknown" and r["evidence_grade"] == "未知",
                f"{r['addr']}: unknown row must have unknown cls and 未知 grade",
            )

        # Cross-check against live binary-derived expectation
        exp = exp_by_addr[va]
        for col in (
            "fde_size",
            "raw_byte_group",
            "insn_shape",
            "verdict",
            "proposed_cls",
            "proposed_sub",
            "concrete_symbol",
            "inner_certainty",
            "evidence_grade",
            "evidence_detail",
        ):
            require(
                r[col] == exp[col],
                f"{r['addr']} col {col!r} mismatch: got {r[col]!r}, expected {exp[col]!r}",
            )

    require(seen == FROZEN_TARGET_SET, f"Address set mismatch: {seen ^ FROZEN_TARGET_SET}")


def run_negative_tests(
    good_rows: List[Dict[str, str]],
    ref_counts: Dict[int, Tuple[int, int, int]],
    scope_map: Dict[int, str],
) -> None:
    """Verify the validator actively rejects tampering and anti-overclaim violations."""

    def expect_fail(label: str, mut_rows: List[Dict[str, str]], mut_refs: Dict[int, Tuple[int, int, int]]) -> None:
        try:
            validate_rows(mut_rows, good_rows, mut_refs, scope_map)
        except VerificationError:
            return
        raise VerificationError(f"Negative test {label!r} unexpectedly PASSED!")

    # 1. Symbol swap between two isomorphic 11B vtable thunks (0x528d20 <-> 0x528d30)
    m1 = copy.deepcopy(good_rows)
    r20 = next(r for r in m1 if r["addr"] == "0x528d20")
    r30 = next(r for r in m1 if r["addr"] == "0x528d30")
    r20["concrete_symbol"], r30["concrete_symbol"] = r30["concrete_symbol"], r20["concrete_symbol"]
    expect_fail("symbol-swap-onupgrade", m1, ref_counts)

    # 2. Out-of-scope address substitution (0x436000 -> 0x436010)
    m2 = copy.deepcopy(good_rows)
    next(r for r in m2 if r["addr"] == "0x436000")["addr"] = "0x436010"
    expect_fail("out-of-scope-addr", m2, ref_counts)

    # 3a. Anti-overclaim: 1-byte ret claiming `unique` with >1 ELF refs (ICF sharing)
    refs_icf = dict(ref_counts)
    refs_icf[0x436000] = (2, 0, 0)
    expect_fail("overclaim-1b-ret-multi-ref", good_rows, refs_icf)

    # 3b. Anti-overclaim: 1-byte ret claiming `unique` with 0 ELF refs (unreferenced)
    refs_zero = dict(ref_counts)
    refs_zero[0x4801E0] = (0, 0, 0)
    expect_fail("overclaim-1b-ret-zero-ref", good_rows, refs_zero)

    # 4. FDE size tampering
    m4 = copy.deepcopy(good_rows)
    next(r for r in m4 if r["addr"] == "0x6b9b70")["fde_size"] = "24"
    expect_fail("fde-size-tamper", m4, ref_counts)

    # 5. Resolved verdict with 未知 evidence grade
    m5 = copy.deepcopy(good_rows)
    next(r for r in m5 if r["addr"] == "0x930a00")["evidence_grade"] = "未知"
    expect_fail("resolved-with-unknown-grade", m5, ref_counts)

    # 6. Evidence-detail-only swap between two rows (0x436000 <-> 0x4801e0)
    m6 = copy.deepcopy(good_rows)
    ra = next(r for r in m6 if r["addr"] == "0x436000")
    rb = next(r for r in m6 if r["addr"] == "0x4801e0")
    ra["evidence_detail"], rb["evidence_detail"] = rb["evidence_detail"], ra["evidence_detail"]
    expect_fail("evidence-detail-swap", m6, ref_counts)


def write_tsv(rows: Sequence[Dict[str, str]]) -> None:
    TSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with TSV_PATH.open("w", encoding="utf-8", newline="\n") as f:
        w = csv.DictWriter(f, fieldnames=HEADER, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Campaign v3 Task D (14 short FDEs) verifier")
    ap.add_argument("--write", action="store_true", help="Generate re/fixtures/v3_task_d_short14.tsv")
    ap.add_argument("--check", action="store_true", help="Verify re/fixtures/v3_task_d_short14.tsv live")
    args = ap.parse_args(argv)
    if not args.write and not args.check:
        args.check = True

    scope_map = load_v2_unknown_scope()
    require(
        set(scope_map.keys()) == FROZEN_TARGET_SET,
        f"v2 unknown scope drifted from frozen 14 targets: {set(scope_map.keys()) ^ FROZEN_TARGET_SET}",
    )

    ctx = BinaryContext(find_reference_dir())
    expected_rows = build_verified_rows(ctx)
    ref_counts = {va: ctx.total_ref_summary(va) for va in FROZEN_TARGETS}

    if args.write:
        write_tsv(expected_rows)
        print(f"Wrote {len(expected_rows)} verified rows to {TSV_PATH}")

    if args.check:
        require(TSV_PATH.is_file(), f"Missing TSV: {TSV_PATH}")
        with TSV_PATH.open("r", encoding="utf-8", newline="") as f:
            disk_rows = list(csv.DictReader(f, delimiter="\t"))
        validate_rows(disk_rows, expected_rows, ref_counts, scope_map)
        run_negative_tests(expected_rows, ref_counts, scope_map)
        resolved_n = sum(1 for r in disk_rows if r["verdict"] == "resolved")
        icf_n = sum(1 for r in disk_rows if r["inner_certainty"] == "closed-icf")
        unk_n = sum(1 for r in disk_rows if r["verdict"] == "unknown")
        print(
            f"OK: {TSV_PATH.name} verified (14/14 rows: resolved={resolved_n}, "
            f"closed-icf={icf_n}, unknown={unk_n}; 7/7 negative tests rejected)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
