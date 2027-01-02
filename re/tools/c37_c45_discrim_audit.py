#!/usr/bin/env python3
"""Implementation vs Compiler Discrimination & Bounded-Equivalence Auditor for C-37..C-45.

Python -O -B safe: uses require() raising ValueError (zero bare assert statements),
resolves the reference directory via ref_paths.py, and parses ELF64, PE64, and
universal Mach-O binaries with zero dependence on assert-bearing helper modules.

Covers all six ACCEPTANCE.md §2 Row 4 conflicts:
  - C-37: GraphwarBackend::process -> GraphwarServerBrokerHandler::process handoff
  - C-38: TurnHolder and GraphwarTurnData::end_of_turn_tick Option<u32> declaration
  - C-39: Name (tags 59, 60) and Appearance (tags 51, 53, 55) String read order
  - C-40: Downlink EffectInfo (tag 44) and EntityEffectInfo (tag 56) field load order
  - C-41: Android pending_fire write order (set_state) and first-read order (tag 33)
  - C-45: SimultaneousTurns announcement queue ([self+8]) read count in next_turn
"""

from __future__ import annotations

import argparse
import csv
from itertools import permutations
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from ref_paths import resolve_reference_dir

DEFAULT_TSV = REPO_ROOT / "re/fixtures/c37_c45_discrimination.tsv"
EXPECTED_CONFLICTS = ("C-37", "C-38", "C-39", "C-40", "C-41", "C-45")
VALID_GRADES = frozenset({"逐位", "观测", "推断", "未知"})
EXPECTED_GRADES = {
    "C-37": "观测",
    "C-38": "推断",
    "C-39": "观测",
    "C-40": "观测",
    "C-41": "观测",
    "C-45": "观测",
}
EXPECTED_SRC_CHANGE_VERDICTS = {
    "C-37": "none_already_aligned",
    "C-38": "none_bounded_equiv",
    "C-39": "none_tradeoff_compiler_isel",
    "C-40": "none_tradeoff_breaks_other_targets",
    "C-41": "none_tradeoff_compiler_cgu",
    "C-45": "none_tradeoff_breaks_empty_map_and_mac",
}
ALLOWED_SRC_CHANGE_VERDICTS = frozenset(EXPECTED_SRC_CHANGE_VERDICTS.values())
EXPECTED_DISPOSITIONS = {
    "C-37": "aligned_6e2246f6_compiler_tailcall_eligible",
    "C-38": "bounded_equivalence_compiler_proven",
    "C-39": "compiler_isel_cgu_scheduling_artificial_swap_only",
    "C-40": "compiler_scheduling_multi_target_tradeoff",
    "C-41": "compiler_cgu_inline_scheduling_artificial_swap_only",
    "C-45": "compiler_thinlto_captures_none_artificial_swap_only",
}
EXPECTED_ORIGINALS_TOKENS = {
    "C-37": ("tailcall", "0x516177", "jmp", "Mac 2.0.53a-2.0.56"),
    "C-38": ("TurnHolder", "1/24", "(rotation, players, mode, end_of_turn_tick)"),
    "C-39": ("two-phase", "get_module_wk", "borrow_mut"),
    "C-40": ("12345", "34125", "add_effect"),
    "C-41": ("CPRLD", "CPLRD", "report_fired_function"),
    "C-45": ("0xdd", "1,2,2,2,2", "1,2,3,3,4"),
}
REQUIRED_COLUMNS = (
    "conflict_id",
    "module_path",
    "item_scope",
    "evidence_grade",
    "disposition",
    "src_change_verdict",
    "originals_2060_summary",
    "rustc_196_default",
    "rustc_199_default",
    "compiler_flag_sensitivity",
    "reachable_divergence",
    "artificial_intervention_only",
    "reopen_criteria",
)

# Forbidden path fragments constructed dynamically to prevent self-match in leak scans.
FORBIDDEN_LITERALS = (
    "/" + "home" + "/",
    "." + "agent" + "-work" + "/",
)


def require(cond: bool, msg: object = "requirement failed") -> None:
    if not cond:
        raise ValueError(str(msg))


def expect_rejection(label: str, fn, *args, **kwargs) -> str:
    try:
        fn(*args, **kwargs)
    except ValueError as exc:
        return str(exc)
    raise ValueError(f"negative control did not reject: {label}")


def _import_capstone():
    try:
        import capstone as cs
    except ImportError as exc:
        raise ValueError(f"capstone is required for binary checks: {exc}") from exc
    return cs


# ---------------------------------------------------------------------------
# 1. TSV Ledger Audit
# ---------------------------------------------------------------------------

def audit_tsv_text(text: str, *, repo_root: Path = REPO_ROOT) -> list[dict[str, str]]:
    for bad in FORBIDDEN_LITERALS:
        require(bad not in text, f"forbidden path literal in TSV: {bad!r}")
    lines = text.splitlines()
    require(len(lines) >= 2, "TSV must have header and rows")
    reader = csv.DictReader(lines, delimiter="\t")
    require(
        tuple(reader.fieldnames or ()) == REQUIRED_COLUMNS,
        f"TSV columns mismatch: {reader.fieldnames}",
    )
    rows = list(reader)
    ids = [r["conflict_id"] for r in rows]
    require(len(ids) == len(set(ids)), f"duplicate conflict_id in TSV: {ids}")
    require(tuple(ids) == EXPECTED_CONFLICTS, f"conflict_id set/order mismatch: {ids}")
    for row in rows:
        cid = row["conflict_id"]
        for col in REQUIRED_COLUMNS:
            val = (row.get(col) or "").strip()
            require(bool(val), f"{cid}: empty column {col}")
        require(
            row["evidence_grade"] in VALID_GRADES,
            f"{cid}: invalid evidence grade {row['evidence_grade']!r}",
        )
        require(
            row["evidence_grade"] == EXPECTED_GRADES[cid],
            f"{cid}: evidence_grade mismatch: got {row['evidence_grade']!r}, expected {EXPECTED_GRADES[cid]!r}",
        )
        require(
            row["src_change_verdict"] in ALLOWED_SRC_CHANGE_VERDICTS
            and row["src_change_verdict"] == EXPECTED_SRC_CHANGE_VERDICTS[cid],
            f"{cid}: src_change_verdict mismatch: got {row['src_change_verdict']!r}, expected {EXPECTED_SRC_CHANGE_VERDICTS[cid]!r}",
        )
        require(
            row["disposition"] == EXPECTED_DISPOSITIONS[cid],
            f"{cid}: disposition mismatch: got {row['disposition']!r}, expected {EXPECTED_DISPOSITIONS[cid]!r}",
        )
        for tok in EXPECTED_ORIGINALS_TOKENS[cid]:
            require(
                tok in row["originals_2060_summary"],
                f"{cid}: originals_2060_summary missing required factual anchor {tok!r}",
            )
        require(
            row["reachable_divergence"].startswith("none_proven:"),
            f"{cid}: reachable_divergence must begin with 'none_proven:'",
        )
        require(
            row["artificial_intervention_only"].startswith("yes:"),
            f"{cid}: artificial_intervention_only must begin with 'yes:'",
        )
        for mod in row["module_path"].split(";"):
            mod_p = repo_root / mod.strip()
            require(mod_p.is_file(), f"{cid}: module_path does not exist: {mod}")
    return rows


def audit_tsv(tsv_path: Path = DEFAULT_TSV, *, repo_root: Path = REPO_ROOT) -> list[dict[str, str]]:
    require(tsv_path.is_file(), f"missing TSV: {tsv_path}")
    return audit_tsv_text(tsv_path.read_text(encoding="utf-8"), repo_root=repo_root)


# ---------------------------------------------------------------------------
# 2. Static Source / Borrow-Graph / Aliasing Audit
# ---------------------------------------------------------------------------

