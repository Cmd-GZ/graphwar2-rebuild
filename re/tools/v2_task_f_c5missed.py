#!/usr/bin/env python3
"""Independent binary audit & verifier for Campaign v2 Task F (C5-missed off-denominator FDEs).

Audits:
  1. All 9 target direct-RIP-`lea` C5-missed FDEs (`0x39f0b0`, `0x3d0c60`, `0x3e7880`,
     `0x435fc0`, `0x43ae00`, `0x4477b0`, `0x497500`, `0x4b0f00`, `0x504090`).
  2. Full independent recomputation of game-connected missing `.text` FDEs over all 1,545
     `.eh_frame` FDEs absent from Ghidra's frozen 13,263 start set, seeded from the exact
     clean game seed G (553 FDEs), using ALL edge classes:
       - direct unconditional & conditional branch (`call`/`jmp`/`jcc`),
       - GOT / relocation-slot reference (`rel_map[tva]`),
       - direct RIP-relative `lea`/`mov` to `.text` FDE start,
       - strict-boundary Rust vtable & supertrait vtable method-slot chains.
  3. All 12 newly discovered true scanner false negatives from clean G (`0x39ef10`,
     `0x3bda70`, `0x3dcb90`, `0x3e6170`, `0x4054a0`, `0x43ac10`, `0x447560`, `0x47f810`,
     `0x4b0d10`, `0x4dc720`, `0x91e1d0`, `0x91e6d0`), while rejecting adjacent-vtable
     bleeds (`0x43c730`, `0x45f210`, `0x3c8650`).

Design guarantees:
  - Zero reads of `global_triage.tsv` (no circular provenance).
  - Zero `assert` statements for verification (safe under `python -O`).
  - Off-denominator isolation: every audited FDE is verified absent from frozen 13,263.
  - Cross-platform checks on Android arm64, macOS x86_64/arm64, and Windows PE when present.

Usage:
    .reference/venv/bin/python re/tools/v2_task_f_c5missed.py --write
    .reference/venv/bin/python re/tools/v2_task_f_c5missed.py --check
    .reference/venv/bin/python -O re/tools/v2_task_f_c5missed.py --check
"""

from __future__ import annotations

import argparse
import bisect
import collections
import hashlib
import os
import pickle
import re
import struct
import subprocess
import sys
from typing import Dict, List, Optional, Sequence, Set, Tuple

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

HERE = os.path.dirname(os.path.abspath(__file__))
RE_DIR = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(RE_DIR)
TSV_PATH = os.path.join(RE_DIR, "fixtures", "v2_task_f_c5missed.tsv")

KNOWN_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
EXPECTED_FDE_COUNT = 13430
EXPECTED_TEXT_FDE_COUNT = 13426
EXPECTED_GHIDRA_STARTS = 13263
EXPECTED_MISSING_TEXT_FDES = 1545

EXPECTED_ORIG_LIKE_ON_G = 166
EXPECTED_PLUS_RIP_ON_G = 175
EXPECTED_FULL_ON_G = 187

# Positive controls per AGENTS.md §4
POS_GOT_SLOT = 0x9BAC98
POS_GOT_ADDEND = 0x3C2530
POS_LOC_FUNC = 0x4ED670
POS_LOC_EXPECTED = ("src/math_function.rs", 75, 10)

# Exact clean game seed G (553 .text FDE starts; excludes internal non-FDE anchors
# 0x4eb86a/0x4eccb3 in favor of their true FDE starts 0x4eb830/0x4ec160, excludes
# C-23 misattributed 0x4dec00/0x5005b0, and excludes 3 closure:recovered thread
# wrappers 0x438220/0x438780/0x438830). Frozen here so this verifier never reads
# global_triage.tsv.
CLEAN_GAME_SEED_553: Tuple[int, ...] = (
    0x3A22F0, 0x3A2E10, 0x3A54E0, 0x3A55E0, 0x3A5620, 0x3A5660, 0x3A5760, 0x3AACA0,
    0x3AAE60, 0x3AAFA0, 0x3AB0A0, 0x3AB190, 0x3AB590, 0x3AF700, 0x3AF850, 0x3AFB00,
    0x3AFCF0, 0x3AFE90, 0x3B00D0, 0x3B0830, 0x3B4EC0, 0x3B5290, 0x3B5390, 0x3B6E00,
    0x3B6ED0, 0x3B7020, 0x3B70B0, 0x3C17D0, 0x3C1980, 0x3C1B40, 0x3C1CF0, 0x3C1F40,
    0x3C1FC0, 0x3C2120, 0x3C2530, 0x3C2BC0, 0x3C5C50, 0x3C5F70, 0x3C62B0, 0x3C64C0,
    0x3C66A0, 0x3C6A10, 0x3C6B40, 0x3C6D30, 0x3D10E0, 0x3D11D0, 0x3D12C0, 0x3D13B0,
    0x3D1490, 0x3D1580, 0x3D1670, 0x3D1760, 0x3D1850, 0x3D1940, 0x3D1A30, 0x3D1B20,
    0x3D1C10, 0x3D1D00, 0x3D1DF0, 0x3D1EE0, 0x3D1FD0, 0x3D20C0, 0x3D21B0, 0x3D22A0,
    0x3D2340, 0x3D2430, 0x3D2520, 0x3D2610, 0x3D26F0, 0x3D27D0, 0x3D28B0, 0x3D2990,
    0x3D2A70, 0x3D2B50, 0x3D2C30, 0x3D2D10, 0x3D2DF0, 0x3D2ED0, 0x3D2FB0, 0x3D3090,
    0x3D3170, 0x3D3250, 0x3D3330, 0x3D3410, 0x3D3530, 0x3D3630, 0x3D38F0, 0x3D4FA0,
    0x3D5260, 0x3D5740, 0x3D6080, 0x3D61A0, 0x3D68B0, 0x3D6A40, 0x3D6BB0, 0x3D6D70,
    0x3D7270, 0x3D7380, 0x3D7630, 0x3D76F0, 0x3D7950, 0x3D86A0, 0x3D89E0, 0x3D8FD0,
    0x3D9000, 0x3D93C0, 0x3D9590, 0x3D9B50, 0x3D9E40, 0x3DA130, 0x3DB3E0, 0x3DC470,
    0x3DC630, 0x3DC7F0, 0x3DCBB0, 0x3DEE00, 0x3E2830, 0x3E5910, 0x3E5A80, 0x3EE190,
    0x3EF5F0, 0x3EF7C0, 0x3EF990, 0x3F00B0, 0x3F0270, 0x3F06B0, 0x3F0E40, 0x3F10A0,
    0x3F11E0, 0x3F15B0, 0x3F17A0, 0x3F19A0, 0x3F1B30, 0x3F1D30, 0x3F1E50, 0x3F20F0,
    0x3F2360, 0x416350, 0x4166B0, 0x4173F0, 0x417560, 0x417BA0, 0x417C70, 0x417D50,
    0x417E20, 0x417EF0, 0x418170, 0x4183B0, 0x418820, 0x437CE0, 0x438880, 0x444FD0,
    0x44DCF0, 0x44DD60, 0x44E390, 0x44E6F0, 0x44E820, 0x44E8F0, 0x44F1F0, 0x44F2B0,
    0x44F560, 0x44F750, 0x44F990, 0x4500C0, 0x453A60, 0x453C60, 0x453DE0, 0x454020,
    0x454120, 0x454420, 0x454790, 0x454950, 0x454B40, 0x454D80, 0x454E80, 0x454F30,
    0x455090, 0x455160, 0x455250, 0x455410, 0x455570, 0x455660, 0x4556D0, 0x455760,
    0x4558C0, 0x455A40, 0x455B60, 0x455E30, 0x4565F0, 0x456810, 0x456B80, 0x456DF0,
    0x456F80, 0x457110, 0x4572C0, 0x457480, 0x457600, 0x457790, 0x458030, 0x4581D0,
    0x4585E0, 0x4586D0, 0x4587F0, 0x4588D0, 0x4592D0, 0x459690, 0x459840, 0x459950,
    0x4599F0, 0x459F20, 0x45A340, 0x45A560, 0x45A6B0, 0x45A7B0, 0x45AAB0, 0x45AD30,
    0x45B020, 0x4627C0, 0x4628D0, 0x462B50, 0x462C10, 0x462D20, 0x462EC0, 0x462FE0,
    0x463170, 0x463340, 0x463460, 0x463580, 0x463790, 0x4638F0, 0x463DA0, 0x464D10,
    0x465070, 0x465460, 0x465570, 0x465620, 0x465780, 0x465870, 0x465910, 0x465A70,
    0x4661A0, 0x466C40, 0x466D20, 0x467530, 0x468A50, 0x468B60, 0x468C70, 0x468D80,
    0x469220, 0x469390, 0x46C5A0, 0x46C7C0, 0x46C9E0, 0x46CC00, 0x46CE20, 0x46D040,
    0x46D260, 0x46D480, 0x46D6A0, 0x46D8C0, 0x46DAE0, 0x46DD00, 0x46DF20, 0x46E140,
    0x46E360, 0x46E580, 0x46E7A0, 0x46E9C0, 0x46EBE0, 0x46EE00, 0x46F310, 0x46F690,
    0x470840, 0x470B70, 0x470EB0, 0x472400, 0x472470, 0x473520, 0x4737A0, 0x4739C0,
    0x473D00, 0x473E50, 0x4741A0, 0x474490, 0x474A10, 0x4754C0, 0x475590, 0x4758B0,
    0x4759F0, 0x475F50, 0x476320, 0x4764B0, 0x4765F0, 0x476730, 0x476830, 0x476A20,
    0x477140, 0x477410, 0x477540, 0x477BC0, 0x477FA0, 0x478010, 0x4780C0, 0x4782F0,
    0x4783F0, 0x478490, 0x4785F0, 0x478FC0, 0x479520, 0x47A300, 0x47A520, 0x47A720,
    0x47FD60, 0x498B70, 0x498C70, 0x499050, 0x4992B0, 0x4993C0, 0x499740, 0x49E570,
    0x49E650, 0x49E880, 0x49EAB0, 0x49EB90, 0x49F1C0, 0x49F370, 0x49F510, 0x49FEA0,
    0x4A04D0, 0x4A0DB0, 0x4A1310, 0x4A1CD0, 0x4A2430, 0x4A2DC0, 0x4A33F0, 0x4A3DF0,
    0x4A43A0, 0x4A4C80, 0x4A51C0, 0x4A5390, 0x4A5940, 0x4A5E80, 0x4A6020, 0x4A63D0,
    0x4A6980, 0x4A73B0, 0x4A78F0, 0x4A8320, 0x4A8860, 0x4A91B0, 0x4A93E0, 0x4A94C0,
    0x4A9F00, 0x4AA640, 0x4AAFC0, 0x4AB500, 0x4ABF00, 0x4AC440, 0x4ACE40, 0x4AD380,
    0x4B2890, 0x4B3FF0, 0x4B4130, 0x4B4B60, 0x4B5DF0, 0x4B7380, 0x4B7A70, 0x4B83F0,
    0x4B8BD0, 0x4B9530, 0x4B9810, 0x4B9A70, 0x4B9E70, 0x4BA4A0, 0x4BB0A0, 0x4BB6B0,
    0x4BDDB0, 0x4BDED0, 0x4BE270, 0x4BE3E0, 0x4BE6E0, 0x4BED70, 0x4BEF20, 0x4BF000,
    0x4BF090, 0x4BF340, 0x4BF480, 0x4BF550, 0x4BFE10, 0x4C11D0, 0x4C1AE0, 0x4C1E40,
    0x4C2140, 0x4C27F0, 0x4C2B90, 0x4C2EF0, 0x4C44B0, 0x4C4850, 0x4C4BA0, 0x4C4C20,
    0x4C5B50, 0x4C5C00, 0x4C5CB0, 0x4C5D60, 0x4C5E10, 0x4C5E60, 0x4C5FA0, 0x4C6520,
    0x4C6B40, 0x4C6CC0, 0x4C6F40, 0x4C9190, 0x4CF440, 0x4CF670, 0x4D1CA0, 0x4D1D50,
    0x4D1E00, 0x4D1E60, 0x4D1F10, 0x4D2550, 0x4D2600, 0x4D2F70, 0x4D3180, 0x4D8100,
    0x4D88B0, 0x4D8A00, 0x4D8D30, 0x4D8FF0, 0x4D9270, 0x4D9370, 0x4D9500, 0x4D95F0,
    0x4D96E0, 0x4E05B0, 0x4E1520, 0x4E25B0, 0x4E2A30, 0x4E2D50, 0x4E2F80, 0x4E3E00,
    0x4E3F20, 0x4E42A0, 0x4E5400, 0x4E6480, 0x4E68F0, 0x4EA690, 0x4EB450, 0x4EB830,
    0x4EB920, 0x4EB9D0, 0x4EBBE0, 0x4EC160, 0x4ED670, 0x4EE0E0, 0x4EE3A0, 0x4EE720,
    0x4EF020, 0x4EF390, 0x4EF560, 0x4EF6A0, 0x4EFD70, 0x4F01C0, 0x4F0610, 0x4F0BB0,
    0x4F0E20, 0x4F2010, 0x4F2200, 0x4F31A0, 0x4F3210, 0x4F3910, 0x4F4250, 0x4F4320,
    0x4F4410, 0x4F44C0, 0x4F4A60, 0x4F53D0, 0x4F5450, 0x4F57D0, 0x4F77A0, 0x4F7870,
    0x4F7940, 0x4F7BB0, 0x4F8050, 0x4F8330, 0x4F8770, 0x4F8850, 0x4F8990, 0x4F8AD0,
    0x4F8E80, 0x4F90B0, 0x4FD1B0, 0x4FD4A0, 0x4FEDC0, 0x500070, 0x501D50, 0x5041B0,
    0x504430, 0x504500, 0x5147B0, 0x5147F0, 0x514860, 0x5148A0, 0x514A10, 0x514B40,
    0x514D20, 0x514D80, 0x514EA0, 0x514F20, 0x515140, 0x5151B0, 0x515320, 0x5153F0,
    0x515500, 0x515590, 0x5159A0, 0x515B30, 0x515DC0, 0x516370, 0x516450, 0x5164B0,
    0x516510, 0x516970, 0x516AD0, 0x516FD0, 0x5172D0, 0x517490, 0x5175B0, 0x517690,
    0x518240, 0x518320, 0x518400, 0x518530, 0x5185A0, 0x5186C0, 0x518F10, 0x519030,
    0x519100, 0x519350, 0x519450, 0x519530, 0x519630, 0x519690, 0x519840, 0x519BA0,
    0x519D80, 0x519F40, 0x51A570, 0x51A610, 0x51A750, 0x51B440, 0x51D080, 0x51EB90,
    0x520100,
)
CLEAN_GAME_SEED_SHA256 = "0c2afd016188ee836b07ec103e2be7169a7bd5724580e9411ffc9329b20dabb1"

