#!/usr/bin/env python3
"""Independent binary attribution verifier for Group 5 (23 hashbrown monomorphizations).

Audits the exact 23 assigned Linux x86-64 `libgraphwarrust.so` addresses:
  - 12 `hashbrown-insert` (`#063..#074`: 1 `HashMap::rustc_entry` + 11 `HashMap::insert`)
  -  7 `hashbrown-drop`   (`#164..#169, #171`: `<RawTable<(K, V)> as Drop>::drop`)
  -  4 `hashbrown-remove` (`#172..#175`: `RawTable<(K, V)>::remove_entry`)

All evidence is derived directly from:
  1. Linux 2.0.60 `libgraphwarrust.so` (`.eh_frame` FDEs, Capstone x86-64 disassembly,
     SwissTable SIMD control-byte ops, element stride & alignment math, `.rela.dyn`
     GOT/vtable relocations, `.rodata` SipHash-1-3 & SVG asset constants, `panic::Location`
     anchors, and closed-set caller enumeration with positive relocation control).
  2. macOS 2.0.60 universal `libgraphwarrust.dylib` (`x86_64` & `arm64` Rust v0 symbols,
     including exact Identical Code Folding (ICF) equivalence classes).
  3. Android 2.0.60 `libgraphwarrust.so` (`arm64` `.symtab` symbols & ICF counts).

Historical `re/fixtures/triage_248_audit.tsv` is never read or cited.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import difflib
import hashlib
import os
import re
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

HERE = Path(__file__).resolve().parent
RE_ROOT = HERE.parent
REPO_ROOT = RE_ROOT.parent


def _resolve_reference_dir() -> Path:
    """Locate `.reference` relative to `__file__` (supports git worktrees without hardcoding)."""
    env = os.environ.get("GW2_REFERENCE_DIR")
    if env:
        p = Path(env).resolve()
        if p.is_dir():
            return p
    direct = REPO_ROOT / ".reference"
    if direct.is_dir():
        return direct
    git_entry = REPO_ROOT / ".git"
    if git_entry.is_file():
        text = git_entry.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            gitdir = (REPO_ROOT / text.split(":", 1)[1].strip()).resolve()
            commondir_file = gitdir / "commondir"
            if commondir_file.is_file():
                common_git = (gitdir / commondir_file.read_text(encoding="utf-8").strip()).resolve()
                cand = common_git.parent / ".reference"
                if cand.is_dir():
                    return cand
    for parent in REPO_ROOT.parents:
        cand = parent / ".reference"
        if cand.is_dir():
            return cand
    return direct


REF_DIR = _resolve_reference_dir()
LINUX_SO = REF_DIR / "game" / "libgraphwarrust.so"
MACOS_DYLIB = REF_DIR / "macos" / "Graphwar.app" / "Contents" / "Frameworks" / "libgraphwarrust.dylib"
ANDROID_SO = REF_DIR / "steam" / "android-2.0.60" / "libgraphwarrust.so"
OUT_TSV = RE_ROOT / "fixtures" / "audit194_g5_hashbrown.tsv"

# Configure addr_probe before importing so it binds the Linux 2.0.60 binary (never writes .agent-work cache).
if "GW2_SO" not in os.environ and LINUX_SO.is_file():
    os.environ["GW2_SO"] = str(LINUX_SO)

sys.path.insert(0, str(HERE))
import addr_probe as ap  # noqa: E402
import macos_symbols as ms  # noqa: E402

LINUX_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
ANDROID_SHA256 = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
DEALLOC_SLOT = 0x9BA5A0
DEALLOC_FN = 0x528070
SIPHASH_EVEN_RODATA = 0x19CF20  # <0x736f6d6570736575, 0x6c7967656e657261>
SIPHASH_ODD_RODATA = 0x19C790   # <0x646f72616e646f6d, 0x7465646279746573>
INSERT_DELTA_RODATA = 0x19C400  # <0u64, -1i64> for (growth_left -= del_bit, items += 1)

TSV_HEADER = (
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
)


@dataclass(frozen=True)
class TargetSpec:
    idx: str
    addr: int
    fde_end: int
    sub: str
    op_kind: str  # "rustc_entry" | "insert" | "drop" | "remove_entry"
    kv_desc: str
    elem_size: int
    elem_align: int
    macos_symbols: tuple[str, ...]
    macos_x86_addr: int
    android_icf_addrs: tuple[int, ...]
    # Closed-set direct call sites: tuple of (call_site_va, caller_fde_start, caller_label)
    call_sites: tuple[tuple[int, int, str], ...]
    # Operation-specific expected binary constants
    hash_fn: int = 0
    rehash_slot: int = 0
    rehash_fn: int = 0
    unwind_drop_fn: int = 0  # 0 = none, DEALLOC_FN = inline __rust_dealloc, else helper fn
    texture_rodata: tuple[tuple[int, bytes], ...] = ()
    drop_kind: str = ""  # "box_fn_vec" | "u32_vec" | "string_val" | "copy32" | "box_fn" | "level_data" | "game_info"
    vtable_checks: tuple[tuple[int, int, int], ...] = ()  # (vtable_va, drop_fn, refcell_size)


SPECS: tuple[TargetSpec, ...] = (
    TargetSpec(
        idx="063",
        addr=0x43DC10,
        fde_end=0x43DE46,
        sub="hashbrown-insert",
        op_kind="rustc_entry",
        kv_desc="(SocketAddr, Gd<Control>)",
        elem_size=48,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::map::HashMap<core::net::socket_addr::SocketAddr, "
            "godot_core::obj::gd::Gd<godot_core::gen::classes::control::re_export::Control>, "
            "std::hash::random::RandomState>>::rustc_entry",
        ),
        macos_x86_addr=0x108680,
        android_icf_addrs=(0x461BA0,),
        call_sites=(
            (0x4F96C4, 0x4F90B0, "GraphwarLanVBox::process(rows)"),
            (0x4FAB43, 0x4F90B0, "GraphwarLanVBox::process(rows)"),
        ),
        hash_fn=0x47EBE0,
        rehash_slot=0x9BBA58,
        rehash_fn=0x48BD70,
    ),
    TargetSpec(
        idx="064",
        addr=0x43DFC0,
        fde_end=0x43E176,
        sub="hashbrown-insert",
        op_kind="insert",
        kv_desc="(u32, Box<dyn FnMut(&GraphwarEvent)>)",
        elem_size=24,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::map::HashMap<u32, alloc::boxed::Box<dyn for<'a> "
            "core::ops::function::FnMut<(&'a graphwarrust::graphwar_event::GraphwarEvent,), "
            "Output = ()>>, std::hash::random::RandomState>>::insert",
        ),
        macos_x86_addr=0x10BE10,
        android_icf_addrs=(),
        call_sites=(
            (0x3D4E28, 0x3D38F0, "GraphwarEventHandler::subscribe_to_event(inner_subscribers)"),
        ),
        hash_fn=0x47DEC0,
        rehash_slot=0x9BBA68,
        rehash_fn=0x495430,
        unwind_drop_fn=0x43BDC0,
    ),
    TargetSpec(
        idx="065",
        addr=0x43E180,
        fde_end=0x43E387,
        sub="hashbrown-insert",
        op_kind="insert",
        kv_desc="(u32, String)",
        elem_size=32,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::map::HashMap<u32, alloc::string::String, "
            "std::hash::random::RandomState>>::insert",
        ),
        macos_x86_addr=0x10DF40,
        android_icf_addrs=(),
        call_sites=(
            (0x468AEC, 0x468A50, "GraphwarGraphicsManager::set_hat_graphics(hats)"),
            (0x468BFC, 0x468B60, "GraphwarGraphicsManager::set_face_graphics(faces)"),
            (0x468D0C, 0x468C70, "GraphwarGraphicsManager::set_skin_graphics(skins)"),
            (0x519380, 0x519350, "GraphwarNameManager::set_name(names)"),
        ),
        hash_fn=0x47DEC0,
        rehash_slot=0x9BBA70,
        rehash_fn=0x48E340,
        unwind_drop_fn=DEALLOC_FN,
    ),
    TargetSpec(
        idx="066",
        addr=0x43E500,
        fde_end=0x43E765,
        sub="hashbrown-insert",
        op_kind="insert",
        kv_desc="(u32, SoldierBotData)",
        elem_size=88,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::map::HashMap<u32, "
            "graphwarrust::graphwar_computer_player_manager::SoldierBotData, "
            "std::hash::random::RandomState>>::insert",
        ),
        macos_x86_addr=0x10D950,
        android_icf_addrs=(),
        call_sites=(
            (0x478908, 0x4785F0, "GraphwarComputerPlayerManager::handle_tick(BotData.soldiers)"),
        ),
        hash_fn=0x47DEC0,
        rehash_slot=0x9BBA80,
        rehash_fn=0x48A990,
        unwind_drop_fn=0x43CDA0,
    ),
    TargetSpec(
        idx="067",
        addr=0x43E770,
        fde_end=0x43E924,
        sub="hashbrown-insert",
        op_kind="insert",
        kv_desc="(u32, GraphwarColor)",
        elem_size=8,
        elem_align=4,
        macos_symbols=(
            "<hashbrown::map::HashMap<u32, "
            "graphwarrust::graphwar_color_manager::GraphwarColor, "
            "std::hash::random::RandomState>>::insert",
        ),
        macos_x86_addr=0x10D020,
        android_icf_addrs=(),
        call_sites=(
            (0x3E3CC9, 0x3E2830, "GraphwarRemoteEventHandler::handle_server_remote_event(ColorManager.used)"),
            (0x464FCC, 0x464D10, "GraphwarColorManager::add_team_color(used)"),
        ),
        hash_fn=0x47DEC0,
        rehash_slot=0x9BBA88,
        rehash_fn=0x496C20,
    ),
    TargetSpec(
        idx="068",
        addr=0x43E930,
        fde_end=0x43EB13,
        sub="hashbrown-insert",
        op_kind="insert",
        kv_desc="(TurnMode, Gd<Texture2D>)",
        elem_size=24,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::map::HashMap<graphwarrust::graphwar_turn_manager::TurnMode, "
            "godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>, "
            "std::hash::random::RandomState>>::insert",
        ),
        macos_x86_addr=0x109790,
        android_icf_addrs=(),
        call_sites=(
            (0x4C9624, 0x4C9190, "GraphwarTextureLoader::new(turns[Sequential])"),
            (0x4C96AD, 0x4C9190, "GraphwarTextureLoader::new(turns[Simultaneous])"),
        ),
        hash_fn=0x47E020,
        rehash_slot=0x9BBA90,
        rehash_fn=0x4872E0,
        unwind_drop_fn=0x41D2E0,
        texture_rodata=(
            (0x1C329E, b"res://turns_sequential.svg"),
            (0x1C32B8, b"res://turns_simultaneous.svg"),
        ),
    ),
    TargetSpec(
        idx="069",
        addr=0x43EB20,
        fde_end=0x43EF64,
        sub="hashbrown-insert",
        op_kind="insert",
        kv_desc="(SocketAddr, LanGameInfoInt)",
        elem_size=120,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::map::HashMap<core::net::socket_addr::SocketAddr, "
            "graphwarrust::graphwar_lan_broadcaster_v6::LanGameInfoInt, "
            "std::hash::random::RandomState>>::insert",
        ),
        macos_x86_addr=0x10B2C0,
        android_icf_addrs=(),
        call_sites=(
            (0x457BFF, 0x457790, "GraphwarLanBroadcasterV6::process(rooms)"),
        ),
        hash_fn=0x47EBE0,
        rehash_slot=0x9BBA98,
        rehash_fn=0x48D5B0,
        unwind_drop_fn=DEALLOC_FN,
    ),
    TargetSpec(
        idx="070",
        addr=0x43EF70,
        fde_end=0x43F38D,
        sub="hashbrown-insert",
        op_kind="insert",
        kv_desc="(SocketAddr, GameInfo)",
        elem_size=104,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::map::HashMap<core::net::socket_addr::SocketAddr, "
            "graphwarrust::graphwar_game_info::GameInfo, "
            "std::hash::random::RandomState>>::insert",
        ),
        macos_x86_addr=0x10AF60,
        android_icf_addrs=(),
        call_sites=(
            (0x458E53, 0x4588D0, "GraphwarServerBrokerHandler::process(rooms)"),
        ),
        hash_fn=0x47EBE0,
        rehash_slot=0x9BBAA0,
        rehash_fn=0x48FBA0,
        unwind_drop_fn=DEALLOC_FN,
    ),
    TargetSpec(
        idx="071",
        addr=0x43F7C0,
        fde_end=0x43F9A3,
        sub="hashbrown-insert",
        op_kind="insert",
        kv_desc="(AxisMode, Gd<Texture2D>)",
        elem_size=24,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::map::HashMap<graphwarrust::graphwar_mode_manager::AxisMode, "
            "godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>, "
            "std::hash::random::RandomState>>::insert",
        ),
        macos_x86_addr=0x109180,
        android_icf_addrs=(),
        call_sites=(
            (0x4C921A, 0x4C9190, "GraphwarTextureLoader::new(axis[0])"),
            (0x4C92A3, 0x4C9190, "GraphwarTextureLoader::new(axis[1])"),
            (0x4C932C, 0x4C9190, "GraphwarTextureLoader::new(axis[2])"),
            (0x4C93B5, 0x4C9190, "GraphwarTextureLoader::new(axis[3])"),
        ),
        hash_fn=0x47DC00,
        rehash_slot=0x9BBAB8,
        rehash_fn=0x492FD0,
        unwind_drop_fn=0x41D2E0,
        texture_rodata=(
            (0x1C2EFD, b"res://axis_option_0.svg"),
            (0x1C2F14, b"res://axis_option_1.svg"),
            (0x1C2F2B, b"res://axis_option_2.svg"),
            (0x1C2F42, b"res://axis_option_3.svg"),
        ),
    ),
    TargetSpec(
        idx="072",
        addr=0x43FB50,
        fde_end=0x43FD33,
        sub="hashbrown-insert",
        op_kind="insert",
        kv_desc="(ViewFunctionMode, Gd<Texture2D>)",
        elem_size=24,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::map::HashMap<graphwarrust::graphwar_play_screen_control::ViewFunctionMode, "
            "godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>, "
            "std::hash::random::RandomState>>::insert",
        ),
        macos_x86_addr=0x109EA0,
        android_icf_addrs=(),
        call_sites=(
            (0x4C9B40, 0x4C9190, "GraphwarTextureLoader::new(view[Recent])"),
            (0x4C9BC9, 0x4C9190, "GraphwarTextureLoader::new(view[All])"),
        ),
        hash_fn=0x47E020,
        rehash_slot=0x9BBAC8,
        rehash_fn=0x488BE0,
        unwind_drop_fn=0x41D2E0,
        texture_rodata=(
            (0x1C38D2, b"res://view_recent_functions.svg"),
            (0x1C38F1, b"res://view_all_functions.svg"),
        ),
    ),
    TargetSpec(
        idx="073",
        addr=0x43FD40,
        fde_end=0x43FED4,
        sub="hashbrown-insert",
        op_kind="insert",
        kv_desc="(V32, u32)",
        elem_size=12,
        elem_align=4,
        macos_symbols=(
            "<hashbrown::map::HashMap<graphwarrust::graphwar_path_calculator::V32, u32, "
            "std::hash::random::RandomState>>::insert",
        ),
        macos_x86_addr=0x109B70,
        android_icf_addrs=(),
        call_sites=(
            (0x4677F3, 0x467530, "GraphwarPathCalculator::calculate_paths(occupants)"),
        ),
        hash_fn=0x47E750,
        rehash_slot=0x9BBAD0,
        rehash_fn=0x496010,
    ),
    TargetSpec(
        idx="074",
        addr=0x43FEE0,
        fde_end=0x4400C3,
        sub="hashbrown-insert",
        op_kind="insert",
        kv_desc="(TimeMode, Gd<Texture2D>)",
        elem_size=24,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::map::HashMap<graphwarrust::graphwar_mode_manager::TimeMode, "
            "godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>, "
            "std::hash::random::RandomState>>::insert",
        ),
        macos_x86_addr=0x109370,
        android_icf_addrs=(),
        call_sites=(
            (0x4C97A0, 0x4C9190, "GraphwarTextureLoader::new(time[30s])"),
            (0x4C9829, 0x4C9190, "GraphwarTextureLoader::new(time[1m])"),
            (0x4C98B2, 0x4C9190, "GraphwarTextureLoader::new(time[2m])"),
            (0x4C993B, 0x4C9190, "GraphwarTextureLoader::new(time[3m])"),
            (0x4C99C4, 0x4C9190, "GraphwarTextureLoader::new(time[5m])"),
            (0x4C9A4D, 0x4C9190, "GraphwarTextureLoader::new(time[inf])"),
        ),
        hash_fn=0x47DD60,
        rehash_slot=0x9BBAD8,
        rehash_fn=0x48A390,
        unwind_drop_fn=0x41D2E0,
        texture_rodata=(
            (0x1C3236, b"res://turn_30s.svg"),
            (0x1C3248, b"res://turn_1m.svg"),
            (0x1C3259, b"res://turn_2m.svg"),
            (0x1C326A, b"res://turn_3m.svg"),
            (0x1C327B, b"res://turn_5m.svg"),
            (0x1C328C, b"res://turn_inf.svg"),
        ),
    ),
    TargetSpec(
        idx="164",
        addr=0x484270,
        fde_end=0x4843A8,
        sub="hashbrown-drop",
        op_kind="drop",
        kv_desc="(u32, Vec<Box<dyn FnMut(&mut GraphwarGameStateManager)>>)",
        elem_size=32,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::raw::RawTable<(u32, alloc::vec::Vec<alloc::boxed::Box<dyn for<'a> "
            "core::ops::function::FnMut<(&'a mut "
            "graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager,), "
            "Output = ()>>>)> as core::ops::drop::Drop>::drop",
        ),
        macos_x86_addr=0xAB940,
        android_icf_addrs=(),
        call_sites=(
            (0x47CBB9, 0x47CAB0, "drop_in_place<RefCell<GraphwarGameStateManager>>(pending_tick_triggers)"),
            (0x47CCAB, 0x47CAB0, "drop_in_place<RefCell<GraphwarGameStateManager>>::unwind(pending_tick_triggers)"),
            (0x526648, 0x526540, "Rc<RefCell<GraphwarGameStateManager>>::drop_slow(pending_tick_triggers)"),
            (0x526760, 0x526540, "Rc<RefCell<GraphwarGameStateManager>>::drop_slow::unwind(pending_tick_triggers)"),
        ),
        drop_kind="box_fn_vec",
        vtable_checks=((0x958638, 0x47CAB0, 304),),
    ),
    TargetSpec(
        idx="165",
        addr=0x4845D0,
        fde_end=0x4846D0,
        sub="hashbrown-drop",
        op_kind="drop",
        kv_desc="(u32, Vec<u32>)",
        elem_size=32,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::raw::RawTable<(u32, alloc::vec::Vec<u32>)> as core::ops::drop::Drop>::drop",
        ),
        macos_x86_addr=0xABB90,
        android_icf_addrs=(),
        call_sites=(
            (0x466BEB, 0x4661A0, "GraphwarLevelGenerator::generate_level::{closure}(paths)"),
            (0x47B877, 0x47B700, "drop_in_place<RefCell<GraphwarLifeManager>>::unwind(pending_deaths)"),
            (0x4A12C3, 0x4A0DB0, "GraphwarLevelManager::setup_level_5::{closure}(paths)"),
            (0x4A23BE, 0x4A1CD0, "GraphwarLevelManager::setup_level_6::{closure}(paths)"),
            (0x4A5193, 0x4A4C80, "GraphwarLevelManager::setup_level_9::{closure}(paths)"),
            (0x4A5E53, 0x4A5940, "GraphwarLevelManager::setup_level_11::{closure}(paths)"),
            (0x4A78C3, 0x4A73B0, "GraphwarLevelManager::setup_level_14::{closure}(paths)"),
            (0x4A8833, 0x4A8320, "GraphwarLevelManager::setup_level_15::{closure}(paths)"),
            (0x4AA5EE, 0x4A9F00, "GraphwarLevelManager::setup_level_17::{closure}(paths)"),
            (0x4AB4D3, 0x4AAFC0, "GraphwarLevelManager::setup_level_18::{closure}(paths)"),
            (0x4AC413, 0x4ABF00, "GraphwarLevelManager::setup_level_19::{closure}(paths)"),
            (0x4AD353, 0x4ACE40, "GraphwarLevelManager::setup_level_20::{closure}(paths)"),
            (0x526523, 0x526390, "Rc<RefCell<GraphwarLifeManager>>::drop_slow::unwind(pending_deaths)"),
        ),
        drop_kind="u32_vec",
        vtable_checks=((0x9584D8, 0x47B700, 80),),
    ),
    TargetSpec(
        idx="166",
        addr=0x484840,
        fde_end=0x48493C,
        sub="hashbrown-drop",
        op_kind="drop",
        kv_desc="(u32, String)",
        elem_size=32,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::raw::RawTable<(u32, alloc::string::String)> as core::ops::drop::Drop>::drop",
        ),
        macos_x86_addr=0xAC650,
        android_icf_addrs=(),
        call_sites=(
            (0x47BA9A, 0x47B920, "drop_in_place<RefCell<GraphwarNameManager>>::unwind(names)"),
            (0x47C7FD, 0x47C4E0, "drop_in_place<RefCell<GraphwarGraphicsManager>>::unwind(skins)"),
            (0x47C80A, 0x47C4E0, "drop_in_place<RefCell<GraphwarGraphicsManager>>::unwind(faces)"),
            (0x47C817, 0x47C4E0, "drop_in_place<RefCell<GraphwarGraphicsManager>>::unwind(hats)"),
            (0x524C5C, 0x524920, "Rc<RefCell<GraphwarGraphicsManager>>::drop_slow::unwind(skins)"),
            (0x524C69, 0x524920, "Rc<RefCell<GraphwarGraphicsManager>>::drop_slow::unwind(faces)"),
            (0x524C79, 0x524920, "Rc<RefCell<GraphwarGraphicsManager>>::drop_slow::unwind(hats)"),
            (0x5251DC, 0x525050, "Rc<RefCell<GraphwarNameManager>>::drop_slow::unwind(names)"),
        ),
        drop_kind="string_val",
        vtable_checks=(
            (0x958658, 0x47B920, 80),
            (0x958458, 0x47C4E0, 176),
        ),
    ),
    TargetSpec(
        idx="167",
        addr=0x484940,
        fde_end=0x48496F,
        sub="hashbrown-drop",
        op_kind="drop",
        kv_desc="(u32, EffectState) / (u32, PosDef) [ICF-shared 32B Copy]",
        elem_size=32,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::raw::RawTable<(u32, graphwarrust::graphwar_effect_manager::EffectState)> "
            "as core::ops::drop::Drop>::drop",
            "<hashbrown::raw::RawTable<(u32, graphwarrust::graphwar_plane_pos_manager::PosDef)> "
            "as core::ops::drop::Drop>::drop",
        ),
        macos_x86_addr=0xAC2B0,
        android_icf_addrs=(0x3C5BD4,),
        call_sites=(
            (0x47C22F, 0x47C170, "drop_in_place<RefCell<GraphwarEffectManager>>::unwind(effects:(u32,EffectState))"),
            (0x51FA55, 0x51EB90, "GraphwarFunctionEvolutionator::new::unwind(positions:(u32,PosDef))"),
            (0x5233B9, 0x523250, "GraphwarPlanePosManager::new_inner::unwind(positions:(u32,PosDef))"),
            (0x527722, 0x527650, "Rc<RefCell<GraphwarEffectManager>>::drop_slow::unwind(effects:(u32,EffectState))"),
        ),
        drop_kind="copy32",
        vtable_checks=((0x9583D8, 0x47C170, 80),),
    ),
    TargetSpec(
        idx="168",
        addr=0x484A80,
        fde_end=0x484BBB,
        sub="hashbrown-drop",
        op_kind="drop",
        kv_desc="(u32, Box<dyn FnMut(&GraphwarEvent)>)",
        elem_size=24,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::raw::RawTable<(u32, alloc::boxed::Box<dyn for<'a> "
            "core::ops::function::FnMut<(&'a graphwarrust::graphwar_event::GraphwarEvent,), "
            "Output = ()>>)> as core::ops::drop::Drop>::drop",
        ),
        macos_x86_addr=0xABCA0,
        android_icf_addrs=(),
        call_sites=(
            (0x3B7600, 0x3B7550, "drop_in_place<Option<GraphwarGameClient>>(EventHandler.inner_subscribers)"),
            (0x3BAD48, 0x3BACE0, "drop_in_place<GraphwarEventHandler>(inner_subscribers)"),
            (0x3D4E07, 0x3D38F0, "GraphwarEventHandler::subscribe_to_event(inner_subscribers)"),
            (0x452952, 0x4500C0, "game_server_thread(EventHandler.inner_subscribers)"),
            (0x453973, 0x4500C0, "game_server_thread::unwind(EventHandler.inner_subscribers)"),
            (0x45FA70, 0x45F9D0, "drop_in_place<GraphwarGameServer>(EventHandler.inner_subscribers)"),
            (0x45FEA8, 0x45FE40, "drop_in_place<GraphwarEventHandler>#2(inner_subscribers)"),
            (0x4859E8, 0x485990, "<RawTable<(Discriminant<GraphwarEvent>,HashMap<u32,Box<dyn FnMut>>)> as Drop>::drop"),
            (0x521640, 0x5215A0, "drop_in_place<GraphwarGameClient>(EventHandler.inner_subscribers)"),
            (0x521888, 0x521820, "drop_in_place<GraphwarEventHandler>#3(inner_subscribers)"),
        ),
        drop_kind="box_fn",
    ),
    TargetSpec(
        idx="169",
        addr=0x484BC0,
        fde_end=0x484D02,
        sub="hashbrown-drop",
        op_kind="drop",
        kv_desc="(String, LevelData)",
        elem_size=88,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::raw::RawTable<(alloc::string::String, "
            "graphwarrust::graphwar_level_manager::LevelData)> as core::ops::drop::Drop>::drop",
        ),
        macos_x86_addr=0xAB480,
        android_icf_addrs=(),
        call_sites=(
            (0x3A2D38, 0x3A22F0, "GraphwarRootNode::init::unwind(level_manager.levels)"),
            (0x3BA740, 0x3BA4C0, "drop_in_place<GraphwarRootNode>#1(level_manager.levels)"),
            (0x3BA9B3, 0x3BA4C0, "drop_in_place<GraphwarRootNode>#1::unwind(level_manager.levels)"),
            (0x41A21D, 0x419FA0, "drop_in_place<GraphwarRootNode>#2(level_manager.levels)"),
            (0x41A48B, 0x419FA0, "drop_in_place<GraphwarRootNode>#2::unwind(level_manager.levels)"),
            (0x4AF537, 0x4AD380, "GraphwarLevelManager::new::unwind(levels)"),
            (0x4DB63D, 0x4DB3C0, "drop_in_place<GraphwarRootNode>#3(level_manager.levels)"),
            (0x4DB8AB, 0x4DB3C0, "drop_in_place<GraphwarRootNode>#3::unwind(level_manager.levels)"),
        ),
        drop_kind="level_data",
        vtable_checks=((0x951128, 0x3BA4C0, 0x1708),),
    ),
    TargetSpec(
        idx="171",
        addr=0x4856A0,
        fde_end=0x48579F,
        sub="hashbrown-drop",
        op_kind="drop",
        kv_desc="(SocketAddr, GameInfo)",
        elem_size=104,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::raw::RawTable<(core::net::socket_addr::SocketAddr, "
            "graphwarrust::graphwar_game_info::GameInfo)> as core::ops::drop::Drop>::drop",
        ),
        macos_x86_addr=0xAB620,
        android_icf_addrs=(),
        call_sites=(
            (0x3B7FCF, 0x3B7DD0, "drop_in_place<GraphwarBackend>::unwind(broker_handler.rooms)"),
            (0x3B81D7, 0x3B80B0, "drop_in_place<Option<GraphwarServerBrokerHandler>>#1::unwind(rooms)"),
            (0x5152FF, 0x5151B0, "GraphwarBackend::stop_server_broker::unwind(broker_handler.rooms)"),
            (0x520C67, 0x520B40, "drop_in_place<Option<GraphwarServerBrokerHandler>>#2::unwind(rooms)"),
            (0x521EC7, 0x521DB0, "drop_in_place<GraphwarServerBrokerHandler>::unwind(rooms)"),
            (0x5261A9, 0x525F60, "Rc<RefCell<GraphwarBackend>>::drop_slow::unwind(broker_handler.rooms)"),
        ),
        drop_kind="game_info",
    ),
    TargetSpec(
        idx="172",
        addr=0x4863A0,
        fde_end=0x4864C8,
        sub="hashbrown-remove",
        op_kind="remove_entry",
        kv_desc="(u32, Vec<(Vector2D<f64>, f64)>) / (u32, Vec<u32>) / (u32, Vec<Box<dyn FnMut(&mut GraphwarGameStateManager)>>) [ICF-shared 32B (u32, Vec<T>)]",
        elem_size=32,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::raw::RawTable<(u32, alloc::vec::Vec<(vector2d::Vector2D<f64>, f64)>)>>"
            "::remove_entry::<hashbrown::map::equivalent_key<u32, u32, "
            "alloc::vec::Vec<(vector2d::Vector2D<f64>, f64)>>::{closure#0}>",
            "<hashbrown::raw::RawTable<(u32, alloc::vec::Vec<u32>)>>::remove_entry::"
            "<hashbrown::map::equivalent_key<u32, u32, alloc::vec::Vec<u32>>::{closure#0}>",
            "<hashbrown::raw::RawTable<(u32, alloc::vec::Vec<alloc::boxed::Box<dyn for<'a> "
            "core::ops::function::FnMut<(&'a mut "
            "graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager,), "
            "Output = ()>>>)>>::remove_entry::<hashbrown::map::equivalent_key<u32, u32, "
            "alloc::vec::Vec<alloc::boxed::Box<dyn for<'a> core::ops::function::FnMut<(&'a mut "
            "graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager,), "
            "Output = ()>>>>::{closure#0}>",
        ),
        macos_x86_addr=0xA56B0,
        android_icf_addrs=(0x3C6620,),
        call_sites=(
            (0x3F1D80, 0x3F1D30, "GraphwarObstacleManager::handle_tick_event(pending_destroy)"),
            (0x454070, 0x454020, "GraphwarLifeManager::handle_tick_event(pending_deaths)"),
            (0x470896, 0x470840, "GraphwarGameStateManager::handle_tick(pending_tick_triggers)"),
        ),
    ),
    TargetSpec(
        idx="173",
        addr=0x486890,
        fde_end=0x486990,
        sub="hashbrown-remove",
        op_kind="remove_entry",
        kv_desc="(u32, GraphwarTeam) / (u32, bool) [ICF-shared 8B (u32, 1B {0,1})]",
        elem_size=8,
        elem_align=4,
        macos_symbols=(
            "<hashbrown::raw::RawTable<(u32, graphwarrust::graphwar_team_manager::GraphwarTeam)>>"
            "::remove_entry::<hashbrown::map::equivalent_key<u32, u32, "
            "graphwarrust::graphwar_team_manager::GraphwarTeam>::{closure#0}>",
            "<hashbrown::raw::RawTable<(u32, bool)>>::remove_entry::"
            "<hashbrown::map::equivalent_key<u32, u32, bool>::{closure#0}>",
        ),
        macos_x86_addr=0xA5A90,
        android_icf_addrs=(0x3C63E8,),
        call_sites=(
            (0x3C19F9, 0x3C1980, "GraphwarTeamManager::remove_from_team(teams)"),
            (0x4544AE, 0x454420, "GraphwarLifeManager::handle_entity_removed_event(alive)"),
        ),
    ),
    TargetSpec(
        idx="174",
        addr=0x486990,
        fde_end=0x486AB8,
        sub="hashbrown-remove",
        op_kind="remove_entry",
        kv_desc="(u32, String)",
        elem_size=32,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::raw::RawTable<(u32, alloc::string::String)>>::remove_entry::"
            "<hashbrown::map::equivalent_key<u32, u32, alloc::string::String>::{closure#0}>",
        ),
        macos_x86_addr=0xA6180,
        android_icf_addrs=(),
        call_sites=(
            (0x469270, 0x469220, "GraphwarGraphicsManager::handle_entity_removed_event(skins)"),
            (0x4692B7, 0x469220, "GraphwarGraphicsManager::handle_entity_removed_event(faces)"),
            (0x469304, 0x469220, "GraphwarGraphicsManager::handle_entity_removed_event(hats)"),
            (0x519076, 0x519030, "GraphwarNameManager::handle_entity_removed_event(names)"),
        ),
    ),
    TargetSpec(
        idx="175",
        addr=0x486F20,
        fde_end=0x48705C,
        sub="hashbrown-remove",
        op_kind="remove_entry",
        kv_desc="(u32, TurnHolder)",
        elem_size=40,
        elem_align=8,
        macos_symbols=(
            "<hashbrown::raw::RawTable<(u32, graphwarrust::graphwar_turn_manager::TurnHolder)>>"
            "::remove_entry::<hashbrown::map::equivalent_key<u32, u32, "
            "graphwarrust::graphwar_turn_manager::TurnHolder>::{closure#0}>",
        ),
        macos_x86_addr=0xA5B90,
        android_icf_addrs=(),
        call_sites=(
            (0x463611, 0x463580, "GraphwarTurnManager::handle_entity_removed_event(players)"),
            (0x463AAA, 0x4638F0, "GraphwarTurnManager::set_turn(players)"),
            (0x464330, 0x463DA0, "GraphwarTurnManager::next_turn(players)"),
        ),
    ),
)

ASSIGNED_IDXS = (
    "063", "064", "065", "066", "067", "068", "069", "070", "071", "072", "073", "074",
    "164", "165", "166", "167", "168", "169", "171", "172", "173", "174", "175",
)
ASSIGNED_ADDRS = (
    0x43DC10, 0x43DFC0, 0x43E180, 0x43E500, 0x43E770, 0x43E930, 0x43EB20, 0x43EF70,
    0x43F7C0, 0x43FB50, 0x43FD40, 0x43FEE0, 0x484270, 0x4845D0, 0x484840, 0x484940,
    0x484A80, 0x484BC0, 0x4856A0, 0x4863A0, 0x486890, 0x486990, 0x486F20,
)


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise ValueError(msg)


def _rip_targets(insns) -> list[tuple[int, str, int]]:
    out = []
    for ins in insns:
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                out.append((ins.address, ins.mnemonic, ins.address + ins.size + op.mem.disp))
    return out


def _verify_siphash_callee(ctx: ap.Ctx, md: Cs, fn_va: int, checked: set[int]) -> None:
    if fn_va in checked:
        return
    ext = ctx.fde_extent(fn_va)
    _require(ext is not None and ext[0] == fn_va, f"hash_one {fn_va:#x}: bad FDE {ext}")
    insns = list(md.disasm(ctx.read(ext[0], ext[1] - ext[0]), ext[0]))
    rips = {slot for _, mn, slot in _rip_targets(insns) if mn == "pxor"}
    _require(
        SIPHASH_EVEN_RODATA in rips and SIPHASH_ODD_RODATA in rips,
        f"hash_one {fn_va:#x}: missing SipHash-1-3 .rodata vector constants",
    )
    _require(
        ctx.read(SIPHASH_EVEN_RODATA, 16)
        == struct.pack("<QQ", 0x736F6D6570736575, 0x6C7967656E657261),
        "corrupt SipHash even constant",
    )
    _require(
        ctx.read(SIPHASH_ODD_RODATA, 16)
        == struct.pack("<QQ", 0x646F72616E646F6D, 0x7465646279746573),
        "corrupt SipHash odd constant",
    )
    checked.add(fn_va)


def _verify_stride_in_insns(insns, stride: int, label: str, *, require_key_disp: bool = True) -> None:
    """Confirm the exact SwissTable element byte stride appears in bucket scaling (and key disp when probed)."""
    neg_stride = f"- {stride}]" if stride < 10 else f"- 0x{stride:x}]"
    has_key_disp = (not require_key_disp) or any(
        neg_stride in ins.op_str
        for ins in insns
        if ins.mnemonic in ("cmp", "mov", "movups", "movdqu", "lea")
    )
    if stride == 8:
        has_scale = any("*8" in ins.op_str or (ins.mnemonic == "shl" and ", 3" in ins.op_str) for ins in insns)
    elif stride == 12:
        has_scale = any("+ r" in ins.op_str and "*2]" in ins.op_str for ins in insns) and any("*4 - 0xc]" in ins.op_str for ins in insns)
    elif stride == 24:
        has_scale = any("+ r" in ins.op_str and "*2]" in ins.op_str for ins in insns) and any("*8" in ins.op_str for ins in insns)
    elif stride == 32:
        has_scale = any(ins.mnemonic == "shl" and ins.op_str.endswith(", 5") for ins in insns)
    elif stride == 40:
        has_scale = any("*4]" in ins.op_str for ins in insns) and any("*8 - 0x28]" in ins.op_str for ins in insns)
    elif stride == 48:
        has_scale = any("*2]" in ins.op_str for ins in insns) and any(ins.mnemonic == "shl" and ins.op_str.endswith(", 4") for ins in insns)
    else:
        has_scale = any(ins.mnemonic == "imul" and ins.op_str.endswith(f", 0x{stride:x}") for ins in insns)
    _require(has_key_disp and has_scale, f"{label}: failed stride={stride} ({stride:#x}) check")


def _verify_insert_or_entry(ctx: ap.Ctx, md: Cs, spec: TargetSpec, checked_hashes: set[int]) -> str:
    insns = list(md.disasm(ctx.read(spec.addr, spec.fde_end - spec.addr), spec.addr))
    _require(insns and insns[-1].address + insns[-1].size == spec.fde_end, f"{spec.addr:#x}: incomplete decode")

    # 1. Verify SipHash-1-3 hash_one call
    _verify_siphash_callee(ctx, md, spec.hash_fn, checked_hashes)
    direct_calls = [
        int(i.op_str, 16)
        for i in insns
        if i.mnemonic == "call" and i.op_str.startswith("0x")
    ]
    _require(spec.hash_fn in direct_calls, f"{spec.addr:#x}: missing hash_one call {spec.hash_fn:#x}")

    # 2. Verify SwissTable h2 shift (shr 0x39) and SIMD ctrl-byte probe (pcmpeqb + pmovmskb)
    mnemonics = [i.mnemonic for i in insns]
    _require(
        any(i.mnemonic == "shr" and i.op_str.endswith(", 0x39") for i in insns),
        f"{spec.addr:#x}: missing h2 shr 0x39",
    )
    _require(
        "pcmpeqb" in mnemonics and "pmovmskb" in mnemonics and "tzcnt" in mnemonics,
        f"{spec.addr:#x}: missing SwissTable SIMD probe ops",
    )

    # 3. Verify exact element stride (and 24-bit RGB mask on GraphwarColor)
    _verify_stride_in_insns(insns, spec.elem_size, f"{spec.idx}@{spec.addr:#x}")
    if spec.idx == "067":
        _require(
            any(i.mnemonic == "and" and i.op_str.endswith(", 0xffffff") for i in insns),
            f"{spec.addr:#x}: expected 24-bit RGB GraphwarColor mask 0xffffff",
        )

    # 4. Verify GOT call to RawTable::reserve_rehash and verify reserve_rehash itself
    rip_calls = [(pc, slot) for pc, mn, slot in _rip_targets(insns) if mn == "call"]
    rehash_slots = [slot for _, slot in rip_calls if slot == spec.rehash_slot]
    _require(
        len(rehash_slots) == 1 and ctx.rel.get(spec.rehash_slot) == spec.rehash_fn,
        f"{spec.addr:#x}: expected GOT rehash slot {spec.rehash_slot:#x} -> {spec.rehash_fn:#x}",
    )
    rext = ctx.fde_extent(spec.rehash_fn)
    _require(rext is not None and rext[0] == spec.rehash_fn, f"rehash {spec.rehash_fn:#x}: bad FDE")
    r_insns = list(md.disasm(ctx.read(rext[0], rext[1] - rext[0]), rext[0]))
    _require(
        any(i.mnemonic == "pmovmskb" for i in r_insns)
        and any(i.mnemonic == "shr" and i.op_str.endswith(", 0x39") for i in r_insns),
        f"rehash {spec.rehash_fn:#x}: missing SwissTable rehash signature",
    )

    # 5. Distinguish rustc_entry vs insert + unwind cleanup
    rips_all = {slot for _, _, slot in _rip_targets(insns)}
    if spec.op_kind == "rustc_entry":
        _require(
            any(i.mnemonic == "mov" and i.op_str == "word ptr [rbx], 2" for i in insns)
            and INSERT_DELTA_RODATA not in rips_all,
            f"{spec.addr:#x}: expected rustc_entry Occupied discriminant write",
        )
        op_note = "HashMap::rustc_entry (Occupied tag=2 / Vacant 48B sret)"
    else:
        _require(
            INSERT_DELTA_RODATA in rips_all and "psubq" in mnemonics,
            f"{spec.addr:#x}: expected HashMap::insert growth_left/items SIMD update",
        )
        if spec.unwind_drop_fn == DEALLOC_FN:
            _require(
                any(slot == DEALLOC_SLOT and ctx.rel.get(slot) == DEALLOC_FN for _, slot in rip_calls),
                f"{spec.addr:#x}: missing String unwind __rust_dealloc",
            )
        elif spec.unwind_drop_fn:
            _require(
                spec.unwind_drop_fn in direct_calls,
                f"{spec.addr:#x}: missing value unwind drop helper {spec.unwind_drop_fn:#x}",
            )
            uext = ctx.fde_extent(spec.unwind_drop_fn)
            _require(uext is not None and uext[0] == spec.unwind_drop_fn, f"bad unwind helper {spec.unwind_drop_fn:#x}")
            uins = list(md.disasm(ctx.read(uext[0], uext[1] - uext[0]), uext[0]))
            uops = [f"{i.mnemonic} {i.op_str}" for i in uins]
            if spec.unwind_drop_fn == 0x43BDC0:
                _require("call rax" in uops and any("[r14 + 8]" in o for o in uops) and any("[r14 + 0x10]" in o for o in uops),
                         "0x43bdc0 Box<dyn FnMut> drop layout mismatch")
            elif spec.unwind_drop_fn == 0x43CDA0:
                _require("shl rsi, 4" in uops and any("[rbx + 0x38]" in o for o in uops),
                         "0x43cda0 SoldierBotData drop layout mismatch")
            elif spec.unwind_drop_fn == 0x41D2E0:
                _require("call 0x405d20" in uops and any("[rdi + 8]" in o for o in uops),
                         "0x41d2e0 Gd<Texture2D> drop layout mismatch")
        op_note = "HashMap::insert"

    # 6. If TextureLoader caller, verify exact .rodata SVG paths loaded right before each call site
    if spec.texture_rodata:
        tl_st, tl_en = ctx.fde_extent(0x4C9190)
        tl_insns = list(md.disasm(ctx.read(tl_st, tl_en - tl_st), tl_st))
        idx_by_pc = {i.address: idx for idx, i in enumerate(tl_insns)}
        _require(len(spec.texture_rodata) == len(spec.call_sites), f"{spec.addr:#x}: rodata/callsite mismatch")
        for (site_va, _, _), (str_va, expected_svg) in zip(spec.call_sites, spec.texture_rodata):
            _require(ctx.read(str_va, len(expected_svg)) == expected_svg, f"{str_va:#x}: SVG mismatch")
            ci = idx_by_pc[site_va]
            window = tl_insns[max(0, ci - 12):ci]
            win_rips = {slot for _, _, slot in _rip_targets(window)}
            _require(str_va in win_rips, f"{site_va:#x}: expected {expected_svg!r} @ {str_va:#x}")

    extra = ""
    if spec.texture_rodata:
        svgs = ",".join(s.decode("ascii").replace("res://", "") for _, s in spec.texture_rodata)
        extra = f"; TextureLoader SVGs=[{svgs}]"
    elif spec.unwind_drop_fn:
        extra = f"; unwind_drop={spec.unwind_drop_fn:#x}"

    return (
        f"FDE {spec.addr:#x}..{spec.fde_end:#x} (sz={spec.fde_end - spec.addr:#x}); "
        f"{op_note} for {spec.kv_desc} (stride={spec.elem_size}B/{spec.elem_size:#x}, align={spec.elem_align}B); "
        f"SipHash-1-3 hash_one={spec.hash_fn:#x}, shr 0x39 + pcmpeqb/pmovmskb probe, "
        f"GOT[{spec.rehash_slot:#x}]->reserve_rehash={spec.rehash_fn:#x}{extra}"
    )


def _verify_drop(ctx: ap.Ctx, md: Cs, spec: TargetSpec) -> str:
    insns = list(md.disasm(ctx.read(spec.addr, spec.fde_end - spec.addr), spec.addr))
    _require(insns and insns[-1].address + insns[-1].size == spec.fde_end, f"{spec.addr:#x}: incomplete decode")

    # 1. Verify bucket_mask [rdi + 8] guard and 16-byte aligned table __rust_dealloc tail-jump
    _require(
        any(i.mnemonic == "mov" and "[rdi + 8]" in i.op_str for i in insns[:12]),
        f"{spec.addr:#x}: missing RawTable bucket_mask [rdi + 8] load",
    )
    rip_jmps = [slot for _, mn, slot in _rip_targets(insns) if mn == "jmp"]
    _require(
        DEALLOC_SLOT in rip_jmps and ctx.rel.get(DEALLOC_SLOT) == DEALLOC_FN,
        f"{spec.addr:#x}: missing tail-jmp to __rust_dealloc via GOT[{DEALLOC_SLOT:#x}]",
    )
    _require(
        any(i.mnemonic == "mov" and i.op_str == "edx, 0x10" for i in insns),
        f"{spec.addr:#x}: missing 16-byte table dealloc alignment (mov edx, 0x10)",
    )

    mnemonics = [i.mnemonic for i in insns]
    if spec.drop_kind == "copy32":
        _require(
            "pmovmskb" not in mnemonics
            and any(i.mnemonic == "shl" and i.op_str.endswith(", 5") for i in insns)
            and any(i.mnemonic == "add" and i.op_str.endswith(", 0x31") for i in insns),
            f"{spec.addr:#x}: expected Copy 32B fast-path (33*mask+0x31, no pmovmskb loop)",
        )
        drop_note = "Copy 32B fast-path (no element drop loop; dealloc size=33*mask+0x31, align=16)"
    else:
        group_step = 16 * spec.elem_size
        _require(
            "pmovmskb" in mnemonics
            and "tzcnt" in mnemonics
            and any(i.mnemonic == "mov" and "[rdi + 0x18]" in i.op_str for i in insns[:20])
            and any(i.mnemonic == "add" and f"-0x{group_step:x}" in i.op_str for i in insns),
            f"{spec.addr:#x}: missing RawTable SIMD live-bucket scan with group_step=-0x{group_step:x}",
        )
        _verify_stride_in_insns(
            insns,
            spec.elem_size,
            f"{spec.idx}@{spec.addr:#x}",
            require_key_disp=(spec.drop_kind == "level_data"),
        )

        if spec.drop_kind == "box_fn_vec":
            _require(
                any(i.mnemonic == "call" and i.op_str == "0x3c8590" for i in insns)
                and any(i.mnemonic == "shl" and i.op_str == "rsi, 4" for i in insns)
                and any(i.mnemonic == "mov" and i.op_str == "edx, 8" for i in insns),
                f"{spec.addr:#x}: expected drop_in_place<[Box<dyn FnMut>]> 0x3c8590 + Vec buffer free",
            )
            drop_note = "calls 0x3c8590 (drop slice of 16B fat-ptr Box<dyn FnMut>) + Vec dealloc (cap<<4, align=8)"
        elif spec.drop_kind == "u32_vec":
            _require(
                any(i.mnemonic == "shl" and i.op_str == "rsi, 2" for i in insns)
                and any(i.mnemonic == "mov" and i.op_str == "edx, 4" for i in insns),
                f"{spec.addr:#x}: expected Vec<u32> buffer dealloc (cap<<2, align=4)",
            )
            drop_note = "frees Vec<u32> buffer per bucket (cap@[..-0x18]<<2, ptr@[..-0x10], align=4)"
        elif spec.drop_kind == "string_val":
            _require(
                any(i.mnemonic == "mov" and i.op_str == "edx, 1" for i in insns)
                and not any(i.mnemonic == "shl" and i.op_str.startswith("rsi,") for i in insns),
                f"{spec.addr:#x}: expected String buffer dealloc (cap, align=1)",
            )
            drop_note = "frees String buffer per bucket (cap@[..-0x18], ptr@[..-0x10], align=1)"
        elif spec.drop_kind == "box_fn":
            _require(
                any(i.mnemonic == "call" and i.op_str == "rax" for i in insns)
                and any("[rbx + 8]" in i.op_str for i in insns)
                and any("[rbx + 0x10]" in i.op_str for i in insns),
                f"{spec.addr:#x}: expected Box<dyn FnMut> vtable[0] drop + layout dealloc",
            )
            drop_note = "invokes Box<dyn FnMut> vtable+0 drop + deallocs (size=[vt+8], align=[vt+0x10])"
        elif spec.drop_kind == "level_data":
            align1_count = sum(1 for i in insns if i.mnemonic == "mov" and i.op_str == "edx, 1")
            _require(
                align1_count == 3
                and any("- 0x58]" in i.op_str for i in insns)
                and any("- 0x40]" in i.op_str for i in insns)
                and any("- 0x28]" in i.op_str for i in insns),
                f"{spec.addr:#x}: expected 3 String deallocs (key@-0x58, title@-0x40, desc@-0x28)",
            )
            drop_note = "frees 3 Strings per 88B bucket (key@-0x58, LevelData.title@-0x40, description@-0x28, align=1)"
        elif spec.drop_kind == "game_info":
            _require(
                any("- 0x48]" in i.op_str for i in insns)
                and any("- 0x40]" in i.op_str for i in insns)
                and any(i.mnemonic == "mov" and i.op_str == "edx, 1" for i in insns),
                f"{spec.addr:#x}: expected GameInfo.name String dealloc at -0x48",
            )
            drop_note = "frees GameInfo.name String@-0x48 (after 32B Copy SocketAddr@-0x68, align=1)"
        else:
            raise AssertionError(f"unhandled drop_kind={spec.drop_kind}")

    return (
        f"FDE {spec.addr:#x}..{spec.fde_end:#x} (sz={spec.fde_end - spec.addr:#x}); "
        f"<RawTable as Drop>::drop for {spec.kv_desc} (stride={spec.elem_size}B/{spec.elem_size:#x}, align={spec.elem_align}B); "
        f"{drop_note}; frees table via GOT[{DEALLOC_SLOT:#x}]->__rust_dealloc={DEALLOC_FN:#x}"
    )


def _verify_remove_entry(ctx: ap.Ctx, md: Cs, spec: TargetSpec) -> str:
    insns = list(md.disasm(ctx.read(spec.addr, spec.fde_end - spec.addr), spec.addr))
    _require(insns and insns[-1].address + insns[-1].size == spec.fde_end, f"{spec.addr:#x}: incomplete decode")

    # 1. Must be a pure leaf function
    _require(
        not any(i.mnemonic == "call" for i in insns),
        f"{spec.addr:#x}: expected leaf RawTable::remove_entry with 0 calls",
    )

    # 2. Verify h2 shr 0x39, SIMD pcmpeqb/pmovmskb probe, and bsr+tzcnt EMPTY(0xff)/DELETED(0x80) tombstone logic
    mnemonics = [i.mnemonic for i in insns]
    _require(
        any(i.mnemonic == "shr" and i.op_str.endswith(", 0x39") for i in insns)
        and "pcmpeqb" in mnemonics
        and "pmovmskb" in mnemonics
        and "bsr" in mnemonics
        and "tzcnt" in mnemonics
        and any(i.mnemonic == "mov" and i.op_str.endswith(", 0x80") for i in insns)
        and any(i.mnemonic == "mov" and i.op_str.endswith(", 0xff") for i in insns)
        and any(i.mnemonic == "inc" and "+ 0x10]" in i.op_str for i in insns)
        and any(i.mnemonic == "dec" and "+ 0x18]" in i.op_str for i in insns),
        f"{spec.addr:#x}: missing SwissTable RawTable::remove_entry tombstone/items instructions",
    )

    # 3. Verify exact element stride & return niche
    _verify_stride_in_insns(insns, spec.elem_size, f"{spec.idx}@{spec.addr:#x}")
    if spec.elem_size == 8:
        _require(
            any(i.mnemonic == "mov" and i.op_str == "dl, 2" for i in insns),
            f"{spec.addr:#x}: expected 1-byte {{0,1}} Option niche dl=2",
        )
        ret_note = "returns Option<(u32, 1B)> in (eax, dl) with None niche dl=2"
    elif spec.elem_size == 40:
        _require(
            any("0xcccccccccccccccd" in i.op_str for i in insns)
            and any("0x8000000000000000" in i.op_str for i in insns),
            f"{spec.addr:#x}: expected /5 magic 0xcccccccccccccccd and Vec-cap None niche",
        )
        ret_note = "bucket_index /5 magic 0xcccccccccccccccd + 40B sret (None niche cap@+8=1<<63)"
    else:
        _require(
            any("0x8000000000000000" in i.op_str for i in insns),
            f"{spec.addr:#x}: expected 32B sret Vec/String-cap None niche",
        )
        ret_note = "32B sret Option<(u32, V)> (None niche cap@+8=1<<63)"

    return (
        f"FDE {spec.addr:#x}..{spec.fde_end:#x} (sz={spec.fde_end - spec.addr:#x}); "
        f"leaf RawTable::remove_entry for {spec.kv_desc} (stride={spec.elem_size}B/{spec.elem_size:#x}, align={spec.elem_align}B); "
        f"shr 0x39 + pcmpeqb/pmovmskb probe, bsr+tzcnt neighbor check (0x80 DELETED vs 0xff EMPTY + growth_left++/items--), {ret_note}"
    )


def _verify_cross_platform(
    ctx: ap.Ctx,
    md: Cs,
    caller_locs: dict[int, str],
    specs: tuple[TargetSpec, ...] = SPECS,
) -> tuple[dict[str, tuple[int, int, float]], dict[int, list[str]]]:
    """Verify macOS (x86_64 + arm64) Rust v0 symbols, Linux-vs-macOS mnemonic parity,
    macOS caller-to-callee & SVG binding (A2), and Android .symtab."""
    _require(MACOS_DYLIB.is_file(), f"missing macOS reference dylib: {MACOS_DYLIB}")
    _require(ANDROID_SO.is_file(), f"missing Android reference ELF: {ANDROID_SO}")

    fat = ms.slices(MACOS_DYLIB)
    mac_x86 = ms.Mach("x86_64", fat["x86_64"], extra_crates=(b"hashbrown", b"std", b"core", b"alloc"))
    mac_arm = ms.Mach("arm64", fat["arm64"], extra_crates=(b"hashbrown", b"std", b"core", b"alloc"))

    # Reverse map macOS x86_64 address -> all symbols at that address
    x86_addr_to_syms: dict[int, list[str]] = {}
    x86_addr_to_all: dict[int, list[str]] = {}
    for sym, addrs in mac_x86.names.items():
        for a in addrs:
            x86_addr_to_all.setdefault(a, []).append(sym)
            if sym.startswith("<hashbrown::"):
                x86_addr_to_syms.setdefault(a, []).append(sym)

    # Direct call/jmp scan of macOS x86_64 slice to extract live callers of each spec.macos_x86_addr (A2)
    want_mac = {s.macos_x86_addr for s in specs}
    mac_callers: dict[int, set[int]] = {w: set() for w in want_mac}
    mstarts = mac_x86.starts
    mdata = mac_x86.data
    mlen = len(mdata)
    for m in re.finditer(rb"[\xe8\xe9]", mdata):
        off = m.start()
        if off + 5 <= mlen:
            dst = off + 5 + struct.unpack_from("<i", mdata, off + 1)[0]
            if dst in mac_callers:
                k = bisect.bisect_right(mstarts, off) - 1
                if k >= 0:
                    mac_callers[dst].add(mstarts[k])

    mac_summary: dict[str, tuple[int, int, float]] = {}
    seen_non_icf_x86: set[int] = set()
    svg_to_key = {
        b"res://turns_": "graphwar_turn_manager::TurnMode",
        b"res://axis_option_": "graphwar_mode_manager::AxisMode",
        b"res://view_": "graphwar_play_screen_control::ViewFunctionMode",
        b"res://turn_30s": "graphwar_mode_manager::TimeMode",
    }
    for spec in specs:
        x86_set = set()
        arm_set = set()
        for sym in spec.macos_symbols:
            _require(sym in mac_x86.names, f"idx {spec.idx}: missing macOS x86_64 symbol {sym}")
            _require(sym in mac_arm.names, f"idx {spec.idx}: missing macOS arm64 symbol {sym}")
            x86_set |= mac_x86.names[sym]
            arm_set |= mac_arm.names[sym]
            if spec.op_kind == "rustc_entry":
                _require(sym.endswith("::rustc_entry"), f"idx {spec.idx}: op_kind=rustc_entry mismatches {sym}")
            elif spec.op_kind == "insert":
                _require(sym.endswith("::insert"), f"idx {spec.idx}: op_kind=insert mismatches {sym}")
            elif spec.op_kind == "drop":
                _require(sym.endswith("as core::ops::drop::Drop>::drop"), f"idx {spec.idx}: op_kind=drop mismatches {sym}")
            elif spec.op_kind == "remove_entry":
                _require("::remove_entry::" in sym, f"idx {spec.idx}: op_kind=remove_entry mismatches {sym}")
        _require(
            x86_set == {spec.macos_x86_addr},
            f"idx {spec.idx}: expected macOS x86_64 addr {spec.macos_x86_addr:#x}, got {x86_set}",
        )
        _require(len(arm_set) == 1, f"idx {spec.idx}: expected 1 folded/unique macOS arm64 addr, got {arm_set}")
        # Confirm NO unlisted hashbrown symbol shares this macOS x86_64 address!
        all_at_addr = sorted(x86_addr_to_syms.get(spec.macos_x86_addr, ()))
        _require(
            all_at_addr == sorted(spec.macos_symbols),
            f"idx {spec.idx}: macOS x86_64 {spec.macos_x86_addr:#x} has extra symbols: {all_at_addr}",
        )
        _require(spec.macos_x86_addr not in seen_non_icf_x86, f"duplicate macOS x86_64 addr {spec.macos_x86_addr:#x}")
        seen_non_icf_x86.add(spec.macos_x86_addr)
        lin_mn = [i.mnemonic for i in md.disasm(ctx.read(spec.addr, spec.fde_end - spec.addr), spec.addr) if i.mnemonic != "int3"]
        mac_mn = [i.mnemonic for i in md.disasm(mac_x86.span(spec.macos_x86_addr), spec.macos_x86_addr) if i.mnemonic != "int3"]
        r_mac = difflib.SequenceMatcher(None, lin_mn, mac_mn, autojunk=False).ratio()
        _require(r_mac >= 0.70, f"idx {spec.idx}: Linux-vs-macOS mnemonic ratio {r_mac:.3f} < 0.70")

        # Bind macOS caller symbols directly to Linux verified caller modules (prevents identical-body swaps like #172<->#174)
        mac_caller_syms = [nm for ca in mac_callers[spec.macos_x86_addr] for nm in x86_addr_to_all.get(ca, ())]
        _require(bool(mac_caller_syms), f"idx {spec.idx}: 0 macOS callers for {spec.macos_x86_addr:#x}")
        linux_caller_mods = {
            caller_locs[cfn].removeprefix("src/").removesuffix(".rs")
            for _, cfn, _ in spec.call_sites
            if cfn in caller_locs
        }
        if spec.op_kind != "drop":
            for mod in sorted(linux_caller_mods):
                _require(
                    any(f"graphwarrust::{mod}::" in nm for nm in mac_caller_syms),
                    f"idx {spec.idx}: macOS {spec.macos_x86_addr:#x} callers lack Linux caller module {mod!r} "
                    f"(mac_callers={mac_caller_syms[:5]})",
                )
        else:
            # For RawTable::drop, bind drop_kind directly to value layout in macos_symbols AND
            # check that macOS callers include the owning Linux manager/struct type(s).
            drop_tok = {
                "box_fn_vec": ("GraphwarGameStateManager",),
                "u32_vec": ("(u32, alloc::vec::Vec<u32>)",),
                "string_val": ("(u32, alloc::string::String)",),
                "copy32": ("EffectState", "PosDef"),
                "box_fn": ("GraphwarEvent",),
                "level_data": ("LevelData",),
                "game_info": ("SocketAddr", "GameInfo"),
            }[spec.drop_kind]
            joined_syms = " | ".join(spec.macos_symbols)
            for tok in drop_tok:
                _require(
                    tok in joined_syms,
                    f"idx {spec.idx}: drop_kind={spec.drop_kind} mismatches macos_symbols {spec.macos_symbols}",
                )
            # Every Linux caller label's owner struct (before '::' or inside '<...>') must intersect macOS callers
            owner_types = set(re.findall(r"(Graphwar[A-Za-z0-9]+)", " ".join(lbl for _, _, lbl in spec.call_sites)))
            _require(
                any(ot in nm for ot in owner_types for nm in mac_caller_syms),
                f"idx {spec.idx}: macOS drop {spec.macos_x86_addr:#x} callers disjoint from Linux owners {sorted(owner_types)}",
            )
        # Bind TextureLoader SVG prefixes directly to key type (prevents identical-body swaps like #068<->#072, #071<->#074)
        if spec.texture_rodata:
            _require(
                any("graphwar_texture_loader::GraphwarTextureLoader" in nm for nm in mac_caller_syms),
                f"idx {spec.idx}: macOS {spec.macos_x86_addr:#x} not called by GraphwarTextureLoader",
            )
            first_svg = spec.texture_rodata[0][1]
            matched_key = next((k for pfx, k in svg_to_key.items() if first_svg.startswith(pfx)), None)
            _require(
                matched_key is not None and any(matched_key in sym for sym in spec.macos_symbols),
                f"idx {spec.idx}: SVG {first_svg!r} expects key {matched_key!r}, got {spec.macos_symbols}",
            )
        mac_summary[spec.idx] = (spec.macos_x86_addr, next(iter(arm_set)), r_mac)

    # Verify Android 2.0.60 SHA256 & .symtab hashbrown ICF counts
    android_sha = hashlib.sha256(ANDROID_SO.read_bytes()).hexdigest()
    _require(android_sha == ANDROID_SHA256, f"unexpected Android SHA256: {android_sha}")
    nm_out = subprocess.check_output(["nm", "-nSC", str(ANDROID_SO)], text=True)
    android_by_addr: dict[int, list[str]] = {}
    for line in nm_out.splitlines():
        parts = line.split(maxsplit=3)
        if len(parts) == 4 and parts[2] in ("t", "T"):
            va = int(parts[0], 16)
            dem = re.sub(r"::h[0-9a-f]{16}$", "", parts[3])
            android_by_addr.setdefault(va, []).append(dem)

    for spec in specs:
        for ava in spec.android_icf_addrs:
            syms_here = android_by_addr.get(ava, [])
            _require(
                len(syms_here) == len(spec.macos_symbols),
                f"idx {spec.idx}: Android {ava:#x} expected {len(spec.macos_symbols)} ICF symbols, got {syms_here}",
            )

    return mac_summary, android_by_addr


def _verify_closed_callers(
    ctx: ap.Ctx,
    spec: TargetSpec,
    direct: dict[int, list[int]],
    rips: dict[int, list[int]],
    imms: dict[int, list[int]],
    rel_rev: dict[int, list[int]],
) -> None:
    """Verify exact closed-set direct callers + 0 indirect GOT/vtable/tail refs for `spec`."""
    actual_direct = sorted(direct.get(spec.addr, ()))
    expected_direct = sorted(site for site, _, _ in spec.call_sites)
    _require(
        actual_direct == expected_direct,
        f"idx {spec.idx} ({spec.addr:#x}): direct callers {list(map(hex, actual_direct))} != {list(map(hex, expected_direct))}",
    )
    _require(
        not rel_rev.get(spec.addr) and not rips.get(spec.addr) and not imms.get(spec.addr),
        f"idx {spec.idx} ({spec.addr:#x}): unexpected indirect/tail reference",
    )
    for site, expected_owner, _ in spec.call_sites:
        actual_owner = ctx.owner(site)
        _require(
            actual_owner == expected_owner,
            f"idx {spec.idx} site {site:#x}: owner {actual_owner:#x} != {expected_owner:#x}",
        )


def build_rows() -> list[dict[str, str]]:
    """Run all independent binary & cross-platform checks and construct the 23 TSV rows."""
    _require(
        tuple(s.idx for s in SPECS) == ASSIGNED_IDXS,
        "SPECS idx list does not match exact assigned 23 indices",
    )
    _require(
        tuple(s.addr for s in SPECS) == ASSIGNED_ADDRS,
        "SPECS addr list does not match exact assigned 23 addresses",
    )
    _require(LINUX_SO.is_file(), f"missing Linux reference ELF: {LINUX_SO}")
    linux_sha = hashlib.sha256(LINUX_SO.read_bytes()).hexdigest()
    _require(linux_sha == LINUX_SHA256, f"unexpected Linux SHA256: {linux_sha}")

    ctx = ap.Ctx(str(LINUX_SO))
    direct, rips, imms = ctx.index(cache=None)

    # Positive control for RIP-relative / GOT relocation scanning (AGENTS.md §4)
    _require(
        ctx.rel.get(0x9BAC98) == 0x3C2530 and 0x3C30C1 in rips.get(0x9BAC98, ()),
        "RIP/GOT scanner positive control 0x9bac98 -> 0x3c2530 failed",
    )

    rel_rev: dict[int, list[int]] = {}
    for slot, dest in ctx.rel.items():
        rel_rev.setdefault(dest, []).append(slot)

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True

    # Programmatic Linux caller panic::Location checks across all 35 callers with src/*.rs Locations
    _caller_loc_expect = {
        0x3C1980: "src/graphwar_team_manager.rs",
        0x3D38F0: "src/graphwar_event_handler.rs",
        0x3E2830: "src/graphwar_remote_event_handler.rs",
        0x3F1D30: "src/graphwar_obstacle_manager.rs",
        0x4500C0: "src/graphwar_game_server.rs",
        0x454020: "src/graphwar_life_manager.rs",
        0x454420: "src/graphwar_life_manager.rs",
        0x457790: "src/graphwar_lan_broadcaster_v6.rs",
        0x4588D0: "src/graphwar_server_broker_handler.rs",
        0x463580: "src/graphwar_turn_manager.rs",
        0x4638F0: "src/graphwar_turn_manager.rs",
        0x463DA0: "src/graphwar_turn_manager.rs",
        0x464D10: "src/graphwar_color_manager.rs",
        0x4661A0: "src/graphwar_level_generator.rs",
        0x467530: "src/graphwar_path_calculator.rs",
        0x468A50: "src/graphwar_graphics_manager.rs",
        0x468B60: "src/graphwar_graphics_manager.rs",
        0x468C70: "src/graphwar_graphics_manager.rs",
        0x469220: "src/graphwar_graphics_manager.rs",
        0x470840: "src/graphwar_game_state_manager.rs",
        0x4785F0: "src/graphwar_computer_player_manager.rs",
        0x4A0DB0: "src/graphwar_level_manager.rs",
        0x4A1CD0: "src/graphwar_level_manager.rs",
        0x4A4C80: "src/graphwar_level_manager.rs",
        0x4A5940: "src/graphwar_level_manager.rs",
        0x4A73B0: "src/graphwar_level_manager.rs",
        0x4A8320: "src/graphwar_level_manager.rs",
        0x4A9F00: "src/graphwar_level_manager.rs",
        0x4AAFC0: "src/graphwar_level_manager.rs",
        0x4ABF00: "src/graphwar_level_manager.rs",
        0x4ACE40: "src/graphwar_level_manager.rs",
        0x4F90B0: "src/graphwar_lan_vbox.rs",
        0x519030: "src/graphwar_name_manager.rs",
        0x519350: "src/graphwar_name_manager.rs",
        0x51EB90: "src/graphwar_function_evolutionator.rs",
    }
    for cfn, want_src in _caller_loc_expect.items():
        cext = ctx.fde_extent(cfn)
        _require(cext is not None, f"caller {cfn:#x}: missing FDE")
        cins = list(md.disasm(ctx.read(cext[0], cext[1] - cext[0]), cext[0]))
        locs = set()
        for _, mn, slot in _rip_targets(cins):
            if mn == "lea" and slot in ctx.rel:
                p = ctx.rel[slot]
                ln = struct.unpack_from("<Q", ctx.read(slot + 8, 8))[0]
                if 5 <= ln <= 120:
                    try:
                        s = ctx.read(p, ln).decode("ascii")
                        if s.endswith(".rs"):
                            locs.add(s)
                    except (UnicodeDecodeError, KeyError, ValueError):
                        pass
        _require(want_src in locs, f"caller {cfn:#x} expected Location {want_src}, got {sorted(locs)}")
    mac_summary, _ = _verify_cross_platform(ctx, md, _caller_loc_expect)
    checked_hashes: set[int] = set()
    rows: list[dict[str, str]] = []

    for spec in SPECS:
        # 1. Exact FDE boundary check
        ext = ctx.fde_extent(spec.addr)
        _require(
            ext == (spec.addr, spec.fde_end),
            f"idx {spec.idx} ({spec.addr:#x}): expected FDE {(spec.addr, spec.fde_end)}, got {ext}",
        )

        # 2. Closed-set caller verification (direct calls + 0 indirect GOT/vtable/tail refs)
        _verify_closed_callers(ctx, spec, direct, rips, imms, rel_rev)

        # 3. Verify vtable metadata for any drop-glue caller anchored via vtable
        vtable_notes = []
        for vt_va, drop_fn, expected_sz in spec.vtable_checks:
            _require(ctx.rel.get(vt_va) == drop_fn, f"vtable {vt_va:#x}: slot+0 != {drop_fn:#x}")
            sz, al = struct.unpack("<QQ", ctx.read(vt_va + 8, 16))
            _require(
                sz == expected_sz and al == 8,
                f"vtable {vt_va:#x}: (size,align)=({sz},{al}) != ({expected_sz},8)",
            )
            vtable_notes.append(f"vt {vt_va:#x}->drop {drop_fn:#x}(sz={sz})")

        # 4. Instruction-level operation & stride verification
        if spec.op_kind in ("rustc_entry", "insert"):
            dis_detail = _verify_insert_or_entry(ctx, md, spec, checked_hashes)
        elif spec.op_kind == "drop":
            dis_detail = _verify_drop(ctx, md, spec)
        elif spec.op_kind == "remove_entry":
            dis_detail = _verify_remove_entry(ctx, md, spec)
        else:
            raise AssertionError(f"unknown op_kind={spec.op_kind}")

        # 5. Format concise caller & cross-platform detail strings
        grouped_callers: dict[tuple[int, str], list[int]] = {}
        for site, fde_st, label in spec.call_sites:
            grouped_callers.setdefault((fde_st, label), []).append(site)
        caller_parts = [
            f"{label} [FDE {fde_st:#x}: {','.join(hex(s) for s in sites)}]"
            for (fde_st, label), sites in grouped_callers.items()
        ]
        owner_or_caller = "; ".join(caller_parts)

        mac_x86_va, mac_arm_va, mac_ratio = mac_summary[spec.idx]
        icf_n = len(spec.macos_symbols)
        mac_note = (
            f"macOS v0 sym x86_64={mac_x86_va:#x}(r={mac_ratio:.2f}), arm64={mac_arm_va:#x}"
            + (f" ({icf_n}-way ICF)" if icf_n > 1 else " (unique)")
        )
        and_note = (
            f"; Android arm64 ICF={','.join(hex(a) for a in spec.android_icf_addrs)}({icf_n}x)"
            if spec.android_icf_addrs
            else ""
        )
        vt_note = f"; {','.join(vtable_notes)}" if vtable_notes else ""
        evidence_detail = f"role={spec.sub}; {dis_detail}; callers={len(spec.call_sites)} closed-set{vt_note}; {mac_note}{and_note}"

        rows.append(
            {
                "idx": spec.idx,
                "addr": f"{spec.addr:#x}",
                "verdict": "resolved",
                "proposed_cls": "na:std-mono",
                "proposed_sub": "spec-hash",
                "concrete_symbol": " / ".join(spec.macos_symbols),
                "owner_or_caller": owner_or_caller,
                "evidence_grade": "观测",
                "evidence_detail": evidence_detail,
                "unresolved_reason": "-",
            }
        )

    _require(len(rows) == 23, f"expected 23 rows, built {len(rows)}")
    return rows


def render_tsv(rows: list[dict[str, str]]) -> str:
    lines = ["\t".join(TSV_HEADER)]
    for row in rows:
        vals = [row[col] for col in TSV_HEADER]
        _require(all("\t" not in v and "\n" not in v and v != "" for v in vals), f"bad cell in {row['idx']}")
        lines.append("\t".join(vals))
    return "\n".join(lines) + "\n"


def check_tsv(rows: list[dict[str, str]]) -> None:
    _require(OUT_TSV.is_file(), f"missing fixture TSV: {OUT_TSV}")
    expected_text = render_tsv(rows)
    actual_text = OUT_TSV.read_text(encoding="utf-8")
    _require(
        actual_text == expected_text,
        f"{OUT_TSV} is out of sync with programmatic binary verification (re-run with --write)",
    )
    with OUT_TSV.open(encoding="utf-8", newline="") as f:
        parsed = list(csv.DictReader(f, delimiter="\t"))
    _require(len(parsed) == 23, f"expected 23 TSV rows, parsed {len(parsed)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="Verify binary evidence and write TSV fixture")
    mode.add_argument("--check", action="store_true", help="Verify binary evidence and check TSV fixture")
    args = parser.parse_args()

    rows = build_rows()
    if args.write:
        OUT_TSV.write_text(render_tsv(rows), encoding="utf-8")
    else:
        check_tsv(rows)

    by_sub: dict[str, int] = {}
    for r in rows:
        by_sub[r["proposed_sub"]] = by_sub.get(r["proposed_sub"], 0) + 1
    resolved = sum(1 for r in rows if r["verdict"] == "resolved")
    unresolved = len(rows) - resolved
    print(
        f"audit194_g5_hashbrown: {len(rows)}/23 verified "
        f"(resolved={resolved}, unresolved={unresolved}; "
        + ", ".join(f"{k}={v}" for k, v in sorted(by_sub.items()))
        + ")"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
