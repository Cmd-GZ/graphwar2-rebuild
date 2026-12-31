#!/usr/bin/env python3
"""Independent multi-platform binary verifier for Campaign v2 Task B (B1-B4).

Re-audits the 8 difficult adjudication targets from baseline fd0130d3:
  - B1: 0x43d1c0 (Arc<T>::drop_slow: closed 3-type ICF {Mutex<bool>, Mutex<ConnectionState>, u16})
  - B2: 0x460c20 (RawVec<T>::grow_one: closed 6-type ICF across 5 GOT slots / 20 FDEs / 68 sites)
  - B3: 0x52da20, 0x52fb80, 0x537c80 (C-08 remaining 3 third-party/std-io items)
  - B4: 0x438220, 0x438780, 0x438830 (3 __rust_begin_short_backtrace thread entries vs src/*.rs)

Design guarantees:
  1. Zero circularity: reads ONLY original shipping 2.0.60 binaries (Linux ELF,
     macOS x86_64/arm64 Mach-O, Android arm64 ELF, Windows x86_64 PE), the
     audited Rust source files (`src/*.rs` for B4 parity checks), and its own
     output TSV (`re/fixtures/v2_task_b_review.tsv`). Never reads any triage or
     previous campaign TSV.
  2. Safe under `python -O`: every check uses explicit `VerificationError`
     raises rather than `assert` statements.
  3. Includes built-in negative tests proving corrupted TSV rows, wrong slot/type
     counts, false B4 parity claims, and circular references are rejected.

Usage:
    .reference/venv/bin/python re/tools/v2_task_b_review.py --write
    .reference/venv/bin/python re/tools/v2_task_b_review.py --check
    .reference/venv/bin/python -O re/tools/v2_task_b_review.py --check
"""
from __future__ import annotations

import argparse
import ast
import bisect
import collections
import csv
import hashlib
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
TSV_PATH = RE_DIR / "fixtures" / "v2_task_b_review.tsv"

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"

TARGET_ORDER = (
    ("B1", 0x43D1C0),
    ("B2", 0x460C20),
    ("B3", 0x52DA20),
    ("B3", 0x52FB80),
    ("B3", 0x537C80),
    ("B4", 0x438220),
    ("B4", 0x438780),
    ("B4", 0x438830),
)

HEADER = [
    "task_id",
    "addr",
    "fde_size",
    "fde_sha256_16",
    "prev_status",
    "verdict",
    "proposed_cls",
    "proposed_sub",
    "inner_certainty",
    "behavioral_parity",
    "accounting_recommendation",
    "concrete_symbol",
    "linux_callers_and_slots",
    "cross_platform_witnesses",
    "evidence_grade",
    "evidence_detail",
]

VALID_TASKS = frozenset({"B1", "B2", "B3", "B4"})
VALID_VERDICTS = frozenset({
    "upgraded",
    "confirmed",
    "gap-flagged",
    "reclassify-recommended",
    "gap-and-reclassify",
})
VALID_CLASSES = frozenset({
    "implemented",
    "real-missing",
    "na:std-mono",
    "na:gdext-glue",
    "na:other",
    "unknown",
})
VALID_INNER = frozenset({"unique", "closed-icf", "partial", "unknown", "n/a"})
VALID_PARITY = frozenset({"n/a", "verified-live", "algo-only-unwired-prod", "divergences-found"})
VALID_GRADES = frozenset({"逐位", "观测", "推断", "未知"})
VALID_ACCOUNTING = frozenset({
    "update-symbol-and-upgrade-closed-icf",
    "adjudicate-c08-third-party-unique",
    "keep-unique-fix-conflicts-title",
    "keep-inlined-closure-flag-prod-wiring-gap",
    "reclassify-std-backtrace-thunk-avoid-double-count",
    "reclassify-std-backtrace-thunk-and-fix-src-divergences",
})

# Exact expected Linux call/jmp site map for B1 (13 FDEs, 23 sites).
EXPECTED_B1_SITES: dict[int, dict[int, list[int]]] = {
    0x9BAB68: {
        0x3B76C0: [0x3B774A, 0x3B780A],
        0x44F990: [0x44FFFE],
        0x4500C0: [0x451944, 0x4529CD, 0x453776, 0x4539DE],
        0x45EE00: [0x45EE26, 0x45EE63],
        0x45F9D0: [0x45FB08, 0x45FB9B],
        0x521700: [0x52174E, 0x5217E2],
    },
    0x9BB210: {
        0x3EDF30: [0x3EDFE5],
    },
    0x9BB950: {
        0x438880: [0x438A68],
        0x43B870: [0x43B8BA, 0x43B91E],
        0x43BA90: [0x43BABD],
        0x43C270: [0x43C299],
        0x47D180: [0x47D1DC, 0x47D264],
        0x524520: [0x52457C, 0x524628],
    },
}

# Exact expected Linux call site map for B2 (20 FDEs, 68 sites).
EXPECTED_B2_SITES: dict[int, dict[int, list[int]]] = {
    0x9BA7F0: {
        0x3A2E10: [0x3A3896],
        0x3EF990: [0x3EFBEE, 0x3EFCEC],
        0x3F0270: [0x3F041E],
        0x4C4C20: [0x4C4EB1, 0x4C5031, 0x4C51B1, 0x4C5330],
        0x4C6F40: [0x4C7CB9],
        0x4CF670: [0x4CFABA, 0x4CFC3D, 0x4CFDC0, 0x4CFF49, 0x4D00D8, 0x4D0466, 0x4D0678],
        0x4F57D0: [0x4F5C47, 0x4F62B8, 0x4F697C],
        0x4F90B0: [0x4F9B12, 0x4FAF9E],
    },
    0x9BAA18: {
        0x3AF430: [0x3AF575],
        0x461470: [0x4614C0],
    },
    0x9BACA0: {
        0x3C2530: [0x3C257D, 0x3C28D3, 0x3C2B1D],
    },
    0x9BBE48: {
        0x472470: [0x4726F7],
    },
    0x9BBE50: {
        0x4EBBE0: [0x4EBC64, 0x4EBD19, 0x4EBDFF, 0x4EBE3E, 0x4EBFC2],
        0x4ED670: [0x4EDAFF, 0x4EDB6A, 0x4EDBE4, 0x4EDE16, 0x4EDE57, 0x4EDE9B, 0x4EDEC9],
        0x4EE0E0: [0x4EE2E2],
        0x4EE720: [0x4EE89C, 0x4EE9B7, 0x4EEA8E, 0x4EEACD, 0x4EEC1A, 0x4EED02, 0x4EEDFC, 0x4EEE34],
        0x4EF020: [0x4EF2C5],
        0x4F5450: [0x4F565D, 0x4F56E4, 0x4F5749],
        0x51B440: [
            0x51BBFD, 0x51BC3D, 0x51C033, 0x51C073, 0x51C320,
            0x51C360, 0x51C65B, 0x51C69B, 0x51C915, 0x51C955,
        ],
        0x51D080: [0x51D8CC, 0x51D90C, 0x51DC21, 0x51DC6E, 0x51E17F, 0x51E1BF],
    },
}


class VerificationError(RuntimeError):
    """Explicit verification failure (immune to python -O)."""


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise VerificationError(msg)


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
    raise FileNotFoundError("cannot locate .reference directory")