def _extract_brace_block(src: str, start_idx: int) -> str:
    open_idx = src.index("{", start_idx)
    depth = 0
    for i in range(open_idx, len(src)):
        ch = src[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[open_idx : i + 1]
    raise ValueError("unclosed brace block")


def audit_c37_source(backend_src: str) -> dict[str, object]:
    m = re.search(r"\bpub\s+fn\s+process\s*\(", backend_src)
    require(m is not None, "C-37: GraphwarBackend::process not found")
    body = _extract_brace_block(backend_src, m.start())
    lan_pos = body.find("lan.process()")
    broker_pos = body.find("broker.process(")
    require(lan_pos > 0 and broker_pos > lan_pos, "C-37: expected lan.process() before broker.process()")
    # Ensure LAN room-info Rc/RefCell borrows live strictly before lan.process()
    state_pos = body.find("client.get_module::<GraphwarGameStateManager>()")
    require(0 < state_pos < lan_pos, "C-37: LAN borrow block must precede lan.process()")
    # Ensure broker block is the final tail block of GraphwarBackend::process
    broker_if = body.rfind("if let Some(broker) = &mut self.broker")
    require(broker_if > lan_pos, "C-37: broker if-let block missing after lan.process()")
    broker_open = body.index("{", broker_if)
    broker_blk = _extract_brace_block(body, broker_if)
    after = body[broker_open + len(broker_blk) :].strip()
    require(after == "}", f"C-37: non-tail statements after broker.process block: {after!r}")
    # Also verify nothing active under player-build follows broker.process(...); inside broker_blk
    call_start = broker_blk.find("broker.process(")
    require(call_start > 0, "C-37: broker.process( missing inside broker_blk")
    paren_depth = 0
    call_end = -1
    for i in range(broker_blk.index("(", call_start), len(broker_blk)):
        ch = broker_blk[i]
        if ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth -= 1
            if paren_depth == 0:
                call_end = i + 1
                break
    require(call_end > 0, "C-37: unclosed broker.process(...) call")
    inner_after = broker_blk[call_end : -1].lstrip()
    if inner_after.startswith(";"):
        inner_after = inner_after[1:]
    # Strip only #[cfg(not(feature = "player-build"))]-gated statements (compiled out in player-build)
    inner_player = re.sub(
        r'#\[cfg\(not\(feature\s*=\s*"player-build"\)\)\]\s*[^;{}]+;',
        "",
        inner_after,
    ).strip()
    require(
        inner_player == "",
        f"C-37: non-tail player-build statements inside broker block after broker.process(): {inner_player!r}",
    )
    return {"tail_position": True, "lan_borrows_scoped_before_broker": True}


def audit_c38_source(turn_src: str) -> dict[str, object]:
    m_th = re.search(r"pub\s+struct\s+TurnHolder\s*\{([^}]*)\}", turn_src, re.S)
    require(m_th is not None, "C-38: TurnHolder struct missing")
    th_fields = re.findall(r"pub\s+(\w+)\s*:\s*([^,\n]+)", m_th.group(1))
    require(
        [(n, t.strip()) for n, t in th_fields] == [("ids", "Vec<u32>"), ("current", "usize")],
        f"C-38: TurnHolder fields mismatch: {th_fields}",
    )
    require(
        '#[cfg(feature = "player-build")]\ntype Deadline = Option<u32>;' in turn_src,
        "C-38: player-build Deadline must alias Option<u32>",
    )
    m_td = re.search(r"pub\s+struct\s+GraphwarTurnData\s*\{([^}]*)\}", turn_src, re.S)
    require(m_td is not None, "C-38: GraphwarTurnData struct missing")
    td_body = m_td.group(1)
    # Extract player-build field order (exclude #[cfg(not(feature = "player-build"))] field)
    cleaned = re.sub(
        r'#\[cfg\(not\(feature\s*=\s*"player-build"\)\)\]\s*pub\s+\w+\s*:\s*[^,\n]+,?',
        "",
        td_body,
    )
    td_fields = [n for n, _ in re.findall(r"pub\s+(\w+)\s*:\s*([^,\n]+)", cleaned)]
    require(
        td_fields == ["rotation", "players", "mode", "end_of_turn_tick"],
        f"C-38: player-build GraphwarTurnData field order mismatch: {td_fields}",
    )
    for snippet in (
        "size_of::<GraphwarTurnData>() == 96",
        "offset_of!(GraphwarTurnData, end_of_turn_tick) == 0x20",
        "offset_of!(GraphwarTurnData, players) == 0x28",
        "offset_of!(GraphwarTurnData, mode) == 0x58",
    ):
        require(snippet in turn_src, f"C-38: missing layout assertion {snippet}")
    return {"turn_holder": True, "player_field_order": td_fields, "deadline_type": "Option<u32>"}


def audit_c39_source(remote_src: str) -> dict[str, object]:
    handlers = (
        ("handle_name_request_event", "ge::NameRequestEvent", "set_name"),
        ("handle_name_info_event", "ge::NameInfoEvent", "set_name"),
        ("handle_skin_graphics_info_event", "ge::SkinGraphicsInfoEvent", "set_skin_graphics"),
        ("handle_face_graphics_info_event", "ge::FaceGraphicsInfoEvent", "set_face_graphics"),
        ("handle_hat_graphics_info_event", "ge::HatGraphicsInfoEvent", "set_hat_graphics"),
    )
    for fn_name, ev_ty, setter in handlers:
        m = re.search(rf"fn\s+{fn_name}\s*\(([^)]*)\)", remote_src, re.S)
        require(m is not None, f"C-39: missing {fn_name}")
        sig = m.group(1)
        require(
            f"event: {ev_ty}" in sig and f"&{ev_ty}" not in sig and f"&mut {ev_ty}" not in sig,
            f"C-39: {fn_name} must take owned by-value {ev_ty}: {sig}",
        )
        body = _extract_brace_block(remote_src, m.start())
        require(f".{setter}(" in body, f"C-39: {fn_name} missing .{setter}(")
        require("&event" not in body and "&mut event" not in body, f"C-39: {fn_name} aliases &event")
    return {"owned_by_value_handlers": [h[0] for h in handlers]}


def audit_c40_source(remote_src: str, effect_src: str) -> dict[str, object]:
    m = re.search(r"fn\s+handle_effect_info_event\s*\(([^)]*)\)", remote_src, re.S)
    require(m is not None, "C-40: missing handle_effect_info_event")
    require("event: ge::EffectInfoEvent" in m.group(1), "C-40: EffectInfoEvent must be by-value")
    body = _extract_brace_block(remote_src, m.start())
    destr_pos = body.find("let ge::EffectInfoEvent")
    wk_pos = body.find("get_module_wk::<GraphwarEffectManager>")
    add_pos = body.find(".add_effect(")
    require(0 < destr_pos < wk_pos < add_pos, "C-40: EffectInfoEvent must destructure before get_module_wk")
    require(
        "size_of::<EffectState>() == 24" in effect_src and "Clone, Copy" in effect_src,
        "C-40: EffectState Copy/24B invariant missing",
    )
    return {"effect_info_by_value_before_lookup": True}


def audit_c41_source(gsm_src: str, remote_src: str) -> dict[str, object]:
    m_ss = re.search(r"pub\s+fn\s+set_state\s*\(&mut\s+self", gsm_src)
    require(m_ss is not None, "C-41: missing GraphwarGameStateManager::set_state")
    ss_body = _extract_brace_block(gsm_src, m_ss.start())
    count = ss_body.count("self.pending_fire = turn_manager.borrow().get_current_turn_soldiers();")
    require(count == 2, f"C-41: expected 2 pending_fire refreshes in set_state, got {count}")
    m_rep = re.search(r"pub\s+fn\s+report_fired_function\s*\(&mut\s+self", gsm_src)
    require(m_rep is not None, "C-41: missing report_fired_function")
    rep_body = _extract_brace_block(gsm_src, m_rep.start())
    ret_pos = rep_body.find("self.pending_fire.retain(")
    enq_pos = rep_body.find("self.event_queue.borrow_mut().add_event(")
    require(0 < ret_pos < enq_pos, "C-41: report_fired_function must retain before add_event")
    m_ff = re.search(r"fn\s+handle_function_fire_event\s*\(", remote_src)
    require(m_ff is not None, "C-41: missing handle_function_fire_event")
    ff_body = _extract_brace_block(remote_src, m_ff.start())
    require(
        "state_manager.borrow_mut().report_fired_function(soldier_id);" in ff_body,
        "C-41: handle_function_fire_event dispatch mismatch",
    )
    return {"set_state_pending_fire_refreshes": count, "report_fired_function_direct": True}


def audit_c45_source(turn_src: str, life_src: str) -> dict[str, object]:
    m_nt = re.search(r"pub\s+fn\s+next_turn\s*\(&mut\s+self\)", turn_src)
    require(m_nt is not None, "C-45: missing GraphwarTurnManager::next_turn")
    nt_body = _extract_brace_block(turn_src, m_nt.start())
    sim_idx = nt_body.find("TurnMode::SimultaneousTurns =>")
    require(sim_idx > 0, "C-45: missing SimultaneousTurns arm")
    sim_blk = _extract_brace_block(nt_body, sim_idx)
    loop_idx = sim_blk.find("for (id, player) in &mut data.players")
    require(loop_idx > 0, "C-45: missing data.players loop in SimultaneousTurns")
    pre_loop = sim_blk[:loop_idx]
    # Reject pre-loop &self.event_queue binding (proven to break empty-map read count 2 vs 1 across all 5 originals)
    require(
        "event_queue" not in pre_loop,
        "C-45: pre-loop event_queue binding found (breaks empty-map 1-read invariant across all 5 2.0.60 originals)",
    )
    in_loop = sim_blk[loop_idx:]
    q_uses = in_loop.count("self.event_queue")
    require(q_uses == 2, f"C-45: expected 2 direct self.event_queue accesses in SimultaneousTurns loop, got {q_uses}")
    # Verify GraphwarLifeManager::get_alive does not reference GraphwarTurnManager or event_queue
    m_ga = re.search(r"pub\s+fn\s+get_alive\s*\(&self,\s*soldier_id:\s*u32\)\s*->\s*Option<bool>", life_src)
    require(m_ga is not None, "C-45: missing GraphwarLifeManager::get_alive")
    ga_body = _extract_brace_block(life_src, m_ga.start())
    require(
        "event_queue" not in ga_body and "TurnManager" not in ga_body,
        "C-45: get_alive must not access event_queue or TurnManager",
    )
    return {"pre_loop_binding_absent": True, "in_loop_self_event_queue_uses": q_uses}


def audit_all_sources(repo_root: Path = REPO_ROOT) -> dict[str, dict[str, object]]:
    backend = (repo_root / "src/graphwar_backend.rs").read_text(encoding="utf-8")
    turn = (repo_root / "src/graphwar_turn_manager.rs").read_text(encoding="utf-8")
    remote = (repo_root / "src/graphwar_remote_event_handler.rs").read_text(encoding="utf-8")
    effect = (repo_root / "src/graphwar_effect_manager.rs").read_text(encoding="utf-8")
    gsm = (repo_root / "src/graphwar_game_state_manager.rs").read_text(encoding="utf-8")
    life = (repo_root / "src/graphwar_life_manager.rs").read_text(encoding="utf-8")
    return {
        "C-37": audit_c37_source(backend),
        "C-38": audit_c38_source(turn),
        "C-39": audit_c39_source(remote),
        "C-40": audit_c40_source(remote, effect),
        "C-41": audit_c41_source(gsm, remote),
        "C-45": audit_c45_source(turn, life),
    }


# ---------------------------------------------------------------------------
# 3. Self-contained, -O-safe ELF64 / PE64 / Mach-O Parsers & Binary Analyzers
# ---------------------------------------------------------------------------

class MiniElf64:
    """Minimal read-only ELF64 parser using stdlib struct (no bare asserts)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = path.read_bytes()
        require(self.data[:4] == b"\x7fELF" and self.data[4] == 2, f"not ELF64: {path}")
        e_shoff = struct.unpack_from("<Q", self.data, 40)[0]
        e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", self.data, 58)
        self.sections: dict[str, dict[str, int]] = {}
        raw_secs = [
            struct.unpack_from("<IIQQQQIIQQ", self.data, e_shoff + i * e_shentsize)
            for i in range(e_shnum)
        ]
        shstr_off = raw_secs[e_shstrndx][4]
        for sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, _, _, _, sh_entsize in raw_secs:
            end = self.data.index(0, shstr_off + sh_name)
            name = self.data[shstr_off + sh_name : end].decode("latin1")
            self.sections[name] = {
                "type": sh_type,
                "flags": sh_flags,
                "addr": sh_addr,
                "offset": sh_offset,
                "size": sh_size,
                "entsize": sh_entsize,
            }

    def read(self, va: int, size: int) -> bytes:
        for s in self.sections.values():
            if s["type"] != 8 and s["addr"] <= va < s["addr"] + s["size"]:
                off = s["offset"] + (va - s["addr"])
                require(off + size <= len(self.data), f"ELF read out of range: {va:#x}+{size}")
                return self.data[off : off + size]
        raise ValueError(f"ELF VA not mapped: {va:#x}")

    def relative_relocs(self) -> dict[int, int]:
        out: dict[int, int] = {}
        sec = self.sections.get(".rela.dyn")
        if not sec:
            return out
        chunk = self.data[sec["offset"] : sec["offset"] + sec["size"]]
        for r_off, r_info, r_addend in struct.iter_unpack("<QQq", chunk):
            rtype = r_info & 0xFFFFFFFF
            if rtype in (8, 1027):  # R_X86_64_RELATIVE, R_AARCH64_RELATIVE
                out[r_off] = r_addend
        return out

    def eh_frame_bounds(self) -> dict[int, tuple[int, int]]:
        """Parse .eh_frame FDEs -> {start_va: (start_va, end_va)}."""
        sec = self.sections[".eh_frame"]
        buf = self.data[sec["offset"] : sec["offset"] + sec["size"]]
        base = sec["addr"]
        cies: dict[int, int] = {}
        fdes: dict[int, tuple[int, int]] = {}
        pos = 0
        n = len(buf)
        while pos + 4 <= n:
            length = struct.unpack_from("<I", buf, pos)[0]
            if length == 0:
                break
            entry_end = pos + 4 + length
            cie_id = struct.unpack_from("<I", buf, pos + 4)[0]
            if cie_id == 0:
                # Parse augmentation string for FDE pointer encoding
                p = pos + 8
                ver = buf[p]
                p += 1
                aug_end = buf.index(0, p)
                aug = buf[p:aug_end].decode("latin1")
                p = aug_end + 1
                if ver >= 4:
                    p += 2
                # skip code_align (uleb), data_align (sleb), ret_reg
                for _ in range(2):
                    while buf[p] & 0x80:
                        p += 1
                    p += 1
                if ver == 1:
                    p += 1
                else:
                    while buf[p] & 0x80:
                        p += 1
                    p += 1
                fde_enc = 0x00
                if aug.startswith("z"):
                    # augmentation data length (uleb)
                    while buf[p] & 0x80:
                        p += 1
                    p += 1
                    for ch in aug[1:]:
                        if ch == "L":
                            p += 1
                        elif ch == "P":
                            penc = buf[p]
                            p += 1
                            p += _dw_enc_size(penc)
                        elif ch == "R":
                            fde_enc = buf[p]
                            p += 1
                        elif ch == "S":
                            pass
                cies[pos] = fde_enc
            else:
                cie_off = (pos + 4) - cie_id
                enc = cies.get(cie_off, 0x1B)
                p = pos + 8
                pc_begin, sz1 = _read_dw_ptr(buf, p, base + p, enc)
                p += sz1
                pc_range, _ = _read_dw_ptr(buf, p, base + p, enc & 0x0F)
                if pc_range > 0:
                    fdes[pc_begin] = (pc_begin, pc_begin + pc_range)
            pos = entry_end
        return fdes


def _dw_enc_size(enc: int) -> int:
    fmt = enc & 0x0F
    if fmt in (0x02, 0x0A):
        return 2
    if fmt in (0x03, 0x0B):
        return 4
    if fmt in (0x00, 0x04, 0x0C):
        return 8
    raise ValueError(f"unsupported DWARF encoding: {enc:#x}")


def _read_dw_ptr(buf: bytes, off: int, pc: int, enc: int) -> tuple[int, int]:
    fmt = enc & 0x0F
    rel = enc & 0x70
    if fmt == 0x03:
        val, sz = struct.unpack_from("<I", buf, off)[0], 4
    elif fmt == 0x0B:
        val, sz = struct.unpack_from("<i", buf, off)[0], 4
    elif fmt in (0x00, 0x04):
        val, sz = struct.unpack_from("<Q", buf, off)[0], 8
    elif fmt == 0x0C:
        val, sz = struct.unpack_from("<q", buf, off)[0], 8
    else:
        raise ValueError(f"unsupported DWARF ptr fmt: {enc:#x}")
    if rel == 0x10:  # DW_EH_PE_pcrel
        val += pc
    return val, sz


class MiniPe64:
    """Minimal read-only PE32+ parser using stdlib struct."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = path.read_bytes()
        require(self.data[:2] == b"MZ", f"not PE: {path}")
        pe_off = struct.unpack_from("<I", self.data, 0x3C)[0]
        require(self.data[pe_off : pe_off + 4] == b"PE\0\0", f"bad PE sig: {path}")
        machine, nsecs = struct.unpack_from("<HH", self.data, pe_off + 4)
        require(machine == 0x8664, f"expected x86_64 PE: {path}")
        opt_size = struct.unpack_from("<H", self.data, pe_off + 20)[0]
        opt_off = pe_off + 24
        self.image_base = struct.unpack_from("<Q", self.data, opt_off + 24)[0]
        sec_off = opt_off + opt_size
        self.sections: dict[str, dict[str, int]] = {}
        for i in range(nsecs):
            o = sec_off + i * 40
            raw_name = self.data[o : o + 8].split(b"\0", 1)[0].decode("latin1")
            vsize, vaddr, raw_sz, raw_ptr = struct.unpack_from("<IIII", self.data, o + 8)
            self.sections[raw_name] = {
                "vsize": vsize,
                "vaddr": vaddr,
                "raw_sz": raw_sz,
                "raw_ptr": raw_ptr,
            }

    def read(self, va: int, size: int) -> bytes:
        rva = va - self.image_base
        for s in self.sections.values():
            if s["vaddr"] <= rva < s["vaddr"] + max(s["vsize"], s["raw_sz"]):
                off = s["raw_ptr"] + (rva - s["vaddr"])
                return self.data[off : off + size]
        raise ValueError(f"PE VA not mapped: {va:#x}")

    def pdata(self) -> dict[int, tuple[int, int]]:
        s = self.sections[".pdata"]
        raw = self.data[s["raw_ptr"] : s["raw_ptr"] + (s["vsize"] // 12) * 12]
        b = self.image_base
        return {b + lo: (b + lo, b + hi) for lo, hi, _ in struct.iter_unpack("<III", raw)}


def parse_macho_fat(path: Path) -> dict[str, bytes]:
    blob = path.read_bytes()
    magic, nfat = struct.unpack_from(">II", blob, 0)
    require(magic == 0xCAFEBABE, f"expected universal Mach-O: {path}")
    out: dict[str, bytes] = {}
    for i in range(nfat):
        cputype, _, off, size, _ = struct.unpack_from(">IIIII", blob, 8 + i * 20)
        if cputype == 0x01000007:
            out["x86_64"] = blob[off : off + size]
        elif cputype == 0x0100000C:
            out["arm64"] = blob[off : off + size]
    require(set(out) == {"x86_64", "arm64"}, f"unexpected Mach-O slices: {list(out)}")
    return out


def parse_macho_slice(blob: bytes) -> tuple[tuple[int, int, int], list[tuple[int, str]]]:
    magic = struct.unpack_from("<I", blob, 0)[0]
    require(magic == 0xFEEDFACF, f"expected 64-bit Mach-O: {magic:#x}")
    ncmds = struct.unpack_from("<I", blob, 16)[0]
    pos = 32
    text_sec: tuple[int, int, int] | None = None
    symtab: tuple[int, int, int, int] | None = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", blob, pos)
        if cmd == 0x19:  # LC_SEGMENT_64
            segname = blob[pos + 8 : pos + 24].split(b"\0", 1)[0]
            if segname == b"__TEXT":
                nsects = struct.unpack_from("<I", blob, pos + 64)[0]
                spos = pos + 72
                for _ in range(nsects):
                    if blob[spos : spos + 16].split(b"\0", 1)[0] == b"__text":
                        addr, size, fileoff = struct.unpack_from("<QQI", blob, spos + 32)
                        text_sec = (addr, size, fileoff)
                    spos += 80
        elif cmd == 0x02:  # LC_SYMTAB
            symtab = struct.unpack_from("<4I", blob, pos + 8)
        pos += cmdsize
    require(text_sec is not None and symtab is not None, "missing __text or LC_SYMTAB")
    symoff, nsyms, stroff, strsize = symtab
    syms: list[tuple[int, str]] = []
    for i in range(nsyms):
        n_strx, n_type, n_sect, _, n_value = struct.unpack_from("<IBBHQ", blob, symoff + i * 16)
        if n_sect != 0 and 0 < n_strx < strsize and (n_type & 0xE0) == 0:
            end = blob.index(b"\0", stroff + n_strx, stroff + strsize)
            syms.append((n_value, blob[stroff + n_strx : end].decode("latin1")))
    return text_sec, syms


def nm_demangled_text_syms(path: Path) -> tuple[dict[str, int], dict[int, str], int, int]:
    out = subprocess.check_output(["nm", "-C", "--defined-only", str(path)], text=True)
    syms: dict[str, int] = {}
    by_addr: dict[int, str] = {}
    turn_holder_hits = 0
    tuple_hits = 0
    for line in out.splitlines():
        ps = line.split(None, 2)
        if len(ps) != 3:
            continue
        name = ps[2]
        if "TurnHolder" in name:
            turn_holder_hits += 1
        if "RawTable<(alloc::vec::Vec<u32>, usize)>" in name or "drop_in_place<(alloc::vec::Vec<u32>, usize)>" in name:
            tuple_hits += 1
        if ps[1] in ("t", "T"):
            va = int(ps[0], 16)
            norm = name.replace(">::", "::")
            syms[norm] = va
            by_addr[va] = norm
    return syms, by_addr, turn_holder_hits, tuple_hits


def pick_unique_sym(syms: dict[str, int], suffix: str) -> int:
    hits = [v for k, v in syms.items() if k.endswith(suffix)]
    require(len(hits) == 1, f"expected 1 symbol ending with {suffix!r}, got {len(hits)}")
    return hits[0]


def pick_optional_sym(syms: dict[str, int], suffix: str) -> int | None:
    hits = [v for k, v in syms.items() if k.endswith(suffix)]
    require(len(hits) <= 1, f"ambiguous symbol ending with {suffix!r}: {len(hits)}")
    return hits[0] if hits else None


# ---------------------------------------------------------------------------
# 4. Instruction-Level Classifiers (used by both live checks & negative tests)
# ---------------------------------------------------------------------------

def classify_x64_handoff(
    code: bytes, base_va: int, target_va: int, rels: dict[int, int] | None = None
) -> list[str]:
    cs = _import_capstone()
    md = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md.detail = True
    rels = rels or {}
    out: list[str] = []
    for ins in md.disasm(code, base_va):
        if ins.mnemonic in ("call", "jmp") and ins.operands:
            op = ins.operands[0]
            tgt = None
            if op.type == cs.x86.X86_OP_IMM:
                tgt = op.imm
            elif op.type == cs.x86.X86_OP_MEM and ins.reg_name(op.mem.base) == "rip":
                tgt = rels.get(ins.address + ins.size + op.mem.disp)
            if tgt == target_va:
                out.append(ins.mnemonic)
    return out


def classify_arm64_handoff(code: bytes, base_va: int, target_va: int) -> list[str]:
    cs = _import_capstone()
    md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    return [
        ins.mnemonic
        for ins in md.disasm(code, base_va)
        if ins.mnemonic in ("b", "bl") and ins.op_str == f"#{target_va:#x}"
    ]


def classify_x64_next_turn_loads(code: bytes, base_va: int) -> dict[str, object]:
    """Classify [+8] loads in x86_64 GraphwarTurnManager::next_turn.

    Distinguishes:
      - preheader_after_empty_check (cached, matching Linux/Win/Android 2.0.60)
      - pre_empty_check (explicit pre-loop &RefCell binding — regresses empty-map count!)
      - in_loop_reloaded (2 loads in SimultaneousTurns loop, matching Mac 2.0.53-2.0.60)
    """
    cs = _import_capstone()
    md = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md.detail = True
    insns = list(md.disasm(code, base_va))
    loads: list[tuple[int, str]] = []
    empty_check_off: int | None = None
    for idx, ins in enumerate(insns):
        off = ins.address - base_va
        # Detect empty-map check `mov reg, [reg + 0x58]; test reg, reg; je ...`
        if (
            empty_check_off is None
            and off < 0x120
            and ins.mnemonic == "mov"
            and len(ins.operands) == 2
            and ins.operands[1].type == cs.x86.X86_OP_MEM
            and ins.operands[1].mem.disp == 0x58
            and ins.reg_name(ins.operands[1].mem.base) not in ("rsp", "rbp", "rip")
        ):
            empty_check_off = off
        if (
            ins.mnemonic == "mov"
            and len(ins.operands) == 2
            and ins.operands[1].type == cs.x86.X86_OP_MEM
            and ins.operands[1].mem.disp == 8
            and ins.reg_name(ins.operands[1].mem.base) not in ("rsp", "rbp", "rip")
            and ins.operands[1].size == 8
        ):
            loads.append((off, f"{ins.mnemonic} {ins.op_str}"))
    sim_loads = [off for off, _ in loads if off < 0x400]
    if len(sim_loads) == 1:
        if empty_check_off is not None and sim_loads[0] < empty_check_off:
            mode = "unconditional_before_empty_check"
        else:
            mode = "cached_after_empty_check"
    elif len(sim_loads) >= 2:
        mode = "reloaded_in_loop"
    else:
        mode = "unknown"
    return {
        "mode": mode,
        "total_loads": len(loads),
        "sim_loads": [hex(x) for x in sim_loads],
        "empty_check_off": hex(empty_check_off) if empty_check_off is not None else None,
    }


def classify_arm64_next_turn_loads(code: bytes, base_va: int) -> dict[str, object]:
    cs = _import_capstone()
    md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    loads = [
        ins.address - base_va
        for ins in md.disasm(code, base_va)
        if ins.mnemonic == "ldr" and "#8]" in ins.op_str and "sp" not in ins.op_str
    ]
    sim_loads = [off for off in loads if off < 0x300]
    mode = "cached_preheader" if len(sim_loads) == 1 else ("reloaded_in_loop" if len(sim_loads) >= 2 else "unknown")
    return {"mode": mode, "total_loads": len(loads), "sim_loads": [hex(x) for x in sim_loads]}


def classify_arm64_set_state_order(code: bytes, base_va: int) -> str:
    """Classify pending_fire write vs TurnManager RefCell borrow release order in ARM64 set_state."""
    cs = _import_capstone()
    md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    ops = list(md.disasm(code, base_va))
    for i, ins in enumerate(ops):
        if ins.mnemonic == "str" and ins.op_str == "q0, [x21]":
            win = [(x.mnemonic, x.op_str) for x in ops[max(0, i - 4) : min(len(ops), i + 10)]]
            cp_idx = next(k for k, (m, o) in enumerate(win) if m == "str" and o == "q0, [x21]")
            len_idx = next(
                (k for k, (m, o) in enumerate(win) if m == "str" and "[x21, #0x10]" in o),
                None,
            )
            rel_idx = next(
                (k for k, (m, o) in enumerate(win) if m == "str" and "[x20, #0x10]" in o),
                None,
            )
            require(len_idx is not None and rel_idx is not None, f"set_state markers missing: {win}")
            if len_idx < cp_idx < rel_idx:
                return "LCPRD"
            if cp_idx < len_idx < rel_idx:
                return "CPLRD"
            if cp_idx < rel_idx < len_idx:
                return "CPRLD"
            raise ValueError(f"unexpected set_state store order: cp={cp_idx} len={len_idx} rel={rel_idx}")
    raise ValueError("set_state str q0, [x21] not found")


def classify_arm64_tag44_order(ops: list[tuple[str, str]]) -> str:
    """Classify ARM64 EffectInfo field load order from pre-lookup instruction window."""
    seq: list[str] = []
    for mn, op in ops:
        if "#8]" in op and mn in ("ldp", "ldur", "ldr"):
            seq.append("12")
        elif "#0x18]" in op and mn in ("ldp", "ldr"):
            seq.append("34")
        elif "#0x20]" in op and mn == "ldrb":
            seq.append("5")
    return "".join(seq)


def classify_arm64_c39_pre_order(ops: list[tuple[str, str]]) -> str:
    """Classify ARM64 C-39 String pre-lookup load order (32,8,16 vs 8,32,16 vs full_preread)."""
    seq: list[str] = []
    for mn, op in ops:
        if mn == "ldr" and "#0x20]" in op:
            seq.append("id")
        elif mn == "ldr" and "#0x18]" in op:
            # In arm96/99 x26 = x19 + 8, so [x26, #0x18] == [x19, #0x20] (id), whereas [x19, #0x18] == len
            if "x26" in op:
                seq.append("id")
            else:
                seq.append("len")
        elif mn == "ldp" and "#8]" in op:
            seq.append("cap_ptr")
        elif mn == "ldr" and "[x26, #8]!" in op:
            seq.append("cap")
        elif mn == "ldr" and "[x26, #8]" in op:
            seq.append("ptr")
    if seq == ["id", "cap_ptr"]:
        return "32_8_16_two_phase"
    if seq == ["cap", "id", "ptr"]:
        return "8_32_16_two_phase"
    if seq == ["cap_ptr", "len", "id"]:
        return "single_phase_full_preread"
    return "_".join(seq) or "unknown"


# ---------------------------------------------------------------------------
# 5. Original 5-Binary 2.0.60 Verification
# ---------------------------------------------------------------------------

def audit_originals(ref_dir: Path) -> dict[str, object]:
    cs = _import_capstone()
    md_a64 = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    md_x64 = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md_x64.detail = True
    out: dict[str, object] = {}

    # 5a. Original Linux 2.0.60 ELF
    lin_path = ref_dir / "game/libgraphwarrust.so"
    require(lin_path.is_file(), f"missing original Linux binary: {lin_path}")
    lelf = MiniElf64(lin_path)
    lrels = lelf.relative_relocs()
    # Positive control on known GOT slot 0x9bac98
    require(lrels.get(0x9BAC98) == 0x3C2530, "Linux GOT positive control 0x9bac98 failed")
    lfdes = lelf.eh_frame_bounds()
    # C-37: GraphwarBackend::process [0x515dc0..0x516369] tailcall at 0x516177
    bp_lo, bp_hi = lfdes[0x515DC0]
    bp_code = lelf.read(bp_lo, bp_hi - bp_lo)
    # 0x516177: jmp qword ptr [rip + 0x4a5bf3] -> slot 0x9bbd70 -> GraphwarServerBrokerHandler::process
    broker_target = lrels.get(0x516177 + 6 + 0x4A5BF3)
    require(broker_target is not None, "Linux C-37 GOT target missing")
    c37_lin = classify_x64_handoff(bp_code, bp_lo, broker_target, lrels)
    require(c37_lin == ["jmp"], f"orig_linux C-37 expected ['jmp'], got {c37_lin}")
    # C-45: GraphwarTurnManager::next_turn 0x463da0 cached after empty check
    nt_lo, nt_hi = lfdes[0x463DA0]
    c45_lin = classify_x64_next_turn_loads(lelf.read(nt_lo, nt_hi - nt_lo), nt_lo)
    require(c45_lin["mode"] == "cached_after_empty_check", f"orig_linux C-45 mismatch: {c45_lin}")
    out["orig_linux"] = {"C-37": c37_lin, "C-45": c45_lin}

    # 5b. Original Windows 2.0.60 PE
    win_path = ref_dir / "windows/graphwarrust-2.0.60.dll"
    require(win_path.is_file(), f"missing original Windows binary: {win_path}")
    wpe = MiniPe64(win_path)
    wpdata = wpe.pdata()
    wsyms, _, w_th, w_tup = nm_demangled_text_syms(win_path)
    require(w_th >= 1 and w_tup == 0, f"orig_win60 C-38 TurnHolder={w_th} tuple={w_tup}")
    wbp = pick_unique_sym(wsyms, "GraphwarBackend::process")
    wbrp = pick_unique_sym(wsyms, "GraphwarServerBrokerHandler::process")
    wlo, whi = wpdata[wbp]
    c37_win = classify_x64_handoff(wpe.read(wlo, whi - wlo), wlo, wbrp)
    require(c37_win == ["jmp"], f"orig_win60 C-37 expected ['jmp'], got {c37_win}")
    wnt = pick_unique_sym(wsyms, "GraphwarTurnManager::next_turn")
    wnlo, wnhi = wpdata[wnt]
    c45_win = classify_x64_next_turn_loads(wpe.read(wnlo, wnhi - wnlo), wnlo)
    require(c45_win["mode"] == "cached_after_empty_check", f"orig_win60 C-45 mismatch: {c45_win}")
    # Check C-40 EffectInfo 12345 pre-lookup order
    whs = pick_unique_sym(wsyms, "GraphwarRemoteEventHandler::handle_server_remote_event")
    wae = pick_unique_sym(wsyms, "GraphwarEffectManager::add_effect")
    whlo, whhi = wpdata[whs]
    whops = list(md_x64.disasm(wpe.read(whlo, whhi - whlo), whlo))
    t44_idx = next(
        i
        for i, ins in enumerate(whops)
        if ins.mnemonic == "call" and ins.operands and ins.operands[0].type == cs.x86.X86_OP_IMM and ins.operands[0].imm == wae
    )
    pcall = max(j for j in range(max(0, t44_idx - 30), t44_idx) if whops[j].mnemonic == "call")
    w_t44_pre = [f"{x.mnemonic} {x.op_str}" for x in whops[pcall - 7 : pcall] if "+ 8]" in x.op_str or "+ 0x10]" in x.op_str or "+ 0x18]" in x.op_str or "+ 0x1c]" in x.op_str or "+ 0x20]" in x.op_str]
    w_t44_offs = [re.search(r"\+\s*(8|0x[0-9a-f]+)\]", s).group(1) for s in w_t44_pre]
    require(w_t44_offs == ["8", "0x10", "0x18", "0x1c", "0x20"], f"orig_win60 C-40 tag44 order: {w_t44_offs}")
    out["orig_win60"] = {"C-37": c37_win, "C-38_turn_holder_syms": w_th, "C-40_tag44": "12345", "C-45": c45_win}

    # 5c. Original Android 2.0.60 ARM64 ELF
    and_path = ref_dir / "steam/android-2.0.60/libgraphwarrust.so"
    require(and_path.is_file(), f"missing original Android binary: {and_path}")
    aelf = MiniElf64(and_path)
    asyms, aby_addr, a_th, a_tup = nm_demangled_text_syms(and_path)
    require(a_th >= 1 and a_tup == 0, f"orig_android C-38 TurnHolder={a_th} tuple={a_tup}")
    aaddrs = sorted(aby_addr)

    def a_read_fn(va: int, cap: int = 0x5000) -> bytes:
        idx = aaddrs.index(va)
        sp = min((aaddrs[idx + 1] - va) if idx + 1 < len(aaddrs) else cap, cap)
        return aelf.read(va, sp)

    abp = pick_unique_sym(asyms, "GraphwarBackend::process")
    abrp = pick_unique_sym(asyms, "GraphwarServerBrokerHandler::process")
    c37_and = classify_arm64_handoff(a_read_fn(abp), abp, abrp)
    require(c37_and == ["b"], f"orig_android C-37 expected ['b'], got {c37_and}")
    ant = pick_unique_sym(asyms, "GraphwarTurnManager::next_turn")
    c45_and = classify_arm64_next_turn_loads(a_read_fn(ant), ant)
    require(c45_and["mode"] == "cached_preheader", f"orig_android C-45 mismatch: {c45_and}")
    ass = pick_unique_sym(asyms, "GraphwarGameStateManager::set_state")
    c41_ss_and = classify_arm64_set_state_order(a_read_fn(ass, 0x1000), ass)
    require(c41_ss_and == "CPRLD", f"orig_android C-41 set_state expected CPRLD, got {c41_ss_and}")
    arep = pick_optional_sym(asyms, "GraphwarGameStateManager::report_fired_function")
    require(arep is not None, "orig_android C-41 expected standalone report_fired_function")
    # C-39 tag 60 & C-40 tag 44
    ahs = pick_unique_sym(asyms, "GraphwarRemoteEventHandler::handle_server_remote_event")
    ahops = list(md_a64.disasm(a_read_fn(ahs, 0x5000), ahs))
    asn = pick_unique_sym(asyms, "GraphwarNameManager::set_name")
    sn_idx = next(i for i, x in enumerate(ahops) if x.mnemonic == "bl" and x.op_str == f"#{asn:#x}")
    sn_bl = max(j for j in range(max(0, sn_idx - 25), sn_idx) if ahops[j].mnemonic == "bl")
    c39_and = classify_arm64_c39_pre_order([(x.mnemonic, x.op_str) for x in ahops[sn_bl - 4 : sn_bl]])
    require(c39_and == "32_8_16_two_phase", f"orig_android C-39 mismatch: {c39_and}")
    aae = pick_unique_sym(asyms, "GraphwarEffectManager::add_effect")
    ae_idx = next(i for i, x in enumerate(ahops) if x.mnemonic == "bl" and x.op_str == f"#{aae:#x}")
    ae_bl = max(j for j in range(max(0, ae_idx - 25), ae_idx) if ahops[j].mnemonic == "bl")
    c40_and = classify_arm64_tag44_order([(x.mnemonic, x.op_str) for x in ahops[ae_bl - 5 : ae_bl]])
    require(c40_and == "34125", f"orig_android C-40 expected 34125, got {c40_and}")
    out["orig_android"] = {
        "C-37": c37_and,
        "C-38_turn_holder_syms": a_th,
        "C-39_tag60": c39_and,
        "C-40_tag44": c40_and,
        "C-41_set_state": c41_ss_and,
        "C-41_standalone_report": True,
        "C-45": c45_and,
    }

    # 5d. Original macOS 2.0.60 universal dylib (x86_64 & arm64)
    mac_path = ref_dir / "macos/Graphwar.app/Contents/Frameworks/libgraphwarrust.dylib"
    require(mac_path.is_file(), f"missing original macOS dylib: {mac_path}")
    mac_slices = parse_macho_fat(mac_path)
    for arch, blob in mac_slices.items():
        (taddr, tsize, toff), msyms = parse_macho_slice(blob)
        starts = sorted({v for v, _ in msyms if taddr <= v < taddr + tsize})

        def mread(va: int) -> bytes:
            idx = starts.index(va)
            sp = (starts[idx + 1] if idx + 1 < len(starts) else taddr + tsize) - va
            return blob[toff + (va - taddr) : toff + (va - taddr) + sp]

        def mfind(sub: str) -> list[int]:
            return [v for v, n in msyms if sub in n and taddr <= v < taddr + tsize]

        m_th = sum(1 for _, n in msyms if "TurnHolder" in n)
        require(m_th >= 1, f"orig_mac60/{arch} C-38 TurnHolder missing")
        mbp = mfind("15GraphwarBackend7process")[0]
        mbrp = mfind("27GraphwarServerBrokerHandler7process")[0]
        mnt = mfind("19GraphwarTurnManager9next_turn")[0]
        if arch == "x86_64":
            c37_m = classify_x64_handoff(mread(mbp), mbp, mbrp)
            require(c37_m == ["jmp"], f"orig_mac60/x86_64 C-37 expected ['jmp'], got {c37_m}")
            c45_m = classify_x64_next_turn_loads(mread(mnt), mnt)
            require(c45_m["mode"] == "reloaded_in_loop", f"orig_mac60/x86_64 C-45 expected reloaded, got {c45_m}")
            out["orig_mac60_x86_64"] = {"C-37": c37_m, "C-38_turn_holder_syms": m_th, "C-45": c45_m}
        else:
            c37_m = classify_arm64_handoff(mread(mbp), mbp, mbrp)
            require(c37_m == ["b"], f"orig_mac60/arm64 C-37 expected ['b'], got {c37_m}")
            c45_m = classify_arm64_next_turn_loads(mread(mnt), mnt)
            require(c45_m["mode"] == "reloaded_in_loop", f"orig_mac60/arm64 C-45 expected reloaded, got {c45_m}")
            mss = mfind("24GraphwarGameStateManager9set_state")[0]
            c41_ss_m = classify_arm64_set_state_order(mread(mss), mss)
            require(c41_ss_m == "CPLRD", f"orig_mac60/arm64 C-41 expected CPLRD, got {c41_ss_m}")
            # Confirm Mac arm64 tag 44 loads 12345 (not Android 34125)
            mhs = mfind("26GraphwarRemoteEventHandler26handle_server_remote_event")[0]
            mhops = [(i.mnemonic, i.op_str) for i in md_a64.disasm(mread(mhs), mhs)]
            t44_hit = any(
                mhops[k : k + 3]
                == [
                    ("ldp", "d8, d9, [x19, #8]"),
                    ("ldp", "w20, w22, [x19, #0x18]"),
                    ("ldrb", "w23, [x19, #0x20]"),
                ]
                for k in range(len(mhops) - 2)
            )
            require(t44_hit, "orig_mac60/arm64 C-40 tag44 12345 window missing")
            out["orig_mac60_arm64"] = {
                "C-37": c37_m,
                "C-38_turn_holder_syms": m_th,
                "C-40_tag44": "12345",
                "C-41_set_state": c41_ss_m,
                "C-45": c45_m,
            }
    return out


# ---------------------------------------------------------------------------
# 6. Dual-Compiler (rustc 1.96.0 & 1.99.1) Proof for C-38
# ---------------------------------------------------------------------------

def _extract_asm_fn(asm: str, fn: str) -> list[str]:
    m_alias = re.search(rf"^(?:{re.escape(fn)}\s*=\s*(\S+)|\.set\s+{re.escape(fn)},\s*(\S+))$", asm, re.M)
    if m_alias:
        return _extract_asm_fn(asm, m_alias.group(1) or m_alias.group(2))
    m = re.search(
        rf"(?:^|\n){re.escape(fn)}:\n(.*?)(?=\n\t(?:\.seh_endproc|\.size\s+{re.escape(fn)}|\.(?:globl|def|section))|\Z)",
        asm,
        re.S,
    )
    require(m is not None, f"asm function missing: {fn}")
    return [line.strip() for line in m.group(1).splitlines() if line.strip() and not line.strip().startswith(".")]


def _win_ctor_tail_matches(lines: list[str]) -> bool:
    """Match the last two simple AT&T mov stores of Windows 2.0.60 GraphwarTurnData::new (§909)."""
    stores = [
        line
        for line in lines
        if re.match(r"mov\w*\s+.*,\s*(?:0x[0-9a-f]+|\d+)?\(%[a-z0-9]+\)$", line)
    ]
    return (
        re.fullmatch(
            r"movb\s+\$0, (?:88|0x58)\((%[a-z0-9]+)\)\nmovl\s+\$0, (?:32|0x20)\(\1\)",
            "\n".join(stores[-2:]),
        )
        is not None
    )


def audit_c38_dual_compiler(ref_dir: Path) -> dict[str, object]:
    lin96 = ref_dir / "rust-1.96-comparison/rustup/toolchains/1.96.0-x86_64-unknown-linux-gnu/bin/rustc"
    win96 = ref_dir / "rust-1.96-windows/toolchain/bin/rustc"
    tc99 = ref_dir / "rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin/rustc"
    for p in (lin96, win96, tc99):
        require(p.is_file(), f"missing rustc toolchain: {p}")

    # 6a. Enum equivalence + 4 representation negative controls on BOTH 1.96.0 and 1.99.1
    enum_src = r"""
#![crate_type = "lib"]
#![allow(dead_code)]
use std::collections::HashMap;
use std::num::NonZeroU32;
pub struct H1 { pub ids: Vec<u32>, pub current: usize }
#[derive(Clone, Copy, Default)] pub enum CustomOpt { #[default] Off, On(u32) }
#[derive(Clone, Copy)] pub enum CustomRev { On(u32), Off }
#[repr(C)] #[derive(Clone, Copy, Default)] pub enum CustomReprC { #[default] Off, On(u32) }
#[repr(u8)] #[derive(Clone, Copy, Default)] pub enum CustomReprU8 { #[default] Off, On(u32) }
#[derive(Clone, Copy, Default)] pub struct PairBoolU32 { pub active: bool, pub tick: u32 }
pub enum Mode { Seq = 0, Sim = 1 }
pub struct DOpt { pub r: H1, pub p: HashMap<u32, H1>, pub m: Mode, pub d: Option<u32> }
pub struct DCustom { pub r: H1, pub p: HashMap<u32, H1>, pub m: Mode, pub d: CustomOpt }
pub struct DRev { pub r: H1, pub p: HashMap<u32, H1>, pub m: Mode, pub d: CustomRev }
pub struct DReprC { pub r: H1, pub p: HashMap<u32, H1>, pub m: Mode, pub d: CustomReprC }
pub struct DReprU8 { pub r: H1, pub p: HashMap<u32, H1>, pub m: Mode, pub d: CustomReprU8 }
pub struct DNZ { pub r: H1, pub p: HashMap<u32, H1>, pub m: Mode, pub d: Option<NonZeroU32> }
pub struct DBool { pub r: H1, pub p: HashMap<u32, H1>, pub m: Mode, pub d: PairBoolU32 }
#[unsafe(no_mangle)] pub static SIZES: [u8; 7] = [
    std::mem::size_of::<DOpt>() as u8, std::mem::size_of::<DCustom>() as u8,
    std::mem::size_of::<DRev>() as u8, std::mem::size_of::<DReprC>() as u8,
    std::mem::size_of::<DReprU8>() as u8, std::mem::size_of::<DNZ>() as u8,
    std::mem::size_of::<DBool>() as u8,
];
#[unsafe(no_mangle)] #[inline(never)] pub fn init_opt(x: &mut DOpt) { x.d = None; }
#[unsafe(no_mangle)] #[inline(never)] pub fn init_custom(x: &mut DCustom) { x.d = CustomOpt::Off; }
#[unsafe(no_mangle)] #[inline(never)] pub fn init_rev(x: &mut DRev) { x.d = CustomRev::Off; }
#[unsafe(no_mangle)] #[inline(never)] pub fn init_reprc(x: &mut DReprC) { x.d = CustomReprC::Off; }
#[unsafe(no_mangle)] #[inline(never)] pub fn init_repru8(x: &mut DReprU8) { x.d = CustomReprU8::Off; }
#[unsafe(no_mangle)] #[inline(never)] pub fn init_bool(x: &mut DBool) { x.d = PairBoolU32::default(); }
#[unsafe(no_mangle)] #[inline(never)] pub fn read_opt(x: &DOpt) -> Option<u32> { x.d }
#[unsafe(no_mangle)] #[inline(never)] pub fn read_custom(x: &DCustom) -> CustomOpt { x.d }
#[unsafe(no_mangle)] #[inline(never)] pub fn read_reprc(x: &DReprC) -> CustomReprC { x.d }
#[unsafe(no_mangle)] #[inline(never)] pub fn read_repru8(x: &DReprU8) -> CustomReprU8 { x.d }
"""
    results: dict[str, object] = {}
    for label, rustc in (("rustc_196", lin96), ("rustc_199", tc99)):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "c38.rs"
            p.write_text(enum_src, encoding="utf-8")
            subprocess.run(
                [str(rustc), "--edition=2024", "-Awarnings", "-O", "--emit=asm,llvm-ir", str(p)],
                cwd=td,
                check=True,
            )
            asm = (Path(td) / "c38.s").read_text(encoding="utf-8")
            ll = (Path(td) / "c38.ll").read_text(encoding="utf-8")
        require('c"`````X`"' in ll, f"{label}: Option<NonZeroU32> 88B vs 96B mismatch")
        io = _extract_asm_fn(asm, "init_opt")
        ro = _extract_asm_fn(asm, "read_opt")
        require(_extract_asm_fn(asm, "init_custom") == io, f"{label}: CustomOpt init mismatch")
        require(_extract_asm_fn(asm, "init_reprc") == io, f"{label}: CustomReprC init mismatch")
        require(_extract_asm_fn(asm, "init_rev") != io, f"{label}: CustomRev negative not distinguished")
        require(_extract_asm_fn(asm, "init_repru8") != io, f"{label}: CustomReprU8 init negative not distinguished")
        require(_extract_asm_fn(asm, "init_bool") != io, f"{label}: PairBoolU32 negative not distinguished")
        require(_extract_asm_fn(asm, "read_custom") == ro, f"{label}: CustomOpt read mismatch")
        require(_extract_asm_fn(asm, "read_reprc") == ro, f"{label}: CustomReprC read mismatch")
        require(_extract_asm_fn(asm, "read_repru8") != ro, f"{label}: CustomReprU8 read negative not distinguished")
        results[label] = {"init_opt": io, "read_opt": ro, "equiv_class": ["Option<u32>", "CustomOpt", "CustomReprC"]}

    # 6b. 24-permutation Windows constructor tail check on BOTH 1.96.0 and 1.99.1
    fields = {
        "rotation": "TurnHolder",
        "players": "HashMap<u32, TurnHolder>",
        "mode": "TurnMode",
        "deadline": "Option<u32>",
    }
    perms = list(permutations(["rotation", "players", "mode", "deadline"]))
    p24_lines = [
        '#![crate_type = "lib"]',
        "#![allow(dead_code)]",
        "use std::collections::HashMap;",
        "pub enum TurnMode { SequentialTurns = 0, SimultaneousTurns = 1 }",
        "pub struct TurnHolder { pub ids: Vec<u32>, pub current: usize }",
    ]
    inits = "mode: TurnMode::SequentialTurns, rotation: TurnHolder { ids: Vec::new(), current: 0 }, players: HashMap::new(), deadline: None"
    for idx, perm in enumerate(perms):
        decls = ", ".join(f"{f}: {fields[f]}" for f in perm)
        p24_lines.append(f"pub struct D{idx} {{ {decls} }}")
        p24_lines.append(f"#[unsafe(no_mangle)] #[inline(never)] pub fn new_{idx}() -> D{idx} {{ D{idx} {{ {inits} }} }}")
    p24_src = "\n".join(p24_lines)

    for label, rustc in (("win_196_24perm", win96), ("win_199_24perm", tc99)):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "p24.rs"
            p.write_text(p24_src, encoding="utf-8")
            subprocess.run(
                [str(rustc), "--target", "x86_64-pc-windows-gnu", "--edition=2024", "-Awarnings", "-O", "--emit=asm", str(p)],
                cwd=td,
                check=True,
            )
            asm = (Path(td) / "p24.s").read_text(encoding="utf-8")
        matched = [
            perm
            for idx, perm in enumerate(perms)
            if _win_ctor_tail_matches(_extract_asm_fn(asm, f"new_{idx}"))
        ]
        require(
            matched == [("rotation", "players", "mode", "deadline")],
            f"{label}: expected unique 1/24 canonical order, got {matched}",
        )
        results[label] = {"matched_count": len(matched), "unique_order": list(matched[0])}

    # 6c. v0 inherent impl ordinal shift control on BOTH 1.96.0 and 1.99.1
    macro_impl = "macro_rules! extra { () => { impl C { fn f(self)->bool{true} } } } extra!();"
    for label, rustc in (("v0_196", lin96), ("v0_199", tc99)):
        for tag, pre_data, mid, want in (
            ("clean", "", "", ("M", "Ms_")),
            ("macro", macro_impl, "", ("M", "Ms_")),
            ("pre_custom", "impl C { #[inline(always)] fn f(self)->bool{true} }", "", ("Ms_", "Ms0_")),
            ("mid_custom", "", "impl C { #[inline(always)] fn f(self)->bool{true} }", ("M", "Ms0_")),
        ):
            v0_src = (
                '#![crate_type = "rlib"]\n#![allow(dead_code)]\n'
                "pub enum C { A, B(u32) }\npub struct D(usize);\n"
                f"{pre_data}\n"
                "impl D { #[inline(never)] pub fn g(&self) -> usize { self.0 } }\n"
                f"{mid}\n"
                "pub struct M(D);\n"
                "impl M { #[inline(never)] pub fn n(&self) -> usize { self.0.g() } }\n"
            )
            with tempfile.TemporaryDirectory() as td:
                p = Path(td) / "v0.rs"
                p.write_text(v0_src, encoding="utf-8")
                rlib = Path(td) / "libv0.rlib"
                subprocess.run(
                    [str(rustc), "--edition=2024", "-Awarnings", "-O", "-Csymbol-mangling-version=v0", "-o", str(rlib), str(p)],
                    check=True,
                )
                nm = subprocess.check_output(["nm", "--defined-only", str(rlib)], text=True, stderr=subprocess.DEVNULL)
                got: dict[str, str] = {}
                for line in nm.splitlines():
                    ps = line.split()
                    if len(ps) == 3 and ("1g" in ps[2] or "1n" in ps[2]):
                        m = re.match(r"_RNv(M(?:s[0-9a-zA-Z]*_)?)Cs[0-9a-zA-Z]+_2v0NtB[0-9a-zA-Z]*_1([DM])1([gn])$", ps[2])
                        if m:
                            got[m[2]] = m[1]
                require((got.get("D"), got.get("M")) == want, f"{label}/{tag}: {got} != {want}")
        results[label] = {"clean_macro": ["M", "Ms_"], "explicit_shift_rejected": True}

    return results


# ---------------------------------------------------------------------------
# 7. Optional Compiled Player Builds Verification (rustc 1.96.0 & 1.99.1)
# ---------------------------------------------------------------------------

def audit_player_builds(builds_dir: Path) -> dict[str, object]:
    cs = _import_capstone()
    md_a64 = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    md_x64 = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md_x64.detail = True
    require(builds_dir.is_dir(), f"missing player builds dir: {builds_dir}")
    report: dict[str, object] = {}

    for name in ("linux96.so", "linux99.so", "linux96-cgu1.so", "linux99-cgu1.so", "linux96-c45bind.so", "linux99-c45bind.so"):
        p = builds_dir / name
        if not p.is_file():
            continue
        e = MiniElf64(p)
        rels = e.relative_relocs()
        fdes = e.eh_frame_bounds()
        syms, _, _, _ = nm_demangled_text_syms(p)
        bp = pick_unique_sym(syms, "GraphwarBackend::process")
        brp = pick_unique_sym(syms, "GraphwarServerBrokerHandler::process")
        lo, hi = fdes[bp]
        c37 = classify_x64_handoff(e.read(lo, hi - lo), lo, brp, rels)
        require(c37 == ["jmp"], f"{name}: C-37 expected ['jmp'], got {c37}")
        nt = pick_unique_sym(syms, "GraphwarTurnManager::next_turn")
        nlo, nhi = fdes[nt]
        c45 = classify_x64_next_turn_loads(e.read(nlo, nhi - nlo), nlo)
        if name.endswith("-cgu1.so"):
            require(c45["mode"] == "cached_after_empty_check", f"{name}: expected cached_after_empty_check, got {c45}")
        elif name.endswith("-c45bind.so"):
            require(c45["mode"] == "unconditional_before_empty_check", f"{name}: expected unconditional_before_empty_check, got {c45}")
        else:
            require(c45["mode"] == "reloaded_in_loop", f"{name}: expected reloaded_in_loop, got {c45}")
        entry: dict[str, object] = {"C-37": c37, "C-45": c45}
        if name in ("linux96.so", "linux99.so"):
            hs = pick_unique_sym(syms, "GraphwarRemoteEventHandler::handle_server_remote_event")
            hlo, hhi = fdes[hs]
            hops = list(md_x64.disasm(e.read(hlo, hhi - hlo), hlo))

            def _call_tgt(ins):
                if ins.mnemonic == "call" and ins.operands:
                    op = ins.operands[0]
                    if op.type == cs.x86.X86_OP_IMM:
                        return op.imm
                    if op.type == cs.x86.X86_OP_MEM and ins.reg_name(op.mem.base) == "rip":
                        return rels.get(ins.address + ins.size + op.mem.disp)
                return None

            sn = pick_unique_sym(syms, "GraphwarNameManager::set_name")
            sn_idx = next(i for i, x in enumerate(hops) if _call_tgt(x) == sn)
            pcall = max(j for j in range(max(0, sn_idx - 35), sn_idx) if hops[j].mnemonic == "call")
            pre_offs = [
                re.search(r"\+\s*(8|0x[0-9a-f]+)\]", x.op_str).group(1)
                for x in hops[pcall - 7 : pcall]
                if x.mnemonic == "mov" and re.search(r"\+\s*(8|0x10|0x20)\]", x.op_str)
            ]
            require(pre_offs == ["0x20", "8", "0x10"], f"{name}: C-39 tag60 pre order mismatch: {pre_offs}")
            ae = pick_unique_sym(syms, "GraphwarEffectManager::add_effect")
            ae_idx = next(i for i, x in enumerate(hops) if _call_tgt(x) == ae)
            ae_pcall = max(j for j in range(max(0, ae_idx - 35), ae_idx) if hops[j].mnemonic == "call")
            t44_pairs = [
                (m.group(1), m.group(2))
                for x in hops[ae_pcall - 8 : ae_pcall]
                if x.mnemonic.startswith(("mov", "vmov"))
                for m in (re.search(r"\[([a-z0-9]+)\s*\+\s*(8|0x10|0x18|0x1c|0x20)\]", x.op_str),)
                if m is not None and m.group(1) not in ("rsp", "rbp", "rip")
            ]
            ev_reg = next((r for r, o in t44_pairs if o == "8"), None)
            t44_offs = [o for r, o in t44_pairs if r == ev_reg]
            require(
                t44_offs in (["8", "0x18", "0x1c", "0x20"], ["8", "0x10", "0x18", "0x1c", "0x20"]),
                f"{name}: C-40 tag44 order mismatch: {t44_offs}",
            )
            entry["C-39_tag60"] = "32_8_16_two_phase"
            entry["C-40_tag44"] = "12345"
        report[name] = entry

    for name in ("arm96.so", "arm99.so", "arm96-cgu1.so", "arm99-cgu1.so"):
        p = builds_dir / name
        if not p.is_file():
            continue
        e = MiniElf64(p)
        syms, by_addr, _, _ = nm_demangled_text_syms(p)
        addrs = sorted(by_addr)

        def fn_bytes(va: int, cap: int = 0x5000) -> bytes:
            idx = addrs.index(va)
            sp = min((addrs[idx + 1] - va) if idx + 1 < len(addrs) else cap, cap)
            return e.read(va, sp)

        bp = pick_unique_sym(syms, "GraphwarBackend::process")
        brp = pick_unique_sym(syms, "GraphwarServerBrokerHandler::process")
        c37 = classify_arm64_handoff(fn_bytes(bp), bp, brp)
        require(c37 == ["b"], f"{name}: C-37 expected ['b'], got {c37}")
        nt = pick_unique_sym(syms, "GraphwarTurnManager::next_turn")
        c45 = classify_arm64_next_turn_loads(fn_bytes(nt), nt)
        if name.endswith("-cgu1.so"):
            require(c45["mode"] == "cached_preheader", f"{name}: expected cached_preheader, got {c45}")
        else:
            require(c45["mode"] == "reloaded_in_loop", f"{name}: expected reloaded_in_loop, got {c45}")
        ss = pick_unique_sym(syms, "GraphwarGameStateManager::set_state")
        c41_ss = classify_arm64_set_state_order(fn_bytes(ss, 0x1000), ss)
        rep = pick_optional_sym(syms, "GraphwarGameStateManager::report_fired_function")
        hs = pick_unique_sym(syms, "GraphwarRemoteEventHandler::handle_server_remote_event")
        hops = list(md_a64.disasm(fn_bytes(hs, 0x5000), hs))
        # C-41 tag 33 borrow-guard check
        if name.endswith("-cgu1.so"):
            require(c41_ss == "LCPRD", f"{name}: C-41 expected LCPRD under CGU=1, got {c41_ss}")
            require(rep is not None, f"{name}: C-41 expected standalone report_fired_function under CGU=1")
            rep_idx = next(i for i, x in enumerate(hops) if x.mnemonic == "bl" and x.op_str == f"#{rep:#x}")
            pre_rep = [(x.mnemonic, x.op_str) for x in hops[max(0, rep_idx - 8) : rep_idx]]
            require(
                any(m == "str" and "[x21, #0x10]" in o for m, o in pre_rep),
                f"{name}: C-41 expected exclusive borrow store before bl report_fired_function: {pre_rep}",
            )
            c41_tag33 = "post_borrow_standalone_call"
        else:
            require(c41_ss == "CPLRD" and rep is None, f"{name}: C-41 expected CPLRD + inlined report, got {c41_ss}/{rep}")
            idx70 = next(
                i
                for i, x in enumerate(hops)
                if x.mnemonic == "ldr" and x.op_str == "x12, [x21, #0x70]"
            )
            prev_op = hops[idx70 - 1]
            next2 = [(x.mnemonic, x.op_str) for x in hops[idx70 + 1 : idx70 + 3]]
            require(
                prev_op.mnemonic == "cbnz"
                and next2 == [("mov", "x8, #-1"), ("str", "x8, [x21, #0x10]")],
                f"{name}: C-41 tag33 pending_fire.len must be strictly post-cbnz: prev={prev_op.mnemonic}, next={next2}",
            )
            c41_tag33 = "post_cbnz_inlined_no_conflict_exec"
        # C-39 tag 60
        sn = pick_unique_sym(syms, "GraphwarNameManager::set_name")
        sn_idx = next(i for i, x in enumerate(hops) if x.mnemonic == "bl" and x.op_str == f"#{sn:#x}")
        sn_bl = max(j for j in range(max(0, sn_idx - 25), sn_idx) if hops[j].mnemonic == "bl")
        c39 = classify_arm64_c39_pre_order([(x.mnemonic, x.op_str) for x in hops[sn_bl - 4 : sn_bl]])
        expected_c39 = "single_phase_full_preread" if name.endswith("-cgu1.so") else "8_32_16_two_phase"
        require(c39 == expected_c39, f"{name}: C-39 expected {expected_c39}, got {c39}")
        ae = pick_optional_sym(syms, "GraphwarEffectManager::add_effect")
        se = pick_optional_sym(syms, "GraphwarEntityEffectManager::set_entity_effect")
        if name == "arm96.so":
            require(ae is None and se is not None, f"{name}: C-40 expected inlined add_effect + standalone set_entity_effect")
            c40_tag44 = "inlined_add_effect"
        elif name == "arm99.so":
            require(ae is not None and se is None, f"{name}: C-40 expected standalone add_effect + inlined set_entity_effect")
            ae_idx = next(i for i, x in enumerate(hops) if x.mnemonic == "bl" and x.op_str == f"#{ae:#x}")
            ae_bl = max(j for j in range(max(0, ae_idx - 25), ae_idx) if hops[j].mnemonic == "bl")
            c40_tag44 = classify_arm64_tag44_order([(x.mnemonic, x.op_str) for x in hops[ae_bl - 5 : ae_bl]])
            require(c40_tag44 == "12534", f"{name}: C-40 tag44 expected 12534, got {c40_tag44}")
        else:
            require(ae is not None and se is not None, f"{name}: C-40 expected standalone add_effect + set_entity_effect under CGU=1")
            ae_idx = next(i for i, x in enumerate(hops) if x.mnemonic == "bl" and x.op_str == f"#{ae:#x}")
            ae_bl = max(j for j in range(max(0, ae_idx - 25), ae_idx) if hops[j].mnemonic == "bl")
            c40_tag44 = classify_arm64_tag44_order([(x.mnemonic, x.op_str) for x in hops[ae_bl - 5 : ae_bl]])
            require(c40_tag44 == "12534", f"{name}: C-40 tag44 expected 12534, got {c40_tag44}")
        report[name] = {
            "C-37": c37,
            "C-39_tag60": c39,
            "C-40_standalone_ae": ae is not None,
            "C-40_standalone_se": se is not None,
            "C-40_tag44": c40_tag44,
            "C-41_set_state": c41_ss,
            "C-41_tag33": c41_tag33,
            "C-41_standalone_report": rep is not None,
            "C-45": c45,
        }

    for name in ("win96.dll", "win99.dll"):
        p = builds_dir / name
        if not p.is_file():
            continue
        pe = MiniPe64(p)
        pdata = pe.pdata()
        syms, _, _, _ = nm_demangled_text_syms(p)
        bp = pick_unique_sym(syms, "GraphwarBackend::process")
        brp = pick_unique_sym(syms, "GraphwarServerBrokerHandler::process")
        lo, hi = pdata[bp]
        c37 = classify_x64_handoff(pe.read(lo, hi - lo), lo, brp)
        require(c37 == ["jmp"], f"{name}: C-37 expected ['jmp'], got {c37}")
        nt = pick_unique_sym(syms, "GraphwarTurnManager::next_turn")
        nlo, nhi = pdata[nt]
        c45 = classify_x64_next_turn_loads(pe.read(nlo, nhi - nlo), nlo)
        require(c45["mode"] == "reloaded_in_loop", f"{name}: C-45 expected reloaded_in_loop, got {c45}")
        hs = pick_unique_sym(syms, "GraphwarRemoteEventHandler::handle_server_remote_event")
        hlo, hhi = pdata[hs]
        hops = list(md_x64.disasm(pe.read(hlo, hhi - hlo), hlo))
        sn = pick_unique_sym(syms, "GraphwarNameManager::set_name")
        sn_idx = next(
            i for i, x in enumerate(hops)
            if x.mnemonic == "call" and x.operands and x.operands[0].type == cs.x86.X86_OP_IMM and x.operands[0].imm == sn
        )
        pcall = max(j for j in range(max(0, sn_idx - 35), sn_idx) if hops[j].mnemonic == "call")
        pre_offs = [
            re.search(r"\+\s*(8|0x[0-9a-f]+)\]", x.op_str).group(1)
            for x in hops[pcall - 7 : pcall]
            if x.mnemonic == "mov" and re.search(r"\+\s*(8|0x10|0x20)\]", x.op_str)
        ]
        require(pre_offs == ["0x20", "8", "0x10"], f"{name}: C-39 tag60 pre order mismatch: {pre_offs}")
        win_entry: dict[str, object] = {"C-37": c37, "C-39_tag60": "32_8_16_two_phase", "C-45": c45}
        if name == "win99.dll":
            ae = pick_unique_sym(syms, "GraphwarEffectManager::add_effect")
            ae_idx = next(
                i for i, x in enumerate(hops)
                if x.mnemonic == "call" and x.operands and x.operands[0].type == cs.x86.X86_OP_IMM and x.operands[0].imm == ae
            )
            ae_pcall = max(j for j in range(max(0, ae_idx - 35), ae_idx) if hops[j].mnemonic == "call")
            t44_pairs = [
                (m.group(1), m.group(2))
                for x in hops[ae_pcall - 8 : ae_pcall]
                if x.mnemonic.startswith(("mov", "vmov"))
                for m in (re.search(r"\[([a-z0-9]+)\s*\+\s*(8|0x10|0x18|0x1c|0x20)\]", x.op_str),)
                if m is not None and m.group(1) not in ("rsp", "rbp", "rip")
            ]
            ev_reg = next((r for r, o in t44_pairs if o == "8"), None)
            t44_offs = [o for r, o in t44_pairs if r == ev_reg]
            require(
                t44_offs in (["8", "0x18", "0x1c", "0x20"], ["8", "0x10", "0x18", "0x1c", "0x20"]),
                f"{name}: C-40 tag44 order mismatch: {t44_offs}",
            )
            win_entry["C-40_tag44"] = "12345"
        report[name] = win_entry

    require(bool(report), f"no recognized player builds found in {builds_dir}")
    return report


# ---------------------------------------------------------------------------
# 8. Adversarial Negative Controls (--negative)
# ---------------------------------------------------------------------------

def run_negatives(tsv_path: Path, ref_dir: Path | None, *, repo_root: Path = REPO_ROOT) -> list[str]:
    passed: list[str] = []

    # Neg 1: TSV missing row rejected
    raw_tsv = tsv_path.read_text(encoding="utf-8")
    drop_last = "\n".join(raw_tsv.splitlines()[:-1]) + "\n"
    expect_rejection("missing C-45 row", audit_tsv_text, drop_last, repo_root=repo_root)
    passed.append("neg1_tsv_missing_row")

    # Neg 2: TSV invalid evidence grade rejected
    bad_grade = raw_tsv.replace("\t观测\t", "\t自测通过\t", 1)
    expect_rejection("invalid evidence grade", audit_tsv_text, bad_grade, repo_root=repo_root)
    passed.append("neg2_tsv_invalid_grade")

    # Neg 2b: TSV C-38 grade inflation (推断 -> 逐位) rejected
    inflated_c38 = raw_tsv.replace("\t推断\t", "\t逐位\t", 1)
    expect_rejection("C-38 grade inflation to 逐位", audit_tsv_text, inflated_c38, repo_root=repo_root)
    passed.append("neg2b_tsv_c38_grade_inflation")

    # Neg 2c: TSV bogus src_change_verdict rejected
    fake_verdict = raw_tsv.replace("none_already_aligned", "REWRITE_SRC_IMMEDIATELY", 1)
    expect_rejection("bogus src_change_verdict", audit_tsv_text, fake_verdict, repo_root=repo_root)
    passed.append("neg2c_tsv_fake_verdict")

    # Neg 2d: TSV falsified originals_2060_summary rejected
    fake_summary = raw_tsv.replace("All 5 2.0.60 originals tailcall", "FAKE_ALL_5_CALL_NOT_TAILCALL", 1)
    expect_rejection("falsified originals_2060_summary", audit_tsv_text, fake_summary, repo_root=repo_root)
    passed.append("neg2d_tsv_fake_summary")

    # Neg 3: TSV forbidden path leak rejected
    leaked = raw_tsv + "# " + FORBIDDEN_LITERALS[0] + "user/leak\n"
    expect_rejection("forbidden home path leak", audit_tsv_text, leaked, repo_root=repo_root)
    passed.append("neg3_tsv_path_leak")

    # Neg 4: C-37 source mutated with post-broker work outside broker_blk rejected
    backend_src = (repo_root / "src/graphwar_backend.rs").read_text(encoding="utf-8")
    m = re.search(r"\bpub\s+fn\s+process\s*\(", backend_src)
    require(m is not None, "backend::process missing")
    blk = _extract_brace_block(backend_src, m.start())
    mut_blk = blk[:-1] + "\n        self.room_name.clear();\n    }"
    mut_backend = backend_src.replace(blk, mut_blk, 1)
    expect_rejection("C-37 non-tail statement after broker_blk", audit_c37_source, mut_backend)
    passed.append("neg4_c37_nontail_source")

    # Neg 4b: C-37 source mutated with unconditional statement INSIDE broker_blk after broker.process() rejected
    mut_inner = backend_src.replace(
        "            #[cfg(not(feature = \"player-build\"))]\n            self.record_broker_diagnostics(&tick);",
        "            self.room_name.clear();\n            #[cfg(not(feature = \"player-build\"))]\n            self.record_broker_diagnostics(&tick);",
        1,
    )
    require(mut_inner != backend_src, "neg4b target pattern missing")
    expect_rejection("C-37 non-tail statement inside broker_blk", audit_c37_source, mut_inner)
    passed.append("neg4b_c37_nontail_inside_broker_blk")

    # Neg 5: C-45 source mutated with pre-loop event_queue binding rejected
    turn_src = (repo_root / "src/graphwar_turn_manager.rs").read_text(encoding="utf-8")
    life_src = (repo_root / "src/graphwar_life_manager.rs").read_text(encoding="utf-8")
    mut_turn = turn_src.replace(
        "TurnMode::SimultaneousTurns => {\n                    let mut removed = Vec::new();",
        "TurnMode::SimultaneousTurns => {\n                    let event_queue: &RefCell<GraphwarEventQueue> = &self.event_queue;\n                    let mut removed = Vec::new();",
        1,
    )
    expect_rejection("C-45 pre-loop binding", audit_c45_source, mut_turn, life_src)
    passed.append("neg5_c45_preloop_binding_source")

    if ref_dir is not None and (ref_dir / "game/libgraphwarrust.so").is_file():
        # Neg 6: Binary mutation of orig_linux C-37 jmp -> call detected
        lelf = MiniElf64(ref_dir / "game/libgraphwarrust.so")
        lrels = lelf.relative_relocs()
        lfdes = lelf.eh_frame_bounds()
        bp_lo, bp_hi = lfdes[0x515DC0]
        bp_mut = bytearray(lelf.read(bp_lo, bp_hi - bp_lo))
        off = 0x516177 - bp_lo
        require(bp_mut[off : off + 2] == b"\xff\x25", "expected FF 25 jmp [rip+disp]")
        bp_mut[off + 1] = 0x15  # FF 15 = call [rip+disp]
        broker_target = lrels[0x516177 + 6 + 0x4A5BF3]
        got = classify_x64_handoff(bytes(bp_mut), bp_lo, broker_target, lrels)
        require(got == ["call"], f"neg6 expected ['call'], got {got}")
        passed.append("neg6_linux_c37_jmp_to_call_mutation")

        # Neg 7: Binary mutation of orig_linux C-45 next_turn NOP -> in-loop mov rdi, [r15+8]
        nt_lo, nt_hi = lfdes[0x463DA0]
        nt_mut = bytearray(lelf.read(nt_lo, nt_hi - nt_lo))
        require(nt_mut[0x14C:0x150] == bytes.fromhex("0f1f4000"), "expected 4B nop at +0x14c")
        nt_mut[0x14C:0x150] = bytes.fromhex("498b7f08")  # mov rdi, [r15+8]
        res_nt = classify_x64_next_turn_loads(bytes(nt_mut), nt_lo)
        require(res_nt["mode"] == "reloaded_in_loop", f"neg7 failed to detect reloaded: {res_nt}")
        passed.append("neg7_linux_c45_cached_to_reloaded_mutation")

        # Neg 8: Binary mutation of orig_android C-41 set_state CPRLD -> CPLRD detected
        and_path = ref_dir / "steam/android-2.0.60/libgraphwarrust.so"
        aelf = MiniElf64(and_path)
        asyms, aby_addr, _, _ = nm_demangled_text_syms(and_path)
        ass = pick_unique_sym(asyms, "GraphwarGameStateManager::set_state")
        aaddrs = sorted(aby_addr)
        sp = min(aaddrs[aaddrs.index(ass) + 1] - ass, 0x1000)
        ss_mut = bytearray(aelf.read(ass, sp))
        # Swap +0x138 (str x8, [x20, #0x10]) with +0x13c (str x9, [x21, #0x10])? Find exact offsets dynamically.
        cs = _import_capstone()
        md_a64 = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        ops = list(md_a64.disasm(bytes(ss_mut), ass))
        rel_i = next(x.address - ass for x in ops if x.mnemonic == "str" and "[x20, #0x10]" in x.op_str and x.address - ass > 0x120)
        len_i = next(x.address - ass for x in ops if x.mnemonic == "str" and "[x21, #0x10]" in x.op_str and x.address - ass > 0x120)
        ss_mut[rel_i : rel_i + 4], ss_mut[len_i : len_i + 4] = ss_mut[len_i : len_i + 4], ss_mut[rel_i : rel_i + 4]
        mut_order = classify_arm64_set_state_order(bytes(ss_mut), ass)
        require(mut_order == "CPLRD", f"neg8 expected CPLRD after swap, got {mut_order}")
        passed.append("neg8_android_c41_cprld_to_cplrd_mutation")

        # Neg 9: Binary mutation of orig_mac60/x86_64 C-45 in-loop loads -> NOPs flips reloaded -> unknown/cached
        mac_path = ref_dir / "macos/Graphwar.app/Contents/Frameworks/libgraphwarrust.dylib"
        mslices = parse_macho_fat(mac_path)
        (taddr, tsize, toff), msyms = parse_macho_slice(mslices["x86_64"])
        starts = sorted({v for v, _ in msyms if taddr <= v < taddr + tsize})
        mnt = [v for v, n in msyms if "19GraphwarTurnManager9next_turn" in n and taddr <= v < taddr + tsize][0]
        msp = starts[starts.index(mnt) + 1] - mnt
        mcode = bytearray(mslices["x86_64"][toff + (mnt - taddr) : toff + (mnt - taddr) + msp])
        md_x64 = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        for ins in md_x64.disasm(bytes(mcode), mnt):
            if ins.address - mnt in (0x222, 0x274):
                o = ins.address - mnt
                mcode[o : o + ins.size] = b"\x90" * ins.size
        mres = classify_x64_next_turn_loads(bytes(mcode), mnt)
        require(mres["mode"] != "reloaded_in_loop", f"neg9 failed to detect NOPped mac loads: {mres}")
        passed.append("neg9_mac60_c45_reloaded_nop_mutation")

    return passed


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", help="Run TSV, source, originals, and dual-compiler audits")
    ap.add_argument("--negative", action="store_true", help="Run adversarial negative controls")
    ap.add_argument("--tsv", type=Path, default=DEFAULT_TSV, help="Path to discrimination TSV")
    ap.add_argument("--ref-dir", type=Path, default=None, help="Override .reference directory")
    ap.add_argument("--player-builds-dir", type=Path, default=None, help="Optional directory of compiled 1.96/1.99 player builds")
    ap.add_argument("--skip-originals", action="store_true", help="Skip 5-binary original inspection")
    ap.add_argument("--skip-compiler-proof", action="store_true", help="Skip live rustc 1.96.0/1.99.1 C-38 proof")
    ap.add_argument("--summary-json", type=Path, default=None, help="Write JSON summary")
    args = ap.parse_args()
    if not (args.check or args.negative):
        ap.error("specify at least one of --check or --negative")

    ref_dir = args.ref_dir.resolve() if args.ref_dir else resolve_reference_dir(REPO_ROOT)
    summary: dict[str, object] = {}

    if args.check:
        rows = audit_tsv(args.tsv, repo_root=REPO_ROOT)
        summary["tsv_rows"] = len(rows)
        summary["sources"] = audit_all_sources(REPO_ROOT)
        if not args.skip_originals:
            summary["originals"] = audit_originals(ref_dir)
        if not args.skip_compiler_proof:
            summary["c38_dual_compiler"] = audit_c38_dual_compiler(ref_dir)
        if args.player_builds_dir is not None:
            summary["player_builds"] = audit_player_builds(args.player_builds_dir)
        print(
            f"PASS c37_c45_discrim_audit --check: {len(rows)}/6 conflicts audited "
            f"(sources=6/6, originals={'5/5' if 'originals' in summary else 'skipped'}, "
            f"c38_dual_compiler={'1.96+1.99' if 'c38_dual_compiler' in summary else 'skipped'}, "
            f"player_builds={len(summary.get('player_builds', {}))})"
        )

    if args.negative:
        neg_ref = None if args.skip_originals else ref_dir
        neg = run_negatives(args.tsv, neg_ref, repo_root=REPO_ROOT)
        summary["negatives"] = neg
        print(f"PASS c37_c45_discrim_audit --negative: {len(neg)}/{len(neg)} adversarial controls rejected")

    if args.summary_json is not None:
        args.summary_json.parent.mkdir(parents=True, exist_ok=True)
        args.summary_json.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
