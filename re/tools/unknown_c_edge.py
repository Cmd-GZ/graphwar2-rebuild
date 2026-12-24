#!/usr/bin/env python3
"""Independent binary audit & verifier for Task C Edge (97 high-risk unknown targets) + C5 pre-audit.

Covers the exact 97 frozen targets from `task_c_edge.tsv`:
  - C2: 88 inside-FDE rows (37 instruction-boundary + 51 co-parent mid-instruction) across 26 parent FDEs.
        NEVER assumes "inside FDE == bad slice": distinguishes 84 pure internal splits
        (`na:other / dup:ghidra-split`, `ext_ref_count=0`) from 4 genuine multi-entry
        `ring-0.17.8` assembly subroutines (`0x64d4f0`, `0x64d5fa`, `0x64e921`, `0x65ea14`,
        `is_independent_entry=true`, `na:other / third-party`).
  - C3: 9 uncovered no-FDE rows (`0x64e360, 0x64e367, 0x64e3e0, 0x64e3e7, 0x64e400` =
        `ring-0.17.8` AES-NI key-expansion leaf helpers; `0x94ea98, 0x94eaf8` = LLVM
        `libunwind` register restore/save asm; `0x94eb50, 0x94eb70` = glibc `libc_nonshared.a`
        `stat64`/`fstat64` shims, proving `global_triage`'s `1571` callers on `0x94eb70` is a
        `bisect_right` tail-clamping artifact over `.plt` + `__lcxx_override`).
  - C4: Parent FDE provenance recorded separately for every row (`parent_fde`, `parent_in_gt`,
        `parent_identity`, `parent_identity_unknown`, `ext_ref_count`, `lsda_lpad_match`).
  - C5: Read-only pre-audit of all 1,545 `.text` FDE starts absent from Ghidra's frozen 13,263
        starts (without modifying the frozen 13,263 denominator).

Usage:
    .reference/venv/bin/python re/tools/unknown_c_edge.py --write
    .reference/venv/bin/python re/tools/unknown_c_edge.py --write-c5
    .reference/venv/bin/python re/tools/unknown_c_edge.py --check
"""

from __future__ import annotations

import argparse
import bisect
import collections
import hashlib
import os
import pickle
import struct
import subprocess
import sys
from typing import Dict, List, Optional, Set, Tuple

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

HERE = os.path.dirname(os.path.abspath(__file__))
RE_DIR = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(RE_DIR)
TSV_PATH = os.path.join(RE_DIR, "fixtures", "unknown_c_edge.tsv")
C5_TSV_PATH = os.path.join(RE_DIR, "fixtures", "c5_missing_fde_preaudit.tsv")
GT_PATH = os.path.join(RE_DIR, "fixtures", "global_triage.tsv")
KNOWN_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
EXPECTED_FDE_COUNT = 13430
EXPECTED_TEXT_FDE_COUNT = 13426
EXPECTED_GHIDRA_STARTS = 13263
EXPECTED_C5_MISSING = 1545

# Positive controls per AGENTS.md §4
POS_GOT_SLOT = 0x9BAC98
POS_GOT_ADDEND = 0x3C2530
POS_LOC_FUNC = 0x4ED670
POS_LOC_EXPECTED = ("src/math_function.rs", 75, 10)

sys.path.insert(0, HERE)
from loc_xrefs import Elf, _pe_decode, _uleb  # noqa: E402

C5_UPSTREAM_LAYERS = frozenset(
    {
        "L1-ledger",
        "L1-location",
        "L6-callback",
        "L6-classdb",
        "L6-codec",
        "L6-diagnostic",
        "L6-drawer",
        "L6-entry",
        "L6-fde",
        "L6-level-once",
        "L6-manager",
        "L6-once",
        "L6-panic",
        "L6-register",
        "L6-replay",
        "L6-startup",
        "L6-subscriber",
        "L6-weak",
    }
)


def require(cond: bool, msg: object = "") -> None:
    if not cond:
        raise AssertionError(msg)

HEADER = [
    "addr",
    "orig_sub",
    "ghidra_size",
    "in_task_b",
    "pos_kind",
    "elf_section",
    "is_independent_entry",
    "verdict",
    "proposed_cls",
    "proposed_sub",
    "evidence_grade",
    "cfg_role",
    "parent_fde",
    "parent_in_gt",
    "parent_identity",
    "parent_identity_unknown",
    "ext_ref_count",
    "lsda_lpad_match",
    "concrete_symbol",
    "evidence_detail",
]

C5_HEADER = [
    "fde_start",
    "fde_end",
    "fde_size",
    "has_lsda",
    "loc_family",
    "category",
    "reloc_slots",
    "game_callers",
    "game_callees",
    "note",
]

# Exact 97 frozen Task C Edge targets: (addr, orig_sub, ghidra_size, parent_lo, parent_hi, in_task_b, pos_kind)
FROZEN_97: List[Tuple[int, str, int, int, int, int, str]] = [
    (0x485C10, "no-evidence", 0x6E, 0x485BB0, 0x485D1B, 0, "insn_boundary"),
    (0x485C7E, "no-evidence", 0xA2, 0x485BB0, 0x485D1B, 0, "mid_insn"),
    (0x4D90DF, "no-evidence", 0x61, 0x4D8FF0, 0x4D90E0, 0, "mid_insn"),
    (0x501655, "no-evidence", 0x31B, 0x5015F0, 0x501970, 0, "insn_boundary"),
    (0x508137, "no-evidence", 0x79, 0x507F90, 0x508492, 0, "mid_insn"),
    (0x5081B0, "no-evidence", 0x87, 0x507F90, 0x508492, 0, "insn_boundary"),
    (0x508237, "no-evidence", 0x10, 0x507F90, 0x508492, 0, "insn_boundary"),
    (0x508247, "no-evidence", 0x30, 0x507F90, 0x508492, 0, "mid_insn"),
    (0x508277, "no-evidence", 0xE5, 0x507F90, 0x508492, 0, "mid_insn"),
    (0x508448, "no-evidence", 0x58, 0x507F90, 0x508492, 0, "mid_insn"),
    (0x508733, "no-evidence", 0xD, 0x5085C0, 0x508735, 0, "insn_boundary"),
    (0x5088AC, "no-evidence", 0x49, 0x508740, 0x508906, 0, "mid_insn"),
    (0x5088F5, "no-evidence", 0x1B, 0x508740, 0x508906, 0, "insn_boundary"),
    (0x50908D, "str-weak-game", 0x163, 0x508FB0, 0x50908F, 1, "mid_insn"),
    (0x521120, "no-evidence", 0x4A, 0x5210B0, 0x5211D6, 0, "insn_boundary"),
    (0x52116A, "no-evidence", 0x76, 0x5210B0, 0x5211D6, 0, "mid_insn"),
    (0x521BC0, "no-evidence", 0x3D, 0x521B50, 0x521C99, 0, "insn_boundary"),
    (0x521BFD, "no-evidence", 0x5B, 0x521B50, 0x521C99, 0, "mid_insn"),
    (0x521C58, "no-evidence", 0x48, 0x521B50, 0x521C99, 0, "mid_insn"),
    (0x5246D6, "no-evidence", 0x6A, 0x524660, 0x524841, 0, "mid_insn"),
    (0x524740, "no-evidence", 0x1A, 0x524660, 0x524841, 0, "insn_boundary"),
    (0x52475A, "no-evidence", 0xF6, 0x524660, 0x524841, 0, "mid_insn"),
    (0x525450, "no-evidence", 0x4D, 0x525410, 0x525527, 0, "insn_boundary"),
    (0x52549D, "no-evidence", 0x93, 0x525410, 0x525527, 0, "mid_insn"),
    (0x5279B0, "no-evidence", 0x25, 0x527930, 0x527AFC, 0, "insn_boundary"),
    (0x5279D5, "no-evidence", 0xDE, 0x527930, 0x527AFC, 0, "mid_insn"),
    (0x527AB3, "no-evidence", 0x4D, 0x527930, 0x527AFC, 0, "mid_insn"),
    (0x531CC6, "no-evidence", 0x80, 0x531B70, 0x531EF5, 0, "mid_insn"),
    (0x531D46, "no-evidence", 0xE6, 0x531B70, 0x531EF5, 0, "mid_insn"),
    (0x531E2C, "no-evidence", 0x7F, 0x531B70, 0x531EF5, 0, "mid_insn"),
    (0x531EAB, "no-evidence", 0x3B, 0x531B70, 0x531EF5, 0, "mid_insn"),
    (0x531EE6, "no-evidence", 0x1A, 0x531B70, 0x531EF5, 0, "insn_boundary"),
    (0x59D788, "no-evidence", 0x75, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59D7FD, "no-evidence", 0x5A, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59D857, "no-evidence", 0x6D, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59D8C4, "no-evidence", 0x33, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59D8F7, "no-evidence", 0x14, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59D90B, "no-evidence", 0xB1, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59D9BC, "no-evidence", 0xA, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59D9C6, "no-evidence", 0x5, 0x59D730, 0x59DA80, 0, "insn_boundary"),
    (0x59D9CB, "no-evidence", 0xA, 0x59D730, 0x59DA80, 0, "insn_boundary"),
    (0x59D9D5, "no-evidence", 0x12, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59D9E7, "no-evidence", 0x16, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59D9FD, "no-evidence", 0x16, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59DA13, "no-evidence", 0x16, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59DA29, "no-evidence", 0xA, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59DA33, "no-evidence", 0x32, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59DA65, "no-evidence", 0x1B, 0x59D730, 0x59DA80, 0, "mid_insn"),
    (0x59E4B7, "no-evidence", 0x93, 0x59DAE0, 0x59E773, 0, "mid_insn"),
    (0x59E54A, "no-evidence", 0x71, 0x59DAE0, 0x59E773, 0, "insn_boundary"),
    (0x59E5BB, "no-evidence", 0x38, 0x59DAE0, 0x59E773, 0, "insn_boundary"),
    (0x59E5F3, "no-evidence", 0x1E, 0x59DAE0, 0x59E773, 0, "insn_boundary"),
    (0x59E611, "no-evidence", 0x29, 0x59DAE0, 0x59E773, 0, "insn_boundary"),
    (0x59E72F, "no-evidence", 0x1F, 0x59DAE0, 0x59E773, 0, "insn_boundary"),
    (0x59E74E, "no-evidence", 0x32, 0x59DAE0, 0x59E773, 0, "insn_boundary"),
    (0x59E786, "no-evidence", 0x7B, 0x59E780, 0x59E938, 0, "mid_insn"),
    (0x59E801, "no-evidence", 0x64, 0x59E780, 0x59E938, 0, "mid_insn"),
    (0x59E865, "no-evidence", 0xC0, 0x59E780, 0x59E938, 0, "mid_insn"),
    (0x59E925, "no-evidence", 0x1B, 0x59E780, 0x59E938, 0, "insn_boundary"),
    (0x59F449, "no-evidence", 0x12A, 0x59F0E0, 0x59FB1A, 0, "insn_boundary"),
    (0x59F573, "no-evidence", 0x54, 0x59F0E0, 0x59FB1A, 0, "insn_boundary"),
    (0x59F855, "no-evidence", 0x25, 0x59F0E0, 0x59FB1A, 0, "insn_boundary"),
    (0x59F87A, "no-evidence", 0x5E, 0x59F0E0, 0x59FB1A, 0, "mid_insn"),
    (0x59F8D8, "no-evidence", 0x68, 0x59F0E0, 0x59FB1A, 0, "mid_insn"),
    (0x64D4F0, "no-evidence", 0x90, 0x64D4A0, 0x64D578, 0, "insn_boundary"),
    (0x64D5FA, "no-evidence", 0x96, 0x64D580, 0x64D688, 0, "insn_boundary"),
    (0x64E360, "no-evidence", 0x7, 0x0, 0x0, 0, "no_fde"),
    (0x64E367, "no-evidence", 0x79, 0x0, 0x0, 0, "no_fde"),
    (0x64E3E0, "no-evidence", 0x7, 0x0, 0x0, 0, "no_fde"),
    (0x64E3E7, "no-evidence", 0x19, 0x0, 0x0, 0, "no_fde"),
    (0x64E400, "no-evidence", 0x20, 0x0, 0x0, 0, "no_fde"),
    (0x64E921, "no-evidence", 0x9F, 0x64E900, 0x64E9BD, 0, "insn_boundary"),
    (0x65E944, "no-evidence", 0xD0, 0x65CF00, 0x65F141, 0, "insn_boundary"),
    (0x65EA14, "no-evidence", 0x76C, 0x65CF00, 0x65F141, 0, "insn_boundary"),
    (0x84FEBD, "no-evidence", 0x66, 0x84FE80, 0x84FF2B, 0, "mid_insn"),
    (0x84FF23, "no-evidence", 0xD, 0x84FE80, 0x84FF2B, 0, "insn_boundary"),
    (0x8617C0, "no-evidence", 0x23, 0x861710, 0x8618D0, 0, "insn_boundary"),
    (0x8617E3, "no-evidence", 0xED, 0x861710, 0x8618D0, 0, "insn_boundary"),
    (0x8693ED, "no-evidence", 0x99, 0x868E90, 0x86C419, 0, "mid_insn"),
    (0x869486, "no-evidence", 0x72, 0x868E90, 0x86C419, 0, "mid_insn"),
    (0x8694F8, "no-evidence", 0xC8, 0x868E90, 0x86C419, 0, "mid_insn"),
    (0x8695C0, "no-evidence", 0x6C, 0x868E90, 0x86C419, 0, "mid_insn"),
    (0x86962C, "no-evidence", 0x41, 0x868E90, 0x86C419, 0, "mid_insn"),
    (0x86966D, "no-evidence", 0x153, 0x868E90, 0x86C419, 0, "mid_insn"),
    (0x86990D, "no-evidence", 0xD3, 0x868E90, 0x86C419, 0, "mid_insn"),
    (0x8699E0, "no-evidence", 0x119, 0x868E90, 0x86C419, 0, "insn_boundary"),
    (0x869AF9, "no-evidence", 0x160, 0x868E90, 0x86C419, 0, "mid_insn"),
    (0x869C59, "no-evidence", 0x123, 0x868E90, 0x86C419, 0, "insn_boundary"),
    (0x869D7C, "no-evidence", 0x18, 0x868E90, 0x86C419, 0, "mid_insn"),
    (0x86B96C, "no-evidence", 0x1F7, 0x868E90, 0x86C419, 0, "mid_insn"),
    (0x875235, "no-evidence", 0x260, 0x875110, 0x8757FE, 0, "insn_boundary"),
    (0x875495, "no-evidence", 0x36B, 0x875110, 0x8757FE, 0, "insn_boundary"),
    (0x882D9E, "no-evidence", 0x82, 0x882D80, 0x882DF7, 0, "insn_boundary"),
    (0x94EA98, "no-evidence", 0x60, 0x0, 0x0, 0, "no_fde"),
    (0x94EAF8, "no-evidence", 0x58, 0x0, 0x0, 0, "no_fde"),
    (0x94EB50, "no-evidence", 0x20, 0x0, 0x0, 0, "no_fde"),
    (0x94EB70, "no-evidence", 0x10, 0x0, 0x0, 0, "no_fde"),
]

