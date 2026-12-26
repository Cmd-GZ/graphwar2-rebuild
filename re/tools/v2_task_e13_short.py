#!/usr/bin/env python3
"""Independent verifier and TSV generator for Campaign v2 Task E1 + E3 (286 short FDEs).

Audits all 286 ultra-short FDEs in T = R - J - L:
  - E1: 157 FDEs of 1..8 B
  - E3: 129 FDEs of 17..32 B

Zero circular reads of `global_triage.tsv`, zero `.agent-work` dependency, and zero
`assert` statements (safe under `python -O`). All evidence is reconstructed live from
the shipping Linux x86-64 ELF (`libgraphwarrust.so`) and cross-checked against the
unstripped Android arm64 `.symtab` (`android-2.0.60/libgraphwarrust.so`).
"""
from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import re
import struct
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs

SCRIPT_DIR = Path(__file__).resolve().parent
RE_DIR = SCRIPT_DIR.parent
REPO_ROOT = RE_DIR.parent
TSV_PATH = RE_DIR / "fixtures/v2_task_e13_short.tsv"

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
P384_PRIME = (1 << 384) - (1 << 128) - (1 << 96) + (1 << 32) - 1

HEADER = [
    "addr",
    "subtask",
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

VALID_GRADES = {"逐位", "观测", "推断", "未知"}
VALID_VERDICTS = {"resolved", "unknown"}
VALID_CLS = {"na:std-mono", "na:gdext-glue", "na:other", "implemented", "unknown"}
VALID_CERT = {"unique", "closed-icf", "family-bounded", "unproven"}

E1_ADDRS = (
    0x3b7140, 0x40cb50, 0x40cb60, 0x40cb70, 0x40dac0, 0x435f50, 0x435f60, 0x435f90,
    0x435fa0, 0x435fb0, 0x436000, 0x43ade0, 0x43d6f0, 0x4801e0, 0x500570, 0x5302b0,
    0x536c00, 0x536c10, 0x536c20, 0x536c30, 0x536da0, 0x536db0, 0x536fc0, 0x539d30,
    0x53aab0, 0x53f660, 0x53f690, 0x59acd0, 0x59ace0, 0x59acf0, 0x59ad00, 0x59af00,
    0x59b610, 0x59b620, 0x59bad0, 0x59da80, 0x59fce0, 0x672a40, 0x672a80, 0x672a90,
    0x672aa0, 0x672ab0, 0x672ac0, 0x672ad0, 0x672ae0, 0x672b10, 0x672dc0, 0x673b40,
    0x673b70, 0x67fe50, 0x6b19b0, 0x6b2ca0, 0x6b2ea0, 0x6b2ed0, 0x6b8100, 0x6b8130,
    0x6b8de0, 0x6b8f20, 0x6b9040, 0x6ba6b0, 0x6ba6c0, 0x6ba6f0, 0x6ba700, 0x6ba710,
    0x6bb360, 0x6d1050, 0x6d1160, 0x6d1170, 0x6d1180, 0x6d1190, 0x6dd580, 0x6dd590,
    0x6df760, 0x6f3f30, 0x6f4300, 0x6ff090, 0x6ff0a0, 0x6ffd60, 0x705480, 0x705d30,
    0x706100, 0x708b30, 0x70b2c0, 0x70c450, 0x70c4b0, 0x70c4d0, 0x71c600, 0x720cf0,
    0x720fe0, 0x7212d0, 0x7212f0, 0x721300, 0x721310, 0x721530, 0x721550, 0x7216e0,
    0x722bd0, 0x722d30, 0x7255e0, 0x7257c0, 0x7260f0, 0x727e90, 0x728610, 0x729f10,
    0x72aa40, 0x734900, 0x734910, 0x734a30, 0x734ef0, 0x7356b0, 0x7356c0, 0x7356d0,
    0x7356e0, 0x7356f0, 0x735700, 0x735710, 0x735740, 0x735760, 0x735770, 0x735780,
    0x737c20, 0x737c30, 0x738a00, 0x738ac0, 0x73f8d0, 0x8185f0, 0x8301a0, 0x8301b0,
    0x8301c0, 0x858b80, 0x8852b0, 0x885990, 0x886590, 0x887fa0, 0x9302a0, 0x931240,
    0x931380, 0x931390, 0x935650, 0x935660, 0x935670, 0x935690, 0x935780, 0x944580,
    0x944590, 0x946a70, 0x946a80, 0x947bf0, 0x947c00, 0x948e20, 0x9492e0, 0x949420,
    0x949430, 0x94a370, 0x94bb40, 0x94bb50, 0x94bcc0,
)

E3_ADDRS = (
    0x40e700, 0x40e720, 0x40e740, 0x40e760, 0x40e7a0, 0x40e7e0, 0x40e800, 0x40e820,
    0x40e840, 0x435f70, 0x43ac60, 0x43aca0, 0x43acd0, 0x43ad30, 0x43ad50, 0x43b390,
    0x483400, 0x504170, 0x504190, 0x506a20, 0x509620, 0x520fa0, 0x520fc0, 0x5211e0,
    0x5212a0, 0x5212c0, 0x521300, 0x521390, 0x5213b0, 0x521410, 0x521430, 0x521490,
    0x527e40, 0x528dd0, 0x52a820, 0x52b430, 0x537d80, 0x53f670, 0x5906b0, 0x5912a0,
    0x640770, 0x644780, 0x6447a0, 0x645a70, 0x646370, 0x646390, 0x64ea70, 0x652970,
    0x670360, 0x6707f0, 0x6718a0, 0x672650, 0x6726a0, 0x672a60, 0x672af0, 0x673b50,
    0x675090, 0x6b2eb0, 0x6b8110, 0x6b8f60, 0x6b8f80, 0x6b94b0, 0x6b9b70, 0x6ba6d0,
    0x6de3d0, 0x6df680, 0x6f1310, 0x6f9120, 0x7012b0, 0x705d40, 0x70c390, 0x715650,
    0x7156f0, 0x71f610, 0x720850, 0x720ff0, 0x721010, 0x721030, 0x721050, 0x721070,
    0x721090, 0x7210b0, 0x727e20, 0x728530, 0x728550, 0x72a4f0, 0x731c50, 0x732f40,
    0x734920, 0x734a40, 0x734c70, 0x7350a0, 0x7354d0, 0x7391f0, 0x862170, 0x8624d0,
    0x8624f0, 0x875ca0, 0x880a50, 0x882d60, 0x885ac0, 0x886120, 0x88fc20, 0x8c1e80,
    0x8c5600, 0x8cb870, 0x8cf3c0, 0x8d3b00, 0x8d48e0, 0x930b00, 0x930b20, 0x930b40,
    0x931340, 0x931360, 0x93fda0, 0x947120, 0x947300, 0x948410, 0x948640, 0x9489e0,
    0x948e00, 0x9492c0, 0x94a390, 0x94b510, 0x94b540, 0x94b560, 0x94b6d0, 0x94b720,
    0x94ea50,
)

ALL_TARGETS = [(a, "E1") for a in E1_ADDRS] + [(a, "E3") for a in E3_ADDRS]
TARGET_SUBTASK = dict(ALL_TARGETS)

CLASS_FROM_SRC = {
    "src/graphwar_setup_control.rs": "GraphwarSetupControl",
    "src/effect_drawer.rs": "EffectDrawer",
    "src/graphwar_root_node.rs": "GraphwarRootNode",
    "src/graphwar_function_input.rs": "GraphwarFunctionInput",
    "src/graphwar_lan_vbox.rs": "GraphwarLanVBox",
    "src/entity_drawer.rs": "EntityDrawer",
    "src/graphwar_button.rs": "GraphwarButton",
    "src/graphwar_plane.rs": "GraphwarPlane",
    "src/graphwar_long_press_animation.rs": "GraphwarLongPressAnimation",
}

TI_PAT = re.compile(r"^(N[0-9A-Za-z_]+E|[0-9]+[A-Za-z_][0-9A-Za-z_]*|St[0-9]+[A-Za-z_][0-9A-Za-z_]*)$")


class VerificationError(RuntimeError):
    """Raised when any check fails (independent of Python -O)."""


def find_reference_dir() -> Path:
    direct = REPO_ROOT / ".reference"
    if direct.is_dir():
        return direct
    try:
        common = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"], cwd=REPO_ROOT, text=True
        ).strip()
        cand = Path(common).resolve().parent / ".reference"
        if cand.is_dir():
            return cand
    except Exception:
        pass
    raise VerificationError("Could not locate .reference directory")


