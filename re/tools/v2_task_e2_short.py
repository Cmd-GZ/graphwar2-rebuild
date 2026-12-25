#!/usr/bin/env python3
"""Standalone binary verifier for Campaign v2 Task E2 (273 ultra-short 9..16 B FDEs).

Zero circular reads of global_triage.tsv, zero .agent-work dependencies,
and zero assert statements for verification checks (survives python -O).

Usage:
  .reference/venv/bin/python re/tools/v2_task_e2_short.py --check
  .reference/venv/bin/python -O re/tools/v2_task_e2_short.py --check
"""

from __future__ import annotations

import argparse
import collections
import copy
import csv
import hashlib
import re
import struct
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

import capstone

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
TSV_PATH = REPO_ROOT / "re" / "fixtures" / "v2_task_e2_short.tsv"

sys.path.insert(0, str(SCRIPT_DIR))
from loc_xrefs import Elf, parse_eh_frame  # noqa: E402

EXPECTED_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
POS_GOT_SLOT = 0x9BAC98
POS_GOT_TARGET = 0x3C2530

EXPECTED_COLS = [
    "addr",
    "fde_size",
    "raw_byte_group",
    "insn_shape",
    "verdict",
    "proposed_cls",
    "proposed_sub",
    "concrete_symbol",
    "inner_certainty",
    "evidence_grade",
    "evidence_detail",
]
VALID_CLS = {"na:std-mono", "na:gdext-glue", "na:other", "unknown"}
VALID_GRADES = {"逐位", "观测", "推断", "未知"}
VALID_VERDICTS = {"resolved", "unknown"}

# Exact frozen 273-address E2 target set (9..16 B FDEs in T = R - J - L).
FROZEN_E2_ADDRS: Tuple[int, ...] = (
    0x3b6700, 0x3b6710, 0x3b6720, 0x3b6730, 0x3b6740, 0x3b6750, 0x3b6760, 0x3b6770,
    0x3b6780, 0x3b6790, 0x3b67a0, 0x3b67b0, 0x3e6130, 0x40e630, 0x40e640, 0x40e650,
    0x40e660, 0x40e670, 0x40e680, 0x40e690, 0x40e6a0, 0x40e6b0, 0x40e6c0, 0x40e6d0,
    0x418b00, 0x434c20, 0x435f40, 0x436010, 0x436020, 0x43ad20, 0x45da40, 0x45da50,
    0x480190, 0x4d85d0, 0x4da680, 0x4dc2d0, 0x4dc6d0, 0x4dc6e0, 0x508f70, 0x520010,
    0x527e60, 0x527e70, 0x528d10, 0x528d20, 0x528d30, 0x528d40, 0x52dc70, 0x5302a0,
    0x537da0, 0x53b0c0, 0x591280, 0x592e90, 0x5991b0, 0x59b0a0, 0x59b0b0, 0x6463b0,
    0x670110, 0x6711c0, 0x671b00, 0x672560, 0x672a50, 0x67fbe0, 0x6a87a0, 0x6b3070,
    0x6b9030, 0x6b9d50, 0x6ba140, 0x6ba6a0, 0x6badd0, 0x6d5ac0, 0x6dd5a0, 0x6dd5d0,
    0x6df6a0, 0x6f3e30, 0x6f3e40, 0x6f3e50, 0x6f3e60, 0x6f3f40, 0x6f3f50, 0x6f3f60,
    0x6f4150, 0x6f4160, 0x6f4170, 0x6f42e0, 0x6f42f0, 0x6f4310, 0x704f00, 0x708bd0,
    0x709970, 0x70c3b0, 0x70c460, 0x70c4c0, 0x7212e0, 0x721540, 0x721560, 0x7216f0,
    0x72aa50, 0x72eaa0, 0x731770, 0x731e20, 0x734c00, 0x734ce0, 0x735340, 0x735350,
    0x735650, 0x735720, 0x735730, 0x735750, 0x735790, 0x73f6e0, 0x73f6f0, 0x813f10,
    0x815ac0, 0x84f340, 0x855450, 0x855460, 0x8613b0, 0x8613c0, 0x861410, 0x861420,
    0x861430, 0x861440, 0x861450, 0x861460, 0x861470, 0x861480, 0x8624c0, 0x8760f0,
    0x87b030, 0x881ee0, 0x881ef0, 0x881f00, 0x881f10, 0x881f20, 0x882780, 0x882790,
    0x8827a0, 0x8827b0, 0x8827c0, 0x8827d0, 0x8827e0, 0x8827f0, 0x882800, 0x884b80,
    0x8862d0, 0x887f90, 0x88f7e0, 0x8c05c0, 0x8c13e0, 0x8c1500, 0x8c1530, 0x8c1740,
    0x8c1790, 0x8c1970, 0x8d4810, 0x8d4820, 0x8d5a30, 0x930960, 0x9309b0, 0x930a00,
    0x931330, 0x935680, 0x9356a0, 0x9356b0, 0x935790, 0x935be0, 0x935bf0, 0x935c80,
    0x937640, 0x93b970, 0x93be20, 0x93bed0, 0x93bf80, 0x93c080, 0x93c140, 0x93c5a0,
    0x93c760, 0x93c930, 0x93caf0, 0x93cc00, 0x93ce20, 0x93dcc0, 0x93dfb0, 0x93e050,
    0x93e230, 0x93e590, 0x93e980, 0x93f2f0, 0x93f640, 0x93f840, 0x93f910, 0x93fa00,
    0x93fb00, 0x93fd10, 0x93fdc0, 0x940230, 0x940320, 0x940600, 0x9406f0, 0x940be0,
    0x940dc0, 0x940fe0, 0x941200, 0x941330, 0x941510, 0x9417d0, 0x9418e0, 0x9419f0,
    0x941d40, 0x942040, 0x9421a0, 0x9421b0, 0x9421c0, 0x942750, 0x942760, 0x942c40,
    0x942cd0, 0x942d90, 0x942e50, 0x942e60, 0x943110, 0x9432d0, 0x943500, 0x943510,
    0x943660, 0x9438c0, 0x9439c0, 0x9439d0, 0x943ac0, 0x943ad0, 0x943bc0, 0x943bd0,
    0x943ed0, 0x944120, 0x9441d0, 0x9442c0, 0x9442d0, 0x944360, 0x944370, 0x944380,
    0x9443e0, 0x9444d0, 0x9445a0, 0x944a30, 0x9467f0, 0x946930, 0x946a90, 0x946e70,
    0x946fd0, 0x9471a0, 0x947320, 0x947490, 0x947540, 0x9476f0, 0x9478f0, 0x947a00,
    0x948400, 0x948660, 0x9488c0, 0x948a00, 0x948e30, 0x9492f0, 0x949300, 0x949310,
    0x949320, 0x949410, 0x94a380, 0x94b530, 0x94b6c0, 0x94b740, 0x94bb60, 0x94be40,
    0x94be50,
)
FROZEN_E2_SET: Set[int] = set(FROZEN_E2_ADDRS)

