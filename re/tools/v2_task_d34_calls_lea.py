#!/usr/bin/env python3
"""Independent multi-platform binary verifier for Campaign v2 Task D3 + D4 (40 targets).

Audits the exact 40 frozen Linux x86-64 addresses (26 D3 `J >= 0x520000` call targets
+ 14 D4 `L` RIP-relative `mov`/`lea` address-taken targets) directly against the
shipping binaries (zero circularity, clean-checkout runnable).

Verification layers (explicit VerifyError guards; safe under `python -O`):
  1. Linux x86-64 (`libgraphwarrust.so`, SHA-256 verified):
     - `.eh_frame` FDE bounds & exact sizes for all 40 addresses
     - `.rela.dyn`/`.rela.plt` relocation slots (R_X86_64_RELATIVE & GLOB_DAT/JUMP_SLOT)
     - Full `.text` direct call/jmp + RIP-relative `lea` scan (strictly distinguishing
       direct_call, reloc_call, vtable_drop_slot, fmt_argument_fn_ptr,
       local_key_tls_accessor_slot, and c_signal_callback_ptr)
     - VTable decoding (`Gd<T>` -> `RawGd<T>::check_rtti` -> `ClassId` name; FnMut closures)
     - WeakCaller & RcInner layout proofs for all manager `Rc::drop_slow` / `Weak::drop`
     - Live Unicorn x86-64 execution of 8 targets:
       `0x887090` (`Vector2D<f64>::length`), `0x930330` (`fmodf`), `0x930650` (`ceil`),
       `0x8ca920` (`BorrowState::decrement_mut`, all 5 branches),
       `0x43adf0` (`<&f64 as Display>::fmt`), `0x43acc0` (`<&dyn Debug as Debug>::fmt`),
       `0x503840` (`<NonNull<T> as Pointer>::fmt`), `0x4b9490` (Linux SIGUSR1/SIGUSR2 handler)
  2. Cross-platform symbol & string corroboration:
     - macOS x86-64 (`libgraphwarrust-x86_64.dylib`), macOS arm64 (`libgraphwarrust-arm64.dylib`)
     - Android arm64 (`steam/android-2.0.60/libgraphwarrust.so` unstripped `.symtab`)
     - Windows x86-64 (`windows/graphwarrust-2.0.60.dll`)
  3. Negative tests (including swapping ONLY `concrete_symbol` between rows, hiding
     the `0x4b9490` `real-missing` gap, and misclassifying D4 `ref_mechanism`).

Usage:
    $PY re/tools/v2_task_d34_calls_lea.py --check
"""
from __future__ import annotations

import argparse
import bisect
import collections
import csv
import hashlib
import math
import struct
import subprocess
import sys
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_64, UC_PROT_ALL, Uc
from unicorn import x86_const as x86c

SCRIPT_DIR = Path(__file__).resolve().parent
RE_DIR = SCRIPT_DIR.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures/v2_task_d34_calls_lea.tsv"

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"

HEADER = [
    "addr",
    "subtask",
    "fde_size",
    "ref_mechanism",
    "category",
    "verdict",
    "proposed_cls",
    "proposed_sub",
    "inner_type_status",
    "concrete_symbol",
    "owner_or_caller",
    "evidence_grade",
    "evidence_detail",
    "src_parity",
]

VALID_SUBTASKS = ("D3", "D4")
VALID_REF_MECH = (
    "direct_call",
    "reloc_call",
    "vtable_drop_slot",
    "fmt_argument_fn_ptr",
    "local_key_tls_accessor_slot",
    "c_signal_callback_ptr",
)
VALID_CATEGORIES = (
    "independent-game-method",
    "generic-monomorphization",
    "compiler-wrapper",
    "std-or-third-party",
)
VALID_VERDICTS = ("resolved", "unresolved")
VALID_CLASSES = ("implemented", "real-missing", "na:std-mono", "na:gdext-glue", "na:other", "unknown")
VALID_INNER = ("unique", "closed-icf", "partial", "unknown", "n/a")
VALID_GRADES = ("逐位", "观测", "推断", "未知")

D3_ADDRS = [
    0x520750, 0x5207E0, 0x520CF0, 0x520D90, 0x520E70, 0x5214B0,
    0x524660, 0x524850, 0x525530, 0x525710, 0x5262D0, 0x526870,
    0x526CF0, 0x5271F0, 0x5272B0, 0x5277D0, 0x527930, 0x528090,
    0x73CDC0, 0x73F6C0, 0x73F700, 0x73F9D0, 0x887090, 0x8CA920,
    0x930330, 0x930650,
]
D4_ADDRS = [
    0x3B7850, 0x3BB680, 0x3BB850, 0x3E6290, 0x43AB90, 0x43ACC0,
    0x43ADF0, 0x43D760, 0x45E320, 0x45E520, 0x4B9490, 0x4D9D50,
    0x500FE0, 0x503840,
]
ASSIGNED_ADDRS = D3_ADDRS + D4_ADDRS


class VerifyError(RuntimeError):
    """Raised when any invariant fails (never disabled by `python -O`)."""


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
    raise FileNotFoundError(f"cannot locate .reference directory from {REPO_ROOT}")


def find_linux_so(ref: Path) -> Path:
    for rel in ("game/libgraphwarrust.so", "steam/2026-08-28/libgraphwarrust.so"):
        cand = ref / rel
        if cand.is_file():
            return cand
    raise FileNotFoundError(f"missing Linux libgraphwarrust.so under {ref}")


