#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T121 —— F3「判不了」37 条（`hyb-miss` 19 + `noname` 18）的**扩展证据轴**与逐条判决。

按 `fixtures/f3_unjudgeable_plan.txt` §2 固定样本。历史实施与偏差见
`91f8794b:docs/06-verification.md` §167。预注册的 R4 数量门槛见当前验证 §903。
R0 检查 FDE，R1/R2/R3 在 Location 键组里用名字和尺寸筛候选。
FDE 不独立只说明这些地址共享展开区间，不能单凭它推断源码边界。

## 它**不**做什么（照预注册 §7）

固定预注册样本，只读历史台账，`--out` 可另存到新文件；
不给"高置信"这类非四档词汇；`S` 顺序轴与 `F` 结构轴**只作旁证、不进名字**（预注册 R6）。

## 用法

    PY=.reference/venv/bin/python
    $PY tools/f3_unjudgeable.py control    # 预注册 R4 数量不足，control 返回 1
    $PY tools/f3_unjudgeable.py run        # 核对历史表前 17 列
    $PY tools/f3_unjudgeable.py axes       # 核对 fixtures/f3_unjudgeable_axes.tsv（正对照 P1 的分层表）
    $PY tools/f3_unjudgeable.py explain 0x4ebbe0   # 单条：键组 + 逐构建候选 + 判定

