#!/usr/bin/env python3
"""Independent multi-platform binary verifier for Campaign v3 Task E9 (E_gdext, 70 targets).

Audits all 70 frozen `U ∩ G` FDEs pre-classified as `gdext_glue` directly against the
read-only original binaries under `.reference/`:
  - Linux x86_64 ELF:    .reference/game/libgraphwarrust.so
  - macOS x86_64 Mach-O: .reference/macos/libgraphwarrust-x86_64.dylib
  - macOS arm64 Mach-O:  .reference/macos/libgraphwarrust-arm64.dylib
  - Android arm64 ELF:   .reference/steam/android-2.0.60/libgraphwarrust.so
  - Windows x86_64 PE:   .reference/windows/graphwarrust-2.0.60.dll

Zero circular reads of `global_triage.tsv`, zero `.agent-work` dependency,
zero `assert` statements (`python -O` safe), `< 75 KB`, includes negative tamper tests.

Usage:
  .reference/venv/bin/python re/tools/v3_task_e_gdext.py --write
  .reference/venv/bin/python -O re/tools/v3_task_e_gdext.py --check
"""
from __future__ import annotations

import argparse
import ast
import collections
import csv
import hashlib
import struct
import subprocess
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

SCRIPT_PATH = Path(__file__).resolve()
REPO_ROOT = SCRIPT_PATH.parents[2]
TSV_PATH = REPO_ROOT / "re" / "fixtures" / "v3_task_e_gdext.tsv"

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
EXPECTED_TEXT_FDES = 13426
MAX_SCRIPT_BYTES = 75 * 1024
VALID_ALIGNS = frozenset((1, 2, 4, 8, 16, 32, 64))

HEADER = [
    "addr", "bucket", "fde_start", "fde_end", "fde_size",
    "verdict", "proposed_cls", "sub", "attributed", "concrete_symbol",
    "inner_certainty", "preclass_family_v2", "preclass_overturned",
    "src_gap", "owner_or_caller", "evidence_grade", "evidence_detail",
]
VALID_VERDICTS = frozenset(("resolved", "unknown"))
VALID_CLS = frozenset(("implemented", "real-missing", "na:std-mono", "na:gdext-glue", "na:other", "unknown"))
VALID_ATTRIBUTED = frozenset(("gdext-glue", "drop-glue", "generic-monomorphization", "third-party", "unknown"))
VALID_CERTAINTY = frozenset(("unique", "closed-icf", "partial", "family-only", "n/a"))
VALID_GRADES = frozenset(("逐位", "观测", "推断", "未知"))

ASSIGNED_ADDRS = (
    0x3B7460, 0x3B7A80, 0x3BA2D0, 0x3BB1D0, 0x4059B0, 0x406020, 0x4065F0,
    0x406770, 0x40AF80, 0x40B290, 0x40B380, 0x435BD0, 0x435EE0, 0x436240,
    0x4802C0, 0x480530, 0x4805F0, 0x480630, 0x4B13A0, 0x4D9BA0, 0x4DB1D0,
    0x4DE210, 0x500580, 0x887C10, 0x887FB0, 0x888000, 0x8886F0, 0x888A30,
    0x888F10, 0x889250, 0x889590, 0x889660, 0x889800, 0x8899A0, 0x889DB0,
    0x889E80, 0x88A0F0, 0x88C7C0, 0x88C950, 0x88FE30, 0x88FFB0, 0x8C04E0,
    0x8C0550, 0x8C1980, 0x8C1AD0, 0x8C1EE0, 0x8C2420, 0x8C50B0, 0x8C5120,
    0x8C5190, 0x8C5200, 0x8C5270, 0x8C5580, 0x8C5620, 0x8C5DE0, 0x8C6190,
    0x8CC55E, 0x8CF1B0, 0x8CF2B0, 0x8D3780, 0x8D51C0, 0x8D51F0, 0x8D5420,
    0x8D5A40, 0x8D5C90, 0x8D6C80, 0x8DB940, 0x8DC0A0, 0x8DC110, 0x8DC1C0,
)
EXPECTED_TARGET_SET_SHA256 = hashlib.sha256(
    "\n".join(f"0x{a:06x}" for a in ASSIGNED_ADDRS).encode("ascii")
).hexdigest()

GC = "godot_core"
GF = "godot_ffi"
GW = "graphwarrust"
GS = f"{GC}::builtin::strings::gstring::GString"
SN = f"{GC}::builtin::strings::string_name::StringName"
VAR = f"{GC}::builtin::variant::Variant"
COW = f"{GC}::meta::args::cow_arg::CowArg"
CID = f"{GC}::meta::class_id::ClassId"
CERR = f"{GC}::meta::error::convert_error::ConvertError"
PA = f"{GC}::builtin::collections::packed_array::PackedArray"
VTYPE = f"{GF}::gen::central::VariantType"

CLASS_RUST_PATHS = {
    "AudioStream": f"{GC}::gen::classes::audio_stream::re_export::AudioStream",
    "GraphwarLanVBox": f"{GW}::graphwar_lan_vbox::GraphwarLanVBox",
    "GraphwarAdSwitch": f"{GW}::graphwar_ad_switch::GraphwarAdSwitch",
    "GraphwarLongPressAnimation": f"{GW}::graphwar_long_press_animation::GraphwarLongPressAnimation",
    "DisplayServer": f"{GC}::gen::classes::display_server::re_export::DisplayServer",
    "TextEdit": f"{GC}::gen::classes::text_edit::re_export::TextEdit",
    "ProjectSettings": f"{GC}::gen::classes::project_settings::re_export::ProjectSettings",
    "ResourceLoader": f"{GC}::gen::classes::resource_loader::re_export::ResourceLoader",
    "PackedScene": f"{GC}::gen::classes::packed_scene::re_export::PackedScene",
    "Viewport": f"{GC}::gen::classes::viewport::re_export::Viewport",
    "Window": f"{GC}::gen::classes::window::re_export::Window",
    "ImageTexture": f"{GC}::gen::classes::image_texture::re_export::ImageTexture",
    "Label": f"{GC}::gen::classes::label::re_export::Label",
    "SceneTree": f"{GC}::gen::classes::scene_tree::re_export::SceneTree",
    "Script": f"{GC}::gen::classes::script::re_export::Script",
}

RTTI_TARGETS = frozenset((
    0x4059B0, 0x406020, 0x4065F0, 0x406770, 0x8886F0, 0x888A30, 0x888F10,
    0x889250, 0x889590, 0x889660, 0x889800, 0x8899A0, 0x889DB0, 0x889E80, 0x88A0F0,
))


class VerificationError(RuntimeError):
    """Raised on any verification invariant failure (never uses assert)."""


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise VerificationError(msg)


def size_bucket(sz: int) -> str:
    for hi, b in ((64, "G1"), (128, "G2"), (256, "G3"), (512, "G4"), (1024, "G5")):
        if sz <= hi:
            return b
    return "G6"


def find_reference_dir() -> Path:
    direct = REPO_ROOT / ".reference"
    if direct.is_dir():
        return direct
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
        cand = (REPO_ROOT / common).resolve().parent / ".reference"
        if cand.is_dir():
            return cand
    except (OSError, subprocess.CalledProcessError):
        pass
    raise FileNotFoundError("cannot locate .reference directory")