# Binary-anchored expectations for the 135 non-C++-vtable E2 rows (127 resolved + 8 unknown).
# Every resolved row is ALSO independently checked against live binary bytes/targets/strings.
NON_CPP_SPECS: Dict[int, Tuple[str, str, str, str, str, str]] = {
    0x3b6700: ('na:std-mono', 'spec-any-type-id', '<graphwarrust::graphwar_function_input::GraphwarFunctionInput as core::any::Any>::type_id', 'high', '观测', '128-bit TypeId@0x19e4b0; dyn Any vtable 0x951208+0x18 (sz=128,al=8) ref by 0x4299f0 (GraphwarFunctionInput GdCell borrow)'),
    0x3b6710: ('na:std-mono', 'spec-any-type-id', '<graphwarrust::axis_drawer::AxisDrawer as core::any::Any>::type_id', 'high', '观测', '128-bit TypeId@0x19cf10; dyn Any vtable 0x951268+0x18 (sz=32,al=8) ref by 0x42ec90 (AxisDrawer GdCell borrow)'),
    0x3b6720: ('na:std-mono', 'spec-any-type-id', '<graphwarrust::graphwar_root_node::GraphwarRootNode as core::any::Any>::type_id', 'high', '观测', '128-bit TypeId@0x19e350; dyn Any vtable 0x951128+0x18 (sz=5896,al=8) ref by 0x425370 (GraphwarRootNode GdCell borrow)'),
    0x3b6730: ('na:std-mono', 'spec-any-type-id', '<graphwarrust::graphwar_button::GraphwarButton as core::any::Any>::type_id', 'high', '观测', '128-bit TypeId@0x19dfd0; dyn Any vtable 0x951148+0x18 (sz=152,al=8) ref by 0x427410 (GraphwarButton GdCell borrow)'),
    0x3b6740: ('na:std-mono', 'spec-any-type-id', '<graphwarrust::graphwar_plane::GraphwarPlane as core::any::Any>::type_id', 'high', '观测', '128-bit TypeId@0x19c8d0; dyn Any vtable 0x9511c8+0x18 (sz=272,al=8) ref by 0x429650 (GraphwarPlane GdCell borrow)'),
    0x3b6750: ('na:std-mono', 'spec-any-type-id', '<graphwarrust::entity_drawer::EntityDrawer as core::any::Any>::type_id', 'high', '观测', '128-bit TypeId@0x19eca0; dyn Any vtable 0x951188+0x18 (sz=272,al=8) ref by 0x4218e0 (EntityDrawer GdCell borrow)'),
    0x3b6760: ('na:std-mono', 'spec-any-type-id', '<graphwarrust::player_showcase::PlayerShowcase as core::any::Any>::type_id', 'high', '观测', '128-bit TypeId@0x19ee10; dyn Any vtable 0x951228+0x18 (sz=32,al=8) ref by 0x42e180 (PlayerShowcase GdCell borrow)'),
    0x3b6770: ('na:std-mono', 'spec-any-type-id', '<graphwarrust::graphwar_lan_vbox::GraphwarLanVBox as core::any::Any>::type_id', 'high', '观测', '128-bit TypeId@0x19d8a0; dyn Any vtable 0x9511e8+0x18 (sz=112,al=8) ref by 0x430860 (GraphwarLanVBox GdCell borrow)'),
    0x3b6780: ('na:std-mono', 'spec-any-type-id', '<graphwarrust::graphwar_ad_switch::GraphwarAdSwitch as core::any::Any>::type_id', 'high', '观测', '128-bit TypeId@0x19e4c0; dyn Any vtable 0x951288+0x18 (sz=32,al=8) ref by 0x423110 (GraphwarAdSwitch GdCell borrow)'),
    0x3b6790: ('na:std-mono', 'spec-any-type-id', '<graphwarrust::graphwar_setup_control::GraphwarSetupControl as core::any::Any>::type_id', 'high', '观测', '128-bit TypeId@0x19ee20; dyn Any vtable 0x951248+0x18 (sz=512,al=8) ref by 0x42b440 (GraphwarSetupControl); stride-16 raw-byte collision with 0x3b67a0'),
    0x3b67a0: ('na:std-mono', 'spec-any-type-id', '<graphwarrust::graphwar_long_press_animation::GraphwarLongPressAnimation as core::any::Any>::type_id', 'high', '观测', '128-bit TypeId@0x19ee30; dyn Any vtable 0x9511a8+0x18 (sz=40,al=8) ref by 0x424040 (GraphwarLongPressAnimation); stride-16 raw-byte collision with 0x3b6790'),
    0x3b67b0: ('na:std-mono', 'spec-any-type-id', '<graphwarrust::effect_drawer::EffectDrawer as core::any::Any>::type_id', 'high', '观测', '128-bit TypeId@0x19de40; dyn Any vtable 0x951168+0x18 (sz=112,al=8) ref by 0x42a1d0 (EffectDrawer GdCell borrow)'),
    0x3e6130: ('na:std-mono', 'spec-fmt', '<&core::net::IpAddr as core::fmt::Display>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bb0d0]->0x92df40 (library/core/src/net/display_buffer); rip_lea by 0x3e73a0'),
    0x40e630: ('na:gdext-glue', 'classdb:register', 'godot_core::registry::callbacks::register_user_methods_constants::<EntityDrawer>', 'high', '观测', 'call *[0x9bb5f0]->0x4b1f60 (src/entity_drawer.rs __register_methods); jmp *[0x9bb5f8]->0x4b20e0 (__register_constants); rip_lea by 0x4bbee0; macOS x86_64 sym verified'),
    0x40e640: ('na:gdext-glue', 'classdb:register', 'godot_core::registry::callbacks::register_user_methods_constants::<EffectDrawer>', 'high', '观测', 'call *[0x9bb600]->0x4e02b0 (src/effect_drawer.rs __register_methods); jmp *[0x9bb608]->0x4e0430 (__register_constants); rip_lea by 0x4e7a20; macOS x86_64 sym verified'),
    0x40e650: ('na:gdext-glue', 'classdb:register', 'godot_core::registry::callbacks::register_user_methods_constants::<GraphwarRootNode>', 'high', '观测', 'call *[0x9ba9b8]->0x3aa6a0 (src/graphwar_root_node.rs __register_methods); jmp *[0x9ba9e0]->0x3aa820 (__register_constants); rip_lea by 0x3b5910; macOS x86_64 sym verified'),
    0x40e660: ('na:gdext-glue', 'classdb:register', 'godot_core::registry::callbacks::register_user_methods_constants::<GraphwarLongPressAnimation>', 'high', '观测', 'call *[0x9bb610]->0x4d7bc0 (src/graphwar_long_press_animation.rs __register_methods); jmp *[0x9bb618]->0x4d7d40 (__register_constants); rip_lea by 0x4bd650; macOS x86_64 sym verified'),
    0x40e670: ('na:gdext-glue', 'classdb:register', 'godot_core::registry::callbacks::register_user_methods_constants::<GraphwarFunctionInput>', 'high', '观测', 'call *[0x9bb620]->0x4e6dc0 (src/graphwar_function_input.rs __register_methods); jmp *[0x9bb628]->0x4e6f40 (__register_constants); rip_lea by 0x4e9ee0; macOS x86_64 sym verified'),
    0x40e680: ('na:gdext-glue', 'classdb:register', 'godot_core::registry::callbacks::register_user_methods_constants::<PlayerShowcase>', 'high', '观测', 'call *[0x9bb630]->0x4e1160 (src/player_showcase.rs __register_methods); jmp *[0x9bb638]->0x4e12e0 (__register_constants); rip_lea by 0x4e87d0; macOS x86_64 sym verified'),
    0x40e690: ('na:gdext-glue', 'classdb:register', 'godot_core::registry::callbacks::register_user_methods_constants::<GraphwarAdSwitch>', 'high', '观测', 'call *[0x9bb640]->0x4e5100 (src/graphwar_ad_switch.rs __register_methods); jmp *[0x9bb648]->0x4e5280 (__register_constants); rip_lea by 0x4e9af0; macOS x86_64 sym verified'),
    0x40e6a0: ('na:gdext-glue', 'classdb:register', 'godot_core::registry::callbacks::register_user_methods_constants::<GraphwarButton>', 'high', '观测', 'call *[0x9bb650]->0x4e0e60 (src/graphwar_button.rs __register_methods); jmp *[0x9bb658]->0x4e0fe0 (__register_constants); rip_lea by 0x4e8230; macOS x86_64 sym verified'),
    0x40e6b0: ('na:gdext-glue', 'classdb:register', 'godot_core::registry::callbacks::register_user_methods_constants::<AxisDrawer>', 'high', '观测', 'call *[0x9bb660]->0x4dcd70 (src/axis_drawer.rs __register_methods); jmp *[0x9bb668]->0x4dcef0 (__register_constants); rip_lea by 0x4e70c0; macOS x86_64 sym verified'),
    0x40e6c0: ('na:gdext-glue', 'classdb:register', 'godot_core::registry::callbacks::register_user_methods_constants::<GraphwarSetupControl>', 'high', '观测', 'call *[0x9bb670]->0x4b88d0 (src/graphwar_setup_control.rs __register_methods); jmp *[0x9bb678]->0x4b8a50 (__register_constants); rip_lea by 0x4bd280; macOS x86_64 sym verified'),
    0x40e6d0: ('na:gdext-glue', 'classdb:register', 'godot_core::registry::callbacks::register_user_methods_constants::<GraphwarLanVBox>', 'high', '观测', 'call *[0x9bb680]->0x4e3b00 (src/graphwar_lan_vbox.rs __register_methods); jmp *[0x9bb688]->0x4e3c80 (__register_constants); rip_lea by 0x4e9590; macOS x86_64 sym verified'),
    0x418b00: ('na:gdext-glue', 'godot-core', '<&godot_core::builtin::GString as core::fmt::Debug>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bb6f8]->0x888000; rip_lea by 0x44ce90 (godot_core::builtin::strings::gstring::GString)'),
    0x434c20: ('na:gdext-glue', 'godot-core', '<&godot_core::_ as core::fmt::Debug>::fmt [->0x89d700]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9ba8e8]->0x89d700; rip_lea by 0x4b1ec0 (gdext godot-core)'),
    0x435f40: ('na:other', 'third-party', '<tiny_http::_ as std::io::Read>::read_buf_or_err [failed to fill whole buffer]', 'high', '观测', 'loads *[0x9557b8]->0x1c02bc (failed to fill whole buffer); slot 0x955bf8 in vtable 0x955bb8 ref by 0x4455f0 (tiny_http Server/Date/chunked)'),
    0x436010: ('na:gdext-glue', 'godot-core', 'gdext_ffi::deinitialize_library_extern_c [panic_cannot_unwind]', 'high', '观测', 'extern C nounwind wrapper calling *[0x9bb848]->0x8d51f0 (Godot binding accessed before init/after deinit), landing pad 0x925623; rip_lea by 0x436030'),
    0x436020: ('na:gdext-glue', 'godot-core', 'gdext_ffi::init_callback_extern_c [panic_cannot_unwind]', 'high', '观测', 'extern C nounwind wrapper calling *[0x9bb850]->0x894850, landing pad 0x925623; rip_lea by 0x436030 (get_godot_version)'),
    0x43ad20: ('na:std-mono', 'spec-fmt', '<&f64 as core::fmt::Debug/Display>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bb9b8]->0x92dac0 (core::fmt::float f64 movsd/andpd/ucomisd); slot 0x95a208'),
    0x45da40: ('na:gdext-glue', 'godot-core', '<&godot_core::obj::Gd/ClassId as core::fmt::Debug>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bbd98]->0x8c5910 (UntypedScriptClass/<Freed Object>/ClassId cache); slot 0x957678'),
    0x45da50: ('na:std-mono', 'spec-fmt', '<&std::io::Error as core::fmt::Debug>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bb138]->0x90b800->0x90d5e0 (std::io::Error ErrorCustomerror/kind); slots 0x9526b0/0x952ce0'),
    0x480190: ('na:std-mono', 'spec-fmt', '<&core::panic::PanicInfo as core::fmt::Display>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bbf20]->0x90e680 (panicked at :); rip_lea by 0x4b8fe0'),
    0x4d85d0: ('na:std-mono', 'spec-any-type-id', '<_ as core::any::Any>::type_id [gdext/Error@0x19c7d0]', 'high', '观测', '128-bit TypeId@0x19c7d0 (shared with 0x4dc2d0); slot 0x95f988 in table 0x95f950 ref by 0x4bfe10 (gdext init_ref/upcast_ref)'),
    0x4da680: ('na:std-mono', 'drop-glue', 'core::ptr::drop_in_place::<std::backtrace::Backtrace>', 'high', '观测', 'checks Backtrace inner state [rdi]<2, add rdi,8; jmp 0x50bcc0 (BacktraceFrame drop); called at 0x4b9514 in 0x4b9490 unwind pad'),
    0x4dc2d0: ('na:std-mono', 'spec-any-type-id', '<_ as core::any::Any>::type_id [gdext/Error@0x19c7d0]', 'high', '观测', '128-bit TypeId@0x19c7d0 (shared with 0x4d85d0); slot 0x95f9b8 in table 0x95f950 ref by 0x4bfe10 (gdext init_ref/upcast_ref)'),
    0x4dc6d0: ('na:gdext-glue', 'godot-core', 'gdext_ffi::on_init_extern_c [panic_cannot_unwind]', 'medium', '观测', 'extern C nounwind wrapper calling *[0x9bc1d8]->0x8dbc80 (std::sync::once in godot-ffi), landing pad 0x925623; adjacent to 0x4dc6e0'),
    0x4dc6e0: ('na:gdext-glue', 'godot-core', 'gdext_ffi::gdext_rust_init_extern_c [panic_cannot_unwind]', 'high', '观测', 'extern C nounwind wrapper calling 0x436030 (get_godot_version / panic hook), landing pad 0x925623'),
    0x508f70: ('na:std-mono', 'spec-fmt', '<&core::time::Duration as core::fmt::Debug>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bc418]->0x92ea20 (Duration secs/nanos 0xf423f s/ms @0x2ad5df); slots 0x9510d8/0x9531c0'),
    0x520010: ('na:std-mono', 'spec-fmt', '<&dyn core::fmt::Debug as core::fmt::Debug>::fmt [vtable+0x18]', 'high', '观测', 'double-deref fat-ptr vtable[+0x18] dispatch; slot 0x962ed0 in table 0x962eb8 ref by 0x51ff20/0x51fed0 (Option::fmt Some/None)'),
    0x527e60: ('na:std-mono', 'spec-fmt', '<Box<dyn core::error::Error> as core::fmt::Debug>::fmt [vtable+0x18]', 'high', '观测', 'fat-ptr vtable[+0x18] dispatch; vtable 0x957450+0x18 (sz=16,al=8) ref by 0x44dd60 (src/graphwar_logger.rs FromGodot/FromVariant)'),
    0x527e70: ('na:std-mono', 'spec-fmt', '<&dyn core::fmt::Display as core::fmt::Display>::fmt [vtable+0x20]', 'high', '观测', 'fat-ptr vtable[+0x20] dispatch; rip_lea by 26 gdext Gd<T>::bind() error formatters (0x497520.. Gd<T>::bind() failed)'),
    0x528d10: ('na:std-mono', 'spec-any-type-id', '<_ as core::any::Any>::type_id [Arc<T>@0x19d090]', 'high', '观测', '128-bit TypeId@0x19d090; dyn Any vtable 0x962f70+0x18 (drop=0x52a820 Arc, sz=8, al=8) and subtrait vtable 0x962f90+0x18'),
    0x528d20: ('unknown', 'no-evidence', '—', 'low', '未知', 'dyn Any upcast thunk (lea rdx,[0x962f70]) in vtable 0x962f90 (drop=0x52a820 Arc, sz=8, al=8); owning trait/crate has no decisive string/symbol'),
    0x528d30: ('unknown', 'no-evidence', '—', 'low', '未知', 'dyn Any upcast thunk (lea rdx,[0x962f70]) in vtable 0x962f90 (drop=0x52a820 Arc, sz=8, al=8); owning trait/crate has no decisive string/symbol'),
    0x528d40: ('unknown', 'no-evidence', '—', 'low', '未知', 'dyn Any upcast thunk (lea rdx,[0x962f70]) in vtable 0x962f90 (drop=0x52a820 Arc, sz=8, al=8); owning trait/crate has no decisive string/symbol'),
    0x52dc70: ('na:std-mono', 'spec-any-type-id', '<hyper::Error as core::error::Error>::type_id', 'high', '观测', '128-bit TypeId@0x19caa0; dyn Error vtable 0x963058+0x50 (sz=24,al=8) ref by 0x592cb0 (hyper)'),
    0x5302a0: ('na:other', 'third-party', 'tokio::task::waker::noop_raw_waker_clone', 'high', '观测', 'returns RawWaker(null, &0x9631a8); slot 0x9631a8 ref by 0x5302c0 (tokio)'),
    0x537da0: ('na:other', 'third-party', '<tokio/rustls::_ as std::io::Read>::read_to_string_shim', 'high', '观测', 'swaps rdi/rsi and tail-jumps to 0x58e570 (stream did not contain valid UTF-8 / init_unfilled); vtable 0x964a48+0x80'),
    0x53b0c0: ('na:other', 'third-party', '<&hyper::proto::h1::decode::Chunked as core::fmt::Debug>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bc7d8]->0x686310 (ChunkedEofStartSizeLwsExtensionSizeLfBodyCrBodyLf); slot 0x963c38'),
    0x591280: ('na:other', 'third-party', '<reqwest/tokio::_ as Trait>::zero_ret_stub', 'high', '观测', 'returns zeroed 16-byte struct via sret; vtable 0x9698d8+0x20 ref by 0x58fe00/0x58e810 (url-2/tokio/reqwest)'),
    0x592e90: ('na:std-mono', 'spec-fmt', '<&&u64/usize as core::fmt::LowerHex/Debug>::fmt [->0x924d00]', 'high', '观测', 'double-deref thunk mov rax,[rdi]; mov rdi,[rax]; jmp *[0x9babb0]->0x924d00 (core::fmt::num 0123456789abcdef); slot 0x968e00'),
    0x5991b0: ('na:other', 'third-party', '<&rustls::webpki::WebPkiServerVerifier as core::fmt::Debug>::fmt [field+0x10]', 'high', '观测', 'field-deref thunk mov rdi,[rdi]; add rdi,0x10; jmp *[0x9bd040]->0x5fd000 (RootCertStore); vtable 0x968728 ref by 0x5704f0 (WebPkiServerVerifier)'),
    0x59b0a0: ('na:other', 'third-party', '<&http::status::StatusCode as core::fmt::Debug>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bd028]->0x6b37e0 (u16 StatusCode fmt -> 0x92d7d0); adjacent to 0x59b0b0; slot 0x9697c8'),
    0x59b0b0: ('na:other', 'third-party', '<&http::status::StatusCode as core::fmt::Display>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bd058]->0x6b3820 (<unknown status code>/InvalidUriParts); rip_lea by 0x591580'),
    0x6463b0: ('na:other', 'third-party', 'ring::limb::LIMB_shr', 'high', '观测', 'constant-time shift shr rax,cl; called via GOT 0x9bd980 by 0x62aac0 (ring crate)'),
    0x670110: ('na:other', 'vtable-shim', '<hyper::Box<dyn Trait> as Trait>::method [vtable+0x20]', 'high', '观测', 'fat-ptr vtable[+0x20] dispatch; called via GOT 0x9bcf40 by 0x583490 (hyper)'),
    0x6711c0: ('na:other', 'third-party', '<&http::uri::InvalidUri as core::fmt::Display/Debug>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bcd70]->0x6b2ca0->0x6b2cb0 (http InvalidUriCharInvalidSchemeInvalidPort); rip_lea by 0x66cf20'),
    0x671b00: ('unknown', 'no-evidence', '—', 'low', '未知', 'conditional non-null drop/cleanup stub (test rdi,rdi; jne 0x671a50); caller chain 0x6718a0<-0x671a10<-0x6719c0 has no string/symbol anchor'),
    0x672560: ('na:std-mono', 'spec-fmt', '<&&u64/usize as core::fmt::LowerHex/Debug>::fmt [->0x924d00]', 'high', '观测', 'double-deref thunk mov rax,[rdi]; mov rdi,[rax]; jmp *[0x9babb0]->0x924d00 (core::fmt::num 0123456789abcdef); slots 0x9713c0/0x9713e0'),
    0x672a50: ('unknown', 'no-evidence', '—', 'low', '未知', 'constant return [rdi]=2 in reloc table 0x971478..0x9714b0 (slot 0x9714a8); no string/caller provenance'),
    0x67fbe0: ('na:other', 'third-party', '<&&hyper/http::Header as core::fmt::Debug>::fmt', 'high', '观测', 'double-deref thunk mov rax,[rdi]; mov rdi,[rax]; jmp *[0x9bdc38]->0x687350 (Headervalueinvalid header name); rip_lea by 0x685750'),
    0x6a87a0: ('na:other', 'third-party', 'url::parser::Parser::tail_thunk [->0x6ae480]', 'high', '观测', 'arg-shuffle tail-jump to *[0x9bdf70]->0x6ae480; called via GOT 0x9bdf50 by 0x6a6880 (url-2 crate)'),
    0x6b3070: ('na:std-mono', 'spec-fmt', '<&dyn core::error::Error as core::fmt::Debug>::fmt [http::Error vtable+0x18]', 'high', '观测', 'fat-ptr vtable[+0x18] dispatch; slot 0x974860 in table 0x974848 ref by 0x6b3740 (http::Error/InvalidUri)'),
    0x6b9030: ('unknown', 'no-evidence', '—', 'low', '未知', 'refcount==1 check ([*rdi+0x10]==1) in table 0x974ad8 (slot 0x974ae8) ref by 0x6b9a40; isomorphic to bytes::is_unique (0x6b9d50) but 0x6b9a40 lacks direct string/caller anchor'),
    0x6b9d50: ('na:other', 'third-party', 'bytes::bytes::is_unique [vtable+0x28]', 'high', '观测', 'refcount==1 check ([*rdi+0x20]==1); slot 0x974c20 in vtable 0x974bf8 ref by 0x6ba150/0x6b98b0 (bytes crate)'),
    0x6ba140: ('na:other', 'third-party', 'reqwest::blocking::wait::tail_thunk [->0x6ba150]', 'high', '观测', 'loads rdx=[rsi+8]; jmp *[0x9bcf08]->0x6ba150 (bytes); called via GOT 0x9bcf00 by 0x581b40 (reqwest::blocking::wait)'),
    0x6ba6a0: ('na:other', 'third-party', '<tiny_http::_ as std::io::Read>::read_buf_or_err [failed to fill whole buffer]', 'high', '观测', 'loads *[0x974c30]->0x24b92c (failed to fill whole buffer); slot 0x974cc0 in vtable 0x974c80 ref by 0x6bb6b0/0x6bb370 (tiny_http)'),
    0x6badd0: ('na:other', 'drop-glue', 'core::ptr::drop_in_place::<tiny_http::ResponseWriterState>', 'high', '观测', 'enum-tag drop ([rdi]==2 -> add rdi,0x10; jmp 0x6bab50); vtable 0x974da0+0x0 (sz=88,al=8) ref by 0x6bb6b0 (tiny_http)'),
    0x6d5ac0: ('na:std-mono', 'drop-glue', 'std::thread::local::fast::destroy_value_if_nonzero', 'high', '观测', 'checks [rdi]!=0 -> jne 0x6d5530; called by 0x6d4550 (fatal runtime error: thread local panicked on drop, aborting)'),
    0x6dd5a0: ('na:std-mono', 'spec-any-type-id', '<chunked_transfer::DecoderError as core::error::Error>::type_id', 'high', '观测', '128-bit TypeId@0x19cca0; slot 0x975ca0 adjacent to 0x6dd5d0 (Error while decoding chunks) in table 0x975c28 ref by 0x6dc620'),
    0x6dd5d0: ('na:other', 'third-party', '<chunked_transfer::DecoderError as core::error::Error>::description', 'high', '观测', 'returns (&str 0x24ccd4 Error while decoding chunks, len 0x1b=27); slot 0x975ca8 adjacent to 0x6dd5a0'),
    0x6df6a0: ('na:std-mono', 'spec-fmt', '<&std::io::Error as core::fmt::Debug>::fmt [->0x90b800]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bb138]->0x90b800->0x90d5e0 (std::io::Error ErrorCustomerror/kind); slot 0x975a98'),
    0x704f00: ('na:other', 'third-party', 'WelsEnc::getter_0x1f0', 'high', '观测', 'OpenH264 field accessor [rdi+0x1f0]; called by 0x715710<-0x710ae0<-0x6fca90 (CWelsH264SVCEncoder::WelsCodeOnePicPartition)'),
    0x708bd0: ('na:other', 'third-party', 'WelsEnc::init_func_ptr_0x6ed560', 'high', '观测', 'OpenH264 stores fn ptr 0x6ed560 into [rdi]; called by 0x7315f0<-0x6f8d60 (WelsInitEncoderExt)'),
    0x72eaa0: ('na:other', 'third-party', 'WelsEnc::ParamValidation_wrapper', 'high', '观测', 'OpenH264 calls 0x72eab0 (iLTRRefNum does not equal...) and returns 0; called by 0x6f48d0 (ParamValidation)'),
    0x731770: ('na:other', 'third-party', 'WelsEnc::WelsMemsetZero_wrapper', 'high', '观测', 'OpenH264 tail-calls 0x94ed10 (memset@plt) with val=0; rip_lea by 0x7315f0<-0x6f8d60 (WelsInitEncoderExt)'),
    0x731e20: ('na:other', 'third-party', 'WelsEnc::store_xmm_const_0x19e200', 'high', '观测', 'OpenH264 copies 16-byte SIMD const@0x19e200 to [rdi]; rip_lea by 0x7337c0<-0x7315f0<-0x6f8d60 (WelsInitEncoderExt)'),
    0x73f6e0: ('na:other', 'third-party', 'flate2/miniz_oxide::tail_thunk [->0x749720]', 'high', '观测', 'add [rdi+0x10],edx; jmp *[0x9be270]->0x749720; called via GOT 0x9bb110 by 0x3e7af0 (flate2 crate)'),
    0x73f6f0: ('na:other', 'third-party', 'flate2/miniz_oxide::alloc_tail_thunk [->0x73ea10]', 'high', '观测', 'passes edi=0x28; jmp *[0x9be248]->0x73ea10; called via GOT 0x9bc438 by 0x50b380 (flate2 crate)'),
    0x813f10: ('na:std-mono', 'spec-fmt', '<&_ as core::fmt::Debug/LowerHex>::fmt [->0x92f270]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bec00]->0x92f270 (calls 0x9210a0 core::fmt 0123456789abcdef); slot 0x9ae720'),
    0x815ac0: ('na:other', 'third-party', '<&&regex_syntax::hir::HirKind as core::fmt::Debug>::fmt', 'high', '观测', 'double-deref thunk mov rax,[rdi]; mov rdi,[rax]; jmp *[0x9be820]->0x7f4960 (EmptyLiteralClassRepetitionConcatAlternation); slot 0x981730'),
    0x84f340: ('na:std-mono', 'spec-any-type-id', '<clap_builder::_ as core::any::Any>::type_id [@0x19ceb0]', 'high', '观测', '128-bit TypeId@0x19ceb0; slot 0x9afe18 in vtable 0x9afe00+0x18 ref by 0x84b610 <- 0x845760/0x84d840 (clap_builder)'),
    0x855450: ('na:std-mono', 'spec-fmt', '<&u128/usize as core::fmt::LowerHex/Debug>::fmt [->0x92e9e0]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9beec8]->0x92e9e0 (loads 0x92e420 0123456789abcdef); rip_lea by 0x882d80 (clap_builder)'),
    0x855460: ('na:std-mono', 'spec-fmt', '<&usize/u64 as core::fmt::Display>::fmt [->0x92ecf0]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bbe68]->0x92ecf0 (core::fmt::num decimal 00010203...); rip_lea by 0x870110 (clap_builder)'),
    0x8613b0: ('na:std-mono', 'std:', '<&mut std::io::stdio::StdoutLock/StderrLock as std::io::Write>::method [->0x911040]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bef90]->0x911040 (library/std/src/io/stdio); slot 0x9b0218'),
    0x8613c0: ('na:std-mono', 'std:', '<&mut std::io::stdio::StdoutLock/StderrLock as std::io::Write>::method [->0x9101a0]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bef98]->0x9101a0 (library/std/src/io/stdio); slot 0x9b01c8'),
    0x861410: ('na:std-mono', 'std:', '<&mut std::io::stdio::StdoutLock/StderrLock as std::io::Write>::method [->0x9101f0]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9befa0]->0x9101f0 (library/std/src/sys/io advancing IoSlice); slot 0x9b01e8'),
    0x861420: ('na:std-mono', 'std:', '<&mut std::io::stdio::StdoutLock/StderrLock as std::io::Write>::method [->0x9111b0]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9befa8]->0x9111b0 (library/std/src/io/stdio); slot 0x9b0238'),
    0x861430: ('na:std-mono', 'std:', '<&mut std::io::stdio::StdoutLock/StderrLock as std::io::Write>::method [->0x910450]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9befb0]->0x910450 (library/std/src/io/stdio); slot 0x9b01d8'),
    0x861440: ('na:std-mono', 'std:', '<&mut std::io::stdio::StdoutLock/StderrLock as std::io::Write>::method [->0x911230]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9befb8]->0x911230 (library/std/src/io/stdio); slot 0x9b0228'),
    0x861450: ('na:std-mono', 'std:', '<&mut std::io::stdio::StdoutLock/StderrLock as std::io::Write>::method [->0x911250]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9befc0]->0x911250 (library/std/src/io/stdio); slot 0x9b0210'),
    0x861460: ('na:std-mono', 'std:', '<&mut std::io::stdio::StdoutLock/StderrLock as std::io::Write>::method [->0x9104a0]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9befc8]->0x9104a0 (library/std/src/io/buffered / stdio); slot 0x9b01c0'),
    0x861470: ('na:std-mono', 'std:', '<&mut std::io::stdio::StdoutLock/StderrLock as std::io::Write>::method [->0x9106f0]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bef80]->0x9106f0 (library/std/src/io/stdio); slot 0x9b01e0'),
    0x861480: ('na:std-mono', 'std:', '<&mut std::io::stdio::StdoutLock/StderrLock as std::io::Write>::method [->0x9112f0]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bef70]->0x9112f0 (library/std/src/io/stdio); slot 0x9b0230'),
    0x8624c0: ('na:std-mono', 'spec-any-type-id', '<clap_builder::_ as core::any::Any>::type_id [@0x19e320]', 'high', '观测', '128-bit TypeId@0x19e320 (shared with 0x881f20/0x8827c0); slot 0x9b0190 in table ref by 0x860240 (clap_builder)'),
    0x8760f0: ('na:std-mono', 'drop-glue', 'core::ptr::drop_in_place::<std::io::WriteAdapter>', 'high', '观测', 'drop_in_place offset +8 -> jmp 0x875f30; vtables 0x9b0698/0x9b06e0 (sz=16,al=8) ref by 0x861520 (library/std/src/io/mod)'),
    0x87b030: ('na:std-mono', 'spec-fmt', '<&&dyn core::fmt::Display as core::fmt::Display>::fmt [clap vtable+0x20]', 'high', '观测', 'double-deref fat-ptr vtable[+0x20] dispatch; rip_lea by 0x870110 (clap_builder subcommands/Fatal internal error)'),
    0x881ee0: ('na:std-mono', 'spec-any-type-id', '<clap_builder::_ as core::any::Any>::type_id [@0x19db60]', 'high', '观测', '128-bit TypeId@0x19db60 (shared with 0x8827a0); slot 0x9b0d10 in clap AnyValue vtable table'),
    0x881ef0: ('na:std-mono', 'spec-any-type-id', '<clap_builder::_ as core::any::Any>::type_id [@0x19e4f0]', 'high', '观测', '128-bit TypeId@0x19e4f0 (shared with 0x8827b0); slot 0x9b0cf0 in table ref by 0x881200 (clap_builder)'),
    0x881f00: ('na:std-mono', 'spec-any-type-id', '<clap_builder::_ as core::any::Any>::type_id [@0x19d700]', 'high', '观测', '128-bit TypeId@0x19d700 (shared with 0x882780); dyn Any vtable 0x9b0c98+0x18 (sz=24,al=8) ref by 0x881200 (clap_builder)'),
    0x881f10: ('na:std-mono', 'spec-any-type-id', '<clap_builder::_ as core::any::Any>::type_id [@0x19e460]', 'high', '观测', '128-bit TypeId@0x19e460 (shared with 0x882790); dyn Any vtable 0x9b0cb8+0x18 (sz=24,al=8) ref by 0x881200 (clap_builder)'),
    0x881f20: ('na:std-mono', 'spec-any-type-id', '<clap_builder::_ as core::any::Any>::type_id [@0x19e320]', 'high', '观测', '128-bit TypeId@0x19e320 (shared with 0x8624c0/0x8827c0); slot 0x9b0d30 in clap AnyValue vtable table'),
    0x882780: ('na:std-mono', 'spec-any-type-id', '<clap_builder::_ as core::any::Any>::type_id [@0x19d700]', 'high', '观测', '128-bit TypeId@0x19d700 (shared with 0x881f00); slot 0x9b0b28 in AnyValue vtable 0x9b0b00 (returned by 0x8827d0)'),
    0x882790: ('na:std-mono', 'spec-any-type-id', '<clap_builder::_ as core::any::Any>::type_id [@0x19e460]', 'high', '观测', '128-bit TypeId@0x19e460 (shared with 0x881f10); slot 0x9b0ae8 in AnyValue vtable 0x9b0ac0 (returned by 0x8827f0)'),
    0x8827a0: ('na:std-mono', 'spec-any-type-id', '<clap_builder::_ as core::any::Any>::type_id [@0x19db60]', 'high', '观测', '128-bit TypeId@0x19db60 (shared with 0x881ee0); slot 0x9b0a68 in AnyValue vtable 0x9b0a40 (returned by 0x882800)'),
    0x8827b0: ('na:std-mono', 'spec-any-type-id', '<clap_builder::_ as core::any::Any>::type_id [@0x19e4f0]', 'high', '观测', '128-bit TypeId@0x19e4f0 (shared with 0x881ef0); slot 0x9b0aa8 in AnyValue vtable 0x9b0a80 (returned by 0x8827e0)'),
    0x8827c0: ('na:std-mono', 'spec-any-type-id', '<clap_builder::_ as core::any::Any>::type_id [@0x19e320]', 'high', '观测', '128-bit TypeId@0x19e320 (shared with 0x8624c0/0x881f20); slot 0x9b0d60 in clap AnyValue vtable 0x9b0d38'),
    0x8827d0: ('na:other', 'third-party', 'clap_builder::util::any_value::AnyValue::vtable_getter_0x9b0b00', 'high', '观测', 'returns (1, vtable 0x9b0b00); vtable+0x28 holds 0x882780 (TypeId@0x19d700 shared with clap_builder 0x881f00)'),
    0x8827e0: ('na:other', 'third-party', 'clap_builder::util::any_value::AnyValue::vtable_getter_0x9b0a80', 'high', '观测', 'returns (1, vtable 0x9b0a80); vtable+0x28 holds 0x8827b0 (TypeId@0x19e4f0 shared with clap_builder 0x881ef0)'),
    0x8827f0: ('na:other', 'third-party', 'clap_builder::util::any_value::AnyValue::vtable_getter_0x9b0ac0', 'high', '观测', 'returns (1, vtable 0x9b0ac0); vtable+0x28 holds 0x882790 (TypeId@0x19e460 shared with clap_builder 0x881f10)'),
    0x882800: ('na:other', 'third-party', 'clap_builder::util::any_value::AnyValue::vtable_getter_0x9b0a40', 'high', '观测', 'returns (1, vtable 0x9b0a40); vtable+0x28 holds 0x8827a0 (TypeId@0x19db60 shared with clap_builder 0x881ee0)'),
    0x884b80: ('na:std-mono', 'spec-fmt', '<&dyn core::fmt::Display as core::fmt::Display>::fmt [clap vtable+0x20]', 'high', '观测', 'fat-ptr vtable[+0x20] dispatch; rip_lea by 0x870110 (clap_builder subcommands/Fatal internal error)'),
    0x8862d0: ('na:other', 'third-party', 'clap_builder::slice_arg_tail_thunk [->0x91d840]', 'high', '观测', 'unpacks &[u8] from [rsi] and jumps to *[0x9bc198]->0x91d840 (libunwind); called via GOT 0x9bee70 by 0x845760 (clap_builder)'),
    0x887f90: ('na:gdext-glue', 'godot-core', 'godot_core::builtin::ptrcall_fn_trampoline', 'high', '观测', 'indirect call trampoline jmp rdi with shifted args; called via GOT 0x9bf088 by 0x894800/0x8a0240/0x8a62e0/0x8b9990 (Packed*Array/Dictionary)'),
    0x88f7e0: ('na:gdext-glue', 'godot-core', 'godot_core::obj::Base::from_obj_sys_tail_thunk [->0x88f150]', 'high', '观测', 'normalizes esi==3 -> edx, xor edx,edx; jmp 0x88f150; called 16x via GOT 0x9bb6b0 by 0x40e860.. (gdext upcast_ref/null instance ID)'),
    0x8c05c0: ('na:std-mono', 'spec-any-type-id', '<godot_core::_ as core::any::Any>::type_id [@0x19c5d0]', 'high', '观测', '128-bit TypeId@0x19c5d0; slot 0x9b2ab0 in vtable 0x9b2a80/0x9b2a98 ref by 0x8bdfb0'),
    0x8c13e0: ('na:gdext-glue', 'godot-core', '<&godot_core::meta::ClassId as core::fmt::Debug>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bbf08]->0x8c54d0 (ClassId(none)/NullRawGd/WrongObjectType); slot 0x9b2df8'),
    0x8c1500: ('na:gdext-glue', 'godot-core', '<&godot_core::obj::Gd/ClassId as core::fmt::Debug>::fmt [->0x8c5910]', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bbd98]->0x8c5910 (UntypedScriptClass/<Freed Object>); slot 0x9b2d38; rip_lea by 0x8c1a00/0x8c5e80'),
    0x8c1530: ('na:std-mono', 'spec-fmt', '<&dyn core::fmt::Debug as core::fmt::Debug>::fmt [vtable+0x18]', 'high', '观测', 'double-deref fat-ptr vtable[+0x18] dispatch; slot 0x9b1b98 in table 0x9b1b80 ref by 0x89ce30/0x89d230 (Option::fmt Some/None)'),
    0x8c1740: ('na:std-mono', 'spec-fmt', '<&&dyn core::fmt::Display as core::fmt::Display>::fmt [gdext vtable+0x20]', 'high', '观测', 'double-deref fat-ptr vtable[+0x20] dispatch; rip_lea by 0x8c5840 (godot_core NullRawGd/WrongObjectType)'),
    0x8c1790: ('na:gdext-glue', 'godot-core', '<&godot_core::meta::ConvertError as core::fmt::Debug>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bf410]->0x8c5e80; rip_lea by 0x8c6040 (invalid engine enum value/InstanceId cannot be 0)'),
    0x8c1970: ('na:gdext-glue', 'godot-core', '<&godot_core::meta::ConvertError as core::fmt::Display>::fmt', 'high', '观测', 'deref thunk mov rdi,[rdi]; jmp *[0x9bf418]->0x8c6040 (invalid engine enum value/InstanceId cannot be 0); rip_lea by 0x8c5840'),
    0x8d4810: ('na:gdext-glue', 'godot-core', 'godot_ffi::config::set_option_bool_0x9c3930', 'high', '观测', 'encodes bool->Some(bool) (inc dil) into static byte 0x9c3930; called via GOT 0x9bf360 by 0x8b8fe0 (godot_ffi GodotWithoutDeprecated); stride-0x10 raw-byte collision with 0x8d4820'),
    0x8d4820: ('na:gdext-glue', 'godot-core', 'godot_ffi::config::set_option_bool_0x9c3940', 'high', '观测', 'encodes bool->Some(bool) (inc dil) into static byte 0x9c3940; called via GOT 0x9bf368 by 0x8b8fe0 (godot_ffi GodotWithoutDeprecated); stride-0x10 raw-byte collision with 0x8d4810'),
    0x8d5a30: ('na:gdext-glue', 'godot-core', 'godot_ffi::version::is_not_v4_wrapper', 'high', '观测', 'calls *[0x9bf118]->0x8d5700 (major version must be 4) and negates al (xor al,1); called via GOT 0x9bf0f8 by 0x8930a0 (godot_ffi)'),
    0x930960: ('na:other', 'third-party', 'libc++abi::std::get_unexpected()', 'high', '观测', 'loads global handler *[0x9c3830]->0x930b00 (unexpected); called by 0x94a480'),
    0x9309b0: ('na:other', 'third-party', 'libc++abi::std::get_terminate()', 'high', '观测', 'loads global handler *[0x9c3828]->0x930a10 (terminating); called by 0x94a480'),
    0x930a00: ('unknown', 'no-evidence', '—', 'low', '未知', 'loads global 0x9c3a90 (likely libc++abi std::get_new_handler adjacent to 0x930960/0x9309b0), but zero callers or external relocs to 0x930a00/0x9c3a90'),
    0x9492f0: ('na:other', 'third-party', 'libc++abi::std::bad_alloc::bad_alloc()', 'high', '观测', 'stores vtable 0x9b9fe8 (RTTI St9bad_alloc at 0x9b9fe0->0x9ba010) into [rdi]'),
    0x949320: ('na:other', 'third-party', 'libc++abi::operator delete(void*)', 'high', '观测', 'tail-jumps to 0x94ee70 (free@plt); called by 0x949330 (sized operator delete)'),
    0x94a380: ('na:other', 'third-party', 'libc++abi::__cxa_exception_accessor', 'high', '观测', 'returns [rdi]; called by 0x930a10 (std::terminate terminating) and 3x by 0x94a820 (terminate_handler unexpectedly returned)'),
    0x94b530: ('na:other', 'third-party', 'libc++abi::__cxa_tail_thunk [->0x94b630]', 'high', '观测', 'tail-jumps to 0x94b630; called 4x by 0x94a820 (terminate_handler unexpectedly returned) and GOT 0x9bf920 by 0x9128b0'),
    0x94b6c0: ('na:other', 'third-party', 'libunwind::cursor_vtable_0x40_thunk', 'high', '观测', 'dispatches vtable[+0x40](self, 0); called 2x by 0x94b120 and by 0x94e9e0<-0x90bc00 (stack backtrace:)'),
    0x94b740: ('unknown', 'no-evidence', '—', 'low', '未知', 'dispatches vtable[+0x58](self) and zero-extends bool; called by 0x94ea70<-0x9128b0 (likely libunwind, but 0x94ea70/0x9128b0 lack direct string anchor)'),
}


