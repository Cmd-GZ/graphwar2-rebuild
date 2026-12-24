#!/usr/bin/env python3
"""Independent multi-platform verifier for Audit-194 Group 1 (25 Any::type_id stubs).

Audits the exact 25 Linux x86-64 entries #090..#114 (`0x47aae0..0x47ac60`, stride 0x10)
without consulting historical triage files. Every resolved row is backed by independent
original-binary evidence across all four shipping 2.0.60 platforms (five architectures):

  1. Linux x86-64 (`libgraphwarrust.so`):
     - ELF SHA-256 check, `.eh_frame` FDE bounds `[addr, addr+0xe)`, exact 4-insn
       x86-64 disassembly (`mov rax, rdi; movups xmm0, [rip+d]; movups [rdi], xmm0; ret`),
       sole `.rela.dyn` slot (`vtable+0x18`), and zero direct `call rel32` sites in `.text`.
     - Unicorn execution of all 25 `GraphwarModuleContainer::add_module::<M>` entries,
       proving an exact 25/25 bijection onto `0x47aae0..0x47ac60` (no ICF folding),
       `vtable+0x08 == sizeof(M) + 8` (`RefCell<M>` layout), and `vtable+0x10 == 8`.
     - Direct Unicorn execution of each `vtable[3](sret_out, obj + 16)` verifying bit-exact
       16-byte `TypeId` return equal to its `.rodata` constant and disjoint from all 25
       SwissTable map keys (`TypeId::of::<M>()`).
     - Unicorn execution of all 23 `get_module::<M>` and 20 `get_module_wk::<M>` (union=25)
       with a PC hook proving dynamic dispatch to `vtable[3]`, negative vtable-swap downcast
       rejection, and exact `.rodata` address parity with each downcast `pcmpeqb` operand.
  2. Android arm64 (`libgraphwarrust.so`):
     - ELF SHA-256 check, unstripped `.symtab` `<T as core::any::Any>::type_id`, exact
       5-insn ARM64 disassembly (`adrp/add/ldr q0/str q0, [x8]/ret`), Unicorn `add_module`
       + `vtable[3]` `x8` sret execution (25 distinct `TypeId`s disjoint from map keys) +
       dynamic downcast PC-hook verification.
  3. macOS universal (`libgraphwarrust.dylib`, both `x86_64` and `arm64` slices):
     - SHA-256 check via `itch_reference.tsv`, Unicorn execution of all 25 v0-named
       `<GraphwarModuleContainer>::add_module::<M>` and `vtable[3]` (`sret`), verifying
       exact Rust v0 symbol `<core::cell::RefCell<graphwarrust::<mod>::<Type>> as core::any::Any>::type_id`
       and identical `vtable+0x08 == sizeof(M) + 8`.
  4. Windows x86-64 (`graphwarrust-2.0.60.dll`):
     - PE SHA-256 check, 25 COFF `GraphwarModuleContainer::add_module` -> `.rdata` vtables
       -> 25 distinct COFF `_ZN36_$LT$T$u20$as$u20$core..any..Any$GT$7type_id...` stubs,
       exact 4-insn Win64 `sret` disassembly, and Unicorn execution returning 25 distinct
       16-byte `TypeId`s.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import re
import struct
import subprocess
import sys
from collections import Counter
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as a64c

SCRIPT_DIR = Path(__file__).resolve().parent
RE_DIR = SCRIPT_DIR.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures/audit194_g1_typeid.tsv"

HEADER = [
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
]

ASSIGNED_ROWS = [(f"{90 + i:03d}", 0x47AAE0 + 0x10 * i) for i in range(25)]
ASSIGNED_ADDRS = [addr for _, addr in ASSIGNED_ROWS]
ADDR_TO_IDX = {addr: idx for idx, addr in ASSIGNED_ROWS}


def find_reference_dir() -> Path:
    """Locate `.reference` relative to this repo or its shared git common dir."""
    direct = REPO_ROOT / ".reference"
    if direct.is_dir():
        return direct
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise FileNotFoundError(f"cannot locate .reference from {REPO_ROOT}") from exc
    candidate = (REPO_ROOT / common).resolve().parent / ".reference"
    if candidate.is_dir():
        return candidate
    raise FileNotFoundError(f"missing .reference directory at {direct} or {candidate}")


def load_module_meta() -> dict[str, dict]:
    """Read the 25 module metadata entries (name, module_path, size, slots)."""
    src = (RE_DIR / "scaffold/re_meta/graphwar_module_container.rs").read_text(encoding="utf-8")
    body = src.split("pub const MODULES:", 1)[1].split("];", 1)[0]
    out: dict[str, dict] = {}
    for chunk in body.split("ModuleEntry {")[1:]:
        name = re.search(r'name:\s*"(\w+)"', chunk)[1]
        mod_path = re.search(r'module_path:\s*"(\w+)"', chunk)[1]
        size = int(re.search(r"size:\s*(\d+)", chunk)[1])
        slots = {}
        for arch in ("x86", "arm64"):
            block = re.search(arch + r":\s*Slots\s*\{([^}]+)", chunk)[1]
            slots[arch] = {
                k: int(re.search(k + r":\s*(\w+)", block)[1], 0)
                for k in ("add", "get", "wk")
            }
        out[name] = {"name": name, "module_path": mod_path, "size": size, **slots}
    assert len(out) == 25, f"expected 25 modules, got {len(out)}"
    return out


def bind_tools(ref: Path):
    """Import sibling `re/tools` helpers with `.reference` resolved cleanly."""
    for p in (str(SCRIPT_DIR), str(ref / "analysis-repo/analysis")):
        if p not in sys.path:
            sys.path.insert(0, p)

    import addr_probe
    import crossarch_emu
    import function_collectors
    import itch_reference
    import linux_oracle
    import macos_module_check
    import macos_symbols
    import module_container_oracle
    import windows_machine
    import windows_pe_check

    linux_oracle.emu.SO = str(ref / "upstream/libgraphwarrust.so")
    crossarch_emu.SO_LINUX = str(ref / "game/libgraphwarrust.so")
    crossarch_emu.SO_ANDROID = str(ref / "steam/android-2.0.60/libgraphwarrust.so")
    itch_reference.REF = ref
    itch_reference.MAC = ref / "macos"
    windows_pe_check.DEFAULT_DLL = ref / "windows/graphwarrust-2.0.60.dll"
    windows_machine.DEFAULT_DLL = windows_pe_check.DEFAULT_DLL

    return (
        addr_probe,
        crossarch_emu,
        function_collectors,
        itch_reference,
        linux_oracle,
        macos_module_check,
        macos_symbols,
        module_container_oracle,
        windows_machine,
    )


def scan_x86_code_refs(
    elf_bytes: bytes, text_va: int, text_off: int, text_sz: int, targets: set[int]
) -> tuple[dict[int, list[int]], dict[int, list[int]]]:
    """Scan `.text` for 5-byte `call rel32` (`0xe8`) and RIP-relative `lea` (`0x8d /r`) targeting `targets`."""
    call_hits: dict[int, list[int]] = {t: [] for t in targets}
    lea_hits: dict[int, list[int]] = {t: [] for t in targets}
    view = memoryview(elf_bytes)[text_off : text_off + text_sz]
    lo, hi = min(targets), max(targets)

    pos = 0
    while True:
        idx = elf_bytes.find(b"\xe8", text_off + pos, text_off + text_sz - 4)
        if idx < 0:
            break
        off = idx - text_off
        disp = struct.unpack_from("<i", view, off + 1)[0]
        dst = text_va + off + 5 + disp
        if lo <= dst <= hi and dst in call_hits:
            call_hits[dst].append(text_va + off)
        pos = off + 1

    pos = 0
    while True:
        idx = elf_bytes.find(b"\x8d", text_off + pos, text_off + text_sz - 5)
        if idx < 0:
            break
        off = idx - text_off
        if (view[off + 1] & 0xC7) == 0x05:
            disp = struct.unpack_from("<i", view, off + 2)[0]
            dst = text_va + off + 6 + disp
            if lo <= dst <= hi and dst in lea_hits:
                lea_hits[dst].append(text_va + off)
        pos = off + 1

    return call_hits, lea_hits


def verify_linux(ref: Path, meta: dict[str, dict], tools) -> dict[int, dict]:
    """Full static + Unicorn verification of all 25 stubs on Linux x86-64."""
    addr_probe, crossarch_emu, _, _, linux_oracle, _, _, _, _ = tools
    so_path = ref / "upstream/libgraphwarrust.so"
    so_bytes = so_path.read_bytes()
    ctx = addr_probe.Ctx(str(so_path))
    lo = linux_oracle.LinuxOracle()
    md = Cs(CS_ARCH_X86, CS_MODE_64)

    rel_inv: dict[int, list[int]] = {}
    for slot, target in ctx.rel.items():
        rel_inv.setdefault(target, []).append(slot)

    # Verify zero direct `call rel32` and zero RIP-relative `lea` into 0x47aae0..0x47ac60
    # (using known positive controls: 0x4eb9d0 for `call rel32`, 0x9585f8 for RIP `lea`).
    secmap = {s["name"]: s for s in crossarch_emu.elf_sections(so_bytes)}
    text_sec = secmap[".text"]
    call_hits, lea_hits = scan_x86_code_refs(
        so_bytes, text_sec["va"], text_sec["off"], text_sec["size"],
        set(ASSIGNED_ADDRS) | {0x4EB9D0, 0x9585F8},
    )
    assert len(call_hits[0x4EB9D0]) > 0, "positive control call rel32 scan failed"
    assert len(lea_hits[0x9585F8]) > 0, "positive control RIP lea scan failed"
    for addr in ASSIGNED_ADDRS:
        assert call_hits[addr] == [], f"unexpected direct call to {addr:#x}: {call_hits[addr]}"
        assert lea_hits[addr] == [], f"unexpected RIP lea to {addr:#x}: {lea_hits[addr]}"

    # Static check of all 25 FDEs, 4-insn bodies, rodata TypeId constants, and sole .rela.dyn slots.
    static_info: dict[int, dict] = {}
    for addr in ASSIGNED_ADDRS:
        fstart, fend = ctx.fde_extent(addr)
        assert (fstart, fend) == (addr, addr + 0xE), f"unexpected FDE for {addr:#x}: {(fstart, fend)}"
        code = ctx.read(addr, 0xE)
        insns = list(md.disasm(code, addr))
        assert [i.mnemonic for i in insns] == ["mov", "movups", "movups", "ret"], (addr, insns)
        assert insns[0].op_str == "rax, rdi", (addr, insns[0].op_str)
        assert insns[2].op_str == "xmmword ptr [rdi], xmm0", (addr, insns[2].op_str)
        b1 = bytes(insns[1].bytes)
        assert b1[:3] == b"\x0f\x10\x05" and len(b1) == 7, (addr, b1.hex())
        disp = struct.unpack_from("<i", b1, 3)[0]
        ro_addr = insns[1].address + insns[1].size + disp
        ro_bytes = ctx.read(ro_addr, 16)
        slots = rel_inv.get(addr, [])
        assert len(slots) == 1, f"{addr:#x} expected 1 .rela.dyn slot, got {[hex(s) for s in slots]}"
        static_info[addr] = {
            "fde": (fstart, fend),
            "ro_addr": ro_addr,
            "ro_bytes": ro_bytes,
            "rel_slot": slots[0],
        }

    assert len({v["ro_addr"] for v in static_info.values()}) == 25, "duplicate .rodata TypeId addresses"
    assert len({v["ro_bytes"] for v in static_info.values()}) == 25, "duplicate 16-byte TypeIds"

    # Dynamic Unicorn check: execute all 25 add_module, invoke vtable[3], and verify downcast hooks.
    rc = lo.module_container()
    weak = lo.alloc(8)
    lo.wq(weak, rc)
    objs: dict[str, int] = {}
    buckets_by_name: dict[str, int] = {}
    vts_by_name: dict[str, int] = {}
    by_addr: dict[int, dict] = {}
    map_keys: set[bytes] = set()
    tid_vals: set[bytes] = set()

    for name, info in meta.items():
        add_fn = info["x86"]["add"]
        size = info["size"]
        obj = lo.rc(size)
        lo.add_module(rc, add_fn, obj)
        objs[name] = obj

    for name, info in meta.items():
        obj = objs[name]
        b, = [slot for slot in lo.buckets(rc + 24, 32) if lo.rq(slot + 16) == obj]
        buckets_by_name[name] = b
        map_key = lo.rd(b, 16)
        vt = lo.rq(b + 24)
        vts_by_name[name] = vt
        drop_fn = lo.rq(vt + 0)
        vt_size = lo.rq(vt + 8)
        vt_align = lo.rq(vt + 16)
        tid_fn = lo.rq(vt + 24)

        assert 0x958398 <= vt <= 0x958698 and (vt - 0x958398) % 0x20 == 0, (name, hex(vt))
        assert vt_size == info["size"] + 8, (name, vt_size, info["size"])
        assert vt_align == 8, (name, vt_align)
        assert tid_fn in static_info, (name, hex(tid_fn))
        assert static_info[tid_fn]["rel_slot"] == vt + 0x18, (name, hex(vt + 0x18))

        out = lo.alloc(16)
        lo.wr(out, b"\x00" * 16)
        ret = lo.invoke(tid_fn, out, obj + 16)
        assert ret == out, (name, hex(ret), hex(out))
        tid_bytes = lo.rd(out, 16)
        assert tid_bytes == static_info[tid_fn]["ro_bytes"], (name, tid_bytes.hex())
        assert tid_bytes != map_key, (name, "map_key unexpectedly equal to RefCell<M> TypeId")
        map_keys.add(map_key)
        tid_vals.add(tid_bytes)

        # Verify every get_module / get_module_wk dispatches to tid_fn and compares the exact rodata addr.
        get_fn = info["x86"]["get"]
        wk_fn = info["x86"]["wk"]
        assert get_fn or wk_fn, name
        downcast_checks = []
        for kind, fn, arg, span in [
            ("get", get_fn, rc + 24, 368),
            ("wk", wk_fn, weak, 544),
        ]:
            if not fn:
                continue
            hits = []
            h = lo.uc.hook_add(UC_HOOK_CODE, lambda _uc, pc, *_: hits.append(pc), begin=tid_fn, end=tid_fn)
            got = lo.invoke(fn, arg)
            lo.uc.hook_del(h)
            assert got == obj and hits == [tid_fn], (name, kind, hex(got), hits)
            lo.wq(obj, lo.rq(obj) - 1)

            cmp_targets = []
            for ins in md.disasm(lo.rd(fn, span), fn):
                if ins.mnemonic == "pcmpeqb" and "rip" in ins.op_str:
                    raw_ins = bytes(ins.bytes)
                    d = struct.unpack_from("<i", raw_ins, len(raw_ins) - 4)[0]
                    cmp_targets.append(ins.address + ins.size + d)
            assert cmp_targets == [static_info[tid_fn]["ro_addr"]], (name, kind, cmp_targets)
            downcast_checks.append(kind)

        by_addr[tid_fn] = {
            "name": name,
            "module_path": info["module_path"],
            "size": info["size"],
            "vt_size": vt_size,
            "vt_align": vt_align,
            "vt": vt,
            "vt_slot": vt + 0x18,
            "drop_fn": drop_fn,
            "add_fn": info["x86"]["add"],
            "get_fn": get_fn,
            "wk_fn": wk_fn,
            "ro_addr": static_info[tid_fn]["ro_addr"],
            "tid_hex": tid_bytes.hex(),
            "key_hex": map_key.hex(),
            "downcast_checks": downcast_checks,
        }

    # Negative downcast check: swapping vtable to another module must reject downcast (return 0).
    names = sorted(meta)
    for i, name in enumerate(names):
        other_vt = vts_by_name[names[i - 1]]
        slot_vt = buckets_by_name[name] + 24
        orig_vt = vts_by_name[name]
        lo.wq(slot_vt, other_vt)
        get_fn = meta[name]["x86"]["get"]
        wk_fn = meta[name]["x86"]["wk"]
        if get_fn:
            assert lo.invoke(get_fn, rc + 24) == 0, (name, "get accepted wrong vtable")
        if wk_fn:
            assert lo.invoke(wk_fn, weak) == 0, (name, "wk accepted wrong vtable")
        lo.wq(slot_vt, orig_vt)

    assert set(by_addr) == set(ASSIGNED_ADDRS), "Linux 25/25 bijection failed"
    assert len(map_keys) == 25 and len(tid_vals) == 25 and not (map_keys & tid_vals)
    return by_addr


def verify_android(ref: Path, meta: dict[str, dict], tools) -> dict[str, dict]:
    """Verify all 25 Android arm64 `.symtab` `<T as core::any::Any>::type_id` entries via Unicorn."""
    _, crossarch_emu, function_collectors, _, _, _, _, module_container_oracle, _ = tools
    android_so = str(ref / "steam/android-2.0.60/libgraphwarrust.so")
    symtab = function_collectors.symbols(android_so)

    class _AndroidOracle(module_container_oracle.AndroidOracle):
        def __init__(self):
            crossarch_emu.A64.__init__(self, so=android_so)
            if hashlib.sha256(self.data).hexdigest() != module_container_oracle.ANDROID:
                raise ValueError("unexpected Android build")

    ao = _AndroidOracle()
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)

    rc = ao.module_container()
    weak = ao.alloc(8)
    ao.wq(weak, rc)
    out: dict[str, dict] = {}
    tids: set[bytes] = set()
    keys: set[bytes] = set()

    for name, info in meta.items():
        obj = ao.rc(info["size"])
        ao.add_module(rc, info["arm64"]["add"], obj)
        b, = [slot for slot in ao.buckets(rc + 24, 32) if ao.rq(slot + 16) == obj]
        map_key = ao.rd(b, 16)
        vt = ao.rq(b + 24)
        vt_size = ao.rq(vt + 8)
        vt_align = ao.rq(vt + 16)
        tid_fn = ao.rq(vt + 24)

        assert vt_size == info["size"] + 8 and vt_align == 8, (name, vt_size, vt_align)
        assert symtab.get(tid_fn) == "<T as core::any::Any>::type_id", (name, hex(tid_fn), symtab.get(tid_fn))
        insns = list(md.disasm(ao.rd(tid_fn, 20), tid_fn))
        assert [i.mnemonic for i in insns] == ["adrp", "add", "ldr", "str", "ret"], (name, insns)
        assert insns[3].op_str == "q0, [x8]", (name, insns[3].op_str)

        buf = ao.alloc(16)
        ao.wr(buf, b"\x00" * 16)
        ao.call(tid_fn, [obj + 16], sret=buf, max_steps=1000)
        tid_bytes = ao.rd(buf, 16)
        assert tid_bytes != b"\x00" * 16 and tid_bytes != map_key
        tids.add(tid_bytes)
        keys.add(map_key)

        get_fn = info["arm64"]["get"]
        wk_fn = info["arm64"]["wk"]
        hits = []
        h = ao.uc.hook_add(UC_HOOK_CODE, lambda _uc, pc, *_: hits.append(pc), begin=tid_fn, end=tid_fn)
        got = ao.invoke(get_fn, rc + 24) if get_fn else ao.invoke(wk_fn, weak)
        ao.uc.hook_del(h)
        assert got == obj and hits == [tid_fn], (name, hex(got), hits)
        ao.wq(obj, ao.rq(obj) - 1)

        out[name] = {
            "tid_fn": tid_fn,
            "vt": vt,
            "vt_size": vt_size,
            "tid_hex": tid_bytes.hex(),
            "sym": symtab[tid_fn],
        }

    assert len({v["tid_fn"] for v in out.values()}) == 25
    assert len(tids) == 25 and len(keys) == 25 and not (tids & keys)
    return out


def verify_macos(ref: Path, meta: dict[str, dict], tools) -> dict[str, dict[str, dict]]:
    """Verify all 25 macOS x86_64 and arm64 v0 demangled RefCell<M>::type_id symbols via Unicorn."""
    _, _, _, itch_reference, _, macos_module_check, macos_symbols, _, _ = tools
    dylib_path = ref / "macos" / itch_reference.DYLIB
    imgs = macos_symbols.images(dylib_path)
    results: dict[str, dict[str, dict]] = {}

    for arch in ("x86_64", "arm64"):
        mach = imgs[arch]
        addr2syms: dict[int, list[str]] = {}
        for sym, addrs in mach.names.items():
            for a in addrs:
                addr2syms.setdefault(a, []).append(sym)
        add_map = macos_module_check.specializations(
            mach, "graphwar_module_container::GraphwarModuleContainer", "add_module"
        )
        assert set(add_map) == set(meta), (arch, set(add_map) ^ set(meta))
        emu = macos_module_check.Modules(mach)
        rc = emu.module_container()
        arch_out: dict[str, dict] = {}
        tids: set[bytes] = set()

        for name, info in meta.items():
            obj = emu.rc(4096)
            emu.add_module(rc, add_map[name], obj)
            b, = [slot for slot in emu.buckets(rc + 24, 32) if emu.rq(slot + 16) == obj]
            vt = emu.rq(b + 24)
            vt_size = emu.rq(vt + 8)
            vt_align = emu.rq(vt + 16)
            tid_fn = emu.rq(vt + 24)

            assert vt_size == info["size"] + 8 and vt_align == 8, (arch, name, vt_size, vt_align)
            expected_sym = (
                f"<core::cell::RefCell<graphwarrust::{info['module_path']}::{name}>"
                f" as core::any::Any>::type_id"
            )
            syms = addr2syms.get(tid_fn, [])
            assert syms == [expected_sym], (arch, name, hex(tid_fn), syms, expected_sym)

            # Execute macOS vtable[3] in Unicorn to verify 25 distinct 16-byte TypeIds.
            buf = emu.alloc(16)
            emu.wr(buf, b"\x00" * 16)
            if arch == "x86_64":
                ret = emu.invoke(tid_fn, buf, obj + 16)
                assert ret == buf, (arch, name, hex(ret), hex(buf))
            else:
                emu.uc.reg_write(a64c.UC_ARM64_REG_X8, buf)
                emu.invoke(tid_fn, obj + 16)
            tid_bytes = emu.rd(buf, 16)
            assert tid_bytes != b"\x00" * 16
            tids.add(tid_bytes)

            arch_out[name] = {
                "tid_fn": tid_fn,
                "vt": vt,
                "vt_size": vt_size,
                "sym": expected_sym,
                "tid_hex": tid_bytes.hex(),
            }

        assert len({v["tid_fn"] for v in arch_out.values()}) == 25
        assert len(tids) == 25
        results[arch] = arch_out

    return results


def verify_windows(meta: dict[str, dict], tools) -> dict:
    """Verify all 25 Windows COFF add_module -> vtable -> Any::type_id stubs via Unicorn."""
    _, _, _, _, _, _, _, _, windows_machine = tools
    w = windows_machine.WindowsMachine()
    md = Cs(CS_ARCH_X86, CS_MODE_64)

    win_adds = sorted(
        pc
        for pc, names in w.text.items()
        if any("GraphwarModuleContainer" in n and "add_module" in n for n in names)
    )
    assert len(win_adds) == 25, f"expected 25 Windows add_module symbols, got {len(win_adds)}"

    tid_pcs: set[int] = set()
    tid_vals: set[bytes] = set()
    vt_sizes: list[int] = []

    for pc in win_adds:
        found = None
        for ins in md.disasm(w.rd(pc, 160), pc):
            if ins.mnemonic == "lea" and "rip" in ins.op_str:
                raw_ins = bytes(ins.bytes)
                disp = struct.unpack_from("<i", raw_ins, len(raw_ins) - 4)[0]
                target = ins.address + ins.size + disp
                if w.pe.image_base <= target < w.pe.image_base + w.pe.size_of_image - 32:
                    slot3 = w.rq(target + 24)
                    syms = [n for n in w.text.get(slot3, ()) if "core..any..Any" in n and "type_id" in n]
                    if syms:
                        found = (target, w.rq(target + 8), w.rq(target + 16), slot3, syms[0])
                        break
        assert found is not None, f"no dyn Any vtable found in Windows add_module {pc:#x}"
        vt, vt_size, vt_align, tid_fn, _sym = found
        assert vt_align == 8, (hex(pc), vt_align)

        insns = list(md.disasm(w.rd(tid_fn, 14), tid_fn))
        assert [i.mnemonic for i in insns] == ["mov", "movups", "movups", "ret"], (hex(tid_fn), insns)
        assert insns[0].op_str == "rax, rcx" and insns[2].op_str == "xmmword ptr [rcx], xmm0"

        buf = w.alloc(16)
        w.wr(buf, b"\x00" * 16)
        rax, _ = w.invoke(tid_fn, buf, 0)
        assert rax == buf
        tid_bytes = w.rd(buf, 16)
        assert tid_bytes != b"\x00" * 16
        tid_pcs.add(tid_fn)
        tid_vals.add(tid_bytes)
        vt_sizes.append(vt_size)

    assert len(tid_pcs) == 25 and len(tid_vals) == 25
    # Compare size multiset against Linux/Android/macOS (24 exact matches + 1 Windows +8B layout delta: 136 -> 144).
    unix_sizes = Counter(info["size"] + 8 for info in meta.values())
    win_counter = Counter(vt_sizes)
    assert sum((unix_sizes & win_counter).values()) == 24
    assert (unix_sizes - win_counter) == Counter({136: 1})
    assert (win_counter - unix_sizes) == Counter({144: 1})
    return {"count": 25, "distinct_pcs": len(tid_pcs), "distinct_tids": len(tid_vals)}


def build_rows(linux: dict[int, dict], android: dict[str, dict], macos: dict[str, dict[str, dict]]) -> list[list[str]]:
    """Build deterministic TSV rows strictly from live verified binary evidence."""
    rows: list[list[str]] = []
    for idx, addr in ASSIGNED_ROWS:
        lx = linux[addr]
        name = lx["name"]
        an = android[name]
        mx = macos["x86_64"][name]
        ma = macos["arm64"][name]

        symbol = mx["sym"]
        assert symbol == ma["sym"]

        get_part = f"get_module={lx['get_fn']:#x}" if lx["get_fn"] else "get_module=none"
        wk_part = f"get_module_wk={lx['wk_fn']:#x}" if lx["wk_fn"] else "get_module_wk=none"
        owner = (
            f"vtable={lx['vt']:#x}[+0x18]@{lx['vt_slot']:#x}; "
            f"add_module={lx['add_fn']:#x}; {get_part}; {wk_part}"
        )
        detail = (
            f"Linux FDE={addr:#x}..{addr + 0xe:#x}(14B 4-insn mov/movups/movups/ret, 0 direct calls, "
            f"sole .rela.dyn={lx['vt_slot']:#x}); vt={lx['vt']:#x} drop={lx['drop_fn']:#x} "
            f"sz={lx['vt_size']}(RefCell<{name}>={lx['size']}+8) align={lx['vt_align']}; "
            f"Unicorn TypeId={lx['tid_hex']}==.rodata@{lx['ro_addr']:#x}==downcast pcmpeqb "
            f"({'/'.join(lx['downcast_checks'])}) != map_key={lx['key_hex']}; "
            f"Android arm64 tid_fn={an['tid_fn']:#x} vt={an['vt']:#x} sz={an['vt_size']} sym={an['sym']}; "
            f"macOS x86_64={mx['tid_fn']:#x} arm64={ma['tid_fn']:#x} exact v0 sym"
        )
        rows.append([
            idx,
            f"{addr:#x}",
            "resolved",
            "na:std-mono",
            "spec-any-type-id",
            symbol,
            owner,
            "逐位",
            detail,
            "-",
        ])
    return rows


def render_tsv(rows: list[list[str]]) -> str:
    lines = ["\t".join(HEADER)]
    for row in rows:
        assert len(row) == len(HEADER)
        assert all("\t" not in cell and "\n" not in cell for cell in row)
        lines.append("\t".join(row))
    return "\n".join(lines) + "\n"


def validate_tsv_schema(path: Path) -> tuple[int, int]:
    """Validate TSV headers, exact 25 assigned rows, and allowed enum values."""
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        assert reader.fieldnames == HEADER, f"bad header: {reader.fieldnames}"
        rows = list(reader)
    assert len(rows) == 25, f"expected 25 rows, got {len(rows)}"
    got_pairs = [(r["idx"], int(r["addr"], 16)) for r in rows]
    assert got_pairs == ASSIGNED_ROWS, "assigned (idx, addr) mismatch"

    resolved = unresolved = 0
    for r in rows:
        assert r["verdict"] in ("resolved", "unresolved"), r
        assert r["evidence_grade"] in ("逐位", "观测", "推断", "未知"), r
        if r["verdict"] == "resolved":
            assert r["proposed_cls"] == "na:std-mono", r
            assert r["proposed_sub"] == "spec-any-type-id", r
            assert r["evidence_grade"] in ("逐位", "观测"), r
            assert r["unresolved_reason"] == "-", r
            resolved += 1
        else:
            assert r["proposed_cls"] == "real-missing", r
            assert r["proposed_sub"] == "unresolved", r
            assert r["unresolved_reason"] and r["unresolved_reason"] != "-", r
            unresolved += 1
    return resolved, unresolved


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="verify live binaries and match TSV byte-for-byte")
    mode.add_argument("--write", action="store_true", help="verify live binaries and write TSV")
    args = parser.parse_args()

    if not __debug__:
        raise SystemExit("Python assertions must be enabled (do not run with -O)")

    ref = find_reference_dir()
    tools = bind_tools(ref)
    meta = load_module_meta()

    linux = verify_linux(ref, meta, tools)
    android = verify_android(ref, meta, tools)
    macos = verify_macos(ref, meta, tools)
    win = verify_windows(meta, tools)

    rows = build_rows(linux, android, macos)
    rendered = render_tsv(rows).encode("utf-8")

    if args.write:
        TSV_PATH.write_bytes(rendered)
    else:
        if not TSV_PATH.is_file():
            raise SystemExit(f"missing fixture: {TSV_PATH}")
        actual = TSV_PATH.read_bytes()
        if actual != rendered:
            raise SystemExit(f"{TSV_PATH} differs from live binary verification (re-run with --write)")

    resolved, unresolved = validate_tsv_schema(TSV_PATH)
    digest = hashlib.sha256(rendered).hexdigest()[:16]
    print(
        f"audit194_g1_typeid: PASS | total={resolved + unresolved} resolved={resolved} "
        f"unresolved={unresolved} | linux=25/25 android=25/25 macos_x86_64=25/25 "
        f"macos_arm64=25/25 windows={win['distinct_pcs']}/25 | sha256={digest}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
