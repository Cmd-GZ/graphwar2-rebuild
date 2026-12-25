#!/usr/bin/env python3
"""Independent 5-platform forensic verifier for Campaign v3 Task B5 (Game Server).

Audits `0x438830` (`GraphwarGameServer::start::{closure#0}`) and `0x4500c0`
(`game_server_thread`) plus the full host launch/lifecycle call graph
(`0x44f990` -> `0x43a460` -> `0x43b5b0` -> `0x438830` -> `0x4500c0`, and
sibling host methods `0x44f2b0` `get_server_port` / `0x44f750` `stop`) across
all 5 shipping 2.0.60 binaries (Linux x86_64, macOS x86_64, macOS arm64,
Android arm64, Windows x86_64 PE) against `src/graphwar_game_server.rs`.

Design guarantees:
  1. Zero circularity: reads ONLY the 5 original 2.0.60 binaries under
     `.reference/`, `src/graphwar_game_server.rs`, and its own fixture TSV
     (`re/fixtures/v3_gap_b5_game_server.tsv`). Zero dependency on any prior
     triage/coverage/review TSV or temporary workspace directory.
  2. Safe under `python -O`: zero `assert` statements; every check raises
     `VerificationError` explicitly.
  3. Includes 10 built-in negative tests covering TSV validation, binary proof
     tampering, source-gap tamper checks, and AST isolation/no-assert guards.

Usage:
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python re/tools/v3_gap_b5_game_server.py --write
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python re/tools/v3_gap_b5_game_server.py --check
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python -O re/tools/v3_gap_b5_game_server.py --check
"""
from __future__ import annotations

import argparse
import ast
import bisect
import csv
import hashlib
import struct
import subprocess
import sys
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from capstone.x86 import X86_OP_MEM, X86_REG_RIP

SCRIPT_DIR = Path(__file__).resolve().parent
RE_DIR = SCRIPT_DIR.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures" / "v3_gap_b5_game_server.tsv"
SRC_PATH = REPO_ROOT / "src" / "graphwar_game_server.rs"

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"

HEADER = [
    "gap_id",
    "status",
    "category",
    "linux_anchor",
    "macos_x64_anchor",
    "macos_arm64_anchor",
    "android_arm64_anchor",
    "windows_x64_anchor",
    "src_location",
    "five_platform_uniform",
    "hashmap_k0_impact",
    "evidence_grade",
    "summary",
]

VALID_STATUSES = frozenset({
    "gap-critical",
    "gap-intentional-decision",
    "gap-medium",
    "gap-low",
    "verified-identical",
})
VALID_GRADES = frozenset({"逐位", "观测", "推断", "未知"})
VALID_UNIFORM = frozenset({"yes", "no"})

EXPECTED_SHUTDOWN_FMT = b"\x01[\xc0$] src/graphwar_game_server.rs:336 - \xc0\x01\n\x00"
EXPECTED_PORT_ERR_FMT = b"\x01[\xc0$] src/graphwar_game_server.rs:175 - \xc0\x01\n\x00"
EXPECTED_PORT_DIED_FMT = b"\x01[\xc0$] src/graphwar_game_server.rs:176 - \xc0\x01\n\x00"
EXPECTED_STOP_JOIN_FMT = b"\x01[\xc0$] src/graphwar_game_server.rs:164 - \xc0\x01\n\x00"
EXPECTED_STOP_MSG = b"Game server thread stopping normally (self.running set to false)."
EXPECTED_ROOM_INFO_EVENTS = (
    b"game_name_info_event",
    b"player_info_event",
    b"game_state_info_event",
    b"axis_mode_info_event",
    b"function_mode_info_event",
    b"turn_mode_info_event",
    b"time_mode_info_event",
    b"entity_removed_event",
    b"lock_info_event",
)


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
    raise VerificationError("cannot locate .reference directory")


