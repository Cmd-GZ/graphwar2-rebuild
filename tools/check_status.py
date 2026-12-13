#!/usr/bin/env python3
"""用已提交的 TSV 核对 README 和状态页的现行数字。只读，不改历史快照。"""
import csv
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def rows(name, *, header=True):
    with (ROOT / "fixtures" / (name + ".tsv")).open(encoding="utf-8") as src:
        reader = csv.DictReader if header else csv.reader
        return list(reader((s for s in src if s.strip() and not s.startswith("#")), delimiter="\t"))


def main():
    # function_coverage.tsv 的列名在注释中，列序见 tools/function_coverage.py 的 TSV 输出。
    coverage = rows("function_coverage", header=False)
    f1 = [r for r in coverage if r[6] == "F1"]
    types = Counter(r[9] for r in f1)
    pins = Counter(r[5].partition("(")[0] for r in f1)
    shared = [v for v in pins.values() if v > 1]
    na = Counter(r[13] for r in coverage)
    excluded = sum(v for k, v in na.items() if k.startswith("na:"))
    n, m = len(coverage), len(f1)
    b = n - excluded
    strong_only = b + na["na:other"]

    android = [r for r in rows("denom_outside") if r["verdict"].endswith("/denom:no-loc")]
    groups = {}
    for r in android:
        key = r["src_fn_group"]
        verdict = r["verdict"].split("/")[0]
        if groups.setdefault(key, verdict) != verdict:
            raise SystemExit(f"同一源码组的判词不一致，{key}")
    matches = Counter(groups.values())
    x = len(groups)

    linux = rows("global_triage")
    entries = [r for r in linux if r["cls"] == "implemented"]
    by_sub = Counter(r["sub"] for r in entries)
    candidates = Counter(r["sub"] for r in linux if r["cls"] == "real-missing")
    if {r[0] for r in f1} != {r["addr"] for r in entries if r["sub"] == "F1"}:
        raise SystemExit("Linux 两表中的 F1 地址不一致")

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    status = (ROOT / "docs/00-status.md").read_text(encoding="utf-8")
    errors = []

    def check(doc, label, *values):
        lines = [s for s in doc.splitlines() if s.startswith(label)]
        if len(lines) != 1:
            errors.append(f"{label} 匹配到 {len(lines)} 行")
            return
        for value in values:
            if value not in lines[0]:
                errors.append(f"{label} 应包含 {value}")

    for label, num, den in [
        ("A", m, n), ("B", m, b), ("B′", m, strong_only), ("D_A", m, n + x),
        ("D_B / D_B′", m, b + x), ("D_B / D_B′", m, strong_only + x),
        ("`M1_strict` / `M1_1to1`", types["ok"] + types["ok-free"], n),
        ("`M1_strict` / `M1_1to1`", len(pins), n),
    ]:
        pct = f"{100 * num / den:.1f}%"
        check(status, f"| **{label}**", f"`{num} / {den} = {pct}`")
        if label != "D_B / D_B′":
            check(readme, "| **函数级指认率**", f"{num}/{den} ({pct})")

    check(status, "**如何读落点**", f"{len(pins)} 个不同落点", f"{len(pins) - len(shared)} 个各对应",
          f"{len(shared)} 个由 {sum(shared)} 条 F1")
    check(status, "| Linux `fixtures/function_coverage.tsv`", f"`{na['real-missing']}` 条 `real-missing`",
          f"{na['unknown']} 条 `unknown`", f"{excluded} 条 `na:*`")
    check(status, "| Android `fixtures/denom_outside.tsv`", f"{len(android)} 个无项目行号",
          f"`{matches['real-missing']}/{x}`", f"{matches['implemented']} 组本模块同名",
          f"{matches['implemented-alt']} 组跨模块同名")
    check(status, "| Linux `fixtures/global_triage.tsv`", f"{len(linux):,} 个", f"`{sum(candidates.values())}`",
          f"区域推断 {candidates['region:game']}", f"邻居传播 {candidates['prop:game']}",
          f"字符串线索 {candidates['str-game']}")
    check(status, "Linux 全局表的", f"`implemented = {len(entries)}`", f"{m} 条 F1",
          f"{by_sub['entry:no-loc']} 个 `entry:no-loc`", f"{by_sub['entry:split-loc']} 个 `entry:split-loc`")
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"现行统计核对通过，Linux {n} 行、全局 {len(linux):,} 个起点，Android {x} 组。")


if __name__ == "__main__":
    main()
