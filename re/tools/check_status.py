#!/usr/bin/env python3
"""用已提交的台账和冻结护栏核对现行数字。只读，不改历史快照。"""
import csv
import json
import re
from collections import Counter
from pathlib import Path

from function_coverage import f3_match_counts, load_matrix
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


def research_reference_counts(src):
    """Count source lines, including comments and inactive cfg branches."""
    files = list(src.glob("*.rs"))
    matched = total = scaffold = relative = 0
    for path in files:
        before = total
        for line in path.read_text(encoding="utf-8").splitlines():
            marker, link = "_scaffold" in line, "../re/" in line
            scaffold += marker
            relative += link
            total += marker or link
        matched += total != before
    return len(files), matched, total, scaffold, relative


def check_boundary_files(coverage, boundary, matrix):
    """Join source files by address. The F1 pin can legitimately live in another module."""
    sources = {p.name for p in (ROOT.parent / "src").glob("*.rs") if p.is_file()} - {"lib.rs"}
    if set(matrix) != sources or any(r["ours_file"] != "src/" + name for name, r in matrix.items()):
        raise SystemExit("coverage-matrix 与现行扁平源码文件不一致")

    by_address = {r["addr"]: r for r in boundary}
    if (len(by_address) != len(boundary) or len(coverage) != len(boundary)
            or {r[0] for r in coverage} != set(by_address)):
        raise SystemExit("函数覆盖表和边界表地址重复或缺失")
    counts, multi = Counter(), Counter()
    for r in coverage:
        addr, module, path, verdict = r[0], r[3], r[4], r[10]
        ref = by_address[addr]
        if (module not in matrix or path != matrix[module]["ours_file"]
                or path != ref["ours_file"] or path != ref["loc_main_file"] or verdict != ref["verdict"]):
            raise SystemExit(f"{addr} 的模块或路径与边界不符，请依次重跑 coverage_matrix、boundary_audit、function_coverage")
        counts[module] += 1
        multi[module] += verdict == "multi"
    for name, row in matrix.items():
        if counts[name] != row["orig_funcs"] or multi[name] != row["contested"]:
            raise SystemExit(f"{name} 的归属数或跨模块数与覆盖矩阵不符")


