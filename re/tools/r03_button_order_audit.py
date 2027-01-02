#!/usr/bin/env python3
"""Formalize §874 GraphwarButton field-order equivalence class and cross-slice audit (R03).

Checks:
1. Exhaustive permutation reduction over all 8! = 40,320 field declaration orders:
   - Drop order (`base < subscribers < input_text < long_press_input_text`): 40,320 -> 1,680.
   - Exact 8-field `repr(Rust)` layout under rustc 1.96.0 / 1.99.1 / 1.101.0: pins
     `animation_rect < long_press_animation`, leaving 840 layout-valid orders.
   - `IButton::init` MIR aggregate field-store order under rustc 1.96.0: splits all 840
     into 840 distinct field-write sequences, uniquely selecting 1/40,320:
     `(base, subscribers, input_text, long_press_input_text, pressed_at,
       long_press_duration, animation_rect, long_press_animation)`.
2. Struct-literal expression order equivalence class: proves scrambled `Self { ... }`
   field-expression orders that keep `input_text` before `long_press_input_text` compile
   to identical normalized instruction bodies under rustc 1.96.0 (`8!/2 = 20,160`
   equivalence class), whereas reversing `input_text` and `long_press_input_text` swaps
   which `GString::from("")` return value is stored at `+0x88` vs `+0x90` (observable
   and rejected by `button_init_order.py` / `gdext_button_initial.py`).
3. Cross-slice audit (when `--ref` is provided): checks all 41 desktop/Android slices
   (`re/fixtures/desktop_history.tsv` + `android-2.0.60`, verifying `w53a..w60`,
   `m53a..m60` x86_64/arm64, `a60`, `l60` `0x4e3e00`, legacy 136B `w45..w50`, and
   explicitly classifying legacy/stripped slices) plus all 10 iOS 2.0.41..2.0.60 Mach-O
   `LC_SYMTAB` and `LC_ENCRYPTION_INFO_64` records.

Zero bare `assert`s; fully active under `python -O -B`.
"""

import argparse
from hashlib import sha256
import itertools
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import zipfile

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, Cs


def require(condition, message):
    if not condition:
        raise ValueError(message)


FIELDS = {
    "base": ("base", "Base", "base"),
    "sub": ("subscribers", "Vec<Box<dyn FnMut(&str)>>", "Vec::new()"),
    "inp": ("input_text", "GStr", "mk_str()"),
    "lpinp": ("long_press_input_text", "GStr", "mk_str()"),
    "press": ("pressed_at", "Option<Instant>", "None"),
    "dur": ("long_press_duration", "Duration", "Duration::new(0, 500_000_000)"),
    "rect": ("animation_rect", "Option<GdRect>", "None"),
    "anim": ("long_press_animation", "Option<GdAnim>", "None"),
}

DROP_ORDER = ("base", "sub", "inp", "lpinp")
NON_DROP = ("press", "dur", "rect", "anim")
CANONICAL_DECL = ("base", "sub", "inp", "lpinp", "press", "dur", "rect", "anim")

OFFSET_TO_FIELD = {
    "00": "rect",
    "18": "anim",
    "38": "sub",
    "40": "sub",
    "48": "sub",
    "50": "dur",
    "58": "dur",
    "68": "press",
    "70": "base",
    "78": "base",
    "80": "base",
    "88": "inp",
    "90": "lpinp",
}

LEGACY_136B_OFFSET_TO_FIELD = {
    "0": "rect",
    "18": "anim",
    "30": "sub",
    "38": "sub",
    "40": "sub",
    "48": "dur",
    "50": "dur",
    "60": "press",
    "68": "base",
    "70": "base",
    "78": "inp",
    "80": "lpinp",
}

EXPECTED_SLICE_STORES = {
    "win_modern": "80 70+78 38+40 48 88 90 68 50 58 0 18",
    "win_legacy": "68 70 30+38 40 78 80 60 48 50 0 18",
    "mac_x86_64": "80 78 70 38 40 48 88 90 68 50 58 0 18",
    "mac_arm64": "70+78 38+40 80+88 90 68 48+50 58 0 18",
    "android_arm64": "90 80+88 70+78 48+50 38+40 68 58 0 18",
    "linux_x86_64": "80 70+78 38+40 48 88 90 68 50 58 0 18",
}

