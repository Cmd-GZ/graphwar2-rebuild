#!/usr/bin/env python3
"""Independent 5-platform binary verifier for Campaign v3 Task C2 (149 re-exposed FDEs).

Verifies `re/fixtures/v3_task_c2_reexposed.tsv` strictly from original shipping 2.0.60
binaries under `.reference/` (Linux ELF, macOS x86_64 Mach-O, Windows x86_64 PE, Android
arm64 ELF). Zero circular reads, zero `assert` statements (`python -O` safe), `< 75 KB`,
with built-in negative tests (symbol swap, evidence swap, out-of-scope substitution,
grade downgrade, spurious src_gap).

Usage:
    $PY re/tools/v3_task_c2_reexposed.py --check
    $PY -O re/tools/v3_task_c2_reexposed.py --check
"""
from __future__ import annotations

import argparse
import ast
import bisect
import collections
import csv
import hashlib
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

SCRIPT_PATH = Path(__file__).resolve()
RE_DIR = SCRIPT_PATH.parent.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures" / "v3_task_c2_reexposed.tsv"

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
MAX_SCRIPT_BYTES = 75 * 1024

HEADER = [
    "addr", "fde_start", "fde_end", "fde_size", "fde_sha256_16",
    "address_band", "game_proximity", "pre_a3_cls_sub",
    "verdict", "proposed_cls", "proposed_sub", "concrete_symbol",
    "inner_certainty", "src_gap", "owner_or_caller",
    "cross_platform_witness", "evidence_grade", "evidence_detail",
]
PRE_LIST = ("na:gdext-glue/prop:gdext", "na:other/prop:third", "na:std-mono/prop:std")
CLS_LIST = ("na:std-mono", "na:gdext-glue", "na:other", "unknown")
VALID_VERDICTS = frozenset({"resolved", "unknown"})
VALID_CERTAINTY = frozenset({"unique", "closed-icf", "partial", "unknown", "n/a"})
VALID_GRADES = frozenset({"逐位", "观测", "推断", "未知"})
RESOLVED_GRADES = frozenset({"逐位", "观测"})
UNKNOWN_GRADES = frozenset({"推断", "未知"})


class VerificationError(RuntimeError):
    """Raised when any binary or ledger check fails (survives python -O)."""


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise VerificationError(msg)


def find_reference_dir() -> Path:
    cands = []
    if os.environ.get("GW2_REFERENCE"):
        cands.append(Path(os.environ["GW2_REFERENCE"]))
    cands.append(REPO_ROOT / ".reference")
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
        if common:
            cands.append((REPO_ROOT / common).resolve().parent / ".reference")
    except (OSError, subprocess.CalledProcessError):
        pass
    for c in cands:
        if (c / "game" / "libgraphwarrust.so").is_file():
            return c
    raise FileNotFoundError("cannot locate .reference/game/libgraphwarrust.so")


def addr_band(va: int) -> str:
    if va < 0x520000:
        return "<0x520000"
    if va < 0x580000:
        return "0x520000..0x57ffff"
    if va < 0x680000:
        return "0x580000..0x67ffff"
    if va < 0x800000:
        return "0x680000..0x7fffff"
    return ">=0x800000"


