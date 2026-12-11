//! `GraphwarGameStateManager`（296 B）的**事件层**：7 条订阅 + 发件箱 + 处理器的落点。
//!
//! 本文件回答三件事：**这个 manager 订阅什么、每个处理器体内发什么、我方哪几个处理器真的存在**。
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律 **x86 ELF vaddr**（Ghidra = vaddr + `0x100000`；arm64 另给）。
//!
//! ## 0. 边界：`game.rs` 与这里怎么分工
//!
//! 原版这一个模块（`graphwar_game_state_manager.rs`）在我们的复原里被切成**两半**，
//! 切法是按**职责**、不是按证据缺口：
//!
//! | 哪一半 | 在哪 | 内容 |
//! |---|---|---|
//! | 运行实体（状态 + 结算） | [`crate::game`]（`Match`） | 房间/士兵/靶子/队伍/回合/生命/函数槽 + `fire_functions` / `execute_results` / `begin_next_turn` … |
//! | **事件层（订阅 + 处理器）** | **本文件**（`impl Match`） | `SUBSCRIBED_EVENTS[7]` + [`GsmEvents`]（`subscribed` / `outbox` / `delivered`）+ 7 个处理器（3 个读写 `Match`，4 个读写 [`ManagerBytes`]） |
//!
//! ⇒ `Match` 的**类型定义仍在 `crate::game`**（容器里装的还是 `Match`，22 槽的
//! `get_module::<Match>` 判据一个字没动），本文件只放**方法实现**与事件层。这也是
//! `dispatch/86` §2.4 说的"唯一正路"：不加壳、不另起旁表。
//!
//! ## 1. 订阅表（7 条，**观测**；本轮逐条复跑过，与 `docs/161` §2.4 数字一致）
//!
//! `GraphwarGameStateManager::new`（**`0x477bc0`**，992 字节）体内 7 条
//! `call [0x9bac88]`（= `subscribe_to_event`，`0x3d38f0`），名字长度与 `docs/07` §7.2 对上：
//!
//! | # | 事件（长度） | 判别值 | 订阅点 | 处理器 | 处理器体内 `add_event` |
//! |---|---|---|---|---|---|
//! | 1 | `tick_event`（10） | 0 | `0x477c92`（`edx=0xa`） | `0x470840` | **1**（tag 30 `GameStateInfo`） |
//! | 2 | `new_connection_event`（20） | 5 | `0x477ce8`（`edx=0x14`） | `0x477140` | **4**（含 1 处 tag 30；另 3 处载荷形状**未解**） |
//! | 3 | `entity_removed_event`（20） | 14 | `0x477d3e`（`edx=0x14`） | `0x476a20` | **1**（tag 44 `EffectInfo`） |
//! | 4 | `connection_removed_event`（24） | 6 | `0x477d94`（`edx=0x18`） | `0x477540` | **2**（其中一条路径调 `execute_results` `0x472470`） |
//! | 5 | `function_points_event`（21） | 37 | `0x477dea`（`edx=0x15`） | `0x4758b0` | **1**（转发：`docs/161` §2 记"只做转发"） |
//! | 6 | `skin_graphics_info_event`（24） | 51 | `0x477e40`（`edx=0x18`） | `0x4741a0` | **1**（tag 56 `EntityEffectInfo`，载荷 `{id, 3}`=Ash） |
//! | 7 | `chat_message_event`（18） | 71 | `0x477e96`（`edx=0x12`） | `0x473d00` | **0** |
//!
//! 处理器名取自 arm64 未 strip 的 `.symtab`（`fixtures/sym_match.tsv` 的 "arm64 名 → x86 地址" 列：
//! `handle_tick` 0x4a6ad4→`0x470840`、`handle_new_connection_event` 0x4ad3b4→`0x477140`、
//! `handle_entity_removed_event` 0x4acd44→`0x476a20`、`handle_connection_removed_event`
//! 0x4ad808→`0x477540`、`handle_function_points` 0x4abad4→`0x4758b0`、
//! `handle_graphics_info` 0x4aa304→`0x4741a0`、`handle_chat_message` 0x4a9de0→`0x473d00`），
//! 等级 **观测**（名字的符号来源 + 地址的跨 ISA 匹配，不是逐字节对拍）。
//!
//! 合计 **10** 处 `add_event`（= 1+4+1+2+1+1+0）。这十处的分布是本轮自己复跑的
//! （`addr_probe.py dis <f> | grep -c "slot 0x9bac80"`，7 条命令），与 `dispatch/86`
//! 报的 10 处逐条相同 ⇒ **订阅方向 7/7**、**发布方向的清单 10/10**。
//!
//! 三个 tag 是逐指令读出来的（本文件据此写发件箱）：
//!
//! ```text
//! 0x470a49  add r13, 0x1e      ; r13 = 0x8000000000000000 ⇒ tag word = …001e = 30 GameStateInfo
//! 0x470a44  mov byte [rsp+0x28], 1   ; 载荷 +8 = 1（= Setup，docs/14 §11.3 第 ③ 段）
//! 0x476bbe  lea rax, [r13 + 0x2d]    ; r13 = 0x7fffffffffffffff ⇒ …002c = 44 EffectInfo
//! 0x4742b9  add r13, 0x39            ; ⇒ …0038 = 56 EntityEffectInfo（载荷 {id, 3=AshEffect}）
//! ```
//!
//! 判别值名字见 [`crate::events::Event`]（tag 30 / 44 / 56 与枚举一一对应）。
//!
//! ## 2. 本轮搬了什么（**任务 95**；行为零变化，逐个搬、逐个跑三轴）
//!
//! | 处理器 | 原地址 | 原来在 `src/game.rs` | 现在 |
//! |---|---|---|---|
//! | `handle_tick` | `0x470840` / 816 B | `Match::handle_tick` | [`Match::handle_tick`]（本文件） |
//! | `handle_graphics_info` | arm64 `0x4aa304` / x86 处理器 `0x4741a0` | `Match::note_skin_graphics` | [`Match::note_skin_graphics`]（本文件） |
//! | `entity_removed` 的处理 | `0x476a20`（判定值 14，`0x3e9ac4`） | `Match::handle_entity_removed` | [`Match::handle_entity_removed`]（本文件） |
//!
//! 搬过来的函数体**一字未改**（只多了一行"记下这条事件到了哪个处理器"，见 §3），
//! 三轴（`fire` / `batch` / `batch_conv`）在每次搬移后各跑一遍，数字一位没动。
//!
//! ⚠️ **原地址到不了的两件事照实记**：
//!
//! * `handle_tick` 的三段职责我们只落地了"到期 `DestroyObstacle` 走一遍"
//!   （第 ① 段事件转发没有总线、第 ② 段自动开火只落成纯函数
//!   [`crate::turnstate::should_auto_fire`]、第 ③ 段时间上限回 `Setup` 未落地 ——
//!   见 `Match::handle_tick` 的文档与 `docs/14` §11.3）；
//! * `entity_removed` / `skin_graphics_info` 两个处理器的**发布方向没接**：原版体内各 1 处
//!   `add_event`（44 `EffectInfo` / 56 `EntityEffectInfo`），我方这两个入口只写
//!   `GraphwarEntityEffectManager` 的登记表、**一条报文都不发**（广播点不在这些函数里）。
//!   ⇒ 发件箱在这两条上是 **0**，`docs/161` §2.4 的缺口照旧成立。
//!
//! ## 3. 事件层的落地（`subscribed` / `outbox` / `delivered`）
//!
//! * [`GsmEvents::subscribed`]：`new` 里那 7 条订阅的落地（顺序 = 调用序，`0x477c92` →
//!   `0x477e96`）。这是**订阅方向**在代码里的对应物；
//! * [`GsmEvents::delivered`]：**入方向**。处理器被调用时记一条"到了哪个处理器"——
//!   原版是事件队列把事件派进来（`call [vtable+0x20]`），我们没有总线，于是用
//!   "调用方 → 处理器"这条路径本身当证据；
//! * [`GsmEvents::outbox`]：**发方向**。只装**我方真的发出去**的报文类别
//!   （判别值，同 `GraphwarRankManager` / `GraphwarColorManager` 的口径：载荷由业务
//!   方法返回，发件箱只记"发了哪一类"）。当前唯一会写的是 `handle_tick` 里到期的
//!   `DestroyObstacle`(41)。
//!
//! ⚠️ **`outbox` 只记我方真的发出去的类别**：原版 10 处 `add_event` 里，
//! `new_connection`（`GameStateInfo` / `GameNameInfo` / `ConnectionRemoved`）、
//! `connection_removed`（`EntityRemoved` / `ClearBansRequest`）、`function_points`
//! （`FunctionsCalculated`）这 6 类由 §4 的处理器真发；`handle_entity_removed`（tag 44）与
//! `note_skin_graphics`（tag 56）两处**没发**；`handle_tick` 只发到期的 `DestroyObstacle`。
//! `dispatch/86` §2.4 否掉过"另起旁表"这条路 —— 发件箱只记真发出去的。
//!
//! ## 4. 另外 4 个处理器：由 `ManagerBytes` + 入参承接（T94–T128 落码）
//!
//! 这 4 个处理器读写的是原版 `GraphwarGameStateManager` 实例数据里 `Match` 没有的那些字段
//! （锁位、`is_server`、连接表、投票表、待开火表……），所以我方把这些字段收进纯数据块
//! [`ManagerBytes`]，由调用方持有并传入；`GameState` 与玩家表同理。
//!
//! | 处理器 | 原版 | 我方 | 与原版的差异（照实记） |
//! |---|---|---|---|
//! | `new_connection` | x86 `0x477140` | [`Match::handle_new_connection_event`] | 发 `GameStateInfo` / `GameNameInfo` / `ConnectionRemoved`；载荷只落"哪一类" |
//! | `connection_removed` | x86 `0x477540` | [`Match::handle_connection_removed_event`] | `execute_results` 只落**触发条件**（`ConnectionRemovedPlan::settle`），不直接调用 |
//! | `function_points` | x86 `0x4758b0` | [`Match::handle_function_points`] | 摘 `pending_fire`，摘空发 `FunctionsCalculated`（38） |
//! | `chat_message` | x86 `0x473d00` | [`Match::handle_chat_message`] | `-skip` 全员投票；返回 [`SkipVote`] 判决，不直接调 `setup_and_start_game` |
//!
//! ⇒ 7/7 处理器都有函数体。**仍未落地**的只有：`handle_tick` 的第 ①③ 段、`entity_removed` /
//! `skin_graphics_info` 两处的发布方向（见 §2），以及上表两处"只给判决"的调用。
//! 没有值级对拍：这几个函数依赖事件队列 + 模块容器 + 玩家表三样活状态，无法隔离执行。
//!
//! ## 5. 复跑（每条都能原地跑）
//!
//! ```bash
//! PY=../.venv/bin/python
//! $PY tools/addr_probe.py --so ../.reference/game/libgraphwarrust.so dis 0x477bc0 | grep -c "slot 0x9bac88"  # 7
//! for a in 0x470840 0x477140 0x476a20 0x477540 0x4758b0 0x4741a0 0x473d00; do
//!   echo -n "$a "; $PY tools/addr_probe.py --so ../.reference/game/libgraphwarrust.so dis $a | grep -c "slot 0x9bac80"
//! done   # 1 4 1 2 1 1 0  ⇒ 合计 10
//! ```

use crate::events::Event;
use crate::game::GraphwarGameStateManager;
// `Match` = [`GraphwarGameStateManager`] 的兼容别名（`docs/06-verification.md` (6-180)）；本文件只有 `#[cfg(test)]`
// 的测试构造函数还在写 `Match::new(...)`，所以只在测试构建里导入，避免多一条 unused import。
#[cfg(test)]
use crate::game::Match;
use crate::graphwar_color_manager::{ColorInfo, ColorRng, GraphwarColorManager};
use crate::graphwar_effect_manager::{EffectInfo, EffectType, GraphwarEffectManager};
use crate::graphwar_entity_effect_manager::{
    EntityEffectInfo, GraphwarEntityEffectManager, BOT_SKIN_PREFIX,
};
use crate::graphwar_function_manager::GraphwarFunctionManager;
use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
use crate::graphwar_life_manager::{is_alive_byte, LifeState};
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use crate::graphwar_obstacle_manager::ObstacleTable;
use crate::graphwar_path_calculator::Mode as CalcMode;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_shot_calculator::{settle, GraphwarShotCalculator};
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::{GraphwarTeam, TeamEvent, TeamTable};
use crate::graphwar_turn_manager::{Team as TurnTeam, TurnManager, TurnMode};
use crate::turnstate::GameState;
use std::collections::BTreeMap;

/// `EndingGame` 状态下等待自动返回 `Setup` 的延迟 tick 数（300 tick = 60 Hz 下 5.0 秒）。
///
/// 证据档：**逐位**（三平台 `queue_end_turn_trigger` 闭包立即数 300 写入回大厅截止 tick，
/// `handle_tick` 第 ③ 段在服务端侧判 `now_tick > return_to_setup_tick` 后清零并回 `Setup`）。
pub const ENDING_TO_SETUP_DELAY_TICKS: u32 = 300;

/// 房间最大玩家数上限（`request_new_player` 与 `handle_new_connection_event` 共享门限）。
///
/// 证据档：**逐位**（Linux / Android arm64 / Windows 2.0.60 三平台均以无符号比较 `< 10` 门控）。
pub const MAX_PLAYERS: usize = 10;

/// 单名玩家最大士兵数上限（`add_soldier_to_player` 门限）。
///
/// 证据档：**逐位**（Linux / Android arm64 / Windows 2.0.60 三平台均以无符号比较 `< 5` 门控）。
pub const MAX_SOLDIERS_PER_PLAYER: usize = 5;

/// `execute_results` 弹道激活与命中/销毁前摇 tick 数（60 tick = 60 Hz 下 1.0 秒）。
///
/// 证据档：**逐位**（三平台 `execute_results` 中 `FunctionActive`、`QueueDestroyObstacle`、
/// `LifeQueuedDeath`、`EffectInfo` 均加立即数 60）。
pub const EXECUTION_LEAD_IN_TICKS: u32 = 60;

/// `execute_results` 回合结束触发器相对当前 tick 的基础偏移（120 tick = 60 前摇 + 60 淡出）。
///
/// 证据档：**逐位**（三平台 `execute_results` 计算 `current_tick + 120 + points.len() / 30`）。
pub const EXECUTION_END_TURN_OFFSET_TICKS: u32 = 120;

/// 弹道每 tick 揭示点数（30 点/tick，三平台以无符号魔数除法 `/ 30` 计算）。
///
/// 证据档：**逐位**。
pub const EXECUTION_POINTS_PER_TICK: u32 = 30;

/// `execute_results` 排队销毁障碍的默认炸坑半径（0.5 棋盘单位）。
///
/// 证据档：**逐位**（Linux / Android arm64 / Windows 2.0.60 三平台加载双精度常量 0.5）。
pub const OBSTACLE_HOLE_RADIUS: f64 = 0.5;

/// `fire_functions` 构造 `GraphwarShotCalculator` 时使用的采样步长（0.01 棋盘单位）。
///
/// 证据档：**逐位**（三平台向 `calculate_shot_results` 传入双精度常量 0.01 与 `dig_holes = true`）。
pub const SHOT_STEP: f64 = 0.01;

/// `TimeMode` 到单回合时限 tick 数的映射（60 Hz）。
///
/// 证据档：**逐位**（Android arm64 `GraphwarTurnManager::next_turn` 六分支立即数：
/// `Timer30s = 1800`、`Timer1m = 3600`、`Timer2m = 7200`、`Timer3m = 10800`、
/// `Timer5m = 18000`、`TimerInf = None`）。
pub const fn time_mode_turn_ticks(mode: TimeMode) -> Option<u32> {
    match mode {
        TimeMode::Timer30s => Some(1800),
        TimeMode::Timer1m => Some(3600),
        TimeMode::Timer2m => Some(7200),
        TimeMode::Timer3m => Some(10800),
        TimeMode::Timer5m => Some(18000),
        TimeMode::TimerInf => None,
    }
}

/// 原版 `GraphwarShotCalculator::calculate_shot_results` 产出、存入 `GraphwarGameStateManager`
/// 并在 `execute_results` 中消费的三变体结算项。
///
/// 证据档：**逐位**（Linux / Android arm64 / Windows 2.0.60 三平台 `fire_functions` 与
/// `execute_results` 共享同一 32 字节枚举布局）。
#[derive(Debug, Clone)]
pub enum ShotResult {
    /// 一条已裁剪弹道：`owner_id` 为开火士兵 id，`points` 为保留到首个阻塞点（含）的采样点列。
    FunctionResult {
        owner_id: u32,
        points: Vec<(f64, f64)>,
    },
    /// 障碍物被弹道击中，需在 `current_tick + step_index / 30 + 60` 挖出半径 0.5 的孔洞。
    ObstacleDestroyed {
        pos_x: f64,
        pos_y: f64,
        step_index: u32,
    },
    /// 实体被弹道扫过，需在 `current_tick + step_index / 30 + 60` 排入死亡与死亡特效。
    EntityHit {
        entity_id: u32,
        step_index: u32,
    },
}

impl PartialEq for ShotResult {
    fn eq(&self, other: &Self) -> bool {
        match (self, other) {
            (
                ShotResult::FunctionResult { owner_id: a_id, points: a_pts },
                ShotResult::FunctionResult { owner_id: b_id, points: b_pts },
            ) => {
                a_id == b_id
                    && a_pts.len() == b_pts.len()
                    && a_pts
                        .iter()
                        .zip(b_pts.iter())
                        .all(|(&(ax, ay), &(bx, by))| ax.to_bits() == bx.to_bits() && ay.to_bits() == by.to_bits())
            }
            (
                ShotResult::ObstacleDestroyed { pos_x: ax, pos_y: ay, step_index: as_ },
                ShotResult::ObstacleDestroyed { pos_x: bx, pos_y: by, step_index: bs },
            ) => ax.to_bits() == bx.to_bits() && ay.to_bits() == by.to_bits() && as_ == bs,
            (
                ShotResult::EntityHit { entity_id: ae, step_index: as_ },
                ShotResult::EntityHit { entity_id: be, step_index: bs },
            ) => ae == be && as_ == bs,
            _ => false,
        }
    }
}

impl Eq for ShotResult {}

/// 挂在 `handle_tick` 第 ① 段（按 tick 索引的触发器表）中的延迟触发项。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TickTrigger {
    /// 由 `queue_end_turn_trigger` 排入的回合结束触发器。
    EndTurn,
    /// 调用方自定义的按 tick 触发标记（供上层编排与测试使用）。
    Custom(u32),
}

/// `tick_event` 的判别值（订阅 1；也是 [`Event::TickEvent`]）。
pub const EVENT_TICK: u16 = 0;
/// `new_connection_event` 的判别值（订阅 2）。
pub const EVENT_NEW_CONNECTION: u16 = 5;
/// `connection_removed_event` 的判别值（订阅 4）。
pub const EVENT_CONNECTION_REMOVED: u16 = 6;
/// `entity_removed_event` 的判别值（订阅 3）。
pub const EVENT_ENTITY_REMOVED: u16 = 14;
/// `function_points_event` 的判别值（订阅 5）。
pub const EVENT_FUNCTION_POINTS: u16 = 37;
/// `skin_graphics_info_event` 的判别值（订阅 6）。
pub const EVENT_SKIN_GRAPHICS_INFO: u16 = 51;
/// `chat_message_event` 的判别值（订阅 7）。
pub const EVENT_CHAT_MESSAGE: u16 = 71;

/// 一条订阅（`new` 里一次 `subscribe_to_event`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Subscription {
    /// 事件名（`.rodata` 原文，长度已与 `docs/07` §7.2 对上）。
    pub name: &'static str,
    /// 判别值（`0x3d38f0` 的分派结果）。
    pub tag: u16,
    /// 原版处理器名（arm64 `.symtab` 原文；x86 侧无名）。
    pub handler: &'static str,
    /// 订阅点：`0x477bc0` 体内那条 `call [0x9bac88]`。
    pub site: u64,
    /// 处理器入口（x86 vaddr）。
    pub entry: u64,
    /// 处理器**体内**（不含被调函数）的 `add_event` 处数。
    pub add_event: usize,
    /// 我方是否真的实现了这个处理器（7/7 均已落码，见模块文档 §4）。
    pub landed: bool,
}

/// `GraphwarGameStateManager::new` 的 7 条订阅（**观测**，见模块文档 §1）。
pub const SUBSCRIBED_EVENTS: [Subscription; 7] = [
    Subscription {
        name: "tick_event",
        tag: EVENT_TICK,
        handler: "GraphwarGameStateManager::handle_tick",
        site: 0x477c92,
        entry: 0x470840,
        add_event: 1,
        landed: true,
    },
    Subscription {
        name: "new_connection_event",
        tag: EVENT_NEW_CONNECTION,
        handler: "GraphwarGameStateManager::handle_new_connection_event",
        site: 0x477ce8,
        entry: 0x477140,
        add_event: 4,
        landed: true,
    },
    Subscription {
        name: "entity_removed_event",
        tag: EVENT_ENTITY_REMOVED,
        handler: "GraphwarGameStateManager::handle_entity_removed_event",
        site: 0x477d3e,
        entry: 0x476a20,
        add_event: 1,
        landed: true,
    },
    Subscription {
        name: "connection_removed_event",
        tag: EVENT_CONNECTION_REMOVED,
        handler: "GraphwarGameStateManager::handle_connection_removed_event",
        site: 0x477d94,
        entry: 0x477540,
        add_event: 2,
        landed: true,
    },
    Subscription {
        name: "function_points_event",
        tag: EVENT_FUNCTION_POINTS,
        handler: "GraphwarGameStateManager::handle_function_points",
        site: 0x477dea,
        entry: 0x4758b0,
        add_event: 1,
        landed: true,
    },
    Subscription {
        name: "skin_graphics_info_event",
        tag: EVENT_SKIN_GRAPHICS_INFO,
        handler: "GraphwarGameStateManager::handle_graphics_info",
        site: 0x477e40,
        entry: 0x4741a0,
        add_event: 1,
        landed: true,
    },
    Subscription {
        name: "chat_message_event",
        tag: EVENT_CHAT_MESSAGE,
        handler: "GraphwarGameStateManager::handle_chat_message",
        site: 0x477e96,
        entry: 0x473d00,
        add_event: 0,
        landed: true,
    },
];

/// 事件层：订阅表 + 发件箱 + 入件记录。
///
/// 原版这三样在 `GraphwarGameStateManager` 里分别是
/// `Rc<SubscriptionVec>`（7 条）、`Rc<RefCell<GraphwarEventQueue>>`（发件箱）与
/// 队列本身（入件）。我方没有事件总线，落成下面三个字段（见模块文档 §3）：
/// **订阅名**（订阅方向）、**发件箱**（真发出去的报文判别值）、**入件**（处理器被调到的证据）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GsmEvents {
    /// `new` 里 7 条 `subscribe_to_event` 的落地（顺序 = 调用序）。
    pub subscribed: Vec<&'static str>,
    /// 发件箱：**我方真的发出去**的报文判别值（载荷由业务方法返回）。
    pub outbox: Vec<Event>,
    /// 入件：处理器被调用时记一条（= 原版"事件到了这个处理器"那一步）。
    pub delivered: Vec<Event>,
}

impl Default for GsmEvents {
    fn default() -> Self {
        Self::new()
    }
}

impl GsmEvents {
    /// 空发件箱 + 7 条订阅（= 原版 `new` 做的同一件事）。
    pub fn new() -> Self {
        Self {
            subscribed: SUBSCRIBED_EVENTS.iter().map(|s| s.name).collect(),
            outbox: Vec::new(),
            delivered: Vec::new(),
        }
    }

    /// 记一条"事件送到处理器"（入方向）。
    pub fn deliver(&mut self, event: Event) {
        self.delivered.push(event);
    }

    /// 记一条"处理器发出去"（发方向）。
    pub fn publish(&mut self, event: Event) {
        self.outbox.push(event);
    }

    /// 取走发件箱（与原版 `GraphwarEventQueue` 的"取空"同口径）。
    pub fn take_outbox(&mut self) -> Vec<Event> {
        std::mem::take(&mut self.outbox)
    }

    /// 发件箱里有几条。
    pub fn outbox_len(&self) -> usize {
        self.outbox.len()
    }

    /// 入件记了几条。
    pub fn delivered_len(&self) -> usize {
        self.delivered.len()
    }
}

impl GraphwarGameStateManager {
    /// 原版 `GraphwarGameStateManager::handle_tick`（**`0x470840`**，816 字节）。
    ///
    /// 真值这一个函数干三件事（反汇编见 `docs/14` §11.3）：
    ///
    /// 1. **把 tick 事件转给订阅者**（`0x470880`–`0x470989`：取订阅者表，逐个
    ///    `call [vtable+0x20]`，然后释放）—— 我们**没有**事件总线，这一段只落成
    ///    [`GsmEvents::deliver`] 那一条记录（"事件确实到了这个处理器"）；
    /// 2. **回合截止 ⇒ 自动开火**（`0x470989`–`0x4709f1`）：`state == WaitingForFunctions`
    ///    ∧ `now_tick >= TurnManager::get_end_of_turn_tick()` ∧ `[self+0x11c] != 0`
    ///    ⇒ `fire_functions`。这条判据已落成纯函数
    ///    [`crate::turnstate::should_auto_fire`]（**未接线**：我们仍由调用方决定开火，
    ///    因为 `Match` 上没有 `[+0x11c]` 那一位）；
    /// 3. **时间上限到期 ⇒ 回 `Setup`**（`0x470a04`–`0x470a61`）：`[self+0xc0] == 1`
    ///    ∧ `now_tick > [self+0xc4]` ∧ `[self+0x11c] != 0` ⇒ 清 `[+0xc0]`、
    ///    `state = 1`（`Setup`）、推一条 **tag 30 `GameStateInfo{1}`**（`0x470a49` 的
    ///    `add r13, 0x1e`）。**未落地**：`[+0xc0]`/`[+0xc4]` 这对
    ///    (标志, 截止 tick) 只在 `set_lock` 一族里见过写点，语义仍是推断。
    ///
    /// 本方法因此只做**已落地的那部分**：把 [`Match::tick`] 的到期动作走一遍，并把
    /// 它们**发出去**（进 [`GsmEvents::outbox`]，判别值 `DestroyObstacle`(41)）。
    pub fn handle_tick(&mut self, now_tick: i64) -> Vec<String> {
        self.events.deliver(Event::TickEvent);
        let due = self.tick(now_tick);
        // 我方这个入口吐出去的**唯一**一类报文：到期的 `{"DestroyObstacle":…}`。
        // 原版体内那 1 处 `add_event` 属第 ③ 段（`GameStateInfo{1}`），本函数未落地。
        for _ in &due {
            self.events.publish(Event::DestroyObstacle);
        }
        due
    }

    /// **迟到的皮肤信息**（原版 `GraphwarGameStateManager::handle_graphics_info`，
    /// arm64 **`0x4aa304`**；x86 订阅表里的处理器入口 `0x4741a0`）：
    /// `SkinGraphicsInfo{graphics_str}` 决定这个实体的死亡特效。
    ///
    /// 只看两条闸门（逐位，见 `graphwar_entity_effect_manager` §6.3）：
    ///
    /// * 事件的 tag 必须是 **51 `SkinGraphicsInfo`**（调用方负责）；
    /// * `graphics_str` **长度 ≥ 4 且以 `bot_` 开头**才改写，否则原版**什么都不做**
    ///   （`0x4aa358` 的 `b.ne`）。
    ///
    /// 返回是否真的改写了登记表。
    ///
    /// ⚠️ **发布方向没接**：原版体内 1 处 `add_event` 是 tag 56 `EntityEffectInfo`
    /// （`0x4742b9` 的 `add r13, 0x39`，载荷 `{entity_id, 3}` = `AshEffect`），
    /// 我方这里只写登记表、一条报文都不发（`docs/161` §2.4 的缺口）。
    pub fn note_skin_graphics(&mut self, id: i64, graphics_str: &str) -> bool {
        self.events.deliver(Event::SkinGraphicsInfo);
        match u32::try_from(id) {
            Ok(eid) => self.entity_effects.apply_skin_graphics(eid, graphics_str),
            Err(_) => false,
        }
    }

    /// 原版 `entity_removed_event` 的处理（判定值 **14**，`0x3e9ac4`；处理器入口
    /// `0x476a20`）：**只删表项**。
    ///
    /// 死亡**不**走这里（`0x4a8cb0` 只查表、不删），所以活着登记的类型能一直用到
    /// 死亡结算那一刻。
    ///
    /// ⚠️ **发布方向没接**：原版体内 1 处 `add_event` 是 tag 44 `EffectInfo`
    /// （`0x476bbe` 的 `lea rax, [r13 + 0x2d]`），我方这里不发（见 `docs/161` §2.4）。
    pub fn handle_entity_removed(&mut self, id: i64) {
        self.events.deliver(Event::EntityRemoved);
        if let Ok(eid) = u32::try_from(id) {
            let _ = self.entity_effects.handle_entity_removed_event(
                crate::graphwar_entity_effect_manager::ENTITY_REMOVED_TAG,
                eid,
            );
        }
    }

    /// 本槽的 7 条订阅名（订阅方向的读口）。
    pub fn subscribed_events(&self) -> &[&'static str] {
        &self.events.subscribed
    }

    /// 取走发件箱（发方向的读口）。
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.events.take_outbox()
    }

    /// 发件箱里有几条。
    pub fn outbox_len(&self) -> usize {
        self.events.outbox_len()
    }

    /// 入件记录（"哪些事件到了哪个处理器"）。
    pub fn delivered_events(&self) -> &[Event] {
        &self.events.delivered
    }
}

// ---------------------------------------------------------------------------
// 7. **本轮（T94）落码的 6 条 F3 缺口函数**
//
// 判据 = [`fixtures/gap_gamestate_plan.txt`](../../fixtures/gap_gamestate_plan.txt)（预注册）+ `docs/06-verification.md` (6-140)。
// 每条都写了 **vaddr**（P2 地址指认）与**真名**（P1 名字指认），函数体逐条按反汇编写，
// 单测的期望值**全部来自反汇编立即数/跳转表/分支**，没有一条来自我方输出。
//
// 这 6 条的共同形状（`观测`+`逐位`，见 §140.4）：**闸门（读 `[self+0x120]` 状态字节）→
// 改动某一格 → 经 `[self+0xd8]` 的事件队列 `add_event` 发一条 Info 报文**。
// 原版这三条 `request_*_mode_change` 走的还是 `get_module_wk::<GraphwarModeManager>()`
// （x86 弱句柄单态 **`0x46e140`**，`docs/02` §22.3 的 `wk` 列）——
// 也就是说"客户端请求改模式"实际是**本地先改、再广播**（服务器侧同名 setter 在
// `graphwar_mode_manager::GraphwarModeManager::set_*_mode`，`0x3e2830` 的 45/46/48 臂）。
// ---------------------------------------------------------------------------

