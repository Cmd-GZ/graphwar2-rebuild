#!/usr/bin/env python3
"""Audit C-38 (TurnHolder / Option<u32> timer field) across all 41 release slices
and 10 iOS slices, plus compiler-verified bounded-equivalence and negative controls.

Read-only on reference images. Never interprets an inactive timer payload as a
valid Rust value.
"""

import argparse
from collections import defaultdict
from hashlib import sha256
from itertools import permutations
import os
from pathlib import Path
import re
from struct import iter_unpack, pack, unpack, unpack_from
import subprocess
import tempfile

import capstone as cs

from linux_oracle import REF_DIR

os.environ.setdefault("COVERAGE_MATRIX_UPSTREAM", str(REF_DIR / "upstream"))

from addr_probe import Ctx
from desktop_history import RUST, release_path, releases
from desktop_history_vm import file_slots
from desktop_methods import mac_inputs
import ios_history_names as ios
from module_container_oracle import ANDROID as ANDROID_SHA256
from turn_audit_checks import EXPECTED_LOCS, EXPECTED_REFS, check_refs, constructor_tail, expect_rejection
from turn_inline_locations import find_refs, slotmap
from v3_gap_b6_backend_drop import Elf, parse_elf_eh_frame
from windows_pe_check import PE

HIST_BASE = REF_DIR / "steam/history"
LINUX = REF_DIR / "game/libgraphwarrust.so"
ANDROID = REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"


def _require(cond, msg=""):
    if not cond:
        raise AssertionError(msg)


def demangle_rust(raw_names):
    if not raw_names:
        return []
    out = subprocess.check_output(["c++filt"], input="\n".join(raw_names) + "\n", text=True)
    return [
        line.replace("$LT$", "<")
        .replace("$GT$", ">")
        .replace("$LP$", "(")
        .replace("$RP$", ")")
        .replace("$C$", ",")
        .replace("$u20$", " ")
        .replace("$u7b$", "{")
        .replace("$u7d$", "}")
        .replace("..", "::")
        for line in out.splitlines()
    ]


def strip_hash(s):
    s = re.sub(r"\s*\(\.llvm\.\d+\)$", "", s)
    s = re.sub(r"\.llvm\.\d+$", "", s)
    return re.sub(r"::h[0-9a-f]{16}$", "", s)


def read_elf_syms(path):
    out = subprocess.check_output(["nm", "-a", "--defined-only", str(path)], text=True)
    syms = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            syms.append((int(parts[0], 16), parts[1], parts[2]))
    return syms


def parse_macho_syms(blob):
    ncmds = unpack_from("<I", blob, 16)[0]
    pos = 32
    symtab = None
    for _ in range(ncmds):
        cmd, size = unpack_from("<II", blob, pos)
        if cmd == 2:
            symtab = unpack_from("<4I", blob, pos + 8)
        pos += size
    symoff, nsyms, stroff, strsize = symtab
    raw = []
    for i in range(nsyms):
        n_strx, n_type, _, _, n_value = unpack_from("<IBBHQ", blob, symoff + i * 16)
        if 0 < n_strx < strsize:
            end = blob.index(b"\0", stroff + n_strx, stroff + strsize)
            raw.append((n_value, n_type, blob[stroff + n_strx : end].decode("latin1")))
    return raw