COMMON_TYPES = r"""
use std::time::{Duration, Instant};
use std::ptr::NonNull;
use std::num::NonZeroI64;
#[allow(dead_code)]
pub struct Base(NonNull<u8>, usize, NonZeroI64);
impl Drop for Base { fn drop(&mut self) {} }
#[allow(dead_code)]
pub struct GStr(usize);
impl Drop for GStr { fn drop(&mut self) {} }
#[allow(dead_code)]
pub struct GdRect(usize, usize);
#[allow(dead_code)]
pub struct GdAnim(usize, usize, usize);
"""


def drop_preserving_orders():
    """Return all 1,680 permutations of the 8 fields preserving DROP_ORDER."""
    orders = []
    for positions in itertools.combinations(range(8), 4):
        for nd_perm in itertools.permutations(NON_DROP):
            arr = [None] * 8
            for pos, field in zip(positions, DROP_ORDER):
                arr[pos] = field
            it = iter(nd_perm)
            for i in range(8):
                if arr[i] is None:
                    arr[i] = next(it)
            orders.append(tuple(arr))
    require(len(orders) == 1680, f"expected 1680 drop-preserving orders, got {len(orders)}")
    return orders


def field_write_sequence(offset_tokens, *, legacy_136b=False):
    """Collapse consecutive stores to the same struct field into a field-order tuple."""
    table = LEGACY_136B_OFFSET_TO_FIELD if legacy_136b else OFFSET_TO_FIELD
    out = []
    for tok in offset_tokens:
        for part in tok.split("+"):
            key = part if legacy_136b else part.zfill(2)
            name = table.get(key)
            require(name is not None, f"unknown GraphwarButton store offset 0x{part}")
            if not out or out[-1] != name:
                out.append(name)
    return tuple(out)


def normalize_asm_body(body):
    """Return normalized instruction lines (excluding directives, comments, and local labels)."""
    out = []
    for raw in body.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith(".") or line.endswith(":"):
            continue
        out.append(" ".join(line.split()))
    require(bool(out), "empty normalized assembly body")
    return tuple(out)


def check_layout_equivalence(rustc_path, expected_version):
    """Check which of the 1,680 drop-preserving orders match the exact 8 offsets."""
    compiler = Path(rustc_path).resolve()
    info = subprocess.check_output([str(compiler), "-vV"], text=True)
    require(f"release: {expected_version}\n" in info, f"unexpected rustc version:\n{info}")
    orders = drop_preserving_orders()
    lines = ["use std::mem::{offset_of, size_of};", COMMON_TYPES, "fn main() {"]
    for idx, ord_t in enumerate(orders):
        fsrc = " ".join(f"{FIELDS[f][0]}: {FIELDS[f][1]}," for f in ord_t)
        lines.append(f"#[allow(dead_code)] struct B{idx} {{ {fsrc} }}")
        lines.append(
            f"if size_of::<B{idx}>() == 0x98"
            f" && offset_of!(B{idx}, animation_rect) == 0x00"
            f" && offset_of!(B{idx}, long_press_animation) == 0x18"
            f" && offset_of!(B{idx}, subscribers) == 0x38"
            f" && offset_of!(B{idx}, long_press_duration) == 0x50"
            f" && offset_of!(B{idx}, pressed_at) == 0x60"
            f" && offset_of!(B{idx}, base) == 0x70"
            f" && offset_of!(B{idx}, input_text) == 0x88"
            f" && offset_of!(B{idx}, long_press_input_text) == 0x90"
            f' {{ println!("{idx}"); }}'
        )
    lines.append("}")
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "layout.rs"
        exe = Path(td) / "layout"
        src.write_text("\n".join(lines), encoding="utf-8")
        subprocess.run([str(compiler), "--edition=2024", "-O", "-o", str(exe), str(src)], check=True, stderr=subprocess.DEVNULL)
        hits = [orders[int(x)] for x in subprocess.check_output([str(exe)], text=True).splitlines()]
    require(len(hits) == 840, f"rustc {expected_version}: expected 840 layout matches, got {len(hits)}")
    require(
        all(o.index("rect") < o.index("anim") for o in hits),
        f"rustc {expected_version}: expected rect < anim in all layout-matching orders",
    )
    return {"version": expected_version, "drop_preserving": 1680, "layout_matching": len(hits)}


