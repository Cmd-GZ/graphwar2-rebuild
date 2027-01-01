"""Conservation verification, canonicalization, strict polling-regex filtering, and ledger comparison."""
from __future__ import annotations

import bisect
from collections import Counter
import hashlib
from itertools import groupby
import re

from id_lifetime_analysis import require

from hashmap_order_static import (
    DEV_DIAG_FIRST_FRAME_MARKERS,
    DEV_DIAG_MARKERS,
    GDEXT_REB_MARKERS,
    ORIG_FN_NAMES,
    ORIG_GDEXT_SITES,
    TEXTURE_LOADER_ORDER,
    find_orig_fde,
)


STARTUP_PHASES = frozenset({"pre_dlopen", "boot_ready"})


def resolve_rebuilt_frame(syms: list[tuple[int, int, str]], starts: list[int], rva: int) -> str:
    i = bisect.bisect_right(starts, rva) - 1
    if i >= 0 and syms[i][0] <= rva < syms[i][1]:
        return syms[i][2]
    return f"0x{rva:x}"


def extract_map_type(frames: list[str]) -> str:
    for f in frames:
        m = re.search(r"<std::collections::hash::(map::HashMap|set::HashSet)<(.+?)>(?:>| as )", f)
        if m:
            kind = "HashMap" if "HashMap" in m.group(1) else "HashSet"
            inner = re.sub(r"gw2_rebuild::[a-z0-9_]+::", "", m.group(2))
            inner = re.sub(r"godot_core::[a-z0-9_:]+::", "gd::", inner)
            inner = re.sub(r"alloc::[a-z0-9_:]+::", "", inner)
            inner = re.sub(r"core::[a-z0-9_:]+::", "", inner)
            return f"{kind}<{inner[:70]}>"
    return ""


# The normal display truncates the value type of this map. Match the
# constructor and its direct loader before losing that information.
_METHOD_MAP = (
    "<std::collections::hash::map::HashMap<godot_ffi::extras::lazy_keys::ClassMethodKey, "
    "godot_ffi::toolbox::ClassMethodBind>>::new"
)
_METHOD_LOADS = frozenset(
    f"<godot_ffi::gen::table_{name.lower()}_classes::Class{name}MethodTable>::load"
    for name in ("Core", "Servers", "Scene", "Editor")
)
_METHOD_LABELS = frozenset(f"{_METHOD_MAP} @ {load}" for load in _METHOD_LOADS)
_LIVE_OWNER = (
    "<gw2_rebuild::_scaffold::live_client_diagnostics::LiveClientDiagnostics "
    "as core::default::Default>::default"
)
_LIVE_DEFAULTS = frozenset(
    f"<std::collections::hash::{kind} as core::default::Default>::default"
    for kind in ("set::HashSet<u16>", "map::HashMap<alloc::string::String, u32>", "map::HashMap<u32, u32>")
)


def simplify_rebuilt_stack(frames: list[str]) -> str:
    mtype = extract_map_type(frames)
    # Stale frames in a fuzzy trace can hide the first project owner.
    if mtype in ("HashSet<u16>", "HashMap<String, u32>", "HashMap<u32, u32>") or _METHOD_MAP in frames:
        for i, frame in enumerate(frames):
            if "gw2_rebuild::" in frame:
                break
            if not frame.startswith("<std::collections::hash::"):
                continue
            if frame == _METHOD_MAP and i + 1 < len(frames) and frames[i + 1] in _METHOD_LOADS:
                return f"{_METHOD_MAP} @ {frames[i + 1]}"
            if frame in _LIVE_DEFAULTS:
                owner = next((f for f in frames[i + 1:] if "gw2_rebuild::" in f), "")
                if owner == _LIVE_OWNER:
                    return f"{mtype} @ {owner}"
            break
    # Control handle checks can occupy all three retained frames before
    # HashMap::new. Discard only those checks before this exact map type.
    if mtype == "HashMap<u32, FunctionData>":
        table = "<std::collections::hash::map::HashMap<u32, gw2_rebuild::function_drawer::FunctionData>>::new"
        if table in frames:
            control = "<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::control::re_export::Control>>::"
            noise = {control + tail for tail in ("instance_id_unchecked::{closure#0}", "is_ref_counted", "refc_init")}
            first = frames.index(table)
            frames = [f for f in frames[:first] if f not in noise] + frames[first:]
    skip_substrings = (
        "RandomState>::new", "RandomState as core::default::Default",
        "LocalKey<", "Storage<", "HashMap<", "HashSet<",
        "core::ops::function::FnOnce", "core::default::Default",
        "hashbrown::", "core::ptr::drop_glue", "alloc::alloc::",
        "RcInnerPtr", "RcInner<", "WeakInner", "BorrowRef", "MutexGuard",
        "poison::Flag", "box_new_uninit", "_mm_movemask", "as core::clone::Clone>::clone",
        "ToOwned>::to_owned", "IntoIter<", "alloc::vec::Vec<", "core::cell::RefCell<",
        "core::option::Option<", "core::result::Result<", "core::slice::",
        "core::iter::", "std::sync::", "core::mem::", "core::ptr::",
    )
    useful = []
    for f in frames:
        # A fuzzy backtrace can start at this allocation helper. It cannot
        # construct a map and would hide the first actual caller.
        if f == "<alloc::raw_vec::RawVecInner>::current_memory":
            continue
        if any(s in f for s in skip_substrings):
            continue
        cleaned = re.sub(r"gw2_rebuild::[a-z0-9_]+::", "", f)
        if cleaned not in useful:
            useful.append(cleaned)
        if len(useful) >= 3:
            break
    if not useful:
        # A stray Default frame alone cannot identify a diagnostic table.
        useful = [f for f in frames[:3] if f != _LIVE_OWNER]
    caller_str = " <- ".join(useful)
    return f"{mtype} @ {caller_str}" if mtype else caller_str


def release_site_ordinals(sites: list[dict]) -> dict[int, int]:
    """First map per write in address order, local to each optimized function.

    LLVM can combine adjacent initializations into one increment. A site's
    rank is still static so a reordered execution cannot renumber itself.
    """
    ranks: dict[int, int] = {}
    counts: Counter[int] = Counter()
    for site in sorted(sites, key=lambda s: s["addr"]):
        addr, fn, delta = site["addr"], site["fn"], site["delta"]
        require(addr not in ranks, f"duplicate k0 write at {addr:#x}")
        require(type(delta) is int and delta > 0, f"invalid k0 increment at {addr:#x}: {delta}")
        ranks[addr] = counts[fn]
        counts[fn] += delta
    return ranks


