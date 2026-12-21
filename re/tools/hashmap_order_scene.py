#!/usr/bin/env python3
"""Conservation-verified HashMap/HashSet construction-order comparison (original Linux 2.0.60 vs rebuilt).

Tracks every RandomState::new::KEYS k0 increment on every thread (main, server#*, search#*),
verifies 100% k0 conservation (zero gaps between consecutive writes), canonicalizes every
construction site, and separates production implementation differences from upstream gdext,
dev-only diagnostic scaffolds, and wall-clock scheduling.
"""
from __future__ import annotations

import argparse
import bisect
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time

import capstone
import frida

from bot_opening_scene import CONFIG as BOT_CFG, inputs as bot_inputs, worker_entry
from godot_pair import REPO_ROOT, pair
from id_lifetime_analysis import require
from id_lifetime_cases import CHACHA_PIN, MID, SEED_A, SEED_B
from id_lifetime_probe import (
    DEFAULT_CLIENT,
    FROZEN_REPLAY,
    ensure_loopback_only,
    make_isolated_env,
    stage_target,
)
from id_lifetime_templates import DRIVER_GDSCRIPT
from paired_turn_scene import CONFIG as PAIRED_CFG


ORIG_SO = REPO_ROOT / ".reference/upstream/libgraphwarrust.so"


OUT = REPO_ROOT / "re/fixtures/hashmap_order_truth.jsonl"
LEDGER = REPO_ROOT / "re/fixtures/hashmap_order_ledger.tsv"

# Original Linux 2.0.60 RandomState::new::KEYS TLS GOT slot, 7 __getit helpers, and resubscribe entry.
ORIG_TLS_GOT = 0x9BA778
ORIG_GETIT_FNS = {0x3C7330, 0x3E6260, 0x45E360, 0x47B5B0, 0x4AF7E0, 0x500580, 0x8D6E70}
ORIG_SHARED_CALLER_FNS = {0x3D38F0, 0x522890, 0x5236E0}
ORIG_RESUB_FN = 0x514D80

ORIG_GDEXT_SITES = {
    "0x8d3d16", "0x8cc8e7", "0x8cc943", "0x8bdfed", "0x8be2da",
    "0x8c61b8", "0x8a1d78", "0x8bbfc2", "0x8bc07b", "0x8d3b48",
}

ORIG_FN_NAMES = {
    0x3A22F0: "GraphwarRootNode::init",
    0x3C2BC0: "GraphwarShotCalculator::calculate_shot_results",
    0x3D38F0: "GraphwarEventHandler::subscribe_to_event",
    0x3F2360: "GraphwarObstacleManager::new",
    0x420B40: "EffectDrawer::init",
    0x4500C0: "game_server_thread",
    0x454790: "GraphwarLifeManager::new",
    0x454F30: "GraphwarRankManager::new",
    0x455410: "GraphwarPlayerManager::new",
    0x455760: "GraphwarSoldierManager::new",
    0x457480: "GraphwarLanBroadcasterV6::new",
    0x4585E0: "GraphwarServerBrokerHandler::new",
    0x463790: "GraphwarTurnManager::new",
    0x465070: "GraphwarColorManager::init_team_colors",
    0x465620: "GraphwarColorManager::new",
    0x465910: "GraphwarTargetManager::new",
    0x467530: "GraphwarPathCalculator::calculate_paths",
    0x469390: "GraphwarGraphicsManager::new",
    0x477BC0: "GraphwarGameStateManager::new",
    0x478490: "GraphwarEntityEffectManager::new",
    0x478FC0: "BotData::new",
    0x47A720: "GraphwarComputerPlayerManager::new",
    0x4AD380: "GraphwarLevelManager::new",
    0x4B3FF0: "EntityDrawer::init",
    0x4B7380: "GraphwarPlane::init",
    0x4BDED0: "GraphwarPlane::clear",
    0x4BF550: "GraphwarAudioControl::init",
    0x4C6B40: "GraphwarReplayControl::init",
    0x4C9190: "GraphwarTextureLoader::new",
    0x4CF440: "GraphwarSetupControl::init",
    0x4EB2C0: "EffectDrawer::clear",
    0x4F8E80: "GraphwarLanVBox::init",
    0x515B30: "GraphwarBackend::new",
    0x517690: "GraphwarGameClient::new",
    0x519100: "GraphwarNameManager::new",
    0x519BA0: "GraphwarEffectManager::new",
    0x522710: "Rc::new_cyclic(GraphwarGraphicsManager)",
    0x522890: "Rc::new_cyclic(shared_1map)",
    0x5229D0: "Rc::new_cyclic(GraphwarServerConnectionHandler)",
    0x522B50: "Rc::new_cyclic(GraphwarGameStateManager)",
    0x522E50: "Rc::new_cyclic(GraphwarTeamManager)",
    0x523020: "Rc::new_cyclic(GraphwarObstacleManager)",
    0x523250: "Rc::new_cyclic(GraphwarPlanePosManager)",
    0x523410: "Rc::new_cyclic(GraphwarReplayControl)",
    0x5236E0: "Rc::new_cyclic(GraphwarFunctionManager)",
    0x5238C0: "Rc::new_cyclic(GraphwarAudioControl)",
    0x523DE0: "Rc::new_cyclic(GraphwarLifeManager)",
    0x524140: "Rc::new_cyclic(GraphwarColorManager)",
    0x5242F0: "Rc::new_cyclic(GraphwarTurnManager)",
}

# Rebuilt symbols that belong purely to upstream gdext internals.
GDEXT_REB_MARKERS = (
    "ClassIdCache",
    "ClassIdEntry",
    "gd::DynTraitImpl",
    "godot_ffi::opaque::Opaque",
    "gd::ClassRegistrationInfo",
    "gd::LoadedClass",
    "gd::ClassMetadata",
    "HashSet<(gd::ClassId, gd::ClassId)>",
    "StartupMessages",
    "StringCache",
    "auto_register_classes",
    "default_registration_info",
    "godot_ffi::initialize",
    "godot_ffi::init_level::InitLevel",
    "HashSet<godot_core::meta::class_id::ClassId>",
)

# Rebuilt symbols belonging exclusively to #[cfg(not(feature = "player-build"))] dev diagnostics.
DEV_DIAG_MARKERS = (
    "RootNodeDiagnostics",
    "ROOT_DIAGNOSTICS",
    "InputDiagnostics",
    "INPUT_DIAGNOSTICS",
    "SetupControlDiagnostics",
    "SETUP_DIAGNOSTICS",
    "ShowcaseDiagnostics",
    "SHOWCASE_DIAGNOSTICS",
    "ButtonDiagnostics",
    "BUTTON_DIAG",
    "EntityDiagnostics",
    "ENTITY_DIAG",
    "EffectDiagnostics",
    "EFFECT_DIAG",
    "PlaneDiagnostics",
    "PLANE_DIAG",
    "ReplayDiagEntry",
    "REPLAY_DIAG",
    "PlaneProbes",
    "PLANE_PROBES",
    "BackendDiagnostics",
    "backend_diagnostics_table",
    "AxisDiagnostics",
    "AXIS_DIAG",
    "receive_probe::",
    "<GraphwarTextureLoader>::paths",
    "_scaffold::",
)
DEV_DIAG_FIRST_FRAME_MARKERS = (
    "diag_attach_live_session",
    "diag_init_replay_session",
    "diag_clear_session",
)

