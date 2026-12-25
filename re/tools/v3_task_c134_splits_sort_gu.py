#!/usr/bin/env python3
"""Independent 5-platform binary verifier for Campaign v3 Tasks C1 + C3 + C4 (41 rows).

Verifies all 41 frozen Campaign v3 targets directly against the read-only original 2.0.60
shipping binaries under `.reference/`:
  - Task C1 (27 rows): 27 non-FDE-start Ghidra addresses inside 21 `.eh_frame` parent FDEs
    (21 mid-instruction splits + 6 interior basic-block / align-NOP boundary splits; 0 true
    independent secondary entries). Independently verifies `.eh_frame`/`.eh_frame_hdr` parity
    (13,430 FDEs), gap-free linear parent disassembly, LSDA landing pads (0/27 match), jump
    tables (0/27), all 5 ELF external reference channels (0/27 ext refs), and non-circular
    binary provenance for the 2 off-denominator parent FDEs (`0x5317d0`, `0x850660`) and 3
    currently unattributed parent FDEs (`0x598250`, `0x83f5d0`, `0x86f460`).
  - Task C3 (1 row): `0x45e5d0` (763 B, former `na:std-mono / struct:sortmono`). Proves exact
    5-platform identity `core::ptr::drop_in_place<core::result::Result<
    reqwest::blocking::response::Response, reqwest::error::Error>>` (`na:other / drop-glue`,
    `观测`) and proves from `funcstarts_ghidra_va.pkl` + `.eh_frame` + Capstone why fixing
    `build_index()` in Task A3 dropped its false `self_calls=2` (clamped calls to swallowed
    off-denom sibling FDEs `0x45e8d0` and `0x45eab0`) to `0`, invalidating Rule A `sortmono`.
  - Task C4 (13 rows): all 13 `G - U` addresses that moved to `L4-prop` under Task A3.
    Proves all 13 shifted solely from Task A3 call-graph fixes (never v2 L6 integration),
    verifies exact 5-platform binary identity for all 13 (`观测`), and flags the 4 rows
    misclassified by `L4-prop` (`0x3ba1a0`, `0x3cc9d0`, `0x4da380`, `0x530ae0`) alongside
    the 9 class-confirmed rows (`0x45fbb0`, `0x530690`, `0x597940`, `0x597dc0`, `0x72eab0`,
    `0x83afb0`, `0x83c5a0`, `0x83c7e0`, `0x867ac0`).

Verifier guarantees:
  - ZERO circular reads of any triage ledger or scratch workspace (AST-verified).
  - ZERO `assert` statements (AST-verified; safe and identical under `python -O`).
  - Live positive controls (`0x9bac98 -> 0x3c2530`, `0x5093f0`, `0x4ed670 -> math_function.rs`)
    and 10 built-in adversarial negative tests executed on every `--check`.

Usage:
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python re/tools/v3_task_c134_splits_sort_gu.py --write
    /home/CG/Myprojects/graphwar2-rebuild/.reference/venv/bin/python -O re/tools/v3_task_c134_splits_sort_gu.py --check
"""

from __future__ import annotations

import argparse
import ast
import bisect
import csv
import hashlib
import os
import pickle
import struct
import subprocess
import sys
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

SCRIPT_PATH = Path(__file__).resolve()
HERE = SCRIPT_PATH.parent
RE_DIR = HERE.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures" / "v3_task_c134_splits_sort_gu.tsv"

sys.path.insert(0, str(HERE))
from loc_xrefs import Elf  # noqa: E402
from unknown_c_mid import (  # noqa: E402
    extract_panic_locations,
    parse_eh_frame_hdr,
    parse_eh_frame_with_lsda,
    parse_lsda,
    scan_all_refs,
)
import win_names  # noqa: E402

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
ANDROID_SO_SHA256 = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
FROZEN_GHIDRA_COUNT = 13263
EH_FDE_COUNT = 13430
DEALLOC_VA = 0x528070
UNWIND_RESUME_VA = 0x94B340
POS_CTRL_GOT_SLOT = 0x9BAC98
POS_CTRL_GOT_TGT = 0x3C2530
POS_CTRL_DIRECT_FN = 0x5093F0
POS_CTRL_LOC_FN = 0x4ED670

VALID_GRADES = frozenset(("逐位", "观测", "推断", "未知"))
VALID_SUBTASKS = frozenset(("C1", "C3", "C4"))
VALID_CLASSES = frozenset(("na:other", "na:std-mono", "na:gdext-glue"))
VALID_L4_AUDIT = frozenset(("n/a", "confirmed-cls", "misclassified-cls"))

HEADER = [
    "addr",
    "subtask",
    "fde_start",
    "fde_end",
    "fde_size",
    "fde_sha256_16",
    "is_independent_entry",
    "split_kind",
    "parent_in_ghidra_13263",
    "ext_ref_count",
    "lsda_lpad_match",
    "verdict",
    "proposed_cls",
    "proposed_sub",
    "l4_audit_status",
    "evidence_grade",
    "concrete_symbol",
    "parent_or_caller",
    "cross_platform_witnesses",
    "a3_mechanism",
    "evidence_detail",
]

# Frozen C1 specs: (child_addr, parent_fde_lo, expected_split_kind, expected_parent_in_13263, parent_note)
C1_SPECS = [
    (0x50862C, 0x5085C0, "mid_insn", True, "in_13263; loc=library/std/src/io/mod.rs:432:49 (std/third-party IO reader)"),
    (0x50876C, 0x508740, "mid_insn", True, "in_13263; chunked_transfer::encoder::Encoder::write (caller 0x3e5dd0<-tiny_http)"),
    (0x529BC1, 0x529BC0, "mid_insn", True, "in_13263; third-party reqwest/tokio mpsc helper (callee of 0x597940)"),
    (0x52B53A, 0x52B4D0, "mid_insn", True, "in_13263; third-party reqwest/hyper drop-glue helper (0x52b4d0..0x52b596)"),
    (0x530691, 0x530690, "mid_insn", True, "in_13263; also C4 target: drop_in_place<Vec<http::header::map::Bucket<HeaderValue>>>"),
    (0x530DCF, 0x530D90, "mid_insn", True, "in_13263; drop_in_place<(reqwest::Request, tokio::oneshot::Sender<Result<Response, Error>>)>"),
    (0x5313A3, 0x531350, "insn_boundary", True, "in_13263; post-call continuation after 0x53139e call 0x5a4f70 -> dealloc(rbx,0x20,8)"),
    (0x5317F4, 0x5317D0, "mid_insn", False, "OFF-DENOM(376B): futures_channel mpsc+oneshot drop glue (calls 0x5516e0 futures-channel/mpsc/mod.rs, 0x6711d0, 0x67fe60, 0x67ffc0; callers 0x5324c0, 0x532f70)"),
    (0x532258, 0x532230, "mid_insn", True, "in_13263; drop_in_place<Vec<_>> reqwest/rustls byte-owned buffer drop (130B)"),
    (0x595A30, 0x595950, "mid_insn", True, "in_13263; third-party reqwest/hyper/tokio helper (0x595950..0x595b86)"),
    (0x596272, 0x596110, "mid_insn", True, "in_13263; third-party reqwest/hyper/tokio helper (0x596110..0x596481)"),
    (0x59797C, 0x597940, "mid_insn", True, "in_13263; also C4 target: Arc<tokio::sync::mpsc::chan::Chan<(Request, oneshot::Sender<...>), unbounded::Semaphore>>::drop_slow"),
    (0x597DD3, 0x597DC0, "mid_insn", True, "in_13263; also C4 target: Arc<Mutex<hyper_util::client::legacy::pool::PoolInner<...>>>::drop_slow"),
    (0x598283, 0x598250, "mid_insn", True, "UNKNOWN-GT(174B): Arc<tokio::sync::oneshot::Inner<Result<http::Response<Incoming>, TrySendError<...>>>>::drop_slow (GOT 0x9bc520; callers 0x52ea30/0x52f8e0 tokio/oneshot.rs, 0x583490 hyper-util/client.rs, 0x598950 hyper/dispatch.rs; dealloc 0x140B align 8)"),
    (0x59D015, 0x59CE80, "insn_boundary", True, "in_13263; 11B loop-alignment NOP padding between 0x59d013 jmp 0x59d02d and loop header 0x59d020"),
    (0x59E63A, 0x59DAE0, "mid_insn", True, "in_13263; rustls ConnectionCommon/ClientConnection deframer+drop path (3219B)"),
    (0x59F166, 0x59F0E0, "mid_insn", True, "in_13263; <reqwest::connect::Connector>::connect_with_maybe_proxy::{closure#0} (loc=reqwest-0.12.5/src/connect.rs:274:97)"),
    (0x59F5C7, 0x59F0E0, "insn_boundary", True, "in_13263; fall-through after 0x59f5c5 jne 0x59f63d accessing parent stack [rsp+0xcc8] in reqwest Connector"),
    (0x59F940, 0x59F0E0, "mid_insn", True, "in_13263; <reqwest::connect::Connector>::connect_with_maybe_proxy::{closure#0} (loc=reqwest-0.12.5/src/connect.rs:274:97)"),
    (0x59FA22, 0x59F0E0, "insn_boundary", True, "in_13263; interior cleanup BB reached by fall-through + internal jumps [0x59f855, 0x59f86f] reading [rsp+0x458] in reqwest Connector"),
    (0x83F5F4, 0x83F5D0, "mid_insn", True, "UNKNOWN-GT/C2(92B): core::ptr::drop_in_place<Vec<Box<dyn ...>>> clap_builder CGU copy (calls 0x843b10 187B [Box<dyn>] slice drop + dealloc cap*16 align 8; caller 0x842020<-0x84bed0 clap_builder/parser.rs:642)"),
    (0x85067B, 0x850660, "mid_insn", False, "OFF-DENOM(134B): clap_builder Vec<40B-elem-with-Vec<8B>> drop glue (3 calls from 0x845760 clap_builder/parser.rs:668,arg_matcher.rs:189; inner cap*8 + outer cap*0x28 dealloc)"),
    (0x8690BB, 0x868E90, "insn_boundary", True, "in_13263; post-call continuation after 0x8690b5 call [rip+...] + internal jump 0x86b965 in clap_builder HelpTemplate::write_templated_help"),
    (0x8697C0, 0x868E90, "mid_insn", True, "in_13263; clap_builder::output::help_template::HelpTemplate::write_templated_help (13705B)"),
    (0x869D94, 0x868E90, "mid_insn", True, "in_13263; clap_builder::output::help_template::HelpTemplate::write_templated_help (13705B)"),
    (0x86BB63, 0x868E90, "insn_boundary", True, "in_13263; interior loop header reached by internal jumps [0x86b186, 0x86bb7e] in clap_builder HelpTemplate::write_templated_help"),
    (0x86F46A, 0x86F460, "mid_insn", True, "UNKNOWN-GT(135B): clap_builder Vec<24B-Cow-or-Str> drop glue (2 calls from 0x86d890<-0x866a90 clap_builder/output/help_template.rs:872; loops stride 0x18 with signed neg/jo/jae owned check deallocating (ptr,cap,1) then outer cap*0x18)"),
]