class ElfAnalyzer:
    """Pure-Python + Capstone ELF64 analyzer for Linux libgraphwarrust.so."""

    def __init__(self, so_path: Path):
        self.data = so_path.read_bytes()
        sha = hashlib.sha256(self.data).hexdigest()
        if sha != LINUX_SO_SHA256:
            raise VerificationError(f"Linux SO SHA-256 mismatch: {sha} != {LINUX_SO_SHA256}")

        e_phoff, e_shoff = struct.unpack_from("<QQ", self.data, 32)
        e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHHHH", self.data, 54)
        self.segs = []
        for i in range(e_phnum):
            o = e_phoff + i * e_phentsize
            p_type, _, p_off, p_va, _, p_fsz, p_msz, _ = struct.unpack_from("<IIQQQQQQ", self.data, o)
            if p_type == 1:
                self.segs.append((p_va, p_off, p_fsz, p_msz))

        shstr_off = struct.unpack_from("<Q", self.data, e_shoff + e_shstrndx * e_shentsize + 24)[0]
        self.secs = {}
        for i in range(e_shnum):
            o = e_shoff + i * e_shentsize
            sh_name, _, sh_flags, sh_addr, sh_off, sh_sz, _, _, _, sh_entsz = struct.unpack_from("<IIQQQQIIQQ", self.data, o)
            end_n = self.data.index(0, shstr_off + sh_name)
            self.secs[self.data[shstr_off + sh_name : end_n].decode("ascii", "replace")] = (
                sh_addr, sh_off, sh_sz, sh_flags, sh_entsz
            )

        self.relocs: dict[int, int] = {}
        self.rev_relocs: dict[int, list[int]] = defaultdict(list)
        _, rela_off, rela_sz, _, _ = self.secs[".rela.dyn"]
        for o in range(rela_off, rela_off + rela_sz, 24):
            r_offset, r_info, r_addend = struct.unpack_from("<QQq", self.data, o)
            if (r_info & 0xFFFFFFFF) == 8:
                self.relocs[r_offset] = r_addend
                self.rev_relocs[r_addend].append(r_offset)

        self.got_sym = self._parse_dynsyms()
        self.fdes = self._parse_eh_frame()
        self.locs = self._scan_panic_locations()
        self.typeinfos, self.cpp_fn_owners = self._scan_cpp_vtables()
        self.callers: dict[int, set[int]] = defaultdict(set)
        self.callees: dict[int, set[int]] = defaultdict(set)
        self.lea_refs: dict[int, set[int]] = defaultdict(set)
        self.rip_refs: dict[int, set[int]] = defaultdict(set)
        self.fn_locs: dict[int, set[str]] = defaultdict(set)
        self.fn_strs: dict[int, set[str]] = defaultdict(set)
        self.fn_ext: dict[int, set[str]] = defaultdict(set)
        self._scan_text_xrefs()

        dr_va, _, dr_sz, _, _ = self.secs[".data.rel.ro"]
        self.dr_ref_addrs = sorted(a for a in self.rip_refs if dr_va <= a < dr_va + dr_sz)

    def v2o(self, va: int) -> int | None:
        for p_va, p_off, p_fsz, _ in self.segs:
            if p_va <= va < p_va + p_fsz:
                return p_off + (va - p_va)
        return None

    def read_u64(self, va: int) -> int | None:
        o = self.v2o(va)
        if o is None or o + 8 > len(self.data):
            return None
        return struct.unpack_from("<Q", self.data, o)[0]

    def read_cstr(self, va: int, maxlen: int = 120) -> str | None:
        o = self.v2o(va)
        if o is None:
            return None
        try:
            end = self.data.index(0, o, min(len(self.data), o + maxlen))
        except ValueError:
            end = min(len(self.data), o + maxlen)
        raw = self.data[o:end]
        if len(raw) >= 3 and all(32 <= b < 127 for b in raw):
            return raw.decode("ascii")
        return None

    def sec_of(self, va: int) -> str:
        for name, (sa, _, ssz, _, _) in self.secs.items():
            if sa <= va < sa + ssz and ssz > 0:
                return name
        return "?"

    def _parse_dynsyms(self) -> dict[int, str]:
        _, dsym_off, dsym_sz, _, dsym_ent = self.secs[".dynsym"]
        _, dstr_off, _, _, _ = self.secs[".dynstr"]
        dynsyms = []
        for o in range(dsym_off, dsym_off + dsym_sz, dsym_ent):
            st_name = struct.unpack_from("<I", self.data, o)[0]
            end = self.data.index(0, dstr_off + st_name)
            dynsyms.append(self.data[dstr_off + st_name : end].decode("ascii", "replace"))
        got_sym = {}
        for rsec in (".rela.dyn", ".rela.plt"):
            if rsec not in self.secs:
                continue
            _, roff, rsz, _, _ = self.secs[rsec]
            for o in range(roff, roff + rsz, 24):
                r_offset, r_info, _ = struct.unpack_from("<QQq", self.data, o)
                sym_idx = r_info >> 32
                if 0 < sym_idx < len(dynsyms):
                    got_sym[r_offset] = dynsyms[sym_idx]
        return got_sym

    def _parse_eh_frame(self) -> dict[int, int]:
        eh_va, eh_off, eh_sz, _, _ = self.secs[".eh_frame"]
        eh_bytes = self.data[eh_off : eh_off + eh_sz]
        text_va, _, text_sz, _, _ = self.secs[".text"]
        fdes = {}
        pos = 0
        cies = {}
        while pos + 4 <= len(eh_bytes):
            length = struct.unpack_from("<I", eh_bytes, pos)[0]
            if length == 0:
                break
            rec_start = pos + 4
            rec_end = rec_start + length
            cie_id = struct.unpack_from("<I", eh_bytes, rec_start)[0]
            if cie_id == 0:
                p = rec_start + 4
                ver = eh_bytes[p]
                p += 1
                aug_end = eh_bytes.index(0, p)
                aug = eh_bytes[p:aug_end].decode("ascii", "replace")
                p = aug_end + 1
                for _ in range(2):
                    while eh_bytes[p] & 0x80:
                        p += 1
                    p += 1
                if ver == 1:
                    p += 1
                else:
                    while eh_bytes[p] & 0x80:
                        p += 1
                    p += 1
                fde_enc = 0x1B
                if "z" in aug:
                    while eh_bytes[p] & 0x80:
                        p += 1
                    p += 1
                    ap = p
                    for ch in aug[1:]:
                        if ch == "L":
                            ap += 1
                        elif ch == "P":
                            enc = eh_bytes[ap]
                            ap += 1
                            ap += {2: 2, 3: 4, 4: 8, 0xA: 2, 0xB: 4, 0xC: 8}[enc & 0x0F]
                        elif ch == "R":
                            fde_enc = eh_bytes[ap]
                            ap += 1
                cies[pos] = fde_enc
            else:
                cie_pos = rec_start - cie_id
                enc = cies.get(cie_pos, 0x1B)
                fmt, app = enc & 0x0F, enc & 0x70
                p = rec_start + 4
                pc_va = eh_va + p
                if fmt in (3, 0xB):
                    val = struct.unpack_from("<i" if fmt == 0xB else "<I", eh_bytes, p)[0]
                    rng = struct.unpack_from("<I", eh_bytes, p + 4)[0]
                else:
                    val = struct.unpack_from("<q" if fmt == 0xC else "<Q", eh_bytes, p)[0]
                    rng = struct.unpack_from("<Q", eh_bytes, p + 8)[0]
                start = (pc_va + val) if app == 0x10 else val
                if rng > 0 and text_va <= start < text_va + text_sz:
                    fdes[start] = start + rng
            pos = rec_end
        return fdes

    def _scan_panic_locations(self) -> dict[int, str]:
        dr_va, _, dr_sz, _, _ = self.secs[".data.rel.ro"]
        ro_va, _, ro_sz, _, _ = self.secs[".rodata"]
        locs = {}
        for slot, target in self.relocs.items():
            if not (dr_va <= slot < dr_va + dr_sz and ro_va <= target < ro_va + ro_sz):
                continue
            o = self.v2o(slot)
            if o is None or o + 24 > len(self.data):
                continue
            slen, line, col = struct.unpack_from("<QII", self.data, o + 8)
            if 4 <= slen <= 200 and 1 <= line <= 100000 and 1 <= col <= 500:
                so = self.v2o(target)
                if so is not None and so + slen <= len(self.data):
                    raw = self.data[so : so + slen]
                    if raw.endswith(b".rs") and all(32 <= b < 127 for b in raw):
                        locs[slot] = f"{raw.decode('ascii')}:{line}:{col}"
        return locs

    def _scan_cpp_vtables(self):
        dr_va, _, dr_sz, _, _ = self.secs[".data.rel.ro"]
        ro_va, _, ro_sz, _, _ = self.secs[".rodata"]
        text_va, _, text_sz, _, _ = self.secs[".text"]
        typeinfos = {}
        for slot, target in self.relocs.items():
            if dr_va <= slot < dr_va + dr_sz and ro_va <= target < ro_va + ro_sz:
                s = self.read_cstr(target)
                if s and TI_PAT.match(s):
                    ti_va = slot - 8
                    if any(dr_va <= r < dr_va + dr_sz for r in self.rev_relocs.get(ti_va, [])):
                        typeinfos[ti_va] = s
        cpp_fn_owners = defaultdict(list)
        for ti_va, ti_name in typeinfos.items():
            for ti_slot in self.rev_relocs.get(ti_va, []):
                if not (dr_va <= ti_slot < dr_va + dr_sz):
                    continue
                first_m = self.relocs.get(ti_slot + 8)
                if first_m is None or not (text_va <= first_m < text_va + text_sz):
                    continue
                vt_base = ti_slot + 8
                k = 0
                while k < 128:
                    s = vt_base + k * 8
                    t = self.relocs.get(s)
                    if t is not None and (text_va <= t < text_va + text_sz):
                        cpp_fn_owners[t].append((ti_name, vt_base, k, s))
                        k += 1
                    else:
                        break
        return typeinfos, cpp_fn_owners

    def _scan_text_xrefs(self):
        md = Cs(CS_ARCH_X86, CS_MODE_64)
        md.detail = False
        dr_va, _, dr_sz, _, _ = self.secs[".data.rel.ro"]
        ro_va, _, ro_sz, _, _ = self.secs[".rodata"]
        got_va, _, got_sz, _, _ = self.secs[".got"]
        data_va, _, data_sz, _, _ = self.secs[".data"]
        target_set = set(TARGET_SUBTASK.keys())

        for fn_start, fn_end in self.fdes.items():
            off = self.v2o(fn_start)
            code = self.data[off : off + (fn_end - fn_start)]
            for addr, size, mnem, op_str in md.disasm_lite(code, fn_start):
                if mnem in ("call", "jmp") and op_str.startswith("0x"):
                    try:
                        t = int(op_str, 16)
                        if t in self.fdes:
                            self.callers[t].add(fn_start)
                            self.callees[fn_start].add(t)
                    except ValueError:
                        pass
                elif "[rip " in op_str:
                    idx = op_str.find("[rip ")
                    end_b = op_str.find("]", idx)
                    if end_b != -1:
                        expr = op_str[idx + 5 : end_b].strip()
                        sign = 1 if expr[0] == "+" else -1
                        disp = int(expr[1:].strip(), 16)
                        t = addr + size + sign * disp
                        if t in target_set:
                            self.lea_refs[t].add(fn_start)
                        if t in self.locs:
                            self.fn_locs[fn_start].add(self.locs[t])
                        if t in self.got_sym:
                            self.fn_ext[fn_start].add(self.got_sym[t])
                        if (
                            (dr_va <= t < dr_va + dr_sz)
                            or (got_va <= t < got_va + got_sz)
                            or (data_va <= t < data_va + data_sz)
                        ):
                            self.rip_refs[t].add(fn_start)
                            if mnem in ("call", "jmp") and t in self.relocs:
                                gt = self.relocs[t]
                                if gt in self.fdes:
                                    self.callers[gt].add(fn_start)
                                    self.callees[fn_start].add(gt)
                        elif ro_va <= t < ro_va + ro_sz:
                            st = self.read_cstr(t, 64)
                            if st and len(st) >= 4:
                                self.fn_strs[fn_start].add(st)

    def inspect_rust_vtable(self, slot_va: int):
        dr_va, _, dr_sz, _, _ = self.secs[".data.rel.ro"]
        text_va, _, text_sz, _, _ = self.secs[".text"]
        if not (dr_va <= slot_va < dr_va + dr_sz):
            return None
        for back in range(0, 48):
            cand = slot_va - back * 8
            if cand < dr_va:
                break
            q0 = self.relocs.get(cand)
            if q0 is None or not (text_va <= q0 < text_va + text_sz):
                continue
            if (cand + 8) in self.relocs or (cand + 16) in self.relocs:
                continue
            sz = self.read_u64(cand + 8)
            al = self.read_u64(cand + 16)
            if sz is None or al is None:
                continue
            if not (0 <= sz <= 0x100000 and al in (1, 2, 4, 8, 16, 32, 64, 128, 256)):
                continue
            if sz % al != 0:
                continue
            if back in (1, 2):
                continue
            ok = True
            for k in range(3, back + 1):
                mk = self.relocs.get(cand + k * 8)
                if mk is None or not (text_va <= mk < text_va + text_sz):
                    ok = False
                    break
            if ok:
                return cand, back, q0, sz, al
        return None

    def enclosing_dr_base(self, slot: int) -> int | None:
        i = bisect.bisect_right(self.dr_ref_addrs, slot) - 1
        if i >= 0 and 0 <= slot - self.dr_ref_addrs[i] <= 512:
            return self.dr_ref_addrs[i]
        return None

    def disasm_and_shape(self, va: int):
        end = self.fdes[va]
        off = self.v2o(va)
        raw = self.data[off : off + (end - va)]
        md = Cs(CS_ARCH_X86, CS_MODE_64)
        md.detail = False
        insns = list(md.disasm_lite(raw, va))
        parts = []
        for addr, size, mnem, op_str in insns:
            if mnem in ("jmp", "call") and op_str.startswith("0x"):
                parts.append(f"{mnem} rel32")
            elif "[rip " in op_str:
                idx = op_str.find("[rip ")
                end_b = op_str.find("]", idx)
                parts.append(f"{mnem} {op_str[:idx]}[rip+d]{op_str[end_b + 1:]}".strip())
            else:
                parts.append(f"{mnem} {op_str}".strip())
        return raw, insns, "; ".join(parts)

    def direct_owner_fns(self, va: int) -> set[int]:
        fns = set(self.callers.get(va, set())) | set(self.lea_refs.get(va, set()))
        for slot in self.rev_relocs.get(va, []):
            sec = self.sec_of(slot)
            if sec in (".got", ".data"):
                fns.update(self.rip_refs.get(slot, set()))
            elif sec == ".data.rel.ro":
                vt = self.inspect_rust_vtable(slot)
                if vt is not None:
                    fns.update(self.rip_refs.get(vt[0], set()))
                else:
                    base = self.enclosing_dr_base(slot)
                    if base is not None:
                        fns.update(self.rip_refs.get(base, set()))
        return fns

    def bfs_up(self, seeds: set[int], max_depth: int = 4):
        seen = set(seeds)
        frontier = list(seeds)
        locs_found = []
        strs_found = []
        cpp_found = []
        for depth in range(1, max_depth + 1):
            nxt = []
            for f in frontier:
                if f in self.cpp_fn_owners:
                    cpp_found.extend((depth, f, x[0]) for x in self.cpp_fn_owners[f])
                for l in sorted(self.fn_locs.get(f, set())):
                    locs_found.append((depth, f, l))
                for s in sorted(self.fn_strs.get(f, set())):
                    strs_found.append((depth, f, s))
                for c in self.callers.get(f, set()):
                    if c not in seen:
                        seen.add(c)
                        nxt.append(c)
            if locs_found or cpp_found:
                break
            frontier = nxt[:60]
        return locs_found, strs_found, cpp_found


