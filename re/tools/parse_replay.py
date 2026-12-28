#!/usr/bin/env python3
"""解析 Graphwar II 的 replay 文件（gzip + JSONL）。

replay 存在 `user://replays/<unix 时间戳>`，`user://` 在 Godot 4 里映射到
`$XDG_DATA_HOME/godot/app_userdata/<项目名>/`。

每行是一个事件：`{"event": {"<EventName>": {...}}, "tick": N}`。
"""
import collections
import gzip
import json
import sys


def load(path):
    """读出所有事件；自动处理 gzip。"""
    with open(path, "rb") as f:
        head = f.read(2)
    opener = gzip.open if head == b"\x1f\x8b" else open
    events = []
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


def summarize(events):
    kinds = collections.Counter()
    for e in events:
        ev = e.get("event") or {}
        for k in ev:
            kinds[k] += 1
    ticks = [e.get("tick", 0) for e in events]
    print(f"事件总数 {len(events)}，tick 范围 {min(ticks) if ticks else 0} … {max(ticks) if ticks else 0}")
    for k, v in kinds.most_common():
        print(f"  {k:28s} {v}")


def functions(events):
    """抽出 AI/玩家发出的所有函数文本。"""
    out = []
    for e in events:
        ev = e.get("event") or {}
        for name in ("FunctionFire", "FunctionInfo", "FunctionPoints"):
            if name in ev:
                payload = ev[name]
                text = payload.get("function") or payload.get("function_text")
                if text:
                    out.append((e.get("tick"), name, text,
                                payload.get("owner_id"), payload.get("soldier_id")))
    return out


def fired_functions(events):
    """按文件顺序，给每条 FunctionFire 配对同回合、同士兵的最近一条 FunctionInfo。

    tick 是通知的记录时标，info_tick 是此前更新的记录时标。function 取原文，
    空串按原样保留，未找到更新时为 None。通知可能在计算开始后才发出，
    也可能在通知后继续编辑。不能据此确定按键时刻或最终弹道。
    """
    latest = {}
    out = []
    for e in events:
        ev = e.get("event") or {}
        # TurnInfo 可以同回合逐人发布。进入计算时还会补发 FunctionFire。
        if "TurnCountInfo" in ev:
            latest.clear()
        elif "GameStateInfo" in ev:
            state = ev["GameStateInfo"].get("game_state")
            if state not in ("CalculatingResults", "SynchronizingResults", "ExecutingResults"):
                latest.clear()
        elif "EntityRemoved" in ev:
            latest.pop(ev["EntityRemoved"].get("entity_id"), None)
        elif "FunctionInfo" in ev:
            fi = ev["FunctionInfo"]
            if fi.get("owner_id") is not None and isinstance(fi.get("function"), str):
                latest[fi["owner_id"]] = (e.get("tick"), fi)
        elif "FunctionFire" in ev:
            soldier = ev["FunctionFire"].get("soldier_id")
            info_tick, info = latest.get(soldier, (None, {}))
            out.append({
                "tick": e.get("tick"),
                "soldier_id": soldier,
                "info_tick": info_tick,
                "owner_id": info.get("owner_id"),
                "function": info.get("function"),
            })
    return out


if __name__ == "__main__":
    import argparse
    import glob
    import os

    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+", help="replay 文件或目录")
    ap.add_argument("--functions", action="store_true", help="列出 FunctionFire 通知及该士兵本回合此前的最后一条更新")
    ap.add_argument("--corpus", metavar="OUT", help="按文件汇总通知与此前原文，写成 JSON。缺少更新时原文为 null")
    args = ap.parse_args()

    files = []
    for p in args.paths:
        files.extend(sorted(glob.glob(os.path.join(p, "*"))) if os.path.isdir(p) else [p])

    corpus = {}
    for f in files:
        if not os.path.isfile(f):
            continue
        try:
            evs = load(f)
        except Exception as e:  # 跳过坏文件
            print(f"跳过 {f}: {e}", file=sys.stderr)
            continue
        shots = fired_functions(evs)
        corpus[os.path.basename(f)] = shots
        print(f"\n=== {os.path.basename(f)}：{len(evs)} 个事件、{len(shots)} 条 FunctionFire 通知 ===")
        if args.functions:
            summarize(evs)
            for s in shots:
                text = json.dumps(s["function"], ensure_ascii=False)
                info_tick = s["info_tick"] if s["info_tick"] is not None else "未知"
                print(f"  FunctionFire tick={s['tick']} soldier_id={s['soldier_id']}  "
                      f"FunctionInfo tick={info_tick} function={text}")

    if args.corpus:
        with open(args.corpus, "w", encoding="utf-8") as f:
            json.dump(corpus, f, ensure_ascii=False, indent=1)
        n = sum(len(v) for v in corpus.values())
        print(f"\n汇总 {len(corpus)} 份文件、{n} 条 FunctionFire 通知 → {args.corpus}")