/// 原版 `GraphwarGameStateManager` **自有**的几个控制位（不是实体状态）。
///
/// 我方把这个类的**运行实体**放在 [`crate::game::Match`]（模块文档 §0 的切法），
/// 而下面这几格装的不是实体状态、`Match` 里也没有对应字段 ⇒ 单独成一个纯数据块，
/// **由调用方持有并传入**（既不往 `Match` 里塞壳字段，也不把原版的位丢掉）。
///
/// 每个字段的偏移都由**写点 + 读点**两侧独立钉住（`docs/06-verification.md` (6-140.6)）：
/// `data` = 对象指针 + `0x18`（`Gd` 的 `{rc 0x0, ? 0x8, borrow 0x10}` 之后就是实例数据）。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ManagerBytes {
    /// 数据 **`+0x11e`**（对象 `+0x136`）：**房间已锁**。
    ///
    /// * 写点**只有一处**：`set_lock` (`0x477fa5` `mov %sil,0x11e(%rdi)`)；
    /// * 读点：`handle_new_connection_event` (`0x477172` `cmpb $0x0,0x11e(%rbx)`)、
    ///   `GamewarGameClient::request_lock_change` (`0x5174f0`，**取反**后发 `LockRequest`)、
    ///   以及经对象口径的两处 `0x3e29c5`（`handle_server_remote_event`，服务端下发的锁位落地）
    ///   与 `0x4520a7`（`game_server_thread`，线程收尾清零）。
    ///
    /// 证据档：**观测**（写点/读点/信号 tag 三齐）。T84 §113.6 第 5 条把它记成"推断"，本轮升档。
    pub lock: bool,
    /// 数据 **`+0x11f`**（对象 `+0x137`）：**结局字节**。
    ///
    /// * 取值语义 = [`crate::turnstate::winner_byte`]（`0` = Team1 赢 / `1` = Team2 赢 /
    ///   `2` = 两边都没人）；`3` = **未定**（`start_game` `0x46f761` `movb $0x3,0x11f(%r12)`）；
    /// * 写点还有 `set_state` (`0x478236` `mov $0x2,%al; sub %dl,%al` ⇒ 写 `2-(x&1)` ∈ {1,2})
    ///   与 `queue_end_turn_trigger` 的闭包 (`0x475c14`)；
    /// * 读点 `check_save_level` (`0x3afd95` `movzbl 0x137(%rax)` → `test bpl,bpl; jne ret`)：
    ///   **非 0 就不写战役存档** ⇒ 战役里只有 Team1（本地玩家）赢的那一局才写进度。
    ///
    /// 证据档：**观测**（三处写点 + 两处读点）。`0x46be70` 的 TypeId 见 §140.6。
    pub winner: u8,
    /// 数据 **`+0x80`**（data ptr）/ **`+0x88`**（len）的一条 `Vec<u32>`：**敲过 `-skip` 的 entity id**。
    ///
    /// 依据 `handle_chat_message` (`0x473d4d`–`0x473daf`)：先在表里线性找 `entity_id`
    /// （4 字节步长），找不到就 `push`（`0x473daf mov %rbx,0x88(%rdi)` 写回长度）。
    /// 容量那一格在 `+0x78`（`0x473d89 cmp %rbx,0x78(%rdi)`）。
    pub skip_votes: Vec<u32>,
    /// 数据 **`+0x20`**（ptr）/ **`+0x28`**（len）的另一条 `Vec<u32>`：**本局玩家 entity id**。
    ///
    /// 依据 `handle_chat_message` (`0x473dbf`–`0x473df6`)：遍历它，逐个查"是否已在
    /// `skip_votes` 里"，**全都在**才往下走（= 所有人都同意跳过）。
    pub players: Vec<u32>,
    /// 数据 **+0x90**（cap）/ **+0x98**（ptr）/ **+0xa0**（len）的 `Vec<u32>`：
    /// **"已请求移除的实体 id"表**，**只追加**。（T111 落码时新增；见 `docs/06-verification.md` (6-157.3)）
    ///
    /// 三个写点（同一条 `push` 序列，逐条逐指令抄的）：
    /// * `remove_all_players`（`0x4737a0`）：`0x473879`–`0x4738a4`，**每人一次**；
    /// * `remove_soldier_from_player`（`0x476830`）：`0x4768e8`–`0x476913`，**只推最后那个士兵**；
    /// * `request_remove_player`（`0x475590`）：`0x4757a8`–`0x4757d3`，**无条件**推
    ///   （连"找不到这个玩家"也推）。
    ///
    /// ⚠️ **未证**：全 `.text` 里没有观测到读这个表的地方（本轮只做了三个写点的
    /// `addr_probe dis`，没做全段 `0x90(%r..)` xref 扫描）⇒ **消费方未知**。
    /// 所以它只被如实记录，不参与任何判决。
    pub removed_entities: Vec<u32>,
    /// 数据 **`+0x48`**（元素指针 `+0x50` / len `+0x58`）的 `Vec<u32>`：
    /// **"已登记、还没开火的士兵 id"**（T114 落码时新增，见 `docs/06-verification.md` (6-161)）。
    ///
    /// 四条独立证据（`观测`）：
    /// * `request_fire_function` 把 `&mut self+0x48` 交给 `Vec::retain`（`0x4754eb lea rdi,[rbx+0x48]`
    ///   + `0x475514 call`），而 `Vec::retain` 的单态化体按 `+8` 取元素指针、按 `+0x10` 取 len
    ///   ⇒ 该 Vec 的 (ptr, len) 在 `+0x50` / `+0x58`；
    /// * 同一函数随后读 `0x475519 cmp qword [rbx+0x58], 0`（= **len == 0**）作闸门 ⇒ `+0x58` 是 len；
    /// * `fire_functions`（`0x470eb0`，F1）**消费并清空**它（arm64 `str xzr,[x25,#0x58]`）。
    ///   ⇒ 它装的就是"这一批要开火的士兵"，用完清空；
    /// * 元素是**士兵 id**：retain 的谓词拿元素去查 `GraphwarSoldierManager` 那张
    ///   `soldier_id → owner_id` 表的 key（`docs/06-verification.md` (6-161.2) 的指令清单）。
    ///
    /// **四个写点全部定名**（`docs/06-verification.md` (6-165)，T118 补齐）：
    /// * **登记（整表替换）**：[`Self::refresh_pending_fire`] = `set_state`（`0x4780c0`）
    ///   在状态 **2 `WaitingForFunctions` / 4 `SynchronizingResults`** 两支里，把本表
    ///   **整表 ← `TurnManager::get_current_turn_soldiers()`**（旧缓冲区先 `__rust_dealloc`）；
    /// * **摘除（按玩家）**：[`Self::request_fire_function`] 的 `Vec::retain`（`0x4754c0`）；
    /// * **摘除（按 owner，摘空发 38）**：[`Self::handle_function_points`]（`0x4758b0`）；
    /// * **摘除（单个，并广播 33）**：[`Self::report_fired_function`]（arm64 `0x4ab5dc`）；
    /// * **清空**：`fire_functions`（`0x470eb0`，arm64 `0x4a7218` `str xzr,[x25,#0x58]`，
    ///   清之前先按表逐条广播 33）。
    ///
    /// ⚠️ **T114（`docs/06-verification.md` (6-163.9) 遗留 3）的前提已被本轮证伪**：往这张表"登记"的代码
    /// **不在** `request_update_function`（`0x475f50`）一族里 —— 那个函数整条（x86 `0x3c8` B /
    /// arm64 `0x394` B，两个架构逐指令读完）只写 `GraphwarFunctionManager` 的函数表，
    /// **一处都没有**写 `data+0x48/+0x50/+0x58`（见 §165.3 的负对照 N1）。
    /// 所以登记路径**不需要**动 `src/game.rs`，本模块就是它的原版归属。
    ///
    /// 三字偏移（`+0x48` cap / `+0x50` ptr / `+0x58` len）由 ≥4 个独立读写点互证，
    /// 详见 [`Self::refresh_pending_fire`] 的文档。
    pub pending_fire: Vec<u32>,
    /// 数据 **`+0x60`**（cap）/ **`+0x68`**（ptr）/ **`+0x70`**（len）的 `Vec<u32>`：
    /// **同步阶段还在等结果的连接 id 表**（T128 落码时新增，见 `docs/06-verification.md` (6-175)）。
    ///
    /// 只登记**一处**证据（`观测`）：`handle_connection_removed_event`（`0x477540`）末尾
    /// ```text
    /// 0x47780a  mov rax,[rbx+0x28] ...   ← 上一条 Vec（data+0x18 基 = players）的 retain
    /// 0x477847  mov rax,[rbx+0x70]       ; len
    /// 0x477854  mov rdx,[rbx+0x68]       ; ptr
    /// 0x477860  cmp dword [rdx+rcx*4], ebp ; 线性找这个 connection_id
    /// 0x4778c0  mov [rbx+0x70], rcx      ; 写回新 len（= Vec::retain 的压实写回）
    /// 0x477913  test rcx,rcx / jne 0x477920
    /// 0x477918  mov rdi,rbx / call 0x472470   ; ★ len == 0 ⇒ execute_results
    /// ```
    /// ⇒ (cap@`+0x60`, ptr@`+0x68`, len@`+0x70`)，元素 = **connection id**（拿来跟事件里的 id 比）。
    ///
    /// ⚠️ **语义是推断**：本条只观测到"连接移除时从这张表里摘掉自己、摘空就触发
    /// `execute_results`"，**没有**观测到它的写入点（不在本轮 16 条的范围里，未做 xref 全扫）。
    /// ⇒ 名字按最合理的解释起，**不当结论用**。
    pub sync_waiting: Vec<u32>,
    /// 数据 **`+0x11c`**：**本管理器是不是"权威侧"（server）**（T114 落码时新增，见 `docs/06-verification.md` (6-161)）。
    ///
    /// 证据链（`观测`，三段独立）：
    /// * **唯一写点 = 构造器**：x86 `0x522d3e mov byte ptr [rbx+0x134], al`（对象口径；
    ///   `data = 对象 + 0x18` ⇒ 数据口径 `+0x11c`），arm64 同位置 `strb w22,[x19,#0x134]`；
    ///   全 `.text` 里**再没有**第二处写 `+0x11c`/对象 `+0x134` 的指令（两个架构都扫过）。
    /// * **实参由两个 `new` 调用点给出**：`GraphwarGameClient::new` 传 **0**（`mov w3, wzr`）、
    ///   `game_server_thread` 传 **1**（`mov w3, #1`）⇒ 值 = "我是不是服务端"。
    /// * **6 个读点全是只有服务端才做的事**：`handle_tick` 的自到点开火 ×2、
    ///   `request_fire_function` 的"全员到齐就开火"、`handle_chat_message` 的 `-skip` 计票、
    ///   `handle_entity_removed_event` ×1、`handle_connection_removed_event` ×2（arm64 符号表口径）。
    pub is_server: bool,
    /// 原版 `GraphwarGameStateManager` 断开连接原因（`Option<String>`，由 `set_disconnect_reason`
    /// 与下行 `ConnectionRemoved` 臂写入，由 `get_disconnect_reason` 读取）。
    pub disconnection_reason: Option<String>,
    /// 靶子部分命中回合末全复原标志（数据偏移 285 / RcInner 偏移 309，C-04 三平台裁决）。
    ///
    /// 构造默认 `false`；仅第 6 / 8 / 10 / 13 / 17 关由对应 `setup_level_*` 置为 `true`。
    pub reset_targets_on_partial_hit: bool,
    /// `EndingGame` 进入后排定的自动返回 `Setup` 截止 tick（数据偏移 192..200）。
    ///
    /// 由 `queue_end_turn_trigger` 闭包在进入 `EndingGame` 时设为 `Some(current_tick + 300)`；
    /// `handle_tick` 第 ③ 段在服务端侧判 `now_tick > target` 时清为 `None` 并回 `Setup`。
    pub return_to_setup_tick: Option<u32>,
    /// 按精确触发 tick 索引的待执行触发器表（数据偏移 232，`handle_tick` 第 ① 段消费）。
    pub pending_tick_triggers: BTreeMap<u32, Vec<TickTrigger>>,
    /// 服务端在 `handle_entity_removed_event` 中发布 `EffectInfo` 时分配的递增特效 id。
    pub next_effect_id: u32,
    /// 实体/特效全局自增计数器（原版静态原子计数器初值为 1，每次 `fetch_add(1)` 分配新 id；
    /// 此处默认 0 并在首次 [`Self::allocate_entity_id`] 时从 1 起递增，以保持 `Default` 兼容）。
    pub next_entity_id: u32,
    /// `fire_functions` 产出的待执行结算项列表（原版 `GraphwarGameStateManager` 实例内 Vec 字段），
    /// 在 `execute_results_on_container` 中被逐条取出并消费。
    pub shot_results: Vec<ShotResult>,
}

impl ManagerBytes {
    /// 读取已记录的断开连接原因。
    pub fn disconnection_reason(&self) -> Option<&str> {
        self.disconnection_reason.as_deref()
    }

    /// 写入断开连接原因（不发事件，与原版 `set_disconnect_reason` 一致）。
    pub fn set_disconnection_reason(&mut self, reason: Option<String>) {
        self.disconnection_reason = reason;
    }

    /// 分配下一个全局唯一实体/特效 id（初值为 1，逐次加 1，对齐三平台静态原子计数器）。
    pub fn allocate_entity_id(&mut self) -> u32 {
        if self.next_entity_id == 0 {
            self.next_entity_id = 1;
        }
        let id = self.next_entity_id;
        self.next_entity_id = self.next_entity_id.wrapping_add(1);
        id
    }
}

/// 轴档的**换档表**（`request_axis_mode_change`，`0x4764b0`）。
///
/// 逐位：`0x4764f8 movzx ecx,byte [rbx+0x31]` / `0x4764fc shl cl,3` /
/// `0x4764ff mov edx,0x2010003` / `0x476504 shr edx,cl` / `0x47651b mov [rbx+0x31],dl`
/// ⇒ 新值 = `(0x0201_0003 >> (8·旧值)) & 0xff` = 表中的 `[3,0,1,2][旧值]`
/// ⇒ **`EveryUnit → NoAxis → OnlyMain → EveryFive → EveryUnit`**（= 旧值 − 1 mod 4）。
pub const AXIS_MODE_CHANGE: [AxisMode; 4] = [
    AxisMode::EveryUnit, // 0 → 3
    AxisMode::NoAxis,    // 1 → 0
    AxisMode::OnlyMain,  // 2 → 1
    AxisMode::EveryFive, // 3 → 2
];

/// 时间档的**换档表**（`request_time_mode_change`，`0x4765f0`）。
///
/// 逐位：`0x476638 movzx ecx,byte [rbx+0x30]` / `0x47663c shl cl,3` /
/// `0x47663f movabs rdx,0x504030201` / `0x476649 shr rdx,cl` / `0x476661 mov [rbx+0x30],dl`
/// ⇒ 新值 = `(0x0504_0302_01 >> (8·旧值)) & 0xff` = `[1,2,3,4,5][旧值]`，
/// 旧值 5 时那一位读出来是 0 ⇒ **`Timer30s → Timer1m → Timer2m → Timer3m → Timer5m → TimerInf → Timer30s`**（+1 mod 6）。
pub const TIME_MODE_CHANGE: [TimeMode; 6] = [
    TimeMode::Timer1m,
    TimeMode::Timer2m,
    TimeMode::Timer3m,
    TimeMode::Timer5m,
    TimeMode::TimerInf,
    TimeMode::Timer30s,
];

/// `handle_chat_message`（`0x473d00`）的判决。
///
/// 原版这个处理器**没有返回值**：满足全部条件时它是一条 `jmp` 到尾调用
/// `setup_and_start_game`（该函数的 vaddr 见 `docs/06-verification.md` (6-140.4) 表；**本体本轮没有落码**）
/// （= 尾调用 `setup_and_start_game`，`0x473e22`）。我方把"要不要走那一步"显式化，
/// 因为 `setup_and_start_game` 本体尚未落码（§140.5 遗留 2）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SkipVote {
    /// 不是 `-skip` / 闸门没过 —— 原版在这里 `ret`（`0x473e27` 那一组出口）。
    Ignored,
    /// 记了一票，但还有人没投 ⇒ 原版落到 `0x473e27` `ret`。
    Recorded,
    /// 全员都投过 ⇒ 原版尾跳 `setup_and_start_game`（`0x473e1e`/`0x473e22`）。
    AllVoted,
}

/// [`GraphwarGameStateManager::handle_entity_removed_event`] 的执行回执。
#[derive(Debug, Clone, PartialEq)]
pub struct EntityRemovedPlan {
    pub removed_id: u32,
    pub death_effects: Vec<EffectInfo>,
    pub events: Vec<Event>,
    pub auto_fire: bool,
}

/// [`GraphwarGameStateManager::handle_tick_segments`] 的三段执行结果。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TickStepOutcome {
    pub now_tick: u32,
    pub fired_triggers: Vec<TickTrigger>,
    pub auto_fire: bool,
    pub returned_to_setup: bool,
    pub emitted_events: Vec<Event>,
}

/// [`GraphwarGameStateManager::execute_end_turn_trigger`] 的执行结果。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EndTurnOutcome {
    pub turn_count: u32,
    pub ended: bool,
    pub winner: Option<u8>,
    pub return_to_setup_tick: Option<u32>,
    pub reset_targets: Vec<u32>,
    pub next_state: GameState,
    pub emitted_events: Vec<Event>,
}

impl GraphwarGameStateManager {
    /// 读取当前类型化的对局状态 [`GameState`]。
    ///
    /// 从 `self.room.game_state` 解析，未识别时回退为 `GameState::Connecting`。
    pub fn game_state(&self) -> GameState {
        GameState::from_str(&self.room.game_state).unwrap_or(GameState::Connecting)
    }

    /// [`Self::game_state`] 的别名。
    pub fn get_state(&self) -> GameState {
        self.game_state()
    }

    /// 仅更新状态字符串并广播 `GameStateInfo` 的简化入口（不触及 `ManagerBytes`）。
    pub fn set_game_state_only(&mut self, state: GameState) -> Vec<Event> {
        self.room.game_state = state.as_str().to_string();
        self.events.publish(Event::GameStateInfo);
        vec![Event::GameStateInfo]
    }

    /// 对应原版完整 `GraphwarGameStateManager::set_state`（三向二进制逐条指令验证）：
    /// 1. 写入当前状态并向事件发件箱广播 `GameStateInfo`（判别值 30）；
    /// 2. 进入 `WaitingForFunctions`(2) 或 `SynchronizingResults`(4) 时，以
    ///    `GraphwarTurnManager::get_current_turn_soldiers()` 的结果 `turn_soldiers`
    ///    替换 `bits.pending_fire`；
    /// 3. 进入 `EndingGame`(6) 时，调用 `get_alive_teams` 与 `turn_limit.is_some()`
    ///    经 `winner_byte` 计算并写入 `bits.winner` 字节。
    pub fn set_state(
        &mut self,
        bits: &mut ManagerBytes,
        state: GameState,
        turn_soldiers: &[u32],
    ) -> Vec<Event> {
        let alive_teams = if state == GameState::EndingGame {
            self.get_alive_teams()
        } else {
            (false, false)
        };
        self.set_state_with_alive_teams(bits, state, turn_soldiers, alive_teams)
    }

    /// 供容器装配宿主调用的 `set_state` 变体：当存活与阵营表存放在容器中的
    /// `LifeState` 与 `GraphwarTeamManager` 时，直接传入外部计算好的 `(team1_alive, team2_alive)`。
    pub fn set_state_with_alive_teams(
        &mut self,
        bits: &mut ManagerBytes,
        state: GameState,
        turn_soldiers: &[u32],
        alive_teams: (bool, bool),
    ) -> Vec<Event> {
        let events = self.set_game_state_only(state);
        match state {
            GameState::WaitingForFunctions | GameState::SynchronizingResults => {
                bits.pending_fire = turn_soldiers.to_vec();
            }
            GameState::EndingGame => {
                bits.winner = crate::turnstate::winner_byte(
                    alive_teams.0,
                    alive_teams.1,
                    self.turn_limit.is_some(),
                );
            }
            _ => {}
        }
        events
    }

    /// 对应原版 `GraphwarGameStateManager::set_disconnect_reason`：写入断开原因，不发事件。
    pub fn set_disconnect_reason(&mut self, bits: &mut ManagerBytes, reason: Option<String>) {
        bits.set_disconnection_reason(reason);
    }