class LinuxElf:
    """Self-contained ELF64 x86-64 reader with FDE, reloc, and .text xref index."""

    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        sha = hashlib.sha256(self.data).hexdigest()
        check(sha == LINUX_SO_SHA256, f"Linux ELF sha256 mismatch: {sha}")

        if str(SCRIPT_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPT_DIR))
        from loc_xrefs import Elf, parse_eh_frame

        self._elf = Elf(str(path))
        self.secs = {s["name"]: s for s in self._elf.secs}
        eh = self.secs[".eh_frame"]
        fdes = parse_eh_frame(self.data[eh["offset"]: eh["offset"] + eh["size"]], eh["addr"])
        self.fdes = sorted((lo, lo + sz) for lo, sz in fdes if sz > 0)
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
                if rtype == 8:
                    self.rel[r_off] = r_add
                elif rtype in (6, 7) and rsym:
                    st_name = struct.unpack_from("<I", self.data, dynsym["offset"] + rsym * 24)[0]
                    end = self.data.index(0, dynstr["offset"] + st_name)
                    self.sym_rel[r_off] = self.data[dynstr["offset"] + st_name: end].decode("ascii", "replace")

        self.rel_by_target: dict[int, list[int]] = collections.defaultdict(list)
        for slot, target in self.rel.items():
            self.rel_by_target[target].append(slot)
        for slots in self.rel_by_target.values():
            slots.sort()

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True

        self.plt_map: dict[int, str] = {}
        plt = self.secs.get(".plt")
        if plt:
            pva, poff, psz = plt["addr"], plt["offset"], plt["size"]
            for off in range(0, psz, 16):
                va = pva + off
                for ins in self.md.disasm(self.data[poff + off: poff + off + 16], va):
                    if ins.mnemonic == "jmp" and self.rip_target(ins) in self.sym_rel:
                        self.plt_map[va] = self.sym_rel[self.rip_target(ins)]

        self._direct_calls: dict[int, list[int]] | None = None
        self._rip_leas: dict[int, list[int]] | None = None
        self._got_calls: dict[int, list[int]] | None = None

    def rd(self, va: int, n: int) -> bytes:
        for s in self._elf.secs:
            if s["size"] and s["addr"] <= va < s["addr"] + s["size"] and s["type"] != 8:
                o = s["offset"] + (va - s["addr"])
                return self.data[o: o + n]
        raise VerifyError(f"unmapped VA {va:#x}")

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

    def disasm_slice(self, va: int, n: int):
        return list(self.md.disasm(self.rd(va, n), va))

    @staticmethod
    def rip_target(ins) -> int | None:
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
            if not (4 <= ln <= 300 and 0 < line < 400000 and 0 < col < 4000):
                return None
            raw = self.rd(ptr, ln)
            if len(raw) == ln and all(0x20 <= b < 0x7F for b in raw):
                txt = raw.decode("ascii")
                if ".rs" in txt:
                    return txt, line, col
        except Exception:
            return None
        return None

    def fn_src_files(self, va: int) -> set[str]:
        out: set[str] = set()
        for ins in self.disasm_fde(va):
            t = self.rip_target(ins)
            if t is not None:
                loc = self.location_at(t)
                if loc:
                    out.add(loc[0])
        return out

    def scan_text(self) -> None:
        if self._direct_calls is not None:
            return
        dc: dict[int, list[int]] = collections.defaultdict(list)
        rl: dict[int, list[int]] = collections.defaultdict(list)
        gc: dict[int, list[int]] = collections.defaultdict(list)
        text = self.secs[".text"]
        t_va = text["addr"]
        tb = self.data[text["offset"]: text["offset"] + text["size"]]
        watch_set = set(ASSIGNED_ADDRS)
        watch_slots = {s for a in ASSIGNED_ADDRS for s in self.rel_by_target.get(a, ())}
        n = len(tb)
        for pos in range(n - 5):
            b0 = tb[pos]
            if b0 in (0xE8, 0xE9):
                dst = (t_va + pos + 5) + struct.unpack_from("<i", tb, pos + 1)[0]
                if dst in watch_set:
                    dc[dst].append(t_va + pos)
            elif b0 == 0xFF and pos + 6 <= n and tb[pos + 1] in (0x15, 0x25):
                slot = (t_va + pos + 6) + struct.unpack_from("<i", tb, pos + 2)[0]
                if slot in watch_slots:
                    gc[slot].append(t_va + pos)
            elif b0 in (0x48, 0x4C) and pos + 7 <= n and tb[pos + 1] == 0x8D and (tb[pos + 2] & 0xC7) == 0x05:
                tgt = (t_va + pos + 7) + struct.unpack_from("<i", tb, pos + 3)[0]
                if tgt in watch_set or tgt in watch_slots:
                    rl[tgt].append(t_va + pos)
        self._direct_calls = dc
        self._rip_leas = rl
        self._got_calls = gc

    def direct_call_sites(self, va: int) -> list[int]:
        self.scan_text()
        return list(self._direct_calls.get(va, ()))

    def rip_lea_sites(self, va: int) -> list[int]:
        self.scan_text()
        return list(self._rip_leas.get(va, ()))

    def got_call_sites(self, slot: int) -> list[int]:
        self.scan_text()
        return list(self._got_calls.get(slot, ()))

    def class_id_name(self, getter_va: int) -> str:
        """Decode Godot class name behind built-in or user `ClassId::__cached`."""
        insns = self.disasm_slice(getter_va, 0x80)
        init_va = None
        vt = None
        for ins in insns:
            if ins.mnemonic == "int3":
                break
            if ins.mnemonic == "call" and ins.operands[0].type == X86_OP_IMM and init_va is None:
                init_va = ins.operands[0].imm
            if ins.mnemonic == "lea" and ins.op_str.startswith("rcx, [rip"):
                cand = self.rip_target(ins)
                if cand is not None and (cand + 0x18) in self.rel:
                    vt = cand
                    break
        if vt is None and init_va is not None:
            for ins in self.disasm_fde(init_va):
                if ins.mnemonic == "lea" and ins.op_str.startswith("rcx, [rip"):
                    cand = self.rip_target(ins)
                    if cand is not None and (cand + 0x18) in self.rel:
                        vt = cand
                        break
        check(vt is not None and (vt + 0x18) in self.rel, f"no ClassId Once vtable for {getter_va:#x}")
        fn_va = self.rel[vt + 0x18]
        fn_ins = self.disasm_fde(fn_va)
        for idx, ins in enumerate(fn_ins):
            if ins.mnemonic == "lea" and (ins.op_str.startswith("rdi, [rip") or ins.op_str.startswith("rsi, [rip")):
                st = self.rip_target(ins)
                if st is None:
                    continue
                ln = None
                for j in range(max(0, idx - 2), min(len(fn_ins), idx + 4)):
                    if fn_ins[j].mnemonic == "mov" and (fn_ins[j].op_str.startswith("edx, ") or fn_ins[j].op_str.startswith("esi, ")):
                        try:
                            ln = int(fn_ins[j].op_str.split(", ")[1], 0)
                            break
                        except ValueError:
                            pass
                if ln is not None and 2 <= ln <= 40:
                    raw = self.rd(st, ln)
                    if all(32 <= b < 127 for b in raw):
                        return raw.decode("ascii")
        raise VerifyError(f"cannot decode ClassId string from {getter_va:#x} -> {fn_va:#x}")

    def gd_debug_class_name(self, dbg_fn: int) -> str:
        """Resolve T in `<Gd<T> as Debug>::fmt` trampoline -> `RawGd<T>::check_rtti` -> ClassId."""
        insns = self.disasm_fde(dbg_fn)
        tgt = next((i.operands[0].imm for i in insns if i.mnemonic == "jmp" and i.operands[0].type == X86_OP_IMM), None)
        check(tgt is not None, f"no jmp in Gd Debug thunk {dbg_fn:#x}")
        rtti = next(
            (i.operands[0].imm for i in self.disasm_fde(tgt)
             if i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM and 0x405000 <= i.operands[0].imm < 0x409000),
            None,
        )
        check(rtti is not None, f"no check_rtti call in {tgt:#x}")
        for ins in self.disasm_fde(rtti):
            if ins.mnemonic == "call":
                op = ins.operands[0]
                ct = op.imm if op.type == X86_OP_IMM else self.rel.get(self.rip_target(ins) or 0)
                if ct and ct not in (0x8A3BF0, 0x8BC210, 0x9254AB, 0x94B340, 0x528070):
                    return self.class_id_name(ct)
        raise VerifyError(f"no ClassId getter in check_rtti {rtti:#x}")


class XPlatSyms:
    """Cross-platform symbol & string corroborator (macOS x86_64/arm64, Android, Windows)."""

    def __init__(self, ref: Path):
        if str(SCRIPT_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPT_DIR))
        import audit194_g6_libs as g6

        self.mac_x64 = g6.Mac(ref / "macos/libgraphwarrust-x86_64.dylib")
        self.mac_x64_by_addr: dict[int, str] = self.mac_x64.syms
        self.mac_x64_raw = (ref / "macos/libgraphwarrust-x86_64.dylib").read_bytes()
        self.mac_arm_raw = (ref / "macos/libgraphwarrust-arm64.dylib").read_bytes()
        self.and_path = ref / "steam/android-2.0.60/libgraphwarrust.so"
        self.and_raw = self.and_path.read_bytes()
        self.win_raw = (ref / "windows/graphwarrust-2.0.60.dll").read_bytes()

        nm_out = subprocess.check_output(["nm", "-nC", str(self.and_path)], text=True)
        self.and_by_name: dict[str, list[int]] = collections.defaultdict(list)
        for line in nm_out.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3:
                try:
                    self.and_by_name[parts[2]].append(int(parts[0], 16))
                except ValueError:
                    pass

    def require_mac_sym(self, addr: int, substr: str) -> None:
        sym = self.mac_x64_by_addr.get(addr, "")
        check(substr in sym, f"macOS x86_64 {addr:#x} expected {substr!r}, got {sym!r}")

    def require_and_sym(self, name: str, min_count: int = 1) -> list[int]:
        addrs = self.and_by_name.get(name, [])
        check(len(addrs) >= min_count, f"Android .symtab missing {name!r} (found {len(addrs)})")
        return addrs


