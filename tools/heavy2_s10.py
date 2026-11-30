#!/usr/bin/env python3
"""heavy2_s10.py —— `0x3c2bc0` 里 **S10 主循环**（`0x3c3cd0..0x3c4848`）的专用分析器（T129，`docs/06-verification.md` (6-176) 用）。

为什么单独写：`tools/heavy2_bbmap.py` 只给**整函数**的块图 + 14 个 SCC，
而 T129 的任务是把 S10（604 条 / 112 块 / 14 个 SCC 里最大的那个）**逐块过一遍**，
需要三样 bbmap 没给的东西：

1. **S10 子图**：只留 `[start,end)` 内的块，**跨边界边**（出 S10 / 从 S10 外进来）单列，
   这样"循环的出口有几个、分别去哪"能直接读；
2. **循环不变量**：对每个 SCC 算 **DEF/USE**（寄存器 + 栈槽 + `[base+disp]` 内存形状），
   `USE - DEF` 的寄存器/槽 = **跨轮不变**（本轮由此逐个报"哪些量每轮变、哪些不变"）；
3. **归纳变量与上界**：块头 `cmp`/`test` 的立即数与被比寄存器、以及该寄存器在循环体内的
   `add/sub/inc/dec/lea` 步长 ⇒ 迭代次数的**上下界来源**（是常量还是外部长度）。

口径（与 bbmap 同）：地址一律 **ELF vaddr**；反汇编是**线性顺扫**（Rust 内联数据会出轨，
所以块表带 `n_insn`/`bytes` 供人核）；**只做机械统计，不做语义猜测**。

用法：
    .reference/venv/bin/python tools/heavy2_s10.py                 # 块图（S10 子图）
    .reference/venv/bin/python tools/heavy2_s10.py --loops          # 子图内 SCC + 入口/出口/回边
    .reference/venv/bin/python tools/heavy2_s10.py --defs           # 每个循环的 DEF/USE/不变量
    .reference/venv/bin/python tools/heavy2_s10.py --dis 0x3c3cd0:0x3c3de0
    .reference/venv/bin/python tools/heavy2_s10.py --tsv out.tsv
"""

import argparse
import os
import sys

from capstone.x86 import (
    X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RIP, X86_REG_RSP, X86_REG_RBP,
)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import heavy2_bbmap as BB  # noqa: E402

FUNC = 0x3C2BC0
S10_START = 0x3C3CD0
S10_END = 0x3C4848

# 步长类指令：`dest` 被按 (寄存器/立即) 加减 ⇒ 归纳变量候选
STEP_MNEM = {"add", "sub", "inc", "dec", "lea", "shl", "sar", "shr", "and", "or"}


def in_s10(b):
    return S10_START <= b["start"] < S10_END


def sub_cfg(blocks):
    """只留 S10 内的块；边分三类：内部边 / 出边 / 入边（从 S10 外进来）。"""
    inner = [b for b in blocks if in_s10(b)]
    inner_starts = {b["start"] for b in inner}
    inner.sort(key=lambda b: b["start"])
    out_edges = {}
    for b in inner:
        for s in b["succ"]:
            if s not in inner_starts:
                out_edges.setdefault(b["start"], []).append(s)
    in_edges = {b["start"]: [] for b in inner}
    for b in blocks:
        for s in b["succ"]:
            if s in inner_starts:
                in_edges[s].append(b["start"])
    return inner, inner_starts, out_edges, in_edges


