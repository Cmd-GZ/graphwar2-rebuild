#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""merge_check.py —— 合并前的一条命令（AGENTS.md「合并纪律 A」的机器版）。

起因：3b 要求合并前**先读报告的 §遗留 / §建议**，可这条纪律靠人记，已经栽过两次。
第二次的代价是第七轮 §2 的标题「画面上什么都没变」，合完才发现。
⇒ 把「读遗留清单 / 核范围 / 查污染 / 四件套」压成一条命令：
缺节、碰禁区、二进制、dispatch 带进 master 都直接非 0 —— 不跑完就不许合。

    python3 re/tools/merge_check.py --cg origin/gemini               # 默认：< 5 s，不跑测试
    python3 re/tools/merge_check.py --cg origin/gemini --run-tests --snapshot "$R"  # 再跑四件套
    python3 re/tools/merge_check.py --branch gemini                  # 没有远端时用本地分支
    python3 re/tools/merge_check.py --self-test                  # 自测大文件三档（造假分支，不碰真仓库）
    python3 re/tools/merge_check.py --cg origin/gemini --allow-large 'fixtures/foo.tsv=任务书 §5 的真值表'

退出码 0 表示所选范围内未发现阻断项，1 表示有阻断项，2 表示用法或环境错误。
静态检查、选择部分驱动或忽略测试时，须另记未执行范围。

判断依据（全部来自分支上的真实数据，不采信报告自述）：