class UnicornBox:
    """Mapped Linux ELF Unicorn x86-64 harness for bit-exact execution tests."""

    STACK = 0x70000000
    SCRATCH = 0x60000000
    RET_SENTINEL = 0x7000F000

    def __init__(self, elf: LinuxElf):
        self.elf = elf
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        e_phoff = struct.unpack_from("<Q", elf.data, 32)[0]
        e_phentsize, e_phnum = struct.unpack_from("<HH", elf.data, 54)
        for i in range(e_phnum):
            p_type, _fl, p_off, p_va, _pa, p_fsz, p_msz, _al = struct.unpack_from(
                "<IIQQQQQQ", elf.data, e_phoff + i * e_phentsize
            )
            if p_type == 1:
                lo = p_va & ~0xFFF
                hi = (p_va + p_msz + 0xFFF) & ~0xFFF
                self.uc.mem_map(lo, hi - lo, UC_PROT_ALL)
                self.uc.mem_write(p_va, elf.data[p_off: p_off + p_fsz])
        # Apply R_X86_64_RELATIVE relocations into mapped memory so indirect GOT calls resolve cleanly.
        for slot, target in elf.rel.items():
            self.uc.mem_write(slot, struct.pack("<Q", target))
        self.uc.mem_map(self.STACK - 0x10000, 0x20000, UC_PROT_ALL)
        self.uc.mem_map(self.SCRATCH, 0x20000, UC_PROT_ALL)

    def _reset_stack(self) -> None:
        self.uc.reg_write(x86c.UC_X86_REG_RSP, self.STACK - 8)
        self.uc.mem_write(self.STACK - 8, struct.pack("<Q", self.RET_SENTINEL))

    def run_vector2d_length(self) -> None:
        cases = [(3.0, 4.0), (0.0, 0.0), (-5.0, 12.0), (1.5, -2.5), (1e-100, 1e-100)]
        for x, y in cases:
            self._reset_stack()
            self.uc.reg_write(x86c.UC_X86_REG_XMM0, struct.unpack("<Q", struct.pack("<d", x))[0])
            self.uc.reg_write(x86c.UC_X86_REG_XMM1, struct.unpack("<Q", struct.pack("<d", y))[0])
            self.uc.emu_start(0x887090, self.RET_SENTINEL, count=200)
            got = self.uc.reg_read(x86c.UC_X86_REG_XMM0) & ((1 << 64) - 1)
            exp = struct.unpack("<Q", struct.pack("<d", math.sqrt(x * x + y * y)))[0]
            check(got == exp, f"0x887090 length({x},{y}): got {got:#x} != exp {exp:#x}")

    def run_ceil(self) -> None:
        cases = [
            0.0, -0.0, 0.1, 0.9, 1.0, 1.5, -0.1, -0.9, -1.0, -1.5,
            4503599627370495.5, 4503599627370496.0, float("inf"), float("-inf"), float("nan"),
        ]
        for x in cases:
            self._reset_stack()
            self.uc.reg_write(x86c.UC_X86_REG_XMM0, struct.unpack("<Q", struct.pack("<d", x))[0])
            self.uc.emu_start(0x930650, self.RET_SENTINEL, count=300)
            got = self.uc.reg_read(x86c.UC_X86_REG_XMM0) & ((1 << 64) - 1)
            got_f = struct.unpack("<d", struct.pack("<Q", got))[0]
            if math.isnan(x):
                check(math.isnan(got_f), f"0x930650 ceil(NaN) returned {got_f}")
            elif math.isinf(x):
                exp = struct.unpack("<Q", struct.pack("<d", x))[0]
                check(got == exp, f"0x930650 ceil({x}) mismatch")
            else:
                exp_f = float(math.ceil(x))
                if exp_f == 0.0 and math.copysign(1.0, x) < 0:
                    exp_f = -0.0
                exp = struct.unpack("<Q", struct.pack("<d", exp_f))[0]
                check(got == exp, f"0x930650 ceil({x}): got {got:#x} != exp {exp:#x}")

    def run_fmodf(self) -> None:
        cases = [
            (5.5, 2.0), (-5.5, 2.0), (5.5, -2.0), (0.0, 1.0), (-0.0, 1.0),
            (1.0, 1.0), (100.25, 0.75), (3.5, 0.0), (float("inf"), 1.0), (1.0, float("inf")),
        ]
        for x, y in cases:
            x32 = struct.unpack("<f", struct.pack("<f", x))[0]
            y32 = struct.unpack("<f", struct.pack("<f", y))[0]
            self._reset_stack()
            self.uc.reg_write(x86c.UC_X86_REG_XMM0, struct.unpack("<I", struct.pack("<f", x32))[0])
            self.uc.reg_write(x86c.UC_X86_REG_XMM1, struct.unpack("<I", struct.pack("<f", y32))[0])
            self.uc.emu_start(0x930330, self.RET_SENTINEL, count=2000)
            got = self.uc.reg_read(x86c.UC_X86_REG_XMM0) & 0xFFFFFFFF
            got_f = struct.unpack("<f", struct.pack("<I", got))[0]
            if y32 == 0.0 or math.isinf(x32):
                check(math.isnan(got_f), f"0x930330 fmodf({x32},{y32}) expected NaN, got {got_f}")
            else:
                exp_f = math.fmod(x32, y32)
                exp = struct.unpack("<I", struct.pack("<f", exp_f))[0]
                check(got == exp, f"0x930330 fmodf({x32},{y32}): got {got:#x} != exp {exp:#x}")

    def run_decrement_mut(self) -> None:
        """Execute all 5 branches of `0x8ca920` (`BorrowState::decrement_mut`)."""
        bump = [self.SCRATCH + 0x1000]

        def hook(uc, addr, _sz, _ud):
            if addr == 0x5280A0:  # __rust_no_alloc_shim_is_unstable_v2
                rsp = uc.reg_read(x86c.UC_X86_REG_RSP)
                ret = struct.unpack("<Q", uc.mem_read(rsp, 8))[0]
                uc.reg_write(x86c.UC_X86_REG_RSP, rsp + 8)
                uc.reg_write(x86c.UC_X86_REG_RIP, ret)
            elif addr == 0x528060:  # __rust_alloc(size=rdi, align=rsi)
                sz = uc.reg_read(x86c.UC_X86_REG_RDI)
                ptr = bump[0]
                bump[0] += (sz + 15) & ~15
                uc.reg_write(x86c.UC_X86_REG_RAX, ptr)
                rsp = uc.reg_read(x86c.UC_X86_REG_RSP)
                ret = struct.unpack("<Q", uc.mem_read(rsp, 8))[0]
                uc.reg_write(x86c.UC_X86_REG_RSP, rsp + 8)
                uc.reg_write(x86c.UC_X86_REG_RIP, ret)

        h = self.uc.hook_add(UC_HOOK_CODE, hook, begin=0x528060, end=0x5280B0)
        try:
            out_va = self.SCRATCH + 0x100
            st_va = self.SCRATCH + 0x200

            def invoke(mut_cnt: int, inacc_cnt: int, poisoned: int):
                self._reset_stack()
                self.uc.mem_write(out_va, b"\x00" * 32)
                self.uc.mem_write(st_va, struct.pack("<QQQB7x", 0, mut_cnt, inacc_cnt, poisoned))
                self.uc.reg_write(x86c.UC_X86_REG_RDI, out_va)
                self.uc.reg_write(x86c.UC_X86_REG_RSI, st_va)
                self.uc.emu_start(0x8CA920, self.RET_SENTINEL, count=500)
                return struct.unpack("<QQQQ", self.uc.mem_read(out_va, 32)), struct.unpack("<QQQB", self.uc.mem_read(st_va, 25))

            # 1. Poisoned -> tag 1
            res, _ = invoke(1, 0, 1)
            check(res[0] == 1, f"0x8ca920 poisoned branch got tag {res[0]}")
            # 2. Ok (mut=3, inacc=2 -> mut=2, tag=3, val=2)
            res, st = invoke(3, 2, 0)
            check(res[0] == 3 and res[1] == 2 and st[1] == 2 and st[3] == 0, f"0x8ca920 ok branch mismatch: {res} {st}")
            # 3. No mut exists (mut=0, inacc=0) -> tag 2, 0x41B msg
            res, _ = invoke(0, 0, 0)
            msg = bytes(self.uc.mem_read(res[2], res[3]))
            check(res[0] == 2 and msg == b"cannot decrement mutable counter when no mutable reference exists", f"0x8ca920 empty msg={msg!r}")
            # 4. Inaccessible (mut=2, inacc=2) -> tag 2, 0x4fB msg
            res, _ = invoke(2, 2, 0)
            msg = bytes(self.uc.mem_read(res[2], res[3]))
            check(res[0] == 2 and msg == b"cannot decrement mutable counter when current mutable reference is inaccessible", f"0x8ca920 inacc msg={msg!r}")
            # 5. Invariant violated (mut=4, inacc=1) -> poisons state & tag 0, 0x2fB msg
            res, st = invoke(4, 1, 0)
            msg = bytes(self.uc.mem_read(res[2], res[3]))
            check(res[0] == 0 and st[3] == 1 and msg == b"`inaccessible_count` does not fit its invariant", f"0x8ca920 inv msg={msg!r}")
        finally:
            self.uc.hook_del(h)

    def run_fmt_deref_thunks(self) -> None:
        """Execute `0x43adf0`, `0x503840`, and `0x43acc0` to verify exact pointer deref & dispatch."""
        # 1. 0x43adf0 (<&f64 as Display>::fmt): mov rdi, [rdi]; jmp [GOT -> 0x92de20]
        ref_va = self.SCRATCH + 0x300
        inner_va = self.SCRATCH + 0x320
        fmt_va = self.SCRATCH + 0x340
        self.uc.mem_write(ref_va, struct.pack("<Q", inner_va))
        self._reset_stack()
        self.uc.reg_write(x86c.UC_X86_REG_RDI, ref_va)
        self.uc.reg_write(x86c.UC_X86_REG_RSI, fmt_va)
        self.uc.emu_start(0x43ADF0, 0x92DE20, count=10)
        check(
            self.uc.reg_read(x86c.UC_X86_REG_RIP) == 0x92DE20
            and self.uc.reg_read(x86c.UC_X86_REG_RDI) == inner_va
            and self.uc.reg_read(x86c.UC_X86_REG_RSI) == fmt_va,
            "0x43adf0 deref/dispatch to 0x92de20 failed",
        )

        # 2. 0x503840 (<NonNull<T> as Pointer>::fmt): mov rdi, [rdi]; jmp [GOT -> 0x924d00]
        self.uc.mem_write(ref_va, struct.pack("<Q", 0xCAFEBABE12345678))
        self._reset_stack()
        self.uc.reg_write(x86c.UC_X86_REG_RDI, ref_va)
        self.uc.reg_write(x86c.UC_X86_REG_RSI, fmt_va)
        self.uc.emu_start(0x503840, 0x924D00, count=10)
        check(
            self.uc.reg_read(x86c.UC_X86_REG_RIP) == 0x924D00
            and self.uc.reg_read(x86c.UC_X86_REG_RDI) == 0xCAFEBABE12345678
            and self.uc.reg_read(x86c.UC_X86_REG_RSI) == fmt_va,
            "0x503840 deref/dispatch to 0x924d00 failed",
        )

        # 3. 0x43acc0 (<&dyn Debug as Debug>::fmt): unpack (data, vtable) -> jmp [vtable+0x18]
        fat_va = self.SCRATCH + 0x360
        vt_va = self.SCRATCH + 0x380
        sentinel_fn = self.SCRATCH + 0x3C0
        self.uc.mem_write(fat_va, struct.pack("<QQ", 0xDEADBEEF, vt_va))
        self.uc.mem_write(vt_va, struct.pack("<QQQQ", 0, 8, 8, sentinel_fn))
        self.uc.mem_write(sentinel_fn, b"\xc3")
        self._reset_stack()
        self.uc.reg_write(x86c.UC_X86_REG_RDI, fat_va)
        self.uc.reg_write(x86c.UC_X86_REG_RSI, fmt_va)
        self.uc.emu_start(0x43ACC0, sentinel_fn, count=10)
        check(
            self.uc.reg_read(x86c.UC_X86_REG_RIP) == sentinel_fn
            and self.uc.reg_read(x86c.UC_X86_REG_RDI) == 0xDEADBEEF
            and self.uc.reg_read(x86c.UC_X86_REG_RSI) == fmt_va,
            "0x43acc0 fat-ptr vtable[+0x18] dispatch failed",
        )

    def run_signal_handler(self) -> None:
        """Trace `0x4b9490(SIGUSR1)` & `0x4b9490(SIGUSR2)` with stubbed `_print`/`force_capture`/drop."""
        events: list[tuple] = []

        def stub_ret(uc):
            rsp = uc.reg_read(x86c.UC_X86_REG_RSP)
            ret = struct.unpack("<Q", uc.mem_read(rsp, 8))[0]
            uc.reg_write(x86c.UC_X86_REG_RSP, rsp + 8)
            uc.reg_write(x86c.UC_X86_REG_RIP, ret)

        def hook(uc, addr, _sz, _ud):
            if addr == 0x906630:  # std::io::stdio::_print(template=rdi, args=rsi)
                tmpl = uc.reg_read(x86c.UC_X86_REG_RDI)
                args_p = uc.reg_read(x86c.UC_X86_REG_RSI)
                val_p, fmt_fn = struct.unpack("<QQ", uc.mem_read(args_p, 16))
                val_i32 = struct.unpack("<i", uc.mem_read(val_p, 4))[0]
                events.append(("print", tmpl, fmt_fn, val_i32))
                stub_ret(uc)
            elif addr == 0x8F8BC0:  # Backtrace::force_capture(sret=rdi)
                sret = uc.reg_read(x86c.UC_X86_REG_RDI)
                uc.mem_write(sret, struct.pack("<I", 2))  # BacktraceInner::Captured (tag >= 2)
                events.append(("force_capture",))
                stub_ret(uc)
            elif addr == 0x50BCC0:  # drop_in_place::<BacktraceInner>
                events.append(("drop_bt",))
                stub_ret(uc)

        hs = [
            self.uc.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)
            for a in (0x906630, 0x8F8BC0, 0x50BCC0)
        ]
        try:
            for sig in (10, 12):
                events.clear()
                self._reset_stack()
                self.uc.reg_write(x86c.UC_X86_REG_RDI, sig)
                self.uc.emu_start(0x4B9490, self.RET_SENTINEL, count=300)
                check(
                    events == [
                        ("print", 0x1A6299, 0x92E2C0, sig),
                        ("force_capture",),
                        ("print", 0x1A2492, 0x90CF00, 2),
                        ("drop_bt",),
                    ],
                    f"0x4b9490({sig}) unexpected trace: {events}",
                )
        finally:
            for h in hs:
                self.uc.hook_del(h)