class LinuxElf:
    """Self-contained ELF64 x86-64 parser & scanner for Linux 2.0.60 libgraphwarrust.so."""

    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        self.sha256 = hashlib.sha256(self.data).hexdigest()
        check(self.sha256 == LINUX_SO_SHA256, f"Linux ELF sha256 mismatch: {self.sha256}")

        if str(SCRIPT_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPT_DIR))
        from loc_xrefs import Elf, parse_eh_frame

        self._elf = Elf(str(path))
        self.secs = {s["name"]: s for s in self._elf.secs}
        eh = self.secs[".eh_frame"]
        raw_fdes = parse_eh_frame(self.data[eh["offset"] : eh["offset"] + eh["size"]], eh["addr"])
        self.fdes = sorted((lo, lo + sz) for lo, sz in raw_fdes if sz > 0)
        self.fde_lo = [lo for lo, _ in self.fdes]
        self.fde_map = {lo: hi for lo, hi in self.fdes}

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
                    self.sym_rel[r_off] = self.data[dynstr["offset"] + st_name : end].decode(
                        "ascii", "replace"
                    )

        self.rel_by_target: dict[int, list[int]] = collections.defaultdict(list)
        for slot, target in self.rel.items():
            self.rel_by_target[target].append(slot)
        for slots in self.rel_by_target.values():
            slots.sort()

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True
        self._text_scan = None

    def rd(self, va: int, n: int) -> bytes:
        for s in self._elf.secs:
            if s["size"] and s["addr"] <= va < s["addr"] + s["size"] and s["type"] != 8:
                o = s["offset"] + (va - s["addr"])
                return self.data[o : o + n]
        raise KeyError(f"unmapped VA {va:#x}")

    def u64(self, va: int) -> int:
        return struct.unpack("<Q", self.rd(va, 8))[0]

    def cstr(self, va: int, max_len: int = 128) -> str:
        raw = self.rd(va, max_len)
        end = raw.find(0)
        return raw[: end if end != -1 else max_len].decode("ascii", "replace")

    def sec_of(self, va: int) -> str:
        for s in self._elf.secs:
            if s["size"] and s["addr"] <= va < s["addr"] + s["size"]:
                return s["name"]
        return "?"

    def file_off_sec(self, off: int) -> str:
        for s in self._elf.secs:
            if s["type"] != 8 and s["offset"] <= off < s["offset"] + s["size"]:
                return s["name"]
        return "?"

    def raw_u64_file_hits(self, target: int) -> list[tuple[int, str]]:
        pat = struct.pack("<Q", target)
        hits: list[tuple[int, str]] = []
        pos = 0
        while True:
            idx = self.data.find(pat, pos)
            if idx == -1:
                break
            hits.append((idx, self.file_off_sec(idx)))
            pos = idx + 1
        return hits

    def fde_of(self, va: int) -> tuple[int, int]:
        i = bisect.bisect_right(self.fde_lo, va) - 1
        check(i >= 0, f"no FDE for {va:#x}")
        lo, hi = self.fdes[i]
        check(lo <= va < hi, f"{va:#x} outside FDE [{lo:#x}, {hi:#x})")
        return lo, hi

    def fde_bytes(self, va: int) -> tuple[int, bytes, str]:
        lo, hi = self.fde_of(va)
        check(lo == va, f"{va:#x} is not an FDE start (parent {lo:#x})")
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
            ln = self.u64(va + 8)
            line, col = struct.unpack("<II", self.rd(va + 16, 8))
            if not (0 < ln <= 300 and 0 < line < 400000 and 0 < col < 4000):
                return None
            raw = self.rd(ptr, ln)
            if len(raw) != ln or not all(0x20 <= b < 0x7F for b in raw):
                return None
            txt = raw.decode("ascii")
            if ".rs" in txt or "/src/" in txt:
                return txt, line, col
        except Exception:
            return None
        return None

    def fn_locations(self, va: int) -> list[tuple[str, int, int]]:
        locs = set()
        for ins in self.disasm_fde(va):
            t = self.rip_target(ins)
            if t is not None:
                loc = self.location_at(t)
                if loc:
                    locs.add(loc)
        return sorted(locs)

    def scan_text(self):
        if self._text_scan is not None:
            return self._text_scan
        text = self.secs[".text"]
        t_addr = text["addr"]
        t_bytes = self.data[text["offset"] : text["offset"] + text["size"]]
        calls: dict[int, list[int]] = collections.defaultdict(list)
        jmps: dict[int, list[int]] = collections.defaultdict(list)
        rip_refs: dict[int, list[tuple[int, str]]] = collections.defaultdict(list)
        leas: dict[int, list[int]] = collections.defaultdict(list)

        md_lite = Cs(CS_ARCH_X86, CS_MODE_64)
        md_lite.skipdata = True
        rip_re = re.compile(r"\[rip ([+-]) 0x([0-9a-f]+)\]")
        for ad, sz, mnem, op in md_lite.disasm_lite(t_bytes, t_addr):
            if mnem == "call" and op.startswith("0x"):
                calls[int(op, 16)].append(ad)
            elif mnem == "jmp" and op.startswith("0x"):
                jmps[int(op, 16)].append(ad)
            elif "[rip " in op:
                m = rip_re.search(op)
                if m:
                    disp = int(m.group(2), 16)
                    if m.group(1) == "-":
                        disp = -disp
                    tgt = ad + sz + disp
                    rip_refs[tgt].append((ad, mnem))
                    if mnem == "lea":
                        leas[tgt].append(ad)
        self._text_scan = (calls, jmps, rip_refs, leas)
        return self._text_scan

    def direct_call_fns(self, va: int) -> list[int]:
        calls, _, _, _ = self.scan_text()
        return sorted({self.fde_of(c)[0] for c in calls.get(va, [])})

    def direct_jmp_fns(self, va: int) -> list[int]:
        _, jmps, _, _ = self.scan_text()
        return sorted({self.fde_of(j)[0] for j in jmps.get(va, [])})

    def lea_fns(self, va: int) -> list[int]:
        _, _, _, leas = self.scan_text()
        return sorted({self.fde_of(a)[0] for a in leas.get(va, [])})

    def slot_sites_by_fde(self, slot: int) -> dict[int, list[int]]:
        _, _, rip_refs, _ = self.scan_text()
        by_fde: dict[int, list[int]] = collections.defaultdict(list)
        for ad, _ in rip_refs.get(slot, []):
            by_fde[self.fde_of(ad)[0]].append(ad)
        return {k: sorted(v) for k, v in sorted(by_fde.items())}

    def class_id_name(self, getter_va: int) -> str:
        init_va = None
        for ins in self.disasm_fde(getter_va):
            if ins.mnemonic == "call" and ins.operands and ins.operands[0].type == X86_OP_IMM:
                init_va = ins.operands[0].imm
                break
        check(init_va is not None, f"no init call in ClassId getter {getter_va:#x}")
        vt = None
        for ins in self.disasm_fde(init_va):
            if ins.mnemonic == "lea" and ins.op_str.startswith("rcx, [rip"):
                vt = self.rip_target(ins)
                break
        check(vt is not None and (vt + 0x18) in self.rel, f"no closure vtable in {init_va:#x}")
        fn_va = self.rel[vt + 0x18]
        insns = self.disasm_fde(fn_va)
        for idx, ins in enumerate(insns):
            if ins.mnemonic == "lea" and (
                ins.op_str.startswith("rdi, [rip") or ins.op_str.startswith("rsi, [rip")
            ):
                ptr = self.rip_target(ins)
                for nxt in insns[idx + 1 : idx + 6]:
                    if nxt.mnemonic == "mov" and (
                        nxt.op_str.startswith("esi, ") or nxt.op_str.startswith("edx, ")
                    ):
                        ln = nxt.operands[1].imm
                        return self.rd(ptr, ln).decode("ascii")
        raise VerificationError(f"cannot decode ClassId name from {getter_va:#x}")


class CrossPlatformWitnesses:
    """Loads read-only symbol tables from macOS x86_64/arm64, Android arm64, and Windows PE."""

    def __init__(self, ref: Path):
        if str(SCRIPT_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPT_DIR))
        import audit194_g6_libs as g6

        self.mac_x64 = g6.Mac(ref / "macos" / "libgraphwarrust-x86_64.dylib")
        self.mac_arm = g6.Mac(ref / "macos" / "libgraphwarrust-arm64.dylib")
        self.and_path = ref / "steam" / "android-2.0.60" / "libgraphwarrust.so"
        self.win_path = ref / "windows" / "graphwarrust-2.0.60.dll"
        self.and_syms = self._nm_syms(self.and_path)
        self.win_syms = self._nm_syms(self.win_path)
        self.and_data = self.and_path.read_bytes()
        self.win_data = self.win_path.read_bytes()

    @staticmethod
    def _nm_syms(path: Path) -> dict[int, list[str]]:
        out = subprocess.check_output(["nm", "-nC", str(path)], text=True, errors="ignore")
        by_addr: dict[int, list[str]] = collections.defaultdict(list)
        for line in out.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and len(parts[1]) == 1 and parts[2] not in ("$x", "$d"):
                try:
                    by_addr[int(parts[0], 16)].append(parts[2])
                except ValueError:
                    pass
        return by_addr

    def and_disasm(self, va: int, nbytes: int) -> list:
        e_phoff = struct.unpack_from("<Q", self.and_data, 32)[0]
        e_phentsize, e_phnum = struct.unpack_from("<HH", self.and_data, 54)
        for i in range(e_phnum):
            o = e_phoff + i * e_phentsize
            pt, _, poff, pva, _, pfsz, _, _ = struct.unpack_from("<IIQQQQQQ", self.and_data, o)
            if pt == 1 and pva <= va < pva + pfsz:
                raw = self.and_data[poff + (va - pva) : poff + (va - pva) + nbytes]
                return list(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(raw, va))
        raise VerificationError(f"Android VA {va:#x} unmapped")

    def win_disasm(self, va: int, nbytes: int) -> list:
        pe_off = struct.unpack_from("<I", self.win_data, 0x3C)[0]
        n_secs = struct.unpack_from("<H", self.win_data, pe_off + 6)[0]
        opt_sz = struct.unpack_from("<H", self.win_data, pe_off + 20)[0]
        img_base = struct.unpack_from("<Q", self.win_data, pe_off + 24 + 24)[0]
        for i in range(n_secs):
            so = pe_off + 24 + opt_sz + i * 40
            _, rva, rsz, raw = struct.unpack_from("<IIII", self.win_data, so + 8)
            s = img_base + rva
            if s <= va < s + rsz:
                buf = self.win_data[raw + (va - s) : raw + (va - s) + nbytes]
                return list(Cs(CS_ARCH_X86, CS_MODE_64).disasm(buf, va))
        raise VerificationError(f"Windows VA {va:#x} unmapped")

    def win_vtable_size(self, slot_target: int) -> list[int]:
        pe_off = struct.unpack_from("<I", self.win_data, 0x3C)[0]
        n_secs = struct.unpack_from("<H", self.win_data, pe_off + 6)[0]
        opt_sz = struct.unpack_from("<H", self.win_data, pe_off + 20)[0]
        for i in range(n_secs):
            so = pe_off + 24 + opt_sz + i * 40
            name = self.win_data[so : so + 8].rstrip(b"\x00").decode("ascii", "replace")
            if name == ".rdata":
                _, rva, rsz, raw = struct.unpack_from("<IIII", self.win_data, so + 8)
                rdata = self.win_data[raw : raw + rsz]
                pat = struct.pack("<Q", slot_target)
                sizes = []
                pos = 0
                while True:
                    ix = rdata.find(pat, pos)
                    if ix == -1:
                        break
                    if ix >= 0x70:
                        _, sz, _ = struct.unpack_from("<QQQ", rdata, ix - 0x70)
                        sizes.append(sz)
                    pos = ix + 8
                return sizes
        raise VerificationError("Windows PE missing .rdata")


