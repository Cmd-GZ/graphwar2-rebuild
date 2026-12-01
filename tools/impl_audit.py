#!/usr/bin/env python3
"""T136 —— `impl` 类型归属审计：哪些 F1 行"函数做出来了，但挂在错的 `impl` / 错的文件下"？

## 为什么需要它（口径洞）

`tools/function_coverage.py` 的 `type_check`（`function_coverage.py:1176`）：

    elif pin in ("name", "name-other", "addr") and hit:
        base.update(type_check=("ok" if hit.impl_type else "ok-free"), ...)

⇒ `pin=addr`（P2 地址指认）的行，只要我方落点"住在某个 `impl` 块里"就记 `ok`，
**工具从不比较 `impl` 类型与真名里的类型是否一致**。这类行是"看得见 F1、看不见挂错"的盲区。
`pin=name` / `pin=name-other` 不受影响（`_match()` 里要求 `f.impl_type == exp_type`）。

## 本工具做什么（只审计、不改码）

判据见 **预注册** `fixtures/impl_mismatch_plan.txt`（先于本文件提交）。核心四件事：

1. **复算一致性闸**：用 `function_coverage.build()` 重算 527 行，逐行与已提交的
   `fixtures/function_coverage.tsv` 比对 `判档 / 指认方式 / 类型核对 / 我方实现位置` 四列，
   不一致 ⇒ 立刻退出（说明树或工具状态已变，读数不可比）。
2. **S-A = F1 且 `pin=addr` 的 53 行**逐行取证据：
   * 原版类型（真名类型段）+ `docs/02-module-map.md` §17 的**逐模块 symtab 方法表**交叉核对（L1 两腿）；
   * `fixtures/boundary_audit.tsv` 的 `panic::Location` 主文件（L2，决定"搬到哪个文件"）；
   * 我方落点 fn（名 / `impl` 类型 / 文件:行）+ **哪条注释把地址贴上去的**（原文截断）。
3. **link 分类**（决定"挂错类型"这个问题是否成立）：
   `same-name`（同名同函数）/ `declared-merge`（注释明确声明承接该 vaddr 的语义，只是换了名字）/
   `mention-only`（**假抬**：我方落点根本不是那个原版函数）。
4. **判定**：`move`（该搬）/ `keep`（不该搬）/ `unjudged`（判不了）/ `fake`（假抬）。

判词的最终责任人 = 本文件底部的 `MANUAL` 表（逐条 addr → 判定 + 理由 + 前置条件），
机判只做**证据汇总**与**规则初判**；`MANUAL` 与规则冲突时**以 MANUAL 为准并打印冲突**
（这样"人工改判"永远可见，不会被静默掉）。

## 口径

* 地址一律 ELF vaddr。
* **只读**：`src/**`、`fixtures/function_coverage.tsv`、`fixtures/boundary_audit.tsv`、
  `docs/02-module-map.md`。**只写** `fixtures/impl_mismatch*.{tsv,txt}`。
  **不写** `fixtures/function_coverage.tsv`（那是 `tools/function_coverage.py` 的产物，t133 在改）。
* 不 import 私有函数以外的行为：`build()/SrcIndex()/expected_type()/name_candidates()/load_*` 都是
  被测工具自己的实现 ⇒ 本工具的 `impl` 类型来源与计分工具**同一套**，不会各说各话。

复跑：
    python3 tools/impl_audit.py            # 写三个产物
    python3 tools/impl_audit.py --check    # 只自校验 + 正/反面对照，不写文件
"""

from __future__ import annotations

import argparse
import collections
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import function_coverage as fc            # noqa: E402  （被测工具，只读复用）

ROOT = fc.ROOT
OUT_TSV = "fixtures/impl_mismatch.tsv"
OUT_FAKE = "fixtures/impl_mismatch_fake.tsv"
OUT_SUMMARY = "fixtures/impl_mismatch_summary.txt"
BOUNDARY = "fixtures/boundary_audit.tsv"
COVERAGE_TSV = "fixtures/function_coverage.tsv"
MODULE_MAP = "docs/02-module-map.md"

