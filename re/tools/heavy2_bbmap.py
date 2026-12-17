#!/usr/bin/env python3
"""heavy2_bbmap.py —— 大函数的**基本块地图**（T115，`docs/06-verification.md` (6-162) 用）。

为什么需要它：`0x3c2bc0`（`calculate_shot_results`，12 429 B / FDE `0x308d`）一次吃不下去，
任务书要求「先出基本块地图 → 按段落码」。既有工具（`addr_probe.py`）只做到「反汇编一段 + 就地注解」，
没有**块划分 / CFG / 回边（循环）**这一层；本脚本补这一层。

## 只做四件事（不做数据流、不做类型推断）

1. **切块**：leader = 函数入口 ∪ 直接跳转目标 ∪ 条件/uncond 跳转的下一条 ∪ 跳表目标；
2. **连边**：每块的出边（fallthrough / 直接跳 / 跳表多目标 / 间接跳「未知」）；
3. **回边**：`succ` 地址 ≤ 本块起点的边 = 回边 ⇒ 用 SCC 标出**循环头**；
4. **注解**：`call rel32` / `call *GOT` / `lea rip` 三类引用就地解成「谁 / 哪张表 / 哪个串」，
   数据和名字来自 `.rela.dyn` + `fixtures/name_to_addr_v2.tsv`（没有就不注解，**不猜**）。

## 口径

* 地址一律 **ELF vaddr**；函数边界取 `.eh_frame` FDE（Ghidra 表只作对照）。
* 跳表：只认 LLVM 的两种常见形态
  ① `lea reg,[rip+tab]` + `movsxd reg,[reg+idx*4]` + `add reg,base` + `jmp reg`（int32 相对 `tab`）
  ② `jmp [rip+tab + idx*8]`（绝对 8 字节指针）
  两种都不认时，该块标 `indirect-jmp`，**不假装 CFG 完整**（§162 会写明哪几块是这种）。
* 反汇编是**线性**的（从 FDE 起点顺扫）。Rust 生成的 `ud2`/内联数据会让线性扫出轨，
  所以块表里带 `n_insn` 与 `bytes`，供人核对块边界是否离谱。

用法：
    .reference/venv/bin/python tools/heavy2_bbmap.py --va 0x3c2bc0               # 人读地图
    .reference/venv/bin/python tools/heavy2_bbmap.py --va 0x3c2bc0 --tsv out.tsv # 给下游
    .reference/venv/bin/python tools/heavy2_bbmap.py --va 0x3c2bc0 --segments     # 只打段落切分
    .reference/venv/bin/python tools/heavy2_bbmap.py --va 0x3c2bc0 --dis 0x3c2c00:0x3c2d40
"""

import argparse
import os
import struct
import sys

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import (
    X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RIP, X86_REG_INVALID,
)

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(MAIN)
sys.path.insert(0, HERE)
from loc_xrefs import Elf, parse_eh_frame  # noqa: E402

SO_CANDIDATES = [
    os.path.join(REPO_ROOT, ".reference", "game", "libgraphwarrust.so"),
    os.path.join(REPO_ROOT, ".reference", "analysis-repo", "libgraphwarrust.so"),
    os.path.join(REPO_ROOT, ".reference", "steam", "2026-08-28", "libgraphwarrust.so"),
]
NAME_TSV = os.path.join(MAIN, "fixtures", "name_to_addr_v2.tsv")

COND_JMP = {
    "jo", "jno", "js", "jns", "je", "jz", "jne", "jnz", "jb", "jnae", "jc",
    "jnb", "jae", "jnc", "jbe", "jna", "ja", "jnbe", "jl", "jnge", "jge", "jnl",
    "jle", "jng", "jg", "jnle", "jp", "jpe", "jnp", "jpo", "jcxz", "jecxz",
    "jrcxz",
}
TERM = {"ret", "retf", "ud2", "hlt", "jmp", "ljmp"} | COND_JMP


def default_so():
    for p in SO_CANDIDATES:
        if os.path.exists(p):
            return p
    raise SystemExit("找不到原版 .so；候选：\n  " + "\n  ".join(SO_CANDIDATES))


def load_names(path=NAME_TSV):
    """addr_int -> 真名（`module::Type::fn`）。表由 tools/three_way_match.py 生成。"""
    out = {}
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8"):
        if line.startswith("#"):
            continue
        f = line.rstrip("\n").split("\t")
        if len(f) < 4:
            continue
        try:
            a = int(f[3], 16)
        except ValueError:
            continue
        mod, typ, fn = f[0], f[1], f[2]
        out[a] = (f"{typ}::{fn}" if typ else fn, mod)
    return out