def verify_b1(elf: LinuxElf, xp: CrossPlatformWitnesses, expected_slots: list[int] | None = None) -> dict[str, str]:
    va = 0x43D1C0
    sz, _, sha16 = elf.fde_bytes(va)
    check(sz == 0x21, f"B1 0x43d1c0 size {sz:#x} != 0x21")
    insns = elf.disasm_fde(va)
    check(any("lock dec" in f"{i.mnemonic} {i.op_str}" for i in insns), "B1 missing lock dec")
    check(any(i.mnemonic == "mov" and i.op_str == "esi, 0x18" for i in insns), "B1 missing ArcInner size 0x18")
    check(any(i.mnemonic == "mov" and i.op_str == "edx, 8" for i in insns), "B1 missing align 8")
    check(
        any(i.mnemonic == "jmp" and elf.rel.get(elf.rip_target(i)) == 0x528070 for i in insns),
        "B1 missing tail-jmp to __rust_dealloc 0x528070",
    )

    # Exhaustive reference enumeration
    check(elf.direct_call_fns(va) == [], "B1 unexpected direct calls")
    check(elf.direct_jmp_fns(va) == [], "B1 unexpected direct jmps")
    check(elf.lea_fns(va) == [], "B1 unexpected direct leas")
    slots = elf.rel_by_target.get(va, [])
    exp_slots = expected_slots if expected_slots is not None else [0x9BAB68, 0x9BB210, 0x9BB950]
    check(slots == exp_slots, f"B1 GOT slots {[hex(s) for s in slots]} != {[hex(s) for s in exp_slots]}")
    raw_hits = elf.raw_u64_file_hits(va)
    check(len(raw_hits) == 3 and all(sec == ".rela.dyn" for _, sec in raw_hits), f"B1 raw hits: {raw_hits}")

    # Verify exact 13 FDEs / 23 sites
    got_map = {sl: elf.slot_sites_by_fde(sl) for sl in slots}
    check(got_map == EXPECTED_B1_SITES, f"B1 caller/site mismatch: {got_map}")

    # Prove GOT 0x9bb210 -> 0x3edf30 is Arc<u16> (raw 2-byte word at [r14+0x10], NOT Mutex!)
    ins_3edf30 = elf.disasm_fde(0x3EDF30)
    check(
        any(i.mnemonic == "movzx" and i.op_str == "ebp, word ptr [r14 + 0x10]" for i in ins_3edf30),
        "B1 0x3edf30 missing raw u16 load word ptr [r14 + 0x10]",
    )
    check(any(i.mnemonic == "pcmpeqb" for i in ins_3edf30), "B1 0x3edf30 missing TypeId pcmpeqb")
    check(elf.direct_call_fns(0x3EDF30) == [0x4377B0], "B1 0x3edf30 sole caller != 0x4377b0")
    check(elf.direct_call_fns(0x4377B0) == [0x3BD640], "B1 0x4377b0 sole caller != 0x3bd640")
    check(
        any("clap_builder-4.5.11" in f for f, _, _ in elf.fn_locations(0x3BD640)),
        "B1 0x3bd640 missing clap_builder-4.5.11 location",
    )

    # Prove 0x9bab68 FDEs (all 6) & 0x43b870 (on 0x9bb950!) pair with 0x43d6b0 (Arc<Mutex<GameInfo>>)
    for fn in (0x3B76C0, 0x44F990, 0x4500C0, 0x45EE00, 0x45F9D0, 0x521700, 0x43B870):
        fn_gots = {elf.rel[elf.rip_target(i)] for i in elf.disasm_fde(fn) if elf.rip_target(i) in elf.rel}
        check(0x43D6B0 in fn_gots, f"B1 {fn:#x} missing paired Arc<Mutex<GameInfo>>::drop_slow 0x43d6b0")
    # Prove remaining 5 FDEs on 0x9bb950 belong to GraphwarClientConnectionHandler
    for fn in (0x438880, 0x43BA90, 0x43C270):
        fn_gots = {elf.rel[elf.rip_target(i)] for i in elf.disasm_fde(fn) if elf.rip_target(i) in elf.rel}
        check(0x43D450 in fn_gots, f"B1 {fn:#x} missing paired Arc<Mutex<Option<TcpStream>>>::drop_slow 0x43d450")
    for fn in (0x47D180, 0x524520):
        fn_insns = elf.disasm_fde(fn)
        check(
            any(i.mnemonic == "mov" and i.op_str == "esi, 0x88" for i in fn_insns),
            f"B1 {fn:#x} missing GraphwarClientConnectionHandler RcBox size 0x88",
        )

    # Cross-platform corroboration (macOS x86_64/arm64, Android arm64, Windows PE)
    m64_e50 = set(xp.mac_x64.demangle_all(0xC2E50))
    m64_f70 = set(xp.mac_x64.demangle_all(0xC2F70))
    check(
        m64_e50 == {
            "<alloc::sync::Arc<std::sync::poison::mutex::Mutex<graphwarrust::graphwar_client_connection_handler::ConnectionState>>>::drop_slow",
            "<alloc::sync::Arc<std::sync::poison::mutex::Mutex<bool>>>::drop_slow",
        },
        f"B1 macOS x86_64 0xc2e50 mismatch: {m64_e50}",
    )
    check(m64_f70 == {"<alloc::sync::Arc<u16>>::drop_slow"}, f"B1 macOS x86_64 0xc2f70 mismatch: {m64_f70}")
    check(
        xp.mac_x64.demangle_all(0x217E0) == ["<clap_builder::util::any_value::AnyValue>::downcast_into::<u16>"],
        "B1 macOS x86_64 0x217e0 mismatch",
    )
    check(len(xp.mac_arm.demangle_all(0xDE8DC)) == 2, "B1 macOS arm64 0xde8dc count != 2")
    check(xp.mac_arm.demangle_all(0xDEA28) == ["<alloc::sync::Arc<u16>>::drop_slow"], "B1 macOS arm64 0xdea28 mismatch")
    and_b1 = xp.and_syms.get(0x45EED0, [])
    check(
        len(and_b1) == 3 and all(s == "alloc::sync::Arc<T,A>::drop_slow" for s in and_b1),
        f"B1 Android 0x45eed0 mismatch: {and_b1}",
    )
    and_insns = xp.and_disasm(0x45EED0, 0x38)
    check(any(i.mnemonic == "mov" and i.op_str == "w1, #0x18" for i in and_insns), "B1 Android missing #0x18")
    win_b1 = xp.win_syms.get(0x18007F450, [])
    check(
        len(win_b1) == 3 and all(s == "alloc::sync::Arc<T,A>::drop_slow" for s in win_b1),
        f"B1 Windows 0x18007f450 mismatch: {win_b1}",
    )

    return {
        "task_id": "B1",
        "addr": "0x43d1c0",
        "fde_size": f"{sz:#x}",
        "fde_sha256_16": sha16,
        "prev_status": "partial",
        "verdict": "upgraded",
        "proposed_cls": "na:std-mono",
        "proposed_sub": "spec-rc",
        "inner_certainty": "closed-icf",
        "behavioral_parity": "n/a",
        "accounting_recommendation": "update-symbol-and-upgrade-closed-icf",
        "concrete_symbol": (
            "<alloc::sync::Arc<T [3-type closed-ICF: std::sync::poison::mutex::Mutex<bool> | "
            "std::sync::poison::mutex::Mutex<graphwarrust::graphwar_client_connection_handler::ConnectionState> | u16]>>::drop_slow"
        ),
        "linux_callers_and_slots": (
            "3 GOT slots (0x9bab68:6 FDE/13 sites [Mutex<bool>], 0x9bb210:1 FDE/1 site 0x3edf30 [u16], "
            "0x9bb950:6 FDE/9 sites [0x43b870 Mutex<bool> + 5 FDE Mutex<ConnectionState>]); 13 FDEs / 23 sites total; 0 direct/lea/vtable"
        ),
        "cross_platform_witnesses": (
            "macOS x86_64 0xc2e50(2x)+0xc2f70(Arc<u16>) & 0x217e0; macOS arm64 0xde8dc(2x)+0xdea28(Arc<u16>) & 0x13b37c; "
            "Android 0x45eed0(3x,0x18B); Windows 0x18007f450(3x)"
        ),
        "evidence_grade": "观测",
        "evidence_detail": (
            "Upgrades B1 from partial Arc<Mutex<T>> to provably closed 3-type Arc<T>::drop_slow ICF. "
            "All 23/23 sites across 13/13 FDEs verified: 15 sites/7 FDEs drop Arc<Mutex<bool>> (paired with 0x43d6b0), "
            "7 sites/5 FDEs drop Arc<Mutex<ConnectionState>> (paired with 0x43d450 or RcBox 0x88), and GOT 0x9bb210 sole caller "
            "0x3edf30 (AnyValue::downcast_into::<u16> <- 0x4377b0 <- 0x3bd640 clap_builder-4.5.11) reads raw 2B word [r14+0x10] "
            "proving Arc<u16> (NOT Mutex). Also proves 1 GOT slot != 1 type (0x9bb950 holds both Mutex<bool> in 0x43b870 & ConnectionState)."
        ),
    }


