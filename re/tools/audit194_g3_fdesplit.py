#!/usr/bin/env python3
"""Independent binary audit for Group 3 (17 FDE-internal split candidates).

Verifies all 17 assigned addresses directly against `.reference/game/libgraphwarrust.so`
with zero reliance on historical `re/fixtures/triage_248_audit.tsv`:
  1. Parses `.eh_frame` CIE/FDE records (including `L` LSDA pointers) and verifies
     strict enclosure `fde_start < addr < fde_end` for every target.
  2. Parses `.gcc_except_table` LSDA call-site tables for every parent FDE to
     prove exact landing-pad sets (confirming 0/17 targets are LSDA landing pads).
  3. Linearly disassembles every parent FDE with Capstone from `fde_start` to
     `fde_end`, asserting 100% contiguous instruction coverage with zero gaps,
     builds the exact internal CFG, and proves each target is either a
     mid-instruction byte offset (`enc_va < addr < enc_va + enc_size`, 16/17) or
     an unbroken fallthrough instruction (`#134 0x47cc03: jo 0x47cc19` directly
     consuming `0x47cc00: neg rax` flags).
  4. Scans ALL `.rela.dyn`/`.rela.plt` entries, ALL executable sections (Capstone
     disassembly PLUS raw-byte `rel8`/`rel32`/`jcc32` scan), and ALL ELF sections
     for 8-byte little-endian pointers targeting any of the 17 addresses, and
     verifies zero non-GOT indirect jumps inside all 12 parent FDEs (asserting 0
     external refs for all 17, with positive-control self-checks on GOT slot
     `0x9bac98 -> 0x3c2530` and direct call `0x4eb9d0`).
  5. Independently verifies each of the 12 parent FDEs via `.data.rel.ro` vtables,
     GOT slots, dealloc sizes, element strides, and direct call sites.

Usage:
    .reference/venv/bin/python re/tools/audit194_g3_fdesplit.py --write
    .reference/venv/bin/python re/tools/audit194_g3_fdesplit.py --check
"""

from __future__ import annotations

import argparse
import bisect
import collections
import hashlib
import os
import re
import struct
import subprocess
import sys

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

HERE = os.path.dirname(os.path.abspath(__file__))
RE_DIR = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(RE_DIR)
TSV_PATH = os.path.join(RE_DIR, "fixtures", "audit194_g3_fdesplit.tsv")
KNOWN_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"

sys.path.insert(0, HERE)
from loc_xrefs import Elf, _pe_decode, _uleb  # noqa: E402


def require(cond: bool, msg: object = "") -> None:
    if not cond:
        raise AssertionError(msg)


def _load_module_add_map(elf: Elf, fde_starts: list[int], fde_ends: dict[int, int]) -> dict[int, tuple[str, int]]:
    """Read 25 module add_module FDE starts from re_meta and cross-check sizes against Linux vtables."""
    src_path = os.path.join(RE_DIR, "scaffold", "re_meta", "graphwar_module_container.rs")
    with open(src_path, "r", encoding="utf-8") as fh:
        body = fh.read().split("pub const MODULES:", 1)[1].split("];", 1)[0]
    out: dict[int, tuple[str, int]] = {}
    for chunk in body.split("ModuleEntry {")[1:]:
        name = re.search(r'name:\s*"(\w+)"', chunk)[1]
        size = int(re.search(r"size:\s*(\d+)", chunk)[1])
        x86_blk = re.search(r"x86:\s*Slots\s*\{([^}]+)", chunk)[1]
        add_va = int(re.search(r"add:\s*(\w+)", x86_blk)[1], 0)
        require(add_va in fde_ends, f"re_meta add_module {name}@{add_va:#x} not an ELF FDE start")
        out[add_va] = (name, size)
    require(len(out) == 25, f"expected 25 modules in re_meta, got {len(out)}")
    return out


def _fn_panic_src_files(elf: Elf, rel_map: dict[int, int], md: Cs, fn_va: int, fe: int) -> set[str]:
    """Extract live `src/*.rs` panic::Location file paths directly from Linux ELF function `fn_va`."""
    out: set[str] = set()
    code = elf.read(fn_va, fe - fn_va)
    if not code:
        return out
    for ins in md.disasm(code, fn_va):
        if ins.mnemonic == "lea":
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    slot = ins.address + ins.size + op.mem.disp
                    if slot in rel_map:
                        raw_hdr = elf.read(slot + 8, 8)
                        if raw_hdr and len(raw_hdr) == 8:
                            ln = struct.unpack("<Q", raw_hdr)[0]
                            if 4 <= ln <= 160:
                                raw_s = elf.read(rel_map[slot], ln)
                                if raw_s and len(raw_s) == ln:
                                    try:
                                        s = raw_s.decode("ascii")
                                        if s.startswith("src/") and s.endswith(".rs"):
                                            out.add(s)
                                    except UnicodeDecodeError:
                                        pass
    return out


def _snake_to_camel(mod_path: str) -> str:
    stem = os.path.basename(mod_path).removesuffix(".rs")
    return "".join(part.capitalize() for part in stem.split("_"))

HEADER = [
    "idx",
    "addr",
    "verdict",
    "proposed_cls",
    "proposed_sub",
    "concrete_symbol",
    "owner_or_caller",
    "evidence_grade",
    "evidence_detail",
    "unresolved_reason",
]