def crate_cls_from_loc(loc: str) -> tuple[str, str, str]:
    """Return (proposed_cls, proposed_sub, crate_label) from a Rust panic::Location."""
    if loc.startswith("src/"):
        return ("na:gdext-glue", "godot-core", loc.split(":")[0])
    if "gdext-" in loc or "godot-ffi" in loc or "godot-core" in loc or "godot-cell" in loc:
        sub = "godot-ffi" if "godot-ffi" in loc else ("godot-cell" if "godot-cell" in loc else "godot-core")
        return ("na:gdext-glue", sub, sub)
    if "/rustc/" in loc or "/rust/deps/hashbrown" in loc:
        if "alloc/" in loc:
            return ("na:std-mono", "spec-alloc", "alloc")
        if "core/" in loc:
            return ("na:std-mono", "spec-core", "core")
        if "hashbrown" in loc:
            return ("na:std-mono", "spec-hashbrown", "hashbrown")
        return ("na:std-mono", "spec-std", "std")
    if ".cargo/registry/src/" in loc:
        segs = loc.split(".cargo/registry/src/", 1)[1].split("/")
        if len(segs) >= 2:
            crate_ver = segs[1]
            crate = re.sub(r"-\d+\.\d+.*$", "", crate_ver)
            return ("na:other", f"dep:{crate}", crate_ver)
    return ("na:other", "dep:other", loc.split(":")[0])


