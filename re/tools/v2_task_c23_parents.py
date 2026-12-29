#!/usr/bin/env python3
"""Independent binary verifier for Campaign v2 Task C2 + C3 (136 parent FDEs in P - H).

Verifies all 136 frozen parent FDEs (81 C2 inside Ghidra-13,263 + 55 C3: 36 inside
Ghidra-13,263 and 19 off-denominator `in_ghidra_13263=false`) directly against the
original shipping 2.0.60 binaries under `.reference/`:
  1. Linux x86-64 (`libgraphwarrust.so`, SHA-256 verified):
     - `.eh_frame` FDE bounds `[addr, fde_end)` and strict child-split interior proof
     - Live positive controls: GOT `0x9bac98 -> 0x3c2530` + `.text` RIP ref, and
       `panic::Location` `0x4ed670 -> src/math_function.rs`
     - Per-row live Capstone x86-64 disassembly, `.rela.dyn` GOT/vtable relocations,
       `__rust_dealloc` (`0x528070`) size/align checks (incl. register-cached indirect
       dealloc loops), 29B `Weak::drop` and 90B `Box<dyn _>` structural proofs,
       `.rodata` string & `AddrKind` jump-table decoding, exact CGU-clone instruction
       parity, and direct/GOT/LEA caller/callee verification.
  2. Cross-platform symbol corroboration (pure-Python binary string-table scan):
     - macOS x86-64 (`libgraphwarrust-x86_64.dylib`) Mach-O `LC_SYMTAB` string table
     - Android arm64 (`libgraphwarrust.so`) ELF64 `.strtab`
  3. Zero circularity (never reads any triage table or scratch workspace), zero `assert`
     statements (safe under `python -O`), and 8 built-in adversarial negative tests.

Usage:
    .reference/venv/bin/python re/tools/v2_task_c23_parents.py --write
    .reference/venv/bin/python re/tools/v2_task_c23_parents.py --check
    .reference/venv/bin/python -O re/tools/v2_task_c23_parents.py --check
"""
from __future__ import annotations

import argparse
import bisect
import collections
import csv
import hashlib
import re
import struct
import subprocess
import sys
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs

SCRIPT_DIR = Path(__file__).resolve().parent
RE_DIR = SCRIPT_DIR.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures" / "v2_task_c23_parents.tsv"

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
DEALLOC_VA = 0x528070
UNWIND_RESUME_VA = 0x94B340
POS_CTRL_GOT_SLOT = 0x9BAC98
POS_CTRL_GOT_VAL = 0x3C2530
POS_CTRL_LOC_FN = 0x4ED670

HEADER = [
    "addr", "fde_end", "fde_size", "subtask", "in_ghidra_13263", "child_splits",
    "category", "verdict", "proposed_cls", "proposed_sub", "inner_certainty",
    "concrete_symbol", "owner_or_caller", "evidence_grade", "evidence_detail",
    "unresolved_reason",
]

CAT_DEC = {
    "G": "independent-game-method", "C": "recovered-method-closure",
    "M": "generic-monomorphization", "W": "compiler-wrapper",
    "D": "macro-derive", "T": "std-or-third-party", "U": "unknown",
}
CLS_DEC = {
    "I": "implemented", "R": "real-missing", "S": "na:std-mono",
    "E": "na:gdext-glue", "O": "na:other", "U": "unknown",
}
CERT_DEC = {"u": "unique", "c": "closed-icf", "p": "partial", "x": "unknown", "n": "n/a"}

VALID_SUBTASKS = frozenset(("C2", "C3"))
VALID_CATEGORIES = frozenset(CAT_DEC.values())
VALID_VERDICTS = frozenset(("resolved", "unresolved"))
VALID_CLASSES = frozenset(CLS_DEC.values())
VALID_CERTAINTIES = frozenset(CERT_DEC.values())
VALID_GRADES = frozenset(("逐位", "观测", "推断", "未知"))

sys.path.insert(0, str(SCRIPT_DIR))
from loc_xrefs import Elf, parse_eh_frame as _parse_eh_frame  # noqa: E402

SUBS = [('@DIP@', 'core::ptr::drop_in_place<'), ('@WK@', 'alloc::rc::Weak<core::cell::RefCell<'), ('@RC@', '<alloc::rc::Rc<core::cell::RefCell<'), ('@ARC@', '<alloc::sync::Arc<'), ('@RT@', '<hashbrown::raw::RawTable<'), ('@GW@', 'graphwarrust::'), ('@GD@', 'godot_core::obj::gd::Gd<godot_core::gen::classes::'), ('@STR@', 'alloc::string::String'), ('@VEC@', 'alloc::vec::Vec<'), ('@OPT@', 'core::option::Option<'), ('@RES@', 'core::result::Result<'), ('@BOX@', 'alloc::boxed::Box<'), ('@SERDE@', ' as serde::de::Deserialize>::deserialize::__Visitor as serde::de::Visitor>::expecting'), ('@REQ@', 'reqwest::async_impl::'), ('@HYP@', 'hyper::'), ('@TOK@', 'tokio::sync::oneshot::'), ('@FCH@', 'futures_channel::'), ('@CLAP@', 'clap_builder::'), ('@RLS@', 'rustls::msgs::handshake::'), ('@HDR@', 'http::header::map::'), ('@DROP@', ' as core::ops::drop::Drop>::drop'), ('@GLOB@', ', &alloc::alloc::Global>>'), ('@BDYN@', '90B generic Box<dyn Trait> drop glue; concrete trait object not uniquely fixed by body alone')]

