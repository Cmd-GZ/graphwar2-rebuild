#!/usr/bin/env python3
"""Independent multi-platform binary verifier for Campaign v2 Task D1 + D2 (95 targets).

Audits all 95 frozen game-call-connected `unknown` FDEs in set `J` with `addr < 0x520000`:
  - D1: 45 addresses (`addr < 0x440000`)
  - D2: 50 addresses (`0x440000 <= addr < 0x520000`)

Zero circularity: never reads any triage ledger or `.agent-work/` path.
Zero `assert` statements: all verification checks survive `python -O`.

Usage:
    $PY re/tools/v2_task_d12_calls.py --write
    $PY re/tools/v2_task_d12_calls.py --check
    $PY -O re/tools/v2_task_d12_calls.py --check
"""
from __future__ import annotations

import argparse
import ast
import bisect
import collections
import hashlib
import re
import struct
import subprocess
import sys
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_64, UC_PROT_ALL, Uc
from unicorn import x86_const as x86c

import grid_sites

SCRIPT_DIR = Path(__file__).resolve().parent
RE_DIR = SCRIPT_DIR.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures/v2_task_d12_calls.tsv"

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
SPLIT_BOUNDARY = 0x440000

HEADER = [
    "addr", "partition", "fde_start", "fde_end", "fde_size",
    "cls", "sub", "attributed", "concrete_symbol", "inner_certainty",
    "owner_or_caller", "evidence_grade", "evidence_detail",
]
VALID_CLASSES = ("implemented", "real-missing", "na:std-mono", "na:gdext-glue", "na:other", "unknown")
VALID_ATTRIBUTED = (
    "independent-game-method", "recovered-method-closure", "generic-monomorphization",
    "gdext-glue", "macro-derive", "drop-glue", "vtable-shim", "third-party", "unknown",
)
VALID_CERTAINTY = ("unique", "closed-icf", "partial", "unknown", "n/a")
VALID_GRADES = ("逐位", "观测", "推断", "未知")

ASSIGNED_D1 = [
    0x3A0E20, 0x3BB690, 0x3BB790, 0x3C7590, 0x3CD180, 0x3CD5E0, 0x3E6430,
    0x3E6600, 0x3E6970, 0x3E69B0, 0x3E7010, 0x3EDEB0, 0x401160, 0x401260,
    0x401870, 0x402820, 0x402C20, 0x402DC0, 0x403550, 0x403BC0, 0x405A60,
    0x405BC0, 0x405DE0, 0x405EB0, 0x406300, 0x406520, 0x406840, 0x406B00,
    0x406BB0, 0x407100, 0x4071D0, 0x407350, 0x407400, 0x4076E0, 0x407790,
    0x4079B0, 0x41D2E0, 0x436E60, 0x43B070, 0x43BE20, 0x43C110, 0x43C800,
    0x43D380, 0x43D490, 0x43D530,
]
ASSIGNED_D2 = [
    0x45F0A0, 0x45F230, 0x45FCA0, 0x4604C0, 0x4605F0, 0x460D00, 0x460DE0,
    0x460E50, 0x460EC0, 0x460F30, 0x461050, 0x462550, 0x483420, 0x483550,
    0x4838A0, 0x4839E0, 0x484090, 0x4841D0, 0x484970, 0x485D20, 0x485E80,
    0x486000, 0x486150, 0x486610, 0x486740, 0x486AC0, 0x486CF0, 0x486E20,
    0x487060, 0x489D30, 0x48B790, 0x4971E0, 0x497270, 0x497410, 0x4B1B60,
    0x4B1C80, 0x4DA500, 0x4DB030, 0x4DB970, 0x4DB9C0, 0x4DE050, 0x4EB2C0,
    0x500FF0, 0x501520, 0x502B20, 0x5084A0, 0x508910, 0x509890, 0x509930,
    0x50AFB0,
]
ASSIGNED_ADDRS = ASSIGNED_D1 + ASSIGNED_D2


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise RuntimeError(msg)


def find_reference_dir() -> Path:
    direct = REPO_ROOT / ".reference"
    if direct.is_dir():
        return direct
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
        cand = (REPO_ROOT / common).resolve().parent / ".reference"
        if cand.is_dir():
            return cand
    except (OSError, subprocess.CalledProcessError):
        pass
    raise FileNotFoundError("cannot locate .reference directory")


class LinuxElf:
    """Self-contained ELF64 parser + FDE / reloc / Capstone analyzer."""

    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        check(hashlib.sha256(self.data).hexdigest() == LINUX_SO_SHA256, f"SHA-256 mismatch on {path}")

        e_phoff, e_shoff = struct.unpack_from("<QQ", self.data, 32)
        e_phent, e_phnum, e_shent, e_shnum, e_shstr = struct.unpack_from("<HHHHH", self.data, 54)
        self.segs: list[tuple[int, int, int, int]] = []
        for i in range(e_phnum):
            pt, _, poff, pva, _, pfsz, pmsz, _ = struct.unpack_from("<IIQQQQQQ", self.data, e_phoff + i * e_phent)
            if pt == 1:
                self.segs.append((pva, pva + pfsz, poff, pmsz))

        shstr_off = struct.unpack_from("<Q", self.data, e_shoff + e_shstr * e_shent + 24)[0]
        self.secs: dict[str, dict[str, int]] = {}
        for i in range(e_shnum):
            sname, stype, _, saddr, soff, ssz, slink, _, _, sentsz = struct.unpack_from(
                "<IIQQQQIIQQ", self.data, e_shoff + i * e_shent
            )
            end = self.data.index(0, shstr_off + sname)
            nm = self.data[shstr_off + sname: end].decode("ascii", "replace")
            self.secs[nm] = {"addr": saddr, "offset": soff, "size": ssz, "entsize": sentsz}

        self.rel: dict[int, int] = {}
        self.rel_by_target: dict[int, list[int]] = collections.defaultdict(list)
        rela = self.secs[".rela.dyn"]
        for off in range(rela["offset"], rela["offset"] + rela["size"], rela["entsize"]):
            r_off, r_info, r_add = struct.unpack_from("<QQq", self.data, off)
            if (r_info & 0xFFFFFFFF) == 8:
                self.rel[r_off] = r_add
                self.rel_by_target[r_add].append(r_off)
        for sl in self.rel_by_target.values():
            sl.sort()
        check(self.rel.get(0x9BAC98) == 0x3C2530, "positive control GOT 0x9bac98 -> 0x3c2530 failed")

        wf = subprocess.check_output(["readelf", "-wf", str(path)], text=True, stderr=subprocess.DEVNULL)
        self.fdes = sorted((int(m.group(1), 16), int(m.group(2), 16))
                           for m in re.finditer(r"pc=([0-9a-f]+)\.\.([0-9a-f]+)", wf))
        self.fde_lo = [lo for lo, _ in self.fdes]
        self.fde_map = {lo: hi for lo, hi in self.fdes}

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True
        self._scan_cache = None

    def rd(self, va: int, n: int) -> bytes:
        for lo, hi, off, _ in self.segs:
            if lo <= va and va + n <= hi:
                o = off + (va - lo)
                return self.data[o: o + n]
        raise KeyError(f"unmapped VA {va:#x}")

    def u64(self, va: int) -> int:
        return struct.unpack("<Q", self.rd(va, 8))[0]

    def fde_of(self, va: int) -> tuple[int, int]:
        i = bisect.bisect_right(self.fde_lo, va) - 1
        check(i >= 0, f"no FDE for {va:#x}")
        lo, hi = self.fdes[i]
        check(lo <= va < hi, f"{va:#x} outside FDE [{lo:#x}, {hi:#x})")
        return lo, hi

    def disasm_fde(self, va: int):
        lo, hi = self.fde_of(va)
        return list(self.md.disasm(self.rd(lo, hi - lo), lo))

    def rip_target(self, ins) -> int | None:
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                return ins.address + ins.size + op.mem.disp
        return None

    def callees_of(self, va: int) -> set[int]:
        lo, hi = self.fde_of(va)
        out: set[int] = set()
        for ins in self.disasm_fde(va):
            if ins.mnemonic in ("call", "jmp") and ins.operands:
                op = ins.operands[0]
                if op.type == X86_OP_IMM and not (lo <= op.imm < hi):
                    out.add(op.imm)
                elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    sl = ins.address + ins.size + op.mem.disp
                    if sl in self.rel:
                        out.add(self.rel[sl])
        return out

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
            if len(raw) == ln and all(0x20 <= b < 0x7F for b in raw):
                txt = raw.decode("ascii")
                if ".rs" in txt:
                    return txt, line, col
        except Exception:
            return None
        return None

    def fn_locations(self, va: int) -> list[tuple[str, int, int]]:
        found = set()
        for ins in self.disasm_fde(va):
            t = self.rip_target(ins)
            if t is not None:
                loc = self.location_at(t)
                if loc:
                    found.add(loc)
        return sorted(found)

    def caller_fns(self, va: int) -> list[int]:
        if self._scan_cache is None:
            tset = set(ASSIGNED_ADDRS)
            slot_to_t = {sl: t for t in tset for sl in self.rel_by_target.get(t, ())}
            hits: dict[int, set[int]] = collections.defaultdict(set)
            text = self.secs[".text"]
            t_bytes = self.data[text["offset"]: text["offset"] + text["size"]]
            md_lite = Cs(CS_ARCH_X86, CS_MODE_64)
            md_lite.skipdata = True
            for ad, sz, mn, op in md_lite.disasm_lite(t_bytes, text["addr"]):
                if mn in ("call", "jmp"):
                    if op.startswith("0x"):
                        dst = int(op, 16)
                        if dst in tset:
                            hits[dst].add(self.fde_of(ad)[0])
                    elif "rip" in op:
                        s = op[op.index("rip") + 3:].split("]")[0].replace(" ", "")
                        if s:
                            try:
                                disp = int(s, 16) if s[0] == "+" else -int(s[1:], 16)
                                sl = ad + sz + disp
                                if sl in slot_to_t:
                                    hits[slot_to_t[sl]].add(self.fde_of(ad)[0])
                            except ValueError:
                                pass
            self._scan_cache = {k: sorted(v) for k, v in hits.items()}
        return self._scan_cache.get(va, [])

    def decode_class_id_name(self, va: int) -> str:
        insns = self.disasm_fde(va)
        ro_lo = self.secs[".rodata"]["addr"]
        ro_hi = ro_lo + self.secs[".rodata"]["size"]
        init_fn = None
        skip_got = {0x8BC210, 0x8A3BF0, 0x528070, 0x895040, 0x8B9AC0, 0x896310, 0x8BC360, 0x8B5810}
        for ins in insns:
            if ins.mnemonic == "call" and ins.operands and ins.operands[0].type == X86_OP_MEM and ins.operands[0].mem.base == X86_REG_RIP:
                tgt = self.rel.get(ins.address + ins.size + ins.operands[0].mem.disp)
                if tgt and tgt not in skip_got:
                    for gi in self.md.disasm(self.rd(tgt, 48), tgt):
                        if gi.mnemonic == "call" and gi.operands and gi.operands[0].type == X86_OP_IMM:
                            cold = gi.operands[0].imm
                            for ci in self.md.disasm(self.rd(cold, 64), cold):
                                if ci.mnemonic == "lea" and ci.operands[1].type == X86_OP_MEM and ci.operands[1].mem.base == X86_REG_RIP:
                                    vt = ci.address + ci.size + ci.operands[1].mem.disp
                                    if vt + 0x18 in self.rel:
                                        init_fn = self.rel[vt + 0x18]
                                        break
                            if init_fn:
                                break
                    if init_fn:
                        break
        if init_fn is None:
            for ins in insns:
                if ins.mnemonic == "call" and ins.operands and ins.operands[0].type == X86_OP_IMM:
                    cold = ins.operands[0].imm
                    if 0x4FF000 <= cold < 0x501000:
                        for ci in self.md.disasm(self.rd(cold, 64), cold):
                            if ci.mnemonic == "lea" and ci.operands[1].type == X86_OP_MEM and ci.operands[1].mem.base == X86_REG_RIP:
                                st = ci.address + ci.size + ci.operands[1].mem.disp
                                if st + 0x18 in self.rel and self.rel[st + 0x18] >= 0x4FF000:
                                    init_fn = self.rel[st + 0x18]
                                    break
                        if init_fn:
                            break
        check(init_fn is not None, f"{va:#x}: failed to resolve ClassId initializer fn")
        s_ptr = s_len = None
        for fi in self.md.disasm(self.rd(init_fn, 64), init_fn):
            if fi.mnemonic == "lea" and fi.operands[1].type == X86_OP_MEM and fi.operands[1].mem.base == X86_REG_RIP:
                ref = fi.address + fi.size + fi.operands[1].mem.disp
                if ro_lo <= ref < ro_hi:
                    s_ptr = ref
            elif fi.mnemonic == "mov" and fi.operands[1].type == X86_OP_IMM and fi.op_str.startswith(("esi,", "edx,", "rdi,", "rdx,")):
                if 1 <= fi.operands[1].imm <= 64 and s_len is None:
                    s_len = fi.operands[1].imm
            if s_ptr and s_len:
                break
        check(s_ptr is not None and s_len is not None, f"{va:#x}: ClassId literal missing in {init_fn:#x}")
        return self.rd(s_ptr, s_len).decode("ascii")