class LinuxElf:
    """Self-contained ELF64 parser + FDE / relocation / Capstone / ClassId analyzer."""

    def __init__(self, path: Path):
        self.d = path.read_bytes()
        sha = hashlib.sha256(self.d).hexdigest()
        check(sha == LINUX_SO_SHA256, f"Linux .so sha256 mismatch: {sha}")

        shoff, = struct.unpack_from("<Q", self.d, 0x28)
        shent, shnum, shstr = struct.unpack_from("<HHH", self.d, 0x3A)
        raw = [struct.unpack_from("<IIQQQQIIQQ", self.d, shoff + i * shent) for i in range(shnum)]
        so = raw[shstr][4]
        self.secs = {
            self.d[so + r[0] : self.d.index(b"\0", so + r[0])].decode(): dict(addr=r[3], off=r[4], size=r[5])
            for r in raw
        }
        phoff, = struct.unpack_from("<Q", self.d, 0x20)
        phent, phnum = struct.unpack_from("<HH", self.d, 0x36)
        self.segs = [
            (va, off, fsz) for i in range(phnum)
            for t, _, off, va, _, fsz, _, _ in [struct.unpack_from("<IIQQQQQQ", self.d, phoff + i * phent)]
            if t == 1
        ]
        ds, st = self.secs[".dynsym"], self.secs[".dynstr"]
        syms = [
            self.d[st["off"] + nm : self.d.index(b"\0", st["off"] + nm)].decode()
            for i in range(ds["size"] // 24)
            for nm, in [struct.unpack_from("<I", self.d, ds["off"] + i * 24)]
        ]
        self.rela: dict[int, tuple[int, str, int]] = {}
        self.reloc_by_target: dict[int, list[int]] = collections.defaultdict(list)
        for sec in (".rela.dyn", ".rela.plt"):
            if sec in self.secs:
                r = self.secs[sec]
                for i in range(r["size"] // 24):
                    off, info, add = struct.unpack_from("<QQq", self.d, r["off"] + i * 24)
                    rtype, sidx = info & 0xFFFFFFFF, info >> 32
                    self.rela[off] = (rtype, syms[sidx] if sidx else "", add)
                    if rtype == 8:
                        self.reloc_by_target[add].append(off)
        pc = self.rela.get(0x9BAC98)
        check(pc is not None and pc[0] == 8 and pc[2] == 0x3C2530, f"positive control GOT 0x9bac98 failed: {pc}")

        self.cs = Cs(CS_ARCH_X86, CS_MODE_64)
        self.cs.detail = True
        self.plt_syms: dict[int, str] = {}
        if ".plt" in self.secs and ".rela.plt" in self.secs:
            plt = self.secs[".plt"]
            for ins in self.cs.disasm(self.rd(plt["addr"], plt["size"]), plt["addr"]):
                if ins.mnemonic == "jmp" and ins.operands and ins.operands[0].type == X86_OP_MEM and ins.operands[0].mem.base == X86_REG_RIP:
                    slot = ins.address + ins.size + ins.operands[0].mem.disp
                    if slot in self.rela and self.rela[slot][1]:
                        self.plt_syms[ins.address] = self.rela[slot][1]
                        if ins.address >= plt["addr"] + 4:
                            self.plt_syms[ins.address - 4] = self.rela[slot][1]

        h, ef = self.secs[".eh_frame_hdr"], self.secs[".eh_frame"]
        n, = struct.unpack_from("<I", self.d, h["off"] + 8)
        self.fdes: dict[int, tuple[int, int]] = {}
        for i in range(n):
            fde_va = h["addr"] + struct.unpack_from("<i", self.d, h["off"] + 16 + 8 * i)[0]
            _, _, pc_rel, pc_rng = struct.unpack_from("<IIii", self.d, ef["off"] + (fde_va - ef["addr"]))
            pc_begin = fde_va + 8 + pc_rel
            self.fdes[pc_begin] = (pc_begin, pc_begin + pc_rng)

        text = self.secs[".text"]
        self.t_lo, self.t_hi = text["addr"], text["addr"] + text["size"]
        self.text_fdes = sorted(a for a in self.fdes if self.t_lo <= a < self.t_hi)
        check(len(self.text_fdes) == EXPECTED_TEXT_FDES, f"expected {EXPECTED_TEXT_FDES} .text FDEs, got {len(self.text_fdes)}")
        self.vtable_ranges = [
            (self.secs[nm]["addr"], self.secs[nm]["addr"] + self.secs[nm]["size"])
            for nm in (".data.rel.ro", ".data") if nm in self.secs
        ]
        self._callers: dict[int, list[int]] | None = None
        self._leas: dict[int, list[int]] | None = None
        self._slot_users: dict[int, list[int]] | None = None

    def rd(self, va: int, n: int) -> bytes:
        for v, o, f in self.segs:
            if v <= va < v + f:
                return self.d[o + va - v : o + va - v + n]
        return b""

    def u64(self, va: int) -> int:
        b = self.rd(va, 8)
        return int.from_bytes(b, "little") if len(b) == 8 else -1

    def reloc(self, va: int) -> int | None:
        r = self.rela.get(va)
        return r[2] if (r and r[0] == 8) else None

    def is_rust_vtable_header(self, va: int) -> bool:
        if (va & 7) != 0 or not any(lo <= va and va + 24 < hi for lo, hi in self.vtable_ranges):
            return False
        if (va + 8) in self.rela or (va + 16) in self.rela:
            return False
        dr, sz, al, m0 = self.reloc(va), self.u64(va + 8), self.u64(va + 16), self.reloc(va + 24)
        drop_ok = (dr is not None and self.t_lo <= dr < self.t_hi) or (va not in self.rela and self.u64(va) == 0)
        return drop_ok and 0 <= sz <= 0x100000 and al in VALID_ALIGNS and (sz == 0 or sz % al == 0) and m0 is not None and self.t_lo <= m0 < self.t_hi

    def disasm_at(self, va: int, n: int = 160) -> list:
        if va in self.fdes:
            lo, hi = self.fdes[va]
            return list(self.cs.disasm(self.rd(lo, hi - lo), lo))
        return list(self.cs.disasm(self.rd(va, n), va))

    @staticmethod
    def rip_target(ins) -> int | None:
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                return ins.address + ins.size + op.mem.disp
        return None

    def fn_locs(self, va: int) -> str:
        out = []
        for ins in self.disasm_at(va):
            if ins.mnemonic in ("lea", "mov"):
                t = self.rip_target(ins)
                if t is None:
                    continue
                raw = self.rd(t, 24)
                if len(raw) < 24:
                    continue
                fptr, flen, line, col = struct.unpack_from("<QQII", raw, 0)
                rt = self.reloc(t)
                if rt is not None:
                    fptr = rt
                if 4 <= flen <= 256 and 1 <= line <= 100000 and 1 <= col <= 2000:
                    sraw = self.rd(fptr, flen)
                    if len(sraw) == flen and all(32 <= b < 127 for b in sraw) and b".rs" in sraw:
                        out.append(f"{sraw.decode('ascii')}:{line}:{col}")
        return " ".join(out)

    def fn_features(self, va: int) -> dict:
        lo, hi = self.fdes[va]
        callees, plt_calls, iface_offs, rip_addrs, rip_relocs, imms = [], [], [], [], [], []
        mnems: set[str] = set()
        for ins in self.disasm_at(va):
            mnems.add(ins.mnemonic)
            if ins.mnemonic in ("call", "jmp") and ins.operands:
                op0 = ins.operands[0]
                if op0.type == X86_OP_IMM and not (lo <= op0.imm < hi):
                    (plt_calls.append(self.plt_syms[op0.imm]) if op0.imm in self.plt_syms else callees.append(op0.imm))
                elif op0.type == X86_OP_MEM:
                    if op0.mem.base == X86_REG_RIP:
                        slot = ins.address + ins.size + op0.mem.disp
                        rt = self.reloc(slot)
                        if rt is not None:
                            callees.append(rt)
                        elif slot in self.rela and self.rela[slot][1]:
                            plt_calls.append(self.rela[slot][1])
                    elif op0.mem.disp > 0:
                        iface_offs.append(op0.mem.disp)
            else:
                t = self.rip_target(ins)
                if t is not None:
                    rip_addrs.append(t)
                    rt = self.reloc(t)
                    if rt is not None:
                        rip_relocs.append(rt)
                for op in ins.operands:
                    if op.type == X86_OP_IMM:
                        imms.append(op.imm)
        return dict(callees=callees, plt_calls=plt_calls, iface_offs=iface_offs,
                    rip_addrs=rip_addrs, rip_relocs=rip_relocs, imms=imms, mnems=mnems)

    def scan_refs(self, watch: frozenset[int], watch_slots: frozenset[int]) -> None:
        got_map = {slot: tgt for tgt in watch for slot in self.reloc_by_target.get(tgt, [])}
        all_slots = set(got_map) | set(watch_slots)
        callers: dict[int, list[int]] = collections.defaultdict(list)
        leas: dict[int, list[int]] = collections.defaultdict(list)
        slot_users: dict[int, list[int]] = collections.defaultdict(list)
        for s in self.text_fdes:
            lo, hi = self.fdes[s]
            for ins in self.cs.disasm(self.rd(lo, hi - lo), lo):
                if ins.mnemonic in ("call", "jmp") and ins.operands:
                    op0 = ins.operands[0]
                    if op0.type == X86_OP_IMM and op0.imm in watch and s != op0.imm:
                        callers[op0.imm].append(s)
                    elif op0.type == X86_OP_MEM and op0.mem.base == X86_REG_RIP:
                        slot = ins.address + ins.size + op0.mem.disp
                        if slot in got_map:
                            callers[got_map[slot]].append(s)
                elif ins.mnemonic in ("lea", "mov") and len(ins.operands) == 2:
                    op1 = ins.operands[1]
                    if op1.type == X86_OP_MEM and op1.mem.base == X86_REG_RIP:
                        t = ins.address + ins.size + op1.mem.disp
                        if ins.mnemonic == "lea" and t in watch:
                            leas[t].append(s)
                        if t in all_slots:
                            slot_users[t].append(s)
        self._callers, self._leas, self._slot_users = callers, leas, slot_users

    def callers_of(self, va: int) -> list[int]:
        return sorted(set(self._callers.get(va, [])))

    def call_sites_of(self, va: int) -> int:
        return len(self._callers.get(va, []))

    def leas_of(self, va: int) -> list[int]:
        return sorted(set(self._leas.get(va, [])))

    def slot_users_of(self, slot: int) -> list[int]:
        return sorted(set(self._slot_users.get(slot, [])))

    def decode_check_rtti_class(self, fde_va: int) -> tuple[int, str]:
        feat = self.fn_features(fde_va)
        check(0x8BC210 in feat["callees"] and 0x8A3BF0 in feat["callees"], f"{fde_va:#x}: missing check_rtti callees")
        helper = next((c for c in feat["callees"] if c not in (0x8BC210, 0x8A3BF0, 0x528070, 0x94B340)), None)
        check(helper is not None, f"{fde_va:#x}: missing ClassId helper")

        def from_vt(vt: int) -> str | None:
            fn_va = self.reloc(vt + 0x18)
            if fn_va is None:
                return None
            fins = self.disasm_at(fn_va, 200)
            for idx, fi in enumerate(fins):
                if fi.mnemonic == "lea":
                    ptr = self.rip_target(fi)
                    if ptr is None:
                        continue
                    for nxt in fins[max(0, idx - 2) : idx + 8]:
                        if nxt.mnemonic == "mov" and len(nxt.operands) == 2 and nxt.operands[1].type == X86_OP_IMM:
                            ln = nxt.operands[1].imm
                            if 2 <= ln <= 64:
                                raw = self.rd(ptr, ln)
                                if len(raw) == ln and all(32 <= b < 127 for b in raw):
                                    return raw.decode("ascii")
            return None

        for ins in self.disasm_at(helper, 160):
            if ins.mnemonic == "lea" and ins.op_str.startswith("rcx, [rip"):
                vt = self.rip_target(ins)
                if vt is not None:
                    res = from_vt(vt)
                    if res:
                        return helper, res
            if ins.mnemonic == "call" and ins.operands and ins.operands[0].type == X86_OP_IMM:
                for ins2 in self.disasm_at(ins.operands[0].imm, 160):
                    if ins2.mnemonic == "lea" and ins2.op_str.startswith("rcx, [rip"):
                        vt = self.rip_target(ins2)
                        if vt is not None:
                            res = from_vt(vt)
                            if res:
                                return helper, res
        raise VerificationError(f"cannot decode ClassId from {fde_va:#x} via {helper:#x}")


class CrossPlatformSymbols:
    """Loads read-only symbol tables from macOS x86_64/arm64, Android arm64, and Windows PE."""

    def __init__(self, ref: Path):
        paths = (
            ref / "macos" / "libgraphwarrust-x86_64.dylib",
            ref / "macos" / "libgraphwarrust-arm64.dylib",
            ref / "steam" / "android-2.0.60" / "libgraphwarrust.so",
            ref / "windows" / "graphwarrust-2.0.60.dll",
        )
        for p in paths:
            check(p.is_file(), f"missing cross-platform binary: {p}")
        self.mac_x64 = self._macho_syms(paths[0])
        self.mac_arm = self._macho_syms(paths[1])
        self.and_syms = self._nm_syms(paths[2])
        self.win_syms = self._nm_syms(paths[3])

    @staticmethod
    def _macho_syms(path: Path) -> dict[str, list[int]]:
        d = path.read_bytes()
        check(struct.unpack_from("<I", d, 0)[0] == 0xFEEDFACF, f"bad Mach-O magic in {path}")
        ncmds, = struct.unpack_from("<I", d, 16)
        off, symoff, nsyms, stroff = 32, 0, 0, 0
        for _ in range(ncmds):
            cmd, cmdsize = struct.unpack_from("<II", d, off)
            if cmd == 0x2:
                symoff, nsyms, stroff, _ = struct.unpack_from("<IIII", d, off + 8)
                break
            off += cmdsize
        pairs = []
        for i in range(nsyms):
            sx, nt, ns, _, nv = struct.unpack_from("<IBBHQ", d, symoff + i * 16)
            if (nt & 0x0E) == 0x0E and ns != 0 and nv != 0 and sx != 0:
                nm = d[stroff + sx : d.index(b"\0", stroff + sx)].decode("ascii", "replace")
                pairs.append((nv, nm[1:] if nm.startswith("__R") else nm))
        dem = subprocess.check_output(["llvm-cxxfilt"], input="\n".join(n for _, n in pairs) + "\n", text=True).splitlines()
        check(len(dem) == len(pairs), f"demangle mismatch in {path}")
        out: dict[str, list[int]] = collections.defaultdict(list)
        for (va, _), dm in zip(pairs, dem):
            out[dm].append(va)
        return {k: sorted(set(v)) for k, v in out.items()}

    @staticmethod
    def _nm_syms(path: Path) -> dict[str, list[int]]:
        out: dict[str, list[int]] = collections.defaultdict(list)
        for ln in subprocess.check_output(["nm", "-nC", str(path)], text=True, errors="ignore").splitlines():
            p = ln.split(None, 2)
            if len(p) == 3 and p[1] in ("t", "T", "w", "W"):
                try:
                    out[p[2]].append(int(p[0], 16))
                except ValueError:
                    pass
        return {k: sorted(set(v)) for k, v in out.items()}

    def witness(self, mac_exact: str | None = None, and_sub: str | None = None, win_sub: str | None = None, arm_exact: str | None = None) -> str:
        parts = []
        if mac_exact:
            vas = self.mac_x64.get(mac_exact, [])
            check(bool(vas), f"missing macOS_x64 symbol: {mac_exact}")
            parts.append("macOS_x64=" + "/".join(f"0x{v:x}" for v in vas[:2]))
        if arm_exact:
            vas = self.mac_arm.get(arm_exact, [])
            check(bool(vas), f"missing macOS_arm64 symbol: {arm_exact}")
            parts.append("macOS_arm64=" + "/".join(f"0x{v:x}" for v in vas[:2]))
        if and_sub:
            vas = sorted({v for k, vs in self.and_syms.items() if and_sub in k for v in vs})
            check(bool(vas), f"missing Android symbol matching: {and_sub}")
            parts.append(f"Android=0x{vas[0]:x}")
        if win_sub:
            vas = sorted({v for k, vs in self.win_syms.items() if win_sub in k for v in vs})
            check(bool(vas), f"missing Windows symbol matching: {win_sub}")
            parts.append(f"Win=0x{vas[0]:x}")
        return "; ".join(parts)


def ptrcall_sym(params: str, ret: str) -> str:
    return (
        f"<{params} as {GC}::meta::param_tuple::OutParamTuple>::with_type_pointers::<"
        f"{GC}::meta::signature::pack_ptrcall_args<{params}, {ret}, "
        f"<{GC}::meta::signature::Signature<{params}, {ret}>>::out_class_ptrcall::{{closure#0}}>::{{closure#0}}, {ret}>"
    )


def fold_sym(elem: str, map_fn: str, out_t: str) -> str:
    it = f"core::iter::adapters::map::Map<core::slice::iter::Iter<{elem}>, {map_fn}>"
    return (
        f"<{it} as core::iter::traits::iterator::Iterator>::fold::<(), "
        f"core::iter::traits::iterator::Iterator::for_each::call<{out_t}, "
        f"<alloc::vec::Vec<{out_t}>>::extend_trusted<{it}>::{{closure#0}}>::{{closure#0}}>"
    )


def check_grow_caller(elf: LinuxElf, xp: CrossPlatformSymbols) -> str:
    # Keep the caller of RawVecInner::grow_amortized distinct from the interface loader.
    ops = {i.address: i for i in elf.disasm_at(0x8D63F0)}
    check(elf.reloc(0x9BBC90) == 0x8D63F0 and elf.callers_of(0x8D63F0) == [
        0x44C830, 0x44CA10, 0x44D410, 0x44D540], "strip_module_paths callers")
    for pointer, length in ((0x8D6564, 0x8D654F), (0x8D6AC9, 0x8D6AD8)):
        check(ops[pointer].mnemonic == "lea" and ops[pointer].op_str.startswith("rcx, ")
              and elf.rip_target(ops[pointer]) == 0x2A2AF1 and elf.rd(0x2A2AF1, 2) == b"::"
              and (ops[length].mnemonic, ops[length].op_str) == ("mov", "r8d, 2"), "module path separator")
    calls = [pc for pc, i in ops.items() if i.mnemonic == "call"
             and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == 0x8DC1C0]
    check(calls == [0x8D6943, 0x8D6968, 0x8D698F, 0x8D6A50, 0x8D6A77, 0x8D6AA3, 0x8D6C0E],
          "strip_module_paths growth sites")
    check(elf.callers_of(0x8D0950) == [0x8D3B90] and elf.call_sites_of(0x8D0950) == 1
          and elf.fn_locs(0x8D0950).count("out/gdextension_interface.rs:") == 177,
          "GDExtensionInterface::load caller and generated locations")
    name = f"{GF}::toolbox::strip_module_paths"
    return xp.witness(mac_exact=name, arm_exact=name, and_sub=name, win_sub=name)


def build_verified_rows(elf: LinuxElf, xp: CrossPlatformSymbols) -> list[dict[str, str]]:
    """Independently prove all 70 E_gdext FDEs directly from the 5 original binaries."""
    elf.scan_refs(
        frozenset(ASSIGNED_ADDRS) | frozenset((0x3B9DC0, 0x4DAD50, 0x3A2130, 0x4E4AC0, 0x8D63F0, 0x8D0950)),
        frozenset((0x9C1820, 0x9C1860, 0x9C18A0, 0x951208)),
    )
    for fn_va, needle in (
        (0x8BC210, "godot-core/src/meta/class_id.rs:336:22"),
        (0x8CF4B0, "godot-ffi/src/binding/single_threaded.rs:170:5"),
        (0x8CF3E0, "godot-ffi/src/lib.rs:604:5"),
        (0x8CADB0, "godot-cell/src/borrow_state.rs:48:9"),
        (0x8D7050, "godot-ffi/src/string_cache.rs:36:9"),
        (0x8D6D00, "godot-ffi/src/toolbox.rs:368:9"),
        (0x8A0970, "godot-core/src/registry/info/property_info.rs:217:60"),
        (0x8BB680, "godot-core/src/meta/class_id.rs:295:13"),
        (0x8BDFB0, "godot-core/src/registry/class.rs:633:9"),
        (0x8D4900, "godot-ffi/src/lib.rs:368:50"),
        (0x8D5700, "out/central.rs:127:9"),
    ):
        check(needle in elf.fn_locs(fn_va), f"anchor loc check failed on {fn_va:#x}: {needle}")

    rows: list[dict[str, str]] = []

    def emit(addr: int, cls: str, sub: str, attr: str, sym: str, cert: str, ov: bool, owner: str, det: str) -> None:
        lo, hi = elf.fdes[addr]
        sz = hi - lo
        check(lo == addr, f"FDE start mismatch {addr:#x}")
        rows.append({
            "addr": f"0x{addr:06x}", "bucket": size_bucket(sz),
            "fde_start": f"0x{lo:06x}", "fde_end": f"0x{hi:06x}", "fde_size": str(sz),
            "verdict": "resolved", "proposed_cls": cls, "sub": sub, "attributed": attr,
            "concrete_symbol": sym, "inner_certainty": cert, "preclass_family_v2": "gdext_glue",
            "preclass_overturned": "true" if ov else "false", "src_gap": "-",
            "owner_or_caller": owner, "evidence_grade": "观测", "evidence_detail": det,
        })

    # Table for 6 RawVec<T>::grow_one (all overturned -> na:std-mono)
    rawvec_specs = {
        0x8C50B0: (8, 0x10, 0x8C5350, [0x8BDFB0], f"{GC}::registry::class::LoadedClass", "0x8bdfb0 (register_class_raw, class.rs:633)"),
        0x8C5120: (8, 0x08, 0x8C5350, None, "fn()", "13 fns (12 Graphwar #[godot_api] regs + 0x8bdfb0, 25 sites)"),
        0x8C5190: (8, 0x28, 0x8C5350, [0x8BB680], f"{GC}::meta::class_id::ClassIdEntry", "0x8bb680 (ClassIdCache::insert_class_id, class_id.rs:295)"),
        0x8C5200: (2, 0x02, 0x8C5350, [0x8BDFB0], CID, "0x8bdfb0 (register_class_raw, class.rs:633)"),
        0x8C5270: (8, 0x20, 0x8C5350, [0x8BDFB0], f"{GC}::registry::shard::DynTraitImpl", "0x8bdfb0 (register_class_raw, class.rs:633)"),
        0x8DC0A0: (8, 0x48, 0x8DC110, [0x8D4900], f"{GF}::StartupMessage", "0x8d4900 (collect_startup_message, godot-ffi/src/lib.rs:368)"),
    }

    for addr in ASSIGNED_ADDRS:
        lo, hi = elf.fdes[addr]
        sz = hi - lo
        f = elf.fn_features(addr)
        clrs, leas = elf.callers_of(addr), elf.leas_of(addr)
        pfx = f"FDE 0x{lo:06x}..0x{hi:06x} ({sz}B)"

        if addr in RTTI_TARGETS:
            helper, cname = elf.decode_check_rtti_class(addr)
            check(cname in CLASS_RUST_PATHS, f"{addr:#x}: unknown ClassId {cname!r}")
            sym = f"<{GC}::obj::raw_gd::RawGd<{CLASS_RUST_PATHS[cname]}>>::check_rtti"
            w = xp.witness(mac_exact=sym, arm_exact=sym)
            owner = ", ".join(f"0x{c:x}" for c in clrs[:4]) + (f" ({elf.call_sites_of(addr)} sites)" if elf.call_sites_of(addr) > 1 else "")
            emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, owner,
                 f"{pfx}; ClassId='{cname}' via helper 0x{helper:x}; calls 0x8bc210(class_id.rs:336)+0x8a3bf0(class_runtime.rs); {w}")

        elif addr in (0x3B7460, 0x4D9BA0):
            exp_c = 0x3B9F60 if addr == 0x3B7460 else 0x4DAE60
            check(f["iface_offs"].count(0x1228) >= 2 and 0x11E0 in f["iface_offs"] and 0x8CF4B0 in f["callees"] and clrs == [exp_c], f"{addr:#x}: MethodParamOrReturnInfo drop")
            inner = f"core::option::Option<{GC}::registry::method::MethodParamOrReturnInfo>"
            w = xp.witness(mac_exact=f"core::ptr::drop_glue::<{inner}>")
            emit(addr, "na:gdext-glue", "godot-core", "drop-glue", f"core::ptr::drop_in_place::<{inner}>", "unique", False,
                 f"0x{exp_c:x} (ClassMethodInfo drop, 2 sites)",
                 f"{pfx}; tag [rdi]!=0 drops GString(+0x08,iface[+0x11e0])+2x StringName(+0x18/+0x20,iface[+0x1228])+0x8cf4b0; sole caller 0x{exp_c:x}; {w}")

        elif addr == 0x3B7A80:
            check(0xB10 in f["iface_offs"] and 0x8CF3E0 in f["callees"] and 0x8CF4B0 in f["callees"] and clrs == [0x3A0E20, 0x3A0FB0], f"{addr:#x}: CowArg<Callable>")
            inner = f"{COW}<{GC}::builtin::callable::Callable>"
            w = xp.witness(mac_exact=f"core::ptr::drop_glue::<{inner}>", and_sub=f"CowArg<{GC}::builtin::callable::Callable>")
            emit(addr, "na:gdext-glue", "godot-core", "drop-glue", f"core::ptr::drop_in_place::<{inner}>", "unique", False,
                 "0x3a0e20 (Object::connect_flags), 0x3a0fb0 (Object::connect)",
                 f"{pfx}; Owned tag [rdi]==0 calls 0x8cf3e0 and tail-jumps callable_destroy iface[+0xb10] on rdi+8; {w}")

        elif addr in (0x3BA2D0, 0x4DB1D0):
            exp_c = 0x3B9DC0 if addr == 0x3BA2D0 else 0x4DAD50
            check(0x405D20 in f["callees"] and 0x88D750 in f["callees"] and 0x89EE90 in f["callees"] and 0x41D2E0 in f["callees"] and f["iface_offs"].count(0x418) == 2 and clrs == [exp_c], f"{addr:#x}: ObstacleDrawer")
            t = f"{GW}::obstacle_drawer::ObstacleDrawer"
            w = xp.witness(mac_exact=f"core::ptr::drop_glue::<{t}>", and_sub=f"drop_in_place<{t}>", win_sub=f"drop_in_place<{t}>")
            emit(addr, "na:other", "drop-glue", "drop-glue", f"core::ptr::drop_in_place::<{t}>", "unique", True,
                 f"0x{exp_c:x} (GraphwarPlane drop, 2 sites)",
                 f"OVERTURNED(gdext_glue->game drop-glue); {pfx}; drops Option<Gd<ImageTexture>>(+0x00,0x405d20+0x88d750+iface[+0x418])+PackedByteArray(+0x30,0x89ee90)+Gd<Image>(+0x40); matches src/obstacle_drawer.rs; {w}")

        elif addr == 0x3BB1D0:
            check(elf.is_rust_vtable_header(0x951208) and elf.reloc(0x951208) == addr and elf.u64(0x951210) == 0x80 and clrs == [0x3A2130], f"{addr:#x}: GraphwarFunctionInput")
            check(0x525030 in f["callees"] and 0x3B8830 in f["callees"] and {0x4299F0, 0x42AC00}.issubset(elf.slot_users_of(0x951208)) and b"GraphwarFunctionInput" in elf.rd(0x1C1C87, 64), f"{addr:#x}: vt users")
            t = f"{GW}::graphwar_function_input::GraphwarFunctionInput"
            w = xp.witness(mac_exact=f"core::ptr::drop_glue::<{t}>", and_sub=f"drop_in_place<{t}>", win_sub=f"drop_in_place<{t}>")
            emit(addr, "na:other", "drop-glue", "drop-glue", f"core::ptr::drop_in_place::<{t}>", "unique", True,
                 "0x3a2130 (InstanceStorage<GraphwarFunctionInput> destroy); vtable 0x951208 (sz=0x80,al=8)",
                 f"OVERTURNED(gdext_glue->game drop-glue); {pfx}; vt 0x951208 sz=0x80 (used by 0x4299f0/0x42ac00); drops Base Rc(+0x40,0x525030)+2x Option<Box<dyn FnMut>>(+0x58/+0x68); matches src/graphwar_function_input.rs; {w}")

        elif addr == 0x40AF80:
            check(0x887F30 in f["callees"] and 0x1228 in f["iface_offs"] and clrs == [0x4F1A50], f"{addr:#x}: ptrcall")
            sym = ptrcall_sym(f"({COW}<{SN}>, i32)", "()")
            emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "0x4f1a50 (Control::add_theme_font_size_override)",
                 f"{pfx}; unpacks CowArg<StringName>+i32, invokes object_method_bind_ptrcall(0x887f30), drops Owned StringName(iface[+0x1228]); {xp.witness(mac_exact=sym)}")

        elif addr == 0x40B290:
            check(0x887F30 in f["callees"] and 0x89EE50 in f["callees"] and 0x89EE90 in f["callees"] and 0x11E0 in f["iface_offs"] and clrs == [0x3EAA00], f"{addr:#x}: ptrcall")
            sym = ptrcall_sym(f"({COW}<{GS}>,)", f"{PA}<u8>")
            emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "0x3eaa00 (FileAccess::get_file_as_bytes)",
                 f"{pfx}; unpacks CowArg<GString>, inits PackedByteArray(0x89ee50), calls 0x887f30, drops Owned GString(iface[+0x11e0]); {xp.witness(mac_exact=sym)}")

        elif addr == 0x40B380:
            check(0x887F30 in f["callees"] and 0x89BB30 in f["callees"] and 0x89BB70 in f["callees"] and 0x11E0 in f["iface_offs"] and clrs == [0x3E9E80], f"{addr:#x}: ptrcall")
            sym = ptrcall_sym(f"({COW}<{GS}>,)", f"{PA}<{GS}>")
            emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "0x3e9e80 (DirAccess::get_files_at)",
                 f"{pfx}; unpacks CowArg<GString>, inits PackedStringArray(0x89bb30), calls 0x887f30, drops Owned GString(iface[+0x11e0]); {xp.witness(mac_exact=sym)}")

        elif addr == 0x435BD0:
            check(0x435AE0 in f["callees"] and 0x528070 in f["callees"] and 0xC0 in f["imms"] and clrs == [0x435A90], f"{addr:#x}: InnerCallError")
            t = f"{GC}::meta::error::call_error::InnerCallError"
            w = xp.witness(mac_exact=f"core::ptr::drop_glue::<{t}>", and_sub=f"drop_in_place<{t}>")
            emit(addr, "na:gdext-glue", "godot-core", "drop-glue", f"core::ptr::drop_in_place::<{t}>", "unique", False, "0x435a90 (CallError drop, frees 0xc0B box)",
                 f"{pfx}; drops 4 Strings(+0x00..+0x48)+SourceError(+0x60: recursive 0xc0B box or ErrorKind 0x435ae0); sole caller 0x435a90; {w}")

        elif addr == 0x435EE0:
            check(elf.is_rust_vtable_header(0x9556D8) and elf.reloc(0x9556F0) == addr and elf.u64(0x9556E0) == 0x60 and 0x923C40 in f["callees"] and b"ConvertError" in elf.rd(0x1C0197, 12), f"{addr:#x}: ConvertError Debug")
            sym = f"<{CERR} as core::fmt::Debug>::fmt"
            emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "vtable 0x9556d8+0x18 (sz=0x60, al=8, drop=0x435ce0)",
                 f"{pfx}; debug_struct_field2_finish(0x923c40) 'ConvertError' fields 'kind'(vt 0x955778)+'value'; {xp.witness(mac_exact=sym, and_sub=sym, win_sub=sym)}")

        elif addr == 0x436240:
            check(leas == [0x436030] and 0x8DBC30 in f["callees"] and 0x8B9870 in f["callees"] and 0x90B601 in f["callees"] and 0x20 in f["imms"] and 0x9C3920 in f["rip_relocs"] and elf.rd(0x436000, 1) == b"\xc3", f"{addr:#x}: deinit")
            sym = f"{GC}::init::ffi_deinitialize_layer::<{GW}::GraphwarExtension>"
            w = xp.witness(mac_exact=sym, and_sub=f"{GC}::init::ffi_deinitialize_layer", win_sub=f"{GC}::init::ffi_deinitialize_layer")
            emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "LEA in 0x436030 (gdext_rust_init -> GDExtensionInitialization.deinitialize)",
                 f"{pfx}; extern C callback: InitLevel::from_sys(0x8dbc30), clears 0x9c3920 & frees 0x20B userdata at Core, calls deinitialize_library(0x8b9870) under catch_unwind(0x90b601); zero custom game hook; {w}")

        elif addr == 0x4802C0:
            check(clrs == [0x4839E0] and 0x4806F0 in f["callees"] and 0x528070 in f["callees"] and 0x78 in f["imms"] and "pmovmskb" in f["mnems"], f"{addr:#x}: RawTable drop")
            sym = f"<hashbrown::raw::RawTable<(u32, {GW}::graphwar_function_manager::FunctionState)> as core::ops::drop::Drop>::drop"
            emit(addr, "na:std-mono", "spec-hash", "generic-monomorphization", sym, "unique", True, "0x4839e0 (<RawTable<(u32, FunctionState)> as Clone>::clone)",
                 f"OVERTURNED(gdext_glue->hashbrown std-mono); {pfx}; SSE2 SwissTable drop over 0x78B (u32,FunctionState) elements via 0x4806f0+dealloc(0x528070); sole caller 0x4839e0; {xp.witness(mac_exact=sym)}")

        elif addr in (0x480530, 0x4805F0):
            check(len(clrs) == 9 and 0x487EC0 in clrs and 0x496010 in clrs, f"{addr:#x}: 9 reserve_rehash callers")
            if addr == 0x480530:
                check(0xFF in f["imms"], f"{addr:#x}: 0xff empty tag")
                inner = "hashbrown::scopeguard::ScopeGuard<&mut hashbrown::raw::RawTableInner, <hashbrown::raw::RawTableInner>::rehash_in_place::{closure#0}>"
                desc = "drops remaining buckets via [rdi+8] fn ptr & restores growth_left"
            else:
                check(0x528070 in f["callees"], f"{addr:#x}: dealloc")
                inner = "hashbrown::scopeguard::ScopeGuard<hashbrown::raw::RawTableInner, <hashbrown::raw::RawTableInner>::prepare_resize<alloc::alloc::Global>::{closure#0}>"
                desc = "computes aligned bucket layout & tail-jumps __rust_dealloc(0x528070)"
            emit(addr, "na:std-mono", "spec-hash", "drop-glue", f"core::ptr::drop_in_place::<{inner}>", "unique", True,
                 "9 RawTable::reserve_rehash fns (0x487ec0..0x496010)",
                 f"OVERTURNED(gdext_glue->hashbrown std-mono); {pfx}; unwind ScopeGuard {desc}; 9 callers; {xp.witness(mac_exact=f'core::ptr::drop_glue::<{inner}>')}")

        elif addr == 0x480630:
            check(clrs == [0x483550] and 0x528070 in f["rip_relocs"] and -0x28 in f["imms"], f"{addr:#x}: TurnHolder guard")
            th = f"{GW}::graphwar_turn_manager::TurnHolder"
            inner = f"hashbrown::scopeguard::ScopeGuard<(usize, &mut hashbrown::raw::RawTable<(u32, {th})>), <hashbrown::raw::RawTable<(u32, {th})>>::clone_from_impl::{{closure#0}}>"
            w = xp.witness(mac_exact=f"core::ptr::drop_glue::<{inner}>", and_sub=f"{th})>::clone_from_impl")
            emit(addr, "na:std-mono", "spec-hash", "drop-glue", f"core::ptr::drop_in_place::<{inner}>", "unique", True,
                 "0x483550 (<RawTable<(u32, TurnHolder)> as Clone>::clone)",
                 f"OVERTURNED(gdext_glue->hashbrown std-mono); {pfx}; unwind ScopeGuard stepping -0x28B over cloned (u32,TurnHolder) slots & deallocing Vec<u32>(align=4,shl 2); sole caller 0x483550; {w}")

        elif addr == 0x4B13A0:
            check(clrs == [0x409490] and 0x8CADB0 in f["callees"] and 0x528060 in f["callees"] and 0x4DA8A0 in f["rip_relocs"] and 0x407100 in elf.fn_features(0x409490)["callees"], f"{addr:#x}: GdCell::borrow")
            sym = f"<godot_cell::cell::GdCellInner<{GW}::graphwar_setup_control::GraphwarSetupControl>>::borrow"
            emit(addr, "na:gdext-glue", "godot-cell", "gdext-glue", sym, "unique", False, "0x409490 (RawGd<GraphwarSetupControl>::bind, raw_gd.rs:458)",
                 f"{pfx}; calls BorrowState::increment_shared(0x8cadb0,borrow_state.rs:48) at +0x210, boxes BorrowError(vt 0x95e1e0) on Err; caller checks GraphwarSetupControl RTTI(0x407100); {xp.witness(mac_exact=sym)}")

        elif addr == 0x4DE210:
            check(clrs == [0x4E4AC0] and elf.call_sites_of(addr) == 2 and 0x8A0970 in f["callees"] and 0x8937D0 in f["callees"] and 0x11E0 in f["iface_offs"] and 0x1228 in f["iface_offs"], f"{addr:#x}: register_export")
            check(b"input_text" in elf.rd(0x1C42CE, 10) and b"long_press_input_text" in elf.rd(0x1C42D8, 21), "export strings")
            sym = f"{GC}::registry::godot_register_wrappers::register_export::<{GW}::graphwar_button::GraphwarButton, {GS}>"
            w = xp.witness(mac_exact=sym, and_sub="godot_register_wrappers::register_export", win_sub="godot_register_wrappers::register_export")
            emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False,
                 "0x4e4ac0 (GraphwarButton::__register_exports, 2 sites: input_text, long_press_input_text)",
                 f"{pfx}; builds PropertyInfo(0x8937d0) & calls register_property_raw(0x8a0970,property_info.rs:217); both exports present in src/graphwar_button.rs (0 src_gap); {w}")

        elif addr == 0x500580:
            check(clrs == [0x420B40] and "__tls_get_addr" in f["plt_calls"] and 0x4D8700 in f["callees"] and 0x9BA778 in f["rip_addrs"] and 0x907BC0 in elf.fn_features(0x4D8700)["callees"], f"{addr:#x}: TLS KEYS")
            sym = "<<std::hash::random::RandomState>::new::KEYS::{K#0}::{closure#1} as core::ops::function::FnOnce<(core::option::Option<&mut core::option::Option<core::cell::Cell<(u64, u64)>>>,)>>::call_once"
            emit(addr, "na:std-mono", "spec-tls", "generic-monomorphization", sym, "unique", True, "0x420b40 (GraphwarPlane init / HashMap::new)",
                 f"OVERTURNED(gdext_glue->std TLS); {pfx}; __tls_get_addr(0x9ba778), fast-path [rax+0x10]!=0 else 0x4d8700->0x907bc0(16B random seed); sole caller 0x420b40; {xp.witness(mac_exact=sym)}")

        elif addr == 0x887C10:
            check(clrs == [0x8B99C0] and 0x8C5400 in f["callees"] and 0x528060 in f["callees"] and 0x18 in f["imms"], f"{addr:#x}: merge_varcall")
            sym = f"{GC}::meta::param_tuple::impls::merge_varcall_with_defaults"
            emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "0x8b99c0 via GOT 0x9bf080",
                 f"{pfx}; merges &[*const Variant] + &[Variant](stride 0x18) into Vec<*const Variant> with SSE2 ptrgen & RawVec grow(0x8c5400); {xp.witness(mac_exact=sym, win_sub=sym)}")

        elif addr in (0x887FB0, 0x888000):
            check(0x924DA0 in f["callees"] and {0x8C54B0, 0x8A4430, 0x1ACEA7}.issubset(f["rip_addrs"]) and elf.rd(0x1ACEA7, 6) == b"\xc0\x02::\xc0\x00", f"{addr:#x}: CallContext fmt")
            if addr == 0x887FB0:
                check(set(leas) == {0x887A70, 0x8A3BF0, 0x8A54F0, 0x8A5A80}, f"{addr:#x}: LEA refs")
                sym = f"<&{GC}::meta::signature::CallContext as core::fmt::Display>::fmt"
                emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False,
                     "LEA in 0x887a70 (signature.rs:564), 0x8a3bf0 (class_runtime.rs), 0x8a54f0, 0x8a5a80",
                     f"{pfx}; derefs [rdi] (&CallContext), formats template 0x1acea7('{{}}::{{}}') via 0x8c54b0+0x8a4430+0x924da0; {xp.witness(mac_exact=sym)}")
            else:
                check(clrs == [0x418B00] and elf.reloc_by_target[addr] == [0x9BB6F8], f"{addr:#x}: CallContext caller")
                sym = f"<{GC}::meta::signature::CallContext as core::fmt::Display>::fmt"
                emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "0x418b00 via GOT 0x9bb6f8",
                     f"{pfx}; direct rdi (CallContext), formats template 0x1acea7('{{}}::{{}}') via 0x8c54b0+0x8a4430+0x924da0; {xp.witness(mac_exact=sym, and_sub=sym, win_sub=sym)}")

        elif addr == 0x88C7C0:
            check(clrs == [0x893DB0] and 0x8BC210 in f["rip_relocs"] and "memcpy" in f["plt_calls"] and 0x18 in f["imms"], f"{addr:#x}: join_class_ids")
            sym = fold_sym(CID, f"{GC}::meta::shape::join_class_ids::{{closure#0}}", "alloc::string::String")
            emit(addr, "na:std-mono", "spec-iter", "generic-monomorphization", sym, "unique", True, "0x893db0 (join_class_ids / shape formatting)",
                 f"OVERTURNED(gdext_glue->std Iterator::fold); {pfx}; iterates 2B ClassId slice calling ClassId::to_cow_str(0x8bc210)+alloc+memcpy into 0x18B String vec; sole caller 0x893db0; {xp.witness(mac_exact=sym)}")

        elif addr == 0x88C950:
            check(clrs == [0x8953E0] and 0x150 in f["iface_offs"] and 0xAD8 in f["iface_offs"] and 0x18 in f["imms"], f"{addr:#x}: Variant::get_type fold")
            sym = fold_sym(VAR, f"<{VAR}>::get_type", VTYPE)
            emit(addr, "na:std-mono", "spec-iter", "generic-monomorphization", sym, "unique", True, "0x8953e0 (Vec<VariantType>::from_iter)",
                 f"OVERTURNED(gdext_glue->std Iterator::fold); {pfx}; iterates 0x18B Variant slice calling variant_get_type(iface[+0x150])+object check(iface[+0xad8]) into Vec<VariantType>; sole caller 0x8953e0; {xp.witness(mac_exact=sym)}")

        elif addr in (0x88FE30, 0x88FFB0):
            check(clrs == [0x8B0D60] and 0x8BB000 in f["callees"] and {0x150, 0xAD8}.issubset(f["iface_offs"]), f"{addr:#x}: ffi_from_variant")
            if addr == 0x88FE30:
                check(0x17 in f["imms"] and 0xAA8 in f["iface_offs"], f"{addr:#x}: NodePath")
                t = f"{GC}::builtin::strings::node_path::NodePath"
                sym = f"<{t} as {GC}::meta::traits::GodotFfiVariant>::ffi_from_variant"
                w = xp.witness(mac_exact=sym, and_sub=f"GodotFfiVariant for {t}>::ffi_from_variant")
                emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "0x8b0d60 (VariantDispatch::from_variant) via GOT 0x9bf0b0",
                     f"{pfx}; checks VariantType==0x17(NODE_PATH) via iface[+0x150], extracts via iface[+0xaa8] else ConvertError(0x8bb000); {w}")
            else:
                check(0x1A in f["imms"] and 0xB20 in f["iface_offs"], f"{addr:#x}: Signal")
                t = f"{GC}::builtin::signal::Signal"
                sym = f"<{t} as {GC}::meta::traits::GodotFfiVariant>::ffi_from_variant"
                w = xp.witness(mac_exact=sym, and_sub=f"GodotFfiVariant for {t}>::ffi_from_variant")
                emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "0x8b0d60 (VariantDispatch::from_variant) via GOT 0x9bf0b8",
                     f"{pfx}; checks VariantType==0x1a(SIGNAL) via iface[+0x150], extracts 16B Signal via iface[+0xb20] else ConvertError(0x8bb000); {w}")

        elif addr == 0x8C04E0:
            check(0x250 in f["iface_offs"] and 0x8CF4B0 in f["callees"] and len(clrs) == 6 and 0x3EA440 in clrs, f"{addr:#x}: AsArg<GString>")
            sym = f"<&alloc::string::String as {GC}::meta::args::as_arg::AsArg<{GS}>>::into_arg"
            emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "6 Godot class wrappers (0x3ea440..0x4dd350) via GOT 0x9bb160",
                 f"{pfx}; reads &String([rsi+8],[rsi+0x10]), calls string_new_with_utf8_chars_and_len(iface[+0x250]) into CowArg::Owned([rdi]=0); {xp.witness(mac_exact=sym)}")

        elif addr == 0x8C0550:
            check(clrs == [0x44D670] and 0xA8 in f["iface_offs"] and {0x8CF3E0, 0x8CF4B0}.issubset(f["callees"]), f"{addr:#x}: ErasedConvertError::from")
            sym = f"<{GC}::meta::error::convert_error::ErasedConvertError as core::convert::From<{CERR}>>::from"
            emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "0x44d670 via GOT 0x9bbcb0",
                 f"{pfx}; copies 0x40B ErrorKind([rsi+0x20..+0x60]) and destroys Option<Variant>([rsi]!=0) via variant_destroy(iface[+0xa8]); {xp.witness(mac_exact=sym, win_sub='ErasedConvertError as core::convert::From')}")

        elif addr in (0x8C1980, 0x8C5580):
            check({0x8BC210, 0x92F250, 0x528070}.issubset(f["callees"]), f"{addr:#x}: ClassId Display")
            if addr == 0x8C1980:
                check(set(leas) == {0x8C17A0, 0x8C5910}, f"{addr:#x}: LEA refs")
                sym = f"<&{CID} as core::fmt::Display>::fmt"
                emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "LEA in 0x8c17a0, 0x8c5910",
                     f"{pfx}; derefs [rdi] (&ClassId), calls ClassId::to_cow_str(0x8bc210)+<str as Display>::fmt(0x92f250)+dealloc if owned; {xp.witness(mac_exact=sym)}")
            else:
                check(clrs == [0x40B8B0, 0x40BE90, 0x40C470], f"{addr:#x}: callers")
                sym = f"<{CID} as core::fmt::Display>::fmt"
                emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "0x40b8b0, 0x40be90, 0x40c470 (save_load::load_impl, 6 sites) via GOT 0x9ba690",
                     f"{pfx}; direct rdi (ClassId), calls ClassId::to_cow_str(0x8bc210)+<str as Display>::fmt(0x92f250)+dealloc if owned; {xp.witness(mac_exact=sym, and_sub=sym, win_sub=sym)}")

        elif addr == 0x8C1AD0:
            check(clrs == [0x8BB0D0] and 0xC10 in f["iface_offs"] and {0x8CF3E0, 0x8CF4B0}.issubset(f["callees"]) and {0xB88, 0xC10}.issubset(elf.fn_features(0x8BB0D0)["iface_offs"]), f"{addr:#x}: Array drop")
            t = f"{GC}::builtin::collections::array::Array<{VAR}>"
            emit(addr, "na:gdext-glue", "godot-core", "drop-glue", f"core::ptr::drop_in_place::<{t}>", "unique", False,
                 "0x8bb0d0 (ConvertError::with_kind_value::<Array<Variant>> unwind path)",
                 f"{pfx}; calls 0x8cf3e0 and tail-jumps array_destroy iface[+0xc10] on rdi+0x10; sole caller 0x8bb0d0 (called by 0x89ff10); {xp.witness(and_sub=f'drop_in_place<{t}>')}")

        elif addr == 0x8C1EE0:
            check(clrs == [0x8C29E0] and 0x1228 in f["iface_offs"] and 0x8CF4B0 in f["callees"] and "core/src/cell/once.rs:300:66" in elf.fn_locs(0x8C29E0), f"{addr:#x}: Result<&StringName>")
            t = f"core::result::Result<&{SN}, (&{SN}, {SN})>"
            w = xp.witness(mac_exact=f"core::ptr::drop_glue::<{t}>", and_sub=f"Result<&{SN},(&{SN},{SN})>")
            emit(addr, "na:gdext-glue", "godot-core", "drop-glue", f"core::ptr::drop_in_place::<{t}>", "unique", False,
                 "0x8c29e0 (OnceCell<StringName>::try_init, once.rs:300)",
                 f"{pfx}; Err tag [rdi]!=0 tail-jumps string_name_destroy iface[+0x1228] on rdi+8; sole caller 0x8c29e0; {w}")

        elif addr == 0x8C2420:
            check(clrs == [0x8BB680] and 0x528070 in f["callees"] and 0x1228 in f["iface_offs"] and 0x8CF4B0 in f["callees"], f"{addr:#x}: ClassIdEntry")
            t = f"{GC}::meta::class_id::ClassIdEntry"
            w = xp.witness(mac_exact=f"core::ptr::drop_glue::<{t}>", and_sub=f"drop_in_place<{t}>")
            emit(addr, "na:gdext-glue", "godot-core", "drop-glue", f"core::ptr::drop_in_place::<{t}>", "unique", False,
                 "0x8bb680 (ClassIdCache::insert_class_id, class_id.rs:295)",
                 f"{pfx}; drops String(+0x00,0x528070) + OnceCell<StringName>(+0x18!=0 -> iface[+0x1228] on +0x20); sole caller 0x8bb680; {w}")

        elif addr in rawvec_specs:
            exp_al, exp_sz, helper, exp_clrs, elem_t, owner = rawvec_specs[addr]
            al = esz = None
            for ins in elf.disasm_at(addr):
                if ins.mnemonic == "mov" and len(ins.operands) == 2 and ins.operands[1].type == X86_OP_IMM:
                    if ins.op_str.startswith("r8d, "):
                        al = ins.operands[1].imm
                    elif ins.op_str.startswith("r9d, "):
                        esz = ins.operands[1].imm
            check((al, esz) == (exp_al, exp_sz) and helper in f["callees"] and 0x91DD8C in f["callees"], f"{addr:#x}: RawVec (al,sz)={al},{esz}")
            check((clrs == exp_clrs) if exp_clrs is not None else (len(clrs) == 13 and {0x3B5CE0, 0x8BDFB0}.issubset(clrs)), f"{addr:#x}: callers")
            sym = f"<alloc::raw_vec::RawVec<{elem_t}>>::grow_one"
            emit(addr, "na:std-mono", "spec-vec", "generic-monomorphization", sym, "unique", True, owner,
                 f"OVERTURNED(gdext_glue->alloc RawVec); {pfx}; calls finish_grow(0x{helper:x},align={al},size=0x{esz:x})+handle_error(0x91dd8c); {xp.witness(mac_exact=sym)}")

        elif addr == 0x8C5620:
            check(f["callees"].count(0x924DA0) == 5 and {0x1A2BB1, 0x1A5363}.issubset(f["rip_addrs"]) and b"can't cast loaded resource to class" in elf.rd(0x1A2BB1, 45), f"{addr:#x}: IoError")
            sym = f"<{GC}::meta::error::io_error::IoError as core::fmt::Display>::fmt"
            emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "GOT 0x9bc010",
                 f"{pfx}; 5-variant Display::fmt via 0x924da0 ('can't save/cast/load resource', 'access to file is not open', 'Gd<FileAccess> is not unique'); {xp.witness(mac_exact=sym, win_sub=sym)}")

        elif addr == 0x8C5DE0:
            check(f["callees"].count(0x924DA0) == 2 and 0x8C5840 in f["rip_relocs"] and 0x8A86A0 in f["rip_addrs"], f"{addr:#x}: ConvertError Display")
            sym = f"<{CERR} as core::fmt::Display>::fmt"
            emit(addr, "na:gdext-glue", "godot-core", "gdext-glue", sym, "unique", False, "GOT 0x9bbc98",
                 f"{pfx}; formats ErrorKind(+0x20 via 0x8c5840) and optional ': {{}}' value([r15]==1 via 0x8a86a0) via 0x924da0; {xp.witness(mac_exact=sym, and_sub=sym, win_sub=sym)}")

        elif addr == 0x8C6190:
            check(sorted(elf.reloc_by_target.get(addr, [])) == [0x9C1820, 0x9C1860, 0x9C18A0] and "__tls_get_addr" in f["plt_calls"] and 0x907BC0 in f["callees"] and 0x9BA778 in f["rip_addrs"], f"{addr:#x}: HashMap::default")
            check(elf.slot_users_of(0x9C1820) == [0x8C0060] and elf.slot_users_of(0x9C1860) == [0x8C01D0] and elf.slot_users_of(0x9C18A0) == [0x8C0340], f"{addr:#x}: Global users")
            sym = "<std::collections::hash::map::HashMap<K, V> as core::default::Default>::default"
            mac_ex = f"<std::collections::hash::map::HashMap<{GF}::init_level::InitLevel, alloc::vec::Vec<{GC}::registry::class::LoadedClass>> as core::default::Default>::default"
            emit(addr, "na:std-mono", "spec-hash", "generic-monomorphization", sym, "closed-icf", True,
                 "3 Global<HashMap> init ptrs 0x9c1820/0x9c1860/0x9c18a0 (0x8c0060/0x8c01d0/0x8c0340)",
                 f"OVERTURNED(gdext_glue->std HashMap::default); {pfx}; __tls_get_addr(0x9ba778)+0x907bc0 builds empty RawTable+RandomState; closed-ICF across 3 Global<HashMap> statics (InitLevel->LoadedClass, TypeId->DynTraitImpl, ClassId->ClassMetadata); {xp.witness(mac_exact=mac_ex)}")

        elif addr == 0x8CC55E:
            check(clrs == [0x8D5700] and 0x925535 in f["callees"] and 0x9B2F10 in f["rip_addrs"] and elf.is_rust_vtable_header(0x9B2F10) and elf.u64(0x9B2F18) == 8, f"{addr:#x}: assert_failed")
            sym = "core::panicking::assert_failed::<u32, u32>"
            emit(addr, "na:std-mono", "spec-panic", "generic-monomorphization", sym, "unique", True, "0x8d5700 (central.rs:127, 'major version must be 4') via GOT 0x9bf468",
                 f"OVERTURNED(gdext_glue->core::panicking); {pfx}; cold panic wrapper passing vt 0x9b2f10(sz=8,al=8) to assert_failed_inner(0x925535); sole caller 0x8d5700; {xp.witness(mac_exact=sym)}")

        elif addr in (0x8CF1B0, 0x8CF2B0):
            check({0x8F5CC0, 0x8F5DB0}.issubset(f["callees"]), f"{addr:#x}: Global::lock mutex")
            if addr == 0x8CF1B0:
                check(clrs == [0x8D4900] and 0x8CC4E0 in f["callees"], f"{addr:#x}: Global<HashSet>")
                sym = f"<{GF}::global::Global<std::collections::hash::set::HashSet<&str>>>::lock"
                owner, detail = "0x8d4900 (collect_startup_message, godot-ffi/src/lib.rs:368)", "checks [rdi+0x10]==0, lazy-inits OnceCell<HashSet<&str>> via 0x8cc4e0(once.rs:300)"
            else:
                check(clrs == [0x8D4900, 0x8D51F0] and 0x8CC450 in f["callees"] and 0x7FFFFFFFFFFFFFFF in f["imms"], f"{addr:#x}: Global<Vec>")
                sym = f"<{GF}::global::Global<alloc::vec::Vec<{GF}::StartupMessage>>>::lock"
                owner, detail = "0x8d4900 (collect_startup_message), 0x8d51f0 (print_deferred_startup_messages)", "checks Vec NonNull niche [rdi+0x10]==0x8000000000000000, lazy-inits via 0x8cc450(once.rs:300)"
            emit(addr, "na:gdext-glue", "godot-ffi", "gdext-glue", sym, "unique", False, owner,
                 f"{pfx}; locks mutex(0x8f5cc0/0x8f5db0), {detail}; {xp.witness(mac_exact=sym, and_sub=f'{GF}::global::Global<T>::lock')}")

        elif addr == 0x8D3780:
            check(clrs == [0x8D4900, 0x8D51F0] and {0x8F5DB0, 0x907300}.issubset(f["callees"]) and "xchg" in f["mnems"], f"{addr:#x}: MutexGuard::drop")
            sym = "<std::sync::poison::mutex::MutexGuard<'_, T> as core::ops::drop::Drop>::drop"
            emit(addr, "na:std-mono", "spec-drop", "generic-monomorphization", sym, "closed-icf", True,
                 "0x8d4900 (Global<HashSet<&str>>), 0x8d51f0 (Global<Vec<StartupMessage>>)",
                 f"OVERTURNED(gdext_glue->std MutexGuard::drop); {pfx}; unpacked (rdi=&Mutex,sil=panicking) xchg unlock->futex_wake(0x8f5db0) or poison(0x907300); closed-ICF across ONCE_EMITTED_MESSAGES & STARTUP_MESSAGES guards")

        elif addr == 0x8D51C0:
            check(len(clrs) == 17 and 0x40E860 in clrs and 0x4E0 in f["iface_offs"] and {0x8CF3E0, 0x8CF4B0}.issubset(f["callees"]), f"{addr:#x}: classdb_construct_object")
            sym = f"{GF}::classdb_construct_object"
            emit(addr, "na:gdext-glue", "godot-ffi", "gdext-glue", sym, "unique", False, "17 InstanceStorage::construct callers (0x40e860..0x4119e0+) via GOT 0x9bb6a0",
                 f"{pfx}; checks binding(0x8cf3e0) and tail-jumps classdb_construct_object iface[+0x4e0]; 17 callers; {xp.witness(mac_exact=sym, win_sub=sym)}")

        elif addr == 0x8D51F0:
            check(clrs == [0x436010] and {0x8CF2B0, 0x8D3780}.issubset(f["callees"]) and 0x48 in f["imms"], f"{addr:#x}: print_deferred_startup_messages")
            sym = f"{GF}::print_deferred_startup_messages"
            emit(addr, "na:gdext-glue", "godot-ffi", "gdext-glue", sym, "unique", False, "0x436010 (startup_func) via GOT 0x9bb848",
                 f"{pfx}; locks STARTUP_MESSAGES(0x9c2de8) via 0x8cf2b0, emits 0x48B StartupMessage entries via iface[+0x60/+0x70], frees 3 strings, sets flushed flag; {xp.witness(mac_exact=sym, win_sub=sym)}")

        elif addr == 0x8D5420:
            check(elf.is_rust_vtable_header(0x9B4210) and elf.reloc(0x9B4228) == addr and elf.u64(0x9B4218) == 1 and 0x923B90 in f["callees"] and b"ParseIntError" in elf.rd(0x2A26EE, 13), f"{addr:#x}: ParseIntError")
            sym = "<core::num::error::ParseIntError as core::fmt::Debug>::fmt"
            emit(addr, "na:std-mono", "spec-fmt", "generic-monomorphization", sym, "unique", True, "vtable 0x9b4210+0x18 (sz=1, al=1)",
                 f"OVERTURNED(gdext_glue->core::num fmt); {pfx}; debug_struct_field1_finish(0x923b90) 'ParseIntError'(len=13) field 'kind'(vt 0x9b41f0); {xp.witness(mac_exact=sym, and_sub=sym, win_sub=sym)}")

        elif addr in (0x8D5A40, 0x8D5C90):
            check(0x8DBF30 in f["callees"] and "pcmpeqb" in f["mnems"], f"{addr:#x}: SwissTable insert")
            if addr == 0x8D5A40:
                check(clrs == [0x8D7050] and 0x8CFDB0 in f["callees"], f"{addr:#x}: StringCache insert")
                sym = f"<hashbrown::map::HashMap<&str, alloc::boxed::Box<{GF}::opaque::Opaque<8>>, std::hash::random::RandomState>>::insert"
                owner, elem = "0x8d7050 (StringCache::fetch, string_cache.rs:36)", "0x18B (&str,Box<Opaque<8>>) + reserve_rehash(0x8cfdb0)"
            else:
                check(clrs == [0x8D4900] and 0x8D03B0 in f["callees"], f"{addr:#x}: HashSet<&str> insert")
                sym = "<hashbrown::map::HashMap<&str, (), std::hash::random::RandomState>>::insert"
                owner, elem = "0x8d4900 (collect_startup_message, godot-ffi/src/lib.rs:368)", "0x10B (&str,()) + reserve_rehash(0x8d03b0)"
            emit(addr, "na:std-mono", "spec-hash", "generic-monomorphization", sym, "unique", True, owner,
                 f"OVERTURNED(gdext_glue->hashbrown insert); {pfx}; SSE2 SwissTable insert for {elem} via hasher(0x8dbf30); {xp.witness(mac_exact=sym)}")

        elif addr == 0x8D6C80:
            check(len(clrs) == 24 and 0x896340 in clrs and {0x8D7050, 0x8D6D00}.issubset(f["callees"]), f"{addr:#x}: load_builtin_method")
            sym = f"{GF}::toolbox::load_builtin_method"
            emit(addr, "na:gdext-glue", "godot-ffi", "gdext-glue", sym, "unique", False, "24 builtin method loaders (0x896340..0x897d10+, table_builtins.rs:28) via GOT 0x9bf138",
                 f"{pfx}; fetches StringName via StringCache::fetch(0x8d7050), invokes loader fn ptr, panics on null via 0x8d6d00(toolbox.rs:368); {xp.witness(mac_exact=sym, and_sub=sym, win_sub=sym)}")

        elif addr == 0x8DB940:
            check(clrs == [0x8D4900] and 0x2A8547 in f["rip_relocs"] and {0x1680, 0x3000}.issubset(f["imms"]), f"{addr:#x}: str::trim")
            sym = "<str>::trim_matches::<<char>::is_whitespace>"
            emit(addr, "na:std-mono", "spec-str", "generic-monomorphization", sym, "unique", True, "0x8d4900 (collect_startup_message GDRUST_SUPPRESSED_WARNINGS parser)",
                 f"OVERTURNED(gdext_glue->core::str); {pfx}; forward+backward UTF-8 Unicode whitespace trim (0x20/0x85/0x1680/0x3000 + table 0x2a8547); {xp.witness(mac_exact=sym, and_sub='core::str::<impl str>::trim_matches', win_sub='trim_matches')}")

        elif addr == 0x8DC110:
            check(clrs == [0x8DC0A0, 0x8DC1C0] and {0x528080, 0x528060}.issubset(f["callees"]) and -0x8000000000000000 in f["imms"], f"{addr:#x}: finish_grow")
            sym = "<alloc::raw_vec::RawVecInner>::finish_grow"
            emit(addr, "na:std-mono", "spec-vec", "generic-monomorphization", sym, "unique", True, "0x8dc0a0 (RawVec<StartupMessage>::grow_one), 0x8dc1c0 (RawVecInner::grow_amortized)",
                 f"OVERTURNED(gdext_glue->alloc RawVecInner); {pfx}; checked mul vs isize::MAX-align, dispatches __rust_realloc(0x528080) vs __rust_alloc(0x528060); {xp.witness(mac_exact=sym, and_sub='RawVecInner<A>::finish_grow')}")

        elif addr == 0x8DC1C0:
            check(clrs == [0x8D63F0] and elf.call_sites_of(addr) == 7 and {0x8DC110, 0x91DD8C}.issubset(f["callees"]) and 0x401 in f["imms"], f"{addr:#x}: grow_amortized")
            caller_witness = check_grow_caller(elf, xp)
            sym = "<alloc::raw_vec::RawVecInner>::grow_amortized"
            emit(addr, "na:std-mono", "spec-vec", "generic-monomorphization", sym, "unique", True, "0x8d63f0 (godot_ffi::toolbox::strip_module_paths, 7 sites)",
                 f"OVERTURNED(gdext_glue->alloc RawVecInner); {pfx}; checked add + min-cap threshold 0x401 + finish_grow(0x8dc110)+handle_error(0x91dd8c); {xp.witness(mac_exact=sym, and_sub='RawVecInner<A>::grow_amortized')}; "
                 f"caller via GOT 0x9bbc90, two 2-byte :: separators, 7 direct calls; caller symbols: {caller_witness}")

        else:
            raise VerificationError(f"unhandled target: {addr:#x}")

    check(len(rows) == len(ASSIGNED_ADDRS), f"row count mismatch: {len(rows)}")
    return rows