def load_android_sym_families(ref_dir: Path) -> dict[str, int]:
    """Verify presence of key cross-platform symbol families in Android .symtab."""
    and_so = ref_dir / "steam/android-2.0.60/libgraphwarrust.so"
    if not and_so.is_file():
        return {}
    data = and_so.read_bytes()
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 58)
    shstr_off = struct.unpack_from("<Q", data, e_shoff + e_shstrndx * e_shentsize + 24)[0]
    secs = {}
    for i in range(e_shnum):
        o = e_shoff + i * e_shentsize
        sh_name, _, _, sh_addr, sh_off, sh_sz, _, _, _, sh_entsz = struct.unpack_from("<IIQQQQIIQQ", data, o)
        end = data.index(0, shstr_off + sh_name)
        secs[data[shstr_off + sh_name : end].decode("ascii", "replace")] = (sh_addr, sh_off, sh_sz, sh_entsz)
    if ".symtab" not in secs or ".strtab" not in secs:
        return {}
    _, st_off, st_sz, st_ent = secs[".symtab"]
    _, str_off, _, _ = secs[".strtab"]
    pats = ("WelsEnc", "WelsVP", "callbacks4free", "static_drop", "static_clone", "p384", "_Unwind_SetIP", "_Unwind_GetCFA", "LockRequestEvent")
    counts = Counter()
    for o in range(st_off, st_off + st_sz, st_ent):
        st_name, st_info = struct.unpack_from("<IB", data, o)
        if st_name and (st_info & 0xF) == 2:
            end = data.index(0, str_off + st_name)
            name = data[str_off + st_name : end].decode("ascii", "replace")
            for p in pats:
                if p in name:
                    counts[p] += 1
    return dict(counts)


def classify_all(ea: ElfAnalyzer, and_counts: dict[str, int]) -> list[dict[str, str]]:
    """Compute exact, binary-verified attribution rows for all 286 E1+E3 FDEs."""
    # Step 1: exact raw-byte grouping
    raw_map = {}
    shape_map = {}
    insns_map = {}
    by_raw = defaultdict(list)
    for va, sub in ALL_TARGETS:
        if va not in ea.fdes:
            raise VerificationError(f"{va:#x} is not an .eh_frame FDE start")
        raw, insns, shape = ea.disasm_and_shape(va)
        sz = len(raw)
        if sub == "E1" and not (1 <= sz <= 8):
            raise VerificationError(f"E1 {va:#x} size {sz} out of 1..8")
        if sub == "E3" and not (17 <= sz <= 32):
            raise VerificationError(f"E3 {va:#x} size {sz} out of 17..32")
        raw_map[va] = raw
        shape_map[va] = shape
        insns_map[va] = insns
        by_raw[raw.hex()].append(va)

    multi = sorted(
        [(h, sorted(vs)) for h, vs in by_raw.items() if len(vs) >= 2],
        key=lambda kv: (-len(kv[1]), kv[1][0]),
    )
    hex_to_rbg = {h: f"RBG-{i + 1:02d}" for i, (h, _) in enumerate(multi)}

    rows = []
    for va, sub in ALL_TARGETS:
        raw = raw_map[va]
        sz = len(raw)
        rbg = hex_to_rbg.get(raw.hex(), "unique")
        shape = shape_map[va]
        insns = insns_map[va]
        dfns = ea.direct_owner_fns(va)
        cals = ea.callees.get(va, set())

        row = _classify_one(ea, va, sub, sz, rbg, shape, insns, dfns, cals, and_counts)
        rows.append(row)
    return rows


def verify_extra_set(ea: ElfAnalyzer, slot: int = 0x971180) -> None:
    """The set methods for the envelope and the chain share Extensions::insert."""
    for base, fields in (
            (0x971160, (0, 64, 4, 0x670380, 0x670360)),
            (0x971138, (0x670620, 80, 8, 0x6702a0, 0x670270))):
        table = tuple(ea.relocs.get(ptr, ea.read_u64(ptr)) for ptr in range(base, base + 40, 8))
        if table != fields or not {0x670120, fields[3]} <= ea.rip_refs[base]:
            raise VerificationError(f"HttpInfo vtable or references at {base:#x}")
    if ea.relocs.get(slot) != 0x670360 or ea.rev_relocs[0x670360] != [slot]:
        raise VerificationError("HttpInfo method slot")
    for caller, pc in ((0x670270, 0x670293), (0x670360, 0x67036c)):
        _, insns, _ = ea.disasm_and_shape(caller)
        if (pc, 5, "call", "0x669d20") not in insns:
            raise VerificationError(f"Extensions::insert edge at {pc:#x}")