def scan_symbol_slice(label, raw_list, is_v0, state):
    state["slices_scanned"] += 1
    cand = [
        (a, r)
        for a, _, r in raw_list
        if (
            "graphwar_turn_manager" in r
            or "TurnHolder" in r
            or ("Vec" in r and ("usize" in r or "j" in r) and ("u32" in r or "m" in r))
        )
    ]
    clean = [r[1:] if r.startswith("__") else r for _, r in cand]
    dem = demangle_rust(clean)
    for (_, raw), d in zip(cand, dem):
        dn = strip_hash(d)
        dn_nodis = re.sub(r"\[[0-9a-f]{1,16}\]", "", dn)
        ns = dn_nodis.replace(" ", "")
        if "(alloc::vec::Vec<u32>,usize)" in ns or "(usize,alloc::vec::Vec<u32>)" in ns:
            state["tuple_hits"] += 1
        if "graphwar_turn_manager" not in d:
            continue
        for ident in re.findall(r"graphwar_turn_manager::(\w+)", d):
            state["turn_types"][ident].add(label)
        if dn_nodis == "core::ptr::drop_in_place<graphwarrust::graphwar_turn_manager::TurnHolder>":
            state["turn_holder_drop"].add(label)
        if "RawTable<(u32,graphwarrust::graphwar_turn_manager::TurnHolder)>" in ns:
            state["raw_table_holder"].add(label)
        if "Option<" in d:
            state["option_in_turn"].add((label, dn_nodis))
        if "fmt::Debug" in d:
            state["debug_turn_types"].add(dn_nodis)
        if "any::Any>::type_id" in d:
            state["typeid_turn_types"].add(dn_nodis)
        if is_v0:
            m = re.match(
                r"^_?_RNv(M(?:s[0-9a-zA-Z]*_)?)NtCs[0-9a-zA-Z]+_12graphwarrust21graphwar_turn_managerNtB[0-9a-zA-Z]*_(\d+)([A-Za-z0-9_]+)",
                raw,
            )
            if m:
                owner_len = int(m[2])
                owner = m[3][:owner_len]
                if owner == "GraphwarTurnData":
                    state["v0_data_marks"][m[1]].add(label)
                elif owner == "GraphwarTurnManager":
                    state["v0_mgr_marks"][m[1]].add(label)
            ms = re.search(r"21graphwar_turn_manager(s[0-9a-zA-Z]*_)?1__NtB[0-9a-zA-Z]*_8TurnMode", raw)
            if ms:
                state["v0_serde_const_marks"][ms[1] or "0"].add(label)


def new_symbol_state():
    return {
        "tuple_hits": 0,
        "turn_holder_drop": set(),
        "raw_table_holder": set(),
        "turn_types": defaultdict(set),
        "v0_data_marks": defaultdict(set),
        "v0_mgr_marks": defaultdict(set),
        "v0_serde_const_marks": defaultdict(set),
        "debug_turn_types": set(),
        "typeid_turn_types": set(),
        "option_in_turn": set(),
        "slices_scanned": 0,
    }


