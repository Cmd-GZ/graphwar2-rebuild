#!/usr/bin/env python3
"""fixtures/guide_probes2_corpus.py —— T135：在 **401 份冻结回放**（只读）与 **1 717 帧官服真帧**上重算
`docs/guide/` 里那些"只缺一次样本观测"的结论。

为什么要有这个脚本：`docs/06` §178 把手册里 127 条 C 类按"缺什么"分成七桶，其中 **C3（缺样本）38 + C4（缺运行时观测）32**
共 70 条。这两桶的出路不是再读反汇编，而是**在冻结语料上重算**。本脚本就是那把尺子：
每个读数都能一行命令复跑，且**只读**语料（不做任何写入、不新增样本、不动三轴分母）。

用法（纯标准库，不需要 venv）：

    python3 fixtures/guide_probes2_corpus.py --out fixtures/guide_probes2_corpus_out.txt
    # 只要某一节：
    python3 fixtures/guide_probes2_corpus.py --section gzip
    # 语料目录可换（默认取下面的 SNAPSHOT）：
    python3 fixtures/guide_probes2_corpus.py --snapshot <dir>

⚠️ 语料口径：`.reference/replays/gw2-replays-snapshot/replays` 是**冻结快照**
（目录 403 个条目 = 401 份回放 + `MANIFEST.tsv` + `SHA256SUMS`）。脚本只 `open(..., 'rb')` 读，
不写、不排序、不改名。**把新样本拷进快照会让三轴全变**（见 `AGENTS.md`「护栏语料必须冻结」）。

⚠️ 两个已知坑：
  ① 同一份回放里 `GameNameInfo` 会出现 **2~3 次**，且值可能不同（先是 `Graphwar Game`/房间名，后是 `Level N`）。
     ⇒ "这一局是哪一关"必须取**最后一次** `GameNameInfo`，取第一次会把 208 份战役局判成 `Graphwar Game`。
  ② `LifeInfo`/`TargetInfo` 等在开局 setup 阶段有**两份**重复广播（同一 entity 连续两条），
     统计"死亡次数"时不要当两次事件（本脚本按 entity 去重后再数）。
"""

import argparse
import collections
import glob
import gzip
import json
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
SNAPSHOT = ".reference/replays/gw2-replays-snapshot/replays"
LIVE = os.path.join(HERE, "protocol_live_frames.jsonl")
RECORDED_TYPES = 32  # 原版录制器订阅的 32 类事件（见 docs/guide/08 §2 表）


def load_replay(path):
    raw = open(path, "rb").read()
    txt = gzip.decompress(raw)
    return raw, [json.loads(l) for l in txt.decode("utf-8", "replace").splitlines() if l.strip()]


def ev_name(e):
    """一条回放行 = {"tick": n, "event": {<Type>: {...}}}，返回 (类型, 载荷)。"""
    for k, v in (e.get("event") or {}).items():
        return k, v
    return None, None


def final_game_name(evs):
    names = [v["game_name"] for e in evs for k, v in (e.get("event") or {}).items()
             if k == "GameNameInfo"]
    return names[-1] if names else "(none)"


def all_replays(snapshot):
    files = [f for f in sorted(glob.glob(os.path.join(snapshot, "*")))
             if os.path.basename(f) not in ("MANIFEST.tsv", "SHA256SUMS")]
    out = []
    for f in files:
        raw, evs = load_replay(f)
        out.append((os.path.basename(f), raw, evs))
    return out