def verify_b2(elf: LinuxElf, xp: CrossPlatformWitnesses, expected_type_count: int = 6) -> dict[str, str]:
    va = 0x460C20
    sz, _, sha16 = elf.fde_bytes(va)
    check(sz == 0x64, f"B2 0x460c20 size {sz:#x} != 0x64")
    insns = elf.disasm_fde(va)
    check(any(i.mnemonic == "mov" and i.op_str == "r8d, 8" for i in insns), "B2 missing align=8")
    check(any(i.mnemonic == "mov" and i.op_str == "r9d, 0x10" for i in insns), "B2 missing elem_size=0x10")
    check(
        any(i.mnemonic == "call" and i.operands and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == 0x460FA0 for i in insns),
        "B2 missing finish_grow 0x460fa0",
    )

    # Exhaustive reference enumeration
    check(elf.direct_call_fns(va) == [], "B2 unexpected direct calls")
    check(elf.direct_jmp_fns(va) == [], "B2 unexpected direct jmps")
    check(elf.lea_fns(va) == [], "B2 unexpected direct leas")
    slots = elf.rel_by_target.get(va, [])
    check(slots == [0x9BA7F0, 0x9BAA18, 0x9BACA0, 0x9BBE48, 0x9BBE50], f"B2 GOT slots mismatch: {[hex(s) for s in slots]}")
    raw_hits = elf.raw_u64_file_hits(va)
    check(len(raw_hits) == 5 and all(sec == ".rela.dyn" for _, sec in raw_hits), f"B2 raw hits: {raw_hits}")

    got_map = {sl: elf.slot_sites_by_fde(sl) for sl in slots}
    check(got_map == EXPECTED_B2_SITES, f"B2 caller/site mismatch: {got_map}")

    # Concrete element type proofs per GOT slot (never relying on stride=16/align=8 alone!)
    # 1. GOT 0x9ba7f0: 21 sites across 8 FDEs push (ptr, FnMut(&str) vtable) into [btn + 0x38/+0x40/+0x48]
    for fn, sites in EXPECTED_B2_SITES[0x9BA7F0].items():
        fn_insns = elf.disasm_fde(fn)
        idx_by_addr = {i.address: k for k, i in enumerate(fn_insns)}
        for s_ad in sites:
            k = idx_by_addr[s_ad]
            prev = fn_insns[k - 1]
            check(prev.mnemonic == "lea" and "+ 0x38]" in prev.op_str, f"B2 {s_ad:#x} not GraphwarButton::subscribers +0x38")
            vt_leas = [fn_insns[j] for j in range(k + 1, min(len(fn_insns), k + 10)) if fn_insns[j].mnemonic == "lea" and "rip" in fn_insns[j].op_str]
            check(bool(vt_leas) and elf.sec_of(elf.rip_target(vt_leas[0])) == ".data.rel.ro", f"B2 {s_ad:#x} missing closure vtable store")

    # 2. GOT 0x9baa18: SHARED by 2 distinct types!
    #    - 0x3af430 calls 0x4490a0 -> ClassId getter 0x8aa930 ('Button') => Gd<Button>
    #    - 0x461470 has minimp4/src/lib.rs:47 and calls 0x91e090 (CString::new) => CString
    check(
        any(i.mnemonic == "call" and i.operands and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == 0x4490A0 for i in elf.disasm_fde(0x3AF430)),
        "B2 0x3af430 missing try_cast::<Button> 0x4490a0",
    )
    check(elf.class_id_name(0x8AA930) == "Button", "B2 0x8aa930 ClassId != Button")
    check(
        any(elf.rel.get(elf.rip_target(i)) == 0x8AA930 for i in elf.disasm_fde(0x4490A0)),
        "B2 0x4490a0 missing Button ClassId getter 0x8aa930",
    )
    check(
        any("minimp4/src/lib.rs" in f and line == 47 for f, line, _ in elf.fn_locations(0x461470)),
        "B2 0x461470 missing minimp4/src/lib.rs:47",
    )
    check(
        any(elf.rel.get(elf.rip_target(i)) == 0x91E090 for i in elf.disasm_fde(0x461470)),
        "B2 0x461470 missing CString::new 0x91e090",
    )

    # 3. GOT 0x9baca0: 0x3c2530 (3 sites) stores two f64s via movsd => Vector2D<f64>
    ins_3c2530 = elf.disasm_fde(0x3C2530)
    idx_3c = {i.address: k for k, i in enumerate(ins_3c2530)}
    for s_ad in EXPECTED_B2_SITES[0x9BACA0][0x3C2530]:
        k = idx_3c[s_ad]
        movsds = [ins_3c2530[j] for j in range(k + 1, min(len(ins_3c2530), k + 12)) if ins_3c2530[j].mnemonic == "movsd"]
        check(len(movsds) >= 2, f"B2 0x3c2530 site {s_ad:#x} missing dual f64 movsd writes")

    # 4. GOT 0x9bbe48: 0x472470 (1 site) stores ZST closure (1, vt@0x959350 -> +0x18=0x47b190) => Box<dyn FnMut(&mut GSM)>
    ins_472470 = elf.disasm_fde(0x472470)
    k_472 = next(k for k, i in enumerate(ins_472470) if i.address == 0x4726F7)
    check(
        any(ins_472470[j].mnemonic == "lea" and elf.rip_target(ins_472470[j]) == 0x959350 for j in range(k_472 + 1, k_472 + 10)),
        "B2 0x472470@0x4726f7 missing FnMut(&mut GSM) vtable 0x959350",
    )
    check(elf.rel.get(0x959350 + 0x18) == 0x47B190, "B2 vt 0x959350+0x18 != 0x47b190")

    # 5. GOT 0x9bbe50: 41 sites across 8 FDEs (math_function, polish_notation_converter, evolutionator) => FunctionToken
    for fn, mod_needle in [
        (0x4EBBE0, "src/math_function.rs"),
        (0x4ED670, "src/math_function.rs"),
        (0x4EE720, "src/math_function.rs"),
        (0x4F5450, "src/polish_notation_converter.rs"),
        (0x51B440, "src/graphwar_function_evolutionator.rs"),
        (0x51D080, "src/graphwar_function_evolutionator.rs"),
    ]:
        check(any(f == mod_needle for f, _, _ in elf.fn_locations(fn)), f"B2 {fn:#x} missing {mod_needle}")
    for fn in (0x4EE0E0, 0x4EF020):
        check(set(elf.direct_call_fns(fn)) >= {0x51B440, 0x51D080}, f"B2 {fn:#x} missing evolutionator callers")

    # Cross-platform 6/6 corroboration across all 4 sibling binaries
    m64_syms = set(xp.mac_x64.demangle_all(0x594C00))
    exp_m64 = {
        "<alloc::raw_vec::RawVec<graphwarrust::function_token::FunctionToken>>::grow_one",
        "<alloc::raw_vec::RawVec<godot_core::obj::gd::Gd<godot_core::gen::classes::button::re_export::Button>>>::grow_one",
        "<alloc::raw_vec::RawVec<alloc::boxed::Box<dyn for<'a> core::ops::function::FnMut<(&'a str,), Output = ()>>>>::grow_one",
        "<alloc::raw_vec::RawVec<alloc::boxed::Box<dyn for<'a> core::ops::function::FnMut<(&'a mut graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager,), Output = ()>>>>::grow_one",
        "<alloc::raw_vec::RawVec<vector2d::Vector2D<f64>>>::grow_one",
        "<alloc::raw_vec::RawVec<alloc::ffi::c_str::CString>>::grow_one",
    }
    check(len(m64_syms) == expected_type_count and m64_syms == exp_m64, f"B2 macOS x86_64 0x594c00 mismatch: {m64_syms}")
    marm_syms = xp.mac_arm.demangle_all(0x4C7F60)
    check(len(marm_syms) == expected_type_count, f"B2 macOS arm64 0x4c7f60 count {len(marm_syms)} != {expected_type_count}")
    and_b2 = xp.and_syms.get(0x3ED5A8, [])
    check(
        len(and_b2) == expected_type_count and all(s == "alloc::raw_vec::RawVec<T,A>::grow_one" for s in and_b2),
        f"B2 Android 0x3ed5a8 count mismatch: {len(and_b2)}",
    )
    and_b2_ins = xp.and_disasm(0x3ED5A8, 0x30)
    check(
        any(i.mnemonic == "mov" and i.op_str == "w4, #8" for i in and_b2_ins)
        and any(i.mnemonic == "mov" and i.op_str == "w5, #0x10" for i in and_b2_ins),
        "B2 Android 0x3ed5a8 missing align=8 / elem_size=0x10",
    )
    win_b2 = xp.win_syms.get(0x1801A3A80, [])
    check(
        len(win_b2) == expected_type_count and all(s == "alloc::raw_vec::RawVec<T,A>::grow_one" for s in win_b2),
        f"B2 Windows 0x1801a3a80 count mismatch: {len(win_b2)}",
    )

    return {
        "task_id": "B2",
        "addr": "0x460c20",
        "fde_size": f"{sz:#x}",
        "fde_sha256_16": sha16,
        "prev_status": "partial",
        "verdict": "upgraded",
        "proposed_cls": "na:std-mono",
        "proposed_sub": "spec-std",
        "inner_certainty": "closed-icf",
        "behavioral_parity": "n/a",
        "accounting_recommendation": "update-symbol-and-upgrade-closed-icf",
        "concrete_symbol": (
            "<alloc::raw_vec::RawVec<T [6-type closed-ICF: Box<dyn FnMut(&str)> | Gd<Button> | CString | "
            "Vector2D<f64> | Box<dyn FnMut(&mut GraphwarGameStateManager)> | FunctionToken]>>::grow_one"
        ),
        "linux_callers_and_slots": (
            "5 GOT slots (0x9ba7f0:8 FDE/21 sites [Box<dyn FnMut(&str)>], 0x9baa18:2 FDE/2 sites [0x3af430 Gd<Button> + 0x461470 CString], "
            "0x9baca0:1 FDE/3 sites [Vector2D<f64>], 0x9bbe48:1 FDE/1 site [Box<dyn FnMut(&mut GSM)>], "
            "0x9bbe50:8 FDE/41 sites [FunctionToken]); 20 FDEs / 68 sites total; 0 direct/lea/vtable"
        ),
        "cross_platform_witnesses": (
            "macOS x86_64 0x594c00(exact 6 syms); macOS arm64 0x4c7f60(exact 6 syms); "
            "Android 0x3ed5a8(6x,align=8,sz=0x10); Windows 0x1801a3a80(6x)"
        ),
        "evidence_grade": "观测",
        "evidence_detail": (
            "Upgrades B2 from partial 5-slot/5-type to provably closed 6-type ICF matching all 5 binaries (6/6). "
            "Previous audit missed the 6th type by collapsing the two distinct Box<dyn FnMut(...)> trait objects "
            "(FnMut(&str) on 0x9ba7f0 vs FnMut(&mut GraphwarGameStateManager) on 0x9bbe48) and assuming 1 GOT slot == 1 type "
            "(GOT 0x9baa18 is shared by Gd<Button> in 0x3af430 [ClassId 'Button'] and CString in 0x461470 [minimp4/src/lib.rs:47]). "
            "All 68/68 sites verified by pushed payload/vtable/ClassId/drop-glue."
        ),
    }