class LinuxElf:
    """Self-contained ELF64 parser for Linux 2.0.60 libgraphwarrust.so."""

    def __init__(self, path: Path):
        d = self.d = path.read_bytes()
        check(hashlib.sha256(d).hexdigest() == LINUX_SO_SHA256, f"SHA-256 mismatch on {path}")
        phoff, shoff = struct.unpack_from("<QQ", d, 0x20)
        phent, phnum, shent, shnum, shstr = struct.unpack_from("<HHHHH", d, 0x36)
        self.segs = []
        for i in range(phnum):
            pt, _, poff, pva, _, pfsz, _, _ = struct.unpack_from("<IIQQQQQQ", d, phoff + i * phent)
            if pt == 1:
                self.segs.append((pva, pva + pfsz, poff))
        raw_sh = [struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * shent) for i in range(shnum)]
        shstr_off = raw_sh[shstr][4]
        self.secs = {}
        for r in raw_sh:
            nm = d[shstr_off + r[0] : d.index(b"\0", shstr_off + r[0])].decode("ascii", "replace")
            self.secs[nm] = {"addr": r[3], "off": r[4], "size": r[5]}
        ds, st = self.secs[".dynsym"], self.secs[".dynstr"]
        dyns = [
            d[st["off"] + nm : d.index(b"\0", st["off"] + nm)].decode("ascii", "replace")
            for i in range(ds["size"] // 24)
            for (nm,) in [struct.unpack_from("<I", d, ds["off"] + i * 24)]
        ]
        self.rela: dict[int, tuple[int, str, int]] = {}
        self.rev_rela: dict[int, list[int]] = collections.defaultdict(list)
        for sec in (".rela.dyn", ".rela.plt"):
            if sec in self.secs:
                s = self.secs[sec]
                for i in range(s["size"] // 24):
                    off, info, add = struct.unpack_from("<QQq", d, s["off"] + i * 24)
                    rt, si = info & 0xFFFFFFFF, info >> 32
                    sym = dyns[si] if si < len(dyns) and si else ""
                    self.rela[off] = (rt, sym, add)
                    if rt == 8:
                        self.rev_rela[add].append(off)
        pc = self.rela.get(0x9BAC98)
        check(pc is not None and pc[0] == 8 and pc[2] == 0x3C2530, "positive control GOT 0x9bac98 failed")

        h = self.secs[".eh_frame_hdr"]
        n = struct.unpack_from("<I", d, h["off"] + 8)[0]
        ef = self.secs[".eh_frame"]
        self.fdes: dict[int, tuple[int, int]] = {}
        for i in range(n):
            ip, fp = struct.unpack_from("<ii", d, h["off"] + 12 + 8 * i)
            loc = h["addr"] + ip
            fva = h["addr"] + fp
            foff = ef["off"] + (fva - ef["addr"])
            _, _, pcrel, pcrng = struct.unpack_from("<IIii", d, foff)
            beg = fva + 8 + pcrel
            self.fdes[loc] = (beg, beg + pcrng)
        self.starts = sorted(self.fdes)
        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True
        self._scan = None

    def rd(self, va: int, n: int) -> bytes:
        for lo, hi, off in self.segs:
            if lo <= va < hi:
                return self.d[off + va - lo : off + va - lo + n]
        raise VerificationError(f"unmapped Linux VA {va:#x}")

    def fn_of(self, va: int) -> int:
        idx = bisect.bisect_right(self.starts, va) - 1
        check(idx >= 0, f"no FDE containing {va:#x}")
        return self.starts[idx]

    def fde_info(self, va: int) -> tuple[int, int, int, str]:
        check(va in self.fdes, f"missing .eh_frame FDE at {va:#x}")
        lo, hi = self.fdes[va]
        raw = self.rd(lo, hi - lo)
        return lo, hi, hi - lo, hashlib.sha256(raw).hexdigest()[:16]

    def rip_target(self, ins) -> int | None:
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                return ins.address + ins.size + op.mem.disp
        return None

    def plt_name(self, va: int) -> str | None:
        t = self.secs.get(".plt")
        if not t or not (t["addr"] <= va < t["addr"] + t["size"]):
            return None
        for ins in self.md.disasm(self.rd(va, 16), va):
            if ins.mnemonic == "jmp":
                s = self.rip_target(ins)
                r = self.rela.get(s) if s is not None else None
                if r and r[1]:
                    return r[1]
                break
        return None

    def fde_features(self, va: int) -> tuple[set[int | str], set[int], set[str]]:
        lo, hi = self.fdes[va]
        insns = list(self.md.disasm(self.rd(lo, hi - lo), lo))
        callees: set[int | str] = set()
        imms: set[int] = set()
        strs: set[str] = set()
        ro = self.secs[".rodata"]
        ro_lo, ro_hi = ro["addr"], ro["addr"] + ro["size"]
        for ins in insns:
            mn = ins.mnemonic
            for op in ins.operands:
                if op.type == X86_OP_IMM:
                    imms.add(op.imm & 0xFFFFFFFFFFFFFFFF)
                    imms.add(abs(op.imm))
                    if (mn in ("call", "jmp") or mn.startswith("j")) and (op.imm == va or not (lo <= op.imm < hi)):
                        pn = self.plt_name(op.imm)
                        callees.add(pn if pn else op.imm)
                elif op.type == X86_OP_MEM:
                    if op.mem.base == X86_REG_RIP:
                        tgt = ins.address + ins.size + op.mem.disp
                        r = self.rela.get(tgt)
                        if mn in ("call", "jmp") and r:
                            if r[1]:
                                callees.add(r[1])
                            elif r[0] == 8:
                                callees.add(r[2])
                        elif ro_lo <= tgt < ro_hi:
                            raw = self.rd(tgt, min(96, ro_hi - tgt))
                            buf = []
                            for b in raw:
                                if 32 <= b < 127:
                                    buf.append(chr(b))
                                else:
                                    break
                            if len(buf) >= 2:
                                strs.add("".join(buf))
                    elif op.mem.disp:
                        imms.add(abs(op.mem.disp))
        return callees, imms, strs

    def scan_callers(self) -> dict[int, set[int]]:
        if self._scan is None:
            t = self.secs[".text"]
            md = Cs(CS_ARCH_X86, CS_MODE_64)
            md.skipdata = True
            direct: dict[int, list[int]] = collections.defaultdict(list)
            gotref: dict[int, list[int]] = collections.defaultdict(list)
            lea: dict[int, list[int]] = collections.defaultdict(list)
            for ad, sz, mn, op in md.disasm_lite(self.rd(t["addr"], t["size"]), t["addr"]):
                if mn in ("call", "jmp") and op.startswith("0x"):
                    direct[int(op, 16)].append(ad)
                elif "rip" in op:
                    s = op[op.index("rip") + 3 :].split("]")[0].replace(" ", "")
                    try:
                        tg = ad + sz + (int(s, 16) if s[0] == "+" else -int(s[1:], 16))
                    except ValueError:
                        continue
                    if mn in ("call", "jmp"):
                        gotref[tg].append(ad)
                    elif mn == "lea":
                        lea[tg].append(ad)
            res: dict[int, set[int]] = collections.defaultdict(set)
            for tgt, sites in direct.items():
                for c in sites:
                    res[tgt].add(self.fn_of(c))
            for tgt, sites in lea.items():
                for c in sites:
                    res[tgt].add(self.fn_of(c))
            for tgt, slots in self.rev_rela.items():
                for s in slots:
                    for c in gotref.get(s, ()):
                        res[tgt].add(self.fn_of(c))
                    for c in lea.get(s, ()):
                        res[tgt].add(self.fn_of(c))
            self._scan = res
        return self._scan

    def has_eh_cie_ref(self, slot_va: int) -> bool:
        ef = self.secs[".eh_frame"]
        raw = self.rd(ef["addr"], ef["size"])
        for off in range(0, len(raw) - 4):
            val = struct.unpack_from("<i", raw, off)[0]
            if ef["addr"] + off + val == slot_va:
                return True
        return False


class CrossPlatformChecker:
    """Verifies cross-platform symbol witnesses against macOS x86_64 Mach-O and Windows PE."""

    def __init__(self, ref: Path, needed_mac_vas: set[int]):
        mac_path = ref / "macos" / "libgraphwarrust-x86_64.dylib"
        d = mac_path.read_bytes()
        if struct.unpack_from(">I", d)[0] == 0xCAFEBABE:
            for i in range(struct.unpack_from(">I", d, 4)[0]):
                cpu, _, off, sz, _ = struct.unpack_from(">5I", d, 8 + 20 * i)
                if cpu == 0x01000007:
                    d = d[off : off + sz]
                    break
        check(hashlib.sha256(d).hexdigest() == "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6",
              "unexpected macOS x86_64 slice for 2.0.60")
        self.mac_data = d
        needed_mac_vas = needed_mac_vas | {0xDBEF0, 0xDB0D0}
        ncmds = struct.unpack_from("<I", d, 16)[0]
        off = 32
        raw_by_va: dict[int, list[str]] = collections.defaultdict(list)
        for _ in range(ncmds):
            cmd, sz = struct.unpack_from("<II", d, off)
            if cmd == 2:
                so, ns, sto, _ = struct.unpack_from("<IIII", d, off + 8)
                for i in range(ns):
                    strx, typ, _, _, val = struct.unpack_from("<IBBHQ", d, so + 16 * i)
                    if (typ & 0xE) == 0xE and val in needed_mac_vas:
                        nm = d[sto + strx : d.index(b"\0", sto + strx)].decode("ascii", "replace")
                        raw_by_va[val].append(nm[1:] if nm.startswith("_") else nm)
            off += sz
        in_names, in_vas = [], []
        for va in sorted(needed_mac_vas):
            for nm in raw_by_va.get(va, ()):
                in_names.append(nm)
                in_vas.append(va)
        self.mac_dem: dict[int, list[str]] = collections.defaultdict(list)
        if in_names:
            out = subprocess.check_output(
                ["c++filt", "--format", "rust"], input="\n".join(in_names), text=True
            ).splitlines()
            for va, dm in zip(in_vas, out):
                self.mac_dem[va].append(re.sub(r"\[[0-9a-f]{16}\]", "", dm.strip()))
        self.win_path = ref / "windows" / "graphwarrust-2.0.60.dll"
        self.and_path = ref / "steam" / "android-2.0.60" / "libgraphwarrust.so"
        self._win_text: str | None = None
        self._and_text: str | None = None

    def check_mac(self, va: int, token: str) -> None:
        syms = self.mac_dem.get(va, [])
        check(any(token in s for s in syms), f"macOS {va:#x} missing token {token!r}; got {syms[:2]}")

    def check_win(self, token: str) -> None:
        if self._win_text is None:
            self._win_text = subprocess.check_output(
                ["nm", "-nC", str(self.win_path)], text=True, errors="ignore"
            )
        check(token in self._win_text, f"Windows PE missing symbol token {token!r}")

    def check_android(self, token: str) -> None:
        if self._and_text is None:
            self._and_text = subprocess.check_output(
                ["nm", "-nC", str(self.and_path)], text=True, errors="ignore"
            )
        check(token in self._and_text, f"Android ELF missing symbol token {token!r}")


# Compact pinned 149-target binary proof rules:
# macOS has a separate Vec glue wrapper. Linux exposes the element loop.
CACHE_BOX = "alloc::boxed::Box<regex_automata::meta::regex::Cache>"
CACHE_LINE = f"regex_automata::util::pool::inner::CacheLine<std::sync::poison::mutex::Mutex<alloc::vec::Vec<{CACHE_BOX}>>>"
CACHE_LINES = f"alloc::vec::Vec<{CACHE_LINE}>"

# (va, prox, pre_idx, cls_idx, sub, cert, grade, req_callees, req_imms, req_callers, req_slots, req_strs, mac_chk, win_chk, sym_tok)
RULES = [
    (3900160, '1-hop', 0, 2, 'drop-glue', 'unique', '观测', (4736720, 4740288, 4742064, 4313824), (600, 680), (3810032,), (), (), (1146272, 'GraphwarTextureLoader'), None, 'GraphwarTextureLoader'),
    (3905792, '2-hop', 0, 2, 'drop-glue', 'unique', '观测', (5394480, 5396528, 5397680, 5406832), (64, 96, 104), (3807792,), (9769320,), (), (262912, 'drop_glue::<graphwarrust::effect_drawer::EffectDrawer>'), None, 'drop_in_place::<graphwarrust::effect_drawer::EffectDrawer>'),
    (3974448, '2-hop', 0, 2, 'third-party', 'unique', '观测', (9745216, 9589931), (24, 64, 88), (3983104,), (), (), (897696, 'Bucket<http::header::value::HeaderValue>'), None, 'Bucket<http::header::value::HeaderValue>'),
    (3983296, '2-hop', 0, 2, 'third-party', 'unique', '观测', (3973152, 5406832, 9745216), (8,), (5247920, 5247616), (), (), (0x8A600, CACHE_LINES), None, f"<{CACHE_LINES} as core::ops::drop::Drop>::drop"),
    (4197840, '1-hop', 2, 0, 'spec-drop', 'unique', '观测', (5406832, 4201664), (1248, 62, 264), (5213824,), (), (), None, 'mpmc::list::Channel', 'SocketAddr'),
    (4200112, '2-hop', 2, 0, 'spec-drop', 'partial', '观测', (5406832, 9395632, 9466624), (9223372036854775807,), (4155008,), (), (), (715888, 'Channel<core::result::Result<u16, alloc::string::String>>'), None, 'Result<u16, alloc::string::String>'),
    (4203584, '2-hop', 2, 2, 'third-party', 'unique', '观测', (5406832,), (4, 8, 176), (4203056,), (), (), (571184, 'regex_automata::meta::wrappers::PikeVMCache'), None, 'regex_automata::meta::wrappers::PikeVMCache'),
    (4417120, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406816, 4419680, 8778608, 4441344), (224,), (5074880,), (), (), (1069888, '<clap_builder::error::Error>::invalid_utf8'), None, '<clap_builder::error::Error>::invalid_utf8'),
    (4417680, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406816, 8778480, 4441344, 4438512), (224,), (5074880,), (), (), (1070384, '<clap_builder::error::Error>::value_validation'), None, '<clap_builder::error::Error>::value_validation'),
    (4418528, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406816, 9559436, 4441344), (224,), (3921472,), (), (), (955056, '<clap_builder::error::Error>::raw::<&str>'), None, '<clap_builder::error::Error>::raw::<&str>'),
    (4419456, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8586288, 8603936, 4419680, 8781296), (), (3844896,), (), (), (1071488, '<clap_builder::error::Error>::format'), None, '<clap_builder::error::Error>::format'),
    (4427040, '1-hop', 1, 0, 'spec-thread', 'unique', '观测', (5406816, 4438976, 4440832, 4441920), (176,), (4691232,), (), ('RUST_MIN_STACK',), (178080, 'spawn_unchecked::<<graphwarrust::graphwar_computer_player_manager::GraphwarComputerPlayerManager>::handle_turn_info_event::{closure#2}'), None, 'spawn_unchecked::<<graphwarrust::graphwar_computer_player_manager::GraphwarComputerPlayerManager>::handle_turn_info_event::{closure#2}'),
    (4428384, '1-hop', 1, 0, 'spec-thread', 'unique', '观测', (5406816, 4440416, 4441920), (80,), (4556784,), (), ('RUST_MIN_STACK',), (176608, 'spawn_unchecked::<<graphwarrust::graphwar_server_broker_handler::GraphwarServerBrokerHandler>::start::{closure#0}'), None, 'spawn_unchecked::<<graphwarrust::graphwar_server_broker_handler::GraphwarServerBrokerHandler>::start::{closure#0}'),
    (4429904, '1-hop', 1, 0, 'spec-thread', 'unique', '观测', (5406816, 4440544, 4441920), (120,), (5005216,), (), ('RUST_MIN_STACK',), (175216, 'spawn_unchecked::<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}'), None, 'spawn_unchecked::<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}'),
    (4431488, '1-hop', 1, 0, 'spec-thread', 'unique', '观测', (5406816, 4440688, 4441920), (88,), (4563776,), (), ('RUST_MIN_STACK',), (179488, 'spawn_unchecked::<<graphwarrust::graphwar_client_connection_handler::GraphwarClientConnectionHandler>::connect::{closure#0}'), None, 'spawn_unchecked::<<graphwarrust::graphwar_client_connection_handler::GraphwarClientConnectionHandler>::connect::{closure#0}'),
    (4432992, '1-hop', 1, 0, 'spec-thread', 'unique', '观测', (5406816, 4438128, 4440080, 4441920), (112,), (4520336,), (), ('RUST_MIN_STACK',), (173824, 'spawn_unchecked::<<graphwarrust::graphwar_game_server::GraphwarGameServer>::start::{closure#0}'), None, 'spawn_unchecked::<<graphwarrust::graphwar_game_server::GraphwarGameServer>::start::{closure#0}'),
    (4437424, '2-hop', 1, 0, 'spec-thread', 'unique', '观测', (4425776, 4438128, 6907248), (), (), (9787880,), (), (194288, 'spawn_unchecked<<graphwarrust::graphwar_game_server::GraphwarGameServer>::start::{closure#0}, ()>::{closure#1} as core::ops::function::FnOnce'), None, 'spawn_unchecked<<graphwarrust::graphwar_game_server::GraphwarGameServer>::start::{closure#0}, ()>::{closure#1} as core::ops::function::FnOnce'),
    (4438128, '2-hop', 1, 2, 'drop-glue', 'unique', '观测', (4206016, 4207952, 4204576, 4444608), (), (4432992, 4437424, 4440080), (), (), (161136, 'drop_glue::<<graphwarrust::graphwar_game_server::GraphwarGameServer>::start::{closure#0}>'), None, 'drop_in_place::<<graphwarrust::graphwar_game_server::GraphwarGameServer>::start::{closure#0}>'),
    (4438976, '2-hop', 1, 2, 'drop-glue', 'unique', '观测', (4205600, 4445328, 4445056, 4445488), (), (4427040, 4436912, 4440832), (), (), (161392, 'drop_glue::<<graphwarrust::graphwar_computer_player_manager::GraphwarComputerPlayerManager>::handle_turn_info_event::{closure#2}>'), None, 'drop_in_place::<<graphwarrust::graphwar_computer_player_manager::GraphwarComputerPlayerManager>::handle_turn_info_event::{closure#2}>'),
    (4440080, '2-hop', 1, 0, 'spec-drop', 'unique', '观测', (4438128, 4441920, 6907248), (), (4432992,), (9787856,), (), (160416, 'drop_glue::<std::thread::lifecycle::spawn_unchecked<<graphwarrust::graphwar_game_server::GraphwarGameServer>::start::{closure#0}, ()>::{closure#1}>'), None, 'drop_in_place::<std::thread::lifecycle::spawn_unchecked<<graphwarrust::graphwar_game_server::GraphwarGameServer>::start::{closure#0}, ()>::{closure#1}>'),
    (4440416, '2-hop', 1, 0, 'spec-drop', 'unique', '观测', (4445424, 4441920, 6907248), (), (4428384,), (9787760,), (), (160672, 'drop_glue::<std::thread::lifecycle::spawn_unchecked<<graphwarrust::graphwar_server_broker_handler::GraphwarServerBrokerHandler>::start::{closure#0}, ()>::{closure#1}>'), None, 'drop_in_place::<std::thread::lifecycle::spawn_unchecked<<graphwarrust::graphwar_server_broker_handler::GraphwarServerBrokerHandler>::start::{closure#0}, ()>::{closure#1}>'),
    (4440544, '2-hop', 1, 0, 'spec-drop', 'unique', '观测', (5406832, 4441920, 6907248), (), (4429904,), (9787792,), (), (160528, 'drop_glue::<std::thread::lifecycle::spawn_unchecked<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}, ()>::{closure#1}>'), None, 'drop_in_place::<std::thread::lifecycle::spawn_unchecked<<graphwarrust::graphwar_crash_reporter::GraphwarCrashReporter>::send_pending_report::{closure#0}, ()>::{closure#1}>'),
    (4440688, '2-hop', 1, 0, 'spec-drop', 'unique', '观测', (4445264, 4444608, 4441920, 6907248), (), (4431488,), (9787824,), (), (160928, 'drop_glue::<std::thread::lifecycle::spawn_unchecked<<graphwarrust::graphwar_client_connection_handler::GraphwarClientConnectionHandler>::connect::{closure#0}, ()>::{closure#1}>'), None, 'drop_in_place::<std::thread::lifecycle::spawn_unchecked<<graphwarrust::graphwar_client_connection_handler::GraphwarClientConnectionHandler>::connect::{closure#0}, ()>::{closure#1}>'),
    (4440832, '2-hop', 1, 0, 'spec-drop', 'unique', '观测', (4438976, 4441920, 6907248), (), (4427040,), (9787728,), (), (160800, 'drop_glue::<std::thread::lifecycle::spawn_unchecked<<graphwarrust::graphwar_computer_player_manager::GraphwarComputerPlayerManager>::handle_turn_info_event::{closure#2}, ()>::{closure#1}>'), None, 'drop_in_place::<std::thread::lifecycle::spawn_unchecked<<graphwarrust::graphwar_computer_player_manager::GraphwarComputerPlayerManager>::handle_turn_info_event::{closure#2}, ()>::{closure#1}>'),
    (4441344, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832, 3971152, 4443488, 4438880), (), (4417120, 4417680, 4418528), (), (), (976960, 'drop_glue::<clap_builder::error::ErrorInner>'), None, 'drop_in_place::<clap_builder::error::ErrorInner>'),
    (4441920, '2-hop', 1, 0, 'spec-drop', 'unique', '观测', (5406832, 9484352, 9455072), (), (4427040, 4428384, 4429904, 4431488, 4432992), (), (), (165904, 'ChildSpawnHooks'), None, 'ChildSpawnHooks'),
    (4443520, '2-hop', 1, 0, 'spec-drop', 'unique', '观测', (5406832,), (1,), (), (9788256,), (), (976928, 'Cursor<alloc::vec::Vec<u8>>'), None, 'Cursor<alloc::vec::Vec<u8>>'),
    (4736240, '2-hop', 0, 0, 'spec-hash', 'unique', '观测', (4720528, 5406832), (48, 768, 65), (5400784,), (), (), (704960, 'RawTable<(u32, graphwarrust::graphwar_audio_control::FunctionAudioData)>'), None, 'RawTable<(u32, graphwarrust::graphwar_audio_control::FunctionAudioData)>'),
    (4739616, '1-hop', 0, 0, 'spec-hash', 'unique', '观测', (5406832,), (88, 1408, 48), (4689856, 4443280), (), (), (705504, 'RawTable<(u32, graphwarrust::graphwar_computer_player_manager::SoldierBotData)>'), None, 'RawTable<(u32, graphwarrust::graphwar_computer_player_manager::SoldierBotData)>'),
    (5095040, 'none', 0, 0, 'spec-drop', 'unique', '观测', (5088720,), (), (4918080,), (), (), (157280, 'drop_glue::<core::result::Result<(), core::io::error::Error>>'), None, 'drop_in_place::<core::result::Result<(), std::io::error::Error>>'),
    (5247920, '2-hop', 0, 2, 'third-party', 'unique', '观测', (3983296, 5249392, 5406832), (1448, 64), (5248352,), (), (), (568464, 'regex_automata::util::pool::Pool<regex_automata::meta::regex::Cache'), None, 'regex_automata::util::pool::Pool<regex_automata::meta::regex::Cache'),
    (5378112, '1-hop', 2, 2, 'drop-glue', 'unique', '观测', (5406832,), (24, 32, 72, 80), (5368720, 5389792), (), (), (482080, 'GraphwarLifeData'), None, 'GraphwarLifeData'),
    (5419296, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5864576, 5416688, 5417120, 5406832), (), (5414192,), (), (), (1677776, 'reqwest::async_impl::client::Pending'), None, 'reqwest::async_impl::client::Pending'),
    (5436496, '1-hop', 1, 2, 'third-party', 'unique', '观测', (5771984, 5864336, 5406816, 'memcpy'), (136, 112), (4555216, 5006624), (10206544,), (), (1696448, '<reqwest::blocking::response::Response>::text'), None, '<reqwest::blocking::response::Response>::text'),
    (5458752, '2-hop', 1, 0, 'spec-vec', 'unique', '观测', (5916704, 5444336, 5406816), (4,), (5527488,), (), (), (951152, 'Vec<core::net::socket_addr::SocketAddr> as alloc::vec::spec_from_iter::SpecFromIter'), None, 'Vec<core::net::socket_addr::SocketAddr> as alloc::vec::spec_from_iter::SpecFromIter'),
    (5485520, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832, 9745216), (), (5489856, 5693504), (), (), (1926512, 'drop_glue::<http::uri::Parts>'), None, 'drop_in_place::<http::uri::Parts>'),
    (5487200, '2-hop', 1, 2, 'third-party', 'partial', '观测', (5406832, 9745216), (), (5486576,), (), (), (1766768, 'hyper::proto::h1::encode::'), None, 'hyper::proto::h1::encode::'),
    (5489856, '2-hop', 1, 2, 'third-party', 'partial', '观测', (5485520, 5406832, 9745216), (32, 8), (5693504,), (), (), None, 'http::uri::Uri::from_parts', 'from_parts'),
    (5844688, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5854800, 5853360, 5406832), (), (5849312, 5876496), (), (), (1668960, 'tower::util::oneshot::State<reqwest::connect::Connector, http::uri::Uri>'), None, 'tower::util::oneshot::State<reqwest::connect::Connector, http::uri::Uri>'),
    (5845168, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5864176, 9745216), (), (5864896,), (), (), (1950736, 'futures_channel::oneshot::Sender<core::convert::Infallible>'), None, 'futures_channel::oneshot::Sender<core::convert::Infallible>'),
    (5846560, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5854800, 5863600, 5864896), (), (5864576,), (), (), (2025200, 'hyper_util::client::legacy::client::Client<reqwest::connect::Connector'), None, 'hyper_util::client::legacy::client::Client<reqwest::connect::Connector'),
    (5846832, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5862304, 5406832), (), (5850832, 5867024), (), (), (1951440, 'PoolClient<reqwest::async_impl::body::Body>'), None, 'PoolClient<reqwest::async_impl::body::Body>'),
    (5847344, '2-hop', 1, 2, 'third-party', 'unique', '观测', (6910848, 5867408), (), (5851968, 5872352), (), (), (1956624, 'tokio::sync::oneshot::Sender<core::result::Result<reqwest::async_impl::response::Response'), None, 'tokio::sync::oneshot::Sender<core::result::Result<reqwest::async_impl::response::Response'),
    (5851088, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5863600, 5864176, 5861856, 5406832), (), (5843968,), (9869872,), (), (1961104, 'hyper_util::client::legacy::pool::IdleTask'), None, 'hyper_util::client::legacy::pool::IdleTask'),
    (5851440, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5586736, 5861488, 5406832), (), (5849312, 5851792), (), (), (1960544, 'hyper_util::client::legacy::pool::Connecting'), None, 'hyper_util::client::legacy::pool::Connecting'),
    (5851792, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5851440, 5864896, 5863600), (), (5849312,), (), (), (1954272, 'futures_util::fns::MapOkFn'), None, 'futures_util::fns::MapOkFn'),
    (5853360, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832, 9745216), (), (5844688, 5849312, 5861008), (), (), (3309616, 'drop_glue::<http::uri::Uri>'), None, 'drop_in_place::<http::uri::Uri>'),
    (5853760, '2-hop', 1, 0, 'spec-drop', 'partial', '观测', (5406832, 9745216), (), (5876496,), (), (), (5703632, 'drop_box_raw::<dyn core::error::Error'), None, 'Box<dyn core::error::Error'),
    (5854800, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5949232, 5863600, 6337184, 5863328), (), (5844688, 5846560, 5849312), (), (), (2027376, 'drop_glue::<reqwest::connect::Connector>'), None, 'drop_in_place::<reqwest::connect::Connector>'),
    (5856928, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5847168, 5406832), (), (5872352,), (), (), (1968032, 'reqwest::blocking::body::Sender'), None, 'reqwest::blocking::body::Sender'),
    (5858944, '2-hop', 1, 2, 'third-party', 'partial', '观测', (5406832, 9745216), (), (5855568,), (), (), (1951760, 'hyper::error::Error'), None, 'hyper::error::Error'),
    (5859120, '2-hop', 1, 2, 'third-party', 'partial', '观测', (5406832,), (32, 1, 8), (5857552,), (), (), (2096208, 'Vec<reqwest::tls::Certificate>'), None, 'Vec<reqwest::tls::Certificate>'),
    (5860544, '2-hop', 1, 2, 'third-party', 'partial', '观测', (6815680, 6754768, 5846208), (), (5859296,), (), (), (1952224, 'hyper::body::incoming::Sender'), None, 'hyper::body::incoming::Sender'),
    (5861488, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832, 9745216), (), (5849312, 5850832, 5851440), (), (), (1969536, '(http::uri::scheme::Scheme, http::uri::authority::Authority)'), None, '(http::uri::scheme::Scheme, http::uri::authority::Authority)'),
    (5862304, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5864448, 5726000, 6920512, 5866720), (), (5846832, 5849312), (), (), (1963568, 'hyper::client::conn::http1::SendRequest<reqwest::async_impl::body::Body>'), None, 'hyper::client::conn::http1::SendRequest<reqwest::async_impl::body::Body>'),
    (5864576, '2-hop', 1, 0, 'spec-rc', 'unique', '观测', (5846560, 5855216, 5863328, 5406832), (), (5419296, 5737696), (10208592,), (), (1983056, 'Arc<reqwest::async_impl::client::ClientRef>>::drop_slow'), None, 'Arc<reqwest::async_impl::client::ClientRef>>::drop_slow'),
    (5877152, '2-hop', 1, 0, 'spec-io', 'unique', '观测', (5406816, 9559417, 'memcpy'), (), (5901856,), (), (), (1871152, 'Box<dyn core::error::Error + core::marker::Send + core::marker::Sync> as core::convert::From<&str>'), None, 'Box<dyn core::error::Error + core::marker::Send + core::marker::Sync> as core::convert::From<&str>'),
    (6763328, '2-hop', 1, 2, 'third-party', 'unique', '观测', (6808608, 6762912, 5406832), (), (6770976,), (), (), (3102448, 'hyper::ext::HeaderCaseMap'), None, 'hyper::ext::HeaderCaseMap'),
    (6808608, '2-hop', 1, 2, 'third-party', 'unique', '观测', (6806848, 9745216), (), (6763328, 6807280), (), (), (3064816, 'Vec<http::header::map::Bucket<bytes::bytes::Bytes>> as core::ops::drop::Drop>::drop'), None, 'Vec<http::header::map::Bucket<bytes::bytes::Bytes>> as core::ops::drop::Drop>::drop'),
    (7017376, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832,), (), (7016864,), (), (), (3271680, 'TinyVec<[(u8, char); 4'), None, 'TinyVec<[(u8, char); 4'),
    (7056096, 'none', 1, 0, 'spec-io', 'closed-icf', '逐位', (), (), (), (9915760, 9915848, 9915936, 9916024), (), None, None, 'is_read_vectored'),
    (7057136, '2-hop', 1, 2, 'third-party', 'unique', '观测', (7058288, 7057728, 7158656, 5406832), (), (7169088,), (), (), (3475072, 'drop_glue::<tiny_http::request::Request>'), None, 'drop_in_place::<tiny_http::request::Request>'),
    (7057728, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832,), (), (7057136, 7059120), (), (), (3473952, 'Vec<tiny_http::common::Header>'), None, 'Vec<tiny_http::common::Header>'),
    (7154464, '2-hop', 2, 0, 'spec-drop', 'partial', '观测', (5406832, 7155648), (256, 62), (7137920, 7169088), (), (), (3335008, 'std::sync::mpmc::list::Channel'), None, 'std::sync::mpmc::list::Channel'),
    (7164288, '2-hop', 1, 2, 'third-party', 'unique', '观测', (7185776, 7184960, 'close'), (), (7162752,), (), (), (3435904, 'tiny_http::Server>::from_listener'), None, 'tiny_http::Server>::from_listener'),
    (7164624, '2-hop', 1, 2, 'third-party', 'unique', '观测', (7145840, 7166496, 5406832), (), (7166016,), (), (), (3467696, 'tiny_http::util::sequential::SequentialReader'), None, 'tiny_http::util::sequential::SequentialReader'),
    (7165232, '2-hop', 1, 0, 'spec-drop', 'unique', '观测', (5406832, 9745216), (24, 8), (7162752, 7166016, 7166496), (9918552,), (), (165680, 'drop_glue::<core::io::error::Error>'), None, 'drop_in_place::<std::io::error::Error>'),
    (7165408, '2-hop', 1, 2, 'third-party', 'unique', '观测', (7058288, 7158656, 5406832), (), (7169088,), (), (), (1150288, 'drop_glue::<tiny_http::request::Request>'), None, 'drop_in_place::<tiny_http::request::Request>'),
    (7166016, '2-hop', 1, 2, 'third-party', 'partial', '观测', (7165232, 7164624, 7166496, 7159648), (), (7164048, 7164416, 7169088), (), (), (3436144, 'tiny_http::client::ClientConnection'), None, 'tiny_http::client::ClientConnection'),
    (7166496, '2-hop', 1, 2, 'third-party', 'unique', '观测', (9389424, 7165232, 'close'), (), (7164624, 7166016), (), (), (3423200, 'RefinedTcpStream as core::ops::drop::Drop>::drop'), None, 'RefinedTcpStream as core::ops::drop::Drop>::drop'),
    (7173120, '2-hop', 2, 2, 'third-party', 'unique', '观测', (7058288, 7158656, 5406832), (), (7174704,), (), (), (3475072, 'drop_glue::<tiny_http::request::Request>'), None, 'drop_in_place::<tiny_http::request::Request>'),
    (7198176, '2-hop', 1, 0, 'spec-drop', 'unique', '观测', (5406832, 9460864, 7141632), (), (7185824, 7197712), (), ('thread result panicked on drop',), (3422768, 'Packet<()> as core::ops::drop::Drop>::drop'), None, 'Packet<()> as core::ops::drop::Drop>::drop'),
    (7199088, '2-hop', 1, 2, 'third-party', 'unique', '观测', (7199360, 9745216), (176,), (7201776,), (), (), (3480016, 'VecDeque<tiny_http::util::messages_queue::Control<tiny_http::Message>>'), None, 'Control<tiny_http::Message>'),
    (7199360, '2-hop', 1, 2, 'third-party', 'unique', '观测', (7058288, 7158656, 5406832), (), (7199088, 7201776, 7202176), (), (), (3475072, 'drop_glue::<tiny_http::request::Request>'), None, 'drop_in_place::<tiny_http::request::Request>'),
    (7201776, '2-hop', 1, 2, 'third-party', 'unique', '观测', (7199088, 7199360, 9745216), (176,), (7184960, 7198608), (), (), (3480016, 'VecDeque<tiny_http::util::messages_queue::Control<tiny_http::Message>> as core::ops::drop::Drop>::drop'), None, 'VecDeque<tiny_http::util::messages_queue::Control<tiny_http::Message>> as core::ops::drop::Drop>::drop'),
    (8502384, '2-hop', 1, 0, 'spec-fmt', 'unique', '观测', (9625936, 9633088, 9633280), (33554432, 67108864), (8503504, 8508848), (10152288,), (), None, None, '<u32 as core::fmt::Debug>::fmt'),
    (8517536, 'none', 1, 2, 'third-party', 'partial', '观测', (9581616, 9586080), (7, 5, 3), (), (10152512,), ('Payload', 'Empty'), None, None, 'NlPayload'),
    (8601776, '2-hop', 1, 2, 'third-party', 'partial', '观测', (8601776, 8621696, 5406832, 'memcpy'), (712, 696), (8586288,), (), (), (4828080, 'clap_builder::builder::command::Command'), None, 'clap_builder::builder::command::Command'),
    (8619408, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8645952, 5406832, 9745216), (), (8617744,), (), (), (4927888, 'drop_glue::<clap_builder::error::Error>'), None, 'drop_in_place::<clap_builder::error::Error>'),
    (8619824, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8643088, 5406832, 9745216), (), (8621696,), (), (), (4984304, 'drop_glue::<clap_builder::mkeymap::MKeyMap>'), None, 'drop_in_place::<clap_builder::mkeymap::MKeyMap>'),
    (8623296, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8646928, 8623296, 5406832), (), (8617744, 8623296), (), (), (4931648, 'drop_glue::<clap_builder::parser::matches::arg_matches::ArgMatches>'), None, 'drop_in_place::<clap_builder::parser::matches::arg_matches::ArgMatches>'),
    (8624208, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832,), (), (8604208,), (), (), (4983920, 'ChildGraph<clap_builder::util::id::Id>'), None, 'ChildGraph<clap_builder::util::id::Id>'),
    (8625744, '2-hop', 1, 0, 'spec-vec', 'unique', '观测', (9559760, 8751696, 5406816), (96,), (8813712,), (), (), (4805088, 'sc_spec_vals::{closure#0}>>>::from_iter'), None, 'sc_spec_vals::{closure#0}>>>::from_iter'),
    (8634800, '2-hop', 1, 0, 'spec-vec', 'unique', '观测', (5406816, 9559436, 8646352), (8,), (8669072,), (), (), (4819648, 'Vec<std::ffi::os_str::OsString> as alloc::vec::spec_from_iter_nested::SpecFromIterNested'), None, 'Vec<std::ffi::os_str::OsString> as alloc::vec::spec_from_iter_nested::SpecFromIterNested'),
    (8635216, '2-hop', 1, 0, 'spec-vec', 'unique', '观测', (8871104, 8751696, 5406816), (96,), (8837264,), (), (), (4818816, 'spec_vals::{closure#1}>>>::from_iter'), None, 'spec_vals::{closure#1}>>>::from_iter'),
    (8640784, '2-hop', 1, 0, 'spec-vec', 'unique', '观测', (8751696, 8646208, 5406816, 'memcpy'), (96,), (8837264,), (), (), (4806784, 'spec_vals::{closure#5}>>>::from_iter'), None, 'spec_vals::{closure#5}>>>::from_iter'),
    (8642800, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8643088, 5406832, 9745216), (), (8644672, 8652640), (), (), (4984304, 'drop_glue::<clap_builder::mkeymap::MKeyMap>'), None, 'drop_in_place::<clap_builder::mkeymap::MKeyMap>'),
    (8643088, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832, 9745216), (), (8619824, 8642800, 8714304, 8842640, 8893056), (), (), (5095024, 'drop_glue::<clap_builder::builder::arg::Arg>'), None, 'drop_in_place::<clap_builder::builder::arg::Arg>'),
    (8645952, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832,), (), (8619408, 8713888, 8789360), (), (), (5058608, 'drop_glue::<clap_builder::error::context::ContextValue>'), None, 'drop_in_place::<clap_builder::error::context::ContextValue>'),
    (8646928, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832, 8647696, 8648240), (), (8623296, 8717008, 8789008), (), (), (5059392, 'drop_glue::<clap_builder::parser::matches::matched_arg::MatchedArg>'), None, 'drop_in_place::<clap_builder::parser::matches::matched_arg::MatchedArg>'),
    (8648144, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8665872, 5406832, 9745216), (), (8658976,), (), (), (4794896, 'Vec<clap_builder::builder::ext::BoxedExtension>'), None, 'Vec<clap_builder::builder::ext::BoxedExtension>'),
    (8649472, '2-hop', 1, 0, 'spec-vec', 'unique', '观测', (8751696, 5406816, 'memcpy'), (), (8813712,), (), (), (4792224, 'sc_spec_vals::{closure#1}>>'), None, 'sc_spec_vals::{closure#1}>>'),
    (8659264, '2-hop', 1, 0, 'spec-vec', 'unique', '观测', (8642384, 5406816, 9559436), (8,), (8784560,), (), (), (4820032, 'Vec<alloc::vec::Vec<clap_builder::util::any_value::AnyValue>> as core::clone::Clone>::clone'), None, 'Vec<alloc::vec::Vec<clap_builder::util::any_value::AnyValue>> as core::clone::Clone>::clone'),
    (8665872, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832, 8645856, 9745216), (), (8648144, 8714720, 8842928), (), (), (4835248, 'Vec<clap_builder::builder::ext::BoxedExtension> as core::ops::drop::Drop>::drop'), None, 'Vec<clap_builder::builder::ext::BoxedExtension> as core::ops::drop::Drop>::drop'),
    (8666224, '2-hop', 1, 0, 'spec-vec', 'partial', '观测', (8930912, 8751696, 8647360, 5406816), (128,), (8897600,), (), (), (4801984, 'Vec<(f64, alloc::string::String)> as alloc::vec::spec_from_iter::SpecFromIter'), None, 'Vec<(f64, alloc::string::String)> as alloc::vec::spec_from_iter::SpecFromIter'),
    (8666720, '2-hop', 1, 0, 'spec-vec', 'unique', '观测', (5406816, 8646208, 9559436), (), (8764032,), (), (), (4800176, 'invalid_value::{closure#0}>>>::from_iter'), None, 'invalid_value::{closure#0}>>>::from_iter'),
    (8667008, '2-hop', 1, 0, 'spec-vec', 'partial', '观测', (8930032, 8751696, 8647360, 5406816), (128,), (8897392,), (), (), (4801984, 'Vec<(f64, alloc::string::String)> as alloc::vec::spec_from_iter::SpecFromIter'), None, 'Vec<(f64, alloc::string::String)> as alloc::vec::spec_from_iter::SpecFromIter'),
    (8667504, '2-hop', 1, 0, 'spec-vec', 'partial', '观测', (8931520, 8751696, 8647360, 5406816), (128,), (8898080,), (), (), (4801984, 'Vec<(f64, alloc::string::String)> as alloc::vec::spec_from_iter::SpecFromIter'), None, 'Vec<(f64, alloc::string::String)> as alloc::vec::spec_from_iter::SpecFromIter'),
    (8668000, '2-hop', 1, 0, 'spec-vec', 'partial', '观测', (8928336, 8751696, 8647360, 5406816), (128,), (8897808,), (), (), (4801984, 'Vec<(f64, alloc::string::String)> as alloc::vec::spec_from_iter::SpecFromIter'), None, 'Vec<(f64, alloc::string::String)> as alloc::vec::spec_from_iter::SpecFromIter'),
    (8713888, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8645952, 5406832, 9745216), (), (8673120,), (), (), (4927888, 'drop_glue::<clap_builder::error::Error>'), None, 'drop_in_place::<clap_builder::error::Error>'),
    (8714304, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8643088, 5406832, 9745216), (), (8699600, 8714720), (), (), (4984304, 'drop_glue::<clap_builder::mkeymap::MKeyMap>'), None, 'drop_in_place::<clap_builder::mkeymap::MKeyMap>'),
    (8714720, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8714304, 8717376, 8665872, 5406832), (712,), (8699600,), (), (), (4984768, 'drop_glue::<clap_builder::builder::command::Command>'), None, 'drop_in_place::<clap_builder::builder::command::Command>'),
    (8716368, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8717008, 8717776, 5406832), (), (8673120,), (), (), (4928624, 'drop_glue::<clap_builder::parser::arg_matcher::ArgMatcher>'), None, 'drop_in_place::<clap_builder::parser::arg_matcher::ArgMatcher>'),
    (8717008, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8646928, 8717008, 5406832), (), (8673120, 8716368, 8717008), (), (), (4931648, 'drop_glue::<clap_builder::parser::matches::arg_matches::ArgMatches>'), None, 'drop_in_place::<clap_builder::parser::matches::arg_matches::ArgMatches>'),
    (8717376, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8644672, 5406832, 9745216), (), (8699600, 8714720), (), (), (4983520, 'Vec<clap_builder::builder::command::Command>'), None, 'Vec<clap_builder::builder::command::Command>'),
    (8719840, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8763328, 8788384, 8751120), (2,), (8778480,), (), (), (5055552, 'extend_unchecked::<[(clap_builder::error::context::ContextKind, clap_builder::error::context::ContextValue); 2'), None, 'extend_unchecked::<[(clap_builder::error::context::ContextKind, clap_builder::error::context::ContextValue); 2'),
    (8720288, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8763392, 8788384, 8751120), (3, 112), (8778544,), (), (), (5056016, 'extend_unchecked::<[(clap_builder::error::context::ContextKind, clap_builder::error::context::ContextValue); 3'), None, 'extend_unchecked::<[(clap_builder::error::context::ContextKind, clap_builder::error::context::ContextValue); 3'),
    (8735824, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832,), (), (8725216,), (), (), (5094832, 'FlatMap<clap_builder::util::id::Id, alloc::vec::Vec<clap_builder::util::id::Id>>'), None, 'FlatMap<clap_builder::util::id::Id, alloc::vec::Vec<clap_builder::util::id::Id>>'),
    (8755248, 'none', 1, 0, 'spec-sort', 'closed-icf', '观测', (), (5, 32), (8897392, 8897600, 8897808, 8898080), (), (), (4967824, 'insertion_sort_shift_left::<(f64, alloc::string::String)'), None, 'insertion_sort_shift_left::<(f64, alloc::string::String)'),
    (8763328, 'none', 1, 2, 'third-party', 'unique', '观测', (8788384,), (), (8719840,), (), (), (5054016, 'MaybeUninit<(clap_builder::error::context::ContextKind'), None, 'MaybeUninit<(clap_builder::error::context::ContextKind'),
    (8763392, 'none', 1, 2, 'third-party', 'unique', '观测', (8788384,), (), (8720288,), (), (), (5054080, 'MaybeUninit<(clap_builder::error::context::ContextKind'), None, 'MaybeUninit<(clap_builder::error::context::ContextKind'),
    (8778480, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8719840, 8789232), (32,), (4417680, 8776080), (10205352,), (), (5111952, '<clap_builder::error::Error>::extend_context_unchecked::<2'), None, '<clap_builder::error::Error>::extend_context_unchecked::<2'),
    (8778544, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8720288, 8789232), (32,), (8764032, 8771632), (10219336,), (), (5112016, '<clap_builder::error::Error>::extend_context_unchecked::<3'), None, '<clap_builder::error::Error>::extend_context_unchecked::<3'),
    (8782912, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406816, 8790224, 9559417), (80,), (8673120,), (), (), (5061856, '<clap_builder::parser::arg_matcher::ArgMatcher>::subcommand'), None, '<clap_builder::parser::arg_matcher::ArgMatcher>::subcommand'),
    (8788656, '2-hop', 1, 0, 'spec-drop', 'partial', '观测', (5406832, 9745216), (), (8769792,), (), (), (5703632, 'drop_box_raw::<dyn core::error::Error'), None, 'Box<dyn core::error::Error'),
    (8789008, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8646928, 5406832, 9745216), (), (8617744, 8789952, 8790224), (), (), (5058384, 'FlatMap<clap_builder::util::id::Id, clap_builder::parser::matches::matched_arg::MatchedArg>'), None, 'FlatMap<clap_builder::util::id::Id, clap_builder::parser::matches::matched_arg::MatchedArg>'),
    (8789952, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8789008, 8790224, 5406832), (), (8784560,), (), (), (5058880, 'drop_glue::<clap_builder::parser::arg_matcher::ArgMatcher>'), None, 'drop_in_place::<clap_builder::parser::arg_matcher::ArgMatcher>'),
    (8790224, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8789008, 8790224, 5406832), (), (8782912, 8789952, 8790224), (), (), (5059248, 'drop_glue::<clap_builder::parser::matches::arg_matches::SubCommand>'), None, 'drop_in_place::<clap_builder::parser::matches::arg_matches::SubCommand>'),
    (8790416, '2-hop', 1, 0, 'spec-drop', 'partial', '观测', (9395632,), (12, 8), (8782016,), (), (), None, None, 'ReentrantLockGuard'),
    (8801648, '2-hop', 1, 0, 'spec-vec', 'closed-icf', '观测', (5406848, 9559417), (8,), (8897392, 8897600, 8897808, 8898080), (), (), (5114064, 'from_iter_in_place::<core::iter::adapters::map::Map<alloc::vec::into_iter::IntoIter<(f64, alloc::string::String)>'), None, 'from_iter_in_place::<core::iter::adapters::map::Map<alloc::vec::into_iter::IntoIter<(f64, alloc::string::String)>'),
    (8813712, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8625744, 8649472, 8805904, 9559760), (), (8814352,), (), (', ',), (4852304, '<clap_builder::output::help_template::HelpTemplate>::sc_spec_vals'), None, '<clap_builder::output::help_template::HelpTemplate>::sc_spec_vals'),
    (8842320, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832,), (), (8809104,), (), (), (5067632, 'Vec<((usize, alloc::string::String), &clap_builder::builder::arg::Arg)>'), None, 'Vec<((usize, alloc::string::String), &clap_builder::builder::arg::Arg)>'),
    (8842640, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8643088, 5406832, 9745216), (), (8818320, 8843056), (), (), (4984304, 'drop_glue::<clap_builder::mkeymap::MKeyMap>'), None, 'drop_in_place::<clap_builder::mkeymap::MKeyMap>'),
    (8842928, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8665872, 5406832), (), (8843056,), (), (), (4984624, 'drop_glue::<clap_builder::builder::ext::Extensions>'), None, 'drop_in_place::<clap_builder::builder::ext::Extensions>'),
    (8843056, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8842640, 8842928, 8844736, 8844944, 8845312), (712,), (8818320,), (), (), (4984768, 'drop_glue::<clap_builder::builder::command::Command>'), None, 'drop_in_place::<clap_builder::builder::command::Command>'),
    (8844736, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8644672, 5406832, 9745216), (), (8818320, 8843056), (), (), (4983520, 'Vec<clap_builder::builder::command::Command>'), None, 'Vec<clap_builder::builder::command::Command>'),
    (8844944, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832,), (), (8818320, 8843056), (), (), (4983728, 'Vec<clap_builder::builder::arg_group::ArgGroup>'), None, 'Vec<clap_builder::builder::arg_group::ArgGroup>'),
    (8845312, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832, 9745216), (), (8818320, 8843056), (), (), (4982896, 'Option<clap_builder::builder::value_parser::ValueParser>'), None, 'Option<clap_builder::builder::value_parser::ValueParser>'),
    (8893056, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8643088, 5406832, 9745216), (), (8880336, 8894928), (), (), (4984304, 'drop_glue::<clap_builder::mkeymap::MKeyMap>'), None, 'drop_in_place::<clap_builder::mkeymap::MKeyMap>'),
    (8894800, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8665872, 5406832), (), (8894928,), (), (), (4984624, 'drop_glue::<clap_builder::builder::ext::Extensions>'), None, 'drop_in_place::<clap_builder::builder::ext::Extensions>'),
    (8894928, '2-hop', 1, 2, 'third-party', 'unique', '观测', (8893056, 8894800, 8896560, 8896896), (712,), (8880336,), (), (), (4984768, 'drop_glue::<clap_builder::builder::command::Command>'), None, 'drop_in_place::<clap_builder::builder::command::Command>'),
    (8896560, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832,), (), (8880336, 8894928), (), (), (4983728, 'Vec<clap_builder::builder::arg_group::ArgGroup>'), None, 'Vec<clap_builder::builder::arg_group::ArgGroup>'),
    (8896896, '2-hop', 1, 2, 'third-party', 'unique', '观测', (5406832, 9745216), (), (8880336, 8894928), (), (), (4982896, 'Option<clap_builder::builder::value_parser::ValueParser>'), None, 'Option<clap_builder::builder::value_parser::ValueParser>'),
    (8897392, '2-hop', 1, 2, 'third-party', 'partial', '观测', (8667008, 8755248, 8801648, 8902640), (), (8764032,), (), (), (5037696, 'clap_builder::parser::features::suggestions::did_you_mean'), None, 'clap_builder::parser::features::suggestions::did_you_mean'),
    (8897600, '2-hop', 1, 2, 'third-party', 'partial', '观测', (8666224, 8755248, 8801648, 8901072), (), (8898080, 8925088), (), (), (5037696, 'clap_builder::parser::features::suggestions::did_you_mean'), None, 'clap_builder::parser::features::suggestions::did_you_mean'),
    (8897808, '2-hop', 1, 2, 'third-party', 'partial', '观测', (8668000, 8755248, 8801648, 8901392), (), (8673120,), (), (), (5037696, 'clap_builder::parser::features::suggestions::did_you_mean'), None, 'clap_builder::parser::features::suggestions::did_you_mean'),
    (8898080, '2-hop', 1, 2, 'third-party', 'partial', '观测', (8667504, 8755248, 8801648, 8897600, 8925088, 8586288), (), (8673120,), (), (), None, 'did_you_mean_flag', 'did_you_mean_flag'),
    (8925088, '2-hop', 1, 2, 'third-party', 'partial', '观测', (8586288, 8897600, 'bcmp', 'memcpy'), (712,), (8898080,), (), (), None, 'did_you_mean_flag', 'did_you_mean_flag_suffix'),
    (9183856, '2-hop', 0, 1, 'godot-core', 'unique', '观测', (9003184, 9185072, 9185392, 5406832), (), (9182848,), (), (), (5283792, 'godot_core::meta::class_id::ClassIdCache'), None, 'godot_core::meta::class_id::ClassIdCache'),
    (9184368, '2-hop', 0, 1, 'godot-core', 'unique', '观测', (9184816, 9184528, 5406832), (192, 8), (9184816,), (), (), (386128, 'godot_core::meta::error::call_error::SourceError'), None, 'godot_core::meta::error::call_error::SourceError'),
    (9184816, '2-hop', 0, 1, 'godot-core', 'unique', '观测', (9184368, 5406832), (), (9163024, 9184368), (), (), (5284912, 'godot_core::meta::error::call_error::InnerCallError'), None, 'godot_core::meta::error::call_error::InnerCallError'),
    (9224144, '2-hop', 0, 1, 'godot-ffi', 'unique', '观测', (9268896, 9239744, 5406832), (), (9226288,), (), (), (5453840, 'godot_ffi::string_cache::StringCache'), None, 'godot_ffi::string_cache::StringCache'),
    (9224400, '2-hop', 0, 1, 'godot-ffi', 'unique', '观测', (5406832,), (8,), (9222256,), (), (), (5447936, 'godot_ffi::StartupMessage'), None, 'godot_ffi::StartupMessage'),
    (9254864, '2-hop', 0, 0, 'spec-drop', 'partial', '观测', (9395632, 9466624), (1, 2), (9259264,), (), (), (1149264, 'MutexGuard'), None, 'MutexGuard'),
    (9255328, '2-hop', 0, 1, 'godot-ffi', 'unique', '观测', (9268896, 9239744, 9239696, 5406832), (), (9255824,), (), (), (5454096, 'godot_ffi::gen::table_builtins::BuiltinMethodTable'), None, 'godot_ffi::gen::table_builtins::BuiltinMethodTable'),
    (9741312, 'none', 1, 2, 'third-party', 'unique', '观测', (9636640, 9636208), (18942722526358315, 96), (9741712, 9742368, 9744384), (), (), None, None, '__cxa_begin_catch'),
    (9741712, 'none', 1, 2, 'third-party', 'unique', '观测', (9741312, 9636288), (96, 40), (9741632,), (), (), None, None, 'failed_throw'),
    (9742368, 'none', 1, 2, 'third-party', 'unique', '观测', (9745760, 9741312, 9744384, 9744064), (7197,), (), (10228976,), (), None, None, '__gxx_personality_v0'),
    (9744384, 'none', 1, 2, 'third-party', 'partial', '观测', (9744064, 9741312, 9636288), (7197, 127), (9742368,), (), (), None, None, 'scan_eh_tab'),
]