class MiniEmu:
    """Minimal Unicorn x86-64 harness for live bit-exact (`逐位`) proofs."""

    STACK_BASE, STACK_SIZE = 0x7FFF_0000, 0x20000
    HEAP_BASE, HEAP_SIZE = 0x6000_0000, 0x40000
    RET_SENTINEL = 0x5FFF_0000

    def __init__(self, elf: LinuxElf, *, dispatch_all=True):
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        # Map adjacent pages together to avoid thousands of memory regions.
        # Keep unmapped holes and the original section write order.
        ranges = []
        for lo, _, _, msz in sorted(elf.segs):
            start, end = lo & ~0xFFF, (lo + msz + 0xFFF) & ~0xFFF
            if end <= start:
                continue
            if ranges and start <= ranges[-1][1]:
                ranges[-1] = ranges[-1][0], max(ranges[-1][1], end)
            else:
                ranges.append((start, end))
        for start, end in ranges:
            self.uc.mem_map(start, end - start, UC_PROT_ALL)
        for lo, hi_f, off, _ in elf.segs:
            if hi_f > lo:
                self.uc.mem_write(lo, elf.data[off: off + (hi_f - lo)])
        for sl, tgt in elf.rel.items():
            self.uc.mem_write(sl, struct.pack("<Q", tgt))
        self.uc.mem_map(self.STACK_BASE, self.STACK_SIZE, UC_PROT_ALL)
        self.uc.mem_map(self.HEAP_BASE, self.HEAP_SIZE, UC_PROT_ALL)
        self.uc.mem_map(self.RET_SENTINEL, 0x1000, UC_PROT_ALL)
        self.uc.mem_write(self.RET_SENTINEL, b"\xf4" * 16)
        self.heap_ptr = self.HEAP_BASE + 0x1000
        self.hooks: dict[int, object] = {}
        if dispatch_all:
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch)

    def _dispatch(self, uc, addr, _sz, _ud):
        fn = self.hooks.get(addr)
        if fn is not None:
            ret = fn(uc)
            if ret is not None:
                uc.reg_write(x86c.UC_X86_REG_RAX, ret & 0xFFFFFFFFFFFFFFFF)
            rsp = uc.reg_read(x86c.UC_X86_REG_RSP)
            ret_pc = struct.unpack("<Q", bytes(uc.mem_read(rsp, 8)))[0]
            uc.reg_write(x86c.UC_X86_REG_RSP, rsp + 8)
            uc.reg_write(x86c.UC_X86_REG_RIP, ret_pc)

    def alloc(self, n: int, align: int = 16) -> int:
        self.heap_ptr = (self.heap_ptr + align - 1) & ~(align - 1)
        p = self.heap_ptr
        self.heap_ptr += max(n, align)
        self.uc.mem_write(p, b"\x00" * n)
        return p

    def call(self, va: int, args=()) -> tuple[int, int]:
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
        self.uc.mem_write(sp, struct.pack("<Q", self.RET_SENTINEL))
        self.uc.reg_write(x86c.UC_X86_REG_RSP, sp)
        regs = (x86c.UC_X86_REG_RDI, x86c.UC_X86_REG_RSI, x86c.UC_X86_REG_RDX,
                x86c.UC_X86_REG_RCX, x86c.UC_X86_REG_R8, x86c.UC_X86_REG_R9)
        for r, v in zip(regs, args):
            self.uc.reg_write(r, v & 0xFFFFFFFFFFFFFFFF)
        self.uc.emu_start(va, self.RET_SENTINEL, count=100_000)
        rip = self.uc.reg_read(x86c.UC_X86_REG_RIP)
        check(rip == self.RET_SENTINEL, f"Unicorn {va:#x} stopped at {rip:#x}")
        return self.uc.reg_read(x86c.UC_X86_REG_RAX), self.uc.reg_read(x86c.UC_X86_REG_RDX)


def run_unicorn_proofs(elf: LinuxElf) -> dict[int, str]:
    """Execute 8 self-contained D1/D2 functions in Unicorn for `逐位` evidence."""
    emu = MiniEmu(elf)
    proofs: dict[int, str] = {}
    dealloc_log: list[tuple[int, int, int]] = []
    wake_log: list[int] = []

    emu.hooks[0x528070] = lambda uc: (dealloc_log.append((
        uc.reg_read(x86c.UC_X86_REG_RDI), uc.reg_read(x86c.UC_X86_REG_RSI), uc.reg_read(x86c.UC_X86_REG_RDX)
    )), 0)[1]
    emu.hooks[0x8F5DB0] = lambda uc: (wake_log.append(uc.reg_read(x86c.UC_X86_REG_RDI)), 0)[1]
    emu.hooks[0x907300] = lambda _uc: 0

    # 1. 0x3bb690: core::str::pattern::simd_contains::{closure#2}
    hay = emu.alloc(64)
    emu.uc.mem_write(hay, b"___alpha_beta_gamma_1234567890")
    ndl_l, env_l = emu.alloc(32), emu.alloc(32)
    emu.uc.mem_write(ndl_l, b"lpha_beta")
    emu.uc.mem_write(env_l, struct.pack("<QQQQ", hay, 0, ndl_l, 9))
    hl, _ = emu.call(0x3BB690, (env_l, 0, 1 << 3, 0))
    ml, _ = emu.call(0x3BB690, (env_l, 0, 1 << 5, 0))
    el, _ = emu.call(0x3BB690, (env_l, 0, 1 << 3, 1))
    check((hl & 1) == 1 and (ml & 1) == 0 and (el & 1) == 0, "0x3bb690 long needle failed")
    ndl_s, env_s = emu.alloc(16), emu.alloc(32)
    emu.uc.mem_write(ndl_s, b"lp")
    emu.uc.mem_write(env_s, struct.pack("<QQQQ", hay, 0, ndl_s, 2))
    hs, _ = emu.call(0x3BB690, (env_s, 0, 1 << 3, 0))
    ms, _ = emu.call(0x3BB690, (env_s, 0, 1 << 4, 0))
    check((hs & 1) == 1 and (ms & 1) == 0, "0x3bb690 short needle failed")
    proofs[0x3BB690] = "Unicorn: 9B tail match=1/miss=0/flag=1->0; 2B tail match=1/miss=0"

    # 2. 0x3c7590, 0x43be20, 0x43c110: MutexGuard / PoisonError drops
    panic_cnt, mtx = emu.alloc(16), emu.alloc(16)
    emu.uc.mem_write(0x9BA9C0, struct.pack("<Q", panic_cnt))
    wake_log.clear()
    emu.uc.mem_write(mtx, struct.pack("<II", 1, 0))
    emu.call(0x3C7590, (mtx, 0))
    check(struct.unpack("<I", bytes(emu.uc.mem_read(mtx, 4)))[0] == 0 and not wake_log, "0x3c7590 uncontended")
    emu.uc.mem_write(mtx, struct.pack("<II", 2, 0))
    emu.call(0x3C7590, (mtx, 0))
    check(struct.unpack("<I", bytes(emu.uc.mem_read(mtx, 4)))[0] == 0 and wake_log == [mtx], "0x3c7590 contended")
    proofs[0x3C7590] = "Unicorn: state 1->0 (0 wakes), state 2->0 (futex_wake@0x8f5db0)"
    for va in (0x43BE20, 0x43C110):
        guard = emu.alloc(16)
        emu.uc.mem_write(guard, struct.pack("<QQ", mtx, 0))
        wake_log.clear()
        emu.uc.mem_write(mtx, struct.pack("<II", 1, 0))
        emu.call(va, (guard,))
        check(struct.unpack("<I", bytes(emu.uc.mem_read(mtx, 4)))[0] == 0 and not wake_log, f"{va:#x} uncontended")
        emu.uc.mem_write(mtx, struct.pack("<II", 2, 0))
        emu.call(va, (guard,))
        check(struct.unpack("<I", bytes(emu.uc.mem_read(mtx, 4)))[0] == 0 and wake_log == [mtx], f"{va:#x} contended")
        proofs[va] = "Unicorn: derefs [rdi]->Mutex, state 1->0 (0 wakes), state 2->0 (futex_wake@0x8f5db0)"

    # 3. 0x3e6970 (VersionInfoEvent: 2 Strings) & 0x4db970 (ReplayEntryInfo: 3 Strings)
    p1, p2, p3 = 0x6001_1000, 0x6001_2000, 0x6001_3000
    vi = emu.alloc(48)
    emu.uc.mem_write(vi, struct.pack("<QQQQQQ", 16, p1, 3, 24, p2, 5))
    dealloc_log.clear()
    emu.call(0x3E6970, (vi,))
    check(dealloc_log == [(p1, 16, 1), (p2, 24, 1)], f"0x3e6970 dealloc: {dealloc_log}")
    proofs[0x3E6970] = "Unicorn: deallocs 2 Strings (cap=16/24, align=1)"
    rei = emu.alloc(96)
    emu.uc.mem_write(rei, struct.pack("<QQQQQQQQQ", 12, p1, 10, 20, p2, 19, 32, p3, 8))
    dealloc_log.clear()
    emu.call(0x4DB970, (rei,))
    check(dealloc_log == [(p1, 12, 1), (p2, 20, 1), (p3, 32, 1)], f"0x4db970 dealloc: {dealloc_log}")
    proofs[0x4DB970] = "Unicorn: deallocs 3 Strings (cap=12/20/32, align=1)"

    # 4. 0x486e20: RawTable<(u32, ())>::remove_entry
    buf = emu.alloc(128, align=16)
    ctrl = buf + 64
    emu.uc.mem_write(ctrl, b"\xff" * 32)
    hval = 0x2A00_0000_0000_0003
    emu.uc.mem_write(ctrl + 3, bytes([(hval >> 57) & 0x7F]))
    emu.uc.mem_write(ctrl - 16, struct.pack("<I", 0xCAFEBABE))
    tbl, kh, km = emu.alloc(32), emu.alloc(8), emu.alloc(8)
    emu.uc.mem_write(tbl, struct.pack("<QQQQ", ctrl, 15, 13, 1))
    emu.uc.mem_write(kh, struct.pack("<I", 0xCAFEBABE))
    emu.uc.mem_write(km, struct.pack("<I", 0x12345678))
    m_rax, _ = emu.call(0x486E20, (tbl, hval, km))
    h_rax, h_rdx = emu.call(0x486E20, (tbl, hval, kh))
    rem = struct.unpack("<Q", bytes(emu.uc.mem_read(tbl + 0x18, 8)))[0]
    check((m_rax & 0xFFFFFFFF) == 0 and (h_rax & 0xFFFFFFFF) == 1 and (h_rdx & 0xFFFFFFFF) == 0xCAFEBABE and rem == 0,
          "0x486e20 remove_entry mismatch")
    proofs[0x486E20] = "Unicorn: miss->0; hit(0xcafebabe)->(1,0xcafebabe), items 1->0, ctrl->0xff"

    # 5. 0x4eb2c0: EffectDrawer::clear_state (REAL STANDALONE GAME METHOD!)
    tls = emu.alloc(32)
    emu.uc.mem_write(tls, struct.pack("<QQB", 0x1111_2222_3333_4444, 0x5555_6666_7777_8888, 1))
    emu.hooks[0x94ECD0] = lambda _uc: tls
    ed_buf = emu.alloc(512, align=16)
    ed_ctrl = ed_buf + 256
    emu.uc.mem_write(ed_ctrl, b"\xff" * 20)
    emu.uc.mem_write(ed_ctrl + 1, b"\x05")
    p_vec = 0x6002_0000
    emu.uc.mem_write(ed_ctrl - 0x40 - 0x38, struct.pack("<QQ", 4, p_vec))
    drawer = emu.alloc(128)
    emu.uc.mem_write(drawer + 0x30, struct.pack("<QQQQQQ", ed_ctrl, 3, 2, 1, 0xAAAA, 0xBBBB))
    dealloc_log.clear()
    emu.call(0x4EB2C0, (drawer,))
    nc, nm, nl, ni, k0, k1 = struct.unpack("<QQQQQQ", bytes(emu.uc.mem_read(drawer + 0x30, 48)))
    tls_after = struct.unpack("<Q", bytes(emu.uc.mem_read(tls, 8)))[0]
    check(dealloc_log == [(p_vec, 4 * 0x30, 8), (ed_buf, 3 * 0x40 + 3 + 0x51, 0x10)], f"0x4eb2c0 dealloc: {dealloc_log}")
    check((nc, nm, nl, ni) == (0x19C030, 0, 0, 0), f"0x4eb2c0 reset: {(nc, nm, nl, ni)}")
    check((k0, k1, tls_after) == (0x1111_2222_3333_4444, 0x5555_6666_7777_8888, 0x1111_2222_3333_4445),
          "0x4eb2c0 RandomState keys mismatch")
    proofs[0x4EB2C0] = (
        "Unicorn: frees Vec<EffectParticle>(4*0x30B,align=8)+RawTable(0x114B,align=16), "
        "resets +0x30 to empty(0x19c030,0,0,0), installs fresh TLS RandomState keys at +0x50/+0x58"
    )
    return proofs


