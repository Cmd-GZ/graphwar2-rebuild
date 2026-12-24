#!/usr/bin/env python3
"""Audit 194 / Group 4: 33 Linux `real-missing` drop-glue, MutexGuard, and vtable-shim rows.

Assigned 33 rows (zero reliance on `re/fixtures/triage_248_audit.tsv`):
  * 2 vtable shims (`#076`, `#118`) -> `na:other` / `vtable-shim`
  * 12 std futex-Mutex guard drops (`#028,030,054,077,078,080,082,135,141,143,231,236`) -> `na:std-mono` / `mutex-guard-drop`
  * 19 compiler drop-glues & std `Drop::drop` monomorphizations (`#008,043,045,062,079,081,083,085,121,122,129,211,217,229,233,234,235,244,245`)

`--write` regenerates `re/fixtures/audit194_g4_dropmutex.tsv`; `--check` independently re-verifies
every binary assertion against the original 2.0.60 binaries (Linux x86-64, Windows x64, Android arm64,
macOS universal x86_64 + arm64) and verifies exact byte equality with the committed TSV.
"""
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

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
TSV = REPO / "re/fixtures/audit194_g4_dropmutex.tsv"
sys.path.insert(0, str(HERE))

HEADER = (
    "idx\taddr\tverdict\tproposed_cls\tproposed_sub\tconcrete_symbol\t"
    "owner_or_caller\tevidence_grade\tevidence_detail\tunresolved_reason"
)
SHA_LINUX = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
ASSIGNED = dict(zip(
    "008,028,030,043,045,054,062,076,077,078,079,080,081,082,083,085,118,121,122,129,135,141,143,211,217,229,231,233,234,235,236,244,245".split(","),
    [int(x, 16) for x in (
        "0x3b8a90,0x3c75e0,0x3c7b90,0x3cc980,0x3ccb50,0x400be0,0x43d120,0x45df60,"
        "0x45e530,0x45e580,0x45eb10,0x45eba0,0x45ee00,0x45ef10,0x45f160,0x45fd30,"
        "0x47b190,0x47b5e0,0x47b670,0x47bd70,0x47cda0,0x47d130,0x47d4d0,0x4da5d0,"
        "0x5010f0,0x520500,0x520af0,0x520db0,0x520fe0,0x521320,0x521340,0x527ee0,0x527f00"
    ).split(",")],
))


def find_ref() -> Path:
    cands = []
    if os.environ.get("GW2_REFERENCE"):
        cands.append(Path(os.environ["GW2_REFERENCE"]))
    cands.append(REPO / ".reference")
    try:
        common = subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", "--git-common-dir"],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ).stdout.strip()
        if common:
            gdir = Path(common) if os.path.isabs(common) else (REPO / common)
            cands.append(gdir.resolve().parent / ".reference")
    except OSError:
        pass
    for c in cands:
        if (c / "game/libgraphwarrust.so").exists():
            return c
    raise SystemExit("cannot find .reference/game/libgraphwarrust.so (set GW2_REFERENCE)")


REF = find_ref()

from capstone import Cs, CS_ARCH_X86, CS_MODE_64, CS_GRP_CALL, CS_GRP_JUMP  # noqa: E402
from capstone.x86 import X86_OP_IMM, X86_OP_MEM  # noqa: E402

MD = Cs(CS_ARCH_X86, CS_MODE_64)
MD.detail = True
FAILS = []


def need(cond, msg: str):
    if not cond:
        FAILS.append(msg)
    return cond


# ----------------------------------------------------------------------------- helpers
def feats(code: bytes, base: int, entry=None):
    """Reachable-from-entry mnemonic skeleton and constant multiset (frame ops stripped)."""
    ins = {i.address: i for i in MD.disasm(code, base)}
    seen, stack = set(), [entry or base]
    while stack:
        a = stack.pop()
        while a in ins and a not in seen:
            seen.add(a)
            i = ins[a]
            if i.mnemonic in ("ret", "ud2"):
                break
            if CS_GRP_JUMP in i.groups:
                if i.operands and i.operands[0].type == X86_OP_IMM:
                    stack.append(i.operands[0].imm)
                if i.mnemonic == "jmp":
                    break
            a += i.size
    skel, consts = [], collections.Counter()
    for a in sorted(seen):
        i = ins[a]
        m = i.mnemonic
        if m in ("push", "pop", "nop", "int3", "endbr64", "ret"):
            continue
        if m in ("sub", "add") and i.op_str.startswith("rsp,"):
            continue
        if CS_GRP_CALL in i.groups:
            m = "call"
        skel.append(("lock " if i.bytes[0] == 0xF0 else "") + m)
        for o in i.operands:
            if o.type == X86_OP_IMM and not (CS_GRP_JUMP in i.groups or CS_GRP_CALL in i.groups):
                consts[("i", o.imm & 0xFFFFFFFFFFFFFFFF if o.imm < 0 else o.imm)] += 1
            elif o.type == X86_OP_MEM:
                b = i.reg_name(o.mem.base) if o.mem.base else None
                if b not in ("rsp", "rbp", "rip"):
                    consts[("d", o.mem.disp)] += 1
    return skel, consts


def demangle_legacy(name: str) -> str:
    name = re.sub(r"\.llvm\.\d+$", "", name)
    if not name.startswith("_ZN"):
        return name
    body, parts = name[3:], []
    while body and body[0].isdigit():
        m = re.match(r"(\d+)", body)
        n = int(m[1])
        parts.append(body[m.end():m.end() + n])
        body = body[m.end() + n:]
    if parts and re.fullmatch(r"h[0-9a-f]{16}", parts[-1]):
        parts.pop()
    out = "::".join(re.sub(r"^_(?=\$)", "", x) for x in parts)
    for a, b in (
        ("$LT$", "<"), ("$GT$", ">"), ("$C$", ","), ("$u20$", " "),
        ("$LP$", "("), ("$RP$", ")"), ("$RF$", "&"), ("$u7b$", "{"),
        ("$u7d$", "}"), ("$u2b$", "+"), ("$u3d$", "="), ("..", "::"),
    ):
        out = out.replace(a, b)
    return out