class Ctx:
    def __init__(self, so=None):
        self.so_path = so or default_so()
        self.elf = Elf(self.so_path)
        eh = self.elf.sec(".eh_frame")
        try:
            fdes = parse_eh_frame(
                self.elf.data[eh["offset"]: eh["offset"] + eh["size"]], eh["addr"])
        except Exception:
            fdes = []
        self.fdes = sorted((st, st + ln) for st, ln in fdes if ln)
        self.names = load_names()
        # .rela.dyn 的 R_X86_64_RELATIVE：GOT 槽 -> addend（= 目标 vaddr）
        self.relocs = {}
        self.relocs = dict(self.elf.relative_relocs())
        self.md = Cs(CS_ARCH_X86, CS_MODE_64)
        self.md.detail = True

    # ---- 地址 -> 字节 ---------------------------------------------------
    def bytes_at(self, va, n):
        return self.elf.read(va, n)

    def fde_extent(self, va):
        for s, e in self.fdes:
            if s <= va < e:
                return s, e
        return None

    # ---- 注解 -----------------------------------------------------------
    def read_str(self, va, limit=96):
        b = self.elf.read(va, limit)
        if not b:
            return None
        z = b.find(b"\0")
        if z <= 0:
            return None
        s = b[:z]
        if all(32 <= c < 127 for c in s):
            return s.decode("ascii")
        # UTF-8（中文提示串）
        try:
            t = s.decode("utf-8")
        except UnicodeDecodeError:
            return None
        if all(c.isprintable() for c in t):
            return t
        return None

    def read_f64(self, va):
        b = self.elf.read(va, 8)
        if not b or len(b) < 8:
            return None
        return struct.unpack("<d", b)[0]

    def read_f32(self, va):
        b = self.elf.read(va, 4)
        if not b or len(b) < 4:
            return None
        return struct.unpack("<f", b)[0]

    def name_of(self, va):
        e = self.names.get(va)
        return e[0] if e else None

    def label(self, va):
        n = self.name_of(va)
        if n:
            return f"{va:#x}({n})"
        # 落在某个已知函数的内部
        for a, (nm, _m) in self.names.items():
            ex = self.fde_extent(a)
            if ex and ex[0] <= va < ex[1]:
                return f"{va:#x}({nm}+{va-a:#x})"
        return f"{va:#x}"

    def ann_data(self, va, size=8):
        """一个 rip 相对目标的注解：串 / f64 / f32 / 名字 / 跳表。"""
        parts = []
        s = self.read_str(va)
        if s is not None:
            parts.append(f'str"{s}"')
        d = self.read_f64(va)
        if d is not None and d == d and abs(d) not in (float("inf"),):
            if 0.0 < abs(d) < 1e300:
                parts.append(f"f64={d!r}")
        if size == 4:
            f = self.read_f32(va)
            if f is not None:
                parts.append(f"f32={f!r}")
        n = self.name_of(va)
        if n:
            parts.append(f"sym={n}")
        if va in self.relocs:
            parts.append(f"got->{self.relocs[va]:#x}({self.label(self.relocs[va])})")
        return " ".join(parts)


def dis_list(ctx, start, end):
    out = []
    buf = ctx.bytes_at(start, end - start)
    if buf is None:
        raise SystemExit(f"读不到 {start:#x}..{end:#x}")
    for i in ctx.md.disasm(buf, start):
        out.append(i)
    return out


def rip_target(ins):
    for op in ins.operands:
        if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
            return ins.address + ins.size + op.mem.disp
    return None


def is_indirect_jmp(ins):
    if ins.mnemonic.split()[0] not in ("jmp",):
        return False
    return ins.operands and ins.operands[0].type != X86_OP_IMM


def jt_targets(ctx, insns, idx):
    """在 `insns[idx]` 是间接 `jmp` 时，回看 6 条指令找跳表，展开成目标列表。

    返回 (targets, desc) —— targets 为空表示没认出来。
    """
    ins = insns[idx]
    # 形态 ②：jmp qword ptr [rip+tab+idx*8]
    t = rip_target(ins)
    if t is not None and ins.operands[0].type == X86_OP_MEM:
        n = 64
        b = ctx.bytes_at(t, 8 * n)
        if b:
            tg = []
            for k in range(n):
                v = struct.unpack_from("<Q", b, 8 * k)[0]
                ex = ctx.fde_extent(v)
                if not ex or not (ex[0] <= v < ex[1]):
                    break
                tg.append(v)
            if tg:
                return tg, f"abs8 @{t:#x}"
    # 形态 ①：lea reg,[rip+tab] ... jmp reg
    base_reg = None
    tab = None
    for k in range(idx - 1, max(-1, idx - 8), -1):
        p = insns[k]
        if p.mnemonic == "lea":
            rt = rip_target(p)
            if rt is not None and len(p.operands) == 2 and p.operands[0].type == X86_OP_REG:
                base_reg = p.operands[0].reg
                tab = rt
                break
    if tab is None:
        return [], ""
    n = 128
    b = ctx.bytes_at(tab, 4 * n)
    if not b:
        return [], ""
    tg = []
    used_anchor = None
    for anchor in (tab,):
        tg = []
        for k in range(n):
            if 4 * k + 4 > len(b):
                break
            rel = struct.unpack_from("<i", b, 4 * k)[0]
            tgt = (anchor + rel) & 0xFFFFFFFFFFFFFFFF
            ex = ctx.fde_extent(tgt)
            if not ex or not (ex[0] <= tgt < ex[1]):
                break
            tg.append(tgt)
        if tg:
            used_anchor = anchor
            break
    if tg:
        return tg, f"rel32 @{used_anchor:#x} (reg={base_reg and ctx.md.reg_name(base_reg)})"
    return [], ""