def verify_win_old_clear_state(ref: Path) -> str:
    """Verify Windows early2026 `EffectDrawer::clear_state` @ 0x1800ff9d0 matches Linux 0x4eb2c0."""
    data = (ref / "windows/graphwarrust-early2026.dll").read_bytes()
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    n_sec = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_sz = struct.unpack_from("<H", data, pe_off + 20)[0]
    rva = 0x1800FF9D0 - struct.unpack_from("<Q", data, pe_off + 48)[0]
    off = None
    for i in range(n_sec):
        vsz, va, rsz, ro = struct.unpack_from("<IIII", data, pe_off + 24 + opt_sz + i * 40 + 8)
        if va <= rva < va + max(vsz, rsz):
            off = ro + (rva - va)
            break
    check(off is not None, "win_old 0x1800ff9d0 unmapped")
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    joined = "\n".join(f"{i.mnemonic} {i.op_str}" for i in md.disasm(data[off: off + 420], 0x1800FF9D0))
    for needle in ("shl eax, 6", "add r13, -0x400", "shl rax, 4", "add rdi, 0x51", "add rbx, -0x40"):
        check(needle in joined, f"win_old 0x1800ff9d0 missing {needle!r}")
    return "win_old 0x1800ff9d0 (EffectDrawer::clear_state) matches Linux 0x4eb2c0 (stride=0x40,vec=0x30,layout+0x51)"


def load_macos_syms(ref: Path) -> dict[str, list[int]]:
    if str(SCRIPT_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPT_DIR))
    import audit194_g6_libs as g6

    mac = g6.Mac(ref / "macos/libgraphwarrust-x86_64.dylib")
    # The two specializations have the same size. Bind names to actual calls,
    # not the order of the Mach-O symbols relative to the Linux addresses.
    for method, caller, pc, target in (
        ("calculate_functions", 0xB3AB0, 0xB516F, 0x8C070),
        ("calculate_functions_old", 0xB5610, 0xB6A31, 0x8C1A0),
        ("calculate_functions_old", 0xB5610, 0xB6F15, 0xE8C20),
    ):
        owner = f"<graphwarrust::graphwar_function_evolutionator::GraphwarFunctionEvolutionator>::{method}"
        check(mac.demangle(caller) == owner, f"macOS owner at {caller:#x}")
        end = mac.addrs[bisect.bisect_right(mac.addrs, caller)]
        check(any(i.address == pc and i.mnemonic == "call" and i.op_str == hex(target)
                  for i in mac.insns(caller, end - caller)), f"macOS call at {pc:#x}")
        if target != 0xE8C20:
            check(owner + "::" in mac.demangle(target), f"macOS comparator at {target:#x}")
        else:
            check(mac.demangle(target) == OTHER_SPECS[0x3CD180]["sym"], "macOS IntoIter drop")
    for target, (mac_target, callers) in RNG_BINDINGS.items():
        check(mac.demangle_all(mac_target) == [OTHER_SPECS[target]["sym"]], f"macOS RNG at {mac_target:#x}")
        for method, _, _, caller, pcs in callers:
            owner = f"<graphwarrust::math_function::FunctionRandomizer>::{method}"
            check(mac.demangle_all(caller) == [owner], f"macOS RNG caller at {caller:#x}")
            end = mac.addrs[bisect.bisect_right(mac.addrs, caller)]
            check(direct_calls(mac.insns(caller, end - caller), mac_target) == pcs,
                  f"macOS {method} calls to {mac_target:#x}")
    for kind, address in (("Sender", 0xC3420), ("Receiver", 0xC4F60)):
        aliases = {f"<{MPMC}{kind}<{ty}> as {DRP}>::drop" for ty in (RXTX, STR)}
        check(set(mac.demangle_all(address)) == aliases, f"macOS {kind} aliases at {address:#x}")
    check(set(mac.demangle_all(0x594C70)) == {grid_sites.grow(t) for t in grid_sites.GROW_TYPES},
          "macOS coincident grid specializations")
    needles = (
        "connect_flags", "simd_contains", "map_or_else", "MutexGuard", "IntoIter",
        "GzDecoder", "GzEncoder", "gz_encoder", "VersionInfoEvent", "replace",
        "Variant", "Array", "mpmc", "check_rtti", "RawGd", "clap_builder",
        "spawn_unchecked", "GraphwarEvent", "drop_slow", "reqwest", "tiny_http",
        "JoinHandle", "driftsort_main", "RawVec", "try_allocate_in", "ReseedingCore",
        "RawTable", "openh264", "save_load", "FunctionDrawer", "ReplayEntryInfo",
        "Mp4Muxer", "ThreadRng", "4rand6random", "default_read_exact", "VecDeque",
    )
    mac_by_name: dict[str, list[int]] = collections.defaultdict(list)
    for addr, raw in mac.syms.items():
        if any(k in raw for k in needles) or ("Error" in raw and "io" in raw):
            mac_by_name[mac.demangle(addr)].append(addr)
    return mac_by_name


# Prefix and tag aliases to keep verifier < 75 KB while preserving full canonical Rust names.
SM, GD_, OT = "na:std-mono", "na:gdext-glue", "na:other"
GM, DG, TP, GG = "generic-monomorphization", "drop-glue", "third-party", "gdext-glue"
UQ, ICF, OB, BE = "unique", "closed-icf", "观测", "逐位"
GW, GD, GDC = "graphwarrust::", "godot_core::", "godot_core::gen::classes::"
RT, HBM, RS = "hashbrown::raw::RawTable", "hashbrown::map::", "std::hash::random::RandomState"
STR, VEC, BOX = "alloc::string::String", "alloc::vec::Vec", "alloc::boxed::Box"
OPT, RES, DRP = "core::option::Option", "core::result::Result", "core::ops::drop::Drop"
DIP, MPMC, POIS = "core::ptr::drop_in_place::", "std::sync::mpmc::", "std::sync::poison::"
DYN_EVT = f"dyn for<'a> core::ops::function::FnMut<(&'a {GW}graphwar_event::GraphwarEvent,), Output = ()>"
DYN_GSM = f"dyn for<'a> core::ops::function::FnMut<(&'a mut {GW}graphwar_game_state_manager::GraphwarGameStateManager,), Output = ()>"
FN_RES = f"{GW}graphwar_function_evolutionator::FunctionResult"
FN_DATA = f"{GW}function_drawer::FunctionData"
FN_STATE = f"{GW}graphwar_function_manager::FunctionState"
POS_DEF = f"{GW}graphwar_plane_pos_manager::PosDef"
TURN_H = f"{GW}graphwar_turn_manager::TurnHolder"
GW_EVT = f"{GW}graphwar_event::GraphwarEvent"
RXTX = f"{GW}graphwar_game_server::RxTxData"
SOCK = "core::net::socket_addr::SocketAddr"

CHECK_RTTI_SPECS: dict[int, tuple[str, str, str, str]] = {
    0x405A60: ("SceneTree", f"{GDC}scene_tree::re_export::SceneTree", "0x3a2e10,0x3aafa0..0x3ab590,0x4fd1b0 (+7 non-G)", "macOS 0x686c0"),
    0x405BC0: ("Sprite2D", f"{GDC}sprite_2d::re_export::Sprite2D", "0x3ee190,0x4b4b60,0x4b9530..0x4bb6b0 (+5 non-G)", "macOS 0x69fc0"),
    0x405DE0: ("GraphwarRootNode", f"{GW}graphwar_root_node::GraphwarRootNode", "0x4f90b0 (+2 non-G)", "macOS 0x67e90"),
    0x405EB0: ("Window", f"{GDC}window::re_export::Window", "0x3a2e10,0x4fd1b0 (+2 non-G)", "macOS 0x69a20"),
    0x406300: ("DisplayServer", f"{GDC}display_server::re_export::DisplayServer", "0x4d8100 (GraphwarLongPressAnimation)", "Android 0x382240"),
    0x406520: ("EffectDrawer", f"{GW}effect_drawer::EffectDrawer", "0x4b7380,0x4bddb0,0x4e2a30,0x4e2d50 (+4 non-G)", "macOS 0x67d90"),
    0x406840: ("LineEdit", f"{GDC}line_edit::re_export::LineEdit", "20 G fns (deg=67, 76 total sites across 26 fns)", "macOS 0x69e80"),
    0x406B00: ("VBoxContainer", f"{GDC}v_box_container::re_export::VBoxContainer", "0x4c6f40,0x4d3180,0x4f57d0..0x4f90b0 (+5 non-G)", "Android 0x382240"),
    0x406BB0: ("TextEdit", f"{GDC}text_edit::re_export::TextEdit", "0x3b0830 (GraphwarRootNode::process_button_pressed)", "macOS 0x6a060"),
    0x407100: ("GraphwarSetupControl", f"{GW}graphwar_setup_control::GraphwarSetupControl", "0x4cf670,0x4d1f10,0x4d2600,0x4d2f70 (+2 non-G)", "Android 0x382240"),
    0x4071D0: ("GraphwarButton", f"{GW}graphwar_button::GraphwarButton", "10 G fns (deg=38, 44 total sites across 15 fns)", "Android 0x382240"),
    0x407350: ("InputEventKey", f"{GDC}input_event_key::re_export::InputEventKey", "0x4fedc0 (GraphwarFunctionInput::gui_input, 5 sites)", "Android 0x382240"),
    0x407400: ("GraphwarFunctionInput", f"{GW}graphwar_function_input::GraphwarFunctionInput", "0x3a2e10 (+1 non-G)", "macOS 0x68550"),
    0x4076E0: ("FileAccess", f"{GDC}file_access::re_export::FileAccess", "9 G fns (deg=22: recorder/reader/config/campaign/video)", "macOS 0x688a0"),
    0x407790: ("AudioStreamGeneratorPlayback", f"{GDC}audio_stream_generator_playback::re_export::AudioStreamGeneratorPlayback", "0x4bfe10 (GraphwarAudioControl, 2 sites)", "Android 0x382240"),
    0x4079B0: ("RichTextLabel", f"{GDC}rich_text_label::re_export::RichTextLabel", "11 G fns (deg=63, 69 total sites across 15 fns)", "macOS 0x68f80"),
}

RAWVEC_GROW_SPECS: dict[int, tuple[int, int, str, str, list[int], str]] = {
    grid_sites.GROW: (4, 8, "T in {" + ", ".join(grid_sites.GROW_TYPES) + "}",
                      "0x467530 (GraphwarPathCalculator, 6 sites)", [grid_sites.CALCULATE],
                      "Linux 0x9bbde0 (2) + 0x9bbe58 (4), macOS 0x594c70 aliases both types, slot-to-type map inferred"),
    0x460DE0: (8, 0x38, f"(u32, ({OPT}<{STR}>, {STR}))", "0x4d2600 (GraphwarSetupControl)", [0x4D2600], "macOS 0x5950d0"),
    0x460E50: (4, 0x10, f"{GW}obstacle_drawer::ObstacleUpdateData", "0x4b7380,0x4bddb0,0x4bded0,0x4be3e0 (+1 non-G)", [0x4B7380, 0x4BDDB0, 0x4BDED0, 0x4BE3E0], "macOS 0x594ea0"),
    0x460EC0: (8, 0x50, f"{GW}graphwar_game_recorder::EventInfo", "0x3d4fa0,0x3d7950 (recorder/replay_reader)", [0x3D4FA0, 0x3D7950], "macOS 0x594f80"),
    0x460F30: (1, 3, f"{GW}graphwar_color_manager::GraphwarColor", "0x465070 (GraphwarColorManager::init_team_colors, 12 sites)", [0x465070], "macOS 0x594f10"),
}


def _sp(cls, sub, attr, cert, grade, sym, owner, note, *, mac=None, **kw):
    d = {"cls": cls, "sub": sub, "attr": attr, "cert": cert, "grade": grade,
         "sym": sym, "owner": owner, "note": note}
    if mac is True:
        d["mac"] = sym
    elif mac == "dg":
        d["mac"] = sym.replace(DIP, "core::ptr::drop_glue::")
    elif isinstance(mac, str):
        d["mac"] = mac
    d.update(kw)
    return d


def _rt_rm(k, v, owner, caller, imm, mn, note, grade=OB):
    sym = f"<{RT}<({k}, {v})>>::remove_entry::<{HBM}equivalent_key<{k}, {k}, {v}>::{{closure#0}}>"
    return _sp(SM, "spec-hash", GM, UQ, grade, sym, owner, note, mac=True, cal=[], clr=[caller], imm=imm, mn=mn)