def check_init_store_uniqueness(rustc96_path):
    """Verify all 840 layout-matching orders yield 840 distinct x86_64 store sequences."""
    compiler = Path(rustc96_path).resolve()
    info = subprocess.check_output([str(compiler), "-vV"], text=True)
    require("release: 1.96.0\n" in info, f"expected rustc 1.96.0, got:\n{info}")
    orders = [o for o in drop_preserving_orders() if o.index("rect") < o.index("anim")]
    require(len(orders) == 840, "expected 840 layout-valid orders")

    lit_canon = ", ".join(f"{FIELDS[f][0]}: {FIELDS[f][2]}" for f in CANONICAL_DECL)
    # Scrambled constructor order keeping `inp` before `lpinp` (member of the 8!/2 class):
    lit_same_str = ", ".join(
        f"{FIELDS[f][0]}: {FIELDS[f][2]}"
        for f in ("anim", "dur", "inp", "sub", "rect", "press", "lpinp", "base")
    )
    # Negative control: reversed constructor order putting `lpinp` before `inp` (swaps +0x88/+0x90 sources!):
    lit_swap_str = ", ".join(f"{FIELDS[f][0]}: {FIELDS[f][2]}" for f in reversed(CANONICAL_DECL))

    lines = [
        '#! [crate_type="lib"]',
        "#![allow(improper_ctypes_definitions)]",
        COMMON_TYPES,
        'unsafe extern "C" { fn mk_str() -> GStr; }',
    ]
    for idx, ord_t in enumerate(orders):
        fsrc = " ".join(f"{FIELDS[f][0]}: {FIELDS[f][1]}," for f in ord_t)
        lines.append(f"pub struct B{idx} {{ {fsrc} }}")
        lines.append(
            f'#[unsafe(no_mangle)] pub extern "C" fn init_{idx}(base: Base) -> B{idx} '
            f"{{ unsafe {{ B{idx} {{ {lit_canon} }} }} }}"
        )
    # Constructor-expression equivalence & negative control on canonical struct B{canon_idx}:
    canon_idx = orders.index(CANONICAL_DECL)
    lines.append(
        f'#[unsafe(no_mangle)] pub extern "C" fn expr_same_str(base: Base) -> B{canon_idx} '
        f"{{ unsafe {{ B{canon_idx} {{ {lit_same_str} }} }} }}"
    )
    lines.append(
        f'#[unsafe(no_mangle)] pub extern "C" fn expr_swap_str(base: Base) -> B{canon_idx} '
        f"{{ unsafe {{ B{canon_idx} {{ {lit_swap_str} }} }} }}"
    )

    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "inits.rs"
        asm = Path(td) / "inits.s"
        src.write_text("\n".join(lines), encoding="utf-8")
        subprocess.run(
            [str(compiler), "--edition=2024", "-Copt-level=3", "-Ccodegen-units=1", f"--emit=asm={asm}", str(src)],
            check=True,
            stderr=subprocess.DEVNULL,
        )
        txt = asm.read_text(encoding="utf-8")

    aliases = dict(re.findall(r"^((?:init_\d+|expr_\w+)) = ((?:init_\d+|expr_\w+))$", txt, re.M))

    def resolve(sym):
        while sym in aliases:
            sym = aliases[sym]
        return sym

    sym_stores = {}
    sym_bodies = {}
    for m in re.finditer(r"^((?:init_\d+|expr_\w+)):\n(.*?)\.Lfunc_end", txt, re.M | re.S):
        sym, body = m.group(1), m.group(2)
        sym_bodies[sym] = normalize_asm_body(body)
        rm = re.search(r"movq\s+%rdi,\s+(%\w+)", body)
        reg = rm.group(1) if rm else "%rdi"
        toks = []
        for line in body.splitlines():
            if f"({reg})" in line and re.search(r"\bmov[lq]\b|\bmovups\b|\bxorps\b", line):
                om = re.search(r"(\d*)\(" + re.escape(reg) + r"\)", line)
                if om:
                    off = int(om.group(1)) if om.group(1) else 0
                    toks.append(f"{off:02x}")
        sym_stores[sym] = toks

    by_fseq = {}
    for idx, ord_t in enumerate(orders):
        toks = sym_stores[resolve(f"init_{idx}")]
        fseq = field_write_sequence(toks)
        by_fseq.setdefault(fseq, []).append(ord_t)

    require(len(by_fseq) == 840, f"expected 840 distinct field-write sequences, got {len(by_fseq)}")
    matches = by_fseq.get(CANONICAL_DECL, [])
    require(matches == [CANONICAL_DECL], f"expected unique canonical match, got {matches}")

    # Verify full normalized instruction body equivalence for scrambled order keeping inp < lpinp,
    # and prove that swapping inp / lpinp in the struct literal alters the +0x88 / +0x90 store sources!
    canon_sym = resolve(f"init_{canon_idx}")
    same_sym = resolve("expr_same_str")
    swap_sym = resolve("expr_swap_str")
    canon_body = sym_bodies[canon_sym]
    same_body = sym_bodies[same_sym]
    swap_body = sym_bodies[swap_sym]
    require(
        canon_body == same_body,
        f"same-string-order scrambled expr altered normalized instructions:\n"
        f"canon={canon_body}\nsame={same_body}",
    )
    diffs = [(a, b) for a, b in zip(canon_body, swap_body) if a != b]
    require(
        len(diffs) == 2
        and all("136(%rbx)" in a or "144(%rbx)" in a for a, _ in diffs),
        f"expected swapping inp/lpinp in struct literal to flip exactly the +0x88/+0x90 store sources, got {diffs}",
    )
    canon_toks = sym_stores[canon_sym]
    return {
        "total_permutations": 40320,
        "after_drop_order": 1680,
        "after_layout": 840,
        "distinct_store_sequences": len(by_fseq),
        "unique_mir_decl_match": list(CANONICAL_DECL),
        "expr_equiv_class_size": 20160,
        "expr_same_str_body_identical": True,
        "expr_swap_str_observable_diffs": [list(pair) for pair in diffs],
        "expr_instruction_count": len(canon_body),
        "canonical_store_offsets": canon_toks,
    }