* A 报告体检：分支上**最新**的 ``dispatch/reports/*.md``（文件名日期 + 提交时间排序），
  全文打印「遗留 / 建议」两节；**缺节 = 阻断**（AGENTS 3b）。顺带把作者自曝的
  「退化了 / 没有了 / 画面上没变」这类句子单独列出来。
* B 范围核对：``merge-base..CG`` 的真实 diff，按目录分组，对照禁区
  （``src/lib.rs``、``src/game.rs``、``client/src/**``）。禁区文件要么在报告里被
  「声明 / 允许 / 放行」过，要么 ``--allow <path>`` 显式放行 —— 否则阻断。
  （不从任务书的允许清单反推：那样会把「`src/**` 注释里的…」也算成放行，禁区就废了。）
* C 污染检查：**大文件分三档**（任务书 68 §0-A，见下）、二进制扩展名、git 自己判定的
  二进制、``dispatch/`` 会不会被带进 master（会 = 阻断，除非 ``--allow-dispatch`` 承认会用路径剔除）。
  三档是**分开的**，不是"全都放宽"：

  | 档 | 范围 | 上限 | 处置 |
  |---|---|---|---|
  | ① 代码/文档 | `src/ client/ docs/ tools/ tests/ examples/` + 根目录杂项 | **100 KB 卡死** | 不放宽（`--allow-large` 无效） |
  | ② 文本真值表 | `fixtures/` 下的 tsv/jsonl/md/txt/json/csv | 默认 **8 MB** | 超了要 `--allow-large 'PATTERN=理由'`，理由逐条登记 |
  | ③ 二进制/压缩 | 扩展名或 git 判定的二进制 | **任何大小都拦** | 不放宽（`--allow-large` 无效） |
* D 四件套：``cargo test --offline`` / ``coverage_matrix --check`` / ``check_doc_refs`` /
  三条轴护栏。实跑需在目标提交的干净工作树，报告和输出可放 .agent-work/。
  只有 ``--run-tests`` 才跑，默认只打印命令；红 = 阻断。

静态检查只读。实跑会写入 Cargo 目标目录和回放输出目录，自测使用临时仓库。
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# ---------------------------------------------------------------- 颜色 / 打印

RED = "\033[1;31m"
YEL = "\033[1;33m"
GRN = "\033[1;32m"
DIM = "\033[2m"
BOLD = "\033[1m"
OFF = "\033[0m"

_COLOR = False


def paint(text, *codes):
    """给一段文字上色；不支持颜色时原样返回（CI / 重定向到文件时不该有转义符）。"""
    if not _COLOR:
        return text
    return "".join(codes) + text + OFF


def head(title, subtitle=""):
    print()
    line = "【%s】" % title
    print(paint(line + (" " + subtitle if subtitle else ""), BOLD))


def bullet(text, mark=""):
    print("  " + (mark + " " if mark else "") + text)


# ---------------------------------------------------------------- git 封装

class EnvError(Exception):
    """环境/用法错误 —— 退出码 2，不当作"合并阻断"。"""


def git(repo, *args, check=True):
    p = subprocess.run(
        ["git", "-C", str(repo)] + list(args),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if check and p.returncode != 0:
        raise EnvError("git %s 失败：%s" % (" ".join(args), (p.stderr or "").strip()))
    return p


def git_bytes(repo, *args, check=True):
    """Run git and return raw stdout/stderr bytes (required for `-z` NUL-delimited records)."""
    p = subprocess.run(
        ["git", "-C", str(repo)] + list(args),
        capture_output=True,
    )
    if check and p.returncode != 0:
        err = (p.stderr or b"").decode("utf-8", errors="replace").strip()
        raise EnvError("git %s 失败：%s" % (" ".join(args), err))
    return p


def find_repo(start):
    p = subprocess.run(
        ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if p.returncode != 0:
        return None
    return Path(p.stdout.strip())


def resolve_ref(repo, name):
    """解析成一个能用的 ref；``--cg origin/gemini`` 在无远端的仓库里退化成 ``gemini``。"""
    cands = [name]
    if name.startswith("origin/"):
        cands.append(name[len("origin/"):])
    for c in cands:
        if git(repo, "rev-parse", "--verify", "--quiet", c + "^{commit}", check=False).returncode == 0:
            return c
    return None


def pick_base(repo, wanted):
    if wanted:
        ref = resolve_ref(repo, wanted)
        if not ref:
            raise EnvError("基线分支解析不到：%s（用 --base 指定）" % wanted)
        return ref
    for cand in ("origin/master", "master", "main"):
        ref = resolve_ref(repo, cand)
        if ref:
            return ref
    raise EnvError("找不到基线分支（origin/master / master / main）；用 --base 指定")


# ---------------------------------------------------------------- A. 报告体检

HEAD_RE = re.compile(r"^(#{1,6})\s+(\S.*?)\s*$")
# 「遗留 / 未做 / 诚实清单」都算遗留节；「建议 / 下一步」都算建议节。容忍两种写法并存。
LEFT_RE = re.compile(
    r"(遗留|未做|诚实清单|待办|未完成|leftover|remaining|open\s+issues?"
    r"|known\s+(issues?|gaps?)|todo)", re.I)
NEXT_RE = re.compile(
    r"(建议|下一步|后续|next\s+steps?|recommend|follow[-\s]?ups?)", re.I)

# 作者自曝：退化 / 丢失 / 画面上没变。第二组是刚栽过的那类（第七轮 §2）。
SELF_RE = re.compile(
    r"(退化|回退|丢失|丢了|没有了|不复现"           # 退化 / 丢失
    r"|什么都没变|没变化|没有任何变化|看不出|看不到"  # 画面上没变
    r"|失效|没生效|不生效|未生效|无效)")


def latest_report(repo, cg, reports_dir):
    """分支上最新的一份报告：先看文件名日期，再看最后一次提交时间。"""
    raw = git_bytes(
        repo, "-c", "core.quotePath=false",
        "ls-tree", "-r", "--name-only", "-z", cg, "--", reports_dir,
    ).stdout
    files = [b.decode("utf-8", errors="replace") for b in raw.split(b"\x00") if b]
    files = [p for p in files if p.endswith(".md")]
    if not files:
        return None, []
    rows = []
    for p in files:
        r = git(repo, "--literal-pathspecs", "log", "-1", "--format=%ct", cg, "--", p, check=False)
        ctime = int(r.stdout.strip() or 0)
        m = re.search(r"(\d{4})-(\d{2})-(\d{2})", p)
        fdate = (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else (0, 0, 0)
        rows.append((fdate, ctime, p))
    rows.sort()
    return rows[-1][2], rows


def find_sections(lines):
    """把 markdown 切成 (标题, 起, 止)，只留标题命中「遗留 / 建议」的。"""
    heads = []
    for i, ln in enumerate(lines):
        m = HEAD_RE.match(ln)
        if m:
            heads.append((len(m.group(1)), m.group(2).strip(), i))
    secs = []
    for k, (lvl, title, i) in enumerate(heads):
        end = len(lines)
        for lvl2, _t2, j in heads[k + 1:]:
            if lvl2 <= lvl:
                end = j
                break
        groups = []
        if LEFT_RE.search(title):
            groups.append("leftover")
        if NEXT_RE.search(title):
            groups.append("next")
        if groups:
            secs.append({"groups": groups, "title": title, "start": i, "end": end})
    return secs


def print_section(lines, sec):
    body = lines[sec["start"]:sec["end"]]
    while body and not body[-1].strip():
        body.pop()
    print(paint("  ──── %s " % sec["title"], DIM))
    for ln in body:
        print(ln)
    print()


def scan_self_disclosure(lines):
    hits = []
    for i, ln in enumerate(lines, 1):
        if SELF_RE.search(ln):
            hits.append((i, ln.rstrip()))
    return hits


def _check_report_sections(lines):
    """按 AGENTS 3b 检查报告里有没有 §遗留/未做 与 §建议/下一步 两节（--report-md 用）。"""
    secs = find_sections(lines)
    missing = []
    for key, label in (("leftover", "§遗留"), ("next", "§建议")):
        found = [s for s in secs if key in s["groups"]]
        if found:
            print_section(lines, found[0])
        else:
            missing.append(label)
    if missing:
        print(paint("  ❗ 报告缺 %s —— 按 AGENTS 3b 不许合" % "、".join(missing), RED))
    return missing


def section_a(repo, cg, args, report_lines_out):
    """返回 (报告路径, 缺节列表, 自曝句列表)。report_lines_out 供 B 判「报告里声明过」。"""
    path, rows = latest_report(repo, cg, args.reports_dir)
    if not path:
        head("A", "报告体检")
        print(paint("  ❗ 分支上没有 %s/*.md —— 按 AGENTS 3b 不许合" % args.reports_dir, RED))
        return None, ["报告"], []
    text = git(repo, "show", "%s:%s" % (cg, path)).stdout
    lines = text.splitlines()
    report_lines_out.extend(lines)

    secs = find_sections(lines)
    found = {g: [s for s in secs if g in s["groups"]] for g in ("leftover", "next")}

    head("A", "报告体检 —— %s（%d 行，分支上共 %d 份）" % (path, len(lines), len(rows)))

    for key in ("leftover", "next"):
        for sec in found[key]:
            print_section(lines, sec)

    missing = [label for key, label in (("leftover", "§遗留"), ("next", "§建议"))
               if not found[key]]
    if missing:
        print(paint("  ❗ 报告缺 §遗留/§建议 —— 按 AGENTS 3b 不许合", RED))
        bullet(paint("缺：%s（标题里要出现「遗留/未做/诚实清单」与「建议/下一步」）"
                     % "、".join(missing), RED))

    hits = scan_self_disclosure(lines)
    if hits:
        bullet(paint("自曝句 %d 行（作者自己写的退化/没变）—— 这些必须先读：" % len(hits), YEL))
        for i, ln in hits[:12]:
            print("    L%-4d %s" % (i, ln if len(ln) <= 150 else ln[:147] + "..."))
        if len(hits) > 12:
            print("    …… 还有 %d 行（自己 grep 一下）" % (len(hits) - 12))
    else:
        bullet("自曝句：无（不代表没问题，只是没自曝）")
    return path, missing, hits


# ---------------------------------------------------------------- B. 范围核对

FORBIDDEN = [
    (re.compile(r"^src/lib\.rs$"), "装配入口，只有协调者能改"),
    (re.compile(r"^src/game\.rs$"), "核心拟合逻辑"),
    (re.compile(r"^client/src/"), "客户端逻辑"),
]
DISPATCH = "dispatch/"

# 禁区放行只有两条路，**都要留痕**：
#   ① ``--allow <path>``：本次运行的显式承认；
#   ② 报告里写「声明 / 允许 / 放行 + 该路径」：作者自己登记过（本仓库的既有做法）。
# 故意**不从**任务书的「可以改的文件」反推：实测那样会把 `src/**` 这种写法也算成
# 放行（07 号的清单写的是「`src/**` 注释里的 docs/16 §NN」），禁区就形同虚设。
DECL_RE = re.compile(r"(声明|允许|放行|已批准)")


def is_allowed(path, allow, report_lines):
    for a in allow:
        if path == a or fnmatch.fnmatch(path, a) or path.startswith(a.rstrip("/") + "/"):
            return "--allow %s" % a
    for ln in report_lines:
        if path in ln and DECL_RE.search(ln):
            return "报告里声明过"
    return None


def parse_name_status_z(raw):
    """Parse NUL-delimited `git diff --name-status -z` bytes into `(status, path, old_path)`.

    - For `R*` (rename) and `C*` (copy), Git emits `<status>\\0<old>\\0<new>\\0`; we return
      `(status, new_path, old_path)`.
    - For single-path statuses (`A`, `M`, `D`, `T`, `U`, ...), Git emits `<status>\\0<path>\\0`;
      we return `(status, path, None)`.
    """
    if not raw:
        return []
    tokens = raw.split(b"\x00")
    if tokens and tokens[-1] == b"":
        tokens.pop()
    rows = []
    i = 0
    n = len(tokens)
    while i < n:
        st = tokens[i].decode("utf-8", errors="replace")
        i += 1
        if not st:
            continue
        if st[:1] in ("R", "C"):
            if i + 1 >= n:
                raise EnvError("git diff --name-status -z 记录截断（status=%s）" % st)
            old_p = tokens[i].decode("utf-8", errors="replace")
            new_p = tokens[i + 1].decode("utf-8", errors="replace")
            i += 2
            rows.append((st, new_p, old_p))
        else:
            if i >= n:
                raise EnvError("git diff --name-status -z 记录截断（status=%s）" % st)
            p = tokens[i].decode("utf-8", errors="replace")
            i += 1
            rows.append((st, p, None))
    return rows


def changed_files(repo, mb, cg):
    p = git_bytes(
        repo, "-c", "core.quotePath=false",
        "diff", "--name-status", "-M", "--no-color", "-z", mb, cg, "--",
    )
    return parse_name_status_z(p.stdout)


def affected_paths_for_row(st, path, old_path):
    """Return `[(affected_path, status_label), ...]` that protected-path policy must check.

    - Rename (`R*`): check BOTH `old_path` (moved out) and `path` (moved in).
    - Copy (`C*`): check ONLY `path` (destination); untouched `old_path` is not deleted/modified.
    - Other statuses (`A`, `M`, `D`, `T`, ...): check `path`.
    """
    if st[:1] == "R" and old_path:
        if old_path == path:
            return [(path, st)]
        return [
            (old_path, "%s 源路径→%s" % (st, path)),
            (path, "%s 目标路径←%s" % (st, old_path)),
        ]
    return [(path, st)]


def collect_forbidden_hits(rows, allow, report_lines):
    """Collect protected-path hits `(path, why, allowed_reason_or_none, status_label)`."""
    hits = []
    for st, p, old in rows:
        for target_path, st_label in affected_paths_for_row(st, p, old):
            for rx, why in FORBIDDEN:
                if not rx.search(target_path):
                    continue
                # 目录级禁区（client/src/**）按文件逐个判，方便精确声明
                hits.append((target_path, why, is_allowed(target_path, allow, report_lines), st_label))
                break
    return hits


GROUP_ORDER = ["src", "client", "docs", "fixtures", "tools", "tests", "examples",
               "dispatch"]


def group_of(path):
    parts = path.split("/")
    return parts[0] if len(parts) > 1 else "(根)"


def section_b(repo, mb, cg, args, report_lines, state):
    rows = changed_files(repo, mb, cg)
    head("B", "范围核对 —— %d 个文件（merge-base %s）" % (len(rows), mb[:8]))
    if not rows:
        bullet(paint("diff 为空：这个分支没有要合的东西", DIM))
        return []

    # 按目录分组，一行一组
    order = GROUP_ORDER + sorted({group_of(p) for _s, p, _o in rows} - set(GROUP_ORDER))
    counts = {}
    for st, p, _o in rows:
        g = group_of(p)
        c = counts.setdefault(g, {"A": 0, "M": 0, "D": 0, "R": 0, "C": 0, "other": 0})
        key = st[:1]
        c[key if key in ("A", "M", "D", "R", "C") else "other"] += 1
    for g in order:
        if g not in counts:
            continue
        c = counts[g]
        bits = ["%s %d" % ({"A": "新增", "M": "改", "D": "删", "R": "改名",
                            "C": "复制", "other": "其它"}[k], v)
                for k, v in c.items() if v]
        print("  %-10s %3d 个（%s）" % (g + "/", sum(c.values()), " / ".join(bits)))
        if args.verbose:
            for st, p, old in rows:
                if group_of(p) == g:
                    print(paint("      %-3s %s%s" % (st, p, "  ← " + old if old else ""), DIM))

    # 禁区（对改名同时检查旧路径与新路径；复制仅检查目标路径，不误报未改动源路径）
    blockers = []
    hits = collect_forbidden_hits(rows, args.allow, report_lines)
    if hits:
        print()
        for p, why, how, st in hits:
            if how:
                bullet(paint("已声明，放行：%s（%s；%s）" % (p, why, how), GRN))
            else:
                bullet(paint("❌ 禁区：%s（%s；%s）—— 没声明就退回" % (p, why, st), RED))
                bullet(paint("   要放行：报告里写一句「声明：%s」或 --allow %s" % (p, p), DIM))
                blockers.append("禁区 %s" % p)
    else:
        bullet("禁区（src/lib.rs / src/game.rs / client/src/**）：未碰")
    state["blockers"] += blockers
    return rows


# ---------------------------------------------------------------- C. 污染检查

BIN_EXT = {".so", ".pck", ".png", ".ttf", ".dll", ".dylib", ".exe", ".o", ".a",
           ".zip", ".gz", ".jpg", ".jpeg", ".ogg", ".wav", ".pkl", ".glb", ".bin"}

# 三档（任务书 68 §0-A）。**分档不是放开**：①③ 两档一个字节都没松。
MAX_KB = 100                     # ① 代码/文档：卡死，--allow-large 无效
FIXTURE_TEXT_MAX_KB = 8 * 1024   # ② fixtures 下的文本真值表：默认 8 MB
FIXTURE_TEXT_EXT = {".tsv", ".jsonl", ".md", ".txt", ".json", ".csv"}
TIER_CODE = "code"               # ① 代码/文档
TIER_FIXTURE = "fixture-text"    # ② 文本真值表
TIER_BINARY = "binary"           # ③ 二进制/压缩产物（任何大小都拦）
TIER_CAP = {TIER_CODE: MAX_KB * 1024, TIER_FIXTURE: FIXTURE_TEXT_MAX_KB * 1024}
TIER_NAME = {TIER_CODE: "① 代码/文档 ≤ %d KB" % MAX_KB,
             TIER_FIXTURE: "② fixtures 文本真值表 ≤ %d MB" % (FIXTURE_TEXT_MAX_KB // 1024),
             TIER_BINARY: "③ 二进制（任何大小都拦）"}


def classify_tier(path):
    """按**路径与扩展名**判档（不读内容），决定这道闸用哪个阈值。

    默认档是 ①（含根目录杂项）：宁可拦错，不可漏放。只有 ``fixtures/`` 下的
    文本真值表进 ②；扩展名像二进制的进 ③，与大小无关。
    """
    if os.path.splitext(path)[1].lower() in BIN_EXT:
        return TIER_BINARY
    if (path.startswith("re/fixtures/") or path.startswith("fixtures/")) and os.path.splitext(path)[1].lower() in FIXTURE_TEXT_EXT:
        return TIER_FIXTURE
    return TIER_CODE


def parse_allow_large(raw_items):
    """``--allow-large`` 的写法是 ``PATTERN`` 或 ``PATTERN=理由``（可重复）。

    理由**不是装饰**：放行条目会在结论里逐条打印，合并提交要照抄。
    """
    out = []
    for item in raw_items or ():
        pat, _sep, reason = item.partition("=")
        pat = pat.strip()
        if pat:
            out.append((pat, reason.strip()))
    return out


def match_allow_large(path, patterns):
    """返回命中的 ``(pattern, reason)``；没命中返回 None。语义同 ``--allow``：同名 / glob / 目录前缀。"""
    for pat, reason in patterns:
        if path == pat or fnmatch.fnmatch(path, pat) or path.startswith(pat.rstrip("/") + "/"):
            return pat, reason
    return None


def parse_ls_tree_l_z(raw):
    """Parse NUL-delimited `git ls-tree -r -l -z` bytes into `{path: size_bytes}`."""
    sizes = {}
    if not raw:
        return sizes
    for rec in raw.split(b"\x00"):
        if not rec:
            continue
        meta_b, sep, path_b = rec.partition(b"\t")
        if not sep:
            continue
        f = meta_b.split()
        if len(f) >= 4 and f[3].isdigit():
            sizes[path_b.decode("utf-8", errors="replace")] = int(f[3])
    return sizes


def blob_sizes(repo, ref):
    raw = git_bytes(
        repo, "-c", "core.quotePath=false", "ls-tree", "-r", "-l", "-z", ref,
    ).stdout
    return parse_ls_tree_l_z(raw)


def parse_numstat_binary_z(raw):
    """Parse NUL-delimited `git diff --numstat -z` bytes and return binary paths.

    Normal record: `<added>\\t<deleted>\\t<path>\\0` (path may contain tabs/newlines/UTF-8).
    Rename/copy record: `<added>\\t<deleted>\\t\\0<old_path>\\0<new_path>\\0`.
    """
    out = set()
    if not raw:
        return out
    tokens = raw.split(b"\x00")
    if tokens and tokens[-1] == b"":
        tokens.pop()
    i = 0
    n = len(tokens)
    while i < n:
        rec = tokens[i]
        i += 1
        if not rec:
            continue
        parts = rec.split(b"\t", 2)
        if len(parts) != 3:
            continue
        added_b, deleted_b, path_b = parts
        if path_b == b"":
            if i + 1 >= n:
                raise EnvError("git diff --numstat -z 记录截断")
            _old_b = tokens[i]
            new_b = tokens[i + 1]
            i += 2
            target_path = new_b.decode("utf-8", errors="replace")
        else:
            target_path = path_b.decode("utf-8", errors="replace")
        if added_b == b"-" and deleted_b == b"-":
            out.add(target_path)
    return out


def git_binary_paths(repo, mb, cg):
    raw = git_bytes(
        repo, "-c", "core.quotePath=false",
        "diff", "--numstat", "-M", "-z", mb, cg, "--",
    ).stdout
    return parse_numstat_binary_z(raw)


def _fmt_kb(size):
    return "%.0f KB" % (size / 1024.0) if size < 1024 * 1024 else "%.1f MB" % (size / (1024.0 ** 2))


def section_c(repo, mb, cg, rows, args, state):
    head("C", "污染检查（大文件三档 / 二进制 / dispatch）")
    added = [
        p for st, p, old in rows
        if st[:1] in ("A", "C")
        or (st[:1] == "R" and old and classify_tier(old) != classify_tier(p))
    ]
    sizes = blob_sizes(repo, cg)
    allow_large = parse_allow_large(args.allow_large)

    bin_git = git_binary_paths(repo, mb, cg)
    bin_ext = [p for _st, p, _o in rows
               if os.path.splitext(p)[1].lower() in BIN_EXT]
    bin_all = sorted(set(bin_git) | set(bin_ext))

    # ---- 逐文件判档：超限的进 over[]，② 档被 --allow-large 接住的进 allowed[]
    over = {TIER_CODE: [], TIER_FIXTURE: []}
    within = []      # ② 档内但 > 100 KB（提示用：这些以前要人肉放行）
    allowed = []     # (path, size, pattern, reason)
    ignored = []     # (path, tier, pattern)：--allow-large 打到 ①/③ 档上，本闸不认
    for p in added:
        size = sizes.get(p, 0)
        tier = classify_tier(p)
        if tier == TIER_BINARY:
            continue                      # 交给下面的二进制闸（按扩展名/内容，不看大小）
        cap = TIER_CAP[tier]
        if size <= cap:
            if tier == TIER_FIXTURE and size > MAX_KB * 1024:
                within.append((p, size))
            continue
        hit = match_allow_large(p, allow_large)
        if tier == TIER_FIXTURE and hit:
            allowed.append((p, size, hit[0], hit[1]))
        else:
            over[tier].append((p, size))
            if hit:
                ignored.append((p, tier, hit[0]))
    for p in bin_all:                     # 二进制：--allow-large 一律不认
        hit = match_allow_large(p, allow_large)
        if hit:
            ignored.append((p, TIER_BINARY, hit[0]))

    # ---- ① 代码/文档
    code_big = sorted(over[TIER_CODE], key=lambda x: -x[1])
    if code_big:
        bullets = "，".join("%s %s" % (p, _fmt_kb(s)) for p, s in code_big[:5])
        bullet(paint("❌ %s：%d 个超限（%s）—— 这一档**不放宽**，超了就得搬到 fixtures/ 或删"
                     % (TIER_NAME[TIER_CODE], len(code_big), bullets), RED))
        state["blockers"] += ["大文件(①代码/文档) %s" % p for p, _s in code_big]
    else:
        bullet("%s：无超限" % TIER_NAME[TIER_CODE])

    # ---- ② fixtures 文本真值表
    fix_big = sorted(over[TIER_FIXTURE], key=lambda x: -x[1])
    if fix_big:
        bullet(paint("❌ %s：%d 个超 %d MB（%s）—— 要 --allow-large 'PATTERN=理由' 显式放行"
                     % (TIER_NAME[TIER_FIXTURE], len(fix_big), FIXTURE_TEXT_MAX_KB // 1024,
                        "，".join("%s %s" % (p, _fmt_kb(s)) for p, s in fix_big[:5])), RED))
        state["blockers"] += ["大文件(②fixtures>8MB) %s" % p for p, _s in fix_big]
    if allowed:
        bullet("%s：%d 个超 %d MB，已用 --allow-large 放行（理由见下）"
               % (TIER_NAME[TIER_FIXTURE], len(allowed), FIXTURE_TEXT_MAX_KB // 1024))
    if within:
        bullet("%s：%d 个在 %d KB..%d MB 之间，档内放行（最大 %s）"
               % (TIER_NAME[TIER_FIXTURE], len(within), MAX_KB, FIXTURE_TEXT_MAX_KB // 1024,
                  _fmt_kb(max(s for _p, s in within))))
    if not (fix_big or allowed or within):
        bullet("%s：无超限" % TIER_NAME[TIER_FIXTURE])

    # ---- ③ 二进制
    bullet("%s：%s" % (TIER_NAME[TIER_BINARY],
                       paint("❌ " + "，".join(bin_all[:8]), RED) if bin_all else "无"))
    if bin_all:
        state["blockers"] += ["二进制 %s" % p for p in bin_all[:8]]

    # ---- --allow-large 登记：接住的逐条打印，打错档的明确说无效
    if allowed:
        state["large_allowed"] = allowed
        print(paint("  ── ② 档放行登记（--allow-large）──", DIM))
        for p, size, pat, reason in allowed:
            print("     %s %s > %d MB  ←  --allow-large %s；理由：%s" % (
                paint("✅", GRN), p, FIXTURE_TEXT_MAX_KB // 1024, pat,
                reason or paint("未写（建议写成 'PATTERN=理由'，合并提交要登记）", YEL)))
    for p, tier, pat in ignored:
        bullet(paint("⚠️ --allow-large %s 对 %s 无效（%s 是硬闸；三档里只有 ② 档收 --allow-large）"
                     "—— %s 仍然阻断" % (pat, p, TIER_NAME[tier], p), YEL))
    for pat, reason in allow_large:
        if not reason:
            bullet(paint("⚠️ --allow-large '%s' 没写理由 —— 输出和合并提交都登记不了原因" % pat, YEL))
        if not any(pat == a[2] for a in allowed) and not any(pat == i[2] for i in ignored):
            bullet(paint("（--allow-large '%s' 本次没命中任何文件）" % pat, DIM))

    disp = [p for st, p, _o in rows if p.startswith(DISPATCH)]
    if disp:
        if args.allow_dispatch:
            bullet(paint("dispatch/ %d 个会随合并进 master —— 已用 --allow-dispatch 承认，合并时"
                         "必须剔除" % len(disp), YEL))
        else:
            bullet(paint("❌ dispatch/ %d 个会随合并进 master —— 现在合就污染（AGENTS A5）"
                         % len(disp), RED))
            state["blockers"].append("dispatch 进 master")
        print(paint("      剔除办法：git merge --no-commit %s && git rm -r -q --cached dispatch"
                    " && rm -rf dispatch && git commit" % cg, DIM))
    else:
        bullet("dispatch/ 不会进 master")


# ---------------------------------------------------------------- D. 四件套

def run(cmd, cwd, label):
    t0 = time.time()
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p, time.time() - t0, label


def summarize_cargo(p):
    counts = re.findall(
        r"^test result: (?:ok|FAILED)\. (\d+) passed; (\d+) failed; (\d+) ignored;",
        p.stdout, re.M,
    )
    return tuple(sum(int(row[i]) for row in counts) for i in range(3))


def _disp(cmd, py, outdir):
    """只打印时用：解释器写成 python3，临时目录写成 $OUT（别把随机 tmp 路径当文档）。"""
    out = []
    for c in cmd:
        if py and c == py:
            c = "python3"
        if outdir and c.startswith(outdir):
            c = "$OUT" + c[len(outdir):]
        out.append(c)
    return " ".join(out)


def _pick_denom_py(repo, py):
    """挑一个**能 import capstone** 的解释器给分母外台账闸用（T137）。

    为什么不能直接用 `py`：`merge_check.py` 常被 `python3` 调用，而本机 `python3` **没有** capstone
    （capstone/unicorn 装在 `.reference/venv`）。AGENTS §0 记录的通用写法就是
    `PY=$WT/.reference/venv/bin/python`。挑不到就退回 `py`（闸会用 rc≠0 明说缺依赖，不静默跳过）。
    """
    cand = os.path.join(str(repo), ".reference", "venv", "bin", "python")
    if os.path.exists(cand):
        try:
            p = subprocess.run([cand, "-c", "import capstone"], capture_output=True, timeout=60)
            if p.returncode == 0:
                return cand
        except (OSError, subprocess.SubprocessError):
            pass
    return py


def _require_checkout(repo, cg, action):
    """Check both sides of a run against the commit read by A–C."""
    actual = git(repo, "rev-parse", "--verify", "HEAD^{commit}").stdout.strip()
    if actual != cg:
        raise EnvError(f"{action}：--repo 的 HEAD {actual} 与目标 {cg} 不同")
    # Ignore local reference inputs and avoid refreshing the index.
    entries = git_bytes(repo, "ls-files", "-v", "-z").stdout.split(b"\0")
    if any(entry[:1].islower() or entry.startswith(b"S ") for entry in entries):
        raise EnvError(f"{action}：索引含 assume-unchanged 或 skip-worktree，无法核对工作树")
    if git_bytes(repo, "--no-optional-locks", "status", "--porcelain", "-z",
                 "--untracked-files=no", "--ignore-submodules=none").stdout:
        raise EnvError(f"{action}：暂存区或工作树有改动")
    if git_bytes(repo, "ls-files", "--others", "-z", "--exclude-standard", "--",
                 ".", ":(exclude).codex-attachments/**").stdout:
        raise EnvError(f"{action}：有未跟踪文件，报告和输出请放在仓库外或 .agent-work/")


def section_d(repo, mb, cg, args, state):
    head("D", "四件套" + ("" if args.run_tests else "（未跑；加 --run-tests 才跑）"))
    if args.run_tests:
        _require_checkout(repo, cg, "D 未运行")
        snapshot = (repo / args.snapshot).resolve()
        if not snapshot.is_dir():
            raise EnvError("D 未运行：--snapshot 目录不存在")
        parent = (repo / args.workdir if args.workdir else Path(tempfile.gettempdir())).resolve()
        if parent.is_relative_to(snapshot):
            raise EnvError("D 未运行：--workdir 不得写入回放快照")
        bullet(f"实测目录 {repo}，目标提交 {cg}")
    py = sys.executable or "python3"
    outdir = "$OUT"
    if args.run_tests:
        outdir = str(repo / args.workdir) if args.workdir else tempfile.mkdtemp(prefix="mergecheck-")
        os.makedirs(outdir, exist_ok=True)

    guard_cmds = []
    for ax in args.axes:
        json_p = os.path.join(outdir, "%s.jsonl" % ax)
        queues_p = os.path.join(outdir, "%s.queues" % ax)
        if args.run_tests and any(os.path.lexists(p) for p in (json_p, queues_p)):
            raise EnvError(f"D 未运行：{ax} 的输出已存在，请换用新目录")
        policy = "default" if ax in ("fire", "batch") else "strict"
        if ax == "batch_conv":
            # 收敛层是**另一个 example**（`batch_conv`），不是 `replay_attrib --drive conv`：
            # 后者实测 605/947，与 guardrails.json 登记的 637/1075 根本不是一条轴（2026-11-09 实测）。
            replay = ["cargo", "run", "--release", "--offline", "-q", "--example", "batch_conv",
                      "--", "--dir", args.snapshot or "<快照>", "--drive", "batch",
                      "--policy", policy, "--json", json_p]
        else:
            replay = ["cargo", "run", "--release", "--offline", "-q", "--example", "replay_attrib",
                      "--", "--dir", args.snapshot or "<快照>", "--drive", ax,
                      "--policy", policy, "--json", json_p]
        # Both Rust drivers create both files exclusively when queues are requested.
        replay.extend(["--queues", queues_p])
        guard_cmds.append((
            "③ 护栏 %s" % ax,
            replay,
            [py, "re/tools/bit_exact_attrib.py", "--json", json_p,
             "--check-baseline", "--axis", ax,
             # 语料指纹必须一起比：语料变了，护栏数字全不可比（任务书 68 §0-B）
             "--snapshot", args.snapshot or "<快照>"],
        ))

    cmds = [
        ("① cargo test", ["cargo", "test", "--offline"], None),
        ("② coverage", [py, "re/tools/coverage_matrix.py", "--check"], None),
        ("② docrefs", [py, "re/tools/check_doc_refs.py"], None),
        # ③ 分母外台账（fixtures/denom_outside.tsv）的**只读新鲜度闸**（T137，lead 2026-11-29 授权接线）。
        #    为什么加：这份台账决定第四口径 `D_A` 的**分母**（527 + X），而它已经**连续两次静默过期**
        #    （T110 刷过一次；t113/t126 落码后又过期了）。靠"人记得重跑"证明不管用 ⇒ 机器抓。
        #    它只**重算 + 与已入库台账逐字节比**，不写任何文件（避免"合并检查顺手把台账刷了"这种假绿）；
        #    不一致时 rc=2 并**逐行点名**哪条地址的 verdict/ours_src 与重算不符。
        #    实测（T137，本机 7945HX）：**10.6–10.9 s**，连跑两次 stdout 逐字节相同（幂等）。
        #    ⚠️ 代价是设计意图：任何"让分母外某个函数从 real-missing 变 implemented"的分支都会被它挡住
        #    —— 修法是在**自己的分支**里重跑 `--denom-outside` 并提交台账（与 coverage_matrix.tsv /
        #    function_coverage.tsv 同纪律，见 AGENTS.md「合并纪律」A.0）。
        ("③ denomout", [_pick_denom_py(repo, py) if args.run_tests else py, "re/tools/global_triage.py",
                        "--denom-outside", "--check-ledger"], None),
        # ③ 函数级台账的自校验（C1/C2/C3：F1 里混着"未入 na 台账"的行、527 行缺台账行、
        #    F1 里混着宏族形态却没标 na ⇒ 任一非 0 就 rc=2）。
        #    加这一步的原因：2026-11-29 T127 发现 na 台账**只审过 F3 行**，于是 10 条 gdext 宏产物
        #    一直以 F1 计在分子里（招牌虚高）。t127 已把台账扩到全 527 行并加了闸，但那道闸
        #    **当时不在四件套里** ⇒ 谁重跑生成物才撞闸、合并流程发现不了。这一行就是补可达性。
        ("③ funccov", [py, "re/tools/function_coverage.py", "--check"], None),
    ]

    if not os.environ.get("CARGO_TARGET_DIR"):
        bullet(paint("CARGO_TARGET_DIR 未设 —— 多 worktree 共用 target 会串味（AGENTS 踩坑 2）", YEL))

    for label, cmd, _ in cmds:
        if not args.run_tests:
            print("  " + _disp(cmd, py, outdir))
            continue
        p, dt, _l = run(cmd, repo, label)
        ok = p.returncode == 0
        extra = ""
        if cmd[:2] == ["cargo", "test"]:
            for line in (p.stdout + "\n" + p.stderr).splitlines():
                if line.startswith("SKIP "):
                    ok = False
                    bullet(paint("未执行 " + line[5:], YEL))
                    state["blockers"].append("cargo test 缺少物证")
            passed, failed, ignored = summarize_cargo(p)
            ok = ok and passed > 0 and failed == 0
            extra = f" — {passed} passed / {failed} failed / {ignored} ignored"
            if not passed and not failed:
                extra += "（未见执行结果）"
        print("  %s %s%s（%.1f s）" % (
            paint("✅" if ok else "❌", GRN if ok else RED), label, extra, dt))
        if not ok:
            state["blockers"].append("%s 红" % label)
            for ln in (p.stdout or p.stderr).splitlines()[-12:]:
                print(paint("      " + ln, DIM))
            if "denomout" in label:
                # 这一闸红了**不是环境问题**，是"你的分支改了分母外实现/分类但没重跑台账"（T137）
                bullet(paint("修法：在**你自己的分支**里重跑并提交台账 —— "
                             "$PY re/tools/global_triage.py --denom-outside"
                             "（判据 re/fixtures/denom_refresh2_plan.txt §4；"
                             "台账是生成物，与 coverage_matrix.tsv / function_coverage.tsv 同纪律）", YEL))

    axes_ready = True
    for label, replay, check in guard_cmds:
        if not args.run_tests:
            print("  " + _disp(replay, py, outdir))
            print("  " + _disp(check, py, outdir))
            continue
        pr, dtr, _l = run(replay, repo, label)
        if pr.returncode != 0:
            print("  %s %s 回放失败（%.1f s）" % (paint("❌", RED), label, dtr))
            axes_ready = False
            state["blockers"].append("%s 回放失败" % label)
            continue
        pc, dtc, _l = run(check, repo, label)
        ok = pc.returncode == 0
        print("  %s %s 护栏（%.1f s）" % (paint("✅" if ok else "❌", GRN if ok else RED),
                                       label, dtr + dtc))
        if not ok:
            axes_ready = False
            state["blockers"].append("%s 护栏不一致" % label)
            for ln in (pc.stdout or pc.stderr).splitlines()[-10:]:
                print(paint("      " + ln, DIM))

    if len(args.axes) == 3 and axes_ready:
        axes = ("fire", "batch", "batch_conv")
        source = ["--check", "--snapshot", args.snapshot or "<快照>", "--json",
                  *(os.path.join(outdir, f"{ax}.jsonl") for ax in axes)]
        queues = ["--queues", *(os.path.join(outdir, f"{ax}.queues") for ax in axes)]
        for name, flags in (("removal_replays", []), ("replay_queue_trace", queues)):
            cmd = [py, f"re/tools/{name}.py", *source, *flags]
            if not args.run_tests:
                print("  " + _disp(cmd, py, outdir))
                continue
            p, elapsed, _ = run(cmd, repo, name)
            ok = p.returncode == 0
            bullet(f"{name} {'通过' if ok else '失败'}（{elapsed:.1f} s）")
            if not ok:
                state["blockers"].append(f"{name} 失败")
                for line in (p.stderr or p.stdout).splitlines()[-10:]:
                    print(paint("      " + line, DIM))
    if args.run_tests:
        _require_checkout(repo, cg, "D 结果作废")
    if len(args.axes) < 3:
        bullet(paint("仅选择护栏子集 " + ",".join(args.axes), YEL))


# ---------------------------------------------------------------- 自测（--self-test）

# 三档的验收不是"看代码"，是"造一个真会撞闸的分支，看退出码"。这些假分支只存在于
# 临时仓库里（不碰当前仓库、不碰 origin），所以 `--self-test` 任何机器上都能跑。

SELFTEST_REPORT = """# merge_check 自测夹具报告

## 遗留 / 未做

- 无。这是 `tools/merge_check.py --self-test` 在临时仓库里造的假报告，不是真实分支。

## 建议的下一步

- 无。
"""

# (分支名, 说明, {相对路径: KB}, 额外参数, 期望退出码, 输出里必须出现的子串)
SELFTEST_CASES = [
    ("big-tsv", "fixtures/ 下 9 MB 的 .tsv —— 超 ② 档 8 MB ⇒ 拦",
     {"fixtures/selftest-big.tsv": 9 * 1024}, [], 1,
     ["fixtures/selftest-big.tsv", "② fixtures"]),
    ("ok-tsv-2mb", "fixtures/ 下 2 MB 的 .tsv —— ② 档内 ⇒ 过（不再人肉放行）",
     {"fixtures/selftest-2mb.tsv": 2 * 1024}, [], 0, []),
    ("edge-tsv-8mb", "fixtures/ 下正好 8 MB 的 .tsv —— 等于上限不算超 ⇒ 过",
     {"fixtures/selftest-edge.tsv": 8 * 1024}, [], 0, []),
    ("big-md-docs", "docs/ 下 200 KB 的 .md —— ① 档 100 KB 卡死 ⇒ 拦",
     {"docs/selftest-big.md": 200}, [], 1,
     ["docs/selftest-big.md", "① 代码/文档"]),
    ("ok-md-fixtures", "fixtures/ 下 200 KB 的 .md —— ② 档 ⇒ 过",
     {"fixtures/selftest-big.md": 200}, [], 0, []),
    ("big-png-1kb", "fixtures/ 下 1 KB 的 .png —— ③ 档任何大小都拦 ⇒ 拦",
     {"fixtures/selftest-tiny.png": 1}, [], 1, ["fixtures/selftest-tiny.png"]),
    ("big-jsonl", "fixtures/ 下 9 MB 的 .jsonl —— 文本真值表也算 ② 档 ⇒ 拦",
     {"fixtures/selftest-big.jsonl": 9 * 1024}, [], 1, ["fixtures/selftest-big.jsonl"]),
    ("allow-tsv", "9 MB .tsv + --allow-large 'PATTERN=理由' ⇒ 放行，理由逐条登记",
     {"fixtures/selftest-big.tsv": 9 * 1024},
     ["--allow-large", "fixtures/selftest-big.tsv=selftest：合成真值表，验证放行路径"],
     0, ["放行登记", "selftest：合成真值表，验证放行路径"]),
    ("allow-code", "--allow-large 打到 ① 档（docs/）⇒ 无效，仍拦",
     {"docs/selftest-big.md": 200},
     ["--allow-large", "docs/selftest-big.md=想放宽代码文档"], 1,
     ["--allow-large docs/selftest-big.md", "无效（① 代码/文档"]),
    ("allow-png", "--allow-large 打到 ③ 档（二进制）⇒ 无效，仍拦",
     {"fixtures/selftest-tiny.png": 1},
     ["--allow-large", "fixtures/*.png=想放宽二进制"], 1,
     ["fixtures/selftest-tiny.png", "无效（③ 二进制"]),
]


def _selftest_git(repo, *args, check=True):
    p = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=selftest", "-c", "user.email=selftest@local",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"] + list(args),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
    )
    if check and p.returncode != 0:
        raise EnvError("自测仓库 git %s 失败：%s" % (" ".join(args), (p.stderr or "").strip()))
    return p


def _selftest_blob(path, kb, binary=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    n = max(1, kb) * 1024
    if binary:
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * max(0, n - 8))
    else:
        # 纯 ASCII：git 不判二进制，档位只由路径/扩展名决定
        path.write_bytes(b"a" * n)


def self_test():
    """造临时仓库 + 假分支，验证三档阈值与 --allow-large 各自生效（任务书 68 §0-A 第 3 条）。"""
    tmp = Path(tempfile.mkdtemp(prefix="mergecheck-selftest-"))
    failed = 0
    try:
        _selftest_git(tmp, "init", "-q")
        _selftest_git(tmp, "symbolic-ref", "HEAD", "refs/heads/master")
        (tmp / "AGENTS.md").write_text("# selftest 夹具（不是真仓库）\n", encoding="utf-8")
        rep = tmp / "dispatch" / "reports" / "2099-01-01-selftest.md"
        rep.parent.mkdir(parents=True, exist_ok=True)
        rep.write_text(SELFTEST_REPORT, encoding="utf-8")
        _selftest_git(tmp, "add", "-A")
        _selftest_git(tmp, "commit", "-q", "-m", "base")
        print(paint("== merge_check 自测：%d 个假分支（临时仓库 %s）=="
                    % (len(SELFTEST_CASES), tmp), BOLD))

        for name, desc, files, extra, want_rc, must in SELFTEST_CASES:
            _selftest_git(tmp, "checkout", "-q", "-B", name, "master")
            _selftest_git(tmp, "clean", "-fdq")
            for rel, kb in files.items():
                _selftest_blob(tmp / rel, kb, binary=rel.endswith(".png"))
            _selftest_git(tmp, "add", "-A")
            _selftest_git(tmp, "commit", "-q", "-m", name)
            p = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--repo", str(tmp),
                 "--branch", name, "--base", "master", "--color", "never"] + extra,
                capture_output=True, text=True, encoding="utf-8", errors="replace")
            out = (p.stdout or "") + (p.stderr or "")
            ok = p.returncode == want_rc and all(s in out for s in must)
            failed += 0 if ok else 1
            print("  %s %-16s rc=%d（期望 %d）  %s"
                  % (paint("✅" if ok else "❌", GRN if ok else RED), name,
                     p.returncode, want_rc, desc))
            if not ok:
                for s in must:
                    if s not in out:
                        print(paint("      ✗ 输出里没有：%r" % s, RED))
                for ln in out.splitlines():
                    if any(k in ln for k in ("❌", "大文件", "无效", "放行", "阻断")):
                        print(paint("      | " + ln.strip(), DIM))
        print(paint("结论：%d/%d 通过%s" % (
            len(SELFTEST_CASES) - failed, len(SELFTEST_CASES),
            "" if not failed else "（失败时保留临时仓库供排查：%s）" % tmp),
            GRN if not failed else RED))
        return 0 if not failed else 1
    finally:
        if not failed:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- main

def parse_args(argv):
    ap = argparse.ArgumentParser(
        prog="merge_check.py",
        description="合并前的一条命令：报告体检 / 范围核对 / 污染检查 / 四件套",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="例：python3 re/tools/merge_check.py --cg origin/gemini\n"
               "    python3 re/tools/merge_check.py --branch gemini --allow client/src/x.gd")
    ap.add_argument("--cg", default="origin/gemini", help="待合入的分支（默认 origin/gemini）")
    ap.add_argument("--branch", help="本地分支名；没有远端时用它（等价于 --cg）")
    ap.add_argument("--base", help="基线分支（默认 origin/master → master → main）")
    ap.add_argument("--repo", help="仓库目录（默认当前目录的 git 顶层）")
    ap.add_argument("--reports-dir", default="dispatch/reports", help="报告目录")
    ap.add_argument("--no-report", action="store_true",
                    help="跳过 A 报告体检（2026-11-26 起 agent/<topic> 分支的验收报告走共享任务板/chat，"
                         "不再提交 dispatch/reports/；审阅人=lead）")
    ap.add_argument("--report-md", metavar="PATH",
                    help="用工作区里这份 markdown 当验收报告（替代 A 节从分支上找 dispatch/reports/*.md）")
    ap.add_argument("--allow", action="append", default=[],
                    help="放行某个禁区路径（可重复；只在本次运行生效）")
    ap.add_argument("--allow-large", action="append", default=[], metavar="PATTERN[=理由]",
                    help="放行 fixtures/ 下超过 %d MB 的文本真值表（可重复；理由会逐条登记）。"
                         "对 ①代码/文档 与 ③二进制 **无效**，那两档是硬闸。"
                         % (FIXTURE_TEXT_MAX_KB // 1024))
    ap.add_argument("--self-test", action="store_true",
                    help="自测：在临时仓库里造假分支（大 tsv / 大 md / 大 png …）验证三档各自生效")
    ap.add_argument("--allow-dispatch", action="store_true",
                    help="承认合并时用路径剔除 dispatch/（否则 dispatch 进 master 算阻断）")
    ap.add_argument("--run-tests", action="store_true", help="在目标提交的干净工作树跑四件套（默认只打印命令）")
    ap.add_argument("--snapshot", help="三条轴护栏需要的回放快照目录")
    ap.add_argument("--workdir", help="护栏产物目录（默认临时目录；要留证就指定）")
    ap.add_argument("--axes", default="fire,batch,batch_conv",
                    help="护栏轴，默认三轴。可用逗号分隔指定子集")
    ap.add_argument("--color", choices=["auto", "always", "never"], default="auto")
    ap.add_argument("-v", "--verbose", action="store_true", help="B 节逐文件列出")
    args = ap.parse_args(argv)
    if args.run_tests and not (args.snapshot and args.snapshot.strip()):
        ap.error("--run-tests requires --snapshot")
    args.axes = [v.strip() for v in args.axes.split(",")]
    if len(args.axes) != len(set(args.axes)) or set(args.axes) - {"fire", "batch", "batch_conv"}:
        ap.error("--axes must list distinct axes from fire,batch,batch_conv")
    return args


def main(argv):
    global _COLOR
    args = parse_args(argv)
    if args.color == "always":
        _COLOR = True
    elif args.color == "never":
        _COLOR = False
    else:
        _COLOR = bool(os.environ.get("FORCE_COLOR")) or (
            not os.environ.get("NO_COLOR") and sys.stdout.isatty())

    t0 = time.time()
    if args.self_test:
        return self_test()
    repo = find_repo(args.repo or os.getcwd())
    if repo is None and args.repo is None:
        repo = find_repo(Path(__file__).resolve().parent.parent)
    if args.run_tests and args.repo is not None and repo != Path(args.repo).resolve():
        raise EnvError("D 未运行：--repo 必须指向目标 Git 工作树根目录")
    if repo is None:
        print(paint("不是 git 仓库：%s（用 --repo 指定）" % (args.repo or os.getcwd()), RED))
        return 2

    wanted = args.branch or args.cg
    cg = resolve_ref(repo, wanted)
    if not cg:
        print(paint("分支解析不到：%s" % wanted, RED))
        if wanted.startswith("origin/"):
            print("  没有远端时用本地分支：--branch %s" % wanted[len("origin/"):])
        return 2
    cg_ref = cg
    cg = git(repo, "rev-parse", "--verify", "--end-of-options", cg_ref + "^{commit}").stdout.strip()
    base = pick_base(repo, args.base)
    mb = git(repo, "merge-base", base, cg, check=False).stdout.strip()
    if not mb:
        print(paint("没有共同祖先：%s 与 %s" % (base, cg), RED))
        return 2

    print(paint("=== 合并前检查 %s → %s（merge-base %s）===" % (cg_ref, base, mb[:8]), BOLD))

    state = {"blockers": []}
    report_lines = []
    hits = []
    if getattr(args, "no_report", False):
        head("A", "报告体检 —— 已跳过（--no-report）")
        bullet("agent/<topic> 分支的验收报告走共享任务板/chat，审阅人 = lead；"
               "A 节的三条机器检查思路（§遗留/自曝句）由 lead 人工执行")
    elif getattr(args, "report_md", None):
        path = args.report_md
        if not os.path.exists(path):
            head("A", "报告体检")
            print(paint("  ❗ --report-md 指定的文件不存在：%s" % path, RED))
            state["blockers"] += ["报告缺 报告"]
        else:
            lines = open(path, encoding="utf-8").read().splitlines()
            report_lines.extend(lines)
            head("A", "报告体检 —— %s（%d 行，来自工作区）" % (path, len(lines)))
            missing = _check_report_sections(lines)
            if missing:
                state["blockers"] += ["报告缺 %s" % m for m in missing]
    else:
        _path, missing, hits = section_a(repo, cg, args, report_lines)
        if missing:
            state["blockers"] += ["报告缺 %s" % m for m in missing]

    rows = section_b(repo, mb, cg, args, report_lines, state)
    section_c(repo, mb, cg, rows, args, state)
    section_d(repo, mb, cg, args, state)

    dt = time.time() - t0
    print()
    print(paint("──── 结论 ────", BOLD))
    if state.get("large_allowed"):
        # 放行不是"跑一次就完"：理由要能原样抄进合并提交，否则下次没人知道为什么放宽了
        print(paint("── --allow-large 放行登记（合并提交照抄这几行）──", BOLD))
        for p, size, pat, reason in state["large_allowed"]:
            print("  %s  %s（%s > %d MB；--allow-large %s；理由：%s）" % (
                paint("放行", GRN), p, _fmt_kb(size), FIXTURE_TEXT_MAX_KB // 1024, pat,
                reason or paint("未写理由", YEL)))
    if state["blockers"]:
        seen, uniq = set(), []
        for b in state["blockers"]:
            if b not in seen:
                seen.add(b)
                uniq.append(b)
        print(paint("❌ 不许合：%d 个阻断项 —— %s" % (len(uniq), "；".join(uniq)), RED))
    elif not args.run_tests:
        print(paint("静态检查未发现阻断项，D 未运行", YEL))
    elif len(args.axes) < 3:
        print(paint("所选检查未发现阻断项，未运行全部三轴", YEL))
    else:
        print(paint("✅ 所选检查通过，忽略项未执行（自曝句 %d 行请先读完）" % len(hits), GRN))
    print(paint("耗时 %.2f s（%s）" % (dt, "已选护栏 " + ",".join(args.axes) if args.run_tests else "未跑测试"),
                DIM))
    return 1 if state["blockers"] else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except EnvError as exc:
        print(paint("环境/用法错误：%s" % exc, RED))
        sys.exit(2)
    except KeyboardInterrupt:
        sys.exit(130)