def main():
    # function_coverage.tsv 的列名在注释中，列序见 tools/function_coverage.py 的 TSV 输出。
    coverage = rows("function_coverage", header=False)
    check_boundary_files(coverage, rows("boundary_audit"), load_matrix())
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

    # Despite the legacy column name, these are groups on Android.
    modules_by_group = {r["src_fn_group"]: r["module"] + ".rs" for r in android}
    module_counts = Counter(modules_by_group.values())
    census = rows("global_triage_modules")
    indexed = {r["module"]: r for r in census}
    if len(indexed) != len(census) or module_counts.keys() - indexed.keys():
        raise SystemExit("无项目行号的模块表缺行或重复")
    for name, row in indexed.items():
        if row.get("lin_fns_noloc") != str(module_counts[name]):
            raise SystemExit(f"Android 无项目行号的源码组数与模块表不符，{name}")

    linux = rows("global_triage")
    entries = [r for r in linux if r["cls"] == "implemented"]
    by_sub = Counter(r["sub"] for r in entries)
    candidates = Counter(r["sub"] for r in linux if r["cls"] == "real-missing")
    if {r[0] for r in f1} != {r["addr"] for r in entries if r["sub"] == "F1"}:
        raise SystemExit("Linux 两表中的 F1 地址不一致")

    # Reconcile the archived cohort by address even if the global total did not move.
    archive = rows("triage_248_audit")
    current_rows = {r["addr"]: r for r in linux}
    current = {addr: r["cls"] for addr, r in current_rows.items()}
    if (len(current) != len(linux) or len({r["addr"] for r in archive}) != len(archive)
            or any(r["addr"] not in current for r in archive)):
        raise SystemExit("历史候选与现行 Linux 地址重复或缺失")
    g3_splits = {r["addr"] for r in rows("audit194_g3_fdesplit")}
    g_lib_audit194 = {
        r["addr"]
        for ledger in (
            "audit194_g1_typeid",
            "audit194_g2_mgrdrop",
            "audit194_g4_dropmutex",
            "audit194_g5_hashbrown",
            "audit194_g6_libs",
        )
        for r in rows(ledger)
    }
    gte_addrs = {r["linux"] for r in rows("global_triage_entries")}
    archive_addrs = {r["addr"] for r in archive}
    if not g3_splits <= archive_addrs:
        raise SystemExit(f"历史候选缺少 audit194_g3_fdesplit 地址：{sorted(g3_splits - archive_addrs)[:5]}")
    if not g_lib_audit194 <= archive_addrs:
        raise SystemExit(f"历史候选缺少 audit194 非切段地址：{sorted(g_lib_audit194 - archive_addrs)[:5]}")
    allowed_lib_layers = frozenset({
        "L6-audit194-g1", "L6-audit194-g2", "L6-audit194-g4", "L6-audit194-g5", "L6-audit194-g6",
        "L6-level-once", "L6-startup", "L6-collect", "L6-mutation", "L6-ban",
    })
    valid_buckets = {"confirmed-game-fn", "confirmed-std-or-3p", "confirmed-fde-split"}
    for r in archive:
        addr = r["addr"]
        bucket = r["bucket"]
        if bucket not in valid_buckets:
            raise SystemExit(f"历史候选 {addr} 出现未知分桶 {bucket}")
        addr_i = int(addr, 16)
        fs_i, fe_i = int(r["fde_start"], 16), int(r["fde_end"], 16)
        if bucket == "confirmed-fde-split":
            if not (fs_i < addr_i < fe_i):
                raise SystemExit(
                    f"历史候选 {addr} 归档为 {bucket}，但未严格落于 FDE {r['fde_start']}..{r['fde_end']} 内部"
                )
            if addr not in g3_splits:
                raise SystemExit(
                    f"历史候选逐地址核对失败：{addr} 归档为 {bucket}，但不在 audit194_g3_fdesplit.tsv 中"
                )
        else:
            if addr_i != fs_i:
                raise SystemExit(
                    f"历史候选 {addr} 归档为 {bucket}，但不是 FDE 起点 {r['fde_start']}"
                )
            if addr in g3_splits:
                raise SystemExit(
                    f"历史候选逐地址核对失败：{addr} 归档为 {bucket}，但在 audit194_g3_fdesplit.tsv 中为 FDE 内切段"
                )
        if addr in g_lib_audit194 and bucket != "confirmed-std-or-3p":
            raise SystemExit(
                f"历史候选逐地址核对失败：{addr} 在 audit194 非切段台账中，却归档为 {bucket}"
            )
        if bucket == "confirmed-game-fn":
            if addr not in gte_addrs:
                raise SystemExit(
                    f"历史候选逐地址核对失败：{addr} 归档为 {bucket}，但不在 global_triage_entries.tsv 中"
                )
        elif addr in gte_addrs:
            raise SystemExit(
                f"历史候选逐地址核对失败：{addr} 归档为 {bucket}，但在 global_triage_entries.tsv 中已提升为游戏入口"
            )
        gt_row = current_rows[addr]
        if gt_row["cls"] != "real-missing":
            if (gt_row["cls"] == "implemented" and gt_row["sub"] == "entry:no-loc"
                    and gt_row["layer"] == "L6-entry"):
                reconciled = "confirmed-game-fn"
            elif (gt_row["cls"] == "na:other" and gt_row["sub"] == "dup:ghidra-split"
                    and gt_row["layer"] == "L6-audit194-g3" and gt_row["attributed"] == "fragment"):
                reconciled = "confirmed-fde-split"
            elif (gt_row["cls"] in ("na:std-mono", "na:gdext-glue", "na:other")
                    and gt_row["sub"] != "dup:ghidra-split"
                    and gt_row["attributed"] == ("callback" if gt_row["layer"] == "L6-level-once" else "entry")
                    and gt_row["layer"] in allowed_lib_layers):
                reconciled = "confirmed-std-or-3p"
            else:
                raise SystemExit(
                    f"历史候选 {addr} ({bucket}) 在 global_triage.tsv 中处于未预期终态 "
                    f"{gt_row['cls']}/{gt_row['sub']}/{gt_row['layer']}"
                )
            if bucket != reconciled:
                raise SystemExit(
                    f"历史候选逐地址分桶不符：{addr} 归档为 {bucket}，现行台账为 {reconciled} "
                    f"({gt_row['cls']}/{gt_row['sub']}/{gt_row['layer']})"
                )
    pending = Counter(r["bucket"] for r in archive if current[r["addr"]] == "real-missing")
    resolved = Counter(r["bucket"] for r in archive if current[r["addr"]] != "real-missing")
    games = resolved["confirmed-game-fn"]
    libraries = resolved["confirmed-std-or-3p"]
    resolved_splits = resolved["confirmed-fde-split"]
    old_libs, splits = pending["confirmed-std-or-3p"], pending["confirmed-fde-split"]
    audit194 = sum(1 for r in linux if r["layer"].startswith("L6-audit194-"))
    unknown_b = sum(1 for r in linux if r["layer"].startswith("L6-unknown-b-"))
    unknown_c = sum(1 for r in linux if r["layer"].startswith("L6-unknown-c-"))
    v2_in = sum(1 for r in linux if r["layer"].startswith("L6-v2-"))
    v3_in = sum(1 for r in linux if r["layer"].startswith("L6-v3-"))
    classes = Counter(r["cls"] for r in linux)
    unknowns = classes["unknown"]
    excluded_totals = [f"`{cls} = {classes[cls]:,}`" for cls in ("na:std-mono", "na:gdext-glue", "na:other")]
    m6 = sum(r["layer"].startswith("L6-m6-") for r in linux)
    reviewed = sum(r["layer"].startswith("L6-review-") for r in linux)
    sites = sum(r["layer"].startswith("L6-sites-") for r in linux)
    layers = Counter(r["layer"] for r in linux)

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

    files, matched, total, scaffold, relative = research_reference_counts(ROOT.parent / "src")
    check((ROOT / "docs/18-build.md").read_text(encoding="utf-8"), "〔观测〕源码分区",
          f"{files} 份源码中 {matched} 份共 {total} 行命中",
          f"`_scaffold` {scaffold} 行、`../re/` {relative} 行")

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
    check(status, "| **D_A**", f"分母 {n} + {x} = {n + x}")
    check(status, "**如何读上限**", f"X = {x}", f"{100 * b / (n + x):.1f}%")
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
    check(status, "**Android 类型复核**", f"把 {x} 组分为", f"{methods} 组同类型方法", f"{free} 组自由函数",
          f"{layered} 组分层锚点", f"{review} 组待核查")
    check(status, "| Linux `fixtures/global_triage.tsv`", f"{len(linux):,} 个", f"`{sum(candidates.values())}`",
          f"区域推断 {candidates['region:game']}", f"邻居传播 {candidates['prop:game']}",
          f"字符串线索 {candidates['str-game']}", f"实证实缺 {candidates['entry:no-loc'] + candidates['backtracer']}",
          f"`implemented = {len(entries)}`",
          f"`unknown = {unknowns:,}`", *excluded_totals, f"{games} 个游戏入口",
          f"库与编译器入口 {libraries} 条和 FDE 内切段 {resolved_splits} 条",
          f"{audit194} 条 `L6-audit194-g1..g6`", f"{unknown_b} 条 `L6-unknown-b-*`",
          f"{unknown_c} 条 `L6-unknown-c-*`", f"{v2_in} 条 `L6-v2-*`", f"{v3_in:,} 条 `L6-v3-*`",
          f"{m6} 条 `L6-m6-*`", f"{reviewed} 条 `L6-review-*`", f"{sites} 条 `L6-sites-*`", f"其余 {old_libs} + {splits}")
    entry_subs = Counter(r["sub"] for r in entries if r["layer"] == "L6-entry")
    check(modules, "| 零锚函数簇",
          f"{sum(entry_subs.values())} 条 `L6-entry`", f"{entry_subs['entry:no-loc']} 条 `entry:no-loc`",
          f"入口表登记 {len(rows('global_triage_entries'))} 项",
          f"`implemented = {len(entries)}`", f"`real-missing = {sum(candidates.values())}`",
          f"`unknown = {unknowns:,}`", *excluded_totals,
          f"{candidates['prop:game']} 条 `L4-prop`", f"{candidates['region:game']} 条 `L5-region`",
          f"{audit194} 条 `L6-audit194-g1..g6`", f"{unknown_b} 条 `L6-unknown-b-*`",
          f"{unknown_c} 条 `L6-unknown-c-*`", f"{v2_in} 条 `L6-v2-*`", f"{v3_in:,} 条 `L6-v3-*`",
          f"{m6} 条 `L6-m6-*`", f"{reviewed} 条 `L6-review-*`", f"{sites} 条 `L6-sites-*`",
          f"`{libraries} confirmed-std-or-3p`", f"`{resolved_splits} confirmed-fde-split`")
    check(status, "Linux 全局表的", f"`implemented = {len(entries)}`", f"{m} 条 F1",
          f"{by_sub['entry:no-loc']} 个 `entry:no-loc`", f"{by_sub['entry:split-loc']} 个 `entry:split-loc`",
          f"{by_sub['closure:recovered']} 个 `closure:recovered`")
    check(status, "〔观测〕全局表中 `unknown =", f"`unknown = {unknowns:,}`",
          f"{layers['L5-region']:,} 条 `L5-region`", f"{layers['L4-prop']:,} 条 `L4-prop`")
    check(status, "| 函数身份归属 |", f"{n} 个有项目行号归属",
          f"{by_sub['entry:no-loc'] + by_sub['entry:split-loc']} 个独立实现入口",
          f"{len(linux):,} 个 `.text` 起点", f"{excluded} 条排除项")
    check(readme, "| **Unattributed entries**", f"{len(entries)} implemented entries",
          f"({m} + {by_sub['entry:no-loc']} + {by_sub['entry:split-loc']} + {by_sub['closure:recovered']})",
          f"`unknown = {unknowns:,}`", *excluded_totals,
          f"{len(archive)} historical candidates",
          f"{games} game functions, {libraries} library or compiler entries, and {resolved_splits} internal splits",
          f"{audit194} via `L6-audit194-g1..g6`",
          f"{unknown_b} via `L6-unknown-b-*`", f"{unknown_c} via `L6-unknown-c-*`",
          f"{v2_in} via `L6-v2-*`", f"{v3_in:,} via `L6-v3-*`", f"{m6} via `L6-m6-*`",
          f"{reviewed} via `L6-review-*`", f"{sites} via `L6-sites-*`",
          f"{layers['L5-region']:,} entries from code regions", f"{layers['L4-prop']:,} from call relationships",
          f"{sum(candidates.values())} " + ("candidate" if sum(candidates.values()) == 1 else "candidates"), f"{x} no-Location source groups",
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