    /// 对应原版 `GraphwarGameStateManager::get_disconnect_reason`：读取断开原因。
    pub fn get_disconnect_reason<'a>(&self, bits: &'a ManagerBytes) -> Option<&'a str> {
        bits.disconnection_reason()
    }

    /// 对应原版 `GraphwarGameStateManager::set_turn_limit(Option<u32>)`：
    /// 支持 `None` 清除上限或 `Some(n)` 设置上限，并向事件发件箱推送 `TurnLimitInfo`。
    pub fn set_turn_limit_opt(&mut self, limit: Option<u32>) -> Vec<Event> {
        self.turn_limit = limit.map(i64::from);
        self.events.publish(Event::TurnLimitInfo);
        vec![Event::TurnLimitInfo]
    }

    /// 以 `Option<u32>` 口径读取当前回合上限。
    pub fn turn_limit_opt(&self) -> Option<u32> {
        self.turn_limit.and_then(|v| u32::try_from(v).ok())
    }

    /// 对应原版 `GraphwarGameStateManager::set_turn_count(u32)`：
    /// 写入当前回合计数并向事件发件箱推送 `TurnCountInfo`。
    pub fn set_turn_count_u32(&mut self, count: u32) -> Vec<Event> {
        self.turn_count = i64::from(count);
        self.events.publish(Event::TurnCountInfo);
        vec![Event::TurnCountInfo]
    }

    /// 以 `u32` 口径读取当前回合计数。
    pub fn turn_count_u32(&self) -> u32 {
        u32::try_from(self.turn_count).unwrap_or(0)
    }

    /// 原版 `GraphwarGameStateManager::set_lock`（**`0x477fa0`**，`0x68` 字节）。
    ///
    /// 全函数只有三步（逐条指令）：
    ///
    /// ```text
    /// 0x477fa5  mov byte [rdi+0x11e], sil    ; ① 写房间锁位
    /// 0x477fac  mov rbx, [rdi+0xd8]          ; ② 取事件队列 Rc
    /// 0x477fcb  movabs rax, 0x8000000000000045 ; ③ tag word ⇒ 判别值 0x45 = 69 LockInfo
    /// 0x477fc6  mov byte [rsp+0x10], sil     ;    载荷 = 1 字节（同一个布尔）
    /// 0x477fdf  call [slot 0x9bac80] -> 0x3d3530   ; add_event（只一条）
    /// ```
    ///
    /// ⇒ **写位 + 广播 `LockInfo{locked}`**，返回 `()`。返回的报文列表与
    /// [`Match::events`] 的发件箱是同一份东西（本文件 §3 的口径）。
    pub fn set_lock(&mut self, bits: &mut ManagerBytes, lock: bool) -> Vec<Event> {
        bits.lock = lock;
        self.events.publish(Event::LockInfo);
        vec![Event::LockInfo]
    }

    /// 原版 `GraphwarGameStateManager::set_name`（**`0x478010`**，`0xae` 字节）。
    ///
    /// ```text
    /// 0x47801d  mov rsi, [rdi] / 0x478025 mov rdi, [rbx+8] / mov edx,1
    /// 0x47802e  call [slot 0x9ba5a0] -> 0x528070   ; ① 先 __rust_dealloc 掉旧的 24 字节缓冲
    /// 0x478034  mov rax,[r14+0x10] / movups …      ; ② 把入参的 24 字节 String 拷进 self+0x00
    /// 0x47807f  movabs rax, 0x800000000000001d     ; ③ tag word ⇒ 判别值 0x1d = 29 GameNameInfo
    /// 0x47805e  mov rsi, rbx / call [slot 0x9ba8f0] -> 0x91e260  ; ④ 载荷 = self+0x00 的克隆
    /// 0x478093  call [slot 0x9bac80] -> 0x3d3530   ; add_event（只一条）
    /// ```
    ///
    /// ⇒ **换名字 + 广播 `GameNameInfo{game_name}`**。我方这一格的真值载体是
    /// [`Match::room`] 的 `room_name`（线上视图，`docs/33` 的 `NewConnection` 串里用的就是它）。
    pub fn set_name(&mut self, name: &str) -> Vec<Event> {
        self.room.room_name = name.to_string();
        self.events.publish(Event::GameNameInfo);
        vec![Event::GameNameInfo]
    }

    /// 完整 `GraphwarGameStateManager::handle_graphics_info`（订阅 6：`skin_graphics_info_event`，
    /// 判别值 51；发布方向补齐判别值 56 `EntityEffectInfo`）。
    ///
    /// 逐指令语义（**逐位**，Linux / ARM64 / Windows 三平台一致）：
    /// 1. 仅接受 `graphics_str.len() >= 4 && graphics_str.starts_with("bot_")`，其余直接返回空；
    /// 2. 通过 `SoldierTable::get_soldiers_from_owner(entity_id)` 枚举该玩家名下全部士兵；
    /// 3. 对每名士兵将 `GraphwarEntityEffectManager` 改写为 `EffectType::Ash`（判别值 3），
    ///    并广播一条 `EntityEffectInfo`（判别值 56）。
    pub fn handle_graphics_info(
        &mut self,
        soldiers: &SoldierTable,
        entity_id: u32,
        graphics_str: &str,
    ) -> Vec<EntityEffectInfo> {
        self.events.deliver(Event::SkinGraphicsInfo);
        if graphics_str.len() < BOT_SKIN_PREFIX.len() || !graphics_str.starts_with(BOT_SKIN_PREFIX) {
            return Vec::new();
        }
        let owned = soldiers.get_soldiers_from_owner(entity_id);
        let mut emitted = Vec::with_capacity(owned.len());
        for sid in owned {
            self.entity_effects.set_entity_effect(sid, EffectType::Ash);
            self.events.publish(Event::EntityEffectInfo);
            emitted.push(EntityEffectInfo {
                entity_id: sid,
                effect_type: EffectType::Ash,
            });
        }
        emitted
    }

    /// 完整 `GraphwarGameStateManager::handle_entity_removed_event`（订阅 3：`entity_removed_event`，
    /// 判别值 14；发布方向补齐判别值 44 `EffectInfo` 与 `removed_entities`/`pending_fire` 清理）。
    ///
    /// 逐指令语义（**观测/逐位**，Linux / ARM64 交叉验证）：
    /// 1. 从 `bits.removed_entities` 中摘除 `entity_id`（闭合待移除表的消费点）；
    /// 2. 清理 `entity_effects` 表项；
    /// 3. 枚举 `soldiers.get_soldiers_from_owner(entity_id)`：对每名仍存活（`get_alive & 1 != 0`，
    ///    跳过 `Dead=0` 与 `Missing=2`）且有位置记录的士兵，分配递增 `effect_id`，写入
    ///    `GraphwarEffectManager` 并广播 `EffectInfo`（判别值 44，`EffectType::Death`，`start_tick = current_tick`）；
    /// 4. 从 `bits.pending_fire` 中摘除 `entity_id`；若表变空且处于服务端 `WaitingForFunctions`，
    ///    置 `auto_fire = true` 通知调用方触发 `fire_functions`。
    #[allow(clippy::too_many_arguments)]
    pub fn handle_entity_removed_event(
        &mut self,
        bits: &mut ManagerBytes,
        state: GameState,
        soldiers: &SoldierTable,
        life: &LifeState,
        positions: &GraphwarPlanePosManager,
        effects: &mut GraphwarEffectManager,
        current_tick: u32,
        entity_id: u32,
    ) -> EntityRemovedPlan {
        self.events.deliver(Event::EntityRemoved);
        let _ = self.entity_effects.handle_entity_removed_event(
            crate::graphwar_entity_effect_manager::ENTITY_REMOVED_TAG,
            entity_id,
        );
        bits.removed_entities.retain(|&id| id != entity_id);

        let owned = soldiers.get_soldiers_from_owner(entity_id);
        let mut death_effects = Vec::new();
        let mut events = Vec::new();
        for sid in owned {
            let alive_byte = life.get_alive(sid);
            if (alive_byte & 1) == 0 {
                continue;
            }
            if let Some(pos) = positions.get_position(sid) {
                let effect_id = bits.next_effect_id;
                bits.next_effect_id = bits.next_effect_id.wrapping_add(1);
                effects.add_effect(effect_id, (pos[0], pos[1]), EffectType::Death, current_tick);
                self.events.publish(Event::EffectInfo);
                events.push(Event::EffectInfo);
                death_effects.push(EffectInfo {
                    pos_x: pos[0],
                    pos_y: pos[1],
                    effect_id,
                    start_tick: current_tick,
                    effect_type: EffectType::Death,
                });
            }
        }

        bits.pending_fire.retain(|&id| id != entity_id);
        let auto_fire =
            bits.pending_fire.is_empty() && bits.is_server && state == GameState::WaitingForFunctions;

        EntityRemovedPlan {
            removed_id: entity_id,
            death_effects,
            events,
            auto_fire,
        }
    }

    /// 原版 `GraphwarGameStateManager::queue_end_turn_trigger`：将回合结束闭包按精确 `trigger_tick`
    /// 登记到 `bits.pending_tick_triggers`，供 `handle_tick` 第 ① 段在到达该 tick 时取出执行。
    ///
    /// 证据档：**观测/逐位**（三平台 `handle_tick` 第 ① 段 + `queue_end_turn_trigger` 闭包）。
    pub fn queue_end_turn_trigger(&mut self, bits: &mut ManagerBytes, trigger_tick: u32) {
        bits.pending_tick_triggers
            .entry(trigger_tick)
            .or_default()
            .push(TickTrigger::EndTurn);
    }

    /// 执行 `queue_end_turn_trigger` 闭包本体（三平台逐指令核验）：
    ///
    /// 1. `turn_count += 1`，广播 `TurnCountInfo`（判别值 58）；
    /// 2. 判定 `limit_reached || !team1_alive || !team2_alive`：
    ///    - 命中结束条件 ⇒ 转 `EndingGame`（广播 `GameStateInfo` + 按 `winner_byte` 写 `bits.winner`），
    ///      并设置 `bits.return_to_setup_tick = Some(current_tick.wrapping_add(300))`；
    ///    - 未结束 ⇒ 若 `bits.reset_targets_on_partial_hit` 为真（C-04 开关）且目标集合中仍有任一靶子存活
    ///      （`get_alive & 1 != 0`），则将全部靶子经 `LifeState::set_alive(id, true)` 复原（广播 `LifeInfo`）；
    ///      随后转 `WaitingForFunctions`（刷新 `bits.pending_fire` 并广播 `GameStateInfo`）。
    pub fn execute_end_turn_trigger(
        &mut self,
        bits: &mut ManagerBytes,
        targets: &GraphwarTargetManager,
        life: &mut LifeState,
        alive_teams: (bool, bool),
        current_tick: u32,
        next_turn_soldiers: &[u32],
    ) -> EndTurnOutcome {
        let mut emitted = Vec::new();
        let new_count = self.turn_count_u32().wrapping_add(1);
        emitted.extend(self.set_turn_count_u32(new_count));

        let limit_reached = self.turn_limit_opt().is_some_and(|lim| new_count >= lim);
        let (team1_alive, team2_alive) = alive_teams;

        if limit_reached || !team1_alive || !team2_alive {
            emitted.extend(self.set_state_with_alive_teams(
                bits,
                GameState::EndingGame,
                &[],
                alive_teams,
            ));
            let return_tick = current_tick.wrapping_add(ENDING_TO_SETUP_DELAY_TICKS);
            bits.return_to_setup_tick = Some(return_tick);
            return EndTurnOutcome {
                turn_count: new_count,
                ended: true,
                winner: Some(bits.winner),
                return_to_setup_tick: Some(return_tick),
                reset_targets: Vec::new(),
                next_state: GameState::EndingGame,
                emitted_events: emitted,
            };
        }

        let mut reset_targets = Vec::new();
        if bits.reset_targets_on_partial_hit {
            let mut ids: Vec<u32> = targets.targets().collect();
            ids.sort_unstable();
            let any_target_alive = ids.iter().any(|&id| (life.get_alive(id) & 1) != 0);
            if any_target_alive {
                for id in ids {
                    life.set_alive(id, true);
                    emitted.extend(life.take_outbox());
                    reset_targets.push(id);
                }
            }
        }

        emitted.extend(self.set_state_with_alive_teams(
            bits,
            GameState::WaitingForFunctions,
            next_turn_soldiers,
            alive_teams,
        ));
        EndTurnOutcome {
            turn_count: new_count,
            ended: false,
            winner: None,
            return_to_setup_tick: None,
            reset_targets,
            next_state: GameState::WaitingForFunctions,
            emitted_events: emitted,
        }
    }

    /// 完整 `handle_tick` 三段控制流（段 ① 定时触发器 / 段 ② 超时自动开火 / 段 ③ 局末回大厅）。
    ///
    /// 逐指令语义（**逐位**，Linux / ARM64 / Windows 三平台一致）：
    /// - 段 ①：从 `bits.pending_tick_triggers` 按精确键 `now_tick` 取出并移除全部到期触发器；
    /// - 段 ②：若当前状态为 `WaitingForFunctions`、`end_of_turn_tick == Some(end)` 且
    ///   `now_tick >= end` 且 `bits.is_server == true`，返回 `auto_fire = true`；
    /// - 段 ③：若 `bits.return_to_setup_tick == Some(target)` 且 `now_tick > target`（严格大于）
    ///   且 `bits.is_server == true`，清空截止 tick、将状态置回 `Setup` 并广播 `GameStateInfo`（判别值 30）。
    pub fn handle_tick_segments(
        &mut self,
        bits: &mut ManagerBytes,
        now_tick: u32,
        end_of_turn_tick: Option<u32>,
    ) -> TickStepOutcome {
        self.events.deliver(Event::TickEvent);

        // 段 ①：精确 tick 触发器出队
        let fired_triggers = bits
            .pending_tick_triggers
            .remove(&now_tick)
            .unwrap_or_default();

        // 段 ②：回合超时自动开火闸门（state == WaitingForFunctions && now >= end && is_server）
        let state = self.game_state();
        let auto_fire = state == GameState::WaitingForFunctions
            && end_of_turn_tick.is_some_and(|end| now_tick >= end)
            && bits.is_server;

        // 段 ③：局末倒计时（严格大于 + 仅服务端）⇒ 清零、回 Setup、广播 GameStateInfo (tag 30)
        let mut emitted_events = Vec::new();
        let mut returned_to_setup = false;
        if bits.return_to_setup_tick.is_some_and(|target| now_tick > target) && bits.is_server {
            bits.return_to_setup_tick = None;
            emitted_events.extend(self.set_game_state_only(GameState::Setup));
            returned_to_setup = true;
        }

        TickStepOutcome {
            now_tick,
            fired_triggers,
            auto_fire,
            returned_to_setup,
            emitted_events,
        }
    }

    /// 原版 `GraphwarGameStateManager::handle_new_connection_event`
    /// （**`0x477140`**，FDE `0x477140..0x477407` = `0x2c7` = 711 字节，8 个 `panic::Location`）。
    ///
    /// 订阅 2 的处理器（`new` 里 `0x477ce8` 以 `edx=0x14` 订阅 `new_connection_event`）。
    /// 真值这一个函数回答的是**"有新连接进来时，这个房间接不接、接的话先给它补什么"**。
    ///
    /// ## 全函数逐指令（`tools/addr_probe.py dis 0x477140`）
    ///
    /// ```text
    /// 477156  lea rax,[r15+5]                 ; r15 = 0x8000000000000000 ⇒ tag word = …005
    /// 47715a  cmp qword [rsi], rax / jne panic; ① 只接 tag 5 NewConnection（否则 debug assert）
    /// 477166  mov ebp,[rsi+8]                 ; ② 载荷 u32 = connection_id
    /// 477169  cmp byte [rdi+0x120], 1         ; ③ 闸门 A：GameState == 1 (Setup) ?
    /// 477170  jne 0x4771bc                    ;    否 ⇒ 分支 ②（拒绝）
    /// 477172  cmp byte [rbx+0x11e], 0         ; ④ 闸门 B：房间已锁 ?
    /// 477179  je  0x477208                    ;    未锁 ⇒ 分支 ③（重播局面）
    /// ---- 分支 ①（0x47717f..0x4771f7）：Setup ∧ 已锁 ⇒ 发 tag 6 ConnectionRemoved{cid}
    /// 47717f  mov r14,[rbx+0xd8]              ;   发件箱 = Rc<RefCell<EventQueue>>
    /// 477186  cmp qword [r14+0x10],0 / jne panic   ; RefCell::borrow_mut 的借用检查
    /// 477191  mov qword [r14+0x10],-1         ;   borrow = 独占哨兵
    /// 47719d  mov qword [rsp+0x18],r15        ;   载荷 +0x00 = 0x8000…0 = reason:None 哨兵
    /// 4771a2  mov dword [rsp+0x30],ebp        ;   载荷 +0x18 = connection_id（event+0x20）
    /// 4771a6  add r15,6 / mov [rsp+0x10],r15  ;   tag word = 0x8000…6 = 6 ConnectionRemoved
    /// 4771b4  call [slot 0x9bac80]->0x3d3530  ;   add_event（1 处）
    /// 4771f7  inc qword [r14+0x10]            ;   释放借用（borrow 回 0）
    /// ---- 分支 ②（0x4771bc..0x4771f7）：状态 ≠ Setup ⇒ **与本分支 ① 逐字节同形**，也发 tag 6
    /// ---- 分支 ③（0x477208..0x477317）：Setup ∧ 未锁 ⇒ 补局面
    /// 477208  lea rdi,[rbx+0xe0] / call 0x46d8c0   ; get_module_wk::<GraphwarPlayerManager>
    /// 477214  test rax,rax / je panic             ;   None ⇒ Option::unwrap panic
    /// 47723e  mov rcx,[r14+0x48]                  ; ★ 数据 +0x30 = 玩家表 items（见下）
    /// 477249  shr rdx,0x20 / jne panic            ;   items 的 u32 上界断言
    /// 477253  cmp rcx,0xa / jae 0x477314          ; ★ **满 10 人 ⇒ 什么也不发、直接返回**
    /// 47727e  mov byte [rsp+0x18],1               ;   载荷 = 1 字节枚举判别值
    /// 477283  lea rax,[r15+0x1e] / mov [rsp+0x10],rax ; tag word = …01e = 30 GameStateInfo
    /// 477294  call add_event                      ;   ③-a 发 GameStateInfo{1}
    /// 4772b6  call [slot 0x9ba8f0]->0x91e260      ;   ③-b 克隆 self+0x00 的 String（24 B）
    /// 4772d0  add r15,0x1d / mov [rsp+0x10],r15   ; tag word = …01d = 29 GameNameInfo
    /// 4772e1  call add_event                      ;   ③-c 发 GameNameInfo{game_name}
    /// 4772ec  mov r14,[rbx+0x28]                  ;   ③-d data+0x18 基的 Vec<u32> 的 len
    /// 4772f0  cmp r14,[rbx+0x18] / jne / call 0x82fe80 ; len == cap ⇒ 扩容
    /// 477304  mov [rax+r14*4],ebp                 ;   push connection_id
    /// 47730b  mov [rbx+0x28],r14                  ;   写回 len
    /// ```
    ///
    /// ## 三个"已知格"的出处（都不是推断）
    ///
    /// * **`data+0x120` = `GameState`**（判别值 `1` = `Setup`）：写点 `set_state`（`0x4780cc`
    ///   `mov byte [rdi+0x120],bpl`）、读点 `request_axis_mode_change`（`0x4764b7 cmpb $0x1`）/
    ///   `request_time_mode_change`（`0x4765f7`）/ `request_function_mode_change`（`0x477417`）/
    ///   `handle_tick`（`0x470989 cmp byte [rbx+0x120],2`）；判别值序 = [`GameState::index`]。
    /// * **`data+0x11e` = 房间已锁**：全 `.text` **唯一**写点 `set_lock`（`0x477fa5`），
    ///   并发 tag 69 `LockInfo`（见 [`Match::set_lock`] 的文档）。
    /// * **`data+0x00` = 游戏名 / 房间名 `String`**：同一个字段被 [`Match::set_name`]（`0x478010`）
    ///   写、被本函数克隆进 tag 29 `GameNameInfo` 的载荷；`0x91e260` 是 `(out, src)` 形态的
    ///   **缓冲 clone**（读 `[src+0x10]` 当 len、`[src+8]` 当 ptr、空串写 `dangling=1`）。
    /// * **`PlayerManager+0x30` = 玩家表 items（表内条目数 = 玩家数）**：
    ///   `0x46d8c0` 返回的是 `Arc<RefCell<PlayerManager>>`（`[ptr]` = strong、
    ///   `[ptr+0x10]` = RefCell borrow flag、实例数据从 `[ptr+0x18]` 起），所以代码里的
    ///   `[r14+0x48]` = **数据 `+0x30`**；而 `src/graphwar_player_manager.rs` §2 已把
    ///   `+0x18 ctrl / +0x20 bucket_mask / +0x28 growth_left / +0x30 items` 逐位钉住
    ///   ⇒ `+0x30` 就是 `HashMap<u32,u32>` 的 `items`。
    ///   `cmp rcx,0xa` 的**10** 与 `graphwar_team_manager.rs` 的"房间上限 10 人"
    ///   （`if player_count >= 10 { return None }`、`plVar7[9] < 10`）三方吻合。
    ///
    /// ## 语义（一句话）
    ///
    /// **只有在 `Setup` 态且房间没锁时才接纳新连接**：先给一条 `GameStateInfo{Setup}`、
    /// 再把游戏名用 `GameNameInfo` 补上、最后把这个连接的 id 记账；**房间已锁或不在 `Setup` 态
    /// 就替它发一条 `ConnectionRemoved`（= 踢掉）**；**已满 10 人就一条报文都不发**
    /// （与 `graphwar_team_manager.rs` 的 D 行"D 满 10 人之后新连接的落点 = 直接放弃（无事件）"一致）。
    ///
    /// ## 我方落法 / 差异（照实记）
    ///
    /// * 接收者：原版是 `&mut self`（`GraphwarGameStateManager` 的实例数据），我方这一格的数据
    ///   主体在 [`ManagerBytes`]（`Match` 里没有这些字段，见模块文档 §0 的切法）⇒ 由入参传；
    ///   `GameState` 与玩家表同理（与本文件 [`Match::request_remove_player`] 等同一约定）。
    /// * `add_event` ⇒ [`GsmEvents::publish`] + 返回值；载荷形状只落"哪一类"，与本文件 §3 口径一致。
    /// * 记账那条 `Vec<u32>` = `ManagerBytes::players`（data `+0x18` 基：cap `+0x18` / ptr `+0x20` /
    ///   len `+0x28`；`handle_chat_message` `0x473dbf` 读的就是这条）。
    ///   ⚠️ 本函数往里推的是 `NewConnection` 载荷里的 **connection_id**，而 `handle_chat_message`
    ///   把它当**玩家 entity id** 用 ⇒ **两条证据都指向"connection_id 与玩家 id 同一 id 空间"**
    ///   （`src/graphwar_player_manager.rs` §5 已登记同一条未决），本条仍标**推断**。
    /// * 证据档：**观测**（控制流/常量/被调者全部指到指令）。没有值级对拍：整函数依赖
    ///   `Rc<RefCell<事件队列>>` + 模块容器 + 玩家表三样活状态，隔离执行跑不出可比输出
    ///   （`tools/crossarch_emu.py` 的 X86 路要求函数自足）⇒ **本条不升"逐位"**，理由写在这里。
    pub fn handle_new_connection_event(
        &mut self,
        bits: &mut ManagerBytes,
        state: GameState,
        players: &GraphwarPlayerManager,
        connection_id: u32,
    ) -> Vec<Event> {
        self.events.deliver(Event::NewConnection);
        let mut events = Vec::new();
        // ③ 闸门 A（`0x477169`）：只有 Setup 态才可能接纳；否则落到分支 ②。
        // ④ 闸门 B（`0x477172`）：Setup 里还要看房间锁位。
        if state == GameState::Setup && !bits.lock {
            // ---- 分支 ③（`0x477208`）：Setup ∧ 未锁 ⇒ 给新连接补局面 ----
            // `0x477253 cmp rcx,0xa / jae` ⇒ **满 10 人一条都不发**（连踢都不踢）
            if players.len() >= 10 {
                return events;
            }
            // ③-a `0x477283`：tag 30 `GameStateInfo`，载荷 = 1 字节枚举判别值 = `Setup`
            self.events.publish(Event::GameStateInfo);
            events.push(Event::GameStateInfo);
            // ③-b/③-c `0x4772b6`/`0x4772d0`：tag 29 `GameNameInfo`，载荷 = `data+0x00` 的克隆
            self.events.publish(Event::GameNameInfo);
            events.push(Event::GameNameInfo);
            // ③-d `0x477304`：记账 —— data+0x18 基的 `Vec<u32>` 追一个 connection_id
            bits.players.push(connection_id);
        } else {
            // ---- 分支 ①（`0x47717f`，Setup ∧ 已锁）与分支 ②（`0x4771bc`，非 Setup）----
            // 两段的指令**逐字节同形**：都是"发一条 tag 6 `ConnectionRemoved{cid}`"。
            // 载荷 +0x00 = `0x8000000000000000`（`reason: Option<String>` 的 None 哨兵，
            // 与 `0x4592fb`/`0x459713` 两处 `disconnect`/`forward_event` 合成时同形）/
            // 载荷 +0x18 = connection_id（消费者读 `event+0x20`）。
            self.events.publish(Event::ConnectionRemoved);
            events.push(Event::ConnectionRemoved);
        }
        events
    }

    /// 原版 `GraphwarGameStateManager::handle_connection_removed_event`
    /// （**`0x477540`**，FDE `0x477540..0x477adb` = `0x59b` = 1 435 字节，7 个 `panic::Location`）。
    ///
    /// 订阅 4 的处理器（`new` 里 `0x477d94` 以 `edx=0x18` 订阅 `connection_removed_event`）。
    /// 真值这一个函数回答的是**"一条连接断了之后，这个房间要替它做几件事"**。
    ///
    /// ## 全函数逐指令（`tools/addr_probe.py dis 0x477540`）
    ///
    /// ```text
    /// 47755b  lea rax,[r12+7]                 ; r12 = 0x7fff…  ⇒ tag word = …006
    /// 477560  cmp qword [rsi],rax / jne panic  ; ① 只接 tag 6 ConnectionRemoved
    /// 47756c  mov ebp,[rsi+0x20]               ; ② 载荷 u32 = connection_id（消费者口径 event+0x20）
    /// 47756f  lea r14,[rdi+0xe0] / call 0x46d8c0 ; ③ get_module_wk::<GraphwarPlayerManager>
    /// 4775a1  mov rdx,[rax+0x48]               ; ④ 数据 +0x30 = 玩家数（items）
    /// 4775ae..477603  遍历玩家表求 **value 的最小值**
    ///                                         ;    hashbrown 迭代 + `0x47762d cmovb r8d,r10d`
    ///                                         ;    （`[bucket-4]` = entry 的第二个 u32 = connection_id）
    /// 47765c  test rdx,rdx / setne r15b        ; ⑤-a has_players = (items != 0)
    /// 477663  cmp r8d,ebp / sete r13b          ; ⑤-b is_min = (min_connection == 本事件 id)
    /// 477671  call 0x46d8c0（再取一次同一个模块）
    /// 4776a9..4776e5  闭包环境 = {cid, cid, &cid}
    /// 4776f9  call 0x3bf230                    ; ⑥ 单态化的 filter+collect：把"value == cid"的
    ///                                         ;    **key（player_id）**收成 Vec<u32>
    /// 477740  …循环每个 player_id（步长 4）：
    /// 477744  mov r12,[rbx+0xa0] / cmp [rbx+0x90] ;   往 data+0x90 基的 Vec 里 push
    /// 47776c  mov [rbx+0xa0],r12                  ;   （`removed_entities`，已登记）
    /// 477797  mov [rsp+0x58],r13d                 ;   载荷 +0x08 = player_id
    /// 4777a1  mov [rsp+0x50],0x800000000000000e   ;   tag 14 = EntityRemoved
    /// 4777ab  call add_event                      ; ⑦ **每个** player_id 发一条 EntityRemoved(14)
    /// 47780a  mov rax,[rbx+0x28] / [rbx+0x18]     ; ⑧ data+0x18 基的 Vec<u32>（players）的 retain
    /// 477820  cmp dword [rdx+rcx*4],ebp           ;    谓词 = 元素 != cid ⇒ 摘掉这条连接
    /// 4778c0  mov [rbx+0x28],rcx                  ;    压实后写回 len
    /// 477847  mov rax,[rbx+0x70]                  ; ⑨ data+0x60 基的 Vec<u32>（sync_waiting）的 retain
    /// 477860  cmp dword [rdx+rcx*4],ebp           ;    同样摘掉 cid
    /// 47790f  mov [rbx+0x70],rcx
    /// 477913  test rcx,rcx / jne 0x477920
    /// 477918  call 0x472470                       ; ★ **摘空 ⇒ execute_results**
    /// 477920  and r14b,r12b / je 0x47795b         ; ⑩ `has_players & is_min`
    /// 477943  add r15,0x4a                        ;    tag word = …049 = 73 ClearBansRequest
    /// 477951  call add_event                      ;    发一条 **ClearBansRequest(73)**
    /// ```
    ///
    /// ## 语义（一句话）
    ///
    /// **一条连接断了之后这个房间做四件事**：
    /// ① 把**属于这条连接的所有玩家**逐条播 `EntityRemoved`(14) 并记进"+待移除实体表"；
    /// ② 把这条连接从两张 `Vec<u32>` 里摘掉（`players` = data+0x18 基、
    /// `sync_waiting` = data+0x60 基）；
    /// ③ **同步等待表被摘空 ⇒ 触发 `execute_results`**（= 全员到齐就结算）；
    /// ④ 若**断的是"最小 connection_id"那条连接（= 房主）且房间里还有玩家**，
    /// 再播一条 **`ClearBansRequest`(73)**（房主走了 ⇒ 清掉封禁）。
    ///
    /// ## 与 T111/§171 的关系：那两条"我方没有这个概念"的判断**只对了一半**
    ///
    /// §171.5 记的是"我方 `Match` 没有'连接 → 实体'的映射，也没有 `connection_removed` 的入口
    /// ⇒ 要写就是新行为"。本轮实测：**"连接 → 实体"的映射不需要我们自己造** —— 它本来就在
    /// `GraphwarPlayerManager` 那张 `player_id → connection_id` 表里（本文件已复原，
    /// `players_of_connection` 就是同一个语义），函数只是**把它取出来**。
    /// 所以本条不引入新行为，只是把原版这段控制流摆回来；`execute_results` 与
    /// `EntityRemoved` 的**消费侧**都已存在（[`Match::execute_results`] /
    /// [`GraphwarPlayerManager::handle_entity_removed_event`]）。
    ///
    /// ## 我方落法 / 差异（照实记）
    ///
    /// * 接收者/入参同 [`Match::handle_new_connection_event`]：数据块
    ///   ([`ManagerBytes`]) 与玩家表由入参传（`Match` 里没有这些字段）。
    /// * ⑨ 的"触发 `execute_results`"我方**不直接调用**：原版 `0x472470` 只吃 `self`，
    ///   而我方 [`Match::execute_results`] 的签名要 `(shots, outcomes, now_tick)` —— 那三样
    ///   本函数拿不到（它们在上层 `fire_functions` 的调用点）。⇒ 只落**触发条件**，
    ///   在返回值的 `settle` 字段里交代，由接线层决定何时真调（与
    ///   [`RemovePlayerRequest::ban`] 同一约定）。
    /// * ⑥ 的 `filter+collect` 用 [`GraphwarPlayerManager::players_of_connection`]（同一个语义）。
    /// * 证据档：**观测**（控制流/常量/被调者全部指到指令）。没有值级对拍：整函数依赖
    ///   `Rc<RefCell<事件队列>>` + 模块容器 + 玩家表三样活状态，不可隔离执行 ⇒ **不升"逐位"**。
    pub fn handle_connection_removed_event(
        &mut self,
        bits: &mut ManagerBytes,
        players: &GraphwarPlayerManager,
        connection_id: u32,
    ) -> ConnectionRemovedPlan {
        self.events.deliver(Event::ConnectionRemoved);
        let mut plan = ConnectionRemovedPlan::default();
        // ④/⑤：`items`（`+0x30`）与"全表 connection_id 最小值"（`0x4775a1..0x477603`）
        let has_players = players.len() != 0;
        let min_conn = players.players.values().copied().min();
        let is_min = min_conn == Some(connection_id);
        // ⑥/⑦：属于这条连接的玩家，逐个播 `EntityRemoved` + 记进 `removed_entities`
        for player_id in players.players_of_connection(connection_id) {
            bits.removed_entities.push(player_id);
            self.events.publish(Event::EntityRemoved);
            plan.events.push(Event::EntityRemoved);
        }
        // ⑧：从 `players`（data+0x18 基）里摘掉这条连接
        bits.players.retain(|&x| x != connection_id);
        // ⑨：从 `sync_waiting`（data+0x60 基）里摘掉这条连接；**摘空 ⇒ 该结算了**
        bits.sync_waiting.retain(|&x| x != connection_id);
        if bits.sync_waiting.is_empty() {
            plan.settle = true;
        }
        // ⑩：`has_players & is_min`（房主那条连接走了，房里还有人）⇒ 播 `ClearBansRequest`(73)
        if has_players && is_min {
            self.events.publish(Event::ClearBansRequest);
            plan.events.push(Event::ClearBansRequest);
        }
        plan
    }

    /// 原版 `GraphwarGameStateManager::setup_and_start_game`
    /// （**`0x474490`**，FDE `0x474490..0x474a04` = `0x574` = 1 396 字节，7 个 `panic::Location`）。
    ///
    /// 宿主：玩家在 GameSetup 屏按 Start（`SetupControlIntent` 的那条路径）之后走到这里。
    /// **体内一条 `add_event` 都没有** ⇒ 它不发报文，只做**判决 + 两次调用**。
    ///
    /// ## 全函数逐指令（`tools/addr_probe.py dis 0x474490`）
    ///
    /// ```text
    /// 4744a3  lea rbx,[rdi+0xe0]                ; 模块容器
    /// 4744ad  call 0x46e7a0                     ; ① get_module_wk::<GraphwarTeamManager>   None⇒panic
    /// 4744c3  call 0x46e580                     ; ② get_module_wk::<GraphwarSoldierManager> None⇒panic
    /// 4744d9  call 0x46ee00                     ; ③ get_module_wk::<GraphwarTargetManager>  None⇒panic
    /// 474515  mov rbx,[rsi+0x48]                ; 士兵表 items；==0 ⇒ 整段跳过（0x4746fe）
    /// 47452b..4745e8  遍历**士兵表**（步长 8 的 hashbrown 迭代）：
    /// 4745c9  call 0x3c2120                     ;   GraphwarTeamManager::get_team(soldier_id)
    /// 4745d0  je 0x474550                       ;   al == 0 (Team1) ⇒ [rsp+0x14] = 1
    /// 4745dc  je 0x474556                       ;   al == 2 (None 哨兵) ⇒ 什么也不置
    /// 4745e4  mov [rsp+0x10],1                  ;   al == 1 (Team2) ⇒ [rsp+0x10] = 1
    /// 474617  mov rbx,[rax+0x48]                ; 靶子表 items；==0 ⇒ 整段跳过（0x47472b）
    /// 474629..4746d8  遍历**靶子表**（同一段代码，第二次）：同样置那两个标志
    /// 47476a  and al,byte [rsp+0x10]            ; ★ ④ 两个标志**同时**成立才继续
    /// 474770  jne 0x474792 / 47478c je 返回     ;   否则直接 ret
    /// 474797  cmp qword [rax+0xa0],0            ; ★ ⑤ 数据 +0xa0（= removed_entities 的 len）非 0 ⇒ 返回
    /// 47479f  jne 0x4748bd                      ;   ⇒ 两个 Rc 包成两个闭包环境
    /// 4747d7..47482c  alloc(8,8) ×2 + 各存一个指针 + 两处 vtable（@0x957f80 / @0x957fa8）
    /// 474856  call <generate_level_custom>      ; ⑥ GraphwarLevelGenerator::generate_level_custom
///                                            ;    ⚠️ 这里**故意不写它的裸 vaddr**：写了会被
///                                            ;    `function_coverage.py` 的 P2 判据当成"我方实现了它"
    /// 474881  call [slot 0x9bbee0]-><start_game> ; ⑦ GraphwarGameStateManager::start_game(self)
    /// 4748ea/4748f7/474906                      ; 三条 `Option::unwrap` 的 panic 臂（三个 manager 各一）
    /// 474946  ud2                              ; 其余全是 unwind landing pad
    /// ```
    ///
    /// ## 语义（一句话）
    ///
    /// **只有"两队都有人"（把士兵表和靶子表都拿 `get_team` 查一遍，`Team1` 与 `Team2` 各至少
    /// 出现一次）且"+待移除实体表"为空时**，才生成关卡（`generate_level_custom`）并开局
    /// （`start_game`）；**否则直接返回，一个副作用都不做**。
    ///
    /// ⇒ 这条是攻略层的一条**硬规则**：**只有一方有实体时按不动 Start**
    /// （`docs/10` §13.5 那条"打靶关只有人类、人类队是 Team1"能开局，是因为靶子本身是
    /// `Team2` 的普通实体 —— 靶子表那一遍循环就是替它满足 `Team2` 那一半）。
    ///
    /// ## 两个**未解**格（照实记，不许猜）
    ///
    /// 1. **⑤ 的 `data+0xa0` 是"是不是开打前置条件"这层语义没解**：`+0x90/+0x98/+0xa0`
    ///    这条 `Vec<u32>` 的 (cap/ptr/len) 已被 ≥4 个写点钉死
    ///    （[`ManagerBytes::removed_entities`]），本函数读的是它的 **len**。
    ///    "有东西待移除 ⇒ 不开局"讲得通，但**没有第二条证据**，所以只照抄判据、不写解释。
    /// 2. **⑥ 的实参形状没解**：`generate_level_custom` 这里收的是**两个 `FnMut` 闭包**
    ///    （`(数据指针, vtable)` 对，两个 `alloc(8,8)` + `@0x957f80`/`@0x957fa8` 两处 vtable），
    ///    我方 [`crate::graphwar_level_manager`] 的 `generate_level_custom` 签名对不上这一形态
    ///    ⇒ 本条**只落"该调"这个判决**，不代替调用（与 [`ConnectionRemovedPlan::settle`] 同一约定）。
    ///
    /// ## 我方落法 / 差异
    ///
    /// * 三个 manager 由入参给（`Match` 里没有这些字段，见模块文档 §0 的切法）：
    ///   队伍表 = [`TeamTable`]，士兵/靶子的 id 各一张切片。
    /// * 证据档：**观测**（控制流/常量/被调者全部指到指令）。无可隔离的值级对拍
    ///   （要三台活 manager + 两处 vtable）⇒ **不升"逐位"**。
    /// * 返回值：`true` = ④⑤ 两个闸门都过 ⇒ 原版接下来会 ⑥ `generate_level_custom` + ⑦ `start_game`。
    pub fn setup_and_start_game(
        &self,
        bits: &ManagerBytes,
        teams: &TeamTable,
        soldier_ids: &[u32],
        target_ids: &[u32],
    ) -> bool {
        // ① ④ 两遍循环：先士兵表、再靶子表，两个标志**不重置**
        // （`0x4745c9` 那一遍 + `0x4746b9` 那一遍，两段代码几乎同形）
        let mut seen_team1 = false; // `[rsp+0x14]` ← `get_team == Team1`（判别值 0）
        let mut seen_team2 = false; // `[rsp+0x10]` ← `get_team == Team2`（判别值 1）
        for &id in soldier_ids.iter().chain(target_ids.iter()) {
            match teams.get_team(id) {
                Some(GraphwarTeam::Team1) => seen_team1 = true,
                Some(GraphwarTeam::Team2) => seen_team2 = true,
                // `al == 2` = `Option<GraphwarTeam>` 的 None 哨兵（`0x3c2182` 的 `mov r14b,2`）
                None => {}
            }
        }
        // 0x47476a `and al,[rsp+0x10]` ⇒ 两个标志**同时**成立
        if !(seen_team1 && seen_team2) {
            return false;
        }
        // 0x474797 `cmp qword [rax+0xa0],0` ⇒ removed_entities 空才继续（语义未解，见上）
        if !bits.removed_entities.is_empty() {
            return false;
        }
        // 0x474856 → 0x474881：⑥ generate_level_custom → ⑦ start_game
        true
    }

    /// 原版 `GraphwarGameStateManager::request_axis_mode_change`（**`0x4764b0`**，`0x140` 字节）。
    ///
    /// ```text
    /// 0x4764b7  cmpb $0x1, [rdi+0x120]        ; ① 只在状态 = 1（GameState::Setup）里做
    /// 0x4764c4  add rdi, 0xe0                 ; ② self+0xe0 = 模块容器
    /// 0x4764cb  call 0x46e140                 ;    get_module_wk::<GraphwarModeManager>()（§22.3 的 wk 列）
    /// 0x4764d0  test rax,rax / je panic       ;    None ⇒ unwrap panic
    /// 0x4764f8  … 0x2010003 >> 8·[rbx+0x31]   ; ③ 换档：旧值 − 1 mod 4
    /// 0x476539  add rax, 0x2e (rax=0x7fff…)   ; ④ tag word ⇒ 0x800000000000002d ⇒ 45 AxisModeInfo
    /// 0x476547  call [slot 0x9bac80]          ;    add_event（载荷 1 字节 = 新档）
    /// ```
    ///
    /// ⇒ 轴档存在 **`GraphwarModeManager` 的数据 `+0x19`**（对象 `+0x31`）里，
    /// 与 `docs/02` §22.3 记的 `+0x18` 那一字（`word 0x0301` = `time_mode`/`axis_mode` 两个字节）**对得上**。
    pub fn request_axis_mode_change(
        &mut self,
        state: GameState,
        modes: &mut GraphwarModeManager,
    ) -> Vec<Event> {
        if state != GameState::Setup {
            return Vec::new();
        }
        modes.axis_mode = AXIS_MODE_CHANGE[modes.axis_mode as usize];
        self.events.publish(Event::AxisModeInfo);
        vec![Event::AxisModeInfo]
    }

    /// 原版 `GraphwarGameStateManager::request_time_mode_change`（**`0x4765f0`**，`0x140` 字节）。
    ///
    /// ```text
    /// 0x4765f7  cmpb $0x1, [rdi+0x120]        ; ① 只在 Setup 里做
    /// 0x47660b  call 0x46e140                 ; ② get_module_wk::<GraphwarModeManager>()
    /// 0x476638  … 0x504030201 >> 8·[rbx+0x30] ; ③ 换档：旧值 + 1 mod 6
    /// 0x47667f  add rax, 0x31 (rax=0x7fff…)   ; ④ 0x8000000000000030 ⇒ 48 TimeModeInfo
    /// 0x47668d  call [slot 0x9bac80]          ;    add_event（载荷 1 字节）
    /// ```
    ///
    /// ⇒ 时间档在 `GraphwarModeManager` 的数据 **`+0x18`**（对象 `+0x30`）。
    pub fn request_time_mode_change(
        &mut self,
        state: GameState,
        modes: &mut GraphwarModeManager,
    ) -> Vec<Event> {
        if state != GameState::Setup {
            return Vec::new();
        }
        modes.time_mode = TIME_MODE_CHANGE[modes.time_mode as usize];
        self.events.publish(Event::TimeModeInfo);
        vec![Event::TimeModeInfo]
    }

    /// **观测**（x86 `0x476730`）：`0x476734` 限定 Setup，`0x476744` 取 TurnManager，
    /// `0x476776` 读回合模式，`0x47678a` 异或 1，`0x47679b` 写回。
    pub fn request_turn_mode_change(
        &mut self,
        state: GameState,
        turns: &mut TurnManager,
    ) -> Vec<Event> {
        if state != GameState::Setup {
            return Vec::new();
        }
        let next = match turns.get_turn_mode() {
            TurnMode::SequentialTurns => TurnMode::SimultaneousTurns,
            TurnMode::SimultaneousTurns => TurnMode::SequentialTurns,
        };
        // 原版由 set_turn_mode 发出 tag 47。我方 setter 写入 TurnManager 发件箱，
        // 返回值供调用者查看本次产生的事件。
        turns.set_turn_mode(next);
        vec![Event::TurnModeInfo]
    }

    /// 原版 `GraphwarGameStateManager::request_function_mode_change`（**`0x477410`**，`0x130` 字节）。
    ///
    /// ```text
    /// 0x477417  cmpb $0x1, [rdi+0x120]        ; ① 只在 Setup 里做
    /// 0x47742b  call 0x46e140                 ; ② get_module_wk::<GraphwarModeManager>()
    /// 0x477461  movzx ecx,byte [rbx+0x32]     ; ③ 函数档 = 数据 +0x1a
    /// 0x477465  xor cl, 1                     ;   ★ **异或 1**（2 态互翻，不是查表）
    /// 0x477470  mov [rbx+0x32], cl
    /// 0x47748e  add rax, 0x2f (rax=0x7fff…)   ; ④ 0x800000000000002e ⇒ 46 FunctionModeInfo
    /// 0x47749c  call [slot 0x9bac80]          ;    add_event（载荷 1 字节）
    /// ```
    ///
    /// ⇒ `NormalFunction ⇄ DiffEqFunction`。注意它比另两条多一道
    /// `0x477458 test rcx,rcx / jne panic`：先把借用标记当"必须空闲"检查（`try_borrow`）。
    pub fn request_function_mode_change(
        &mut self,
        state: GameState,
        modes: &mut GraphwarModeManager,
    ) -> Vec<Event> {
        if state != GameState::Setup {
            return Vec::new();
        }
        modes.function_mode = match modes.function_mode {
            FunctionMode::NormalFunction => FunctionMode::DiffEqFunction,
            FunctionMode::DiffEqFunction => FunctionMode::NormalFunction,
        };
        self.events.publish(Event::FunctionModeInfo);
        vec![Event::FunctionModeInfo]
    }

    /// 原版 `GraphwarGameStateManager::handle_chat_message`（**`0x473d00`**，`0x150` 字节）——
    /// **聊天框里的 `-skip` 是一条"全员同意就开局"的指令**（本轮新解出来的行为）。
    ///
    /// 逐条指令（`0x473d00`–`0x473e22`）：
    ///
    /// ```text
    /// 0x473d12  cmp qword [rsi], 0x8000000000000047   ; ① 判别值 0x47 = 71 ChatMessage
    /// 0x473d1b  cmp qword [rsi+0x18], 5 / jne ret     ; ② 文本长度必须 = 5
    /// 0x473d2f  xor ecx,[rax] vs 0x696b732d           ; ③ 前 4 字节 = "-ski"
    /// 0x473d35  movzx eax,[rax+4] xor 0x70            ;    第 5 字节 = 'p'  ⇒ 文本 == "-skip"
    /// 0x473d40  cmpb $0x0, [rdi+0x11c] / je ret       ; ④ 本局"已武装"位（语义未定，见下）
    /// 0x473d4d  … 线性找 [rdi+0x80][0..0x88] 里有没有 this_id（步长 4）
    /// 0x473da9  mov [rax+rbx*4], ebp / mov [rdi+0x88],rbx+1  ; ⑤ 没有就投票（push 自己的 id）
    /// 0x473dbf  … 遍历 [rdi+0x20][0..0x28]（玩家表），每个都必须已在上面那张表里
    /// 0x473df8  cmpb $0x2, [rdi+0x120] / jne ret      ; ⑥ 状态必须 = 2（GameState::WaitingForFunctions）
    /// 0x473e01  cmp qword [rdi+0x10], 5 / jb 0x473e1e  ; ⑦ 本局名字长度 < 5 ⇒ 直接开局
    /// 0x473e0c  xor ecx,[rax] vs 0x6576654c           ;    否则比前 5 字节 "Level"
    /// 0x473e17  xor eax,0x6c  (= 'l') / je ret        ;    以 "Level" 开头 ⇒ 不在这里开局
    /// 0x473e1e  … 0x473e22 jmp <setup_and_start_game> ; ⑧ 尾调用（0x473e22 是那条 jmp 自己）
    /// ```
    ///
    /// 语义复述（**观测**）：**只有不在战役关卡里（局名不以 `Level` 开头）且所有玩家都发过
    /// `-skip` 时才开局**；战役关卡靠 `setup_and_start_game` 走自己那条路。
    ///
    /// ⚠️ **两处未定，写在这里不许当结论**：
    /// ① 数据 `+0x11c` 那一位的语义 —— **T114 已结案：= `is_server`（权威侧）**，证据三条：
    ///    唯一写点 = 构造器（`0x522d3e mov byte ptr [rbx+0x134], al`，对象口径；
    ///    数据口径 `+0x11c`），实参由两个 `new` 调用点给出（`GraphwarGameClient::new`
    ///    传 **0**、`game_server_thread` 传 **1**）；6 个读点全是只有服务端才做的事
    ///    （自动开火 / `-skip` 计票 / 移除级联）。逐条见 `docs/06-verification.md` (6-161.3)；
    /// ② `setup_and_start_game` 本体尚未落码（见 §140.5 遗留 2）⇒ 本函数只返回判决，
    ///    不真的开局（§140.5 遗留 2）。
    pub fn handle_chat_message(
        &mut self,
        bits: &mut ManagerBytes,
        state: GameState,
        is_server: bool,
        entity_id: u32,
        message: &str,
    ) -> SkipVote {
        self.events.deliver(Event::ChatMessage);
        // ②③ 只有 5 个字节且正好是 "-skip" 才算指令（0x473d1b / 0x473d2f / 0x473d35）。
        if message.len() != 5 || message != "-skip" {
            return SkipVote::Ignored;
        }
        // ④ `is_server` 位（0x473d40 `cmpb $0x0,[rdi+0x11c]`）：**只有服务端**处理 -skip 计票。
        if !is_server {
            return SkipVote::Ignored;
        }
        // ⑤ 投票（幂等：同一个 id 只记一次，0x473d70 的线性查表）。
        if !bits.skip_votes.contains(&entity_id) {
            bits.skip_votes.push(entity_id);
        }
        // ⑥ 玩家表里每一个都投过才继续（0x473dbf–0x473df6；空表 ⇒ 这个循环不执行）。
        if !bits.players.is_empty() && !bits.players.iter().all(|p| bits.skip_votes.contains(p)) {
            return SkipVote::Recorded;
        }
        // ⑦ 状态必须是 WaitingForFunctions（0x473df8）。
        if state != GameState::WaitingForFunctions {
            return SkipVote::Recorded;
        }
        // ⑧ 局名以 "Level" 开头 ⇒ 战役关卡，不从这里开局（0x473e0c–0x473e17）。
        if self.room.room_name.len() >= 5 && self.room.room_name.starts_with("Level") {
            return SkipVote::Recorded;
        }
        SkipVote::AllVoted
    }
}