# Target 9 direct-RIP-lea FDEs
TARGET_9: Tuple[int, ...] = (
    0x39F0B0, 0x3D0C60, 0x3E7880, 0x435FC0, 0x43AE00, 0x4477B0, 0x497500, 0x4B0F00, 0x504090,
)
# Newly discovered 12 vtable/supertrait/jcc C5-missed FDEs from clean G
NEW_12: Tuple[int, ...] = (
    0x39EF10, 0x3BDA70, 0x3DCB90, 0x3E6170, 0x4054A0, 0x43AC10,
    0x447560, 0x47F810, 0x4B0D10, 0x4DC720, 0x91E1D0, 0x91E6D0,
)
# Known adjacent-vtable bleeds that strict boundary walking must reject
ADJACENT_VTABLE_BLEEDS: Tuple[int, ...] = (0x43C730, 0x45F210, 0x3C8650)

# Known formatting/panic sinks in Linux 2.0.60
FMT_SINKS = {
    0x906630: "std::io::stdio::_print",
    0x91DED0: "alloc::fmt::format::format_inner",
    0x91E8D3: "core::panicking::panic_fmt_trampoline",
}

HEADER = [
    "fde_start",
    "fde_end",
    "fde_size",
    "has_lsda",
    "in_ghidra_13263",
    "discovery_group",
    "miss_root_cause",
    "identity_kind",
    "certainty",
    "evidence_grade",
    "concrete_symbol",
    "direct_call_count",
    "reloc_slot_count",
    "g_source_fdes",
    "g_source_sites",
    "total_elf_fdes",
    "total_elf_sites",
    "pointer_usage",
    "cross_platform_evidence",
    "has_missing_src_behavior",
    "src_parity_note",
]

VALID_GRADES = frozenset({"逐位", "观测", "推断", "未知"})