def build_cfg(ctx, start, end):
    insns = dis_list(ctx, start, end)
    by_addr = {i.address: k for k, i in enumerate(insns)}
    leaders = {start}
    jt_desc = {}
    for k, ins in enumerate(insns):
        m = ins.mnemonic.split()[0]
        if m in COND_JMP:
            if ins.operands and ins.operands[0].type == X86_OP_IMM:
                leaders.add(ins.operands[0].imm)
            if k + 1 < len(insns):
                leaders.add(insns[k + 1].address)
        elif m == "jmp":
            if ins.operands and ins.operands[0].type == X86_OP_IMM:
                leaders.add(ins.operands[0].imm)
            else:
                tg, desc = jt_targets(ctx, insns, k)
                if tg:
                    jt_desc[ins.address] = (desc, len(tg))
                    leaders.update(tg)
                else:
                    jt_desc[ins.address] = ("unresolved", 0)
        elif m in ("ret", "retf", "ud2", "hlt"):
            if k + 1 < len(insns):
                leaders.add(insns[k + 1].address)
    leaders = sorted(a for a in leaders if start <= a < end)
    blocks = []
    for bi, lead in enumerate(leaders):
        li = by_addr.get(lead)
        if li is None:
            continue
        nxt_lead = leaders[bi + 1] if bi + 1 < len(leaders) else end
        body = []
        k = li
        while k < len(insns) and insns[k].address < nxt_lead:
            body.append(insns[k])
            m = insns[k].mnemonic.split()[0]
            if m in TERM:
                break
            k += 1
        if not body:
            continue
        last = body[-1]
        m = last.mnemonic.split()[0]
        succ = []
        kind = m
        if m in COND_JMP:
            if last.operands and last.operands[0].type == X86_OP_IMM:
                succ.append(last.operands[0].imm)
            nxt = last.address + last.size
            if nxt < end:
                succ.append(nxt)
        elif m == "jmp":
            if last.operands and last.operands[0].type == X86_OP_IMM:
                succ.append(last.operands[0].imm)
            else:
                tg, desc = jt_targets(ctx, insns, len(insns) - 1 - insns[::-1].index(last))
                succ.extend(tg)
                if not tg:
                    kind = "indirect-jmp"
        elif m in ("ret", "retf", "ud2", "hlt"):
            pass
        else:
            nxt = last.address + last.size
            if nxt < end:
                succ.append(nxt)
            kind = "fallthrough"
        blocks.append(dict(
            start=lead, end=body[-1].address + body[-1].size, n=len(body),
            body=body, succ=[s for s in succ if start <= s < end], term=kind,
            last=last,
        ))
    return insns, blocks, jt_desc


def annotate_calls(ctx, body):
    calls = []
    for ins in body:
        m = ins.mnemonic.split()[0]
        if m not in ("call", "jmp"):
            continue
        if not ins.operands:
            continue
        op = ins.operands[0]
        if op.type == X86_OP_IMM:
            calls.append((ins.address, m, op.imm, "direct"))
        elif op.type == X86_OP_MEM:
            t = rip_target(ins)
            if t is not None and t in ctx.relocs:
                calls.append((ins.address, m, ctx.relocs[t], f"got@{t:#x}"))
            elif t is not None:
                calls.append((ins.address, m, t, f"mem@{t:#x}"))
        elif op.type == X86_OP_REG:
            calls.append((ins.address, m, None, "reg:" + ctx.md.reg_name(op.reg)))
    return calls