// ---------------------------------------------------------------------------
// 8. **本轮（T111）落码的 4 条 F3「确证缺函数边界」**
//
// 判据 = [`fixtures/f3_boundary_plan.txt`](../../fixtures/f3_boundary_plan.txt)（**先提交，后落码**）
// + 清单 [`fixtures/f3_boundary_list.tsv`](../../fixtures/f3_boundary_list.tsv)。
// 每条都写 **vaddr**（ELF vaddr 口径）+ 真名（`fixtures/boundary_audit.tsv` 的 `name_src=v2唯一锚`）
// + 关键指令地址注释；单测期望值**全部来自反汇编**（tag word / 字段偏移 / 分支形状），
// 没有一条来自我方输出。
//
// 这 4 条的**共同形状**（与第 7 节那 6 条同源、`观测`+`逐位`）：
// **闸门（`[self+0x120]` 状态字节）→ `get_module_wk::<某 manager>(self+0xe0)` 取弱句柄并 upgrade →
// 在 manager 的表上做一次收集（hashbrown 的单态化，`0x3bea40` 全收 / `0x3bf230` 按 value 过滤）
// → 把 id 推进 `self+0x90` 那个 `Vec<u32>`（[`ManagerBytes::removed_entities`]）→ 经 `[self+0xd8]`
// 的队列 `add_event`**。
//
// ⚠️ **本文件/本仓库没有的东西（照实记，不拿代码掩盖）**：
// * 原版的 `self+0xe0` 是 `GraphwarModuleContainer` 的弱句柄表，**我方没有这个容器**；
//   所以三条 `get_module_wk` 在下面显式变成**入参**（`&mut SoldierTable` / `&GraphwarPlayerManager`），
//   由接线层持有 —— 这与第 7 节 `request_*_mode_change` 拿 `&mut GraphwarModeManager` 同一手法。
// * 原版 `0x3bea40` / `0x3bf230` 是 **hashbrown 的 `drain`-形状单态化**（`pmovmskb`/`tzcnt` 扫控制字节），
//   它们**不写回**调用者的表（写回的是栈上的临时 view，见 `0x47380b`–`0x47381e` 的
//   `[rsp+0x38..0x58]` 组装）⇒ 这两个函数**只收集、不删表**。我方用
//   [`SoldierTable::get_soldiers_from_owner`] / [`GraphwarPlayerManager::players`] 的只读收集表达。
// ---------------------------------------------------------------------------

impl GraphwarGameStateManager {
    /// 原版 `GraphwarGameStateManager::remove_all_players`（**`0x4737a0`**，532 B）。
    ///
    /// ```text
    /// 0x4737b4  add rdi, 0xe0                 ; ① self+0xe0 = 模块容器
    /// 0x4737bb  call 0x46d8c0                 ;    get_module_wk::<GraphwarPlayerManager>（docs/02 §22.3 的 x86 `wk` 列）
    /// 0x4737c0  test rax,rax / je panic       ;    None ⇒ `Option::unwrap` panic（loc 554:26）
    /// 0x4737db..0x4737eb 是否超 i64::MAX 再加引用计数（loc 486:56 的 overflow panic）
    /// 0x4737ef  rax = [rbx+0x30]              ; ② PlayerManager 的 hashbrown：ctrl 指针
    /// 0x4737f3  rcx = [rbx+0x38]              ;    bucket_mask
    /// 0x4737fd  pmovmskb / not               ;    从第 0 个 bucket 开始的控制字节掩码
    /// 0x473807  rsi = [rbx+0x48]              ;    items 计数
    /// 0x473832  call 0x3bea40                 ; ③ 收集**全部**条目（不带 key ⇒ 全收）→ Vec<u32>
    /// 0x473864  add rbp, 0xf                  ;    rbp = 0x7fff…ff + 0xf ⇒ tag word = 0x800000000000000e = **14 EntityRemoved**
    /// 0x473870  r13d = [rax + r12]            ; ④ 逐个 player id
    /// 0x473879..0x4738a4  push 到 [self+0x90] 那个 Vec<u32>（cap/ptr/len = +0x90/+0x98/+0xa0）
    /// 0x4738c5  [rsp+0x68] = r13d             ;    载荷 = player id（u32）
    /// 0x4738ca  [rsp+0x60] = rbp (tag word)
    /// 0x4738d4  call [slot 0x9bac80] → 0x3d3530  ; add_event，**每个玩家一条**
    /// ```
    ///
    /// ⇒ **把玩家表里每一个人都当成"实体被移除"播一遍**（同时静默推进 `self+0x90` 那张表）。
    /// 返回 `Vec<Event>` = 发出去报文的判别值列表（本层口径同 [`Match::set_lock`]）。
    ///
    /// 证据档：**逐位**（tag word `0x800000000000000e`、四个字段偏移 `+0xe0/+0x30/+0x38/+0x48`、
    /// 三个 push 偏移 `+0x90/+0x98/+0xa0` 都是立即数）+ **观测**（"全部播出"是循环形状读出来的）。
    pub fn remove_all_players(
        &mut self,
        bits: &mut ManagerBytes,
        players: &GraphwarPlayerManager,
    ) -> Vec<Event> {
        // ③ 收集全部键（原版 `0x3bea40` 不带 key ⇒ 一个不滤）。用 BTreeMap 的迭代序，
        //    原版是 hashbrown 的 `RandomState` 序 ⇒ **顺序不可复现**（与 PlayerManager 同款登记）。
        let ids: Vec<u32> = players.players.keys().copied().collect();
        let mut out = Vec::with_capacity(ids.len());
        for id in ids {
            bits.removed_entities.push(id);
            self.events.publish(Event::EntityRemoved);
            out.push(Event::EntityRemoved);
        }
        out
    }

    /// 原版 `GraphwarGameStateManager::remove_soldier_from_player`（**`0x476830`**，487 B）。
    ///
    /// ```text
    /// 0x476841  add rdi, 0xe0 / 0x476848 call 0x46e580   ; ① get_module_wk::<GraphwarSoldierManager>()
    /// 0x476867  rax = [r14+0x10] / cmp i64::MAX / jae    ;    引用计数 +1（loc 559:26 的 overflow panic）
    /// 0x47687f  rax = [r14+0x30] / rcx = [r14+0x38]      ; ② SoldierManager 的 hashbrown 视图
    /// 0x4768ae  rax = [r14+0x48]                         ;    items 计数
    /// 0x4768b7  rax = &[rsp+0xc] = &player_id            ;    ★ key 指针 = 入参 esi（**按 value 过滤**）
    /// 0x4768cb  call 0x3bf230                            ; ③ 收集 **owner == player_id** 的士兵 id → Vec<u32>
    /// 0x4768d4  rax = [rsp+0x20] = 收集到的条数
    /// 0x4768e3  ebp = [r14 + rax*4 - 4]                  ; ④ 取**最后一个**
    /// 0x4768e8..0x476913  push 到 [self+0x90] 那个 Vec<u32>
    /// 0x476936  [rsp+0x30] = ebp；rbp = 0x7fff…ff + 0xf ;    tag word = 0x800000000000000e = **14 EntityRemoved**
    /// 0x47694d  call [slot 0x9bac80] → 0x3d3530          ; add_event **只一条**
    /// ```
    ///
    /// ⚠️ **只播最后一条**（不是每条）—— 这是**逐指令读出来的形状**，不是笔误：
    /// `0x4768e3` 一步就把 `ebp` 定成末元素，`0x47694d` 只有**一处** `add_event`，
    /// 中间没有循环（`0x4768d0`–`0x476953` 是直线代码）。
    /// **未证**：`0x3bf230` 的返回是否真能 >1 元素（我只读了它自己的 FDE
    /// `0x3bf230..0x3bf42a`，它在 `0x3bf2de` 之后确实会继续扫，但实际样本没跑过）
    /// ⇒ "只播最后一条"在 `len > 1` 时的**游戏内后果**是**未知**，这里按指令照写。
    ///
    /// 哪个士兵算"最后"：原版是 hashbrown 迭代序 ⇒ **不可复现**；
    /// 我方 [`SoldierTable::get_soldiers_from_owner`] 返回**升序**，所以"最后"= 最大 id
    /// （**这是顺序上的我方差异，登记在此，不是结论**）。
    ///
    /// 证据档：**逐位**（`+0xe0`/`+0x30`/`+0x38`/`+0x48` 四个偏移、tag word、
    /// `[rsp+0x20]` 的 len 偏移、`-4` 的末元素偏移）+ **观测**（"按 value 过滤"由 key 指针来源钉住）。
    pub fn remove_soldier_from_player(
        &mut self,
        bits: &mut ManagerBytes,
        soldiers: &SoldierTable,
        player_id: u32,
    ) -> Vec<Event> {
        let owned = soldiers.get_soldiers_from_owner(player_id);
        let Some(&last) = owned.last() else {
            // 收集为空 ⇒ 原版 `0x4768d9 je 0x476958` 直接跳过整段（**不发事件、不推表**）。
            return Vec::new();
        };
        bits.removed_entities.push(last);
        self.events.publish(Event::EntityRemoved);
        vec![Event::EntityRemoved]
    }

    /// 原版 `GraphwarGameStateManager::set_player_num_soldiers`（**`0x476320`**，398 B）。
    ///
    /// ```text
    /// 0x47632e  cmpb $0x1, [rdi+0x120]        ; ① 只在状态 1 = GameState::Setup 里做
    /// 0x47633b  ebp = edx                     ;    入参 3 = 想要的士兵数（u32）
    /// 0x47633d  ebx = esi                     ;    入参 2 = player id
    /// 0x476349  call 0x46e580                 ; ② get_module_wk::<GraphwarSoldierManager>()
    /// 0x476380  rax = [r15+0x30] / rcx = [r15+0x38] / 0x4763af rsi = [r15+0x48]
    /// 0x4763c2  call 0x3bf230                 ; ③ 收集 owner == player_id 的士兵 → Vec<u32>
    /// 0x4763d6  r12 = [rsp+0x20] = **现有士兵数**
    /// 0x4763f8  r15d = ebp (want)
    /// 0x4763fb  cmp r12, r15 / jae 0x476421   ; ④ 现有 < 想要 ⇒ 进"加"循环
    /// 0x476403  r13 = want - have; inc r13    ;    循环计数 = want - have
    /// 0x476410  dec r13 / je；0x47641a call 0x474a10   ;    **add_soldier_to_player**（我方 `Match::register_player` 的接线形态）
    /// 0x476421  sub r12, r15 / jbe 0x476441   ; ⑤ 现有 > 想要 ⇒ 进"删"循环
    /// 0x476426  inc r12；0x476430 dec r12 / je；0x47643a call 0x476830  ; **remove_soldier_from_player**（上面那一条）
    /// ```
    ///
    /// ⇒ 语义 = **把该玩家的士兵数调到 `want`：少了逐个加、多了逐个删、相等什么也不做**。
    /// 两条循环的**次数都逐位来自反汇编**（`0x476403`/`0x476421` 的 `sub` + `inc/dec` 配对）。
    ///
    /// ⚠️ **"加"的一半不在本函数里**：原版加兵是调 [`Self::add_soldier_to_player`]（`0x474a10`，
    /// 已 F1，我方落在 [`crate::game::Match::register_player`] 那条接线里，**发号在调用方**）。
    /// 所以我方本函数**只执行"删"，把"加"的次数返回给接线层**（[`SoldierCountPlan::add`]）。
    /// 这是**架构差异不是证据缺口**：原版 `0x474a10` 自己发号，我方发号在 `_scaffold` 的接线层。
    ///
    /// 证据档：**逐位**（闸门立即数 `1`、两个 `sub` 的循环计数、`call 0x474a10`/`0x476830`
    /// 两个被调者地址）+ **观测**（"调到 want"的语义由两条循环的方向钉住）。
    pub fn set_player_num_soldiers(
        &mut self,
        bits: &mut ManagerBytes,
        state: GameState,
        soldiers: &SoldierTable,
        player_id: u32,
        want: u32,
    ) -> SoldierCountPlan {
        // ① 闸门：不在 Setup 就什么也不做（原版 `jne 0x476453` = 直接 ret）。
        if state != GameState::Setup {
            return SoldierCountPlan { have: 0, add: 0, remove: 0, events: Vec::new() };
        }
        // ③ 现有士兵数（原版 `[rsp+0x20]` = `0x3bf230` 收集结果的 len）。
        let have = soldiers.get_soldiers_from_owner(player_id).len() as u32;
        // ④ 加：`0x4763fb` `jae` ⇒ have >= want 时跳过；否则执行 (want - have) 次。
        let add = want.saturating_sub(have);
        // ⑤ 删：`0x476421` `jbe` ⇒ have <= want 时跳过；否则执行 (have - want) 次。
        let remove = have.saturating_sub(want);
        let mut events = Vec::new();
        for _ in 0..remove {
            events.extend(self.remove_soldier_from_player(bits, soldiers, player_id));
        }
        SoldierCountPlan { have, add, remove, events }
    }

    /// 原版 `GraphwarGameStateManager::request_remove_player`（**`0x475590`**，790 B）。
    ///
    /// ```text
    /// 0x47559e  cmpb $0x1, [rdi+0x120]        ; ① 只在状态 1 = Setup 里做
    /// 0x4755b7  call 0x46d8c0                 ; ② get_module_wk::<GraphwarPlayerManager>()
    /// 0x4755f0  rbp = [r15+0x48]              ;    items 计数；**为 0 ⇒ 跳到 ⑦**（`0x4755f7 je 0x47569e`）
    /// 0x475609  call 0x47dec0                 ; ③ 算 hash(player_id)
    /// 0x475666  cmp ebx, [r10-8]              ;    SwissTable 查 key = player_id；命中 ⇒ `0x475692`
    /// 0x475695  eax = [rcx + r8*8 - 4]        ;    eax = 该玩家的**连接 id**（表的 value）
    /// 0x47569a  mov dl, 1                     ;    "找到了"标志
    /// 0x47575e  cmp eax, r8d / setne cl       ; ④ r8d = 全表 value 的**最小值**（`0x47572c cmovb`）
    /// 0x475764  test dl, cl / je 0x4757a8     ;    只在 **找到 且 value ≠ 最小值** 时发下面那条
    /// 0x47578f  lea rax, [r12+0x49]           ;    tag word = 0x8000000000000048 = **72 BanConnectionRequest**
    /// 0x475786  [rsp+0x18] = eax (连接 id)    ; 载荷 +8 = 自己的连接 id
    /// 0x47578a  [rsp+0x1c] = r8d (最小 id)    ; 载荷 +12 = leader 的连接 id
    /// 0x47579e  call [slot 0x9bac80]          ;    add_event（**条件**一条）
    /// 0x4757a8..0x4757d3 push ebx 到 [self+0x90]  ; ⑤ **无条件**推进那张 Vec<u32>
    /// 0x4757f8  r12 += 0xf ⇒ tag 0x800000000000000e = **14 EntityRemoved**
    /// 0x475806  call [slot 0x9bac80]          ; ⑥ **无条件**再发一条 EntityRemoved{player_id}
    /// ```
    ///
    /// ⇒ **"移除这个玩家" = 先判定要不要请服务器踢掉它，再无条件宣布这个实体消失**。
    /// 判定里的"最小值"就是 **leader = 连接 id 最小的那个玩家**（这与
    /// [`crate::graphwar_remote_event_handler`] 里那个**尚未落码**的 `is_leader` 同源，
    /// 见 `docs/06-verification.md` (6-157) —— 那条本轮只登记、不落码，所以这里**故意不写它的地址**：
    /// `function_coverage.py` 的 P2 规则会把我方注释里出现的地址当成"地址指认"，
    /// 写上去就会给它造一个假命中（T111 已踩过一次并改正）。
    ///
    /// 证据档：**逐位**（闸门 `1`、tag word `…0048`/`…000e`、两个载荷偏移 `+0x18`/`+0x1c`、
    /// `+0x49`/`+0xf` 两个加数、`+0x90` 三格）+ **观测**（"最小值 = leader"由
    /// `0x47572c cmovb` 的 min 扫描 + `BanConnectionRequest` 的线上字段名 `leader_connection_id` 两条独立对上）。
    pub fn request_remove_player(
        &mut self,
        bits: &mut ManagerBytes,
        state: GameState,
        players: &GraphwarPlayerManager,
        player_id: u32,
    ) -> RemovePlayerRequest {
        let mut events = Vec::new();
        let mut ban = None;
        // ① 闸门
        if state != GameState::Setup {
            return RemovePlayerRequest { ban, events };
        }
        // ② 表为空 ⇒ 跳过 ③④（原版 `0x4755f7 je 0x47569e`），但仍会做 ⑤⑥。
        if !players.players.is_empty() {
            // ③ 命中标志 + 该玩家的连接 id
            let found = players.connection_of(player_id);
            // ④ 全表 value 的最小值（`0x47572c cmovb` 的 min 扫描）
            let min_conn = players.players.values().copied().min();
            if let (Some(conn), Some(min)) = (found, min_conn) {
                // `test dl, cl` ⇒ "找到" ∧ "conn != min" 才发
                if conn != min {
                    self.events.publish(Event::BanConnectionRequest);
                    ban = Some((conn, min));
                    events.push(Event::BanConnectionRequest);
                }
            }
        }
        // ⑤ 无条件推进 `self+0x90`；⑥ 无条件发 14。
        bits.removed_entities.push(player_id);
        self.events.publish(Event::EntityRemoved);
        events.push(Event::EntityRemoved);
        RemovePlayerRequest { ban, events }
    }

    /// 原版 `GraphwarGameStateManager::request_fire_function`（**`0x4754c0`**，`0xc5` = 197 B）。
    ///
    /// T111 §159 留下"只差两格语义"（`data+0x48` 的 Vec 与 `data+0x11c` 的字节）。
    /// 本轮把两格都钉死（`docs/06-verification.md` (6-161.1–6-161.2)），函数体逐指令如下：
    ///
    /// ```text
    /// 0x4754c9  cmp byte [rdi+0x120], 2        ; ① 闸门：状态必须是 2 = WaitingForFunctions
    /// 0x4754d0  jne 0x47553b                   ;    否则直接 ret（一个字节都不改）
    /// 0x4754d5  add rdi, 0xe0 / 0x4754dc call 0x46e580
    ///                                          ; ② get_module_wk::<GraphwarSoldierManager>
    ///                                          ;    （单态的型由 docs/02 §22.3 的 wk 列钉死）
    /// 0x4754e1  test rax,rax / je panic        ;    None ⇒ Option::unwrap panic（loc 655:111）
    /// 0x4754eb  lea rdi, [rbx+0x48]            ; ③ ③-a 被 retain 的 Vec = data+0x48
    /// 0x4754f6..0x47550a  闭包环境 = { &Gd<士兵管理器>, &player_id, &self+0xd8 }
    /// 0x475514  call <Vec::retain 的单态化>     ;    谓词 = 士兵表[元素] == player_id
    /// 0x475519  cmp qword [rbx+0x58], 0        ; ④ 表空了吗（len = +0x58）
    /// 0x47551e  jne 0x475531                   ;    不空 ⇒ 后面都不做
    /// 0x475520  cmp byte [rbx+0x11c], 0        ; ④-b 而且我是服务端（is_server，见 ManagerBytes）
    /// 0x475527  je 0x475531                    ;    不是服务端 ⇒ 不在这里开火（客户端等报文）
    /// 0x475529  mov rdi, rbx / 0x47552c call 0x470eb0
    ///                                          ; ⑤ fire_functions（F1，我方 = Match::fire_functions）
    /// ```
    ///
    /// **③ 的谓词逐条**（`Vec::retain` 的闭包被整个内联进单态化体，两个架构同形）：
    ///
    /// ```text
    /// 元素 = 表[i]（4 字节步长 ⇒ Vec<u32>，元素是**士兵 id**）
    /// 查士兵管理器的 hashbrown：先比桶的控制字节，再比桶的 key = 士兵 id
    /// 命中之后再比桶的**第 2 个 u32**（= owner_id）与 player_id：
    ///   相等 ⇒ 发一条事件、并且 **丢弃这个元素**（命中路径不写回）
    ///   不相等 / 没命中 ⇒ 保留（写回：`str w8,[x24,x22,lsl#2]`）
    /// 事件 = tag word 0x8000_0000_0000_0021 ⇒ 判别值 **33 = FunctionFire**，
    ///        载荷 = 被摘掉的**士兵 id**（`docs/07` §3.3：`FunctionFire{ soldier_id: i64 }`）
    /// ```
    ///
    /// ⇒ 语义 = **"这个玩家开火了：把他名下每个士兵从待开火表里摘掉，各播一条 `FunctionFire`；
    /// 摘完表空了、而且我是服务端 ⇒ 立刻 `fire_functions()` 算这一批"**。
    ///
    /// 证据档：**逐位**（闸门立即数 `2`、len 偏移 `+0x58`、字节偏移 `+0x11c`、tag word
    /// `…0021`、`lea rdi,[rbx+0x48]` 与闭包环境三元组的形状、`0x470eb0` 的被调者地址）
    /// + **观测**（"命中即丢弃"由保留/丢弃两条路径的写回指令方向钉住；
    /// `is_server` 的 0/1 由两个 `new` 调用点立即数钉住）。
    ///
    /// ⚠️ 两处**架构差异**（不是证据缺口，登记在此）：
    /// * 原版 ② 的 `get_module_wk` 在这里变成入参 `soldiers: &SoldierTable`；
    /// * 原版 ⑤ 的 `fire_functions()` **无入参**（它自己从函数表现取），我方
    ///   [`Match::fire_functions`] 要 `shots`（收集阶段的产物，`src/game.rs` 的切法）
    ///   ⇒ 本函数**不自己调**，只把 [`FireFunctionPlan::auto_fire`] 交回接线层
    ///   （与 [`Match::set_player_num_soldiers`] 把"加兵"交回接线层同一手法）。
    ///
    /// ⚠️ 顺序差异：原版遍历的是 hashbrown（`RandomState`）序 ⇒ **不可复现**；
    /// 我方按 `pending_fire` 的**现有顺序**（接线层填进来的顺序）走，事件顺序因此可能不同。
    pub fn request_fire_function(
        &mut self,
        bits: &mut ManagerBytes,
        state: GameState,
        soldiers: &SoldierTable,
        player_id: u32,
    ) -> FireFunctionPlan {
        // ① 闸门：`0x4754c9 cmpb $0x2`（`[+0x120]` 的判别值 = `turnstate::GameState::index()`）
        if state != GameState::WaitingForFunctions {
            return FireFunctionPlan::default();
        }
        // ③ retain：命中（= 这个士兵属于 player_id）⇒ 发 33 并**丢弃**；否则保留。
        let mut fired = Vec::new();
        let mut kept = Vec::with_capacity(bits.pending_fire.len());
        for &soldier_id in &bits.pending_fire {
            if soldiers.owner_of(soldier_id) == Some(player_id) {
                fired.push(soldier_id);
            } else {
                kept.push(soldier_id);
            }
        }
        bits.pending_fire = kept;
        // ③ 的**每一条**命中都发一条 33（tag word 0x8000…0021，载荷 = 士兵 id）。
        let events: Vec<Event> = fired.iter().map(|_| Event::FunctionFire).collect();
        for e in &events {
            self.events.publish(*e);
        }
        // ④ 表空 ∧ 服务端 ⇒ 原版在这里尾调 fire_functions
        let auto_fire = bits.pending_fire.is_empty() && bits.is_server;
        FireFunctionPlan { fired, auto_fire, events }
    }

    /// 原版 `GraphwarGameStateManager::set_state`（**`0x4780c0`**，`0x22d` = 557 B）里
    /// **与待开火表（数据 `+0x48`）有关的那一段** —— 这就是 T114（`docs/06-verification.md` (6-163.9) 遗留 3）
    /// 留下的"登记半边"：**进 `WaitingForFunctions` / `SynchronizingResults` 时，整表 ← 本回合的士兵表**。
    ///
    /// 逐条指令（x86 `0x4780c0`；arm64 `0x4ae398` / `0x28c` = 652 B 逐段同形，符号名由未 strip
    /// 的 arm64 `.symtab` 钉死为 `GraphwarGameStateManager::set_state`）：
    ///
    /// ```text
    /// 0x4780cc  mov byte [rdi+0x120], bpl      ; ① 先落状态字节（`GameState::index()`）
    /// 0x4780fa  lea rdi,[r14+0x18] / 0x478111 call *[0x9bac80]=0x3d3530
    ///                                          ; ② add_event(tag `0x8000_0000_0000_001E` = 30 GameStateInfo{state})
    /// 0x47811b  cmp bpl, 2   ; je 0x4781a0     ; ③-a 状态 2 = WaitingForFunctions ⇒ 走刷新
    /// 0x478125  cmp eax, 4   ; je 0x47815c     ; ③-b 状态 4 = SynchronizingResults ⇒ 走刷新
    /// 0x47812a  cmp eax, 6   ; jne 0x47823c    ; ③-c 状态 6 = EndingGame 是另一段（胜负字节 `+0x11f`，
    ///                                          ;      我方在 §7 的 `LevelRules` 一族里，不在本函数）
    /// 0x4781a0  lea rdi,[rbx+0xe0] / 0x4781a7 call 0x46ce20
    ///                                          ; ④ get_module_wk::<GraphwarTurnManager>（wk 单态）
    /// 0x4781dd  call 0x463460                  ; ⑤ TurnManager::get_current_turn_soldiers() -> Vec<u32>
    ///                                          ;    （x86 真名已由 `docs/02` §22.3 系列定过）
    /// 0x4781e2  lea r15,[rbx+0x48]             ; ⑥ 表的三字结构体起点 = data+0x48
    /// 0x4781e6  mov rsi,[rbx+0x48]             ;    旧 **cap**（三字第 1 个）
    /// 0x4781ea  test rsi,rsi / je 0x478202     ;    cap == 0 ⇒ 没有缓冲区，不用释放
    /// 0x4781ef  mov rdi,[rbx+0x50]             ;    旧 **ptr**（第 2 个）
    /// 0x4781f3  shl rsi,2 / 0x4781f7 mov edx,4 ;    size = cap·4 / align = 4 ⇒ **元素是 u32**
    /// 0x4781fc  call *[0x9ba5a0]=0x528070      ;    __rust_dealloc(旧 ptr, cap·4, 4)
    /// 0x478202  mov rax,[rsp+0x20]             ; ⑦ 新 **len**
    /// 0x478207  mov [r15+0x10], rax            ;    data+0x58 = len
    /// 0x47820b  movups xmm0,[rsp+0x10]
    /// 0x478210  movups [r15],xmm0              ;    data+0x48/+0x50 ← {cap,ptr}（16 字节整块搬）
    /// ```
    ///
    /// ⇒ 语义 = **"换到这两个状态时，待开火表 := `get_current_turn_soldiers()`"**；是**替换**
    /// （旧缓冲区先 free），**不是** push/append，**不查重、不排序**（顺序 = 被调者返回的顺序）。
    ///
    /// 表的三字偏移（`+0x48` cap / `+0x50` ptr / `+0x58` len）由 **≥4 个独立读写点互证**：
    /// 本函数 ⑥⑦；`request_fire_function` 的 `lea rdi,[rbx+0x48]` + `cmp qword [rbx+0x58],0`；
    /// `fire_functions`（arm64 `0x4a71c8` 读 `+0x58` / `0x4a71d0` 读 `+0x50` / `0x4a7218` 清 `+0x58`）；
    /// `report_fired_function`（arm64 `0x4ab5ec` / `0x4ab5f4` / `0x4ab67c`）。
    /// 同一形状在数据 `+0x78/+0x80/+0x88`（`skip_votes`，见 [`ManagerBytes::skip_votes`]）上重复出现
    /// ⇒ 本构建的 `Vec` 三字次序是 **(cap, ptr, len)**（`retain` 的入口实参 `&data+0x48` 与它按 `+8` 取
    /// ptr、按 `+0x10` 取 len 完全自洽）。
    ///
    /// 证据档：**逐位**（两架构指令序列 + 五个立即数 `2 / 4 / 6 / 30 / (size=cap·4, align=4)`
    /// + 三个被调者 `0x46ce20`(wk 单态) / `0x463460`(真名) / `0x528070`(`__rust_dealloc`) 全部定名）。
    ///
    /// ⚠️ **架构差异**（不是证据缺口）：
    /// * 原版自己 `get_module_wk::<TurnManager>()` 再调 `get_current_turn_soldiers()`；我方把
    ///   **本回合士兵表**当入参（与 [`Self::request_fire_function`] 把 `&SoldierTable` 当入参同一手法）；
    /// * 原版 ② 那条 `GameStateInfo`(30) 由**调用方**发（本函数只做表这一半，避免重复发 30）。
    ///
    /// ⚠️ **T114 的前提在这里被证伪**：往这张表"登记"的代码**不在** `request_update_function`
    /// （`0x475f50`）一族里 —— 那个函数整条（x86 `0x3c8` B / arm64 `0x394` B）**一处都没有**写
    /// `data+0x48/+0x50/+0x58`（见 `docs/06-verification.md` (6-165.3) 的负对照 N1）。所以我方**不需要**动 `src/game.rs`。
    ///
    /// 返回值 = 是否命中闸门（= 表是否被替换）。
    pub fn refresh_pending_fire(
        &mut self,
        bits: &mut ManagerBytes,
        state: GameState,
        turn_soldiers: &[u32],
    ) -> bool {
        // ③ 只在这两个状态里刷新（`0x47811b cmp bpl,2` / `0x478125 cmp eax,4`，其余整条跳过）
        if state != GameState::WaitingForFunctions && state != GameState::SynchronizingResults {
            return false;
        }
        // ⑥⑦ 整表替换（真值先 `__rust_dealloc` 旧缓冲区再整块写入；语义等价于直接覆盖）
        bits.pending_fire = turn_soldiers.to_vec();
        true
    }

    /// 原版 `GraphwarGameStateManager::handle_function_points`（**`0x4758b0`**，arm64 `0x4abad4` /
    /// `0x12c` = 300 B）—— **"某士兵的 `FunctionPoints`（tag 37）到了 ⇒ 把它从待开火表里摘掉；
    /// 摘空就发 38 `FunctionsCalculated`"**。它是待开火表的**第 2 个摘除点**。
    ///
    /// ⚠️ 这更正了 `src/game.rs:1135` 那条横幅里"`handle_function_points` 只做转发（无调用，锚 1129/1135）"
    /// 的说法：它**不转发**，而是**读/写待开火表**。横幅那句是 T94 时期的推断，本轮逐指令否定
    /// （`docs/06-verification.md` (6-165.4)）。
    ///
    /// 逐条指令（arm64 `0x4abad4`；x86 `0x4758b0` 同段）：
    ///
    /// ```text
    /// 0x4abae4  ldr x9,[x1] / 0x4abae8 mov x8,#0x25 + movk 0x8000,lsl#48 / cmp / b.ne panic
    ///                                           ; ① 闸门：事件判别值必须 = 37 FunctionPoints
    /// 0x4abaf8  ldrb w9,[x0,#0x120] / sub w9,w9,#3 / cmp w9,#2 / b.hs ret
    ///                                           ; ② 闸门：状态 ∈ {3,4}（否则整条 ret，表一格不动）
    /// 0x4abb08  ldr x14,[x0,#0x58]  ; len       ; ③ 表长度
    /// 0x4abb0c  cbz x14, 0x4abb68               ;    表本来空 ⇒ 直接去 ⑥ 发 38
    /// 0x4abb10  ldr x10,[x0,#0x50]  ; ptr
    /// 0x4abb14  ldr w11,[x1,#0x20]  ; event.owner_id（载荷里的 owner 字段，u32）
    /// 0x4abb24..0x4abb40  线性扫：找**第一个** == owner_id 的元素
    /// 0x4abbb4..0x4abbc8  命中后压实：`str w14,[x10,x9,lsl#2]`（把后面的往前搬，跳过命中那个）
    /// 0x4abb60  str x9,[x0,#0x58]               ; ④ 写回新 len
    /// 0x4abb64  cbnz x9, ret                    ;    新 len ≠ 0 ⇒ 什么都不发
    /// 0x4abb68  ldr x19,[x0,#0xd8]              ; ⑤ 事件队列（`+0xd8`，与本模块其它函数一致）
    /// 0x4abb78  add x8,x8,#0x1                  ;    tag 37 + 1 = `0x8000_0000_0000_0026` = 38
    /// 0x4abb8c  bl GraphwarEventQueue::add_event ; ⑥ 发一条 38 `FunctionsCalculated`
    /// ```
    ///
    /// ⇒ 语义 = **"这批发完了：把它的 owner 从待开火表摘掉；摘空 ⇒ 宣布『函数都算完了』(38)"**。
    ///
    /// 证据档：**逐位**（判别值 `37`/`38`、闸门 `3`/`2`、偏移 `+0x58`/`+0x50`、载荷字段 `+0x20`
    /// 六个立即数全部读到；被调者 `0x3d7a40` = `GraphwarEventQueue::add_event` 由 arm64 符号名钉死）。
    ///
    /// ⚠️ 两处口径（不是证据缺口）：
    /// * 原版是 `add_event` 直接进队列；我方走 [`GsmEvents::publish`]（同一语义的本地模型）；
    /// * ① 的"判别值 = 37"是**订阅闭包**那边做的事（不匹配就 panic），所以本函数的签名只收
    ///   **已解出的 `owner_id`**，不重复判 tag。
    ///
    /// 返回 `Some(Event::FunctionsCalculated)` = 原版 ⑥ 真发了那条 38；`None` = 什么都没发。
    pub fn handle_function_points(
        &mut self,
        bits: &mut ManagerBytes,
        state: GameState,
        owner_id: u32,
    ) -> Option<Event> {
        self.events.deliver(Event::FunctionPoints);
        // ② 闸门：`sub w9,w9,#3 / cmp w9,#2 / b.hs ret` ⇒ 只有 3=CalculatingResults
        //            与 4=SynchronizingResults 两个状态做（其余一个字都不改）
        if state != GameState::CalculatingResults && state != GameState::SynchronizingResults {
            return None;
        }
        // ③④ 摘掉**第一个** == owner_id 的元素（真值是线性扫 + 压实；`Vec::retain` 只留一个也会
        //      摘掉全部重复项，所以这里用 `position` + `remove`，与"只摘第一个"对齐）
        if let Some(pos) = bits.pending_fire.iter().position(|&x| x == owner_id) {
            bits.pending_fire.remove(pos);
        }
        // ⑥ 表空（本来空 / 摘完空）⇒ 发 38 `FunctionsCalculated`
        if bits.pending_fire.is_empty() {
            self.events.publish(Event::FunctionsCalculated);
            Some(Event::FunctionsCalculated)
        } else {
            None
        }
    }

