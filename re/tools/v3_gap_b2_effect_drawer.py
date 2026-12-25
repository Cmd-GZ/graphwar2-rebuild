#!/usr/bin/env python3
"""Standalone forensic verifier for Campaign v3 Task B2: 0x4eb2c0 (EffectDrawer::clear_state).

Verifies directly against all 6 read-only shipping binaries under .reference/ (Linux 2.0.60,
Windows early2026 + 2.0.60, macOS x86_64 + arm64 2.0.60, Android arm64 2.0.60), live Unicorn
emulation of Linux 0x4eb2c0..0x4eb444 across all 4 control-flow paths, src/ source-gap state,
and all 24 rows of re/fixtures/cross_platform_helpers.tsv.

Safe under `python -O` (explicit VerifyError checks), standalone with no triage/scratch
dependencies, validates every structured column across all 36 rows, and includes built-in
negative tamper tests.
"""

from __future__ import annotations

import argparse
import copy
import csv
import re
import struct
import subprocess
import sys
from pathlib import Path
from typing import Callable

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_64, UC_PROT_ALL, Uc
from unicorn.x86_const import (
    UC_X86_REG_RAX,
    UC_X86_REG_RDI,
    UC_X86_REG_RDX,
    UC_X86_REG_RIP,
    UC_X86_REG_RSI,
    UC_X86_REG_RSP,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TSV_PATH = REPO_ROOT / "re/fixtures/v3_gap_b2_effect_drawer.tsv"
CPH_PATH = REPO_ROOT / "re/fixtures/cross_platform_helpers.tsv"
D12_PATH = REPO_ROOT / "re/fixtures/v2_task_d12_calls.tsv"
EFFECT_RS = REPO_ROOT / "src/effect_drawer.rs"
PLANE_RS = REPO_ROOT / "src/graphwar_plane.rs"

EXPECTED_HEADERS = [
    "record_type",
    "key",
    "binary_or_module",
    "owner",
    "method",
    "status",
    "addr_start",
    "addr_end",
    "size_bytes",
    "caller_addr",
    "site_or_range",
    "effects_off",
    "evidence_grade",
    "detail",
]
VALID_GRADES = frozenset({"逐位", "观测", "推断", "未知"})


class VerifyError(RuntimeError):
    """Raised when a forensic invariant fails."""


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise VerifyError(msg)


def find_ref_dir(override: str | None = None) -> Path:
    if override:
        p = Path(override)
        check(p.is_dir(), f"reference dir missing: {p}")
        return p
    here = REPO_ROOT / ".reference"
    if (here / "game/libgraphwarrust.so").is_file():
        return here
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
        shared = (REPO_ROOT / common).resolve().parent / ".reference"
        if (shared / "game/libgraphwarrust.so").is_file():
            return shared
    except (OSError, subprocess.CalledProcessError):
        pass
    raise VerifyError("could not locate .reference/ directory with shipping binaries")


def read_tsv(path: Path, expected_headers: list[str] | None = None) -> list[dict[str, str]]:
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    check(len(lines) >= 2, f"{path.name}: empty TSV")
    hdr = lines[0].split("\t")
    if expected_headers is not None:
        check(hdr == expected_headers, f"{path.name}: header mismatch {hdr!r} != {expected_headers!r}")
    rows = list(csv.DictReader(lines, delimiter="\t"))
    for idx, r in enumerate(rows, 1):
        check(None not in r and all(v is not None for v in r.values()), f"{path.name} row {idx}: ragged columns")
    return rows


def check_row_fields(row: dict[str, str], expected: dict[str, str], label: str) -> None:
    """Validate every structured field in `expected`, plus global grade & non-empty detail."""
    grade = row.get("evidence_grade", "")
    check(grade in VALID_GRADES, f"{label}: invalid evidence_grade {grade!r}")
    detail = row.get("detail", "").strip()
    check(len(detail) >= 16, f"{label}: empty or too-short detail {detail!r}")
    for col, want in expected.items():
        got = row.get(col)
        check(got == want, f"{label}: column {col!r} mismatch: got {got!r}, expected {want!r}")


# ---------------------------------------------------------------------------
# Lightweight ELF64 / PE64 / Mach-O 64 binary readers (zero external parsers)
# ---------------------------------------------------------------------------

class Elf64:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = path.read_bytes()
        check(self.data[:4] == b"\x7fELF" and self.data[4] == 2, f"{path}: not ELF64")
        self.e_phoff, self.e_shoff = struct.unpack_from("<QQ", self.data, 32)
        self.e_phentsize, self.e_phnum, self.e_shentsize, self.e_shnum, self.e_shstrndx = (
            struct.unpack_from("<HHHHH", self.data, 54)
        )
        self.loads: list[tuple[int, int, int, int]] = []
        for i in range(self.e_phnum):
            pt, _, po, pv, _, pfs, pms, _ = struct.unpack_from(
                "<IIQQQQQQ", self.data, self.e_phoff + i * self.e_phentsize
            )
            if pt == 1:
                self.loads.append((pv, pfs, pms, po))
        shstr_off = struct.unpack_from("<Q", self.data, self.e_shoff + self.e_shstrndx * self.e_shentsize + 24)[0]
        self.secs: dict[str, tuple[int, ...]] = {}
        for i in range(self.e_shnum):
            sh = struct.unpack_from("<IIQQQQIIQQ", self.data, self.e_shoff + i * self.e_shentsize)
            end = self.data.index(b"\x00", shstr_off + sh[0])
            self.secs[self.data[shstr_off + sh[0] : end].decode("utf-8", "replace")] = sh

    def v2o(self, va: int) -> int:
        for pv, pfs, _, po in self.loads:
            if pv <= va < pv + pfs:
                return po + (va - pv)
        raise VerifyError(f"{self.path.name}: unmapped VA {va:#x}")

    def read_va(self, va: int, size: int) -> bytes:
        off = self.v2o(va)
        return self.data[off : off + size]

    def fdes(self) -> dict[int, tuple[int, int, int]]:
        sh = self.secs[".eh_frame"]
        eh_va, eh_off, eh_sz = sh[3], sh[4], sh[5]
        out: dict[int, tuple[int, int, int]] = {}
        p = eh_off
        end = eh_off + eh_sz
        while p + 4 <= end:
            length = struct.unpack_from("<I", self.data, p)[0]
            if length == 0:
                break
            rs = p + 4
            if struct.unpack_from("<I", self.data, rs)[0] != 0:
                loc_va = eh_va + (rs + 4 - eh_off)
                rel_s, rng = struct.unpack_from("<iI", self.data, rs + 4)
                fs = loc_va + rel_s
                out[fs] = (fs, fs + rng, rng)
            p = rs + length
        return out

    def relocs(self) -> dict[int, tuple[int, int, str]]:
        dynsym = self.secs.get(".dynsym")
        dynstr = self.secs.get(".dynstr")
        out: dict[int, tuple[int, int, str]] = {}
        for sname in (".rela.dyn", ".rela.plt"):
            sh = self.secs.get(sname)
            if not sh:
                continue
            for p in range(sh[4], sh[4] + sh[5], sh[9]):
                ro, ri, ra = struct.unpack_from("<QQq", self.data, p)
                sym_idx = ri >> 32
                sname_sym = ""
                if sym_idx and dynsym and dynstr:
                    st_name = struct.unpack_from("<I", self.data, dynsym[4] + sym_idx * dynsym[9])[0]
                    end = self.data.index(b"\x00", dynstr[4] + st_name)
                    sname_sym = self.data[dynstr[4] + st_name : end].decode("utf-8", "replace")
                out[ro] = (ri & 0xFFFFFFFF, ra, sname_sym)
        return out

    def symtab(self) -> list[tuple[int, int, str]]:
        if ".symtab" not in self.secs or ".strtab" not in self.secs:
            return []
        sym_sh, str_sh = self.secs[".symtab"], self.secs[".strtab"]
        out: list[tuple[int, int, str]] = []
        for p in range(sym_sh[4], sym_sh[4] + sym_sh[5], sym_sh[9]):
            sn, _, _, _, sv, ssz = struct.unpack_from("<IBBHQQ", self.data, p)
            if sv:
                end = self.data.index(b"\x00", str_sh[4] + sn)
                nm = self.data[str_sh[4] + sn : end].decode("utf-8", "replace")
                if not nm.startswith("$"):
                    out.append((sv, ssz, nm))
        return out


class Pe64:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = path.read_bytes()
        check(self.data[:2] == b"MZ", f"{path}: not PE")
        pe = struct.unpack_from("<I", self.data, 0x3C)[0]
        check(self.data[pe : pe + 4] == b"PE\x00\x00", f"{path}: invalid PE header")
        n_sec = struct.unpack_from("<H", self.data, pe + 6)[0]
        self.sym_off, self.n_syms = struct.unpack_from("<II", self.data, pe + 12)
        opt_sz = struct.unpack_from("<H", self.data, pe + 20)[0]
        self.base = struct.unpack_from("<Q", self.data, pe + 48)[0]
        self.secs: list[tuple[str, int, int, int, int]] = []
        for i in range(n_sec):
            so = pe + 24 + opt_sz + i * 40
            nm = self.data[so : so + 8].rstrip(b"\x00").decode("latin1")
            vsz, sva, rsz, ro = struct.unpack_from("<IIII", self.data, so + 8)
            self.secs.append((nm, sva, vsz, ro, rsz))

    def v2o(self, va: int) -> int:
        rva = va - self.base
        for _, sva, vsz, ro, rsz in self.secs:
            if sva <= rva < sva + max(vsz, rsz):
                return ro + (rva - sva)
        raise VerifyError(f"{self.path.name}: unmapped VA {va:#x}")

    def read_va(self, va: int, size: int) -> bytes:
        off = self.v2o(va)
        return self.data[off : off + size]

    def pdata(self) -> dict[int, tuple[int, int, int]]:
        out: dict[int, tuple[int, int, int]] = {}
        for nm, _, vsz, ro, rsz in self.secs:
            if nm == ".pdata":
                for p in range(ro, ro + min(vsz, rsz), 12):
                    b, e, _ = struct.unpack_from("<III", self.data, p)
                    if b or e:
                        out[self.base + b] = (self.base + b, self.base + e, e - b)
        return out

    def syms(self) -> list[tuple[int, str]]:
        if self.n_syms == 0:
            return []
        strtab = self.sym_off + self.n_syms * 18
        out: list[tuple[int, str]] = []
        i = 0
        while i < self.n_syms:
            rec = self.data[self.sym_off + i * 18 : self.sym_off + (i + 1) * 18]
            z, so = struct.unpack_from("<II", rec, 0)
            if z == 0:
                end = self.data.index(b"\x00", strtab + so)
                nm = self.data[strtab + so : end].decode("utf-8", "replace")
            else:
                nm = rec[:8].rstrip(b"\x00").decode("utf-8", "replace")
            val, secnum, _, _, naux = struct.unpack_from("<IhHBB", rec, 8)
            if 1 <= secnum <= len(self.secs) and not nm.startswith("."):
                out.append((self.base + self.secs[secnum - 1][1] + val, nm))
            i += 1 + naux
        return out


class MachO64:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = path.read_bytes()
        magic = struct.unpack_from("<I", self.data, 0)[0]
        check(magic == 0xFEEDFACF, f"{path}: not 64-bit Mach-O")
        ncmds = struct.unpack_from("<I", self.data, 16)[0]
        self.segs: list[tuple[int, int, int]] = []
        self.symoff = self.nsyms = self.stroff = 0
        off = 32
        for _ in range(ncmds):
            cmd, sz = struct.unpack_from("<II", self.data, off)
            if cmd == 0x19:
                vmaddr, _, fileoff, filesize = struct.unpack_from("<QQQQ", self.data, off + 24)
                self.segs.append((vmaddr, filesize, fileoff))
            elif cmd == 2:
                self.symoff, self.nsyms, self.stroff, _ = struct.unpack_from("<IIII", self.data, off + 8)
            off += sz

    def v2o(self, va: int) -> int:
        for vm, fsz, foff in self.segs:
            if vm <= va < vm + fsz:
                return foff + (va - vm)
        raise VerifyError(f"{self.path.name}: unmapped VA {va:#x}")

    def read_va(self, va: int, size: int) -> bytes:
        off = self.v2o(va)
        return self.data[off : off + size]

    def syms(self) -> list[tuple[int, int, str]]:
        out: list[tuple[int, int, str]] = []
        for i in range(self.nsyms):
            sx, ntype, nsect, _, val = struct.unpack_from("<IBBHQ", self.data, self.symoff + i * 16)
            if val:
                end = self.data.index(b"\x00", self.stroff + sx)
                out.append((val, nsect if (ntype & 0x0E) == 0x0E else 0, self.data[self.stroff + sx : end].decode("utf-8", "replace")))
        return out


# ---------------------------------------------------------------------------
# 1. Linux 2.0.60 boundary, call graph, relocs, process disconnect & Unicorn
# ---------------------------------------------------------------------------

def verify_linux_2060(lin: Elf64, plat_row: dict[str, str], proc_row: dict[str, str]) -> None:
    check_row_fields(
        plat_row,
        {
            "record_type": "platform",
            "key": "linux_2060",
            "binary_or_module": "game/libgraphwarrust.so",
            "owner": "EffectDrawer",
            "method": "clear_state",
            "status": "standalone",
            "addr_start": "0x4eb2c0",
            "addr_end": "0x4eb444",
            "size_bytes": "388",
            "caller_addr": "0x4bded0",
            "site_or_range": "0x4bdf71",
            "effects_off": "0x30",
            "evidence_grade": "逐位",
        },
        "platform/linux_2060",
    )
    check_row_fields(
        proc_row,
        {
            "record_type": "process_disconnect",
            "key": "linux_process_clear",
            "binary_or_module": "game/libgraphwarrust.so",
            "owner": "EffectDrawer",
            "method": "process",
            "status": "distinct-clear-not-clear-state",
            "addr_start": "0x4e2f80",
            "addr_end": "0x4e3ac5",
            "size_bytes": "2885",
            "caller_addr": "0x4e2f80",
            "site_or_range": "0x4e34b1..0x4e35c3",
            "effects_off": "0x30",
            "evidence_grade": "观测",
        },
        "process_disconnect/linux_process_clear",
    )

    start, end, size = 0x4EB2C0, 0x4EB444, 388
    caller, call_site = 0x4BDED0, 0x4BDF71

    fdes = lin.fdes()
    check(start in fdes and fdes[start] == (start, end, size), f"linux FDE mismatch: {fdes.get(start)}")
    # Adjacency check: EffectData::new (0x4ea690..0x4eb2bd) < 0x4eb2c0 < EffectDrawer::step_effect (0x4eb450..0x4eb82b)
    check(fdes.get(0x4EA690) == (0x4EA690, 0x4EB2BD, 3117), "predecessor EffectData::new FDE mismatch")
    check(fdes.get(0x4EB450) == (0x4EB450, 0x4EB82B, 987), "successor EffectDrawer::step_effect FDE mismatch")
    check(fdes.get(caller) == (0x4BDED0, 0x4BE270, 928), "caller GraphwarPlane::clear_state FDE mismatch")

    # Direct rel32 callers across entire .text
    text_sh = lin.secs[".text"]
    t_va, t_off, t_sz = text_sh[3], text_sh[4], text_sh[5]
    t_bytes = lin.data[t_off : t_off + t_sz]
    direct_callers: list[int] = []
    for i in range(len(t_bytes) - 5):
        if t_bytes[i] in (0xE8, 0xE9):
            disp = struct.unpack_from("<i", t_bytes, i + 1)[0]
            if t_va + i + 5 + disp == start:
                direct_callers.append(t_va + i)
    check(direct_callers == [call_site], f"linux direct callers mismatch: {[hex(a) for a in direct_callers]}")

    # Positive control on reloc scanner (0x9bac98 -> 0x3c2530) + zero pointer slots for 0x4eb2c0
    relocs = lin.relocs()
    check(relocs.get(0x9BAC98) == (8, 0x3C2530, ""), f"positive control slot 0x9bac98 failed: {relocs.get(0x9BAC98)}")
    ptr_slots = [ro for ro, (_, ra, _) in relocs.items() if ra == start]
    check(ptr_slots == [], f"unexpected pointer slots for 0x4eb2c0: {[hex(x) for x in ptr_slots]}")

    # Exact callees / GOT / TLS / empty-table sentinel inside 0x4eb2c0..0x4eb444
    check(relocs.get(0x9BA778) == (16, 0, ""), f"TLS DTPMOD reloc 0x9ba778 mismatch: {relocs.get(0x9BA778)}")
    tls_dtpoff = struct.unpack_from("<Q", lin.read_va(0x9BA780, 8), 0)[0]
    check(tls_dtpoff == 0x1E0, f"TLS DTPOFF 0x9ba780 mismatch: {tls_dtpoff:#x}")
    check(relocs.get(0x9BFB88) == (7, 0, "__tls_get_addr"), f"__tls_get_addr GOT mismatch: {relocs.get(0x9BFB88)}")
    check(relocs.get(0x9BA798) == (8, 0x907BC0, ""), f"cold RandomState init GOT 0x9ba798 mismatch: {relocs.get(0x9BA798)}")
    check(relocs.get(0x9BA5A0) == (8, 0x528070, ""), f"__rust_dealloc GOT 0x9ba5a0 mismatch: {relocs.get(0x9BA5A0)}")
    check(relocs.get(0x95FB18) == (8, 0x19C030, ""), f"empty RawTable ctrl reloc 0x95fb18 mismatch: {relocs.get(0x95FB18)}")
    check(lin.read_va(0x19C030, 16) == b"\xff" * 16, "static empty group at 0x19c030 not 16x 0xff")
    check(lin.read_va(0x95FB20, 24) == b"\x00" * 24, "static empty RawTable zeros at 0x95fb20..0x95fb38 mismatch")

    # Disassembly check of 0x4eb2c0..0x4eb444 (zero panic::Location, exact offsets & instructions)
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    insns = list(md.disasm(lin.read_va(start, size), start))
    txt = "\n".join(f"{i.address:#x}: {i.mnemonic} {i.op_str}" for i in insns)
    for needle in (
        "0x4eb2d9: call 0x94ecd0",
        "0x4eb2e1: cmp byte ptr [rax + 0x10], 1",
        "0x4eb2f2: lea rcx, [r15 + 1]",
        "0x4eb2f9: lea r13, [r14 + 0x30]",
        "0x4eb376: add r15, -0x400",
        "0x4eb391: shl eax, 6",
        "0x4eb3a7: shl rax, 4",
        "0x4eb3ab: lea rsi, [rax + rax*2]",
        "0x4eb3af: mov edx, 8",
        "0x4eb3c3: add r12, 0x51",
        "0x4eb3e4: add rdi, -0x40",
        "0x4eb3e8: mov edx, 0x10",
        "0x4eb40e: mov qword ptr [r14 + 0x50], r15",
        "0x4eb412: mov qword ptr [r14 + 0x58], rbx",
    ):
        check(needle in txt, f"linux 0x4eb2c0 missing expected instruction: {needle}")
    # Verify RIP-relative data targets are strictly the 5 known slots (zero panic::Location references)
    rip_targets: set[int] = set()
    for ins in insns:
        for op in ins.operands:
            if op.type == 3 and op.mem.base == 41:
                rip_targets.add(ins.address + ins.size + op.mem.disp)
    check(
        rip_targets == {0x9BA778, 0x9BA5A0, 0x95FB28, 0x95FB18, 0x9BA798},
        f"linux 0x4eb2c0 unexpected RIP targets: {[hex(x) for x in sorted(rip_targets)]}",
    )

    # Verify caller 0x4bded0 binds EffectDrawer at [rbx+0xf8], calls 0x4eb2c0 at 0x4bdf71, then decrements borrow
    c_txt = "\n".join(f"{i.address:#x}: {i.mnemonic} {i.op_str}" for i in md.disasm(lin.read_va(caller, 0xC0), caller))
    for needle in (
        "0x4bdf41: lea rsi, [rbx + 0xf8]",
        "0x4bdf4b: call 0x40a0d0",
        "0x4bdf6c: mov rdi, qword ptr [rsp + 8]",
        "0x4bdf71: call 0x4eb2c0",
    ):
        check(needle in c_txt, f"linux caller 0x4bded0 missing: {needle}")

    # Verify EffectDrawer::process (0x4e2f80) disconnect branch (0x4e34b1..0x4e35c3) is HashMap::clear(), NOT clear_state()
    check(fdes.get(0x4E2F80) == (0x4E2F80, 0x4E3AC5, 2885), "EffectDrawer::process FDE mismatch")
    disc_txt = "\n".join(
        f"{i.address:#x}: {i.mnemonic} {i.op_str}" for i in md.disasm(lin.read_va(0x4E34B1, 0x115), 0x4E34B1)
    )
    for needle in (
        "0x4e34c7: mov r15, qword ptr [r13 + 0x30]",
        "0x4e357e: lea rdx, [rbx + 0x11]",
        "0x4e3585: mov esi, 0xff",
        "0x4e35b7: mov qword ptr [r13 + 0x48], 0",
        "0x4e35bf: mov qword ptr [r13 + 0x40], rax",
    ):
        check(needle in disc_txt, f"linux EffectDrawer::process disconnect branch missing: {needle}")


def verify_unicorn_linux(lin: Elf64, u_rows: dict[str, dict[str, str]]) -> None:
    """Execute Linux 0x4eb2c0..0x4eb444 natively in Unicorn across all 4 control-flow paths."""
    expected_unicorn = {
        "hot_nonempty_multi_bucket": "0x4eb2c0..0x4eb424",
        "hot_empty_table": "0x4eb2c0..0x4eb304,0x4eb3f6..0x4eb424",
        "cold_tls_init": "0x4eb2e5..0x4eb43f",
        "untouched_fields_guard": "0x4eb2c0..0x4eb424",
    }
    check(set(u_rows) == set(expected_unicorn), f"unicorn keys mismatch: {sorted(u_rows)}")
    for k, site_range in expected_unicorn.items():
        check_row_fields(
            u_rows[k],
            {
                "record_type": "unicorn",
                "key": k,
                "binary_or_module": "game/libgraphwarrust.so",
                "owner": "EffectDrawer",
                "method": "clear_state",
                "status": "verified-bitexact",
                "addr_start": "0x4eb2c0",
                "addr_end": "0x4eb444",
                "size_bytes": "388",
                "caller_addr": "0x4bded0",
                "site_or_range": site_range,
                "effects_off": "0x30",
                "evidence_grade": "逐位",
            },
            f"unicorn/{k}",
        )

    uc = Uc(UC_ARCH_X86, UC_MODE_64)
    mapped: set[int] = set()
    for pv, pfs, pms, po in lin.loads:
        lo = pv & ~0xFFF
        hi = (pv + max(pfs, pms) + 0xFFF) & ~0xFFF
        for pg in range(lo, hi, 0x1000):
            if pg not in mapped:
                uc.mem_map(pg, 0x1000, UC_PROT_ALL)
                mapped.add(pg)
        if pfs:
            uc.mem_write(pv, lin.data[po : po + pfs])

    relocs = lin.relocs()
    for slot in (0x9BA5A0, 0x9BA798, 0x95FB18):
        _, addend, _ = relocs[slot]
        uc.mem_write(slot, struct.pack("<Q", addend))

    stack_base, stack_sz = 0x7000_0000, 0x20000
    heap_base, heap_sz = 0x5000_0000, 0x20000
    ret_stub = 0x6000_0000
    uc.mem_map(stack_base, stack_sz, UC_PROT_ALL)
    uc.mem_map(heap_base, heap_sz, UC_PROT_ALL)
    uc.mem_map(ret_stub, 0x1000, UC_PROT_ALL)
    uc.mem_write(ret_stub, b"\x90" * 16)

    state: dict[str, object] = {
        "tls": heap_base + 0x100,
        "deallocs": [],
        "cold_calls": 0,
        "cold_keys": (0xCAFE_BABE_1234_5678, 0xDEAD_BEEF_9ABC_DEF0),
    }

    def hook_code(emu: Uc, addr: int, _sz: int, _ud: object) -> None:
        if addr == 0x94ECD0:  # __tls_get_addr
            check(emu.reg_read(UC_X86_REG_RDI) == 0x9BA778, "unexpected TLS descriptor arg")
            emu.reg_write(UC_X86_REG_RAX, int(state["tls"]))
            rsp = emu.reg_read(UC_X86_REG_RSP)
            ret_ip = struct.unpack("<Q", bytes(emu.mem_read(rsp, 8)))[0]
            emu.reg_write(UC_X86_REG_RSP, rsp + 8)
            emu.reg_write(UC_X86_REG_RIP, ret_ip)
        elif addr == 0x528070:  # __rust_dealloc(ptr, size, align)
            ptr = emu.reg_read(UC_X86_REG_RDI)
            sz = emu.reg_read(UC_X86_REG_RSI)
            aln = emu.reg_read(UC_X86_REG_RDX)
            state["deallocs"].append((ptr, sz, aln))  # type: ignore[union-attr]
            rsp = emu.reg_read(UC_X86_REG_RSP)
            ret_ip = struct.unpack("<Q", bytes(emu.mem_read(rsp, 8)))[0]
            emu.reg_write(UC_X86_REG_RSP, rsp + 8)
            emu.reg_write(UC_X86_REG_RIP, ret_ip)
        elif addr == 0x907BC0:  # std::sys::random::hashmap_random_keys() -> (u64, u64)
            state["cold_calls"] = int(state["cold_calls"]) + 1
            rk0, rk1 = state["cold_keys"]  # type: ignore[misc]
            emu.reg_write(UC_X86_REG_RAX, rk0)
            emu.reg_write(UC_X86_REG_RDX, rk1)
            rsp = emu.reg_read(UC_X86_REG_RSP)
            ret_ip = struct.unpack("<Q", bytes(emu.mem_read(rsp, 8)))[0]
            emu.reg_write(UC_X86_REG_RSP, rsp + 8)
            emu.reg_write(UC_X86_REG_RIP, ret_ip)

    uc.hook_add(UC_HOOK_CODE, hook_code)

    def run_clear_state(drawer_addr: int) -> None:
        rsp = stack_base + stack_sz - 0x100
        uc.mem_write(rsp, struct.pack("<Q", ret_stub))
        uc.reg_write(UC_X86_REG_RSP, rsp)
        uc.reg_write(UC_X86_REG_RDI, drawer_addr)
        uc.emu_start(0x4EB2C0, ret_stub)

    tls = int(state["tls"])
    drawer = heap_base + 0x1000
    sentinel_head = bytes(range(0x10, 0x40))  # 48B covering pending_effects(+0x00..+0x18) + base(+0x18..+0x30)
    sentinel_tail = bytes(range(0xA0, 0xB0))  # 16B covering obstacles(+0x60..+0x68) + clock(+0x68..+0x70)

    # Path 1 & 4: Hot TLS + multi-bucket table (occupied cap=4, cap=0 skipped, cap=2) + untouched field sentinels
    uc.mem_write(tls, struct.pack("<QQB", 0x1111_2222_3333_4444, 0x5555_6666_7777_8888, 1))
    ed_buf = heap_base + 0x2000
    ed_ctrl = ed_buf + 4 * 0x40  # mask=3 => 4 buckets * 0x40 = 0x100 bytes before ctrl
    uc.mem_write(ed_ctrl, b"\xff" * 20)
    uc.mem_write(ed_ctrl + 0, b"\x01")
    uc.mem_write(ed_ctrl + 2, b"\x02")
    uc.mem_write(ed_ctrl + 3, b"\x03")
    p0, p3 = 0x6100_1000, 0x6100_2000
    uc.mem_write(ed_ctrl - 0 * 0x40 - 0x38, struct.pack("<QQ", 4, p0))
    uc.mem_write(ed_ctrl - 2 * 0x40 - 0x38, struct.pack("<QQ", 0, 0x6100_9999))
    uc.mem_write(ed_ctrl - 3 * 0x40 - 0x38, struct.pack("<QQ", 2, p3))
    uc.mem_write(drawer, sentinel_head)
    uc.mem_write(drawer + 0x30, struct.pack("<QQQQQQ", ed_ctrl, 3, 0, 3, 0xAAAA, 0xBBBB))
    uc.mem_write(drawer + 0x60, sentinel_tail)
    state["deallocs"].clear()  # type: ignore[union-attr]
    state["cold_calls"] = 0
    run_clear_state(drawer)
    check(
        state["deallocs"] == [(p0, 4 * 0x30, 8), (p3, 2 * 0x30, 8), (ed_buf, 3 * 65 + 0x51, 0x10)],
        f"Unicorn hot multi-bucket deallocs mismatch: {state['deallocs']}",
    )
    check(state["cold_calls"] == 0, "hot path unexpectedly called cold TLS init")
    nc, nm, nl, ni, k0, k1 = struct.unpack("<QQQQQQ", bytes(uc.mem_read(drawer + 0x30, 48)))
    check((nc, nm, nl, ni) == (0x19C030, 0, 0, 0), f"hot path empty RawTable reset mismatch: {(nc, nm, nl, ni)}")
    check((k0, k1) == (0x1111_2222_3333_4444, 0x5555_6666_7777_8888), "hot path RandomState keys mismatch")
    tls_k0_after = struct.unpack("<Q", bytes(uc.mem_read(tls, 8)))[0]
    check(tls_k0_after == 0x1111_2222_3333_4445, f"hot path TLS k0 increment mismatch: {tls_k0_after:#x}")
    check(bytes(uc.mem_read(drawer, 0x30)) == sentinel_head, "pending_effects/base corrupted by clear_state")
    check(bytes(uc.mem_read(drawer + 0x60, 0x10)) == sentinel_tail, "obstacles/clock corrupted by clear_state")

    # Path 2: Hot TLS + already-empty table (bucket_mask == 0)
    uc.mem_write(drawer + 0x30, struct.pack("<QQQQQQ", 0x19C030, 0, 0, 0, 0x1111, 0x2222))
    state["deallocs"].clear()  # type: ignore[union-attr]
    run_clear_state(drawer)
    check(state["deallocs"] == [], f"empty table unexpectedly deallocated: {state['deallocs']}")
    nc, nm, nl, ni, k0, k1 = struct.unpack("<QQQQQQ", bytes(uc.mem_read(drawer + 0x30, 48)))
    check((nc, nm, nl, ni) == (0x19C030, 0, 0, 0), "empty table reset mismatch")
    check((k0, k1) == (0x1111_2222_3333_4445, 0x5555_6666_7777_8888), "empty table must still install incremented k0")
    tls_k0_after2 = struct.unpack("<Q", bytes(uc.mem_read(tls, 8)))[0]
    check(tls_k0_after2 == 0x1111_2222_3333_4446, "empty table must still advance TLS k0")

    # Path 3: Cold TLS init ([tls+0x10] == 0) + non-empty table
    uc.mem_write(tls, b"\x00" * 24)
    uc.mem_write(ed_ctrl, b"\xff" * 20)
    uc.mem_write(ed_ctrl + 1, b"\x07")
    uc.mem_write(ed_ctrl - 1 * 0x40 - 0x38, struct.pack("<QQ", 1, p0))
    uc.mem_write(drawer + 0x30, struct.pack("<QQQQQQ", ed_ctrl, 3, 2, 1, 0xCCCC, 0xDDDD))
    state["deallocs"].clear()  # type: ignore[union-attr]
    state["cold_calls"] = 0
    run_clear_state(drawer)
    check(state["cold_calls"] == 1, f"cold path expected 1 hashmap_random_keys call, got {state['cold_calls']}")
    check(state["deallocs"] == [(p0, 0x30, 8), (ed_buf, 3 * 65 + 0x51, 0x10)], f"cold path deallocs: {state['deallocs']}")
    tk0, tk1, tflag = struct.unpack("<QQB", bytes(uc.mem_read(tls, 17)))
    rk0, rk1 = state["cold_keys"]  # type: ignore[misc]
    check((tk0, tk1, tflag) == (rk0 + 1, rk1, 1), f"cold TLS state mismatch: {(hex(tk0), hex(tk1), tflag)}")
    _, _, _, _, dk0, dk1 = struct.unpack("<QQQQQQ", bytes(uc.mem_read(drawer + 0x30, 48)))
    check((dk0, dk1) == (rk0, rk1), "cold path installed drawer RandomState keys mismatch")


# ---------------------------------------------------------------------------
# 2. Cross-platform verification (Win early2026, Win 2.0.60, macOS x64/arm64, Android arm64)
# ---------------------------------------------------------------------------

def verify_cross_platform(
    ref: Path,
    plat_rows: dict[str, dict[str, str]],
) -> dict[str, list[tuple[int, str]]]:
    md64 = Cs(CS_ARCH_X86, CS_MODE_64)
    mda64 = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    syms_cache: dict[str, list[tuple[int, str]]] = {}

    expected_plats = {
        "win_early2026": {
            "record_type": "platform",
            "key": "win_early2026",
            "binary_or_module": "windows/graphwarrust-early2026.dll",
            "owner": "EffectDrawer",
            "method": "clear_state",
            "status": "standalone",
            "addr_start": "0x1800ff9d0",
            "addr_end": "0x1800ffb31",
            "size_bytes": "353",
            "caller_addr": "0x18016c400",
            "site_or_range": "0x18016c455",
            "effects_off": "0x18",
            "evidence_grade": "观测",
        },
        "win_2060": {
            "record_type": "platform",
            "key": "win_2060",
            "binary_or_module": "windows/graphwarrust-2.0.60.dll",
            "owner": "EffectDrawer",
            "method": "clear_state",
            "status": "inlined",
            "addr_start": "—",
            "addr_end": "—",
            "size_bytes": "0",
            "caller_addr": "0x1800cbf00",
            "site_or_range": "0x1800cbfb0..0x1800cc0c8",
            "effects_off": "0x30",
            "evidence_grade": "观测",
        },
        "macos_x64_2060": {
            "record_type": "platform",
            "key": "macos_x64_2060",
            "binary_or_module": "macos/libgraphwarrust-x86_64.dylib",
            "owner": "EffectDrawer",
            "method": "clear_state",
            "status": "inlined",
            "addr_start": "—",
            "addr_end": "—",
            "size_bytes": "0",
            "caller_addr": "0x13a950",
            "site_or_range": "0x13a9f2..0x13ab71",
            "effects_off": "0x30",
            "evidence_grade": "观测",
        },
        "macos_arm64_2060": {
            "record_type": "platform",
            "key": "macos_arm64_2060",
            "binary_or_module": "macos/libgraphwarrust-arm64.dylib",
            "owner": "EffectDrawer",
            "method": "clear_state",
            "status": "inlined",
            "addr_start": "—",
            "addr_end": "—",
            "size_bytes": "0",
            "caller_addr": "0x11844c",
            "site_or_range": "0x1184e8..0x118534",
            "effects_off": "0x30",
            "evidence_grade": "观测",
        },
        "android_arm64_2060": {
            "record_type": "platform",
            "key": "android_arm64_2060",
            "binary_or_module": "steam/android-2.0.60/libgraphwarrust.so",
            "owner": "EffectDrawer",
            "method": "clear_state",
            "status": "inlined",
            "addr_start": "—",
            "addr_end": "—",
            "size_bytes": "0",
            "caller_addr": "0x4c3408",
            "site_or_range": "0x4c34a4..0x4c34e4",
            "effects_off": "0x30",
            "evidence_grade": "观测",
        },
    }
    for k, exp in expected_plats.items():
        check(k in plat_rows, f"missing platform row: {k}")
        check_row_fields(plat_rows[k], exp, f"platform/{k}")

    # A. Windows early2026 (standalone EffectDrawer::clear_state @ 0x1800ff9d0, 353B)
    wo = Pe64(ref / "windows/graphwarrust-early2026.dll")
    wo_syms = wo.syms()
    wo_pd = wo.pdata()
    syms_cache["win_old"] = wo_syms
    check(wo_pd.get(0x1800FF9D0) == (0x1800FF9D0, 0x1800FFB31, 353), f"win_early2026 pdata mismatch: {wo_pd.get(0x1800FF9D0)}")
    check(
        any(va == 0x1800FF9D0 and "EffectDrawer11clear_state" in nm for va, nm in wo_syms),
        "win_early2026 missing EffectDrawer::clear_state symbol",
    )
    wo_caller = "\n".join(f"{i.address:#x}: {i.mnemonic} {i.op_str}" for i in md64.disasm(wo.read_va(0x18016C400, 204), 0x18016C400))
    check("0x18016c455: call 0x1800ff9d0" in wo_caller, "win_early2026 caller 0x18016c400 missing call 0x1800ff9d0")
    wo_body = "\n".join(f"{i.address:#x}: {i.mnemonic} {i.op_str}" for i in md64.disasm(wo.read_va(0x1800FF9D0, 353), 0x1800FF9D0))
    for needle in ("call 0x1813f9470", "inc qword ptr [rax]", "lea r14, [rsi + 0x18]", "add r13, -0x400", "add rdi, 0x51"):
        check(needle in wo_body, f"win_early2026 clear_state missing: {needle}")

    # B. Windows 2.0.60 (inlined into GraphwarPlane::clear_state @ 0x1800cbf00, 1300B)
    w60 = Pe64(ref / "windows/graphwarrust-2.0.60.dll")
    w60_syms = w60.syms()
    w60_pd = w60.pdata()
    syms_cache["win60"] = w60_syms
    check(
        not any("EffectDrawer" in nm and "11clear_state" in nm for _, nm in w60_syms),
        "win_2060 unexpectedly has standalone EffectDrawer::clear_state",
    )
    check(w60_pd.get(0x1800CBF00) == (0x1800CBF00, 0x1800CC414, 1300), "win_2060 GraphwarPlane::clear_state pdata mismatch")
    w60_body = "\n".join(f"{i.address:#x}: {i.mnemonic} {i.op_str}" for i in md64.disasm(w60.read_va(0x1800CBF00, 500), 0x1800CBF00))
    for needle in (
        "0x1800cbf8f: call 0x18014e7d0",
        "0x1800cbfb0: mov r14, qword ptr [rsp + 0x38]",
        "0x1800cbfbe: call 0x1800e2700",
        "0x1800cbfcf: inc qword ptr [rax]",
        "0x1800cbfd2: lea r15, [r14 + 0x30]",
        "0x1800cc035: add rbp, -0x400",
        "0x1800cc088: add rbx, 0x51",
        "0x1800cc0c3: movups xmmword ptr [r14 + 0x50], xmm6",
        "0x1800cc0c8: add rdi, 0x10",
    ):
        check(needle in w60_body, f"win_2060 inlined clear_state missing: {needle}")
    w60_proc = "\n".join(f"{i.address:#x}: {i.mnemonic} {i.op_str}" for i in md64.disasm(w60.read_va(0x1800C0040, 2830), 0x1800C0040))
    check("0x1800c061c: lea r8, [rsi + 0x11]" in w60_proc and "0x1800c0623: mov dl, 0xff" in w60_proc, "win_2060 process clear mismatch")

    # C. macOS x86_64 2.0.60 (inlined into GraphwarPlane::clear_state @ 0x13a950, 1408B)
    mx = MachO64(ref / "macos/libgraphwarrust-x86_64.dylib")
    mx_raw = mx.syms()
    syms_cache["mac_x64"] = [(va, nm) for va, _, nm in mx_raw]
    check(
        not any("EffectDrawer" in nm and "11clear_state" in nm for _, _, nm in mx_raw),
        "macOS x86_64 unexpectedly has standalone EffectDrawer::clear_state",
    )
    mx_body = "\n".join(f"{i.address:#x}: {i.mnemonic} {i.op_str}" for i in md64.disasm(mx.read_va(0x13A950, 560), 0x13A950))
    for needle in (
        "0x13a9d1: call 0x6aed0",
        "0x13a9f2: mov r15, qword ptr [rbp - 0x40]",
        "0x13a9fd: call qword ptr [rdi]",
        "0x13aa02: cmp byte ptr [rax + 0x10], 1",
        "0x13aa24: lea rdx, [r15 + 0x30]",
        "0x13aaa4: add r14, -0x400",
        "0x13aafa: add r13, 0x51",
        "0x13ab62: mov qword ptr [r15 + 0x50], r12",
        "0x13ab6d: mov qword ptr [r15 + 0x58], rax",
        "0x13ab71: add r14, 0x10",
    ):
        check(needle in mx_body, f"macOS x86_64 inlined clear_state missing: {needle}")

    # D. macOS arm64 2.0.60 (inlined into GraphwarPlane::clear_state @ 0x11844c, 932B)
    ma = MachO64(ref / "macos/libgraphwarrust-arm64.dylib")
    ma_raw = ma.syms()
    syms_cache["mac_a64"] = [(va, nm) for va, _, nm in ma_raw]
    check(
        not any("EffectDrawer" in nm and "11clear_state" in nm for _, _, nm in ma_raw),
        "macOS arm64 unexpectedly has standalone EffectDrawer::clear_state",
    )
    ma_body = "\n".join(f"{i.address:#x}: {i.mnemonic} {i.op_str}" for i in mda64.disasm(ma.read_va(0x11844C, 260), 0x11844C))
    for needle in (
        "0x1184cc: bl #0x5b924",
        "0x1184e8: ldr x25, [sp, #8]",
        "0x1184f8: blr x8",
        "0x118510: add x8, x20, #1",
        "0x118518: add x0, x25, #0x30",
        "0x11851c: bl #0x7ee84",
        "0x11852c: stp q0, q1, [x25, #0x30]",
        "0x118530: stp x20, x21, [x25, #0x50]",
        "0x118534: add x8, sp, #0x60",
    ):
        check(needle in ma_body, f"macOS arm64 inlined clear_state missing: {needle}")

    # E. Android arm64 2.0.60 (inlined into GraphwarPlane::clear_state @ 0x4c3408, 900B)
    ad = Elf64(ref / "steam/android-2.0.60/libgraphwarrust.so")
    ad_raw = ad.symtab()
    syms_cache["and60"] = [(va, nm) for va, _, nm in ad_raw]
    check(
        not any("EffectDrawer" in nm and "11clear_state" in nm for _, _, nm in ad_raw),
        "Android arm64 unexpectedly has standalone EffectDrawer::clear_state",
    )
    check(
        any(va == 0x4C3408 and sz == 900 and "GraphwarPlane11clear_state" in nm for va, sz, nm in ad_raw),
        "Android arm64 GraphwarPlane::clear_state symbol/size mismatch",
    )
    ad_body = "\n".join(f"{i.address:#x}: {i.mnemonic} {i.op_str}" for i in mda64.disasm(ad.read_va(0x4C3408, 240), 0x4C3408))
    for needle in (
        "0x4c3488: bl #0x386818",
        "0x4c34a4: ldr x22, [sp, #8]",
        "0x4c34ac: bl #0x4574f8",
        "0x4c34b8: add x8, x23, #1",
        "0x4c34c0: add x0, x22, #0x30",
        "0x4c34c4: bl #0x3c5170",
        "0x4c34dc: stp x23, x24, [x22, #0x50]",
        "0x4c34e0: stp q0, q1, [x22, #0x30]",
        "0x4c34e4: bl #0x7ea0f8",
    ):
        check(needle in ad_body, f"Android arm64 inlined clear_state missing: {needle}")
    ad_drop = "\n".join(f"{i.address:#x}: {i.mnemonic} {i.op_str}" for i in mda64.disasm(ad.read_va(0x3C5170, 236), 0x3C5170))
    for needle in ("sub x22, x22, #0x200", "adds x1, x9, #0x49", "mov w2, #8"):
        check(needle in ad_drop, f"Android arm64 RawTable::drop 0x3c5170 missing: {needle}")

    return syms_cache


# ---------------------------------------------------------------------------
# 3. Full 24-row audit of re/fixtures/cross_platform_helpers.tsv + src/ gap
# ---------------------------------------------------------------------------

def verify_cph_all_24(
    lin: Elf64,
    syms_cache: dict[str, list[tuple[int, str]]],
    cph_audit_rows: list[dict[str, str]],
) -> None:
    cph = read_tsv(CPH_PATH)
    check(len(cph) == 24, f"expected 24 rows in cross_platform_helpers.tsv, got {len(cph)}")
    check(len(cph_audit_rows) == 24, f"expected 24 cph_row audit entries, got {len(cph_audit_rows)}")

    # Scan stripped Linux 2.0.60 once for small Rc/Arc getters (+0x16xx + ud2) and small is_reversed (<128B)
    md64 = Cs(CS_ARCH_X86, CS_MODE_64)
    lin_fdes = lin.fdes()
    lin_small_rc_getters: list[int] = []
    lin_small_is_rev: list[int] = []
    for fs, (_, _, fsz) in lin_fdes.items():
        if not (0x3A0000 <= fs < 0x530000):
            continue
        if fsz <= 48:
            chunk = lin.read_va(fs, fsz)
            if b"\x0f\x0b" in chunk:  # ud2
                txt = " | ".join(f"{i.mnemonic} {i.op_str}" for i in md64.disasm(chunk, fs))
                if ("0x1658" in txt or "0x1668" in txt or "0x16a0" in txt or "0x16a8" in txt) and "inc" in txt:
                    lin_small_rc_getters.append(fs)
        if fsz <= 128:
            chunk = lin.read_va(fs, fsz)
            if b"\x00\x00\x01\x00" in chunk and b"\x00\x00\x00\x01" in chunk:
                lin_small_is_rev.append(fs)
    check(lin_small_rc_getters == [], f"unexpected Linux standalone Rc getters: {[hex(x) for x in lin_small_rc_getters]}")
    check(lin_small_is_rev == [], f"unexpected Linux standalone is_reversed: {[hex(x) for x in lin_small_is_rev]}")

    def find_sym_addrs(pname: str, owner: str, meth: str) -> list[int]:
        tag = f"{len(meth)}{meth}"
        return [
            va
            for va, nm in syms_cache[pname]
            if owner in nm and tag in nm and "drop_in_place" not in nm and "drop_glue" not in nm
        ]

    errata = []
    for idx, (orig, aud) in enumerate(zip(cph, cph_audit_rows), 1):
        owner, meth, mod = orig["owner"], orig["method"], orig["module"]
        cls = orig["classification"]

        # Check symbolized 2.0.60 platforms + win_old symtab directly
        sym_2060: dict[str, list[int]] = {}
        for pname in ("win60", "and60", "mac_x64", "mac_a64"):
            hits = find_sym_addrs(pname, owner, meth)
            if hits:
                sym_2060[pname] = hits
        win_old_hits = find_sym_addrs("win_old", owner, meth)
        check(bool(win_old_hits), f"cph row {idx} ({owner}::{meth}) missing expected win_old symbol")

        if (owner, meth) == ("EffectDrawer", "clear_state"):
            check(cls == "historical-standalone", "expected cross_platform_helpers.tsv:36 still marked historical-standalone")
            check(not sym_2060, f"row 22 unexpectedly standalone on symbolized 2.0.60: {sym_2060}")
            check_row_fields(
                aud,
                {
                    "record_type": "cph_row",
                    "key": f"cph_{idx:02d}",
                    "binary_or_module": mod,
                    "owner": owner,
                    "method": meth,
                    "status": "erratum-false-historical-standalone",
                    "addr_start": "0x4eb2c0",
                    "addr_end": "0x4eb444",
                    "size_bytes": "388",
                    "caller_addr": "0x4bded0",
                    "site_or_range": "0x4bdf71",
                    "effects_off": "0x30",
                    "evidence_grade": "逐位",
                },
                f"cph_row/cph_{idx:02d}",
            )
            errata.append((idx, owner, meth))
        else:
            if cls == "target-2.0.60-standalone":
                check("win60" in sym_2060, f"row {idx} ({owner}::{meth}) missing standalone win60 symbol")
                w60_va = f"{sym_2060['win60'][0]:#x}"
                exp_addr_start = w60_va
                exp_site = f"win60:{w60_va}"
            elif cls == "target-2.0.60-confirmed-inline":
                check(not sym_2060, f"row {idx} ({owner}::{meth}) unexpectedly standalone on 2.0.60: {sym_2060}")
                check(0x46F690 in lin_fdes, "Linux start_game 0x46f690 FDE missing")
                exp_addr_start = "—"
                exp_site = "lin60:0x46f690"
            else:
                check(not sym_2060, f"row {idx} ({owner}::{meth}) unexpectedly standalone on 2.0.60: {sym_2060}")
                exp_addr_start = "—"
                exp_site = f"win_old:{win_old_hits[0]:#x}"

            check_row_fields(
                aud,
                {
                    "record_type": "cph_row",
                    "key": f"cph_{idx:02d}",
                    "binary_or_module": mod,
                    "owner": owner,
                    "method": meth,
                    "status": "accurate",
                    "addr_start": exp_addr_start,
                    "addr_end": "—",
                    "size_bytes": "0",
                    "caller_addr": "—",
                    "site_or_range": exp_site,
                    "effects_off": "—",
                    "evidence_grade": "观测",
                },
                f"cph_row/cph_{idx:02d}",
            )

    check(errata == [(22, "EffectDrawer", "clear_state")], f"expected sole erratum on row 22, got {errata}")


def verify_source_gap(gap_row: dict[str, str]) -> None:
    check_row_fields(
        gap_row,
        {
            "record_type": "source_gap",
            "key": "head_3b9e203c",
            "binary_or_module": "src/effect_drawer.rs+src/graphwar_plane.rs",
            "owner": "EffectDrawer",
            "method": "clear_state",
            "status": "missing-method-boundary",
            "addr_start": "0x4eb2c0",
            "addr_end": "0x4eb444",
            "size_bytes": "388",
            "caller_addr": "0x4bded0",
            "site_or_range": "src/graphwar_plane.rs:706",
            "effects_off": "0x30",
            "evidence_grade": "观测",
        },
        "source_gap/head_3b9e203c",
    )
    eff_txt = EFFECT_RS.read_text(encoding="utf-8")
    check(
        re.search(r"\bfn\s+clear_state\s*\(", eff_txt) is None,
        "src/effect_drawer.rs already defines fn clear_state (update v3_gap_b2_effect_drawer.tsv after Codex fix)",
    )
    plane_lines = PLANE_RS.read_text(encoding="utf-8").splitlines()
    check(len(plane_lines) >= 706, "src/graphwar_plane.rs shorter than 706 lines")
    line706 = plane_lines[705].strip()
    check(
        line706 == "self.effect_drawer.bind_mut().runtime.groups = std::collections::HashMap::new();",
        f"src/graphwar_plane.rs:706 changed: {line706!r}",
    )
    # Also confirm v2_task_d12_calls.tsv pins 0x4eb2c0 as real-missing
    d12 = {r["addr"]: r for r in read_tsv(D12_PATH)}
    check("0x4eb2c0" in d12 and d12["0x4eb2c0"]["cls"] == "real-missing", "v2_task_d12_calls.tsv 0x4eb2c0 mismatch")


# ---------------------------------------------------------------------------
# 4. Built-in negative tamper tests
# ---------------------------------------------------------------------------

def expect_fail(label: str, fn: Callable[[], None]) -> None:
    try:
        fn()
    except VerifyError:
        return
    raise VerifyError(f"NEGATIVE TEST FAILED (did not reject): {label}")


def run_negative_tests(
    lin: Elf64,
    ref: Path,
    syms_cache: dict[str, list[tuple[int, str]]],
    rows: list[dict[str, str]],
) -> int:
    plat = {r["key"]: r for r in rows if r["record_type"] == "platform"}
    proc = {r["key"]: r for r in rows if r["record_type"] == "process_disconnect"}["linux_process_clear"]
    uni = {r["key"]: r for r in rows if r["record_type"] == "unicorn"}
    cph_aud = [r for r in rows if r["record_type"] == "cph_row"]
    gap = [r for r in rows if r["record_type"] == "source_gap"][0]

    # N1: Off-by-one FDE end on Linux 0x4eb2c0
    bad_lin = copy.deepcopy(plat["linux_2060"])
    bad_lin["addr_end"] = "0x4eb445"
    expect_fail("N1: Linux 0x4eb2c0 addr_end +1B", lambda: verify_linux_2060(lin, bad_lin, proc))

    # N2: Wrong Linux caller site
    bad_caller = copy.deepcopy(plat["linux_2060"])
    bad_caller["site_or_range"] = "0x4bdf72"
    expect_fail("N2: Linux caller site shifted +1B", lambda: verify_linux_2060(lin, bad_caller, proc))

    # N3: Claiming Windows 2.0.60 is standalone instead of inlined
    bad_plat = copy.deepcopy(plat)
    bad_plat["win_2060"]["status"] = "standalone"
    expect_fail("N3: Windows 2.0.60 misclassified as standalone", lambda: verify_cross_platform(ref, bad_plat))

    # N4: Claiming Android arm64 is standalone
    bad_plat2 = copy.deepcopy(plat)
    bad_plat2["android_arm64_2060"]["status"] = "standalone"
    expect_fail("N4: Android arm64 misclassified as standalone", lambda: verify_cross_platform(ref, bad_plat2))

    # N5: Downgrading cph_row 22 from erratum to accurate
    bad_cph = copy.deepcopy(cph_aud)
    bad_cph[21]["status"] = "accurate"
    expect_fail("N5: Hiding row 22 false historical-standalone erratum", lambda: verify_cph_all_24(lin, syms_cache, bad_cph))

    # N6: Falsely flagging row 20 (process_replay_button_pressed) as erratum
    bad_cph2 = copy.deepcopy(cph_aud)
    bad_cph2[19]["status"] = "erratum-false-historical-standalone"
    expect_fail("N6: False erratum on row 20", lambda: verify_cph_all_24(lin, syms_cache, bad_cph2))

    # N7: Tampering Unicorn status
    bad_uni = copy.deepcopy(uni)
    bad_uni["hot_empty_table"]["status"] = "skipped"
    expect_fail("N7: Tampered Unicorn hot_empty_table status", lambda: verify_unicorn_linux(lin, bad_uni))

    # N8: Tampering source_gap status
    bad_gap = copy.deepcopy(gap)
    bad_gap["status"] = "already-fixed"
    expect_fail("N8: Tampered source_gap status", lambda: verify_source_gap(bad_gap))

    # N9: Invalid evidence_grade (FAKE_GRADE) on platform row
    bad_grade = copy.deepcopy(plat)
    bad_grade["win_2060"]["evidence_grade"] = "FAKE_GRADE"
    expect_fail("N9: Invalid evidence_grade FAKE_GRADE", lambda: verify_cross_platform(ref, bad_grade))

    # N10: Unauthorized evidence_grade upgrade (观测 -> 逐位) on win_2060
    bad_upgrade = copy.deepcopy(plat)
    bad_upgrade["win_2060"]["evidence_grade"] = "逐位"
    expect_fail("N10: Unauthorized grade upgrade on win_2060", lambda: verify_cross_platform(ref, bad_upgrade))

    # N11: Tampered effects_off on win_early2026 (0x18 -> 0x99)
    bad_off = copy.deepcopy(plat)
    bad_off["win_early2026"]["effects_off"] = "0x99"
    expect_fail("N11: Tampered effects_off on win_early2026", lambda: verify_cross_platform(ref, bad_off))

    # N12: Tampered cph_02 addr_start (0x1801ab0b0 -> 0xdeadbeef)
    bad_cph_addr = copy.deepcopy(cph_aud)
    bad_cph_addr[1]["addr_start"] = "0xdeadbeef"
    expect_fail("N12: Tampered cph_02 addr_start", lambda: verify_cph_all_24(lin, syms_cache, bad_cph_addr))

    # N13: Tampered cph_05 site_or_range (win_old address corrupted)
    bad_cph_site = copy.deepcopy(cph_aud)
    bad_cph_site[4]["site_or_range"] = "win_old:0x1800dead0"
    expect_fail("N13: Tampered cph_05 site_or_range", lambda: verify_cph_all_24(lin, syms_cache, bad_cph_site))

    # N14: Tampered inline site_or_range on win_2060 (+1B)
    bad_inline = copy.deepcopy(plat)
    bad_inline["win_2060"]["site_or_range"] = "0x1800cbfb0..0x1800cc0c9"
    expect_fail("N14: Tampered win_2060 inline range", lambda: verify_cross_platform(ref, bad_inline))

    # N15: Empty detail on unicorn row
    bad_detail = copy.deepcopy(uni)
    bad_detail["cold_tls_init"]["detail"] = ""
    expect_fail("N15: Empty detail on unicorn row", lambda: verify_unicorn_linux(lin, bad_detail))

    return 15


def run_check(ref_override: str | None = None) -> None:
    ref = find_ref_dir(ref_override)
    rows = read_tsv(TSV_PATH, expected_headers=EXPECTED_HEADERS)
    check(len(rows) == 36, f"expected 36 rows in {TSV_PATH.name}, got {len(rows)}")

    keys = [r["key"] for r in rows]
    check(len(keys) == len(set(keys)), "duplicate keys in TSV")

    plat = {r["key"]: r for r in rows if r["record_type"] == "platform"}
    proc_rows = {r["key"]: r for r in rows if r["record_type"] == "process_disconnect"}
    uni = {r["key"]: r for r in rows if r["record_type"] == "unicorn"}
    cph_aud = [r for r in rows if r["record_type"] == "cph_row"]
    gap_rows = [r for r in rows if r["record_type"] == "source_gap"]
    check(
        len(plat) == 6 and len(proc_rows) == 1 and len(uni) == 4 and len(cph_aud) == 24 and len(gap_rows) == 1,
        "TSV record_type counts mismatch",
    )

    lin = Elf64(ref / "game/libgraphwarrust.so")
    verify_linux_2060(lin, plat["linux_2060"], proc_rows["linux_process_clear"])
    verify_unicorn_linux(lin, uni)
    syms_cache = verify_cross_platform(ref, plat)
    verify_cph_all_24(lin, syms_cache, cph_aud)
    verify_source_gap(gap_rows[0])
    n_neg = run_negative_tests(lin, ref, syms_cache, rows)

    print(
        f"OK: v3_gap_b2_effect_drawer verified 6 binaries (2 standalone + 4 inlined), "
        f"4 Unicorn paths (hot/empty/cold/untouched-fields), process::clear distinction, "
        f"24/24 cross_platform_helpers rows (sole erratum: row 22 EffectDrawer::clear_state), "
        f"full-column integrity across all 36 rows, source_gap at HEAD, and {n_neg}/{n_neg} negative tests."
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify Campaign v3 Task B2 (0x4eb2c0 EffectDrawer::clear_state).")
    ap.add_argument("--check", action="store_true", help="Run full positive + negative verification suite.")
    ap.add_argument("--ref-dir", default=None, help="Override path to .reference directory.")
    args = ap.parse_args(argv)
    if not args.check:
        ap.print_help()
        return 2
    try:
        run_check(args.ref_dir)
    except VerifyError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