EXTRA_CASES_GD = r'''
	elif scenario == "p2_team_swap":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		press_key(screen_node("LanLobby"), "create_game")
		mark("p2_create_game")
		if not await wait_screen("GameSetup"): quit(1); return
		if not await wait_player_count(1): quit(1); return
		await wait_frames(15)
		var gs := screen_node("GameSetup")
		for tier in [0, 3]:
			press_key(gs, "add_bot")
			if not await wait_screen("AddBotPopUp"): quit(1); return
			await wait_frames(4)
			press_key(screen_node("AddBotPopUp"), "add_bot_%d" % tier)
			await wait_frames(15)
		if not await wait_player_count(3): quit(1); return
		mark("p2_3players_ready")
		var entries := setup_player_entries()
		var ct0 := entries[0].find_child("ChangeTeamButton", true, false) as Button
		if ct0: ct0.emit_signal("pressed")
		await wait_frames(15)
		mark("p2_after_swap_1")
		entries = setup_player_entries()
		var ct1 := entries[-1].find_child("ChangeTeamButton", true, false) as Button
		if ct1: ct1.emit_signal("pressed")
		await wait_frames(15)
		mark("p2_after_swap_2")
		entries = setup_player_entries()
		var add_s := entries[0].find_child("AddSoldierButton", true, false) as Button
		if add_s: add_s.emit_signal("pressed")
		await wait_frames(10)
		var rm_s := entries[1].find_child("RemoveSoldierButton", true, false) as Button
		if rm_s: rm_s.emit_signal("pressed")
		await wait_frames(10)
		mark("p2_after_soldier_edits")
		var t1_box := gs.find_child("Team1Container", true, false)
		var t2_box := gs.find_child("Team2Container", true, false)
		var t1_list: Array[Node] = []
		var t2_list: Array[Node] = []
		for c in t1_box.get_children():
			if c.find_child("RemovePlayerButton", true, false) != null: t1_list.append(c)
		for c in t2_box.get_children():
			if c.find_child("RemovePlayerButton", true, false) != null: t2_list.append(c)
		var victim: Node = t1_list[-1] if t1_list.size() >= 2 else t2_list[-1]
		var rm_p := victim.find_child("RemovePlayerButton", true, false) as Button
		if rm_p: rm_p.emit_signal("pressed")
		await wait_frames(15)
		mark("p2_after_remove_player")
		press_key(gs, "start_game")
		mark("p2_start_pressed")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(15)
		mark("p2_play_active")
		press_key(screen_node("PlayScreen"), "ask_exit_play")
		if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
		press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(15)
		mark("p2_exited")

	elif scenario == "p3_bot4_same_room_rematch":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		press_key(screen_node("LanLobby"), "create_game")
		mark("m1_create_game_pressed")
		if not await configure_setup_room("m1"): quit(1); return
		press_key(screen_node("GameSetup"), "start_game")
		mark("m1_start_pressed")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(10)
		mark("m1_play_active")
		if not await wait_screen("EndGamePopUp", 2400): quit(1); return
		mark("m1_endgame_popup")
		if not await wait_screen("GameSetup", 900): quit(1); return
		await wait_frames(15)
		mark("m1_returned_setup")
		press_key(screen_node("GameSetup"), "start_game")
		mark("m2_same_room_start")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(15)
		mark("m2_play_active")
		press_key(screen_node("PlayScreen"), "ask_exit_play")
		if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
		press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(15)
		mark("m2_exited")

	elif scenario == "p3_diffeq_fire":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		press_key(screen_node("LanLobby"), "create_game")
		mark("diffeq_create_game")
		if not await configure_setup_room("m1"): quit(1); return
		var gs := screen_node("GameSetup")
		press_named(gs, "FunctionModeButton")
		await wait_frames(10)
		mark("diffeq_mode_set")
		press_key(gs, "start_game")
		mark("diffeq_start_pressed")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(20)
		mark("diffeq_play_active")
		fire_formula("0")
		mark("diffeq_human_fired")
		await wait_frames(300)
		mark("diffeq_before_exit")
		press_key(screen_node("PlayScreen"), "ask_exit_play")
		if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
		press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(15)
		mark("diffeq_exited")

	elif scenario == "p4_campaign_switch":
		press_key(screen_node("MainMenu"), "campaign")
		if not await wait_screen("Campaign"): quit(1); return
		await wait_frames(10)
		for lvl in ["level_0", "level_6", "level_7", "level_8"]:
			mark("camp_" + lvl + "_select")
			press_key(screen_node("Campaign"), lvl)
			if not await wait_screen("JoinLevelPopUp"): quit(1); return
			await wait_frames(5)
			press_key(screen_node("JoinLevelPopUp"), "start_level")
			mark("camp_" + lvl + "_start")
			if not await wait_screen("PlayScreen", 900): quit(1); return
			await wait_frames(20)
			if lvl == "level_7":
				fire_formula("0")
				await wait_frames(120)
			mark("camp_" + lvl + "_before_exit")
			press_key(screen_node("PlayScreen"), "ask_exit_play")
			if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
			press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
			if not await wait_screen("Campaign"): quit(1); return
			await wait_frames(15)
			mark("camp_" + lvl + "_exited")
		press_key(screen_node("Campaign"), "exit_campaign")
		if not await wait_screen("MainMenu"): quit(1); return
		await wait_frames(10)
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		press_key(screen_node("LanLobby"), "create_game")
		mark("camp_to_mp_create")
		if not await configure_setup_room("mp"): quit(1); return
		press_key(screen_node("GameSetup"), "start_game")
		mark("camp_to_mp_start")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(15)
		press_key(screen_node("PlayScreen"), "ask_exit_play")
		if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
		press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(15)
		mark("camp_to_mp_exited")

	elif scenario == "p5_client_screens":
		press_key(screen_node("MainMenu"), "player_settings")
		if not await wait_screen("PlayerScreen"): quit(1); return
		await wait_frames(15)
		mark("p5_player_screen")
		press_key(screen_node("PlayerScreen"), "faces")
		await wait_frames(8)
		press_key(screen_node("PlayerScreen"), "hats")
		await wait_frames(8)
		press_key(screen_node("PlayerScreen"), "skins")
		await wait_frames(8)
		press_key(screen_node("PlayerScreen"), "exit_player_settings")
		if not await wait_screen("MainMenu"): quit(1); return
		await wait_frames(10)
		mark("p5_after_player_screen")
		press_key(screen_node("MainMenu"), "replay")
		if not await wait_screen("ReplayLobby"): quit(1); return
		await wait_frames(20)
		mark("p5_replay_lobby")
		var play_btn := find_graphwar_button(screen_node("ReplayLobby"), "play_replay")
		if play_btn == null: push_error("No play_replay"); quit(1); return
		play_btn.emit_signal("pressed")
		if not await wait_screen("PlayScreen", 600): quit(1); return
		await wait_frames(20)
		mark("p5_replay_playing")
		var play := screen_node("PlayScreen")
		press_key(play, "\u23ed")
		await wait_frames(15)
		press_key(play, "\u23ee\ufe0e")
		await wait_frames(15)
		press_key(play, "ask_exit_play")
		if not await wait_screen("ReplayLobby", 600): quit(1); return
		await wait_frames(15)
		mark("p5_replay_exited")
'''

CUSTOM_DRIVER = DRIVER_GDSCRIPT.replace(
    '\telse:\n\t\tpush_error("Unknown scenario: " + scenario)',
    EXTRA_CASES_GD + '\n\telse:\n\t\tpush_error("Unknown scenario: " + scenario)',
)


