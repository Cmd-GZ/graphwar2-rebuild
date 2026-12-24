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
import csv
import hashlib
import re
import struct
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

HERE = Path(__file__).resolve().parent
RE_ROOT = HERE.parent
REPO_ROOT = RE_ROOT.parent
OUT_TSV = RE_ROOT / "fixtures" / "unknown_b_std.tsv"
LINUX_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"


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


@dataclass(frozen=True)
class TargetSpec:
    addr: int
    fde_size: int
    verdict: str
    cls: str
    sub: str
    kind: str
    inner_certainty: str
    concrete_symbol: str
    owner_or_caller: str
    evidence_grade: str
    evidence_detail: str
    family: str
    params: dict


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


def _rehash_spec(
    addr: int,
    fde_size: int,
    kv: str,
    hash_one: int,
    slots: list[int],
    callers: list[int],
    owner: str,
    stride: int,
    align: int,
    certainty: str = "unique",
    note: str = "",
) -> TargetSpec:
    sym = (
        f"<hashbrown::raw::RawTable<{kv}>>::reserve_rehash::<"
        f"hashbrown::map::make_hasher<{kv[1:-1]}, std::hash::random::RandomState>::{{closure#0}}>"
    )
    if certainty == "closed-icf":
        sym = f"<hashbrown::raw::RawTable<{kv}>>::reserve_rehash [2-slot closed-ICF]"
    detail = (
        f"hashbrown RawTable::reserve_rehash; FDE sz={hex(fde_size)}; "
        f"stride={stride}B align={align}B; hash_one={hex(hash_one)}; "
        f"GOT={','.join(hex(s) for s in slots)}; callers={','.join(hex(c) for c in callers)}; "
        f"calls prepare_resize/layout(0x91ad40)+alloc_shim(0x5280a0,0x528060)"
        + (f"; {note}" if note else "")
    )
    return TargetSpec(
        addr=addr,
        fde_size=fde_size,
        verdict="resolved",
        cls="na:std-mono",
        sub="spec-hash",
        kind="generic-monomorphization",
        inner_certainty=certainty,
        concrete_symbol=sym,
        owner_or_caller=owner,
        evidence_grade="观测",
        evidence_detail=detail,
        family="reserve_rehash",
        params={"hash_one": hash_one, "slots": slots, "callers": callers},
    )


def _rc_drop_spec(
    addr: int,
    fde_size: int,
    inner_ty: str,
    rcbox_size: int,
    slot: int,
    sub_callee: int,
    owner: str,
    note: str,
) -> TargetSpec:
    return TargetSpec(
        addr=addr,
        fde_size=fde_size,
        verdict="resolved",
        cls="na:std-mono",
        sub="spec-rc",
        kind="generic-monomorphization",
        inner_certainty="unique",
        concrete_symbol=f"<alloc::rc::Rc<core::cell::RefCell<{inner_ty}>>>::drop_slow",
        owner_or_caller=owner,
        evidence_grade="观测",
        evidence_detail=(
            f"alloc::rc::Rc::drop_slow; FDE sz={hex(fde_size)}; "
            f"non-atomic dec [rbx+8] + RcBox dealloc(size={hex(rcbox_size)}, align=8) via 0x528070; "
            f"GOT={hex(slot)}; sub_callee={hex(sub_callee)}; {note}"
        ),
        family="rc_drop_slow",
        params={"rcbox_size": rcbox_size, "slot": slot, "sub_callee": sub_callee},
    )


def _arc_drop_spec(
    addr: int,
    fde_size: int,
    inner_ty: str,
    arc_size: int,
    slots: list[int],
    certainty: str,
    owner: str,
    note: str,
) -> TargetSpec:
    return TargetSpec(
        addr=addr,
        fde_size=fde_size,
        verdict="resolved",
        cls="na:std-mono",
        sub="spec-rc",
        kind="generic-monomorphization",
        inner_certainty=certainty,
        concrete_symbol=f"<alloc::sync::Arc<{inner_ty}>>::drop_slow",
        owner_or_caller=owner,
        evidence_grade="观测",
        evidence_detail=(
            f"alloc::sync::Arc::drop_slow; FDE sz={hex(fde_size)}; "
            f"atomic lock dec [ptr+8] + ArcInner dealloc(size={hex(arc_size)}, align=8) via 0x528070; "
            f"GOT={','.join(hex(s) for s in slots)}; {note}"
        ),
        family="arc_drop_slow",
        params={"arc_size": arc_size, "slots": slots},
    )


def _rawvec_spec(
    addr: int,
    fde_size: int,
    inner_ty: str,
    elem_size: int,
    slots: list[int],
    certainty: str,
    owner: str,
    note: str,
) -> TargetSpec:
    return TargetSpec(
        addr=addr,
        fde_size=fde_size,
        verdict="resolved",
        cls="na:std-mono",
        sub="spec-std",
        kind="generic-monomorphization",
        inner_certainty=certainty,
        concrete_symbol=f"<alloc::raw_vec::RawVec<{inner_ty}>>::grow_one",
        owner_or_caller=owner,
        evidence_grade="观测",
        evidence_detail=(
            f"alloc::raw_vec::RawVec::grow_one; FDE sz={hex(fde_size)}; "
            f"MIN_NON_ZERO_CAP=4, align=8 (r8d=8), elem_size={hex(elem_size)} (r9d={hex(elem_size)}), "
            f"calls finish_grow=0x460fa0 & handle_error=0x91dd8c; "
            f"GOT={','.join(hex(s) for s in slots)} ({len(slots)} slot(s)); {note}"
        ),
        family="rawvec_grow_one",
        params={"elem_size": elem_size, "slots": slots},
    )