def scc_subgraph(inner):
    """S10 子图上重算 SCC（跨边界边不参与）。"""
    idx = {b["start"]: b for b in inner}
    index, low, on, stack, sccs, counter = {}, {}, set(), [], [], [0]
    sys.setrecursionlimit(20000)

    def strong(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in idx[v]["succ"]:
            if w not in idx:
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

    for b in inner:
        if b["start"] not in index:
            strong(b["start"])
    loops = [c for c in sccs if len(c) > 1 or (len(c) == 1 and c[0] in idx[c[0]]["succ"])]
    loops.sort(key=lambda c: c[0])
    return loops


def mem_slots(body):
    """从指令体抽 (读栈槽/写栈槽/读堆形状/写堆形状)。栈槽 = [rsp+disp] / [rbp+disp]。"""
    rd_s, wr_s, rd_m, wr_m = set(), set(), set(), set()
    for ins in body:
        try:
            r, w = ins.regs_access()
        except Exception:
            r, w = [], []
        # capstone 的 regs_access 已含显式操作数；这里只额外抽内存形状
        dst_is_mem = bool(ins.operands) and ins.operands[0].type == X86_OP_MEM
        for op in ins.operands:
            if op.type != X86_OP_MEM:
                continue
            m = op.mem
            if m.base == X86_REG_RIP:
                continue
            tgt = wr_m if (dst_is_mem and op is ins.operands[0]) else rd_m
            if m.base in (X86_REG_RSP, X86_REG_RBP) and m.index == 0:
                slot = m.disp if m.disp >= 0 else m.disp
                (wr_s if (dst_is_mem and op is ins.operands[0]) else rd_s).add(slot)
            else:
                base = ins.reg_name(m.base) if m.base else "?"
                idx = ins.reg_name(m.index) if m.index else ""
                sc = m.scale
                tgt.add((base, m.disp, idx, sc))
    return rd_s, wr_s, rd_m, wr_m


def reg_names(ins, regs):
    return sorted(ins.reg_name(r) for r in regs if r)


MNEM_ALIAS = {"eax": "rax", "ax": "rax", "al": "rax", "ebx": "rbx", "bx": "rbx", "bl": "rbx",
              "ecx": "rcx", "cx": "rcx", "cl": "rcx", "edx": "rdx", "dx": "rdx", "dl": "rdx",
              "esi": "rsi", "si": "rsi", "sil": "rsi", "edi": "rdi", "di": "rdi", "dil": "rdi"}


def canon(n):
    return MNEM_ALIAS.get(n, n)


def loop_facts(body_blocks):
    """一个循环体的 DEF/USE + 归纳变量 + 立即数上界候选。"""
    rd, wr = set(), set()
    rd_s, wr_s, rd_m, wr_m = set(), set(), set(), set()
    steps = {}       # 寄存器 -> [(addr, mnem, op_str)]
    cmps = []        # (addr, mnem, op_str, reg, imm)
    consts = []
    for b in body_blocks:
        for ins in b["body"]:
            try:
                r, w = ins.regs_access()
            except Exception:
                r, w = [], []
            for x in r:
                n = ins.reg_name(x)
                if n:
                    rd.add(canon(n))
            for x in w:
                n = ins.reg_name(x)
                if n:
                    wr.add(canon(n))
            rs, ws, rm, wm = mem_slots([ins])
            rd_s |= rs
            wr_s |= ws
            rd_m |= rm
            wr_m |= wm
            mn = ins.mnemonic.split()[0]
            if mn in STEP_MNEM and ins.operands and ins.operands[0].type == X86_OP_REG:
                d = canon(ins.reg_name(ins.operands[0].reg))
                if len(ins.operands) >= 2 and ins.operands[1].type in (X86_OP_IMM, X86_OP_REG):
                    steps.setdefault(d, []).append((ins.address, mn, ins.op_str))
            if mn.startswith("cmp") or mn.startswith("test"):
                if len(ins.operands) >= 2 and ins.operands[1].type == X86_OP_IMM:
                    a = ins.operands[0]
                    rn = canon(ins.reg_name(a.reg)) if a.type == X86_OP_REG else None
                    cmps.append((ins.address, mn, ins.op_str, rn, ins.operands[1].imm))
            if mn in ("mov", "movabs") and ins.operands and ins.operands[0].type == X86_OP_REG \
                    and len(ins.operands) >= 2 and ins.operands[1].type == X86_OP_IMM:
                consts.append((ins.address, ins.reg_name(ins.operands[0].reg), ins.operands[1].imm))
    return dict(rd=rd, wr=wr, rd_s=rd_s, wr_s=wr_s, rd_m=rd_m, wr_m=wr_m,
                steps=steps, cmps=cmps, consts=consts)


def fmt_slot(x):
    return f"{x:+#x}" if x else "0"


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--so", default=None)
    ap.add_argument("--start", default=hex(S10_START))
    ap.add_argument("--end", default=hex(S10_END))
    ap.add_argument("--loops", action="store_true")
    ap.add_argument("--defs", action="store_true")
    ap.add_argument("--dis", nargs="*", default=None)
    ap.add_argument("--tsv", default=None)
    ap.add_argument("--calls", action="store_true")
    ap.add_argument("--slots", action="store_true", help="栈槽读/写索引")
    ap.add_argument("--diff-hb", action="store_true", help="S12 vs S13 探测头逐条同形对照")
    ap.add_argument("--backedges", action="store_true", help="只列回边（succ <= 本块起点）")
    args = ap.parse_args(argv)
    s_start = int(args.start, 16)
    s_end = int(args.end, 16)
    globals()["S10_START"], globals()["S10_END"] = s_start, s_end

    ctx = BB.Ctx(args.so)
    start, end = ctx.fde_extent(FUNC)
    insns, blocks, jt_desc = BB.build_cfg(ctx, start, end)
    inner, inner_starts, out_edges, in_edges = sub_cfg(blocks)
    loops = scc_subgraph(inner)
    owner = {}
    for k, c in enumerate(loops):
        for s in c:
            owner[s] = k

    print(f"# S10 = {s_start:#x}..{s_end:#x}  ({s_end-s_start} B)")
    print(f"# 块 {len(inner)} / 指令 {sum(b['n'] for b in inner)} / 子图 SCC {len(loops)}")
    print(f"# 跳表（全函数）: " + (", ".join(f"{a:#x}:{d[0]} n={d[1]}" for a, d in sorted(jt_desc.items())) or "无"))

    print("\n# === 块图（S10 子图；succ 里带 * 的是出 S10 的边）===")
    for b in inner:
        lp = f" L{owner[b['start']]}" if b["start"] in owner else ""
        outs = out_edges.get(b["start"], [])
        succ = ",".join(
            (f"{s:#x}" + ("*" if s not in inner_starts else "")) for s in b["succ"])
        ins = in_edges[b["start"]]
        entry = " <ENTRY>" if s_start <= b["start"] and not [x for x in ins if s_start <= x < s_end] else ""
        print(f"{b['start']:#08x}..{b['end']:#08x} n={b['n']:3d} term={b['term']:<14} "
              f"succ=[{succ}] in={len(ins)}{entry}{lp}")

    print("\n# 边界边：")
    print("  从 S10 外进入:", {hex(k): [hex(x) for x in v] for k, v in in_edges.items()
                            if any(not (s_start <= x < s_end) for x in v)})
    print("  从 S10 出去  :", {hex(k): [hex(x) for x in v] for k, v in out_edges.items()})

    if args.loops:
        print("\n# === 子图内 SCC（循环）===")
        for k, c in enumerate(loops):
            latches = [b["start"] for b in inner if b["start"] in c
                       for s in b["succ"] if s in c and s <= b["start"]]
            exits = []
            for b in inner:
                if b["start"] not in c:
                    continue
                for s in b["succ"]:
                    if s not in c:
                        exits.append((b["start"], s))
            headers = [h for h in c if any(
                x < s_start or x >= s_end or x not in c for x in in_edges[h])]
            print(f"  L{k}: head {c[0]:#x} blocks {len(c)} span {c[0]:#x}..{c[-1]:#x} "
                  f"n_insn {sum(b['n'] for b in inner if b['start'] in c)}")
            print(f"      入口块(有循环外前驱) {[hex(h) for h in headers]}")
            print(f"      回边(latch->head)   {[(hex(x), hex(y)) for x, y in
                                            [(b['start'], s) for b in inner if b['start'] in c
                                             for s in b['succ'] if s in c and s <= b['start']]]}")
            print(f"      出口 {[(hex(a), hex(b)) for a, b in exits]}")

    if args.defs:
        print("\n# === 每个循环的 DEF/USE（USE-DEF = 跨轮不变）===")
        for k, c in enumerate(loops):
            bs = [b for b in inner if b["start"] in c]
            f = loop_facts(bs)
            inv = f["rd"] - f["wr"]
            print(f"\n  --- L{k} head {c[0]:#x}  blocks {len(c)} ---")
            print(f"  regs   USE={sorted(f['rd'])}")
            print(f"  regs   DEF={sorted(f['wr'])}")
            print(f"  regs   不变(USE-DEF)={sorted(inv)}")
            print(f"  栈槽   USE={sorted(fmt_slot(x) for x in f['rd_s'])}")
            print(f"  栈槽   DEF={sorted(fmt_slot(x) for x in f['wr_s'])}")
            print(f"  栈槽   不变={sorted(fmt_slot(x) for x in f['rd_s'] - f['wr_s'])}")
            print(f"  堆形状 USE={sorted(f['rd_m'])}")
            print(f"  堆形状 DEF={sorted(f['wr_m'])}")
            print(f"  步长候选: " + "; ".join(
                f"{r}: " + ", ".join(f"{a:#x} {m} {o}" for a, m, o in v)
                for r, v in sorted(f["steps"].items())))
            cps = [c2 for c2 in f["cmps"] if c2[3] in f["wr"]]
            print(f"  循环内 cmp 立即数（被比寄存器也在循环内被写）: " + "; ".join(
                f"{a:#x} {m} {o}" for a, m, o, _r, _i in cps))
            print(f"  循环内 mov 立即数: " + "; ".join(
                f"{a:#x} {r}={i:#x}" for a, r, i in f["consts"][:24]))

    if args.calls:
        print("\n# === S10 内全部 call/jmp 目标 ===")
        for b in inner:
            for a, m, t, d in BB.annotate_calls(ctx, b["body"]):
                print(f"  {a:#08x}  {m:<5} -> {ctx.label(t) if t else d}")

    if args.backedges:
        print("\n# === 回边（succ <= 本块起点；嵌套层级由此归约）===")
        n = 0
        for b in inner:
            for s in b["succ"]:
                if s <= b["start"] and s_start <= s < s_end:
                    n += 1
                    kind = "自环" if s == b["start"] else "回边"
                    print(f"  {b['start']:#08x} -> {s:#08x}  {kind}")
        print(f"  # 回边合计 {n} 条")

    if args.slots:
        print("\n# === 栈槽读/写索引（S10 内）===")
        import collections
        use = collections.defaultdict(list)
        for b in inner:
            for ins in b["body"]:
                mn = ins.mnemonic.split()[0]
                allread = (mn.startswith(("cmp", "test", "ucomi", "comi")))
                dstmem = (not allread) and bool(ins.operands) and ins.operands[0].type == X86_OP_MEM
                for k, op in enumerate(ins.operands):
                    if op.type != X86_OP_MEM:
                        continue
                    m = op.mem
                    if m.base not in (X86_REG_RSP, X86_REG_RBP) or m.index != 0:
                        continue
                    w = (k == 0 and dstmem)
                    use[m.disp].append((ins.address, "W" if w else "R",
                                        ins.mnemonic + " " + ins.op_str))
        for slot in sorted(use):
            refs = use[slot]
            w = sum(1 for _a, k, _t in refs if k == "W")
            print(f"  [rsp{fmt_slot(slot)}] {len(refs)} refs (W={w}, R={len(refs)-w})")
            for a, k, t in refs:
                print(f"      {a:#08x} {k} {t}")

    if args.diff_hb:
        # 预注册 §6 K2：S12 / S13 的探测头必须逐条同形（差异只许是分支目标/键源/nop）
        a0, a1 = 0x3C4940, 0x3C49AD      # S12 探测头
        b0, b1 = 0x3C4A50, 0x3C4A50 + (a1 - a0)
        A = [(i.mnemonic, i.op_str) for i in BB.dis_list(ctx, a0, a1)]
        B = [(i.mnemonic, i.op_str) for i in BB.dis_list(ctx, b0, b1)]
        print(f"\n# === K2：S12(0x3c4940) vs S13(0x3c4a50) 探测头 ===")
        print(f"# S12 {len(A)} 条 / S13 {len(B)} 条")
        diffs = []
        for k in range(min(len(A), len(B))):
            if A[k] != B[k]:
                diffs.append((k, A[k], B[k]))
        for k, x, y in diffs:
            print(f"  diff#{k:2d}  {x[0]} {x[1]}   |   {y[0]} {y[1]}")
        kinds = []
        for _k, x, y in diffs:
            if x[0] == y[0] and x[0].startswith("j"):
                kinds.append("分支目标")
            elif x[0] == y[0] == "mov" and x[1].split(",")[0] == y[1].split(",")[0] == "r8d":
                kinds.append("键源寄存器")
            elif x[0] == y[0] == "nop":
                kinds.append("nop 填充")
            else:
                kinds.append("**未归类**")
        print(f"  差异 {len(diffs)}/{len(A)} 条；归类: {kinds}")
        bad = sum(1 for k in kinds if k == "**未归类**")
        print("  K2 " + ("OK（差异全部属已知三类）" if bad == 0 and len(diffs) <= 6 else "不通过"))

    if args.dis:
        for spec in args.dis:
            a, b = spec.split(":")
            a, b = int(a, 16), int(b, 16)
            print(f"\n# dis {a:#x}..{b:#x}")
            for ins in BB.dis_list(ctx, a, b):
                ann = ""
                t = BB.rip_target(ins)
                if t is not None:
                    ann = "  ; " + ctx.ann_data(t, 4 if "ss" in ins.mnemonic else 8)
                print(f"  {ins.address:#08x}  {ins.mnemonic:<8} {ins.op_str}{ann}")

    if args.tsv:
        with open(args.tsv, "w", encoding="utf-8") as f:
            f.write("blk\tstart\tend\tn_insn\tterm\tsucc\tloop\texit\n")
            for i, b in enumerate(inner):
                lp = f"L{owner[b['start']]}" if b["start"] in owner else ""
                outs = ",".join(hex(x) for x in out_edges.get(b["start"], []))
                f.write("\t".join([f"S{i:03d}", f"{b['start']:#x}", f"{b['end']:#x}",
                                   str(b["n"]), b["term"],
                                   ",".join(hex(s) for s in b["succ"]), lp, outs]) + "\n")
        print(f"\n# tsv -> {args.tsv}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