# Machine-checked specifications for all 21 C5-missed FDEs
SPEC_21: Dict[int, Dict[str, object]] = {
    0x39F0B0: {
        "group": "target9_rip_lea",
        "root_cause": "bug1_rip_lea_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<alloc::string::String as core::fmt::Display>::fmt [CGU:graphwar_root_node]",
        "body_kind": "string_display_fmt",
        "xplat": "Android:30 copies (0x3b27a8); macOS x64:26 (0x3e3c0); macOS arm64:27 (0x4d134); Win64:55 (RVA 0x24f80)",
        "src_note": "std Display::fmt for String in GraphwarRootNode::{init,process,request_permissions_result} format!/println! logs; 0 game logic",
    },
    0x3D0C60: {
        "group": "target9_rip_lea",
        "root_cause": "bug1_rip_lea_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<alloc::string::String as core::fmt::Display>::fmt [CGU:graphwar_remote_event_handler]",
        "body_kind": "string_display_fmt",
        "xplat": "Android:30 copies (0x3b27a8); macOS x64:26 (0x3e3c0); macOS arm64:27 (0x4d134); Win64:55 (RVA 0x189fb0 at :465 log)",
        "src_note": "std Display::fmt for String in handle_{client,server}_remote_event & ServerBrokerRequestConnectionClient::process println! logs; 0 game logic",
    },
    0x3E7880: {
        "group": "target9_rip_lea",
        "root_cause": "bug1_rip_lea_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<core::option::Option<alloc::string::String> as core::fmt::Debug>::fmt",
        "body_kind": "option_string_debug_fmt",
        "xplat": "Android:0x533c60 (niche -0x8000000000000000); macOS x64:0x196220; macOS arm64:0x99a1c; Win64:RVA 0x1a4660 (at :465 log)",
        "src_note": "std Debug::fmt for Option<String> in handle_server_remote_event.rs:465 ConnectionRemoved log (mapped in src/graphwar_remote_event_handler.rs ServerRemoteLog::ConnectionRemoved); 0 missing behavior",
    },
    0x435FC0: {
        "group": "target9_rip_lea",
        "root_cause": "bug1_rip_lea_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<alloc::string::String as core::fmt::Display>::fmt",
        "body_kind": "string_display_fmt",
        "xplat": "Android:30 copies (0x3b27a8); macOS x64:26 (0x3e3c0); macOS arm64:27 (0x4d134); Win64:55 (RVA 0x24f80)",
        "src_note": "std Display::fmt for String in GraphwarServerBrokerHandler::start worker connect failure (:62), before Client::new; also gdext and crash-report logs outside seed G; 0 game logic",
    },
    0x43AE00: {
        "group": "target9_rip_lea",
        "root_cause": "bug1_rip_lea_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<&str as core::fmt::Display>::fmt",
        "body_kind": "refstr_display_fmt",
        "xplat": "Android:0x81ee40,0x83cba4; macOS x64:19 (0xd91f0); macOS arm64:19 (0xb1fb8); Win64:62 (RVA 0xea790); 0 Box<str>/&mut str Display impls",
        "src_note": "std Display::fmt for &str across 27 G FDEs (48/51 godot_core Node::get_node_as type_name panic_fmt + 3/51 format_inner); 0 game logic",
    },
    0x4477B0: {
        "group": "target9_rip_lea",
        "root_cause": "bug1_rip_lea_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<alloc::string::String as core::fmt::Display>::fmt [CGU:graphwar_game_server]",
        "body_kind": "string_display_fmt",
        "xplat": "Android:30 copies (0x3b27a8); macOS x64:26 (0x3e3c0); macOS arm64:27 (0x4d134); Win64:55 (RVA 0x24f80)",
        "src_note": "std Display::fmt for String in GraphwarGameServer/LanBroadcasterV6/ServerBrokerHandler/ServerConnectionHandler format!/println! logs; 0 game logic",
    },
    0x497500: {
        "group": "target9_rip_lea",
        "root_cause": "bug1_rip_lea_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<alloc::string::String as core::fmt::Display>::fmt [CGU:time_probe]",
        "body_kind": "string_display_fmt",
        "xplat": "Android:30 copies (0x3b27a8); macOS x64:26 (0x3e3c0); macOS arm64:27 (0x4d134); Win64:55 (RVA 0x24f80)",
        "src_note": "std Display::fmt for TimeProbe.name:String in TimeProbe::drop (standalone + 4 inlined process() + 3 drop_in_place<TimeProbe>); 0 game logic",
    },
    0x4B0F00: {
        "group": "target9_rip_lea",
        "root_cause": "bug1_rip_lea_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<alloc::string::String as core::fmt::Display>::fmt [CGU:graphwar_crash_reporter]",
        "body_kind": "string_display_fmt",
        "xplat": "Android:30 copies (0x3b27a8); macOS x64:26 (0x3e3c0); macOS arm64:27 (0x4d134); Win64:55 (RVA 0x24f80)",
        "src_note": "std Display::fmt for String in GraphwarCrashReporter::{clear_report,resolve_default_address} format!/println! logs; 0 game logic",
    },
    0x504090: {
        "group": "target9_rip_lea",
        "root_cause": "bug1_rip_lea_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<alloc::string::String as core::fmt::Display>::fmt [CGU:graphwar_event]",
        "body_kind": "string_display_fmt",
        "xplat": "Android:30 copies (0x3b27a8); macOS x64:26 (0x3e3c0); macOS arm64:27 (0x4d134); Win64:55 (RVA 0x24f80)",
        "src_note": "std Display::fmt for String in GraphwarEvent::deserialize println! error logs; 0 game logic",
    },
    # --- 12 Newly Discovered True Scanner False Negatives (vtable method-slot & jcc) ---
    0x39EF10: {
        "group": "newly_discovered_vtable_jcc",
        "root_cause": "bug2_vtable_slot_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<core::fmt::Error as core::fmt::Debug>::fmt [vt 0x9525b8+0x18]",
        "body_kind": "fmt_error_debug",
        "xplat": "macOS x64:27 copies (0x3e040); macOS arm64:27 (0xa40dc)",
        "src_note": "std Debug::fmt for fmt::Error (writes 'Error', ZST vt sz=0,al=1) used by Result::unwrap_failed; 0 game logic",
    },
    0x3BDA70: {
        "group": "newly_discovered_vtable_jcc",
        "root_cause": "bug2_vtable_slot_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<core::fmt::Error as core::fmt::Debug>::fmt [vt 0x952d50+0x18]",
        "body_kind": "fmt_error_debug",
        "xplat": "macOS x64:27 copies (0x3e040); macOS arm64:27 (0xa40dc)",
        "src_note": "std Debug::fmt for fmt::Error (ZST vt sz=0,al=1) in GraphwarReplayScreenControl::process; 0 game logic",
    },
    0x3DCB90: {
        "group": "newly_discovered_vtable_jcc",
        "root_cause": "bug2_vtable_slot_plus_bug3_jcc_missing",
        "kind": "game_closure_icf",
        "certainty": "closed_icf",
        "symbol": "<graphwarrust::graphwar_play_screen_control::GraphwarPlayScreenControl>::new::{closure#2} [2-way ICF: function_info_event vt=0x953a68+0x20, function_fire_event vt=0x953aa8+0x20]",
        "body_kind": "weak_caller_jcc_closure",
        "xplat": "Android:0x3e1e7c; macOS x64:0x8cce0; macOS arm64:0xb61f4 (paired with call_once shim 0x3e6190)",
        "src_note": "2-way ICF FnMut closure upgrading Weak<RefCell<GraphwarPlayScreenControl>> -> je/jne WeakCaller::call(0x3d22a0); already in subscriber_slots.tsv & src/graphwar_play_screen_control.rs SUBSCRIBED_SIGNALS",
    },
    0x3E6170: {
        "group": "newly_discovered_vtable_jcc",
        "root_cause": "bug2_vtable_slot_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<alloc::string::String as core::fmt::Write>::write_fmt [vt+0x28]",
        "body_kind": "string_write_fmt",
        "xplat": "macOS x64:10 copies (0xa5460); macOS arm64:10 (0xcbd3c)",
        "src_note": "std core::fmt::Write::write_fmt default impl in dyn Write vtable for String (tail-jumps to core::fmt::write 0x924da0); 0 game logic",
    },
    0x4054A0: {
        "group": "newly_discovered_vtable_jcc",
        "root_cause": "bug2_vtable_slot_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<core::fmt::Error as core::fmt::Debug>::fmt [vt 0x955628+0x18]",
        "body_kind": "fmt_error_debug",
        "xplat": "macOS x64:27 copies (0x3e040); macOS arm64:27 (0xa40dc)",
        "src_note": "std Debug::fmt for fmt::Error (ZST vt sz=0,al=1) in GraphwarPlayerConfig/CampaignControl; 0 game logic",
    },
    0x43AC10: {
        "group": "newly_discovered_vtable_jcc",
        "root_cause": "bug2_vtable_slot_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<&&str as core::fmt::Debug>::fmt [vt 0x95eb80+0x18]",
        "body_kind": "refrefstr_debug_fmt",
        "xplat": "macOS x64:14 copies (0xd9040); macOS arm64:14 (0xb1e4c)",
        "src_note": "std Debug::fmt for &&str (double-deref -> <str as Debug>::fmt 0x92eeb0) in GraphwarAudioControl::new; 0 game logic",
    },
    0x447560: {
        "group": "newly_discovered_vtable_jcc",
        "root_cause": "bug2_vtable_slot_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<core::fmt::Error as core::fmt::Debug>::fmt [vt 0x957290+0x18]",
        "body_kind": "fmt_error_debug",
        "xplat": "macOS x64:27 copies (0x3e040); macOS arm64:27 (0xa40dc)",
        "src_note": "std Debug::fmt for fmt::Error (ZST vt sz=0,al=1) in game_server_thread; 0 game logic",
    },
    0x47F810: {
        "group": "newly_discovered_vtable_jcc",
        "root_cause": "bug2_vtable_slot_missing",
        "kind": "third_party_fmt_impl",
        "certainty": "unique",
        "symbol": "<godot_cell::borrow_state::BorrowStateErr as core::fmt::Debug>::fmt [vt 0x95a070+0x18]",
        "body_kind": "borrow_state_err_debug",
        "xplat": "macOS x64:0x57d60,0x196270; macOS arm64:0x37a84,0xfbd64",
        "src_note": "third-party godot_cell Debug::fmt for BorrowStateErr (IsPoisoned/Poisoned/Custom) used by Gd::bind/bind_mut unwrap_failed across 43 G FDEs; 0 game logic",
    },
    0x4B0D10: {
        "group": "newly_discovered_vtable_jcc",
        "root_cause": "bug2_vtable_slot_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<core::fmt::Error as core::fmt::Debug>::fmt [vt 0x95f850+0x18]",
        "body_kind": "fmt_error_debug",
        "xplat": "macOS x64:27 copies (0x3e040); macOS arm64:27 (0xa40dc)",
        "src_note": "std Debug::fmt for fmt::Error (ZST vt sz=0,al=1) in backtracer/setup_control/crash_reporter; 0 game logic",
    },
    0x4DC720: {
        "group": "newly_discovered_vtable_jcc",
        "root_cause": "bug2_vtable_slot_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<core::fmt::Error as core::fmt::Debug>::fmt [vt 0x961018+0x18]",
        "body_kind": "fmt_error_debug",
        "xplat": "macOS x64:27 copies (0x3e040); macOS arm64:27 (0xa40dc)",
        "src_note": "std Debug::fmt for fmt::Error (ZST vt sz=0,al=1) in graphwar_button/function_input/player_screen_control; 0 game logic",
    },
    0x91E1D0: {
        "group": "newly_discovered_vtable_jcc",
        "root_cause": "bug2_vtable_slot_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<alloc::string::String as core::fmt::Debug>::fmt [vt 0x9534e8+0x18]",
        "body_kind": "string_debug_fmt",
        "xplat": "macOS x64:5 copies (0x6cea0); macOS arm64:5 (0x5d7b4)",
        "src_note": "std Debug::fmt for String inside Box<dyn Error> vtable (0x9534e8) in GraphwarStreamBuffer::{read_event,write_event}; 0 game logic",
    },
    0x91E6D0: {
        "group": "newly_discovered_vtable_jcc",
        "root_cause": "bug2_vtable_slot_missing",
        "kind": "std_fmt_impl",
        "certainty": "unique",
        "symbol": "<alloc::string::String as core::fmt::Display>::fmt [std copy; vt 0x9534e8+0x20 & supertrait 0x9534c8+0x18]",
        "body_kind": "string_display_fmt",
        "xplat": "Android:30 copies (0x3b27a8); macOS x64:26 (0x3e3c0); macOS arm64:27 (0x4d134); Win64:55 (RVA 0x24f80)",
        "src_note": "std Display::fmt for String inside Box<dyn Error> vtable (0x9534e8+0x20 & Display supertrait 0x9534c8+0x18) in GraphwarStreamBuffer::{read_event,write_event}; 0 game logic",
    },
}