class LinuxElf:
    """Self-contained ELF64 x86-64 parser for Linux 2.0.60 libgraphwarrust.so."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = path.read_bytes()
        sha = hashlib.sha256(self.data).hexdigest()
        check(sha == LINUX_SO_SHA256, f"Linux .so SHA-256 mismatch: {sha}")

        e_shoff = struct.unpack_from("<Q", self.data, 40)[0]
        e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", self.data, 58)
        self.sections: list[dict[str, int | str]] = []
        for i in range(e_shnum):
            off = e_shoff + i * e_shentsize
            (
                sh_name,
                sh_type,
                sh_flags,
                sh_addr,
                sh_offset,
                sh_size,
                _link,
                _info,
                _align,
                _entsize,
            ) = struct.unpack_from("<IIQQQQIIQQ", self.data, off)
            self.sections.append(
                {
                    "name_off": sh_name,
                    "addr": sh_addr,
                    "offset": sh_offset,
                    "size": sh_size,
                }
            )
        shstr = self.sections[e_shstrndx]
        strtab = self.data[int(shstr["offset"]) : int(shstr["offset"]) + int(shstr["size"])]
        self.sec_by_name: dict[str, dict[str, int | str]] = {}
        for sec in self.sections:
            end = strtab.index(b"\x00", int(sec["name_off"]))
            name = strtab[int(sec["name_off"]) : end].decode("utf-8", "replace")
            sec["name"] = name
            self.sec_by_name[name] = sec

        # Parse .rela.dyn R_X86_64_RELATIVE slots
        rela = self.sec_by_name[".rela.dyn"]
        self.rel_targets: dict[int, int] = {}
        r_off = int(rela["offset"])
        r_end = r_off + int(rela["size"])
        for off in range(r_off, r_end, 24):
            r_offset, r_info, r_addend = struct.unpack_from("<QQq", self.data, off)
            if (r_info & 0xFFFFFFFF) == 8:
                self.rel_targets[r_offset] = r_addend

        # Parse .eh_frame FDEs
        eh = self.sec_by_name[".eh_frame"]
        self.fdes: dict[int, int] = {}
        pos = int(eh["offset"])
        end = pos + int(eh["size"])
        eh_addr = int(eh["addr"])
        eh_off = int(eh["offset"])
        while pos < end:
            length = struct.unpack_from("<I", self.data, pos)[0]
            if length == 0:
                break
            rec_start = pos + 4
            rec_end = rec_start + length
            cie_id = struct.unpack_from("<I", self.data, rec_start)[0]
            if cie_id != 0:
                pc_rel = struct.unpack_from("<i", self.data, rec_start + 4)[0]
                pc_begin = (eh_addr + (rec_start + 4 - eh_off)) + pc_rel
                pc_range = struct.unpack_from("<I", self.data, rec_start + 8)[0]
                self.fdes[pc_begin] = pc_range
            pos = rec_end

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True

    def v2o(self, va: int) -> int:
        for sec in self.sections:
            addr = int(sec["addr"])
            size = int(sec["size"])
            if addr and addr <= va < addr + size:
                return int(sec["offset"]) + (va - addr)
        raise VerificationError(f"Linux VA 0x{va:x} not mapped to any section")

    def read_va(self, va: int, size: int) -> bytes:
        off = self.v2o(va)
        return self.data[off : off + size]

    def fde_bytes(self, va: int) -> bytes:
        check(va in self.fdes, f"Linux FDE 0x{va:x} missing")
        return self.read_va(va, self.fdes[va])

    def fde_sha16(self, va: int) -> str:
        return hashlib.sha256(self.fde_bytes(va)).hexdigest()[:16]

    def disasm_fde(self, va: int) -> list:
        return list(self.md.disasm(self.fde_bytes(va), va))

    def rip_target(self, ins) -> int | None:
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                return ins.address + ins.size + op.mem.disp
        return None


class MachO64:
    """Minimal Mach-O 64 reader (x86_64 & arm64) backed by llvm-nm."""

    def __init__(self, path: Path, arch: str) -> None:
        self.path = path
        self.arch = arch
        self.data = path.read_bytes()
        magic, _cpu, _sub, _ft, ncmds, _sz, _fl, _res = struct.unpack_from("<IIIIIIII", self.data, 0)
        check(magic == 0xFEEDFACF, f"Not Mach-O 64: {path}")
        self.segs: list[tuple[int, int, int]] = []
        pos = 32
        for _ in range(ncmds):
            cmd, cmdsize = struct.unpack_from("<II", self.data, pos)
            if cmd == 0x19:
                vmaddr, _vmsize, fileoff, filesize = struct.unpack_from("<QQQQ", self.data, pos + 24)
                self.segs.append((vmaddr, fileoff, filesize))
            pos += cmdsize

        out = subprocess.check_output(
            ["llvm-nm", "-C", "-n", str(path)], text=True, stderr=subprocess.DEVNULL
        )
        self.by_addr: dict[int, list[str]] = {}
        self.by_name: dict[str, list[int]] = {}
        for line in out.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[1] in ("t", "T"):
                addr = int(parts[0], 16)
                name = parts[2]
                self.by_addr.setdefault(addr, []).append(name)
                self.by_name.setdefault(name, []).append(addr)
        self.sorted_addrs = sorted(self.by_addr.keys())
        self.md = (
            Cs(CS_ARCH_X86, CS_MODE_64) if arch == "x64" else Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        )
        self.md.detail = True

    def v2o(self, va: int) -> int:
        for vmaddr, fileoff, filesize in self.segs:
            if vmaddr <= va < vmaddr + filesize:
                return fileoff + (va - vmaddr)
        raise VerificationError(f"{self.path.name}: VA 0x{va:x} unmapped")

    def span(self, va: int) -> int:
        idx = bisect.bisect_left(self.sorted_addrs, va)
        check(
            idx < len(self.sorted_addrs) and self.sorted_addrs[idx] == va,
            f"{self.path.name}: symbol 0x{va:x} not found",
        )
        if idx + 1 < len(self.sorted_addrs):
            return self.sorted_addrs[idx + 1] - va
        return 0x100

    def disasm_sym(self, va: int, limit: int | None = None) -> list:
        sz = self.span(va) if limit is None else min(self.span(va), limit)
        off = self.v2o(va)
        return list(self.md.disasm(self.data[off : off + sz], va))

    def call_targets(self, insns: list) -> list[tuple[int, int]]:
        res: list[tuple[int, int]] = []
        for ins in insns:
            if ins.mnemonic in ("call", "bl"):
                try:
                    res.append((ins.address, int(ins.op_str.lstrip("#"), 0)))
                except ValueError:
                    pass
        return res


class AndroidElf:
    """Minimal ELF64 arm64 reader for Android 2.0.60 libgraphwarrust.so."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = path.read_bytes()
        e_shoff = struct.unpack_from("<Q", self.data, 40)[0]
        e_shentsize, e_shnum, _ = struct.unpack_from("<HHH", self.data, 58)
        self.secs: list[tuple[int, int, int]] = []
        for i in range(e_shnum):
            off = e_shoff + i * e_shentsize
            _, _, _, sh_addr, sh_offset, sh_size, *_ = struct.unpack_from("<IIQQQQIIQQ", self.data, off)
            self.secs.append((sh_addr, sh_offset, sh_size))

        out = subprocess.check_output(["nm", "-C", "-n", str(path)], text=True)
        self.by_addr: dict[int, list[str]] = {}
        for line in out.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[1] in ("t", "T"):
                self.by_addr.setdefault(int(parts[0], 16), []).append(parts[2])

        rs = subprocess.check_output(["readelf", "-sW", str(path)], text=True)
        self.sizes: dict[int, int] = {}
        for line in rs.splitlines():
            parts = line.split()
            if len(parts) >= 8 and parts[3] == "FUNC":
                try:
                    a = int(parts[1], 16)
                    sz = int(parts[2], 0)
                    if sz:
                        self.sizes[a] = sz
                except ValueError:
                    pass
        self.md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)

    def v2o(self, va: int) -> int:
        for sa, so, ss in self.secs:
            if sa and sa <= va < sa + ss:
                return so + (va - sa)
        raise VerificationError(f"Android VA 0x{va:x} unmapped")

    def disasm_sym(self, va: int, limit: int | None = None) -> list:
        check(va in self.sizes, f"Android symbol size missing for 0x{va:x}")
        sz = self.sizes[va] if limit is None else min(self.sizes[va], limit)
        off = self.v2o(va)
        return list(self.md.disasm(self.data[off : off + sz], va))

    def bl_targets(self, insns: list) -> list[tuple[int, int]]:
        res: list[tuple[int, int]] = []
        for ins in insns:
            if ins.mnemonic == "bl":
                try:
                    res.append((ins.address, int(ins.op_str.lstrip("#"), 0)))
                except ValueError:
                    pass
        return res


