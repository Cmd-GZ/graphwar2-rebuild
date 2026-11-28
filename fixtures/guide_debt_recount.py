#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""guide_debt_recount.py —— `docs/guide/**` 证据档欠账的**复算器**（T131，2026-11-29）

这个脚本只做三件事，都是纯标准库、离线、不跑游戏：

1. **重新数** `docs/guide/*.md` 里的 `[逐位]` / `[观测]` / `[推断]` / `[未知]` 标记（按**出现次数**，
   与 `docs/guide/README.md` §3 的统计表同一口径）；
2. **重新数** `fixtures/guide_debt.tsv` 的 A/B/C/M 分类（一行一条，建账口径见
   `fixtures/guide_debt_plan.txt` §2）；
3. 把 ① 的每章四档数字与 `docs/guide/README.md` §3 表格**逐格对账**（不一致 ⇒ 非 0 退出）。

⚠️ 三件事都**只读**。任何一处对不上就打印差在哪，退出码非 0 —— 文档改了档位而没重跑这张表，
就是本次合并前的红灯（`docs/guide/README.md` §3 那句话："改任何一章后请重跑，别手调"）。

## 用法

    python3 fixtures/guide_debt_recount.py            # 对账 + 汇总
    python3 fixtures/guide_debt_recount.py --check     # 只对账，不一致就非 0
    python3 fixtures/guide_debt_recount.py --tsv       # 逐行打印台账（调试用）

## 已知口径边界（别偷偷放宽）

* 统计按**标记出现次数**，不是行数：一行里同时有 `[观测]` 和 `[推断]` 时两边都记（手册就是这么写的）。
* `[推断]` / `[未知]` 里**有一部分是"元引用"**（图例、统计表表头、"原写 `[推断]`，已升级"这类历史注记），
  它们不是对游戏行为的结论，因此**不进四档分母**——台账把它们标成 `M`，并在 `docs/21` §11 里单列。
  这就是为什么"台账 226 行"与"9 章正文 128+81"不是同一个数（差额 = README 自身 + 元引用）。
* 台账的行号是**建账时刻**（2026-11-29，commit 见 `git log fixtures/guide_debt.tsv`）的行号；
  本轮改档只改行内文字、不增删行，所以行号仍然对得上。若日后正文换行，行号会漂——以 `excerpt` 列为准。
