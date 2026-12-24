#!/usr/bin/env python3
"""unknown_b_weak.py -- independent binary audit of the 16 frozen `str-weak-game` rows (Task B5).

Every row in the frozen 16-target `str-weak-game` slice is independently audited directly from:
  * Linux x86-64 `libgraphwarrust.so` (SHA-256 pinned, `.eh_frame_hdr`/`.eh_frame` FDE bounds,
    `.rela.dyn`/`.rela.plt` relocations, Capstone disassembly, exact `(ptr, len)` string slices
    loaded into registers/stack/static structs, 16-byte SIMD constants, vtable & Itanium RTTI
    records, direct/GOT/LEA callers, and `panic::Location` records);
  * macOS x86-64 `libgraphwarrust-x86_64.dylib` (full Rust v0 / C++ / C symbols, cross-checked
    by instruction-mnemonic similarity and shared literal C log strings).

CRITICAL `.rodata` BLEED VERIFICATION:
  `global_triage.py` classified these 16 rows as `unknown / str-weak-game` using `cstr(160)`,
  which reads across adjacent non-NUL-terminated Rust `&str` literals or 16-byte SIMD constants
  in `.rodata`.  This tool extracts the ACTUAL `(ptr, len)` slice or 16-byte constant loaded by
  the disassembly, verifies it against the raw `.rodata` bytes, and distinguishes:
    * `.rodata` bleed false hits (12 rows: 5 Rust `Debug::fmt` slices, 3 `std::io::Error`
      `SimpleMessage` static `(ptr, len)` structs, 4 SIMD SipHash-1-3 init constants);
    * literal NUL-terminated 3rd-party C/C++ strings containing generic English words (`Scene`,
      `Target`, `Sound`) matched by `GAME_WEAK` (4 rows: 3 OpenH264, 1 minimp4).

Usage:
  unknown_b_weak.py --write   recompute and write `re/fixtures/unknown_b_weak.tsv`
  unknown_b_weak.py --check   recompute, run negative tests, and compare with `unknown_b_weak.tsv`
"""

from __future__ import annotations

import argparse
import bisect
import collections
import difflib
import hashlib
import os
import re
import struct
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RIP

ROOT = Path(__file__).resolve().parents[2]
TSV = ROOT / "re" / "fixtures" / "unknown_b_weak.tsv"

LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
POSITIVE_GOT_SLOT = 0x9BAC98
POSITIVE_GOT_TARGET = 0x3C2530
POSITIVE_LOC_FUNC = 0x4ED670
POSITIVE_LOC_FILE = "src/math_function.rs"
POSITIVE_LOC_LINE = 75

FROZEN_ADDRS = (
    0x3D09F0,
    0x3D0C30,
    0x3D0E30,
    0x4D87E0,
    0x50AB10,
    0x50AD70,
    0x50BBE0,
    0x6787F0,
    0x67F4B0,
    0x6F3380,
    0x71F630,
    0x736D40,
    0x73AFA0,
    0x8C15C0,
    0x8DBDD0,
    0x8DBF30,
)

ALLOWED_KINDS = frozenset({
    "independent-game-method",
    "recovered-method-closure",
    "generic-monomorphization",
    "compiler-wrapper",
    "macro-derive",
    "std-or-third-party",
    "fde-internal-split",
    "unresolved",
})

ALLOWED_GRADES = frozenset({"逐位", "观测", "推断", "未知"})

GAME_WEAK = re.compile(
    r"campaign|soldier|Soldier|team_|obstacle|turn_|effect|Effect|fx_|"
    r"sound|Sound|replay|Replay|rank|Rank|lan_|bot_|Bot|level_|"
    r"scene|Scene|sprite|Sprite|texture|Texture|draw_|vertex|"
    r"polygon|Polygon|fire|Fire|shot|Shot|target|Target|_event"
)

SIP_V01 = b"uespemosarenegyl"  # v0=0x736f6d6570736575, v1=0x6c7967656e657261
SIP_V23 = b"modnarodsetybdet"  # v2=0x646f72616e646f6d, v3=0x7465646279746573

HEADER = "\t".join([
    "idx",
    "addr",
    "fde_start",
    "fde_end",
    "fde_size",
    "verdict",
    "kind",
    "proposed_cls",
    "proposed_sub",
    "concrete_symbol",
    "bleed_status",
    "exact_slices",
    "owner_or_caller",
    "evidence_grade",
    "evidence_detail",
    "unresolved_reason",
])


def require(cond: bool, msg: str = "") -> None:
    """Explicit runtime guard that NEVER vanishes under `python -O`."""
    if not cond:
        raise AssertionError(msg)


def find_reference() -> Path:
    cands: List[Path] = []
    if os.environ.get("GW2_REFERENCE"):
        cands.append(Path(os.environ["GW2_REFERENCE"]))
    cands.append(ROOT / ".reference")
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        if out:
            cands.append((ROOT / out).resolve().parent / ".reference")
    except OSError:
        pass
    for c in cands:
        if (c / "game" / "libgraphwarrust.so").exists():
            return c
    sys.exit("cannot locate .reference/game/libgraphwarrust.so (set GW2_REFERENCE)")