# C1 special parent cross-platform witnesses (for the 2 off-denom + 3 unknown-GT parents)
C1_SPECIAL_PARENT_XPLAT = {
    0x5317D0: ("macOS-x64=0x196a80;macOS-arm64=0x17c920;Android=0x4da16c;Win-x64=0x204250", ["futures_channel", "mpsc", "Receiver"]),
    0x598250: ("macOS-x64=0x1d5650;macOS-arm64=0x1c6868;Android=0x4daeec;Win-x64=0x204480", ["tokio", "oneshot", "Inner"]),
    0x850660: ("Win-x64=0x120ad0;Android=0x79c62c(clap_builder::Vec)", ["clap_builder", "Vec"]),
    0x83F5D0: ("Win-x64=0x44e70;Android=0x492ccc(Vec<Box<dyn>>)", ["Vec", "Box"]),
    0x86F460: ("Android=0x7967b0(clap_builder Vec<StyledStr/Str>)", ["clap_builder", "Vec"]),
}

# Frozen C3 spec
C3_SPEC = {
    "addr": 0x45E5D0,
    "proposed_cls": "na:other",
    "proposed_sub": "drop-glue",
    "concrete_symbol": "core::ptr::drop_in_place<core::result::Result<reqwest::blocking::response::Response, reqwest::error::Error>>",
    "parent_or_caller": "sole caller 0x4581d0 (get_global_server_address, 2 sites: 0x4584ea normal + 0x4585c5 unwind)",
    "xplat": "macOS-x64=0x262b0;macOS-arm64=0x140704;Android=0x491e98/0x4d6864;Win-x64=0x1868a0",
    "a3_mechanism": "Pre-A3 build_index() spanned [0x45e5d0, starts[i+1]=0x45eb10) swallowing 4 off-denom FDEs (0x45e8d0,0x45e9a0,0x45ea50,0x45eab0); bisect_right clamped 0x45e804->0x45e8d0 and 0x45e884->0x45eab0 to owner=0x45e5d0 (false self_calls=2 + imul 0x68 -> L2-struct Rule A sortmono). A3 exact FDE decoding dropped self_calls to 0, clearing the false sortmono heuristic.",
    "evidence_detail": "Linux FDE 0x45e5d0..0x45e8cb (763B); cmp dword [rdi],3 -> jmp 0x45f0a0 (drop_in_place<reqwest::error::Error>); Ok path drops HeaderMap (0x3cc700 + 2x imul 0x68 Bucket stride), Extensions (0x4843b0), Url, Body (0x597b90, 0x45e8d0, 0x45eab0, 0x45f490, 0x45f610, 0x45f4f0); sole caller 0x4581d0 fetches https://graphwar.com/graphwar_II_ip.txt via 0x461680.",
}