def validate_schema(rows: list[dict[str, str]], elf: LinuxElf) -> None:
    check(len(rows) == 40, f"expected 40 rows, got {len(rows)}")
    addrs = [int(r["addr"], 16) for r in rows]
    check(addrs == ASSIGNED_ADDRS, "row addresses do not match frozen 40 D3+D4 set/order")
    seen = set()
    for r in rows:
        a = int(r["addr"], 16)
        check(a not in seen, f"duplicate addr {a:#x}")
        seen.add(a)
        exp_sub = "D3" if a in D3_ADDRS else "D4"
        check(r["subtask"] == exp_sub, f"{a:#x}: bad subtask {r['subtask']!r}")
        lo, hi = elf.fde_of(a)
        check(lo == a, f"{a:#x}: not exact FDE start (lo={lo:#x})")
        check(int(r["fde_size"]) == hi - lo, f"{a:#x}: fde_size {r['fde_size']} != {hi - lo}")
        check(r["ref_mechanism"] in VALID_REF_MECH, f"{a:#x}: invalid ref_mechanism {r['ref_mechanism']!r}")
        check(r["category"] in VALID_CATEGORIES, f"{a:#x}: invalid category {r['category']!r}")
        check(r["verdict"] in VALID_VERDICTS, f"{a:#x}: invalid verdict {r['verdict']!r}")
        check(r["proposed_cls"] in VALID_CLASSES, f"{a:#x}: invalid proposed_cls {r['proposed_cls']!r}")
        check(r["inner_type_status"] in VALID_INNER, f"{a:#x}: invalid inner_type_status {r['inner_type_status']!r}")
        check(r["evidence_grade"] in VALID_GRADES, f"{a:#x}: invalid evidence_grade {r['evidence_grade']!r}")
        check(bool(r["concrete_symbol"].strip()), f"{a:#x}: empty concrete_symbol")
        check(bool(r["owner_or_caller"].strip()), f"{a:#x}: empty owner_or_caller")
        check(bool(r["evidence_detail"].strip()), f"{a:#x}: empty evidence_detail")
        check(bool(r["src_parity"].strip()), f"{a:#x}: empty src_parity")
        fde_tag = f"Linux FDE {lo:#x}..{hi:#x} ({hi - lo}B"
        check(fde_tag in r["evidence_detail"], f"{a:#x}: evidence_detail missing exact FDE span {fde_tag!r}")
        if exp_sub == "D3":
            check(r["ref_mechanism"] in ("direct_call", "reloc_call"), f"D3 {a:#x} bad ref_mech {r['ref_mechanism']!r}")
        else:
            check(r["ref_mechanism"] not in ("direct_call", "reloc_call"), f"D4 {a:#x} cannot be call ref_mech {r['ref_mechanism']!r}")


def _check_dealloc_sizes(elf: LinuxElf, va: int, required_sizes: set[int]) -> None:
    insns = elf.disasm_fde(va)
    found: set[int] = set()
    for i, ins in enumerate(insns):
        if ins.mnemonic in ("call", "jmp") and elf.rel.get(elf.rip_target(ins) or 0) == 0x528070:
            for prev in reversed(insns[max(0, i - 8): i]):
                if prev.mnemonic == "mov" and prev.op_str.startswith("esi, "):
                    try:
                        found.add(int(prev.op_str.split(", ")[1], 0))
                    except ValueError:
                        pass
                    break
    check(required_sizes <= found, f"{va:#x}: expected dealloc sizes {sorted(map(hex, required_sizes))}, found {sorted(map(hex, found))}")


def _check_got_targets(elf: LinuxElf, va: int, required_targets: set[int]) -> None:
    found = set()
    for ins in elf.disasm_fde(va):
        if ins.mnemonic in ("call", "jmp"):
            t = elf.rel.get(elf.rip_target(ins) or 0)
            if t:
                found.add(t)
    check(required_targets <= found, f"{va:#x}: missing GOT callees {sorted(map(hex, required_targets - found))}")


def _check_weak_caller(elf: LinuxElf, wc_va: int, expected_got_slot: int) -> None:
    slots = {
        elf.rip_target(i)
        for i in elf.disasm_fde(wc_va)
        if i.mnemonic == "call" and elf.rip_target(i) in elf.rel
    }
    check(expected_got_slot in slots, f"WeakCaller {wc_va:#x} does not call GOT {expected_got_slot:#x}")