# Parent FDE provenance table (C4): every claim below is machine-verified by verify_parent_fdes().
# Fields: (parent_identity, parent_identity_unknown, checks)
PARENT_META: Dict[int, Dict[str, object]] = {
    0x485BB0: {
        "identity": "unknown hashbrown::raw::RawTable<24B>::drop [callers GraphwarTextureLoader::new,drop_slow]",
        "unknown": True,
        "must_call_got": [0x528070, 0x88D750],
        "must_have_mnem": ["pmovmskb"],
    },
    0x4D8FF0: {
        "identity": "graphwar_setup_control::GraphwarSetupControl::ready::{{closure}}",
        "unknown": False,
        "must_loc_files": ["src/graphwar_game_client.rs", "src/graphwar_setup_control.rs"],
    },
    0x5015F0: {
        "identity": "unknown drop-glue (11x __rust_dealloc + 0x7a2be0; callers 0x501970,0x502070)",
        "unknown": True,
        "must_call_got": [0x528070, 0x7A2BE0],
    },
    0x507F90: {
        "identity": "std::io::read_to_string::append_to_string::<flate2::read::GzDecoder<...>> [core/src/io/borrowed_buf.rs:278]",
        "unknown": False,
        "must_loc_substr": ["library/core/src/io/borrowed_buf.rs"],
        "must_call_direct": [0x3E8200, 0x5085C0],
    },
    0x5085C0: {
        "identity": "std::io::default_read_to_end::<flate2::read::GzDecoder<...>> [std/src/io/mod.rs:432]",
        "unknown": False,
        "must_loc_substr": ["library/std/src/io/mod.rs"],
        "must_call_direct": [0x3E8200],
    },
    0x508740: {
        "identity": "unknown std::io/chunked_transfer-1.5.0 helper (calls 0x506600 encoder.rs; caller 0x3e5dd0<-tiny_http)",
        "unknown": True,
        "must_call_direct": [0x506600],
    },
    0x508FB0: {
        "identity": "<std::io::Write::write_fmt::Adapter<W> as core::fmt::Write>::write_char [vt=0x961d88]",
        "unknown": False,
        "vtable_slot": (0x961D88, 0x20, 0x10, 0x8),
        "must_call_direct": [0x508CE0],
    },
    0x5210B0: {
        "identity": "unknown drop-glue (Vec<4B>+RawTable<40B>; callers GraphwarFunctionEvolutionator::new,Rc::new_cyclic_in)",
        "unknown": True,
        "must_call_got": [0x528070],
        "must_have_mnem": ["pmovmskb"],
    },
    0x521B50: {
        "identity": "core::ptr::drop_in_place<graphwarrust::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6>",
        "unknown": False,
        "must_call_got": [0x528070],
        "must_have_mnem": ["pmovmskb"],
    },
    0x524660: {
        "identity": "alloc::rc::Rc::<core::cell::RefCell<graphwarrust::graphwar_color_manager::GraphwarColorManager>>::drop_slow [GOT=0x9bae60,rcbox=0x90]",
        "unknown": False,
        "got_slot": 0x9BAE60,
        "rcbox_size": 0x90,
        "vtable_pair": (0x9583B8, 128, 8),
    },
    0x525410: {
        "identity": "alloc::rc::Rc::<core::cell::RefCell<graphwarrust::graphwar_module_container::GraphwarModuleContainer>>::drop_slow [GOT=0x9bab40,rcbox=0x48]",
        "unknown": False,
        "got_slot": 0x9BAB40,
        "rcbox_size": 0x48,
        "must_have_mnem": ["pmovmskb"],
    },
    0x527930: {
        "identity": "alloc::rc::Rc::<core::cell::RefCell<graphwarrust::graphwar_server_connection_handler::GraphwarServerConnectionHandler>>::drop_slow [GOT=0x9baeb0,rcbox=0x98]",
        "unknown": False,
        "got_slot": 0x9BAEB0,
        "rcbox_size": 0x98,
        "vtable_pair": (0x9583F8, 136, 8),
    },
    0x531B70: {
        "identity": "unknown drop-glue (__rust_dealloc only; caller 0x534470 in rustls/reqwest region)",
        "unknown": True,
        "must_call_got": [0x528070],
    },
    0x59D730: {
        "identity": "unknown third-party switch helper (callers 0x59dae0,0x5a3960,0x5a3b20 in rustls/reqwest region)",
        "unknown": True,
        "must_call_direct": [0x533570],
    },
    0x59DAE0: {
        "identity": "unknown rustls-0.23.12 TLS helper (caller 0x536880 tls-handshake; callee 0x5dd020 deframer.rs:421)",
        "unknown": True,
        "must_call_got": [0x5DD020],
        "must_call_direct": [0x59D730],
    },
    0x59E780: {
        "identity": "reqwest-0.12.5::connect::verbose escape formatter [GOT=0x9bd098,str=b\"\\n\\r\\t\\0\"]",
        "unknown": False,
        "got_slot": 0x9BD098,
        "must_str_substr": ['b"\\n\\r\\t\\0'],
    },
    0x59F0E0: {
        "identity": "unknown reqwest-0.12.5/src/connect.rs:274 method (loc verified; exact fn symbol unverified)",
        "unknown": True,
        "must_loc_substr": ["reqwest-0.12.5/src/connect.rs"],
    },
    0x64D4A0: {
        "identity": "ring-0.17.8 aesni-x86_64::_aesni_encrypt6 [6-block AES-NI helper]",
        "unknown": False,
        "must_have_mnem": ["aesenc"],
    },
    0x64D580: {
        "identity": "ring-0.17.8 aesni-x86_64::_aesni_encrypt8 [8-block AES-NI helper]",
        "unknown": False,
        "must_have_mnem": ["aesenc"],
    },
    0x64E900: {
        "identity": "ring-0.17.8 vpaes-x86_64::_vpaes_schedule_round [called by 0x64e810<-0x64ea40 vpaes_set_encrypt_key]",
        "unknown": False,
        "must_have_mnem": ["palignr"],
    },
    0x65CF00: {
        "identity": "ring-0.17.8 chacha20_poly1305_x86_64::chacha20_poly1305_open [GOT=0x9bd838<-0x622b30 chacha20_poly1305.rs:61]",
        "unknown": False,
        "got_slot": 0x9BD838,
        "must_str_substr": ["expand 32-byte k"],
    },
    0x84FE80: {
        "identity": "unknown clap_builder-4.5.11 drop-glue (__rust_dealloc only; caller 0x845760 parser.rs:105)",
        "unknown": True,
        "must_call_got": [0x528070],
    },
    0x861710: {
        "identity": "unknown clap_builder-4.5.11 drop-glue (callers 0x84b610,0x84d840,0x860ab0)",
        "unknown": True,
        "must_call_got": [0x528070],
        "must_call_direct": [0x83F410],
    },
    0x868E90: {
        "identity": "clap_builder-4.5.11::output::help_template::HelpTemplate::write_templated_help",
        "unknown": False,
        "must_str_substr": ["about-with-newli", "author-with-newl"],
    },
    0x875110: {
        "identity": "unknown clap_builder-4.5.11 help_template helper (caller 0x86cc60 help_template.rs:696..733)",
        "unknown": True,
        "must_call_direct": [0x858A50],
    },
    0x882D80: {
        "identity": "clap_builder-4.5.11::parser::matches::arg_matches unknown-id Display/panic helper [GOT=0x9babe8]",
        "unknown": False,
        "got_slot": 0x9BABE8,
        "must_str_substr": ["Unknown argument or group id."],
    },
}