# Frozen C4 specs (13 addresses in G - U)
C4_SPECS = [
    {
        "addr": 0x3BA1A0,
        "proposed_cls": "na:other",
        "proposed_sub": "drop-glue",
        "l4_audit_status": "misclassified-cls",
        "concrete_symbol": "core::ptr::drop_in_place<graphwarrust::graphwar_button::GraphwarButton>",
        "parent_or_caller": "vtable@0x951148(sz=0x98,al=8,+0x18=0x3b6730)<-0x427410,0x428fa0(godot-cell/guards.rs); direct caller 0x3a1bf0",
        "xplat": "macOS-x64=0x40a90;macOS-arm64=0xe20bc(InstanceStorage);Android=0x395060/0x3af58c/0x4d7b1c;Win-x64=0x46310",
        "a3_mechanism": "A3 cascade (0% v2-L6): pre-A3 only 0x3a1bf0(gdext,r0) voted (1<2); once 0x3cc9d0 flipped to gdext in r2 after A3 removed clamped off-denom edges, 0x3ba1a0 hit 2/2 gdext in r3 -> MISCLASSIFIED as na:gdext-glue.",
        "evidence_detail": "Exact byte match to src/graphwar_button.rs (sizeof=0x98 == vtable+0x08): +0x70 base Rc->0x525030(RcBox 0x18), +0x38 subscribers Vec<Box<dyn FnMut(&str)>>->0x3cc9d0+dealloc(cap*16), +0x88/+0x90 GStrings->[0x9c18f0+0x11e0], +0x00/+0x18 Gd handles->0x8cf4b0/0x3b89a0. Compiler drop glue of game struct -> na:other/drop-glue (L4-prop misclassified as na:gdext-glue).",
        "checks": {"vtable_slot": 0x951148, "vtable_size": 0x98, "callees": [0x3CC9D0, 0x3B89A0], "rcallees": [0x525030, 0x8CF4B0], "callers": [0x3A1BF0], "xplat_toks": ("GraphwarButton",)},
    },
    {
        "addr": 0x3CC9D0,
        "proposed_cls": "na:std-mono",
        "proposed_sub": "drop-glue",
        "l4_audit_status": "misclassified-cls",
        "concrete_symbol": "core::ptr::drop_in_place<[alloc::boxed::Box<dyn ...>]> [ICF slice fat-ptr drop: FnMut(&str) | FnMut(&mut GraphwarGameStateManager) | ...]",
        "parent_or_caller": "9 direct callers: 0x3b89a0, 0x3ba1a0(GraphwarButton), 0x419430, 0x419bd0, 0x43bef0(off-denom), 0x43c740, 0x4da380, 0x4db0a0, 0x5011d0(off-denom)",
        "xplat": "Android=0x3ba22c/0x650594;macOS-x64=0x26f00(Box<dyn FnMut>);macOS-arm64=0x7fd58;Win-x64=0x44e70(Vec<Box<dyn FnMut>>)",
        "a3_mechanism": "A3 removed 3 clamped off-denom edges (0x3c7630<-0x3c7af0, 0x43be70<-0x43bef0, 0x5011a0<-0x5011d0) + 0x43c740 became unknown; vote shifted 4/7(57.1%) -> 2/2(100% gdext: 0x419bd0,0x4db0a0) in r2 -> MISCLASSIFIED as na:gdext-glue.",
        "evidence_detail": "Generic 16B fat-ptr (data,vtable) slice drop loop (stride 0x10): calls [vtable+0] then __rust_dealloc(data, [vtable+8], [vtable+0x10]); unwind tail calls off-denom 0x3c7af0. Pure std/alloc Box<dyn Trait> slice drop glue -> na:std-mono (L4-prop misclassified as na:gdext-glue).",
        "checks": {"callees": [0x3C7AF0], "rcallees": [DEALLOC_VA], "callers": [0x3BA1A0, 0x4DA380], "clamped_offdenom": [(0x3C7AF0, 0x3C7630), (0x43BEF0, 0x43BE70), (0x5011D0, 0x5011A0)], "xplat_toks": ("Box", "FnMut")},
    },
    {
        "addr": 0x45FBB0,
        "proposed_cls": "na:gdext-glue",
        "proposed_sub": "drop-glue",
        "l4_audit_status": "confirmed-cls",
        "concrete_symbol": "core::ptr::drop_in_place<godot_core::meta::error::call_error::InnerCallError>",
        "parent_or_caller": "5 direct callers: 0x44ce90(godot_core::builtin::string), 0x44d670, 0x45f750(off-denom), 0x45f840(ConvertError, mutually recursive), 0x460050(off-denom)",
        "xplat": "macOS-x64=0x5e4f0;macOS-arm64=0x4a49c;Android=0x3817f8/0x45dfdc/0x7d0250;Win-x64=0xb61e0",
        "a3_mechanism": "A3 removed 2 clamped off-denom caller edges (0x45f670<-0x45f750 game, 0x45ff50<-0x460050 game); vote shifted 3/5(60.0%) -> 2/2(100% gdext: 0x44ce90,0x44d670) in r1 -> na:gdext-glue (CLASS CONFIRMED; corrects v2 G3 std_alloc_slice_core).",
        "evidence_detail": "Drops 4 Strings (+0x00,+0x18,+0x30,+0x48 via dealloc align 1) then tests niche [rbx+0x60]!=0x8000000000000001 and tail-jmps 0x45f840 (ConvertError drop, which calls back 0x45fbb0 and frees 0xc0B Box<InnerCallError>). Matches godot_core::meta::error::call_error::InnerCallError.",
        "checks": {"callees": [0x45F840], "rcallees": [DEALLOC_VA], "callers": [0x44CE90, 0x44D670, 0x45F840], "clamped_offdenom": [(0x45F750, 0x45F670), (0x460050, 0x45FF50)], "imm_hex": "8000000000000001", "xplat_toks": ("InnerCallError",)},
    },
    {
        "addr": 0x4DA380,
        "proposed_cls": "na:std-mono",
        "proposed_sub": "drop-glue",
        "l4_audit_status": "misclassified-cls",
        "concrete_symbol": "core::ptr::drop_in_place<alloc::vec::Vec<alloc::boxed::Box<dyn ...>>>",
        "parent_or_caller": "sole direct caller 0x4db0a0; calls 0x3cc9d0 ([Box<dyn ...>]) + __rust_dealloc(ptr, cap*16, 8)",
        "xplat": "Android=0x3945c0/0x3ae1f8/0x4d6ee8;Win-x64=0x44e70/0x15d9e0;macOS-x64=0x26f00(Box<dyn FnMut>)",
        "a3_mechanism": "A3 in-place r2 cascade (0% v2-L6): pre-A3 only 0x4db0a0(gdext,r1) voted (1<2); once 0x3cc9d0 flipped in-place during r2, 0x4da380 hit 2/2 gdext (0x3cc9d0,0x4db0a0) -> MISCLASSIFIED as na:gdext-glue.",
        "evidence_detail": "92B Vec<Box<dyn ...>> drop glue: calls 0x3cc9d0 (16B fat-ptr slice drop) then deallocates backing buffer (rdi=[rbx+8], rsi=cap<<4, rdx=8) on normal and LSDA unwind paths. Pure std/alloc Vec drop glue -> na:std-mono (L4-prop misclassified as na:gdext-glue).",
        "checks": {"callees": [0x3CC9D0], "rcallees": [DEALLOC_VA], "callers": [0x4DB0A0], "xplat_toks": ("Vec", "Box", "FnMut")},
    },
    {
        "addr": 0x530690,
        "proposed_cls": "na:other",
        "proposed_sub": "drop-glue",
        "l4_audit_status": "confirmed-cls",
        "concrete_symbol": "core::ptr::drop_in_place<alloc::vec::Vec<http::header::map::Bucket<http::header::value::HeaderValue>>>",
        "parent_or_caller": "sole direct caller 0x533e30; calls 0x534180 ([Bucket<HeaderValue>], stride 0x68) + dealloc(cap*0x68, 8); also C1 parent of 0x530691",
        "xplat": "macOS-x64=0xdb2a0;macOS-arm64=0x9b354;Android=0x4dfdec/0x4e45e0;Win-x64=0x1e5940",
        "a3_mechanism": "A3 fixed FDE truncation by C1 split 0x530691 (pre-A3 span was 1B `0x530690..0x530691`, hiding outgoing call 0x534180); restoring edge 0x530690->0x534180(third,r1) upgraded 1/1 -> 2/2 third in r2 (CLASS CONFIRMED).",
        "evidence_detail": "92B Vec<http::header::map::Bucket<HeaderValue>> drop glue: calls 0x534180 (0x68B Bucket slice drop) then deallocates (ptr, imul cap*0x68, align 8) on normal + unwind paths.",
        "checks": {"callees": [0x534180], "rcallees": [DEALLOC_VA], "callers": [0x533E30], "trunc_split": 0x530691, "imul": 0x68, "xplat_toks": ("Bucket", "HeaderValue")},
    },
    {
        "addr": 0x530AE0,
        "proposed_cls": "na:other",
        "proposed_sub": "drop-glue",
        "l4_audit_status": "misclassified-cls",
        "concrete_symbol": "core::ptr::drop_in_place<[futures_channel::oneshot::Sender<hyper_util::client::legacy::client::PoolClient<reqwest::async_impl::body::Body>>]>",
        "parent_or_caller": "5 callers (13 sites): 0x5329c0(VecDeque::drop), 0x534ac0, 0x553f30(Arc::drop), 0x5a3ea0(off-denom), 0x5a4100; unwind calls 0x530820(oneshot::Sender drop)",
        "xplat": "macOS-x64=0x199c70;macOS-arm64=0x17fdec;Android=0x4e02f0;Win-x64=0x234120",
        "a3_mechanism": "A3 removed clamped off-denom caller 0x5a3de0<-0x5a3ea0(third,r0); r1 vote shifted from 2 std / 2 third (50%) to 2 std (0x5329c0,0x553f30) / 1 third (0x5a4100) = 66.7% -> MISCLASSIFIED as na:std-mono.",
        "evidence_detail": "292B slice drop loop (stride 8) over futures_channel::oneshot::Sender<PoolClient<Body>>: sets atomic lock flags [r12+0x78/+0x58/+0x70], wakes/drops inner Arc via GOT 0x598610, and unwinds remaining elements via 0x530820 (verified third-party drop-glue). Third-party element slice drop -> na:other (L4-prop misclassified as na:std-mono).",
        "checks": {"callees": [0x530820], "rcallees": [0x598610], "callers": [0x5329C0, 0x553F30, 0x5A4100], "clamped_offdenom": [(0x5A3EA0, 0x5A3DE0)], "xplat_toks": ("oneshot", "Sender", "PoolClient")},
    },
    {
        "addr": 0x597940,
        "proposed_cls": "na:other",
        "proposed_sub": "drop-glue",
        "l4_audit_status": "confirmed-cls",
        "concrete_symbol": "alloc::sync::Arc<tokio::sync::mpsc::chan::Chan<(reqwest::async_impl::request::Request, tokio::sync::oneshot::Sender<core::result::Result<reqwest::async_impl::response::Response, reqwest::error::Error>>), tokio::sync::mpsc::unbounded::Semaphore>>::drop_slow",
        "parent_or_caller": "GOT 0x9bcd08 (34 sites / 14 FDEs incl. 0x578ce0/0x57a150/0x59a6c0 reqwest-0.12.5/src/blocking/client.rs); callees 0x575740(tokio/mpsc/list.rs), 0x529bc0; also C1 parent of 0x59797c",
        "xplat": "macOS-x64=0x1d58f0;macOS-arm64=0x1c6ae4;Android=0x4db110;Win-x64=0x204ed0",
        "a3_mechanism": "A3 fixed FDE truncation by C1 split 0x59797c (pre-A3 span 0x597940..0x59797c hid outgoing call 0x529bc0); restoring 0x597940->0x529bc0(third,r2) upgraded 1/1 -> 2/2 third in r2 (CLASS CONFIRMED).",
        "evidence_detail": "301B Arc::drop_slow for 0x200B align-0x80 (cache-line padded) tokio::sync::mpsc::chan::Chan used by reqwest::blocking::client runtime loop; calls 0x575740 (tokio-1.39.2/src/sync/mpsc/list.rs:357) and 0x529bc0 then lock dec [rbx+8] -> dealloc(0x200, 0x80).",
        "checks": {"got_slot": 0x9BCD08, "callees": [0x575740, 0x529BC0], "rcallees": [DEALLOC_VA], "trunc_split": 0x59797C, "imm_hex": "200", "xplat_toks": ("mpsc", "Chan", "Request")},
    },
    {
        "addr": 0x597DC0,
        "proposed_cls": "na:other",
        "proposed_sub": "drop-glue",
        "l4_audit_status": "confirmed-cls",
        "concrete_symbol": "alloc::sync::Arc<std::sync::poison::mutex::Mutex<hyper_util::client::legacy::pool::PoolInner<hyper_util::client::legacy::client::PoolClient<reqwest::async_impl::body::Body>, (http::uri::scheme::Scheme, http::uri::authority::Authority)>>>::drop_slow",
        "parent_or_caller": "GOT 0x9bca28 (50 sites / 20 FDEs incl. 0x54d3b0/0x551e70 hyper-util-0.1.6/src/client/legacy/pool.rs); 6 direct callees; also C1 parent of 0x597dd3",
        "xplat": "macOS-x64=0x1b5e70;macOS-arm64=0x1973b4;Android=0x50f248;Win-x64=0x234600",
        "a3_mechanism": "A3 fixed FDE truncation by C1 split 0x597dd3 (pre-A3 span was 19B `0x597dc0..0x597dd3`, hiding all 6 outgoing calls); restoring 5 L5-region third callees (0x5a3fb0,0x5a4100,0x5a48d0,0x5a49b0,0x5a4a90) upgraded 0 -> 5/5 third in r1 (CLASS CONFIRMED).",
        "evidence_detail": "861B Arc::drop_slow for 0xe8B Mutex<PoolInner> ArcInner: iterates hashbrown RawTable (0x50B buckets via tzcnt calling 0x5a4100/0x5a4a90), drops atomic-waker/oneshot + Weak refs (0x5978b0/0x597af0), lock dec [rbx+8] -> dealloc(0xe8, 8).",
        "checks": {"got_slot": 0x9BCA28, "callees": [0x5A3FB0, 0x5A4100, 0x5A48D0, 0x5A49B0, 0x5A4A90], "rcallees": [DEALLOC_VA, 0x5978B0], "trunc_split": 0x597DD3, "xplat_toks": ("PoolInner",)},
    },
    {
        "addr": 0x72EAB0,
        "proposed_cls": "na:other",
        "proposed_sub": "third-party",
        "l4_audit_status": "confirmed-cls",
        "concrete_symbol": "WelsEnc::ParamValidation(TagLogContext*, WelsEnc::TagWelsSvcCodingParam*) [body; called by wrapper 0x72eaa0 & ParamValidationExt 0x72ebf0]",
        "parent_or_caller": "2 direct callers: 0x72eaa0 (13B WelsEnc::ParamValidation_wrapper), 0x72ebf0 (WelsEnc::ParamValidationExt); callee 0x6e1a40 (WelsLog)",
        "xplat": "macOS-x64=0x390200;macOS-arm64=0x31cf48;Android=0x668ea0;Win-x64=0x144c2f0",
        "a3_mechanism": "A3 accelerated upstream neighbor 0x72ebf0 from r3 to r2 (0% v2-L6); pre-A3 0x72eab0 saw only 0x6e1a40(third,r0) before 0x72ebf0 settled in r3, post-A3 saw 2/2 third (0x6e1a40,0x72ebf0) in r3 (CLASS CONFIRMED).",
        "evidence_detail": "305B OpenH264 C++ function referencing literal .rodata diagnostics 'iLTRRefNum(%d) does not equal to currently supported...' and 'iNumRefFrame(%d) setting does not support the temporal...' via WelsLog (0x6e1a40).",
        "checks": {"callees": [0x6E1A40], "callers": [0x72EAA0, 0x72EBF0], "rodata": ["iLTRRefNum(%d)", "iNumRefFrame(%d)"], "xplat_toks": ("ParamValidation",)},
    },
    {
        "addr": 0x83AFB0,
        "proposed_cls": "na:other",
        "proposed_sub": "third-party",
        "l4_audit_status": "confirmed-cls",
        "concrete_symbol": "<alloc::vec::Vec<&clap_builder::builder::arg::Arg> as alloc::vec::spec_from_iter_nested::SpecFromIterNested<&clap_builder::builder::arg::Arg, core::iter::adapters::filter::Filter<core::slice::iter::Iter<clap_builder::builder::arg::Arg>, clap_builder::builder::command::Command::get_positionals::{closure#0}>>>::from_iter",
        "parent_or_caller": "sole direct caller 0x868e90 (HelpTemplate::write_templated_help); callee 0x858a50 (RawVec::grow_one)",
        "xplat": "macOS-x64=0x497a40;macOS-arm64=0x3fb59c(write_templated_help);Win-x64=0x603560(write_templated_help)",
        "a3_mechanism": "A3 restored true caller 0x868e90(third,r2): pre-A3 call site inside 0x868e90 was misattributed to Ghidra split 0x869af9 (unlabeled in L4-prop), leaving only 0x858a50(third,r1); post-A3 hit 2/2 third in r3 (CLASS CONFIRMED).",
        "evidence_detail": "393B clap_builder CGU SpecFromIterNested::from_iter iterating stride 0x228 (sizeof clap_builder::Arg) with inlined Command::get_positionals predicate (long==None [-0x30] && short==0x110000 [-0x10]), collecting &Arg into Vec (init cap 4, grow 0x858a50).",
        "checks": {"callees": [0x858A50], "callers": [0x868E90], "split_caller": 0x869AF9, "imm_hex": "110000", "xplat_toks": ("SpecFromIterNested", "get_positionals")},
    },
    {
        "addr": 0x83C5A0,
        "proposed_cls": "na:other",
        "proposed_sub": "third-party",
        "l4_audit_status": "confirmed-cls",
        "concrete_symbol": "<alloc::vec::Vec<&clap_builder::builder::arg::Arg> as alloc::vec::spec_from_iter_nested::SpecFromIterNested<&clap_builder::builder::arg::Arg, core::iter::adapters::filter::Filter<core::iter::adapters::filter::Filter<core::iter::adapters::filter::Filter<core::slice::iter::Iter<clap_builder::builder::arg::Arg>, clap_builder::builder::command::Command::get_non_positionals::{closure#0}>, clap_builder::output::help_template::HelpTemplate::write_all_args::{closure#0}>, clap_builder::output::help_template::HelpTemplate::write_all_args::{closure#1}>>>::from_iter",
        "parent_or_caller": "sole direct caller 0x868e90 (HelpTemplate::write_templated_help); callee 0x858a50 (RawVec::grow_one)",
        "xplat": "macOS-x64=0x4975d0;macOS-arm64=0x3fb59c(write_templated_help);Win-x64=0x603560(write_templated_help)",
        "a3_mechanism": "A3 restored true caller 0x868e90(third,r2): pre-A3 call site inside 0x868e90 was misattributed to Ghidra split 0x8693ed (unlabeled in L4-prop), leaving only 0x858a50(third,r1); post-A3 hit 2/2 third in r3 (CLASS CONFIRMED).",
        "evidence_detail": "564B clap_builder CGU SpecFromIterNested::from_iter iterating stride 0x228 (sizeof Arg) with 3 inlined clap predicates: !is_positional (-0x30/-0x10), help_heading==None (-0x1f0/-0x1e8), and hide/hide_short_help/hide_long_help flags (-0x8 bits 0x4/0x2000/0x1000/0x8).",
        "checks": {"callees": [0x858A50], "callers": [0x868E90], "split_caller": 0x8693ED, "imm_hex": "110000", "xplat_toks": ("SpecFromIterNested", "get_non_positionals")},
    },
    {
        "addr": 0x83C7E0,
        "proposed_cls": "na:other",
        "proposed_sub": "third-party",
        "l4_audit_status": "confirmed-cls",
        "concrete_symbol": "<alloc::vec::Vec<&clap_builder::builder::arg::Arg> as alloc::vec::spec_from_iter_nested::SpecFromIterNested<&clap_builder::builder::arg::Arg, core::iter::adapters::filter::Filter<core::iter::adapters::filter::Filter<core::iter::adapters::filter::Filter<core::slice::iter::Iter<clap_builder::builder::arg::Arg>, clap_builder::builder::command::Command::get_positionals::{closure#0}>, clap_builder::output::help_template::HelpTemplate::write_all_args::{closure#0}>, clap_builder::output::help_template::HelpTemplate::write_all_args::{closure#1}>>>::from_iter",
        "parent_or_caller": "sole direct caller 0x868e90 (HelpTemplate::write_templated_help); callee 0x858a50 (RawVec::grow_one)",
        "xplat": "macOS-x64=0x4973a0;macOS-arm64=0x3fb59c(write_templated_help);Win-x64=0x603560(write_templated_help)",
        "a3_mechanism": "A3 restored true caller 0x868e90(third,r2): pre-A3 call site inside 0x868e90 was misattributed to Ghidra split 0x8693ed (unlabeled in L4-prop), leaving only 0x858a50(third,r1); post-A3 hit 2/2 third in r3 (CLASS CONFIRMED).",
        "evidence_detail": "564B twin of 0x83c5a0 with inverted positional branch (is_positional: long==None && short==0x110000), same help_heading and hide/hide_short_help/hide_long_help clap_builder::Arg filters; collects &Arg into Vec via 0x858a50.",
        "checks": {"callees": [0x858A50], "callers": [0x868E90], "split_caller": 0x8693ED, "imm_hex": "110000", "xplat_toks": ("SpecFromIterNested", "write_all_args")},
    },
    {
        "addr": 0x867AC0,
        "proposed_cls": "na:other",
        "proposed_sub": "third-party",
        "l4_audit_status": "confirmed-cls",
        "concrete_symbol": "clap_builder::output::help_template::HelpTemplate::write_about",
        "parent_or_caller": "sole direct caller 0x868e90 (HelpTemplate::write_templated_help, 2 sites); callees 0x858a50, 0x874830 (replace_newline_var), GOT 0x91e260",
        "xplat": "macOS-x64=0x49e300;macOS-arm64=0x3f83a8;Android=0x7a1698;Win-x64=0x6021b0",
        "a3_mechanism": "A3 restored true caller 0x868e90(third,r2): pre-A3 2 call sites inside 0x868e90 were misattributed to Ghidra splits 0x8699e0/0x869c59, leaving 1 std (0x874830) / 1 third (0x858a50) = 50%; post-A3 hit 2/3 third (66.7%) in r3 (CLASS CONFIRMED; corrects v2 G4 std_mono).",
        "evidence_detail": "459B HelpTemplate::write_about(self, before_new_line: bool, after_new_line: bool): checks self.use_long ([rdi+0x29]), selects cmd.long_about (+0x158) vs cmd.about (+0x140), clones StyledStr (0x91e260), calls 0x874830 (str::pattern replace_newline_var), appends optional 0x0a newlines via 0x858a50.",
        "checks": {"callees": [0x858A50, 0x874830], "rcallees": [0x91E260, DEALLOC_VA], "callers": [0x868E90], "split_caller": 0x8699E0, "xplat_toks": ("HelpTemplate", "write_about")},
    },
]


