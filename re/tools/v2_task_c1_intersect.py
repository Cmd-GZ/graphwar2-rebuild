#!/usr/bin/env python3
"""Independent 5-platform audit and verifier for Task C1: the 6 intersection FDEs (P ∩ H).

Targets (all 6 are true `.eh_frame` / `.eh_frame_hdr` FDE starts OMITTED from the frozen
13,263 Ghidra start denominator that ALSO serve as parent FDEs of Task C `dup:ghidra-split`
rows in `unknown_c_{mid,edge}.tsv` and appear in `c5_missing_fde_preaudit.tsv`):
  1. `0x4dad50..0x4dae5a` (0x10a B) — `core::ptr::drop_in_place<graphwarrust::graphwar_plane::GraphwarPlane>`
  2. `0x502600..0x50263e` (0x3e B)  — `core::ptr::drop_in_place<graphwarrust::polish_notation_converter::PolishNotationConverter>`
  3. `0x520860..0x520ae1` (0x281 B) — `core::ptr::drop_in_place<<graphwarrust::graphwar_audio_control::GraphwarAudioControl>::new::{closure#1}>`
  4. `0x5210b0..0x5211d6` (0x126 B) — `core::ptr::drop_in_place<alloc::sync::ArcInner<std::sync::poison::mutex::Mutex<graphwarrust::graphwar_turn_manager::GraphwarTurnData>>>`
  5. `0x5273f0..0x52755c` (0x16c B) — `<alloc::rc::Rc<core::cell::RefCell<graphwarrust::graphwar_game_recorder::GraphwarGameRecorder>>>::drop_slow`
  6. `0x527560..0x527648` (0xe8 B)  — `<alloc::rc::Rc<core::cell::RefCell<graphwarrust::graphwar_target_manager::GraphwarTargetManager>>>::drop_slow`

Design guarantees:
  - ZERO circular reads of `re/fixtures/global_triage.tsv`. Off-denominator exclusion is verified
    directly against `.reference/upstream/analysis/funcstarts_ghidra_va.pkl` (13,263 starts) and
    `.eh_frame` / `.eh_frame_hdr` (13,430 FDEs, 100% parity).
  - ZERO `assert`-only checks: every invariant uses explicit `require()` raising `VerifyError`,
    so `python -O` executes every verification and negative test identically.
  - Full 5-platform verification: Linux x86-64 ELF, macOS universal dylib (`x86_64` + `arm64`),
    Android arm64 unstripped `.symtab`, and Windows x64 COFF `.symtab`.
  - Built-in adversarial negative tests executed on every `--check` (or via `--neg-only`).

Usage:
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python re/tools/v2_task_c1_intersect.py --write
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python re/tools/v2_task_c1_intersect.py --check
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python -O re/tools/v2_task_c1_intersect.py --check
"""

from __future__ import annotations

import argparse
import bisect
import collections
import csv
import difflib
import hashlib
import os
import pickle
import re
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RE_DIR = HERE.parent
REPO = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures" / "v2_task_c1_intersect.tsv"
MID_TSV = RE_DIR / "fixtures" / "unknown_c_mid.tsv"
EDGE_TSV = RE_DIR / "fixtures" / "unknown_c_edge.tsv"
C5_TSV = RE_DIR / "fixtures" / "c5_missing_fde_preaudit.tsv"

sys.path.insert(0, str(HERE))

LINUX_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
ANDROID_SHA256 = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
FROZEN_GHIDRA_COUNT = 13263
EH_FDE_COUNT = 13430

POS_CTRL_GOT_SLOT = 0x9BAC98
POS_CTRL_GOT_TARGET = 0x3C2530
POS_CTRL_GOT_SITE = 0x3C30C1
POS_CTRL_DIRECT_FN = 0x5093F0
POS_CTRL_LEA_TARGET = 0x9585F8
NEG_CTRL_GHIDRA_FDE = 0x4ED670

TARGET_FDES = (0x4DAD50, 0x502600, 0x520860, 0x5210B0, 0x5273F0, 0x527560)

HEADER = [
    "fde_start",
    "fde_end",
    "fde_size",
    "fde_sha256_16",
    "insn_count",
    "decode_gaps",
    "lsda_va",
    "lsda_lpad_count",
    "in_eh_frame",
    "in_eh_frame_hdr",
    "in_ghidra_13263",
    "child_split_addrs",
    "child_split_source",
    "verdict",
    "proposed_cls",
    "proposed_sub",
    "specificity",
    "evidence_grade",
    "concrete_symbol",
    "linux_callers_and_slots",
    "cross_platform_witnesses",
    "cross_table_status",
    "src_missing_behavior",
    "evidence_detail",
]


class VerifyError(RuntimeError):
    """Raised when any binary, cross-platform, or cross-table invariant fails."""


def require(cond: object, msg: str) -> None:
    if not cond:
        raise VerifyError(msg)


def find_reference() -> Path:
    cands: list[Path] = []
    for env_key in ("GW2_REFERENCE_DIR", "GW2_REFERENCE"):
        val = os.environ.get(env_key)
        if val:
            cands.append(Path(val))
    p = REPO
    for _ in range(8):
        cands.append(p / ".reference")
        p = p.parent
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        if out:
            cdir = Path(out) if os.path.isabs(out) else (REPO / out)
            cands.append(cdir.resolve().parent / ".reference")
    except OSError:
        pass
    for c in cands:
        if (c / "steam" / "2026-08-28" / "libgraphwarrust.so").exists():
            return c
    raise VerifyError("cannot find .reference directory (set GW2_REFERENCE_DIR)")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


REF = find_reference()
LINUX_SO = REF / "steam" / "2026-08-28" / "libgraphwarrust.so"
ANDROID_SO = REF / "steam" / "android-2.0.60" / "libgraphwarrust.so"
WIN_DLL = REF / "windows" / "graphwarrust-2.0.60.dll"
GHIDRA_PKL = REF / "upstream" / "analysis" / "funcstarts_ghidra_va.pkl"
os.environ.setdefault("GW2_SO", str(LINUX_SO))

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_GRP_CALL, CS_GRP_JUMP, CS_MODE_64, CS_MODE_ARM  # noqa: E402
from capstone import arm64_const as A64  # noqa: E402
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RBP, X86_REG_RIP, X86_REG_RSP  # noqa: E402
import addr_probe  # noqa: E402
import macos_symbols as ms  # noqa: E402
import win_names  # noqa: E402
from loc_xrefs import Elf  # noqa: E402
from unknown_c_mid import parse_eh_frame_hdr, parse_eh_frame_with_lsda  # noqa: E402

XMD = Cs(CS_ARCH_X86, CS_MODE_64)
XMD.detail = True
AMD = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
AMD.detail = True

# 25 GraphwarModuleContainer dyn-Any vtables (verified independently via add_module + size)
MODULE_VTABLES = {
    "GraphwarBanList": 0x958498,
    "GraphwarClientConnectionHandler": 0x958478,
    "GraphwarColorManager": 0x9583B8,
    "GraphwarComputerPlayerManager": 0x958578,
    "GraphwarEffectManager": 0x9583D8,
    "GraphwarEntityEffectManager": 0x958538,
    "GraphwarFunctionManager": 0x958558,
    "GraphwarGameRecorder": 0x958518,
    "GraphwarGameStateManager": 0x958638,
    "GraphwarGraphicsManager": 0x958458,
    "GraphwarLifeManager": 0x9584D8,
    "GraphwarLocalPlayerManager": 0x958398,
    "GraphwarModeManager": 0x9584B8,
    "GraphwarNameManager": 0x958658,
    "GraphwarObstacleManager": 0x958698,
    "GraphwarPlanePosManager": 0x9585F8,
    "GraphwarPlayerManager": 0x9585B8,
    "GraphwarRankManager": 0x958598,
    "GraphwarServerConnectionHandler": 0x9583F8,
    "GraphwarSoldierManager": 0x958618,
    "GraphwarTargetManager": 0x958678,
    "GraphwarTeamManager": 0x958418,
    "GraphwarTickHandler": 0x958438,
    "GraphwarTurnManager": 0x9585D8,
    "FunctionHistoryRecorder": 0x9584F8,
}

RC60_ADD_MODULES = {
    "GraphwarComputerPlayerManager": (0x469E50, 0x525A30),
    "GraphwarEffectManager": (0x469630, 0x527650),
    "GraphwarEntityEffectManager": (0x469D10, 0x5272B0),
    "GraphwarLifeManager": (0x469B30, 0x526390),
    "GraphwarNameManager": (0x46A2B0, 0x525050),
    "GraphwarPlayerManager": (0x469F90, 0x525530),
    "GraphwarRankManager": (0x469EF0, 0x525530),
    "GraphwarSoldierManager": (0x46A170, 0x525530),
    "GraphwarTargetManager": (0x46A350, 0x527560),
    "GraphwarTickHandler": (0x469810, 0x525CB0),
}

_DMAP = (
    ("$LT$", "<"),
    ("$GT$", ">"),
    ("$C$", ","),
    ("$u20$", " "),
    ("$LP$", "("),
    ("$RP$", ")"),
    ("$RF$", "&"),
    ("$u7b$", "{"),
    ("$u7d$", "}"),
    ("$u2b$", "+"),
    ("$u3d$", "="),
    ("..", "::"),
)


def squash(s: str) -> str:
    return s.replace(" ", "")