class VerificationError(Exception):
    pass


def find_reference_dir() -> Path:
    direct = REPO_ROOT / ".reference"
    if direct.is_dir():
        return direct
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        cand = Path(common).resolve().parent / ".reference"
        if cand.is_dir():
            return cand
    except Exception:
        pass
    raise VerificationError(f"Cannot locate .reference/ from {REPO_ROOT}")


def load_tsv(path: Path) -> List[Dict[str, str]]:
    if not path.is_file():
        raise VerificationError(f"Missing fixture TSV: {path}")
    raw_bytes = path.read_bytes()
    if b"\r" in raw_bytes:
        raise VerificationError(f"CRLF (\\r) detected in {path}; must use Unix LF only")
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        if reader.fieldnames != EXPECTED_COLS:
            raise VerificationError(
                f"Header mismatch: got {reader.fieldnames}, expected {EXPECTED_COLS}"
            )
        return list(reader)


def shape_of(insns: Sequence[capstone.CsInsn]) -> str:
    parts = []
    for ins in insns:
        mnem = ins.mnemonic
        ops = []
        for op in ins.operands:
            if op.type == capstone.x86.X86_OP_REG:
                ops.append(ins.reg_name(op.reg))
            elif op.type == capstone.x86.X86_OP_IMM:
                if mnem in ("call", "jmp") or mnem.startswith("j"):
                    ops.append("REL")
                else:
                    ops.append(f"{op.imm:#x}")
            elif op.type == capstone.x86.X86_OP_MEM:
                b = ins.reg_name(op.mem.base) if op.mem.base else ""
                idx = ins.reg_name(op.mem.index) if op.mem.index else ""
                disp = op.mem.disp
                if b == "rip":
                    ops.append("[rip+DISP]")
                else:
                    s = b
                    if idx:
                        s += f"+{idx}*{op.mem.scale}"
                    if disp:
                        s += f"{disp:+#x}"
                    ops.append(f"[{s}]")
        parts.append(f"{mnem} {','.join(ops)}".strip())
    return " ; ".join(parts)