def audit_45_symbol_slices():
    """Audit all 35 symbol-bearing desktop/Android slices + 10 iOS slices = 45."""
    rows = releases()
    st = new_symbol_state()

    for tag, row in rows.items():
        path = release_path(row, RUST, base=HIST_BASE)
        data = path.read_bytes()
        _require(sha256(data).hexdigest() == row["rust_sha256"], tag)
        v = int(row["project_version"].split(".")[-1])
        if row["os"] == "macos":
            for arch, blob in mac_inputs(data, tag).items():
                scan_symbol_slice(f"{tag}/{arch}", parse_macho_syms(blob), is_v0=(v >= 53), state=st)
        elif row["os"] == "windows":
            scan_symbol_slice(tag, read_elf_syms(path), is_v0=False, state=st)
        elif v < 53:
            scan_symbol_slice(tag, read_elf_syms(path), is_v0=False, state=st)

    _require(sha256(ANDROID.read_bytes()).hexdigest() == ANDROID_SHA256, "Android image")
    scan_symbol_slice("a60/arm64", read_elf_syms(ANDROID), is_v0=False, state=st)
    for v in sorted(ios.HEAD):
        # Validate the framework header and retain only the public symbol metadata.
        blob, _ = ios.metadata(v)
        scan_symbol_slice(f"i{v}/arm64", parse_macho_syms(blob), is_v0=(v >= 54), state=st)

    _require(st["slices_scanned"] == 45, st["slices_scanned"])
    _require(st["tuple_hits"] == 0, st["tuple_hits"])
    _require(not st["option_in_turn"], st["option_in_turn"])
    _require(set(st["turn_types"]) == {"GraphwarTurnData", "GraphwarTurnManager", "TurnHolder", "TurnMode", "_"}, set(st["turn_types"]))
    _require(all(len(st["turn_types"][k]) == 45 for k in ("GraphwarTurnData", "GraphwarTurnManager", "TurnHolder", "TurnMode")), st["turn_types"])
    _require(len(st["turn_holder_drop"]) == 10 and all(t.startswith("w") for t in st["turn_holder_drop"]), st["turn_holder_drop"])
    _require(len(st["raw_table_holder"]) == 45, len(st["raw_table_holder"]))
    _require(set(st["v0_data_marks"]) == {"M"} and len(st["v0_data_marks"]["M"]) == 16, st["v0_data_marks"])
    _require(set(st["v0_mgr_marks"]) == {"Ms_"} and len(st["v0_mgr_marks"]["Ms_"]) == 16, st["v0_mgr_marks"])
    _require(set(st["v0_serde_const_marks"]) == {"s_"} and len(st["v0_serde_const_marks"]["s_"]) == 16, st["v0_serde_const_marks"])
    _require(st["debug_turn_types"] == {
        "<graphwarrust::graphwar_turn_manager::TurnMode as core::fmt::Debug>::fmt",
        "<std::sync::poison::PoisonError<std::sync::poison::mutex::MutexGuard<graphwarrust::graphwar_turn_manager::GraphwarTurnData>> as core::fmt::Debug>::fmt",
    }, st["debug_turn_types"])
    _require(st["typeid_turn_types"] == {
        "<core::cell::RefCell<graphwarrust::graphwar_turn_manager::GraphwarTurnManager> as core::any::Any>::type_id",
    }, st["typeid_turn_types"])
    print(
        "PASS 45 symbol-bearing slices (35 desktop/Android + 10 iOS): 0 tuple hits, "
        "10/10 Win drop_in_place<TurnHolder>, 45/45 RawTable<TurnHolder>, "
        "16/16 v0 ordinals M/Ms_/s_1__, 0 Debug/Any leaks on TurnData/TurnHolder"
    )