def annotate_and_verify(
    target: str,
    trace: dict,
    orig_fdes: list[tuple[int, int]],
    rebuilt_syms: list[tuple[int, int, str]],
    release_fn_names: dict[int, str] | None = None,
    release_site_ranks: dict[int, int] | None = None,
) -> dict:
    """Verify 100% k0 conservation (including initial getrandom(16) seed) on every thread."""
    sym_starts = [s[0] for s in rebuilt_syms]
    rel_names = release_fn_names or {}
    rel_ranks = release_site_ranks or {}
    by_tid: dict[int, list[dict]] = {}
    for ev in trace["map_inits"]:
        by_tid.setdefault(ev["tid"], []).append(ev)

    seeds_by_tid: dict[int, list[dict]] = {}
    for e in trace["entropy"]:
        if e["kind"] == "hash16":
            seeds_by_tid.setdefault(e["tid"], []).append(e)

    roles_by_tid: dict[int, str] = {}
    for ev in trace["lifecycle"]:
        if ev["role"].startswith(("server#", "search#", "main")):
            roles_by_tid[ev["tid"]] = ev["role"]
    for ev in trace["map_inits"]:
        if ev["tid"] not in roles_by_tid or roles_by_tid[ev["tid"]].startswith("tid:"):
            roles_by_tid[ev["tid"]] = ev["role"]

    ledgers: dict[str, dict] = {}
    conservation_gaps: list[dict] = []

    for tid, evs in sorted(by_tid.items(), key=lambda kv: kv[1][0]["seq"]):
        role = roles_by_tid.get(tid, evs[0]["role"])
        ledger_key = role
        if ledger_key in ledgers:
            ledger_key = f"{role}@{tid}"
        seeds = seeds_by_tid.get(tid, [])
        first_k0 = int(evs[0]["k0"])
        if not seeds:
            conservation_gaps.append(dict(
                role=ledger_key, tid=tid, idx=-1,
                reason="missing_seed_getrandom16",
                expected_k0="seed", got_k0=hex(first_k0),
                diff=0, phase=evs[0]["phase"], site=hex(evs[0]["site"]),
            ))
            seed_k0 = first_k0
        else:
            seed_k0 = int(seeds[0]["k0"])
        prev_expected = seed_k0
        rows = []
        for idx, ev in enumerate(evs):
            k0_before = int(ev["k0"])
            delta = int(ev["delta"])
            if k0_before != prev_expected:
                conservation_gaps.append(dict(
                    role=ledger_key, tid=tid, idx=idx,
                    expected_k0=hex(prev_expected), got_k0=hex(k0_before),
                    diff=(k0_before - prev_expected) & ((1 << 64) - 1),
                    phase=ev["phase"], site=hex(ev["site"]),
                ))
            ordinal_base = (k0_before - seed_k0) & ((1 << 64) - 1)
            prev_expected = (k0_before + delta) & ((1 << 64) - 1)

            if target == "original":
                fn_name = ORIG_FN_NAMES.get(ev["fn"], f"fn_0x{ev['fn']:x}")
                if ev.get("caller"):
                    cfde = find_orig_fde(orig_fdes, ev["caller"])
                    cname = ORIG_FN_NAMES.get(cfde, f"0x{cfde:x}")
                    label = f"{fn_name} <- {cname}"
                else:
                    label = fn_name
                if ev.get("ev"):
                    label += f" [{ev['ev']}]"
                raw_site = f"0x{ev['site']:x}"
                ctor = None
                is_rel = False
                site_rank = 0
            elif ev.get("release"):
                fn_nm = rel_names.get(ev["fn"], f"rel_fn_0x{ev['fn']:x}")
                if ev.get("caller"):
                    caller_nm = resolve_rebuilt_frame(rebuilt_syms, sym_starts, ev["caller"])
                    label = f"{caller_nm} <- {fn_nm}"
                else:
                    label = fn_nm
                if ev.get("ev"):
                    label += f" [{ev['ev']}]"
                raw_site = f"0x{ev['site']:x}"
                ctor = None
                is_rel = True
                require(ev["site"] in rel_ranks, f"unknown k0 write at {ev['site']:#x}")
                site_rank = rel_ranks[ev["site"]]
            else:
                frames = [resolve_rebuilt_frame(rebuilt_syms, sym_starts, r) for r in ev["frames"]]
                label = simplify_rebuilt_stack(frames)
                if ev.get("ev"):
                    label += f" [{ev['ev']}]"
                raw_site = f"0x{ev['site']:x}"
                ctor = ev.get("ctor")
                is_rel = False
                site_rank = 0

            rows.append(dict(
                ordinal=ordinal_base, delta=delta, seq=ev["seq"],
                role=ledger_key, phase=ev["phase"], site=raw_site, label=label,
                ev=ev.get("ev"), ctor=ctor, resub=bool(ev.get("resub")),
                polling_rx=bool(ev.get("polling_rx")),
                release=is_rel, site_rank=site_rank,
            ))
            if "scope" in ev and ledger_key.startswith("server#"):
                rows[-1]["scope"] = ev["scope"]

        ledgers[ledger_key] = dict(
            tid=tid,
            seed_k0=hex(seed_k0),
            seed_logged=bool(seeds),
            seed_pinned=bool(seeds and seeds[0]["pinned"]),
            total_maps=(prev_expected - seed_k0) & ((1 << 64) - 1),
            events=rows,
        )

    return dict(
        target=target,
        conservation_gaps=conservation_gaps,
        ledgers=ledgers,
        lifecycle=trace["lifecycle"],
        wire_frames=trace["wire_frames"],
        entropy=trace["entropy"],
    )


ENTITY_DRAWER_MAPS = (
    "EntityDrawer::init#0(closing_ticks)",
    "EntityDrawer::init#sprite",
    "EntityDrawer::init#sprite",
    "EntityDrawer::init#sprite",
    "EntityDrawer::init#4(name_labels)",
)