def parse_elf_sections(data: bytes) -> dict[str, tuple]:
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 58)
    secs = [struct.unpack_from("<IIQQQQIIQQ", data, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    shstr = secs[e_shstrndx][4]
    return {data[shstr + s[0] : data.index(b"\0", shstr + s[0])].decode(): s for s in secs}


def parse_fdes(data: bytes, eh: tuple) -> list[tuple[int, int]]:
    eh_va, eh_off, eh_sz = eh[3], eh[4], eh[5]
    fdes = []
    pos = eh_off
    end = eh_off + eh_sz
    while pos + 4 <= end:
        length = struct.unpack_from("<I", data, pos)[0]
        if length == 0:
            break
        rec_end = pos + 4 + length
        cie_ptr = struct.unpack_from("<I", data, pos + 4)[0]
        if cie_ptr != 0:
            loc_off = pos + 8
            pc_begin = eh_va + (loc_off - eh_off) + struct.unpack_from("<i", data, loc_off)[0]
            pc_range = struct.unpack_from("<I", data, loc_off + 4)[0]
            fdes.append((pc_begin, pc_begin + pc_range))
        pos = rec_end
    fdes.sort()
    return fdes


def extract_orig_k0_sites(so_path: Path = ORIG_SO) -> tuple[list[dict], list[tuple[int, int]]]:
    """Statically extract all 75 RandomState::new::KEYS k0 write sites across all 54 FDEs in Linux 2.0.60."""
    data = so_path.read_bytes()
    secs = parse_elf_sections(data)
    t_va, t_off, t_sz = secs[".text"][3], secs[".text"][4], secs[".text"][5]
    text = data[t_off : t_off + t_sz]
    fdes = parse_fdes(data, secs[".eh_frame"])
    fde_starts = [a for a, _ in fdes]

    def fde_of(va: int) -> tuple[int, int]:
        i = bisect.bisect_right(fde_starts, va) - 1
        require(i >= 0 and fdes[i][0] <= va < fdes[i][1], f"No FDE for 0x{va:x}")
        return fdes[i]

    # Locate every LEA targeting ORIG_TLS_GOT.
    got_fdes: set[tuple[int, int]] = set()
    i = 0
    while True:
        idx = text.find(b"\x8d\x3d", i)
        if idx < 0:
            break
        if idx >= 1 and text[idx - 1] in (0x48, 0x4C) and idx + 6 <= t_sz:
            va = t_va + idx - 1
            disp = struct.unpack_from("<i", text, idx + 2)[0]
            if va + 7 + disp == ORIG_TLS_GOT:
                got_fdes.add(fde_of(va))
        i = idx + 1

    # Also find every direct call to the 7 __getit helpers.
    getit_callers: set[tuple[int, int]] = set()
    i = 0
    while True:
        idx = text.find(b"\xe8", i)
        if idx < 0:
            break
        if idx + 5 <= t_sz:
            va = t_va + idx
            disp = struct.unpack_from("<i", text, idx + 1)[0]
            if va + 5 + disp in ORIG_GETIT_FNS:
                getit_callers.add(fde_of(va))
        i = idx + 1

    all_fdes = sorted((got_fdes - {fde_of(g) for g in ORIG_GETIT_FNS}) | getit_callers)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    sites: list[dict] = []
    for a, b in all_fdes:
        insns = list(md.disasm(text[a - t_va : b - t_va], a))
        found: dict[int, dict] = {}
        for k, ins in enumerate(insns):
            if ins.mnemonic == "call":
                try:
                    tgt = int(ins.op_str, 0)
                except ValueError:
                    tgt = 0
                if tgt in ORIG_GETIT_FNS:
                    for j in range(k + 1, min(len(insns), k + 15)):
                        w = insns[j]
                        if w.mnemonic == "inc" and w.op_str.startswith("qword ptr [") and "+" not in w.op_str:
                            reg = w.op_str[len("qword ptr [") : -1]
                            found[w.address] = dict(addr=w.address, reg=reg, delta=1, fn=a)
                            break
            if ins.mnemonic == "mov" and ", qword ptr [" in ins.op_str and ins.op_str.endswith("]"):
                lhs, rhs = [x.strip() for x in ins.op_str.split(",")]
                if rhs.startswith("qword ptr [") and "+" not in rhs and "-" not in rhs:
                    base = rhs[len("qword ptr [") : -1]
                    aliases = {base}
                    if k > 0 and insns[k - 1].mnemonic == "mov" and insns[k - 1].op_str.endswith(f", {base}"):
                        aliases.add(insns[k - 1].op_str.split(",")[0].strip())
                    has_hi = any(
                        insns[j].mnemonic == "mov" and insns[j].op_str.endswith(f"qword ptr [{base} + 8]")
                        for j in range(k + 1, min(len(insns), k + 6))
                    )
                    if has_hi:
                        k0_regs = {lhs}
                        leas: dict[str, int] = {}
                        for j in range(k + 1, min(len(insns), k + 20)):
                            w = insns[j]
                            if w.mnemonic == "mov" and w.op_str.endswith(f", {lhs}") and w.op_str.startswith("qword ptr [rsp"):
                                spill = w.op_str.split(",")[0].strip()
                                for j2 in range(j + 1, min(len(insns), k + 20)):
                                    w2 = insns[j2]
                                    if w2.mnemonic == "mov" and w2.op_str.endswith(f", {spill}"):
                                        k0_regs.add(w2.op_str.split(",")[0].strip())
                            if w.mnemonic == "inc" and w.op_str.strip() in k0_regs:
                                leas[w.op_str.strip()] = leas.get(w.op_str.strip(), 0) + 1
                            elif w.mnemonic == "add" and ", " in w.op_str:
                                a_dst, a_imm = [x.strip() for x in w.op_str.split(",", 1)]
                                if a_dst in k0_regs:
                                    try:
                                        leas[a_dst] = leas.get(a_dst, 0) + int(a_imm, 0)
                                    except ValueError:
                                        pass
                            elif w.mnemonic == "lea":
                                dst, expr = [x.strip() for x in w.op_str.split(",", 1)]
                                for kr in list(k0_regs):
                                    m = re.match(rf"^\[{re.escape(kr)} \+ (0x[0-9a-f]+|\d+)\]$", expr)
                                    if m:
                                        leas[dst] = int(m.group(1), 0)
                            elif w.mnemonic == "mov" and w.op_str.startswith("qword ptr [") and ", " in w.op_str:
                                dst_mem, src = [x.strip() for x in w.op_str.split(",")]
                                dst_reg = dst_mem[len("qword ptr [") : -1]
                                if dst_reg in aliases and src in leas:
                                    found[w.address] = dict(addr=w.address, reg=dst_reg, delta=leas[src], fn=a)
                                    break
        require(found, f"No k0 increment site extracted in 0x{a:06x}..0x{b:06x}")
        sites.extend(sorted(found.values(), key=lambda x: x["addr"]))
    require(len(all_fdes) == 54 and len(sites) == 75, f"Expected 54 FDEs / 75 sites, got {len(all_fdes)} / {len(sites)}")
    return sites, fdes


def resolve_rebuilt_rs_sites(
    so_path: Path,
) -> tuple[list[int], list[tuple[int, int, str]], list[dict], int]:
    """Resolve RandomState::new::{closure#0} entries (empty on release), symbols, ctor hooks, and resubscribe."""
    out = subprocess.check_output(["nm", "-C", "--defined-only", "-S", str(so_path)], text=True)
    rs_addrs: list[int] = []
    syms: list[tuple[int, int, str]] = []
    ctor_hooks: list[dict] = []
    resub_addr = 0
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 3:
            continue
        if len(parts) == 4 and len(parts[1]) == 16:
            addr, size, stype, name = int(parts[0], 16), int(parts[1], 16), parts[2], parts[3]
        elif len(parts) >= 3 and len(parts[1]) == 1:
            addr, size, stype, name = int(parts[0], 16), 0, parts[1], " ".join(parts[2:])
        else:
            continue
        if stype.lower() == "t" and addr:
            if size:
                syms.append((addr, addr + size, name))
            if name == "<std::hash::random::RandomState>::new::{closure#0}":
                rs_addrs.append(addr)
            elif name == "<gw2_rebuild::graphwar_backend::GraphwarBackend>::resubscribe_to_events":
                resub_addr = addr
            elif name == "<gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager>::new::{closure#0}":
                ctor_hooks.append(dict(addr=addr, tag="GraphwarFunctionManager::new"))
            elif name == "<gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager>::new::{closure#0}":
                ctor_hooks.append(dict(addr=addr, tag="GraphwarTurnManager::new"))
            elif name == "<gw2_rebuild::effect_drawer::node_class::EffectDrawer as godot_core::gen::classes::control::re_export::IControl>::init":
                ctor_hooks.append(dict(addr=addr, tag="EffectDrawer::init"))
            elif name == "<gw2_rebuild::graphwar_plane::node_class::GraphwarPlane>::clear_state":
                ctor_hooks.append(dict(addr=addr, tag="EffectDrawer::clear(groups)"))
            elif name == "<regex_automata::hybrid::dfa::Cache>::new":
                ctor_hooks.append(dict(addr=addr, tag="regex::DfaCache"))
            elif name.startswith("<regex_automata::util::captures::GroupInfo>::new::<") and not name.endswith("::{closure#0}"):
                ctor_hooks.append(dict(addr=addr, tag="regex::GroupInfo"))
    syms.sort()
    rs_addrs.sort()
    require(bool(resub_addr), f"No GraphwarBackend::resubscribe_to_events symbol in {so_path}")
    return rs_addrs, syms, ctor_hooks, resub_addr


def extract_rebuilt_release_k0_sites(so_path: Path) -> tuple[list[dict], dict[int, str]]:
    """Extract all RandomState::new::KEYS k0 write sites from an optimized release libgw2_rebuild.so."""
    data = so_path.read_bytes()
    secs = parse_elf_sections(data)
    t_va, t_off, t_sz = secs[".text"][3], secs[".text"][4], secs[".text"][5]
    text = data[t_off : t_off + t_sz]
    got_va, got_off = secs[".got"][3], secs[".got"][4]
    rela_va, rela_off, rela_sz = secs[".rela.dyn"][3], secs[".rela.dyn"][4], secs[".rela.dyn"][5]
    fdes = parse_fdes(data, secs[".eh_frame"])
    fde_starts = [a for a, _ in fdes]

    def fde_of(va: int) -> tuple[int, int] | None:
        i = bisect.bisect_right(fde_starts, va) - 1
        return fdes[i] if i >= 0 and fdes[i][0] <= va < fdes[i][1] else None

    out = subprocess.check_output(["nm", "-C", "--defined-only", "-S", str(so_path)], text=True)
    keys_dtpoff: int | None = None
    getit_fns: set[int] = set()
    fn_names: dict[int, str] = {}
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and len(parts[1]) == 16:
            addr, _size, stype, name = int(parts[0], 16), int(parts[1], 16), parts[2], parts[3]
            if stype.lower() == "t":
                fn_names[addr] = name
            if "<std::hash::random::RandomState>::new::KEYS::" in name and "__RUST_STD_INTERNAL_VAL" in name:
                keys_dtpoff = addr
            elif "<std::hash::random::RandomState>::new::KEYS::" in name and "call_once" in name:
                getit_fns.add(addr)
    require(keys_dtpoff is not None, f"Could not locate RandomState::new::KEYS TLS symbol in {so_path}")

    tls_got: int | None = None
    for off in range(rela_off, rela_off + rela_sz, 24):
        r_offset, r_info, _ = struct.unpack_from("<QQq", data, off)
        if (r_info & 0xFFFFFFFF) == 16:
            _, v1 = struct.unpack_from("<QQ", data, got_off + (r_offset - got_va))
            if v1 == keys_dtpoff:
                tls_got = r_offset
                break
    require(tls_got is not None, f"Could not locate DTPMOD64 GOT slot for dtpoff=0x{keys_dtpoff:x}")

    got_fdes: set[tuple[int, int]] = set()
    for idx in range(t_sz - 4):
        disp = struct.unpack_from("<i", text, idx)[0]
        if t_va + idx + 4 + disp == tls_got and idx >= 2 and (text[idx - 1] & 0xC7) == 0x05:
            f = fde_of(t_va + idx)
            if f:
                got_fdes.add(f)

    getit_callers: set[tuple[int, int]] = set()
    i = 0
    while True:
        idx = text.find(b"\xe8", i)
        if idx < 0:
            break
        if idx + 5 <= t_sz:
            va = t_va + idx
            if va + 5 + struct.unpack_from("<i", text, idx + 1)[0] in getit_fns:
                f = fde_of(va)
                if f:
                    getit_callers.add(f)
        i = idx + 1

    all_fdes = sorted((got_fdes - {f for g in getit_fns if (f := fde_of(g))}) | getit_callers)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    sites: list[dict] = []
    for a, b in all_fdes:
        insns = list(md.disasm(text[a - t_va : b - t_va], a))
        found: dict[int, dict] = {}
        for k, ins in enumerate(insns):
            if ins.mnemonic == "call":
                try:
                    tgt = int(ins.op_str, 0)
                except ValueError:
                    tgt = 0
                if tgt in getit_fns:
                    for j in range(k + 1, min(len(insns), k + 15)):
                        w = insns[j]
                        if w.mnemonic == "inc" and w.op_str.startswith("qword ptr [") and "+" not in w.op_str:
                            reg = w.op_str[len("qword ptr [") : -1]
                            found[w.address] = dict(addr=w.address, reg=reg, off=0, delta=1, fn=a)
                            break
                        if w.mnemonic == "add" and w.op_str.startswith("qword ptr [") and "+" not in w.op_str.split(",")[0]:
                            lhs_m, imm = [x.strip() for x in w.op_str.split(",", 1)]
                            reg = lhs_m[len("qword ptr [") : -1]
                            found[w.address] = dict(addr=w.address, reg=reg, off=0, delta=int(imm, 0), fn=a)
                            break
            if ins.mnemonic == "mov" and ", qword ptr [" in ins.op_str and ins.op_str.endswith("]"):
                lhs, rhs = [x.strip() for x in ins.op_str.split(",")]
                m_base = re.match(r"^qword ptr \[([a-z0-9]+)(?: \+ (0x[0-9a-f]+|\d+))?\]$", rhs)
                if m_base:
                    base = m_base.group(1)
                    off0 = int(m_base.group(2), 0) if m_base.group(2) else 0
                    if off0 not in (0, 8):
                        continue
                    hi_hex = f"qword ptr [{base} + {hex(off0 + 8) if off0 + 8 >= 10 else off0 + 8}]"
                    hi_dec = f"qword ptr [{base} + {off0 + 8}]"
                    aliases = {base}
                    spill_slots: set[str] = set()
                    if k > 0 and insns[k - 1].mnemonic == "mov":
                        p_lhs, p_rhs = [x.strip() for x in insns[k - 1].op_str.split(",", 1)]
                        if p_rhs == base:
                            aliases.add(p_lhs)
                        elif p_lhs == base and p_rhs.startswith("qword ptr [rsp"):
                            spill_slots.add(p_rhs)
                    has_hi = any(
                        insns[j].mnemonic == "mov"
                        and (insns[j].op_str.endswith(hi_hex) or insns[j].op_str.endswith(hi_dec))
                        for j in range(max(0, k - 3), min(len(insns), k + 8))
                    )
                    if has_hi:
                        k0_regs = {lhs}
                        leas: dict[str, int] = {}
                        for j in range(k + 1, min(len(insns), k + 24)):
                            w = insns[j]
                            if w.mnemonic == "mov" and ", " in w.op_str:
                                w_lhs, w_rhs = [x.strip() for x in w.op_str.split(",", 1)]
                                if w_rhs in spill_slots:
                                    aliases.add(w_lhs)
                                if w_rhs in k0_regs and w_lhs.startswith("qword ptr [rsp"):
                                    for j2 in range(j + 1, min(len(insns), k + 24)):
                                        w2 = insns[j2]
                                        if w2.mnemonic == "mov" and w2.op_str.endswith(f", {w_lhs}"):
                                            k0_regs.add(w2.op_str.split(",")[0].strip())
                            if w.mnemonic == "inc" and w.op_str.strip() in k0_regs:
                                leas[w.op_str.strip()] = leas.get(w.op_str.strip(), 0) + 1
                            elif w.mnemonic == "add" and ", " in w.op_str:
                                a_dst, a_imm = [x.strip() for x in w.op_str.split(",", 1)]
                                if a_dst in k0_regs:
                                    try:
                                        leas[a_dst] = leas.get(a_dst, 0) + int(a_imm, 0)
                                    except ValueError:
                                        pass
                            elif w.mnemonic == "lea":
                                dst, expr = [x.strip() for x in w.op_str.split(",", 1)]
                                for kr in list(k0_regs):
                                    m = re.match(rf"^\[{re.escape(kr)} \+ (0x[0-9a-f]+|\d+)\]$", expr)
                                    if m:
                                        leas[dst] = int(m.group(1), 0)
                            elif w.mnemonic == "mov" and w.op_str.startswith("qword ptr [") and ", " in w.op_str:
                                dst_mem, src = [x.strip() for x in w.op_str.split(",")]
                                m_dst = re.match(r"^qword ptr \[([a-z0-9]+)(?: \+ (0x[0-9a-f]+|\d+))?\]$", dst_mem)
                                if m_dst:
                                    d_reg = m_dst.group(1)
                                    d_off = int(m_dst.group(2), 0) if m_dst.group(2) else 0
                                    if d_reg in aliases and d_off == off0 and src in leas:
                                        found[w.address] = dict(addr=w.address, reg=d_reg, off=d_off, delta=leas[src], fn=a)
                                        break
        require(found, f"No k0 increment site extracted in release FDE 0x{a:06x} ({fn_names.get(a, '?')})")
        sites.extend(sorted(found.values(), key=lambda x: x["addr"]))
    return sites, fn_names


def resolve_rebuilt_release_hooks(so_path: Path) -> dict[str, int]:
    """Resolve core lifecycle and subscription hooks directly from nm for release binaries."""
    out = subprocess.check_output(["nm", "-C", "--defined-only", str(so_path)], text=True)
    hooks: dict[str, int] = {}
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) != 3 or parts[1].lower() != "t":
            continue
        addr, name = int(parts[0], 16), parts[2]
        if name == "gw2_rebuild::graphwar_game_server::game_server_thread":
            hooks["server_thread"] = addr
        elif name == "<gw2_rebuild::graphwar_event_handler::GraphwarEventHandler>::subscribe_to_event":
            hooks["event_sub_enter"] = addr
    require("server_thread" in hooks and "event_sub_enter" in hooks, f"Missing release hooks in {so_path}: {hooks}")
    return hooks


def resolve_rebuilt_backend_subs(so_path: Path) -> list[dict]:
    """Resolve all monomorphized GraphwarBackend::subscribe_to_event entries."""
    out = subprocess.check_output(["nm", "-C", "--defined-only", str(so_path)], text=True)
    entries = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[1].lower() == "t" and "GraphwarBackend::subscribe_to_event" in parts[2]:
            entries.append(dict(addr=int(parts[0], 16), name=parts[2]))
    return entries


def build_agent_js(cfg: dict) -> str:
    return f"""
'use strict';
const CFG = {json.dumps(cfg)};
const IS_ORIG = CFG.target === 'original';
const PIN_HASH = CFG.pin_hash || '';
const PIN_CHACHA = CFG.pin_chacha || '';
const ORIG_K0_SITES = CFG.orig_k0_sites || [];
const ORIG_SHARED = CFG.orig_shared_callers || [];
const REBUILT_RS_ADDRS = CFG.rebuilt_rs_addrs || [];
const REBUILT_K0_SITES = CFG.rebuilt_k0_sites || [];
const REBUILT_SHARED = CFG.rebuilt_shared_callers || [];
const REBUILT_CTOR_HOOKS = CFG.rebuilt_ctor_hooks || [];

let modBase = null;
let modEnd = null;
let attached = false;
let seq = 0;
let currentPhase = 'pre_dlopen';

let serverSeq = 0;
let searchSeq = 0;
const tidRole = {{}};

function roleOf(tid) {{
  return tidRole[tid] || ('tid:' + tid);
}}

const mapInits = [];
const lifecycle = [];
const entropyLog = [];
const wireFrames = [];
const txBufs = {{}};
const rxBufs = {{}};
const sharedCallerStack = {{}};
const pendingEventSub = {{}};
const pendingBackendSub = {{}};
const pendingCtorStack = {{}};
const inResubscribe = {{}};

function pushLife(kind, extra) {{
  const tid = Process.getCurrentThreadId();
  const row = {{ seq: seq++, tid: tid, role: roleOf(tid), phase: currentPhase, kind: kind }};
  if (extra) for (const k of Object.keys(extra)) row[k] = extra[k];
  lifecycle.push(row);
}}

function safeUtf8(ptr, len) {{
  if (ptr.isNull() || len <= 0 || len > 128) return '';
  try {{ return ptr.readUtf8String(len); }} catch (e) {{ return ''; }}
}}

function attachLibrary(mod) {{
  if (attached) return;
  attached = true;
  tidRole[Process.getCurrentThreadId()] = 'main';
  modBase = mod.base;
  modEnd = mod.base.add(mod.size);

  Interceptor.attach(modBase.add(CFG.server_entry), {{
    onEnter() {{
      const tid = Process.getCurrentThreadId();
      if (!tidRole[tid]) tidRole[tid] = 'server#' + (++serverSeq);
      pushLife('server_enter');
    }},
    onLeave() {{ pushLife('server_leave'); }},
  }});

  if (CFG.bot_test) {{
    Interceptor.attach(modBase.add(CFG.bot_test.entry), {{
      onEnter() {{
        const tid = Process.getCurrentThreadId();
        if (!tidRole[tid]) tidRole[tid] = 'search#' + (++searchSeq);
        pushLife('search_enter');
      }},
      onLeave() {{ pushLife('search_leave'); }},
    }});
  }}

  for (let i = 0; i < CFG.sub_entries.length; i++) {{
    const ent = CFG.sub_entries[i];
    Interceptor.attach(modBase.add(ent.addr), {{
      onEnter(args) {{
        const tid = Process.getCurrentThreadId();
        pendingEventSub[tid] = safeUtf8(args[1], args[2].toUInt32());
      }},
      onLeave() {{ delete pendingEventSub[Process.getCurrentThreadId()]; }},
    }});
  }}

  if (CFG.resub_entry) {{
    Interceptor.attach(modBase.add(CFG.resub_entry), {{
      onEnter() {{
        const tid = Process.getCurrentThreadId();
        inResubscribe[tid] = (inResubscribe[tid] || 0) + 1;
      }},
      onLeave() {{
        const tid = Process.getCurrentThreadId();
        inResubscribe[tid] = Math.max(0, (inResubscribe[tid] || 1) - 1);
      }},
    }});
  }}

  if (IS_ORIG) {{
    Interceptor.attach(modBase.add(CFG.backend_sub_entry), {{
      onEnter(args) {{
        pendingBackendSub[Process.getCurrentThreadId()] = safeUtf8(args[1], args[2].toUInt32());
      }},
      onLeave() {{ delete pendingBackendSub[Process.getCurrentThreadId()]; }},
    }});
    for (let i = 0; i < ORIG_SHARED.length; i++) {{
      const fnRva = ORIG_SHARED[i];
      Interceptor.attach(modBase.add(fnRva), {{
        onEnter() {{
          const tid = Process.getCurrentThreadId();
          const st = sharedCallerStack[tid] || (sharedCallerStack[tid] = []);
          const ret = this.returnAddress;
          const rva = (ret.compare(modBase) >= 0 && ret.compare(modEnd) < 0) ? ret.sub(modBase).toUInt32() : 0;
          st.push([fnRva, rva]);
        }},
        onLeave() {{
          const st = sharedCallerStack[Process.getCurrentThreadId()];
          if (st && st.length) st.pop();
        }},
      }});
    }}
    for (let i = 0; i < ORIG_K0_SITES.length; i++) {{
      const s = ORIG_K0_SITES[i];
      Interceptor.attach(modBase.add(s.addr), function () {{
        const tid = Process.getCurrentThreadId();
        const k0 = this.context[s.reg].readU64().toString();
        const st = sharedCallerStack[tid];
        let caller = 0;
        if (st && st.length) {{
          for (let j = st.length - 1; j >= 0; j--) {{
            if (st[j][0] === s.fn) {{ caller = st[j][1]; break; }}
          }}
        }}
        const ev = pendingEventSub[tid] || pendingBackendSub[tid] || null;
        mapInits.push({{
          seq: seq++, tid: tid, role: roleOf(tid), phase: currentPhase,
          k0: k0, delta: s.delta, site: s.addr, fn: s.fn, caller: caller,
          ev: ev, resub: Boolean(inResubscribe[tid]),
        }});
      }});
    }}
  }} else {{
    for (let i = 0; i < (CFG.backend_sub_entries || []).length; i++) {{
      const ent = CFG.backend_sub_entries[i];
      Interceptor.attach(modBase.add(ent.addr), {{
        onEnter(args) {{
          pendingBackendSub[Process.getCurrentThreadId()] = safeUtf8(args[1], args[2].toUInt32());
        }},
        onLeave() {{ delete pendingBackendSub[Process.getCurrentThreadId()]; }},
      }});
    }}
    for (let i = 0; i < REBUILT_CTOR_HOOKS.length; i++) {{
      const ch = REBUILT_CTOR_HOOKS[i];
      Interceptor.attach(modBase.add(ch.addr), {{
        onEnter() {{
          const tid = Process.getCurrentThreadId();
          const st = pendingCtorStack[tid] || (pendingCtorStack[tid] = []);
          st.push(ch.tag);
        }},
        onLeave() {{
          const st = pendingCtorStack[Process.getCurrentThreadId()];
          if (st && st.length) st.pop();
        }},
      }});
    }}
    if (REBUILT_RS_ADDRS.length > 0) {{
      for (let i = 0; i < REBUILT_RS_ADDRS.length; i++) {{
        const addr = REBUILT_RS_ADDRS[i];
        Interceptor.attach(modBase.add(addr), {{
          onEnter(args) {{
            const tid = Process.getCurrentThreadId();
            const k0 = args[0].readU64().toString();
            const bt = Thread.backtrace(this.context, Backtracer.FUZZY);
            const frames = [];
            for (let j = 0; j < bt.length && frames.length < 24; j++) {{
              const p = bt[j];
              if (p.compare(modBase) >= 0 && p.compare(modEnd) < 0) {{
                frames.push(p.sub(modBase).toUInt32());
              }}
            }}
            const ev = pendingEventSub[tid] || pendingBackendSub[tid] || null;
            const cs = pendingCtorStack[tid];
            const ctor = (cs && cs.length) ? cs[cs.length - 1] : null;
            mapInits.push({{
              seq: seq++, tid: tid, role: roleOf(tid), phase: currentPhase,
              k0: k0, delta: 1, site: addr, frames: frames, ev: ev, ctor: ctor,
              resub: Boolean(inResubscribe[tid]),
            }});
          }},
        }});
      }}
    }} else {{
      for (let i = 0; i < REBUILT_SHARED.length; i++) {{
        const fnRva = REBUILT_SHARED[i];
        Interceptor.attach(modBase.add(fnRva), {{
          onEnter() {{
            const tid = Process.getCurrentThreadId();
            const st = sharedCallerStack[tid] || (sharedCallerStack[tid] = []);
            const ret = this.returnAddress;
            const rva = (ret.compare(modBase) >= 0 && ret.compare(modEnd) < 0) ? ret.sub(modBase).toUInt32() : 0;
            st.push([fnRva, rva]);
          }},
          onLeave() {{
            const st = sharedCallerStack[Process.getCurrentThreadId()];
            if (st && st.length) st.pop();
          }},
        }});
      }}
      for (let i = 0; i < REBUILT_K0_SITES.length; i++) {{
        const s = REBUILT_K0_SITES[i];
        Interceptor.attach(modBase.add(s.addr), function () {{
          const tid = Process.getCurrentThreadId();
          const basePtr = this.context[s.reg];
          const k0 = (s.off ? basePtr.add(s.off) : basePtr).readU64().toString();
          const st = sharedCallerStack[tid];
          let caller = 0;
          if (st && st.length) {{
            for (let j = st.length - 1; j >= 0; j--) {{
              if (st[j][0] === s.fn) {{ caller = st[j][1]; break; }}
            }}
          }}
          const ev = pendingEventSub[tid] || pendingBackendSub[tid] || null;
          mapInits.push({{
            seq: seq++, tid: tid, role: roleOf(tid), phase: currentPhase,
            k0: k0, delta: s.delta, site: s.addr, fn: s.fn, caller: caller, ev: ev,
            resub: Boolean(inResubscribe[tid]), release: true,
          }});
        }});
      }}
    }}
  }}
}}

const libc = Process.getModuleByName('libc.so.6');
const dlopenPtr = Module.findGlobalExportByName('dlopen');
if (dlopenPtr) {{
  Interceptor.attach(dlopenPtr, {{
    onEnter(args) {{ this._path = args[0].isNull() ? '' : args[0].readUtf8String(); }},
    onLeave(retval) {{
      if (attached || retval.isNull() || !this._path) return;
      if (this._path.indexOf(CFG.lib_name) >= 0) {{
        const m = Process.findModuleByName(CFG.lib_name);
        if (m) attachLibrary(m);
      }}
    }},
  }});
}}

function gameCaller(addr, rolePrefix) {{
  return modEnd && addr.compare(modBase) >= 0 && addr.compare(modEnd) < 0 &&
    (!rolePrefix || roleOf(Process.getCurrentThreadId()).startsWith(rolePrefix));
}}

const gr = libc.findExportByName('getrandom');
if (gr) {{
  Interceptor.attach(gr, {{
    onEnter(args) {{
      if (args[1].toUInt32() === 16) {{
        if (!attached) {{
          const m = Process.findModuleByAddress(this.returnAddress);
          if (m && m.name === CFG.lib_name) {{
            attachLibrary(m);
          }}
        }}
        if (gameCaller(this.returnAddress, null)) {{
          this._buf = args[0];
          this._pin = Boolean(PIN_HASH && gameCaller(this.returnAddress, 'server#'));
        }}
      }}
    }},
    onLeave(r) {{
      if (this._buf && r.toInt32() === 16) {{
        if (this._pin) {{
          const b = [];
          for (let i = 0; i < 16; i++) b.push(parseInt(PIN_HASH.substr(i * 2, 2), 16));
          this._buf.writeByteArray(b);
        }}
        const k0 = this._buf.readU64().toString();
        const k1 = this._buf.add(8).readU64().toString();
        const tid = Process.getCurrentThreadId();
        entropyLog.push({{
          seq: seq++, kind: 'hash16', tid: tid, role: roleOf(tid), phase: currentPhase,
          pinned: this._pin, k0: k0, k1: k1,
        }});
      }}
    }},
  }});
}}

if (PIN_CHACHA) {{
  let draws = 0;
  const sc = libc.findExportByName('syscall');
  if (sc) {{
    Interceptor.attach(sc, {{
      onEnter(args) {{
        if (args[0].toInt32() !== 318 || args[2].toUInt32() !== 32) return;
        this.bot = Boolean(CFG.bot_test && gameCaller(this.returnAddress, 'search#'));
        if (this.bot || gameCaller(this.returnAddress, 'server#')) this._buf = args[1];
      }},
      onLeave(r) {{
        if (this._buf && r.toInt32() === 32) {{
          const input = this.bot ? CFG.bot_test.inputs[draws] : PIN_CHACHA;
          if (!input) throw new Error('unexpected extra search input');
          const b = [];
          for (let i = 0; i < 32; i++) b.push(parseInt(input.substr(i * 2, 2), 16));
          this._buf.writeByteArray(b);
          const tid = Process.getCurrentThreadId();
          if (this.bot) {{
            pushLife('search_input', {{ index: draws++, test_input: input }});
          }} else {{
            entropyLog.push({{ seq: seq++, kind: 'chacha32', tid: tid, role: roleOf(tid), phase: currentPhase }});
          }}
        }}
      }},
    }});
  }}
}}

let stdoutCarry = '';
function scanStdout(u8) {{
  let s = '';
  for (let i = 0; i < u8.length; i++) s += String.fromCharCode(u8[i]);
  stdoutCarry += s;
  let nl;
  while ((nl = stdoutCarry.indexOf('\\n')) >= 0) {{
    const line = stdoutCarry.slice(0, nl).trim();
    stdoutCarry = stdoutCarry.slice(nl + 1);
    if (line.indexOf('PHASE_MARK ') === 0) {{
      const tag = line.slice(11).trim();
      currentPhase = tag;
      pushLife('phase_mark', {{ tag: tag }});
      if (tag === 'scenario_done' || tag === 'scenario_abort') {{
        send({{
          kind: 'final_trace',
          done: tag === 'scenario_done',
          trace: {{ map_inits: mapInits, lifecycle: lifecycle, wire_frames: wireFrames, entropy: entropyLog }},
        }});
      }}
    }}
  }}
  if (stdoutCarry.length > 8192) stdoutCarry = stdoutCarry.slice(-1024);
}}

function feedWire(table, dir, fd, u8, tid) {{
  let st = table[fd];
  if (!st) st = table[fd] = {{ buf: new Uint8Array(0), bad: 0 }};
  if (st.bad > 3) return;
  const nb = new Uint8Array(st.buf.length + u8.length);
  nb.set(st.buf, 0);
  nb.set(u8, st.buf.length);
  st.buf = nb;
  let off = 0;
  while (st.buf.length - off >= 2) {{
    const len = (st.buf[off] << 8) | st.buf[off + 1];
    if (len === 0 || len > 60000) {{ st.bad++; st.buf = new Uint8Array(0); return; }}
    if (st.buf.length - off < 2 + len) break;
    const body = st.buf.subarray(off + 2, off + 2 + len);
    if (body[0] !== 0x7b) {{ st.bad++; st.buf = new Uint8Array(0); return; }}
    let txt = '';
    for (let i = 0; i < body.length; i++) txt += String.fromCharCode(body[i]);
    wireFrames.push({{ seq: seq++, tid: tid, role: roleOf(tid), phase: currentPhase, dir: dir, fd: fd, raw: txt }});
    off += 2 + len;
  }}
  if (off > 0) st.buf = st.buf.slice(off);
}}

const writeFn = libc.findExportByName('write');
if (writeFn) {{
  Interceptor.attach(writeFn, {{
    onEnter(args) {{
      const fd = args[0].toInt32();
      const cnt = args[2].toInt32();
      if (cnt <= 0 || cnt > 65536) return;
      if (fd === 1 || fd === 2) {{
        const ab = args[1].readByteArray(cnt);
        if (ab) scanStdout(new Uint8Array(ab));
      }} else if (fd >= 3 && gameCaller(this.returnAddress, null)) {{
        const ab = args[1].readByteArray(cnt);
        if (ab) feedWire(txBufs, 'tx', fd, new Uint8Array(ab), Process.getCurrentThreadId());
      }}
    }},
  }});
}}
for (const nm of ['send', 'sendto']) {{
  const fn = libc.findExportByName(nm);
  if (fn) {{
    Interceptor.attach(fn, {{
      onEnter(args) {{
        const fd = args[0].toInt32();
        const cnt = args[2].toInt32();
        if (fd >= 3 && cnt > 0 && cnt <= 65536 && gameCaller(this.returnAddress, null)) {{
          const ab = args[1].readByteArray(cnt);
          if (ab) feedWire(txBufs, 'tx', fd, new Uint8Array(ab), Process.getCurrentThreadId());
        }}
      }},
    }});
  }}
}}
const recvFn = libc.findExportByName('recv');
if (recvFn) {{
  Interceptor.attach(recvFn, {{
    onEnter(args) {{
      const flags = args[3].toInt32();
      if ((flags & 2) === 0 && args[0].toInt32() >= 3 && gameCaller(this.returnAddress, null)) {{
        this._fd = args[0].toInt32();
        this._buf = args[1];
      }}
    }},
    onLeave(r) {{
      const n = r.toInt32();
      if (this._buf && n > 0 && n <= 65536) {{
        const ab = this._buf.readByteArray(n);
        if (ab) feedWire(rxBufs, 'rx', this._fd, new Uint8Array(ab), Process.getCurrentThreadId());
      }}
    }},
  }});
}}
const readFn = libc.findExportByName('read');
if (readFn) {{
  Interceptor.attach(readFn, {{
    onEnter(args) {{
      if (args[0].toInt32() >= 3 && gameCaller(this.returnAddress, null)) {{
        this._fd = args[0].toInt32();
        this._buf = args[1];
      }}
    }},
    onLeave(r) {{
      const n = r.toInt32();
      if (this._buf && n > 0 && n <= 65536) {{
        const ab = this._buf.readByteArray(n);
        if (ab) feedWire(rxBufs, 'rx', this._fd, new Uint8Array(ab), Process.getCurrentThreadId());
      }}
    }},
  }});
}}

rpc.exports = {{
  flush() {{
    return {{ map_inits: mapInits, lifecycle: lifecycle, wire_frames: wireFrames, entropy: entropyLog }};
  }},
}};
"""


def find_orig_fde(fdes: list[tuple[int, int]], va: int) -> int:
    starts = [a for a, _ in fdes]
    i = bisect.bisect_right(starts, va) - 1
    if i >= 0 and fdes[i][0] <= va < fdes[i][1]:
        return fdes[i][0]
    return 0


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


def simplify_rebuilt_stack(frames: list[str]) -> str:
    mtype = extract_map_type(frames)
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
        if any(s in f for s in skip_substrings):
            continue
        cleaned = re.sub(r"gw2_rebuild::[a-z0-9_]+::", "", f)
        if cleaned not in useful:
            useful.append(cleaned)
        if len(useful) >= 3:
            break
    if not useful:
        useful = frames[:3]
    caller_str = " <- ".join(useful)
    return f"{mtype} @ {caller_str}" if mtype else caller_str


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
                site_rank = rel_ranks.get(ev["site"], 0)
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
                phase=ev["phase"], site=raw_site, label=label,
                ev=ev.get("ev"), ctor=ctor, resub=bool(ev.get("resub")),
                release=is_rel, site_rank=site_rank,
            ))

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