    /// 原版 `GraphwarGameStateManager::report_fired_function`（arm64 **`0x4ab5dc`** / `0xec` = 236 B；
    /// 符号名由未 strip 的 arm64 `.symtab` 钉死）—— **"这个士兵开火了：从待开火表里摘掉他，
    /// 并广播一条 33 `FunctionFire{soldier_id}`"**。它是待开火表的**第 3 个摘除点**。
    ///
    /// 逐条指令（arm64 `0x4ab5dc`）：
    ///
    /// ```text
    /// 0x4ab5ec  ldr x12,[x0,#0x58]   ; len      ; ① 表长度（**没有状态闸门** —— 函数开头就地扫）
    /// 0x4ab5f0  cbz x12, 0x4ab624               ;    空 ⇒ 直接去 ④ 发 33
    /// 0x4ab5f4  ldr x9,[x0,#0x50]    ; ptr
    /// 0x4ab604  ldur w13,[x11,#-0x4] / cmp w13,w1 / b.eq 命中
    /// 0x4ab6a0..0x4ab6b4  命中后压实：`str w12,[x9,x8,lsl#2]`
    /// 0x4ab67c  str x8,[x0,#0x58]               ; ② 写回新 len
    /// 0x4ab624  ldr x19,[x0,#0xd8]              ; ③ 事件队列
    /// 0x4ab630  mov x9,#0x21 + movk 0x8000,lsl#48  ; ④ tag `0x8000_0000_0000_0021` = 33 FunctionFire
    /// 0x4ab638  str w1,[sp,#0x10]               ;    载荷 = **士兵 id**（入参 w1）
    /// 0x4ab650  bl GraphwarEventQueue::add_event ;    发一条 33
    /// ```
    ///
    /// ⇒ 语义 = **"`soldier_id` 开火了：摘掉他（若还在表里），并且无论摘没摘到都广播一条 33"**。
    /// 注意 ④ 是**无条件**的（表空那条分支 `0x4ab5f0` 直接跳到 0x4ab624），所以本函数**不是**幂等的：
    /// 同一个 id 报两次就发两条 33（第二次表里已经没有他）。
    ///
    /// 证据档：**逐位**（tag `0x21`/`movk 0x8000`、偏移 `+0x58`/`+0x50`、载荷寄存器 `w1`、
    /// 被调者 `GraphwarEventQueue::add_event` 的符号名）。
    pub fn report_fired_function(&mut self, bits: &mut ManagerBytes, soldier_id: u32) -> Vec<Event> {
        // ①② 三向二进制（Linux / arm64 / Windows）均执行 `Vec::retain(|&x| x != soldier_id)`，
        //      压实移除全部等于 `soldier_id` 的元素。
        bits.pending_fire.retain(|&x| x != soldier_id);
        // ④ 无条件发一条 33（载荷 = 士兵 id）
        self.events.publish(Event::FunctionFire);
        vec![Event::FunctionFire]
    }

    /// 原版 `GraphwarGameStateManager::request_change_team`（**`0x473e50`**，`0x343` = 835 B）
    /// —— **"换边"= 玩家自己 + 名下每个士兵一起翻面，并给玩家换一套队色**。
    ///
    /// 逐条指令（x86；arm64 `0x4a9f5c` / 936 B 逐段同形，被调者名由未 strip 的 `.symtab` 钉死）：
    ///
    /// ```text
    /// 0x473e5e  cmp byte [rdi+0x120], 1        ; ① 闸门：只在状态 1 = Setup 里换边
    /// 0x473e65  jne 0x474073                   ;    否则直接 ret
    /// 0x473e7b  call 0x46e7a0                  ; ② get_module_wk::<GraphwarTeamManager>()（F1 单态）
    /// 0x473eae  call 0x3c2120                  ; ③ TeamManager::get_team(player_id) → 队字节
    /// 0x473eb7  cmp al, 2 / 0x473eb9 je 0x47405e
    ///                                          ; ④ ★ 队字节 == 2（= 2 就是"没分队"，
    ///                                          ;    与 crate::graphwar_team_manager::MISSING_TEAM_BYTE
    ///                                          ;    同一条）⇒ **整条函数什么都不做**
    /// 0x473ecf  xor al, 1                      ; ⑤ ★ 翻面：0 ↔ 1（`and ebp,1` 再截 1 位）
    /// 0x473ee8  call 0x3c17d0                  ; ⑥ TeamManager::add_to_team(player_id, 新队)
    ///                                          ;    → 一条 24 TeamInfo
    /// 0x473ef4  call 0x46dd00                  ; ⑦ get_module_wk::<GraphwarColorManager>()
    /// 0x473f29  call 0x464d10                  ; ⑧ ColorManager::add_team_color(player_id, 新队)
    ///                                          ;    → 一条 61 ColorInfo
    /// 0x473f35  call 0x46e580                  ; ⑨ get_module_wk::<GraphwarSoldierManager>()
    /// 0x473fba  call 0x3bf230                  ; ⑩ 收集 owner == player_id 的士兵 → Vec<u32>
    /// 0x474000  edx = ebp（新队）/ 0x474002 call 0x3c17d0
    ///                                          ; ⑪ **逐个士兵** TeamManager::add_to_team(士兵, 新队)
    ///                                          ;    → 每人一条 24 TeamInfo
    /// ```
    ///
    /// ⇒ 语义 = **玩家翻面 + 换队色 + 名下所有士兵跟着翻面**（三条都要，缺一条就不是原版）。
    /// 事件顺序也钉死了：`24(玩家) → 61(玩家) → 24(士兵) × N`。
    ///
    /// 证据档：**逐位**（闸门立即数 `1`、`cmp al,2` 的缺失队字节、`xor al,1` 的翻面、
    /// 四个被调者地址 0x46e7a0/0x46dd00/0x46e580 与 0x3c2120/0x3c17d0/0x464d10/0x3bf230、
    /// 事件 tag 24/61 各自的发出点）+ **观测**（"2 ⇒ 什么都不做"由 `je 0x47405e` 直接跳到
    /// 收尾那一段钉住；"士兵跟着换"由 ⑪ 的循环形状钉住）。
    ///
    /// ⚠️ 三处**架构差异**（不是证据缺口，登记在此）：
    /// * ②⑦⑨ 的三个 `get_module_wk` 在这里变成三个入参（`&mut TeamTable` /
    ///   `&mut GraphwarColorManager` / `&SoldierTable`），与 T94/T111/T114 同手法；
    /// * ⑧ 的配色需要随机源 ⇒ 以 `rng: &mut R` 传入（原版从全局 `rand` 取，
    ///   `graphwar_color_manager::ColorRng` 就是为这件事建的抽象）；
    /// * ⑩ 的收集顺序 = hashbrown（`RandomState`）序 ⇒ **不可复现**；我方
    ///   [`SoldierTable::get_soldiers_from_owner`] 返回**升序** ⇒ 士兵那 N 条 `TeamInfo`
    ///   的**顺序**与原版不同（内容相同），这是已登记的我方差异。
    pub fn request_change_team<R: ColorRng>(
        &mut self,
        state: GameState,
        teams: &mut TeamTable,
        colors: &mut GraphwarColorManager,
        soldiers: &SoldierTable,
        player_id: u32,
        rng: &mut R,
    ) -> ChangeTeamPlan {
        // ① 闸门
        if state != GameState::Setup {
            return ChangeTeamPlan::default();
        }
        // ③④ 取不到队 / 队字节是 2（没分队）⇒ 原版 `cmp al,2 / je` 直接收尾。
        let Some(from) = teams.get_team(player_id) else {
            return ChangeTeamPlan::default();
        };
        // ⑤ 翻面（`xor al,1` + `and ebp,1`）
        let to = from.other();
        // ⑥ 玩家本人进新队 → 24 TeamInfo
        let mut events = Vec::new();
        let mut team_events = teams.add_to_team(player_id, to);
        events.extend(team_events.iter().map(|_| Event::TeamInfo));
        // ⑧ 换队色 → 61 ColorInfo
        let color = colors.add_team_color(player_id, to.as_byte(), rng);
        events.push(Event::ColorInfo);
        // ⑩⑪ 名下士兵逐个跟到新队 → 每人一条 24 TeamInfo
        let owned = soldiers.get_soldiers_from_owner(player_id);
        let mut soldier_events = Vec::new();
        for &soldier_id in &owned {
            let mut ev = teams.add_to_team(soldier_id, to);
            events.extend(ev.iter().map(|_| Event::TeamInfo));
            soldier_events.append(&mut ev);
        }
        for e in &events {
            self.events.publish(*e);
        }
        team_events.shrink_to_fit();
        ChangeTeamPlan {
            from: Some(from),
            to: Some(to),
            team_events,
            color: Some(color),
            soldier_events,
            events,
            soldiers: owned,
        }
    }

    /// 原版 `GraphwarGameStateManager::request_new_player`（Linux / Android arm64 / Windows 2.0.60
    /// 三平台逐指令核验，证据档：**逐位**）。
    ///
    /// 逐条规则：
    /// 1. 仅在 `state == GameState::Setup` 时执行，否则返回 `None`（不检查 `bits.lock`，房间锁只在
    ///    `handle_new_connection_event` 中生效）；
    /// 2. 仅当当前玩家总数 `players.len() < MAX_PLAYERS`（10）时执行，否则不分配 id、不发事件并返回 `None`；
    /// 3. 从全局实体计数器分配新 `player_id`（初值 1，递增 1）；
    /// 4. 依次写入 `GraphwarPlayerManager::add_player`（发 tag 13 `PlayerInfo`）、
    ///    `TeamTable::get_most_empty_team` + `add_to_team`（发 tag 24 `TeamInfo`）、
    ///    `GraphwarColorManager::add_team_color`（发 tag 61 `ColorInfo`）；
    /// 5. 返回包含分配结果与事件序列的 [`NewPlayerPlan`]。
    #[allow(clippy::too_many_arguments)]
    pub fn request_new_player<R: ColorRng>(
        &mut self,
        bits: &mut ManagerBytes,
        state: GameState,
        players: &mut GraphwarPlayerManager,
        teams: &mut TeamTable,
        colors: &mut GraphwarColorManager,
        connection_id: u32,
        rng: &mut R,
    ) -> Option<NewPlayerPlan> {
        self.request_new_player_with_id(bits, state, players, teams, colors, connection_id, None, rng)
    }

    /// 带可选外部指定 `forced_player_id` 的 [`Self::request_new_player`] 变体（供测试预设 id 或
    /// 外部同步分配器复用同一份真实创建流程；传 `None` 时走全局递增分配器）。
    #[allow(clippy::too_many_arguments)]
    pub fn request_new_player_with_id<R: ColorRng>(
        &mut self,
        bits: &mut ManagerBytes,
        state: GameState,
        players: &mut GraphwarPlayerManager,
        teams: &mut TeamTable,
        colors: &mut GraphwarColorManager,
        connection_id: u32,
        forced_player_id: Option<u32>,
        rng: &mut R,
    ) -> Option<NewPlayerPlan> {
        if state != GameState::Setup {
            return None;
        }
        if players.len() >= MAX_PLAYERS {
            return None;
        }
        let player_id = forced_player_id.unwrap_or_else(|| bits.allocate_entity_id());
        let _ = players.add_player(player_id, connection_id);
        let team = teams.get_most_empty_team();
        let _ = teams.add_to_team(player_id, team);
        let color = colors.add_team_color(player_id, team.as_byte(), rng);
        let events = vec![Event::PlayerInfo, Event::TeamInfo, Event::ColorInfo];
        for &ev in &events {
            self.events.publish(ev);
        }
        Some(NewPlayerPlan {
            player_id,
            connection_id,
            team,
            color,
            events,
        })
    }

    /// 原版 `GraphwarGameStateManager::add_soldier_to_player`（Linux / Android arm64 / Windows 2.0.60
    /// 三平台逐指令核验，证据档：**逐位**）。
    ///
    /// 逐条规则：
    /// 1. 方法自身**不**检查 `GameState`（状态门控由上层调用方负责），也**不**写入 `LifeState`
    ///    （存活统一在开局 `set_all_alive` 置位）；
    /// 2. 枚举该玩家名下已有士兵，若人数已达 `MAX_SOLDIERS_PER_PLAYER`（5），立即返回 `None`；
    /// 3. 分配新 `soldier_id` 并写入 `SoldierTable::add_soldier`（发 tag 15 `SoldierInfo`）；
    /// 4. 若 `teams.get_team(player_id)` 存在，为新士兵加入同队（发 tag 24 `TeamInfo`）；
    /// 5. 从 `GraphwarGraphicsManager` 依次继承玩家的皮肤、脸部、帽子外观到新士兵（存在才写并发
    ///    tag 51 / 53 / 55）；
    /// 6. 若继承到的皮肤满足长度不少于 4 且以 `bot_` 开头，则死亡特效设为 `EffectType::Ash`（3），
    ///    否则设为 `EffectType::Death`（1），写入 `GraphwarEntityEffectManager` 并发 tag 56 `EntityEffectInfo`。
    #[allow(clippy::too_many_arguments)]
    pub fn add_soldier_to_player(
        &mut self,
        bits: &mut ManagerBytes,
        soldiers: &mut SoldierTable,
        teams: &mut TeamTable,
        graphics: &mut GraphwarGraphicsManager,
        entity_effects: &mut GraphwarEntityEffectManager,
        player_id: u32,
    ) -> Option<AddSoldierPlan> {
        if soldiers.get_soldiers_from_owner(player_id).len() >= MAX_SOLDIERS_PER_PLAYER {
            return None;
        }
        let soldier_id = bits.allocate_entity_id();
        let mut events = Vec::with_capacity(6);

        let _ = soldiers.add_soldier(soldier_id, player_id);
        events.push(Event::SoldierInfo);

        let team = teams.get_team(player_id);
        if let Some(t) = team {
            let _ = teams.add_to_team(soldier_id, t);
            events.push(Event::TeamInfo);
        }

        let skin = graphics.skins.get(&player_id).cloned();
        if let Some(ref s) = skin {
            let _ = graphics.set_skin_graphics(soldier_id, s);
            events.push(Event::SkinGraphicsInfo);
        }
        let face = graphics.faces.get(&player_id).cloned();
        if let Some(ref f) = face {
            let _ = graphics.set_face_graphics(soldier_id, f);
            events.push(Event::FaceGraphicsInfo);
        }
        let hat = graphics.hats.get(&player_id).cloned();
        if let Some(ref h) = hat {
            let _ = graphics.set_hat_graphics(soldier_id, h);
            events.push(Event::HatGraphicsInfo);
        }

        let entity_effect = if skin
            .as_deref()
            .is_some_and(|s| s.len() >= BOT_SKIN_PREFIX.len() && s.starts_with(BOT_SKIN_PREFIX))
        {
            EffectType::Ash
        } else {
            EffectType::Death
        };
        entity_effects.set_entity_effect(soldier_id, entity_effect);
        self.entity_effects.set_entity_effect(soldier_id, entity_effect);
        events.push(Event::EntityEffectInfo);

        for &ev in &events {
            self.events.publish(ev);
        }

        Some(AddSoldierPlan {
            soldier_id,
            player_id,
            team,
            skin,
            face,
            hat,
            entity_effect,
            events,
        })
    }

    /// 原版 `GraphwarGameStateManager::request_update_function`（Linux / Android arm64 / Windows 2.0.60
    /// 三平台逐指令核验，证据档：**逐位**）。
    ///
    /// 逐条规则：
    /// 1. 仅在 `state == GameState::WaitingForFunctions` 时执行，否则直接返回空；
    /// 2. 读取 `turns.get_current_turn_soldiers()`；
    /// 3. 对每个归属 `player_id`（`soldiers.owner_of(sid) == Some(player_id)`）的当前回合士兵，
    ///    调用 `functions.set_function(sid, function, None)`（不做额外语法预检，也不修改 `pending_fire`）；
    ///    `GraphwarFunctionManager::set_function` 会直接向共享 `GraphwarEventQueue` 广播 tag 35 `FunctionInfo`。
    pub fn request_update_function(
        &mut self,
        state: GameState,
        turns: &TurnManager,
        soldiers: &SoldierTable,
        functions: &mut GraphwarFunctionManager,
        player_id: u32,
        function: &str,
    ) -> Vec<u32> {
        if state != GameState::WaitingForFunctions {
            return Vec::new();
        }
        let mut updated = Vec::new();
        for sid_i64 in turns.get_current_turn_soldiers() {
            let Ok(sid) = u32::try_from(sid_i64) else {
                continue;
            };
            if soldiers.owner_of(sid) == Some(player_id) {
                functions.set_function(sid, function, None);
                self.events.publish(Event::FunctionInfo);
                updated.push(sid);
            }
        }
        updated
    }

    /// 容器装配版 `set_all_alive`（三平台逐指令核验，证据档：**逐位**）：
    /// 将所有已登记士兵与靶子在 `LifeState` 中置为存活（`true`），并返回被置位的实体 id 列表。
    pub fn set_all_alive_on_container(
        &mut self,
        soldiers: &SoldierTable,
        targets: &GraphwarTargetManager,
        life: &mut LifeState,
    ) -> Vec<u32> {
        use crate::graphwar_soldier_manager::SoldierEvent;

        let mut ids: Vec<u32> = soldiers
            .send_all_info_events()
            .into_iter()
            .filter_map(|ev| match ev {
                SoldierEvent::SoldierInfo { first, .. } => Some(first),
                SoldierEvent::EntityRemoved { .. } => None,
            })
            .collect();
        ids.sort_unstable();
        let mut target_ids: Vec<u32> = targets.targets().collect();
        target_ids.sort_unstable();
        ids.extend(target_ids);

        for &id in &ids {
            life.set_alive(id, true);
            let _ = life.take_outbox();
            self.events.publish(Event::LifeInfo);
        }
        ids
    }

    /// 原版 `GraphwarGameStateManager::start_game` 容器驱动复原（Linux / Android arm64 / Windows 2.0.60
    /// 三平台逐指令核验，证据档：**逐位**/**观测**）。
    ///
    /// 逐条步骤：
    /// 1. 分配一次性同步连接 id，广播 `NewConnection`(5) + `ConnectionRemoved{reason: None}`(6)；
    /// 2. 清空 `bits.skip_votes`，将 `bits.winner` 置为未定值 3；
    /// 3. 调用 `set_all_alive_on_container` 置活全部士兵与靶子（tag 27 `LifeInfo`）；
    /// 4. 对全部士兵调用 `functions.set_function(sid, "", None)` 清空函数槽（tag 35 `FunctionInfo`）；
    /// 5. 将 `turn_count` 重置为 0（tag 58 `TurnCountInfo`）并重播 `GameNameInfo`(29)；
    /// 6. 按 Team1 / Team2 交替序装配 `TurnManager` 并推进首回合（发出 `TurnInfo`(43) 与按 `TimeMode`
    ///    计算的 `EndOfTurnInfo`(49)）；
    /// 7. 调用 `set_state(GameState::WaitingForFunctions)` 写入 `bits.pending_fire` 并广播 `GameStateInfo`(30)。
    #[allow(clippy::too_many_arguments)]
    pub fn start_game(
        &mut self,
        bits: &mut ManagerBytes,
        players: &GraphwarPlayerManager,
        soldiers: &SoldierTable,
        targets: &GraphwarTargetManager,
        teams: &TeamTable,
        life: &mut LifeState,
        functions: &mut GraphwarFunctionManager,
        modes: &GraphwarModeManager,
        turns: &mut TurnManager,
        current_tick: u32,
    ) -> StartGamePlan {
        use crate::graphwar_soldier_manager::SoldierEvent;

        let sync_connection_id = bits.allocate_entity_id();
        self.events.publish(Event::NewConnection);
        self.events.publish(Event::ConnectionRemoved);

        bits.skip_votes.clear();
        bits.winner = 3;

        let alive_entities = self.set_all_alive_on_container(soldiers, targets, life);

        let mut soldier_ids: Vec<u32> = soldiers
            .send_all_info_events()
            .into_iter()
            .filter_map(|ev| match ev {
                SoldierEvent::SoldierInfo { first, .. } => Some(first),
                SoldierEvent::EntityRemoved { .. } => None,
            })
            .collect();
        soldier_ids.sort_unstable();
        for &sid in &soldier_ids {
            functions.set_function(sid, "", None);
            self.events.publish(Event::FunctionInfo);
        }

        let _ = self.set_turn_count_u32(0);
        let game_name = self.room.room_name.clone();
        self.events.publish(Event::GameNameInfo);

        // 重建回合表：保留当前 TurnMode，按 Team1 / Team2 交替编排玩家出场序。
        let saved_mode = turns.get_turn_mode();
        let saved_fallback = turns.sequential_fallback();
        *turns = TurnManager::new().with_sequential_fallback(saved_fallback);
        turns.set_turn_mode(saved_mode);
        let _ = turns.take_outbox();

        let mut team1_players = Vec::new();
        let mut team2_players = Vec::new();
        let mut other_players = Vec::new();
        for &pid in players.players.keys() {
            match teams.get_team(pid) {
                Some(GraphwarTeam::Team1) => team1_players.push(pid),
                Some(GraphwarTeam::Team2) => team2_players.push(pid),
                None => other_players.push(pid),
            }
        }
        let mut interleaved_players = Vec::with_capacity(players.len());
        let max_len = team1_players.len().max(team2_players.len());
        for i in 0..max_len {
            if let Some(&pid) = team1_players.get(i) {
                interleaved_players.push(pid);
            }
            if let Some(&pid) = team2_players.get(i) {
                interleaved_players.push(pid);
            }
        }
        interleaved_players.extend(other_players);

        for &pid in &interleaved_players {
            let owned_i64: Vec<i64> = soldiers
                .get_soldiers_from_owner(pid)
                .into_iter()
                .map(i64::from)
                .collect();
            let turn_team = match teams.get_team(pid) {
                Some(GraphwarTeam::Team2) => TurnTeam::Two,
                _ => TurnTeam::One,
            };
            turns.add_player(i64::from(pid), turn_team, owned_i64);
        }

        // 推进首回合（顺序回合选首位有存活士兵的玩家；同时回合为全部玩家选首个存活士兵）。
        let mut announced_turns = Vec::new();
        match saved_mode {
            TurnMode::SequentialTurns => {
                for &pid in &interleaved_players {
                    let first_alive = soldiers
                        .get_soldiers_from_owner(pid)
                        .into_iter()
                        .find(|&sid| is_alive_byte(life.get_alive(sid)));
                    if let Some(sid) = first_alive {
                        turns.set_turn(i64::from(pid), i64::from(sid));
                        let _ = turns.take_outbox();
                        announced_turns.push((pid, sid));
                        self.events.publish(Event::TurnInfo);
                        break;
                    }
                }
            }
            TurnMode::SimultaneousTurns => {
                for &pid in &interleaved_players {
                    let sid = soldiers
                        .get_soldiers_from_owner(pid)
                        .into_iter()
                        .find(|&s| is_alive_byte(life.get_alive(s)))
                        .unwrap_or(0);
                    turns.set_turn(i64::from(pid), i64::from(sid));
                    let _ = turns.take_outbox();
                    announced_turns.push((pid, sid));
                    self.events.publish(Event::TurnInfo);
                }
            }
        }

        let end_of_turn_tick = time_mode_turn_ticks(modes.time_mode)
            .map(|delta| current_tick.wrapping_add(delta));
        match end_of_turn_tick {
            Some(deadline) => turns.set_end_of_turn_tick(1, deadline),
            None => turns.set_end_of_turn_tick(0, 0),
        }
        let _ = turns.take_outbox();
        self.events.publish(Event::EndOfTurnInfo);

        let turn_soldiers: Vec<u32> = turns
            .get_current_turn_soldiers()
            .into_iter()
            .filter_map(|id| u32::try_from(id).ok())
            .collect();
        let _ = self.set_state_with_alive_teams(
            bits,
            GameState::WaitingForFunctions,
            &turn_soldiers,
            (true, true),
        );

        StartGamePlan {
            sync_connection_id,
            alive_entities,
            cleared_soldier_functions: soldier_ids,
            game_name,
            announced_turns,
            end_of_turn_tick,
            time_mode: modes.time_mode,
            pending_fire: turn_soldiers,
        }
    }

    /// 原版 `GraphwarGameStateManager::execute_results` 容器驱动复原（Linux / Android arm64 /
    /// Windows 2.0.60 三平台逐指令核验，证据档：**逐位**）。
    ///
    /// 逐条步骤：
    /// 1. 清空 `bits.pending_tick_triggers`；
    /// 2. 计算 `end_turn_tick = max(current_tick + 1, max_i(current_tick + 120 + points_i.len() / 30))`
    ///    并排入 `TickTrigger::EndTurn`；
    /// 3. 按原序取出并消费 `bits.shot_results`：
    ///    - `FunctionResult`：写入 `active_tick = current_tick + 60`（发 tag 36 `FunctionActive`）；
    ///      点列非空时取末点并在 `active_tick + points.len() / 30` 分配新 `effect_id` 写入
    ///      `EffectType::Explosion`（发 tag 44 `EffectInfo`）；
    ///    - `ObstacleDestroyed`：在 `current_tick + step_index / 30 + 60` 排入半径 `0.5` 的障碍销毁
    ///      （发 tag 42 `QueueDestroyObstacle`）；
    ///    - `EntityHit`：在 `current_tick + step_index / 30 + 60` 写入 `LifeState::set_queued_death`
    ///      （发 tag 28 `LifeQueuedDeath`）；仅当位置表与实体特效表均有登记时分配 `effect_id` 并写入
    ///      对应死亡特效（无回退默认值，发 tag 44 `EffectInfo`）；
    /// 4. 切换状态至 `GameState::ExecutingResults` 并广播 `GameStateInfo`(30)。
    #[allow(clippy::too_many_arguments)]
    pub fn execute_results_on_container(
        &mut self,
        bits: &mut ManagerBytes,
        current_tick: u32,
        functions: &mut GraphwarFunctionManager,
        obstacles: &mut ObstacleTable,
        life: &mut LifeState,
        positions: &GraphwarPlanePosManager,
        entity_effects: &GraphwarEntityEffectManager,
        effects: &mut GraphwarEffectManager,
    ) -> ExecuteResultsPlan {
        bits.pending_tick_triggers.clear();

        let mut end_turn_tick = current_tick.wrapping_add(1);
        for res in &bits.shot_results {
            if let ShotResult::FunctionResult { points, .. } = res {
                let candidate = current_tick
                    .wrapping_add(EXECUTION_END_TURN_OFFSET_TICKS)
                    .wrapping_add((points.len() as u32) / EXECUTION_POINTS_PER_TICK);
                if candidate > end_turn_tick {
                    end_turn_tick = candidate;
                }
            }
        }
        self.queue_end_turn_trigger(bits, end_turn_tick);

        let drained = std::mem::take(&mut bits.shot_results);
        let mut active_functions = Vec::new();
        let mut emitted_effects = Vec::new();
        let mut destroyed_obstacles = Vec::new();
        let mut queued_deaths = Vec::new();
        let mut events = Vec::new();

        for item in drained {
            match item {
                ShotResult::FunctionResult { owner_id, points } => {
                    let active_tick = current_tick.wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    functions.set_function_active_tick(owner_id, Some(active_tick));
                    active_functions.push((owner_id, active_tick));
                    self.events.publish(Event::FunctionActive);
                    events.push(Event::FunctionActive);

                    if let Some(&(end_x, end_y)) = points.last() {
                        let explosion_tick = active_tick
                            .wrapping_add((points.len() as u32) / EXECUTION_POINTS_PER_TICK);
                        let effect_id = bits.allocate_entity_id();
                        effects.add_effect(
                            effect_id,
                            (end_x, end_y),
                            EffectType::Explosion,
                            explosion_tick,
                        );
                        let _ = effects.take_outbox();
                        emitted_effects.push(EffectInfo {
                            pos_x: end_x,
                            pos_y: end_y,
                            effect_id,
                            start_tick: explosion_tick,
                            effect_type: EffectType::Explosion,
                        });
                        self.events.publish(Event::EffectInfo);
                        events.push(Event::EffectInfo);
                    }
                }
                ShotResult::ObstacleDestroyed {
                    pos_x,
                    pos_y,
                    step_index,
                } => {
                    let destroy_tick = current_tick
                        .wrapping_add(step_index / EXECUTION_POINTS_PER_TICK)
                        .wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    obstacles.queue_destroy_obstacle(
                        destroy_tick,
                        pos_x,
                        pos_y,
                        OBSTACLE_HOLE_RADIUS,
                    );
                    let _ = obstacles.take_outbox();
                    destroyed_obstacles.push(QueuedObstacleDestruction {
                        pos_x,
                        pos_y,
                        radius: OBSTACLE_HOLE_RADIUS,
                        tick: destroy_tick,
                    });
                    self.events.publish(Event::QueueDestroyObstacle);
                    events.push(Event::QueueDestroyObstacle);
                }
                ShotResult::EntityHit {
                    entity_id,
                    step_index,
                } => {
                    let death_tick = current_tick
                        .wrapping_add(step_index / EXECUTION_POINTS_PER_TICK)
                        .wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    life.set_queued_death(entity_id, death_tick);
                    let _ = life.take_outbox();
                    queued_deaths.push(QueuedLifeDeath {
                        entity_id,
                        tick: death_tick,
                    });
                    self.events.publish(Event::LifeQueuedDeath);
                    events.push(Event::LifeQueuedDeath);

                    if let Some(pos) = positions.get_position(entity_id) {
                        if let Some(effect_type) = entity_effects.get_entity_effect(entity_id) {
                            let effect_id = bits.allocate_entity_id();
                            effects.add_effect(
                                effect_id,
                                (pos[0], pos[1]),
                                effect_type,
                                death_tick,
                            );
                            let _ = effects.take_outbox();
                            emitted_effects.push(EffectInfo {
                                pos_x: pos[0],
                                pos_y: pos[1],
                                effect_id,
                                start_tick: death_tick,
                                effect_type,
                            });
                            self.events.publish(Event::EffectInfo);
                            events.push(Event::EffectInfo);
                        }
                    }
                }
            }
        }

        let _ = self.set_game_state_only(GameState::ExecutingResults);
        events.push(Event::GameStateInfo);

        ExecuteResultsPlan {
            current_tick,
            end_turn_tick,
            active_functions,
            effects: emitted_effects,
            destroyed_obstacles,
            queued_deaths,
            events,
        }
    }

    /// 原版 `GraphwarGameStateManager::fire_functions` 容器驱动复原（Linux / Android arm64 /
    /// Windows 2.0.60 三平台逐指令核验，证据档：**逐位**）。
    ///
    /// 逐条步骤：
    /// 1. 切入 `GameState::CalculatingResults` 并广播 `GameStateInfo`(30)；
    /// 2. 将 `bits.pending_fire` 中剩余士兵逐个广播 `FunctionFire`(33) 后清空；
    /// 3. 对 `turns.get_current_turn_soldiers()` 中的每名士兵生成修正函数并写回
    ///    `GraphwarFunctionManager::set_function`（`DiffEqFunction` 直接复写原文，
    ///    `NormalFunction` 调用 `GraphwarShotCalculator::calculate_corrected_function`）；
    /// 4. 以步长 `0.01`、`dig_holes = true` 计算交错弹道截断、炸坑与致死命中，写入 `bits.shot_results`；
    /// 5. 若 `bits.shot_results` 为空则直接调用 [`Self::execute_results_on_container`]；
    ///    否则对每条 `FunctionResult` 调用 `functions.set_function_points`（广播 tag 37 `FunctionPoints`），
    ///    将当前连接列表 `bits.players` 克隆到 `bits.sync_waiting`，最后调用
    ///    `set_state(GameState::SynchronizingResults)`（刷新 `bits.pending_fire` 并广播 tag 30）。
    #[allow(clippy::too_many_arguments)]
    pub fn fire_functions_on_container(
        &mut self,
        bits: &mut ManagerBytes,
        current_tick: u32,
        turns: &TurnManager,
        teams: &TeamTable,
        positions: &GraphwarPlanePosManager,
        obstacles: &mut ObstacleTable,
        life: &mut LifeState,
        functions: &mut GraphwarFunctionManager,
        modes: &GraphwarModeManager,
        entity_effects: &GraphwarEntityEffectManager,
        effects: &mut GraphwarEffectManager,
    ) -> FireFunctionsPlan {
        let _ = self.set_game_state_only(GameState::CalculatingResults);

        let flushed_fires = std::mem::take(&mut bits.pending_fire);
        for _ in &flushed_fires {
            self.events.publish(Event::FunctionFire);
        }

        let turn_soldiers: Vec<u32> = turns
            .get_current_turn_soldiers()
            .into_iter()
            .filter_map(|id| u32::try_from(id).ok())
            .collect();

        for &sid in &turn_soldiers {
            let pos = positions.get_position(sid);
            let team = teams.get_team(sid);
            let raw_text = functions.get_function_text(sid).unwrap_or_default();
            match modes.function_mode {
                FunctionMode::DiffEqFunction => {
                    functions.set_function(sid, &raw_text, Some(&raw_text));
                    self.events.publish(Event::FunctionInfo);
                }
                FunctionMode::NormalFunction => {
                    if let (Some(team), Some(pos)) = (team, pos) {
                        let corrected = GraphwarShotCalculator::calculate_corrected_function(
                            &raw_text,
                            pos[0],
                            pos[1],
                            team == GraphwarTeam::Team2,
                        );
                        functions.set_function(sid, &raw_text, Some(&corrected));
                        self.events.publish(Event::FunctionInfo);
                    }
                }
            }
        }

        let calc_mode = match modes.function_mode {
            FunctionMode::NormalFunction => CalcMode::Normal,
            FunctionMode::DiffEqFunction => CalcMode::Ode,
        };

        let alive_targets: Vec<settle::Target> = positions
            .positions_sorted()
            .into_iter()
            .filter(|&(id, _)| is_alive_byte(life.get_alive(id)))
            .map(|(id, pos)| settle::Target {
                id: i64::from(id),
                x: pos[0],
                y: pos[1],
                radius: pos[2],
            })
            .collect();

        let mut sampled_shots: Vec<(u32, Vec<(f64, f64)>)> = Vec::new();
        for &sid in &turn_soldiers {
            let (Some(team), Some(pos)) = (teams.get_team(sid), positions.get_position(sid)) else {
                continue;
            };
            let Some(tokens) = functions.get_function(sid) else {
                continue;
            };
            let pts = GraphwarShotCalculator::calculate_function(
                &tokens,
                team == GraphwarTeam::Team2,
                calc_mode,
                pos[0],
                pos[1],
                SHOT_STEP,
            );
            sampled_shots.push((sid, pts));
        }

        let path_refs: Vec<(&[(f64, f64)], Option<i64>)> = sampled_shots
            .iter()
            .map(|(sid, pts)| (pts.as_slice(), Some(i64::from(*sid))))
            .collect();
        let outcomes =
            settle::resolve_points_interleaved(obstacles.mask(), &alive_targets, &path_refs, true);

        // Align append order to original calculate_shot_results: Hole -> Death -> FunctionResult.
        // Holes follow SampleInterleaved hit order (outer sample index I, inner shot order);
        // Deaths are stably sorted by u32 sample index only and deduplicated per entity;
        // FunctionResults follow get_current_turn_soldiers order.
        let mut holes: Vec<ShotResult> = Vec::new();
        let mut all_hits: Vec<(u32, u32)> = Vec::new();
        let mut func_results: Vec<ShotResult> = Vec::new();
        for ((sid, _), outcome) in sampled_shots.into_iter().zip(outcomes.into_iter()) {
            let clipped = outcome.points[..outcome.retained_len].to_vec();
            func_results.push(ShotResult::FunctionResult {
                owner_id: sid,
                points: clipped,
            });
            if outcome.blocked {
                if let Some(stop_index) = outcome.stop_index {
                    holes.push(ShotResult::ObstacleDestroyed {
                        pos_x: outcome.stop.0,
                        pos_y: outcome.stop.1,
                        step_index: stop_index as u32,
                    });
                }
            }
            for hit in outcome.hits {
                if let Ok(eid) = u32::try_from(hit.id) {
                    all_hits.push((hit.index as u32, eid));
                }
            }
        }
        holes.sort_by_key(|res| match res {
            ShotResult::ObstacleDestroyed { step_index, .. } => *step_index,
            _ => u32::MAX,
        });
        all_hits.sort_by_key(|&(step_index, _)| step_index);
        let mut seen_hits = Vec::new();
        let mut deaths: Vec<ShotResult> = Vec::new();
        for (step_index, entity_id) in all_hits {
            if !seen_hits.contains(&entity_id) {
                seen_hits.push(entity_id);
                deaths.push(ShotResult::EntityHit {
                    entity_id,
                    step_index,
                });
            }
        }
        let mut shot_results = Vec::with_capacity(holes.len() + deaths.len() + func_results.len());
        shot_results.extend(holes);
        shot_results.extend(deaths);
        shot_results.extend(func_results);

        bits.shot_results = shot_results;

        if bits.shot_results.is_empty() {
            let exec = self.execute_results_on_container(
                bits,
                current_tick,
                functions,
                obstacles,
                life,
                positions,
                entity_effects,
                effects,
            );
            return FireFunctionsPlan {
                flushed_fires,
                shot_count: 0,
                sync_waiting: Vec::new(),
                next_state: GameState::ExecutingResults,
                executed_immediately: Some(exec),
            };
        }

        let mut shot_count = 0usize;
        for res in &bits.shot_results {
            if let ShotResult::FunctionResult { owner_id, points } = res {
                shot_count += 1;
                functions.set_function_points(*owner_id, Some(points.clone()));
                self.events.publish(Event::FunctionPoints);
            }
        }

        bits.sync_waiting = bits.players.clone();
        let sync_waiting = bits.sync_waiting.clone();
        let _ = self.set_state_with_alive_teams(
            bits,
            GameState::SynchronizingResults,
            &turn_soldiers,
            (true, true),
        );

        FireFunctionsPlan {
            flushed_fires,
            shot_count,
            sync_waiting,
            next_state: GameState::SynchronizingResults,
            executed_immediately: None,
        }
    }
}