需要 `capstone`（走仓库 `.reference/venv`）。四份构建都在 `.reference/` 下，不入库。
"""

import argparse
import bisect
import collections
import hashlib
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from capstone import Cs, CS_ARCH_X86, CS_MODE_64   # noqa: E402

import three_way_match as TW          # noqa: E402
import sym_match as SM                # noqa: E402
import loc_xrefs as LX                # noqa: E402
import rust_sym                       # noqa: E402

PLAN = os.path.join(ROOT, "fixtures/f3_unjudgeable_plan.txt")
BND_TSV = os.path.join(ROOT, "fixtures/boundary_audit.tsv")
V2_TSV = os.path.join(ROOT, "fixtures/name_to_addr_v2.tsv")
OUT_TSV = os.path.join(ROOT, "fixtures/f3_unjudgeable.tsv")
AXES_TSV = os.path.join(ROOT, "fixtures/f3_unjudgeable_axes.tsv")

SIZE_LO, SIZE_HI = 0.5, 2.0            # G1
# gdext 宏族的**方法段后缀**（`SM.name_key` 会把 `<X as ImplementsGodotApi>` 这一段吃掉，
# 所以只能按后缀判；实测 `entity_drawer::EntityDrawer::__register_methods` 这种形态）。
MACRO_FAMILY = ("::__init::__inner_init", "::__register_methods", "::__register_constants")
# 正对照 P1 量出来的**逐构建复现率**（`control` 子命令打印）：android 0.974 / win 0.936 /
# win_old **0.433**。预注册 §5-P1 的闸门是「<0.60 的构建轴不许单独用于 R2」⇒ win_old 只能
# 当**佐证**，不能单独定名。这是**偏差 D1**（判据收紧，不改预注册文件；登记在 91f8794b:docs/06-verification.md §167）。
P1_REPRO = {"android": 0.974, "win": 0.936, "win_old": 0.433}
R2_ELIGIBLE = {t for t, r in P1_REPRO.items() if r >= 0.60}
# 偏差 D2：G2 的「键集包含」在**严格超集**上会产生假阳性（正对照 P1 里 win 的 3 条全部是
# 「候选键集 = 目标键集 + 一个别的模块的键」，典型是闭包/薄壳把 `weak_caller.rs:11:28` 带进来）。
# ⇒ 收紧为：**精确等键集优先**；只有「没有任何精确匹配者」时才允许严格超集进候选。
EXACT_FIRST = True


# ===========================================================================
# 0. 读夹具（**只读**）
# ===========================================================================
def read_u37():
    """Replay the population registered in §2, independent of later reclassification."""
    classes = {"G": "na:gdext-glue", "S": "na:std-mono", "U": "unknown", "R": "real-missing"}
    with open(PLAN, encoding="utf-8") as f:
        rows = [line for line in f if line.startswith("| ") and " | `0x" in line]
    digest = hashlib.sha256("".join(rows).encode()).hexdigest()
    if len(rows) != 37 or digest != "49eaddb1a88e0cc418ca8a1d20ee8dc310cb1c1d30e87243afdec52d9c95072b":
        raise ValueError("T121 §2: changed or incomplete 37-member cohort")
    out = []
    for line in rows:
        _, addr, subclass, code, _, pred = line.strip("| \n").replace("`", "").split(" | ")
        out.append(dict(addr=addr, pred_name=pred, subclass=subclass, na=classes[code]))
    return sorted(out, key=lambda r: int(r["addr"], 16))


def read_bnd():
    d = {}
    for line in open(BND_TSV, encoding="utf-8"):
        if line.startswith("#") or not line.strip():
            continue
        f = line.rstrip("\n").split("\t")
        if not f[0].startswith("0x"):
            continue
        d[f[0]] = dict(name=f[1], name_src=f[2], loc_file=f[3],
                       loc_lines=f[4], loc_other=f[5], ours=f[7], verdict=f[9])
    return d


def read_v2_truth():
    """→ {vaddr:int -> 源码名 str}；只取有地址且 role=outer 的行（冻结时的标签，后来的勘误另核）。"""
    out = {}
    started = False
    for line in open(V2_TSV, encoding="utf-8"):
        if line.startswith("#"):
            continue
        f = line.rstrip("\n").split("\t")
        if not started:
            if f[0] == "module":
                started = True
            continue
        if len(f) < 11 or not f[3].startswith("0x") or f[10] != "outer":
            continue
        name = "::".join(x for x in (f[0], f[1], f[2]) if x)
        va = int(f[3], 16)
        if va in out:
            raise ValueError(f"duplicate v2 outer address: {va:#x}")
        out[va] = name
    if len(out) != 312:
        raise ValueError(f"expected 312 historical outer labels, found {len(out)}")
    return out


# ===========================================================================
# 1. 四份构建的索引（复用 three_way_match 的缓存；不重扫）
# ===========================================================================
class World:
    def __init__(self, verbose=True):
        class A:
            pass
        a = A()
        a.linux, a.android = TW.DEFAULT_LINUX, TW.DEFAULT_ANDROID
        a.win, a.win_old = TW.DEFAULT_WIN, TW.DEFAULT_WIN_OLD
        a.funcstarts = SM.DEFAULT_FUNCSTARTS
        a.force = False
        self.sides = TW.load_all(a, verbose=verbose)
        self.raw = {}            # tag -> {va: [源码名...]}（**全部**名字，不只游戏名）
        self.game = {}           # tag -> {va: [源码名...]}（只有游戏名）
        for tag, s in self.sides.items():
            alln = sorted({n for va in s.universe for n in (s.universe[va].get("name") or ())})
            dem = SM.demangle(alln)
            ND = {}
            for n, d in zip(alln, dem):
                k = SM.name_key(d)
                if k:
                    ND[n] = ("::".join(x for x in k if x), rust_sym.is_game_name(n))
            idx = collections.defaultdict(list)
            gidx = collections.defaultdict(list)
            for va, f in s.universe.items():
                for n in (f.get("name") or ()):
                    if n in ND:
                        nm, isg = ND[n]
                        idx[va].append(nm)
                        if isg:
                            gidx[va].append(nm)
            self.raw[tag] = {va: sorted(set(v)) for va, v in idx.items()}
            self.game[tag] = {va: sorted(set(v)) for va, v in gidx.items()}
        # 二级缓存（`Side.from_state` 把 obj 置 None）⇒ 自己开一份镜像给 capstone 用
        self.objs = dict(linux=SM.Elf(TW.DEFAULT_LINUX), android=SM.Elf(TW.DEFAULT_ANDROID),
                         win=TW.Pe(TW.DEFAULT_WIN), win_old=TW.Pe(TW.DEFAULT_WIN_OLD))
        # R0 例外：有独立符号表名字锚的地址不受 FDE 闸门约束
        global V2_TRUTH_HINT
        V2_TRUTH_HINT = set(read_v2_truth())
        # Linux 侧 FDE 边界（R0 的射程）
        elf = LX.Elf(TW.DEFAULT_LINUX)
        eh = elf.sec(".eh_frame")
        fdes = LX.parse_eh_frame(elf.data[eh["offset"]:eh["offset"] + eh["size"]], eh["addr"])
        self.fde_starts = {a for a, _l in fdes}
        self.fde_rng = sorted((a, a + size) for a, size in fdes if size)
        self._fde_lo = [a for a, _ in self.fde_rng]

    # -- 基础查询 ---------------------------------------------------------
    def fde_of(self, va):
        """→ (start,end) 包含 va 的 FDE；va 是起点时返回自己的。"""
        i = bisect.bisect_right(self._fde_lo, va) - 1
        if 0 <= i < len(self.fde_rng):
            a, b = self.fde_rng[i]
            if a <= va < b:
                return (a, b)
        return None

    def fde_size(self, va):
        r = self.fde_of(va)
        return (r[1] - r[0]) if r else None

    def keys(self, tag, va):
        s = self.sides[tag]
        return TW.src_only(s.func_locs.get(va, set()))

    def refs(self, tag, K):
        """→ 引用 K 里任一键的函数集合。"""
        s = self.sides[tag]
        out = set()
        for k in K:
            out |= s.key_funcs.get(k, set())
        return out

    # -- R3x 结构签名（偏差 D3，见 91f8794b:docs/06-verification.md §167）--------------------------
    def body_size(self, tag, va):
        """函数体长度：Linux 侧若 va 本身就是 FDE 起点则用 **FDE 尺寸**（Ghidra 相邻起点会把真函数
        切短，见 §165.2 的 0x4eb920 一例：Ghidra 只给 43 B，FDE 给 171 B）；否则用特征库的尺寸。"""
        fe = self.sides[tag].feats[va]["size"]
        if tag == "linux":
            f = self.fde_of(va)
            if f and f[0] == va:
                return f[1] - f[0]
        return fe

    def sig(self, tag, va):
        """离散语义签名：自递归次数 / f64 算术条数 / 间接跳转条数 / ret 条数。

        ⚠️ 这**不是** T87 的 F 轴（F 轴是"归一化最近邻相似度"，只给 `hyb:*` 候选、永不定名）。
        这里是**精确等值谓词**：只在"键组 n ↔ 候选 n"且**同一个谓词组合恰好只命中一个候选**时用它，
        而且要求在 ≥2 份参照构建上给出同一个答案。与"看起来像"的区别是：它是**可复现的布尔判据**。
        """
        size = self.body_size(tag, va)
        if not size:
            return None
        md = Cs(CS_ARCH_X86, CS_MODE_64)
        md.detail = True
        cnt = collections.Counter()
        selfc = 0
        for ins in md.disasm(self.objs[tag].read(va, size), va):
            cnt[ins.mnemonic] += 1
            if ins.mnemonic == "call" and ins.operands and ins.operands[0].type == 2 \
                    and ins.operands[0].imm == va:
                selfc += 1
        return dict(selfc=selfc, arith=cnt["addsd"] + cnt["subsd"] + cnt["mulsd"] +
                                   cnt["divsd"] + cnt["sqrtsd"],
                    jmpreg=cnt["jmp"], nret=cnt["ret"], ncall=cnt["call"], size=size)

    def cand(self, tag, va, with_gate=True, keys=None, fsize=None):
        """R1/R2 的候选集：≥1 个具名引用者，G2 包含 + G1 尺寸相容。→ {name: [(g, size, ratio)]}"""
        K = keys if keys is not None else self.keys("linux", va)
        if not K:
            return {}
        if fsize is None:
            fa = self.fde_of(va)
            fsize = (fa[1] - fa[0]) if fa else self.sides["linux"].feats[va]["size"]
        out = collections.defaultdict(list)
        strict = collections.defaultdict(list)
        for g in self.refs(tag, K):
            Kg = self.keys(tag, g)
            if not (K <= Kg):                      # G2
                continue
            gsize = self.sides[tag].feats[g]["size"]
            if not gsize:
                continue
            r = fsize / float(gsize)
            if with_gate and not (SIZE_LO <= r <= SIZE_HI):   # G1
                continue
            tgt = out if (not EXACT_FIRST or K == Kg) else strict
            for nm in self.raw[tag].get(g, ()):
                tgt[nm].append((g, gsize, round(r, 3)))
        if EXACT_FIRST and not out:
            out = strict
        return dict(out)


SIG_KEYS = ("selfc", "arith", "jmpreg", "nret", "ncall")

# R0 的例外：527 里有 4 条不是 FDE 起点，其中 2 条（`0x4eb86a` = remove_offset、
# `0x4eccb3` = to_string_recursive）**已经有独立的符号表名字锚**（`name_to_addr_v2` 的唯一锚）。
# 符号表是**另一条独立证据**，不能被 `.eh_frame` 单独推翻 ⇒ R0 只对"没有独立名字锚"的地址生效。
# 正对照 P2 会把这条射程打出来（`527 里 4 条射程外，其中 2 条被本例外豁免`）。
V2_TRUTH_HINT = set()
# R3（预注册 §4「同键组内排除法」）的动态结果：{FDE 起点 -> (名字, 依据串)}。由 `r3_eliminate()` 填。
R3_HINTS = {}


def sig_match(W, va, per):
    """R3x：目标 f 与候选 g 在**同 ISA**（win / win_old）上的**离散签名完全相等** ⇒ 定名。

    只在 L 轴已失效（`|cand| ≥ 2` 或 0）时调用；要求：
      ① 该构建有 ≥2 个具名候选（否则 L 轴就够了，不需要这条轴）；
      ② f 的签名与**恰好一个**候选 g 的签名在 5 个分量上**全部相等**；
      ③ 该候选名唯一。
    档位：**≥2 份同 ISA 构建各自独立给出同一答案 ⇒ 观测**；只有 1 份 ⇒ 观测（单构建锚）。
    android 是 arm64，x86 反汇编器对它是空的 ⇒ 该轴**不覆盖** android（写进报告，别当成"沉默"）。
    """
    fs = W.sig("linux", va)
    if not fs:
        return None
    answers = {}
    for tag in ("win", "win_old"):
        cand = per.get(tag) or {}
        if len(cand) < 2:
            continue
        hits = collections.defaultdict(list)
        for nm, lst in cand.items():
            for (g, _sz, _r) in lst:
                gs = W.sig(tag, g)
                if not gs:
                    continue
                if all(gs[k] == fs[k] for k in SIG_KEYS):
                    hits[nm].append((g, gs))
        if len(hits) == 1:
            answers[tag] = (list(hits)[0], list(hits.values())[0][0][0])
    if not answers:
        return None
    names = {v[0] for v in answers.values()}
    if len(names) != 1:
        return None
    nm = list(names)[0]
    builds = sorted(answers)
    return dict(name=nm, builds=builds,
                grade="观测" if len(builds) >= 2 else "推断",
                detail="L 轴歧义（候选名数 %s）；同 ISA 逐指令签名在 %s 上唯一命中：%s"
                       % ("/".join("%s=%d" % (t, len(per[t])) for t in ("win", "win_old")),
                          "+".join(builds),
                          "; ".join("%s=0x%x 签名=%s" % (t, answers[t][1],
                                                        tuple(W.sig(t, answers[t][1])[k] for k in SIG_KEYS))
                                    for t in builds)))


def name_class(n):
    if not n:
        return "?"
    head = n.lstrip("<").split("::")[0]
    if head in ("core", "alloc", "std", "hashbrown", "compiler_builtins", "libc",
                "panic_unwind", "backtrace", "addr2line", "gimli", "miniz_oxide"):
        return "std"
    if head in ("godot_core", "godot_cell", "godot_ffi"):
        return "engine"
    if head == "graphwarrust":
        return "game"
    return "other"


def is_macro(n):
    return any(n.endswith(m) for m in MACRO_FAMILY)


# ===========================================================================
# 2. 判据 R0..R5（预注册 §4，顺序判定、命中即停）
# ===========================================================================
def fde_keys(W, start):
    """一个 FDE 函数引用的 `src` 键集 = 它范围内**所有 Ghidra 入口**的键集之并。

    为什么必须这样：键归属用的是 Ghidra 边界（`boundary_audit` 口径），而 Ghidra 会把一个
    FDE 函数切成几段；主段可能一条 `lea` 都没有（实测 `0x4eb920` 的主段 0x2b 字节内 0 个
    Location 引用，`lea` 全在 0x4eb94b 之后的那段里）。
    """
    f = W.fde_of(start)
    if not f:
        return W.keys("linux", start)
    out = set()
    for g in W.sides["linux"].universe:
        if f[0] <= g < f[1]:
            out |= W.keys("linux", g)
    return out


def adjudicate(W, va, K=None, fsize=None, use_r3=True):
    """→ dict(rule, verdict, name, rule_axis, grade, cls, detail)"""
    lin = K if K is not None else W.keys("linux", va)
    group = {g for g in W.refs("linux", lin)} if lin else set()
    per = {tag: W.cand(tag, va, keys=lin, fsize=fsize) for tag in ("android", "win", "win_old")}
    named = {tag: (list(c)[0] if len(c) == 1 else None) for tag, c in per.items()}
    multi = {tag: list(c) for tag, c in per.items() if len(c) >= 2}
    rec = dict(addr="0x%x" % va, keys=len(lin), group=len(group),
               n_cand={tag: len(per[tag]) for tag in per}, per=per, named=named)

    # ---- R0：FDE 边界闸门（优先级最高）
    if va not in W.fde_starts and va not in V2_TRUTH_HINT:
        fde = W.fde_of(va)
        inner = None
        if fde and fde[0] != va:
            inner = adjudicate(W, fde[0], K=fde_keys(W, fde[0]), fsize=fde[1] - fde[0],
                               use_r3=use_r3)
        rec.update(rule="R0", verdict="非独立函数边界",
                   rule_axis="R0·FDE 边界",
                   grade="观测",
                   cls="na:ghidra-split",
                   name=("→ FDE 函数 0x%x 的名字：%s" % (fde[0], inner["name"])) if inner else
                        ("(属 FDE 0x%x..0x%x)" % fde if fde else "不在任何 FDE 内"),
                   detail="该地址不是 .eh_frame FDE 起点，落在 FDE 0x%x..0x%x 内 ⇒ 是那个函数体内的地址，"
                          "不是一个独立的源码函数边界" % fde if fde else "不在任何 FDE 内")
        return rec

    # ---- R1：三构建共识
    defined = {t: n for t, n in named.items() if n}
    if len(defined) >= 2 and len(set(defined.values())) == 1:
        nm = list(defined.values())[0]
        rec.update(rule="R1", verdict="定名", name=nm,
                   rule_axis="R1·三构建共识(%s)" % "+".join(sorted(defined)),
                   grade="观测", cls=name_class(nm),
                   detail="三构建里 %d 个给出唯一候选且完全一致" % len(defined))
        return rec

    # ---- R2：单构建锚（其余两份**一个候选都没有**）
    if len(defined) == 1:
        tag, nm = list(defined.items())[0]
        others = [t for t in per if t != tag]
        if tag in R2_ELIGIBLE and all(len(per[t]) == 0 for t in others):
            rec.update(rule="R2", verdict="定名", name=nm,
                       rule_axis="R2·单构建锚(%s)" % tag, grade="观测（单构建锚）",
                       cls=name_class(nm),
                       detail="只有 %s 给出 1 个候选；另外两份构建 0 候选（沉默，不是歧义）" % tag)
            return rec

    # ---- R3：同键组内排除法（预注册 §4-R3；档位＝推断）
    if use_r3 and va in R3_HINTS:
        nm, why = R3_HINTS[va]
        rec.update(rule="R3", verdict="定名", name=nm,
                   rule_axis="R3·同键组内排除法", grade="推断",
                   cls=name_class(nm), detail=why)
        return rec

    # ---- R4：宏族（有具名候选但都是 gdext 宏产物）
    allc = []
    for tag, lst in multi.items():
        allc += lst
    uniq_per_build = {t: len(c) for t, c in per.items()}
    if (sum(count >= 2 for count in uniq_per_build.values()) >= 2
            and all(is_macro(n) for c in per.values() for n in c)):
        # 偏差 D3 的签名轴**只当旁证**：它在真值集里**没有可建的对照人群**（见 control_p4 与
        # 91f8794b:docs/06-verification.md §167 的 D3/D5），所以**不许**用它定名，只能写进 detail。
        side = sig_match(W, va, per)
        note = ("；旁证（**不定名**）：同 ISA 逐指令签名唯一指向 `%s`（%s）"
                % (side["name"], side["grade"])) if side else ""
        rec.update(rule="R4", verdict="na:gdext-glue（宏族已证，实例不可分）", name="—",
                   rule_axis="R4·宏族判据", grade="观测(族)/未知(实例)", cls="na:gdext-glue",
                   detail="全部候选名属于 gdext 宏族：%s%s"
                          % (", ".join(sorted(set(allc))[:4]), note))
        return rec

    # ---- R2b：单构建锚但另两份是歧义 —— 不给名（诚实降档）
    if len(defined) == 1:
        tag, nm = list(defined.items())[0]
        rec.update(rule="R2b", verdict="候选未收敛", name="—",
                   rule_axis="R2b·单构建锚+他构建歧义", grade="未知",
                   cls=name_class(nm),
                   detail="%s 给唯一候选 `%s`，但另有构建给出 ≥2 个候选 ⇒ 不满足 R2 的沉默条件"
                          % (tag, nm))
        return rec

    # ---- R5：判不了（分两档，缺的东西不一样）
    raw_named = {}
    for tag in ("android", "win", "win_old"):
        c = W.cand(tag, va, with_gate=False, keys=lin, fsize=fsize)
        raw_named[tag] = sorted(c)
    if any(raw_named.values()):
        rec.update(rule="R5b", verdict="判不了", name="—",
                   rule_axis="R5b·唯一具名候选被尺寸闸门拒掉", grade="未知", cls="?",
                   detail="有具名引用者但不满足 G1 尺寸比（%s）⇒ 那个名字**不是**本函数的"
                          % "; ".join("%s:%s" % (t, "/".join(v)) for t, v in raw_named.items() if v))
    else:
        rec.update(rule="R5a", verdict="判不了", name="—", rule_axis="R5a·四构建全无具名引用者",
                   grade="未知", cls="?",
                   detail="三份参照构建都 0 个具名引用者（Linux 键组 %d 个成员）⇒ 连一条可比的"
                          "源码身份都没有" % len(group))
    return rec


def r3_eliminate(W, addrs):
    """预注册 §4-R3「同键组内排除法」：键组里 n 个成员、n-1 个已被 R0/R1/R2 定名 ⇒ 剩下的
    取**同一构建候选名字全集里剩下的唯一一个**。

    成员粒度用 **FDE 函数**（不是 Ghidra 切出来的碎片），键集用 `fde_keys()`。
    档位固定 `推断`：它依赖"同一 Location 键组里的名字是**互斥且完备**的"这个假设，而这个假设
    在跨构建内联份数不同的场合**没有独立证据**（T87 §136.4.3 说的正是这件事）。
    """
    R3_HINTS.clear()
    kanchor = set()
    for a in addrs:
        kanchor |= W.keys("linux", a)
    for k in sorted(kanchor):
        grp = {W.fde_of(m)[0] for m in W.sides["linux"].key_funcs.get(k, ())
               if W.fde_of(m)}
        if len(grp) < 2:
            continue
        fs = {g: W.fde_of(g) for g in grp}
        keys = {g: fde_keys(W, g) for g in grp}
        sizes = {g: (fs[g][1] - fs[g][0]) for g in grp}
        names, cands = {}, set()
        for g in grp:
            r = adjudicate(W, g, K=keys[g], fsize=sizes[g], use_r3=False)
            if r["rule"] in ("R1", "R2") and r["name"] != "—":
                names[g] = r["name"]
            for tag in ("win", "win_old", "android"):
                cands |= set(W.cand(tag, g, keys=keys[g], fsize=sizes[g]))
        left_grp = [g for g in grp if g not in names]
        left_nm = cands - set(names.values())
        if len(left_grp) == 1 and len(left_nm) == 1:
            R3_HINTS[left_grp[0]] = (
                list(left_nm)[0],
                "键 %s 的 FDE 级键组共 %d 个成员，其中 %d 个已定名（%s）；候选名字全集 %d 个，"
                "去掉已用的只剩 `%s` ⇒ 排除法给最后一个成员 0x%x"
                % (TW.fmt_key(k), len(grp), len(names),
                   ", ".join("%s=0x%x" % (n.split("::")[-1], g) for g, n in names.items()),
                   len(cands), list(left_nm)[0], left_grp[0]))
    return R3_HINTS


# ===========================================================================
# 3. 对照（预注册 §5）
# ===========================================================================
def control_p1(W, truth, verbose=True):
    """正对照 P1：把真名藏起来，逐构建按 R1/R2 的**同一条机制**（G1+G2+G3）重算。"""
    rows = []
    for va, nm in truth.items():
        if va not in W.sides["linux"].universe:
            continue
        K = W.keys("linux", va)
        if not K:
            continue
        g = len(W.refs("linux", K))
        per = {tag: W.cand(tag, va) for tag in ("android", "win", "win_old")}
        rec = dict(va=va, truth=nm, keys=len(K), group=g, closure="{{closure}}" in nm)
        for tag in per:
            c = per[tag]
            rec[tag + "_n"] = len(c)
            rec[tag + "_hit"] = 1 if (len(c) == 1 and list(c)[0] == nm) else 0
            rec[tag + "_wrong"] = 1 if (len(c) == 1 and list(c)[0] != nm) else 0
        # Historical score includes win_old-only matches. adjudicate() enforces D1.
        defined = {t: list(per[t])[0] for t in per if len(per[t]) == 1}
        if len(defined) >= 2 and len(set(defined.values())) == 1:
            rec["rule"] = "R1"
            rec["rule_hit"] = 1 if list(defined.values())[0] == nm else 0
            rec["rule_wrong"] = 0 if rec["rule_hit"] else 1
        elif len(defined) == 1 and all(len(per[t]) == 0 for t in per if t not in defined):
            rec["rule"] = "R2"
            rec["rule_hit"] = 1 if list(defined.values())[0] == nm else 0
            rec["rule_wrong"] = 0 if rec["rule_hit"] else 1
        else:
            rec["rule"] = "silent"
            rec["rule_hit"] = 0
            rec["rule_wrong"] = 0
        rows.append(rec)
    if not rows or len(rows) != len(truth):
        raise ValueError(f"incomplete P1 comparison: {len(rows)}/{len(truth)}")
    return rows


def strat_bucket(g):
    return "1键组" if g <= 1 else ("2-3键组" if g <= 3 else ("4-7键组" if g <= 7 else "8+键组"))


def axes_table(p1):
    """正对照 P1 的分层表 → 写 fixtures/f3_unjudgeable_axes.tsv。"""
    out = []
    out.append("# f3_unjudgeable_axes.tsv —— T121 正对照 P1 的分层结果（tools/f3_unjudgeable.py axes 生成，不要手改）")
    out.append("# 人群 = fixtures/name_to_addr_v2.tsv 里 role=outer 且有 x86 地址的 %d 条**已有真名**的地址。" % len(p1))
    out.append("# 做法 = 把真名藏起来，只用**单一参照构建**按 R1/R2 同一条机制（G1 尺寸比 + G2 键集包含）重算。")
    out.append("# `hit` = 唯一候选且等于真名；`wrong` = 唯一候选但**不等于**真名（= 该轴的假阳性）；`multi` = ≥2 候选（沉默）；`none` = 0 候选（沉默）。")
    out.append("# ⚠ 这是**跨构建复现率**，不是推理链：这些真名本身有一部分就来自同一批参照构建 —— 它量的是「单构建能不能独立撑住这个名字」。")
    out.append("分组\t条数\tandroid_hit\tandroid_wrong\tandroid_silent\twin_hit\twin_wrong\twin_silent\twinold_hit\twinold_wrong\twinold_silent\tR1R2_hit\tR1R2_wrong\tR1R2_silent")
    buckets = collections.defaultdict(list)
    for r in p1:
        buckets[strat_bucket(r["group"])].append(r)
    buckets["**合计**"] = p1
    for tag in ["1键组", "2-3键组", "4-7键组", "8+键组", "**合计**"]:
        rs = buckets.get(tag) or []
        if not rs:
            continue
        row = [tag, str(len(rs))]
        for t in ("android", "win", "win_old"):
            h = sum(r[t + "_hit"] for r in rs)
            w = sum(r[t + "_wrong"] for r in rs)
            row += [str(h), str(w), str(len(rs) - h - w)]
        h = sum(r["rule_hit"] for r in rs)
        w = sum(r["rule_wrong"] for r in rs)
        row += [str(h), str(w), str(len(rs) - h - w)]
        out.append("\t".join(row))
    return out


def control_p2(W):
    """正对照 P2：R0 闸门锐度。"""
    addrs = [int(r["addr"], 16) for r in read_u37()]
    bnd = [int(a, 16) for a in read_bnd() if a.startswith("0x")]
    hit527 = sum(1 for a in bnd if a in W.fde_starts)
    miss527 = [a for a in bnd if a not in W.fde_starts]
    hit37 = sum(1 for a in addrs if a in W.fde_starts)
    miss37 = [a for a in addrs if a not in W.fde_starts]
    exempt = [a for a in miss527 if a in V2_TRUTH_HINT]
    ok = (len(bnd) == 527 and hit527 >= 520 and set(addrs) <= set(bnd)
          and miss37 == [0x4eb94b, 0x4ebb68])
    return ok, dict(n527=len(bnd), hit527=hit527, miss527=[hex(a) for a in miss527],
                    exempt=[hex(a) for a in exempt],
                    n37=len(addrs), hit37=hit37, miss37=[hex(a) for a in miss37])


def control_p3(W):
    """Keep the registered R4 count separate from 91f8794b §167's wider family count."""
    cohort = read_u37()
    r3_eliminate(W, [int(r["addr"], 16) for r in cohort])
    rows = [adjudicate(W, int(r["addr"], 16)) for r in cohort if r["na"] == "na:gdext-glue"]
    return macro_counts(rows)