TEXTURE_LOADER_ORDER = (
    "axis", "function", "turns", "time", "view",
    "bool", "bool", "String", "String", "String", "ranks", "chat",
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
        return (
            "EntityDrawer::init#0(closing_ticks)",
            "EntityDrawer::init#sprite",
            "EntityDrawer::init#sprite",
            "EntityDrawer::init#sprite",
            "EntityDrawer::init#4(name_labels)",
        )[sub]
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


def canonical_reb_release(e: dict, sub: int, prev_tags: list[str]) -> str:
    """Canonicalize an event extracted from an optimized release libgw2_rebuild.so."""
    lbl = e["label"]
    ev = e.get("ev")
    rank = int(e.get("site_rank", 0))
    if ev is not None:
        return f"resub:{ev}" if e.get("resub") else f"sub:{ev}"
    if is_dev_diag_event(e):
        return "dev_diagnostic"
    if any(k in lbl for k in GDEXT_REB_MARKERS):
        return "gdext_internal"
    # Prefer caller symbol ONLY when it names a specific manager (resolving ICF-merged Rc::new_cyclic).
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
    if "GameServerData>::new" in target_lbl or "game_server_thread" in target_lbl or "GraphwarGameClient>::with_transport" in target_lbl:
        idx = sub if e["delta"] == 2 else rank
        if idx == 0:
            return "EventHandler::new"
        if idx == 1:
            return "ModuleContainer::new"
        return f"REL_OOB:{idx}:{lbl[:70]}"
    if "GraphwarBanList>::new" in target_lbl:
        idx = sub if e["delta"] == 2 else rank
        tags = ("BanList::new#0(banned)", "BanList::new#1(by_connection)")
        return tags[idx] if 0 <= idx < len(tags) else f"REL_OOB:{idx}:{lbl[:70]}"
    if "GraphwarServerConnectionHandler" in target_lbl:
        idx = sub if e["delta"] == 2 else rank
        tags = ("ServerConnHandler::new#0(connections)", "ServerConnHandler::new#1(last_received)")
        return tags[idx] if 0 <= idx < len(tags) else f"REL_OOB:{idx}:{lbl[:70]}"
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
        return f"GraphwarGraphicsManager::new#{sub}"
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
    if "GraphwarPlane>::clear_state" in target_lbl:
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
        tags = ("EntityDrawer::init#0(closing_ticks)", "EntityDrawer::init#4(name_labels)")
        return tags[rank] if 0 <= rank < len(tags) else f"REL_OOB:{rank}:{lbl[:70]}"
    if "EffectDrawer" in target_lbl:
        return "EffectDrawer::init"
    if "GraphwarPlane" in target_lbl:
        return "FunctionDrawer::new"
    if "GraphwarLanVBox" in target_lbl:
        return "GraphwarLanVBox::init"
    if "GraphwarSetupControl" in target_lbl:
        return f"GraphwarSetupControl::init#{sub}"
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
    if any(k in lbl for k in GDEXT_REB_MARKERS):
        return "gdext_internal"
    # Check HashMap/HashSet map-type prefix FIRST to avoid fuzzy stack-tail collisions
    # and enforce concrete field-type ordering on multi-map structs.
    mtype = lbl.split(" @ ", 1)[0] if " @ " in lbl else ""
    if "determinize::state::State" in mtype or "regex_automata::hybrid" in mtype:
        return "regex::DfaCache"
    if "Arc<str>, regex_automata" in mtype:
        return "regex::GroupInfo"
    if "regex_automata::hybrid" in lbl or "regex_automata::util::sparse_set" in lbl or "determinize::state::State" in lbl:
        return "regex::DfaCache"
    if "regex_automata::util::captures::GroupInfoInner" in lbl or "Arc<str>, regex_automata" in lbl:
        return "regex::GroupInfo"
    if "HashMap<(i32, i32), u32>" in lbl:
        return "PathCalculator::occupants"
    if "HashSet<(i32, i32)>" in lbl:
        return "PathCalculator::seen"
    if ("HashMap<u32, Vec<u32>>" in lbl and "calculate_paths" in lbl) or "<GraphwarPathCalculator>::calculate_paths" in lbl:
        return "PathCalculator::result"
    if "GraphwarShotCalculator" in lbl or "GraphwarShotResult" in lbl or ("HashSet<u32>" in lbl and "Target" not in lbl):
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
    if "<GraphwarLevelManager>::new" in lbl:
        return "GraphwarLevelManager::new"
    if "GraphwarTextureLoader" in lbl:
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


def expand_canonical(side: str, events: list[dict]) -> list[tuple[int, str, str]]:
    out = []
    tags: list[str] = []
    for e in events:
        if side == "original":
            for s in range(e["delta"]):
                tag = canonical_orig(e, s)
                out.append((e["ordinal"] + s, tag, e["phase"]))
                tags.append(tag)
        elif e.get("release"):
            for s in range(e["delta"]):
                tag = canonical_reb_release(e, s, tags)
                out.append((e["ordinal"] + s, tag, e["phase"]))
                tags.append(tag)
        else:
            tag = canonical_reb(e, tags)
            out.append((e["ordinal"], tag, e["phase"]))
            tags.append(tag)
    return out


def strip_validated_regex_triples(
    seq: list[tuple[int, str, str]],
) -> tuple[list[tuple[int, str, str]], int, list[dict]]:
    """Remove only complete [regex::GroupInfo, regex::DfaCache, regex::DfaCache] triples."""
    out: list[tuple[int, str, str]] = []
    errors: list[dict] = []
    triples = 0
    i = 0
    n = len(seq)
    while i < n:
        tag = seq[i][1]
        if tag.startswith("regex::"):
            if (
                i + 2 < n
                and seq[i][1] == "regex::GroupInfo"
                and seq[i + 1][1] == "regex::DfaCache"
                and seq[i + 2][1] == "regex::DfaCache"
            ):
                triples += 1
                i += 3
                continue
            errors.append(dict(ordinal=seq[i][0], orig="regex_triple", reb=f"malformed:{tag}"))
        out.append(seq[i])
        i += 1
    return out, triples, errors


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
    allow_polling_regex: bool = False,
) -> dict:
    """Compare main-thread business containers, strictly separating gdext, dev diagnostics, and resubscribe."""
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

    mo_non_rx, orig_rx_triples, o_errs = strip_validated_regex_triples(mo)
    mr_non_rx, reb_rx_triples, r_errs = strip_validated_regex_triples(mr)
    diffs.extend(o_errs)
    diffs.extend(r_errs)
    mo_cmp, mr_cmp = (mo_non_rx, mr_non_rx) if allow_polling_regex else (mo, mr)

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

    return dict(
        orig_biz=len(mo),
        reb_biz=len(mr),
        orig_non_regex_biz=len(mo_non_rx),
        reb_non_regex_biz=len(mr_non_rx),
        orig_regex_triples=orig_rx_triples,
        reb_regex_triples=reb_rx_triples,
        gdext_orig=gdext_orig,
        gdext_reb=gdext_reb,
        dev_diag_count=len(dev_diag),
        resub_perm_blocks=resub_perm_blocks,
        diffs=diffs,
    )