def linux_source_references(path, file):
    ctx = Ctx(path)
    text = ctx.elf.sec(".text")
    base = text["addr"]
    raw = ctx.read(base, text["size"])
    loc = {
        k: unpack_from("<II", ctx.read(k + 16, 8), 0)
        for k, v in ctx.rel.items()
        if ctx.read(v, len(file)) == file
        and ctx.read(k + 8, 8) == pack("<Q", len(file))
    }
    hits = {}
    for match in re.finditer(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", raw):
        pc = base + match.start()
        dst = pc + 7 + unpack_from("<i", raw, match.end())[0]
        if dst in loc:
            hits.setdefault(ctx.owner(pc), []).append(loc[dst])
    return hits


def verify_poison_vtable(elf):
    rels = elf.relative_relocs()
    sec = elf.sec(".eh_frame")
    fdes = parse_elf_eh_frame(elf.data, sec["offset"], sec["size"], sec["addr"])
    md = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md.detail = True
    a, b, _ = fdes[0x463DA0]
    vts = {
        ins.address + ins.size + ins.operands[1].mem.disp
        for ins in md.disasm(elf.read(a, b - a), a)
        if ins.mnemonic == "lea" and ins.op_str.startswith("rcx, [rip")
        and (ins.address + ins.size + ins.operands[1].mem.disp) in rels
    }
    _require(vts == {0x95A090}, vts)
    _require(rels[0x95A090] == 0x47D4D0, hex(rels[0x95A090]))
    _require(unpack("<QQ", elf.read(0x95A098, 16)) == (16, 8), "unexpected vtable size/align")
    fmt_fn = rels[0x95A0A8]
    fa, fb, _ = fdes[fmt_fn]
    _require((fmt_fn, fb - fa) == (0x43D8C0, 44), (hex(fmt_fn), fb - fa))
    fmt_ins = list(md.disasm(elf.read(fa, fb - fa), fa))
    leas = [i for i in fmt_ins if i.mnemonic == "lea"]
    _require(len(leas) == 1, len(leas))
    lit_addr = leas[0].address + leas[0].size + leas[0].operands[1].mem.disp
    _require(elf.read(lit_addr, 11) == b"PoisonError", elf.read(lit_addr, 11))
    return lit_addr


def audit_poison_vtable_and_41_locations():
    # 1. Linux 2.0.60 PoisonError Debug vtable formats only literal "PoisonError"
    _require(sha256(LINUX.read_bytes()).hexdigest() == releases()["l60"]["rust_sha256"], "Linux image")
    e = Elf(str(LINUX))
    verify_poison_vtable(e)

    # 2. Exact 45-location / 46-ref invariant across ALL 41 release slices
    rows = releases()
    checked = 0
    for tag in sorted(k for k in rows if k.startswith("l")):
        by_fn = linux_source_references(release_path(rows[tag], RUST, base=HIST_BASE), b"src/graphwar_turn_manager.rs")
        _require(sorted(lc for lcs in by_fn.values() for lc in lcs) == EXPECTED_REFS, tag)
        checked += 1
    for tag in sorted(k for k in rows if k.startswith("w")):
        pe = PE(release_path(rows[tag], RUST, base=HIST_BASE))
        src = [(pe.image_base + s["vaddr"], pe.data[s["rawptr"] : s["rawptr"] + s["rawsize"]]) for s in pe.sections]
        slots = slotmap(src, {})
        refs = find_refs(False, src[0], slots)
        check_refs(tag, slots, refs)
        checked += 1
    for tag in sorted(k for k in rows if k.startswith("m")):
        data = release_path(rows[tag], RUST, base=HIST_BASE).read_bytes()
        for arch, blob in mac_inputs(data, tag).items():
            ncmds = unpack_from("<I", blob, 16)[0]
            pos = 32
            src, text = [], None
            for _ in range(ncmds):
                cmd, size = unpack_from("<II", blob, pos)
                if cmd == 0x19:
                    va, _, fo, sz = unpack_from("<4Q", blob, pos + 24)
                    src.append((va, blob[fo : fo + sz]))
                    for s in range(unpack_from("<I", blob, pos + 64)[0]):
                        off = pos + 72 + 80 * s
                        if blob[off : off + 7] == b"__text\0":
                            tva, tsz, tfo = unpack_from("<QQI", blob, off + 32)
                            text = (tva, blob[tfo : tfo + tsz])
                pos += size
            slots = slotmap(src, {})
            if not slots:
                listing = subprocess.check_output(
                    ["llvm-objdump", "--macho", "--dyld-info", "--rebase", "-"], input=blob
                ).decode()
                rc = {k: v[1] for k, v in file_slots(listing).items() if v is not None}
                slots = slotmap(src, rc)
            refs = find_refs(arch == "arm64", text, slots)
            check_refs((tag, arch), slots, refs)
            checked += 1
    d = ANDROID.read_bytes()
    sh = unpack_from("<Q", d, 40)[0]
    size, n, ss = unpack_from("<HHH", d, 58)
    secs = [unpack_from("<II4Q", d, sh + size * i) for i in range(n)]
    strs = secs[ss][4]
    sec_map = {d[strs + x[0] : d.index(0, strs + x[0])].decode(): x for x in secs}
    _, ro, rsz = sec_map[".rela.dyn"][3:]
    rc = {ra: rx for ra, rr, rx in iter_unpack("<QQq", d[ro : ro + rsz]) if rr & 0xFFFFFFFF == 1027}
    src = [(sa, d[so : so + ssz]) for _, typ, flags, sa, so, ssz in secs if flags & 2 and typ != 8 and ssz]
    ta, to, tsz = sec_map[".text"][3:]
    slots = slotmap(src, rc)
    refs = find_refs(True, (ta, d[to : to + tsz]), slots)
    check_refs("a60", slots, refs)
    checked += 1
    _require(checked == 41, checked)
    print("PASS PoisonError Debug vtable (0x95a090+24->0x43d8c0, literal-only) and 41/41 slices exact 45-location / 46-ref invariant")


def extract_asm_fn(asm, fn):
    m_alias = re.search(rf"^(?:{re.escape(fn)}\s*=\s*(\S+)|\.set\s+{re.escape(fn)},\s*(\S+))$", asm, re.M)
    if m_alias:
        return extract_asm_fn(asm, m_alias.group(1) or m_alias.group(2))
    m = re.search(
        rf"(?:^|\n){re.escape(fn)}:\n(.*?)(?=\n\t(?:\.seh_endproc|\.size\s+{re.escape(fn)}|\.(?:globl|def|section))|\Z)",
        asm,
        re.S,
    )
    _require(m is not None, fn)
    lines = [line.strip() for line in m.group(1).splitlines() if line.strip() and not line.strip().startswith(".")]
    return fn, lines


def run_compiler_proof():
    """Run rustc 1.96.0 24-permutation, TurnHolder order, enum equivalence, and v0 ordinal checks."""
    win_rustc = REF_DIR / "rust-1.96-windows/toolchain/bin/rustc"
    lin_rustc = REF_DIR / "rust-1.96-comparison/rustup/toolchains/1.96.0-x86_64-unknown-linux-gnu/bin/rustc"

    # 1. All 24 field declaration permutations of GraphwarTurnData::new on Win 1.96.0
    fields = {
        "rotation": "TurnHolder",
        "players": "HashMap<u32, TurnHolder>",
        "mode": "TurnMode",
        "deadline": "Option<u32>",
    }
    perms = list(permutations(["rotation", "players", "mode", "deadline"]))
    code = [
        '#![crate_type = "lib"]',
        "#![allow(dead_code)]",
        "use std::collections::HashMap;",
        "pub enum TurnMode { SequentialTurns = 0, SimultaneousTurns = 1 }",
        "pub struct TurnHolder { pub ids: Vec<u32>, pub current: usize }",
        "pub struct TurnHolderRev { pub current: usize, pub ids: Vec<u32> }",
    ]
    inits = "mode: TurnMode::SequentialTurns, rotation: TurnHolder { ids: Vec::new(), current: 0 }, players: HashMap::new(), deadline: None"
    for i, perm in enumerate(perms):
        decls = ", ".join(f"{f}: {fields[f]}" for f in perm)
        code.append(f"pub struct D{i} {{ {decls} }}")
        code.append(f"#[unsafe(no_mangle)] #[inline(never)] pub fn new_{i}() -> D{i} {{ D{i} {{ {inits} }} }}")
    code.append("pub struct D0Rev { rotation: TurnHolderRev, players: HashMap<u32, TurnHolderRev>, mode: TurnMode, deadline: Option<u32> }")
    code.append("#[unsafe(no_mangle)] #[inline(never)] pub fn new_0_rev() -> D0Rev { D0Rev { mode: TurnMode::SequentialTurns, rotation: TurnHolderRev { current: 0, ids: Vec::new() }, players: HashMap::new(), deadline: None } }")
    code.append("#[unsafe(no_mangle)] #[inline(never)] pub fn new_0_expr() -> D0 { D0 { deadline: None, players: HashMap::new(), mode: TurnMode::SequentialTurns, rotation: TurnHolder { ids: Vec::new(), current: 0 } } }")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "p24.rs"
        p.write_text("\n".join(code))
        subprocess.run(
            [str(win_rustc), "--target", "x86_64-pc-windows-gnu", "--edition=2024", "-Awarnings", "-O", "--emit=asm", str(p)],
            cwd=td, check=True,
        )
        asm = (Path(td) / "p24.s").read_text()
    matched = []
    for i, perm in enumerate(perms):
        _, lines = extract_asm_fn(asm, f"new_{i}")
        if constructor_tail(lines):
            matched.append(perm)
    _require(matched == [("rotation", "players", "mode", "deadline")], matched)
    _, base_lines = extract_asm_fn(asm, "new_0")
    _require(extract_asm_fn(asm, "new_0_rev")[1] == base_lines, "TurnHolderRev mismatch")
    _require(extract_asm_fn(asm, "new_0_expr")[1] == base_lines, "expr order mismatch")

    # 2. Equivalence class & negative controls on Linux 1.96.0
    t2 = r"""
#![crate_type = "lib"]
#![allow(dead_code)]
use std::collections::HashMap;
use std::num::NonZeroU32;
pub struct H1 { pub ids: Vec<u32>, pub current: usize }
pub struct H2 { pub current: usize, pub ids: Vec<u32> }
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
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "t2.rs"
        p.write_text(t2)
        subprocess.run(
            [str(lin_rustc), "--edition=2024", "-Awarnings", "-O", "--emit=asm,llvm-ir", str(p)],
            cwd=td, check=True,
        )
        ll = (Path(td) / "t2.ll").read_text()
        asm = (Path(td) / "t2.s").read_text()
    _require('c"`````X`"' in ll, "Option<NonZeroU32> must be 88B (X), others 96B (`)")
    io = extract_asm_fn(asm, "init_opt")[1]
    _require(extract_asm_fn(asm, "init_custom")[1] == io, "CustomOpt init mismatch")
    _require(extract_asm_fn(asm, "init_reprc")[1] == io, "CustomReprC init mismatch")
    _require(extract_asm_fn(asm, "init_rev")[1] != io, "CustomRev negative failed")
    _require(extract_asm_fn(asm, "init_repru8")[1] != io, "CustomReprU8 init negative failed")
    _require(extract_asm_fn(asm, "init_bool")[1] != io, "PairBoolU32 negative failed")
    ro = extract_asm_fn(asm, "read_opt")[1]
    _require(extract_asm_fn(asm, "read_custom")[1] == ro, "CustomOpt read mismatch")
    _require(extract_asm_fn(asm, "read_reprc")[1] == ro, "CustomReprC read mismatch")
    _require(extract_asm_fn(asm, "read_repru8")[1] != ro, "CustomReprU8 read negative failed")

    # 3. v0 inherent impl ordinal negative controls
    # A macro-expanded impl before the managers need not move the explicit blocks.
    macro_impl = "macro_rules! extra { () => { impl C { fn f(self)->bool{true} } } } extra!();"
    for tag, pre_data, mid, want in [
        ("clean", "", "", ("M", "Ms_")),
        ("macro", macro_impl, "", ("M", "Ms_")),
        ("pre_custom", "impl C { #[inline(always)] fn f(self)->bool{true} }", "", ("Ms_", "Ms0_")),
        ("mid_custom", "", "impl C { #[inline(always)] fn f(self)->bool{true} }", ("M", "Ms0_")),
    ]:
        src = f"""
#![crate_type = "rlib"]
#![allow(dead_code)]
pub enum C {{ A, B(u32) }}
pub struct D(usize);
{pre_data}
impl D {{ #[inline(never)] pub fn g(&self) -> usize {{ self.0 }} }}
{mid}
pub struct M(D);
impl M {{ #[inline(never)] pub fn n(&self) -> usize {{ self.0.g() }} }}
"""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "v0.rs"
            p.write_text(src)
            rlib = Path(td) / "libv0.rlib"
            subprocess.run(
                [str(lin_rustc), "--edition=2024", "-Awarnings", "-O", "-Csymbol-mangling-version=v0", "-o", str(rlib), str(p)],
                check=True,
            )
            nm = subprocess.check_output(["nm", "--defined-only", str(rlib)], text=True, stderr=subprocess.DEVNULL)
            got = {}
            for line in nm.splitlines():
                ps = line.split()
                if len(ps) == 3 and ("1g" in ps[2] or "1n" in ps[2]):
                    m = re.match(r"_RNv(M(?:s[0-9a-zA-Z]*_)?)Cs[0-9a-zA-Z]+_2v0NtB[0-9a-zA-Z]*_1([DM])1([gn])$", ps[2])
                    if m:
                        got[m[2]] = m[1]
            _require((got["D"], got["M"]) == want, (tag, got, want))
    print(
        "PASS compiler bounded-equivalence proof: 1/24 field perm (rotation,players,mode,deadline), "
        "Option<u32>/CustomOpt/repr(C) init and read match, 5 negative controls rejected "
        "(CustomRev, repr(u8), NonZeroU32, PairBoolU32, explicit same-level impl v0 shift), macro control preserved"
    )


def run_negatives():
    """Run 5 functional scanner/binary-mutation negative controls through real checkers."""
    # Negative 1a & 1b: real legacy AND v0 (Vec<u32>, usize) tuple symbols fed to scan_symbol_slice
    st1 = new_symbol_state()
    scan_symbol_slice(
        "neg_tuple_legacy",
        [(0x1000, "T", "_ZN4core3ptr46drop_in_place$LT$$LP$alloc..vec..Vec$LT$u32$GT$$C$usize$RP$$GT$17h0000000000000000E")],
        is_v0=False,
        state=st1,
    )
    _require(st1["tuple_hits"] == 1, ("legacy tuple missed", st1["tuple_hits"]))
    scan_symbol_slice(
        "neg_tuple_v0",
        [(0x1010, "T", "_RINvMsa_NtCs2Ebf2NpER5L_9hashbrown3rawNtB6_13RawTableInner13drop_elementsTmTINtNtCsgW8esjfipvk_5alloc3vec3VecmEjEEECs246T57ck8U0_1t")],
        is_v0=True,
        state=st1,
    )
    _require(st1["tuple_hits"] == 2, ("v0 tuple missed", st1["tuple_hits"]))

    # Negative 2: synthetic v0 ordinal shift Ms0_ on GraphwarTurnManager fed to scan_symbol_slice
    st2 = new_symbol_state()
    scan_symbol_slice(
        "neg_v0",
        [(0x2000, "T", "_RNvMs0_NtCs1234567890ab_12graphwarrust21graphwar_turn_managerNtB4_19GraphwarTurnManager9next_turn")],
        is_v0=True,
        state=st2,
    )
    _require(set(st2["v0_mgr_marks"]) == {"Ms0_"} and set(st2["v0_mgr_marks"]) != {"Ms_"}, st2["v0_mgr_marks"])

    # Negative 3: mutated PoisonError literal in Linux 2.0.60 ELF image rejected by verify_poison_vtable
    e = Elf(str(LINUX))
    lit_addr = verify_poison_vtable(e)
    mut = bytearray(e.data)
    ro = e.sec(".rodata")
    off = ro["offset"] + (lit_addr - ro["addr"])
    _require(mut[off : off + 11] == b"PoisonError", mut[off : off + 11])
    mut[off : off + 11] = b"TurnDataErr"
    e.data = bytes(mut)
    expect_rejection(b"TurnDataErr", verify_poison_vtable, e)

    # Negative 4: mutated Location column byte in Linux 2.0.60 image rejected by linux_source_references
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "mut.so"
        raw = bytearray(LINUX.read_bytes())
        # Corrupt (80, 75) -> (80, 74) in .data.rel.ro
        needle = pack("<QII", len(b"src/graphwar_turn_manager.rs"), 80, 75)
        idx = raw.index(needle)
        raw[idx : idx + 16] = pack("<QII", len(b"src/graphwar_turn_manager.rs"), 80, 74)
        p.write_bytes(raw)
        by_fn = linux_source_references(p, b"src/graphwar_turn_manager.rs")
        locs = tuple(sorted({lc for lcs in by_fn.values() for lc in lcs}))
        _require((80, 74) in locs and locs != EXPECTED_LOCS, "failed to detect mutated panic Location")

    print("PASS 5 functional negative controls (legacy & v0 tuple symbols, v0 Ms0_ shift, PoisonError vtable tamper, Location byte tamper)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--compiler-proof", action="store_true")
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O (dependencies use assertions)")
    audit_45_symbol_slices()
    audit_poison_vtable_and_41_locations()
    if args.compiler_proof:
        run_compiler_proof()
    if args.negative:
        run_negatives()


if __name__ == "__main__":
    main()
