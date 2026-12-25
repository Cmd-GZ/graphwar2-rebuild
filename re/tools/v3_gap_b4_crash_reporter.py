#!/usr/bin/env python3
"""Standalone 5-platform binary & source-gap verifier for Campaign v3 Task B4:
0x438220 (GraphwarCrashReporter startup/exit call chain & inlined worker closure).

Design guarantees:
  1. Strictly offline: inspects ONLY local read-only shipping 2.0.60 binaries
     (Linux x86_64 ELF, macOS x86_64/arm64 Mach-O, Android arm64 ELF, Windows
     x86_64 PE), local Rust source files (`src/graphwar_crash_reporter.rs`,
     `src/graphwar_root_node.rs`, `src/backtracer.rs`, `Cargo.toml`), and its
     own fixture TSV (`re/fixtures/v3_gap_b4_crash_reporter.tsv`). Never makes
     network calls, never sends crash logs, never reads triage/prior-campaign
     TSVs or scratch directories.
  2. `python -O` safe: zero `assert` statements; every check raises explicit
     `VerificationError` (verified by an AST self-audit).
  3. Includes 10 negative tests proving corrupted TSVs, wrong binary constants/
     offsets/call-graphs, false source-parity claims, and circular/network deps
     are rejected.

Usage:
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python re/tools/v3_gap_b4_crash_reporter.py --write
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python re/tools/v3_gap_b4_crash_reporter.py --check
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python -O re/tools/v3_gap_b4_crash_reporter.py --check
"""
from __future__ import annotations

import argparse
import ast
import collections
import csv
import hashlib
import re
import struct
import subprocess
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

SCRIPT_DIR = Path(__file__).resolve().parent
RE_DIR = SCRIPT_DIR.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures" / "v3_gap_b4_crash_reporter.tsv"

EXPECTED_SHA256 = {
    "linux_x64": "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
    "macos_x64": "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6",
    "macos_arm64": "a3569009a5f1aea6eaecd37d41633d8aaa8659779828967d46103243fb33ed31",
    "android_arm64": "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
    "windows_x64": "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
}

BIN_RELPATHS = {
    "linux_x64": "game/libgraphwarrust.so",
    "macos_x64": "macos/libgraphwarrust-x86_64.dylib",
    "macos_arm64": "macos/libgraphwarrust-arm64.dylib",
    "android_arm64": "steam/android-2.0.60/libgraphwarrust.so",
    "windows_x64": "windows/graphwarrust-2.0.60.dll",
}

HEADER = [
    "record_id",
    "kind",
    "linux_va",
    "linux_fde_size",
    "linux_fde_sha256_16",
    "role",
    "concrete_symbol",
    "macos_x64_va",
    "macos_arm64_va",
    "android_arm64_va",
    "windows_x64_va",
    "src_status",
    "evidence_grade",
    "evidence_detail",
]

VALID_KINDS = frozenset({"call_chain", "platform_cfg"})
VALID_SRC_STATUS = frozenset({
    "identical",
    "missing-prod-impl",
    "unwired-call-site",
    "minor-diff",
    "platform-cfg-only",
})
VALID_GRADES = frozenset({"逐位", "观测", "推断", "未知"})

# Expected Linux FDE boundaries for the full B4 call chain + signal prologue.
EXPECTED_LINUX_FDES: dict[int, tuple[int, str]] = {
    0x3A22F0: (0xB1E, "GraphwarRootNode::init"),
    0x3A2E10: (0x26C8, "GraphwarRootNode::ready"),
    0x4B8BD0: (0x401, "Backtracer::install_panic_log_hook"),
    0x4B9490: (0x9B, "Linux SIGUSR1/SIGUSR2 backtrace signal handler"),
    0x4C5FA0: (0x575, "GraphwarCrashReporter::send_pending_report"),
    0x439850: (0x628, "std::thread::lifecycle::spawn_unchecked<send_pending_report::closure#0>"),
    0x43AE20: (0x244, "call_once::shim<spawn_unchecked<send_pending_report::closure#0>::closure#1>"),
    0x438220: (0x523, "__rust_begin_short_backtrace<send_pending_report::closure#0>"),
    0x4C6520: (0x480, "GraphwarCrashReporter::resolve_default_address"),
    0x4C5E60: (0x132, "GraphwarCrashReporter::clear_report"),
}

# Expected decoded .rodata compact format templates (Linux x86_64).
EXPECTED_LINUX_TEMPLATES: dict[int, list[tuple[str, ...]]] = {
    0x1AA186: [("LIT", "["), ("PH",), ("LIT", "] src/graphwar_root_node.rs:1234 - "), ("PH",), ("LIT", "\n")],
    0x1A6B28: [("LIT", "Failed to parse --crash_report_address: "), ("PH",), ("LIT", ".")],
    0x1B3318: [("LIT", "["), ("PH",), ("LIT", "] src/graphwar_crash_reporter.rs:54 - "), ("PH",), ("LIT", "\n")],
    0x1B3346: [("LIT", "["), ("PH",), ("LIT", "] src/graphwar_crash_reporter.rs:62 - "), ("PH",), ("LIT", "\n")],
    0x1AA23C: [("LIT", "Crash report sent to "), ("PH",), ("LIT", ".")],
    0x1A49A6: [("LIT", "["), ("PH",), ("LIT", "] src/graphwar_crash_reporter.rs:65 - "), ("PH",), ("LIT", "\n")],
    0x1B0F57: [("LIT", "Failed to send crash report to "), ("PH",), ("LIT", ": "), ("PH",), ("LIT", ".")],
    0x1A3C3A: [("LIT", "["), ("PH",), ("LIT", "] src/graphwar_crash_reporter.rs:68 - "), ("PH",), ("LIT", "\n")],
    0x1B28FE: [("LIT", "Failed to connect to crash report server at "), ("PH",), ("LIT", ": "), ("PH",), ("LIT", ".")],
    0x1A0F09: [("LIT", "["), ("PH",), ("LIT", "] src/graphwar_crash_reporter.rs:82 - "), ("PH",), ("LIT", "\n")],
    0x1A96C6: [("LIT", "Failed to parse global server address for crash reporting: "), ("PH",), ("LIT", ".")],
    0x1A4A73: [("LIT", "["), ("PH",), ("LIT", "] src/graphwar_crash_reporter.rs:87 - "), ("PH",), ("LIT", "\n")],
    0x1AE253: [("LIT", "["), ("PH",), ("LIT", "] src/graphwar_crash_reporter.rs:92 - "), ("PH",), ("LIT", "\n")],
    0x1AD503: [("LIT", "["), ("PH",), ("LIT", "] src/graphwar_crash_reporter.rs:100 - "), ("PH",), ("LIT", "\n")],
    0x1A62A5: [("LIT", "Failed to clear crash log at "), ("PH",), ("LIT", ": "), ("PH",), ("LIT", ".")],
}