def demangle_legacy(name: str) -> str:
    name = re.sub(r"\.llvm\.\d+$", "", name)
    if not name.startswith("_ZN"):
        return name
    body, parts = name[3:], []
    while body and body[0].isdigit():
        m = re.match(r"(\d+)", body)
        require(m is not None, f"malformed legacy symbol {name}")
        n = int(m[1])
        parts.append(body[m.end():m.end() + n])
        body = body[m.end() + n:]
    if parts and re.fullmatch(r"h[0-9a-f]{16}", parts[-1]):
        parts.pop()
    out = "::".join(re.sub(r"^_(?=\$)", "", x) for x in parts)
    for a, b in _DMAP:
        out = out.replace(a, b)
    return out


def decode_x86(code: bytes, base: int, stop_int3: bool = False):
    res = []
    for ins in XMD.disasm(code, base):
        if stop_int3 and ins.mnemonic == "int3":
            break
        res.append(ins)
    return res


def norm_trace(code: bytes, base: int, stop_int3: bool = False):
    ins_l = decode_x86(code, base, stop_int3)
    lo, hi = base, base + sum(i.size for i in ins_l)
    out = []
    for ins in ins_l:
        m = ins.mnemonic
        if m in ("call", "jmp"):
            op = ins.operands[0] if ins.operands else None
            if m == "jmp" and op is not None and op.type == X86_OP_IMM and lo <= (op.imm & (2**64 - 1)) < hi:
                continue
            if m == "jmp" and op is not None and op.type != X86_OP_IMM and not (
                op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP
            ):
                continue
            out.append("C")
            continue
        if m in ("push", "pop", "ret", "nop", "int3", "ud2", "endbr64") or m.startswith("j"):
            continue
        memd = imm = None
        for op in ins.operands:
            if op.type == X86_OP_MEM:
                memd = "S" if op.mem.base in (X86_REG_RSP, X86_REG_RBP, X86_REG_RIP) else op.mem.disp
            elif op.type == X86_OP_IMM:
                imm = op.imm
        if memd == "S":
            continue
        if m == "test" or (m == "cmp" and imm is None and memd is None):
            out.append("T")
            continue
        if memd is None and imm is None:
            continue
        if m in ("add", "sub") and imm is not None and memd is None and ins.reg_name(ins.operands[0].reg) == "rsp":
            continue
        lock = "L" if (ins.prefix and ins.prefix[0] == 0xF0) else ""
        if memd is not None:
            k = "RMW" + m + lock if (m in ("dec", "inc", "sub", "add") or "dec" in m) else "M"
            out.append((k, memd, imm if m in ("dec", "inc", "sub", "add", "cmp") else None))
        else:
            out.append(("I", imm))
    return out


def cfg_feats(code: bytes, base: int, entry: int | None = None):
    ins = {i.address: i for i in XMD.disasm(code, base)}
    seen, stack = set(), [entry or base]
    while stack:
        a = stack.pop()
        while a in ins and a not in seen:
            seen.add(a)
            i = ins[a]
            if i.mnemonic in ("ret", "ud2"):
                break
            if CS_GRP_JUMP in i.groups:
                if i.operands and i.operands[0].type == X86_OP_IMM:
                    stack.append(i.operands[0].imm)
                if i.mnemonic == "jmp":
                    break
            a += i.size
    skel, consts = [], collections.Counter()
    for a in sorted(seen):
        i = ins[a]
        m = i.mnemonic
        if m in ("push", "pop", "nop", "int3", "endbr64", "ret") or (
            m in ("sub", "add") and i.op_str.startswith("rsp,")
        ):
            continue
        if CS_GRP_CALL in i.groups:
            m = "call"
        skel.append(("lock " if i.bytes[0] == 0xF0 else "") + m)
        for o in i.operands:
            if o.type == X86_OP_IMM and not (CS_GRP_JUMP in i.groups or CS_GRP_CALL in i.groups):
                consts[("i", o.imm & 0xFFFFFFFFFFFFFFFF if o.imm < 0 else o.imm)] += 1
            elif o.type == X86_OP_MEM and (i.reg_name(o.mem.base) if o.mem.base else None) not in ("rsp", "rbp", "rip"):
                consts[("d", o.mem.disp)] += 1
    return skel, consts


def parse_lsda_callsites(elf: Elf, fde_start: int, lsda_va: int):
    d = elf.read(lsda_va, 4096)
    require(d and d[0] == 0xFF, f"unexpected LPStart enc in LSDA {lsda_va:#x}")

    def r_leb(b: bytes, i: int):
        v = sh = 0
        while True:
            x = b[i]
            i += 1
            v |= (x & 0x7F) << sh
            sh += 7
            if not (x & 0x80):
                return v, i

    efmt = {2: ("<H", 2), 3: ("<I", 4), 4: ("<Q", 8), 10: ("<h", 2), 11: ("<i", 4), 12: ("<q", 8)}
    i = 2 if d[1] == 0xFF else r_leb(d, 2)[1]
    cs_enc = d[i]
    cs_len, i = r_leb(d, i + 1)
    end, entries = i + cs_len, []
    while i < end:
        if (cs_enc & 0x0F) == 1:
            cs_s, i = r_leb(d, i)
            cs_l, i = r_leb(d, i)
            cs_p, i = r_leb(d, i)
        else:
            st, sz = efmt[cs_enc & 0x0F]
            cs_s = struct.unpack_from(st, d, i)[0]
            cs_l = struct.unpack_from(st, d, i + sz)[0]
            cs_p = struct.unpack_from(st, d, i + 2 * sz)[0]
            i += 3 * sz
        act, i = r_leb(d, i)
        entries.append((fde_start + cs_s, fde_start + cs_s + cs_l, (fde_start + cs_p) if cs_p else None, act))
    return entries


class LinuxBin:
    def __init__(self):
        require(sha256_file(LINUX_SO) == LINUX_SHA256, "Linux libgraphwarrust.so sha256 mismatch")
        self.ctx = addr_probe.Ctx(str(LINUX_SO))
        self.elf = Elf(str(LINUX_SO))
        self.rel = self.ctx.rel
        self.calls, self.rip, self.imm = self.ctx.index(cache=None)
        self.fdes = {lo: (hi, lsda) for lo, hi, lsda in parse_eh_frame_with_lsda(self.elf)}
        self.hdr_starts = set(parse_eh_frame_hdr(self.elf))
        require(len(self.fdes) == EH_FDE_COUNT, f"expected {EH_FDE_COUNT} FDEs, got {len(self.fdes)}")
        require(set(self.fdes) == self.hdr_starts, ".eh_frame / .eh_frame_hdr parity mismatch")

        # Positive controls on EVERY scanning channel before any negative claim (AGENTS.md §4)
        require(self.rel.get(POS_CTRL_GOT_SLOT) == POS_CTRL_GOT_TARGET, "GOT positive control failed")
        require(POS_CTRL_GOT_SITE in self.rip.get(POS_CTRL_GOT_SLOT, ()), "RIP-ref positive control failed")
        require(len(self.calls.get(POS_CTRL_DIRECT_FN, ())) >= 5, "direct-call positive control failed")
        require(len(self.rip.get(POS_CTRL_LEA_TARGET, ())) >= 1, "LEA positive control failed")

        self.rel_by_target: dict[int, list[int]] = collections.defaultdict(list)
        for slot, tgt in self.rel.items():
            self.rel_by_target[tgt].append(slot)

        self.lsdas = {
            lo: parse_lsda_callsites(self.elf, lo, lsda)
            for lo, (_hi, lsda) in self.fdes.items()
            if lsda is not None
        }
        with GHIDRA_PKL.open("rb") as fh:
            self.ghidra_starts: set[int] = set(pickle.load(fh))
        require(len(self.ghidra_starts) == FROZEN_GHIDRA_COUNT, "frozen Ghidra 13,263 count mismatch")

        self.fn_locs: dict[int, set[str]] = collections.defaultdict(set)
        for slot, sites in self.rip.items():
            loc = self.loc_info(slot)
            if loc is not None:
                for s in sites:
                    o = self.ctx.owner(s)
                    if o is not None:
                        self.fn_locs[o].add(f"{loc[0]}:{loc[1]}:{loc[2]}")

    def loc_info(self, slot: int):
        p = self.rel.get(slot)
        hdr = self.ctx.read(slot + 8, 16)
        if not p or not hdr or len(hdr) < 16:
            return None
        ln, line, col = struct.unpack("<QII", hdr)
        if not (3 < ln < 300 and 1 <= line < 100000 and 1 <= col < 4096):
            return None
        raw = self.ctx.read(p, ln)
        if not raw or len(raw) != ln or not raw.endswith(b".rs"):
            return None
        try:
            s = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return (s, line, col) if all(0x20 <= ord(ch) < 0x7F for ch in s) else None

    def fde_info(self, va: int):
        require(va in self.fdes, f"{va:#x} is not an .eh_frame FDE start")
        hi, lsda = self.fdes[va]
        code = self.ctx.read(va, hi - va)
        insns = list(XMD.disasm(code, va))
        dec_bytes = sum(i.size for i in insns)
        gaps = (hi - va) - dec_bytes
        sha = hashlib.sha256(code).hexdigest()[:16]
        lpads = sorted({lp for _s, _e, lp, _a in self.lsdas.get(va, []) if lp is not None})
        return {
            "lo": va,
            "hi": hi,
            "size": hi - va,
            "sha16": sha,
            "code": code,
            "insns": insns,
            "gaps": gaps,
            "lsda_va": lsda,
            "lpads": lpads,
        }

    def u64(self, va: int) -> int:
        return struct.unpack("<Q", self.ctx.read(va, 8))[0]

    def word(self, va: int) -> int:
        return self.rel.get(va, self.u64(va))

    def ins(self, va: int):
        return self.fde_info(va)["insns"]

    def lines(self, va: int) -> list[str]:
        out = []
        for i in self.ins(va):
            t = f"{i.mnemonic} {i.op_str}".strip()
            m = re.search(r"\[rip ([+-]) (0x[0-9a-f]+)\]", t)
            if m:
                tgt = i.address + i.size + (int(m[2], 16) if m[1] == "+" else -int(m[2], 16))
                t = t.replace(m[0], f"[@{tgt:#x}]")
            out.append(t)
        return out

    def has_lines(self, va: int, pats: list[str]) -> None:
        have = set(self.lines(va))
        for p in pats:
            require(p in have, f"{va:#x} missing expected instruction {p!r}")

    def reachable(self, fn_va: int, seeds: list[int]) -> set[int]:
        ins = {i.address: i for i in self.ins(fn_va)}
        seen, stack = set(), list(seeds)
        while stack:
            a = stack.pop()
            while a in ins and a not in seen:
                seen.add(a)
                i = ins[a]
                if i.mnemonic in ("ret", "ud2"):
                    break
                if CS_GRP_JUMP in i.groups:
                    if i.operands and i.operands[0].type == X86_OP_IMM:
                        stack.append(i.operands[0].imm)
                    if i.mnemonic == "jmp":
                        break
                a += i.size
        return seen

    def is_pure_lpad_site(self, fn_va: int, site: int) -> bool:
        lpads = [lp for _s, _e, lp, _a in self.lsdas.get(fn_va, []) if lp is not None]
        ent = self.reachable(fn_va, [fn_va])
        lp = self.reachable(fn_va, lpads)
        return (site in lp) and (site not in ent)

    def refs(self, target: int) -> dict:
        lo, hi = self.fdes[target][0], self.fdes[target][0]
        lo = target
        hi = self.fdes[target][0]
        calls = sorted(x for x in self.calls.get(target, ()) if not (lo <= x < hi))
        jmps = sorted(x for x in self.imm.get(target, ()) if not (lo <= x < hi))
        rips = sorted(x for x in self.rip.get(target, ()) if not (lo <= x < hi))
        slots = {s: sorted(self.rip.get(s, ())) for s in sorted(self.rel_by_target.get(target, ()))}
        all_sites = calls + jmps + rips + [x for v in slots.values() for x in v]
        owners = sorted({self.ctx.owner(x) for x in all_sites if self.ctx.owner(x) is not None})
        return {"calls": calls, "jmps": jmps, "rips": rips, "slots": slots, "owners": owners}


