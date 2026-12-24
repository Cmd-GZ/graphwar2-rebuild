#!/usr/bin/env python3
"""用已提交的台账和冻结护栏核对现行数字。只读，不改历史快照。"""
import csv
import json
import re
from collections import Counter
from pathlib import Path

from function_coverage import f3_match_counts
import shared_entries

ROOT = Path(__file__).resolve().parents[1]


def rows(name, *, header=True):
    with (ROOT / "fixtures" / (name + ".tsv")).open(encoding="utf-8") as src:
        reader = csv.DictReader if header else csv.reader
        return list(reader((s for s in src if s.strip() and not s.startswith("#")), delimiter="\t"))


def contains_field(line, field):
    """不能把 1131、1,131、0.131 里的后缀当成独立的 131。"""
    left = r"(?<![\d.,+-])" if field[0].isdigit() else ""
    right = r"(?!\d|[.,]\d)" if field[-1].isdigit() else ""
    return re.search(left + re.escape(field) + right, line) is not None


def main():
    # function_coverage.tsv 的列名在注释中，列序见 tools/function_coverage.py 的 TSV 输出。
    coverage = rows("function_coverage", header=False)
    f1 = [r for r in coverage if r[6] == "F1"]
    by_addr = {r[0] for r in f1 if r[8] == "addr"}
    audit = rows("impl_mismatch", header=False)
    if len(audit) != len(by_addr) or {r[0] for r in audit} != by_addr:
        raise SystemExit("F1 地址审计与函数覆盖表的地址集合不一致")
    decisions = Counter(r[5] for r in audit)
    types = Counter(r[9] for r in f1)
    pins = Counter(r[5].partition("(")[0] for r in f1)
    shared = [v for v in pins.values() if v > 1]
    shared_entries.check()
    na = Counter(r[13] for r in coverage)
    excluded = sum(v for k, v in na.items() if k.startswith("na:"))
    n, m = len(coverage), len(f1)
    b = n - excluded
    strong_only = b + na["na:other"]

    android = [r for r in rows("denom_outside") if r["verdict"].endswith("/denom:no-loc")]
    groups = {}
    for r in android:
        key = r["src_fn_group"]
        evidence = (r["verdict"].split("/")[0], r["subclass"], r["ours_src"])
        if groups.setdefault(key, evidence) != evidence:
            raise SystemExit(f"同一源码组的判词或落点不一致，{key}")
        if (r["subclass"] == "no-loc:review") != (r["ours_src"] == "—"):
            raise SystemExit(f"待查标记与落点不符，{key}")
    matches = Counter(v for v, _, _ in groups.values())
    owners = Counter(tag for _, tag, _ in groups.values())
    methods = sum(owners["no-loc:" + k] for k in ("inherent", "trait", "typed-anchor"))
    free, layered, review = (owners["no-loc:" + k] for k in ("free", "layered", "review"))
    x = len(groups)
    if methods + free + layered + review != x:
        raise SystemExit(f"未识别的 Android 归属判词，{owners}")

    linux = rows("global_triage")
    entries = [r for r in linux if r["cls"] == "implemented"]
    by_sub = Counter(r["sub"] for r in entries)
    candidates = Counter(r["sub"] for r in linux if r["cls"] == "real-missing")
    if {r[0] for r in f1} != {r["addr"] for r in entries if r["sub"] == "F1"}:
        raise SystemExit("Linux 两表中的 F1 地址不一致")

    # Reconcile the archived cohort by address even if the global total did not move.
    archive = rows("triage_248_audit")
    current = {r["addr"]: r["cls"] for r in linux}
    if (len(current) != len(linux) or len({r["addr"] for r in archive}) != len(archive)
            or any(r["addr"] not in current for r in archive)):
        raise SystemExit("历史候选与现行 Linux 地址重复或缺失")
    pending = Counter(r["bucket"] for r in archive if current[r["addr"]] == "real-missing")
    resolved = Counter(r["bucket"] for r in archive if current[r["addr"]] != "real-missing")
    games = resolved["confirmed-game-fn"]
    libraries = resolved["confirmed-std-or-3p"]
    resolved_splits = resolved["confirmed-fde-split"]
    old_libs, splits = pending["confirmed-std-or-3p"], pending["confirmed-fde-split"]
    audit194 = sum(1 for r in linux if r["layer"].startswith("L6-audit194-"))
    unknown_b = sum(1 for r in linux if r["layer"].startswith("L6-unknown-b-"))
    unknown_c = sum(1 for r in linux if r["layer"].startswith("L6-unknown-c-"))
    unknowns = sum(1 for r in linux if r["cls"] == "unknown")

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    status = (ROOT / "docs/00-status.md").read_text(encoding="utf-8")
    modules = (ROOT / "docs/02-module-map.md").read_text(encoding="utf-8")
    errors = []

    def check(doc, label, *values):
        lines = [s for s in doc.splitlines() if s.startswith(label)]
        if len(lines) != 1:
            errors.append(f"{label} 匹配到 {len(lines)} 行")
            return
        for value in values:
            if not contains_field(lines[0], value):
                errors.append(f"{label} 应包含 {value}")

    for label, num, den in [
        ("A", m, n), ("B", m, b), ("B′", m, strong_only), ("D_A", m, n + x),
        ("D_B / D_B′", m, b + x), ("D_B / D_B′", m, strong_only + x),
        ("`M1_strict` / `M1_1to1`", types["ok"] + types["ok-free"], n),
        ("`M1_strict` / `M1_1to1`", len(pins), n),
    ]:
        pct = f"{100 * num / den:.1f}%"
        check(status, f"| **{label}**", f"`{num} / {den} = {pct}`")
        if label not in ("D_B / D_B′", "`M1_strict` / `M1_1to1`"):
            check(readme, "| **Function attribution**", f"{num}/{den} ({pct})")
    check(readme, "| **Function attribution**",
          f"{types['ok'] + types['ok-free']}/{n} ({100 * (types['ok'] + types['ok-free']) / n:.1f}%)",
          f"{len(pins)}/{n} ({100 * len(pins) / n:.1f}%)")

    f3 = [row[7] for row in coverage if row[6] == "F3"]
    gap, unknown, na_sub = f3_match_counts(f3)
    if gap + unknown + na_sub != len(f3):
        errors.append("F3 存在未纳入统计的匹配子类")
    check(status, f"- **分母 {n}**", f"F3 = {len(f3)}",
          f"缺边界 {gap}、未匹配 {unknown}、na 子类 {na_sub}")
    check(status, "**如何读落点**", f"{len(pins)} 个不同落点", f"{len(pins) - len(shared)} 个各对应",
          f"{len(shared)} 个由 {sum(shared)} 条 F1")
    check(status, "- **F1 地址审计**", f"`S-A = {len(by_addr)}`", f"`keep {decisions['keep']}`")
    check(status, "| Linux `fixtures/function_coverage.tsv`", f"`{na['real-missing']}` 条 `real-missing`",
          f"{na['unknown']} 条 `unknown`", f"{excluded} 条 `na:*`")
    check(status, "| Android `fixtures/denom_outside.tsv`", f"{len(android)} 个无项目行号",
          f"归并为 {x} 个源码组", f"`{matches['real-missing']}/{x}`",
          f"{matches['implemented'] - layered} 组本模块同名",
          f"{matches['implemented-alt']} 组跨模块同名", f"{layered} 组分层锚点")
    check(status, "**Android 类型复核**", f"{methods} 组同类型方法", f"{free} 组自由函数",
          f"{layered} 组分层锚点", f"{review} 组待核查")
    check(status, "| Linux `fixtures/global_triage.tsv`", f"{len(linux):,} 个", f"`{sum(candidates.values())}`",
          f"区域推断 {candidates['region:game']}", f"邻居传播 {candidates['prop:game']}",
          f"字符串线索 {candidates['str-game']}", f"`implemented = {len(entries)}`",
          f"`unknown = {unknowns:,}`", f"{games} 个游戏入口",
          f"库与编译器入口 {libraries} 条和 FDE 内切段 {resolved_splits} 条",
          f"{audit194} 条 `L6-audit194-g1..g6`", f"{unknown_b} 条 `L6-unknown-b-*`",
          f"{unknown_c} 条 `L6-unknown-c-*`", f"其余 {old_libs} + {splits}")
    check(modules, "| 零锚函数簇", f"`implemented = {len(entries)}`", f"`real-missing = {sum(candidates.values())}`",
          f"`unknown = {unknowns:,}`",
          f"{candidates['prop:game']} 条 `L4-prop`", f"{candidates['region:game']} 条 `L5-region`",
          f"{audit194} 条 `L6-audit194-g1..g6`", f"{unknown_b} 条 `L6-unknown-b-*`",
          f"{unknown_c} 条 `L6-unknown-c-*`",
          f"`{libraries} confirmed-std-or-3p`", f"`{resolved_splits} confirmed-fde-split`")
    check(status, "Linux 全局表的", f"`implemented = {len(entries)}`", f"{m} 条 F1",
          f"{by_sub['entry:no-loc']} 个 `entry:no-loc`", f"{by_sub['entry:split-loc']} 个 `entry:split-loc`",
          f"{by_sub['closure:recovered']} 个 `closure:recovered`")
    check(status, "| 函数身份归属 |", f"{n} 个有项目行号归属",
          f"{by_sub['entry:no-loc'] + by_sub['entry:split-loc']} 个独立实现入口",
          f"{len(linux):,} 个 `.text` 起点", f"{excluded} 条排除项")
    check(readme, "| **Unattributed entries**", f"{len(entries)} implemented entries",
          f"({m} + {by_sub['entry:no-loc']} + {by_sub['entry:split-loc']} + {by_sub['closure:recovered']})",
          f"`unknown = {unknowns:,}`",
          f"{len(archive)} historical candidates",
          f"{games} game functions, {libraries} library or compiler entries, and {resolved_splits} internal splits",
          f"{audit194} via `L6-audit194-g1..g6`",
          f"{unknown_b} via `L6-unknown-b-*`", f"{unknown_c} via `L6-unknown-c-*`",
          f"{sum(candidates.values())} candidates", f"{x} no-Location source groups",
          f"{methods} same-type methods", f"{free} free function", f"{layered} layered anchors", f"{review} pending review")
    axes = json.loads((ROOT / "fixtures/guardrails.json").read_text(encoding="utf-8"))["axes"]
    guide = (ROOT / "docs/guide/08-回放格式.md").read_text(encoding="utf-8")
    names = ("fire", "batch", "batch_conv")
    for label, numerator, denominator in [
        ("内容命中（逐字段）", "content_ok", "batches"),
        ("事件种类序列", "kind_seq_ok", "batches"),
        ("死亡对照（延迟段）", "deaths_ok", "deaths_checked"),
        ("挖洞坐标（延迟段）", "destroy_ok", "destroy_checked"),
    ]:
        # 使用整行比对，防止三轴交换位置、少一列，或同一个数字碰巧出现在另一列。
        cells = [f"`{axes[a][numerator]} / {axes[a][denominator]}`" for a in names]
        check(status, f"| {label} |", "| " + " | ".join(cells) + " |")
    for name in names:
        axis = axes[name]
        check(readme, "| **3-axis replay parity**", f"`{name}` {axis['content_ok']}",
              f"{axis['kind_seq_ok']}/{axis['batches']}", f"{axis['deaths_ok']}/{axis['deaths_checked']}",
              f"{axis['destroy_ok']}/{axis['destroy_checked']}")
        check(guide, f"| `{name}` |", f"批 {axis['batches']} / 内容 {axis['content_ok']} / "
              f"种类序列 {axis['kind_seq_ok']}（延迟死亡 {axis['deaths_ok']}/{axis['deaths_checked']}）")
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"现行统计核对通过，Linux {n} 行、全局 {len(linux):,} 个起点，Android {x} 组。")


if __name__ == "__main__":
    main()