# Verified multi-entry inside-FDE assembly routines (4 rows)
MULTI_ENTRY_SPECS: Dict[int, Dict[str, object]] = {
    0x64D4F0: {
        "symbol": "ring-0.17.8 aesni-x86_64::_aesni_encrypt6 (.Lenc6x_loop secondary call entry)",
        "cfg_role": "multi-entry-asm-call",
        "expected_ext_br": [(0x64D8BC, "call")],
        "caller_desc": "0x64d690..0x64dfce (ring_core_0_17_8_aes_hw_ctr32_encrypt_blocks, GOT 0x9bda40 <- 0x634160 ring/aead/aes.rs)",
    },
    0x64D5FA: {
        "symbol": "ring-0.17.8 aesni-x86_64::_aesni_encrypt8 (.Lenc8x_loop secondary call entry)",
        "cfg_role": "multi-entry-asm-call",
        "expected_ext_br": [(0x64DE0D, "call")],
        "caller_desc": "0x64d690..0x64dfce (ring_core_0_17_8_aes_hw_ctr32_encrypt_blocks, GOT 0x9bda40 <- 0x634160 ring/aead/aes.rs)",
    },
    0x64E921: {
        "symbol": "ring-0.17.8 vpaes-x86_64::_vpaes_schedule_low_round (secondary call entry inside _vpaes_schedule_round)",
        "cfg_role": "multi-entry-asm-call",
        "expected_ext_br": [(0x64E894, "call")],
        "caller_desc": "0x64e810..0x64e8f3 (_vpaes_schedule_core <- 0x64ea40 vpaes_set_encrypt_key, GOT 0x9bda60)",
    },
    0x65EA14: {
        "symbol": "ring-0.17.8 chacha20_poly1305_x86_64::chacha20_poly1305_open (.Lopen_sse_tail_16 shared tail entry)",
        "cfg_role": "multi-entry-asm-tailjmp",
        "expected_ext_br": [(0x66463C, "jmp")],
        "caller_desc": "0x661740..0x664641 (chacha20_poly1305_open_avx2 tail-jmp after vzeroupper)",
    },
}

# Verified C3 no-FDE independent entries (9 rows)
NO_FDE_SPECS: Dict[int, Dict[str, object]] = {
    0x64E360: {
        "cls": "na:other",
        "sub": "third-party",
        "symbol": "ring-0.17.8 aesni-x86_64::.Lkey_expansion_128_cold (AES-128 key expansion leaf helper)",
        "cfg_role": "no-fde-asm-leaf",
        "expected_br_count": 9,
        "expected_rel_count": 0,
        "expected_first_mnem": "movups",
        "caller_fde": 0x64DFD0,
        "note": "called 9x by FDE 0x64dfd0..0x64e354 (ring_core_0_17_8_aes_hw_set_encrypt_key); falls through to 0x64e367",
    },
    0x64E367: {
        "cls": "na:other",
        "sub": "third-party",
        "symbol": "ring-0.17.8 aesni-x86_64::.Lkey_expansion_128 (AES-128 key expansion leaf helper)",
        "cfg_role": "no-fde-asm-leaf",
        "expected_br_count": 1,
        "expected_rel_count": 0,
        "expected_first_mnem": "shufps",
        "caller_fde": 0x64DFD0,
        "note": "called 1x (0x64e03c) by FDE 0x64dfd0..0x64e354 (ring_core_0_17_8_aes_hw_set_encrypt_key) + fallthrough from 0x64e360",
    },
    0x64E3E0: {
        "cls": "na:other",
        "sub": "third-party",
        "symbol": "ring-0.17.8 aesni-x86_64::.Lkey_expansion_256a_cold (AES-256 key expansion leaf helper)",
        "cfg_role": "no-fde-asm-leaf",
        "expected_br_count": 6,
        "expected_rel_count": 0,
        "expected_first_mnem": "movups",
        "caller_fde": 0x64DFD0,
        "note": "called 6x by FDE 0x64dfd0..0x64e354 (ring_core_0_17_8_aes_hw_set_encrypt_key); falls through to 0x64e3e7",
    },
    0x64E3E7: {
        "cls": "na:other",
        "sub": "third-party",
        "symbol": "ring-0.17.8 aesni-x86_64::.Lkey_expansion_256a (AES-256 key expansion leaf helper)",
        "cfg_role": "no-fde-asm-leaf",
        "expected_br_count": 1,
        "expected_rel_count": 0,
        "expected_first_mnem": "shufps",
        "caller_fde": 0x64DFD0,
        "note": "called 1x (0x64e1d7) by FDE 0x64dfd0..0x64e354 (ring_core_0_17_8_aes_hw_set_encrypt_key) + fallthrough from 0x64e3e0",
    },
    0x64E400: {
        "cls": "na:other",
        "sub": "third-party",
        "symbol": "ring-0.17.8 aesni-x86_64::.Lkey_expansion_256b (AES-256 key expansion leaf helper)",
        "cfg_role": "no-fde-asm-leaf",
        "expected_br_count": 6,
        "expected_rel_count": 0,
        "expected_first_mnem": "movups",
        "caller_fde": 0x64DFD0,
        "note": "called 6x by FDE 0x64dfd0..0x64e354 (ring_core_0_17_8_aes_hw_set_encrypt_key)",
    },
    0x94EA98: {
        "cls": "na:std-mono",
        "sub": "spec-std",
        "symbol": "libunwind::__libunwind_Registers_x86_64_jumpto (UnwindRegistersRestore.S)",
        "cfg_role": "no-fde-libunwind-asm",
        "expected_br_count": 1,
        "expected_br_sites": [0x94BE49],
        "expected_rel_count": 0,
        "expected_first_mnem": "mov",
        "expected_tail": "jmp rcx",
        "note": "tail-jumped from 0x94be49 (UnwindCursor::jumpto); restores all 16 GPRs+rip from [rdi+0..0x80]; cf. Android __libunwind_Registers_arm64_jumpto",
    },
    0x94EAF8: {
        "cls": "na:std-mono",
        "sub": "spec-std",
        "symbol": "libunwind::__unw_getcontext / unw_getcontext (UnwindRegistersSave.S)",
        "cfg_role": "no-fde-libunwind-asm",
        "expected_br_count": 4,
        "expected_br_sites": [0x94B13F, 0x94B356, 0x94E98D, 0x94EA02],
        "expected_rel_count": 0,
        "expected_first_mnem": "mov",
        "expected_tail": "ret",
        "note": "called 4x (0x94b13f,0x94b356,0x94e98d,0x94ea02) by libunwind; saves all 16 GPRs+rsp+8+rip to [rdi+0..0x80] and returns 0; cf. Android __unw_getcontext",
    },
    0x94EB50: {
        "cls": "na:other",
        "sub": "crt-runtime",
        "symbol": "glibc libc_nonshared.a::stat64 wrapper (edi=1 -> jmp __xstat64@plt)",
        "cfg_role": "no-fde-libc-shim",
        "expected_br_count": 0,
        "expected_rel_count": 1,
        "expected_got_slot": 0x9BF810,
        "expected_got_callers": 3,
        "expected_plt_target": (0x94F020, "__xstat64"),
        "note": "0 direct calls; 1 GOT slot 0x9bf810 called 3x (0x906972,0x908a0b,0x91280d in std::sys::pal::unix::fs)",
    },
    0x94EB70: {
        "cls": "na:other",
        "sub": "crt-runtime",
        "symbol": "glibc libc_nonshared.a::fstat64 wrapper (edi=1 -> jmp __fxstat64@plt)",
        "cfg_role": "no-fde-libc-shim",
        "expected_br_count": 0,
        "expected_rel_count": 1,
        "expected_got_slot": 0x9BF6E8,
        "expected_got_callers": 3,
        "expected_plt_target": (0x94F010, "__fxstat64"),
        "note": "0 direct calls; 1 GOT slot 0x9bf6e8 called 3x (0x905196,0x9074f9,0x90b24d in std::sys::pal::unix::fs); global_triage callers=1571 is a bisect_right tail-clamping artifact (1526 .plt + 39 __lcxx_override + 6 mid-insn unmapped)",
    },
}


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


def parse_lsda(elf: Elf, lsda_va: Optional[int], fde_start: int) -> List[Tuple[int, int, Optional[int], int]]:
    if not lsda_va:
        return []
    eh_base = elf.sec(".eh_frame")["addr"]
    off = elf.va2off(lsda_va)
    if off is None:
        raise RuntimeError(f"LSDA {lsda_va:#x} not mapped")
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
    entries: List[Tuple[int, int, Optional[int], int]] = []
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
        raise RuntimeError(f"LSDA {lsda_va:#x} overrun")
    return entries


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


def sec_name_of(elf: Elf, va: int) -> str:
    for s in elf.secs:
        if s["size"] and s["addr"] <= va < s["addr"] + s["size"]:
            return s["name"]
    raise RuntimeError(f"VA {va:#x} not inside any ELF section")