def validate_tsv(actual: list[dict[str, str]], expected: list[dict[str, str]]) -> None:
    check(len(actual) == len(ASSIGNED_ADDRS), f"row count {len(actual)} != {len(ASSIGNED_ADDRS)}")
    addrs = [int(r["addr"], 16) for r in actual]
    check(addrs == list(ASSIGNED_ADDRS), "target address set or order mismatch")
    sha = hashlib.sha256("\n".join(f"0x{a:06x}" for a in addrs).encode("ascii")).hexdigest()
    check(sha == EXPECTED_TARGET_SET_SHA256, f"target set sha256 mismatch: {sha}")
    exp_map = {r["addr"]: r for r in expected}
    for r in actual:
        a = r["addr"]
        check(list(r.keys()) == HEADER, f"{a}: column mismatch")
        check(r["verdict"] in VALID_VERDICTS and r["proposed_cls"] in VALID_CLS and r["attributed"] in VALID_ATTRIBUTED, f"{a}: invalid enum")
        check(r["inner_certainty"] in VALID_CERTAINTY and r["evidence_grade"] in VALID_GRADES and r["preclass_overturned"] in ("true", "false"), f"{a}: invalid metadata")
        if r["verdict"] == "resolved":
            check(r["proposed_cls"] != "unknown" and r["evidence_grade"] in ("观测", "逐位") and r["concrete_symbol"] != "-", f"{a}: resolved invariant")
        else:
            check(r["proposed_cls"] == "unknown" and r["evidence_grade"] in ("推断", "未知"), f"{a}: unknown invariant")
        exp = exp_map[a]
        for col in HEADER:
            check(r[col] == exp[col], f"{a}: mismatch in {col}: {r[col]!r} != {exp[col]!r}")