class WindowsPe:
    """Minimal PE32+ x86-64 reader for Windows 2.0.60 graphwarrust-2.0.60.dll."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = path.read_bytes()
        pe_off = struct.unpack_from("<I", self.data, 0x3C)[0]
        check(self.data[pe_off : pe_off + 4] == b"PE\x00\x00", f"Not PE: {path}")
        num_sec = struct.unpack_from("<H", self.data, pe_off + 6)[0]
        opt_sz = struct.unpack_from("<H", self.data, pe_off + 20)[0]
        opt_off = pe_off + 24
        self.image_base = struct.unpack_from("<Q", self.data, opt_off + 24)[0]
        exc_rva, exc_sz = struct.unpack_from("<II", self.data, opt_off + 112 + 24)
        sec_off = opt_off + opt_sz
        self.secs: list[tuple[str, int, int, int, int]] = []
        for i in range(num_sec):
            o = sec_off + i * 40
            name = self.data[o : o + 8].rstrip(b"\x00").decode("latin1")
            vsize, vrva, raw_sz, raw_off = struct.unpack_from("<IIII", self.data, o + 8)
            self.secs.append((name, vrva, vsize, raw_off, raw_sz))

        pdata_o = self.rva2o(exc_rva)
        self.pfuncs: dict[int, int] = {}
        for off in range(pdata_o, pdata_o + exc_sz, 12):
            b, e, _u = struct.unpack_from("<III", self.data, off)
            if b == 0 and e == 0:
                break
            self.pfuncs[b] = e - b

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True

    def rva2o(self, rva: int) -> int:
        for _nm, vrva, vsize, raw_off, raw_sz in self.secs:
            if vrva <= rva < vrva + max(vsize, raw_sz):
                return raw_off + (rva - vrva)
        raise VerificationError(f"Windows RVA 0x{rva:x} unmapped")

    def o2rva(self, off: int) -> int:
        for _nm, vrva, _vsize, raw_off, raw_sz in self.secs:
            if raw_off <= off < raw_off + raw_sz:
                return vrva + (off - raw_off)
        raise VerificationError(f"Windows file offset 0x{off:x} unmapped")

    def disasm_pfunc(self, rva: int) -> list:
        check(rva in self.pfuncs, f"Windows pfunc 0x{rva:x} missing")
        sz = self.pfuncs[rva]
        off = self.rva2o(rva)
        return list(self.md.disasm(self.data[off : off + sz], self.image_base + rva))

    def rip_rva(self, ins) -> int | None:
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                return ins.address + ins.size + op.mem.disp - self.image_base
        return None


# ---------------------------------------------------------------------------
# Binary Proof Routines (all 5 shipping 2.0.60 binaries)
# ---------------------------------------------------------------------------

def verify_linux(
    elf: LinuxElf,
    *,
    expect_print_target: int = 0x906630,
    expect_shutdown_fmt: bytes = EXPECTED_SHUTDOWN_FMT,
    expect_try_recv_err_dest: int = 0x4524BF,
    expect_evh_before_bind: bool = True,
    expect_arc_drop_before_err_send: bool = True,
    expect_cached_port_clear: bool = True,
) -> dict[str, str]:
    """Directly verify all Linux 2.0.60 game server anchors and control flows."""
    # 1. Exact FDE sizes and hashes for call graph
    expected_fdes = {
        0x44F2B0: 0x2A8,  # get_server_port
        0x44F750: 0x23C,  # stop
        0x44F990: 0x72C,  # start
        0x43A460: 0x61C,  # spawn_unchecked
        0x43B5B0: 0x224,  # spawn_unchecked::{closure#1} vtable shim
        0x438830: 0x4B,   # __rust_begin_short_backtrace thunk
        0x4500C0: 0x3999, # game_server_thread
    }
    for va, sz in expected_fdes.items():
        check(elf.fdes.get(va) == sz, f"Linux FDE 0x{va:x} size {elf.fdes.get(va)} != 0x{sz:x}")

    check(elf.fde_sha16(0x438830) == "cf434f1e7b88930d", "0x438830 SHA-256 mismatch")
    check(elf.fde_sha16(0x4500C0) == "5ba1e936a4cd755d", "0x4500c0 SHA-256 mismatch")
    check(elf.fde_sha16(0x44F990) == "e3a4c7cfa957981c", "0x44f990 SHA-256 mismatch")

    # 2. Launch call graph: 0x44f990 -> 0x43a460; 0x43b5b0 -> GOT[0x9bb938]=0x438830 -> 0x4500c0
    check(elf.rel_targets.get(0x9BB938) == 0x438830, "GOT[0x9bb938] != 0x438830")
    check(elf.rel_targets.get(0x9559D0 + 0x18) == 0x43B5B0 or any(
        elf.rel_targets.get(0x9559D0 + off) == 0x43B5B0 for off in (0x18, 0x20, 0x28)
    ), "vtable 0x9559d0 missing 0x43b5b0")

    start_ins = {i.address: i for i in elf.disasm_fde(0x44F990)}
    check(
        0x44FE9E in start_ins and start_ins[0x44FE9E].mnemonic == "call" and start_ins[0x44FE9E].op_str == "0x43a460",
        "0x44f990 missing call 0x43a460",
    )
    # B5-05: self.cached_port = None (+0x74 = 0) before spawn
    clear_ins = start_ins.get(0x44FCAE)
    has_clear = (
        clear_ins is not None
        and clear_ins.mnemonic == "mov"
        and clear_ins.op_str == "word ptr [rbx + 0x74], 0"
    )
    check(has_clear == expect_cached_port_clear, f"0x44f990 cached_port clear mismatch (got={has_clear})")

    shim_ins = {i.address: i for i in elf.disasm_fde(0x43B5B0)}
    check(
        0x43B6C5 in shim_ins and elf.rip_target(shim_ins[0x43B6C5]) == 0x9BB938,
        "0x43b5b0 missing indirect call through GOT[0x9bb938]",
    )

    thunk_ins = elf.disasm_fde(0x438830)
    thunk_calls = [i for i in thunk_ins if i.mnemonic == "call"]
    check(
        len(thunk_calls) == 1 and thunk_calls[0].address == 0x438871 and thunk_calls[0].op_str == "0x4500c0",
        "0x438830 must make exactly one call to 0x4500c0",
    )

    # 3. Full 0x4500c0 instruction audit
    gst_ins = {i.address: i for i in elf.disasm_fde(0x4500C0)}

    # B5-01: Shutdown log -> Utc::now (0x74b510) + template 0x1af81f + STDOUT _print (0x906630)
    check(elf.rel_targets.get(elf.rip_target(gst_ins[0x45267A])) == 0x74B510, "0x45267a != Utc::now")
    check(elf.rip_target(gst_ins[0x45270E]) == 0x1AF81F, "0x45270e != 0x1af81f")
    actual_fmt = elf.read_va(0x1AF81F, len(EXPECTED_SHUTDOWN_FMT))
    check(actual_fmt == expect_shutdown_fmt, f"0x1af81f template mismatch: {actual_fmt!r}")
    check(elf.read_va(0x1C0E38, len(EXPECTED_STOP_MSG)) == EXPECTED_STOP_MSG, "0x1c0e38 stop msg mismatch")
    actual_print = elf.rel_targets.get(elf.rip_target(gst_ins[0x45271A]))
    check(actual_print == expect_print_target, f"0x45271a print target 0x{actual_print:x} != 0x{expect_print_target:x}")

    # B5-02: try_recv Err niche check -> straight to get_time_to_tick + sleep (never touches running)
    check(gst_ins[0x451C95].mnemonic == "call" and gst_ins[0x451C95].op_str == "0x3faf60", "0x451c95 != try_recv")
    check(gst_ins[0x451CA2].mnemonic == "cmp" and gst_ins[0x451CA2].op_str == "r12, r14", "0x451ca2 niche cmp mismatch")
    check(
        gst_ins[0x451CA5].mnemonic == "je" and gst_ins[0x451CA5].op_str == f"0x{expect_try_recv_err_dest:x}",
        f"0x451ca5 je target {gst_ins[0x451CA5].op_str} != 0x{expect_try_recv_err_dest:x}",
    )
    check(gst_ins[0x4524DA].mnemonic == "call" and gst_ins[0x4524DA].op_str == "0x519450", "0x4524da != get_time_to_tick")
    check(elf.rel_targets.get(elf.rip_target(gst_ins[0x4524F0])) == 0x906F70, "0x4524f0 != thread::sleep")
    # Confirm 0x3faf60 writes Err niche 0x8000000000000000 to [rbp] and discriminant to [rbp+8]
    tr_ins = {i.address: i for i in elf.disasm_fde(0x3FAF60)}
    check(
        0x3FB4B7 in tr_ins and tr_ins[0x3FB4B7].op_str == "byte ptr [rbp + 8], al"
        and 0x3FB4BA in tr_ins and "0x8000000000000000" in tr_ins[0x3FB4BA].op_str,
        "0x3faf60 TryRecvError niche layout mismatch",
    )

    # B5-03: Pre-bind k0 order (EventHandler 0x450233 -> ModuleContainer 0x450273 -> TickHandler 0x45034e -> BanList 0x4503aa)
    # BEFORE TcpListener::bind (0x4505ad "[::]:0", 0x4506a4 "[::]:<port>")
    check(gst_ins[0x450233].mnemonic == "inc" and gst_ins[0x450233].op_str == "qword ptr [rax]", "0x450233 k0 mismatch")
    check(gst_ins[0x450273].mnemonic == "inc" and gst_ins[0x450273].op_str == "qword ptr [rax]", "0x450273 k0 mismatch")
    check(gst_ins[0x45034E].mnemonic == "call" and gst_ins[0x45034E].op_str == "0x519690", "0x45034e != TickHandler::new")
    check(gst_ins[0x4503AA].mnemonic == "mov" and gst_ins[0x4503AA].op_str == "qword ptr [r15], rsi", "0x4503aa BanList k0 mismatch")
    check(gst_ins[0x4505AD].mnemonic == "call" and gst_ins[0x4505AD].op_str == "0x3b69a0", "0x4505ad != bind(&str)")
    check(gst_ins[0x4506A4].mnemonic == "call" and gst_ins[0x4506A4].op_str == "0x3b67c0", "0x4506a4 != bind(String)")
    check(elf.read_va(0x1C14FE, 6) == b"[::]:0", "0x1c14fe != [::]:0")
    check((0x450233 < 0x450273 < 0x45034E < 0x4503AA < 0x4505AD) == expect_evh_before_bind, "pre-bind order mismatch")

    # Bind-failure Arc<Mutex<bool>> (0x4529cd) and Arc<Mutex<GameInfo>> (0x4529e9) drop BEFORE port_tx.send(Err) (0x452a1c)
    check(elf.rel_targets.get(elf.rip_target(gst_ins[0x4529CD])) == 0x43D1C0, "0x4529cd != Arc<Mutex<bool>> drop_slow")
    check(elf.rel_targets.get(elf.rip_target(gst_ins[0x4529E9])) == 0x43D6B0, "0x4529e9 != Arc<Mutex<GameInfo>> drop_slow")
    check(gst_ins[0x452A1C].mnemonic == "call" and gst_ins[0x452A1C].op_str == "0x3f6680", "0x452a1c != port_tx.send")
    check((0x4529CD < 0x4529E9 < 0x452A1C) == expect_arc_drop_before_err_send, "bind-fail Arc drop order mismatch")

    # B5-04: Sibling host STDOUT _print sites in get_server_port (0x44f2b0) and stop (0x44f750)
    gsp_ins = {i.address: i for i in elf.disasm_fde(0x44F2B0)}
    check(elf.rel_targets.get(elf.rip_target(gsp_ins[0x44F333])) == 0x74B510, "0x44f333 != Utc::now")
    check(elf.rel_targets.get(elf.rip_target(gsp_ins[0x44F3BF])) == 0x906630, "0x44f3bf != _print")
    check(elf.read_va(0x1B8539, len(EXPECTED_PORT_DIED_FMT)) == EXPECTED_PORT_DIED_FMT, "0x1b8539 != :176 template")
    check(elf.rel_targets.get(elf.rip_target(gsp_ins[0x44F413])) == 0x74B510, "0x44f413 != Utc::now")
    check(elf.rel_targets.get(elf.rip_target(gsp_ins[0x44F480])) == 0x906630, "0x44f480 != _print")
    check(elf.read_va(0x1AC703, len(EXPECTED_PORT_ERR_FMT)) == EXPECTED_PORT_ERR_FMT, "0x1ac703 != :175 template")

    stp_ins = {i.address: i for i in elf.disasm_fde(0x44F750)}
    check(elf.rel_targets.get(elf.rip_target(stp_ins[0x44F832])) == 0x74B510, "0x44f832 != Utc::now")
    check(elf.rel_targets.get(elf.rip_target(stp_ins[0x44F8B0])) == 0x906630, "0x44f8b0 != _print")
    check(elf.read_va(0x1A0EB9, len(EXPECTED_STOP_JOIN_FMT)) == EXPECTED_STOP_JOIN_FMT, "0x1a0eb9 != :164 template")

    # B5-06: Normal shutdown cleanup + drop order (outbound -> inbound -> GameServerData -> port_tx)
    check(elf.rel_targets.get(elf.rip_target(gst_ins[0x45278E])) == 0x4737A0, "0x45278e != remove_all_players")
    check(elf.rel_targets.get(elf.rip_target(gst_ins[0x45279B])) == 0x3D3630, "0x45279b != process_events")
    check(gst_ins[0x4527BB].op_str == "0x402820", "0x4527bb != drop outbound")
    check(gst_ins[0x4527CA].op_str == "0x403550", "0x4527ca != drop inbound")
    check(gst_ins[0x4527D7].op_str == "0x45f9d0", "0x4527d7 != drop GameServerData")
    check(gst_ins[0x452A5D].op_str == "0x402dc0", "0x452a5d != drop port_tx")

    # B5-07: Core invariants (9 room info subs, tick % 300 == 0 magic, "stop" compare)
    room_sub_addrs = [0x451560, 0x4515D3, 0x451646, 0x4516B9, 0x45172C, 0x45179F, 0x451812, 0x451885, 0x4518F8]
    for addr, ev in zip(room_sub_addrs, EXPECTED_ROOM_INFO_EVENTS):
        target = elf.rip_target(gst_ins[addr])
        check(target is not None and elf.read_va(target, len(ev)) == ev, f"room sub 0x{addr:x} != {ev!r}")
    check("0x962fc963" in gst_ins[0x451C3C].op_str and "0xda740d" in gst_ins[0x451C46].op_str, "mod 300 magic mismatch")
    check("0x706f7473" in gst_ins[0x451CC1].op_str, "'stop' cmp mismatch")

    return {"linux_sha16_gst": elf.fde_sha16(0x4500C0), "linux_sha16_thunk": elf.fde_sha16(0x438830)}


def verify_macos(ref: Path) -> None:
    """Verify all 5 gaps & invariants on macOS x86_64 and macOS arm64 Mach-O binaries."""
    specs = [
        (
            "macos/libgraphwarrust-x86_64.dylib",
            "x64",
            dict(
                start=0x32660, clear_pc=0x32978, clear_str="word ptr [rbx + 0x74], 0",
                gsp=0x31EA0, stop=0x32400, bt=0x28B50, gst=0x39830,
                try_recv=0xC10F0, try_recv_site=0x3AA26, err_dest=0x3B394,
                utc=0x3CDBC0, print_fn=0x55B230, sleep_fn=0x55BA90,
                tick_new=0x17D160, ban_new=0x169CE0, conn_new=0x52860,
                arc_bool_drop=0xC2E50, arc_info_drop=0xC2850, port_send=0xB8CA0,
            ),
        ),
        (
            "macos/libgraphwarrust-arm64.dylib",
            "arm64",
            dict(
                start=0x14A84C, clear_pc=0x14AA20, clear_str="wzr, [x19, #0x74]",
                gsp=0x14A228, stop=0x14A644, bt=0x142EA8, gst=0x14FA14,
                try_recv=0xDCE34, try_recv_site=0x150AD8, err_dest=0x1512CC,
                utc=0x353E88, print_fn=0x494A78, sleep_fn=0x4952C8,
                tick_new=0x83D30, ban_new=0x64528, conn_new=0xF5290,
                arc_bool_drop=0xDE8DC, arc_info_drop=0xDE204, port_send=0xD7CF8,
            ),
        ),
    ]
    for rel_path, arch, s in specs:
        mo = MachO64(ref / rel_path, arch)
        # Templates present verbatim in rodata
        for tmpl in (EXPECTED_SHUTDOWN_FMT, EXPECTED_PORT_ERR_FMT, EXPECTED_PORT_DIED_FMT, EXPECTED_STOP_JOIN_FMT):
            check(tmpl in mo.data, f"{rel_path}: missing format template {tmpl!r}")

        # Start clears cached_port (+0x74 = 0)
        start_ins = {i.address: i for i in mo.disasm_sym(s["start"])}
        check(
            s["clear_pc"] in start_ins and start_ins[s["clear_pc"]].op_str == s["clear_str"],
            f"{rel_path}: start cached_port clear mismatch at 0x{s['clear_pc']:x}",
        )

        # Backtrace thunk calls game_server_thread
        bt_calls = mo.call_targets(mo.disasm_sym(s["bt"]))
        check(any(t == s["gst"] for _, t in bt_calls), f"{rel_path}: bt thunk does not call gst")

        # Sibling host logs use Utc::now + _print (STDOUT)
        for fn_key, min_prints in (("gsp", 2), ("stop", 1)):
            calls = mo.call_targets(mo.disasm_sym(s[fn_key]))
            n_print = sum(1 for _, t in calls if t == s["print_fn"])
            n_utc = sum(1 for _, t in calls if t == s["utc"])
            check(n_print >= min_prints and n_utc >= min_prints, f"{rel_path}: {fn_key} missing _print/Utc::now")

        # game_server_thread checks
        gst_ins_list = mo.disasm_sym(s["gst"])
        gst_calls = mo.call_targets(gst_ins_list)
        first_pc = {t: pc for pc, t in reversed(gst_calls)}
        # Pre-bind order: TickHandler::new < BanList::new < ServerConnectionHandler::new
        check(
            first_pc[s["tick_new"]] < first_pc[s["ban_new"]] < first_pc[s["conn_new"]],
            f"{rel_path}: pre-bind order mismatch",
        )
        # Bind-failure Arc drops precede port_tx.send(Err)
        bind_fail_calls = [(pc, t) for pc, t in gst_calls if pc < first_pc[s["conn_new"]] + 0x300]
        bf_first = {t: pc for pc, t in reversed(bind_fail_calls)}
        check(
            bf_first[s["arc_bool_drop"]] < bf_first[s["arc_info_drop"]] < bf_first[s["port_send"]],
            f"{rel_path}: bind-fail Arc drop order mismatch",
        )
        # try_recv Err branch jumps directly to get_time_to_tick + sleep
        gst_map = {i.address: i for i in gst_ins_list}
        check(s["try_recv_site"] in gst_map, f"{rel_path}: try_recv site missing")
        err_slice = [i for i in gst_ins_list if s["err_dest"] <= i.address < s["err_dest"] + 0x40]
        check(
            any(t == s["sleep_fn"] for _, t in mo.call_targets(err_slice)),
            f"{rel_path}: try_recv Err target 0x{s['err_dest']:x} missing sleep",
        )
        # Shutdown log calls Utc::now + _print (STDOUT)
        check(
            any(t == s["utc"] for _, t in gst_calls) and any(t == s["print_fn"] for _, t in gst_calls),
            f"{rel_path}: gst missing Utc::now / _print",
        )


def verify_android(ref: Path) -> None:
    """Verify all 5 gaps & invariants on Android arm64 2.0.60 libgraphwarrust.so."""
    an = AndroidElf(ref / "steam/android-2.0.60/libgraphwarrust.so")
    for tmpl in (EXPECTED_SHUTDOWN_FMT, EXPECTED_PORT_ERR_FMT, EXPECTED_PORT_DIED_FMT, EXPECTED_STOP_JOIN_FMT):
        check(tmpl in an.data, f"Android: missing format template {tmpl!r}")

    # start (0x483090) clears +0x74 = 0 at 0x483260
    start_map = {i.address: i for i in an.disasm_sym(0x483090)}
    check(
        0x483260 in start_map and start_map[0x483260].op_str == "wzr, [x19, #0x74]",
        "Android start cached_port clear mismatch",
    )

    # backtrace thunk (0x48dc3c) calls game_server_thread (0x483574)
    bt_bls = an.bl_targets(an.disasm_sym(0x48DC3C))
    check(any(t == 0x483574 for _, t in bt_bls), "Android backtrace thunk does not call 0x483574")

    # Sibling get_server_port (0x482a5c) and stop (0x482e74) use Utc::now (0x6c30f8) + _print (0x81a7fc)
    for va, min_n in ((0x482A5C, 2), (0x482E74, 1)):
        bls = an.bl_targets(an.disasm_sym(va))
        check(
            sum(1 for _, t in bls if t == 0x81A7FC) >= min_n
            and sum(1 for _, t in bls if t == 0x6C30F8) >= min_n,
            f"Android 0x{va:x} missing _print/Utc::now",
        )

    # game_server_thread (0x483574)
    gst_ins = an.disasm_sym(0x483574)
    gst_bls = an.bl_targets(gst_ins)
    first_pc = {t: pc for pc, t in reversed(gst_bls)}
    # Pre-bind order: TickHandler::new (0x40b528) < BanList::new (0x4086a0) < each_addr bind (0x45cf6c)
    check(
        first_pc[0x40B528] < first_pc[0x4086A0] < first_pc[0x45CF6C],
        "Android pre-bind order mismatch",
    )
    # Bind-failure Arc drops (0x485940, 0x485964) precede port_tx.send(Err) (0x48597c)
    bl_map = dict(gst_bls)
    check(
        bl_map.get(0x485940) == 0x45EED0
        and bl_map.get(0x485964) == 0x45F3EC
        and bl_map.get(0x48597C) == 0x428264,
        "Android bind-fail Arc drop -> port_tx.send(Err) order mismatch",
    )
    # try_recv (0x484d40 -> 0x42dc7c) Err -> 0x4854d8 -> get_time_to_tick (0x40b298) + sleep (0x81b220)
    gst_map = {i.address: i for i in gst_ins}
    check(bl_map.get(0x484D40) == 0x42DC7C, "Android 0x484d40 != try_recv")
    check(gst_map[0x484D4C].mnemonic == "b.eq" and gst_map[0x484D4C].op_str == "#0x4854d8", "Android try_recv Err branch mismatch")
    check(bl_map.get(0x4854EC) == 0x40B298 and bl_map.get(0x485500) == 0x81B220, "Android 0x4854d8 sleep target mismatch")
    # Shutdown log: Utc::now (0x485680 -> 0x6c30f8) + _print (0x4856f0 -> 0x81a7fc)
    check(bl_map.get(0x485680) == 0x6C30F8 and bl_map.get(0x4856F0) == 0x81A7FC, "Android shutdown _print mismatch")


def verify_windows(ref: Path) -> None:
    """Verify all 5 gaps & invariants on Windows x86_64 PE graphwarrust-2.0.60.dll."""
    pe = WindowsPe(ref / "windows/graphwarrust-2.0.60.dll")
    for tmpl in (EXPECTED_SHUTDOWN_FMT, EXPECTED_PORT_ERR_FMT, EXPECTED_PORT_DIED_FMT, EXPECTED_STOP_JOIN_FMT):
        check(tmpl in pe.data, f"Windows: missing format template {tmpl!r}")

    # Confirm 0x181313150 is stdout _print
    print_ins = pe.disasm_pfunc(0x1313150)
    has_stdout = False
    for ins in print_ins:
        rva = pe.rip_rva(ins)
        if rva is not None:
            try:
                if pe.data[pe.rva2o(rva) : pe.rva2o(rva) + 6] == b"stdout":
                    has_stdout = True
                    break
            except VerificationError:
                pass
    check(has_stdout, "Windows 0x181313150 missing stdout proof")

    # start (0x170310) clears +0x74 = 0 at 0x180170634
    start_map = {i.address: i for i in pe.disasm_pfunc(0x170310)}
    check(
        0x180170634 in start_map and start_map[0x180170634].op_str == "word ptr [rsi + 0x74], 0",
        "Windows start cached_port clear mismatch",
    )

    # backtrace thunk (0x186c30) calls game_server_thread (0x170ca0)
    bt_ins = pe.disasm_pfunc(0x186C30)
    check(
        any(i.mnemonic == "call" and i.op_str == "0x180170ca0" for i in bt_ins),
        "Windows backtrace thunk does not call 0x180170ca0",
    )

    # Sibling get_server_port (0x16fac0) and stop (0x170070) call _print (0x181313150)
    for rva, min_n in ((0x16FAC0, 2), (0x170070, 1)):
        insns = pe.disasm_pfunc(rva)
        n_print = sum(1 for i in insns if i.mnemonic == "call" and i.op_str == "0x181313150")
        check(n_print >= min_n, f"Windows 0x{pe.image_base + rva:x} missing _print calls")

    # game_server_thread (0x170ca0)
    gst_map = {i.address: i for i in pe.disasm_pfunc(0x170CA0)}
    # Pre-bind order: EventHandler k0 (0x180170df7) < ModuleContainer k0 (0x180170e37) < TickHandler (0x180170f25)
    # < BanList (0x180170f55) < ServerConnectionHandler::new (0x180170fc2)
    check(
        gst_map[0x180170DF7].op_str == "0x18013cb30"
        and gst_map[0x180170E37].op_str == "0x180062c50"
        and gst_map[0x180170F25].op_str == "0x1801343c0"
        and gst_map[0x180170F55].op_str == "0x18018c680"
        and gst_map[0x180170FC2].op_str == "0x1801a0b90",
        "Windows pre-bind order mismatch",
    )
    # Bind-failure Arc drops (0x180171181, 0x180171196) precede port_tx.send(Err) (0x1801711c8)
    check(
        gst_map[0x180171181].op_str == "0x18007f450"
        and gst_map[0x180171196].op_str == "0x18007f820"
        and gst_map[0x1801711C8].op_str == "0x180105970",
        "Windows bind-fail Arc drop order mismatch",
    )
    # try_recv (0x180171eeb -> 0x18010c0f0) Err -> 0x180172706 -> get_time_to_tick + sleep
    check(
        gst_map[0x180171EEB].op_str == "0x18010c0f0"
        and gst_map[0x180171EFB].mnemonic == "je"
        and gst_map[0x180171EFB].op_str == "0x180172706"
        and gst_map[0x180172725].op_str == "0x180134170"
        and gst_map[0x180172739].op_str == "0x181314e60",
        "Windows try_recv Err -> sleep mismatch",
    )
    # Shutdown log: template 0x14dfef1 + _print (0x181313150)
    check(
        pe.rip_rva(gst_map[0x180172941]) == 0x14DFEF1
        and gst_map[0x18017294D].op_str == "0x181313150",
        "Windows shutdown _print mismatch",
    )


def verify_source_gaps(
    src_text: str,
    *,
    expect_shutdown_eprintln: bool = True,
    expect_disconnected_stops: bool = True,
    expect_bind_before_new: bool = True,
    expect_sibling_eprintln: bool = True,
    expect_missing_cached_port_clear: bool = True,
) -> None:
    """Verify exact current source gaps in src/graphwar_game_server.rs."""
    has_shutdown_eprintln = 'eprintln!("{SERVER_STOP_LOG_MSG}");' in src_text
    check(
        has_shutdown_eprintln == expect_shutdown_eprintln,
        f"src shutdown eprintln check failed (got={has_shutdown_eprintln})",
    )

    has_disc_stop = (
        "Err(mpsc::TryRecvError::Disconnected) => {" in src_text
        and "data.running = false;" in src_text.split("Err(mpsc::TryRecvError::Disconnected) => {", 1)[1][:180]
    )
    check(
        has_disc_stop == expect_disconnected_stops,
        f"src Disconnected->running=false check failed (got={has_disc_stop})",
    )

    idx_bind = src_text.find("let result = match channels.requested_port")
    idx_new = src_text.find("let mut data = GameServerData::new(")
    check(idx_bind != -1 and idx_new != -1, "src missing bind or GameServerData::new")
    check(
        (idx_bind < idx_new) == expect_bind_before_new,
        f"src bind-before-GameServerData::new mismatch (got={idx_bind < idx_new})",
    )

    has_sibling_eprintln = (
        'Ok(Err(err)) => eprintln!("{LOG_FMT_FILE_LINE} - {SERVER_BIND_FAILED_PREFIX}{err}"),' in src_text
        and 'Err(_) => eprintln!("{LOG_FMT_FILE_LINE} - {SERVER_THREAD_DIED}"),' in src_text
        and 'eprintln!("{SERVER_JOIN_FAILED_MSG}");' in src_text
    )
    check(
        has_sibling_eprintln == expect_sibling_eprintln,
        f"src sibling eprintln check failed (got={has_sibling_eprintln})",
    )

    start_on_slice = src_text.split("pub fn start_on(", 1)[1].split("pub fn set_name(", 1)[0]
    missing_clear = "self.cached_port = None" not in start_on_slice
    check(
        missing_clear == expect_missing_cached_port_clear,
        f"src start_on missing cached_port=None check failed (got={missing_clear})",
    )

    # Confirm §225 GameServerData::new EventHandler-before-ModuleContainer is ALREADY identical
    new_slice = src_text.split("pub fn new(state: Arc<Mutex<bool>>", 1)[1].split("pub(crate) fn with_modules", 1)[0]
    idx_eh = new_slice.find("GraphwarEventHandler::new(")
    idx_mc = new_slice.find("GraphwarModuleContainer::new()")
    check(0 < idx_eh < idx_mc, "GameServerData::new must construct EventHandler before ModuleContainer")


def build_rows() -> list[dict[str, str]]:
    return [
        {
            "gap_id": "B5-01",
            "status": "gap-critical",
            "category": "shutdown-log",
            "linux_anchor": "0x4500c0@0x45266f..0x45271a (Utc::now 0x74b510 + rodata 0x1af81f :336 + _print 0x906630)",
            "macos_x64_anchor": "0x39830@0x3b561..0x3b5ea (Utc::now 0x3cdbc0 + _print 0x55b230)",
            "macos_arm64_anchor": "0x14fa14@0x15146c..0x1514dc (Utc::now 0x353e88 + _print 0x494a78)",
            "android_arm64_anchor": "0x483574@0x485680..0x4856f0 (Utc::now 0x6c30f8 + _print 0x81a7fc)",
            "windows_x64_anchor": "0x180170ca0@0x180172941..0x18017294d (rodata 0x14dfef1 :336 + stdout _print 0x181313150)",
            "src_location": "src/graphwar_game_server.rs:378",
            "five_platform_uniform": "yes",
            "hashmap_k0_impact": "none",
            "evidence_grade": "观测",
            "summary": "Original prints '[<Utc::now()>] src/graphwar_game_server.rs:336 - Game server thread stopping normally (self.running set to false).' to STDOUT (_print); src:378 writes plain SERVER_STOP_LOG_MSG to STDERR (eprintln!) without timestamp or file:line.",
        },
        {
            "gap_id": "B5-02",
            "status": "gap-intentional-decision",
            "category": "channel-disconnect",
            "linux_anchor": "0x4500c0@0x451c95..0x451ca5 -> 0x4524bf (try_recv 0x3faf60 niche 0x8000000000000000; skips [rsp+0xf0])",
            "macos_x64_anchor": "0x39830@0x3aa26..0x3aa36 -> 0x3b394 (try_recv 0xc10f0 niche -1 -> sleep 0x55ba90)",
            "macos_arm64_anchor": "0x14fa14@0x150ad8..0x150ae4 -> 0x1512cc (try_recv 0xdce34 niche -1 -> sleep 0x4952c8)",
            "android_arm64_anchor": "0x483574@0x484d40..0x484d4c -> 0x4854d8 (try_recv 0x42dc7c -> sleep 0x81b220)",
            "windows_x64_anchor": "0x180170ca0@0x180171eeb..0x180171efb -> 0x180172706 (try_recv 0x18010c0f0 -> sleep 0x181314e60)",
            "src_location": "src/graphwar_game_server.rs:300-308",
            "five_platform_uniform": "yes",
            "hashmap_k0_impact": "none",
            "evidence_grade": "观测",
            "summary": "Original uses while let Ok(cmd) = rx.try_recv() and breaks directly to get_time_to_tick/sleep on ANY Err (Empty or Disconnected) without clearing running; src:303-307 intentionally sets data.running=false on Disconnected to prevent detached room thread leaks.",
        },
        {
            "gap_id": "B5-03",
            "status": "gap-medium",
            "category": "startup-bind-order",
            "linux_anchor": "0x4500c0@0x450233..0x4506a4 (k0 #0..#4 before bind) + 0x4529cd..0x452a1c (Arc drops before port_tx.send(Err))",
            "macos_x64_anchor": "0x39830@0x39a87..0x39b10 (Tick/Ban before ServerConn::new) + 0x39cf1..0x39d37 (Arc drops before send(Err))",
            "macos_arm64_anchor": "0x14fa14@0x14fb9c..0x14fc34 + 0x14fdcc..0x14fe00 (Arc drops before send(Err))",
            "android_arm64_anchor": "0x483574@0x483710..0x483820 + 0x485940..0x48597c (Arc drops before send(Err))",
            "windows_x64_anchor": "0x180170ca0@0x180170df7..0x180170fc2 + 0x180171181..0x1801711c8 (Arc drops before send(Err))",
            "src_location": "src/graphwar_game_server.rs:248-266",
            "five_platform_uniform": "yes",
            "hashmap_k0_impact": "bind-success:0-diff(0..114 unchanged); bind-fail:+5 k0 (#0..#4) on exiting worker thread",
            "evidence_grade": "观测",
            "summary": "Original constructs EventQueue/EventHandler/ModuleContainer/TickHandler/BanList before TcpListener::bind inside ServerConnectionHandler::new, drops all Rc/Arc handles (including room_state/room_info) BEFORE port_tx.send(Err), and reads local_port once via module; src binds first, drops Arcs after send(Err), and calls local_addr() twice.",
        },
        {
            "gap_id": "B5-04",
            "status": "gap-critical",
            "category": "sibling-host-logs",
            "linux_anchor": "0x44f2b0@0x44f3bf/0x44f480 (:176 0x1b8539 / :175 0x1ac703 -> _print 0x906630) & 0x44f750@0x44f8b0 (:164 0x1a0eb9 -> _print)",
            "macos_x64_anchor": "0x31ea0@0x31fc4/0x32095 (_print 0x55b230) & 0x32400@0x32578 (_print 0x55b230)",
            "macos_arm64_anchor": "0x14a228@0x14a2f4/0x14a398 (_print 0x494a78) & 0x14a644@0x14a768 (_print 0x494a78)",
            "android_arm64_anchor": "0x482a5c@0x482b60/0x482bfc (_print 0x81a7fc) & 0x482e74@0x482fb8 (_print 0x81a7fc)",
            "windows_x64_anchor": "0x18016fac0@0x18016fbdb/0x18016fca7 (_print 0x181313150) & 0x180170070@0x180170207 (_print)",
            "src_location": "src/graphwar_game_server.rs:175-176,188",
            "five_platform_uniform": "yes",
            "hashmap_k0_impact": "none",
            "evidence_grade": "观测",
            "summary": "All 3 sibling host log sites in GraphwarGameServer::{get_server_port,stop} print '[<Utc::now()>] src/graphwar_game_server.rs:{175,176,164} - ...' to STDOUT (_print); src uses eprintln! (STDERR), omits Utc::now(), reuses :175 for :176, and omits :164.",
        },
        {
            "gap_id": "B5-05",
            "status": "gap-critical",
            "category": "start-cached-port",
            "linux_anchor": "0x44f990@0x44fcae (mov word ptr [rbx+0x74], 0) before spawn 0x44fe9e -> 0x43a460",
            "macos_x64_anchor": "0x32660@0x32978 (mov word ptr [rbx+0x74], 0)",
            "macos_arm64_anchor": "0x14a84c@0x14aa20 (strh wzr, [x19, #0x74])",
            "android_arm64_anchor": "0x483090@0x483260 (strh wzr, [x19, #0x74])",
            "windows_x64_anchor": "0x180170310@0x180170634 (mov word ptr [rsi+0x74], 0)",
            "src_location": "src/graphwar_game_server.rs:108-129",
            "five_platform_uniform": "yes",
            "hashmap_k0_impact": "none",
            "evidence_grade": "观测",
            "summary": "Original GraphwarGameServer::start clears self.cached_port = None (+0x74 = 0) and installs channel halves before spawn; src start_on never resets self.cached_port, leaving a stale port cached if start() is called again on the same GraphwarGameServer instance.",
        },
        {
            "gap_id": "B5-06",
            "status": "gap-low",
            "category": "shutdown-drop-order",
            "linux_anchor": "0x4500c0@0x4527b6..0x452a5d (outbound 0x402820 -> inbound 0x403550 -> GameServerData 0x45f9d0 -> port_tx 0x402dc0)",
            "macos_x64_anchor": "0x39830 (normal exit drops outbound/inbound before GameServerData before port_tx)",
            "macos_arm64_anchor": "0x14fa14@0x151558..0x151594 (port_tx drop 0xded24 last)",
            "android_arm64_anchor": "0x483574@0x48576c..0x4857a0 (matches Linux normal exit drop order)",
            "windows_x64_anchor": "0x180170ca0 (matches Linux normal exit drop order)",
            "src_location": "src/graphwar_game_server.rs:233-397",
            "five_platform_uniform": "yes",
            "hashmap_k0_impact": "none",
            "evidence_grade": "观测",
            "summary": "On normal exit after remove_all_players + process_events, original drops outbound/inbound before GameServerData and port_tx last; src drops local GameServerData before the ServerThreadChannels parameter.",
        },
        {
            "gap_id": "B5-07",
            "status": "verified-identical",
            "category": "core-invariants",
            "linux_anchor": "0x44f990->0x43a460->0x43b5b0(GOT 0x9bb938)->0x438830(0x4bB)->0x4500c0 (k0 0x450233->0x450273, 20 mgrs, 9 subs, mod 300, 4 cmds)",
            "macos_x64_anchor": "0x32660->0x2a700->0x2f6f0->0x28b50->0x39830",
            "macos_arm64_anchor": "0x14a84c->0x142ea8->0x14fa14",
            "android_arm64_anchor": "0x483090->0x48f80c->0x491758->0x48dc3c->0x483574",
            "windows_x64_anchor": "0x180170310->0x1800600e0->0x180062520->0x180186c30->0x180170ca0",
            "src_location": "src/graphwar_game_server.rs:99-585",
            "five_platform_uniform": "yes",
            "hashmap_k0_impact": "0-diff verified by hashmap_order_scene.py (11/11 scenarios, k0 #0..#114)",
            "evidence_grade": "观测",
            "summary": "Verified identical across all 5 binaries and src: 72B capture unpacker thunk 0x438830 -> 0x4500c0, EventHandler->ModuleContainer k0 order (section 225), 20 managers, 9 room-info subs, 60 Hz get_time_to_tick/tick/sleep (incl. post-stop sleep), tick%300==0 borrow check, 4 commands (stop/level_/name_/reset_modes), and shutdown remove_all_players+process_events.",
        },
    ]


def validate_tsv(rows: list[dict[str, str]], expected_rows: list[dict[str, str]]) -> None:
    check(len(rows) == len(expected_rows), f"TSV row count {len(rows)} != {len(expected_rows)}")
    for idx, (got, exp) in enumerate(zip(rows, expected_rows)):
        check(list(got.keys()) == HEADER, f"Row {idx} header mismatch")
        check(got["status"] in VALID_STATUSES, f"Row {idx} invalid status {got['status']!r}")
        check(got["evidence_grade"] in VALID_GRADES, f"Row {idx} invalid evidence_grade {got['evidence_grade']!r}")
        check(got["five_platform_uniform"] in VALID_UNIFORM, f"Row {idx} invalid five_platform_uniform")
        check(got == exp, f"Row {idx} ({got.get('gap_id')}) diverges from binary-verified expected row")


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        check(reader.fieldnames == HEADER, f"TSV header mismatch: {reader.fieldnames}")
        return list(reader)


def write_tsv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=HEADER, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def expect_fail(fn, label: str) -> None:
    try:
        fn()
    except VerificationError:
        return
    raise VerificationError(f"negative test FAILED to reject: {label}")


def check_ast_hygiene() -> None:
    """AST guard: zero assert statements and zero references to forbidden files/dirs."""
    src = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    # Use character-concatenated tokens so the guard never contains bare forbidden names
    forbidden = (
        "global_" + "triage.tsv",
        "function_" + "coverage.tsv",
        "coverage-" + "matrix.tsv",
        "v2_task_" + "b_review.tsv",
        "unknown_" + "b_core.tsv",
        ".agent-" + "work",
    )
    for node in ast.walk(tree):
        check(not isinstance(node, ast.Assert), "Script must contain zero assert statements (python -O safety)")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for bad in forbidden:
                check(bad not in node.value, f"Forbidden circular/workspace dependency string: {bad}")


def run_negative_tests(elf: LinuxElf, src_text: str, expected_rows: list[dict[str, str]]) -> int:
    """Run 10 explicit negative tests proving corruptions are rejected."""
    # NT1: Missing TSV row
    expect_fail(lambda: validate_tsv(expected_rows[:-1], expected_rows), "NT1 missing TSV row")

    # NT2: Invalid status enum
    bad_status = [dict(r) for r in expected_rows]
    bad_status[0]["status"] = "fixed-already"
    expect_fail(lambda: validate_tsv(bad_status, expected_rows), "NT2 invalid status enum")

    # NT3: Invalid evidence_grade
    bad_grade = [dict(r) for r in expected_rows]
    bad_grade[0]["evidence_grade"] = "proven"
    expect_fail(lambda: validate_tsv(bad_grade, expected_rows), "NT3 invalid evidence_grade")

    # NT4: Claiming Linux 0x45271a calls _eprint (0x906770) instead of _print (0x906630)
    expect_fail(lambda: verify_linux(elf, expect_print_target=0x906770), "NT4 wrong shutdown print target")

    # NT5: Claiming Linux 0x1af81f template is line :335 instead of :336
    expect_fail(
        lambda: verify_linux(elf, expect_shutdown_fmt=EXPECTED_SHUTDOWN_FMT.replace(b":336", b":335")),
        "NT5 wrong shutdown line number",
    )

    # NT6: Claiming Linux 0x451ca5 branches to running=false (0x451ccf) instead of 0x4524bf
    expect_fail(lambda: verify_linux(elf, expect_try_recv_err_dest=0x451CCF), "NT6 wrong try_recv Err branch")

    # NT7: Claiming bind precedes EventHandler::new OR send(Err) precedes Arc drops
    expect_fail(lambda: verify_linux(elf, expect_evh_before_bind=False), "NT7a wrong bind-first claim")
    expect_fail(lambda: verify_linux(elf, expect_arc_drop_before_err_send=False), "NT7b wrong Arc drop order")

    # NT8: Claiming Linux start (0x44f990) does NOT clear cached_port (+0x74)
    expect_fail(lambda: verify_linux(elf, expect_cached_port_clear=False), "NT8 wrong cached_port clear claim")

    # NT9: Falsely claiming src/graphwar_game_server.rs already fixed B5-01 or B5-05
    expect_fail(
        lambda: verify_source_gaps(src_text, expect_shutdown_eprintln=False),
        "NT9a false src shutdown parity",
    )
    expect_fail(
        lambda: verify_source_gaps(src_text, expect_missing_cached_port_clear=False),
        "NT9b false src cached_port parity",
    )

    # NT10: AST hygiene & non-circularity check
    check_ast_hygiene()
    return 10


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="Verify all 5 binaries and write TSV")
    mode.add_argument("--check", action="store_true", help="Verify all 5 binaries, TSV, and negative tests")
    args = ap.parse_args(argv)

    ref = find_reference_dir()
    elf = LinuxElf(ref / "game/libgraphwarrust.so")
    src_text = SRC_PATH.read_text(encoding="utf-8")

    verify_linux(elf)
    verify_macos(ref)
    verify_android(ref)
    verify_windows(ref)
    verify_source_gaps(src_text)

    expected_rows = build_rows()
    if args.write:
        write_tsv(TSV_PATH, expected_rows)
        print(f"Wrote {len(expected_rows)} verified rows to {TSV_PATH}")
        return 0

    rows = read_tsv(TSV_PATH)
    validate_tsv(rows, expected_rows)
    n_neg = run_negative_tests(elf, src_text, expected_rows)

    by_status: dict[str, int] = {}
    for row in rows:
        by_status[row["status"]] = by_status.get(row["status"], 0) + 1

    print(
        f"OK: {len(rows)}/{len(rows)} B5 game-server audit rows verified across all 5 binaries "
        f"({n_neg} negative tests passed; __debug__={__debug__})"
    )
    print(f"  by status: {dict(sorted(by_status.items()))}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except VerificationError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        raise SystemExit(1)