def verify_all_rows(rows: list[dict[str, str]], elf: LinuxElf, xp: XPlatSyms, ubox: UnicornBox) -> None:
    """Independently verify every row's binary invariants AND bind symbol/detail/owner fields."""
    validate_schema(rows, elf)
    by_a = {int(r["addr"], 16): r for r in rows}

    def req_sym(va: int, *tokens: str) -> None:
        sym = by_a[va]["concrete_symbol"]
        for tok in tokens:
            check(tok in sym, f"{va:#x}: concrete_symbol {sym!r} missing required bound token {tok!r}")

    def req_detail(va: int, *tokens: str) -> None:
        det = by_a[va]["evidence_detail"]
        for tok in tokens:
            check(tok in det, f"{va:#x}: evidence_detail missing binary-verified token {tok!r}")

    def req_owner(va: int, *tokens: str) -> None:
        own = by_a[va]["owner_or_caller"]
        for tok in tokens:
            check(tok in own, f"{va:#x}: owner_or_caller missing binary-verified token {tok!r}")

    # Enforce strict grade split: 逐位 only on the 7 Unicorn bit-exact targets, 观测 on the other 33
    bit_exact_addrs = {0x887090, 0x8CA920, 0x930330, 0x930650, 0x43ACC0, 0x43ADF0, 0x503840}
    for a, r in by_a.items():
        exp_g = "逐位" if a in bit_exact_addrs else "观测"
        check(r["evidence_grade"] == exp_g, f"{a:#x}: expected grade {exp_g!r}, got {r['evidence_grade']!r}")

    # --- 1. D3 non-GOT drop_in_place (6 rows) ---
    # 0x520750: Vec<FunctionResult>
    dc = elf.direct_call_sites(0x520750)
    check(len(dc) == 2 and all(elf.fde_of(s)[0] == 0x51D080 for s in dc), f"0x520750 callers {dc}")
    check("src/graphwar_function_evolutionator.rs" in elf.fn_src_files(0x51D080), "0x51d080 src loc")
    ins_txt = "\n".join(f"{i.mnemonic} {i.op_str}" for i in elf.disasm_fde(0x520750))
    check("add r12, 0x30" in ins_txt and "shl rsi, 4" in ins_txt, "0x520750 stride/elem mismatch")
    xp.require_mac_sym(0x26AA0, "31graphwar_function_evolutionator14FunctionResult")
    xp.require_and_sym("core::ptr::drop_in_place<alloc::vec::Vec<graphwarrust::graphwar_function_evolutionator::FunctionResult>>")
    req_sym(0x520750, "drop_in_place", "Vec", "FunctionResult")
    req_owner(0x520750, "0x51d080", "src/graphwar_function_evolutionator.rs")
    req_detail(0x520750, "0x30", "shl 4", "0x528070", "0x51d080", "0x26aa0", "0x41686c")

    # 0x5207e0: 12-site ICF Rc::new_cyclic 2-field closure drop
    check(len(elf.direct_call_sites(0x5207E0)) == 12, "0x5207e0 direct call count != 12")
    _check_got_targets(elf, 0x5207E0, {0x5248A0, 0x528070})
    _check_dealloc_sizes(elf, 0x5207E0, {0x48})
    check(by_a[0x5207E0]["inner_type_status"] == "closed-icf", "0x5207e0 must be closed-icf")
    req_sym(0x5207E0, "drop_in_place", "GraphwarEventQueue", "GraphwarModuleContainer", "12-site ICF")
    req_owner(0x5207E0, "0x3d5260", "0x5186c0", "0x519100")
    req_detail(0x5207E0, "0x5248a0", "0x48", "0x528070", "0x520e70", "12 direct calls")

    # 0x520cf0: GraphwarLocalPlayerManager::new::{closure#0}
    dc = elf.direct_call_sites(0x520CF0)
    check(dc == [0x5181A4] and elf.fde_of(dc[0])[0] == 0x517690, f"0x520cf0 caller {dc}")
    _check_got_targets(elf, 0x520CF0, {0x5248A0, 0x525BD0, 0x528070})
    _check_dealloc_sizes(elf, 0x520CF0, {0x48})
    xp.require_mac_sym(0x79380, "26GraphwarLocalPlayerManager3new0")
    req_sym(0x520CF0, "drop_in_place", "GraphwarLocalPlayerManager::new::{closure#0}")
    req_owner(0x520CF0, "0x517690", "0x5181a4")
    req_detail(0x520CF0, "0x5248a0", "0x48", "0x525bd0", "0x5181a4", "0x79380")

    # 0x520d90: Weak 0x60B (NameManager | LifeManager)
    dc = elf.direct_call_sites(0x520D90)
    check(len(dc) == 4 and {elf.fde_of(s)[0] for s in dc} == {0x519100, 0x523DE0}, f"0x520d90 callers {dc}")
    _check_dealloc_sizes(elf, 0x520D90, {0x60})
    check(elf.rel.get(0x9627E0 + 0x18) == 0x520340 and "src/graphwar_name_manager.rs" in elf.fn_src_files(0x519350), "0x519100 NameManager loc")
    check("src/graphwar_life_manager.rs" in elf.fn_src_files(0x454630), "0x454630 LifeManager loc")
    check(by_a[0x520D90]["inner_type_status"] == "closed-icf", "0x520d90 must be closed-icf")
    req_sym(0x520D90, "drop_in_place", "Weak", "GraphwarNameManager", "GraphwarLifeManager")
    req_owner(0x520D90, "0x519100", "0x523de0", "0x45479f")
    req_detail(0x520D90, "0x60", "0x528070", "4 direct calls", "0x519100", "0x523de0")

    # 0x520e70: Weak<RefCell<GraphwarModuleContainer>> (0x48B)
    dc = elf.direct_call_sites(0x520E70)
    check(len(dc) == 40, f"0x520e70 call count {len(dc)} != 40")
    check(not any(0x514000 <= s < 0x516000 for s in dc), "0x520e70 unexpectedly called in graphwar_backend")
    _check_dealloc_sizes(elf, 0x520E70, {0x48})
    req_sym(0x520E70, "drop_in_place", "Weak", "GraphwarModuleContainer")
    req_owner(0x520E70, "40 direct calls", "0x3d61a0", "0x519100")
    req_detail(0x520E70, "0x48", "0x528070", "40 direct calls", "GraphwarModuleContainer")

    # 0x5214b0: Box<dyn FnMut(&GraphwarEvent)>
    dc = elf.direct_call_sites(0x5214B0)
    check(dc == [0x514D04] and elf.fde_of(dc[0])[0] == 0x514B40, f"0x5214b0 caller {dc}")
    check("src/graphwar_backend.rs" in elf.fn_src_files(0x514B40), "0x514b40 backend loc")
    _check_got_targets(elf, 0x5214B0, {0x528070})
    xp.require_mac_sym(0x26F00, "5FnMutTRL0_NtNtCs4Dhs9mO3Qr6_12graphwarrust14graphwar_event13GraphwarEvent")
    req_sym(0x5214B0, "drop_in_place", "Box<dyn", "FnMut", "GraphwarEvent")
    req_owner(0x5214B0, "0x514b40", "0x514d04")
    req_detail(0x5214B0, "0x528070", "0x514d04", "0x514b40", "0x26f00")

    # --- 2. D3 Rc::drop_slow (11 rows) ---
    mgr_specs = [
        # (va, got_slots, rc_sizes, req_gots, weak_callers, mac_addr, mac_sub, sym_tokens)
        (0x524660, [0x9BAE60], {0x90, 0x48}, {0x5248A0, 0x528070}, [(0x3D12C0, 0x9BAE60), (0x3D2C30, 0x9BAE60)], 0x84280, "GraphwarColorManager", ("GraphwarColorManager", "drop_slow")),
        (0x524850, [0x9BBA10], {0x28}, {0x528070}, [], 0x83490, "3VecsEE9drop_slow", ("Vec<i16>", "drop_slow")),
        (0x525530, [0x9BAE90, 0x9BAEA0, 0x9BAEC0], {0x60, 0x48}, {0x5248A0, 0x528070}, [(0x3D1B20, 0x9BAE90), (0x3D1EE0, 0x9BAEA0), (0x3D2430, 0x9BAEC0)], 0x83D20, "GraphwarPlayerManager", ("GraphwarRankManager", "GraphwarSoldierManager", "GraphwarPlayerManager", "drop_slow")),
        (0x525710, [0x9BAE68], {0x58, 0x48}, {0x5248A0, 0x525BD0, 0x528070}, [(0x3D1490, 0x9BAE68)], 0x850A0, "GraphwarLocalPlayerManager", ("GraphwarLocalPlayerManager", "drop_slow")),
        (0x5262D0, [0x9BAED0], {0x38, 0x48}, {0x5248A0, 0x528070}, [(0x3D2990, 0x9BAED0)], 0x83C80, "GraphwarModeManager", ("GraphwarModeManager", "drop_slow")),
        (0x526870, [0x9BABA0], {0x48}, {0x528070}, [], 0x83510, "7HashMapmTNtNtB7_6string6String", ("HashMap<usize", "FnMut", "GraphwarEvent", "drop_slow")),
        (0x526CF0, [0x9BBBB8], set(), {0x528070}, [], 0x83400, "3AnyEL_E9drop_slow", ("dyn core::any::Any", "drop_slow")),
        (0x5271F0, [0x9BAD10], {0x30}, {0x5248A0, 0x43D490, 0x528070}, [(0x3D1760, 0x9BAD10), (0x3D3090, 0x9BAD10)], 0x84F80, "GraphwarPlanePosManager", ("GraphwarPlanePosManager", "drop_slow")),
        (0x5272B0, [0x9BAEB8], {0x60, 0x48}, {0x5248A0, 0x528070}, [(0x3D2340, 0x9BAEB8), (0x3D2DF0, 0x9BAEB8)], 0x850F0, "GraphwarEntityEffectManager", ("GraphwarEntityEffectManager", "drop_slow")),
        (0x5277D0, [0x9BAE98], {0x38, 0x48}, {0x5248A0, 0x43D530, 0x528070}, [(0x3D1C10, 0x9BAE98), (0x3D2ED0, 0x9BAE98)], 0x83E40, "GraphwarTurnManager", ("GraphwarTurnManager", "drop_slow")),
        (0x527930, [0x9BAEB0], {0x98, 0x48}, {0x5248A0, 0x528070}, [(0x3D21B0, 0x9BAEB0), (0x3D2A70, 0x9BAEB0)], 0x85250, "GraphwarServerConnectionHandler", ("GraphwarServerConnectionHandler", "drop_slow")),
    ]
    for va, slots, rc_szs, gots, wcs, mac_a, mac_sub, toks in mgr_specs:
        check(elf.rel_by_target.get(va, []) == slots, f"{va:#x}: GOT slots mismatch {elf.rel_by_target.get(va)}")
        if rc_szs:
            _check_dealloc_sizes(elf, va, rc_szs)
        _check_got_targets(elf, va, gots)
        for wc_va, sl in wcs:
            _check_weak_caller(elf, wc_va, sl)
        xp.require_mac_sym(mac_a, mac_sub)
        req_sym(va, *toks)
        req_owner(va, *(f"{sl:#x}" for sl in slots))
        req_detail(va, *(f"{sl:#x}" for sl in slots), *(f"{sz:#x}" for sz in rc_szs), *(f"{w:#x}" for w, _ in wcs), f"{mac_a:#x}")
    check(len(elf.direct_call_sites(0x525530)) == 0 and by_a[0x525530]["inner_type_status"] == "closed-icf", "0x525530 closed-icf check")
    check("src/graphwar_audio_control.rs" in elf.fn_src_files(0x4BFE10), "0x524850 audio caller check")
    check(0x520213 in elf.got_call_sites(0x9BABA0) and "src/graphwar_backend.rs" in elf.fn_src_files(0x520100), "0x526870 backend caller check")
    check("src/graphwar_module_container.rs" in elf.fn_src_files(0x46C5A0), "0x526cf0 module_container caller check")
    req_detail(0x524850, "0x4bfe10", "src/graphwar_audio_control.rs")
    req_detail(0x526870, "0x485d20", "0x5213b0", "src/graphwar_backend.rs")
    req_detail(0x526CF0, "src/graphwar_module_container.rs")
    # 0x527930 closes fds via libc close
    check(any(elf.sym_rel.get(elf.rip_target(i) or 0) == "close" for i in elf.disasm_fde(0x527930)), "0x527930 missing libc close")
    req_detail(0x527930, "close@GOT")

    # --- 3. D3 runtime / third-party / gdext / math (9 rows) ---
    # 0x528090: __rustc::__rust_alloc_zeroed
    check(elf.rel_by_target.get(0x528090) == [0x9BACD0], "0x528090 GOT mismatch")
    ins090 = elf.disasm_fde(0x528090)
    check(len(ins090) == 1 and ins090[0].mnemonic == "jmp" and ins090[0].operands[0].imm == 0x8F37F0, "0x528090 tail-jmp 0x8f37f0")
    xp.require_mac_sym(0x1963F0, "___rust_alloc_zeroed")
    xp.require_and_sym("__rustc::__rust_alloc_zeroed")
    req_sym(0x528090, "__rustc::__rust_alloc_zeroed")
    req_owner(0x528090, "0x9bacd0")
    req_detail(0x528090, "0x9bacd0", "0x8f37f0", "0x1963f0", "0x4d93fc")

    # 0x73cdc0: MP4E_close
    check(elf.rel_by_target.get(0x73CDC0) == [0x9BC2A8], "0x73cdc0 GOT mismatch")
    d73 = elf.disasm_fde(0x73CDC0)
    check(any(i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == 0x73AFA0 for i in d73), "0x73cdc0 missing mp4e_flush_index")
    check(sum(1 for i in d73 if i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM and elf.plt_map.get(i.operands[0].imm) == "free") >= 5, "0x73cdc0 missing free@PLT")
    xp.require_mac_sym(0x3BF620, "_MP4E_close")
    xp.require_and_sym("MP4E_close")
    req_sym(0x73CDC0, "MP4E_close")
    req_owner(0x73CDC0, "0x9bc2a8", "0x4f0610")
    req_detail(0x73CDC0, "0x9bc2a8", "0x73afa0", "free@PLT", "0x3bf620", "0x6b6d90")

    # 0x73f6c0: flate2::crc::Crc::new
    check(elf.rel_by_target.get(0x73F6C0) == [0x9BAF90], "0x73f6c0 GOT mismatch")
    _check_got_targets(elf, 0x73F6C0, {0x7496A0})
    xp.require_mac_sym(0x3C1C90, "6flate23crcNtB4_3Crc3new")
    req_sym(0x73F6C0, "flate2::crc::Crc::new")
    req_owner(0x73F6C0, "0x9baf90", "0x3d7950")
    req_detail(0x73F6C0, "0x9baf90", "0x7496a0", "0x3c1c90")

    # 0x73f700: flate2::mem::Decompress::new
    check(elf.rel_by_target.get(0x73F700) == [0x9BAF88], "0x73f700 GOT mismatch")
    _check_got_targets(elf, 0x73F700, {0x744E80})
    xp.require_mac_sym(0x3C1520, "6flate23memNtB5_10Decompress3new")
    req_sym(0x73F700, "flate2::mem::Decompress::new")
    req_owner(0x73F700, "0x9baf88", "0x3d7950")
    req_detail(0x73F700, "0x9baf88", "0x744e80", "0x3c1520")

    # 0x73f9d0: <flate2::gz::GzHeader as From<GzHeaderParser>>::from
    check(elf.rel_by_target.get(0x73F9D0) == [0x9BAF80], "0x73f9d0 GOT mismatch")
    _check_dealloc_sizes(elf, 0x73F9D0, {0x18})
    xp.require_mac_sym(0x3C1F00, "6flate22gzNtB5_8GzHeader")
    req_sym(0x73F9D0, "GzHeader", "GzHeaderParser", "from")
    req_owner(0x73F9D0, "0x9baf80", "0x3d7950")
    req_detail(0x73F9D0, "0x9baf80", "0x18", "0x3c1f00")

    # 0x887090: Vector2D<f64>::length (Unicorn bit-exact)
    check(elf.rel_by_target.get(0x887090) == [0x9BACA8], "0x887090 GOT mismatch")
    ubox.run_vector2d_length()
    xp.require_mac_sym(0x4E7C40, "8vector2dINtB5_8Vector2DdE6length")
    xp.require_and_sym("vector2d::Vector2D<f64>::length")
    req_sym(0x887090, "Vector2D<f64>", "length")
    req_owner(0x887090, "0x9baca8", "0x3c2bc0")
    req_detail(0x887090, "0x9baca8", "Unicorn", "0x4e7c40", "0x7ac7b4")

    # 0x8ca920: godot_cell::borrow_state::BorrowState::decrement_mut (Unicorn bit-exact)
    check(elf.rel_by_target.get(0x8CA920) == [0x9BA7E8], "0x8ca920 GOT mismatch")
    ubox.run_decrement_mut()
    xp.require_mac_sym(0x525A50, "10godot_cell12borrow_stateNtB2_11BorrowState13decrement_mut")
    xp.require_and_sym("godot_cell::borrow_state::BorrowState::decrement_mut")
    req_sym(0x8CA920, "BorrowState::decrement_mut")
    req_owner(0x8CA920, "0x9ba7e8", "0x3a2e10")
    req_detail(0x8CA920, "0x9ba7e8", "Unicorn", "0x525a50", "0x7ea0f8")

    # 0x930330: fmodf (Unicorn bit-exact)
    check(elf.rel_by_target.get(0x930330) == [0x9BC110], "0x930330 GOT mismatch")
    ubox.run_fmodf()
    req_sym(0x930330, "fmodf")
    req_owner(0x930330, "0x9bc110", "0x4bfe10")
    req_detail(0x930330, "0x9bc110", "0x930340", "Unicorn")

    # 0x930650: ceil (Unicorn bit-exact)
    check(elf.rel_by_target.get(0x930650) == [0x9BB288], "0x930650 GOT mismatch")
    check(struct.unpack("<d", elf.rd(0x19F570, 8))[0] == 1.0, "0x930650 +1.0 const")
    check(elf.rd(0x19F6F8, 8) == b"\x00\x00\x00\x00\x00\x00\x00\x80", "0x930650 -0.0 const")
    ubox.run_ceil()
    req_sym(0x930650, "ceil")
    req_owner(0x930650, "0x9bb288", "0x3f11e0", "0x4be3e0")
    req_detail(0x930650, "0x9bb288", "0x19f570", "0x19f6f8", "Unicorn")

    # --- 4. D4 targets (14 rows, ALL must have 0 direct calls!) ---
    for a in D4_ADDRS:
        check(len(elf.direct_call_sites(a)) == 0, f"D4 {a:#x} unexpectedly has direct calls")

    # Five 1-byte `ret` vtable drop_in_place targets
    ret_specs = [
        (0x3B7850, [0x952578, 0x952598, 0x9525D8], ["Node", "Window", "CanvasItem"], 0),
        (0x3E6290, [0x954C00, 0x954C60], ["Node", "Control"], 0),
        (0x45E520, [0x957190, 0x957210, 0x957250, 0x957270, 0x9572D0, 0x9572F0, 0x957310, 0x957350, 0x9573B0],
         ["AxisDrawer", "Line2D", "EntityDrawer", "EffectDrawer", "AudioStreamPlayer", "HBoxContainer", "Control", "RichTextLabel", "Sprite2D"], 0),
        (0x4D9D50, [0x95E318, 0x95E340, 0x95E368, 0x95E390, 0x95E3B8, 0x95E3E0, 0x95E558, 0x95E580, 0x95E5A8, 0x95F3A8, 0x95F830, 0x95F870, 0x95F890],
         ["Node", "HBoxContainer", "Control"], 10),
        (0x500FE0, [0x95FB50, 0x95FB78, 0x960FB8, 0x960FD8, 0x960FF8, 0x961038, 0x961058],
         ["Node", "GraphwarButton", "VBoxContainer", "Control", "LineEdit"], 2),
    ]
    for ret_va, expected_vts, expected_gd_classes, expected_fnmut_cnt in ret_specs:
        check(elf.rd(ret_va, 1) == b"\xc3", f"{ret_va:#x} not 1-byte ret")
        check(elf.rel_by_target.get(ret_va, []) == expected_vts, f"{ret_va:#x} vtable slots mismatch")
        check(by_a[ret_va]["ref_mechanism"] == "vtable_drop_slot", f"{ret_va:#x} ref_mech")
        check(by_a[ret_va]["inner_type_status"] == "closed-icf", f"{ret_va:#x} inner_type_status")
        decoded_gd: list[str] = []
        fnmut_cnt = 0
        for vt in expected_vts:
            m0 = elf.rel.get(vt + 0x18)
            check(m0 is not None, f"vt {vt:#x} missing +0x18 method")
            if 0x461190 <= m0 <= 0x461440:
                decoded_gd.append(elf.gd_debug_class_name(m0))
            else:
                check(elf.u64(vt + 8) == 0x18, f"vt {vt:#x} closure size != 0x18")
                fnmut_cnt += 1
        check(decoded_gd == expected_gd_classes, f"{ret_va:#x} Gd classes {decoded_gd} != {expected_gd_classes}")
        check(fnmut_cnt == expected_fnmut_cnt, f"{ret_va:#x} FnMut count {fnmut_cnt} != {expected_fnmut_cnt}")
        req_sym(ret_va, "drop_in_place", *expected_gd_classes)
        req_owner(ret_va, f"{len(expected_vts)} vtable", f"{expected_vts[0]:#x}")
        req_detail(ret_va, "0 direct calls", f"closed {len(expected_vts)} reloc vtables", *expected_gd_classes)
        if expected_fnmut_cnt:
            req_sym(ret_va, f"{expected_fnmut_cnt} Copy-capturing FnMut")
            req_detail(ret_va, f"{expected_fnmut_cnt}")

    # 0x3bb680: ButtonManager Rc closure drop_in_place in vtable 0x951608
    check(elf.rel_by_target.get(0x3BB680) == [0x951608], "0x3bb680 vtable mismatch")
    _check_got_targets(elf, 0x3BB680, {0x524F70})
    _check_dealloc_sizes(elf, 0x524F70, {0x40})
    check(by_a[0x3BB680]["ref_mechanism"] == "vtable_drop_slot", "0x3bb680 ref_mech")
    xp.require_mac_sym(0x83560, "ButtonManagerEE9drop_slow")
    req_sym(0x3BB680, "drop_in_place", "ButtonManager")
    req_owner(0x3BB680, "0x951608", "0x3a2e10")
    req_detail(0x3BB680, "0 direct calls", "0x951608", "0x524f70", "0x40", "0x83560")

    # 0x3bb850: <Result<(), std::io::Error> as Debug>::fmt
    leas = elf.rip_lea_sites(0x3BB850)
    check(leas == [0x3A77D4, 0x3A7B75, 0x3A8584, 0x3A892A], f"0x3bb850 lea sites {leas}")
    _check_got_targets(elf, 0x3BB850, {0x923430})
    check(elf.rel.get(0x952678 + 0x18) == 0x43AC80 and elf.rel.get(0x952698 + 0x18) == 0x45DA50, "0x3bb850 Ok/Err vtables")
    check(by_a[0x3BB850]["ref_mechanism"] == "fmt_argument_fn_ptr", "0x3bb850 ref_mech")
    xp.require_mac_sym(0x1329B0, "6ResultuNtNtNtB7_2io5error5ErrorENtNtB7_3fmt5Debug3fmt")
    req_sym(0x3BB850, "Result<(), std::io::error::Error>", "Debug>::fmt")
    req_owner(0x3BB850, "0x3a5760", "0x3a77d4")
    req_detail(0x3BB850, "0 direct calls", "0x923430", "0x952678", "0x952698", "0x1329b0")

    # 0x43ab90: <&[u8] as Debug>::fmt
    check(elf.rip_lea_sites(0x43AB90) == [0x504208], "0x43ab90 sole lea site 0x504208")
    _check_got_targets(elf, 0x43AB90, {0x9229D0, 0x921FA0})
    check(elf.rel.get(0x954B98 + 0x18) == 0x43AC30, "0x43ab90 u8 Debug vt")
    check(b"src/graphwar_event.rs:1154" in elf.rd(0x1A24B6, 40), "0x5041b0 event loc")
    check(by_a[0x43AB90]["ref_mechanism"] == "fmt_argument_fn_ptr", "0x43ab90 ref_mech")
    xp.require_mac_sym(0xD9060, "3fmtRShNtB6_5Debug3fmt")
    req_sym(0x43AB90, "&[u8]", "Debug>::fmt")
    req_owner(0x43AB90, "0x504208", "0x5041b0")
    req_detail(0x43AB90, "0x504208", "src/graphwar_event.rs:1154", "0x954b98", "0xd9060")

    # 0x43acc0, 0x43adf0, 0x503840: Unicorn deref/dispatch checks + lea sites
    ubox.run_fmt_deref_thunks()
    check(elf.rip_lea_sites(0x43ACC0) == [0x4BF72C], "0x43acc0 sole lea site 0x4bf72c")
    check(b"src/graphwar_audio_control.rs:241:17" in elf.rd(0x1C2CA0, 48), "0x4bf550 dbg! string")
    check(by_a[0x43ACC0]["ref_mechanism"] == "fmt_argument_fn_ptr", "0x43acc0 ref_mech")
    req_sym(0x43ACC0, "&dyn core::fmt::Debug", "Debug>::fmt")
    req_owner(0x43ACC0, "0x4bf72c", "0x4bf550")
    req_detail(0x43ACC0, "0x4bf72c", "src/graphwar_audio_control.rs:241:17", "Unicorn")

    check(elf.rip_lea_sites(0x43ADF0) == [0x4EC9DC], "0x43adf0 sole lea site 0x4ec9dc")
    check(elf.fde_of(0x4EC9DC)[0] == 0x4EC160, "0x4ec9dc inside MathFunction::to_string_recursive 0x4ec160")
    check(elf.rd(0x19F3E0, 8) == bytes.fromhex("c520000070020000"), "0x19f3e0 {:.2} format template")
    check(by_a[0x43ADF0]["ref_mechanism"] == "fmt_argument_fn_ptr", "0x43adf0 ref_mech")
    xp.require_mac_sym(0x5805B0, "5floatdNtB7_7Display3fmt")
    req_sym(0x43ADF0, "&f64", "Display>::fmt")
    req_owner(0x43ADF0, "0x4ec9dc", "0x4ec160")
    req_detail(0x43ADF0, "0x4ec9dc", "0x19f3e0", "0x92de20", "Unicorn", "0x5805b0")
    check("src/math_function.rs" in by_a[0x43ADF0]["src_parity"], "0x43adf0 src_parity check")

    check(len(elf.rip_lea_sites(0x503840)) == 140, "0x503840 expected 140 .text lea sites")
    check(by_a[0x503840]["ref_mechanism"] == "fmt_argument_fn_ptr", "0x503840 ref_mech")
    check(by_a[0x503840]["inner_type_status"] == "partial", "0x503840 must be partial")
    xp.require_mac_sym(0x1796E0, "7NonNull")
    xp.require_and_sym("<core::ptr::non_null::NonNull<T> as core::fmt::Pointer>::fmt", min_count=12)
    req_sym(0x503840, "NonNull", "Pointer>::fmt")
    req_owner(0x503840, "140 .text lea sites", "0x3a4933")
    req_detail(0x503840, "140 .text lea sites", "0x924d00", "Unicorn", "0x46f430", "0x1796e0")

    # 0x43d760: <clap_builder::error::Error as Display>::fmt
    check(elf.rip_lea_sites(0x43D760) == [0x3A2402], "0x43d760 sole lea site 0x3a2402")
    check(b"Failed to parse command line arguments:" in elf.rd(0x1B6AC0, 44), "0x3a22f0 clap msg")
    check(by_a[0x43D760]["ref_mechanism"] == "fmt_argument_fn_ptr", "0x43d760 ref_mech")
    xp.require_mac_sym(0x105CD0, "12clap_builder5errorNtB5_5Error")
    xp.require_and_sym("<clap_builder::error::Error<F> as core::fmt::Display>::fmt")
    req_sym(0x43D760, "clap_builder::error::Error", "Display>::fmt")
    req_owner(0x43D760, "0x3a2402", "0x3a22f0")
    req_detail(0x43D760, "0x3a2402", "0x870110", "0x105cd0", "0x3b0a54")

    # 0x45e320: GLOBAL_LOGGER LocalKey TLS accessor
    check(elf.rel_by_target.get(0x45E320) == [0x955D98], "0x45e320 sole reloc slot 0x955d98")
    check(elf.location_at(0x955DA0) == ("src/graphwar_logger.rs", 44, 64), "0x955da0 logger loc")
    check(0x3A285E in elf.rip_lea_sites(0x955D98), "0x955d98 lea in 0x3a22f0")
    check(by_a[0x45E320]["ref_mechanism"] == "local_key_tls_accessor_slot", "0x45e320 ref_mech")
    xp.require_mac_sym(0x132C10, "15graphwar_logger13GLOBAL_LOGGER")
    req_sym(0x45E320, "GLOBAL_LOGGER")
    req_owner(0x45E320, "0x955d98", "0x3a285e")
    req_detail(0x45E320, "0x955d98", "src/graphwar_logger.rs", "0x4d86a0", "0x132c10")

    # 0x4b9490: REAL-MISSING Linux-only SIGUSR1/SIGUSR2 backtrace signal handler!
    check(elf.rip_lea_sites(0x4B9490) == [0x3A2E2B], "0x4b9490 sole lea site 0x3a2e2b")
    check(elf.fde_of(0x3A2E2B)[0] == 0x3A2E10, "0x3a2e2b inside GraphwarRootNode::ready 0x3a2e10")
    check(elf.sym_rel.get(0x9BA7C0) == "signal", "GOT 0x9ba7c0 must be libc::signal")
    ready_head = "\n".join(f"{i.mnemonic} {i.op_str}" for i in elf.disasm_slice(0x3A2E28, 48))
    check("mov edi, 0xa" in ready_head and "mov edi, 0xc" in ready_head and "call 0x4b8bd0" in ready_head,
          "0x3a2e10 missing signal(10/12, 0x4b9490) before 0x4b8bd0")
    check(b"Signal \xc0\x01\n\x00" in elf.rd(0x1A6299, 14), "0x4b9490 Signal template")
    check(b"Backtrace: \xc0\x01\n\x00" in elf.rd(0x1A2492, 18), "0x4b9490 Backtrace template")
    ubox.run_signal_handler()
    # Cross-platform proof that it is Linux-only (#[cfg(target_os = "linux")])
    for label, blob in (("macOS-x64", xp.mac_x64_raw), ("macOS-arm64", xp.mac_arm_raw), ("Android", xp.and_raw), ("Windows", xp.win_raw)):
        check(b"Backtrace: " not in blob, f"unexpected 'Backtrace: ' in {label}")
    check(by_a[0x4B9490]["ref_mechanism"] == "c_signal_callback_ptr", "0x4b9490 ref_mech")
    check(by_a[0x4B9490]["proposed_cls"] == "real-missing", "0x4b9490 MUST be proposed_cls=real-missing")
    check(by_a[0x4B9490]["category"] == "independent-game-method", "0x4b9490 MUST be independent-game-method")
    req_sym(0x4B9490, "backtracer", "signal_handler", "SIGUSR1", "SIGUSR2")
    req_owner(0x4B9490, "0x3a2e2b", "0x3a2e10", "0x9ba7c0")
    req_detail(0x4B9490, "src/backtracer.rs", "0x3a2e2b", "0x4b8bd0", "0x8f8bc0", "0x50bcc0", "Unicorn")
    check(
        "GAP" in by_a[0x4B9490]["src_parity"]
        and "src/backtracer.rs" in by_a[0x4B9490]["src_parity"]
        and "src/graphwar_root_node.rs" in by_a[0x4B9490]["src_parity"],
        "0x4b9490 src_parity must flag GAP in backtracer.rs & graphwar_root_node.rs",
    )