EXPECTED_ADDRS = [r[0] for r in RULES]
RULES_BY_VA = {r[0]: r for r in RULES}


def self_audit() -> None:
    raw = SCRIPT_PATH.read_bytes()
    check(len(raw) < MAX_SCRIPT_BYTES, f"script size {len(raw)} >= {MAX_SCRIPT_BYTES}")
    src = raw.decode("utf-8")
    tree = ast.parse(src, filename=str(SCRIPT_PATH))
    for node in ast.walk(tree):
        check(not isinstance(node, ast.Assert), "forbidden assert statement found")
    forbidden = (
        "global_" + "triage",
        "v2_" + "task_",
        "addr_" + "pins",
        "function_" + "coverage",
        ".agent-" + "work",
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for pat in forbidden:
                check(pat not in node.value, f"forbidden circular/scratch reference {pat!r}")


def verify_binaries(elf: LinuxElf, xp: CrossPlatformChecker) -> dict[int, tuple[int, int, int, str]]:
    """Independently verifies all 149 Linux FDE proofs + cross-platform witnesses."""
    callers_map = elf.scan_callers()
    fde_cache: dict[int, tuple[int, int, int, str]] = {}
    for rule in RULES:
        (va, _, _, _, _, _, _, req_callees, req_imms,
         req_callers, req_slots, req_strs, mac_chk, win_chk, _) = rule
        lo, hi, sz, sha16 = elf.fde_info(va)
        check(lo == va, f"FDE start {lo:#x} != {va:#x}")
        fde_cache[va] = (lo, hi, sz, sha16)
        callees, imms, strs = elf.fde_features(va)
        for c in req_callees:
            check(c in callees, f"{va:#x}: missing callee {c!r}")
        for im in req_imms:
            check(im in imms, f"{va:#x}: missing immediate {im:#x}")
        actual_callers = callers_map.get(va, set())
        for rc in req_callers:
            check(rc in actual_callers, f"{va:#x}: missing caller {rc:#x}")
        actual_slots = set(elf.rev_rela.get(va, ()))
        for sl in req_slots:
            check(sl in actual_slots, f"{va:#x}: missing reloc slot {sl:#x}")
        if va == 0x3CC7C0:
            # Vec len and data, 64-byte line stride, then 8-byte Box pointers.
            check(elf.rd(0x3CC7CE, 4) == bytes.fromhex("48 8b 47 10")
                  and elf.rd(0x3CC7DF, 4) == bytes.fromhex("4c 8b 67 08")
                  and elf.rd(0x3CC7F9, 4) == bytes.fromhex("48 c1 e0 06")
                  and elf.rd(0x3CC825, 4) == bytes.fromhex("4a 8b 3c fb"),
                  "0x3cc7c0 missing nested Vec strides")
            # The Mac wrapper, element and Box are separate bodies, in this order.
            for addr, ty in ((0x8A600, CACHE_LINES), (0xDBEF0, CACHE_LINE), (0xDB0D0, CACHE_BOX)):
                check(f"core::ptr::drop_glue::<{ty}>" in xp.mac_dem.get(addr, ()),
                      f"macOS {addr:#x} missing exact drop_glue for {ty}")
            for site, dest in ((0x8A62D, 0xDBEF0), (0x8A68D, 0xDBEF0),
                               (0xDBF4C, 0xDB0D0), (0xDBFDC, 0xDB0D0)):
                check(xp.mac_data[site:site + 5] == b"\xe8" + struct.pack("<i", dest - site - 5),
                      f"macOS {site:#x} missing call to {dest:#x}")
        if va == 0x5013B0:
            check(elf.rd(0x5013EC, 5) == b"\xe8" + struct.pack("<i", 0x3CC7C0 - 0x5013F1)
                  and elf.rd(0x5013FD, 9) == bytes.fromhex("48 c1 e6 06 ba 40 00 00 00"),
                  "0x5013b0 missing Vec::drop and caller-side storage release")
        if va == 0x94A820:
            check(elf.has_eh_cie_ref(0x9C14F0), "0x94a820 missing .eh_frame CIE ref to 0x9c14f0")
            xp.check_android("DW.ref.__gxx_personality_v0")
        if va == 0x400DD0:
            xp.check_android("mpmc::list::Channel<T> as core::ops::drop::Drop>::drop")
        for st in req_strs:
            check(any(st in s for s in strs), f"{va:#x}: missing rodata string {st!r}")
        if mac_chk is not None:
            xp.check_mac(mac_chk[0], mac_chk[1])
        if win_chk is not None:
            xp.check_win(win_chk)
    return fde_cache


def validate_tsv_rows(
    rows: list[dict[str, str]],
    fde_cache: dict[int, tuple[int, int, int, str]],
) -> None:
    check(len(rows) == 149, f"expected 149 rows, got {len(rows)}")
    addrs = [int(r["addr"], 16) for r in rows]
    check(addrs == EXPECTED_ADDRS, "TSV addresses do not match pinned 149-target set")
    for r in rows:
        va = int(r["addr"], 16)
        rule = RULES_BY_VA[va]
        (_, prox, pre_i, cls_i, sub, cert, grade, req_callees, _,
         req_callers, req_slots, _, mac_chk, _, sym_tok) = rule
        lo, hi, sz, sha16 = fde_cache[va]
        check(r["fde_start"] == f"{lo:#x}", f"{va:#x}: fde_start mismatch")
        check(r["fde_end"] == f"{hi:#x}", f"{va:#x}: fde_end mismatch")
        check(r["fde_size"] == str(sz), f"{va:#x}: fde_size mismatch")
        check(r["fde_sha256_16"] == sha16, f"{va:#x}: sha256_16 mismatch")
        check(r["address_band"] == addr_band(va), f"{va:#x}: address_band mismatch")
        check(r["game_proximity"] == prox, f"{va:#x}: game_proximity mismatch")
        check(r["pre_a3_cls_sub"] == PRE_LIST[pre_i], f"{va:#x}: pre_a3 mismatch")
        check(r["verdict"] in VALID_VERDICTS, f"{va:#x}: invalid verdict")
        check(r["proposed_cls"] == CLS_LIST[cls_i], f"{va:#x}: proposed_cls mismatch")
        check(r["proposed_sub"] == sub, f"{va:#x}: proposed_sub mismatch")
        check(r["inner_certainty"] == cert and cert in VALID_CERTAINTY, f"{va:#x}: certainty mismatch")
        check(r["evidence_grade"] == grade and grade in VALID_GRADES, f"{va:#x}: grade mismatch")
        if r["verdict"] == "resolved":
            check(r["evidence_grade"] in RESOLVED_GRADES, f"{va:#x}: resolved needs 逐位/观测")
            check(r["proposed_cls"] != "unknown", f"{va:#x}: resolved cannot be unknown")
        else:
            check(r["evidence_grade"] in UNKNOWN_GRADES, f"{va:#x}: unknown needs 推断/未知")
            check(r["proposed_cls"] == "unknown", f"{va:#x}: unknown verdict requires cls=unknown")
        check(r["src_gap"] == "-", f"{va:#x}: unexpected src_gap {r['src_gap']!r}")
        check(sym_tok in r["concrete_symbol"], f"{va:#x}: concrete_symbol missing proven token {sym_tok!r}")
        if va == 0x3CC7C0:
            check(r["concrete_symbol"] == sym_tok, "0x3cc7c0 must name the outer Vec drop method")
        # Bind evidence_detail & witness directly to this FDE's binary facts
        check(f"{sz}B" in r["evidence_detail"], f"{va:#x}: evidence_detail missing size {sz}B")
        if mac_chk is not None:
            check(f"{mac_chk[0]:#x}" in r["cross_platform_witness"], f"{va:#x}: witness missing macOS {mac_chk[0]:#x}")
        if va == 0x3CC7C0:
            check(r["cross_platform_witness"] == "macOS-x86_64 0x8a600 (whole Vec glue) -> 0xdbef0 (item) -> 0xdb0d0 (Box)",
                  "0x3cc7c0 incorrect macOS Vec -> item -> Box chain")
            for fact in ("Vec::drop", "stride 64 at 0x3cc7f9",
                         "inner stride 8 calls 0x3ca020 (Box<Cache>) at 0x3cc82c",
                         "outer allocation freed by caller"):
                check(fact in r["evidence_detail"], f"0x3cc7c0 missing {fact}")
        if va == 0x5013B0:
            check("0x5013ec calls Vec::drop(0x3cc7c0)" in r["evidence_detail"],
                  "0x5013b0 must reference the outer Vec::drop")
        for sl in req_slots:
            check(f"{sl:#x}" in r["evidence_detail"], f"{va:#x}: missing reloc slot {sl:#x} in evidence_detail")
        if req_callers:
            check(
                any(f"{c:#x}" in r["owner_or_caller"] or f"{c:#x}" in r["evidence_detail"] for c in req_callers),
                f"{va:#x}: owner/evidence cites none of verified callers {[hex(c) for c in req_callers]}",
            )


def run_negative_tests(
    rows: list[dict[str, str]],
    fde_cache: dict[int, tuple[int, int, int, str]],
) -> None:
    def must_fail(mutated: list[dict[str, str]], label: str) -> None:
        try:
            validate_tsv_rows(mutated, fde_cache)
        except VerificationError:
            return
        raise VerificationError(f"negative test {label!r} unexpectedly passed")

    # 1. Symbol swap between two rows
    m1 = [dict(r) for r in rows]
    m1[1]["concrete_symbol"], m1[28]["concrete_symbol"] = m1[28]["concrete_symbol"], m1[1]["concrete_symbol"]
    must_fail(m1, "symbol_swap")

    # 2. Evidence & cross-platform witness swap between two rows
    m2 = [dict(r) for r in rows]
    m2[11]["evidence_detail"], m2[33]["evidence_detail"] = m2[33]["evidence_detail"], m2[11]["evidence_detail"]
    m2[11]["cross_platform_witness"], m2[33]["cross_platform_witness"] = m2[33]["cross_platform_witness"], m2[11]["cross_platform_witness"]
    must_fail(m2, "evidence_swap")

    # 3. Out-of-scope substitution (Task C3 0x45e5d0 replacing 0x3b8300)
    m3 = [dict(r) for r in rows]
    m3[0]["addr"] = "0x45e5d0"
    m3[0]["fde_start"] = "0x45e5d0"
    must_fail(m3, "out_of_scope_substitution")

    # 4. Evidence grade downgrade on resolved row
    m4 = [dict(r) for r in rows]
    m4[0]["evidence_grade"] = "推断"
    must_fail(m4, "grade_downgrade")

    # 5. Spurious src_gap injection
    m5 = [dict(r) for r in rows]
    m5[0]["src_gap"] = "fabricated_gap"
    must_fail(m5, "spurious_src_gap")

    # 6. Same-size (115B), same-family symbol swap (0x43c010 vs 0x43c300)
    m6 = [dict(r) for r in rows]
    m6[19]["concrete_symbol"], m6[23]["concrete_symbol"] = m6[23]["concrete_symbol"], m6[19]["concrete_symbol"]
    must_fail(m6, "same_size_symbol_swap")

    # 7. Same-size (115B) evidence_detail-only swap (0x43c010 vs 0x43c300)
    m7 = [dict(r) for r in rows]
    m7[19]["evidence_detail"], m7[23]["evidence_detail"] = m7[23]["evidence_detail"], m7[19]["evidence_detail"]
    must_fail(m7, "same_size_evidence_only_swap")

    # 8-11. Reject old or truncated witnesses even if the FDE size is right.
    for addr, field, old, new in (
        ("0x3cc7c0", "cross_platform_witness", "0x8a600", "0x8a6000"),
        ("0x3cc7c0", "cross_platform_witness", "0xdb0d0", "0x8b540"),
        ("0x3cc7c0", "evidence_detail", "Vec::drop", "CacheLine drop"),
        ("0x5013b0", "evidence_detail", "Vec::drop", "CacheLine drop"),
    ):
        altered = [dict(r) for r in rows]
        item = next(r for r in altered if r["addr"] == addr)
        item[field] = item[field].replace(old, new)
        must_fail(altered, f"{addr} {field} {old} -> {new}")


def read_tsv() -> list[dict[str, str]]:
    check(TSV_PATH.is_file(), f"missing TSV {TSV_PATH}")
    with TSV_PATH.open("r", encoding="utf-8", newline="") as f:
        r = csv.DictReader(f, delimiter="\t")
        check(r.fieldnames == HEADER, f"TSV header mismatch: {r.fieldnames}")
        return list(r)


def main() -> int:
    ap = argparse.ArgumentParser(description="Campaign v3 Task C2 149-FDE verifier")
    ap.add_argument("--check", action="store_true", help="Verify TSV against 5-platform binaries + negative tests")
    args = ap.parse_args()
    _ = args

    self_audit()
    ref = find_reference_dir()
    elf = LinuxElf(ref / "game" / "libgraphwarrust.so")
    needed_mac = {r[12][0] for r in RULES if r[12] is not None}
    xp = CrossPlatformChecker(ref, needed_mac)
    fde_cache = verify_binaries(elf, xp)
    rows = read_tsv()
    validate_tsv_rows(rows, fde_cache)
    run_negative_tests(rows, fde_cache)

    by_cls = collections.Counter(r["proposed_cls"] for r in rows)
    by_cert = collections.Counter(r["inner_certainty"] for r in rows)
    by_ver = collections.Counter(r["verdict"] for r in rows)
    gaps = sum(1 for r in rows if r["src_gap"] != "-")
    print(
        f"PASS v3_task_c2_reexposed: {len(rows)}/149 rows verified "
        f"(verdict={dict(by_ver)}, cls={dict(by_cls)}, cert={dict(by_cert)}, "
        f"src_gaps={gaps}, neg_tests=11/11, script_bytes={SCRIPT_PATH.stat().st_size})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