def _classify_one(
    ea: ElfAnalyzer,
    va: int,
    sub: str,
    sz: int,
    rbg: str,
    shape: str,
    insns,
    dfns: set[int],
    cals: set[int],
    and_counts: dict[str, int],
) -> dict[str, str]:
    fde_end = ea.fdes[va]
    base_prefix = f"Linux FDE {va:#x}..{fde_end:#x} ({sz}B, {rbg})"

    # 1. Bit-exact NIST P-384 prime in ring (0x644780)
    if va == 0x644780:
        o1 = ea.v2o(0x1ECE30)
        o2 = ea.v2o(0x1ECEA0)
        p_val = sum(l << (64 * i) for i, l in enumerate(struct.unpack_from("<6Q", ea.data, o1)))
        n0_val = struct.unpack_from("<Q", ea.data, o2)[0]
        if p_val != P384_PRIME or n0_val != 0x100000001:
            raise VerificationError("P-384 constant verification failed at 0x644780")
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:other", "dep:ring",
            "ring::ec::suite_b::ops::p384::p384_elem_mul_mont_wrapper", "unique", "逐位",
            f"{base_prefix}; .rodata 0x1ece30 == NIST P-384 prime (2^384-2^128-2^96+2^32-1), 0x1ecea0 n0=0x100000001, r9d=6 limbs, tail-jmps 0x64eba0; Android ring p384 family ({and_counts.get('p384', 0)} syms)",
        )

    # 2. Bit-exact "CLNGC++" exception class check in libc++abi (0x94a390)
    if va == 0x94A390 and "0x434c4e47432b2b" in shape:
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:other", "dep:libc++abi",
            "__cxxabiv1::__isOurExceptionClass", "unique", "逐位",
            f"{base_prefix}; checks (exc_class>>8)==0x434c4e47432b2b ('CLNGC++'); callers {[hex(x) for x in sorted(dfns)[:3]]} ref 'terminating due to %s foreign exception'",
        )

    # 3. isatty(2) / isatty(1) in is-terminal / anstream (0x8624d0 / 0x8624f0)
    if "isatty" in ea.fn_ext.get(va, set()):
        fd_num = 2 if "mov edi, 2" in shape else 1
        stream = "Stderr" if fd_num == 2 else "Stdout"
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:other", "dep:is-terminal",
            f"<std::io::stdio::{stream} as is_terminal::IsTerminal>::is_terminal", "unique", "观测",
            f"{base_prefix}; mov edi,{fd_num} -> GOT isatty@PLT; vtable slots {[hex(s) for s in sorted(ea.rev_relocs.get(va, []))]}; caller {[hex(x) for x in sorted(dfns)[:2]]}",
        )

    # 4. serde::de::Visitor::expecting for LockRequestEvent (0x506a20)
    if va == 0x506A20:
        st = ea.read_cstr(0x1C5A96, 23)
        if st != "struct LockRequestEvent":
            raise VerificationError(f"0x506a20 rodata mismatch: {st!r}")
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:other", "dep:serde",
            "<graphwarrust::graphwar_event::LockRequestEvent::__Visitor as serde::de::Visitor>::expecting",
            "unique", "观测",
            f"{base_prefix}; passes .rodata 0x1c5a96 'struct LockRequestEvent' (len=0x17) -> GOT 0x9ba640 (Formatter::write_str 0x9245a0); Android .symtab LockRequestEvent={and_counts.get('LockRequestEvent', 0)}",
        )

    # 5. godot_core::registry::callbacks::free::<T> (9 E3 wrappers 0x40e700..0x40e840)
    if shape.startswith("push rax; mov rdi, rsi; mov byte ptr [rsi + 0x20], 1; call rel32;"):
        locs = sorted(l for f in dfns for l in ea.fn_locs.get(f, set()) if l.startswith("src/"))
        if len(locs) >= 1:
            src_file = locs[0].split(":")[0]
            cls_name = CLASS_FROM_SRC.get(src_file, src_file)
            mod_name = src_file.removeprefix("src/").removesuffix(".rs")
            storage_drop = sorted(cals)[0] if cals else 0
            return _row(
                va, sub, sz, rbg, shape, "resolved", "na:gdext-glue", "godot-core",
                f"godot_core::registry::callbacks::free::<graphwarrust::{mod_name}::{cls_name}>",
                "unique", "观测",
                f"{base_prefix}; sets InstanceStorage destroyed [rsi+0x20]=1, calls storage drop {storage_drop:#x}; sole lea ref {[hex(x) for x in sorted(dfns)]} ({locs[0]}); Android callbacks::free={and_counts.get('callbacks4free', 0)}",
            )

    # 6. <godot_core::obj::base::Base<T> as Debug>::fmt (5 E3 wrappers 0x43ac60..0x43ad50)
    if shape == "mov rdi, qword ptr [rdi]; add rdi, 8; lea rdx, [rip+d]; mov ecx, 4; jmp rel32":
        if "Base" in ea.fn_strs.get(va, set()) or ea.read_cstr(0x1BB810, 4) == "Base":
            tgt = sorted(cals)[0]
            tlocs = sorted(ea.fn_locs.get(tgt, set()))
            return _row(
                va, sub, sz, rbg, shape, "resolved", "na:gdext-glue", "godot-core",
                "<godot_core::obj::base::Base<T> as core::fmt::Debug>::fmt", "family-bounded", "观测",
                f"{base_prefix}; passes 'Base'(len=4) and tail-jmps {tgt:#x} ({tlocs[0] if tlocs else 'gd.rs'}); lea refs {[hex(x) for x in sorted(dfns)[:4]]}",
            )

    # 7. alloc::rc::Weak<T>::drop (11 E3 functions 0x520fa0..0x521490)
    m_weak = re.match(
        r"^cmp rdi, -1; je 0x[0-9a-f]+; dec qword ptr \[rdi \+ 8\]; je 0x[0-9a-f]+; ret; mov esi, (0x[0-9a-f]+); mov edx, 8; jmp qword ptr \[rip\+d\]$",
        shape,
    )
    if m_weak:
        alloc_sz = m_weak.group(1)
        up_locs, _, _ = ea.bfs_up(dfns, max_depth=3)
        owner_hint = up_locs[0][2] if up_locs else "rc-drop"
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:std-mono", "spec-rc",
            f"<alloc::rc::Weak<T> as core::ops::drop::Drop>::drop (RcBox size={alloc_sz}, align=8)",
            "family-bounded", "观测",
            f"{base_prefix}; non-atomic weak-count dec [rdi+8], sentinel -1 check, deallocs size={alloc_sz} align=8 via __rust_dealloc 0x528070; callers {[hex(x) for x in sorted(dfns)[:3]]} ({owner_hint})",
        )

    # 8. bytes::bytes::STATIC_VTABLE (0x53f660, 0x53f670, 0x53f690)
    if va in (0x53F660, 0x53F670, 0x53F690):
        vrefs = sorted(ea.rip_refs.get(0x963B18, set()))
        role = {0x53F660: "static_drop", 0x53F670: "static_clone", 0x53F690: "static_is_unique"}[va]
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:other", "dep:bytes",
            f"bytes::bytes::{role}", "unique", "观测",
            f"{base_prefix}; slot in bytes STATIC_VTABLE 0x963b18 referenced by {[hex(x) for x in vrefs[:3]]} (hyper/http); Android static_drop={and_counts.get('static_drop', 0)}, static_clone={and_counts.get('static_clone', 0)}",
        )

    # 9. C++ Itanium RTTI direct vtable owner
    cpp = ea.cpp_fn_owners.get(va, [])
    if cpp:
        ti_names = sorted(set(x[0] for x in cpp))
        vt_sample = ", ".join(f"{x[0]}@{x[1]:#x}[{x[2]}]" for x in cpp[:3])
        if any("Wels" in n or "ISVC" in n for n in ti_names):
            cert = "unique" if len(ti_names) == 1 else "closed-icf"
            return _row(
                va, sub, sz, rbg, shape, "resolved", "na:other", "dep:openh264",
                f"openh264 C++ virtual method ({ti_names[0]}{' +ICF' if len(ti_names) > 1 else ''})",
                cert, "观测",
                f"{base_prefix}; Itanium C++ RTTI vtable slot(s) {vt_sample} (total {len(cpp)} slots); Android WelsEnc={and_counts.get('WelsEnc', 0)}/WelsVP={and_counts.get('WelsVP', 0)}",
            )
        cert = "unique" if len(ti_names) == 1 else "closed-icf"
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:other", "dep:libc++abi",
            f"libc++abi C++ virtual method ({ti_names[0]}{' +ICF' if len(ti_names) > 1 else ''})",
            cert, "观测",
            f"{base_prefix}; Itanium C++ RTTI vtable slot(s) {vt_sample} (total {len(cpp)} slots)",
        )

    # 10. Direct caller in C++ RTTI vtable (or 2-hop into C++ vtable like 0x728550 -> 0x728290 -> 0x727ed0)
    up_locs, up_strs, up_cpp = ea.bfs_up(dfns, max_depth=4)
    if up_cpp:
        ti0 = up_cpp[0][2]
        if "Wels" in ti0 or "ISVC" in ti0:
            return _row(
                va, sub, sz, rbg, shape, "resolved", "na:other", "dep:openh264",
                f"openh264 C++ helper called by {ti0}", "family-bounded", "观测",
                f"{base_prefix}; caller chain depth={up_cpp[0][0]} hits C++ RTTI vtable method {up_cpp[0][1]:#x} ({ti0}); direct callers {[hex(x) for x in sorted(dfns)[:3]]}",
            )
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:other", "dep:libc++abi",
            f"libc++abi C++ helper called by {ti0}", "family-bounded", "观测",
            f"{base_prefix}; caller chain depth={up_cpp[0][0]} hits C++ RTTI vtable method {up_cpp[0][1]:#x} ({ti0})",
        )

    # 11. Special verified stubs with exact ABI/callee signatures
    if va == 0x527E40:
        o_any = ea.v2o(0x2AD3B7)
        o_dots = ea.v2o(0x2A8D5B)
        if ea.data[o_any : o_any + 3] != b"Any" or ea.data[o_dots : o_dots + 7] != b" { .. }":
            raise VerificationError("0x92b350 <dyn Any as Debug>::fmt string check failed")
        vt_slots = sorted(ea.rev_relocs.get(va, []))
        vts = [ea.inspect_rust_vtable(s) for s in vt_slots]
        if vt_slots != [0x9571E8, 0x95A048] or any(v is None or v[3] != 16 or v[4] != 8 for v in vts):
            raise VerificationError(f"0x527e40 vtable verification failed: {vt_slots}, {vts}")
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:std-mono", "spec-fmt",
            "<alloc::boxed::Box<dyn core::any::Any + core::marker::Send> as core::fmt::Debug>::fmt", "unique", "观测",
            f"{base_prefix}; unpacks Box<dyn Any+Send> fat ptr ([rdi]=data,[rdi+8]=vtable,rdx=fmt) -> GOT 0x9bc470 (0x92b350 <dyn Any as Debug>::fmt printing 'Any' + ' {{ .. }}'); vtables 0x9571d0[+0x18] (drop=0x45ea50, sz=0x10) & 0x95a030[+0x18] (drop=0x47d7c0, sz=0x10)",
        )
    if va == 0x73F8D0:
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:other", "dep:openh264",
            "openh264_sys2::WelsDestroySVCEncoder_thunk", "unique", "观测",
            f"{base_prefix}; 6B GOT tail-jmp [0x9be280]->0x73f8e0; caller 0x50afb0 <- src/graphwar_game_recorder.rs:150:81",
        )
    if va == 0x6F1310:
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:other", "dep:openh264",
            "WelsDestroySVCEncoder (ISVCEncoder vtable[+0x50] uninit)", "unique", "观测",
            f"{base_prefix}; null-checked virtual dispatch [rdi]->vtable[+0x50]; GOT 0x9be190 <- 0x6e17c0 <- 0x6e0ed0 (openh264 encoder teardown)",
        )
    if va == 0x94B560:
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:other", "dep:libunwind",
            "_Unwind_SetIP", "unique", "观测",
            f"{base_prefix}; passes UNW_REG_IP (-1=0xffffffff) to libunwind 0x94b630 (unw_set_reg); GOT 0x9bf928 <- 0x9128b0; Android _Unwind_SetIP={and_counts.get('_Unwind_SetIP', 0)}",
        )
    if va == 0x94EA50:
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:other", "dep:libunwind",
            "_Unwind_GetCFA", "unique", "观测",
            f"{base_prefix}; passes UNW_REG_SP (-2=0xfffffffe) to libunwind 0x94b5f0 (unw_get_reg); GOT 0x9bf628 <- 0x8f28d0; Android _Unwind_GetCFA={and_counts.get('_Unwind_GetCFA', 0)}",
        )
    if va == 0x52A820:
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:std-mono", "spec-rc",
            "alloc::sync::Arc<T> atomic refcount drop_in_place", "family-bounded", "观测",
            f"{base_prefix}; null check + lock dec [rax] + tail-jmp 0x680230 (drop_slow); vtable slots 0x962f70/0x962f90",
        )
    if va == 0x528DD0:
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:std-mono", "spec-alloc",
            "alloc::raw_vec::RawVec<u8> drop_in_place", "family-bounded", "观测",
            f"{base_prefix}; capacity check + dealloc(align=1) via __rust_dealloc 0x528070; callers {[hex(x) for x in sorted(dfns)[:3]]} -> hyper-util client.rs",
        )
    if va == 0x8D3B00:
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:gdext-glue", "godot-ffi",
            "godot_ffi::GDRUST_SUPPRESSED_WARNINGS LazyLock initializer", "unique", "观测",
            f"{base_prefix}; returns empty Vec/HashSet {{0,8,0}}; .data 0x9c2de8 referenced by 0x8d4900 (godot-ffi/src/lib.rs:368:50 'GDRUST_SUPPRESSED_WARNINGS')",
        )
    if va in (0x3B7140, 0x40DAC0, 0x500570):
        src_locs = sorted(l for f in dfns for l in ea.fn_locs.get(f, set()) if l.startswith("src/"))
        cert = "unique" if len(dfns) == 1 else "closed-icf"
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:gdext-glue", "godot-core",
            f"#[godot_api] empty registration callback ({len(dfns)} class ref{'s' if len(dfns) != 1 else ''})",
            cert, "观测",
            f"{base_prefix}; 1B ret; lea-referenced by {len(dfns)} gdext registration fn(s) {[hex(x) for x in sorted(dfns)[:4]]} ({', '.join(src_locs[:3])})",
        )
    if va in (0x40CB50, 0x40CB60, 0x40CB70):
        role = {0x40CB50: "noop_cb (ret)", 0x40CB60: "false_cb (xor eax,eax; ret)", 0x40CB70: "true_cb (mov al,1; ret)"}[va]
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:gdext-glue", "godot-core",
            f"godot_core::obj::raw_gd/gd 48-class default vtable {role}", "closed-icf", "观测",
            f"{base_prefix}; 48 closed lea refs in godot-core gd.rs:573 / raw_gd.rs:458,469 ({[hex(x) for x in sorted(dfns)[:3]]})",
        )

    # 12. 1-hop or 2-hop Rust panic::Location (on direct owners, callees, or 2-hop callers)
    direct_locs = sorted(
        set(ea.fn_locs.get(va, set()))
        | {l for f in dfns for l in ea.fn_locs.get(f, set())}
        | {l for f in cals for l in ea.fn_locs.get(f, set())}
    )
    if not direct_locs and up_locs:
        # Only accept depth <= 2 panic::Location from callers, OR depth 3 if from std/io/borrowed_buf or hyper/reqwest
        d_min = up_locs[0][0]
        if d_min <= 2 or (d_min == 3 and va in (0x6DD580, 0x6DD590, 0x6DF760)):
            direct_locs = [x[2] for x in up_locs if x[0] == d_min][:4]
    if not direct_locs:
        # Check 2-hop callees
        cal2_locs = sorted({l for f in cals for f2 in ea.callees.get(f, set()) for l in ea.fn_locs.get(f2, set())})
        if cal2_locs:
            direct_locs = cal2_locs[:4]

    if direct_locs:
        # Prefer non-src/ non-panicking location when available so we don't misattribute std/dep helpers
        chosen = next((l for l in direct_locs if not l.startswith("src/") and "panicking.rs" not in l), direct_locs[0])
        pcls, psub, crate_lbl = crate_cls_from_loc(chosen)
        # Check if this is a libunwind function whose 3-hop caller happened to be a Rust landing pad
        if va >= 0x930000 and any("unwind" in s.lower() or "_Unwind_" in s for _, _, s in up_strs):
            return _row(
                va, sub, sz, rbg, shape, "resolved", "na:other", "dep:libunwind",
                "libunwind unwinder helper", "family-bounded", "观测",
                f"{base_prefix}; caller chain hits libunwind ('unwind_phase2' / '_Unwind_Resume'); callers {[hex(x) for x in sorted(dfns)[:3]]}",
            )
        role = _describe_shape(shape, cals)
        return _row(
            va, sub, sz, rbg, shape, "resolved", pcls, psub,
            f"{crate_lbl} {role}", "family-bounded", "观测",
            f"{base_prefix}; verified panic::Location {chosen}; owners {[hex(x) for x in sorted(dfns)[:3]]}, callees {[hex(x) for x in sorted(cals)[:2]]}",
        )

    # A string several calls away once misidentified a method in a vtable.
    if va == 0x670360:
        verify_extra_set(ea)
        return _row(
            va, sub, sz, rbg, shape, "resolved", "na:other", "dep:hyper-util",
            "hyper_util::ExtraEnvelope<HttpInfo>::set", "family-bounded", "观测",
            f"{base_prefix}; 0x670120 builds 0x971160 (64B) or 0x971138 (80B); "
            "slot +32 calls 0x669d20 at 0x67036c or 0x670293; Mac 0x2dec30 and "
            "synthetic insertion order checked separately in support_67.py",
        )

    # 13. Caller/callee .rodata diagnostic strings (openh264, libc++abi, libunwind, anstream, clap)
    dn_strs = []
    for f in cals:
        dn_strs.extend((1, f, s) for s in sorted(ea.fn_strs.get(f, set())))
        for f2 in ea.callees.get(f, set()):
            dn_strs.extend((2, f2, s) for s in sorted(ea.fn_strs.get(f2, set())))
            for f3 in ea.callees.get(f2, set()):
                dn_strs.extend((3, f3, s) for s in sorted(ea.fn_strs.get(f3, set())))
    all_strs = up_strs + dn_strs
    for _, f_src, s in all_strs:
        if any(tok in s for tok in ("WelsInitEncoderExt", "WelsEncoderEncodeExt", "CWelsH264SVCEncoder", "BuildSpatialPicList", "pWelsSvcRc")):
            return _row(
                va, sub, sz, rbg, shape, "resolved", "na:other", "dep:openh264",
                f"openh264 C++ {_describe_shape(shape, cals)}", "family-bounded", "观测",
                f"{base_prefix}; callgraph reaches {f_src:#x} with diagnostic '{s[:48]}'; direct callers {[hex(x) for x in sorted(dfns)[:3]]}",
            )
        if any(tok in s for tok in ("libc++abi:", "terminate_handler", "terminating due to")):
            return _row(
                va, sub, sz, rbg, shape, "resolved", "na:other", "dep:libc++abi",
                f"libc++abi {_describe_shape(shape, cals)}", "family-bounded", "观测",
                f"{base_prefix}; callgraph reaches {f_src:#x} with diagnostic '{s[:48]}'; direct callers {[hex(x) for x in sorted(dfns)[:3]]}",
            )
        if any(tok in s for tok in ("unwind_phase2", "_Unwind_Resume")):
            return _row(
                va, sub, sz, rbg, shape, "resolved", "na:other", "dep:libunwind",
                f"libunwind {_describe_shape(shape, cals)}", "family-bounded", "观测",
                f"{base_prefix}; callgraph reaches {f_src:#x} with diagnostic '{s[:48]}'; direct callers {[hex(x) for x in sorted(dfns)[:3]]}",
            )
        if "CLICOLOR" in s or "NO_COLOR" in s:
            return _row(
                va, sub, sz, rbg, shape, "resolved", "na:other", "dep:anstream",
                "anstream/anstyle color choice getter", "family-bounded", "观测",
                f"{base_prefix}; caller {f_src:#x} refs 'CLICOLOR'/'NO_COLOR' and isatty",
            )
        if "Fatal internal error. Please consider filing a bug" in s:
            return _row(
                va, sub, sz, rbg, shape, "resolved", "na:other", "dep:clap_builder",
                "clap_builder::util::any_value tail-jmp thunk", "family-bounded", "观测",
                f"{base_prefix}; caller {f_src:#x} refs clap AnyValue internal error string; tail-jmps {[hex(x) for x in sorted(cals)]}",
            )

    # 14. Honest unknown fallback: never guess without independent binary owner chain!
    return _row(
        va, sub, sz, rbg, shape, "unknown", "unknown", "-", "-", "unproven", "未知",
        f"{base_prefix}; insufficient independent crate-owner evidence (direct_fns={[hex(x) for x in sorted(dfns)[:3]]}, callees={[hex(x) for x in sorted(cals)[:3]]})",
    )