def verify_b3_52da20(elf: LinuxElf, xp: CrossPlatformWitnesses) -> dict[str, str]:
    va = 0x52DA20
    sz, _, sha16 = elf.fde_bytes(va)
    check(sz == 0x24D, f"B3 0x52da20 size {sz:#x} != 0x24d")
    check(elf.direct_call_fns(va) == [0x592CB0], "B3 0x52da20 sole caller != 0x592cb0")
    check(elf.direct_jmp_fns(va) == [] and elf.lea_fns(va) == [] and elf.rel_by_target.get(va, []) == [], "B3 0x52da20 extra refs")
    insns = elf.disasm_fde(va)
    check(any(i.mnemonic == "mov" and i.op_str == "edx, 0x248" for i in insns), "B3 0x52da20 missing 0x248B Connection copy")
    check(any(i.mnemonic == "cmp" and i.op_str == "dword ptr [rsp + 0x128], 2" for i in insns), "B3 0x52da20 missing state cmp 2")
    check(any(i.mnemonic == "call" and i.operands and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == 0x57EAC0 for i in insns), "B3 0x52da20 missing bytes.rs:571 callee 0x57eac0")
    check(any("bytes-1.6.1/src/bytes.rs" in f and line == 571 for f, line, _ in elf.fn_locations(0x57EAC0)), "B3 0x57eac0 missing bytes.rs:571")
    locs_592 = elf.fn_locations(0x592CB0)
    check(
        any("hyper-1.4.1/src/client/conn/http1.rs" in f and line == 598 for f, line, _ in locs_592)
        and any("hyper-1.4.1/src/client/conn/http1.rs" in f and line == 601 for f, line, _ in locs_592),
        f"B3 0x592cb0 missing http1.rs:598/601: {locs_592}",
    )
    check(elf.direct_call_fns(0x592CB0) == [0x571960], "B3 0x592cb0 sole caller != 0x571960")
    check(any("futures-util-0.3.30/src/future/future/map.rs" in f for f, _, _ in elf.fn_locations(0x571960)), "B3 0x571960 missing map.rs")

    # Windows PE witness: 0x18025d180 (UpgradeableConnection::poll) calls 0x18024c500 (Connection<T,B>::into_parts)
    check(
        xp.win_syms.get(0x18024C500) == ["hyper::client::conn::http1::Connection<T,B>::into_parts"],
        f"B3 Windows 0x18024c500 mismatch: {xp.win_syms.get(0x18024C500)}",
    )
    win_ins = xp.win_disasm(0x18024C500, 0xA0)
    check(any(i.mnemonic == "mov" and i.op_str == "r8d, 0x248" for i in win_ins), "B3 Windows 0x18024c500 missing 0x248B copy")
    win_poll = xp.win_disasm(0x18025D180, 0x120)
    check(any(i.mnemonic == "call" and i.op_str == "0x18024c500" for i in win_poll), "B3 Windows UpgradeableConnection::poll missing call 0x18024c500")

    # macOS x86_64/arm64 confirm unique (reqwest::connect::Conn, reqwest::async_impl::body::Body) instantiation
    for mac_label, mac_obj in (("macOS x86_64", xp.mac_x64), ("macOS arm64", xp.mac_arm)):
        http1_conns = [
            d for a, rs in mac_obj.all_syms.items()
            if any("http1" in r and "Connection" in r for r in rs)
            for d in mac_obj.demangle_all(a)
            if "client::conn::http1" in d and "Connection<" in d
        ]
        check(
            bool(http1_conns) and all("reqwest::connect::Conn, reqwest::async_impl::body::Body" in d for d in http1_conns),
            f"B3 {mac_label} unexpected http1::Connection instantiations: {http1_conns}",
        )

    return {
        "task_id": "B3",
        "addr": "0x52da20",
        "fde_size": f"{sz:#x}",
        "fde_sha256_16": sha16,
        "prev_status": "unresolved-c08",
        "verdict": "upgraded",
        "proposed_cls": "na:other",
        "proposed_sub": "third-party",
        "inner_certainty": "unique",
        "behavioral_parity": "n/a",
        "accounting_recommendation": "adjudicate-c08-third-party-unique",
        "concrete_symbol": "<hyper::client::conn::http1::Connection<reqwest::connect::Conn, reqwest::async_impl::body::Body>>::into_parts",
        "linux_callers_and_slots": "sole direct caller 0x592cb0 (UpgradeableConnection::poll, hyper-1.4.1/src/client/conn/http1.rs:598,601) <- 0x571960 (futures-util map.rs); 0 GOT/vtable slots",
        "cross_platform_witnesses": (
            "Windows 0x18024c500 (hyper::client::conn::http1::Connection<T,B>::into_parts, 0x248B copy, called by 0x18025d180); "
            "macOS x86_64 0x1cb3e0/0x1d8c40 & arm64 0x1b64d0/0x1ca1ac & Android 0x537bc0 (unique <Conn, Body>)"
        ),
        "evidence_grade": "观测",
        "evidence_detail": (
            "Resolves C-08 remaining item 1/2: sole caller 0x592cb0 (http1.rs:598,601) matches Windows 0x18025d180 calling "
            "0x18024c500 (Connection<T,B>::into_parts) with identical 0x248B memcpy, bytes.rs:571 split, state cmp 2, and 0x38B "
            "Parts<I> sret write (0x52a7c0 drops fat Box<dyn AsyncConnWithInfo>). macOS x86_64/arm64 & Android prove only one "
            "concrete http1::Connection<I,B> exists: <reqwest::connect::Conn, reqwest::async_impl::body::Body>."
        ),
    }


def verify_b3_52fb80(elf: LinuxElf, xp: CrossPlatformWitnesses, expected_arc_sz: int = 0x48) -> dict[str, str]:
    va = 0x52FB80
    sz, _, sha16 = elf.fde_bytes(va)
    check(sz == 0x225, f"B3 0x52fb80 size {sz:#x} != 0x225")
    check(elf.direct_call_fns(va) == [0x5805D0], "B3 0x52fb80 sole caller != 0x5805d0")
    check(elf.direct_jmp_fns(va) == [] and elf.lea_fns(va) == [] and elf.rel_by_target.get(va, []) == [], "B3 0x52fb80 extra refs")
    check(
        any("tokio-1.39.2/src/sync/oneshot.rs" in f and line == 1116 for f, line, _ in elf.fn_locations(va)),
        "B3 0x52fb80 missing oneshot.rs:1116",
    )
    check(
        any("reqwest-0.12.5/src/blocking/wait.rs" in f for f, _, _ in elf.fn_locations(0x5805D0)),
        "B3 0x5805d0 missing reqwest/src/blocking/wait.rs",
    )

    # Verify ArcInner drop_slow 0x598120 (size 0x48) vs all 3 other siblings:
    # 0x697f60 (0x6962a0 size 0x40, &mut Receiver<()>), 0x52fdb0 (0x598790 size 0xc0), 0x52f8e0 (0x598250 size 0x140)
    insns = elf.disasm_fde(va)
    check(any(elf.rel.get(elf.rip_target(i)) == 0x598120 for i in insns), "B3 0x52fb80 missing ArcInner::drop_slow 0x598120")
    check(
        any(i.mnemonic == "call" and i.operands and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == 0x52A6F0 for i in insns),
        "B3 0x52fb80 missing unwind reqwest::error::Error drop 0x52a6f0",
    )
    exp_sz_hex = f"esi, {expected_arc_sz:#x}"
    check(any(i.mnemonic == "mov" and i.op_str == exp_sz_hex for i in elf.disasm_fde(0x598120)), f"B3 0x598120 missing {exp_sz_hex}")
    check(any(i.mnemonic == "mov" and i.op_str == "esi, 0x140" for i in elf.disasm_fde(0x598250)), "B3 0x598250 missing 0x140")
    check(any(i.mnemonic == "mov" and i.op_str == "esi, 0xc0" for i in elf.disasm_fde(0x598790)), "B3 0x598790 missing 0xc0")
    check(any(i.mnemonic == "mov" and i.op_str == "esi, 0x40" for i in elf.disasm_fde(0x6962A0)), "B3 0x6962a0 missing 0x40")

    # Verify exact 4-for-4 global bijection of tokio-1.39.2/src/sync/oneshot.rs:1116 Receiver::poll FDEs in Linux
    dr = elf.secs[".data.rel.ro"]
    oneshot_1116_fns: set[int] = set()
    for lva in range(dr["addr"], dr["addr"] + dr["size"], 8):
        loc = elf.location_at(lva)
        if loc and "tokio-1.39.2/src/sync/oneshot.rs" in loc[0] and loc[1] == 1116:
            oneshot_1116_fns.update(elf.lea_fns(lva))
    check(
        oneshot_1116_fns == {0x52F8E0, 0x52FB80, 0x52FDB0, 0x697F60},
        f"B3 oneshot.rs:1116 FDE set mismatch: {[hex(x) for x in sorted(oneshot_1116_fns)]}",
    )

    # Cross-platform corroboration (exact 4 oneshot::Receiver::poll in macOS x86_64/arm64; 3 owned Receiver<T>::poll in Android)
    exp_sym = "<tokio::sync::oneshot::Receiver<core::result::Result<(), reqwest::error::Error>> as core::future::future::Future>::poll"
    check(xp.mac_x64.demangle_all(0x1DB330) == [exp_sym], "B3 macOS x86_64 0x1db330 mismatch")
    check(xp.mac_arm.demangle_all(0x1CC0A4) == [exp_sym], "B3 macOS arm64 0x1cc0a4 mismatch")
    for mac_label, mac_obj in (("macOS x86_64", xp.mac_x64), ("macOS arm64", xp.mac_arm)):
        mac_polls = [
            a for a, rs in mac_obj.all_syms.items()
            if any("oneshot" in r and "Receiver" in r and "poll" in r for r in rs)
        ]
        check(len(mac_polls) == 4, f"B3 {mac_label} oneshot::Receiver::poll count {len(mac_polls)} != 4")
    and_polls = [a for a, ss in xp.and_syms.items() if any("tokio::sync::oneshot::Receiver<T> as core::future::future::Future>::poll" in s for s in ss)]
    check(len(and_polls) == 3, f"B3 Android oneshot Receiver::poll count {len(and_polls)} != 3")

    return {
        "task_id": "B3",
        "addr": "0x52fb80",
        "fde_size": f"{sz:#x}",
        "fde_sha256_16": sha16,
        "prev_status": "unresolved-c08",
        "verdict": "upgraded",
        "proposed_cls": "na:other",
        "proposed_sub": "third-party",
        "inner_certainty": "unique",
        "behavioral_parity": "n/a",
        "accounting_recommendation": "adjudicate-c08-third-party-unique",
        "concrete_symbol": exp_sym,
        "linux_callers_and_slots": "sole direct caller 0x5805d0 (reqwest-0.12.5/src/blocking/wait.rs:16,38,42,49) <- 0x5995a0; 0 GOT/vtable slots",
        "cross_platform_witnesses": (
            "macOS x86_64 0x1db330 (1 of 4 oneshot::Receiver::poll; calls 0x1e3bc0 ArcInner drop + 0x1d6840 reqwest::Error drop); "
            "macOS arm64 0x1cc0a4 (1 of 4); Android 0x4df2ec/0x4df4f0/0x4df7b4 (3 owned Receiver<T>::poll); Windows 0x18020c8c0/cb30/cd30"
        ),
        "evidence_grade": "观测",
        "evidence_detail": (
            "Resolves C-08 remaining item 2/2: exact 4-for-4 global bijection of tokio-1.39.2/src/sync/oneshot.rs:1116 Receiver::poll "
            "in Linux (0x697f60 ArcInner=0x40 &mut Receiver<()>, 0x52fb80 ArcInner=0x48, 0x52fdb0 ArcInner=0xc0, 0x52f8e0 ArcInner=0x140) "
            "matching macOS x86_64/arm64 4x. 0x52fb80 returns 8B payload in (rax,rdx) without sret, calls ArcInner drop 0x598120 (0x48B) "
            "and unwind reqwest::error::Error drop 0x52a6f0, uniquely proving T = Result<(), reqwest::error::Error>."
        ),
    }


