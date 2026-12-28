#!/usr/bin/env python3
"""Audit F1/address pins against original types and reviewed function boundaries.

Recompute all 527 coverage rows first and require exact agreement with the
committed function ledger. Resolve the implementation selected by that ledger
(rather than reattaching the first documentary citation), collect symbol and
Location evidence, and apply explicit manual judgments. Current output never
includes historical projected scores. --check compares all three generated
files without writing; stale outputs cause a nonzero exit.

Type agreement alone does not establish full reconstruction. Known documentary
pins and partial/merged models are rejected by function_coverage.ADDR_MANUAL;
they stay visible in that ledger with the evidence gap. Historical decisions
remain here for provenance but do not enter the current F1/address audit.
"""

from __future__ import annotations

import argparse
import collections
import csv
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import function_coverage as fc            # noqa: E402  （被测工具，只读复用）

ROOT = fc.ROOT
OUT_TSV = "fixtures/impl_mismatch.tsv"
OUT_FAKE = "fixtures/impl_mismatch_fake.tsv"
OUT_SUMMARY = "fixtures/impl_mismatch_summary.txt"
BOUNDARY = "fixtures/boundary_audit.tsv"
COVERAGE_TSV = "fixtures/function_coverage.tsv"

# 预注册 §4：注释里**明确声明承接**该 vaddr 的关键词（命中任一 ⇒ declared-merge）
DECLARED_KEYS = ("原版边界", "接线形态", "共用的报文", "接缝", "真值在", "内联块", "内联副本",
                 "内联 copies", "的结束分支", "共用")