class BinaryContext:
    def __init__(self, ref_dir: Path) -> None:
        self.so_path = ref_dir / "game" / "libgraphwarrust.so"
        self.mac_x64_path = ref_dir / "macos" / "libgraphwarrust-x86_64.dylib"
        if not self.so_path.is_file():
            raise VerificationError(f"Missing Linux binary: {self.so_path}")
        so_bytes = self.so_path.read_bytes()
        sha = hashlib.sha256(so_bytes).hexdigest()
        if sha != EXPECTED_SO_SHA256:
            raise VerificationError(f"Linux .so SHA-256 mismatch: {sha}")

        self.elf = Elf(str(self.so_path))
        eh_sec = self.elf.sec(".eh_frame")
        eh_data = self.elf.data[eh_sec["offset"] : eh_sec["offset"] + eh_sec["size"]]
        self.fdes: Dict[int, int] = dict(parse_eh_frame(eh_data, eh_sec["addr"]))

        text_sec = self.elf.sec(".text")
        self.text_lo = text_sec["addr"]
        self.text_hi = text_sec["addr"] + text_sec["size"]
        ro_sec = self.elf.sec(".rodata")
        self.ro_lo = ro_sec["addr"]
        self.ro_hi = ro_sec["addr"] + ro_sec["size"]

        self.slot_to_target = self.elf.relative_relocs()
        if self.slot_to_target.get(POS_GOT_SLOT) != POS_GOT_TARGET:
            raise VerificationError(
                f"Positive control GOT slot 0x{POS_GOT_SLOT:x} mismatch"
            )
        self.target_to_slots: Dict[int, List[int]] = collections.defaultdict(list)
        for s, t in self.slot_to_target.items():
            self.target_to_slots[t].append(s)

        self.md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        self.md.detail = True

        self.plt_to_sym = self._parse_plt()
        self.mac_reg_syms = self._parse_macos_reg_syms()
        self._demangle_cache: Dict[str, str] = {}

    def _parse_plt(self) -> Dict[int, str]:
        dynsym = self.elf.sec(".dynsym")
        dynstr_sec = self.elf.sec(".dynstr")
        dynstr = self.elf.data[
            dynstr_sec["offset"] : dynstr_sec["offset"] + dynstr_sec["size"]
        ]
        names: List[str] = []
        for off in range(0, dynsym["size"], 24):
            st_name = struct.unpack_from("<I", self.elf.data, dynsym["offset"] + off)[0]
            end = dynstr.find(b"\x00", st_name)
            names.append(dynstr[st_name:end].decode("utf-8", "replace"))
        slot_to_sym: Dict[int, str] = {}
        for secname in (".rela.dyn", ".rela.plt"):
            sec = self.elf.sec(secname)
            for off in range(0, sec["size"], 24):
                r_off, r_info, _ = struct.unpack_from(
                    "<QQq", self.elf.data, sec["offset"] + off
                )
                idx = r_info >> 32
                if 0 < idx < len(names):
                    slot_to_sym[r_off] = names[idx]
        plt_map: Dict[int, str] = {}
        for pname in (".plt", ".plt.got"):
            try:
                psec = self.elf.sec(pname)
            except SystemExit:
                continue
            pdata = self.elf.data[psec["offset"] : psec["offset"] + psec["size"]]
            for ins in self.md.disasm(pdata, psec["addr"]):
                if (
                    ins.mnemonic == "jmp"
                    and ins.operands
                    and ins.operands[0].type == capstone.x86.X86_OP_MEM
                    and ins.reg_name(ins.operands[0].mem.base) == "rip"
                ):
                    gv = ins.address + ins.size + ins.operands[0].mem.disp
                    if gv in slot_to_sym:
                        plt_map[ins.address] = slot_to_sym[gv]
        return plt_map

    def _parse_macos_reg_syms(self) -> Set[str]:
        if not self.mac_x64_path.is_file():
            return set()
        data = self.mac_x64_path.read_bytes()
        magic = struct.unpack_from("<I", data, 0)[0]
        if magic != 0xFEEDFACF:
            raise VerificationError("Invalid Mach-O 64 magic in macOS x86_64 dylib")
        ncmds = struct.unpack_from("<I", data, 16)[0]
        off = 32
        symtab = None
        for _ in range(ncmds):
            cmd, cmdsz = struct.unpack_from("<II", data, off)
            if cmd == 2:
                symtab = struct.unpack_from("<IIII", data, off + 8)
                break
            off += cmdsz
        if symtab is None:
            return set()
        symoff, nsyms, stroff, _ = symtab
        out: Set[str] = set()
        for i in range(nsyms):
            n_strx, n_type = struct.unpack_from("<IB", data, symoff + i * 16)
            if (n_type & 0xE0) != 0:
                continue
            end = data.find(b"\x00", stroff + n_strx)
            name = data[stroff + n_strx : end].decode("utf-8", "replace")
            if "register_user_methods_constants" in name:
                out.add(name)
        return out

    def demangle_batch(self, names: Set[str]) -> Dict[str, str]:
        missing = sorted(n for n in names if n not in self._demangle_cache)
        if missing:
            out = subprocess.check_output(["c++filt", "-t"] + missing, text=True).splitlines()
            if len(out) != len(missing):
                raise VerificationError("c++filt output count mismatch")
            for k, v in zip(missing, out):
                self._demangle_cache[k] = v
        return self._demangle_cache

    def read_cstr(self, va: int, maxlen: int = 160) -> Optional[str]:
        raw = self.elf.read(va, maxlen)
        if not raw:
            return None
        nul = raw.find(b"\x00")
        if nul < 2:
            return None
        s = raw[:nul]
        if all(32 <= b < 127 for b in s):
            return s.decode("ascii")
        return None

    def check_cpp_vtable(self, slot: int) -> Optional[Tuple[int, int, int, str]]:
        for back in range(8, 256, 8):
            ti_slot = slot - back
            ti_va = self.slot_to_target.get(ti_slot)
            if ti_va is None:
                continue
            name_va = self.slot_to_target.get(ti_va + 8)
            if name_va is None:
                continue
            s = self.read_cstr(name_va)
            if s and (s[0].isdigit() or s[0] in ("N", "P", "S")):
                if (ti_slot - 8) not in self.slot_to_target:
                    ott = self.elf.u64(ti_slot - 8)
                    if ott == 0 or (ott is not None and ott >= 0xFFFFFFFFFFFF0000):
                        return (ti_slot + 8, (slot - (ti_slot + 8)) // 8, ti_va, s)
        return None

    def fn_contains_ascii(self, fn_va: int, needle: str) -> bool:
        sz = self.fdes.get(fn_va, 0)
        if not sz:
            return False
        raw = self.elf.read(fn_va, min(sz, 8192))
        if not raw:
            return False
        for ins in self.md.disasm(raw, fn_va):
            for op in ins.operands:
                if op.type == capstone.x86.X86_OP_MEM and ins.reg_name(op.mem.base) == "rip":
                    rv = ins.address + ins.size + op.mem.disp
                    for cand in (rv, self.slot_to_target.get(rv)):
                        if cand and self.ro_lo <= cand < self.ro_hi:
                            chunk = self.elf.read(cand, 160)
                            if chunk and needle.encode("ascii") in chunk:
                                return True
                        if cand and cand in self.slot_to_target:
                            fva = self.slot_to_target[cand]
                            if fva and self.ro_lo <= fva < self.ro_hi:
                                chunk = self.elf.read(fva, 160)
                                if chunk and needle.encode("ascii") in chunk:
                                    return True
        return False

    def insn_targets(self, insns: Sequence[capstone.CsInsn]) -> Dict[str, List[int]]:
        direct: List[int] = []
        reloc: List[int] = []
        rip_addrs: List[int] = []
        for ins in insns:
            for op in ins.operands:
                if op.type == capstone.x86.X86_OP_IMM and (
                    ins.mnemonic in ("call", "jmp") or ins.mnemonic.startswith("j")
                ):
                    direct.append(op.imm)
                elif op.type == capstone.x86.X86_OP_MEM and ins.reg_name(op.mem.base) == "rip":
                    rv = ins.address + ins.size + op.mem.disp
                    rip_addrs.append(rv)
                    if rv in self.slot_to_target:
                        reloc.append(self.slot_to_target[rv])
        return {"direct": direct, "reloc": reloc, "rip": rip_addrs}


def derive_cpp_expected(
    va: int,
    insns: Sequence[capstone.CsInsn],
    cpp_hits: List[Tuple[int, int, int, str]],
    demangle: Dict[str, str],
) -> Tuple[str, str, str, str, str, str]:
    vbase, vidx, tiva, rtti = cpp_hits[0]
    dem = demangle[rtti]
    dis = " ; ".join(f"{i.mnemonic} {i.op_str}".strip() for i in insns)
    if "jmp 0x949330" in dis:
        sz_imm = next(
            (
                op.imm
                for ins in insns
                if ins.mnemonic == "mov"
                for op in ins.operands
                if op.type == capstone.x86.X86_OP_IMM
            ),
            None,
        )
        sym = f"{dem}::~deleting_dtor() [D0Ev, sz={sz_imm}]"
        role = f"C++ deleting dtor (mov esi,{sz_imm}; jmp 0x949330 operator delete)"
    elif any(i.mnemonic == "jmp" for i in insns):
        sym = f"{dem}::vslot_{vidx}_tail_thunk()"
        role = f"C++ virtual tail-jump thunk at vtable 0x{vbase:x}[{vidx}]"
    else:
        sym = f"{dem}::vslot_{vidx}_accessor()"
        role = f"C++ virtual method at vtable 0x{vbase:x}[{vidx}]"
    lib = "OpenH264" if ("WelsEnc" in rtti or "WelsVP" in rtti) else "libc++abi"
    detail = f"{lib} RTTI={rtti} (ti=0x{tiva:x}, vtable=0x{vbase:x}[{vidx}]); {role}"
    if len(cpp_hits) > 1:
        detail += f"; shared across {len(cpp_hits)} vtables"
    return ("na:other", "third-party", sym, "high", "观测", detail)


def verify_rows(rows: List[Dict[str, str]], ctx: BinaryContext) -> Dict[str, int]:
    errors: List[str] = []
    if len(rows) != len(FROZEN_E2_ADDRS):
        errors.append(f"Expected {len(FROZEN_E2_ADDRS)} rows, got {len(rows)}")

    seen_addrs: Set[int] = set()
    parsed: List[Tuple[int, Dict[str, str], bytes, List[capstone.CsInsn]]] = []
    by_bytes: Dict[str, List[int]] = collections.defaultdict(list)
    cpp_hits_by_va: Dict[int, List[Tuple[int, int, int, str]]] = {}
    rtti_names: Set[str] = set()

    for idx, row in enumerate(rows, 1):
        try:
            va = int(row["addr"], 16)
            sz = int(row["fde_size"])
        except ValueError:
            errors.append(f"Row {idx}: invalid addr/fde_size {row['addr']}/{row['fde_size']}")
            continue

        if va in seen_addrs:
            errors.append(f"Row {idx}: duplicate addr 0x{va:x}")
            continue
        seen_addrs.add(va)

        if va not in FROZEN_E2_SET:
            errors.append(f"Row {idx}: out-of-scope addr 0x{va:x} not in frozen E2 set")
            continue

        if va not in ctx.fdes:
            errors.append(f"Row {idx}: 0x{va:x} is not an .eh_frame FDE start")
            continue
        if not (ctx.text_lo <= va < ctx.text_hi):
            errors.append(f"Row {idx}: 0x{va:x} outside .text")
            continue
        actual_sz = ctx.fdes[va]
        if sz != actual_sz or not (9 <= actual_sz <= 16):
            errors.append(f"Row {idx}: 0x{va:x} fde_size={sz}, binary={actual_sz}")
            continue

        raw = ctx.elf.read(va, actual_sz)
        insns = list(ctx.md.disasm(raw, va))
        actual_shape = shape_of(insns)
        if row["insn_shape"] != actual_shape:
            errors.append(
                f"Row {idx} (0x{va:x}): insn_shape mismatch: TSV={row['insn_shape']!r} vs bin={actual_shape!r}"
            )
        by_bytes[raw.hex()].append(va)
        parsed.append((va, row, raw, insns))

        slots = ctx.target_to_slots.get(va, [])
        chits = [c for s in slots if (c := ctx.check_cpp_vtable(s))]
        if chits:
            cpp_hits_by_va[va] = chits
            for c in chits:
                rtti_names.add(c[3])

    missing_addrs = FROZEN_E2_SET - seen_addrs
    if missing_addrs:
        errors.append(
            f"Missing {len(missing_addrs)} frozen E2 addr(s): "
            f"{[hex(a) for a in sorted(missing_addrs)[:5]]}"
        )

    vas = [p[0] for p in parsed]
    if vas != sorted(vas):
        errors.append("Rows are not sorted ascending by addr")

    dup_list = sorted(
        [(h, addrs) for h, addrs in by_bytes.items() if len(addrs) > 1],
        key=lambda x: (-len(x[1]), x[1][0]),
    )
    expected_grp = {h: f"dup_{i:02d}" for i, (h, _) in enumerate(dup_list, 1)}
    if len(dup_list) != 11:
        errors.append(f"Expected 11 raw-byte dup groups, got {len(dup_list)}")

    demangle = ctx.demangle_batch(rtti_names)
    counts = collections.Counter()

    for va, row, raw, insns in parsed:
        want_grp = expected_grp.get(raw.hex(), "uniq")
        if row["raw_byte_group"] != want_grp:
            errors.append(
                f"0x{va:x}: raw_byte_group={row['raw_byte_group']!r}, expected {want_grp!r}"
            )

        verdict = row["verdict"]
        cls = row["proposed_cls"]
        sub = row["proposed_sub"]
        sym = row["concrete_symbol"]
        cert = row["inner_certainty"]
        grade = row["evidence_grade"]
        detail = row["evidence_detail"]

        if verdict not in VALID_VERDICTS:
            errors.append(f"0x{va:x}: invalid verdict {verdict!r}")
        if cls not in VALID_CLS:
            errors.append(f"0x{va:x}: invalid proposed_cls {cls!r}")
        if grade not in VALID_GRADES:
            errors.append(f"0x{va:x}: invalid evidence_grade {grade!r}")

        counts[f"verdict:{verdict}"] += 1
        counts[f"cls:{cls}"] += 1

        # 1. C++ RTTI vtable rows (138): deterministically derived from live binary + c++filt
        if va in cpp_hits_by_va:
            exp = derive_cpp_expected(va, insns, cpp_hits_by_va[va], demangle)
            got = (cls, sub, sym, cert, grade, detail)
            if verdict != "resolved" or got != exp:
                errors.append(
                    f"0x{va:x}: C++ RTTI row mismatch:\n    got={got!r}\n    exp={exp!r}"
                )
            continue

        # 2. Non-C++ rows (135): exact binary-anchored spec + live binary re-proof
        if va not in NON_CPP_SPECS:
            errors.append(f"0x{va:x}: missing non-C++ spec")
            continue
        exp = NON_CPP_SPECS[va]
        exp_verdict = "resolved" if exp[0] != "unknown" else "unknown"
        got = (cls, sub, sym, cert, grade, detail)
        if verdict != exp_verdict or got != exp:
            errors.append(
                f"0x{va:x}: row mismatch against binary-anchored spec:\n    got={got!r}\n    exp={exp!r}"
            )
            continue

        if verdict == "unknown":
            if cls != "unknown" or sub != "no-evidence" or grade not in ("推断", "未知"):
                errors.append(f"0x{va:x}: invalid unknown row fields")
            continue

        # Independent live binary verification for all 127 non-C++ resolved rows
        tgts = ctx.insn_targets(insns)
        slots = ctx.target_to_slots.get(va, [])

        if sub == "classdb:register":
            if len(tgts["reloc"]) < 2:
                errors.append(f"0x{va:x}: classdb:register missing 2 GOT reloc targets")
            else:
                m_src = re.search(r"(src/[a-z0-9_]+\.rs)", detail)
                if not m_src or not ctx.fn_contains_ascii(tgts["reloc"][0], m_src.group(1)):
                    errors.append(
                        f"0x{va:x}: classdb:register target 0x{tgts['reloc'][0]:x} lacks {m_src}"
                    )
                m_cls = re.search(r"::<([A-Za-z0-9_]+)>", sym)
                if ctx.mac_reg_syms and m_cls:
                    cname = m_cls.group(1)
                    if not any(cname in s for s in ctx.mac_reg_syms):
                        errors.append(
                            f"0x{va:x}: macOS x86_64 missing register_user_methods_constants for {cname}"
                        )
            continue

        if sub == "spec-any-type-id":
            if len(insns) != 4 or insns[1].mnemonic != "movups" or insns[2].mnemonic != "movups":
                errors.append(f"0x{va:x}: spec-any-type-id shape mismatch")
                continue
            m_tid = re.search(r"TypeId@(0x[0-9a-f]+)", detail)
            if not m_tid:
                errors.append(f"0x{va:x}: missing TypeId@0x...")
                continue
            want_tid_va = int(m_tid.group(1), 16)
            actual_tid_va = tgts["rip"][0] if tgts["rip"] else None
            if actual_tid_va != want_tid_va or not (ctx.ro_lo <= want_tid_va < ctx.ro_hi):
                errors.append(f"0x{va:x}: TypeId rodata VA mismatch")
            if not slots:
                errors.append(f"0x{va:x}: spec-any-type-id has no .rela.dyn slot")
            m_gw = re.search(r"graphwarrust::[a-z0-9_]+::([A-Za-z0-9_]+)", sym)
            m_ref = re.search(r"ref by (0x[0-9a-f]+)", detail)
            if m_gw and m_ref:
                if not ctx.fn_contains_ascii(int(m_ref.group(1), 16), m_gw.group(1)):
                    errors.append(f"0x{va:x}: vtable caller lacks class string {m_gw.group(1)}")
            continue

        # Live target/slot/PLT/RTTI/anchor checks for Groups D, E, F
        all_tgts = set(tgts["direct"]) | set(tgts["reloc"])
        for s_hex, t_hex in re.findall(r"\*\[(0x[0-9a-f]+)\]->(0x[0-9a-f]+)", detail):
            s_va, t_va = int(s_hex, 16), int(t_hex, 16)
            if s_va not in tgts["rip"] or ctx.slot_to_target.get(s_va) != t_va:
                errors.append(f"0x{va:x}: *{s_hex}->{t_hex} mismatch in binary")
        m_dir = re.search(r"\b(?:jmp|jne|calling) (0x[0-9a-f]+)", detail)
        if m_dir and int(m_dir.group(1), 16) not in all_tgts:
            errors.append(f"0x{va:x}: direct target {m_dir.group(1)} not in binary")
        m_plt = re.search(r"\b(memset|free)@plt", detail)
        if m_plt and not any(ctx.plt_to_sym.get(t) == m_plt.group(1) for t in tgts["direct"]):
            errors.append(f"0x{va:x}: PLT {m_plt.group(1)} mismatch")
        if "St9bad_alloc" in detail and 0x9B9FE8 not in tgts["rip"]:
            errors.append(f"0x{va:x}: St9bad_alloc vtable 0x9b9fe8 not referenced")
        m_sl = re.search(r"\bslot (0x[0-9a-f]+)", detail)
        if m_sl and int(m_sl.group(1), 16) not in slots:
            errors.append(f"0x{va:x}: slot {m_sl.group(1)} does not point to 0x{va:x}")
        # Spot-bind Duration (0x508f70) and Backtrace drop (0x4da680)
        if va == 0x508F70:
            if ctx.elf.read(0x2AD5DF, 3) != b"mss":
                errors.append("0x508f70: Duration s/ms rodata @0x2ad5df mismatch")
        if va == 0x4DA680:
            call_bytes = ctx.elf.read(0x4B9514, 5)
            if not call_bytes or call_bytes[0] != 0xE8:
                errors.append("0x4da680: expected call at 0x4b9514 in 0x4b9490")
            else:
                rel = struct.unpack_from("<i", call_bytes, 1)[0]
                if 0x4B9514 + 5 + rel != 0x4DA680:
                    errors.append("0x4da680: call at 0x4b9514 does not target 0x4da680")

    if errors:
        preview = "\n  ".join(errors[:15])
        raise VerificationError(f"{len(errors)} verification error(s):\n  {preview}")

    return dict(counts)


def run_negative_tests(rows: List[Dict[str, str]], ctx: BinaryContext) -> None:
    by_addr = {r["addr"]: i for i, r in enumerate(rows)}

    def expect_fail(name: str, mutated: List[Dict[str, str]]) -> None:
        try:
            verify_rows(mutated, ctx)
        except VerificationError:
            return
        raise VerificationError(f"Negative test FAILED (unexpectedly passed): {name}")

    # Neg 1: Out-of-scope 9B FDE substitution (0x43adf0 replacing 0x418b00, sorted)
    m1 = copy.deepcopy(rows)
    r_sub = copy.deepcopy(m1[by_addr["0x418b00"]])
    r_sub["addr"] = "0x43adf0"
    m1[by_addr["0x418b00"]] = r_sub
    m1.sort(key=lambda r: int(r["addr"], 16))
    expect_fail("out_of_scope_addr_0x43adf0", m1)

    # Neg 2: concrete_symbol-only swap on classdb:register (0x40e630 <-> 0x40e650)
    m2 = copy.deepcopy(rows)
    i1, i2 = by_addr["0x40e630"], by_addr["0x40e650"]
    m2[i1]["concrete_symbol"], m2[i2]["concrete_symbol"] = (
        m2[i2]["concrete_symbol"],
        m2[i1]["concrete_symbol"],
    )
    expect_fail("sym_only_swap_classdb_register", m2)

    # Neg 3: concrete_symbol-only swap on C++ RTTI (0x6f3e30 <-> 0x6f3e40)
    m3 = copy.deepcopy(rows)
    i1, i2 = by_addr["0x6f3e30"], by_addr["0x6f3e40"]
    m3[i1]["concrete_symbol"], m3[i2]["concrete_symbol"] = (
        m3[i2]["concrete_symbol"],
        m3[i1]["concrete_symbol"],
    )
    expect_fail("sym_only_swap_cpp_rtti", m3)

    # Neg 4: concrete_symbol-only swap on std:io (0x8613b0 <-> 0x8613c0)
    m4 = copy.deepcopy(rows)
    i1, i2 = by_addr["0x8613b0"], by_addr["0x8613c0"]
    m4[i1]["concrete_symbol"], m4[i2]["concrete_symbol"] = (
        m4[i2]["concrete_symbol"],
        m4[i1]["concrete_symbol"],
    )
    expect_fail("sym_only_swap_std_io", m4)

    # Neg 5: concrete_symbol-only swap on spec-fmt (0x3e6130 <-> 0x43ad20)
    m5 = copy.deepcopy(rows)
    i1, i2 = by_addr["0x3e6130"], by_addr["0x43ad20"]
    m5[i1]["concrete_symbol"], m5[i2]["concrete_symbol"] = (
        m5[i2]["concrete_symbol"],
        m5[i1]["concrete_symbol"],
    )
    expect_fail("sym_only_swap_spec_fmt", m5)

    # Neg 6: Raw-byte-IDENTICAL TypeId swap (0x3b6790 <-> 0x3b67a0)
    m6 = copy.deepcopy(rows)
    i1, i2 = by_addr["0x3b6790"], by_addr["0x3b67a0"]
    for k in ("concrete_symbol", "evidence_detail"):
        m6[i1][k], m6[i2][k] = m6[i2][k], m6[i1][k]
    expect_fail("raw_byte_identical_typeid_swap", m6)

    # Neg 7: Bogus concrete_symbol on 0x4da680
    m7 = copy.deepcopy(rows)
    m7[by_addr["0x4da680"]]["concrete_symbol"] = "completely::bogus::Symbol"
    expect_fail("bogus_sym_0x4da680", m7)

    # Neg 8: Bogus concrete_symbol on C++ RTTI 0x94bb60
    m8 = copy.deepcopy(rows)
    m8[by_addr["0x94bb60"]]["concrete_symbol"] = "completely::bogus::Symbol"
    expect_fail("bogus_sym_cpp_0x94bb60", m8)

    # Neg 9: evidence_detail-only swap (0x3e6130 <-> 0x43ad20)
    m9 = copy.deepcopy(rows)
    i1, i2 = by_addr["0x3e6130"], by_addr["0x43ad20"]
    m9[i1]["evidence_detail"], m9[i2]["evidence_detail"] = (
        m9[i2]["evidence_detail"],
        m9[i1]["evidence_detail"],
    )
    expect_fail("evidence_detail_only_swap", m9)

    # Neg 10: Bogus evidence_detail on 0x4da680
    m10 = copy.deepcopy(rows)
    m10[by_addr["0x4da680"]]["evidence_detail"] = "COMPLETELY_BOGUS_EVIDENCE_12345"
    expect_fail("bogus_evidence_detail_0x4da680", m10)

    # Neg 11: Promote unknown row to resolved
    m11 = copy.deepcopy(rows)
    u_idx = next(i for i, r in enumerate(rows) if r["verdict"] == "unknown")
    m11[u_idx]["verdict"] = "resolved"
    m11[u_idx]["proposed_cls"] = "na:other"
    m11[u_idx]["concrete_symbol"] = "fake::symbol"
    expect_fail("unknown_promotion", m11)

    # Neg 12: Corrupt fde_size
    m12 = copy.deepcopy(rows)
    m12[0]["fde_size"] = "15" if m12[0]["fde_size"] != "15" else "14"
    expect_fail("corrupt_fde_size", m12)

    # Neg 13: Corrupt raw_byte_group
    m13 = copy.deepcopy(rows)
    m13[by_addr["0x3b6790"]]["raw_byte_group"] = "uniq"
    expect_fail("corrupt_raw_byte_group", m13)

    # Neg 14: Corrupt inner_certainty
    m14 = copy.deepcopy(rows)
    m14[by_addr["0x508f70"]]["inner_certainty"] = "low"
    expect_fail("corrupt_inner_certainty", m14)


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify Campaign v2 Task E2 fixture.")
    ap.add_argument("--check", action="store_true", help="Run full verification + negative tests")
    ap.add_argument("--tsv", type=Path, default=TSV_PATH, help="Path to v2_task_e2_short.tsv")
    args = ap.parse_args()

    if not args.check:
        ap.print_help()
        return 0

    try:
        ref_dir = find_reference_dir()
        ctx = BinaryContext(ref_dir)
        rows = load_tsv(args.tsv)
        counts = verify_rows(rows, ctx)
        run_negative_tests(rows, ctx)
    except VerificationError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    print(
        f"PASS: verified {len(rows)} E2 rows "
        f"(resolved={counts.get('verdict:resolved', 0)}, "
        f"unknown={counts.get('verdict:unknown', 0)}; "
        f"na:other={counts.get('cls:na:other', 0)}, "
        f"na:std-mono={counts.get('cls:na:std-mono', 0)}, "
        f"na:gdext-glue={counts.get('cls:na:gdext-glue', 0)}, "
        f"unknown={counts.get('cls:unknown', 0)}) "
        f"+ 14 negative tests passed."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