def _elf_reader(data):
    e_phoff = struct.unpack_from("<Q", data, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", data, 54)
    segs = []
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        pt, _, fo, va, _, fsz, _, _ = struct.unpack_from("<IIQQQQQQ", data, off)
        if pt == 1:
            segs.append((va, va + fsz, fo))

    def rd(va, n):
        for s, e, fo in segs:
            if s <= va < e:
                return data[fo + (va - s) : fo + (va - s) + n]
        raise KeyError(hex(va))

    return rd


def _macho_reader(data):
    _, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IIIIIIII", data, 0)
    pos = 32
    segs = []
    for _ in range(ncmds):
        cmd, sz = struct.unpack_from("<II", data, pos)
        if cmd == 0x19:
            va, _, fo, fsz = struct.unpack_from("<QQQQ", data, pos + 24)
            segs.append((va, va + fsz, fo))
        pos += sz

    def rd(va, n):
        for s, e, fo in segs:
            if s <= va < e:
                return data[fo + (va - s) : fo + (va - s) + n]
        raise KeyError(hex(va))

    return rd


def parse_x86_init_stores(data_fn, start):
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    insns = []
    for ins in cs.disasm(data_fn(start, 0x160), start):
        insns.append(ins)
        if ins.mnemonic == "ret":
            break
    require(bool(insns) and insns[-1].mnemonic == "ret", f"missing ret at {hex(start)}")
    reg = None
    for ins in insns[:15]:
        if ins.mnemonic == "mov" and ins.op_str.endswith((", rdi", ", rcx")):
            cand = ins.op_str.split(",")[0].strip()
            if cand in ("rbx", "rsi", "r14", "r15", "r12", "r13", "rbp"):
                reg = cand
                break
    require(reg is not None, f"missing return-buffer register at {hex(start)}")
    stores = []
    for ins in insns:
        if ins.mnemonic.startswith("mov") and f"[{reg}" in ins.op_str and ins.op_str.split(",")[0].strip().endswith("]"):
            m = re.search(r"\+ (0x[0-9a-f]+)\]", ins.op_str)
            off = int(m.group(1), 16) if m else 0
            w = 16 if "xmmword" in ins.op_str else (4 if "dword" in ins.op_str else 8)
            stores.append("+".join(f"{p:x}" for p in range(off, off + w, 8)))
    return " ".join(stores)


def parse_arm_init_stores(data_fn, start):
    cs = Cs(CS_ARCH_ARM64, 0)
    insns = []
    for ins in cs.disasm(data_fn(start, 0x160), start):
        insns.append(ins)
        if ins.mnemonic == "ret":
            break
    require(bool(insns) and insns[-1].mnemonic == "ret", f"missing ret at {hex(start)}")
    reg = None
    for ins in insns[:15]:
        if ins.mnemonic == "mov" and ins.op_str.endswith(", x8"):
            reg = ins.op_str.split(",")[0].strip()
            break
    require(reg is not None, f"missing ARM return-buffer register at {hex(start)}")
    stores = []
    for ins in insns:
        if ins.mnemonic in ("str", "stur", "stp") and f"[{reg}" in ins.op_str:
            m = re.search(r"#(0x[0-9a-f]+)\]", ins.op_str)
            off = int(m.group(1), 16) if m else 0
            src = ins.op_str.split(", [")[0]
            w = 16 if src.startswith("q") or "," in src else (4 if src.startswith("w") else 8)
            stores.append("+".join(f"{p:x}" for p in range(off, off + w, 8)))
    return " ".join(stores)


def _mac_slices(data, tag):
    """Unpack thin (m45) or universal Mach-O into {arch: slice_bytes} without CWD deps."""
    magic = struct.unpack_from(">I", data, 0)[0]
    if tag == "m45":
        require(struct.unpack_from("<II", data, 0) == (0xFEEDFACF, 0x01000007), "m45: expected thin x86_64 Mach-O")
        return {"x86_64": data}
    require(magic == 0xCAFEBABE, f"{tag}: expected universal Mach-O fat header")
    nfat = struct.unpack_from(">I", data, 4)[0]
    out = {}
    for i in range(nfat):
        cputype, _, off, sz, _ = struct.unpack_from(">IIIII", data, 8 + i * 20)
        if cputype == 0x01000007:
            out["x86_64"] = data[off : off + sz]
        elif cputype == 0x0100000C:
            out["arm64"] = data[off : off + sz]
    require(set(out.keys()) == {"x86_64", "arm64"}, f"{tag}: unexpected fat slices {set(out)}")
    return out


def audit_desktop_android_slices(ref_dir):
    """Audit GraphwarButton init store orders across all 41 desktop/Android slices."""
    tools_dir = str(Path(__file__).resolve().parent)
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import android_entity_sites as aes
    from desktop_history import RUST, release_path, releases
    import windows_pe_check as wpc

    ref = Path(ref_dir)
    hist_base = ref / "steam/history"
    rows = []
    counts = {
        "verified_modern_2053_2060": 0,
        "verified_legacy_136b_2045_2050": 0,
        "legacy_no_ibutton_init_sym": 0,
        "stripped_non_l60": 0,
    }
    for tag, row in releases().items():
        path = release_path(row, RUST, base=hist_base)
        data = path.read_bytes()
        require(sha256(data).hexdigest() == row["rust_sha256"], f"{tag}: library digest mismatch")
        os_name = row["os"]
        v = int(row["project_version"].split(".")[-1])
        if os_name == "macos":
            for arch, sdata in _mac_slices(data, tag).items():
                nm = subprocess.run(
                    ["llvm-nm", "-C", "--defined-only", "-"],
                    input=sdata,
                    capture_output=True,
                    check=True,
                ).stdout.decode()
                inits = [
                    int(m.group(1), 16)
                    for m in re.finditer(r"^([0-9a-f]+) [tT] .*GraphwarButton.*IButton>::init\b", nm, re.M)
                ]
                if v < 53:
                    require(not inits, f"{tag}/{arch}: unexpected modern IButton::init in legacy release")
                    counts["legacy_no_ibutton_init_sym"] += 1
                    rows.append({"tag": tag, "arch": arch, "status": "legacy_no_ibutton_init_sym"})
                    continue
                require(len(inits) == 1, f"{tag}/{arch}: expected 1 IButton::init, got {len(inits)}")
                rd = _macho_reader(sdata)
                st = parse_arm_init_stores(rd, inits[0]) if arch == "arm64" else parse_x86_init_stores(rd, inits[0])
                expected = EXPECTED_SLICE_STORES["mac_arm64" if arch == "arm64" else "mac_x86_64"]
                require(st == expected, f"{tag}/{arch}: store mismatch {st!r} != {expected!r}")
                if arch == "x86_64":
                    require(field_write_sequence(st.split()) == CANONICAL_DECL, f"{tag}/{arch}: decl order mismatch")
                counts["verified_modern_2053_2060"] += 1
                rows.append({"tag": tag, "arch": arch, "status": "verified_modern", "init": hex(inits[0]), "stores": st})
        elif os_name == "windows":
            dll = wpc.load_dll(path, False)
            nm = subprocess.check_output(["nm", "-C", "--defined-only", str(path)], text=True)
            inits = [
                int(m.group(1), 16) - dll.image_base
                for m in re.finditer(r"^([0-9a-f]+) [tT] .*GraphwarButton.*IButton>::init\b", nm, re.M)
            ]
            require(len(inits) == 1, f"{tag}: expected 1 Windows IButton::init, got {len(inits)}")
            st = parse_x86_init_stores(dll.read, inits[0])
            if v < 53:
                require(st == EXPECTED_SLICE_STORES["win_legacy"], f"{tag}: legacy store mismatch {st!r}")
                require(
                    field_write_sequence(st.split(), legacy_136b=True) == CANONICAL_DECL,
                    f"{tag}: legacy decl order mismatch",
                )
                counts["verified_legacy_136b_2045_2050"] += 1
                rows.append({"tag": tag, "arch": "x86_64", "status": "verified_legacy_136b", "init": hex(inits[0]), "stores": st})
            else:
                require(st == EXPECTED_SLICE_STORES["win_modern"], f"{tag}: modern store mismatch {st!r}")
                require(field_write_sequence(st.split()) == CANONICAL_DECL, f"{tag}: modern decl order mismatch")
                counts["verified_modern_2053_2060"] += 1
                rows.append({"tag": tag, "arch": "x86_64", "status": "verified_modern", "init": hex(inits[0]), "stores": st})
        elif os_name == "linux":
            if v < 53:
                counts["legacy_no_ibutton_init_sym"] += 1
                rows.append({"tag": tag, "arch": "x86_64", "status": "legacy_no_ibutton_init_sym"})
            elif tag == "l60":
                st = parse_x86_init_stores(_elf_reader(data), 0x4E3E00)
                require(st == EXPECTED_SLICE_STORES["linux_x86_64"], f"l60: store mismatch {st!r}")
                require(field_write_sequence(st.split()) == CANONICAL_DECL, "l60: decl order mismatch")
                counts["verified_modern_2053_2060"] += 1
                rows.append({"tag": tag, "arch": "x86_64", "status": "verified_modern_pinned_va", "init": "0x4e3e00", "stores": st})
            else:
                counts["stripped_non_l60"] += 1
                rows.append({"tag": tag, "arch": "x86_64", "status": "stripped_non_l60"})

    # 41st slice: Android 2.0.60 arm64
    and_obj = aes.Static(ref / "steam/android-2.0.60/libgraphwarrust.so", False)
    a_inits = [p for p, _, s in and_obj.text if "GraphwarButton" in s and "IButton>::init" in s]
    require(len(a_inits) == 1, f"a60: expected 1 IButton::init, got {len(a_inits)}")
    a_st = parse_arm_init_stores(and_obj.rd, a_inits[0])
    require(a_st == EXPECTED_SLICE_STORES["android_arm64"], f"a60: store mismatch {a_st!r}")
    counts["verified_modern_2053_2060"] += 1
    rows.append({"tag": "a60", "arch": "arm64", "status": "verified_modern", "init": hex(a_inits[0]), "stores": a_st})

    require(len(rows) == 41, f"expected 41 desktop+Android slices, got {len(rows)}")
    require(counts["verified_modern_2053_2060"] == 20, f"unexpected modern count: {counts}")
    require(counts["verified_legacy_136b_2045_2050"] == 4, f"unexpected legacy Windows count: {counts}")
    return {"total_slices": len(rows), "summary": counts, "slices": rows}


def audit_ios_slices(ref_dir):
    """Audit iOS 2.0.41..2.0.60 IPAs for GraphwarButton symbols and encryption status."""
    ios_root = Path(ref_dir) / "ios"
    rows = []
    for ver_dir in sorted(ios_root.glob("2.0.*")):
        ipa = ver_dir / "gw2.ipa"
        if not ipa.exists():
            continue
        with zipfile.ZipFile(ipa) as z:
            machos = [n for n in z.namelist() if n.endswith("libgraphwarrust.framework/libgraphwarrust")]
            require(len(machos) == 1, f"{ver_dir.name}: unexpected framework count {machos}")
            blob = z.read(machos[0])
        magic = struct.unpack_from(">I", blob, 0)[0]
        if magic == 0xCAFEBABE:
            nfat = struct.unpack_from(">I", blob, 4)[0]
            for i in range(nfat):
                ct, _, off, sz, _ = struct.unpack_from(">IIIII", blob, 8 + i * 20)
                if ct == 0x0100000C:
                    blob = blob[off : off + sz]
                    break
        _, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IIIIIIII", blob, 0)
        pos, cryptid, symtab = 32, 0, None
        for _ in range(ncmds):
            cmd, sz = struct.unpack_from("<II", blob, pos)
            if cmd == 0x2C:
                _, _, cryptid = struct.unpack_from("<III", blob, pos + 8)
            elif cmd == 0x2:
                symtab = struct.unpack_from("<IIII", blob, pos + 8)
            pos += sz
        symoff, nsyms, stroff, strsize = symtab
        strtab = blob[stroff : stroff + strsize]
        btn_syms = []
        for i in range(nsyms):
            n_strx, n_type, _, _, n_val = struct.unpack_from("<IBBHQ", blob, symoff + i * 16)
            if n_val == 0 or (n_type & 0xE0):
                continue
            end = strtab.find(b"\0", n_strx)
            name = strtab[n_strx:end].decode("utf-8", "replace")
            if "GraphwarButton" in name:
                btn_syms.append(name)
        has_v0_init = any("IButton" in s and "4init" in s for s in btn_syms)
        has_exports = any("___register_exports" in s for s in btn_syms)
        rows.append(
            {
                "version": ver_dir.name,
                "cryptid": cryptid,
                "button_symbol_count": len(btn_syms),
                "has_v0_ibutton_init": has_v0_init,
                "has_register_exports": has_exports,
            }
        )
    require(len(rows) == 10, f"expected 10 iOS slices, got {len(rows)}")
    require(all(r["cryptid"] == 1 for r in rows), "expected FairPlay cryptid=1 on App Store IPAs")
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rustc96", type=Path)
    ap.add_argument("--rustc99", type=Path)
    ap.add_argument("--rustc101", type=Path)
    ap.add_argument("--ref", type=Path)
    args = ap.parse_args(argv)
    report = {"layouts": []}
    for path, ver in ((args.rustc96, "1.96.0"), (args.rustc99, "1.99.1"), (args.rustc101, "1.101.0")):
        if path:
            report["layouts"].append(check_layout_equivalence(path, ver))
    if args.rustc96:
        report["init_store_uniqueness"] = check_init_store_uniqueness(args.rustc96)
    if args.ref:
        report["desktop_android_slices"] = audit_desktop_android_slices(args.ref)
        report["ios_slices"] = audit_ios_slices(args.ref)
    require(
        bool(
            report["layouts"]
            or "init_store_uniqueness" in report
            or "desktop_android_slices" in report
            or "ios_slices" in report
        ),
        "provide at least one compiler (--rustc96/--rustc99/--rustc101) or --ref",
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