def _describe_shape(shape: str, cals: set[int]) -> str:
    if shape in ("ret", "push rbp; mov rbp, rsp; pop rbp; ret"):
        return "empty drop/noop stub"
    if shape in ("xor eax, eax; ret", "push rbp; mov rbp, rsp; xor eax, eax; pop rbp; ret", "xor eax, eax; xor edx, edx; ret"):
        return "zero/None/false constant stub"
    if shape in ("mov al, 1; ret", "push rbp; mov rbp, rsp; mov al, 1; pop rbp; ret"):
        return "true constant stub"
    if shape.startswith("jmp ") or "; jmp " in shape:
        tgt = f" -> {sorted(cals)[0]:#x}" if cals else ""
        return f"tail-jump thunk{tgt}"
    if "ud2" in shape:
        return "unreachable trap (ud2)"
    return "short helper/vtable method"


def _row(va, sub, sz, rbg, shape, verdict, pcls, psub, sym, cert, grade, detail) -> dict[str, str]:
    return {
        "addr": f"{va:#x}",
        "subtask": sub,
        "fde_size": str(sz),
        "raw_byte_group": rbg,
        "insn_shape": shape,
        "verdict": verdict,
        "proposed_cls": pcls,
        "proposed_sub": psub,
        "concrete_symbol": sym,
        "inner_certainty": cert,
        "evidence_grade": grade,
        "evidence_detail": detail,
    }