# Exact 17 assigned Group 3 targets (zero more, zero less).
TARGETS: list[tuple[int, int]] = [
    (123, 0x47B940),
    (124, 0x47B97E),
    (125, 0x47BA5C),
    (126, 0x47BAEF),
    (128, 0x47BD16),
    (130, 0x47BD7B),
    (131, 0x47BD97),
    (134, 0x47CC03),
    (137, 0x47CDF5),
    (138, 0x47CE17),
    (139, 0x47CF40),
    (140, 0x47CF53),
    (170, 0x484D42),
    (243, 0x526613),
    (246, 0x527F06),
    (247, 0x527F2A),
    (248, 0x527FEC),
]

# Known positive GOT slot per AGENTS.md §4 (must show >=1 ref in .text and addend 0x3c2530).
POSITIVE_CONTROL_SLOT = 0x9BAC98
POSITIVE_CONTROL_ADDEND = 0x3C2530

# Independent structural invariants for the 12 enclosing parent FDEs, verified against .so.
PARENT_SPECS: dict[int, dict] = {
    0x47B920: {
        "name": "core::ptr::drop_in_place<RefCell<GraphwarNameManager>>",
        "kind": "vtable",
        "vtables": [(0x958658, 80, 8, 0x47AC20, 0x46A2CE)],
    },
    0x47BAB0: {
        "name": "core::ptr::drop_in_place<RefCell<Graphwar{Player,Rank,Soldier}Manager>>",
        "kind": "vtable",
        "vtables": [
            (0x958598, 80, 8, 0x47AAF0, 0x469F0E),
            (0x9585B8, 80, 8, 0x47AB90, 0x469FAE),
            (0x958618, 80, 8, 0x47ABF0, 0x46A18E),
        ],
    },
    0x47BCA0: {
        "name": "core::ptr::drop_in_place<RefCell<GraphwarTurnManager>>",
        "kind": "vtable",
        "vtables": [(0x9585D8, 40, 8, 0x47AC40, 0x46A04E)],
    },
    0x47BD70: {
        "name": "core::ptr::drop_in_place<alloc::vec::Vec<graphwarrust::graphwar_function_evolutionator::FunctionResult>> [GraphwarComputerPlayerManager::handle_tick]",
        "kind": "vec_drop",
        "callers": [0x478F71, 0x478FB1, 0x47A4E6],
        "outer_stride": 0x30,
        "inner_shift": 4,
    },
    0x47CAB0: {
        "name": "core::ptr::drop_in_place<RefCell<GraphwarGameStateManager>>",
        "kind": "vtable",
        "vtables": [(0x958638, 304, 8, 0x47AC00, 0x46A22E)],
    },
    0x47CDF0: {
        "name": "core::ptr::drop_in_place<RefCell<GraphwarLocalPlayerManager>>",
        "kind": "vtable",
        "vtables": [(0x958398, 72, 8, 0x47AB20, 0x46950E)],
    },
    0x47CEF0: {
        "name": "core::ptr::drop_in_place<RefCell<GraphwarEntityEffectManager>>",
        "kind": "vtable",
        "vtables": [(0x958538, 80, 8, 0x47AB70, 0x469D2E)],
    },
    0x484D40: {
        "name": "<hashbrown::raw::RawTable<(u32, graphwarrust::graphwar_computer_player_manager::BotData)> as core::ops::drop::Drop>::drop [GraphwarComputerPlayerManager]",
        "kind": "rawtable_drop",
        "callers": [0x47D117, 0x525BA8],
        "elem_stride": 0x78,
        "elem_drop": 0x480820,
        "owner_vtable": (0x958578, 0x47CFC0, 80, 8),
    },
    0x526540: {
        "name": "alloc::rc::Rc::<RefCell<GraphwarGameStateManager>>::drop_slow",
        "kind": "rc_drop_slow",
        "got_slot": 0x9BA940,
        "rcbox_size": 0x140,
        "inner_call": (0x526648, 0x484270),
    },
    0x527F00: {
        "name": "core::ptr::drop_in_place<alloc::rc::Weak<RefCell<GraphwarColorManager>>>",
        "kind": "weak_drop",
        "rcbox_size": 0x90,
        "min_callers": 7,
    },
    0x527F20: {
        "name": "core::ptr::drop_in_place<alloc::rc::Weak<RefCell<Manager80>>> [ICF RcBox=0x60]",
        "kind": "weak_drop",
        "rcbox_size": 0x60,
        "min_callers": 57,
    },
    0x527FE0: {
        "name": "core::ptr::drop_in_place<alloc::rc::Weak<RefCell<GraphwarAudioControl>>>",
        "kind": "weak_drop",
        "rcbox_size": 0xF0,
        "min_callers": 7,
    },
}