def run_traced(
    target: str,
    scenario_cfg: dict,
    client_dir: Path,
    stage: Path,
    *,
    pin_hash: str = SEED_A,
    pin_chacha: str = CHACHA_PIN,
    bot_test: tuple[int, list[str]] | None = None,
    seed_campaign_save: str | None = None,
    seed_replay: Path | None = None,
    timeout_s: float = 150.0,
) -> dict:
    ensure_loopback_only()
    orig_sites, orig_fdes = extract_orig_k0_sites(ORIG_SO)
    rebuilt_rs_addrs: list[int] = []
    rebuilt_syms: list[tuple[int, int, str]] = []
    rebuilt_ctor_hooks: list[dict] = []
    release_fn_names: dict[int, str] = {}
    release_site_ranks: dict[int, int] = {}

    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        work_dir = Path(tmp)
        if target == "original":
            argv_prefix, _meta, hook_cfg = stage_target(target, client_dir, stage, True, False)
            hooks = hook_cfg["hooks"]
            cfg = dict(
                target="original",
                lib_name=hook_cfg["lib_name"],
                server_entry=hooks["server_thread"],
                sub_entries=[dict(addr=hooks["event_sub_enter"], name="orig_sub")],
                resub_entry=ORIG_RESUB_FN,
                backend_sub_entry=hooks["backend_sub_enter"],
                orig_k0_sites=orig_sites,
                orig_shared_callers=sorted(ORIG_SHARED_CALLER_FNS),
                pin_hash=pin_hash,
                pin_chacha=pin_chacha,
            )
        else:
            so_path = client_dir / "libgw2_rebuild.so"
            rebuilt_rs_addrs, rebuilt_syms, rebuilt_ctor_hooks, resub_addr = resolve_rebuilt_rs_sites(so_path)
            is_release = not rebuilt_rs_addrs
            argv_prefix, _meta, hook_cfg = stage_target(target, client_dir, stage, True, is_release)
            if is_release:
                hooks = resolve_rebuilt_release_hooks(so_path)
                rebuilt_k0_sites, release_fn_names = extract_rebuilt_release_k0_sites(so_path)
                rebuilt_shared_callers = sorted({
                    s["fn"] for s in rebuilt_k0_sites
                    if "new_cyclic" in release_fn_names.get(s["fn"], "")
                })
                by_fn_sites: dict[int, list[int]] = {}
                for s in rebuilt_k0_sites:
                    by_fn_sites.setdefault(s["fn"], []).append(s["addr"])
                for fn_addr, addrs in by_fn_sites.items():
                    for r_idx, a in enumerate(sorted(addrs)):
                        release_site_ranks[a] = r_idx
            else:
                hooks = hook_cfg["hooks"]
                rebuilt_k0_sites = []
                rebuilt_shared_callers = []
            cfg = dict(
                target="rebuilt",
                lib_name=hook_cfg["lib_name"],
                server_entry=hooks["server_thread"],
                sub_entries=[dict(addr=hooks["event_sub_enter"], name="reb_sub")],
                resub_entry=resub_addr,
                backend_sub_entries=resolve_rebuilt_backend_subs(so_path),
                rebuilt_rs_addrs=rebuilt_rs_addrs,
                rebuilt_k0_sites=rebuilt_k0_sites,
                rebuilt_shared_callers=rebuilt_shared_callers,
                rebuilt_ctor_hooks=[] if is_release else rebuilt_ctor_hooks,
                pin_hash=pin_hash,
                pin_chacha=pin_chacha,
            )
        if bot_test:
            cfg["bot_test"] = dict(entry=bot_test[0], inputs=bot_test[1])

        script_path = work_dir / "driver.gd"
        script_path.write_text(CUSTOM_DRIVER, encoding="utf-8")
        home_dir = work_dir / "home"
        env = make_isolated_env(home_dir, target, scenario_cfg, seed_campaign_save, seed_replay)
        argv = [
            *argv_prefix,
            "--headless",
            "--max-fps", "60",
            "--quit-after", str(int(60 * timeout_s)),
            "--script", str(script_path),
            "--",
            "--broker-address=127.0.0.1:9",
            "--crash-report-address=127.0.0.1:9",
        ]

        dev = frida.get_local_device()
        done_evt = threading.Event()
        detached_evt = threading.Event()
        pushed_trace: list[dict | None] = [None]
        pushed_done = [False]
        script_errors: list[str] = []
        stdout_chunks: list[str] = []
        pid_box: list[int | None] = [None]

        def on_output(pid, fd, data):
            if pid_box[0] == pid:
                stdout_chunks.append(data.decode("utf-8", "replace"))

        dev.on("output", on_output)
        session = None
        try:
            pid = dev.spawn(argv, env=env, cwd=str(work_dir), stdio="pipe")
            pid_box[0] = pid
            session = dev.attach(pid)
            session.on("detached", lambda *_: detached_evt.set())
            script = session.create_script(build_agent_js(cfg), runtime="v8")

            def on_msg(message, _data):
                if message.get("type") == "error":
                    script_errors.append(message.get("stack") or message.get("description") or str(message))
                elif message.get("type") == "send":
                    p = message.get("payload")
                    if isinstance(p, dict) and p.get("kind") == "final_trace":
                        pushed_trace[0] = p.get("trace")
                        pushed_done[0] = bool(p.get("done"))
                        done_evt.set()

            script.on("message", on_msg)
            script.load()
            dev.resume(pid)
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline and not detached_evt.is_set() and not done_evt.is_set():
                time.sleep(0.02)
            if done_evt.is_set():
                trace = pushed_trace[0]
                detached_evt.wait(timeout=3.0)
            else:
                trace = pushed_trace[0] or (script.exports_sync.flush() if not detached_evt.is_set() else None)
        finally:
            if pid_box[0] is not None and not detached_evt.is_set():
                try:
                    dev.kill(pid_box[0])
                except Exception:
                    pass
                detached_evt.wait(timeout=2.0)
            if session is not None:
                try:
                    session.detach()
                except Exception:
                    pass
            try:
                dev.off("output", on_output)
            except Exception:
                pass

    require(
        pushed_done[0] and not script_errors and trace is not None,
        f"{target} run failed: done={pushed_done[0]} errs={script_errors} stdout={''.join(stdout_chunks)[-400:]}",
    )
    return annotate_and_verify(
        target, trace, orig_fdes, rebuilt_syms, release_fn_names, release_site_ranks
    )