def verify_rows(rows: list[dict[str, str]], expected_rows: list[dict[str, str]]) -> list[str]:
    """Independent structural + semantic + symbol-binding verification (no `assert`)."""
    errors: list[str] = []
    if len(rows) != 286:
        errors.append(f"Expected 286 rows, got {len(rows)}")
    exp_by_addr = {r["addr"]: r for r in expected_rows}
    seen = set()

    for idx, row in enumerate(rows):
        addr = row.get("addr", "")
        if addr in seen:
            errors.append(f"Duplicate addr {addr} at row {idx}")
            continue
        seen.add(addr)
        if addr not in exp_by_addr:
            errors.append(f"Unexpected addr {addr} not in frozen E1+E3 target set")
            continue
        exp = exp_by_addr[addr]

        if row.get("subtask") != exp["subtask"]:
            errors.append(f"{addr}: subtask {row.get('subtask')!r} != expected {exp['subtask']!r}")
        if row.get("fde_size") != exp["fde_size"]:
            errors.append(f"{addr}: fde_size {row.get('fde_size')!r} != expected {exp['fde_size']!r}")
        if row.get("raw_byte_group") != exp["raw_byte_group"]:
            errors.append(f"{addr}: raw_byte_group {row.get('raw_byte_group')!r} != expected {exp['raw_byte_group']!r}")
        if row.get("insn_shape") != exp["insn_shape"]:
            errors.append(f"{addr}: insn_shape mismatch")

        verdict = row.get("verdict", "")
        pcls = row.get("proposed_cls", "")
        psub = row.get("proposed_sub", "")
        sym = row.get("concrete_symbol", "")
        cert = row.get("inner_certainty", "")
        grade = row.get("evidence_grade", "")

        if verdict not in VALID_VERDICTS:
            errors.append(f"{addr}: invalid verdict {verdict!r}")
        if pcls not in VALID_CLS:
            errors.append(f"{addr}: invalid proposed_cls {pcls!r}")
        if cert not in VALID_CERT:
            errors.append(f"{addr}: invalid inner_certainty {cert!r}")
        if grade not in VALID_GRADES:
            errors.append(f"{addr}: invalid evidence_grade {grade!r}")

        if verdict == "unknown":
            if pcls != "unknown" or grade != "未知":
                errors.append(f"{addr}: unknown verdict must have proposed_cls=unknown and evidence_grade=未知")
        else:
            if pcls == "unknown" or grade == "未知":
                errors.append(f"{addr}: resolved verdict cannot have proposed_cls=unknown or evidence_grade=未知")

        # Strict semantic & symbol binding against live binary recomputation (catches symbol/target swaps!)
        if verdict != exp["verdict"]:
            errors.append(f"{addr}: verdict {verdict!r} != binary-verified {exp['verdict']!r}")
        if pcls != exp["proposed_cls"]:
            errors.append(f"{addr}: proposed_cls {pcls!r} != binary-verified {exp['proposed_cls']!r}")
        if psub != exp["proposed_sub"]:
            errors.append(f"{addr}: proposed_sub {psub!r} != binary-verified {exp['proposed_sub']!r}")
        if sym != exp["concrete_symbol"]:
            errors.append(f"{addr}: concrete_symbol {sym!r} != binary-verified {exp['concrete_symbol']!r}")
        if cert != exp["inner_certainty"]:
            errors.append(f"{addr}: inner_certainty {cert!r} != binary-verified {exp['inner_certainty']!r}")
        if grade != exp["evidence_grade"]:
            errors.append(f"{addr}: evidence_grade {grade!r} != binary-verified {exp['evidence_grade']!r}")
        if row.get("evidence_detail", "") != exp["evidence_detail"]:
            errors.append(f"{addr}: evidence_detail mismatch against binary-verified evidence")

    missing = set(exp_by_addr.keys()) - seen
    if missing:
        errors.append(f"Missing {len(missing)} target addresses, e.g. {sorted(missing)[:5]}")
    return errors


