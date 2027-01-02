#!/usr/bin/env python3
"""按输出差异分类，另算延迟段和快照护栏。复算命令见 docs/06 §64。

输入为三条驱动之一的逐批 JSONL。fire 和 batch 使用 replay_attrib，batch_conv
使用 batch_conv --drive batch --policy strict。--check-baseline 配合 --snapshot
核对冻结快照的逐文件 SHA-256、输入清单、现行差异范围及单轴汇总。省略 --snapshot 时仅对比
汇总，不能作为冻结回放验收。逐轴原始输出与排期另用 replay_queue_trace.py 核对。

互斥分类按 classify 的顺序。种类序列不符时先分 D、S、SD、K。种类吻合时
依次检查 corrected_function、end_x、pos_x、pos_y。E1 和 Y 的阈值只决定
如何描述失败，完全不改变逐批判定。分类只用输出中已有的 diffs，不能据此
断言具体成因或离线复现上限。独占标记是按当前字段和排除实验给出的估计。

延迟段独立统计。预测 killed 在 fire/batch 是已排期的实体，在 batch_conv
是逐发碰撞列表，保留重复项。obs_deaths 沿用逐文件去重口径。另用
tools/removal_replays.py 对照各轴真正发出的 queued_deaths 和原版特效。
"""

import argparse
import collections
import contextlib
import hashlib
import json
import os
from pathlib import Path
import sys

DEATH_EFFECTS = ("EffectInfo/DeathEffect", "EffectInfo/AshEffect", "EffectInfo/SparkEffect")
E1_MAX_DELTA = 0.02   # 仅供失败分类，保留历史阈值。


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"重复字段 {key!r}")
        obj[key] = value
    return obj


def read_guard():
    with open(GUARDRAILS, encoding="utf-8") as f:
        return json.load(f, object_pairs_hook=unique_object)


def records(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for index, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line, object_pairs_hook=unique_object)
                if not isinstance(row, dict):
                    raise ValueError("记录必须是对象")
            except ValueError as error:
                raise ValueError(f"第 {index} 行：{error}") from error
            rows.append(row)
    return rows


def scored(rows):
    return sorted((r for r in rows if r.get("batch", -1) >= 0),
                  key=lambda r: (r["file"], r["batch"]))


def load(path):
    return scored(records(path))


def num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def get_diffs(r, field):
    return [d for d in r["diffs"] if d["path"].split(".")[-1] == field]


def delta(d):
    a, b = num(d["ours"]), num(d["observed"])
    return abs(a - b) if a is not None and b is not None else None


def kind_deltas(r):
    """批内消息种类计数的差（我方 − 回放）。"""
    a = collections.Counter(r["our_kinds"])
    b = collections.Counter(r["obs_kinds"])
    return {k: a.get(k, 0) - b.get(k, 0) for k in set(a) | set(b) if a.get(k, 0) != b.get(k, 0)}


def classify(r):
    """返回 (桶, 是否独占)。规则见表头，按优先级。"""
    if r["content_ok"]:
        return ("PASS", False)
    dl = kind_deltas(r)
    only_state = dl and all(k == "GameStateInfo" and v > 0 for k, v in dl.items())
    only_death = dl and all(k in DEATH_EFFECTS for k in dl)
    state_and_death = dl and any(k in DEATH_EFFECTS for k in dl) and any(
        k == "GameStateInfo" for k in dl
    )
    multi = r["shots"] > 1

    if not r["kind_seq_ok"]:
        if only_death:
            return ("D", True)
        if multi and only_state:
            return ("S", r["loo"]["state"])
        if multi and state_and_death:
            return ("SD", False)
        if multi:
            return ("S", False)
        return ("K", not r["diffs"])

    cf = get_diffs(r, "corrected_function")
    if cf:
        rest = [d for d in r["diffs"] if d["path"].split(".")[-1] != "corrected_function"]
        return ("C", not rest)

    ex, px, py = get_diffs(r, "end_x"), get_diffs(r, "pos_x"), get_diffs(r, "pos_y")
    if ex:
        de = max((delta(d) or 0.0) for d in ex)
        px_tight = (not px) or max((delta(d) or 0.0) for d in px) <= 1e-9
        if de <= E1_MAX_DELTA and px_tight:
            return ("E1", not px and not py)
        return ("E2", not px and not py and de > E1_MAX_DELTA)
    if px:
        return ("X", not py)
    if py:
        dp = max((delta(d) or 0.0) for d in py)
        if dp <= 1e-9:
            return ("Y", True)
        return ("Y2", True)
    return ("K", False)


