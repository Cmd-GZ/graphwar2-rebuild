#!/usr/bin/env python3
"""Independent binary verifier for Task B4 (66 frozen unknown targets).

Audits the exact 66 Linux x86-64 `libgraphwarrust.so` addresses directly from:
  1. Linux 2.0.60 `libgraphwarrust.so` (ELF64 headers, `.eh_frame` FDEs,
     Capstone x86-64 instruction-aligned disassembly, `.rela.dyn` GOT/vtable
     relocations, `.rodata` string/vtable constants, and closed-set callers).
  2. Cross-platform symbol witnesses (macOS 2.0.60 x86-64 `libgraphwarrust.dylib`,
     Windows 2.0.60 `graphwarrust-2.0.60.dll`, Android 2.0.60 `libgraphwarrust.so`)
     recorded as corroborating evidence.

Zero reads of `global_triage.tsv` or `audit194_g*.tsv`.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import difflib
import hashlib
import re
import struct
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

from b_std_specs import SPECS, TargetSpec

HERE = Path(__file__).resolve().parent
RE_ROOT = HERE.parent
REPO_ROOT = RE_ROOT.parent
OUT_TSV = RE_ROOT / "fixtures" / "unknown_b_std.tsv"
LINUX_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
ANDROID_SHA256 = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"


def require(cond: bool, msg: str = "") -> None:
    """Explicit runtime guard that NEVER vanishes under `python -O`."""
    if not cond:
        raise AssertionError(msg)


def _resolve_main_repo() -> Path:
    """Resolve main repo root (works in both main checkout and git worktrees)."""
    if (REPO_ROOT / ".reference" / "game" / "libgraphwarrust.so").exists():
        return REPO_ROOT
    try:
        common = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=REPO_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        p = Path(common)
        if not p.is_absolute():
            p = (REPO_ROOT / p).resolve()
        if p.name == ".git":
            return p.parent
    except Exception:
        pass
    return REPO_ROOT


FROZEN_ADDRS: tuple[int, ...] = (
    0x39EF30, 0x39F040, 0x3B76C0, 0x3B7920, 0x3BB1C0, 0x3C8590, 0x3C9950, 0x3C9A30,
    0x3CA020, 0x3E8FD0, 0x3E9050, 0x3ED810, 0x41AE60, 0x43D1C0, 0x43D320, 0x43D410,
    0x43D450, 0x43D6B0, 0x4603F0, 0x460860, 0x460A60, 0x460AD0, 0x460B40, 0x460BB0,
    0x460C20, 0x460C90, 0x4846D0, 0x484D40, 0x4872E0, 0x487EC0, 0x488BE0, 0x48A390,
    0x48A990, 0x48BD70, 0x48D030, 0x48D5B0, 0x48DD40, 0x48E340, 0x48FBA0, 0x490300,
    0x490FB0, 0x491D50, 0x492FD0, 0x495430, 0x495A30, 0x496010, 0x496C20, 0x4D8700,
    0x4DA4D0, 0x5091F0, 0x5097F0, 0x524520, 0x5248A0, 0x524920, 0x525050, 0x525410,
    0x525830, 0x525A30, 0x526390, 0x526540, 0x527650, 0x528060, 0x528080, 0x5280A0,
    0x8C54D0, 0x8DBD20,
)

VALID_KINDS = {
    "independent-game-method",
    "recovered-method-closure",
    "generic-monomorphization",
    "compiler-wrapper",
    "macro-derive",
    "std-or-third-party",
    "fde-internal-split",
    "unresolved",
}
VALID_GRADES = {"逐位", "观测", "推断", "未知"}
VALID_CERTAINTY = {"unique", "closed-icf", "partial", "unknown", "n/a"}

TSV_FIELDS = [
    "addr",
    "fde_size",
    "fde_sha256_16",
    "verdict",
    "cls",
    "sub",
    "kind",
    "inner_certainty",
    "concrete_symbol",
    "owner_or_caller",
    "evidence_grade",
    "evidence_detail",
]


class ElfImage:
    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        self.sha256 = hashlib.sha256(self.data).hexdigest()

        e_phoff, e_shoff = struct.unpack_from("<QQ", self.data, 32)
        e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from(
            "<HHHHH", self.data, 54
        )
        self.segs: list[tuple[int, int, int]] = []
        for i in range(e_phnum):
            off = e_phoff + i * e_phentsize
            p_type, _, p_offset, p_vaddr, _, p_filesz, _, _ = struct.unpack_from(
                "<IIQQQQQQ", self.data, off
            )
            if p_type == 1:
                self.segs.append((p_vaddr, p_vaddr + p_filesz, p_offset))

        shstr_off = struct.unpack_from(
            "<Q", self.data, e_shoff + e_shstrndx * e_shentsize + 24
        )[0]
        self.sections: dict[str, tuple[int, int, int]] = {}
        for i in range(e_shnum):
            off = e_shoff + i * e_shentsize
            sh_name, _, _, sh_addr, sh_offset, sh_size = struct.unpack_from(
                "<IIQQQQ", self.data, off
            )
            end_n = self.data.index(b"\x00", shstr_off + sh_name)
            name = self.data[shstr_off + sh_name : end_n].decode("ascii", errors="replace")
            self.sections[name] = (sh_addr, sh_offset, sh_size)

        self.rel_by_slot: dict[int, int] = {}
        self.slots_by_target: dict[int, list[int]] = defaultdict(list)
        _, rela_off, rela_sz = self.sections[".rela.dyn"]
        for o in range(rela_off, rela_off + rela_sz, 24):
            r_offset, r_info, r_addend = struct.unpack_from("<QQq", self.data, o)
            if (r_info & 0xFFFFFFFF) == 8:  # R_X86_64_RELATIVE
                self.rel_by_slot[r_offset] = r_addend
                self.slots_by_target[r_addend].append(r_offset)

        out = subprocess.check_output(
            ["readelf", "--debug-dump=frames", str(path)],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        self.fdes: dict[int, int] = {}
        self.fde_list: list[tuple[int, int]] = []
        for m in re.finditer(r"pc=([0-9a-f]+)\.\.([0-9a-f]+)", out):
            s, e = int(m.group(1), 16), int(m.group(2), 16)
            self.fdes[s] = e
            self.fde_list.append((s, e))
        self.fde_list.sort()

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True
        self.md_lite = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md_lite.detail = False

    def read_va(self, va: int, n: int) -> bytes:
        for s, e, off in self.segs:
            if s <= va < e and va + n <= e:
                return self.data[off + (va - s) : off + (va - s) + n]
        raise KeyError(f"vaddr out of PT_LOAD range: {hex(va)} len={n}")

    def disasm_fde(self, addr: int) -> tuple[bytes, list]:
        end = self.fdes[addr]
        code = self.read_va(addr, end - addr)
        return code, list(self.md.disasm(code, addr))

    def scan_callers(self, target_set: set[int]) -> dict[int, set[int]]:
        """Instruction-aligned Capstone scan over all .eh_frame FDEs in .text."""
        text_va, text_off, text_sz = self.sections[".text"]
        text_end = text_va + text_sz
        slot_to_target: dict[int, int] = {}
        for t in target_set:
            for sl in self.slots_by_target.get(t, []):
                slot_to_target[sl] = t

        rip_re = re.compile(r"\[rip ([+-]) 0x([0-9a-f]+)\]")
        callers: dict[int, set[int]] = defaultdict(set)

        for fstart, fend in self.fde_list:
            if not (text_va <= fstart < text_end):
                continue
            code = self.data[text_off + (fstart - text_va) : text_off + (fend - text_va)]
            for addr, size, mnem, op_str in self.md_lite.disasm_lite(code, fstart):
                if mnem in ("call", "jmp") and op_str.startswith("0x"):
                    dst = int(op_str, 16)
                    if dst in target_set:
                        callers[dst].add(fstart)
                elif "[rip " in op_str and mnem in ("call", "jmp", "mov", "lea"):
                    m = rip_re.search(op_str)
                    if m:
                        disp = int(m.group(2), 16)
                        if m.group(1) == "-":
                            disp = -disp
                        va = addr + size + disp
                        if va in slot_to_target:
                            callers[slot_to_target[va]].add(fstart)
                        elif va in target_set:
                            callers[va].add(fstart)
        return callers

    def fn_locs(self, addr: int) -> set[str]:
        """Extract panic::Location file paths directly referenced by FDE `addr`."""
        _, insns = self.disasm_fde(addr)
        out: set[str] = set()
        for ins in insns:
            if (
                ins.mnemonic == "lea"
                and len(ins.operands) == 2
                and ins.operands[1].type == X86_OP_MEM
                and ins.operands[1].mem.base == X86_REG_RIP
            ):
                slot = ins.address + ins.size + ins.operands[1].mem.disp
                if slot in self.rel_by_slot:
                    ptr = self.rel_by_slot[slot]
                    try:
                        ln, line, col = struct.unpack("<QII", self.read_va(slot + 8, 16))
                        if 4 <= ln <= 240 and 1 <= line < 100000 and 1 <= col < 4096:
                            txt = self.read_va(ptr, ln).decode("ascii")
                            if txt.endswith(".rs"):
                                out.add(txt)
                    except (KeyError, UnicodeDecodeError, struct.error):
                        pass
        return out

    def class_id_name(self, getter_va: int) -> str:
        """Resolve Godot class-name literal behind a `ClassId::__cached` lazy getter."""
        _, insns = self.disasm_fde(getter_va)
        init_va = next(
            i.operands[0].imm
            for i in insns
            if i.mnemonic == "call" and i.operands and i.operands[0].type == X86_OP_IMM
        )
        _, i_insns = self.disasm_fde(init_va)
        vt = next(
            i.address + i.size + i.operands[1].mem.disp
            for i in i_insns
            if i.mnemonic == "lea"
            and i.op_str.startswith("rcx, [rip")
            and i.operands[1].type == X86_OP_MEM
        )
        shim = self.rel_by_slot[vt + 24]
        _, s_insns = self.disasm_fde(shim)
        s_va = next(
            i.address + i.size + i.operands[1].mem.disp
            for i in s_insns
            if i.mnemonic == "lea"
            and (i.op_str.startswith("rdi, [rip") or i.op_str.startswith("rsi, [rip"))
        )
        s_len = next(
            i.operands[1].imm
            for i in s_insns
            if i.mnemonic == "mov"
            and (i.op_str.startswith("esi,") or i.op_str.startswith("edx,"))
            and i.operands[1].type == X86_OP_IMM
        )
        return self.read_va(s_va, s_len).decode("ascii")

    def texture_loader_svgs_for(self, insert_fn: int) -> list[str]:
        """Extract `res://*.svg` literals loaded right before calling `insert_fn` in 0x4c9190."""
        _, tl_ins = self.disasm_fde(0x4C9190)
        svgs: list[str] = []
        for idx, ins in enumerate(tl_ins):
            if (
                ins.mnemonic == "call"
                and ins.operands
                and ins.operands[0].type == X86_OP_IMM
                and ins.operands[0].imm == insert_fn
            ):
                for prev in tl_ins[max(0, idx - 16) : idx]:
                    if (
                        prev.mnemonic == "lea"
                        and len(prev.operands) == 2
                        and prev.operands[1].type == X86_OP_MEM
                        and prev.operands[1].mem.base == X86_REG_RIP
                    ):
                        va = prev.address + prev.size + prev.operands[1].mem.disp
                        try:
                            raw = self.read_va(va, 48)
                            if raw.startswith(b"res://"):
                                end = raw.find(b".svg")
                                if end != -1:
                                    svgs.append(raw[: end + 4].decode("ascii"))
                        except (KeyError, UnicodeDecodeError):
                            pass
        return svgs


class CrossPlatformWitnesses:
    """Live cross-platform named-symbol oracle (macOS x86_64+arm64, Windows COFF, Android .symtab)."""

    def __init__(self, main_repo: Path):
        self.ref = main_repo / ".reference"
        mac_x86_path = self.ref / "macos" / "libgraphwarrust-x86_64.dylib"
        mac_arm_path = self.ref / "macos" / "libgraphwarrust-arm64.dylib"
        win_dll_path = self.ref / "windows" / "graphwarrust-2.0.60.dll"
        android_so_path = self.ref / "steam" / "android-2.0.60" / "libgraphwarrust.so"
        for p in (mac_x86_path, mac_arm_path, win_dll_path, android_so_path):
            require(p.is_file(), f"missing cross-platform reference binary: {p}")

        # 1. macOS x86_64 Mach-O symtab
        d = mac_x86_path.read_bytes()
        if struct.unpack_from(">I", d)[0] == 0xCAFEBABE:
            for i in range(struct.unpack_from(">I", d, 4)[0]):
                cpu, _, off, size, _ = struct.unpack_from(">5I", d, 8 + 20 * i)
                if cpu == 0x01000007:
                    d = d[off : off + size]
                    break
        self._mac_d = d
        ncmds = struct.unpack_from("<I", d, 16)[0]
        off = 32
        self._mac_all_syms: dict[int, list[str]] = defaultdict(list)
        for _ in range(ncmds):
            cmd, sz = struct.unpack_from("<II", d, off)
            if cmd == 2:
                so, ns, sto, _ = struct.unpack_from("<IIII", d, off + 8)
                for i in range(ns):
                    strx, typ, _, _, val = struct.unpack_from("<IBBHQ", d, so + 16 * i)
                    if (typ & 0xE) == 0xE and val:
                        nm = d[sto + strx : d.index(b"\0", sto + strx)].decode(errors="replace")
                        self._mac_all_syms[val].append(nm)
            off += sz
        self._mac_addrs = sorted(self._mac_all_syms)
        self._mac_dem_cache: dict[int, list[str]] = {}
        self._md_x86 = Cs(CS_ARCH_X86, CS_MODE_64)
        self._md_x86.detail = True

        # 2. macOS arm64 Mach-O symtab (for GraphwarBackend drop-chain corroboration)
        da = mac_arm_path.read_bytes()
        self._mac_arm_d = da
        ncmds_a = struct.unpack_from("<I", da, 16)[0]
        off = 32
        self._mac_arm_all_syms: dict[int, list[str]] = defaultdict(list)
        for _ in range(ncmds_a):
            cmd, sz = struct.unpack_from("<II", da, off)
            if cmd == 2:
                so, ns, sto, _ = struct.unpack_from("<IIII", da, off + 8)
                for i in range(ns):
                    strx, typ, _, _, val = struct.unpack_from("<IBBHQ", da, so + 16 * i)
                    if (typ & 0xE) == 0xE and val:
                        nm = da[sto + strx : da.index(b"\0", sto + strx)].decode(errors="replace")
                        self._mac_arm_all_syms[val].append(nm)
            off += sz
        self._mac_arm_addrs = sorted(self._mac_arm_all_syms)
        self._mac_arm_dem_cache: dict[int, list[str]] = {}
        self._md_arm64 = Cs(CS_ARCH_ARM64, CS_MODE_ARM)

        # 3. Windows COFF PE (for GraphwarBackend 4-slot Option drop chain & niche checks)
        if str(HERE) not in sys.path:
            sys.path.insert(0, str(HERE))
        import win_names

        self._win_pe = win_names.PE(str(win_dll_path))
        self._win_tsec = self._win_pe.sec(".text")
        w_items = [
            (self._win_tsec["vaddr"] + woff, wname.split(".llvm.")[0])
            for wname, woff, widx, *_ in self._win_pe.symbols()
            if widx == self._win_tsec["idx"] and "drop_in_place" in wname and "Graphwar" in wname
        ]
        w_dec = subprocess.run(
            ["c++filt", "--format", "rust"],
            input="\n".join(n for _, n in w_items) + "\n",
            text=True,
            capture_output=True,
            check=True,
        ).stdout.splitlines()
        self._win_by_rva: dict[int, set[str]] = defaultdict(set)
        self._win_by_name: dict[str, set[int]] = defaultdict(set)
        for (rva, _), dem in zip(w_items, w_dec):
            clean = re.sub(r"::h[0-9a-f]{16}$", "", dem.strip())
            self._win_by_rva[rva].add(clean)
            self._win_by_name[clean].add(rva)

        # 4. Android unstripped .symtab (SHA-256 verified)
        and_sha = hashlib.sha256(android_so_path.read_bytes()).hexdigest()
        require(and_sha == ANDROID_SHA256, f"Android .so sha256 mismatch: {and_sha}")
        nm_out = subprocess.check_output(
            ["nm", "-nC", "--defined-only", str(android_so_path)],
            text=True,
            errors="ignore",
        )
        self._and_syms: set[str] = set()
        for line in nm_out.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[1] in ("t", "T") and not parts[2].startswith("$"):
                self._and_syms.add(parts[2])

        self._backend_chain_cache: list[tuple[str, int]] | None = None

    def mac_demangle_all(self, va: int) -> list[str]:
        if va not in self._mac_dem_cache:
            raws = self._mac_all_syms.get(va, [])
            if not raws:
                self._mac_dem_cache[va] = []
            else:
                out = subprocess.run(
                    ["c++filt", "--format", "rust"],
                    input="\n".join(nm[1:] for nm in raws) + "\n",
                    text=True,
                    capture_output=True,
                    check=True,
                ).stdout.splitlines()
                self._mac_dem_cache[va] = [
                    re.sub(r"\[[0-9a-f]{16}\]", "", x.strip()) for x in out if x.strip()
                ]
        return self._mac_dem_cache[va]

    def mac_arm_demangle_all(self, va: int) -> list[str]:
        if va not in self._mac_arm_dem_cache:
            raws = self._mac_arm_all_syms.get(va, [])
            if not raws:
                self._mac_arm_dem_cache[va] = []
            else:
                out = subprocess.run(
                    ["c++filt", "--format", "rust"],
                    input="\n".join(nm[1:] for nm in raws) + "\n",
                    text=True,
                    capture_output=True,
                    check=True,
                ).stdout.splitlines()
                self._mac_arm_dem_cache[va] = [
                    re.sub(r"\[[0-9a-f]{16}\]", "", x.strip()) for x in out if x.strip()
                ]
        return self._mac_arm_dem_cache[va]

    def mac_mnems(self, va: int) -> list[str]:
        k = bisect.bisect_right(self._mac_addrs, va)
        end = self._mac_addrs[k] if k < len(self._mac_addrs) else va + 0x400
        ms = [i.mnemonic for i in self._md_x86.disasm(self._mac_d[va : va + min(end - va, 0x4000)], va)]
        while ms and ms[-1] == "int3":
            ms.pop()
        return ms

    def mac_callees(self, va: int) -> list[int]:
        k = bisect.bisect_right(self._mac_addrs, va)
        end = self._mac_addrs[k] if k < len(self._mac_addrs) else va + 0x400
        out: list[int] = []
        for ins in self._md_x86.disasm(self._mac_d[va : va + min(end - va, 0x4000)], va):
            if ins.mnemonic == "int3":
                break
            if ins.mnemonic in ("call", "jmp") and ins.operands and ins.operands[0].type == X86_OP_IMM:
                dst = ins.operands[0].imm
                if not (va <= dst < end):
                    out.append(dst)
        return out

    def win_read_rva(self, rva: int, n: int) -> bytes:
        off = self._win_tsec["rawptr"] + (rva - self._win_tsec["vaddr"])
        return self._win_pe.data[off : off + n]

    def backend_option_chain(self) -> list[tuple[str, int]]:
        """Derive the 4-slot GraphwarBackend Option drop sequence directly from macOS x86_64,
        macOS arm64, Windows COFF, and Android .symtab. Returns `[(drop_in_place_sym, win_rva), ...]`."""
        if self._backend_chain_cache is not None:
            return self._backend_chain_cache

        be_mac = "core::ptr::drop_glue::<alloc::rc::RcInner<core::cell::RefCell<graphwarrust::graphwar_backend::GraphwarBackend>>>"
        be_dip = "core::ptr::drop_in_place<alloc::rc::RcInner<core::cell::RefCell<graphwarrust::graphwar_backend::GraphwarBackend>>>"

        # 1. macOS x86_64 0x117a00
        require(self.mac_demangle_all(0x117A00) == [be_mac], "macOS x86_64 0x117a00 symbol mismatch")
        mac_opt_syms: list[str] = []
        for dst in self.mac_callees(0x117A00):
            for nm in self.mac_demangle_all(dst):
                if nm.startswith("core::ptr::drop_glue::<core::option::Option<graphwarrust::") and nm not in mac_opt_syms:
                    mac_opt_syms.append(nm)
        require(
            len(mac_opt_syms) == 5 and "GraphwarServerBrokerHandler" in mac_opt_syms[4],
            f"macOS x86_64 0x117a00 expected 5 Option drops ending in ServerBrokerHandler, got {mac_opt_syms}",
        )
        mac_opt_syms = mac_opt_syms[:4]

        # 2. macOS arm64 0x15bc88 unwind drop sequence parity
        require(self.mac_arm_demangle_all(0x15BC88) == [be_mac], "macOS arm64 0x15bc88 symbol mismatch")
        k_arm = bisect.bisect_right(self._mac_arm_addrs, 0x15BC88)
        arm_end = self._mac_arm_addrs[k_arm]
        arm_seq: list[str] = []
        for ins in self._md_arm64.disasm(self._mac_arm_d[0x15BC88:arm_end], 0x15BC88):
            if ins.mnemonic in ("bl", "b") and ins.op_str.startswith("#0x"):
                dst = int(ins.op_str[1:], 16)
                for nm in self.mac_arm_demangle_all(dst):
                    if nm in mac_opt_syms:
                        arm_seq.append(nm)
        require(arm_seq[-4:] == mac_opt_syms, f"macOS arm64 0x15bc88 Option drop order mismatch: {arm_seq}")

        # 3. Windows COFF 0x1da1a0 call sequence parity + symbol uniqueness
        dip_syms = [normalize_mac_symbol(nm) for nm in mac_opt_syms]
        w_be_rvas = self._win_by_name.get(be_dip, set())
        require(w_be_rvas == {0x1DA1A0}, f"Windows GraphwarBackend drop RVA mismatch: {w_be_rvas}")
        w_opt_rvas: list[int] = []
        for dsym in dip_syms:
            rvas = self._win_by_name.get(dsym, set())
            require(len(rvas) == 1, f"Windows missing unique COFF symbol {dsym}: {rvas}")
            w_opt_rvas.append(next(iter(rvas)))
        w_calls = [
            ins.operands[0].imm
            for ins in self._md_x86.disasm(self.win_read_rva(0x1DA1A0, 0x450), 0x1DA1A0)
            if ins.mnemonic == "call"
            and ins.operands
            and ins.operands[0].type == X86_OP_IMM
            and ins.operands[0].imm in w_opt_rvas
        ]
        require(
            w_calls[:4] == w_opt_rvas and w_calls[4:8] == w_opt_rvas,
            f"Windows 0x1da1a0 Option drop order mismatch: {[hex(x) for x in w_calls]}",
        )

        # 4. Android unstripped .symtab contains all 4 exact drop_in_place<Option<...>> symbols
        for dsym in dip_syms:
            require(dsym in self._and_syms, f"Android .symtab missing {dsym}")

        self._backend_chain_cache = list(zip(dip_syms, w_opt_rvas))
        return self._backend_chain_cache


def normalize_mac_symbol(mac_sym: str) -> str:
    """Normalize Rust v0 macOS symbol naming to Linux/Android/Windows drop_in_place & std::io spelling."""
    s = mac_sym
    if s.startswith("core::ptr::drop_glue::<") and s.endswith(">"):
        s = "core::ptr::drop_in_place<" + s[len("core::ptr::drop_glue::<") : -1] + ">"
    s = s.replace("core::io::error::Error", "std::io::error::Error")
    return s


# Cross-platform macOS x86_64 witness VAs & Linux caller/object-type bindings for all 66 targets.
# Every concrete_symbol in SPECS is verified directly against these binary witnesses (never self-trusted).
MAC_WITNESS_VA: dict[int, tuple[int, float]] = {
    0x39EF30: (0x3E060, 0.45),
    0x39F040: (0x3E1B0, 0.70),
    0x3BB1C0: (0x26660, 0.0),
    0x3C8590: (0xDD9C0, 0.85),
    0x3C9950: (0xF90, 0.70),
    0x3CA020: (0xDB0D0, 0.95),
    0x3E8FD0: (0x57AB0, 0.70),
    0x3E9050: (0x57A00, 0.60),
    0x41AE60: (0x2C850, 0.75),
    0x43D1C0: (0xC2E50, 0.0),
    0x43D320: (0xC29C0, 0.40),
    0x43D410: (0xC2CE0, 0.45),
    0x43D450: (0xC2770, 0.35),
    0x43D6B0: (0xC2850, 0.35),
    0x4603F0: (0x17A690, 0.75),
    0x460860: (0xDDA70, 0.75),
    0x460A60: (0x594E30, 0.80),
    0x460AD0: (0x594D50, 0.80),
    0x460B40: (0x594DC0, 0.80),
    0x460BB0: (0x595060, 0.80),
    0x460C20: (0x594C00, 0.80),
    0x460C90: (0x594FF0, 0.80),
    0x4846D0: (0xAAD30, 0.85),
    0x484D40: (0xAC560, 0.85),
    0x4872E0: (0x585C20, 0.85),
    0x487EC0: (0x588C70, 0.85),
    0x488BE0: (0x5873C0, 0.85),
    0x48A390: (0x585050, 0.85),
    0x48A990: (0x5901D0, 0.85),
    0x48BD70: (0x589320, 0.85),
    0x48D030: (0x58AE10, 0.85),
    0x48D5B0: (0x58A0A0, 0.85),
    0x48DD40: (0x58B370, 0.85),
    0x48E340: (0x5914B0, 0.85),
    0x48FBA0: (0x5899D0, 0.85),
    0x490300: (0x583E20, 0.85),
    0x490FB0: (0x588600, 0.85),
    0x491D50: (0x586200, 0.85),
    0x492FD0: (0x584A70, 0.85),
    0x495430: (0x58BF40, 0.85),
    0x495A30: (0x586DE0, 0.85),
    0x496010: (0x5867E0, 0.85),
    0x496C20: (0x58E9F0, 0.85),
    0x4DA4D0: (0x40120, 0.0),
    0x5091F0: (0xC7590, 0.0),
    0x5097F0: (0x10EDB0, 0.70),
    0x524520: (0x85200, 0.30),
    0x5248A0: (0x83AE0, 0.35),
    0x524920: (0x84DB0, 0.15),
    0x525050: (0x83CD0, 0.30),
    0x525410: (0x84E00, 0.65),
    0x525830: (0x84F30, 0.25),
    0x525A30: (0x851B0, 0.30),
    0x526390: (0x83C30, 0.30),
    0x526540: (0x84FD0, 0.15),
    0x527650: (0x84530, 0.45),
    0x528060: (0x1963C0, 0.0),
    0x528080: (0x1963E0, 0.0),
    0x5280A0: (0x196400, 0.0),
    0x8C54D0: (0x512810, 0.75),
}

# Linux TextureLoader (0x4c9190) SVG proof binding for the 6 TextureLoader reserve_rehash maps
TEXTURE_REHASH_SVGS: dict[int, tuple[str, str]] = {
    0x4872E0: ("res://turns_sequential.svg", "TurnMode"),
    0x488BE0: ("res://view_recent_functions.svg", "ViewFunctionMode"),
    0x48A390: ("res://turn_30s.svg", "TimeMode"),
    0x48DD40: ("res://view_names.svg", "bool"),
    0x491D50: ("res://no_chat.svg", "ChatTextures"),
    0x492FD0: ("res://axis_option_0.svg", "AxisMode"),
}

# Linux caller-location corroboration for non-TextureLoader reserve_rehash targets
REHASH_CALLER_LOCS: dict[int, tuple[int, str, str]] = {
    0x48A990: (0x4785F0, "src/graphwar_computer_player_manager.rs", "SoldierBotData"),
    0x48BD70: (0x4F90B0, "src/graphwar_lan_vbox.rs", "SocketAddr"),
    0x48D030: (0x449FA0, "godot-core/src/obj/raw_gd.rs", "ClassId"),
    0x48D5B0: (0x457790, "src/graphwar_lan_broadcaster_v6.rs", "LanGameInfoInt"),
    0x48E340: (0x519350, "src/graphwar_name_manager.rs", "alloc::string::String"),
    0x48FBA0: (0x4588D0, "src/graphwar_server_broker_handler.rs", "GameInfo"),
    0x490300: (0x3D38F0, "src/graphwar_event_handler.rs", "GraphwarEvent"),
    0x495430: (0x3D38F0, "src/graphwar_event_handler.rs", "GraphwarEvent"),
    0x495A30: (0x467530, "src/graphwar_path_calculator.rs", "V32, ()"),
    0x496010: (0x467530, "src/graphwar_path_calculator.rs", "V32, u32"),
    0x496C20: (0x464D10, "src/graphwar_color_manager.rs", "GraphwarColor"),
}

# Family -> required (cls, sub) mapping
FAMILY_CLS_SUB: dict[str, tuple[str, str]] = {
    "reserve_rehash": ("na:std-mono", "spec-hash"),
    "rawtable_drop": ("na:std-mono", "spec-hash"),
    "rc_drop_slow": ("na:std-mono", "spec-rc"),
    "arc_drop_slow": ("na:std-mono", "spec-rc"),
    "rawvec_grow_one": ("na:std-mono", "spec-std"),
    "alloc_shim": ("na:std-mono", "spec-std"),
    "vecdeque_grow": ("na:std-mono", "spec-std"),
    "fmt_write_char": ("na:std-mono", "spec-fmt"),
    "fmt_write_str": ("na:std-mono", "spec-fmt"),
    "sort_u32": ("na:std-mono", "spec-sort"),
    "tls_init": ("na:std-mono", "spec-tls"),
    "godot_inherits": ("na:gdext-glue", "godot-core"),
    "classid_fmt": ("na:gdext-glue", "godot-core"),
    "backend_opt_drop": ("na:other", "drop-glue"),
    "drop_glue": ("na:other", "drop-glue"),
    "niche_jmp": ("na:other", "drop-glue"),
    "drop_event": ("na:other", "drop-glue"),
    "hound_drop": ("na:other", "drop-glue"),
    "result_event_drop": ("na:other", "drop-glue"),
    "derive_clone": ("na:other", "macro-derive"),
}

_DEFAULT_XP: CrossPlatformWitnesses | None = None


def _get_default_xp() -> CrossPlatformWitnesses:
    global _DEFAULT_XP
    if _DEFAULT_XP is None:
        _DEFAULT_XP = CrossPlatformWitnesses(_resolve_main_repo())
    return _DEFAULT_XP


def _short_type_token(full_ty: str) -> str:
    """Extract canonical comparable short name for ICF set verification."""
    t = full_ty.strip()
    if t.startswith("godot_core::obj::gd::Gd<") and t.endswith(">"):
        inner = t[len("godot_core::obj::gd::Gd<") : -1]
        return f"Gd<{inner.rsplit('::', 1)[-1]}>"
    if t.startswith("alloc::boxed::Box<dyn "):
        return "Box<dyn FnMut(...)>"
    if t == "(vector2d::Vector2D<f64>, f64)":
        return "(Vector2D<f64>, f64)"
    if t == "vector2d::Vector2D<f64>":
        return "Vector2D<f64>"
    if t == "(clap_builder::builder::str::Str, bool)":
        return "(clap_builder::Str, bool)"
    if t.startswith("graphwarrust::"):
        parts = t.split("::")
        return f"{parts[1]}::{parts[2]}" if len(parts) >= 3 else parts[-1]
    return t.rsplit("::", 1)[-1]


def _extract_rawvec_inner(sym: str) -> str:
    m = re.fullmatch(r"<alloc::raw_vec::RawVec<(.+)>>::grow_one", sym)
    require(m is not None, f"unexpected RawVec symbol shape: {sym}")
    return m.group(1)


def _extract_rawtable_key(sym: str) -> str:
    m = re.fullmatch(r"<hashbrown::raw::RawTable<\((.+?), .+\)> as core::ops::drop::Drop>::drop", sym)
    require(m is not None, f"unexpected RawTable::drop symbol shape: {sym}")
    return m.group(1).rsplit("::", 1)[-1]


def _extract_rehash_gd_target(sym: str) -> str:
    m = re.search(r"godot_core::obj::gd::Gd<([^>]+)>", sym)
    require(m is not None, f"unexpected Gd<T> in reserve_rehash symbol: {sym}")
    return m.group(1).rsplit("::", 1)[-1]


def _extract_arc_mutex_inner(sym: str) -> str:
    m = re.fullmatch(r"<alloc::sync::Arc<std::sync::poison::mutex::Mutex<(.+)>>>::drop_slow", sym)
    require(m is not None, f"unexpected Arc<Mutex<T>>::drop_slow symbol: {sym}")
    return m.group(1).rsplit("::", 1)[-1]


def _verify_owner_or_caller(
    elf: ElfImage,
    spec: TargetSpec,
    callers: set[int],
    slots: list[int],
) -> None:
    """Bind `spec.owner_or_caller` directly to live ELF callers, GOT/vtable slots, upstream edges, and panic::Locations."""
    owner = spec.owner_or_caller.strip()
    require(bool(owner), f"{hex(spec.addr)}: empty owner_or_caller")
    slot_set = set(slots)
    cited_fns: set[int] = set()

    # 1. Count-prefixed multi-caller summaries ("N FDEs...", "N unique FDE callers...", "N GodotClass registration FDEs...")
    m_cnt = re.match(r"^(\d+)\s+(?:unique\s+|GodotClass\s+registration\s+)?FDE", owner)
    if m_cnt:
        require(
            int(m_cnt.group(1)) == len(callers),
            f"{hex(spec.addr)}: owner_or_caller caller count {m_cnt.group(1)} != live {len(callers)}",
        )
        for m_got in re.finditer(r"(?:GOT|slot)\s+(0x[0-9a-fA-F]+)", owner):
            g = int(m_got.group(1), 16)
            require(g in slot_set, f"{hex(spec.addr)}: owner_or_caller GOT {g:#x} not in live slots {[hex(x) for x in slots]}")
        # Every other 0x... address cited must be a live caller or live slot
        for h in re.findall(r"0x[0-9a-fA-F]+", owner):
            v = int(h, 16)
            require(v in callers or v in slot_set, f"{hex(spec.addr)}: owner_or_caller cites non-caller {v:#x}")
            if v in callers:
                cited_fns.add(v)
    elif owner.startswith("vtable "):
        m_vt = re.match(r"^vtable\s+(0x[0-9a-fA-F]+)(?:\+(0x[0-9a-fA-F]+))?", owner)
        require(m_vt is not None, f"{hex(spec.addr)}: malformed vtable owner {owner!r}")
        vt_base = int(m_vt.group(1), 16)
        vt_off = int(m_vt.group(2), 16) if m_vt.group(2) else 0
        require(
            (vt_base + vt_off) in slot_set,
            f"{hex(spec.addr)}: owner vtable {vt_base:#x}+{vt_off:#x} not in live slots {[hex(x) for x in slots]}",
        )
        for m_sl in re.finditer(r"slot\s+(0x[0-9a-fA-F]+)", owner):
            require(int(m_sl.group(1), 16) in slot_set, f"{hex(spec.addr)}: owner slot mismatch")
        for m_c in re.finditer(r"caller\s+(0x[0-9a-fA-F]+)", owner):
            cv = int(m_c.group(1), 16)
            require(cv in callers, f"{hex(spec.addr)}: owner caller {cv:#x} not in live callers")
            cited_fns.add(cv)
    else:
        # Exhaustive caller listing (with optional `<- upstream` chains, `GOT 0x...`, or `@ site` call sites)
        require(bool(callers), f"{hex(spec.addr)}: non-vtable owner with 0 live callers")
        for c in callers:
            require(f"{c:#x}" in owner.lower(), f"{hex(spec.addr)}: live caller {c:#x} missing from owner_or_caller {owner!r}")
            cited_fns.add(c)
        for m_got in re.finditer(r"GOT\s+(0x[0-9a-fA-F]+)", owner):
            require(int(m_got.group(1), 16) in slot_set, f"{hex(spec.addr)}: owner GOT not in live slots")
        for m_site in re.finditer(r"@\s*(0x[0-9a-fA-F]+)", owner):
            sv = int(m_site.group(1), 16)
            require(
                any(c <= sv < elf.fdes[c] for c in callers),
                f"{hex(spec.addr)}: owner site {sv:#x} outside live callers",
            )
        # Verify every `direct <- upstream` edge against live ELF disassembly
        for seg in owner.split(";"):
            if "<-" in seg:
                lhs, rhs = seg.split("<-", 1)
                lhs_hex = [int(h, 16) for h in re.findall(r"0x[0-9a-fA-F]+", lhs)]
                require(len(lhs_hex) == 1 and lhs_hex[0] in callers, f"{hex(spec.addr)}: bad <- lhs {lhs!r}")
                direct_c = lhs_hex[0]
                rhs_hex = [int(h, 16) for h in re.findall(r"0x[0-9a-fA-F]+", rhs)]
                require(bool(rhs_hex), f"{hex(spec.addr)}: empty <- rhs {rhs!r}")
                for up in rhs_hex:
                    require(up in elf.fdes, f"{hex(spec.addr)}: upstream {up:#x} not an FDE start")
                    _, up_ins = elf.disasm_fde(up)
                    up_callees = _extract_callees(elf, up, up_ins)
                    require(
                        direct_c in up_callees,
                        f"{hex(spec.addr)}: upstream {up:#x} does not call direct caller {direct_c:#x}",
                    )
                    cited_fns.add(up)
            else:
                # Strip GOT/site hexes and check every remaining hex is a live caller
                cleaned = re.sub(r"(?:GOT|@)\s*0x[0-9a-fA-F]+", "", seg)
                for h in re.findall(r"0x[0-9a-fA-F]+", cleaned):
                    v = int(h, 16)
                    require(v in callers, f"{hex(spec.addr)}: owner_or_caller cites non-caller {v:#x}")

    # 2. Any .rs filename explicitly cited in owner_or_caller must exist in live panic::Locations of cited FDEs
    for rs_path in re.findall(r"(?:godot-core/src/[a-z0-9_/]+|src/[a-z0-9_]+|[a-z0-9_]+)\.rs", owner):
        if rs_path == "pool.rs":
            loc_pool = set().union(*(elf.fn_locs(fn) for fn in cited_fns))
            require(any(loc.endswith("pool.rs") for loc in loc_pool), f"{hex(spec.addr)}: pool.rs missing in caller locs")
        else:
            loc_pool = set().union(*(elf.fn_locs(fn) for fn in cited_fns))
            require(
                any(loc.endswith(rs_path) for loc in loc_pool),
                f"{hex(spec.addr)}: cited {rs_path!r} not found in live caller panic::Locations {sorted(loc_pool)}",
            )


def _verify_symbol_binding(
    elf: ElfImage,
    spec: TargetSpec,
    insns: list,
    callees: set[int],
    callers: set[int],
    slots: list[int],
    xp: CrossPlatformWitnesses,
) -> None:
    """Bind `spec.concrete_symbol` (and metadata) directly to live binary + cross-platform witnesses."""
    sym = spec.concrete_symbol
    p = spec.params

    # 1. Family -> (cls, sub, verdict, grade, owner_or_caller) invariants
    require(spec.verdict == "resolved", f"{hex(spec.addr)}: verdict must be 'resolved'")
    require(
        spec.evidence_grade == "观测",
        f"{hex(spec.addr)}: evidence_grade must be '观测' (structural/cross-platform proof, got {spec.evidence_grade!r})",
    )
    want_cls, want_sub = FAMILY_CLS_SUB[spec.family]
    require(
        (spec.cls, spec.sub) == (want_cls, want_sub),
        f"{hex(spec.addr)}: ({spec.cls}, {spec.sub}) != expected ({want_cls}, {want_sub}) for family {spec.family}",
    )
    _verify_owner_or_caller(elf, spec, callers, slots)

    # 2. Special 4-platform & non-macOS-direct families
    if spec.family == "backend_opt_drop":
        chain = xp.backend_option_chain()
        seq_idx = p["seq_idx"]
        require(0 <= seq_idx < len(chain), f"{hex(spec.addr)}: invalid seq_idx {seq_idx}")
        expected_sym, win_rva = chain[seq_idx]
        require(
            sym == expected_sym,
            f"{hex(spec.addr)}: concrete_symbol={sym!r} != cross-platform slot {seq_idx} symbol {expected_sym!r}",
        )
        # Verify Windows companion function at `win_rva` has the EXACT SAME Option niche discriminant!
        w_insns = [
            f"{i.mnemonic} {i.op_str}"
            for i in xp._md_x86.disasm(xp.win_read_rva(win_rva, 0x30), win_rva)
        ][:12]
        niche = p["niche_imm"]
        require(
            f"cmp dword ptr [rcx], {niche}" in w_insns,
            f"{hex(spec.addr)}: Windows {win_rva:#x} ({expected_sym}) lacks cmp dword ptr [rcx], {niche}",
        )
        # Verify owner_or_caller names 0x3b7dd0 and exact drop slot index
        require(
            "0x3b7dd0" in spec.owner_or_caller and f"drop slot {seq_idx}" in spec.owner_or_caller,
            f"{hex(spec.addr)}: owner_or_caller {spec.owner_or_caller!r} mismatches 0x3b7dd0 drop slot {seq_idx}",
        )
        # Verify Linux object-type field drops match the concrete type
        if "GraphwarGameServer" in sym:
            require(
                0x43D6B0 in callees and 0x43D1C0 in callees,
                f"{hex(spec.addr)}: Option<GraphwarGameServer> missing GameInfo/Mutex Arc drops",
            )
            require(
                xp.mac_demangle_all(0xC2850)
                == ["<alloc::sync::Arc<std::sync::poison::mutex::Mutex<graphwarrust::graphwar_game_info::GameInfo>>>::drop_slow"],
                "GameInfo Arc drop macOS witness mismatch",
            )
        elif "GraphwarReplayPlayer" in sym:
            require(
                0x3C9950 in callees and any("0x50" in i.op_str for i in insns),
                f"{hex(spec.addr)}: Option<GraphwarReplayPlayer> missing GraphwarEvent drop / EventInfo stride 0x50",
            )
        return

    if spec.addr == 0x3C9A30:
        # Sole caller 0x3ca020 (verified macOS Box<meta::regex::Cache>), drops two hybrid::dfa::Cache fields (0x3c8e70)
        require(
            xp.mac_demangle_all(0xDB0D0) == ["core::ptr::drop_glue::<alloc::boxed::Box<regex_automata::meta::regex::Cache>>"]
            and spec.owner_or_caller == "0x3ca020 (drop_in_place<alloc::boxed::Box<regex_automata::meta::regex::Cache>>)",
            "0x3ca020 macOS witness mismatch",
        )
        require(
            xp.mac_demangle_all(0xDC470) == ["core::ptr::drop_glue::<regex_automata::meta::wrappers::HybridCache>"]
            and xp.mac_demangle_all(0xDC6A0) == ["core::ptr::drop_glue::<regex_automata::hybrid::dfa::Cache>"]
            and xp.mac_callees(0xDB0D0).count(0xDC470) == 1
            and xp.mac_callees(0xDC470).count(0xDC6A0) == 3,
            "0x3c9a30 macOS Box -> HybridCache -> DFA Cache chain mismatch",
        )
        require(
            any(i.mnemonic == "cmp" and i.op_str == "dword ptr [rdi], 2" for i in insns[:10])
            and any("0x160" in i.op_str for i in insns)
            and elf.read_va(0x3CA1BE, 5) == bytes.fromhex("e8 6d f8 ff ff")
            and [(i.address, i.mnemonic) for i in insns if i.op_str == "0x3c8e70"]
            == [(0x3C9A44, "call"), (0x3C9A5A, "jmp"), (0x3C9A6C, "call")],
            "0x3c9a30 missing boxed HybridCache cleanup or paired DFA fields",
        )
        want = "core::ptr::drop_in_place<regex_automata::meta::wrappers::HybridCache>"
        require(sym == want, f"0x3c9a30 concrete_symbol={sym!r} != {want!r}")
        return

    if spec.family == "godot_inherits":
        # Derive exact class names directly from Linux ClassId getters
        names = [elf.class_id_name(g) for g in p["callees"] if g != 0x47FCF0]
        require(
            names == ["Button", "Node", "BaseButton", "Control", "CanvasItem"],
            f"{hex(spec.addr)}: unexpected ClassId getter chain {names}",
        )
        src_cls, dst_cls = names[0], names[1]
        want = (
            f"<godot_core::gen::classes::{src_cls.lower()}::re_export::{src_cls} "
            f"as godot_core::obj::traits::GodotClass>::inherits::"
            f"<godot_core::gen::classes::{dst_cls.lower()}::re_export::{dst_cls}>"
        )
        require(sym == want, f"{hex(spec.addr)}: concrete_symbol={sym!r} != derived {want!r}")
        return

    if spec.family == "tls_init":
        base_sym = "std::sys::thread_local::fast_local::Key<core::cell::Cell<(u64, u64)>>::try_initialize"
        if 0x3E6260 in callers:
            want = f"{base_sym} [graphwarrust CGU]"
            require(len(callers) == 6, f"{hex(spec.addr)}: expected 6 graphwarrust CGU callers, got {len(callers)}")
        else:
            want = f"{base_sym} [godot_core CGU]"
            require(callers == {0x8D6E70}, f"{hex(spec.addr)}: expected sole godot_core caller 0x8d6e70, got {callers}")
        require(sym == want, f"{hex(spec.addr)}: concrete_symbol={sym!r} != derived {want!r}")
        return

    # 3. Direct macOS x86_64 symbol witness verification (remaining 60 targets)
    require(spec.addr in MAC_WITNESS_VA, f"{hex(spec.addr)}: missing cross-platform witness binding")
    mac_va, min_ratio = MAC_WITNESS_VA[spec.addr]
    raw_mac_syms = xp.mac_demangle_all(mac_va)
    require(bool(raw_mac_syms), f"{hex(spec.addr)}: macOS {mac_va:#x} has no symbol")
    norm_mac_syms = [normalize_mac_symbol(s) for s in raw_mac_syms]

    if min_ratio > 0.0:
        lm = [i.mnemonic for i in insns if i.mnemonic != "int3"]
        mm = xp.mac_mnems(mac_va)
        ratio = difflib.SequenceMatcher(None, lm, mm, autojunk=False).ratio()
        require(
            ratio >= min_ratio,
            f"{hex(spec.addr)}: Linux-vs-macOS {mac_va:#x} mnemonic ratio {ratio:.3f} < {min_ratio:.2f}",
        )

    if spec.inner_certainty in ("unique", "n/a"):
        require(
            len(norm_mac_syms) == 1,
            f"{hex(spec.addr)}: certainty={spec.inner_certainty} but macOS {mac_va:#x} is {len(norm_mac_syms)}-way ICF: {norm_mac_syms}",
        )
        require(
            sym == norm_mac_syms[0],
            f"{hex(spec.addr)}: concrete_symbol={sym!r} != macOS {mac_va:#x} symbol {norm_mac_syms[0]!r}",
        )
    elif spec.inner_certainty == "closed-icf":
        if spec.addr == 0x3E8FD0:
            # Verify macOS VersionInfoEvent + exact 2 Linux call sites inside 0x3e8a60 (JT[4] + arm 65)
            require(
                norm_mac_syms == ["<graphwarrust::graphwar_event::VersionInfoEvent as core::clone::Clone>::clone"],
                f"0x3e8fd0 macOS witness mismatch: {norm_mac_syms}",
            )
            _, c_insns = elf.disasm_fde(0x3E8A60)
            sites = [
                i.address
                for i in c_insns
                if i.mnemonic == "call" and i.operands and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == 0x3E8FD0
            ]
            require(sites == [0x3E8ADB, 0x3E8BC9], f"0x3e8fd0 unexpected call sites in 0x3e8a60: {[hex(x) for x in sites]}")
            want = "<graphwarrust::graphwar_event::NewConnectionRequestEvent | VersionInfoEvent as core::clone::Clone>::clone"
            require(sym == want, f"0x3e8fd0 concrete_symbol={sym!r} != {want!r}")
        elif spec.family == "rawvec_grow_one":
            require(
                len(slots) == len(norm_mac_syms) and len(norm_mac_syms) >= 2,
                f"{hex(spec.addr)}: closed-icf slot count {len(slots)} != macOS ICF count {len(norm_mac_syms)}",
            )
            m = re.fullmatch(
                rf"<alloc::raw_vec::RawVec<T \[{len(slots)}-slot closed-ICF: ([^\]]+)\]>>::grow_one",
                sym,
            )
            require(m is not None, f"{hex(spec.addr)}: malformed closed-ICF RawVec symbol {sym!r}")
            claimed = {tok.strip() for tok in m.group(1).split("|")}
            mac_short = {_short_type_token(_extract_rawvec_inner(s)) for s in norm_mac_syms}
            # Allow unqualified or module::Type spelling when unique in macOS set
            mac_unqual = {t.rsplit("::", 1)[-1] for t in mac_short}
            matched = set()
            for ct in claimed:
                hits = [ms for ms in mac_short if ct == ms or ("::" not in ct and ct == ms.rsplit("::", 1)[-1])]
                require(len(hits) == 1, f"{hex(spec.addr)}: ICF member {ct!r} not uniquely matched in macOS {sorted(mac_short)}")
                matched.add(hits[0])
            require(
                matched == mac_short and len(claimed) == len(mac_short),
                f"{hex(spec.addr)}: closed-ICF set {sorted(claimed)} != macOS {sorted(mac_short)} (unqual={sorted(mac_unqual)})",
            )
        elif spec.family == "rawtable_drop":
            require(len(norm_mac_syms) >= 2, f"{hex(spec.addr)}: expected multi-symbol ICF at macOS {mac_va:#x}")
            m = re.fullmatch(
                rf"<hashbrown::raw::RawTable<\(K, godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>\)> as core::ops::drop::Drop>::drop \[{len(norm_mac_syms)}-type closed-ICF: ([^\]]+)\]",
                sym,
            )
            require(m is not None, f"{hex(spec.addr)}: malformed closed-ICF RawTable::drop symbol {sym!r}")
            claimed = {tok.strip() for tok in m.group(1).split("|")}
            mac_keys = {_extract_rawtable_key(s) for s in norm_mac_syms}
            require(
                claimed == mac_keys and len(claimed) == len(norm_mac_syms),
                f"{hex(spec.addr)}: RawTable::drop ICF keys {sorted(claimed)} != macOS {sorted(mac_keys)}",
            )
        elif spec.family == "reserve_rehash":
            require(
                len(slots) == len(norm_mac_syms) and len(norm_mac_syms) >= 2,
                f"{hex(spec.addr)}: closed-icf slot count {len(slots)} != macOS ICF count {len(norm_mac_syms)}",
            )
            m = re.fullmatch(
                rf"<hashbrown::raw::RawTable<\(alloc::string::String, godot_core::obj::gd::Gd<([^>]+)>\)>>::reserve_rehash \[{len(slots)}-slot closed-ICF\]",
                sym,
            )
            require(m is not None, f"{hex(spec.addr)}: malformed closed-ICF reserve_rehash symbol {sym!r}")
            claimed = {tok.strip() for tok in m.group(1).split("|")}
            mac_targets = {_extract_rehash_gd_target(s) for s in norm_mac_syms}
            require(
                claimed == mac_targets and len(claimed) == len(norm_mac_syms),
                f"{hex(spec.addr)}: reserve_rehash ICF targets {sorted(claimed)} != macOS {sorted(mac_targets)}",
            )
        else:
            raise AssertionError(f"{hex(spec.addr)}: unhandled closed-icf family {spec.family}")
    elif spec.inner_certainty == "partial":
        # Partial ICF: Linux GOT slot count differs from macOS ICF count; every named member must be macOS-verified.
        require(
            len(slots) != len(norm_mac_syms) and len(norm_mac_syms) >= 2,
            f"{hex(spec.addr)}: partial certainty requires Linux/macOS ICF slot divergence (Linux={len(slots)}, macOS={len(norm_mac_syms)})",
        )
        if spec.family == "arc_drop_slow":
            m = re.fullmatch(
                r"<alloc::sync::Arc<std::sync::poison::mutex::Mutex<T> \[T=([^\]]+)\]>>::drop_slow",
                sym,
            )
            require(m is not None, f"{hex(spec.addr)}: malformed partial Arc symbol {sym!r}")
            parts = [tok.strip() for tok in m.group(1).split("|")]
            concrete_parts = {tok for tok in parts if not tok.startswith("<=")}
            unknown_parts = [tok for tok in parts if tok.startswith("<=")]
            mac_inners = {_extract_arc_mutex_inner(s) for s in norm_mac_syms}
            want_unknown = f"<={p['arc_size'] - 0x10}B no-drop"
            require(
                concrete_parts == mac_inners and unknown_parts == [want_unknown] and len(parts) == len(mac_inners) + 1,
                f"{hex(spec.addr)}: partial Arc types {parts} != macOS {sorted(mac_inners)} + [{want_unknown!r}]",
            )
        elif spec.family == "rawvec_grow_one":
            m = re.fullmatch(
                rf"<alloc::raw_vec::RawVec<T \[{len(slots)}-slot ICF: ([^\]]+)\]>>::grow_one",
                sym,
            )
            require(m is not None, f"{hex(spec.addr)}: malformed partial RawVec symbol {sym!r}")
            claimed = {tok.strip() for tok in m.group(1).split("|")}
            mac_short = {_short_type_token(_extract_rawvec_inner(s)) for s in norm_mac_syms}
            matched = set()
            for ct in claimed:
                hits = [ms for ms in mac_short if ct == ms or ("::" not in ct and ct == ms.rsplit("::", 1)[-1])]
                require(len(hits) == 1, f"{hex(spec.addr)}: partial ICF member {ct!r} not uniquely matched in macOS {sorted(mac_short)}")
                matched.add(hits[0])
            require(
                matched == mac_short and len(claimed) == len(mac_short),
                f"{hex(spec.addr)}: partial RawVec concrete types {sorted(claimed)} != macOS {sorted(mac_short)}",
            )
        else:
            raise AssertionError(f"{hex(spec.addr)}: unhandled partial family {spec.family}")
    else:
        raise AssertionError(f"{hex(spec.addr)}: unexpected certainty {spec.inner_certainty!r}")

    # 4. Linux caller / SVG / Location / object-type corroboration (blocks synchronized mac_va+symbol swaps!)
    if spec.addr == 0x3CA020:
        # The boxed variant also frees its own storage in the normal and unwind exits.
        args = bytes.fromhex("be 78 05 00 00 ba 08 00 00 00")
        require(
            elf.read_va(0x3CA118, len(args)) == elf.read_va(0x3CA1D8, len(args)) == args
            and elf.read_va(0x3CA12A, 6) == bytes.fromhex("ff 25 70 04 5f 00")
            and elf.read_va(0x3CA1E5, 6) == bytes.fromhex("ff 15 b5 03 5f 00")
            and elf.rel_by_slot.get(0x9BA5A0) == 0x528070
            and mac_va == 0xDB0D0 and xp.mac_callees(0xDBEF0).count(mac_va) == 2,
            "0x3ca020 missing Box<Cache> storage deallocation or macOS CacheLine caller",
        )
    if spec.addr in TEXTURE_REHASH_SVGS:
        want_svg, want_key = TEXTURE_REHASH_SVGS[spec.addr]
        svgs = elf.texture_loader_svgs_for(p["callers"][0])
        require(
            want_svg in svgs and want_key in sym,
            f"{hex(spec.addr)}: TextureLoader SVGs {svgs} do not corroborate key {want_key!r} in {sym!r}",
        )
    elif spec.addr in REHASH_CALLER_LOCS:
        up_fn, want_loc_substr, want_sym_substr = REHASH_CALLER_LOCS[spec.addr]
        c0 = p["callers"][0]
        if up_fn != c0:
            _, up_ins = elf.disasm_fde(up_fn)
            require(
                c0 in _extract_callees(elf, up_fn, up_ins),
                f"{hex(spec.addr)}: upstream {up_fn:#x} does not call direct caller {c0:#x}",
            )
        locs = elf.fn_locs(up_fn)
        require(
            any(want_loc_substr in loc for loc in locs) and want_sym_substr in sym,
            f"{hex(spec.addr)}: caller {up_fn:#x} locs {sorted(locs)} do not corroborate {want_sym_substr!r} in {sym!r}",
        )
    elif spec.addr == 0x487EC0:
        # p["callers"][0] (0x442aa0) <- 0x4ad380 (GraphwarLevelManager::new, embeds campaign level titles)
        c0 = p["callers"][0]
        _, lvl_ins = elf.disasm_fde(0x4AD380)
        require(
            any(i.mnemonic == "call" and i.operands and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == c0 for i in lvl_ins)
            and "LevelData" in sym,
            f"0x487ec0 LevelData caller chain 0x4ad380 -> {c0:#x} mismatch",
        )
    elif spec.family == "rc_drop_slow":
        # Cross-check Linux object-type signature (unique sub_callee + caller src/ Location)
        rc_sub_corroboration = {
            0x524520: ("GraphwarClientConnectionHandler", 0x43D450),
            0x5248A0: ("GraphwarEventQueue", 0x520620),
            0x524920: ("GraphwarGraphicsManager", 0x484840),
            0x525050: ("GraphwarNameManager", 0x484840),
            0x525410: ("GraphwarModuleContainer", 0x526CF0),
            0x525830: ("GraphwarObstacleManager", 0x43D410),
            0x525A30: ("GraphwarComputerPlayerManager", 0x484D40),
            0x526390: ("GraphwarLifeManager", 0x43D380),
            0x526540: ("GraphwarGameStateManager", 0x484270),
            0x527650: ("GraphwarEffectManager", 0x484940),
        }
        want_ty, want_sub_callee = rc_sub_corroboration[spec.addr]
        require(
            want_ty in sym and p["sub_callee"] == want_sub_callee and want_sub_callee in callees,
            f"{hex(spec.addr)}: rc_drop_slow type {want_ty} / sub_callee {want_sub_callee:#x} mismatch",
        )
    elif spec.family == "arc_drop_slow":
        if spec.addr == 0x43D450:
            require(any(i.mnemonic == "cmp" and "-1" in i.op_str for i in insns) and "TcpStream" in sym,
                    "0x43d450 TcpStream fd!=-1 check mismatch")
        elif spec.addr == 0x43D320:
            require(
                any(i.mnemonic == "lea" and "rsi*8 + 0x17" in i.op_str for i in insns)
                and any(i.mnemonic == "mov" and i.op_str == "edx, 0x10" for i in insns)
                and "GraphwarTeamData" in sym,
                "0x43d320 GraphwarTeamData stride-8 Copy RawTable drop check mismatch",
            )
        elif spec.addr == 0x43D410:
            require(any(i.mnemonic == "mov" and i.op_str == "edx, 1" for i in insns) and "GraphwarObstacleData" in sym,
                    "0x43d410 GraphwarObstacleData Vec<u8> drop check mismatch")
        elif spec.addr == 0x43D6B0:
            require(any(i.mnemonic == "mov" and i.op_str == "edx, 1" for i in insns) and 0x3B76C0 in callers and "GameInfo" in sym,
                    "0x43d6b0 GameInfo String drop / 0x3b76c0 caller check mismatch")
    elif spec.family == "alloc_shim":
        expected_shim = {
            0x528060: "__rustc::__rust_alloc",
            0x528080: "__rustc::__rust_realloc",
            0x5280A0: "__rustc::__rust_no_alloc_shim_is_unstable_v2",
        }[spec.addr]
        require(sym == expected_shim, f"{hex(spec.addr)}: alloc_shim symbol {sym!r} != {expected_shim!r}")


def _extract_callees(elf: ElfImage, addr: int, insns: list) -> set[int]:
    end = elf.fdes[addr]
    out: set[int] = set()
    for ins in insns:
        if ins.mnemonic in ("call", "jmp") and ins.operands:
            op = ins.operands[0]
            if op.type == X86_OP_IMM:
                if not (addr <= op.imm < end):
                    out.add(op.imm)
            elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                slot = ins.address + ins.size + op.mem.disp
                if slot in elf.rel_by_slot:
                    out.add(elf.rel_by_slot[slot])
        elif (
            ins.mnemonic == "mov"
            and len(ins.operands) == 2
            and ins.operands[1].type == X86_OP_MEM
            and ins.operands[1].mem.base == X86_REG_RIP
        ):
            slot = ins.address + ins.size + ins.operands[1].mem.disp
            if slot in elf.rel_by_slot:
                out.add(elf.rel_by_slot[slot])
    return out


def verify_one(
    elf: ElfImage,
    spec: TargetSpec,
    callers_map: dict[int, set[int]],
    xp: CrossPlatformWitnesses | None = None,
) -> str:
    require(spec.kind in VALID_KINDS, f"{hex(spec.addr)}: invalid kind {spec.kind}")
    require(spec.evidence_grade in VALID_GRADES, f"{hex(spec.addr)}: invalid grade")
    require(spec.inner_certainty in VALID_CERTAINTY, f"{hex(spec.addr)}: invalid certainty")
    require(spec.addr in elf.fdes, f"{hex(spec.addr)}: not an FDE start")
    actual_sz = elf.fdes[spec.addr] - spec.addr
    require(
        actual_sz == spec.fde_size,
        f"{hex(spec.addr)}: FDE size mismatch got {hex(actual_sz)} expected {hex(spec.fde_size)}",
    )

    code, insns = elf.disasm_fde(spec.addr)
    sha16 = hashlib.sha256(code).hexdigest()[:16]
    callees = _extract_callees(elf, spec.addr, insns)
    callers = callers_map.get(spec.addr, set())
    slots = sorted(elf.slots_by_target.get(spec.addr, []))
    p = spec.params

    if spec.family == "reserve_rehash":
        for req in (0x91AD40, 0x5280A0, 0x528060, p["hash_one"]):
            require(req in callees, f"{hex(spec.addr)}: missing callee {hex(req)}")
        require(slots == sorted(p["slots"]), f"{hex(spec.addr)}: GOT slots {slots} != {p['slots']}")
        require(
            callers == set(p["callers"]),
            f"{hex(spec.addr)}: callers {sorted(map(hex, callers))} != {sorted(map(hex, p['callers']))}",
        )
    elif spec.family == "alloc_shim":
        require(
            slots == [p["slot"]],
            f"{hex(spec.addr)}: alloc_shim GOT slots {[hex(s) for s in slots]} != [{hex(p['slot'])}]",
        )
        require(len(insns) == 1 and insns[0].mnemonic == p["mnemonic"], f"{hex(spec.addr)}: unexpected shim insns")
        if p["target"] is not None:
            require(insns[0].operands[0].imm == p["target"], f"{hex(spec.addr)}: shim target mismatch")
    elif spec.family == "rc_drop_slow":
        require(
            slots == [p["slot"]],
            f"{hex(spec.addr)}: Rc GOT slots {[hex(s) for s in slots]} != [{hex(p['slot'])}]",
        )
        require(p["sub_callee"] in callees, f"{hex(spec.addr)}: missing sub_callee {hex(p['sub_callee'])}")
        require(
            any(i.mnemonic == "dec" and "rbx + 8" in i.op_str for i in insns),
            f"{hex(spec.addr)}: missing non-atomic RcBox weak dec",
        )
        sz_hex = hex(p["rcbox_size"])
        require(
            any(i.mnemonic == "mov" and i.op_str in (f"esi, {sz_hex}", f"esi, {p['rcbox_size']}") for i in insns),
            f"{hex(spec.addr)}: missing RcBox dealloc size {sz_hex}",
        )
    elif spec.family == "arc_drop_slow":
        require(slots == sorted(p["slots"]), f"{hex(spec.addr)}: Arc GOT slots mismatch")
        require(
            any("lock dec" in f"{i.mnemonic} {i.op_str}" for i in insns),
            f"{hex(spec.addr)}: missing atomic lock dec",
        )
        sz_hex = hex(p["arc_size"])
        require(
            any(i.mnemonic == "mov" and i.op_str in (f"esi, {sz_hex}", f"esi, {p['arc_size']}") for i in insns),
            f"{hex(spec.addr)}: missing ArcInner size {sz_hex}",
        )
    elif spec.family == "rawvec_grow_one":
        require(slots == sorted(p["slots"]), f"{hex(spec.addr)}: RawVec GOT slots mismatch")
        require(0x460FA0 in callees and 0x91DD8C in callees, f"{hex(spec.addr)}: missing finish_grow/handle_error")
        require(any(i.mnemonic == "mov" and i.op_str == "r8d, 8" for i in insns), f"{hex(spec.addr)}: missing align 8")
        es = hex(p["elem_size"])
        require(
            any(i.mnemonic == "mov" and i.op_str in (f"r9d, {es}", f"r9d, {p['elem_size']}") for i in insns),
            f"{hex(spec.addr)}: missing elem_size {es}",
        )
    elif spec.family == "fmt_write_char":
        require(slots == [p["vtable_slot"]], f"{hex(spec.addr)}: vtable slot mismatch")
        require(p["callee"] in callees, f"{hex(spec.addr)}: missing callee")
        require(any(i.mnemonic == "cmp" and "0x10000" in i.op_str for i in insns), f"{hex(spec.addr)}: missing 0x10000 cmp")
    elif spec.family == "fmt_write_str":
        require(slots == [p["vtable_slot"]], f"{hex(spec.addr)}: vtable slot mismatch")
        require(p["callee"] in callees, f"{hex(spec.addr)}: missing callee")
    elif spec.family == "backend_opt_drop":
        require(slots == [], f"{hex(spec.addr)}: expected 0 reloc slots, got {slots}")
        require(
            callers == set(p["callers"]),
            f"{hex(spec.addr)}: callers {sorted(map(hex, callers))} != {sorted(map(hex, p['callers']))}",
        )
        for c in p["callees"]:
            require(c in callees, f"{hex(spec.addr)}: missing callee {hex(c)}")
        # Verify exact Option<T> niche discriminant at entry (`cmp dword ptr [rdi], <niche_imm>`)
        niche = p["niche_imm"]
        require(
            any(i.mnemonic == "cmp" and i.op_str == f"dword ptr [rdi], {niche}" for i in insns[:12]),
            f"{hex(spec.addr)}: missing niche check cmp dword ptr [rdi], {niche}",
        )
        # Verify sequential drop-call order inside 0x3b7dd0 (drop_in_place<RcInner<RefCell<GraphwarBackend>>>)
        _, p_insns = elf.disasm_fde(0x3B7DD0)
        seq_expected = [0x3B76C0, 0x3B7550, 0x3B7920, 0x3B7AC0]
        seq_seen: list[int] = []
        for pi in p_insns:
            if pi.mnemonic == "call" and pi.operands and pi.operands[0].type == X86_OP_IMM:
                dst = pi.operands[0].imm
                if dst in seq_expected and dst not in seq_seen:
                    seq_seen.append(dst)
        require(
            seq_seen == seq_expected,
            f"0x3b7dd0 Option drop sequence {[hex(x) for x in seq_seen]} != {[hex(x) for x in seq_expected]}",
        )
        require(
            seq_seen[p["seq_idx"]] == spec.addr,
            f"{hex(spec.addr)}: expected at 0x3b7dd0 seq_idx={p['seq_idx']}, got {hex(seq_seen[p['seq_idx']])}",
        )
    elif spec.family == "drop_glue":
        require(slots == [], f"{hex(spec.addr)}: expected 0 reloc slots, got {slots}")
        require(
            callers == set(p["callers"]),
            f"{hex(spec.addr)}: callers {sorted(map(hex, callers))} != {sorted(map(hex, p['callers']))}",
        )
        for c in p["callees"]:
            require(c in callees, f"{hex(spec.addr)}: missing callee {hex(c)}")
    elif spec.family == "niche_jmp":
        require(slots == [], f"{hex(spec.addr)}: expected 0 slots")
        require(callers == set(p["callers"]), f"{hex(spec.addr)}: callers mismatch")
        require(
            any(i.mnemonic == "jne" and i.operands and i.operands[0].imm == p["target"] for i in insns),
            f"{hex(spec.addr)}: missing jne target",
        )
    elif spec.family == "drop_event":
        require(slots == [], f"{hex(spec.addr)}: expected 0 slots")
        require(len(callers) >= p["min_callers"], f"{hex(spec.addr)}: too few callers")
        require(
            any(
                i.mnemonic == "lea"
                and len(i.operands) == 2
                and i.operands[1].type == X86_OP_MEM
                and i.operands[1].mem.base == X86_REG_RIP
                and i.address + i.size + i.operands[1].mem.disp == p["jtable"]
                for i in insns
            ),
            f"{hex(spec.addr)}: missing jump table lea",
        )
    elif spec.family == "derive_clone":
        require(slots == [], f"{hex(spec.addr)}: expected 0 slots")
        require(callers == set(p["callers"]), f"{hex(spec.addr)}: callers mismatch")
        require(p["clone_fn"] in callees, f"{hex(spec.addr)}: missing clone_fn")
    elif spec.family == "godot_inherits":
        require(slots == [], f"{hex(spec.addr)}: expected 0 slots")
        require(callers == set(p["callers"]), f"{hex(spec.addr)}: callers mismatch")
        for c in p["callees"]:
            require(c in callees, f"{hex(spec.addr)}: missing ClassId getter {hex(c)}")
    elif spec.family == "sort_u32":
        require(slots == sorted(p["slots"]), f"{hex(spec.addr)}: slots mismatch")
        require(callers == set(p["callers"]), f"{hex(spec.addr)}: callers mismatch")
    elif spec.family == "rawtable_drop":
        require(slots == [], f"{hex(spec.addr)}: expected 0 slots")
        require(callers == set(p["callers"]), f"{hex(spec.addr)}: callers mismatch")
        require(any(i.mnemonic == "pmovmskb" for i in insns), f"{hex(spec.addr)}: missing pmovmskb")
        if "imul_stride" in p:
            require(
                any(
                    i.mnemonic == "imul"
                    and len(i.operands) == 3
                    and i.operands[2].imm == p["imul_stride"]
                    for i in insns
                ),
                f"{hex(spec.addr)}: missing imul stride",
            )
    elif spec.family == "tls_init":
        require(slots == [], f"{hex(spec.addr)}: expected 0 slots")
        require(p["callee"] in callees, f"{hex(spec.addr)}: missing callee")
        require(len(callers) >= p["min_callers"], f"{hex(spec.addr)}: too few callers")
        require(
            any(i.mnemonic == "cmp" and "byte ptr [rdi + 0x10], 0" in i.op_str for i in insns),
            f"{hex(spec.addr)}: missing TLS init flag check",
        )
    elif spec.family == "hound_drop":
        require(slots == [p["vtable_slot"]], f"{hex(spec.addr)}: vtable slot mismatch")
        require(elf.rel_by_slot.get(p["vtable_slot"] + 0x18) == p["fmt_fn"], f"{hex(spec.addr)}: fmt_fn mismatch")
        require(p["target"] in callees, f"{hex(spec.addr)}: missing target")
        require(b"IoError" in elf.read_va(0x1C3AB4, 32), f"{hex(spec.addr)}: missing IoError literal")
    elif spec.family == "result_event_drop":
        require(slots == [], f"{hex(spec.addr)}: expected 0 slots")
        require(callers == set(p["callers"]), f"{hex(spec.addr)}: callers mismatch")
        require(p["ok_drop"] in callees, f"{hex(spec.addr)}: missing ok_drop")
        require(
            any(
                i.mnemonic == "movabs"
                and (i.operands[1].imm & 0xFFFFFFFFFFFFFFFF) == p["err_tag"]
                for i in insns
            ),
            f"{hex(spec.addr)}: missing err_tag",
        )
    elif spec.family == "vecdeque_grow":
        require(slots == [p["slot"]], f"{hex(spec.addr)}: slot mismatch")
        require(p["grow_one"] in callees, f"{hex(spec.addr)}: missing grow_one")
    elif spec.family == "classid_fmt":
        require(slots == [p["slot"]], f"{hex(spec.addr)}: slot mismatch")
        require(p["callee"] in callees, f"{hex(spec.addr)}: missing callee")
        require(
            elf.read_va(p["rodata_va"], len(p["rodata_bytes"])) == p["rodata_bytes"],
            f"{hex(spec.addr)}: rodata mismatch",
        )
    else:
        raise ValueError(f"unknown family {spec.family}")

    _verify_symbol_binding(elf, spec, insns, callees, callers, slots, xp or _get_default_xp())
    return sha16


def run_negative_tests(
    elf: ElfImage, callers_map: dict[int, set[int]], xp: CrossPlatformWitnesses | None = None
) -> int:
    """Confirm verifier rejects mutated params, swapped concrete_symbols, wrong parents/grades/generics,
    broken ICF sets, and mislabeled partial certainty, while accepting valid ICF & partial controls."""
    witnesses = xp or _get_default_xp()
    by_addr = {s.addr: s for s in SPECS}
    neg_count = 0

    def must_reject(label: str, mutated: TargetSpec) -> None:
        nonlocal neg_count
        try:
            verify_one(elf, mutated, callers_map, witnesses)
        except AssertionError:
            neg_count += 1
            return
        raise RuntimeError(f"negative test failed ({label}): mutated {hex(mutated.addr)} was accepted")

    # 1. Structural binary mutations
    base = SPECS[0]
    must_reject("bad FDE size", TargetSpec(**{**base.__dict__, "fde_size": base.fde_size + 1}))

    rehash = next(s for s in SPECS if s.family == "reserve_rehash")
    must_reject(
        "bad hash_one",
        TargetSpec(**{**rehash.__dict__, "params": {**rehash.params, "hash_one": 0x47DEAD}}),
    )

    rv = next(s for s in SPECS if s.family == "rawvec_grow_one")
    must_reject(
        "bad RawVec elem_size",
        TargetSpec(**{**rv.__dict__, "params": {**rv.params, "elem_size": rv.params["elem_size"] + 8}}),
    )

    shim = next(s for s in SPECS if s.family == "alloc_shim")
    must_reject(
        "bad alloc_shim GOT slot",
        TargetSpec(**{**shim.__dict__, "params": {**shim.params, "slot": 0x9BA598}}),
    )

    # 2. Swap 0x3b76c0 <-> 0x3b7920 params AND swap ONLY concrete_symbol (A2 blindspot!)
    s_srv = by_addr[0x3B76C0]
    s_rep = by_addr[0x3B7920]
    must_reject("0x3b76c0 swapped params", TargetSpec(**{**s_srv.__dict__, "params": s_rep.params}))
    must_reject("0x3b7920 swapped params", TargetSpec(**{**s_rep.__dict__, "params": s_srv.params}))
    must_reject(
        "0x3b76c0 swapped concrete_symbol ONLY",
        TargetSpec(**{**s_srv.__dict__, "concrete_symbol": s_rep.concrete_symbol}),
    )
    must_reject(
        "0x3b7920 swapped concrete_symbol ONLY",
        TargetSpec(**{**s_rep.__dict__, "concrete_symbol": s_srv.concrete_symbol}),
    )
    must_reject(
        "0x3b76c0 wrong generic arg Option<GraphwarGameClient>",
        TargetSpec(
            **{
                **s_srv.__dict__,
                "concrete_symbol": "core::ptr::drop_in_place<core::option::Option<graphwarrust::graphwar_game_client::GraphwarGameClient>>",
            }
        ),
    )
    must_reject(
        "0x3b76c0 wrong parent owner_or_caller",
        TargetSpec(**{**s_srv.__dict__, "owner_or_caller": "0x3b80b0 (wrong parent, drop slot 2)"}),
    )

    # 3. Swap ONLY concrete_symbol on identical-body reserve_rehash (TurnMode <-> ViewFunctionMode)
    s_turn, s_view = by_addr[0x4872E0], by_addr[0x488BE0]
    must_reject(
        "0x4872e0 swapped concrete_symbol ONLY",
        TargetSpec(**{**s_turn.__dict__, "concrete_symbol": s_view.concrete_symbol}),
    )
    must_reject(
        "0x488be0 swapped concrete_symbol ONLY",
        TargetSpec(**{**s_view.__dict__, "concrete_symbol": s_turn.concrete_symbol}),
    )

    # 4. Swap ONLY concrete_symbol on same-RcBox-0x60 rc_drop_slow (NameManager <-> ComputerPlayerManager)
    s_name, s_bot = by_addr[0x525050], by_addr[0x525A30]
    must_reject(
        "0x525050 swapped concrete_symbol ONLY",
        TargetSpec(**{**s_name.__dict__, "concrete_symbol": s_bot.concrete_symbol}),
    )

    # 5. Swap ONLY concrete_symbol on TLS CGU copies (graphwarrust <-> godot_core)
    s_tls1, s_tls2 = by_addr[0x4D8700], by_addr[0x8DBD20]
    must_reject(
        "0x4d8700 swapped TLS CGU tag",
        TargetSpec(**{**s_tls1.__dict__, "concrete_symbol": s_tls2.concrete_symbol}),
    )

    # 6. Closed-ICF corruption & partial certainty overclaim
    s_icf7 = by_addr[0x4846D0]
    must_reject(
        "0x4846d0 corrupted closed-ICF member",
        TargetSpec(**{**s_icf7.__dict__, "concrete_symbol": s_icf7.concrete_symbol.replace("AxisMode", "BotData")}),
    )
    s_part = by_addr[0x43D1C0]
    must_reject(
        "0x43d1c0 partial mislabeled unique",
        TargetSpec(**{**s_part.__dict__, "inner_certainty": "unique"}),
    )
    must_reject(
        "0x43d1c0 partial bogus unknown-slot qualifier",
        TargetSpec(**{**s_part.__dict__, "concrete_symbol": s_part.concrete_symbol.replace("<=8B no-drop", "<=999B bogus")}),
    )
    must_reject(
        "0x43d1c0 partial dropped unknown-slot qualifier",
        TargetSpec(**{**s_part.__dict__, "concrete_symbol": s_part.concrete_symbol.replace(" | <=8B no-drop", "")}),
    )
    must_reject(
        "0x3b76c0 invalid grade 推断",
        TargetSpec(**{**s_srv.__dict__, "evidence_grade": "推断"}),
    )
    must_reject(
        "0x3b76c0 unsupported grade overclaim 逐位",
        TargetSpec(**{**s_srv.__dict__, "evidence_grade": "逐位"}),
    )
    must_reject(
        "0x48a990 wrong owner_or_caller module",
        TargetSpec(**{**by_addr[0x48A990].__dict__, "owner_or_caller": "0x43e500 <- 0x4785f0 (src/wrong_module.rs:221)"}),
    )
    must_reject(
        "0x39ef30 wrong vtable owner_or_caller",
        TargetSpec(**{**by_addr[0x39EF30].__dict__, "owner_or_caller": "vtable 0x952530+0x18 (slot 0x952548)"}),
    )

    cache = by_addr[0x3C9A30]
    must_reject(
        "0x3c9a30 old single-DFA label",
        TargetSpec(**{**cache.__dict__, "concrete_symbol": cache.concrete_symbol.replace("HybridCache", "ReverseHybridCache")}),
    )
    # 7. Positive controls: legitimate closed-ICF and partial-certainty rows pass
    verify_one(elf, s_icf7, callers_map, witnesses)
    verify_one(elf, by_addr[0x460AD0], callers_map, witnesses)
    verify_one(elf, by_addr[0x490FB0], callers_map, witnesses)
    verify_one(elf, s_part, callers_map, witnesses)
    verify_one(elf, by_addr[0x460C20], callers_map, witnesses)

    return neg_count


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/unknown_b_std.tsv")
    ap.add_argument("--check", action="store_true", help="Verify binary assertions & TSV parity")
    ap.add_argument(
        "--frozen-tsv",
        type=Path,
        default=None,
        help="Optional external frozen target TSV to cross-check 66/66 address parity",
    )
    args = ap.parse_args()
    if not (args.write or args.check):
        args.check = True

    main_repo = _resolve_main_repo()
    linux_so = main_repo / ".reference" / "game" / "libgraphwarrust.so"
    elf = ElfImage(linux_so)
    require(elf.sha256 == LINUX_SHA256, f"Linux .so sha256 mismatch: {elf.sha256}")

    # Positive relocation scanner controls
    require(elf.rel_by_slot.get(0x9BA5A0) == 0x528070, "positive control 0x9ba5a0->0x528070 failed")
    require(elf.rel_by_slot.get(0x9BBA58) == 0x48BD70, "positive control 0x9bba58->0x48bd70 failed")

    # Embedded frozen 66/66 address parity (+ optional explicit --frozen-tsv check; no .agent-work default)
    spec_addrs = tuple(s.addr for s in SPECS)
    require(len(FROZEN_ADDRS) == 66 and spec_addrs == FROZEN_ADDRS, "spec/FROZEN_ADDRS mismatch")
    if args.frozen_tsv is not None:
        with args.frozen_tsv.open(encoding="utf-8") as f:
            ext_addrs = tuple(int(r["addr"], 16) for r in csv.DictReader(f, delimiter="\t"))
        require(ext_addrs == FROZEN_ADDRS, f"external frozen TSV mismatch: {args.frozen_tsv}")

    xp = CrossPlatformWitnesses(main_repo)
    callers_map = elf.scan_callers(set(spec_addrs))

    rows: list[dict[str, str]] = []
    for spec in SPECS:
        sha16 = verify_one(elf, spec, callers_map, xp)
        rows.append(
            {
                "addr": hex(spec.addr),
                "fde_size": hex(spec.fde_size),
                "fde_sha256_16": sha16,
                "verdict": spec.verdict,
                "cls": spec.cls,
                "sub": spec.sub,
                "kind": spec.kind,
                "inner_certainty": spec.inner_certainty,
                "concrete_symbol": spec.concrete_symbol,
                "owner_or_caller": spec.owner_or_caller,
                "evidence_grade": spec.evidence_grade,
                "evidence_detail": spec.evidence_detail,
            }
        )

    neg_ok = run_negative_tests(elf, callers_map, xp)

    if args.write:
        OUT_TSV.parent.mkdir(parents=True, exist_ok=True)
        with OUT_TSV.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=TSV_FIELDS, delimiter="\t", lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        print(f"Wrote {len(rows)} verified rows to {OUT_TSV}")

    if args.check:
        require(OUT_TSV.exists(), f"missing {OUT_TSV}; run with --write first")
        with OUT_TSV.open(encoding="utf-8") as f:
            disk_rows = list(csv.DictReader(f, delimiter="\t"))
        require(disk_rows == rows, f"{OUT_TSV} is out of date with binary-verified rows")

    by_kind = Counter(r["kind"] for r in rows)
    by_cls = Counter(r["cls"] for r in rows)
    by_cert = Counter(r["inner_certainty"] for r in rows)
    by_grade = Counter(r["evidence_grade"] for r in rows)
    print(f"OK: 66/66 binary+cross-platform verified ({neg_ok} negative tests passed; sha256={elf.sha256[:16]})")
    print(f"  by kind:            {dict(by_kind)}")
    print(f"  by cls:             {dict(by_cls)}")
    print(f"  by inner_certainty: {dict(by_cert)}")
    print(f"  by evidence_grade:  {dict(by_grade)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
