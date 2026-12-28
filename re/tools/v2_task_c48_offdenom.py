#!/usr/bin/env python3
"""Standalone binary verifier & ledger generator for Campaign v2 Tasks C4-C8.

Audits all 177 frozen off-denominator `.text` FDEs in `(H - P)`:
  - C4 (32): `other_game_connected`
  - C5 (57): `weak_caller_vtable_shim`
  - C6 (40): `dealloc_drop_glue`
  - C7 (37): `tiny_vtable_stub_le_32B`
  - C8 (11): `serde_deserialize_helper` (10) + `std_io_mono` (1)

Hard invariants enforced directly from read-only binaries under `.reference/`:
  1. Off-denominator guarantee: all 177 addresses are exact `.text` FDE starts in
     `libgraphwarrust.so` (SHA-256 pinned) and are ABSENT from the frozen 13,263
     Ghidra start table (`funcstarts_ghidra_va.pkl`). Zero reads of `global_triage.tsv`
     and zero dependency on `.agent-work/`.
  2. Live Capstone disassembly from true `.eh_frame` starts; verifies direct calls/jmps,
     GOT/reloc-slot calls, vtable slots, RIP-relative `lea`/`mov` takers, `panic::Location`
     records, dealloc `(size, align)` layouts, and cross-platform symbols (macOS x86_64/arm64
     Mach-O Rust v0 symtabs, Android arm64 ELF `.symtab`, Windows x86_64 PE header).
  3. Strict evidence grades (`逐位`/`观测`/`推断`/`未知`) and strict concrete-type scope
     separation (`unique`/`closed-icf`/`partial`/`unknown`/`n/a`).
  4. Survives `python -O` (zero `assert` statements; verified by AST check); runs 7
     negative tests inside `--check`.

Usage:
  .reference/venv/bin/python re/tools/v2_task_c48_offdenom.py --write
  .reference/venv/bin/python -O re/tools/v2_task_c48_offdenom.py --check
"""

from __future__ import annotations

import argparse
import ast
import collections
import copy
import hashlib
import os
import pickle
import re
import struct
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
TSV_PATH = ROOT / "re" / "fixtures" / "v2_task_c48_offdenom.tsv"
sys.path.insert(0, str(HERE))
from loc_xrefs import Elf, _pe_decode, _uleb  # noqa: E402

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
EXPECTED_TOTAL_FDES = 13430
EXPECTED_TEXT_FDES = 13426
EXPECTED_GHIDRA_STARTS = 13263
EXPECTED_COUNTS = {"C4": 32, "C5": 57, "C6": 40, "C7": 37, "C8": 11}

POS_GOT_SLOT = 0x9BAC98
POS_GOT_TARGET = 0x3C2530
POS_LOC_FUNC = 0x4ED670
POS_LOC_EXPECTED = ("src/math_function.rs", 75, 10)

DEALLOC_FN = 0x528070
UNWIND_RESUME_FN = 0x94B340
# The caller frees the enclosing 40-byte ErrorImpl allocation.
SERDE_ERRCODE_DROP = 0x37D0F0

ALLOWED_SUBTASKS = frozenset({"C4", "C5", "C6", "C7", "C8"})
ALLOWED_SCOPES = frozenset({"unique", "closed-icf", "partial", "unknown", "n/a"})
ALLOWED_GRADES = frozenset({"逐位", "观测", "推断", "未知"})
ALLOWED_KINDS = frozenset({
    "drop-glue",
    "vtable-call-once-shim",
    "weak-caller-vtable-shim",
    "rc-drop-slow",
    "rawtable-drop",
    "std-or-third-party-trait",
    "std-io-mono",
})

HEADER = [
    "addr", "subtask", "preaudit_cat", "fde_end", "fde_size", "has_lsda",
    "kind", "identity_scope", "concrete_symbol", "in_refs", "out_sigs",
    "xplat_match", "is_new_game_helper", "src_gap", "evidence_grade", "evidence_detail",
]

GW = "graphwarrust::"
EV = f"{GW}graphwar_event::GraphwarEvent"
SE = "serde_json::error::Error"
FO = "core::ops::function::FnOnce"
DT = "core::ops::drop::Drop"
IC = "godot_core::gen::classes::control::re_export::IControl"
IN = "godot_core::gen::classes::node::re_export::INode"
FME = f"dyn for<'a> core::ops::function::FnMut<(&'a {EV},), Output = ()>"
FMG = f"dyn for<'a> core::ops::function::FnMut<(&'a mut {GW}graphwar_game_state_manager::GraphwarGameStateManager,), Output = ()>"
FMS = "dyn for<'a> core::ops::function::FnMut<(&'a str,), Output = ()>"
_S = "subscribe_to_events_event_handler::"
_DG = "drop_glue::<"

# Manager short-codes -> module::Type
MGR: Dict[str, str] = {
    "aud": "graphwar_audio_control::GraphwarAudioControl",
    "bak": "graphwar_backend::GraphwarBackend",
    "ban": "graphwar_ban_list::GraphwarBanList",
    "btn": "button_manager::ButtonManager",
    "cfg": "graphwar_player_config::GraphwarPlayerConfig",
    "cli": "graphwar_client_connection_handler::GraphwarClientConnectionHandler",
    "col": "graphwar_color_manager::GraphwarColorManager",
    "cpu": "graphwar_computer_player_manager::GraphwarComputerPlayerManager",
    "eef": "graphwar_entity_effect_manager::GraphwarEntityEffectManager",
    "eff": "graphwar_effect_manager::GraphwarEffectManager",
    "evq": "graphwar_event_queue::GraphwarEventQueue",
    "fbt": "function_button_manager::FunctionButtonManager",
    "fhr": "function_history_recorder::FunctionHistoryRecorder",
    "gfx": "graphwar_graphics_manager::GraphwarGraphicsManager",
    "gsm": "graphwar_game_state_manager::GraphwarGameStateManager",
    "lif": "graphwar_life_manager::GraphwarLifeManager",
    "lob": "graphwar_lobby_control::GraphwarLobbyControl",
    "loc": "graphwar_local_player_manager::GraphwarLocalPlayerManager",
    "log": "graphwar_logger::GraphwarLogger",
    "mod": "graphwar_mode_manager::GraphwarModeManager",
    "nam": "graphwar_name_manager::GraphwarNameManager",
    "obs": "graphwar_obstacle_manager::GraphwarObstacleManager",
    "pla": "graphwar_plane_pos_manager::GraphwarPlanePosManager",
    "plr": "graphwar_player_manager::GraphwarPlayerManager",
    "ply": "graphwar_play_screen_control::GraphwarPlayScreenControl",
    "psc": "graphwar_player_screen_control::GraphwarPlayerScreenControl",
    "rec": "graphwar_game_recorder::GraphwarGameRecorder",
    "rnk": "graphwar_rank_manager::GraphwarRankManager",
    "rot": "graphwar_root_node::GraphwarRootNode",
    "set": "graphwar_setup_control::GraphwarSetupControl",
    "sol": "graphwar_soldier_manager::GraphwarSoldierManager",
    "srv": "graphwar_server_connection_handler::GraphwarServerConnectionHandler",
    "tea": "graphwar_team_manager::GraphwarTeamManager",
    "tgt": "graphwar_target_manager::GraphwarTargetManager",
    "tik": "graphwar_tick_handler::GraphwarTickHandler",
    "trn": "graphwar_turn_manager::GraphwarTurnManager",
}


def _dip(t: str) -> str:
    return f"core::ptr::drop_in_place<{t}>"


def _rc_in(t: str) -> str:
    return f"alloc::rc::RcInner<core::cell::RefCell<{t}>>"


def _wdrop(t: str) -> str:
    return f"<alloc::rc::Weak<core::cell::RefCell<{t}>> as {DT}>::drop"


def _rawt(t: str) -> str:
    return f"<hashbrown::raw::RawTable<{t}> as {DT}>::drop"


def _shim(cls_path: str, fn_clos: str, arg: str = f"&{EV}") -> str:
    return f"<<{cls_path}>::{fn_clos} as {FO}<({arg},)>>::call_once::{{shim:vtable#0}}"


def _res(t: str, err: str = SE) -> str:
    return f"core::result::Result<{t}, {err}>"


def _row(
    addr: int, st: str, cat: str, info: Dict[str, object], kind: str, scope: str,
    sym: str, in_refs: str, out_sig: str, xm: str, detail: str, src_gap: str = "none",
) -> Dict[str, str]:
    return {
        "addr": f"0x{addr:x}", "subtask": st, "preaudit_cat": cat,
        "fde_end": f"0x{info['end']:x}", "fde_size": str(info["size"]),
        "has_lsda": "true" if info["lsda"] else "false",
        "kind": kind, "identity_scope": scope, "concrete_symbol": sym,
        "in_refs": in_refs, "out_sigs": out_sig, "xplat_match": xm,
        "is_new_game_helper": "false", "src_gap": src_gap,
        "evidence_grade": "观测", "evidence_detail": detail,
    }


class VerificationError(RuntimeError):
    """Raised when any binary, ledger, or negative-test check fails."""


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise VerificationError(msg)


def find_reference() -> Path:
    cands: List[Path] = []
    if os.environ.get("GW2_REFERENCE"):
        cands.append(Path(os.environ["GW2_REFERENCE"]))
    cands.append(ROOT / ".reference")
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--git-common-dir"],
            capture_output=True, text=True, check=False,
        ).stdout.strip()
        if out:
            cands.append((ROOT / out).resolve().parent / ".reference")
    except OSError:
        pass
    for cand in cands:
        if (cand / "game" / "libgraphwarrust.so").exists():
            return cand
    raise VerificationError("cannot locate .reference/game/libgraphwarrust.so (set GW2_REFERENCE)")