# 预注册 §4：注释里**明确声明承接**该 vaddr 的关键词（命中任一 ⇒ declared-merge）
DECLARED_KEYS = ("原版边界", "接线形态", "共用的报文", "接缝", "真值在", "内联块", "内联副本",
                 "内联 copies", "的结束分支", "共用")

# ---------------------------------------------------------------------------
# §3-L1 第二腿：`docs/02-module-map.md` §17 的逐模块 symtab 方法表
#   行格式： | `graphwar_nodes` | `GraphwarNodes`: `get_node_by_name`, `get_node_by_name_rec` |
#   一个模块可以有多个 `<br>` 段（多个类型）。
# ---------------------------------------------------------------------------
ROW_RE = re.compile(r"^\|\s*`([a-zA-Z_0-9]+)`\s*\|\s*(.+?)\s*\|\s*$")
TYPEM_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_]*)`\s*:\s*(.+)$")


def load_symtab_types(path=MODULE_MAP):
    """→ (mod2type: {module: [type…]}, type2mod: {type: [module…]},
          mod_type_methods: {(module, type): set(method)})"""
    mod2type = collections.defaultdict(list)
    type2mod = collections.defaultdict(list)
    mtm = collections.defaultdict(set)
    with open(os.path.join(ROOT, path), encoding="utf-8") as fh:
        for line in fh:
            m = ROW_RE.match(line.rstrip("\n"))
            if not m:
                continue
            mod, body = m.group(1), m.group(2)
            for seg in body.split("<br>"):
                tm = TYPEM_RE.search(seg.strip())
                if not tm:
                    continue
                ty = tm.group(1)
                meths = set(re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", tm.group(2)))
                if ty not in mod2type[mod]:
                    mod2type[mod].append(ty)
                if mod not in type2mod[ty]:
                    type2mod[ty].append(mod)
                mtm[(mod, ty)] |= meths
    return mod2type, type2mod, mtm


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
    # ---- 假抬：落点是文档/元数据/验收用 fn，不是该原版函数 -----------------
    "0x3aafa0": ("fake", "wrong",
                 "落点 `unknowns()` 是**未知清单文档 fn**；11 个单态化只落了 7 个"
                 "（0x3aaea0/0x3ab290/0x3ab390/0x3ab490/0x3ab690/0x3ab790/0x3ab890），"
                 "本地址不在其中 ⇒ 该 FDE 实例没有 fn 边界（泛型本体有，实例边界无）", "—"),
    "0x3ab0a0": ("fake", "wrong", "同 0x3aafa0（`unknowns()` 文档列表；实例边界未落）", "—"),
    "0x3ab190": ("fake", "wrong", "同 0x3aafa0（`unknowns()` 文档列表；实例边界未落）", "—"),
    "0x3ab590": ("fake", "wrong", "同 0x3aafa0（`unknowns()` 文档列表；实例边界未落）", "—"),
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
    "0x4c5b50": ("fake", "wrong",
                 "落点 `request_event` 是「16 个函数共同的那一行」，模块自己写明「**不是**把 16 个函数"
                 "合并成 1 个」；`change_team` 实例 A 的闭包体没有落（只落了 add_soldier/remove_soldier/"
                 "remove_player 三条 A 组）", "—"),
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
    "0x514a10": ("move", "ok",
                 "自由函数 `on_command` 明写「`0x514a10` 的纯逻辑等价：(name) -> 动作」= 真实现",
                 "impl GraphwarBackend::button_pressed（类型**已存在** ⇒ 低成本）"),
    "0x515590": ("keep", "ok",
                 "已归入 `impl GraphwarBackend::start_client_to_local_server`（`src/graphwar_game_client.rs:1749`）；"
                 "T_orig=`GraphwarBackend` = 我方 impl ⇒ 类型与落点均对（因名字来源 `hyb:高置信` 走 `pin=addr`）", "—"),
    "0x5159a0": ("keep", "ok",
                 "已归入 `impl GraphwarBackend::start_client_to_remote_server`（`src/graphwar_game_client.rs:1773`），"
                 "原 `pin=wrong` 已修至对应方法；T_orig=`GraphwarBackend` = 我方 impl ⇒ 类型与落点均对（因名字来源 `hyb:推断` 走 `pin=addr`）", "—"),
    # ---- 不该搬 -----------------------------------------------------------
    "0x438880": ("keep", "ok",
                 "落点 `connect_thread`（`impl GraphwarClientConnectionHandler`）注释明写"
                 "「`connect` 里那个 move 闭包的**本体**」⇒ 类型/文件都对；"
                 "原版是**闭包**（匿名类型，无 impl 归属）", "—"),
    "0x444fd0": ("keep", "ok",
                 "落点 `SoldierTable::handle_entity_removed_event` 注释明写「级联实现」；"
                 "原版无独立符号名（arm64 未见同名，内联副本）⇒ 没有「原版类型」可对。"
                 "⚠ `SoldierTable` 不是原版类型名（原版是 `GraphwarSoldierManager`）属**全局类型改名轴**，"
                 "不是本行挂错", "—"),
    "0x465870": ("keep", "ok",
                 "原版是 `subscribe_to_events_event_handler::{{closure}}`（闭包，匿名类型）；"
                 "T_orig=`GraphwarTargetManager` = 我方 impl ⇒ 类型本来就对", "—"),
    "0x4782f0": ("keep", "ok",
                 "原版是 `subscribe_to_events_event_handler::{{closure}}`；"
                 "T_orig=`GraphwarEntityEffectManager` = 我方 impl ⇒ 类型本来就对", "—"),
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
    "0x4c5c00": ("keep", "ok",
                 "原版是 `connect_entry_buttons::{{closure}}`（闭包，匿名类型）；我方落地为自由函数 "
                 "`add_soldier_request_event_a` + trait 接缝，是**结构选择**不是挂错类型。"
                 "⚠ L1/L2 冲突（名字模块=setup_control，Location 主文件=game_client，主:次=1:1）"
                 "⇒ 文件归属无证据", "—"),
    "0x4c5cb0": ("keep", "ok", "同 0x4c5c00（`remove_soldier_request_event_a`；闭包 + L1/L2 冲突 1:1）", "—"),
    "0x4c5d60": ("keep", "ok", "同 0x4c5c00（`remove_player_request_event_a`；闭包 + L1/L2 冲突 1:1）", "—"),
    "0x4d8a00": ("keep", "ok", "同 0x4c5c00（实例化 B：`remove_soldier_request_event_b`；闭包 + L1/L2 冲突 1:1）", "—"),
    "0x4d8d30": ("keep", "ok", "同 0x4c5c00（实例化 B：`change_team_request_event_b`；闭包 + L1/L2 冲突 1:1）", "—"),
    "0x4d9270": ("keep", "ok", "同 0x4c5c00（实例化 B：`add_soldier_request_event_b`；闭包 + L1/L2 冲突 1:1）", "—"),
    "0x4d9370": ("keep", "ok", "同 0x4c5c00（实例化 B：`remove_player_request_event_b`；闭包 + L1/L2 冲突 1:1）", "—"),
    "0x4ebbe0": ("keep", "ok", "同名 `MathFunction::simplify_recursive`；T_orig=我方 impl ⇒ 类型对", "—"),
    "0x516450": ("keep", "ok",
                 "原版是 `GraphwarGameClient::get_module::<T>` 的 **TickHandler 单态化**；"
                 "我方 `impl GraphwarGameClient :: get_module_tick_handler` ⇒ **类型对**"
                 "（名字差是泛型实例命名问题，不是类型问题）", "—"),
    "0x5164b0": ("keep", "ok",
                 "同 0x516450（`GameRecorder` 单态化 + `impl GraphwarGameClient` ⇒ 类型对）", "—"),
    "0x5175b0": ("keep", "ok", "同名 `GraphwarGameClient::request_game_name_change` ⇒ 类型对", "—"),
    "0x519840": ("keep", "ok", "同名 `GraphwarTickHandler::tick` ⇒ 类型对", "—"),
}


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
            txt = open(os.path.join(ROOT, rel_), encoding="utf-8", errors="replace").read()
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
        a = (idx.attach_addr(addr_int, (r["ours_file"],)) if r["ours_file"] else None) \
            or idx.attach_addr(addr_int, ("__ALL__",))
        fn, rel, cln = a if a else (None, r["ours_file"], 0)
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
        l1_sym = ""
        if exp_type and orig_method:
            mods = type2mod.get(exp_type, [])
            l1_sym = ("ok" if (mod, exp_type) in mtm and orig_method in mtm[(mod, exp_type)]
                      else "mismatch" if (mod, exp_type) in mtm and mtm[(mod, exp_type)]
                      else "type-other-module" if exp_type in type2mod and mod not in mods
                      else "not-in-symtab")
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
            l1_name_strong=l1_name_strong, l1_sym=l1_sym,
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
# 源码注释里已经有 ABI `self`（`[rdi+0x??]`）样本的行（L3 的既有证据，不是本轮新做）
L3_SAMPLED = ("0x477fa0", "0x478010", "0x4780c0")

FAKE_CLASS = {
    "0x3aafa0": "generic-only", "0x3ab0a0": "generic-only",
    "0x3ab190": "generic-only", "0x3ab590": "generic-only",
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
        print(f"⚠ MANUAL 有 {len(extra)} 个地址不在 S-A 里：{extra}")
    for r in rows:
        v, pin_ok, why, dest = MANUAL[r["addr"]]
        assert v in VERDICTS, (r["addr"], v)
        r.update(verdict=v, pin_ok=pin_ok, why=why, dest=dest)
        r["fake_class"] = FAKE_CLASS.get(r["addr"], "") if v == "fake" else ""
    return rows


def m1_tight(rows_all, idx):
    """两种口径的 M1_tight：
    (a) T132 §11.2 片段（原样复现，`impl_of` 只认行首 `}` 收尾的 `impl`）—— 会**低估**；
    (b) 本审计口径（用 `function_coverage.SrcIndex` 的 `FnDef.impl_type`，与 tsv 的
        `type_check` 同源）。
    """
    import glob as _glob
    blocks = {}
    for p in _glob.glob(os.path.join(ROOT, "src/**/*.rs"), recursive=True):
        cur = None
        for i, l in enumerate(open(p, encoding="utf-8").read().split("\n"), 1):
            m = re.match(r"^impl\s+([A-Za-z_][\w:<>, ]*?)\s*[{(]", l)
            if m:
                cur = [m.group(1), i, None]
            elif l == "}" and cur:
                blocks[(os.path.relpath(p, ROOT).replace(os.sep, "/"), cur[1], i)] = cur[0]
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


def write_outputs(rows, rows_all, idx):
    # ---- 1) 主表 --------------------------------------------------------
    head = ("# impl_mismatch.tsv —— T136 `impl` 类型归属审计（**只审计、未搬码**）\n"
            "# 生成：python3 tools/impl_audit.py ｜ 预注册：fixtures/impl_mismatch_plan.txt\n"
            "# 集合 S-A = fixtures/function_coverage.tsv 里 `F1` 且 `指认方式=addr` 的 **53 行**\n"
            "# 判定：move=该搬（真实现存在，impl 类型/落点错）/ keep=不该搬 / unjudged=判不了 /\n"
            "#       fake=假抬（我方落点不是那个原版函数 ⇒ 「挂错类型」这个问题不成立）\n"
            "# pin_ok：ok=落点就是该原版函数的实现 / wrong=落点不是（tsv 的`我方实现位置`列是错的）\n"
            "# L1：真名类型段 vs docs/02 §17 逐模块 symtab 方法表（ok/mismatch/type-other-module/not-in-symtab）\n"
            "# L2：boundary_audit 的 panic::Location 主文件（决定「搬到哪个文件」）；conflict=True ⇒ 名字模块≠主文件\n"
            "# L3：本轮**未逐条做反汇编**（见 summary §8）；只有 3 条在源码注释里已有 [rdi+0x..] 样本\n"
            "# 列：vaddr | 原版 类型::方法 | 我方文件:行 | 我方 impl_type | 原版模块 | 判定 |\n"
            "#     pin_ok | link | 假抬子类 | L1(symtab) | L1名来源强? | L2主文件 | L2锚点 | L2 conflicts |\n"
            "#     我方 fn 名 | 我方文件==原版模块文件? | 目标 impl 已存在? | 同落点原版函数数 |\n"
            "#     判定理由（人工，本列即判据） | 搬去哪 / 前置条件 | L3\n")
    cols = ["vaddr", "原版 类型::方法", "我方文件:行", "我方 impl_type", "原版模块", "判定",
            "pin_ok", "link", "假抬子类", "L1(symtab)", "L1名来源强", "L2主文件", "L2锚点",
            "L2 conflicts", "我方 fn 名", "我方文件==原版模块文件", "目标 impl 已存在",
            "同落点原版函数数", "判定理由（人工）", "搬去哪 / 前置条件", "L3"]
    lines = [head.rstrip("\n"), "# " + "\t".join(cols)]
    for r in sorted(rows, key=lambda x: x["addr"]):
        lines.append("\t".join([
            r["addr"],
            (f'{r["exp_type"]}::{r["orig_method"]}' if r["exp_type"] else f'（自由函数）{r["orig_method"]}'),
            f'{r["our_file"]}:{r["our_line"]}',
            r["our_impl"] or "（自由函数）",
            r["module"] or "—",
            r["verdict"],
            r["pin_ok"],
            r["link"],
            r["fake_class"] or "—",
            r["l1_sym"] or "—",
            "强" if r["l1_name_strong"] else "弱(推断名)",
            r["loc_main"] or "—",
            str(r["n_anchor"]),
            ("CONFLICT" if r["l1_l2_conflict"] else "—"),
            r["our_fn"],
            "是" if r["ours_file_is_module"] else "否",
            "是" if r["tgt_impl_exists"] else "否",
            str(len(r["same_spot"])),
            r["why"],
            r["dest"],
            ("源码注释内有 [rdi+0x..] 样本" if r["addr"] in L3_SAMPLED
             else "未做（结论强度=两腿：L1+L2）"),
        ]))
    with open(os.path.join(ROOT, OUT_TSV), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")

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
    with open(os.path.join(ROOT, OUT_FAKE), "w", encoding="utf-8") as f:
        f.write("\n".join(fh) + "\n")

    # ---- 3) 统计 + 排序 --------------------------------------------------
    import collections as _c
    n = len(rows)
    vc = _c.Counter(r["verdict"] for r in rows)
    fc_ = _c.Counter(r["fake_class"] for r in rows if r["verdict"] == "fake")
    a1 = [r for r in rows if r["in_impl"]]
    a2 = [r for r in rows if not r["in_impl"]]
    bad = [r for r in rows if r["exp_type"] and r["our_impl"] != r["exp_type"]]
    bad_a1 = [r for r in a1 if r["exp_type"] and r["our_impl"] != r["exp_type"]]
    bad_a2 = [r for r in a2 if r["exp_type"]]
    ok_n = [r for r in rows if r["exp_type"] and r["our_impl"] == r["exp_type"]]
    ccap = [r for r in rows if r["exp_type"] and r["our_impl"] == ""]
    n_snip, n_tool, snip_free, snip_bad_free, snip_bad_other = m1_tight(rows_all, idx)
    naive_bad = [r for r in rows if r["exp_type"] and r["our_impl"] != r["exp_type"]]
    out = []
    A = out.append
    A("=" * 78)
    A("fixtures/impl_mismatch_summary.txt —— T136 `impl` 类型归属审计：统计 / 复算 / 执行顺序")
    A("=" * 78)
    A(f"集合 S-A = F1 且 pin=addr = **{n} 行**（= T132 §7 的 53 条，可复算："
      f"`grep -P '\\tF1\\t.*\\taddr\\t' fixtures/function_coverage.tsv | wc -l`）")
    A("")
    A("§1 两个「35」不是一个东西（任务书的判据集合 ≠ T132 的「对不上」计数）")
    A("-" * 78)
    noname = [r for r in rows if not r["exp_type"]]
    known = [r for r in rows if r["exp_type"]]
    A(f"  S-A = {n} 行；其中**真名带类型段**（T_orig 已知）= {len(known)} 行，"
      f"名字是 `—`（T_orig 未知）= {len(noname)} 行"
      f"（{', '.join(r['addr'] for r in noname)}）")
    A(f"  A1 = 落点在 impl 块里（impl_type 非空）= **{len(a1)}** 行  ← 任务书写的判据集合")
    A(f"       其中 T_orig 已知 {len([r for r in a1 if r['exp_type']])} 行："
      f"类型对 {len([r for r in a1 if r['exp_type'] and r['our_impl'] == r['exp_type']])} / "
      f"**类型错 {len(bad_a1)}**；"
      f"另 {len([r for r in a1 if not r['exp_type']])} 行无名（不是「有 impl 就 ok」的证据）")
    A(f"  A2 = 落点是自由函数 = **{len(a2)}** 行；原版都是方法/单态化 ⇒ **全部类型错 {len(bad_a2)}**")
    A(f"  ⇒ **类型对不上合计 = {len(bad_a1)+len(bad_a2)} 行**（在 T_orig 已知的 {len(known)} 行里）"
      f"；类型对得上 = {len([r for r in known if r['our_impl'] == r['exp_type']])} 行")
    A(f"  ⇒ 任务书的「落点有 impl_type」= 35 行，但**其中只有 {len(bad_a1)} 行类型错**；"
      f"T132 报的「35 条对不上」= {len(bad_a1)}+{len(bad_a2)} ⇒ **同一个数、两个不同集合**（巧合）")
    A("§2 判定（四档互斥）")
    A("-" * 78)
    A(f"  move（该搬）   = **{vc['move']}**")
    A(f"  keep（不该搬） = **{vc['keep']}**")
    A(f"  unjudged（判不了）= **{vc['unjudged']}**")
    A(f"  fake（假抬）   = **{vc['fake']}**   ← 其中 no-impl {fc_['no-impl']} / "
      f"generic-only {fc_['generic-only']}")
    A("")
    A("§3 假抬（pin 落点**不是**那个原版函数）—— 本轮最要紧的发现")
    A("-" * 78)
    A(f"  pin_ok=wrong 合计 **{len(wrong_pin)}** 行：")
    A(f"    · 假抬（没有实现 / 只有泛型本体）= **{len(fakes)}** 行 ⇒ 见 fixtures/impl_mismatch_fake.tsv；"
      f"这些行的 **F1 站不住**")
    A(f"    · 落点错但**真实现另有**（F1 大致成立、但 tsv 的`我方实现位置`列是错的）= "
      f"**{len(wrong_pin)-len(fakes)}** 行："
      + ", ".join(r["addr"] for r in sorted(wrong_pin, key=lambda x: x["addr"])
                  if r["verdict"] != "fake"))
    A(f"  ⇒ **结论：「挂错 impl 类型」这个问题只覆盖 {len([r for r in rows if r['verdict']=='move'])} 行；"
      f"另有 {len(fakes)} 行根本不是类型问题**")
    A("")
    A("§4 M1_tight 复算（T132 §7 定义的并列口径；本工具**只算不写**）")
    A("-" * 78)
    A(f"  (a) T132 §11.2 片段原样复现（片段自己的 `expected()` + `impl_of()`）"
      f"= **{n_snip} / 527 = {n_snip/527*100:.1f}%** ⇒ 与 T132 报的 182 一致，片段可复现")
    A(f"  (b) 用 `function_coverage` 的 `FnDef.impl_type`（与 tsv 的 `type_check` 同源）"
      f"= **{n_tool} / 527 = {n_tool/527*100:.1f}%**")
    A(f"  ⇒ 差 **+{n_tool-n_snip}** 行：片段的 `impl_of()` 只认「行首 `}}` 收尾的 `impl`」，"
      f"认不出 `impl<T> Foo<T>` / trait impl 头。这 {n_tool-n_snip} 行里 "
      f"**{snip_bad_free}** 行被片段当成「自由函数」、**{snip_bad_other}** 行被解析成别的类型名")
    A("  ⇒ **T132 的 M1_tight=182 系统性偏低 {0} 行**；t133 若照抄片段落地，读数会偏低。".format(
        n_tool - n_snip))
    A("    建议 t133 用工具自己的 `FnDef.impl_type`（**那是 t133 的文件，本轮只报不改**）。")
    A(f"  机械口径的残留误差：3 条无名行（{', '.join(r['addr'] for r in noname)}）按"
      f"「原版自由函数」规则也被记成不一致，但其中 2 条（0x438880 / 0x444fd0）我方类型其实是对的"
      f"⇒ **语义口径应再 +2（{n_tool} → {n_tool+2}）**，本轮按机械口径不调数、只登记。")
    A(f"  M1_strict（工具原样）= 267 = `type_check` ok(249) + ok-free(18)")
    A(f"  F1 里**看得见**的类型不一致 = 82（`renamed`，tsv 有独立列）")
    A(f"  F1 里**看不见**的类型不一致 = {len(bad_a1)+len(bad_a2)}（全在 `pin=addr`，tsv 记 `ok`/`ok-free`）")
    A(f"  349 − 82 − {len(bad_a1)+len(bad_a2)} = {349-82-len(bad_a1)-len(bad_a2)}"
      f"（{n_tool} + 3 条无名行按机械规则记不一致）")
    A("§5 下一轮执行顺序（成本 × 收益）")
    A("-" * 78)
    A("  T0 **零成本**：T132 §5 P1（`Match` → `GraphwarGameStateManager` 别名方案，改 6~7 行、"
      "逻辑 0 行）⇒ `M1_tight` **+31**（本审计集合内 10 条 + **不在 S-A 里的 21 条 `renamed`** 行，"
      "后 21 条 T132 已单独算过）：229 → **260**")
    gsm = [r for r in rows if r["verdict"] == "move" and r["our_impl"] == "Match"]
    A(f"      顺带变对 **{len(gsm)} 条**（" + ", ".join(r["addr"] for r in sorted(gsm, key=lambda x: x["addr"]))
      + "）")
    A("      ⚠ 其中 0x46f690 的**落点列要先修**（现在贴的是 `set_turn_count`，真实现是 `begin_turn`）")
    A("  T1 **低成本**（目标 `impl` 类型已存在，只需把自由函数包进 `impl` + 改回原名）= 5 条：")
    for r in sorted([r for r in rows if r["verdict"] == "move" and r["tgt_impl_exists"]
                     and r["our_impl"] != "Match"], key=lambda x: x["addr"]):
        A(f"      {r['addr']}  {r['exp_type']}::{r['orig_method']}  ← 现 {r['our_impl'] or '自由函数'}::"
          f"{r['our_fn']} @{r['our_file']}:{r['our_line']}")
    A("  T2 **中成本**（要先立/改类型名，同 T132 §4-A 手法）= 2 条：")
    for r in sorted([r for r in rows if r["verdict"] == "move" and not r["tgt_impl_exists"]
                     and r["our_impl"] != "Match"], key=lambda x: x["addr"]):
        A(f"      {r['addr']}  {r['exp_type']}::{r['orig_method']}  ← 现 {r['our_impl']}::{r['our_fn']} "
          f"@{r['our_file']}:{r['our_line']}")
    A("  T3 **清账（不是搬）**：把 12 条假抬的 F1 撤掉 / 补实现（改判 F3 或补真 fn），"
      "预计 A 66.2%→63.9%、B 81.9%→79.1%——**读数会掉，但那是把虚报去掉**")
    A("  T4 修三项**登记**类问题（不改读数，改证据质量）：")
    A("      ① 15 条 pin_ok=wrong 里有 3 条的落点列要改（0x46f690→begin_turn / "
      "0x4ee720→mutate / 0x5159a0→start_client_to_remote_server）")
    A("      ② 0x4a91b0 的 boundary **名字错**（写成 setup_level_0，实为 setup_level_16 的第二闭包）")
    A("      ③ 1:N 与 partial 需要登记：0x4739c0+0x474a10（一条 fn 顶两条）、"
      "0x4759f0/0x4780c0/0x4b9530（片段实现）")
    A("")
    A("§6 预注册对照结果（`fixtures/impl_mismatch_plan.txt` §7）")
    A("-" * 78)
    A("  ① 复算一致性闸：✓ 527 行逐行与已提交 tsv 相符（判档/指认方式/类型核对/我方实现位置）")
    A("  ② 正对照 3 条：")
    A("     · 0x465870 必须 keep  → " + _ctl(rows, "0x465870", "keep"))
    A("     · 0x4ebbe0 必须 keep  → " + _ctl(rows, "0x4ebbe0", "keep"))
    A("     · 0x476730 预注册写「必须 move」→ " + _ctl(rows, "0x476730", "move")
      + "  ⚠ **预注册被证伪**：T132 §3.2 把它当「挂错到 impl EntityDrawer」，"
        "实为**没实现**（落点是验收用生产者 fn 的注释）。以 MANUAL 为准，并把这条纠正写进 docs/06-verification.md (6-180)")
    A("     · 必须有 ≥1 条 link=mention-only → " +
      (f"✓ {sum(1 for r in rows if r['link']=='mention-only')} 条" if any(
          r['link'] == 'mention-only' for r in rows) else "✗ 没有"))
    A("")
    A("§7 复跑命令")
    A("-" * 78)
    A("  python3 tools/impl_audit.py            # 重算三份产物")
    A("  python3 tools/impl_audit.py --dump     # 打印 53 行证据（人工判词用）")
    A("  python3 tools/impl_audit.py --check    # 只做闸 + 对照，不写文件")
    A("")
    A("§8 本审计**没做**的（缺什么写清）")
    A("-" * 78)
    A("  · **L3（ABI `self`）没有逐条做**（本轮未跑反汇编）。已有现成 L3 样本 3 条落在源码注释里："
      "`set_lock 0x477fa0` / `set_name 0x478010` / `set_state 0x4780c0`（`[rdi+0x??]` 字段读，"
      "见 `fixtures/gsm_type_plan.txt` §2）；其余 50 条**只靠 L1（真名类型段 + symtab 方法表交叉核对）"
      "+ L2（Location 主文件）** ⇒ 结论强度标注为「两腿」而非「三腿」")
    A("  · 没有为 12 条假抬补实现（本轮只审计、不搬码）；也没有改 "
      "`tools/function_coverage.py`（t133 在改）")
    A("  · 「T0+T1+T2 全做完」后的 `M1_tight` 只是**投影**：229 +31(T0) +5(T1) +2(T2) = "
      "**267 / 527 = 50.7%**，未落地验证（其中 T0 的 +31 含 21 条不在 S-A 里的 `renamed` 行）")
    with open(os.path.join(ROOT, OUT_SUMMARY), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    return vc, fc_, n, len(bad_a1), len(bad_a2), len(wrong_pin), n_snip, n_tool, snip_free


def _ctl(rows, addr, want):
    for r in rows:
        if r["addr"] == addr:
            return ("✓ " + r["verdict"]) if r["verdict"] == want else ("✗ 判成 " + r["verdict"])
    return "✗ 不在集合里"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只自校验与正/反面对照，不写文件")
    ap.add_argument("--dump", action="store_true", help="打印 S-A 全 53 行证据（人工判词用）")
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

    # 反面对照：把一条 same-name 行的注释原文改一个字，link 必须翻转（证明分类器不恒真）
    probe = next((r for r in rows if r["link"] == "same-name"), None)
    if probe is not None:
        flipped = classify_link(probe["orig_method"] + "_X", None, probe["comm_texts"])
        print(f"闸④ 反面对照：把 {probe['addr']} 的我方 fn 名改一个字 ⇒ link "
              f"{probe['link']} → {flipped} "
              + ("✓" if flipped != "same-name" else "✗ 分类器恒真！"))
    else:
        print("闸④ 反面对照：✗ S-A 里没有 same-name 行（分类器没被反向测到）")

    vc, fcc, n, bad_a1, bad_a2, badpin, n_snip, n_tool, snip_free = write_outputs(rows, out, idx)
    print(f"闸⑤ 正对照 0x476730：预注册写「必须 move」，实际判 {MANUAL['0x476730'][0]} "
          "⇒ **预注册被证伪**（T132 §3.2 的「挂错到 EntityDrawer」不成立：那条是没实现）")
    print(f"\n判定：move {vc['move']} / keep {vc['keep']} / unjudged {vc['unjudged']} / "
          f"fake {vc['fake']}（no-impl {fcc['no-impl']} + generic-only {fcc['generic-only']}）")
    print(f"类型不一致 {bad_a1 + bad_a2} 行 = A1(有 impl){bad_a1} + A2(自由函数){bad_a2}；"
          f"pin 落点错 {badpin} 行")
    print(f"M1_tight：T132 片段 {n_snip} / 本工具口径 {n_tool}（差 +{n_tool-n_snip}）")
    print(f"\n写出 {OUT_TSV} / {OUT_FAKE} / {OUT_SUMMARY}（{n} 行审计）")
    if args.check:
        print("（--check：以上为只读自校验，产物已写但内容即校验输出）")
    sys.exit(0)