class MacBin:
    def __init__(self):
        slices = ms.fat_slices((REF / "macos" / ms.DYLIB).read_bytes())
        extra = (
            b"drop_slow",
            b"drop_glue",
            b"GraphwarTurnData",
            b"GraphwarGameRecorder",
            b"GraphwarTargetManager",
            b"GraphwarPlane",
            b"PolishNotationConverter",
            b"GraphwarAudioControl",
            b"ArcInner",
            b"InitState",
            b"ObstacleDrawer",
            b"FunctionDrawer",
        )
        self.m64 = ms.Mach("x86_64", slices["x86_64"], extra_crates=extra)
        self.marm = ms.Mach("arm64", slices["arm64"], extra_crates=extra)
        self.a2n64: dict[int, list[str]] = collections.defaultdict(list)
        for n, ads in self.m64.names.items():
            for a in ads:
                self.a2n64[a].append(n)

    def x64_addrs(self, sym: str) -> list[int]:
        return sorted(self.m64.names.get(sym, ()))

    def arm64_addrs(self, sym: str) -> list[int]:
        return sorted(self.marm.names.get(sym, ()))

    def x64_code(self, va: int) -> bytes:
        return bytes(self.m64.span(va))

    def x64_callees(self, va: int) -> list[int]:
        code = self.x64_code(va)
        ins_l = decode_x86(code, va, True)
        lo, hi = va, va + sum(i.size for i in ins_l)
        out = []
        for ins in ins_l:
            if ins.mnemonic in ("call", "jmp") and ins.operands and ins.operands[0].type == X86_OP_IMM:
                t = ins.operands[0].imm & (2**64 - 1)
                if not (lo <= t < hi):
                    out.append(t)
        return out