def canonical_orig(e: dict, sub: int) -> str:
    lbl = e["label"]
    site = e["site"]
    ev = e.get("ev")
    if "subscribe_to_event" in lbl:
        return f"resub:{ev}" if e.get("resub") else f"sub:{ev}"
    table = {
        "0x450233": "EventHandler::new",
        "0x450273": "ModuleContainer::new",
        "0x517794": "EventHandler::new",
        "0x5177c7": "ModuleContainer::new",
        "0x5232ac": "GraphwarPlanePosManager::new",
        "0x522c31": "GraphwarGameStateManager::new",
        "0x523746": "GraphwarFunctionManager::new",
        "0x522eb6": "GraphwarTeamManager::new",
        "0x523e3e": "GraphwarLifeManager::new#0(alive)",
        "0x523e98": "GraphwarLifeManager::new#1(death_tick)",
        "0x52400d": "GraphwarLifeManager::new#2(pending_deaths)",
        "0x523128": "GraphwarObstacleManager::new",
        "0x52435e": "GraphwarTurnManager::new",
        "0x519c1f": "GraphwarEffectManager::new",
        "0x51917f": "GraphwarNameManager::new",
        "0x5241be": "GraphwarColorManager::new(used)",
        "0x4652ce": "GraphwarColorManager::init_team_colors(pools)",
        "0x46759f": "PathCalculator::result",
        "0x4676c4": "PathCalculator::occupants",
        "0x467858": "PathCalculator::seen",
        "0x783dc6": "regex::GroupInfo",
        "0x778605": "regex::DfaCache",
        "0x3c48e1": "ShotCalculator::seen",
        "0x479014": "BotData::new(soldiers)",
        "0x4eb2f6": "EffectDrawer::clear(groups)",
        "0x3a28b1": "GraphwarRootNode::init",
        "0x515bbe": "GraphwarBackend::new",
        "0x4ad3b9": "GraphwarLevelManager::new",
        "0x4c91cd": "GraphwarTextureLoader::new(axis)",
        "0x4c945b": "GraphwarTextureLoader::new(function)",
        "0x4c95d7": "GraphwarTextureLoader::new(turns)",
        "0x4c9753": "GraphwarTextureLoader::new(time)",
        "0x4c9af3": "GraphwarTextureLoader::new(view)",
        "0x4c9c6f": "GraphwarTextureLoader::new(bool)",
        "0x4c9deb": "GraphwarTextureLoader::new(bool)",
        "0x4c9f67": "GraphwarTextureLoader::new(String)",
        "0x4cb27d": "GraphwarTextureLoader::new(String)",
        "0x4cc11b": "GraphwarTextureLoader::new(String)",
        "0x4cd8cb": "GraphwarTextureLoader::new(ranks)",
        "0x4ce6db": "GraphwarTextureLoader::new(chat)",
        "0x420bae": "EffectDrawer::init",
        "0x4b7438": "FunctionDrawer::new",
        "0x4f8fb3": "GraphwarLanVBox::init",
        "0x5235a8": "GraphwarReplayControl::init",
        "0x523a71": "GraphwarAudioControl::init",
        "0x4574e3": "GraphwarLanBroadcasterV6::new",
        "0x458654": "GraphwarServerBrokerHandler::new",
    }
    if site in table:
        return table[site]
    if site == "0x4503aa":
        return ("BanList::new#0(banned)", "BanList::new#1(by_connection)")[sub]
    if site == "0x522a3a":
        return ("ServerConnHandler::new#0(connections)", "ServerConnHandler::new#1(last_received)")[sub]
    if site == "0x522906":
        return lbl.split("<- ")[-1] if "<- " in lbl else "unknown"
    if site == "0x522792":
        return f"GraphwarGraphicsManager::new#{sub}"
    if site == "0x4b4047":
        return ENTITY_DRAWER_MAPS[sub]
    if site == "0x4cf4d5":
        return f"GraphwarSetupControl::init#{sub}"
    if site in ORIG_GDEXT_SITES:
        return "gdext_internal"
    return f"ORIG:{site}:{lbl}"


def is_dev_diag_event(e: dict) -> bool:
    lbl = e["label"]
    if e.get("phase") == "pre_dlopen" and "<GraphwarPlanePosManager>::with_queue" in lbl:
        return True
    first_frame = lbl.split(" @ ", 1)[-1].split(" <- ", 1)[0]
    if any(m in first_frame for m in DEV_DIAG_FIRST_FRAME_MARKERS):
        return True
    return any(m in lbl for m in DEV_DIAG_MARKERS)


# Identical registration and load functions can share a symbol after folding.
# These names identify the binding family, not a specific class table.
FOLDED_METHOD_LOAD = "<godot_ffi::gen::table_servers_classes::ClassServersMethodTable>::load"
FOLDED_DYN_TRAIT = (
    "<std::collections::hash::map::HashMap<core::any::TypeId, "
    "alloc::vec::Vec<godot_core::registry::shard::DynTraitImpl>> "
    "as core::default::Default>::default"
)


def canonical_reb_release(e: dict, sub: int, prev_tags: list[str]) -> str:
    """Canonicalize an event extracted from an optimized release libgw2_rebuild.so."""
    lbl = e["label"]
    ev = e.get("ev")
    rank = int(e["site_rank"]) + sub
    if ev is not None:
        return f"resub:{ev}" if e.get("resub") else f"sub:{ev}"
    if is_dev_diag_event(e):
        return "dev_diagnostic"
    if lbl in (FOLDED_METHOD_LOAD, FOLDED_DYN_TRAIT):
        return "gdext_internal"
    if any(k in lbl for k in GDEXT_REB_MARKERS):
        return "gdext_internal"
    parts = lbl.split(" <- ", 1)
    caller_lbl = parts[0] if len(parts) == 2 else ""
    fn_lbl = parts[1] if len(parts) == 2 else lbl
    target_lbl = caller_lbl if ("Manager>::new" in caller_lbl or "Manager>::register" in caller_lbl) else fn_lbl
    if "regex_automata::hybrid::dfa::Cache" in lbl:
        return "regex::DfaCache"
    if "regex_automata::util::captures::GroupInfo" in lbl:
        return "regex::GroupInfo"
    if "GraphwarPathCalculator>::calculate_paths" in lbl:
        tags = ("PathCalculator::result", "PathCalculator::occupants", "PathCalculator::seen")
        return tags[rank] if 0 <= rank < len(tags) else f"REL_OOB:{rank}:{lbl[:70]}"
    if "GraphwarShotCalculator" in lbl:
        return "ShotCalculator::seen"
    # The listener's bind closure names game_server_thread in its type arguments.
    # Only attribute draws to the thread body when that is the actual symbol.
    if ("GameServerData>::new" in target_lbl or target_lbl.rsplit("::", 1)[-1] == "game_server_thread"
            or target_lbl == "<gw2_rebuild::graphwar_game_client::GraphwarGameClient>::new"
            or "GraphwarGameClient>::with_transport" in target_lbl):
        if rank == 0:
            return "EventHandler::new"
        if rank == 1:
            return "ModuleContainer::new"
        return f"REL_OOB:{rank}:{lbl[:70]}"
    if "GraphwarBanList>::new" in target_lbl:
        tags = ("BanList::new#0(banned)", "BanList::new#1(by_connection)")
        return tags[rank] if 0 <= rank < len(tags) else f"REL_OOB:{rank}:{lbl[:70]}"
    if "GraphwarServerConnectionHandler" in target_lbl:
        tags = ("ServerConnHandler::new#0(connections)", "ServerConnHandler::new#1(last_received)")
        return tags[rank] if 0 <= rank < len(tags) else f"REL_OOB:{rank}:{lbl[:70]}"
    if "GraphwarPlayerManager" in target_lbl:
        return "GraphwarPlayerManager::new"
    if "GraphwarSoldierManager" in target_lbl:
        return "GraphwarSoldierManager::new"
    if "GraphwarPlanePosManager" in target_lbl:
        return "GraphwarPlanePosManager::new"
    if "GraphwarGameStateManager" in target_lbl:
        return "GraphwarGameStateManager::new"
    if "GraphwarFunctionManager" in target_lbl:
        return "GraphwarFunctionManager::new"
    if "GraphwarTargetManager" in target_lbl:
        return "GraphwarTargetManager::new"
    if "GraphwarTeamManager" in target_lbl:
        return "GraphwarTeamManager::new"
    if "GraphwarLifeManager" in target_lbl:
        tags = (
            "GraphwarLifeManager::new#0(alive)",
            "GraphwarLifeManager::new#1(death_tick)",
            "GraphwarLifeManager::new#2(pending_deaths)",
        )
        return tags[rank] if 0 <= rank < len(tags) else f"REL_OOB:{rank}:{lbl[:70]}"
    if "GraphwarObstacleManager" in target_lbl:
        return "GraphwarObstacleManager::new"
    if "GraphwarTurnManager" in target_lbl or "GraphwarTurnData" in target_lbl:
        return "GraphwarTurnManager::new"
    if "GraphwarEffectManager" in target_lbl:
        return "GraphwarEffectManager::new"
    if "GraphwarGraphicsManager" in target_lbl:
        return f"GraphwarGraphicsManager::new#{rank}"
    if "GraphwarEntityEffectManager" in target_lbl:
        return "GraphwarEntityEffectManager::new"
    if "GraphwarComputerPlayerManager>::add_computer_player" in target_lbl:
        return "BotData::new(soldiers)"
    if "GraphwarComputerPlayerManager" in target_lbl:
        return "GraphwarComputerPlayerManager::new"
    if "GraphwarNameManager" in target_lbl:
        return "GraphwarNameManager::new"
    if "GraphwarColorManager>::init_team_colors" in target_lbl:
        return "GraphwarColorManager::init_team_colors(pools)"
    if "GraphwarColorManager" in target_lbl:
        return "GraphwarColorManager::new(used)"
    if "GraphwarRankManager" in target_lbl:
        return "GraphwarRankManager::new"
    if "GraphwarBackend>::new" in target_lbl:
        return "GraphwarBackend::new"
    # The groups reset can be emitted separately or inlined into its caller.
    if target_lbl.endswith(("GraphwarPlane>::clear_state", "EffectDrawer>::clear_state")):
        return "EffectDrawer::clear(groups)"
    if "GraphwarLevelManager" in target_lbl:
        return "GraphwarLevelManager::new"
    if "GraphwarTextureLoader" in target_lbl:
        if 0 <= rank < len(TEXTURE_LOADER_ORDER):
            return f"GraphwarTextureLoader::new({TEXTURE_LOADER_ORDER[rank]})"
        return f"REL_OOB:{rank}:{lbl[:70]}"
    if "Sprite2D" in target_lbl and "HashMap<u32" in target_lbl:
        return "EntityDrawer::init#sprite"
    if "EntityDrawer" in target_lbl:
        # The three-sprite array can stay in its own Default or be folded
        # into the same five-map increment as the enclosing initializer.
        if e["delta"] == 5 and e["site_rank"] == 0 and target_lbl.endswith(">::init"):
            if 0 <= sub < len(ENTITY_DRAWER_MAPS):
                return ENTITY_DRAWER_MAPS[sub]
        elif e["delta"] == 1 and sub == 0 and rank in (0, 1):
            return ENTITY_DRAWER_MAPS[rank * 4]
        return f"REL_OOB:{rank}:{lbl[:70]}"
    if "EffectDrawer" in target_lbl:
        return "EffectDrawer::init"
    if "GraphwarPlane" in target_lbl:
        return "FunctionDrawer::new"
    if "GraphwarLanVBox" in target_lbl:
        return "GraphwarLanVBox::init"
    if "GraphwarSetupControl" in target_lbl:
        return f"GraphwarSetupControl::init#{rank}"
    if "GraphwarReplayScreenControl" in target_lbl or "GraphwarReplayControl" in target_lbl:
        return "GraphwarReplayControl::init"
    if "GraphwarAudioControl" in target_lbl:
        return "GraphwarAudioControl::init"
    if "GraphwarServerBrokerHandler" in target_lbl:
        return "GraphwarServerBrokerHandler::new"
    if "GraphwarLanBroadcasterV6" in target_lbl:
        return "GraphwarLanBroadcasterV6::new"
    if "GraphwarRootNode" in target_lbl:
        return "GraphwarRootNode::init"
    return f"REL:{lbl[:80]}"


