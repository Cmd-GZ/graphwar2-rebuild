#!/usr/bin/env python3
"""G03 (P0) Struct Layout, Field-Offset, Drop-Order & Same-Size Substitute-Type Audit.

Audits all 45 core tracked runtime structs (12 GDExtension classes + 10 non-GDExt
root controllers + 1 backend + 22 client managers) plus 8 key payload/data structs
(53 total) against original 2.0.60 Linux/Android/Windows/macOS binaries and an
optional compiled Linux 1.96 v0 `player-build` shared object.

Distinguishes for every struct:
1. Total-size evidence (plus zero `player-build` parasitic field gates).
2. Instruction-level field-offset read/write evidence (`verified_full` /
   `verified_partial` / `size_only`).
3. Creation/drop-order evidence (`verified_match` / `trivial_no_drop` /
   `verified_mismatch`).
4. Cross-platform evidence (Linux x86_64, Android arm64, Windows x86_64,
   macOS x86_64, macOS arm64).

Also runs live `rustc` same-size substitute-type discrimination experiments across
8 concrete type pairs (including identical-size, identical-offset drop-order
discrimination for `GraphwarLogger` and niche/alignment discrimination).

Strictly `python -O -B`-safe (zero bare `assert` statements) and zero scratch-dir
paths in committed code.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

TOOLS_DIR = Path(__file__).resolve().parent
RE_DIR = TOOLS_DIR.parent
REPO_ROOT = RE_DIR.parent


class AuditError(ValueError):
    """Raised on any G03 verification failure (active under python -O)."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AuditError(message)


def resolve_reference_dir(repo_root: Path = REPO_ROOT, override: Path | None = None) -> Path:
    if override is not None:
        return override.resolve()
    for env_key in ("GW2_REFERENCE_DIR", "GW2_REFERENCE"):
        val = os.environ.get(env_key)
        if val and Path(val).is_dir():
            return Path(val).resolve()
    local = repo_root / ".reference"
    if local.is_dir():
        return local.resolve()
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        common = Path(proc.stdout.strip())
        if not common.is_absolute():
            common = (repo_root / common).resolve()
        cand = common.parent / ".reference"
        if cand.is_dir():
            return cand.resolve()
    return local


def resolve_rustc_bins(ref_dir: Path) -> list[tuple[str, Path]]:
    bins: list[tuple[str, Path]] = []
    c96 = ref_dir / "rust-1.96-comparison/rustup/toolchains/1.96.0-x86_64-unknown-linux-gnu/bin/rustc"
    c99 = ref_dir / "rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin/rustc"
    if c96.is_file():
        bins.append(("rustc-1.96.0", c96))
    if c99.is_file():
        bins.append(("rustc-stable", c99))
    return bins


# ---------------------------------------------------------------------------
# Struct Registry: 45 Core Runtime Structs + 8 Key Payload/Data Structs = 53
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class StructRecord:
    group: str  # gdext_class | root_controller | backend | client_manager | payload_data
    name: str
    src_path: str
    orig_size_linux: int
    orig_size_note: str
    field_offset_tier: str  # verified_full | verified_partial | size_only
    offset_evidence: str
    drop_order_tier: str  # verified_match | trivial_no_drop | verified_mismatch
    drop_evidence: str
    platforms: tuple[str, ...]
    evidence_grade: str  # 逐位 | 观测 | 推断