"""

import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
GUIDE = os.path.join(ROOT, 'docs', 'guide')
README = os.path.join(GUIDE, 'README.md')
TSV = os.path.join(HERE, 'guide_debt.tsv')

TIERS = ['逐位', '观测', '推断', '未知']
# README §3 表格里的章节顺序与名字（表格第一列是 markdown 链接）
CHAP_ORDER = ['01', '02', '03', '04', '05', '06', '07', '08', 'bot']


def guide_files():
    out = []
    for name in sorted(os.listdir(GUIDE)):
        if name.endswith('.md'):
            out.append(os.path.join(GUIDE, name))
    return out


def count_markers():
    """{file: {tier: n}}，按标记出现次数。"""
    res = {}
    for p in guide_files():
        txt = open(p, encoding='utf-8').read()
        res[os.path.basename(p)] = {t: len(re.findall(r'\[%s\]' % t, txt)) for t in TIERS}
    return res


def read_debt():
    rows = []
    for line in open(TSV, encoding='utf-8'):
        if line.startswith('#') or not line.strip():
            continue
        c = line.rstrip('\n').split('\t')
        if len(c) < 9:
            raise SystemExit('台账列数不对：%r' % (c[:3],))
        rows.append(dict(file=c[0], line=int(c[1]), tier=c[2], excerpt=c[3],
                         klass=c[4], target=c[5], prio=c[6], path=c[7], result=c[8]))
    return rows


def readme_table():
    """从 docs/guide/README.md §3 的表里抽出 {章节键: {tier: n}}。"""
    got = {}
    in_tbl = False
    for line in open(README, encoding='utf-8'):
        s = line.strip()
        if s.startswith('| 章节 |'):
            in_tbl = True
            continue
        if not in_tbl:
            continue
        if not s.startswith('|'):
            break
        cells = [x.strip() for x in s.strip('|').split('|')]
        if len(cells) < 6 or set(cells[0]) <= set('-: '):
            continue
        if cells[0].startswith('**合计**'):
            got['合计'] = {TIERS[i]: int(re.sub(r'\D', '', cells[i + 1]) or 0) for i in range(4)}
            continue
        key = None
        for k in CHAP_ORDER:
            if k == 'bot':
                if 'bot' in cells[0].lower():
                    key = k
            elif ('%s ' % k) in cells[0].replace('](', '] (') or cells[0].startswith('[%s ' % k):
                key = k
        if key:
            got[key] = {TIERS[i]: int(re.sub(r'\D', '', cells[i + 1]) or 0) for i in range(4)}
    return got


def key_of(basename):
    for k in CHAP_ORDER:
        if k == 'bot':
            if basename.startswith('bot'):
                return k
        elif basename.startswith(k + '-'):
            return k
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--tsv', action='store_true')
    a = ap.parse_args()

    mk = count_markers()
    rows = read_debt()
    if a.tsv:
        for r in rows:
            print('\t'.join(str(r[k]) for k in ('file', 'line', 'tier', 'klass', 'target', 'prio')))

    print('== ① docs/guide/*.md 的四档计数（按标记出现次数）==')
    tot = {t: 0 for t in TIERS}
    per_chap = {}
    for name in sorted(mk):
        c = mk[name]
        k = key_of(name)
        if k:
            per_chap[k] = c
        for t in TIERS:
            tot[t] += c[t]
        print('  %-24s 逐位=%-3d 观测=%-4d 推断=%-3d 未知=%-3d' % (name, c['逐位'], c['观测'], c['推断'], c['未知']))
    print('  %-24s 逐位=%-3d 观测=%-4d 推断=%-3d 未知=%-3d（含 README 自身）'
          % ('合计', tot['逐位'], tot['观测'], tot['推断'], tot['未知']))
    nine = {t: sum(per_chap[k][t] for k in per_chap) for t in TIERS}
    print('  %-24s 逐位=%-3d 观测=%-4d 推断=%-3d 未知=%-3d（**9 章正文**，README §3 那张表的口径）'
          % ('9 章正文合计', nine['逐位'], nine['观测'], nine['推断'], nine['未知']))

    print('\n== ② fixtures/guide_debt.tsv 的分类计数 ==')
    from collections import Counter
    cls = Counter(r['klass'] for r in rows)
    print('  行数 =', len(rows), dict(cls))
    bd = [r for r in rows if r['klass'] == 'B' and '已做' in r['result'] or
          (r['klass'] == 'B' and r['result'].startswith('就地升级'))]
    bn = [r for r in rows if r['klass'] == 'B' and r['result'].startswith('保持')]
    print('  B 已做 = %d，B 未做 = %d，A = %d，C = %d，M = %d'
          % (len(bd), len(bn), cls['A'], cls['C'], cls['M']))
    miss = Counter(re.search(r'缺什么：(.+?) ——', r['path']).group(1)
                   for r in rows if r['klass'] == 'C' and r['path'].startswith('缺什么'))
    print('  C 类"缺什么"分桶：')
    for k, v in miss.most_common():
        print('    %-46s %d' % (k, v))

    print('\n== ③ 与 docs/guide/README.md §3 表格对账 ==')
    tbl = readme_table()
    bad = 0
    for k in CHAP_ORDER:
        if k not in tbl or k not in per_chap:
            print('  ⚠ %s：表格或正文档缺失' % k)
            bad += 1
            continue
        diff = {t: (per_chap[k][t], tbl[k][t]) for t in TIERS if per_chap[k][t] != tbl[k][t]}
        if diff:
            bad += 1
            print('  ✗ %s：正文 vs 表格不一致 %s' % (k, diff))
        else:
            print('  ✓ %s' % k)
    if bad:
        print('  ⇒ 对账失败：%d 章不一致（改了档位就要重跑并更新 README §3 表）' % bad)
        return 1
    print('  ⇒ 全部对上')
    if a.check:
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