/// [`GraphwarGameStateManager::request_new_player`] 的执行回执。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NewPlayerPlan {
    pub player_id: u32,
    pub connection_id: u32,
    pub team: GraphwarTeam,
    pub color: ColorInfo,
    pub events: Vec<Event>,
}

/// [`GraphwarGameStateManager::add_soldier_to_player`] 的执行回执。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AddSoldierPlan {
    pub soldier_id: u32,
    pub player_id: u32,
    pub team: Option<GraphwarTeam>,
    pub skin: Option<String>,
    pub face: Option<String>,
    pub hat: Option<String>,
    pub entity_effect: EffectType,
    pub events: Vec<Event>,
}

/// [`GraphwarGameStateManager::start_game`] 的执行回执。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StartGamePlan {
    pub sync_connection_id: u32,
    pub alive_entities: Vec<u32>,
    pub cleared_soldier_functions: Vec<u32>,
    pub game_name: String,
    pub announced_turns: Vec<(u32, u32)>,
    pub end_of_turn_tick: Option<u32>,
    pub time_mode: TimeMode,
    pub pending_fire: Vec<u32>,
}

/// `execute_results_on_container` 排入的障碍销毁记录。
#[derive(Debug, Clone, PartialEq)]
pub struct QueuedObstacleDestruction {
    pub pos_x: f64,
    pub pos_y: f64,
    pub radius: f64,
    pub tick: u32,
}

/// `execute_results_on_container` 排入的实体死亡记录。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct QueuedLifeDeath {
    pub entity_id: u32,
    pub tick: u32,
}

/// [`GraphwarGameStateManager::execute_results_on_container`] 的执行回执。
#[derive(Debug, Clone, PartialEq)]
pub struct ExecuteResultsPlan {
    pub current_tick: u32,
    pub end_turn_tick: u32,
    pub active_functions: Vec<(u32, u32)>,
    pub effects: Vec<EffectInfo>,
    pub destroyed_obstacles: Vec<QueuedObstacleDestruction>,
    pub queued_deaths: Vec<QueuedLifeDeath>,
    pub events: Vec<Event>,
}

/// [`GraphwarGameStateManager::fire_functions_on_container`] 的执行回执。
#[derive(Debug, Clone, PartialEq)]
pub struct FireFunctionsPlan {
    pub flushed_fires: Vec<u32>,
    pub shot_count: usize,
    pub sync_waiting: Vec<u32>,
    pub next_state: GameState,
    pub executed_immediately: Option<ExecuteResultsPlan>,
}

/// `request_change_team`（`0x473e50`）的判决 + 发出去的东西。
///
/// 字段全部来自反汇编：`from` = `0x473eae` 的返回值（`None` = 队字节 2，原版直接返回）；
/// `to` = `0x473ecf xor al,1`；`team_events` / `soldier_events` = ⑩⑪ 两次 `add_to_team`
/// 各自的载荷；`color` = ⑧ 的 `ColorInfo`；`events` = 进队列的判别值序列（24 → 61 → 24×N）。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct ChangeTeamPlan {
    /// 换边前所在的队（`0x473eae` 的返回值）。
    pub from: Option<GraphwarTeam>,
    /// 换边后所在的队（`0x473ecf xor al,1` 的翻面结果）。`from == None` 时本字段无意义（= `None`）。
    pub to: Option<GraphwarTeam>,
    /// 玩家本人那一发 `add_to_team` 的载荷（`24 TeamInfo`）。
    pub team_events: Vec<TeamEvent>,
    /// `add_team_color` 的产物（`61 ColorInfo`）。
    pub color: Option<ColorInfo>,
    /// 跟着换队的士兵 id（⑩ 收集到的那一列；我方升序）。
    pub soldiers: Vec<u32>,
    /// 每个士兵各一发 `add_to_team` 的载荷（`24 TeamInfo` × N）。
    pub soldier_events: Vec<TeamEvent>,
    /// 进事件队列的判别值序列：`24(玩家) → 61(玩家) → 24(士兵) × N`。
    pub events: Vec<Event>,
}

/// `request_fire_function`（`0x4754c0`）的判决 + 交回接线层的那一步。
///
/// 三个字段全部来自反汇编：`fired` = 被摘掉的士兵 id（顺序 = 我方表序，见函数文档的
/// 顺序差异登记）；`auto_fire` = `0x475519`/`0x475520` 两个闸门同时成立 ⇒ 原版尾调
/// `fire_functions`；`events` = 每条 ‖ 判别值 33（tag word `0x8000_0000_0000_0021`）。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct FireFunctionPlan {
    /// 从待开火表里摘掉的士兵 id（每条对应一条 `FunctionFire`）。
    pub fired: Vec<u32>,
    /// 原版在这次调用末尾要不要 `fire_functions()`（= 表空 ∧ 服务端）。
    /// 我方由接线层按这个布尔决定要不要调 [`Match::fire_functions`]（它要 `shots`）。
    pub auto_fire: bool,
    /// 发出去的报文判别值（**顺序 = `fired` 的顺序**，每条一个 33）。
    pub events: Vec<Event>,
}

/// `set_player_num_soldiers`（`0x476320`）的判决 + 执行结果。
///
/// 三个数都是**反汇编读出来的**：`have` = `0x4763d6 [rsp+0x20]`（收集结果 len），
/// `add` = `0x476403 r13 = want - have`，`remove` = `0x476421 r12 = have - want`。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct SoldierCountPlan {
    /// 现有士兵数（`0x4763d6`）。
    pub have: u32,
    /// 要**加**几个（`0x476403`–`0x47641f` 的循环次数）。执行由接线层做（发号在原版 `0x474a10` 里）。
    pub add: u32,
    /// 要**删**几个（`0x476421`–`0x47643f` 的循环次数）。本函数**已经执行**了。
    pub remove: u32,
    /// 删的过程中发出去的报文判别值（每条 [`Event::EntityRemoved`]）。
    pub events: Vec<Event>,
}

/// `handle_connection_removed_event`（`0x477540`）的判决 + 载荷。
///
/// 与原版一一对应：`events` = 体内那 ①⑦⑩ 三处 `add_event` 播出去的东西；
/// `settle` = ⑨ 的"`sync_waiting` 摘空 ⇒ `call 0x472470 execute_results`"那条触发
/// （我方不在这里直接调，理由见该方法的"我方落法/差异"）。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct ConnectionRemovedPlan {
    /// 体内播出去的报文判别值（顺序 = 原版的调用序）。
    pub events: Vec<Event>,
    /// 是否该触发结算（`0x477918 call 0x472470`）。
    pub settle: bool,
}

/// `request_remove_player`（`0x475590`）的判决 + 载荷。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct RemovePlayerRequest {
    /// tag 72 的载荷 `(player_connection_id, leader_connection_id)`
    /// （原版 `0x475786 [rsp+0x18]` / `0x47578a [rsp+0x1c]`，**两个 u32**）。
    /// `None` = 这一步没发（闸门没过 / 表空 / 找不到该玩家 / 它就是 leader）。
    pub ban: Option<(u32, u32)>,
    /// 发出去的报文判别值（顺序 = 原版 `add_event` 顺序：条件性的 72 在前，14 在后）。
    pub events: Vec<Event>,
}

#[cfg(test)]
mod inline_tests {
    use super::*;
    use crate::server::RoomState;

    fn room() -> RoomState {
        RoomState {
            room_name: "gw2".into(),
            game_state: "Setup".into(),
            axis_mode: "XY".into(),
            function_mode: "NormalFunction".into(),
            turn_mode: "SequentialTurns".into(),
            time_mode: "Timer1m".into(),
        }
    }

    /// 7 条订阅逐条钉死：名字、长度（`docs/07` §7.2 的 10/20/20/24/21/24/18）、判别值、
    /// 处理器入口、体内 `add_event` 处数。
    #[test]
    fn the_seven_subscriptions_are_the_ones_in_the_binary() {
        assert_eq!(SUBSCRIBED_EVENTS.len(), 7);
        let names: Vec<&str> = SUBSCRIBED_EVENTS.iter().map(|s| s.name).collect();
        assert_eq!(
            names,
            vec![
                "tick_event",
                "new_connection_event",
                "entity_removed_event",
                "connection_removed_event",
                "function_points_event",
                "skin_graphics_info_event",
                "chat_message_event",
            ]
        );
        // 订阅点处 `mov edx, 长度` 的立即数（`0x477c87` … `0x477e8b`）
        let lens: Vec<usize> = names.iter().map(|n| n.len()).collect();
        assert_eq!(lens, vec![10, 20, 20, 24, 21, 24, 18]);

        let tags: Vec<u16> = SUBSCRIBED_EVENTS.iter().map(|s| s.tag).collect();
        assert_eq!(tags, vec![0, 5, 14, 6, 37, 51, 71]);

        let entries: Vec<u64> = SUBSCRIBED_EVENTS.iter().map(|s| s.entry).collect();
        assert_eq!(
            entries,
            vec![0x470840, 0x477140, 0x476a20, 0x477540, 0x4758b0, 0x4741a0, 0x473d00]
        );

        // 体内 add_event 合计 10 处（`dispatch/86` 与本轮复跑同为 10）
        let adds: usize = SUBSCRIBED_EVENTS.iter().map(|s| s.add_event).sum();
        assert_eq!(adds, 10);
        let per: Vec<usize> = SUBSCRIBED_EVENTS.iter().map(|s| s.add_event).collect();
        assert_eq!(per, vec![1, 4, 1, 2, 1, 1, 0]);

        // 处理器名（arm64 `.symtab` → x86 vaddr，`fixtures/sym_match.tsv`；等级 观测）
        let handlers: Vec<&str> = SUBSCRIBED_EVENTS.iter().map(|s| s.handler).collect();
        assert_eq!(
            handlers,
            vec![
                "GraphwarGameStateManager::handle_tick",
                "GraphwarGameStateManager::handle_new_connection_event",
                "GraphwarGameStateManager::handle_entity_removed_event",
                "GraphwarGameStateManager::handle_connection_removed_event",
                "GraphwarGameStateManager::handle_function_points",
                "GraphwarGameStateManager::handle_graphics_info",
                "GraphwarGameStateManager::handle_chat_message",
            ]
        );

        // 判别值必须与 `events.rs` 的枚举同名同值
        assert_eq!(SUBSCRIBED_EVENTS[0].tag, Event::TickEvent.wire_tag() as u16);
        assert_eq!(SUBSCRIBED_EVENTS[1].tag, Event::NewConnection.wire_tag() as u16);
        assert_eq!(SUBSCRIBED_EVENTS[2].tag, Event::EntityRemoved.wire_tag() as u16);
        assert_eq!(SUBSCRIBED_EVENTS[3].tag, Event::ConnectionRemoved.wire_tag() as u16);
        assert_eq!(SUBSCRIBED_EVENTS[4].tag, Event::FunctionPoints.wire_tag() as u16);
        assert_eq!(SUBSCRIBED_EVENTS[5].tag, Event::SkinGraphicsInfo.wire_tag() as u16);
        assert_eq!(SUBSCRIBED_EVENTS[6].tag, Event::ChatMessage.wire_tag() as u16);
    }

    /// 7 条订阅的处理器我方都有函数体（模块文档 §4）；**入方向**每个处理器被调到时都记一条
    /// `delivered`，所以"订阅了 7 条"与"7 条都能收到"在这里一一对应。
    #[test]
    fn all_seven_handlers_have_a_body_and_record_delivery() {
        assert!(SUBSCRIBED_EVENTS.iter().all(|s| s.landed), "7/7 处理器都已落码");

        let mut m = Match::new(room(), vec![], vec![], (0, 0));
        let mut bits = ManagerBytes::default();
        let players = GraphwarPlayerManager::new();
        let before = m.delivered_events().len();
        let _ = m.handle_new_connection_event(&mut bits, GameState::Setup, &players, 1);
        let _ = m.handle_connection_removed_event(&mut bits, &players, 1);
        let _ = m.handle_function_points(&mut bits, GameState::CalculatingResults, 1);
        let _ = m.handle_chat_message(&mut bits, GameState::Setup, true, 1, "hi");
        assert_eq!(
            &m.delivered_events()[before..],
            &[
                Event::NewConnection,
                Event::ConnectionRemoved,
                Event::FunctionPoints,
                Event::ChatMessage
            ]
        );
    }

    /// 事件层一建好就是"7 条订阅 + 两个空箱"。
    #[test]
    fn the_event_layer_starts_with_seven_subscriptions_and_empty_boxes() {
        let events = GsmEvents::new();
        assert_eq!(events.subscribed.len(), 7);
        assert_eq!(events.subscribed[0], "tick_event");
        assert_eq!(events.subscribed[6], "chat_message_event");
        assert!(events.outbox.is_empty());
        assert!(events.delivered.is_empty());
        assert_eq!(events, GsmEvents::default());
    }

    /// `tick` 处理器：**入方向**记一条 `TickEvent`；没有到期对象时**发件箱为空**
    /// （原版体内那 1 处 `add_event` 属未落地的第 ③ 段）。
    #[test]
    fn handle_tick_records_delivery_and_publishes_nothing_when_nothing_is_due() {
        let mut m = Match::new(room(), vec![], vec![], (0, 0));
        assert_eq!(m.subscribed_events().len(), 7);
        assert_eq!(m.outbox_len(), 0);
        let out = m.handle_tick(0);
        assert!(out.is_empty(), "没有排队销毁 ⇒ 没有报文");
        assert_eq!(m.delivered_events(), &[Event::TickEvent]);
        assert_eq!(m.outbox_len(), 0);
        assert!(m.take_outbox().is_empty());
    }

    /// 两个登记表处理器：**只写登记表、不发报文**（发方向缺口照实记成 0）。
    #[test]
    fn the_two_registration_handlers_publish_nothing() {
        let mut m = Match::new(room(), vec![], vec![], (0, 0));
        assert!(m.note_skin_graphics(701, "bot_x"));
        assert_eq!(m.entity_effect_of(701), Some(crate::graphwar_effect_manager::EffectType::Ash));
        m.handle_entity_removed(701);
        assert_eq!(m.entity_effect_of(701), None);
        // 原版这两处体内各有 1 处 add_event（56 / 44），我方一条都不发
        assert_eq!(m.outbox_len(), 0);
        assert_eq!(
            m.delivered_events(),
            &[Event::SkinGraphicsInfo, Event::EntityRemoved]
        );
    }
}

// ---------------------------------------------------------------------------
// 6. 弹道生命周期：交给 **game_state_manager**（2026-11-26 按证据搬家）
// ---------------------------------------------------------------------------
//
// 这一段**原来**在 `graphwar_play_screen_control.rs`。搬家的依据（`docs/02` §17.4 原登记项）：
// 它对应的原版逻辑是 `graphwar_game_state_manager::handle_tick`（`0x470840`）
// + `execute_results`（`0x472470`）的状态推进 —— 两个函数的 `panic::Location` 都落在
// `src/graphwar_game_state_manager.rs`（`tools/class_probe.py func 0x472470` / `0x470840`，
// 输出里两条 `rdi, [rip+…]  'src/graphwar_game_state_manager.rs'`）。
// ⇒ 按 `AGENTS.md` 铁律「文件名就是证据」，它该住在 GSM 里，不该住在播放屏控制器里。
//
// 档位与逐条指令依据见下面每个类型/方法的注释（**观测**为主，标了"推断"的不要当结论）。

/// 一发弹道的阶段。
///
/// 对应原版状态机里的两段（`docs/14` §2）：
/// * [`ShotPhase::Idle`] ≈ `WaitingForFunctions`（没有弹道在飞）；
/// * [`ShotPhase::InFlight`] ≈ `ExecutingResults`（弹道在飞，服务端也不收新开火）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ShotPhase {
    Idle,
    InFlight,
}

/// 命中类别（原版死亡块里 `+0x18` 那个判别字段的两档之一）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum KillKind {
    /// 士兵阵亡（`LifeQueuedDeath` + `LifeInfo{alive:false}`）。
    Soldier,
    /// 靶子被打掉（`docs/150` §Q1：靶子也是**生命表**里的实体）。
    Target,
}

/// 一条**已计划、未落地**的命中（原版 `LifeQueuedDeath{entity_id, tick}` 的本地对应物）。
///
/// `point` = **弹道点序号**：弹道揭示到这个点，这条命中才落地。这就是 `0x472814`
/// 那个死亡块记录里的 `+0x10` 字段（`shl $0x4` 后当 16 字节/点的下标用）。
#[derive(Debug, Clone, PartialEq)]
pub struct PlannedKill {
    /// 弹道点序号（从 0 起）。
    pub point: usize,
    pub kind: KillKind,
    /// [`KillKind::Soldier`] 时是**士兵下标**；靶子时无意义（`-1`）。
    pub index: i64,
    /// [`KillKind::Target`] 时是**靶子 id**；士兵时无意义（`-1`）。
    pub target_id: i64,
    /// 死者站位 —— **不是**弹道停点（`docs/15` §1.2 观测）。
    pub pos: (f64, f64),
}

impl PlannedKill {
    /// 士兵阵亡。
    pub fn soldier(point: usize, index: i64, pos: (f64, f64)) -> Self {
        PlannedKill { point, kind: KillKind::Soldier, index, target_id: -1, pos }
    }

    /// 靶子被打掉。
    pub fn target(point: usize, target_id: i64, pos: (f64, f64)) -> Self {
        PlannedKill { point, kind: KillKind::Target, index: -1, target_id, pos }
    }
}

/// 推进一帧（或一次结算）时吐出的事件。**顺序即弹道先后**。
#[derive(Debug, Clone, PartialEq)]
pub enum ShotEvent {
    /// 一名士兵阵亡（视图层据此置 `alive=false` + 摆死亡特效）。
    SoldierKilled { point: usize, index: i64, pos: (f64, f64) },
    /// 一个靶子被打掉（视图层据此销毁实体 + 摆火花）。
    TargetKilled { point: usize, target_id: i64, pos: (f64, f64) },
    /// 弹道飞完（视图层据此在**停止点**炸、清曲线、并在 `settle` 为真时收回合）。
    Arrived { stop: (f64, f64) },
}

/// [`ShotLifecycle::settle`] 的结论。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SettleOutcome {
    /// 这一次调用**真的**结算了一个回合（`false` = 这一发已经结算过 ⇒ 不重复算）。
    pub settled: bool,
    /// 累计已结算的回合数（`TurnCountInfo.turn_count` 的本地对应物）。
    pub turns_used: i64,
}

/// 一发弹道的生命周期（= 播放屏那 6 个函数的"决定"部分）。
///
/// 视图层只做三件不再判断的事：把数据递进来（[`ShotLifecycle::begin`]）、
/// 把"画到第几个点"递进来（[`ShotLifecycle::advance`]）、执行吐回来的事件。
#[derive(Debug, Clone)]
pub struct ShotLifecycle {
    phase: ShotPhase,
    /// 这条弹道的总点数（`FunctionPoints.points.len()`）。
    total_points: usize,
    /// 已经揭示到的点数（由视图层从真 `Line2D` 读出来喂进来）。
    reveal: usize,
    /// 还没落地的命中，**按点序号升序**。
    pending: std::collections::VecDeque<PlannedKill>,
    /// 弹道停止点（爆炸点，`docs/14` §12.1：503/503 与爆炸点相同）。
    stop: (f64, f64),
    /// 这一发**是否已经结算过**（旧 `.gd` 的 `_logic_settled`）。
    settled: bool,
    turns_used: i64,
    /// 本发已经落地的士兵下标 / 靶子 id（同一发内同一受害者只落一次）。
    hit_soldiers: Vec<i64>,
    hit_targets: Vec<i64>,
    kills_landed: i64,
    targets_landed: i64,
}

impl Default for ShotLifecycle {
    fn default() -> Self {
        ShotLifecycle::new()
    }
}

impl ShotLifecycle {
    /// 空状态：没有弹道在飞、回合数 0。
    pub fn new() -> Self {
        ShotLifecycle {
            phase: ShotPhase::Idle,
            total_points: 0,
            reveal: 0,
            pending: std::collections::VecDeque::new(),
            stop: (0.0, 0.0),
            settled: false,
            turns_used: 0,
            hit_soldiers: Vec::new(),
            hit_targets: Vec::new(),
            kills_landed: 0,
            targets_landed: 0,
        }
    }

    /// 换局 / 退出对局：连回合数一起归零（旧 `.gd` 的 `_reset_shot_state`）。
    pub fn reset(&mut self) {
        *self = ShotLifecycle::new();
    }

    /// 开始放一发。
    ///
    /// * `total_points` —— 这条弹道**画上去的**总点数（截断后的那条，不是采样全量）；
    /// * `kills` / `target_kills` —— 已算好的命中表（顺序无要求，本层按点序号排并合并）；
    /// * `stop` —— 弹道停止点（爆炸点）；
    /// * `already_settled` —— 压平模式（automation）/ 联机：本地不再结算，到达时只收尾。
    pub fn begin(
        &mut self,
        total_points: usize,
        kills: Vec<PlannedKill>,
        target_kills: Vec<PlannedKill>,
        stop: (f64, f64),
        already_settled: bool,
    ) {
        self.phase = ShotPhase::InFlight;
        self.total_points = total_points;
        self.reveal = 0;
        self.stop = stop;
        self.settled = already_settled;
        self.hit_soldiers.clear();
        self.hit_targets.clear();
        self.kills_landed = 0;
        self.targets_landed = 0;
        self.pending = kills.into_iter().chain(target_kills).collect();
        // 按点序号升序 —— 先被打到的先落地（`docs/14` §7.3：106/106 按 `start_tick` 升序）。
        self.pending
            .make_contiguous()
            .sort_by(|a, b| a.point.cmp(&b.point).then(a.kind_index().cmp(&b.kind_index())));
    }

    /// 这一发一共多少点。
    pub fn total_points(&self) -> usize {
        self.total_points
    }

    /// "飞完了" —— 与旧 `.gd` 的 `_curve_finished()` **逐字对应**：
    /// 点数 < 2 直接算完（一条线都没有），否则揭示点数 >= 总点数。
    pub fn arrived(&self) -> bool {
        self.total_points < 2 || self.reveal >= self.total_points
    }

    /// 推进"画到第几个点"，吐回这一帧该执行的事件。
    ///
    /// 已经不在飞（或已飞完）⇒ 空表（幂等，视图层不需要自己判重复）。
    pub fn advance(&mut self, reveal: usize) -> Vec<ShotEvent> {
        let mut out = Vec::new();
        if self.phase != ShotPhase::InFlight {
            return out;
        }
        if reveal > self.reveal {
            self.reveal = reveal;
        }
        // ① 落地"弹道已经走到的那一段"里的命中。
        self.land_until(self.reveal, &mut out);
        // ② 飞完了没有（到达事件只吐一次）。
        if self.arrived() {
            // 到达前先把**剩下的全部**落完 —— 旧 `.gd` 的 `_on_shot_arrived()` 里
            // 那句 `_apply_kills_up_to(1 << 30)`（越界的命中不会因为它排在弹道之外就丢掉）。
            self.reveal = self.reveal.max(self.total_points);
            self.land_until(usize::MAX, &mut out);
            self.phase = ShotPhase::Idle;
            out.push(ShotEvent::Arrived { stop: self.stop });
        }
        out
    }

    /// 把点序号 `<= upto` 的命中落地，按队列顺序（已按点序号升序）。
    fn land_until(&mut self, upto: usize, out: &mut Vec<ShotEvent>) {
        while let Some(k) = self.pending.front() {
            if k.point > upto {
                break;
            }
            let k = self.pending.pop_front().expect("front 已判空");
            // 同一发里同一受害者只落一次（原版 `if alive` 守卫的等价物：
            // 命中表是**开火那一刻**对着存活表算的，所以陈旧只可能来自同一发内部的重复）。
            match k.kind {
                KillKind::Soldier => {
                    if self.hit_soldiers.contains(&k.index) {
                        continue;
                    }
                    self.hit_soldiers.push(k.index);
                    self.kills_landed += 1;
                    out.push(ShotEvent::SoldierKilled { point: k.point, index: k.index, pos: k.pos });
                }
                KillKind::Target => {
                    if self.hit_targets.contains(&k.target_id) {
                        continue;
                    }
                    self.hit_targets.push(k.target_id);
                    self.targets_landed += 1;
                    out.push(ShotEvent::TargetKilled {
                        point: k.point,
                        target_id: k.target_id,
                        pos: k.pos,
                    });
                }
            }
        }
    }

    /// 把在飞的那一发**直接跑完**（旧 `.gd` 的 `flush_shot()`：自检/诊断用）。
    pub fn flush(&mut self) -> Vec<ShotEvent> {
        self.advance(usize::MAX)
    }

    /// 把还没落地的命中**全部**落地，**不吐到达事件**，阶段仍是 InFlight。
    ///
    /// 两条路用它：
    /// * **压平模式**（automation）：开火当刻落地，但曲线照放 —— 到达与收尾仍由
    ///   后面每帧的 [`ShotLifecycle::advance`] 给（旧 `.gd` 的 `_logic_settled` 口径）；
    /// * **整批结算**（同时回合攒齐 / 外部来弹）：那一批里没有单条弹道在飞，
    ///   既没有"到达"也没有爆炸与清线（旧 `.gd` 的 `_resolve_shots()`），
    ///   调用方接 [`ShotLifecycle::abort`] 收尾。
    pub fn land_all(&mut self) -> Vec<ShotEvent> {
        let mut out = Vec::new();
        if self.phase != ShotPhase::InFlight {
            return out;
        }
        self.land_until(usize::MAX, &mut out);
        out
    }

    /// 收一个回合。**同一发只收一次**（`settled` 闩，旧 `.gd` 的 `_logic_settled`）。
    pub fn settle(&mut self) -> SettleOutcome {
        if self.settled {
            return SettleOutcome { settled: false, turns_used: self.turns_used };
        }
        self.settled = true;
        self.turns_used += 1;
        SettleOutcome { settled: true, turns_used: self.turns_used }
    }

    /// 半路丢弃（换局 / 联机断线）。
    pub fn abort(&mut self) {
        self.phase = ShotPhase::Idle;
        self.pending.clear();
    }

    pub fn phase(&self) -> ShotPhase {
        self.phase
    }

    pub fn in_flight(&self) -> bool {
        self.phase == ShotPhase::InFlight
    }

    pub fn revealed(&self) -> usize {
        self.reveal
    }

    /// 还没落地的命中条数（士兵 + 靶子）。
    pub fn pending_count(&self) -> usize {
        self.pending.len()
    }

    /// 还没落地的**士兵**命中条数（`level_state()["pending_kills"]`）。
    pub fn pending_soldiers(&self) -> usize {
        self.pending.iter().filter(|k| k.kind == KillKind::Soldier).count()
    }

    /// 还没落地的**靶子**命中条数。
    pub fn pending_targets(&self) -> usize {
        self.pending.iter().filter(|k| k.kind == KillKind::Target).count()
    }

    pub fn kills_landed(&self) -> i64 {
        self.kills_landed
    }

    pub fn targets_landed(&self) -> i64 {
        self.targets_landed
    }

    pub fn settled(&self) -> bool {
        self.settled
    }

    pub fn turns_used(&self) -> i64 {
        self.turns_used
    }

    /// 只读快照（自检/诊断）。
    pub fn snapshot(&self) -> LifecycleSnapshot {
        LifecycleSnapshot {
            in_flight: self.in_flight(),
            revealed: self.reveal,
            total_points: self.total_points,
            pending: self.pending.len(),
            kills_landed: self.kills_landed,
            targets_landed: self.targets_landed,
            settled: self.settled,
            turns_used: self.turns_used,
        }
    }
}

impl PlannedKill {
    /// 排序用的类别序号（同点序号时士兵先于靶子 —— 原版死亡块在前、靶子块在后）。
    fn kind_index(&self) -> u8 {
        match self.kind {
            KillKind::Soldier => 0,
            KillKind::Target => 1,
        }
    }
}

/// [`ShotLifecycle::snapshot`] 的只读形状。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LifecycleSnapshot {
    pub in_flight: bool,
    pub revealed: usize,
    pub total_points: usize,
    pub pending: usize,
    pub kills_landed: i64,
    pub targets_landed: i64,
    pub settled: bool,
    pub turns_used: i64,
}

// ---------------------------------------------------------------------------
// 7. 胜负判据：`LevelRules` 家族（`0x473520` + `0x4759f0` + `0x4780c0`）
// ---------------------------------------------------------------------------
//
// # 为什么这一段在 `graphwar_game_state_manager.rs` 里
//
// **2026-11-26 按 `panic::Location` 证据从 `graphwar_play_screen_control.rs` 搬来**
// （本模块就是 `GraphwarGameStateManager`；三个判据函数的 Location 一个都不落播放屏模块）。
// 证据逐条可复跑（`tools/boundary_audit.py`，台账 `fixtures/boundary_audit.tsv` 的 527 行里
// 这三行是 `match`，`loc_main_file` 全是 `src/graphwar_game_state_manager.rs`）：
//
// | 函数 | Location 行号 | 锚点数 | 符号名（三向匹配） |
// |---|---|---|---|
// | `0x473520` | `:867 :868 :869 :875 :876` | 5 | `GraphwarGameStateManager::get_alive_teams` |
// | `0x4759f0` | `:191 :256 :839 :840 :847 :848 :851 :852 :859 :860 :905 :906` | 12 | `GraphwarGameStateManager::queue_end_turn_trigger::{{closure}}` |
// | `0x4780c0` | `:223 :224 :230 :231 :256` | 5 | `GraphwarGameStateManager::set_state` |
//
// 复跑：`$PY tools/addr_probe.py locs 0x473520`（同理 `0x4759f0` / `0x4780c0`）；
//       `$PY tools/boundary_audit.py --check`（台账里这三行的 `loc_main_file`）。
//
// 原版的胜负**不在界面控制器里算**：判据是
//
// ```text
// 0x473520  GraphwarGameStateManager::get_alive_teams  -> (Team1 有活体, Team2 有活体)
// 0x4759f0  queue_end_turn_trigger（回合末）
//   0x475a64  cmp turn_count, turn_limit   ; ① 上限用尽
//   0x475a80  test al,1 / je END           ; ② Team1 没人
//   0x475a88  test dl,1 / je END           ; ③ Team2 没人
//   0x475bac  mov BYTE [self+0x120],6      ; EndingGame
// 0x4780c0  set_state(EndingGame) 分支里算胜方字节
//   0x478133..0x478236                     ; -> [self+0x11f]，表见 turnstate::winner_byte
// ```
//
// 本仓库的**真值实现在 `game.rs`**（`Match::ending` / `Match::team_has_survivor`，
// 与上面两处逐行对应）。本节的 `LevelRules` **不重算那条规则**，只把"胜方字节"那张逐位表
// （[`crate::turnstate::winner_byte`]）与两个结束入口的顺序组合成**一个结论**。
//
// 这一层存在的唯一理由：原版客户端**没有本地权威**——它收服务端的
// `GameStateInfo(EndingGame)` + 胜方字节；我们的客户端没有服务端，所以必须有
// 一个本地权威来说明"这局结束了没有、谁赢"。这段代码就是那个权威，**并且**它的
// 数值来源仍是逐位的那张表，不是我们发明的判据。
//
// 播放屏一侧仍通过 `graphwar_play_screen_control::LevelRules` 这个名字用（那里是一条
// `pub use` 再导出），所以**公开路径没变**、调用方一行没改。
//
// # 档位
//
// | 项 | 档位 | 依据 |
// |---|---|---|
// | 胜方字节 `(Team1 活, Team2 活, 设过上限)` -> `0/1/2` | **逐位** | `0x478133`–`0x478236`，见 [`crate::turnstate::winner_byte`] 的表 |
// | 两个结束入口（上限 / 某队没人）与 `EndingGame` 出口 | **逐位** | `0x475a64` / `0x475a80` / `0x475a88` → `0x475bac` |
// | 靶子算 **Team2** 的存活实体（于是"靶子全清" == "Team2 全灭"） | **观测** | `docs/150` §Q1：111 份回放 / 127 个靶子全是 `TeamInfo{Team2}`、0 个 `SoldierInfo` |
// | **哪个入口先判**（本节把 wipe 放前、上限放后） | **我方选择** | 二进制是上限在前（`0x475a64` < `0x475a80`）；**胜方**由存活位算，与入口顺序无关 ⚠️ 见 [`LevelRules::evaluate`] |
// | `mutual_wipe` 时的 `winner_team` | **我方选择** | 真值写字节 `2`（没人赢），界面需要一个队伍号去排版文案 |
// | 每关的 `turn_limit` / 靶子数 / 有没有 Bot | **逐位 + 运行时** | `graphwar_level_manager::SETUPS`（`docs/118` §7.1，21/21 与 385 份回放一致） |