def verify_b3_537c80(elf: LinuxElf, xp: CrossPlatformWitnesses, expected_vt_sz: int = 0x20) -> dict[str, str]:
    va = 0x537C80
    sz, _, sha16 = elf.fde_bytes(va)
    check(sz == 0x5, f"B3 0x537c80 size {sz:#x} != 0x5")
    insns = elf.disasm_fde(va)
    check(
        len(insns) == 1 and insns[0].mnemonic == "jmp" and insns[0].operands[0].imm == 0x58E370,
        "B3 0x537c80 not 5B tail-jmp to 0x58e370",
    )
    check(elf.direct_call_fns(va) == [] and elf.direct_jmp_fns(va) == [] and elf.lea_fns(va) == [], "B3 0x537c80 unexpected direct refs")
    check(elf.rel_by_target.get(va, []) == [0x964AB8], f"B3 0x537c80 slots mismatch: {elf.rel_by_target.get(va)}")
    raw_hits = elf.raw_u64_file_hits(va)
    check(len(raw_hits) == 1 and raw_hits[0][1] == ".rela.dyn", f"B3 0x537c80 raw hits: {raw_hits}")

    # Verify vtable 0x964a48 (Cursor<Vec<u8>> as BufRead) — every slot unique, sz=0x20, align=8
    vt = 0x964A48
    check(elf.rel.get(vt) == 0x54A640, "B3 vt+0x00 drop != 0x54a640")
    check(elf.u64(vt + 8) == expected_vt_sz and elf.u64(vt + 16) == 8, f"B3 vt sz/align != ({expected_vt_sz:#x}, 8)")
    check(elf.rel.get(vt + 0x58) == 0x539A20 and elf.rel.get(vt + 0x60) == 0x54B6C0, "B3 vt fill_buf/consume mismatch")
    check(elf.rel.get(vt + 0x68) == 0x537D80 and elf.rel.get(vt + 0x70) == 0x537C80, "B3 vt has_data_left/read_until mismatch")
    check(elf.rel.get(vt + 0x78) == 0x537C90 and elf.rel.get(vt + 0x80) == 0x537DA0, "B3 vt skip_until/read_line mismatch")
    check(elf.lea_fns(vt) == [0x54B830], "B3 vt 0x964a48 sole lea != 0x54b830")
    check(elf.direct_call_fns(0x54B830) == [0x55DE70], "B3 0x54b830 sole caller != 0x55de70")
    check(any("reqwest-0.12.5/src/async_impl/client.rs" in f for f, _, _ in elf.fn_locations(0x55DE70)), "B3 0x55de70 missing reqwest client.rs")

    # Exhaustive check: 0x58e370 is the SOLE std/src/io/mod.rs:2240 FDE in entire Linux ELF, and 0x537c80 is its SOLE jmp caller
    dr = elf.secs[".data.rel.ro"]
    io2240_fns: set[int] = set()
    for lva in range(dr["addr"], dr["addr"] + dr["size"], 8):
        loc = elf.location_at(lva)
        if loc and "std/src/io/mod.rs" in loc[0] and loc[1] == 2240:
            io2240_fns.update(elf.lea_fns(lva))
    check(io2240_fns == {0x58E370}, f"B3 std/src/io/mod.rs:2240 FDE set != {{0x58e370}}: {[hex(x) for x in io2240_fns]}")
    check(elf.direct_jmp_fns(0x58E370) == [0x537C80], "B3 0x58e370 sole jmp caller != 0x537c80")
    check(elf.direct_call_fns(0x58E370) == [0x58E570], "B3 0x58e370 sole call caller != 0x58e570")

    # Cross-platform check: macOS x86_64/arm64 & Android each have 1 unique BufRead::read_until; Windows has 3 separate thunks (0x18023c8f0 has sz=0x20)
    mac_sym = "<core::io::cursor::Cursor<alloc::vec::Vec<u8>> as std::io::BufRead>::read_until"
    for mac_label, mac_obj, exp_addr in (("macOS x86_64", xp.mac_x64, 0x1EC2C0), ("macOS arm64", xp.mac_arm, 0x1E4A80)):
        all_ru = [a for a, rs in mac_obj.all_syms.items() if any("BufRead" in r and "read_until" in r for r in rs)]
        check(all_ru == [exp_addr] and mac_obj.demangle_all(exp_addr) == [mac_sym], f"B3 {mac_label} BufRead::read_until mismatch: {[hex(x) for x in all_ru]}")
    and_ru = [a for a, ss in xp.and_syms.items() if any("BufRead::read_until" in s for s in ss)]
    check(and_ru == [0x514F30] and len(xp.and_syms[0x514F30]) == 1, f"B3 Android BufRead::read_until mismatch: {[hex(x) for x in and_ru]}")
    check(xp.win_vtable_size(0x18023C8F0) == [0x20], "B3 Windows 0x18023c8f0 vtable size != [0x20]")

    return {
        "task_id": "B3",
        "addr": "0x537c80",
        "fde_size": f"{sz:#x}",
        "fde_sha256_16": sha16,
        "prev_status": "unique",
        "verdict": "confirmed",
        "proposed_cls": "na:std-mono",
        "proposed_sub": "spec-io",
        "inner_certainty": "unique",
        "behavioral_parity": "n/a",
        "accounting_recommendation": "keep-unique-fix-conflicts-title",
        "concrete_symbol": "<std::io::Cursor<alloc::vec::Vec<u8>> as std::io::BufRead>::read_until",
        "linux_callers_and_slots": "sole .rela.dyn slot 0x964ab8 (vtable 0x964a48[+0x70], sz=0x20, align=8, drop=0x54a640 Vec<u8>) <- sole lea 0x54b830 <- 0x55de70 (reqwest client.rs); 0 direct/lea refs",
        "cross_platform_witnesses": (
            "macOS x86_64 0x1ec2c0 (1x unique, core::io::cursor::Cursor<Vec<u8>>); macOS arm64 0x1e4a80 (1x unique); "
            "Android 0x514f30 (1x unique); Windows 0x18023c8f0 (vt sz=0x20 separate from 0x38/0x18)"
        ),
        "evidence_grade": "观测",
        "evidence_detail": (
            "Confirms 0x537c80 is uniquely <Cursor<Vec<u8>> as BufRead>::read_until with ZERO ICF collisions. "
            "0x58e370 is the sole std/src/io/mod.rs:2240 FDE in Linux and 0x537c80 is its sole jmp caller; all 14 method slots of "
            "vt 0x964a48 are unique. Also flags CONFLICTS.md C-08 col 1 title ('余 3 条') vs cols 5-6 body ('余 2 条') mismatch."
        ),
    }