class VerificationError(RuntimeError):
    """Explicit verification failure (never stripped by python -O)."""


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


def read_uleb128(buf: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return val, pos
        shift += 7


def read_sleb128(buf: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        shift += 7
        if (b & 0x80) == 0:
            if shift < 64 and (b & 0x40):
                val |= -(1 << shift)
            return val, pos


def decode_eh_ptr(buf: bytes, pos: int, enc: int, base_va: int) -> tuple[int, int]:
    fmt = enc & 0x0F
    app = enc & 0x70
    here = base_va + pos
    if enc == 0xFF:
        return 0, pos
    if fmt == 0x00 or fmt == 0x04:
        val = struct.unpack_from("<Q", buf, pos)[0]
        pos += 8
    elif fmt == 0x03:
        val = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
    elif fmt == 0x0B:
        val = struct.unpack_from("<i", buf, pos)[0]
        pos += 4
    elif fmt == 0x0C:
        val = struct.unpack_from("<q", buf, pos)[0]
        pos += 8
    elif fmt == 0x01:
        val, pos = read_uleb128(buf, pos)
    elif fmt == 0x09:
        val, pos = read_sleb128(buf, pos)
    elif fmt == 0x02:
        val = struct.unpack_from("<H", buf, pos)[0]
        pos += 2
    elif fmt == 0x0A:
        val = struct.unpack_from("<h", buf, pos)[0]
        pos += 2
    else:
        raise VerificationError(f"unsupported eh_frame ptr encoding 0x{enc:02x}")
    if app == 0x10:  # DW_EH_PE_pcrel
        val = (here + val) & 0xFFFFFFFFFFFFFFFF
    elif app != 0x00:
        raise VerificationError(f"unsupported eh_frame app encoding 0x{enc:02x}")
    return val, pos


def parse_eh_frame_fdes(data: bytes, eh_va: int) -> list[tuple[int, int]]:
    """Minimal self-contained DWARF .eh_frame FDE start/size parser."""
    cies: dict[int, tuple[int, bool]] = {}
    fdes: list[tuple[int, int]] = []
    pos = 0
    n = len(data)
    while pos + 4 <= n:
        length = struct.unpack_from("<I", data, pos)[0]
        if length == 0:
            break
        rec_start = pos + 4
        if length == 0xFFFFFFFF:
            length = struct.unpack_from("<Q", data, pos + 4)[0]
            rec_start = pos + 12
        rec_end = rec_start + length
        cie_id = struct.unpack_from("<I", data, rec_start)[0]
        if cie_id == 0:
            p = rec_start + 4
            version = data[p]
            p += 1
            aug_end = data.index(0, p)
            aug = data[p:aug_end].decode("ascii", "replace")
            p = aug_end + 1
            if version >= 4:
                p += 2
            _, p = read_uleb128(data, p)  # code align
            _, p = read_sleb128(data, p)  # data align
            if version == 1:
                p += 1
            else:
                _, p = read_uleb128(data, p)
            fde_enc = 0x00
            has_aug = "z" in aug
            if has_aug:
                aug_len, p = read_uleb128(data, p)
                aug_stop = p + aug_len
                for ch in aug[1:]:
                    if ch == "R":
                        fde_enc = data[p]
                        p += 1
                    elif ch == "L":
                        p += 1
                    elif ch == "P":
                        penc = data[p]
                        p += 1
                        _, p = decode_eh_ptr(data, p, penc, eh_va)
                    elif ch == "S":
                        pass
                p = aug_stop
            cies[pos] = (fde_enc, has_aug)
        else:
            cie_off = rec_start - cie_id
            fde_enc, _ = cies[cie_off]
            p = rec_start + 4
            pc_begin, p = decode_eh_ptr(data, p, fde_enc, eh_va)
            pc_range, _ = decode_eh_ptr(data, p, fde_enc & 0x0F, eh_va)
            if pc_range > 0:
                fdes.append((pc_begin, pc_begin + pc_range))
        pos = rec_end
    fdes.sort()
    return fdes


class LinuxElf:
    """Self-contained ELF64 x86-64 reader for Linux 2.0.60 libgraphwarrust.so."""

    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        self.sha256 = hashlib.sha256(self.data).hexdigest()
        check(
            self.sha256 == EXPECTED_SHA256["linux_x64"],
            f"Linux ELF sha256 mismatch: {self.sha256}",
        )
        check(self.data[:4] == b"\x7fELF" and self.data[4] == 2, "not ELF64")
        e_shoff = struct.unpack_from("<Q", self.data, 40)[0]
        e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", self.data, 58)
        shstr_off = struct.unpack_from("<Q", self.data, e_shoff + e_shstrndx * e_shentsize + 24)[0]
        self.secs: dict[str, dict[str, int]] = {}
        self.sec_list: list[dict[str, int]] = []
        for i in range(e_shnum):
            o = e_shoff + i * e_shentsize
            sh_name, sh_type, _flags, sh_addr, sh_offset, sh_size = struct.unpack_from(
                "<IIQQQQ", self.data, o
            )
            end = self.data.index(0, shstr_off + sh_name)
            name = self.data[shstr_off + sh_name : end].decode("ascii", "replace")
            rec = {"name": name, "type": sh_type, "addr": sh_addr, "offset": sh_offset, "size": sh_size}
            self.secs[name] = rec
            self.sec_list.append(rec)

        eh = self.secs[".eh_frame"]
        self.fdes = parse_eh_frame_fdes(
            self.data[eh["offset"] : eh["offset"] + eh["size"]], eh["addr"]
        )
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
        self._ref_cache: dict[frozenset[int], dict[int, list[tuple[int, int, str, str]]]] = {}

    def rd(self, va: int, n: int) -> bytes:
        for s in self.sec_list:
            if s["size"] and s["addr"] <= va < s["addr"] + s["size"] and s["type"] != 8:
                off = s["offset"] + (va - s["addr"])
                return self.data[off : off + n]
        return b""

    def fde_bytes(self, va: int) -> bytes:
        check(va in self.fde_map, f"0x{va:x} is not an FDE start")
        return self.rd(va, self.fde_map[va] - va)

    def fde_sha256_16(self, va: int) -> str:
        return hashlib.sha256(self.fde_bytes(va)).hexdigest()[:16]

    def disasm_fde(self, va: int) -> list:
        return list(self.md.disasm(self.fde_bytes(va), va))

    def decode_fmt_template(self, va: int) -> list[tuple[str, ...]]:
        b = self.rd(va, 256)
        pieces: list[tuple[str, ...]] = []
        i = 0
        while i < len(b):
            tag = b[i]
            if tag == 0:
                break
            if tag < 0x80:
                pieces.append(("LIT", b[i + 1 : i + 1 + tag].decode("utf-8", "replace")))
                i += 1 + tag
            elif tag == 0xC0:
                pieces.append(("PH",))
                i += 1
            else:
                raise VerificationError(f"unexpected compact template tag 0x{tag:02x} at 0x{va:x}")
        return pieces


def scan_linux_refs(elf: LinuxElf, targets: set[int]) -> dict[int, list[tuple[int, int, str, str]]]:
    """Exhaustively scan .text FDEs for direct call/jmp, RIP-direct, and GOT refs (cached)."""
    key = frozenset(targets)
    if key in elf._ref_cache:
        return elf._ref_cache[key]
    text = elf.secs[".text"]
    lo_t, hi_t = text["addr"], text["addr"] + text["size"]
    slot_to_target: dict[int, int] = {}
    for t in targets:
        for slot in elf.rel_by_target.get(t, []):
            slot_to_target[slot] = t
    out: dict[int, list[tuple[int, int, str, str]]] = collections.defaultdict(list)
    for lo, hi in elf.fdes:
        if not (lo_t <= lo < hi_t):
            continue
        for ins in elf.md.disasm(elf.rd(lo, hi - lo), lo):
            for op in ins.operands:
                if op.type == X86_OP_IMM and ins.mnemonic in ("call", "jmp"):
                    t = op.imm & 0xFFFFFFFFFFFFFFFF
                    if t in targets:
                        out[t].append((lo, ins.address, ins.mnemonic, "direct"))
                elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    tgt = (ins.address + ins.size + op.mem.disp) & 0xFFFFFFFFFFFFFFFF
                    if tgt in targets:
                        out[tgt].append((lo, ins.address, ins.mnemonic, "rip-direct"))
                    elif tgt in slot_to_target:
                        out[slot_to_target[tgt]].append((lo, ins.address, ins.mnemonic, f"GOT[0x{tgt:x}]"))
    elf._ref_cache[key] = out
    return out


def verify_linux_chain(
    elf: LinuxElf,
    *,
    expected_timeout_secs: int = 10,
    expected_port: int = 42972,
    expected_root_offset: int = 0x1600,
    expected_worker_callers: int = 1,
    expected_send_callers: int = 1,
) -> dict[int, tuple[int, str]]:
    """Deep machine-code verification of Linux 2.0.60 crash-reporter chain."""
    meta: dict[int, tuple[int, str]] = {}
    for va, (exp_sz, label) in EXPECTED_LINUX_FDES.items():
        check(va in elf.fde_map, f"missing Linux FDE 0x{va:x} ({label})")
        actual_sz = elf.fde_map[va] - va
        check(
            actual_sz == exp_sz,
            f"FDE 0x{va:x} ({label}) size 0x{actual_sz:x} != expected 0x{exp_sz:x}",
        )
        meta[va] = (actual_sz, elf.fde_sha256_16(va))

    # 1. Exhaustive caller census across .text
    targets = {0x4C5E60, 0x4C5FA0, 0x4C6520, 0x439850, 0x43AE20, 0x438220, 0x4B8BD0}
    refs = scan_linux_refs(elf, targets)
    check(len(refs[0x4B8BD0]) == 1 and refs[0x4B8BD0][0][:2] == (0x3A2E10, 0x3A2E4F),
          f"unexpected Backtracer::install_panic_log_hook callers: {refs[0x4B8BD0]}")
    check(len(refs[0x4C5FA0]) == expected_send_callers and refs[0x4C5FA0][0][:2] == (0x3A2E10, 0x3A2E7E),
          f"unexpected send_pending_report callers: {refs[0x4C5FA0]}")
    check(len(refs[0x439850]) == 1 and refs[0x439850][0][:2] == (0x4C5FA0, 0x4C61EF),
          f"unexpected spawn_unchecked callers: {refs[0x439850]}")
    check(len(refs[0x438220]) == expected_worker_callers
          and refs[0x438220][0] == (0x43AE20, 0x43AF5B, "call", "GOT[0x9bb918]"),
          f"unexpected 0x438220 callers: {refs[0x438220]}")
    check(len(refs[0x4C6520]) == 1 and refs[0x4C6520][0][:2] == (0x438220, 0x438242),
          f"unexpected resolve_default_address callers: {refs[0x4C6520]}")
    check(len(refs[0x4C5E60]) == 1 and refs[0x4C5E60][0][:2] == (0x438220, 0x438628),
          f"unexpected clear_report callers: {refs[0x4C5E60]}")
    check(elf.rel_by_target.get(0x438220) == [0x9BB918],
          f"unexpected rela.dyn slots for 0x438220: {elf.rel_by_target.get(0x438220)}")

    # 2. Vtable 0x955990 (spawn_unchecked::{closure#1}): drop=0x43c1e0, sz=0x78, align=8, call_once=0x43ae20
    check(elf.rel.get(0x955990) == 0x43C1E0, "vt 0x955990 drop mismatch")
    check(struct.unpack("<Q", elf.rd(0x955998, 8))[0] == 0x78, "vt 0x955990 size != 0x78")
    check(struct.unpack("<Q", elf.rd(0x9559A0, 8))[0] == 8, "vt 0x955990 align != 8")
    check(elf.rel.get(0x9559A8) == 0x43AE20, "vt 0x955990 call_once != 0x43ae20")

    # 3. GraphwarRootNode::init (0x3a22f0) stores Option<SocketAddr> at [r15 + expected_root_offset]
    init_insns = elf.disasm_fde(0x3A22F0)
    off_hex = hex(expected_root_offset)
    off_hi_hex = hex(expected_root_offset + 0x10)
    has_init_store = any(off_hex in ins.op_str for ins in init_insns) and any(
        off_hi_hex in ins.op_str for ins in init_insns
    )
    check(has_init_store, f"GraphwarRootNode::init missing crash_report_address store at {off_hex}")

    # 4. GraphwarRootNode::ready (0x3a2e10) prologue: SIGUSR1(10)/SIGUSR2(12) -> Backtracer -> send_pending_report([r12+0x1600])
    ready_insns = elf.disasm_fde(0x3A2E10)
    head = ready_insns[:30]
    sig_imms = [ins.operands[1].imm for ins in head if ins.mnemonic == "mov" and ins.op_str.startswith("edi, ")]
    check(sig_imms[:2] == [10, 12], f"Linux ready SIGUSR1/SIGUSR2 imms mismatch: {sig_imms[:2]}")
    has_ready_load = any(off_hex in ins.op_str for ins in head) and any(
        off_hi_hex in ins.op_str for ins in head
    )
    check(has_ready_load, f"GraphwarRootNode::ready missing load of crash_report_address at {off_hex}")

    # 5. send_pending_report (0x4c5fa0): FileAccess::open("user://crash_log.txt", 1), get_as_text, close BEFORE trim, globalize_path, spawn
    spr_insns = elf.disasm_fde(0x4C5FA0)
    check(elf.rd(0x1C2B89, 20) == b"user://crash_log.txt", "CRASH_LOG_PATH rodata mismatch")
    check(elf.rd(0x1C2E0B, 22) == b"failed to spawn thread", "spawn expect msg rodata mismatch")
    spr_call_seq = []
    for ins in spr_insns:
        if ins.mnemonic == "call":
            op = ins.operands[0]
            if op.type == X86_OP_IMM:
                spr_call_seq.append((ins.address, op.imm & 0xFFFFFFFFFFFFFFFF))
            elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                t = (ins.address + ins.size + op.mem.disp) & 0xFFFFFFFFFFFFFFFF
                if t in elf.rel:
                    spr_call_seq.append((ins.address, elf.rel[t]))
    expected_subseq = [
        (0x4C5FCA, 0x3EACF0),  # FileAccess::open
        (0x4C5FFF, 0x8B46B0),  # FileAccess::get_as_text
        (0x4C60AE, 0x8B4F10),  # FileAccess::close (BEFORE trim!)
        (0x4C60BC, 0x502700),  # str::trim
        (0x4C60CA, 0x8901D0),  # ProjectSettings::singleton
        (0x4C6101, 0x39F290),  # ProjectSettings::globalize_path
        (0x4C61EF, 0x439850),  # spawn_unchecked
    ]
    for item in expected_subseq:
        check(item in spr_call_seq, f"send_pending_report missing expected call {item}")

    # 6. Worker closure 0x438220: connect_timeout(10s), write_all, log 62, clear_report, close(fd)
    wk_insns = elf.disasm_fde(0x438220)
    by_addr = {ins.address: ins for ins in wk_insns}
    check(by_addr[0x438380].mnemonic == "mov" and by_addr[0x438380].operands[1].imm == expected_timeout_secs,
          f"connect_timeout seconds != {expected_timeout_secs} at 0x438380")
    check(by_addr[0x438388].mnemonic == "xor" and by_addr[0x438388].op_str == "ecx, ecx",
          "connect_timeout nanos != 0 at 0x438388")
    check(by_addr[0x43838A].mnemonic == "call" and elf.rel.get(0x9BAFD0) == 0x8F40A0,
          "missing TcpStream::connect_timeout at 0x43838a")
    check(by_addr[0x4384B9].mnemonic == "call" and by_addr[0x4384B9].operands[0].imm == 0x45D390,
          "missing TcpStream::write_all at 0x4384b9")
    check(by_addr[0x438600].mnemonic == "call" and elf.rel.get(0x9BA770) == 0x906630,
          "missing line 62 stdout _print at 0x438600")
    check(by_addr[0x438628].mnemonic == "call" and by_addr[0x438628].operands[0].imm == 0x4C5E60,
          "missing clear_report at 0x438628")
    check(by_addr[0x438631].mnemonic == "call" and elf.sym_rel.get(0x9BA980) == "close",
          "missing socket close after clear_report at 0x438631")
    check(elf.rd(0x1C04FB, 0x45) == b"Crash report pending but no crash report server address is available.",
          "line 54 no-address string mismatch")

    # 7. resolve_default_address (0x4c6520): URL, reqwest::blocking::get (default 30s), Response::text (no error_for_status), port 42972 (0xa7dc), IPv6 flowinfo/scope_id zeroing
    check(elf.rd(0x1C2E21, 0x27) == b"https://graphwar.com/graphwar_II_ip.txt", "GLOBAL_SERVER_URL mismatch")
    check(elf.rd(0x1C2E48, 0x38) == b"Failed to get global server address for crash reporting.", "line 87/92 msg mismatch")
    rda_by = {ins.address: ins for ins in elf.disasm_fde(0x4C6520)}
    check(rda_by[0x4C6545].operands[0].imm == 0x461680, "missing reqwest::blocking::get at 0x4c6545")
    check(elf.rel.get(0x9BBD50) == 0x52F450 and rda_by[0x4C664C].mnemonic == "call",
          "missing Response::text at 0x4c664c")
    check(rda_by[0x4C6858].operands[1].imm == expected_port, f"IPv4 port != {expected_port} at 0x4c6858")
    check(rda_by[0x4C6880].operands[1].imm == expected_port, f"IPv6 port != {expected_port} at 0x4c6880")
    check(rda_by[0x4C6878].op_str == "qword ptr [rbx + 0x14], 0", "IPv6 flowinfo/scope_id zeroing missing")
    # Default reqwest ClientBuilder timeout (30s = 0x1e) in 0x599ab0
    cb_insns = elf.disasm_fde(0x599AB0)
    check(any(ins.mnemonic == "mov" and "0x1e" in ins.op_str for ins in cb_insns[:15]),
          "reqwest ClientBuilder::new missing default 30s timeout (0x1e)")

    # 8. clear_report (0x4c5e60): fs::write(path, &[]) with dangling ptr=1, len=0
    cr_by = {ins.address: ins for ins in elf.disasm_fde(0x4C5E60)}
    check(cr_by[0x4C5E72].op_str == "edx, 1" and cr_by[0x4C5E77].op_str == "ecx, ecx",
          "clear_report empty slice (&[]) args mismatch")
    check(elf.rel.get(0x9BC058) == 0x90B440 and cr_by[0x4C5E79].mnemonic == "call",
          "clear_report missing std::fs::write::inner at 0x4c5e79")

    # 9. Verify all 15 compact .rodata format templates
    for va, exp_tmpl in EXPECTED_LINUX_TEMPLATES.items():
        actual = elf.decode_fmt_template(va)
        check(actual == exp_tmpl, f"template mismatch at 0x{va:x}: {actual} != {exp_tmpl}")

    return meta


def verify_cross_platform(ref: Path) -> None:
    """Verify binary identities, symbols, call chains, and #[cfg] parity across all 5 platforms."""
    # Check SHA-256 + rustls/SIGUSR across all 5 shipping binaries
    for key, relp in BIN_RELPATHS.items():
        p = ref / relp
        check(p.is_file(), f"missing reference binary {p}")
        data = p.read_bytes()
        h = hashlib.sha256(data).hexdigest()
        check(h == EXPECTED_SHA256[key], f"{key} sha256 mismatch: {h}")
        check(data.count(b"rustls") > 0, f"{key} unexpectedly lacks rustls")
        check(data.count(b"schannel") == 0 and data.count(b"native_tls") == 0,
              f"{key} unexpectedly contains native-tls/schannel")
        bt_cnt = data.count(b"Backtrace: ")
        if key == "linux_x64":
            check(bt_cnt == 1, f"linux_x64 Backtrace signal literal count {bt_cnt} != 1")
        else:
            check(bt_cnt == 0, f"{key} unexpectedly has Linux SIGUSR Backtrace literal ({bt_cnt})")

    def nm_text(path: Path) -> str:
        return subprocess.check_output(
            ["llvm-nm", "-C", "--defined-only", str(path)], text=True, stderr=subprocess.DEVNULL
        )

    def objdump_text(path: Path, start: int, stop: int) -> str:
        return subprocess.check_output(
            [
                "llvm-objdump", "-d", "--demangle", "--no-show-raw-insn",
                f"--start-address={hex(start)}", f"--stop-address={hex(stop)}", str(path),
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        )

    # Verify EVERY symbolized cross-platform address against llvm-nm AND check absent symbols
    expected_syms = {
        "macos_x64": [
            (0x12A300, "INode>::init"),
            (0x12B240, "INode>::ready"),
            (0x4BA80, "Backtracer>::install_panic_log_hook"),
            (0x34720, "GraphwarCrashReporter>::send_pending_report"),
            (0x2AC70, "spawn_unchecked::<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}"),
            (0x2F8E0, "send_pending_report::{closure#0}, ()>::{closure#1} as core::ops::function::FnOnce<()>>::call_once::{shim:vtable#0}"),
            (0x28BA0, "__rust_begin_short_backtrace::<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}"),
        ],
        "macos_arm64": [
            (0x16C244, "INode>::init"),
            (0x16CDE4, "INode>::ready"),
            (0xED6BC, "Backtracer>::install_panic_log_hook"),
            (0x14AFE8, "GraphwarCrashReporter>::send_pending_report"),
            (0x14493C, "spawn_unchecked::<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}"),
            (0x147D1C, "send_pending_report::{closure#0}, ()>::{closure#1} as core::ops::function::FnOnce<()>>::call_once::{shim:vtable#0}"),
            (0x142EE8, "__rust_begin_short_backtrace::<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}"),
        ],
        "android_arm64": [
            (0x399DD0, "INode$GT$::init::"),
            (0x39A6F0, "INode$GT$::ready::"),
            (0x4BECEC, "Backtracer::install_panic_log_hook::"),
            (0x4CA444, "GraphwarCrashReporter::send_pending_report::"),
            (0x4902F4, "spawn_unchecked::"),
            (0x490FE4, "call_once$u7b$$u7b$vtable.shim$u7d$$u7d$::"),
            (0x48E964, "__rust_begin_short_backtrace::"),
            (0x4CA8B4, "GraphwarCrashReporter::resolve_default_address::"),
            (0x4CA340, "GraphwarCrashReporter::clear_report::"),
        ],
        "windows_x64": [
            (0x1801C2B40, "INode$GT$::init::"),
            (0x1801C3690, "INode$GT$::ready::"),
            (0x18016E530, "Backtracer::install_panic_log_hook::"),
            (0x180175690, "GraphwarCrashReporter::send_pending_report::"),
            (0x180060CF0, "spawn_unchecked::"),
            (0x180061E90, "call_once$u7b$$u7b$vtable.shim$u7d$$u7d$::"),
            (0x180185AB0, "__rust_begin_short_backtrace::"),
        ],
    }
    for key in ("macos_x64", "macos_arm64", "android_arm64", "windows_x64"):
        nm = nm_text(ref / BIN_RELPATHS[key])
        check("GraphwarCrashReporter>::new" not in nm and "GraphwarCrashReporter::new" not in nm,
              f"{key} unexpectedly defines GraphwarCrashReporter::new")
        check("exit_tree" not in "\n".join(l for l in nm.splitlines() if "GraphwarRootNode" in l),
              f"{key} unexpectedly defines GraphwarRootNode::exit_tree")
        addr_map: dict[int, list[str]] = collections.defaultdict(list)
        for line in nm.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3:
                addr_map[int(parts[0], 16)].append(parts[2])
        for va, substr in expected_syms[key]:
            syms = addr_map.get(va, [])
            check(any(substr in s for s in syms),
                  f"{key} @ 0x{va:x} missing expected symbol fragment {substr!r}; got {syms}")

    # macOS x86_64: ready 0x12b240 -> Backtracer 0x4ba80 & send_pending_report 0x34720 -> spawn 0x2ac70 -> worker 0x28ba0 (inlines resolve + clear)
    p_mx = ref / BIN_RELPATHS["macos_x64"]
    d_mx_ready = objdump_text(p_mx, 0x12B240, 0x12B2D0)
    check("0x4ba80" in d_mx_ready and "0x34720" in d_mx_ready and "signal" not in d_mx_ready,
          "macOS x64 ready prologue mismatch")
    d_mx_wk = objdump_text(p_mx, 0x28BA0, 0x29560)
    for tok in ("reqwest::blocking::get", "Response>::text", "0xa7dc", "connect_timeout", "write_all", "fs::write::inner", "_print"):
        check(tok in d_mx_wk, f"macOS x64 worker 0x28ba0 missing {tok}")

    # macOS arm64: ready 0x16cde4 -> Backtracer 0xed6bc & send_pending_report 0x14afe8 -> worker 0x142ee8 (inlines resolve + clear)
    p_ma = ref / BIN_RELPATHS["macos_arm64"]
    d_ma_ready = objdump_text(p_ma, 0x16CDE4, 0x16CE60)
    check("0xed6bc" in d_ma_ready and "0x14afe8" in d_ma_ready, "macOS arm64 ready prologue mismatch")
    d_ma_wk = objdump_text(p_ma, 0x142EE8, 0x143620)
    for tok in ("reqwest::blocking::get", "Response>::text", "#0xa7dc", "connect_timeout", "write_all", "fs::write::inner", "_print"):
        check(tok in d_ma_wk, f"macOS arm64 worker 0x142ee8 missing {tok}")

    # Android arm64: ready 0x39a6f0 -> Backtracer 0x4becec & send_pending_report 0x4ca444 -> spawn 0x4902f4 -> call_once 0x490fe4 -> worker 0x48e964 -> resolve 0x4ca8b4 & clear 0x4ca340
    p_an = ref / BIN_RELPATHS["android_arm64"]
    d_an_ready = objdump_text(p_an, 0x39A6F0, 0x39A760)
    check("0x4becec" in d_an_ready and "0x4ca444" in d_an_ready, "Android ready prologue mismatch")
    d_an_co = objdump_text(p_an, 0x490FE4, 0x4911A4)
    check("0x48e964" in d_an_co, "Android call_once 0x490fe4 missing call to worker 0x48e964")
    d_an_wk = objdump_text(p_an, 0x48E964, 0x48ED80)
    for tok in ("0x4ca8b4", "connect_timeout", "write_all", "0x4ca340", "_print"):
        check(tok in d_an_wk, f"Android worker 0x48e964 missing {tok}")
    d_an_rda = objdump_text(p_an, 0x4CA8B4, 0x4CAC80)
    check("#0xa7dc" in d_an_rda and "reqwest::blocking::get" in d_an_rda, "Android resolve_default_address mismatch")

    # Windows x86_64: ready 0x1801c3690 -> Backtracer 0x18016e530 & send_pending_report 0x180175690 -> spawn 0x180060cf0 -> vt 0x1814ce200 (sz=0x78, call_once=0x180061e90) -> worker 0x180185ab0 (inlines resolve + clear)
    p_wn = ref / BIN_RELPATHS["windows_x64"]
    d_wn_ready = objdump_text(p_wn, 0x1801C3690, 0x1801C3710)
    check("0x18016e530" in d_wn_ready and "0x180175690" in d_wn_ready, "Windows ready prologue mismatch")
    d_wn_co = objdump_text(p_wn, 0x180061E90, 0x1800620A0)
    check("0x180185ab0" in d_wn_co, "Windows call_once 0x180061e90 missing call to worker 0x180185ab0")
    d_wn_wk = objdump_text(p_wn, 0x180185AB0, 0x180186550)
    for tok in ("reqwest::blocking::get", "Response::text", "0xa7dc", "connect_timeout", "Write>::write", "fs::write::inner", "_print"):
        check(tok in d_wn_wk, f"Windows worker 0x180185ab0 missing {tok}")


def verify_source_gaps(
    *,
    expect_no_concrete_impls: bool = True,
    expect_unwired_ready: bool = True,
) -> None:
    """Verify exact current src/ state & gaps against original 2.0.60 behavior."""
    cr_src = (REPO_ROOT / "src/graphwar_crash_reporter.rs").read_text(encoding="utf-8")
    rn_src = (REPO_ROOT / "src/graphwar_root_node.rs").read_text(encoding="utf-8")
    bt_src = (REPO_ROOT / "src/backtracer.rs").read_text(encoding="utf-8")
    cargo_toml = (REPO_ROOT / "Cargo.toml").read_text(encoding="utf-8")

    # 1. Verified ALREADY-identical constants & algorithm markers in src/graphwar_crash_reporter.rs
    for needle in (
        'pub const CRASH_LOG_PATH: &str = "user://crash_log.txt";',
        "pub const CRASH_REPORT_PORT: u16 = 42972;",
        'pub const GLOBAL_SERVER_URL: &str = "https://graphwar.com/graphwar_II_ip.txt";',
        "Duration::from_secs(10)",
        "SenderOutcome::Sent => 62,",
        "SenderOutcome::SendFailed => 65,",
        "SenderOutcome::ConnectFailed => 68,",
        "SenderOutcome::ClearFailed => 100,",
        "DirectoryError::Get => 92,",
        "DirectoryError::Text => 87,",
        "worker.log(82,",
        "worker.log(54, MESSAGES[0]);",
    ):
        check(needle in cr_src, f"src/graphwar_crash_reporter.rs missing expected marker: {needle}")

    # 2. Concrete prod ReportHost / ReportWorker impl gap across ALL src/*.rs
    concrete_host = []
    concrete_worker = []
    for rs in sorted((REPO_ROOT / "src").glob("*.rs")):
        txt = rs.read_text(encoding="utf-8")
        if re.search(r"(?m)^\s*impl\b[^;{]*\bReportHost\b[^;{]*\bfor\b", txt):
            concrete_host.append(rs.name)
        if re.search(r"(?m)^\s*impl\b[^;{]*\bReportWorker\b[^;{]*\bfor\b", txt):
            concrete_worker.append(rs.name)
    if expect_no_concrete_impls:
        check(
            not concrete_host and not concrete_worker,
            f"unexpected concrete ReportHost/ReportWorker impls found: host={concrete_host}, worker={concrete_worker}",
        )
    else:
        check(bool(concrete_host) and bool(concrete_worker), "expected concrete ReportHost/ReportWorker impls")

    # 3. GraphwarRootNode::ready call-site & dead crash_report_address gap
    has_send_call = "send_pending_report" in rn_src
    has_dead_attr = "#[allow(dead_code)]\n    crash_report_address: Option<std::net::SocketAddr>," in rn_src
    if expect_unwired_ready:
        check(not has_send_call, "src/graphwar_root_node.rs unexpectedly calls send_pending_report")
        check(has_dead_attr, "src/graphwar_root_node.rs missing #[allow(dead_code)] on crash_report_address")
    else:
        check(has_send_call and not has_dead_attr, "expected live send_pending_report wiring in root_node")

    # 4. Backtracer signature difference (2-arg vs original 0-arg) & wired call in ready
    check("pub fn install_panic_log_hook(path: String, os_name: String)" in bt_src,
          "src/backtracer.rs expected 2-arg install_panic_log_hook signature")
    check("crate::backtracer::Backtracer::install_panic_log_hook(" in rn_src,
          "src/graphwar_root_node.rs missing Backtracer::install_panic_log_hook call")
    check("pub const PANIC_LOG_CAP: usize = 10240;" in bt_src, "src/backtracer.rs PANIC_LOG_CAP != 10240")

    # 5. Cargo.toml TLS backend note (Windows uses native-tls vs shipping rustls)
    check('features = ["blocking", "charset", "native-tls"]' in cargo_toml,
          "Cargo.toml Windows native-tls marker changed")
    check('features = ["blocking", "charset", "rustls-tls"]' in cargo_toml,
          "Cargo.toml non-Windows rustls-tls marker changed")


def build_rows(meta: dict[int, tuple[int, str]]) -> list[dict[str, str]]:
    def m(va: int) -> tuple[str, str, str]:
        sz, sha = meta[va]
        return f"0x{va:x}", f"0x{sz:x}", sha

    rows = [
        (
            "B4-01", "call_chain", *m(0x3A22F0),
            "cli-parse-and-store-crash-addr",
            "<graphwarrust::graphwar_root_node::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::init",
            "0x12a300", "0x16c244", "0x399dd0", "0x1801c2b40",
            "identical", "观测",
            "Parses --crash-report-address / --crash_report_address via clap; on SocketAddr parse failure prints '[<Utc::now()>] src/graphwar_root_node.rs:1234 - Failed to parse --crash_report_address: {val}.\\n' to stdout (0x906630 _print); stores 32B Option<SocketAddr> at [self+0x1600..0x1620]. Matches src/graphwar_root_node.rs:2901,3146-3190.",
        ),
        (
            "B4-02", "call_chain", *m(0x3A2E10),
            "startup-entry-caller",
            "<graphwarrust::graphwar_root_node::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::ready",
            "0x12b240", "0x16cde4", "0x39a6f0", "0x1801c3690",
            "unwired-call-site", "观测",
            "Sole caller of Backtracer::install_panic_log_hook (@0x3a2e4f) and GraphwarCrashReporter::send_pending_report (@0x3a2e7e, copying 32B [r12+0x1600..0x1620]) immediately BEFORE logging 'Root node ready' (@0x3a2e83). Zero crash-reporter calls on exit/Drop (INode defines only init/ready/process). GAP: src/graphwar_root_node.rs::ready never calls send_pending_report and marks self.crash_report_address #[allow(dead_code)].",
        ),
        (
            "B4-03", "call_chain", *m(0x4B8BD0),
            "panic-hook-installer",
            "<graphwarrust::backtracer::Backtracer>::install_panic_log_hook",
            "0x4ba80", "0xed6bc", "0x4becec", "0x18016e530",
            "minor-diff", "观测",
            "0-arg method across all 5 binaries: resolves ProjectSettings::globalize_path('user://crash_log.txt') and Os::get_name() internally into OnceLock statics, installs panic closure 0x4b8fe0 (10240B cap, version header only when empty, chains previous hook). src/backtracer.rs matches behavior and is wired in ready(), but takes explicit (path, os_name) args computed at ready() call site.",
        ),
        (
            "B4-04", "call_chain", *m(0x4C5FA0),
            "main-thread-report-reader-and-spawner",
            "<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report",
            "0x34720", "0x14afe8", "0x4ca444", "0x180175690",
            "missing-prod-impl", "观测",
            "Stateless associated fn (no GraphwarCrashReporter::new in any binary). Opens 'user://crash_log.txt' (len 0x14, mode 1=READ), reads get_as_text(), closes file BEFORE trim().is_empty(), globalizes path, moves 0x50B capture (text:String +0x00, path:String +0x18, address:Option<SocketAddr> +0x30) into std::thread::spawn (0x439850; expect 'failed to spawn thread'), drops JoinHandle immediately. GAP: 0 concrete impl ReportHost in src/.",
        ),
        (
            "B4-05", "call_chain", *m(0x439850),
            "thread-spawn-unchecked",
            "std::thread::lifecycle::spawn_unchecked::<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}, ()>",
            "0x2ac70", "0x14493c", "0x4902f4", "0x180060cf0",
            "missing-prod-impl", "观测",
            "Sole caller 0x4c5fa0@0x4c61ef. Allocates 0x78B spawn_unchecked::{closure#1} box (0x28B thread/packet header + 0x50B user capture) paired with vtable 0x955990 (drop=0x43c1e0, sz=0x78, align=8, call_once=0x43ae20; Windows vt 0x1814ce200 sz=0x78). GAP: no production std::thread::spawn in src/graphwar_crash_reporter.rs.",
        ),
        (
            "B4-06", "call_chain", *m(0x43AE20),
            "thread-entry-vtable-shim",
            "<std::thread::lifecycle::spawn_unchecked<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}, ()>::{closure#1} as core::ops::function::FnOnce<()>>::call_once::{shim:vtable#0}",
            "0x2f8e0", "0x147d1c", "0x490fe4", "0x180061e90",
            "missing-prod-impl", "观测",
            "Invoked via vtable 0x955990[+0x18]; calls 5-way ICF 0x438750 (GOT 0x9bb920) then sole caller of 0x438220 via GOT 0x9bb918 (@0x43af5b). Unwind drop glue calls 0x43ba50 (0x50B user capture). Generated automatically by rustc once concrete std::thread::spawn is wired.",
        ),
        (
            "B4-07", "call_chain", *m(0x438220),
            "inlined-worker-closure",
            "std::sys::backtrace::__rust_begin_short_backtrace::<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}, ()>",
            "0x28ba0", "0x142ee8", "0x48e964", "0x180185ab0",
            "missing-prod-impl", "观测",
            "Holds ENTIRE inlined worker closure (no separate closure FDE). If address None calls resolve_default_address; if still None logs :54 stdout (retains log). Connects TcpStream::connect_timeout(10s, 0ns; NO read/write timeout); :68 stdout on Err (retains log). Sends raw UTF-8 text.as_bytes() via write_all (NO HTTP POST/framing/flush/shutdown); :65 stdout on Err (retains log). On Ok logs :62 stdout -> calls clear_report(&path) -> drops socket (close). GAP: 0 concrete impl ReportWorker in src/.",
        ),
        (
            "B4-08", "call_chain", *m(0x4C6520),
            "directory-http-get-and-port-override",
            "<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::resolve_default_address",
            "inlined@0x28ba0", "inlined@0x142ee8", "0x4ca8b4", "inlined@0x180185ab0",
            "missing-prod-impl", "观测",
            "Sole caller 0x438220@0x438242 (standalone on Linux/Android; inlined into worker on macOS x64/arm64 & Windows x64). Calls reqwest::blocking::get('https://graphwar.com/graphwar_II_ip.txt') (default Client 30s timeout 0x1e at 0x599aba; NO error_for_status!), logs :92 stdout on get Err; Response::text(), logs :87 stdout on text Err; body.trim().parse::<SocketAddr>(), logs :82 stdout with UNTRIMMED body on parse Err; reconstructs SocketAddr::new(ip, 42972/0xa7dc) zeroing IPv6 flowinfo/scope_id. GAP: no concrete reqwest impl in src/graphwar_crash_reporter.rs.",
        ),
        (
            "B4-09", "call_chain", *m(0x4C5E60),
            "log-truncator",
            "<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::clear_report",
            "inlined@0x28ba0", "inlined@0x142ee8", "0x4ca340", "inlined@0x180185ab0",
            "identical", "观测",
            "Sole caller 0x438220@0x438628 (standalone on Linux/Android; inlined into worker on macOS x64/arm64 & Windows x64). Calls std::fs::write::inner(path, &[]) (ptr=1 dangling, len=0 -> truncates file to 0 bytes, does NOT unlink). Silent on Ok; logs '[<Utc::now()>] src/graphwar_crash_reporter.rs:100 - Failed to clear crash log at {path}: {err:?}.\\n' to stdout on Err. Matches src/graphwar_crash_reporter.rs:73-75,131-135.",
        ),
        (
            "B4-10", "platform_cfg", *m(0x4B9490),
            "linux-only-sigusr-backtrace-and-tls-audit",
            "graphwarrust::graphwar_root_node::ready::{linux_sigusr_handler}",
            "absent", "absent", "absent", "absent",
            "platform-cfg-only", "观测",
            "Cross-platform #[cfg] audit across all 5 shipping 2.0.60 binaries: ZERO #[cfg] differences inside graphwar_crash_reporter.rs (identical paths/port/URL/timeouts/stdout/truncation + rustls TLS across all 5 binaries, 0 schannel/native_tls; note Cargo.toml currently uses native-tls on Windows). ONLY Linux x64 registers libc::signal(SIGUSR1=10, 0x4b9490) and signal(SIGUSR2=12, 0x4b9490) at start of GraphwarRootNode::ready (prints 'Signal {}\\n' + 'Backtrace: {}\\n').",
        ),
    ]
    return [dict(zip(HEADER, r)) for r in rows]


def validate_tsv_rows(rows: list[dict[str, str]], expected_rows: list[dict[str, str]]) -> None:
    check(len(rows) == len(expected_rows), f"TSV row count {len(rows)} != {len(expected_rows)}")
    for idx, (got, exp) in enumerate(zip(rows, expected_rows)):
        check(got["kind"] in VALID_KINDS, f"row {idx} invalid kind: {got['kind']}")
        check(got["src_status"] in VALID_SRC_STATUS, f"row {idx} invalid src_status: {got['src_status']}")
        check(got["evidence_grade"] in VALID_GRADES, f"row {idx} invalid evidence_grade: {got['evidence_grade']}")
        for col in HEADER:
            check(got[col] == exp[col], f"row {got['record_id']} col {col} mismatch:\n  got={got[col]!r}\n  exp={exp[col]!r}")


def run_ast_self_audit() -> None:
    """Verify zero `assert` statements, zero network imports, and zero circular refs."""
    src = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(Path(__file__)))
    for node in ast.walk(tree):
        check(not isinstance(node, ast.Assert), "forbidden ast.Assert found (unsafe under python -O)")
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                check(root not in {"socket", "urllib", "http", "requests", "ssl"},
                      f"forbidden network import: {alias.name}")
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            check(root not in {"socket", "urllib", "http", "requests", "ssl"},
                  f"forbidden network import-from: {node.module}")
    # Check AST string literals (excluding this check's own dynamic construction)
    forbidden = (
        "global_" + "triage.tsv",
        ".agent-" + "work",
        "v2_task_" + "b_review",
        "coverage-" + "matrix.tsv",
        "unknown_" + "b_core.tsv",
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for bad in forbidden:
                check(bad not in node.value, f"circular/forbidden dependency string {bad!r} found")


def run_negative_tests(elf: LinuxElf, expected_rows: list[dict[str, str]]) -> int:
    """Execute 10 negative tests proving each verifier gate fails on bad inputs."""
    def expect_fail(name: str, fn) -> None:
        try:
            fn()
        except VerificationError:
            return
        raise VerificationError(f"negative test {name!r} unexpectedly passed")

    # 1. Missing TSV row rejected
    expect_fail("missing-tsv-row", lambda: validate_tsv_rows(expected_rows[:-1], expected_rows))

    # 2. Invalid evidence_grade rejected
    bad_grade = [dict(r) for r in expected_rows]
    bad_grade[0]["evidence_grade"] = "猜测"
    expect_fail("bad-evidence-grade", lambda: validate_tsv_rows(bad_grade, expected_rows))

    # 3. Invalid src_status rejected
    bad_status = [dict(r) for r in expected_rows]
    bad_status[6]["src_status"] = "fully-wired"
    expect_fail("bad-src-status", lambda: validate_tsv_rows(bad_status, expected_rows))

    # 4. Corrupted 0x438220 FDE SHA-256 rejected
    bad_sha = [dict(r) for r in expected_rows]
    bad_sha[6]["linux_fde_sha256_16"] = "0000000000000000"
    expect_fail("bad-fde-sha", lambda: validate_tsv_rows(bad_sha, expected_rows))

    # 5. Wrong connect_timeout (5s instead of 10s) rejected
    expect_fail("wrong-timeout-5s", lambda: verify_linux_chain(elf, expected_timeout_secs=5))

    # 6. Wrong crash report port (42970 instead of 42972) rejected
    expect_fail("wrong-port-42970", lambda: verify_linux_chain(elf, expected_port=42970))

    # 7. Wrong GraphwarRootNode crash_report_address offset (0x15e0 instead of 0x1600) rejected
    expect_fail("wrong-root-offset", lambda: verify_linux_chain(elf, expected_root_offset=0x15E0))

    # 8. Wrong worker caller count (2 instead of 1) rejected
    expect_fail("wrong-worker-callers", lambda: verify_linux_chain(elf, expected_worker_callers=2))

    # 9. False claim that concrete ReportHost/ReportWorker impls already exist in src/ rejected
    expect_fail("false-concrete-impls", lambda: verify_source_gaps(expect_no_concrete_impls=False))

    # 10. False claim that GraphwarRootNode::ready already calls send_pending_report rejected
    expect_fail("false-wired-ready", lambda: verify_source_gaps(expect_unwired_ready=False))

    return 10


def main() -> int:
    parser = argparse.ArgumentParser(description="Campaign v3 Task B4 crash-reporter verifier")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true", help="Generate and write the fixture TSV")
    group.add_argument("--check", action="store_true", help="Verify binaries, TSV, src gaps, and negative tests")
    parser.add_argument("--binary-only", action="store_true", help="Skip baseline src/ gap assertion (for post-fix re-checks)")
    args = parser.parse_args()

    run_ast_self_audit()
    ref = find_reference_dir()
    elf = LinuxElf(ref / BIN_RELPATHS["linux_x64"])
    meta = verify_linux_chain(elf)
    verify_cross_platform(ref)
    if not args.binary_only:
        verify_source_gaps()
    expected_rows = build_rows(meta)

    if args.write:
        TSV_PATH.parent.mkdir(parents=True, exist_ok=True)
        with TSV_PATH.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=HEADER, delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows(expected_rows)
        print(f"Wrote {len(expected_rows)} verified rows to {TSV_PATH}")
        return 0

    check(TSV_PATH.is_file(), f"missing fixture TSV: {TSV_PATH}")
    with TSV_PATH.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        check(reader.fieldnames == HEADER, f"TSV header mismatch: {reader.fieldnames}")
        actual_rows = list(reader)
    validate_tsv_rows(actual_rows, expected_rows)

    neg_count = run_negative_tests(elf, expected_rows) if not args.binary_only else 0
    by_status = collections.Counter(r["src_status"] for r in actual_rows)
    by_grade = collections.Counter(r["evidence_grade"] for r in actual_rows)
    print(
        f"OK: {len(actual_rows)}/{len(actual_rows)} B4 crash-reporter records verified across 5 binaries "
        f"({neg_count} negative tests passed; __debug__={__debug__})"
    )
    print(f"  by src_status    : {dict(sorted(by_status.items()))}")
    print(f"  by evidence_grade: {dict(sorted(by_grade.items()))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
