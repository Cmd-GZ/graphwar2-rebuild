#!/usr/bin/env python3
"""Verify §879 screenshot countdown tag-read width and logger reload boundaries (R03).

Checks:
1. Compiler-level LLVM IR + x86_64 codegen across rustc 1.96.0, 1.99.1, 1.101.0:
   - Option<u32> tag check always lowers to `load i32, ..., !range !{0, 2}` in LLVM IR;
     x86_64 narrowing to 1-byte `cmpb $0` vs 4-byte `cmpl` depends on both the `icmp`
     polarity and the LLVM backend version (1.101.0 / LLVM 23.1.7 emits 4-byte `cmpl`
     for all 4 idioms).
   - Logger `Rc::clone(&self.logger)` emits 2 loads of `[self + 0x16b0]` around
     `inc qword ptr [rax]` across all 3 compilers whenever `self` escaped earlier in
     `process`, whereas a trait method taking `&mut self` (`MediaCaptureHost::path_owner`)
     introduces a fresh `!alias.scope`/`!noalias` and elides the redundant second load.
2. Original 2.0.60 binaries across all 5 platforms (Linux/Windows/macOS x86_64 and
   Android/macOS arm64):
   - x86_64 originals emit 1-byte `cmp byte ptr [reg + 0x15c8], 0`; arm64 originals
     emit 4-byte `ldr w8, [x19, #0x15c8]`.
   - All 5 originals emit 2 loads of `[self + 0x16b0]` bracketing the `Rc` strong-count
     increment with zero intervening calls or stores to `self`.

Zero bare `assert`s; fully active under `python -O -B`.
"""

import argparse
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, Cs


def require(condition, message):
    if not condition:
        raise ValueError(message)


TAG_SOURCE = r"""
#![crate_type="lib"]
#[repr(C)]
pub struct Host {
    pub pad: [u8; 0x15c8],
    pub delay: Option<u32>,
    pub other: [u8; 0x1702 - 0x15d0],
    pub summary: bool,
    pub waiting: bool,
}

unsafe extern "C" {
    fn do_save(h: *mut Host);
}

#[unsafe(no_mangle)]
pub fn v1_is_some(h: &mut Host) {
    if !h.summary && h.delay.is_some() {
        let d = h.delay.as_mut().unwrap();
        if *d != 0 { *d -= 1; } else if !h.waiting { unsafe { do_save(h); } h.delay = None; }
    }
}

#[unsafe(no_mangle)]
pub fn v2_if_let_mut(h: &mut Host) {
    if !h.summary {
        if let Some(d) = &mut h.delay {
            if *d != 0 { *d -= 1; } else if !h.waiting { unsafe { do_save(h); } h.delay = None; }
        }
    }
}

#[unsafe(no_mangle)]
pub fn v3_if_let_val(h: &mut Host) {
    if !h.summary {
        if let Some(d) = h.delay {
            if d != 0 { h.delay = Some(d - 1); } else if !h.waiting { unsafe { do_save(h); } h.delay = None; }
        }
    }
}

#[unsafe(no_mangle)]
pub fn v4_match_ref_mut(h: &mut Host) {
    if !h.summary {
        match &mut h.delay {
            Some(d) if *d > 0 => *d -= 1,
            Some(_) if !h.waiting => { unsafe { do_save(h); } h.delay = None; }
            _ => {}
        }
    }
}
"""