class VerifyError(RuntimeError):
    """Raised whenever any binary, cross-platform, schema, or self-audit check fails."""


def require(cond: object, msg: str) -> None:
    if not cond:
        raise VerifyError(msg)


def find_reference_dir() -> Path:
    cands: list[Path] = []
    for key in ("GW2_REFERENCE_DIR", "GW2_REFERENCE"):
        v = os.environ.get(key)
        if v:
            cands.append(Path(v))
    p = REPO_ROOT
    for _ in range(8):
        cands.append(p / ".reference")
        p = p.parent
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            capture_output=True, text=True, check=False,
        ).stdout.strip()
        if out:
            cdir = Path(out) if os.path.isabs(out) else (REPO_ROOT / out)
            cands.append(cdir.resolve().parent / ".reference")
    except OSError:
        pass
    for c in cands:
        if (c / "game" / "libgraphwarrust.so").exists():
            return c
    raise VerifyError("cannot locate .reference directory")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def self_audit_source() -> None:
    """Reject any `assert` statements, circular triage reads, or scratch paths in this script."""
    src = SCRIPT_PATH.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(SCRIPT_PATH))
    banned = (
        "global_" + "triage.tsv",
        ".agent-" + "work",
    )
    for node in ast.walk(tree):
        require(not isinstance(node, ast.Assert), "assert statement forbidden (must be python -O safe)")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for bad in banned:
                require(bad not in node.value, f"forbidden circular/scratch reference {bad!r} in verifier")