def verify_b4_438220(elf: LinuxElf, xp: CrossPlatformWitnesses, alter=None) -> dict[str, str]:
    va = 0x438220
    sz, _, sha16 = elf.fde_bytes(va)
    check(sz == 0x523, f"B4 0x438220 size {sz:#x} != 0x523")
    check(elf.rel_by_target.get(va, []) == [0x9BB918], "B4 0x438220 GOT slot != [0x9bb918]")
    check(list(elf.slot_sites_by_fde(0x9BB918).keys()) == [0x43AE20], "B4 0x9bb918 sole caller != 0x43ae20")
    check(elf.fn_locations(va) == [], "B4 0x438220 expected 0 panic::Locations")

    # Verify full inlined closure body in 0x438220: 4 stdout _print (0x906630) calls at lines 54, 68, 65, 62 + key callees
    insns = elf.disasm_fde(va)
    gots = [elf.rel[elf.rip_target(i)] for i in insns if i.mnemonic == "call" and elf.rip_target(i) in elf.rel]
    check(gots.count(0x906630) == 4, f"B4 0x438220 expected 4 stdout _print (0x906630) calls, got {gots.count(0x906630)}")
    check(0x8F40A0 in gots and 0x74B510 in gots, "B4 0x438220 missing connect_timeout 0x8f40a0 or Utc::now 0x74b510")
    dcalls = {i.operands[0].imm for i in insns if i.mnemonic == "call" and i.operands and i.operands[0].type == X86_OP_IMM}
    check({0x4C6520, 0x45D390, 0x4C5E60} <= dcalls, f"B4 0x438220 missing callees: {dcalls}")
    # Verify original GraphwarRootNode::ready (0x3a2e10) directly calls 0x4c5fa0 (send_pending_report)
    check(elf.direct_call_fns(0x4C5FA0) == [0x3A2E10], "B4 0x4c5fa0 sole caller != 0x3a2e10 (GraphwarRootNode::ready)")

    # Cross-platform corroboration
    sym = "std::sys::backtrace::__rust_begin_short_backtrace::<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}, ()>"
    check(xp.mac_x64.demangle_all(0x28BA0) == [sym], "B4 macOS x86_64 0x28ba0 mismatch")
    check(xp.mac_arm.demangle_all(0x142EE8) == [sym], "B4 macOS arm64 0x142ee8 mismatch")

    # Keep v2's finding in the historical row. Verify the current upload
    # path independently, including its explicit consent and address checks.
    import crash_source
    try:
        crash_source.verify(REPO_ROOT, alter)
    except ValueError as exc:
        raise VerificationError(str(exc)) from exc

    return {
        "task_id": "B4",
        "addr": "0x438220",
        "fde_size": f"{sz:#x}",
        "fde_sha256_16": sha16,
        "prev_status": "implemented:closure:recovered",
        "verdict": "gap-flagged",
        "proposed_cls": "implemented",
        "proposed_sub": "closure:recovered",
        "inner_certainty": "unique",
        "behavioral_parity": "algo-only-unwired-prod",
        "accounting_recommendation": "keep-inlined-closure-flag-prod-wiring-gap",
        "concrete_symbol": sym,
        "linux_callers_and_slots": "sole GOT 0x9bb918 <- 0x43ae20 (vt 0x955990 sz=0x78) <- spawn 0x439850 <- 0x4c5fa0 <- 0x3a2e10 (GraphwarRootNode::ready)",
        "cross_platform_witnesses": "macOS x86_64 0x28ba0 (1x); macOS arm64 0x142ee8 (1x); Android 0x48dcac..0x48e964 family; Windows 0x1801850f0..0x180186c30 family",
        "evidence_grade": "观测",
        "evidence_detail": (
            "0x438220 (0x523B) holds the ENTIRE inlined user closure body (no separate closure FDE exists, parallel to F1 0x437ce0/0x438880). "
            "Internal logic matches src/graphwar_crash_reporter.rs:150-177 (lines 54/68/65/62 stdout _print, Utc::now Display, 10s connect_timeout, "
            "write_all, clear_report 0x4c5e60), BUT real src/ gap found: src/graphwar_crash_reporter.rs has 0 concrete impl ReportHost/ReportWorker "
            "(mock traits only; no reqwest/TcpStream/FileAccess/spawn), and src/graphwar_root_node.rs::ready never calls send_pending_report "
            "(unlike original 0x3a2e10@0x3a2e7e -> 0x4c5fa0; self.crash_report_address is unread)."
        ),
    }


def verify_b4_438780(elf: LinuxElf, xp: CrossPlatformWitnesses) -> dict[str, str]:
    va = 0x438780
    sz, _, sha16 = elf.fde_bytes(va)
    check(sz == 0xA5, f"B4 0x438780 size {sz:#x} != 0xa5")
    check(elf.rel_by_target.get(va, []) == [0x9BB930], "B4 0x438780 GOT slot != [0x9bb930]")
    check(list(elf.slot_sites_by_fde(0x9BB930).keys()) == [0x43B3B0], "B4 0x9bb930 sole caller != 0x43b3b0")
    insns = elf.disasm_fde(va)
    dcalls = [i.operands[0].imm for i in insns if i.mnemonic == "call" and i.operands and i.operands[0].type == X86_OP_IMM]
    check(dcalls == [0x47A300], f"B4 0x438780 direct calls != [0x47a300]: {[hex(x) for x in dcalls]}")
    # Verify inner callee 0x47a300 (0x212B): calls 0x51eb90, 0x51b440/0x51d080, 0x3f27d0
    c_47a300 = {i.operands[0].imm for i in elf.disasm_fde(0x47A300) if i.mnemonic == "call" and i.operands and i.operands[0].type == X86_OP_IMM}
    check({0x51EB90, 0x51B440, 0x51D080, 0x3F27D0} <= c_47a300, f"B4 0x47a300 missing core callees: {c_47a300}")

    sym = "std::sys::backtrace::__rust_begin_short_backtrace::<<graphwarrust::graphwar_computer_player_manager::GraphwarComputerPlayerManager>::handle_turn_info_event::{closure#2}, ()>"
    check(xp.mac_x64.demangle_all(0x2A220) == [sym], "B4 macOS x86_64 0x2a220 mismatch")
    check(xp.mac_arm.demangle_all(0x143F9C) == [sym], "B4 macOS arm64 0x143f9c mismatch")

    cp_src = (REPO_ROOT / "src" / "graphwar_computer_player_manager.rs").read_text(encoding="utf-8")
    mirror = (RE_DIR / "scaffold" / "offline_evolution.rs").read_text(encoding="utf-8")
    check("size_of::<ComputerFunctionThread>() == 136" in mirror,
          "B4 missing 136B offline capture mirror")
    check("struct ComputerFunctionThread" not in cp_src, "B4 named mirror belongs in the offline scaffold")
    # Only check source wiring here. The compiled closure is checked by bot_worker_boundary.py.
    spawn = re.search(
        r"std::thread::spawn\(move \|\| \{\s*Self::computer_function_thread\((.*?)\);\s*\}\)",
        cp_src, re.DOTALL,
    )
    check(spawn is not None, "B4 missing live worker handoff")
    args = re.sub(r'\s+', '', spawn.group(1)).split(',')
    check(args[:16] == [
        "sender", "player_id", "soldier_id", "params.level", "params.elite_count",
        "params.per_slot_individuals", "params.limit", "mask", "positions", "life",
        "turn_data", "functions", "teams", "mode", "through_obstacles", "population",
    ], "B4 worker must receive the captured fields directly")

    return {
        "task_id": "B4",
        "addr": "0x438780",
        "fde_size": f"{sz:#x}",
        "fde_sha256_16": sha16,
        "prev_status": "implemented:closure:recovered",
        "verdict": "reclassify-recommended",
        "proposed_cls": "na:std-mono",
        "proposed_sub": "spec-std",
        "inner_certainty": "unique",
        "behavioral_parity": "verified-live",
        "accounting_recommendation": "reclassify-std-backtrace-thunk-avoid-double-count",
        "concrete_symbol": sym,
        "linux_callers_and_slots": "sole GOT 0x9bb930 <- 0x43b3b0 (vt 0x955950 sz=0xb0) <- spawn 0x438d20 <- 0x479520; sole callee 0x47a300 (computer_function_thread)",
        "cross_platform_witnesses": "macOS x86_64 0x2a220 (-> 0x1920f0); macOS arm64 0x143f9c; Android 0x48dcac..0x48e964 family; Windows 0x1801850f0..0x180186c30 family",
        "evidence_grade": "观测",
        "evidence_detail": (
            "Behavioral parity verified live: 0x438780 (0xa5B) solely unpacks the 136B capture and calls 0x47a300 "
            "(Evolutionator::new 0x51eb90 -> mode 0/1 dispatch 0x51b440/0x51d080 -> mpsc::Sender::send 0x3f27d0 -> ignore Err & drop), "
            "See handle_turn_info_event and computer_function_thread, plus bot_worker_boundary.py for the compiled handoff. Shutdown timing remains separate. "
            "Accounting concern: both 0x479520 (F1) and 0x47a300 (entry:no-loc) are ALREADY counted as implemented; counting this "
            "std::__rust_begin_short_backtrace forwarder as a 3rd implemented entry double-counts stdlib wrapper glue."
        ),
    }


def verify_b4_438830(elf: LinuxElf, xp: CrossPlatformWitnesses, server_src: str | None = None) -> dict[str, str]:
    va = 0x438830
    sz, _, sha16 = elf.fde_bytes(va)
    check(sz == 0x4B, f"B4 0x438830 size {sz:#x} != 0x4b")
    check(elf.rel_by_target.get(va, []) == [0x9BB938], "B4 0x438830 GOT slot != [0x9bb938]")
    check(list(elf.slot_sites_by_fde(0x9BB938).keys()) == [0x43B5B0], "B4 0x9bb938 sole caller != 0x43b5b0")
    insns = elf.disasm_fde(va)
    dcalls = [i.operands[0].imm for i in insns if i.mnemonic == "call" and i.operands and i.operands[0].type == X86_OP_IMM]
    check(dcalls == [0x4500C0], f"B4 0x438830 direct calls != [0x4500c0]: {[hex(x) for x in dcalls]}")

    # Verify real behavioral divergences inside 0x4500c0 vs src/graphwar_game_server.rs
    ins_45 = elf.disasm_fde(0x4500C0)
    # 1. Original 0x4500c0 prints shutdown log with timestamp + "src/graphwar_game_server.rs:336 - " to STDOUT (0x906630 _print)
    check(
        any(i.address == 0x45271A and elf.rel.get(elf.rip_target(i)) == 0x906630 for i in ins_45),
        "B4 0x4500c0@0x45271a missing stdout _print 0x906630",
    )
    check(
        any(i.address == 0x45267A and elf.rel.get(elf.rip_target(i)) == 0x74B510 for i in ins_45),
        "B4 0x4500c0@0x45267a missing Utc::now 0x74b510",
    )
    check(b"src/graphwar_game_server.rs:336 - " in elf.rd(0x1AF81F, 48), "B4 0x4500c0 missing shutdown line 336 template")
    # 2. Original 0x4500c0 try_recv loop (0x451c95 -> 0x3faf60) jumps directly to 0x4524bf on ANY Err (r12 == 0x8000...); does NOT set running=0
    check(
        any(i.address == 0x451CA5 and i.mnemonic == "je" and i.operands[0].imm == 0x4524BF for i in ins_45),
        "B4 0x4500c0@0x451ca5 missing try_recv Err jump to 0x4524bf",
    )
    ins_24bf = [i for i in ins_45 if 0x4524BF <= i.address <= 0x4524FA]
    check(not any("0x1a8" in i.op_str for i in ins_24bf), "B4 0x4500c0@0x4524bf unexpectedly touched running flag [rsp+0x1a8]")

    sym = "std::sys::backtrace::__rust_begin_short_backtrace::<<graphwarrust::graphwar_game_server::GraphwarGameServer>::start::{closure#0}, ()>"
    check(xp.mac_x64.demangle_all(0x28B50) == [sym], "B4 macOS x86_64 0x28b50 mismatch")
    check(xp.mac_arm.demangle_all(0x142EA8) == [sym], "B4 macOS arm64 0x142ea8 mismatch")

    # The returned v2 row describes its original snapshot. Check today's call
    # chain separately, keeping 0x438830 classified as the thread wrapper.
    from v3_source_gap_audit import GapAuditError, verify_server_source
    src = REPO_ROOT / "src"
    try:
        verify_server_source(
            (src / "graphwar_game_server.rs").read_text(encoding="utf-8") if server_src is None else server_src,
            (src / "graphwar_server_connection_handler.rs").read_text(encoding="utf-8"),
            (src / "graphwar_backend.rs").read_text(encoding="utf-8"),
        )
    except GapAuditError as exc:
        raise VerificationError(str(exc)) from exc

    return {
        "task_id": "B4",
        "addr": "0x438830",
        "fde_size": f"{sz:#x}",
        "fde_sha256_16": sha16,
        "prev_status": "implemented:closure:recovered",
        "verdict": "gap-and-reclassify",
        "proposed_cls": "na:std-mono",
        "proposed_sub": "spec-std",
        "inner_certainty": "unique",
        "behavioral_parity": "divergences-found",
        "accounting_recommendation": "reclassify-std-backtrace-thunk-and-fix-src-divergences",
        "concrete_symbol": sym,
        "linux_callers_and_slots": "sole GOT 0x9bb938 <- 0x43b5b0 (vt 0x9559d0 sz=0x70) <- spawn 0x43a460 <- 0x44f990; sole callee 0x4500c0 (game_server_thread)",
        "cross_platform_witnesses": "macOS x86_64 0x28b50 (-> 0x39830); macOS arm64 0x142ea8; Android 0x48dcac..0x48e964 family; Windows 0x1801850f0..0x180186c30 family",
        "evidence_grade": "观测",
        "evidence_detail": (
            "Wrapper 0x438830 (0x4bB) unpacks 72B capture -> 0x4500c0 (game_server_thread). Full 0x4500c0 audit vs src/graphwar_game_server.rs "
            "finds 3 concrete divergences: (1) shutdown log 0x45266f..0x45271a prints '[<Utc::now()>] src/graphwar_game_server.rs:336 - ...' "
            "to STDOUT (0x906630 _print), whereas src:377 uses plain eprintln! (stderr, no timestamp/line); (2) try_recv Err at 0x451ca5->0x4524bf "
            "does NOT set running=false on Disconnected, whereas src:322-326 intentionally stops on Disconnected; (3) original constructs "
            "EventQueue/Handler/Modules/Tick/BanList before TcpListener::bind. Accounting: 0x44f990 & 0x4500c0 are ALREADY F1; reclassify 0x438830 thunk."
        ),
    }