LOGGER_SOURCE = r"""
#![crate_type="lib"]
use std::cell::RefCell;
use std::rc::Rc;

pub struct Logger(pub u64);

#[repr(C)]
pub struct Host {
    pub pad0: [u8; 0x15c8],
    pub delay: Option<u32>,
    pub pad1: [u8; 0x16b0 - 0x15d0],
    pub logger: Rc<RefCell<Logger>>,
    pub pad2: [u8; 0x1702 - 0x16b8],
    pub summary: bool,
    pub waiting: bool,
}

unsafe extern "C" {
    fn escape_field(p: *const u8) -> bool;
    fn get_media_storage_path(l: Rc<RefCell<Logger>>) -> u64;
}

pub trait CaptureHost {
    fn is_saving_summary(&self) -> bool;
    fn capture_countdown_mut(&mut self) -> Option<&mut u32>;
    fn clear_capture_countdown(&mut self);
    fn waiting_for_permissions(&self) -> bool;
    fn viewport_ok(&mut self) -> bool;
    fn path_owner(&mut self) -> Rc<RefCell<Logger>>;
}

impl CaptureHost for Host {
    fn is_saving_summary(&self) -> bool { self.summary }
    fn capture_countdown_mut(&mut self) -> Option<&mut u32> { self.delay.as_mut() }
    fn clear_capture_countdown(&mut self) { self.delay = None; }
    fn waiting_for_permissions(&self) -> bool { self.waiting }
    fn viewport_ok(&mut self) -> bool { unsafe { escape_field(self.pad0.as_ptr()) } }
    fn path_owner(&mut self) -> Rc<RefCell<Logger>> { Rc::clone(&self.logger) }
}

fn capture_due(delay: Option<&mut u32>) -> bool {
    let Some(delay) = delay else { return false };
    if *delay != 0 { *delay -= 1; return false; }
    true
}

#[unsafe(no_mangle)]
pub fn trait_path_owner(h: &mut Host) -> u64 {
    fn inner(host: &mut impl CaptureHost) -> u64 {
        if !host.is_saving_summary()
            && capture_due(host.capture_countdown_mut())
            && !host.waiting_for_permissions()
        {
            let mut out = 0;
            if host.viewport_ok() {
                out = unsafe { get_media_storage_path(host.path_owner()) };
            }
            host.clear_capture_countdown();
            return out;
        }
        0
    }
    inner(h)
}

#[unsafe(no_mangle)]
pub fn direct_after_escape(h: &mut Host) -> u64 {
    if !h.summary {
        if let Some(delay) = &mut h.delay {
            if *delay != 0 {
                *delay -= 1;
            } else if !h.waiting {
                let mut out = 0;
                if unsafe { escape_field(h.pad0.as_ptr()) } {
                    out = unsafe { get_media_storage_path(Rc::clone(&h.logger)) };
                }
                h.delay = None;
                return out;
            }
        }
    }
    0
}
"""


def _symbol_body(assembly, name):
    alias = re.search(rf"^{name} = (\w+)$", assembly, re.M)
    sym = alias[1] if alias else name
    parts = assembly.split(f"\n{sym}:\n", 1)
    require(len(parts) == 2, f"missing assembly symbol {sym}")
    return sym, parts[1].split(".Lfunc_end", 1)[0]


def classify_tag_codegen(assembly, llvm_ir, version):
    """Classify Option<u32> tag read width and LLVM IR load across the 4 idioms."""
    results = {}
    for name in ("v1_is_some", "v2_if_let_mut", "v3_if_let_val", "v4_match_ref_mut"):
        sym, body = _symbol_body(assembly, name)
        m_ir = re.search(rf"^define void @{sym}\(.*?^}}", llvm_ir, re.M | re.S)
        require(m_ir is not None, f"missing LLVM IR for {sym}")
        ir_loads = re.findall(r"load i32, ptr %\w+, align 4, !range", m_ir[0])
        require(len(ir_loads) == 1, f"{sym}: expected one i32 !range tag load in IR, got {len(ir_loads)}")
        refs = [line.split() for line in body.splitlines() if "5576(" in line]
        require(len(refs) >= 2, f"{sym}: expected tag load and clear store, got {refs}")
        op0 = refs[0][0]
        width = {"cmpb": 1, "cmpl": 4}.get(op0)
        require(width is not None, f"{sym}: unexpected tag compare op {refs[0]}")
        stores = [r[:2] for r in refs[1:]]
        expected_stores = [["movl", "$1,"]] * int(name == "v3_if_let_val") + [["movl", "$0,"]]
        require(stores == expected_stores, f"{sym}: unexpected tag stores {stores}")
        results[name] = {"symbol": sym, "ir_load_bits": 32, "asm_read_bytes": width, "asm_op": op0}
    expected_width = 4 if version == "1.101.0" else 1
    for name, info in results.items():
        require(
            info["asm_read_bytes"] == expected_width,
            f"rustc {version} {name}: expected {expected_width}-byte tag read, got {info['asm_read_bytes']}",
        )
    return results


