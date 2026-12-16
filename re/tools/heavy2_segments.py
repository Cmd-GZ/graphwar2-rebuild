#!/usr/bin/env python3
"""heavy2_segments.py —— 段表校验 + 标注（T115，`docs/06-verification.md` (6-162) 用）。

输入：`fixtures/f3_heavy2_segdef.txt`（**人写的段边界 + 语义 + 证据档**，格式见下），
输出：`fixtures/f3_heavy2_segments.tsv`（机算 `n_insn` / `n_block` / SCC / calls，人写的语义照抄）。

作用是让预注册的 **J1 / J2** 变成机核：

* **J1**：相邻段不重叠、并集 == 整个 FDE（`--check` 不通过就非 0 退出）；
* **J2**：块数 / 指令数 / SCC 数由 `heavy2_bbmap.build_cfg` 现算，可重跑比对。

段定义文件格式（`#` 注释、空行忽略）：

    FUNC <hex vaddr>
    SEG <id> <start> <end>
      sem  <一句话语义（中文，不许空）>
      grade <逐位|观测|推断|未知>
      note <缺什么 / 依据（可多行）>
    END

用法：
    .reference/venv/bin/python tools/heavy2_segments.py --segdef fixtures/f3_heavy2_segdef.txt --check
    .reference/venv/bin/python tools/heavy2_segments.py --segdef fixtures/f3_heavy2_segdef.txt \\
        --tsv fixtures/f3_heavy2_segments.tsv
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import heavy2_bbmap as B  # noqa: E402

GRADES = ("逐位", "观测", "推断", "未知")


def parse(path):
    funcs = []
    cur = None
    seg = None
    for ln, line in enumerate(open(path, encoding="utf-8"), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split()
        if parts[0] == "FUNC":
            cur = dict(va=int(parts[1], 16), segs=[])
            funcs.append(cur)
            seg = None
        elif parts[0] == "SEG":
            seg = dict(id=parts[1], start=int(parts[2], 16), end=int(parts[3], 16),
                       sem="", grade="", notes=[])
            cur["segs"].append(seg)
        elif parts[0] == "sem":
            seg["sem"] = s[3:].strip()
        elif parts[0] == "grade":
            seg["grade"] = parts[1]
            if seg["grade"] not in GRADES:
                raise SystemExit(f"{path}:{ln}: grade 只能是 {GRADES}，收到 {seg['grade']!r}")
        elif parts[0] == "note":
            seg["notes"].append(s[4:].strip())
        elif parts[0] == "END":
            seg = None
        else:
            raise SystemExit(f"{path}:{ln}: 不认识的指令 {parts[0]!r}")
    return funcs


def check(funcs):
    bad = 0
    for f in funcs:
        va = f["va"]
        ex = B.Ctx().fde_extent(va)
        if not ex:
            print(f"!! {va:#x} 不在任何 FDE 里")
            bad += 1
            continue
        st, en = ex
        segs = sorted(f["segs"], key=lambda x: x["start"])
        if not segs:
            print(f"!! {va:#x} 没有段")
            bad += 1
            continue
        if segs[0]["start"] != st:
            print(f"!! {va:#x} 首段起点 {segs[0]['start']:#x} != FDE 起点 {st:#x}")
            bad += 1
        if segs[-1]["end"] != en:
            print(f"!! {va:#x} 末段终点 {segs[-1]['end']:#x} != FDE 终点 {en:#x}")
            bad += 1
        for a, b in zip(segs, segs[1:]):
            if a["end"] != b["start"]:
                print(f"!! {va:#x} {a['id']} 与 {b['id']} 之间 "
                      f"{a['end']:#x}..{b['start']:#x} {'重叠' if a['end']>b['start'] else '断口'}")
                bad += 1
        for s in segs:
            if not (st <= s["start"] < s["end"] <= en):
                print(f"!! {va:#x} {s['id']} 范围 {s['start']:#x}..{s['end']:#x} 越出 FDE")
                bad += 1
            if not s["sem"]:
                print(f"!! {va:#x} {s['id']} 没有语义（sem 为空）")
                bad += 1
            if not s["grade"]:
                print(f"!! {va:#x} {s['id']} 没有证据档（grade 为空）")
                bad += 1
            if s["grade"] in ("推断", "未知") and not s["notes"]:
                print(f"!! {va:#x} {s['id']} 档位={s['grade']} 但没写缺什么（note 为空）")
                bad += 1
    return bad


def annotate(funcs):
    ctx = B.Ctx()
    rows = []
    for f in funcs:
        va = f["va"]
        st, en = ctx.fde_extent(va)
        insns, blocks, jt = B.build_cfg(ctx, st, en)
        loops, owner = B.scc_loops(blocks)
        loop_id = {}
        for k, c in enumerate(loops):
            for b in c:
                loop_id[b] = k
        name = ctx.name_of(va) or "?"
        for s in f["segs"]:
            a, b = s["start"], s["end"]
            ni = sum(1 for i in insns if a <= i.address < b)
            nb = sum(1 for x in blocks if a <= x["start"] < b)
            lp = sorted({loop_id[x["start"]] for x in blocks
                         if a <= x["start"] < b and x["start"] in loop_id})
            calls = []
            for x in blocks:
                if not (a <= x["start"] < b):
                    continue
                for ca, cm, tgt, kind in B.annotate_calls(ctx, x["body"]):
                    if cm != "call":
                        continue
                    calls.append(ctx.label(tgt) if tgt else kind)
            rows.append(dict(
                func=f"{va:#x}", name=name, seg=s["id"], start=f"{a:#x}", end=f"{b:#x}",
                size=str(b - a), n_insn=str(ni), n_block=str(nb),
                loops=",".join(f"L{k}" for k in lp),
                calls=";".join(dict.fromkeys(calls)),
                sem=s["sem"], grade=s["grade"],
                note=" | ".join(s["notes"]),
            ))
    return rows


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--segdef", default=os.path.join(MAIN, "fixtures", "f3_heavy2_segdef.txt"))
    ap.add_argument("--tsv", default=None)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    funcs = parse(args.segdef)
    bad = check(funcs)
    if not args.quiet:
        for f in funcs:
            ex = B.Ctx().fde_extent(f["va"])
            print(f"# {f['va']:#x} FDE {ex[0]:#x}..{ex[1]:#x}  段数 {len(f['segs'])}")
    if args.check:
        print("J1/J2 段表校验:", "OK" if bad == 0 else f"{bad} 处错误")
        return 1 if bad else 0
    if bad:
        print(f"!! 段表有 {bad} 处错误，先修段定义")
        return 1
    rows = annotate(funcs)
    cols = ["func", "name", "seg", "start", "end", "size", "n_insn", "n_block",
            "loops", "calls", "sem", "grade", "note"]
    if args.tsv:
        with open(args.tsv, "w", encoding="utf-8") as fh:
            fh.write("\t".join(cols) + "\n")
            for r in rows:
                fh.write("\t".join(r[c] for c in cols) + "\n")
        print(f"# tsv -> {args.tsv}  ({len(rows)} 行)")
    else:
        for r in rows:
            print("\t".join(r[c] for c in cols))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
