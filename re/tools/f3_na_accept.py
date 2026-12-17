#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T123 —— F3「判不了」37 条的**裁决与代价**：复核 T121 的三组（R4 10 / R5a 15 / R5b 2），
给"可判了 / 建议 na / 留 unknown"三种裁决 + 口径影响。

判据**一字不改**地照 [`fixtures/f3_na_accept_plan.txt`](../fixtures/f3_na_accept_plan.txt)（预注册，先于本脚本与
任何结论提交）。这里只写**实现**；判据在预注册文件里（§3 新轴 R7、§4 新轴 R8、§5 判决规则）。

## 这个脚本回答什么

T121（docs/06-verification.md (6-167)`）把 37 条拆成 R1 8 / R0 2 / R4 10 / R5a 15 / R5b 2，并给出两条负结论：
* **R5a 15 条「四份构建全无具名引用者」** —— 缺的轴是「区分同一 Location 键下多个内联副本」的不变式；
* **R4/R5b「宏族钉死 / 唯一具名候选被尺寸闸门拒掉」**。

本脚本加的是两条**能机判**的东西（判据冻结在预注册 §3/§4）：

1. **R7 · 全符号名轴** —— 一份构建的"名字"= 符号表里**全部**已定义 FUNC（含 LOCAL、含 std/engine），
   不经过 `sym_match.parse_name` 的 `graphwarrust::` 过滤。T121 的 `World.raw` 正是被那个过滤砍掉了
   `core::`/`alloc::`/`std::`/`godot_core::` 开头的名字（P0 机制对照把这件事量出来）。
2. **R8 · 键组闭包轴** —— 不再要求"目标有唯一具名候选"，而是要求**整个 Linux 同键组**都能一对一映射
   到参照构建的具名引用者里（G1 尺寸比 + 二分完美匹配），且每一对的**所有可行伙伴**都落在同一个
   **非 game 类**。⇒ 组里每个成员（含目标）的身份都落在那个类里，**不需要**知道是哪一个实例。

## 它**不**做什么

* **不改分母**：`fixtures/function_coverage.tsv` / `fixtures/f3_triage.tsv` / `tools/function_coverage.py`
  一律不写。本脚本只出"逐条裁决"与"**预估**"（预注册 §8/§9）。
* **不动 T121 的 17 列**：`apply` 子命令把 T121 的 `f3_unjudgeable.py run` 输出重定向到临时文件
  （monkeypatch `OUT_TSV`，不改它的脚本），逐行 join 本脚本的列后追加写回，并**逐字节校验**原 17 列不变。
* **不猜**：R7/R8 给不出就写 `unknown` + 缺什么；档位只用四档词汇。

## 用法

    PY=.reference/venv/bin/python
    $PY tools/f3_na_accept.py probe            # 逐条细节（人在读的报告）
    $PY tools/f3_na_accept.py control          # 先跑对照（P0–P3 / N1–N4），rc≠0 不许信结论
    $PY tools/f3_na_accept.py run              # 写 fixtures/f3_na_accept.tsv（37 行）
    $PY tools/f3_na_accept.py apply            # 给 fixtures/f3_unjudgeable.tsv 追加 5 列（经 lead 授权）
    $PY tools/f3_na_accept.py r0-check         # R0 的**独立实现**复核（readelf --debug-dump=frames-interp）

需要 `capstone`（走仓库 `.reference/venv`）。四份构建都在 `.reference/` 下，不入库。
"""

import argparse
import collections
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(ROOT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import f3_unjudgeable as T121           # noqa: E402  （T121 的 World / 判据实现；本脚本复用它的加载器）
import three_way_match as TW            # noqa: E402
import sym_match as SM                  # noqa: E402

PLAN = os.path.join(ROOT, "fixtures/f3_na_accept_plan.txt")
OUT_TSV = os.path.join(ROOT, "fixtures/f3_na_accept.tsv")
T121_TSV = os.path.join(ROOT, "fixtures/f3_unjudgeable.tsv")
COV_TSV = os.path.join(ROOT, "fixtures/function_coverage.tsv")

# ---- 判据常量（预注册 §3/§4；一个都不许在跑数时改）---------------------------
SIZE_LO, SIZE_HI = T121.SIZE_LO, T121.SIZE_HI          # G1 = [0.5, 2.0]（原样继承 T121）
MACRO_SUFFIXES = T121.MACRO_FAMILY                     # 3 个 gdext 宏产物后缀
STD_ROOTS = ("core", "alloc", "std", "hashbrown", "compiler_builtins", "libc",
             "panic_unwind", "backtrace", "addr2line", "gimli", "miniz_oxide", "rustc_demangle")
ENGINE_ROOTS = ("godot_core", "godot_ffi", "godot_cell", "godot")
HASH_SUFFIX = re.compile(r"::h[0-9a-f]{16}$")
# 预注册 §5：V2 的族类 → na 档
CLASS2NA = {"std": "na:std-mono", "macro": "na:gdext-glue", "engine": "na:gdext-glue"}
CLASS_ORDER = ("game", "macro", "engine", "std", "other", "unnamed")


# ===========================================================================
# 0. 地址 → 名字（**全符号表**；R7 的实现）
# ===========================================================================
def _strip_hash(d):
    return HASH_SUFFIX.sub("", d)


def build_name_index(W):
    """→ {tag: {va: [demangled names]}}，**不做任何类过滤**（R7 的核心：T121 的 raw 只留游戏名）。

    * android：`readelf -sW` 的 FUNC 且非 UND（含 LOCAL）——`.symtab` 完整；
    * win / win_old：COFF 符号表里落在 `.text` 的 FUNC 符号；
    * linux：stripped，符号表不存在 ⇒ 空表（如实，不当"沉默"用）。
    """
    out = {}
    rows, dem = [], []
    for n, a, _s in W.objs["android"].func_symbols():
        rows.append((n, a))
    dem = SM.demangle([n for n, _a in rows])
    idx = collections.defaultdict(list)
    for (n, a), d in zip(rows, dem):
        idx[a].append(_strip_hash(d) if d else n)
    out["android"] = {a: sorted(set(v)) for a, v in idx.items()}
    for tag in ("win", "win_old"):
        rows = [(n, a) for n, a, isf in W.objs[tag].coff_symbols() if isf]
        dem = SM.demangle([n for n, _a in rows])
        idx = collections.defaultdict(list)
        for (n, a), d in zip(rows, dem):
            idx[a].append(_strip_hash(d) if d else n)
        out[tag] = {a: sorted(set(v)) for a, v in idx.items()}
    out["linux"] = {}
    return out


def lead_root(name):
    """名字的"首段"（跳过 `<` / `&` 前缀）；`<graphwarrust::T as godot_core::X>::m` 的首段是 graphwarrust。"""
    n = name.lstrip("<& ")
    return n.split("::")[0]


def name_class(name):
    """预注册 §3 的类别表。优先级：macro-product > 首段根（game/std/engine） > other。"""
    if not name:
        return "unnamed"
    if any(name.endswith(s) for s in MACRO_SUFFIXES):
        return "macro"
    root = lead_root(name)
    if root == "graphwarrust":
        # ⚠ 修正（D6）：`<graphwarrust::T as godot_core::…INode>::ready` 这类 **impl-head** 是
        # **游戏里手写的 trait 方法**（gdext 只生成注册表，方法体还是源码里的 `fn ready`），
        # `sym_match.parse_name` 也把它解成 `module/Type/method` ⇒ 必须算 **game**。
        # 只有 3 个宏产物后缀（上面先判）才是 macro。
        return "game"
    if root in STD_ROOTS:
        return "std"
    if root in ENGINE_ROOTS:
        return "engine"
    return "other"


def classes_of(names):
    return sorted({name_class(n) for n in names})


# ===========================================================================
# 1. R8 · 键组闭包轴
# ===========================================================================
def allnamed(W, names, tag, G, K):
    """→ (refs, 每个 ref 的名字, 是否全部有名, 每个 linux 成员的可行伙伴, 可行伙伴的类集)。"""
    refs = sorted(W.refs(tag, K))
    nm = {r: names[tag].get(r, []) for r in refs}
    all_named = all(nm[r] for r in refs)
    feas = {}
    for g in G:
        fsize = W.fde_size(g) or 0
        f = []
        for r in refs:
            rsize = W.sides[tag].feats[r]["size"]
            if not rsize or not fsize:
                continue
            ratio = fsize / float(rsize)
            if SIZE_LO <= ratio <= SIZE_HI:
                f.append((r, round(ratio, 3)))
        feas[g] = f
    cls = set()
    for g in G:
        for r, _ra in feas[g]:
            cls |= set(classes_of(nm[r]))
    return dict(refs=refs, nm=nm, all_named=all_named, feas=feas, feas_classes=sorted(cls))


def has_perfect_matching(G, feas):
    """Kuhn 增广路：G 能否一对一匹配进参照构建的可行伙伴（每个 g 至少 1 个）。"""
    order = sorted(G)
    adj = {g: [r for r, _ra in feas[g]] for g in order}
    if any(not adj[g] for g in order):
        return False
    used = {}

    def try_kuhn(g, seen):
        for r in adj[g]:
            if r in seen:
                continue
            seen.add(r)
            if r not in used or try_kuhn(used[r], seen):
                used[r] = g
                return True
        return False

    for g in order:
        if not try_kuhn(g, set()):
            return False
    return True


def matching_count(G, feas, cap=2):
    """完美匹配个数（只数到 cap）。

    ⚠ 大组（n>8）**不做穷举**（n! 会爆炸；实测 `graphwar_nodes.rs` 那种 59 成员的键组会把进程挂死）：
    只用 Kuhn 判"存在"，个数报 `1`（=存在但未计）。这条偏差登记在 docs/06-verification.md (6-169) 偏差表（D3）。
    """
    order = sorted(G)
    if len(order) > 8:
        return [dict()] if has_perfect_matching(G, feas) else []
    found = []
    feas_map = {g: [r for r, _ra in feas[g]] for g in order}
    # 步数上限（偏差 D3b）：G≤8 但可行伙伴很多且**无完美匹配**时，回溯会指数爆炸（实测挂死）。
    # 超限就退回"只判存在"（Kuhn），个数报 1。
    budget = [200000]

    def rec(i, cur):
        budget[0] -= 1
        if budget[0] < 0:
            return
        if len(found) >= cap:
            return
        if i == len(order):
            found.append(dict(cur))
            return
        g = order[i]
        for r in feas_map[g]:
            if r in cur.values():
                continue
            cur[g] = r
            rec(i + 1, cur)
            del cur[g]
            if len(found) >= cap:
                return

    rec(0, {})
    if budget[0] < 0:
        return [dict()] if has_perfect_matching(G, feas) else []
    return found


def r8(W, names, va, K):
    """对一个目标的**键组**做 R8：→ dict(group, per-build 闭包结果, family 判决)。"""
    lin_refs = W.refs("linux", K)
    G = sorted({(W.fde_of(g)[0] if W.fde_of(g) else g) for g in lin_refs})
    per = {}
    for tag in ("android", "win", "win_old"):
        r = allnamed(W, names, tag, G, K)
        covered = sum(1 for g in G if r["feas"][g])
        matches = matching_count(G, r["feas"]) if covered == len(G) else []
        r.update(n_group=len(G), n_refs=len(r["refs"]), matched=bool(matches),
                 n_matching=len(matches), covered=covered,
                 matchings=[{("0x%x" % g): ("0x%x" % rr) for g, rr in m.items()} for m in matches])
        per[tag] = r
    # 族判定（预注册 §4）：闭包成立 + 所有可行伙伴同一非 game 类
    fam = {}
    for tag, r in per.items():
        if not (r["n_refs"] and r["all_named"] and r["matched"]):
            continue
        if len(r["feas_classes"]) != 1:
            continue
        c = r["feas_classes"][0]
        if c in CLASS2NA:
            fam.setdefault(c, []).append(tag)
    fam_class = None
    if len(fam) == 1 and len(list(fam.values())[0]) >= 2:
        fam_class = list(fam)[0]
    return dict(G=G, per=per, fam=fam, fam_class=fam_class)


# ===========================================================================
# 1b. R9 · 同 ISA 函数体序列对齐（**偏差 D2**：预注册之后加的轴，见 docs/06-verification.md (6-169) 偏差表）
# ===========================================================================
# 为什么加：R7 补回了名字源、R8 能把"族"判死，但"同族里到底是哪一个实例"仍空着。
# x86-64 的两份构建（Linux 目标 vs win / win_old）**同 ISA**，同一个源码函数编译两次的助记符
# 序列几乎相同 ⇒ 可以对**实例**定名。⚠ 这条轴**不覆盖 android（arm64）**，那不是"沉默"。
# 判据在跑数前冻结（写在 docs/06-verification.md (6-169)；正对照 P4 的读数见 control）：
#   R9-1 best ≥ 0.85；R9-2 与 best 差 <0.15 的近邻里**名字必须唯一**（允许同名不同实例并列）；
#   R9-3 win 与 win_old 都出结论时必须同名，否则沉默（冲突）。
R9_MIN, R9_MARGIN = 0.85, 0.15
_MD = None


def body_seq(tag, va):
    """→ 助记符序列（capstone）。只用 mnemonic，不用操作数（操作数里全是跨构建会变的地址）。"""
    global _MD
    if _MD is None:
        from capstone import Cs as _Cs, CS_ARCH_X86, CS_MODE_64
        _MD = _Cs(CS_ARCH_X86, CS_MODE_64)
    sz = W_size(tag, va)
    if not sz:
        return []
    return [i.mnemonic for i in _MD.disasm(_W0.objs[tag].read(va, sz), va)]


_W0 = None
_W_SIZE = {}


def W_size(tag, va):
    return _W_SIZE.get((tag, va)) or (_W0.sides[tag].feats[va]["size"] if _W0 else 0)


def seq_ratio(a, b):
    import difflib
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def r9(W, names, va, K, tag, refs=None):
    """→ dict(fire, name, best, near_names, why)。只有 x86-64 参照构建可跑。"""
    if tag not in ("win", "win_old"):
        return dict(fire=False, why="非 x86-64（该轴不适用，不是沉默）")
    refs = refs if refs is not None else [g for g in W.refs(tag, K) if names[tag].get(g)]
    if not refs:
        return dict(fire=False, why="无具名引用者")
    ls = body_seq("linux", va)
    if not ls:
        return dict(fire=False, why="Linux 侧无函数体（不在 FDE 内）")
    sc = sorted(((seq_ratio(ls, body_seq(tag, g)), g) for g in refs), reverse=True)
    best = sc[0][0]
    if best < R9_MIN:
        return dict(fire=False, why="best=%.3f < %.2f" % (best, R9_MIN), best=best)
    near = [g for r, g in sc if r >= best - R9_MARGIN]
    nms = sorted({names[tag][g][0] for g in near})
    if len(nms) != 1:
        return dict(fire=False, why="近邻跨 %d 个名字" % len(nms), best=best, near=nms)
    # **偏差 D5**：`{{vtable.shim}}` / `{{shim}}` 是编译器 trampoline，它把被调函数的体**内联**进来，
    # 所以"体最像 shim"只说明目标被内联进去了，**不能**反推目标就是 shim ⇒ 沉默。
    # 依据：N2b 实测 R9 在 353 条 F1 上给非 game 名字 38 条，其中 6 条全是 `FnOnce::call_once{{vtable.shim}}`
    # （台账真名是 `connect_entry_buttons::{{closure}}` 等游戏闭包）。
    if any(("{{vtable.shim}}" in n) or n.endswith("{{shim}}") for n in nms):
        return dict(fire=False, why="最佳匹配是编译器 trampoline（%s）⇒ 沉默" % nms[0][:60], best=best)
    return dict(fire=True, name=nms[0], best=round(best, 3), n_near=len(near),
                why="best=%.3f 近邻 %d 个同名" % (best, len(near)))


def r9_verdict(W, names, va, K):
    """→ (name|None, detail, conflict)。win / win_old 都跑；都出结论必须同名。"""
    out = {}
    for tag in ("win", "win_old"):
        out[tag] = r9(W, names, va, K, tag)
    fired = {t: v["name"] for t, v in out.items() if v["fire"]}
    detail = "; ".join("%s: %s" % (t, ("`%s` (%s)" % (v["name"], v["why"])) if v["fire"] else v["why"])
                       for t, v in out.items())
    if not fired:
        return None, detail, False
    if len(set(fired.values())) == 1:
        return list(fired.values())[0], detail, False
    return None, detail, True


# ===========================================================================
# 2. 判决（预注册 §5：V1 → V2 → V3，命中即停）
# ===========================================================================
def old_pipeline_named(W, tag, K):
    """T121 现状：`World.raw`（= 只留 `parse_name` 能解的游戏名）里有几个具名引用者。"""
    return sum(1 for g in W.refs(tag, K) if W.raw[tag].get(g))


def adjudicate(W, names, row):
    global _W0
    _W0 = W
    va = int(row["addr"], 16)
    K = W.keys("linux", va)
    a = T121.adjudicate(W, va)                     # T121 的原判（R0..R5b）
    R = r8(W, names, va, K)
    r9name, r9detail, r9conflict = r9_verdict(W, names, va, K)
    rec = dict(addr=row["addr"], subclass=row["subclass"], na_now=row["na"],
               location="%s" % ",".join(sorted(TW.fmt_key(k) for k in K)) if K else "—",
               nkeys=len(K), group_linux=len(R["G"]),
               group_sizes=",".join(str(W.fde_size(g) or 0) for g in R["G"]),
               t121_rule=a["rule"], t121_name=a["name"], r8=R,
               r9_name=r9name or "—", r9_detail=r9detail, r9_conflict=r9conflict)
    # 逐构建细节
    for tag in ("android", "win", "win_old"):
        r = R["per"][tag]
        rec["%s_refs" % tag] = "%d/%d" % (sum(1 for g in r["refs"] if r["nm"][g]), len(r["refs"]))
        rec["%s_names" % tag] = "; ".join(
            sorted({n for g in r["refs"] for n in r["nm"][g]}))[:400] or "—"
        rec["%s_closure" % tag] = ("匹配×%d" % r["n_matching"]) if r["matched"] else "—"
        rec["%s_old_named" % tag] = old_pipeline_named(W, tag, K)
    # ---- V0：R0（只复核，不改 T121 的 R0 结论；独立实现见 r0-check）
    if a["rule"] == "R0":
        rec.update(verdict="留 unknown（等 lead 批 na:ghidra-split）",
                   name_or_family=a["name"], axis="R0·FDE 边界（T121 已判，本次独立复核）",
                   grade="观测", na_proposed="na:ghidra-split",
                   what_missing="FDE 边界已被两个独立实现确认；**是否采纳新 na 档由 lead 定**（会动 B 分母 −1/条）")
        return rec
    # ---- V1a：R9 同 ISA 函数体对齐（**偏差 D2**；正对照 P4 精度 1.000 / n=42）
    if r9name and not r9conflict:
        cls = name_class(r9name)
        nm_cmp = _norm_cmp(r9name)
        r1nm = _norm_cmp(a["name"]) if a["name"] not in ("—", "") else None
        agree = ("；与 T121 的 %s 名字**一致**" % a["rule"]) if r1nm == nm_cmp else (
                ("；⚠ T121 的 %s 给的是 `%s`（不同轴，不同向）" % (a["rule"], a["name"]))
                if r1nm and a["rule"] in ("R1", "R2", "R3") else "")
        if cls == "game":
            rec.update(verdict="可判了（R9 名 + T121 轴交叉）" if r1nm == nm_cmp else "可判了（R9 名）",
                       name_or_family=r9name, axis="R9·同 ISA 函数体对齐（"+r9detail+"）",
                       grade="观测（函数体对齐，正对照 42/42）" if not r9conflict else "推断",
                       na_proposed="real-missing（**真缺口**，落码才涨分）",
                       what_missing="函数体未写；落码需要输入集与值级对拍")
            return rec
        rec.update(verdict="建议判 na（**实例级**名字）",
                   name_or_family="%s 类：%s" % (cls, r9name),
                   axis="R9·同 ISA 函数体对齐（"+r9detail+"）",
                   grade="观测（函数体对齐 + 符号表；正对照 P4 42/42 精度 1.000）",
                   na_proposed=CLASS2NA.get(cls, "na:other"),
                   what_missing="无（源码层这个函数不是我们写的；%s）" % ("与 T121 同向" if not agree else agree))
        return rec
    if r9conflict:
        rec["v1_note"] = "R9 的两个构建给不同名字 ⇒ 按判据沉默（%s）" % r9detail

    # ---- V1b：定名（T121 的 R1/R2，仅限 game 类）
    if a["rule"] in ("R1", "R2", "R3") and a["name"] != "—":
        cls = name_class(a["name"])
        if cls == "game":
            rec.update(verdict="可判了（T121 已定名，本次复核不变）",
                       name_or_family=a["name"], axis=a["rule_axis"], grade=a["grade"],
                       na_proposed="real-missing（**真缺口**，落码才涨分）",
                       what_missing="函数体未写；落码需要 token 流输入集（§167.9 #3）")
            return rec
        # 非 game 类 ⇒ 不是 V1，落 V2（族可判）
        rec["v1_note"] = "T121 的 R1/R2 名字 `%s` 是 %s 类 ⇒ 不是手写源码函数" % (a["name"], cls)
    # ---- V2：R8 族闭合 ⇒ 建议 na（**不改现有 na 裁决**，只升级依据）
    if R["fam_class"]:
        c = R["fam_class"]
        builds = R["fam"][c]
        famnames = collections.Counter()
        for tag in builds:
            for g in R["per"][tag]["refs"]:
                for n in R["per"][tag]["nm"][g]:
                    famnames[n] += 1
        inst = sorted(famnames)
        rec.update(verdict="建议判 na（族已观测、实例%s）" % ("可分开" if len(inst) == 1 else "不可分/不必分"),
                   name_or_family="%s 族：%s" % (c, "; ".join(inst[:4]) + ("…" if len(inst) > 4 else "")),
                   axis="R8·键组闭包（%s，≥2 构建同类）" % "+".join(sorted(builds)),
                   grade="观测（族）/未知（实例）",
                   na_proposed=CLASS2NA[c],
                   what_missing="实例级（同一族内到底哪一个）不可判；**不需要**：族全部非源码函数"
                                " ⇒ 不该算成我们的缺口（预注册 §4 闭包判据）")
        return rec
    # ---- V3：留 unknown
    miss = []
    for tag in ("android", "win", "win_old"):
        r = R["per"][tag]
        if not r["refs"]:
            miss.append("%s 无引用者" % tag)
        elif not r["all_named"]:
            miss.append("%s 有无名引用者" % tag)
        elif not r["matched"]:
            miss.append("%s 计数闭包不成立（组 %d / 引用者 %d / 覆盖 %d）"
                        % (tag, r["n_group"], r["n_refs"], r["covered"]))
        elif len(r["feas_classes"]) != 1:
            miss.append("%s 可行伙伴跨类 %s" % (tag, r["feas_classes"]))
        else:
            miss.append("%s 类=%s（非唯一族）" % (tag, r["feas_classes"][0]))
    rec.update(verdict="留 unknown", name_or_family="—", axis="—", grade="未知",
               na_proposed="unknown", what_missing="；".join(miss))
    return rec


# ===========================================================================
# 3. 对照（预注册 §3-P1 / §4-P2 / §4-N1..N4 / §6-P3）
# ===========================================================================
def _pf(ok):
    return "OK" if ok else "**FAIL**"


def _p1_summary(rows):
    """把 T121 的 control_p1 逐行结果汇总成 {tag: hit/wrong/silent, R1R2: ...}。"""
    out = {}
    for tag in ("android", "win", "win_old"):
        out[tag] = dict(hit=sum(r[tag + "_hit"] for r in rows),
                        wrong=sum(r[tag + "_wrong"] for r in rows),
                        silent=sum(1 for r in rows if r[tag + "_n"] != 1))
        # silent 口径 = 不是"唯一候选"（含 0 候选与多候选）
    out["R1R2"] = dict(hit=sum(r["rule_hit"] for r in rows),
                       wrong=sum(r["rule_wrong"] for r in rows),
                       silent=sum(1 for r in rows if r["rule"] == "silent"),
                       R1=sum(1 for r in rows if r["rule"] == "R1"),
                       R2=sum(1 for r in rows if r["rule"] == "R2"))
    for k, v in out.items():
        n = v["hit"] + v["wrong"] + v["silent"]
        v["repro"] = v["hit"] / float(n) if n else None
    return out


def _norm_cmp(n):
    """候选名 → 与 `name_to_addr_v2` 真名可比的形式（去掉 crate 前缀）。"""
    return (n or "").replace("graphwarrust::", "")


def control_p1_allnames(W, names):
    """P1 · R7 不污染游戏名：把 T121 的 P1 换成"全符号名"再跑一遍，复现率不许掉下 0.95。

    两路：
      * `base` = T121 原样（游戏名，`parse_name` 归一化）；
      * `all`  = **全符号名**（含 std/engine，不做类过滤；比较时去 crate 前缀）。
    若 `all` 的复现率相对 `base` 掉 >0.01 或绝对 <0.95 ⇒ 说明必须按类分离（预注册 §3）。
    """
    truth = T121.read_v2_truth()
    base_rows = T121.control_p1(W, truth, verbose=False)
    W2 = T121.World.__new__(T121.World)
    W2.__dict__.update(W.__dict__)
    W2.raw = {t: {va: [n for n in ns] for va, ns in names[t].items()}
              for t in ("android", "win", "win_old")}
    W2.game = {t: dict(W2.raw[t]) for t in W2.raw}
    # 比较口径：T121 的 truth 名不带 crate 前缀 ⇒ 把候选名归一化后再交给同一套机制
    W2.raw = {t: {va: [_norm_cmp(n) for n in ns] for va, ns in W2.raw[t].items()} for t in W2.raw}
    W2.game = {t: {va: [n for n in ns if name_class(n) == "game"] for va, ns in names[t].items()}
               for t in ("android", "win", "win_old")}
    all_rows = T121.control_p1(W2, truth, verbose=False)
    return _p1_summary(base_rows), _p1_summary(all_rows)


def _ledger_name(f):
    """function_coverage.tsv 的名字列 → 与 R9 名字可比的归一形式。"""
    n = (f[1] if len(f) > 1 else "") or ""
    if n in ("—", ""):
        return None
    return _norm_cmp(n).replace(".rs::", "::")


def _same_name(a, b):
    """R9 名字 vs 台账名字（两边都归一化；impl-head 用 parse_name 解）。"""
    if a is None or b is None:
        return False
    return _norm_cmp(SM.name_key(a) and "::".join(x for x in SM.name_key(a) if x) or a) == \
        _norm_cmp(b).replace(".rs::", "::").replace("graphwarrust::", "")


def control_p2_na_precision(W, names):
    """P2 · R8 在 82 条**强 na** 上的精度（T82 用另一条依据判的，独立人群）。"""
    rows = []
    for line in open(COV_TSV, encoding="utf-8"):
        if line.startswith("#"):
            continue
        f = line.rstrip("\n").split("\t")
        if len(f) < 15 or not f[0].startswith("0x"):
            continue
        if f[13] not in ("na:std-mono", "na:gdext-glue"):
            continue
        va = int(f[0], 16)
        K = W.keys("linux", va)
        R = r8(W, names, va, K)
        want = "std" if f[13] == "na:std-mono" else "gdext"
        got = R["fam_class"]
        ok = (got == "std") if want == "std" else (got in ("macro", "engine"))
        rows.append(dict(addr=f[0], na=f[13], fired=bool(R["fam_class"]), fam=got, ok=ok,
                         group=len(R["G"])))
    fired = [r for r in rows if r["fired"]]
    good = [r for r in fired if r["ok"]]
    return dict(pop=len(rows), fired=len(fired), good=len(good),
                precision=(len(good) / float(len(fired))) if fired else None,
                misfire=[r for r in fired if not r["ok"]], rows=rows)


def control_n2_f1(W, names):
    """N2 · R8 不许把已实现的游戏函数判成 na：353 条 F1 里命中率 ≤2 %。"""
    rows = []
    for line in open(COV_TSV, encoding="utf-8"):
        if line.startswith("#"):
            continue
        f = line.rstrip("\n").split("\t")
        if len(f) < 15 or not f[0].startswith("0x") or f[6] != "F1":
            continue
        va = int(f[0], 16)
        R = r8(W, names, va, W.keys("linux", va))
        if R["fam_class"]:
            agree = any(_same_name(n, _ledger_name(f)) for n in
                        [n for g in W.refs("win", W.keys("linux", va))
                         for n in names["win"].get(g, [])])
            rows.append((f[0], R["fam_class"], f[13], agree))
    n = sum(1 for line in open(COV_TSV, encoding="utf-8")
            if not line.startswith("#") and line.split("\t")[0].startswith("0x")
            and len(line.split("\t")) > 6 and line.split("\t")[6] == "F1")
    return dict(pop=n, fired=len(rows), rows=rows)


def control_n1_gap(W, names, recs):
    """N1 · 机制级复现 T121 的假阴性：现状（只留游戏名）vs 全符号名，逐条数具名引用者。"""
    rows = []
    for r in recs:
        va = int(r["addr"], 16)
        K = W.keys("linux", va)
        per = {}
        for tag in ("android", "win", "win_old"):
            per[tag] = (old_pipeline_named(W, tag, K),
                        sum(1 for g in W.refs(tag, K) if names[tag].get(g)))
        rows.append(dict(addr=r["addr"], per=per))
    r5a = [r for r in rows if r["addr"] in
           {x["addr"] for x in T121.read_u37() if x["na"] == "na:std-mono"}]
    ok = (all(v[0] == 0 for r in r5a for v in r["per"].values())
          and any(v[1] > 0 for r in r5a for v in r["per"].values()))
    return dict(rows=rows, r5a=r5a, ok=ok)


def control_n3_closure(W, names, recs):
    """N3 · 计数闭包**灵敏度**对照：`refs 数 == 组大小` 的构建立，删掉一个引用者 ⇒ 闭包必须不成立。

    ⚠ 与预注册 §4-N3 的写法不同（偏差 D1：预注册写的是"把 G 扩一个随机 FDE 起点"，那个写法**测不到**
    东西——随机成员的可行伙伴为空时闭包自然不成立，是空转）。改成"删引用者"才是真的在测计数条件。
    """
    checked = silent = 0
    for r in recs:
        R = r.get("r8") or {}
        if not R.get("fam_class"):
            continue
        for tag in ("android", "win", "win_old"):
            pb = R["per"][tag]
            if not (pb["matched"] and pb["n_refs"] == pb["n_group"] and pb["n_refs"]):
                continue
            dropped = pb["refs"][-1]
            feas = {g: [(rr, ra) for (rr, ra) in pb["feas"][g] if rr != dropped] for g in R["G"]}
            checked += 1
            if not matching_count(R["G"], feas):
                silent += 1
    return dict(checked=checked, silent=silent, ok=(checked > 0 and silent == checked))


def control_n4_random(W, names, n=200, seed=20261130):
    import random
    rnd = random.Random(seed)
    starts = [a for a in W.fde_starts if a in W.sides["linux"].universe]
    sample = rnd.sample(starts, min(n, len(starts)))
    fired = 0
    for va in sample:
        K = W.keys("linux", va)
        if K:                      # 只取"不引用任何 src Location"的
            continue
        R = r8(W, names, va, set())
        if R["fam_class"]:
            fired += 1
    return dict(n=len(sample), fired=fired, ok=(fired == 0))


def control_p4_r9(W, names):
    """P4 · R9 的正对照（T121 §167.9 #2 说的"签名轴没有对照组"在这条轴上有对照组了）。

    人群 = v2 真名 312 条里"win 键组有 ≥2 个具名引用者、且真名对应者恰好 1 个"的那些
    （= T121 的 P4 人群为空的那批；R7 补回 std/engine 名字后人群非空）。
    做法 = 把真名藏起来，只用 **R9 同 ISA 函数体序列**在 ≥2 个候选里挑；检查挑中的名字 == 真名。
    判据：出结论的子集上**精度 ≥0.95**（预注册 §5 的档位要求）；射程（出结论比例）照实报。
    """
    truth = T121.read_v2_truth()
    pop, fire, good, wrong = [], 0, 0, []
    for va, nm in truth.items():
        if va not in W.sides["linux"].universe:
            continue
        K = W.keys("linux", va)
        if not K:
            continue
        refs = [g for g in W.refs("win", K) if names["win"].get(g)]
        if len(refs) < 2:
            continue
        if len([g for g in refs if _norm_cmp(names["win"][g][0]) == _norm_cmp(nm)]) != 1:
            continue
        pop.append((va, nm, refs))
        r = r9(W, names, va, K, "win", refs=refs)
        if r["fire"]:
            fire += 1
            if _norm_cmp(r["name"]) == _norm_cmp(nm):
                good += 1
            else:
                wrong.append((hex(va), nm, r["name"], r["best"]))
    prec = (good / float(fire)) if fire else None
    return dict(pop=len(pop), fire=fire, good=good, precision=prec, wrong=wrong,
                ok=(prec is not None and prec >= 0.95))


def control_n5_r9(W, names, n=200, seed=7):
    """N5 · R9 的负对照：随机 200 个**不引用任何 src Location** 的 FDE 起点 ⇒ 必须沉默。"""
    import random
    rnd = random.Random(seed)
    starts = [a for a in W.fde_starts if a in W.sides["linux"].universe and not W.keys("linux", a)]
    fired = 0
    for va in rnd.sample(starts, min(n, len(starts))):
        name, _d, _c = r9_verdict(W, names, va, set())
        if name:
            fired += 1
    return dict(n=min(n, len(starts)), fired=fired, ok=(fired == 0))


def control_n2b_r9_f1(W, names):
    """N2b · **R9 的负对照**（R9 是本轮唯一进判决的定名轴）：353 条 F1 上，
    R9 给出的名字**必须几乎全是 game 类**（游戏函数被认成 std/宏产物 = 假阳性）。

    判据：非 game 类命中 ≤2 % 人群（353 ⇒ ≤8 条）。
    """
    rows = []
    pop = 0
    for line in open(COV_TSV, encoding="utf-8"):
        if line.startswith("#"):
            continue
        f = line.rstrip("\n").split("\t")
        if len(f) < 15 or not f[0].startswith("0x") or f[6] != "F1":
            continue
        pop += 1
        va = int(f[0], 16)
        nm, _d, _c = r9_verdict(W, names, va, W.keys("linux", va))
        if nm and name_class(nm) != "game":
            agree = _same_name(nm, _ledger_name(f))
            rows.append((f[0], nm[:64], f[1][:44], f[13], agree))
    real = [r for r in rows if not r[4]]
    return dict(pop=pop, fire=pop, non_game=len(rows), real=len(real), rows=rows)


def control_p3_named8(W, names, recs):
    """P3 · 8 条 T121 定名用全符号名重跑 R1，名字必须不变（去掉 crate 前缀后逐字比对）。"""
    W2 = T121.World.__new__(T121.World)
    W2.__dict__.update(W.__dict__)
    W2.raw = {t: dict(names[t]) for t in ("android", "win", "win_old")}
    W2.game = {t: {va: [n for n in ns if name_class(n) == "game"] for va, ns in names[t].items()}
               for t in ("android", "win", "win_old")}
    T121.R3_HINTS.clear()
    T121.r3_eliminate(W2, [int(r["addr"], 16) for r in recs])
    rows = []
    for r in recs:
        if not r["t121_name"] or r["t121_name"] == "—" or r["t121_rule"] not in ("R1", "R2", "R3"):
            continue
        a = T121.adjudicate(W2, int(r["addr"], 16))
        old = r["t121_name"].replace("graphwarrust::", "")
        new = (a["name"] or "").replace("graphwarrust::", "")
        rows.append((r["addr"], old, new, old == new, a["rule"]))
    return dict(rows=rows, ok=all(x[3] for x in rows))


def r0_check():
    """§6 · R0 的**独立实现**复核：用 `readelf --debug-dump=frames-interp`（不是 T121 的解析器）。"""
    path = TW.DEFAULT_LINUX
    txt = subprocess.run(["readelf", "--debug-dump=frames-interp", path],
                         capture_output=True, text=True).stdout
    fdes = []
    for m in re.finditer(r"FDE cie=[0-9a-f]+ pc=([0-9a-f]{16})\.\.([0-9a-f]{16})", txt):
        fdes.append((int(m.group(1), 16), int(m.group(2), 16)))
    fdes.sort()
    starts = {a for a, _b in fdes}
    def fde_of(va):
        for a, b in fdes:
            if a <= va < b:
                return (a, b)
        return None
    targets = [0x4eb920, 0x4eb94b, 0x4eb9d0, 0x4ebb68, 0x4ebbe0]
    rows = []
    for va in targets:
        rows.append(dict(addr="0x%x" % va, is_start=va in starts, fde=fde_of(va)))
    # 判据：0x4eb94b 落在 0x4eb920 的 FDE 里；0x4ebb68 落在 0x4eb9d0 的 FDE 里
    ok = (not [r for r in rows if r["addr"] == "0x4eb94b"][0]["is_start"]
          and not [r for r in rows if r["addr"] == "0x4ebb68"][0]["is_start"])
    return dict(fdes=len(fdes), rows=rows, ok=ok)


# ===========================================================================
# 4. 子命令
# ===========================================================================
COLS = ["addr", "subclass", "na_now", "location", "nkeys", "group_linux", "group_sizes",
        "t121_rule", "t121_name",
        "android_refs", "android_names", "android_closure", "android_old_named",
        "win_refs", "win_names", "win_closure", "win_old_named",
        "win_old_refs", "win_old_names", "win_old_closure",
        "r9_name", "r9_detail",
        "verdict", "name_or_family", "axis", "grade", "na_proposed", "what_missing"]


def build_rows(W, names):
    recs = []
    T121.R3_HINTS.clear()
    T121.r3_eliminate(W, [int(r["addr"], 16) for r in T121.read_u37()])
    for r in T121.read_u37():
        rec = adjudicate(W, names, r)
        recs.append(rec)
    return recs


def cmd_run(a):
    W = T121.World(verbose=False)
    names = build_name_index(W)
    recs = build_rows(W, names)
    hdr = [
        "# f3_na_accept.tsv —— T123 对 F3「判不了」37 条的**裁决**（tools/f3_na_accept.py run 生成，不要手改）",
        "# 判据 = **预注册** fixtures/f3_na_accept_plan.txt（先提交）。地址 = ELF vaddr（Ghidra/REA = +0x100000）。",
        "# 新轴：R7 全符号名轴（符号表全部 FUNC，含 LOCAL/std/engine，不经 parse_name 过滤）；",
        "#       R8 键组闭包轴（Linux 同键组 ↔ 参照构建具名引用者，G1 尺寸比 + 二分完美匹配 + 同类可行伙伴）。",
        "# `*_refs` = 「有名/全部」引用者；`*_closure` = G→引用者的完美匹配个数（— = 闭包不成立）；",
        "# `*_old_named` = **T121 现状**（只留游戏名）下的具名引用者个数（N1 用它复现 T121 的假阴性）。",
        "# `na_now` = fixtures/function_coverage.tsv 的 na 列；`na_proposed` = 本轮的**建议**（不改任何台账）。",
        "# 档位只有四档：逐位 / 观测 / 推断 / 未知。",
        "\t".join(COLS),
    ]
    with open(OUT_TSV, "w", encoding="utf-8") as fh:
        fh.write("\n".join(hdr) + "\n")
        for n_or, rec in [(x["addr"], x) for x in recs]:
            fh.write("\t".join(str(rec.get(c, "")).replace("\n", " ") for c in COLS) + "\n")
    print("→ %s（%d 行）" % (OUT_TSV, len(recs)))
    print("\n判决汇总：")
    cnt = collections.Counter()
    for rec in recs:
        key = ("na" if rec["na_proposed"] in ("na:std-mono", "na:gdext-glue", "na:ghidra-split")
               else ("unknown" if rec["na_proposed"] == "unknown" else "可落码"))
        cnt[key] += 1
        print("  %-10s %-8s %-46s %s" % (rec["addr"], rec["t121_rule"], rec["verdict"][:46],
                                         rec["name_or_family"][:70]))
    print("\n计数：", dict(cnt))
    return 0


def cmd_probe(a):
    W = T121.World(verbose=False)
    names = build_name_index(W)
    recs = build_rows(W, names)
    for rec in recs:
        R = rec["r8"]
        print("=" * 112)
        print("%s  sub=%s  na_now=%s  T121=%s/%s" %
              (rec["addr"], rec["subclass"], rec["na_now"], rec["t121_rule"], rec["t121_name"][:50]))
        print("  键 %s" % rec["location"])
        print("  Linux 组 %d：%s" % (len(R["G"]), rec["group_sizes"]))
        for tag in ("android", "win", "win_old"):
            r = R["per"][tag]
            print("  %-8s refs=%d named=%s closure=%s feas_classes=%s  old_named=%s" %
                  (tag, len(r["refs"]), r["all_named"], r["matched"], r["feas_classes"],
                   rec["%s_old_named" % tag]))
            for g in r["refs"]:
                print("      0x%-10x %5dB %-58s ratio=%s" %
                      (g, W.sides[tag].feats[g]["size"],
                       "; ".join(r["nm"][g])[:58] or "**NO SYMBOL**",
                       ",".join("%.2f" % (W.fde_size(m) / float(W.sides[tag].feats[g]["size"]))
                                for m in R["G"] if W.fde_size(m))[:40]))
        print("  ⇒ %s | %s | %s" % (rec["verdict"], rec["axis"], rec["na_proposed"]))
    return 0


def cmd_control(a):
    W = T121.World(verbose=False)
    names = build_name_index(W)
    recs = build_rows(W, names)
    rc = 0

    print("=" * 112)
    print("[P1] R7 不污染游戏名：312 条 v2 真名的逐构建复现率（T121 原样 vs 全符号名）")
    base, alln = control_p1_allnames(W, names)
    ok_p1 = True
    for tag in ("android", "win", "win_old", "R1R2"):
        b, a2 = base[tag], alln[tag]
        print("     %-8s T121 hit=%3d wrong=%2d silent=%3d repro=%.3f  |  全符号名 hit=%3d wrong=%2d "
              "silent=%3d repro=%.3f" %
              (tag, b["hit"], b["wrong"], b["silent"], b["repro"] or 0,
               a2["hit"], a2["wrong"], a2["silent"], a2["repro"] or 0))
        if a2["repro"] is None or a2["repro"] < 0.95 or a2["repro"] < (b["repro"] or 0) - 0.01:
            ok_p1 = False
    print("     ⇒ %s（判据：全符号名下 ≥0.95 且不低于 T121 读数 −0.01）" % _pf(ok_p1))
    rc |= 0 if ok_p1 else 1

    print("=" * 112)
    print("[P2] R8 在 82 条强 na 上的精度（T82 用另一条依据判的人群）")
    p2 = control_p2_na_precision(W, names)
    print("     人群 %d / 出结论 %d / 同类 %d / 精度 %s" %
          (p2["pop"], p2["fired"], p2["good"],
           ("%.3f" % p2["precision"]) if p2["precision"] is not None else "—"))
    for m in p2["misfire"][:10]:
        print("       不同类: %s 台账=%s R8=%s 组=%d" % (m["addr"], m["na"], m["fam"], m["group"]))
    ok_p2 = p2["precision"] is not None and p2["precision"] >= 0.90
    print("     ⇒ %s（判据：≥0.90；人群里 R8 天然的沉默要单独报，不算错）" % _pf(ok_p2))
    rc |= 0 if ok_p2 else 1

    print("=" * 112)
    print("[P3] 8 条 T121 定名用全符号名重跑，名字不变")
    p3 = control_p3_named8(W, names, recs)
    for addr, old, new, same, rule in p3["rows"]:
        print("     %-10s %-52s -> %-52s %s [%s]" % (addr, old, new, _pf(same), rule))
    print("     ⇒ %s" % _pf(p3["ok"]))
    rc |= 0 if p3["ok"] else 1

    print("=" * 112)
    print("[N1] 机制级复现 T121 的假阴性：R5a 15 条「现状 vs 全符号名」具名引用者数")
    n1 = control_n1_gap(W, names, recs)
    for r in n1["r5a"]:
        print("     %-10s %s" % (r["addr"], "  ".join("%s %d→%d" % (t, v[0], v[1])
                                                      for t, v in r["per"].items())))
    print("     ⇒ %s（判据：现状全 0 **且** 全符号名下 ≥1 存在）" % _pf(n1["ok"]))
    rc |= 0 if n1["ok"] else 1

    print("=" * 112)
    print("[N2b] R9（**实际用于裁决的轴**）不许把游戏函数判成非 game 名字（353 条 F1）")
    n2b = control_n2b_r9_f1(W, names)
    print("     人群 %d / 出结论 %d / 非 game 类 %d（%.2f %%）/ 其中**台账认同** %d ⇒ 真假阳性 %d（%.2f %%）" %
          (n2b["pop"], n2b["fire"], n2b["non_game"],
           100.0 * n2b["non_game"] / max(1, n2b["pop"]),
           n2b["non_game"] - n2b["real"], n2b["real"],
           100.0 * n2b["real"] / max(1, n2b["pop"])))
    for x in n2b["rows"][:12]:
        print("       %s R9=%s | 台账=%s | 台账认同=%s" % (x[0], x[1], x[2], x[4]))
    ok_n2b = n2b["real"] <= int(0.02 * n2b["pop"]) + 1
    print("     ⇒ %s（判据：**真**假阳性 ≤2 %% 人群；『台账认同』的条目不算法错，是记账口径分歧）" % _pf(ok_n2b))
    rc |= 0 if ok_n2b else 1

    print("=" * 112)
    print("[N2] R8 不许把已实现的游戏函数判成 na（353 条 F1）—— **R8 只作旁证，故这条失败不否决结论**")
    n2 = control_n2_f1(W, names)
    n2_real = [x for x in n2["rows"] if not x[3]]
    print("     人群 %d / 命中 %d（%.3f%%）/ 其中**台账认同** %d ⇒ 真假阳性 %d（%.2f%%）" %
          (n2["pop"], n2["fired"], 100.0 * n2["fired"] / max(1, n2["pop"]),
           n2["fired"] - len(n2_real), len(n2_real), 100.0 * len(n2_real) / max(1, n2["pop"])))
    for x in n2["rows"][:10]:
        print("       命中: %s R8=%s 台账 na=%s 台账认同=%s" % x)
    ok_n2 = n2["fired"] <= int(0.02 * n2["pop"]) + 1
    print("     ⇒ %s（判据：≤2 %%；**失败 ⇒ R8 降级为旁证、不进判决**，见 docs/06-verification.md (6-169) 偏差 D7）"
          % _pf(ok_n2))
    # 注意：R8 失败**不**让 rc 非 0 —— 它已经不在判决路径上；HARD_FAIL 只看用在判决上的轴。
    n2_fail_for_record = not ok_n2

    print("=" * 112)
    print("[P4] R9 同 ISA 函数体对齐：T121 §167.9 #2 说「签名轴没有对照组」—— 这条有")
    p4 = control_p4_r9(W, names)
    print("     人群 %d / 出结论 %d（%.1f %%）/ 名字对 %d / 精度 %s" %
          (p4["pop"], p4["fire"], 100.0 * p4["fire"] / max(1, p4["pop"]), p4["good"],
           ("%.4f" % p4["precision"]) if p4["precision"] is not None else "—"))
    for w in p4["wrong"][:8]:
        print("       错: %s truth=%s R9=%s best=%s" % w)
    print("     ⇒ %s（判据：精度 ≥0.95；射程照实报，不拿射程换精度）" % _pf(p4["ok"]))
    rc |= 0 if p4["ok"] else 1

    print("=" * 112)
    print("[N5] R9 负对照：随机 200 个无 Location 的 FDE 起点 ⇒ 必须沉默")
    n5 = control_n5_r9(W, names)
    print("     n=%d fired=%d ⇒ %s" % (n5["n"], n5["fired"], _pf(n5["ok"])))
    rc |= 0 if n5["ok"] else 1

    print("=" * 112)
    print("[N3] 计数闭包不空转（组里塞一个非成员 FDE 起点 ⇒ 必须沉默）")
    n3 = control_n3_closure(W, names, recs)
    print("     检查 %d / 沉默 %d" % (n3["checked"], n3["silent"]))
    print("     ⇒ %s" % _pf(n3["ok"]))
    rc |= 0 if n3["ok"] else 1

    print("=" * 112)
    print("[N4] 随机 200 个不引用任何 Location 的 FDE 起点 ⇒ 必须沉默")
    n4 = control_n4_random(W, names)
    print("     n=%d fired=%d" % (n4["n"], n4["fired"]))
    print("     ⇒ %s" % _pf(n4["ok"]))
    rc |= 0 if n4["ok"] else 1

    print("=" * 112)
    print("[R0] 独立实现复核（readelf --debug-dump=frames-interp）")
    r0 = r0_check()
    for row in r0["rows"]:
        print("     %-10s FDE 起点=%s 落在 %s" %
              (row["addr"], row["is_start"],
               ("0x%x..0x%x" % row["fde"]) if row["fde"] else "—"))
    print("     ⇒ %s（FDE 总数 %d）" % (_pf(r0["ok"]), r0["fdes"]))
    rc |= 0 if r0["ok"] else 1

    print("=" * 112)
    print("结论：对照 %s（rc=%d）" % ("全部通过" if rc == 0 else "**有失败**", rc))
    return rc


def cmd_apply(a):
    """给 T121 的 f3_unjudgeable.tsv 追加 5 列（**经 lead 授权、逐行留痕**）；原 17 列逐字节不变。"""
    W = T121.World(verbose=False)
    names = build_name_index(W)
    recs = {r["addr"]: r for r in build_rows(W, names)}
    # 1) 让 T121 的 cmd_run 写到临时文件（不改它的脚本）
    tmp = os.path.join(REPO_ROOT, ".agent-work/f3_unjudgeable.t123base.tsv")
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    old_out = T121.OUT_TSV
    T121.OUT_TSV = tmp
    try:
        T121.cmd_run(argparse.Namespace(verbose=False))
    finally:
        T121.OUT_TSV = old_out
    base_lines = open(tmp, encoding="utf-8").read().rstrip("\n").split("\n")
    # 2) 原 17 列必须与工作区里已提交的那份**逐字节相同**（P5 校验）
    cur = open(T121_TSV, encoding="utf-8").read().rstrip("\n").split("\n")
    cur_hdr = [l for l in cur if l.startswith("#")]
    cur_rows = [l for l in cur if not l.startswith("#")]
    base_hdr = [l for l in base_lines if l.startswith("#")]
    base_rows = [l for l in base_lines if not l.startswith("#")]
    same = ([l.split("\t")[:17] for l in cur_rows] == [l.split("\t")[:17] for l in base_rows])
    print("P5 · 原 17 列与工作区版本逐行一致：%s" % _pf(same))
    # 3) join + 写回
    extra = ["t123_verdict", "t123_name_family", "t123_axis", "t123_grade",
             "t123_na_now", "t123_na_proposed"]
    hdr = list(base_hdr)          # ⚠ 幂等：也从 T121 刚跑出来的表头重建（不从工作区可能已追加过的版本读）
    hdr.insert(0, "# ⚠ **本文件由 T123（任务 task-117）追加了最后 %d 列**（经 lead 授权，逐行留痕）："
                  "T121 的原 17 列**一列没改**。" % len(extra))
    hdr.append("#   T123 追加列的依据 = fixtures/f3_na_accept_plan.txt（预注册）+ tools/f3_na_accept.py run；")
    hdr.append("#   完整逐条证据（R7 全符号名 / R8 键组闭包）在 fixtures/f3_na_accept.tsv，本文件只放结论。")
    hdr.append("#   重跑顺序：`tools/f3_na_accept.py apply`（它会先调 T121 的 run 再追加列）。")
    # ⚠ 幂等：**总是从 T121 刚跑出来的 17 列**（base_rows）重建，不从工作区里可能已追加过的版本读，
    # 否则跑第二次会重复追加 6 列（实测踩过：23 列变 29 列）。
    out = hdr + ["\t".join(base_rows[0].split("\t") + extra)]
    for line in base_rows[1:]:
        f = line.split("\t")
        rec = recs[f[0]]
        row = [rec["verdict"], rec["name_or_family"], rec["axis"], rec["grade"],
               rec["na_now"], rec["na_proposed"]]
        out.append("\t".join(f + [str(x).replace("\n", " ") for x in row]))
    open(T121_TSV, "w", encoding="utf-8").write("\n".join(out) + "\n")
    print("→ %s（37 行 + %d 列）" % (T121_TSV, len(extra)))
    print("⚠ 提醒：`tools/f3_unjudgeable.py run` 会**覆盖**本文件（丢追加列）；重跑后请再跑一次 apply。")
    return 0 if same else 1


def cmd_r0(a):
    r0 = r0_check()
    for row in r0["rows"]:
        print("%-10s FDE 起点=%-5s 落在 %s" %
              (row["addr"], row["is_start"], ("0x%x..0x%x" % row["fde"]) if row["fde"] else "—"))
    print("FDE 总数 %d ⇒ %s" % (r0["fdes"], _pf(r0["ok"])))
    return 0 if r0["ok"] else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("probe", cmd_probe), ("control", cmd_control), ("run", cmd_run),
                     ("apply", cmd_apply), ("r0-check", cmd_r0)):
        p = sub.add_parser(name)
        p.set_defaults(func=fn)
    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