def canonical_reb(e: dict, prev_tags: list[str]) -> str:
    lbl = e["label"]
    ev = e.get("ev")
    ctor = e.get("ctor")
    if ev is not None:
        return f"resub:{ev}" if e.get("resub") else f"sub:{ev}"
    if is_dev_diag_event(e):
        return "dev_diagnostic"
    if ctor:
        return ctor
    if e.get("phase") in STARTUP_PHASES and lbl in _METHOD_LABELS:
        return "gdext_internal"
    if any(k in lbl for k in GDEXT_REB_MARKERS):
        return "gdext_internal"
    mtype = lbl.split(" @ ", 1)[0] if " @ " in lbl else ""
    if "determinize::state::State" in mtype or "regex_automata::hybrid" in mtype:
        return "regex::DfaCache"
    if "Arc<str>, regex_automata" in mtype:
        return "regex::GroupInfo"
    if "regex_automata::hybrid" in lbl or "regex_automata::util::sparse_set" in lbl or "determinize::state::State" in lbl:
        return "regex::DfaCache"
    if "regex_automata::util::captures::GroupInfoInner" in lbl or "Arc<str>, regex_automata" in lbl:
        return "regex::GroupInfo"
    # Debug stacks may end before the outer loop. Only the per-entity
    # collections are built in calculate_path, never the result map.
    outer = "GraphwarPathCalculator>::calculate_paths" in lbl
    if outer or re.search(r"<GraphwarPathCalculator>::calculate_path(?: <- |$)", lbl):
        if mtype in ("HashMap<V32, u32>", "HashMap<(i32, i32), u32>"):
            return "PathCalculator::occupants"
        if mtype in ("HashSet<V32>", "HashSet<(i32, i32)>"):
            return "PathCalculator::seen"
        # extract_map_type may consume the final angle of a nested Vec.
        if outer and mtype in ("HashMap<u32, Vec<u32>>", "HashMap<u32, Vec<u32>"):
            return "PathCalculator::result"
        return f"UNKNOWN_GRID:{lbl[:80]}"
    if "GraphwarShotCalculator" in lbl or "GraphwarShotResult" in lbl:
        return "ShotCalculator::seen"
    if "HashSet<u32>" in lbl and "Target" not in lbl:
        # A bare set type alone must not overrule a recorded non-shot context.
        scope = e.get("scope")
        if "scope" not in e or (isinstance(scope, dict) and scope.get("kind") == "shot"):
            return "ShotCalculator::seen"
    if "<GraphwarModuleContainer>::new" in lbl:
        return "ModuleContainer::new"
    if "<GraphwarEventHandler>::new" in lbl:
        return "EventHandler::new"
    if "<GraphwarBanList>::new" in lbl or "BanTarget" in lbl or "IpAddr" in mtype:
        if mtype.startswith("HashSet<"):
            return "BanList::new#0(banned)"
        if mtype.startswith("HashMap<"):
            return "BanList::new#1(by_connection)"
        return f"REB_BAN:{lbl[:70]}"
    if "<GraphwarServerConnectionHandler>::new" in lbl or "ConnectionInfo" in lbl:
        if "ConnectionInfo" in mtype:
            return "ServerConnHandler::new#0(connections)"
        if "HashMap<u32, u32>" in mtype:
            return "ServerConnHandler::new#1(last_received)"
        return f"REB_CONN:{lbl[:70]}"
    if "<GraphwarPlayerManager>::new" in lbl:
        return "GraphwarPlayerManager::new"
    if "<GraphwarSoldierManager>::new" in lbl:
        return "GraphwarSoldierManager::new"
    if "<GraphwarPlanePosManager>" in lbl or "<GraphwarPlanePosData>::new" in lbl or "PosDef" in lbl:
        return "GraphwarPlanePosManager::new"
    if "<GraphwarGameStateManager>" in lbl:
        return "GraphwarGameStateManager::new"
    if "<GraphwarFunctionManager>" in lbl or "<GraphwarFunctionData>::new" in lbl:
        return "GraphwarFunctionManager::new"
    if "<GraphwarTargetManager>" in lbl:
        return "GraphwarTargetManager::new"
    if "<GraphwarTeamManager>" in lbl or "<GraphwarTeamData>::new" in lbl:
        return "GraphwarTeamManager::new"
    if "<GraphwarLifeData>::new" in lbl:
        if "HashMap<u32, bool>" in mtype:
            return "GraphwarLifeManager::new#0(alive)"
        if "HashMap<u32, u32>" in mtype:
            return "GraphwarLifeManager::new#1(death_tick)"
        return f"REB_LIFE:{lbl[:70]}"
    if "<GraphwarLifeManager>::new" in lbl:
        return "GraphwarLifeManager::new#2(pending_deaths)"
    if "<GraphwarObstacleManager>" in lbl:
        return "GraphwarObstacleManager::new"
    if "<GraphwarTurnManager>" in lbl or "TurnHolder" in lbl:
        return "GraphwarTurnManager::new"
    if "<GraphwarEffectManager>" in lbl:
        return "GraphwarEffectManager::new"
    if "<GraphwarGraphicsManager>" in lbl:
        n = sum(1 for x in prev_tags[-2:] if x.startswith("GraphwarGraphicsManager::new"))
        return f"GraphwarGraphicsManager::new#{n}"
    if "<GraphwarEntityEffectManager>" in lbl:
        return "GraphwarEntityEffectManager::new"
    if "<GraphwarComputerPlayerManager>::register" in lbl or "<GraphwarComputerPlayerManager>::new" in lbl:
        return "GraphwarComputerPlayerManager::new"
    if "<BotData>::new" in lbl or "SoldierBotData" in lbl:
        return "BotData::new(soldiers)"
    if "<GraphwarNameManager>" in lbl:
        return "GraphwarNameManager::new"
    if "<GraphwarColorManager>::init_team_colors" in lbl or "GraphwarTeam, Vec<GraphwarColor>" in lbl:
        return "GraphwarColorManager::init_team_colors(pools)"
    if "<GraphwarColorManager>" in lbl:
        return "GraphwarColorManager::new(used)"
    if "<GraphwarRankManager>" in lbl:
        return "GraphwarRankManager::new"
    if "<GraphwarBackend>::new" in lbl:
        return "GraphwarBackend::new"
    if "EffectData" in lbl and "EffectDrawer" not in lbl:
        return "EffectDrawer::clear(groups)"
    if "GraphwarTextureLoader" in lbl:
        # Either owner can survive as a stale stack frame. Their String keys
        # overlap, but LevelData and texture handles have distinct value types.
        if "<GraphwarLevelManager>::new" in lbl:
            if mtype == "HashMap<String, LevelData>":
                return "GraphwarLevelManager::new"
            if not re.fullmatch(r"HashMap<\w+, (?:gd::)?Gd<(?:gd::)?Texture2D>{1,3}", mtype):
                return "REB_TEX:ambiguous"
        for key_pat, tag_suffix in (
            ("ViewFunctionMode", "view"),
            ("AxisMode", "axis"),
            ("FunctionMode", "function"),
            ("TurnMode", "turns"),
            ("TimeMode", "time"),
            ("HashMap<bool,", "bool"),
            ("HashMap<String,", "String"),
            ("HashMap<u32,", "ranks"),
            ("ChatTextures", "chat"),
        ):
            if key_pat in mtype:
                return f"GraphwarTextureLoader::new({tag_suffix})"
        return f"REB_TEX:{lbl[:70]}"
    if "<GraphwarLevelManager>::new" in lbl:
        return "GraphwarLevelManager::new"
    if "HashMap<u32, f64>" in mtype:
        return "EntityDrawer::init#0(closing_ticks)"
    if "EntityDrawer" in lbl and "IControl>::init" in lbl:
        if "Sprite2D" in mtype:
            return "EntityDrawer::init#sprite"
        if "RichTextLabel" in mtype:
            return "EntityDrawer::init#4(name_labels)"
        return f"REB_ENT:{lbl[:70]}"
    if "EffectDrawer" in lbl and "IControl>::init" in lbl:
        return "EffectDrawer::init"
    if "<FunctionDrawer>::new" in lbl:
        return "FunctionDrawer::new"
    if "GraphwarLanVBox" in lbl:
        return "GraphwarLanVBox::init"
    if "GraphwarSetupControl" in lbl:
        return "GraphwarSetupControl::init#1" if (prev_tags and prev_tags[-1] == "GraphwarSetupControl::init#0") else "GraphwarSetupControl::init#0"
    if "GraphwarReplayScreenControl" in lbl or "GraphwarReplayControl" in lbl:
        return "GraphwarReplayControl::init"
    if "GraphwarAudioControl" in lbl:
        return "GraphwarAudioControl::init"
    if "GraphwarServerBrokerHandler" in lbl or "ServerBrokerRequestConnectionClient" in lbl or "SocketAddr, GameInfo" in lbl:
        return "GraphwarServerBrokerHandler::new"
    if "GraphwarLanBroadcasterV6" in lbl or "Ipv6Addr" in lbl or "LanGameInfoInt" in lbl:
        return "GraphwarLanBroadcasterV6::new"
    if "set_global_logger" in lbl or "GraphwarRootNode" in lbl:
        return "GraphwarRootNode::init"
    return f"REB:{lbl[:80]}"


