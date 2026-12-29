#!/usr/bin/env python3
"""audit194_g6_libs.py -- independent binary audit of 68 library-instance rows (Group 6).

Re-derives every verdict from Linux x86-64 ELF + macOS universal (x86_64/arm64) v0 symbols
(never trusts historical triage ledgers). Usage: `--check` or `--write`.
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

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import macos_symbols as ms  # noqa: E402
TSV = ROOT / "re" / "fixtures" / "audit194_g6_libs.tsv"
HEADER = ("idx\taddr\tverdict\tproposed_cls\tproposed_sub\tconcrete_symbol\towner_or_caller\t"
          "evidence_grade\tevidence_detail\tunresolved_reason")


def find_reference():
    cands = ([Path(os.environ["GW2_REFERENCE"])] if os.environ.get("GW2_REFERENCE") else []) + [ROOT / ".reference"]
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--git-common-dir"], capture_output=True, text=True).stdout.strip()
        if out:
            cands.append((ROOT / out).resolve().parent / ".reference")
    except OSError:
        pass
    for c in cands:
        if (c / "game" / "libgraphwarrust.so").exists():
            return c
    sys.exit("cannot locate .reference/game/libgraphwarrust.so (set GW2_REFERENCE)")


REF = find_reference()
LIN = REF / "game" / "libgraphwarrust.so"
LINUX_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
MACP = REF / "macos" / "libgraphwarrust-x86_64.dylib"
MACP_ARM = REF / "macos" / "libgraphwarrust-arm64.dylib"


def require(cond, msg=""):
    if not cond:
        raise AssertionError(msg)


# ----------------------------------------------------------------------------- Linux ELF
class Elf:
    def __init__(self, path):
        d = self.d = Path(path).read_bytes()
        require(hashlib.sha256(d).hexdigest() == LINUX_SHA256, "unexpected Linux ELF SHA-256")
        shoff, = struct.unpack_from("<Q", d, 0x28)
        shent, shnum, shstr = struct.unpack_from("<HHH", d, 0x3A)
        raw = [struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * shent) for i in range(shnum)]
        so = raw[shstr][4]
        self.secs = {d[so + r[0]:d.index(b"\0", so + r[0])].decode(): dict(addr=r[3], off=r[4], size=r[5]) for r in raw}
        phoff, = struct.unpack_from("<Q", d, 0x20)
        phent, phnum = struct.unpack_from("<HH", d, 0x36)
        self.segs = [(va, off, fsz) for i in range(phnum)
                     for t, _, off, va, _, fsz, _, _ in [struct.unpack_from("<IIQQQQQQ", d, phoff + i * phent)] if t == 1]
        ds, st = self.secs[".dynsym"], self.secs[".dynstr"]
        syms = [d[st["off"] + nm:d.index(b"\0", st["off"] + nm)].decode()
                for i in range(ds["size"] // 24) for nm, in [struct.unpack_from("<I", d, ds["off"] + i * 24)]]
        self.rela = {}
        for sec in (".rela.dyn", ".rela.plt"):
            if sec in self.secs:
                r = self.secs[sec]
                for i in range(r["size"] // 24):
                    off, info, add = struct.unpack_from("<QQq", d, r["off"] + i * 24)
                    self.rela[off] = (info & 0xFFFFFFFF, syms[info >> 32] if info >> 32 else "", add)
        h = self.secs[".eh_frame_hdr"]
        n, = struct.unpack_from("<I", d, h["off"] + 8)
        self.fde_hdr = {h["addr"] + struct.unpack_from("<i", d, h["off"] + 12 + 8 * i)[0]:
                        h["addr"] + struct.unpack_from("<i", d, h["off"] + 16 + 8 * i)[0] for i in range(n)}
        self.starts, self.md, self._scan = sorted(self.fde_hdr), Cs(CS_ARCH_X86, CS_MODE_64), None
        self.md.detail = True

    def fde_range(self, a):
        if a not in self.fde_hdr:
            return None
        fde_va = self.fde_hdr[a]
        ef = self.secs[".eh_frame"]
        fde_off = ef["off"] + (fde_va - ef["addr"])
        _, _, pc_rel, pc_rng = struct.unpack_from("<IIii", self.d, fde_off)
        pc_begin = fde_va + 8 + pc_rel
        return (pc_begin, pc_begin + pc_rng)

    def rd(self, va, n):
        for v, o, f in self.segs:
            if v <= va < v + f:
                return self.d[o + va - v:o + va - v + n]
        raise KeyError(hex(va))

    def u64(self, va):
        return int.from_bytes(self.rd(va, 8), "little")

    def fn_of(self, a):
        return self.starts[bisect.bisect_right(self.starts, a) - 1]

    def fde_body(self, a):
        """Full FDE instruction list without the 0x1000 cap of `body`."""
        rng = self.fde_range(a)
        require(rng is not None, "missing FDE for %x" % a)
        return list(self.md.disasm(self.rd(rng[0], rng[1] - rng[0]), rng[0]))

    def panic_loc(self, loc_va):
        """Decode a static core::panic::Location {file: &str, line: u32, col: u32} via .rela.dyn."""
        r = self.rela.get(loc_va)
        if not r or r[0] != 8:
            return None
        ln, line, col = struct.unpack("<QII", self.rd(loc_va + 8, 16))
        if not (4 <= ln <= 240 and 1 <= line < 100000 and 1 <= col < 4096):
            return None
        try:
            s = self.rd(r[2], ln).decode("ascii")
        except (KeyError, UnicodeDecodeError):
            return None
        return (s, line, col) if s.endswith(".rs") else None

    def fn_locs(self, a):
        """All static panic::Location records referenced via RIP-relative lea inside FDE `a`."""
        out = {}
        for i in self.fde_body(a):
            sl = self.slot_of(i)
            if i.mnemonic == "lea" and sl and sl in self.rela:
                loc = self.panic_loc(sl)
                if loc:
                    out[sl] = loc
        return out

    def body(self, a):
        """Instructions of the function body at `a` (cut at first int3 padding)."""
        k = bisect.bisect_right(self.starts, a)
        nxt = self.starts[k] if k < len(self.starts) else a + 0x400
        lim = min(max(nxt - a, 1), 0x1000)
        out = []
        for i in self.md.disasm(self.rd(a, lim), a):
            if i.mnemonic == "int3":
                break
            out.append(i)
        return out

    def slot_of(self, i):
        for op in i.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                return i.address + i.size + op.mem.disp
        return None

    def plt(self, a):
        """Import name if `a` is a PLT stub (jmp *GOT)."""
        try:
            ins = list(self.md.disasm(self.rd(a, 8), a))[:1]
        except KeyError:
            return None
        for i in ins:
            if i.mnemonic == "jmp":
                s = self.slot_of(i)
                r = self.rela.get(s) if s else None
                if r and r[1]:
                    return r[1]
        return None

    def calls(self, a, ins=None):
        """Callee descriptors: 'd:<va>' direct, 'g:<va>' GOT-resolved, 'p:<name>' import."""
        out = []
        for i in ins if ins is not None else self.body(a):
            if i.mnemonic not in ("call", "jmp"):
                continue
            op = i.operands[0]
            if op.type == X86_OP_IMM:
                t = op.imm
                if a <= t < a + 0x1000 and i.mnemonic == "jmp":
                    continue
                n = self.plt(t)
                out.append("p:" + n if n else "d:%x" % t)
            elif op.type == X86_OP_MEM:
                s = self.slot_of(i)
                r = self.rela.get(s) if s else None
                if r and r[1]:
                    out.append("p:" + r[1])
                elif r and r[0] == 8:
                    out.append("g:%x" % r[2])
        return out

    def scan(self):
        if self._scan is None:
            t = self.secs[".text"]
            md = Cs(CS_ARCH_X86, CS_MODE_64)
            md.skipdata = True
            direct, gotref, lea = (collections.defaultdict(list) for _ in range(3))
            for ad, sz, m, o in md.disasm_lite(self.rd(t["addr"], t["size"]), t["addr"]):
                if m in ("call", "jmp") and o.startswith("0x"):
                    direct[int(o, 16)].append((ad, m))
                elif "rip" in o:
                    s = o[o.index("rip") + 3:].split("]")[0].replace(" ", "")
                    try:
                        tg = ad + sz + (int(s, 16) if s[0] == "+" else -int(s[1:], 16))
                    except ValueError:
                        continue
                    if m in ("call", "jmp"):
                        gotref[tg].append((ad, m))
                    elif m == "lea":
                        lea[tg].append(ad)
            rev = collections.defaultdict(list)
            for s, (t_, _, add) in self.rela.items():
                if t_ == 8:
                    rev[add].append(s)
            self._scan = (direct, gotref, lea, rev)
        return self._scan

    def callers(self, a):
        """Sorted unique (caller_fn_start, kind) for direct calls, GOT calls and lea/data refs."""
        direct, gotref, lea, rev = self.scan()
        out = set()
        for c, m in direct.get(a, []):
            out.add((self.fn_of(c), "call" if m == "call" else "jmp"))
        for s in rev.get(a, []):
            for c, m in gotref.get(s, []):
                out.add((self.fn_of(c), "got-" + m))
            for c in lea.get(s, []):
                out.add((self.fn_of(c), "got-lea"))
            out.add((s, "data-slot"))
        for c in lea.get(a, []):
            out.add((self.fn_of(c), "lea"))
        return sorted(out)

    def strings(self, a, ins=None):
        """(text) for each rip-relative lea into rodata followed by `mov e?x, len`."""
        ins = ins if ins is not None else self.body(a)
        res = []
        for k, i in enumerate(ins):
            if i.mnemonic == "lea" and self.slot_of(i) and self.slot_of(i) not in self.rela:
                s = self.slot_of(i)
                for j in ins[k + 1:k + 5]:
                    if j.mnemonic == "mov" and j.op_str.split(",")[0] in ("esi", "edx", "ecx", "r8d") \
                            and j.operands[1].type == X86_OP_IMM and 1 <= j.operands[1].imm <= 40:
                        try:
                            t = self.rd(s, j.operands[1].imm)
                            if all(32 <= c < 127 for c in t):
                                res.append(t.decode())
                        except KeyError:
                            pass
                        break
        return res

    def class_name(self, g):
        """Class-name literal behind a godot-rust `ClassId::__cached` style getter."""
        init = next(int(i.op_str, 16) for i in self.md.disasm(self.rd(g, 0x40), g)
                    if i.mnemonic == "call" and i.op_str.startswith("0x"))
        vt = None
        for i in self.md.disasm(self.rd(init, 0x40), init):
            if i.mnemonic == "lea" and i.op_str.startswith("rcx, [rip"):
                vt = self.slot_of(i)
                break
        shim = self.rela[vt + 24][2]
        s = n = None
        for i in self.md.disasm(self.rd(shim, 0x30), shim):
            if i.mnemonic == "lea" and i.op_str.startswith("rdi, [rip"):
                s = self.slot_of(i)
            if i.mnemonic == "mov" and i.op_str.startswith("esi,"):
                n = i.operands[1].imm
        return self.rd(s, n).decode()


# ----------------------------------------------------------------------------- macOS slice
class Mac:
    def __init__(self, path):
        d = Path(path).read_bytes()
        if struct.unpack_from(">I", d)[0] == 0xCAFEBABE:
            for i in range(struct.unpack_from(">I", d, 4)[0]):
                cpu, _, off, size, _ = struct.unpack_from(">5I", d, 8 + 20 * i)
                if cpu == 0x01000007:
                    d = d[off:off + size]
                    break
        self.d, ncmds, off, syms, all_syms = d, struct.unpack_from("<I", d, 16)[0], 32, {}, collections.defaultdict(list)
        for _ in range(ncmds):
            cmd, sz = struct.unpack_from("<II", d, off)
            if cmd == 2:
                so, ns, sto, _ = struct.unpack_from("<IIII", d, off + 8)
                for i in range(ns):
                    strx, typ, _, _, val = struct.unpack_from("<IBBHQ", d, so + 16 * i)
                    if typ & 0xE == 0xE and val:
                        nm = d[sto + strx:d.index(b"\0", sto + strx)].decode(errors="replace")
                        all_syms[val].append(nm)
                        syms.setdefault(val, nm)
            off += sz
        self.syms, self.all_syms, self.addrs = syms, all_syms, sorted(syms)
        self.md, self._dem, self._dem_all = Cs(CS_ARCH_X86, CS_MODE_64), {}, {}

    def demangle(self, va):
        if va not in self._dem:
            r = subprocess.run(["c++filt", "--format", "rust"], input=self.syms[va][1:], text=True, capture_output=True).stdout.strip()
            self._dem[va] = re.sub(r"\[[0-9a-f]{16}\]", "", r)
        return self._dem[va]

    def demangle_all(self, va):
        if va not in self._dem_all:
            r = subprocess.run(["c++filt", "--format", "rust"], input="\n".join(nm[1:] for nm in self.all_syms[va]),
                               text=True, capture_output=True).stdout.splitlines()
            self._dem_all[va] = [re.sub(r"\[[0-9a-f]{16}\]", "", x.strip()) for x in r if x.strip()]
        return self._dem_all[va]

    def insns(self, va, size=0x60):
        return list(self.md.disasm(self.d[va:va + size], va))

    def mnems(self, va):
        k = bisect.bisect_right(self.addrs, va)
        end = self.addrs[k] if k < len(self.addrs) else va + 0x400
        ms = [i.mnemonic for i in self.md.disasm(self.d[va:va + min(end - va, 0x4000)], va)]
        while ms and ms[-1] == "int3":
            ms.pop()
        return ms


def ratio(a, b):
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


# ----------------------------------------------------------------------------- label table
def module_labels():
    """Owner labels only (never used for verdicts): function_coverage.tsv primary, else module_funcs.tsv."""
    mods, primary = collections.defaultdict(list), {}
    p = ROOT / "re" / "fixtures" / "module_funcs.tsv"
    if p.exists():
        for ln in p.read_text(encoding="utf8").splitlines()[1:]:
            f = ln.split("\t")
            if len(f) == 2 and f[1].startswith("0x"):
                m, a = f[0].replace(".rs", ""), int(f[1], 16)
                if m not in mods[a]:
                    mods[a].append(m)
    fc = ROOT / "re" / "fixtures" / "function_coverage.tsv"
    if fc.exists():
        for ln in fc.read_text(encoding="utf8").splitlines():
            f = ln.split("\t")
            if ln and not ln.startswith("#") and len(f) >= 4 and f[0].startswith("0x") and f[3]:
                primary[int(f[0], 16)] = f[3].replace(".rs", "")
    out = {a: (ms[0] if len(ms) == 1 else primary.get(a, "+".join(ms))) for a, ms in mods.items()}
    for a, m in primary.items():
        out.setdefault(a, m)
    out[0x515590] = "graphwar_backend"
    return out


class Ctx:
    def __init__(self):
        self.e = Elf(LIN)
        self.m = Mac(MACP)
        self.lab = module_labels()
        self._pins_for_row = []

    def pin(self, lin, mac, sub, minr):
        """Cross-binary single-symbol pin: macOS `mac` must have EXACTLY 1 symbol containing `sub`."""
        nms = self.m.demangle_all(mac)
        require(len(nms) == 1, "mac %x is %d-way ICF (%s); use pin_icf" % (mac, len(nms), nms))
        nm = nms[0]
        require(sub in nm, "mac %x is %s, expected %s" % (mac, nm[:80], sub))
        r = ratio([i.mnemonic for i in self.e.body(lin)], self.m.mnems(mac))
        require(r >= minr, "mac pin %x ratio %.3f < %.2f" % (mac, r, minr))
        self._pins_for_row.append((lin, mac, list(nms)))
        return "mac:%x~%s(r=%.2f)" % (mac, short(nm), r)

    def pin_icf(self, lin, mac, subs, minr):
        """Cross-binary ICF pin: exact set of macOS symbols at `mac` matches `subs`."""
        nms = self.m.demangle_all(mac)
        require(len(nms) == len(subs) and all(any(sub in nm for nm in nms) for sub in subs), "mac %x icf mismatch: %s vs %s" % (mac, nms, subs))
        r = ratio([i.mnemonic for i in self.e.body(lin)], self.m.mnems(mac))
        require(r >= minr, "mac pin %x ratio %.3f < %.2f" % (mac, r, minr))
        self._pins_for_row.append((lin, mac, list(nms)))
        return "mac:%x~%d-way-ICF(%s)(r=%.2f)" % (mac, len(nms), "/".join(subs), r)

    def callers_txt(self, a, skip_data=False):
        cs = [(c, k) for c, k in self.e.callers(a) if not (skip_data and k == "data-slot")]
        fns, slots = sorted({c for c, k in cs if k != "data-slot"}), sorted({c for c, k in cs if k == "data-slot"})
        parts = ["0x%x%s" % (f, "[" + self.lab[f] + "]" if f in self.lab else "") for f in fns[:6]]
        txt = "%d fn: %s%s" % (len(fns), ",".join(parts), ",..." if len(fns) > 6 else "")
        return txt + ("; vtable/GOT data slot " + ",".join("0x%x" % s for s in slots) if slots else "")


def short(nm):
    nm = nm.replace("alloc::vec::Vec<u8>", "Vec<u8>").replace("serde_json::ser::", "")
    return nm if len(nm) <= 95 else nm[:92] + "..."


# ----------------------------------------------------------------------------- constants
SIP_C = [(0x19CF20, (0x736F6D6570736575, 0x6C7967656E657261)),
         (0x19C790, (0x646F72616E646F6D, 0x7465646279746573))]
SIPW = 0x47F520
KEYS_INIT = 0x4D8700
KEYS_INIT_GDEXT = 0x8DBD20
TLS_INDEX = 0x9BA778
CALLABLE_DROPS = (0x3B98A0, 0x4DA870, 0x501E30)
CALLABLE_CTOR = 0x4362F0
EFFECT_NAMES = ["ExplosionEffect", "DeathEffect", "SparkEffect", "AshEffect"]
DISC_NAMES = ["Timer30s", "Timer1m", "Timer2m", "Timer3m", "Timer5m", "TimerInf"]


def mn(ins):
    return [i.mnemonic for i in ins]


def rolset(ins):
    return collections.Counter(i.op_str.split(",")[-1].strip() for i in ins if i.mnemonic == "rol")


def has_imm(ins, mnem, val):
    return any(i.mnemonic in mnem and i.operands and i.operands[-1].type == X86_OP_IMM
               and i.operands[-1].imm & 0xFFFFFFFFFFFFFFFF == val for i in ins)


# ----------------------------------------------------------------------------- checks
# Every checker returns (facts:list[str]) and raises AssertionError on a failed assertion.
def chk_tls(c, a):
    e = c.e
    b = e.body(a)
    require(mn(b) == ["push", "mov", "lea", "call", "cmp", "je", "pop", "ret", "mov", "mov", "mov",
                     "call", "mov", "pop", "ret"], "getter shape differs")
    require(e.slot_of(b[2]) == TLS_INDEX and e.rela[TLS_INDEX][0] == 16, "tls_index not DTPMOD64")
    off = e.u64(TLS_INDEX + 8)
    require(off == 0x1E0, "tls offset %x" % off)
    require(e.plt(b[3].operands[0].imm) == "__tls_get_addr")
    require(b[4].op_str == "byte ptr [rax + 0x10], 0" and b[11].op_str == "0x%x" % KEYS_INIT)
    init = e.body(KEYS_INIT)
    require(any(i.mnemonic == "mov" and i.op_str == "byte ptr [rax + 0x10], 1" for i in init), "no state=1")
    g = [x for x in e.calls(KEYS_INIT) if x.startswith("g:")]
    rk = int(g[0][2:], 16)  # hashmap_random_keys
    require(e.rd(rk, 1))  # reachable
    inner = [x for x in e.calls(rk) if x.startswith("d:")]
    require("p:getrandom" in e.calls(int(inner[0][2:], 16)) or any(
        (e.rela.get(e.slot_of(i)) or (0, ""))[1] == "getrandom"
        for i in e.body(int(inner[0][2:], 16)) if e.slot_of(i)), "no getrandom import")
    cs = [f for f, k in e.callers(a) if k == "call"]
    require(cs, "no callers")
    for f in cs:
        bb = e.body(f)
        k = next(j for j, i in enumerate(bb) if i.mnemonic == "call" and i.op_str == "0x%x" % a)
        win = bb[k + 1:k + 12]
        require(any(i.mnemonic == "inc" and i.op_str == "qword ptr [rax]" for i in win), "no k0+=1 at %x" % f)
        require(any(i.mnemonic in ("movups", "movdqu") and "[rax]" in i.op_str for i in win))
    users = {e.fn_of(x) for x in e.scan()[2][TLS_INDEX]}
    game_copies, gdext_copies = [], []
    for f in sorted(users):
        bb = e.body(f)
        if len(bb) == 15 and mn(bb) == mn(b):
            if bb[11].op_str == "0x%x" % KEYS_INIT:
                game_copies.append(f)
            elif bb[11].op_str == "0x%x" % KEYS_INIT_GDEXT:
                gdext_copies.append(f)
    require(len(game_copies) == 6 and gdext_copies == [0x8D6E70], (game_copies, gdext_copies))
    return ["15-insn getter: lea tls_index 0x%x(DTPMOD64,dtpoff=0x1e0)+__tls_get_addr, byte[+0x10] init flag, cold 0x%x" % (TLS_INDEX, KEYS_INIT),
            "0x%x stores (k0,k1)+state=1 via hashmap_random_keys(getrandom); callers movups+inc qword[rax] (RandomState::new)" % KEYS_INIT,
            "6 game CGU copies calling 0x%x (+1 gdext copy 0x8d6e70->0x%x = 7 total among %d users)" % (KEYS_INIT, KEYS_INIT_GDEXT, len(users))]


def chk_sipw(c, a):
    b = c.e.body(a)
    require(not c.e.calls(a, b), "not a leaf")
    r = rolset(b)
    require(set(r) == {"0xd", "0x10", "0x20", "0x11", "0x15"}, r)
    require(r["0x20"] == 4 and r["0xd"] == 2 and r["0x10"] == 2 and r["0x11"] == 2 and r["0x15"] == 2)
    return ["leaf, %d rol: 2 SipRound copies (rot 13,16,32|17,21,32) = 1 c-round per 8-byte block" % sum(r.values())]


def hash_sig(e, b):
    sig = []
    for k, i in enumerate(b):
        if i.mnemonic == "call" and i.op_str == "0x%x" % SIPW:
            sz = "*"
            for j in reversed(b[max(0, k - 8):k]):
                if j.mnemonic == "mov" and j.op_str.split(",")[0] in ("edx", "rdx"):
                    sz = "%d" % j.operands[1].imm if j.operands[1].type == X86_OP_IMM else "*"
                    break
            sig.append(sz)
    return sig


def chk_hash(c, a, want_sig, key, load_op=None, req_callers=None, exact_callers=None, min_callers=None):
    e = c.e
    b = e.body(a)
    px = [e.slot_of(i) for i in b if i.mnemonic == "pxor" and e.slot_of(i)]
    require(px[:2] == [s for s, _ in SIP_C], "init constants not loaded")
    for s, (q0, q1) in SIP_C:
        require((e.u64(s), e.u64(s + 8)) == (q0, q1), "constant mismatch @%x" % s)
    r = rolset(b)
    require(all(r[k] == 4 for k in ("0xd", "0x10", "0x11", "0x15")) and r["0x20"] >= 7, r)  # 4 SipRounds (1 c + 3 d)
    require(any(i.mnemonic == "xor" and i.operands[1].type == X86_OP_IMM and i.operands[1].imm == 0xFF for i in b), "no v2^=0xff finalisation")
    require(not [x for x in e.calls(a, b) if x != "d:%x" % SIPW], "unexpected callee")
    sig = hash_sig(e, b)
    require(",".join(sig) == want_sig, "write signature %s != %s" % (",".join(sig), want_sig))
    if load_op is not None:
        require(any((i.mnemonic + " " + i.op_str) == load_op for i in b[:20]), "missing key load: %s" % load_op)
    cfns = sorted({f for f, k in e.callers(a) if k != "data-slot"})
    if req_callers is not None:
        require(set(req_callers) <= set(cfns), "missing callers %s in %s" % (req_callers, cfns))
    if exact_callers is not None:
        require(cfns == sorted(exact_callers), "caller set %s != %s" % (cfns, sorted(exact_callers)))
    if min_callers is not None:
        require(len(cfns) == min_callers, "caller count %d != %d" % (len(cfns), min_callers))
    facts = ["init consts v0/v1=0x736f6d6570736575/0x6c7967656e657261, v2/v3=0x646f72616e646f6d/0x7465646279746573 "
             "bit-equal to SipHash spec; %d rol, finalisation v2^=0xff then 3 d-rounds (Sip13)" % sum(r.values()),
             "write calls (size of each, *=caller-supplied len): [%s]" % want_sig, "key: " + key]
    if load_op is not None:
        facts.append("load insn: `%s`" % load_op)
    return facts


def caller_str_args(e, target, ptr_reg="rsi", len_reg="edx"):
    """Extract (caller_fn, literal) pairs for nearest lea ptr_reg,[rip+...] + mov len_reg,imm before calls to target."""
    out = []
    for cf in sorted({f for f, k in e.callers(target) if k != "data-slot"}):
        ins = e.fde_body(cf)
        for k, i in enumerate(ins):
            if i.mnemonic in ("call", "jmp") and i.op_str == "0x%x" % target:
                s = n = None
                for j in reversed(ins[max(0, k - 12):k]):
                    if s is None and j.mnemonic == "lea" and j.op_str.startswith(ptr_reg + ", [rip"):
                        s = e.slot_of(j)
                    if n is None and j.mnemonic == "mov" and j.op_str.startswith(len_reg + ",") \
                            and j.operands[1].type == X86_OP_IMM:
                        n = j.operands[1].imm
                if s is not None and n is not None and 1 <= n <= 48:
                    try:
                        out.append((cf, e.rd(s, n).decode("ascii")))
                    except (KeyError, UnicodeDecodeError):
                        pass
    return out


def chk_ser(c, a, extra, want_fields=(), abi=False):
    e = c.e
    b = e.body(a)
    require(any(i.mnemonic == "cmp" and i.op_str == "byte ptr [rdi + 8], 1" for i in b), "no State::First test")
    require(has_imm(b, ("mov",), 0x2C) and has_imm(b, ("mov",), 0x3A), "no ',' / ':' tokens")
    cl = e.calls(a, b)
    require(cl.count("d:3bdf00") >= 1 and "d:461100" in cl, cl)
    got_fields = {f for _, f in caller_str_args(e, a, "rsi", "edx")}
    for wf in want_fields:
        require(wf in got_fields, "missing caller field literal %r in %s" % (wf, sorted(got_fields)[:10]))
    out = ["Compound field writer: tests State::First byte [rdi+8]==1, writes ',' (0x2c) and ':' (0x3a), "
           "key via 0x3bdf00 (format_escaped_str), Vec<u8> grow 0x461100"] + extra(c, a, b, cl)
    if want_fields:
        out.append("caller JSON fields verified: " + ",".join(sorted(want_fields)))
    if abi:
        out.append("ABI caveat: SerializeStruct::serialize_field delegates to SerializeMap::serialize_entry with identical ABI")
    return out


def x_str(c, a, b, cl):
    require(cl.count("d:3bdf00") == 2, cl)
    require(any(i.address == 0x3CB2B4 and i.mnemonic == "call" and i.op_str == "0x3bdf00" for i in b), "no 2nd 0x3bdf00 at 0x3cb2b4")
    ops = [i.mnemonic + " " + i.op_str for i in b]
    require("mov rdx, qword ptr [r14 + 8]" in ops and "mov rcx, qword ptr [r14 + 0x10]" in ops, "missing String ptr/len loads")
    return ["value alloc::string::String: loads String.ptr=[r14+8], String.len=[r14+0x10], then 2nd call 0x3bdf00 (format_escaped_str) at 0x3cb2b4"]


def x_f64(c, a, b, cl):
    require(has_imm(b, ("movabs",), 0x7FFFFFFFFFFFFFFF) and has_imm(b, ("movabs",), 0x7FF0000000000000))
    require(has_imm(b, ("mov",), 0x6C6C756E) and "g:74eaa0" in cl)
    return ["value f64: |x|<inf test (0x7fff.., 0x7ff0..) else 'null'(0x6c6c756e), finite path via 0x74eaa0 = ryu::pretty::format64 "
            + c.pin(0x74EAA0, 0x3D0BF0, "ryu::pretty::format64", 0.85)]


def x_opt_str(c, a, b, cl):
    require(cl.count("d:3bdf00") == 2, cl)
    require(has_imm(b, ("mov",), 0x6C6C756E), "no 'null' arm")
    niche = [i for i in b if 0x3CB49D <= i.address <= 0x3CB4A2]
    require([i.mnemonic + " " + i.op_str for i in niche] == ["xor eax, eax", "cmp rax, qword ptr [rbx]", "jno 0x3cb4cd"], niche)
    require(any(i.address == 0x3CB4D8 and i.mnemonic == "call" and i.op_str == "0x3bdf00" for i in b), "no 2nd 0x3bdf00 at 0x3cb4d8")
    ops = [i.mnemonic + " " + i.op_str for i in b]
    require("mov rdx, qword ptr [rbx + 8]" in ops and "mov rcx, qword ptr [rbx + 0x10]" in ops, "missing Some(String) ptr/len loads")
    return ["value Option<alloc::string::String>: i64::MIN niche test at 0x3cb49d (xor eax,eax; cmp rax,[rbx]; jno 0x3cb4cd), "
            "'null'(0x6c6c756e) on None, Some loads [rbx+8]/[rbx+0x10] and executes 2nd call 0x3bdf00 (format_escaped_str) at 0x3cb4d8"]


def x_event(c, a, b, cl):
    t = [x for x in cl if x.startswith("d:504640")]
    require(t, cl)
    n = len(c.e.calls(0x504640))
    require(n >= 60, n)
    return ["value tail-jumps (jmp) to 0x504640, a %d-arm variant dispatcher (enum serializer; no mac symbol for the dispatcher itself); "
            "mac matches this Compound body to serialize_entry::<str, GraphwarEvent>" % n]


def x_color(c, a, b, cl):
    require("d:464c00" in cl)
    return ["value tail-jumps to 0x464c00 = " + c.pin(0x464C00, 0x17A980, "GraphwarColor as serde::ser::Serialize", 0.9)]


def x_u32(opt):
    def f(c, a, b, cl):
        require(has_imm(b, ("mov", "cmp"), 0x2710) and has_imm(b, ("mov", "cmp"), 0x5F5E0FF) and \
            has_imm(b, ("mov", "imul", "movabs"), 0xD1B71759), "no u32 itoa constants")
        txt = "value u32: itoa constants 10000/99999999/0xd1b71759 + digit-pair table 0x1be37f"
        if opt:
            require(has_imm(b, ("mov",), 0x6C6C756E))
            txt = "value Option<u32>: 'null' arm + " + txt[len("value u32: "):]
        return [txt]
    return f


def x_effect_type(c, a, b, cl):
    e = c.e
    require(cl.count("d:3bdf00") == 2, cl)
    base = 0x1BE114
    require(any(i.mnemonic == "lea" and e.slot_of(i) == base for i in b), "no jump table 0x1be114")
    names = []
    for k in range(4):
        t = base + struct.unpack("<i", e.rd(base + 4 * k, 4))[0]
        ins = list(e.md.disasm(e.rd(t, 24), t))
        lea_i = next(i for i in ins if i.mnemonic == "lea")
        ln = None
        for x in ins:
            if x.mnemonic == "mov" and x.op_str.startswith("ecx,"):
                ln = x.operands[1].imm
                break
            if x.mnemonic == "jmp":
                tgt = x.operands[0].imm
                ln = next(y.operands[1].imm for y in e.md.disasm(e.rd(tgt, 12), tgt)
                          if y.mnemonic == "mov" and y.op_str.startswith("ecx,"))
                break
        names.append(e.rd(e.slot_of(lea_i), ln).decode())
    require(names == EFFECT_NAMES, names)
    return ["value graphwar_effect_manager::EffectType: 4-entry jump table 0x1be114 -> " + "/".join(names) + " passed to 2nd call 0x3bdf00"]


def chk_de_unit(c, a):
    e = c.e
    b = e.body(a)
    require(has_imm(b, ("movabs",), 0x100002600), "no whitespace mask")
    ch = [i.operands[1].imm for i in b if i.mnemonic == "cmp" and i.operands[1].type == X86_OP_IMM]
    for want in (0x6E, 0x75, 0x6C):
        require(want in ch, "missing %r" % chr(want))
    cl = e.calls(a, b)
    require(len(cl) == 4, cl)
    return ["parse_whitespace (mask 0x100002600) + 'n','u','l','l'; error codes 0x37bd70/0x37ca10/0x37c700",
            "callers: " + c.callers_txt(a)]


def chk_expected(c, a, mac_va=0x195D80):
    e = c.e
    b = e.body(a)
    require(mn(b) == ["mov", "mov", "mov", "mov", "jmp"] and b[1].op_str == "rax, qword ptr [rdi]" \
        and b[2].op_str == "rsi, qword ptr [rdi + 8]", "unexpected shape")
    require(e.calls(a, b) == ["g:74fac0"], e.calls(a, b))
    tb = e.body(0x74FAC0)
    require([i.op_str for i in tb[:3]] == ["rax, qword ptr [rsi + 0x18]", "rsi, rdx", "rax"], "vtable thunk differs")
    require(e.callers(a) == [(0x3E72B0, "lea")], e.callers(a))
    cins = e.fde_body(0x3E72B0)
    k = next(j for j, i in enumerate(cins) if i.mnemonic == "lea" and e.slot_of(i) == a)
    p_sl = next(e.slot_of(i) for i in cins[k + 1:k + 6] if i.mnemonic == "lea" and i.op_str.startswith("rdi, [rip"))
    require(p_sl == 0x1B4407 and b"invalid length " in e.rd(p_sl, 40) and b", expected " in e.rd(p_sl, 40), hex(p_sl))
    require(c.m.demangle_all(mac_va) == ["<&dyn serde::de::Expected as core::fmt::Display>::fmt"], c.m.demangle_all(mac_va))
    require(c.m.demangle_all(0x3D1A30) == ["<dyn serde::de::Expected as core::fmt::Display>::fmt"])
    mins = [i.mnemonic + " " + i.op_str for i in c.m.insns(mac_va, 0x20)]
    require(["mov rdx, rsi", "mov rax, qword ptr [rdi]", "mov rsi, qword ptr [rdi + 8]", "mov rdi, rax"] == mins[2:6] \
        and mins[7] == "jmp 0x3d1a30", mins[:8])
    return ["loads fat ptr [rdi],[rdi+8] -> tail-jmp 0x74fac0 (vtable+0x18 Display thunk)",
            "closed sole ref 0x3e72b0 loads 0x4ffdb0 + 0x1b4407 'invalid length '/', expected '; mac:%x (and twin 0x3d0bd0) -> 0x3d1a30 (refutes false 0x5642a0 ToSocketAddrs)" % mac_va]


def chk_derive_clone(c, a):
    e = c.e
    b = e.body(a)
    require(any(i.mnemonic == "movsxd" and "rax*4" in i.op_str for i in b), "missing jump-table index")
    lea = [i for i in b if i.mnemonic == "lea" and e.slot_of(i) == 0x1BF2A0]
    require(lea, "no jump table 0x1bf2a0")
    arms = {0x1BF2A0 + struct.unpack("<i", e.rd(0x1BF2A0 + 4 * k, 4))[0] for k in range(63)}
    require(all(a <= t < a + len(b) * 8 for t in arms) and len(arms) == 25, len(arms))
    cl = e.calls(a, b)
    require("d:3e8fd0" in cl and "d:3e9050" in cl and cl.count("g:91e260") >= 8)
    require(has_imm(b, ("movabs",), 0x8000000000000000), "no niche xor")
    require([f for f, _ in e.callers(0x3E8FD0)] == [a])
    return ["niche-tagged first word (xor 0x8000..; default arm 0x3e) -> 63-entry jump table 0x1bf2a0 -> 25 distinct arms; arms clone Strings/Vecs "
            "via 0x3e8fd0/0x3e9050 (both called only from here) and 0x91e260 (alloc+memcpy)",
            "compiler-generated Clone: no hand-written logic in any arm; the repo's src enum carries #[derive(Clone)]",
            "callers: " + c.callers_txt(a)]


def chk_derive_ser(c, a):
    e = c.e
    b = e.body(a)
    require(any(i.mnemonic == "movsxd" for i in b))
    names = []
    base = 0x1C6350
    for k in range(6):
        t = base + struct.unpack("<i", e.rd(base + 4 * k, 4))[0]
        ins = list(e.md.disasm(e.rd(t, 24), t))
        j = next(i for i in ins if i.mnemonic == "lea")
        ln = None
        for x in ins:  # length is set before the arm's jmp, or by the shared tail it jumps to
            if x.mnemonic == "mov" and x.op_str.startswith("ecx,"):
                ln = x
                break
            if x.mnemonic == "jmp":
                ln = next(y for y in e.md.disasm(e.rd(x.operands[0].imm, 8), x.operands[0].imm) if y.mnemonic == "mov")
                break
        names.append(e.rd(e.slot_of(j), ln.operands[1].imm).decode())
    cl = e.calls(a, b)
    require("d:3bdf00" in cl and "g:74c1b0" in cl, cl)
    require(names == DISC_NAMES, names)
    return ["u8 discriminant jump table 0x1c6350 (6 entries) -> variant-name literals " + "/".join(names)
            + " passed to 0x3bdf00 (format_escaped_str)", "serialize_unit_variant shape; "
            + c.pin(a, 0x1619F0, "TimeMode as serde::ser::Serialize", 0.9),
            "callers: " + c.callers_txt(a)]


def chk_godot_getter(cls_expect, mac):
    def f(c, a):
        e = c.e
        b = e.body(a)
        cl = e.calls(a, b)
        require(len(b) < 60 and cl[1:3] == ["g:8bc210", "g:8a3bf0"], cl)
        first = int(cl[0][2:], 16)
        require(e.class_name(first) == cls_expect, e.class_name(first))
        return ["body = RawGd<%s>::check_rtti: ClassId 0x%x->\"%s\", 0x8bc210=%s, 0x8a3bf0=%s" % (
                cls_expect, first, cls_expect, c.pin(0x8BC210, 0x50CEF0, "ClassId>::to_cow_str", 0.8), c.pin(0x8A3BF0, 0x523DE0, "ensure_object_alive", 0.9)),
            c.pin(a, mac, "::%s>>::check_rtti" % cls_expect, 0.9), "callers: " + c.callers_txt(a)]
    return f


def chk_godot_gdext(c, a, kind):
    e = c.e
    b = e.body(a)
    cl = e.calls(a, b)
    require(not [x for x in cl if x.startswith("d:") and int(x[2:], 16) < 0x800000 and int(x[2:], 16) >= 0x37B940], "calls into game .text: %s" % cl)
    return b, cl


def chk_drop_callable(c, a):
    e = c.e
    b, cl = chk_godot_gdext(c, a, "drop")
    require(len(b) <= 12 and any(i.mnemonic == "jmp" and "[rax + 0xb10]" in i.op_str for i in b))
    require(cl[0] == "g:8cf3e0", cl)  # interface getter
    require(any(i.mnemonic == "movzx" and i.op_str == "ecx, byte ptr [rax + 0x14f0]" for i in b), "no iface-init flag test")
    mac_ins = c.m.insns(0x8BD30, 0x35)
    require(any(i.mnemonic == "jmp" and "[rax + 0xb10]" in i.op_str for i in mac_ins), "mac 0x8bd30 missing [rax+0xb10]")
    require(any(i.mnemonic == "movzx" and i.op_str == "ecx, byte ptr [rax + 0x14f0]" for i in mac_ins), "mac 0x8bd30 missing +0x14f0")
    pin = c.pin(a, 0x8BD30, "drop_glue::<godot_core::builtin::callable::Callable>", 0.65)
    drop_callers = sorted({f for d in CALLABLE_DROPS for f, k in e.callers(d) if k == "call"})
    ctor_callers = sorted({f for f, k in e.callers(CALLABLE_CTOR) if k == "call"})
    require(len(ctor_callers) == 7 and drop_callers == ctor_callers, (drop_callers, ctor_callers))
    return ["gdext Callable drop glue: GOT 0x9ba6a8, [iface+0x14f0], tail-jmp [rax+0xb10]",
            pin + " (mac 0x8bd30 matches +0x14f0/+0xb10); 3 CGU copies cover exact 7 callers of #061 0x4362f0",
            "callers: " + c.callers_txt(a)]


def chk_drop_game(name, mac, minr, vt_slot, vt_loader, init_fn, cls_lit, reg_fn, src_file):
    def f(c, a):
        e = c.e
        b = e.body(a)
        cl = e.calls(a, b)
        txt = c.pin(a, mac, "drop_glue::<graphwarrust::" + name, minr)
        require([i for i in b if i.mnemonic == "dec" and i.op_str.startswith("qword ptr [rax]")] or name.startswith("entity_drawer"), "no Rc dec")
        require("g:528070" in cl, "no dealloc (__rust_dealloc slot)")
        # Connected Linux proof from `a`: a <- vt_slot[0] (sz=0x110,al=8) <- lea in vt_loader <- sole call in init_fn (cls_lit)
        require(e.rela.get(vt_slot) == (8, "", a) and (e.u64(vt_slot + 8), e.u64(vt_slot + 16)) == (0x110, 8), hex(vt_slot))
        _, _, lea, _ = e.scan()
        require(vt_loader in {e.fn_of(x) for x in lea.get(vt_slot, [])}, hex(vt_loader))
        require([fn for fn, k in e.callers(vt_loader) if k == "call"] == [init_fn], e.callers(vt_loader))
        require(any(i.mnemonic == "lea" and e.slot_of(i) and e.slot_of(i) not in e.rela
                   and cls_lit.encode() in e.rd(e.slot_of(i), len(cls_lit) + 8) for i in e.fde_body(init_fn)), "missing %s" % cls_lit)
        require(any(i.mnemonic == "lea" and e.slot_of(i) in e.rela and e.rela[e.slot_of(i)][0] == 8
                   and src_file.encode() in e.rd(e.rela[e.slot_of(i)][2], len(src_file) + 4) for i in e.fde_body(reg_fn)), "missing %s" % src_file)
        return ["compiler drop glue of game struct, connected Linux chain: vt 0x%x[0]==0x%x (sz=0x110) -> loader 0x%x -> sole caller init 0x%x ('%s'), reg 0x%x ('%s') (%s)" % (
                    vt_slot, a, vt_loader, init_fn, cls_lit, reg_fn, src_file, c.callers_txt(a)), txt,
                "reclassified from the brief's godot-core family: the macOS symbol is core::ptr::drop_glue::<%s>, not InstanceStorage<T>" % name]
    return f


def chk_connect(c, a):
    e = c.e
    b = e.body(a)
    cl = e.calls(a, b)
    require("g:9ba730" not in cl and len([x for x in cl if x.startswith("g:")]) >= 4)
    ops = " ".join(i.op_str for i in b)
    require("r8" not in ops.split("mov rbx, rcx")[0], "5th arg used (connect_flags)")
    return ["4 args (self,&str ptr,len,Callable) -> Object::connect (no flags in r8; connect_flags would take a 5th arg), builds StringName via iface +0x1220, destroys via +0x1228",
            c.pin(a, 0x59630, "Object>::connect::<&str>", 0.85), "callers: " + c.callers_txt(a)]


def chk_gd_call_method(c, a):
    e = c.e
    cl = e.calls(a)
    require(len(cl) >= 5)
    cfns = sorted({f for f, k in e.callers(a) if k == "call"})
    require(cfns == [0x3A2E10, 0x4B4130, 0x4B7A70, 0x4CF670, 0x4E3F20, 0x4E6480, 0x4FD1B0], cfns)
    methods = {s for _, s in caller_str_args(e, a, "rdx", "ecx")}
    want_m = {"pressed", "button_up", "button_down", "on_resized", "on_text_change", "on_text_submitted", "request_permissions_result"}
    require(want_m <= methods, methods)
    return ["4-way LLVM ICF Callable::from_object_method::<Control/Button/Node/LineEdit, &str>: closed 7 Linux callers pass methods %s" % ",".join(sorted(want_m)),
            c.pin_icf(a, 0xE9560, ["Control, &str", "Button, &str", "Node, &str", "LineEdit, &str"], 0.9),
            "callers: " + c.callers_txt(a)]


def chk_inherits(c, a):
    e = c.e
    b = e.body(a)
    names = []
    for i in b:
        if i.mnemonic == "call" and e.slot_of(i):
            names.append(e.rela[e.slot_of(i)][2])
    require([e.class_name(x) for x in sorted(set(names))] == sorted(["CanvasItem", "Node", "Object"]) or \
        sorted(e.class_name(x) for x in set(names)) == ["CanvasItem", "Node", "Object"])
    return ["ClassId getters resolve to \"CanvasItem\", \"Node\", \"Object\" (parent chain walk)", c.pin(a, 0x17AFB0, "CanvasItem as godot_core::obj::traits::GodotClass>::inherits", 0.9),
            "callers: " + c.callers_txt(a)]


def chk_thunk(c, a, tgt, mac, sub, minr, what):
    e = c.e
    b = e.body(a)
    require(mn(b) == ["mov", "jmp"] and b[0].op_str == "rdi, qword ptr [rdi]", "not a deref thunk")
    t = e.calls(a, b)
    require(t == ["g:%x" % tgt], t)
    return ["%s: mov rdi,[rdi]; jmp GOT->0x%x" % (what, tgt), "target " + c.pin(tgt, mac, sub, minr),
            "refs: " + c.callers_txt(a)]


def chk_bindmut_noop(c, a):
    e = c.e
    b = e.body(a)
    require([i.op_str for i in b] == ["eax, eax", ""] and mn(b) == ["xor", "ret"])
    refs = sorted({f for f, k in e.callers(a) if k == "lea"})
    require(len(refs) == 15 and all(f % 16 == 0 for f in refs))
    bind = [e.body(f) for f in refs]
    require(all(len(x) == len(bind[0]) for x in bind), "non-uniform glue")
    n_bind = n_bind_mut = 0
    for f, ins in zip(refs, bind):
        texts = []
        for i in ins:
            sl = e.slot_of(i)
            if i.mnemonic == "lea" and sl and sl not in e.rela:
                try:
                    texts.append(e.rd(sl, 48).decode("ascii", errors="ignore"))
                except KeyError:
                    pass
        if any("Gd<T>::bind_mut() failed" in t for t in texts):
            n_bind_mut += 1
        elif any("Gd<T>::bind() failed" in t for t in texts):
            n_bind += 1
    require(n_bind == 3 and n_bind_mut == 12, (n_bind, n_bind_mut))
    mac_ins = c.m.insns(0x104900, 0x60)
    ins34 = next(i for i in mac_ins if i.address == 0x104934)
    require(ins34.mnemonic == "lea" and "rip" in ins34.op_str, ins34)
    s = ins34.op_str[ins34.op_str.index("rip") + 3:].split("]")[0].replace(" ", "")
    mac_tgt = ins34.address + ins34.size + (int(s, 16) if s[0] == "+" else -int(s[1:], 16))
    mac_nms = c.m.demangle_all(mac_tgt)
    want = "<&godot_core::storage::borrow_info_noop::DebugBorrowTracker as core::fmt::Display>::fmt"
    require(want in mac_nms, (hex(mac_tgt), mac_nms))
    return ["3-byte `xor eax,eax; ret` (core::fmt::Result Ok(())), lea-referenced by 15 uniform panic helpers 0x497520..0x498240 (stride 0xf0): 3 bind_failed + 12 bind_mut_failed",
            "caller match " + c.pin(0x497520, 0x104900, "godot_core::storage::bind_mut_failed", 0.9),
            "macOS 0x104900 at 0x104934 loads 0x%x = %s (fmt::Display on release ZST DebugBorrowTracker)" % (mac_tgt, want)]


def chk_classmethodinfo(c, a):
    e = c.e
    b = e.body(a)
    cl = e.calls(a, b)
    require(not any(x.startswith("d:") and int(x[2:], 16) >= 0x37B940 and int(x[2:], 16) < 0x8A0000 and x[2:] not in ("502400", "502640", "502520", "3c9d10") for x in cl), cl)
    require(any(i.mnemonic == "call" and "[rax + 0x1228]" in i.op_str for i in b))
    return ["body is pure drop glue (iface +0x1228 StringName destroy, Vec<0x38>/Vec<0x18> element drops, dealloc); it does NOT call register_extension_class_method",
            c.pin(a, 0x1345E0, "drop_glue::<godot_core::registry::method::ClassMethodInfo>", 0.9),
            "callers (class registration fns): " + c.callers_txt(a)]


# --- alloc / fmt / misc
def chk_string_add(c, a, mac):
    e = c.e
    b = e.body(a)
    cl = e.calls(a, b)
    require(cl.count("d:461100") == 1 and "g:528070" in cl)
    require(any(i.mnemonic == "sub" or i.mnemonic == "cmp" for i in b))
    return ["rdi=sret String, rsi=String, rdx/rcx=&str: if cap-len<n -> 0x461100 reserve, memcpy, move to sret; cleanup deallocates",
            c.pin(a, mac, "String as core::ops::arith::Add<&str>>::add", 0.85), "callers: " + c.callers_txt(a)]


def chk_collect(c, a):
    e = c.e
    b = e.body(a)
    cl = e.calls(a, b)
    require("d:461100" in cl and cl.count("g:528070") >= 2)
    ops = [i.mnemonic + " " + i.op_str for i in b]
    require("shr r12, 5" in ops and "mov r8d, 0x20" in ops and "mov ecx, 4" in ops, "SocketAddr 32B/align-4 layout mismatch")
    cfns = sorted({f for f, k in e.callers(a) if k != "data-slot"})
    require(cfns == [0x44DD60], cfns)
    locs = set(e.fn_locs(0x44DD60).values())
    require(("src/graphwar_logger.rs", 44, 64) in locs and "g:90e360" in e.calls(0x44DD60), locs)
    return ["in-place Vec<SocketAddr> collect: stride 32 (shr r12,5; mov r8d,0x20), align 4 (mov ecx,4), sole caller 0x44dd60 (src/graphwar_logger.rs:44:64 calling ToSocketAddrs 0x90e360)",
            c.pin(a, 0xE8370, "SpecFromIter<core::net::socket_addr::SocketAddr", 0.9), "callers: " + c.callers_txt(a)]


def chk_extend(c, a, mac_va=0xE24F0):
    e = c.e
    b = e.body(a)
    cl = e.calls(a, b)
    require(sorted(cl) == ["d:461100", "p:memcpy"], cl)
    ops = [i.mnemonic + " " + i.op_str for i in b]
    require("mov ecx, 1" in ops and "mov r8d, 1" in ops, "elem size/align not 1")
    require(any(o.startswith("mov qword ptr [r14 + 0x10], r15") for o in ops) and any(o.startswith("sub rax, r15") for o in ops))
    # ABI proof distinguishing Vec<u8>::extend_from_slice (returns ()) from <Vec<u8> as io::Write>::write_all (sets xor eax,eax before ret)
    ret_idx = next(k for k, i in enumerate(b) if i.mnemonic == "ret")
    require(not any(i.mnemonic == "xor" and i.op_str == "eax, eax" for i in b[max(0, ret_idx - 8):ret_idx]), "unexpected io::Result Ok(()) tag")
    mac_ins = list(c.m.md.disasm(c.m.d[mac_va:mac_va + 0x80], mac_va))
    mret = next(k for k, i in enumerate(mac_ins) if i.mnemonic == "ret")
    require(not any(i.mnemonic == "xor" and i.op_str == "eax, eax" for i in mac_ins[max(0, mret - 8):mret]), "mac candidate returns io::Result (write_all ABI)")
    # Closed 5-caller serde_json proof: all 9 sites across 5 callers pass b"}" (len=1)
    cfns = sorted({f for f, k in e.callers(a) if k != "data-slot"})
    require(cfns == [0x5060D0, 0x50C450, 0x50D760, 0x50EB20, 0x50F990], cfns)
    args = caller_str_args(e, a, "rsi", "edx")
    require(len(args) == 9 and all(lit == "}" for _, lit in args), args)
    return ["Vec{cap,ptr,len}: reserve 0x461100(1,1), memcpy, len+=n; returns () (no xor eax,eax, refuting write_all mac 0x564230)",
            "closed 5-caller/9-site serde_json proof: all 9 pass b\"}\" (0x1c4eb7, len=1)",
            c.pin(a, mac_va, "<alloc::vec::Vec<u8>>::extend_from_slice", 0.94),
            "callers: " + c.callers_txt(a)]


def chk_from_iter_char(c, a):
    e = c.e
    b = e.body(a)
    cl = e.calls(a, b)
    require(cl.count("d:461100") >= 2)
    for v in (0x80, 0x800, 0x10000):
        require(any(i.mnemonic == "cmp" and i.operands[1].type == X86_OP_IMM and i.operands[1].imm == v for i in b), hex(v))
    for v in (0xC0, 0xE0, 0xF0, 0x110000):
        require(any(i.operands and len(i.operands) == 2 and i.operands[1].type == X86_OP_IMM and i.operands[1].imm & 0xFFFFFFFF == v for i in b), hex(v))
    return ["UTF-8 encoder loop (cmp 0x80/0x800/0x10000 thresholds, continuation bytes) growing a String via 0x461100; iterator state "
            "(start,end,skip,take) in rsi+0..0x20 => String::from_iter::<Take<Skip<Chars>>>",
            "mac inlines it into GraphwarFunctionInput::substr (r=0.52, name not pinned)", "callers: " + c.callers_txt(a)]


def chk_finish_grow(c, a):
    e = c.e
    cl = e.calls(a)
    require(cl.count("g:528080") == 1 and "g:528060" in cl and "g:5280a0" in cl, cl)
    return ["cap!=0 -> realloc slot 0x528080 else (0x5280a0 + alloc 0x528060); Layout-error niche 0x8000000000000000",
            c.pin(a, 0x5B0AB0, "RawVecInner>::finish_grow", 0.9), "callers: " + c.callers_txt(a)]


def chk_reserve(c, a):
    e = c.e
    cl = e.calls(a)
    require("d:460fa0" in cl and "g:91dd8c" in cl)
    return ["max(2*cap, needed, min_non_zero_cap) then 0x460fa0 finish_grow; capacity_overflow slot 0x91dd8c",
            c.pin(a, 0x5AA430, "RawVecInner<_>>::reserve::do_reserve_and_handle", 0.9), "callers: " + c.callers_txt(a)]


def chk_pushback(c, a):
    e = c.e
    b = e.body(a)
    cl = e.calls(a, b)
    require(cl[0] == "g:5097f0", cl)
    require(any(i.mnemonic == "lea" and "rax*9" in i.op_str.replace(" ", "") or "rax + rax*8" in i.op_str for i in b), "stride")
    require("d:5093f0" in cl)
    return ["ring-buffer push_back, element stride 72 (lea idx*9 *8), full -> grow via GOT 0x9baee8 -> 0x5097f0, unwind drops the item with 0x5093f0",
            "0x5093f0 = " + c.pin(0x5093F0, 0xDC110, "drop_glue::<graphwarrust::graphwar_event::GraphwarEvent>", 0.85),
            "grow target 0x5097f0 = " + c.pin(0x5097F0, 0x10EDB0, "VecDeque<graphwarrust::graphwar_event::GraphwarEvent>>::grow", 0.9),
            "callers: " + c.callers_txt(a)]


def chk_display_string(c, a):
    e = c.e
    b = e.body(a)
    require([i.op_str for i in b[:4]] == ["rdx, rsi", "rax, qword ptr [rdi + 8]", "rsi, qword ptr [rdi + 0x10]", "rdi, rax"])
    require(e.calls(a, b) == ["g:92f250"] and e.calls(0x92F250) == ["g:9240f0"])
    require(e.callers(a) == [(0x515590, "lea")], e.callers(a))
    cins = e.fde_body(0x515590)
    k = next(j for j, i in enumerate(cins) if i.mnemonic == "lea" and e.slot_of(i) == a)
    f_sl = next(e.slot_of(i) for i in cins[k + 1:k + 5] if i.mnemonic == "lea" and i.op_str.startswith("rdi, [rip"))
    require(f_sl == 0x1AD54B and b"src/graphwar_backend.rs:142" in e.rd(f_sl, 48), hex(f_sl))
    return ["String layout (cap,ptr,len): ptr=[rdi+8], len=[rdi+0x10], f=rdx -> tail jmp 0x92f250 -> jmp 0x9240f0; closed sole ref GraphwarBackend::start_client_to_local_server 0x515590 (adjacent fmt piece 0x1ad54b 'src/graphwar_backend.rs:142')",
            "0x9240f0 = " + c.pin(0x9240F0, 0x576EF0, "core::fmt::Formatter>::pad", 0.85) + " (str Display = Formatter::pad)",
            "refs: " + c.callers_txt(a)]


def chk_debug_option(c, a):
    e = c.e
    b = e.body(a)
    cl = e.calls(a, b)
    require("g:923430" in cl and "g:9245a0" in cl, cl)
    require(e.rd(0x1BA2B0, 4) == b"Some" and e.rd(0x1BAFF4, 4) == b"None")
    require(e.rela[0x953168][2] == a, "missing vtable slot 0x953168")
    _, _, lea, _ = e.scan()
    vt_refs = [(ad, e.fn_of(ad)) for ad in lea.get(0x953150, [])]
    require(vt_refs == [(0x3D0A06, 0x3D09F0)], vt_refs)
    u8_ins = e.body(0x3D09F0)
    u8_strs = b"".join(e.rd(e.slot_of(i), 16) for i in u8_ins
                       if i.mnemonic == "lea" and e.slot_of(i) and e.slot_of(i) not in e.rela)
    for tok in (b"Utf8Error", b"valid_up_to", b"error_len"):
        require(tok in u8_strs, tok)
    return ["<&Option<u8> as Debug>::fmt: derefs, tests niche tag, writes \"None\" (0x1baff4) or debug_tuple(\"Some\", &u8) (0x1ba2b0)",
            "sole vtable 0x953150 (slot 0x953168) is referenced at 0x3d0a06 inside 0x3d09f0 (<core::str::error::Utf8Error as Debug>::fmt: Utf8Error/valid_up_to/error_len), where error_len is Option<u8>",
            c.pin(a, 0x519AC0, "<&core::option::Option<u8> as core::fmt::Debug>::fmt", 0.8),
            "refs: " + c.callers_txt(a)]


def chk_each_addr(kind, mac):
    def f(c, a):
        e = c.e
        b = e.body(a)
        cl = e.calls(a, b)
        require("g:90ae60" in cl and any(x in cl for x in ("g:90e360", "g:90d8c0")), cl)
        inner = e.calls(0x90AE60)
        require([x for x in inner if x.startswith("p:")][:6] == ["p:socket", "p:setsockopt", "p:socket", "p:setsockopt", "p:bind", "p:listen"] or \
            {"p:socket", "p:setsockopt", "p:bind", "p:listen"} <= set(inner), inner)
        return ["resolver (%s) then loop calling 0x90ae60 = TcpListener::bind::inner (imports socket,setsockopt,bind,listen); "
                "last error kept, drops io::Error via 0x3b8a90" % ("0x90e360 thunk->0x90d8c0" if kind == "String" else "0x90d8c0"),
                "lead claim UdpSocket::bind is REFUTED for this row: the inner bind issues listen()",
                c.pin(a, mac, "each_addr::<" + ("alloc::string::String" if kind == "String" else "&str"), 0.8),
                "callers: " + c.callers_txt(a)]
    return f


def chk_quicksort(c, a):
    e = c.e
    b = e.body(a)
    cl = e.calls(a, b)
    require("d:4603f0" in cl and "d:41ae60" in cl, cl)
    # Verify 32-bit unsigned comparison (cmp dword [r12], edx; jb) — excludes signed i32 (jl/jge)
    require(any(i.mnemonic == "cmp" and i.op_str == "dword ptr [r12], edx" for i in b) and any(i.mnemonic == "jb" for i in b), "missing unsigned u32 cmp/jb")
    require(not any(i.mnemonic in ("jl", "jge", "jg", "jle") for i in b), "unexpected signed comparison")
    return ["recursive pdqsort over unsigned 32-bit u32 (`cmp dword [r12], edx; jb`, 0 signed branches); pivot 0x4603f0 = "
            + c.pin(0x4603F0, 0x17A690, "pivot::median3_rec::<u32", 0.9)
            + "; small-sort 0x41ae60 = " + c.pin(0x41AE60, 0x2C850, "smallsort::small_sort_network::<u32", 0.9),
            c.pin(a, 0xDDC70, "quicksort::quicksort::<u32", 0.9), "callers: " + c.callers_txt(a)]


def chk_assert_failed(c, a, mac_va=0x594A45, mac_arm_va=0x4C9F7C):
    e = c.e
    b = e.body(a)
    cl = e.calls(a, b)
    require(cl == ["g:925535"], cl)
    require(a in e.starts and e.fde_range(a) == (0x4AF928, 0x4AF95B), (a in e.starts, e.fde_range(a)))
    require(e.rela[0x9BBFD8][2] == a, "missing GOT slot 0x9bbfd8")
    _, gotref, _, _ = e.scan()
    gcalls = sorted((ad, e.fn_of(ad)) for ad, m in gotref.get(0x9BBFD8, []) if m == "call")
    require(gcalls == [(0x4B02C2, 0x4AFC10), (0x4B0A6F, 0x4B03C0)], gcalls)
    # 1. Verify Linux call-site panic::Location -> openh264-0.6.1/src/formats/yuv.rs:122:9 & rgb.rs:178/179
    loc_yuv = e.panic_loc(0x95E0F0)
    require(loc_yuv and loc_yuv[0].endswith("openh264-0.6.1/src/formats/yuv.rs") and loc_yuv[1:] == (122, 9), loc_yuv)
    loc_rgba = e.panic_loc(0x95E0D8)
    loc_rgb = e.panic_loc(0x95E0C0)
    require(loc_rgba and loc_rgba[0].endswith("openh264-0.6.1/src/formats/rgb.rs") and loc_rgba[1:] == (179, 1), loc_rgba)
    require(loc_rgb and loc_rgb[0].endswith("openh264-0.6.1/src/formats/rgb.rs") and loc_rgb[1:] == (178, 1), loc_rgb)
    for call_ad, caller_fn, want_rgb_loc in ((0x4B02C2, 0x4AFC10, 0x95E0D8), (0x4B0A6F, 0x4B03C0, 0x95E0C0)):
        cins = e.fde_body(caller_fn)
        ci = next(k for k, i in enumerate(cins) if i.address == call_ad)
        win = cins[max(0, ci - 10):ci]
        require(any(i.mnemonic == "lea" and i.op_str.startswith("r9, [rip") and e.slot_of(i) == 0x95E0F0 for i in win), hex(call_ad))
        require(any(i.mnemonic == "lea" and "rsi, [rsp + 0xb8]" in i.op_str for i in win) \
            and any(i.mnemonic == "lea" and "rdx, [rsp + 0xc8]" in i.op_str for i in win), "expected 16B (usize,usize) stack args")
        require(want_rgb_loc in e.fn_locs(caller_fn), hex(caller_fn))
    # 2. Verify Debug vtable 0x95e088 {drop:0, size:8 (ptr word size of &(usize,usize)!), align:8, fmt:0x43ad70}
    require(any(i.mnemonic == "lea" and i.op_str.startswith("rdx, [rip") and e.slot_of(i) == 0x95E088 for i in b), "no Debug vtable arg")
    require((e.u64(0x95E088), e.u64(0x95E090), e.u64(0x95E098), e.rela[0x95E0A0][2]) == (0, 8, 8, 0x43AD70), "vtable 0x95e088 mismatch")
    fmt_ins = e.body(0x43AD70)
    require(any(i.mnemonic == "mov" and i.op_str == "r14, qword ptr [rdi]" for i in fmt_ins), "0x43ad70 missing &(usize,usize) deref")
    require(any(i.mnemonic == "lea" and e.slot_of(i) == 0x955AF8 for i in fmt_ins), "0x43ad70 missing inner &usize vtable 0x955af8")
    require(sum(1 for i in fmt_ins if i.mnemonic == "call" and i.op_str == "r15") == 2, "0x43ad70 must emit 2 DebugTuple::field calls")
    require(any(e.slot_of(i) == 0x9BB9C8 and e.rela[0x9BB9C8][2] == 0x921600 for i in fmt_ins) \
        and e.calls(0x43AD70, fmt_ins) == ["g:922a10", "g:921730"], "0x43ad70 debug_tuple/field/finish mismatch")
    require((e.u64(0x955AF8), e.u64(0x955B00), e.u64(0x955B08), e.rela[0x955B10][2]) == (0, 8, 8, 0x43ACF0), "inner &usize vtable 0x955af8")
    # 3. Verify macOS x86_64 candidate by BOTH exact symbol AND openh264 YUVBuffer::read_rgb caller chain AND vtable fmt symbol
    mac_pin = c.pin(a, mac_va, "core::panicking::assert_failed::<(usize, usize), (usize, usize)>", 0.9)
    for msite, mcaller, mslice in ((0x115C3A, 0x1155A0, "RgbSliceU8"), (0x116399, 0x115D00, "RgbaSliceU8")):
        require(any("YUVBuffer>::read_rgb" in s and mslice in s for s in c.m.demangle_all(mcaller)), hex(mcaller))
        mi = list(c.m.md.disasm(c.m.d[msite:msite + 6], msite))[0]
        require(mi.mnemonic == "call" and mi.op_str == "0x%x" % mac_va, "mac caller 0x%x calls %s != 0x%x" % (mcaller, mi.op_str, mac_va))
    m59_ins = c.m.insns(mac_va, 0x40)
    m_vts = []
    for i in m59_ins:
        if i.mnemonic == "lea" and "rip" in i.op_str:
            s = i.op_str[i.op_str.index("rip") + 3:].split("]")[0].replace(" ", "")
            m_vts.append(i.address + i.size + (int(s, 16) if s[0] == "+" else -int(s[1:], 16)))
    require(0x76A4D0 in m_vts and c.m.demangle_all(0xD90E0) == ["<&(usize, usize) as core::fmt::Debug>::fmt"], m_vts)
    # 4. Verify macOS arm64 candidate 0x4c9f7c & both YUVBuffer::read_rgb callers (0xa7c08, 0xa8110)
    arm_m = ms.Mach("arm64", MACP_ARM.read_bytes(), extra_crates=(b"core", b"openh264"))
    require(mac_arm_va in arm_m.names.get("core::panicking::assert_failed::<(usize, usize), (usize, usize)>", set()), hex(mac_arm_va))
    amd = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    for asite, acaller in ((0xA800C, 0xA7C08), (0xA8514, 0xA8110)):
        ai = list(amd.disasm(arm_m.data[asite:asite + 4], asite))[0]
        require(ai.mnemonic == "bl" and ai.op_str == "#0x%x" % mac_arm_va, (hex(acaller), ai.mnemonic, ai.op_str))
    return ["FDE 0x4af928..0x4af95b (%d insns) -> GOT 0x925535 assert_failed_inner; GOT 0x9bbfd8 called solely by YUVBuffer::read_rgb::<RgbaSliceU8> 0x4afc10@0x4b02c2 (rgb.rs:179) & ::<RgbSliceU8> 0x4b03c0@0x4b0a6f (rgb.rs:178), passing 16B [rsp+0xb8]/[rsp+0xc8] & r9->0x95e0f0 openh264-0.6.1/src/formats/yuv.rs:122:9" % len(b),
            "vtable 0x95e088={0,8(ptr sz of &(usize,usize)),8,0x43ad70}; 0x43ad70=<&(usize,usize) as Debug>::fmt calls debug_tuple(0x922a10), 2x field(0x921600) w/ &usize vt 0x955af8->0x43acf0, finish(0x921730)",
            mac_pin + " (mac x86_64 0x1155a0/0x115d00->0x594a45 vt 0x76a4d0->0xd90e0; arm64 0xa7c08/0xa8110->0x4c9f7c; refutes wrong 0x5b1b18)",
            "callers: " + c.callers_txt(a)]


def chk_hound_debug(c, a):
    e = c.e
    b = e.body(a)
    s = e.strings(a, b)
    want = {"IoError", "FormatError", "TooWide", "UnfinishedSample", "Unsupported", "InvalidSampleFormat"}
    require(want <= set(s), s)
    return ["variant literals " + "/".join(sorted(set(s))) + " via debug_tuple/write_str", c.pin(a, 0xE8EF0, "hound::Error as core::fmt::Debug>::fmt", 0.8),
            "refs: " + c.callers_txt(a)]


def chk_hound_next(c, a):
    e = c.e
    b = e.body(a)
    szs = {i.operands[1].imm for i in b if i.mnemonic == "cmp" and i.operands[1].type == X86_OP_IMM}
    require({1, 2, 3, 8, 0x10} <= szs, szs)
    return ["bits-per-sample dispatch (cmp 8/16, byte widths 1/2/3) + io::Error slot 0x8e3f80", c.pin(a, 0x10FEE0, "hound::read::WavSamples<&[u8], i16>", 0.9),
            "callers: " + c.callers_txt(a)]


def chk_drop_regex(mac, sub, is_hybrid):
    def f(c, a):
        e = c.e
        cl = e.calls(a)
        require(cl.count("g:528070") >= 7)
        # Caller-chain proof: 0x3ca020 (Box<meta::regex::Cache> drop) called by 0x3c7cb0 (regex-automata-0.4.7/src/util/pool.rs)
        c3ca = e.body(0x3CA020)
        require(any(f.endswith("regex-automata-0.4.7/src/util/pool.rs") for f, _, _ in e.fn_locs(0x3C7CB0).values()), "missing pool.rs")
        if is_hybrid:
            require("d:484e20" in cl and "d:3c9c00" in cl, cl)
            require(any(i.mnemonic == "lea" and i.op_str == "rdi, [rbx + 0x160]" for i in c3ca) \
                and any(i.mnemonic == "lea" and i.op_str == "rdi, [rbx + 0x2c0]" for i in c3ca), "missing 0x160/0x2c0 hybrid offsets")
            struct_note = "calls HashMap drop 0x484e20 + 0x3c9c00; invoked by 0x3ca020 at [rbx]/[rbx+0x160]/[rbx+0x2c0]"
        else:
            require(cl == ["g:528070"] * 7 and any(i.mnemonic == "lea" and i.op_str == "rdi, [rbx + 0x448]" for i in c3ca), cl)
            struct_note = "7 plain Vec deallocs (0 HashMap drops); invoked by 0x3ca020 at [rbx+0x448]"
        return ["compiler drop glue (%s; caller chain 0x3c7cb0 regex-automata-0.4.7/src/util/pool.rs -> 0x3ca020)" % struct_note,
                c.pin(a, mac, sub, 0.85), "callers: " + c.callers_txt(a)]
    return f


def chk_normal(c, a):
    e = c.e
    cl = e.calls(a)
    require(cl.count("d:47f700") == 4)

    def f(va, k):
        return struct.unpack("<d", e.rd(va + 8 * k, 8))[0]

    b = e.body(a)
    ptrs = [e.rela[e.slot_of(i)][2] for i in b if i.mnemonic == "mov" and e.slot_of(i) in e.rela and e.rela[e.slot_of(i)][0] == 8][:2]
    require(abs(ptrs[0] - ptrs[1]) == 257 * 8, ptrs)
    xt, ft = (ptrs[0], ptrs[1]) if f(ptrs[0], 0) > 1 else (ptrs[1], ptrs[0])
    X = [f(xt, k) for k in range(257)]
    F = [f(ft, k) for k in range(257)]
    require(abs(X[0] - 3.910757959537090045) < 1e-15 and abs(X[1] - 3.654152885361008796) < 1e-15, X[:2])
    require(X[256] == 0.0 and all(X[k] > X[k + 1] for k in range(256)))
    require(F[256] == 1.0 and all(F[k] < F[k + 1] for k in range(256)))
    # SHA-256 of ZIG_NORM_X || ZIG_NORM_F, 257 little-endian doubles each
    # from the locked rand_distr 0.4.3 crate (normal_oracle.crate_tables).
    digest = hashlib.sha256(e.rd(xt, 257 * 8) + e.rd(ft, 257 * 8)).hexdigest()
    require(digest == "b685935eee7f0ec680b2aabe47f857dc837c5d5d520f09b2e580d2a5c3b96ebd", "normal tables")
    # Linux returns a z-score. Its two terrain callers apply different scales
    # and offsets outside this FDE. Mac names are controls, not ELF symbols.
    direct, got, _, _ = e.scan()
    require(e.rela[0x9BAC98] == (8, "", 0x3C2530) and got[0x9BAC98], "GOT control")
    sites = (0x3F1E7D, 0x3F1F66, 0x4EE269, 0x4EE87C, 0x4EEB97, 0x4EEBFA, 0x4EED3B, 0x4EF063, 0x4EF1D7)
    require(direct.get(a) == [(pc, "call") for pc in sites], "normal sampler callers")
    code = {i.address: i for i in e.fde_body(0x3F1E50)}
    for site, scale, mean in ((sites[0], 7.0, 15.0), (sites[1], 1.6, 2.6)):
        call = code[site]
        require(call.mnemonic == "call" and call.operands[0].imm == a, hex(site))
        pc = site + call.size
        for op, value in (("mulsd", scale), ("addsd", mean)):
            i = code[pc]
            require(i.mnemonic == op and i.op_str.startswith("xmm0, qword ptr [rip") and
                    e.rd(e.slot_of(i), 8) == struct.pack("<d", value), f"caller transform {pc:#x}")
            pc += i.size
    suffix = " as rand::distributions::distribution::Distribution<f64>>::sample::<rand::rngs::thread::ThreadRng>"
    require(c.m.demangle_all(0x8C2D0) == ["<rand_distr::normal::Normal<f64>" + suffix], "Mac Intel normal")
    arm = ms.Mach("arm64", MACP_ARM.read_bytes(), extra_crates=(b"rand_distr",))
    require(arm.names.get("<rand_distr::normal::StandardNormal" + suffix) == {0x8172C}, "Mac ARM normal")
    return ["Ziggurat 257-entry f64 tables 0x%x (X[0]=%.15f, X[1]=%.15f, X[256]=0) & 0x%x (F[256]=1.0) match rand_distr ZIG_NORM_X/F; 4x BlockRng 0x47f700" % (xt, X[0], X[1], ft),
            "9 direct calls; 0x3f1e7d and 0x3f1f66 apply z*7+15 and z*1.6+2.6 in caller; Linux generic symbol unknown",
            "macOS x86_64 0x8c2d0 Normal<f64>, arm64 0x8172c StandardNormal", "callers: " + c.callers_txt(a)]


def chk_reqwest(c, a):
    e = c.e
    cl = e.calls(a)
    require("g:597b90" in cl and cl.count("g:528070") >= 5)
    cfns = sorted({f for f, k in e.callers(a) if k != "data-slot"})
    require(cfns == [0x4C6520] and any(
        i.mnemonic == "lea" and e.slot_of(i) and e.slot_of(i) not in e.rela
        and b"https://graphwar.com/graphwar_II_ip.txt" in e.rd(e.slot_of(i), 48)
        for i in e.fde_body(0x4C6520)
    ), cfns)
    return ["compiler drop glue of Result<blocking::Response, reqwest::Error>; sole caller 0x4c6520 loads 'https://graphwar.com/graphwar_II_ip.txt'",
            c.pin(a, 0x262B0, "reqwest::blocking::response::Response, reqwest::error::Error", 0.9),
            "callers: " + c.callers_txt(a)]


def chk_variant_debug(c, a):
    e = c.e
    require(any("Variant" in s for s in e.strings(0x8AA130)), "0x8aa130 missing Variant")
    for cf in (0x503A30, 0x503D60):
        require(any(f.endswith("godot-ffi/src/toolbox.rs") for f, _, _ in e.fn_locs(cf).values()), hex(cf))
    return chk_thunk(c, a, 0x8AA130, 0x5134B0, "Variant as core::fmt::Debug>::fmt", 0.85, "<&Variant as Debug>::fmt") \
        + ["target 0x8aa130 carries 'Variant'; callers 0x503a30/0x503d60 carry godot-ffi/src/toolbox.rs:155/158"]


def chk_sockaddr_v4_display(c, a):
    e = c.e
    require(any(f.endswith("serde-1.0.204/src/ser/impls.rs") and ln in (944, 964) for f, ln, _ in e.fn_locs(0x3E73A0).values()), "missing serde impls.rs")
    return chk_thunk(c, a, 0x92DB40, 0x5802D0, "SocketAddrV4 as core::fmt::Display>::fmt", 0.9, "<&T as Display>::fmt deref thunk") \
        + ["sole caller 0x3e73a0 carries serde-1.0.204/src/ser/impls.rs:944/964"]


def chk_classid_debug(c, a):
    e = c.e
    require(e.rela.get(0x957758) == (8, "", a), "0x957758 slot != a")
    _, _, lea, _ = e.scan()
    require({e.fn_of(x) for x in lea.get(0x957740, [])} == {0x45D4B0}, "vtable 0x957740 owner != 0x45d4b0")
    require("ClassId(none)" in e.strings(0x8C54D0), "0x8c54d0 missing ClassId(none)")
    require({"WrongClass", "BadType", "DeadObject"} <= set(e.strings(0x45D4B0)), "0x45d4b0 missing error strings")
    return chk_thunk(c, a, 0x8C54D0, 0x512810, "ClassId as core::fmt::Debug>::fmt", 0.9, "<&T as Debug>::fmt deref thunk") \
        + ["target 0x8c54d0 loads 'ClassId(none)'; connected vtable 0x957740 (slot 0x957758==0x47ac70) sole owner 0x45d4b0 loads WrongClass/BadType/DeadObject"]


# ----------------------------------------------------------------------------- spec table
# (idx, addr, proposed_cls, proposed_sub, symbol, checker)
GD = "na:gdext-glue"
STD = "na:std-mono"
OTH = "na:other"
HASH = "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<%s>"
SER = "<serde_json::ser::Compound<&mut Vec<u8>, CompactFormatter> as serde::ser::SerializeStruct>::serialize_field::<%s>"
SER_MAP = "<serde_json::ser::Compound<&mut Vec<u8>, CompactFormatter> as serde::ser::SerializeMap>::serialize_entry::<str, %s>"
TLSN = "std::hash::random::RandomState::new::KEYS thread_local __getit (CGU copy %d)"
ROWS = [
    ("001", 0x37F7F0, OTH, "spec:serde-json", "<serde_json::de::VariantAccess<StrRead> as serde::de::VariantAccess>::unit_variant",
     lambda c, a: chk_de_unit(c, a) + [c.pin(a, 0x21570, "VariantAccess>::unit_variant", 0.85)]),
    ("002", 0x39F0D0, STD, "spec-std", "<alloc::string::String as core::ops::Add<&str>>::add",
     lambda c, a: chk_string_add(c, a, 0x132A10)),
    ("003", 0x3A0FB0, GD, "godot-core", "godot_core::gen::classes::object::Object::connect::<&str>", chk_connect),
    ("004", 0x3B67C0, STD, "spec-net", "std::net::each_addr::<String, TcpListener::bind::inner, TcpListener>",
     chk_each_addr("String", 0xC8030)),
    ("005", 0x3B69A0, STD, "spec-net", "std::net::each_addr::<&str, TcpListener::bind::inner, TcpListener>",
     chk_each_addr("&str", 0xC8290)),
    ("011", 0x3B98A0, GD, "godot-core", "core::ptr::drop_in_place<godot_core::builtin::callable::Callable> (CGU copy 1)", chk_drop_callable),
    ("012", 0x3B9AF0, OTH, "drop-glue", "core::ptr::drop_in_place::<graphwarrust::entity_drawer::EntityDrawer>",
     chk_drop_game("entity_drawer::EntityDrawer", 0x404D0, 0.78, 0x951188, 0x4218E0, 0x4B27A0, "EntityDrawer", 0x4BBCC0, "src/entity_drawer.rs")),
    ("013", 0x3B9DC0, OTH, "drop-glue", "core::ptr::drop_in_place::<graphwarrust::graphwar_plane::GraphwarPlane>",
     chk_drop_game("graphwar_plane::GraphwarPlane", 0x133D80, 0.9, 0x9511C8, 0x429650, 0x4B5BB0, "GraphwarPlane", 0x4BC490, "src/graphwar_plane.rs")),
    ("026", 0x3C6E90, STD, "spec-from-iter", "<Vec<SocketAddr> as SpecFromIter<SocketAddr, vec::IntoIter<SocketAddr>>>::from_iter", chk_collect),
    ("027", 0x3C70A0, OTH, "third-party", "<hound::Error as core::fmt::Debug>::fmt", chk_hound_debug),
    ("032", 0x3C8E70, OTH, "third-party", "core::ptr::drop_in_place::<regex_automata::hybrid::dfa::Cache>",
     chk_drop_regex(0x3D6850, "drop_glue::<regex_automata::hybrid::dfa::Cache>", True)),
    ("033", 0x3C9A80, OTH, "third-party", "core::ptr::drop_in_place::<regex_automata::meta::wrappers::PikeVMCache>",
     chk_drop_regex(0x405240, "drop_glue::<regex_automata::meta::wrappers::PikeVMCache>", False)),
    ("034", 0x3CA9B0, STD, "spec-io", "alloc::vec::Vec::<u8>::extend_from_slice", chk_extend),
    ("035", 0x3CB250, OTH, "spec:serde-json", SER % "alloc::string::String",
     lambda c, a: chk_ser(c, a, x_str, ("room_name", "graphics_str", "version", "system"), True)),
    ("036", 0x3CB330, OTH, "spec:serde-json", SER % "graphwarrust::graphwar_effect_manager::EffectType",
     lambda c, a: chk_ser(c, a, x_effect_type, ("effect_type",), True)),
    ("037", 0x3CB440, OTH, "spec:serde-json", SER % "core::option::Option<alloc::string::String>",
     lambda c, a: chk_ser(c, a, x_opt_str, ("reason", "corrected_function"), True)),
    ("038", 0x3CB760, OTH, "spec:serde-json", SER % "f64",
     lambda c, a: chk_ser(c, a, x_f64, ("pos_x", "pos_y", "radius"), True)),
    ("039", 0x3CB910, OTH, "spec:serde-json", SER_MAP % "GraphwarEvent",
     lambda c, a: chk_ser(c, a, x_event, ("event",)) + [c.pin(a, 0xD6650, "serialize_entry::<str, graphwarrust::graphwar_event::GraphwarEvent>", 0.9)]),
    ("040", 0x3CB9E0, OTH, "spec:serde-json", SER % "GraphwarColor",
     lambda c, a: chk_ser(c, a, x_color, ("color",), True)),
    ("041", 0x3CC060, OTH, "spec:serde-json", SER_MAP % "u32",
     lambda c, a: chk_ser(c, a, x_u32(False), ("tick", "entity_id")) + [c.pin(a, 0xD68B0, "serialize_entry::<str, u32>", 0.9)]),
    ("042", 0x3CC4B0, OTH, "spec:serde-json", SER % "Option<u32>",
     lambda c, a: chk_ser(c, a, x_u32(True), ("rank", "turn_limit")) + [c.pin(a, 0xD5D60, "serialize_field::<core::option::Option<u32>>", 0.9)]),
    ("047", 0x3E6140, STD, "spec-fmt", "<&core::net::SocketAddrV4 as core::fmt::Display>::fmt", chk_sockaddr_v4_display),
    ("048", 0x3E6260, STD, "spec-tls", TLSN % 1, chk_tls),
    ("050", 0x3E8A60, OTH, "macro-derive", "<graphwarrust::graphwar_event::GraphwarEvent as core::clone::Clone>::clone (#[derive(Clone)])", chk_derive_clone),
    ("051", 0x3E90F0, STD, "spec-from-iter", "<String as FromIterator<char>>::from_iter::<Take<Skip<Chars>>>", chk_from_iter_char),
    ("052", 0x400820, GD, "godot-core", "<&godot_core::builtin::Variant as core::fmt::Debug>::fmt", chk_variant_debug),
    ("055", 0x4061A0, GD, "godot-core", "<godot_core::obj::raw_gd::RawGd<Label>>::check_rtti", chk_godot_getter("Label", 0x69840)),
    ("056", 0x4069A0, GD, "godot-core", "<godot_core::obj::raw_gd::RawGd<ViewportTexture>>::check_rtti", chk_godot_getter("ViewportTexture", 0x692A0)),
    ("057", 0x406A50, GD, "godot-core", "<godot_core::obj::raw_gd::RawGd<AudioServer>>::check_rtti", chk_godot_getter("AudioServer", 0x68A80)),
    ("058", 0x406DF0, GD, "godot-core", "<godot_core::obj::raw_gd::RawGd<PackedScene>>::check_rtti", chk_godot_getter("PackedScene", 0x68BC0)),
    ("059", 0x4074D0, GD, "godot-core", "<godot_core::obj::raw_gd::RawGd<Viewport>>::check_rtti", chk_godot_getter("Viewport", 0x69DE0)),
    ("060", 0x407630, GD, "godot-core", "<godot_core::obj::raw_gd::RawGd<Button>>::check_rtti", chk_godot_getter("Button", 0x698E0)),
    ("061", 0x4362F0, GD, "godot-core", "<godot_core::builtin::Callable>::from_object_method::<Control / Button / Node / LineEdit, &str> (4-way ICF)", chk_gd_call_method),
    ("087", 0x460FA0, STD, "spec-std", "alloc::raw_vec::RawVecInner::finish_grow", chk_finish_grow),
    ("088", 0x461100, STD, "spec-std", "alloc::raw_vec::RawVecInner::reserve::do_reserve_and_handle::<Global>", chk_reserve),
    ("089", 0x4625B0, OTH, "third-party", "rand_distr Ziggurat standard normal sampler (f64, role only)", chk_normal),
    ("115", 0x47AC70, GD, "godot-core", "<&godot_core::meta::ClassId as core::fmt::Debug>::fmt", chk_classid_debug),
    ("116", 0x47AC90, GD, "godot-core", "<&godot_core::storage::borrow_info_noop::DebugBorrowTracker as core::fmt::Display>::fmt", chk_bindmut_noop),
    ("120", 0x47B5B0, STD, "spec-tls", TLSN % 2, chk_tls),
    ("146", 0x47DAA0, STD, "spec-hash", HASH % "&str",
     lambda c, a: chk_hash(c, a, "*,1", "str: bytes then write_u8(0xff) (str::hash)", exact_callers=[0x3A5760, 0x3AF700, 0x3B0830, 0x3DB3E0, 0x445370, 0x4B9E70, 0x4BB0A0, 0x4BB6B0, 0x4C2EF0, 0x4E5400, 0x4F57D0, 0x4F8050]) + [c.pin(a, 0x532D00, "hash_one::<&str>", 0.9)]),
    ("147", 0x47DC00, STD, "spec-hash", HASH % "&graphwarrust::graphwar_mode_manager::AxisMode",
     lambda c, a: chk_hash(c, a, "8", "1-byte fieldless enum AxisMode zero-extended to usize (write_usize)", load_op="movzx eax, byte ptr [rsi]", exact_callers=[0x3B0830, 0x43F7C0, 0x492FD0, 0x4C6F40, 0x4D3180, 0x4F90B0])
     + [c.pin(a, 0x1363F0, "hash_one::<&graphwarrust::graphwar_mode_manager::AxisMode>", 0.95)]),
    ("148", 0x47DD60, STD, "spec-hash", HASH % "&graphwarrust::graphwar_mode_manager::TimeMode",
     lambda c, a: chk_hash(c, a, "8", "1-byte fieldless enum TimeMode zero-extended to usize (write_usize)", load_op="movzx eax, byte ptr [rsi]", exact_callers=[0x3B0830, 0x43FEE0, 0x48A390, 0x4C6F40, 0x4D3180, 0x4F90B0])
     + [c.pin(a, 0x136540, "hash_one::<&graphwarrust::graphwar_mode_manager::TimeMode>", 0.95)]),
    ("149", 0x47E020, STD, "spec-hash", HASH % "&TurnMode / &ViewFunctionMode / &FunctionMode / &GraphwarTeam" + " (4-way ICF)",
     lambda c, a: chk_hash(c, a, "8", "1-byte fieldless enum zero-extended to usize (write_usize), 4-way ICF", load_op="movzx eax, byte ptr [rsi]", exact_callers=[0x3B0830, 0x3DC630, 0x43E930, 0x43FB50, 0x440490, 0x4406A0, 0x464D10, 0x4872E0, 0x488BE0, 0x494E30, 0x496640, 0x4C6F40, 0x4D3180, 0x4F90B0, 0x4FD4A0])
     + [c.pin_icf(a, 0x1362A0, ["TurnMode", "ViewFunctionMode", "FunctionMode", "GraphwarTeam"], 0.95)]),
    ("151", 0x47E320, STD, "spec-hash", HASH % "&String", lambda c, a: chk_hash(c, a, "*,1", "String via [rsi+8]=ptr,[rsi+0x10]=len (cap,ptr,len layout) then 0xff", exact_callers=[0x440EE0, 0x441670, 0x441980, 0x442AA0, 0x487EC0, 0x490FB0, 0x492350, 0x4A51C0, 0x4C6F40]) + [c.pin(a, 0x51BFA0, "hash_one::<&alloc::string::String>", 0.9)]),
    ("152", 0x47E490, STD, "spec-hash", HASH % "&core::any::TypeId",
     lambda c, a: chk_hash(c, a, "8", "TypeId 16B struct offset +8 (qword [rsi+8]) across 45 GraphwarModuleContainer::get_module/table callers", load_op="mov rax, qword ptr [rsi + 8]", exact_callers=[0x443BC0, 0x4878E0, *range(0x46A490, 0x46C5A1, 0x170), *range(0x46C7C0, 0x46EE01, 0x220)])
     + [c.pin(a, 0x136150, "hash_one::<&core::any::TypeId>", 0.95)]),
    ("153", 0x47E5F0, STD, "spec-hash", HASH % "&core::mem::Discriminant<graphwarrust::graphwar_event::GraphwarEvent>",
     lambda c, a: chk_hash(c, a, "8", "Discriminant<GraphwarEvent> u64 via [rsi]; closed 3-caller set (process_events/subscribe_to_event/reserve_rehash)", load_op="mov rax, qword ptr [rsi]", exact_callers=[0x3D3630, 0x3D38F0, 0x490300])
     + [c.pin(a, 0x136000, "hash_one::<&core::mem::Discriminant<graphwarrust::graphwar_event::GraphwarEvent>>", 0.95)]),
    ("154", 0x47E750, STD, "spec-hash", HASH % "&graphwar_path_calculator::V32", lambda c, a: chk_hash(c, a, "4,4", "two u32 writes (V32 {x,y}-like)", exact_callers=[0x43FD40, 0x4421A0, 0x495A30, 0x496010]) + [c.pin(a, 0x1367E0, "hash_one::<&graphwarrust::graphwar_path_calculator::V32>", 0.9)]),
    ("155", 0x47E8D0, STD, "spec-hash", HASH % "&godot_ffi::extras::lazy_keys::ClassMethodKey", lambda c, a: chk_hash(c, a, "*,1,*,1,8", "(&str,&str,u64) struct: two 0xff-terminated strs + 8-byte word", exact_callers=[0x43DA20]) + [c.pin(a, 0x51C110, "hash_one::<&godot_ffi::extras::lazy_keys::ClassMethodKey>", 0.9)]),
    ("156", 0x47EA80, STD, "spec-hash", HASH % "&graphwarrust::graphwar_texture_loader::ChatTextures",
     lambda c, a: chk_hash(c, a, "8", "1-byte fieldless enum ChatTextures zero-extended to usize (write_usize)", load_op="movzx eax, byte ptr [rsi]", exact_callers=[0x4424D0, 0x491D50, 0x4C1AE0, 0x4D1F10, 0x4D2600, 0x4D3180])
     + [c.pin(a, 0x136690, "hash_one::<&graphwarrust::graphwar_texture_loader::ChatTextures>", 0.95)]),
    ("157", 0x47EBE0, STD, "spec-hash", HASH % "&core::net::SocketAddr", lambda c, a: chk_hash(c, a, "8,16,2,4,4,2", "SocketAddr derive(Hash): 8-byte discriminant, V6 {16,2,4,4}, V4 {4,2} (V4 ip write tail-merged with a 4-byte block)", exact_callers=[0x43DC10, 0x43EB20, 0x43EF70, 0x457110, 0x458030, 0x4588D0, 0x48BD70, 0x48D5B0, 0x48FBA0]) + [c.pin(a, 0x136AC0, "hash_one::<&core::net::socket_addr::SocketAddr>", 0.88)]),
    ("158", 0x47EDE0, STD, "spec-hash", HASH % "&godot_core::meta::class_id::ClassId",
     lambda c, a: chk_hash(c, a, "2", "ClassId 2-byte u16 key via [rsi] (write_u16)", load_op="movzx eax, word ptr [rsi]", exact_callers=[0x442E10, 0x48D030])
     + [c.pin(a, 0x137010, "hash_one::<&godot_core::meta::class_id::ClassId>", 0.95)]),
    ("159", 0x47EF40, STD, "spec-hash", HASH % "&bool",
     lambda c, a: chk_hash(c, a, "1", "bool 1-byte key via [rsi] (write_u8; fieldless enums write 8 bytes, not 1)", load_op="movzx eax, byte ptr [rsi]", exact_callers=[0x3DC470, 0x4428B0, 0x48DD40, 0x4C11D0])
     + [c.pin(a, 0x137160, "hash_one::<&bool>", 0.95)]),
    ("160", 0x47F0E0, STD, "spec-sort", "core::slice::sort::unstable::quicksort::quicksort::<u32, u32::lt>", chk_quicksort),
    ("161", 0x47F520, STD, "spec-hash", "<core::hash::sip::Hasher<Sip13Rounds> as core::hash::Hasher>::write",
     lambda c, a: chk_sipw(c, a) + [c.pin(a, 0x533460, "Hasher<core::hash::sip::Sip13Rounds> as core::hash::Hasher>::write", 0.95), "callers: " + c.callers_txt(a)]),
    ("162", 0x47FCF0, GD, "godot-core", "<godot_core::classes::CanvasItem as GodotClass>::inherits::<Node>", chk_inherits),
    ("207", 0x4AF7E0, STD, "spec-tls", TLSN % 3, chk_tls),
    ("209", 0x4AF928, STD, "spec-std", "core::panicking::assert_failed::<(usize, usize), (usize, usize)>", chk_assert_failed),
    ("210", 0x4D9D60, OTH, "third-party", "core::ptr::drop_in_place::<Result<reqwest::blocking::Response, reqwest::Error>>", chk_reqwest),
    ("212", 0x4DA870, GD, "godot-core", "core::ptr::drop_in_place<godot_core::builtin::callable::Callable> (CGU copy 2)", chk_drop_callable),
    ("214", 0x4DC940, STD, "spec-std", "<alloc::string::String as core::ops::Add<&str>>::add (CGU copy 2)", lambda c, a: chk_string_add(c, a, 0x132A10)),
    ("216", 0x4FFDB0, OTH, "third-party", "<&dyn serde::de::Expected as core::fmt::Display>::fmt", chk_expected),
    ("220", 0x501E30, GD, "godot-core", "core::ptr::drop_in_place<godot_core::builtin::callable::Callable> (CGU copy 3)", chk_drop_callable),
    ("221", 0x502230, GD, "godot-core", "core::ptr::drop_in_place::<godot_core::registry::method::ClassMethodInfo>", chk_classmethodinfo),
    ("223", 0x509760, STD, "spec-std", "alloc::collections::VecDeque::<GraphwarEvent>::push_back", chk_pushback),
    ("225", 0x514600, OTH, "third-party", "<hound::read::WavSamples<&[u8], i16> as Iterator>::next", chk_hound_next),
    ("226", 0x514790, STD, "spec-fmt", "<alloc::string::String as core::fmt::Display>::fmt", chk_display_string),
    ("227", 0x518A10, OTH, "macro-derive", "<graphwarrust::graphwar_mode_manager::TimeMode as serde::ser::Serialize>::serialize (#[derive(Serialize)])", chk_derive_ser),
    ("228", 0x51FED0, STD, "spec-fmt", "<&core::option::Option<u8> as core::fmt::Debug>::fmt", chk_debug_option),
]
ASSIGNED = ("001,002,003,004,005,011,012,013,026,027,032,033,034,035,036,037,038,039,040,041,042,047,048,050,051,052,055,056,"
            "057,058,059,060,061,087,088,089,115,116,120,146,147,148,149,151,152,153,154,155,156,157,158,159,160,161,162,207,"
            "209,210,212,214,216,220,221,223,225,226,227,228").split(",")
FAMILY = {i: f for f, ids in [
    ("godot-core", "003 011 012 013 052 055 056 057 058 059 060 061 115 116 162 212 220 221"),
    ("serde", "001 035 036 037 038 039 040 041 042 216"), ("derive", "050 227"),
    ("siphash", "146 147 148 149 151 152 153 154 155 156 157 158 159 161"),
    ("tls-random-state", "048 120 207"), ("alloc", "002 026 034 051 087 088 214 223"),
    ("fmt", "047 226 228"), ("net-each-addr", "004 005"), ("quicksort", "160"), ("assert_failed", "209"),
    ("hound", "027 225"), ("regex-automata", "032 033"), ("rand-distr", "089"), ("reqwest", "210"),
] for i in ids.split()}


def _camel_to_snake(name):
    return re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", name).lower()


def _canon_g6_sym(s):
    """Lossless Rust path-reexport canonicalizer (NEVER drops crate/module typos, primitive types, or arg order)."""
    s = s.strip()
    s = s.replace("core::ptr::drop_glue::<", "core::ptr::drop_in_place::<")
    s = s.replace("core::ptr::drop_in_place<", "core::ptr::drop_in_place::<")
    s = s.replace("core::ops::arith::Add", "core::ops::Add")
    s = s.replace("core::iter::traits::collect::FromIterator", "FromIterator")
    s = s.replace("core::iter::traits::iterator::Iterator", "Iterator")
    s = s.replace("core::hash::sip::Sip13Rounds", "Sip13Rounds")
    s = s.replace("serde_json::read::StrRead", "StrRead")
    s = s.replace("serde_json::ser::CompactFormatter", "CompactFormatter")
    s = s.replace("alloc::vec::spec_from_iter::SpecFromIter", "SpecFromIter")
    s = s.replace("alloc::vec::into_iter::IntoIter", "vec::IntoIter")
    s = s.replace("std::sys::net::connection::each_addr", "std::net::each_addr")
    s = s.replace("<std::sys::net::connection::socket::TcpListener>::bind::inner", "TcpListener::bind::inner")
    s = s.replace("std::sys::net::connection::socket::TcpListener", "TcpListener")
    s = s.replace("<u32 as core::cmp::PartialOrd>::lt", "u32::lt")
    s = re.sub(r"<alloc::raw_vec::RawVecInner(?:<_>)?>::", "alloc::raw_vec::RawVecInner::", s)
    s = re.sub(r"<alloc::vec::Vec<([^<>]+)>>::", r"alloc::vec::Vec::<\1>::", s)
    s = s.replace("alloc::string::String", "String")
    s = s.replace("alloc::vec::Vec", "Vec")
    s = s.replace("alloc::alloc::Global", "Global")
    s = s.replace("core::option::Option", "Option")
    s = s.replace("core::result::Result", "Result")
    s = s.replace("core::net::socket_addr::SocketAddrV4", "core::net::SocketAddrV4")
    s = s.replace("core::net::socket_addr::SocketAddr", "core::net::SocketAddr")
    s = s.replace("core::net::SocketAddr", "SocketAddr")
    s = s.replace("reqwest::blocking::response::Response", "reqwest::blocking::Response")
    s = s.replace("reqwest::error::Error", "reqwest::Error")
    s = s.replace("godot_core::meta::class_id::ClassId", "godot_core::meta::ClassId")
    s = s.replace("godot_core::builtin::variant::Variant", "godot_core::builtin::Variant")
    s = s.replace("godot_core::builtin::callable::Callable", "godot_core::builtin::Callable")
    s = s.replace("godot_core::obj::traits::GodotClass", "GodotClass")

    def _godot_cls(m):
        mod_nm, cls_nm = m.group(1), m.group(2)
        if mod_nm == _camel_to_snake(cls_nm):
            return f"godot_core::classes::{cls_nm}"
        return m.group(0)

    s = re.sub(r"godot_core::gen::classes::([a-z0-9_]+)::(?:re_export::)?([A-Z]\w*)", _godot_cls, s)
    s = re.sub(r"<godot_core::classes::([A-Z]\w*)>::", r"godot_core::classes::\1::", s)
    s = re.sub(r"RawGd<godot_core::classes::([A-Z]\w*)>", r"RawGd<\1>", s)
    s = re.sub(r"::inherits::<godot_core::classes::([A-Z]\w*)>", r"::inherits::<\1>", s)
    return s


# Exact allowed suffix annotations per row idx (prevents CGU-copy swaps or arbitrary tag injection)
_G6_ALLOWED_SUFFIX = {
    "011": " (CGU copy 1)",
    "212": " (CGU copy 2)",
    "220": " (CGU copy 3)",
    "214": " (CGU copy 2)",
    "227": " (#[derive(Serialize)])",
}


def verify_g6_row_symbol(ctx, idx, addr, cls, sub, sym, facts):
    """Layer 2 symbol binding (A2): bind every Group 6 row's (cls, sub, sym) to live verified evidence."""
    fam = FAMILY[idx]
    fam_cls_sub = {
        "godot-core": {("na:gdext-glue", "godot-core"), ("na:other", "drop-glue")},
        "serde": {("na:other", "spec:serde-json"), ("na:other", "third-party")},
        "derive": {("na:other", "macro-derive")},
        "siphash": {("na:std-mono", "spec-hash")},
        "tls-random-state": {("na:std-mono", "spec-tls")},
        "alloc": {("na:std-mono", "spec-std"), ("na:std-mono", "spec-from-iter"), ("na:std-mono", "spec-io")},
        "fmt": {("na:std-mono", "spec-fmt")},
        "net-each-addr": {("na:std-mono", "spec-net")},
        "quicksort": {("na:std-mono", "spec-sort")},
        "assert_failed": {("na:std-mono", "spec-std")},
        "hound": {("na:other", "third-party")},
        "regex-automata": {("na:other", "third-party")},
        "rand-distr": {("na:other", "third-party")},
        "reqwest": {("na:other", "third-party")},
    }
    require((cls, sub) in fam_cls_sub[fam], f"#{idx}: ({cls}, {sub}) invalid for family {fam}")
    joined = " ; ".join(facts)
    direct_pins = [(mac, nms) for lin, mac, nms in ctx._pins_for_row if lin == addr]

    # Special Linux-caller corroboration for identical-body 1-byte enum hash_one functions
    caller_fns = {fn for fn, _ in ctx.e.callers(addr)}
    if addr == 0x47DC00:
        require("AxisMode" in sym and "AxisMode" in joined and 0x43F7C0 in caller_fns, f"#{idx}: AxisMode binding failed")
    elif addr == 0x47DD60:
        require("TimeMode" in sym and "TimeMode" in joined and 0x43FEE0 in caller_fns, f"#{idx}: TimeMode binding failed")
    elif addr == 0x47EA80:
        require("ChatTextures" in sym and "ChatTextures" in joined and 0x4C1AE0 in caller_fns, f"#{idx}: ChatTextures binding failed")

    if direct_pins:
        mac_va, nms = direct_pins[-1]
        if len(nms) > 1:
            # Closed ICF set: strict template + exact member set equality (zero extra/missing members)
            if idx == "061":
                m = re.fullmatch(
                    rf"<godot_core::builtin::Callable>::from_object_method::<([^,]+), &str> \({len(nms)}-way ICF\)",
                    sym,
                )
                require(m is not None, f"#{idx}: malformed Callable ICF sym {sym!r}")
                claimed = [tok.strip() for tok in m.group(1).split(" / ")]
                mac_classes = []
                for nm in nms:
                    mc = re.fullmatch(
                        r"<godot_core::builtin::callable::Callable>::from_object_method::<godot_core::gen::classes::([a-z0-9_]+)::re_export::([A-Z]\w*), &str>",
                        nm,
                    )
                    require(mc is not None and mc.group(1) == _camel_to_snake(mc.group(2)), f"#{idx}: unexpected mac ICF {nm!r}")
                    mac_classes.append(mc.group(2))
                require(
                    len(claimed) == len(mac_classes) and set(claimed) == set(mac_classes),
                    f"#{idx}: ICF classes {claimed} != macOS {mac_classes}",
                )
                return
            if idx == "149":
                m = re.fullmatch(
                    rf"<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<([^>]+)> \({len(nms)}-way ICF\)",
                    sym,
                )
                require(m is not None, f"#{idx}: malformed hash_one ICF sym {sym!r}")
                claimed = [tok.strip() for tok in m.group(1).split(" / ")]
                mac_keys = []
                for nm in nms:
                    mc = re.fullmatch(
                        r"<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&graphwarrust::[a-z0-9_]+::([A-Z]\w*)>",
                        nm,
                    )
                    require(mc is not None, f"#{idx}: unexpected mac ICF {nm!r}")
                    mac_keys.append(f"&{mc.group(1)}")
                require(
                    len(claimed) == len(mac_keys) and set(claimed) == set(mac_keys),
                    f"#{idx}: ICF keys {claimed} != macOS {mac_keys}",
                )
                return
            raise AssertionError(f"#{idx}: unhandled multi-symbol ICF pin {nms!r}")

        mac_nm = nms[0]
        want_suffix = _G6_ALLOWED_SUFFIX.get(idx, "")
        if want_suffix:
            require(sym.endswith(want_suffix), f"#{idx}: expected suffix {want_suffix!r} in {sym!r}")
            sym_core = sym[: -len(want_suffix)]
        else:
            sym_core = sym

        mac_core = mac_nm
        if idx == "227":
            ser_tail = "::<&mut serde_json::ser::Serializer<&mut alloc::vec::Vec<u8>>>"
            require(mac_core.endswith(ser_tail), f"#{idx}: unexpected mac Serialize signature {mac_core!r}")
            mac_core = mac_core[: -len(ser_tail)]
        elif idx == "039":
            mac_core = mac_core.replace("graphwarrust::graphwar_event::GraphwarEvent", "GraphwarEvent")
        elif idx == "154":
            mac_core = mac_core.replace("graphwarrust::graphwar_path_calculator::V32", "graphwar_path_calculator::V32")

        c_sym = _canon_g6_sym(sym_core)
        c_mac = _canon_g6_sym(mac_core)
        require(
            c_sym == c_mac,
            f"#{idx}: canonical concrete_symbol {c_sym!r} != macOS {mac_va:#x} {c_mac!r}",
        )
        return

    # Non-directly-pinned rows: exact full-string binding against live binary proofs + indirect target pins
    if fam == "tls-random-state":
        copy_no = {"048": 1, "120": 2, "207": 3}[idx]
        want = f"std::hash::random::RandomState::new::KEYS thread_local __getit (CGU copy {copy_no})"
        require(sym == want, f"#{idx}: TLS sym {sym!r} != {want!r}")
    elif idx in ("035", "036", "037", "038", "040"):
        if idx == "040":
            want = "<serde_json::ser::Compound<&mut Vec<u8>, CompactFormatter> as serde::ser::SerializeStruct>::serialize_field::<GraphwarColor>"
            require(
                sym == want and any("graphwarrust::graphwar_color_manager::GraphwarColor" in nm for _, _, nms in ctx._pins_for_row for nm in nms),
                f"#{idx}: GraphwarColor serialize_field mismatch {sym!r}",
            )
        else:
            m_val = re.search(r"value ([A-Za-z0-9_:<>]+):", joined)
            require(m_val is not None, f"#{idx}: missing serde value proof in facts")
            vty = m_val.group(1)
            if vty == "graphwar_effect_manager::EffectType":
                vty = "graphwarrust::graphwar_effect_manager::EffectType"
            elif vty == "Option<alloc::string::String>":
                vty = "core::option::Option<alloc::string::String>"
            want = f"<serde_json::ser::Compound<&mut Vec<u8>, CompactFormatter> as serde::ser::SerializeStruct>::serialize_field::<{vty}>"
            require(sym == want, f"#{idx}: serde_field sym {sym!r} != {want!r}")
    elif idx in ("047", "052", "115"):
        require(len(ctx._pins_for_row) >= 1, f"#{idx}: missing thunk target pin")
        tgt_nm = ctx._pins_for_row[-1][2][0]
        m_t = re.match(r"^<(.+) as (core::fmt::(?:Display|Debug))>::fmt$", tgt_nm)
        require(m_t is not None, f"#{idx}: unexpected thunk target {tgt_nm!r}")
        want = _canon_g6_sym(f"<&{m_t.group(1)} as {m_t.group(2)}>::fmt")
        require(_canon_g6_sym(sym) == want, f"#{idx}: thunk sym {_canon_g6_sym(sym)!r} != {want!r}")
    elif idx == "050":
        want = "<graphwarrust::graphwar_event::GraphwarEvent as core::clone::Clone>::clone (#[derive(Clone)])"
        require(sym == want and "63-entry jump table 0x1bf2a0" in joined, f"#{idx}: GraphwarEvent::clone mismatch {sym!r}")
    elif idx == "051":
        want = "<String as FromIterator<char>>::from_iter::<Take<Skip<Chars>>>"
        require(sym == want and "UTF-8 encoder loop" in joined, f"#{idx}: String::from_iter mismatch {sym!r}")
    elif idx == "089":
        want = "rand_distr Ziggurat standard normal sampler (f64, role only)"
        require(addr == 0x4625B0 and sym == want and "ZIG_NORM_X/F" in joined and
                "Linux generic symbol unknown" in joined, f"#{idx}: normal sampler mismatch {sym!r}")
    elif idx == "116":
        want = "<&godot_core::storage::borrow_info_noop::DebugBorrowTracker as core::fmt::Display>::fmt"
        require(sym == want and "DebugBorrowTracker as core::fmt::Display>::fmt" in joined, f"#{idx}: DebugBorrowTracker::fmt mismatch {sym!r}")
    elif idx == "216":
        require(ctx.m.demangle_all(0x195D80) == [sym] and "0x4ffdb0" in joined, f"#{idx}: Expected::fmt mismatch {sym!r}")
    elif idx == "223":
        want = "alloc::collections::VecDeque::<GraphwarEvent>::push_back"
        require(
            sym == want and any("VecDeque<graphwarrust::graphwar_event::GraphwarEvent>>::grow" in nm for _, _, nms in ctx._pins_for_row for nm in nms),
            f"#{idx}: VecDeque<GraphwarEvent>::push_back mismatch {sym!r}",
        )
    elif idx == "226":
        want = "<alloc::string::String as core::fmt::Display>::fmt"
        require(sym == want and "Formatter>::pad" in joined, f"#{idx}: String::Display mismatch {sym!r}")
    else:
        raise AssertionError(f"#{idx}: unhandled row in verify_g6_row_symbol")


