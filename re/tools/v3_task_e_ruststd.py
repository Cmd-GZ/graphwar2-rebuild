#!/usr/bin/env python3
"""Binary-driven verifier & TSV generator for Campaign v3 Task E6-E8 (E_ruststd = 336 FDEs).

Zero circular reads of `global_triage.tsv`, zero `.agent-work` deps in `--check`, and
zero `assert` statements (`python -O` safe). All verdicts, overturns, and `src_gap`
checks are derived live from the shipping Linux x86-64 ELF (`libgraphwarrust.so`) and
cross-checked against Android 2.0.60, Windows 2.0.60, and macOS x86-64 string tables.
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

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TSV_PATH = REPO_ROOT / "re/fixtures/v3_task_e_ruststd.tsv"
LINUX_SO_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
POS_CTRL_GOT, POS_CTRL_TARGET = 0x9BAC98, 0x3C2530

HEADER = [
    "addr", "fde_size", "v2_preclass_family", "preclass_overturned", "verdict",
    "proposed_cls", "proposed_sub", "concrete_symbol", "inner_certainty",
    "evidence_grade", "src_gap", "rule_id", "evidence_detail",
]
VALID_VERDICTS = {"resolved", "unknown"}
VALID_CLS = {"na:std-mono", "na:gdext-glue", "na:other", "implemented", "unknown"}
VALID_CERT = {"unique", "closed-icf", "partial", "family-only", "unproven"}
VALID_GRADES = {"逐位", "观测", "推断", "未知"}
FAM = {
    "A": "std_alloc_slice_core", "D": "drop_glue_unwind", "M": "std_mono",
    "H": "hashbrown", "F": "std_fmt_core", "B": "bytes_alloc_collections",
}

# Pinned 336 E_ruststd targets (addr, v2_family_code) from Campaign v3 Stage 0 manifest.
PINNED_336: tuple[tuple[int, str], ...] = (
    (0x3b8890,"D"),(0x3b89a0,"D"),(0x3c7020,"A"),(0x3c87f0,"A"),(0x3c9850,"A"),(0x3ca2d0,"D"),
    (0x3cc700,"D"),(0x3cc940,"A"),(0x3cd4a0,"D"),(0x3d03b0,"D"),(0x3d0c00,"F"),(0x3edf30,"A"),
    (0x3ee030,"M"),(0x401020,"A"),(0x4010b0,"D"),(0x401190,"A"),(0x401320,"A"),(0x401430,"D"),
    (0x401bc0,"A"),(0x401eb0,"H"),(0x4023f0,"D"),(0x435ae0,"D"),(0x438750,"A"),(0x43ac30,"F"),
    (0x43acf0,"F"),(0x43bf50,"A"),(0x43c380,"A"),(0x43d670,"A"),(0x4609c0,"A"),(0x4806f0,"A"),
    (0x4843b0,"H"),(0x485110,"H"),(0x485aa0,"H"),(0x4878e0,"H"),(0x4885e0,"H"),(0x4891e0,"H"),
    (0x48e920,"H"),(0x492350,"H"),(0x494170,"H"),(0x4947d0,"H"),(0x494e30,"H"),(0x496640,"H"),
    (0x4b0b70,"M"),(0x4d86a0,"A"),(0x4d8740,"A"),(0x4d8770,"A"),(0x4da3e0,"D"),(0x4dba20,"A"),
    (0x4dbda0,"D"),(0x4dc230,"A"),(0x4dc2e0,"A"),(0x4dc350,"A"),(0x4dc740,"F"),(0x4dc770,"F"),
    (0x502070,"D"),(0x5020c0,"B"),(0x5024d0,"B"),(0x508ce0,"M"),(0x508fb0,"A"),(0x509280,"A"),
    (0x5092e0,"A"),(0x5094d0,"A"),(0x50b930,"B"),(0x50bb60,"A"),(0x50bc70,"A"),(0x521a80,"D"),
    (0x521ee0,"A"),(0x528c20,"D"),(0x528d50,"D"),(0x528df0,"D"),(0x529290,"D"),(0x529310,"D"),
    (0x5293d0,"D"),(0x5298a0,"D"),(0x529e90,"D"),(0x52a200,"D"),(0x52b0e0,"A"),(0x52b350,"D"),
    (0x52b450,"D"),(0x52b810,"D"),(0x530100,"A"),(0x530190,"M"),(0x5303b0,"A"),(0x530a60,"D"),
    (0x531560,"D"),(0x532620,"D"),(0x532870,"B"),(0x532920,"A"),(0x537c90,"A"),(0x5389c0,"M"),
    (0x539400,"D"),(0x590060,"A"),(0x590220,"A"),(0x5906d0,"D"),(0x5911b0,"A"),(0x591210,"A"),
    (0x591410,"A"),(0x592960,"A"),(0x592b00,"A"),(0x592bd0,"F"),(0x593400,"D"),(0x5934c0,"D"),
    (0x593880,"D"),(0x595170,"D"),(0x5955d0,"D"),(0x5971e0,"D"),(0x597a70,"D"),(0x597c00,"D"),
    (0x5988c0,"D"),(0x599500,"D"),(0x59b420,"D"),(0x59c200,"D"),(0x646530,"B"),(0x6702a0,"D"),
    (0x670620,"D"),(0x670ac0,"F"),(0x670ce0,"A"),(0x670f90,"D"),(0x6711d0,"D"),(0x671a50,"A"),
    (0x671e60,"A"),(0x672cc0,"B"),(0x672d00,"A"),(0x673080,"F"),(0x673740,"D"),(0x673830,"D"),
    (0x67c340,"F"),(0x67dbe0,"A"),(0x67dd40,"D"),(0x67ddb0,"D"),(0x67de80,"D"),(0x67ec60,"B"),
    (0x67f010,"D"),(0x67f770,"A"),(0x6a7bb0,"F"),(0x6a7c10,"A"),(0x6a7ee0,"A"),(0x6a8020,"M"),
    (0x6a88d0,"M"),(0x6a8f10,"M"),(0x6a95b0,"M"),(0x6aad40,"M"),(0x6ab030,"M"),(0x6ab860,"M"),
    (0x6abef0,"B"),(0x6abfd0,"B"),(0x6aee80,"B"),(0x6b37e0,"F"),(0x6b3820,"A"),(0x6b3930,"A"),
    (0x6b3a40,"H"),(0x6b4ce0,"F"),(0x6b8190,"F"),(0x6b8f30,"B"),(0x6b94d0,"B"),(0x6b9520,"B"),
    (0x6b9570,"B"),(0x6b95d0,"B"),(0x6b9b40,"F"),(0x6b9bd0,"B"),(0x6ba040,"B"),(0x6ba400,"B"),
    (0x6ba470,"B"),(0x6ba500,"B"),(0x6bace0,"D"),(0x6bb260,"A"),(0x6bd310,"M"),(0x6bd670,"M"),
    (0x6bfb80,"A"),(0x6bfd30,"D"),(0x6d1820,"D"),(0x6d1960,"A"),(0x6d1a10,"M"),(0x6d1f50,"M"),
    (0x6d2c70,"D"),(0x6d2dd0,"A"),(0x6d2e50,"D"),(0x6d2f30,"D"),(0x6d32b0,"M"),(0x6d4660,"A"),
    (0x6d4b50,"A"),(0x6d53e0,"D"),(0x6d5c20,"A"),(0x6d5c90,"A"),(0x6d5d00,"A"),(0x6d7210,"D"),
    (0x6d7930,"A"),(0x6d9f10,"A"),(0x6da000,"D"),(0x6da2f0,"A"),(0x6da5a0,"M"),(0x6da6c0,"D"),
    (0x6da740,"D"),(0x6db650,"M"),(0x6dc080,"M"),(0x6dc620,"M"),(0x6dcf00,"D"),(0x6dd210,"D"),
    (0x6dd2c0,"D"),(0x6dd350,"D"),(0x6dd4e0,"D"),(0x6dd860,"D"),(0x6df6b0,"D"),(0x73eb10,"F"),
    (0x73ed30,"B"),(0x73f8e0,"D"),(0x73fa40,"B"),(0x813f20,"F"),(0x813f50,"F"),(0x814360,"M"),
    (0x814a40,"M"),(0x8150c0,"M"),(0x816840,"A"),(0x818580,"F"),(0x818d60,"M"),(0x818f00,"F"),
    (0x819000,"F"),(0x819370,"M"),(0x819520,"M"),(0x8196d0,"M"),(0x8197e0,"A"),(0x81b170,"A"),
    (0x81b1f0,"M"),(0x81b460,"A"),(0x81b570,"M"),(0x81b6b0,"A"),(0x81b7b0,"M"),(0x81b8f0,"A"),
    (0x81f660,"F"),(0x81f690,"F"),(0x81f6c0,"F"),(0x834580,"D"),(0x83aeb0,"D"),(0x83b3c0,"M"),
    (0x851180,"D"),(0x8559d0,"M"),(0x855ff0,"M"),(0x856620,"M"),(0x856c50,"M"),(0x857280,"M"),
    (0x8578b0,"M"),(0x857e70,"M"),(0x859170,"M"),(0x8593c0,"M"),(0x8595e0,"M"),(0x8598f0,"M"),
    (0x859fa0,"M"),(0x85abd0,"M"),(0x8600c0,"M"),(0x861bb0,"D"),(0x861d40,"A"),(0x8622f0,"A"),
    (0x862690,"D"),(0x862730,"D"),(0x862c50,"D"),(0x863cd0,"M"),(0x8642f0,"D"),(0x864c00,"A"),
    (0x8652b0,"A"),(0x8654f0,"M"),(0x8656b0,"M"),(0x865940,"A"),(0x86d890,"M"),(0x86f460,"A"),
    (0x873ca0,"M"),(0x874150,"A"),(0x8742e0,"M"),(0x875aa0,"A"),(0x875b80,"A"),(0x875cc0,"M"),
    (0x8762a0,"A"),(0x8762e0,"A"),(0x876560,"D"),(0x87acb0,"D"),(0x87d1d0,"M"),(0x87d310,"M"),
    (0x87d580,"M"),(0x87d6c0,"M"),(0x87d7f0,"M"),(0x880a00,"A"),(0x882010,"A"),(0x8820b0,"A"),
    (0x883730,"M"),(0x885a10,"F"),(0x885a90,"F"),(0x88ca60,"M"),(0x88cc00,"A"),(0x8c13f0,"A"),
    (0x8c1710,"A"),(0x8c1750,"A"),(0x8c1c10,"H"),(0x8c1d70,"A"),(0x8c1f50,"A"),(0x8c1f90,"H"),
    (0x8c20c0,"A"),(0x8c3a90,"M"),(0x8c3e20,"A"),(0x8c3ef0,"M"),(0x8c4020,"M"),(0x8c52e0,"A"),
    (0x8c5350,"A"),(0x8c57d0,"A"),(0x8c5840,"A"),(0x8c5e80,"M"),(0x8c6d70,"H"),(0x8c7420,"H"),
    (0x8c7a00,"H"),(0x8c8350,"H"),(0x8c8a20,"H"),(0x8c9030,"H"),(0x8c9610,"H"),(0x8c9c70,"H"),
    (0x8ca2d0,"H"),(0x8cb440,"A"),(0x8cb820,"A"),(0x8cb890,"A"),(0x8cfdb0,"H"),(0x8d03b0,"H"),
    (0x8d3730,"F"),(0x8d53f0,"F"),(0x8d63f0,"M"),(0x8d6ea0,"H"),(0x8dbc80,"A"),(0x8dbcf0,"A"),
    (0x8dbd60,"F"),(0x8dc250,"M"),(0x9300a0,"A"),(0x930190,"A"),(0x931250,"A"),(0x931e20,"A"),
    (0x9374f0,"D"),(0x937540,"D"),(0x9375a0,"D"),(0x937600,"D"),(0x937650,"D"),(0x937690,"D"),
)
TARGET_V2_FAM = {a: FAM[c] for a, c in PINNED_336}
TARGET_SET = frozenset(TARGET_V2_FAM)

RUST_ALLOC, RUST_DEALLOC, RUST_REALLOC, RUST_NO_ALLOC = 0x528060, 0x528070, 0x528080, 0x5280A0
UNWIND_RESUME, PANIC_CLEANUP, RAWVEC_ERR = 0x94B340, 0x9254AB, 0x91DD8C
HB_CAP_OVF, HB_ALLOC_ERR, SORT_SQRT, SORT_ORD_PANIC = 0x91AD40, 0x91AD70, 0x927610, 0x9275F0
FUTEX_WAKE, STD_PANICKING, TLS_REG, THREAD_DROP, LOCAL_KEY = 0x8F5DB0, 0x907300, 0x908BA0, 0x904590, 0x8FE280
SCHED_YIELD, FMT_LIST, FMT_LIST_ENTRY, FMT_LIST_FIN = 0x907030, 0x9229D0, 0x921E40, 0x921FA0
FMT_MAP, FMT_MAP_FIN, FMT_WRITE_STR, FMT_PAD, FMT_STRUCT, FMT_ALLOC = 0x924520, 0x9222F0, 0x9245A0, 0x924DA0, 0x923C40, 0x91DED0
MEMCHR_ALN, GD_VAR_COPY, GD_VAR_TYPE, GD_VAR_DROP = 0x926000, 0x8A6800, 0x8A7D10, 0x8AA2C0
TOKIO_SET_CLOSED, TOKIO_CLOSE, BYTES_MUT_DROP = 0x69BB00, 0x697380, 0x6BA390

INT_FMT_TRIPLES = {
    frozenset((0x92EB80, 0x92DA50, 0x92DE90)): ("u64/usize", "closed-icf"),
    frozenset((0x92B2B0, 0x92EC90, 0x92EE50)): ("u8", "unique"),
    frozenset((0x92E2C0, 0x92FDA0, 0x92FE60)): ("i32", "unique"),
    frozenset((0x92E150, 0x92FD40, 0x92FE00)): ("u32", "unique"),
    frozenset((0x92ECF0, 0x92DDB0, 0x92E250)): ("i64/isize", "closed-icf"),
    frozenset((0x92D7D0, 0x92FB40, 0x92FC20)): ("u16", "unique"),
}
DROP_HELPERS = frozenset({
    RUST_DEALLOC, UNWIND_RESUME, PANIC_CLEANUP, THREAD_DROP,
    0x3C9950, 0x3C9E20, 0x3CA2D0, 0x3CA530, 0x3CC9D0, 0x5348E0, 0x539400, 0x54BD10, 0x618910,
    0x66A510, 0x670FF0, 0x671E20, 0x697A50, 0x698800, 0x6D2FC0, 0x6D3F60, 0x6D4280, 0x6D5F60,
    0x6D9EB0, 0x6D9F70, 0x6DA240, 0x6DA370, 0x6DA450, 0x6DA570, 0x6DA6C0, 0x6DA740, 0x6DCF80,
    0x6DCFE0, 0x6DD040, 0x6DD5E0, 0x6DD800, 0x81B460, 0x8623F0, 0x9045E0, 0x90B840,
})
RIP_RE = re.compile(r"\[rip ([+-]) (0x[0-9a-f]+)\]")


class VerificationError(RuntimeError):
    """Raised on any invariant, binary predicate, or negative-test failure."""


def find_reference_dir() -> Path:
    if (REPO_ROOT / ".reference").is_dir():
        return REPO_ROOT / ".reference"
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
        if (Path(common).resolve().parent / ".reference").is_dir():
            return Path(common).resolve().parent / ".reference"
    except Exception:
        pass
    for p in REPO_ROOT.parents:
        if (p / ".reference").is_dir():
            return p / ".reference"
    raise VerificationError("Could not locate .reference directory")


class ELF64:
    def __init__(self, path: Path) -> None:
        self.data = path.read_bytes()
        sha = hashlib.sha256(self.data).hexdigest()
        if sha != LINUX_SO_SHA256:
            raise VerificationError(f"Linux SO SHA-256 mismatch: {sha}")
        e_shoff = struct.unpack_from("<Q", self.data, 40)[0]
        entsz, shnum, shstr = struct.unpack_from("<HHH", self.data, 58)
        shstr_off = struct.unpack_from("<Q", self.data, e_shoff + shstr * entsz + 24)[0]
        self.sections: dict[str, dict] = {}
        for i in range(shnum):
            off = e_shoff + i * entsz
            sn, _, _, addr, foff, sz, _, _, _, esz = struct.unpack_from("<IIQQQQIIQQ", self.data, off)
            name = self.data[shstr_off + sn:self.data.find(b"\x00", shstr_off + sn)].decode("ascii", "replace")
            self.sections[name] = {"addr": addr, "off": foff, "size": sz, "entsize": esz}
        e_phoff = struct.unpack_from("<Q", self.data, 32)[0]
        phent, phnum = struct.unpack_from("<HH", self.data, 54)
        self.segs = sorted(
            (va, va + fsz, foff)
            for i in range(phnum)
            for pt, _, foff, va, _, fsz, _, _ in [struct.unpack_from("<IIQQQQQQ", self.data, e_phoff + i * phent)]
            if pt == 1
        )

    def read_va(self, va: int, n: int) -> bytes | None:
        for lo, hi, foff in self.segs:
            if lo <= va < hi:
                p = foff + (va - lo)
                return self.data[p:p + n] if p + n <= len(self.data) else None
        return None

    def read_u64(self, va: int) -> int | None:
        b = self.read_va(va, 8)
        return struct.unpack("<Q", b)[0] if b else None

    def parse_eh_frame(self) -> list[tuple[int, int]]:
        sec = self.sections[".eh_frame"]
        raw, base = self.data[sec["off"]:sec["off"] + sec["size"]], sec["addr"]
        fdes, cies, pos = [], {}, 0
        while pos + 4 <= len(raw):
            ln = struct.unpack_from("<I", raw, pos)[0]
            if ln == 0:
                break
            rs, re_ = pos + 4, pos + 4 + ln
            cid = struct.unpack_from("<I", raw, rs)[0]
            if cid == 0:
                ver = raw[rs + 4]
                ae = raw.find(b"\x00", rs + 5)
                aug = raw[rs + 5:ae].decode("ascii", "replace")
                p = ae + 1
                for _ in range(2):
                    while raw[p] & 0x80:
                        p += 1
                    p += 1
                if ver == 1:
                    p += 1
                else:
                    while raw[p] & 0x80:
                        p += 1
                    p += 1
                enc = 0
                if "z" in aug:
                    while raw[p] & 0x80:
                        p += 1
                    p += 1
                    ap = p
                    for ch in aug[1:]:
                        if ch == "R":
                            enc = raw[ap]; ap += 1
                        elif ch == "L":
                            ap += 1
                        elif ch == "P":
                            pe = raw[ap]; ap += 1
                            ap += {0: 8, 3: 4, 4: 8, 11: 4, 12: 8}.get(pe & 0xF, 4)
                cies[pos] = enc
            else:
                enc = cies.get(rs - cid, 0x1B)
                p = rs + 4
                fmt, app = enc & 0xF, enc & 0x70
                if fmt in (0xB, 3):
                    val, rng = struct.unpack_from("<iI" if fmt == 0xB else "<II", raw, p)
                else:
                    val, rng = struct.unpack_from("<qQ" if fmt == 0xC else "<QQ", raw, p)
                st = (base + p + val) if app == 0x10 else val
                if rng > 0:
                    fdes.append((st, st + rng))
            pos = re_
        return sorted(fdes)

    def parse_relocs_and_plt(self) -> tuple[dict[int, int], dict[int, str], dict[int, str]]:
        ds, dstr = self.sections[".dynsym"], self.sections[".dynstr"]
        syms = [
            self.data[dstr["off"] + sn:self.data.find(b"\x00", dstr["off"] + sn)].decode("ascii", "replace")
            for i in range(ds["size"] // ds["entsize"])
            for (sn,) in [struct.unpack_from("<I", self.data, ds["off"] + i * ds["entsize"])]
        ]
        rel_ptr, got_sym = {}, {}
        for sname in (".rela.dyn", ".rela.plt"):
            if sname not in self.sections:
                continue
            sec = self.sections[sname]
            for i in range(sec["size"] // 24):
                ro, ri, ra = struct.unpack_from("<QQq", self.data, sec["off"] + i * 24)
                rt, rsym = ri & 0xFFFFFFFF, ri >> 32
                if rt == 8:
                    rel_ptr[ro] = ra
                elif rt in (6, 7) and rsym < len(syms) and syms[rsym]:
                    got_sym[ro] = syms[rsym]
        plt_map, md = {}, Cs(CS_ARCH_X86, CS_MODE_64)
        for sname in (".plt", ".plt.got", ".plt.sec"):
            if sname not in self.sections:
                continue
            sec = self.sections[sname]
            for ins in md.disasm(self.data[sec["off"]:sec["off"] + sec["size"]], sec["addr"]):
                if ins.mnemonic == "jmp" and "rip +" in ins.op_str:
                    m = RIP_RE.search(ins.op_str)
                    if m:
                        t = ins.address + ins.size + int(m.group(2), 16)
                        if t in got_sym:
                            plt_map[ins.address] = plt_map[ins.address - 4] = got_sym[t]
        return rel_ptr, got_sym, plt_map


class XPlatWitnesses:
    def __init__(self, ref_dir: Path) -> None:
        self.tabs: dict[str, bytes] = {}
        b = (ref_dir / "steam/android-2.0.60/libgraphwarrust.so").read_bytes()
        shoff = struct.unpack_from("<Q", b, 40)[0]
        esz, shn, shs = struct.unpack_from("<HHH", b, 58)
        sso = struct.unpack_from("<Q", b, shoff + shs * esz + 24)[0]
        for i in range(shn):
            sn, _, _, _, so, ss = struct.unpack_from("<IIQQQQ", b, shoff + i * esz)
            if b[sso + sn:b.find(b"\x00", sso + sn)] == b".strtab":
                self.tabs["and"] = b[so:so + ss]
                break
        b = (ref_dir / "macos/libgraphwarrust-x86_64.dylib").read_bytes()
        ncmds, off = struct.unpack_from("<I", b, 16)[0], 32
        for _ in range(ncmds):
            cmd, csz = struct.unpack_from("<II", b, off)
            if cmd == 2:
                _, _, sto, sts = struct.unpack_from("<IIII", b, off + 8)
                self.tabs["mac"] = b[sto:sto + sts]
                break
            off += csz
        b = (ref_dir / "windows/graphwarrust-2.0.60.dll").read_bytes()
        pe = struct.unpack_from("<I", b, 0x3C)[0]
        sp, ns = struct.unpack_from("<II", b, pe + 12)
        so = sp + ns * 18
        self.tabs["win"] = b[so:so + struct.unpack_from("<I", b, so)[0]]
        if len(self.tabs) != 3:
            raise VerificationError("Missing cross-platform strtab")

    def count(self, tok: bytes) -> str:
        return f"xplat[{tok.decode()}]:and={self.tabs['and'].count(tok)},win={self.tabs['win'].count(tok)},mac={self.tabs['mac'].count(tok)}"


class BinaryIndex:
    def __init__(self, ref_dir: Path) -> None:
        self.elf = ELF64(ref_dir / "game/libgraphwarrust.so")
        self.xplat = XPlatWitnesses(ref_dir)
        t, ro, dr = self.elf.sections[".text"], self.elf.sections[".rodata"], self.elf.sections[".data.rel.ro"]
        self.t_lo, self.t_hi = t["addr"], t["addr"] + t["size"]
        self.ro_lo, self.ro_hi = ro["addr"], ro["addr"] + ro["size"]
        self.dr_lo, self.dr_hi = dr["addr"], dr["addr"] + dr["size"]

        self.fdes = [(s, e) for s, e in self.elf.parse_eh_frame() if self.t_lo <= s < self.t_hi]
        self.fde_starts = [s for s, _ in self.fdes]
        self.fde_map = {s: e for s, e in self.fdes}
        self.rel_ptr, self.got_sym, self.plt_map = self.elf.parse_relocs_and_plt()
        if self.rel_ptr.get(POS_CTRL_GOT) != POS_CTRL_TARGET:
            raise VerificationError("Positive control GOT 0x9bac98 -> 0x3c2530 failed")

        self.ptr_to_slots: dict[int, list[int]] = defaultdict(list)
        self.locations: dict[int, tuple[str, int, int]] = {}
        for slot, tgt in self.rel_ptr.items():
            self.ptr_to_slots[tgt].append(slot)
            if self.dr_lo <= slot < self.dr_hi and self.ro_lo <= tgt < self.ro_hi:
                b = self.elf.read_va(slot + 8, 16)
                if b:
                    sl, ln, col = struct.unpack("<QII", b)
                    if 5 <= sl <= 240 and 1 <= ln <= 50000 and 1 <= col <= 500:
                        sb = self.elf.read_va(tgt, sl)
                        if sb and all(32 <= c < 127 for c in sb):
                            s = sb.decode("ascii")
                            if s.endswith(".rs") and ("/" in s or "\\" in s):
                                self.locations[slot] = (s, ln, col)

        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.callers: dict[int, set[int]] = defaultdict(set)
        self.callees: dict[int, set[int]] = defaultdict(set)
        self.got_fns: dict[int, set[int]] = defaultdict(set)
        self.lea_refs: dict[int, set[int]] = defaultdict(set)
        self.fde_locs: dict[int, list[tuple[str, int, int]]] = defaultdict(list)
        self.fde_plt: dict[int, set[str]] = defaultdict(set)
        self._scan_all()
        self._verify_helpers()

        # Build vtable slots for all .text FDEs referenced from .data.rel.ro (supports multi-hop vtable chains).
        self.vt_slots: dict[int, list[tuple[int, int, int, int, list[int]]]] = defaultdict(list)
        for tgt, slots in self.ptr_to_slots.items():
            if tgt not in self.fde_map:
                continue
            for slot in sorted(slots):
                if self.dr_lo <= slot < self.dr_hi:
                    for off in range(0, 0x100, 8):
                        base = slot - off
                        if base in self.lea_refs:
                            sz = self.elf.read_u64(base + 8) or 0
                            al = self.elf.read_u64(base + 16) or 0
                            self.vt_slots[tgt].append((base, off, sz, al, sorted(self.lea_refs[base])))
                            break

    def containing_fde(self, va: int) -> int | None:
        i = bisect.bisect_right(self.fde_starts, va) - 1
        return self.fdes[i][0] if i >= 0 and self.fdes[i][0] <= va < self.fdes[i][1] else None

    def _scan_all(self) -> None:
        for s, e in self.fdes:
            code = self.elf.read_va(s, e - s)
            if not code:
                continue
            for ins in self.md.disasm(code, s):
                mn, op = ins.mnemonic, ins.op_str
                if mn in ("call", "jmp") and op.startswith("0x"):
                    try:
                        t = int(op, 16)
                    except ValueError:
                        continue
                    if t in self.plt_map:
                        self.fde_plt[s].add(self.plt_map[t])
                    elif self.t_lo <= t < self.t_hi:
                        cf = self.containing_fde(t)
                        if cf is not None and cf != s:
                            self.callees[s].add(cf)
                            self.callers[cf].add(s)
                elif "rip" in op:
                    m = RIP_RE.search(op)
                    if not m:
                        continue
                    t = ins.address + ins.size + (1 if m.group(1) == "+" else -1) * int(m.group(2), 16)
                    if mn in ("call", "jmp"):
                        if t in self.got_sym:
                            self.fde_plt[s].add(self.got_sym[t])
                        elif t in self.rel_ptr:
                            rt = self.rel_ptr[t]
                            if self.t_lo <= rt < self.t_hi:
                                cf = self.containing_fde(rt)
                                if cf is not None and cf != s:
                                    self.callees[s].add(cf)
                                    self.callers[cf].add(s)
                    else:
                        if t in self.locations:
                            self.fde_locs[s].append(self.locations[t])
                        if (self.t_lo <= t < self.t_hi and t in self.fde_map) or (self.dr_lo <= t < self.dr_hi):
                            self.lea_refs[t].add(s)
                        if mn == "mov" and s in TARGET_SET:
                            if t in self.got_sym:
                                self.fde_plt[s].add(self.got_sym[t])
                            elif t in self.rel_ptr:
                                rt = self.rel_ptr[t]
                                if self.t_lo <= rt < self.t_hi:
                                    cf = self.containing_fde(rt)
                                    if cf is not None and cf != s:
                                        self.got_fns[s].add(cf)

    def _verify_helpers(self) -> None:
        if not any("hashbrown" in p for p, _, _ in self.fde_locs[HB_CAP_OVF]):
            raise VerificationError("HB_CAP_OVF missing hashbrown loc")
        if not any("smallsort.rs" in p for p, _, _ in self.fde_locs[SORT_ORD_PANIC]):
            raise VerificationError("SORT_ORD_PANIC missing smallsort.rs loc")
        if "syscall" not in self.fde_plt[FUTEX_WAKE] or "abort" not in self.fde_plt[UNWIND_RESUME]:
            raise VerificationError("Core PLT helper verification failed")

    def disasm_features(self, va: int) -> dict:
        if va not in self.fde_map:
            raise VerificationError(f"{va:#x} is not a .text FDE start")
        end = self.fde_map[va]
        insns = list(self.md.disasm(self.elf.read_va(va, end - va) or b"", va))
        mnems = [i.mnemonic for i in insns]
        joined = "\n".join(f"{i.mnemonic} {i.op_str}".strip() for i in insns)
        strs = []
        for ins in insns:
            if "rip" in ins.op_str and ins.mnemonic not in ("call", "jmp"):
                m = RIP_RE.search(ins.op_str)
                if m:
                    t = ins.address + ins.size + (1 if m.group(1) == "+" else -1) * int(m.group(2), 16)
                    if self.ro_lo <= t < self.ro_hi:
                        sb = self.elf.read_va(t, 64)
                        if sb:
                            p = []
                            for c in sb:
                                if 32 <= c < 127:
                                    p.append(chr(c))
                                else:
                                    break
                            if len(p) >= 3:
                                strs.append("".join(p))
        return {
            "va": va, "size": end - va, "insns": insns, "mnems": mnems, "joined": joined, "strs": strs,
            "callees": set(self.callees[va]), "got_fns": set(self.got_fns[va]),
            "all_c": set(self.callees[va]) | set(self.got_fns[va]),
            "callers": set(self.callers[va]), "plt": set(self.fde_plt[va]),
            "locs": list(self.fde_locs[va]), "vts": list(self.vt_slots.get(va, [])),
            "has_lock": any("lock" in m for m in mnems), "has_pmovmskb": "pmovmskb" in mnems,
            "has_cpuid": "cpuid" in mnems,
        }

    def ancestor_locs(self, va: int, max_hops: int = 4) -> list[str]:
        seen, q, out = {va: 0}, [(va, 0)], []
        while q:
            cur, d = q.pop(0)
            if d > 0 and self.fde_locs[cur]:
                out.extend(f"{p}:{ln}" for p, ln, _ in sorted(set(self.fde_locs[cur])))
            if d >= max_hops:
                continue
            nxt = list(self.callers[cur]) + list(self.lea_refs[cur])
            for _, _, _, _, rfs in self.vt_slots.get(cur, []):
                nxt.extend(rfs)
            for p in sorted(set(nxt)):
                if p not in seen:
                    seen[p] = d + 1
                    q.append((p, d + 1))
        return out

    def descendant_locs(self, va: int, max_hops: int = 2) -> list[str]:
        seen, q, out = {va: 0}, [(va, 0)], []
        while q:
            cur, d = q.pop(0)
            if d > 0 and self.fde_locs[cur]:
                out.extend(f"{p}:{ln}" for p, ln, _ in sorted(set(self.fde_locs[cur])))
            if d >= max_hops:
                continue
            for c in sorted(self.callees[cur] | self.got_fns[cur]):
                if c not in seen:
                    seen[c] = d + 1
                    q.append((c, d + 1))
        return out

    def decode_enum_table(self, va: int) -> list[str]:
        """Decode (len_tab, rel_off_tab) enum Debug::fmt string tables directly from .rodata."""
        f = self.disasm_features(va)
        leas = []
        for ins in f["insns"]:
            if ins.mnemonic == "lea" and "rip" in ins.op_str:
                m = RIP_RE.search(ins.op_str)
                if m:
                    leas.append(ins.address + ins.size + (1 if m.group(1) == "+" else -1) * int(m.group(2), 16))
        if len(leas) != 2:
            return []
        ltab, otab = leas
        out = []
        for i in range(6):
            ln = self.elf.read_u64(ltab + i * 8)
            ob = self.elf.read_va(otab + i * 4, 4)
            if not ln or ln > 64 or not ob:
                break
            sb = self.elf.read_va(otab + struct.unpack("<i", ob)[0], ln)
            if sb and all(32 <= c < 127 for c in sb):
                out.append(sb.decode("ascii"))
        return out


def classify_target(idx: BinaryIndex, va: int, v2_fam: str) -> dict[str, str]:
    f = idx.disasm_features(va)
    j, c, ac, plt, strs, vts, sz = f["joined"], f["callees"], f["all_c"], f["plt"], f["strs"], f["vts"], f["size"]
    anc, desc = idx.ancestor_locs(va, 4), idx.descendant_locs(va, 2)
    if any(p.startswith("src/") for p in desc):
        raise VerificationError(f"Unexpected game callee inside {va:#x}; audit required")

    def row(cls, sub, sym, cert, grade, rid, det, ov):
        return {
            "addr": f"0x{va:x}", "fde_size": str(sz), "v2_preclass_family": v2_fam,
            "preclass_overturned": "true" if ov else "false",
            "verdict": "resolved" if cls != "unknown" else "unknown",
            "proposed_cls": cls, "proposed_sub": sub, "concrete_symbol": sym,
            "inner_certainty": cert, "evidence_grade": grade, "src_gap": "-",
            "rule_id": rid, "evidence_detail": det,
        }

    # 1. ring Intel CPUID
    if f["has_cpuid"] and "0x756e6547" in j and "0x49656e69" in j and "0x6c65746e" in j and any("ring-" in p or "spin-" in p for p in anc):
        return row("na:other", "ring-cpuid", "ring_core_0_17_8_OPENSSL_cpuid_setup", "unique", "观测", "R_RING_CPUID",
                   f"cpuid+GenuineIntel;anc=spin/ring;{idx.xplat.count(b'OPENSSL_cpuid')}", True)

    # 2. libcxxabi Itanium C++ demangler
    if any(b == 0x9B7490 for b, *_ in vts) and "byte ptr [rdi + 0x20], 0" in j and ("byte ptr [rdi + 0x20], 1" in j or "byte ptr [rbx + 0x20], 1" in j) and UNWIND_RESUME in c:
        ft = {0: "hasRHSComponent", 8: "hasArray", 16: "hasFunction", 24: "getSyntaxNode", 64: "printLeft", 72: "printRight"}
        if vts[0][1] in ft:
            return row("na:other", "libcxxabi", f"itanium_demangle::ForwardTemplateReference::{ft[vts[0][1]]}", "unique", "观测",
                       "R_LIBCXXABI_FTR_VT", f"vt=0x9b7490+{vts[0][1]};cycle_guard(+0x20);_Unwind_Resume;ref=0x936540", True)
    if 0x930B60 in f["callers"] and "free" in plt and "0x1330" in j:
        return row("na:other", "libcxxabi", "itanium_demangle::ManglingParser::~ManglingParser", "unique", "观测",
                   "R_LIBCXXABI_DTOR", "caller=0x930b60(__cxa_demangle);plt=free;arena_off=0x1330", True)
    if 0x930000 <= va < 0x940000 and "byte ptr [rcx], 0x6e" in j and "add r9d, -0x30" in j and "cmp r9d, 9" in j:
        return row("na:other", "libcxxabi", "itanium_demangle::AbstractManglingParser::parseNumber", "unique", "观测",
                   "R_LIBCXXABI_PARSE_NUM", "band=0x93xxxx;neg='n'(0x6e);digit(-0x30,<=9);callers=0x9313a0/0x931f70", True)

    # 3. gdext / godot-core / godot-ffi overturns
    if {GD_VAR_COPY, GD_VAR_TYPE, GD_VAR_DROP}.issubset(c):
        return row("na:gdext-glue", "gdext-ffi", "alloc::vec::Vec::<u32>::spec_extend::<godot_core::builtin::Variant>", "partial", "观测",
                   "R_GDEXT_VAR_EXTEND", "callees=0x8a6800+0x8a7d10(type==0x18)+0x8aa2c0(variant_destroy)+0x461100;caller=0x44ce90", True)
    if sz == 43 and "movzx eax, word ptr [rip +" in j and any("std/src/sync/once.rs:226" in p for p in desc) and any("godot-core" in p for p in anc):
        return row("na:gdext-glue", "gdext-init", "<godot_core::meta::ClassId>::cached_u16_getter", "family-only", "观测",
                   "R_GDEXT_ONCELOCK_U16", f"43B OnceLock<u16>;once.rs:226;anc=godot-core;{idx.xplat.count(b'ClassId')}", True)
    if 0x8DB000 <= va < 0x8DC000 and any("std/src/sync/once.rs:226" in p for p in desc):
        return row("na:gdext-glue", "gdext-init", "godot_ffi::OnceLock::call_once_wrapper", "family-only", "观测",
                   "R_GDEXT_FFI_ONCELOCK", "band=0x8dbxxx(godot-ffi);callee=once.rs:226", True)
    if FMT_STRUCT in c and any("Vector2i" in s for s in strs):
        return row("na:gdext-glue", "gdext-fmt", "<godot_core::builtin::vectors::vector2i::Vector2i as core::fmt::Debug>::fmt", "unique", "观测",
                   "R_GDEXT_VEC2_FMT", f"rodata='Vector2i';0x923c40(DebugStruct);vt={vts[0][0]:#x}+24;{idx.xplat.count(b'Vector2i')}", True)
    if FMT_STRUCT in c and any(s.startswith("Vector2") and not s.startswith("Vector2i") for s in strs):
        return row("na:gdext-glue", "gdext-fmt", "<godot_core::builtin::vectors::vector2::Vector2 as core::fmt::Debug>::fmt", "unique", "观测",
                   "R_GDEXT_VEC2_FMT", f"rodata='Vector2';0x923c40(DebugStruct);vt={vts[0][0]:#x}+24;{idx.xplat.count(b'Vector2')}", True)
    if FMT_WRITE_STR in c and sz == 43 and any(b in (0x9B1E70, 0x9B20D8) for b, *_ in vts):
        et = idx.decode_enum_table(va)
        if "NullRawGd" in et and "WrongObjectType" in et:
            return row("na:gdext-glue", "gdext-fmt", "<&godot_core::meta::error::ErrorKind as core::fmt::Debug>::fmt", "partial", "观测",
                       "R_GDEXT_ENUM_FMT", f"rodata_table={et[:4]};vt={vts[0][0]:#x}+24;0x9245a0(write_str)", True)
    if any("NullRawGd" in s for s in strs) and FMT_PAD in c:
        return row("na:gdext-glue", "gdext-fmt", "<godot_core::meta::error::ErrorKind as core::fmt::Display>::fmt", "partial", "观测",
                   "R_GDEXT_ERR_FMT", "rodata='NullRawGd'/'WrongObjectType';callee=0x924da0(pad)", True)
    if 0x8C5840 in f["got_fns"] and FMT_PAD in c:
        return row("na:gdext-glue", "gdext-fmt", "<godot_core::meta::error::ConvertError as core::fmt::Debug>::fmt", "partial", "观测",
                   "R_GDEXT_ERR_FMT", "got_fn=0x8c5840(ErrorKind::fmt);callee=0x924da0(pad)", True)
    if 0x8C5000 <= va < 0x8C6000 and FMT_PAD in c and FMT_ALLOC in ac and "mov eax, 0x18" in j:
        return row("na:gdext-glue", "gdext-fmt", "godot_core::meta::error::CallError::fmt_helper", "family-only", "观测",
                   "R_GDEXT_ERR_FMT", "band=0x8c5xxx;VariantType::OBJECT(0x18);0x924da0+0x91ded0", True)
    if va == 0x8D63F0:
        # A 64-byte printable run crosses into a neighboring version string.
        # Check each actual &str operand, including its register length.
        ops = {i.address: (i.mnemonic, i.op_str) for i in f["insns"]}
        for pointer, length in ((0x8D6564, 0x8D654F), (0x8D6AC9, 0x8D6AD8)):
            mn, arg = ops[pointer]
            match = RIP_RE.search(arg)
            if not (mn == "lea" and arg.startswith("rcx, ") and match
                    and ops[length] == ("mov", "r8d, 2")):
                raise VerificationError(f"Bad pattern argument at {pointer:#x}")
            target = pointer + 7 + (1 if match[1] == "+" else -1) * int(match[2], 16)
            if idx.elf.read_va(target, 2) != b"::":
                raise VerificationError(f"Wrong path separator at {pointer:#x}")
        if idx.rel_ptr.get(0x9BBC90) != va or not {0x8D6070, 0x924790} <= ac:
            raise VerificationError("Missing strip_module_paths reference or pattern helper")
        return row("na:gdext-glue", "gdext-ffi", "godot_ffi::toolbox::strip_module_paths", "partial", "观测",
                   "R_GDEXT_STRIP_PATHS", "0x8d6564/0x8d6ac9: separator :: length=2; "
                   "0x9bbc90; see teamwork_gdext_near.py (Mac 0x52e720 and Linux type names)", True)
    if f["has_pmovmskb"] and "[rax + 0x4c0]" in j and any("godot-ffi/src/binding" in p for p in anc):
        return row("na:gdext-glue", "gdext-ffi", "<godot_ffi::string_cache::StringCache as core::ops::drop::Drop>::drop", "partial", "观测",
                   "R_GDEXT_STRING_CACHE_DROP", "godot_iface([rax+0x4c0])+pmovmskb+__rust_dealloc;anc=godot-ffi/single_threaded.rs:60", True)
    if FMT_ALLOC in c and 0x92ECF0 in f["got_fns"] and any("godot-core/src/meta/signature.rs" in p for p in anc):
        return row("na:gdext-glue", "gdext-fmt", "godot_core::meta::signature::format_arg_types", "family-only", "观测",
                   "R_GDEXT_SIG_FMT", "0x91ded0(alloc::fmt)+0x92ecf0(i64::fmt);caller=0x893b60('upcast_ref');anc=signature.rs:74", True)

    # 4. flate2 / miniz_oxide overturns
    if all(k in j for k in ("0x14ccc", "0x10e0", "0x28102", "0x10098")):
        return row("na:std-mono", "drop-glue", "core::ptr::drop_in_place::<alloc::boxed::Box<miniz_oxide::deflate::core::CompressorOxide>>", "unique", "观测",
                   "R_FLATE2_COMPRESSOR_DROP", f"exact_sizes=0x14ccc/0x10e0/0x28102/0x10098;{idx.xplat.count(b'CompressorOxide')}", True)
    if "0x10098" in j and RUST_ALLOC in c and "sub r11, 0x10000" in j:
        return row("na:other", "flate2-miniz", "miniz_oxide::deflate::core::CompressorOxide::new_boxed", "partial", "观测",
                   "R_FLATE2_COMPRESSOR_NEW", f"stack_probe(0x10000)+__rust_alloc(0x10098,8);{idx.xplat.count(b'CompressorOxide')}", True)
    if any("flate2-" in p for p in anc) and any("miniz_oxide-" in p and "inflate/stream.rs" in p for p in desc):
        return row("na:other", "flate2-miniz", "flate2::ffi::rust::Inflate::decompress", "unique", "观测",
                   "R_FLATE2_INFLATE", "anc=flate2/bufreader.rs:98;desc=miniz_oxide/inflate/stream.rs:318;paddq", True)

    # 5. bytes crate (bytes-1.6.1)
    bvt = {
        (0x974AD8, 0): "bytes::bytes::shared_clone", (0x974AF8, 24): "bytes::bytes::promotable_even_clone",
        (0x974AF8, 56): "bytes::bytes::promotable_odd_clone", (0x974AF8, 32): "bytes::bytes::promotable_even_to_vec",
        (0x974AF8, 64): "bytes::bytes::promotable_odd_to_vec", (0x974BF8, 24): "bytes::bytes::owned_clone",
    }
    if vts and (vts[0][0], vts[0][1]) in bvt:
        return row("na:other", "bytes", bvt[(vts[0][0], vts[0][1])], "unique", "观测", "R_BYTES_VTABLE",
                   f"bytes_vt={vts[0][0]:#x}+{vts[0][1]};{idx.xplat.count(b'promotable_even_clone')}", False)
    if 0x6BA000 <= va < 0x6BA470 and (("shr rbp, 5" in j and "and r15d, 0x1f" in j and RUST_ALLOC in c) or (0x6B9D60 in c and "memcpy" in plt)):
        sym = "bytes::bytes_mut::BytesMut::reserve_inner" if "shr rbp, 5" in j else "bytes::bytes_mut::BytesMut::put_slice"
        return row("na:other", "bytes", sym, "unique", "观测", "R_BYTES_MUT", f"bytes_mut;callees={sorted(hex(x) for x in c)}", False)

    # 6. reqwest / http / hyper / tokio / futures-channel
    if any("BuilderRequestStatusDecodeUpgrade" in s for s in strs) and FMT_WRITE_STR in c:
        return row("na:other", "http-reqwest-hyper", "<reqwest::error::Kind as core::fmt::Debug>::fmt", "unique", "观测",
                   "R_HTTP_REQWEST_FMT", "rodata='Builder'/'Request'/'Status';vt=0x9697d0+24;0x9245a0", True)
    if any(s.startswith("Port") for s in strs) and 0x922A10 in c:
        return row("na:other", "http-reqwest-hyper", "<http::uri::authority::Port<&str> as core::fmt::Debug>::fmt", "unique", "观测",
                   "R_HTTP_REQWEST_FMT", "rodata='Port';0x922a10(debug_tuple);vt=0x9707f0+24", True)
    if any("<unknown status code>" in s for s in strs) and FMT_PAD in c:
        return row("na:other", "http-reqwest-hyper", "<http::status::StatusCode as core::fmt::Display>::fmt", "unique", "观测",
                   "R_HTTP_REQWEST_FMT", f"rodata='<unknown status code>';0x924da0(pad);{idx.xplat.count(b'StatusCode')}", True)
    if any("/invalid status code" in s for s in strs) and FMT_PAD in c and "cmp edx, 0x2a" in j and "cmp edx, 0x2f" in j:
        return row("na:other", "http-reqwest-hyper", "<http::uri::path::PathAndQuery as core::fmt::Display>::fmt", "unique", "观测",
                   "R_HTTP_REQWEST_FMT", "rodata='/';'*'(0x2a)+'/'(0x2f);0x924da0(pad)", True)
    if any("runtime dropped the dispatch task" in s for s in strs):
        return row("na:other", "http-reqwest-hyper", "hyper::client::dispatch::Callback::send_when_dropped", "partial", "观测",
                   "R_HYPER_DISPATCH_ERR", "rodata='runtime dropped the dispatch task';0x907300(panicking)", True)
    if BYTES_MUT_DROP in c and "qword ptr [rbx + 0x80], 4" in j and "byte ptr [rbx + 0x135], 2" in j:
        return row("na:other", "http-reqwest-hyper", "hyper::proto::h1::role::conn_reset_drop", "family-only", "观测",
                   "R_HYPER_H1_DROP", "0x6ba390(BytesMut::drop);state_stores([rbx+0x80]=4,[rbx+0x135]=2)", True)
    if TOKIO_SET_CLOSED in c and f["has_lock"]:
        return row("na:other", "tokio-sync", "<tokio::sync::oneshot::Sender<T> as core::ops::drop::Drop>::drop", "partial", "观测",
                   "R_TOKIO_ONESHOT_DROP", f"0x69bb00(oneshot::State::set_closed)+lock_dec;{idx.xplat.count(b'oneshot')}", True)
    if TOKIO_CLOSE in c and f["has_lock"] and "call qword ptr [rax + 0x10]" in j:
        return row("na:other", "tokio-sync", "<tokio::sync::oneshot::Receiver<T> as core::ops::drop::Drop>::drop", "partial", "观测",
                   "R_TOKIO_ONESHOT_DROP", f"0x697380(oneshot::State::close)+waker(+0x10)+lock_dec;{idx.xplat.count(b'oneshot')}", True)
    if f["has_lock"] and "call qword ptr [rax + 0x18]" in j and "call qword ptr [rax + 8]" in j and "xchg byte ptr [" in j:
        return row("na:other", "tokio-sync", "<futures_channel::oneshot::Inner<T> as core::ops::drop::Drop>::drop_lock_tx_rx", "partial", "观测",
                   "R_FUTURES_ONESHOT_DROP", "atomic_xchg_spinlock+waker_vt(+0x18/+0x8)+lock_dec;futures-channel/oneshot.rs", True)
    if any(b in (0x962F48, 0x962F90, 0x9651E8, 0x971138, 0x964BA8, 0x964BC8) and off > 0 for b, off, *_ in vts):
        return row("na:other", "http-reqwest-hyper", f"tower_or_hyper_or_reqwest::trait_object_vt_+{vts[0][1]}", "family-only", "观测",
                   "R_NET_TRAIT_OBJ_VT", f"vt={vts[0][0]:#x}+{vts[0][1]}(non-drop);overturns drop_glue_unwind", True)

    # 7. neli
    if any("neli-" in p and "nl.rs:127" in p for p in desc):
        return row("na:other", "neli", "neli::nl::NlmsghdrIter::next_elem", "partial", "观测",
                   "R_NELI_NL_ITER", f"desc=neli-0.6.4/src/nl.rs:127;caller=0x819850;{idx.xplat.count(b'neli')}", True)

    # 8. clap_builder / anstream / strsim
    if any(b == 0x95F990 and off in (24, 32, 56) for b, off, *_ in vts):
        m = {24: "parse_ref", 32: "parse", 56: "clone"}[vts[0][1]]
        return row("na:other", "clap-anstream", f"<clap_builder::builder::value_parser::RangedI64ValueParser<u16> as TypedValueParser>::{m}",
                   "partial", "观测", "R_CLAP_VALUE_PARSER_VT", f"vt=0x95f990+{vts[0][1]}(sz=32);desc=clap_builder/ext.rs:104", True)
    if f["has_pmovmskb"] and f["has_lock"] and "lock cmpxchg qword ptr [r14]" in j and any("clap_builder-" in p for p in anc):
        return row("na:other", "clap-anstream", "clap_builder::util::any_value::AnyValue::downcast::<T>", "partial", "观测",
                   "R_CLAP_ANYVALUE_DOWNCAST", f"16B_TypeId_pcmpeqb+Arc_cmpxchg;anc=clap_builder/error.rs:32;{idx.xplat.count(b'AnyValue')}", True)
    if "isatty" in plt and 0x8852C0 in c and 0x861D40 in c:
        return row("na:other", "clap-anstream", "anstream::auto::AutoStream::new", "partial", "观测",
                   "R_ANSTREAM_AUTO", f"plt=isatty;0x8852c0+0x861d40;{idx.xplat.count(b'AutoStream')}", True)
    if va == 0x8600C0:
        # Error::print hands a Colorizer to this method. The Colorizer
        # selects stdout/stderr and passes its color policy to AutoStream.
        ops = {i.address: (i.mnemonic, i.op_str) for i in f["insns"]}
        expected = {
            0x8600CB: ("movzx", "ecx, byte ptr [rdi + 0x19]"),
            0x8600D2: ("mov", "ebp, 0x30200"),
            0x8600D9: ("cmp", "byte ptr [rdi + 0x18], 1"),
            0x860105: ("call", "0x862690"),
            0x860151: ("call", "0x862730"),
        }
        if (idx.rel_ptr.get(0x9BB8C8) != va or any(ops.get(pc) != op for pc, op in expected.items())
                or not {0x862690, 0x862730, 0x8856D0, 0x9112F0, 0x9106F0} <= c
                or not any("anstream-" in p for p in desc)):
            raise VerificationError("Colorizer::print stream or color selection changed")
        return row("na:other", "clap-anstream", "<clap_builder::output::fmt::Colorizer>::print",
                   "partial", "观测", "R_CLAP_COLORIZER_PRINT",
                   "Error::print via 0x9bb8c8; stream +24, color +25; AutoStream::new 0x862690/0x862730; "
                   "see clap_calls.py (Mac 0x4e5280, both writers and return values)", True)

    if va == 0x8656B0:
        # The Chain consumes the primary command once, then visits the aliases.
        # Jaro is called by both iterator specializations.
        ops = {i.address: (i.mnemonic, i.op_str) for i in f["insns"]}
        expected = {
            0x8656D2: ("mov", "qword ptr [rsi + 8], 0"),
            0x8656FC: ("call", "qword ptr [rip + 0x1598d6]"),
            0x865755: ("ucomisd", "xmm0, qword ptr [rip - 0x6c5ba5]"),
            0x86575D: ("ja", "0x865782"),
            0x865778: ("ucomisd", "xmm0, qword ptr [rip - 0x6c5bc8]"),
            0x865780: ("jbe", "0x865790"),
            0x8657B8: ("add", "rsi, 0x18"),
            0x8657C1: ("call", "0x884a40"),
        }
        if (any(ops.get(pc) != op for pc, op in expected.items())
                or idx.rel_ptr.get(0x9BEFD8) != 0x8852B0 or 0x884A40 not in c
                or idx.elf.read_va(0x19FBB8, 8) != struct.pack("<d", 0.7)
                or not any("strsim-0.11.1" in p for p in desc)):
            raise VerificationError("Missing primary command or alias fold")
        return row("na:std-mono", "spec-iter",
                   "core::iter::adapters::chain::Chain<Once<&str>, Map<Command::get_all_aliases>>::try_fold [clap did_you_mean]",
                   "partial", "观测", "R_CLAP_CHAIN_FOLD",
                   "Once cleared at 0x8656d2; 0x9befd8 -> strsim::jaro; > 0.7; 0x8657c1 -> 0x884a40; "
                   "see clap_calls.py (Mac 0x4c8e50, Linux cursor and tie checks)", False)
    if any(b == 0x9B0978 and off in (24, 40, 48) for b, off, *_ in vts) and any("clap_builder-" in p for p in anc):
        m = {24: "next", 40: "advance_by", 48: "nth"}[vts[0][1]]
        return row("na:other", "clap-anstream", f"<clap_builder::util::str_or_flat_iter as core::iter::Iterator>::{m}", "family-only", "观测",
                   "R_CLAP_ITER_VT", f"vt=0x9b0978+{vts[0][1]}(sz=16,al=8);anc=clap_builder/ext.rs:104", True)
    if "0x110000" in j and 0x8586C0 in c and "memcpy" in plt:
        return row("na:other", "clap-anstream", "clap_builder::internal_helper", "family-only", "观测",
                   "R_CLAP_CORE_HELPER", "Option<char>(0x110000)+0x8586c0(Arg_Vec_grow)+memcpy;overturns drop_glue_unwind", True)
    if 0x850000 <= va < 0x885000 and SORT_SQRT not in c and SORT_ORD_PANIC not in c and not (0x855000 <= va < 0x85B000 or 0x87D000 <= va < 0x87E000):
        cw = None
        if 0x858810 in c and 0x8585E0 in c and any("clap_builder-" in p for p in anc):
            cw = "dual_vec_push(0x858810+0x8585e0);anc=clap_builder/flat_map.rs:98"
        elif 0x8645C0 in c and RUST_ALLOC in c and "memcpy" in plt:
            cw = "alloc(0x10)+memcpy+0x8645c0;anc=clap_builder/command.rs:4172"
        elif any("a Display implementation returned" in s for s in strs) and "cmp r15b, 9" in j:
            cw = "rodata='false'+'a Display implementation returned';cmp r15b,9;anc=clap_builder/command.rs:4172"
        elif 0x884470 in c and 0x883DA0 in c and any("clap_builder-" in p for p in anc):
            cw = "0x884470+0x883da0;anc=clap_builder/arg.rs:4001"
        elif 0x865940 in c and RUST_ALLOC in c and "memcpy" in plt and any("clap_builder-" in p for p in anc):
            cw = "0x865940+__rust_alloc+memcpy;anc=clap_builder/parser.rs:1314"
        elif 0x865990 in c and 0x866290 in c and FMT_ALLOC in c:
            cw = "0x865990/0x866290(alloc/str.rs:154)+0x91ded0;anc=clap_builder/help_template.rs:872"
        elif "cmp dword ptr [rsi], 1" in j and "add rcx, 0x18" in j and any("clap_builder-" in p for p in anc):
            cw = "MatchedArg_lookup(stride=0x18);anc=clap_builder/parser/error.rs:32"
        elif "mov qword ptr [rdi + 0x20], 0" in j and "mov qword ptr [rdi + 0x40], 0" in j and RUST_DEALLOC in c and any("clap_builder-" in p for p in anc):
            cw = "MatchedArg_into_iter_setup;anc=clap_builder/parser/error.rs:32"
        elif "0x100003e00" in j and FMT_ALLOC in c and any("clap_builder-" in p for p in anc):
            cw = "whitespace_mask(0x100003e00)+0x91ded0;anc=clap_builder/help_template.rs:872"
        if cw:
            return row("na:other", "clap-anstream", "clap_builder::internal_helper", "family-only", "观测", "R_CLAP_CORE_HELPER", cw, True)

    # 9. tiny_http header parser
    if "0x100003e00" in j and 0x6E0990 in c and 0x91E2E0 in c and any("tiny_http-" in p for p in anc):
        return row("na:other", "tiny-http", "tiny_http::common::Header::from_bytes_helper", "family-only", "观测",
                   "R_TINY_HTTP_HEADER", "whitespace_mask(0x100003e00)+0x6e0990(utf8)+0x91e2e0(to_vec);anc=tiny_http/client.rs:140", True)

    # === GENUINE RUST STD / CORE / ALLOC / HASHBROWN (na:std-mono) ===

    # 10. Primitive integer Debug::fmt
    if "test eax, 0x2000000" in j and "test eax, 0x4000000" in j:
        for tri, (ty, cert) in INT_FMT_TRIPLES.items():
            if tri.issubset(c):
                if sz == 55 and 0x59B0A0 in f["callers"]:
                    return row("na:other", "http-reqwest-hyper", "<http::status::StatusCode as core::fmt::Debug>::fmt",
                               "unique", "观测", "R_HTTP_STATUS_DEBUG", f"StatusCode(u16)+flags(0x2000000/0x4000000)->{ty};caller=0x59b0a0", True)
                is_ref = j.startswith("mov rdi, qword ptr [rdi]")
                sym = f"<&{ty} as core::fmt::Debug>::fmt" if is_ref else f"<{ty} as core::fmt::Debug>::fmt"
                return row("na:std-mono", "std-fmt", sym, cert, "观测", "R_STD_FMT_INT_DEBUG",
                           f"flags(0x2000000/0x4000000)->{sorted(hex(x) for x in tri)};deref={is_ref};sz={sz}", False)

    # 11. DebugList (&[T]) and BTreeMap DebugMap
    if FMT_LIST in c and FMT_LIST_FIN in c and FMT_LIST_ENTRY in f["got_fns"]:
        return row("na:std-mono", "std-fmt", "<&[T] as core::fmt::Debug>::fmt", "partial", "观测", "R_STD_FMT_DEBUG_LIST",
                   f"0x9229d0(debug_list)+0x921e40(entry)+0x921fa0(finish);vt={vts[0][0]:#x}+{vts[0][1]}" if vts else "debug_list", False)
    if FMT_MAP in c and FMT_MAP_FIN in c and any("btree/navigate.rs" in p for p in desc):
        return row("na:std-mono", "std-fmt", "<alloc::collections::btree::map::BTreeMap<K, V> as core::fmt::Debug>::fmt",
                   "partial", "观测", "R_STD_BTREE_DEBUG", "0x924520(debug_map)+0x9222f0(finish)+btree/navigate.rs:534", False)

    # 12. io::Write::write_all, fmt::Write Adapters, DisplayBuffer, String::write_char/write_str, i64::to_string
    if any("library/std/src/io/mod.rs:1863" in f"{p}:{l}" for p, l, _ in f["locs"]):
        return row("na:std-mono", "std-io", "std::io::Write::write_all::<W>", "partial", "观测", "R_STD_IO_WRITE_ALL",
                   "direct_loc=library/std/src/io/mod.rs:1863;EINTR(0x23/0x400000000)", False)
    if "cmp esi, 0x80" in j and "cmp esi, 0x800" in j and ("cmp esi, 0xffff" in j or "cmp esi, 0x10000" in j) and any(o == 32 for _, o, *_ in vts):
        vsz = vts[0][2]
        if any("core/src/net/display_buffer.rs" in p for p in anc):
            n = 65 if vsz == 72 else 16
            return row("na:std-mono", "std-fmt", f"<core::net::display_buffer::DisplayBuffer<{n}> as core::fmt::Write>::write_char",
                       "unique", "观测", "R_STD_DISPLAY_BUF", f"vt={vts[0][0]:#x}+32(sz={vsz});utf8+memcpy;{idx.xplat.count(b'DisplayBuffer')}", False)
        if vsz == 24 and 0x826CA0 in c:
            return row("na:std-mono", "std-fmt", "<alloc::string::String as core::fmt::Write>::write_char",
                       "unique", "观测", "R_STD_FMT_WRITE_CHAR", f"vt={vts[0][0]:#x}+32(sz=24);utf8+0x826ca0(Vec::reserve)", False)
        if any("std/src/io/mod.rs:1863" in p or "stdio.rs:1092" in p or "linewritershim.rs:278" in p for p in desc):
            return row("na:std-mono", "std-io", "<std::io::Write::write_fmt::Adapter<W> as core::fmt::Write>::write_char",
                       "partial", "观测", "R_STD_IO_ADAPTER_FMT", f"vt={vts[0][0]:#x}+32(sz={vsz});utf8;desc=std/io", False)
    if any(o == 24 and vsz == 16 for _, o, vsz, *_ in vts) and any("std/src/io/mod.rs:1863" in p or "stdio.rs:1092" in p or "linewritershim.rs:278" in p for p in desc):
        return row("na:std-mono", "std-io", "<std::io::Write::write_fmt::Adapter<W> as core::fmt::Write>::write_str",
                   "partial", "观测", "R_STD_IO_ADAPTER_FMT", f"vt={vts[0][0]:#x}+24(sz=16);desc=std/io", False)
    if any(o == 24 and vsz == 24 for _, o, vsz, *_ in vts) and "memcpy" in plt and 0x826CA0 in c:
        return row("na:std-mono", "std-fmt", "<alloc::string::String as core::fmt::Write>::write_str",
                   "unique", "观测", "R_STD_FMT_WRITE_STR", f"vt={vts[0][0]:#x}+24(sz=24);memcpy+0x826ca0", False)
    if 0x9246A0 in c and "mov edi, 0x13" in j and "mov ebp, 0x14" in j:
        return row("na:std-mono", "std-fmt", "<i64 as alloc::string::ToString>::to_string", "unique", "观测",
                   "R_STD_I64_TO_STRING", "0x9246a0(fmt::num)+alloc(0x13/0x14)+memcpy", False)

    # 13. hashbrown
    if f["has_pmovmskb"] and HB_CAP_OVF in c and HB_ALLOC_ERR in c and "memset" in plt and "memmove" in plt:
        return row("na:std-mono", "hashbrown", "hashbrown::raw::RawTableInner::reserve_rehash_inner", "partial", "观测",
                   "R_HASHBROWN_REHASH", f"pmovmskb+0x91ad40(hashbrown/mod.rs:37)+0x91ad70+memset+memmove;{idx.xplat.count(b'reserve_rehash')}", False)
    if f["has_pmovmskb"] and "tzcnt" in f["mnems"] and RUST_DEALLOC in ac and 0x7A2BE0 not in ac:
        return row("na:std-mono", "hashbrown", "hashbrown::raw::RawTable<T>::drop_elements", "partial", "观测",
                   "R_HASHBROWN_DROP", f"pmovmskb+tzcnt+__rust_dealloc;{idx.xplat.count(b'RawTable')}", v2_fam != "hashbrown")
    if RUST_DEALLOC in c and "mov edx, 0x10" in j and "sub rdi, rax" in j and ("and rax, 0xfffffffffffffff0" in j or "add rdi, -0x10" in j) and sz <= 64:
        return row("na:std-mono", "hashbrown", "hashbrown::raw::RawTableInner::free_buckets", "partial", "观测",
                   "R_HASHBROWN_FREE_BUCKETS", f"align16_bucket_offset+__rust_dealloc;sz={sz}", False)
    if "cmp r15, -1" in j and any(x in (0x8C6D70, 0x8C8350) for x in f["callers"]):
        return row("na:std-mono", "hashbrown", "hashbrown::raw::RawTableInner::rehash_in_place_helper", "partial", "观测",
                   "R_HASHBROWN_REHASH_HELPER", "callers=0x8c6d70/0x8c8350(reserve_rehash_inner);empty_mask(-1)", False)

    # 14. core::slice::sort
    if SORT_SQRT in c:
        return row("na:std-mono", "slice-sort", "core::slice::sort::stable::drift::sort_main::<T, F>", "partial", "观测",
                   "R_SLICE_SORT_DRIFT", f"0x927610(sqrt_approx)+memcpy/memcmp;{idx.xplat.count(b'driftsort')}", False)
    if SORT_ORD_PANIC in c:
        sym = "core::slice::sort::stable::quicksort::quicksort::<T, F>" if "memcpy" in plt else "core::slice::sort::shared::smallsort::small_sort_general::<T, F>"
        return row("na:std-mono", "slice-sort", sym, "partial", "观测", "R_SLICE_SORT_QSORT",
                   f"0x9275f0(smallsort.rs:860);plt={sorted(plt)};{idx.xplat.count(b'smallsort')}", False)
    if any(SORT_SQRT in idx.callees[x] for x in c) and RAWVEC_ERR in c and RUST_ALLOC in c:
        return row("na:std-mono", "slice-sort", "core::slice::sort::stable::drift::sort::<T, F>", "partial", "观测",
                   "R_SLICE_SORT_ENTRY", f"scratch_alloc+driftsort_main;{idx.xplat.count(b'driftsort')}", False)
    if any(SORT_ORD_PANIC in idx.callees[x] for x in f["callers"]) and "memcmp" in plt and not c:
        return row("na:std-mono", "slice-sort", "core::slice::sort::shared::pivot_or_partition_in_blocks::<T, F>", "partial", "观测",
                   "R_SLICE_SORT_PARTITION", "caller=quicksort(0x9275f0);plt=memcmp;leaf_partition", False)
    if not c and not plt and "shr rax, 1" in j and "lea r8, [rcx*2 + 1]" in j and "adc r8, 0" in j:
        return row("na:std-mono", "slice-sort", "core::slice::sort::shared::smallsort::heapsort::<u32>", "partial", "观测",
                   "R_SLICE_SORT_HEAPSORT", f"leaf_heapsort(2*i+1,4B_u32,adc);{idx.xplat.count(b'heapsort')}", False)
    if not c and not plt and any("core/src/slice/sort/stable/quicksort.rs" in p for p in anc):
        return row("na:std-mono", "slice-sort", "core::slice::sort::shared::smallsort::small_sort_fallback::<T, F>", "partial", "观测",
                   "R_SLICE_SORT_SMALL", "leaf_smallsort;caller=0x817870(quicksort.rs:71)", False)
    if not c and not plt and ((0x6C6A80 in f["callers"] and "add rdx, 0x18" in j) or (0x8BDA70 in f["callers"] and "shl rsi, 4" in j and "add rax, 0x10" in j)):
        st = 24 if 0x6C6A80 in f["callers"] else 16
        return row("na:std-mono", "slice-sort", f"core::slice::sort::shared::smallsort::insertion_sort_shift_left::<[u8; {st}]>",
                   "partial", "观测", "R_SLICE_SORT_INSERTION", f"leaf_insertion_sort(stride={st}B);driftsort_caller", False)

    # 15. core utilities
    if not c and not plt and "mov ax, 0xfffe" in j and "rol ax, cl" in j and "tzcnt" in f["mnems"]:
        return row("na:std-mono", "std-core", "core::str::pattern::TwoWaySearcher::next", "unique", "观测",
                   "R_CORE_TWOWAY", f"TwoWaySearcher(0xfffe_rol+tzcnt);{idx.xplat.count(b'TwoWaySearcher')}", False)
    if not c and not plt and f["has_pmovmskb"] and "pminub" in f["mnems"] and "por" in f["mnems"] and any(s == " " * 16 for s in strs):
        return row("na:std-mono", "std-core", "core::slice::<impl [u8]>::eq_ignore_ascii_case", "unique", "观测",
                   "R_CORE_EQ_ASCII_CI", f"SSE2_ascii_ci(paddb+pminub+pand+por+0x20x16);{idx.xplat.count(b'eq_ignore_ascii_case')}", False)
    if MEMCHR_ALN in c and any(o == 120 for _, o, *_ in vts):
        return row("na:std-mono", "std-core", "core::slice::memchr::memchr_iter_or_bufread_read_until", "family-only", "观测",
                   "R_CORE_MEMCHR", f"0x926000(memchr_aligned);vt={vts[0][0]:#x}+120", False)
    if not c and not plt and "add qword ptr [rdi + 0x30], rdx" in j and "mov r9, qword ptr [rdi + 0x40]" in j and "mov r8d, 8" in j:
        return row("na:std-mono", "std-core", "<core::hash::sip::Hasher<core::hash::sip::Sip13Rounds> as core::hash::Hasher>::write",
                   "unique", "观测", "R_CORE_SIPHASH", "SipHash_write(len=[rdi+0x30],ntail=[rdi+0x40],8B);anc=string_cache.rs:36", False)
    if not c and not plt and "mov rax, qword ptr [rdi + 0x18]" in j and "lea rdx, [rax + rsi*4 + 4]" in j and any("miniz_oxide-" in p for p in anc):
        return row("na:std-mono", "std-core", "<core::iter::adapters::zip::Zip<A, B> as core::iter::Iterator>::nth",
                   "partial", "观测", "R_CORE_ZIP_NTH", "leaf_Zip::nth(4B+1B);anc=miniz_oxide/deflate/core.rs:883", True)
    if any(b == 0x9698D8 and o in (40, 48) for b, o, *_ in vts) and 0x6694B0 in ac:
        return row("na:std-mono", "std-core", f"<core::slice::iter::Iter<T> as core::iter::Iterator>::{'advance_by' if vts[0][1] == 40 else 'nth'}",
                   "partial", "观测", "R_CORE_ITER_VT", f"vt=0x9698d8+{vts[0][1]}(sz=32);0x6694b0(Iter::next)", False)

    # 16. std::sync / std::thread / std::thread::local
    if FUTEX_WAKE in c and "xchg dword ptr" in j and "cmp eax, 2" in j:
        if "dec dword ptr [rdi + 0xc]" in j:
            return row("na:std-mono", "std-sync", "<std::sync::reentrant_lock::ReentrantLockGuard<T> as core::ops::drop::Drop>::drop",
                       "partial", "观测", "R_STD_REENTRANT_DROP", f"dec[rdi+0xc]+xchg+0x8f5db0;{idx.xplat.count(b'ReentrantLockGuard')}", False)
        if STD_PANICKING in c:
            return row("na:std-mono", "std-sync", "core::ptr::drop_in_place::<std::sync::poison::mutex::MutexGuard<T>>",
                       "partial", "观测", "R_STD_MUTEX_DROP", "xchg+cmp2+0x8f5db0(futex)+0x907300(panicking)", False)
    if f["has_lock"] and "lock bts qword ptr [rdi + 0x80], 0" in j and SCHED_YIELD in ac:
        return row("na:std-mono", "std-sync", "std::sync::mpmc::list::Channel<T>::disconnect_or_drop", "partial", "观测",
                   "R_STD_MPMC_CHANNEL", "lock_bts([rdi+0x80],0)+0x907030(sched_yield)+__rust_dealloc", False)
    if any("RUST_MIN_STACK" in s for s in strs) and 0x9056B0 in c and 0x907040 in c:
        return row("na:std-mono", "std-sync", "std::thread::Builder::spawn_unchecked_::<F, T>", "partial", "观测",
                   "R_STD_THREAD_SPAWN", f"rodata='RUST_MIN_STACK';0x9056b0+0x907040;{idx.xplat.count(b'spawn_unchecked')}", False)
    if (0x4B0B40 in c or 0x6D4550 in c or 0x672AF0 in c) and PANIC_CLEANUP in c and ", 2" in j and "cmp al, 1" in j:
        return row("na:std-mono", "std-tls", "std::sys::thread_local::native::lazy::destroy_value::<T>", "partial", "观测",
                   "R_STD_TLS_DESTROY", f"tls_state(1->2)+refdec+tls_panic;{idx.xplat.count(b'destroy_value')}", v2_fam == "bytes_alloc_collections")
    if TLS_REG in c and "byte ptr [rax + 0x10], 1" in j:
        return row("na:std-mono", "std-tls", "std::sys::thread_local::native::lazy::Storage::<T>::initialize", "partial", "观测",
                   "R_STD_TLS_INIT", "0x908ba0(__cxa_thread_atexit_impl);tls_state(1)", False)
    if LOCAL_KEY in c and sz <= 40:
        return row("na:std-mono", "std-tls", "std::thread::local::LocalKey::<T>::try_with_wrapper", "partial", "观测",
                   "R_STD_LOCAL_KEY", "34B stack_copy+0x8fe280(std/thread/local.rs:486)", False)

    # 17. std::io::error::repr_bitpacked::Repr::drop
    if all(k in j for k in ("and eax, 3", "lea ecx, [rax - 2]", "cmp ecx, 2", "lea rbx, [rdi - 1]")) and RUST_DEALLOC in c and UNWIND_RESUME in c:
        return row("na:std-mono", "std-io", "<std::io::error::repr_bitpacked::Repr as core::ops::drop::Drop>::drop", "unique", "观测",
                   "R_STD_IO_ERR_DROP", f"bitpacked_2bit_tag([rdi-1])+__rust_dealloc+_Unwind_Resume;sz={sz};{idx.xplat.count(b'repr_bitpacked')}", False)

    # 18. alloc::raw_vec / Vec / VecDeque / Drain / Splice / String::from / BTreeMap::drop
    if {RUST_REALLOC, RUST_ALLOC, RUST_NO_ALLOC}.issubset(c):
        return row("na:std-mono", "std-alloc", "alloc::raw_vec::RawVecInner::finish_grow", "partial", "观测",
                   "R_ALLOC_RAWVEC_GROW", "__rust_realloc+__rust_alloc+__rust_no_alloc_shim", False)
    if RAWVEC_ERR in c and any(RUST_REALLOC in idx.callees[x] for x in c):
        return row("na:std-mono", "std-alloc", "alloc::raw_vec::RawVecInner::grow_amortized", "partial", "观测",
                   "R_ALLOC_RAWVEC_GROW", "0x91dd8c(raw_vec/mod.rs:28)+finish_grow(__rust_realloc)", False)
    if "memmove" in plt and "memcpy" in plt and (0x5A4490 in c or 0x5A4500 in c):
        return row("na:std-mono", "std-alloc", "alloc::collections::vec_deque::VecDeque<T>::handle_capacity_increase", "partial", "观测",
                   "R_ALLOC_VECDEQUE_GROW", f"callees={sorted(hex(x) for x in c)}+memmove+memcpy", False)
    if "memmove" in plt and not c and ("qword ptr [rbx + 0x10]" in j or "qword ptr [r14 + 0x10]" in j):
        return row("na:std-mono", "std-alloc", "<alloc::vec::drain::Drain<T> as core::ops::drop::Drop>::drop", "partial", "观测",
                   "R_ALLOC_DRAIN_DROP", "plt=memmove;vec_len_update([base+0x10])", False)
    if "memmove" in plt and "0xaaaaaaaaaaaaaaab" in j and RUST_DEALLOC in ac:
        return row("na:std-mono", "std-alloc", "<alloc::vec::drain::Drain<alloc::string::String> as core::ops::drop::Drop>::drop", "partial", "观测",
                   "R_ALLOC_DRAIN_DROP", "24B_div(0xaaaaaaaaaaaaaaab)+__rust_dealloc+memmove;caller=0x3c0d00(slice/index.rs:1020)", False)
    if "memmove" in plt and "memcpy" in plt and {RAWVEC_ERR, RUST_ALLOC, RUST_DEALLOC}.issubset(c) and any("core/src/slice/index.rs" in p for p in anc):
        return row("na:std-mono", "std-alloc", "<alloc::vec::splice::Splice<I> as core::ops::drop::Drop>::drop", "partial", "观测",
                   "R_ALLOC_SPLICE_DROP", "memmove+memcpy+__rust_alloc+__rust_dealloc+0x91dd8c;slice/index.rs:1020", False)
    if RAWVEC_ERR in c and RUST_ALLOC in c and "memcpy" in plt and sz == 126:
        return row("na:std-mono", "std-alloc", "<alloc::string::String as core::clone::Clone>::clone", "unique", "观测",
                   "R_ALLOC_STRING_CLONE", "126B __rust_alloc(len,1)+memcpy+0x91dd8c", False)
    if 0x858A50 in c and "memcpy" in plt and RUST_DEALLOC in c and "qword ptr [rsp + 8], 1" in j:
        sym = "core::option::Option::<&str>::map::<alloc::string::String>" if "0x8000000000000000" in j else "<alloc::string::String as core::convert::From<&str>>::from"
        return row("na:std-mono", "std-alloc", sym, "partial", "观测", "R_ALLOC_STRING_FROM",
                   "empty_String_init{0,1,0}+0x858a50(RawVec::reserve)+memcpy;overturns drop_glue_unwind", True)
    if 0x8586C0 in c and "imul rdi, r15, 0x228" in j and "memcpy" in plt:
        return row("na:std-mono", "std-alloc", "alloc::vec::Vec::<clap_builder::Arg>::push", "partial", "观测",
                   "R_ALLOC_VEC_PUSH", "0x8586c0(RawVec::grow)+imul_0x228+memcpy;overturns drop_glue_unwind", True)
    if RAWVEC_ERR in c and RUST_ALLOC in c and "0x5555555555555550" in j:
        return row("na:std-mono", "std-alloc", "alloc::vec::spec_from_iter_nested::SpecFromIterNested::from_iter", "family-only", "观测",
                   "R_ALLOC_VEC_FROM_ITER", "max_cap(0x5555555555555550)+__rust_alloc+0x91dd8c", v2_fam == "drop_glue_unwind")
    if any("btree/navigate.rs" in p for p in desc) and RUST_DEALLOC in ac:
        return row("na:std-mono", "drop-glue", "core::ptr::drop_in_place::<alloc::collections::btree::map::BTreeMap<K, V>>",
                   "partial", "观测", "R_STD_BTREE_DROP", "0x52bb90(btree/navigate.rs:600)+__rust_dealloc", False)

    # 19. Verified drop_in_place / Arc::drop_slow / mpmc Block / Bytes / Box<dyn> drop glue
    if GD_VAR_DROP in f["got_fns"] and RUST_DEALLOC in c and "lea r12, [rdi + 0x18]" in j:
        return row("na:std-mono", "drop-glue", "core::ptr::drop_in_place::<alloc::vec::Vec<godot_core::builtin::Variant>>",
                   "unique", "观测", "R_DROP_VEC_VARIANT", "stride=0x18+got_fn=0x8aa2c0(variant_destroy)+__rust_dealloc", False)
    if "mov esi, 0x280" in j and "mov edx, 0x80" in j and RUST_DEALLOC in c and (0x401CC0 in c or 0x6D2FC0 in c):
        return row("na:std-mono", "drop-glue", "core::ptr::drop_in_place::<std::sync::mpmc::array::Channel<T>>",
                   "partial", "观测", "R_DROP_MPMC_ARRAY", "dealloc(0x280,align=0x80)+waker_drops(+0x108,+0x148)+__rust_dealloc", False)
    if any("regex-automata-" in p for p in anc) and (RUST_DEALLOC in ac or 0x401EB0 in c or 0x5015F0 in c):
        return row("na:std-mono", "drop-glue", "core::ptr::drop_in_place::<regex_automata::meta::regex::Cache_or_subcache>",
                   "family-only", "观测", "R_DROP_REGEX_CACHE", f"anc=regex-automata/pool.rs;callees={sorted(hex(x) for x in ac)[:5]}",
                   v2_fam in ("hashbrown", "bytes_alloc_collections"))
    if THREAD_DROP in c and f["has_lock"] and RUST_DEALLOC in c:
        return row("na:std-mono", "drop-glue", "alloc::sync::Arc::<std::thread::Inner_or_Packet>::drop_slow",
                   "partial", "观测", "R_DROP_ARC_THREAD", "lock_dec+0x904590(Thread::Inner)+__rust_dealloc", False)
    if f["has_lock"] and "lock dec qword ptr [rbx + 8]" in j and RUST_DEALLOC in c:
        return row("na:std-mono", "drop-glue", "alloc::sync::Arc::<T>::drop_slow", "partial", "观测",
                   "R_DROP_ARC_SLOW", "lock_dec([rbx+8])+__rust_dealloc;ArcInner_weak_drop", False)
    if (ac or "close" in plt) and ac.issubset(DROP_HELPERS) and (
        RUST_DEALLOC in ac or UNWIND_RESUME in ac or "close" in plt or 0x3C9950 in ac or 0x81B460 in ac or 0x618910 in ac
    ):
        det = f"pure_drop_callees={sorted(hex(x) for x in ac)[:6]};plt={sorted(plt)};{idx.xplat.count(b'drop_in_place')}"
        if "call qword ptr [rax + 0x18]" in j and RUST_DEALLOC not in ac:
            return row("na:std-mono", "drop-glue", "core::ptr::drop_in_place::<bytes::bytes::Bytes_or_container>", "family-only", "观测", "R_DROP_BYTES_GLUE", det, False)
        if "call rax" in j and RUST_DEALLOC in ac and "+ 0x10]" in j:
            return row("na:std-mono", "drop-glue", "core::ptr::drop_in_place::<alloc::boxed::Box<dyn_T>_or_container>", "family-only", "观测", "R_DROP_BOX_DYN_GLUE", det, False)
        if "close" in plt and 0x6D5F60 in ac:
            return row("na:std-mono", "drop-glue", "core::ptr::drop_in_place::<tiny_http_or_std_io_TcpStream_container>", "family-only", "观测", "R_DROP_FD_GLUE", det, False)
        return row("na:std-mono", "drop-glue", "core::ptr::drop_in_place::<T>", "family-only", "观测", "R_DROP_GENERIC_GLUE", det, False)

    return row("unknown", "unknown", "-", "unproven", "推断", "R_UNKNOWN",
               f"no_formal_rule;callees={sorted(hex(x) for x in ac)[:5]};plt={sorted(plt)}", False)


def validate_rows(idx: BinaryIndex, rows: list[dict[str, str]]) -> None:
    if len(rows) != len(PINNED_336):
        raise VerificationError(f"Expected {len(PINNED_336)} rows, got {len(rows)}")
    if [int(r["addr"], 16) for r in rows] != [a for a, _ in PINNED_336]:
        raise VerificationError("Address set/order mismatch vs pinned 336 targets")
    for r in rows:
        va = int(r["addr"], 16)
        if (r["verdict"] not in VALID_VERDICTS or r["proposed_cls"] not in VALID_CLS
                or r["inner_certainty"] not in VALID_CERT or r["evidence_grade"] not in VALID_GRADES
                or r["preclass_overturned"] not in ("true", "false")):
            raise VerificationError(f"{va:#x}: invalid enum field")
        if r["verdict"] == "resolved" and (r["proposed_cls"] == "unknown" or r["evidence_grade"] != "观测" or r["inner_certainty"] == "unproven"):
            raise VerificationError(f"{va:#x}: invalid resolved invariant (non-Unicorn static proofs must be 观测)")
        if r["verdict"] == "unknown" and (r["proposed_cls"] != "unknown" or r["inner_certainty"] != "unproven" or r["evidence_grade"] not in ("推断", "未知")):
            raise VerificationError(f"{va:#x}: invalid unknown invariant")
        live = classify_target(idx, va, TARGET_V2_FAM[va])
        for col in HEADER:
            if r[col] != live[col]:
                raise VerificationError(f"{va:#x} col {col!r} mismatch: tsv={r[col]!r} != live={live[col]!r}")


def run_negative_tests(idx: BinaryIndex, rows: list[dict[str, str]]) -> None:
    by_a = {int(r["addr"], 16): i for i, r in enumerate(rows)}

    def expect_fail(name: str, mut: list[dict[str, str]]) -> None:
        try:
            validate_rows(idx, mut)
        except VerificationError:
            return
        raise VerificationError(f"Negative test {name!r} unexpectedly PASSED")

    # 1. Symbol swap
    m = [dict(r) for r in rows]
    a, b = by_a[0x646530], by_a[0x3D0C00]
    m[a]["concrete_symbol"], m[b]["concrete_symbol"] = m[b]["concrete_symbol"], m[a]["concrete_symbol"]
    expect_fail("symbol_swap", m)
    # 2. Evidence swap
    m = [dict(r) for r in rows]
    a, b = by_a[0x4609C0], by_a[0x4878E0]
    m[a]["evidence_detail"], m[b]["evidence_detail"] = m[b]["evidence_detail"], m[a]["evidence_detail"]
    expect_fail("evidence_swap", m)
    # 3. False-family injection
    m = [dict(r) for r in rows]
    m[by_a[0x9374F0]]["proposed_cls"] = "na:std-mono"
    expect_fail("false_family_cls", m)
    # 4. False-unique injection on family-only generic drop glue
    m = [dict(r) for r in rows]
    m[by_a[0x3B8890]]["inner_certainty"] = "unique"
    expect_fail("false_unique_certainty", m)
    # 5. Out-of-scope substitution
    m = [dict(r) for r in rows]
    m[by_a[0x3B8890]]["addr"] = "0x3a22f0"
    expect_fail("out_of_scope_substitution", m)
    # 6. Overturn flag flip
    m = [dict(r) for r in rows]
    m[by_a[0x3D03B0]]["preclass_overturned"] = "false"
    expect_fail("overturn_flag_flip", m)
    # 7. Grade upgrade (观测 -> 逐位) without Unicorn/bit-exact proof
    m = [dict(r) for r in rows]
    m[by_a[0x646530]]["evidence_grade"] = "逐位"
    expect_fail("grade_upgrade", m)
    # 8. A similarity callee does not identify the parent iterator.
    m = [dict(r) for r in rows]
    m[by_a[0x8656B0]]["concrete_symbol"] = "clap_builder::parser::features::suggestions::did_you_mean_score"
    expect_fail("alias_chain_labeled_as_score", m)


def print_summary(rows: list[dict[str, str]]) -> None:
    print(f"Total={len(rows)} | verdict={dict(Counter(r['verdict'] for r in rows))} | cls={dict(Counter(r['proposed_cls'] for r in rows))}")
    print(f"  certainty={dict(Counter(r['inner_certainty'] for r in rows))} | grade={dict(Counter(r['evidence_grade'] for r in rows))} "
          f"| overturned={sum(r['preclass_overturned'] == 'true' for r in rows)} | src_gap={sum(r['src_gap'] != '-' for r in rows)}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Campaign v3 Task E_ruststd (336 FDEs) binary verifier")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    if not args.write and not args.check:
        args.check = True
    idx = BinaryIndex(find_reference_dir())
    if args.write:
        rows = [classify_target(idx, va, FAM[c]) for va, c in PINNED_336]
        validate_rows(idx, rows)
        with TSV_PATH.open("w", encoding="utf-8", newline="\n") as f:
            w = csv.DictWriter(f, fieldnames=HEADER, delimiter="\t", lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        print(f"Wrote {len(rows)} rows to {TSV_PATH}")
        print_summary(rows)
    if args.check:
        with TSV_PATH.open("r", encoding="utf-8", newline="") as f:
            rdr = csv.DictReader(f, delimiter="\t")
            if rdr.fieldnames != HEADER:
                raise VerificationError(f"Header mismatch: {rdr.fieldnames}")
            rows = list(rdr)
        validate_rows(idx, rows)
        run_negative_tests(idx, rows)
        print(f"PASS: verified {len(rows)} rows + 8 negative counterexample tests (python -O safe)")
        print_summary(rows)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VerificationError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