def macro_counts(rows):
    family = r4 = 0
    for r in rows:
        counts = [len(c) for c in r["per"].values() if c]
        if len(counts) < 2 or not all(is_macro(n) for c in r["per"].values() for n in c):
            continue
        if r["rule"] == "R4" and sum(n >= 2 for n in counts) >= 2:
            r4 += 1
            family += 1
        elif r["rule"] == "R1" and is_macro(r["name"]):
            family += 1
    return dict(n=len(rows), r4=r4, family=family, ok=len(rows) == 19 and r4 >= 15)


def control_p4(W, truth):
    """**正对照 P4** —— 偏差 D3 的签名轴（R3x）自己的对照。

    为什么不能拿「win 侧 L 轴歧义的 truth 地址」当人群：truth 本来是按**唯一锚**建的，
    所以它们在 win 侧基本不歧义 ⇒ 那样的人群是空的（第一版就是这么写的，n=0）。
    正确的对照人群是**键组**：找一个 Linux 键组，组内**每个成员都已有真名**（= 答案已知），
    且 win 侧给这个键组的候选名 **≥2 个**（= 单靠 L 轴分不开）。在这批成员上跑 `sig_match`，
    量 `hit / wrong / silent`。这正是 `0x4eb920 / 0x4eb9d0 / 0x4ebbe0` 那种局面的**真实样本**。
    """
    lin = W.sides["linux"]
    rows = []
    for k, members in lin.key_funcs.items():
        if not k[0].startswith(TW.SRC_PREFIX):
            continue
        mem = [m for m in members if m in lin.universe]
        if len(mem) < 2 or not all(m in truth for m in mem):
            continue
        # 这一组在 win 侧的候选名（并集）必须 ≥2 个，否则 L 轴自己就够了
        u = set()
        for m in mem:
            u |= set(W.cand("win", m))
        if len(u) < 2:
            continue
        for m in mem:
            per = {t: W.cand(t, m) for t in ("android", "win", "win_old")}
            if len(per["win"]) < 2 and len(per["win_old"]) < 2:
                continue
            r = sig_match(W, m, per)
            rows.append(dict(va=m, truth=truth[m], got=(r["name"] if r else None),
                             hit=1 if (r and r["name"] == truth[m]) else 0,
                             wrong=1 if (r and r["name"] != truth[m]) else 0))
    n = len(rows)
    h = sum(r["hit"] for r in rows)
    w = sum(r["wrong"] for r in rows)
    return dict(n=n, hit=h, wrong=w, silent=n - h - w,
                rate=round(h / float(n), 4) if n else None,
                wrong_ex=[(hex(r["va"]), r["truth"], r["got"]) for r in rows if r["wrong"]][:6])


