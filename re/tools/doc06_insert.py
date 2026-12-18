#!/usr/bin/env python3
"""把分支上的 `re/docs/06-verification.md` 新节**按内容**插入基线版本，按号顺延重编，绝不按号去重。

为什么需要这个工具（2026-11-27 三起真实事故的教训）
--------------------------------------------------
手工解 `re/docs/06-verification.md` 冲突时，三次都坏了，而且每次坏法不同：

1. **正文被吞**：把 §113 的 217 行正文整体丢掉，只剩标题（`docsec.py` 后来的"空心节"检查才抓得住）；
2. **正文搬错位置 + 标题张冠李戴**：T74 的正文跑到文件顶部、标题行丢失，12 处外部 `§120.x` 引用全部指错节；
3. **按号去重把整节删掉**：用"同号只留一份"的去重脚本解冲突 ⇒ **T75 的 §121、T71 的 §123、T77 的 §124
   三整节人间蒸发**（编号看着还连续，`docsec.py` 也报 OK，因为"少一节"不违反任何编号规则）。

所以本工具的原则是：**按内容身份（标题+正文的 sha256）去重，而不是按编号去重**；
编号只是排版，插入后统一按原有顺序 + 新节追加的顺序重排。

用法
----
    # 1) 先用已知 good 基座恢复文档（可选，建议）
    git checkout <good-ref> -- re/docs/06-verification.md
    # 2) 把分支的新节插进来（可多次调用；每次插入到文件末尾再统一排号）
    python3 re/tools/doc06_insert.py --from-ref origin/agent/f3-heavy --title-match T71
    python3 re/tools/doc06_insert.py --from-ref origin/agent/protocol-strict --title-match 'protocol'
    # 3) 校验
    python3 re/tools/docsec.py check re/docs/06-verification.md
    python3 re/tools/check_doc_refs.py

`--title-match` 用正则匹配 `## N.` 之后的首行标题；命中多节时会报错要求加 `--index`。
"""
import argparse
from collections import Counter
import hashlib
import re
import subprocess
import sys

PATH = 're/docs/06-verification.md'
CONFLICT_MARKER_RE = re.compile(r'^(<{7} |={7}$|>{7} )', re.M)


def split_sections(text):
    """-> (preamble_lines, [[num, [lines]], ...])，节按文件出现顺序。"""
    pre, blocks, cur = [], [], None
    for line in text.split('\n'):
        m = re.match(r'^## (\d+)\.', line)
        if m:
            cur = [int(m.group(1)), [line]]
            blocks.append(cur)
        elif cur is None:
            pre.append(line)
        else:
            cur[1].append(line)
    return pre, blocks


def norm_title(header_line):
    """去掉 `## N.` 编号前缀后的标题正文，用于检测同标题异文冲突。"""
    return re.sub(r'^## \d+\.\s*', '', header_line).strip()


def body_hash(block):
    """内容身份：去掉 `## N.` 里的号（号是排版）与节尾分隔空行后取 sha256。"""
    lines = list(block)
    while lines and lines[-1] == '':
        lines.pop()
    own_num = None
    if lines:
        m = re.match(r'^## (\d+)\.', lines[0])
        if m:
            own_num = m.group(1)
    # 节自身的子节号与自引用 `§N.M` 也参与归一化，避免重编号改变同一节的内容身份
    norm = []
    for i, line in enumerate(lines):
        if i == 0:
            line = re.sub(r'^## \d+\.', '## N.', line)
        if own_num is not None:
            line = re.sub(rf'^### {own_num}\.(\d+)', r'### N.\1', line)
            line = re.sub(rf'§{own_num}\.(\d+)', r'§N.\1', line)
        norm.append(line)
    return hashlib.sha256('\n'.join(norm).encode('utf-8')).hexdigest()


def sections_added_relative_to(secs, base_secs):
    """返回 `secs` 相对 `base_secs` 新增或改写过的节（按内容 hash 多重集差）。"""
    remaining = Counter(body_hash(b) for _, b in base_secs)
    added = []
    for n, b in secs:
        h = body_hash(b)
        if remaining[h] > 0:
            remaining[h] -= 1
        else:
            added.append((n, b))
    return added