def expand_canonical(side: str, events: list[dict]) -> list[tuple[int, str, str, bool]]:
    """Expand raw ledger events into (ordinal, canonical_tag, phase, polling_rx) tuples."""
    out: list[tuple[int, str, str, bool]] = []
    tags: list[str] = []
    for e in events:
        # Never permit resubscribe_to_events events to be treated as polling regex frames.
        polling_rx = bool(e.get("polling_rx", False)) and not bool(e.get("resub", False))
        if side == "original":
            for s in range(e["delta"]):
                tag = canonical_orig(e, s)
                out.append((e["ordinal"] + s, tag, e["phase"], polling_rx))
                tags.append(tag)
        elif e.get("release"):
            for s in range(e["delta"]):
                tag = canonical_reb_release(e, s, tags)
                out.append((e["ordinal"] + s, tag, e["phase"], polling_rx))
                tags.append(tag)
        else:
            tag = canonical_reb(e, tags)
            out.append((e["ordinal"], tag, e["phase"], polling_rx))
            tags.append(tag)
    return out


def _unpack_canonical_entry(entry: tuple) -> tuple[int, str, str, bool]:
    if len(entry) == 4:
        return entry[0], entry[1], entry[2], bool(entry[3])
    if len(entry) == 3:
        # Fail-closed: legacy 3-tuples without explicit polling caller proof are NEVER stripped.
        return entry[0], entry[1], entry[2], False
    raise ValueError(f"Expected 3- or 4-tuple canonical entry, got {entry!r}")