OTHER_SPECS: dict[int, dict] = {
0x3A0E20: _sp(GD_, "godot-core", GG, UQ, OB,
    f"<{GDC}object::re_export::Object>::connect_flags::<&str>",
    "0x3a2e10 (GraphwarRootNode::ready, 4 sites)",
    "StringName(0x8b3390)+Object::raw_connect(0x88f440,flags=1)+cleanup(0x8b42c0); sole caller 0x3a2e10",
    mac=True, cal=[0x8B3390, 0x88F440, 0x8CF3E0, 0x8B42C0], clr=[0x3A2E10]),
0x3BB690: _sp(SM, "spec-str", GM, UQ, BE,
    "core::str::pattern::simd_contains::{closure#2}",
    "0x3b0830 (GraphwarRootNode::process_button_pressed, 6 sites)",
    "0-callee SIMD bitmask tail verifier (>=4B dword + <4B byte checks); sole caller 0x3b0830; Android 0x80a0d4",
    mac=True, cal=[], clr=[0x3B0830], mn=["tzcnt", "rol"]),
0x3BB790: _sp(SM, "spec-fmt", GM, UQ, OB,
    f"<{OPT}<&str>>::map_or_else::<{STR}, alloc::fmt::format::{{closure#0}}, <str as alloc::borrow::ToOwned>::to_owned>",
    "0x3b0830 (GraphwarRootNode::process_button_pressed, 3 sites)",
    "Some(s)->__rust_alloc(0x528060)+memcpy; None->tail-jump alloc::fmt::format_inner(0x91ded0, alloc/src/fmt.rs:655)",
    mac=True, cal=[0x528060, 0x91DED0, 0x91DD8C], clr=[0x3B0830]),
0x3C7590: _sp(SM, "spec-drop", GM, ICF, BE,
    f"<{POIS}mutex::MutexGuard<'_, T> as {DRP}>::drop",
    "0x3c2bc0 (GraphwarShotCalculator, 3 sites), 0x3c7cb0 (regex_automata::util::pool)",
    "takes unpacked (rdi=&Mutex, sil=panicking); xchg unlock -> futex_wake(0x8f5db0) or poison(0x907300); closed-ICF",
    cal=[0x8F5DB0, 0x907300], clr=[0x3C2BC0, 0x3C7CB0], mn=["xchg"]),
0x3CD180: _sp(SM, "spec-drop", GM, UQ, OB,
    f"<alloc::vec::into_iter::IntoIter<{FN_RES}> as {DRP}>::drop",
    "0x51d080 (GraphwarFunctionEvolutionator::calculate_functions_old)",
    "drops 0x30B FunctionResult elements (inner 16B Vec<FunctionToken>, shl 4) then deallocs cap*0x30B outer buffer",
    mac=True, cal=[0x528070], clr=[0x51D080], imm=[0x30]),
0x3CD5E0: _sp(SM, "spec-drop", GM, UQ, OB,
    f"<alloc::vec::into_iter::IntoIter<{GW_EVT}> as {DRP}>::drop",
    "0x4588d0 (GraphwarServerBrokerHandler::process, 2 sites)",
    "drops 0x48B GraphwarEvent elements via 0x3c9950 then deallocs cap*0x48B buffer",
    mac=True, cal=[0x3C9950, 0x528070], clr=[0x4588D0], imm=[0x48]),
0x3E6430: _sp(SM, "spec-drop", DG, UQ, OB,
    f"{DIP}<std::io::error::Error>",
    "6 G fns (deg=13, 26 sites across 14 fns; vtable slot 0x954c80)",
    "io::Error tagged repr (low2==1 -> Custom 0x18B box, invokes dyn Error vtable drop + deallocs payload & 0x18B box)",
    mac="core::ptr::drop_glue::<core::io::error::Error>",
    cal=[0x528070, 0x94B340], clr=[0x3D5740, 0x3D7950, 0x3D89E0, 0x3DEE00, 0x3E5A80, 0x437CE0], sl=[0x954C80], imm=[0x18]),
0x3E6600: _sp(OT, TP, DG, UQ, OB,
    f"{DIP}<flate2::gz::read::GzDecoder<&[u8]>>",
    "0x3d7950 (GraphwarReplayReader::load_game, 3 sites; +2 non-G)",
    "4-way jump table 0x1bf124 on GzState; drops gzip header fields (niche 1<<63) or tail-jumps 0x3e6430 (io::Error drop)",
    mac="dg", cal=[0x528070, 0x3E6430], clr=[0x3D7950]),
0x3E6970: _sp(OT, DG, DG, UQ, BE,
    f"{DIP}<{GW}graphwar_event::VersionInfoEvent>",
    "0x3dee00 (GraphwarGameClient::process, 2 unwind sites for [rsp+0xe0])",
    "drops 2 Strings (+0x00/+0x18); sole caller 0x3dee00 checks [rsp+0xe0] against '2.0' (0x2e32/0x30) at 0x3df8c7..0x3df8e7",
    cal=[0x528070], clr=[0x3DEE00]),
0x3E69B0: _sp(OT, TP, DG, UQ, OB,
    f"{DIP}<flate2::gz::write::GzEncoder<{VEC}<u8>>>",
    "0x3d5740 (GraphwarGameRecorder::save_game, 2 sites)",
    "calls flate2 try_finish(0x50b9a0, flate2/src/zio.rs:190) -> zio::Writer drop(0x3e6cd0) -> deallocs header Vec<u8>; Android 0x3eafb0",
    mac="dg", cal=[0x50B9A0, 0x3E6CD0, 0x528070], clr=[0x3D5740]),
0x3E7010: _sp(SM, "spec-str", GM, UQ, OB,
    "alloc::str::<impl str>::replace::<&str>",
    "0x3d9590 (GraphwarPlayScreenControl::append_function_entry, 7 sites)",
    "TwoWay/StrSearcher(0x924790) + next_match(0x3d0c80) loop copying slices + 7B replacement; Android 0x3ed304",
    mac="<str>::replace::<&str>", cal=[0x924790, 0x3D0C80, 0x461100, 0x528060], clr=[0x3D9590]),
0x3EDEB0: _sp(GD_, "godot-core", GG, UQ, OB,
    f"<{GD}builtin::variant::Variant>::from::<{GD}builtin::strings::gstring::GString>",
    "0x3a5760 (GraphwarRootNode::process, 6 sites)",
    "calls variant_from_string(0x89b770 -> iface[+0x1208]) then destroys owned GString via iface[+0x11e0]",
    mac=True, cal=[0x89B770, 0x8CF4B0], clr=[0x3A5760]),
0x401160: _sp(GD_, "godot-core", GG, UQ, OB,
    f"{DIP}<{GD}builtin::collections::array::Array<{GD}obj::gd::Gd<{GDC}node::re_export::Node>>>",
    "0x3f00b0 (FunctionButtonManager::find_buttons)",
    "checks Godot binding(0x8cf3e0) and tail-jumps array_destroy at iface[+0xc10] on rdi+0x10; sole caller 0x3f00b0",
    mac="dg", cal=[0x8CF3E0, 0x8CF4B0], clr=[0x3F00B0], imm=[0xC10]),
0x401260: _sp(SM, "spec-drop", GM, UQ, OB,
    f"{DIP}<{MPMC}counter::Counter<{MPMC}list::Channel<{RES}<u16, {STR}>>>>",
    "0x44f990 (GraphwarGameServer::start), 0x402dc0, 0x403bc0",
    "mpmc list::Channel block=0x3e8 (31*32B+8), drops Err(String) via neg/jo/jae niche test, tail-jumps Waker drop(0x401cc0)",
    mac="dg", cal=[0x528070, 0x401CC0], clr=[0x44F990, 0x402DC0, 0x403BC0], imm=[0x3E8]),
0x401870: _sp(SM, "spec-drop", GM, UQ, OB,
    f"{DIP}<{MPMC}counter::Counter<{MPMC}list::Channel<{VEC}<{FN_RES}>>>>",
    "0x479520 (GraphwarComputerPlayerManager), 0x402c20 (+1 non-G)",
    "mpmc list::Channel block=0x3e8 (31*32B+8), drops Vec<FunctionResult>(0x30B elem -> 16B Vec) + tail-jumps Waker drop(0x401cc0)",
    mac="dg", cal=[0x528070, 0x401CC0], clr=[0x479520, 0x402C20], imm=[0x3E8, 0x30]),
0x402820: _sp(SM, "spec-drop", GM, ICF, OB,
    f"<{MPMC}Sender<{RXTX}|{STR}> as {DRP}>::drop",
    "0x3a2e10,0x44f990,0x4500c0 (+5 non-G; 18 sites)",
    "3-flavor mpmc Sender drop (decs +0x180/+0x200/+0x70); inlined block=0x3e8 32B slots (24B payload + state), byte buffer align=1; button and server channels share drop glue",
    mac=f"<{MPMC}Sender<{RXTX}> as {DRP}>::drop", cal=[0x3FC690, 0x401CC0, 0x3E9640, 0x528070, 0x4010B0], clr=[0x3A2E10, 0x3B6E90, 0x44F990, 0x4500C0], imm=[0x3E8, 0x180, 0x200]),
0x402C20: _sp(SM, "spec-drop", GM, UQ, OB,
    f"<{MPMC}Sender<{VEC}<{FN_RES}>> as {DRP}>::drop",
    "0x479520,0x47a300 (GraphwarComputerPlayerManager, +1 non-G)",
    "3-flavor mpmc Sender drop (decs +0x180/+0x200/+0x70); delegates list-channel destroy directly to 0x401870",
    mac=True, cal=[0x3FC690, 0x401CC0, 0x3E9640, 0x401870, 0x4010B0], clr=[0x479520, 0x47A300], imm=[0x180, 0x200]),
0x402DC0: _sp(SM, "spec-drop", GM, UQ, OB,
    f"<{MPMC}Sender<{RES}<u16, {STR}>> as {DRP}>::drop",
    "0x44f990,0x4500c0 (GraphwarGameServer, +1 non-G)",
    "3-flavor mpmc Sender drop (decs +0x180/+0x200/+0x70); delegates list-channel destroy directly to 0x401260",
    mac=True, cal=[0x3FC690, 0x401CC0, 0x3E9640, 0x401260, 0x4010B0], clr=[0x44F990, 0x4500C0], imm=[0x180, 0x200]),
0x403550: _sp(SM, "spec-drop", GM, ICF, OB,
    f"<{MPMC}Receiver<{RXTX}|{STR}> as {DRP}>::drop",
    "0x3a2e10,0x44f560,0x44f990,0x4500c0 (+6 non-G; 21 sites)",
    "3-flavor mpmc Receiver drop (decs +0x188/+0x208) draining array ring-buffer (stride 32B, byte buffer align=1; button and server channels share drop glue)",
    mac=f"<{MPMC}Receiver<{RXTX}> as {DRP}>::drop", cal=[0x3E9640, 0x907030, 0x3FC690, 0x401CC0, 0x4010B0], clr=[0x3A2E10, 0x44F560, 0x44F990, 0x4500C0], imm=[0x188, 0x208]),
0x403BC0: _sp(SM, "spec-drop", GM, UQ, OB,
    f"<{MPMC}Receiver<{RES}<u16, {STR}>> as {DRP}>::drop",
    "0x44f2b0,0x44f990 (GraphwarGameServer, +2 non-G)",
    "3-flavor mpmc Receiver drop (decs +0x188/+0x208); delegates list-channel destroy to 0x401260, drains Result<u16, String>",
    mac=True, cal=[0x3E9640, 0x907030, 0x3FC690, 0x401CC0, 0x401260, 0x4010B0], clr=[0x44F2B0, 0x44F990], imm=[0x188, 0x208]),
0x41D2E0: _sp(GD_, "godot-core", GG, ICF, OB,
    f"<{GD}obj::raw_gd::RawGd<T> as {DRP}>::drop",
    "36 G fns (deg=105, 199 total sites across 70 fns)",
    "upcasts RefCounted(0x405d20)->unreference(0x88d750)->destroys via iface[+0x418]; ICF across all RefCounted subclasses (Android 0x39832c x599)",
    mac=f"<{GD}obj::raw_gd::RawGd<{GDC}image::re_export::Image> as {DRP}>::drop",
    cal=[0x405D20, 0x88D750, 0x8CF3E0, 0x8CF4B0], clr=[0x3A5760, 0x3B0830, 0x3D5740, 0x3D7950], imm=[0x418]),
0x436E60: _sp(OT, TP, TP, UQ, OB,
    "<clap_builder::error::Error>::print",
    "0x3b5290 (GraphwarRootNode::print_help_and_exit_if_requested)",
    "formats clap Error via RichFormatter(0x870110)/plain(0x860020), prints via 0x860060/0x8600c0; sole caller 0x3b5290",
    mac=True, cal=[0x870110, 0x860020, 0x860060, 0x8600C0], clr=[0x3B5290]),
0x43B070: _sp(OT, "vtable-shim", "vtable-shim", UQ, OB,
    f"<std::thread::lifecycle::spawn_unchecked<<{GW}graphwar_client_connection_handler::GraphwarClientConnectionHandler>::connect::{{closure#0}}, ()>::{{closure#1}} as core::ops::function::FnOnce<()>>::call_once::{{shim:vtable#0}}",
    "vtable slot 0x9559c8 -> calls 0x438880 (GraphwarClientConnectionHandler::connect::{closure#0})",
    "sole R->G edge in D1/D2; calls thread setup(0x438750) then connect::{closure#0}(0x438880), catches panic into Arc<Packet>(0x696570); sibling 0x43b210",
    mac=True, cal=[0x438750, 0x438880, 0x696570, 0x90B601], sl=[0x9559C8]),
0x43BE20: _sp(SM, "spec-drop", DG, ICF, BE,
    f"{DIP}<{POIS}PoisonError<{POIS}mutex::MutexGuard<'_, {GW}graphwar_client_connection_handler::ConnectionState>>>",
    "0x438880 (connect::{closure#0}, 3 sites); vtable slots 0x955a78, 0x955ad8 (PoisonError Debug)",
    "vts 0x955a78 & 0x955ad8 (sz=16, align=8, fmt=0x43d8f0 'PoisonError'); ICF between MutexGuard<ConnectionState> and PoisonError wrapper",
    mac=f"core::ptr::drop_glue::<{POIS}PoisonError<{POIS}mutex::MutexGuard<{GW}graphwar_client_connection_handler::ConnectionState>>>",
    cal=[0x8F5DB0, 0x907300], clr=[0x438880], sl=[0x955A78, 0x955AD8]),
0x43C110: _sp(SM, "spec-drop", DG, ICF, BE,
    f"{DIP}<{POIS}mutex::MutexGuard<'_, {OPT}<{GW}server_broker_request_connection::ServerBrokerRequestConnectionClient>>>",
    "0x437ce0 (GraphwarServerBrokerHandler worker); vtable slot 0x955a98 (PoisonError Debug)",
    "vt 0x955a98 (sz=16, align=8, fmt=0x43d8f0 'PoisonError'); sole direct caller 0x437ce0; ICF between MutexGuard and PoisonError wrapper",
    mac=f"core::ptr::drop_glue::<{POIS}mutex::MutexGuard<{OPT}<{GW}server_broker_request_connection::ServerBrokerRequestConnectionClient>>>",
    cal=[0x8F5DB0, 0x907300], clr=[0x437CE0], sl=[0x955A98]),
0x43C800: _sp(OT, DG, DG, UQ, OB,
    f"{DIP}<{GW_EVT}>",
    "0x437ce0 (GraphwarServerBrokerHandler worker, 2 sites)",
    "69-entry jump table 0x1c01a8 identical to 0x3c9950 (GraphwarEvent drop in broker CGU), drops 0/1/2 String payloads",
    mac="dg", cal=[0x528070], clr=[0x437CE0], imm=[0x3E, 0x44]),
0x43D380: _sp(SM, "spec-rc", GM, UQ, OB,
    f"<alloc::sync::Arc<{POIS}mutex::Mutex<{GW}graphwar_life_manager::GraphwarLifeData>>>::drop_slow",
    "GOT 0x9bb9e0 <- 0x470eb0,0x479520,0x51eb90 (+5 non-G; 14 sites)",
    "drops 2x 8B-elem RawTables at +0x18 (alive) & +0x48 (actual_death_tick), lock dec weak [rbx+8], deallocs 0x78B ArcInner",
    mac=True, cal=[0x528070], clr=[0x470EB0, 0x479520, 0x51EB90], sl=[0x9BB9E0], imm=[0x78]),
0x43D490: _sp(SM, "spec-rc", GM, UQ, OB,
    f"<alloc::sync::Arc<{POIS}mutex::Mutex<{GW}graphwar_plane_pos_manager::GraphwarPlanePosData>>>::drop_slow",
    "GOT 0x9bb9d8 <- 0x470eb0,0x479520,0x51eb90 (+5 non-G; 15 sites)",
    "drops 1x 32B-elem RawTable at +0x18 (positions: HashMap<u32, PosDef>), lock dec weak [rbx+8], deallocs 0x48B ArcInner",
    mac=True, cal=[0x528070], clr=[0x470EB0, 0x479520, 0x51EB90], sl=[0x9BB9D8], imm=[0x48]),
0x43D530: _sp(SM, "spec-rc", GM, UQ, OB,
    f"<alloc::sync::Arc<{POIS}mutex::Mutex<{GW}graphwar_turn_manager::GraphwarTurnData>>>::drop_slow",
    "GOT 0x9bb9e8 <- 0x470eb0,0x479520,0x51eb90 (+4 non-G; 13 sites)",
    "drops Vec<u32>(+0x18/+0x20) + RawTable<(u32, TurnHolder)>(+0x40, 0x28B elem), lock dec weak [rbx+8], deallocs 0x78B ArcInner",
    mac=True, cal=[0x528070], clr=[0x470EB0, 0x479520, 0x51EB90], sl=[0x9BB9E8], imm=[0x78]),
0x45F0A0: _sp(OT, TP, DG, UQ, OB,
    f"{DIP}<reqwest::error::Error>",
    "0x4581d0 (get_global_server_address), 0x45e5d0, 0x460020",
    "drops Box<reqwest::error::Inner> (0x70B): dyn Error(+0x58/+0x60) + Url(+0x00/+0x08) + dealloc 0x70B; CGU broker_handler",
    mac="dg", cal=[0x528070, 0x94B340], clr=[0x4581D0], imm=[0x70]),
0x45F230: _sp(OT, TP, DG, UQ, OB,
    f"{DIP}<tiny_http::request::Request>",
    "0x44e390 (GraphwarLogger::process; +2 non-G, 5 sites)",
    "calls tiny_http::Request::drop(0x6bb370, tiny_http-0.12.0/src/request.rs:494), drops readers/headers, tail-jumps mpmc Sender drop(0x402f60)",
    mac="dg", cal=[0x6BB370, 0x528070, 0x402F60], clr=[0x44E390]),
0x45FCA0: _sp(SM, "spec-drop", DG, UQ, OB,
    f"{DIP}<std::thread::join_handle::JoinHandle<()>>",
    "0x44f560,0x44f750,0x44f990,0x4587f0,0x45a340 (6 sites)",
    "detaches OS thread(0x90c7f0), decs Arc<thread::Inner>(0x904590) and Arc<Packet<()>>(0x696570)",
    mac="dg", cal=[0x90C7F0, 0x904590, 0x696570], clr=[0x44F560, 0x44F750, 0x44F990, 0x4587F0, 0x45A340]),
0x4604C0: _sp(SM, "spec-sort", GM, UQ, OB,
    f"core::slice::sort::stable::driftsort_main::<{FN_RES}, <[{FN_RES}]>::sort_by<<{GW}graphwar_function_evolutionator::GraphwarFunctionEvolutionator>::calculate_functions_old::{{closure#0}}>::{{closure#0}}, {VEC}<{FN_RES}>>",
    "GOT 0x9bbdb8 <- 0x51d080 (GraphwarFunctionEvolutionator::calculate_functions_old)",
    "driftsort scratch allocator (4KB stack buf <=85x48B else heap cap<=0x28b0a) calling drift::sort(0x481870); sole caller 0x51d080",
    mac=True, cal=[0x528060, 0x481870, 0x528070], clr=[0x51D080], sl=[0x9BBDB8], imm=[0x28B0A]),
0x4605F0: _sp(SM, "spec-sort", GM, UQ, OB,
    f"core::slice::sort::stable::driftsort_main::<{FN_RES}, <[{FN_RES}]>::sort_by<<{GW}graphwar_function_evolutionator::GraphwarFunctionEvolutionator>::calculate_functions::{{closure#0}}>::{{closure#0}}, {VEC}<{FN_RES}>>",
    "GOT 0x9bbdc0 <- 0x51b440 (GraphwarFunctionEvolutionator::calculate_functions)",
    "driftsort scratch allocator (4KB stack buf <=85x48B else heap cap<=0x28b0a) calling drift::sort(0x481140); sole caller 0x51b440",
    mac=True, cal=[0x528060, 0x481140, 0x528070], clr=[0x51B440], sl=[0x9BBDC0], imm=[0x28B0A]),
0x461050: _sp(SM, "spec-vec", GM, UQ, OB,
    "<alloc::raw_vec::RawVecInner>::try_allocate_in",
    "0x3dee00 (GraphwarGameClient::process, +1 non-G)",
    "checked mul overflow vs isize::MAX-align, dispatches __rust_alloc_zeroed(0x528090) vs __rust_alloc(0x528060)",
    mac=True, cal=[0x5280A0, 0x528090, 0x528060], clr=[0x3DEE00]),
0x462550: _sp(OT, TP, TP, UQ, OB,
    "<rand::rngs::adapter::reseeding::ReseedingCore<rand_chacha::chacha::ChaCha12Core, rand_core::os::OsRng> as rand_core::block::BlockRngCore>::generate",
    "0x4ee720 (FunctionRandomizer::mutate_fine_tune) (3 sites)",
    "checks fork_count(0x750700) & bytes_until_reseed([r14+0x38]-=0x100), jumps ChaCha12Core(0x751610) or reseed(0x750270); Android 0x480eec; Linux type inferred from rand-0.8.5 thread.rs and named Mac calls",
    mac=True, cal=[0x750700, 0x751610, 0x750270], clr=[0x4EE720], imm=[0x38, 0x40]),
0x483420: _sp(SM, "spec-hash", GM, UQ, OB,
    f"<{RT}<(u32, {POS_DEF})> as core::clone::Clone>::clone",
    "0x51eb90 (GraphwarFunctionEvolutionator::new)",
    "clones 0x20B-elem (shl rbp,5) Copy RawTable via alloc(align=16)+2x memcpy; called at 0x51edc7 in 0x51eb90",
    mac=True, cal=[0x91AD40, 0x528060, 0x91AD70], clr=[0x51EB90], imm=[0x20]),
0x483550: _sp(SM, "spec-hash", GM, UQ, OB,
    f"<{RT}<(u32, {TURN_H})> as core::clone::Clone>::clone",
    "0x51eb90 (GraphwarFunctionEvolutionator::new)",
    "clones 0x28B-elem RawTable (deep-clones inner Vec<u32> per slot with unwind guard 0x480630/0x485aa0); called at 0x51f1c9",
    mac=True, cal=[0x91AD40, 0x528060, 0x91AD70, 0x480630, 0x485AA0], clr=[0x51EB90], imm=[0x28]),
0x4838A0: _sp(SM, "spec-hash", GM, ICF, OB,
    f"<{RT}<(u32, bool)> as core::clone::Clone>::clone",
    "0x51eb90 (GraphwarFunctionEvolutionator::new, 2 sites: LifeData.alive & TeamData.teams)",
    "clones 8B-elem Copy RawTable; closed-ICF across (u32, bool)@0x51ef16 & (u32, GraphwarTeam)@0x51f352 in 0x51eb90",
    mac=f"<{RT}<(u32, {GW}graphwar_team_manager::GraphwarTeam)> as core::clone::Clone>::clone",
    cal=[0x91AD40, 0x528060, 0x91AD70], clr=[0x51EB90]),
0x4839E0: _sp(SM, "spec-hash", GM, UQ, OB,
    f"<{RT}<(u32, {FN_STATE})> as core::clone::Clone>::clone",
    "0x51eb90 (GraphwarFunctionEvolutionator::new)",
    "clones 0x78B-elem RawTable (deep-clones Strings & Vecs per FunctionState with unwind guard 0x4806a0/0x4802c0); called 1st at 0x51ec71",
    mac=True, cal=[0x91AD40, 0x528060, 0x91AD70, 0x91E260, 0x4806A0, 0x4802C0], clr=[0x51EB90], imm=[0x78]),
0x484090: _sp(SM, "spec-hash", GM, UQ, OB,
    f"<{RT}<(u32, u32)> as core::clone::Clone>::clone",
    "0x51eb90 (GraphwarFunctionEvolutionator::new, +0x48 LifeData.actual_death_tick)",
    "clones 8B-elem Copy RawTable; sole caller 0x51eb90 @ 0x51ef41 on [r15+0x48] (GraphwarLifeData::actual_death_tick)",
    mac=True, cal=[0x91AD40, 0x528060, 0x91AD70], clr=[0x51EB90]),
0x4841D0: _sp(SM, "spec-hash", GM, ICF, OB,
    f"<{RT}<(u32, T)> as {DRP}>::drop",
    "0x51eb90 (+9 non-G manager/drop callers: 0x47bab0..0x5272b0, 11 sites)",
    "deallocs 8B-elem Copy RawTable buffer (align=16); closed-ICF across (u32,bool)/(u32,u32)/(u32,GraphwarTeam)/(u32,GraphwarColor)/(u32,EffectType)",
    mac=f"<{RT}<(u32, bool)> as {DRP}>::drop", cal=[0x528070], clr=[0x51EB90, 0x523DE0, 0x524140]),
0x484970: _sp(SM, "spec-hash", GM, UQ, OB,
    f"<{RT}<({STR}, {GD}obj::gd::Gd<{GDC}canvas_item::re_export::CanvasItem>)> as {DRP}>::drop",
    "0x3a22f0 (GraphwarRootNode::init), 0x3ba4c0, 0x419fa0, 0x4db3c0",
    "group step -0x280 (16*40B), drops String key at -0x28/-0x20 (CanvasItem is non-RefCounted), deallocs 40B table",
    mac=True, cal=[0x528070], clr=[0x3A22F0], imm=[0x280, 0x37]),
0x485D20: _sp(SM, "spec-hash", GM, UQ, OB,
    f"<{RT}<(u32, ({STR}, {BOX}<{DYN_EVT}>))> as {DRP}>::drop",
    "0x515b30 (GraphwarBackend::new), 0x526870",
    "group step -0x300 (16*48B), drops String(-0x28/-0x20) + Box<dyn FnMut>(-0x10/-0x8 vtable drop+dealloc), deallocs 48B table",
    mac=True, cal=[0x528070, 0x94B340], clr=[0x515B30], imm=[0x300, 0x41]),
0x485E80: _sp(OT, TP, TP, UQ, OB,
    "<openh264::encoder::Encoder>::encode_at::<openh264::formats::yuv::YUVBuffer>",
    "0x4f0e20 (GraphwarVideoWriter::add_frame, 2 sites)",
    "reinit(0x6e1420,'Encoder max resolution 3840x2160') if dims changed, packs SSourcePicture(I420=0x17), calls EncodeFrame(0x6e0fc0); Android 0x460d28",
    mac=True, cal=[0x6E1420, 0x6E0F60, 0x6E0EE0, 0x6E0F20, 0x6E0F90, 0x6E0FC0], clr=[0x4F0E20], imm=[0x1480, 0x17]),
0x486000: _rt_rm("u32", f"{GD}obj::gd::Gd<{GDC}rich_text_label::re_export::RichTextLabel>",
    "0x4ba4a0 (EntityDrawer, src/entity_drawer.rs:398)", 0x4BA4A0, [0x39, 0x80], ["pcmpeqb", "tzcnt"],
    "SIMD SwissTable remove_entry: u32 key, 0x18B (24B) entry; sole caller 0x4ba4a0 (name_labels)"),
0x486150: _rt_rm("u32", "f64", "0x4b2890 (EntityDrawer, src/entity_drawer.rs:606)", 0x4B2890, [0x39, 0x80], ["pcmpeqb", "movq"],
    "SIMD SwissTable remove_entry: u32 key, 0x10B (16B) entry (movq xmm0); sole caller 0x4b2890 (closing_ticks)"),
0x486610: _rt_rm("u32", POS_DEF, "0x3c6b40 (GraphwarPlanePosManager, src/graphwar_plane_pos_manager.rs:144)", 0x3C6B40, [0x39, 0x80], ["pcmpeqb", "tzcnt"],
    "SIMD SwissTable remove_entry: u32 key, 0x20B (32B) entry (2x movdqu); sole caller 0x3c6b40"),
0x486740: _rt_rm("u32", FN_DATA, "0x498b70 (FunctionDrawer::remove_function)", 0x498B70, [0x39, 0x80], ["pcmpeqb", "tzcnt"],
    "SIMD SwissTable remove_entry: u32 key, 0x30B (48B) entry (3x movdqu); sole caller 0x498b70"),
0x486AC0: _rt_rm("u32", f"{GW}graphwar_effect_manager::EffectType", "0x4783f0 (GraphwarEntityEffectManager, src/graphwar_entity_effect_manager.rs:77)",
    0x4783F0, [0x39, 0x80, 4], ["pcmpeqb", "tzcnt"],
    "SIMD SwissTable remove_entry: u32 key, 8B entry, Option niche dl=4 (4-variant EffectType); sole caller 0x4783f0"),
0x486CF0: _rt_rm("u32", f"{GW}graphwar_color_manager::GraphwarColor", "0x465570 (GraphwarColorManager, src/graphwar_color_manager.rs:134)",
    0x465570, [0x39, 0x80], ["pcmpeqb", "tzcnt"],
    "SIMD SwissTable remove_entry: u32 key, 8B entry (u32+3B RGB GraphwarColor+pad); sole caller 0x465570"),
0x486E20: _rt_rm("u32", "()", "0x465870 (GraphwarTargetManager, src/graphwar_target_manager.rs:84)",
    0x465870, [0x39, 0x80], ["pcmpeqb", "tzcnt"],
    "SIMD SwissTable remove_entry: 4B entry (HashSet<u32>), returns (eax=found, edx=key); sole caller 0x465870", grade=BE),
0x487060: _rt_rm(SOCK, f"{GW}graphwar_game_info::GameInfo", "0x4588d0 (GraphwarServerBrokerHandler::process, 2 sites)",
    0x4588D0, [0x39, 0x68], ["pcmpeqb", "imul"],
    "SIMD SwissTable remove_entry: SocketAddr v4/v6 comparator, 0x68B (104B) entry (imul 0x68); sole caller 0x4588d0"),
0x489D30: _sp(SM, "spec-hash", GM, UQ, OB,
    f"<{RT}<(u32, {FN_DATA})>>::reserve_rehash::<{HBM}make_hasher<u32, {FN_DATA}, {RS}>::{{closure#0}}>",
    "GOT 0x9bba38 <- 0x498c70 (FunctionDrawer::update_function, src/function_drawer.rs:45)",
    "SwissTable reserve_rehash: 0x30B (48B) entry, u32 hasher 0x47dec0; sole caller 0x498c70",
    mac=True, cal=[0x91AD40, 0x528060, 0x47DEC0, 0x91AD70, 0x528070], clr=[0x498C70], sl=[0x9BBA38], imm=[0x30]),
0x48B790: _sp(SM, "spec-hash", GM, ICF, OB,
    f"<{RT}<(u32, {VEC}<T>)>>::reserve_rehash::<{HBM}make_hasher<u32, {VEC}<T>, {RS}>::{{closure#0}}>",
    "GOT 0x9bb2a8/0x9bba40/0x9bba50 <- 0x3f20f0, 0x440280, 0x453de0, 0x472470",
    "SwissTable reserve_rehash: 0x20B (32B) entry, u32 hasher 0x47dec0; closed-ICF across obstacle/path/life/game_state Vec maps",
    mac=f"<{RT}<(u32, {VEC}<(vector2d::Vector2D<f64>, f64)>)>>::reserve_rehash::<{HBM}make_hasher<u32, {VEC}<(vector2d::Vector2D<f64>, f64)>, {RS}>::{{closure#0}}>",
    cal=[0x91AD40, 0x528060, 0x47DEC0, 0x91AD70, 0x528070], clr=[0x3F20F0, 0x440280, 0x453DE0, 0x472470], sl=[0x9BB2A8, 0x9BBA40, 0x9BBA50], imm=[0x20]),
0x4971E0: _sp(SM, "spec-hash", GM, UQ, OB,
    f"<{RT}<(u32, {FN_DATA})>>::clear",
    "0x4b5df0 (GraphwarPlane), 0x4bded0 (GraphwarPlane::clear_state)",
    "resets ctrl bytes via memset(0xff) and zeroes items(+0x18); no element drop (FunctionData holds non-RefCounted Gd<Line2D>)",
    mac=True, cal=[], clr=[0x4B5DF0, 0x4BDED0], imm=[0xFF], mn=["pmovmskb"]),
0x497270: _sp(SM, "spec-hash", GM, UQ, OB,
    f"<{RT}<(u32, {VEC}<{BOX}<{DYN_GSM}>>)>>::clear",
    "0x472470 (GraphwarGameStateManager, src/graphwar_game_state_manager.rs:916)",
    "group step -0x200 (16*32B), calls 0x3c8590 (drop_in_place<[Box<dyn FnMut>]>) + deallocs Vec, then memset(0xff)",
    mac=True, cal=[0x3C8590, 0x528070], clr=[0x472470], imm=[0x200]),
0x497410: _sp(SM, "spec-hash", GM, UQ, OB,
    f"<{RT}<(u32, {FN_STATE})>>::clear",
    "0x51a750 (GraphwarFunctionEvolutionator, src/graphwar_function_evolutionator.rs:306)",
    "group step -0x780 (16*0x78B), drops FunctionState via 0x4806f0, resets ctrl bytes via memset(0xff)",
    mac=True, cal=[0x4806F0], clr=[0x51A750], imm=[0x78, 0x780]),
0x4B1B60: _sp(GD_, "godot-core", GG, UQ, OB,
    f"{GD}tools::save_load::load::<{GDC}packed_scene::re_export::PackedScene, &str>",
    "0x4ba4a0, 0x4c6f40, 0x4cf440 (4 sites)",
    "GString(0x8b32c0) -> load_impl(0x40c470->ClassId 'PackedScene'), panic helper 0x4b1ec0 (save_load.rs:35:42); CGU1 (sibling 0x4de050)",
    cal=[0x8B32C0, 0x40C470, 0x8CF4B0, 0x4B1EC0], clr=[0x4BA4A0, 0x4C6F40, 0x4CF440], sload=(0x40C470, "PackedScene", 0x4B1EC0)),
0x4B1C80: _sp(GD_, "godot-core", GG, UQ, OB,
    f"{GD}tools::save_load::load::<{GDC}texture_2d::re_export::Texture2D, &str>",
    "0x4c9190 (GraphwarTextureLoader::new, 119 sites)",
    "GString(0x8b32c0) -> load_impl(0x40be90->ClassId 'Texture2D'), panic helper 0x4b1ec0 (save_load.rs:35:42); 119 call sites",
    cal=[0x8B32C0, 0x40BE90, 0x8CF4B0, 0x4B1EC0], clr=[0x4C9190], sload=(0x40BE90, "Texture2D", 0x4B1EC0)),
0x4DA500: _sp(OT, TP, DG, UQ, OB,
    f"{DIP}<reqwest::error::Error>",
    "0x4c6520 (GraphwarCrashReporter::resolve_default_address), 0x4d9d60, 0x4dc070",
    "drops Box<reqwest::error::Inner> (0x70B): dyn Error(+0x58/+0x60) + Url(+0x00/+0x08) + dealloc 0x70B; CGU crash_reporter",
    mac="dg", cal=[0x528070, 0x94B340], clr=[0x4C6520, 0x4D9D60], imm=[0x70]),
0x4DB030: _sp(OT, DG, DG, UQ, OB,
    f"{DIP}<{GW}function_drawer::FunctionDrawer>",
    "0x4b7380 (GraphwarPlane::init, 3 sites), 0x4dad50 (GraphwarPlane::drop_glue)",
    "drops FunctionDrawer.lines RawTable<(u32, FunctionData)> (0x30B entry, deallocs cap*48+cap+0x41 align=16); matches macOS GraphwarPlane drop",
    mac="dg", cal=[0x528070], clr=[0x4B7380, 0x4DAD50], imm=[0x41]),
0x4DB970: _sp(OT, DG, DG, UQ, BE,
    f"{DIP}<{GW}graphwar_replay_control::ReplayEntryInfo>",
    "0x4c6f40 (GraphwarReplayScreenControl::process, 3 sites)",
    "drops 3 Strings at +0x00/+0x18/+0x30 (file_name, replay_name, game_name; align=1); sole caller 0x4c6f40",
    mac="dg", cal=[0x528070], clr=[0x4C6F40]),
0x4DB9C0: _sp(GD_, "godot-core", GG, UQ, OB,
    f"{DIP}<[{GD}builtin::variant::Variant; 2]>",
    "0x4b9a70 (EntityDrawer::draw_offset_triangle)",
    "loops 2x 0x18B (0..0x30) calling Variant::drop(0x8aa2c0 -> iface[+0xa8]); sole caller 0x4b9a70",
    mac=f"core::ptr::drop_glue::<[{GD}builtin::variant::Variant; 2: usize]>",
    cal=[0x8AA2C0, 0x94B340], clr=[0x4B9A70], imm=[0x18, 0x30]),
0x4DE050: _sp(GD_, "godot-core", GG, UQ, OB,
    f"{GD}tools::save_load::load::<{GDC}packed_scene::re_export::PackedScene, &str>",
    "0x4f57d0 (GraphwarPlayerScreenControl), 0x4f90b0 (GraphwarLanVBox) (4 sites)",
    "GString(0x8b32c0) -> load_impl(0x40c470->ClassId 'PackedScene'), panic helper 0x4de170 (save_load.rs:35:42); CGU2 (sibling 0x4b1b60)",
    cal=[0x8B32C0, 0x40C470, 0x8CF4B0, 0x4DE170], clr=[0x4F57D0, 0x4F90B0], sload=(0x40C470, "PackedScene", 0x4DE170)),
0x4EB2C0: _sp("real-missing", "entry:no-loc", "independent-game-method", UQ, BE,
    f"{GW}effect_drawer::EffectDrawer::clear_state",
    "0x4bded0 (GraphwarPlane::clear_state @ 0x4bdf71 after RawGd<EffectDrawer>::bind_mut)",
    "UNCATALOGUED STANDALONE GAME METHOD adjacent to EffectDrawer::step_effect(0x4eb450); replaces EffectDrawer+0x30 HashMap<u32,EffectData> with HashMap::new(); behavior inline in src/graphwar_plane.rs:706 but method missing from src/effect_drawer.rs (refutes cross_platform_helpers.tsv historical-standalone)",
    cal=[0x94ECD0, 0x528070, 0x907BC0], clr=[0x4BDED0], imm=[0x51, 0x400], adj=0x4EB450),
0x500FF0: _sp(OT, TP, DG, UQ, OB,
    f"{DIP}<minimp4::Mp4Muxer<&mut core::io::cursor::Cursor<{VEC}<u8>>>>",
    "0x4f0610 (GraphwarVideoWriter::write_video, src/graphwar_video_writer.rs:154)",
    "drops Vec<CString> (zeroes [rdi]=0 per CString::drop then deallocs align=1) + outer 16B-elem Vec; sole caller 0x4f0610",
    mac="dg", cal=[0x528070], clr=[0x4F0610], imm=[0x10]),
0x501520: _sp(OT, TP, DG, UQ, OB,
    f"{DIP}<openh264::encoder::Encoder>",
    "0x4f0bb0 (GraphwarVideoWriter::new, src/graphwar_video_writer.rs:61)",
    "calls Encoder::drop(0x6e0ec0) then tail-jumps EncoderRawAPI::drop(0x6e0ed0) at +0x18; sole caller 0x4f0bb0; Android 0x45839c",
    mac="dg", cal=[0x6E0EC0, 0x6E0ED0], clr=[0x4F0BB0], imm=[0x18]),
0x502B20: _sp(OT, TP, TP, UQ, OB,
    "rand::random::<usize>",
    "0x4ee3a0 (FunctionRandomizer::mutate_function), 0x4ee720 (FunctionRandomizer::mutate_fine_tune) (3 sites)",
    "acquires ThreadRng TLS Rc(0x750180), draws u64 from 64x u32 ChaCha12 buffer(+0x10..+0x110), refills via 0x751610/0x750270, drops Rc(0x750710); Linux type inferred from named Mac calls",
    mac=True, cal=[0x750180, 0x750700, 0x751610, 0x750270, 0x750710], clr=[0x4EE3A0, 0x4EE720], imm=[0x3F, 0x110]),
0x5084A0: _sp(SM, "spec-io", GM, UQ, OB,
    "std::io::default_read_exact::<std::net::tcp::TcpStream>",
    "0x3d86a0 (GraphwarStreamBuffer::read_event)",
    "loops [0x9bc400]->0x8f4670 (<TcpStream as Read>::read), retries Interrupted(0x23), returns UnexpectedEof(0x961230), LOC std/src/io/mod.rs:559",
    mac=True, cal=[0x509340, 0x925F30], clr=[0x3D86A0], loc="std/src/io/mod.rs:559"),
0x508910: _sp(OT, TP, TP, UQ, OB,
    f"<flate2::gz::write::GzEncoder<{VEC}<u8>> as std::io::Write>::write_all",
    "0x3d5740 (GraphwarGameRecorder::save_game)",
    "inlined GzEncoder::write + zio::Writer::write loop with LOCs flate2-1.0.30/src/gz/write.rs:141,144 & zio.rs:190,240 + 'corrupt deflate stream'",
    cal=[0x509340, 0x461100, 0x73EC00, 0x8E3F80], clr=[0x3D5740], loc="flate2-1.0.30/src/gz/write.rs:141"),
0x509890: _sp(SM, "spec-vec", GM, UQ, OB,
    f"<alloc::collections::vec_deque::VecDeque<{STR}>>::grow",
    "GOT 0x9bc138 <- 0x4c6cc0 (GraphwarReplayScreenControl::update)",
    "grows RawVec(0x8f9480) then unwraps ring-buffer of 0x18B Strings via memmove/memcpy; sole caller 0x4c6cc0",
    mac=True, cal=[0x8F9480], clr=[0x4C6CC0], sl=[0x9BC138]),
0x509930: _sp(SM, "spec-vec", GM, UQ, OB,
    f"<alloc::collections::vec_deque::VecDeque<{STR}>>::truncate",
    "0x4c6cc0 (GraphwarReplayScreenControl::update)",
    "updates len([rdi+0x18]=rsi) and drops truncated 0x18B Strings across up to 2 ring-buffer slices via __rust_dealloc(align=1); sole caller 0x4c6cc0",
    mac=True, cal=[0x528070], clr=[0x4C6CC0], imm=[0x18]),
0x50AFB0: _sp(OT, TP, TP, UQ, OB,
    f"flate2::gz::write::gz_encoder::<{VEC}<u8>>",
    "0x3d5740 (GraphwarGameRecorder::save_game)",
    "allocates 0x8000B (32KiB) flate2 zio buffer, calls Compress::new(0x73f8d0) & Crc::new(0x73f6c0), builds GzEncoder<Vec<u8>>; Android 0x3ee000",
    mac=True, cal=[0x73F8D0, 0x528060, 0x73F6C0, 0x509640], clr=[0x3D5740], imm=[0x8000]),
}