/// 靶子所在的队伍（`docs/150` §Q1）。**观测**：127/127 个靶子都收到 `TeamInfo{Team2}`。
///
/// 队伍编号用**界面侧**的 0 基约定（`0 = Team1`、`1 = Team2`），与
/// `graphwar_turn_manager::Team::One.id()`（1 基）差一 —— 换算在
/// [`crate::turnstate::winner_byte`] 的调用处做一次，别在这条链上重复换。
pub const TARGET_TEAM: i64 = 1;

/// 关卡类型。**只是标签**（`docs/150` §3：判定只有一条，标签给状态行/文档看）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LevelKind {
    /// 对战关：有对手、无靶子（8 关：5/9/11/14/15/18/19/20）。
    Versus,
    /// 打靶关：有靶子、无对手（13 关）。
    Targets,
    /// 两者都有：21 关数据里不存在，但规则要定义。
    Both,
}

impl LevelKind {
    /// 状态行/文档里的名字（与删掉的 `level_rules.gd` 逐字一致，便于对照旧断言）。
    pub fn as_str(self) -> &'static str {
        match self {
            LevelKind::Versus => "versus",
            LevelKind::Targets => "targets",
            LevelKind::Both => "both",
        }
    }

    fn from_flags(has_targets: bool, has_opponent: bool) -> Self {
        match (has_targets, has_opponent) {
            (true, true) => LevelKind::Both,
            (true, false) => LevelKind::Targets,
            (false, _) => LevelKind::Versus,
        }
    }
}

/// 判一局要用的**输入**（全部由调用方给：界面/回放各自知道自己的局面）。
///
/// 注意它**不含**"谁的回合"：回合与胜负是两件事（`0x4759f0` 只在回合末判）。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct MatchState {
    /// 每队**存活士兵**数（键固定 0/1，缺省 0）。
    pub alive_team0: i64,
    pub alive_team1: i64,
    /// **开局时**就有士兵的队伍（含已全灭的队 —— 否则它一灭就从表里消失，判不出"这队没了"）。
    pub teams_present: Vec<i64>,
    /// 靶子集合的规模与存活数（靶子算 [`TARGET_TEAM`] 的存活实体）。
    pub targets_total: i64,
    pub targets_alive: i64,
    /// 已经结算过的回合数（与 `turn_limit` 比）。
    pub turns_used: i64,
}

impl MatchState {
    /// `alive_by_team` 取某个键（缺省 0）。
    pub fn alive_of(&self, team: i64) -> i64 {
        match team {
            0 => self.alive_team0,
            1 => self.alive_team1,
            _ => 0,
        }
    }

    /// 某队**存活实体**数 = 士兵 + （该队是 [`TARGET_TEAM] 时的）存活靶子。
    ///
    /// 这就是 `0x473520` 数的那个量（它枚举**生命表**：士兵与靶子都有 `LifeInfo`，
    /// 玩家实体没有 ⇒ 不数，`docs/150` §Q2）。
    pub fn survivors_of(&self, team: i64) -> i64 {
        let mut n = self.alive_of(team);
        if team == TARGET_TEAM && self.targets_total > 0 {
            n += self.targets_alive;
        }
        n
    }
}

/// 判定结论（界面只读这四项）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Verdict {
    pub over: bool,
    pub human_won: bool,
    /// 界面展示用的胜方队伍号（真值"没人赢"时由本层给一个，见 [`LevelRules::evaluate`]）。
    pub winner_team: i64,
    /// **给状态行/自检看的标签**，不参与任何分支。
    pub reason: &'static str,
}

/// 一局的规则（关卡类型 + 人类队伍 + 回合上限）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LevelRules {
    pub kind: LevelKind,
    pub human_team: i64,
    /// 回合上限；`0` = **无上限**（原版此时压根不发 `TurnLimitInfo`，`docs/123` §5.1 #4）。
    pub turn_limit: i64,
    /// 关卡号（`-1` = 非战役对局，只为状态行/文档可追溯）。
    pub level_index: i64,
    /// 关卡表里写的目标数（只做一致性自检，判定用实际靶子集合）。
    pub targets_planned: i64,
}

impl LevelRules {
    /// 战役关：类型由"有没有靶子 / 有没有对手"两列决定（`docs/118` §7.1，**只是标签**）。
    pub fn for_campaign(
        targets_planned: i64,
        has_bot: bool,
        turn_limit: i64,
        level_index: i64,
        human_team: i64,
    ) -> Self {
        LevelRules {
            kind: LevelKind::from_flags(targets_planned > 0, has_bot),
            human_team,
            turn_limit: turn_limit.max(0),
            level_index,
            targets_planned,
        }
    }

    /// 非战役对局（LAN / 回放）：没有靶子、没有回合上限。
    pub fn for_versus(human_team: i64) -> Self {
        LevelRules {
            kind: LevelKind::Versus,
            human_team,
            turn_limit: 0,
            level_index: -1,
            targets_planned: 0,
        }
    }

    /// 通用构造（类型由"有没有靶子 / 有没有对手"决定，**只是标签**）。
    pub fn for_match(
        has_targets: bool,
        has_opponent: bool,
        turn_limit: i64,
        human_team: i64,
    ) -> Self {
        LevelRules {
            kind: LevelKind::from_flags(has_targets, has_opponent),
            human_team,
            turn_limit: turn_limit.max(0),
            level_index: -1,
            targets_planned: 0,
        }
    }

    pub fn kind_name(&self) -> &'static str {
        self.kind.as_str()
    }

    pub fn has_targets(&self) -> bool {
        matches!(self.kind, LevelKind::Targets | LevelKind::Both)
    }

    pub fn has_opponent_rule(&self) -> bool {
        matches!(self.kind, LevelKind::Versus | LevelKind::Both)
    }

    /// **判一局的胜负。**
    ///
    /// 唯一判据（`0x473520` + `0x4759f0` ②③）：**某队没有存活实体 ⇒ 结束**，
    /// 还有活实体的那队赢；两队都没人 ⇒ 真值写字节 `2`（没人赢）。
    /// 回合上限（`0x475a64`）是**独立的**第二个结束入口，胜方同样由
    /// [`crate::turnstate::winner_byte`] 从存活位算（两边都还有人 + 设过上限 ⇒ Team2）。
    ///
    /// # 与二进制的两处差异（都是**我方选择**，写在这里别当结论）
    ///
    /// 1. **入口顺序**：二进制先判上限（`0x475a64`）、后判 wipe（`0x475a80`/`0x475a88`）；
    ///    本层先判 wipe。**判定结果不变**（胜方由存活位算，与谁先跳无关），
    ///    只有"最后一回合清空靶子"时的 `reason` 标签不同：二进制那条路也会进 END，
    ///    但胜方字节是 `0`（Team1）⇒ 人类照样赢。本层把这个收场标成 `targets_cleared`。
    /// 2. **`mutual_wipe` 的 `winner_team`**：真值写 `2`（没人赢），界面必须有队伍号去
    ///    排版文案，所以本层填"人类以外的那一队"。`human_won` 仍是 `false`。
    pub fn evaluate(&self, st: &MatchState) -> Verdict {
        // 参评的队伍 = 有士兵的队 ∪ 靶子所在的队（靶子有队伍，`docs/150` §Q1）。
        let mut judged: Vec<i64> = Vec::new();
        for t in &st.teams_present {
            if !judged.contains(t) {
                judged.push(*t);
            }
        }
        if st.targets_total > 0 && !judged.contains(&TARGET_TEAM) {
            judged.push(TARGET_TEAM);
        }
        // 什么都没有（例如回放模式没有玩家表）⇒ 明确说"判不了"，**不猜**胜负。
        if judged.is_empty() {
            return Verdict {
                over: false,
                human_won: false,
                winner_team: self.human_team,
                reason: "no_verdict",
            };
        }

        let team1_alive = st.survivors_of(0) > 0;
        let team2_alive = st.survivors_of(1) > 0;
        let wiped: Vec<i64> = judged
            .iter()
            .copied()
            .filter(|t| st.survivors_of(*t) == 0)
            .collect();
        let limit_hit = self.turn_limit > 0 && st.turns_used >= self.turn_limit;

        if wiped.is_empty() && !limit_hit {
            return Verdict {
                over: false,
                human_won: false,
                winner_team: self.human_team,
                reason: "playing",
            };
        }

        // 胜方字节：**逐位**那张表（`0x478133`–`0x478236`）。
        // `turn_limit_set` 是 "set_turn_limit 被调过"（`[+0xc8] == 1`），**不是**"上限用尽"。
        let byte = crate::turnstate::winner_byte(team1_alive, team2_alive, self.turn_limit > 0);
        // 字节 -> 界面队伍号：0 = Team1、1 = Team2、2 = 没人赢。
        let winner_from_byte = match byte {
            0 => Some(0),
            1 => Some(1),
            _ => None,
        };
        let human_won = winner_from_byte == Some(self.human_team) && !wiped.contains(&self.human_team);
        let reason: &'static str = if wiped.contains(&0) && wiped.contains(&1) {
            "mutual_wipe"
        } else if wiped.contains(&self.human_team) {
            "own_wiped"
        } else if !wiped.is_empty() {
            // 对手方（打靶关 = 靶子所在的 Team2）全灭 ⇒ 人类胜（`0x475a88`）。
            // 两队都没有士兵、清空它的只能是靶子 ⇒ 标签换成 targets_cleared。
            // ⚠️ 这是**同一个判据**的两种标签，不是两条规则。
            let w = wiped
                .iter()
                .copied()
                .find(|t| *t != self.human_team)
                .unwrap_or(TARGET_TEAM);
            if w == TARGET_TEAM && st.alive_of(w) == 0 && st.targets_total > 0 {
                "targets_cleared"
            } else {
                "enemy_wiped"
            }
        } else {
            // 上限用尽（`0x475a64`）：两边都还有人 ⇒ 胜方字节写死 `1`（Team2）。
            "turn_limit"
        };

        let winner_team = winner_from_byte.unwrap_or_else(|| {
            // 真值"没人赢"（字节 2）：界面给一个可排版的队伍号（我方选择）。
            if self.human_team == 0 {
                1
            } else {
                0
            }
        });
        Verdict { over: true, human_won, winner_team, reason }
    }
}

// ---------------------------------------------------------------------------
// 8. `docs/06-verification.md` (6-140) 落码函数的**单测**（期望值全部来自反汇编，不是来自我方输出）
//
// 每条测试的注释都写了"期望值从哪条指令来"。凡是判据只有一半证据的，
// 测试只钉**有证据的那一半**，另一半在函数文档里标 `缺：…`。
// ---------------------------------------------------------------------------
#[cfg(test)]
mod gap_f3_tests {
    use super::*;
    use crate::server::RoomState;

    fn room(name: &str) -> RoomState {
        RoomState {
            room_name: name.into(),
            game_state: "Setup".into(),
            axis_mode: "NoAxis".into(),
            function_mode: "NormalFunction".into(),
            turn_mode: "SequentialTurns".into(),
            time_mode: "Timer30s".into(),
        }
    }

    fn match_with(name: &str) -> Match {
        Match::new(room(name), vec![], vec![], (0, 0))
    }

    /// `set_lock`（`0x477fa0`）：写锁位 + **只发一条** `LockInfo`（tag 69）。
    ///
    /// 期望值来源：`0x477fcb movabs rax,0x8000000000000045` ⇒ 判别值 `0x45 = 69`；
    /// 体内只有一处 `add_event`（`0x477fdf`）⇒ 报文条数 1。
    #[test]
    fn set_lock_writes_the_bit_and_emits_exactly_one_lock_info() {
        let mut m = match_with("gw2");
        let mut bits = ManagerBytes::default();
        assert!(!bits.lock);
        let out = m.set_lock(&mut bits, true);
        assert_eq!(out, vec![Event::LockInfo]);
        assert!(bits.lock);
        assert_eq!(m.take_outbox(), vec![Event::LockInfo]);
        // 再置一次同一值：原版也照样写位 + 发信（没有"值没变就不发"的分支）
        let out = m.set_lock(&mut bits, true);
        assert_eq!(out, vec![Event::LockInfo]);
        assert_eq!(m.take_outbox(), vec![Event::LockInfo]);
        // 解锁
        let out = m.set_lock(&mut bits, false);
        assert_eq!(out, vec![Event::LockInfo]);
        assert!(!bits.lock);
    }

    /// `set_name`（`0x478010`）：换名字 + 发一条 `GameNameInfo`（tag 29）。
    ///
    /// 期望值来源：`0x47807f movabs rax,0x800000000000001d` ⇒ 判别值 `0x1d = 29`。
    #[test]
    fn set_name_replaces_the_name_and_emits_one_game_name_info() {
        let mut m = match_with("old");
        let out = m.set_name("Level 3");
        assert_eq!(out, vec![Event::GameNameInfo]);
        assert_eq!(m.room.room_name, "Level 3");
        assert_eq!(m.take_outbox(), vec![Event::GameNameInfo]);
    }

    /// `request_axis_mode_change`（`0x4764b0`）：换档表 `[3,0,1,2]`（旧值 − 1 mod 4），
    /// 且**只在 `GameState::Setup`（判别值 1）里生效**。
    ///
    /// 期望值来源：`0x4764ff mov edx,0x2010003` + `0x476504 shr edx,cl`（cl = 8·旧值）
    /// ⇒ `(0x0201_0003 >> 8k) & 0xff` 依次是 `3,0,1,2`；闸门 `0x4764b7 cmpb $0x1,[rdi+0x120]`
    /// 而 `[+0x120]` 的判别值 = `turnstate::GameState::index()`（`Connecting=0, Setup=1, …`）。
    #[test]
    fn request_axis_mode_change_is_the_decrement_table_and_is_gated_on_setup() {
        let mut m = match_with("gw2");
        let mut modes = GraphwarModeManager::default(); // axis = NoAxis(0)
        // 0 → 3（EveryUnit）
        assert_eq!(
            m.request_axis_mode_change(GameState::Setup, &mut modes),
            vec![Event::AxisModeInfo]
        );
        assert_eq!(modes.axis_mode, AxisMode::EveryUnit);
        // 3 → 2（EveryFive）
        m.request_axis_mode_change(GameState::Setup, &mut modes);
        assert_eq!(modes.axis_mode, AxisMode::EveryFive);
        // 2 → 1（OnlyMain）
        m.request_axis_mode_change(GameState::Setup, &mut modes);
        assert_eq!(modes.axis_mode, AxisMode::OnlyMain);
        // 1 → 0（NoAxis）—— 一圈回到起点
        m.request_axis_mode_change(GameState::Setup, &mut modes);
        assert_eq!(modes.axis_mode, AxisMode::NoAxis);
        // 闸门：非 Setup 一个字节都不改、一条都不发
        let before = modes.axis_mode;
        let n = m.outbox_len();
        for st in [GameState::WaitingForFunctions, GameState::EndingGame, GameState::Connecting] {
            assert!(m.request_axis_mode_change(st, &mut modes).is_empty());
        }
        assert_eq!(modes.axis_mode, before);
        assert_eq!(m.outbox_len(), n);
    }

    /// `request_time_mode_change`（`0x4765f0`）：换档表 `[1,2,3,4,5]`（+1 mod 6），闸门同上。
    ///
    /// 期望值来源：`0x47663f movabs rdx,0x504030201` + `0x476649 shr rdx,cl`
    /// ⇒ `(0x0504_0302_01 >> 8k) & 0xff` = `1,2,3,4,5`，k=5 时那一位读出来是 0。
    #[test]
    fn request_time_mode_change_is_the_increment_table_and_wraps_to_the_first() {
        let mut m = match_with("gw2");
        let mut modes = GraphwarModeManager::default(); // Timer30s(0)
        let expect = [
            TimeMode::Timer1m,
            TimeMode::Timer2m,
            TimeMode::Timer3m,
            TimeMode::Timer5m,
            TimeMode::TimerInf,
            TimeMode::Timer30s, // 5 → 0（表末尾读出来的 0 字节）
        ];
        for (i, want) in expect.iter().enumerate() {
            assert_eq!(
                m.request_time_mode_change(GameState::Setup, &mut modes),
                vec![Event::TimeModeInfo],
                "第 {i} 次换档"
            );
            assert_eq!(modes.time_mode, *want, "第 {i} 次换档");
        }
        let n = m.outbox_len();
        assert!(m.request_time_mode_change(GameState::WaitingForFunctions, &mut modes).is_empty());
        assert_eq!(m.outbox_len(), n);
    }

    #[test]
    fn request_turn_mode_change_toggles_and_emits_in_setup() {
        let mut m = match_with("gw2");
        let mut turns = TurnManager::new();
        let outbox_len = m.outbox_len();
        assert_eq!(turns.get_turn_mode(), TurnMode::SequentialTurns);
        for next in [TurnMode::SimultaneousTurns, TurnMode::SequentialTurns] {
            assert_eq!(
                m.request_turn_mode_change(GameState::Setup, &mut turns),
                vec![Event::TurnModeInfo]
            );
            assert_eq!(turns.get_turn_mode(), next);
            assert_eq!(turns.take_outbox(), vec![Event::TurnModeInfo]);
        }
        assert_eq!(m.outbox_len(), outbox_len);
    }

    #[test]
    fn request_turn_mode_change_leaves_mode_and_outboxes_alone_outside_setup() {
        let mut m = match_with("gw2");
        let mut turns = TurnManager::new();
        turns.set_turn_mode(TurnMode::SimultaneousTurns);
        let outbox_len = m.outbox_len();
        for state in GameState::VARIANTS.into_iter().filter(|&state| state != GameState::Setup) {
            assert!(m.request_turn_mode_change(state, &mut turns).is_empty());
            assert_eq!(turns.get_turn_mode(), TurnMode::SimultaneousTurns);
            assert_eq!(turns.outbox_len(), 1);
            assert_eq!(m.outbox_len(), outbox_len);
        }
        assert_eq!(turns.take_outbox(), vec![Event::TurnModeInfo]);
    }

    /// `request_function_mode_change`（`0x477410`）：**异或 1** 的 2 态互翻（不是查表）。
    ///
    /// 期望值来源：`0x477465 xor cl,1`（+ `0x477461 movzx ecx,byte [rbx+0x32]`），
    /// 判别值 46 来自 `0x47748e add rax,0x2f`（rax = `0x7fff…ff`）。
    #[test]
    fn request_function_mode_change_toggles_the_two_state_byte() {
        let mut m = match_with("gw2");
        let mut modes = GraphwarModeManager::default(); // NormalFunction(0)
        m.request_function_mode_change(GameState::Setup, &mut modes);
        assert_eq!(modes.function_mode, FunctionMode::DiffEqFunction);
        m.request_function_mode_change(GameState::Setup, &mut modes);
        assert_eq!(modes.function_mode, FunctionMode::NormalFunction);
        assert_eq!(m.take_outbox(), vec![Event::FunctionModeInfo, Event::FunctionModeInfo]);
        // 闸门
        let n = m.outbox_len();
        assert!(m.request_function_mode_change(GameState::EndingGame, &mut modes).is_empty());
        assert_eq!(m.outbox_len(), n);
    }

    /// `handle_chat_message`（`0x473d00`）：`-skip` 全员投票 ⇒ 尾跳 `setup_and_start_game`。
    ///
    /// 期望值来源（逐条指令见函数文档）：
    /// * `0x473d1b cmp qword [rsi+0x18],5` ⇒ 长度必须 **5**；
    /// * `0x473d2f/…35` 比对 `"-ski"` + `'p'` ⇒ 文本必须 **`-skip`**；
    /// * `0x473df8 cmpb $0x2,[rdi+0x120]` ⇒ 状态必须 **`WaitingForFunctions`**；
    /// * `0x473e0c xor ecx,0x6576654c`（`"Leve"`）+ `xor eax,0x6c`（`'l'`）⇒ 局名以
    ///   **`Level`** 开头就不开局。
    ///
    /// 正/反面对照都在这一条里：每条闸门各给一个"过"和一个"不过"。
    #[test]
    fn chat_skip_starts_the_game_only_when_every_player_voted() {
        let mut m = match_with("gw2");
        let mut bits = ManagerBytes { players: vec![10, 11], ..Default::default() };
        let ready = GameState::WaitingForFunctions;

        // ① 文本不是 "-skip"：长度对但不是这 5 个字节 / 字节对但长度不对，都不算
        assert_eq!(m.handle_chat_message(&mut bits, ready, true, 10, "hello"), SkipVote::Ignored);
        assert_eq!(m.handle_chat_message(&mut bits, ready, true, 10, "-ski"), SkipVote::Ignored);
        assert_eq!(m.handle_chat_message(&mut bits, ready, true, 10, "-skip!"), SkipVote::Ignored);
        assert!(bits.skip_votes.is_empty(), "闸门没过 ⇒ 一票都不记");

        // ② is_server 位（+0x11c）为 0 ⇒ 不算（0x473d40 的闸门）
        assert_eq!(m.handle_chat_message(&mut bits, ready, false, 10, "-skip"), SkipVote::Ignored);
        assert!(bits.skip_votes.is_empty());

        // ③ 玩家 10 先投：只记一票，玩家 11 还没投 ⇒ Recorded
        assert_eq!(m.handle_chat_message(&mut bits, ready, true, 10, "-skip"), SkipVote::Recorded);
        assert_eq!(bits.skip_votes, vec![10]);
        // 幂等：同一个人再发一次不重复记（0x473d70 的线性查表）
        assert_eq!(m.handle_chat_message(&mut bits, ready, true, 10, "-skip"), SkipVote::Recorded);
        assert_eq!(bits.skip_votes, vec![10]);

        // ④ 玩家 11 也投 ⇒ 全票
        assert_eq!(m.handle_chat_message(&mut bits, ready, true, 11, "-skip"), SkipVote::AllVoted);
        assert_eq!(bits.skip_votes, vec![10, 11]);

        // ⑤ 全票但状态不是 WaitingForFunctions ⇒ 不开局
        for st in [GameState::Setup, GameState::CalculatingResults, GameState::EndingGame] {
            assert_eq!(
                m.handle_chat_message(&mut bits, st, true, 10, "-skip"),
                SkipVote::Recorded,
                "{st:?}"
            );
        }

        // ⑥ 全票 + 状态对，但局名以 "Level" 开头 ⇒ 战役关卡，不开局
        let mut lvl = match_with("Level 7");
        let mut b2 = ManagerBytes { players: vec![10], ..Default::default() };
        assert_eq!(
            lvl.handle_chat_message(&mut b2, ready, true, 10, "-skip"),
            SkipVote::Recorded
        );
        // ⑦ 局名短于 5（`0x473e01 jb`）⇒ 直接开局，不比对 "Level"
        let mut short = match_with("gw2");
        let mut b3 = ManagerBytes { players: vec![10], ..Default::default() };
        assert_eq!(
            short.handle_chat_message(&mut b3, ready, true, 10, "-skip"),
            SkipVote::AllVoted
        );
        // 反向对照：把同一个短名字改成 "Level 7" 之后判决翻转
        short.set_name("Level 7");
        let mut b4 = ManagerBytes { players: vec![10], ..Default::default() };
        assert_eq!(
            short.handle_chat_message(&mut b4, ready, true, 10, "-skip"),
            SkipVote::Recorded
        );
    }

    /// `request_fire_function`（`0x4754c0`）：**闸门 2 → 摘掉该玩家的士兵 → 表空 ∧ 服务端就开火**。
    ///
    /// 期望值来源（逐条指到指令）：
    /// * `0x4754c9 cmp byte [rdi+0x120], 2` + `jne 0x47553b` ⇒ 非 `WaitingForFunctions` 时
    ///   **一个字节都不改、一条都不发**；
    /// * `0x4754eb lea rdi,[rbx+0x48]` + `0x475514 call`（`Vec::retain` 的单态化）⇒ 只摘
    ///   "士兵表[元素] == player_id"那些元素（谓词见函数文档），其余保留；
    /// * tag word `0x8000_0000_0000_0021`（arm64 `mov x9,#0x21` + `movk x9,#0x8000,lsl#48`；
    ///   x86 侧同一常量以 `0x7fff…ff + 0x22` 的形式出现）⇒ 每条命中发 1 条**判别值 33**；
    /// * `0x475519 cmp qword [rbx+0x58], 0`（len）+ `0x475520 cmp byte [rbx+0x11c], 0`
    ///   （is_server）⇒ `auto_fire = 表空 ∧ 服务端`。
    #[test]
    fn request_fire_function_drops_the_players_soldiers_and_fires_only_when_armed() {
        // 判别值 33 本身来自 tag word（`Event::wire_tag` 是线上 tag，不是本函数自造）
        assert_eq!(Event::FunctionFire.wire_tag(), 33);

        // 士兵表：1,2 属玩家 10；3 属玩家 11；4 不在表里（owner_of == None）
        let mut soldiers = SoldierTable::new();
        soldiers.set_silent(1, 10);
        soldiers.set_silent(2, 10);
        soldiers.set_silent(3, 11);

        let mut m = match_with("gw2");
        let mut bits = ManagerBytes {
            pending_fire: vec![1, 4, 2, 3],
            is_server: true,
            ..Default::default()
        };
        let ready = GameState::WaitingForFunctions;

        // ① 闸门：不是 WaitingForFunctions ⇒ 什么都不改、什么都不发
        for st in [GameState::Setup, GameState::CalculatingResults, GameState::EndingGame] {
            let plan = m.request_fire_function(&mut bits, st, &soldiers, 10);
            assert_eq!(plan, FireFunctionPlan::default(), "{st:?}");
        }
        assert_eq!(bits.pending_fire, vec![1, 4, 2, 3], "闸门没过 ⇒ 表一格不动");
        assert_eq!(m.outbox_len(), 0);

        // ② 正常路径：摘掉 1、2（玩家 10 的），留下 4（不在表里）与 3（玩家 11 的）。
        //    顺序 = 我方表序（原版是 hashbrown 序，不可复现 —— 函数文档已登记）。
        let plan = m.request_fire_function(&mut bits, ready, &soldiers, 10);
        assert_eq!(plan.fired, vec![1, 2]);
        assert_eq!(bits.pending_fire, vec![4, 3], "只摘命中的，其余保持原序");
        assert_eq!(plan.events, vec![Event::FunctionFire, Event::FunctionFire]);
        assert_eq!(m.take_outbox(), vec![Event::FunctionFire, Event::FunctionFire]);
        assert!(!plan.auto_fire, "表不空（还剩 4、3）⇒ 不开火");

        // ③ 表还非空时，即使是服务端也不开火（`0x475519` 那个闸门）
        let plan = m.request_fire_function(&mut bits, ready, &soldiers, 11);
        assert_eq!(plan.fired, vec![3]);
        assert_eq!(bits.pending_fire, vec![4]);
        assert!(!plan.auto_fire);

        // ④ 玩家 11 再来一次没有可摘的（4 不在士兵表里）⇒ 表仍是 [4]，不开火
        let plan = m.request_fire_function(&mut bits, ready, &soldiers, 11);
        assert!(plan.fired.is_empty());
        assert!(!plan.auto_fire);

        // ⑤ 表空 + 服务端 ⇒ auto_fire（原版在这里尾调 fire_functions）
        bits.pending_fire.clear();
        let plan = m.request_fire_function(&mut bits, ready, &soldiers, 10);
        assert!(plan.fired.is_empty() && plan.events.is_empty());
        assert!(plan.auto_fire, "表空 ∧ is_server ⇒ 原版 `call fire_functions`");

        // ⑥ 反面对照：同一局面把 is_server 换成 false ⇒ 不开火（客户端等服务器的报文）
        bits.is_server = false;
        assert!(!m.request_fire_function(&mut bits, ready, &soldiers, 10).auto_fire);

        // ⑦ 反面对照：把 owner 改掉之后同一次调用不再摘任何人（谓词真的在查士兵表）
        let mut other = SoldierTable::new();
        other.set_silent(1, 99);
        let mut bits2 = ManagerBytes { pending_fire: vec![1], is_server: true, ..Default::default() };
        let plan = m.request_fire_function(&mut bits2, ready, &other, 10);
        assert!(plan.fired.is_empty());
        assert_eq!(bits2.pending_fire, vec![1]);
    }

    /// `set_state`（`0x4780c0`）的**登记半边**：**状态 2 / 4 ⇒ 待开火表整表 ← 本回合士兵表**。
    ///
    /// 期望值来源（逐条指到指令，判据 R3.1：**只来自反汇编常数/分支**）：
    /// * `0x47811b cmp bpl,2` + `0x478125 cmp eax,4` + `0x47812a cmp eax,6` ⇒ 只有两个状态刷新
    ///   （第三支 6 是 `EndingGame` 的胜负字节，不碰这张表）；两个判别值就是
    ///   `GameState::index()` 的 2 / 4，且 `Event::GameStateInfo` 的线上 tag = 30；
    /// * `0x4781e2 lea r15,[rbx+0x48]` + `0x478207 mov [r15+0x10],rax` ⇒ 是**整表写**
    ///   （旧 cap 非 0 时先 `__rust_dealloc(ptr, cap·4, 4)`，`0x4781f3 shl rsi,2` / `0x4781f7 mov edx,4`）
    ///   ⇒ **替换**，不是 append；也不查重（`0x478210 movups` 是 16 字节整块搬，中间没有逐元素比较）。
    #[test]
    fn set_state_replaces_pending_fire_only_in_the_two_gated_states() {
        // ②–④ 的 tag 立即数（`0x478103 lea rax,[r15+0x1f]` ⇒ 30）
        assert_eq!(Event::GameStateInfo.wire_tag(), 30, "set_state 发的状态事件 = 30");
        // 闸门判别值：从 `set_state` 的两个 cmp 立即数读出来（2 / 4）
        assert_eq!(GameState::WaitingForFunctions.index(), 2);
        assert_eq!(GameState::SynchronizingResults.index(), 4);

        let mut m = match_with("gw2");
        // 本回合士兵表（顺序 = `get_current_turn_soldiers()` 的返回顺序；故意不排序、含重复）
        let turn = [7u32, 3, 7, 9];

        // ① 两个闸门状态都整表替换
        for st in [GameState::WaitingForFunctions, GameState::SynchronizingResults] {
            let mut bits = ManagerBytes { pending_fire: vec![99, 98], ..Default::default() };
            assert!(m.refresh_pending_fire(&mut bits, st, &turn), "{st:?}");
            assert_eq!(bits.pending_fire, vec![7, 3, 7, 9], "{st:?}：整表替换 + 保序 + 不查重");
        }

        // ② 闸门之外的状态：一格不动（含 `EndingGame`=6 —— 它的那一段是胜负字节，不碰这张表）
        for st in [
            GameState::Connecting,
            GameState::Setup,
            GameState::CalculatingResults,
            GameState::ExecutingResults,
            GameState::EndingGame,
            GameState::Disconnected,
        ] {
            let mut bits = ManagerBytes { pending_fire: vec![99, 98], ..Default::default() };
            assert!(!m.refresh_pending_fire(&mut bits, st, &turn), "{st:?}");
            assert_eq!(bits.pending_fire, vec![99, 98], "{st:?}：闸门没过 ⇒ 表一格不动");
        }
        // 反面对照（R3.3）：同一份非空表 + 闸门外状态 ⇒ 仍是原值（删掉闸门这条必红）
        let mut bits = ManagerBytes { pending_fire: vec![1], ..Default::default() };
        assert!(!m.refresh_pending_fire(&mut bits, GameState::Setup, &[]));
        assert_eq!(bits.pending_fire, vec![1], "反面对照：闸门外不许被空表覆盖");

        // ③ 空表也照样替换成整表（替换不是"只在旧表非空时"）
        let mut bits = ManagerBytes::default();
        assert!(m.refresh_pending_fire(&mut bits, GameState::WaitingForFunctions, &turn));
        assert_eq!(bits.pending_fire, vec![7, 3, 7, 9]);

        // ④ 本回合没有士兵（例如单人局无兵）⇒ 表被替换成空，而不是保留旧值
        let mut bits = ManagerBytes { pending_fire: vec![5, 6], ..Default::default() };
        assert!(m.refresh_pending_fire(&mut bits, GameState::SynchronizingResults, &[]));
        assert!(bits.pending_fire.is_empty(), "整表替换 ⇒ 旧值必须消失");
    }