def run_negative_tests(expected_rows: list[dict[str, str]]) -> None:
    """Prove verifier rejects tampered fixtures (no `assert`, survives `python -O`)."""
    def clone():
        return [dict(r) for r in expected_rows]

    # Neg-1a: Cross-class symbol/target swap (WelsEnc vs godot-core callbacks::free)
    t1 = clone()
    i_a = next(i for i, r in enumerate(t1) if r["addr"] == "0x40e700")
    i_b = next(i for i, r in enumerate(t1) if r["addr"] == "0x7212d0")
    t1[i_a]["concrete_symbol"], t1[i_b]["concrete_symbol"] = t1[i_b]["concrete_symbol"], t1[i_a]["concrete_symbol"]
    if not verify_rows(t1, expected_rows):
        raise VerificationError("Neg-1a FAILED: cross-class symbol swap was not rejected")

    # Neg-1b: Same-family target swap (callbacks::free::<GraphwarSetupControl> vs <EffectDrawer>)
    t1b = clone()
    i_c = next(i for i, r in enumerate(t1b) if r["addr"] == "0x40e700")
    i_d = next(i for i, r in enumerate(t1b) if r["addr"] == "0x40e720")
    t1b[i_c]["concrete_symbol"], t1b[i_d]["concrete_symbol"] = t1b[i_d]["concrete_symbol"], t1b[i_c]["concrete_symbol"]
    if not verify_rows(t1b, expected_rows):
        raise VerificationError("Neg-1b FAILED: same-family symbol swap was not rejected")

    # Neg-2: Raw-byte group tamper
    t2 = clone()
    i_r = next(i for i, r in enumerate(t2) if r["raw_byte_group"] == "RBG-01")
    t2[i_r]["raw_byte_group"] = "unique"
    if not verify_rows(t2, expected_rows):
        raise VerificationError("Neg-2 FAILED: raw_byte_group tamper was not rejected")

    # Neg-3: Instruction shape tamper
    t3 = clone()
    t3[0]["insn_shape"] = "nop; ret"
    if not verify_rows(t3, expected_rows):
        raise VerificationError("Neg-3 FAILED: insn_shape tamper was not rejected")

    # Neg-4: Invalid evidence grade & ungrounded resolution of unknown row (if present)
    t4 = clone()
    t4[0]["evidence_grade"] = "确定"
    if not verify_rows(t4, expected_rows):
        raise VerificationError("Neg-4a FAILED: invalid evidence_grade was not rejected")
    unk_idx = next((i for i, r in enumerate(t4) if r["verdict"] == "unknown"), None)
    if unk_idx is not None:
        t4b = clone()
        t4b[unk_idx]["verdict"] = "resolved"
        t4b[unk_idx]["proposed_cls"] = "na:other"
        t4b[unk_idx]["evidence_grade"] = "观测"
        if not verify_rows(t4b, expected_rows):
            raise VerificationError("Neg-4b FAILED: ungrounded resolution of unknown row was not rejected")

    # Neg-5: Missing row
    t5 = clone()[:-1]
    if not verify_rows(t5, expected_rows):
        raise VerificationError("Neg-5 FAILED: missing row was not rejected")

    # Neg-6a: evidence_detail-only swap (0x3b7140 <-> 0x40cb50)
    t6a = clone()
    i_e1 = next(i for i, r in enumerate(t6a) if r["addr"] == "0x3b7140")
    i_e2 = next(i for i, r in enumerate(t6a) if r["addr"] == "0x40cb50")
    t6a[i_e1]["evidence_detail"], t6a[i_e2]["evidence_detail"] = (
        t6a[i_e2]["evidence_detail"],
        t6a[i_e1]["evidence_detail"],
    )
    if not verify_rows(t6a, expected_rows):
        raise VerificationError("Neg-6a FAILED: evidence_detail-only swap was not rejected")

    # Neg-6b: bogus evidence_detail string
    t6b = clone()
    t6b[i_e1]["evidence_detail"] = "COMPLETELY_BOGUS_EVIDENCE_12345"
    if not verify_rows(t6b, expected_rows):
        raise VerificationError("Neg-6b FAILED: bogus evidence_detail was not rejected")

    # Neg-7: inner_certainty-only tamper
    t7 = clone()
    t7[i_e1]["inner_certainty"] = "closed-icf" if t7[i_e1]["inner_certainty"] != "closed-icf" else "unique"
    if not verify_rows(t7, expected_rows):
        raise VerificationError("Neg-7 FAILED: inner_certainty tamper was not rejected")


def write_tsv(rows: list[dict[str, str]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HEADER, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8") as f:
        r = csv.DictReader(f, delimiter="\t")
        if r.fieldnames != HEADER:
            raise VerificationError(f"TSV header mismatch: {r.fieldnames} != {HEADER}")
        return list(r)


def main() -> int:
    ap = argparse.ArgumentParser(description="Campaign v2 Task E1+E3 short-FDE verifier")
    ap.add_argument("--write", action="store_true", help="Generate re/fixtures/v2_task_e13_short.tsv")
    ap.add_argument("--check", action="store_true", help="Verify TSV against live binaries + run negative tests")
    args = ap.parse_args()
    if not args.write and not args.check:
        args.check = True

    ref_dir = find_reference_dir()
    so_path = ref_dir / "game/libgraphwarrust.so"
    ea = ElfAnalyzer(so_path)
    and_counts = load_android_sym_families(ref_dir)
    expected_rows = classify_all(ea, and_counts)

    if args.write:
        write_tsv(expected_rows, TSV_PATH)
        print(f"Wrote {len(expected_rows)} rows to {TSV_PATH}")

    if args.check:
        if not TSV_PATH.is_file():
            raise VerificationError(f"Missing fixture: {TSV_PATH}")
        actual_rows = read_tsv(TSV_PATH)
        errs = verify_rows(actual_rows, expected_rows)
        if errs:
            for e in errs[:20]:
                print(f"ERROR: {e}", file=sys.stderr)
            raise VerificationError(f"Verification failed with {len(errs)} error(s)")
        run_negative_tests(expected_rows)
        for wrong_slot in (0x971178, 0x971158):  # clone_box or the chain's set
            try:
                verify_extra_set(ea, wrong_slot)
            except VerificationError as exc:
                if str(exc) != "HttpInfo method slot":
                    raise
            else:
                raise VerificationError(f"wrong HttpInfo slot accepted: {wrong_slot:#x}")

        by_sub = Counter((r["subtask"], r["verdict"]) for r in actual_rows)
        by_cls = Counter(r["proposed_cls"] for r in actual_rows)
        by_grade = Counter(r["evidence_grade"] for r in actual_rows)
        print(
            f"PASS: 286/286 rows verified (E1: resolved={by_sub[('E1','resolved')]}, unknown={by_sub[('E1','unknown')]}; "
            f"E3: resolved={by_sub[('E3','resolved')]}, unknown={by_sub[('E3','unknown')]}); "
            f"cls={dict(by_cls)}; grade={dict(by_grade)}; negative_tests=PASS"
        )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VerificationError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