def extract_rawvec_align_size(elf: LinuxElf, va: int) -> tuple[int, int]:
    r8 = r9 = None
    has_finish = False
    for ins in elf.disasm_fde(va):
        if ins.mnemonic == "mov" and len(ins.operands) == 2 and ins.operands[1].type == X86_OP_IMM:
            if ins.op_str.startswith("r8d,"):
                r8 = ins.operands[1].imm
            elif ins.op_str.startswith("r9d,"):
                r9 = ins.operands[1].imm
        elif ins.mnemonic == "call" and ins.operands and ins.operands[0].type == X86_OP_IMM and ins.operands[0].imm == 0x460FA0:
            has_finish = True
    check(has_finish and r8 is not None and r9 is not None, f"{va:#x}: not a RawVec::grow_one wrapper")
    return r8, r9


def build_rows(elf: LinuxElf, mac_syms: dict[str, list[int]], uproofs: dict[int, str], win_old_note: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for va in ASSIGNED_ADDRS:
        lo, hi = elf.fde_of(va)
        check(lo == va, f"{va:#x} is not an FDE start")
        part = "D1" if va < SPLIT_BOUNDARY else "D2"
        sz = hi - lo
        if va in CHECK_RTTI_SPECS:
            cid_exp, full_ty, owner, xp = CHECK_RTTI_SPECS[va]
            cid_act = elf.decode_class_id_name(va)
            check(cid_act == cid_exp, f"{va:#x}: ClassId {cid_act!r} != {cid_exp!r}")
            rows.append({
                "addr": f"{va:#x}", "partition": part, "fde_start": f"{lo:#x}", "fde_end": f"{hi:#x}", "fde_size": str(sz),
                "cls": "na:gdext-glue", "sub": "godot-core", "attributed": "gdext-glue",
                "concrete_symbol": f"<{GD}obj::raw_gd::RawGd<{full_ty}>>::check_rtti",
                "inner_certainty": "unique", "owner_or_caller": owner, "evidence_grade": "观测",
                "evidence_detail": f"Linux FDE {lo:#x}..{hi:#x} ({sz}B), ClassId='{cid_act}', calls 0x8bc210+0x8a3bf0; {xp}",
            })
        elif va in RAWVEC_GROW_SPECS:
            al, esz, elem_ty, owner, _, xp = RAWVEC_GROW_SPECS[va]
            rows.append({
                "addr": f"{va:#x}", "partition": part, "fde_start": f"{lo:#x}", "fde_end": f"{hi:#x}", "fde_size": str(sz),
                "cls": "na:std-mono", "sub": "spec-vec", "attributed": "generic-monomorphization",
                "concrete_symbol": grid_sites.grow(elem_ty),
                "inner_certainty": ICF if va == grid_sites.GROW else UQ,
                "owner_or_caller": owner, "evidence_grade": OB,
                "evidence_detail": f"Linux FDE {lo:#x}..{hi:#x} ({sz}B), calls 0x460fa0(align={al},size={esz:#x})+0x91dd8c; {xp}",
            })
        else:
            sp = OTHER_SPECS[va]
            parts = [f"Linux FDE {lo:#x}..{hi:#x} ({sz}B), {sp['note']}"]
            if va in uproofs:
                parts.append(uproofs[va])
            if va == 0x4EB2C0:
                parts.append(win_old_note)
            if "mac" in sp and sp["mac"] in mac_syms:
                parts.append(f"macOS {mac_syms[sp['mac']][0]:#x}")
            rows.append({
                "addr": f"{va:#x}", "partition": part, "fde_start": f"{lo:#x}", "fde_end": f"{hi:#x}", "fde_size": str(sz),
                "cls": sp["cls"], "sub": sp["sub"], "attributed": sp["attr"],
                "concrete_symbol": sp["sym"], "inner_certainty": sp["cert"],
                "owner_or_caller": sp["owner"], "evidence_grade": sp["grade"],
                "evidence_detail": "; ".join(parts),
            })
    return rows


# Independent caller/Location checks. Matching two ledgers or finding the
# same generic name somewhere in the macOS symbol table is insufficient.
AI_BINDINGS = {
    0x4605F0: ("calculate_functions", 0x51B440, 0x51CB96, 0x9BBDC0, 0x8C070),
    0x4604C0: ("calculate_functions_old", 0x51D080, 0x51E53B, 0x9BBDB8, 0x8C1A0),
    0x3CD180: ("calculate_functions_old", 0x51D080, 0x51EA7B, None, 0xE8C20),
}


# Each Linux edge is paired with the named Intel Mac call, including both cuts.
RNG_BINDINGS = {
    0x502B20: (0x86BB0, (
        ("mutate_function", 0x4EE3A0, (0x4EE4EE, 0x4EE4F6), 0x9B900, (0x9BA77, 0x9BA7F)),
        ("mutate_fine_tune", 0x4EE720, (0x4EE7E3,), 0x9BC80, (0x9BD53,)),
    )),
    0x462550: (0x195DA0, (
        ("mutate_fine_tune", 0x4EE720, (0x4EEB53, 0x4EECBB, 0x4EEDB3), 0x9BC80, (0x9C09E, 0x9C1FB, 0x9C2EB)),
    )),
}


def direct_calls(insns, target):
    return tuple(i.address for i in insns if i.mnemonic == "call" and i.op_str == hex(target))


def verify_rng_callers(rows: dict[int, dict[str, str]], elf: LinuxElf) -> None:
    check(b"rand-0.8.5/src/rngs/thread.rs" in elf.data, "Linux rand version")
    first = next((i for i in elf.disasm_fde(0x502B20) if i.mnemonic == "call"), None)
    check(first is not None and first.address == 0x502B28 and elf.rip_target(first) == 0x9BB290
          and elf.rel.get(0x9BB290) == 0x750180,
          "Linux index draw must acquire its own ThreadRng")
    for target, (mac_target, callers) in RNG_BINDINGS.items():
        row = rows[target]
        check(row["concrete_symbol"] == OTHER_SPECS[target]["sym"], f"{target:#x}: RNG symbol")
        check(row["evidence_detail"].endswith(f"macOS {mac_target:#x}"), f"{target:#x}: RNG Mac witness")
        check(elf.caller_fns(target) == sorted(c[1] for c in callers), f"{target:#x}: Linux RNG callers")
        owners = []
        for method, caller, pcs, _, _ in callers:
            check(direct_calls(elf.disasm_fde(caller), target) == pcs, f"Linux {method} calls to {target:#x}")
            owners.append(f"{caller:#x} (FunctionRandomizer::{method})")
        count = sum(len(c[2]) for c in callers)
        check(row["owner_or_caller"] == ", ".join(owners) + f" ({count} sites)", f"{target:#x}: RNG caller")


def verify_ai_callers(rows: dict[int, dict[str, str]], elf: LinuxElf) -> None:
    path = "src/graphwar_function_evolutionator.rs"
    anchors = {
        0x4605F0: (169, 94, 0x481140, 0x9BBF38, 0x482C20, 0x41B880, 0x4600E0),
        0x4604C0: (273, 90, 0x481870, 0x9BBF40, 0x4825B0, 0x41BDF0, 0x4602F0),
    }
    for target, (method, parent, pc, slot, mac) in AI_BINDINGS.items():
        row = rows[target]
        owner = f"{parent:#x} (GraphwarFunctionEvolutionator::{method})"
        call = next((i for i in elf.disasm_fde(parent) if i.address == pc), None)
        check(call is not None and call.mnemonic == "call", f"AI call site {pc:#x}")
        check(row["evidence_detail"].endswith(f"macOS {mac:#x}"), f"{target:#x}: macOS witness")
        if slot is None:
            check(call.operands[0].type == X86_OP_IMM and call.operands[0].imm == target,
                  f"{pc:#x}: direct IntoIter drop")
            check(row["owner_or_caller"] == owner, "IntoIter caller name")
            continue
        check(elf.rip_target(call) == slot and elf.rel.get(slot) == target, f"{pc:#x}: sort GOT")
        check(row["owner_or_caller"] == f"GOT {slot:#x} <- {owner}", f"{target:#x}: sort owner")
        check(f"GraphwarFunctionEvolutionator>::{method}::" in row["concrete_symbol"],
              f"{target:#x}: comparator owner")
        line, col, drift, inner_slot, inner, small, merge = anchors[target]
        check(drift in elf.callees_of(target), f"{target:#x}: drift sort")
        sites = [i for i in elf.disasm_fde(drift)
                 if i.mnemonic == "call" and elf.rip_target(i) == inner_slot]
        check(len(sites) == 4 and elf.rel.get(inner_slot) == inner,
              f"{drift:#x}: indirect sort helper")
        check({small, merge, drift, inner} <= elf.callees_of(inner), f"{inner:#x}: sort helpers")
        for helper in (drift, inner, small, merge):
            hits = {(ln, c) for file, ln, c in elf.fn_locations(helper) if file == path}
            check(hits == {(line, col)}, f"{helper:#x}: wrong comparator Location {hits}")


def verify_rows(rows: list[dict[str, str]], elf: LinuxElf, mac_syms: dict[str, list[int]]) -> None:
    """Independently verify schema, parity, AND every row's binary/symbol bindings."""
    check(len(rows) == len(ASSIGNED_ADDRS) == 95, f"expected 95 rows, got {len(rows)}")
    check([int(r["addr"], 16) for r in rows] == ASSIGNED_ADDRS, "address parity/order mismatch")
    by_addr = {int(r["addr"], 16): r for r in rows}
    verify_ai_callers(by_addr, elf)
    verify_rng_callers(by_addr, elf)

    for r in rows:
        for col in HEADER:
            v = r[col]
            check(bool(v.strip()) and "\t" not in v and "\n" not in v and "\r" not in v, f"{r['addr']}: bad cell {col}")
        va = int(r["addr"], 16)
        check(r["partition"] == ("D1" if va < SPLIT_BOUNDARY else "D2"), f"{va:#x}: bad partition")
        check(r["cls"] in VALID_CLASSES, f"{va:#x}: invalid cls {r['cls']!r}")
        check(r["attributed"] in VALID_ATTRIBUTED, f"{va:#x}: invalid attributed {r['attributed']!r}")
        check(r["inner_certainty"] in VALID_CERTAINTY, f"{va:#x}: invalid inner_certainty {r['inner_certainty']!r}")
        check(r["evidence_grade"] in VALID_GRADES, f"{va:#x}: invalid evidence_grade {r['evidence_grade']!r}")

        lo, hi = elf.fde_of(va)
        check(int(r["fde_start"], 16) == lo and int(r["fde_end"], 16) == hi and int(r["fde_size"]) == hi - lo,
              f"{va:#x}: FDE bounds mismatch")

        sym = r["concrete_symbol"]
        callees = elf.callees_of(va)
        callers = set(elf.caller_fns(va))
        slots = set(elf.rel_by_target.get(va, ()))

        if va in CHECK_RTTI_SPECS:
            cid_bin = elf.decode_class_id_name(va)
            check(0x8BC210 in callees and 0x8A3BF0 in callees, f"{va:#x}: missing check_rtti callees")
            check(r["cls"] == "na:gdext-glue" and r["attributed"] == "gdext-glue", f"{va:#x}: wrong cls/attr")
            check(f"::{cid_bin}>" in sym and sym.endswith("::check_rtti"),
                  f"{va:#x}: concrete_symbol {sym!r} mismatches binary ClassId {cid_bin!r}")
        elif va in RAWVEC_GROW_SPECS:
            exp_al, exp_sz, elem_ty, _, req_c, _ = RAWVEC_GROW_SPECS[va]
            check(extract_rawvec_align_size(elf, va) == (exp_al, exp_sz), f"{va:#x}: RawVec layout mismatch")
            check(set(req_c).issubset(callers), f"{va:#x}: missing RawVec callers")
            check(r["cls"] == "na:std-mono" and r["sub"] == "spec-vec", f"{va:#x}: wrong RawVec cls/sub")
            if va == grid_sites.GROW:
                grid_sites.check_growth(elf)
            check(sym == grid_sites.grow(elem_ty), f"{va:#x}: wrong RawVec type set {sym!r}")
            check(r["inner_certainty"] == (ICF if va == grid_sites.GROW else UQ),
                  f"{va:#x}: wrong RawVec certainty")
        else:
            sp = OTHER_SPECS[va]
            check((r["cls"], r["sub"], r["attributed"], r["inner_certainty"]) ==
                  (sp["cls"], sp["sub"], sp["attr"], sp["cert"]), f"{va:#x}: metadata mismatch")
            for c in sp.get("cal", ()):
                check(c in callees, f"{va:#x}: missing callee {c:#x}")
            for c in sp.get("clr", ()):
                check(c in callers, f"{va:#x}: missing caller {c:#x}")
            for sl in sp.get("sl", ()):
                check(sl in slots, f"{va:#x}: missing reloc slot {sl:#x}")
            if "imm" in sp or "mn" in sp:
                insns = elf.disasm_fde(va)
                mnems = {i.mnemonic for i in insns}
                for m in sp.get("mn", ()):
                    check(m in mnems, f"{va:#x}: missing mnemonic {m!r}")
                consts = (
                    {abs(op.imm) for i in insns for op in i.operands if op.type == X86_OP_IMM}
                    | {abs(op.mem.disp) for i in insns for op in i.operands if op.type == X86_OP_MEM}
                )
                for imm in sp.get("imm", ()):
                    check(imm in consts, f"{va:#x}: missing immediate/offset {imm:#x}")
            if "loc" in sp:
                flocs = [f"{p}:{ln}" for p, ln, _ in elf.fn_locations(va)]
                check(any(sp["loc"] in x for x in flocs), f"{va:#x}: missing LOC {sp['loc']}")
            if "sload" in sp:
                impl_va, exp_cid, panic_va = sp["sload"]
                got_cid = elf.decode_class_id_name(impl_va)
                check(got_cid == exp_cid, f"{va:#x}: save_load ClassId {got_cid!r} != {exp_cid!r}")
                check(any("save_load.rs:35" in f"{p}:{ln}" for p, ln, _ in elf.fn_locations(panic_va)),
                      f"{va:#x}: missing save_load.rs:35")
                check(f"::{got_cid}," in sym, f"{va:#x}: symbol {sym!r} mismatches ClassId {got_cid!r}")
            if "adj" in sp:
                adj = sp["adj"]
                check(adj in elf.fde_map and 0 < adj - hi <= 0x10, f"{va:#x}: missing adjacent {adj:#x}")
                check(r["cls"] == "real-missing" and r["attributed"] == "independent-game-method",
                      f"{va:#x}: game method must be flagged real-missing / independent-game-method")
            if "mac" in sp:
                check(sp["mac"] in mac_syms, f"{va:#x}: macOS symbol {sp['mac']!r} missing")
            check(sym == sp["sym"], f"{va:#x}: concrete_symbol {sym!r} != verified {sp['sym']!r}")


def run_negative_tests(rows: list[dict[str, str]], elf: LinuxElf, mac_syms: dict[str, list[int]]) -> int:
    """Prove parity, schema, concrete_symbol-swap, cls-tamper, non-circularity, and no-assert guards."""
    rejected = 0

    def expect_fail(label: str, fn) -> None:
        nonlocal rejected
        failed = False
        try:
            fn()
        except (RuntimeError, ValueError, KeyError):
            failed = True
        check(failed, f"negative test FAILED to reject: {label}")
        rejected += 1

    expect_fail("missing row", lambda: verify_rows(rows[:-1], elf, mac_syms))

    bad_cls = [dict(r) for r in rows]
    bad_cls[0]["cls"] = "bogus:class"
    expect_fail("invalid cls", lambda: verify_rows(bad_cls, elf, mac_syms))

    for va in (0x402820, 0x403550):
        bad = [dict(r) for r in rows]
        bad[ASSIGNED_ADDRS.index(va)]["inner_certainty"] = "unique"
        expect_fail(f"unique channel drop {va:#x}", lambda: verify_rows(bad, elf, mac_syms))

    for va in AI_BINDINGS:
        bad = [dict(r) for r in rows]
        row = bad[ASSIGNED_ADDRS.index(va)]
        row["owner_or_caller"] = row["owner_or_caller"].replace("calculate_functions", "wrong_owner")
        expect_fail(f"bad AI caller {va:#x}", lambda: verify_rows(bad, elf, mac_syms))

    for va in RNG_BINDINGS:
        for field, old, new in (
            ("owner_or_caller", "mutate_fine_tune", "create_random_function"),
            ("concrete_symbol", "rand::random::<usize>" if va == 0x502B20 else "rand_core::os::OsRng",
             "ThreadRng::next_u64" if va == 0x502B20 else "ThreadRngReseeder"),
            ("evidence_detail", "macOS", "unverified"),
        ):
            bad = [dict(r) for r in rows]
            row = bad[ASSIGNED_ADDRS.index(va)]
            row[field] = row[field].replace(old, new)
            expect_fail(f"bad RNG {field} {va:#x}", lambda: verify_rows(bad, elf, mac_syms))

    for field, value in (("inner_certainty", UQ),
                         *(("concrete_symbol", grid_sites.grow(t)) for t in grid_sites.GROW_TYPES)):
        bad = [dict(r) for r in rows]
        bad[ASSIGNED_ADDRS.index(grid_sites.GROW)][field] = value
        expect_fail(f"grid grow {field} = {value}", lambda: verify_rows(bad, elf, mac_syms))

    for label, a, b in (
        ("swap AI sort comparators", 0x4604C0, 0x4605F0),
        ("swap concrete_symbol check_rtti SceneTree<->Sprite2D", 0x405A60, 0x405BC0),
        ("swap concrete_symbol RawVec grid<->GraphwarColor", 0x460D00, 0x460F30),
        ("swap concrete_symbol remove_entry EffectType<->GraphwarColor", 0x486AC0, 0x486CF0),
        ("swap concrete_symbol Arc::drop_slow LifeData<->PlanePosData", 0x43D380, 0x43D490),
        ("swap concrete_symbol save_load PackedScene<->Texture2D", 0x4B1B60, 0x4B1C80),
    ):
        ia, ib = ASSIGNED_ADDRS.index(a), ASSIGNED_ADDRS.index(b)
        sw = [dict(r) for r in rows]
        sw[ia]["concrete_symbol"], sw[ib]["concrete_symbol"] = sw[ib]["concrete_symbol"], sw[ia]["concrete_symbol"]
        expect_fail(label, lambda s=sw: verify_rows(s, elf, mac_syms))

    hide_gm = [dict(r) for r in rows]
    hide_gm[ASSIGNED_ADDRS.index(0x4EB2C0)]["cls"] = "na:std-mono"
    expect_fail("downgrade 0x4eb2c0 cls from real-missing", lambda: verify_rows(hide_gm, elf, mac_syms))

    # Non-circularity & python -O no-assert AST check
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        check(not isinstance(node, ast.Assert), "verifier must contain zero `assert` statements")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for forbidden in ("global_" + "triage.tsv", ".agent-" + "work/"):
                check(forbidden not in node.value or node.value.startswith("Independent multi-platform"),
                      f"forbidden reference {forbidden!r} in verifier")
    return rejected


def write_tsv(rows: list[dict[str, str]]) -> None:
    TSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with TSV_PATH.open("w", encoding="utf-8", newline="\n") as f:
        f.write("\t".join(HEADER) + "\n")
        for r in rows:
            f.write("\t".join(r[c] for c in HEADER) + "\n")


def read_tsv(path: Path) -> list[dict[str, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    check(bool(lines) and lines[0].split("\t") == HEADER, f"unexpected TSV header in {path}")
    out = []
    for line in lines[1:]:
        parts = line.split("\t")
        check(len(parts) == len(HEADER), f"column count mismatch: {len(parts)}")
        out.append(dict(zip(HEADER, parts)))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Independent binary verifier for Task D1+D2 (95 targets)")
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/v2_task_d12_calls.tsv")
    ap.add_argument("--check", action="store_true", help="Verify binary proofs, TSV parity, and negative tests")
    args = ap.parse_args()
    if not args.write and not args.check:
        args.check = True

    ref = find_reference_dir()
    elf = LinuxElf(ref / "game/libgraphwarrust.so")
    mac_syms = load_macos_syms(ref)
    uproofs = run_unicorn_proofs(elf)
    win_old_note = verify_win_old_clear_state(ref)

    rows = build_rows(elf, mac_syms, uproofs, win_old_note)
    verify_rows(rows, elf, mac_syms)
    rejected = run_negative_tests(rows, elf, mac_syms)

    if args.write:
        write_tsv(rows)
        print(f"Wrote {len(rows)} rows to {TSV_PATH}")

    if args.check:
        check(TSV_PATH.is_file(), f"missing {TSV_PATH} (run with --write first)")
        disk_rows = read_tsv(TSV_PATH)
        verify_rows(disk_rows, elf, mac_syms)
        check(disk_rows == rows, "on-disk v2_task_d12_calls.tsv differs from live verification output")
        by_part = collections.Counter(r["partition"] for r in rows)
        by_cls = collections.Counter(r["cls"] for r in rows)
        by_attr = collections.Counter(r["attributed"] for r in rows)
        by_cert = collections.Counter(r["inner_certainty"] for r in rows)
        by_grade = collections.Counter(r["evidence_grade"] for r in rows)
        game_rows = [r for r in rows if r["attributed"] == "independent-game-method"]
        print(f"OK: {len(rows)}/95 verified ({dict(sorted(by_part.items()))}, {len(game_rows)} game method, {rejected} negative tests passed)")
        print("  by cls      :", dict(sorted(by_cls.items())))
        print("  by attr     :", dict(sorted(by_attr.items())))
        print("  by certainty:", dict(sorted(by_cert.items())))
        print("  by grade    :", dict(sorted(by_grade.items())))
        for g in game_rows:
            print(f"  [GAME METHOD] {g['addr']} ({g['partition']}): {g['concrete_symbol']} -> {g['cls']}/{g['sub']} ({g['evidence_grade']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