def scenarios_list(*, include_tier3: bool = False) -> list[tuple]:
    base = [
        ("p1_mid", MID, SEED_A, CHACHA_PIN, None, None, None, True),
        ("p2_team_swap", dict(scenario="p2_team_swap"), SEED_A, CHACHA_PIN, None, None, None, True),
        ("p3_paired_turn", PAIRED_CFG, SEED_A, CHACHA_PIN, bot_inputs(1)[:4], None, None, True),
        ("p3_diffeq_fire", dict(scenario="p3_diffeq_fire", turn_mode="sim", soldiers=2, bot_tier=0), SEED_A, CHACHA_PIN, bot_inputs(1)[:4], None, None, True),
        ("p4_same_room_skip", dict(scenario="same_room_skip", matches=3, turn_mode="sim", soldiers=2, bot_tier=0), SEED_A, CHACHA_PIN, None, None, None, True),
        ("p4_campaign_switch", dict(scenario="p4_campaign_switch", turn_mode="seq", soldiers=2, bot_tier=3), SEED_A, CHACHA_PIN, None, "level_20", None, True),
        ("p5_client_screens", dict(scenario="p5_client_screens"), SEED_A, CHACHA_PIN, None, None, FROZEN_REPLAY, True),
    ]
    if include_tier3:
        base.extend([
            ("p3_bot_case1", BOT_CFG, SEED_B, CHACHA_PIN, bot_inputs(1), None, None, False),
            ("p3_bot4_rematch", dict(MID, scenario="p3_bot4_same_room_rematch", play_wait_frames=972), SEED_B, CHACHA_PIN, bot_inputs(4), None, None, False),
        ])
    return base