def strip_validated_regex_triples(
    seq: list[tuple],
    *,
    role: str = "main",
    allowed_polling_phases: frozenset[str] | set[str] | tuple[str, ...] = frozenset(),
) -> tuple[list[tuple], int, int, list[dict]]:
    """Validate all regex triples and strip ONLY proven polling-frame triples.

    A regex triple is stripped ONLY when ALL of the following hold:
      1. Thread role is strictly ``main`` (never server#* or search#*).
      2. Exact 3-element shape: [regex::GroupInfo, regex::DfaCache, regex::DfaCache].
      3. Strictly consecutive k0 ordinals (ord1 == ord0 + 1 and ord2 == ord0 + 2).
      4. Same phase across all 3 elements (never straddling a phase boundary), AND that
         phase is explicitly listed in ``allowed_polling_phases`` (startup phases forbidden).
      5. All 3 elements carry ``polling_rx=True`` (constructed inside
         ``GraphwarFunctionInput::force_update_cb`` — never business ``FunctionInfo`` parses).

    Every regex event outside those proven polling boundaries is validated for triple
    integrity and RETAINED in the returned sequence for 1-to-1 ordered comparison.
    If any contiguous ``regex::*`` run contains a malformed, incomplete, extra, cross-phase,
    mixed-context, or non-consecutive element, ZERO elements from that run are stripped.
    """
    allowed = frozenset(allowed_polling_phases)
    if any(not isinstance(p, str) or not p.strip() for p in allowed):
        raise ValueError(f"Invalid blank or non-string phase in allowed_polling_phases: {allowed!r}")
    forbidden = allowed & STARTUP_PHASES
    if forbidden:
        raise ValueError(f"Startup phases may never be in allowed_polling_phases: {sorted(forbidden)}")

    out: list[tuple] = []
    errors: list[dict] = []
    total_valid_triples = 0
    stripped_polling_triples = 0
    i = 0
    n = len(seq)
    while i < n:
        _, tag0, _, _ = _unpack_canonical_entry(seq[i])
        if not tag0.startswith("regex::"):
            out.append(seq[i])
            i += 1
            continue

        run_end = i
        while run_end < n and _unpack_canonical_entry(seq[run_end])[1].startswith("regex::"):
            run_end += 1
        run = seq[i:run_end]

        run_errors: list[dict] = []
        run_triples: list[tuple[int, str, bool]] = []
        k = 0
        m = len(run)
        while k < m:
            ord0, t0, ph0, rx0 = _unpack_canonical_entry(run[k])
            if k + 2 < m:
                ord1, t1, ph1, rx1 = _unpack_canonical_entry(run[k + 1])
                ord2, t2, ph2, rx2 = _unpack_canonical_entry(run[k + 2])
                if (
                    t0 == "regex::GroupInfo"
                    and t1 == "regex::DfaCache"
                    and t2 == "regex::DfaCache"
                ):
                    if not (ph0 == ph1 == ph2):
                        run_errors.append(dict(
                            ordinal=ord0,
                            orig="regex_triple",
                            reb=f"cross_phase:{ph0}->{ph1}->{ph2}",
                            phase=ph0,
                        ))
                        k += 3
                        continue
                    if not (rx0 == rx1 == rx2):
                        run_errors.append(dict(
                            ordinal=ord0,
                            orig="regex_triple",
                            reb=f"mixed_polling_ctx:{rx0}/{rx1}/{rx2}",
                            phase=ph0,
                        ))
                        k += 3
                        continue
                    if not (ord1 == ord0 + 1 and ord2 == ord0 + 2):
                        run_errors.append(dict(
                            ordinal=ord0,
                            orig="regex_triple",
                            reb=f"non_consecutive:{ord0},{ord1},{ord2}",
                            phase=ph0,
                        ))
                        k += 3
                        continue
                    run_triples.append((k, ph0, rx0))
                    k += 3
                    continue
            run_errors.append(dict(ordinal=ord0, orig="regex_triple", reb=f"malformed:{t0}", phase=ph0))
            k += 1

        if run_errors:
            errors.extend(run_errors)
            out.extend(run)
        else:
            for k, ph0, rx0 in run_triples:
                total_valid_triples += 1
                if role == "main" and rx0 and ph0 in allowed:
                    stripped_polling_triples += 1
                else:
                    out.extend(run[k : k + 3])
        i = run_end
    return out, total_valid_triples, stripped_polling_triples, errors


def compare_thread_ledgers(orig_events: list[dict], reb_events: list[dict]) -> dict:
    """Strict ordinal-for-ordinal comparison for server#* and search#* threads."""
    oe = expand_canonical("original", orig_events)
    re_ = expand_canonical("rebuilt", reb_events)
    diffs = []
    for i in range(max(len(oe), len(re_))):
        a = oe[i][1] if i < len(oe) else "<NONE>"
        b = re_[i][1] if i < len(re_) else "<NONE>"
        if a != b:
            diffs.append(dict(ordinal=i, orig=a, reb=b))
    digest_orig = hashlib.sha256("\n".join(x[1] for x in oe).encode()).hexdigest()[:16]
    digest_reb = hashlib.sha256("\n".join(x[1] for x in re_).encode()).hexdigest()[:16]
    return dict(orig=len(oe), reb=len(re_), diffs=diffs, sha_orig=digest_orig, sha_reb=digest_reb)