def run_negative_tests(expected: list[dict[str, str]]) -> int:
    idx = {r["addr"]: i for i, r in enumerate(expected)}
    cases = []

    def clone() -> list[dict[str, str]]:
        return [dict(r) for r in expected]

    # 1. Symbol swap (check_rtti)
    c = clone()
    i1, i2 = idx["0x4059b0"], idx["0x406020"]
    c[i1]["concrete_symbol"], c[i2]["concrete_symbol"] = c[i2]["concrete_symbol"], c[i1]["concrete_symbol"]
    cases.append(("symbol_swap_rtti", c))

    # 2. Symbol swap (RawVec<LoadedClass> <-> RawVec<ClassId>)
    c = clone()
    i1, i2 = idx["0x8c50b0"], idx["0x8c5200"]
    c[i1]["concrete_symbol"], c[i2]["concrete_symbol"] = c[i2]["concrete_symbol"], c[i1]["concrete_symbol"]
    cases.append(("symbol_swap_rawvec", c))

    # 3. Evidence swap (NodePath <-> Signal)
    c = clone()
    i1, i2 = idx["0x88fe30"], idx["0x88ffb0"]
    c[i1]["evidence_detail"], c[i2]["evidence_detail"] = c[i2]["evidence_detail"], c[i1]["evidence_detail"]
    cases.append(("evidence_swap", c))

    # 4. Out-of-scope substitution
    c = clone()
    c[0]["addr"] = "0x3a0e20"
    cases.append(("out_of_scope_substitution", c))

    # 5. Overturned flag tampering
    c = clone()
    c[idx["0x3bb1d0"]]["preclass_overturned"] = "false"
    cases.append(("overturned_flag_tamper", c))

    # 6. Certainty tampering (closed-icf -> unique)
    c = clone()
    c[idx["0x8c6190"]]["inner_certainty"] = "unique"
    cases.append(("certainty_tamper", c))

    # 7. Class tampering (na:std-mono -> na:gdext-glue)
    c = clone()
    c[idx["0x4802c0"]]["proposed_cls"] = "na:gdext-glue"
    cases.append(("false_gdext_cls_tamper", c))

    # 8. A correct target symbol with an unrelated caller name
    c = clone()
    c[idx["0x8dc1c0"]]["owner_or_caller"] = "0x8d63f0 (GDExtensionInterface::load, 7 sites)"
    cases.append(("wrong_growth_caller", c))

    for name, mutated in cases:
        caught = False
        try:
            validate_tsv(mutated, expected)
        except VerificationError:
            caught = True
        check(caught, f"negative test {name!r} was NOT rejected")
    return len(cases)