def summarize_pair(name: str, orig: dict, reb: dict, *, strict_main: bool, check_main_count: bool) -> dict:
    require(not orig["conservation_gaps"], f"{name}: original conservation gaps: {orig['conservation_gaps'][:3]}")
    require(not reb["conservation_gaps"], f"{name}: rebuilt conservation gaps: {reb['conservation_gaps'][:3]}")

    servers = {}
    s_roles = sorted(r for r in set(orig["ledgers"]) | set(reb["ledgers"]) if r.startswith("server#"))
    for role in s_roles:
        require(role in orig["ledgers"] and role in reb["ledgers"], f"{name}: missing {role}")
        cmp = compare_thread_ledgers(orig["ledgers"][role]["events"], reb["ledgers"][role]["events"])
        require(not cmp["diffs"], f"{name} {role} diffs: {cmp['diffs'][:5]}")
        servers[role] = dict(count=cmp["orig"], sha=cmp["sha_orig"])

    searches = {}
    q_roles = sorted(r for r in set(orig["ledgers"]) | set(reb["ledgers"]) if r.startswith("search#"))
    for role in q_roles:
        require(role in orig["ledgers"] and role in reb["ledgers"], f"{name}: missing {role}")
        cmp = compare_thread_ledgers(orig["ledgers"][role]["events"], reb["ledgers"][role]["events"])
        require(not cmp["diffs"], f"{name} {role} diffs: {cmp['diffs'][:5]}")
        searches[role] = dict(count=cmp["orig"], sha=cmp["sha_orig"])

    main_cmp = compare_main_ledger(
        orig["ledgers"]["main"]["events"],
        reb["ledgers"]["main"]["events"],
        strict_main=strict_main,
        allow_polling_regex=not check_main_count,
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
        polling_regex_allowed=not check_main_count,
        gdext_orig=main_cmp["gdext_orig"],
        gdext_reb=main_cmp["gdext_reb"],
        dev_diag_count=main_cmp["dev_diag_count"],
        resub_perm_blocks=main_cmp["resub_perm_blocks"],
        main_diffs=len(main_cmp["diffs"]),
    )