STRUCT_REGISTRY: tuple[StructRecord, ...] = (
    # --- 12 GDExtension classes ---
    StructRecord(
        "gdext_class", "GraphwarRootNode", "src/graphwar_root_node.rs", 0x1708,
        "5896 B with video-codecs (520 B no-video); GdCell 0x1738",
        "verified_full", "Linux 0x3a22f0/0x3ba4c0, self_audit layout_archive 14 key offsets + §153/§156",
        "verified_match", "Linux 0x3ba4c0 & Mac x64 0x40da0 vs player drop_in_place (16/16 Rc/field drop sites aligned)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "gdext_class", "GraphwarSetupControl", "src/graphwar_setup_control.rs", 0x200,
        "512 B; GdCell 0x230",
        "verified_full", "Mac x64 init 0x152c70 & player init: all 26 fields verified (+0x00..+0x1f8) closing prior size-only gap",
        "verified_match", "Mac x64 0x413f0 vs player drop_in_place: base(+0x158)->scenes(+0x1d0,+0x1e0)->maps(+0x170,+0x1a0)->chat(+0x140)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "gdext_class", "GraphwarPlane", "src/graphwar_plane.rs", 0x110,
        "272 B; GdCell 0x140",
        "verified_full", "const offset_of! checks all 7 fields (+0x00,+0x50,+0x68,+0x80,+0xc8,+0xe0,+0xf8) vs Linux 0x4b7380/0x412510 & Mac 0x151b90",
        "verified_match", "FIXED IN WAVE 3: removed #[repr(C)], declared base->function_drawer->axis/entity/effect->obstacle_drawer->partial_updates -> 5/5 orig platforms (Linux 0x3b9dc0, Mac x64 0x40920, Mac arm64 0xe2c8c, Android 0x394f60, Win 0x1800e48b0) & player drop_in_place match",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "gdext_class", "EntityDrawer", "src/entity_drawer.rs", 0x110,
        "272 B; GdCell 0x140",
        "verified_full", "const offset_of! & entity_drawer_init_oracle + entity_layout_scope (§1021-§1024)",
        "verified_match", "Mac x64 0x404d0 vs player 0x471d00 identical drop offset sequence",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "gdext_class", "EffectDrawer", "src/effect_drawer.rs", 0x70,
        "112 B; GdCell 0xa0",
        "verified_full", "const offset_of! all 5 fields (+0x00,+0x18,+0x30,+0x60,+0x68) & owner_drop_oracle (§239)",
        "verified_match", "Linux 0x3b9900 & Mac x64 0x40300 vs player drop_in_place (base->groups->pending->obstacles->clock)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "gdext_class", "AxisDrawer", "src/axis_drawer.rs", 0x20,
        "32 B; GdCell 0x50",
        "verified_full", "axis_drawer_oracle 4-platform draw reads axis_mode u8 @ +0x18; Base<Control> @ +0x00",
        "verified_match", "Mac x64 0x402e0 & player ICF drop_in_place drop only Base<Control> @ +0x00 (shared with PlayerShowcase & GraphwarAdSwitch)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "gdext_class", "GraphwarButton", "src/graphwar_button.rs", 0x98,
        "152 B; GdCell 0xc8",
        "verified_full", "const offset_of! all 8 fields + r03_button_order_audit 40,320 permutations (§1028)",
        "verified_match", "Linux 0x3ba1a0 & Mac x64 0x40a90 vs player drop_in_place (base+0x70->subs+0x38->strings+0x88,+0x90)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "gdext_class", "GraphwarFunctionInput", "src/graphwar_function_input.rs", 0x80,
        "128 B; GdCell 0xb0",
        "verified_full", "const offset_of! all 8 fields + function_input_oracle",
        "verified_match", "Mac x64 0x416c0 vs player 0x472bd0 identical drop sequence [0x40,0x58,0x60,0x68,0x70,0x8,0x10]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "gdext_class", "GraphwarAdSwitch", "src/graphwar_ad_switch.rs", 0x20,
        "32 B; GdCell 0x50",
        "verified_full", "const offset_of! base(+0x00), owned(+0x18) + ad_switch_oracle 5-platform execution",
        "verified_match", "Mac x64 0x402e0 & player ICF drop_in_place drop only Base<Control> @ +0x00",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "gdext_class", "GraphwarLanVBox", "src/graphwar_lan_vbox.rs", 0x70,
        "112 B; GdCell 0xa0",
        "verified_full", "const offset_of! all 5 fields (+0x00,+0x10,+0x20,+0x38,+0x68) + lan_drop_platforms",
        "verified_match", "Mac x64 0x40cc0 vs player 0x4722a0: base(+0x20)->rows(+0x38)->sender(+0x00)->receiver(+0x10)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "gdext_class", "GraphwarLongPressAnimation", "src/graphwar_long_press_animation.rs", 0x28,
        "40 B; GdCell 0x58",
        "verified_full", "const offset_of! base(+0x00), started: Option<Instant>(+0x18) + long_press_oracle Linux 0x4d8100",
        "verified_match", "Mac x64 0x417c0 & player drop_in_place drop only Base<Control> @ +0x00 (Instant is Copy)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "gdext_class", "PlayerShowcase", "src/player_showcase.rs", 0x20,
        "32 B; GdCell 0x50",
        "verified_full", "const offset_of! base(+0x00), last_counter: u32(+0x18) + arm64 0x440e4c + showcase_lifetime",
        "verified_match", "Mac x64 0x402e0 & player ICF drop_in_place drop only Base<Control> @ +0x00",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    # --- 10 non-GDExtension root controllers ---
    StructRecord(
        "root_controller", "GraphwarPlayScreenControl", "src/graphwar_play_screen_control.rs", 0x90,
        "144 B; RcBox 0xa8",
        "verified_full", "field_layout() all 15 fields (+0x00..+0x8c) vs Linux 0x52235b..0x5223f7",
        "verified_match", "Mac x64 0x85020 vs player drop_slow identical [0x20, 0x08, 0x28] + play_screen_drop",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "root_controller", "GraphwarCampaignControl", "src/graphwar_campaign_control.rs", 0x10,
        "16 B; RcBox 0x28",
        "verified_full", "single field root_node: Gd<Node> @ +0x00 (Linux 0x3a3e51 / arm64 0x39b300)",
        "verified_match", "Mac x64 0x84d30 vs player drop_slow identical [0x08] (non-RefCounted Node, RcBox weak drop only)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "root_controller", "GraphwarLobbyControl", "src/graphwar_lobby_control.rs", 0x60,
        "96 B; RcBox 0x78",
        "verified_full", "field_layout() all 5 fields (+0x00,+0x08,+0x18,+0x30,+0x48) + lobby_control_oracle",
        "verified_match", "Mac x64 0x84320 vs player drop_slow identical [0x18, 0x08]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "root_controller", "GraphwarPlayerScreenControl", "src/graphwar_player_screen_control.rs", 0x20,
        "32 B; RcBox 0x38",
        "verified_full", "field_layout() all 3 fields (+0x00 config, +0x08 weak_self, +0x10 node) vs Linux 0x4f87a3 (§1004)",
        "verified_match", "Mac x64 0x85140 vs player drop_slow identical [0x18, 0x20, 0x08] + §1004 85/97 B parity",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "root_controller", "GraphwarReplayScreenControl", "src/graphwar_replay_control.rs", 0xa0,
        "160 B; RcBox 0xb8",
        "verified_full", "field_layout() all 7 fields (+0x00..+0x90) + replay_screen_drop",
        "verified_match", "Mac x64 0x84580 vs player drop_slow identical [0x60->0x38/0x30/0x28->0x70/0x80/0x68->0x58/0x50/0x40/0x48]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "root_controller", "GraphwarAudioControl", "src/graphwar_audio_control.rs", 0xd8,
        "216 B; RcBox 0xf0",
        "verified_full", "const offset_of! + field_layout() all 10 fields (+0x00..+0xd1) + audio_drop_sites (§998)",
        "verified_match", "Mac x64 0x794e0 vs player 0x4c9310 + audio_drop_sites verified",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "root_controller", "GraphwarTextureLoader", "src/graphwar_texture_loader.rs", 0x2a0,
        "672 B; RcBox 0x2b8",
        "verified_full", "offset_of! all 18 fields (12 maps +0x000..+0x210, 6 icons +0x240..+0x290) + owner_drop_oracle (§239)",
        "verified_match", "Linux 0x3b8300 & Mac x64 0x117da0 vs player drop_in_place (11 maps -> 6 icons -> chat map)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "root_controller", "ButtonManager", "src/button_manager.rs", 0x28,
        "40 B; RcBox 0x40",
        "verified_full", "field_layout() buttons(+0x00, 24B), send(+0x18, 16B) + button_channel_oracle",
        "verified_match", "Mac x64 0x3f670 vs player drop_in_place: buttons(+0x18)->send(+0x30)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "root_controller", "FunctionButtonManager", "src/function_button_manager.rs", 0x40,
        "64 B; RcBox 0x58",
        "verified_full", "field_layout() buttons(+0x00), backend(+0x18), input(+0x28) + function_button_oracle",
        "verified_match", "Mac x64 0x5e130 vs player drop_in_place: buttons(+0x18)->backend(+0x30)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "root_controller", "GraphwarLogger", "src/graphwar_logger.rs", 0xa0,
        "160 B; RcBox 0xb8",
        "verified_full", "field_layout() lines(+0x00, 24B), server(+0x18, 136B) on rustc 1.96 & 1.99",
        "verified_match", "FIXED IN WAVE 2: removed #[repr(C)], declared server before lines -> matches 5/5 orig platforms (server +0x30 BEFORE lines +0x18)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    # --- 1 Backend ---
    StructRecord(
        "backend", "GraphwarBackend", "src/graphwar_backend.rs", 0x260,
        "608 B Linux/Android/Mac (616 B Windows); RcBox 0x278",
        "verified_full", "offset_of! all 9 fields (+0x00..+0x228) in manager_layout_truth.rs (§154/§156)",
        "verified_match", "Mac x64 0x117a00 vs player 0x3bc420 + backend_drop_oracle + v3_gap_b6_backend_drop (14/14 drop offsets identical)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    # --- 22 Client Managers (in GraphwarGameClient::new registration order) ---
    StructRecord(
        "client_manager", "GraphwarTickHandler", "src/graphwar_tick_handler.rs", 72,
        "72 B; RefCell 80 B",
        "verified_full", "manager_constructor_truth [48,56,None] + clock_layout.py (elapsed/frozen_nanos/tick)",
        "verified_match", "Mac x64 0x76290 vs player 0x4c6730 identical [0x38, 0x40]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarClientConnectionHandler", "src/graphwar_client_connection_handler.rs", 112,
        "112 B; RefCell 120 B",
        "verified_full", "manager_constructor_truth [40,56,64] + connection_drop_order + client_connection_oracle",
        "verified_match", "Mac x64 0x775d0 vs player 0x4c7ae0 identical [0x30, 0x08, 0x38, 0x40, 0x48, 0x50]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarLocalPlayerManager", "src/graphwar_local_player_manager.rs", 64,
        "64 B; RefCell 72 B",
        "verified_full", "const offset_of! + manager_constructor_truth [32,40,48] + local_player_oracle",
        "verified_match", "Mac x64 0x77290 vs player 0x4c77a0 identical [0x28, 0x08, 0x30, 0x38, 0x10, 0x40]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarPlayerManager", "src/graphwar_player_manager.rs", 72,
        "72 B; RefCell 80 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,16] + participant_drop",
        "verified_match", "Mac x64 0x76100 vs player 0x4c6590 identical [0x08, 0x10, 0x18, 0x28, 0x20]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarSoldierManager", "src/graphwar_soldier_manager.rs", 72,
        "72 B; RefCell 80 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,16] + soldier_table_layout + participant_drop",
        "verified_match", "Mac x64 0x76100 vs player 0x4c6590 identical [0x08, 0x10, 0x18, 0x28, 0x20]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarPlanePosManager", "src/graphwar_plane_pos_manager.rs", 24,
        "24 B; RefCell 32 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,None] + +16 Arc<Mutex<Data>> + life_position_drop",
        "verified_match", "Mac x64 0x76f30 vs player 0x4c7410 identical [0x08, 0x10, 0x18]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarGameStateManager", "src/graphwar_game_state_manager.rs", 296,
        "296 B; RefCell 304 B",
        "verified_full", "const offset_of! all fields + manager_constructor_truth [208,216,224] + state_drop_platforms (§798)",
        "verified_match", "Mac x64 0x76fc0 vs player 0x4c74b0 identical [0xd8,0x08,0x10,0xe0,0xe8,0x20,0x28,0x40,0x48,0x38]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarFunctionManager", "src/graphwar_function_manager.rs", 32,
        "32 B; RefCell 40 B",
        "verified_full", "manager_constructor_truth [0,8,16] + +24 Arc<Mutex<Data>> + function_manager_oracle",
        "verified_match", "Mac x64 0x76960 vs player 0x4c6e10 identical [0x08, 0x10, 0x18, 0x20]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarTargetManager", "src/graphwar_target_manager.rs", 72,
        "72 B; RefCell 80 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,16] + participant_drop",
        "verified_match", "Mac x64 0x767a0 vs player 0x4c6c40 identical [0x08, 0x10, 0x18, 0x28, 0x20]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarTeamManager", "src/graphwar_team_manager.rs", 32,
        "32 B; RefCell 40 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,16] + +24 Arc<Mutex<Data>> + life_team_oracle",
        "verified_match", "Mac x64 0x761d0 vs player 0x4c6660 identical [0x08, 0x10, 0x18, 0x20]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarLifeManager", "src/graphwar_life_manager.rs", 72,
        "72 B; RefCell 80 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,None] + +16 Arc + +24 pending_deaths + life_position_drop",
        "verified_match", "Mac x64 0x75d50 vs player 0x4c61e0 identical [0x08, 0x10, 0x18, 0x28, 0x38]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarObstacleManager", "src/graphwar_obstacle_manager.rs", 80,
        "80 B; RefCell 88 B",
        "verified_full", "manager_constructor_truth [0,8,16] + +24 Arc + +32 queued map + obstacle_lifetime_oracle",
        "verified_match", "Mac x64 0x76d60 vs player 0x4c7230 identical [0x08, 0x10, 0x18, 0x20, 0x30, 0x40]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarTurnManager", "src/graphwar_turn_manager.rs", 32,
        "32 B; RefCell 40 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,16] + +24 Arc<Mutex<GraphwarTurnData>>",
        "verified_match", "Mac x64 0x762f0 vs player 0x4c6780 identical [0x08, 0x10, 0x18, 0x20]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarEffectManager", "src/graphwar_effect_manager.rs", 72,
        "72 B; RefCell 80 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,16] + +24 HashMap<u32, EffectInfo>",
        "verified_match", "Mac x64 0x766d0 vs player 0x4c6b70 identical [0x08, 0x10, 0x18, 0x28, 0x20]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarModeManager", "src/graphwar_mode_manager.rs", 32,
        "32 B; RefCell 40 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,16] + modes [1,3,0] @ +24..+26",
        "verified_match", "Mac x64 0x75ee0 vs player 0x4c6370 identical [0x08, 0x10, 0x18]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarGraphicsManager", "src/graphwar_graphics_manager.rs", 168,
        "168 B; RefCell 176 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,16] + 3x48B maps (+24,+72,+120)",
        "verified_match", "Mac x64 0x76a20 vs player 0x4c6ee0 identical [0x08,0x10,0x18,0x28,0x38,0x20,0x58,0x68,0x50]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarEntityEffectManager", "src/graphwar_entity_effect_manager.rs", 72,
        "72 B; RefCell 80 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,16] + +24 HashMap<u32, EffectType>",
        "verified_match", "Mac x64 0x77380 vs player 0x4c78a0 identical [0x08, 0x10, 0x18, 0x28, 0x20]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarComputerPlayerManager", "src/graphwar_computer_player_manager.rs", 72,
        "72 B; RefCell 80 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,16] + +24 HashMap<u32, BotConfig> + computer_player_oracle",
        "verified_match", "Mac x64 0x77450 vs player 0x4c7970 identical [0x08, 0x10, 0x18, 0x28, 0x38]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "FunctionHistoryRecorder", "src/function_history_recorder.rs", 48,
        "48 B; RefCell 56 B",
        "verified_full", "manager_constructor_truth [24,32,40] + Vec<FunctionData> @ +0x00 + history_drop.py",
        "verified_match", "Linux 0x47c310 & Mac x64 0x76870 vs player 0x4c6d10 (self->queue->container->entries Vec)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarNameManager", "src/graphwar_name_manager.rs", 72,
        "72 B; RefCell 80 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,16] + +24 HashMap<u32, String>",
        "verified_match", "Mac x64 0x75f70 vs player 0x4c6400 identical [0x08, 0x10, 0x18, 0x28, 0x38]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarColorManager", "src/graphwar_color_manager.rs", 120,
        "120 B; RefCell 128 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,16] + 2x48B maps (+24,+72)",
        "verified_match", "Mac x64 0x763b0 vs player 0x4c6850 identical [0x08, 0x10, 0x18, 0x28, 0x20, 0x58, 0x68]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "client_manager", "GraphwarRankManager", "src/graphwar_rank_manager.rs", 72,
        "72 B; RefCell 80 B",
        "verified_full", "const offset_of! + manager_constructor_truth [0,8,16] + +24 HashMap<u32, u32>",
        "verified_match", "Mac x64 0x76100 vs player 0x4c6590 identical [0x08, 0x10, 0x18, 0x28, 0x20]",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    # --- 8 Key Payload / Data Structs ---
    StructRecord(
        "payload_data", "GraphwarEvent", "src/graphwar_event.rs", 72,
        "72 B (74 variants)",
        "verified_full", "event_layout_oracle + struct_audit.tsv 74/74 E1+E2 wire fields & deque stride 72",
        "verified_match", "event_queue_oracle & Linux deque 72 B element drop verified",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "逐位",
    ),
    StructRecord(
        "payload_data", "EventInfo", "src/graphwar_game_recorder.rs", 80,
        "80 B (GraphwarEvent 72 B + tick u32 + 4 B pad)",
        "verified_full", "struct_audit.tsv + struct_audit4.tsv ⑤: Linux 0x3d50a7 stride 0x50, event+tick write 0x3d59bf..0x3d59e6",
        "verified_match", "recorder_drop.py & Linux 0x3d5260 verified",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "逐位",
    ),
    StructRecord(
        "payload_data", "EffectData", "src/effect_drawer.rs", 56,
        "56 B (Vec 24 + center 16 + 3x u32 12 + 4 pad)",
        "verified_full", "effect_spawn_arm.py & particle_clock.py (§271/§1001) bytes [16..52) verified",
        "verified_match", "owner_drop_oracle.py (§239) drops particles Vec<EffectParticle>",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "逐位",
    ),
    StructRecord(
        "payload_data", "EffectParticle", "src/effect_drawer.rs", 48,
        "48 B (pos 16 + vel 16 + start_tick 4 + duration 4 + phase 1 + 7 pad)",
        "verified_full", "struct_audit4.tsv ⑦ & particle_position.py (§270/§1001) stride 48, bytes [0..41) verified",
        "trivial_no_drop", "Copy POD (no Drop glue; outer Vec deallocates cap*48 align 8)",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "逐位",
    ),
    StructRecord(
        "payload_data", "GraphwarTurnData", "src/graphwar_turn_manager.rs", 96,
        "96 B (RawTable<TurnHolder> + player map + mode + Option<u32> deadline)",
        "verified_full", "c38_turn_bounds_audit.py + rotation_layout.py (§993): 24-permutation compiler proof + 10 Win versions",
        "verified_match", "turn_lifetime_oracle.py & Windows TurnHolder drop glue verified across 10 versions",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "payload_data", "GraphwarFunctionEvolutionator", "src/graphwar_function_evolutionator.rs", 96,
        "96 B (3 Arcs 24 B + ShotCalculator 64 B + limit/mode/through 8 B)",
        "verified_full", "evolutionator_oracle.py + evolution_snapshot_oracle.py (§240) Linux 0x51eb90",
        "verified_match", "owner_drop_oracle.py (§239) & Linux 0x47da3f -> 0x47d6a0 verified",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
    StructRecord(
        "payload_data", "graphwar_shot_calculator::FunctionResult", "src/graphwar_shot_calculator.rs", 32,
        "32 B (points Vec 24 + shooter_id u32 + left bool + 3 pad)",
        "verified_full", "shot_state_oracle.py (§240) 4-platform bytes [0..29) verified",
        "verified_match", "shot_state_oracle.py Android/Mac IntoIter drop & point-vec release verified",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "逐位",
    ),
    StructRecord(
        "payload_data", "graphwar_function_evolutionator::FunctionResult", "src/graphwar_function_evolutionator.rs", 48,
        "48 B (MathFunction 24 + score f64 + dist f64 + hits u32 + esi u32)",
        "verified_full", "struct_audit.tsv & §240: Linux 0x51bccf..0x51bcfc stride 48, +0x00/+0x18/+0x20/+0x28/+0x2c",
        "verified_match", "Linux 0x400a40 population drop glue verified",
        ("linux", "android", "windows", "mac_x86_64", "mac_arm64"), "观测",
    ),
)


# ---------------------------------------------------------------------------
# Sub-audit 1: Registry completeness, zero size-only gaps, zero parasitic cfg
# ---------------------------------------------------------------------------

def _extract_struct_body(src: str, struct_name: str) -> str:
    bare = struct_name.split("::")[-1]
    m = re.search(rf"\b(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum)\s+{re.escape(bare)}\b[^{{;]*\{{", src)
    require(m is not None, f"cannot find declaration of {struct_name}")
    i = m.end()
    depth = 1
    while i < len(src) and depth > 0:
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
        i += 1
    require(depth == 0, f"unclosed declaration body for {struct_name}")
    return src[m.end() : i - 1]


def _strip_rust_comments(src: str) -> str:
    """Replace // and nested /* ... */ comments with spaces while preserving newlines."""
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            nl = src.find("\n", i + 2)
            end = n if nl < 0 else nl
            out.append(" " * (end - i))
            i = end
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if src[j] == "/" and j + 1 < n and src[j + 1] == "*":
                    depth += 1
                    j += 2
                elif src[j] == "*" and j + 1 < n and src[j + 1] == "/":
                    depth -= 1
                    j += 2
                else:
                    j += 1
            out.append("".join("\n" if c == "\n" else " " for c in src[i:j]))
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _find_parasitic_player_fields(struct_name: str, body: str) -> list[str]:
    """Return any single-sided non-PhantomVar player-build gated fields in a struct body."""
    cleaned = _strip_rust_comments(body)
    if "player-build" not in cleaned:
        return []
    lines = cleaned.splitlines()
    pb_fields: set[str] = set()
    not_pb_fields: set[str] = set()
    for idx, ln in enumerate(lines):
        if "player-build" in ln and "cfg(" in ln:
            window = " ".join(lines[idx : idx + 6])
            if "PhantomVar<" in window:
                continue
            fm = re.search(
                r"(?:pub(?:\([^)]*\))?\s+)?([a-zA-Z_][a-zA-Z0-9_]*)\s*:",
                " ".join(lines[idx + 1 : idx + 4]),
            )
            fname = fm.group(1) if fm else f"line_{idx}"
            if 'not(feature = "player-build")' in ln:
                not_pb_fields.add(fname)
            else:
                pb_fields.add(fname)
    return [f"{struct_name}.{fname}" for fname in sorted(pb_fields ^ not_pb_fields)]


def _validate_registry(records: Sequence[StructRecord]) -> Counter[str]:
    counts = Counter(r.group for r in records)
    require(
        counts == Counter({
            "gdext_class": 12,
            "root_controller": 10,
            "backend": 1,
            "client_manager": 22,
            "payload_data": 8,
        }),
        f"unexpected struct group counts: {dict(counts)}",
    )
    require(len(records) == 53, f"expected 53 tracked structs, got {len(records)}")
    require(
        len({r.name for r in records}) == len(records),
        "duplicate struct names in STRUCT_REGISTRY",
    )
    size_only = [r.name for r in records if r.field_offset_tier == "size_only"]
    require(not size_only, f"unresolved size-only structs remain: {size_only}")
    return counts


def audit_registry_and_source_invariants(repo_root: Path) -> dict[str, Any]:
    counts = _validate_registry(STRUCT_REGISTRY)

    parasitic_hits: list[str] = []
    repr_c_structs: list[str] = []
    for rec in STRUCT_REGISTRY:
        path = repo_root / rec.src_path
        require(path.is_file(), f"missing source file {path}")
        src = path.read_text(encoding="utf-8")
        bare = rec.name.split("::")[-1]
        body = _extract_struct_body(src, bare)
        parasitic_hits.extend(_find_parasitic_player_fields(rec.name, body))
        if re.search(rf"#\[repr\(C\)\]\s*(?:#\[[^\]]+\]\s*)*pub\s+struct\s+{re.escape(bare)}\b", src):
            repr_c_structs.append(rec.name)

    require(not parasitic_hits, f"parasitic player-build struct fields found: {parasitic_hits}")

    drop_tiers = Counter(r.drop_order_tier for r in STRUCT_REGISTRY)
    offset_tiers = Counter(r.field_offset_tier for r in STRUCT_REGISTRY)
    grade_counts = Counter(r.evidence_grade for r in STRUCT_REGISTRY)
    drop_mismatches = [r.name for r in STRUCT_REGISTRY if r.drop_order_tier == "verified_mismatch"]
    require(not drop_mismatches, f"open G03 drop-order mismatches remain: {drop_mismatches}")
    require("GraphwarPlane" not in repr_c_structs, "GraphwarPlane must use #[repr(Rust)], not #[repr(C)]")
    plane_src = (repo_root / "src/graphwar_plane.rs").read_text(encoding="utf-8")
    plane_body = _extract_struct_body(plane_src, "GraphwarPlane")
    plane_field_pos = [
        plane_body.find(tok)
        for tok in ("base:", "function_drawer:", "obstacle_drawer:", "partial_updates:")
    ]
    require(
        all(p >= 0 for p in plane_field_pos) and plane_field_pos == sorted(plane_field_pos),
        f"GraphwarPlane field declaration order must be base -> function_drawer -> obstacle_drawer -> partial_updates (pos={plane_field_pos})",
    )
    plane_child_pos = [
        plane_body.find(tok)
        for tok in ("axis_drawer:", "entity_drawer:", "effect_drawer:")
    ]
    require(
        all(p >= 0 for p in plane_child_pos) and plane_child_pos == sorted(plane_child_pos),
        f"GraphwarPlane child drawer declaration order must be axis_drawer -> entity_drawer -> effect_drawer (pos={plane_child_pos})",
    )

    return {
        "total_structs": len(STRUCT_REGISTRY),
        "core_runtime_structs": 45,
        "payload_data_structs": 8,
        "group_counts": dict(counts),
        "offset_tiers": dict(offset_tiers),
        "drop_tiers": dict(drop_tiers),
        "drop_mismatches": drop_mismatches,
        "grade_counts": dict(grade_counts),
        "size_only_count": 0,
        "repr_c_structs": repr_c_structs,
        "parasitic_player_build_fields": parasitic_hits,
    }


# ---------------------------------------------------------------------------
# Sub-audit 2: Direct binary verification on original 2.0.60 + player-build
# ---------------------------------------------------------------------------

def _disasm_slice(path: Path, start: int, stop: int) -> str:
    return subprocess.check_output(
        ["llvm-objdump", "-d", f"--start-address=0x{start:x}", f"--stop-address=0x{stop:x}", str(path)],
        text=True,
    )


def _find_sym_addr(path: Path, substrs: Sequence[str], *, exclude: Sequence[str] = ()) -> int:
    listing = subprocess.check_output(["llvm-nm", "--defined-only", str(path)], text=True)
    matches: list[tuple[int, str]] = []
    for ln in listing.splitlines():
        parts = ln.split()
        if len(parts) < 3 or parts[1] not in ("t", "T"):
            continue
        sym = parts[2]
        if all(s in sym for s in substrs) and not any(e in sym for e in exclude):
            matches.append((int(parts[0], 16), sym))
    require(len(matches) >= 1, f"symbol not found in {path.name} for {substrs}")
    return matches[0][0]


def _verify_logger_drop_order_x64(disasm: str, label: str) -> None:
    """Verify RcInner<RefCell<GraphwarLogger>> drops Server (+0x30) BEFORE Vec<String> (+0x18/+0x28).

    Specifically matches base-register pointer arithmetic/loads on rdi/rcx/rbx/rsi
    and rejects unrelated stack-frame instructions such as `subq $0x30, %rsp`.
    """
    lines = disasm.splitlines()
    server_idx = None
    lines_idx = None
    for idx, ln in enumerate(lines):
        if server_idx is None and re.search(
            r"\b(?:addq\s+\$0x30,\s+%(?:rdi|rcx|rbx|rsi)\b|leaq\s+0x30\(%(?:rbx|rdi|rsi|rcx)\)|0x30\(%(?:rbx|rdi|rsi)\))",
            ln,
        ) is not None:
            server_idx = idx
        if lines_idx is None and re.search(r"0x(?:28|18)\(%(?:rbx|rdi|rsi)\)", ln) is not None:
            lines_idx = idx
    require(
        server_idx is not None and lines_idx is not None and server_idx < lines_idx,
        f"{label}: GraphwarLogger drop order mismatch (server_idx={server_idx}, lines_idx={lines_idx})",
    )


def _verify_logger_drop_order_arm64(disasm: str, label: str) -> None:
    lines = disasm.splitlines()
    server_idx = None
    lines_idx = None
    for idx, ln in enumerate(lines):
        if server_idx is None and re.search(r"\badd\s+x\d+,\s*x\d+,\s*#0x30\b", ln) is not None:
            server_idx = idx
        if lines_idx is None and re.search(r"\[x\d+,\s*#0x28\]", ln) is not None:
            lines_idx = idx
    require(
        server_idx is not None and lines_idx is not None and server_idx < lines_idx,
        f"{label}: ARM64 GraphwarLogger drop order mismatch (server_idx={server_idx}, lines_idx={lines_idx})",
    )


SETUP_DROP_ANCHORS: tuple[tuple[str, str], ...] = (
    ("base", "0x158(%rdi)"),
    ("team1_scene", "0x1d0(%rbx)"),
    ("team2_scene", "0x1e0(%rbx)"),
    ("team1_entries", "0x178(%rbx)"),
    ("team2_entries", "0x1a8(%rbx)"),
    ("chat_messages", "0x150(%rbx)"),
)


def _verify_setup_control_drop_order_x64(disasm: str, label: str) -> None:
    prev_pos = -1
    for fname, tok in SETUP_DROP_ANCHORS:
        pos = disasm.find(tok)
        require(pos > prev_pos, f"{label} GraphwarSetupControl drop order broken at {fname} ({tok})")
        prev_pos = pos


def _verify_plane_drop_order_x64(disasm: str, label: str) -> None:
    """Verify GraphwarPlane drops base(+0x68) -> function_drawer(+0x80/+0x88) -> obstacle_drawer(+0x00) -> partial_updates(+0x50).

    Handles both SysV (rdi/rbx) and Win64 (rcx/rsi) calling conventions and rejects
    the reversed #[repr(C)] order (obstacle_drawer -> partial_updates -> base -> function_drawer).
    """
    lines = disasm.splitlines()
    idx_base = None
    idx_func = None
    idx_obs = None
    idx_part = None
    for idx, ln in enumerate(lines):
        if idx_base is None and re.search(r"0x68\(%(?:rdi|rcx|rbx|rsi)\)", ln) is not None:
            idx_base = idx
        if idx_func is None and re.search(r"0x88\(%(?:rbx|rsi|rdi|rcx)\)", ln) is not None:
            idx_func = idx
        if idx_obs is None and re.search(
            r"(?:\bmovq\s+%rbx,\s*%rdi\b|\bmovq\s+%rsi,\s*%rcx\b|0x8\(%(?:rbx|rsi)\))",
            ln,
        ) is not None:
            idx_obs = idx
        if idx_part is None and re.search(r"0x50\(%(?:rbx|rsi|rdi|rcx)\)", ln) is not None:
            idx_part = idx
    require(
        idx_base is not None
        and idx_func is not None
        and idx_obs is not None
        and idx_part is not None
        and idx_base < idx_func < idx_obs < idx_part,
        f"{label}: GraphwarPlane x64 drop order mismatch "
        f"(base={idx_base}, func={idx_func}, obs={idx_obs}, part={idx_part})",
    )


def _verify_plane_drop_order_arm64(disasm: str, label: str) -> None:
    """Verify ARM64 GraphwarPlane drops base(+0x68) -> function_drawer(+0x88) -> obstacle_drawer(+0x00) -> partial_updates(+0x50)."""
    lines = disasm.splitlines()
    idx_base = None
    idx_func = None
    idx_obs = None
    idx_part = None
    for idx, ln in enumerate(lines):
        if idx_base is None and re.search(r"\[x\d+,\s*#0x68\]", ln) is not None:
            idx_base = idx
        if idx_func is None and re.search(r"\[x\d+,\s*#0x88\]", ln) is not None:
            idx_func = idx
        if idx_obs is None and re.search(
            r"(?:\bmov\s+x0,\s*x19\b|\[x\d+,\s*#0x8\])",
            ln,
        ) is not None:
            idx_obs = idx
        if idx_part is None and re.search(r"\[x\d+,\s*#0x50\]", ln) is not None:
            idx_part = idx
    require(
        idx_base is not None
        and idx_func is not None
        and idx_obs is not None
        and idx_part is not None
        and idx_base < idx_func < idx_obs < idx_part,
        f"{label}: ARM64 GraphwarPlane drop order mismatch "
        f"(base={idx_base}, func={idx_func}, obs={idx_obs}, part={idx_part})",
    )


_verify_plane_orig_drop_order_x64 = _verify_plane_drop_order_x64


def _extract_store_offsets_x64(disasm: str, base_reg: str = "rbx") -> list[int]:
    offs: list[int] = []
    for ln in disasm.splitlines():
        if re.search(rf",\s*\(%{base_reg}\)", ln):
            if 0 not in offs:
                offs.append(0)
        m = re.search(rf",\s*(0x[0-9a-f]+)\(%{base_reg}\)", ln)
        if m:
            v = int(m.group(1), 16)
            if v not in offs:
                offs.append(v)
    return sorted(offs)


def audit_binary_evidence(
    ref_dir: Path,
    *,
    player_so: Path | None = None,
    android_player_so: Path | None = None,
) -> dict[str, Any]:
    linux = ref_dir / "game/libgraphwarrust.so"
    android = ref_dir / "steam/android-2.0.60/libgraphwarrust.so"
    windows = ref_dir / "windows/graphwarrust-2.0.60.dll"
    mac_x64 = ref_dir / "macos/libgraphwarrust-x86_64.dylib"
    mac_arm = ref_dir / "macos/libgraphwarrust-arm64.dylib"
    for p in (linux, android, windows, mac_x64, mac_arm):
        require(p.is_file(), f"missing original 2.0.60 image: {p}")

    # 1. Verify GraphwarLogger drop order (server +0x30 BEFORE lines +0x18) on ALL 5 original platforms
    _verify_logger_drop_order_x64(_disasm_slice(linux, 0x525200, 0x5252A0), "Linux 2.0.60")
    _verify_logger_drop_order_x64(_disasm_slice(mac_x64, 0x117960, 0x1179E5), "Mac x86_64 2.0.60")
    _verify_logger_drop_order_arm64(_disasm_slice(mac_arm, 0x15BBE8, 0x15BC60), "Mac arm64 2.0.60")
    _verify_logger_drop_order_arm64(_disasm_slice(android, 0x3AD6A0, 0x3AD730), "Android arm64 2.0.60")
    _verify_logger_drop_order_x64(_disasm_slice(windows, 0x1801DA0A0, 0x1801DA130), "Windows x64 2.0.60")

    logger_player_verified = False
    if player_so is not None:
        pl_logger = _find_sym_addr(player_so, ["drop_in_place", "RcInner", "GraphwarLogger"])
        _verify_logger_drop_order_x64(_disasm_slice(player_so, pl_logger, pl_logger + 0xB0), "Player 1.96 v0")
        logger_player_verified = True

    # 2. Verify GraphwarSetupControl all 26 field init offsets & drop order (Mac x64 + player)
    expected_setup_offsets = [
        0x00, 0x18, 0x38, 0x58, 0x78, 0x98, 0xB8, 0xD8, 0xF8,
        0x110, 0x128, 0x140, 0x148, 0x150, 0x158, 0x168,
        0x170, 0x180, 0x190, 0x198, 0x1A0, 0x1B0, 0x1C0, 0x1C8,
        0x1D0, 0x1D8, 0x1E0, 0x1E8, 0x1F0, 0x1F8,
    ]
    mac_setup_init = _disasm_slice(mac_x64, 0x152C70, 0x152ED0)
    mac_setup_offs = _extract_store_offsets_x64(mac_setup_init, "rbx")
    for required_off in (0x00, 0x18, 0x38, 0x58, 0x78, 0x98, 0xB8, 0xD8, 0xF8, 0x110, 0x128, 0x140, 0x158, 0x170, 0x1A0, 0x1D0, 0x1E0, 0x1F8):
        require(required_off in mac_setup_offs, f"Mac GraphwarSetupControl::init missing offset 0x{required_off:x}")

    # Verify Mac SetupControl drop order: base(+0x158) -> scene1(+0x1d0) -> scene2(+0x1e0) -> map1(+0x170) -> map2(+0x1a0) -> chat(+0x140)
    mac_setup_drop = _disasm_slice(mac_x64, 0x413F0, 0x41648)
    _verify_setup_control_drop_order_x64(mac_setup_drop, "Mac x64 2.0.60")

    setup_player_verified = False
    setup_player_drop_verified = False
    if player_so is not None:
        pl_setup_init_va = _find_sym_addr(player_so, ["GraphwarSetupControl", "IControl", "4init"], exclude=["closure"])
        pl_setup_offs = _extract_store_offsets_x64(_disasm_slice(player_so, pl_setup_init_va, pl_setup_init_va + 0x220), "rbx")
        for required_off in expected_setup_offsets:
            require(
                required_off in pl_setup_offs,
                f"Player GraphwarSetupControl::init missing offset 0x{required_off:x} (got {[hex(x) for x in pl_setup_offs]})",
            )
        setup_player_verified = True

        pl_setup_drop_va = _find_sym_addr(
            player_so,
            ["drop_in_place", "GraphwarSetupControl"],
            exclude=["InstanceStorage", "Guard", "IControl", "connect_entry_buttons", ".llvm."],
        )
        _verify_setup_control_drop_order_x64(
            _disasm_slice(player_so, pl_setup_drop_va, pl_setup_drop_va + 0x280),
            "Player 1.96 v0",
        )
        setup_player_drop_verified = True

    # 3. Verify AxisDrawer / PlayerShowcase / GraphwarAdSwitch shared Base<Control> drop glue + LongPressAnimation
    nm_mac = subprocess.check_output(["llvm-nm", "--defined-only", str(mac_x64)], text=True)
    shared_mac_addrs = {}
    for cls in ("AxisDrawer", "PlayerShowcase", "GraphwarAdSwitch", "GraphwarLongPressAnimation"):
        hits = [
            int(ln.split()[0], 16)
            for ln in nm_mac.splitlines()
            if "drop_glue" in ln and cls in ln and "InstanceStorage" not in ln and "Guard" not in ln
        ]
        require(len(hits) == 1, f"Mac drop_glue for {cls}: {hits}")
        shared_mac_addrs[cls] = hits[0]
    require(
        shared_mac_addrs["AxisDrawer"] == shared_mac_addrs["PlayerShowcase"] == shared_mac_addrs["GraphwarAdSwitch"] == 0x402E0,
        f"unexpected Mac shared drop_glue: {shared_mac_addrs}",
    )
    require(shared_mac_addrs["GraphwarLongPressAnimation"] == 0x417C0, "unexpected Mac LongPressAnimation drop_glue")

    # 4. Verify GraphwarPlane drop order on ALL 5 original 2.0.60 platforms + compiled player-build
    _verify_plane_drop_order_x64(_disasm_slice(linux, 0x3B9DC0, 0x3B9E85), "Linux 2.0.60")
    _verify_plane_drop_order_x64(_disasm_slice(mac_x64, 0x40920, 0x409E0), "Mac x86_64 2.0.60")
    _verify_plane_drop_order_arm64(_disasm_slice(mac_arm, 0xE2C8C, 0xE2D4C), "Mac arm64 2.0.60")
    _verify_plane_drop_order_arm64(_disasm_slice(android, 0x394F60, 0x395020), "Android arm64 2.0.60")
    _verify_plane_drop_order_x64(_disasm_slice(windows, 0x1800E48B0, 0x1800E4972), "Windows x64 2.0.60")

    plane_player_verified = False
    plane_player_order = "not_checked"
    if player_so is not None:
        pl_plane_va = _find_sym_addr(
            player_so, ["drop_in_place", "GraphwarPlane"], exclude=["InstanceStorage", "Guard", "PosManager"]
        )
        pl_plane_drop = _disasm_slice(player_so, pl_plane_va, pl_plane_va + 0xE0)
        _verify_plane_drop_order_x64(pl_plane_drop, "Player 1.96 v0")
        plane_player_verified = True
        plane_player_order = "base(+0x68) -> function_drawer(+0x80) -> obstacle_drawer(+0x00) -> partial_updates(+0x50) [matched]"

    plane_android_player_verified = False
    if android_player_so is not None:
        an_plane_va = _find_sym_addr(
            android_player_so, ["drop_in_place", "GraphwarPlane"], exclude=["InstanceStorage", "Guard", "PosManager"]
        )
        an_plane_drop = _disasm_slice(android_player_so, an_plane_va, an_plane_va + 0xD0)
        _verify_plane_drop_order_arm64(an_plane_drop, "Android arm64 Player 1.96")
        plane_android_player_verified = True

    return {
        "direct_disassembled_structs": 7,
        "registry_citation_structs": len(STRUCT_REGISTRY) - 7,
        "logger_drop_order_5_originals": "server(+0x30) -> lines(+0x18) [Linux, Android, Windows, Mac-x64, Mac-arm64]",
        "logger_drop_order_player_verified": logger_player_verified,
        "setup_control_26_field_offsets_mac": len(mac_setup_offs),
        "setup_control_drop_order_mac": [name for name, _ in SETUP_DROP_ANCHORS],
        "setup_control_player_verified": setup_player_verified,
        "setup_control_player_drop_verified": setup_player_drop_verified,
        "shared_base_drop_glue_mac": {k: hex(v) for k, v in shared_mac_addrs.items()},
        "plane_drop_order_5_originals": "base(+0x68) -> function_drawer(+0x80) -> obstacle_drawer(+0x00) -> partial_updates(+0x50) [Linux, Android, Windows, Mac-x64, Mac-arm64]",
        "plane_drop_order_original": "base(+0x68) -> function_drawer(+0x80) -> obstacle_drawer(+0x00) -> partial_updates(+0x50)",
        "plane_drop_order_player_verified": plane_player_verified,
        "plane_drop_order_android_player_verified": plane_android_player_verified,
        "plane_drop_order_player": plane_player_order,
    }


# ---------------------------------------------------------------------------
# Sub-audit 3: Live rustc Same-Size Substitute-Type Discrimination Suite (8 pairs)
# ---------------------------------------------------------------------------

SUBSTITUTE_TYPE_RUST_SRC = r"""
use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::mem::{align_of, offset_of, size_of};
use std::net::{Ipv4Addr, Ipv6Addr, SocketAddr};
use std::num::NonZeroU64;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

thread_local! {
    static DROP_LOG: RefCell<Vec<u64>> = const { RefCell::new(Vec::new()) };
}

fn log_drop(tag: u64) {
    DROP_LOG.with(|log| log.borrow_mut().push(tag));
}

fn take_log() -> Vec<u64> {
    DROP_LOG.with(|log| std::mem::take(&mut *log.borrow_mut()))
}

struct Tracked(u64);
impl Drop for Tracked {
    fn drop(&mut self) {
        log_drop(self.0);
    }
}

// Pair 1: Option<u32> (8B) vs (bool, u32) (8B) vs (u8, u32) (8B)
#[allow(dead_code)]
#[derive(Clone, Copy)]
enum CustomOptU32 { Absent, Present(u32) }

// Pair 2: Option<SocketAddr> (32B align 4) vs Option<BrokerEndpointLike> (32B align 8)
#[allow(dead_code)]
enum BrokerEndpointLike {
    Addr(SocketAddr),
    Url(String),
}
#[allow(dead_code)]
struct RootTwoSocketAddrs {
    broker_address: Option<SocketAddr>,
    crash_report_address: Option<SocketAddr>,
}
#[allow(dead_code)]
struct RootWithAlign8Endpoint {
    broker_endpoint: Option<BrokerEndpointLike>,
    crash_report_address: Option<SocketAddr>,
}

// Pair 3: Option<GameState8> (1B niche) vs Option<u8> (2B no niche)
#[allow(dead_code)]
#[repr(u8)]
enum GameState8 {
    Disconnected = 0, Setup = 1, WaitingForFunctions = 2,
    CalculatingResults = 3, ExecutingResults = 4, EndingGame = 5,
    LevelSelection = 6, Connecting = 7,
}

// Pair 6: 32-byte FunctionData element vs 4-byte u32
#[allow(dead_code)]
struct FuncData32 { text: String, player_id: u32, soldier_id: u32 }

// Pair 7: Identical size (160B) AND identical offsets (lines=+0, server=+24)
//         but OPPOSITE Drop order: #[repr(C)] {lines, server} vs #[repr(Rust)] {server, lines}
struct FakeServer136 {
    _pad: [u64; 16],
    _tag: Tracked,
}
struct FakeLines24 {
    _cap: usize,
    _ptr: NonZeroU64,
    _tag: Tracked,
}
#[repr(C)]
struct LoggerWrongReprC {
    lines: FakeLines24,
    server: FakeServer136,
}
struct LoggerFixedReprRust {
    server: FakeServer136,
    lines: FakeLines24,
}

// Pair 8: Gd<Node> (NonZeroU64 + u64 = 16B, Option = 16B or 24B) vs RawGd (u64 + u64 = 16B, Option = 24B)
#[allow(dead_code)]
struct NonNullHandle16(NonZeroU64, u64);
#[allow(dead_code)]
struct NullableHandle16(u64, u64);

// Pair 9: GraphwarPlane identical size (272B) AND identical 7 field offsets
//         (+0x00,+0x50,+0x68,+0x80,+0xc8,+0xe0,+0xf8) but OPPOSITE Drop order:
//         #[repr(C)] {obs, upd, base, func, ...} vs #[repr(Rust)] {base, func, ..., obs, upd}
struct NonZeroTracked(NonZeroU64);
impl Drop for NonZeroTracked {
    fn drop(&mut self) {
        log_drop(self.0.get());
    }
}
#[repr(C)]
#[allow(dead_code)]
struct FakeGd16(u64, u64);
#[repr(C)]
#[allow(dead_code)]
struct FakeGd24(u64, u64, u64);
#[allow(dead_code)]
struct FakeBase24 {
    _obj: FakeGd16,
    _init: NonZeroTracked,
}
#[allow(dead_code)]
struct FakeFuncDrawer72 {
    _ctrl: NonZeroTracked,
    _table: [u64; 5],
    _parent: FakeGd16,
    _z: i32,
}
#[allow(dead_code)]
struct FakeObsDrawer80 {
    _tex: Option<FakeGd16>,
    _spr: Option<FakeGd16>,
    _pix: [u64; 2],
    _img0: u64,
    _img_tag: Tracked,
}
#[allow(dead_code)]
struct FakeUpdates24(Vec<[i32; 4]>);
impl Drop for FakeUpdates24 {
    fn drop(&mut self) {
        log_drop(40);
    }
}
#[repr(C)]
#[allow(dead_code)]
struct PlaneWrongReprC {
    obstacle_drawer: FakeObsDrawer80,
    partial_updates: FakeUpdates24,
    base: FakeBase24,
    function_drawer: FakeFuncDrawer72,
    axis_drawer: FakeGd24,
    entity_drawer: FakeGd24,
    effect_drawer: FakeGd24,
}
#[allow(dead_code)]
struct PlaneFixedReprRust {
    base: FakeBase24,
    function_drawer: FakeFuncDrawer72,
    axis_drawer: FakeGd24,
    entity_drawer: FakeGd24,
    effect_drawer: FakeGd24,
    obstacle_drawer: FakeObsDrawer80,
    partial_updates: FakeUpdates24,
}

fn main() {
    // Pair 1: Option<u32> vs (bool, u32) vs (u8, u32)
    assert_eq!(size_of::<Option<u32>>(), 8);
    assert_eq!(size_of::<(bool, u32)>(), 8);
    assert_eq!(size_of::<(u8, u32)>(), 8);
    assert_eq!(size_of::<CustomOptU32>(), 8);
    // Discrimination via outer Option niche: (u8, u32) has NO niche -> Option<(u8, u32)> = 12B!
    assert_eq!(size_of::<Option<Option<u32>>>(), 8);
    assert_eq!(size_of::<Option<(bool, u32)>>(), 8);
    assert_eq!(size_of::<Option<(u8, u32)>>(), 12);

    // Pair 2: Option<SocketAddr> (32B align 4) vs Option<BrokerEndpointLike> (32B align 8)
    assert_eq!(size_of::<Option<SocketAddr>>(), 32);
    assert_eq!(align_of::<Option<SocketAddr>>(), 4);
    assert_eq!(size_of::<Option<BrokerEndpointLike>>(), 32);
    assert_eq!(align_of::<Option<BrokerEndpointLike>>(), 8);
    assert_eq!(offset_of!(RootTwoSocketAddrs, broker_address), 0);
    assert_eq!(offset_of!(RootTwoSocketAddrs, crash_report_address), 32);
    // Align-8 field is pulled ahead or changes struct alignment from 4 to 8:
    assert_eq!(align_of::<RootTwoSocketAddrs>(), 4);
    assert_eq!(align_of::<RootWithAlign8Endpoint>(), 8);
    let v4 = SocketAddr::from((Ipv4Addr::LOCALHOST, 8080));
    let v6 = SocketAddr::from((Ipv6Addr::LOCALHOST, 8080));
    assert_ne!(v4.is_ipv6(), v6.is_ipv6());

    // Pair 3: Option<GameState8> (1B) vs Option<u8> (2B)
    assert_eq!(size_of::<GameState8>(), 1);
    assert_eq!(size_of::<u8>(), 1);
    assert_eq!(size_of::<Option<GameState8>>(), 1);
    assert_eq!(size_of::<Option<u8>>(), 2);

    // Pair 4: Rc<RefCell<T>> vs Weak<RefCell<T>> vs Arc<Mutex<T>> vs Box<T> (all 8B!)
    assert_eq!(size_of::<Rc<RefCell<Tracked>>>(), 8);
    assert_eq!(size_of::<Weak<RefCell<Tracked>>>(), 8);
    assert_eq!(size_of::<Arc<Mutex<Tracked>>>(), 8);
    assert_eq!(size_of::<Box<Tracked>>(), 8);
    {
        let rc = Rc::new(RefCell::new(Tracked(1)));
        let wk = Rc::downgrade(&rc);
        assert_eq!(Rc::strong_count(&rc), 1);
        assert_eq!(Rc::weak_count(&rc), 1);
        drop(rc); // strong -> 0 drops value even while weak lives
        assert_eq!(take_log(), vec![1]);
        assert!(wk.upgrade().is_none());
        drop(wk);
    }
    {
        let arc = Arc::new(Mutex::new(Tracked(2)));
        let arc2 = Arc::clone(&arc);
        drop(arc);
        assert!(take_log().is_empty());
        drop(arc2);
        assert_eq!(take_log(), vec![2]);
    }

    // Pair 5: HashMap<u32, u32> vs HashSet<u32> vs HashMap<u32, Tracked> (all 48B!)
    assert_eq!(size_of::<HashMap<u32, u32>>(), 48);
    assert_eq!(size_of::<HashSet<u32>>(), 48);
    assert_eq!(size_of::<HashMap<u32, Tracked>>(), 48);
    {
        let mut m: HashMap<u32, Tracked> = HashMap::new();
        m.insert(1, Tracked(3));
        drop(m);
        assert_eq!(take_log(), vec![3]);
    }

    // Pair 6: Vec<u32> vs Vec<FuncData32> vs String (all 24B!)
    assert_eq!(size_of::<Vec<u32>>(), 24);
    assert_eq!(size_of::<Vec<FuncData32>>(), 24);
    assert_eq!(size_of::<String>(), 24);
    assert_eq!(size_of::<FuncData32>(), 32);

    // Pair 7: Identical size (160B) AND identical offsets (lines=0, server=24) -> OPPOSITE Drop order!
    assert_eq!(size_of::<FakeLines24>(), 24);
    assert_eq!(size_of::<FakeServer136>(), 136);
    assert_eq!(size_of::<LoggerWrongReprC>(), 160);
    assert_eq!(size_of::<LoggerFixedReprRust>(), 160);
    assert_eq!(offset_of!(LoggerWrongReprC, lines), 0);
    assert_eq!(offset_of!(LoggerWrongReprC, server), 24);
    assert_eq!(offset_of!(LoggerFixedReprRust, lines), 0);
    assert_eq!(offset_of!(LoggerFixedReprRust, server), 24);
    {
        let wrong = LoggerWrongReprC {
            lines: FakeLines24 { _cap: 0, _ptr: NonZeroU64::new(1).unwrap(), _tag: Tracked(10) },
            server: FakeServer136 { _pad: [0; 16], _tag: Tracked(20) },
        };
        drop(wrong);
        assert_eq!(take_log(), vec![10, 20]);
    }
    {
        let fixed = LoggerFixedReprRust {
            server: FakeServer136 { _pad: [0; 16], _tag: Tracked(20) },
            lines: FakeLines24 { _cap: 0, _ptr: NonZeroU64::new(1).unwrap(), _tag: Tracked(10) },
        };
        drop(fixed);
        assert_eq!(take_log(), vec![20, 10]);
    }

    // Pair 8: NonNullHandle16 vs NullableHandle16 (both 16B; Option niche 16B vs 24B!)
    assert_eq!(size_of::<NonNullHandle16>(), 16);
    assert_eq!(size_of::<NullableHandle16>(), 16);
    assert_eq!(size_of::<Option<NonNullHandle16>>(), 16);
    assert_eq!(size_of::<Option<NullableHandle16>>(), 24);

    // Pair 9: GraphwarPlane identical size (272B) & identical all 7 offsets -> OPPOSITE Drop order!
    assert_eq!(size_of::<FakeObsDrawer80>(), 0x50);
    assert_eq!(size_of::<FakeUpdates24>(), 0x18);
    assert_eq!(size_of::<FakeBase24>(), 0x18);
    assert_eq!(size_of::<FakeFuncDrawer72>(), 0x48);
    assert_eq!(size_of::<PlaneWrongReprC>(), 0x110);
    assert_eq!(size_of::<PlaneFixedReprRust>(), 0x110);
    assert_eq!(offset_of!(PlaneWrongReprC, obstacle_drawer), 0x00);
    assert_eq!(offset_of!(PlaneWrongReprC, partial_updates), 0x50);
    assert_eq!(offset_of!(PlaneWrongReprC, base), 0x68);
    assert_eq!(offset_of!(PlaneWrongReprC, function_drawer), 0x80);
    assert_eq!(offset_of!(PlaneWrongReprC, axis_drawer), 0xc8);
    assert_eq!(offset_of!(PlaneWrongReprC, entity_drawer), 0xe0);
    assert_eq!(offset_of!(PlaneWrongReprC, effect_drawer), 0xf8);
    assert_eq!(offset_of!(PlaneFixedReprRust, obstacle_drawer), 0x00);
    assert_eq!(offset_of!(PlaneFixedReprRust, partial_updates), 0x50);
    assert_eq!(offset_of!(PlaneFixedReprRust, base), 0x68);
    assert_eq!(offset_of!(PlaneFixedReprRust, function_drawer), 0x80);
    assert_eq!(offset_of!(PlaneFixedReprRust, axis_drawer), 0xc8);
    assert_eq!(offset_of!(PlaneFixedReprRust, entity_drawer), 0xe0);
    assert_eq!(offset_of!(PlaneFixedReprRust, effect_drawer), 0xf8);
    {
        let wrong = PlaneWrongReprC {
            obstacle_drawer: FakeObsDrawer80 { _tex: None, _spr: None, _pix: [0; 2], _img0: 0, _img_tag: Tracked(30) },
            partial_updates: FakeUpdates24(Vec::new()),
            base: FakeBase24 { _obj: FakeGd16(0, 0), _init: NonZeroTracked(NonZeroU64::new(10).unwrap()) },
            function_drawer: FakeFuncDrawer72 { _ctrl: NonZeroTracked(NonZeroU64::new(20).unwrap()), _table: [0; 5], _parent: FakeGd16(0, 0), _z: 0 },
            axis_drawer: FakeGd24(0, 0, 0),
            entity_drawer: FakeGd24(0, 0, 0),
            effect_drawer: FakeGd24(0, 0, 0),
        };
        drop(wrong);
        assert_eq!(take_log(), vec![30, 40, 10, 20]);
    }
    {
        let fixed = PlaneFixedReprRust {
            base: FakeBase24 { _obj: FakeGd16(0, 0), _init: NonZeroTracked(NonZeroU64::new(10).unwrap()) },
            function_drawer: FakeFuncDrawer72 { _ctrl: NonZeroTracked(NonZeroU64::new(20).unwrap()), _table: [0; 5], _parent: FakeGd16(0, 0), _z: 0 },
            axis_drawer: FakeGd24(0, 0, 0),
            entity_drawer: FakeGd24(0, 0, 0),
            effect_drawer: FakeGd24(0, 0, 0),
            obstacle_drawer: FakeObsDrawer80 { _tex: None, _spr: None, _pix: [0; 2], _img0: 0, _img_tag: Tracked(30) },
            partial_updates: FakeUpdates24(Vec::new()),
        };
        drop(fixed);
        assert_eq!(take_log(), vec![10, 20, 30, 40]);
    }

    println!("DISCRIMINATED_PAIRS=9");
}
"""


def run_substitute_type_experiments(ref_dir: Path) -> dict[str, Any]:
    compilers = resolve_rustc_bins(ref_dir)
    require(len(compilers) >= 1, "no rustc toolchain found under .reference")
    results: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as td:
        src_path = Path(td) / "sub_discrim.rs"
        src_path.write_text(SUBSTITUTE_TYPE_RUST_SRC, encoding="utf-8")
        for label, rustc in compilers:
            bin_path = Path(td) / f"sub_{label}"
            proc_c = subprocess.run(
                [str(rustc), "--edition=2021", "-O", str(src_path), "-o", str(bin_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            require(proc_c.returncode == 0, f"{label} compile failed: {proc_c.stderr}")
            proc_r = subprocess.run([str(bin_path)], capture_output=True, text=True, check=False)
            require(proc_r.returncode == 0, f"{label} run failed: {proc_r.stderr}")
            require("DISCRIMINATED_PAIRS=9" in proc_r.stdout, f"{label} unexpected output: {proc_r.stdout}")
            results[label] = {"pairs_verified": 9, "status": "pass"}
    return {
        "compilers": results,
        "pairs": [
            "Option<u32> (8B, niche) vs (bool, u32) (8B) vs (u8, u32) (8B, Option=12B)",
            "Option<SocketAddr> (32B align 4) vs Option<BrokerEndpointLike> (32B align 8)",
            "Option<GameState8> (1B niche) vs Option<u8> (2B no niche)",
            "Rc<RefCell<T>> vs Weak<RefCell<T>> vs Arc<Mutex<T>> vs Box<T> (all 8B, distinct refcount/drop)",
            "HashMap<u32,u32> vs HashSet<u32> vs HashMap<u32,Tracked> (all 48B, distinct bucket drop)",
            "Vec<u32> vs Vec<FuncData32> vs String (all 24B, distinct stride)",
            "#[repr(C)] LoggerWrong vs #[repr(Rust)] LoggerFixed (identical 160B & offsets +0/+24, OPPOSITE drop order)",
            "NonNullHandle16 (Option=16B) vs NullableHandle16 (Option=24B)",
            "#[repr(C)] PlaneWrong vs #[repr(Rust)] PlaneFixed (identical 272B & all 7 offsets, OPPOSITE drop order)",
        ],
    }


# ---------------------------------------------------------------------------
# Sub-audit 4: Negative tamper self-tests (must reject every injected defect)
# ---------------------------------------------------------------------------

def run_negative_controls(ref_dir: Path, report: dict[str, Any]) -> list[str]:
    rejected: list[str] = []

    def expect_fail(label: str, fn) -> None:
        try:
            fn()
        except AuditError:
            rejected.append(label)
            return
        raise AuditError(f"negative control FAILED to reject: {label}")

    # 1. Tamper: reversed GraphwarLogger drop disassembly (lines +0x18 before server +0x30)
    def _neg_reversed_logger_drop() -> None:
        bad_asm = "movq 0x28(%rbx), %r14\naddq $0x30, %rdi\n"
        _verify_logger_drop_order_x64(bad_asm, "tampered_logger")

    expect_fail("reversed_logger_drop_order", _neg_reversed_logger_drop)

    # 2. Tamper: unrelated stack-frame `subq $0x30, %rsp` must NOT satisfy server +0x30
    def _neg_logger_subq_rsp_false_positive() -> None:
        bad_asm = "subq $0x30, %rsp\nmovq 0x28(%rbx), %rax\n"
        _verify_logger_drop_order_x64(bad_asm, "rsp_false_positive")

    expect_fail("logger_subq_rsp_false_positive", _neg_logger_subq_rsp_false_positive)

    # 3. Tamper: ARM64 GraphwarLogger drop order reversed
    def _neg_reversed_arm64_logger() -> None:
        bad_arm = "ldr x20, [x19, #0x28]\nadd x0, x0, #0x30\n"
        _verify_logger_drop_order_arm64(bad_arm, "tampered_arm64_logger")

    expect_fail("reversed_arm64_logger_drop_order", _neg_reversed_arm64_logger)

    # 4. Tamper: reversed GraphwarSetupControl drop disassembly
    def _neg_reversed_setup_drop() -> None:
        bad_setup = "movq 0x150(%rbx), %rax\nmovq 0x158(%rdi), %rcx\n"
        _verify_setup_control_drop_order_x64(bad_setup, "tampered_setup")

    expect_fail("reversed_setup_control_drop_order", _neg_reversed_setup_drop)

    # 5. Tamper: struct downgraded to size_only via real _validate_registry
    def _neg_size_only_struct() -> None:
        tampered = list(STRUCT_REGISTRY)
        first = tampered[0]
        tampered[0] = StructRecord(
            first.group, first.name, first.src_path, first.orig_size_linux, first.orig_size_note,
            "size_only", first.offset_evidence, first.drop_order_tier, first.drop_evidence,
            first.platforms, first.evidence_grade,
        )
        _validate_registry(tampered)

    expect_fail("size_only_struct_gap", _neg_size_only_struct)

    # 6. Tamper: parasitic non-PhantomVar player-build field via real _find_parasitic_player_fields
    def _neg_parasitic_field() -> None:
        fake_body = '#[cfg(not(feature = "player-build"))]\ndiag_counter: u64,\n'
        hits = _find_parasitic_player_fields("GraphwarLogger", fake_body)
        require(not hits, f"parasitic field: {hits}")

    expect_fail("parasitic_player_build_field", _neg_parasitic_field)

    # 7. Tamper: comment `// not PhantomVar<u8>` decoy must NOT bypass parasitic field check
    def _neg_comment_phantomvar_bypass() -> None:
        fake_body = (
            '#[cfg(feature = "player-build")]\n'
            '// not PhantomVar<u8>\n'
            'sneaky_pad: u64,\n'
        )
        hits = _find_parasitic_player_fields("GraphwarLogger", fake_body)
        require(not hits, f"comment decoy parasitic field: {hits}")

    expect_fail("comment_phantomvar_bypass", _neg_comment_phantomvar_bypass)

    # 8. Tamper: missing one of the 53 tracked structs via real _validate_registry
    def _neg_missing_core_struct() -> None:
        _validate_registry(STRUCT_REGISTRY[:-1])

    expect_fail("missing_core_struct_from_53_registry", _neg_missing_core_struct)

    # 9. Tamper: x64 GraphwarPlane reversed drop order (old #[repr(C)] obs->updates->base->func)
    def _neg_false_plane_orig_order() -> None:
        fake_asm = (
            "movq 0x8(%rbx), %rdi\n"
            "movq 0x50(%rbx), %rsi\n"
            "movq 0x68(%rbx), %rax\n"
            "movq 0x88(%rbx), %rdx\n"
        )
        _verify_plane_drop_order_x64(fake_asm, "tampered_plane_x64")

    expect_fail("tampered_plane_original_drop_order", _neg_false_plane_orig_order)

    # 10. Tamper: ARM64 GraphwarPlane reversed drop order (obs->updates->base->func)
    def _neg_reversed_arm64_plane() -> None:
        bad_arm = (
            "ldr x8, [x19, #0x8]\n"
            "ldr x9, [x19, #0x50]\n"
            "ldr x10, [x19, #0x68]\n"
            "ldr x11, [x19, #0x88]\n"
        )
        _verify_plane_drop_order_arm64(bad_arm, "tampered_plane_arm64")

    expect_fail("reversed_arm64_plane_drop_order", _neg_reversed_arm64_plane)

    require(len(rejected) == 10, f"expected 10 rejected negative controls, got {len(rejected)}")
    return rejected


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run_audit(
    *,
    repo_root: Path = REPO_ROOT,
    ref_dir: Path | None = None,
    player_so: Path | None = None,
    android_player_so: Path | None = None,
    compiler_proof: bool = True,
    negative: bool = False,
) -> dict[str, Any]:
    ref = resolve_reference_dir(repo_root, ref_dir)
    reg = audit_registry_and_source_invariants(repo_root)
    bin_ev = audit_binary_evidence(ref, player_so=player_so, android_player_so=android_player_so)
    sub_ev = run_substitute_type_experiments(ref) if compiler_proof else {"skipped": True}
    report: dict[str, Any] = {
        "registry_summary": reg,
        "binary_verification": bin_ev,
        "substitute_type_discrimination": sub_ev,
        "structs": [asdict(r) for r in STRUCT_REGISTRY],
    }
    if negative:
        report["negative_controls_rejected"] = run_negative_controls(ref, report)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true", help="run negative tamper controls")
    parser.add_argument("--no-compiler-proof", action="store_true", help="skip live rustc substitute-type probe")
    parser.add_argument("--reference", type=Path, help="path to read-only .reference directory")
    parser.add_argument("--player-so", type=Path, help="Linux 1.96 v0 player-build libgw2_rebuild.so")
    parser.add_argument("--android-player-so", type=Path, help="Android arm64 1.96 player-build libgw2_rebuild.so")
    parser.add_argument("--json-out", type=Path, help="write full JSON report to path")
    args = parser.parse_args(argv)

    report = run_audit(
        ref_dir=args.reference,
        player_so=args.player_so,
        android_player_so=args.android_player_so,
        compiler_proof=not args.no_compiler_proof,
        negative=args.negative,
    )

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    reg = report["registry_summary"]
    bv = report["binary_verification"]
    print(
        f"[G03] Audited {reg['total_structs']} structs ({reg['core_runtime_structs']} core runtime + "
        f"{reg['payload_data_structs']} payload/data): groups={reg['group_counts']}"
    )
    print(
        f"[G03] Offset tiers={reg['offset_tiers']} (size_only={reg['size_only_count']}); "
        f"Drop tiers={reg['drop_tiers']} (mismatches={reg['drop_mismatches']}); "
        f"parasitic_player_fields={len(reg['parasitic_player_build_fields'])}"
    )
    print(
        f"[G03] Binary checks ({bv['direct_disassembled_structs']} structs disassembled, "
        f"{bv['registry_citation_structs']} citation-tracked): "
        f"GraphwarLogger 5-platform drop=OK (player={bv['logger_drop_order_player_verified']}); "
        f"GraphwarPlane 5-platform drop=OK (player={bv['plane_drop_order_player_verified']}, "
        f"android_player={bv['plane_drop_order_android_player_verified']}); "
        f"GraphwarSetupControl 26-field init/drop=OK (player_init={bv['setup_control_player_verified']}, "
        f"player_drop={bv['setup_control_player_drop_verified']}); "
        f"AxisDrawer/Showcase/AdSwitch shared drop_glue={bv['shared_base_drop_glue_mac']['AxisDrawer']}"
    )
    if not args.no_compiler_proof:
        comp = report["substitute_type_discrimination"]["compilers"]
        print(f"[G03] Same-size substitute-type discrimination: 9/9 pairs passed on {list(comp.keys())}")
    if args.negative:
        print(f"[G03] Negative controls rejected: {len(report['negative_controls_rejected'])}/10")
    return 0


if __name__ == "__main__":
    sys.exit(main())