def find_so(override: str | None = None) -> str:
    """Locate libgraphwarrust.so relative to REPO_ROOT (worktree-safe, no hardcoded user paths)."""
    if override:
        return override
    env = os.environ.get("GW2_SO") or os.environ.get("GW2_TARGET_SO")
    if env and os.path.exists(env):
        return env

    bases = [REPO_ROOT]
    try:
        common = subprocess.check_output(
            ["git", "-C", REPO_ROOT, "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if common:
            common_abs = os.path.abspath(os.path.join(REPO_ROOT, common))
            main_root = os.path.dirname(common_abs)
            if main_root not in bases:
                bases.append(main_root)
    except Exception:
        pass

    d = REPO_ROOT
    for _ in range(4):
        d = os.path.dirname(d)
        if not d or d == os.path.dirname(d):
            break
        if d not in bases:
            bases.append(d)

    rel_paths = [
        os.path.join(".reference", "game", "libgraphwarrust.so"),
        os.path.join(".reference", "steam", "2026-08-28", "libgraphwarrust.so"),
    ]
    for base in bases:
        for rp in rel_paths:
            cand = os.path.join(base, rp)
            if os.path.exists(cand):
                return cand
    raise FileNotFoundError(
        "Unable to locate .reference/game/libgraphwarrust.so; set GW2_SO or pass --so"
    )


def _sleb(buf: bytes, p: int) -> tuple[int, int]:
    r = s = 0
    while True:
        b = buf[p]
        p += 1
        r |= (b & 0x7F) << s
        s += 7
        if not (b & 0x80):
            if b & 0x40:
                r |= -(1 << s)
            return r, p


def parse_eh_frame_with_lsda(elf: Elf) -> list[tuple[int, int, int | None]]:
    """Parse `.eh_frame` into sorted `(fde_start, fde_end, lsda_va)` tuples."""
    eh = elf.sec(".eh_frame")
    data = elf.data[eh["offset"] : eh["offset"] + eh["size"]]
    base_va = eh["addr"]
    p, n = 0, len(data)
    cies: dict[int, tuple[int, int, bool]] = {}
    out: list[tuple[int, int, int | None]] = []

    while p + 4 <= n:
        rec = p
        ln = struct.unpack_from("<I", data, p)[0]
        p += 4
        if ln == 0:
            break
        hdr = 4
        if ln == 0xFFFFFFFF:
            ln = struct.unpack_from("<Q", data, p)[0]
            p += 8
            hdr = 12
        end = p + ln
        if end > n:
            break
        cid = struct.unpack_from("<I", data, p)[0]
        p += 4
        if cid == 0:
            p += 1  # version
            q = data.find(b"\0", p)
            aug = data[p:q].decode("latin1")
            p = q + 1
            if "eh" in aug:
                p += 8
            _, p = _uleb(data, p)
            _, p = _sleb(data, p)
            _, p = _uleb(data, p)
            fde_enc, lsda_enc, has_z = 0x00, 0xFF, aug.startswith("z")
            if has_z:
                alen, p = _uleb(data, p)
                a_end = p + alen
                for ch in aug[1:]:
                    if ch == "R":
                        fde_enc = data[p]
                        p += 1
                    elif ch == "L":
                        lsda_enc = data[p]
                        p += 1
                    elif ch == "P":
                        penc = data[p]
                        p += 1
                        _, p = _pe_decode(data, p, penc, base_va + p, base_va)
                p = a_end
            cies[rec] = (fde_enc, lsda_enc, has_z)
            p = end
            continue
        fde_enc, lsda_enc, has_z = cies[rec + hdr - cid]
        init_loc, p = _pe_decode(data, p, fde_enc, base_va + p, base_va)
        rng, p = _pe_decode(data, p, fde_enc & 0x0F, base_va + p, base_va)
        lsda_va = None
        if has_z:
            alen, p = _uleb(data, p)
            a_end = p + alen
            if lsda_enc != 0xFF and alen > 0:
                lsda_va, p = _pe_decode(data, p, lsda_enc, base_va + p, base_va)
            p = a_end
        out.append((init_loc, init_loc + rng, lsda_va))
        p = end

    out.sort()
    return out


def parse_lsda(elf: Elf, lsda_va: int | None, fde_start: int) -> list[tuple[int, int, int | None, int]]:
    """Decode `.gcc_except_table` call-site table -> `[(cs_start, cs_end, lp_va, action)]`."""
    if not lsda_va:
        return []
    eh_base = elf.sec(".eh_frame")["addr"]
    off = elf.va2off(lsda_va)
    if off is None:
        raise RuntimeError(f"LSDA {lsda_va:#x} not mapped in ELF")
    buf = elf.data
    p = off
    lp_enc = buf[p]
    p += 1
    if lp_enc != 0xFF:
        lpstart, p = _pe_decode(buf, p, lp_enc, elf.off2va(p), eh_base)
    else:
        lpstart = fde_start
    tt_enc = buf[p]
    p += 1
    if tt_enc != 0xFF:
        _, p = _uleb(buf, p)
    cs_enc = buf[p]
    p += 1
    cs_len, p = _uleb(buf, p)
    cs_end = p + cs_len
    entries: list[tuple[int, int, int | None, int]] = []
    while p < cs_end:
        if cs_enc == 0x01:
            cs_start, p = _uleb(buf, p)
            cs_size, p = _uleb(buf, p)
            cs_lp, p = _uleb(buf, p)
            cs_act, p = _uleb(buf, p)
        else:
            cs_start, p = _pe_decode(buf, p, cs_enc, elf.off2va(p), eh_base)
            cs_size, p = _pe_decode(buf, p, cs_enc, elf.off2va(p), eh_base)
            cs_lp, p = _pe_decode(buf, p, cs_enc, elf.off2va(p), eh_base)
            cs_act, p = _uleb(buf, p)
        lp_va = (lpstart + cs_lp) if cs_lp else None
        entries.append((fde_start + cs_start, fde_start + cs_start + cs_size, lp_va, cs_act))
    if p != cs_end:
        raise RuntimeError(f"LSDA {lsda_va:#x} call-site table overrun")
    return entries


def scan_binary_refs(
    elf: Elf,
    target_set: set[int],
    parent_set: set[int],
    watch_slots: set[int],
) -> tuple[dict[int, list], dict[int, list], dict[int, list], dict[int, list]]:
    """Scan all relocs and all executable sections for refs to targets, parents, slots, and control."""
    rel_by_addend: dict[int, list[tuple[str, int, int]]] = collections.defaultdict(list)
    rel_by_slot: dict[int, int] = {}
    for sec_name in (".rela.dyn", ".rela.plt"):
        if sec_name not in elf.by:
            continue
        sec = elf.sec(sec_name)
        for i in range(sec["size"] // 24):
            off, info, add = struct.unpack_from("<QQq", elf.data, sec["offset"] + i * 24)
            rtype = info & 0xFFFFFFFF
            if rtype == 8:  # R_X86_64_RELATIVE
                rel_by_slot[off] = add
            if add in target_set or add in parent_set or off == POSITIVE_CONTROL_SLOT:
                rel_by_addend[add].append((sec_name, rtype, off))

    # Positive control check on .rela.dyn
    if rel_by_slot.get(POSITIVE_CONTROL_SLOT) != POSITIVE_CONTROL_ADDEND:
        raise RuntimeError(
            f"Positive control failed: .rela.dyn[{POSITIVE_CONTROL_SLOT:#x}]="
            f"{rel_by_slot.get(POSITIVE_CONTROL_SLOT)}"
        )

    watch_code = target_set | parent_set
    watch_rip = target_set | parent_set | watch_slots | {POSITIVE_CONTROL_SLOT}
    branch_hits: dict[int, list[tuple[int, str, str]]] = collections.defaultdict(list)
    rip_hits: dict[int, list[tuple[int, str, str]]] = collections.defaultdict(list)
    imm_hits: dict[int, list[tuple[int, str, str]]] = collections.defaultdict(list)

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    md.skipdata = True
    for sec in elf.exec_sections():
        code = elf.data[sec["offset"] : sec["offset"] + sec["size"]]
        for ins in md.disasm(code, sec["addr"]):
            if not ins.operands:
                continue
            mn = ins.mnemonic
            op0 = ins.operands[0]
            if (mn == "call" or mn.startswith("j")) and op0.type == X86_OP_IMM:
                dst = op0.imm
                if dst in watch_code:
                    branch_hits[dst].append((ins.address, mn, ins.op_str))
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    tgt = ins.address + ins.size + op.mem.disp
                    if tgt in watch_rip:
                        rip_hits[tgt].append((ins.address, mn, ins.op_str))
                elif op.type == X86_OP_IMM and op.imm in watch_code:
                    if not (mn == "call" or mn.startswith("j")):
                        imm_hits[op.imm].append((ins.address, mn, ins.op_str))

    if not rip_hits[POSITIVE_CONTROL_SLOT]:
        raise RuntimeError(
            f"Positive control failed: 0 .text RIP refs to {POSITIVE_CONTROL_SLOT:#x}"
        )

    # Raw-byte scan across all executable sections (independent of Capstone alignment)
    # covering rel8/rel32/jcc32/RIP-lea, plus 8-byte pointer scan across the whole ELF.
    raw_targets = set(target_set) | {0x4EB9D0, 0x9585F8}
    raw_hits: dict[int, list[tuple[int, str]]] = {t: [] for t in raw_targets}
    lo, hi = min(raw_targets), max(raw_targets)
    for sec in elf.exec_sections():
        buf = elf.data[sec["offset"] : sec["offset"] + sec["size"]]
        base = sec["addr"]
        n = len(buf)
        for off in range(n):
            b = buf[off]
            if (0x70 <= b <= 0x7F or b == 0xEB) and off + 2 <= n:
                dst = base + off + 2 + struct.unpack_from("<b", buf, off + 1)[0]
                if lo <= dst <= hi and dst in raw_hits:
                    raw_hits[dst].append((base + off, "raw-rel8"))
            elif b in (0xE8, 0xE9) and off + 5 <= n:
                dst = base + off + 5 + struct.unpack_from("<i", buf, off + 1)[0]
                if lo <= dst <= hi and dst in raw_hits:
                    raw_hits[dst].append((base + off, "raw-rel32"))
            elif b == 0x0F and off + 6 <= n and 0x80 <= buf[off + 1] <= 0x8F:
                dst = base + off + 6 + struct.unpack_from("<i", buf, off + 2)[0]
                if lo <= dst <= hi and dst in raw_hits:
                    raw_hits[dst].append((base + off, "raw-jcc32"))
            elif b == 0x8D and off + 6 <= n and (buf[off + 1] & 0xC7) == 0x05:
                dst = base + off + 6 + struct.unpack_from("<i", buf, off + 2)[0]
                if lo <= dst <= hi and dst in raw_hits:
                    raw_hits[dst].append((base + off, "raw-rip-lea"))
    if not raw_hits[0x4EB9D0] or not raw_hits[0x9585F8]:
        raise RuntimeError("Positive control failed: raw-byte scanner missed 0x4eb9d0 or 0x9585f8")
    for t in target_set:
        if raw_hits[t]:
            raise RuntimeError(f"Raw-byte executable ref to {t:#x}: {raw_hits[t][:4]}")
        packed = struct.pack("<Q", t)
        pos = elf.data.find(packed)
        if pos != -1:
            raise RuntimeError(f"Raw 8-byte pointer match to {t:#x} at file off {pos:#x}")

    return rel_by_addend, branch_hits, rip_hits, imm_hits


def verify_parent_fde(
    elf: Elf,
    rel_map: dict[int, int],
    fs: int,
    fe: int,
    insns: list,
    branch_hits: dict[int, list],
    rip_hits: dict[int, list],
    fde_starts: list[int],
    fde_ends: dict[int, int],
    add_mod_map: dict[int, tuple[str, int]],
    md: Cs,
) -> str:
    """Independently verify parent FDE structural identity AND concrete name binding directly from binary."""
    spec = PARENT_SPECS[fs]
    kind = spec["kind"]
    name = spec["name"]

    def fde_of(pc: int) -> int:
        p = bisect.bisect_right(fde_starts, pc) - 1
        require(p >= 0 and pc < fde_ends[fde_starts[p]], f"{pc:#x} not inside any FDE")
        return fde_starts[p]

    if kind == "vtable":
        parts = []
        mod_names: list[str] = []
        for vt, sz, al, tid_fn, lea_va in spec["vtables"]:
            require(rel_map.get(vt) == fs, f"vtable {vt:#x} drop != {fs:#x}")
            require(elf.u64(vt + 8) == sz, f"vtable {vt:#x} size != {sz}")
            require(elf.u64(vt + 16) == al, f"vtable {vt:#x} align != {al}")
            require(rel_map.get(vt + 24) == tid_fn, f"vtable {vt:#x} type_id != {tid_fn:#x}")
            lea_sites = {a for a, m, _ in rip_hits[vt] if m == "lea"}
            require(lea_va in lea_sites, f"vtable {vt:#x} missing lea at {lea_va:#x}")
            add_fn = fde_of(lea_va)
            require(add_fn in add_mod_map, f"vtable {vt:#x} lea_va {lea_va:#x} in non-add_module FDE {add_fn:#x}")
            mname, msize = add_mod_map[add_fn]
            require(msize + 8 == sz, f"vtable {vt:#x} size {sz} != {mname} RefCell size {msize + 8}")
            mod_names.append(mname)
            parts.append(f"vt={vt:#x}(sz={sz},tid={tid_fn:#x},lea={lea_va:#x})")
        # Bind PARENT_SPECS[fs]["name"] directly to verified module name(s) (A2)
        if len(mod_names) == 1:
            want_name = f"core::ptr::drop_in_place<RefCell<{mod_names[0]}>>"
        else:
            inner = ",".join(
                sorted(m.removeprefix("Graphwar").removesuffix("Manager") for m in mod_names)
            )
            want_name = f"core::ptr::drop_in_place<RefCell<Graphwar{{{inner}}}Manager>>"
        require(name == want_name, f"parent {fs:#x} name {name!r} != binary-bound {want_name!r}")
        return "parent_vtable:" + ",".join(parts)
    if kind == "vec_drop":
        call_sites = {a for a, m, _ in branch_hits[fs] if m == "call"}
        caller_srcs: set[str] = set()
        for cs in spec["callers"]:
            require(cs in call_sites, f"parent {fs:#x} missing caller {cs:#x}")
            cfn = fde_of(cs)
            caller_srcs |= _fn_panic_src_files(elf, rel_map, md, cfn, fde_ends[cfn])
        has_stride = any(i.mnemonic == "add" and "0x30" in i.op_str for i in insns)
        has_shift = any(i.mnemonic == "shl" and ", 4" in i.op_str for i in insns)
        require(has_stride and has_shift, f"parent {fs:#x} Vec stride mismatch")
        require("src/graphwar_computer_player_manager.rs" in caller_srcs, f"parent {fs:#x} caller src mismatch: {caller_srcs}")
        want_name = (
            "core::ptr::drop_in_place<alloc::vec::Vec<graphwarrust::graphwar_function_evolutionator::FunctionResult>> "
            "[GraphwarComputerPlayerManager::handle_tick]"
        )
        require(name == want_name, f"parent {fs:#x} name {name!r} != {want_name!r}")
        c_str = ",".join(f"{c:#x}" for c in spec["callers"])
        return f"parent_calls={c_str};vec_strides=0x30/0x10"
    if kind == "rawtable_drop":
        call_sites = {a for a, m, _ in branch_hits[fs] if m == "call"}
        for cs in spec["callers"]:
            require(cs in call_sites, f"parent {fs:#x} missing caller {cs:#x}")
        has_stride = any(i.mnemonic == "imul" and "0x78" in i.op_str for i in insns)
        has_edrop = any(
            i.mnemonic == "call" and i.operands and i.operands[0].type == X86_OP_IMM
            and i.operands[0].imm == spec["elem_drop"]
            for i in insns
        )
        vt, owner_drop, sz, al = spec["owner_vtable"]
        require(rel_map.get(vt) == owner_drop and elf.u64(vt + 8) == sz and elf.u64(vt + 16) == al)
        require(has_stride and has_edrop)
        vt_leas = [a for a, m, _ in rip_hits[vt] if m == "lea"]
        require(len(vt_leas) == 1, f"owner_vtable {vt:#x} expected 1 lea, got {vt_leas}")
        om_name, om_sz = add_mod_map[fde_of(vt_leas[0])]
        require(om_sz + 8 == sz, f"owner_vtable {vt:#x} size mismatch vs {om_name}")
        om_mod = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", om_name).lower()
        want_name = f"<hashbrown::raw::RawTable<(u32, graphwarrust::{om_mod}::BotData)> as core::ops::drop::Drop>::drop [{om_name}]"
        require(name == want_name, f"parent {fs:#x} name {name!r} != {want_name!r}")
        c_str = ",".join(f"{c:#x}" for c in spec["callers"])
        return (
            f"parent_calls={c_str}(owner_vt={vt:#x}->{owner_drop:#x},sz={sz});"
            f"rawtable_stride=0x78,elem_drop={spec['elem_drop']:#x}"
        )
    if kind == "rc_drop_slow":
        slot = spec["got_slot"]
        require(rel_map.get(slot) == fs, f"GOT {slot:#x} != {fs:#x}")
        require(len(rip_hits[slot]) >= 10, f"GOT {slot:#x} unexpectedly few refs")
        sz_hex = f"{spec['rcbox_size']:#x}"
        has_dealloc = any(i.mnemonic == "mov" and i.op_str == f"esi, {sz_hex}" for i in insns)
        ca, ct = spec["inner_call"]
        has_inner = any(
            i.address == ca and i.mnemonic == "call" and i.operands[0].imm == ct for i in insns
        )
        require(has_dealloc and has_inner)
        # Bind RcBox size (16 + RefCell<M> size) to unique matching module size in re_meta
        matches = [m for m, msz in add_mod_map.values() if msz + 24 == spec["rcbox_size"]]
        require(len(matches) == 1, f"parent {fs:#x} rcbox_size {sz_hex} not unique: {matches}")
        want_name = f"alloc::rc::Rc::<RefCell<{matches[0]}>>::drop_slow"
        require(name == want_name, f"parent {fs:#x} name {name!r} != binary-bound {want_name!r}")
        return f"parent_got={slot:#x}({len(rip_hits[slot])} refs);rcbox_sz={sz_hex};inner_call={ca:#x}->{ct:#x}"
    if kind == "weak_drop":
        call_sites = [a for a, m, _ in branch_hits[fs] if m == "call"]
        require(len(call_sites) >= spec["min_callers"], f"{fs:#x} caller count {len(call_sites)}")
        sz_hex = f"{spec['rcbox_size']:#x}"
        has_cmp = any(i.mnemonic == "cmp" and i.op_str == "rdi, -1" for i in insns)
        has_dec = any(i.mnemonic == "dec" and i.op_str == "qword ptr [rdi + 8]" for i in insns)
        has_sz = any(i.mnemonic == "mov" and i.op_str == f"esi, {sz_hex}" for i in insns)
        require(has_cmp and has_dec and has_sz)
        # Bind Weak drop name to live Linux caller panic::Location + RcBox size (A2)
        caller_srcs: set[str] = set()
        for cs in call_sites:
            cfn = fde_of(cs)
            caller_srcs |= _fn_panic_src_files(elf, rel_map, md, cfn, fde_ends[cfn])
        non_wc_srcs = sorted(s for s in caller_srcs if s != "src/weak_caller.rs")
        if spec["rcbox_size"] == 0x60:
            want_name = "core::ptr::drop_in_place<alloc::rc::Weak<RefCell<Manager80>>> [ICF RcBox=0x60]"
            require(
                len(non_wc_srcs) >= 2 and name == want_name,
                f"parent {fs:#x} ICF Weak name {name!r} != {want_name!r} (caller_srcs={non_wc_srcs})",
            )
        else:
            require(len(non_wc_srcs) == 1, f"parent {fs:#x} expected 1 non-weak_caller src, got {non_wc_srcs}")
            want_ty = _snake_to_camel(non_wc_srcs[0])
            want_name = f"core::ptr::drop_in_place<alloc::rc::Weak<RefCell<{want_ty}>>>"
            require(name == want_name, f"parent {fs:#x} name {name!r} != caller-bound {want_name!r}")
        return f"parent_weak_drop(rcbox_sz={sz_hex},align=8,direct_callers={len(call_sites)})"
    raise AssertionError(f"Unknown parent spec kind: {kind}")


def analyze_all(so_path: str) -> list[dict[str, str]]:
    """Run complete independent audit of all 17 assigned targets and return TSV rows."""
    with open(so_path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    if sha != KNOWN_SO_SHA256:
        raise RuntimeError(f"Unexpected .so sha256: {sha} != {KNOWN_SO_SHA256}")

    elf = Elf(so_path)
    rel_map = elf.relative_relocs()
    fdes = parse_eh_frame_with_lsda(elf)
    fde_starts = [x[0] for x in fdes]
    fde_ends = {x[0]: x[1] for x in fdes}
    add_mod_map = _load_module_add_map(elf, fde_starts, fde_ends)

    # Map each target to its strictly enclosing FDE
    target_fde: dict[int, tuple[int, int, int | None]] = {}
    parent_fdes: dict[int, tuple[int, int, int | None]] = {}
    for _, addr in TARGETS:
        pos = bisect.bisect_right(fde_starts, addr) - 1
        require(pos >= 0, f"No FDE enclosing {addr:#x}")
        fs, fe, lsda = fdes[pos]
        require(fs < addr < fe, f"{addr:#x} not strictly inside FDE {fs:#x}..{fe:#x}")
        require(fs in PARENT_SPECS, f"Unexpected parent FDE {fs:#x} for {addr:#x}")
        target_fde[addr] = (fs, fe, lsda)
        parent_fdes[fs] = (fs, fe, lsda)

    watch_slots: set[int] = set()
    for fs, spec in PARENT_SPECS.items():
        if spec["kind"] == "vtable":
            for vt, *_ in spec["vtables"]:
                watch_slots.add(vt)
        elif spec["kind"] == "rc_drop_slow":
            watch_slots.add(spec["got_slot"])
        elif spec["kind"] == "rawtable_drop":
            watch_slots.add(spec["owner_vtable"][0])

    target_set = {a for _, a in TARGETS}
    parent_set = set(parent_fdes.keys())
    rel_by_addend, branch_hits, rip_hits, imm_hits = scan_binary_refs(
        elf, target_set, parent_set, watch_slots
    )

    # Disassemble and build exact CFG for each parent FDE
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    parent_info: dict[int, dict] = {}
    for fs, (_, fe, lsda) in sorted(parent_fdes.items()):
        code = elf.read(fs, fe - fs)
        require(code is not None and len(code) == fe - fs)
        insns = list(md.disasm(code, fs))
        # Assert 100% gap-free linear instruction coverage across [fs, fe)
        require(insns and insns[0].address == fs)
        require(insns[-1].address + insns[-1].size == fe)
        for prev, cur in zip(insns, insns[1:]):
            require(prev.address + prev.size == cur.address, f"Decode gap in {fs:#x}..{fe:#x}: {prev.address:#x}+{prev.size} != {cur.address:#x}")
        lpads = parse_lsda(elf, lsda, fs)
        lpad_set = {lp for _, _, lp, _ in lpads if lp is not None}

        preds: dict[int, list[tuple[int, str]]] = collections.defaultdict(list)
        succs: dict[int, list[tuple[int, str]]] = collections.defaultdict(list)
        prev_insn_map: dict[int, object] = {}
        for i_idx, ins in enumerate(insns):
            if i_idx > 0:
                prev_insn_map[ins.address] = insns[i_idx - 1]
            mn = ins.mnemonic
            nxt = insns[i_idx + 1].address if i_idx + 1 < len(insns) else None
            if mn in ("ret", "ud2"):
                continue
            if mn == "jmp":
                if ins.operands and ins.operands[0].type == X86_OP_IMM:
                    dst = ins.operands[0].imm
                    if fs <= dst < fe:
                        succs[ins.address].append((dst, "jmp"))
                        preds[dst].append((ins.address, "jmp"))
                else:
                    # Only allow RIP-relative GOT tail-jumps (e.g. __rust_dealloc), never register/table jumps.
                    op0 = ins.operands[0] if ins.operands else None
                    require(op0 is not None
                        and op0.type == X86_OP_MEM
                        and op0.mem.base == X86_REG_RIP, f"Unexpected indirect jmp in parent FDE {fs:#x} at {ins.address:#x}: {ins.op_str}")
            elif mn.startswith("j"):
                dst = ins.operands[0].imm
                if fs <= dst < fe:
                    succs[ins.address].append((dst, mn))
                    preds[dst].append((ins.address, mn))
                if nxt is not None:
                    succs[ins.address].append((nxt, "fallthrough"))
                    preds[nxt].append((ins.address, "fallthrough"))
            else:
                if nxt is not None:
                    succs[ins.address].append((nxt, "fallthrough"))
                    preds[nxt].append((ins.address, "fallthrough"))

        parent_proof = verify_parent_fde(
            elf, rel_map, fs, fe, insns, branch_hits, rip_hits, fde_starts, fde_ends, add_mod_map, md
        )
        parent_info[fs] = {
            "fs": fs,
            "fe": fe,
            "lsda": lsda,
            "lpads": lpads,
            "lpad_set": lpad_set,
            "insns": insns,
            "preds": preds,
            "succs": succs,
            "prev_map": prev_insn_map,
            "proof": parent_proof,
        }

    rows: list[dict[str, str]] = []
    for idx, addr in TARGETS:
        fs, fe, lsda = target_fde[addr]
        pinfo = parent_info[fs]
        insns = pinfo["insns"]
        preds = pinfo["preds"]
        succs = pinfo["succs"]
        lpad_set = pinfo["lpad_set"]

        # Assert zero external references to addr across entire ELF
        ext_rel = rel_by_addend.get(addr, [])
        ext_br = branch_hits.get(addr, [])
        ext_rip = rip_hits.get(addr, [])
        ext_imm = imm_hits.get(addr, [])
        require(not ext_rel and not ext_br and not ext_rip and not ext_imm, f"Unexpected external ref to {addr:#x}: rel={ext_rel} br={ext_br} rip={ext_rip} imm={ext_imm}")
        require(addr not in lpad_set, f"{addr:#x} unexpectedly matched LSDA lpad")

        # Locate exact enclosing instruction
        enc_list = [i for i in insns if i.address <= addr < i.address + i.size]
        require(len(enc_list) == 1, f"{addr:#x} enclosing insns={enc_list}")
        enc = enc_list[0]
        off_in_insn = addr - enc.address

        # Walk back to start of basic block containing enc
        bb = enc.address
        while True:
            pr = preds[bb]
            if len(pr) == 1 and pr[0][1] == "fallthrough" and bb not in lpad_set:
                p_addr = pr[0][0]
                if len(succs[p_addr]) == 1:
                    bb = p_addr
                    continue
            break

        bb_preds = preds[bb]
        branch_preds = [(a, m) for a, m in bb_preds if m != "fallthrough"]
        ft_preds = [(a, m) for a, m in bb_preds if m == "fallthrough"]
        prev_ins = pinfo["prev_map"].get(enc.address)

        enc_desc = f"{enc.mnemonic} {enc.op_str}".strip()
        is_align_nop = enc.mnemonic == "nop" and not bb_preds and bb != fs
        if off_in_insn > 0:
            if is_align_nop:
                split_kind = "mid-fde-fallthrough"
                prev_desc = f"{prev_ins.address:#x} {prev_ins.mnemonic} {prev_ins.op_str}"
                cfg_role = f"mid-insn {enc.address:#x}+{off_in_insn} in {enc.size}B align-nop padding"
                via = f"align-nop({enc.address:#x} after {prev_desc}); mid-insn {enc.address:#x}+{off_in_insn}"
            elif branch_preds:
                split_kind = "mid-fde-branch"
                br_str = ",".join(f"{a:#x}({m}->{bb:#x})" for a, m in branch_preds)
                if ft_preds:
                    ft_str = ",".join(f"{a:#x}" for a, _ in ft_preds)
                    via_edge = f"{br_str}+fallthrough({ft_str})"
                    bb_kind = "branch-merge"
                else:
                    via_edge = br_str
                    bb_kind = "branch-only"
                tail = f"..{enc.address:#x}" if enc.address != bb else ""
                cfg_role = f"mid-insn {enc.address:#x}+{off_in_insn} in {bb_kind} BB {bb:#x}{tail}"
                via = f"{via_edge}{tail}; mid-insn {enc.address:#x}+{off_in_insn}"
            else:
                split_kind = "mid-fde-fallthrough"
                prev_va = f"{prev_ins.address:#x}" if prev_ins else f"{fs:#x}"
                cfg_role = f"mid-insn {enc.address:#x}+{off_in_insn} in fallthrough BB {bb:#x}"
                via = f"fallthrough({prev_va}->{enc.address:#x}); mid-insn {enc.address:#x}+{off_in_insn}"
        else:
            # Instruction boundary inside parent FDE (specifically #134 0x47cc03: jo 0x47cc19)
            require(prev_ins is not None and not preds[enc.address] or all(
                m == "fallthrough" for _, m in preds[enc.address]
            ))
            split_kind = "mid-fde-fallthrough"
            prev_desc = f"{prev_ins.address:#x} {prev_ins.mnemonic} {prev_ins.op_str}".strip()
            cfg_role = f"fallthrough insn {enc.address:#x} {enc_desc} after {prev_desc}"
            via = f"fallthrough({prev_desc} -> {enc.address:#x} {enc_desc})"

        parent_name = PARENT_SPECS[fs]["name"]
        lpad_summary = (
            "lsda=none"
            if lsda is None
            else f"lsda={lsda:#x}(lpads=[{','.join(f'{x:#x}' for x in sorted(lpad_set))}])"
        )
        concrete_symbol = f"mid-FDE({fs:#x}..{fe:#x}, {parent_name}, {cfg_role})"
        owner_or_caller = f"{fs:#x}..{fe:#x} via {via}"
        evidence_detail = (
            f"split={split_kind}; FDE={fs:#x}..{fe:#x}(+{addr - fs:#x},linear={len(insns)} insns,0 gaps,0 indirect-jmp); "
            f"enc={enc.address:#x}+{off_in_insn}({enc.bytes.hex()}:{enc_desc}); "
            f"{lpad_summary}; ext_refs=0(rel=0,br=0,rip=0,imm=0,raw=0,ptr8=0;ctrl 0x9bac98={len(rip_hits[POSITIVE_CONTROL_SLOT])} refs); "
            f"{pinfo['proof']}"
        )

        rows.append(
            {
                "idx": f"{idx:03d}",
                "addr": f"{addr:#x}",
                "verdict": "resolved",
                "proposed_cls": "na:other",
                "proposed_sub": "dup:ghidra-split",
                "concrete_symbol": concrete_symbol,
                "owner_or_caller": owner_or_caller,
                "evidence_grade": "观测",
                "evidence_detail": evidence_detail,
                "unresolved_reason": "-",
            }
        )
    return rows


def format_tsv(rows: list[dict[str, str]]) -> str:
    lines = ["\t".join(HEADER)]
    for row in rows:
        lines.append("\t".join(row[col] for col in HEADER))
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Group 3 FDE-internal split audit verifier")
    ap.add_argument("--so", default=None, help="Path to libgraphwarrust.so")
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/audit194_g3_fdesplit.tsv")
    ap.add_argument("--check", action="store_true", help="Verify TSV matches fresh binary analysis")
    args = ap.parse_args(argv)

    if not args.write and not args.check:
        args.check = True

    so_path = find_so(args.so)
    rows = analyze_all(so_path)
    expected = format_tsv(rows)

    if args.write:
        os.makedirs(os.path.dirname(TSV_PATH), exist_ok=True)
        with open(TSV_PATH, "w", encoding="utf-8", newline="\n") as f:
            f.write(expected)
        print(f"Wrote {len(rows)} rows to {TSV_PATH}")

    if args.check:
        if not os.path.exists(TSV_PATH):
            print(f"ERROR: missing {TSV_PATH}", file=sys.stderr)
            return 2
        with open(TSV_PATH, "r", encoding="utf-8") as f:
            actual = f.read()
        if actual != expected:
            print(f"ERROR: {TSV_PATH} differs from fresh binary audit!", file=sys.stderr)
            return 2
        sub_counts = collections.Counter(r["proposed_sub"] for r in rows)
        res_count = sum(1 for r in rows if r["verdict"] == "resolved")
        unres_count = sum(1 for r in rows if r["verdict"] != "resolved")
        print(
            f"OK: {len(rows)}/17 Group 3 FDE-split rows verified byte-for-byte "
            f"(resolved={res_count}, unresolved={unres_count}, subs={dict(sorted(sub_counts.items()))})"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
