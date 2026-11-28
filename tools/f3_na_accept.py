#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T123 —— F3「判不了」37 条的**裁决与代价**：复核 T121 的三组（R4 10 / R5a 15 / R5b 2），
给"可判了 / 建议 na / 留 unknown"三种裁决 + 口径影响。

判据**一字不改**地照 [`fixtures/f3_na_accept_plan.txt`](../fixtures/f3_na_accept_plan.txt)（预注册，先于本脚本与
任何结论提交）。这里只写**实现**；判据在预注册文件里（§3 新轴 R7、§4 新轴 R8、§5 判决规则）。

## 这个脚本回答什么

T121（`docs/06 §167`）把 37 条拆成 R1 8 / R0 2 / R4 10 / R5a 15 / R5b 2，并给出两条负结论：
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
        # `<graphwarrust::T as godot_core::…>::method` = 宏生成的 trait impl ⇒ 不是手写 fn
        return "game" if " as godot_core::" not in name else "macro"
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


def matching_count(G, feas, cap=2):
    """G 到参照构建引用者的**完美匹配**个数（只数到 cap；n≤8，Kuhn 逐次找增广路即可）。"""
    order = sorted(G)
    found = []
    used = {}

    def augment(g, seen):
        for r, _ra in feas[g]:
            if r in seen:
                continue
            seen.add(r)
            if r not in used or augment(used[r], seen):
                used[r] = g
                return True
        return False

    # 只判"存在 + 是否唯一"：存在性用一次 Kuhn；唯一性用「每条边挨个禁掉」的近似——
    # 对 n≤6 直接穷举所有完美匹配（最坏 6! = 720，可接受）。
    feas_map = {g: [r for r, _ra in feas[g]] for g in order}

    def rec(i, cur):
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
# 2. 判决（预注册 §5：V1 → V2 → V3，命中即停）
# ===========================================================================
def old_pipeline_named(W, tag, K):
    """T121 现状：`World.raw`（= 只留 `parse_name` 能解的游戏名）里有几个具名引用者。"""
    return sum(1 for g in W.refs(tag, K) if W.raw[tag].get(g))


def adjudicate(W, names, row):
    va = int(row["addr"], 16)
    K = W.keys("linux", va)
    a = T121.adjudicate(W, va)                     # T121 的原判（R0..R5b）
    R = r8(W, names, va, K)
    rec = dict(addr=row["addr"], subclass=row["subclass"], na_now=row["na"],
               location="%s" % ",".join(sorted(TW.fmt_key(k) for k in K)) if K else "—",
               nkeys=len(K), group_linux=len(R["G"]),
               group_sizes=",".join(str(W.fde_size(g) or 0) for g in R["G"]),
               t121_rule=a["rule"], t121_name=a["name"], r8=R)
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
    # ---- V1：定名（仅限 game 类）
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


def control_p1_allnames(W, names):
    """P1 · R7 不污染游戏名：把 T121 的 P1 换成"全符号名"再跑一遍，复现率不许掉下 0.95。"""
    truth = T121.read_v2_truth()
    base = T121.control_p1(W, truth, verbose=False)
    # 用全符号名替换 raw/game 后同一套机制重算
    W2 = T121.World.__new__(T121.World)
    W2.__dict__.update(W.__dict__)
    W2.raw = {t: {va: [n for n in ns if name_class(n) == "game"] for va, ns in names[t].items()}
              for t in ("android", "win", "win_old")}
    W2.game = {t: dict(W2.raw[t]) for t in W2.raw}
    alln = T121.control_p1(W2, truth, verbose=False)
    rows = []
    for tag in ("android", "win", "win_old", "R1R2"):
        b = base["summary"][tag] if "summary" in base else base.get(tag)
        a = alln["summary"][tag] if "summary" in alln else alln.get(tag)
        rows.append((tag, b, a))
    return base, alln, rows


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
            rows.append((f[0], R["fam_class"], f[13]))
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
    """N3 · 计数闭包不空转：把组人为扩大一个随机非成员 FDE 起点 ⇒ 闭包必须不成立。"""
    starts = sorted({a for a, _l in [(a, b - a) for a, b in W.fde_rng]})
    fails, checked = 0, 0
    for r in recs:
        if not r.get("r8", {}).get("fam_class"):
            continue
        va = int(r["addr"], 16)
        K = W.keys("linux", va)
        R = r["r8"]
        G2 = list(R["G"])
        extra = None
        for s in starts[:2000]:
            if s not in G2:
                extra = s
                break
        if extra is None:
            continue
        checked += 1
        r2 = r8(W, names, va, K)
        # 手动扩组：把 extra 的可行伙伴也塞进去（它引用的键与 K 无关 ⇒ 无可行伙伴）
        feas_extra = []
        for tag in ("android", "win", "win_old"):
            fsize = W.fde_size(extra) or 0
            for ref in r2["per"][tag]["refs"]:
                rsize = W.sides[tag].feats[ref]["size"]
                if fsize and rsize and SIZE_LO <= fsize / float(rsize) <= SIZE_HI:
                    feas_extra.append((tag, ref))
        if not feas_extra:
            fails += 1
    return dict(checked=checked, silent=fails, ok=(checked > 0 and fails == checked))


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
        "verdict", "name_or_family", "axis", "grade", "na_proposed", "what_missing"]


def build_rows(W, names):
    recs = []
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
    base, alln, rows = control_p1_allnames(W, names)
    for tag, b, a2 in rows:
        print("     %-8s T121=%s  全符号名=%s" % (tag, b, a2))
    ok_p1 = True
    for tag, b, a2 in rows:
        if isinstance(b, dict) and isinstance(a2, dict):
            rb = (b["hit"]) / float(max(1, b["hit"] + b["wrong"] + b["silent"]))
            ra = (a2["hit"]) / float(max(1, a2["hit"] + a2["wrong"] + a2["silent"]))
            if ra < 0.95 or ra < rb - 0.01:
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
    print("[N2] R8 不许把已实现的游戏函数判成 na（353 条 F1）")
    n2 = control_n2_f1(W, names)
    print("     人群 %d / 命中 %d（%.3f %%）" % (n2["pop"], n2["fired"],
                                               100.0 * n2["fired"] / max(1, n2["pop"])))
    for x in n2["rows"][:10]:
        print("       命中: %s R8=%s 台账 na=%s" % x)
    ok_n2 = n2["fired"] <= int(0.02 * n2["pop"]) + 1
    print("     ⇒ %s（判据：≤2 %%）" % _pf(ok_n2))
    rc |= 0 if ok_n2 else 1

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
    tmp = os.path.join(ROOT, ".agent-work/f3_unjudgeable.t123base.tsv")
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
    hdr = list(cur_hdr)
    hdr.insert(0, "# ⚠ **本文件由 T123（任务 task-117）追加了最后 %d 列**（经 lead 授权，逐行留痕）："
                  "T121 的原 17 列**一列没改**。" % len(extra))
    hdr.append("#   T123 追加列的依据 = fixtures/f3_na_accept_plan.txt（预注册）+ tools/f3_na_accept.py run；")
    hdr.append("#   完整逐条证据（R7 全符号名 / R8 键组闭包）在 fixtures/f3_na_accept.tsv，本文件只放结论。")
    hdr.append("#   重跑顺序：`tools/f3_na_accept.py apply`（它会先调 T121 的 run 再追加列）。")
    out = hdr + ["\t".join(cur_rows[0].split("\t") + extra)]
    for line in cur_rows[1:]:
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
