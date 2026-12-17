#!/usr/bin/env python3
"""`fixtures/denom_outside_refresh2_audit.py` —— T137 的可复跑审计（**只读**，不写任何文件）。

为什么有这个脚本：`fixtures/denom_refresh2_plan.txt` §5 要求三件事**可复跑**，不能只在报告里说一句：
  P1  4 条 MANUAL 锚点必须**运行时从源码解析**出来（不写死行号），且解析结果唯一；
  P2  11 条 C-COLLIDE 必须逐条给出"命中 fn 在自己的 impl 块内 + impl 类型 ≠ 本行 serde impl 类型"，
      并做**反面对照**：把某条符号的 serde 类型改成与命中 impl 相同 ⇒ 判据**必须**报错（证明不是恒真）；
  P3  4 条维持 `real-missing` 的行必须**在 src/ 里真的没有函数体**（"只有注释/只有地址表"不算落码）。

用法（PY = .reference/venv/bin/python；需 capstone+unicorn 的 interpre ter 才能跑 --collide/--all）：
    $PY fixtures/denom_outside_refresh2_audit.py --anchors       # 起：锚点解析 + 反面对照
    $PY fixtures/denom_outside_refresh2_audit.py --real-missing  # 起：4 条真缺的源码核对（读台账 + 扫 src/）
    $PY fixtures/denom_outside_refresh2_audit.py --collide       # 起：11 条碰撞逐条 + 反面对照（≈16 s，要重算）
    $PY fixtures/denom_outside_refresh2_audit.py --all           # 三件一起

判据出处：`fixtures/denom_refresh2_plan.txt`（§1 C-COLLIDE / C-ANCHOR、§5 P1–P3、§8 勘误）
上位判据：`fixtures/denom_outside_plan.txt`（T105）、`fixtures/denom_serde_plan.txt`（T107）、
         `fixtures/denom_outside_refresh_plan.txt`（T110）
"""
from __future__ import annotations

import argparse
import copy
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

DENOM_TSV = os.path.join(ROOT, "fixtures", "denom_outside.tsv")
FAIL = []


def ok(msg):
    print("  ✓ " + msg)


def bad(msg):
    FAIL.append(msg)
    print("  ✗ " + msg)


# ---------------------------------------------------------------------------
# P1：锚点解析（纯文本，<1 s，不需要 capstone）
# ---------------------------------------------------------------------------
def check_anchors():
    import global_triage as G
    print("\n=== P1 C-ANCHOR：MANUAL 锚点运行时解析（不写死行号）===")
    for tag, table in (("T110", G.T110_MANUAL_IMPL), ("T137", G.T137_MANUAL_IMPL)):
        for a, (sub, spec, _why) in sorted(table.items()):
            anchor, detail, err = G._denom_resolve_anchor(a, spec)
            if err:
                bad("%s %#08x 锚点解析失败：%s" % (tag, a, err))
                continue
            path, _, line = anchor.rpartition(":")
            src_line = G._denom_read_src(path)[int(line) - 1]
            if spec[1] == "fn":
                want = spec[2]
                if not re.search(r"\bfn\s+" + re.escape(want) + r"\s*(?:<|\()", src_line):
                    bad("%s %#08x 解析到 %s 但该行不是 `fn %s`" % (tag, a, anchor, want))
                    continue
                ok("%s %#08x subclass=%-26s → %-34s = `fn %s`（唯一）"
                   % (tag, a, sub, anchor, want))
            else:
                if "%06x" % a not in src_line.lower():
                    bad("%s %#08x 解析到 %s 但该行不含 vaddr 标记" % (tag, a, anchor))
                    continue
                ok("%s %#08x subclass=%-26s → %-34s 含标记 %06x（候选行 %s）"
                   % (tag, a, sub, anchor, a, detail["lines"]))
    # ---- 反面对照：把 fn 名改成不存在的 ⇒ 必须报错 ----
    print("\n  反面对照（必须报错，证明『解析器真的在查源码』而不是恒真）：")
    fake = ("src/graphwar_event.rs", "fn", "no_such_fn_t137_negative_control")
    _anchor, _detail, err = G._denom_resolve_anchor(0x4693C0, fake)
    if err:
        ok("N1 不存在的 fn 名 ⇒ 报错（%s）" % err[:70])
    else:
        bad("N1 不存在的 fn 名**没有**报错 ⇒ C-ANCHOR 恒真，判据无效")
    fake2 = ("src/backtracer.rs", "marker", "0xdeadbe", "落码")
    _anchor2, _d2, err2 = G._denom_resolve_anchor(0x4BECEC, fake2)
    if err2:
        ok("N2 不存在的 vaddr 标记 ⇒ 报错（%s）" % err2[:70])
    else:
        bad("N2 不存在的 vaddr 标记**没有**报错 ⇒ C-ANCHOR 恒真，判据无效")