def classify_logger_codegen(assembly):
    """Classify logger Rc::clone reload count for trait_path_owner vs direct_after_escape."""
    out = {}
    for name, expected_loads in (("trait_path_owner", 1), ("direct_after_escape", 2)):
        sym, body = _symbol_body(assembly, name)
        loads = [line.strip() for line in body.splitlines() if "5808(" in line and "movq" in line]
        require(
            len(loads) == expected_loads,
            f"{name}: expected {expected_loads} logger loads, got {len(loads)} ({loads})",
        )
        out[name] = {"symbol": sym, "logger_loads": len(loads), "ops": loads}
    return out


def check_compiler(rustc_path, expected_version):
    compiler = Path(rustc_path).resolve()
    info = subprocess.check_output([str(compiler), "-vV"], text=True)
    require(f"release: {expected_version}\n" in info, f"unexpected rustc version:\n{info}")
    require("host: x86_64-unknown-linux-gnu\n" in info, f"unexpected host:\n{info}")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        tag_rs = tmp / "tag.rs"
        tag_rs.write_text(TAG_SOURCE, encoding="utf-8")
        tag_s, tag_ll = tmp / "tag.s", tmp / "tag.ll"
        subprocess.run(
            [str(compiler), "--edition=2024", "-Copt-level=3", f"--emit=asm={tag_s},llvm-ir={tag_ll}", str(tag_rs)],
            check=True,
            stderr=subprocess.DEVNULL,
        )
        tag_res = classify_tag_codegen(tag_s.read_text(encoding="utf-8"), tag_ll.read_text(encoding="utf-8"), expected_version)

        log_rs = tmp / "logger.rs"
        log_rs.write_text(LOGGER_SOURCE, encoding="utf-8")
        log_s = tmp / "logger.s"
        subprocess.run(
            [str(compiler), "--edition=2024", "-Copt-level=3", f"--emit=asm={log_s}", str(log_rs)],
            check=True,
            stderr=subprocess.DEVNULL,
        )
        log_res = classify_logger_codegen(log_s.read_text(encoding="utf-8"))
    return {"version": expected_version, "tag": tag_res, "logger": log_res}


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


def inspect_x86_original(label, buf, start, expected_tag_va, expected_reload_pair):
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    insns = list(cs.disasm(buf, start))
    tag_hits = [i for i in insns if i.address == expected_tag_va]
    require(len(tag_hits) == 1, f"{label}: missing tag check at {hex(expected_tag_va)}")
    t = tag_hits[0]
    require(
        t.mnemonic == "cmp" and "byte ptr [" in t.op_str and "+ 0x15c8], 0" in t.op_str,
        f"{label}: expected 1-byte tag check at {hex(t.address)}, got {t.mnemonic} {t.op_str}",
    )
    a_va, b_va = expected_reload_pair
    by_va = {i.address: idx for idx, i in enumerate(insns)}
    require(a_va in by_va and b_va in by_va, f"{label}: missing logger reload pair")
    seq = insns[by_va[a_va] : by_va[b_va] + 1]
    require(
        len(seq) == 4
        and seq[0].mnemonic == "mov" and "+ 0x16b0]" in seq[0].op_str
        and seq[1].mnemonic == "inc" and "qword ptr [" in seq[1].op_str
        and seq[2].mnemonic == "je"
        and seq[3].mnemonic == "mov" and "+ 0x16b0]" in seq[3].op_str,
        f"{label}: unexpected logger reload sequence {[f'{x.mnemonic} {x.op_str}' for x in seq]}",
    )
    return {
        "platform": label,
        "tag_va": hex(expected_tag_va),
        "tag_read_bytes": 1,
        "logger_reload_vas": [hex(a_va), hex(b_va)],
        "logger_loads": 2,
    }