def self_audit_script() -> None:
    raw = SCRIPT_PATH.read_bytes()
    check(len(raw) < MAX_SCRIPT_BYTES, f"script size {len(raw)} >= {MAX_SCRIPT_BYTES}")
    check(b"\r\n" not in raw, "CRLF detected in verifier script")
    tree = ast.parse(raw.decode("utf-8"), filename=str(SCRIPT_PATH))
    asserts = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Assert)]
    check(not asserts, f"assert statements forbidden at lines {asserts}")
    forbidden = ("global_" + "triage.tsv", ".agent" + "-work")
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.lineno > 25:
            for tok in forbidden:
                check(tok not in n.value, f"forbidden token {tok!r} at line {n.lineno}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Campaign v3 Task E9 (E_gdext, 70 FDEs) binary verifier.")
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/v3_task_e_gdext.tsv")
    ap.add_argument("--check", action="store_true", help="Verify re/fixtures/v3_task_e_gdext.tsv + negative tests")
    args = ap.parse_args()
    check(args.write or args.check, "specify --write and/or --check")

    self_audit_script()
    ref = find_reference_dir()
    elf = LinuxElf(ref / "game" / "libgraphwarrust.so")
    xp = CrossPlatformSymbols(ref)
    expected = build_verified_rows(elf, xp)

    if args.write:
        TSV_PATH.parent.mkdir(parents=True, exist_ok=True)
        with TSV_PATH.open("w", encoding="utf-8", newline="\n") as f:
            w = csv.DictWriter(f, fieldnames=HEADER, delimiter="\t", lineterminator="\n")
            w.writeheader()
            w.writerows(expected)
        print(f"Wrote {TSV_PATH} ({len(expected)} rows)")

    if args.check:
        check(TSV_PATH.is_file(), f"missing TSV: {TSV_PATH}")
        check(b"\r\n" not in TSV_PATH.read_bytes(), f"CRLF in {TSV_PATH}")
        with TSV_PATH.open("r", encoding="utf-8", newline="") as f:
            rd = csv.DictReader(f, delimiter="\t")
            check(rd.fieldnames == HEADER, f"TSV header mismatch: {rd.fieldnames}")
            actual = list(rd)
        validate_tsv(actual, expected)
        n_neg = run_negative_tests(expected)
        cls_cnt = collections.Counter(r["proposed_cls"] for r in actual)
        cert_cnt = collections.Counter(r["inner_certainty"] for r in actual)
        ov_cnt = sum(1 for r in actual if r["preclass_overturned"] == "true")
        gap_cnt = sum(1 for r in actual if r["src_gap"] != "-")
        print(
            f"PASS v3_task_e_gdext: {len(actual)}/70 resolved "
            f"(cls={dict(sorted(cls_cnt.items()))}, certainty={dict(sorted(cert_cnt.items()))}, "
            f"preclass_overturned={ov_cnt}, src_gap={gap_cnt}, neg_tests={n_neg}/{n_neg}, "
            f"script_bytes={SCRIPT_PATH.stat().st_size}, target_sha256={EXPECTED_TARGET_SET_SHA256[:16]})"
        )


if __name__ == "__main__":
    main()