NAME = {
    "PASS": "完全一致",
    "C": "corrected_function 文本",
    "D": "死效块数量（死亡集合多/少）",
    "S": "多发批种类或顺序差异",
    "SD": "多发批结构 + 死效块",
    "E1": "end_x 差 ≤ 0.02，pos_x 差 ≤ 1e-9 或未见差异",
    "E2": "其余 end_x 差异",
    "X": "pos_x 差异，未见 end_x 差异",
    "Y": "pos_y 差 ≤ 1e-9",
    "Y2": "pos_y 差 > 1e-9",
    "K": "其它（未定性）",
}


def delayed_stats(rows):
    """按 `run_file` 的口径复算延迟段：死亡集合 / 挖洞点。`attributed` **每份回放**重置。"""
    attributed = set()
    cur = None
    d = collections.Counter()
    for r in rows:
        if r["file"] != cur:
            attributed = set()
            cur = r["file"]
        obs = [i for i in r["obs_deaths"] if i not in attributed]
        for i in obs:
            attributed.add(i)
        ours = sorted(r["killed"])
        if obs or ours:
            d["deaths_checked"] += 1
            if ours == sorted(obs):
                d["deaths_ok"] += 1
            elif len(ours) > len(obs):
                d["deaths_extra"] += 1
            elif len(ours) < len(obs):
                d["deaths_missing"] += 1
            else:
                d["deaths_wrong"] += 1
        if r["blocked"] is not None and r["obs_destroy"]:
            d["destroy_checked"] += 1
            ours_pt = (repr(r["blocked"][0]), repr(r["blocked"][1]))
            if ours_pt in {(repr(x), repr(y)) for x, y in r["obs_destroy"]}:
                d["destroy_ok"] += 1
    return d


def pct(a, b):
    return f"{100.0 * a / b:.1f}%" if b else "-"


# ---------------------------------------------------------------- 语料指纹（冻结纪律）

GUARDRAILS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "fixtures",
                                          "guardrails.json"))