def run_negative_tests(rows: list[dict[str, str]], elf: LinuxElf, xp: XPlatSyms, ubox: UnicornBox) -> int:
    """Prove guards actively reject corrupted TSVs, including symbol-only swaps."""
    mutations: list[tuple[str, list[dict[str, str]]]] = []

    def clone():
        return [dict(r) for r in rows]

    # 1. Swap ONLY concrete_symbol between two Rc::drop_slow rows (0x524660 <-> 0x527930)
    m = clone()
    i1 = next(i for i, r in enumerate(m) if r["addr"] == "0x524660")
    i2 = next(i for i, r in enumerate(m) if r["addr"] == "0x527930")
    m[i1]["concrete_symbol"], m[i2]["concrete_symbol"] = m[i2]["concrete_symbol"], m[i1]["concrete_symbol"]
    mutations.append(("swap concrete_symbol only: 0x524660 <-> 0x527930", m))

    # 2. Swap ONLY concrete_symbol between two flate2 rows (0x73f6c0 <-> 0x73f700)
    m = clone()
    i1 = next(i for i, r in enumerate(m) if r["addr"] == "0x73f6c0")
    i2 = next(i for i, r in enumerate(m) if r["addr"] == "0x73f700")
    m[i1]["concrete_symbol"], m[i2]["concrete_symbol"] = m[i2]["concrete_symbol"], m[i1]["concrete_symbol"]
    mutations.append(("swap concrete_symbol only: 0x73f6c0 <-> 0x73f700", m))

    # 3. Swap ONLY concrete_symbol between two D4 fmt rows (0x43adf0 <-> 0x503840)
    m = clone()
    i1 = next(i for i, r in enumerate(m) if r["addr"] == "0x43adf0")
    i2 = next(i for i, r in enumerate(m) if r["addr"] == "0x503840")
    m[i1]["concrete_symbol"], m[i2]["concrete_symbol"] = m[i2]["concrete_symbol"], m[i1]["concrete_symbol"]
    mutations.append(("swap concrete_symbol only: 0x43adf0 <-> 0x503840", m))

    # 4. Swap ONLY concrete_symbol between two D4 1B ret rows (0x3b7850 <-> 0x3e6290)
    m = clone()
    i1 = next(i for i, r in enumerate(m) if r["addr"] == "0x3b7850")
    i2 = next(i for i, r in enumerate(m) if r["addr"] == "0x3e6290")
    m[i1]["concrete_symbol"], m[i2]["concrete_symbol"] = m[i2]["concrete_symbol"], m[i1]["concrete_symbol"]
    mutations.append(("swap concrete_symbol only: 0x3b7850 <-> 0x3e6290", m))

    # 5. Downgrade 0x4b9490 from real-missing to na:std-mono
    m = clone()
    i1 = next(i for i, r in enumerate(m) if r["addr"] == "0x4b9490")
    m[i1]["proposed_cls"] = "na:std-mono"
    mutations.append(("downgrade 0x4b9490 real-missing -> na:std-mono", m))

    # 6. Equate D4 lea vtable_drop_slot with direct_call
    m = clone()
    i1 = next(i for i, r in enumerate(m) if r["addr"] == "0x3b7850")
    m[i1]["ref_mechanism"] = "direct_call"
    mutations.append(("misclassify D4 0x3b7850 ref_mechanism -> direct_call", m))

    # 7. Corrupt fde_size on 0x43adf0
    m = clone()
    i1 = next(i for i, r in enumerate(m) if r["addr"] == "0x43adf0")
    m[i1]["fde_size"] = "16"
    mutations.append(("corrupt fde_size on 0x43adf0", m))

    # 8. Drop a row (39 rows)
    mutations.append(("drop last row (39 rows)", clone()[:-1]))

    # 9. Swap ONLY concrete_symbol between 0x4b9490 and 0x43d760
    m = clone()
    i1 = next(i for i, r in enumerate(m) if r["addr"] == "0x4b9490")
    i2 = next(i for i, r in enumerate(m) if r["addr"] == "0x43d760")
    m[i1]["concrete_symbol"], m[i2]["concrete_symbol"] = m[i2]["concrete_symbol"], m[i1]["concrete_symbol"]
    mutations.append(("swap concrete_symbol only: 0x4b9490 <-> 0x43d760", m))

    # 10. Invalid evidence_grade
    m = clone()
    m[0]["evidence_grade"] = "invalid-grade"
    mutations.append(("invalid evidence_grade on 0x520750", m))

    # 11. Swap ONLY evidence_detail between 0x520750 and 0x5207e0
    m = clone()
    i1 = next(i for i, r in enumerate(m) if r["addr"] == "0x520750")
    i2 = next(i for i, r in enumerate(m) if r["addr"] == "0x5207e0")
    m[i1]["evidence_detail"], m[i2]["evidence_detail"] = m[i2]["evidence_detail"], m[i1]["evidence_detail"]
    mutations.append(("swap evidence_detail only: 0x520750 <-> 0x5207e0", m))

    # 12. Replace evidence_detail with completely bogus text on 0x520750
    m = clone()
    i1 = next(i for i, r in enumerate(m) if r["addr"] == "0x520750")
    m[i1]["evidence_detail"] = "COMPLETELY_BOGUS_EVIDENCE_12345"
    mutations.append(("bogus evidence_detail on 0x520750", m))

    # 13. Prefix-preserving bogus evidence_detail on 0x4b9490 (keeps FDE span, drops anchors)
    m = clone()
    i1 = next(i for i, r in enumerate(m) if r["addr"] == "0x4b9490")
    m[i1]["evidence_detail"] = "Linux FDE 0x4b9490..0x4b952b (155B) bogus text without real anchors"
    mutations.append(("prefix-preserving bogus evidence_detail on 0x4b9490", m))

    # 14. Swap ONLY owner_or_caller between 0x524660 and 0x527930
    m = clone()
    i1 = next(i for i, r in enumerate(m) if r["addr"] == "0x524660")
    i2 = next(i for i, r in enumerate(m) if r["addr"] == "0x527930")
    m[i1]["owner_or_caller"], m[i2]["owner_or_caller"] = m[i2]["owner_or_caller"], m[i1]["owner_or_caller"]
    mutations.append(("swap owner_or_caller only: 0x524660 <-> 0x527930", m))

    # 15. Bogus owner_or_caller on 0x43adf0
    m = clone()
    i1 = next(i for i, r in enumerate(m) if r["addr"] == "0x43adf0")
    m[i1]["owner_or_caller"] = "BOGUS_OWNER"
    mutations.append(("bogus owner_or_caller on 0x43adf0", m))

    for label, mutated in mutations:
        rejected = False
        try:
            verify_all_rows(mutated, elf, xp, ubox)
        except VerifyError:
            rejected = True
        check(rejected, f"negative test FAILED to reject: {label}")
    return len(mutations)