def compare_main_ledger(
    orig_events: list[dict],
    reb_events: list[dict],
    *,
    strict_main: bool = False,
    allowed_polling_phases: frozenset[str] | set[str] | tuple[str, ...] = frozenset(),
) -> dict:
    """Compare main-thread business containers, separating gdext, dev diagnostics, resubscribe, and proven polling regex."""
    allowed_phases = frozenset(allowed_polling_phases)
    oe_all = expand_canonical("original", orig_events)
    re_all = expand_canonical("rebuilt", reb_events)
    mo = [x for x in oe_all if x[1] != "gdext_internal"]
    mr_no_gd = [x for x in re_all if x[1] != "gdext_internal"]
    dev_diag = [x for x in mr_no_gd if x[1] == "dev_diagnostic"]
    mr = [x for x in mr_no_gd if x[1] != "dev_diagnostic"]

    gdext_orig = len(oe_all) - len(mo)
    gdext_reb = len(re_all) - len(mr_no_gd)
    diffs: list[dict] = []
    resub_perm_blocks = 0

    if strict_main and dev_diag:
        diffs.append(dict(ordinal=-1, orig="dev_diagnostic:0", reb=f"dev_diagnostic:{len(dev_diag)}"))

    mo_cmp, orig_rx_triples, orig_polling_rx_triples, o_errs = strip_validated_regex_triples(
        mo, role="main", allowed_polling_phases=allowed_phases,
    )
    mr_cmp, reb_rx_triples, reb_polling_rx_triples, r_errs = strip_validated_regex_triples(
        mr, role="main", allowed_polling_phases=allowed_phases,
    )
    diffs.extend(o_errs)
    diffs.extend(r_errs)

    orig_non_regex_biz = sum(1 for x in mo if not x[1].startswith("regex::"))
    reb_non_regex_biz = sum(1 for x in mr if not x[1].startswith("regex::"))

    i = 0
    while i < max(len(mo_cmp), len(mr_cmp)):
        a = mo_cmp[i][1] if i < len(mo_cmp) else "<NONE>"
        b = mr_cmp[i][1] if i < len(mr_cmp) else "<NONE>"
        if a != b:
            # Allow ONLY an exact-multiset permutation of a contiguous resubscribe_to_events run.
            if a.startswith("resub:") and b.startswith("resub:"):
                j = i
                while (
                    j < min(len(mo_cmp), len(mr_cmp))
                    and mo_cmp[j][1].startswith("resub:")
                    and mr_cmp[j][1].startswith("resub:")
                ):
                    j += 1
                if Counter(x[1] for x in mo_cmp[i:j]) == Counter(x[1] for x in mr_cmp[i:j]):
                    resub_perm_blocks += 1
                    i = j
                    continue
            diffs.append(dict(
                ordinal=i, orig=a, reb=b,
                phase_orig=mo_cmp[i][2] if i < len(mo_cmp) else "",
                phase_reb=mr_cmp[i][2] if i < len(mr_cmp) else "",
            ))
        i += 1

    # Verify retained regex caller-context and phase counts match within every segment bounded
    # by non-regex business events:
    # - Retained polling_rx=True triples and ANY startup-phase triples MUST match exact
    #   (segment, phase), preventing silent phase teleportation across stripped polling windows
    #   or into startup phases.
    # - Non-startup business (polling_rx=False) triples are conserved by segment, tolerating
    #   1-frame -O0/-O2 background search completion crossing an adjacent gameplay PHASE_MARK
    #   (observed in debug p3_paired_turn) while blocking any business-vs-polling substitution.
    def _segment_rx_ctx_counts(seq: list[tuple[int, str, str, bool]]) -> Counter:
        counts: Counter = Counter()
        seg = 0
        for item in seq:
            tag = item[1]
            if tag == "regex::GroupInfo":
                phase = item[2]
                prx = item[3]
                if prx or phase in STARTUP_PHASES:
                    counts[(seg, prx, phase)] += 1
                else:
                    counts[(seg, False, "*non_startup*")] += 1
            elif not tag.startswith("regex::"):
                seg += 1
        return counts

    orig_ctx_counts = _segment_rx_ctx_counts(mo_cmp)
    reb_ctx_counts = _segment_rx_ctx_counts(mr_cmp)
    for ctx_key in sorted(set(orig_ctx_counts) | set(reb_ctx_counts)):
        oc, rc = orig_ctx_counts.get(ctx_key, 0), reb_ctx_counts.get(ctx_key, 0)
        if oc != rc:
            seg_idx, prx, ph = ctx_key
            diffs.append(dict(
                ordinal=-1,
                orig=f"retained_regex_seg#{seg_idx}(polling_rx={prx},phase={ph}):{oc}",
                reb=f"retained_regex_seg#{seg_idx}(polling_rx={prx},phase={ph}):{rc}",
            ))

    return dict(
        orig_biz=len(mo),
        reb_biz=len(mr),
        orig_non_regex_biz=orig_non_regex_biz,
        reb_non_regex_biz=reb_non_regex_biz,
        orig_regex_triples=orig_rx_triples,
        reb_regex_triples=reb_rx_triples,
        orig_polling_regex_triples=orig_polling_rx_triples,
        reb_polling_regex_triples=reb_polling_rx_triples,
        gdext_orig=gdext_orig,
        gdext_reb=gdext_reb,
        dev_diag_count=len(dev_diag),
        resub_perm_blocks=resub_perm_blocks,
        diffs=diffs,
    )


def _p1_phase(phase: str) -> str:
    return phase if isinstance(phase, str) and re.fullmatch(
        r"m[12]_(lan_lobby|create_game_pressed|setup_joined|bot_added|soldiers_adjusted|"
        r"start_pressed|play_active|before_exit|exited_to_lobby)", phase,
    ) else "other"


def _p1_event(i: int, tag: str, phase: str, event: dict) -> str:
    # Neither a fallback label nor a subscription name is a safe tag.
    if tag not in {"EventHandler::new", "ModuleContainer::new",
                   "regex::GroupInfo", "regex::DfaCache", "ShotCalculator::seen",
                   "PathCalculator::result", "PathCalculator::occupants", "PathCalculator::seen"}:
        tag = "other"
    site = event["site"]
    if not isinstance(site, str) or not re.fullmatch(r"0x[0-9a-f]{1,8}", site):
        site = "-"
    text = f"  {i} {tag} phase={_p1_phase(phase)} site={site}"
    if "scope" not in event:
        return text + " scope=unrecorded"
    scope = event["scope"]
    if scope is None:
        return text + " scope=no_match"
    if isinstance(scope, dict) and scope.get("kind") in ("parse", "shot") and all(
        type(scope.get(key)) is int and 0 <= scope[key] < 2**32 for key in ("call", "entry", "rva")
    ) and scope["call"] and scope["entry"]:
        ret = hex(scope["rva"]) if scope["rva"] else "-"
        return f"{text} scope={scope['kind']}#{scope['call']} entry={scope['entry']:#x} ret={ret}"
    return text + " scope=invalid"


def _case1_cut(data: dict, events: list[dict]) -> str:
    """Keep only known first-room milestones, never wire text or identifiers."""
    from hashmap_echo_stack import ECHO, RESET

    names = {
        '{"GameStateInfo":{"game_state":"ExecutingResults"}}': "executing",
        '{"LifeInfo":{"entity_id":230,"alive":false}}': "death",
        '{"TurnInfo":{"player_id":229,"soldier_id":231}}': "turn",
        '{"GameStateInfo":{"game_state":"WaitingForFunctions"}}': "waiting",
        RESET: "reset",
        ECHO: "echo",
    }
    points = []

    def add(row, text):
        seq = row.get("seq")
        if type(seq) is int and 0 <= seq < 2**32:
            points.append((seq, text))

    for row in data.get("lifecycle", []):
        if row.get("kind") == "phase_mark" and row.get("tag") == "m1_before_exit":
            add(row, "exit")
        elif row.get("kind") == "server_leave" and row.get("role") == "server#1":
            add(row, "leave")
    for row in data.get("wire_frames", []):
        if row.get("phase") not in ("m1_play_active", "m1_before_exit", "m1_exited_to_lobby"):
            continue
        role, direction, raw = row.get("role"), row.get("dir"), row.get("raw")
        if role not in ("main", "server#1") or direction not in ("tx", "rx") or not isinstance(raw, str):
            continue
        label = "remove" if raw.startswith('{"ConnectionRemoved":') else names.get(raw)
        if label:
            add(row, f"{role}.{direction}.{label}")
    for row in events[-5:]:
        add(row, f"map#{row['ordinal']}")
    return "case1 observations: " + (" ".join(f"{seq}:{text}" for seq, text in sorted(points)) or "none")