def corpus_scan(snapshot):
    """扫快照目录，返回 ``(files, names_sha256, digest_sha256, replays)``。

    * ``files``：``{文件名: 内容 sha256}``（只看目录里的普通文件，**不递归**）
    * ``names_sha256``：**文件名集合**的指纹 = ``sha256("\\n".join(sorted(names)) + "\\n")``
    * ``digest_sha256``：名字与内容一起的指纹 = ``sha256(每行 "<sha>  <name>" 按名字排序 + "\\n")``
    * ``replays``：名字是纯数字的文件数（快照里的回放都是 epoch 时间戳名）

    只记**文件名**（不记绝对路径），所以快照搬到哪台机器都能复算；内容 sha256 是为了
    连"原地改一份回放"也拦住 —— 只比文件名集合的话，覆盖同名的样本会静默溜过去。
    """
    names = sorted(n for n in os.listdir(snapshot)
                   if os.path.isfile(os.path.join(snapshot, n)))
    files = {}
    for name in names:
        h = hashlib.sha256()
        with open(os.path.join(snapshot, name), "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        files[name] = h.hexdigest()
    names_blob = "\n".join(names) + "\n" if names else ""
    lines = ["%s  %s" % (files[n], n) for n in names]
    digest_blob = "\n".join(lines) + "\n" if lines else ""
    replays = sum(1 for n in names if n.isdigit())
    return (files,
            hashlib.sha256(names_blob.encode("utf-8")).hexdigest(),
            hashlib.sha256(digest_blob.encode("utf-8")).hexdigest(),
            replays)


def corpus_record(snapshot):
    """``--update-corpus`` 写进 guardrails.json 的那一块（纯文本、可 diff、人也能读）。"""
    files, names_sha, digest, replays = corpus_scan(snapshot)
    dir_hint = "/".join(os.path.abspath(snapshot).split(os.sep)[-2:])
    return {
        "what": "护栏语料（冻结快照）的指纹。--check-baseline 先比这里，再比三轴数字。",
        "note": [
            "语料一变，三轴数字**全部不可比**（401→403 那份让 647 变 654 就是这么来的）。",
            "新样本另开目录（如 .agent-work/replay-new/），**不许**拷进快照目录。",
            "改这里 = 承认换了语料：必须 --update-corpus 重登记，并在 docs/06 与提交信息里写明多了/少了哪些文件。",
            "files 每行是 '<sha256>  <文件名>'（与 sha256sum 输出同格式，按文件名排序）；只记文件名不记路径。",
            "names_sha256 只覆盖文件名集合，digest_sha256 连内容一起覆盖。",
        ],
        "dir_hint": dir_hint,
        "count": len(files),
        "replays": replays,
        "names_sha256": names_sha,
        "digest_sha256": digest,
        "files": ["%s  %s" % (files[n], n) for n in sorted(files)],
    }


def check_corpus(g, snapshot):
    """比对快照目录与 ``guardrails.json`` 的 ``corpus``，返回**不一致项数**（0 = 一致）。

    报错要能直接回答"多了/少了哪几个文件"，否则人只会看见 7 项数字不一致。
    """
    want = g.get("corpus") or {}
    if not os.path.isdir(snapshot):
        print(f"  ❗ 快照目录不存在：{snapshot}")
        return 1
    files, names_sha, digest, replays = corpus_scan(snapshot)
    print(f"  快照：{snapshot}")
    if not want.get("files"):
        print("  ❗ guardrails.json 里没有 corpus 指纹（老文件）—— 先跑 --update-corpus 登记")
        return 1
    exp = {}
    for line in want["files"]:
        sha, sep, name = line.partition("  ")
        if not sep or not name or name in exp:
            print("  文件清单含无效条目或同名重复项")
            return 1
        exp[name] = sha
    added = sorted(set(files) - set(exp))
    missing = sorted(set(exp) - set(files))
    changed = sorted(n for n in set(exp) & set(files) if exp[n] != files[n])

    bad = 0
    def _row(label, got, want_s):
        nonlocal bad
        same = type(got) is type(want_s) and got == want_s
        bad += 0 if same else 1
        shown_got = got if not isinstance(got, str) or len(got) <= 16 else got[:16] + "…"
        shown_want = want_s if not isinstance(want_s, str) or len(want_s) <= 16 else want_s[:16] + "…"
        print(f"  {label:<15} 实测 {str(shown_got):>12}   登记 {str(shown_want):>12}   "
              f"{'OK' if same else '❌ 不一致'}")

    _row("文件数", len(files), want.get("count"))
    _row("回放文件数", replays, want.get("replays"))
    _row("文件名集 sha256", names_sha, want.get("names_sha256"))
    _row("内容 digest", digest, want.get("digest_sha256"))

    if bad or added or missing or changed:
        for label, names in (("多出", added), ("少了", missing), ("内容变了", changed)):
            if not names:
                continue
            bad += len(names)
            print(f"  ❗ {label} {len(names)} 个：{ '，'.join(names[:20]) }"
                  + (f" ……（还有 {len(names) - 20} 个）" if len(names) > 20 else ""))
        print("  ⇒ 快照与登记不一致，不能和冻结基线比较三轴结果。")
        print("     先把快照恢复原状（快照目录里的 SHA256SUMS 可以逐份校验）；")
        print("     真要换语料：把新样本放进**另一个**目录，"
              "--update-corpus 重登记，并在 docs/06 写明多了/少了哪些文件。")
    else:
        print("  ⇒ 语料一致（冻结）。")
    return bad


def require_snapshot(snapshot):
    """Check the complete frozen inventory without contaminating binary stdout."""
    guard = read_guard()
    with contextlib.redirect_stdout(sys.stderr):
        if check_corpus(guard, snapshot):
            raise ValueError("frozen replay inventory mismatch")


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", required=True)
    ap.add_argument("--check-baseline", action="store_true",
                    help="核对单轴汇总。冻结语料验收须提供 --snapshot")
    ap.add_argument("--snapshot", metavar="DIR",
                    help="--check-baseline 时核对冻结语料及计分输入；--update-corpus 必填")
    ap.add_argument("--axis", default="fire", choices=["fire", "batch", "batch_conv"],
                    help="选择汇总基线（默认 fire）。汇总值相同的轴须另核驱动命令。")
    ap.add_argument("--update-baseline", action="store_true",
                    help="把当前实测写回 fixtures/guardrails.json 对应轴（改基线必须在 docs/06 说明）")
    ap.add_argument("--update-corpus", action="store_true",
                    help="把 --snapshot 的逐文件 sha256 写回 guardrails.json 的 corpus "
                         "（= 承认换了语料；必须在 docs/06 写明多了/少了哪些文件）")
    args = ap.parse_args(argv)

    if args.snapshot is not None and not args.snapshot.strip():
        ap.error("--snapshot must name a directory")
    if args.check_baseline and (args.update_baseline or args.update_corpus):
        ap.error("--check-baseline cannot update guardrails")
    if args.check_baseline and not args.snapshot and os.environ.get("GW2_REQUIRE_REPLAY_SNAPSHOT") == "1":
        ap.error("--check-baseline requires --snapshot when GW2_REQUIRE_REPLAY_SNAPSHOT=1")
    try:
        raw = records(args.json)
        rows = scored(raw)
        if args.update_baseline or args.check_baseline or args.update_corpus:
            g = read_guard()
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"  无法读取护栏输入：{error}")
        return 1
    total = len(rows)
    if args.check_baseline or args.update_baseline:
        import r03_counter_audit as counter_audit

        if any(type(r.get(k)) is not bool for r in rows for k in ("content_ok", "kind_seq_ok")):
            print("  判定字段必须为布尔值")
            return 1
        if any(type(r.get(k)) is not list or any(type(i) is not int for i in r[k])
               for r in rows for k in ("killed", "obs_deaths")):
            print("  死亡记录必须为整数列表")
            return 1
        for r in rows:
            if "counter_diag" in r:
                try:
                    counter_audit.validate_counter_diag(
                        r["counter_diag"], r.get("counter_ok"), require_ok=True
                    )
                except ValueError as error:
                    print(f"  effect_id 诊断校验失败：{error}")
                    return 1
    fails = [r for r in rows if not r["content_ok"]]
    cats = collections.Counter()
    sole = collections.Counter()
    for r in fails:
        c, s = classify(r)
        cats[c] += 1
        if s:
            sole[c] += 1

    print(f"== 语料：{len({r['file'] for r in rows})} 份有结算批的回放 / {total} 个结算批 ==")
    print(f"内容命中 {total - len(fails)} / {total} ({pct(total - len(fails), total)})"
          f"；失败 {len(fails)} 批\n")
    print(f"{'类别':<44}{'批数':>6}{'占失败':>8}{'独占':>6}")
    print("-" * 66)
    for c, n in cats.most_common():
        print(f"{NAME[c] + f' [{c}]':<44}{n:>6}{pct(n, len(fails)):>8}{sole[c]:>6}")
    print("-" * 66)
    print(f"{'合计':<44}{sum(cats.values()):>6}{'100.0%':>8}{sum(sole.values()):>6}")

    ok = sum(cats.values()) == len(fails)
    print(f"\n加总校验：{sum(cats.values())} == 失败 {len(fails)} ⇒ {'OK' if ok else '不相等！'}")

    d = delayed_stats(rows)
    print("\n== 延迟段（另一根轴，分母是有可比对象的批）==")
    print(f"死亡集合 {d['deaths_ok']} / {d['deaths_checked']} ({pct(d['deaths_ok'], d['deaths_checked'])})"
          f"  多报 {d['deaths_extra']} / 漏报 {d['deaths_missing']} / 错人 {d['deaths_wrong']}")
    print(f"挖洞点   {d['destroy_ok']} / {d['destroy_checked']}"
          f" ({pct(d['destroy_ok'], d['destroy_checked'])})")
    if any("counter_diag" in r for r in rows):
        import r03_counter_audit as counter_audit

        cs = counter_audit.summarize_jsonl_rows(rows)
        print("\n== 特效号取号诊断（有效相邻对 / 跳号 / 不可读字段）==")
        print(
            f"覆盖批数 {cs.get('with_diag', 0)} / {total}；"
            f"我方相邻对 {cs.get('ours_valid_adjacent_pairs', 0)}"
            f"（连续 {cs.get('ours_contiguous_pairs', 0)}, 跳号 {cs.get('ours_skips', 0)}, "
            f"不可读 {cs.get('ours_unreadable_fields', 0)}）；"
            f"回放相邻对 {cs.get('observed_valid_adjacent_pairs', 0)}"
            f"（连续 {cs.get('observed_contiguous_pairs', 0)}, 跳号 {cs.get('observed_skips', 0)}, "
            f"不可读 {cs.get('observed_unreadable_fields', 0)}）；"
            f"零邻对批 {cs.get('either_zero_pair_batches', 0)}"
        )

    if args.update_baseline or args.check_baseline or args.update_corpus:
        gp = GUARDRAILS
        cur = {
            "batches": total,
            "content_ok": total - len(fails),
            "kind_seq_ok": sum(1 for r in rows if r["kind_seq_ok"]),
            "deaths_ok": d["deaths_ok"],
            "deaths_checked": d["deaths_checked"],
            "destroy_ok": d["destroy_ok"],
            "destroy_checked": d["destroy_checked"],
        }
        if args.update_corpus:
            if not args.snapshot:
                print("\n--update-corpus 需要 --snapshot <快照目录>")
                return 2
            rec = corpus_record(args.snapshot)
            old = (g.get("corpus") or {}).get("count")
            g["corpus"] = rec
            Path(gp).write_text(json.dumps(g, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"\n已把语料指纹写回 {gp}")
            print(f"  快照 {args.snapshot}：{rec['count']} 个文件（其中 {rec['replays']} 份回放）"
                  + ("" if old is None else f"；原登记 {old} 个文件"))
            print("  ⚠️ 改语料 = 三轴数字全部要重算。docs/06 里必须写明多了/少了哪些文件，"
                  "提交信息里也要写。")
            return 0
        if args.update_baseline:
            g["axes"][args.axis].update(cur)
            Path(gp).write_text(json.dumps(g, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"\n已把 {args.axis} 轴的实测写回 {gp}")
            return 0
        want = g["axes"][args.axis]
        print(f"\n== 对护栏基线的校验（轴 = {args.axis}；值来自 fixtures/guardrails.json）==")
        bad = 0
        # 语料指纹**先**比：语料变了的话，下面那些数字全都没有意义（任务书 68 §0-B）
        print("  ── 语料指纹（冻结纪律：新样本另开 replay-new/，不许混进快照）──")
        if args.snapshot:
            if check_corpus(g, args.snapshot):
                return 1
            # Check the unsorted dump, including exclusions, before comparing totals.
            import ballistic_residuals as br

            files = sorted(p for p in Path(args.snapshot).iterdir() if p.name.isdigit() and p.is_file())
            try:
                keys, skipped, stats = br.windows(files)
                br.read_axis(raw, keys, skipped)
            except (OSError, KeyError, TypeError, ValueError) as error:
                print(f"  输入清单不一致：{error}")
                return 1
            print(f"  计分键、顺序、时刻、发射人与排除记录一致（{len(keys)} 批）")
            print(f"  闭合无发射 {stats['empty']} 窗，未闭合 {stats['incomplete']} 窗，未计分")
        else:
            print("  ⚠️ 未校验：没给 --snapshot <快照目录> —— 冻结语料纪律要求带上它")
            print("     （merge_check.py 跑护栏时会自动带上）")
        print("\n  ── 单轴汇总 ──")
        for k, label in [("batches", "结算批数"), ("content_ok", "内容命中"),
                         ("kind_seq_ok", "种类序列命中"), ("deaths_ok", "死亡集合命中"),
                         ("deaths_checked", "死亡集合分母"), ("destroy_ok", "挖洞点命中"),
                         ("destroy_checked", "挖洞点分母")]:
            exp = want.get(k)
            if exp is None:
                bad += 1
                print(f"  {label:<16} 实测 {cur[k]:>6}   基线 未设置（该轴未登记）")
                continue
            same = type(exp) is int and cur[k] == exp
            bad += 0 if same else 1
            print(f"  {label:<16} 实测 {cur[k]:>6}   基线 {exp:>6}   {'OK' if same else '不一致'}")
        scope = "快照、输入清单及单轴汇总" if args.snapshot else "仅单轴汇总，未核验快照和输入清单"
        print(f"  校验结果（{scope}）：{'相符' if bad == 0 else f'{bad} 项未通过'}")
        return 0 if bad == 0 else 1

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