SPECS: list[TargetSpec] = [
    # --- Family F: String as fmt::Write (2) ---
    TargetSpec(
        0x39EF30, 0x10E, "resolved", "na:std-mono", "spec-fmt", "std-or-third-party", "unique",
        "<alloc::string::String as core::fmt::Write>::write_char",
        "vtable 0x952530+0x20 (slot 0x952550)",
        "观测",
        "FDE sz=0x10e; UTF-8 encode thresholds 0x80/0x800/0x10000, calls RawVec::reserve=0x461100; vtable 0x952530 (sz=0x18, align=8, +0x18=write_str 0x39f040, +0x20=write_char 0x39ef30); macOS x86_64 witness 0x3e060",
        "fmt_write_char", {"vtable_slot": 0x952550, "callee": 0x461100},
    ),
    TargetSpec(
        0x39F040, 0x6C, "resolved", "na:std-mono", "spec-fmt", "std-or-third-party", "unique",
        "<alloc::string::String as core::fmt::Write>::write_str",
        "vtable 0x952530+0x18 (slot 0x952548)",
        "观测",
        "FDE sz=0x6c; capacity check + memcpy@0x9ba638 / RawVec::reserve=0x461100, returns Ok(()) (xor eax,eax); vtable 0x952530+0x18; macOS x86_64 witness 0x3e1b0",
        "fmt_write_str", {"vtable_slot": 0x952548, "callee": 0x461100},
    ),
    # --- Family F: drop_in_place glues (7 here + 2 below) ---
    TargetSpec(
        0x3B76C0, 0x18E, "resolved", "na:other", "drop-glue", "generic-monomorphization", "unique",
        "core::ptr::drop_in_place<core::option::Option<graphwarrust::graphwar_game_server::GraphwarGameServer>>",
        "0x3b7dd0 (drop_in_place<RcInner<RefCell<GraphwarBackend>>>, drop slot 0)",
        "观测",
        "FDE sz=0x18e; sole caller 0x3b7dd0 (drop_in_place<RcInner<RefCell<GraphwarBackend>>>, sequential Option drops [0x3b76c0,0x3b7550,0x3b7920,0x3b7ac0]; macOS x86_64 0x117a00 / arm64 0x15bc88); niche check cmp dword[rdi],4 (None), drops Arc<Mutex<GameInfo>> via 0x43d6b0, Arc<Mutex<ConnectionState/bool>> via 0x43d1c0, and thread/channel handles; Windows witness 0x1801d9a70",
        "backend_opt_drop", {"callers": [0x3B7DD0], "callees": [0x402820, 0x403550, 0x43D6B0], "niche_imm": 4, "seq_idx": 0},
    ),
    TargetSpec(
        0x3B7920, 0x156, "resolved", "na:other", "drop-glue", "generic-monomorphization", "unique",
        "core::ptr::drop_in_place<core::option::Option<graphwarrust::graphwar_replay_player::GraphwarReplayPlayer>>",
        "0x3b7dd0 (drop_in_place<RcInner<RefCell<GraphwarBackend>>>, drop slot 2)",
        "观测",
        "FDE sz=0x156; sole caller 0x3b7dd0 (drop_in_place<RcInner<RefCell<GraphwarBackend>>>, sequential Option drops [0x3b76c0,0x3b7550,0x3b7920,0x3b7ac0]; macOS x86_64 0x117a00 / arm64 0x15bc88); niche check cmp dword[rdi],2 (None), loops stride 0x50 calling drop_in_place<GraphwarEvent>=0x3c9950 then deallocs Vec buffers via 0x528070; Windows witness 0x1801d9cd0",
        "backend_opt_drop", {"callers": [0x3B7DD0], "callees": [0x3C9950, 0x528070], "niche_imm": 2, "seq_idx": 2},
    ),
    TargetSpec(
        0x3BB1C0, 0xA, "resolved", "na:other", "drop-glue", "compiler-wrapper", "unique",
        "core::ptr::drop_in_place<core::result::Result<(), std::io::error::Error>>",
        "0x3b5290",
        "观测",
        "FDE sz=0xa (3 insns: test rdi,rdi; jne 0x3b8a90; ret); niche-optimized Result<(), io::Error> wrapper tail-jumping to by-value drop_in_place<std::io::error::Error>=0x3b8a90; sole caller 0x3b5290; Windows/Android witness",
        "niche_jmp", {"target": 0x3B8A90, "callers": [0x3B5290]},
    ),
    TargetSpec(
        0x3C8590, 0xB8, "resolved", "na:other", "drop-glue", "generic-monomorphization", "unique",
        "core::ptr::drop_in_place<[alloc::boxed::Box<dyn for<'a> core::ops::function::FnMut<(&'a mut graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager,), Output = ()>>]>",
        "0x3cd570;0x470840;0x472470;0x484270;0x497270",
        "观测",
        "FDE sz=0xb8; slice loop stride=0x10 (fat ptr {data,vtable}), calls vtable[0](data) then dealloc(data,vtable[1],vtable[2]) via 0x528070; closed 5-caller set in graphwar_game_state_manager (0x470840,0x472470) & its RawTable drop (0x484270); Windows witness 0x180122db0",
        "drop_glue", {"callers": [0x3CD570, 0x470840, 0x472470, 0x484270, 0x497270], "callees": [0x528070]},
    ),
    TargetSpec(
        0x3C9950, 0xD4, "resolved", "na:other", "drop-glue", "generic-monomorphization", "unique",
        "core::ptr::drop_in_place<graphwarrust::graphwar_event::GraphwarEvent>",
        "28 unique FDEs (61 direct calls, incl. 0x3b7920, 0x520620)",
        "观测",
        "FDE sz=0xd4; 69-entry jump table at 0x1be000 (cmp rax, 0x44; movsxd [rcx+rax*4]) matching GraphwarEvent discriminant set, freeing String/Vec payloads via 0x528070; Windows witness 0x1800eafb0",
        "drop_event", {"jtable": 0x1BE000, "min_callers": 25},
    ),
    TargetSpec(
        0x3C9A30, 0x4F, "resolved", "na:other", "drop-glue", "std-or-third-party", "unique",
        "core::ptr::drop_in_place<regex_automata::meta::wrappers::ReverseHybridCache>",
        "0x3ca020 (drop_in_place<regex_automata::meta::regex::Cache>)",
        "观测",
        "FDE sz=0x4f; sole caller 0x3ca020; checks Option/enum tag dword[rdi]==2, drops two consecutive 0x160-byte hybrid::dfa::Cache fields via 0x3c8e70 (at +0 and +0x160)",
        "drop_glue", {"callers": [0x3CA020], "callees": [0x3C8E70]},
    ),
    TargetSpec(
        0x3CA020, 0x1D9, "resolved", "na:other", "drop-glue", "std-or-third-party", "unique",
        "core::ptr::drop_in_place<regex_automata::meta::regex::Cache>",
        "0x3c7cb0 (regex-automata pool.rs);0x3cc7c0",
        "观测",
        "FDE sz=0x1d9; closed 2-caller set: 0x3c7cb0 (anchored to regex-automata-0.4.7/src/util/pool.rs:769,606,619,350) & 0x3cc7c0; drops Arc at +0x440 (0x7a2950), sub-cache at +0x448 (0x3c9a80), ReverseHybridCache (0x3c9a30), and Vec buffers; Windows witness 0x1804cde10",
        "drop_glue", {"callers": [0x3C7CB0, 0x3CC7C0], "callees": [0x3C9A30, 0x3C9A80, 0x7A2950]},
    ),
    # --- Family F: #[derive(Clone)] (2) ---
    TargetSpec(
        0x3E8FD0, 0x7B, "resolved", "na:other", "macro-derive", "macro-derive", "closed-icf",
        "<graphwarrust::graphwar_event::NewConnectionRequestEvent | VersionInfoEvent as core::clone::Clone>::clone",
        "0x3e8a60 (<GraphwarEvent as Clone>::clone: JT[4] @ 0x3e8bba & JT[65] @ 0x3e8acc)",
        "观测",
        "FDE sz=0x7b; sole caller 0x3e8a60 at 2 jump-table arms in JT 0x1bf2a0: JT[4] (NewConnectionRequestEvent{major_version,minor_version} @ 0x3e8bba) and JT[65] (VersionInfoEvent{version,system} @ 0x3e8acc); clones two String fields (+0,+0x18; 0x30B) via <String as Clone>::clone=0x91e260 with unwind dealloc 0x528070; 2-type closed-ICF",
        "derive_clone", {"callers": [0x3E8A60], "clone_fn": 0x91E260},
    ),
    TargetSpec(
        0x3E9050, 0xA0, "resolved", "na:other", "macro-derive", "macro-derive", "unique",
        "<graphwarrust::graphwar_event::FunctionInfoEvent as core::clone::Clone>::clone",
        "0x3e8a60 (<GraphwarEvent as Clone>::clone: JT[35])",
        "观测",
        "FDE sz=0xa0; sole caller 0x3e8a60 (1 site, JT[35]); clones String at +0, niche-checked Option<String> at +0x18 (niche 0x8000000000000000), copies u32 owner_id at +0x30 (total 0x38B) via 0x91e260; matches FunctionInfoEvent & macOS witness 0x57a00",
        "derive_clone", {"callers": [0x3E8A60], "clone_fn": 0x91E260},
    ),
    # --- Family F: godot_core Button::inherits::<Node> (1) ---
    TargetSpec(
        0x3ED810, 0x75, "resolved", "na:gdext-glue", "godot-core", "std-or-third-party", "unique",
        "<godot_core::gen::classes::button::re_export::Button as godot_core::obj::traits::GodotClass>::inherits::<godot_core::gen::classes::node::re_export::Node>",
        "0x4de210 (<GraphwarButton as GodotClass>::inherits::<Node>)",
        "观测",
        "FDE sz=0x75; sole caller 0x4de210; walks cached u16 ClassId getters Button(0x8aa930)->BaseButton(0x89bad0)->Control(0x890850)->CanvasItem(0x8b0bd0) comparing against Node(0x8aa900), tail-jumping to 0x47fcf0 (CanvasItem->Node->Object); NOT a game method",
        "godot_inherits", {"callers": [0x4DE210], "callees": [0x8AA930, 0x8AA900, 0x89BAD0, 0x890850, 0x8B0BD0, 0x47FCF0]},
    ),
    # --- Family F: core::slice::sort u32 (3) ---
    TargetSpec(
        0x41AE60, 0x69B, "resolved", "na:std-mono", "spec-sort", "generic-monomorphization", "unique",
        "core::slice::sort::shared::smallsort::small_sort_network::<u32, <u32 as core::cmp::PartialOrd>::lt>",
        "0x47f0e0 (quicksort::<u32>)",
        "观测",
        "FDE sz=0x69b; sole caller 0x47f0e0; cmp rsi,2 / cmp rsi,0x20 / cmp r13,0x12 / cmp rdx,0xc sorting network on 4-byte u32 elements; macOS x86_64 witness 0x2c850",
        "sort_u32", {"callers": [0x47F0E0], "slots": []},
    ),
    # --- Family E: 5 Arc::drop_slow ---
    _arc_drop_spec(
        0x43D1C0, 0x21,
        "std::sync::poison::mutex::Mutex<T> [T=ConnectionState | bool | <=8B no-drop]",
        0x18, [0x9BAB68, 0x9BB210, 0x9BB950], "partial",
        "13 FDEs (23 sites, incl. 0x3b76c0, 0x438880, 0x524520)",
        "no inner drop; 3 Linux GOT slots ICF-shared across <=8B no-drop ArcInner (macOS 0xc2e50 2x ICF: Mutex<ConnectionState> & Mutex<bool>, plus 3rd slot)",
    ),
    _arc_drop_spec(
        0x43D320, 0x57,
        "std::sync::poison::mutex::Mutex<graphwarrust::graphwar_team_manager::GraphwarTeamData>",
        0x48, [0x9BB9F8], "unique",
        "8 FDEs (15 sites, incl. 0x470eb0 graphwar_game_state_manager.rs, 0x479520 graphwar_computer_player_manager.rs)",
        "drops single stride-8 RawTable at +0x18/+0x20 (align=0x10) matching GraphwarTeamData{teams: HashMap<u32, GraphwarTeam>} (16+8+48=0x48B); macOS 0xc29c0",
    ),
    _arc_drop_spec(
        0x43D410, 0x3F,
        "std::sync::poison::mutex::Mutex<graphwarrust::graphwar_obstacle_manager::GraphwarObstacleData>",
        0x30, [0x9BB258], "unique",
        "8 FDEs (14 sites, incl. 0x3ee190 obstacle_drawer.rs, 0x51eb90 graphwar_function_evolutionator.rs)",
        "drops align-1 Vec<u8> buffer at +0x18/+0x20 matching GraphwarObstacleData (16+8+24=0x30B); macOS 0xc2ce0",
    ),
    _arc_drop_spec(
        0x43D450, 0x35,
        "std::sync::poison::mutex::Mutex<core::option::Option<std::net::tcp::TcpStream>>",
        0x20, [0x9BB948], "unique",
        "6 FDEs (incl. 0x438880 graphwar_client_connection_handler.rs, 0x524520)",
        "checks fd dword[rbx+0x18] != -1 and calls libc close@0x9ba980 before ArcInner dealloc(0x20, 8); macOS 0xc2770",
    ),
    _arc_drop_spec(
        0x43D6B0, 0x3F,
        "std::sync::poison::mutex::Mutex<graphwarrust::graphwar_game_info::GameInfo>",
        0x60, [0x9BAB60], "unique",
        "8 FDEs (16 sites, incl. 0x3b76c0 Option<GraphwarGameServer>, 0x4500c0 graphwar_game_server.rs)",
        "drops align-1 String field at +0x18/+0x20 before ArcInner dealloc(0x60, 8) matching GameInfo (16+8+72=0x60B); macOS 0xc2850",
    ),
    # --- Family F: core::slice::sort u32 (continued) ---
    TargetSpec(
        0x4603F0, 0xC2, "resolved", "na:std-mono", "spec-sort", "generic-monomorphization", "unique",
        "core::slice::sort::shared::pivot::median3_rec::<u32, <u32 as core::cmp::PartialOrd>::lt>",
        "0x47f0e0 (quicksort::<u32>);0x4603f0 (self-recursive)",
        "观测",
        "FDE sz=0xc2; recursive ninther pivot selection (shr rcx, 3; 3 recursive calls to 0x4603f0) on 4-byte u32 slices; called by 0x47f0e0; macOS x86_64 witness 0x17a690",
        "sort_u32", {"callers": [0x4603F0, 0x47F0E0], "slots": []},
    ),
    TargetSpec(
        0x460860, 0x159, "resolved", "na:std-mono", "spec-sort", "generic-monomorphization", "unique",
        "core::slice::sort::unstable::ipnsort::<u32, <u32 as core::cmp::PartialOrd>::lt>",
        "0x3d6d70 (GOT 0x9baf50)",
        "观测",
        "FDE sz=0x159; ascending/descending run detector on 4-byte u32 slice, computes ancestor_limit=2*ilog2(len) (bsr; xor 0x3f; add; xor 0x7e) and tail-jumps to quicksort=0x47f0e0; sole caller 0x3d6d70; macOS x86_64 witness 0xdda70",
        "sort_u32", {"callers": [0x3D6D70], "slots": [0x9BAF50]},
    ),
    # --- Family D: 6 RawVec::grow_one ---
    _rawvec_spec(
        0x460A60, 0x64,
        "graphwarrust::graphwar_event::GraphwarEvent",
        0x48, [0x9BAEF0], "unique",
        "6 FDEs (13 sites, incl. 0x5097f0 VecDeque<GraphwarEvent>::grow)",
        "macOS 0x594e30 (1x unique)",
    ),
    _rawvec_spec(
        0x460AD0, 0x64,
        "T [4-slot closed-ICF: Gd<GraphwarButton> | EffectAudioData | (Vector2D<f64>, f64) | (clap_builder::Str, bool)]",
        0x18, [0x9BAA08, 0x9BABD0, 0x9BB2A0, 0x9BBDD0], "closed-icf",
        "7 FDEs (14 sites)",
        "4 Linux GOT slots matching macOS 0x594d50 4x ICF for (size=24B, align=8B)",
    ),
    _rawvec_spec(
        0x460B40, 0x64,
        "T [2-slot closed-ICF: EffectParticle | graphwar_function_evolutionator::FunctionResult]",
        0x30, [0x9BBDD8, 0x9BBE60], "closed-icf",
        "3 FDEs (10 sites: 0x4ea690, 0x51b440, 0x51d080)",
        "2 Linux GOT slots matching macOS 0x594dc0 2x ICF for (size=48B, align=8B)",
    ),
    _rawvec_spec(
        0x460BB0, 0x64,
        "godot_core::registry::shard::ClassShard",
        0x78, [0x9BAAF0], "unique",
        "36 GodotClass registration FDEs across all 12 #[derive(GodotClass)] structs",
        "1 Linux GOT slot matching macOS 0x595060 (1x unique, size=120B/0x78, align=8B)",
    ),
    _rawvec_spec(
        0x460C20, 0x64,
        "T [5-slot ICF: Vector2D<f64> | Box<dyn FnMut(...)> | Gd<Button> | FunctionToken | CString]",
        0x10, [0x9BA7F0, 0x9BAA18, 0x9BACA0, 0x9BBE48, 0x9BBE50], "partial",
        "20 FDEs (68 sites)",
        "5 Linux GOT slots ICF-shared across (size=16B, align=8B) types (macOS 0x594c00 6x ICF)",
    ),
    _rawvec_spec(
        0x460C90, 0x64,
        "T [3-slot closed-ICF: graphwar_shot_calculator::FunctionResult | GraphwarShotResult | function_history_recorder::FunctionData]",
        0x20, [0x9BACC8, 0x9BACD8, 0x9BB278], "closed-icf",
        "2 FDEs (8 sites: 0x3c2bc0, 0x3f0e40)",
        "3 Linux GOT slots matching macOS 0x594ff0 3x ICF for (size=32B, align=8B)",
    ),
    # --- Family F: 2 RawTable::drop ---
    TargetSpec(
        0x4846D0, 0x16B, "resolved", "na:std-mono", "spec-hash", "generic-monomorphization", "closed-icf",
        "<hashbrown::raw::RawTable<(K, godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>)> as core::ops::drop::Drop>::drop [7-type closed-ICF: FunctionMode|AxisMode|TimeMode|TurnMode|ChatTextures|ViewFunctionMode|bool]",
        "0x3b8300;0x4c9190 (GraphwarTextureLoader::new);0x526d80",
        "观测",
        "FDE sz=0x16b; SwissTable pmovmskb/not loop with group step -0x180 (stride=0x18=24B, align=8B), dropping Gd<Texture2D> refcount; closed 3-caller set (45 calls); macOS 0x0aad30 exact 7x ICF",
        "rawtable_drop", {"callers": [0x3B8300, 0x4C9190, 0x526D80], "step_imm": -0x180},
    ),
    TargetSpec(
        0x484D40, 0xD6, "resolved", "na:std-mono", "spec-hash", "generic-monomorphization", "unique",
        "<hashbrown::raw::RawTable<(u32, graphwarrust::graphwar_computer_player_manager::BotData)> as core::ops::drop::Drop>::drop",
        "0x47cfc0;0x525a30 (Rc<RefCell<GraphwarComputerPlayerManager>>::drop_slow)",
        "观测",
        "FDE sz=0xd6; SwissTable pmovmskb/not/tzcnt loop with imul stride=0x78 (120B, group step -0x780), calling drop_in_place<BotData>=0x480820 and dealloc 0x528070; closed 2-caller set; macOS 0xac560 (1x unique)",
        "rawtable_drop", {"callers": [0x47CFC0, 0x525A30], "imul_stride": 0x78},
    ),
    # --- Family A: 19 hashbrown RawTable::reserve_rehash ---
    _rehash_spec(
        0x4872E0, 0x5FB,
        "(graphwarrust::graphwar_turn_manager::TurnMode, godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>)",
        0x47E020, [0x9BBA90], [0x43E930],
        "0x43e930 <- 0x4c9190 (GraphwarTextureLoader::new: turns_sequential/turns_simultaneous.svg)",
        24, 8, note="macOS 0x585c20 (1x unique)",
    ),
    _rehash_spec(
        0x487EC0, 0x714,
        "(alloc::string::String, graphwarrust::graphwar_level_manager::LevelData)",
        0x47E320, [0x9BBB78], [0x442AA0],
        "0x442aa0 <- 0x4ad380 (graphwar_level_manager)",
        88, 8, note="imul 88; campaign level text strings in 0x4ad380",
    ),
    _rehash_spec(
        0x488BE0, 0x5FB,
        "(graphwarrust::graphwar_play_screen_control::ViewFunctionMode, godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>)",
        0x47E020, [0x9BBAC8], [0x43FB50],
        "0x43fb50 <- 0x4c9190 (GraphwarTextureLoader::new: view_recent_functions/view_all_functions.svg)",
        24, 8, note="macOS 0x5873c0 (1x unique)",
    ),
    _rehash_spec(
        0x48A390, 0x5FB,
        "(graphwarrust::graphwar_mode_manager::TimeMode, godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>)",
        0x47DD60, [0x9BBAD8], [0x43FEE0],
        "0x43fee0 <- 0x4c9190 (GraphwarTextureLoader::new: turn_30s..turn_inf.svg)",
        24, 8, note="macOS 0x585050 (1x unique)",
    ),
    _rehash_spec(
        0x48A990, 0x6D4,
        "(u32, graphwarrust::graphwar_computer_player_manager::SoldierBotData)",
        0x47DEC0, [0x9BBA80], [0x43E500],
        "0x43e500 <- 0x4785f0 (src/graphwar_computer_player_manager.rs:221)",
        88, 8, note="imul 88; macOS 0x5901d0 (1x unique)",
    ),
    _rehash_spec(
        0x48BD70, 0x696,
        "(core::net::socket_addr::SocketAddr, godot_core::obj::gd::Gd<godot_core::gen::classes::control::re_export::Control>)",
        0x47EBE0, [0x9BBA58], [0x43DC10],
        "0x43dc10 <- 0x4f90b0 (src/graphwar_lan_vbox.rs:167)",
        48, 8, note="macOS 0x589320 (1x unique)",
    ),
    _rehash_spec(
        0x48D030, 0x57C,
        "(godot_core::meta::class_id::ClassId, ())",
        0x47EDE0, [0x9BBB80], [0x442E10],
        "0x442e10 <- 0x449fa0..0x44a930 (godot-core/src/obj/raw_gd.rs:60)",
        2, 2, note="u16 hash_one=0x47ede0; macOS 0x58ae10 (1x unique)",
    ),
    _rehash_spec(
        0x48D5B0, 0x78F,
        "(core::net::socket_addr::SocketAddr, graphwarrust::graphwar_lan_broadcaster_v6::LanGameInfoInt)",
        0x47EBE0, [0x9BBA98], [0x43EB20],
        "0x43eb20 <- 0x457790 (src/graphwar_lan_broadcaster_v6.rs:86)",
        120, 8, note="imul 120",
    ),
    _rehash_spec(
        0x48DD40, 0x5FB,
        "(bool, godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>)",
        0x47EF40, [0x9BBB70], [0x4428B0],
        "0x4428b0 <- 0x4c9190 (GraphwarTextureLoader::new: view_names/hide_names/mute/unmute.svg)",
        24, 8, note="macOS 0x58b370 (1x unique)",
    ),
    _rehash_spec(
        0x48E340, 0x5DD,
        "(u32, alloc::string::String)",
        0x47DEC0, [0x9BBA70], [0x43E180],
        "0x43e180 <- 0x468a50..0x468c70 (graphwar_graphics_manager.rs:78) & 0x519350 (graphwar_name_manager.rs:57)",
        32, 8, note="macOS 0x5914b0 (1x unique)",
    ),
    _rehash_spec(
        0x48FBA0, 0x754,
        "(core::net::socket_addr::SocketAddr, graphwarrust::graphwar_game_info::GameInfo)",
        0x47EBE0, [0x9BBAA0], [0x43EF70],
        "0x43ef70 <- 0x4588d0 (src/graphwar_server_broker_handler.rs:98)",
        104, 8, note="imul 104",
    ),
    _rehash_spec(
        0x490300, 0x66D,
        "(core::mem::Discriminant<graphwarrust::graphwar_event::GraphwarEvent>, std::collections::hash::map::HashMap<u32, alloc::boxed::Box<dyn for<'a> core::ops::function::FnMut<(&'a graphwarrust::graphwar_event::GraphwarEvent,), Output = ()>>>)",
        0x47E5F0, [0x9BAF00], [0x3D38F0],
        "0x3d38f0 (src/graphwar_event_handler.rs:396,407,454)",
        56, 8, note="imul 56; macOS 0x583e20 (1x unique)",
    ),
    _rehash_spec(
        0x490FB0, 0x67E,
        "(alloc::string::String, godot_core::obj::gd::Gd<CanvasItem | Control>)",
        0x47E320, [0x9BBB28, 0x9BBB30], [0x441670, 0x441980],
        "0x441670 <- 0x3a2e10 (GraphwarRootNode::ready); 0x441980 <- 0x4c6f40 (GraphwarReplayScreenControl)",
        40, 8, certainty="closed-icf",
        note="2 Linux GOT slots for identical 40B (String, Gd<T>) layouts: (String, Gd<CanvasItem>) & (String, Gd<Control>); macOS 0x588600 (2x ICF)",
    ),
    _rehash_spec(
        0x491D50, 0x5FB,
        "(graphwarrust::graphwar_texture_loader::ChatTextures, godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>)",
        0x47EA80, [0x9BBB60], [0x4424D0],
        "0x4424d0 <- 0x4c9190 (GraphwarTextureLoader::new: no_chat/view_chat/no_chat_new_chat.svg)",
        24, 8, note="macOS 0x586200 (1x unique)",
    ),
    _rehash_spec(
        0x492FD0, 0x5FB,
        "(graphwarrust::graphwar_mode_manager::AxisMode, godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>)",
        0x47DC00, [0x9BBAB8], [0x43F7C0],
        "0x43f7c0 <- 0x4c9190 (GraphwarTextureLoader::new: axis_option_0..3.svg)",
        24, 8, note="macOS 0x584a70 (1x unique)",
    ),
    _rehash_spec(
        0x495430, 0x5FB,
        "(u32, alloc::boxed::Box<dyn for<'a> core::ops::function::FnMut<(&'a graphwarrust::graphwar_event::GraphwarEvent,), Output = ()>>)",
        0x47DEC0, [0x9BBA68], [0x43DFC0],
        "0x43dfc0 <- 0x3d38f0 (src/graphwar_event_handler.rs)",
        24, 8, note="stride=24B (u32 + fat Box)",
    ),
    _rehash_spec(
        0x495A30, 0x5D6,
        "(graphwarrust::graphwar_path_calculator::V32, ())",
        0x47E750, [0x9BBB50], [0x4421A0],
        "0x4421a0 <- 0x467530 (src/graphwar_path_calculator.rs:59,60,66,105)",
        8, 4, note="macOS 0x586de0 (1x unique)",
    ),
    _rehash_spec(
        0x496010, 0x62F,
        "(graphwarrust::graphwar_path_calculator::V32, u32)",
        0x47E750, [0x9BBAD0], [0x43FD40],
        "0x43fd40 <- 0x467530 (src/graphwar_path_calculator.rs)",
        12, 4, note="macOS 0x5867e0 (1x unique)",
    ),
    _rehash_spec(
        0x496C20, 0x5B4,
        "(u32, graphwarrust::graphwar_color_manager::GraphwarColor)",
        0x47DEC0, [0x9BBA88], [0x43E770],
        "0x43e770 <- 0x3e2830 (graphwar_game_state_manager.rs) & 0x464d10 (graphwar_color_manager.rs:92,99)",
        8, 4, note="macOS 0x58e9f0 (1x unique)",
    ),
    # --- Family F: TLS Key::try_initialize (CGU copy 1), hound::Error drop, Result<GraphwarEvent, serde_json::Error> drop, VecDeque::grow ---
    TargetSpec(
        0x4D8700, 0x3F, "resolved", "na:std-mono", "spec-tls", "std-or-third-party", "unique",
        "std::sys::thread_local::fast_local::Key<core::cell::Cell<(u64, u64)>>::try_initialize [graphwarrust CGU]",
        "0x3c7330;0x3e6260;0x45e360;0x47b5b0;0x4af7e0;0x500580 (RandomState::KEYS::__getit)",
        "观测",
        "FDE sz=0x3f; checks init flag byte[rdi+0x10]==0, calls std::sys::random::hashmap_random_keys=0x907bc0 (fills 16B random), writes (k0,k1) and sets byte[rax+0x10]=1; byte-identical logic to godot_core CGU copy 0x8dbd20",
        "tls_init", {"callee": 0x907BC0, "min_callers": 6},
    ),
    TargetSpec(
        0x4DA4D0, 0x10, "resolved", "na:other", "drop-glue", "std-or-third-party", "unique",
        "core::ptr::drop_in_place<hound::Error>",
        "vtable 0x95f910 (caller 0x4bf550 src/graphwar_audio_control.rs:245,269)",
        "观测",
        "FDE sz=0x10 (5 insns: cmp qword[rdi],0; je +3; ret; add rdi,8; jmp 0x4da5d0); vtable 0x95f910 (sz=0x18, align=8, +0x18 fmt=0x4d87e0 with 'IoError'/'FormatError'/'TooWide'/'Unsupported'/'InvalidSampleFormat'/'UnfinishedSample'); tail-jumps to drop_in_place<std::io::error::Error>=0x4da5d0",
        "hound_drop", {"vtable_slot": 0x95F910, "target": 0x4DA5D0, "fmt_fn": 0x4D87E0},
    ),
    TargetSpec(
        0x5091F0, 0x8C, "resolved", "na:other", "drop-glue", "generic-monomorphization", "unique",
        "core::ptr::drop_in_place<core::result::Result<graphwarrust::graphwar_event::GraphwarEvent, serde_json::error::Error>>",
        "0x5041b0",
        "观测",
        "FDE sz=0x8c; sole caller 0x5041b0 (2 sites: normal + unwind); compares qword[rdi] against Err discriminant 0x800000000000004a (if != tail-jmps to drop_in_place<GraphwarEvent>=0x5093f0; if == drops Box<serde_json::error::ErrorImpl> of size 0x28 via 0x528070); Windows witness 0x1801aedb0",
        "result_event_drop", {"callers": [0x5041B0], "ok_drop": 0x5093F0, "err_tag": 0x800000000000004A},
    ),
    TargetSpec(
        0x5097F0, 0x9B, "resolved", "na:std-mono", "spec-std", "generic-monomorphization", "unique",
        "<alloc::collections::vec_deque::VecDeque<graphwarrust::graphwar_event::GraphwarEvent>>::grow",
        "0x3d3410;0x3d3530;0x3d61a0;0x509760 (GOT 0x9baee8)",
        "观测",
        "FDE sz=0x9b; calls RawVec<GraphwarEvent>::grow_one=0x460a60 then ring-buffer wraparound memmove with elem_size=0x48 (rcx*9*8); 4 callers; macOS x86_64 witness 0x10edb0 (1x unique)",
        "vecdeque_grow", {"grow_one": 0x460A60, "slot": 0x9BAEE8},
    ),
    # --- Family C: 10 Rc<RefCell<T>>::drop_slow ---
    _rc_drop_spec(
        0x524520, 0x132,
        "graphwarrust::graphwar_client_connection_handler::GraphwarClientConnectionHandler",
        0x88, 0x9BAE78, 0x43D450,
        "10 FDEs (20 sites, incl. 0x4d3180 graphwar_game_client.rs:152)",
        "unique RcBox=0x88; drops Arc<Mutex<Option<TcpStream>>>=0x43d450, Arc<Mutex<ConnectionState/bool>>=0x43d1c0, Rc<RefCell<GraphwarEventQueue>>=0x5248a0; macOS 0x85200",
    ),
    _rc_drop_spec(
        0x5248A0, 0x51,
        "graphwarrust::graphwar_event_queue::GraphwarEventQueue",
        0x58, 0x9BAB38, 0x520620,
        "89 FDEs (113 sites across all managers)",
        "RcBox=0x58; calls 0x520620 (drops VecDeque<GraphwarEvent> calling 0x3c9950 in head/tail loops); macOS 0x83ae0",
    ),
    _rc_drop_spec(
        0x524920, 0x375,
        "graphwarrust::graphwar_graphics_manager::GraphwarGraphicsManager",
        0xC0, 0x9BAEA8, 0x484840,
        "13 FDEs (33 sites, incl. 0x469390 src/graphwar_graphics_manager.rs:38)",
        "unique RcBox=0xc0; drops RawTable<(u32, String)>=0x484840 & Rc<RefCell<GraphwarEventQueue>>=0x5248a0; macOS 0x84db0",
    ),
    _rc_drop_spec(
        0x525050, 0x1A7,
        "graphwarrust::graphwar_name_manager::GraphwarNameManager",
        0x60, 0x9BAE70, 0x484840,
        "10 FDEs (20 sites, incl. 0x3d1580, 0x46a2b0)",
        "RcBox=0x60; drops RawTable<(u32, String)>=0x484840 (names) & Rc<RefCell<GraphwarEventQueue>>=0x5248a0; macOS 0x83cd0",
    ),
    _rc_drop_spec(
        0x525410, 0x117,
        "graphwarrust::graphwar_module_container::GraphwarModuleContainer",
        0x48, 0x9BAB40, 0x526CF0,
        "26 FDEs (52 sites, incl. 0x46c5a0 src/graphwar_module_container.rs:30)",
        "RcBox=0x48; inlined SwissTable pmovmskb loop dropping (TypeId, Rc<dyn Any>) entries via 0x526cf0; macOS 0x84e00",
    ),
    _rc_drop_spec(
        0x525830, 0x1FE,
        "graphwarrust::graphwar_obstacle_manager::GraphwarObstacleManager",
        0x68, 0x9BABA8, 0x43D410,
        "26 FDEs (58 sites, incl. 0x465a70 src/graphwar_level_generator.rs:244)",
        "unique RcBox=0x68; drops Arc<Mutex<GraphwarObstacleData>>=0x43d410 & Rc<RefCell<GraphwarEventQueue>>=0x5248a0; macOS 0x84f30",
    ),
    _rc_drop_spec(
        0x525A30, 0x198,
        "graphwarrust::graphwar_computer_player_manager::GraphwarComputerPlayerManager",
        0x60, 0x9BAE80, 0x484D40,
        "10 FDEs (19 sites, incl. 0x47a720 src/graphwar_computer_player_manager.rs:84)",
        "RcBox=0x60; drops RawTable<(u32, BotData)>=0x484d40 & BotData=0x480820; macOS 0x851b0",
    ),
    _rc_drop_spec(
        0x526390, 0x1AE,
        "graphwarrust::graphwar_life_manager::GraphwarLifeManager",
        0x60, 0x9BAE88, 0x43D380,
        "15 FDEs (31 sites, incl. 0x470b70 src/graphwar_game_state_manager.rs:607)",
        "RcBox=0x60; drops Arc<Mutex<GraphwarLifeData>>=0x43d380 (0x78B dual-map) & RawTable<(u32, Vec<u32>)>=0x4845d0 (pending_deaths); macOS 0x83c30",
    ),
    _rc_drop_spec(
        0x526540, 0x322,
        "graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager",
        0x140, 0x9BA940, 0x484270,
        "33 FDEs (128 sites, incl. 0x3a5760 src/graphwar_root_node.rs:635)",
        "unique RcBox=0x140; drops RawTable<(u32, Vec<Box<dyn FnMut(&mut GraphwarGameStateManager)>>)>=0x484270 & Rc<RefCell<GraphwarEventQueue>>=0x5248a0; macOS 0x84fd0",
    ),
    _rc_drop_spec(
        0x527650, 0xE7,
        "graphwarrust::graphwar_effect_manager::GraphwarEffectManager",
        0x60, 0x9BAED8, 0x484940,
        "7 FDEs (15 sites, incl. 0x4e2f80 src/effect_drawer.rs:509, 0x472470/0x476a20 graphwar_game_state_manager.rs)",
        "RcBox=0x60; drops stride-32B no-drop RawTable<(u32, EffectState)>=0x484940 & Rc<RefCell<GraphwarEventQueue>>=0x5248a0; macOS 0x84530",
    ),
    # --- Family B: 3 rustc allocator shims ---
    TargetSpec(
        0x528060, 0x5, "resolved", "na:std-mono", "spec-std", "compiler-wrapper", "n/a",
        "__rustc::__rust_alloc",
        "1188 unique FDE callers (GOT 0x9ba630)",
        "观测",
        "FDE sz=0x5 (1 insn: jmp 0x8f35c0 -> std::sys::alloc::unix::System::alloc -> malloc/posix_memalign); GOT=0x9ba630; macOS 0x1963c0",
        "alloc_shim", {"mnemonic": "jmp", "target": 0x8F35C0, "slot": 0x9BA630},
    ),
    TargetSpec(
        0x528080, 0x5, "resolved", "na:std-mono", "spec-std", "compiler-wrapper", "n/a",
        "__rustc::__rust_realloc",
        "50 unique FDE callers (GOT 0x9bad90)",
        "观测",
        "FDE sz=0x5 (1 insn: jmp 0x8f3630 -> std::sys::alloc::unix::System::realloc); GOT=0x9bad90; macOS 0x1963e0",
        "alloc_shim", {"mnemonic": "jmp", "target": 0x8F3630, "slot": 0x9BAD90},
    ),
    TargetSpec(
        0x5280A0, 0x1, "resolved", "na:std-mono", "spec-std", "compiler-wrapper", "n/a",
        "__rustc::__rust_no_alloc_shim_is_unstable_v2",
        "1228 unique FDE callers (GOT 0x9ba628)",
        "观测",
        "FDE sz=0x1 (1 insn: ret / 0xc3); rustc allocator stability marker shim called before __rust_alloc; GOT=0x9ba628; macOS 0x196400",
        "alloc_shim", {"mnemonic": "ret", "target": None, "slot": 0x9BA628},
    ),
    # --- Family F: godot_core ClassId::fmt & TLS CGU copy 2 ---
    TargetSpec(
        0x8C54D0, 0xAC, "resolved", "na:gdext-glue", "godot-core", "std-or-third-party", "unique",
        "<godot_core::meta::class_id::ClassId as core::fmt::Debug>::fmt",
        "0x47ac70;0x8c13e0 (GOT 0x9bbf08)",
        "观测",
        "FDE sz=0xac; calls 0x8bc210 (anchored to godot-core/src/meta/class_id.rs:336:22), formats .rodata literal 'ClassId(none)' (0x29fc08, 13B) or 'ClassId({})' (0x1a7784); macOS x86_64 witness 0x512810",
        "classid_fmt", {"rodata_va": 0x29FC08, "rodata_bytes": b"ClassId(none)", "callee": 0x8BC210, "slot": 0x9BBF08},
    ),
    TargetSpec(
        0x8DBD20, 0x3F, "resolved", "na:std-mono", "spec-tls", "std-or-third-party", "unique",
        "std::sys::thread_local::fast_local::Key<core::cell::Cell<(u64, u64)>>::try_initialize [godot_core CGU]",
        "0x8d6e70 (RandomState::KEYS::__getit in godot_core CGU)",
        "观测",
        "FDE sz=0x3f; checks init flag byte[rdi+0x10]==0, calls std::sys::random::hashmap_random_keys=0x907bc0, writes (k0,k1) and sets byte[rax+0x10]=1; byte-identical logic to graphwarrust CGU copy 0x4d8700",
        "tls_init", {"callee": 0x907BC0, "min_callers": 1},
    ),
]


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
    elf: ElfImage, spec: TargetSpec, callers_map: dict[int, set[int]]
) -> str:
    assert spec.kind in VALID_KINDS, f"{hex(spec.addr)}: invalid kind {spec.kind}"
    assert spec.evidence_grade in VALID_GRADES, f"{hex(spec.addr)}: invalid grade"
    assert spec.inner_certainty in VALID_CERTAINTY, f"{hex(spec.addr)}: invalid certainty"
    assert spec.addr in elf.fdes, f"{hex(spec.addr)}: not an FDE start"
    actual_sz = elf.fdes[spec.addr] - spec.addr
    assert actual_sz == spec.fde_size, (
        f"{hex(spec.addr)}: FDE size mismatch got {hex(actual_sz)} expected {hex(spec.fde_size)}"
    )

    code, insns = elf.disasm_fde(spec.addr)
    sha16 = hashlib.sha256(code).hexdigest()[:16]
    callees = _extract_callees(elf, spec.addr, insns)
    callers = callers_map.get(spec.addr, set())
    slots = sorted(elf.slots_by_target.get(spec.addr, []))
    p = spec.params

    if spec.family == "reserve_rehash":
        for req in (0x91AD40, 0x5280A0, 0x528060, p["hash_one"]):
            assert req in callees, f"{hex(spec.addr)}: missing callee {hex(req)}"
        assert slots == sorted(p["slots"]), (
            f"{hex(spec.addr)}: GOT slots {slots} != {p['slots']}"
        )
        assert callers == set(p["callers"]), (
            f"{hex(spec.addr)}: callers {sorted(map(hex, callers))} != {sorted(map(hex, p['callers']))}"
        )
    elif spec.family == "alloc_shim":
        assert slots == [p["slot"]], (
            f"{hex(spec.addr)}: alloc_shim GOT slots {[hex(s) for s in slots]} != [{hex(p['slot'])}]"
        )
        assert len(insns) == 1 and insns[0].mnemonic == p["mnemonic"], (
            f"{hex(spec.addr)}: unexpected shim insns"
        )
        if p["target"] is not None:
            assert insns[0].operands[0].imm == p["target"], (
                f"{hex(spec.addr)}: shim target mismatch"
            )
    elif spec.family == "rc_drop_slow":
        assert slots == [p["slot"]], (
            f"{hex(spec.addr)}: Rc GOT slots {[hex(s) for s in slots]} != [{hex(p['slot'])}]"
        )
        assert p["sub_callee"] in callees, (
            f"{hex(spec.addr)}: missing sub_callee {hex(p['sub_callee'])}"
        )
        assert any(i.mnemonic == "dec" and "rbx + 8" in i.op_str for i in insns), (
            f"{hex(spec.addr)}: missing non-atomic RcBox weak dec"
        )
        sz_hex = hex(p["rcbox_size"])
        assert any(
            i.mnemonic == "mov" and i.op_str in (f"esi, {sz_hex}", f"esi, {p['rcbox_size']}")
            for i in insns
        ), f"{hex(spec.addr)}: missing RcBox dealloc size {sz_hex}"
    elif spec.family == "arc_drop_slow":
        assert slots == sorted(p["slots"]), f"{hex(spec.addr)}: Arc GOT slots mismatch"
        assert any("lock dec" in f"{i.mnemonic} {i.op_str}" for i in insns), (
            f"{hex(spec.addr)}: missing atomic lock dec"
        )
        sz_hex = hex(p["arc_size"])
        assert any(
            i.mnemonic == "mov" and i.op_str in (f"esi, {sz_hex}", f"esi, {p['arc_size']}")
            for i in insns
        ), f"{hex(spec.addr)}: missing ArcInner size {sz_hex}"
    elif spec.family == "rawvec_grow_one":
        assert slots == sorted(p["slots"]), f"{hex(spec.addr)}: RawVec GOT slots mismatch"
        assert 0x460FA0 in callees and 0x91DD8C in callees, (
            f"{hex(spec.addr)}: missing finish_grow/handle_error"
        )
        assert any(i.mnemonic == "mov" and i.op_str == "r8d, 8" for i in insns)
        es = hex(p["elem_size"])
        assert any(
            i.mnemonic == "mov" and i.op_str in (f"r9d, {es}", f"r9d, {p['elem_size']}")
            for i in insns
        ), f"{hex(spec.addr)}: missing elem_size {es}"
    elif spec.family == "fmt_write_char":
        assert slots == [p["vtable_slot"]]
        assert p["callee"] in callees
        assert any(i.mnemonic == "cmp" and "0x10000" in i.op_str for i in insns)
    elif spec.family == "fmt_write_str":
        assert slots == [p["vtable_slot"]]
        assert p["callee"] in callees
    elif spec.family == "backend_opt_drop":
        assert slots == [], f"{hex(spec.addr)}: expected 0 reloc slots, got {slots}"
        assert callers == set(p["callers"]), (
            f"{hex(spec.addr)}: callers {sorted(map(hex, callers))} != {sorted(map(hex, p['callers']))}"
        )
        for c in p["callees"]:
            assert c in callees, f"{hex(spec.addr)}: missing callee {hex(c)}"
        # Verify exact Option<T> niche discriminant at entry (`cmp dword ptr [rdi], <niche_imm>`)
        niche = p["niche_imm"]
        assert any(
            i.mnemonic == "cmp" and i.op_str == f"dword ptr [rdi], {niche}"
            for i in insns[:12]
        ), f"{hex(spec.addr)}: missing niche check cmp dword ptr [rdi], {niche}"
        # Verify sequential drop-call order inside 0x3b7dd0 (drop_in_place<RcInner<RefCell<GraphwarBackend>>>)
        _, p_insns = elf.disasm_fde(0x3B7DD0)
        seq_expected = [0x3B76C0, 0x3B7550, 0x3B7920, 0x3B7AC0]
        seq_seen: list[int] = []
        for pi in p_insns:
            if pi.mnemonic == "call" and pi.operands and pi.operands[0].type == X86_OP_IMM:
                dst = pi.operands[0].imm
                if dst in seq_expected and dst not in seq_seen:
                    seq_seen.append(dst)
        assert seq_seen == seq_expected, (
            f"0x3b7dd0 Option drop sequence {[hex(x) for x in seq_seen]} != {[hex(x) for x in seq_expected]}"
        )
        assert seq_seen[p["seq_idx"]] == spec.addr, (
            f"{hex(spec.addr)}: expected at 0x3b7dd0 seq_idx={p['seq_idx']}, got {hex(seq_seen[p['seq_idx']])}"
        )
    elif spec.family == "drop_glue":
        assert slots == [], f"{hex(spec.addr)}: expected 0 reloc slots, got {slots}"
        assert callers == set(p["callers"]), (
            f"{hex(spec.addr)}: callers {sorted(map(hex, callers))} != {sorted(map(hex, p['callers']))}"
        )
        for c in p["callees"]:
            assert c in callees, f"{hex(spec.addr)}: missing callee {hex(c)}"
    elif spec.family == "niche_jmp":
        assert slots == []
        assert callers == set(p["callers"])
        assert any(
            i.mnemonic == "jne" and i.operands and i.operands[0].imm == p["target"]
            for i in insns
        )
    elif spec.family == "drop_event":
        assert slots == []
        assert len(callers) >= p["min_callers"]
        assert any(
            i.mnemonic == "lea"
            and len(i.operands) == 2
            and i.operands[1].type == X86_OP_MEM
            and i.operands[1].mem.base == X86_REG_RIP
            and i.address + i.size + i.operands[1].mem.disp == p["jtable"]
            for i in insns
        )
    elif spec.family == "derive_clone":
        assert slots == []
        assert callers == set(p["callers"])
        assert p["clone_fn"] in callees
    elif spec.family == "godot_inherits":
        assert slots == []
        assert callers == set(p["callers"])
        for c in p["callees"]:
            assert c in callees, f"{hex(spec.addr)}: missing ClassId getter {hex(c)}"
    elif spec.family == "sort_u32":
        assert slots == sorted(p["slots"])
        assert callers == set(p["callers"])
    elif spec.family == "rawtable_drop":
        assert slots == []
        assert callers == set(p["callers"])
        assert any(i.mnemonic == "pmovmskb" for i in insns)
        if "imul_stride" in p:
            assert any(
                i.mnemonic == "imul"
                and len(i.operands) == 3
                and i.operands[2].imm == p["imul_stride"]
                for i in insns
            )
    elif spec.family == "tls_init":
        assert slots == []
        assert p["callee"] in callees
        assert len(callers) >= p["min_callers"]
        assert any(i.mnemonic == "cmp" and "byte ptr [rdi + 0x10], 0" in i.op_str for i in insns)
    elif spec.family == "hound_drop":
        assert slots == [p["vtable_slot"]]
        assert elf.rel_by_slot.get(p["vtable_slot"] + 0x18) == p["fmt_fn"]
        assert p["target"] in callees
        assert b"IoError" in elf.read_va(0x1C3AB4, 32)
    elif spec.family == "result_event_drop":
        assert slots == []
        assert callers == set(p["callers"])
        assert p["ok_drop"] in callees
        assert any(
            i.mnemonic == "movabs"
            and (i.operands[1].imm & 0xFFFFFFFFFFFFFFFF) == p["err_tag"]
            for i in insns
        )
    elif spec.family == "vecdeque_grow":
        assert slots == [p["slot"]]
        assert p["grow_one"] in callees
    elif spec.family == "classid_fmt":
        assert slots == [p["slot"]]
        assert p["callee"] in callees
        assert elf.read_va(p["rodata_va"], len(p["rodata_bytes"])) == p["rodata_bytes"]
    else:
        raise ValueError(f"unknown family {spec.family}")

    return sha16