def load_macho_syms(path: Path) -> list[tuple[int, str]]:
    data = path.read_bytes()
    _magic, _cpu, _sub, _ft, ncmds, _sz, _fl, _res = struct.unpack_from("<8I", data, 0)
    off = 32
    symoff = nsyms = stroff = strsize = 0
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<2I", data, off)
        if cmd == 0x2:
            symoff, nsyms, stroff, strsize = struct.unpack_from("<4I", data, off + 8)
            break
        off += cmdsize
    strtab = data[stroff:stroff + strsize]
    out: list[tuple[int, str]] = []
    for i in range(nsyms):
        n_strx, _t, _s, _d, n_val = struct.unpack_from("<IBBHQ", data, symoff + i * 16)
        if n_val and n_strx < strsize:
            end = strtab.find(b"\x00", n_strx)
            raw = strtab[n_strx:end].decode("ascii", "ignore")
            out.append((n_val, raw[1:] if raw.startswith("_") else raw))
    return out


def load_android_syms(path: Path) -> list[str]:
    out = subprocess.check_output(["nm", "-C", str(path)], text=True, errors="ignore")
    return out.splitlines()


def load_win_syms(path: Path) -> list[tuple[int, str]]:
    pe = win_names.PE(str(path))
    return [(x[1], x[0]) for x in pe.symbols() if x[1] and isinstance(x[0], str)]