def control_n1(W):
    """负对照 N1：`purchase_pending`（147 B）必须被 G1 拒掉。"""
    res = []
    for va in (0x426430, 0x433c00):
        gated = W.cand("win", va, with_gate=True)
        raw = W.cand("win", va, with_gate=False)
        res.append(dict(addr=hex(va),
                        gated=sorted(gated), raw=sorted(raw),
                        refused=("graphwar_root_node::GraphwarRootNode::purchase_pending" in raw
                                 and "graphwar_root_node::GraphwarRootNode::purchase_pending" not in gated)))
    return all(r["refused"] for r in res), res


def control_n2(W, n=200, seed=20261129):
    """负对照 N2：随机抽 n 个**不引用任何 src Location** 的 FDE 起点，规则必须沉默（拒绝率 ≥95%）。"""
    rnd = random.Random(seed)
    pool = [va for va in sorted(W.fde_starts)
            if va in W.sides["linux"].universe and not W.keys("linux", va)]
    sample = rnd.sample(pool, min(n, len(pool)))
    spoke = []
    for va in sample:
        r = adjudicate(W, va)
        if r["rule"] in ("R1", "R2", "R3") and r["verdict"] == "定名":
            spoke.append((hex(va), r["name"]))
    rate = 1.0 - len(spoke) / float(len(sample)) if sample else 0.0
    return len(sample) == n and rate >= 0.95, dict(n=len(sample), spoke=spoke[:10], n_spoke=len(spoke), rate=round(rate, 4))