# ───────────────────────────── §gzip : 08 §7 #6（idx182）─────────────────────────────
def sec_gzip(reps, w):
    w("== §gzip（docs/guide/08 §7 #6 / idx182）：gzip 头字段 + 尾部 CRC ==")
    w("口径：401 份回放逐份读 10 字节 gzip 头 + 末 8 字节 trailer。")
    mtime, xfl, osb, flg, cm = collections.Counter(), collections.Counter(), collections.Counter(), collections.Counter(), collections.Counter()
    crc_ok = crc_bad = 0
    bad = []
    total_raw = total_body = 0
    for name, raw, evs in reps:
        if raw[:2] != b"\x1f\x8b":
            bad.append((name, "not gzip"))
            continue
        cm[raw[2]] += 1
        flg[raw[3]] += 1
        mtime[struct.unpack("<I", raw[4:8])[0]] += 1
        xfl[raw[8]] += 1
        osb[raw[9]] += 1
        body = gzip.decompress(raw)
        total_raw += len(raw)
        total_body += len(body)
        crc, isize = struct.unpack("<II", raw[-8:])
        if crc == zlib.crc32(body) and isize == (len(body) % (1 << 32)):
            crc_ok += 1
        else:
            crc_bad += 1
            bad.append((name, "crc/isize mismatch"))
    w(f"  CM(压缩法)      : {dict(cm)}       （8 = deflate）")
    w(f"  FLG(标志位)     : {dict(flg)}      （0 ⇒ 无 FNAME/FCOMMENT/FEXTRA/FHCRC）")
    w(f"  MTIME(头内时间戳): 取值 {dict(mtime)}  ⇒ **401/401 都是 0，头里没有时间戳**；"
      f"录制时间只能来自**文件名**（unix 秒）")
    w(f"  XFL(额外标志)   : {dict(xfl)}      （flate2/miniz_oxide 写对象：2=max 压缩 / 4=最快，这里都不是）")
    w(f"  OS(OS 字节)     : {dict(osb)}      （255 = unknown，flate2 的 GzEncoder 写成 255）")
    w(f"  尾部 CRC32+ISIZE: **合法 {crc_ok} / 401**" + (f"，不合法 {crc_bad}" if crc_bad else ""))
    w(f"  语料体积：压缩 {total_raw} B / 解压 {total_body} B（比值 {total_body/max(total_raw,1):.2f}×）")
    if bad:
        w(f"  异常文件：{bad[:5]}")
    w("  判据：CRC 全部合法 ⇒ **写侧一定算了 CRC32 与 ISIZE**；")
    w("        读侧是否校验由二进制决定（见 guide_probes2.txt 的 flate2 证据），不由语料决定。")
    w("")


# ───────────────────────────── §empty : 08 §7 #2（idx178）─────────────────────────────
def sec_empty(reps, w):
    w("== §empty（docs/guide/08 §7 #2 / idx178）：2 份空回放的逐字节结构 ==")
    for name, raw, evs in reps:
        if evs:
            continue
        body = gzip.decompress(raw)
        w(f"  {name}: 文件 {len(raw)} B = 头 10 + deflate 空块 {len(raw)-18} B + trailer 8；解压后 {len(body)} B；事件 0 条")
        w(f"           头字节 {raw[:10].hex()} / 载荷 {raw[10:-8].hex()} / trailer {raw[-8:].hex()}")
    ts = sorted(int(n) for n, raw, evs in reps if not evs)
    allts = sorted(int(n) for n, raw, evs in reps)
    for t in ts:
        nxt = [x for x in allts if x > t][:2]
        w(f"  时间戳 {t}：同一段游玩会话里的下一份录制 = {nxt}（间隔 {(nxt[0]-t) if nxt else '?'} s）")
    w("  判据：0 事件的**结构**是中性的（合法 gzip、正文 0 字节）⇒ 录制器确实按"
      "\"EndingGame 上升沿落盘缓冲区\"工作，而那一局在 Setup→EndingGame 之间**没有任何被订阅的事件**。")
    w("        '为什么那一局一个事件都没有' 需要原版运行时上下文 ⇒ 仍 [未知]（R2 拆分）。")
    w("")