sys.path.insert(0, HERE)
from loc_xrefs import Elf, _pe_decode, _uleb  # noqa: E402


class VerificationError(RuntimeError):
    """Raised when any invariant or binary check fails (never disabled by python -O)."""


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise VerificationError(msg)


def find_ref_root() -> str:
    """Locate repo checkout containing `.reference/` (worktree-safe, no hardcoded user paths)."""
    bases = [REPO_ROOT]
    try:
        common = subprocess.check_output(
            ["git", "-C", REPO_ROOT, "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if common:
            main_root = os.path.dirname(os.path.abspath(os.path.join(REPO_ROOT, common)))
            if main_root not in bases:
                bases.append(main_root)
    except Exception:
        pass
    d = REPO_ROOT
    for _ in range(5):
        d = os.path.dirname(d)
        if not d or d == os.path.dirname(d):
            break
        if d not in bases:
            bases.append(d)
    for b in bases:
        if os.path.isdir(os.path.join(b, ".reference")):
            return b
    raise FileNotFoundError("Unable to locate .reference directory; set GW2_SO or pass --so")


def find_so(override: Optional[str] = None) -> str:
    if override:
        return override
    env = os.environ.get("GW2_SO") or os.environ.get("GW2_TARGET_SO")
    if env and os.path.exists(env):
        return env
    base = find_ref_root()
    for rel in (
        os.path.join(".reference", "game", "libgraphwarrust.so"),
        os.path.join(".reference", "steam", "2026-08-28", "libgraphwarrust.so"),
    ):
        cand = os.path.join(base, rel)
        if os.path.exists(cand):
            return cand
    raise FileNotFoundError("Unable to locate libgraphwarrust.so")


def find_funcstarts_pkl(override: Optional[str] = None) -> str:
    if override:
        return override
    base = find_ref_root()
    cand = os.path.join(base, ".reference", "upstream", "analysis", "funcstarts_ghidra_va.pkl")
    if os.path.exists(cand):
        return cand
    raise FileNotFoundError("Unable to locate funcstarts_ghidra_va.pkl")


def _sleb(buf: bytes, p: int) -> Tuple[int, int]:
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


def parse_eh_frame_with_lsda(elf: Elf) -> List[Tuple[int, int, Optional[int]]]:
    eh = elf.sec(".eh_frame")
    data = elf.data[eh["offset"] : eh["offset"] + eh["size"]]
    base_va = eh["addr"]
    p, n = 0, len(data)
    cies: Dict[int, Tuple[int, int, bool]] = {}
    out: List[Tuple[int, int, Optional[int]]] = []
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
            p += 1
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


def decode_any_location(elf: Elf, rel_map: Dict[int, int], slot: int) -> Optional[Tuple[str, int, int]]:
    for d in (0, -8, -16):
        s = slot + d
        if s not in rel_map:
            continue
        p = rel_map[s]
        raw_hdr = elf.read(s + 8, 16)
        if not raw_hdr or len(raw_hdr) < 16:
            continue
        ln, line, col = struct.unpack("<QII", raw_hdr)
        if not (0 < ln <= 300 and 0 < line < 400000 and 0 < col < 4000):
            continue
        raw = elf.read(p, ln)
        if not raw or len(raw) != ln or not all(0x20 <= c < 0x7F for c in raw):
            continue
        txt = raw.decode("ascii")
        if txt.endswith(".rs") or ".rs:" in txt or "/src/" in txt:
            return (txt, line, col)
    return None


def verify_positive_controls(
    elf: Elf,
    rel_map: Dict[int, int],
    fde_map: Dict[int, Tuple[int, int, Optional[int]]],
    md: Cs,
) -> int:
    """Verify AGENTS.md §4 GOT and panic::Location positive controls."""
    check(
        rel_map.get(POS_GOT_SLOT) == POS_GOT_ADDEND,
        f"GOT positive control failed: .rela.dyn[{POS_GOT_SLOT:#x}]={rel_map.get(POS_GOT_SLOT)}",
    )
    tsec = elf.sec(".text")
    tb = elf.data[tsec["offset"] : tsec["offset"] + tsec["size"]]
    t_lo = tsec["addr"]
    got_refs = 0
    for i in range(len(tb) - 7):
        b = tb[i]
        if (b == 0xFF and tb[i + 1] in (0x15, 0x25)) or (
            b in (0x48, 0x4C) and tb[i + 1] in (0x8B, 0x8D) and (tb[i + 2] & 0xC7) == 0x05
        ):
            off = 2 if b == 0xFF else 3
            ilen = 6 if b == 0xFF else 7
            if t_lo + i + ilen + struct.unpack_from("<i", tb, i + off)[0] == POS_GOT_SLOT:
                got_refs += 1
    check(got_refs > 0, f"GOT positive control failed: 0 RIP refs to {POS_GOT_SLOT:#x}")

    fs, fe, _ = fde_map[POS_LOC_FUNC]
    locs = set()
    for ins in md.disasm(elf.read(fs, fe - fs), fs):
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                loc = decode_any_location(elf, rel_map, ins.address + ins.size + op.mem.disp)
                if loc:
                    locs.add(loc)
    check(
        POS_LOC_EXPECTED in locs,
        f"Location positive control failed: {POS_LOC_EXPECTED} absent in {POS_LOC_FUNC:#x}",
    )
    return got_refs


def collect_data_rel_ro_boundaries(elf: Elf, rel_map: Dict[int, int]) -> Set[int]:
    """Collect every .data.rel.ro VA referenced by any reloc value or RIP-rel instruction in .text."""
    ro_rel = elf.sec(".data.rel.ro")
    rr_lo, rr_hi = ro_rel["addr"], ro_rel["addr"] + ro_rel["size"]
    tsec = elf.sec(".text")
    t_lo = tsec["addr"]
    tb = elf.data[tsec["offset"] : tsec["offset"] + tsec["size"]]
    refs = {val for val in rel_map.values() if rr_lo <= val < rr_hi}
    for i in range(len(tb) - 7):
        b = tb[i]
        if b in (0x48, 0x4C) and tb[i + 1] in (0x8B, 0x8D) and (tb[i + 2] & 0xC7) == 0x05:
            tgt = t_lo + i + 7 + struct.unpack_from("<i", tb, i + 3)[0]
            if rr_lo <= tgt < rr_hi:
                refs.add(tgt)
    return refs


def parse_rust_vtable_strict(
    elf: Elf,
    rel_map: Dict[int, int],
    dva: int,
    t_lo: int,
    t_hi: int,
    rr_lo: int,
    rr_hi: int,
    all_rr_refs: Set[int],
) -> Optional[Tuple[int, int, List[Tuple[int, object]]]]:
    """Parse a Rust trait-object vtable starting at `dva`, stopping strictly at next symbol/vtable."""
    if not (rr_lo <= dva < rr_hi - 24):
        return None
    if dva + 8 in rel_map or dva + 16 in rel_map:
        return None
    p0 = rel_map.get(dva, elf.u64(dva))
    if not (p0 == 0 or (t_lo <= p0 < t_hi)):
        return None
    sz = elf.u64(dva + 8)
    al = elf.u64(dva + 16)
    if not (al in (1, 2, 4, 8, 16, 32, 64) and sz < 0x100000):
        return None
    slots: List[Tuple[int, object]] = [(0, p0)]
    off = 24
    while dva + off < rr_hi and off < 0x400:
        cur = dva + off
        if cur in all_rr_refs:
            break
        if cur + 24 <= rr_hi and (cur + 8 not in rel_map) and (cur + 16 not in rel_map):
            c0 = rel_map.get(cur, elf.u64(cur))
            csz = elf.u64(cur + 8)
            cal = elf.u64(cur + 16)
            if (
                (c0 == 0 or (t_lo <= c0 < t_hi))
                and cal in (1, 2, 4, 8, 16, 32, 64)
                and csz < 0x100000
                and (cur + 24 in rel_map)
            ):
                break
        if cur not in rel_map:
            break
        val = rel_map[cur]
        if t_lo <= val < t_hi:
            slots.append((off, val))
        elif rr_lo <= val < rr_hi:
            slots.append((off, ("supertrait_vt", val)))
        else:
            break
        off += 8
    return (sz, al, slots)


def walk_vtable_targets(
    elf: Elf,
    rel_map: Dict[int, int],
    dva: int,
    t_lo: int,
    t_hi: int,
    rr_lo: int,
    rr_hi: int,
    all_rr_refs: Set[int],
) -> List[Tuple[int, int, int, str]]:
    """Return [(fn_va, vt_va, slot_off, kind)] for `dva` and any supertrait vtables."""
    parsed = parse_rust_vtable_strict(elf, rel_map, dva, t_lo, t_hi, rr_lo, rr_hi, all_rr_refs)
    if not parsed:
        return []
    out: List[Tuple[int, int, int, str]] = []
    work: List[Tuple[int, List[Tuple[int, object]], str]] = [(dva, parsed[2], "direct")]
    seen: Set[int] = {dva}
    while work:
        cur_vt, slots, kind = work.pop()
        for off, val in slots:
            if isinstance(val, tuple) and val[0] == "supertrait_vt":
                svt = int(val[1])
                if svt not in seen:
                    seen.add(svt)
                    sp = parse_rust_vtable_strict(elf, rel_map, svt, t_lo, t_hi, rr_lo, rr_hi, all_rr_refs)
                    if sp:
                        work.append((svt, sp[2], f"supertrait:{cur_vt:#x}+{off:#x}"))
            elif isinstance(val, int) and val != 0:
                out.append((val, cur_vt, off, kind))
    return out


def verify_fde_body(
    elf: Elf,
    rel_map: Dict[int, int],
    fs: int,
    fe: int,
    body_kind: str,
    md: Cs,
) -> List[object]:
    """Disassemble FDE linearly (0 gaps) and verify exact machine-code signature + 0 panic::Locations."""
    code = elf.read(fs, fe - fs)
    check(code is not None and len(code) == fe - fs, f"Unable to read FDE {fs:#x}..{fe:#x}")
    insns = list(md.disasm(code, fs))
    check(
        bool(insns) and insns[0].address == fs and insns[-1].address + insns[-1].size == fe,
        f"Linear disassembly bounds mismatch for {fs:#x}..{fe:#x}",
    )
    for prev, cur in zip(insns, insns[1:]):
        check(
            prev.address + prev.size == cur.address,
            f"Decode gap in {fs:#x}..{fe:#x}: {prev.address:#x}+{prev.size} != {cur.address:#x}",
        )

    # Verify zero panic::Locations inside all 21 audited FDEs
    locs = []
    got_targets: Set[int] = set()
    direct_branches: List[Tuple[str, int]] = []
    strs: List[str] = []
    for ins in insns:
        if (ins.mnemonic == "call" or ins.mnemonic.startswith("j")) and ins.operands and ins.operands[0].type == X86_OP_IMM:
            if not (fs <= ins.operands[0].imm < fe):
                direct_branches.append((ins.mnemonic, ins.operands[0].imm))
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                tva = ins.address + ins.size + op.mem.disp
                loc = decode_any_location(elf, rel_map, tva)
                if loc:
                    locs.append(loc)
                if tva in rel_map:
                    got_targets.add(rel_map[tva])
                raw = elf.read(tva, 32)
                if raw:
                    buf = bytearray()
                    for b in raw:
                        if 0x20 <= b < 0x7F:
                            buf.append(b)
                        else:
                            break
                    if len(buf) >= 4:
                        strs.append(buf.decode("ascii"))
    check(len(locs) == 0, f"Unexpected panic::Location in {fs:#x}: {locs}")

    if body_kind == "string_display_fmt":
        check(fe - fs == 0x14 and len(insns) == 5, f"{fs:#x} expected 20B/5 insns, got {fe-fs:#x}/{len(insns)}")
        check(
            [f"{i.mnemonic} {i.op_str}".strip() for i in insns[:4]]
            == ["mov rdx, rsi", "mov rax, qword ptr [rdi + 8]", "mov rsi, qword ptr [rdi + 0x10]", "mov rdi, rax"],
            f"{fs:#x} unexpected String::fmt prologue",
        )
        check(insns[4].mnemonic == "jmp" and 0x92F250 in got_targets, f"{fs:#x} missing tail-jmp to 0x92f250")
    elif body_kind == "string_debug_fmt":
        check(fe - fs == 0x14 and len(insns) == 5, f"{fs:#x} expected 20B/5 insns")
        check(insns[4].mnemonic == "jmp" and 0x92EEB0 in got_targets, f"{fs:#x} missing tail-jmp to 0x92eeb0")
    elif body_kind == "refstr_display_fmt":
        check(fe - fs == 0x13 and len(insns) == 5, f"{fs:#x} expected 19B/5 insns")
        check(
            [f"{i.mnemonic} {i.op_str}".strip() for i in insns[:4]]
            == ["mov rdx, rsi", "mov rax, qword ptr [rdi]", "mov rsi, qword ptr [rdi + 8]", "mov rdi, rax"],
            f"{fs:#x} unexpected &str::fmt prologue",
        )
        check(insns[4].mnemonic == "jmp" and 0x92F250 in got_targets, f"{fs:#x} missing tail-jmp to 0x92f250")
    elif body_kind == "option_string_debug_fmt":
        check(fe - fs == 0x45 and len(insns) == 18, f"{fs:#x} expected 69B/18 insns")
        check(
            any(i.mnemonic == "cmp" and i.op_str == "rcx, qword ptr [rdi]" for i in insns)
            and any(i.mnemonic == "jno" for i in insns),
            f"{fs:#x} missing UsizeNoHighBit niche check (cmp 0, [rdi]; jno)",
        )
        check("None" in strs and "Some" in strs, f"{fs:#x} missing None/Some literals")
        check(0x9245A0 in got_targets and 0x923430 in got_targets, f"{fs:#x} missing Formatter::write_str / debug_tuple_field1_finish")
        # Verify inner vtable 0x954d30 -> 0x3e6110 -> 0x92eeb0 (<str as Debug>::fmt)
        check(elf.u64(0x954D38) == 8 and elf.u64(0x954D40) == 8, "0x954d30 layout mismatch")
        check(rel_map.get(0x954D48) == 0x3E6110, "0x954d30+0x18 != 0x3e6110")
        inner_ins = list(md.disasm(elf.read(0x3E6110, 0x14), 0x3E6110))
        check(
            len(inner_ins) == 5
            and inner_ins[4].mnemonic == "jmp"
            and rel_map.get(inner_ins[4].address + inner_ins[4].size + inner_ins[4].operands[0].mem.disp) == 0x92EEB0,
            "0x3e6110 inner <&String as Debug>::fmt mismatch",
        )
    elif body_kind == "fmt_error_debug":
        check(fe - fs == 0x15 and len(insns) == 4, f"{fs:#x} expected 21B/4 insns")
        check(any(s.startswith("Error") for s in strs), f"{fs:#x} missing 'Error' literal")
        check(insns[2].mnemonic == "mov" and insns[2].op_str == "edx, 5", f"{fs:#x} expected len=5")
        check(insns[3].mnemonic == "jmp" and 0x9245A0 in got_targets, f"{fs:#x} missing jmp Formatter::write_str")
    elif body_kind == "weak_caller_jcc_closure":
        check(fe - fs == 0x19 and len(insns) == 6, f"{fs:#x} expected 25B/6 insns")
        check(
            direct_branches == [("je", 0x3D22A0), ("jne", 0x3D22A0)],
            f"{fs:#x} expected conditional tail-branches je/jne 0x3d22a0, got {direct_branches}",
        )
    elif body_kind == "string_write_fmt":
        check(fe - fs == 0x13 and len(insns) == 4, f"{fs:#x} expected 19B/4 insns")
        check(0x3E63B0 in got_targets and 0x924DA0 in got_targets, f"{fs:#x} missing 0x954b50/core::fmt::write")
    elif body_kind == "refrefstr_debug_fmt":
        check(fe - fs == 0x13 and len(insns) == 5, f"{fs:#x} expected 19B/5 insns")
        check(insns[4].mnemonic == "jmp" and 0x92EEB0 in got_targets, f"{fs:#x} missing tail-jmp to 0x92eeb0")
    elif body_kind == "borrow_state_err_debug":
        check(fe - fs == 0x79, f"{fs:#x} expected 0x79 bytes")
        check(
            any(s.startswith("IsPoisoned") for s in strs)
            and any(s.startswith("Poisoned") for s in strs)
            and any(s.startswith("Custom") for s in strs),
            f"{fs:#x} missing BorrowStateErr variant strings",
        )
        check(0x9245A0 in got_targets and 0x923430 in got_targets, f"{fs:#x} missing Formatter calls")
    else:
        raise VerificationError(f"Unknown body_kind: {body_kind}")
    return insns


def verify_cross_platform(ref_root: str) -> Dict[str, str]:
    """Verify cross-platform binary anchors on Android, macOS x86_64/arm64, and Windows PE when present."""
    results: Dict[str, str] = {}
    strip_hash = re.compile(r"\[[0-9a-f]+\]")

    # 1. Android 2.0.60 arm64 (.symtab)
    android_so = os.path.join(ref_root, ".reference", "steam", "android-2.0.60", "libgraphwarrust.so")
    if os.path.exists(android_so):
        nm_out = subprocess.check_output(["nm", "-C", "--defined-only", android_so], text=True, stderr=subprocess.DEVNULL)
        lines = nm_out.splitlines()
        str_disp = [line for line in lines if line.endswith(" <alloc::string::String as core::fmt::Display>::fmt")]
        refstr_disp = [line for line in lines if line.endswith(" <&str as core::fmt::Display>::fmt")]
        play_clos = [line for line in lines if line.startswith("00000000003e1e7c ") and "GraphwarPlayScreenControl::new::{{closure}}" in line]
        check(len(str_disp) == 30, f"Android String::Display::fmt count={len(str_disp)} != 30")
        check(len(refstr_disp) == 2, f"Android &str::Display::fmt count={len(refstr_disp)} != 2")
        check(len(play_clos) == 1, "Android 0x3e1e7c GraphwarPlayScreenControl::new::{{closure}} missing")
        # Check Option<T>::Debug::fmt at 0x533c60 uses identical -0x8000000000000000 niche
        adata = open(android_so, "rb").read()
        e_shoff = struct.unpack_from("<Q", adata, 40)[0]
        e_shentsize, e_shnum, _ = struct.unpack_from("<HHH", adata, 58)
        asecs = [struct.unpack_from("<IIQQQQ", adata, e_shoff + i * e_shentsize) for i in range(e_shnum)]
        blob = b""
        for _, _, _, sa, so, ss in asecs:
            if ss and sa <= 0x533C60 < sa + ss:
                blob = adata[so + (0x533C60 - sa) : so + (0x533C60 - sa) + 0x20]
                break
        mda = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        ains = list(mda.disasm(blob, 0x533C60))
        check(
            any(i.mnemonic == "mov" and "#-0x8000000000000000" in i.op_str for i in ains),
            "Android 0x533c60 missing UsizeNoHighBit niche -0x8000000000000000",
        )
        results["android_arm64"] = "OK(String:30,&str:2,OptDbg:0x533c60,clos:0x3e1e7c)"

    # 2. macOS x86_64 & macOS arm64 (Mach-O LC_SYMTAB)
    for key, fname, exp in [
        (
            "macos_x86_64",
            "libgraphwarrust-x86_64.dylib",
            {"str": 26, "refstr": 19, "opt": 0x196220, "fmterr": 27, "borrow": 0x57D60, "clos": 0x8CCE0},
        ),
        (
            "macos_arm64",
            "libgraphwarrust-arm64.dylib",
            {"str": 27, "refstr": 19, "opt": 0x99A1C, "fmterr": 27, "borrow": 0x37A84, "clos": 0xB61F4},
        ),
    ]:
        mpath = os.path.join(ref_root, ".reference", "macos", fname)
        if not os.path.exists(mpath):
            continue
        data = open(mpath, "rb").read()
        ncmds = struct.unpack_from("<I", data, 16)[0]
        off = 32
        symtab = None
        for _ in range(ncmds):
            cmd, cmdsize = struct.unpack_from("<II", data, off)
            if cmd == 0x02:
                symtab = struct.unpack_from("<IIII", data, off + 8)
            off += cmdsize
        check(symtab is not None, f"{key} missing LC_SYMTAB")
        symoff, nsyms, stroff, strsize = symtab  # type: ignore[misc]
        cands = []
        for i in range(nsyms):
            n_strx, _, _, _, n_value = struct.unpack_from("<IBBHQ", data, symoff + i * 16)
            if n_value and n_strx < strsize:
                end = data.find(b"\0", stroff + n_strx)
                nm = data[stroff + n_strx : end].decode("latin1", "replace")
                if "3fmt" in nm or "BorrowStateErr" in nm or n_value == exp["clos"]:
                    cands.append((n_value, nm))
        raw = "\n".join(nm[1:] if nm.startswith("__R") else nm for _, nm in cands)
        dem = [strip_hash.sub("", d) for d in subprocess.check_output(["c++filt"], input=raw, text=True).splitlines()]
        pairs = list(zip([v for v, _ in cands], dem))
        c_str = sum(1 for _, d in pairs if d == "<alloc::string::String as core::fmt::Display>::fmt")
        c_refstr = sum(1 for _, d in pairs if d == "<&str as core::fmt::Display>::fmt")
        c_fmterr = sum(1 for _, d in pairs if d == "<core::fmt::Error as core::fmt::Debug>::fmt")
        check(c_str == exp["str"], f"{key} String::Display count {c_str} != {exp['str']}")
        check(c_refstr == exp["refstr"], f"{key} &str::Display count {c_refstr} != {exp['refstr']}")
        check(c_fmterr == exp["fmterr"], f"{key} fmt::Error::Debug count {c_fmterr} != {exp['fmterr']}")
        check(
            any(v == exp["opt"] and d == "<core::option::Option<alloc::string::String> as core::fmt::Debug>::fmt" for v, d in pairs),
            f"{key} missing Option<String>::Debug at {exp['opt']:#x}",
        )
        check(
            any(v == exp["borrow"] and d == "<godot_cell::borrow_state::BorrowStateErr as core::fmt::Debug>::fmt" for v, d in pairs),
            f"{key} missing BorrowStateErr::Debug at {exp['borrow']:#x}",
        )
        check(
            any(v == exp["clos"] and d == "<graphwarrust::graphwar_play_screen_control::GraphwarPlayScreenControl>::new::{closure#2}" for v, d in pairs),
            f"{key} missing PlayScreenControl::new::{{closure#2}} at {exp['clos']:#x}",
        )
        results[key] = f"OK(String:{c_str},&str:{c_refstr},OptDbg:{exp['opt']:#x},clos:{exp['clos']:#x})"

    # 3. Windows PE x86_64 (graphwarrust-2.0.60.dll)
    win_dll = os.path.join(ref_root, ".reference", "windows", "graphwarrust-2.0.60.dll")
    if os.path.exists(win_dll):
        win = open(win_dll, "rb").read()
        pe_off = struct.unpack_from("<I", win, 0x3C)[0]
        nsect = struct.unpack_from("<H", win, pe_off + 6)[0]
        opt_sz = struct.unpack_from("<H", win, pe_off + 20)[0]
        sec_off = pe_off + 24 + opt_sz
        wsecs = []
        for i in range(nsect):
            o = sec_off + i * 40
            vsz, rva, rsz, raw = struct.unpack_from("<IIII", win, o + 8)
            wsecs.append((rva, vsz, raw, rsz))

        def rva2fo(r: int) -> int:
            for rva, _, raw, rsz in wsecs:
                if rva <= r < rva + rsz:
                    return raw + (r - rva)
            raise VerificationError(f"Win PE RVA {r:#x} unmapped")

        md64 = Cs(CS_ARCH_X86, CS_MODE_64)
        # Check Option<String>::Debug at RVA 0x1a4660
        opt_ins = list(md64.disasm(win[rva2fo(0x1A4660) : rva2fo(0x1A4660) + 0x58], 0x1A4660))
        check(
            any(i.mnemonic == "cmp" and i.op_str == "rdx, qword ptr [rcx]" for i in opt_ins)
            and any(i.mnemonic == "jno" for i in opt_ins),
            "Win64 RVA 0x1a4660 missing Option<String> niche check",
        )
        # Check String::Display at RVA 0x189fb0 and &str::Display at RVA 0xea790
        c_wstr = win.count(bytes.fromhex("4989d0488b4108488b51104889c1e9"))
        c_wref = win.count(bytes.fromhex("4989d0488b01488b51084889c1e9"))
        check(c_wstr == 55 and c_wref == 62, f"Win64 String/refstr counts {c_wstr}/{c_wref} != 55/62")
        check(b"src/graphwar_remote_event_handler.rs:465" in win, "Win64 missing :465 log string")
        results["windows_pe"] = f"OK(String:{c_wstr},&str:{c_wref},OptDbg:RVA 0x1a4660)"

    return results


def verify_broker_log(elf: Elf, rel_map, sites) -> None:
    """Check the worker's failed-connect arm, not the inline constructor."""
    check([(fn, pc, target) for fn, pc, _, target in sites] == [(0x437CE0, 0x437DC1, 0x906630)],
          "broker log formatter edge")
    def rip(pc, opcode):
        check(elf.read(pc, len(opcode)) == opcode, f"broker opcode at {pc:#x}")
        end = pc + len(opcode) + 4
        return end + struct.unpack("<i", elf.read(end - 4, 4))[0]
    check(rel_map.get(rip(0x437D4A, b"\xff\x15")) == 0x8F40A0
          and rip(0x437D55, b"\x0f\x85") == 0x437E02
          and rel_map.get(rip(0x437E34, b"\xff\x15")) == 0x8F44F0, "connect/constructor branch")
    msg = b"\x1fFailed to connect to broker at \xc0\x01.\0"
    log = b"\x01[\xc0-] src/graphwar_server_broker_handler.rs:62 - \xc0\x01\n\0"
    check(elf.read(rip(0x437D7D, b"\x48\x8d\x35"), len(msg)) == msg
          and elf.read(rip(0x437DCD, b"\x48\x8d\x3d"), len(log)) == log, "broker failure log")


def analyze_all(so_path: str, pkl_path: str) -> Tuple[List[Dict[str, str]], Dict[str, object]]:
    with open(so_path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    check(sha == KNOWN_SO_SHA256, f"Unexpected .so sha256: {sha} != {KNOWN_SO_SHA256}")

    # Verify frozen CLEAN_GAME_SEED_553 integrity
    check(len(CLEAN_GAME_SEED_553) == 553, f"Expected 553 seed FDEs, got {len(CLEAN_GAME_SEED_553)}")
    check(len(set(CLEAN_GAME_SEED_553)) == 553, "Duplicate addresses in CLEAN_GAME_SEED_553")
    seed_sha = hashlib.sha256("\n".join(hex(a) for a in CLEAN_GAME_SEED_553).encode()).hexdigest()
    check(seed_sha == CLEAN_GAME_SEED_SHA256, f"CLEAN_GAME_SEED_553 sha256 mismatch: {seed_sha}")
    clean_g = set(CLEAN_GAME_SEED_553)
    for must_have in (0x4EB830, 0x4EC160):
        check(must_have in clean_g, f"True FDE anchor {must_have:#x} missing from clean_g")
    for must_exclude in (0x4EB86A, 0x4ECCB3, 0x4DEC00, 0x5005B0, 0x438220, 0x438780, 0x438830):
        check(must_exclude not in clean_g, f"Excluded address {must_exclude:#x} present in clean_g")

    elf = Elf(so_path)
    rel_map = elf.relative_relocs()
    fdes = parse_eh_frame_with_lsda(elf)
    check(len(fdes) == EXPECTED_FDE_COUNT, f"Expected {EXPECTED_FDE_COUNT} FDEs, got {len(fdes)}")
    tsec = elf.sec(".text")
    t_lo, t_hi = tsec["addr"], tsec["addr"] + tsec["size"]
    ro_rel = elf.sec(".data.rel.ro")
    rr_lo, rr_hi = ro_rel["addr"], ro_rel["addr"] + ro_rel["size"]

    text_fdes = [(fs, fe, lsda) for fs, fe, lsda in fdes if t_lo <= fs < t_hi]
    check(len(text_fdes) == EXPECTED_TEXT_FDE_COUNT, f"Expected {EXPECTED_TEXT_FDE_COUNT} .text FDEs, got {len(text_fdes)}")
    fde_map = {fs: (fs, fe, lsda) for fs, fe, lsda in fdes}
    all_fde_starts = [fs for fs, _, _ in fdes]

    def fde_of(va: int) -> Optional[int]:
        i = bisect.bisect_right(all_fde_starts, va) - 1
        return fdes[i][0] if i >= 0 and fdes[i][0] <= va < fdes[i][1] else None

    with open(pkl_path, "rb") as f:
        gstarts: Set[int] = set(pickle.load(f))
    check(len(gstarts) == EXPECTED_GHIDRA_STARTS, f"Expected {EXPECTED_GHIDRA_STARTS} Ghidra starts, got {len(gstarts)}")

    # Verify all 553 clean_g entries are true .text FDE starts inside frozen 13,263
    for a in clean_g:
        check(a in fde_map and t_lo <= a < t_hi, f"clean_g entry {a:#x} is not a .text FDE start")
        check(a in gstarts, f"clean_g entry {a:#x} is not in Ghidra 13,263")

    missing_fdes = [(fs, fe, lsda) for fs, fe, lsda in text_fdes if fs not in gstarts]
    check(len(missing_fdes) == EXPECTED_MISSING_TEXT_FDES, f"Expected {EXPECTED_MISSING_TEXT_FDES} missing .text FDEs, got {len(missing_fdes)}")
    missing_set = {fs for fs, _, _ in missing_fdes}

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    got_ctrl_refs = verify_positive_controls(elf, rel_map, fde_map, md)
    all_rr_refs = collect_data_rel_ro_boundaries(elf, rel_map)

    # Full recomputation of C5 over all 1,545 missing .text FDEs from clean_g (553 FDEs)
    orig_like_set: Set[int] = set()
    plus_rip_set: Set[int] = set()
    full_set: Set[int] = set()

    g_rip_sites: Dict[int, List[Tuple[int, int, str, Optional[int]]]] = collections.defaultdict(list)
    g_vt_sites: Dict[int, List[Tuple[int, int, int, int, str]]] = collections.defaultdict(list)
    g_vts_by_target: Dict[int, Set[int]] = collections.defaultdict(set)

    for fs in sorted(clean_g):
        _, fe, _ = fde_map[fs]
        insns = list(md.disasm(elf.read(fs, fe - fs), fs))
        for idx, ins in enumerate(insns):
            mn = ins.mnemonic
            if (mn == "call" or mn.startswith("j")) and ins.operands and ins.operands[0].type == X86_OP_IMM:
                d = ins.operands[0].imm
                if d in missing_set and not (fs <= d < fe):
                    full_set.add(d)
                    if mn in ("call", "jmp"):
                        orig_like_set.add(d)
                        plus_rip_set.add(d)
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    tva = ins.address + ins.size + op.mem.disp
                    if tva in missing_set:
                        plus_rip_set.add(tva)
                        full_set.add(tva)
                        # Trace how the taken function pointer is used (next call/jmp sink)
                        sink: Optional[int] = None
                        for j in range(idx + 1, min(len(insns), idx + 40)):
                            i2 = insns[j]
                            if i2.mnemonic in ("call", "jmp") and i2.operands:
                                if i2.operands[0].type == X86_OP_IMM:
                                    sink = i2.operands[0].imm
                                elif i2.operands[0].type == X86_OP_MEM and i2.operands[0].mem.base == X86_REG_RIP:
                                    slot = i2.address + i2.size + i2.operands[0].mem.disp
                                    sink = rel_map.get(slot, slot)
                                if sink is not None:
                                    break
                        g_rip_sites[tva].append((fs, ins.address, f"{mn} {ins.op_str}", sink))
                    if tva in rel_map and rel_map[tva] in missing_set:
                        orig_like_set.add(rel_map[tva])
                        plus_rip_set.add(rel_map[tva])
                        full_set.add(rel_map[tva])
                    if rr_lo <= tva < rr_hi:
                        for fn_va, vt_va, off, kind in walk_vtable_targets(
                            elf, rel_map, tva, t_lo, t_hi, rr_lo, rr_hi, all_rr_refs
                        ):
                            if fn_va in missing_set:
                                full_set.add(fn_va)
                                g_vt_sites[fn_va].append((fs, ins.address, vt_va, off, kind))
                                g_vts_by_target[fn_va].add(vt_va)

    # Outgoing edges from all 1,545 missing .text FDEs to clean_g
    for fs, fe, _ in missing_fdes:
        for ins in md.disasm(elf.read(fs, fe - fs), fs):
            mn = ins.mnemonic
            if (mn == "call" or mn.startswith("j")) and ins.operands and ins.operands[0].type == X86_OP_IMM:
                d = ins.operands[0].imm
                if d in clean_g and not (fs <= d < fe):
                    full_set.add(fs)
                    if mn in ("call", "jmp"):
                        orig_like_set.add(fs)
                        plus_rip_set.add(fs)
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    tva = ins.address + ins.size + op.mem.disp
                    if tva in clean_g:
                        full_set.add(fs)
                    if tva in rel_map and rel_map[tva] in clean_g:
                        orig_like_set.add(fs)
                        plus_rip_set.add(fs)
                        full_set.add(fs)

    check(len(orig_like_set) == EXPECTED_ORIG_LIKE_ON_G, f"orig_like(G)={len(orig_like_set)} != {EXPECTED_ORIG_LIKE_ON_G}")
    check(len(plus_rip_set) == EXPECTED_PLUS_RIP_ON_G, f"plus_rip(G)={len(plus_rip_set)} != {EXPECTED_PLUS_RIP_ON_G}")
    check(len(full_set) == EXPECTED_FULL_ON_G, f"full(G)={len(full_set)} != {EXPECTED_FULL_ON_G}")

    missed_rip_9 = sorted(plus_rip_set - orig_like_set)
    missed_vt_12 = sorted(full_set - plus_rip_set)
    check(tuple(missed_rip_9) == TARGET_9, f"RIP-lea misses {[hex(x) for x in missed_rip_9]} != TARGET_9")
    check(tuple(missed_vt_12) == NEW_12, f"vtable/jcc misses {[hex(x) for x in missed_vt_12]} != NEW_12")
    for bleed in ADJACENT_VTABLE_BLEEDS:
        check(bleed not in full_set, f"Adjacent-vtable bleed {bleed:#x} leaked into full_set!")

    # Whole-ELF scan for all 21 targets (direct calls, RIP-rel refs to target, RIP-rel refs to target vtables, reloc slots)
    all_21 = sorted(SPEC_21.keys())
    all_21_set = set(all_21)
    rel_slots_21: Dict[int, List[int]] = collections.defaultdict(list)
    for slot, add in rel_map.items():
        if add in all_21_set:
            rel_slots_21[add].append(slot)

    # Map every G-referenced vtable VA of the 12 vtable targets for whole-ELF site counting
    watch_vts: Dict[int, Set[int]] = collections.defaultdict(set)
    for t in NEW_12:
        for vt_va in g_vts_by_target[t]:
            watch_vts[vt_va].add(t)
        # Also include parent vtable if reached via supertrait (e.g. 0x9534e8 for 0x91e6d0)
        for _, _, vt_va, _, kind in g_vt_sites[t]:
            if kind.startswith("supertrait:"):
                parent_vt = int(kind.split(":")[1].split("+")[0], 16)
                watch_vts[parent_vt].add(t)

    elf_direct_calls: Dict[int, List[int]] = collections.defaultdict(list)
    elf_rip_sites: Dict[int, List[Tuple[Optional[int], int]]] = collections.defaultdict(list)
    elf_vt_sites: Dict[int, List[Tuple[Optional[int], int]]] = collections.defaultdict(list)

    # Scan executable sections at decoded instruction boundaries.
    md_scan = Cs(CS_ARCH_X86, CS_MODE_64)
    md_scan.detail = True
    md_scan.skipdata = True
    watch_vt_set = set(watch_vts.keys())
    for sec in elf.exec_sections():
        code = elf.data[sec["offset"] : sec["offset"] + sec["size"]]
        for ins in md_scan.disasm(code, sec["addr"]):
            if not ins.operands:
                continue
            mn = ins.mnemonic
            op0 = ins.operands[0]
            if (mn == "call" or mn.startswith("j")) and op0.type == X86_OP_IMM:
                if op0.imm in all_21_set:
                    elf_direct_calls[op0.imm].append(ins.address)
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    tgt = ins.address + ins.size + op.mem.disp
                    if tgt in all_21_set:
                        elf_rip_sites[tgt].append((fde_of(ins.address), ins.address))
                    if tgt in watch_vt_set:
                        owner = fde_of(ins.address)
                        for m in watch_vts[tgt]:
                            elf_vt_sites[m].append((owner, ins.address))

    # Build verified rows for all 21 FDEs
    rows: List[Dict[str, str]] = []
    for addr in all_21:
        spec = SPEC_21[addr]
        fs, fe, lsda = fde_map[addr]
        check(fs not in gstarts, f"Off-denominator violation: {fs:#x} is in Ghidra 13,263!")
        verify_fde_body(elf, rel_map, fs, fe, str(spec["body_kind"]), md)

        dcalls = len(elf_direct_calls[addr])
        rslots = sorted(rel_slots_21[addr])
        check(dcalls == 0, f"Unexpected direct call/jmp to {addr:#x}: {elf_direct_calls[addr]}")

        if spec["group"] == "target9_rip_lea":
            check(len(rslots) == 0, f"Target9 {addr:#x} unexpectedly has reloc slots: {rslots}")
            gs = g_rip_sites[addr]
            if addr == 0x435FC0:
                verify_broker_log(elf, rel_map, gs)
            g_fdes = sorted({x[0] for x in gs})
            g_sites = len(gs)
            check(g_sites > 0, f"Target9 {addr:#x} has 0 G sites")
            # Verify EVERY G site feeds a known std formatting/panic sink
            sink_counts: Dict[str, int] = collections.Counter()
            for gf, ia, asm, sink in gs:
                check(
                    sink in FMT_SINKS,
                    f"Target9 {addr:#x} site {ia:#x} in {gf:#x} has unexpected sink {hex(sink) if sink else None}",
                )
                sink_counts[f"{FMT_SINKS[sink]}({sink:#x})"] += 1
            usage = "core::fmt::rt::Argument.formatter -> " + ", ".join(
                f"{k} x{v}" for k, v in sorted(sink_counts.items())
            )
            tot_sites = len(elf_rip_sites[addr])
            tot_fdes = len({f for f, _ in elf_rip_sites[addr] if f is not None})
        else:
            check(len(rslots) > 0, f"Vtable-chain FDE {addr:#x} unexpectedly has 0 reloc slots")
            gvs = g_vt_sites[addr]
            g_fdes = sorted({x[0] for x in gvs})
            g_sites = len({(x[0], x[1]) for x in gvs})
            vdesc = sorted({f"{vt:#x}+{off:#x}({k})" for _, _, vt, off, k in gvs})
            usage = "vtable method slot [" + ",".join(vdesc[:3]) + (f",...(+{len(vdesc)-3})" if len(vdesc) > 3 else "") + "]"
            if addr == 0x3DCB90:
                usage += " + je/jne WeakCaller::call(0x3d22a0)"
            tot_sites = len(elf_vt_sites[addr])
            tot_fdes = len({f for f, _ in elf_vt_sites[addr] if f is not None})

        rows.append(
            {
                "fde_start": f"{fs:#x}",
                "fde_end": f"{fe:#x}",
                "fde_size": f"{fe - fs:#x}",
                "has_lsda": str(lsda is not None).lower(),
                "in_ghidra_13263": "false",
                "discovery_group": str(spec["group"]),
                "miss_root_cause": str(spec["root_cause"]),
                "identity_kind": str(spec["kind"]),
                "certainty": str(spec["certainty"]),
                "evidence_grade": "观测",
                "concrete_symbol": str(spec["symbol"]),
                "direct_call_count": str(dcalls),
                "reloc_slot_count": str(len(rslots)),
                "g_source_fdes": str(len(g_fdes)),
                "g_source_sites": str(g_sites),
                "total_elf_fdes": str(tot_fdes),
                "total_elf_sites": str(tot_sites),
                "pointer_usage": usage,
                "cross_platform_evidence": str(spec["xplat"]),
                "has_missing_src_behavior": "false",
                "src_parity_note": str(spec["src_note"]),
            }
        )

    meta: Dict[str, object] = {
        "got_ctrl_refs": got_ctrl_refs,
        "orig_like_on_g": len(orig_like_set),
        "plus_rip_on_g": len(plus_rip_set),
        "full_on_g": len(full_set),
        "missed_rip_9": len(missed_rip_9),
        "missed_vt_12": len(missed_vt_12),
        "gstarts": gstarts,
    }
    return rows, meta


def validate_rows(rows: Sequence[Dict[str, str]], gstarts: Set[int]) -> None:
    """Strict structural & semantic validator (never relies on `assert`, safe under `python -O`)."""
    check(len(rows) == 21, f"Expected 21 rows, got {len(rows)}")
    addrs = [int(r["fde_start"], 16) for r in rows]
    check(addrs == sorted(SPEC_21.keys()), "Row address list differs from verified 21 C5-missed FDEs")

    g_counts = collections.Counter(r["discovery_group"] for r in rows)
    check(
        g_counts == {"target9_rip_lea": 9, "newly_discovered_vtable_jcc": 12},
        f"Unexpected discovery_group counts: {dict(g_counts)}",
    )
    for r in rows:
        a = int(r["fde_start"], 16)
        check(r["in_ghidra_13263"] == "false" and a not in gstarts, f"{r['fde_start']}: must remain off-denominator (outside 13,263)")
        check(r["evidence_grade"] in VALID_GRADES, f"{r['fde_start']}: invalid evidence_grade {r['evidence_grade']!r}")
        check(r["concrete_symbol"] == str(SPEC_21[a]["symbol"]), f"{r['fde_start']}: concrete_symbol mismatch")
        check(r["src_parity_note"] == str(SPEC_21[a]["src_note"]), f"{r['fde_start']}: source note mismatch")
        check(r["has_missing_src_behavior"] == "false", f"{r['fde_start']}: unexpected missing src/ behavior flag")
        check(int(r["direct_call_count"]) == 0, f"{r['fde_start']}: direct_call_count must be 0")
        if r["discovery_group"] == "target9_rip_lea":
            check(int(r["reloc_slot_count"]) == 0, f"{r['fde_start']}: target9_rip_lea must have reloc_slot_count == 0")
            check(r["identity_kind"] == "std_fmt_impl", f"{r['fde_start']}: target9 must be std_fmt_impl")
        else:
            check(int(r["reloc_slot_count"]) > 0, f"{r['fde_start']}: vtable-chain row must have reloc_slot_count > 0")
        check(int(r["g_source_fdes"]) > 0 and int(r["g_source_sites"]) > 0, f"{r['fde_start']}: must have >0 G sources")
        check(
            int(r["g_source_fdes"]) <= int(r["total_elf_fdes"]) and int(r["g_source_sites"]) <= int(r["total_elf_sites"]),
            f"{r['fde_start']}: G source counts must not exceed whole-ELF counts",
        )

    by_addr = {int(r["fde_start"], 16): r for r in rows}
    check(int(by_addr[0x43AE00]["g_source_fdes"]) == 27, f"0x43ae00 expected 27 G FDEs, got {by_addr[0x43AE00]['g_source_fdes']}")
    check(int(by_addr[0x3E7880]["g_source_fdes"]) == 1, "0x3e7880 expected 1 G FDE")
    check(by_addr[0x3DCB90]["identity_kind"] == "game_closure_icf" and by_addr[0x3DCB90]["certainty"] == "closed_icf", "0x3dcb90 must be game_closure_icf / closed_icf")


def run_negative_tests(rows: List[Dict[str, str]], gstarts: Set[int]) -> int:
    """Confirm validate_rows() rejects corrupted/misclassified inputs (runs even under `python -O`)."""
    tests: List[Tuple[str, List[Dict[str, str]]]] = []

    # 1. Dropping a row
    tests.append(("drop_row", rows[:-1]))

    # 2. Putting an in-denominator Ghidra 13,263 address into the off-denominator TSV
    m2 = [dict(r) for r in rows]
    m2[0]["fde_start"] = "0x3a22f0"
    tests.append(("in_denominator_contamination", m2))

    # 3. Falsely marking a row as having missing src/ behavior
    m3 = [dict(r) for r in rows]
    m3[2]["has_missing_src_behavior"] = "true"
    tests.append(("false_missing_src_behavior", m3))

    # 4. Falsely equating address-taking with direct calling on a target9 row
    m4 = [dict(r) for r in rows]
    for r in m4:
        if r["fde_start"] == "0x43ae00":
            r["direct_call_count"] = "27"
    tests.append(("false_direct_call_on_rip_lea", m4))

    # 5. Invalid evidence grade
    m5 = [dict(r) for r in rows]
    m5[0]["evidence_grade"] = "confirmed"
    tests.append(("invalid_evidence_grade", m5))

    # 6. Injecting an adjacent-vtable bleed (0x43c730) as a fake 22nd row
    m6 = [dict(r) for r in rows]
    bleed_row = dict(rows[0])
    bleed_row["fde_start"] = "0x43c730"
    m6.append(bleed_row)
    tests.append(("adjacent_vtable_bleed_injection", m6))

    # 7. Swapping concrete_symbol between two rows (0x3e7880 <-> 0x43ae00)
    m7 = [dict(r) for r in rows]
    i_opt = next(i for i, r in enumerate(m7) if r["fde_start"] == "0x3e7880")
    i_str = next(i for i, r in enumerate(m7) if r["fde_start"] == "0x43ae00")
    m7[i_opt]["concrete_symbol"], m7[i_str]["concrete_symbol"] = (
        m7[i_str]["concrete_symbol"],
        m7[i_opt]["concrete_symbol"],
    )
    tests.append(("symbol_swap_between_rows", m7))

    m8 = [dict(r) for r in rows]
    broker = next(r for r in m8 if r["fde_start"] == "0x435fc0")
    broker["src_parity_note"] = "ServerBrokerRequestConnectionClient::new"
    tests.append(("broker_worker_changed_to_constructor", m8))

    for name, mutated in tests:
        rejected = False
        try:
            validate_rows(mutated, gstarts)
        except VerificationError:
            rejected = True
        if not rejected:
            raise VerificationError(f"Negative test {name!r} FAILED: validator accepted corrupted input!")
    return len(tests)


def format_tsv(header: Sequence[str], rows: Sequence[Dict[str, str]]) -> str:
    lines = ["\t".join(header)]
    for r in rows:
        lines.append("\t".join(r[c] for c in header))
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Campaign v2 Task F verifier for C5-missed off-denominator FDEs")
    ap.add_argument("--so", default=None, help="Path to libgraphwarrust.so")
    ap.add_argument("--funcstarts", default=None, help="Path to funcstarts_ghidra_va.pkl")
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/v2_task_f_c5missed.tsv")
    ap.add_argument("--check", action="store_true", help="Verify TSV matches fresh binary audit + run negative tests")
    ap.add_argument("--skip-xplat", action="store_true", help="Skip optional cross-platform binary verification")
    args = ap.parse_args(argv)

    if not args.write and not args.check:
        args.check = True

    so_path = find_so(args.so)
    pkl_path = find_funcstarts_pkl(args.funcstarts)
    rows, meta = analyze_all(so_path, pkl_path)
    gstarts = meta["gstarts"]
    check(isinstance(gstarts, set), "Internal error: gstarts missing")
    validate_rows(rows, gstarts)  # type: ignore[arg-type]
    neg_count = run_negative_tests(rows, gstarts)  # type: ignore[arg-type]

    xplat: Dict[str, str] = {}
    if not args.skip_xplat:
        xplat = verify_cross_platform(find_ref_root())

    expected = format_tsv(HEADER, rows)
    if args.write:
        os.makedirs(os.path.dirname(TSV_PATH), exist_ok=True)
        with open(TSV_PATH, "w", encoding="utf-8", newline="\n") as f:
            f.write(expected)
        print(f"Wrote {len(rows)} rows to {TSV_PATH}")

    if args.check:
        check(os.path.exists(TSV_PATH), f"Missing {TSV_PATH}; run with --write first")
        with open(TSV_PATH, "r", encoding="utf-8") as f:
            actual = f.read()
        check(actual == expected, f"{TSV_PATH} differs from fresh binary recomputation!")
        print(
            f"OK: 21/21 Task F C5-missed off-denominator FDEs verified byte-for-byte "
            f"(target9_rip_lea=9, newly_discovered_vtable_jcc=12; clean_G=553 -> "
            f"orig_like={meta['orig_like_on_g']}, +rip={meta['plus_rip_on_g']}, full={meta['full_on_g']} "
            f"/ {EXPECTED_MISSING_TEXT_FDES} missing .text FDEs; 0 in Ghidra 13263; 0 missing src/ behavior; "
            f"ctrl 0x9bac98={meta['got_ctrl_refs']} refs; neg_tests={neg_count}/{neg_count} PASS; "
            f"xplat={xplat})"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