def control_n3(W):
    """负对照 N3：把目标的键集人为换成别的真实键，答案必须改变/沉默。"""
    va = 0x4ebbe0
    base = adjudicate(W, va)["name"]
    alt = None
    # 借一个别的函数族的键：graphwar_logger.rs:12:37（0x3b6c70 的键）
    s = W.sides["linux"]
    k = [x for x in s.key_funcs if TW.fmt_key(x) == "src/graphwar_logger.rs:12:37"]
    ho = W.sides["linux"].func_locs
    orig = ho[va]
    ho[va] = set(k)
    alt = adjudicate(W, va)["name"]
    ho[va] = orig
    return base != alt, dict(base=base, alt=alt)


# ===========================================================================
# 4. 子命令
# ===========================================================================
def cmd_control(a):
    W = World(verbose=a.verbose)
    truth = read_v2_truth()
    p1 = control_p1(W, truth)
    okp2, dp2 = control_p2(W)
    okn1, dn1 = control_n1(W)
    okn2, dn2 = control_n2(W)
    okn3, dn3 = control_n3(W)
    dp3 = control_p3(W)
    dp4 = control_p4(W, truth)
    W_ = sys.stdout.write
    W_("=" * 90 + "\n")
    W_("[P1] 正对照 · 逐构建跨构建复现率（人群 = v2 role=outer 有地址 %d 条）\n" % len(p1))
    for t in ("android", "win", "win_old"):
        h = sum(r[t + "_hit"] for r in p1)
        w = sum(r[t + "_wrong"] for r in p1)
        W_("     %-8s unique&hit=%3d  unique&WRONG=%2d  silent=%3d   复现率=%.3f\n"
           % (t, h, w, len(p1) - h - w, h / float(len(p1))))
    h = sum(r["rule_hit"] for r in p1)
    w = sum(r["rule_wrong"] for r in p1)
    W_("     R1/R2 合并 unique&hit=%3d unique&WRONG=%2d silent=%3d  复现率=%.3f\n"
       % (h, w, len(p1) - h - w, h / float(len(p1))))
    W_("     R1=%d  R2=%d  silent=%d\n" % (sum(1 for r in p1 if r["rule"] == "R1"),
                                           sum(1 for r in p1 if r["rule"] == "R2"),
                                           sum(1 for r in p1 if r["rule"] == "silent")))
    W_("=" * 90 + "\n")
    W_("[P2] 正对照 · R0（FDE 边界）射程：527 里 %d/%d 命中 FDE 起点，射程外 %s %s\n"
       % (dp2["hit527"], dp2["n527"], dp2["miss527"], "OK" if okp2 else "✗ 判据作废"))
    W_("     射程外 4 条里有 %s 已被『独立符号表名字锚』豁免（R0 只判无名锚的）\n"
       % dp2.get("exempt"))
    W_("     37 里 %d/%d 命中；射程外（= R0 命中目标）%s\n"
       % (dp2["hit37"], dp2["n37"], dp2["miss37"]))
    W_("[P3] 宏族 %d 条，预注册 R4 单独 %d（≥15）%s；历史合计 R4 + R1 宏 %d\n"
       % (dp3["n"], dp3["r4"], "OK" if dp3["ok"] else "FAIL", dp3["family"]))
    W_("[P4] 正对照 · R3x 签名轴（偏差 D3）：人群 = 「键组内成员全有真名 且 win 侧候选≥2」的 %d 条\n"
       % dp4["n"])
    W_("     hit=%d  WRONG=%d  silent=%d   命中率=%s\n"
       % (dp4["hit"], dp4["wrong"], dp4["silent"], dp4["rate"]))
    if dp4["wrong_ex"]:
        W_("     假阳性样本：%s\n" % dp4["wrong_ex"])
    W_("     ⚠ 这条轴**只覆盖 x86-64**（android 是 arm64，x86 反汇编器对它为空）—— 不是沉默，是不适用\n")
    W_("     ⇒ **人群为空 ⇒ 拿不到正对照 ⇒ 签名轴不得用于定名，只能当旁证**（91f8794b:docs/06-verification.md §167 D3/D5）\n")
    W_("[N1] 负对照 · 尺寸闸门：%s\n" % ("OK（%s 的 purchase_pending 147B 被 G1 拒掉）"
                                     % ", ".join(r["addr"] for r in dn1) if okn1 else "✗ 失败 %s" % dn1))
    W_("[N2] 负对照 · 随机无 Location 函数：n=%d 拒绝率=%.4f %s（吐名字 %d 条）\n"
       % (dn2["n"], dn2["rate"], "OK" if okn2 else "✗ 失败", dn2["n_spoke"]))
    W_("[N3] 负对照 · 换键集：base=%r alt=%r %s\n"
       % (dn3["base"], dn3["alt"], "OK" if okn3 else "✗ 判据空转"))
    # P4 的结论是「**这个人群在真值集里不存在**」（n=0）⇒ 签名轴**拿不到正对照**，
    # 于是它在 §4 里只能留在「旁证」位置、不得定名（这不等于失败，是**射程为 0**）。
    allok = (h / float(len(p1)) >= 0.60) and okp2 and dp3["ok"] and okn1 and okn2 and okn3
    W_("=" * 90 + "\n结论：对照 %s\n" % ("全部通过（rc=0）" if allok else "**未通过（rc=1），判据要改**"))
    return 0 if allok else 1