def plt_symbol_map(elf: Elf) -> Dict[int, str]:
    """Map `.plt` stub VA -> dynamic symbol name via `.rela.plt` + `.dynsym`/`.dynstr`."""
    rplt = elf.sec(".rela.plt")
    dynsym = elf.sec(".dynsym")
    dynstr = elf.sec(".dynstr")
    plt = elf.sec(".plt")
    ds = elf.data[dynstr["offset"] : dynstr["offset"] + dynstr["size"]]
    got_to_sym: Dict[int, str] = {}
    for i in range(rplt["size"] // 24):
        off, info, _ = struct.unpack_from("<QQq", elf.data, rplt["offset"] + i * 24)
        sym_idx = info >> 32
        st_name = struct.unpack_from("<I", elf.data, dynsym["offset"] + sym_idx * 24)[0]
        got_to_sym[off] = ds[st_name : ds.find(b"\0", st_name)].decode("latin1")
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    out: Dict[int, str] = {}
    for ins in md.disasm(elf.data[plt["offset"] : plt["offset"] + plt["size"]], plt["addr"]):
        if ins.mnemonic == "jmp" and ins.operands and ins.operands[0].type == X86_OP_MEM:
            if ins.operands[0].mem.base == X86_REG_RIP:
                got_va = ins.address + ins.size + ins.operands[0].mem.disp
                if got_va in got_to_sym:
                    out[ins.address] = got_to_sym[got_va]
    return out


def load_c5_upstream_triage(gt_path: Optional[str] = None) -> Dict[int, Dict[str, str]]:
    """Load ONLY strictly upstream game layers for C5 diagnostic labeling (never reads L6-unknown-* or L6-audit194-*)."""
    path = gt_path or GT_PATH
    frozen_set = {x[0] for x in FROZEN_97}
    out: Dict[int, Dict[str, str]] = {}
    with open(path, "r", encoding="utf-8") as f:
        hdr = None
        for line in f:
            if not line.strip() or line.startswith("#"):
                continue
            cells = line.rstrip("\n").split("\t")
            if hdr is None:
                hdr = cells
                continue
            r = dict(zip(hdr, cells))
            addr = int(r["addr"], 16)
            if addr in frozen_set or r["layer"] not in C5_UPSTREAM_LAYERS:
                continue
            out[addr] = r
    return out


def scan_binary_refs(
    elf: Elf,
    target_set: Set[int],
    watch_slots: Set[int],
) -> Tuple[
    Dict[int, List[Tuple[str, int, int]]],
    Dict[int, List[Tuple[int, str, str]]],
    Dict[int, List[Tuple[int, str, str]]],
    Dict[int, List[Tuple[int, str, str]]],
    Dict[int, List[Tuple[str, int]]],
    Dict[int, int],
]:
    """Scan all relocs, non-exec 8B pointer tables, and executable sections for refs to targets, slots, and controls."""
    rel_by_addend: Dict[int, List[Tuple[str, int, int]]] = collections.defaultdict(list)
    rel_by_slot: Dict[int, int] = {}
    for sec_name in (".rela.dyn", ".rela.plt"):
        if sec_name not in elf.by:
            continue
        sec = elf.sec(sec_name)
        for i in range(sec["size"] // 24):
            off, info, add = struct.unpack_from("<QQq", elf.data, sec["offset"] + i * 24)
            rtype = info & 0xFFFFFFFF
            if rtype == 8:
                rel_by_slot[off] = add
            if add in target_set or off == POS_GOT_SLOT:
                rel_by_addend[add].append((sec_name, rtype, off))

    if rel_by_slot.get(POS_GOT_SLOT) != POS_GOT_ADDEND:
        raise RuntimeError(
            f"Positive control failed: .rela.dyn[{POS_GOT_SLOT:#x}]={rel_by_slot.get(POS_GOT_SLOT)}"
        )

    # Scan all non-exec ALLOC sections for raw 8-byte little-endian pointers targeting target_set (+ control)
    nonexec_8b_hits: Dict[int, List[Tuple[str, int]]] = collections.defaultdict(list)
    watch_8b = target_set | {POS_GOT_ADDEND}
    for sec in elf.secs:
        if not sec["size"] or sec["type"] == 8 or not (sec["flags"] & 0x2) or (sec["flags"] & 0x4):
            continue
        base_off, base_va, sz = sec["offset"], sec["addr"], sec["size"]
        for off in range(0, sz - 7, 8):
            val = struct.unpack_from("<Q", elf.data, base_off + off)[0]
            if val in watch_8b:
                nonexec_8b_hits[val].append((sec["name"], base_va + off))
    if not nonexec_8b_hits[POS_GOT_ADDEND]:
        raise RuntimeError(f"Positive control failed: 0 non-exec 8B hits for {POS_GOT_ADDEND:#x}")

    watch_rip = target_set | watch_slots | {POS_GOT_SLOT}
    branch_hits: Dict[int, List[Tuple[int, str, str]]] = collections.defaultdict(list)
    rip_hits: Dict[int, List[Tuple[int, str, str]]] = collections.defaultdict(list)
    imm_hits: Dict[int, List[Tuple[int, str, str]]] = collections.defaultdict(list)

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
                if dst in target_set:
                    branch_hits[dst].append((ins.address, mn, ins.op_str))
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    tgt = ins.address + ins.size + op.mem.disp
                    if tgt in watch_rip:
                        rip_hits[tgt].append((ins.address, mn, ins.op_str))
                elif op.type == X86_OP_IMM and op.imm in target_set:
                    if not (mn == "call" or mn.startswith("j")):
                        imm_hits[op.imm].append((ins.address, mn, ins.op_str))

    if not rip_hits[POS_GOT_SLOT]:
        raise RuntimeError(f"Positive control failed: 0 RIP refs to {POS_GOT_SLOT:#x}")
    return rel_by_addend, branch_hits, rip_hits, imm_hits, nonexec_8b_hits, rel_by_slot


def verify_gt_tail_clamp(elf: Elf, pkl_path: str) -> Tuple[Dict[str, int], List[int]]:
    """Replicate global_triage.py:build_index() to prove exact 1,526+39+6=1,571 clamp on 0x94eb70."""
    with open(pkl_path, "rb") as f:
        gstarts = sorted(pickle.load(f))
    require(len(gstarts) == EXPECTED_GHIDRA_STARTS and gstarts[-1] == 0x94EB70)
    plt = elf.sec(".plt")
    lcxx = elf.sec("__lcxx_override")
    plt_lo, plt_hi = plt["addr"], plt["addr"] + plt["size"]
    lcxx_lo, lcxx_hi = lcxx["addr"], lcxx["addr"] + lcxx["size"]
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    counts: Dict[str, int] = collections.Counter()
    unmapped_gstarts: List[int] = []
    for i, s in enumerate(gstarts):
        nxt = gstarts[i + 1] if i + 1 < len(gstarts) else s + 16
        blob = elf.read(s, nxt - s)
        for ins in md.disasm(blob, s):
            if ins.mnemonic == "call" and ins.operands and ins.operands[0].type == X86_OP_IMM:
                tgt = ins.operands[0].imm & 0xFFFFFFFFFFFFFFFF
                ti = bisect.bisect_right(gstarts, tgt) - 1
                owner = gstarts[ti] if ti >= 0 else None
                if owner == 0x94EB70 and owner != s:
                    if plt_lo <= tgt < plt_hi:
                        counts[".plt"] += 1
                    elif lcxx_lo <= tgt < lcxx_hi:
                        counts["__lcxx_override"] += 1
                    else:
                        counts["unmapped_mid_insn"] += 1
                        unmapped_gstarts.append(s)
    expected_unmapped = [0x505B5F, 0x505CF5, 0x528FB8, 0x53BB78, 0x555548, 0x5E4F61]
    require(counts[".plt"] == 1526 and counts["__lcxx_override"] == 39 and counts["unmapped_mid_insn"] == 6, f"Unexpected 0x94eb70 clamp breakdown: {dict(counts)}")
    require(unmapped_gstarts == expected_unmapped, f"Unexpected unmapped gstarts: {[hex(x) for x in unmapped_gstarts]}")
    require(sum(counts.values()) == 1571)
    return dict(counts), unmapped_gstarts


def verify_location_positive_control(elf: Elf, rel_map: Dict[int, int], fde_by_start: Dict[int, Tuple[int, int, Optional[int]]]) -> None:
    fs, fe, _ = fde_by_start[POS_LOC_FUNC]
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    locs = set()
    for ins in md.disasm(elf.read(fs, fe - fs), fs):
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                loc = decode_any_location(elf, rel_map, ins.address + ins.size + op.mem.disp)
                if loc:
                    locs.add(loc)
    if POS_LOC_EXPECTED not in locs:
        raise RuntimeError(f"Positive control failed: {POS_LOC_EXPECTED} not found in {POS_LOC_FUNC:#x}")


def find_jump_table_hits(elf: Elf, fs: int, fe: int, insns: list, targets_in_fde: Set[int]) -> Dict[int, List[Tuple[int, int, int]]]:
    """Return {target_va: [(lea_va, table_va, index), ...]} for relative int32 jump tables in [fs, fe)."""
    hits: Dict[int, List[Tuple[int, int, int]]] = collections.defaultdict(list)
    for ins in insns:
        if ins.mnemonic != "lea":
            continue
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                tva = ins.address + ins.size + op.mem.disp
                raw = elf.read(tva, 256)
                if not raw:
                    continue
                entries: List[Tuple[int, int]] = []
                for idx in range(len(raw) // 4):
                    disp = struct.unpack_from("<i", raw, idx * 4)[0]
                    dest = tva + disp
                    if fs <= dest < fe:
                        entries.append((idx, dest))
                    else:
                        break
                if len(entries) >= 3:
                    for idx, dest in entries:
                        if dest in targets_in_fde:
                            hits[dest].append((ins.address, tva, idx))
    return hits


def verify_parent_fde(
    elf: Elf,
    rel_map: Dict[int, int],
    fs: int,
    fe: int,
    insns: list,
) -> None:
    """Assert machine-verifiable binary invariants for every one of the 26 parent FDEs."""
    spec = PARENT_META[fs]
    mnems = {i.mnemonic for i in insns}
    direct_calls: Set[int] = set()
    got_targets: Set[int] = set()
    locs: Set[Tuple[str, int, int]] = set()
    strs: List[str] = []
    for ins in insns:
        if ins.mnemonic in ("call", "jmp") and ins.operands and ins.operands[0].type == X86_OP_IMM:
            if not (fs <= ins.operands[0].imm < fe):
                direct_calls.add(ins.operands[0].imm)
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                tva = ins.address + ins.size + op.mem.disp
                if tva in rel_map:
                    got_targets.add(rel_map[tva])
                loc = decode_any_location(elf, rel_map, tva)
                if loc:
                    locs.add(loc)
                raw = elf.read(tva, 96)
                if raw:
                    buf = bytearray()
                    for b in raw:
                        if 0x20 <= b < 0x7F:
                            buf.append(b)
                        else:
                            break
                    if len(buf) >= 6:
                        strs.append(buf.decode("ascii"))

    for mn in spec.get("must_have_mnem", []):
        require(mn in mnems, f"Parent {fs:#x} missing mnemonic {mn}")
    for dc in spec.get("must_call_direct", []):
        require(dc in direct_calls, f"Parent {fs:#x} missing direct call {dc:#x}")
    for gt_tgt in spec.get("must_call_got", []):
        require(gt_tgt in got_targets, f"Parent {fs:#x} missing GOT ref to {gt_tgt:#x}")
    for lf in spec.get("must_loc_files", []):
        require(any(f == lf for f, _, _ in locs), f"Parent {fs:#x} missing loc {lf}")
    for ls in spec.get("must_loc_substr", []):
        require(any(ls in f for f, _, _ in locs), f"Parent {fs:#x} missing loc substr {ls}")
    for ss in spec.get("must_str_substr", []):
        require(any(ss in s for s in strs), f"Parent {fs:#x} missing string {ss!r}")
    if "got_slot" in spec:
        slot = spec["got_slot"]
        require(rel_map.get(slot) == fs, f"Parent {fs:#x} GOT {slot:#x} mismatch")
    if "rcbox_size" in spec:
        sz_hex = f"{spec['rcbox_size']:#x}"
        require(any(i.mnemonic == "mov" and i.op_str == f"esi, {sz_hex}" for i in insns), f"Parent {fs:#x} missing RcBox size {sz_hex}")
    if "vtable_pair" in spec:
        vt, sz, al = spec["vtable_pair"]
        require(elf.u64(vt + 8) == sz and elf.u64(vt + 16) == al, f"Parent {fs:#x} vtable {vt:#x} mismatch")
    if "vtable_slot" in spec:
        vt, off, sz, al = spec["vtable_slot"]
        require(rel_map.get(vt + off) == fs, f"Parent {fs:#x} vtable {vt:#x}+{off:#x} mismatch")
        require(elf.u64(vt + 8) == sz and elf.u64(vt + 16) == al, f"Parent {fs:#x} vtable {vt:#x} layout mismatch")

    # Layer 2 identity string binding (A2): bind spec["identity"] to live verified binary facts
    ident = str(spec["identity"])
    if "got_slot" in spec:
        require(f"{spec['got_slot']:#x}" in ident, f"Parent {fs:#x} identity missing GOT {spec['got_slot']:#x}")
    if "rcbox_size" in spec:
        require(f"rcbox={spec['rcbox_size']:#x}" in ident, f"Parent {fs:#x} identity missing rcbox={spec['rcbox_size']:#x}")
    if "vtable_slot" in spec:
        require(f"{spec['vtable_slot'][0]:#x}" in ident, f"Parent {fs:#x} identity missing vtable {spec['vtable_slot'][0]:#x}")
    if "vtable_pair" in spec:
        vt_sz = spec["vtable_pair"][1]
        if vt_sz == 128:
            require("GraphwarColorManager" in ident, f"Parent {fs:#x} 128B vtable identity mismatch: {ident!r}")
        elif vt_sz == 136:
            require("GraphwarServerConnectionHandler" in ident, f"Parent {fs:#x} 136B vtable identity mismatch: {ident!r}")
    if fs == 0x525410:
        require("GraphwarModuleContainer" in ident and "rcbox=0x48" in ident, f"Parent {fs:#x} identity mismatch: {ident!r}")
    if fs == 0x521B50:
        require(
            any("[rdi + 0xb8]" in i.op_str for i in insns[:12])
            and any("0x7ffffffffffffff1" in i.op_str for i in insns[:16])
            and ident == "core::ptr::drop_in_place<graphwarrust::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6>",
            f"Parent {fs:#x} GraphwarLanBroadcasterV6 identity mismatch: {ident!r}",
        )
    if "aesenc" in spec.get("must_have_mnem", []):
        n_last = sum(1 for i in insns if i.mnemonic == "aesenclast")
        require(
            f"aesni-x86_64::_aesni_encrypt{n_last} [{n_last}-block AES-NI helper]" in ident,
            f"Parent {fs:#x} aesenclast={n_last} identity mismatch: {ident!r}",
        )
    if "palignr" in spec.get("must_have_mnem", []):
        require("vpaes-x86_64" in ident, f"Parent {fs:#x} palignr identity mismatch: {ident!r}")
    for ss in spec.get("must_str_substr", []):
        if ss == "expand 32-byte k":
            require("chacha20_poly1305" in ident, f"Parent {fs:#x} chacha20 identity mismatch: {ident!r}")
        elif ss == "about-with-newli":
            require("HelpTemplate" in ident, f"Parent {fs:#x} HelpTemplate identity mismatch: {ident!r}")
        elif ss == "Unknown argument or group id.":
            require("arg_matches" in ident, f"Parent {fs:#x} arg_matches identity mismatch: {ident!r}")
        elif "b\"\\n\\r\\t\\0" in ss:
            require("reqwest" in ident, f"Parent {fs:#x} reqwest identity mismatch: {ident!r}")
    for lf in spec.get("must_loc_files", []):
        if lf == "src/graphwar_setup_control.rs":
            require("graphwar_setup_control" in ident, f"Parent {fs:#x} loc identity mismatch: {ident!r}")
    for ls in spec.get("must_loc_substr", []):
        if "borrowed_buf.rs" in ls:
            require("borrowed_buf.rs" in ident, f"Parent {fs:#x} borrowed_buf identity mismatch: {ident!r}")
        elif "std/src/io/mod.rs" in ls:
            require("std/src/io/mod.rs" in ident, f"Parent {fs:#x} io/mod.rs identity mismatch: {ident!r}")
        elif "reqwest-0.12.5/src/connect.rs" in ls:
            require("reqwest-0.12.5/src/connect.rs" in ident, f"Parent {fs:#x} connect.rs identity mismatch: {ident!r}")


def verify_no_fde_symbol_binding(addr: int, spec: Dict[str, object], insns: Optional[list] = None, elf: Optional[Elf] = None) -> None:
    """Layer 2 symbol binding (A2) for C3 no-FDE entries."""
    sym = str(spec["symbol"])
    if "expected_plt_target" in spec:
        _, plt_nm = spec["expected_plt_target"]
        require(plt_nm in sym and "glibc libc_nonshared.a::" in sym, f"{addr:#x}: PLT {plt_nm} not bound in {sym!r}")
        if plt_nm == "__xstat64":
            require("stat64 wrapper" in sym and "fstat64" not in sym, f"{addr:#x}: stat64 mismatch {sym!r}")
        elif plt_nm == "__fxstat64":
            require("fstat64 wrapper" in sym, f"{addr:#x}: fstat64 mismatch {sym!r}")
    elif spec.get("expected_tail") == "jmp rcx":
        require("jumpto" in sym and "libunwind::" in sym, f"{addr:#x}: libunwind jumpto mismatch {sym!r}")
    elif spec.get("expected_tail") == "ret":
        require("unw_getcontext" in sym and "libunwind::" in sym, f"{addr:#x}: libunwind getcontext mismatch {sym!r}")
    elif spec.get("caller_fde") == 0x64DFD0:
        require("ring-0.17.8 aesni-x86_64::.Lkey_expansion_" in sym, f"{addr:#x}: ring key_expansion mismatch {sym!r}")
        # Disambiguate all 5 AES-NI key-expansion leaf helpers via live x86-64 instructions & caller count:
        #   0x64e360 (128_cold):  movups [rax], xmm0 + shufps xmm1, xmm1, 0xff + 9 calls
        #   0x64e367 (128):       shufps xmm4, xmm0, 0x10 + preceded by 0x64e360 (movups [rax], xmm0)
        #   0x64e3e0 (256a_cold): movups [rax], xmm2 + shufps xmm1, xmm1, 0xff + 6 calls
        #   0x64e3e7 (256a):      shufps xmm4, xmm0, 0x10 + preceded by 0x64e3e0 (movups [rax], xmm2)
        #   0x64e400 (256b):      movups [rax], xmm0 + shufps xmm1, xmm1, 0xaa + 6 calls
        ops = [f"{i.mnemonic} {i.op_str}" for i in (insns or ())]
        if spec.get("expected_first_mnem") == "shufps":
            # Distinguish .Lkey_expansion_128 (preceded by 0x64e360 movups [rax], xmm0)
            # from .Lkey_expansion_256a (preceded by 0x64e3e0 movups [rax], xmm2).
            if elf is not None:
                prev_bytes = elf.read(addr - 7, 3)
                # 0f 11 00 = movups [rax], xmm0 (128); 0f 11 10 = movups [rax], xmm2 (256a)
                if prev_bytes == b"\x0f\x11\x00":
                    want_tag = ".Lkey_expansion_128 ("
                elif prev_bytes == b"\x0f\x11\x10":
                    want_tag = ".Lkey_expansion_256a ("
                else:
                    raise AssertionError(f"{addr:#x}: unexpected preceding movups bytes {prev_bytes!r}")
            else:
                want_tag = ".Lkey_expansion_128 (" if addr == 0x64E367 else ".Lkey_expansion_256a ("
            require(want_tag in sym, f"{addr:#x}: expected {want_tag!r} in {sym!r}")
        elif spec.get("expected_br_count") == 9:
            require(".Lkey_expansion_128_cold (" in sym, f"{addr:#x}: 9-call AES-128 cold entry mismatches {sym!r}")
            if ops:
                require("movups xmmword ptr [rax], xmm0" in ops[0] and any("0xff" in o for o in ops),
                        f"{addr:#x}: unexpected 128_cold instructions {ops[:8]}")
        elif spec.get("expected_br_count") == 6:
            if ops:
                if "movups xmmword ptr [rax], xmm2" in ops[0]:
                    require(".Lkey_expansion_256a_cold (" in sym and any("0xff" in o for o in ops),
                            f"{addr:#x}: movups xmm2 entry expects 256a_cold, got {sym!r}")
                elif "movups xmmword ptr [rax], xmm0" in ops[0] and any("0xaa" in o for o in ops):
                    require(".Lkey_expansion_256b (" in sym,
                            f"{addr:#x}: shufps 0xaa entry expects 256b, got {sym!r}")
                else:
                    raise AssertionError(f"{addr:#x}: unrecognized 6-call AES-256 helper insns {ops[:8]}")
            else:
                want_tag = ".Lkey_expansion_256a_cold (" if addr == 0x64E3E0 else ".Lkey_expansion_256b ("
                require(want_tag in sym, f"{addr:#x}: expected {want_tag!r} in {sym!r}")


def verify_multi_entry_symbol_binding(addr: int, fs: int, mspec: Dict[str, object], pmeta: Dict[str, object]) -> None:
    """Layer 2 symbol binding (A2) for inside-FDE multi-entry assembly routines."""
    sym = str(mspec["symbol"])
    p_ident = str(pmeta["identity"])
    base_fn = p_ident.split("[", 1)[0].strip()
    require(base_fn.split("::")[-1] in sym, f"{addr:#x}: multi-entry symbol {sym!r} unbound to parent {base_fn!r}")
    ext_mn = mspec["expected_ext_br"][0][1]
    if ext_mn == "call":
        require(mspec["cfg_role"] == "multi-entry-asm-call", f"{addr:#x}: call role mismatch")
    elif ext_mn == "jmp":
        require(mspec["cfg_role"] == "multi-entry-asm-tailjmp", f"{addr:#x}: jmp role mismatch")


def analyze_all(so_path: str, pkl_path: str) -> Tuple[List[Dict[str, str]], Dict[str, int]]:
    with open(so_path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    if sha != KNOWN_SO_SHA256:
        raise RuntimeError(f"Unexpected .so sha256: {sha} != {KNOWN_SO_SHA256}")

    elf = Elf(so_path)
    fdes = parse_eh_frame_with_lsda(elf)
    if len(fdes) != EXPECTED_FDE_COUNT:
        raise RuntimeError(f"Expected {EXPECTED_FDE_COUNT} FDEs, got {len(fdes)}")
    fde_starts = [x[0] for x in fdes]
    fde_by_start = {fs: (fs, fe, lsda) for fs, fe, lsda in fdes}
    with open(pkl_path, "rb") as f:
        gstarts = set(pickle.load(f))
    require(len(gstarts) == EXPECTED_GHIDRA_STARTS, f"Expected {EXPECTED_GHIDRA_STARTS} Ghidra starts, got {len(gstarts)}")
    plt_syms = plt_symbol_map(elf)

    target_set = {row[0] for row in FROZEN_97}
    require(len(target_set) == 97, f"Expected 97 unique targets, got {len(target_set)}")
    watch_slots = {0x9BF810, 0x9BF6E8}  # GOT slots for 0x94eb50 (stat64) and 0x94eb70 (fstat64)

    rel_by_addend, branch_hits, rip_hits, imm_hits, nonexec_8b_hits, rel_map = scan_binary_refs(
        elf, target_set, watch_slots
    )
    verify_location_positive_control(elf, rel_map, fde_by_start)
    clamp_calls, unmapped_gstarts = verify_gt_tail_clamp(elf, pkl_path)

    # Disassemble and verify all 26 parent FDEs
    parent_set = sorted({row[3] for row in FROZEN_97 if row[3]})
    require(len(parent_set) == 26, f"Expected 26 parent FDEs, got {len(parent_set)}")
    targets_by_parent: Dict[int, Set[int]] = collections.defaultdict(set)
    for row in FROZEN_97:
        if row[3]:
            targets_by_parent[row[3]].add(row[0])

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    parent_info: Dict[int, dict] = {}
    for fs in parent_set:
        _, fe, lsda = fde_by_start[fs]
        code = elf.read(fs, fe - fs)
        require(code is not None and len(code) == fe - fs)
        insns = list(md.disasm(code, fs))
        require(insns and insns[0].address == fs and insns[-1].address + insns[-1].size == fe)
        for prev, cur in zip(insns, insns[1:]):
            require(prev.address + prev.size == cur.address, f"Decode gap in {fs:#x}..{fe:#x}: {prev.address:#x}+{prev.size} != {cur.address:#x}")
        verify_parent_fde(elf, rel_map, fs, fe, insns)
        lpads = parse_lsda(elf, lsda, fs)
        lpad_set = {lp for _, _, lp, _ in lpads if lp is not None}
        jt_hits = find_jump_table_hits(elf, fs, fe, insns, targets_by_parent[fs])

        preds: Dict[int, List[Tuple[int, str]]] = collections.defaultdict(list)
        prev_map: Dict[int, object] = {}
        for idx, ins in enumerate(insns):
            if idx > 0:
                prev_map[ins.address] = insns[idx - 1]
            mn = ins.mnemonic
            nxt = insns[idx + 1].address if idx + 1 < len(insns) else None
            if mn in ("ret", "ud2", "int3"):
                continue
            if mn == "jmp":
                if ins.operands and ins.operands[0].type == X86_OP_IMM:
                    dst = ins.operands[0].imm
                    if fs <= dst < fe:
                        preds[dst].append((ins.address, "jmp"))
            elif mn.startswith("j"):
                dst = ins.operands[0].imm
                if fs <= dst < fe:
                    preds[dst].append((ins.address, mn))
                if nxt is not None:
                    preds[nxt].append((ins.address, "fallthrough"))
            else:
                if nxt is not None:
                    preds[nxt].append((ins.address, "fallthrough"))

        parent_info[fs] = {
            "fs": fs,
            "fe": fe,
            "lsda": lsda,
            "lpad_set": lpad_set,
            "insns": insns,
            "preds": preds,
            "prev_map": prev_map,
            "jt_hits": jt_hits,
        }

    rows: List[Dict[str, str]] = []
    for addr, orig_sub, gsize, exp_lo, exp_hi, in_task_b, pos_kind in FROZEN_97:
        sec_name = sec_name_of(elf, addr)
        require(sec_name == ".text", f"{addr:#x} expected in .text, got {sec_name}")

        if pos_kind == "no_fde":
            pos = bisect.bisect_right(fde_starts, addr) - 1
            if pos >= 0:
                p_fs, p_fe, _ = fdes[pos]
                require(not (p_fs <= addr < p_fe), f"{addr:#x} unexpectedly inside FDE {p_fs:#x}..{p_fe:#x}")
            spec = NO_FDE_SPECS[addr]
            ext_rel = rel_by_addend.get(addr, [])
            ext_br = branch_hits.get(addr, [])
            ext_rip = rip_hits.get(addr, [])
            ext_imm = imm_hits.get(addr, [])
            require(len(ext_br) == spec["expected_br_count"], f"{addr:#x} br={len(ext_br)}")
            if "expected_br_sites" in spec:
                require(sorted(c for c, _, _ in ext_br) == spec["expected_br_sites"], f"{addr:#x} br_sites={[hex(c) for c, _, _ in ext_br]}")
            require(len(ext_rel) == spec["expected_rel_count"], f"{addr:#x} rel={len(ext_rel)}")
            require(not ext_rip and not ext_imm)

            # Disassemble entry instructions directly from .text
            probe_len = max(gsize, 0x20)
            insns = list(md.disasm(elf.read(addr, probe_len), addr))
            require(insns and insns[0].address == addr)
            verify_no_fde_symbol_binding(addr, spec, insns=insns, elf=elf)
            if "expected_first_mnem" in spec:
                require(insns[0].mnemonic == spec["expected_first_mnem"], f"{addr:#x} first={insns[0].mnemonic}")
            if "caller_fde" in spec:
                cfs, cfe, _ = fde_by_start[spec["caller_fde"]]
                require(all(cfs <= c < cfe and mn == "call" for c, mn, _ in ext_br))
            if "expected_tail" in spec:
                require(any(f"{i.mnemonic} {i.op_str}".strip() == spec["expected_tail"] for i in insns))
            extra = ""
            if "expected_got_slot" in spec:
                gslot = spec["expected_got_slot"]
                require(any(off == gslot for _, _, off in ext_rel))
                gcallers = rip_hits[gslot]
                require(len(gcallers) == spec["expected_got_callers"])
                plt_va, plt_nm = spec["expected_plt_target"]
                require(plt_syms.get(plt_va) == plt_nm)
                require(any(
                    i.mnemonic == "jmp" and i.operands and i.operands[0].imm == plt_va for i in insns
                ))
                c_list = ",".join(f"{c:#x}" for c, _, _ in gcallers)
                extra = f"; got={gslot:#x}({len(gcallers)} rip callers:{c_list}); plt={plt_va:#x}({plt_nm})"
                if addr == 0x94EB70:
                    um_list = ",".join(f"{x:#x}" for x in unmapped_gstarts)
                    extra += (
                        f"; gt_1571_clamp_proof=.plt:{clamp_calls['.plt']}+"
                        f"__lcxx_override:{clamp_calls['__lcxx_override']}+"
                        f"unmapped_mid_insn:{clamp_calls['unmapped_mid_insn']}[{um_list}]=1571"
                    )
            else:
                br_list = ",".join(f"{c:#x}({mn})" for c, mn, _ in ext_br[:4])
                if len(ext_br) > 4:
                    br_list += f",...(+{len(ext_br)-4})"
                extra = f"; callers=[{br_list}]"

            ext_total = len(ext_rel) + len(ext_br) + len(ext_rip) + len(ext_imm)
            first_desc = f"{insns[0].bytes.hex()}:{insns[0].mnemonic} {insns[0].op_str}".strip()
            evid = (
                f"no_fde; sec=.text; first={addr:#x}({first_desc}); "
                f"ext_refs={ext_total}(rel={len(ext_rel)},br={len(ext_br)},rip=0,imm=0;ctrl 0x9bac98={len(rip_hits[POS_GOT_SLOT])} refs)"
                f"{extra}; {spec['note']}"
            )
            rows.append(
                {
                    "addr": f"{addr:#x}",
                    "orig_sub": orig_sub,
                    "ghidra_size": f"{gsize:#x}",
                    "in_task_b": str(in_task_b),
                    "pos_kind": "no_fde",
                    "elf_section": sec_name,
                    "is_independent_entry": "true",
                    "verdict": "resolved",
                    "proposed_cls": str(spec["cls"]),
                    "proposed_sub": str(spec["sub"]),
                    "evidence_grade": "观测",
                    "cfg_role": str(spec["cfg_role"]),
                    "parent_fde": "-",
                    "parent_in_gt": "na",
                    "parent_identity": "-",
                    "parent_identity_unknown": "na",
                    "ext_ref_count": str(ext_total),
                    "lsda_lpad_match": "false",
                    "concrete_symbol": str(spec["symbol"]),
                    "evidence_detail": evid,
                }
            )
            continue

        # Inside-FDE target
        pos = bisect.bisect_right(fde_starts, addr) - 1
        require(pos >= 0)
        fs, fe, lsda = fdes[pos]
        require(fs == exp_lo and fe == exp_hi and fs < addr < fe, f"{addr:#x} FDE mismatch: got {fs:#x}..{fe:#x}, expected {exp_lo:#x}..{exp_hi:#x}")
        pinfo = parent_info[fs]
        pmeta = PARENT_META[fs]
        insns = pinfo["insns"]
        preds = pinfo["preds"]
        prev_map = pinfo["prev_map"]
        lpad_set = pinfo["lpad_set"]
        jt_hits = pinfo["jt_hits"]

        enc_list = [i for i in insns if i.address <= addr < i.address + i.size]
        require(len(enc_list) == 1)
        enc = enc_list[0]
        off_in = addr - enc.address
        if pos_kind == "mid_insn":
            require(off_in > 0, f"{addr:#x} expected mid_insn, got boundary")
        else:
            require(off_in == 0, f"{addr:#x} expected insn_boundary, got +{off_in}")

        ext_rel = rel_by_addend.get(addr, [])
        ext_br = [x for x in branch_hits.get(addr, []) if not (fs <= x[0] < fe)]
        int_br = [x for x in branch_hits.get(addr, []) if fs <= x[0] < fe]
        ext_rip = [x for x in rip_hits.get(addr, []) if not (fs <= x[0] < fe)]
        ext_imm = [x for x in imm_hits.get(addr, []) if not (fs <= x[0] < fe)]
        ext_total = len(ext_rel) + len(ext_br) + len(ext_rip) + len(ext_imm)
        is_lpad = addr in lpad_set

        # Check Ghidra partition spill past parent FDE end
        swallowed_fdes: List[int] = []
        if addr + gsize > fe + 16:
            si = bisect.bisect_left(fde_starts, fe)
            while si < len(fde_starts) and fde_starts[si] < addr + gsize:
                swallowed_fdes.append(fde_starts[si])
                si += 1

        enc_desc = f"{enc.mnemonic} {enc.op_str}".strip()
        prev_ins = prev_map.get(enc.address)
        prev_desc = f"{prev_ins.address:#x}({prev_ins.mnemonic} {prev_ins.op_str})".strip() if prev_ins else "-"
        lpad_str = (
            "lsda=none"
            if lsda is None
            else f"lsda={lsda:#x}(lpads={len(lpad_set)},match={str(is_lpad).lower()})"
        )
        spill_str = (
            f"; ghidra_spill_swallowed_fdes=[{','.join(f'{x:#x}' for x in swallowed_fdes)}]"
            if swallowed_fdes
            else ""
        )

        if addr in MULTI_ENTRY_SPECS:
            mspec = MULTI_ENTRY_SPECS[addr]
            verify_multi_entry_symbol_binding(addr, fs, mspec, pmeta)
            require(pos_kind == "insn_boundary" and not is_lpad)
            got_pairs = [(c, mn) for c, mn, _ in ext_br]
            require(got_pairs == mspec["expected_ext_br"], f"{addr:#x} ext_br={got_pairs}")
            require(not ext_rel and not ext_rip and not ext_imm)
            evid = (
                f"FDE={fs:#x}..{fe:#x}(+{addr - fs:#x},linear={len(insns)} insns,0 gaps); "
                f"enc={enc.address:#x}+0({enc.bytes.hex()}:{enc_desc}); prev={prev_desc}; "
                f"{lpad_str}; ext_refs={ext_total}(br={[(hex(c), m) for c, m in got_pairs]};"
                f"ctrl 0x9bac98={len(rip_hits[POS_GOT_SLOT])} refs); ext_caller={mspec['caller_desc']}"
                f"{spill_str}"
            )
            rows.append(
                {
                    "addr": f"{addr:#x}",
                    "orig_sub": orig_sub,
                    "ghidra_size": f"{gsize:#x}",
                    "in_task_b": str(in_task_b),
                    "pos_kind": pos_kind,
                    "elf_section": sec_name,
                    "is_independent_entry": "true",
                    "verdict": "resolved",
                    "proposed_cls": "na:other",
                    "proposed_sub": "third-party",
                    "evidence_grade": "观测",
                    "cfg_role": str(mspec["cfg_role"]),
                    "parent_fde": f"{fs:#x}..{fe:#x}",
                    "parent_in_gt": str(fs in gstarts).lower(),
                    "parent_identity": str(pmeta["identity"]),
                    "parent_identity_unknown": str(bool(pmeta["unknown"])).lower(),
                    "ext_ref_count": str(ext_total),
                    "lsda_lpad_match": "false",
                    "concrete_symbol": str(mspec["symbol"]),
                    "evidence_detail": evid,
                }
            )
            continue

        # Pure non-independent Ghidra split inside parent FDE
        require(ext_total == 0, f"{addr:#x} unexpected ext_refs={ext_total}")
        require(not nonexec_8b_hits.get(addr), f"{addr:#x} unexpected non-exec 8B hits={nonexec_8b_hits[addr]}")
        if off_in > 0:
            require(not is_lpad)
            cfg_role = "mid-insn"
            role_note = f"mid-insn {enc.address:#x}+{off_in}"
            if addr == 0x50908D:
                role_note += " (call _Unwind_Resume; Task B str-weak-game caused by spill into 0x509090 write_char)"
            elif addr == 0x4D90DF:
                role_note += " (last byte of call; spill swallowed 0x4d90e0 call_once shim)"
        elif is_lpad:
            cfg_role = "lsda-lpad"
            role_note = f"LSDA landing pad in {fs:#x}..{fe:#x}; int_br={[hex(c) for c, _, _ in int_br]}"
        elif addr in jt_hits:
            cfg_role = "jump-table-arm"
            jt_desc = ",".join(f"lea={la:#x}->tbl={tv:#x}[{idx}]" for la, tv, idx in jt_hits[addr][:3])
            role_note = f"jump-table target ({jt_desc})"
        elif enc.mnemonic == "nop" and not preds.get(addr):
            cfg_role = "align-nop"
            role_note = f"{enc.size}B align-nop padding after {prev_desc}"
        elif int_br:
            cfg_role = "internal-branch"
            br_desc = ",".join(f"{c:#x}({m})" for c, m, _ in int_br[:5])
            role_note = f"internal BB targeted by [{br_desc}]"
        else:
            pr = preds.get(addr, [])
            require(pr and all(m == "fallthrough" for _, m in pr), f"{addr:#x} unexpected preds={pr}")
            cfg_role = "fallthrough"
            role_note = f"pure fallthrough after {prev_desc}"

        evid = (
            f"FDE={fs:#x}..{fe:#x}(+{addr - fs:#x},linear={len(insns)} insns,0 gaps); "
            f"enc={enc.address:#x}+{off_in}({enc.bytes.hex()}:{enc_desc}); prev={prev_desc}; "
            f"role={role_note}; {lpad_str}; "
            f"ext_refs=0(rel=0,br=0,rip=0,imm=0;ctrl 0x9bac98={len(rip_hits[POS_GOT_SLOT])} refs)"
            f"{spill_str}"
        )
        rows.append(
            {
                "addr": f"{addr:#x}",
                "orig_sub": orig_sub,
                "ghidra_size": f"{gsize:#x}",
                "in_task_b": str(in_task_b),
                "pos_kind": pos_kind,
                "elf_section": sec_name,
                "is_independent_entry": "false",
                "verdict": "resolved",
                "proposed_cls": "na:other",
                "proposed_sub": "dup:ghidra-split",
                "evidence_grade": "观测",
                "cfg_role": cfg_role,
                "parent_fde": f"{fs:#x}..{fe:#x}",
                "parent_in_gt": str(fs in gstarts).lower(),
                "parent_identity": str(pmeta["identity"]),
                "parent_identity_unknown": str(bool(pmeta["unknown"])).lower(),
                "ext_ref_count": "0",
                "lsda_lpad_match": str(is_lpad).lower(),
                "concrete_symbol": f"mid-FDE({fs:#x}..{fe:#x}, {cfg_role})",
                "evidence_detail": evid,
            }
        )

    return rows, clamp_calls


def analyze_c5_preaudit(so_path: str, pkl_path: str) -> Tuple[List[Dict[str, str]], Dict[str, int]]:
    """Read-only C5 pre-audit of all 1,545 .text FDE starts absent from Ghidra's 13,263 starts."""
    elf = Elf(so_path)
    rel_map = elf.relative_relocs()
    fdes = parse_eh_frame_with_lsda(elf)
    tsec = elf.sec(".text")
    t_lo, t_hi = tsec["addr"], tsec["addr"] + tsec["size"]
    text_fdes = [(fs, fe, lsda) for fs, fe, lsda in fdes if t_lo <= fs < t_hi]
    require(len(text_fdes) == EXPECTED_TEXT_FDE_COUNT)

    with open(pkl_path, "rb") as f:
        gstarts = set(pickle.load(f))
    require(len(gstarts) == EXPECTED_GHIDRA_STARTS)

    missing_fdes = [(fs, fe, lsda) for fs, fe, lsda in text_fdes if fs not in gstarts]
    require(len(missing_fdes) == EXPECTED_C5_MISSING)

    gt = load_c5_upstream_triage()
    game_fdes = {
        a for a, r in gt.items()
        if r["cls"] in ("implemented", "real-missing")
        or (r["module"] != "—" and r["module"].startswith("src/"))
    }
    all_fde_starts = [x[0] for x in fdes]

    def fde_of(va: int) -> Optional[int]:
        i = bisect.bisect_right(all_fde_starts, va) - 1
        return fdes[i][0] if i >= 0 and fdes[i][0] <= va < fdes[i][1] else None

    missing_set = {fs for fs, _, _ in missing_fdes}
    rel_by_add: Dict[int, List[int]] = collections.defaultdict(list)
    for off, add in rel_map.items():
        if add in missing_set:
            rel_by_add[add].append(off)
    slot_to_missing = {o: m for m, offs in rel_by_add.items() for o in offs}

    tb = elf.data[tsec["offset"] : tsec["offset"] + tsec["size"]]
    n = len(tb)
    callers_direct: Dict[int, Set[int]] = collections.defaultdict(set)
    callers_slot: Dict[int, Set[int]] = collections.defaultdict(set)
    for i in range(n - 7):
        b = tb[i]
        if b in (0xE8, 0xE9):
            dst = t_lo + i + 5 + struct.unpack_from("<i", tb, i + 1)[0]
            if dst in missing_set:
                cf = fde_of(t_lo + i)
                if cf is not None and cf != dst:
                    callers_direct[dst].add(cf)
        elif (b == 0xFF and tb[i + 1] in (0x15, 0x25)) or (
            b in (0x48, 0x4C) and tb[i + 1] in (0x8B, 0x8D) and (tb[i + 2] & 0xC7) == 0x05
        ):
            off = 2 if b == 0xFF else 3
            ilen = 6 if b == 0xFF else 7
            tgt = t_lo + i + ilen + struct.unpack_from("<i", tb, i + off)[0]
            if tgt in slot_to_missing:
                cf = fde_of(t_lo + i)
                if cf is not None:
                    callers_slot[slot_to_missing[tgt]].add(cf)

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    summary: Dict[str, int] = collections.Counter()
    out_rows: List[Dict[str, str]] = []

    for fs, fe, lsda in missing_fdes:
        insns = list(md.disasm(elf.read(fs, fe - fs), fs))
        fams: Set[str] = set()
        callees: Set[int] = set()
        dealloc_only = True
        has_dealloc = False
        for ins in insns:
            if ins.mnemonic in ("call", "jmp") and ins.operands and ins.operands[0].type == X86_OP_IMM:
                d = ins.operands[0].imm
                if not (fs <= d < fe):
                    callees.add(d)
                    if d != 0x94B340:
                        dealloc_only = False
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    tva = ins.address + ins.size + op.mem.disp
                    loc = decode_any_location(elf, rel_map, tva)
                    if loc:
                        f = loc[0]
                        if f.startswith("src/"):
                            fams.add("src")
                        elif "/rustc/" in f or "/rust/deps/" in f:
                            fams.add("std")
                        elif "/gdext-" in f or "/godot-" in f:
                            fams.add("gdext")
                        else:
                            fams.add("registry")
                    elif tva in rel_map:
                        t = rel_map[tva]
                        callees.add(t)
                        if t == 0x528070:
                            has_dealloc = True
                        elif t != 0x9254AB:
                            dealloc_only = False

        require("src" not in fams, f"Unexpected src/ Location in missing FDE {fs:#x}")
        if "std" in fams:
            loc_fam = "std"
        elif "gdext" in fams:
            loc_fam = "gdext"
        elif "registry" in fams:
            loc_fam = "registry"
        else:
            loc_fam = "none"
        summary[f"loc:{loc_fam}"] += 1

        all_callers = callers_direct.get(fs, set()) | callers_slot.get(fs, set())
        gc = sorted(c for c in all_callers if c in game_fdes)
        gce = sorted(c for c in callees if c in game_fdes)
        if not (gc or gce):
            continue

        sz = fe - fs
        gc_names = [gt[x]["name"] for x in gc]
        gce_names = [gt[x]["name"] for x in gce]
        if gce_names and all("WeakCaller::call" in nm for nm in gce_names):
            cat = "weak_caller_vtable_shim"
        elif gc_names and all("deserialize_struct<" in nm for nm in gc_names):
            cat = "serde_deserialize_helper"
        elif sz <= 0x20 and rel_by_add.get(fs):
            cat = "tiny_vtable_stub_le_32B"
        elif has_dealloc and dealloc_only:
            cat = "dealloc_drop_glue"
        elif loc_fam == "std":
            cat = "std_io_mono"
        else:
            cat = "other_game_connected"
        summary[f"cat:{cat}"] += 1

        note = "-"
        if fs == 0x4D90E0:
            note = "swallowed by Ghidra split 0x4d90df (FnOnce::call_once vtable shim 0x95f3e8)"
        elif fs == 0x507F90:
            note = "parent FDE of 6 Task C Edge splits (std::io::read_to_string::<GzDecoder>)"
        elif fs == 0x5210B0:
            note = "parent FDE of 2 Task C Edge splits (GraphwarFunctionEvolutionator drop-glue)"
        elif fs == 0x3B7DD0:
            # Verify sequential Option drops inside drop_in_place<RcInner<RefCell<GraphwarBackend>>>:
            # 0x3b76c0 (Option<GraphwarGameServer>, niche 4), 0x3b7550 (Option<GraphwarGameClient>),
            # 0x3b7920 (Option<GraphwarReplayPlayer>, niche 2), 0x3b7ac0 (Option<GraphwarLanBroadcasterV6>)
            seq_calls = [
                i.operands[0].imm
                for i in insns
                if i.mnemonic == "call" and i.operands and i.operands[0].type == X86_OP_IMM
                and i.operands[0].imm in (0x3B76C0, 0x3B7550, 0x3B7920, 0x3B7AC0)
            ]
            require(seq_calls[:4] == [0x3B76C0, 0x3B7550, 0x3B7920, 0x3B7AC0], f"0x3b7dd0 drop seq={seq_calls}")
            require(any(
                i.mnemonic == "cmp" and i.op_str == "dword ptr [rdi], 4"
                for i in md.disasm(elf.read(0x3B76C0, 0x20), 0x3B76C0)
            ), "0x3b76c0 missing Option<GraphwarGameServer> niche 4")
            require(any(
                i.mnemonic == "cmp" and i.op_str == "dword ptr [rdi], 2"
                for i in md.disasm(elf.read(0x3B7920, 0x20), 0x3B7920)
            ), "0x3b7920 missing Option<GraphwarReplayPlayer> niche 2")
            note = (
                "core::ptr::drop_in_place<alloc::rc::RcInner<core::cell::RefCell<"
                "graphwarrust::graphwar_backend::GraphwarBackend>>> "
                "(calls 0x3b76c0 Option<Server> niche=4, 0x3b7550 Option<Client>, "
                "0x3b7920 Option<ReplayPlayer> niche=2, 0x3b7ac0 Option<LanBroadcasterV6>; "
                "macOS x86_64 0x117a00 / arm64 0x15bc88)"
            )

        out_rows.append(
            {
                "fde_start": f"{fs:#x}",
                "fde_end": f"{fe:#x}",
                "fde_size": f"{sz:#x}",
                "has_lsda": str(lsda is not None).lower(),
                "loc_family": loc_fam,
                "category": cat,
                "reloc_slots": ",".join(f"{x:#x}" for x in sorted(rel_by_add.get(fs, []))[:4]) or "-",
                "game_callers": ",".join(f"{x:#x}:{gt[x]['name'] or gt[x]['module']}" for x in gc[:3]) or "-",
                "game_callees": ",".join(f"{x:#x}:{gt[x]['name'] or gt[x]['module']}" for x in gce[:3]) or "-",
                "note": note,
            }
        )

    return out_rows, dict(summary)


def validate_invariants(rows: List[Dict[str, str]]) -> None:
    """Strict structural & negative-test invariant validator for unknown_c_edge.tsv rows."""
    if len(rows) != 97:
        raise ValueError(f"Expected 97 rows, got {len(rows)}")
    addrs = [int(r["addr"], 16) for r in rows]
    expected_addrs = [x[0] for x in FROZEN_97]
    if addrs != expected_addrs:
        raise ValueError("Row address order/set differs from frozen 97 targets")
    by_addr = {int(r["addr"], 16): r for r in rows}

    # Check exact bucket totals
    c_pos = collections.Counter(r["pos_kind"] for r in rows)
    if c_pos != {"insn_boundary": 37, "mid_insn": 51, "no_fde": 9}:
        raise ValueError(f"Unexpected pos_kind breakdown: {c_pos}")
    c_ind = collections.Counter(r["is_independent_entry"] for r in rows)
    if c_ind != {"false": 84, "true": 13}:
        raise ValueError(f"Unexpected is_independent_entry breakdown: {c_ind}")
    c_sub = collections.Counter((r["proposed_cls"], r["proposed_sub"]) for r in rows)
    expected_sub = {
        ("na:other", "dup:ghidra-split"): 84,
        ("na:other", "third-party"): 9,
        ("na:std-mono", "spec-std"): 2,
        ("na:other", "crt-runtime"): 2,
    }
    if c_sub != expected_sub:
        raise ValueError(f"Unexpected cls/sub breakdown: {c_sub}")

    # Consistency rules per row
    for r in rows:
        ind = r["is_independent_entry"] == "true"
        ext = int(r["ext_ref_count"])
        if ind and ext == 0:
            raise ValueError(f"{r['addr']}: independent entry must have ext_ref_count > 0")
        if not ind and ext != 0:
            raise ValueError(f"{r['addr']}: non-independent split must have ext_ref_count == 0")
        if r["pos_kind"] == "mid_insn" and ind:
            raise ValueError(f"{r['addr']}: mid_insn cannot be independent entry")
        if r["pos_kind"] == "no_fde" and not ind:
            raise ValueError(f"{r['addr']}: C3 no_fde rows here must be independent entries")

    # Key adjudication checks
    r_50908d = by_addr[0x50908D]
    if r_50908d["is_independent_entry"] != "false" or r_50908d["proposed_sub"] != "dup:ghidra-split":
        raise ValueError("0x50908d (Task B overlap) must be resolved as non-independent dup:ghidra-split")
    r_4d90df = by_addr[0x4D90DF]
    if r_4d90df["parent_fde"] != "0x4d8ff0..0x4d90e0" or r_4d90df["is_independent_entry"] != "false":
        raise ValueError("0x4d90df must be non-independent mid-insn inside 0x4d8ff0..0x4d90e0")
    r_59e74e = by_addr[0x59E74E]
    if r_59e74e["lsda_lpad_match"] != "true" or r_59e74e["cfg_role"] != "lsda-lpad":
        raise ValueError("0x59e74e must be recorded as lsda-lpad")
    for a in (0x64D4F0, 0x64D5FA, 0x64E921, 0x65EA14):
        if by_addr[a]["is_independent_entry"] != "true" or by_addr[a]["proposed_sub"] != "third-party":
            raise ValueError(f"{a:#x} must be independent third-party multi-entry asm")
    for a in (0x94EA98, 0x94EAF8):
        if by_addr[a]["proposed_cls"] != "na:std-mono" or by_addr[a]["proposed_sub"] != "spec-std":
            raise ValueError(f"{a:#x} (libunwind) must be na:std-mono / spec-std")
    for a in (0x94EB50, 0x94EB70):
        if by_addr[a]["proposed_cls"] != "na:other" or by_addr[a]["proposed_sub"] != "crt-runtime":
            raise ValueError(f"{a:#x} (glibc libc_nonshared.a) must be na:other / crt-runtime")


def run_negative_tests(rows: List[Dict[str, str]]) -> None:
    """Confirm validate_invariants() rejects corrupted/misclassified rows (negative controls)."""
    # Test 1: dropping a row fails
    try:
        validate_invariants(rows[:-1])
        raise AssertionError("Negative test 1 failed: accepted 96 rows")
    except ValueError:
        pass
    # Test 2: marking 0x50908d independent fails
    mut = [dict(r) for r in rows]
    for r in mut:
        if r["addr"] == "0x50908d":
            r["is_independent_entry"] = "true"
            r["ext_ref_count"] = "1"
    try:
        validate_invariants(mut)
        raise AssertionError("Negative test 2 failed: accepted independent 0x50908d")
    except ValueError:
        pass
    # Test 3: marking 0x64d4f0 non-independent (blind inside-FDE assumption) fails
    mut2 = [dict(r) for r in rows]
    for r in mut2:
        if r["addr"] == "0x64d4f0":
            r["is_independent_entry"] = "false"
            r["proposed_sub"] = "dup:ghidra-split"
            r["ext_ref_count"] = "0"
    try:
        validate_invariants(mut2)
        raise AssertionError("Negative test 3 failed: accepted blind dup:ghidra-split on 0x64d4f0")
    except ValueError:
        pass


    # Test 4 (A2): swapping stat64 <-> fstat64, jumpto <-> getcontext, AND sibling AES-NI key_expansion symbols MUST fail
    for a1, a2 in ((0x94EB50, 0x94EB70), (0x94EA98, 0x94EAF8), (0x64E367, 0x64E3E7), (0x64E3E0, 0x64E400)):
        bad_spec = dict(NO_FDE_SPECS[a1], symbol=NO_FDE_SPECS[a2]["symbol"])
        try:
            verify_no_fde_symbol_binding(a1, bad_spec)
            raise AssertionError(f"Negative test 4 failed: accepted swapped no_fde symbol {a1:#x}<->{a2:#x}")
        except AssertionError as exc:
            if "Negative test 4 failed" in str(exc):
                raise
    # Test 5 (A2): swapping multi-entry _aesni_encrypt6 <-> _aesni_encrypt8 MUST fail
    bad_me = dict(MULTI_ENTRY_SPECS[0x64D4F0], symbol=MULTI_ENTRY_SPECS[0x64D5FA]["symbol"])
    try:
        verify_multi_entry_symbol_binding(0x64D4F0, 0x64D4A0, bad_me, PARENT_META[0x64D4A0])
        raise AssertionError("Negative test 5 failed: accepted swapped multi-entry symbol")
    except AssertionError as exc:
        if "Negative test 5 failed" in str(exc):
            raise


def check_handoff_parity(handoff_path: str) -> None:
    """Cross-check exact 97/97 parity with frozen handoff task_c_edge.tsv when explicitly requested."""
    if not os.path.exists(handoff_path):
        raise FileNotFoundError(f"explicit --handoff-tsv does not exist: {handoff_path}")
    got: List[Tuple[int, str, int, int, int, int, str]] = []
    with open(handoff_path, "r", encoding="utf-8") as f:
        hdr = f.readline().rstrip("\n").split("\t")
        for line in f:
            if not line.strip():
                continue
            r = dict(zip(hdr, line.rstrip("\n").split("\t")))
            got.append(
                (
                    int(r["addr"], 16),
                    r["sub"],
                    int(r["size"], 16),
                    int(r["parent_fde_lo"], 16),
                    int(r["parent_fde_hi"], 16),
                    int(r["in_task_b"]),
                    r["pos_kind"],
                )
            )
    if got != FROZEN_97:
        raise RuntimeError(f"FROZEN_97 differs from {handoff_path}!")


def format_tsv(header: List[str], rows: List[Dict[str, str]]) -> str:
    lines = ["\t".join(header)]
    for r in rows:
        lines.append("\t".join(r[c] for c in header))
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Task C Edge (97 targets) + C5 read-only binary verifier")
    ap.add_argument("--so", default=None, help="Path to libgraphwarrust.so")
    ap.add_argument("--funcstarts", default=None, help="Path to funcstarts_ghidra_va.pkl (for C5)")
    ap.add_argument("--handoff-tsv", default=None, help="Optional path to task_c_edge.tsv for parity check")
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/unknown_c_edge.tsv")
    ap.add_argument("--write-c5", action="store_true", help="Write re/fixtures/c5_missing_fde_preaudit.tsv")
    ap.add_argument("--check", action="store_true", help="Verify TSVs match fresh binary analysis")
    args = ap.parse_args(argv)

    if not args.write and not args.write_c5 and not args.check:
        args.check = True

    so_path = find_so(args.so)
    pkl_path = find_funcstarts_pkl(args.funcstarts)
    if args.handoff_tsv:
        check_handoff_parity(args.handoff_tsv)

    rows, clamp_calls = analyze_all(so_path, pkl_path)
    validate_invariants(rows)
    run_negative_tests(rows)
    expected = format_tsv(HEADER, rows)

    if args.write:
        os.makedirs(os.path.dirname(TSV_PATH), exist_ok=True)
        with open(TSV_PATH, "w", encoding="utf-8", newline="\n") as f:
            f.write(expected)
        print(f"Wrote {len(rows)} rows to {TSV_PATH}")

    c5_rows = None
    c5_summary = None
    if args.write_c5 or (args.check and os.path.exists(C5_TSV_PATH)):
        c5_rows, c5_summary = analyze_c5_preaudit(so_path, pkl_path)
        c5_expected = format_tsv(C5_HEADER, c5_rows)
        if args.write_c5:
            with open(C5_TSV_PATH, "w", encoding="utf-8", newline="\n") as f:
                f.write(c5_expected)
            print(f"Wrote {len(c5_rows)} game-connected C5 rows to {C5_TSV_PATH} (summary={c5_summary})")

    if args.check:
        if not os.path.exists(TSV_PATH):
            print(f"ERROR: missing {TSV_PATH}", file=sys.stderr)
            return 2
        with open(TSV_PATH, "r", encoding="utf-8") as f:
            actual = f.read()
        if actual != expected:
            print(f"ERROR: {TSV_PATH} differs from fresh binary audit!", file=sys.stderr)
            return 2
        if c5_rows is not None:
            with open(C5_TSV_PATH, "r", encoding="utf-8") as f:
                c5_actual = f.read()
            if c5_actual != c5_expected:
                print(f"ERROR: {C5_TSV_PATH} differs from fresh C5 binary scan!", file=sys.stderr)
                return 2
        c_role = collections.Counter(r["cfg_role"] for r in rows)
        c_p_unk = collections.Counter(r["parent_identity_unknown"] for r in rows)
        print(
            f"OK: 97/97 Task C Edge rows verified byte-for-byte "
            f"(independent=13[4 inside-FDE ring asm + 9 no-FDE], dup:ghidra-split=84[51 mid + 33 boundary]; "
            f"roles={dict(sorted(c_role.items()))}; parent_identity_unknown={dict(sorted(c_p_unk.items()))}; "
            f"0x94eb70_clamp={clamp_calls}; neg_tests=5/5 PASS)"
        )
        if c5_rows is not None:
            print(f"OK: C5 read-only pre-audit verified ({len(c5_rows)} game-connected / 1545 missing .text FDEs; 0 src/ locs)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