def has_jtab_target(elf: Elf, insns: list, target: int) -> bool:
    ro = elf.sec(".rodata")
    if not ro:
        return False
    ro_lo, ro_hi = ro["addr"], ro["addr"] + ro["size"]
    for ins in insns:
        if ins.mnemonic == "lea" and len(ins.operands) == 2:
            op = ins.operands[1]
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                t = ins.address + ins.size + op.mem.disp
                if ro_lo <= t < ro_hi:
                    blob = elf.read(t, min(1024, ro_hi - t))
                    for k in range(len(blob) // 4):
                        off = struct.unpack_from("<i", blob, k * 4)[0]
                        if t + off == target:
                            return True
    return False


def split_ext_int(items: list, lo: int, hi: int) -> tuple[list, list]:
    ext, intr = [], []
    for x in items:
        src = x[0] if isinstance(x, tuple) else x
        if isinstance(src, int) and lo <= src < hi:
            intr.append(x)
        else:
            ext.append(x)
    return ext, intr


def build_context(ref: Path) -> dict:
    linux_so = ref / "game" / "libgraphwarrust.so"
    android_so = ref / "steam" / "android-2.0.60" / "libgraphwarrust.so"
    macos_x64 = ref / "macos" / "libgraphwarrust-x86_64.dylib"
    macos_arm = ref / "macos" / "libgraphwarrust-arm64.dylib"
    win_dll = ref / "windows" / "graphwarrust-2.0.60.dll"
    ghidra_pkl = ref / "upstream" / "analysis" / "funcstarts_ghidra_va.pkl"

    for p in (linux_so, android_so, macos_x64, macos_arm, win_dll, ghidra_pkl):
        require(p.exists(), f"missing read-only reference binary/artifact: {p}")

    require(sha256_file(linux_so) == LINUX_SO_SHA256, "Linux libgraphwarrust.so SHA-256 mismatch")
    require(sha256_file(android_so) == ANDROID_SO_SHA256, "Android libgraphwarrust.so SHA-256 mismatch")

    elf = Elf(str(linux_so))
    fdes = parse_eh_frame_with_lsda(elf)
    hdr = parse_eh_frame_hdr(elf)
    require(len(fdes) == EH_FDE_COUNT, f"expected {EH_FDE_COUNT} FDEs, got {len(fdes)}")
    require(len(hdr) == EH_FDE_COUNT, f"expected {EH_FDE_COUNT} .eh_frame_hdr entries, got {len(hdr)}")
    fde_by_lo = {lo: (lo, hi, lsda) for lo, hi, lsda in fdes}
    fde_lo_sorted = [f[0] for f in fdes]
    require(set(fde_by_lo.keys()) == set(hdr.keys()), ".eh_frame and .eh_frame_hdr start sets diverged")

    with ghidra_pkl.open("rb") as fh:
        raw_starts = pickle.load(fh)
    starts = sorted(int(x, 16) if isinstance(x, str) else int(x) for x in raw_starts)
    require(len(starts) == FROZEN_GHIDRA_COUNT, f"expected {FROZEN_GHIDRA_COUNT} Ghidra starts, got {len(starts)}")
    starts_set = set(starts)

    rels = elf.relative_relocs()
    locs = extract_panic_locations(elf, rels)
    require(rels.get(POS_CTRL_GOT_SLOT) == POS_CTRL_GOT_TGT, "positive control GOT 0x9bac98 -> 0x3c2530 failed")

    # Verify positive control panic::Location on 0x4ed670 -> src/math_function.rs
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    p_lo, p_hi, _ = fde_by_lo[POS_CTRL_LOC_FN]
    pos_loc_hit = False
    for ins in md.disasm(elf.read(p_lo, p_hi - p_lo), p_lo):
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                t = ins.address + ins.size + op.mem.disp
                if t in locs and "src/math_function.rs" in locs[t][0]:
                    pos_loc_hit = True
    require(pos_loc_hit, "positive control 0x4ed670 -> src/math_function.rs failed")
    require(POS_CTRL_LOC_FN in fde_by_lo and POS_CTRL_LOC_FN in starts_set, "negative control 0x4ed670 must be real FDE")

    # Scan ALL 5 ELF external reference channels across C1 + C3 + C4 + special C1 parents + positive controls
    c1_children = {x[0] for x in C1_SPECS}
    c1_parents = {x[1] for x in C1_SPECS}
    c4_addrs = {x["addr"] for x in C4_SPECS}
    special_parents = {0x5317D0, 0x850660, 0x598250, 0x83F5D0, 0x86F460}
    scan_targets = c1_children | c4_addrs | {C3_SPEC["addr"], POS_CTRL_GOT_TGT, POS_CTRL_DIRECT_FN} | special_parents
    rel_hits, ptr8_hits, br_hits, rip_hits, imm_hits, stats = scan_all_refs(elf, scan_targets, c1_parents)
    require(stats.get("rel_0x9bac98", 0) >= 1, "5-channel scan positive control rel_0x9bac98 failed")
    require(stats.get("nonexec8b_0x3c2530", 0) >= 1, "5-channel scan positive control nonexec8b_0x3c2530 failed")
    require(stats.get("rip_0x9bac98", 0) >= 2, "5-channel scan positive control rip_0x9bac98 failed")
    require(stats.get("br_0x5093f0", 0) >= 9, "5-channel scan positive control br_0x5093f0 failed")

    return {
        "elf": elf,
        "md": md,
        "fdes": fdes,
        "fde_by_lo": fde_by_lo,
        "fde_lo_sorted": fde_lo_sorted,
        "hdr": hdr,
        "starts": starts,
        "starts_set": starts_set,
        "rels": rels,
        "locs": locs,
        "refs": (rel_hits, ptr8_hits, br_hits, rip_hits, imm_hits),
        "m64_syms": load_macho_syms(macos_x64),
        "marm_syms": load_macho_syms(macos_arm),
        "and_syms": load_android_syms(android_so),
        "win_syms": load_win_syms(win_dll),
    }


def xplat_has_toks(ctx: dict, toks: tuple[str, ...]) -> bool:
    for syms in (ctx["m64_syms"], ctx["marm_syms"], ctx["win_syms"]):
        if any(all(t in s for t in toks) for _, s in syms):
            return True
    if any(all(t in line for t in toks) for line in ctx["and_syms"]):
        return True
    return False


def fde_of_pc(ctx: dict, pc: int) -> int:
    idx = bisect.bisect_right(ctx["fde_lo_sorted"], pc) - 1
    require(idx >= 0, f"pc {pc:#x} precedes first FDE")
    lo, hi, _ = ctx["fdes"][idx]
    require(lo <= pc < hi, f"pc {pc:#x} outside FDE {lo:#x}..{hi:#x}")
    return lo


def disasm_fde(ctx: dict, lo: int) -> tuple[int, int, str, list, dict]:
    lo_, hi, lsda = ctx["fde_by_lo"][lo]
    blob = ctx["elf"].read(lo_, hi - lo_)
    insns = list(ctx["md"].disasm(blob, lo_))
    gaps = (hi - lo_) - sum(i.size for i in insns)
    require(gaps == 0, f"FDE {lo_:#x}..{hi:#x} has {gaps}B decode gap")
    sha16 = hashlib.sha256(blob).hexdigest()[:16]
    rels = ctx["rels"]
    d_callees: set[int] = set()
    r_callees: set[int] = set()
    imuls: list[int] = []
    ro_hits: list[str] = []
    for ins in insns:
        if ins.mnemonic in ("imul", "mul") and len(ins.operands) == 3 and ins.operands[2].type == X86_OP_IMM:
            imuls.append(ins.operands[2].imm)
        for op in ins.operands:
            if op.type == X86_OP_IMM and ins.mnemonic in ("call", "jmp"):
                t = op.imm & 0xFFFFFFFFFFFFFFFF
                if not (lo_ <= t < hi):
                    d_callees.add(t)
            elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                t = ins.address + ins.size + op.mem.disp
                if t in rels and ins.mnemonic in ("call", "jmp", "mov"):
                    r_callees.add(rels[t])
                try:
                    b = ctx["elf"].read(t, 64)
                    s = b.split(b"\x00", 1)[0]
                    if len(s) >= 8 and all(32 <= c < 127 for c in s[:12]):
                        ro_hits.append(s.decode("ascii", "ignore"))
                except Exception:
                    pass
    meta = {
        "lsda": lsda,
        "d_callees": d_callees,
        "r_callees": r_callees,
        "imuls": imuls,
        "ro_hits": ro_hits,
    }
    return lo_, hi, sha16, insns, meta


def verify_special_c1_parents(ctx: dict) -> None:
    """Independently verify the 2 off-denom and 3 unknown-GT parent FDEs from their own binary code."""
    rel_hits, _p8, br_hits, _rip, _imm = ctx["refs"]

    # 1. 0x5317d0 (off-denom): calls 0x5516e0 (futures-channel/src/mpsc/mod.rs), callers 0x5324c0 & 0x532f70
    require(0x5317D0 not in ctx["starts_set"] and 0x5317D0 in ctx["fde_by_lo"], "0x5317d0 off-denom FDE check failed")
    _, _, _, _, m5317 = disasm_fde(ctx, 0x5317D0)
    require(0x5516E0 in m5317["d_callees"], "0x5317d0 missing direct call to 0x5516e0 (futures-channel)")
    require({0x6711D0, 0x67FE60, 0x67FFC0}.issubset(m5317["r_callees"]), "0x5317d0 missing Arc/mpsc GOT callees")
    c5317 = {fde_of_pc(ctx, x[0]) for x in br_hits[0x5317D0]}
    require({0x5324C0, 0x532F70}.issubset(c5317), f"0x5317d0 caller mismatch: {c5317}")
    require(xplat_has_toks(ctx, ("futures_channel", "mpsc", "Receiver")), "0x5317d0 xplat check failed")

    # 2. 0x850660 (off-denom): called 3x by 0x845760 (clap_builder/parser.rs), inner cap*8 + outer cap*0x28 dealloc
    require(0x850660 not in ctx["starts_set"] and 0x850660 in ctx["fde_by_lo"], "0x850660 off-denom FDE check failed")
    _, _, _, ins8506, m8506 = disasm_fde(ctx, 0x850660)
    require(DEALLOC_VA in m8506["r_callees"], "0x850660 missing __rust_dealloc")
    require(any(i.mnemonic == "add" and "0x28" in i.op_str for i in ins8506), "0x850660 missing 0x28 stride")
    c8506 = [fde_of_pc(ctx, x[0]) for x in br_hits[0x850660]]
    require(len(c8506) == 3 and set(c8506) == {0x845760}, f"0x850660 callers mismatch: {c8506}")

    # 3. 0x598250 (unknown-GT): GOT 0x9bc520, callees 0x697370 & 0x593ff0, dealloc 0x140B
    require(0x598250 in ctx["starts_set"] and 0x598250 in ctx["fde_by_lo"], "0x598250 FDE check failed")
    require(ctx["rels"].get(0x9BC520) == 0x598250, "0x598250 GOT 0x9bc520 mismatch")
    _, _, _, ins5982, m5982 = disasm_fde(ctx, 0x598250)
    require(0x593FF0 in m5982["d_callees"] and 0x697370 in m5982["r_callees"], "0x598250 callee mismatch")
    require(any(i.mnemonic == "mov" and "0x140" in i.op_str for i in ins5982), "0x598250 missing 0x140 ArcInner size")
    require(xplat_has_toks(ctx, ("tokio", "oneshot", "Inner")), "0x598250 xplat check failed")

    # 4. 0x83f5d0 (unknown-GT/C2): 92B Vec<Box<dyn>> calling 0x843b10 + dealloc cap<<4, caller 0x842020
    require(0x83F5D0 in ctx["starts_set"] and 0x83F5D0 in ctx["fde_by_lo"], "0x83f5d0 FDE check failed")
    _, hi83f5, _, ins83f5, m83f5 = disasm_fde(ctx, 0x83F5D0)
    require(hi83f5 - 0x83F5D0 == 92 and 0x843B10 in m83f5["d_callees"] and DEALLOC_VA in m83f5["r_callees"], "0x83f5d0 body mismatch")
    require(any(i.mnemonic == "shl" and "4" in i.op_str for i in ins83f5), "0x83f5d0 missing cap*16 shift")
    c83f5 = {fde_of_pc(ctx, x[0]) for x in br_hits[0x83F5D0]}
    require(c83f5 == {0x842020}, f"0x83f5d0 caller mismatch: {c83f5}")

    # 5. 0x86f460 (unknown-GT): 135B Vec<24B-Cow/Str>, stride 0x18 + neg/jo/jae, caller 0x86d890 (2 sites)
    require(0x86F460 in ctx["starts_set"] and 0x86F460 in ctx["fde_by_lo"], "0x86f460 FDE check failed")
    _, hi86f4, _, ins86f4, m86f4 = disasm_fde(ctx, 0x86F460)
    require(hi86f4 - 0x86F460 == 135 and DEALLOC_VA in m86f4["r_callees"], "0x86f460 body mismatch")
    require(any(i.mnemonic == "add" and "0x18" in i.op_str for i in ins86f4), "0x86f460 missing 0x18 stride")
    c86f4 = [fde_of_pc(ctx, x[0]) for x in br_hits[0x86F460]]
    require(len(c86f4) == 2 and set(c86f4) == {0x86D890}, f"0x86f460 callers mismatch: {c86f4}")


def generate_rows(ctx: dict) -> list[dict[str, str]]:
    verify_special_c1_parents(ctx)
    rel_hits, ptr8_hits, br_hits, rip_hits, imm_hits = ctx["refs"]
    rows: list[dict[str, str]] = []
    parent_cache: dict[int, tuple] = {}

    # --- C1 (27 non-FDE-start splits) ---
    for child, parent_lo, exp_kind, exp_in_13263, pnote in C1_SPECS:
        require(child in ctx["starts_set"], f"C1 {child:#x} not in frozen 13,263 Ghidra starts")
        require(child not in ctx["fde_by_lo"], f"C1 {child:#x} is an .eh_frame FDE start")
        require(parent_lo in ctx["fde_by_lo"] and parent_lo in ctx["hdr"], f"C1 parent {parent_lo:#x} missing from .eh_frame/.eh_frame_hdr")
        in_13263 = parent_lo in ctx["starts_set"]
        require(in_13263 == exp_in_13263, f"C1 parent {parent_lo:#x} in_13263={in_13263} != {exp_in_13263}")

        if parent_lo not in parent_cache:
            lo, hi, sha16, insns, meta = disasm_fde(ctx, parent_lo)
            lpads = set(lp for _, _, lp, _ in parse_lsda(ctx["elf"], meta["lsda"], lo) if lp is not None) if meta["lsda"] else set()
            imap = {i.address: i for i in insns}
            parent_cache[parent_lo] = (lo, hi, sha16, insns, meta, lpads, imap)
        lo, hi, sha16, insns, meta, lpads, imap = parent_cache[parent_lo]
        require(lo < child < hi, f"C1 {child:#x} outside parent FDE {lo:#x}..{hi:#x}")

        if child in imap:
            actual_kind = "insn_boundary"
            ins = imap[child]
            enc_desc = f"boundary@{ins.address:#x}({ins.bytes.hex()}:{ins.mnemonic} {ins.op_str})"
            require(not has_jtab_target(ctx["elf"], insns, child), f"C1 boundary {child:#x} matched jump table")
        else:
            actual_kind = "mid_insn"
            cont = next((i for i in insns if i.address < child < i.address + i.size), None)
            require(cont is not None, f"C1 {child:#x} not enclosed by any instruction in {lo:#x}..{hi:#x}")
            enc_desc = f"mid-insn+{child - cont.address}B/{cont.size}B@{cont.address:#x}({cont.bytes.hex()}:{cont.mnemonic} {cont.op_str})"
        require(actual_kind == exp_kind, f"C1 {child:#x} kind={actual_kind} != {exp_kind}")

        lpad_match = child in lpads
        require(not lpad_match, f"C1 {child:#x} unexpectedly matched LSDA landing pad")

        e_rel, _ = split_ext_int(rel_hits[child], lo, hi)
        e_p8, _ = split_ext_int(ptr8_hits[child], lo, hi)
        e_br, i_br = split_ext_int(br_hits[child], lo, hi)
        e_rip, _ = split_ext_int(rip_hits[child], lo, hi)
        e_imm, _ = split_ext_int(imm_hits[child], lo, hi)
        ext_tot = len(e_rel) + len(e_p8) + len(e_br) + len(e_rip) + len(e_imm)
        require(ext_tot == 0, f"C1 {child:#x} has {ext_tot} unexpected external refs")

        xplat_s = C1_SPECIAL_PARENT_XPLAT[parent_lo][0] if parent_lo in C1_SPECIAL_PARENT_XPLAT else "n/a"
        rows.append({
            "addr": f"{child:#x}",
            "subtask": "C1",
            "fde_start": f"{lo:#x}",
            "fde_end": f"{hi:#x}",
            "fde_size": str(hi - lo),
            "fde_sha256_16": sha16,
            "is_independent_entry": "false",
            "split_kind": actual_kind,
            "parent_in_ghidra_13263": "true" if in_13263 else "false",
            "ext_ref_count": "0",
            "lsda_lpad_match": "false",
            "verdict": "resolved",
            "proposed_cls": "na:other",
            "proposed_sub": "dup:ghidra-split",
            "l4_audit_status": "n/a",
            "evidence_grade": "观测",
            "concrete_symbol": f"mid-FDE({lo:#x}..{hi:#x}, {actual_kind})",
            "parent_or_caller": pnote,
            "cross_platform_witnesses": xplat_s,
            "a3_mechanism": f"Ghidra interior split +{child - lo:#x} inside parent FDE {lo:#x}..{hi:#x}; A3 FDE-unit decoding isolated child from parent edges",
            "evidence_detail": f"FDE={lo:#x}..{hi:#x}({hi - lo}B,eh_hdr=ok,insns={len(insns)},gaps=0); {enc_desc}; lsda_lpads={len(lpads)}(match=false); jtab=false; ext_refs=0(rel=0,8b=0,br=0,rip=0,imm=0); int_br={len(i_br)}",
        })

    # --- C3 (0x45e5d0) ---
    c3a = C3_SPEC["addr"]
    require(c3a in ctx["starts_set"] and c3a in ctx["fde_by_lo"] and c3a in ctx["hdr"], "C3 0x45e5d0 FDE check failed")
    lo, hi, sha16, insns, meta = disasm_fde(ctx, c3a)
    require(hi - lo == 763 and sha16 == "2127cbb949ce6bbe", f"C3 size/sha mismatch: {hi - lo}/{sha16}")
    require(insns[6].mnemonic == "cmp" and "3" in insns[6].op_str, "C3 missing cmp dword [rdi], 3 discriminant check")
    require(0x45F0A0 in meta["d_callees"], "C3 missing tail jmp 0x45f0a0 (reqwest::error::Error drop)")
    require(meta["imuls"].count(0x68) == 2, f"C3 expected 2x imul 0x68, got {meta['imuls']}")
    require({0x3CC700, 0x4843B0, 0x45E8D0, 0x45EAB0, 0x45F490, 0x45F610, 0x45F4F0}.issubset(meta["d_callees"]), "C3 missing expected direct callees")
    require(0x597B90 in meta["r_callees"] and DEALLOC_VA in meta["r_callees"], "C3 missing GOT callees")

    # Verify sole caller 0x4581d0 (2 sites) containing https://graphwar.com/graphwar_II_ip.txt
    c3_callers = [fde_of_pc(ctx, x[0]) for x in br_hits[c3a]]
    require(len(c3_callers) == 2 and set(c3_callers) == {0x4581D0}, f"C3 callers mismatch: {c3_callers}")
    _, _, _, _, m_broker = disasm_fde(ctx, 0x4581D0)
    require(any("https://graphwar.com/graphwar_II_ip.txt" in s for s in m_broker["ro_hits"]), "0x4581d0 missing broker URL string")

    # Verify exact Task A3 mechanism directly from funcstarts_ghidra_va.pkl + .eh_frame
    s_idx = ctx["starts"].index(c3a)
    nxt_start = ctx["starts"][s_idx + 1]
    require(nxt_start == 0x45EB10, f"C3 next Ghidra start expected 0x45eb10, got {nxt_start:#x}")
    swallowed = [f[0] for f in ctx["fdes"] if c3a < f[0] < nxt_start]
    require(swallowed == [0x45E8D0, 0x45E9A0, 0x45EA50, 0x45EAB0], f"C3 swallowed FDEs mismatch: {[hex(x) for x in swallowed]}")
    legacy_self = [
        t for t in (0x45E8D0, 0x45EAB0)
        if ctx["starts"][bisect.bisect_right(ctx["starts"], t) - 1] == c3a
    ]
    require(len(legacy_self) == 2, "C3 legacy bisect_right self_calls=2 check failed")
    require(c3a not in meta["d_callees"], "C3 must have 0 true self-calls")

    # Verify 5-platform symbols for C3
    require(any(va == 0x262B0 and "blocking" in s and "Response" in s for va, s in ctx["m64_syms"]), "C3 macOS-x64 0x262b0 mismatch")
    require(any(va == 0x140704 and "blocking" in s and "Response" in s for va, s in ctx["marm_syms"]), "C3 macOS-arm64 0x140704 mismatch")
    require(any("reqwest::blocking::response::Response" in l and "drop_in_place" in l for l in ctx["and_syms"]), "C3 Android sym mismatch")
    require(any(va == 0x1868A0 and "blocking" in s and "Response" in s for va, s in ctx["win_syms"]), "C3 Win-x64 0x1868a0 mismatch")

    c3_ext = len(rel_hits[c3a]) + len(ptr8_hits[c3a]) + len(br_hits[c3a]) + len(rip_hits[c3a]) + len(imm_hits[c3a])
    rows.append({
        "addr": f"{c3a:#x}",
        "subtask": "C3",
        "fde_start": f"{lo:#x}",
        "fde_end": f"{hi:#x}",
        "fde_size": str(hi - lo),
        "fde_sha256_16": sha16,
        "is_independent_entry": "true",
        "split_kind": "n/a",
        "parent_in_ghidra_13263": "true",
        "ext_ref_count": str(c3_ext),
        "lsda_lpad_match": "n/a",
        "verdict": "resolved",
        "proposed_cls": C3_SPEC["proposed_cls"],
        "proposed_sub": C3_SPEC["proposed_sub"],
        "l4_audit_status": "n/a",
        "evidence_grade": "观测",
        "concrete_symbol": C3_SPEC["concrete_symbol"],
        "parent_or_caller": C3_SPEC["parent_or_caller"],
        "cross_platform_witnesses": C3_SPEC["xplat"],
        "a3_mechanism": C3_SPEC["a3_mechanism"],
        "evidence_detail": C3_SPEC["evidence_detail"],
    })

    # --- C4 (13 addresses in G - U) ---
    for spec in C4_SPECS:
        a = spec["addr"]
        chk = spec["checks"]
        require(a in ctx["starts_set"] and a in ctx["fde_by_lo"] and a in ctx["hdr"], f"C4 {a:#x} FDE check failed")
        lo, hi, sha16, insns, meta = disasm_fde(ctx, a)

        if "vtable_slot" in chk:
            vt = chk["vtable_slot"]
            require(ctx["rels"].get(vt) == a, f"C4 {a:#x} vtable slot {vt:#x} mismatch")
            require(ctx["elf"].u64(vt + 8) == chk["vtable_size"], f"C4 {a:#x} vtable size mismatch")
        if "got_slot" in chk:
            require(ctx["rels"].get(chk["got_slot"]) == a, f"C4 {a:#x} GOT slot {chk['got_slot']:#x} mismatch")
        for ce in chk.get("callees", ()):
            require(ce in meta["d_callees"], f"C4 {a:#x} missing direct callee {ce:#x}")
        for rce in chk.get("rcallees", ()):
            require(rce in meta["r_callees"], f"C4 {a:#x} missing GOT callee {rce:#x}")
        if "callers" in chk:
            live_callers = {fde_of_pc(ctx, x[0]) for x in br_hits[a]}
            for cr in chk["callers"]:
                require(cr in live_callers, f"C4 {a:#x} missing direct caller {cr:#x} (found {[hex(x) for x in live_callers]})")
        if "clamped_offdenom" in chk:
            for off_fde, clamped_owner in chk["clamped_offdenom"]:
                require(off_fde in ctx["fde_by_lo"] and off_fde not in ctx["starts_set"], f"C4 {a:#x} expected off-denom FDE {off_fde:#x}")
                got_owner = ctx["starts"][bisect.bisect_right(ctx["starts"], off_fde) - 1]
                require(got_owner == clamped_owner, f"C4 {a:#x} legacy clamp of {off_fde:#x}: got {got_owner:#x}, expected {clamped_owner:#x}")
        if "trunc_split" in chk:
            sp = chk["trunc_split"]
            s_i = ctx["starts"].index(a)
            require(ctx["starts"][s_i + 1] == sp and lo < sp < hi, f"C4 {a:#x} expected next Ghidra start split {sp:#x}")
        if "split_caller" in chk:
            sp = chk["split_caller"]
            require(sp in ctx["starts_set"] and sp not in ctx["fde_by_lo"], f"C4 {a:#x} expected Ghidra split caller {sp:#x}")
            p_lo, p_hi, _ = ctx["fde_by_lo"][0x868E90]
            require(p_lo < sp < p_hi, f"C4 {a:#x} split caller {sp:#x} not inside 0x868e90")
            # Verify at least one call site to `a` inside 0x868e90 fell after `sp`
            sites_in_parent = [x[0] for x in br_hits[a] if p_lo <= x[0] < p_hi]
            require(any(ctx["starts"][bisect.bisect_right(ctx["starts"], pc) - 1] == sp for pc in sites_in_parent),
                    f"C4 {a:#x} no call site in 0x868e90 clamped to {sp:#x}")
        if "imul" in chk:
            require(chk["imul"] in meta["imuls"], f"C4 {a:#x} missing imul {chk['imul']:#x}")
        if "imm_hex" in chk:
            hx = chk["imm_hex"].lower()
            require(any(hx in i.op_str.lower() for i in insns), f"C4 {a:#x} missing immediate 0x{hx}")
        for needle in chk.get("rodata", ()):
            require(any(needle in s for s in meta["ro_hits"]), f"C4 {a:#x} missing .rodata string {needle!r}")
        if "xplat_toks" in chk:
            require(xplat_has_toks(ctx, chk["xplat_toks"]), f"C4 {a:#x} cross-platform tokens {chk['xplat_toks']} not found")

        e_rel, _ = split_ext_int(rel_hits[a], lo, hi)
        e_p8, _ = split_ext_int(ptr8_hits[a], lo, hi)
        e_br, _ = split_ext_int(br_hits[a], lo, hi)
        e_rip, _ = split_ext_int(rip_hits[a], lo, hi)
        e_imm, _ = split_ext_int(imm_hits[a], lo, hi)
        ext_tot = len(e_rel) + len(e_p8) + len(e_br) + len(e_rip) + len(e_imm)
        require(ext_tot > 0, f"C4 {a:#x} expected >0 external refs")

        rows.append({
            "addr": f"{a:#x}",
            "subtask": "C4",
            "fde_start": f"{lo:#x}",
            "fde_end": f"{hi:#x}",
            "fde_size": str(hi - lo),
            "fde_sha256_16": sha16,
            "is_independent_entry": "true",
            "split_kind": "n/a",
            "parent_in_ghidra_13263": "true",
            "ext_ref_count": str(ext_tot),
            "lsda_lpad_match": "n/a",
            "verdict": "resolved",
            "proposed_cls": spec["proposed_cls"],
            "proposed_sub": spec["proposed_sub"],
            "l4_audit_status": spec["l4_audit_status"],
            "evidence_grade": "观测",
            "concrete_symbol": spec["concrete_symbol"],
            "parent_or_caller": spec["parent_or_caller"],
            "cross_platform_witnesses": spec["xplat"],
            "a3_mechanism": spec["a3_mechanism"],
            "evidence_detail": spec["evidence_detail"],
        })

    require(len(rows) == 41, f"expected 41 rows, got {len(rows)}")
    return rows


def format_tsv(rows: list[dict[str, str]]) -> str:
    lines = ["\t".join(HEADER)]
    for r in rows:
        vals = [r[k] for k in HEADER]
        for v in vals:
            require("\t" not in v and "\n" not in v and "\r" not in v, f"illegal control char in {r['addr']}")
        lines.append("\t".join(vals))
    return "\n".join(lines) + "\n"


def validate_rows_against_expected(actual: list[dict[str, str]], expected: list[dict[str, str]]) -> None:
    require(len(actual) == 41, f"expected 41 TSV rows, got {len(actual)}")
    exp_by_key = {(r["subtask"], r["addr"]): r for r in expected}
    act_by_key: dict[tuple[str, str], dict[str, str]] = {}
    for r in actual:
        require(list(r.keys()) == HEADER, "TSV header mismatch")
        require(r["subtask"] in VALID_SUBTASKS, f"invalid subtask {r['subtask']!r}")
        require(r["evidence_grade"] in VALID_GRADES, f"invalid evidence_grade {r['evidence_grade']!r}")
        require(r["proposed_cls"] in VALID_CLASSES, f"invalid proposed_cls {r['proposed_cls']!r}")
        require(r["l4_audit_status"] in VALID_L4_AUDIT, f"invalid l4_audit_status {r['l4_audit_status']!r}")
        key = (r["subtask"], r["addr"])
        require(key not in act_by_key, f"duplicate row {key}")
        require(key in exp_by_key, f"out-of-scope target {key}")
        act_by_key[key] = r

    require(set(act_by_key.keys()) == set(exp_by_key.keys()), "frozen 41-target set mismatch")
    c1_n = sum(1 for r in actual if r["subtask"] == "C1")
    c3_n = sum(1 for r in actual if r["subtask"] == "C3")
    c4_n = sum(1 for r in actual if r["subtask"] == "C4")
    require((c1_n, c3_n, c4_n) == (27, 1, 13), f"subtask counts mismatch: {(c1_n, c3_n, c4_n)}")

    # Exact field-by-field parity against live binary recomputation
    for key, exp_r in exp_by_key.items():
        act_r = act_by_key[key]
        for col in HEADER:
            require(act_r[col] == exp_r[col], f"{key} column {col!r} mismatch: {act_r[col]!r} != {exp_r[col]!r}")

    # Enforce explicit C4 misclassified count (4) vs confirmed count (9)
    mis_addrs = sorted(r["addr"] for r in actual if r["subtask"] == "C4" and r["l4_audit_status"] == "misclassified-cls")
    require(mis_addrs == ["0x3ba1a0", "0x3cc9d0", "0x4da380", "0x530ae0"], f"C4 misclassified set mismatch: {mis_addrs}")


def run_negative_tests(expected: list[dict[str, str]]) -> int:
    """Execute 10 adversarial mutations and require every single one to be rejected."""
    def clone() -> list[dict[str, str]]:
        return [dict(r) for r in expected]

    cases: list[tuple[str, callable]] = []

    def t1_swap_c4_symbols(rows):
        i = next(idx for idx, r in enumerate(rows) if r["addr"] == "0x3ba1a0")
        j = next(idx for idx, r in enumerate(rows) if r["addr"] == "0x45fbb0")
        rows[i]["concrete_symbol"], rows[j]["concrete_symbol"] = rows[j]["concrete_symbol"], rows[i]["concrete_symbol"]
    cases.append(("swap_c4_symbols", t1_swap_c4_symbols))

    def t2_swap_c3_symbol_with_c4(rows):
        i = next(idx for idx, r in enumerate(rows) if r["subtask"] == "C3")
        j = next(idx for idx, r in enumerate(rows) if r["addr"] == "0x530ae0")
        rows[i]["concrete_symbol"] = rows[j]["concrete_symbol"]
    cases.append(("swap_c3_with_c4_symbol", t2_swap_c3_symbol_with_c4))

    def t3_forged_evidence_grade(rows):
        rows[0]["evidence_grade"] = "推断"
    cases.append(("downgrade_evidence_grade", t3_forged_evidence_grade))

    def t4_invalid_evidence_grade(rows):
        rows[0]["evidence_grade"] = "confirmed"
    cases.append(("invalid_evidence_grade", t4_invalid_evidence_grade))

    def t5_out_of_scope_substitution(rows):
        rows[0]["addr"] = hex(POS_CTRL_LOC_FN)
    cases.append(("out_of_scope_addr_sub", t5_out_of_scope_substitution))

    def t6_c1_flip_independent(rows):
        rows[0]["is_independent_entry"] = "true"
    cases.append(("c1_flip_independent", t6_c1_flip_independent))

    def t7_c3_revert_sortmono(rows):
        i = next(idx for idx, r in enumerate(rows) if r["subtask"] == "C3")
        rows[i]["proposed_cls"] = "na:std-mono"
        rows[i]["proposed_sub"] = "struct:sortmono"
    cases.append(("c3_revert_sortmono", t7_c3_revert_sortmono))

    def t8_c4_hide_misclassification(rows):
        i = next(idx for idx, r in enumerate(rows) if r["addr"] == "0x3ba1a0")
        rows[i]["proposed_cls"] = "na:gdext-glue"
        rows[i]["l4_audit_status"] = "confirmed-cls"
    cases.append(("c4_hide_misclassification", t8_c4_hide_misclassification))

    def t9_tamper_sha16(rows):
        rows[-1]["fde_sha256_16"] = "0000000000000000"
    cases.append(("tamper_fde_sha16", t9_tamper_sha16))

    def t10_drop_row(rows):
        rows.pop()
    cases.append(("drop_row", t10_drop_row))

    for name, mutator in cases:
        mut = clone()
        mutator(mut)
        rejected = False
        try:
            validate_rows_against_expected(mut, expected)
        except VerifyError:
            rejected = True
        require(rejected, f"negative test {name!r} failed to reject mutated ledger")
    return len(cases)


def read_tsv(path: Path) -> list[dict[str, str]]:
    require(path.exists(), f"missing TSV ledger: {path}")
    raw = path.read_bytes()
    require(b"\r" not in raw, f"CRLF detected in {path}")
    with path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def main() -> int:
    ap = argparse.ArgumentParser(description="Campaign v3 Task C1+C3+C4 independent binary verifier")
    ap.add_argument("--write", action="store_true", help="write re/fixtures/v3_task_c134_splits_sort_gu.tsv")
    ap.add_argument("--check", action="store_true", help="verify TSV + run negative tests (default)")
    args = ap.parse_args()
    if not args.write and not args.check:
        args.check = True

    self_audit_source()
    ref = find_reference_dir()
    ctx = build_context(ref)
    expected = generate_rows(ctx)

    if args.write:
        TSV_PATH.parent.mkdir(parents=True, exist_ok=True)
        TSV_PATH.write_text(format_tsv(expected), encoding="utf-8", newline="\n")
        print(f"WROTE {TSV_PATH} (41 rows: 27 C1 + 1 C3 + 13 C4)")

    if args.check:
        actual = read_tsv(TSV_PATH)
        validate_rows_against_expected(actual, expected)
        n_neg = run_negative_tests(expected)
        print(
            f"PASS v3_task_c134_splits_sort_gu: 41/41 rows verified (27 C1 dup:ghidra-split "
            f"[21 mid_insn + 6 insn_boundary; 2 off-denom + 3 unknown-GT parents audited], "
            f"1 C3 0x45e5d0 reqwest::blocking::Response drop-glue, "
            f"13 C4 G-U [4 misclassified-cls + 9 confirmed-cls]); "
            f"5-platform + 5-channel + positive controls + {n_neg}/{n_neg} negative tests PASS."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