def _fmt_cands(c):
    if not c:
        return "—"
    return "; ".join("%s×%d(%s)" % (n, len(v), ",".join("%.2f" % x[2] for x in v)) for n, v in
                     sorted(c.items(), key=lambda kv: -len(kv[1]))[:3])


def t121_report(W):
    cohort = read_u37()
    addrs = [int(r["addr"], 16) for r in cohort]
    r3_eliminate(W, addrs)
    bnd = read_bnd()
    rows = []
    cnt = collections.Counter()
    for r in cohort:
        va = int(r["addr"], 16)
        ad = adjudicate(W, va)
        cnt[ad["rule"]] += 1
        lines = []
        for tag in ("android", "win", "win_old"):
            lines.append(_fmt_cands(ad["per"][tag]))
        rows.append(dict(
            addr=r["addr"], subclass=r["subclass"], pred=r["pred_name"],
            loc="%s:%s" % (bnd[r["addr"]]["loc_file"], bnd[r["addr"]]["loc_lines"]),
            nkeys=ad["keys"], group=ad["group"],
            per_android=lines[0], per_win=lines[1], per_winold=lines[2],
            rule=ad["rule"], verdict=ad["verdict"], name=ad["name"],
            axis=ad["rule_axis"], grade=ad["grade"], cls=ad["cls"] or "?",
            na_old=r["na"], detail=ad["detail"]))
    hdr = [
        "# f3_unjudgeable.tsv —— T121 F3「判不了」37 条的逐条判决（tools/f3_unjudgeable.py run 生成，不要手改）",
        "# 判据 = **预注册** fixtures/f3_unjudgeable_plan.txt（先提交）。地址 = ELF vaddr（Ghidra/REA = +0x100000）。",
        "# 人群 = fixtures/function_coverage.tsv 里 判档=F3 且 子类∈{hyb-miss,noname} 的 37 行（527 分母里唯一还挂“未知”的那批）。",
        "# 键 = panic::Location 三元组 (file,line,col)；`nkeys` = 目标引用的 src 键数；`group` = Linux 侧同键组里的函数数。",
        "# 逐构建候选列 = 「具名 + G2 键集包含 + G1 尺寸比∈[0.5,2.0]」的名字 ×引用者数(尺寸比)；`—` = 0 候选。",
        "# 判定：R0 非独立函数边界 / R1 三构建共识 / R2 单构建锚 / R4 宏族 / R5 判不了。档位只用四档词汇。",
        "# ⚠ `hyb:*` 预测名**不是证据**，本表 `pred` 列只为对照，不进任何判据。",
        "addr\tsubclass\tpred_name\tlocation\tnkeys\tgroup\tcand_android\tcand_win\tcand_winold\trule\tverdict\tname\taxis\tgrade\tname_class\tna_old\tdetail",
    ]
    fields = ("addr", "subclass", "pred", "loc", "nkeys", "group",
              "per_android", "per_win", "per_winold", "rule", "verdict", "name",
              "axis", "grade", "cls", "na_old", "detail")
    lines = hdr + ["\t".join(str(r[k]) for k in fields) for r in rows]
    return lines, rows, cnt