SPECS = [
    (4719008, 2, 1, [4719021], 'M', 1, 'S', 'spec-hash', 'c', '<@RT@(@STR@, godot_core::obj::gd::Gd<T>)>>::reserve_rehash<...>::{closure#1} as core::ops::function::FnOnce<(*mut u8,)>>::call_once [2-type closed-ICF: CanvasItem|Control]', 'lea@0x490fb0<-0x441670(0x3a2e10),0x441980(0x4c6f40)', '观测', '-', {'d': 1, 'lc': 4788144, 'al': [1], 'xp': ['godot_core', 'canvas_item']}),
    (4736720, 3, 1, [4736787], 'M', 1, 'S', 'spec-hash', 'c', '@RT@(K, @GD@texture_2d::re_export::Texture2D>)>@DROP@ [7-type closed-ICF: AxisMode|FunctionMode|TurnMode|TimeMode|ViewFunctionMode|ChatTextures|bool]', '0x3b8300,0x4c9190,0x526d80(GraphwarTextureLoader)', '观测', '-', {'d': 1, 'cr': [3900160, 5018000, 5401984], 'ce': [4218144, 8968016, 9237472], 'xp': ['Texture2D']}),
    (4738848, 2, 1, [4738895, 4738909], 'M', 1, 'S', 'spec-hash', 'u', '@RT@(u32, @GW@graphwar_function_manager::FunctionState)>@DROP@', '0x51eb90(graphwar_function_evolutionator.rs),0x5236e0', '观测', '-', {'d': 1, 'cr': [5368720, 5388000], 'ce': [4720368], 'im': '0x78'}),
    (4740288, 2, 1, [4740304], 'M', 1, 'S', 'spec-hash', 'u', '@RT@(@STR@, @GD@texture_2d::re_export::Texture2D>)>@DROP@', '0x3b8300,0x4c9190,0x526d80(GraphwarTextureLoader)', '观测', '-', {'d': 1, 'cr': [3900160, 5018000, 5401984], 'ce': [4218144, 8968016, 9237472], 'al': [1, 16]}),
    (4740656, 3, 1, [4740664], 'M', 1, 'S', 'spec-hash', 'c', '@RT@T>@DROP@ [2-type closed-ICF: (SocketAddr, Gd<Control>)|(u32, FunctionData)]', '0x3ba3e0,0x419e10,0x4db2e0(GraphwarLanVBox);0x419ac0(FunctionDrawer)', '观测', '-', {'d': 1, 'cr': [3908576, 4299456, 4300304, 5092064], 'al': [16], 'xp': ['function_drawer', 'FunctionData']}),
    (4742064, 2, 1, [4742160, 4742270], 'M', 1, 'S', 'spec-hash', 'u', '@RT@(u32, @GD@texture_2d::re_export::Texture2D>)>@DROP@', '0x3b8300,0x4c9190,0x526d80(GraphwarTextureLoader::ranks)', '观测', '-', {'d': 1, 'cr': [3900160, 5018000, 5401984], 'ce': [4218144, 8968016, 9237472]}),
    (5087888, 2, 1, [5087899], 'M', 1, 'O', 'drop-glue', 'u', '@DIP@@VEC@(u32, (@OPT@@STR@>, @STR@))>>', '0x4dbab0(GraphwarSetupControl::drop<-0x4bd030)', '观测', '-', {'d': 1, 'cr': [5094064], 'im': '0x38'}),
    (5089296, 2, 1, [5089311], 'M', 1, 'S', 'drop-glue', 'p', '@DIP@@BOX@dyn _>> [GraphwarCrashReporter/reqwest]', '0x4d9d60<-0x4c6520(graphwar_crash_reporter.rs)', '观测', '@BDYN@', {'d': 1, 'b90': 1, 'cr': [5086560]}),
    (5096560, 3, 0, [5096634], 'D', 1, 'E', 'gdext-derive', 'u', '<godot_cell::borrow_state::BorrowStateErr as core::fmt::Debug>::fmt', 'vtable@0x95e1e0+0x18<-0x4b0f20,0x4b1000,0x4b10e0', '观测', '-', {'sl': 9822712, 'ro': ['IsPoisoned', 'Poisoned', 'Custom'], 'xp': ['BorrowStateErr']}),
    (5248496, 2, 1, [5248597], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@regex_automata::hybrid::dfa::Cache>', '0x501970,0x502070<-0x5013b0<-0x501560<-0x4ed670(math_function.rs)', '观测', '-', {'d': 1, 'cr': [5249392, 5251184], 'ce': [5251504, 8006624], 'xp': ['regex_automata']}),
    (5250704, 2, 1, [5250720], 'T', 1, 'E', 'drop-glue', 'u', '@DIP@godot_core::meta::error::convert_error::ErrorKind>', '0x501b30<-0x3d05a0,0x41d4d0,0x4de210(godot-core/meta/signature.rs)', '观测', '-', {'d': 1, 'cr': [5249840], 'ce': [9237680], 'im': '0x8000000000000002', 'xp': ['convert_error', 'ErrorKind']}),
    (5251504, 3, 0, [5251573], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@regex_automata::util::sparse_set::SparseSets>', '0x5015f0(regex_automata::hybrid::dfa::Cache)', '观测', '-', {'d': 1, 'cr': [5248496], 'al': [4], 'xp': ['sparse_set', 'SparseSets']}),
    (5269696, 2, 1, [5269701], 'D', 1, 'O', 'serde-derive', 'u', '<<@GW@graphwar_event::TurnInfoEvent@SERDE@', 'vtable@0x950e60+0x18<-0x3982b0', '观测', '-', {'sl': 9768568, 'ce': [9586080], 'ro': ['struct TurnInfoEvent'], 'xp': ['TurnInfoEvent']}),
    (5270400, 2, 1, [5270405], 'D', 1, 'O', 'serde-derive', 'u', '<<@GW@graphwar_event::TimeModeInfoEvent@SERDE@', 'vtable@0x9507e0+0x18<-0x382000', '观测', '-', {'sl': 9766904, 'ce': [9586080], 'ro': ['struct TimeModeInfoEvent'], 'xp': ['TimeModeInfoEvent']}),
    (5273968, 2, 1, [5273977], 'D', 1, 'O', 'serde-derive', 'u', '<<@GW@graphwar_event::NewConnectionEvent@SERDE@', 'vtable@0x950d60+0x18<-0x394eb0', '观测', '-', {'sl': 9768312, 'ce': [9586080], 'ro': ['struct NewConnectionEvent'], 'xp': ['NewConnectionEvent']}),
    (5274512, 2, 1, [5274709, 5274796], 'D', 1, 'O', 'serde-derive', 'u', '<<@GW@graphwar_game_info::GameInfo as serde::de::Deserialize>::deserialize::__FieldVisitor as serde::de::Visitor>::visit_str', '0x3881c0(GameInfo::deserialize)', '观测', '-', {'cr': [3703232], 'im': '0x73736572', 'ro': ['current_player_c']}),
    (5275024, 2, 1, [5275033], 'D', 1, 'O', 'serde-derive', 'u', '<<@GW@graphwar_event::ChatMessageRequestEvent@SERDE@', 'vtable@0x950ae0+0x18<-0x38ca00', '观测', '-', {'sl': 9767672, 'ce': [9586080], 'ro': ['struct ChatMessageRequestEvent'], 'xp': ['ChatMessageRequestEvent']}),
    (5275344, 2, 1, [5275346], 'D', 1, 'O', 'serde-derive', 'u', '<<@GW@graphwar_event::RemoveSoldierRequestEvent@SERDE@', 'vtable@0x950ec0+0x18<-0x399240', '观测', '-', {'sl': 9768664, 'ce': [9586080], 'ro': ['struct RemoveSoldierRequestEvent'], 'xp': ['RemoveSoldierRequestEvent']}),
    (5277504, 3, 1, [5277868, 5277941], 'T', 1, 'O', 'third-party', 'u', '<chunked_transfer::encoder::Encoder<&mut @BOX@dyn std::io::Write + core::marker::Send>> as std::io::Write>::write', '0x3e5dd0<-0x4455f0,0x446130(tiny_http-0.12.0/response.rs)', '观测', '-', {'cr': [4087248], 'ce': [5268992, 5280576], 'xp': ['encoder', 'Encoder']}),
    (5279392, 2, 1, [5279475, 5279504], 'D', 1, 'O', 'third-party-derive', 'u', '<hound::Error as core::fmt::Debug>::fmt', 'vtable@0x95eb98+0x20<-0x4bf550(graphwar_audio_control.rs)', '观测', '-', {'sl': 9825208, 'ce': [9581616, 9586080], 'ro': ['IoError', 'FormatError', 'TooWide', 'Unsupported', 'InvalidSampleFormat']}),
    (5279616, 2, 1, [5279651], 'D', 1, 'S', 'spec-fmt', 'u', '<&core::net::parser::AddrKind as core::fmt::Debug>::fmt', 'vtable@0x953168+0x20(0x3d0c30),0x955ce0+0x20(0x447780)', '观测', '-', {'sl': 9777544, 'ce': [9586080], 'ak': 1860360, 'xp': ['AddrKind']}),
    (5280240, 3, 1, [5280355], 'M', 1, 'O', 'drop-glue', 'u', '@DIP@@RES@@GW@graphwar_event::GraphwarEvent, serde_json::error::Error>>', '0x5041b0(graphwar_event.rs)', '观测', '-', {'d': 1, 'cr': [5259696], 'ce': [5280752, 5280576], 'im': '0x800000000000004a', 'ds': ['0x28']}),
    (5377152, 2, 1, [5377162], 'W', 1, 'O', 'drop-glue', 'u', '@DIP@<@GW@graphwar_game_state_manager::GraphwarGameStateManager>::new::{closure#0}>', '0x522b50<-0x477bc0(graphwar_game_state_manager.rs)', '观测', '-', {'d': 1, 'cr': [5385040], 'ce': [5392544, 5377648], 'ds': ['0x48'], 'xp': ['GraphwarGameStateManager', 'closure']}),
    (5377520, 2, 1, [5377539], 'M', 1, 'S', 'spec-rc', 'u', '@DIP@@WK@@GW@graphwar_audio_control::GraphwarAudioControl>>>', '0x5238c0(graphwar_audio_control.rs:255:90)', '观测', '-', {'d': 1, 'w': '0xf0', 'cr': [5388480], 'xp': ['graphwar_audio_control', 'GraphwarAudioControl']}),
    (5377552, 2, 1, [5377566], 'M', 1, 'S', 'spec-rc', 'u', '@DIP@@WK@@GW@graphwar_color_manager::GraphwarColorManager>>>', '0x524140<-0x465620(graphwar_color_manager.rs:46:26)', '观测', '-', {'d': 1, 'w': '0x90', 'cr': [5390656], 'xp': ['graphwar_color_manager', 'GraphwarColorManager']}),
    (5377584, 3, 0, [5377592], 'M', 1, 'S', 'spec-rc', 'u', '@DIP@@WK@@GW@graphwar_lobby_control::GraphwarLobbyControl>>>', '0x523c20<-0x3ef990(graphwar_lobby_control.rs:28:122)', '观测', '-', {'d': 1, 'w': '0x78', 'cr': [5389344], 'xp': ['graphwar_lobby_control', 'GraphwarLobbyControl']}),
    (5377616, 2, 1, [5377637], 'M', 1, 'S', 'spec-rc', 'u', '@DIP@@WK@@GW@graphwar_graphics_manager::GraphwarGraphicsManager>>>', '0x522710<-0x469390(graphwar_graphics_manager.rs:38:26)', '观测', '-', {'d': 1, 'w': '0xc0', 'cr': [5383952], 'xp': ['graphwar_graphics_manager', 'GraphwarGraphicsManager']}),
    (5377744, 2, 1, [5377749], 'W', 1, 'O', 'drop-glue', 'u', '@DIP@<@GW@graphwar_client_connection_handler::GraphwarClientConnectionHandler>::new::{closure#0}>', '0x5224f0<-0x4599f0(graphwar_client_connection_handler.rs)', '观测', '-', {'d': 1, 'cr': [5383408], 'ce': [5392544, 5377648], 'ds': ['0x48'], 'xp': ['GraphwarClientConnectionHandler', 'closure']}),
    (5378560, 2, 1, [5378579], 'M', 1, 'S', 'spec-rc', 'u', '@DIP@@WK@@GW@graphwar_backend::GraphwarBackend>@GLOB@', '0x525f60(Rc<RefCell<GraphwarBackend>>::drop_slow)', '观测', '-', {'d': 1, 'w': '0x278', 'cr': [5398368], 'xp': ['graphwar_backend', 'GraphwarBackend']}),
    (5378592, 2, 1, [5378606], 'M', 1, 'S', 'spec-rc', 'u', '@DIP@@WK@@GW@graphwar_client_connection_handler::GraphwarClientConnectionHandler>>>', '0x5224f0<-0x4599f0(graphwar_client_connection_handler.rs:65:28)', '观测', '-', {'d': 1, 'w': '0x88', 'cr': [5383408], 'xp': ['graphwar_client_connection_handler', 'GraphwarClientConnectionHandler']}),
    (5378624, 3, 0, [5378632], 'M', 1, 'S', 'spec-rc', 'c', '@DIP@@WK@T>>> [3-type closed-ICF (RcBox=0x58): GraphwarEventQueue|FunctionButtonManager|GraphwarLocalPlayerManager]', '0x5248a0(EventQueue),0x525350(FunctionButtonManager),0x525710(LocalPlayerManager)', '观测', '-', {'d': 1, 'w': '0x58', 'cr': [5392544, 5395280, 5396240]}),
    (5378656, 3, 0, [5378664], 'M', 1, 'S', 'spec-rc', 'u', '@DIP@@WK@@GW@graphwar_server_connection_handler::GraphwarServerConnectionHandler>>>', '0x5229d0<-0x4500c0(graphwar_game_server.rs)', '观测', '-', {'d': 1, 'w': '0x98', 'cr': [5384656], 'xp': ['graphwar_server_connection_handler', 'GraphwarServerConnectionHandler']}),
    (5379024, 2, 1, [5379041], 'M', 1, 'S', 'spec-rc', 'u', '@DIP@@WK@@GW@graphwar_graphics_manager::GraphwarGraphicsManager>@GLOB@', '0x524920(Rc<RefCell<GraphwarGraphicsManager>>::drop_slow)', '观测', '-', {'d': 1, 'w': '0xc0', 'cr': [5392672], 'xp': ['graphwar_graphics_manager', 'GraphwarGraphicsManager']}),
    (5379056, 2, 1, [5379063], 'M', 1, 'S', 'spec-rc', 'u', '@DIP@@WK@@GW@graphwar_obstacle_manager::GraphwarObstacleManager>@GLOB@', '0x525830(Rc<RefCell<GraphwarObstacleManager>>::drop_slow)', '观测', '-', {'d': 1, 'w': '0x68', 'cr': [5396528], 'xp': ['graphwar_obstacle_manager', 'GraphwarObstacleManager']}),
    (5379344, 2, 1, [5379345, 5379388], 'M', 1, 'S', 'drop-glue', 'u', '@DIP@@VEC@@STR@>>', '0x523410(graphwar_replay_control.rs:65:107),0x525200(GraphwarLogger)', '观测', '-', {'d': 1, 'cr': [5387280, 5394944], 'al': [1, 8]}),
    (5391648, 3, 1, [5391703, 5391721, 5391778], 'M', 1, 'S', 'spec-rc', 'u', '@RC@@GW@graphwar_client_connection_handler::GraphwarClientConnectionHandler>>>::drop_slow', 'got@0x9bae78<-0x3d1670,0x3d3250(WeakCaller),0x4599f0', '观测', '-', {'d': 1, 'sl': 10202744, 'ds': ['0x88'], 'ce': [5392544, 4445264], 'xp': ['GraphwarClientConnectionHandler', 'drop_slow']}),
    (5392672, 3, 1, [5393004], 'M', 1, 'S', 'spec-rc', 'u', '@RC@@GW@graphwar_graphics_manager::GraphwarGraphicsManager>>>::drop_slow', 'got@0x9baea8<-0x3d1fd0,0x3d28b0(WeakCaller),0x3db3e0', '观测', '-', {'d': 1, 'sl': 10202792, 'ds': ['0xc0'], 'ce': [5392544, 5379024], 'xp': ['GraphwarGraphicsManager', 'drop_slow']}),
    (5396000, 2, 1, [5396139], 'M', 1, 'S', 'spec-rc', 'u', '@RC@@GW@graphwar_function_manager::GraphwarFunctionManager>>>::drop_slow', 'got@0x9bb038<-0x3dcbb0,0x3e2830,0x469db0', '观测', '-', {'d': 1, 'sl': 10203192, 'ds': ['0x38'], 'ce': [5392544, 4444656], 'xp': ['GraphwarFunctionManager', 'drop_slow']}),
    (5396528, 3, 1, [5396553, 5396563], 'M', 1, 'S', 'spec-rc', 'u', '@RC@@GW@graphwar_obstacle_manager::GraphwarObstacleManager>>>::drop_slow', 'got@0x9baba8<-0x3d20c0(WeakCaller),0x3b9900,0x3e2830', '观测', '-', {'d': 1, 'sl': 10202024, 'ds': ['0x68'], 'ce': [5392544, 5379056], 'xp': ['GraphwarObstacleManager', 'drop_slow']}),
    (5397040, 3, 1, [5397061], 'M', 1, 'S', 'spec-rc', 'u', '@RC@@GW@graphwar_computer_player_manager::GraphwarComputerPlayerManager>>>::drop_slow', 'got@0x9bae80<-0x3d1850(WeakCaller),0x47a720,0x4b2890', '观测', '-', {'d': 1, 'sl': 10202752, 'ds': ['0x60'], 'ce': [5392544, 4720672], 'xp': ['GraphwarComputerPlayerManager', 'drop_slow']}),
    (5397680, 2, 1, [5397783], 'M', 1, 'S', 'spec-rc', 'u', '@RC@@GW@graphwar_tick_handler::GraphwarTickHandler>>>::drop_slow', 'got@0x9ba930<-0x3d13b0(WeakCaller),0x3a5760,0x3b0830', '观测', '-', {'d': 1, 'sl': 10201392, 'ds': ['0x60'], 'ce': [5392544, 5378688], 'xp': ['GraphwarTickHandler', 'drop_slow']}),
    (5397824, 2, 1, [5397842], 'M', 1, 'S', 'spec-rc', 'u', '@RC@@GW@graphwar_team_manager::GraphwarTeamManager>>>::drop_slow', 'got@0x9bac90<-0x3d1d00(WeakCaller),0x3c1fc0,0x3da130', '观测', '-', {'d': 1, 'sl': 10202256, 'ds': ['0x38'], 'ce': [5392544, 4444960], 'xp': ['GraphwarTeamManager', 'drop_slow']}),
    (5398064, 2, 1, [5398067], 'M', 1, 'S', 'spec-rc', 'u', '@RC@@GW@function_history_recorder::FunctionHistoryRecorder>>>::drop_slow', 'got@0x9baec8<-0x3d2520(WeakCaller),0x3dcbb0,0x3f10a0', '观测', '-', {'d': 1, 'sl': 10202824, 'ds': ['0x48'], 'ce': [5392544, 5381856], 'xp': ['FunctionHistoryRecorder', 'drop_slow']}),
    (5399440, 3, 1, [5399559], 'M', 1, 'S', 'spec-rc', 'u', '@RC@@GW@graphwar_life_manager::GraphwarLifeManager>>>::drop_slow', 'got@0x9bae88<-0x3d1940,0x3d2610(WeakCaller),0x3e2830', '观测', '-', {'d': 1, 'sl': 10202760, 'ds': ['0x60'], 'ce': [5392544, 4445056], 'xp': ['GraphwarLifeManager', 'drop_slow']}),
    (5405440, 2, 1, [5405445], 'M', 1, 'S', 'spec-rc', 'u', '@RC@@GW@graphwar_ban_list::GraphwarBanList>>>::drop_slow', 'got@0x9bb098<-0x3dee00,0x45a6b0,0x45a7b0(server_connection_handler.rs)', '观测', '-', {'d': 1, 'sl': 10203288, 'ds': ['0x78'], 'xp': ['GraphwarBanList', 'drop_slow']}),
    (5410384, 3, 1, [5410473, 5410535], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@REQ@response::Response|Result<Response, _>>', '0x52e7f0(tokio/oneshot.rs),0x52fdb0,0x529830,0x52f690', '观测', 'Result<Response, _> vs Response drop-glue layout tied in macOS (sc=0.963 vs 0.953)', {'d': 1, 'ce': [5416688, 5417120, 5417024], 'ds': ['0x20']}),
    (5410704, 2, 1, [5410720, 5410744], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@VEC@@HDR@ExtraValue<http::header::value::HeaderValue>>>', '0x52a8a0<-0x528e50,0x52a670(hyper/dispatch.rs)', '观测', '-', {'d': 1, 'cr': [5417120], 'xp': ['ExtraValue', 'HeaderValue']}),
    (5411968, 2, 1, [5411973], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@FCH@mpsc::Receiver<_>> [hyper/reqwest]', '0x52add0<-hyper/dispatch.rs;calls 0x5516e0(futures-channel/mpsc/mod.rs)', '观测', 'Multiple identical-layout @FCH@mpsc::Receiver<T> monomorphizations', {'cr': [5418448], 'ce': [5576416, 6815328]}),
    (5412800, 2, 1, [5412841], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@TOK@Sender<@RES@http::response::Response<@HYP@body::incoming::Incoming>, @HYP@error::Error>>>', '0x52eb70(tokio/oneshot.rs:596)', '观测', '-', {'cr': [5434224], 'ce': [6910848, 5867216], 'xp': ['incoming', 'Incoming']}),
    (5413504, 3, 1, [5413610], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@HYP@client::dispatch::Receiver<http::request::Request<@REQ@body::Body>, http::response::Response<@HYP@body::incoming::Incoming>>>', '0x52b8d0,0x52da20(hyper/http1.rs)', '观测', '-', {'cr': [5421264, 5429792], 'ce': [6844976, 5437216, 5866720], 'xp': ['Request', 'reqwest']}),
    (5414192, 2, 1, [5414214, 5414253], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@tokio/hyper/reqwest channel item> [calls 0x52b120,0x697380,0x598790]', '0x52f0c0(tokio/runtime/context/current.rs:41:53)', '观测', 'Exact composite tuple/envelope inner type not uniquely pinned in macOS', {'cr': [5435584], 'ce': [5419296, 6910848, 5867408]}),
    (5414912, 2, 1, [5414918], 'M', 1, 'S', 'drop-glue', 'p', '@DIP@@BOX@dyn _>> [tokio/reqwest]', '0x52eec0(tokio/runtime/context/current.rs:41:53)', '观测', '@BDYN@', {'d': 1, 'b90': 1, 'cr': [5435072]}),
    (5415200, 2, 1, [5415253], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@TOK@Sender<@RES@_, _>>> [tokio/reqwest]', '0x52ea30(tokio/oneshot.rs:596)', '观测', 'Multiple identical-layout @TOK@Sender<Result<...>> monomorphizations', {'cr': [5433904], 'ce': [6910848, 5866064]}),
    (5416560, 3, 1, [5416598], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@HYP@proto::MessageHead<http::status::StatusCode>|http::response::Parts>', '0x52bf40(hyper/dispatch.rs:281:18),0x5280b0', '观测', 'MessageHead<StatusCode> and response::Parts share identical 119B drop body', {'d': 1, 'cr': [5406896, 5422912], 'ce': [5417120, 5918576, 5417024], 'ds': ['0x20']}),
    (5417024, 3, 1, [5417052], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@http::extensions::Extensions>', '0x5280b0,0x528e50,0x52a670,0x52b4d0,0x52b630', '观测', '-', {'d': 1, 'cr': [5410384, 5416560], 'ce': [5918576], 'ds': ['0x20'], 'xp': ['extensions', 'Extensions']}),
    (5417472, 3, 1, [5417521], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@HYP@body::incoming::Sender>', '0x52bf40(hyper/dispatch.rs:281:18)', '观测', '-', {'cr': [5422912], 'ce': [6754768, 5411792, 6815680], 'xp': ['incoming', 'Sender']}),
    (5418320, 3, 0, [5418350], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@VEC@_>> [tokio/reqwest, caller=0x52b120]', '0x52b120<-0x529d30<-0x52f0c0(tokio/current.rs)', '观测', 'Generic Vec element drop loop in tokio/reqwest; inner element type (e.g. Url) score=0.783', {'d': 1, 'cr': [5419296], 'al': [8]}),
    (5418832, 2, 1, [5418837], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@HYP@proto::h1::conn::Reading>', '0x52ab30<-hyper/http1.rs', '观测', '-', {'cr': [5417776], 'ce': [7054224], 'xp': ['Reading']}),
    (5420032, 2, 1, [5420055], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@OPT@http::method::Method>>', '0x52ab30<-hyper/http1.rs', '观测', '-', {'d': 1, 'cr': [5417776], 'al': [1], 'xp': ['method', 'Method']}),
    (5420448, 3, 1, [5420505], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@OPT@@REQ@body::Body>>', '0x529bc0,0x52d8f0<-tokio/chan.rs', '观测', '-', {'d': 1, 'cr': [5413824, 5429488], 'xp': ['reqwest']}),
    (5441568, 2, 1, [5441585], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@FCH@oneshot::Sender<hyper_util::client::legacy::client::PoolClient<@REQ@body::Body>>>', '0x530ae0,0x54be40(hyper-util/pool.rs:307)', '观测', '-', {'cr': [5442272, 5553728], 'ce': [5867024], 'xp': ['legacy', 'PoolClient']}),
    (5441776, 3, 0, [5441797], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@TOK@Sender<@RES@_, _>>> [reqwest/blocking/client.rs]', '0x530d90<-0x599ae0(reqwest/blocking/client.rs:1197)', '观测', 'Multiple identical-layout 122B @TOK@Sender drop glues', {'cr': [5442960], 'ce': [6910848, 5867408]}),
    (5442048, 2, 1, [5442077], 'M', 1, 'S', 'drop-glue', 'p', '@DIP@@BOX@dyn _>> [reqwest/broker]', '0x5344b0<-0x57bfd0,0x57d040', '观测', '@BDYN@', {'d': 1, 'b90': 1, 'cr': [5457072]}),
    (5442960, 2, 1, [5442961, 5442984], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@(@REQ@request::Request, @TOK@Sender<@RES@@REQ@response::Response, reqwest::error::Error>>)>', '0x599ae0(reqwest/blocking/client.rs:1197)', '观测', '-', {'d': 1, 'cr': [5872352], 'ce': [5445232, 6910848, 5867408, 5448560], 'xp': ['Request', 'Sender']}),
    (5443344, 3, 0, [5443397], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@OPT@@TOK@Sender<@RES@http::response::Response<@HYP@body::incoming::Incoming>, @HYP@error::Error>>>>', '0x530c10<-hyper/dispatch.rs:115', '观测', '-', {'cr': [5442576], 'ce': [6910848, 5867216], 'xp': ['response', 'Response']}),
    (5444336, 2, 1, [5444378], 'M', 1, 'S', 'drop-glue', 'p', '@DIP@@BOX@dyn _>> [hyper-util/dns]', '0x534b40<-hyper-util/dns.rs', '观测', '@BDYN@', {'d': 1, 'b90': 1, 'cr': [5458752]}),
    (5445136, 3, 1, [5445167], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@http::extensions::Extensions>', '0x531350,0x5324c0,0x532f70<-reqwest/client.rs', '观测', '-', {'d': 1, 'cr': [5444432, 5448896, 5451632], 'ce': [5918576], 'ds': ['0x20'], 'xp': ['extensions', 'Extensions']}),
    (5445968, 2, 1, [5446038], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@REQ@body::Body>', '0x532400(http::Request<reqwest::Body> drop)', '观测', '-', {'d': 1, 'cr': [5448704], 'xp': ['reqwest']}),
    (5446096, 2, 1, [5446104], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@webpki::signed_data::OwnedSignedData>', '0x531a60(webpki::crl::types::CertRevocationList drop)', '观测', '-', {'d': 1, 'cr': [5446240], 'al': [1], 'xp': ['signed_data', 'OwnedSignedData']}),
    (5446176, 2, 1, [5446179], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@RLS@HpkeKeyConfig>', '0x533570<-tokio-rustls/handshake.rs', '观测', '-', {'d': 1, 'cr': [5453168], 'al': [1, 2], 'xp': ['rustls', 'HpkeKeyConfig']}),
    (5446240, 3, 1, [5446321], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@webpki::crl::types::CertRevocationList>', '0x567050,0x567530<-reqwest/client.rs', '观测', '-', {'d': 1, 'cr': [5664848, 5666096], 'ce': [5439888, 5446096], 'xp': ['webpki', 'CertRevocationList']}),
    (5446512, 2, 1, [5446854, 5446982, 5447212, 5447339, 5447398], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@RLS@ClientExtension|HandshakePayload> [tokio-rustls]', '0x534470<-tokio-rustls/handshake.rs', '观测', 'Large 901B rustls handshake enum drop glue; exact variant enum macOS score=0.708', {'d': 1, 'cr': [5457008]}),
    (5447728, 2, 1, [5447774, 5447837], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@RLS@CertReqExtension|_> [tokio-rustls]', '0x5343e0<-tokio-rustls/handshake.rs', '观测', '232B rustls handshake extension drop glue; exact enum macOS score=0.705', {'d': 1, 'cr': [5456864]}),
    (5447968, 3, 1, [5448164], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@RLS@EchConfigPayload>', '0x5325b0(Vec<EchConfigPayload>),0x538bd0(rustls::Error),0x59beb0', '观测', '-', {'d': 1, 'cr': [5449136, 5475280, 5881520], 'al': [1, 2], 'xp': ['rustls', 'EchConfigPayload']}),
    (5448240, 2, 1, [5448255], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@VEC@_>> [reqwest/rustls, callers=0x533b00,0x534f00]', '0x533b00,0x534f00<-reqwest/client.rs', '观测', '130B generic Vec<byte-owned> drop glue (String/OsString/PayloadU8 indistinguishable by body)', {'d': 1, 'cr': [5454592, 5459712], 'al': [8]}),
    (5448560, 3, 0, [5448620], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@OPT@@REQ@body::Body>>', '0x530d90<-0x599ae0(reqwest/blocking/client.rs:1197)', '观测', '-', {'d': 1, 'cr': [5442960], 'xp': ['reqwest']}),
    (5448704, 3, 1, [5448720], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@http::request::Request<@REQ@body::Body>>', '0x530d20,0x5311e0<-hyper/dispatch.rs', '观测', '-', {'d': 1, 'cr': [5442848, 5444064], 'ce': [5444432, 5445968], 'xp': ['Request', 'reqwest']}),
    (5449136, 3, 0, [5449177], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@VEC@@RLS@EchConfigPayload>>', '0x533570<-tokio-rustls/handshake.rs', '观测', '-', {'d': 1, 'cr': [5453168], 'ce': [5447968], 'xp': ['rustls', 'EchConfigPayload']}),
    (5449504, 2, 1, [5449520, 5449563, 5449590], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@FCH@oneshot::Receiver<@HDR@HeaderMap>>', '0x5317d0<-hyper/dispatch.rs', '观测', '-', {'cr': [5445584], 'ce': [6815680], 'xp': ['Receiver', 'HeaderMap']}),
    (5457072, 3, 1, [5457073, 5457108, 5457187], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@reqwest/hyper error-carrying container> [calls 0x530a00 Box<dyn _>]', '0x57bfd0,0x57d040<-reqwest/broker', '观测', '187B drop glue calling 0x530a00 (Box<dyn _>); exact outer type not uniquely matched in macOS', {'d': 1, 'cr': [5750736, 5754944], 'ce': [5442048]}),
    (5475280, 3, 1, [5475338, 5475350], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@rustls::error::Error>', '0x536880,0x536a40,0x538040(tokio-rustls/handshake.rs)', '观测', '-', {'d': 1, 'cr': [5466240, 5466688, 5472320], 'ce': [5447968, 6338000], 'xp': ['rustls']}),
    (5485728, 3, 0, [5485769], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@HYP@error::Error>', '0x540cb0(bytes/bytes_mut.rs:1060)', '观测', '-', {'d': 1, 'cr': [5508272], 'ds': ['0x18']}),
    (5487152, 2, 1, [5487180], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@HYP@proto::h1::conn::Reading>', '0x53b7f0<-hyper/http1.rs', '观测', '-', {'cr': [5486576], 'ce': [7054224], 'xp': ['Reading']}),
    (5487424, 3, 0, [5487456, 5487480], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@HDR@HeaderMap|_> [http-1.1.0/header/map.rs]', '0x53f8a0(http-1.1.0/src/header/map.rs:1230)', '观测', '217B drop glue identical to 0x67e680/0x67e760; inner HeaderMap value/wrapper type partial', {'d': 1, 'cr': [5503136]}),
    (5488016, 3, 1, [5488044], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@HYP@proto::MessageHead<http::status::StatusCode>|http::response::Parts>', '0x540cb0(bytes/bytes_mut.rs:1060)', '观测', 'MessageHead<StatusCode> and response::Parts share identical 119B drop body', {'d': 1, 'cr': [5508272], 'ce': [5486224, 5918576, 5486128], 'ds': ['0x20']}),
    (5862032, 2, 1, [5862165], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@FCH@oneshot::Receiver<@HDR@HeaderMap>>', '0x595b90<-hyper/dispatch.rs', '观测', '-', {'cr': [5856144], 'ce': [6815680], 'xp': ['Receiver', 'HeaderMap']}),
    (5863600, 2, 1, [5863620], 'T', 1, 'S', 'spec-arc', 'p', '@ARC@dyn _>>::drop_slow [hyper-util/dns/lazy]', 'got@0x9bc698,0x9bc8b0,0x9bca48<-0x5457c0(hyper-util/dns.rs)', '观测', '132B Arc<dyn Trait>::drop_slow across 3 GOT slots; exact trait object(s) not uniquely fixed', {'d': 1, 'sl': 10208920, 'ce': [5844896]}),
    (5864176, 3, 0, [5864195], 'T', 1, 'S', 'spec-arc', 'u', '@ARC@@FCH@oneshot::Inner<core::convert::Infallible>>>::drop_slow', 'got@0x9bcab0<-0x54fb60,0x550750,0x5930b0,0x5947d0', '观测', '-', {'d': 1, 'sl': 10209968, 'ds': ['0x48'], 'xp': ['Infallible', 'drop_slow']}),
    (5865760, 2, 1, [5865780], 'T', 1, 'S', 'spec-arc', 'u', '@ARC@@TOK@Inner<@RES@(), reqwest::error::Error>>>>::drop_slow', 'got@0x9bc4d0<-0x529150,0x52ecc0(tokio/oneshot.rs:596)', '观测', '-', {'d': 1, 'sl': 10208464, 'ds': ['0x48'], 'ce': [6910832, 5853552], 'xp': ['reqwest', 'drop_slow']}),
    (5865952, 2, 1, [5865964], 'T', 1, 'S', 'spec-arc', 'p', '@ARC@_>>::drop_slow [ArcInner=0x40, once_cell/reqwest]', 'got@0x9bc690<-0x548610,0x54bd90(once_cell/lib.rs:1311)', '观测', '106B Arc::drop_slow (ArcInner=0x40) with 3 macOS 0x40-byte HashMap/Abbrev candidates', {'d': 1, 'sl': 10208912, 'ds': ['0x40'], 'ce': [5917696]}),
    (5866352, 2, 1, [5866369], 'T', 1, 'S', 'spec-arc', 'u', '@ARC@@FCH@mpsc::BoundedInner<@RES@bytes::bytes::Bytes, reqwest::error::Error>>>>::drop_slow', 'got@0x9bca70<-0x54eb90,0x550960,0x551290(futures-channel/mpsc/mod.rs)', '观测', '-', {'d': 1, 'sl': 10209904, 'ds': ['0x10', '0x30', '0x60'], 'ce': [5553280], 'xp': ['BoundedInner']}),
    (5867216, 2, 1, [5867219], 'T', 1, 'S', 'spec-arc', 'u', '@ARC@@TOK@Inner<@RES@http::response::Response<@HYP@body::incoming::Incoming>, @HYP@error::Error>>>>::drop_slow', 'got@0x9bc518<-0x5297c0,0x52eb70(tokio/oneshot.rs:596)', '观测', '-', {'d': 1, 'sl': 10208536, 'ds': ['0xc8'], 'ce': [6910832, 5846992], 'xp': ['incoming', 'Incoming']}),
    (5880608, 2, 1, [5880613], 'M', 1, 'S', 'drop-glue', 'p', '@DIP@@STR@|@VEC@u8>> [reqwest/connect.rs]', 'vtable@0x969d80,0x969da0;0x59ada0,0x5a0e20(reqwest/connect.rs:363)', '观测', '24B byte-buffer drop glue (String/Vec<u8>/Box<str> share identical 24B machine code)', {'d': 1, 'sl': 9870720, 'al': [1]}),
    (5881520, 3, 1, [5881649], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@rustls::error::Error>', '0x59ce80,0x59dae0(rustls/reqwest)', '观测', '-', {'d': 1, 'cr': [5885568, 5888736], 'ce': [5447968, 6338000], 'xp': ['rustls']}),
    (5882544, 3, 1, [5882774, 5883036, 5883093, 5883150, 5883253], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@rustls::common_state::CommonState>', '0x59dae0(tokio-rustls/rustls)', '观测', '-', {'d': 1, 'cr': [5888736], 'ce': [5456160, 5456928, 5457008, 5456864], 'xp': ['common_state', 'CommonState']}),
    (5883744, 3, 1, [5883781], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@rustls::vecbuf::ChunkVecBuffer|_> [reqwest/connect.rs]', '0x59b7d0,0x59c8a0,0x59ce80<-reqwest/connect.rs', '观测', '308B rustls/reqwest drop glue; macOS top score=0.673 (ChunkVecBuffer)', {'d': 1, 'cr': [5879760, 5884064, 5885568]}),
    (5885472, 2, 1, [5885473], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@OPT@rustls::quic::Secrets>>', '0x59bca0<-reqwest/connect.rs', '观测', '-', {'cr': [5880992], 'ce': [6392080], 'xp': ['rustls', 'Secrets']}),
    (5887792, 3, 1, [5887880, 5887997, 5888087, 5888196, 5888247, 5888267, 5888444, 5888454, 5888459, 5888469, 5888487, 5888509, 5888531, 5888553, 5888563, 5888613], 'T', 1, 'O', 'third-party', 'p', 'rustls/tokio-rustls internal helper [called by 0x59dae0,0x5a3960,0x5a3b20]', '0x59dae0,0x5a3960,0x5a3b20<-tokio-rustls/handshake.rs', '观测', '848B rustls allocation helper calling __rust_alloc/0x533570; exact symbol not uniquely matched', {'cr': [5888736, 5912928, 5913376], 'ce': [5406880, 5406816, 5453168]}),
    (5888736, 3, 1, [5891255, 5891402, 5891515, 5891571, 5891601, 5891887, 5891918], 'T', 1, 'O', 'third-party', 'p', 'rustls::conn::ConnectionCommon/ClientConnection deframer+drop path [tokio-rustls/handshake.rs]', '0x536880,0x536a40<-tokio-rustls/handshake.rs:66', '观测', '3219B rustls deframer/connection method calling rustls/deframer.rs & CommonState drop; heavily inlined', {'d': 1, 'cr': [5466240, 5466688], 'ce': [6148128, 6144416, 5882544]}),
    (5894368, 3, 1, [5895241, 5895539, 5896277, 5896314, 5896408], 'T', 1, 'O', 'third-party', 'u', '<reqwest::connect::Connector>::connect_with_maybe_proxy::{closure#0}', '0x5a07c0,0x5a0e20(reqwest/connect.rs:363);own=reqwest/connect.rs:274:97', '观测', '-', {'ol': 'reqwest-0.12.5/src/connect.rs:274:97', 'cr': [5900224, 5901856], 'ce': [7047936], 'xp': ['Connector', 'connect_with_maybe_proxy']}),
    (6751872, 2, 1, [6751952], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@HYP@error::Error|_> [hyper-util/dns.rs]', '0x670810<-hyper-util/dns.rs:121', '观测', '172B hyper/dns error drop glue (dealloc 0x18 align 8); macOS score=0.764', {'d': 1, 'cr': [6752272], 'ds': ['0x18']}),
    (6762912, 2, 1, [6762928], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@VEC@@HDR@ExtraValue<bytes::bytes::Bytes>>>', '0x673340<-http/header/map.rs:1374', '观测', '-', {'d': 1, 'cr': [6763328], 'xp': ['ExtraValue']}),
    (6763120, 2, 1, [6763159], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@VEC@@HDR@ExtraValue<http::header::value::HeaderValue>>>', '0x673500<-http/header/map.rs:1374', '观测', '-', {'d': 1, 'cr': [6763776], 'xp': ['ExtraValue', 'HeaderValue']}),
    (6763680, 3, 1, [6763716], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@http::extensions::Extensions>', '0x6737b0,0x675120(http/map.rs,bytes/bytes.rs)', '观测', '-', {'d': 1, 'cr': [6764464, 6770976], 'ce': [6798224], 'ds': ['0x20'], 'xp': ['extensions', 'Extensions']}),
    (6764704, 2, 1, [6764979], 'T', 1, 'O', 'third-party', 'u', '<@HDR@HeaderMap<bytes::bytes::Bytes>>::try_insert_entry', '0x675120(http/header/map.rs:1374,bytes/bytes.rs:279)', '观测', '-', {'cr': [6770976], 'ce': [6813552, 6764352], 'xp': ['HeaderMap', 'try_insert_entry']}),
    (6797936, 2, 1, [6797946], 'M', 1, 'S', 'drop-glue', 'p', '@DIP@@STR@|@VEC@u8>> [http/hashbrown reserve_rehash]', 'lea@0x67bcd0(hashbrown RawTable::reserve_rehash<-http/map.rs)', '观测', '24B byte-buffer drop glue passed to RawTable::reserve_rehash', {'d': 1, 'lc': 6798544, 'al': [1]}),
    (6798160, 3, 0, [6798176], 'T', 1, 'S', 'spec-hash', 'u', '@DIP@hashbrown::scopeguard::ScopeGuard<hashbrown::raw::RawTableInner, <hashbrown::raw::RawTableInner>::fallible_with_capacity::{closure#0}>>', '0x67bcd0(hashbrown RawTable::reserve_rehash<-http/map.rs)', '观测', '-', {'d': 1, 'cr': [6798544], 'xp': ['hashbrown', 'RawTableInner']}),
    (6798544, 2, 1, [6800138], 'T', 1, 'S', 'spec-hash', 'p', '@RT@_>>::reserve_rehash [http/hyper]', 'got@0x9bdc20<-0x686730<-http/map.rs:3047,hyper/encode.rs:180', '观测', '1637B hashbrown RawTable::reserve_rehash calling hashbrown/raw/mod.rs:37; exact (K,V) type partial', {'d': 1, 'sl': 10214432, 'cr': [6842160], 'ce': [9547072, 6798160]}),
    (6806640, 2, 1, [6806655], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@VEC@@HDR@ExtraValue<bytes::bytes::Bytes>>>', '0x67e1f0(CGU-clone 65/65 insns == 0x6731a0)', '观测', '-', {'d': 1, 'cr': [6808048], 'cl': 6762912, 'xp': ['ExtraValue']}),
    (6807280, 2, 1, [6807291], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@VEC@@HDR@Bucket<bytes::bytes::Bytes>>>', '0x67df60(http/header/map cluster)', '观测', '-', {'d': 1, 'cr': [6807392], 'ce': [6808608], 'xp': ['Bucket']}),
    (6809056, 2, 1, [6809059], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@HYP@error::Error>', '0x67f010<-hyper/dispatch.rs', '观测', '-', {'d': 1, 'cr': [6811664], 'ds': ['0x18']}),
    (6809216, 2, 1, [6809232], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@HDR@HeaderMap|_> [vtable@0x971f08 sz=24, CGU-clone == 0x53bb40]', 'vtable@0x971f08(sz=24)<-0x67f440,0x67f380', '观测', '217B drop glue (68/68 insns == 0x53bb40) in vtable 0x971f08 (sz=24); exact inner wrapper partial', {'d': 1, 'sl': 9903880, 'cl': 5487424}),
    (6809440, 2, 1, [6809532], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@HDR@HeaderMap|_> [vtable@0x971ee8 sz=32, CGU-clone == 0x53bb40]', 'vtable@0x971ee8(sz=32)<-0x67f380,0x67f310', '观测', '217B drop glue (68/68 insns == 0x53bb40) in vtable 0x971ee8 (sz=32); exact inner wrapper partial', {'d': 1, 'sl': 9903848, 'cl': 5487424}),
    (6809664, 3, 0, [6809684], 'M', 1, 'S', 'drop-glue', 'p', '@DIP@@BOX@dyn _>> [hyper/upgrade]', '0x67e8a0<-0x67f0d0(tokio/oneshot.rs)', '观测', '90B generic Box<dyn Trait> drop glue inside Result<Upgraded, @HYP@Error> drop', {'d': 1, 'b90': 1, 'cr': [6809760]}),
    (6809760, 3, 1, [6809824], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@RES@@HYP@upgrade::Upgraded, @HYP@error::Error>>', '0x67e560,0x67f0d0(tokio/oneshot.rs),0x680230,0x6833a0', '观测', '-', {'d': 1, 'cr': [6808928, 6811856], 'ce': [6809664], 'xp': ['upgrade', 'Upgraded']}),
    (6815216, 2, 1, [6815246], 'M', 1, 'S', 'drop-glue', 'p', '@DIP@@BOX@dyn _>> [hyper/dispatch]', '0x67fcc0<-hyper/dispatch.rs', '观测', '@BDYN@', {'d': 1, 'b90': 1, 'cr': [6814912]}),
    (6815680, 2, 1, [6815707], 'T', 1, 'S', 'spec-arc', 'u', '@ARC@@FCH@oneshot::Inner<@HDR@HeaderMap>>>::drop_slow', 'got@0x9bc4c0<-0x52aa00(incoming::Sender),0x532720,0x597290(oneshot::Receiver<HeaderMap>)', '观测', '-', {'d': 1, 'sl': 10208448, 'ds': ['0xb0'], 'ce': [6808416, 6814704], 'xp': ['HeaderMap']}),
    (7049296, 2, 1, [7049484], 'T', 1, 'O', 'third-party', 'u', 'bytes::bytes::shallow_clone_vec', '0x6b94d0,0x6b9520;calls 0x6b8e40(bytes-1.6.1/src/bytes.rs:1081)', '观测', '-', {'d': 1, 'cr': [7050448, 7050528], 'ce': [5406880, 5406816, 7048768], 'ds': ['0x18'], 'xp': ['shallow_clone_vec']}),
    (7052176, 2, 1, [7052207], 'T', 1, 'O', 'third-party', 'u', 'bytes::bytes_mut::shared_v_drop', 'vtable@0x974c10+0x18(bytes::bytes_mut::SHARED_VTABLE)', '观测', '-', {'d': 1, 'sl': 9915432, 'ds': ['0x28'], 'xp': ['bytes_mut', 'shared_v_drop']}),
    (7196640, 2, 1, [7196650], 'M', 1, 'S', 'drop-glue', 'p', '@DIP@@BOX@dyn _>> [tiny_http-0.12.0]', '0x6dd2c0<-tiny_http-0.12.0/lib.rs:253', '观测', '90B generic Box<dyn Trait> drop glue in tiny_http; concrete trait object not uniquely fixed', {'d': 1, 'b90': 1, 'cr': [7197376]}),
    (8647952, 3, 1, [8648102], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@VEC@@CLAP@builder::arg_group::ArgGroup|_>> [clap_builder]', '0x83e840,0x83fe50,0x840760<-clap_builder/parser.rs,ext.rs', '观测', '188B clap_builder Vec drop glue (57/57 insns == 0x850510); macOS score=0.762', {'d': 1, 'cr': [8644672, 8650320, 8652640], 'cl': 8717584}),
    (8715904, 2, 1, [8715965, 8716067], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@CLAP@parser::parser::ParseResult>', '0x845760(clap_builder/parser.rs:255,mkeymap.rs:108)', '观测', '-', {'d': 1, 'cr': [8673120], 'xp': ['clap_builder', 'ParseResult']}),
    (8716544, 2, 1, [8716587], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@CLAP@builder::value_parser::ValueParser>', '0x845760(clap_builder/parser.rs:255,mkeymap.rs:108)', '观测', '-', {'d': 1, 'cr': [8673120], 'xp': ['value_parser', 'ValueParser']}),
    (8716800, 3, 1, [8716872], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@VEC@@CLAP@builder::arg::Arg>>', '0x84bed0(clap_builder/parser.rs:642,ext.rs:104)', '观测', '-', {'d': 1, 'cr': [8699600], 'ce': [8643088], 'xp': ['clap_builder']}),
    (8717584, 3, 1, [8717598], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@VEC@@CLAP@builder::arg_group::ArgGroup|_>> [clap_builder]', '0x84bed0(clap_builder/parser.rs:642),0x84f9e0', '观测', '188B clap_builder Vec drop glue (57/57 insns == 0x83f510); macOS score=0.762', {'d': 1, 'cr': [8699600, 8714720], 'cl': 8647952}),
    (8717776, 3, 1, [8717888], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@OPT@@CLAP@parser::parser::PendingArg|_>> [clap_builder]', '0x845760(clap_builder/parser.rs:255),0x850050', '观测', '131B clap_builder parser drop glue; macOS score=0.789', {'d': 1, 'cr': [8673120, 8716368]}),
    (8787728, 3, 1, [8787904, 8787939], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@CLAP@parser::matches::matched_arg::MatchedArg>', '0x84b610,0x84d840(clap_builder/parser.rs:1314),0x860ab0(flat_map.rs)', '观测', '-', {'d': 1, 'cr': [8697360, 8706112, 8784560], 'ce': [8647696, 8790768], 'xp': ['matched_arg', 'MatchedArg']}),
    (8788384, 3, 1, [8788385, 8788444, 8788480, 8788535, 8788586], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@(@CLAP@error::context::ContextKind, @CLAP@error::context::ContextValue)|_> [clap_builder]', '0x850de0,0x850fa0,0x85b7c0<-clap_builder/flat_map.rs', '观测', '259B clap_builder error/context drop glue; macOS score=0.782', {'d': 1, 'cr': [8719840, 8720288, 8763328]}),
    (8799680, 2, 1, [8799773], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@CLAP@builder::arg::Arg>', '0x862c50<-clap_builder/ext.rs,flat_map.rs', '观测', '-', {'d': 1, 'cr': [8793168], 'cl': 8893344, 'xp': ['clap_builder']}),
    (8844240, 3, 0, [8844282], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@VEC@std::ffi::os_str::OsString|@STR@>> [clap_builder/help_template]', '0x867c90,0x86d890<-clap_builder/help_template.rs:872', '观测', '130B generic Vec<OsString/String> drop glue in clap_builder help_template', {'d': 1, 'cr': [8813712, 8837264], 'al': [8]}),
    (8845136, 2, 1, [8845264], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@@VEC@@CLAP@builder::possible_value::PossibleValue|_>> [clap_builder/help_template]', '0x86cc60(clap_builder/help_template.rs:696),0x86d890', '观测', '162B clap_builder help_template Vec drop glue; macOS score=0.687', {'d': 1, 'cr': [8834144, 8837264], 'al': [8]}),
    (8868112, 2, 1, [8868405, 8869013], 'T', 1, 'O', 'third-party', 'p', 'core::slice::sort::shared::smallsort::small_sort_general_with_scratch<_> [clap_builder/help_template.rs]', '0x86cc60(clap_builder/help_template.rs:696,720)', '观测', '1774B sort/format helper called by help_template.rs (memcpy/memmove/__rust_alloc); exact element tuple partial', {'d': 1, 'cr': [8834144], 'ce': [5406880, 5406816]}),
    (8871920, 3, 0, [8871982], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@VEC@@CLAP@util::any_value::AnyValue>>', '0x874200<-clap_builder/matched_arg.rs:57', '观测', '-', {'d': 1, 'cr': [8864256], 'xp': ['any_value', 'AnyValue']}),
    (8893344, 3, 0, [8893523], 'T', 1, 'O', 'drop-glue', 'u', '@DIP@@CLAP@builder::arg::Arg>', '0x830430,0x834580,0x87acb0<-clap_builder/ext.rs,flat_map.rs', '观测', '-', {'d': 1, 'cr': [8586288, 8603008, 8891568], 'cl': 8799680, 'xp': ['clap_builder']}),
    (8932240, 3, 0, [8932258], 'T', 1, 'O', 'drop-glue', 'p', '@DIP@(usize, (usize, (@STR@, _)))|_> [clap_builder/parser]', '0x882fa0<-clap_builder/parser.rs:255', '观测', '60B clap_builder 2-buffer drop glue; macOS score=0.740', {'d': 1, 'cr': [8925088], 'al': [1]}),
    (9220688, 2, 1, [9220767], 'T', 1, 'E', 'gdext-glue', 'u', '<godot_cell::borrow_state::BorrowStateErr as core::convert::From<&str>>::from', 'got@0x9bf440<-0x8caae0,0x8cadb0,0x8caeb0(godot-cell/borrow_state.rs:48)', '观测', '-', {'sl': 10220608, 'cr': [9218784, 9219504, 9219760], 'ce': [5406880, 5406816], 'xp': ['BorrowStateErr']}),
]


def expand(s: str) -> str:
    for tok, full in SUBS:
        s = s.replace(tok, full)
    return s


def find_reference_dir() -> Path:
    """Locate read-only `.reference` directory from repo root or git common dir."""
    direct = REPO_ROOT / ".reference"
    if direct.is_dir():
        return direct
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        cand = (REPO_ROOT / common).resolve().parent / ".reference"
        if cand.is_dir():
            return cand
    except (OSError, subprocess.CalledProcessError):
        pass
    raise SystemExit("ERROR: cannot locate .reference/ directory")


def load_macho_strtab(path: Path) -> bytes:
    """Extract raw LC_SYMTAB string table bytes from a 64-bit Mach-O binary."""
    data = path.read_bytes()
    if len(data) < 32 or struct.unpack_from("<I", data, 0)[0] != 0xFEEDFACF:
        raise SystemExit(f"ERROR: invalid 64-bit Mach-O: {path}")
    ncmds = struct.unpack_from("<I", data, 16)[0]
    off = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == 0x2:
            _, _, stroff, strsize = struct.unpack_from("<IIII", data, off + 8)
            return data[stroff : stroff + strsize]
        off += cmdsize
    raise SystemExit(f"ERROR: LC_SYMTAB not found in {path}")


def load_elf_strtab(path: Path) -> bytes:
    """Extract raw `.strtab` bytes from an ELF64 binary (any architecture)."""
    data = path.read_bytes()
    if data[:4] != b"\x7fELF" or data[4] != 2:
        raise SystemExit(f"ERROR: invalid ELF64: {path}")
    shoff = struct.unpack_from("<Q", data, 0x28)[0]
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", data, 0x3A)
    shstr_o = shoff + shstrndx * shentsize
    shstr_off, shstr_sz = struct.unpack_from("<QQ", data, shstr_o + 24)
    shstr = data[shstr_off : shstr_off + shstr_sz]
    for i in range(shnum):
        o = shoff + i * shentsize
        name_off = struct.unpack_from("<I", data, o)[0]
        end = shstr.find(b"\0", name_off)
        if shstr[name_off:end] == b".strtab":
            s_off, s_sz = struct.unpack_from("<QQ", data, o + 24)
            return data[s_off : s_off + s_sz]
    raise SystemExit(f"ERROR: .strtab not found in {path}")


class BinaryContext:
    """Live parsed view of Linux 2.0.60 `.so` plus macOS/Android symbol string tables."""

    def __init__(self, ref_dir: Path) -> None:
        so_path = ref_dir / "game" / "libgraphwarrust.so"
        if not so_path.is_file():
            so_path = ref_dir / "steam" / "2026-08-28" / "libgraphwarrust.so"
        sha = hashlib.sha256(so_path.read_bytes()).hexdigest()
        if sha != LINUX_SO_SHA256:
            raise SystemExit(f"ERROR: Linux .so SHA-256 mismatch: {sha}")
        self.elf = Elf(str(so_path))
        self.data = self.elf.data
        eh = self.elf.sec(".eh_frame")
        self.fdes = sorted(
            (a, a + ln)
            for a, ln in _parse_eh_frame(
                self.data[eh["offset"] : eh["offset"] + eh["size"]], eh["addr"]
            )
        )
        self.fde_starts = [a for a, _ in self.fdes]
        self.fde_map = {a: (a, b) for a, b in self.fdes}

        self.rel: dict[int, int] = {}
        self.rel_inv: dict[int, list[int]] = collections.defaultdict(list)
        for sname in (".rela.dyn", ".rela.plt"):
            sec = self.elf.by.get(sname)
            if not sec:
                continue
            raw = self.data[sec["offset"] : sec["offset"] + sec["size"]]
            for off in range(0, len(raw), 24):
                r_off, r_info, r_add = struct.unpack_from("<QQq", raw, off)
                if (r_info & 0xFFFFFFFF) == 8:
                    self.rel[r_off] = r_add
                    self.rel_inv[r_add].append(r_off)

        ro = self.elf.sec(".rodata")
        self.ro_lo, self.ro_hi = ro["addr"], ro["addr"] + ro["size"]
        drel = self.elf.sec(".data.rel.ro")
        self.drel_lo, self.drel_hi = drel["addr"], drel["addr"] + drel["size"]
        text = self.elf.sec(".text")
        self.t_lo = text["addr"]
        self.t_raw = self.data[text["offset"] : text["offset"] + text["size"]]

        self.loc_by_addr: dict[int, str] = {}
        for slot, val in self.rel.items():
            if self.drel_lo <= slot < self.drel_hi - 16 and self.ro_lo <= val < self.ro_hi:
                b = self.elf.read(slot + 8, 16)
                if not b or len(b) < 16:
                    continue
                slen, line, col = struct.unpack("<QII", b)
                if 4 <= slen <= 256 and 1 <= line <= 100000 and 1 <= col <= 1000:
                    sb = self.elf.read(val, slen)
                    if sb and len(sb) == slen:
                        try:
                            s = sb.decode("utf-8")
                            if ".rs" in s and all(32 <= ord(c) < 127 for c in s):
                                self.loc_by_addr[slot] = f"{s}:{line}:{col}"
                        except UnicodeDecodeError:
                            pass

        self.target_set = {row[0] for row in SPECS}
        self.target_slots: dict[int, int] = {}
        for t in self.target_set:
            for sl in self.rel_inv.get(t, []):
                self.target_slots[sl] = t

        self.callers: dict[int, set[int]] = collections.defaultdict(set)
        self.lea_callers: dict[int, set[int]] = collections.defaultdict(set)
        self.fde_locs: dict[int, set[str]] = collections.defaultdict(set)
        self.pos_got_refs = 0
        self._scan_text()

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.mac_strtab = load_macho_strtab(ref_dir / "macos" / "libgraphwarrust-x86_64.dylib")
        self.and_strtab = load_elf_strtab(ref_dir / "steam" / "android-2.0.60" / "libgraphwarrust.so")

    def containing_fde(self, va: int) -> int | None:
        i = bisect.bisect_right(self.fde_starts, va) - 1
        if i >= 0 and self.fdes[i][0] <= va < self.fdes[i][1]:
            return self.fdes[i][0]
        return None

    def _scan_text(self) -> None:
        t_raw, t_lo = self.t_raw, self.t_lo
        n = len(t_raw)
        for m in re.finditer(b"[\xe8\xe9]", t_raw):
            i = m.start()
            if i + 5 > n:
                continue
            va = t_lo + i
            dst = va + 5 + struct.unpack_from("<i", t_raw, i + 1)[0]
            if dst in self.target_set:
                cf = self.containing_fde(va)
                if cf is not None and cf != dst:
                    self.callers[dst].add(cf)
        for m in re.finditer(b"\xff[\x15\x25]", t_raw):
            i = m.start()
            if i + 6 > n:
                continue
            va = t_lo + i
            slot = va + 6 + struct.unpack_from("<i", t_raw, i + 2)[0]
            if slot == POS_CTRL_GOT_SLOT:
                self.pos_got_refs += 1
            if slot in self.target_slots:
                cf = self.containing_fde(va)
                if cf is not None:
                    self.callers[self.target_slots[slot]].add(cf)
        for m in re.finditer(b"[\x48\x4c][\x8d\x8b][\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", t_raw):
            i = m.start()
            if i + 7 > n:
                continue
            va = t_lo + i
            dst = va + 7 + struct.unpack_from("<i", t_raw, i + 3)[0]
            if dst == POS_CTRL_GOT_SLOT:
                self.pos_got_refs += 1
            if dst in self.loc_by_addr:
                cf = self.containing_fde(va)
                if cf is not None:
                    self.fde_locs[cf].add(self.loc_by_addr[dst])
            if dst in self.target_set:
                cf = self.containing_fde(va)
                if cf is not None:
                    self.lea_callers[dst].add(cf)
            elif dst in self.target_slots:
                cf = self.containing_fde(va)
                if cf is not None:
                    self.callers[self.target_slots[dst]].add(cf)

    def norm_insns(self, va: int) -> list[str]:
        lo, hi = self.fde_map[va]
        out: list[str] = []
        for _, _, mn, op in self.md.disasm_lite(self.elf.read(lo, hi - lo), lo):
            if mn == "nop":
                continue
            op2 = re.sub(r"\[rip[^\]]*\]", "[RIP]", op)
            if mn.startswith("j") or mn == "call":
                if op2.startswith("0x"):
                    t = int(op2, 16)
                    op2 = f"L+{t - lo}" if lo <= t < hi else "EXT"
            out.append(f"{mn} {op2}")
        return out

    def check_positive_controls(self) -> list[str]:
        errs: list[str] = []
        if len(self.fdes) != 13430:
            errs.append(f"eh_frame FDE count={len(self.fdes)}, expected 13430")
        if self.rel.get(POS_CTRL_GOT_SLOT) != POS_CTRL_GOT_VAL:
            errs.append(f"positive control GOT {POS_CTRL_GOT_SLOT:#x} != {POS_CTRL_GOT_VAL:#x}")
        if self.pos_got_refs < 1:
            errs.append(f"positive control GOT {POS_CTRL_GOT_SLOT:#x} has 0 .text refs")
        if not any("src/math_function.rs" in line for line in self.fde_locs.get(POS_CTRL_LOC_FN, ())):
            errs.append(f"positive control panic::Location missing on {POS_CTRL_LOC_FN:#x}")
        return errs

    def verify_spec_and_build_row(self, spec: tuple) -> tuple[dict[str, str], list[str]]:
        a, sub_n, in_gt_n, children, cat_k, verd_n, cls_k, psub, cert_k, csym, owner, grade, cunres, chk = spec
        sub = "C2" if sub_n == 2 else "C3"
        in_gt = bool(in_gt_n)
        cat = CAT_DEC[cat_k]
        verd = "resolved" if verd_n else "unresolved"
        cls = CLS_DEC[cls_k]
        cert = CERT_DEC[cert_k]
        sym = expand(csym)
        unres = expand(cunres)

        errs: list[str] = []
        if a not in self.fde_map:
            return {}, [f"{a:#x}: not an .eh_frame FDE start"]
        lo, hi = self.fde_map[a]
        fsize = hi - lo
        for ch in children:
            if not (lo < ch < hi) or ch in self.fde_map:
                errs.append(f"{a:#x}: invalid child split {ch:#x} for ({lo:#x}, {hi:#x})")

        insns = list(self.md.disasm_lite(self.elf.read(lo, fsize), lo))
        if not insns:
            return {}, [f"{a:#x}: empty disassembly"]

        callees: set[int] = set()
        dealloc_szs: set[str] = set()
        dealloc_aligns: set[int] = set()
        dealloc_regs: set[str] = set()
        ro_hits: list[bytes] = []
        has_call_rax = False
        all_ops = []

        def record_dealloc_args(idx: int) -> None:
            for j in range(idx - 1, max(-1, idx - 14), -1):
                jmn, jop = insns[j][2], insns[j][3]
                if jmn in ("call", "jmp", "ret"):
                    break
                if jmn == "mov" and jop.startswith("esi, "):
                    dealloc_szs.add(jop[5:])
                elif jmn == "mov" and jop.startswith("edx, "):
                    try:
                        dealloc_aligns.add(int(jop[5:], 0))
                    except ValueError:
                        pass

        for idx, (ia, isz, mn, op) in enumerate(insns):
            all_ops.append(f"{mn} {op}")
            if mn == "call" and op == "rax":
                has_call_rax = True
            if mn in ("call", "jmp") and op in dealloc_regs:
                callees.add(DEALLOC_VA)
                record_dealloc_args(idx)
            if mn in ("call", "jmp") and op.startswith("0x"):
                t = int(op, 16)
                if not (lo <= t < hi):
                    callees.add(t)
            if "rip" in op:
                m2 = re.search(r"rip\s*([+-])\s*0x([0-9a-f]+)", op)
                if m2:
                    tgt = ia + isz + (1 if m2.group(1) == "+" else -1) * int(m2.group(2), 16)
                    if tgt in self.rel:
                        tv = self.rel[tgt]
                        callees.add(tv)
                        if tv == DEALLOC_VA:
                            if mn == "mov" and ", " in op:
                                dealloc_regs.add(op.split(", ", 1)[0])
                            elif mn in ("call", "jmp"):
                                record_dealloc_args(idx)
                    elif self.ro_lo <= tgt < self.ro_hi:
                        rb = self.elf.read(tgt, 64)
                        if rb:
                            ro_hits.append(rb)

        dis_blob = "\n".join(all_ops)
        ev_parts = [f"fde={lo:#x}..{hi:#x}({fsize}B)"]

        if a == 0x5015F0:
            # The adjoining meta::regex::Cache destructor calls into this field.
            parent = 0x501970
            body = self.elf.read(parent, self.fde_map[parent][1] - parent)
            sites = [(pc, op) for pc, _, op, dst in self.md.disasm_lite(body, parent)
                     if op in ("call", "jmp") and dst == hex(a)]
            if sites != [(0x501A41, "call"), (0x501A4D, "call"), (0x501A74, "jmp"),
                         (0x501A88, "call"), (0x501B0F, "call")]:
                errs.append("0x501970 missing hybrid::dfa::Cache field drops")
            if (sym != "core::ptr::drop_in_place<regex_automata::hybrid::dfa::Cache>"
                    or b"14regex_automata6hybrid3dfa5Cache" not in self.mac_strtab):
                errs.append("0x5015f0 hybrid::dfa::Cache type mismatch")
            ev_parts.append("meta::regex::Cache@0x501970->hybrid::dfa::Cache (4 call sites + 1 tail jump)")
        if a == 0x5021B0 and owner != "0x5015f0(regex_automata::hybrid::dfa::Cache)":
            errs.append("0x5021b0 hybrid::dfa::Cache caller mismatch")

        if chk.get("d"):
            if DEALLOC_VA not in callees:
                errs.append(f"{a:#x}: expected __rust_dealloc ({DEALLOC_VA:#x}) call/jmp")
            else:
                ev_parts.append("dealloc=ok")
        if "ds" in chk:
            for sz_s in chk["ds"]:
                if sz_s not in dealloc_szs:
                    errs.append(f"{a:#x}: missing dealloc size {sz_s} (saw {sorted(dealloc_szs)})")
            ev_parts.append("dsz=" + ",".join(chk["ds"]))
        if "al" in chk:
            for al in chk["al"]:
                if al not in dealloc_aligns:
                    errs.append(f"{a:#x}: missing dealloc align {al} (saw {sorted(dealloc_aligns)})")
            ev_parts.append("al=" + ",".join(str(x) for x in chk["al"]))
        if "w" in chk:
            wsz = chk["w"]
            if (
                fsize != 29
                or "cmp rdi, -1" not in dis_blob
                or "dec qword ptr [rdi + 8]" not in dis_blob
                or wsz not in dealloc_szs
                or 8 not in dealloc_aligns
            ):
                errs.append(f"{a:#x}: failed 29B Weak::drop invariant (sz={wsz})")
            ev_parts.append(f"weak29={wsz}")
        if chk.get("b90"):
            if fsize != 90 or not has_call_rax or DEALLOC_VA not in callees or UNWIND_RESUME_VA not in callees:
                errs.append(f"{a:#x}: failed 90B Box<dyn _> drop invariant")
            ev_parts.append("box_dyn90=ok")
        if "sl" in chk:
            dsl = chk["sl"]
            if self.rel.get(dsl) != a:
                errs.append(f"{a:#x}: reloc slot {dsl:#x} != {a:#x}")
            ev_parts.append(f"slot={dsl:#x}")
        if "cr" in chk:
            for c in chk["cr"]:
                if c not in self.callers.get(a, set()):
                    errs.append(f"{a:#x}: missing caller {c:#x}")
            ev_parts.append("callers=" + ",".join(f"{c:#x}" for c in chk["cr"][:3]))
        if "lc" in chk:
            lc = chk["lc"]
            if lc not in self.lea_callers.get(a, set()):
                errs.append(f"{a:#x}: missing LEA caller {lc:#x}")
            ev_parts.append(f"lea={lc:#x}")
        if "ce" in chk:
            for c in chk["ce"]:
                if c not in callees:
                    errs.append(f"{a:#x}: missing callee {c:#x}")
            ev_parts.append("callees=" + ",".join(f"{c:#x}" for c in chk["ce"][:3]))
        if "ro" in chk:
            for rs in chk["ro"]:
                if not any(rs.encode("utf-8") in h for h in ro_hits):
                    errs.append(f"{a:#x}: missing .rodata string {rs!r}")
            ev_parts.append("ro=" + ",".join(chk["ro"][:3]))
        if "ak" in chk:
            tbl = chk["ak"]
            got_names = []
            for idx in range(6):
                ln = struct.unpack_from("<Q", self.elf.read(tbl + idx * 8, 8), 0)[0]
                rel_o = struct.unpack_from("<i", self.elf.read(tbl + 0x30 + idx * 4, 4), 0)[0]
                got_names.append(self.elf.read(tbl + 0x30 + rel_o, ln).decode("ascii", "replace"))
            exp_names = ["Ip", "Ipv4", "Ipv6", "Socket", "SocketV4", "SocketV6"]
            if got_names != exp_names:
                errs.append(f"{a:#x}: AddrKind table {got_names} != {exp_names}")
            ev_parts.append("tbl=" + "/".join(got_names))
        if "im" in chk:
            if chk["im"] not in dis_blob:
                errs.append(f"{a:#x}: missing immediate {chk['im']}")
            ev_parts.append(f"imm={chk['im']}")
        if "ol" in chk:
            ol = chk["ol"]
            if not any(ol in line for line in self.fde_locs.get(a, ())):
                errs.append(f"{a:#x}: missing own panic::Location {ol}")
            ev_parts.append(f"loc={ol}")
        if "cl" in chk:
            sib = chk["cl"]
            if self.norm_insns(a) != self.norm_insns(sib):
                errs.append(f"{a:#x}: normalized insns differ from CGU clone {sib:#x}")
            ev_parts.append(f"clone={sib:#x}")
        if "xp" in chk:
            toks = chk["xp"]
            mac_ok = all(t.encode("ascii") in self.mac_strtab for t in toks)
            and_ok = all(t.encode("ascii") in self.and_strtab for t in toks)
            if not mac_ok:
                errs.append(f"{a:#x}: macOS x86_64 LC_SYMTAB missing {toks}")
            ev_parts.append(f"xplat=mac:{'ok' if mac_ok else 'no'},and:{'ok' if and_ok else 'no'}")

        row = {
            "addr": f"{lo:#x}",
            "fde_end": f"{hi:#x}",
            "fde_size": str(fsize),
            "subtask": sub,
            "in_ghidra_13263": "true" if in_gt else "false",
            "child_splits": ",".join(f"{c:#x}" for c in children),
            "category": cat,
            "verdict": verd,
            "proposed_cls": cls,
            "proposed_sub": psub,
            "inner_certainty": cert,
            "concrete_symbol": sym,
            "owner_or_caller": owner,
            "evidence_grade": grade,
            "evidence_detail": ";".join(ev_parts),
            "unresolved_reason": unres,
        }
        return row, errs


def build_expected_rows(ctx: BinaryContext) -> tuple[list[dict[str, str]], list[str]]:
    errs = ctx.check_positive_controls()
    rows: list[dict[str, str]] = []
    for spec in SPECS:
        row, r_errs = ctx.verify_spec_and_build_row(spec)
        errs.extend(r_errs)
        rows.append(row)
    return rows, errs


def validate_rows(rows: list[dict[str, str]], expected: list[dict[str, str]], ctx: BinaryContext) -> list[str]:
    errs: list[str] = []
    if len(rows) != 136:
        errs.append(f"row count={len(rows)}, expected 136")
    seen_addrs: set[str] = set()
    c2_cnt = c3_cnt = in_gt_cnt = off_gt_cnt = 0
    exp_by_addr = {r["addr"]: r for r in expected}

    for idx, r in enumerate(rows, start=1):
        if list(r.keys()) != HEADER:
            errs.append(f"row {idx}: header mismatch")
            continue
        addr_s = r["addr"]
        if addr_s in seen_addrs:
            errs.append(f"row {idx}: duplicate addr {addr_s}")
        seen_addrs.add(addr_s)
        if r["subtask"] not in VALID_SUBTASKS:
            errs.append(f"{addr_s}: invalid subtask {r['subtask']!r}")
        if r["in_ghidra_13263"] not in ("true", "false"):
            errs.append(f"{addr_s}: invalid in_ghidra_13263 {r['in_ghidra_13263']!r}")
        if r["category"] not in VALID_CATEGORIES:
            errs.append(f"{addr_s}: invalid category {r['category']!r}")
        if r["verdict"] not in VALID_VERDICTS:
            errs.append(f"{addr_s}: invalid verdict {r['verdict']!r}")
        if r["proposed_cls"] not in VALID_CLASSES:
            errs.append(f"{addr_s}: invalid proposed_cls {r['proposed_cls']!r}")
        if r["inner_certainty"] not in VALID_CERTAINTIES:
            errs.append(f"{addr_s}: invalid inner_certainty {r['inner_certainty']!r}")
        if r["evidence_grade"] not in VALID_GRADES:
            errs.append(f"{addr_s}: invalid evidence_grade {r['evidence_grade']!r}")
        if r["verdict"] == "resolved" and r["evidence_grade"] == "未知":
            errs.append(f"{addr_s}: resolved row cannot have grade=未知")
        if r["verdict"] == "unresolved" and (
            r["proposed_cls"] != "unknown" or r["evidence_grade"] not in ("推断", "未知")
        ):
            errs.append(f"{addr_s}: unresolved row must have proposed_cls=unknown and grade in (推断, 未知)")
        if r["subtask"] == "C2":
            c2_cnt += 1
            if r["in_ghidra_13263"] != "true":
                errs.append(f"{addr_s}: C2 row must have in_ghidra_13263=true")
        elif r["subtask"] == "C3":
            c3_cnt += 1
        if r["in_ghidra_13263"] == "true":
            in_gt_cnt += 1
        else:
            off_gt_cnt += 1

        try:
            a_int = int(addr_s, 16)
            if a_int not in ctx.fde_map:
                errs.append(f"{addr_s}: addr not in .eh_frame FDE table")
            else:
                lo, hi = ctx.fde_map[a_int]
                for ch_s in r["child_splits"].split(","):
                    ch_i = int(ch_s, 16)
                    if not (lo < ch_i < hi) or ch_i in ctx.fde_map:
                        errs.append(f"{addr_s}: invalid child split {ch_s} for FDE {lo:#x}..{hi:#x}")
        except ValueError:
            errs.append(f"{addr_s}: malformed hex in addr or child_splits")

        exp = exp_by_addr.get(addr_s)
        if exp is None:
            errs.append(f"{addr_s}: out-of-scope FDE address")
            continue
        for col in HEADER:
            if r[col] != exp[col]:
                errs.append(f"{addr_s}: column {col!r} mismatch")

    if c2_cnt != 81 or c3_cnt != 55:
        errs.append(f"subtask counts C2={c2_cnt} C3={c3_cnt}, expected C2=81 C3=55")
    if in_gt_cnt != 117 or off_gt_cnt != 19:
        errs.append(f"in_ghidra_13263 counts true={in_gt_cnt} false={off_gt_cnt}, expected 117/19")
    missing = sorted(set(exp_by_addr) - seen_addrs)
    if missing:
        errs.append(f"missing {len(missing)} frozen targets (e.g. {missing[:3]})")
    return errs


def run_negative_tests(expected: list[dict[str, str]], ctx: BinaryContext) -> list[str]:
    """Run 8 adversarial tamper tests; every mutation MUST be rejected."""
    failures: list[str] = []

    def clone() -> list[dict[str, str]]:
        return [dict(r) for r in expected]

    def expect_reject(name: str, mutated: list[dict[str, str]]) -> None:
        if not validate_rows(mutated, expected, ctx):
            failures.append(f"negative test {name!r} FAILED: corrupted table unexpectedly passed!")

    m1 = clone()
    m1[0]["concrete_symbol"], m1[1]["concrete_symbol"] = m1[1]["concrete_symbol"], m1[0]["concrete_symbol"]
    expect_reject("swap_concrete_symbol", m1)

    m2 = clone()
    m2[0]["evidence_detail"], m2[2]["evidence_detail"] = m2[2]["evidence_detail"], m2[0]["evidence_detail"]
    expect_reject("swap_evidence_detail", m2)

    m3 = clone()
    m3[5]["evidence_detail"] = m3[5]["evidence_detail"] + ";bogus=0xdeadbeef"
    expect_reject("fabricate_evidence_detail", m3)

    m4 = clone()
    m4[0]["addr"], m4[0]["fde_end"], m4[0]["fde_size"] = "0x4dad50", "0x4dae5a", "266"
    expect_reject("out_of_scope_fde", m4)

    m5 = clone()
    for r in m5:
        if r["addr"] == "0x4dc470":
            r["in_ghidra_13263"] = "true"
            break
    expect_reject("flip_in_ghidra_13263", m5)

    m6 = clone()
    for r in m6:
        if r["addr"] == "0x4846d0":
            r["inner_certainty"] = "unique"
            break
    expect_reject("corrupt_inner_certainty", m6)

    m7 = clone()
    m7[3]["evidence_grade"] = "未知"
    expect_reject("grade_verdict_mismatch", m7)

    m8 = clone()
    m8[0]["child_splits"] = "0x4ed670"
    expect_reject("corrupt_child_split", m8)

    return failures


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        if reader.fieldnames != HEADER:
            raise SystemExit(f"ERROR: TSV header mismatch: {reader.fieldnames}")
        return list(reader)


def write_tsv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        w = csv.DictWriter(f, fieldnames=HEADER, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify/generate Campaign v2 Task C2+C3 parent FDE table.")
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/v2_task_c23_parents.tsv")
    ap.add_argument("--check", action="store_true", help="Verify TSV against live binaries + negative tests")
    ap.add_argument("--self-test", action="store_true", help="Run built-in negative tamper tests")
    ap.add_argument("--tsv", type=Path, default=TSV_PATH, help="Path to TSV file to verify")
    args = ap.parse_args()
    if not (args.write or args.check or args.self_test):
        args.check = True

    ctx = BinaryContext(find_reference_dir())
    expected, live_errs = build_expected_rows(ctx)
    if live_errs:
        for e in live_errs[:25]:
            print(f"LIVE ERROR: {e}", file=sys.stderr)
        print(f"FAIL: {len(live_errs)} live binary invariant error(s)", file=sys.stderr)
        return 1

    if args.write:
        write_tsv(args.tsv, expected)
        print(f"WROTE {len(expected)} rows to {args.tsv}")

    if args.check:
        if not args.tsv.is_file():
            print(f"FAIL: missing TSV {args.tsv}", file=sys.stderr)
            return 1
        actual = read_tsv(args.tsv)
        v_errs = validate_rows(actual, expected, ctx)
        if v_errs:
            for e in v_errs[:25]:
                print(f"TSV ERROR: {e}", file=sys.stderr)
            print(f"FAIL: {len(v_errs)} TSV validation error(s)", file=sys.stderr)
            return 1
        neg_errs = run_negative_tests(expected, ctx)
        if neg_errs:
            for e in neg_errs:
                print(f"NEG ERROR: {e}", file=sys.stderr)
            return 1
        c2 = sum(r["subtask"] == "C2" for r in actual)
        c3 = sum(r["subtask"] == "C3" for r in actual)
        off = sum(r["in_ghidra_13263"] == "false" for r in actual)
        cert_c = collections.Counter(r["inner_certainty"] for r in actual)
        print(
            f"PASS: 136/136 rows verified (C2={c2}, C3={c3}, off_denom={off}; "
            f"unique={cert_c['unique']}, closed-icf={cert_c['closed-icf']}, partial={cert_c['partial']}; "
            f"8/8 negative tests rejected; positive controls OK)"
        )
    elif args.self_test:
        neg_errs = run_negative_tests(expected, ctx)
        if neg_errs:
            for e in neg_errs:
                print(f"NEG ERROR: {e}", file=sys.stderr)
            return 1
        print("PASS: 8/8 negative tests rejected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