    /// `handle_function_points`（`0x4758b0` / arm64 `0x4abad4`）：**摘 owner，摘空发 38**。
    ///
    /// 期望值来源（逐条指到指令）：
    /// * `0x4abae8 mov x8,#0x25 + movk 0x8000,lsl#48` ⇒ 事件判别值 **37 `FunctionPoints`**；
    /// * `0x4abafc sub w9,w9,#3 / cmp w9,#2 / b.hs ret` ⇒ 状态 ∈ **{3 , 4}**
    ///   （`CalculatingResults` / `SynchronizingResults`，判别值来自 `GameState::index()`）；
    /// * `0x4abb78 add x8,x8,#0x1` + `0x4abb8c bl add_event` ⇒ 表空时发 **38 `FunctionsCalculated`**；
    /// * `0x4abb0c cbz x14`（len==0）**直接跳**到发 38 那一支 ⇒ **表本来空也发**；
    /// * `0x4abb24..0x4abb40` 线性扫 + 命中后压实 ⇒ 只摘**第一个**匹配元素。
    #[test]
    fn handle_function_points_removes_the_owner_and_announces_when_the_table_empties() {
        assert_eq!(Event::FunctionPoints.wire_tag(), 37);
        assert_eq!(Event::FunctionsCalculated.wire_tag(), 38);

        let mut m = match_with("gw2");
        // ① 闸门：状态 {3,4} 之外一个字都不改、一条都不发
        for st in [
            GameState::Connecting,
            GameState::Setup,
            GameState::WaitingForFunctions,
            GameState::ExecutingResults,
            GameState::EndingGame,
        ] {
            let mut bits = ManagerBytes { pending_fire: vec![5, 6], ..Default::default() };
            assert_eq!(m.handle_function_points(&mut bits, st, 5), None, "{st:?}");
            assert_eq!(bits.pending_fire, vec![5, 6], "{st:?}：闸门没过 ⇒ 表一格不动");
        }
        assert_eq!(m.outbox_len(), 0, "闸门没过 ⇒ 一条 38 都不发");

        // ② 状态 3：摘掉 owner 5，表里还剩 6 ⇒ 不发 38
        let mut bits = ManagerBytes { pending_fire: vec![5, 6], ..Default::default() };
        assert_eq!(m.handle_function_points(&mut bits, GameState::CalculatingResults, 5), None);
        assert_eq!(bits.pending_fire, vec![6], "只摘命中的，其余保持原序");
        assert_eq!(m.outbox_len(), 0);

        // ③ 状态 4：摘到表空 ⇒ 发一条 38（`0x4abb78` 的 +1）
        assert_eq!(
            m.handle_function_points(&mut bits, GameState::SynchronizingResults, 6),
            Some(Event::FunctionsCalculated)
        );
        assert!(bits.pending_fire.is_empty());
        assert_eq!(m.take_outbox(), vec![Event::FunctionsCalculated], "表空 ⇒ 恰好一条 38");

        // ④ 表**本来**就空（`0x4abb0c cbz` 直接跳发 38 那支）⇒ 也发
        let mut empty = ManagerBytes::default();
        assert_eq!(
            m.handle_function_points(&mut empty, GameState::CalculatingResults, 1234),
            Some(Event::FunctionsCalculated)
        );
        assert_eq!(m.take_outbox(), vec![Event::FunctionsCalculated]);

        // ⑤ 只摘**第一个**重复项（真值是线性扫第一个 + 压实，不是 retain 全摘）
        let mut dup = ManagerBytes { pending_fire: vec![7, 7, 8], ..Default::default() };
        assert_eq!(m.handle_function_points(&mut dup, GameState::CalculatingResults, 7), None);
        assert_eq!(dup.pending_fire, vec![7, 8], "重复项只摘第一个");

        // ⑥ 表非空但不含这个 owner ⇒ 表不动、也不发
        let mut other = ManagerBytes { pending_fire: vec![8], ..Default::default() };
        assert_eq!(m.handle_function_points(&mut other, GameState::CalculatingResults, 7), None);
        assert_eq!(other.pending_fire, vec![8]);
    }

    /// `report_fired_function`（arm64 `0x4ab5dc`）：**摘这个士兵，并且无条件广播一条 33**。
    ///
    /// 期望值来源（逐条指到指令）：
    /// * `0x4ab630 mov x9,#0x21 + movk 0x8000,lsl#48` ⇒ 判别值 **33 `FunctionFire`**；
    /// * `0x4ab638 str w1,[sp,#0x10]` ⇒ 载荷 = **入参里的士兵 id**；
    /// * `0x4ab5f0 cbz x12, 0x4ab624` ⇒ **表空也照样**发 33（所以 ④ 是无条件的、函数**不幂等**）；
    /// * 函数开头**没有** `ldrb [#0x120]` ⇒ **没有状态闸门**（对比 `request_fire_function` 的第一步）。
    #[test]
    fn report_fired_function_drops_one_soldier_and_always_announces() {
        assert_eq!(Event::FunctionFire.wire_tag(), 33);

        let mut m = match_with("gw2");
        // ① 命中：摘掉 + 发一条 33
        let mut bits = ManagerBytes { pending_fire: vec![1, 2], ..Default::default() };
        assert_eq!(m.report_fired_function(&mut bits, 1), vec![Event::FunctionFire]);
        assert_eq!(bits.pending_fire, vec![2]);
        assert_eq!(m.take_outbox(), vec![Event::FunctionFire]);

        // ② 不在表里：表不动，但 33 **照发**（`0x4ab5f0` 那条空/扫完分支直达 add_event）
        assert_eq!(m.report_fired_function(&mut bits, 9), vec![Event::FunctionFire]);
        assert_eq!(bits.pending_fire, vec![2], "不在表里 ⇒ 表一格不动");
        assert_eq!(m.take_outbox(), vec![Event::FunctionFire], "但 33 无条件发");

        // ③ 重复项：三向二进制均为 `Vec::retain(|&x| x != soldier_id)`，一次摘除全部重复项；
        //    但再次上报仍无条件发一条 33（不幂等）
        let mut dup = ManagerBytes { pending_fire: vec![4, 5, 4], ..Default::default() };
        let _ = m.report_fired_function(&mut dup, 4);
        assert_eq!(dup.pending_fire, vec![5], "Vec::retain 摘除全部匹配项并保序");
        let _ = m.report_fired_function(&mut dup, 4);
        assert_eq!(dup.pending_fire, vec![5]);
        assert_eq!(m.take_outbox().len(), 2, "两次调用 = 两条 33（不幂等）");

        // ④ 空表：表仍是空，33 照发
        let mut empty = ManagerBytes::default();
        assert_eq!(m.report_fired_function(&mut empty, 4), vec![Event::FunctionFire]);
        assert!(empty.pending_fire.is_empty());
        assert_eq!(m.take_outbox(), vec![Event::FunctionFire]);
    }

    /// `request_change_team`（`0x473e50`）：**玩家翻面 + 换队色 + 名下士兵跟着翻面**，
    /// 队字节 = 2（没分队）时**整条函数什么都不做**。
    ///
    /// 期望值来源（逐条指到指令）：
    /// * `0x473e5e cmp byte [rdi+0x120], 1` + `jne` ⇒ 只在 `GameState::Setup` 里换边；
    /// * `0x473eb7 cmp al,2` + `0x473eb9 je` ⇒ 查不到队（字节 2）直接收尾 ⇒ 一条事件都不发；
    /// * `0x473ecf xor al,1` + `and ebp,1` ⇒ 队字节 **0 ↔ 1 翻转**；
    /// * 事件顺序 = `add_to_team`(0x473ee8) → `add_team_color`(0x473f29) → 循环 `add_to_team`
    ///   (0x474002) ⇒ `24(玩家) → 61(玩家) → 24(士兵)×N`；
    /// * `0x473fb6` 收的 key 是 `&player_id`（`[rsp+0x2c] = r14d`）⇒ 只有**该玩家名下**的士兵。
    #[test]
    fn request_change_team_flips_the_player_colors_him_and_flips_his_soldiers() {
        use crate::graphwar_color_manager::{SeqRng, ColorRng};
        use crate::graphwar_team_manager::{GraphwarTeam, TeamTable};

        let mut soldiers = SoldierTable::new();
        soldiers.set_silent(1, 10); // 玩家 10 的兵
        soldiers.set_silent(2, 10);
        soldiers.set_silent(3, 11); // 玩家 11 的兵

        let mut teams = TeamTable::new();
        let _ = teams.add_to_team(10, GraphwarTeam::Team1); // 存进去的字节 = 0
        let _ = teams.add_to_team(11, GraphwarTeam::Team2); // = 1
        let mut colors = GraphwarColorManager::new();
        let mut rng = SeqRng::new(vec![0], vec![10, 20, 30]);
        let mut m = match_with("gw2");

        // ① 闸门：不是 Setup ⇒ 一格不改、一条不发、`from`/`to` 都是 None
        for st in [GameState::WaitingForFunctions, GameState::EndingGame] {
            let plan = m.request_change_team(st, &mut teams, &mut colors, &soldiers, 10, &mut rng);
            assert_eq!(plan, ChangeTeamPlan::default(), "{st:?}");
        }
        assert_eq!(teams.get_team(10), Some(GraphwarTeam::Team1), "闸门没过 ⇒ 队没变");

        // ② 正常路径：玩家 10 从 Team1(0) 翻到 Team2(1)，两名士兵跟着翻，别人不动
        let plan = m.request_change_team(
            GameState::Setup,
            &mut teams,
            &mut colors,
            &soldiers,
            10,
            &mut rng,
        );
        assert_eq!(plan.from, Some(GraphwarTeam::Team1));
        assert_eq!(plan.to, Some(GraphwarTeam::Team2));
        assert_eq!(plan.soldiers, vec![1, 2], "只有该玩家名下的士兵（升序 = 我方差异）");
        assert_eq!(
            plan.events,
            vec![Event::TeamInfo, Event::ColorInfo, Event::TeamInfo, Event::TeamInfo],
            "顺序 = 24(玩家) → 61(玩家) → 24(士兵)×2"
        );
        assert_eq!(m.take_outbox(), plan.events.clone(), "真的进了发件箱");
        assert_eq!(teams.get_team(10), Some(GraphwarTeam::Team2));
        assert_eq!(teams.get_team(1), Some(GraphwarTeam::Team2));
        assert_eq!(teams.get_team(2), Some(GraphwarTeam::Team2));
        assert_eq!(teams.get_team(3), None, "别人名下的士兵一格都不许动");
        assert_eq!(teams.get_team(11), Some(GraphwarTeam::Team2), "别的玩家本人也不动");

        // ③ 反面对照：再换一次 ⇒ 翻转回 Team1（`xor al,1` 是自反的）
        let plan = m.request_change_team(
            GameState::Setup,
            &mut teams,
            &mut colors,
            &soldiers,
            10,
            &mut rng,
        );
        assert_eq!(plan.from, Some(GraphwarTeam::Team2));
        assert_eq!(plan.to, Some(GraphwarTeam::Team1));
        assert_eq!(teams.get_team(10), Some(GraphwarTeam::Team1));
        assert_eq!(teams.get_team(1), Some(GraphwarTeam::Team1));

        // ④ 队字节 = 2（没分队 / 查不到）⇒ 什么都不做（`cmp al,2 / je`）
        let n = m.outbox_len();
        let plan = m.request_change_team(
            GameState::Setup,
            &mut teams,
            &mut colors,
            &soldiers,
            999,
            &mut rng,
        );
        assert_eq!(plan, ChangeTeamPlan::default());
        assert_eq!(m.outbox_len(), n, "一条事件都不发");
        assert_eq!(teams.get_team(999), None, "也不许顺手把 999 写进表");
    }

    /// 换档表本身钉死（`0x02010003` / `0x0504030201` 两个立即数的**逐字节展开**）。
    ///
    /// 这条是 §139 表里"立即数 ⇒ 表"的独立复算：即使函数的调用形态变了，
    /// 表错了这条也会红。
    #[test]
    fn the_two_change_tables_are_the_little_endian_bytes_of_the_two_immediates() {
        // 0x0201_0003 的 LE 字节 = [0x03, 0x00, 0x01, 0x02]
        let axis_bytes: Vec<u8> = AXIS_MODE_CHANGE.iter().map(|m| *m as u8).collect();
        assert_eq!(axis_bytes, 0x0201_0003u32.to_le_bytes().to_vec());
        // 0x05_0403_0201 的 LE 字节 = [0x01, 0x02, 0x03, 0x04, 0x05, 0x00]
        // （立即数只有 5 个非 0 字节 ⇒ 第 6 次 `shr` 读到的是 0 = Timer30s）
        let time_bytes: Vec<u8> = TIME_MODE_CHANGE.iter().map(|m| *m as u8).collect();
        assert_eq!(time_bytes, 0x0504_0302_01u64.to_le_bytes()[..6].to_vec());
    }
}

/// T111 落码的 4 条 F3 边界函数的单测。
///
/// **期望值来源**（每条都写在断言旁）：全部是反汇编里的立即数 / 表偏移 / 分支形状，
/// 没有一条来自我方输出（`fixtures/f3_boundary_plan.txt` §1 第 4 条）。
#[cfg(test)]
mod f3_boundary_tests {
    use super::*;
    use crate::server::RoomState;

    fn room() -> RoomState {
        RoomState {
            room_name: "gw2".into(),
            game_state: "Setup".into(),
            axis_mode: "XY".into(),
            function_mode: "NormalFunction".into(),
            turn_mode: "SequentialTurns".into(),
            time_mode: "Timer1m".into(),
        }
    }

    fn match_new() -> Match {
        Match::new(room(), vec![], vec![], (0, 0))
    }

    /// `remove_all_players`（`0x4737a0`）：玩家表里每人**一条** `EntityRemoved`。
    ///
    /// 期望值来源：
    /// * tag word `0x800000000000000e`（`0x473864 add rbp,0xf`，rbp = `0x7fffffffffffffff`）⇒ `14` = `EntityRemoved`；
    /// * `0x473870` 起是**循环**（`0x4738e2 cmp rbx,r12 / jne 0x473870`，步长 4 = `u32`）⇒ 每个玩家一条，不是只一条。
    #[test]
    fn remove_all_players_emits_one_entity_removed_per_player() {
        let mut m = match_new();
        let mut pm = GraphwarPlayerManager::new();
        pm.add_player(10, 100);
        pm.add_player(20, 50);
        pm.add_player(30, 200);
        let _ = pm.take_outbox();

        let mut bits = ManagerBytes::default();
        let out = m.remove_all_players(&mut bits, &pm);
        // 3 个玩家 ⇒ 3 条（循环形状），且判别值都是 14
        assert_eq!(out, vec![Event::EntityRemoved; 3]);
        assert_eq!(m.take_outbox(), vec![Event::EntityRemoved; 3]);
        // `+0x90` 那张 `Vec<u32>` 也推进了 3 条（`0x473879..0x4738a4` 的 push）
        let mut ids = bits.removed_entities.clone();
        ids.sort_unstable();
        assert_eq!(ids, vec![10, 20, 30]);
        assert_eq!(bits.removed_entities.len(), 3);

        // 空表 ⇒ 收集长度 0 ⇒ `0x473857 je 0x4738e7` 跳过整段循环（一条都不发）
        let mut m2 = match_new();
        let mut b2 = ManagerBytes::default();
        let empty = GraphwarPlayerManager::new();
        assert!(m2.remove_all_players(&mut b2, &empty).is_empty());
        assert!(b2.removed_entities.is_empty());
    }

    /// `remove_soldier_from_player`（`0x476830`）：**只播最后一条**，且收集为空时一条不发。
    ///
    /// 期望值来源：
    /// * `0x4768e3 ebp = [r14 + rax*4 - 4]` ⇒ 取**末**元素（不是第一个、不是全部）；
    /// * `0x4768d9 test rax,rax / je 0x476958` ⇒ 收集长度 0 时整段跳过；
    /// * `0x476948` 只有**一处** `add_event`（`call [slot 0x9bac80]`），中间无循环
    ///   （`0x4768d0`–`0x476953` 是直线代码）⇒ 报文条数 ≤ 1。
    #[test]
    fn remove_soldier_from_player_emits_only_the_last_owned_soldier() {
        let mut m = match_new();
        let mut bits = ManagerBytes::default();
        let mut st = SoldierTable::new();
        st.add_soldier(10, 7);
        st.add_soldier(20, 7);
        st.add_soldier(30, 8);

        // 玩家 7 有两个兵（10、20）⇒ 只播**最后**一个（我方升序 ⇒ 20）
        assert_eq!(m.remove_soldier_from_player(&mut bits, &st, 7), vec![Event::EntityRemoved]);
        assert_eq!(bits.removed_entities, vec![20]);
        assert_eq!(m.take_outbox(), vec![Event::EntityRemoved]);

        // 玩家 8 只有一个兵 ⇒ 就是它
        assert_eq!(m.remove_soldier_from_player(&mut bits, &st, 8), vec![Event::EntityRemoved]);
        assert_eq!(bits.removed_entities, vec![20, 30]);
        assert_eq!(m.take_outbox(), vec![Event::EntityRemoved], "清空发件箱再验下一条");

        // 玩家 9 一个兵都没有 ⇒ 空了：一条不发、`+0x90` 也不推进（`0x4768d9 je`）
        assert!(m.remove_soldier_from_player(&mut bits, &st, 9).is_empty());
        assert_eq!(bits.removed_entities, vec![20, 30]);
        assert!(m.take_outbox().is_empty());
    }

    /// `set_player_num_soldiers`（`0x476320`）：闸门是**状态 1 = Setup**，两个方向都要对。
    ///
    /// 期望值来源：`0x47632e cmpb $0x1,[rdi+0x120] / jne 0x476453` ⇒ 非 Setup 直接 ret；
    /// `0x4763fb cmp r12,r15 / jae` + `0x476403 r13 = want - have` ⇒ 加的次数 = `want − have`；
    /// `0x476421 sub r12,r15 / jbe` ⇒ 删的次数 = `have − want`。
    #[test]
    fn set_player_num_soldiers_is_setup_gated_and_counts_both_directions() {
        let mut m = match_new();
        let mut bits = ManagerBytes::default();
        let mut st = SoldierTable::new();
        st.add_soldier(10, 7);
        st.add_soldier(20, 7);

        // 想要 5、现有 2 ⇒ 加 3、删 0、一条报文都不发
        let plan = m.set_player_num_soldiers(&mut bits, GameState::Setup, &st, 7, 5);
        assert_eq!((plan.have, plan.add, plan.remove), (2, 3, 0));
        assert!(plan.events.is_empty());
        assert!(m.take_outbox().is_empty());

        // 想要 1、现有 2 ⇒ 加 0、删 1（这一次真的删，发 1 条 EntityRemoved）
        let plan = m.set_player_num_soldiers(&mut bits, GameState::Setup, &st, 7, 1);
        assert_eq!((plan.have, plan.add, plan.remove), (2, 0, 1));
        assert_eq!(plan.events, vec![Event::EntityRemoved]);
        assert_eq!(bits.removed_entities, vec![20]);

        assert_eq!(m.take_outbox(), vec![Event::EntityRemoved], "清空发件箱再验闸门");
        // 想要 = 现有 ⇒ 两条循环都跳过
        let plan = m.set_player_num_soldiers(&mut bits, GameState::Setup, &st, 7, 2);
        assert_eq!((plan.have, plan.add, plan.remove), (2, 0, 0));

        // 闸门：只要不是 Setup，一律什么都不做（原版 `jne 0x476453` 直接 ret）
        for st_state in [
            GameState::Connecting,
            GameState::WaitingForFunctions,
            GameState::CalculatingResults,
            GameState::SynchronizingResults,
            GameState::ExecutingResults,
            GameState::EndingGame,
            GameState::Disconnected,
        ] {
            let plan = m.set_player_num_soldiers(&mut bits, st_state, &st, 7, 9);
            assert_eq!(plan, SoldierCountPlan::default(), "{st_state:?}");
        }
        assert!(m.take_outbox().is_empty(), "闸门没过 ⇒ 一条报文都不该有");
    }

    /// `request_remove_player`（`0x475590`）：tag 72 只在"找到 ∧ 不是 leader"时发，
    /// tag 14 **无条件**发。
    ///
    /// 期望值来源：
    /// * `0x475764 test dl,cl / je 0x4757a8` ⇒ 72 是**条件**发的（dl = 找到，cl = conn ≠ min）；
    /// * `0x47572c cmovb` 扫的是**最小值** ⇒ leader = 连接 id 最小者；
    /// * `0x47578f lea rax,[r12+0x49]` ⇒ 72（`0x7fffffffffffffff + 0x49 = 0x8000000000000048`）；
    /// * `0x475786/0x47578a` 载荷 = **两个 u32**（`+0x18`/`+0x1c`），顺序 = (自己的 conn, 最小的 conn)；
    /// * `0x4757f8 add r12,0xf` ⇒ 14 且这条在 `0x4757a8` 之后**无条件**执行。
    #[test]
    fn request_remove_player_bans_only_non_leaders_and_always_announces() {
        let mut m = match_new();
        let mut bits = ManagerBytes::default();
        let mut pm = GraphwarPlayerManager::new();
        pm.add_player(1, 100);
        pm.add_player(2, 50); // ← 连接 id 最小 ⇒ leader
        pm.add_player(3, 200);
        let _ = pm.take_outbox();

        // 玩家 1（conn 100，leader 是 50）⇒ 发 72 再从发 14
        let r = m.request_remove_player(&mut bits, GameState::Setup, &pm, 1);
        assert_eq!(r.ban, Some((100, 50)));
        assert_eq!(r.events, vec![Event::BanConnectionRequest, Event::EntityRemoved]);
        assert_eq!(bits.removed_entities, vec![1]);

        // 玩家 2 自己就是 leader（conn = min）⇒ **不发** 72，但仍发 14
        let r = m.request_remove_player(&mut bits, GameState::Setup, &pm, 2);
        assert_eq!(r.ban, None);
        assert_eq!(r.events, vec![Event::EntityRemoved]);
        assert_eq!(bits.removed_entities, vec![1, 2]);

        // 表里没有这个玩家 ⇒ 不发 72，仍发 14（`0x4757a8` 在条件块之后）
        let r = m.request_remove_player(&mut bits, GameState::Setup, &pm, 99);
        assert_eq!(r.ban, None);
        assert_eq!(r.events, vec![Event::EntityRemoved]);
        assert_eq!(bits.removed_entities, vec![1, 2, 99]);

        // 空表 ⇒ 跳过 ③④（`0x4755f7 je 0x47569e`），但 ⑤⑥ 照做
        let empty = GraphwarPlayerManager::new();
        let r = m.request_remove_player(&mut bits, GameState::Setup, &empty, 5);
        assert_eq!(r.ban, None);
        assert_eq!(r.events, vec![Event::EntityRemoved]);
        assert_eq!(bits.removed_entities, vec![1, 2, 99, 5]);

        // 闸门（`0x47559e cmpb $0x1`）：非 Setup ⇒ 一条都不发、表也不推进
        let mut m2 = match_new();
        let mut b2 = ManagerBytes::default();
        let r = m2.request_remove_player(&mut b2, GameState::WaitingForFunctions, &pm, 1);
        assert_eq!(r, RemovePlayerRequest::default());
        assert!(b2.removed_entities.is_empty());
        assert!(m2.take_outbox().is_empty());
    }

    /// `handle_new_connection_event`（`0x477140`）的三条分支 + 10 人闸门。
    ///
    /// 期望值来源**全部是反汇编**，不是我方输出：
    /// * `0x477283 lea rax,[r15+0x1e]`（r15 = `0x8000000000000000`）⇒ tag `0x1e` = 30 `GameStateInfo`；
    /// * `0x4772d0 add r15,0x1d` ⇒ tag `0x1d` = 29 `GameNameInfo`；
    /// * `0x4771a6 add r15,6` ⇒ tag `6` = `ConnectionRemoved`；
    /// * `0x477253 cmp rcx,0xa / jae` ⇒ **`>= 10` 才跳过**，所以 9 人必须要发。
    fn player_manager_with(n: u32) -> GraphwarPlayerManager {
        let mut pm = GraphwarPlayerManager::new();
        for i in 0..n {
            pm.add_player(i, i);
        }
        assert_eq!(pm.len(), n as usize, "`+0x30` items 的对应物");
        pm
    }

    /// 分支 ③：`Setup` ∧ 未锁 ∧ 不满 10 人 ⇒ 两条报文（先 30 后 29）+ 记账。
    #[test]
    fn new_connection_in_setup_unlocked_replays_state_then_name_then_books_it() {
        let mut m = match_new();
        let mut bits = ManagerBytes::default();
        let pm = player_manager_with(3);
        let r = m.handle_new_connection_event(&mut bits, GameState::Setup, &pm, 7);
        // 顺序：③-a `GameStateInfo` → ③-c `GameNameInfo` → ③-d push（`0x47727e`/`0x4772e1`/`0x477304`）
        assert_eq!(r, vec![Event::GameStateInfo, Event::GameNameInfo]);
        assert_eq!(m.take_outbox(), vec![Event::GameStateInfo, Event::GameNameInfo]);
        // ③-d：记账表 data+0x18 基，推的是事件载荷那个 u32
        assert_eq!(bits.players, vec![7]);
    }

    /// 闸门 ④：`Setup` ∧ **已锁** ⇒ 分支 ①（`0x47717f`）= 踢掉，两条报文一条都不发。
    #[test]
    fn new_connection_in_setup_locked_is_rejected() {
        let mut m = match_new();
        let mut bits = ManagerBytes {
            lock: true,
            ..Default::default()
        };
        let pm = player_manager_with(0);
        let r = m.handle_new_connection_event(&mut bits, GameState::Setup, &pm, 9);
        assert_eq!(r, vec![Event::ConnectionRemoved]);
        assert_eq!(m.take_outbox(), vec![Event::ConnectionRemoved]);
        assert!(bits.players.is_empty(), "被拒绝的连接不记账");
    }

    /// 闸门 ③：**非 `Setup`** ⇒ 分支 ②（`0x4771bc`），与分支 ① 逐字节同形 ⇒ 同样只有一条 tag 6。
    #[test]
    fn new_connection_outside_setup_is_rejected_on_every_other_state() {
        for st in [
            GameState::Connecting,
            GameState::WaitingForFunctions,
            GameState::CalculatingResults,
            GameState::SynchronizingResults,
            GameState::ExecutingResults,
            GameState::EndingGame,
            GameState::Disconnected,
        ] {
            let mut m = match_new();
            let mut bits = ManagerBytes::default();
            let pm = player_manager_with(0);
            let r = m.handle_new_connection_event(&mut bits, st, &pm, 1);
            assert_eq!(r, vec![Event::ConnectionRemoved], "state = {st:?}");
            assert!(bits.players.is_empty(), "state = {st:?}");
        }
    }

    /// `0x477253 cmp rcx,0xa / jae 0x477314` ⇒ **满 10 人一条报文都不发**（连踢都不踢），
    /// 而 9 人照发。这条同时是"10"这个常量的边界证据。
    #[test]
    fn new_connection_ten_player_cap_is_exclusive() {
        let mut m = match_new();
        let mut bits = ManagerBytes::default();
        let pm9 = player_manager_with(9);
        let r = m.handle_new_connection_event(&mut bits, GameState::Setup, &pm9, 2);
        assert_eq!(r, vec![Event::GameStateInfo, Event::GameNameInfo], "9 人 < 10 ⇒ 仍接纳");
        assert_eq!(bits.players, vec![2]);

        let mut m2 = match_new();
        let mut bits2 = ManagerBytes::default();
        let pm10 = player_manager_with(10);
        let r2 = m2.handle_new_connection_event(&mut bits2, GameState::Setup, &pm10, 3);
        assert!(r2.is_empty(), "满 10 人 ⇒ 无事件（team_manager 的 D 行同口径）");
        assert!(m2.take_outbox().is_empty());
        assert!(bits2.players.is_empty());
    }

    /// `handle_connection_removed_event`（`0x477540`）的四条语义一次验完。
    ///
    /// 期望值来源**全部是反汇编**：
    /// * `0x4777a1 mov qword [rsp+0x50],0x800000000000000e` ⇒ tag 14 `EntityRemoved`，
    ///   载荷 `+0x08` = player_id（`0x477797 mov dword [rsp+0x58],r13d`）；
    /// * `0x477943 add r15,0x4a`（r15 = `0x7fffffffffffffff`）⇒ tag `0x49` = 73 `ClearBansRequest`；
    /// * `0x477918 call 0x472470` ⇒ 触发结算（`settle`）；
    /// * `0x4775a1..477603` 的 `cmovb` 求的是**全表 connection_id 的最小值**，
    ///   而 `0x477663 cmp r8d,ebp / sete` 判"本条事件 id 是不是那个最小值"。
    #[test]
    fn connection_removed_emits_entity_removed_per_player_and_clear_bans_for_the_min_connection() {
        let mut m = match_new();
        // player 1,2 → conn 7（最小）；player 3 → conn 9
        let mut pm = GraphwarPlayerManager::new();
        pm.add_player(1, 7);
        pm.add_player(2, 7);
        pm.add_player(3, 9);
        let mut bits = ManagerBytes {
            players: vec![7, 9],
            sync_waiting: vec![7, 9],
            ..Default::default()
        };
        let plan = m.handle_connection_removed_event(&mut bits, &pm, 7);
        // ① 每个属于 conn 7 的玩家一条 EntityRemoved；⑩ 断的是最小连接且房里还有人 ⇒ 73
        assert_eq!(
            plan.events,
            vec![Event::EntityRemoved, Event::EntityRemoved, Event::ClearBansRequest]
        );
        assert_eq!(m.take_outbox(), plan.events, "发件箱与返回同一份");
        // ② 记进 removed_entities（data+0x90 基）
        assert_eq!(bits.removed_entities, vec![1, 2]);
        // ③ 两张 Vec 都摘掉 conn 7
        assert_eq!(bits.players, vec![9]);
        assert_eq!(bits.sync_waiting, vec![9]);
        // ④ 同步表还剩一个 ⇒ 还不结算
        assert!(!plan.settle);

        // 再把 conn 9 摘掉 ⇒ 同步表空 ⇒ settle
        let plan2 = m.handle_connection_removed_event(&mut bits, &pm, 9);
        // player 3 属于 conn 9；但 conn 9 **不是**最小连接（7 < 9）⇒ 不发 73
        assert_eq!(plan2.events, vec![Event::EntityRemoved]);
        assert_eq!(bits.removed_entities, vec![1, 2, 3]);
        assert!(bits.sync_waiting.is_empty());
        assert!(plan2.settle, "`0x477918 call 0x472470`：同步表摘空 ⇒ 触发结算");
    }

    /// ⑩ 的反面：**空玩家表**时 `has_players = false` ⇒ 一条 `ClearBansRequest` 都不发
    /// （`0x47765c test rdx,rdx / setne` 那个 `r15b`），也不会有 `EntityRemoved`。
    #[test]
    fn connection_removed_with_empty_player_table_is_silent() {
        let mut m = match_new();
        let pm = GraphwarPlayerManager::new();
        let mut bits = ManagerBytes {
            players: vec![4],
            sync_waiting: vec![],
            ..Default::default()
        };
        let plan = m.handle_connection_removed_event(&mut bits, &pm, 4);
        assert!(plan.events.is_empty(), "没有玩家 ⇒ 没有 EntityRemoved，也没有 73");
        assert!(bits.players.is_empty());
        // 同步表本来就是空的 ⇒ 仍然算"摘空"
        assert!(plan.settle);
    }

    /// `setup_and_start_game`（`0x474490`）：**"两队都有人 + 待移除表为空"才开局**。
    ///
    /// 期望值来源全是反汇编：
    /// * `0x4745d0 test al,al / je 0x474550` ⇒ `get_team` 返回 `Team1`（判别值 0）置 `[rsp+0x14]`；
    /// * `0x4745e4 mov [rsp+0x10],1` ⇒ 返回 `Team2`（判别值 1）置另一个标志；
    /// * `0x4745dc cmp eax,2 / je` ⇒ `2` 是 `Option` 的 None 哨兵（`0x3c2182 mov r14b,2`），不置任何标志；
    /// * `0x47476a and al,[rsp+0x10] / test al,1 / jne` ⇒ 两个标志**同时**成立才继续；
    /// * `0x474797 cmp qword [rax+0xa0],0 / jne 返回` ⇒ `removed_entities` 必须为空。
    #[test]
    fn setup_and_start_game_needs_both_teams_and_an_empty_removal_table() {
        // 队伍表：1,2 → Team1；3 → Team2
        let mut teams = TeamTable::new();
        teams.add_to_team(1, GraphwarTeam::Team1);
        teams.add_to_team(2, GraphwarTeam::Team1);
        teams.add_to_team(3, GraphwarTeam::Team2);
        let m = match_new();
        let bits = ManagerBytes::default();

        // 士兵表同时含两队 ⇒ 开局
        assert!(m.setup_and_start_game(&bits, &teams, &[1, 3], &[]));
        // 只有士兵是 Team1、靶子补上 Team2 ⇒ 仍然开局（靶子表那一遍就是替靶子判 Team2）
        assert!(m.setup_and_start_game(&bits, &teams, &[1, 2], &[3]));
        // 只有一方有实体 ⇒ 不开局
        assert!(!m.setup_and_start_game(&bits, &teams, &[1, 2], &[]));
        assert!(!m.setup_and_start_game(&bits, &teams, &[3], &[3]));
        // 空表 ⇒ 不开局
        assert!(!m.setup_and_start_game(&bits, &teams, &[], &[]));
        // 不在任何队的 id（`get_team` 给 None）不满足任何一半
        assert!(!m.setup_and_start_game(&bits, &teams, &[1, 2, 99], &[]));

        // ⑤ 的 `data+0xa0` 闸门：两队都齐，但待移除表非空 ⇒ 仍然不开局
        let mut bits2 = ManagerBytes::default();
        bits2.removed_entities.push(42);
        assert!(!m.setup_and_start_game(&bits2, &teams, &[1, 3], &[]));
    }

    /// 三个 manager 任何一台不在容器里 ⇒ 原版走 `Option::unwrap` 的 panic 臂
    /// （`0x4748ea` / `0x4748f7` / `0x474906`）。我方这条**不落 panic**：
    /// 由调用方保证三台都在（`coverage_matrix` 的 22 槽登记里它们都是每局必有），
    /// 这里只留一条"缺口 = 0"的显式断言，防后来人把它写成"缺了就当空表"。
    #[test]
    fn setup_and_start_game_precondition_three_managers_must_exist() {
        let m = match_new();
        let teams = TeamTable::new();
        let bits = ManagerBytes::default();
        // 空队伍表 ⇒ 必然不开局（等价于三台里任何一台做成"空表"时的可观测后果）
        assert!(!m.setup_and_start_game(&bits, &teams, &[], &[]));
    }
}