def run_negative_tests(elf: ElfImage, callers_map: dict[int, set[int]]) -> None:
    """Confirm verifier rejects mutated FDE size, hash_one, RawVec elem_size, and alloc_shim GOT slot."""
    base = SPECS[0]
    bad_size = TargetSpec(**{**base.__dict__, "fde_size": base.fde_size + 1})
    try:
        verify_one(elf, bad_size, callers_map)
        raise RuntimeError("negative test failed: bad FDE size was accepted")
    except AssertionError:
        pass

    rehash = next(s for s in SPECS if s.family == "reserve_rehash")
    bad_hash = TargetSpec(
        **{**rehash.__dict__, "params": {**rehash.params, "hash_one": 0x47DEAD}}
    )
    try:
        verify_one(elf, bad_hash, callers_map)
        raise RuntimeError("negative test failed: bad hash_one was accepted")
    except AssertionError:
        pass

    rv = next(s for s in SPECS if s.family == "rawvec_grow_one")
    bad_rv = TargetSpec(
        **{**rv.__dict__, "params": {**rv.params, "elem_size": rv.params["elem_size"] + 8}}
    )
    try:
        verify_one(elf, bad_rv, callers_map)
        raise RuntimeError("negative test failed: bad RawVec elem_size was accepted")
    except AssertionError:
        pass

    shim = next(s for s in SPECS if s.family == "alloc_shim")
    bad_shim = TargetSpec(
        **{**shim.__dict__, "params": {**shim.params, "slot": 0x9BA598}}
    )
    try:
        verify_one(elf, bad_shim, callers_map)
        raise RuntimeError("negative test failed: wrong alloc_shim GOT slot was accepted")
    except AssertionError:
        pass

    # Negative test: swapping 0x3b76c0 <-> 0x3b7920 (niche 4 vs 2 & 0x3b7dd0 drop slot 0 vs 2) must fail
    s_srv = next(s for s in SPECS if s.addr == 0x3B76C0)
    s_rep = next(s for s in SPECS if s.addr == 0x3B7920)
    for swapped in (
        TargetSpec(**{**s_srv.__dict__, "params": s_rep.params}),
        TargetSpec(**{**s_rep.__dict__, "params": s_srv.params}),
    ):
        try:
            verify_one(elf, swapped, callers_map)
            raise RuntimeError(f"negative test failed: swapped {hex(swapped.addr)} was accepted")
        except AssertionError:
            pass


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
    assert elf.sha256 == LINUX_SHA256, f"Linux .so sha256 mismatch: {elf.sha256}"

    # Positive relocation scanner controls
    assert elf.rel_by_slot.get(0x9BA5A0) == 0x528070, "positive control 0x9ba5a0->0x528070 failed"
    assert elf.rel_by_slot.get(0x9BBA58) == 0x48BD70, "positive control 0x9bba58->0x48bd70 failed"

    # Embedded frozen 66/66 address parity (+ optional external TSV check)
    spec_addrs = tuple(s.addr for s in SPECS)
    assert len(FROZEN_ADDRS) == 66 and spec_addrs == FROZEN_ADDRS, "spec/FROZEN_ADDRS mismatch"
    ext_tsv = args.frozen_tsv
    if ext_tsv is None:
        cand = main_repo / ".agent-work" / "handoff" / "task_b_std.tsv"
        if cand.exists():
            ext_tsv = cand
    if ext_tsv is not None:
        with ext_tsv.open() as f:
            ext_addrs = tuple(int(r["addr"], 16) for r in csv.DictReader(f, delimiter="\t"))
        assert ext_addrs == FROZEN_ADDRS, f"external frozen TSV mismatch: {ext_tsv}"

    callers_map = elf.scan_callers(set(spec_addrs))

    rows: list[dict[str, str]] = []
    for spec in SPECS:
        sha16 = verify_one(elf, spec, callers_map)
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

    run_negative_tests(elf, callers_map)

    if args.write:
        OUT_TSV.parent.mkdir(parents=True, exist_ok=True)
        with OUT_TSV.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=TSV_FIELDS, delimiter="\t", lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        print(f"Wrote {len(rows)} verified rows to {OUT_TSV}")

    if args.check:
        assert OUT_TSV.exists(), f"missing {OUT_TSV}; run with --write first"
        with OUT_TSV.open() as f:
            disk_rows = list(csv.DictReader(f, delimiter="\t"))
        assert disk_rows == rows, f"{OUT_TSV} is out of date with binary-verified rows"

    by_kind = Counter(r["kind"] for r in rows)
    by_cls = Counter(r["cls"] for r in rows)
    by_cert = Counter(r["inner_certainty"] for r in rows)
    by_grade = Counter(r["evidence_grade"] for r in rows)
    print(f"OK: 66/66 binary-verified (6 negative tests passed; sha256={elf.sha256[:16]})")
    print(f"  by kind:            {dict(by_kind)}")
    print(f"  by cls:             {dict(by_cls)}")
    print(f"  by inner_certainty: {dict(by_cert)}")
    print(f"  by evidence_grade:  {dict(by_grade)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