# ----------------------------------------------------------------------------- Linux ELF + LSDA
class Linux:
    def __init__(self):
        from addr_probe import Ctx
        so = REF / "game/libgraphwarrust.so"
        data = so.read_bytes()
        need(hashlib.sha256(data).hexdigest() == SHA_LINUX, "Linux ELF sha256 mismatch")
        self.ctx = Ctx(str(so))
        self.calls, self.rip, self.imm = self.ctx.index(cache=None)
        self.rel = self.ctx.rel
        # AGENTS.md §4 positive control on GOT scanner before any negative slot claim
        need(
            self.rel.get(0x9BAC98) == 0x3C2530 and len(self.rip.get(0x9BAC98, [])) >= 1,
            "GOT scanner positive control 0x9bac98 -> 0x3c2530 failed",
        )
        self.imports = self._imports(data)
        self.lsdas = self._parse_fde_lsdas(self.ctx.elf)
        self.fn_locs = collections.defaultdict(set)
        for slot, sites in self.rip.items():
            f = self._location_file(slot)
            if f:
                for s in sites:
                    o = self.ctx.owner(s)
                    if o is not None:
                        self.fn_locs[o].add(f)

    def _location_file(self, slot: int):
        p = self.rel.get(slot)
        if not p:
            return None
        hdr = self.ctx.read(slot + 8, 16)
        if not hdr or len(hdr) < 16:
            return None
        ln, line, col = struct.unpack("<QII", hdr)
        if not (3 < ln < 300 and 1 <= line < 100000 and 1 <= col < 4096):
            return None
        raw = self.ctx.read(p, ln)
        if not raw or len(raw) != ln or not raw.endswith(b".rs"):
            return None
        try:
            s = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return s if all(0x20 <= ord(ch) < 0x7F for ch in s) else None

    @staticmethod
    def _imports(d: bytes):
        shoff, = struct.unpack_from("<Q", d, 0x28)
        ent, num, strndx = struct.unpack_from("<HHH", d, 0x3A)
        secs = []
        for i in range(num):
            nm, typ, _f, addr, off, size, *_ = struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * ent)
            secs.append(dict(nm=nm, typ=typ, addr=addr, off=off, size=size))
        so = secs[strndx]["off"]
        by = {d[so + s["nm"]:d.index(b"\0", so + s["nm"])].decode(): s for s in secs}
        ds, st = by[".dynsym"], by[".dynstr"]
        imp = {}
        for rn in (".rela.dyn", ".rela.plt"):
            s = by.get(rn)
            for k in range((s["size"] // 24) if s else 0):
                off, info, _add = struct.unpack_from("<QQq", d, s["off"] + k * 24)
                if info & 0xFFFFFFFF in (6, 7) and info >> 32:
                    nm, = struct.unpack_from("<I", d, ds["off"] + (info >> 32) * 24)
                    imp[off] = d[st["off"] + nm:d.index(b"\0", st["off"] + nm)].decode()
        return imp

    @staticmethod
    def _parse_fde_lsdas(elf):
        eh = elf.sec(".eh_frame")
        buf = elf.data[eh["offset"]:eh["offset"] + eh["size"]]
        base = eh["addr"]
        rel = elf.relative_relocs()

        def r_uleb(b, i):
            v = sh = 0
            while True:
                x = b[i]
                i += 1
                v |= (x & 0x7F) << sh
                if not (x & 0x80):
                    return v, i
                sh += 7

        def r_sleb(b, i):
            v = sh = 0
            while True:
                x = b[i]
                i += 1
                v |= (x & 0x7F) << sh
                sh += 7
                if not (x & 0x80):
                    if x & 0x40:
                        v -= 1 << sh
                    return v, i

        def r_enc(b, i, enc, pc_va):
            if enc == 0xFF:
                return None, i
            fmt, app = enc & 0x0F, enc & 0x70
            sva = pc_va + i
            if fmt == 0x01:
                val, i = r_uleb(b, i)
            elif fmt == 0x02:
                val, = struct.unpack_from("<H", b, i)
                i += 2
            elif fmt == 0x03:
                val, = struct.unpack_from("<I", b, i)
                i += 4
            elif fmt == 0x04:
                val, = struct.unpack_from("<Q", b, i)
                i += 8
            elif fmt == 0x09:
                val, i = r_sleb(b, i)
            elif fmt == 0x0A:
                val, = struct.unpack_from("<h", b, i)
                i += 2
            elif fmt == 0x0B:
                val, = struct.unpack_from("<i", b, i)
                i += 4
            elif fmt == 0x0C:
                val, = struct.unpack_from("<q", b, i)
                i += 8
            else:
                raise ValueError("unsupported DWARF ptr enc %#x" % enc)
            if val == 0 and (enc & 0x80 or app == 0x10):
                return 0, i
            if app == 0x10:
                val += sva
            if enc & 0x80 and val:
                val = struct.unpack("<Q", elf.read(val, 8))[0] or rel.get(val, val)
            return val, i

        pos, cies, fde_lsda = 0, {}, {}
        while pos + 4 <= len(buf):
            ln, = struct.unpack_from("<I", buf, pos)
            if ln == 0:
                break
            rs, re_ = pos + 4, pos + 4 + ln
            cid, = struct.unpack_from("<I", buf, rs)
            if cid == 0:
                i = rs + 4
                ver = buf[i]
                i += 1
                ae = buf.index(0, i)
                aug = buf[i:ae].decode("ascii")
                i = ae + 1
                _, i = r_uleb(buf, i)
                _, i = r_sleb(buf, i)
                if ver == 1:
                    i += 1
                else:
                    _, i = r_uleb(buf, i)
                fde_enc, lsda_enc = 0x00, 0xFF
                if aug.startswith("z"):
                    alen, i = r_uleb(buf, i)
                    aend = i + alen
                    for ch in aug[1:]:
                        if ch == "L":
                            lsda_enc = buf[i]
                            i += 1
                        elif ch == "P":
                            pe_ = buf[i]
                            i += 1
                            _, i = r_enc(buf, i, pe_, base)
                        elif ch == "R":
                            fde_enc = buf[i]
                            i += 1
                    i = aend
                cies[pos] = (aug, fde_enc, lsda_enc)
            else:
                aug, fde_enc, lsda_enc = cies[rs - cid]
                i = rs + 4
                pc_begin, i = r_enc(buf, i, fde_enc, base)
                _pc_range, i = r_enc(buf, i, fde_enc & 0x0F, base)
                if aug.startswith("z"):
                    alen, i = r_uleb(buf, i)
                    if lsda_enc != 0xFF and alen:
                        lsda, _ = r_enc(buf, i, lsda_enc, base)
                        if lsda:
                            fde_lsda[pc_begin] = lsda
            pos = re_

        out = {}
        for fs, lva in fde_lsda.items():
            d = elf.read(lva, 4096)
            i = 0
            need(d[i] == 0xFF, "unexpected LPStart enc in LSDA %#x" % lva)
            i += 1
            tt_enc = d[i]
            i += 1
            if tt_enc != 0xFF:
                _, i = r_uleb(d, i)
            cs_enc = d[i]
            i += 1
            cs_len, i = r_uleb(d, i)
            end = i + cs_len
            entries = []
            while i < end:
                if (cs_enc & 0x0F) == 0x01:
                    cs_s, i = r_uleb(d, i)
                    cs_l, i = r_uleb(d, i)
                    cs_p, i = r_uleb(d, i)
                else:
                    cs_s, i = r_enc(d, i, cs_enc & 0x0F, 0)
                    cs_l, i = r_enc(d, i, cs_enc & 0x0F, 0)
                    cs_p, i = r_enc(d, i, cs_enc & 0x0F, 0)
                act, i = r_uleb(d, i)
                entries.append((fs + cs_s, fs + cs_s + cs_l, (fs + cs_p) if cs_p else None, act))
            out[fs] = entries
        return out

    def extent(self, va: int):
        e = self.ctx.fde_extent(va)
        need(e is not None and e[0] == va, "no FDE starting at %#x" % va)
        return e

    def code(self, va: int):
        lo, hi = self.extent(va)
        return lo, self.ctx.read(lo, hi - lo)

    def ins(self, va: int):
        lo, code = self.code(va)
        return list(MD.disasm(code, lo))

    def reachable(self, fde_va: int, seeds):
        lo, hi = self.ctx.fde_extent(fde_va)
        ins = {i.address: i for i in MD.disasm(self.ctx.read(lo, hi - lo), lo)}
        seen, st = set(), list(seeds)
        while st:
            a = st.pop()
            while a in ins and a not in seen:
                seen.add(a)
                i = ins[a]
                if i.mnemonic in ("ret", "ud2"):
                    break
                if CS_GRP_JUMP in i.groups:
                    if i.operands and i.operands[0].type == X86_OP_IMM:
                        st.append(i.operands[0].imm)
                    if i.mnemonic == "jmp":
                        break
                a += i.size
        return seen

    def lines(self, va: int):
        out = []
        for i in self.ins(va):
            t = (i.mnemonic + " " + i.op_str).strip()
            m = re.search(r"\[rip ([+-]) (0x[0-9a-f]+)\]", t)
            if m:
                tgt = i.address + i.size + (int(m[2], 16) if m[1] == "+" else -int(m[2], 16))
                t = t.replace(m[0], "[@%#x]" % tgt)
            out.append(t)
        return out

    def canon(self, va: int):
        ins = self.ins(va)
        idx = {i.address: n for n, i in enumerate(ins)}
        out = []
        for t, i in zip(self.lines(va), ins):
            if CS_GRP_JUMP in i.groups and i.operands and i.operands[0].type == X86_OP_IMM:
                t = i.mnemonic + " L%s" % idx.get(i.operands[0].imm, "?")
            out.append(t)
        return out

    def fp(self, va: int):
        lo, code = self.code(va)
        return hashlib.sha256(code).hexdigest()[:16], len(code), len(list(MD.disasm(code, lo)))

    def u64(self, va: int) -> int:
        return struct.unpack("<Q", self.ctx.read(va, 8))[0]

    def word(self, va: int) -> int:
        return self.rel.get(va, self.u64(va))

    def refs(self, t: int):
        c = self.ctx
        calls = sorted(self.calls.get(t, []))
        jmps = sorted(set(self.imm.get(t, [])))
        leas = sorted(set(self.rip.get(t, [])))
        slots = {s: sorted(self.rip.get(s, [])) for s, a in sorted(self.rel.items()) if a == t}
        owners = sorted({
            c.owner(x)
            for x in calls + jmps + leas + [y for v in slots.values() for y in v]
            if c.owner(x) is not None
        })
        return dict(calls=calls, jmps=jmps, leas=leas, slots=slots, owners=owners)


def ref_summary(r) -> str:
    return "calls=%d imm/jmp=%d lea=%d slots=%s" % (
        len(r["calls"]), len(r["jmps"]), len(r["leas"]),
        ",".join("%#x(%d)" % (k, len(v)) for k, v in r["slots"].items()) or "0",
    )


# ----------------------------------------------------------------------------- cross-platform binaries
class Windows:
    def __init__(self):
        import win_names
        self.pe = win_names.PE(str(REF / "windows/graphwarrust-2.0.60.dll"))
        t = self.pe.sec(".text")
        self.names = collections.defaultdict(list)
        self.raw = []
        for n, val, sec, _t, _s in self.pe.symbols():
            if sec == t["idx"]:
                rva = t["vaddr"] + val
                self.names[rva].append(demangle_legacy(n))
                self.raw.append((rva, n))
        self.pd = self.pe.pdata_funcs()
        self.starts = [b for b, _ in self.pd]

    def find(self, pat: str):
        return sorted((rva, n) for rva, ns in self.names.items() for n in ns if re.search(pat, n))

    def find_raw(self, pat: str):
        return [(r, n) for r, n in self.raw if re.search(pat, n)]

    def feats(self, rva: int):
        i = bisect.bisect_right(self.starts, rva) - 1
        b, e = self.pd[i]
        if b != rva:
            nxt = [x for x in self.names if rva < x <= rva + 0x400]
            b, e = rva, min(nxt) if nxt else rva + 0x100
        return feats(self.pe.read(self.pe.image_base + b, e - b), self.pe.image_base + b)

    def vtable_for_body(self, body_rva: int):
        va = self.pe.image_base + body_rva
        j = self.pe.data.find(struct.pack("<Q", va))
        if j < 32:
            return None
        words = struct.unpack_from("<5Q", self.pe.data, j - 32)
        ib = self.pe.image_base
        return tuple((w - ib) if w >= ib else w for w in words)


class Mac:
    def __init__(self):
        import macos_symbols as ms
        blob = (REF / "macos" / ms.DYLIB).read_bytes()
        slices = ms.fat_slices(blob)
        extra = (b"drop_glue", b"4Weak", b"JoinHandle", b"Vec", b"Drop", b"MutexGuard", b"splice", b"io5error")
        self.m = ms.Mach("x86_64", slices["x86_64"], extra_crates=extra)
        self.arm = ms.Mach("arm64", slices["arm64"], extra_crates=extra)
        self.names = self.m.names

    def find(self, pat: str, arch: str = "x86_64"):
        mm = self.m if arch == "x86_64" else self.arm
        return sorted((a, n) for n, ads in mm.names.items() if re.search(pat, n) for a in ads)

    def feats(self, a: int):
        return feats(self.m.span(a), a)

    def targets(self, a: int):
        out = []
        for i in MD.disasm(self.m.span(a), a):
            if (CS_GRP_CALL in i.groups or i.mnemonic == "jmp") and i.operands and i.operands[0].type == X86_OP_IMM:
                out.append(i.operands[0].imm)
        return out

    def vtable_at_shim(self, shim_va: int, arch: str = "x86_64"):
        mm = self.m if arch == "x86_64" else self.arm
        j = mm.data.find(struct.pack("<Q", shim_va))
        return struct.unpack_from("<5Q", mm.data, j - 24) if j >= 24 else None


class Android:
    def __init__(self):
        so = REF / "steam/android-2.0.60/libgraphwarrust.so"
        self.data = so.read_bytes()
        txt = subprocess.run(
            ["nm", "-C", "-S", "--defined-only", str(so)],
            text=True, stdout=subprocess.PIPE, check=True,
        ).stdout.splitlines()
        self.syms = []
        self.by_addr = collections.defaultdict(list)
        for ln in txt:
            p = ln.split(None, 3)
            if len(p) == 4 and p[2] in ("t", "T") and not p[3].startswith("$"):
                va = int(p[0], 16)
                self.syms.append((va, int(p[1], 16), p[3]))
                self.by_addr[va].append(p[3])
            elif len(p) == 3 and p[1] in ("t", "T") and not p[2].startswith("$"):
                va = int(p[0], 16)
                self.syms.append((va, 0, p[2]))
                self.by_addr[va].append(p[2])
        self.rel, self.secs = self._parse_relocs(self.data)

    @staticmethod
    def _parse_relocs(d: bytes):
        shoff, = struct.unpack_from("<Q", d, 0x28)
        ent, num, strndx = struct.unpack_from("<HHH", d, 0x3A)
        secs = [struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * ent) for i in range(num)]
        so = secs[strndx][4]
        by = {d[so + s[0]:d.index(b"\0", so + s[0])].decode(): s for s in secs}
        rs = by[".rela.dyn"]
        rel = {}
        for i in range(rs[5] // 24):
            off, info, add = struct.unpack_from("<QQq", d, rs[4] + i * 24)
            if (info & 0xFFFFFFFF) == 1027:  # R_AARCH64_RELATIVE
                rel[off] = add
        return rel, secs

    def rd64(self, va: int) -> int:
        for s in self.secs:
            if s[3] and s[3] <= va < s[3] + s[5]:
                return struct.unpack_from("<Q", self.data, s[4] + va - s[3])[0]
        return 0

    def vtable_for_body(self, body_va: int):
        for slot, add in self.rel.items():
            if add == body_va:
                vt = slot - 32
                return vt, tuple(self.rel.get(vt + 8 * k, self.rd64(vt + 8 * k)) for k in range(5))
        return None, None

    def find(self, pat: str):
        return [s for s in self.syms if re.search(pat, s[2])]


CROSS = {}


def cross(name: str):
    if name not in CROSS:
        CROSS[name] = {"win": Windows, "mac": Mac, "android": Android}[name]()
    return CROSS[name]


def _lin_feats(L: Linux, va: int):
    lo, code = L.code(va)
    return feats(code, lo, va)


def win_equal(L: Linux, va: int, pat: str):
    W = cross("win")
    _sk, cs = _lin_feats(L, va)
    return [(r, n) for r, n in W.find(pat) if W.feats(r)[1] == cs]


def mac_equal(L: Linux, va: int, pat: str):
    M = cross("mac")
    _sk, cs = _lin_feats(L, va)
    return [(a, n) for a, n in M.find(pat) if M.feats(a)[1] == cs]


def short_T(n: str) -> str:
    return re.sub(r"^.*?<(.*)>.*$", r"\1", n)


def P(L: Linux, a: int, pats):
    have = collections.Counter(L.lines(a))
    for p in pats:
        t, n = (p, 1) if isinstance(p, str) else p
        need(have[t] >= n, "%#x lacks %r x%d" % (a, t, n))


# ----------------------------------------------------------------------------- shared std callee proofs
SLOT_DEALLOC, SLOT_ALLOC = 0x9BA5A0, 0x9BA630
MG_VAL, MG_REF = 0x3C75E0, 0x3C7B90
PANIC_Z, FUTEX_WAKE, GPC = 0x907300, 0x8F5DB0, 0x9C3988

MODULES = {
    "GraphwarBanList": 0x958498, "GraphwarClientConnectionHandler": 0x958478,
    "GraphwarColorManager": 0x9583B8, "GraphwarComputerPlayerManager": 0x958578,
    "GraphwarEffectManager": 0x9583D8, "GraphwarEntityEffectManager": 0x958538,
    "GraphwarFunctionManager": 0x958558, "GraphwarGameRecorder": 0x958518,
    "GraphwarGameStateManager": 0x958638, "GraphwarGraphicsManager": 0x958458,
    "GraphwarLifeManager": 0x9584D8, "GraphwarLocalPlayerManager": 0x958398,
    "GraphwarModeManager": 0x9584B8, "GraphwarNameManager": 0x958658,
    "GraphwarObstacleManager": 0x958698, "GraphwarPlanePosManager": 0x9585F8,
    "GraphwarPlayerManager": 0x9585B8, "GraphwarRankManager": 0x958598,
    "GraphwarServerConnectionHandler": 0x9583F8, "GraphwarSoldierManager": 0x958618,
    "GraphwarTargetManager": 0x958678, "GraphwarTeamManager": 0x958418,
    "GraphwarTickHandler": 0x958438, "GraphwarTurnManager": 0x9585D8,
    "FunctionHistoryRecorder": 0x9584F8,
}


def common_proofs(L: Linux):
    rel = L.rel
    need(rel.get(SLOT_DEALLOC) == 0x528070 and L.lines(0x528070) == ["jmp 0x8f3620"], "dealloc wrapper chain")
    need(L.lines(0x8F3620) == ["jmp qword ptr [@0x9be1f0]"] and L.imports.get(0x9BE1F0) == "free", "dealloc->free")
    need(rel.get(0x9BA628) == 0x5280A0 and rel.get(SLOT_ALLOC) == 0x528060, "alloc slots")
    need(
        L.lines(FUTEX_WAKE) == [
            "mov rsi, rdi", "mov edi, 0xca", "mov edx, 0x81",
            "mov ecx, 1", "xor eax, eax", "jmp qword ptr [@0x9be368]",
        ] and L.imports.get(0x9BE368) == "syscall",
        "futex wake body",
    )
    need(
        L.lines(PANIC_Z) == [
            "push rbp", "mov rbp, rsp", "lea rdi, [@0x9ba548]", "call 0x94ecd0",
            "cmp qword ptr [rax + 0x1d0], 0", "sete al", "pop rbp", "ret",
        ],
        "panic_count::is_zero_slow_path body",
    )
    need(
        rel.get(0x9BA9C0) == GPC and rel.get(0x9BA9D0) == PANIC_Z and rel.get(0x9BA9D8) == FUTEX_WAKE,
        "mutex guard GOT slots",
    )
    W, A = cross("win"), cross("android")
    need(W.find_raw(r"3std9panicking11panic_count17is_zero_slow_path"), "win is_zero_slow_path")
    need(W.find_raw(r"3std3sys4sync5mutex5futexNtB2_5Mutex4wake"), "win Mutex::wake")
    need(
        A.find(r"std::panicking::panic_count::is_zero_slow_path$") and A.find(r"futex::futex_wake$"),
        "android std symbols",
    )
    need(not W.find(r"MutexGuard<.*as core::ops::drop::Drop>::drop$"), "unexpected win MutexGuard::drop symbol")
    need(not A.find(r"MutexGuard.* as core::ops::drop::Drop>::drop$"), "unexpected android MutexGuard::drop symbol")


# ----------------------------------------------------------------------------- row model & builders
class Row:
    def __init__(self, idx, addr, cls, sub, sym, grade="观测"):
        self.idx = idx
        self.addr = addr
        self.verdict = "resolved"
        self.cls = cls
        self.sub = sub
        self.sym = sym
        self.owner = ""
        self.grade = grade
        self.detail = ""
        self.unres = "-"

    def tsv(self) -> str:
        cols = [
            self.idx, "%#x" % self.addr, self.verdict, self.cls, self.sub,
            self.sym, self.owner, self.grade, self.detail, self.unres,
        ]
        return "\t".join(x.replace("\t", " ").replace("\n", " ") for x in cols)


def owners(r) -> str:
    return ";".join("%#x" % o for o in r["owners"]) or "-"


def mutex_rows(L: Linux, rows: dict):
    val_rows = (0x3C75E0, 0x400BE0, 0x45E580, 0x45EBA0, 0x47CDA0, 0x47D130, 0x520AF0)
    ref_rows = (0x3C7B90, 0x45E530, 0x45EF10, 0x47D4D0, 0x521340)
    cv, cr = L.canon(MG_VAL), L.canon(MG_REF)
    exp_v = [
        "test sil, 1", "jne L", "mov rax, qword ptr [@0x9ba9c0]", "mov rax, qword ptr [rax]", "shl rax, 1",
        "test rax, rax", "jne L", "xor eax, eax", "xchg dword ptr [rdi], eax", "cmp eax, 2", "je L",
        "pop rbx", "ret", "pop rbx", "jmp qword ptr [@0x9ba9d8]", "mov rbx, rdi",
        "call qword ptr [@0x9ba9d0]", "mov rdi, rbx", "test al, al", "jne L", "mov byte ptr [rdi + 4], 1", "jmp L",
    ]
    exp_r = [
        "mov rbx, qword ptr [rdi]", "cmp byte ptr [rdi + 8], 0", "jne L", "mov rax, qword ptr [@0x9ba9c0]",
        "mov rax, qword ptr [rax]", "shl rax, 1", "test rax, rax", "jne L", "xor eax, eax",
        "xchg dword ptr [rbx], eax", "cmp eax, 2", "je L", "pop rbx", "ret", "mov rdi, rbx", "pop rbx",
        "jmp qword ptr [@0x9ba9d8]", "call qword ptr [@0x9ba9d0]", "test al, al", "jne L",
        "mov byte ptr [rbx + 4], 1", "jmp L",
    ]
    need(cv[0] == "push rbx" and [re.sub(r"L\d+", "L", t) for t in cv[1:]] == exp_v, "mutex by-value canon")
    need(cr[0] == "push rbx" and [re.sub(r"L\d+", "L", t) for t in cr[1:]] == exp_r, "mutex by-ref canon")

    # Verify all 12 canonical listings + 100% LSDA landing-pad call-site coverage (0 normal-entry calls)
    lpad_counts = {}
    for a in val_rows + ref_rows:
        need(L.canon(a) == (cv if a in val_rows else cr), "mutex %#x canon mismatch" % a)
        r = L.refs(a)
        if a in val_rows:
            need(len(r["slots"]) == 0, "by-value mutex %#x unexpectedly in vtable slot" % a)
        lp_ok = 0
        for site in r["calls"]:
            fn = L.ctx.owner(site)
            ent_r = L.reachable(fn, [fn])
            lpads = [lp for _lo, _hi, lp, _act in L.lsdas.get(fn, []) if lp]
            lp_r = L.reachable(fn, lpads)
            need(site in lp_r and site not in ent_r, "mutex call %#x in %#x not pure LSDA lpad" % (site, fn))
            lp_ok += 1
        lpad_counts[a] = lp_ok

    # Verify Debug vtables of all 5 by-ref PoisonError<MutexGuard<T>> instances
    deb = {}
    for a in ref_rows:
        r = L.refs(a)
        need(len(r["slots"]) >= 2, "by-ref mutex %#x expected >=2 Debug vtable slots" % a)
        for slot in r["slots"]:
            need(L.u64(slot + 8) == 16 and L.u64(slot + 16) == 8, "vtable %#x size/align" % slot)
            f = L.rel.get(slot + 24)
            ok = False
            if f:
                for i in L.ins(f)[:40]:
                    m = re.search(r"\[rip ([+-]) (0x[0-9a-f]+)\]", i.op_str)
                    if i.mnemonic == "lea" and m:
                        tgt = i.address + i.size + (int(m[2], 16) if m[1] == "+" else -int(m[2], 16))
                        if L.ctx.read(tgt, 11) == b"PoisonError":
                            ok = True
            need(ok, "vtable %#x fmt does not load 'PoisonError'" % slot)
        deb[a] = sorted(r["slots"])

    # Direct binary proofs for the 3 single-T instances (#054, #135, #141) and closed-set ICF pairs (#080, #082, #143)
    # 0x43d410 = Arc<Mutex<GraphwarObstacleData>>::drop_slow (ArcInner 0x30, Vec<u8> at +0x18/+0x20 align 1)
    P(L, 0x43D410, [
        "mov rsi, qword ptr [rbx + 0x18]", "mov rdi, qword ptr [rbx + 0x20]", "mov edx, 1",
        "lock dec qword ptr [rbx + 8]", "mov esi, 0x30", "mov edx, 8",
    ])
    need(L.rel.get(0x9BB258) == 0x43D410, "slot 0x9bb258 -> 0x43d410")
    need(L.rel.get(0x9BABA8) == 0x525830 and L.u64(MODULES["GraphwarObstacleManager"] + 8) == 88, "ObstacleManager size 88")
    P(L, 0x525830, ["mov esi, 0x68"])  # RcBox<RefCell<GraphwarObstacleManager>> = 16 + 88 = 104 = 0x68
    # #054 callers: 0x3ee190 drops 0x43d410 @ 0x3ef546 and 0x525830 @ 0x3ef575; 0x3f15b0..0x3f1b30 all locate in obstacle_manager
    need(0x3EF546 in L.rip.get(0x9BB258, []) and 0x3EF575 in L.rip.get(0x9BABA8, []), "#054 0x3ee190 Arc/Rc drops")
    for fn in (0x3F15B0, 0x3F17A0, 0x3F19A0, 0x3F1B30):
        need("src/graphwar_obstacle_manager.rs" in L.fn_locs[fn], "#054 caller %#x Location" % fn)
    # #141 callers: 0x470eb0 (0x4723d0 -> 0x4723eb) and 0x479520 (0x47a2a5 -> 0x47a2bf) both drop Arc via 0x9bb258 -> 0x43d410
    need(0x4723EB in L.rip.get(0x9BB258, []) and 0x47A2BF in L.rip.get(0x9BB258, []), "#141 callers drop 0x43d410")
    # #135 & #143: 0x95a090 is TurnData PoisonError Debug vtable (all 8 TurnManager callers + start_game 0x46f690),
    # while 0x95a0b0 is ObstacleData PoisonError Debug vtable (0x470eb0 + 0x479520)
    tm_fns = [0x462D20, 0x462FE0, 0x463170, 0x463340, 0x463460, 0x463580, 0x4638F0, 0x463DA0]
    for fn in tm_fns + [0x462C10, 0x462EC0]:
        need("src/graphwar_turn_manager.rs" in L.fn_locs[fn], "TurnManager %#x Location" % fn)
    s_90 = {L.ctx.owner(x) for x in L.rip.get(0x95A090, [])}
    s_b0 = {L.ctx.owner(x) for x in L.rip.get(0x95A0B0, [])}
    need(s_90 == set(tm_fns + [0x462C10, 0x462EC0, 0x46F690]) and s_b0 == {0x470EB0, 0x479520}, "#135/#143 vtable owners")
    # #080 & #082: closed-set Location verification
    lm_4 = [0x453C60, 0x454120, 0x454420, 0x454B40]
    fm_6 = [0x455B60, 0x4565F0, 0x456810, 0x456B80, 0x456DF0, 0x456F80]
    for fn in lm_4 + [0x453A60, 0x454950]:
        need("src/graphwar_life_manager.rs" in L.fn_locs[fn], "LifeManager %#x Location" % fn)
    for fn in fm_6 + [0x455E30]:
        need("src/graphwar_function_manager.rs" in L.fn_locs[fn], "FunctionManager %#x Location" % fn)
    for fn in (0x4586D0, 0x4588D0):
        need("src/graphwar_server_broker_handler.rs" in L.fn_locs[fn], "ServerBrokerHandler %#x Location" % fn)
    need("src/graphwar_game_server.rs" in L.fn_locs[0x44E8F0], "0x44e8f0 Location")

    # Cross-build skeleton & ICF witnesses
    W, M = cross("win"), cross("mac")
    sv, _ = _lin_feats(L, MG_VAL)
    sr, _ = _lin_feats(L, MG_REF)
    wv = [(r, n) for r, n in W.find(r"drop_in_place<std::sync::poison::mutex::MutexGuard<")
          if "PoisonError" not in n and W.feats(r)[0] == sv]
    wr = [(r, n) for r, n in W.find(r"drop_in_place<std::sync::poison::PoisonError<std::sync::poison::mutex::MutexGuard<")
          if W.feats(r)[0] == sr]
    need(len(wv) >= 10 and len(wr) >= 5, "windows MutexGuard/PoisonError skeleton witnesses")

    specs = [
        ("028", 0x3C75E0, "val",
         "core::ptr::drop_in_place<std::sync::poison::mutex::MutexGuard<T>> [by-value (lock, panicking) pair; T=multi-type ICF/undetermined across TeamData, PlanePosData, and ShotCalculator locks]",
         "Outer std identity proven; T is CGU-shared ICF across GraphwarTeamManager (0x3c17d0,0x3c1980,0x3c1cf0 -> GraphwarTeamData), GraphwarPlanePosManager (0x3c64c0,0x3c66a0,0x3c6b40 -> GraphwarPlanePosData), and multi-lock GraphwarShotCalculator::calculate_shot_results (0x3c2bc0; full T set undetermined)",
         "-"),
        ("030", 0x3C7B90, "ref",
         "core::ptr::drop_in_place<std::sync::poison::PoisonError<std::sync::poison::mutex::MutexGuard<T>>> [by-ref; T=multi-type 6-vtable ICF/undetermined across TeamData, PlanePosData, and ShotCalculator locks]",
         "Outer std identity proven; 6 PoisonError Debug vtables (0x952d70..0x952e30) share this stub: 0x952e10 (TeamData), 0x952db0 (PlanePosData, also in 0x466d20), plus 4 vtables in multi-lock calculate_shot_results 0x3c2bc0 (individual 4-vtable T mapping undetermined)",
         "-"),
        ("054", 0x400BE0, "val",
         "core::ptr::drop_in_place<std::sync::poison::mutex::MutexGuard<graphwarrust::graphwar_obstacle_manager::GraphwarObstacleData>> [by-value (lock, panicking) pair; CGU copy 1]",
         "1-to-1 proven T=GraphwarObstacleData: 4 GraphwarObstacleManager callers (0x3f15b0..0x3f1b30, Location src/graphwar_obstacle_manager.rs) + 2 ObstacleDrawer::update 0x3ee190 sites (0x3ef52b paired with Arc<Mutex<GraphwarObstacleData>>::drop_slow 0x43d410 @ 0x3ef546; 0x3ef5a5 paired with Rc<RefCell<GraphwarObstacleManager>>::drop_slow 0x525830 @ 0x3ef575)",
         "-"),
        ("077", 0x45E530, "ref",
         "core::ptr::drop_in_place<std::sync::poison::PoisonError<std::sync::poison::mutex::MutexGuard<T>>> [by-ref; T=multi-type 3-vtable ICF/undetermined across ClientConnectionHandler and GameServerData closure]",
         "Outer std identity proven; 3 PoisonError Debug vtables share this stub: 0x9574b0 & 0x9574f0 in GraphwarClientConnectionHandler (0x4592d0,0x459690,0x459840,0x45a340) and 0x957530 in GameServerData::subscribe_to_room_info_updates::{closure#0} (0x44e8f0; exact per-vtable T undetermined)",
         "-"),
        ("078", 0x45E580, "val",
         "core::ptr::drop_in_place<std::sync::poison::mutex::MutexGuard<T>> [by-value (lock, panicking) pair; T=multi-type ICF/undetermined across GameServerData closure, ServerBrokerHandler, and ClientConnectionHandler]",
         "Outer std identity proven; CGU-shared across GameServerData::subscribe_to_room_info_updates::{closure#0} (0x44e8f0, 2 sites), GraphwarServerBrokerHandler::process (0x4588d0), and GraphwarClientConnectionHandler (0x4592d0,0x459690,0x459f20; full T set undetermined)",
         "-"),
        ("080", 0x45EBA0, "val",
         "core::ptr::drop_in_place<std::sync::poison::mutex::MutexGuard<T>> [by-value (lock, panicking) pair; 2-way ICF: T in {GraphwarLifeData, GraphwarFunctionData}]",
         "Closed 2-type ICF set proven by caller Locations: 4 GraphwarLifeManager methods (0x453c60..0x454b40 -> GraphwarLifeData) + 6 GraphwarFunctionManager methods (0x455b60..0x456f80 -> GraphwarFunctionData)",
         "-"),
        ("082", 0x45EF10, "ref",
         "core::ptr::drop_in_place<std::sync::poison::PoisonError<std::sync::poison::mutex::MutexGuard<T>>> [by-ref; T=multi-type 4-vtable ICF/undetermined across FunctionData, LifeData, GameServerData closure, and ServerBrokerHandler]",
         "Outer std identity proven; 4 PoisonError Debug vtables share this stub: 0x9573f0 (7 FunctionManager methods -> GraphwarFunctionData), 0x957410 (6 LifeManager methods -> GraphwarLifeData), 0x957470 (0x44e8f0), 0x9574d0 (ServerBrokerHandler 0x4586d0,0x4588d0; shared/undetermined per-vtable T)",
         "-"),
        ("135", 0x47CDA0, "val",
         "core::ptr::drop_in_place<std::sync::poison::mutex::MutexGuard<graphwarrust::graphwar_turn_manager::GraphwarTurnData>> [by-value (lock, panicking) pair]",
         "1-to-1 proven T=GraphwarTurnData: all 9 callers (8 GraphwarTurnManager methods 0x462d20..0x463da0 with Location src/graphwar_turn_manager.rs + start_game 0x46f690 using the same TurnData PoisonError vtable 0x95a090) lock Mutex<GraphwarTurnData>; matches Windows COFF 0x644c0",
         "-"),
        ("141", 0x47D130, "val",
         "core::ptr::drop_in_place<std::sync::poison::mutex::MutexGuard<graphwarrust::graphwar_obstacle_manager::GraphwarObstacleData>> [by-value (lock, panicking) pair; CGU copy 2]",
         "1-to-1 proven T=GraphwarObstacleData: both call sites (0x4723d0 in fire_functions 0x470eb0 and 0x47a2a5 in ComputerPlayerManager::handle_turn_info_event 0x479520) immediately drop Arc<Mutex<GraphwarObstacleData>> via slot 0x9bb258 -> 0x43d410 (ArcInner 0x30, Vec<u8> align 1); matches Windows COFF 0x64850 & Android 0x4b3800",
         "-"),
        ("143", 0x47D4D0, "ref",
         "core::ptr::drop_in_place<std::sync::poison::PoisonError<std::sync::poison::mutex::MutexGuard<T>>> [by-ref; 2-way ICF: T in {GraphwarTurnData, GraphwarObstacleData}]",
         "Closed 2-vtable ICF set: 0x95a090 (10 TurnManager methods + start_game 0x46f690 -> GraphwarTurnData, 13 sites) and 0x95a0b0 (fire_functions 0x470eb0 + handle_turn_info_event 0x479520 -> GraphwarObstacleData, 2 sites)",
         "-"),
        ("231", 0x520AF0, "val",
         "core::ptr::drop_in_place<std::sync::poison::mutex::MutexGuard<T>> [by-value (lock, panicking) pair; T=multi-type ICF/undetermined across GraphwarFunctionEvolutionator manager locks]",
         "Outer std identity proven; closed evolutionator caller set (score_function 0x51a750, calculate_functions_old 0x51d080, new 0x51eb90 with 5 distinct lock unwind sites across its manager Arc<Mutex<..Data>> inputs; shared across multiple T)",
         "-"),
        ("236", 0x521340, "ref",
         "core::ptr::drop_in_place<std::sync::poison::PoisonError<std::sync::poison::mutex::MutexGuard<T>>> [by-ref; T=multi-type 5-vtable ICF/undetermined across GraphwarFunctionEvolutionator manager locks]",
         "Outer std identity proven; 5 PoisonError Debug vtables (0x962db8,0x962dd8,0x962df8,0x962e18,0x962e38) share this stub across GraphwarFunctionEvolutionator (0x51a750..0x51eb90; per-vtable T mapping undetermined)",
         "-"),
    ]
    for idx, a, v, sym, t_proof, unres in specs:
        r = L.refs(a)
        f = L.fp(a)
        row = Row(idx, a, "na:std-mono", "mutex-guard-drop", sym)
        row.owner = owners(r)
        form = (
            "By-value scalarized pair (rdi=&Mutex, sil=poison.panicking), %d-insn FDE whose 19-op core skeleton matches %d Windows drop_in_place<MutexGuard<T>> witnesses; 0 vtable slots"
            % (f[2], len(wv))
            if v == "val"
            else "By-ref (rdi=&PoisonError<MutexGuard<T>>), %d-insn FDE whose 19-op core skeleton matches %d Windows drop_in_place<PoisonError<MutexGuard<T>>> witnesses; word +0 of %d 16B/8B Debug vtables (%s) whose +24 fmt loads 'PoisonError'"
            % (f[2], len(wr), len(deb[a]), ",".join("%#x" % s for s in deb[a]))
        )
        row.detail = (
            "FDE sha256[:16]=%s size=%#x. Exact std futex-Mutex unlock + poison drop: if !panicking, test GLOBAL_PANIC_COUNT@0x9c3988 &!(1<<63), slow-path "
            "0x907300 (std::panicking::panic_count::is_zero_slow_path, TLS +0x1d0==0) -> set poison [lock+4]=1; xchg dword [lock],0; if old==2 tail-jmp "
            "0x8f5db0 (std::sys::sync::mutex::futex::Mutex::wake -> syscall(0xca, 0x81 FUTEX_WAKE_PRIVATE, 1)). %s. LSDA check: %d/%d direct call sites are "
            "pure unwind landing-pad cleanups (0 normal-entry calls; normal-path drop is inlined). %s. %s."
            % (f[0], f[1], form, lpad_counts[a], len(r["calls"]), ref_summary(r), t_proof)
        )
        row.unres = unres
        rows[idx] = row


def other_rows(L: Linux, rows: dict):
    W, M, A = cross("win"), cross("mac"), cross("android")

    def mk(idx, a, cls, sub, sym):
        row = Row(idx, a, cls, sub, sym)
        rows[idx] = row
        r = L.refs(a)
        row.owner = owners(r)
        return row, r, L.fp(a)

    # ---- #008, #083, #211: std::io::error::Error (by-value Repr word vs by-ref)
    iohits = {}
    for a in (0x3B8A90, 0x45F160, 0x4DA5D0, 0x43C3C0):
        iohits[a] = win_equal(L, a, r"^core::ptr::drop_in_place<(std::io::error::Error|core::result::Result<\(\),std::io::error::Error>)>$")
        need(len(iohits[a]) >= 1, "windows io::Error witness for %#x" % a)
    need(L.canon(0x45F160) == L.canon(0x4DA5D0) == L.canon(0x43C3C0), "by-ref io::Error copies differ")
    common_io = [
        "lea rbx, [rax - 1]", "mov r14, qword ptr [rax - 1]", "mov r12, qword ptr [rax + 7]",
        "call rax", "mov rsi, qword ptr [r12 + 8]", "mov rdx, qword ptr [r12 + 0x10]",
        "mov esi, 0x18", "mov edx, 8", "jmp qword ptr [@0x9ba5a0]",
    ]
    row, r, f = mk("008", 0x3B8A90, "na:other", "drop-glue",
                   "core::ptr::drop_in_place<std::io::error::Error> [by-value bit-packed Repr word]")
    P(L, 0x3B8A90, [
        "and eax, 3", "lea ecx, [rax - 2]", "cmp ecx, 2", "lea rbx, [rdi - 1]",
        "mov r14, qword ptr [rdi - 1]", "mov r12, qword ptr [rdi + 7]", "call rax",
        "mov rsi, qword ptr [r12 + 8]", "mov rdx, qword ptr [r12 + 0x10]",
        "mov esi, 0x18", "mov edx, 8", "jmp qword ptr [@0x9ba5a0]",
    ])
    row.detail = (
        "FDE sha256[:16]=%s size=%#x. Takes std::io::error::Repr word in rdi: tag=rdi&3; tags 2/3 (Os/Simple) and 0 (SimpleMessage) return; "
        "tag 1 (Custom) untags Box<Custom> at rdi-1, calls vtable[0](data) if non-null, dealloc(data, vtable[1], vtable[2]), then dealloc(box, 0x18, 8). "
        "%d same-rustc Windows drop_in_place<std::io::error::Error>/Result<(),io::Error> symbols have identical constant multisets; 0x3bb1c0 is the "
        "Option/Result niche wrapper `test rdi,rdi; jne 0x3b8a90`. %s."
        % (f[0], f[1], len(iohits[0x3B8A90]), ref_summary(r))
    )
    for idx, a, copy_no in (("083", 0x45F160, 1), ("211", 0x4DA5D0, 2)):
        row, r, f = mk(idx, a, "na:other", "drop-glue",
                       "core::ptr::drop_in_place<std::io::error::Error> [by-ref, CGU copy %d]" % copy_no)
        P(L, a, ["mov rax, qword ptr [rdi]", "and ecx, 3", "lea edx, [rcx - 2]", "cmp edx, 2"] + common_io)
        row.detail = (
            "FDE sha256[:16]=%s size=%#x. Dereferences &std::io::Error ([rdi]) and executes the exact bit-packed Custom Box<Custom> (0x18, align 8) "
            "destructor of #008; canonical listing identical across CGU copies 0x43c3c0, 0x45f160 (#083), and 0x4da5d0 (#211). %d same-rustc Windows "
            "drop_in_place<std::io::error::Error> symbols match constants. %s."
            % (f[0], f[1], len(iohits[a]), ref_summary(r))
        )

    # ---- #062: Result<TcpStream, io::Error>
    a = 0x43D120
    row, r, f = mk("062", a, "na:other", "drop-glue",
                   "core::ptr::drop_in_place<core::result::Result<std::net::tcp::TcpStream, std::io::error::Error>>")
    need(L.lines(a) == [
        "cmp byte ptr [rdi], 0", "je 0x43d12e", "add rdi, 8",
        "jmp 0x43c3c0", "mov edi, dword ptr [rdi + 4]", "jmp qword ptr [@0x9ba980]",
    ], "062 listing")
    need(L.imports.get(0x9BA980) == "close", "062 close import")
    need("src/server_broker_request_connection.rs" in L.fn_locs[0x437CE0], "062 caller 0x437ce0 Location")
    need("src/graphwar_client_connection_handler.rs" in L.fn_locs[0x438880], "062 caller 0x438880 Location")
    mt = M.find(r"drop_glue::<core::result::Result<std::net::tcp::TcpStream, core::io::error::Error>>$")
    need(bool(mt), "mac Result<TcpStream,io::Error> glue")
    row.detail = (
        "FDE sha256[:16]=%s size=%#x. Exact 6-insn Result<TcpStream, io::Error> drop: tag [rdi]==0 (Ok) -> close(fd=[rdi+4]) via GOT 0x9ba980 (`close`); "
        "tag!=0 (Err) -> add rdi,8; jmp 0x43c3c0 (by-ref drop_in_place<std::io::Error>, canonical twin of #083/#211). Closed 2-caller set in TCP connect "
        "paths 0x437ce0 (src/server_broker_request_connection.rs) and 0x438880 (src/graphwar_client_connection_handler.rs); macOS symbol at %s. %s."
        % (f[0], f[1], ",".join(hex(x) for x, _ in mt), ref_summary(r))
    )

    # ---- #043: <Vec<FunctionResult> as Drop>::drop
    a = 0x3CC980
    row, r, f = mk("043", a, "na:std-mono", "spec-drop",
                   "<alloc::vec::Vec<graphwarrust::graphwar_function_evolutionator::FunctionResult> as core::ops::drop::Drop>::drop")
    P(L, a, [
        "mov rbx, qword ptr [rdi + 0x10]", "mov r14, qword ptr [rdi + 8]", "add r14, 8", "add r14, 0x30",
        "mov rsi, qword ptr [r14 - 8]", "mov rdi, qword ptr [r14]", "shl rsi, 4", "mov edx, 8", "call r15",
    ])
    wv = [h for h in win_equal(L, a, r"as core::ops::drop::Drop>::drop$") if "Vec<T,A>" in h[1]]
    mv = mac_equal(L, a, r"^<alloc::vec::Vec<.*> as core::ops::drop::Drop>::drop$")
    need(len(wv) >= 1 and len(mv) == 1 and "FunctionResult" in mv[0][1], "043 cross-build witnesses")
    need("src/graphwar_function_evolutionator.rs" in L.fn_locs[0x51B440] and "src/graphwar_function_evolutionator.rs" in L.fn_locs[0x51D080], "043 evolutionator callers")
    need(any("library/std/src/sync/mpmc/" in x for x in L.fn_locs[0x3F27D0]) and L.refs(0x3F27D0)["owners"] == [0x47A300], "043 mpmc caller -> 0x47a300")
    row.detail = (
        "FDE sha256[:16]=%s size=%#x. Per-element loop of <Vec<FunctionResult> as Drop>::drop (outer RawVec buffer freed by caller): walks len=[rdi+0x10] "
        "elements at ptr=[rdi+8] with stride 0x30 (48B FunctionResult), freeing each non-empty leading MathFunction token Vec (cap [elt+0]*16, ptr [elt+8], "
        "align 8). Closed 3-caller set: evolutionator 0x51b440 & 0x51d080 plus std::sync::mpmc::list::Channel<Vec<FunctionResult>>::send 0x3f27d0 (whose "
        "sole caller is computer_function_thread 0x47a300). Unique equal-constant macOS symbol at %#x; Windows <Vec<T,A> as Drop>::drop match at %#x. %s."
        % (f[0], f[1], mv[0][0], wv[0][0], ref_summary(r))
    )

    # ---- #045: <Splice<Map<array::IntoIter<&String, 1>, <&String as Into<OsString>>::into>> as Drop>::drop
    a = 0x3CCB50
    ms_ = M.find(r"^<alloc::vec::splice::Splice<core::iter::adapters::map::Map<core::array::iter::IntoIter<&alloc::string::String, 1: usize>")
    wsp = W.find(r"alloc::vec::splice::Splice<I,A> as core::ops::drop::Drop>::drop")
    asp = A.find(r"alloc::vec::splice::Splice<I,A> as core::ops::drop::Drop>::drop")
    need(len(ms_) == 1 and wsp and asp, "045 Splice symbols")
    need(L.refs(a)["owners"] == [0x3C0D00] and L.refs(0x3C0D00)["owners"] == [0x3AAB20], "045 caller chain 0x3aab20->0x3c0d00->0x3ccb50")
    row, r, f = mk(
        "045", a, "na:std-mono", "spec-drop",
        "<alloc::vec::splice::Splice<core::iter::adapters::map::Map<core::array::iter::IntoIter<&alloc::string::String, 1>, <&alloc::string::String as core::convert::Into<std::ffi::os_str::OsString>>::into>> as core::ops::drop::Drop>::drop",
    )
    P(L, a, [
        "mov qword ptr [rbx], 8", "mov qword ptr [rbx + 8], 8", "mov rax, qword ptr [rbx + 0x20]",
        "mov r14, qword ptr [rbx + 0x18]", "mov r12, qword ptr [rbx + 0x28]", "mov rcx, qword ptr [rbx + 0x30]",
        "mov rax, qword ptr [rbx + 0x38]", "mov r15, qword ptr [rax + 0x10]", ("mov r8d, 0x18", 3),
        ("call 0x461100", 3), ("call qword ptr [@0x9bac30]", 2), ("call qword ptr [@0x9ba638]", 4),
        ("call qword ptr [@0x9ba630]", 2), ("call qword ptr [@0x9ba5a0]", 2),
    ])
    need(L.imports.get(0x9BAC30, "").startswith("memmove") and L.imports.get(0x9BA638, "").startswith("memcpy"), "045 memmove/memcpy")
    row.detail = (
        "FDE sha256[:16]=%s size=%#x. <alloc::vec::splice::Splice<I> as Drop>::drop over 24B byte-buffer elements (Unix OsString): drains remaining slice "
        "([rbx]..[rbx+8], dealloc align 1, resets to dangling 8), consumes 1-element array::IntoIter<&String,1> at +0x28..+0x38 by cloning &String bytes "
        "(alloc(len,1)+memcpy), and shifts/grows the destination Vec<OsString> via memmove and RawVec::reserve (0x461100, elem 0x18, align 8). Sole caller "
        "0x3c0d00 (0x3c0f52) is called solely by clap Parser::try_parse_from 0x3aab20 (0x3aab8c); unique matching Splice<Map<array::IntoIter<&String,1>,..>> "
        "symbol on macOS at %#x, plus %d Windows and %d Android <Splice<I,A> as Drop>::drop symbols. %s."
        % (f[0], f[1], ms_[0][0], len(wsp), len(asp), ref_summary(r))
    )

    # ---- #076 & #081: GameServerData::subscribe_to_room_info_updates::{closure#0} vtable shim & drop glue (5-image vtable parity)
    V1 = 0x956120
    need(
        L.word(V1) == 0x45EE00 and L.u64(V1 + 8) == 0x18 and L.u64(V1 + 16) == 8
        and L.word(V1 + 24) == 0x45DF60 and L.word(V1 + 32) == 0x44E8F0,
        "Linux vtable 0x956120 layout",
    )
    need({L.ctx.owner(x) for x in L.rip.get(V1, [])} == {0x4500C0} and "src/graphwar_game_server.rs" in L.fn_locs[0x4500C0], "0x956120 owner 0x4500c0")
    msh = M.find(r"^<<graphwarrust::graphwar_game_server::GameServerData>::subscribe_to_room_info_updates::\{closure#0\} as core::ops::function::FnOnce<\(&graphwarrust::graphwar_event::GraphwarEvent,\)>>::call_once::\{shim:vtable#0\}$")
    mcl = M.find(r"^<graphwarrust::graphwar_game_server::GameServerData>::subscribe_to_room_info_updates::\{closure#0\}$")
    mdg = M.find(r"^core::ptr::drop_glue::<<graphwarrust::graphwar_game_server::GameServerData>::subscribe_to_room_info_updates::\{closure#0\}>$")
    msh_a = M.find(r"GameServerData>::subscribe_to_room_info_updates::\{closure#0\} as core::ops::function::FnOnce.*::call_once::\{shim:vtable#0\}$", "arm64")
    need(len(msh) == 1 and len(mcl) == 1 and len(mdg) == 1 and len(msh_a) == 1, "mac subscribe closure symbols")
    S, C, D = msh[0][0], mcl[0][0], mdg[0][0]
    need(M.vtable_at_shim(S) == (D, 0x18, 8, S, C) and set(M.targets(S)) >= {C, D}, "mac x86_64 vtable 076")
    vt_ma = M.vtable_at_shim(msh_a[0][0], "arm64")
    need(vt_ma is not None and vt_ma[1:4] == (0x18, 8, msh_a[0][0]), "mac arm64 vtable 076")
    wcl = W.find(r"GameServerData::subscribe_to_room_info_updates::\{\{closure\}\}$")
    wdg = win_equal(L, 0x45EE00, r"drop_in_place<graphwarrust::graphwar_game_server::GameServerData::subscribe_to_room_info_updates::\{\{closure\}\}>$")
    need(len(wcl) == 1 and len(wdg) == 1, "win subscribe closure/drop_in_place")
    wvt = W.vtable_for_body(wcl[0][0])
    need(wvt == (wdg[0][0], 0x18, 8, wvt[3], wcl[0][0]) and any("FnOnce::call_once" in n for n in W.names[wvt[3]]), "win vtable 076")
    acl = A.find(r"^graphwarrust::graphwar_game_server::GameServerData::subscribe_to_room_info_updates::\{\{closure\}\}$")
    need(len(acl) == 1, "android subscribe closure")
    avt_addr, avt = A.vtable_for_body(acl[0][0])
    need(
        avt is not None and avt[1:3] == (0x18, 8) and avt[4] == acl[0][0]
        and any("drop_in_place<graphwarrust::graphwar_game_server::GameServerData::subscribe_to_room_info_updates::{{closure}}>" in s for s in A.by_addr[avt[0]])
        and any("FnOnce::call_once{{vtable.shim}}" in s for s in A.by_addr[avt[3]]),
        "android vtable 076",
    )

    a = 0x45DF60
    row, r, f = mk(
        "076", a, "na:other", "vtable-shim",
        "<<graphwarrust::graphwar_game_server::GameServerData>::subscribe_to_room_info_updates::{closure#0} as core::ops::function::FnOnce<(&graphwarrust::graphwar_event::GraphwarEvent,)>>::call_once::{shim:vtable#0}",
    )
    need(L.lines(a) == [
        "push r14", "push rbx", "push rax", "mov rbx, rdi", "call 0x44e8f0", "mov rdi, rbx", "add rsp, 8",
        "pop rbx", "pop r14", "jmp 0x45ee00", "mov r14, rax", "mov rdi, rbx", "call 0x45ee00",
        "mov rdi, r14", "call 0x94b340", "call qword ptr [@0x9ba5b8]",
    ], "076 listing")
    row.owner = "vtable 0x956120+24 (built at 9 lea sites in 0x4500c0)"
    row.detail = (
        "FDE sha256[:16]=%s size=%#x. Calls closure body 0x44e8f0(self, &GraphwarEvent) then tail-jumps drop glue 0x45ee00 (#081; unwind pad drops self "
        "then _Unwind_Resume). 5-image vtable parity {drop, 0x18, 8, call_once_shim, call_mut}: Linux 0x956120={0x45ee00,0x18,8,0x45df60,0x44e8f0} (9 lea "
        "sites in game_server_thread 0x4500c0), Windows={%#x,0x18,8,%#x,%#x}, Android %#x={%#x,0x18,8,%#x,%#x}, macOS x86_64={%#x,0x18,8,%#x,%#x}, "
        "macOS arm64={%#x,0x18,8,%#x,%#x}. %s."
        % (f[0], f[1], wvt[0], wvt[3], wvt[4], avt_addr, avt[0], avt[3], avt[4], D, S, C, vt_ma[0], vt_ma[3], vt_ma[4], ref_summary(r))
    )

    a = 0x45EE00
    row, r, f = mk("081", a, "na:other", "drop-glue",
                   "core::ptr::drop_in_place<<graphwarrust::graphwar_game_server::GameServerData>::subscribe_to_room_info_updates::{closure#0}>")
    P(L, a, [
        "dec qword ptr [rax]", ("lock dec qword ptr [rax]", 2), "call qword ptr [@0x9bab40]",
        "call qword ptr [@0x9bab68]", "jmp qword ptr [@0x9bab60]",
        "mov rax, qword ptr [rbx + 8]", "mov rax, qword ptr [rbx + 0x10]",
    ])
    need(L.rel.get(0x9BAB40) == 0x525410 and L.rel.get(0x9BAB68) == 0x43D1C0 and L.rel.get(0x9BAB60) == 0x43D6B0, "081 callee slots")
    P(L, 0x525410, ["pmovmskb ebp, xmm0", "dec qword ptr [rax]", "call qword ptr [@0x9bbbb8]", "mov edx, 0x10", "dec qword ptr [rbx + 8]"])
    P(L, 0x43D1C0, ["lock dec qword ptr [rdi + 8]", "mov esi, 0x18", "mov edx, 8"])
    P(L, 0x43D6B0, ["mov rsi, qword ptr [rbx + 0x18]", "mov rdi, qword ptr [rbx + 0x20]", "lock dec qword ptr [rbx + 8]", "mov esi, 0x60"])
    need(len(mac_equal(L, a, r"^core::ptr::drop_glue::<<graphwarrust::graphwar_game_server::GameServerData>::subscribe_to_room_info_updates::\{closure#0\}>$")) == 1, "081 mac equal")
    row.owner = row.owner + ";vtable 0x956120+0"
    row.detail = (
        "FDE sha256[:16]=%s size=%#x. Drops the 24B 3-capture closure of GameServerData::subscribe_to_room_info_updates: +0 Rc (non-atomic dec -> 0x525410 "
        "module-container table drop), +8 Arc (0x43d1c0, ArcInner 0x18), +0x10 Arc (0x43d6b0, byte buffer + ArcInner 0x60). Word +0 of vtable 0x956120, "
        "paired with shim #076 (0x45df60) and Box<closure> drop 0x45ef60; equal-constant match on both Windows (%#x) and macOS (%#x), plus Android %#x. %s."
        % (f[0], f[1], wdg[0][0], D, avt[0], ref_summary(r))
    )

    # ---- #079: Result<GameInfo, serde_json::Error>
    a = 0x45EB10
    row, r, f = mk(
        "079", a, "na:other", "drop-glue",
        "core::ptr::drop_in_place<core::result::Result<graphwarrust::graphwar_game_info::GameInfo, serde_json::error::Error>> [by-value (cap, ptr/err) pair]",
    )
    P(L, a, [
        "neg rax", "mov rax, qword ptr [rbx]", "cmp rax, 1", "mov rsi, qword ptr [rbx + 0x10]",
        "mov rdi, qword ptr [rbx + 8]", "lea rdi, [rbx + 8]", "call 0x45f160", "mov esi, 0x28", "mov edx, 8", "mov edx, 1",
    ])
    wg = win_equal(L, a, r"^core::ptr::drop_in_place<")
    need(len(wg) == 1 and "Result<graphwarrust::graphwar_game_info::GameInfo,serde_json::error::Error>" in wg[0][1], "079 unique win match")
    need(r["owners"] == [0x457790] and "src/graphwar_lan_broadcaster_v6.rs" in L.fn_locs[0x457790], "079 sole caller 0x457790")
    row.detail = (
        "FDE sha256[:16]=%s size=%#x. Scalarized 2-reg drop (rdi=niche word, rsi=ptr): rdi==i64::MIN (`neg rax; jo`) selects Err(serde_json::Error = "
        "Box<ErrorImpl>, 0x28B align 8: tag 0 frees Box<str>, tag 1 calls io::Error drop #083 0x45f160, then frees 0x28 box); otherwise Ok(GameInfo), freeing "
        "its sole heap field room_name:String (dealloc(rsi, rdi, 1)). Sole caller is GraphwarLanBroadcasterV6::process 0x457790 (4 sites); unique equal-constant "
        "symbol across the entire same-rustc Windows DLL is drop_in_place<Result<GameInfo, serde_json::error::Error>> at %#x. %s."
        % (f[0], f[1], wg[0][0], ref_summary(r))
    )

    # ---- #085: FunctionState (refutes historical MathFunction lead)
    a = 0x45FD30
    row, r, f = mk("085", a, "na:other", "drop-glue",
                   "core::ptr::drop_in_place<graphwarrust::graphwar_function_manager::FunctionState>")
    P(L, a, [
        "mov rsi, qword ptr [rdi]", "mov rdi, qword ptr [rbx + 8]", "shl rsi, 4",
        "mov rsi, qword ptr [rbx + 0x18]", "jle 0x45fd67", "mov rdi, qword ptr [rbx + 0x20]",
        "mov rsi, qword ptr [rbx + 0x30]", "jle 0x45fd7f", "mov rdi, qword ptr [rbx + 0x38]",
        "mov rsi, qword ptr [rbx + 0x48]", "jle 0x45fd9c", "mov rdi, qword ptr [rbx + 0x50]",
    ])
    need(r["owners"] == [0x455E30, 0x51A750], "085 closed 2-caller set")
    need("src/graphwar_function_manager.rs" in L.fn_locs[0x455E30] and "src/graphwar_function_evolutionator.rs" in L.fn_locs[0x51A750], "085 caller Locations")
    wf = W.find(r"drop_in_place<graphwarrust::graphwar_function_manager::FunctionState>$")
    mf = M.find(r"drop_glue::<graphwarrust::graphwar_function_manager::FunctionState>$")
    need(len(wf) >= 2 and len(mf) >= 2, "085 FunctionState symbols")
    row.detail = (
        "FDE sha256[:16]=%s size=%#x. Exact 4-field FunctionState destructor (refuting old MathFunction lead): +0x00 MathFunction Vec<FunctionToken> "
        "(`test; je`, stride 16, align 8), +0x18 function_text:Option<String> (`test; jle` skipping both cap==0 and None niche i64::MIN, align 1), +0x30 "
        "corrected_function_text:Option<String> (`test; jle`, align 1), +0x48 points:Option<Vec<(f64,f64)>> (`test; jle`, stride 16, align 8). Closed "
        "2-caller set: FunctionManager::set_function 0x455e30 and FunctionEvolutionator::score_function 0x51a750 (dropping previous Option<FunctionState> "
        "from HashMap::insert 0x4413b0 after i64::MIN None check); corroborated by Windows (%s) and macOS (%s). %s."
        % (f[0], f[1], ",".join(hex(x) for x, _ in wf), ",".join(hex(x) for x, _ in mf), ref_summary(r))
    )

    # ---- #118: GraphwarGameStateManager::queue_end_turn_trigger::{closure#0} vtable shim (5-image vtable + LSDA proof)
    V2 = 0x959350
    need(
        V2 not in L.rel and L.u64(V2) == 0 and L.u64(V2 + 8) == 0 and L.u64(V2 + 16) == 1
        and L.word(V2 + 24) == 0x47B190 and L.word(V2 + 32) == 0x4759F0,
        "Linux vtable 0x959350 layout",
    )
    need(sorted(L.rip.get(V2, [])) == [0x472710, 0x47324C] and {L.ctx.owner(x) for x in L.rip.get(V2, [])} == {0x472470}, "0x959350 lea sites")
    need("src/graphwar_game_state_manager.rs" in L.fn_locs[0x472470], "0x472470 Location")
    # LSDA proof on 0x472470: 0x472710 has lpad=None (normal install), 0x47324c is inside lpad 0x473249 for cs 0x4726f3..0x4726fd
    cs_472 = L.lsdas.get(0x472470, [])
    need(any(lo <= 0x472710 < hi and lp is None for lo, hi, lp, _ in cs_472), "0x472710 normal-path LSDA check")
    need(
        any(lo == 0x4726F3 and hi == 0x4726FD and lp == 0x473249 for lo, hi, lp, _ in cs_472)
        and 0x47324C in L.reachable(0x472470, [0x473249]) and 0x47324C not in L.reachable(0x472470, [0x472470]),
        "0x47324c LSDA lpad 0x473249 check",
    )
    q_sh = M.find(r"^<<graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager>::queue_end_turn_trigger::\{closure#0\} as core::ops::function::FnOnce<\(&mut graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager,\)>>::call_once::\{shim:vtable#0\}$")
    q_cl = M.find(r"^<graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager>::queue_end_turn_trigger::\{closure#0\}$")
    q_sha = M.find(r"GraphwarGameStateManager>::queue_end_turn_trigger::\{closure#0\} as core::ops::function::FnOnce.*::call_once::\{shim:vtable#0\}$", "arm64")
    need(len(q_sh) == 1 and len(q_cl) == 1 and len(q_sha) == 1, "mac queue_end_turn_trigger symbols")
    qs, qc = q_sh[0][0], q_cl[0][0]
    need(M.vtable_at_shim(qs) == (0, 0, 1, qs, qc) and M.targets(qs) == [qc], "mac x86_64 vtable 118")
    q_vta = M.vtable_at_shim(q_sha[0][0], "arm64")
    need(q_vta is not None and q_vta[:4] == (0, 0, 1, q_sha[0][0]), "mac arm64 vtable 118")
    wq = W.find(r"queue_end_turn_trigger::\{\{closure\}\}$")
    need(len(wq) == 1, "win queue_end_turn_trigger closure")
    wvt2 = W.vtable_for_body(wq[0][0])
    need(wvt2 == (0, 0, 1, wvt2[3], wq[0][0]) and any("FnOnce::call_once" in n for n in W.names[wvt2[3]]), "win vtable 118")
    aq = A.find(r"^graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager::queue_end_turn_trigger::\{\{closure\}\}$")
    need(len(aq) == 1, "android queue_end_turn_trigger closure")
    avt2_addr, avt2 = A.vtable_for_body(aq[0][0])
    need(avt2 is not None and avt2[:3] == (0, 0, 1) and avt2[4] == aq[0][0] and any("FnOnce::call_once{{vtable.shim}}" in s for s in A.by_addr[avt2[3]]), "android vtable 118")
    ratio_m = difflib.SequenceMatcher(None, _lin_feats(L, 0x4759F0)[0], M.feats(qc)[0], autojunk=False).ratio()
    ratio_w = difflib.SequenceMatcher(None, _lin_feats(L, 0x4759F0)[0], W.feats(wq[0][0])[0], autojunk=False).ratio()
    need(ratio_m >= 0.95 and ratio_w >= 0.95, "118 body similarity")
    a = 0x47B190
    row, r, f = mk(
        "118", a, "na:other", "vtable-shim",
        "<<graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager>::queue_end_turn_trigger::{closure#0} as core::ops::function::FnOnce<(&mut graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager,)>>::call_once::{shim:vtable#0}",
    )
    need(L.lines(a) == ["jmp 0x4759f0"], "118 listing")
    row.owner = "vtable 0x959350+24 (lea sites 0x472710,0x47324c in 0x472470)"
    row.detail = (
        "FDE sha256[:16]=%s size=%#x. Single `jmp 0x4759f0` (0-sized closure FnOnce->FnMut forwarding shim). 5-image vtable parity {0,0,1,shim,closure}: "
        "Linux 0x959350={0,0,1,0x47b190,0x4759f0}, Windows={0,0,1,%#x,%#x}, Android %#x={0,0,1,%#x,%#x}, macOS x86_64={0,0,1,%#x,%#x}, macOS arm64="
        "{0,0,1,%#x,%#x}. LSDA of 0x472470 proves 0x472710 is normal install (cs 0x4726fd..0x472828, lpad=None) and 0x47324c is unwind cleanup in lpad "
        "0x473249 (cs 0x4726f3..0x4726fd); body 0x4759f0 skeleton ratio %.2f (Win) / %.2f (Mac). %s."
        % (f[0], f[1], wvt2[3], wvt2[4], avt2_addr, avt2[3], avt2[4], qs, qc, q_vta[3], q_vta[4], ratio_w, ratio_m, ref_summary(r))
    )

    # ---- #121 & #229: Option<JoinHandle<()>>
    P(L, 0x90C7F0, ["mov rdi, qword ptr [rdi]", "jmp qword ptr [@0x9bf8e0]"])
    need(L.imports.get(0x9BF8E0) == "pthread_detach", "pthread_detach import")
    P(L, 0x904590, ["mov byte ptr [rdi], 0", "lock dec qword ptr [rbx + 8]", "mov rdi, qword ptr [rbx + 0x18]"])
    P(L, 0x696570, ["cmp qword ptr [rbx + 0x18], 0", "mov esi, 0x30", "mov edx, 8", "lock dec qword ptr [rbx + 8]"])
    need(L.canon(0x47B5E0) == L.canon(0x520500), "121/229 copies differ")
    mj = mac_equal(L, 0x47B5E0, r"^core::ptr::drop_glue::<core::option::Option<std::thread::join_handle::JoinHandle<\(\)>>>$")
    need(len(mj) >= 1, "mac Option<JoinHandle<()>> witness")
    for idx, a, copy_no in (("121", 0x47B5E0, 1), ("229", 0x520500, 2)):
        row, r, f = mk(idx, a, "na:other", "drop-glue",
                       "core::ptr::drop_in_place<core::option::Option<std::thread::JoinHandle<()>>> [CGU copy %d]" % copy_no)
        P(L, a, [
            "cmp qword ptr [rdi], 0", "add rdi, 0x10", "call qword ptr [@0x9bab48]",
            ("lock dec qword ptr [rax]", 2), "call qword ptr [@0x9bab50]", "jmp qword ptr [@0x9bab58]",
        ])
        need(L.rel.get(0x9BAB48) == 0x90C7F0 and L.rel.get(0x9BAB50) == 0x904590 and L.rel.get(0x9BAB58) == 0x696570, "JoinHandle slots")
        row.detail = (
            "FDE sha256[:16]=%s size=%#x. None-niche check [rdi]==0, else JoinInner<()> drop: 0x90c7f0 -> pthread_detach([rdi+0x10]), atomic dec "
            "Arc<thread::Inner> [rdi+0] (slow path 0x904590), atomic dec Arc<Packet<()>> [rdi+8] (slow path 0x696570: ArcInner 0x30, drops Box<dyn Any+Send> "
            "only on panic Err, 0-byte Ok(())). Canonical twin across #121/#229; equal-constant macOS symbols at %s. %s."
            % (f[0], f[1], ",".join(hex(x) for x, _ in mj), ref_summary(r))
        )

    # ---- #122: Vec<GraphwarShotResult> & #129: Vec<FunctionResult>
    a = 0x47B670
    row, r, f = mk("122", a, "na:other", "drop-glue",
                   "core::ptr::drop_in_place<alloc::vec::Vec<graphwarrust::graphwar_shot_calculator::GraphwarShotResult>>")
    P(L, a, [
        "mov rbx, qword ptr [rdi + 8]", "mov r15, qword ptr [rdi + 0x10]", "mov r14, rdi",
        "add r12, 0x20", "js 0x47b6a0", "je 0x47b6a0", "shl rsi, 4", "mov edx, 8", "shl rsi, 5",
    ])
    need(L.word(MODULES["GraphwarGameStateManager"]) == 0x47CAB0 and r["owners"] == [0x47CAB0], "122 sole caller GameStateManager drop")
    w122 = [h for h in win_equal(L, a, r"drop_in_place<alloc::vec::Vec<") if "GraphwarShotResult" in h[1]]
    m122 = mac_equal(L, a, r"^core::ptr::drop_glue::<alloc::vec::Vec<")
    need(len(w122) >= 3 and m122 and all("GraphwarShotResult" in n for _, n in m122), "122 cross-build witnesses")
    row.detail = (
        "FDE sha256[:16]=%s size=%#x. Vec<GraphwarShotResult> destructor: walks len=[rdi+0x10] 32B enum elements (`add r12,0x20`), testing [elt+0] with "
        "`js` (skips negative enum-niche discriminants of Obstacle/Hit/Miss/Count) and `je` (skips empty Path.points), freeing Path.points (cap*16, align 8), "
        "then frees outer buffer (cap*32, align 8). Sole caller is 0x47cc9f (`lea rdi,[rbx+0x38]`) inside 0x47cab0 (vtable 0x958638+0, "
        "drop_in_place<RefCell<GraphwarGameStateManager>>); equal-constant match on Windows (%d symbols) and macOS (%d symbols). %s."
        % (f[0], f[1], len(w122), len(m122), ref_summary(r))
    )

    a = 0x47BD70
    row, r, f = mk("129", a, "na:other", "drop-glue",
                   "core::ptr::drop_in_place<alloc::vec::Vec<graphwarrust::graphwar_function_evolutionator::FunctionResult>>")
    P(L, a, [
        "mov rbx, qword ptr [rdi + 8]", "mov r15, qword ptr [rdi + 0x10]", "mov r14, rdi",
        "add r12, 0x30", "je 0x47bda0", "shl rsi, 4", "lea rsi, [rax + rax*2]", "mov edx, 8",
    ])
    need(r["owners"] == [0x4785F0, 0x47A300] and "src/graphwar_computer_player_manager.rs" in L.fn_locs[0x4785F0], "129 closed callers")
    w129 = win_equal(L, a, r"^core::ptr::drop_in_place<alloc::vec::Vec<")
    m129 = mac_equal(L, a, r"^core::ptr::drop_glue::<alloc::vec::Vec<")
    need(w129 and all("FunctionResult" in n for _, n in w129) and m129 and all("FunctionResult" in n for _, n in m129), "129 cross-build witnesses")
    row.detail = (
        "FDE sha256[:16]=%s size=%#x. Vec<FunctionResult> destructor: walks len=[rdi+0x10] 48B struct elements (`add r12,0x30`, `je` only — no enum niche), "
        "freeing each non-empty leading MathFunction Vec (cap*16, align 8), then frees outer buffer (cap*48, align 8). Closed 2-caller set: "
        "ComputerPlayerManager::handle_tick 0x4785f0 and computer_function_thread 0x47a300; unanimous equal-constant match on Windows (%d symbols) and "
        "macOS (%d symbols). %s."
        % (f[0], f[1], len(w129), len(m129), ref_summary(r))
    )

    # ---- #217: Box<dyn Trait>
    a = 0x5010F0
    row, r, f = mk("217", a, "na:other", "drop-glue",
                   "core::ptr::drop_in_place<alloc::boxed::Box<dyn Trait>> [by-value (data, vtable) fat-ptr; Trait=erased/undetermined across 8 UI/controller callers]")
    need(L.lines(a)[:5] == ["push r15", "push r14", "push rbx", "mov r14, rsi", "mov rbx, rdi"], "217 prologue")
    P(L, a, ["mov rax, qword ptr [rsi]", "call rax", "mov rsi, qword ptr [r14 + 8]", "mov rdx, qword ptr [r14 + 0x10]", "jmp qword ptr [@0x9ba5a0]"])
    wb = win_equal(L, a, r"drop_in_place<alloc::boxed::Box<dyn ")
    need(len(wb) >= 10, "217 windows Box<dyn> witnesses")
    row.detail = (
        "FDE sha256[:16]=%s size=%#x. Generic trait-object Box<dyn _> fat-pointer destructor (rdi=data, rsi=vtable): calls vtable[0](data) if non-null, "
        "then if size=vtable[1]!=0 tail-jumps dealloc(data, size, align=vtable[2]) (plus unwind pad freeing data before _Unwind_Resume). Bytecode is "
        "completely trait-erased and ICF-shared across 21 call sites in 8 controller/UI functions (RootNode::ready 0x3a2e10, LobbyControl::new 0x3ef990, "
        "FunctionButtonManager::new 0x3f0270, SetupControl 0x4c4c20/0x4cf670, ReplayScreenControl 0x4c6f40, PlayerScreenControl 0x4f57d0, LanVBox 0x4f90b0); "
        "%d same-rustc Windows drop_in_place<Box<dyn ..>> symbols share identical constants. %s."
        % (f[0], f[1], len(wb), ref_summary(r))
    )

    # ---- #233, #234, #235, #244, #245: alloc::rc::Weak
    need(A.find(r"^<alloc::rc::Weak<T,A> as core::ops::drop::Drop>::drop$"), "android Weak::drop symbol")
    weak_specs = [
        ("233", 0x520DB0, 0x60, "na:std-mono", "spec-rc", False,
         "<alloc::rc::Weak<core::cell::RefCell<M>> as core::ops::drop::Drop>::drop [by-value ptr; RcBox 0x60; 8-way ICF across 80B-RefCell managers]",
         "Closed 8-manager ICF set (RcBox 0x60 = 16 + 80B RefCell): called directly by GraphwarTickHandler::new 0x519690 (2 sites), GraphwarEffectManager::new "
         "0x519ba0 (2 sites), and 6-caller Rc::new_cyclic_in 0x522890 (2 sites, called by Rank/Player/Soldier/Target/EntityEffect/ComputerPlayerManager::new)"),
        ("234", 0x520FE0, 0xA8, "na:std-mono", "spec-rc", False,
         "<alloc::rc::Weak<core::cell::RefCell<graphwarrust::graphwar_play_screen_control::GraphwarPlayScreenControl>> as core::ops::drop::Drop>::drop [by-value ptr; RcBox 0xa8]",
         "1-to-1 proven T=RefCell<GraphwarPlayScreenControl>: sole caller 0x522070 (2 sites, Location src/graphwar_play_screen_control.rs) is Rc::new_cyclic_in "
         "whose sole caller is GraphwarPlayScreenControl::new 0x3dc7f0 (Location src/graphwar_play_screen_control.rs); unique 0xa8 Weak on macOS"),
        ("235", 0x521320, 0x58, "na:other", "drop-glue", True,
         "core::ptr::drop_in_place<alloc::rc::Weak<core::cell::RefCell<graphwarrust::graphwar_local_player_manager::GraphwarLocalPlayerManager>>> [by-ref; RcBox 0x58]",
         "1-to-1 proven T=RefCell<GraphwarLocalPlayerManager>: RcBox 0x58 = 16 + 72B, and 72 is the UNIQUE RefCell size among all 25 module-container vtables "
         "(0x958398+8==72); word +0 of 3 size-8/align-8 closure vtables (0x962ba8,0x962bd0,0x962bf8) built in 0x517690 whose +24 shims (0x5203b0,0x520420,0x520020) "
         "plus 0x517690 form the entire 4-caller set; unique 0x58 Weak on macOS"),
        ("244", 0x527EE0, 0x38, "na:other", "drop-glue", True,
         "core::ptr::drop_in_place<alloc::rc::Weak<core::cell::RefCell<T>>> [by-ref; RcBox 0x38; 4-way ICF: T in {GraphwarTeamManager, GraphwarTurnManager, GraphwarModeManager, GraphwarPlayerScreenControl}]",
         "Closed 4-type ICF set (RcBox 0x38 = 16 + 40B RefCell): 15 callers = TeamManager::new 0x3c1fc0 + shims 0x3c7250/0x3c72c0, TurnManager::new 0x463790 + "
         "shims 0x47aca0/0x47af60, PlayerScreenControl::load_items 0x4f57d0 + shims 0x4ffdd0/0x500000/0x500480, and 5 WeakCaller specializations "
         "(0x3d10e0 PlayerScreenControl, 0x3d1d00 TeamManager, 0x3d1c10/0x3d2ed0 TurnManager, 0x3d2990 ModeManager); identical 4-type set on macOS"),
        ("245", 0x527F00, 0x90, "na:other", "drop-glue", True,
         "core::ptr::drop_in_place<alloc::rc::Weak<core::cell::RefCell<graphwarrust::graphwar_color_manager::GraphwarColorManager>>> [by-ref; RcBox 0x90]",
         "1-to-1 proven T=RefCell<GraphwarColorManager>: RcBox 0x90 = 16 + 128B, and 128 is the UNIQUE RefCell size among all 25 module-container vtables "
         "(0x9583b8+8==128); closed 5-caller set = ColorManager::new 0x465620 (Location src/graphwar_color_manager.rs), its 2 callback shims 0x47b120/0x47b210, "
         "and their 2 WeakCaller<GraphwarColorManager> targets 0x3d12c0/0x3d2c30; unique 0x90 Weak on macOS"),
    ]
    # Programmatic checks on the Weak claims
    need(L.refs(0x522070)["owners"] == [0x3DC7F0] and "src/graphwar_play_screen_control.rs" in L.fn_locs[0x3DC7F0], "234 caller chain")
    need(len(L.refs(0x522890)["owners"]) == 6, "233 6-manager Rc::new_cyclic_in")
    need([n for n, v in MODULES.items() if L.u64(v + 8) == 72] == ["GraphwarLocalPlayerManager"], "235 unique 72B manager")
    need([n for n, v in MODULES.items() if L.u64(v + 8) == 128] == ["GraphwarColorManager"], "245 unique 128B manager")
    for vt, sh in ((0x962BA8, 0x5203B0), (0x962BD0, 0x520420), (0x962BF8, 0x520020)):
        need(L.word(vt) == 0x521320 and L.u64(vt + 8) == 8 and L.u64(vt + 16) == 8 and L.word(vt + 24) == sh, "235 vtable %#x" % vt)
    need("src/graphwar_color_manager.rs" in L.fn_locs[0x465620], "245 ColorManager::new Location")
    for fn in (0x3C1FC0, 0x463790, 0x4F57D0, 0x3D10E0):
        need(bool(L.fn_locs[fn]), "244 caller %#x Location" % fn)

    for idx, a, size, cls, sub, byref, sym, proof in weak_specs:
        row, r, f = mk(idx, a, cls, sub, sym)
        lines = (["mov rdi, qword ptr [rdi]"] if byref else []) + [
            "cmp rdi, -1", "dec qword ptr [rdi + 8]", "mov esi, %#x" % size, "mov edx, 8", "jmp qword ptr [@0x9ba5a0]",
        ]
        P(L, a, lines)
        need(len(L.lines(a)) == len(lines) + 3, "%s listing length" % idx)
        mw = mac_equal(
            L, a,
            r"^(<alloc::rc::Weak<core::cell::RefCell<.*>> as core::ops::drop::Drop>::drop|core::ptr::drop_glue::<alloc::rc::Weak<core::cell::RefCell<.*>>>)$",
        )
        mts = sorted({re.sub(r".*RefCell<graphwarrust::\w+::(\w+)>.*", r"\1", n) for _a, n in mw})
        need(bool(mts), "%s macOS Weak witnesses" % idx)
        row.detail = (
            "FDE sha256[:16]=%s size=%#x. Exact non-atomic alloc::rc::Weak release: sentinel check ptr==-1, non-atomic `dec qword [ptr+8]` (vs `lock dec` in "
            "Arc::Weak 0x43d1c0), on zero tail-jmp dealloc(ptr, %#x, 8). %s; macOS equal-constant Weak set={%s}. %s."
            % (f[0], f[1], size, proof, ",".join(mts), ref_summary(r))
        )


def build(L: Linux):
    common_proofs(L)
    rows = {}
    mutex_rows(L, rows)
    other_rows(L, rows)
    need({k: v.addr for k, v in rows.items()} == ASSIGNED, "row set differs from assigned 33 idx/addr pairs")
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true", help="regenerate re/fixtures/audit194_g4_dropmutex.tsv")
    ap.add_argument("--check", action="store_true", help="verify all binary assertions and compare the TSV")
    ap.add_argument("--dump", action="store_true", help="print TSV to stdout")
    args = ap.parse_args()

    L = Linux()
    rows = build(L)
    ordered = [rows[k] for k in sorted(rows)]
    text = HEADER + "\n" + "\n".join(r.tsv() for r in ordered) + "\n"

    if args.dump:
        sys.stdout.write(text)
    if FAILS:
        for f in sorted(set(FAILS)):
            print("FAIL:", f, file=sys.stderr)
        return 1
    if args.write:
        TSV.write_text(text, encoding="utf-8")
    if args.check:
        if not TSV.exists():
            print("FAIL: missing %s" % TSV, file=sys.stderr)
            return 1
        cur = TSV.read_text(encoding="utf-8")
        if cur != text:
            print("FAIL: %s differs from regenerated output (run --write)" % TSV, file=sys.stderr)
            return 1
        by_cls = collections.Counter((r.cls, r.sub) for r in ordered)
        res = sum(1 for r in ordered if r.verdict == "resolved")
        unr = sum(1 for r in ordered if r.verdict != "resolved")
        print(
            "OK: audit194_g4_dropmutex verified %d rows (resolved=%d, unresolved=%d): %s"
            % (len(ordered), res, unr, ", ".join("%s/%s=%d" % (c, s, n) for (c, s), n in sorted(by_cls.items())))
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