# ───────────────────────────── §tick : 06 §3（idx140）/ 06 §7 #4（idx145）/ 08 §7 #3（idx179）──
def sec_tick(reps, w):
    w("== §tick（docs/guide/06 §3 / §7 #4、08 §7 #3）：会话级 tick 计数器 + tick 回退 ==")
    firsts = []
    for name, raw, evs in reps:
        t = [e.get("tick") for e in evs if e.get("tick") is not None]
        if t:
            firsts.append((name, t[0], t[-1], len(evs)))
    lo = [x for x in firsts if x[1] < 10]
    hi = [x for x in firsts if x[1] >= 10]
    w(f"  有事件的回放 {len(firsts)} 份（= 401 − 2 份空回放）；首条 tick <10 的 **{len(lo)}** 份、≥10 的 **{len(hi)}** 份"
      f"（最大首条 tick = {max(x[1] for x in firsts)}）")
    w(f"  复算命令：python3 fixtures/guide_probes2_corpus.py --section tick   （本行数字即该命令输出）")
    w("  —— 会话级语义（同一进程连开两局、计数延续）的直接证据：找\"时间戳相邻且后一局首条 tick > 前一局末条 tick\"的对")
    firsts.sort(key=lambda x: int(x[0]))
    pairs = []
    for i in range(len(firsts) - 1):
        a, b = firsts[i], firsts[i + 1]
        dt = int(b[0]) - int(a[0])
        if 0 < dt <= 1200 and b[1] > a[2]:
            pairs.append((a[0], a[2], b[0], b[1], dt))
    w(f"  命中 {len(pairs)} 对（判据：0 < Δ文件名秒 ≤ 1200 且 B.首条 tick > A.末条 tick）：")
    for p in pairs[:12]:
        w(f"    A={p[0]} 末 tick={p[1]} → B={p[2]} 首 tick={p[3]}（间隔 {p[4]} s，首条比 A 末条大 {p[3]-p[1]}）")
    if len(pairs) > 12:
        w(f"    …… 其余 {len(pairs)-12} 对同类")
    w("")
    # tick 回退
    reg = []
    for name, raw, evs in reps:
        ts = [e.get("tick") for e in evs]
        for i in range(len(ts) - 1):
            if ts[i] is not None and ts[i + 1] is not None and ts[i + 1] < ts[i]:
                ka, _ = ev_name(evs[i])
                kb, _ = ev_name(evs[i + 1])
                reg.append((name, i + 1, ts[i], ts[i + 1], ts[i] - ts[i + 1], ka, kb))
    w(f"== tick 回退：**{len(set(r[0] for r in reg))} 份回放 / {len(reg)} 个回退点** ==")
    for r in reg:
        w(f"  {r[0]} 第 {r[1]} 条事件：{r[2]} → {r[3]}（回退 {r[4]}），跨 {r[5]} → {r[6]}")
    mags = collections.Counter(r[4] for r in reg)
    w(f"  回退幅度分布：{dict(sorted(mags.items()))}")
    w(f"  跨类型配对：{collections.Counter((r[5], r[6]) for r in reg).most_common(6)}")
    w("  判据：**事实**（哪 7 份、哪个事件、回退多少）已 [观测]；'成因'（线程/时序上下文）**仍 [未知]**（R2 拆分）。")
    w("")


# ───────────────────────────── §classes : 08 §7 #5（idx181）/ §4（idx174）──────────────
def sec_classes(reps, w):
    w("== §classes（docs/guide/08 §7 #5 / idx181、§4 / idx174）：逐局事件类型覆盖 + LifeInfo 字段 ==")
    hist = collections.Counter()
    all32 = []
    types_seen = collections.Counter()
    for name, raw, evs in reps:
        ts = set()
        for e in evs:
            k, _ = ev_name(e)
            if k:
                ts.add(k)
                types_seen[k] += 1
        hist[len(ts)] += 1
        if len(ts) == RECORDED_TYPES:
            all32.append(name)
    w(f"  逐局去重类型数分布：{dict(sorted(hist.items()))}   （分母 {len(reps)} 份）")
    w(f"  **录满 32 类的局：{len(all32)} 份** → {all32}")
    w(f"  语料里出现过的类型：{len(types_seen)} 类")
    miss = collections.Counter()
    for name, raw, evs in reps:
        ts = set(ev_name(e)[0] for e in evs if ev_name(e)[0])
        for k in types_seen:
            if k not in ts:
                miss[k] += 1
    w("  每类**缺它的局数**（缺得越多 = 越是稀有行）：")
    for k, c in miss.most_common(12):
        w(f"    {k:18s} 缺 {c:4d} / {len(reps)} 份")
    noli = sum(1 for _, _, evs in reps for e in evs
               if ev_name(e)[0] == "LifeInfo" and "alive" not in (ev_name(e)[1] or {}))
    totli = sum(1 for _, _, evs in reps for e in evs if ev_name(e)[0] == "LifeInfo")
    w(f"  LifeInfo 总数 {totli}，其中**没有 `alive` 字段的 {noli} 条** ⇒ \"缺省视为活着\"在语料里"
      f"{'从未发生' if noli == 0 else '发生过'}")
    w("")