def _p1_cut(data: dict, role: str, events: list[dict]) -> str:
    """Keep only redacted server input, disconnect, and parse/shot milestones for p1_mid."""
    room = role.partition("@")[0]
    prefix = "m1_" if room == "server#1" else ("m2_" if room == "server#2" else "")
    points = []

    def add(row, text):
        seq = row.get("seq")
        if type(seq) is int and 0 <= seq < 2**32:
            points.append((seq, text))

    for row in data.get("lifecycle", []):
        kind = row.get("kind")
        if kind == "phase_mark":
            tag = row.get("tag")
            if prefix and _p1_phase(tag) != "other" and tag.startswith(prefix) and tag.endswith(
                ("_start_pressed", "_play_active", "_before_exit", "_exited_to_lobby")
            ):
                add(row, f"phase.{tag}")
        elif row.get("role") == room and kind in ("p1_enter", "p1_leave", "server_leave"):
            if kind == "server_leave":
                add(row, "leave")
            else:
                scope = row.get("scope")
                sk = scope.get("kind") if isinstance(scope, dict) and scope.get("kind") in ("parse", "shot") else "unknown"
                sc = scope.get("call") if isinstance(scope, dict) and type(scope.get("call")) is int else 0
                add(row, f"{kind}.{sk}#{sc}")

    wire_tags = (
        ("FunctionUpdateRequest", "update"),
        ("FunctionFireRequest", "fire"),
        ("ConnectionRemoved", "remove"),
        ("GameStateInfo", "state"),
        ("FunctionInfo", "func_info"),
        ("FunctionFire", "func_fire"),
    )
    for row in data.get("wire_frames", []):
        if row.get("role") != room:
            continue
        direction, raw = row.get("dir"), row.get("raw")
        if direction not in ("tx", "rx") or not isinstance(raw, str):
            continue
        for token, short in wire_tags:
            if raw.startswith('{"' + token + '":'):
                add(row, f"{room}.{direction}.{short}")
                break
    for row in events[-8:]:
        add(row, f"map#{row['ordinal']}")
    return f"{room} timeline: " + (" ".join(f"{seq}:{text}" for seq, text in sorted(points)) or "none")


def checked_thread(name: str, role: str, orig: dict, reb: dict) -> dict:
    """Compare tags strictly. Only p1_mid server mismatches expand the full tail."""
    require(role in orig["ledgers"] and role in reb["ledgers"], f"{name}: missing {role}")
    left, right = (data["ledgers"][role]["events"] for data in (orig, reb))
    cmp = compare_thread_ledgers(left, right)
    if cmp["diffs"]:
        first = cmp["diffs"][0]["ordinal"]
        p1_tail = name == "p1_mid" and role.startswith("server#")
        if p1_tail:
            thread = role.partition("@")[0]
            prefix = "neither"
            if first == min(cmp["orig"], cmp["reb"]):
                prefix = "original" if first == cmp["orig"] else "rebuilt"
            lines = [f"p1_mid {thread} first diff={first} strict_prefix={prefix} (module RVAs)"]
        else:
            lines = [f"{name} {role} diffs: {cmp['diffs'][:5]}"]
        for side, events, digest in (
            ("original", left, cmp["sha_orig"]),
            ("rebuilt", right, cmp["sha_reb"]),
        ):
            expanded = expand_canonical(side, events)
            lines.append(f"{side} count={len(expanded)} sha={digest}")
            side_data = orig if side == "original" else reb
            if name == "p3_bot_case1" and role == "server#1":
                lines.append(_case1_cut(side_data, events))
            elif p1_tail:
                lines.append(_p1_cut(side_data, role, events))
            # A single write can cover several constructors. Locate its site
            # by expanded ordinal, without including payloads from the session.
            start, stop = max(0, first - 2), len(expanded) if p1_tail else first + 12
            if p1_tail:
                # Keep the preceding regex run intact, including any phase cuts.
                while start and expanded[start][1].startswith("regex::"):
                    start -= 1
                pos = 0
                for phase, group in groupby(expanded, key=lambda row: row[2]):
                    end = pos + sum(1 for _ in group)
                    lines.append(f"  [{pos},{end}) phase={_p1_phase(phase)}")
                    pos = end
            sources = {
                i: e
                for e in events
                for i in range(e["ordinal"], e["ordinal"] + e["delta"])
                if p1_tail or start <= i < stop
            }
            for i, tag, phase, _ in expanded[start:stop]:
                event = sources[i]
                if p1_tail:
                    lines.append(_p1_event(i, tag, phase, event))
                else:
                    lines.append(f"  {i} {tag} phase={phase} site={event['site']}")
            if p1_tail:
                lines.append(f"  end={len(expanded)}")
        raise ValueError("\n".join(lines))
    return dict(count=cmp["orig"], sha=cmp["sha_orig"])


def summarize_pair(
    name: str,
    orig: dict,
    reb: dict,
    *,
    strict_main: bool,
    allowed_polling_phases: frozenset[str] | set[str] | tuple[str, ...] = frozenset(),
) -> dict:
    require(not orig["conservation_gaps"], f"{name}: original conservation gaps: {orig['conservation_gaps'][:3]}")
    require(not reb["conservation_gaps"], f"{name}: rebuilt conservation gaps: {reb['conservation_gaps'][:3]}")

    servers = {}
    s_roles = sorted(r for r in set(orig["ledgers"]) | set(reb["ledgers"]) if r.startswith("server#"))
    for role in s_roles:
        servers[role] = checked_thread(name, role, orig, reb)
        if name == "p1_mid":
            # Preserve the complete first disagreement above. A matching summary
            # still needs a witnessed call at each shot site when using --p1-tail.
            for side, data in (("original", orig), ("rebuilt", reb)):
                rows = data["ledgers"][role]["events"]
                if not any("scope" in row for row in rows):
                    continue
                owners = (row for row in rows for _ in range(row["delta"]))
                for entry, row in zip(expand_canonical(side, rows), owners, strict=True):
                    if entry[1] == "ShotCalculator::seen":
                        require((row.get("scope") or {}).get("kind") == "shot",
                                f"{name} {side} {role} missing shot context at {entry[0]}")

    searches = {}
    q_roles = sorted(r for r in set(orig["ledgers"]) | set(reb["ledgers"]) if r.startswith("search#"))
    for role in q_roles:
        searches[role] = checked_thread(name, role, orig, reb)

    allowed_phases = frozenset(allowed_polling_phases)
    main_cmp = compare_main_ledger(
        orig["ledgers"]["main"]["events"],
        reb["ledgers"]["main"]["events"],
        strict_main=strict_main,
        allowed_polling_phases=allowed_phases,
    )
    require(not main_cmp["diffs"], f"{name} main business diffs: {main_cmp['diffs'][:5]}")
    return dict(
        scenario=name,
        servers=servers,
        searches=searches,
        main_orig_biz=main_cmp["orig_biz"],
        main_reb_biz=main_cmp["reb_biz"],
        main_non_regex_biz=main_cmp["orig_non_regex_biz"],
        main_orig_regex_triples=main_cmp["orig_regex_triples"],
        main_reb_regex_triples=main_cmp["reb_regex_triples"],
        polling_regex_allowed=bool(allowed_phases),
        gdext_orig=main_cmp["gdext_orig"],
        gdext_reb=main_cmp["gdext_reb"],
        dev_diag_count=main_cmp["dev_diag_count"],
        resub_perm_blocks=main_cmp["resub_perm_blocks"],
        main_diffs=len(main_cmp["diffs"]),
    )