class LinuxBinary:
    """ELF64 wrapper over loc_xrefs.Elf with .eh_frame LSDA parser + Capstone scanner."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.elf = Elf(str(path))
        self.data = self.elf.data
        sha = hashlib.sha256(self.data).hexdigest()
        require(sha == LINUX_SO_SHA256, f"Linux SO sha256 mismatch: {sha} != {LINUX_SO_SHA256}")
        text = self.elf.sec(".text")
        self.text_va = text["addr"]
        self.text_end = self.text_va + text["size"]
        relro = self.elf.sec(".data.rel.ro")
        self.relro_va = relro["addr"]
        self.relro_end = self.relro_va + relro["size"]

        self.rel = self.elf.relative_relocs()
        self.rel_inv: Dict[int, List[int]] = collections.defaultdict(list)
        for slot, addend in self.rel.items():
            self.rel_inv[addend].append(slot)
        require(self.rel.get(POS_GOT_SLOT) == POS_GOT_TARGET, f"GOT control 0x{POS_GOT_SLOT:x} mismatch")

        eh = self.elf.sec(".eh_frame")
        self.fdes = self._parse_eh_frame(self.data[eh["offset"]:eh["offset"] + eh["size"]], eh["addr"])
        self.fdes.sort()
        self.fde_by_start = {s: (s, e, lsda) for s, e, lsda in self.fdes}
        text_fdes = [f for f in self.fdes if self.text_va <= f[0] < self.text_end]
        require(len(self.fdes) == EXPECTED_TOTAL_FDES, f"FDE count {len(self.fdes)} != {EXPECTED_TOTAL_FDES}")
        require(len(text_fdes) == EXPECTED_TEXT_FDES, f".text FDE count {len(text_fdes)} != {EXPECTED_TEXT_FDES}")

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True
        locs = self.extract_panic_locs(POS_LOC_FUNC)
        require(POS_LOC_EXPECTED in locs, f"panic::Location control missing in 0x{POS_LOC_FUNC:x}: {locs}")

    def read(self, va: int, n: int) -> Optional[bytes]:
        return self.elf.read(va, n)

    def u64(self, va: int) -> Optional[int]:
        return self.elf.u64(va)

    def u32(self, va: int) -> Optional[int]:
        return self.elf.u32(va)

    def _parse_eh_frame(self, data: bytes, base_va: int) -> List[Tuple[int, int, bool]]:
        p, cies, out, n = 0, {}, [], len(data)
        while p + 4 <= n:
            rec = p
            ln = struct.unpack_from("<I", data, p)[0]
            p += 4
            if ln == 0:
                break
            if ln == 0xFFFFFFFF:
                ln = struct.unpack_from("<Q", data, p)[0]
                p += 8
            end = p + ln
            if end > n:
                break
            cie_id = struct.unpack_from("<I", data, p)[0]
            p += 4
            if cie_id == 0:
                p += 1
                q = data.index(b"\0", p)
                aug = data[p:q].decode("latin1")
                p = q + 1
                if "eh" in aug:
                    p += 8
                _, p = _uleb(data, p)
                while data[p] & 0x80:
                    p += 1
                p += 1
                _, p = _uleb(data, p)
                r_enc, l_enc = 0x00, 0xFF
                if aug.startswith("z"):
                    _, p = _uleb(data, p)
                    for ch in aug[1:]:
                        if ch == "R":
                            r_enc = data[p]
                            p += 1
                        elif ch == "L":
                            l_enc = data[p]
                            p += 1
                        elif ch == "P":
                            penc = data[p]
                            p += 1
                            _, p = _pe_decode(data, p, penc, base_va + p, base_va)
                cies[rec] = (aug, r_enc, l_enc)
            else:
                aug, r_enc, l_enc = cies[(p - 4) - cie_id]
                pc_begin, p = _pe_decode(data, p, r_enc, base_va + p, base_va)
                pc_range, p = _pe_decode(data, p, r_enc & 0x0F, 0, base_va)
                has_lsda = False
                if aug.startswith("z"):
                    aug_len, p = _uleb(data, p)
                    if l_enc != 0xFF and aug_len > 0:
                        lsda, _ = _pe_decode(data, p, l_enc, base_va + p, base_va)
                        has_lsda = lsda != 0
                out.append((pc_begin, pc_begin + pc_range, has_lsda))
            p = end
        return out

    def read_panic_loc(self, va: int) -> Optional[Tuple[str, int, int]]:
        if va not in self.rel:
            return None
        b = self.read(va + 8, 16)
        if b is None or len(b) < 16:
            return None
        flen, line, col = struct.unpack("<QII", b)
        if not (1 <= flen <= 256 and 1 <= line <= 200000 and 1 <= col <= 5000):
            return None
        fb = self.read(self.rel[va], flen)
        if fb is None or len(fb) != flen:
            return None
        try:
            s = fb.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return (s, line, col) if ".rs" in s else None

    def extract_panic_locs(self, fstart: int) -> List[Tuple[str, int, int]]:
        s, e, _ = self.fde_by_start[fstart]
        code = self.read(s, e - s)
        require(code is not None, f"cannot read FDE 0x{fstart:x}")
        out: List[Tuple[str, int, int]] = []
        for ins in self.md.disasm(code, s):
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    loc = self.read_panic_loc(ins.address + ins.size + op.mem.disp)
                    if loc and loc not in out:
                        out.append(loc)
        return out

    def _is_vtable_hdr(self, base: int) -> Optional[Tuple[int, int]]:
        if not (self.relro_va <= base < self.relro_end):
            return None
        if base not in self.rel or (base + 8) in self.rel or (base + 16) in self.rel:
            return None
        if self.rel[base] not in self.fde_by_start:
            return None
        sz, al = self.u64(base + 8), self.u64(base + 16)
        if sz is None or al is None or al not in (1, 2, 4, 8, 16, 32, 64) or sz > 65536 or (sz % al) != 0:
            return None
        return sz, al

    def inspect_vtable_slots(self, target: int) -> List[Tuple[int, int, int, int, Optional[int]]]:
        out: List[Tuple[int, int, int, int, Optional[int]]] = []
        for slot in sorted(self.rel_inv.get(target, [])):
            if not (self.relro_va <= slot < self.relro_end):
                continue
            self_hdr = self._is_vtable_hdr(slot)
            for delta in (0, 24):
                if delta == 24 and self_hdr is not None:
                    continue
                base = slot - delta
                hdr = self_hdr if delta == 0 else self._is_vtable_hdr(base)
                if hdr is None:
                    continue
                if delta == 0 and (base + 24) not in self.rel:
                    continue
                sib = self.rel.get(base + 32) if delta == 24 else self.rel.get(base + 24)
                out.append((base, delta, hdr[0], hdr[1], sib))
        return out

    def scan_incoming(self, targets: Set[int]) -> Tuple[Dict[int, Set[int]], Dict[int, Set[int]]]:
        inc_call: Dict[int, Set[int]] = collections.defaultdict(set)
        inc_lea: Dict[int, Set[int]] = collections.defaultdict(set)
        for s, e, _ in self.fdes:
            if not (self.text_va <= s < self.text_end):
                continue
            code = self.read(s, e - s)
            if not code:
                continue
            for ins in self.md.disasm(code, s):
                ops = ins.operands
                if not ops:
                    continue
                m = ins.mnemonic
                if m in ("call", "jmp") or m.startswith("j"):
                    op = ops[0]
                    if op.type == X86_OP_IMM and op.imm in targets:
                        inc_call[op.imm].add(s)
                    elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                        tgt = self.rel.get(ins.address + ins.size + op.mem.disp)
                        if tgt in targets:
                            inc_call[tgt].add(s)
                elif m in ("lea", "mov"):
                    for op in ops:
                        if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                            ea = ins.address + ins.size + op.mem.disp
                            if ea in targets:
                                inc_lea[ea].add(s)
                            tgt = self.rel.get(ea)
                            if tgt in targets:
                                inc_lea[tgt].add(s)
        return inc_call, inc_lea

    def analyze_fde(self, fstart: int) -> Dict[str, object]:
        s, e, lsda = self.fde_by_start[fstart]
        code = self.read(s, e - s)
        require(code is not None, f"cannot read FDE 0x{fstart:x}")
        insns = list(self.md.disasm(code, s))
        dcalls, rcalls, fn_ptrs, locs, strings, imm_esi = [], [], [], [], [], []
        flags = {"inc_w": False, "dec_w": False, "ud2": False, "vcall": False, "simd": False}
        for ins in insns:
            m = ins.mnemonic
            if m == "ud2":
                flags["ud2"] = True
            elif m == "pmovmskb":
                flags["simd"] = True
            elif m == "inc" and "[rbx + 8]" in ins.op_str:
                flags["inc_w"] = True
            elif m == "dec" and "+ 8]" in ins.op_str:
                flags["dec_w"] = True
            elif m == "call" and ins.op_str == "rax":
                flags["vcall"] = True
            elif m == "mov" and ins.op_str.startswith("esi, "):
                try:
                    imm_esi.append(int(ins.op_str.split(", ")[1], 0))
                except ValueError:
                    pass
            if m in ("call", "jmp") and ins.operands:
                op = ins.operands[0]
                if op.type == X86_OP_IMM and not (s <= op.imm < e):
                    dcalls.append(op.imm)
                elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    tgt = self.rel.get(ins.address + ins.size + op.mem.disp)
                    if tgt is not None:
                        rcalls.append(tgt)
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    ea = ins.address + ins.size + op.mem.disp
                    loc = self.read_panic_loc(ea)
                    if loc:
                        locs.append(loc)
                    if m in ("lea", "mov"):
                        if ea in self.fde_by_start:
                            fn_ptrs.append(ea)
                        elif ea in self.rel and self.rel[ea] in self.fde_by_start:
                            fn_ptrs.append(self.rel[ea])
                        else:
                            b = self.read(ea, 24)
                            if b:
                                p = "".join(chr(c) for c in b if 32 <= c < 127)
                                if len(p) >= 4:
                                    strings.append(p)
        return {
            "start": s, "end": e, "size": e - s, "lsda": lsda, "insns": insns,
            "dcalls": dcalls, "rcalls": rcalls, "fn_ptrs": fn_ptrs,
            "locs": locs, "strings": strings, "imm_esi": imm_esi, **flags,
        }


def _demangle(syms: List[str], fmt: str) -> List[str]:
    if not syms:
        return []
    res = subprocess.run(
        ["c++filt", "--format", fmt], input="\n".join(syms) + "\n",
        text=True, stdout=subprocess.PIPE, check=True,
    ).stdout.splitlines()
    require(len(res) == len(syms), f"c++filt count mismatch: {len(res)} != {len(syms)}")
    return [re.sub(r"(?<=\w)\[[0-9a-f]{1,16}\](?=::)", "", s) for s in res]


class CrossPlatformIndex:
    """Read-only symbol index over macOS x86_64/arm64 Mach-O, Android ELF .symtab, and Windows PE."""

    def __init__(self, ref: Path) -> None:
        self.macos_x64 = self._load_macho(ref / "macos" / "libgraphwarrust-x86_64.dylib")
        self.macos_arm64 = self._load_macho(ref / "macos" / "libgraphwarrust-arm64.dylib")
        self.android = self._load_android(ref / "steam" / "android-2.0.60" / "libgraphwarrust.so")
        self._verify_win_pe(ref / "windows" / "graphwarrust-2.0.60.dll")

    def _load_macho(self, path: Path) -> Set[str]:
        require(path.exists(), f"missing Mach-O binary {path}")
        d = path.read_bytes()
        require(struct.unpack_from("<I", d, 0)[0] == 0xFEEDFACF, f"not 64-bit Mach-O: {path}")
        ncmds = struct.unpack_from("<I", d, 16)[0]
        pos, symtab = 32, None
        for _ in range(ncmds):
            cmd, sz = struct.unpack_from("<II", d, pos)
            if cmd == 2:
                symtab = struct.unpack_from("<4I", d, pos + 8)
                break
            pos += sz
        require(symtab is not None, f"missing LC_SYMTAB in {path}")
        off, cnt, stroff, strsz = symtab
        raw = [
            d[stroff + strx:d.index(b"\0", stroff + strx, stroff + strsz)].decode("ascii", "replace")[1:]
            for i in range(cnt)
            for strx, ntype, nsect, _, _ in [struct.unpack_from("<IBBHQ", d, off + i * 16)]
            if (ntype & 0xEE) == 0x0E and nsect == 1
            and d[stroff + strx:stroff + strx + 3] in (b"__R", b"__Z")
        ]
        return set(_demangle(raw, "rust"))

    def _load_android(self, path: Path) -> Set[str]:
        require(path.exists(), f"missing Android binary {path}")
        d = path.read_bytes()
        require(d[:4] == b"\x7fELF" and d[4] == 2, f"not ELF64: {path}")
        shoff = struct.unpack_from("<Q", d, 0x28)[0]
        shent, shnum, shstr = struct.unpack_from("<HHH", d, 0x3A)
        raw_secs = [struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * shent) for i in range(shnum)]
        st = d[raw_secs[shstr][4]:raw_secs[shstr][4] + raw_secs[shstr][5]]
        by = {st[r[0]:st.index(b"\0", r[0])].decode("latin1"): r for r in raw_secs}
        require(".symtab" in by and ".strtab" in by, f"Android binary missing .symtab: {path}")
        sym, strs = by[".symtab"], by[".strtab"]
        sb, tb = d[sym[4]:sym[4] + sym[5]], d[strs[4]:strs[4] + strs[5]]
        raw = [
            tb[st_name:tb.index(b"\0", st_name)].decode("utf-8", "replace")
            for off in range(0, len(sb), 24)
            for st_name, st_info, _, _, st_val, _ in [struct.unpack_from("<IBBHQQ", sb, off)]
            if st_val and (st_info & 0xF) == 2
        ]
        return {re.sub(r"::h[0-9a-f]{16}$", "", s) for s in _demangle(raw, "auto")}

    def _verify_win_pe(self, path: Path) -> None:
        require(path.exists(), f"missing Windows PE binary {path}")
        d = path.read_bytes()
        require(d[:2] == b"MZ", "invalid Windows MZ header")
        pe_off = struct.unpack_from("<I", d, 0x3C)[0]
        require(d[pe_off:pe_off + 4] == b"PE\x00\x00" and struct.unpack_from("<H", d, pe_off + 4)[0] == 0x8664, "invalid Win64 PE")

    def verify_key(self, key: str) -> str:
        hits = [
            tag for tag, tbl in (("macos_x64", self.macos_x64), ("macos_arm64", self.macos_arm64), ("android", self.android))
            if any(key in s for s in tbl)
        ]
        require(bool(hits), f"cross-platform symbol key not found on any platform: {key!r}")
        return "+".join(hits) + f":{key}"


# ---------------------------------------------------------------------------
# Compact specification tables for all 177 frozen off-denominator FDEs (C4-C8)
# ---------------------------------------------------------------------------

# C4 (32): (addr, kind, scope, sym, xkey, chk, src_gap, detail)
_VEC = "alloc::vec::Vec"
_BOX = "alloc::boxed::Box"
_STR = "alloc::string::String"
_ANY_SEND = f"{_BOX}<dyn core::any::Any + core::marker::Send>"
_U, _I, _D, _N = "unique", "closed-icf", "drop-glue", "none"
_GD, _FL = "godot_core::", "flate2::"
_SC = f"{GW}graphwar_shot_calculator::"
_II = "alloc::vec::into_iter::IntoIter"
_SA, _ER = "send_all_info_events", "handle_entity_removed_event"
_S0, _S1, _S2 = f"{_S}{{closure#0}}", f"{_S}{{closure#1}}", f"{_S}{{closure#2}}"
C4_SPECS: List[Tuple[int, str, str, str, str, Dict[str, object], str, str]] = [
    (0x3B7CA0, _D, _U, _dip(_rc_in(GW + MGR["log"])), "GraphwarLogger>>",
     {"callers": [0x3A22F0], "rcalls": [0x6DDF20, 0x6DA570, 0x6DA240, DEALLOC_FN]}, _N,
     "GraphwarRootNode::init; drops tiny_http::Server(0x6ddf20)+2 Arcs+Vec<String>"),
    (0x3B7DD0, _D, _U, _dip(_rc_in(GW + MGR["bak"])), "GraphwarBackend>>",
     {"callers": [0x3A22F0], "dcalls": [0x44F750, 0x3B76C0, 0x3B7550, 0x3B7920, 0x3B7AC0], "rcalls": [0x516370, 0x525BD0, 0x526870]},
     "src/graphwar_backend.rs:Drop omits client.disconnect()+server.stop()",
     "inlined GraphwarBackend::drop calls disconnect(0x516370)+stop(0x44f750) before dropping fields"),
    (0x3BB470, _D, _U, _dip(f"{_VEC}<{GW}graphwar_game_recorder::EventInfo>"), f"Vec<{GW}graphwar_game_recorder::EventInfo>",
     {"callers": [0x3A5760], "dcalls": [0x3C9950], "rcalls": [DEALLOC_FN]}, _N,
     "CGU copy 1 (GraphwarRootNode::process); Vec stride 0x50 elem drop 0x3c9950"),
    (0x3CD570, _D, _U, _dip(f"{_II}<{_BOX}<{FMG}>>"), f"IntoIter<{_BOX}<{FMG}>>",
     {"callers": [0x470840], "dcalls": [0x3C8590], "rcalls": [DEALLOC_FN]}, _N,
     "GameStateManager::handle_tick unwinding pending_tick_triggers IntoIter(stride 16)"),
    (0x3E6200, "vtable-call-once-shim", _U, _shim(GW + MGR["rec"], "subscribe_to_events::{closure#0}"),
     f"GraphwarGameRecorder>::subscribe_to_events::{{closure#0}} as {FO}",
     {"vt_base": 0x9532C0, "vt_delta": 24, "dcalls": [0x3D4FA0, 0x527EA0], "dealloc_sz": 0x50}, _N,
     "vtable 0x9532c0+0x18 FnOnce shim for GraphwarGameRecorder::subscribe_to_events::{closure#0}(0x3d4fa0)"),
    (0x3E62A0, _D, _U, _dip(_res(f"{GW}graphwar_game_recorder::EventInfo")),
     f"Result<{GW}graphwar_game_recorder::EventInfo, {SE}>",
     {"callers": [0x3D7950], "dcalls": [0x3E6830, 0x3E6430], "dealloc_sz": 0x28}, _N,
     "ReplayReader::load_game; EventInfo/GraphwarEvent niche tag 0x800000000000004a"),
    (0x3E64E0, _D, _U, _dip(SE), f"{_DG}{SE}>",
     {"callers": [0x3D5740], "vt_base": 0x954CA0, "vt_delta": 0, "dcalls": [0x3E6430], "dealloc_sz": 0x28}, _N,
     "GameRecorder::save_game + vtable 0x954ca0+0x0(size=8); frees Box<ErrorImpl>(0x28)"),
    (0x3E6910, _D, _U, _dip(f"{_FL}gz::read::GzDecoder<&[u8]>"), f"{_DG}{_FL}gz::read::GzDecoder<&[u8]>>",
     {"callers": [0x3D7950], "dcalls": [0x3E6600, 0x3E6370], "dealloc_sz": 0xAB08}, _N,
     "ReplayReader::load_game; drops GzHeader(0x3e6600)+buf+InflateState(0xab08)"),
    (0x3E6A30, _D, _U, _dip(f"{_VEC}<{EV}>"), f"{_DG}{_VEC}<{EV}>>",
     {"callers": [0x3E5A80], "dcalls": [0x3C9950], "rcalls": [DEALLOC_FN]}, _N,
     "ServerBrokerRequestConnectionClient::process; Vec stride 0x48 elem drop 0x3c9950"),
    (0x3E6B00, _D, _U, _dip(f"{_VEC}<{_GD}builtin::strings::gstring::GString>"),
     f"{_DG}{_VEC}<{_GD}builtin::strings::gstring::GString>>",
     {"callers": [0x3D76F0], "rcalls": [0x8CF4B0, DEALLOC_FN]}, _N,
     "ReplayReader::load_games; loops Godot string_destroy [0x9c18f0+0x11e0] over 8B GStrings"),
    (0x3E6C00, _D, _U, _dip(f"{_VEC}<{GW}graphwar_game_recorder::EventInfo>"), f"Vec<{GW}graphwar_game_recorder::EventInfo>",
     {"callers": [0x3D6D70, 0x3D7950], "dcalls": [0x3C9950], "rcalls": [DEALLOC_FN]}, _N,
     "CGU copy 2 (ReplayPlayer::new & ReplayReader::load_game); Vec stride 0x50"),
    (0x435A90, _D, _U, _dip(f"{_GD}meta::error::call_error::CallError"), f"{_DG}{_GD}meta::error::call_error::CallError>",
     {"min_callers": 80, "dcalls": [0x435BD0], "dealloc_sz": 0xC0}, _N,
     "90 gdext class-method FFI trampolines; drops InnerCallError(0x435bd0)+Box(0xc0,8)"),
    (0x435D40, _D, _U, _dip(f"{_VEC}<{_GD}builtin::variant::Variant>"), f"{_DG}{_VEC}<{_GD}builtin::variant::Variant>>",
     {"min_callers": 20, "rcalls": [DEALLOC_FN]}, _N,
     "25 gdext FFI trampolines; Vec stride 0x18 calling Variant::drop(0x8aa2c0)"),
    (0x43BA90, _D, _U, _dip(f"<{GW}{MGR['cli']}>::connect::{{closure#0}}"), "GraphwarClientConnectionHandler>::connect::{closure#0}>",
     {"callers": [0x438880, 0x439E80, 0x43B070], "rcalls": [0x43D450, 0x43D1C0]}, _N,
     "connect thread closure Arc<Mutex<Option<TcpStream>>>(0x43d450)+Arc<Mutex<ConnectionState>>(0x43d1c0)"),
    (0x45EC70, _D, _U, _dip(_rc_in(GW + MGR["evq"])), "GraphwarEventQueue>>",
     {"callers": [0x4500C0], "dcalls": [0x50BE00, 0x3C9950], "rcalls": [DEALLOC_FN]}, _N,
     "game_server_thread; drops VecDeque<GraphwarEvent>(0x50be00)+Vec<GraphwarEvent>(0x3c9950)"),
    (0x45EF60, _D, _U, _dip(f"{_BOX}<<{GW}graphwar_game_server::GameServerData>::subscribe_to_room_info_updates::{{closure#0}}>"),
     "GameServerData>::subscribe_to_room_info_updates::{closure#0}>>",
     {"callers": [0x4500C0], "dcalls": [0x45EE00], "dealloc_sz": 0x18}, _N,
     "game_server_thread; drops closure env(0x45ee00: Rc+2 Arcs)+frees Box(0x18,8)"),
    (0x45EFF0, _D, _U, _dip("tiny_http::Server"), _dip("tiny_http::Server"),
     {"callers": [0x44DD60], "rcalls": [0x6DDF20, 0x6DA570, 0x6DA240]}, _N,
     "GraphwarLogger::new; drops tiny_http::Server inner(0x6ddf20)+2 Arcs(0x6da570,0x6da240)"),
    (0x45F9D0, _D, _U, _dip(f"{GW}graphwar_game_server::GameServerData"), f"{_DG}{GW}graphwar_game_server::GameServerData>",
     {"callers": [0x4500C0], "dcalls": [0x484A80, 0x485990], "rcalls": [0x5248A0, 0x525410, 0x43D6B0, 0x43D1C0], "simd": True}, _N,
     "game_server_thread; drops 2 EventQueue Rcs+event_handlers RawTable+ModuleContainer Rc+String+2 Arcs"),
    (0x460020, _D, _U, _dip(_res(_STR, "reqwest::error::Error")), f"{_DG}{_res(_STR, 'reqwest::error::Error')}>",
     {"callers": [0x4581D0], "dcalls": [0x45F0A0], "rcalls": [DEALLOC_FN]}, _N,
     "CGU copy 1 (get_global_server_address); String cap niche jo->reqwest::Error(0x45f0a0)"),
    (0x47B440, "weak-caller-vtable-shim", _U, _shim(GW + MGR["gsm"], _S0),
     f"GraphwarGameStateManager>::{_S0} as {FO}",
     {"vt_base": 0x9599A8, "vt_delta": 24, "dcalls": [0x3D1A30, 0x528020], "fn_ptr": 0x470840, "dealloc_sz": 0x140}, _N,
     "WeakCaller::call(0x3d1a30) FnOnce shim for GameStateManager::handle_tick(0x470840); C4 via GOT fn-ptr"),
    (0x47D650, _D, _U, _dip(f"{GW}graphwar_level_generator::GraphwarLevelGenerator"), "GraphwarModuleContainer",
     {"callers": [0x474490], "rcalls": [DEALLOC_FN, 0x5248A0], "dealloc_sz": 0x48}, _N,
     "GameStateManager::setup_and_start_game; drops Weak<ModuleContainer>(0x48)+Rc<EventQueue>(0x5248a0)"),
    (0x4858A0, "rawtable-drop", _U, _rawt("(core::any::TypeId, alloc::rc::Rc<dyn core::any::Any>)"),
     _rawt("(core::any::TypeId, alloc::rc::Rc<dyn core::any::Any>)"),
     {"callers": [0x4500C0, 0x517690], "rcalls": [0x526CF0, DEALLOC_FN], "simd": True}, _N,
     "game_server_thread & GameClient::new; RawTable stride 0x20 dropping Rc<dyn Any>(0x526cf0)"),
    (0x485990, "rawtable-drop", _U, _rawt(f"(core::mem::Discriminant<{EV}>, std::collections::hash::map::HashMap<u32, {_BOX}<{FME}>>)"),
     f"RawTable<(core::mem::Discriminant<{EV}>,",
     {"callers": [0x4500C0, 0x45F9D0], "dcalls": [0x484A80], "rcalls": [DEALLOC_FN], "simd": True}, _N,
     "8 server/client drop paths; RawTable stride 0x38 dropping inner subscriber map(0x484a80)"),
    (0x4D90E0, "vtable-call-once-shim", _U, _shim(f"{GW}{MGR['set']} as {IC}", "ready::{closure#7}"),
     f"GraphwarSetupControl as {IC}>::ready::{{closure#7}} as {FO}",
     {"vt_base": 0x95F3D0, "vt_delta": 24, "dcalls": [0x4D2600], "rcalls": [0x526D80]}, _N,
     "vtable 0x95f3d0+0x18(size=96) FnOnce shim for SetupControl::ready::{closure#7}(0x4d2600)+Rc<TextureLoader>"),
    (0x4D97D0, "vtable-call-once-shim", _U, _shim(f"{GW}{MGR['set']} as {IC}", "ready::{closure#5}", "&str"),
     f"GraphwarSetupControl as {IC}>::ready::{{closure#5}} as {FO}",
     {"vt_base": 0x95F428, "vt_delta": 24, "dcalls": [0x4D1F10], "rcalls": [0x526D80]}, _N,
     "vtable 0x95f428+0x18(size=56) FnOnce shim for SetupControl::ready::{closure#5}(0x4d1f10)+Rc<TextureLoader>"),
    (0x4DA260, _D, _U, _dip(f"<{GW}graphwar_replay_control::GraphwarReplayScreenControl>::update_replay_list::{{closure#0}}"),
     "GraphwarReplayScreenControl>::update_replay_list::{closure#0}>",
     {"vt_base": 0x95F150, "vt_delta": 0, "callers": [0x4C6F40, 0x4D9140], "dcalls": [0x402A80], "rcalls": [DEALLOC_FN]}, _N,
     "vtable 0x95f150+0x0(size=40) drop glue for update_replay_list::{closure#0}; frees String+tail-jmps 0x402a80"),
    (0x4DC070, _D, _U, _dip(_res(_STR, "reqwest::error::Error")), f"{_DG}{_res(_STR, 'reqwest::error::Error')}>",
     {"callers": [0x4C6520], "dcalls": [0x4DA500], "rcalls": [DEALLOC_FN]}, _N,
     "CGU copy 2 (CrashReporter::resolve_default_address); String cap niche jo->reqwest::Error(0x4da500)"),
    (0x5011D0, _D, _U, _dip(f"{_VEC}<{_BOX}<{FMS}>>"), f"{_DG}{_VEC}<{_BOX}<{FMS}>>>",
     {"callers": [0x4E3E00], "dcalls": [0x3CC9D0], "rcalls": [DEALLOC_FN]}, _N,
     "GraphwarButton::init; drops Vec<Box<dyn FnMut(&str)>> slice(0x3cc9d0)+dealloc(cap*16,8)"),
    (0x521DB0, _D, _U, _dip(f"{GW}graphwar_server_broker_handler::GraphwarServerBrokerHandler"),
     f"{_DG}{GW}graphwar_server_broker_handler::GraphwarServerBrokerHandler>",
     {"callers": [0x515500], "dcalls": [0x4856A0], "rcalls": [0x43D4F0, DEALLOC_FN], "simd": True}, _N,
     "Backend::start_server_broker_handler; drops Arc(0x43d4f0)+HashMap<SocketAddr,GameInfo>(stride 0x68)"),
    (0x5268D0, "rc-drop-slow", _U, f"<alloc::rc::Rc<core::cell::RefCell<{GW}{MGR['aud']}>>>::drop_slow", "GraphwarAudioControl>>>::drop_slow",
     {"callers": [0x3A2E10, 0x3D1DF0, 0x4BF550], "dcalls": [0x4844F0], "rcalls": [0x526D80, 0x524850, DEALLOC_FN], "dealloc_sz": 0xF0}, _N,
     "GOT 0x9ba858 drop_slow for Rc<RefCell<GraphwarAudioControl>>(0xf0); 5 Option<Gd>+Vec+2 Rcs"),
    (0x8AA340, "std-or-third-party-trait", _U, f"<{_GD}gen::central::global_enums::Error as core::fmt::Debug>::fmt",
     f"<{_GD}gen::central::global_enums::Error as core::fmt::Debug>::fmt",
     {"leas": [0x3A5760, 0x4F0610], "strings": ["Error", "OK", "FAILED"]}, _N,
     "GOT 0x9ba8d8 fmt fn-ptr (49-entry jump table 0..0x31 for Godot global_enums::Error Debug)"),
    (0x92EE10, "std-or-third-party-trait", _U, "<bool as core::fmt::Display>::fmt", "<bool as core::fmt::Display>::fmt",
     {"leas": [0x3B4EC0], "strings": ["true", "false"]}, _N,
     "GOT 0x9baac0 Display/Debug fmt fn-ptr for bool(true/false); taken by request_permissions_result"),
]

# C5 (57): (addr, wc, cb, dsz, scope, mgr_code, cb_meth, clos_suffix_or_method)
C5_SPECS: List[Tuple[int, int, Optional[int], int, str, str, str, str]] = [
    (0x3C7170, 0x3D3090, 0x3C6A10, 0x30, _U, "pla", _SA, _S0),
    (0x3C71E0, 0x3D1760, 0x3C6B40, 0x30, _U, "pla", _ER, _S1),
    (0x3C7250, 0x3D1D00, 0x3C1F40, 0x38, _U, "tea", _ER, _S1),
    (0x3C72C0, 0x3D1D00, 0x3C1CF0, 0x38, _U, "tea", _SA, _S0),
    (0x3E6190, 0x3D22A0, None, 0xA8, _I, "ply", "new::{closure#2}(inlined +0xa3=1 on 2 vtables)", "new::{closure#2}"),
    (0x400830, 0x3D2B50, 0x3EF7C0, 0x78, _U, "lob", "show_global_button", "M:show_global_button"),
    (0x4008F0, 0x3D2B50, 0x3EF5F0, 0x78, _U, "lob", "show_local_button", "M:show_local_button"),
    (0x400960, 0x3D2520, 0x3F0E40, 0x48, _U, "fhr", "handle_function_fire_event", _S0),
    (0x4009D0, 0x3D20C0, 0x3F1D30, 0x68, _U, "obs", "handle_tick_event", "new::{closure#1}"),
    (0x45DB00, 0x3D21B0, 0x45AD30, 0x98, _U, "srv", "handle_ban_connection_request_event", _S2),
    (0x45DB70, 0x3D27D0, 0x454D80, 0x60, _U, "rnk", _SA, _S0),
    (0x45DBE0, 0x3D21B0, 0x45AAB0, 0x98, _I, "srv", "forward_connection_specific_event(2 vtables)", f"{_S}{{closure#4}}"),
    (0x45DC50, 0x3D1670, 0x459950, 0x88, _U, "cli", "handle_connected_to_server", _S0),
    (0x45DCC0, 0x3D26F0, 0x455160, 0x60, _U, "plr", _SA, _S0),
    (0x45DD30, 0x3D1670, 0x459690, 0x88, _U, "cli", "forward_event", _S2),
    (0x45DDA0, 0x3D1940, 0x454020, 0x60, _U, "lif", "handle_tick_event", _S2),
    (0x45DE10, 0x3D1EE0, 0x4556D0, 0x60, _U, "sol", _ER, _S1),
    (0x45DE80, 0x3D1B20, 0x454E80, 0x60, _U, "rnk", _ER, _S1),
    (0x45DEF0, 0x3D1940, 0x454420, 0x60, _U, "lif", _ER, _S1),
    (0x45DFA0, 0x3D2430, 0x455250, 0x60, _U, "plr", _ER, _S1),
    (0x45E010, 0x3D21B0, 0x45A7B0, 0x98, _U, "srv", "handle_connection_removed_event", _S1),
    (0x45E080, 0x3D3250, 0x459F20, 0x88, _U, "cli", "tick", _S1),
    (0x45E0F0, 0x3D2A70, 0x45B020, 0x98, _U, "srv", "tick", _S0),
    (0x45E160, 0x3D21B0, 0x45A560, 0x98, _U, "srv", "forward_event", f"{_S}{{closure#6}}"),
    (0x45E1D0, 0x3D21B0, 0x45A6B0, 0x98, _U, "srv", "handle_clear_bans_request_event", f"{_S}{{closure#3}}"),
    (0x45E240, 0x3D2610, 0x454120, 0x60, _U, "lif", _SA, _S0),
    (0x45E2B0, 0x3D3170, 0x455570, 0x60, _U, "sol", _SA, _S0),
    (0x47ACA0, 0x3D2ED0, 0x462FE0, 0x38, _U, "trn", _SA, _S0),
    (0x47AD10, 0x3D3330, 0x465780, 0x60, _U, "tgt", _SA, _S0),
    (0x47AD80, 0x3D1A30, 0x4758B0, 0x140, _U, "gsm", "handle_function_points", f"{_S}{{closure#4}}"),
    (0x47ADF0, 0x3D11D0, 0x465870, 0x60, _U, "tgt", _ER, _S1),
    (0x47AE80, 0x3D28B0, 0x468D80, 0xC0, _U, "gfx", _SA, _S0),
    (0x47AEF0, 0x3D1850, 0x47A520, 0x60, _U, "cpu", _ER, _S2),
    (0x47AF60, 0x3D1C10, 0x463580, 0x38, _U, "trn", _ER, _S1),
    (0x47AFD0, 0x3D1FD0, 0x469220, 0xC0, _U, "gfx", _ER, _S1),
    (0x47B040, 0x3D1A30, 0x477540, 0x140, _U, "gsm", "handle_connection_removed_event", f"{_S}{{closure#3}}"),
    (0x47B0B0, 0x3D2DF0, 0x4782F0, 0x60, _U, "eef", _SA, _S0),
    (0x47B120, 0x3D12C0, 0x465570, 0x90, _U, "col", _ER, _S1),
    (0x47B1A0, 0x3D1A30, 0x477140, 0x140, _U, "gsm", "handle_new_connection_event", _S1),
    (0x47B210, 0x3D2C30, 0x465460, 0x90, _U, "col", _SA, _S0),
    (0x47B280, 0x3D1A30, 0x473D00, 0x140, _U, "gsm", "handle_chat_message", f"{_S}{{closure#6}}"),
    (0x47B2F0, 0x3D1A30, 0x476A20, 0x140, _U, "gsm", _ER, _S2),
    (0x47B360, 0x3D2340, 0x4783F0, 0x60, _U, "eef", _ER, _S1),
    (0x47B3D0, 0x3D1A30, 0x4741A0, 0x140, _U, "gsm", "handle_graphics_info", f"{_S}{{closure#5}}"),
    (0x47B4D0, 0x3D1850, 0x479520, 0x60, _U, "cpu", "handle_turn_info_event", _S1),
    (0x47B540, 0x3D1850, 0x4785F0, 0x60, _U, "cpu", "handle_tick", _S0),
    (0x4D9480, 0x3D1DF0, 0x4BF090, 0xF0, _U, "aud", "effect_info_event", "subscribe_to_events::{closure#0}"),
    (0x4FFDD0, 0x3D10E0, 0x4F7870, 0x38, _U, "psc", "face_button_pressed", "M:face_button_pressed"),
    (0x500000, 0x3D10E0, 0x4F7940, 0x38, _U, "psc", "skin_button_pressed", "M:skin_button_pressed"),
    (0x500480, 0x3D10E0, 0x4F77A0, 0x38, _U, "psc", "hat_button_pressed", "M:hat_button_pressed"),
    (0x520090, 0x3D2990, 0x5185A0, 0x38, _U, "mod", _SA, _S0),
    (0x520260, 0x3D1580, 0x519030, 0x60, _U, "nam", _ER, _S1),
    (0x5202D0, 0x3D2FB0, 0x519D80, 0x60, _U, "eff", "tick", _S0),
    (0x520340, 0x3D2D10, 0x518F10, 0x60, _U, "nam", _SA, _S0),
    (0x5203B0, 0x3D1490, 0x51A570, 0x58, _U, "loc", "handle_connected_to_server", _S1),
    (0x520420, 0x3D1490, 0x519F40, 0x58, _U, "loc", "handle_player_info", _S0),
    (0x520490, 0x3D13B0, 0x519630, 0x60, _U, "tik", "handle_connected_to_server_event", "new::{closure#1}"),
]

C6_SPECS: List[Tuple[int, str, str, str, str, Dict[str, object], str]] = [
    (0x3B7C20, _D, _U, _dip(_rc_in(GW + MGR["btn"])), "ButtonManager>>",
     {"callers": [0x3A2E10], "vcall": True}, "drops ButtonManager Vec(stride 0x18)+Box<dyn FnMut(&str)>"),
    (0x3B8240, _D, _U, _dip(_rc_in(GW + MGR["cfg"])), "GraphwarPlayerConfig>>",
     {"callers": [0x3A22F0]}, "drops 7 Strings at +0x18..+0xb0 inside RcInner<RefCell<GraphwarPlayerConfig>>"),
    (0x3B8CE0, _D, _U, _dip("clap_builder::builder::arg::Arg"), f"{_DG}clap_builder::builder::arg::Arg>",
     {"callers": [0x3BB8B0]}, "called 17x by <Args as clap_builder::derive::Args>::augment_args"),
    (0x3B98D0, _D, _U, _dip("alloc::borrow::Cow<str>"), "alloc::borrow::Cow<str>",
     {"callers": [0x39F1A0, 0x3AA9A0, 0x3AAA60]}, "gdext CallContext.class_name Cow<str> unwind drop across 13 virtual trampolines"),
    (0x3B9D60, _D, _U, _dip("clap_builder::builder::arg_group::ArgGroup"), f"{_DG}clap_builder::builder::arg_group::ArgGroup>",
     {"callers": [0x3BB8B0]}, "augment_args; drops 3 Vec<Id> buffers (stride 16, align 8)"),
    (0x3B9ED0, _D, _U, _dip(f"{_VEC}<{_STR}>"), f"{_DG}{_VEC}<{_STR}>>",
     {"callers": [0x3B5390, 0x3B7CA0]}, "GraphwarRootNode::user_args & GraphwarLogger drop; Vec<String> stride 0x18"),
    (0x3C7360, _D, _U, _dip(f"{_VEC}<{_SC}GraphwarShotResult>"), f"Vec<{_SC}GraphwarShotResult>",
     {"callers": [0x3C2BC0]}, "CGU copy 1 (calculate_shot_results); stride 0x20 Option<Vec<(f64,f64)>>"),
    (0x3C7500, _D, _U, _dip(f"{_II}<{_SC}FunctionResult>"), f"IntoIter<{_SC}FunctionResult>",
     {"callers": [0x3C2BC0]}, "calculate_shot_results; IntoIter stride 0x20 non-optional Vec<(f64,f64)>"),
    (0x3C8650, _D, _U, _dip("hound::Error"), f"{_DG}hound::Error>",
     {"callers": [0x3BFDD0], "vt_base": 0x952E50, "vcall": True}, "vtable 0x952e50+0x0(size=24); hound::Error::IoError(std::io::Error)"),
    (0x3CD290, _D, _U, f"<{_II}<{_SC}GraphwarShotResult> as {DT}>::drop",
     f"IntoIter<{_SC}GraphwarShotResult> as {DT}",
     {"callers": [0x472470, 0x51A750]}, "execute_results & score_function; IntoIter stride 0x20 Option<Vec<(f64,f64)>>"),
    (0x3E6370, _D, _U, _dip(f"{_FL}crc::CrcReader<{_FL}deflate::bufread::DeflateDecoder<{_FL}bufreader::BufReader<&[u8]>>>"),
     f"{_DG}{_FL}crc::CrcReader<{_FL}deflate::bufread::DeflateDecoder<{_FL}bufreader::BufReader<&[u8]>>>>",
     {"callers": [0x3D7950, 0x3E6910], "dealloc_sz": 0xAB08}, "ReplayReader::load_game & GzDecoder drop; frees buf+InflateState(0xab08)"),
    (0x3E6550, _D, _U, _dip(f"{_FL}gz::GzHeaderParser"), f"{_DG}{_FL}gz::GzHeaderParser>",
     {"callers": [0x3D7950], "dealloc_sz": 0x18}, "ReplayReader::load_game; drops GzHeaderParser state(0..5)+3 Option<Vec<u8>>"),
    (0x400D50, _D, _U, _dip(_rc_in(GW + MGR["fbt"])), "FunctionButtonManager>>",
     {"callers": [0x3F0270], "vcall": True}, "FunctionButtonManager::new; drops Vec(stride 0x18)+Box<dyn FnMut(&str)>"),
    (0x41A510, _D, _U, _dip(GW + MGR["cfg"]), f"{_DG}{GW}{MGR['cfg']}>",
     {"callers": [0x416350]}, "GraphwarPlayerConfig::new; drops 7 Strings at +0x0..+0x98"),
    (0x43C920, _D, _U, _dip(f"{_VEC}<({_STR}, {_STR})>"), f"{_DG}{_VEC}<{_STR}>>",
     {"callers": [0x44E390]}, "GraphwarLogger::process; Vec<(String, String)> stride 0x30"),
    (0x45EA50, _D, _I, _dip(_ANY_SEND), f"{_DG}{_BOX}<dyn core::any::Any>>",
     {"callers": [0x44DD60, 0x459F20], "vt_count": 2, "vcall": True}, "vtables 0x9571d0+0x957450(size=16) Box<dyn ...> fat-ptr drop shared across Logger::new & ClientConn::tick"),
    (0x45EBF0, _D, _U, _dip(_rc_in(GW + MGR["ban"])), "GraphwarBanList>>",
     {"callers": [0x4500C0]}, "game_server_thread; deallocs RawTable<IpAddr>(+0x18)+RawTable<(u32,IpAddr)>(+0x48)"),
    (0x45EDA0, _D, _U, _dip(_ANY_SEND), f"{_DG}{_BOX}<dyn core::any::Any>>",
     {"callers": [0x44F750], "vcall": True}, "GraphwarGameServer::stop dropping JoinHandle::join Err(Box<dyn Any + Send>)"),
    (0x47D520, _D, _U, _dip(f"{_BOX}<{FMG}>"), f"{_DG}{_BOX}<{FMG}>>",
     {"callers": [0x470840, 0x472470], "vcall": True}, "GameStateManager::handle_tick & execute_results dropping deferred tick callback Box<dyn FnMut>"),
    (0x47D580, _D, _U, _dip("std::io::error::Error"), "std::io::error::Error",
     {"callers": [0x479520], "vt_base": 0x95A050, "vcall": True}, "vtable 0x95a050+0x0(size=8); tagged-ptr std::io::Error drop in ComputerPlayerManager"),
    (0x47D7C0, _D, _U, _dip(_ANY_SEND), f"{_DG}{_BOX}<dyn core::any::Any>>",
     {"callers": [0x4785F0], "vt_base": 0x95A030, "vcall": True}, "vtable 0x95a030+0x0(size=16); drops thread join Err(Box<dyn Any + Send>) in ComputerPlayerManager::handle_tick"),
    (0x484D10, "rawtable-drop", _U, _rawt("(u32, ())"), _rawt("(u32, ())"),
     {"callers": [0x3C2BC0]}, "calculate_shot_results; deallocs HashSet<u32> RawTable(4B stride, align 16)"),
    (0x485000, "rawtable-drop", _U, _rawt(f"(core::net::socket_addr::SocketAddr, {GW}graphwar_lan_broadcaster_v6::LanGameInfoInt)"),
     f"RawTable<(core::net::socket_addr::SocketAddr, {GW}graphwar_lan_broadcaster_v6::LanGameInfoInt)>",
     {"callers": [0x457480], "simd": True}, "GraphwarLanBroadcasterV6::new; drops RawTable<(SocketAddr, LanGameInfoInt)>"),
    (0x4857A0, "rawtable-drop", _U, _rawt(f"({GW}graphwar_team_manager::GraphwarTeam, {_VEC}<{GW}graphwar_color_manager::GraphwarColor>)"),
     f"RawTable<({GW}graphwar_team_manager::GraphwarTeam, {_VEC}<{GW}graphwar_color_manager::GraphwarColor>)>",
     {"callers": [0x465070], "simd": True}, "GraphwarColorManager::init_team_colors; drops RawTable<(GraphwarTeam, Vec<GraphwarColor>)>"),
    (0x4AF810, _D, _U, _dip(f"{_FL}deflate::bufread::DeflateDecoder<{_FL}bufreader::BufReader<&[u8]>>"),
     f"{_DG}{_FL}deflate::bufread::DeflateDecoder<{_FL}bufreader::BufReader<&[u8]>>>",
     {"callers": [0x3D7950], "dealloc_sz": 0xAB08}, "ReplayReader::load_game; frees BufReader buf+InflateState(0xab08)"),
    (0x4DA060, _D, _U, _dip(f"<{GW}backtracer::Backtracer>::install_panic_log_hook::{{closure#0}}"),
     "Backtracer>::install_panic_log_hook::{closure#0}>",
     {"callers": [0x4B8BD0, 0x4D8960], "vt_base": 0x95E660, "vcall": True}, "vtable 0x95e660+0x0(size=16); drops captured previous panic hook"),
    (0x4DA190, _D, _U, _dip(f"(u32, (core::option::Option<{_STR}>, {_STR}))"),
     f"{_DG}(u32, (core::option::Option<{_STR}>, {_STR}))>",
     {"callers": [0x4D2600]}, "SetupControl::ready::{closure#7}; drops Option<String>(+0x8)+String(+0x20)"),
    (0x520590, _D, _U, _dip(f"{_VEC}<{_SC}GraphwarShotResult>"), f"Vec<{_SC}GraphwarShotResult>",
     {"callers": [0x51A750]}, "CGU copy 2 (FunctionEvolutionator::score_function); stride 0x20 Option<Vec<(f64,f64)>>"),
]

# C6_WEAK (12): (addr, wsz, scope, mgr_code, callers_chk, n_desc)
C6_WEAK_SPECS: List[Tuple[int, int, str, str, Dict[str, object], str]] = [
    (0x527EA0, 0x50, _U, "rec", {"callers": [0x3D4FA0, 0x3D5260, 0x3E6200]}, "3 callers"),
    (0x527EC0, 0xA8, _U, "ply", {"callers": [0x3D22A0, 0x3DC7F0, 0x3E6190]}, "3 callers"),
    (0x527F20, 0x60, _I, "ICF10", {"min_callers": 35}, "40 callers across 10 0x60B managers merged by ICF"),
    (0x527F40, 0xC0, _U, "gfx", {"callers": [0x3D1FD0, 0x3D28B0, 0x469390]}, "5 callers"),
    (0x527F60, 0x88, _U, "cli", {"callers": [0x3D1670, 0x3D3250, 0x4599F0]}, "6 callers"),
    (0x527F80, 0x68, _U, "obs", {"callers": [0x3D20C0, 0x3F2360, 0x4009D0]}, "3 callers"),
    (0x527FA0, 0x78, _U, "lob", {"callers": [0x3D2B50, 0x3EF990, 0x400830]}, "4 callers"),
    (0x527FC0, 0x58, _U, "loc", {"callers": [0x3D1490]}, "1 caller WeakCaller(0x3d1490)"),
    (0x527FE0, 0xF0, _U, "aud", {"callers": [0x3D1DF0, 0x4BF550, 0x4D9480]}, "6 callers"),
    (0x528000, 0x98, _U, "srv", {"callers": [0x3D21B0, 0x3D2A70, 0x4500C0]}, "9 callers"),
    (0x528020, 0x140, _U, "gsm", {"callers": [0x3D1A30, 0x477BC0, 0x47B440]}, "9 callers"),
    (0x528040, 0x30, _U, "pla", {"callers": [0x3C6D30, 0x3C7170, 0x3D1760]}, "5 callers"),
]

def _cls(code: str) -> str:
    return MGR[code].split("::")[1]


def _c7w(addr: int, dsz: int, vts: int, code: str, clos: str, xclos: str, det: str) -> Tuple[int, str, int, int, str, str, str, str]:
    sc = "closed-icf" if vts > 1 else "unique"
    return (addr, "weak_drop", dsz, vts, sc, _dip(f"<{GW}{MGR[code]}>::{clos}"), f"{_cls(code)}>::{xclos}", f"{det}; Weak(0x{dsz:x},8)")


def _c7s(addr: int, vts: int, det: str) -> Tuple[int, str, int, int, str, str, str, str]:
    return (addr, "string_drop", 0, vts, "unique", _dip("alloc::string::String"), "drop_glue::<alloc::string::String>", det)


C7_SPECS: List[Tuple[int, str, int, int, str, str, str, str]] = [
    (0x3B8A00, "rc_drop", 0x525F60, 3, "closed-icf", _dip(f"<{GW}{MGR['rot']} as {IN}>::ready::{{closure#0|#1|#3}}"), f"GraphwarRootNode as {IN}>::ready::{{closure#0}}", "3 vtables in RootNode::ready (Rc<Backend>)"),
    (0x3B8A10, "tail_jmp", 0x402820, 1, "unique", _dip(f"<{GW}{MGR['rot']} as {IN}>::ready::{{closure#2}}"), f"GraphwarRootNode as {IN}>::ready::{{closure#2}}", "5B tail-jmp 0x402820; vt 0x951360+0x0(sz=16)"),
    (0x3B8A70, "string_drop", 0, 2, "closed-icf", _dip("alloc::string::String | std::sync::mpsc::SendError<alloc::string::String>"), "drop_glue::<std::sync::mpsc::SendError<alloc::string::String>>", "CGU#1: <String as fmt::Write> & <SendError<String> as Debug>"),
    _c7w(0x3C7B50, 0x38, 2, "tea", f"{_S}{{closure#0|#1}}", f"{_S}{{closure#0}}", "2 vtables in TeamManager::new"),
    _c7w(0x3C7B70, 0x30, 2, "pla", f"{_S}{{closure#0|#1}}", f"{_S}{{closure#0}}", "2 vtables in PlanePosManager::new"),
    _c7s(0x3C87D0, 1, "CGU#2: vt 0x952c80 <String as fmt::Write>"),
    _c7w(0x3E6330, 0xA8, 2, "ply", "new::{closure#1|#2}", "new::{closure#2}>", "2 vtables in PlayScreenControl::new"),
    _c7w(0x3E6350, 0x50, 1, "rec", "subscribe_to_events::{closure#0}", "subscribe_to_events::{closure#0}", "1 vt in GameRecorder::new"),
    _c7s(0x3E63B0, 3, "CGU#3: 3 trait vtables (Display/Debug/Write) of String"),
    _c7w(0x400AD0, 0x78, 2, "lob", "new::{closure#0|#1}", "show_local_button", "2 vtables in LobbyControl::new"),
    (0x400AF0, "rc_drop", 0x525350, 1, "unique", _dip(f"<{GW}{MGR['fbt']}>::new::{{closure#0}}"), "FunctionButtonManager>::new::{closure#0}>", "1 vt in FunctionButtonManager::new; Rc(0x525350)"),
    _c7w(0x400B00, 0x68, 1, "obs", "new::{closure#1}", "new::{closure#1}", "1 vt in ObstacleManager::new"),
    _c7w(0x401140, 0x48, 1, "fhr", f"{_S}{{closure#0}}", f"{_S}{{closure#0}}", "1 vt in FunctionHistoryRecorder::new"),
    _c7s(0x4195E0, 1, "CGU#4: vt 0x9555e0 <String as fmt::Write>"),
    (0x45EEA0, "weak_drop", 0x60, 9, "closed-icf", _dip("{Life|Rank|Player|Soldier}Manager::subscribe::{closure}"), f"GraphwarLifeManager>::{_S}{{closure#0}}", "9 vtables across 4 0x60B managers (Life/Rank/Player/Soldier)"),
    _c7w(0x45EFB0, 0x88, 3, "cli", f"{_S}{{closure#0|#1|#2}}", f"{_S}{{closure#0}}>", "3 vtables in ClientConnHandler::new"),
    _c7w(0x45EFD0, 0x98, 7, "srv", f"{_S}{{closure#0..#6}}", f"{_S}{{closure#0}}", "7 vtables in game_server_thread"),
    _c7s(0x45F080, 2, "CGU#5: 2 trait vtables (Write/Debug) of String"),
    _c7w(0x47D430, 0x38, 2, "trn", f"{_S}{{closure#0|#1}}", f"{_S}{{closure#0}}", "2 vtables in TurnManager::new"),
    _c7w(0x47D450, 0x90, 2, "col", f"{_S}{{closure#0|#1}}", f"{_S}{{closure#0}}>", "2 vtables in ColorManager::new"),
    (0x47D470, "weak_drop", 0x60, 7, "closed-icf", _dip("{Target|EntityEffect|ComputerPlayer}Manager::subscribe::{closure}"), f"GraphwarComputerPlayerManager>::{_S}{{closure#0}}", "7 vtables across 3 0x60B managers (Target/EntityEffect/Computer)"),
    _c7w(0x47D490, 0xC0, 2, "gfx", f"{_S}{{closure#0|#1}}", f"{_S}{{closure#0}}", "2 vtables in GraphicsManager::new"),
    _c7w(0x47D4B0, 0x140, 7, "gsm", f"{_S}{{closure#0..#6}}", f"{_S}{{closure#0}}>", "7 vtables in GameStateManager::new"),
    (0x47D630, "borrow_error_drop", 0, 3, "unique", _dip("godot_cell::borrow_state::BorrowStateErr"), "drop_glue::<godot_cell::borrow_state::BorrowStateErr>", "3 trait vtables(sz=32) for BorrowStateErr"),
    _c7w(0x4DA230, 0xF0, 4, "aud", "subscribe_to_events::{closure#0..#3}", "subscribe_to_events::{closure#0}", "4 vtables in AudioControl::new"),
    (0x4DA250, "rc_drop", 0x525F60, 4, "closed-icf", _dip(f"<{GW}{MGR['set']}>::connect_entry_buttons::{{closure#0..#3}}"), "GraphwarSetupControl>::connect_entry_buttons::{closure#0}>", "4 vtables(sz=16) in connect_entry_buttons; Rc<Backend>"),
    (0x4DA490, "rc_drop", 0x525F60, 5, "closed-icf", _dip(f"<{GW}{MGR['set']} as {IC}>::ready::{{closure#0..#4}}"), f"GraphwarSetupControl as {IC}>::ready::{{closure#0}}>", "5 vtables(sz=8) in SetupControl::ready; Rc<Backend>"),
    (0x4DA4A0, "rc_drop_off40", 0x526D80, 1, "unique", _dip(f"<{GW}{MGR['set']} as {IC}>::ready::{{closure#7}}"), f"GraphwarSetupControl as {IC}>::ready::{{closure#7}}>", "1 vt(sz=96) in SetupControl::ready; Rc<TexLoader>+0x40"),
    (0x4DA4C0, "rc_drop", 0x526D80, 1, "unique", _dip(f"<{GW}{MGR['set']} as {IC}>::ready::{{closure#5}}"), f"GraphwarSetupControl as {IC}>::ready::{{closure#5}}>", "1 vt(sz=56) in SetupControl::ready; Rc<TexLoader>+0x0"),
    _c7s(0x4DA4E0, 3, "CGU#6: 3 trait vtables (Display/Debug/Write) of String"),
    _c7w(0x5010D0, 0x38, 3, "psc", "load_items::{closure#0|#1|#2}", "face_button_pressed", "3 vtables in PlayerScreenControl::load_items"),
    (0x5014C0, "niche_string_drop", 0, 1, "unique", _dip("regex::error::Error"), "drop_glue::<regex::error::Error>", "vt 0x9610f8(sz=24) in MathFunction::new"),
    _c7s(0x5014E0, 1, "CGU#7: vt 0x960f28 <String as fmt::Write>"),
    (0x501500, "niche_string_drop", 0, 1, "unique", _dip("openh264::error::Error"), "drop_glue::<openh264::error::Error>", "vt 0x9610d8(sz=40) in GraphwarVideoWriter::new"),
    (0x520840, "weak_drop", 0x60, 4, "closed-icf", _dip("{Name|TickHandler|Effect}Manager::subscribe::{closure}"), f"GraphwarEffectManager>::{_S}{{closure#0}}", "4 vtables across 3 0x60B managers (Name/TickHandler/Effect)"),
    (0x520CE0, "rc_drop", 0x526870, 1, "unique", _dip(f"<{GW}{MGR['bak']}>::subscribe_to_event_with_id::{{closure#0}}"), "GraphwarBackend>::subscribe_to_event_with_id::{closure#0}>", "1 vt(sz=16) in subscribe_to_event_with_id; Rc<HashMap>"),
    _c7w(0x521020, 0x38, 1, "mod", f"{_S}{{closure#0}}", f"{_S}{{closure#0}}", "1 vt(0x9626c8) in ModeManager::new"),
]

C8_SPECS: List[Tuple[int, str, str, int, str, str, str, str]] = [
    (0x37CBF0, "serde_deserialize_helper", "drop-glue", 31, "closed-icf", _dip(_res("{31 u32-discr copy GraphwarEvents}")), f"Result<{GW}graphwar_event::TickEvent,{SE}>", "31 serde Visitors (RankRequest/TickReply/LifeInfo/...); test edi,edi"),
    (0x37CC50, "serde_deserialize_helper", "drop-glue", 5, "closed-icf", _dip(_res("{5 u64-discr copy GraphwarEvents}")), f"Result<{GW}graphwar_event::PosInfoEvent,{SE}>", "5 serde Visitors (PosInfo/QueueDestroyObstacle/DestroyObstacle/...); test rdi,rdi"),
    (0x37CCB0, "serde_deserialize_helper", "drop-glue", 16, "closed-icf", _dip(_res("{16 1-String-field GraphwarEvents}")), f"Result<{GW}graphwar_event::GameInfoEvent, {SE}>", "16 serde Visitors (GameInfo/ChatMessage/SkinGraphicsInfo/...); String niche"),
    (0x37CD20, "serde_deserialize_helper", "drop-glue", 8, "closed-icf", _dip(_res("{8 u8-discr copy GraphwarEvents}")), f"Result<{GW}graphwar_event::LockInfoEvent,{SE}>", "8 serde Visitors (AxisMode/TimeMode/TurnMode/...); test dil,dil"),
    (0x37CD80, "serde_deserialize_helper", "drop-glue", 1, "unique", _dip(_res(f"{GW}graphwar_event::EffectInfoEvent")), f"Result<{GW}graphwar_event::EffectInfoEvent,{SE}>", "1 caller EffectInfoEvent::__Visitor(0x38d330); cmp sil,4"),
    (0x37CDE0, "serde_deserialize_helper", "drop-glue", 1, "unique", _dip(_res(f"{GW}graphwar_event::GameRemovedEvent")), f"Result<{GW}graphwar_event::GameRemovedEvent,{SE}>", "1 caller GameRemovedEvent::__Visitor(0x3900d0); cmp di,2"),
    (0x37CE40, "serde_deserialize_helper", "drop-glue", 10, "closed-icf", _dip(_res("{10 unit-struct GraphwarEvents}")), f"Result<{GW}graphwar_event::TickRequestEvent,{SE}>", "10 serde Visitors (GameHeartbeat/AxisModeChangeRequest/FunctionsCalculated/...)"),
    (0x37CEA0, "serde_deserialize_helper", "drop-glue", 2, "closed-icf", _dip(_res("{VersionInfoEvent|NewConnectionRequestEvent}")), f"Result<{GW}graphwar_event::VersionInfoEvent, {SE}>", "2 serde Visitors (VersionInfo 0x3897b0 + NewConnectionRequest 0x38bf50)"),
    (0x37CF40, "serde_deserialize_helper", "drop-glue", 1, "unique", _dip(_res(f"{GW}graphwar_event::FunctionInfoEvent")), f"Result<{GW}graphwar_event::FunctionInfoEvent,{SE}>", "1 caller FunctionInfoEvent::__Visitor(0x3941d0); String+Option<String>"),
    (0x37D060, "serde_deserialize_helper", "drop-glue", 1, "unique", _dip(_res(f"{GW}graphwar_event::ConnectionRemovedEvent")), f"Result<{GW}graphwar_event::ConnectionRemovedEvent,{SE}>", "1 caller ConnectionRemovedEvent::__Visitor(0x39b9d0); dual-niche"),
    (0x507F90, "std_io_mono", "std-io-mono", 1, "unique", "std::io::default_read_to_end::<flate2::gz::read::GzDecoder<&[u8]>>", "std::io::append_to_string::<std::io::default_read_to_string<flate2::gz::read::GzDecoder<&[u8]>>::{closure#0}>", "1 caller ReplayReader::load_game(0x3d7950); borrowed_buf.rs:278:9; parent of 6 Task C splits"),
]


def _fmt_refs(callers: Set[int], leas: Set[int], vts: List[Tuple[int, int, int, int, Optional[int]]]) -> str:
    vt_s = ",".join(f"0x{b:x}+0x{d:x}" for b, d, _, _, _ in vts[:4])
    if len(vts) > 4:
        vt_s += f",...(+{len(vts) - 4})"
    base = f"calls={len(callers)};leas={len(leas)};vts={len(vts)}"
    return f"{base}@{vt_s}" if vts else base


def build_and_verify_rows(elf: LinuxBinary, xplat: CrossPlatformIndex, ghidra_starts: Set[int]) -> List[Dict[str, str]]:
    """Independently verify all 177 off-denominator FDEs and return sorted TSV rows."""
    by_st = {
        "C4": [r[0] for r in C4_SPECS],
        "C5": [r[0] for r in C5_SPECS],
        "C6": [r[0] for r in C6_SPECS] + [r[0] for r in C6_WEAK_SPECS],
        "C7": [r[0] for r in C7_SPECS],
        "C8": [r[0] for r in C8_SPECS],
    }
    seen: Set[int] = set()
    for st, addrs in by_st.items():
        require(len(addrs) == EXPECTED_COUNTS[st], f"{st} count {len(addrs)} != {EXPECTED_COUNTS[st]}")
        for a in addrs:
            require(a not in seen, f"duplicate target address 0x{a:x}")
            seen.add(a)
            require(a in elf.fde_by_start and elf.text_va <= a < elf.text_end, f"0x{a:x} not a .text FDE start")
            require(a not in ghidra_starts, f"0x{a:x} inside frozen 13,263 Ghidra denominator")
    require(len(seen) == 177, f"total targets {len(seen)} != 177")

    vts_by_addr = {a: elf.inspect_vtable_slots(a) for a in seen}
    inc_call, inc_lea = elf.scan_incoming(seen)
    rows: List[Dict[str, str]] = []

    # C4 (32)
    for addr, kind, scope, sym, xkey, chk, src_gap, detail in C4_SPECS:
        info = elf.analyze_fde(addr)
        callers, leas, vts = inc_call[addr], inc_lea[addr], vts_by_addr[addr]
        for c in chk.get("callers", []):
            require(c in callers, f"C4 0x{addr:x}: caller 0x{c:x} missing")
        if "min_callers" in chk:
            require(len(callers) >= chk["min_callers"], f"C4 0x{addr:x}: callers {len(callers)} < {chk['min_callers']}")
        for source in chk.get("leas", []):
            require(source in leas, f"C4 0x{addr:x}: lea taker 0x{source:x} missing")
        for d in chk.get("dcalls", []):
            require(d in info["dcalls"], f"C4 0x{addr:x}: direct call 0x{d:x} missing")
        for r in chk.get("rcalls", []):
            require(r in info["rcalls"], f"C4 0x{addr:x}: reloc call 0x{r:x} missing")
        if "dealloc_sz" in chk:
            require(chk["dealloc_sz"] in info["imm_esi"], f"C4 0x{addr:x}: dealloc size missing")
        if "vt_base" in chk:
            require(any(b == chk["vt_base"] and d == chk["vt_delta"] for b, d, _, _, _ in vts), f"C4 0x{addr:x}: vtable missing")
        if "fn_ptr" in chk:
            require(chk["fn_ptr"] in info["fn_ptrs"], f"C4 0x{addr:x}: fn_ptr missing")
        if chk.get("simd"):
            require(info["simd"], f"C4 0x{addr:x}: expected SIMD pmovmskb")
        for needle in chk.get("strings", []):
            require(any(needle in s for s in info["strings"]), f"C4 0x{addr:x}: rodata {needle!r} missing")
        out_parts = []
        if info["dcalls"]:
            out_parts.append("dcall=" + ",".join(f"0x{x:x}" for x in sorted(set(info["dcalls"]))[:4]))
        if info["rcalls"]:
            out_parts.append("rcall=" + ",".join(f"0x{x:x}" for x in sorted(set(info["rcalls"]))[:4]))
        if "dealloc_sz" in chk:
            out_parts.append(f"dealloc=0x{chk['dealloc_sz']:x}")
        rows.append(_row(addr, "C4", "other_game_connected", info, kind, scope, sym, _fmt_refs(callers, leas, vts), ";".join(out_parts) or "leaf", xplat.verify_key(xkey), detail, src_gap))

    # C5 (57)
    for addr, wc_tgt, cb_addr, dsz, scope, code, cb_meth, csuf in C5_SPECS:
        info = elf.analyze_fde(addr)
        owner = MGR[code]
        vts = [v for v in vts_by_addr[addr] if v[1] == 24]
        require(len(vts) >= 1, f"C5 0x{addr:x}: missing vtable+0x18")
        require(scope == ("closed-icf" if len(vts) > 1 else "unique"), f"C5 0x{addr:x}: scope mismatch")
        require(info["inc_w"] and info["dec_w"] and info["ud2"], f"C5 0x{addr:x}: Weak refcount/ud2 check failed")
        require(wc_tgt in info["dcalls"] and dsz in info["imm_esi"], f"C5 0x{addr:x}: wc/dealloc mismatch")
        if cb_addr is not None:
            require(cb_addr in info["fn_ptrs"], f"C5 0x{addr:x}: callback fn-ptr 0x{cb_addr:x} missing")
            out_sig = f"wc=0x{wc_tgt:x};cb=0x{cb_addr:x};dealloc=0x{dsz:x}"
            sym = f"<<{GW}{owner}>::{cb_meth} WeakCaller closure as {FO}>::call_once::{{shim:vtable#0}}"
        else:
            wc_info = elf.analyze_fde(wc_tgt)
            require(any(i.mnemonic == "mov" and "0xa3], 1" in i.op_str for i in wc_info["insns"]), f"C5 0x{addr:x}: inlined +0xa3=1 missing")
            out_sig = f"wc=0x{wc_tgt:x};cb=inlined(+0xa3=1);dealloc=0x{dsz:x}"
            sym = _shim(f"{GW}{owner}", "new::{closure#2}")
        xkey = f"{_cls(code)}>::{csuf[2:]}" if csuf.startswith("M:") else f"{_cls(code)}>::{csuf} as {FO}"
        rows.append(_row(addr, "C5", "weak_caller_vtable_shim", info, "weak-caller-vtable-shim", scope, sym, _fmt_refs(inc_call[addr], inc_lea[addr], vts), out_sig, xplat.verify_key(xkey), f"FnOnce vtable+0x18 -> WeakCaller(0x{wc_tgt:x}) -> {owner}::{cb_meth} (dealloc 0x{dsz:x})"))

    # C6 (28 general + 12 Weak::drop = 40)
    c6_all = list(C6_SPECS)
    for addr, wsz, scope, code, chk, det in C6_WEAK_SPECS:
        sym = _wdrop("{Life|Rank|Player|Soldier|Target|EntityEffect|ComputerPlayer|Name|Effect|TickHandler}Manager" if code == "ICF10" else GW + MGR[code])
        if code == "ICF10":
            xkey = f"GraphwarTargetManager>> as {DT}"
        elif code == "gfx":
            xkey = "GraphwarGraphicsManager>>>::drop_slow"
        else:
            xkey = f"{_cls(code)}>> as {DT}"
        c6_all.append((addr, "drop-glue", scope, sym, xkey, {**chk, "weak_sz": wsz}, f"{det}; Weak::drop dealloc(0x{wsz:x},8)"))
    for addr, kind, scope, sym, xkey, chk, detail in c6_all:
        info = elf.analyze_fde(addr)
        callers, vts = inc_call[addr], vts_by_addr[addr]
        require(all(dc == UNWIND_RESUME_FN for dc in info["dcalls"]), f"C6 0x{addr:x}: non-unwind direct call")
        require(all(rc == DEALLOC_FN for rc in info["rcalls"]) and DEALLOC_FN in info["rcalls"], f"C6 0x{addr:x}: non-dealloc reloc call")
        for c in chk.get("callers", []):
            require(c in callers, f"C6 0x{addr:x}: caller 0x{c:x} missing")
        if "min_callers" in chk:
            require(len(callers) >= chk["min_callers"], f"C6 0x{addr:x}: callers < {chk['min_callers']}")
        if "dealloc_sz" in chk:
            require(chk["dealloc_sz"] in info["imm_esi"], f"C6 0x{addr:x}: dealloc_sz missing")
        if chk.get("vcall"):
            require(info["vcall"], f"C6 0x{addr:x}: expected indirect 'call rax'")
        if chk.get("simd"):
            require(info["simd"], f"C6 0x{addr:x}: expected SIMD pmovmskb")
        if "vt_base" in chk:
            require(any(b == chk["vt_base"] and d == 0 for b, d, _, _, _ in vts), f"C6 0x{addr:x}: vtable missing")
        if "vt_count" in chk:
            require(sum(1 for _, d, _, _, _ in vts if d == 0) == chk["vt_count"], f"C6 0x{addr:x}: vt0 count mismatch")
        if "weak_sz" in chk:
            require(info["size"] == 32 and info["dec_w"] and elf.u32(addr + 0x11) == chk["weak_sz"], f"C6 0x{addr:x}: Weak::drop mismatch")
            out_sig = f"weak_dealloc(0x{chk['weak_sz']:x},8);callers={len(callers)}"
        else:
            szs = ",".join(f"0x{x:x}" for x in sorted(set(info["imm_esi"]))[:3])
            out_sig = f"dealloc_only({szs or 'dynamic'})" + (";vcall_rax" if info["vcall"] else "") + (";simd_rawtable" if info["simd"] else "")
        rows.append(_row(addr, "C6", "dealloc_drop_glue", info, kind, scope, sym, _fmt_refs(callers, inc_lea[addr], vts), out_sig, xplat.verify_key(xkey), detail))

    # C7 (37)
    for addr, pat, param, exp_vts, scope, sym, xkey, detail in C7_SPECS:
        info = elf.analyze_fde(addr)
        require(info["size"] <= 32, f"C7 0x{addr:x}: size {info['size']} > 32")
        vt0 = [v for v in vts_by_addr[addr] if v[1] == 0]
        require(len(vt0) == exp_vts, f"C7 0x{addr:x}: vt0 count {len(vt0)} != {exp_vts}")
        if pat == "weak_drop":
            require(info["size"] == 32 and elf.u32(addr + 0x11) == param and DEALLOC_FN in info["rcalls"], f"C7 0x{addr:x}: weak_drop mismatch")
            require(scope == ("closed-icf" if exp_vts > 1 else "unique"), f"C7 0x{addr:x}: scope mismatch")
            out_sig = f"weak_drop(0x{param:x},8);vts={exp_vts}"
        elif pat == "rc_drop":
            require(info["size"] == 15 and param in info["rcalls"], f"C7 0x{addr:x}: rc_drop mismatch")
            require(scope == ("closed-icf" if exp_vts > 1 else "unique"), f"C7 0x{addr:x}: scope mismatch")
            out_sig = f"rc_drop(0x{param:x});vts={exp_vts}"
        elif pat == "rc_drop_off40":
            require(info["size"] == 20 and param in info["rcalls"] and any("0x40" in i.op_str for i in info["insns"]), f"C7 0x{addr:x}: rc_drop_off40 mismatch")
            out_sig = f"rc_drop+0x40(0x{param:x});vts={exp_vts}"
        elif pat == "tail_jmp":
            require(info["size"] == 5 and info["dcalls"] == [param], f"C7 0x{addr:x}: tail_jmp mismatch")
            out_sig = f"tail_jmp(0x{param:x});vts={exp_vts}"
        elif pat == "string_drop":
            require(info["size"] == 24 and DEALLOC_FN in info["rcalls"] and all(v[2] == 24 for v in vt0), f"C7 0x{addr:x}: string_drop mismatch")
            out_sig = f"string_drop(align=1);vts={exp_vts}"
        elif pat == "niche_string_drop":
            require(info["size"] == 29 and DEALLOC_FN in info["rcalls"] and any(i.mnemonic == "neg" for i in info["insns"]), f"C7 0x{addr:x}: niche_string_drop mismatch")
            out_sig = f"niche_string_drop(align=1);vts={exp_vts}"
        elif pat == "borrow_error_drop":
            require(info["size"] == 30 and DEALLOC_FN in info["rcalls"] and all(v[2] == 32 for v in vt0), f"C7 0x{addr:x}: borrow_error_drop mismatch")
            out_sig = f"borrow_error_drop(tag!=1,align=1);vts={exp_vts}"
        else:
            raise VerificationError(f"unknown C7 pattern {pat}")
        rows.append(_row(addr, "C7", "tiny_vtable_stub_le_32B", info, "drop-glue", scope, sym, _fmt_refs(inc_call[addr], inc_lea[addr], vt0), out_sig, xplat.verify_key(xkey), detail))

    # C8 (11)
    for addr, cat, kind, exp_callers, scope, sym, xkey, detail in C8_SPECS:
        info = elf.analyze_fde(addr)
        callers = inc_call[addr]
        require(len(callers) == exp_callers, f"C8 0x{addr:x}: callers {len(callers)} != {exp_callers}")
        require(scope == ("closed-icf" if exp_callers > 1 else "unique"), f"C8 0x{addr:x}: scope mismatch")
        if cat == "serde_deserialize_helper":
            require(SERDE_ERRCODE_DROP in info["dcalls"] and 0x28 in info["imm_esi"] and DEALLOC_FN in info["rcalls"], f"C8 0x{addr:x}: serde check failed")
            out_sig = f"dcall=0x{SERDE_ERRCODE_DROP:x};dealloc=0x28;callers={exp_callers}"
        else:
            require(0x3D7950 in callers and any("borrowed_buf.rs" in f and ln == 278 for f, ln, _ in info["locs"]), f"C8 0x{addr:x}: std_io_mono check failed")
            out_sig = "loc=library/core/src/io/borrowed_buf.rs:278:9;caller=0x3d7950"
        rows.append(_row(addr, "C8", cat, info, kind, scope, sym, _fmt_refs(callers, inc_lea[addr], vts_by_addr[addr]), out_sig, xplat.verify_key(xkey), detail))

    rows.sort(key=lambda r: int(r["addr"], 16))
    return rows


def render_tsv(rows: List[Dict[str, str]]) -> str:
    return "\n".join(["\t".join(HEADER)] + ["\t".join(r[c] for c in HEADER) for r in rows]) + "\n"


def validate_ledger_rows(rows: List[Dict[str, str]], expected: List[Dict[str, str]], xplat: CrossPlatformIndex) -> None:
    require(len(rows) == 177, f"row count {len(rows)} != 177")
    exp_by_addr = {r["addr"]: r for r in expected}
    counts: Dict[str, int] = collections.Counter()
    seen: Set[str] = set()
    for r in rows:
        addr = r.get("addr", "")
        require(addr in exp_by_addr and addr not in seen, f"unexpected/duplicate address {addr}")
        seen.add(addr)
        require(r["subtask"] in ALLOWED_SUBTASKS and r["kind"] in ALLOWED_KINDS, f"{addr}: bad subtask/kind")
        require(r["identity_scope"] in ALLOWED_SCOPES and r["evidence_grade"] in ALLOWED_GRADES, f"{addr}: bad scope/grade")
        require(r["is_new_game_helper"] in ("true", "false") and ":" in r["xplat_match"], f"{addr}: bad helper/xplat")
        counts[r["subtask"]] += 1
        xplat.verify_key(r["xplat_match"].split(":", 1)[1])
        exp = exp_by_addr[addr]
        for col in HEADER:
            require(r[col] == exp[col], f"{addr}: col {col} mismatch: {r[col]!r} != {exp[col]!r}")
    for st, cnt in EXPECTED_COUNTS.items():
        require(counts[st] == cnt, f"subtask {st} count {counts[st]} != {cnt}")


def check_verifier_hygiene() -> None:
    """AST self-check: zero `assert` statements and zero circular triage/scratch refs."""
    src = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(src, filename=__file__)
    asserts = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Assert)]
    require(not asserts, f"forbidden assert statements at lines {asserts}")
    b1, b2 = "global_" + "triage", ".agent-" + "work"
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.lineno > 30:
            val = node.value
            require(b1 not in val and b2 not in val, f"forbidden circular ref at line {node.lineno}")


def run_negative_tests(expected: List[Dict[str, str]], xplat: CrossPlatformIndex) -> None:
    def expect_fail(name: str, mutated: List[Dict[str, str]]) -> None:
        try:
            validate_ledger_rows(mutated, expected, xplat)
        except VerificationError:
            return
        raise VerificationError(f"negative test {name!r} unexpectedly PASSED")

    m1 = copy.deepcopy(expected)
    m1[0]["concrete_symbol"], m1[1]["concrete_symbol"] = m1[1]["concrete_symbol"], m1[0]["concrete_symbol"]
    expect_fail("symbol_swap_same_subtask", m1)
    m2 = copy.deepcopy(expected)
    m2[10]["concrete_symbol"], m2[50]["concrete_symbol"] = m2[50]["concrete_symbol"], m2[10]["concrete_symbol"]
    expect_fail("symbol_swap_cross_subtask", m2)
    expect_fail("missing_row", copy.deepcopy(expected[:-1]))
    m4 = copy.deepcopy(expected)
    for r in m4:
        if r["addr"] == "0x527f20":
            r["identity_scope"] = "unique"
    expect_fail("icf_to_unique_downgrade", m4)
    m5 = copy.deepcopy(expected)
    m5[0]["evidence_grade"] = "verified"
    expect_fail("invalid_evidence_grade", m5)
    m6 = copy.deepcopy(expected)
    m6[0]["fde_size"] = "9999"
    expect_fail("tampered_fde_size", m6)
    m7 = copy.deepcopy(expected)
    m7[0]["xplat_match"] = "macos_x64:graphwarrust::nonexistent::BogusSymbol"
    expect_fail("fake_xplat_symbol", m7)
    m8 = copy.deepcopy(expected)
    m8[0]["evidence_detail"] = "FABRICATED_FAKE_PROOF"
    expect_fail("tampered_evidence_detail", m8)


def parse_tsv(path: Path) -> List[Dict[str, str]]:
    require(path.exists(), f"missing TSV ledger {path}")
    lines = path.read_text(encoding="utf-8").splitlines()
    require(bool(lines) and lines[0].split("\t") == HEADER, f"bad TSV header in {path}")
    rows: List[Dict[str, str]] = []
    for idx, ln in enumerate(lines[1:], start=2):
        parts = ln.split("\t")
        require(len(parts) == len(HEADER), f"line {idx}: {len(parts)} cols != {len(HEADER)}")
        rows.append(dict(zip(HEADER, parts)))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = ap.parse_args()

    check_verifier_hygiene()
    ref = find_reference()
    gh_pkl = ref / "upstream" / "analysis" / "funcstarts_ghidra_va.pkl"
    require(gh_pkl.exists(), f"missing frozen Ghidra starts pickle {gh_pkl}")
    with gh_pkl.open("rb") as f:
        ghidra_starts = set(pickle.load(f))
    require(len(ghidra_starts) == EXPECTED_GHIDRA_STARTS, f"Ghidra starts {len(ghidra_starts)} != {EXPECTED_GHIDRA_STARTS}")

    elf = LinuxBinary(ref / "game" / "libgraphwarrust.so")
    xplat = CrossPlatformIndex(ref)
    rows = build_and_verify_rows(elf, xplat, ghidra_starts)

    if args.write:
        validate_ledger_rows(rows, rows, xplat)
        TSV_PATH.write_text(render_tsv(rows), encoding="utf-8")
        print(f"Wrote {TSV_PATH} ({len(rows)} off-denominator rows verified)")
        return 0

    disk_rows = parse_tsv(TSV_PATH)
    validate_ledger_rows(disk_rows, rows, xplat)
    require(TSV_PATH.read_text(encoding="utf-8") == render_tsv(rows), "TSV byte content differs")
    run_negative_tests(rows, xplat)

    by_st = dict(sorted(collections.Counter(r["subtask"] for r in rows).items()))
    by_sc = dict(sorted(collections.Counter(r["identity_scope"] for r in rows).items()))
    by_gr = dict(sorted(collections.Counter(r["evidence_grade"] for r in rows).items()))
    print(f"PASS: 177 off-denominator FDEs verified ({by_st}), scopes={by_sc}, grades={by_gr}, 8/8 negative tests + AST hygiene OK")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VerificationError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