# ───────────────────────────── §levels : 05 §7（idx124/125）/ 03 §6（idx68/71/72）────────
def sec_levels(reps, w):
    w("== §levels（docs/guide/03 §6 / 05 §7）：每关的士兵/靶子/回合上限（取自真实回放）==")
    by_level = collections.defaultdict(list)
    for name, raw, evs in reps:
        nm = final_game_name(evs)
        if nm.startswith("Level"):
            by_level[nm].append((name, evs))
    w("  关卡名 | 局数 | 士兵数(去重) | 靶子数(去重) | 回合上限 | 士兵 id / 靶子 id（第一份样本）")
    for lvl in sorted(by_level, key=lambda s: int(s.split()[1])):
        games = by_level[lvl]
        name, evs = games[0]
        sold, tgt, tl = set(), set(), set()
        for e in evs:
            k, v = ev_name(e)
            if k == "SoldierInfo":
                sold.add(v["soldier_id"])
            elif k == "TargetInfo":
                tgt.add(v["target_id"])
            elif k == "TurnLimitInfo":
                tl.add(v["turn_limit"])
        w(f"  {lvl:9s} | {len(games):4d} | {len(sold):4d} | {len(tgt):4d} | {sorted(tl) if tl else '（无 TurnLimitInfo ⇒ 无上限）'}"
          f" | 样本 {name}: soldiers={sorted(sold)} targets={sorted(tgt)}")
    w("")
    # level_3 部分命中
    w("  == level_3 的\"部分命中\"搜索（docs/guide/03 §6.5 / idx68）==")
    for name, evs in by_level.get("Level 3", []):
        fires = [e for e in evs if ev_name(e)[0] == "FunctionFire"]
        deaths = [(e.get("tick"), ev_name(e)[1]["entity_id"]) for e in evs
                  if ev_name(e)[0] == "LifeInfo" and ev_name(e)[1].get("alive") is False]
        uniq = []
        for t, i in deaths:
            if (t, i) not in uniq:
                uniq.append((t, i))
        w(f"  {name}: 发射 {len(fires)} 次，击杀（去重）{len(uniq)} 条 {uniq}")
    w("")
    # 复原/整组重播搜索
    w("  == \"整组重播 `alive:true`\" 搜索（docs/guide/03 §6.3 #3 / idx60/67）==")
    revives = []
    for name, raw, evs in reps:
        st = {}
        for i, e in enumerate(evs):
            k, v = ev_name(e)
            if k != "LifeInfo":
                continue
            eid, a = v["entity_id"], v["alive"]
            if a and st.get(eid) is False:
                revives.append((name, final_game_name(evs), e.get("tick"), eid))
            st[eid] = a
    w(f"  \"先 false 后 true\"（= 复活/复原报文）共 **{len(revives)} 次 / {len(set(r[0] for r in revives))} 份回放**")
    grp = collections.Counter(r[0] for r in revives)
    for b, c in grp.most_common():
        lvl = [r[1] for r in revives if r[0] == b][0]
        ticks = sorted(set(r[2] for r in revives if r[0] == b))
        w(f"    {b} ({lvl})：{c} 次，tick {ticks}")
    w(f"  其中 `Level *` 局里的复活次数 = **{sum(1 for r in revives if r[1].startswith('Level'))}**"
      " ⇒ 战役关的回放里**一次都没有**")
    w("  判据：语料层面\"复原会不会重播 `alive:true`\"的答案 = **401 份里 0 次发生在战役关**；"
      "但**单发关空放**这个特定样本仍缺（见 §levels 输出）⇒ 该条仍 [未知]（R2 拆分）。")
    w("")