def renumber(blocks, mapping):
    """按 mapping{old:int -> new:int} 重写节号、子节号与该节内的自引用。"""
    out = []
    for _, body in blocks:
        old = None
        m = re.match(r'^## (\d+)\.', body[0])
        if m:
            old = int(m.group(1))
        new = mapping.get(old, old)
        fx = []
        for line in body:
            if old is not None and new != old:
                if re.match(rf'^## {old}\.', line):
                    line = re.sub(rf'^## {old}\.', f'## {new}.', line)
                elif re.match(rf'^### {old}\.', line):
                    line = re.sub(rf'^### {old}\.', f'### {new}.', line)
                line = re.sub(rf'§{old}\.(\d+)', rf'§{new}.\1', line)
            fx.append(line)
        out.append(fx)
    return out


def _git_merge_base(base_ref, from_ref):
    p = subprocess.run(
        ['git', 'merge-base', base_ref, from_ref],
        capture_output=True, text=True, encoding='utf-8', errors='replace',
    )
    if p.returncode != 0:
        err = (p.stderr or p.stdout or '').strip()
        raise RuntimeError(f"无法计算共同基线 merge-base({base_ref}, {from_ref})：{err}")
    return p.stdout.strip()


def _git_show(ref, path, *, allow_missing_path=False):
    p = subprocess.run(
        ['git', 'show', f'{ref}:{path}'],
        capture_output=True, text=True, encoding='utf-8', errors='replace',
    )
    if p.returncode == 0:
        return p.stdout
    if allow_missing_path:
        chk = subprocess.run(
            ['git', 'rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}'],
            capture_output=True, text=True,
        )
        if chk.returncode == 0:
            return ''
    err = (p.stderr or p.stdout or '').strip()
    raise RuntimeError(f"无法读取 `{ref}:{path}`：{err}")


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--from-ref', required=True, help='分支/提交，如 origin/agent/x')
    ap.add_argument('--base-ref', default='HEAD', help='集成分支/基线提交（默认 HEAD，用于计算共同祖先）')
    ap.add_argument('--title-match', required=True, help='匹配节标题的正则')
    ap.add_argument('--index', type=int, default=None, help='多节命中时显式选第几个（0 起）')
    ap.add_argument('--path', default=PATH, help=f'目标文档路径（默认：{PATH}）')
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args(argv)

    try:
        pat = re.compile(a.title_match)
    except re.error as exc:
        print(f"✗ 非法正则 `{a.title_match}`：{exc}", file=sys.stderr)
        return 2

    try:
        cur_text = open(a.path, encoding='utf-8').read()
    except OSError as exc:
        print(f"✗ 无法读取目标文档 `{a.path}`：{exc}", file=sys.stderr)
        return 2

    if CONFLICT_MARKER_RE.search(cur_text):
        print(f"✗ 目标文档 `{a.path}` 含未解决的 Git 冲突标记，拒绝自动处理", file=sys.stderr)
        return 2

    try:
        merge_base = _git_merge_base(a.base_ref, a.from_ref)
        base_text = _git_show(merge_base, a.path, allow_missing_path=True)
        src_text = _git_show(a.from_ref, a.path, allow_missing_path=False)
    except RuntimeError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2

    pre, cur = split_sections(cur_text)
    _, base = split_sections(base_text)
    _, src = split_sections(src_text)

    src_added = sections_added_relative_to(src, base)
    src_hits = [(n, b) for n, b in src_added if pat.search(b[0])]
    if not src_hits:
        print(
            f"✗ `{a.from_ref}` 相对共同基线 `{merge_base[:12]}` 没有匹配 `{a.title_match}` 的新增节",
            file=sys.stderr,
        )
        return 2
    if len(src_hits) > 1:
        if a.index is None:
            print(f"✗ `{a.from_ref}` 命中 {len(src_hits)} 个匹配 `{a.title_match}` 的新增节（存在歧义），请收窄正则或用 --index 指定：", file=sys.stderr)
            for i, (n, b) in enumerate(src_hits):
                print(f"   [{i}] §{n} {b[0][:80]}", file=sys.stderr)
            return 2
        if a.index < 0 or a.index >= len(src_hits):
            print(f"✗ --index {a.index} 越界（共 {len(src_hits)} 个候选）", file=sys.stderr)
            return 2
        n, block = src_hits[a.index]
    else:
        if a.index is not None and a.index != 0:
            print(f"✗ --index {a.index} 越界（共 1 个候选）", file=sys.stderr)
            return 2
        n, block = src_hits[0]

    target_hash = body_hash(block)
    target_title = norm_title(block[0])

    exact_in_cur = [(cn, cb) for cn, cb in cur if body_hash(cb) == target_hash]
    cur_added = sections_added_relative_to(cur, base)
    cur_added_matching = [(cn, cb) for cn, cb in cur_added if pat.search(cb[0])]
    cur_same_title_diff = [
        (cn, cb) for cn, cb in cur
        if norm_title(cb[0]) == target_title and body_hash(cb) != target_hash
    ]

    if len(exact_in_cur) > 1:
        print(
            f"✗ 当前文档已存在 {len(exact_in_cur)} 份与目标节内容相同的副本（歧义/重复），拒绝继续",
            file=sys.stderr,
        )
        return 2
    if cur_same_title_diff:
        print(
            f"✗ 当前文档已存在同名但正文不同的节（标题 `{target_title}`），拒绝覆盖或重复插入：",
            file=sys.stderr,
        )
        for cn, cb in cur_same_title_diff:
            print(f"   §{cn} {cb[0][:80]}", file=sys.stderr)
        return 2

    if len(exact_in_cur) == 1:
        other_cur_matching = [
            (cn, cb) for cn, cb in cur_added_matching if body_hash(cb) != target_hash
        ]
        if other_cur_matching:
            print(
                f"✗ 当前文档除目标节外还存在其它匹配 `{a.title_match}` 的新增节（存在歧义）：",
                file=sys.stderr,
            )
            for cn, cb in other_cur_matching:
                print(f"   §{cn} {cb[0][:80]}", file=sys.stderr)
            return 2
        cn, cb = exact_in_cur[0]
        print(f"已存在唯一同文新增节 §{cn}（幂等跳过插入）：{cb[0][:90]}")
        return 0

    if cur_added_matching:
        print(
            f"✗ 当前文档已存在匹配 `{a.title_match}` 但正文不同的新增节，拒绝重复插入：",
            file=sys.stderr,
        )
        for cn, cb in cur_added_matching:
            print(f"   §{cn} {cb[0][:80]}", file=sys.stderr)
        return 2

    print(f"插入 §{n}: {block[0][:90]}")

    # ⚠️ 只给**新插入**的节分配号 = 现有最大号 + 1；**不动任何既有节的号**。
    # （2026-11-27 教训：全局重排 1..N 会把历史缺口 §43/§89 一起"填平"，
    #   还会让所有外部 `§N.M` 引用集体失效 —— 这里必须保守。）
    new_num = max((x for x, _ in cur), default=0) + 1
    # ⚠️ 只重编**新插入那一块**（按位置），绝不用 {旧号: 新号} 去映射整个文件 ——
    #    否则会命中既有同名号（2026-11-27 事故：T71 的节原本也叫 §120，映射把 T74 的 §120 一起改掉了）
    new_lines = renumber([[n, block]], {n: new_num})[0]
    while len(new_lines) > 1 and new_lines[-1] == '' and new_lines[-2] == '':
        new_lines.pop()
    if not new_lines or new_lines[-1] != '':
        new_lines.append('')

    blocks_out = [[num, list(lines)] for num, lines in cur]
    if blocks_out:
        if blocks_out[-1][1] and blocks_out[-1][1][-1] != '':
            blocks_out[-1][1].append('')
    elif pre and pre[-1] != '':
        pre = list(pre) + ['']
    blocks_out.append([new_num, new_lines])
    # 顺序 = 既有节原序 + 新节（不排序，避免把历史缺口"填平"）
    text = '\n'.join(pre + [l for _num, lines in blocks_out for l in lines])
    if a.dry_run:
        print("(--dry-run，未写盘)")
        return 0
    open(a.path, 'w', encoding='utf-8').write(text)
    print(f"已写入：{len(blocks_out)} 节；新节号 §{new_num}")
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
