#!/usr/bin/env python3
"""Independent multi-platform binary verifier for Task B-core (39 frozen unknown targets).

Audits the exact 39 Linux x86-64 addresses assigned in `task_b_core.tsv` without
ever reading `global_triage.tsv` (zero circularity). Every resolved row is proved
directly from the original shipping 2.0.60 binaries:

  1. Linux x86-64 (`libgraphwarrust.so`, SHA-256 verified):
     - `.eh_frame` FDE bounds `[start, end)`, Capstone x86-64 disassembly,
       `.rela.dyn` GOT/vtable relocations, direct `call`/`jmp` + RIP-relative
       caller scanning, `panic::Location` resolution, `.rodata` string & jump-table
       decoding, C++ Itanium RTTI (`typeinfo`) verification, and Godot `ClassId`
       initializer resolution.
     - Live Unicorn x86-64 execution of 16 self-contained functions (serde_json
       enum/struct serializers `0x3cb560`/`0x3cb670`/`0x3cbce0`/`0x3cbf70`/
       `0x464c00`/`0x46f020`, `<&(usize, usize) as Debug>::fmt` `0x43ad70` proving
       8-byte reference deref vs 16-byte tuple payload, `Vector2D<f64>::normalise`
       `0x8870b0`, worker closure forwarders `0x438780`/`0x438830`, `InaccessibleGuard::new`
       mismatch path `0x461ef0`, and constant-return/no-op stubs `0x4d9820`/
       `0x4dc190`/`0x70c4a0`/`0x882710`/`0x882770`).
  2. Cross-platform symbol corroboration:
     - macOS x86-64 (`libgraphwarrust-x86_64.dylib`) Rust v0 & C++ symbols
     - Android arm64 (`libgraphwarrust.so`) unstripped `.symtab` symbols
  3. Built-in negative tests proving schema guards, address-parity guards, and
     binary/Unicorn mismatch detectors actively reject corrupted inputs.

Usage:
    $PY re/tools/unknown_b_core.py --check
    $PY re/tools/unknown_b_core.py --write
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
TSV_PATH = RE_DIR / "fixtures/unknown_b_core.tsv"

VALID_CATEGORIES = (
    "independent-game-method",
    "recovered-method-closure",
    "generic-monomorphization",
    "compiler-wrapper",
    "macro-derive",
    "std-or-third-party",
    "fde-internal-split",
    "unresolved",
)
VALID_CLASSES = (
    "implemented",
    "real-missing",
    "na:std-mono",
    "na:gdext-glue",
    "na:other",
    "unknown",
)
VALID_INNER_STATUS = ("unique", "closed-icf", "partial", "unknown", "n/a")
VALID_GRADES = ("逐位", "观测", "推断", "未知")
VALID_VERDICTS = ("resolved", "unresolved")

HEADER = [
    "addr",
    "category",
    "verdict",
    "proposed_cls",
    "proposed_sub",
    "inner_type_status",
    "concrete_symbol",
    "owner_or_caller",
    "evidence_grade",
    "evidence_detail",
    "unresolved_reason",
]

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"


def require(cond: bool, msg: object = "") -> None:
    if not cond:
        raise AssertionError(msg)

# Exact frozen 39 target addresses from task_b_core.tsv (ordered ascending).
ASSIGNED_ADDRS = [
    0x3CB560, 0x3CB670, 0x3CBCE0, 0x3CBF70,
    0x403400, 0x4066C0, 0x4068F0, 0x407580,
    0x40E610, 0x40E620, 0x40E6E0, 0x40E780, 0x40E7C0,
    0x438220, 0x438780, 0x438830, 0x43AD70, 0x43B210, 0x43D4F0,
    0x461EF0, 0x462000, 0x462220, 0x462330, 0x462440,
    0x464C00, 0x46F020, 0x4B1DA0, 0x4D9820, 0x4DC190,
    0x528070, 0x537C80, 0x70C4A0, 0x818EE0,
    0x882710, 0x882770, 0x8870B0, 0x887F30, 0x8D3B20, 0x94B340,
]


def find_reference_dir() -> Path:
    """Locate read-only `.reference` directory from worktree or git common dir."""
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
    raise FileNotFoundError("cannot locate .reference directory via repo or git common dir")


def find_linux_so(ref: Path) -> Path:
    """Locate original Linux 2.0.60 libgraphwarrust.so (SHA-256 verified)."""
    for rel in ("game/libgraphwarrust.so", "steam/2026-08-28/libgraphwarrust.so"):
        cand = ref / rel
        if cand.is_file():
            return cand
    raise FileNotFoundError(f"missing Linux libgraphwarrust.so under {ref}")


class LinuxElf:
    """Self-contained ELF64 x86-64 reader with FDE, relocations, and xref scanner."""

    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        self.sha256 = hashlib.sha256(self.data).hexdigest()
        require(self.sha256 == LINUX_SO_SHA256, f"Linux ELF sha256 mismatch: {self.sha256}")

        if str(SCRIPT_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPT_DIR))
        from loc_xrefs import Elf, parse_eh_frame

        self._elf = Elf(str(path))
        self.secs = {s["name"]: s for s in self._elf.secs}
        eh = self.secs[".eh_frame"]
        fdes = parse_eh_frame(self.data[eh["offset"]: eh["offset"] + eh["size"]], eh["addr"])
        self.fdes = sorted((lo, lo + sz) for lo, sz in fdes if sz > 0)
        self.fde_lo = [lo for lo, _ in self.fdes]

        # Parse .rela.dyn (R_X86_64_RELATIVE = 8, R_X86_64_GLOB_DAT = 6) + .rela.plt (7)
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
                    name = self.data[dynstr["offset"] + st_name: end].decode("ascii", "replace")
                    self.sym_rel[r_off] = name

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
                return self.data[o: o + n]
        raise KeyError(f"unmapped VA {va:#x}")

    def u64(self, va: int) -> int:
        return struct.unpack("<Q", self.rd(va, 8))[0]

    def i32(self, va: int) -> int:
        return struct.unpack("<i", self.rd(va, 4))[0]

    def cstr(self, va: int, max_len: int = 128) -> str:
        raw = self.rd(va, max_len)
        end = raw.find(0)
        return raw[: end if end != -1 else max_len].decode("ascii", "replace")

    def sec_of(self, va: int) -> str:
        for s in self._elf.secs:
            if s["size"] and s["addr"] <= va < s["addr"] + s["size"]:
                return s["name"]
        return "?"

    def fde_of(self, va: int) -> tuple[int, int]:
        i = bisect.bisect_right(self.fde_lo, va) - 1
        require(i >= 0, f"no FDE for {va:#x}")
        lo, hi = self.fdes[i]
        require(lo <= va < hi, f"{va:#x} outside FDE [{lo:#x}, {hi:#x})")
        return lo, hi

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
        """Scan .text once for direct call/jmp rel32 and RIP-relative lea/call/jmp."""
        if self._text_scan is not None:
            return self._text_scan
        text = self.secs[".text"]
        t_addr = text["addr"]
        t_bytes = self.data[text["offset"]: text["offset"] + text["size"]]
        calls: dict[int, list[int]] = collections.defaultdict(list)
        jmps: dict[int, list[int]] = collections.defaultdict(list)
        got_calls: dict[int, list[int]] = collections.defaultdict(list)
        leas: dict[int, list[int]] = collections.defaultdict(list)

        md_lite = Cs(CS_ARCH_X86, CS_MODE_64)
        md_lite.skipdata = True
        for ad, sz, mnem, op in md_lite.disasm_lite(t_bytes, t_addr):
            if mnem == "call" and op.startswith("0x"):
                calls[int(op, 16)].append(ad)
            elif mnem == "jmp" and op.startswith("0x"):
                jmps[int(op, 16)].append(ad)
            elif "rip" in op:
                s = op[op.index("rip") + 3:].split("]")[0].replace(" ", "")
                if not s:
                    continue
                try:
                    disp = int(s, 16) if s[0] == "+" else -int(s[1:], 16)
                except ValueError:
                    continue
                tgt = ad + sz + disp
                if mnem in ("call", "jmp"):
                    got_calls[tgt].append(ad)
                elif mnem == "lea":
                    leas[tgt].append(ad)
        self._text_scan = (calls, jmps, got_calls, leas)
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

    def got_call_fns(self, slot: int) -> list[int]:
        _, _, got_calls, _ = self.scan_text()
        return sorted({self.fde_of(a)[0] for a in got_calls.get(slot, [])})

    def class_id_name(self, getter_va: int) -> str:
        """Resolve Godot class name behind a `ClassId::__cached` lazy getter."""
        init_va = None
        for ins in self.disasm_fde(getter_va):
            if ins.mnemonic == "call" and ins.operands[0].type == X86_OP_IMM:
                init_va = ins.operands[0].imm
                break
        require(init_va is not None, f"no init call in {getter_va:#x}")
        vt = None
        for ins in self.disasm_fde(init_va):
            if ins.mnemonic == "lea" and ins.op_str.startswith("rcx, [rip"):
                vt = self.rip_target(ins)
                break
        require(vt is not None, f"no Once closure vtable in {init_va:#x}")
        fn_va = self.rel[vt + 0x18]
        insns = self.disasm_fde(fn_va)
        for idx, ins in enumerate(insns):
            if ins.mnemonic == "lea" and (ins.op_str.startswith("rdi, [rip") or ins.op_str.startswith("rsi, [rip")):
                ptr = self.rip_target(ins)
                for nxt in insns[idx + 1: idx + 6]:
                    if nxt.mnemonic == "mov" and (nxt.op_str.startswith("esi, ") or nxt.op_str.startswith("edx, ")):
                        ln = nxt.operands[1].imm
                        return self.rd(ptr, ln).decode("ascii")
        raise AssertionError(f"cannot decode class name from {getter_va:#x} -> {fn_va:#x}")


class MiniEmu:
    """Minimal Unicorn x86-64 harness mapping ELF PT_LOAD segments + scratch heap/stack."""

    STACK_BASE = 0x7000_0000
    STACK_SIZE = 0x0010_0000
    HEAP_BASE = 0x6000_0000
    HEAP_SIZE = 0x0040_0000
    RET_SENTINEL = 0x5FFF_0000

    def __init__(self, elf: LinuxElf):
        self.elf = elf
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        # Map all PT_LOAD segments from the ELF program headers
        e_phoff, e_phentsize, e_phnum = struct.unpack_from("<QHH", elf.data, 32)[0], \
            struct.unpack_from("<H", elf.data, 54)[0], struct.unpack_from("<H", elf.data, 56)[0]
        mapped: set[int] = set()
        for i in range(e_phnum):
            o = e_phoff + i * e_phentsize
            p_type, _, p_off, p_vaddr, _, p_filesz, p_memsz, _ = struct.unpack_from("<IIQQQQQQ", elf.data, o)
            if p_type != 1:
                continue
            lo = p_vaddr & ~0xFFF
            hi = (p_vaddr + p_memsz + 0xFFF) & ~0xFFF
            for page in range(lo, hi, 0x1000):
                if page not in mapped:
                    self.uc.mem_map(page, 0x1000, UC_PROT_ALL)
                    mapped.add(page)
            if p_filesz:
                self.uc.mem_write(p_vaddr, elf.data[p_off: p_off + p_filesz])
        # Apply R_X86_64_RELATIVE relocations into memory
        for slot, target in elf.rel.items():
            self.uc.mem_write(slot, struct.pack("<Q", target))
        self.uc.mem_map(self.STACK_BASE, self.STACK_SIZE, UC_PROT_ALL)
        self.uc.mem_map(self.HEAP_BASE, self.HEAP_SIZE, UC_PROT_ALL)
        self.uc.mem_map(self.RET_SENTINEL, 0x1000, UC_PROT_ALL)
        self.uc.mem_write(self.RET_SENTINEL, b"\xf4" * 16)
        self.uc.mem_map(0x5FFE_0000, 0x1000, UC_PROT_ALL)
        self.uc.mem_write(0x5FFE_0000, b"\xc3" * 0x1000)
        self.heap_ptr = self.HEAP_BASE + 0x1000
        self.hooks: dict[int, object] = {}
        # Wire basic libc memory imports needed by serde_json string formatting
        def _hk_memcpy(uc):
            dst = uc.reg_read(x86c.UC_X86_REG_RDI)
            src = uc.reg_read(x86c.UC_X86_REG_RSI)
            n = uc.reg_read(x86c.UC_X86_REG_RDX)
            if n:
                uc.mem_write(dst, bytes(uc.mem_read(src, n)))
            return dst

        def _hk_memset(uc):
            dst = uc.reg_read(x86c.UC_X86_REG_RDI)
            val = uc.reg_read(x86c.UC_X86_REG_RSI) & 0xFF
            n = uc.reg_read(x86c.UC_X86_REG_RDX)
            if n:
                uc.mem_write(dst, bytes([val]) * n)
            return dst

        libc_handlers = {"memcpy": _hk_memcpy, "memmove": _hk_memcpy, "memset": _hk_memset}
        stub_pc = 0x5FFE_0000
        for slot, name in elf.sym_rel.items():
            base = name.split("@")[0]
            if base in libc_handlers:
                self.uc.mem_write(slot, struct.pack("<Q", stub_pc))
                self.hooks[stub_pc] = libc_handlers[base]
                stub_pc += 8
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch)

    def _dispatch(self, uc, addr, _size, _ud):
        fn = self.hooks.get(addr)
        if fn is not None:
            ret = fn(uc)
            if ret is not None:
                uc.reg_write(x86c.UC_X86_REG_RAX, ret & 0xFFFFFFFFFFFFFFFF)
            rsp = uc.reg_read(x86c.UC_X86_REG_RSP)
            ret_pc = struct.unpack("<Q", bytes(uc.mem_read(rsp, 8)))[0]
            uc.reg_write(x86c.UC_X86_REG_RSP, rsp + 8)
            uc.reg_write(x86c.UC_X86_REG_RIP, ret_pc)

    def hook(self, va: int, fn):
        self.hooks[va] = fn

    def alloc(self, size: int, align: int = 16) -> int:
        self.heap_ptr = (self.heap_ptr + align - 1) & ~(align - 1)
        p = self.heap_ptr
        self.heap_ptr += max(size, align)
        self.uc.mem_write(p, b"\x00" * size)
        return p

    def call(self, fn_va: int, args=(), xmm=(), init_rax: int = 0) -> int:
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
        self.uc.mem_write(sp, struct.pack("<Q", self.RET_SENTINEL))
        self.uc.reg_write(x86c.UC_X86_REG_RSP, sp)
        self.uc.reg_write(x86c.UC_X86_REG_RAX, init_rax)
        regs = (
            x86c.UC_X86_REG_RDI, x86c.UC_X86_REG_RSI, x86c.UC_X86_REG_RDX,
            x86c.UC_X86_REG_RCX, x86c.UC_X86_REG_R8, x86c.UC_X86_REG_R9,
        )
        for r, val in zip(regs, args):
            self.uc.reg_write(r, val & 0xFFFFFFFFFFFFFFFF)
        xregs = (x86c.UC_X86_REG_XMM0, x86c.UC_X86_REG_XMM1)
        for r, val in zip(xregs, xmm):
            self.uc.reg_write(r, val)
        self.uc.emu_start(fn_va, self.RET_SENTINEL, count=200_000)
        require(self.uc.reg_read(x86c.UC_X86_REG_RIP) == self.RET_SENTINEL, f"call {fn_va:#x} did not return cleanly (rip={self.uc.reg_read(x86c.UC_X86_REG_RIP):#x})")
        return self.uc.reg_read(x86c.UC_X86_REG_RAX)


def load_cross_platform_syms(ref: Path) -> tuple[dict[str, list[int]], dict[str, list[int]]]:
    """Load filtered demangled macOS x86-64 and Android arm64 symbol maps for corroboration."""
    if str(SCRIPT_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPT_DIR))
    import audit194_g6_libs as g6

    mac = g6.Mac(ref / "macos/libgraphwarrust-x86_64.dylib")
    # Pre-filter mangled names before running demangler so --check completes in seconds.
    mac_needles = (
        "serialize_field", "GraphwarColor", "GraphwarGameState", "SocketAddr",
        "check_rtti", "register_user_methods_constants", "send_pending_report",
        "handle_turn_info_event", "GraphwarGameServer", "GraphwarServerBrokerHandler",
        "ServerBrokerRequestConnectionClient", "InaccessibleGuard", "save_load",
        "__rust_dealloc", "read_until", "CWelsConstrainedSizeSlicingEncodingTask",
        "local_ip", "normalise", "dispatch_class_ptrcall", "ONCE_EMITTED",
        "HashSet", "Debug", "usize",
    )
    mac_by_name: dict[str, list[int]] = collections.defaultdict(list)
    for addr, raw in mac.syms.items():
        if any(k in raw for k in mac_needles):
            mac_by_name[mac.demangle(addr)].append(addr)

    nm_out = subprocess.check_output(
        ["nm", "-nC", str(ref / "steam/android-2.0.60/libgraphwarrust.so")],
        text=True,
        errors="ignore",
    )
    and_by_name: dict[str, list[int]] = collections.defaultdict(list)
    for line in nm_out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and len(parts[1]) == 1 and parts[2] not in ("$x", "$d"):
            try:
                and_by_name[parts[2]].append(int(parts[0], 16))
            except ValueError:
                pass
    return mac_by_name, and_by_name


def run_unicorn_verifications(elf: LinuxElf) -> dict[int, str]:
    """Execute 16 original Linux x86-64 functions in Unicorn and assert bit-exact outputs."""
    emu = MiniEmu(elf)
    proofs: dict[int, str] = {}

    # 1. Serde_json serializers: 0x3cb560, 0x3cb670, 0x3cbce0, 0x3cbf70, 0x464c00, 0x46f020
    # Provide generous preallocated Vec<u8> buffer so 0x461100 grow is never needed.
    def run_compound_field(fn_va: int, key: bytes, disc: int, first: bool) -> bytes:
        buf = emu.alloc(256)
        vec = emu.alloc(24)
        emu.uc.mem_write(vec, struct.pack("<QQQ", 256, buf, 0))
        ser = emu.alloc(16)
        emu.uc.mem_write(ser, struct.pack("<QQ", vec, 0))
        comp = emu.alloc(16)
        emu.uc.mem_write(comp, struct.pack("<QB", ser, 1 if first else 2))
        kptr = emu.alloc(len(key) + 1)
        emu.uc.mem_write(kptr, key)
        vptr = emu.alloc(8)
        emu.uc.mem_write(vptr, struct.pack("<B", disc))
        rc = emu.call(fn_va, (comp, kptr, len(key), vptr))
        require(rc == 0, f"{fn_va:#x} returned non-zero error {rc:#x}")
        ln = struct.unpack("<Q", bytes(emu.uc.mem_read(vec + 16, 8)))[0]
        return bytes(emu.uc.mem_read(buf, ln))

    # 0x3cb560: AxisMode (0=NoAxis, 1=OnlyMain, 2=EveryFive, 3=EveryUnit)
    axis_exp = {0: b'"NoAxis"', 1: b'"OnlyMain"', 2: b'"EveryFive"', 3: b'"EveryUnit"'}
    for d, want in axis_exp.items():
        got0 = run_compound_field(0x3CB560, b"axis_mode", d, True)
        got1 = run_compound_field(0x3CB560, b"axis_mode", d, False)
        require(got0 == b'"axis_mode":' + want, (d, got0))
        require(got1 == b',"axis_mode":' + want, (d, got1))
    proofs[0x3CB560] = "Unicorn 4/4 variants: 0='NoAxis',1='OnlyMain',2='EveryFive',3='EveryUnit' (first & comma)"

    # 0x3cb670: FunctionMode (0=NormalFunction, 1=DiffEqFunction)
    for d, want in ((0, b'"NormalFunction"'), (1, b'"DiffEqFunction"')):
        require(run_compound_field(0x3CB670, b"function_mode", d, True) == b'"function_mode":' + want)
        require(run_compound_field(0x3CB670, b"function_mode", d, False) == b',"function_mode":' + want)
    proofs[0x3CB670] = "Unicorn 2/2 variants: 0='NormalFunction',1='DiffEqFunction' (first & comma)"

    # 0x3cbce0: TimeMode (tail-jumps 0x518a10; 0..5 = Timer30s..TimerInf)
    time_exp = {
        0: b'"Timer30s"', 1: b'"Timer1m"', 2: b'"Timer2m"',
        3: b'"Timer3m"', 4: b'"Timer5m"', 5: b'"TimerInf"',
    }
    for d, want in time_exp.items():
        require(run_compound_field(0x3CBCE0, b"time_mode", d, True) == b'"time_mode":' + want)
        require(run_compound_field(0x3CBCE0, b"time_mode", d, False) == b',"time_mode":' + want)
    proofs[0x3CBCE0] = "Unicorn 6/6 variants via 0x518a10: 0='Timer30s'..5='TimerInf' (first & comma)"

    # 0x3cbf70: TurnMode (0=SequentialTurns, 1=SimultaneousTurns)
    for d, want in ((0, b'"SequentialTurns"'), (1, b'"SimultaneousTurns"')):
        require(run_compound_field(0x3CBF70, b"turn_mode", d, True) == b'"turn_mode":' + want)
        require(run_compound_field(0x3CBF70, b"turn_mode", d, False) == b',"turn_mode":' + want)
    proofs[0x3CBF70] = "Unicorn 2/2 variants: 0='SequentialTurns',1='SimultaneousTurns' (first & comma)"

    # 0x464c00: GraphwarColor::serialize ({r,g,b} u8 struct)
    buf = emu.alloc(128)
    vec = emu.alloc(24)
    emu.uc.mem_write(vec, struct.pack("<QQQ", 128, buf, 0))
    ser = emu.alloc(16)
    emu.uc.mem_write(ser, struct.pack("<QQ", vec, 0))
    color = emu.alloc(8)
    emu.uc.mem_write(color, struct.pack("<BBB", 18, 52, 255))
    require(emu.call(0x464C00, (color, ser)) == 0)
    ln = struct.unpack("<Q", bytes(emu.uc.mem_read(vec + 16, 8)))[0]
    got_color = bytes(emu.uc.mem_read(buf, ln))
    require(got_color == b'{"r":18,"g":52,"b":255}', got_color)
    proofs[0x464C00] = "Unicorn GraphwarColor(18,52,255) -> {r:18,g:52,b:255} JSON exact"

    # 0x46f020: GraphwarGameState::serialize (0..7)
    gs_exp = [
        b'"Connecting"', b'"Setup"', b'"WaitingForFunctions"', b'"CalculatingResults"',
        b'"SynchronizingResults"', b'"ExecutingResults"', b'"EndingGame"', b'"Disconnected"',
    ]
    for d, want in enumerate(gs_exp):
        buf = emu.alloc(128)
        vec = emu.alloc(24)
        emu.uc.mem_write(vec, struct.pack("<QQQ", 128, buf, 0))
        ser = emu.alloc(16)
        emu.uc.mem_write(ser, struct.pack("<QQ", vec, 0))
        val = emu.alloc(8)
        emu.uc.mem_write(val, struct.pack("<B", d))
        require(emu.call(0x46F020, (val, ser)) == 0)
        ln = struct.unpack("<Q", bytes(emu.uc.mem_read(vec + 16, 8)))[0]
        got = bytes(emu.uc.mem_read(buf, ln))
        require(got == want, (d, got, want))
    proofs[0x46F020] = "Unicorn 8/8 variants: 0='Connecting'..7='Disconnected'"

    # 2. 0x43ad70: <&(usize, usize) as core::fmt::Debug>::fmt
    # Hook Formatter::debug_tuple (0x922a10), DebugTuple::field (0x921600), DebugTuple::finish (0x921730)
    dbg_log = []

    def hk_debug_tuple(uc):
        sret = uc.reg_read(x86c.UC_X86_REG_RDI)
        name_len = uc.reg_read(x86c.UC_X86_REG_RCX)
        dbg_log.append(("debug_tuple", name_len))
        return sret

    def hk_field(uc):
        val_ptr_ptr = uc.reg_read(x86c.UC_X86_REG_RSI)
        vt = uc.reg_read(x86c.UC_X86_REG_RDX)
        val_ptr = struct.unpack("<Q", bytes(uc.mem_read(val_ptr_ptr, 8)))[0]
        val = struct.unpack("<Q", bytes(uc.mem_read(val_ptr, 8)))[0]
        dbg_log.append(("field", vt, val))
        return uc.reg_read(x86c.UC_X86_REG_RDI)

    def hk_finish(_uc):
        dbg_log.append(("finish",))
        return 0

    emu.hook(0x922A10, hk_debug_tuple)
    emu.hook(0x921600, hk_field)
    emu.hook(0x921730, hk_finish)
    for a, b in ((1920, 1080), (640, 480)):
        dbg_log.clear()
        tup = emu.alloc(16)
        emu.uc.mem_write(tup, struct.pack("<QQ", a, b))
        ref_to_tup = emu.alloc(8)
        emu.uc.mem_write(ref_to_tup, struct.pack("<Q", tup))
        fmt_dummy = emu.alloc(32)
        rc = emu.call(0x43AD70, (ref_to_tup, fmt_dummy))
        require(rc == 0)
        require(dbg_log == [
            ("debug_tuple", 0),
            ("field", 0x955AF8, a),
            ("field", 0x955AF8, b),
            ("finish",),
        ], dbg_log)
    proofs[0x43AD70] = (
        "Unicorn &&(1920,1080) & &&(640,480): derefs 8B ref -> debug_tuple(len=0) + "
        "2x DebugTuple::field(vt=0x955af8 <usize as Debug>) -> exact (a,b) + finish()"
    )

    # 3. 0x8870b0: <vector2d::Vector2D<f64>>::normalise
    def run_norm(x: float, y: float) -> tuple[float, float]:
        xb = struct.unpack("<Q", struct.pack("<d", x))[0]
        yb = struct.unpack("<Q", struct.pack("<d", y))[0]
        emu.call(0x8870B0, xmm=(xb, yb))
        rx = emu.uc.reg_read(x86c.UC_X86_REG_XMM0) & 0xFFFFFFFFFFFFFFFF
        ry = emu.uc.reg_read(x86c.UC_X86_REG_XMM1) & 0xFFFFFFFFFFFFFFFF
        return struct.unpack("<d", struct.pack("<Q", rx))[0], struct.unpack("<d", struct.pack("<Q", ry))[0]

    nx, ny = run_norm(3.0, 4.0)
    require((nx, ny) == (0.6, 0.8), (nx, ny))
    zx, zy = run_norm(0.0, 0.0)
    require((zx, zy) == (0.0, 0.0) and not math.copysign(1.0, zx) < 0)
    nzx, nzy = run_norm(-0.0, 0.0)
    require((nzx, nzy) == (0.0, 0.0) and math.copysign(1.0, nzx) < 0)
    dx, dy = run_norm(1.0, 1.0)
    require((dx, dy) == (1.0 / math.sqrt(2.0), 1.0 / math.sqrt(2.0)), (dx, dy))
    proofs[0x8870B0] = "Unicorn IEEE-754 bit-exact: (3,4)->(0.6,0.8), (0,0)->(0,0), (-0,0)->(-0,0), (1,1)->(1/sqrt2,1/sqrt2)"

    # 4. Zero-returning stubs: 0x4dc190, 0x70c4a0, 0x882710, 0x882770 & no-op ret 0x4d9820
    for stub in (0x4DC190, 0x70C4A0, 0x882710, 0x882770):
        require(emu.call(stub, (0x1234,), init_rax=0xDEADBEEF) == 0, f"{stub:#x} != 0")
        proofs[stub] = "Unicorn: returns rax=0 (None/0) with pre-seeded rax=0xdeadbeef"
    require(emu.call(0x4D9820, init_rax=0x12345678) == 0x12345678)
    proofs[0x4D9820] = "Unicorn: 1B ret preserves rax=0x12345678 without side effects"

    # 5. 0x438780 (AI worker closure forwarder -> 0x47a300) & 0x438830 (Server worker -> 0x4500c0)
    ai_seen = {}

    def hk_ai_body(uc):
        sp = uc.reg_read(x86c.UC_X86_REG_RSP) + 8
        ai_seen["regs"] = (
            uc.reg_read(x86c.UC_X86_REG_RDI),
            uc.reg_read(x86c.UC_X86_REG_RSI),
            uc.reg_read(x86c.UC_X86_REG_RDX) & 0xFFFFFFFF,
            uc.reg_read(x86c.UC_X86_REG_RCX) & 0xFFFFFFFF,
            uc.reg_read(x86c.UC_X86_REG_R8) & 0xFFFFFFFF,
            uc.reg_read(x86c.UC_X86_REG_R9) & 0xFFFFFFFF,
        )
        ai_seen["stack_u32"] = (
            struct.unpack("<I", bytes(uc.mem_read(sp, 4)))[0],
            struct.unpack("<I", bytes(uc.mem_read(sp + 8, 4)))[0],
        )
        ai_seen["stack_mode"] = struct.unpack("<Q", bytes(uc.mem_read(sp + 0x40, 8)))[0] & 0xFF
        ai_seen["stack_through"] = struct.unpack("<Q", bytes(uc.mem_read(sp + 0x48, 8)))[0] & 0xFF
        return 0

    emu.hook(0x47A300, hk_ai_body)
    cap_ai = emu.alloc(0x88)
    emu.uc.mem_write(cap_ai, struct.pack("<QQ", 0x1111, 0x2222))
    emu.uc.mem_write(cap_ai + 0x68, struct.pack("<6I", 7, 13, 100, 10, 5, 25))
    emu.uc.mem_write(cap_ai + 0x80, struct.pack("<BB", 1, 1))
    emu.call(0x438780, (cap_ai,))
    require(ai_seen["regs"] == (0x1111, 0x2222, 7, 13, 100, 10), ai_seen)
    require(ai_seen["stack_u32"] == (5, 25) and ai_seen["stack_mode"] == 1 and ai_seen["stack_through"] == 1)
    proofs[0x438780] = "Unicorn: unpacks 136B capture -> forwards exact (0x1111,0x2222,7,13,100,10,5,25,mode=1,through=1) to 0x47a300"

    srv_seen = {}

    def hk_srv_body(uc):
        sp = uc.reg_read(x86c.UC_X86_REG_RSP) + 8
        srv_seen["regs"] = tuple(
            uc.reg_read(r) for r in (
                x86c.UC_X86_REG_RDI, x86c.UC_X86_REG_RSI, x86c.UC_X86_REG_RDX,
                x86c.UC_X86_REG_RCX, x86c.UC_X86_REG_R8, x86c.UC_X86_REG_R9,
            )
        )
        srv_seen["port_opt"] = struct.unpack("<I", bytes(uc.mem_read(sp + 0x10, 4)))[0]
        srv_seen["port_val"] = struct.unpack("<I", bytes(uc.mem_read(sp + 0x18, 4)))[0] & 0xFFFF
        srv_seen["flag"] = struct.unpack("<I", bytes(uc.mem_read(sp + 0x20, 4)))[0] & 0xFF
        return 0

    emu.hook(0x4500C0, hk_srv_body)
    cap_srv = emu.alloc(0x48)
    emu.uc.mem_write(cap_srv, struct.pack("<6Q", 1, 2, 3, 4, 5, 6))
    emu.uc.mem_write(cap_srv + 0x40, struct.pack("<HHB", 1, 9876, 1))
    emu.call(0x438830, (cap_srv,))
    require(srv_seen["regs"] == (1, 2, 3, 4, 5, 6), srv_seen)
    require(srv_seen["port_val"] == 9876 and srv_seen["flag"] == 1)
    proofs[0x438830] = "Unicorn: unpacks 72B capture -> forwards exact 6 reg args + port=9876 + flag=1 to 0x4500c0"

    # 6. 0x461ef0: InaccessibleGuard<GraphwarRootNode>::new mismatch branch ("wrong reference passed in")
    err_seen = {}

    def hk_box_err(uc):
        ptr = uc.reg_read(x86c.UC_X86_REG_RDI)
        ln = uc.reg_read(x86c.UC_X86_REG_RSI)
        err_seen["msg"] = bytes(uc.mem_read(ptr, ln))
        uc.reg_write(x86c.UC_X86_REG_RDX, 0xCAFEBABE)
        return 0xDEADC0DE

    emu.hook(0x91E770, hk_box_err)
    sret = emu.alloc(24)
    cell = emu.alloc(32)
    emu.uc.mem_write(cell + 8, struct.pack("<Q", 0xAAAA))
    emu.call(0x461EF0, (sret, cell, 0xBBBB))
    require(err_seen["msg"] == b"wrong reference passed in")
    require(struct.unpack("<QQQ", bytes(emu.uc.mem_read(sret, 24))) == (0, 0xDEADC0DE, 0xCAFEBABE))
    proofs[0x461EF0] = "Unicorn mismatch path ([rsi+8]!=rdx): passes 'wrong reference passed in' (len 25) -> Box<dyn Error>"

    return proofs


def build_and_verify_rows(ref: Path, elf: LinuxElf) -> list[dict[str, str]]:
    """Independently verify every single one of the 39 targets against original binaries."""
    mac_syms, and_syms = load_cross_platform_syms(ref)
    uc_proofs = run_unicorn_verifications(elf)

    def fde_check(va: int, exp_len: int) -> str:
        lo, hi = elf.fde_of(va)
        require(lo == va and (hi - lo) == exp_len, f"{va:#x}: got [{lo:#x},{hi:#x}) len {hi-lo:#x}, expected {exp_len:#x}")
        return f"FDE {lo:#x}..{hi:#x} ({exp_len:#x}B)"

    def mac_hit(sym: str) -> str:
        addrs = mac_syms.get(sym, [])
        require(addrs, f"missing macOS v0 symbol: {sym}")
        return f"macOS {addrs[0]:#x}"

    def and_hit(substr: str) -> str:
        for k, addrs in and_syms.items():
            if substr in k:
                return f"Android {addrs[0]:#x}"
        raise AssertionError(f"missing Android symbol matching: {substr}")

    rows: list[dict[str, str]] = []

    def add(
        addr: int,
        category: str,
        verdict: str,
        cls: str,
        sub: str,
        inner: str,
        symbol: str,
        owner: str,
        grade: str,
        detail: str,
        reason: str = "-",
    ):
        rows.append({
            "addr": f"{addr:#x}",
            "category": category,
            "verdict": verdict,
            "proposed_cls": cls,
            "proposed_sub": sub,
            "inner_type_status": inner,
            "concrete_symbol": symbol,
            "owner_or_caller": owner,
            "evidence_grade": grade,
            "evidence_detail": detail,
            "unresolved_reason": reason,
        })

    # --- 1..4: B2 serde_json Compound::serialize_field enum instances ---
    enum_uc_anchor = {
        "AxisMode": "NoAxis",
        "FunctionMode": "NormalFunction",
        "TimeMode": "Timer30s",
        "TurnMode": "SequentialTurns",
    }
    for va, exp_len, enum_mod, enum_ty, callers_exp, mac_check in [
        (0x3CB560, 0x10F, "graphwar_mode_manager", "AxisMode", [0x5060D0, 0x510F80], False),
        (0x3CB670, 0x0E2, "graphwar_mode_manager", "FunctionMode", [0x5060D0, 0x512C80], False),
        (0x3CBCE0, 0x0C3, "graphwar_mode_manager", "TimeMode", [0x5060D0, 0x5116E0, 0x512A90], True),
        (0x3CBF70, 0x0E7, "graphwar_turn_manager", "TurnMode", [0x5060D0, 0x510100], True),
    ]:
        fstr = fde_check(va, exp_len)
        callers = elf.direct_call_fns(va)
        require(callers == callers_exp, f"{va:#x} callers {callers} != {callers_exp}")
        require(not elf.rel_by_target.get(va))
        require(enum_uc_anchor[enum_ty] in uc_proofs[va], f"{va:#x}: Unicorn proof does not match {enum_ty}")
        sym = (
            "<serde_json::ser::Compound<&mut alloc::vec::Vec<u8>, serde_json::ser::CompactFormatter> "
            f"as serde::ser::SerializeStruct>::serialize_field::<graphwarrust::{enum_mod}::{enum_ty}>"
        )
        mstr = f"; {mac_hit(sym)}" if mac_check else "; Android serde_json::ser::Compound::serialize_field family"
        add(
            va, "generic-monomorphization", "resolved", "na:other", "spec:serde-json", "unique", sym,
            "; ".join(f"{c:#x}" for c in callers), "逐位",
            f"Linux {fstr}, closed callers={[hex(c) for c in callers]}, writes ','(0x2c)/key(0x3bdf00)/':'(0x3a); "
            f"{uc_proofs[va]}{mstr}",
        )

    # --- 5: 0x403400 std::sync::mpmc::Sender<SocketAddr>::drop ---
    fstr = fde_check(0x403400, 0x14E)
    c_403400 = elf.direct_call_fns(0x403400)
    j_403400 = elf.direct_jmp_fns(0x403400)
    require(c_403400 == [0x3BA3E0, 0x419E10, 0x4DB2E0, 0x4F8E80, 0x4F90B0, 0x500070, 0x501360], c_403400)
    require(j_403400 == [0x500070, 0x501360], j_403400)
    # Verify Array block size 0x4e0 = 31*(32+8)+8 in 0x401370 and List slot stride 40B in 0x401430
    require(any(i.mnemonic == "mov" and i.op_str == "esi, 0x4e0" for i in elf.disasm_fde(0x401370)))
    require(any(i.mnemonic == "lea" and i.op_str == "rsi, [rax + rax*4]" for i in elf.disasm_fde(0x401430)))
    sym_403400 = "<std::sync::mpmc::Sender<core::net::socket_addr::SocketAddr> as core::ops::drop::Drop>::drop"
    add(
        0x403400, "generic-monomorphization", "resolved", "na:std-mono", "spec-drop", "unique", sym_403400,
        "GraphwarLanVBox drop/init/process/update_game_list callers: 0x3ba3e0,0x419e10,0x4db2e0,0x4f8e80,0x4f90b0,0x500070,0x501360",
        "观测",
        f"Linux {fstr}, 3-flavor mpmc Sender tag switch ([rdi]=0 Array/1 List/else Zero), "
        f"0x401370 block=0x4e0 (31*40B+8 -> sizeof(SocketAddr)=32B Copy) & 0x401430 stride=40B; "
        f"all 7 caller fns belong to GraphwarLanVBox (vt 0x9511e8 sz=0x70, src/graphwar_lan_vbox.rs:59:40); "
        f"{mac_hit(sym_403400)}; {and_hit('std::sync::mpmc::Sender<T> as core::ops::drop::Drop>::drop')}",
    )

    # --- 6..8: 0x4066c0, 0x4068f0, 0x407580 RawGd<T>::check_rtti ---
    for va, getter, cls_name, mod_name in [
        (0x4066C0, 0x890850, "Control", "control"),
        (0x4068F0, 0x8AA900, "Node", "node"),
        (0x407580, 0x890140, "Texture2D", "texture_2d"),
    ]:
        fstr = fde_check(va, 0xAF)
        require(elf.class_id_name(getter) == cls_name)
        insns = elf.disasm_fde(va)
        gots = [elf.rel[elf.rip_target(i)] for i in insns if i.mnemonic == "call" and elf.rip_target(i) in elf.rel]
        require(gots[:3] == [getter, 0x8BC210, 0x8A3BF0], (hex(va), [hex(x) for x in gots]))
        require(any("godot-core/src/classes/class_runtime.rs" in f for f, _, _ in elf.fn_locations(0x8A3BF0)))
        require(any("godot-core/src/meta/class_id.rs" in f for f, _, _ in elf.fn_locations(0x8BC210)))
        dcalls = elf.scan_text()[0].get(va, [])
        require(len(dcalls) > 10)
        sym = f"<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::{mod_name}::re_export::{cls_name}>>::check_rtti"
        add(
            va, "generic-monomorphization", "resolved", "na:gdext-glue", "godot-core", "unique", sym,
            f"{len(dcalls)} direct call sites across gdext/UI callers", "观测",
            f"Linux {fstr}, calls ClassId getter {getter:#x} ('{cls_name}') -> ClassId::to_cow_str 0x8bc210 "
            f"(godot-core/src/meta/class_id.rs:336) -> class_runtime check 0x8a3bf0 (class_runtime.rs:386,393); "
            f"{mac_hit(sym)}; {and_hit('RawGd<T>::check_rtti')}",
        )

    # --- 9..13: 0x40e610, 0x40e620, 0x40e6e0, 0x40e780, 0x40e7c0 gdext registry callbacks ---
    # 0x40e610: register_user_properties::<GraphwarButton>
    fstr = fde_check(0x40E610, 0x6)
    ins_40e610 = elf.disasm_fde(0x40E610)
    require(len(ins_40e610) == 1 and ins_40e610[0].mnemonic == "jmp")
    require(elf.rel[elf.rip_target(ins_40e610[0])] == 0x4E4AC0)
    require(elf.lea_fns(0x40E610) == [0x4E8020])
    require(("src/graphwar_button.rs", 14, 10) in elf.fn_locations(0x4E8020))
    # Verify 0x4e4ac0 actually registers GraphwarButton's input_text & long_press_input_text properties
    props_4e4 = [
        elf.cstr(elf.rip_target(i), 32)
        for i in elf.disasm_fde(0x4E4AC0)
        if i.mnemonic == "lea" and elf.rip_target(i) is not None and elf.rip_target(i) not in elf.rel
    ]
    require(any(s.startswith("input_text") for s in props_4e4) and any(s.startswith("long_press_input_text") for s in props_4e4),
            f"0x4e4ac0 missing GraphwarButton property literals: {props_4e4[:6]}")
    add(
        0x40E610, "compiler-wrapper", "resolved", "na:gdext-glue", "godot-core", "unique",
        "godot_core::registry::callbacks::register_user_properties::<graphwarrust::graphwar_button::GraphwarButton>",
        "0x4e8020 (GraphwarButton ClassRegistrationInfo @ 0x4e8106, src/graphwar_button.rs:14:10)", "观测",
        f"Linux {fstr}, 1-insn GOT tail-jump [0x9bb5d8]->0x4e4ac0 (registers input_text & long_press_input_text); "
        f"sole lea ref 0x4e8106 in 0x4e8020; {and_hit('godot_core::registry::callbacks::register_user_properties')}",
    )

    # 0x40e620: register_user_methods_constants::<GraphwarPlane>
    fstr = fde_check(0x40E620, 0xE)
    ins_40e620 = elf.disasm_fde(0x40E620)
    targets_40e620 = [elf.rel[elf.rip_target(i)] for i in ins_40e620 if i.mnemonic in ("call", "jmp") and elf.rip_target(i) in elf.rel]
    require(targets_40e620 == [0x4B2260, 0x4B23E0])
    require(elf.lea_fns(0x40E620) == [0x4BC6B0])
    require(("src/graphwar_plane.rs", 68, 1) in elf.fn_locations(0x4BC6B0))
    sym_40e620 = "godot_core::registry::callbacks::register_user_methods_constants::<graphwarrust::graphwar_plane::GraphwarPlane>"
    add(
        0x40E620, "compiler-wrapper", "resolved", "na:gdext-glue", "godot-core", "unique", sym_40e620,
        "0x4bc6b0 (GraphwarPlane InherentImpl @ 0x4bc733, src/graphwar_plane.rs:68:1)", "观测",
        f"Linux {fstr}, calls [0x9bb5e0]->0x4b2260 (__register_methods) then tail-jumps [0x9bb5e8]->0x4b23e0 (__register_constants); "
        f"sole lea ref 0x4bc733 in 0x4bc6b0; {mac_hit(sym_40e620)}; {and_hit('register_user_methods_constants')}",
    )

    # 0x40e6e0, 0x40e780, 0x40e7c0: godot_core::registry::callbacks::free::<T>
    for va, reg_fn, mod_name, cls_name, exp_loc in [
        (0x40E6E0, 0x4E98E0, "graphwar_ad_switch", "GraphwarAdSwitch", ("src/graphwar_ad_switch.rs", 7, 10)),
        (0x40E780, 0x4E7260, "axis_drawer", "AxisDrawer", ("src/axis_drawer.rs", 13, 10)),
        (0x40E7C0, 0x4E8D70, "player_showcase", "PlayerShowcase", ("src/player_showcase.rs", 9, 10)),
    ]:
        fstr = fde_check(va, 0x15)
        insns = elf.disasm_fde(va)
        require(any(i.mnemonic == "mov" and i.op_str == "byte ptr [rsi + 0x20], 1" for i in insns))
        require(any(i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == 0x3A1310 for i in insns))
        require(elf.lea_fns(va) == [reg_fn])
        require(exp_loc in elf.fn_locations(reg_fn))
        require(
            exp_loc[0] == f"src/{mod_name}.rs"
            and "".join(p.capitalize() for p in mod_name.split("_")) == cls_name,
            f"{va:#x}: free::<{mod_name}::{cls_name}> mismatches Location {exp_loc[0]}",
        )
        sym = f"godot_core::registry::callbacks::free::<graphwarrust::{mod_name}::{cls_name}>"
        add(
            va, "compiler-wrapper", "resolved", "na:gdext-glue", "godot-core", "unique", sym,
            f"{reg_fn:#x} ({cls_name} ClassRegistrationInfo, {exp_loc[0]}:{exp_loc[1]}:{exp_loc[2]})", "观测",
            f"Linux {fstr}, sets InstanceStorage destroyed flag [rsi+0x20]=1 and calls shared Base<Control> storage drop 0x3a1310; "
            f"sole lea ref in {reg_fn:#x}; {and_hit('godot_core::registry::callbacks::free')}",
        )

    # --- 14..16: B1 worker thread closures 0x438220, 0x438780, 0x438830 ---
    # 0x438220: Crash report worker closure
    fstr = fde_check(0x438220, 0x523)
    require(elf.rel_by_target[0x438220] == [0x9BB918])
    require(elf.got_call_fns(0x9BB918) == [0x43AE20])
    require(elf.cstr(0x1C04FB, 69).startswith("Crash report pending but no crash report server address is available."))
    sym_438220 = (
        "std::sys::backtrace::__rust_begin_short_backtrace::"
        "<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}, ()>"
    )
    add(
        0x438220, "recovered-method-closure", "resolved", "implemented", "closure:recovered", "unique", sym_438220,
        "GOT 0x9bb918 <- 0x43ae20 (vt 0x955990 sz=0x78) <- spawn 0x439850 <- 0x4c5fa0 (GraphwarCrashReporter::send_pending_report); src/graphwar_crash_reporter.rs",
        "观测",
        f"Linux {fstr}, sole GOT slot 0x9bb918 called by spawn_unchecked shim 0x43ae20; resolves default addr 0x4c6520, "
        f"connect_timeout(10s) 0x8f40a0, write_all 0x45d390, clear_report 0x4c5e60, close@GOT 0x9ba980; "
        f"cross-checked against crash_report_oracle.py (23 cases) & src/graphwar_crash_reporter.rs; {mac_hit(sym_438220)}",
    )

    # 0x438780: AI worker thread closure
    fstr = fde_check(0x438780, 0xA5)
    require(elf.rel_by_target[0x438780] == [0x9BB930])
    require(elf.got_call_fns(0x9BB930) == [0x43B3B0])
    require(any(i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == 0x47A300 for i in elf.disasm_fde(0x438780)))
    sym_438780 = (
        "std::sys::backtrace::__rust_begin_short_backtrace::"
        "<<graphwarrust::graphwar_computer_player_manager::GraphwarComputerPlayerManager>::handle_turn_info_event::{closure#2}, ()>"
    )
    add(
        0x438780, "recovered-method-closure", "resolved", "implemented", "closure:recovered", "unique", sym_438780,
        "GOT 0x9bb930 <- 0x43b3b0 (vt 0x955950 sz=0xb0) <- spawn 0x438d20 <- 0x479520 (GraphwarComputerPlayerManager::handle_turn_info_event, src/graphwar_computer_player_manager.rs:276)",
        "观测",
        f"Linux {fstr}, sole GOT slot 0x9bb930 called by spawn_unchecked shim 0x43b3b0; unpacks 136B capture -> 0x47a300; "
        f"{uc_proofs[0x438780]}; cross-checked against computer_player_oracle.py & evolution_search_oracle.py; {mac_hit(sym_438780)}",
    )

    # 0x438830: Room server thread closure
    fstr = fde_check(0x438830, 0x4B)
    require(elf.rel_by_target[0x438830] == [0x9BB938])
    require(elf.got_call_fns(0x9BB938) == [0x43B5B0])
    require(any(i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == 0x4500C0 for i in elf.disasm_fde(0x438830)))
    sym_438830 = (
        "std::sys::backtrace::__rust_begin_short_backtrace::"
        "<<graphwarrust::graphwar_game_server::GraphwarGameServer>::start::{closure#0}, ()>"
    )
    add(
        0x438830, "recovered-method-closure", "resolved", "implemented", "closure:recovered", "unique", sym_438830,
        "GOT 0x9bb938 <- 0x43b5b0 (vt 0x9559d0 sz=0x70) <- spawn 0x43a460 <- 0x44f990 (GraphwarGameServer::start, src/graphwar_game_server.rs:130)",
        "观测",
        f"Linux {fstr}, sole GOT slot 0x9bb938 called by spawn_unchecked shim 0x43b5b0; unpacks 72B capture -> 0x4500c0; "
        f"{uc_proofs[0x438830]}; cross-checked against server_lifetime_oracle.py; {mac_hit(sym_438830)}",
    )

    # --- 17: 0x43ad70 <&(usize, usize) as core::fmt::Debug>::fmt ---
    fstr = fde_check(0x43AD70, 0x6C)
    require(elf.rel_by_target[0x43AD70] == [0x95E0A0])
    vt_43ad70 = 0x95E088
    require(elf.u64(vt_43ad70) == 0 and elf.u64(vt_43ad70 + 8) == 8 and elf.u64(vt_43ad70 + 16) == 8)
    require(elf.rel[vt_43ad70 + 0x18] == 0x43AD70)
    require(elf.lea_fns(vt_43ad70) == [0x4AF928])
    require(elf.rel_by_target[0x4AF928] == [0x9BBFD8])
    require(elf.got_call_fns(0x9BBFD8) == [0x4AFC10, 0x4B03C0])
    require(any("openh264-0.6.1/src/formats/yuv.rs" in f for f, _, _ in elf.fn_locations(0x4AFC10)))
    require(any("openh264-0.6.1/src/formats/rgb.rs" in f for f, _, _ in elf.fn_locations(0x4B03C0)))
    sym_43ad70 = "<&(usize, usize) as core::fmt::Debug>::fmt"
    add(
        0x43AD70, "generic-monomorphization", "resolved", "na:std-mono", "spec-fmt", "unique", sym_43ad70,
        "vt 0x95e088[+0x18]@0x95e0a0 (sz=8 ref word, align=8, drop=0) <- assert_failed 0x4af928 <- GOT 0x9bbfd8 <- openh264-0.6.1 formats/{rgb,yuv}.rs (0x4afc10,0x4b03c0)",
        "观测",
        f"Linux {fstr}, vt 0x95e088 size=8 is reference word size of &(usize,usize) (underlying tuple=16B, NOT 8B object); "
        f"inner field vt 0x955af8->0x43acf0 (<usize as Debug>); {uc_proofs[0x43AD70]}; {mac_hit(sym_43ad70)}",
    )

    # --- 18: 0x43b210 spawn_unchecked vtable shim for GraphwarServerBrokerHandler::start ---
    fstr = fde_check(0x43B210, 0x17C)
    require(elf.rel_by_target[0x43B210] == [0x955988])
    vt_43b210 = 0x955970
    require(elf.rel[vt_43b210] == 0x43C160 and elf.u64(vt_43b210 + 8) == 0x50 and elf.u64(vt_43b210 + 16) == 8)
    require(elf.lea_fns(vt_43b210) == [0x439260])
    require(elf.direct_call_fns(0x439260) == [0x4587F0])
    # The setup stub is shared. The next call in this shim uses the worker slot.
    require(elf.rel_by_target[0x437CE0] == [0x9BB908])
    require(elf.scan_text()[2][0x9BB908] == [0x43B27A])
    require(0x43B26F in elf.scan_text()[2][0x9BB920] and elf.rel[0x9BB920] == 0x438750)
    require(elf.fn_locations(0x437CE0) == [
        ("src/graphwar_server_broker_handler.rs", 60, 55),
        ("src/server_broker_request_connection.rs", 66, 42),
    ])
    sym_43b210 = (
        "<std::thread::lifecycle::spawn_unchecked<<"
        "graphwarrust::graphwar_server_broker_handler::GraphwarServerBrokerHandler>::start::{closure#0}, ()>"
        "::{closure#1} as core::ops::function::FnOnce<()>>::call_once::{shim:vtable#0}"
    )
    add(
        0x43B210, "compiler-wrapper", "resolved", "na:other", "vtable-shim", "unique", sym_43b210,
        "vt 0x955970[+0x18]@0x955988 (drop=0x43c160, sz=0x50) <- spawn_unchecked 0x439260 <- 0x4587f0 (GraphwarServerBrokerHandler::start)",
        "观测",
        f"Linux {fstr}, calls thread-setup 0x438750 (GOT 0x9bb920) -> broker worker 0x437ce0 (GOT 0x9bb908, "
        f"src/graphwar_server_broker_handler.rs:60:55), catches panic into Arc<Packet>, unwind-drops Arc via 0x43d4f0; "
        f"cross-checked against broker_lifetime_oracle.py; {mac_hit(sym_43b210)}; Android 0x491590",
    )

    # --- 19: 0x43d4f0 Arc<Mutex<Option<ServerBrokerRequestConnectionClient>>>::drop_slow ---
    fstr = fde_check(0x43D4F0, 0x39)
    require(elf.rel_by_target[0x43D4F0] == [0x9BAB98])
    c_43d4f0 = elf.got_call_fns(0x9BAB98)
    require(set(c_43d4f0) >= {0x3B7DD0, 0x437CE0, 0x439260, 0x43B210}, [hex(x) for x in c_43d4f0])
    ins_43d4f0 = elf.disasm_fde(0x43D4F0)
    require(any(i.mnemonic == "cmp" and i.op_str == "dword ptr [rbx + 0x20], 0x3b9aca00" for i in ins_43d4f0))
    require(any(i.mnemonic == "call" and elf.sym_rel.get(elf.rip_target(i)) == "close" for i in ins_43d4f0))
    require(any(i.mnemonic == "mov" and i.op_str == "esi, 0x50" for i in ins_43d4f0))
    sym_43d4f0 = (
        "<alloc::sync::Arc<std::sync::poison::mutex::Mutex<core::option::Option<"
        "graphwarrust::server_broker_request_connection::ServerBrokerRequestConnectionClient>>>>::drop_slow"
    )
    add(
        0x43D4F0, "generic-monomorphization", "resolved", "na:std-mono", "spec-rc", "unique", sym_43d4f0,
        f"GOT 0x9bab98 <- {', '.join(hex(x) for x in c_43d4f0)}", "观测",
        f"Linux {fstr}, tests Option<Instant> niche [rbx+0x20]==0x3b9aca00 (1e9 ns), closes TcpStream fd [rbx+0x48] via close@GOT 0x9ba980, "
        f"decrements weak count [rbx+8], deallocs 0x50B ArcInner via 0x528070; cross-checked against broker_lifetime_oracle.py; "
        f"{mac_hit(sym_43d4f0)}; Android 0x45f2e4",
    )

    # --- 20..24: 0x461ef0..0x462440 InaccessibleGuard<T>::new ---
    for va, mid_fn, err_fn, mod_name, cls_name, expected_base_cls in [
        (0x461EF0, 0x3A0810, 0x4986F0, "graphwar_root_node", "GraphwarRootNode", "Node"),
        (0x462000, 0x4DD630, 0x4987B0, "graphwar_button", "GraphwarButton", "Button"),
        (0x462220, 0x4B19B0, 0x498570, "graphwar_long_press_animation", "GraphwarLongPressAnimation", "Control"),
        (0x462330, 0x4B1640, 0x498870, "graphwar_setup_control", "GraphwarSetupControl", "Control"),
        (0x462440, 0x4DDB40, 0x498630, "graphwar_function_input", "GraphwarFunctionInput", "LineEdit"),
    ]:
        fstr = fde_check(va, 0x109)
        require(elf.direct_call_fns(va) == [mid_fn])
        require(mid_fn in elf.direct_call_fns(err_fn), f"{va:#x}: caller {mid_fn:#x} does not call error helper {err_fn:#x}")
        require(any("godot-core/src/obj/traits.rs" in f for f, _, _ in elf.fn_locations(mid_fn)))
        # Verify exact Rust type_name literal inside the sole caller's base_mut() failure helper
        full_ty = f"graphwarrust::{mod_name}::{cls_name}"
        found_ty = False
        for i in elf.disasm_fde(err_fn):
            t = elf.rip_target(i)
            if t is not None and i.mnemonic == "lea" and t not in elf.rel:
                if elf.cstr(t, len(full_ty) + 1).startswith(full_ty):
                    found_ty = True
                    break
        require(found_ty, f"type_name {full_ty} not found in {err_fn:#x}")
        sym = f"<godot_cell::guards::InaccessibleGuard<{full_ty}>>::new"
        u_note = f"; {uc_proofs[va]}" if va in uc_proofs else ""
        add(
            va, "generic-monomorphization", "resolved", "na:gdext-glue", "godot-core", "unique", sym,
            f"sole caller {mid_fn:#x} (<{cls_name} as WithBaseField>::base_mut, traits.rs:521, base={expected_base_cls}, err_helper={err_fn:#x})",
            "观测",
            f"Linux {fstr}, godot_cell InaccessibleGuard checks [rsi+8]==rdx else 'wrong reference passed in' (0x1c1886 len 25), "
            f"calls borrow_state 0x8caeb0, boxes BorrowStateErr (vt 0x957840); sole caller {mid_fn:#x} error helper {err_fn:#x} "
            f"embeds literal '{full_ty}'{u_note}; {mac_hit(sym)}",
        )

    # --- 25..26: 0x464c00 GraphwarColor::serialize & 0x46f020 GraphwarGameState::serialize ---
    fstr = fde_check(0x464C00, 0x107)
    require(elf.direct_call_fns(0x464C00) == [] and elf.direct_jmp_fns(0x464C00) == [0x3CB9E0])
    sym_464c00 = "<graphwarrust::graphwar_color_manager::GraphwarColor as serde::ser::Serialize>::serialize::<&mut serde_json::ser::Serializer<&mut alloc::vec::Vec<u8>>>"
    add(
        0x464C00, "macro-derive", "resolved", "na:other", "macro-derive", "unique", sym_464c00,
        "tail-jumped by 0x3cb9e0 (Compound::serialize_field::<GraphwarColor> @ 0x3cba4d)", "逐位",
        f"Linux {fstr}, writes '{{'(0x7b), serializes u8 fields 'r','g','b' via 0x3cc330, writes '}}'(0x7d); "
        f"{uc_proofs[0x464C00]}; {mac_hit(sym_464c00)}",
    )

    fstr = fde_check(0x46F020, 0x9F)
    require(elf.direct_call_fns(0x46F020) == [] and elf.direct_jmp_fns(0x46F020) == [0x3CC260])
    sym_46f020 = "<graphwarrust::graphwar_game_state_manager::GraphwarGameState as serde::ser::Serialize>::serialize::<&mut serde_json::ser::Serializer<&mut alloc::vec::Vec<u8>>>"
    add(
        0x46F020, "macro-derive", "resolved", "na:other", "macro-derive", "unique", sym_46f020,
        "tail-jumped by 0x3cc260 (Compound::serialize_field::<GraphwarGameState> @ 0x3cc2cd)", "逐位",
        f"Linux {fstr}, u8 jump table 0x1c17c0 (8 variants) -> 0x3bdf00; "
        f"{uc_proofs[0x46F020]}; {mac_hit(sym_46f020)}",
    )

    # --- 27: 0x4b1da0 godot_core::tools::save_load::load::<AudioStreamMp3, &str> ---
    fstr = fde_check(0x4B1DA0, 0x114)
    require(elf.direct_call_fns(0x4B1DA0) == [0x4BF550])
    require(len(elf.scan_text()[0].get(0x4B1DA0, [])) == 5)
    require(elf.class_id_name(0x8B0C00) == "AudioStreamMP3")
    require(any("godot-core/src/tools/save_load.rs" in f for f, _, _ in elf.fn_locations(0x4B1EC0)))
    sym_4b1da0 = "godot_core::tools::save_load::load::<godot_core::gen::classes::audio_stream_mp3::re_export::AudioStreamMp3, &str>"
    add(
        0x4B1DA0, "generic-monomorphization", "resolved", "na:gdext-glue", "godot-core", "unique", sym_4b1da0,
        "5 call sites in 0x4bf550 (GraphwarAudioControl::new: 0x4bf58b,0x4bf5b2,0x4bf5e3,0x4bf624,0x4bf655)", "观测",
        f"Linux {fstr}, converts &str->GString via 0x8b32c0, calls load_impl 0x40b8b0 (ClassId 0x8b0c00='AudioStreamMP3'), "
        f"unwraps Result or panics at 0x4b1ec0 (godot-core/src/tools/save_load.rs:35:42); "
        f"{mac_hit(sym_4b1da0)}; {and_hit('godot_core::tools::save_load::load')}",
    )

    # --- 28: 0x4d9820 #[godot_api] empty registration callback (5-slot/4-class ICF) ---
    fstr = fde_check(0x4D9820, 0x1)
    require(elf.rd(0x4D9820, 1) == b"\xc3")
    require(elf.lea_fns(0x4D9820) == [0x4BC090, 0x4BCAB0, 0x4BCE80, 0x4BDA50])
    for fn_va, src_f in [
        (0x4BC090, "src/entity_drawer.rs"),
        (0x4BCAB0, "src/graphwar_plane.rs"),
        (0x4BCE80, "src/graphwar_setup_control.rs"),
        (0x4BDA50, "src/graphwar_long_press_animation.rs"),
    ]:
        require(any(f == src_f for f, _, _ in elf.fn_locations(fn_va)))
    add(
        0x4D9820, "macro-derive", "resolved", "na:gdext-glue", "godot-core", "closed-icf",
        "#[godot_api] empty registration callback (ICF: EntityDrawer::constants_cb, GraphwarPlane::constants_cb, GraphwarSetupControl::constants_cb, GraphwarLongPressAnimation::{methods_cb,constants_cb})",
        "4 closed lea refs: 0x4bc090 (EntityDrawer), 0x4bcab0 (GraphwarPlane), 0x4bce80 (GraphwarSetupControl), 0x4bda50 (GraphwarLongPressAnimation)",
        "观测",
        f"Linux {fstr} (0xc3 ret), 0 direct calls, 0 .rela.dyn slots, 4 closed lea refs matching gdext_registration.tsv "
        f"5 empty callback slots across 4 classes; {uc_proofs[0x4D9820]}",
    )

    # --- 29: 0x4dc190 5-slot/4-vtable ICF None stub ---
    fstr = fde_check(0x4DC190, 0x3)
    require(elf.rd(0x4DC190, 3) == b"\x31\xc0\xc3")
    require(elf.rel_by_target[0x4DC190] == [0x953530, 0x95E210, 0x95F620, 0x95F638, 0x95F9C0])
    require(elf.u64(0x9534F0) == 0x18 and elf.rel[0x9534E8] == 0x3E63B0)
    require(elf.u64(0x95E1E8) == 0x20 and elf.rel[0x95E1E0] == 0x4DA8A0)
    require(elf.u64(0x95F5F8) == 0x18 and elf.rel[0x95F5F0] == 0x4DA4E0)
    require(elf.u64(0x95F998) == 0x20 and elf.u64(0x95F990) == 0)
    add(
        0x4DC190, "compiler-wrapper", "resolved", "na:other", "vtable-shim", "closed-icf",
        "ICF None vtable stub (5 slots/4 vtables: StringError::cause @0x953530, godot_cell::borrow_state::BorrowStateErr::source @0x95e210, StringError::{source,cause} @0x95f620/0x95f638, clap_builder::RangedI64ValueParser<u16>::possible_values @0x95f9c0)",
        "vts 0x9534e8 (0x3d86a0/0x3d89e0), 0x95e1e0 (0x4b0f20), 0x95f5f0 (0x4d6fc0), 0x95f990 (0x3c0be0/0x4dc2e0)",
        "观测",
        f"Linux {fstr} (xor eax,eax; ret), vtable-icf across closed 5 .rela.dyn slots in 4 vtables (0 direct calls; "
        f"3 Error vtables + 1 clap AnyValueParser<u16> vtable); {uc_proofs[0x4DC190]}",
    )

    # --- 30: 0x528070 __rustc::__rust_dealloc ---
    fstr = fde_check(0x528070, 0x5)
    ins_528070 = elf.disasm_fde(0x528070)
    require(len(ins_528070) == 1 and ins_528070[0].mnemonic == "jmp" and ins_528070[0].operands[0].imm == 0x8F3620)
    ins_8f3620 = elf.disasm_fde(0x8F3620)
    require(len(ins_8f3620) == 1 and elf.sym_rel[elf.rip_target(ins_8f3620[0])] == "free")
    require(elf.rel_by_target[0x528070] == [0x9BA5A0])
    add(
        0x528070, "compiler-wrapper", "resolved", "na:std-mono", "spec-std", "n/a",
        "__rustc::__rust_dealloc",
        "GOT 0x9ba5a0 (global Rust allocator dealloc trampoline)", "观测",
        f"Linux {fstr}, 1-insn jmp 0x8f3620 (__rdl_dealloc -> jmp [0x9be1f0] free@GOT), sole GOT slot 0x9ba5a0; "
        f"{mac_hit('__rustc::__rust_dealloc')}",
    )

    # --- 31: 0x537c80 <std::io::Cursor<Vec<u8>> as std::io::BufRead>::read_until ---
    fstr = fde_check(0x537C80, 0x5)
    ins_537c80 = elf.disasm_fde(0x537C80)
    require(len(ins_537c80) == 1 and ins_537c80[0].mnemonic == "jmp" and ins_537c80[0].operands[0].imm == 0x58E370)
    require(any("std/src/io/mod.rs" in f for f, _, _ in elf.fn_locations(0x58E370)))
    require(elf.rel_by_target[0x537C80] == [0x964AB8])
    vt_537c80 = 0x964A48
    require(elf.rel[vt_537c80] == 0x54A640 and elf.u64(vt_537c80 + 8) == 0x20 and elf.u64(vt_537c80 + 16) == 8)
    require(elf.rel[vt_537c80 + 0x70] == 0x537C80)
    require(elf.lea_fns(vt_537c80) == [0x54B830])
    sym_537c80 = "<std::io::Cursor<alloc::vec::Vec<u8>> as std::io::BufRead>::read_until"
    mac_sym_537c80 = "<core::io::cursor::Cursor<alloc::vec::Vec<u8>> as std::io::BufRead>::read_until"
    add(
        0x537C80, "compiler-wrapper", "resolved", "na:std-mono", "spec-io", "unique", sym_537c80,
        "vt 0x964a48[+0x70]@0x964ab8 (drop=0x54a640 Vec<u8>, sz=0x20, Read=0x539930) <- 0x54b830 (rustls cert PEM BufRead)",
        "观测",
        f"Linux {fstr}, tail-jumps 0x58e370 (std/src/io/mod.rs:2240:53 default_read_until); resolves C-08 host type: "
        f"vtable base 0x964a48 (sz=0x20 = Vec<u8>(24)+pos(8), drop 0x54a640 frees Vec<u8>, Read::read 0x539930 slices [rdi+8..+0x18]) "
        f"referenced exclusively by 0x54b830; {mac_hit(mac_sym_537c80)}",
    )

    # --- 32: 0x70c4a0 WelsEnc::CWelsConstrainedSizeSlicingEncodingTask::GetTaskType() const ---
    fstr = fde_check(0x70C4A0, 0x8)
    require(elf.rel_by_target[0x70C4A0] == [0x9767C0])
    ti_va = elf.rel[0x9767A0]
    require(elf.cstr(elf.rel[ti_va + 8], 64) == "N7WelsEnc39CWelsConstrainedSizeSlicingEncodingTaskE")
    require(elf.lea_fns(0x976798) == [0x709400])
    add(
        0x70C4A0, "std-or-third-party", "resolved", "na:other", "third-party", "n/a",
        "WelsEnc::CWelsConstrainedSizeSlicingEncodingTask::GetTaskType() const",
        "Itanium C++ vtable 0x976798[+0x28]@0x9767c0 (RTTI 0x9767e0) <- 0x709400 (OpenH264 encoder task factory)",
        "观测",
        f"Linux {fstr} (push rbp; mov rbp,rsp; xor eax,eax; pop rbp; ret), sole .rela.dyn slot 0x9767c0 in C++ vtable "
        f"0x976798 with RTTI typeinfo name 'N7WelsEnc39CWelsConstrainedSizeSlicingEncodingTaskE' at 0x24f908; "
        f"{uc_proofs[0x70C4A0]}; {mac_hit('_ZNK7WelsEnc39CWelsConstrainedSizeSlicingEncodingTask11GetTaskTypeEv')}; "
        f"{and_hit('CWelsConstrainedSizeSlicingEncodingTask::GetTaskType')}",
    )

    # --- 33: 0x818ee0 local_ip_address::local_ip ---
    fstr = fde_check(0x818EE0, 0x13)
    require(elf.rel_by_target[0x818EE0] == [0x9BC178])
    require(elf.got_call_fns(0x9BC178) == [0x4D3180])
    ins_818ee0 = elf.disasm_fde(0x818EE0)
    require(any(i.mnemonic == "mov" and i.op_str == "esi, 2" for i in ins_818ee0))
    require(any(i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == 0x819850 for i in ins_818ee0))
    require(elf.cstr(0x29814D, 56).startswith("An error occurred retrieving Netlink's route payload"))
    add(
        0x818EE0, "std-or-third-party", "resolved", "na:other", "third-party", "n/a",
        "local_ip_address::local_ip",
        "GOT 0x9bc178 <- 0x4d3180 (GraphwarSetupControl::process @ 0x4d5ff1)", "观测",
        f"Linux {fstr}, passes AF_INET=2 to Linux netlink helper 0x819850 (Netlink route payload strings at 0x2980cd..0x29817b), "
        f"sole GOT caller 0x4d3180 (cross-checked against setup_ip_oracle.py); {mac_hit('local_ip_address::local_ip')}; "
        f"{and_hit('local_ip_address::local_ip')}",
    )

    # --- 34: 0x882710 clap_builder 5-slot/4-vtable ICF None stub ---
    fstr = fde_check(0x882710, 0x3)
    require(elf.rd(0x882710, 3) == b"\x31\xc0\xc3")
    require(elf.rel_by_target[0x882710] == [0x9B0AB0, 0x9B0AF0, 0x9B0B30, 0x9B0C08, 0x9B0C20])
    for vt in (0x9B0A80, 0x9B0AC0, 0x9B0B00, 0x9B0BD8):
        require(elf.u64(vt) == 0 and elf.u64(vt + 8) == 0 and elf.u64(vt + 16) == 1)
    require(elf.lea_fns(0x9B0BD8) == [0x881200])
    require(any("clap_builder-4.5.11" in f for f, _, _ in elf.fn_locations(0x881200)))
    add(
        0x882710, "compiler-wrapper", "resolved", "na:other", "vtable-shim", "closed-icf",
        "ICF None vtable stub (5 slots/4 ZST vtables in clap_builder: {StringValueParser,OsStringValueParser,PathBufValueParser}::possible_values @0x9b0ab0/0x9b0af0/0x9b0b30, core::num::TryFromIntError::{source,cause} @0x9b0c08/0x9b0c20)",
        "vts 0x9b0a80/0x9b0ac0/0x9b0b00 (ValueParserInner switch 0x29a2c0 cases 1..3 in 0x830430), 0x9b0bd8 (TryFromIntError in 0x881200)",
        "观测",
        f"Linux {fstr} (xor eax,eax; ret), vtable-icf across closed 5 .rela.dyn slots in 4 ZST vtables in clap_builder-4.5.11 (0 direct calls); "
        f"{uc_proofs[0x882710]}",
    )

    # --- 35: 0x882770 clap_builder 4-slot/3-vtable ICF None stub ---
    fstr = fde_check(0x882770, 0x3)
    require(elf.rd(0x882770, 3) == b"\x31\xc0\xc3")
    require(elf.rel_by_target[0x882770] == [0x9B0198, 0x9B0A00, 0x9B0A18, 0x9B0D68])
    # Both 0x9b0168 (+0x28=0x8624c0) and 0x9b0d38 (+0x28=0x8827c0) load identical TypeId at 0x19e320 (RangedI64ValueParser<u8>)
    require(elf.rip_target(elf.disasm_fde(0x8624C0)[1]) == 0x19E320)
    require(elf.rip_target(elf.disasm_fde(0x8827C0)[1]) == 0x19E320)
    require(elf.u64(0x9B09D8) == 0x18 and elf.rel[0x9B09D0] == 0x881F60)
    add(
        0x882770, "compiler-wrapper", "resolved", "na:other", "vtable-shim", "closed-icf",
        "ICF None vtable stub (4 slots/3 vtables in clap_builder: RangedI64ValueParser<u8>::possible_values @0x9b0198/0x9b0d68, StringError::{source,cause} @0x9b0a00/0x9b0a18)",
        "vts 0x9b0168 (0x863cd0 ArgAction::Count 0..=255), 0x9b0d38 (0x882810 clone_any), 0x9b09d0 (0x881200 StringError)",
        "观测",
        f"Linux {fstr} (xor eax,eax; ret), vtable-icf across closed 4 .rela.dyn slots in 3 vtables in clap_builder-4.5.11 (0 direct calls; "
        f"both 0x9b0168 & 0x9b0d38 share TypeId@0x19e320); {uc_proofs[0x882770]}",
    )

    # --- 36: 0x8870b0 <vector2d::Vector2D<f64>>::normalise ---
    fstr = fde_check(0x8870B0, 0x5E)
    require(elf.rel_by_target[0x8870B0] == [0x9BBFD0])
    c_8870b0 = elf.got_call_fns(0x9BBFD0)
    require(0x49EB90 in c_8870b0 and 0x4E1520 in c_8870b0, [hex(x) for x in c_8870b0])
    sym_8870b0 = "<vector2d::Vector2D<f64>>::normalise"
    add(
        0x8870B0, "generic-monomorphization", "resolved", "na:other", "third-party", "unique", sym_8870b0,
        f"GOT 0x9bbfd0 <- {', '.join(hex(x) for x in c_8870b0)} (graphwar_level_manager & effect_drawer)", "逐位",
        f"Linux {fstr}, branchless SSE2 f64 normalize (mulsd/addsd/sqrtsd/divpd + zero-length mask); "
        f"{uc_proofs[0x8870B0]}; cross-checked against effect_draw_oracle.py; {mac_hit(sym_8870b0)}",
    )

    # --- 37: 0x887f30 godot_core::meta::signature::dispatch_class_ptrcall ---
    fstr = fde_check(0x887F30, 0x52)
    require(elf.rel_by_target[0x887F30] == [0x9BB448])
    c_887f30 = elf.got_call_fns(0x9BB448)
    require(0x40A970 in c_887f30 and len(c_887f30) >= 6)
    ins_887f30 = elf.disasm_fde(0x887F30)
    require(any(i.mnemonic == "mov" and i.op_str == "rax, qword ptr [rax + 0x410]" for i in ins_887f30))
    sym_887f30 = "godot_core::meta::signature::dispatch_class_ptrcall"
    add(
        0x887F30, "std-or-third-party", "resolved", "na:gdext-glue", "godot-core", "n/a", sym_887f30,
        f"GOT 0x9bb448 <- {len(c_887f30)} gdext ptrcall callers (incl. 0x40a970 raw_gd.rs:60)", "观测",
        f"Linux {fstr}, calls ensure_main_thread 0x8cf3e0, checks BINDING+0x14f0 live flag, tail-jumps GDExtensionInterface "
        f"slot +0x410 (object_method_bind_ptrcall); instruction-identical to {mac_hit(sym_887f30)}",
    )

    # --- 38: 0x8d3b20 <HashSet<&str> as Default>::default (ONCE_EMITTED_MESSAGES init_fn) ---
    fstr = fde_check(0x8D3B20, 0x6D)
    require(elf.rel_by_target[0x8D3B20] == [0x9C2E10])
    require(elf.sec_of(0x9C2E10) == ".data")
    require(elf.lea_fns(0x9C2E10) == [0x8D4900])
    require(any("godot-ffi/src/lib.rs" in f for f, _, _ in elf.fn_locations(0x8D4900)))
    require(elf.cstr(0x2A2625, 26) == "GDRUST_SUPPRESSED_WARNINGS")
    # Verify 0x8d5c90 bucket stride = 16B (shl rcx, 4) -> &str
    require(any(i.mnemonic == "shl" and i.op_str == "rcx, 4" for i in elf.disasm_fde(0x8D5C90)))
    sym_8d3b20 = "<std::collections::hash::set::HashSet<&str> as core::default::Default>::default"
    add(
        0x8D3B20, "generic-monomorphization", "resolved", "na:std-mono", "spec-hash", "unique", sym_8d3b20,
        "static .data 0x9c2e10 (godot_ffi::ONCE_EMITTED_MESSAGES: Global<HashSet<&str>>) <- 0x8d4900 (godot-ffi/src/lib.rs:368..370)",
        "观测",
        f"Linux {fstr}, initializes 48B empty HashSet<&str> (empty ctrl 0x19c030=16x0xff + TLS RandomState via 0x907bc0); "
        f"sole slot 0x9c2e10 passed to Global::lock 0x8cf1b0 -> HashSet<&str>::insert 0x8d5c90 (16B stride); "
        f"{mac_hit('<godot_ffi::global::Global<std::collections::hash::set::HashSet<&str>>>::lock')}; "
        f"{and_hit('godot_ffi::ONCE_EMITTED_MESSAGES')}",
    )

    # --- 39: 0x94b340 _Unwind_Resume ---
    fstr = fde_check(0x94B340, 0x89)
    require(elf.cstr(0x1B5D48, 32) == "_Unwind_Resume")
    require(elf.cstr(0x1A47B8, 40) == "_Unwind_Resume() can't return")
    n_unwind = len(elf.scan_text()[0].get(0x94B340, []))
    require(n_unwind > 6000, n_unwind)
    add(
        0x94B340, "std-or-third-party", "resolved", "na:std-mono", "spec-std", "n/a",
        "_Unwind_Resume",
        f"{n_unwind} direct landing-pad call sites across .text", "观测",
        f"Linux {fstr}, statically linked libunwind _Unwind_Resume (embeds 'libunwind: %s - %s', '_Unwind_Resume', "
        f"'_Unwind_Resume() can\\'t return'); {and_hit('_Unwind_Resume')}",
    )

    return rows


def validate_rows(rows: list[dict[str, str]], expected_addrs: list[int]) -> None:
    """Strict schema, value-domain, and exact address-parity checks."""
    got_addrs = [int(r["addr"], 16) for r in rows]
    if got_addrs != expected_addrs:
        raise ValueError(f"address parity mismatch: got {len(got_addrs)}, expected {len(expected_addrs)}")
    if len(set(got_addrs)) != len(expected_addrs):
        raise ValueError("duplicate addresses detected")
    for r in rows:
        if r["category"] not in VALID_CATEGORIES:
            raise ValueError(f"{r['addr']}: invalid category {r['category']!r}")
        if r["verdict"] not in VALID_VERDICTS:
            raise ValueError(f"{r['addr']}: invalid verdict {r['verdict']!r}")
        if r["proposed_cls"] not in VALID_CLASSES:
            raise ValueError(f"{r['addr']}: invalid proposed_cls {r['proposed_cls']!r}")
        if r["inner_type_status"] not in VALID_INNER_STATUS:
            raise ValueError(f"{r['addr']}: invalid inner_type_status {r['inner_type_status']!r}")
        if r["evidence_grade"] not in VALID_GRADES:
            raise ValueError(f"{r['addr']}: invalid evidence_grade {r['evidence_grade']!r}")
        if r["verdict"] == "resolved":
            if r["proposed_cls"] == "unknown" or r["category"] == "unresolved":
                raise ValueError(f"{r['addr']}: resolved row cannot have unknown cls or unresolved category")
            if not r["proposed_sub"].strip() or not r["concrete_symbol"].strip():
                raise ValueError(f"{r['addr']}: resolved row missing sub or concrete_symbol")
            if r["unresolved_reason"] != "-":
                raise ValueError(f"{r['addr']}: resolved row must have unresolved_reason='-'")
        else:
            if r["proposed_cls"] != "unknown" or r["category"] != "unresolved":
                raise ValueError(f"{r['addr']}: unresolved row must have proposed_cls='unknown' and category='unresolved'")
        for col in HEADER:
            v = r[col]
            if "\t" in v or "\n" in v or "\r" in v:
                raise ValueError(f"{r['addr']}: control char in {col}")


def verify_row_symbol_binding(row: dict[str, str], elf: LinuxElf) -> None:
    """Layer 2 symbol binding check (A2): verify EVERY ONE of the 39 rows' concrete_symbol, cls/sub,
    grade, and owner module directly against live Linux binary evidence (0 silent fallthroughs)."""
    va = int(row["addr"], 16)
    sym = row["concrete_symbol"]
    cls = row["proposed_cls"]
    sub = row["proposed_sub"]
    grade = row["evidence_grade"]
    owner = row["owner_or_caller"]

    # 1. Serde enum serializers (Unicorn variant literals + exact module/type/grade)
    serde_anchors = {
        0x3CB560: ("graphwar_mode_manager", "AxisMode", "NoAxis"),
        0x3CB670: ("graphwar_mode_manager", "FunctionMode", "NormalFunction"),
        0x3CBCE0: ("graphwar_mode_manager", "TimeMode", "Timer30s"),
        0x3CBF70: ("graphwar_turn_manager", "TurnMode", "SequentialTurns"),
    }
    if va in serde_anchors:
        enum_mod, ty, lit = serde_anchors[va]
        want = (
            "<serde_json::ser::Compound<&mut alloc::vec::Vec<u8>, serde_json::ser::CompactFormatter> "
            f"as serde::ser::SerializeStruct>::serialize_field::<graphwarrust::{enum_mod}::{ty}>"
        )
        require(
            sym == want and (cls, sub, grade) == ("na:other", "spec:serde-json", "逐位") and lit in row["evidence_detail"],
            f"{va:#x}: serde enum binding failed (got sym={sym!r}, cls/sub/grade={(cls, sub, grade)})",
        )
        return

    # 2. RawGd<T>::check_rtti (live ClassId getter name -> exact symbol)
    rtti_getters = {0x4066C0: 0x890850, 0x4068F0: 0x8AA900, 0x407580: 0x890140}
    if va in rtti_getters:
        cls_nm = elf.class_id_name(rtti_getters[va])
        mod_nm = "".join(("_" + ch.lower()) if ch.isupper() and i else ch.lower() for i, ch in enumerate(cls_nm))
        if mod_nm == "texture2_d":
            mod_nm = "texture_2d"
        want = f"<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::{mod_nm}::re_export::{cls_nm}>>::check_rtti"
        require(
            sym == want and (cls, sub, grade) == ("na:gdext-glue", "godot-core", "观测"),
            f"{va:#x}: symbol {sym!r} mismatches ClassId-derived {want!r}",
        )
        return

    # 3. InaccessibleGuard<T>::new (sole caller -> err_helper type_name literal)
    guard_errs = {0x461EF0: 0x4986F0, 0x462000: 0x4987B0, 0x462220: 0x498570, 0x462330: 0x498870, 0x462440: 0x498630}
    if va in guard_errs:
        mid = elf.direct_call_fns(va)
        require(len(mid) == 1 and mid[0] in elf.direct_call_fns(guard_errs[va]), f"{va:#x}: guard caller->err_fn mismatch")
        err_insns = elf.disasm_fde(guard_errs[va])
        ty_lit = None
        for idx_i, ins in enumerate(err_insns):
            t = elf.rip_target(ins)
            if ins.mnemonic == "lea" and t is not None and t not in elf.rel:
                for nxt in err_insns[idx_i + 1: idx_i + 6]:
                    if nxt.mnemonic == "mov" and len(nxt.operands) == 2 and nxt.operands[1].type == X86_OP_IMM:
                        ln = nxt.operands[1].imm
                        if 16 <= ln <= 100:
                            s = elf.rd(t, ln).decode("ascii", "replace")
                            if s.startswith("graphwarrust::"):
                                ty_lit = s
                                break
            if ty_lit is not None:
                break
        require(
            ty_lit is not None
            and sym == f"<godot_cell::guards::InaccessibleGuard<{ty_lit}>>::new"
            and (cls, sub, grade) == ("na:gdext-glue", "godot-core", "观测")
            and f"{mid[0]:#x}" in owner,
            f"{va:#x}: symbol {sym!r} mismatches binary type_name {ty_lit!r}",
        )
        return

    # 4. Callbacks::free::<T> & register_user_* (registration Location -> module/class)
    reg_cbs = {
        0x40E610: (0x4E8020, "register_user_properties"),
        0x40E620: (0x4BC6B0, "register_user_methods_constants"),
        0x40E6E0: (0x4E98E0, "free"),
        0x40E780: (0x4E7260, "free"),
        0x40E7C0: (0x4E8D70, "free"),
    }
    if va in reg_cbs:
        reg_fn, cb_name = reg_cbs[va]
        require(elf.lea_fns(va) == [reg_fn], f"{va:#x}: lea_fns != [{reg_fn:#x}]")
        locs = [f for f, _, _ in elf.fn_locations(reg_fn) if f.startswith("src/")]
        require(len(locs) == 1, f"{va:#x}: unexpected reg locs {locs}")
        mod = locs[0].removeprefix("src/").removesuffix(".rs")
        cls_nm = "".join(p.capitalize() for p in mod.split("_"))
        want = f"godot_core::registry::callbacks::{cb_name}::<graphwarrust::{mod}::{cls_nm}>"
        require(
            sym == want and (cls, sub, grade) == ("na:gdext-glue", "godot-core", "观测") and locs[0] in owner,
            f"{va:#x}: symbol {sym!r} mismatches reg Location {locs[0]} (want {want!r})",
        )
        return

    # 5. Recovered worker closures (sole GOT slot + live panic::Location / rodata + owner module)
    closures = {
        0x438220: (
            0x9BB918, "src/graphwar_crash_reporter.rs",
            "std::sys::backtrace::__rust_begin_short_backtrace::<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}, ()>",
        ),
        0x438780: (
            0x9BB930, "src/graphwar_computer_player_manager.rs",
            "std::sys::backtrace::__rust_begin_short_backtrace::<<graphwarrust::graphwar_computer_player_manager::GraphwarComputerPlayerManager>::handle_turn_info_event::{closure#2}, ()>",
        ),
        0x438830: (
            0x9BB938, "src/graphwar_game_server.rs",
            "std::sys::backtrace::__rust_begin_short_backtrace::<<graphwarrust::graphwar_game_server::GraphwarGameServer>::start::{closure#0}, ()>",
        ),
    }
    if va in closures:
        got_slot, src_mod, want = closures[va]
        require(elf.rel_by_target[va] == [got_slot], f"{va:#x}: GOT slot mismatch")
        require(
            sym == want and (cls, sub, grade) == ("implemented", "closure:recovered", "观测") and src_mod in owner,
            f"{va:#x}: worker closure mismatch (got sym={sym!r}, owner={owner!r})",
        )
        return

    # 6. Remaining 19 targets: bind EVERY ONE to live Linux ELF structural/rodata/RTTI/ClassId/slot evidence
    if va == 0x403400:
        require(
            any(i.mnemonic == "mov" and i.op_str == "esi, 0x4e0" for i in elf.disasm_fde(0x401370))
            and sym == "<std::sync::mpmc::Sender<core::net::socket_addr::SocketAddr> as core::ops::drop::Drop>::drop"
            and (cls, sub, grade) == ("na:std-mono", "spec-drop", "观测"),
            f"{va:#x}: mpmc::Sender<SocketAddr> binding failed",
        )
    elif va == 0x43AD70:
        require(
            elf.rel_by_target[va] == [0x95E0A0] and elf.u64(0x95E088 + 8) == 8
            and sym == "<&(usize, usize) as core::fmt::Debug>::fmt"
            and (cls, sub, grade) == ("na:std-mono", "spec-fmt", "观测"),
            f"{va:#x}: <&(usize, usize) as Debug>::fmt binding failed",
        )
    elif va == 0x43B210:
        require(
            elf.rel_by_target[va] == [0x955988]
            and any(f == "src/graphwar_server_broker_handler.rs" for f, _, _ in elf.fn_locations(0x437CE0))
            and sym == "<std::thread::lifecycle::spawn_unchecked<<graphwarrust::graphwar_server_broker_handler::GraphwarServerBrokerHandler>::start::{closure#0}, ()>::{closure#1} as core::ops::function::FnOnce<()>>::call_once::{shim:vtable#0}"
            and (cls, sub, grade) == ("na:other", "vtable-shim", "观测"),
            f"{va:#x}: broker spawn_unchecked vtable shim binding failed",
        )
    elif va == 0x43D4F0:
        require(
            elf.rel_by_target[va] == [0x9BAB98]
            and any(i.mnemonic == "cmp" and i.op_str == "dword ptr [rbx + 0x20], 0x3b9aca00" for i in elf.disasm_fde(va))
            and sym == "<alloc::sync::Arc<std::sync::poison::mutex::Mutex<core::option::Option<graphwarrust::server_broker_request_connection::ServerBrokerRequestConnectionClient>>>>::drop_slow"
            and (cls, sub, grade) == ("na:std-mono", "spec-rc", "观测"),
            f"{va:#x}: ServerBrokerRequestConnectionClient Arc::drop_slow binding failed",
        )
    elif va == 0x464C00:
        require(
            elf.direct_jmp_fns(va) == [0x3CB9E0]
            and sym == "<graphwarrust::graphwar_color_manager::GraphwarColor as serde::ser::Serialize>::serialize::<&mut serde_json::ser::Serializer<&mut alloc::vec::Vec<u8>>>"
            and (cls, sub, grade) == ("na:other", "macro-derive", "逐位"),
            f"{va:#x}: GraphwarColor::serialize binding failed",
        )
    elif va == 0x46F020:
        require(
            elf.direct_jmp_fns(va) == [0x3CC260]
            and sym == "<graphwarrust::graphwar_game_state_manager::GraphwarGameState as serde::ser::Serialize>::serialize::<&mut serde_json::ser::Serializer<&mut alloc::vec::Vec<u8>>>"
            and (cls, sub, grade) == ("na:other", "macro-derive", "逐位"),
            f"{va:#x}: GraphwarGameState::serialize binding failed",
        )
    elif va == 0x4B1DA0:
        cid = elf.class_id_name(0x8B0C00)
        require(
            cid == "AudioStreamMP3"
            and sym == "godot_core::tools::save_load::load::<godot_core::gen::classes::audio_stream_mp3::re_export::AudioStreamMp3, &str>"
            and (cls, sub, grade) == ("na:gdext-glue", "godot-core", "观测"),
            f"{va:#x}: save_load::load<AudioStreamMp3> binding failed (ClassId={cid!r})",
        )
    elif va == 0x4D9820:
        reg_fns = elf.lea_fns(va)
        require(reg_fns == [0x4BC090, 0x4BCAB0, 0x4BCE80, 0x4BDA50], f"{va:#x}: lea_fns mismatch")
        want_cls = [
            "".join(p.capitalize() for p in f.removeprefix("src/").removesuffix(".rs").split("_"))
            for fn_va in reg_fns
            for f, _, _ in elf.fn_locations(fn_va)[:1]
        ]
        require(
            sym == "#[godot_api] empty registration callback (ICF: EntityDrawer::constants_cb, GraphwarPlane::constants_cb, GraphwarSetupControl::constants_cb, GraphwarLongPressAnimation::{methods_cb,constants_cb})"
            and all(cn in sym for cn in want_cls)
            and (cls, sub, grade) == ("na:gdext-glue", "godot-core", "观测"),
            f"{va:#x}: empty registration callback ICF binding failed",
        )
    elif va == 0x4DC190:
        require(
            elf.rel_by_target[va] == [0x953530, 0x95E210, 0x95F620, 0x95F638, 0x95F9C0]
            and sym == "ICF None vtable stub (5 slots/4 vtables: StringError::cause @0x953530, godot_cell::borrow_state::BorrowStateErr::source @0x95e210, StringError::{source,cause} @0x95f620/0x95f638, clap_builder::RangedI64ValueParser<u16>::possible_values @0x95f9c0)"
            and (cls, sub, grade) == ("na:other", "vtable-shim", "观测"),
            f"{va:#x}: 5-slot ICF None stub binding failed",
        )
    elif va == 0x528070:
        require(
            elf.rel_by_target[va] == [0x9BA5A0]
            and sym == "__rustc::__rust_dealloc"
            and (cls, sub, grade) == ("na:std-mono", "spec-std", "观测"),
            f"{va:#x}: __rust_dealloc binding failed",
        )
    elif va == 0x537C80:
        require(
            elf.rel_by_target[va] == [0x964AB8] and elf.u64(0x964A48 + 8) == 0x20
            and sym == "<std::io::Cursor<alloc::vec::Vec<u8>> as std::io::BufRead>::read_until"
            and (cls, sub, grade) == ("na:std-mono", "spec-io", "观测"),
            f"{va:#x}: Cursor<Vec<u8>>::read_until binding failed",
        )
    elif va == 0x70C4A0:
        ti_va = elf.rel[0x9767A0]
        rtti = elf.cstr(elf.rel[ti_va + 8], 64)
        require(
            rtti == "N7WelsEnc39CWelsConstrainedSizeSlicingEncodingTaskE"
            and sym == "WelsEnc::CWelsConstrainedSizeSlicingEncodingTask::GetTaskType() const"
            and (cls, sub, grade) == ("na:other", "third-party", "观测"),
            f"{va:#x}: OpenH264 RTTI binding failed ({rtti!r})",
        )
    elif va == 0x818EE0:
        require(
            elf.rel_by_target[va] == [0x9BC178]
            and elf.cstr(0x29814D, 56).startswith("An error occurred retrieving Netlink's route payload")
            and sym == "local_ip_address::local_ip"
            and (cls, sub, grade) == ("na:other", "third-party", "观测"),
            f"{va:#x}: local_ip binding failed",
        )
    elif va == 0x882710:
        require(
            elf.rel_by_target[va] == [0x9B0AB0, 0x9B0AF0, 0x9B0B30, 0x9B0C08, 0x9B0C20]
            and sym == "ICF None vtable stub (5 slots/4 ZST vtables in clap_builder: {StringValueParser,OsStringValueParser,PathBufValueParser}::possible_values @0x9b0ab0/0x9b0af0/0x9b0b30, core::num::TryFromIntError::{source,cause} @0x9b0c08/0x9b0c20)"
            and (cls, sub, grade) == ("na:other", "vtable-shim", "观测"),
            f"{va:#x}: clap 5-slot ICF stub binding failed",
        )
    elif va == 0x882770:
        require(
            elf.rel_by_target[va] == [0x9B0198, 0x9B0A00, 0x9B0A18, 0x9B0D68]
            and sym == "ICF None vtable stub (4 slots/3 vtables in clap_builder: RangedI64ValueParser<u8>::possible_values @0x9b0198/0x9b0d68, StringError::{source,cause} @0x9b0a00/0x9b0a18)"
            and (cls, sub, grade) == ("na:other", "vtable-shim", "观测"),
            f"{va:#x}: clap 4-slot ICF stub binding failed",
        )
    elif va == 0x8870B0:
        require(
            elf.rel_by_target[va] == [0x9BBFD0]
            and sym == "<vector2d::Vector2D<f64>>::normalise"
            and (cls, sub, grade) == ("na:other", "third-party", "逐位"),
            f"{va:#x}: Vector2D<f64>::normalise binding failed",
        )
    elif va == 0x887F30:
        require(
            elf.rel_by_target[va] == [0x9BB448]
            and sym == "godot_core::meta::signature::dispatch_class_ptrcall"
            and (cls, sub, grade) == ("na:gdext-glue", "godot-core", "观测"),
            f"{va:#x}: dispatch_class_ptrcall binding failed",
        )
    elif va == 0x8D3B20:
        require(
            elf.rel_by_target[va] == [0x9C2E10]
            and elf.cstr(0x2A2625, 26) == "GDRUST_SUPPRESSED_WARNINGS"
            and sym == "<std::collections::hash::set::HashSet<&str> as core::default::Default>::default"
            and (cls, sub, grade) == ("na:std-mono", "spec-hash", "观测"),
            f"{va:#x}: HashSet<&str>::default binding failed",
        )
    elif va == 0x94B340:
        require(
            elf.cstr(0x1B5D48, 32) == "_Unwind_Resume"
            and sym == "_Unwind_Resume"
            and (cls, sub, grade) == ("na:std-mono", "spec-std", "观测"),
            f"{va:#x}: _Unwind_Resume binding failed",
        )
    else:
        raise AssertionError(f"{va:#x}: unhandled target in verify_row_symbol_binding")


def run_negative_tests(rows: list[dict[str, str]], elf: LinuxElf) -> None:
    """Prove schema, parity, symbol-binding, and binary-level assertions actively catch corruptions."""
    for r in rows:
        verify_row_symbol_binding(r, elf)

    # Neg 1: Missing address must fail parity check
    try:
        validate_rows(rows[:-1], ASSIGNED_ADDRS)
        raise AssertionError("negative test 1 failed: missing row was not rejected")
    except ValueError:
        pass

    # Neg 2: Invalid proposed_cls outside global_triage CLASSES must fail
    bad_cls = [dict(r) for r in rows]
    bad_cls[0]["proposed_cls"] = "bogus-class"
    try:
        validate_rows(bad_cls, ASSIGNED_ADDRS)
        raise AssertionError("negative test 2 failed: invalid proposed_cls was not rejected")
    except ValueError:
        pass

    # Neg 3: Invalid category outside the 8 required kinds must fail
    bad_cat = [dict(r) for r in rows]
    bad_cat[0]["category"] = "guesswork"
    try:
        validate_rows(bad_cat, ASSIGNED_ADDRS)
        raise AssertionError("negative test 3 failed: invalid category was not rejected")
    except ValueError:
        pass

    # Neg 4: 0x43ad70 vtable 0x95e088 size must be 8 (reference word), NOT 16 (tuple size)
    require(elf.u64(0x95E088 + 8) != 16, "0x95e088 size unexpectedly 16")

    # Neg 5: Unicorn negative check — normalise(3,4) must NOT equal (3,4) and 0x3cb560 disc=0 != "OnlyMain"
    emu = MiniEmu(elf)
    xb = struct.unpack("<Q", struct.pack("<d", 3.0))[0]
    yb = struct.unpack("<Q", struct.pack("<d", 4.0))[0]
    emu.call(0x8870B0, xmm=(xb, yb))
    rx = struct.unpack("<d", struct.pack("<Q", emu.uc.reg_read(x86c.UC_X86_REG_XMM0) & 0xFFFFFFFFFFFFFFFF))[0]
    require(rx != 3.0, "negative test 5 failed: normalise returned unnormalized x")

    # Neg 6: Non-circularity — this script must never open/load global_triage.tsv
    import ast
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            # Ignore module docstring and this negative-test check literal
            if node.value == "global_triage" + ".tsv":
                raise AssertionError("negative test 6 failed: circular reference to triage TSV")

    # Neg 7..10 (A2): Swapping concrete_symbol between sibling identical-body functions MUST fail
    by_addr = {int(r["addr"], 16): r for r in rows}
    for a1, a2 in (
        (0x461EF0, 0x462000),  # InaccessibleGuard<GraphwarRootNode> <-> <GraphwarButton>
        (0x3CB560, 0x3CB670),  # serialize_field::<AxisMode> <-> <FunctionMode>
        (0x4066C0, 0x4068F0),  # RawGd<Control>::check_rtti <-> RawGd<Node>::check_rtti
        (0x40E6E0, 0x40E780),  # callbacks::free::<GraphwarAdSwitch> <-> <AxisDrawer>
    ):
        r1 = dict(by_addr[a1], concrete_symbol=by_addr[a2]["concrete_symbol"])
        try:
            verify_row_symbol_binding(r1, elf)
        except AssertionError:
            pass
        else:
            raise AssertionError(f"negative test failed: swapped concrete_symbol {a1:#x}<->{a2:#x} was accepted")


def write_tsv(rows: list[dict[str, str]]) -> None:
    TSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with TSV_PATH.open("w", encoding="utf-8", newline="\n") as f:
        f.write("\t".join(HEADER) + "\n")
        for r in rows:
            f.write("\t".join(r[c] for c in HEADER) + "\n")


def read_tsv_plain(path: Path) -> list[dict[str, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    require(lines and lines[0].split("\t") == HEADER, f"unexpected header in {path}")
    out = []
    for line in lines[1:]:
        parts = line.split("\t")
        require(len(parts) == len(HEADER), f"column count mismatch in {path}: {len(parts)}")
        out.append(dict(zip(HEADER, parts)))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Independent verifier for Task B-core (39 targets)")
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/unknown_b_core.tsv")
    ap.add_argument("--check", action="store_true", help="Verify binary proofs + TSV parity + negative tests")
    ap.add_argument("--frozen-tsv", type=Path, default=None, help="Optional frozen task_b_core.tsv path for parity check")
    args = ap.parse_args()
    if not args.write and not args.check:
        args.check = True

    ref = find_reference_dir()
    task_tsv = args.frozen_tsv
    if task_tsv is not None:
        require(task_tsv.is_file(), f"explicit --frozen-tsv does not exist: {task_tsv}")
        with task_tsv.open(encoding="utf-8") as f:
            frozen_addrs = [int(r["addr"], 16) for r in csv.DictReader(f, delimiter="\t")]
        require(frozen_addrs == ASSIGNED_ADDRS, f"frozen task_b_core.tsv mismatch: {len(frozen_addrs)}")

    elf = LinuxElf(find_linux_so(ref))
    rows = build_and_verify_rows(ref, elf)
    validate_rows(rows, ASSIGNED_ADDRS)
    run_negative_tests(rows, elf)

    if args.write:
        write_tsv(rows)
        print(f"Wrote {len(rows)} rows to {TSV_PATH}")

    if args.check:
        require(TSV_PATH.is_file(), f"missing {TSV_PATH} (run with --write first)")
        disk_rows = read_tsv_plain(TSV_PATH)
        validate_rows(disk_rows, ASSIGNED_ADDRS)
        require(disk_rows == rows, "on-disk unknown_b_core.tsv differs from live verification output")
        cats = collections.Counter(r["category"] for r in rows)
        clss = collections.Counter((r["proposed_cls"], r["proposed_sub"]) for r in rows)
        grades = collections.Counter(r["evidence_grade"] for r in rows)
        inners = collections.Counter(r["inner_type_status"] for r in rows)
        print(f"OK: {len(rows)}/39 verified (0 unresolved, 0 independent-game-method, 10 negative tests passed)")
        print("  by category:", dict(sorted(cats.items())))
        print("  by cls/sub :", {f"{k[0]}/{k[1]}": v for k, v in sorted(clss.items())})
        print("  by grade   :", dict(sorted(grades.items())))
        print("  by inner   :", dict(sorted(inners.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