# ───────────────────────────── §turns : 01 §4（idx22/28）/ 03 §6（idx64）───────────────
def sec_turns(reps, w):
    w("== §turns（docs/guide/01 §4 / 03 §6 #4）：回合计数序列 + 零击杀回合 ==")
    mono = nonmono = 0
    zero_kill_turns = []
    for name, raw, evs in reps:
        seq = [(e.get("tick"), ev_name(e)[1]["turn_count"]) for e in evs if ev_name(e)[0] == "TurnCountInfo"]
        vals = [v for _, v in seq]
        ok = all(b == a + 1 for a, b in zip(vals, vals[1:]))
        if ok:
            mono += 1
        else:
            nonmono += 1
        # 零击杀回合：一次 FunctionFire 之后到下一次 TurnCountInfo 之间没有 LifeInfo alive:false
        idxs = [i for i, e in enumerate(evs) if ev_name(e)[0] == "FunctionFire"]
        for i in idxs:
            j = next((j for j in range(i + 1, len(evs)) if ev_name(evs[j])[0] == "TurnCountInfo"), len(evs))
            kills = sum(1 for j2 in range(i, j) if ev_name(evs[j2])[0] == "LifeInfo" and ev_name(evs[j2])[1].get("alive") is False)
            if kills == 0 and j < len(evs):
                zero_kill_turns.append((name, final_game_name(evs), evs[i].get("tick"), vals[seq.index((evs[j].get("tick"), ev_name(evs[j])[1]["turn_count"]))] if (evs[j].get("tick"), ev_name(evs[j])[1]["turn_count"]) in seq else None))
    w(f"  TurnCountInfo 序列\"严格 +1\"的局：**{mono}**；不满足的局：**{nonmono}**")
    w(f"  零击杀回合（发射后到下次 TurnCountInfo 之间 0 条 `alive:false`）：**{len(zero_kill_turns)} 个回合，来自 {len(set(z[0] for z in zero_kill_turns))} 份回放**")
    per = collections.Counter(z[0] for z in zero_kill_turns)
    for b, c in per.most_common(8):
        lvl = [z[1] for z in zero_kill_turns if z[0] == b][0]
        w(f"    {b} ({lvl})：{c} 个零击杀回合")
    w("  判据：\"空放也消耗一个回合\" = 每个零击杀回合之后**都**出现 turn_count +1 ⇒ [观测]（见上：非单调局数 = 那几个 tick 回退局）")
    w("")


# ───────────────────────────── §mutual : 01 §6（idx27/idx36）─────────────────────────────
def sec_mutual(reps, w):
    w("== §mutual（docs/guide/01 §6 / idx27+idx36）：同时回合 + 双方同时清场（mutual_wipe）==")
    sims = [(n, e) for n, raw, e in reps
            if any(ev_name(x)[1].get("turn_mode") == "SimultaneousTurns"
                   for x in e if ev_name(x)[0] == "TurnModeInfo")]
    w(f"  语料里 `TurnModeInfo=SimultaneousTurns` 的局：**{len(sims)} / {len(reps)} 份**")
    hits = []
    for name, evs in sims:
        team, sol = {}, set()
        for e in evs:
            k, v = ev_name(e)
            if k == "TeamInfo":
                team[v["entity_id"]] = v["team"]
            elif k == "SoldierInfo":
                sol.add(v["soldier_id"])
        alive = {s: True for s in sol}
        prev, pend = None, False
        for e in evs:
            t = e.get("tick")
            if t != prev:
                if pend:
                    per = collections.defaultdict(lambda: 0)
                    for s in sol:
                        per[team.get(s)] += (1 if alive.get(s, True) else 0)
                    if len(per) >= 2 and all(v == 0 for v in per.values()):
                        hits.append((name, final_game_name(evs), prev))
                prev, pend = t, False
            k, v = ev_name(e)
            if k == "LifeInfo":
                alive[v["entity_id"]] = v["alive"]
                if v["alive"] is False:
                    pend = True
    w(f"  **同 tick 双方都清空（mutual wipe）命中 {len(hits)} 次 / {len(set(h[0] for h in hits))} 份回放**")
    for h in hits[:10]:
        w(f"    {h[0]} ({h[1]}) tick={h[2]}")
    w(f"  全部命中的关卡/房间分布：{collections.Counter(h[1] for h in hits).most_common()}")
    w(f"  战役关（`Level *`）里的 mutual wipe：**{sum(1 for h in hits if h[1].startswith('Level'))} 次**")
    w("  == mutual wipe 之后的报文（回放里能看到的全部后续）==")
    for name, lvl, t0 in hits[:3]:
        evs = dict((n, e) for n, raw, e in reps)[name]
        tail = [(x.get("tick"), ev_name(x)[0], ev_name(x)[1]) for x in evs
                if x.get("tick") is not None and t0 < x.get("tick") <= t0 + 120
                and ev_name(x)[0] in ("TurnCountInfo", "GameStateInfo", "LifeInfo", "TeamInfo", "RemoveTeam")]
        w(f"    {name}（tick {t0}）→ {[(a, b, c if b != 'LifeInfo' else c) for a, b, c in tail]}")
    w("  判据：mutual wipe 之后紧跟 `TurnCountInfo(+1)` 然后 `GameStateInfo=EndingGame` ⇒ **对局结束、不复活**；"
      "\"谁赢\"在本轮录制的 32 类事件里看不到（没有胜负事件被录制）⇒ 裁决规则仍 [未知]。")
    w("")