def check_report(path, lines, out=None, *, prefix=False):
    """Verify archived text. Optional exports must never overwrite an existing file."""
    with open(path, encoding="utf-8") as f:
        archived = f.read().splitlines()
    if out is not None:
        with open(out, "x", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
    if prefix:
        # T123 appended six fields. T121 can only reproduce the original seventeen.
        cells = [line.split("\t") for line in archived if not line.startswith("#")]
        if len(cells) != 38 or any(len(row) != 23 for row in cells):
            raise ValueError("expected a header and 37 rows with all 23 columns")
        archived = ["\t".join(row[:17]) for row in cells]
        lines = [line for line in lines if not line.startswith("#")]
    if lines != archived:
        raise ValueError(f"report differs from {path}")
    print(f"OK {os.path.basename(path)}" + (" (T121: 17 columns)" if prefix else ""))


def cmd_run(a):
    lines, rows, cnt = t121_report(World(verbose=a.verbose))
    check_report(OUT_TSV, lines, a.out, prefix=True)
    for k in sorted(cnt):
        print("   %-4s %d" % (k, cnt[k]))
    named = [r for r in rows if r["verdict"] == "定名"]
    print("\n定名 %d 条：" % len(named))
    for r in named:
        print("   %s  %-70s  [%s / %s]" % (r["addr"], r["name"], r["axis"], r["grade"]))
    nf = [r for r in rows if r["rule"] == "R0"]
    if nf:
        print("\nR0 非独立函数边界 %d 条：%s" % (len(nf), ", ".join(r["addr"] for r in nf)))
    r4 = [r for r in rows if r["rule"] == "R4"]
    print("R4 宏族（给了族、实例不可分）%d 条" % len(r4))
    r2b = [r for r in rows if r["rule"] == "R2b"]
    if r2b:
        print("R2b 候选未收敛 %d 条：%s" % (len(r2b), ", ".join(r["addr"] for r in r2b)))
    return 0


def cmd_axes(a):
    W = World(verbose=a.verbose)
    p1 = control_p1(W, read_v2_truth())
    lines = axes_table(p1)
    check_report(AXES_TSV, lines, a.out)
    for line in lines:
        if not line.startswith("#"):
            print(line)
    return 0


def cmd_explain(a):
    W = World(verbose=a.verbose)
    r3_eliminate(W, [int(x, 16) for x in a.addr])
    for s in a.addr:
        va = int(s, 16)
        print("=" * 90)
        print("addr %s  FDE=%s  is_fde_start=%s" % (s, W.fde_of(va), va in W.fde_starts))
        K = W.keys("linux", va)
        print("  Linux 键集(%d): %s" % (len(K), ", ".join(TW.fmt_key(k) for k in sorted(K)) or "—"))
        group = W.refs("linux", K) if K else set()
        print("  Linux 同键组(%d): %s" % (len(group), ", ".join("0x%x" % g for g in sorted(group))))
        for tag in ("android", "win", "win_old"):
            c = W.cand(tag, va)
            print("  %-8s 候选(%d): %s" % (tag, len(c),
                                           "; ".join("%s %s" % (n, [round(x[2], 2) for x in v])
                                                     for n, v in list(c.items())[:4]) or "—"))
        ad = adjudicate(W, va)
        print("  → %s / %s / name=%s / %s / %s" % (ad["rule"], ad["verdict"], ad["name"],
                                                   ad["rule_axis"], ad["grade"]))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("-q", "--quiet", action="store_true", help="不打印加载过程")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("control")
    for name in ("run", "axes"):
        sub.add_parser(name).add_argument("--out", help="also export to a new file")
    p = sub.add_parser("explain")
    p.add_argument("addr", nargs="+")
    a = ap.parse_args(argv)
    a.verbose = not a.quiet
    if a.cmd == "control":
        return cmd_control(a)
    if a.cmd == "run":
        return cmd_run(a)
    if a.cmd == "axes":
        return cmd_axes(a)
    if a.cmd == "explain":
        return cmd_explain(a)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