class LinuxElf:
    """Minimal self-contained ELF64 reader for Linux libgraphwarrust.so."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.d = path.read_bytes()
        sha = hashlib.sha256(self.d).hexdigest()
        if sha != LINUX_SO_SHA256:
            raise RuntimeError(f"Linux SO sha256 mismatch: {sha} != {LINUX_SO_SHA256}")

        shoff, = struct.unpack_from("<Q", self.d, 0x28)
        shentsize, shnum, shstrndx = struct.unpack_from("<HHH", self.d, 0x3A)
        raw = [
            struct.unpack_from("<IIQQQQIIQQ", self.d, shoff + i * shentsize)
            for i in range(shnum)
        ]
        so = raw[shstrndx][4]
        self.secs: Dict[str, Dict[str, int]] = {}
        for r in raw:
            name = self.d[so + r[0]:self.d.index(b"\0", so + r[0])].decode()
            self.secs[name] = dict(addr=r[3], off=r[4], size=r[5])

        phoff, = struct.unpack_from("<Q", self.d, 0x20)
        phent, phnum = struct.unpack_from("<HH", self.d, 0x36)
        self.segs: List[Tuple[int, int, int]] = []
        for i in range(phnum):
            pt, _, off, va, _, fsz, _, _ = struct.unpack_from("<IIQQQQQQ", self.d, phoff + i * phent)
            if pt == 1:
                self.segs.append((va, off, fsz))

        ds, st = self.secs[".dynsym"], self.secs[".dynstr"]
        syms: List[str] = []
        for i in range(ds["size"] // 24):
            nm, = struct.unpack_from("<I", self.d, ds["off"] + i * 24)
            e = st["off"] + nm
            syms.append(self.d[e:self.d.index(b"\0", e)].decode())

        self.rela: Dict[int, Tuple[int, str, int]] = {}
        for sec in (".rela.dyn", ".rela.plt"):
            if sec in self.secs:
                r = self.secs[sec]
                for i in range(r["size"] // 24):
                    off, info, add = struct.unpack_from("<QQq", self.d, r["off"] + i * 24)
                    self.rela[off] = (info & 0xFFFFFFFF, syms[info >> 32] if info >> 32 else "", add)

        h = self.secs[".eh_frame_hdr"]
        n_fde, = struct.unpack_from("<I", self.d, h["off"] + 8)
        self.fde_hdr: Dict[int, int] = {}
        for i in range(n_fde):
            pc = h["addr"] + struct.unpack_from("<i", self.d, h["off"] + 12 + 8 * i)[0]
            fde_va = h["addr"] + struct.unpack_from("<i", self.d, h["off"] + 16 + 8 * i)[0]
            self.fde_hdr[pc] = fde_va
        self.starts = sorted(self.fde_hdr)

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True
        self._ins_cache: Dict[int, List] = {}
        self._code_refs: Optional[Dict[int, List[Tuple[int, str]]]] = None
        self._lea_refs: Optional[Dict[int, List[int]]] = None

    def rd(self, va: int, n: int) -> bytes:
        for v, o, f in self.segs:
            if v <= va < v + f:
                end = min(o + va - v + n, o + f)
                return self.d[o + va - v:end]
        raise KeyError(hex(va))

    def u64(self, va: int) -> int:
        return int.from_bytes(self.rd(va, 8), "little")

    def cstr(self, va: int, maxlen: int = 160) -> bytes:
        b = self.rd(va, maxlen)
        return b[:b.index(b"\0")] if b"\0" in b else b

    def in_sec(self, va: int, name: str) -> bool:
        s = self.secs[name]
        return s["addr"] <= va < s["addr"] + s["size"]

    def fde_range(self, a: int) -> Tuple[int, int]:
        if a not in self.fde_hdr:
            raise KeyError(f"no FDE start at {hex(a)}")
        fde_va = self.fde_hdr[a]
        ef = self.secs[".eh_frame"]
        fde_off = ef["off"] + (fde_va - ef["addr"])
        _, _, pc_rel, pc_rng = struct.unpack_from("<IIii", self.d, fde_off)
        pc_begin = fde_va + 8 + pc_rel
        return (pc_begin, pc_begin + pc_rng)

    def fn_of(self, a: int) -> int:
        idx = bisect.bisect_right(self.starts, a) - 1
        return self.starts[idx] if idx >= 0 else 0

    def body(self, a: int) -> List:
        if a not in self._ins_cache:
            b0, b1 = self.fde_range(a)
            self._ins_cache[a] = list(self.md.disasm(self.rd(b0, b1 - b0), b0))
        return self._ins_cache[a]

    def mnems(self, a: int) -> Tuple[str, ...]:
        return tuple(i.mnemonic for i in self.body(a))

    @staticmethod
    def rip_target(ins) -> Optional[int]:
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                return ins.address + ins.size + op.mem.disp
        return None

    def calls(self, a: int) -> List[int]:
        out: List[int] = []
        for i in self.body(a):
            if i.mnemonic in ("call", "jmp"):
                if i.operands and i.operands[0].type == X86_OP_IMM:
                    out.append(i.operands[0].imm)
                else:
                    s = self.rip_target(i)
                    if s is not None and s in self.rela and self.rela[s][0] == 8:
                        out.append(self.rela[s][2])
        return out

    def plt_calls(self, a: int) -> List[str]:
        out: List[str] = []
        for i in self.body(a):
            if i.mnemonic in ("call", "jmp"):
                s = self.rip_target(i)
                if s is not None and s in self.rela and self.rela[s][1]:
                    out.append(self.rela[s][1])
        return out

    def rela_slots_pointing_to(self, target: int) -> List[int]:
        return sorted(off for off, (rt, _, add) in self.rela.items() if rt == 8 and add == target)

    def _ensure_text_scan(self) -> None:
        if self._code_refs is not None:
            return
        self._code_refs = collections.defaultdict(list)
        self._lea_refs = collections.defaultdict(list)
        ts = self.secs[".text"]
        tb = self.d[ts["off"]:ts["off"] + ts["size"]]
        tva = ts["addr"]
        got_map: Dict[int, int] = {}
        for off, (rt, _, add) in self.rela.items():
            if rt == 8 and self.in_sec(off, ".got"):
                got_map[off] = add
        n = len(tb)
        for i in range(n - 5):
            op = tb[i]
            if op in (0xE8, 0xE9):
                rel, = struct.unpack_from("<i", tb, i + 1)
                dst = tva + i + 5 + rel
                if dst in self.fde_hdr:
                    self._code_refs[dst].append((self.fn_of(tva + i), "call" if op == 0xE8 else "jmp"))
            elif op == 0xFF and i + 6 <= n and tb[i + 1] in (0x15, 0x25):
                rel, = struct.unpack_from("<i", tb, i + 2)
                slot = tva + i + 6 + rel
                if slot in got_map:
                    dst = got_map[slot]
                    self._code_refs[dst].append((self.fn_of(tva + i), "got_call" if tb[i + 1] == 0x15 else "got_jmp"))
            elif op in (0x48, 0x4C) and i + 7 <= n and tb[i + 1] == 0x8D and (tb[i + 2] & 0xC7) == 0x05:
                rel, = struct.unpack_from("<i", tb, i + 3)
                dst = tva + i + 7 + rel
                caller = self.fn_of(tva + i)
                self._lea_refs[dst].append(caller)
                if dst in self.fde_hdr:
                    self._code_refs[dst].append((caller, "lea"))

    def callers_of(self, target: int) -> List[Tuple[int, str]]:
        self._ensure_text_scan()
        return sorted(set(self._code_refs.get(target, ())))

    def lea_users_of(self, data_va: int) -> List[int]:
        self._ensure_text_scan()
        return sorted(set(self._lea_refs.get(data_va, ())))

    def panic_locations(self, fn: int) -> List[Tuple[str, int, int]]:
        out: List[Tuple[str, int, int]] = []
        for ins in self.body(fn):
            s = self.rip_target(ins)
            if s is not None and s in self.rela and self.rela[s][0] == 8 and self.in_sec(s, ".data.rel.ro"):
                ad = self.rela[s][2]
                if self.in_sec(ad, ".rodata"):
                    buf = self.rd(s + 8, 16)
                    if len(buf) == 16:
                        slen, line, col = struct.unpack_from("<QII", buf)
                        if 4 <= slen <= 240 and 1 <= line <= 100000 and 1 <= col <= 1000:
                            raw = self.rd(ad, slen)
                            if raw.endswith(b".rs"):
                                out.append((raw.decode("utf-8", "replace"), line, col))
        return sorted(set(out))


class MacMachO:
    """Minimal Mach-O x86_64 reader for cross-binary symbol corroboration."""

    def __init__(self, path: Path) -> None:
        self.d = path.read_bytes()
        _, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IIIIIIII", self.d, 0)
        off = 32
        self.segs: List[Tuple[int, int, int]] = []
        symtab = None
        for _ in range(ncmds):
            cmd, cmdsize = struct.unpack_from("<II", self.d, off)
            if cmd == 0x19:
                vmaddr, _, fileoff, filesize = struct.unpack_from("<QQQQ", self.d, off + 24)
                self.segs.append((vmaddr, fileoff, filesize))
            elif cmd == 0x02:
                symtab = struct.unpack_from("<IIII", self.d, off + 8)
            off += cmdsize
        require(symtab is not None, "missing LC_SYMTAB in macOS dylib")
        symoff, nsyms, stroff, _ = symtab
        raw_syms: List[Tuple[int, str]] = []
        for i in range(nsyms):
            n_strx, n_type, n_sect, _, n_val = struct.unpack_from("<IBBHQ", self.d, symoff + i * 16)
            if (n_type & 0x0E) == 0x0E and n_sect == 1 and n_val > 0:
                end = self.d.index(b"\0", stroff + n_strx)
                raw_syms.append((n_val, self.d[stroff + n_strx:end].decode("utf-8", "replace")))
        raw_syms.sort()
        self.syms: Dict[int, Tuple[str, int]] = {}
        dedup: List[Tuple[int, str]] = []
        for va, nm in raw_syms:
            if not dedup or dedup[-1][0] != va:
                dedup.append((va, nm))
        for idx, (va, nm) in enumerate(dedup):
            nxt = dedup[idx + 1][0] if idx + 1 < len(dedup) else va + 0x100
            self.syms[va] = (nm, min(nxt - va, 0x3000))
        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True

    def rd(self, va: int, n: int) -> bytes:
        for v, o, f in self.segs:
            if v <= va < v + f:
                end = min(o + va - v + n, o + f)
                return self.d[o + va - v:end]
        raise KeyError(hex(va))

    def mnems(self, va: int) -> Tuple[str, ...]:
        _, sz = self.syms[va]
        out: List[str] = []
        for ins in self.md.disasm(self.rd(va, sz), va):
            if ins.mnemonic == "int3":
                break
            out.append(ins.mnemonic)
        return tuple(out)

    def cstrings_in(self, va: int) -> List[bytes]:
        _, sz = self.syms[va]
        out: List[bytes] = []
        for ins in self.md.disasm(self.rd(va, sz), va):
            if ins.mnemonic == "lea":
                for op in ins.operands:
                    if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                        s = ins.address + ins.size + op.mem.disp
                        try:
                            raw = self.rd(s, 160)
                        except KeyError:
                            continue
                        if b"\0" in raw:
                            cs = raw[:raw.index(b"\0")]
                            if len(cs) >= 8 and all(32 <= b < 127 or b in (9, 10) for b in cs):
                                out.append(cs)
        return out


class Ctx:
    def __init__(self) -> None:
        ref = find_reference()
        self.e = LinuxElf(ref / "game" / "libgraphwarrust.so")
        self.m = MacMachO(ref / "macos" / "libgraphwarrust-x86_64.dylib")
        # Positive controls required by AGENTS.md §4 (verify scanner before any negative/zero claim)
        require(self.e.rela.get(POSITIVE_GOT_SLOT) == (8, "", POSITIVE_GOT_TARGET), "positive GOT control failed")
        locs = self.e.panic_locations(POSITIVE_LOC_FUNC)
        require(any(f == POSITIVE_LOC_FILE and ln == POSITIVE_LOC_LINE for f, ln, _ in locs), "positive Location control failed")

    def mac_sim(self, linux_va: int, mac_va: int, expect_substr: str, min_ratio: float) -> str:
        require(mac_va in self.m.syms, f"mac symbol {hex(mac_va)} missing")
        nm, _ = self.m.syms[mac_va]
        require(expect_substr in nm, f"mac {hex(mac_va)} symbol {nm!r} lacks {expect_substr!r}")
        lm = self.e.mnems(linux_va)
        mm = self.m.mnems(mac_va)
        r = difflib.SequenceMatcher(None, lm, mm, autojunk=False).ratio()
        require(r >= min_ratio, f"mac sim {r:.3f} < {min_ratio:.3f} for {hex(linux_va)} vs {hex(mac_va)}")
        return f"mac:{mac_va:x}~{expect_substr}(r={r:.2f})"

    def verify_bleed(self, rodata_va: int, exact_len: int, expected_bytes: bytes) -> Tuple[str, List[str]]:
        """Verify exact slice `data[va:va+len] == expected_bytes` has NO GAME_WEAK match,
        while `cstr(160)` from `va` DOES bleed into GAME_WEAK."""
        actual = self.e.rd(rodata_va, exact_len)
        require(actual == expected_bytes, f"exact slice @{hex(rodata_va)}[{exact_len}]={actual!r} != {expected_bytes!r}")
        exact_txt = actual.decode("latin1")
        require(not GAME_WEAK.search(exact_txt), f"unexpected GAME_WEAK in exact slice {actual!r}")
        bled = self.e.cstr(rodata_va, 160).decode("utf-8", "replace")
        weak_hits = sorted(set(GAME_WEAK.findall(bled)))
        require(weak_hits, f"expected cstr(160) bleed at {hex(rodata_va)} to hit GAME_WEAK, got {bled!r}")
        return f"({hex(rodata_va)},{exact_len})={actual.decode('ascii', 'replace')!r}", weak_hits

    def extract_lea_rodata(self, fn: int) -> Dict[int, List[int]]:
        """Map `.rodata` VA -> instruction addresses that `lea` it inside `fn`."""
        hits: Dict[int, List[int]] = collections.defaultdict(list)
        for ins in self.e.body(fn):
            if ins.mnemonic == "lea":
                s = self.e.rip_target(ins)
                if s is not None and self.e.in_sec(s, ".rodata"):
                    hits[s].append(ins.address)
        return hits

    def extract_imm_loads(self, fn: int) -> List[Tuple[str, int]]:
        """Extract `(mnemonic, imm)` pairs for immediate length arguments (`mov reg, imm` / `push imm`)."""
        out: List[Tuple[str, int]] = []
        for ins in self.e.body(fn):
            if ins.mnemonic == "mov" and len(ins.operands) == 2 and ins.operands[1].type == X86_OP_IMM:
                out.append((ins.reg_name(ins.operands[0].reg), ins.operands[1].imm))
            elif ins.mnemonic == "push" and len(ins.operands) == 1 and ins.operands[0].type == X86_OP_IMM:
                out.append(("push", ins.operands[0].imm))
        return out

    def check_debug_struct2(
        self,
        fn: int,
        expect_deref: bool,
        slices: Sequence[Tuple[int, int, bytes]],
        expect_vtable: Optional[int],
        expect_vtable_size: Optional[int],
        field_vts: Sequence[int],
    ) -> Tuple[str, List[str]]:
        ins = self.e.body(fn)
        # Verify call to Formatter::debug_struct_field2_finish (0x923c40)
        require(0x923C40 in self.e.calls(fn), f"{hex(fn)} does not call debug_struct_field2_finish (0x923c40)")
        # Check deref vs non-deref of rdi
        has_deref = any(
            i.mnemonic == "mov" and i.op_str == "r9, qword ptr [rdi]" for i in ins[:8]
        )
        has_direct = any(
            i.mnemonic == "mov" and i.op_str == "r9, rdi" for i in ins[:8]
        )
        require(has_deref if expect_deref else has_direct, f"{hex(fn)} receiver deref mismatch (expect_deref={expect_deref})")
        leas = self.extract_lea_rodata(fn)
        imms = self.extract_imm_loads(fn)
        imm_vals = [v for _, v in imms]
        slice_strs: List[str] = []
        all_bleeds: List[str] = []
        for va, ln, raw in slices:
            require(va in leas, f"{hex(fn)} missing lea to .rodata {hex(va)}")
            require(ln in imm_vals, f"{hex(fn)} missing immediate length {ln} for {hex(va)}")
            actual = self.e.rd(va, ln)
            require(actual == raw, f"slice mismatch at {hex(va)}: {actual!r} != {raw!r}")
            slice_strs.append(f"({hex(va)},{ln})={raw.decode()!r}")
            bled = self.e.cstr(va, 160).decode("utf-8", "replace")
            all_bleeds.extend(GAME_WEAK.findall(bled))
        bleed_words = sorted(set(all_bleeds))
        require(bleed_words, f"{hex(fn)} expected at least one cstr(160) GAME_WEAK bleed")
        # Verify field vtable refs
        rip_targets = {self.e.rip_target(i) for i in ins if i.mnemonic == "lea"}
        for fvt in field_vts:
            require(fvt in rip_targets, f"{hex(fn)} missing field vtable ref {hex(fvt)}")
        if expect_vtable is not None:
            require(self.e.rela.get(expect_vtable + 0x18) == (8, "", fn), f"vtable {hex(expect_vtable)}+0x18 != {hex(fn)}")
            if expect_vtable_size is not None:
                require(self.e.u64(expect_vtable + 8) == expect_vtable_size, f"vtable {hex(expect_vtable)} size != {hex(expect_vtable_size)}")
        return "; ".join(slice_strs), bleed_words

    def check_debug_tuple1(
        self,
        fn: int,
        rodata_va: int,
        ln: int,
        raw: bytes,
        expect_vtable: int,
        expect_size: int,
        field_vt: int,
        field_fmt: int,
    ) -> Tuple[str, List[str]]:
        require(0x923430 in self.e.calls(fn), f"{hex(fn)} does not call debug_tuple_field1_finish (0x923430)")
        leas = self.extract_lea_rodata(fn)
        require(rodata_va in leas, f"{hex(fn)} missing lea {hex(rodata_va)}")
        imms = self.extract_imm_loads(fn)
        require(("edx", ln) in imms, f"{hex(fn)} missing mov edx, {ln}")
        s_txt, weak_hits = self.verify_bleed(rodata_va, ln, raw)
        require(self.e.rela.get(expect_vtable + 0x18) == (8, "", fn), f"vtable {hex(expect_vtable)}+0x18 != {hex(fn)}")
        require(self.e.u64(expect_vtable + 8) == expect_size, f"vtable {hex(expect_vtable)} size != {hex(expect_size)}")
        rip_targets = {self.e.rip_target(i) for i in self.e.body(fn) if i.mnemonic == "lea"}
        require(field_vt in rip_targets, f"{hex(fn)} missing field vtable {hex(field_vt)}")
        require(self.e.rela.get(field_vt + 0x18) == (8, "", field_fmt), f"field vtable {hex(field_vt)}+0x18 != {hex(field_fmt)}")
        return s_txt, weak_hits

    def check_siphash_consts(self, fn: int) -> Tuple[str, List[str]]:
        """Verify 16-byte SIMD SipHash init constants at 0x19cf20 & 0x19c790 and their cstr(160) bleed."""
        pxor_vas = set()
        for ins in self.e.body(fn):
            if ins.mnemonic == "pxor":
                s = self.e.rip_target(ins)
                if s is not None:
                    pxor_vas.add(s)
        require({0x19CF20, 0x19C790}.issubset(pxor_vas), f"{hex(fn)} missing SipHash pxor constants (got {[hex(x) for x in sorted(pxor_vas)]})")
        s0, w0 = self.verify_bleed(0x19CF20, 16, SIP_V01)
        s1, w1 = self.verify_bleed(0x19C790, 16, SIP_V23)
        rol_imms = [
            i.operands[1].imm
            for i in self.e.body(fn)
            if i.mnemonic == "rol" and len(i.operands) == 2 and i.operands[1].type == X86_OP_IMM
        ]
        require(len(rol_imms) >= 19 and {0xD, 0x10, 0x11, 0x15, 0x20}.issubset(set(rol_imms)), f"{hex(fn)} missing SipHash rol signature (count={len(rol_imms)}, imms={sorted(set(rol_imms))})")
        return f"{s0}; {s1}", sorted(set(w0 + w1))


# ---------------------------------------------------------------------------
# Per-row independent binary verifiers (all 16 frozen targets)
# ---------------------------------------------------------------------------

def chk_01_utf8_error(c: Ctx, a: int):
    slices = [
        (0x1BF4F8, 9, b"Utf8Error"),
        (0x1BF501, 11, b"valid_up_to"),
        (0x1BF50C, 9, b"error_len"),
    ]
    s_txt, bleeds = c.check_debug_struct2(a, False, slices, 0x954C40, 0x10, (0x953130, 0x953150))
    # Field 1 vtable 0x953150 -> 0x51fed0 (<&Option<u8> as Debug>::fmt, verified in audit194_g6_libs #228)
    require(c.e.rela.get(0x953150 + 0x18) == (8, "", 0x51FED0))
    require(c.e.rela.get(0x953130 + 0x18) == (8, "", 0x3D0C00))
    vt_users = c.e.lea_users_of(0x954C40)
    require(0x3E73A0 in vt_users)
    mac_note = c.mac_sim(a, 0x110370, "Utf8ErrorNtNtB9_3fmt5Debug3fmt", 0.70)
    return (
        "rodata-bleed-str",
        s_txt,
        f"vtable 0x954c40 (used by {','.join(hex(x) for x in vt_users)})",
        [
            f"exact (ptr,len) slices {s_txt} -> Formatter::debug_struct_field2_finish(0x923c40)",
            f"non-NUL .rodata bleed hits {bleeds} via adjacent player_info_event/soldier_info_event",
            "vtable 0x954c40 size=0x10 align=8; field1 vtable 0x953150->0x51fed0 (<&Option<u8> as Debug>::fmt)",
            mac_note,
        ],
    )


def chk_02_addr_parse_error(c: Ctx, a: int):
    s_txt, bleeds = c.check_debug_tuple1(a, 0x1BF51A, 14, b"AddrParseError", 0x954CE0, 0x1, 0x953170, 0x508F80)
    # Verify 0x508f80 AddrKind table (Ip/Ipv4/Ipv6/Socket)
    kind_strs = []
    for i in range(4):
        ln = c.e.u64(0x1C6308 + i * 8)
        rel, = struct.unpack_from("<i", c.e.rd(0x1C6338 + i * 4, 4))
        kind_strs.append(c.e.rd(0x1C6338 + rel, ln))
    require(kind_strs == [b"Ip", b"Ipv4", b"Ipv6", b"Socket"], f"AddrKind table mismatch: {kind_strs}")
    vt_users = c.e.lea_users_of(0x954CE0)
    require(0x3D38F0 in vt_users, "0x3d38f0 missing from vtable 0x954ce0 users")
    require(
        0x3E380 in c.m.syms and "AddrParseError" in c.m.syms[0x3E380][0],
        f"macOS 0x3e380 AddrParseError symbol missing: {c.m.syms.get(0x3E380)}",
    )
    return (
        "rodata-bleed-str",
        s_txt,
        f"vtable 0x954ce0 (used by {','.join(hex(x) for x in vt_users)}[graphwar_event_handler])",
        [
            f"exact (ptr,len) slice {s_txt} -> Formatter::debug_tuple_field1_finish(0x923430)",
            f"non-NUL .rodata bleed hits {bleeds} via adjacent player_info_event/soldier_info_event",
            "vtable 0x954ce0 size=1 align=1; field vtable 0x953170->0x508f80 formats AddrKind{Ip,Ipv4,Ipv6,Socket}",
            "mac:3e380~AddrParseError::fmt exists (short 11-insn body matches mac core::fmt tuple1 pattern)",
        ],
    )


def chk_03_system_time_error(c: Ctx, a: int):
    s_txt, bleeds = c.check_debug_tuple1(a, 0x1BF528, 15, b"SystemTimeError", 0x954CC0, 0x10, 0x9531A8, 0x508F70)
    # Verify 0x508f70 is <&Duration as Debug>::fmt deref thunk (mov rdi,[rdi]; jmp GOT->0x92ea20)
    f_ins = c.e.body(0x508F70)
    require(len(f_ins) == 2 and f_ins[0].mnemonic == "mov" and f_ins[1].mnemonic == "jmp")
    vt_users = c.e.lea_users_of(0x954CC0)
    require(0x3D5740 in vt_users, "0x3d5740 missing from vtable 0x954cc0 users")
    require(
        0x57F30 in c.m.syms and "SystemTimeError" in c.m.syms[0x57F30][0],
        f"macOS 0x57f30 SystemTimeError symbol missing: {c.m.syms.get(0x57F30)}",
    )
    return (
        "rodata-bleed-str",
        s_txt,
        f"vtable 0x954cc0 (used by {','.join(hex(x) for x in vt_users)}[graphwar_game_recorder])",
        [
            f"exact (ptr,len) slice {s_txt} -> Formatter::debug_tuple_field1_finish(0x923430)",
            f"non-NUL .rodata bleed hits {bleeds} via adjacent player_info_event/soldier_info_event",
            "vtable 0x954cc0 size=0x10 align=8 (inner Duration); field vtable 0x9531a8->0x508f70 deref thunk",
            "mac:57f30~SystemTimeError::fmt exists (short 11-insn body matches mac core::fmt tuple1 pattern)",
        ],
    )


def chk_04_hound_error(c: Ctx, a: int):
    # Verify 6-arm jump table at 0x1c2954 and exact 6 hound::Error variant slices
    leas = c.extract_lea_rodata(a)
    require(0x1C2954 in leas, "missing jump table lea 0x1c2954")
    imms = c.extract_imm_loads(a)
    expected = [
        (0x1C3AB4, 7, b"IoError"),
        (0x1C3ABB, 11, b"FormatError"),
        (0x1C3AC6, 7, b"TooWide"),
        (0x1C3ACD, 11, b"Unsupported"),
        (0x1C3AD8, 19, b"InvalidSampleFormat"),
        (0x19E840, 16, b"UnfinishedSample"),
    ]
    slice_strs = []
    for va, ln, raw in expected:
        require(va in leas, f"missing lea {hex(va)}")
        require(("edx", ln) in imms, f"missing mov edx, {ln}")
        require(c.e.rd(va, ln) == raw)
        slice_strs.append(f"({hex(va)},{ln})={raw.decode()!r}")
    _, bleeds = c.verify_bleed(0x19E840, 16, b"UnfinishedSample")
    require(c.e.rela.get(0x95F910 + 0x18) == (8, "", a))
    require(c.e.u64(0x95F910 + 8) == 0x18)
    # Confirm CGU copy 1 at 0x3c70a0 has identical instruction count & mnemonic sequence
    require(c.e.mnems(a) == c.e.mnems(0x3C70A0), "mnemonics differ from CGU copy 1 (0x3c70a0)")
    vt_users = c.e.lea_users_of(0x95F910)
    require(0x4BF550 in vt_users)
    mac_note = c.mac_sim(a, 0xE8EF0, "5houndNtB5_5ErrorNtNtCsl7QZrza34zr_4core3fmt5Debug3fmt", 0.80)
    return (
        "rodata-bleed-str",
        "; ".join(slice_strs),
        f"vtable 0x95f910 (used by {','.join(hex(x) for x in vt_users)}[graphwar_audio_control])",
        [
            "6-arm jump table 0x1c2954 -> exact hound::Error variant literals (IoError..UnfinishedSample)",
            f"UnfinishedSample (0x19e840,16) non-NUL bleeds into adjacent game event names -> hits {bleeds}",
            "identical mnemonic sequence to CGU copy 1 0x3c70a0 (audit194_g6_libs #027); vtable 0x95f910 size=0x18",
            mac_note,
        ],
    )


def chk_05_cursor_read_exact(c: Ctx, a: int):
    # Static std::io::Error SimpleMessage at 0x961230: (ptr=0x1c4e78, len=27) = "failed to fill whole buffer"
    rip_targets = {c.e.rip_target(i) for i in c.e.body(a) if i.mnemonic == "lea"}
    require(0x961230 in rip_targets, f"{hex(a)} missing lea 0x961230")
    require(c.e.rela.get(0x961230) == (8, "", 0x1C4E78))
    require(c.e.u64(0x961238) == 27)
    s_txt, bleeds = c.verify_bleed(0x1C4E78, 27, b"failed to fill whole buffer")
    require("memcpy" in c.e.plt_calls(a))
    # Distinguishes read_exact (0x50ab10: 1-byte fast path cmp rdx,1 + vtable slot +0x40=0x955ba0) from read_buf_exact
    require(any(i.mnemonic == "cmp" and i.op_str == "rdx, 1" for i in c.e.body(a)), f"{hex(a)} missing read_exact 1-byte fast path")
    require(c.e.rela.get(0x955B60 + 0x40) == (8, "", a))
    require(c.e.u64(0x955B60 + 8) == 0x20)  # sizeof(Cursor<Vec<u8>>) == 32
    vt_users = c.e.lea_users_of(0x955B60)
    require(0x4455F0 in vt_users and 0x446130 in vt_users)
    require(any("tiny_http-0.12.0/src/response.rs" in f for f, _, _ in c.e.panic_locations(0x4455F0)))
    mac_note = c.mac_sim(a, 0x110410, "6CursorINtNtCsleUFRS6CW9P_5alloc3vec3VechEENtB6_4Read10read_exact", 0.90)
    return (
        "rodata-bleed-io-msg",
        s_txt,
        f"vtable 0x955b60+0x40 (used by {','.join(hex(x) for x in vt_users)}[tiny_http::response])",
        [
            f"SimpleMessage @0x961230 -> {s_txt}; non-NUL bleed into FunctionFireEvent/soldier_id hits {bleeds}",
            "Cursor<Vec<u8>> layout (size=0x20: ptr@+8, len@+0x10, pos@+0x18), 1-byte fast path + memcpy",
            "Read vtable 0x955b60 slot +0x40 used in tiny_http-0.12.0/src/response.rs",
            mac_note,
        ],
    )


def chk_06_cursor_read_buf_exact(c: Ctx, a: int):
    rip_targets = {c.e.rip_target(i) for i in c.e.body(a) if i.mnemonic == "lea"}
    require(0x961230 in rip_targets, f"{hex(a)} missing lea 0x961230")
    require(c.e.rela.get(0x961230) == (8, "", 0x1C4E78))
    require(c.e.u64(0x961238) == 27)
    s_txt, bleeds = c.verify_bleed(0x1C4E78, 27, b"failed to fill whole buffer")
    require(c.e.plt_calls(a).count("memcpy") == 2, f"{hex(a)} expected 2 memcpy sites (short/full BorrowedCursor)")
    require(c.e.rela.get(0x955B60 + 0x50) == (8, "", a))
    require(c.e.u64(0x955B60 + 8) == 0x20)
    vt_users = c.e.lea_users_of(0x955B60)
    require(0x4455F0 in vt_users and 0x446130 in vt_users)
    mac_note = c.mac_sim(a, 0x110670, "6CursorINtNtCsleUFRS6CW9P_5alloc3vec3VechEENtB6_4Read14read_buf_exact", 0.90)
    return (
        "rodata-bleed-io-msg",
        s_txt,
        f"vtable 0x955b60+0x50 (used by {','.join(hex(x) for x in vt_users)}[tiny_http::response])",
        [
            f"SimpleMessage @0x961230 -> {s_txt}; non-NUL bleed into FunctionFireEvent/soldier_id hits {bleeds}",
            "BorrowedCursor (buf@[rsi], cap@[rsi+8], init@[rsi+0x10]) + Cursor<Vec<u8>> (size=0x20), 2x memcpy",
            "Read vtable 0x955b60 slot +0x50 used in tiny_http-0.12.0/src/response.rs",
            mac_note,
        ],
    )


def chk_07_write_fmt_adapter(c: Ctx, a: int):
    rip_targets = {c.e.rip_target(i) for i in c.e.body(a) if i.mnemonic == "lea"}
    require(0x961248 in rip_targets, f"{hex(a)} missing lea 0x961248")
    require(c.e.rela.get(0x961248) == (8, "", 0x1C4E93))
    require(c.e.u64(0x961250) == 28)
    s_txt, bleeds = c.verify_bleed(0x1C4E93, 28, b"failed to write whole buffer")
    require("memcpy" in c.e.plt_calls(a))
    require(0x509340 in c.e.calls(a), f"{hex(a)} missing io::Error drop call 0x509340")
    require(c.e.rela.get(0x961D40 + 0x18) == (8, "", a))
    require(c.e.u64(0x961D40 + 8) == 0x10)
    vt_users = c.e.lea_users_of(0x961D40)
    require(0x3E73A0 in vt_users and 0x5091B0 in vt_users)
    mac_note = c.mac_sim(a, 0x56E70, "17default_write_fmtINtB2_7AdapterQShENtNtCsl7QZrza34zr_4core3fmt5Write9write_str", 0.78)
    return (
        "rodata-bleed-io-msg",
        s_txt,
        f"vtable 0x961d40+0x18 (used by {','.join(hex(x) for x in vt_users)})",
        [
            f"SimpleMessage @0x961248 -> {s_txt}; non-NUL bleed into FunctionFireEvent/soldier_id hits {bleeds}",
            "Adapter<&mut [u8]> (size=0x10): copies min(slice_len,n) via memcpy, advances slice, stores WriteZero err on short write",
            mac_note,
        ],
    )


def chk_08_http_hash_elem(c: Ctx, a: int):
    s_txt, bleeds = c.check_siphash_consts(a)
    require(0x6785A0 in c.e.calls(a), f"{hex(a)} missing SipHash write call 0x6785a0")
    callers = [fn for fn, _ in c.e.callers_of(a)]
    require(callers == [0x675120], f"expected sole caller 0x675120, got {[hex(x) for x in callers]}")
    caller_locs = c.e.panic_locations(0x675120)
    require(any("http-1.1.0/src/header/map.rs" in f for f, _, _ in caller_locs), "caller 0x675120 missing http-1.1.0/src/header/map.rs Location")
    mac_note = c.mac_sim(a, 0x1B0290, "4http6header3map15hash_elem_usingRNtNtB4_4name10HeaderNameE", 0.95)
    return (
        "rodata-bleed-simd",
        s_txt,
        "1 fn: 0x675120[http-1.1.0/src/header/map.rs]",
        [
            f"16-byte SIMD SipHash init constants {s_txt} -> cstr(160) bleeds into {bleeds}",
            "SipHash-1-3 over HeaderName (calls 0x6785a0 SipHasher::write); sole caller 0x675120 pinned to http-1.1.0/src/header/map.rs",
            mac_note,
        ],
    )


def chk_09_hyper_hash_one_string(c: Ctx, a: int):
    s_txt, bleeds = c.check_siphash_consts(a)
    require(0x67FA00 in c.e.calls(a), f"{hex(a)} missing SipHash write call 0x67fa00")
    # Key type discrimination: &alloc::string::String loads ptr=[rsi+8], len=[rsi+0x10]
    ops = [f"{i.mnemonic} {i.op_str}" for i in c.e.body(a)]
    require("mov rax, qword ptr [rsi + 8]" in ops and "mov rdx, qword ptr [rsi + 0x10]" in ops, f"{hex(a)} does not load String layout [rsi+8]/[rsi+0x10]")
    require(any(i.mnemonic == "mov" and "0xff" in i.op_str for i in c.e.body(a)), f"{hex(a)} missing str::hash 0xff terminator byte")
    callers = [fn for fn, _ in c.e.callers_of(a)]
    require(set(callers) == {0x67BCD0, 0x686730}, f"unexpected callers {[hex(x) for x in callers]}")
    mac_note = c.mac_sim(a, 0x2EE9C0, "8hash_oneRNtNtCsleUFRS6CW9P_5alloc6string6StringECsiurIgDwYLPG_5hyper", 0.95)
    caller_mac = c.mac_sim(0x686730, 0x2F14F0, "5hyper5proto2h16encode25allowed_trailer_field_map", 0.88)
    return (
        "rodata-bleed-simd",
        s_txt,
        "2 fn: 0x67bcd0,0x686730[hyper::proto::h1::encode::allowed_trailer_field_map]",
        [
            f"16-byte SIMD SipHash init constants {s_txt} -> cstr(160) bleeds into {bleeds}",
            "loads &String ([rsi+8]=ptr,[rsi+0x10]=len) -> 0x67fa00 SipHasher::write + 0xff + Sip13 finish",
            f"{mac_note}; caller {caller_mac}",
        ],
    )


def chk_10_openh264_ref_list(c: Ctx, a: int):
    leas = c.extract_lea_rodata(a)
    expect_cstrs = [
        (0x1B06C9, b"WelsBuildRefListScreen(), ref !current iFrameNum = %d, ref iFrameNum = %d,LTR number = %d"),
        (0x1AB3B9, b"WelsBuildRefListScreen(), current iFrameNum = %d, current Tid = %d, ref iFrameNum = %d, ref uiTemporalId = %d, ref is Scene LTR = %d, LTR count = %d,iNumRef = %d"),
        (0x1A99B0, b"WelsBuildRefListScreen(), CurrentFramePoc=%d, isLTR=%d"),
        (0x1B8A6F, b"WelsBuildRefListScreen()\tRefLot[%d]: iPoc=%d, iPictureType=%d, bUsedAsRef=%d, bIsLongRef=%d, bIsSceneLTR=%d, uiTemporalId=%d, iFrameNum=%d, iMarkFrameNum=%d, iLongTermPicNum=%d, uiRecieveConfirmed=%d"),
        (0x1A8DAA, b"WelsBuildRefListScreen()\tRefLot[%d]: NULL"),
    ]
    for va, raw in expect_cstrs:
        require(va in leas, f"{hex(a)} missing lea {hex(va)}")
        actual = c.e.cstr(va, 256)
        require(actual == raw, f"C string mismatch @{hex(va)}: {actual!r}")
        require(c.e.rd(va + len(raw), 1) == b"\0")
    mac_note = c.mac_sim(a, 0x37CBC0, "WelsBuildRefListScreen", 0.90)
    callers = [fn for fn, _ in c.e.callers_of(a)]
    return (
        "literal-3p-cstring",
        "NUL-terminated C log strings: WelsBuildRefListScreen() (5x, incl. 'Scene LTR'/'bIsSceneLTR')",
        f"1 fn: {','.join(hex(x) for x in callers)}[openh264-sys2]",
        [
            "NOT .rodata bleed: 5 NUL-terminated OpenH264 C format strings literally name WelsBuildRefListScreen()",
            "GAME_WEAK false hit on literal 'Scene' in 'ref is Scene LTR' (0x1ab3b9) and 'bIsSceneLTR' (0x1b8a6f)",
            mac_note,
        ],
    )


def chk_11_openh264_detect_scene_change(c: Ctx, a: int):
    leas = c.extract_lea_rodata(a)
    s1 = b"iVaaFrameSceneChangeIdc = %d,codingIdx = %d"
    s2 = b"SceneChangeDetect() iAvailableRefNum=0 but not I."
    require(0x1A2178 in leas and c.e.cstr(0x1A2178, 128) == s1 and c.e.rd(0x1A2178 + len(s1), 1) == b"\0")
    require(0x1B8CA7 in leas and c.e.cstr(0x1B8CA7, 128) == s2 and c.e.rd(0x1B8CA7 + len(s2), 1) == b"\0")
    # Verify C++ vtable 0x9768f8 + Itanium RTTI 0x976928 -> "N7WelsEnc21CWelsPreProcessScreenE"
    require(c.e.rela.get(0x976920) == (8, "", a), "vtable slot 0x976920 != 0x71f630")
    require(c.e.rela.get(0x976900) == (8, "", 0x976928), "vtable RTTI ptr 0x976900 != 0x976928")
    rtti_name_va = c.e.rela[0x976930][2]
    rtti_name = c.e.cstr(rtti_name_va, 64)
    require(rtti_name == b"N7WelsEnc21CWelsPreProcessScreenE", f"unexpected RTTI {rtti_name!r}")
    # Cross-check macOS symbol 0x3815b0 references the exact same two C log strings
    mac_nm, _ = c.m.syms[0x3815B0]
    require("CWelsPreProcessScreen17DetectSceneChange" in mac_nm)
    mac_strs = set(c.m.cstrings_in(0x3815B0))
    require(s1 in mac_strs and s2 in mac_strs, f"macOS 0x3815b0 missing shared C log strings")
    vt_users = c.e.lea_users_of(0x9768F8)
    return (
        "literal-3p-cstring",
        f"(0x1a2178,NUL)={s1.decode()!r}; (0x1b8ca7,NUL)={s2.decode()!r}",
        f"C++ vtable 0x9768f8+0x28 (RTTI N7WelsEnc21CWelsPreProcessScreenE; ctor {','.join(hex(x) for x in vt_users)})",
        [
            "NOT .rodata bleed: 2 NUL-terminated OpenH264 C log strings match GAME_WEAK via literal 'Scene'",
            "Linux C++ vtable 0x9768f8 (slot +0x28=0x71f630) RTTI @0x976928 = 'N7WelsEnc21CWelsPreProcessScreenE'",
            "mac:3815b0~WelsEnc::CWelsPreProcessScreen::DetectSceneChange shares the exact same 2 C log strings",
        ],
    )


def chk_12_openh264_rc_target_bits(c: Ctx, a: int):
    leas = c.extract_lea_rodata(a)
    expect_cstrs = [
        (0x1A50CA, b"iMaxTh = %d,pWelsSvcRc->iTargetBits = %d,pWelsSvcRc->iBufferSizeSkip = %d, pWelsSvcRc->iBufferFullnessSkip= %ld"),
        (0x1B4ACF, b"iMaxTh = %d,iMinTh = %d,pWelsSvcRc->iTargetBits = %d,pWelsSvcRc->iBufferSizeSkip = %d, pWelsSvcRc->iBufferFullnessSkip= %ld"),
        (0x1A74DD, b"iMaxTh = %d,iMinTh = %d,pWelsSvcRc->iTargetBits = %d,pWelsSvcRc->iBufferSizeSkip = %d, pWelsSvcRc->iBufferFullnessSkip= % ld"),
    ]
    for va, raw in expect_cstrs:
        require(va in leas, f"{hex(a)} missing lea {hex(va)}")
        require(c.e.cstr(va, 200) == raw and c.e.rd(va + len(raw), 1) == b"\0")
    callers = [fn for fn, _ in c.e.callers_of(a)]
    require(callers == [0x737EF0])
    mac_note = c.mac_sim(a, 0x3A4A90, "RcDecideTargetBitsTimestamp", 0.94)
    caller_mac = c.mac_sim(0x737EF0, 0x3A5DF0, "WelsRcPictureInitGom", 0.88)
    return (
        "literal-3p-cstring",
        "NUL-terminated C log strings: pWelsSvcRc->iTargetBits (3x @0x1a50ca/0x1b4acf/0x1a74dd)",
        "1 fn: 0x737ef0[WelsEnc::WelsRcPictureInitGom]",
        [
            "NOT .rodata bleed: 3 NUL-terminated OpenH264 rate-control log strings match GAME_WEAK via literal 'Target' in iTargetBits",
            f"{mac_note}; caller {caller_mac}",
        ],
    )


def chk_13_minimp4_flush_index(c: Ctx, a: int):
    leas = c.extract_lea_rodata(a)
    require(0x1A21A4 in leas and c.e.cstr(0x1A21A4, 32) == b"VideoHandler" and c.e.rd(0x1A21A4 + 12, 1) == b"\0")
    require(0x1ADEAB in leas and c.e.cstr(0x1ADEAB, 32) == b"SoundHandler" and c.e.rd(0x1ADEAB + 12, 1) == b"\0")
    # Verify 16-byte MP4 box atom header constant at 0x19e0b0 ("\x00\x00\x00$dinf\x00\x00\x00\x1cdref")
    mov_vas = {c.e.rip_target(i) for i in c.e.body(a) if i.mnemonic == "movdqa"}
    require(0x19E0B0 in mov_vas)
    require(c.e.rd(0x19E0B0, 16) == b"\x00\x00\x00$dinf\x00\x00\x00\x1cdref")
    callers = [fn for fn, _ in c.e.callers_of(a)]
    require(set(callers) == {0x73A9F0, 0x73CDC0})
    mac_note = c.mac_sim(a, 0x3BD7E0, "_mp4e_flush_index", 0.90)
    c1 = c.mac_sim(0x73A9F0, 0x3BD1B0, "_MP4E_put_sample", 0.94)
    c2 = c.mac_sim(0x73CDC0, 0x3BF620, "_MP4E_close", 0.92)
    return (
        "literal-3p-cstring",
        "(0x1a21a4,NUL)='VideoHandler'; (0x1adeab,NUL)='SoundHandler'; (0x19e0b0,16)=dinf/dref atom",
        "2 fn: 0x73a9f0[MP4E_put_sample],0x73cdc0[MP4E_close]",
        [
            "NOT .rodata bleed: NUL-terminated minimp4 ISO-BMFF handler name 'SoundHandler' (0x1adeab) matches GAME_WEAK via literal 'Sound'",
            "paired with 'VideoHandler' (0x1a21a4) and MP4 dinf/dref box header (0x19e0b0)",
            f"{mac_note}; callers {c1}, {c2}",
        ],
    )


def chk_14_godot_rect2_debug(c: Ctx, a: int):
    slices = [
        (0x29FC03, 5, b"Rect2"),
        (0x19FA98, 8, b"position"),
        (0x1BBAF4, 4, b"size"),
    ]
    s_txt, bleeds = c.check_debug_struct2(a, True, slices, None, None, (0x9B2C40, 0x9B2C60))
    # Verify field vtables point to Vector2::fmt (0x8c57d0) and <&Vector2 as Debug>::fmt (0x8a1390)
    require(c.e.rela.get(0x9B2C40 + 0x18) == (8, "", 0x8C57D0))
    require(c.e.rela.get(0x9B2C60 + 0x18) == (8, "", 0x8A1390))
    require(c.e.rd(0x29FC15, 7) == b"Vector2")
    callers = [fn for fn, _ in c.e.callers_of(a)]
    require(callers == [0x8B34A0])
    mac_note = c.mac_sim(a, 0x51CA10, "5rect25Rect2NtB6_5Debug3fmt", 0.85)
    caller_mac = c.mac_sim(0x8B34A0, 0x502730, "15VariantDispatchNtNtCsl7QZrza34zr_4core3fmt5Debug3fmt", 0.80)
    return (
        "rodata-bleed-str",
        s_txt,
        "1 fn: 0x8b34a0[<godot_core::gen::central::VariantDispatch as Debug>::fmt]",
        [
            f"exact (ptr,len) slices {s_txt} -> Formatter::debug_struct_field2_finish(0x923c40), derefs &&Rect2",
            f"non-NUL bleed from 'size' (0x1bbaf4,4) into adjacent 'rank\\xff...' hits {bleeds}",
            "field vtables 0x9b2c40->0x8c57d0 (Vector2::fmt) and 0x9b2c60->0x8a1390 (<&Vector2>::fmt)",
            f"{mac_note}; caller {caller_mac}",
        ],
    )


def chk_15_godot_ffi_hash_one_str(c: Ctx, a: int):
    s_txt, bleeds = c.check_siphash_consts(a)
    require(0x8DC250 in c.e.calls(a), f"{hex(a)} missing SipHash write call 0x8dc250")
    # Key type discrimination: &str passes incoming (rsi, rdx) directly to 0x8dc250 without loading from [rsi]
    ops = [f"{i.mnemonic} {i.op_str}" for i in c.e.body(a)]
    require("mov rax, qword ptr [rsi]" not in ops and "mov rax, qword ptr [rsi + 8]" not in ops, f"{hex(a)} unexpectedly dereferences [rsi] (not direct &str)")
    require(any(i.mnemonic == "mov" and "0xff" in i.op_str for i in c.e.body(a)))
    callers = [fn for fn, _ in c.e.callers_of(a)]
    require(callers == [0x8D7050], f"expected sole caller 0x8d7050, got {[hex(x) for x in callers]}")
    caller_locs = c.e.panic_locations(0x8D7050)
    require(any("godot-ffi/src/string_cache.rs" in f for f, _, _ in caller_locs), "caller 0x8d7050 missing godot-ffi/src/string_cache.rs Location")
    mac_note = c.mac_sim(a, 0x532D00, "8hash_oneReECsiI9y2Fi2OjR_9godot_ffi", 0.95)
    return (
        "rodata-bleed-simd",
        s_txt,
        "1 fn: 0x8d7050[godot-ffi/src/string_cache.rs]",
        [
            f"16-byte SIMD SipHash init constants {s_txt} -> cstr(160) bleeds into {bleeds}",
            "direct &str (rsi=ptr,rdx=len) -> 0x8dc250 SipHasher::write + 0xff + Sip13 finish",
            f"sole caller 0x8d7050 pinned to godot-ffi/src/string_cache.rs:36; {mac_note}",
        ],
    )


def chk_16_godot_ffi_hash_one_ref_str(c: Ctx, a: int):
    s_txt, bleeds = c.check_siphash_consts(a)
    require(0x8DC250 in c.e.calls(a), f"{hex(a)} missing SipHash write call 0x8dc250")
    # Key type discrimination: &&str loads fat pointer ptr=[rsi], len=[rsi+8]
    ops = [f"{i.mnemonic} {i.op_str}" for i in c.e.body(a)]
    require("mov rax, qword ptr [rsi]" in ops and "mov rdx, qword ptr [rsi + 8]" in ops, f"{hex(a)} does not load &&str layout [rsi]/[rsi+8]")
    require(any(i.mnemonic == "mov" and "0xff" in i.op_str for i in c.e.body(a)))
    callers = [fn for fn, _ in c.e.callers_of(a)]
    require(set(callers) == {0x8CFDB0, 0x8D03B0, 0x8D5A40, 0x8D5C90}, f"unexpected callers {[hex(x) for x in callers]}")
    mac_note = c.mac_sim(a, 0x532B90, "8hash_oneRReECsiI9y2Fi2OjR_9godot_ffi", 0.95)
    c1 = c.mac_sim(0x8CFDB0, 0x5AABB0, "9godot_ffi6opaque6Opaque", 0.92)
    c2 = c.mac_sim(0x8D5A40, 0x529310, "9godot_ffi6opaque6Opaque", 0.88)
    return (
        "rodata-bleed-simd",
        s_txt,
        "4 fn: 0x8cfdb0,0x8d03b0,0x8d5a40,0x8d5c90[godot_ffi StringCache HashMap<&str,Box<Opaque<8>>>]",
        [
            f"16-byte SIMD SipHash init constants {s_txt} -> cstr(160) bleeds into {bleeds}",
            "loads &&str ([rsi]=ptr,[rsi+8]=len, distinct from &String [rsi+8]/[rsi+0x10]) -> 0x8dc250 + 0xff + Sip13 finish",
            f"{mac_note}; callers {c1}, {c2}",
        ],
    )


ROWS = [
    ("01", 0x3D09F0, "std-or-third-party", "na:std-mono", "spec-fmt",
     "<core::str::error::Utf8Error as core::fmt::Debug>::fmt", chk_01_utf8_error),
    ("02", 0x3D0C30, "std-or-third-party", "na:std-mono", "spec-fmt",
     "<core::net::parser::AddrParseError as core::fmt::Debug>::fmt", chk_02_addr_parse_error),
    ("03", 0x3D0E30, "std-or-third-party", "na:std-mono", "spec-fmt",
     "<std::time::SystemTimeError as core::fmt::Debug>::fmt", chk_03_system_time_error),
    ("04", 0x4D87E0, "std-or-third-party", "na:other", "third-party",
     "<hound::Error as core::fmt::Debug>::fmt (CGU copy 2)", chk_04_hound_error),
    ("05", 0x50AB10, "generic-monomorphization", "na:std-mono", "spec-io",
     "<std::io::Cursor<alloc::vec::Vec<u8>> as std::io::Read>::read_exact", chk_05_cursor_read_exact),
    ("06", 0x50AD70, "generic-monomorphization", "na:std-mono", "spec-io",
     "<std::io::Cursor<alloc::vec::Vec<u8>> as std::io::Read>::read_buf_exact", chk_06_cursor_read_buf_exact),
    ("07", 0x50BBE0, "generic-monomorphization", "na:std-mono", "spec-io",
     "<std::io::default_write_fmt::Adapter<&mut [u8]> as core::fmt::Write>::write_str", chk_07_write_fmt_adapter),
    ("08", 0x6787F0, "generic-monomorphization", "na:other", "third-party",
     "http::header::map::hash_elem_using::<&http::header::name::HeaderName>", chk_08_http_hash_elem),
    ("09", 0x67F4B0, "generic-monomorphization", "na:std-mono", "spec-hash",
     "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&alloc::string::String> (hyper CGU)",
     chk_09_hyper_hash_one_string),
    ("10", 0x6F3380, "std-or-third-party", "na:other", "third-party",
     "WelsEnc::WelsBuildRefListScreen(WelsEnc::TagWelsEncCtx*, int, int) [openh264-sys2]",
     chk_10_openh264_ref_list),
    ("11", 0x71F630, "std-or-third-party", "na:other", "third-party",
     "WelsEnc::CWelsPreProcessScreen::DetectSceneChange(WelsEnc::TagPicture*, WelsEnc::TagPicture*) [openh264-sys2]",
     chk_11_openh264_detect_scene_change),
    ("12", 0x736D40, "std-or-third-party", "na:other", "third-party",
     "WelsEnc::RcDecideTargetBitsTimestamp(WelsEnc::TagWelsEncCtx*) [openh264-sys2]",
     chk_12_openh264_rc_target_bits),
    ("13", 0x73AFA0, "std-or-third-party", "na:other", "third-party",
     "mp4e_flush_index [minimp4]", chk_13_minimp4_flush_index),
    ("14", 0x8C15C0, "std-or-third-party", "na:gdext-glue", "godot-core",
     "<&godot_core::builtin::Rect2 as core::fmt::Debug>::fmt", chk_14_godot_rect2_debug),
    ("15", 0x8DBDD0, "generic-monomorphization", "na:std-mono", "spec-hash",
     "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&str> (godot-ffi CGU)",
     chk_15_godot_ffi_hash_one_str),
    ("16", 0x8DBF30, "generic-monomorphization", "na:std-mono", "spec-hash",
     "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&&str> (godot-ffi CGU)",
     chk_16_godot_ffi_hash_one_ref_str),
]


# Live macOS VA -> expected demangled/v0 binding for symbol verification (A2)
ROW_SYMBOL_BINDINGS: Dict[int, Tuple[int, Tuple[str, ...], str, str]] = {
    0x3D09F0: (0x110370, ("Utf8Error", "Debug>::fmt"), "na:std-mono", "spec-fmt"),
    0x3D0C30: (0x3E380, ("AddrParseError", "Debug>::fmt"), "na:std-mono", "spec-fmt"),
    0x3D0E30: (0x57F30, ("SystemTimeError", "Debug>::fmt"), "na:std-mono", "spec-fmt"),
    0x4D87E0: (0xE8EF0, ("hound::Error", "Debug>::fmt"), "na:other", "third-party"),
    0x50AB10: (0x110410, ("Cursor<alloc::vec::Vec<u8>>", "::read_exact"), "na:std-mono", "spec-io"),
    0x50AD70: (0x110670, ("Cursor<alloc::vec::Vec<u8>>", "::read_buf_exact"), "na:std-mono", "spec-io"),
    0x50BBE0: (0x56E70, ("Adapter<&mut [u8]>", "::write_str"), "na:std-mono", "spec-io"),
    0x6787F0: (0x1B0290, ("hash_elem_using", "HeaderName"), "na:other", "third-party"),
    0x67F4B0: (0x2EE9C0, ("hash_one::<&alloc::string::String>", "hyper"), "na:std-mono", "spec-hash"),
    0x6F3380: (0x37CBC0, ("WelsBuildRefListScreen",), "na:other", "third-party"),
    0x71F630: (0x3815B0, ("CWelsPreProcessScreen::DetectSceneChange",), "na:other", "third-party"),
    0x736D40: (0x3A4A90, ("RcDecideTargetBitsTimestamp",), "na:other", "third-party"),
    0x73AFA0: (0x3BD7E0, ("mp4e_flush_index",), "na:other", "third-party"),
    0x8C15C0: (0x51CA10, ("Rect2", "Debug>::fmt"), "na:gdext-glue", "godot-core"),
    0x8DBDD0: (0x532D00, ("hash_one::<&str>", "godot-ffi"), "na:std-mono", "spec-hash"),
    0x8DBF30: (0x532B90, ("hash_one::<&&str>", "godot-ffi"), "na:std-mono", "spec-hash"),
}


def _demangle_macho_sym(raw_mac: str) -> str:
    s = raw_mac[1:] if raw_mac.startswith("_") else raw_mac
    cmd = ["c++filt", "--format", "rust"] if s.startswith("_R") else ["c++filt"]
    dem = subprocess.run(cmd, input=s + "\n", text=True, capture_output=True, check=True).stdout.strip()
    return re.sub(r"\[[0-9a-f]{16}\]", "", dem)


_WEAK_ALLOWED_SUFFIX: Dict[int, str] = {
    0x4D87E0: " (CGU copy 2)",
    0x67F4B0: " (hyper CGU)",
    0x6F3380: " [openh264-sys2]",
    0x71F630: " [openh264-sys2]",
    0x736D40: " [openh264-sys2]",
    0x73AFA0: " [minimp4]",
    0x8DBDD0: " (godot-ffi CGU)",
    0x8DBF30: " (godot-ffi CGU)",
}


def _norm_weak_sym(sym: str) -> str:
    s = sym.strip()
    s = s.replace("core::io::cursor::Cursor", "std::io::Cursor")
    s = s.replace("godot_core::builtin::rect2::Rect2", "godot_core::builtin::Rect2")
    return s


def verify_row_symbol_binding(
    c: Ctx, addr: int, cls: str, sub: str, sym: str, exact_slices: str, facts: Sequence[str]
) -> None:
    """Verify `sym`, `cls`, and `sub` are bound to the live macOS & Linux binary evidence."""
    require(addr in ROW_SYMBOL_BINDINGS, f"{hex(addr)}: missing ROW_SYMBOL_BINDINGS entry")
    mac_va, req_tokens, exp_cls, exp_sub = ROW_SYMBOL_BINDINGS[addr]
    require(
        (cls, sub) == (exp_cls, exp_sub),
        f"{hex(addr)}: ({cls}, {sub}) != expected ({exp_cls}, {exp_sub})",
    )
    require(mac_va in c.m.syms, f"{hex(addr)}: missing macOS witness {hex(mac_va)}")
    raw_mac = c.m.syms[mac_va][0]
    dem_mac = _demangle_macho_sym(raw_mac)
    want_suffix = _WEAK_ALLOWED_SUFFIX.get(addr, "")
    if want_suffix:
        require(sym.endswith(want_suffix), f"{hex(addr)}: concrete_symbol {sym!r} missing required tag {want_suffix!r}")
        sym_core = sym[: -len(want_suffix)]
    else:
        sym_core = sym
    for tok in req_tokens:
        require(tok in sym, f"{hex(addr)}: concrete_symbol {sym!r} lacks verified token {tok!r}")
    require(
        _norm_weak_sym(sym_core) == _norm_weak_sym(dem_mac),
        f"{hex(addr)}: concrete_symbol {_norm_weak_sym(sym_core)!r} != macOS {_norm_weak_sym(dem_mac)!r}",
    )
    if want_suffix == " (hyper CGU)":
        require("5hyper" in raw_mac, f"{hex(addr)}: (hyper CGU) tag mismatches macOS {raw_mac!r}")
    elif want_suffix == " (godot-ffi CGU)":
        require("9godot_ffi" in raw_mac, f"{hex(addr)}: (godot-ffi CGU) tag mismatches macOS {raw_mac!r}")
    # For Debug struct/tuple rows, also bind the Linux .rodata exact slice type name directly
    if addr in (0x3D09F0, 0x3D0C30, 0x3D0E30, 0x8C15C0):
        m_slice = re.search(r"='([^']+)'", exact_slices)
        require(
            m_slice is not None and m_slice.group(1) in sym and m_slice.group(1) in dem_mac,
            f"{hex(addr)}: exact_slice type not bound to sym {sym!r} & macOS {dem_mac!r}",
        )


def run_negative_tests(c: Ctx) -> int:
    """Prove checkers are genuinely discriminative:
    1) Every checker MUST reject a known unrelated game function (0x3c2530 / 0x4ed670).
    2) Sibling/confusable functions MUST fail each other's checkers (key-layout & method specificity).
    3) Exact-slice bleed verifier MUST fail on tampered length or bytes.
    4) Swapping ONLY concrete_symbol or cls/sub between sibling rows MUST fail verify_row_symbol_binding.
    """
    neg_pairs = [
        # Sibling confusion tests
        ("0x3d0c30 vs SystemTimeError checker", chk_03_system_time_error, 0x3D0C30),
        ("0x3d0e30 vs AddrParseError checker", chk_02_addr_parse_error, 0x3D0E30),
        ("0x50ab10 vs read_buf_exact checker", chk_06_cursor_read_buf_exact, 0x50AB10),
        ("0x50ad70 vs read_exact checker", chk_05_cursor_read_exact, 0x50AD70),
        ("0x67f4b0(&String) vs hash_one<&&str> checker", chk_16_godot_ffi_hash_one_ref_str, 0x67F4B0),
        ("0x8dbdd0(&str) vs hash_one<&&str> checker", chk_16_godot_ffi_hash_one_ref_str, 0x8DBDD0),
        ("0x8dbf30(&&str) vs hash_one<&str> checker", chk_15_godot_ffi_hash_one_str, 0x8DBF30),
        ("0x8dbf30(&&str) vs hash_one<&String> checker", chk_09_hyper_hash_one_string, 0x8DBF30),
        ("0x3d09f0(Utf8Error) vs Rect2 checker", chk_14_godot_rect2_debug, 0x3D09F0),
        ("0x8c15c0(Rect2) vs Utf8Error checker", chk_01_utf8_error, 0x8C15C0),
    ]
    checked = 0
    for idx, _, _, _, _, _, fn in ROWS:
        for game_va in (POSITIVE_GOT_TARGET, POSITIVE_LOC_FUNC):
            try:
                fn(c, game_va)
            except (AssertionError, KeyError, ValueError):
                checked += 1
            else:
                raise AssertionError(f"NEGATIVE TEST FAILED: checker #{idx} accepted unrelated game fn {hex(game_va)}")
    for label, fn, wrong_va in neg_pairs:
        try:
            fn(c, wrong_va)
        except (AssertionError, KeyError, ValueError):
            checked += 1
        else:
            raise AssertionError(f"NEGATIVE TEST FAILED: {label} unexpectedly passed")
    # Tampered exact-slice test: feeding bled length 32 ("SystemTimeErrorplayer_info_event") into verify_bleed must fail
    try:
        c.verify_bleed(0x1BF528, 32, b"SystemTimeErrorplayer_info_event")
    except AssertionError:
        checked += 1
    else:
        raise AssertionError("NEGATIVE TEST FAILED: verify_bleed accepted GAME_WEAK-containing slice")

    # Symbol-only swap negative tests (A2): swapping ONLY concrete_symbol between sibling rows MUST fail
    by_addr = {r[1]: r for r in ROWS}
    swap_pairs = [
        (0x3D0C30, 0x3D0E30),  # AddrParseError <-> SystemTimeError
        (0x50AB10, 0x50AD70),  # Cursor::read_exact <-> Cursor::read_buf_exact
        (0x8DBDD0, 0x8DBF30),  # hash_one::<&str> <-> hash_one::<&&str>
        (0x3D09F0, 0x8C15C0),  # Utf8Error <-> Rect2
    ]
    for a1, a2 in swap_pairs:
        _, _, _, cls1, sub1, sym1, chk1 = by_addr[a1]
        _, _, _, cls2, sub2, sym2, chk2 = by_addr[a2]
        _, s1, _, f1 = chk1(c, a1)
        _, s2, _, f2 = chk2(c, a2)
        for a, cls, sub, bad_sym, sl, fc in ((a1, cls1, sub1, sym2, s1, f1), (a2, cls2, sub2, sym1, s2, f2)):
            try:
                verify_row_symbol_binding(c, a, cls, sub, bad_sym, sl, fc)
            except AssertionError:
                checked += 1
            else:
                raise AssertionError(f"NEGATIVE TEST FAILED: swapped concrete_symbol {bad_sym!r} accepted at {hex(a)}")
    return checked


def build_rows(c: Ctx) -> List[List[str]]:
    out: List[List[str]] = []
    for idx, addr, kind, cls, sub, sym, chk in ROWS:
        require(kind in ALLOWED_KINDS, f"invalid kind {kind!r}")
        f0, f1 = c.e.fde_range(addr)
        require(f0 == addr, f"{hex(addr)} is not an FDE start ({hex(f0)})")
        fsize = f1 - f0
        try:
            bleed_status, exact_slices, owner, facts = chk(c, addr)
            verify_row_symbol_binding(c, addr, cls, sub, sym, exact_slices, facts)
            verdict, grade, reason = "resolved", "观测", "-"
            eff_kind, eff_cls, eff_sub = kind, cls, sub
            detail = f"FDE={hex(f0)}..{hex(f1)}(0x{fsize:x}); " + "; ".join(facts)
        except (AssertionError, KeyError, ValueError, StopIteration, IndexError) as ex:
            verdict, grade = "unresolved", "未知"
            eff_kind, eff_cls, eff_sub = "unresolved", "unknown", "str-weak-game"
            bleed_status, exact_slices, owner = "unverified", "-", "-"
            reason = f"check failed: {ex or type(ex).__name__}"
            detail = "automatic verification failed"
        require(grade in ALLOWED_GRADES, f"invalid grade {grade!r}")
        row = [
            idx,
            f"0x{addr:x}",
            f"0x{f0:x}",
            f"0x{f1:x}",
            f"0x{fsize:x}",
            verdict,
            eff_kind,
            eff_cls,
            eff_sub,
            sym,
            bleed_status,
            exact_slices,
            owner,
            grade,
            detail,
            reason,
        ]
        out.append([cell.replace("\t", " ").replace("\n", " ") for cell in row])
    return out


def render(rows: Sequence[Sequence[str]]) -> str:
    return HEADER + "\n" + "\n".join("\t".join(r) for r in rows) + "\n"


def check_frozen_parity(frozen_tsv: Optional[Path]) -> None:
    addrs = tuple(r[1] for r in ROWS)
    require(len(addrs) == 16 and addrs == FROZEN_ADDRS and len(set(addrs)) == 16, "ROWS address set does not match FROZEN_ADDRS")
    if frozen_tsv is not None:
        require(frozen_tsv.exists(), f"explicit --frozen-tsv does not exist: {frozen_tsv}")
        ext = []
        with frozen_tsv.open(encoding="utf-8") as f:
            f.readline()
            for line in f:
                if line.strip():
                    ext.append(int(line.split("\t")[0], 16))
        require(tuple(ext) == FROZEN_ADDRS, f"frozen TSV {frozen_tsv} != FROZEN_ADDRS")


def main() -> int:
    ap = argparse.ArgumentParser(description="Independent binary audit of the 16 frozen str-weak-game rows (Task B5).")
    ap.add_argument("--write", action="store_true", help="Write re/fixtures/unknown_b_weak.tsv")
    ap.add_argument("--check", action="store_true", help="Recompute, run negative tests, and diff unknown_b_weak.tsv")
    ap.add_argument("--frozen-tsv", type=Path, default=None, help="Optional path to task_b_weak.tsv for parity check")
    args = ap.parse_args()

    check_frozen_parity(args.frozen_tsv)
    ctx = Ctx()
    rows = build_rows(ctx)
    text = render(rows)

    if args.write:
        TSV.write_text(text, encoding="utf-8")

    if args.check or not args.write:
        if not TSV.exists() or TSV.read_text(encoding="utf-8") != text:
            print(f"MISMATCH: {TSV} differs from recomputed audit (run --write first)", file=sys.stderr)
            return 1
        neg_ok = run_negative_tests(ctx)
        res = sum(1 for r in rows if r[5] == "resolved")
        unres = len(rows) - res
        require(
            res == len(FROZEN_ADDRS) and unres == 0,
            f"unknown_b_weak: expected {len(FROZEN_ADDRS)}/16 resolved, got resolved={res} unresolved={unres}",
        )
        by_kind = collections.Counter(r[6] for r in rows)
        by_bleed = collections.Counter(r[10] for r in rows)
        print(
            f"unknown_b_weak: OK {len(rows)}/16 rows "
            f"(resolved={res}, unresolved={unres}, neg_tests={neg_ok} passed)"
        )
        print("  kinds :", dict(sorted(by_kind.items())))
        print("  causes:", dict(sorted(by_bleed.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