def read_tsv(path: Path = TSV_PATH) -> list[dict[str, str]]:
    check(path.is_file(), f"missing TSV {path}")
    with path.open("r", encoding="utf-8", newline="") as fh:
        rd = csv.DictReader(fh, delimiter="\t")
        check(rd.fieldnames == HEADER, f"TSV header mismatch: {rd.fieldnames}")
        return list(rd)


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify Campaign v2 Task D3+D4 (40 targets)")
    ap.add_argument("--check", action="store_true", help="Verify TSV against binaries, Unicorn, and negative tests")
    ap.add_argument("--tsv", type=Path, default=TSV_PATH, help="Optional alternate TSV path to verify")
    args = ap.parse_args()

    ref = find_reference_dir()
    elf = LinuxElf(find_linux_so(ref))
    xp = XPlatSyms(ref)
    ubox = UnicornBox(elf)

    rows = read_tsv(args.tsv)
    verify_all_rows(rows, elf, xp, ubox)
    neg_cnt = run_negative_tests(rows, elf, xp, ubox)
    by_cls = collections.Counter(r["proposed_cls"] for r in rows)
    by_grade = collections.Counter(r["evidence_grade"] for r in rows)
    print(
        f"PASS v2_task_d34_calls_lea: 40/40 rows verified (26 D3 + 14 D4), "
        f"classes={dict(sorted(by_cls.items()))}, grades={dict(sorted(by_grade.items()))}, "
        f"negative_tests={neg_cnt}/{neg_cnt} rejected"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