def validate_rows(rows: list[dict[str, str]]) -> None:
    got_pairs = [(r["task_id"], int(r["addr"], 16)) for r in rows]
    check(tuple(got_pairs) == TARGET_ORDER, f"row order/address parity mismatch: {got_pairs}")
    for r in rows:
        check(r["task_id"] in VALID_TASKS, f"{r['addr']}: invalid task_id {r['task_id']!r}")
        check(r["verdict"] in VALID_VERDICTS, f"{r['addr']}: invalid verdict {r['verdict']!r}")
        check(r["proposed_cls"] in VALID_CLASSES, f"{r['addr']}: invalid proposed_cls {r['proposed_cls']!r}")
        check(r["inner_certainty"] in VALID_INNER, f"{r['addr']}: invalid inner_certainty {r['inner_certainty']!r}")
        check(r["behavioral_parity"] in VALID_PARITY, f"{r['addr']}: invalid behavioral_parity {r['behavioral_parity']!r}")
        check(r["accounting_recommendation"] in VALID_ACCOUNTING, f"{r['addr']}: invalid accounting_recommendation {r['accounting_recommendation']!r}")
        check(r["evidence_grade"] in VALID_GRADES, f"{r['addr']}: invalid evidence_grade {r['evidence_grade']!r}")
        check(bool(r["proposed_sub"].strip()) and bool(r["concrete_symbol"].strip()), f"{r['addr']}: empty sub/symbol")
        for col in HEADER:
            v = r[col]
            check("\t" not in v and "\n" not in v and "\r" not in v, f"{r['addr']}: control char in {col}")


def run_negative_tests(rows: list[dict[str, str]], elf: LinuxElf, xp: CrossPlatformWitnesses) -> None:
    def expect_fail(fn, label: str) -> None:
        try:
            fn()
        except VerificationError:
            return
        raise VerificationError(f"negative test FAILED (bad input was accepted): {label}")

    # Neg 1: Missing row must fail parity check
    expect_fail(lambda: validate_rows(rows[:-1]), "missing row")

    # Neg 2: Invalid evidence_grade outside 4-tier AGENTS.md enum
    bad_grade = [dict(r) for r in rows]
    bad_grade[0]["evidence_grade"] = "确定"
    expect_fail(lambda: validate_rows(bad_grade), "invalid evidence_grade")

    # Neg 3: Invalid behavioral_parity enum
    bad_par = [dict(r) for r in rows]
    bad_par[5]["behavioral_parity"] = "looks-good"
    expect_fail(lambda: validate_rows(bad_par), "invalid behavioral_parity")

    # Neg 4: Claiming B1 has only 2 GOT slots (ignoring Arc<u16> 0x9bb210) must fail
    expect_fail(lambda: verify_b1(elf, xp, expected_slots=[0x9BAB68, 0x9BB950]), "B1 2-slot undercount")

    # Neg 5: Claiming B2 has only 5 ICF types instead of 6 must fail
    expect_fail(lambda: verify_b2(elf, xp, expected_type_count=5), "B2 5-type undercount")

    # Neg 6: Claiming B3 0x537c80 vtable size is 0x18 (Cursor<&[u8]>) instead of 0x20 (Cursor<Vec<u8>>) must fail
    expect_fail(lambda: verify_b3_537c80(elf, xp, expected_vt_sz=0x18), "B3 0x537c80 wrong vtable size")

    # Neg 7: Claiming B3 0x52fb80 ArcInner size is 0xc0 (sibling Response oneshot) instead of 0x48 must fail
    expect_fail(lambda: verify_b3_52fb80(elf, xp, expected_arc_sz=0xC0), "B3 0x52fb80 wrong ArcInner size")

    # Neg 8: Broken consent checks and shutdown regressions must fail.
    unguarded = ("graphwar_crash_reporter", 'Ok("direct") if address.is_some()', 'Ok("direct")')
    expect_fail(lambda: verify_b4_438220(elf, xp, unguarded), "B4 0x438220 missing address guard")
    server = (REPO_ROOT / "src/graphwar_game_server.rs").read_text(encoding="utf-8")
    broken = server.replace('println!(concat!("[{}] src/graphwar_game_server.rs:', 'eprintln!(concat!("[{}] src/graphwar_game_server.rs:')
    check(broken != server, "B4 missing shutdown control")
    expect_fail(lambda: verify_b4_438830(elf, xp, broken), "B4 0x438830 shutdown regression")

    # Neg 9: Non-circularity AST check — script must never open/load any prior triage/coverage TSV
    forbidden = {
        "global_" + "triage.tsv",
        "unknown_b_" + "core.tsv",
        "unknown_b_" + "std.tsv",
        "function_" + "coverage.tsv",
    }
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for bad in forbidden:
                check(bad not in node.value, f"circular reference to {bad!r} detected in code")


def build_all(elf: LinuxElf, xp: CrossPlatformWitnesses) -> list[dict[str, str]]:
    return [
        verify_b1(elf, xp),
        verify_b2(elf, xp),
        verify_b3_52da20(elf, xp),
        verify_b3_52fb80(elf, xp),
        verify_b3_537c80(elf, xp),
        verify_b4_438220(elf, xp),
        verify_b4_438780(elf, xp),
        verify_b4_438830(elf, xp),
    ]


def write_tsv(rows: list[dict[str, str]]) -> None:
    TSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with TSV_PATH.open("w", encoding="utf-8", newline="\n") as f:
        w = csv.DictWriter(f, fieldnames=HEADER, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def read_tsv(path: Path) -> list[dict[str, str]]:
    check(path.is_file(), f"missing TSV: {path}")
    with path.open("r", encoding="utf-8") as f:
        reader = csv.DictReader(f, delimiter="\t")
        check(reader.fieldnames == HEADER, f"unexpected header in {path}: {reader.fieldnames}")
        return list(reader)


def main() -> int:
    ap = argparse.ArgumentParser(description="Independent verifier for Campaign v2 Task B (B1-B4)")
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/v2_task_b_review.tsv")
    ap.add_argument("--check", action="store_true", help="Verify binary proofs + TSV parity + negative tests")
    args = ap.parse_args()
    if not args.write and not args.check:
        args.check = True

    ref = find_reference_dir()
    elf = LinuxElf(ref / "game" / "libgraphwarrust.so")
    xp = CrossPlatformWitnesses(ref)

    rows = build_all(elf, xp)
    validate_rows(rows)
    run_negative_tests(rows, elf, xp)

    if args.write:
        write_tsv(rows)
        print(f"Wrote {len(rows)} verified rows to {TSV_PATH}")

    if args.check:
        disk_rows = read_tsv(TSV_PATH)
        validate_rows(disk_rows)
        check(disk_rows == rows, f"on-disk {TSV_PATH} differs from live binary verification")
        by_verdict = collections.Counter(r["verdict"] for r in rows)
        by_inner = collections.Counter(r["inner_certainty"] for r in rows)
        by_parity = collections.Counter(r["behavioral_parity"] for r in rows)
        by_grade = collections.Counter(r["evidence_grade"] for r in rows)
        print(f"OK: {len(rows)}/8 B1-B4 targets binary-verified (9 negative tests passed; __debug__={__debug__})")
        print("  by verdict          :", dict(sorted(by_verdict.items())))
        print("  by inner_certainty  :", dict(sorted(by_inner.items())))
        print("  by behavioral_parity:", dict(sorted(by_parity.items())))
        print("  by evidence_grade   :", dict(sorted(by_grade.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