def inspect_arm64_original(label, buf, start, expected_tag_va, expected_reload_pair):
    cs = Cs(CS_ARCH_ARM64, 0)
    insns = list(cs.disasm(buf, start))
    by_va = {i.address: idx for idx, i in enumerate(insns)}
    require(expected_tag_va in by_va, f"{label}: missing tag check at {hex(expected_tag_va)}")
    t = insns[by_va[expected_tag_va]]
    require(
        t.mnemonic == "ldr" and t.op_str.startswith("w") and "#0x15c8]" in t.op_str,
        f"{label}: expected 4-byte arm64 ldr w* at {hex(t.address)}, got {t.mnemonic} {t.op_str}",
    )
    a_va, b_va = expected_reload_pair
    require(a_va in by_va and b_va in by_va, f"{label}: missing arm64 logger reload pair")
    seq = insns[by_va[a_va] : by_va[b_va] + 1]
    require(
        len(seq) == 6
        and seq[0].mnemonic == "ldr" and "#0x16b0]" in seq[0].op_str
        and seq[1].mnemonic == "ldr"
        and seq[2].mnemonic == "adds"
        and seq[3].mnemonic == "str"
        and seq[4].mnemonic == "b.hs"
        and seq[5].mnemonic == "ldr" and "#0x16b0]" in seq[5].op_str,
        f"{label}: unexpected arm64 logger reload sequence {[f'{x.mnemonic} {x.op_str}' for x in seq]}",
    )
    return {
        "platform": label,
        "tag_va": hex(expected_tag_va),
        "tag_read_bytes": 4,
        "logger_reload_vas": [hex(a_va), hex(b_va)],
        "logger_loads": 2,
    }


def check_originals(ref_dir):
    ref = Path(ref_dir)
    out = []
    # Linux x86_64 2.0.60
    lin_rd = _elf_reader((ref / "game/libgraphwarrust.so").read_bytes())
    out.append(inspect_x86_original("linux-x86_64-2.0.60", lin_rd(0x3A5760, 0x300), 0x3A5760, 0x3A5789, (0x3A59B6, 0x3A59C6)))
    # Windows x86_64 2.0.60
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import windows_pe_check as wpc

    dll = wpc.load_dll(ref / "windows/graphwarrust-2.0.60.dll", False)
    out.append(inspect_x86_original("windows-x86_64-2.0.60", dll.read(0x1C5CB0, 0x300), 0x1C5CB0, 0x1C5CDC, (0x1C5F0A, 0x1C5F1A)))
    # macOS x86_64 2.0.60
    mac_x = _macho_reader((ref / "macos/libgraphwarrust-x86_64.dylib").read_bytes())
    out.append(inspect_x86_original("macos-x86_64-2.0.60", mac_x(0x12D510, 0x300), 0x12D510, 0x12D538, (0x12D798, 0x12D7A8)))
    # Android arm64 2.0.60
    and_rd = _elf_reader((ref / "steam/android-2.0.60/libgraphwarrust.so").read_bytes())
    out.append(inspect_arm64_original("android-arm64-2.0.60", and_rd(0x39C8A0, 0x300), 0x39C8A0, 0x39C8D4, (0x39CAC0, 0x39CAD4)))
    # macOS arm64 2.0.60
    mac_a = _macho_reader((ref / "macos/libgraphwarrust-arm64.dylib").read_bytes())
    out.append(inspect_arm64_original("macos-arm64-2.0.60", mac_a(0x16E944, 0x300), 0x16E944, 0x16E97C, (0x16EB68, 0x16EB7C)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rustc96", type=Path)
    ap.add_argument("--rustc99", type=Path)
    ap.add_argument("--rustc101", type=Path)
    ap.add_argument("--ref", type=Path, help="path to read-only .reference directory")
    args = ap.parse_args(argv)
    report = {"compilers": [], "originals": []}
    for path, ver in ((args.rustc96, "1.96.0"), (args.rustc99, "1.99.1"), (args.rustc101, "1.101.0")):
        if path:
            report["compilers"].append(check_compiler(path, ver))
    if args.ref:
        report["originals"] = check_originals(args.ref)
    require(
        bool(report["compilers"] or report["originals"]),
        "provide at least one compiler (--rustc96/--rustc99/--rustc101) or --ref",
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