# ---------------------------------------------------------------------------
# P3：4 条 real-missing 的源码核对（读台账 + 扫 src/；不需要重算）
# ---------------------------------------------------------------------------
#   预注册（plan §3）：这 4 条**没有函数体** ⇒ 维持 real-missing
RM_EXPECT = {
    0x4475fc: ("math_function::FunctionRandomizer::mutate_function", "mutate_function"),
    0x448160: ("math_function::FunctionRandomizer::create_random_region", "create_random_region"),
    0x44fa48: ("graphwar_player_screen_control::GraphwarPlayerScreenControl::insert_button_in_vbox",
               "insert_button_in_vbox"),
    0x4c378c: ("graphwar_plane::GraphwarPlane::update_entities", "update_entities"),
}


def _ledger_rows():
    rows = {}
    for ln in open(DENOM_TSV, encoding="utf-8"):
        if ln.startswith("#"):
            continue
        p = ln.rstrip("\n").split("\t")
        if p and p[0].startswith("0x") and len(p) > 16:
            rows[int(p[0], 16)] = dict(zip(
                ("addr", "st_size", "real_span", "module", "owner", "method", "form", "n_sym",
                 "game_loc", "other_loc", "rel32", "slot", "linux_pair", "verdict", "subclass",
                 "src_fn_group", "ours_src", "evidence", "note"), p))
    return rows


def _fn_hits(name):
    """全 `src/` 递归找 `fn <name>` 定义行（跳过注释行）；返回 ["src/x.rs:123", …]。"""
    pat = re.compile(r"\bfn\s+" + re.escape(name) + r"\s*(?:<|\()")
    hits = []
    for dirpath, _dirs, files in os.walk(os.path.join(REPO_ROOT, "src")):
        for fn in sorted(files):
            if not fn.endswith(".rs"):
                continue
            full = os.path.join(dirpath, fn)
            for i, t in enumerate(open(full, encoding="utf-8", errors="replace"), 1):
                if t.lstrip().startswith("//") or t.lstrip().startswith("#["):
                    continue
                if pat.search(t):
                    hits.append("%s:%d" % (os.path.relpath(full, ROOT), i))
    return hits


def check_real_missing():
    print("\n=== P3 4 条 real-missing：台账 verdict + src/ 里**没有函数体** ===")
    rows = _ledger_rows()
    for a, (grp, method) in sorted(RM_EXPECT.items()):
        r = rows.get(a)
        if r is None:
            bad("%#08x 不在台账里" % a)
            continue
        if r["verdict"] != "real-missing/denom:no-loc":
            bad("%#08x %s 台账 verdict = %s（预注册应为 real-missing/denom:no-loc）"
                % (a, grp, r["verdict"]))
            continue
        if r["src_fn_group"] != grp:
            bad("%#08x 台账 src_fn_group = %s（预注册 %s）" % (a, r["src_fn_group"], grp))
            continue
        hits = _fn_hits(method)
        if hits:
            bad("%#08x `fn %s` 在 src/ 里有定义（%s）⇒ 不该判 real-missing，须重判"
                % (a, method, hits))
        else:
            ok("%#08x %-58s verdict=real-missing；src/ 里 `fn %s` 定义 **0 处**（只有注释/地址表）"
               % (a, method, method))
    # 正面参照：4 条 implemented 的确实有函数体（证明 _fn_hits 不是永远返回 0）
    print("  正面参照（判据不是恒假：这些必须有函数体）：")
    for a, f, method in ((0x3AB2BC, "src/graphwar_root_node.rs", "user_args"),
                         (0x3DEEC8, "src/graphwar_play_screen_control.rs", "append_debug_text"),
                         (0x3DF07C, "src/graphwar_play_screen_control.rs", "append_function_entry"),
                         (0x450020, "src/graphwar_player_screen_control.rs",
                          "update_buttons_background_in_vbox"),
                         (0x4691A4, "src/graphwar_event.rs", "deserialize"),
                         (0x46947C, "src/graphwar_event.rs", "serialize")):
        r = rows.get(a) or {}
        hits = _fn_hits(method)
        if r.get("verdict") != "implemented/denom:no-loc":
            bad("%#08x 台账 verdict = %s（预注册应为 implemented/denom:no-loc）"
                % (a, r.get("verdict")))
        elif not [h for h in hits if h.startswith(f + ":")]:
            bad("%#08x `fn %s` 在 %s 里找不到（命中 %s）" % (a, method, f, hits))
        else:
            ok("%#08x %-40s implemented，函数体在 %s" % (a, method,
                                                        [h for h in hits if h.startswith(f + ":")][0]))