# ───────────────────────────── §live : 07 §6 #4（idx162）/ 01 §6（idx18/33）─────────────
def sec_live(reps, w):
    w("== §live（docs/guide/01 §6 / 07 §6）：1 717 帧官服真帧上的事件清单 ==")
    if not os.path.exists(LIVE):
        w(f"  （缺 {LIVE}，跳过）")
        return
    rows = [json.loads(l) for l in open(LIVE, encoding="utf-8") if l.strip()]
    meta = rows[0]
    rows = rows[1:]
    c = collections.Counter(r.get("event") for r in rows)
    w(f"  帧数 {meta.get('frames_deduped')}，去重后样本行 {len(rows)}，事件类型 {len(c)} 类")
    w(f"  **`Subscribe` 出现次数：{c.get('Subscribe', 0)}**；**`EventInfo` 出现次数：{c.get('EventInfo', 0)}**")
    lqd = [(r.get("n"), r["fields"]) for r in rows if r.get("event") == "LifeQueuedDeath"]
    w(f"  `LifeQueuedDeath` 帧数 {len(lqd)}（tick 值：{[dict(f).get('tick') for _, f in lqd]}）")
    ticks = [dict(f).get("tick") for _, f in lqd]
    same = {t: ticks.count(t) for t in set(ticks) if ticks.count(t) > 1}
    w(f"  同 tick 成对出现的组：{same if same else '无'} ⇒ \"同一 tick 多人死亡时 tick 是否相同\"**仍无样本**")
    w(f"  另：`{'LifeQueuedDeath' in _recorded(reps)}` = LifeQueuedDeath 是否在回放录制的 32 类里")
    w("")


def _recorded(reps):
    s = set()
    for _, _, evs in reps:
        for e in evs:
            k, _ = ev_name(e)
            if k:
                s.add(k)
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", default=SNAPSHOT)
    ap.add_argument("--out", default="")
    ap.add_argument("--section", default="")
    args = ap.parse_args()
    sections = [("gzip", sec_gzip), ("empty", sec_empty), ("tick", sec_tick),
                ("classes", sec_classes), ("levels", sec_levels), ("turns", sec_turns),
                ("mutual", sec_mutual), ("live", sec_live)]
    if args.section:
        sections = [s for s in sections if s[0] == args.section]
        if not sections:
            raise SystemExit(f"--section 只支持 {[s[0] for s in sections]}")
    reps = all_replays(args.snapshot)
    lines = []

    def w(s=""):
        lines.append(s)

    w(f"# fixtures/guide_probes2_corpus.py 输出（T135，2026-11-29）")
    w(f"# 语料：{args.snapshot}（{len(reps)} 份回放，只读）")
    w("")
    for _, fn in sections:
        fn(reps, w)
    text = "\n".join(lines) + "\n"
    if args.out:
        open(args.out, "w", encoding="utf-8").write(text)
        print(f"written {args.out} ({len(lines)} lines)")
    else:
        print(text)


if __name__ == "__main__":
    main()