def static_check() -> None:
    sites, all_fdes = extract_orig_k0_sites(ORIG_SO)
    fde_starts = {a for a, _ in all_fdes}
    bad_fn_names = {f"0x{a:x}": nm for a, nm in ORIG_FN_NAMES.items() if a not in fde_starts}
    require(not bad_fn_names, f"ORIG_FN_NAMES entries not in .eh_frame FDE starts: {bad_fn_names}")
    fdes = sorted({s["fn"] for s in sites})
    gw_fdes = [f for f in fdes if f <= 0x524518]
    third_party = [f for f in fdes if f > 0x524518]
    missing_fn_names = [f"0x{f:x}" for f in gw_fdes if f not in ORIG_FN_NAMES]
    require(not missing_fn_names, f"graphwarrust FDEs missing from ORIG_FN_NAMES: {missing_fn_names}")
    require(len(fdes) == 54 and len(sites) == 75, f"Unexpected FDE/site counts: {len(fdes)}/{len(sites)}")
    require(len(gw_fdes) == 34 and len(third_party) == 20, f"Unexpected split: {len(gw_fdes)}/{len(third_party)}")

    # Verify ledger TSV structure and two-way site completeness (all 52 graphwarrust sites / 34 FDEs).
    site_set = {f"0x{s['addr']:x}" for s in sites}
    gw_site_set = {f"0x{s['addr']:x}" for s in sites if s["fn"] <= 0x524518}
    rows = [l.split("\t") for l in LEDGER.read_text().splitlines() if l and not l.startswith("#")]
    require(rows[0] == [
        "scope", "ordinal", "orig_site", "orig_delta", "canonical_tag",
        "event_name", "phase_or_trigger", "container_kind", "multi_map_field_order", "evidence",
    ], "Unexpected ledger header")
    by_scope: dict[str, list[list[str]]] = {}
    ledger_sites: set[str] = set()
    for r in rows[1:]:
        require(len(r) == 10, f"Bad ledger row width: {r}")
        require(r[2] in site_set, f"Ledger site {r[2]} not in extracted Linux 2.0.60 sites")
        ledger_sites.add(r[2])
        by_scope.setdefault(r[0], []).append(r)
    missing_gw = sorted(gw_site_set - ledger_sites)
    require(not missing_gw, f"Ledger missing graphwarrust sites: {missing_gw}")
    require(len(by_scope.get("server_p1", [])) == 137, "Expected 137 server_p1 rows")
    require(len(by_scope.get("main_startup", [])) == 29, "Expected 29 main_startup rows")
    require(len(by_scope.get("client_room_open", [])) == 3, "Expected 3 client_room_open rows")
    require(len(by_scope.get("runtime_dynamic", [])) == 8, "Expected 8 runtime_dynamic rows")
    require(by_scope["server_p1"][0][4] == "EventHandler::new", "Server ordinal 0 must be EventHandler::new")
    require(by_scope["server_p1"][1][4] == "ModuleContainer::new", "Server ordinal 1 must be ModuleContainer::new")
    require(by_scope["client_room_open"][0][4] == "EventHandler::new", "Client ordinal 0 must be EventHandler::new")
    require(by_scope["client_room_open"][1][4] == "ModuleContainer::new", "Client ordinal 1 must be ModuleContainer::new")
    print(f"static check ok: 54 FDEs (34/34 graphwarrust covered + 20 third-party), 75 k0 sites, ledger={len(rows)-1} rows")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--client", type=Path, default=DEFAULT_CLIENT)
    ap.add_argument("--only", help="Comma-separated scenario names")
    ap.add_argument("--include-tier3", action="store_true", help="Also run tier-3 31k-map bot searches")
    ap.add_argument("--strict-main", action="store_true", help="Require 0 dev diagnostic maps on main (player-build)")
    ap.add_argument("--static-check", action="store_true", help="Verify Linux 2.0.60 static sites and TSV ledger only")
    ap.add_argument("--write", action="store_true", help="Write truth summary to re/fixtures/hashmap_order_truth.jsonl")
    ap.add_argument("--check", action="store_true", help="Compare live runs against re/fixtures/hashmap_order_truth.jsonl")
    args = ap.parse_args()

    if args.static_check:
        static_check()
        return

    static_check()
    selected = set(args.only.split(",")) if args.only else None
    results = []
    with pair(args.client, snapshot_client=True) as (stage, _, client):
        reb_dir = client[-1]
        reb_worker = worker_entry(reb_dir / "libgw2_rebuild.so")
        for name, cfg, seed, chacha, b_inputs, camp_save, replay_path, check_main_count in scenarios_list(include_tier3=args.include_tier3):
            if selected and name not in selected:
                continue
            orig_bot = (0x438780, b_inputs) if b_inputs else None
            reb_bot = (reb_worker, b_inputs) if b_inputs else None
            orig = run_traced(
                "original", cfg, reb_dir, stage, pin_hash=seed, pin_chacha=chacha,
                bot_test=orig_bot, seed_campaign_save=camp_save, seed_replay=replay_path,
            )
            reb = run_traced(
                "rebuilt", cfg, reb_dir, stage, pin_hash=seed, pin_chacha=chacha,
                bot_test=reb_bot, seed_campaign_save=camp_save, seed_replay=replay_path,
            )
            row = summarize_pair(name, orig, reb, strict_main=args.strict_main, check_main_count=check_main_count)
            results.append(row)
            s_str = ", ".join(f"{k}={v['count']}" for k, v in row["servers"].items())
            q_str = ", ".join(f"{k}={v['count']}" for k, v in row["searches"].items())
            print(
                f"{name:20s} servers=[{s_str}] searches=[{q_str}] "
                f"main_biz={row['main_orig_biz']}/{row['main_reb_biz']} "
                f"non_rx={row['main_non_regex_biz']} "
                f"gdext={row['gdext_orig']}/{row['gdext_reb']} dev_diag={row['dev_diag_count']}"
            )

    if args.write:
        require(not selected, "Refusing --write with --only partial selection")
        OUT.write_text("\n".join(json.dumps(r, sort_keys=True) for r in results) + "\n")
        print(f"wrote {len(results)} scenarios to {OUT}")

    if args.check:
        expected = {r["scenario"]: r for r in (json.loads(l) for l in OUT.read_text().splitlines() if l.strip())}
        for r in results:
            exp = expected.get(r["scenario"])
            require(exp is not None, f"Missing fixture row for {r['scenario']}")
            require(r["servers"] == exp["servers"], f"{r['scenario']} servers mismatch: {r['servers']} != {exp['servers']}")
            require(r["searches"] == exp["searches"], f"{r['scenario']} searches mismatch: {r['searches']} != {exp['searches']}")
            require(r["main_diffs"] == 0, f"{r['scenario']} main_diffs={r['main_diffs']}")
            require(r["main_non_regex_biz"] == exp["main_non_regex_biz"],
                    f"{r['scenario']} non-regex main biz mismatch: {r['main_non_regex_biz']} != {exp['main_non_regex_biz']}")
            if not r["polling_regex_allowed"]:
                require(r["main_orig_biz"] == exp["main_orig_biz"] and r["main_reb_biz"] == exp["main_reb_biz"],
                        f"{r['scenario']} main biz mismatch: {r} != {exp}")
            require(r["gdext_orig"] == exp["gdext_orig"], f"{r['scenario']} orig gdext count changed")
            if args.strict_main:
                require(r["gdext_reb"] in (27, 28) and r["dev_diag_count"] == 0,
                        f"{r['scenario']} strict_main mismatch: gdext_reb={r['gdext_reb']} dev_diag={r['dev_diag_count']}")
        print(f"{len(results)} scenarios matched {OUT.name} with 0 conservation gaps and 0 server/search/business diffs")


if __name__ == "__main__":
    main()