# ---------------------------------------------------------------------------
# P2：11 条 C-COLLIDE（需要重算；≈16 s）+ 反面对照
# ---------------------------------------------------------------------------
def _compute_rows():
    import global_triage as G
    side, by, size, nxt, addrs = G._denom_android()
    dems = G._denom_demangle(by, addrs)
    lin = G._denom_linux_keys()
    feats = G._denom_android_feats(side, {va: size[va] for va in addrs})
    bl = G._denom_arm64_callsites(side)
    rel = G._denom_relative_addends(side.elf)
    own_idx, all_idx = G._denom_ours_index()
    rows = G._denom_classify(side, by, size, nxt, addrs, dems, feats, bl, rel, lin,
                             own_idx, all_idx)
    rows, _gl, _go = G._denom_verdicts(rows, own_idx, all_idx)
    dems_all = [d for vs in dems.values() for d in vs]
    return G, rows, {r["addr"]: r for r in rows}, dems_all


def check_collide():
    print("\n=== P2 C-COLLIDE：11 条前置漂移逐条证明「不是落码」+ 反面对照 ===")
    G, rows, by_verdict, dems_all = _compute_rows()
    errs, anchors, collisions = G._denom_manual_check(rows, by_verdict, dems_all)
    if errs:
        for e in errs:
            bad("MANUAL 层自校验失败：" + e)
        return
    ok("MANUAL 层自校验全过（%d 条 T107 / %d 条 T110 / %d 条 T137）"
       % (len(G.T107_MANUAL_NA), len(G.T110_MANUAL_IMPL), len(G.T137_MANUAL_IMPL)))
    expect = {a for a in G.T107_MANUAL_NA
              if by_verdict[a]["verdict"] == "implemented-alt/denom:no-loc"}
    if collisions.keys() != expect:
        bad("碰撞集与本轮实测漂移集不一致：collisions=%s expect=%s"
            % (sorted(collisions), sorted(expect)))
    else:
        ok("前置漂移 %d 条 = 碰撞证明 %d 条（逐条集合相等；其余 %d 条仍 real-missing）"
           % (len(expect), len(collisions), len(G.T107_MANUAL_NA) - len(expect)))
    for a in sorted(collisions):
        print("    %08x  %s" % (a, collisions[a]))
    # ---- 反面对照：把某条符号的 serde 类型改成命中 impl 的类型 ⇒ 必须报「不是碰撞」 ----
    victim = sorted(collisions)[0]
    r0 = by_verdict[victim]
    m0 = G._DENOM_SERDE_IMPL.search(r0["d"])
    _hp, _hc, _hl = r0["ours_hint"].rpartition(":")
    hit_ty = G._denom_enclosing_impl(_hp, int(_hl))[0]
    fake_d = r0["d"].replace(m0.group(2), "graphwarrust::graphwar_event::" + hit_ty)
    patched = dict(by_verdict)
    fake_row = dict(r0)
    fake_row["d"] = fake_d
    patched[victim] = fake_row
    errs2, _an2, col2 = G._denom_manual_check(rows, patched, dems_all)
    if any(("不是碰撞" in e) and ("%#x" % victim in e) for e in errs2):
        ok("N3 反面对照：把 %#x 的 serde 类型改成 `impl %s` 的类型 ⇒ 判据报「不是碰撞」（判据不是恒真）"
           % (victim, hit_ty))
    else:
        bad("N3 反面对照**没有**报「不是碰撞」（errs=%s）⇒ C-COLLIDE 恒真，判据无效"
            % [e[:60] for e in errs2][:3])
    # ---- 反面对照 2：把命中改成 own-module 级 ⇒ 必须报 C-COLLIDE(a) 不成立 ----
    patched2 = dict(by_verdict)
    fake_row2 = dict(r0)
    fake_row2["ours_how"] = "own-module"
    patched2[victim] = fake_row2
    errs3, _an3, _c3 = G._denom_manual_check(rows, patched2, dems_all)
    if any("C-COLLIDE(a) 不成立" in e for e in errs3):
        ok("N4 反面对照：把 %#x 的命中改成 own-module 级 ⇒ 报 C-COLLIDE(a) 不成立" % victim)
    else:
        bad("N4 反面对照**没有**报 C-COLLIDE(a)（errs=%s）" % [e[:60] for e in errs3][:3])


def main(argv=None):
    ap = argparse.ArgumentParser(description="T137 分母外台账刷新审计（只读）")
    ap.add_argument("--anchors", action="store_true", help="P1：MANUAL 锚点运行时解析 + 反面对照")
    ap.add_argument("--real-missing", dest="real_missing", action="store_true",
                    help="P3：4 条 real-missing 的源码核对（读台账 + 扫 src/）")
    ap.add_argument("--collide", action="store_true", help="P2：11 条 C-COLLIDE + 反面对照（≈16 s）")
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)
    if not (a.anchors or a.real_missing or a.collide or a.all):
        ap.print_help()
        return 2
    if a.anchors or a.all:
        check_anchors()
    if a.real_missing or a.all:
        check_real_missing()
    if a.collide or a.all:
        check_collide()
    print("\n=== 结论：%s ===" % ("全过（0 条失败）" if not FAIL else "%d 条失败" % len(FAIL)))
    for f in FAIL:
        print("  ✗ " + f)
    return 0 if not FAIL else 2


if __name__ == "__main__":
    sys.exit(main())