# ---------------------------------------------------------------------------
# L1 uses the symbol fields, independent of the Linux Location and manual decision.
def load_symtab_types(path=fc.DENOM_TSV):
    """Index Android 2.0.60 business symbols, preserving all generic instances."""
    mod2type = collections.defaultdict(set)
    type2mod = collections.defaultdict(set)
    methods = collections.defaultdict(dict)
    addresses = set()
    with open(os.path.join(ROOT, path), encoding="utf-8") as fh:
        reader = csv.DictReader((s for s in fh if s.strip() and not s.startswith("#")), delimiter="\t", quoting=csv.QUOTE_NONE)
        needed = {"android_addr", "module", "owner", "method", "form"}
        if not needed.issubset(reader.fieldnames or ()) or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError(f"{path}: invalid Android symbol columns")
        for row in reader:
            addr = row["android_addr"]
            if (None in row or None in row.values() or not re.fullmatch(r"0x[0-9a-f]+", addr)
                    or addr != hex(int(addr, 16)) or addr in addresses):
                raise ValueError(f"{path}: malformed or duplicate Android address {addr}")
            addresses.add(addr)
            if row["form"] != "business":
                continue
            mod, ty, method = row["module"], row["owner"], row["method"]
            if not all(re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", field) for field in (mod, ty, method)):
                raise ValueError(f"{path}: invalid symbol at {addr}")
            mod2type[mod].add(ty)
            type2mod[ty].add(mod)
            methods[mod, ty].setdefault(method, set()).add(addr)
    # Frozen image counts. Full name/size freshness is checked by global_triage.
    counts = (len(addresses), sum(len(s) for m in methods.values() for s in m.values()),
              sum(len(m) for m in methods.values()))
    if counts != (1244, 572, 445):
        raise ValueError(f"{path}: incomplete Android symbol index {counts}")
    return mod2type, type2mod, methods


def symbol_match(methods, owners, module, owner, name):
    """A matching family establishes neither the Linux address nor its body."""
    if not (module and owner and name):
        return "—", ()
    group = methods.get((module, owner))
    if group is None:
        return ("type-other-module" if owner in owners else "type-not-indexed"), ()
    hits = group.get(name, ())
    return ("ok" if hits else "mismatch"), tuple(sorted(hits, key=lambda addr: int(addr, 16)))


# ---------------------------------------------------------------------------
# 读已提交的 function_coverage.tsv（只读；用于复算一致性闸）
# ---------------------------------------------------------------------------
def load_committed_cov(path=COVERAGE_TSV):
    out = {}
    with open(os.path.join(ROOT, path), encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            c = line.rstrip("\n").split("\t")
            if len(c) < 10:
                continue
            out[c[0].lower()] = dict(name=c[1], name_src=c[2], module=c[3], ours_file=c[4],
                                     ours_loc=c[5], bucket=c[6], sub=c[7], pin=c[8],
                                     type_check=c[9])
    return out


def load_boundary_extra(path=BOUNDARY):
    """boundary_audit.tsv 的 11 列（工具 load_boundary() 只留了其中一部分）→ {addr: dict}"""
    out = {}
    with open(os.path.join(ROOT, path), encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            c = line.rstrip("\n").split("\t")
            if len(c) < 11:
                continue
            out[c[0].lower()] = dict(
                addr=c[0], name=c[1], name_src=c[2], loc_main_file=c[3],
                loc_main_lines=c[4], loc_main_anchors=c[5], loc_other_files=c[6],
                ours_file=c[7], ours_hit=c[8], verdict=c[9], basis=c[10])
    return out



# ---------------------------------------------------------------------------
# MANUAL：逐条人工裁决（**本表的理由就是判据**；机判与它冲突会打印出来）
#   addr -> (判定, pin_ok, 理由, 搬去哪 / 前置条件)
#     判定   : move（该搬）/ keep（不该搬）/ unjudged（判不了）/ fake（假抬）
#     pin_ok : ok = 落点就是该原版函数的实现 / wrong = 落点不是（假抬的落点）
# ---------------------------------------------------------------------------
MANUAL = {
    "0x518240": ("keep", "ok",
        "GraphwarGameClient::tick 在 +0x40 容器取 GraphwarTickHandler，释放容器借用，"
        "0x518297 调 0x519840。原版 tick 与外层 0x518400 的调用次序见 game_client_oracle.py", "—"),

    "0x518530": ("keep", "ok",
        "GraphwarModeManager::set_time_mode，0x49be4d 经 0x9bbfc8 调用。写 +0x18 后在 0x518569 发布 48。"
        "Android 0x497e44 的 Location 同为 :113，六档原版调用见 turn_manager_oracle.py", "—"),

    # 原版各实例通过真实 ClassId 初始化与调用点交叉核验，调试库按实际泛型签名检查。
    "0x3aafa0": ("keep", "ok",
        "GraphwarNodes::get_node_by_name::<VBoxContainer> → 0x3ab990 → 0x448320，7 个原版调用点。见 graphwar_nodes_oracle.py", "—"),
    "0x3ab190": ("keep", "ok",
        "GraphwarNodes::get_node_by_name::<Control> → 0x3acb00 → 0x448f90，17 个原版调用点。见 graphwar_nodes_oracle.py", "—"),
    "0x3ab0a0": ("keep", "ok",
        "GraphwarNodes::get_node_by_name::<GraphwarSetupControl> → 0x3ad220 → 0x448c20，3 个原版调用点。见 graphwar_nodes_oracle.py", "—"),
    "0x3ab590": ("keep", "ok",
        "GraphwarNodes::get_node_by_name::<GraphwarRootNode> → 0x3ae650 → 0x447bc0，24 个原版调用点。见 graphwar_nodes_oracle.py", "—"),
    # Linux 39 个独立 FDE，源码共享两个泛型方法。人工分组，不能用当前生成的台账自动放行。
    **{addr: ("keep", "ok", "WeakCaller::call，Location 17:28，转发 2 字。逐实例核对借用与弱引用生命周期，见 weak_caller_oracle.py", "—")
       for addr in (
           "0x3d10e0",
       )},
    **{addr: ("keep", "ok", "WeakCaller::call，Location 17:28，转发 1 字。逐实例核对借用与弱引用生命周期，见 weak_caller_oracle.py", "—")
       for addr in (
           "0x3d11d0", "0x3d12c0", "0x3d13b0", "0x3d1490", "0x3d1580", "0x3d1670",
           "0x3d1760", "0x3d1850", "0x3d1940", "0x3d1a30", "0x3d1b20", "0x3d1c10",
           "0x3d1d00", "0x3d1df0", "0x3d1ee0", "0x3d1fd0", "0x3d20c0", "0x3d21b0",
           "0x3d2340", "0x3d2430", "0x3d2520",
       )},
    **{addr: ("keep", "ok", "WeakCaller::call，Location 17:28，内联写 T+0x8b。逐实例核对借用与弱引用生命周期，见 weak_caller_oracle.py", "—")
       for addr in (
           "0x3d22a0",
       )},
    **{addr: ("keep", "ok", "WeakCaller::call_0，Location 11:28，转发 0 字。逐实例核对借用与弱引用生命周期，见 weak_caller_oracle.py", "—")
       for addr in (
           "0x3d2610", "0x3d26f0", "0x3d27d0", "0x3d28b0", "0x3d2990", "0x3d2a70",
           "0x3d2b50", "0x3d2c30", "0x3d2d10", "0x3d2df0", "0x3d2ed0", "0x3d2fb0",
           "0x3d3090", "0x3d3170", "0x3d3250", "0x3d3330",
       )},
    # ---- 假抬：落点是文档/元数据/验收用 fn，不是该原版函数 -----------------
    "0x3b0830": ("fake", "wrong",
                 "落点 `Command::evidence()` 是**指令地址元数据表**；原版 "
                 "`GraphwarRootNode::process_button_pressed`（131 KB 命令总线）的体没有落："
                 "12 键语义分散在 `Command` 枚举 + `_scaffold/root_wiring.rs`，**没有一个 fn 对应它**", "—"),
    "0x3dee00": ("fake", "wrong",
                 "落点 `GraphwarServerConnectionHandler::tick`（原版另一函数 0x459f20），"
                 "0x3dee00 只作为**被调者**出现在它的注释里；`handle_client_remote_event` 的候选真实现是"
                 "自由函数 `dispatch`，但**没有** 0x3dee00 的地址声明 ⇒ 无实现证据", "—"),
    "0x3e2830": ("fake", "wrong",
                 "落点 `kernel_push_position` 是**验收用生产端入口**，注释明写「本 crate 还没有那个模块」"
                 "⇒ 我方自己承认 `handle_server_remote_event` 没实现", "—"),
    "0x4500c0": ("fake", "wrong",
                 "落点 `gate_set_turn_mode` 是**验收用生产者**（只转调 TurnManager），注释明写"
                 "「本层还没有那些模块」⇒ `game_server_thread` 没实现", "—"),
    "0x466d20": ("fake", "wrong",
                 "落点 `GraphwarLevelManager::setup_level`（0x499740 关卡分派族，**另一个函数**）；"
                 "`GraphwarLevelGenerator::generate_level_custom` 无实现（本模块只落了 "
                 "`generate_terrain` 0x466c40 与几条闭包生成器）", "—"),
    "0x476730": ("fake", "wrong",
                 "落点与 0x4500c0 **同一条注释**（`gate_set_turn_mode`，验收用生产者，"
                 "「本层还没有那些模块」）⇒ **纠正 T132 §3.2**：这条不是「挂错到 impl EntityDrawer」，"
                 "而是**根本没有实现**（`impl EntityDrawer` 只是注释宿主）", "—"),
    "0x516970": ("fake", "wrong",
                 "落点 `add_bot_value` 是六条命令键 → 立即数的**元数据表**（doc: `add_bot_N` → "
                 "0x516970 收到的 u32），不是 `GraphwarGameClient::request_add_bot` 的体 ⇒ 没实现", "—"),
    # ---- 该搬：真实现存在，只是 impl 类型（或落点）不对 --------------------
    "0x3c1b40": ("move", "ok",
                 "`TeamTable::pick_team` 明写「分队判定（0x3c1b40）：照抄二进制的两条累加」= 真实现",
                 "impl GraphwarTeamManager::get_most_empty_team"
                 "（前置：类型改名 `TeamTable`→`GraphwarTeamManager`，同 T132 §4-A 手法；改名后 +1）"),
    "0x462c10": ("move", "ok",
                 "`TurnManager::turn_mode` 明写「GraphwarTurnManager::get_turn_mode（x86 0x462c10）」",
                 "impl GraphwarTurnManager::get_turn_mode"
                 "（前置：类型改名 `TurnManager`→`GraphwarTurnManager`；改名后 +1）"),
    "0x46f690": ("move", "wrong",
                 "落点贴到 `set_turn_count` 的文档（「panic 锚在 0x3e2830/0x46f690/0x4759f0 三处」一句）；"
                 "真实现 = `Match::begin_turn`，其注释明写「原版边界：`start_game`（0x46f690）… 我方："
                 "`Match::begin_turn`」",
                 "impl GraphwarGameStateManager（T132 §5 P1 顺带 +1，**零额外成本**）；"
                 "另需把 pin 改到 `begin_turn`（现 tsv 的落点列是错的）。"
                 "⚠ L2 **冲突**：Location 主文件 `graphwar_turn_manager.rs`（11 锚）vs "
                 "`graphwar_game_state_manager.rs`（10 锚）⇒ 文件归属本来无证据；"
                 "但类型由 L1（名字）+ 我方现落 `impl Match` 共同指向 GSM，P1 后自动变对"),
    "0x472400": ("move", "ok", "同名 `Match::set_turn_limit`（真值 0x472400 写 [self+0xc8]/[self+0xcc]）",
                 "impl GraphwarGameStateManager（T132 P1 顺带 +1，**零额外成本**）"),
    "0x4739c0": ("move", "ok",
                 "`Match::register_player` 注释明写承接 `request_new_player`(0x4739c0)/"
                 "`add_soldier_to_player`(0x474a10) **两条**（1:N 合并实现）",
                 "impl GraphwarGameStateManager（P1 顺带）；**登记 1:N**（一条我方 fn 顶两个原版边界）"),
    "0x474a10": ("move", "ok", "同 0x4739c0（同一条注释、同一个我方 fn）",
                 "impl GraphwarGameStateManager（P1 顺带）；**登记 1:N**"),
    "0x4759f0": ("move", "ok",
                 "`Match::begin_next_turn` 承接 `queue_end_turn_trigger`（partial：只落「两个结束入口」那段）",
                 "impl GraphwarGameStateManager（P1 顺带）；**登记 partial**（片段实现≠整函数）"),
    "0x475f50": ("move", "ok",
                 "`Match::ai_function_text` 承接 `handle_function_points`(0x4758b0)/"
                 "`request_update_function`(0x475f50) 两条",
                 "impl GraphwarGameStateManager（P1 顺带）；**登记 1:N**"),
    "0x476a20": ("move", "ok", "`Match::kill_target` 承接实体移除处理器（判定值 14；入口 0x476a20）",
                 "impl GraphwarGameStateManager（P1 顺带）"),
    "0x477fa0": ("move", "ok", "同名 `Match::set_lock`（0x68 B，写锁位 + 一条 LockInfo）",
                 "impl GraphwarGameStateManager（P1 顺带 +1，零额外成本）"),
    "0x478010": ("move", "ok", "同名 `Match::set_name`（0xae B，换名 + GameNameInfo）",
                 "impl GraphwarGameStateManager（P1 顺带 +1，零额外成本）"),
    "0x4780c0": ("move", "ok", "`Match::ending` 承接 `set_state` 的**结束分支**（partial）",
                 "impl GraphwarGameStateManager（P1 顺带）；**登记 partial**"),
    "0x4b9530": ("move", "ok",
                 "自由函数 `sprite_transform` 明写「`update_sprite` 的全部算术」= 真实现（partial：只算术）",
                 "impl EntityDrawer::update_sprite（类型**已存在** ⇒ 低成本；但只搬算术，"
                 "`self` 字段写入不在本函数里 ⇒ 搬完仍是 partial，登记）"),
    "0x4ee720": ("move", "wrong",
                 "落点贴到 `fine_pass`（那里只是**调用点**：生成→装配→变异）；真实现是自由函数 `mutate`"
                 "（体内 0x4ee99e/0x4eea79 都在 0x4ee720 内）",
                 "impl FunctionRandomizer::mutate_fine_tune（类型**已存在**于 math_function.rs ⇒ 低成本）；"
                 "另需把 pin 改到 `mutate`"),
    "0x514a10": ("keep", "ok",
                 "`GraphwarBackend::button_pressed` 已归入 `src/graphwar_backend.rs`。客户端保留调用入口。", "—"),
    "0x515590": ("keep", "ok",
                 "`GraphwarBackend::start_client_to_local_server` 负责本机守卫、装槽、重订阅与 22。"
                 "内联客户端 Location 与同地址的界面调用注释均不作归属依据。", "—"),
    "0x5159a0": ("keep", "ok",
                 "`GraphwarBackend::start_client_to_remote_server` 负责远端装槽与重订阅。"
                 "内联客户端 Location 与同地址的界面调用注释均不作归属依据。", "—"),
    # ---- 不该搬 -----------------------------------------------------------
    "0x438880": ("keep", "ok",
                 "连接线程由 `GraphwarClientConnectionHandler::connect` 创建。"
                 "macOS 两架构的 spawn_unchecked 指向 connect::{closure#0}。"
                 "Linux 0x9bb940 指向工作入口，与父方法共享源码落点。", "—"),
    "0x444fd0": ("keep", "ok",
                 "GraphwarSoldierManager::handle_entity_removed_event 调用的 retain 实例。"
                 "Linux 0x4556f4 和 Android 0x49d50c 传入 +24 的归属表、实体编号和 +8 队列槽。"
                 "见 tools/soldier_manager_oracle.py", "—"),
    "0x465870": ("keep", "ok",
                 "GraphwarTargetManager::handle_entity_removed_event。0x4658d0 传给 WeakCaller 的方法，"
                 "见 tools/manager_callbacks.py", "—"),
    "0x4782f0": ("keep", "ok",
                 "GraphwarEntityEffectManager::send_all_info_events。0x478470 传给 WeakCaller 的方法，"
                 "见 tools/manager_callbacks.py", "—"),
    "0x49e570": ("keep", "ok", "同名 `GraphwarLevelManager::setup_level_0`；T_orig=我方 impl ⇒ 类型对", "—"),
    "0x49e650": ("keep", "ok",
                 "`setup_level_0` 的**第二闭包**，与 0x49e570 落同一个我方 fn（1:N：一条 fn 顶两个 FDE）；"
                 "T_orig=我方 impl ⇒ 类型对", "—"),
    "0x49e880": ("keep", "ok", "同名 `GraphwarLevelManager::setup_level_1`（第二闭包）⇒ 类型对", "—"),
    "0x49eb90": ("keep", "ok", "同名 `GraphwarLevelManager::setup_level_2`（第二闭包）⇒ 类型对", "—"),
    "0x4a5e80": ("keep", "ok", "同名 `GraphwarLevelManager::setup_level_12`（障碍预设闭包）⇒ 类型对", "—"),
    "0x4a6020": ("keep", "ok", "同名 `GraphwarLevelManager::setup_level_12`（第二闭包）⇒ 类型对", "—"),
    "0x4a93e0": ("keep", "ok", "同名 `GraphwarLevelManager::setup_level_16`（障碍预设闭包）⇒ 类型对", "—"),
    "0x4a91b0": ("keep", "ok",
                 "落点 `setup_level_16`，T_orig=`GraphwarLevelManager` ⇒ **类型对**；"
                 "⚠ 但 boundary 的**名字错**（写成 `setup_level_0`，`hyb:歧义`）：注释与 FDE 都表明它是"
                 "`setup_level_16` 的第二闭包 ⇒ 要修的是名字不是类型", "—"),
    "0x4c1ae0": ("keep", "ok",
                 "同名 `GraphwarSetupControl::clear_state`（arm64 `.symtab` `0x4c6878`）；"
                 "T_orig=`GraphwarSetupControl` = 我方 impl ⇒ 类型与文件均对"
                 "（Location 锚仅因内联贴图调用落 `graphwar_texture_loader.rs`，故走 `pin=addr`）", "—"),
    "0x4d1f10": ("keep", "ok",
                 "0x4d047b / 0x4d068d 注册同一 0x95f428+32。原版两枚聊天按钮各只改变自身图标，"
                 "同时更新共享状态与弹窗。GraphwarSetupControl 实机回调，见 docs/06 §36", "—"),
    "0x4d2600": ("keep", "ok",
                 "0x4d0cde 注册 0x95f3d0+32。原版 chat_message_event 通过后端追加消息，"
                 "仅状态 0 更新未读图标。GraphwarSetupControl 实机回调，见 docs/06 §36", "—"),
    "0x4d2f70": ("keep", "ok",
                 "0x4d0a7b 注册 0x95f3a8+32。原版 game_state_info_event 仅 Setup 置 IP 刷新位。"
                 "GraphwarSetupControl 实机回调，见 docs/06 §36", "—"),

    "0x4e2d50": ("keep", "ok",
                 "0x4e281b 注册 0x95fb50+32 所指 FnMut，受控原版后端触发 EffectDrawer 的 EffectInfo 回调。"
                 "只读 tag 44 的 effect_id 入队，实机回调位于 EffectDrawer::ready 内，见 docs/06 §34、§72", "—"),

    "0x4ebbe0": ("keep", "ok", "同名 `MathFunction::simplify_recursive`；T_orig=我方 impl ⇒ 类型对", "—"),
    "0x516450": ("keep", "ok",
                 "GraphwarGameClient::get_module::<GraphwarTickHandler>。两个泛型实例共用同一方法。"
                 "Linux 调 0x46aa50，原版句柄与 Mac 具名实例见 docs/06 §68", "—"),
    "0x5164b0": ("keep", "ok",
                 "GraphwarGameClient::get_module::<GraphwarGameRecorder>。Linux 调 0x46aea0，"
                 "原版句柄与 Mac 具名实例见 docs/06 §68", "—"),
    "0x5175b0": ("keep", "ok", "同名 `GraphwarGameClient::request_game_name_change` ⇒ 类型对", "—"),
    "0x519840": ("keep", "ok", "同名 `GraphwarTickHandler::tick` ⇒ 类型对", "—"),
}


# Batch 4：同类型的已落地方法不再沿用 T132「Match 尚未改名」的 move 判词。
for _addr in ("0x472400", "0x477fa0", "0x478010"):
    MANUAL[_addr] = ("keep", "ok", "实现已位于 GraphwarGameStateManager；类型边界吻合", "—")
# The two slots share one registered closure. Preserve the historical S-A decisions above.
for _addr in ("0x4c5b50", "0x4c5c00", "0x4c5cb0", "0x4c5d60", "0x4d8a00", "0x4d8d30",
              "0x4d9270", "0x4d9370"):
    MANUAL[_addr] = (
        "keep", "ok", "准备页 connect_entry_buttons 内的行按钮闭包。内联队列借用在 GraphwarGameClient，"
        "两种调用入口及真实队列见 fixtures/button_callbacks.tsv 与 setup_requests.jsonl", "—")


# ---------------------------------------------------------------------------
# 证据收集
# ---------------------------------------------------------------------------
HEX_RE = fc.HEX_RE


def addr_comments(idx, rel, addr_int):
    """我方文件 rel 里、注释中出现该 vaddr 的行 → [(line, text)]"""
    hits = []
    for (ln, tx) in idx.comments.get(rel, []):
        for hm in HEX_RE.finditer(tx):
            try:
                val = int(hm.group(1).replace("_", ""), 16)
            except ValueError:
                continue
            if val == addr_int:
                hits.append((ln, tx.strip()))
    return hits


def attached_comments(idx, rel, fn, addr_int):
    """**只有真正把这个地址贴到落点上**的注释（= `SrcIndex._attach_one` 认的那一段）。

    ⚠️ 这一条很关键：同一个地址在一个文件里可能出现多次（模块文档表格、别的 fn 的注释、
    本 fn 的文档块）。若把"任意一处"都算成"声明了承接关系"，就会把假抬洗成 declared-merge。
    """
    if fn is None:
        return []
    out = []
    for (ln, tx) in addr_comments(idx, rel, addr_int):
        if fn.line <= ln <= fn.end_line:          # ① 注释在 fn 行区间内
            out.append((ln, tx))
            continue
        if ln < fn.line:                          # ② doc 块直接终结于 fn 头
            k, ok = ln + 1, True
            while k <= ln + 200:
                t = fc._line_text(rel, k).strip()
                if not t or t.startswith("//") or t.startswith("#[") or t.startswith("#!"):
                    k += 1
                    continue
                ok = (k == fn.line)
                break
            if ok and k == fn.line:
                out.append((ln, tx))
    if not out and addr_int in getattr(idx, "pin_table", {}):
        _rel, _ity, _fnm, ln_no, note = idx.pin_table[addr_int]
        if note:
            out.append((ln_no, note))
    return out


# 真"承接声明"= 注释把一个**我方 fn** 和该 vaddr 的语义绑在一起（换名字不算假抬）
DECLARED_STRONG = ("原版边界", "接线形态", "接缝", "真值在", "全部算术", "的编排步骤",
                   "的实例化", "实例化 A", "实例化 B", "本体", "级联实现", "内联副本",
                   "的命令入口", "的结束分支", "共用", "内联块", "照抄二进制", "纯逻辑等价")


# 调用点注释的标记：出现这些 ⇒ 该注释是在说"谁调了它"，不是"本 fn 就是它"
CALLSITE_KEYS = ("call ", "调用者", "被调", "传给", "转给")


def classify_link(orig_method, our_fn, comms):
    """预注册 §4：same-name / declared-merge / mention-only（**只用 attach 命中的注释**）

    ⚠ 这是**机判初值**；`判定`/`pin_ok` 是人工复核结果（理由列），冲突时以人工为准。
    `declared-merge` 的两条客观信号：
      ① 硬关键词（`DECLARED_STRONG`：原版边界 / 接线形态 / 实例化 / 的全部算术 / 级联实现 …）
      ② 注释里**同时出现原版方法名与该地址**，且**不是**调用点注释（`CALLSITE_KEYS`）——
         形如「`Type::method`（x86 `0xADDR`）：<体描述>」，这是"这个地址就是本 fn"的写法。
    """
    if our_fn and orig_method and our_fn.name == orig_method:
        return "same-name", ""
    for (ln, tx) in comms:
        for k in DECLARED_STRONG:
            if k in tx:
                return "declared-merge", f"{k}@{ln}"
        if orig_method and orig_method in tx and not any(c in tx for c in CALLSITE_KEYS):
            return "declared-merge", f"注释含原版方法名+地址@{ln}"
    return "mention-only", ""


def build_audit():
    ledger = fc.load_na_ledger_full()
    an = fc.load_android_names()
    out = fc.build(ledger=ledger, android_names=an)
    idx = fc.SrcIndex()
    committed = load_committed_cov()
    bnd = load_boundary_extra()
    mod2type, type2mod, mtm = load_symtab_types()

    # ---- 闸 1：复算一致性 ------------------------------------------------
    viol = []
    for o in out:
        r = o["row"]
        c = committed.get(r["addr"].lower())
        if not c:
            viol.append(f"{r['addr']} 不在已提交 tsv 里")
            continue
        for got, want, label in (
                (o["bucket"], c["bucket"], "判档"),
                (o["pin"], c["pin"], "指认方式"),
                (o["type_check"], c["type_check"], "类型核对"),
                (o["pin_where"], c["ours_loc"], "我方实现位置")):
            if got != want:
                viol.append(f"{r['addr']} {label}: 重算 {got!r} ≠ 已提交 {want!r}")
    if viol:
        print(f"✗ 复算一致性闸不通过（{len(viol)} 条）—— 树或工具状态已变，读数不可比：")
        for v in viol[:20]:
            print("   " + v)
        sys.exit(2)

    # ---- 同落点（一个我方 fn 承接了几个原版函数）-------------------------
    by_spot = collections.defaultdict(list)
    for o in out:
        if o["bucket"] == "F1" and o["pin"] == "addr":
            m = re.match(r"(src/[\w/]+\.rs):(\d+)", o["pin_where"])
            if m:
                by_spot[(m.group(1), int(m.group(2)))].append(o["row"]["addr"])

    # ---- 我方 `impl <原版类型>` 存在性（决定"搬"的成本）-------------------
    impl_types = collections.defaultdict(set)     # type -> {file}
    for rel_, fns in idx.fns_by_file.items():
        for f in fns:
            if f.impl_type:
                impl_types[f.impl_type].add(rel_)
    struct_names = set()
    for rel_, fns in idx.fns_by_file.items():
        for ln in idx.comments.get(rel_, []):
            pass
    # 结构体/枚举名（只看 `pub struct|enum` 声明行，正则扫一遍，不做语法分析）
    for rel_ in idx.fns_by_file:
        try:
            txt = open(fc.src_path(rel_), encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        for m in re.finditer(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum)\s+([A-Za-z_]\w*)",
                             txt, re.M):
            struct_names.add(m.group(1))

    # ---- 主集合 S-A -----------------------------------------------------
    rows = []
    for o in out:
        if o["bucket"] != "F1" or o["pin"] != "addr":
            continue
        r = o["row"]
        addr_int = r["addr_int"]
        # 复核计分器真正选中的落点；重跑「首个地址提及」会重新制造邻居误钉。
        match = re.match(r"(src/[\w/]+\.rs):(\d+)", o["pin_where"])
        if not match:
            raise ValueError(f"无效实现落点：{o['pin_where']}")
        rel, line = match.group(1), int(match.group(2))
        fn = next((f for f in idx.fns_by_file[rel] if f.line == line), None)
        if fn is None:
            raise ValueError(f"落点没有函数体：{o['pin_where']}")
        exp_type = fc.expected_type(r["name"])
        cands, kind, _note = fc.name_candidates(r["name"], r["name_src"])
        orig_method = cands[0] if cands else ""
        comms = attached_comments(idx, rel, fn, addr_int)
        all_comms = addr_comments(idx, rel, addr_int) if rel else []
        link, link_why = classify_link(orig_method, fn, comms)
        b = bnd.get(r["addr"].lower(), {})
        mod = os.path.basename(b.get("loc_main_file", "")).replace(".rs", "")
        # 同名真实现的**其他**落点（判"pin 贴错"用）：全 src/ 里名字 == 原版方法末段的 fn
        alt = []
        if orig_method:
            for f2 in (idx.find_fns(orig_method, ("__ALL__",)) if orig_method else []):
                if fn and f2.file == fn.file and f2.line == fn.line:
                    continue
                alt.append(f"{f2.impl_type or '(free)'}::{f2.file.split('/')[-1]}:{f2.line}")
        # 名字里声明的模块（`<module>.rs::` 前缀）→ 与 Location 主文件比对（R2）
        m_mod = re.match(r"^([a-zA-Z_0-9]+)(?:\.rs)?::", r["name"] or "")
        name_mod = (m_mod.group(1).replace(".rs", "") if m_mod else "")
        # L1 两腿
        l1_name_strong = r["name_src"].startswith("v2") or r["name_src"] == fc.ANDROID_SRC
        l1_sym, android_hits = symbol_match(mtm, type2mod, name_mod, exp_type, orig_method)
        loc_sym, _ = symbol_match(mtm, type2mod, mod, exp_type, orig_method)
        # L2
        l2 = b.get("loc_main_file", "")
        l2_other = b.get("loc_other_files", "—")
        n_anchor = b.get("loc_main_anchors", "")
        rows.append(dict(
            addr=r["addr"], addr_int=addr_int, name=r["name"], name_src=r["name_src"],
            orig_method=orig_method, orig_kind=kind, exp_type=exp_type,
            our_fn=(fn.name if fn else "—"), our_impl=(fn.impl_type if fn else ""),
            our_file=(fn.file if fn else rel), our_line=(fn.line if fn else 0),
            our_end=(fn.end_line if fn else 0),
            our_loc=o["pin_where"], link=link, link_why=link_why,
            l1_name_strong=l1_name_strong, l1_sym=l1_sym, android_hits=android_hits, loc_sym=loc_sym,
            module=mod, loc_main=l2, loc_other=l2_other, n_anchor=n_anchor,
            ours_file_is_module=(fn is not None and fn.file == l2),
            alt_impls=alt, name_mod=name_mod,
            l2_mod=os.path.basename(l2).replace(".rs", "") if l2 else "",
            l1_l2_conflict=bool(name_mod and l2 and name_mod != os.path.basename(l2).replace(".rs", "")),
            comm_texts=comms, n_all_comms=len(all_comms),
            same_spot=by_spot.get((fn.file, fn.line), []) if fn else [],
            type_check=o["type_check"],
            in_impl=bool(fn and fn.impl_type),
            # 成本侧：目标 impl 是否已存在 / 我方类型名是否是自造名
            tgt_impl_exists=bool(exp_type and exp_type in impl_types),
            tgt_impl_files=sorted(impl_types.get(exp_type, ())),
            tgt_type_declared=exp_type in struct_names,
            our_type_in_symtab=(bool(fn and fn.impl_type) and fn.impl_type in type2mod),
        ))
    return out, rows, idx, (mod2type, type2mod, mtm), impl_types




# ---------------------------------------------------------------------------
# 判定装配 + 统计 + 产物
# ---------------------------------------------------------------------------
VERDICTS = ("move", "keep", "unjudged", "fake")
FAKE_SUB = {   # 假抬的两个子类（严重度不同，必须分开报）
    "no-impl": "我方**没有**这个原版函数的实现（只有提及/元数据/验收用 fn）⇒ F1 站不住",
    "generic-only": "有**泛型本体**，但没有该原版函数/实例的独立 fn 边界 ⇒ 边界级 F1 站不住",
}
# Historical receiver samples in re/annotations/graphwar_game_state_manager.md.
L3_SAMPLED = ("0x477fa0", "0x478010", "0x4780c0")

FAKE_CLASS = {
    "0x3b0830": "no-impl", "0x3dee00": "no-impl", "0x3e2830": "no-impl",
    "0x4500c0": "no-impl", "0x466d20": "no-impl", "0x476730": "no-impl",
    "0x4c5b50": "no-impl", "0x516970": "no-impl",
}


def adjudicate(rows):
    """把 MANUAL 贴到行上 + 自校验（覆盖率 / 判词值域 / 与机判 link 的冲突）"""
    missing = [r["addr"] for r in rows if r["addr"] not in MANUAL]
    if missing:
        print(f"✗ MANUAL 漏判 {len(missing)} 行：{missing}")
        sys.exit(2)
    extra = sorted(set(MANUAL) - {r["addr"] for r in rows})
    if extra:
        print(f"历史人工判词中 {len(extra)} 个地址已离开 S-A；不参与本次判定")
    for r in rows:
        v, pin_ok, why, dest = MANUAL[r["addr"]]
        if v not in VERDICTS:
            raise AssertionError((r["addr"], v))
        r.update(verdict=v, pin_ok=pin_ok, why=why, dest=dest)
        r["fake_class"] = FAKE_CLASS.get(r["addr"], "") if v == "fake" else ""
    return rows


def check_link_control(rows):
    probe = next((r for r in rows if r["link"] == "same-name"), None)
    if not probe or not probe["our_fn"] or probe["our_fn"] == "—":
        raise ValueError("missing same-name control")
    method, name, notes = probe["orig_method"], probe["our_fn"], probe["comm_texts"]
    positive, _ = classify_link(method, SimpleNamespace(name=name), notes)
    changed, _ = classify_link(method, SimpleNamespace(name=name + "_X"), notes)
    if positive != "same-name" or changed == "same-name":
        raise ValueError("same-name control failed")
    return probe["addr"], changed


def m1_tight(rows_all, idx):
    """两种口径的 M1_tight：
    (a) T132 §11.2 片段（原样复现，`impl_of` 只认行首 `}` 收尾的 `impl`）—— 会**低估**；
    (b) 本审计口径（用 `function_coverage.SrcIndex` 的 `FnDef.impl_type`，与 tsv 的
        `type_check` 同源）。
    """
    import glob as _glob
    blocks = {}
    for p in _glob.glob(os.path.join(fc.REPO_ROOT, "src/**/*.rs"), recursive=True):
        cur = None
        for i, line in enumerate(Path(p).read_text(encoding="utf-8").split("\n"), 1):
            m = re.match(r"^impl\s+([A-Za-z_][\w:<>, ]*?)\s*[{(]", line)
            if m:
                cur = [m.group(1), i, None]
            elif line == "}" and cur:
                blocks[(os.path.relpath(p, fc.REPO_ROOT).replace(os.sep, "/"), cur[1], i)] = cur[0]
                cur = None

    def impl_of_snip(path, ln):
        c = [v for (p_, a, b), v in blocks.items() if p_ == path and a < ln < b]
        return c[-1] if c else "自由函数"

    def expected_snip(name):
        """T132 片段自己的 `expected()`（只剥 `::{{closure}}` / `::__shim`，与
        `function_coverage.expected_type` 不同 —— 后者还剥 `::panic_cold_*`）。**原样复现用**。"""
        n = name or ""
        for suf in ("::{{closure}}", "::__shim"):
            if n.endswith(suf):
                n = n[:-len(suf)]
        sg = [x for x in n.split("::") if x]
        return (sg[-2] if len(sg) >= 3 and sg[-2][:1].isupper()
                and sg[-2] not in ("_", "__init") else "")

    def impl_of_tool(o):
        m = re.match(r"(src/[\w/]+\.rs):(\d+)", o["pin_where"] or "")
        if not m:
            return None
        for fn in idx.fns_by_file.get(m.group(1), []):
            if fn.line == int(m.group(2)):
                return fn.impl_type or ""
        return None

    n_snip = n_tool = 0
    snip_says_free = 0
    snip_bad_free = snip_bad_other = 0
    for o in rows_all:
        if o["bucket"] != "F1":
            continue
        ex = fc.expected_type(o["row"]["name"])
        t = impl_of_tool(o)
        m = re.match(r"(src/[\w/]+\.rs):(\d+)", o["pin_where"] or "")
        if m:
            s = impl_of_snip(m.group(1), int(m.group(2)))
            exs = expected_snip(o["row"]["name"])
            if ((exs == "" and s == "自由函数") or (bool(exs) and s == exs)):
                n_snip += 1
            if t and s == "自由函数":
                snip_says_free += 1
            if ((ex == "" and not t) or (bool(ex) and t == ex)) and not (
                    (exs == "" and s == "自由函数") or (bool(exs) and s == exs)):
                if s == "自由函数":
                    snip_bad_free += 1
                else:
                    snip_bad_other += 1
        if ((ex == "" and not t) or (bool(ex) and t == ex)):
            n_tool += 1
    return n_snip, n_tool, snip_says_free, snip_bad_free, snip_bad_other


def write_outputs(rows, rows_all, idx, check=False):
    def save(path, content):
        target = os.path.join(ROOT, path)
        if check:
            with open(target, encoding="utf-8") as fh:
                if fh.read() != content:
                    raise SystemExit(f"{path} 过时；请先运行 python3 tools/impl_audit.py")
        else:
            with open(target, "w", encoding="utf-8") as fh:
                fh.write(content)

    # ---- 1) 主表 --------------------------------------------------------
    head = ("# impl_mismatch.tsv —— T136 `impl` 类型归属审计（当前函数落点与类型审计）\n"
            "# 生成：python3 re/tools/impl_audit.py ｜ 预注册：re/fixtures/impl_mismatch_plan.txt\n"
            "# 集合 S-A = re/fixtures/function_coverage.tsv 里 `F1` 且 `指认方式=addr` 的当前行集\n"
            "# 判定：move=该搬（真实现存在，impl 类型/落点错）/ keep=不该搬 / unjudged=判不了 /\n"
            "#       fake=假抬（我方落点不是那个原版函数 ⇒ 「挂错类型」这个问题不成立）\n"
            "# pin_ok：ok=落点就是该原版函数的实现 / wrong=落点不是（tsv 的`我方实现位置`列是错的）\n"
            "# L1：名字中的模块/类型/方法与 denom_outside.tsv 的 Android 2.0.60 business 三元组交叉。ok 仅指同名族。\n"
            "# L2：boundary_audit 的 panic::Location 主文件。CONFLICT 表示与名字模块不同，不能单凭行号决定归属。\n"
            "# L3：仅标记 annotations/graphwar_game_state_manager.md 已归档的接收者样本，本表未逐条验证 ABI。\n"
            "# 列：vaddr | 原版 类型::方法 | 我方文件:行 | 我方 impl_type | L2 主模块 | 判定 |\n"
            "#     pin_ok | link | 假抬子类 | L1(symtab) | L1名来源强? | L2主文件 | L2锚点 | L2 conflicts |\n"
            "#     我方 fn 名 | 我方文件==L2 主文件? | 目标 impl 已存在? | 同落点原版函数数 |\n"
            "#     判定理由（人工，本列即判据） | 搬去哪 / 前置条件 | L3 | L1 名字模块 | L1 对应 Android 地址 | 改按 L2 模块查同名族\n")
    cols = ["vaddr", "原版 类型::方法", "我方文件:行", "我方 impl_type", "L2 主模块", "判定",
            "pin_ok", "link", "假抬子类", "L1(symtab)", "L1名来源强", "L2主文件", "L2锚点",
            "L2 conflicts", "我方 fn 名", "我方文件==L2 主文件", "目标 impl 已存在",
            "同落点原版函数数", "判定理由（人工）", "搬去哪 / 前置条件", "L3",
            "L1名字模块", "L1对应Android地址", "按L2模块查同名族"]
    lines = [head.rstrip("\n"), "# " + "\t".join(cols)]
    for r in sorted(rows, key=lambda x: x["addr"]):
        lines.append("\t".join([
            r["addr"],
            (f'{r["exp_type"]}::{r["orig_method"]}' if r["exp_type"] else (r['orig_method'] or '—')),
            f'{r["our_file"]}:{r["our_line"]}',
            r["our_impl"] or "（自由函数）",
            r["module"] or "—",
            r["verdict"],
            r["pin_ok"],
            r["link"],
            r["fake_class"] or "—",
            r["l1_sym"] or "—",
            ("强" if r["l1_name_strong"] else "弱(推断名)") if r["name_mod"] else "—",
            r["loc_main"] or "—",
            str(r["n_anchor"]),
            ("CONFLICT" if r["l1_l2_conflict"] else "—"),
            r["our_fn"],
            "是" if r["ours_file_is_module"] else "否",
            "是" if r["tgt_impl_exists"] else "否",
            str(len(r["same_spot"])),
            r["why"],
            r["dest"],
            "接收者样本已归档" if r["addr"] in L3_SAMPLED else "未逐条查",
            r["name_mod"] or "—",
            ",".join(r["android_hits"]) or "—",
            r["loc_sym"],
        ]))
    save(OUT_TSV, "\n".join(lines) + "\n")

    # ---- 2) 假抬报警表 --------------------------------------------------
    fakes = [r for r in rows if r["verdict"] == "fake"]
    wrong_pin = [r for r in rows if r["pin_ok"] == "wrong"]
    fh = [("# impl_mismatch_fake.tsv —— **假抬报警**：我方落点**不是**那个原版函数\n"
           "# 判据：pin 注释只**提及**该 vaddr（文档列表 / 指令地址元数据 / 验收用 fn / "
           "模块文档表格），且我方 fn 名与原版方法末段不同、注释里没有承接声明\n"
           "# 两类：no-impl = 完全没有实现（F1 站不住）；generic-only = 有泛型本体但无该实例边界\n"
           "# ⚠ 这不是「挂错类型」：挪 impl 解决不了它，必须**先撤掉假抬**（改判/补实现）\n"
           "# 本表 = %d 行；另有 %d 行 pin_ok=wrong 但**真实现存在**（那些进主表 move，落点列要修）\n"
           % (len(fakes), len(wrong_pin) - len(fakes))),
          "# vaddr\t原版 类型::方法\t我方落点 fn\t我方 impl_type\t假抬子类\t证据（贴到本 fn 的注释原文）"]
    for r in sorted(fakes, key=lambda x: x["addr"]):
        ev = (r["comm_texts"][0][1] if r["comm_texts"] else "（无 attach 注释）")[:200]
        fh.append("\t".join([r["addr"],
                             (f'{r["exp_type"]}::{r["orig_method"]}' if r["exp_type"]
                              else f'（自由函数/无名）{r["orig_method"] or "—"}')
                             + ("::{{closure}}" if "::{{closure}}" in r["name"] else ""),
                             f'{r["our_impl"] or "（自由函数）"}::{r["our_fn"]}',
                             r["our_impl"] or "（自由函数）",
                             r["fake_class"], ev]))
    save(OUT_FAKE, "\n".join(fh) + "\n")

    # 当前结果全部从本次复算生成，不混入旧轮次投影与已失效的执行队列。
    vc = collections.Counter(r["verdict"] for r in rows)
    fc_ = collections.Counter(r["fake_class"] for r in fakes)
    bad_a1 = [r for r in rows if r["in_impl"] and r["exp_type"] and r["our_impl"] != r["exp_type"]]
    bad_a2 = [r for r in rows if not r["in_impl"] and r["exp_type"]]
    n_snip, n_tool, snip_free, _, _ = m1_tight(rows_all, idx)
    counts = collections.Counter(o["bucket"] for o in rows_all)
    hits = [r for r in rows if r["l1_sym"] == "ok"]
    families = {(r["name_mod"], r["exp_type"], r["orig_method"]) for r in hits}
    addresses = {pc for r in hits for pc in r["android_hits"]}
    text = [
        "impl 类型归属审计（当前复算；历史判词见 git log）",
        f"S-A = F1 且 pin=addr：{len(rows)} 行；不是全部 F1 的审计。",
        f"L1 名字模块同名族：{len(hits)} 行，{len(families)} 族，Android 2.0.60 去重 {len(addresses)} 个地址。"
        f"无名字模块 {sum(not r['name_mod'] for r in rows)} 行。",
        f"改按 L2 主模块查询：{sum(r['loc_sym'] == 'ok' for r in rows)} 行命中。"
        f"L1 与 L2 模块冲突 {sum(r['l1_l2_conflict'] for r in rows)} 行。未据此提升 Linux 名字等级。",
        f"L3 已归档接收者样本 {sum(r['addr'] in L3_SAMPLED for r in rows)} 行，未据此推断其余地址。",
        f"判定：move {vc['move']} / keep {vc['keep']} / unjudged {vc['unjudged']} / fake {vc['fake']}",
        f"假抬：no-impl {fc_['no-impl']} / generic-only {fc_['generic-only']}",
        f"pin_ok=wrong：{len(wrong_pin)} 行；类型不一致：impl 内 {len(bad_a1)} / 自由函数 {len(bad_a2)}。",
        "闭包与泛型实例仍可能挂在父类型或自由函数下；上述机械类型差异不等于行为错误。",
        f"全 527 行：F1 {counts['F1']} / F2 {counts['F2']} / F3 {counts['F3']} / F4 {counts['F4']}",
        f"M1_strict（同名同 impl 类型）：{n_tool}/527；旧简化解析器对照 {n_snip}/527。",
        "类型名吻合不证明完整函数边界；合并/片段实现见 function_coverage.tsv 的 F2 判词。",
        "已撤销的假抬保留在 tools/function_coverage.py ADDR_MANUAL，不再列为当前 F1 假抬。",
        "剩余 move：",
    ]
    for r in rows:
        if r["verdict"] == "move":
            text.append(f"  {r['addr']} {r['our_impl']}::{r['our_fn']} -> {r['dest']}")
    text += ["证据边界：L1=符号/类型，L2=Location；本工具不替代机器码行为对拍。",
             "复跑：python3 tools/impl_audit.py；只读校验：python3 tools/impl_audit.py --check"]
    save(OUT_SUMMARY, "\n".join(text) + "\n")
    return vc, fc_, len(rows), len(bad_a1), len(bad_a2), len(wrong_pin), n_snip, n_tool, snip_free


def _ctl(rows, addr, want):
    for r in rows:
        if r["addr"] == addr:
            return ("✓ " + r["verdict"]) if r["verdict"] == want else ("✗ 判成 " + r["verdict"])
    return "✗ 不在集合里"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只自校验与正/反面对照，不写文件")
    ap.add_argument("--dump", action="store_true", help="打印 S-A 当前行集证据（人工判词用）")
    args = ap.parse_args()
    out, rows, idx, sym, impl_types = build_audit()
    print("闸① 复算一致性：✓ 通过（527 行逐行与已提交 fixtures/function_coverage.tsv 相符）")
    n_impl = sum(r["in_impl"] for r in rows)
    print(f"闸② S-A = F1 且 pin=addr：{len(rows)} 行（落点在 impl 里 {n_impl} / 自由函数 "
          f"{len(rows)-n_impl}）")
    adjudicate(rows)
    print(f"闸③ MANUAL 覆盖：✓ {len(rows)}/{len(rows)} 行全部有判词（理由 + 搬去哪/前置条件）")

    if args.dump:
        for r in rows:
            print(f"\n{r['addr']} {r['name']}  [{r['name_src']}]  => {r['verdict']}/{r['pin_ok']}")
            print(f"  orig: type={r['exp_type'] or '—'} method={r['orig_method'] or '—'} kind={r['orig_kind']}"
                  f" L1sym={r['l1_sym'] or '—'}")
            print(f"  ours: fn={r['our_fn']} impl={r['our_impl'] or '(自由函数)'} "
                  f"@{r['our_file']}:{r['our_line']}  same-spot={len(r['same_spot'])}"
                  f"  tgt_impl_exists={r['tgt_impl_exists']}")
            print(f"  link={r['link']} ({r['link_why']})  tc={r['type_check']}  L2={r['loc_main']}"
                  f" anchors={r['n_anchor']} conflict={r['l1_l2_conflict']}")
            for (ln, tx) in r["comm_texts"][:2]:
                print(f"  ATTACHED cmt:{ln}: {tx[:150]}")
        sys.exit(0)

    addr, flipped = check_link_control(rows)
    print(f"闸④ 反面对照：{addr} 仅改落点函数名，same-name → {flipped}")

    vc, fcc, n, bad_a1, bad_a2, badpin, n_snip, n_tool, snip_free = write_outputs(rows, out, idx, check=args.check)
    print(f"\n判定：move {vc['move']} / keep {vc['keep']} / unjudged {vc['unjudged']} / "
          f"fake {vc['fake']}（no-impl {fcc['no-impl']} + generic-only {fcc['generic-only']}）")
    print(f"类型不一致 {bad_a1 + bad_a2} 行 = A1(有 impl){bad_a1} + A2(自由函数){bad_a2}；"
          f"pin 落点错 {badpin} 行")
    print(f"M1_tight：T132 片段 {n_snip} / 本工具口径 {n_tool}（差 +{n_tool-n_snip}）")
    print(f"\n{'校验' if args.check else '写出'} {OUT_TSV} / {OUT_FAKE} / {OUT_SUMMARY}（{n} 行审计）")
    if args.check:
        print("（--check：重算与已提交产物一致；未写文件）")
    sys.exit(0)