class AndroidBin:
    def __init__(self):
        data = ANDROID_SO.read_bytes()
        require(hashlib.sha256(data).hexdigest() == ANDROID_SHA256, "Android libgraphwarrust.so sha256 mismatch")
        self.data = data
        phoff, = struct.unpack_from("<Q", data, 0x20)
        phnum, = struct.unpack_from("<H", data, 0x38)
        self.loads = []
        self.exec_ranges = []
        for i in range(phnum):
            t, fl, off, va, _, fsz, _, _ = struct.unpack_from("<IIQQQQQQ", data, phoff + 56 * i)
            if t == 1:
                self.loads.append((va, off, fsz))
                if fl & 1:
                    self.exec_ranges.append((va, va + fsz))
        out = subprocess.run(
            ["nm", "-S", "-C", "--defined-only", str(ANDROID_SO)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.sym: dict[int, list[str]] = collections.defaultdict(list)
        self.size: dict[int, int] = {}
        self.byname: dict[str, list[int]] = collections.defaultdict(list)
        for line in out.splitlines():
            p = line.split(" ", 3)
            if len(p) == 4 and re.fullmatch(r"[0-9a-f]{16}", p[0]) and re.fullmatch(r"[0-9a-f]{16}", p[1]):
                a = int(p[0], 16)
                if not p[3].startswith("$"):
                    self.sym[a].append(p[3])
                    self.size[a] = int(p[1], 16)
                    self.byname[squash(p[3])].append(a)

    def read(self, va: int, n: int) -> bytes:
        for v, o, sz in self.loads:
            if v <= va < v + sz:
                return self.data[o + va - v:o + va - v + n]
        raise VerifyError(f"Android va {va:#x} outside PT_LOAD")

    def callees(self, a: int) -> list[int]:
        n = self.size.get(a, 0)
        require(n > 0, f"Android symbol {a:#x} missing size")
        out = []
        for ins in AMD.disasm(self.read(a, n), a):
            if ins.mnemonic in ("bl", "b") and ins.operands and ins.operands[0].type == A64.ARM64_OP_IMM:
                t = ins.operands[0].imm
                if not (a <= t < a + n):
                    out.append(t)
        return out

    def disasm_str(self, a: int) -> list[str]:
        n = self.size[a]
        return [f"{i.mnemonic} {i.op_str}" for i in AMD.disasm(self.read(a, n), a)]


class WinBin:
    def __init__(self):
        self.pe = win_names.PE(str(WIN_DLL))
        t = self.pe.sec(".text")
        self.tsec = t
        self.tbase = t["vaddr"]
        self.tdata = self.pe.data[t["rawptr"]:t["rawptr"] + t["rawsize"]]
        self.names: dict[int, list[str]] = collections.defaultdict(list)
        for n, val, sec, _, _ in self.pe.symbols():
            if sec == t["idx"]:
                self.names[t["vaddr"] + val].append(demangle_legacy(n))
        self.pd = self.pe.pdata_funcs()
        self.starts = [b for b, _ in self.pd]

    def feats(self, rva: int):
        b, e = self.pd[bisect.bisect_right(self.starts, rva) - 1]
        require(b == rva, f"Windows {rva:#x} is not a .pdata function start")
        return cfg_feats(self.pe.read(self.pe.image_base + b, e - b), self.pe.image_base + b)

    def callers(self, target_rva: int):
        res = []
        for m in re.finditer(rb"[\xe8\xe9]", self.tdata):
            i = m.start()
            if i + 5 <= len(self.tdata):
                t = self.tbase + i + 5 + struct.unpack_from("<i", self.tdata, i + 1)[0]
                if t == target_rva:
                    site = self.tbase + i
                    idx = bisect.bisect_right(self.starts, site) - 1
                    fn_b = self.starts[idx]
                    res.append((site, fn_b, self.names.get(fn_b, [])))
        return res


def load_cross_table_refs():
    mid_by_parent: dict[int, list[int]] = collections.defaultdict(list)
    with MID_TSV.open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            mid_by_parent[int(r["parent_fde_lo"], 16)].append(int(r["addr"], 16))

    edge_by_parent: dict[int, list[int]] = collections.defaultdict(list)
    with EDGE_TSV.open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            pf = r["parent_fde"]
            if ".." in pf:
                edge_by_parent[int(pf.split("..")[0], 16)].append(int(r["addr"], 16))

    c5_rows: dict[int, dict[str, str]] = {}
    with C5_TSV.open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            c5_rows[int(r["fde_start"], 16)] = r

    return mid_by_parent, edge_by_parent, c5_rows


def verify_off_denominator_gate(L: LinuxBin, va: int) -> None:
    """Reject any address that is NOT an off-denominator .eh_frame/.eh_frame_hdr FDE start."""
    require(va in L.fdes, f"{va:#x} is not in .eh_frame FDE table")
    require(va in L.hdr_starts, f"{va:#x} is not in .eh_frame_hdr table")
    require(va not in L.ghidra_starts, f"{va:#x} is ALREADY inside frozen 13,263 Ghidra denominator")


def verify_target_manager_rc60_uniqueness(L: LinuxBin, candidate_va: int) -> None:
    """Verify `candidate_va` is uniquely `Rc<RefCell<GraphwarTargetManager>>::drop_slow` (NOT any of the 9 peer RcBox=0x60 modules)."""
    info = L.fde_info(candidate_va)
    require(info["gaps"] == 0, f"{candidate_va:#x} decode gaps != 0")
    L.has_lines(
        candidate_va,
        [
            "mov esi, 0x60",
            "mov edx, 8",
            "mov esi, 0x48",
            "call qword ptr [@0x9bab38]",
            "lea rax, [rsi*4 + 0x13]",
            "call 0x484d10",
            "call 0x520e70",
            "call 0x521280",
        ],
    )
    r = L.refs(candidate_va)
    require(sorted(r["slots"]) == [0x9BAE58], f"{candidate_va:#x} expected sole GOT slot 0x9bae58, got {list(r['slots'])}")
    # Confirm 0x46a350 (add_module<GraphwarTargetManager>) loads vt 0x958678 and calls 0x9bae58
    require(0x46A350 in r["owners"], f"{candidate_va:#x} missing add_module<GraphwarTargetManager> caller 0x46a350")
    # Confirm all 9 other RcBox=0x60 modules call distinct Rc::drop_slow targets
    for mname, (add_va, expected_drop_slow) in RC60_ADD_MODULES.items():
        got_targets = {
            L.rel[i.address + i.size + i.operands[0].mem.disp]
            for i in L.ins(add_va)
            if i.mnemonic == "call"
            and i.operands
            and i.operands[0].type == X86_OP_MEM
            and i.operands[0].mem.base == X86_REG_RIP
            and (i.address + i.size + i.operands[0].mem.disp) in L.rel
        }
        require(expected_drop_slow in got_targets, f"add_module<{mname}> {add_va:#x} missing {expected_drop_slow:#x}")
        if mname != "GraphwarTargetManager":
            require(candidate_va not in got_targets, f"{candidate_va:#x} ICF-collides with {mname}")


def verify_arcinner_turndata_layout(L: LinuxBin, candidate_va: int, require_arcinner_offset: bool = True) -> None:
    """Verify `candidate_va` drops `ArcInner<Mutex<GraphwarTurnData>>` (offset +0x18/+0x40, NOT bare +0x00/+0x28)."""
    if require_arcinner_offset:
        L.has_lines(
            candidate_va,
            [
                "mov rsi, qword ptr [rdi + 0x18]",
                "mov rdi, qword ptr [rbx + 0x20]",
                "shl rsi, 2",
                "mov edx, 4",
                "mov r14, qword ptr [rbx + 0x48]",
                "mov r15, qword ptr [rbx + 0x58]",
                "mov r12, qword ptr [rax + 0x40]",
                "add r12, -0x280",
                "lea rax, [rax + rax*4]",
                "mov rsi, qword ptr [r12 + rax*8 - 0x20]",
            ],
        )
    else:
        # Bare GraphwarTurnData would access Vec<u32> cap at [rdi] (+0x00) and RawTable mask at [rbx + 0x30]
        L.has_lines(candidate_va, ["mov rsi, qword ptr [rdi]", "mov r14, qword ptr [rbx + 0x30]"])


def audit_all(L: LinuxBin, M: MacBin, A: AndroidBin, W: WinBin) -> list[dict[str, str]]:
    mid_by_parent, edge_by_parent, c5_rows = load_cross_table_refs()

    # Verify all 6 targets satisfy off-denominator gate and exact child splits
    for va in TARGET_FDES:
        verify_off_denominator_gate(L, va)
        require(va in c5_rows, f"{va:#x} missing from c5_missing_fde_preaudit.tsv")

    # Shared helper verification
    require(L.rel.get(0x9BA5A0) == 0x528070, "GOT 0x9ba5a0 -> 0x528070 (__rust_dealloc)")
    require(L.rel.get(0x9BAB38) == 0x5248A0, "GOT 0x9bab38 -> 0x5248a0 (Rc<RefCell<EventQueue>>::drop_slow)")
    L.has_lines(0x520E70, ["cmp rdi, -1", "dec qword ptr [rdi + 8]", "mov esi, 0x48", "mov edx, 8"])
    L.has_lines(0x521300, ["cmp rdi, -1", "dec qword ptr [rdi + 8]", "mov esi, 0x50", "mov edx, 8"])
    L.has_lines(0x521280, ["cmp rdi, -1", "dec qword ptr [rdi + 8]", "mov esi, 0x60", "mov edx, 8"])
    L.has_lines(0x484D10, ["lea rax, [rsi*4 + 0x13]", "mov edx, 0x10"])
    L.has_lines(0x525030, ["cmp rdi, -1", "dec qword ptr [rdi + 8]", "mov esi, 0x18", "mov edx, 8"])
    L.has_lines(0x524850, ["add rsi, rsi", "mov edx, 2", "mov esi, 0x28", "mov edx, 8"])

    rows: list[dict[str, str]] = []

    # ------------------------------------------------------------------ 1. 0x4dad50: GraphwarPlane
    va = 0x4DAD50
    inf = L.fde_info(va)
    require(inf["hi"] == 0x4DAE5A and inf["size"] == 0x10A and inf["gaps"] == 0, "0x4dad50 bounds/gaps")
    require(len(inf["insns"]) == 70 and inf["lsda_va"] == 0xAF028 and len(inf["lpads"]) == 3, "0x4dad50 lsda")
    L.has_lines(
        va,
        [
            "mov rax, qword ptr [rdi + 0x68]",
            "call qword ptr [@0x9ba750]",
            "mov rsi, qword ptr [rbx + 0x88]",
            "shl rax, 4",
            "lea rax, [rax + rax*2]",
            "add rsi, 0x41",
            "add rdi, -0x30",
            "call 0x4db1d0",
            "mov rsi, qword ptr [rbx + 0x50]",
            "mov rdi, qword ptr [rbx + 0x58]",
            "mov edx, 4",
            "call 0x4db030",
        ],
    )
    require(L.rel.get(0x9BA750) == 0x525030, "0x4dad50 GOT 0x9ba750 -> 0x525030")
    r = L.refs(va)
    require(r["calls"] == [0x4129CB, 0x414FAC, 0x4B79C7] and not r["jmps"] and not r["rips"] and not r["slots"],
            f"0x4dad50 unexpected refs {r}")
    require(r["owners"] == [0x412510, 0x414BA0, 0x4B7380], f"0x4dad50 owners {r['owners']}")
    for fn, site in ((0x412510, 0x4129CB), (0x414BA0, 0x414FAC), (0x4B7380, 0x4B79C7)):
        require(L.is_pure_lpad_site(fn, site), f"0x4dad50 site {site:#x} in {fn:#x} not pure lpad")
    require(any("src/obstacle_drawer.rs:37:97" in x for x in L.fn_locs[0x4B7380]), "0x4b7380 missing obstacle_drawer loc")
    require(L.refs(0x412510)["owners"] == [0x4BC860] and L.refs(0x414BA0)["owners"] == [0x4BC860],
            "0x412510/0x414ba0 registration owner mismatch")
    require(any("src/graphwar_plane.rs:" in x for x in L.fn_locs[0x4BC860]), "0x4bc860 missing graphwar_plane.rs loc")
    # Cross-platform
    m_sym = "core::ptr::drop_glue::<graphwarrust::graphwar_plane::GraphwarPlane>"
    m64_ads, marm_ads = M.x64_addrs(m_sym), M.arm64_addrs(m_sym)
    require(m64_ads == [0x40920, 0x133D80] and marm_ads == [0xE2C8C, 0x11171C], "0x4dad50 macOS addrs")
    lt = norm_trace(inf["code"], va)
    require(norm_trace(M.x64_code(0x40920), 0x40920, True) == lt, "0x4dad50 macOS exact trace mismatch")
    require(cfg_feats(inf["code"], va, va)[1] == cfg_feats(M.x64_code(0x40920), 0x40920, 0x40920)[1], "0x4dad50 macOS consts")
    m_cals = {n for t in M.x64_callees(0x40920) for n in M.a2n64.get(t, ())}
    require(
        "<alloc::rc::Rc<core::cell::Cell<godot_core::obj::base_init::InitState>>>::drop_slow" in m_cals
        and "core::ptr::drop_glue::<graphwarrust::obstacle_drawer::ObstacleDrawer>" in m_cals
        and "core::ptr::drop_glue::<graphwarrust::function_drawer::FunctionDrawer>" in m_cals,
        "0x4dad50 macOS callees",
    )
    a_sym = "core::ptr::drop_in_place<graphwarrust::graphwar_plane::GraphwarPlane>"
    a_ads = sorted(A.byname.get(squash(a_sym), ()))
    require(a_ads == [0x394F60, 0x3AF200, 0x4D7810] and all(len(A.sym[x]) == 1 for x in a_ads), "0x4dad50 Android")
    require(W.names.get(0x46E00) == [a_sym], "0x4dad50 Windows symbol")
    require(W.feats(0x46E00)[1] == cfg_feats(inf["code"], va, va)[1], "0x4dad50 Windows consts")
    w_calls = W.callers(0x46E00)
    require(len(w_calls) == 3, f"0x4dad50 Windows caller count {len(w_calls)}")
    # Child splits & cross-table
    require(mid_by_parent[va] == [0x4DADC3] and not edge_by_parent[va], "0x4dad50 child splits")
    require(0x4DADC3 in L.ghidra_starts and c5_rows[va]["category"] == "other_game_connected", "0x4dad50 cross-table")
    rows.append({
        "fde_start": f"{va:#x}",
        "fde_end": f"{inf['hi']:#x}",
        "fde_size": f"{inf['size']:#x}",
        "fde_sha256_16": inf["sha16"],
        "insn_count": str(len(inf["insns"])),
        "decode_gaps": str(inf["gaps"]),
        "lsda_va": f"{inf['lsda_va']:#x}",
        "lsda_lpad_count": str(len(inf["lpads"])),
        "in_eh_frame": "true",
        "in_eh_frame_hdr": "true",
        "in_ghidra_13263": "false",
        "child_split_addrs": "0x4dadc3",
        "child_split_source": "unknown_c_mid.tsv",
        "verdict": "resolved",
        "proposed_cls": "na:other",
        "proposed_sub": "drop-glue",
        "specificity": "unique",
        "evidence_grade": "观测",
        "concrete_symbol": a_sym,
        "linux_callers_and_slots": "3 direct unwind calls (0x4129cb in 0x412510 callbacks::create; 0x414fac in 0x414ba0 callbacks::recreate [both lea'd in 0x4bc860 src/graphwar_plane.rs]; 0x4b79c7 in 0x4b7380 GraphwarPlane::init [src/obstacle_drawer.rs:37]); 0 reloc slots",
        "cross_platform_witnesses": "macOS x86_64=0x40920/0x133d80 (trace=1.000 exact, const_eq=True) arm64=0xe2c8c/0x11171c; Android=0x394f60/0x3af200/0x4d7810 (1 alias); Windows=0x46e00/0xe48b0/0x15f0d0/0x1dc570 (const_eq=True, 1 alias, 3 callers: GdCellInner::new/create/recreate)",
        "cross_table_status": "reconciled:backfill-unknown_c_mid(parent_id)+c5_note(drop_in_place<GraphwarPlane>)",
        "src_missing_behavior": "none",
        "evidence_detail": "Compiler drop glue for GraphwarPlane (no custom Drop). Drops Base<Control> InitState Rc (+0x68 -> GOT 0x9ba750 -> 0x525030, RcBox 0x18), FunctionDrawer RawTable<(u32,FunctionData)> (+0x80, 48B buckets align 16, unwind 0x4db030), ObstacleDrawer (+0x00 -> 0x4db1d0), and partial_updates Vec<PixelRect> (+0x50/+0x58, 16B align 4). All 3 call sites are pure LSDA unwind pads; matches src/graphwar_plane.rs.",
    })

    # ------------------------------------------------------------------ 2. 0x502600: PolishNotationConverter
    va = 0x502600
    inf = L.fde_info(va)
    require(inf["hi"] == 0x50263E and inf["size"] == 0x3E and inf["gaps"] == 0, "0x502600 bounds/gaps")
    require(len(inf["insns"]) == 19 and inf["lsda_va"] is None and len(inf["lpads"]) == 0, "0x502600 lsda")
    L.has_lines(
        va,
        [
            "mov rsi, qword ptr [rdi]",
            "mov rdi, qword ptr [rbx + 8]",
            "shl rsi, 4",
            "mov edx, 8",
            "call qword ptr [@0x9ba5a0]",
            "mov rsi, qword ptr [rbx + 0x18]",
            "mov rdi, qword ptr [rbx + 0x20]",
            "jmp qword ptr [@0x9ba5a0]",
        ],
    )
    r = L.refs(va)
    require(r["calls"] == [0x4EDFAC] and not r["jmps"] and not r["rips"] and not r["slots"],
            f"0x502600 unexpected refs {r}")
    require(r["owners"] == [0x4ED670] and L.is_pure_lpad_site(0x4ED670, 0x4EDFAC), "0x502600 caller/lpad")
    require(any("src/math_function.rs:75:10" in x for x in L.fn_locs[0x4ED670]), "0x4ed670 missing math_function loc")
    # Confirm try-region 0x4edd15..0x4edd24 -> lpad 0x4edfa1 calls recursive 0x4f5450 (src/polish_notation_converter.rs)
    cs_502 = [(s, e) for s, e, lp, _ in L.lsdas[0x4ED670] if lp == 0x4EDFA1]
    require(cs_502 == [(0x4EDD15, 0x4EDD24)], f"0x4ed670 try-region {cs_502}")
    require(any("src/polish_notation_converter.rs:" in x for x in L.fn_locs[0x4F5450]), "0x4f5450 missing polish_notation loc")
    require(0x4F56B3 in L.calls.get(0x4F5450, ()) and 0x4F5721 in L.calls.get(0x4F5450, ()), "0x4f5450 recursive self-calls")
    # Cross-platform
    m_sym = "core::ptr::drop_glue::<graphwarrust::polish_notation_converter::PolishNotationConverter>"
    require(M.x64_addrs(m_sym) == [0x8B4A0] and M.arm64_addrs(m_sym) == [0xB4AE8], "0x502600 macOS addrs")
    require(norm_trace(M.x64_code(0x8B4A0), 0x8B4A0, True) == norm_trace(inf["code"], va), "0x502600 macOS exact trace")
    require(cfg_feats(inf["code"], va, va)[1] == cfg_feats(M.x64_code(0x8B4A0), 0x8B4A0, 0x8B4A0)[1], "0x502600 macOS consts")
    a_sym = "core::ptr::drop_in_place<graphwarrust::polish_notation_converter::PolishNotationConverter>"
    require(sorted(A.byname.get(squash(a_sym), ())) == [0x4592A0] and len(A.sym[0x4592A0]) == 1, "0x502600 Android")
    require(W.names.get(0x657C0) == [a_sym], "0x502600 Windows symbol")
    require(W.feats(0x657C0)[1] == cfg_feats(inf["code"], va, va)[1], "0x502600 Windows consts")
    w_calls = W.callers(0x657C0)
    require(len(w_calls) == 2 and any("MathFunction::new" in n for _, _, ns in w_calls for n in ns), "0x502600 Win callers")
    # Child splits & cross-table
    require(mid_by_parent[va] == [0x50260F] and not edge_by_parent[va], "0x502600 child splits")
    require(0x50260F in L.ghidra_starts and c5_rows[va]["category"] == "dealloc_drop_glue", "0x502600 cross-table")
    rows.append({
        "fde_start": f"{va:#x}",
        "fde_end": f"{inf['hi']:#x}",
        "fde_size": f"{inf['size']:#x}",
        "fde_sha256_16": inf["sha16"],
        "insn_count": str(len(inf["insns"])),
        "decode_gaps": str(inf["gaps"]),
        "lsda_va": "none",
        "lsda_lpad_count": "0",
        "in_eh_frame": "true",
        "in_eh_frame_hdr": "true",
        "in_ghidra_13263": "false",
        "child_split_addrs": "0x50260f",
        "child_split_source": "unknown_c_mid.tsv",
        "verdict": "resolved",
        "proposed_cls": "na:other",
        "proposed_sub": "drop-glue",
        "specificity": "unique",
        "evidence_grade": "观测",
        "concrete_symbol": a_sym,
        "linux_callers_and_slots": "1 direct unwind call (0x4edfac in 0x4ed670 MathFunction::new [src/math_function.rs:75], lpad 0x4edfa1 for try 0x4edd15..0x4edd24 calling 0x4f5450 reorder_recursive [src/polish_notation_converter.rs]); 0 reloc slots",
        "cross_platform_witnesses": "macOS x86_64=0x8b4a0 (trace=1.000 exact, const_eq=True) arm64=0xb4ae8; Android=0x4592a0 (1 alias); Windows=0x657c0 (const_eq=True, 1 alias, 2 callers: MathFunction::new & to_polish_notation)",
        "cross_table_status": "reconciled:backfill-unknown_c_mid(parent_id)+c5_note(drop_in_place<PolishNotationConverter>)",
        "src_missing_behavior": "none",
        "evidence_detail": "Compiler drop glue for PolishNotationConverter (no custom Drop). Deallocates two Vec<FunctionToken> (16B elem, align 8) at +0x00/+0x08 (input) and +0x18/+0x20 (output) via __rust_dealloc (0x528070). Sole caller is MathFunction::new unwind path during inlined to_polish_notation; matches src/polish_notation_converter.rs.",
    })

    # ------------------------------------------------------------------ 3. 0x520860: GraphwarAudioControl::new::{closure#1}
    va = 0x520860
    inf = L.fde_info(va)
    require(inf["hi"] == 0x520AE1 and inf["size"] == 0x281 and inf["gaps"] == 0, "0x520860 bounds/gaps")
    require(len(inf["insns"]) == 162 and inf["lsda_va"] == 0xB3DA8 and len(inf["lpads"]) == 7, "0x520860 lsda")
    L.has_lines(
        va,
        [
            "mov rax, qword ptr [rdi + 8]",
            "call qword ptr [@0x9ba880]",
            "mov rdi, qword ptr [rbx + 0x18]",
            "mov rdi, qword ptr [rbx + 0x28]",
            "mov rdi, qword ptr [rbx + 0x38]",
            "mov rdi, qword ptr [rbx + 0x48]",
            "mov rdi, qword ptr [rbx + 0x58]",
            "call 0x405d20",
            "call qword ptr [@0x9ba8b8]",
            "call qword ptr [@0x9ba6a8]",
            "mov rax, qword ptr [rbx + 0x10]",
            "jmp qword ptr [@0x9bba10]",
            "call 0x41d2e0",
        ],
    )
    require(L.rel.get(0x9BA880) == 0x526D80 and L.rel.get(0x9BBA10) == 0x524850, "0x520860 GOT targets")
    require(L.rel.get(0x9BA8B8) == 0x88D750 and L.rel.get(0x9BA6A8) == 0x8CF3E0, "0x520860 gdext RefCounted GOT")
    r = L.refs(va)
    require(r["calls"] == [0x523B92] and not r["jmps"] and not r["rips"] and not r["slots"],
            f"0x520860 unexpected refs {r}")
    require(r["owners"] == [0x5238C0] and L.is_pure_lpad_site(0x5238C0, 0x523B92), "0x520860 caller/lpad")
    require(any("src/graphwar_audio_control.rs:255:90" in x for x in L.fn_locs[0x5238C0]), "0x5238c0 loc")
    require(L.refs(0x5238C0)["owners"] == [0x4BF550], "0x5238c0 sole caller 0x4bf550")
    require(any("src/graphwar_audio_control.rs:" in x for x in L.fn_locs[0x4BF550]), "0x4bf550 loc")
    # Cross-platform
    m_sym = "core::ptr::drop_glue::<<graphwarrust::graphwar_audio_control::GraphwarAudioControl>::new::{closure#1}>"
    require(M.x64_addrs(m_sym) == [0x794E0] and M.arm64_addrs(m_sym) == [0x2D4A8], "0x520860 macOS addrs")
    require(norm_trace(M.x64_code(0x794E0), 0x794E0, True) == norm_trace(inf["code"], va), "0x520860 macOS exact trace")
    require(cfg_feats(inf["code"], va, va)[1] == cfg_feats(M.x64_code(0x794E0), 0x794E0, 0x794E0)[1], "0x520860 macOS consts")
    a_sym = "core::ptr::drop_in_place<graphwarrust::graphwar_audio_control::GraphwarAudioControl::new::{{closure}}>"
    require(sorted(A.byname.get(squash(a_sym), ())) == [0x416970] and len(A.sym[0x416970]) == 1, "0x520860 Android")
    require(W.names.get(0x13CE70) == [a_sym], "0x520860 Windows symbol")
    require(W.feats(0x13CE70)[1] == cfg_feats(inf["code"], va, va)[1], "0x520860 Windows consts")
    w_calls = W.callers(0x13CE70)
    require(len(w_calls) == 1 and any("new_cyclic_in" in n for n in w_calls[0][2]), "0x520860 Win caller")
    # Child splits & cross-table
    require(mid_by_parent[va] == [0x5208FC] and not edge_by_parent[va], "0x520860 child splits")
    require(0x5208FC in L.ghidra_starts and c5_rows[va]["category"] == "other_game_connected", "0x520860 cross-table")
    rows.append({
        "fde_start": f"{va:#x}",
        "fde_end": f"{inf['hi']:#x}",
        "fde_size": f"{inf['size']:#x}",
        "fde_sha256_16": inf["sha16"],
        "insn_count": str(len(inf["insns"])),
        "decode_gaps": str(inf["gaps"]),
        "lsda_va": f"{inf['lsda_va']:#x}",
        "lsda_lpad_count": str(len(inf["lpads"])),
        "in_eh_frame": "true",
        "in_eh_frame_hdr": "true",
        "in_ghidra_13263": "false",
        "child_split_addrs": "0x5208fc",
        "child_split_source": "unknown_c_mid.tsv",
        "verdict": "resolved",
        "proposed_cls": "na:other",
        "proposed_sub": "drop-glue",
        "specificity": "unique",
        "evidence_grade": "观测",
        "concrete_symbol": "core::ptr::drop_in_place<<graphwarrust::graphwar_audio_control::GraphwarAudioControl>::new::{closure#1}>",
        "linux_callers_and_slots": "1 direct unwind call (0x523b92 in 0x5238c0 Rc::new_cyclic_in [src/graphwar_audio_control.rs:255:90], called by 0x4bf550 GraphwarAudioControl::new); 0 reloc slots",
        "cross_platform_witnesses": "macOS x86_64=0x794e0 (trace=1.000 exact, const_eq=True) arm64=0x2d4a8; Android=0x416970 (1 alias); Windows=0x13ce70 (const_eq=True, 1 alias, 1 caller: Rc::new_cyclic_in 0x1405b0)",
        "cross_table_status": "reconciled:backfill-unknown_c_mid(parent_id)+c5_note(drop_in_place<GraphwarAudioControl::new::{closure#1}>)",
        "src_missing_behavior": "none",
        "evidence_detail": "Compiler drop glue for the Rc::new_cyclic closure capture struct in GraphwarAudioControl::new (NOT the closure body, which is inlined into 0x5238c0). Drops loader Rc (+0x08 -> GOT 0x9ba880 -> 0x526d80, RcBox 0x2b8), five Gd<AudioStreamMp3> RefCounted handles (+0x18..+0x60 stride 0x10; check_rtti 0x405d20, unreference 0x88d750, ensure_main_thread 0x8cf3e0, unwind 0x41d2e0), and humm_pcm Rc<Vec<i16>> (+0x10 -> GOT 0x9bba10 -> 0x524850). Pure unwind pad; matches src/graphwar_audio_control.rs.",
    })

    # ------------------------------------------------------------------ 4. 0x5210b0: ArcInner<Mutex<GraphwarTurnData>>
    va = 0x5210B0
    inf = L.fde_info(va)
    require(inf["hi"] == 0x5211D6 and inf["size"] == 0x126 and inf["gaps"] == 0, "0x5210b0 bounds/gaps")
    require(len(inf["insns"]) == 85 and inf["lsda_va"] is None and len(inf["lpads"]) == 0, "0x5210b0 lsda")
    verify_arcinner_turndata_layout(L, va, require_arcinner_offset=True)
    r = L.refs(va)
    require(r["calls"] == [0x51F9F5, 0x5244C4] and not r["jmps"] and not r["rips"] and not r["slots"],
            f"0x5210b0 unexpected refs {r}")
    require(r["owners"] == [0x51EB90, 0x5242F0], f"0x5210b0 owners {r['owners']}")
    require(L.is_pure_lpad_site(0x51EB90, 0x51F9F5) and L.is_pure_lpad_site(0x5242F0, 0x5244C4), "0x5210b0 lpads")
    require(any("src/graphwar_function_evolutionator.rs:71:62" in x for x in L.fn_locs[0x51EB90]), "0x51eb90 loc")
    require(L.refs(0x5242F0)["owners"] == [0x463790], "0x5242f0 sole caller 0x463790")
    require(any("src/graphwar_turn_manager.rs:" in x for x in L.fn_locs[0x463790]), "0x463790 loc")
    # Confirm BOTH callers stage a 0x78-byte ArcInner<Mutex<GraphwarTurnData>> before alloc(0x78, 8)
    L.has_lines(0x51EB90, ["mov esi, 0x78"])
    L.has_lines(0x5242F0, ["mov edi, 0x78", "mov esi, 0x78"])
    # Confirm Arc<Mutex<GraphwarTurnData>>::drop_slow (0x43d530) has identical +0x18/+0x40 offsets & ArcInner=0x78
    L.has_lines(0x43D530, ["mov rsi, qword ptr [rbx + 0x18]", "mov r14, qword ptr [rbx + 0x48]", "mov esi, 0x78"])
    # Cross-platform
    m_sym = "core::ptr::drop_glue::<alloc::sync::ArcInner<std::sync::poison::mutex::Mutex<graphwarrust::graphwar_turn_manager::GraphwarTurnData>>>"
    require(M.x64_addrs(m_sym) == [0x78CF0] and M.arm64_addrs(m_sym) == [0x2CBF0], "0x5210b0 macOS addrs")
    a_sym = "core::ptr::drop_in_place<alloc::sync::ArcInner<std::sync::poison::mutex::Mutex<graphwarrust::graphwar_turn_manager::GraphwarTurnData>>>"
    require(sorted(A.byname.get(squash(a_sym), ())) == [0x417268] and len(A.sym[0x417268]) == 1, "0x5210b0 Android")
    require(W.names.get(0x13D6B0) == [a_sym], "0x5210b0 Windows symbol")
    require(W.feats(0x13D6B0)[1] == cfg_feats(inf["code"], va, va)[1], "0x5210b0 Windows consts")
    w_calls = W.callers(0x13D6B0)
    require(len(w_calls) == 2, f"0x5210b0 Win caller count {len(w_calls)}")
    # Child splits & cross-table
    require(not mid_by_parent[va] and edge_by_parent[va] == [0x521120, 0x52116A], "0x5210b0 child splits")
    require(0x521120 in L.ghidra_starts and 0x52116A in L.ghidra_starts, "0x5210b0 child in ghidra 13263")
    require(c5_rows[va]["category"] == "dealloc_drop_glue", "0x5210b0 c5 category")
    rows.append({
        "fde_start": f"{va:#x}",
        "fde_end": f"{inf['hi']:#x}",
        "fde_size": f"{inf['size']:#x}",
        "fde_sha256_16": inf["sha16"],
        "insn_count": str(len(inf["insns"])),
        "decode_gaps": str(inf["gaps"]),
        "lsda_va": "none",
        "lsda_lpad_count": "0",
        "in_eh_frame": "true",
        "in_eh_frame_hdr": "true",
        "in_ghidra_13263": "false",
        "child_split_addrs": "0x521120,0x52116a",
        "child_split_source": "unknown_c_edge.tsv",
        "verdict": "resolved",
        "proposed_cls": "na:other",
        "proposed_sub": "drop-glue",
        "specificity": "unique",
        "evidence_grade": "观测",
        "concrete_symbol": a_sym,
        "linux_callers_and_slots": "2 direct unwind calls (0x51f9f5 in 0x51eb90 GraphwarFunctionEvolutionator::new [src/graphwar_function_evolutionator.rs:71]; 0x5244c4 in 0x5242f0 Rc<RefCell<GraphwarTurnManager>>::new_cyclic_in <- 0x463790 GraphwarTurnManager::new [src/graphwar_turn_manager.rs]); 0 reloc slots",
        "cross_platform_witnesses": "Windows=0x13d6b0 (const_eq=True, skel=1.000, 1 alias, exact 2 callers: GraphwarFunctionEvolutionator::new & Rc::new_cyclic_in); Android=0x417268 (1 alias); macOS x86_64=0x78cf0 arm64=0x2cbf0 (pthread_mutex_t ABI shifts inner TurnData offset)",
        "cross_table_status": "reconciled:fix-c5_note(was-GraphwarFunctionEvolutionator-drop-glue)+upgrade-unknown_c_edge(parent_id)+tighten-g4_06verif(#231-ArcInner<Mutex<GraphwarTurnData>>)",
        "src_missing_behavior": "none",
        "evidence_detail": "Compiler drop glue for stack-staged 0x78B ArcInner<Mutex<GraphwarTurnData>> before Box::new heap alloc (0x78B, align 8). Offset +0x18 (16B ArcInner + 8B futex Mutex) holds order: Vec<u32> (stride 4, align 4); +0x40 holds players: RawTable<(u32, TurnHolder)> (stride 40B, inner soldiers: Vec<u32>, align 16), identical to Arc<Mutex<GraphwarTurnData>>::drop_slow (0x43d530). Both call sites are pure LSDA unwind pads; matches src/graphwar_turn_manager.rs & src/graphwar_function_evolutionator.rs.",
    })

    # ------------------------------------------------------------------ 5. 0x5273f0: Rc<RefCell<GraphwarGameRecorder>>::drop_slow
    va = 0x5273F0
    inf = L.fde_info(va)
    require(inf["hi"] == 0x52755C and inf["size"] == 0x16C and inf["gaps"] == 0, "0x5273f0 bounds/gaps")
    require(len(inf["insns"]) == 106 and inf["lsda_va"] == 0xB4790 and len(inf["lpads"]) == 4, "0x5273f0 lsda")
    L.has_lines(
        va,
        [
            "mov rbx, qword ptr [rdi]",
            "mov rdi, qword ptr [rbx + 0x30]",
            "mov esi, 0x50",
            "mov edx, 8",
            "call qword ptr [@0x9bab38]",
            "mov esi, 0x48",
            "lea r12, [rdi + 0x50]",
            "call 0x3c9950",
            "call 0x520e70",
            "call 0x521ca0",
            "call 0x521300",
        ],
    )
    # Unique RcBox=0x50 module among all 25 GraphwarModuleContainer modules
    rc50_mods = [m for m, vt in MODULE_VTABLES.items() if L.u64(vt + 8) + 16 == 0x50]
    require(rc50_mods == ["GraphwarGameRecorder"], f"expected unique RcBox=0x50 module, got {rc50_mods}")
    r = L.refs(va)
    require(not r["calls"] and not r["jmps"] and not r["rips"] and sorted(r["slots"]) == [0x9BA950],
            f"0x5273f0 unexpected refs {r}")
    require(len(r["slots"][0x9BA950]) == 9 and r["owners"] == [0x3A5760, 0x3B0830, 0x3D4FA0, 0x3D5260, 0x469C70],
            f"0x5273f0 slot refs/owners {r}")
    require(0x469C8E in L.rip.get(0x958518, ()), "0x469c70 must load GraphwarGameRecorder vtable 0x958518")
    # Cross-platform
    m_sym = "<alloc::rc::Rc<core::cell::RefCell<graphwarrust::graphwar_game_recorder::GraphwarGameRecorder>>>::drop_slow"
    require(M.x64_addrs(m_sym) == [0x842D0] and M.arm64_addrs(m_sym) == [0x351C8], "0x5273f0 macOS addrs")
    require(0x76570 in M.x64_callees(0x842D0), "macOS 0x842d0 must call RefCell<GraphwarGameRecorder> drop_glue 0x76570")
    require(0x41C228 in A.callees(0x3D7E3C) and len(A.sym[0x41C228]) == 1, "0x5273f0 Android 0x41c228")
    require(any("#0x50" in s for s in A.disasm_str(0x41C228)), "Android 0x41c228 RcBox 0x50")
    require(W.names.get(0x1416C0) == ["alloc::rc::Rc<T,A>::drop_slow"], "0x5273f0 Windows symbol")
    require(W.feats(0x1416C0)[1] == cfg_feats(inf["code"], va, va)[1], "0x5273f0 Windows consts")
    w_calls = W.callers(0x1416C0)
    require(len(w_calls) == 9 and any("GraphwarGameRecorder::new" in n for _, _, ns in w_calls for n in ns),
            f"0x5273f0 Win callers {len(w_calls)}")
    # Child splits & cross-table
    require(mid_by_parent[va] == [0x52740A, 0x527428] and not edge_by_parent[va], "0x5273f0 child splits")
    require(0x52740A in L.ghidra_starts and 0x527428 in L.ghidra_starts, "0x5273f0 children in ghidra 13263")
    require(c5_rows[va]["category"] == "other_game_connected" and c5_rows[va]["reloc_slots"] == "0x9ba950", "0x5273f0 c5")
    rows.append({
        "fde_start": f"{va:#x}",
        "fde_end": f"{inf['hi']:#x}",
        "fde_size": f"{inf['size']:#x}",
        "fde_sha256_16": inf["sha16"],
        "insn_count": str(len(inf["insns"])),
        "decode_gaps": str(inf["gaps"]),
        "lsda_va": f"{inf['lsda_va']:#x}",
        "lsda_lpad_count": str(len(inf["lpads"])),
        "in_eh_frame": "true",
        "in_eh_frame_hdr": "true",
        "in_ghidra_13263": "false",
        "child_split_addrs": "0x52740a,0x527428",
        "child_split_source": "unknown_c_mid.tsv",
        "verdict": "resolved",
        "proposed_cls": "na:std-mono",
        "proposed_sub": "spec-rc",
        "specificity": "unique",
        "evidence_grade": "观测",
        "concrete_symbol": m_sym,
        "linux_callers_and_slots": "GOT 0x9ba950 (9 calls across 5 owners: 0x3a5760 RootNode::process x2, 0x3b0830 process_button_pressed x2, 0x3d4fa0 subscribe_to_events::{closure} x2, 0x3d5260 GameRecorder::new x1, 0x469c70 add_module<GameRecorder> [vt 0x958518] x2); 0 direct calls",
        "cross_platform_witnesses": "macOS x86_64=0x842d0 (-> 0x76570 RefCell<GameRecorder>, RcBox 0x50) arm64=0x351c8; Android=0x41c228 (1 alias, RcBox 0x50, called by 0x3d7e3c GameRecorder::new); Windows=0x1416c0 (const_eq=True, skel=1.000, 1 alias, exact 9 callers)",
        "cross_table_status": "reconciled:confirm-audit194_g2+backfill-unknown_c_mid(parent_id)+c5_note(Rc<RefCell<GraphwarGameRecorder>>::drop_slow)",
        "src_missing_behavior": "none",
        "evidence_detail": "std alloc::rc::Rc::drop_slow monomorphization with inlined RefCell<GraphwarGameRecorder> drop. Unique RcBox=0x50 (16B+64B) across all 25 modules (vt 0x958518). Drops self_weak (+0x30, 0x50B), event_queue (+0x38 -> GOT 0x9bab38 -> 0x5248a0), module_container weak (+0x40, 0x48B, unwind 0x520e70), events Vec<EventInfo> (+0x18..+0x28, stride 0x50, elem drop 0x3c9950, unwind 0x521ca0), and RcBox (0x50B, unwind 0x521300); matches src/graphwar_game_recorder.rs.",
    })

    # ------------------------------------------------------------------ 6. 0x527560: Rc<RefCell<GraphwarTargetManager>>::drop_slow
    va = 0x527560
    inf = L.fde_info(va)
    require(inf["hi"] == 0x527648 and inf["size"] == 0xE8 and inf["gaps"] == 0, "0x527560 bounds/gaps")
    require(len(inf["insns"]) == 65 and inf["lsda_va"] == 0xB47B8 and len(inf["lpads"]) == 1, "0x527560 lsda")
    verify_target_manager_rc60_uniqueness(L, va)
    r = L.refs(va)
    require(not r["calls"] and not r["jmps"] and not r["rips"], f"0x527560 unexpected direct refs {r}")
    require(len(r["slots"][0x9BAE58]) == 43 and len(r["owners"]) == 17, f"0x527560 count {len(r['slots'][0x9BAE58])}/{len(r['owners'])}")
    require(0x465910 in r["owners"] and 0x3D11D0 in r["owners"] and 0x3D3330 in r["owners"], "0x527560 key callers")
    require(0x46A36E in L.rip.get(0x958678, ()), "0x46a350 must load GraphwarTargetManager vtable 0x958678")
    require(0x465983 in L.rip.get(0x957E88, ()) and 0x4659D4 in L.rip.get(0x957EB0, ()), "0x465910 WeakCaller vtables")
    # Cross-platform
    m_sym = "<alloc::rc::Rc<core::cell::RefCell<graphwarrust::graphwar_target_manager::GraphwarTargetManager>>>::drop_slow"
    require(M.x64_addrs(m_sym) == [0x84840] and M.arm64_addrs(m_sym) == [0x356B8], "0x527560 macOS addrs")
    require(0x767A0 in M.x64_callees(0x84840), "macOS 0x84840 must call RefCell<GraphwarTargetManager> drop_glue 0x767a0")
    require(0x41B6E8 in A.callees(0x3DAE34) and len(A.sym[0x41B6E8]) == 1, "0x527560 Android 0x41b6e8")
    require(any("#0x60" in s for s in A.disasm_str(0x41B6E8)), "Android 0x41b6e8 RcBox 0x60")
    require(W.names.get(0x1447E0) == ["alloc::rc::Rc<T,A>::drop_slow"], "0x527560 Windows symbol")
    require(W.feats(0x1447E0)[1] == cfg_feats(inf["code"], va, va)[1], "0x527560 Windows consts")
    w_calls = W.callers(0x1447E0)
    require(len(w_calls) == 43, f"0x527560 Win caller count {len(w_calls)}")
    # Child splits & cross-table
    require(mid_by_parent[va] == [0x5275A2] and not edge_by_parent[va], "0x527560 child splits")
    require(0x5275A2 in L.ghidra_starts, "0x5275a2 in ghidra 13263")
    require(c5_rows[va]["category"] == "other_game_connected" and c5_rows[va]["reloc_slots"] == "0x9bae58", "0x527560 c5")
    rows.append({
        "fde_start": f"{va:#x}",
        "fde_end": f"{inf['hi']:#x}",
        "fde_size": f"{inf['size']:#x}",
        "fde_sha256_16": inf["sha16"],
        "insn_count": str(len(inf["insns"])),
        "decode_gaps": str(inf["gaps"]),
        "lsda_va": f"{inf['lsda_va']:#x}",
        "lsda_lpad_count": str(len(inf["lpads"])),
        "in_eh_frame": "true",
        "in_eh_frame_hdr": "true",
        "in_ghidra_13263": "false",
        "child_split_addrs": "0x5275a2",
        "child_split_source": "unknown_c_mid.tsv",
        "verdict": "resolved",
        "proposed_cls": "na:std-mono",
        "proposed_sub": "spec-rc",
        "specificity": "unique",
        "evidence_grade": "观测",
        "concrete_symbol": m_sym,
        "linux_callers_and_slots": "GOT 0x9bae58 (43 calls across 17 owners, incl. 0x465910 TargetManager::new, 0x46a350 add_module<TargetManager> [vt 0x958678], 0x3d11d0/0x3d3330 WeakCaller [vt 0x957eb0/0x957e88], GameStateManager/LevelGenerator/LevelManager); 0 direct calls",
        "cross_platform_witnesses": "macOS x86_64=0x84840 (-> 0x767a0 RefCell<TargetManager>, RcBox 0x60) arm64=0x356b8; Android=0x41b6e8 (1 alias, RcBox 0x60, called by 0x3dae34 TargetManager::new); Windows=0x1447e0 (const_eq=True, skel=1.000, 1 alias, exact 43 callers)",
        "cross_table_status": "reconciled:backfill-unknown_c_mid(parent_id)+c5_note(Rc<RefCell<GraphwarTargetManager>>::drop_slow)",
        "src_missing_behavior": "none",
        "evidence_detail": "std alloc::rc::Rc::drop_slow monomorphization with inlined RefCell<GraphwarTargetManager> drop. RcBox=0x60 (16B+80B, vt 0x958678); ICF-excluded against all 9 peer RcBox=0x60 modules (each calls a distinct drop_slow in add_module). Drops self_weak (+0x18, 0x60B), event_queue (+0x20 -> GOT 0x9bab38 -> 0x5248a0), module_container weak (+0x28, 0x48B, unwind 0x520e70), targets HashSet<u32> (+0x30/+0x38, RawTable<4B>, unwind 0x484d10), and RcBox (0x60B, unwind 0x521280); matches src/graphwar_target_manager.rs.",
    })

    return rows


def format_tsv(rows: list[dict[str, str]]) -> str:
    out = ["\t".join(HEADER)]
    for r in rows:
        out.append("\t".join(r[k].replace("\t", " ").replace("\n", " ") for k in HEADER))
    return "\n".join(out) + "\n"


def check_tsv_text(expected: str, actual: str) -> None:
    if actual == expected:
        return
    diff = "\n".join(
        difflib.unified_diff(
            expected.splitlines(),
            actual.splitlines(),
            fromfile="expected",
            tofile=str(TSV_PATH),
            lineterm="",
        )
    )
    raise VerifyError(f"TSV mismatch:\n{diff}")


def run_negative_tests(L: LinuxBin, expected_tsv: str) -> None:
    """Adversarial negative tests proving gates fail loudly even under `python -O`."""

    def must_fail(fn, label: str):
        try:
            fn()
        except VerifyError:
            return
        raise VerifyError(f"NEGATIVE TEST FAILED (did not reject): {label}")

    # 1. Frozen Ghidra 13,263 start MUST be rejected by off-denominator gate
    must_fail(lambda: verify_off_denominator_gate(L, NEG_CTRL_GHIDRA_FDE),
              "in-denominator Ghidra FDE 0x4ed670")

    # 2. Child dup:ghidra-split addresses MUST be rejected as FDE starts
    must_fail(lambda: verify_off_denominator_gate(L, 0x4DADC3), "mid-insn split 0x4dadc3")
    must_fail(lambda: verify_off_denominator_gate(L, 0x521120), "internal-branch split 0x521120")

    # 3. Same-RcBox (0x60) peer module drop_slow MUST be rejected as GraphwarTargetManager
    must_fail(lambda: verify_target_manager_rc60_uniqueness(L, 0x527650),
              "RcBox=0x60 peer 0x527650 (GraphwarEffectManager)")
    must_fail(lambda: verify_target_manager_rc60_uniqueness(L, 0x525530),
              "RcBox=0x60 3-way ICF peer 0x525530 (Player/Rank/Soldier)")

    # 4. Bare GraphwarTurnData (+0x00) claim for 0x5210b0 MUST be rejected
    must_fail(lambda: verify_arcinner_turndata_layout(L, 0x5210B0, require_arcinner_offset=False),
              "bare GraphwarTurnData (+0x00) layout on 0x5210b0")

    # 5. Tampered TSV cell (e.g. specificity flip) MUST be rejected
    tampered = expected_tsv.replace("\tunique\t", "\tclosed-icf\t", 1)
    require(tampered != expected_tsv, "negative test setup failed to mutate TSV")
    must_fail(lambda: check_tsv_text(expected_tsv, tampered), "tampered TSV specificity cell")


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify or write Task C1 off-denominator intersection ledger.")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="Verify binaries and write TSV fixture")
    mode.add_argument("--check", action="store_true", help="Verify binaries, TSV byte parity, and negative tests")
    mode.add_argument("--neg-only", action="store_true", help="Run adversarial negative tests only")
    args = ap.parse_args()

    L = LinuxBin()
    if args.neg_only:
        run_negative_tests(L, TSV_PATH.read_text(encoding="utf-8"))
        print("v2_task_c1_intersect: 7/7 negative tests PASSED (python -O safe)")
        return 0

    M = MacBin()
    A = AndroidBin()
    W = WinBin()
    rows = audit_all(L, M, A, W)
    require(len(rows) == 6, f"expected 6 rows, got {len(rows)}")
    tsv_text = format_tsv(rows)

    if args.write:
        TSV_PATH.write_text(tsv_text, encoding="utf-8")
        run_negative_tests(L, tsv_text)
        print(f"v2_task_c1_intersect: WROTE {TSV_PATH} (6/6 unique, 0 missing behavior, 7/7 negative tests PASSED)")
        return 0

    require(TSV_PATH.exists(), f"missing fixture {TSV_PATH}")
    actual = TSV_PATH.read_text(encoding="utf-8")
    check_tsv_text(tsv_text, actual)
    run_negative_tests(L, tsv_text)
    print(f"v2_task_c1_intersect: OK (6/6 unique off-denominator FDEs verified across 5 platforms + 7/7 negative tests PASSED, optimize={not __debug__})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