def build_rows(ctx):
    rows = []
    for idx, addr, cls, sub, sym, chk in ROWS:
        try:
            ctx._pins_for_row = []
            facts = chk(ctx, addr)
            verify_g6_row_symbol(ctx, idx, addr, cls, sub, sym, facts)
            size = sum(i.size for i in ctx.e.body(addr))
            verdict, ev, reason, c = "resolved", "观测", "-", cls
            detail = "size=0x%x; " % size + "; ".join(facts)
        except (AssertionError, StopIteration, KeyError, IndexError, ValueError) as ex:
            verdict, ev, c = "unresolved", "推断", "real-missing"
            reason = "assertion failed: %s" % (str(ex) or type(ex).__name__)
            detail = "automatic checks did not hold"
        owner = ctx.callers_txt(addr)
        rows.append([idx, "0x%x" % addr, verdict, c, sub, sym, owner, ev, detail.replace("\t", " ").replace("\n", " "), reason])
    return rows


def render(rows):
    return HEADER + "\n" + "\n".join("\t".join(r) for r in rows) + "\n"


def summary(rows):
    cnt = collections.Counter((FAMILY[r[0]], r[2]) for r in rows)
    fams = sorted({k[0] for k in cnt})
    return "\n".join("  %-18s resolved=%d unresolved=%d" % (f, cnt[(f, "resolved")], cnt[(f, "unresolved")]) for f in fams)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    require(len(ROWS) == 68 and [r[0] for r in ROWS] == ASSIGNED and len({r[1] for r in ROWS}) == 68)
    require(all(r[2] in {STD, GD, OTH} for r in ROWS))
    rows = build_rows(Ctx())
    text = render(rows)
    if a.write:
        TSV.write_text(text, encoding="utf8")
    if a.check or not a.write:
        if not TSV.exists() or TSV.read_text(encoding="utf8") != text:
            print("MISMATCH: %s differs from recomputed audit (run --write after reviewing)" % TSV)
            return 1
        res = sum(1 for r in rows if r[2] == "resolved")
        require(res == len(ASSIGNED) and len(rows) == len(ASSIGNED), f"audit194_g6_libs: unresolved rows present ({res}/{len(ASSIGNED)})")
        print("audit194_g6_libs: OK %d rows (%d resolved, %d unresolved)" % (len(rows), res, len(rows) - res))
    print(summary(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