def scc_loops(blocks):
    """Tarjan SCC；>1 块或自环的 SCC = 循环体。返回 {start: scc_id} 与 scc 列表。"""
    idx_of = {b["start"]: k for k, b in enumerate(blocks)}
    index = {}
    low = {}
    on = set()
    stack = []
    sccs = []
    counter = [0]
    sys.setrecursionlimit(10000)

    def strong(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in blocks[idx_of[v]]["succ"]:
            if w not in idx_of:
                continue
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            sccs.append(sorted(comp))

    for b in blocks:
        if b["start"] not in index:
            strong(b["start"])
    loops = [c for c in sccs if len(c) > 1 or (len(c) == 1 and c[0] in blocks[idx_of[c[0]]]["succ"])]
    owner = {}
    for k, c in enumerate(loops):
        for s in c:
            owner[s] = k
    return loops, owner


def fmt_map(ctx, blocks, loops, owner, jt_desc):
    lines = []
    lines.append(f"# {len(blocks)} 块 / {len(loops)} 个自然循环（SCC）")
    for k, b in enumerate(blocks):
        tag = ""
        if b["start"] in owner:
            tag = f"  [Loop L{owner[b['start']]}]"
        if b["start"] in jt_desc and b["start"] in {x for v in jt_desc.values() for x in [v]}:
            pass
        calls = annotate_calls(ctx, b["body"])
        cs = " ".join(
            f"{a:#x}:{m}->{ctx.label(t) if t else d}" for a, m, t, d in calls
        )
        extra = ""
        if b["last"].address in jt_desc:
            d, n = jt_desc[b["last"].address]
            extra = f" JT[{d} n={n}]"
        lines.append(
            f"B{k:03d} {b['start']:#08x}..{b['end']:#08x} "
            f"n={b['n']:3d} term={b['term']:<14} succ={[hex(s) for s in b['succ']]}{tag}{extra}"
        )
        if cs:
            lines.append(f"      calls: {cs}")
    return lines


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--va", default="0x3c2bc0")
    ap.add_argument("--end", default=None)
    ap.add_argument("--so", default=None)
    ap.add_argument("--tsv", default=None)
    ap.add_argument("--segments", action="store_true")
    ap.add_argument("--dis", nargs="*", default=None, help="额外反汇编地址范围 a:b")
    args = ap.parse_args(argv)

    ctx = Ctx(args.so)
    va = int(args.va, 16)
    ex = ctx.fde_extent(va)
    if not ex:
        raise SystemExit(f"{va:#x} 不在任何 FDE 里")
    start, end = ex
    if args.end:
        end = int(args.end, 16)
    print(f"# {va:#x} FDE {start:#x}..{end:#x} size {end-start:#x} ({end-start} B)")
    print(f"# so {ctx.so_path}")
    nm = ctx.name_of(start)
    print(f"# name {nm}")

    insns, blocks, jt_desc = build_cfg(ctx, start, end)
    loops, owner = scc_loops(blocks)
    print(f"# insns {len(insns)} / blocks {len(blocks)} / loops {len(loops)}")
    if jt_desc:
        print("# jump tables: " + ", ".join(
            f"{a:#x}:{d[0]} n={d[1]}" for a, d in sorted(jt_desc.items())))
    print()
    for ln in fmt_map(ctx, blocks, loops, owner, jt_desc):
        print(ln)
    if loops:
        print()
        print("# 循环（SCC）：")
        for k, c in enumerate(loops):
            print(f"  L{k}: head {c[0]:#x}  blocks {len(c)}  span {c[0]:#x}..{c[-1]:#x}")
    if args.dis:
        for spec in args.dis:
            a, b = spec.split(":")
            a, b = int(a, 16), int(b, 16)
            print(f"\n# dis {a:#x}..{b:#x}")
            for ins in dis_list(ctx, a, b):
                ann = ""
                t = rip_target(ins)
                if t is not None:
                    ann = "  ; " + ctx.ann_data(t, 4 if "ss" in ins.mnemonic else 8)
                print(f"  {ins.address:#08x}  {ins.mnemonic:<8} {ins.op_str}{ann}")
    if args.tsv:
        with open(args.tsv, "w", encoding="utf-8") as f:
            f.write("blk\tstart\tend\tn_insn\tterm\tsucc\tloop\tcalls\n")
            for k, b in enumerate(blocks):
                calls = annotate_calls(ctx, b["body"])
                cs = ";".join(
                    (ctx.label(t) if t else d) for _a, _m, t, d in calls)
                lp = f"L{owner[b['start']]}" if b["start"] in owner else ""
                f.write("\t".join([
                    f"B{k:03d}", f"{b['start']:#x}", f"{b['end']:#x}", str(b["n"]),
                    b["term"], ",".join(hex(s) for s in b["succ"]), lp, cs,
                ]) + "\n")
        print(f"\n# tsv -> {args.tsv}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
