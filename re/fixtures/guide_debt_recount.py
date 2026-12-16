#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""guide_debt_recount.py —— `docs/guide/**` 证据档欠账的**复算器**（T131，2026-11-29）

这个脚本只做三件事，都是纯标准库、离线、不跑游戏：

1. **重新数** `docs/guide/*.md` 里的 `[逐位]` / `[观测]` / `[推断]` / `[未知]` 标记（按**出现次数**，
   与 `docs/guide/README.md` §3 的统计表同一口径）；
2. **重新数** `fixtures/guide_debt.tsv` 的 A/B/C/M 分类（一行一条，建账口径见
   `fixtures/guide_debt_plan.txt` §2）；
3. 核对 `docs/guide/README.md` §3 中每章的四档数字、正文行数和合计。

⚠️ 三件事都**只读**。任何一处对不上就打印差在哪，退出码非 0 —— 文档改了档位而没重跑这张表，
就是本次合并前的红灯（`docs/guide/README.md` §3 那句话："改任何一章后请重跑，别手调"）。

## 用法

    python3 fixtures/guide_debt_recount.py            # 对账 + 汇总
    python3 fixtures/guide_debt_recount.py --check     # 只对账，不一致就非 0
    python3 fixtures/guide_debt_recount.py --tsv       # 逐行打印台账（调试用）

## 已知口径边界（别偷偷放宽）

* 统计按**标记出现次数**，不是行数：一行里同时有 `[观测]` 和 `[推断]` 时两边都记（手册就是这么写的）。
* 表内数字包括正文的图例、历史注记等元引用。2026-11-29 建账的 `guide_debt.tsv`
  将当时的元引用单列为 M。正文换行或改档后，历史行号可能漂移，请结合 excerpt 列复查。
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
COLUMNS = TIERS + ['行数']
CHAP_ORDER = ['01', '02', '03', '04', '05', '06', '07', '08', 'bot']


def guide_files():
    out = []
    for name in sorted(os.listdir(GUIDE)):
        if name.endswith('.md'):
            out.append(os.path.join(GUIDE, name))
    return out


def count_markers():
    """四档按标记出现次数，行数按 Markdown 源文件的实际行数。"""
    res = {}
    for p in guide_files():
        with open(p, encoding='utf-8') as f:
            txt = f.read()
        counts = {t: txt.count(f'[{t}]') for t in TIERS}
        counts['行数'] = len(txt.splitlines())
        res[os.path.basename(p)] = counts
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
    """按行读取章节链接或合计，数值只允许完整整数或加粗的完整整数。"""
    got = {}
    with open(README, encoding='utf-8') as f:
        for line in f:
            if line.startswith('| 章节 |'):
                break
        for line in f:
            if not line.startswith('|'):
                break
            cells = [x.strip() for x in line.strip().strip('|').split('|')]
            if cells[0] and set(cells[0]) <= set('-: '):
                continue
            link = re.fullmatch(r'\[([^ ]+) [^\]]+\]\(([^)]+)\)', cells[0])
            if cells[0] == '**合计**':
                key = '合计'
            elif (link and link[1] in CHAP_ORDER and key_of(link[2]) == link[1]
                  and os.path.basename(link[2]) == link[2] and link[2].endswith('.md')
                  and os.path.isfile(os.path.join(GUIDE, link[2]))):
                key = link[1]
            else:
                raise SystemExit('无法识别章节或链接错位 ' + cells[0])
            if key in got or len(cells) != len(COLUMNS) + 1:
                raise SystemExit('重复章节或列数不符 ' + cells[0])
            got[key] = {}
            for field, raw in zip(COLUMNS, cells[1:]):
                if not re.fullmatch(r'(?:[0-9]+|\*\*[0-9]+\*\*)', raw):
                    raise SystemExit(f'{key} {field} 应为整数，得到 {raw!r}')
                got[key][field] = int(raw.strip('*'))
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
            if k in per_chap:
                raise SystemExit('重复的章节文件 ' + name)
            per_chap[k] = c
        elif name != 'README.md':
            raise SystemExit('未登记的攻略章节 ' + name)
        for t in TIERS:
            tot[t] += c[t]
        print('  %-24s 逐位=%-3d 观测=%-4d 推断=%-3d 未知=%-3d' % (name, c['逐位'], c['观测'], c['推断'], c['未知']))
    print('  %-24s 逐位=%-3d 观测=%-4d 推断=%-3d 未知=%-3d（含 README 自身）'
          % ('合计', tot['逐位'], tot['观测'], tot['推断'], tot['未知']))
    nine = {t: sum(c[t] for c in per_chap.values()) for t in COLUMNS}
    print('  %-24s 逐位=%-3d 观测=%-4d 推断=%-3d 未知=%-3d（**9 章正文**，README §3 那张表的口径）'
          % ('9 章正文合计', nine['逐位'], nine['观测'], nine['推断'], nine['未知']))
    print('  正文行数', nine['行数'])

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
    per_chap['合计'] = nine
    for k in [*CHAP_ORDER, '合计']:
        if k not in tbl or k not in per_chap:
            print('  ⚠ %s：表格或正文档缺失' % k)
            bad += 1
            continue
        diff = {t: (per_chap[k][t], tbl[k][t]) for t in COLUMNS if per_chap[k][t] != tbl[k][t]}
        if diff:
            bad += 1
            print('  ✗ %s：正文 vs 表格不一致 %s' % (k, diff))
        else:
            print('  ✓ %s' % k)
    if bad:
        print('  ⇒ %d 行不一致，请更新 README §3 表' % bad)
        return 1
    print('  ⇒ 全部对上')
    return 0


if __name__ == '__main__':
    sys.exit(main())
