//! GraphwarGameStateManager 负责房间阶段、回合、同步确认和结算。
//!
//! 〔观测〕Linux `0x477bc0` 构造 296 字节实例，模块表第 7 项保存强引用。
//! 数据 +208 是弱自引用，+216 是共享队列，+224 是容器弱引用。订阅使用
//! [`WeakCaller`]，由 [`GraphwarEventHandler`] 持有。地址和派发名见 [`SUBSCRIBED_EVENTS`]。
//!
//! | tag | 订阅点 | 回调入口 | 行为 |
//! |---|---|---|---|
//! | 0 | `0x477c92` | `0x470840` | 取出到点的回调，检查超时开火、返回准备室 |
//! | 5 | `0x477ce8` | `0x477140` | 准备中且未锁时按玩家数接纳，已满 10 人则静默。其余状态或已锁时排入 6 |
//! | 14 | `0x477d3e` | `0x476a20` | 清理待移除实体，按士兵表、坐标及生命状态发 44，检查自动开火 |
//! | 6 | `0x477d94` | `0x477540` | 移除连接，按阶段决定是否结算，原最小连接离开时请求清理封禁 |
//! | 37 | `0x477dea` | `0x4758b0` | 从待开火表移除该 owner 的所有项，表空发 38 |
//! | 51 | `0x477e40` | `0x4741a0` | 按皮肤名更新所属士兵的死亡特效 |
//! | 71 | `0x477e96` | `0x473d00` | 统计 `-skip`，全员同意后检查开局条件 |
//!
//! 〔逐位〕`tools/state_callbacks_oracle.py` 复跑两个角色、七个入口和状态写入。
//! `tools/room_cycle_oracle.py` 从上行请求一直跑到换人或回大厅，保存逐次事件、
//! 坐标点列摘要和主网格摘要。哈希表迭代顺序和摘要覆盖范围见 `docs/06-verification.md`。
//! 离线 [`crate::game::OfflineMatch`] 的计数工具单独位于 `_scaffold/offline_events.rs`。

use crate::events::Event;
#[cfg(test)]
use crate::game::Match;
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::{GraphwarEventQueue, QueuedEvent};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::weak_caller::WeakCaller;
use std::cell::RefCell;
use std::rc::{Rc, Weak};
use crate::graphwar_color_manager::{ColorInfo, ColorRng, GraphwarColorManager};
use crate::graphwar_effect_manager::{EffectInfo, EffectType, GraphwarEffectManager};
use crate::graphwar_entity_effect_manager::{
    EntityEffectInfo, GraphwarEntityEffectManager, BOT_SKIN_PREFIX,
};
use crate::graphwar_function_manager::GraphwarFunctionManager;
use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
use crate::graphwar_life_manager::{is_alive_byte, LifeState};
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_shot_calculator::{GraphwarShotCalculator, ShotConfig};
use std::sync::{Arc, Mutex};
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::{GraphwarTeam, TeamEvent, TeamTable};
use crate::graphwar_turn_manager::{GraphwarTurnData, TurnManager, TurnMode, TurnHolder};
use crate::turnstate::GameState;
use std::collections::HashMap;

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

/// GSM +48 原样保留计算器的 32 字节枚举。0x472470 只对其中三个变体产生事件。
pub use crate::graphwar_shot_calculator::GraphwarShotResult as ShotResult;

/// 0x4708b6 每项 16 字节，0x47091f 通过虚表 +0x20 传入 &mut Self。
/// 0x959350 的实例零捕获，入口 0x4759f0。FnMut 是据调用槽推断的约束。
pub type TickTrigger = Box<dyn FnMut(&mut GraphwarGameStateManager)>;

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

pub use crate::_scaffold::offline_events::GsmEvents;

/// 〔观测〕Linux 0x477bc0、0x522b50。偏移相对 Rc 盒的 +0x18。
#[repr(C)]
pub struct GraphwarGameStateManager {
    pub game_name: String,
    /// 数据 `+0x18` 上的连接号表。0x477304 接纳时写入，0x470eb0 同步时克隆。
    ///
    /// 依据 `handle_chat_message` (`0x473dbf`–`0x473df6`)：遍历它，逐个查"是否已在
    /// `skip_votes` 里"，**全都在**才往下走（= 所有人都同意跳过）。
    pub players: Vec<u32>,
    /// `fire_functions` 产出的待执行结算项列表（原版 `GraphwarGameStateManager` 实例内 Vec 字段），
    /// 在 `execute_results_on_container` 中被逐条取出并消费。
    pub shot_results: Vec<ShotResult>,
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
    /// 断线分支（`观测`）：`handle_connection_removed_event`（`0x477540`）末尾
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
    /// 〔逐位〕双人房中连接 11、12 对应玩家 70、73。0x470eb0 写入 [11,12]，
    /// 0x3dee00 处理来自 11 的两次确认后均剩 [12]，12 确认才进入执行阶段。
    pub sync_waiting: Vec<u32>,
    /// 数据 **`+0x80`**（data ptr）/ **`+0x88`**（len）的一条 `Vec<u32>`：**敲过 `-skip` 的 entity id**。
    ///
    /// 依据 `handle_chat_message` (`0x473d4d`–`0x473daf`)：先在表里线性找 `entity_id`
    /// （4 字节步长），找不到就 `push`（`0x473daf mov %rbx,0x88(%rdi)` 写回长度）。
    /// 容量那一格在 `+0x78`（`0x473d89 cmp %rbx,0x78(%rdi)`）。
    pub skip_votes: Vec<u32>,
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
    /// 原版 `GraphwarGameStateManager` 断开连接原因（`Option<String>`，由 `set_disconnect_reason`
    /// 与下行 `ConnectionRemoved` 臂写入，由 `get_disconnect_reason` 读取）。
    pub disconnection_reason: Option<String>,
    /// `EndingGame` 进入后排定的自动返回 `Setup` 截止 tick（数据偏移 192..200）。
    ///
    /// 由 `queue_end_turn_trigger` 闭包在进入 `EndingGame` 时设为 `Some(current_tick + 300)`；
    /// `handle_tick` 第 ③ 段在服务端侧判 `now_tick > target` 时清为 `None` 并回 `Setup`。
    pub return_to_setup_tick: Option<u32>,
    pub turn_limit: Option<u32>,
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    pub pending_tick_triggers: HashMap<u32, Vec<TickTrigger>>,
    pub turn_count: u32,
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
    /// 靶子部分命中回合末全复原标志（数据偏移 285 / RcInner 偏移 309，C-04 三平台裁决）。
    ///
    /// 构造默认 `false`；仅第 6 / 8 / 10 / 13 / 17 关由对应 `setup_level_*` 置为 `true`。
    pub reset_targets_on_partial_hit: bool,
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
    pub state: GameState,
}

const _: () = {
    use std::mem::{size_of, offset_of};
    type G = GraphwarGameStateManager;
    assert!(size_of::<G>() == 296);
    assert!(size_of::<ShotResult>() == 32);
    assert!(size_of::<TickTrigger>() == 16);
    assert!(size_of::<(u32, Vec<TickTrigger>)>() == 32);
    assert!(offset_of!(G, game_name) == 0);
    assert!(offset_of!(G, players) == 24);
    assert!(offset_of!(G, shot_results) == 48);
    assert!(offset_of!(G, pending_fire) == 72);
    assert!(offset_of!(G, sync_waiting) == 96);
    assert!(offset_of!(G, skip_votes) == 120);
    assert!(offset_of!(G, removed_entities) == 144);
    assert!(offset_of!(G, disconnection_reason) == 168);
    assert!(offset_of!(G, return_to_setup_tick) == 192);
    assert!(offset_of!(G, turn_limit) == 200);
    assert!(offset_of!(G, self_weak) == 208);
    assert!(offset_of!(G, event_queue) == 216);
    assert!(offset_of!(G, container) == 224);
    assert!(offset_of!(G, pending_tick_triggers) == 232);
    assert!(offset_of!(G, turn_count) == 280);
    assert!(offset_of!(G, is_server) == 284);
    assert!(offset_of!(G, reset_targets_on_partial_hit) == 285);
    assert!(offset_of!(G, lock) == 286);
    assert!(offset_of!(G, winner) == 287);
    assert!(offset_of!(G, state) == 288);
};

impl Default for GraphwarGameStateManager {
    /// 供独立探针使用。实际装配由 new 创建自弱引用并安装订阅。
    fn default() -> Self {
        Self::initial(Rc::default(), Weak::new(), Weak::new(), false)
    }
}

impl GraphwarGameStateManager {
    fn initial(
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
        self_weak: Weak<RefCell<Self>>,
        is_server: bool,
    ) -> Self {
        Self {
            game_name: "Graphwar Game".to_owned(),
            players: Vec::new(),
            shot_results: Vec::new(),
            pending_fire: Vec::new(),
            sync_waiting: Vec::new(),
            skip_votes: Vec::new(),
            removed_entities: Vec::new(),
            disconnection_reason: None,
            return_to_setup_tick: None,
            turn_limit: None,
            self_weak,
            event_queue,
            container,
            pending_tick_triggers: HashMap::new(),
            turn_count: 0,
            is_server,
            reset_targets_on_partial_hit: false,
            lock: false,
            winner: 3,
            state: if is_server {
                GameState::Setup
            } else {
                GameState::Connecting
            },
        }
    }

    /// Linux 0x477bc0，前七个注册点和按 id 排列的虚表见 game_client_truth。
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
        is_server: bool,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self::initial(
                event_queue,
                container,
                weak.clone(),
                is_server,
            ))
        });
        for sub in SUBSCRIBED_EVENTS {
            let caller = WeakCaller::new(Rc::downgrade(&manager));
            assert!(handler.subscribe_to_payload(sub.name, move |event| {
                caller.clone().call(Self::receive, event);
            }));
        }
        let state = manager.borrow().state;
        manager.borrow_mut().set_state(state);
        manager
    }

    fn receive(&mut self, event: &QueuedEvent) {
        match event {
            &QueuedEvent::TickEvent { current_tick } => self.handle_tick(current_tick),
            &QueuedEvent::NewConnection { connection_id } => {
                let players = self.get_module::<GraphwarPlayerManager>();
                self.handle_new_connection_event(self.state, &players.borrow(), connection_id);
            }
            &QueuedEvent::EntityRemoved { entity_id } => {
                let outcome = self.handle_entity_removed_event(
                    self.state,
                    &self.get_module::<SoldierTable>().borrow(),
                    &self.get_module::<LifeState>().borrow(),
                    &self.get_module::<GraphwarPlanePosManager>().borrow(),
                    &mut self.get_module::<GraphwarEffectManager>().borrow_mut(),
                    self.current_tick(),
                    entity_id,
                );
                if outcome.auto_fire {
                    self.fire_functions();
                }
            }
            &QueuedEvent::ConnectionRemoved { connection_id, .. } => {
                self.handle_connection_removed_event(
                    &self.get_module::<GraphwarPlayerManager>().borrow(),
                    connection_id,
                );
            }
            &QueuedEvent::FunctionPoints { owner_id, .. } => {
                self.handle_function_points(self.state, owner_id);
            }
            QueuedEvent::SkinGraphicsInfo {
                entity_id,
                graphics_str,
            } => {
                self.handle_graphics_info(
                    &self.get_module::<SoldierTable>().borrow(),
                    &mut self
                        .get_module::<GraphwarEntityEffectManager>()
                        .borrow_mut(),
                    *entity_id,
                    graphics_str,
                );
            }
            QueuedEvent::ChatMessage { entity_id, message } => {
                let vote =
                    self.handle_chat_message(self.state, self.is_server, *entity_id, message);
                if vote == SkipVote::AllVoted {
                    use crate::_scaffold::rng::{ChaCha12, seed_from_os};
                    self.setup_and_start_game(&mut ChaCha12::from_seed(&seed_from_os()));
                }
            }
            _ => unreachable!("unexpected game-state subscription"),
        }
    }

    fn current_tick(&self) -> u32 {
        self.get_module::<GraphwarTickHandler>()
            .borrow()
            .current_tick
    }

    /// 0x473520。按生命表查队伍，靶子也能让该队留在场上。
    /// 0x473591 先取全部 ID，再在每次循环里按存活位决定是否借用队伍表。
    pub fn get_alive_teams(&self) -> (bool, bool) {
        let teams = self.get_module::<TeamTable>();
        let life = self.get_module::<LifeState>();
        let ids = life.borrow().get_all_entities();
        let mut alive = [false; 2];
        for id in ids {
            let life = life.borrow();
            if is_alive_byte(life.get_alive(id)) {
                // 0x47364a 查队期间保留当前的生命借用。两队均存活也继续遍历。
                if let Some(team) = teams.borrow().get_team(id) {
                    alive[team.as_byte() as usize] = true;
                }
            }
        }
        (alive[0], alive[1])
    }

    /// 0x470840。精确取出本 tick 的闭包。回调可再次排程或切换状态，
    /// 后续两段分别在执行时读取回合截止时刻和回大厅截止时刻。
    pub fn handle_tick(&mut self, current_tick: u32) {
        if let Some(callbacks) = self.pending_tick_triggers.remove(&current_tick) {
            for mut callback in callbacks {
                callback(self);
            }
        }
        if self.state == GameState::WaitingForFunctions {
            let end = self.get_module::<TurnManager>().borrow().server_deadline();
            if end.is_some_and(|end| current_tick >= end) && self.is_server {
                self.fire_functions();
            }
        }
        if self.is_server
            && self
                .return_to_setup_tick
                .is_some_and(|end| current_tick > end)
        {
            self.return_to_setup_tick = None;
            self.set_state(GameState::Setup);
        }
    }

    pub(crate) fn can_start(&self) -> bool {
        let soldiers = self.get_module::<SoldierTable>();
        let targets = self.get_module::<GraphwarTargetManager>();
        let ready = self.check_start_teams(
            &self.get_module::<TeamTable>().borrow(),
            &soldiers.borrow().soldier_ids().collect::<Vec<_>>(),
            &targets.borrow().targets().collect::<Vec<_>>(),
        );
        ready
    }

    /// 0x474490。两个闭包槽 0x957f80/0x957fa8 的 +32 分别指向地形入口
    /// 0x466c20、路径验收 0x4661a0。0x466d20 返回后直接调用 0x46f690。
    pub fn setup_and_start_game(
        &mut self,
        rng: &mut crate::_scaffold::rng::ChaCha12,
    ) -> Option<StartGamePlan> {
        if !self.can_start() {
            return None;
        }
        let generator = crate::graphwar_level_generator::GraphwarLevelGenerator {
            container: self.container.clone(),
            event_queue: self.event_queue.clone(),
        };
        generator.generate_level(&mut || rng.next_u64());
        Some(self.start_game(rng))
    }

    pub fn start_game(&mut self, rng: &mut crate::_scaffold::rng::ChaCha12) -> StartGamePlan {
        self.start_game_with_managers(
            &self.get_module::<GraphwarPlayerManager>().borrow(),
            &self.get_module::<SoldierTable>().borrow(),
            &self.get_module::<GraphwarTargetManager>().borrow(),
            &self.get_module::<TeamTable>().borrow(),
            &self.get_module::<LifeState>(),
            &mut self.get_module::<GraphwarFunctionManager>().borrow_mut(),
            &self.get_module::<GraphwarModeManager>().borrow(),
            &self.get_module::<TurnManager>().borrow(),
            &mut || rng.next_u32(),
        )
    }

    pub fn fire_functions(&mut self) -> FireFunctionsPlan {
        self.fire_functions_on_container(
            self.current_tick(),
            &self.get_module::<TurnManager>().borrow(),
            &self.get_module::<TeamTable>().borrow(),
            &self.get_module::<GraphwarPlanePosManager>().borrow(),
            &mut self.get_module::<GraphwarObstacleManager>().borrow_mut(),
            &mut self.get_module::<LifeState>().borrow_mut(),
            &mut self.get_module::<GraphwarFunctionManager>().borrow_mut(),
            &self.get_module::<GraphwarModeManager>().borrow(),
            &self.get_module::<GraphwarEntityEffectManager>().borrow(),
            &mut self.get_module::<GraphwarEffectManager>().borrow_mut(),
        )
    }

    pub fn execute_results(&mut self) -> ExecuteResultsPlan {
        self.execute_results_on_container(
            self.current_tick(),
            &mut self.get_module::<GraphwarFunctionManager>().borrow_mut(),
            &mut self.get_module::<GraphwarObstacleManager>().borrow_mut(),
            &mut self.get_module::<LifeState>().borrow_mut(),
            &self.get_module::<GraphwarPlanePosManager>().borrow(),
            &self.get_module::<GraphwarEntityEffectManager>().borrow(),
            &mut self.get_module::<GraphwarEffectManager>().borrow_mut(),
        )
    }

    fn get_module<M: 'static>(&self) -> Rc<RefCell<M>> {
        GraphwarModuleContainer::get_module_wk(&self.container)
            .expect("missing game-state dependency")
    }

    fn emit(&self, event: QueuedEvent) {
        self.event_queue.borrow_mut().add_event(event);
    }

    pub fn take_outbox(&mut self) -> Vec<Event> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut().drain_tags()
    }

    pub fn disconnection_reason(&self) -> Option<&str> {
        self.disconnection_reason.as_deref()
    }

    pub fn set_disconnection_reason(&mut self, reason: Option<String>) {
        self.disconnection_reason = reason;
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

impl GraphwarGameStateManager {
    /// 读取当前类型化的对局状态 [`GameState`]。
    ///
    /// 从 `self.room.game_state` 解析，未识别时回退为 `GameState::Connecting`。
    pub fn game_state(&self) -> GameState {
        self.state
    }

    /// [`Self::game_state`] 的别名。
    pub fn get_state(&self) -> GameState {
        self.game_state()
    }

    /// Linux 0x4780c0。先发 GameStateInfo，再按新阶段查询回合表或存活队伍。
    pub fn set_state(&mut self, state: GameState) -> Vec<Event> {
        self.set_state_with_turns(state, None)
    }

    /// 开局和计算结果的调用者已经持有当轮名单，可直接交给同一路径。
    fn set_state_with_turns(&mut self, state: GameState, turns: Option<&[u32]>) -> Vec<Event> {
        self.state = state;
        self.emit(QueuedEvent::GameStateInfo {
            game_state: state.as_str().to_string(),
        });
        match state {
            GameState::WaitingForFunctions | GameState::SynchronizingResults => {
                let current;
                let ids = match turns {
                    Some(ids) => ids,
                    None => {
                        current = self
                            .get_module::<TurnManager>()
                            .borrow()
                            .get_current_turn_soldiers();
                        &current[..]
                    }
                };
                self.refresh_pending_fire(state, ids);
            }
            GameState::EndingGame => {
                let (a, b) = self.get_alive_teams();
                self.winner = crate::turnstate::winner_byte(a, b, self.turn_limit.is_some());
            }
            _ => {}
        }
        vec![Event::GameStateInfo]
    }

    /// 对应原版 `GraphwarGameStateManager::set_disconnect_reason`：写入断开原因，不发事件。
    pub fn set_disconnect_reason(&mut self, reason: Option<String>) {
        self.set_disconnection_reason(reason);
    }

    /// 对应原版 `GraphwarGameStateManager::get_disconnect_reason`：读取断开原因。
    pub fn get_disconnect_reason(&self) -> Option<&str> {
        self.disconnection_reason()
    }

    /// Linux `0x472400`，`0x472405/0x47240b` 保存 Option 的两字至 +0xc8/+0xcc，
    /// `0x472433..0x472447` 发布 tag 57。None 和 Some(0) 产生不同的载荷。
    pub fn set_turn_limit(&mut self, limit: Option<u32>) -> Vec<Event> {
        self.turn_limit = limit;
        self.emit(QueuedEvent::TurnLimitInfo { turn_limit: limit });
        vec![Event::TurnLimitInfo]
    }

    /// 以 `Option<u32>` 口径读取当前回合上限。
    pub fn turn_limit_opt(&self) -> Option<u32> {
        self.turn_limit
    }

    /// 对应原版 `GraphwarGameStateManager::set_turn_count(u32)`：
    /// 写入当前回合计数并向事件发件箱推送 `TurnCountInfo`。
    pub fn set_turn_count(&mut self, count: u32) -> Vec<Event> {
        self.turn_count = count;
        self.emit(QueuedEvent::TurnCountInfo { turn_count: count });
        vec![Event::TurnCountInfo]
    }

    /// 以 `u32` 口径读取当前回合计数。
    pub fn turn_count_u32(&self) -> u32 {
        self.turn_count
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
    /// 写入锁定位，向共享队列发布 `LockInfo`。返回值供调用方记录事件类型。
    pub fn set_lock(&mut self, lock: bool) -> Vec<Event> {
        self.lock = lock;
        self.emit(QueuedEvent::LockInfo { lock });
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
    /// 更新 +0 的游戏名，向共享队列发布 `GameNameInfo`。
    pub fn set_name(&mut self, name: &str) -> Vec<Event> {
        self.game_name = name.to_string();
        self.emit(QueuedEvent::GameNameInfo {
            game_name: self.game_name.clone(),
        });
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
        entity_effects: &mut GraphwarEntityEffectManager,
        entity_id: u32,
        graphics_str: &str,
    ) -> Vec<EntityEffectInfo> {
        if graphics_str.len() < BOT_SKIN_PREFIX.len() || !graphics_str.starts_with(BOT_SKIN_PREFIX) {
            return Vec::new();
        }
        let owned = soldiers.get_soldiers_from_owner(entity_id);
        let mut emitted = Vec::with_capacity(owned.len());
        for sid in owned {
            entity_effects.set_entity_effect(sid, EffectType::Ash);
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
    /// 1. 从 `self.removed_entities` 中摘除 `entity_id`（闭合待移除表的消费点）；
    /// 2. 清理 `entity_effects` 表项；
    /// 3. 枚举 `soldiers.get_soldiers_from_owner(entity_id)`：对每名仍存活（`get_alive & 1 != 0`，
    ///    跳过 `Dead=0` 与 `Missing=2`）且有位置记录的士兵，分配递增 `effect_id`，写入
    ///    `GraphwarEffectManager` 并广播 `EffectInfo`（判别值 44，`EffectType::Death`，`start_tick = current_tick`）；
    /// 4. 从 `self.pending_fire` 中摘除 `entity_id`；若表变空且处于服务端 `WaitingForFunctions`，
    ///    置 `auto_fire = true` 通知调用方触发 `fire_functions`。
    #[allow(clippy::too_many_arguments)]
    pub fn handle_entity_removed_event(
        &mut self,
        state: GameState,
        soldiers: &SoldierTable,
        life: &LifeState,
        positions: &GraphwarPlanePosManager,
        effects: &mut GraphwarEffectManager,
        current_tick: u32,
        entity_id: u32,
    ) -> EntityRemovedPlan {
        self.removed_entities.retain(|&id| id != entity_id);

        let owned = soldiers.get_soldiers_from_owner(entity_id);
        let mut death_effects = Vec::new();
        let mut events = Vec::new();
        for sid in owned {
            let alive_byte = life.get_alive(sid);
            if (alive_byte & 1) == 0 {
                continue;
            }
            if let Some(pos) = positions.get_position(sid) {
                let effect_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
                effects.add_effect(effect_id, (pos[0], pos[1]), EffectType::Death, current_tick);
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

        self.pending_fire.retain(|&id| id != entity_id);
        let auto_fire =
            self.pending_fire.is_empty() && self.is_server && state == GameState::WaitingForFunctions;

        EntityRemovedPlan {
            removed_id: entity_id,
            death_effects,
            events,
            auto_fire,
        }
    }

    /// 0x472710 登记的闭包，虚表 0x959350，调用体 0x4759f0。
    pub fn queue_end_turn_trigger(&mut self, trigger_tick: u32) {
        self.pending_tick_triggers
            .entry(trigger_tick)
            .or_default()
            .push(Box::new(|gsm| {
                gsm.set_turn_count(gsm.turn_count.wrapping_add(1));
                // 0x475a5e..0x475a77 先算出上限比较位，达到上限仍调用 get_alive_teams。
                let at_limit = gsm.turn_limit.is_some_and(|limit| gsm.turn_count >= limit);
                let (first, second) = gsm.get_alive_teams();
                if at_limit || !first || !second {
                    gsm.set_state(GameState::EndingGame);
                    // 0x475c21 从时钟取值，不能以触发键替代该读数。
                    gsm.return_to_setup_tick =
                        Some(gsm.current_tick().wrapping_add(ENDING_TO_SETUP_DELAY_TICKS));
                    return;
                }
                if gsm.reset_targets_on_partial_hit {
                    let targets = gsm.get_module::<GraphwarTargetManager>();
                    let life = gsm.get_module::<LifeState>();
                    // 0x475b83 逐个只读借用，找到首个活靶就释放靶表（0x475c7d）。
                    let any_alive = targets
                        .borrow()
                        .targets()
                        .any(|id| is_alive_byte(life.borrow().get_alive(id)));
                    if any_alive {
                        // 0x475ca1 从头重扫。0x475d17..0x475d35 每个写入各自借用，
                        // 连原本活着的靶子也要重新发布 LifeInfo，清除实际死亡 tick。
                        for id in targets.borrow().targets() {
                            life.borrow_mut().set_alive(id, true, None);
                        }
                    }
                }
                gsm.get_module::<TurnManager>().borrow().next_turn();
                gsm.set_state(GameState::WaitingForFunctions);
            }));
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
    ///   并发 tag 69 `LockInfo`（见 [`Self::set_lock`] 的文档）。
    /// * **`data+0x00` = 游戏名 / 房间名 `String`**：同一个字段被 [`Self::set_name`]（`0x478010`）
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
    /// 〔逐位〕`tools/state_callbacks_oracle.py` 覆盖锁定、9/10 名玩家和八种状态。
    /// `players` 记的是连接号。对应的玩家实体号由第 4 项的映射查得。
    pub fn handle_new_connection_event(
        &mut self,
        state: GameState,
        players: &GraphwarPlayerManager,
        connection_id: u32,
    ) -> Vec<Event> {
        let mut events = Vec::new();
        // ③ 闸门 A（`0x477169`）：只有 Setup 态才可能接纳；否则落到分支 ②。
        // ④ 闸门 B（`0x477172`）：Setup 里还要看房间锁位。
        if state == GameState::Setup && !self.lock {
            // ---- 分支 ③（`0x477208`）：Setup ∧ 未锁 ⇒ 给新连接补局面 ----
            // `0x477253 cmp rcx,0xa / jae` ⇒ **满 10 人一条都不发**（连踢都不踢）
            if players.len() >= 10 {
                return events;
            }
            // ③-a `0x477283`：tag 30 `GameStateInfo`，载荷 = 1 字节枚举判别值 = `Setup`
            self.emit(QueuedEvent::GameStateInfo {
                game_state: state.as_str().to_string(),
            });
            events.push(Event::GameStateInfo);
            // ③-b/③-c `0x4772b6`/`0x4772d0`：tag 29 `GameNameInfo`，载荷 = `data+0x00` 的克隆
            self.emit(QueuedEvent::GameNameInfo {
                game_name: self.game_name.clone(),
            });
            events.push(Event::GameNameInfo);
            // ③-d `0x477304`：记账 —— data+0x18 基的 `Vec<u32>` 追一个 connection_id
            self.players.push(connection_id);
        } else {
            // ---- 分支 ①（`0x47717f`，Setup ∧ 已锁）与分支 ②（`0x4771bc`，非 Setup）----
            // 两段的指令**逐字节同形**：都是"发一条 tag 6 `ConnectionRemoved{cid}`"。
            // 载荷 +0x00 = `0x8000000000000000`（`reason: Option<String>` 的 None 哨兵，
            // 与 `0x4592fb`/`0x459713` 两处 `disconnect`/`forward_event` 合成时同形）/
            // 载荷 +0x18 = connection_id（消费者读 `event+0x20`）。
            self.emit(QueuedEvent::ConnectionRemoved {
                connection_id,
                reason: None,
            });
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
    /// 〔观测〕记录并发布该连接所属玩家的 `EntityRemoved`，然后从 +24 清除连接。
    /// 仅服务端且处于 `SynchronizingResults` 时同步清除 +96 的等待项，
    /// 摘空就先执行 `0x472470`。移除前玩家表非空且此连接号最小时，最后发 73。
    /// 〔逐位〕事件载荷和字段变化由 `tools/state_callbacks_oracle.py` 复核。
    pub fn handle_connection_removed_event(
        &mut self,
        players: &GraphwarPlayerManager,
        connection_id: u32,
    ) -> ConnectionRemovedPlan {
        let mut plan = ConnectionRemovedPlan::default();
        // ④/⑤：`items`（`+0x30`）与"全表 connection_id 最小值"（`0x4775a1..0x477603`）
        let has_players = players.len() != 0;
        let min_conn = players.players.values().copied().min();
        let is_min = min_conn == Some(connection_id);
        // ⑥/⑦：属于这条连接的玩家，逐个播 `EntityRemoved` + 记进 `removed_entities`
        for player_id in players.players_of_connection(connection_id) {
            self.removed_entities.push(player_id);
            self.emit(QueuedEvent::EntityRemoved {
                entity_id: player_id,
            });
            plan.events.push(Event::EntityRemoved);
        }
        // ⑧：从 `players`（data+0x18 基）里摘掉这条连接
        self.players.retain(|&x| x != connection_id);
        // ⑨：从 `sync_waiting`（data+0x60 基）里摘掉这条连接；**摘空 ⇒ 该结算了**
        if self.is_server && self.state == GameState::SynchronizingResults {
            self.sync_waiting.retain(|&id| id != connection_id);
            plan.settle = self.sync_waiting.is_empty();
            if plan.settle && self.container.strong_count() != 0 {
                self.execute_results();
            }
        }
        // ⑩：`has_players & is_min`（房主那条连接走了，房里还有人）⇒ 播 `ClearBansRequest`(73)
        if has_players && is_min {
            self.emit(QueuedEvent::ClearBansRequest);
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
    /// 〔观测〕0x474797 要求 +0x90 的待移除表为空。此函数返回开局条件，
    /// `can_start` 从容器取出三张表。两个条件满足后 [`Self::setup_and_start_game`] 才会生成关卡。
    fn check_start_teams(
        &self,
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
        if !self.removed_entities.is_empty() {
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
        modes.set_axis_mode(AXIS_MODE_CHANGE[modes.axis_mode as usize]);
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
        modes.set_time_mode(TIME_MODE_CHANGE[modes.time_mode as usize]);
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
        modes.set_function_mode(match modes.function_mode {
            FunctionMode::NormalFunction => FunctionMode::DiffEqFunction,
            FunctionMode::DiffEqFunction => FunctionMode::NormalFunction,
        });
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
        state: GameState,
        is_server: bool,
        entity_id: u32,
        message: &str,
    ) -> SkipVote {
        // ②③ 只有 5 个字节且正好是 "-skip" 才算指令（0x473d1b / 0x473d2f / 0x473d35）。
        if message.len() != 5 || message != "-skip" {
            return SkipVote::Ignored;
        }
        // ④ `is_server` 位（0x473d40 `cmpb $0x0,[rdi+0x11c]`）：**只有服务端**处理 -skip 计票。
        if !is_server {
            return SkipVote::Ignored;
        }
        // ⑤ 投票（幂等：同一个 id 只记一次，0x473d70 的线性查表）。
        if !self.skip_votes.contains(&entity_id) {
            self.skip_votes.push(entity_id);
        }
        // ⑥ 玩家表里每一个都投过才继续（0x473dbf–0x473df6；空表 ⇒ 这个循环不执行）。
        if !self.players.is_empty() && !self.players.iter().all(|p| self.skip_votes.contains(p)) {
            return SkipVote::Recorded;
        }
        // ⑦ 状态必须是 WaitingForFunctions（0x473df8）。
        if state != GameState::WaitingForFunctions {
            return SkipVote::Recorded;
        }
        // ⑧ 局名以 "Level" 开头 ⇒ 战役关卡，不从这里开局（0x473e0c–0x473e17）。
        if self.game_name.len() >= 5 && self.game_name.starts_with("Level") {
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
// → 把 id 推进 `self+0x90` 那个 `Vec<u32>`（[`GraphwarGameStateManager::removed_entities`]）→ 经 `[self+0xd8]`
// 的队列 `add_event`**。
//
// 接线层通过模块容器取得管理器，下列函数显式传入对应借用。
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
    /// 返回 `Vec<Event>` = 发出去报文的判别值列表（本层口径同 [`Self::set_lock`]）。
    ///
    /// 证据档：**逐位**（tag word `0x800000000000000e`、四个字段偏移 `+0xe0/+0x30/+0x38/+0x48`、
    /// 三个 push 偏移 `+0x90/+0x98/+0xa0` 都是立即数）+ **观测**（"全部播出"是循环形状读出来的）。
    pub fn remove_all_players(
        &mut self,
        players: &GraphwarPlayerManager,
    ) -> Vec<Event> {
        // ③ 0x3bea40 按原表桶序收集全部键，不额外排序。
        let ids: Vec<u32> = players.players.keys().copied().collect();
        let mut out = Vec::with_capacity(ids.len());
        for id in ids {
            self.removed_entities.push(id);
            self.emit(QueuedEvent::EntityRemoved { entity_id: id });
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
    /// 0x47009b 对同一收集函数的原版调用可取到多个元素（见 turn_start_truth.jsonl）。
    /// 顺序由表的哈希键和插入历史决定，删除的是返回向量的末项。
    ///
    /// 证据档：**逐位**（`+0xe0`/`+0x30`/`+0x38`/`+0x48` 四个偏移、tag word、
    /// `[rsp+0x20]` 的 len 偏移、`-4` 的末元素偏移）+ **观测**（"按 value 过滤"由 key 指针来源钉住）。
    pub fn remove_soldier_from_player(
        &mut self,
        soldiers: &SoldierTable,
        player_id: u32,
    ) -> Vec<Event> {
        let owned = soldiers.get_soldiers_from_owner(player_id);
        let Some(&last) = owned.last() else {
            // 收集为空 ⇒ 原版 `0x4768d9 je 0x476958` 直接跳过整段（**不发事件、不推表**）。
            return Vec::new();
        };
        self.removed_entities.push(last);
        self.emit(QueuedEvent::EntityRemoved { entity_id: last });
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
    /// 0x476410  dec r13 / je；0x47641a call 0x474a10   ; add_soldier_to_player
    /// 0x476421  sub r12, r15 / jbe 0x476441   ; ⑤ 现有 > 想要 ⇒ 进"删"循环
    /// 0x476426  inc r12；0x476430 dec r12 / je；0x47643a call 0x476830  ; **remove_soldier_from_player**（上面那一条）
    /// ```
    ///
    /// ⇒ 语义 = **把该玩家的士兵数调到 `want`：少了逐个加、多了逐个删、相等什么也不做**。
    /// 两条循环的**次数都逐位来自反汇编**（`0x476403`/`0x476421` 的 `sub` + `inc/dec` 配对）。
    ///
    /// 〔逐位〕0x476320 在调用循环前释放士兵表借用。增加立即写表，删除只排入事件。
    /// 同一轮减员的每次调用都重新读桶序末项，队列处理前可重复排入同一个 id。
    pub fn set_player_num_soldiers(&mut self, player_id: u32, want: u32) -> SoldierCountPlan {
        if self.state != GameState::Setup {
            return SoldierCountPlan::default();
        }
        let soldiers = self.get_module::<SoldierTable>();
        let have = soldiers.borrow().get_soldiers_from_owner(player_id).len() as u32;
        let add = want.saturating_sub(have);
        let remove = have.saturating_sub(want);
        let mut events = Vec::new();
        for _ in 0..add {
            if let Some(plan) = self.add_soldier_to_player(player_id) {
                events.extend(plan.events);
            }
        }
        for _ in 0..remove {
            events.extend(self.remove_soldier_from_player(&soldiers.borrow(), player_id));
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
                    self.emit(QueuedEvent::BanConnectionRequest {
                        player_connection_id: conn,
                        leader_connection_id: min,
                    });
                    ban = Some((conn, min));
                    events.push(Event::BanConnectionRequest);
                }
            }
        }
        // ⑤ 无条件推进 `self+0x90`；⑥ 无条件发 14。
        self.removed_entities.push(player_id);
        self.emit(QueuedEvent::EntityRemoved {
            entity_id: player_id,
        });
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
    /// 0x475520  cmp byte [rbx+0x11c], 0        ; ④-b 而且我是服务端（is_server，见 GraphwarGameStateManager）
    /// 0x475527  je 0x475531                    ;    不是服务端 ⇒ 不在这里开火（客户端等报文）
    /// 0x475529  mov rdi, rbx / 0x47552c call 0x470eb0
    ///                                          ; ⑤ fire_functions (0x470eb0)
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
    /// 连接分发器根据 `auto_fire` 在释放士兵表借用后调用 [`Self::fire_functions`]。
    /// 〔逐位〕手动出手先发 33 再发 30，超时先发 30 再补发 33，见 room_cycle_truth。
    pub fn request_fire_function(
        &mut self,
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
        let mut kept = Vec::with_capacity(self.pending_fire.len());
        for &soldier_id in &self.pending_fire {
            if soldiers.owner_of(soldier_id) == Some(player_id) {
                fired.push(soldier_id);
            } else {
                kept.push(soldier_id);
            }
        }
        self.pending_fire = kept;
        // ③ 的**每一条**命中都发一条 33（tag word 0x8000…0021，载荷 = 士兵 id）。
        let events: Vec<Event> = fired.iter().map(|_| Event::FunctionFire).collect();
        for &soldier_id in &fired {
            self.emit(QueuedEvent::FunctionFire { soldier_id });
        }
        // ④ 表空 ∧ 服务端 ⇒ 原版在这里尾调 fire_functions
        let auto_fire = self.pending_fire.is_empty() && self.is_server;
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
    /// 同一形状在数据 `+0x78/+0x80/+0x88`（`skip_votes`，见 [`GraphwarGameStateManager::skip_votes`]）上重复出现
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
        state: GameState,
        turn_soldiers: &[u32],
    ) -> bool {
        // ③ 只在这两个状态里刷新（`0x47811b cmp bpl,2` / `0x478125 cmp eax,4`，其余整条跳过）
        if state != GameState::WaitingForFunctions && state != GameState::SynchronizingResults {
            return false;
        }
        // ⑥⑦ 整表替换（真值先 `__rust_dealloc` 旧缓冲区再整块写入；语义等价于直接覆盖）
        self.pending_fire = turn_soldiers.to_vec();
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
    /// 0x4abbb4..0x4abbc8  继续比较每项，跳过全部相等者，只压实其余元素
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
    /// 〔逐位〕Linux 0x4758f0..0x47593d 与 arm64 的压实循环相符。
    /// 含重复 owner 的输入见 `tools/state_callbacks_oracle.py`。
    /// * ① 的"判别值 = 37"是**订阅闭包**那边做的事（不匹配就 panic），所以本函数的签名只收
    ///   **已解出的 `owner_id`**，不重复判 tag。
    ///
    /// 返回 `Some(Event::FunctionsCalculated)` = 原版 ⑥ 真发了那条 38；`None` = 什么都没发。
    pub fn handle_function_points(
        &mut self,
        state: GameState,
        owner_id: u32,
    ) -> Option<Event> {
        // ② 闸门：`sub w9,w9,#3 / cmp w9,#2 / b.hs ret` ⇒ 只有 3=CalculatingResults
        //            与 4=SynchronizingResults 两个状态做（其余一个字都不改）
        if state != GameState::CalculatingResults && state != GameState::SynchronizingResults {
            return None;
        }
        // ③④ 从第一个命中项开始压实，保留所有其他 owner 的相对次序。
        self.pending_fire.retain(|&id| id != owner_id);
        // ⑥ 表空（本来空 / 摘完空）⇒ 发 38 `FunctionsCalculated`
        if self.pending_fire.is_empty() {
            self.emit(QueuedEvent::FunctionsCalculated);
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
    pub fn report_fired_function(&mut self, soldier_id: u32) -> Vec<Event> {
        // ①② 三向二进制（Linux / arm64 / Windows）均执行 `Vec::retain(|&x| x != soldier_id)`，
        //      压实移除全部等于 `soldier_id` 的元素。
        self.pending_fire.retain(|&x| x != soldier_id);
        // ④ 无条件发一条 33（载荷 = 士兵 id）
        self.emit(QueuedEvent::FunctionFire { soldier_id });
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
    /// * ⑩ 与开局共用 0x3bf230，保留桶序。哈希键不同仍会改变同一批事件的先后。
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
    /// 1. 仅在 `state == GameState::Setup` 时执行，否则返回 `None`（不检查 `self.lock`，房间锁只在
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
        state: GameState,
        players: &mut GraphwarPlayerManager,
        teams: &mut TeamTable,
        colors: &mut GraphwarColorManager,
        connection_id: u32,
        rng: &mut R,
    ) -> Option<NewPlayerPlan> {
        self.request_new_player_with_id(state, players, teams, colors, connection_id, None, rng)
    }

    /// 带可选外部指定 `forced_player_id` 的 [`Self::request_new_player`] 变体（供测试预设 id 或
    /// 外部同步分配器复用同一份真实创建流程；传 `None` 时走全局递增分配器）。
    #[allow(clippy::too_many_arguments)]
    pub fn request_new_player_with_id<R: ColorRng>(
        &mut self,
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
        let player_id = forced_player_id
            .unwrap_or_else(|| crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id());
        let _ = players.add_player(player_id, connection_id);
        let team = teams.get_most_empty_team();
        let _ = teams.add_to_team(player_id, team);
        let color = colors.add_team_color(player_id, team.as_byte(), rng);
        let events = vec![Event::PlayerInfo, Event::TeamInfo, Event::ColorInfo];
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
    pub fn add_soldier_to_player(&mut self, player_id: u32) -> Option<AddSoldierPlan> {
        self.add_soldier_with_managers(
            &mut self.get_module::<SoldierTable>().borrow_mut(),
            &mut self.get_module::<TeamTable>().borrow_mut(),
            &mut self.get_module::<GraphwarGraphicsManager>().borrow_mut(),
            &mut self
                .get_module::<GraphwarEntityEffectManager>()
                .borrow_mut(),
            player_id,
        )
    }

    pub fn add_soldier_with_managers(
        &mut self,
        soldiers: &mut SoldierTable,
        teams: &mut TeamTable,
        graphics: &mut GraphwarGraphicsManager,
        entity_effects: &mut GraphwarEntityEffectManager,
        player_id: u32,
    ) -> Option<AddSoldierPlan> {
        if soldiers.get_soldiers_from_owner(player_id).len() >= MAX_SOLDIERS_PER_PLAYER {
            return None;
        }
        let soldier_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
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
        events.push(Event::EntityEffectInfo);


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
        for sid in turns.get_current_turn_soldiers() {
            if soldiers.owner_of(sid) == Some(player_id) {
                functions.set_function(sid, function, None);
                updated.push(sid);
            }
        }
        updated
    }

    /// Linux 0x46f310。靶子、队伍、皮肤与命中特效依次登记，生命由开局统一写入。
    pub fn add_target(
        &mut self,
        targets: &mut GraphwarTargetManager,
        teams: &mut TeamTable,
        graphics: &mut GraphwarGraphicsManager,
        entity_effects: &mut GraphwarEntityEffectManager,
        team: GraphwarTeam,
    ) -> u32 {
        let target_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        targets.add_target(target_id);
        teams.add_to_team(target_id, team);
        graphics.set_skin_graphics(target_id, "target");
        entity_effects.register_target(target_id);
        target_id
    }

    /// 容器装配版 `set_all_alive`（三平台逐指令核验，证据档：**逐位**）：
    /// 将所有已登记士兵与靶子在 `LifeState` 中置为存活（`true`），并返回被置位的实体 id 列表。
    pub fn set_all_alive(
        &mut self,
        soldiers: &SoldierTable,
        targets: &GraphwarTargetManager,
        life: &mut LifeState,
    ) -> Vec<u32> {
        let ids: Vec<_> = soldiers.soldier_ids().chain(targets.targets()).collect();

        for &id in &ids {
            life.set_alive(id, true, None);
        }
        ids
    }

    /// 从 0x46f690 的开局段抽出，参数按原版两张哈希表的迭代顺序提供。
    /// 分离这段可用固定的桶序和 ThreadRng 输出重放真实开局。
    pub fn prepare_turns(
        data: &mut GraphwarTurnData,
        mut players: Vec<u32>,
        team: impl Fn(u32) -> Option<GraphwarTeam>,
        owned: impl Fn(u32) -> Vec<u32>,
        next_u32: &mut impl FnMut() -> u32,
    ) {
        // 0x46fa7e → 0x483290。高半乘积取下标，低半超过 zone 时消耗新词。
        for n in (2..=players.len()).rev() {
            let bound = n as u32;
            let zone = (bound << bound.leading_zeros()).wrapping_sub(1);
            loop {
                let product = u64::from(next_u32()) * u64::from(bound);
                if product as u32 <= zone {
                    players.swap(n - 1, (product >> 32) as usize);
                    break;
                }
            }
        }

        // 0x46faf0 清空向量长度，保留原玩家游标。两次位置查找均取首个命中的玩家。
        data.order.clear();
        while !players.is_empty() {
            let prev = players.len();
            for side in [GraphwarTeam::Team1, GraphwarTeam::Team2] {
                if let Some(i) = players.iter().position(|&pid| team(pid) == Some(side)) {
                    data.order.push(players.remove(i));
                }
            }
            // 仅保护异常输入。真机样本中每名玩家都有队伍。
            if players.len() == prev {
                break;
            }
        }

        // 0x46fda3 → 0x47f700。即使只剩一人也取两个词，拼成一个标准 f64。
        let random_bits = u64::from(next_u32()) | (u64::from(next_u32()) << 32);
        let angle = (random_bits >> 11) as f64 * (1.0 / (1u64 << 53) as f64);
        let shift = (angle * data.order.len() as f64) as usize;
        data.order.rotate_left(shift);

        // 0x47009b、0x470139、0x470157。每次重建单位列表，单位游标回到 0。
        for &pid in &data.order {
            data.players.insert(pid, TurnHolder { soldiers: owned(pid), current: 0 });
        }
    }

    /// Linux 0x46f690。开局写入和事件顺序由受控的原版管理器调用核验。
    /// 0x470266 推进第一回合，0x475db5 在结算后复用同一入口。
    #[allow(clippy::too_many_arguments)]
    pub fn start_game_with_managers(
        &mut self,
        players: &GraphwarPlayerManager,
        soldiers: &SoldierTable,
        targets: &GraphwarTargetManager,
        teams: &TeamTable,
        life: &std::cell::RefCell<LifeState>,
        functions: &mut GraphwarFunctionManager,
        modes: &GraphwarModeManager,
        turns: &TurnManager,
        next_u32: &mut impl FnMut() -> u32,
    ) -> StartGamePlan {
        use crate::graphwar_event_queue::QueuedEvent;
        let sync_connection_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        self.emit(QueuedEvent::NewConnection {
            connection_id: sync_connection_id,
        });
        self.emit(QueuedEvent::ConnectionRemoved {
            connection_id: sync_connection_id,
            reason: None,
        });

        self.skip_votes.clear();
        self.winner = 3;
        let alive_entities = self.set_all_alive(soldiers, targets, &mut life.borrow_mut());

        let soldier_ids: Vec<_> = soldiers.soldier_ids().collect();
        for &sid in &soldier_ids {
            functions.set_function(sid, "", None);
        }

        let _ = self.set_turn_count(0);
        let game_name = self.game_name.clone();
        self.emit(QueuedEvent::GameNameInfo {
            game_name: game_name.clone(),
        });

        Self::prepare_turns(
            &mut turns.data.lock().unwrap(),
            players.players.keys().copied().collect(),
            |pid| teams.get_team(pid),
            |pid| soldiers.get_soldiers_from_owner(pid),
            next_u32,
        );
        turns.next_turn();
        let turn_soldiers = turns.get_current_turn_soldiers();
        let _ = self.set_state_with_turns(GameState::WaitingForFunctions, Some(&turn_soldiers));

        StartGamePlan {
            sync_connection_id,
            alive_entities,
            cleared_soldier_functions: soldier_ids,
            game_name,
            end_of_turn_tick: turns.get_end_of_turn_tick(),
            time_mode: modes.time_mode,
            pending_fire: turn_soldiers,
        }
    }

    /// 原版 `GraphwarGameStateManager::execute_results` 容器驱动复原（Linux / Android arm64 /
    /// Windows 2.0.60 三平台逐指令核验，证据档：**逐位**）。
    ///
    /// 逐条步骤：
    /// 1. 清空 `self.pending_tick_triggers`；
    /// 2. 计算 `end_turn_tick = max(current_tick + 1, max_i(current_tick + 120 + points_i.len() / 30))`
    ///    并排入回合结束闭包；
    /// 3. 按原序取出并消费 `self.shot_results`：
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
        current_tick: u32,
        functions: &mut GraphwarFunctionManager,
        obstacles: &mut GraphwarObstacleManager,
        life: &mut LifeState,
        positions: &GraphwarPlanePosManager,
        entity_effects: &GraphwarEntityEffectManager,
        effects: &mut GraphwarEffectManager,
    ) -> ExecuteResultsPlan {
        self.pending_tick_triggers.clear();

        let mut end_turn_tick = current_tick.wrapping_add(1);
        for res in &self.shot_results {
            if let ShotResult::Path { points, .. } = res {
                let candidate = current_tick
                    .wrapping_add(EXECUTION_END_TURN_OFFSET_TICKS)
                    .wrapping_add((points.len() as u32) / EXECUTION_POINTS_PER_TICK);
                if candidate > end_turn_tick {
                    end_turn_tick = candidate;
                }
            }
        }
        self.queue_end_turn_trigger(end_turn_tick);

        let drained = std::mem::take(&mut self.shot_results);
        let mut active_functions = Vec::new();
        let mut emitted_effects = Vec::new();
        let mut destroyed_obstacles = Vec::new();
        let mut queued_deaths = Vec::new();
        let mut events = Vec::new();

        for item in drained {
            match item {
                ShotResult::Path {
                    owner: owner_id,
                    points,
                } => {
                    let active_tick = current_tick.wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    functions.set_function_active_tick(owner_id, Some(active_tick));
                    active_functions.push((owner_id, active_tick));
                    events.push(Event::FunctionActive);

                    if let Some(&(end_x, end_y)) = points.last() {
                        let explosion_tick = active_tick
                            .wrapping_add((points.len() as u32) / EXECUTION_POINTS_PER_TICK);
                        let effect_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
                        effects.add_effect(
                            effect_id,
                            (end_x, end_y),
                            EffectType::Explosion,
                            explosion_tick,
                        );
                        emitted_effects.push(EffectInfo {
                            pos_x: end_x,
                            pos_y: end_y,
                            effect_id,
                            start_tick: explosion_tick,
                            effect_type: EffectType::Explosion,
                        });
                        events.push(Event::EffectInfo);
                    }
                }
                ShotResult::Obstacle {
                    x: pos_x,
                    y: pos_y,
                    index: step_index,
                    ..
                } => {
                    let destroy_tick = current_tick
                        .wrapping_add(step_index / EXECUTION_POINTS_PER_TICK)
                        .wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    obstacles.queue_destroy_obstacle(
                        [pos_x, pos_y],
                        OBSTACLE_HOLE_RADIUS,
                        destroy_tick,
                    );
                    destroyed_obstacles.push(QueuedObstacleDestruction {
                        pos_x,
                        pos_y,
                        radius: OBSTACLE_HOLE_RADIUS,
                        tick: destroy_tick,
                    });
                    events.push(Event::QueueDestroyObstacle);
                }
                ShotResult::Miss { .. } | ShotResult::Count { .. } => {}
                ShotResult::Hit {
                    target: entity_id,
                    index: step_index,
                } => {
                    let death_tick = current_tick
                        .wrapping_add(step_index / EXECUTION_POINTS_PER_TICK)
                        .wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    life.set_queued_death(entity_id, death_tick);
                    queued_deaths.push(QueuedLifeDeath {
                        entity_id,
                        tick: death_tick,
                    });
                    events.push(Event::LifeQueuedDeath);

                    if let Some(pos) = positions.get_position(entity_id) {
                        if let Some(effect_type) = entity_effects.get_entity_effect(entity_id) {
                            let effect_id =
                                crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
                            effects.add_effect(
                                effect_id,
                                (pos[0], pos[1]),
                                effect_type,
                                death_tick,
                            );
                            emitted_effects.push(EffectInfo {
                                pos_x: pos[0],
                                pos_y: pos[1],
                                effect_id,
                                start_tick: death_tick,
                                effect_type,
                            });
                            events.push(Event::EffectInfo);
                        }
                    }
                }
            }
        }

        let _ = self.set_state(GameState::ExecutingResults);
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
    /// 2. 将 `self.pending_fire` 中剩余士兵逐个广播 `FunctionFire`(33) 后清空；
    /// 3. 对 `turns.get_current_turn_soldiers()` 中的每名士兵生成修正函数并写回
    ///    `GraphwarFunctionManager::set_function`（`DiffEqFunction` 直接复写原文，
    ///    `NormalFunction` 调用 `GraphwarShotCalculator::calculate_corrected_function`）；
    /// 4. 按步长 `0.01` 计算，原样保存截断、命中、未命中距离和点列到 `self.shot_results`；
    /// 5. 若 `self.shot_results` 为空则直接调用 [`Self::execute_results_on_container`]；
    ///    否则对每条 `Path` 调用 `functions.set_function_points`（广播 tag 37 `FunctionPoints`），
    ///    将当前连接列表 `self.players` 克隆到 `self.sync_waiting`，最后调用
    ///    `set_state(GameState::SynchronizingResults)`（刷新 `self.pending_fire` 并广播 tag 30）。
    #[allow(clippy::too_many_arguments)]
    pub fn fire_functions_on_container(
        &mut self,
        current_tick: u32,
        turns: &TurnManager,
        teams: &TeamTable,
        positions: &GraphwarPlanePosManager,
        obstacles: &mut GraphwarObstacleManager,
        life: &mut LifeState,
        functions: &mut GraphwarFunctionManager,
        modes: &GraphwarModeManager,
        entity_effects: &GraphwarEntityEffectManager,
        effects: &mut GraphwarEffectManager,
    ) -> FireFunctionsPlan {
        let _ = self.set_state(GameState::CalculatingResults);

        let flushed_fires = std::mem::take(&mut self.pending_fire);
        for &soldier_id in &flushed_fires {
            self.emit(QueuedEvent::FunctionFire { soldier_id });
        }

        let turn_soldiers: Vec<u32> = turns.get_current_turn_soldiers();

        for &sid in &turn_soldiers {
            let pos = positions.get_position(sid);
            let team = teams.get_team(sid);
            let raw_text = functions.get_function_text(sid).unwrap_or_default();
            match modes.function_mode {
                FunctionMode::DiffEqFunction => {
                    functions.set_function(sid, &raw_text, Some(&raw_text));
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
                    }
                }
            }
        }

        // 0x470eb0 → 0x3c2bc0。只在网格副本上即时挖洞，画面与主网格等到
        // QueueDestroyObstacle 到期才变化。其余五个表沿用房间管理器的 Arc。
        let cfg = ShotConfig {
            step: SHOT_STEP,
            mask: Arc::new(Mutex::new(obstacles.data.lock().unwrap().cells.clone())),
            positions: Arc::clone(&positions.data),
            life: Arc::clone(&life.data),
            turn: Arc::clone(&turns.data),
            functions: Arc::clone(&functions.data),
            teams: Arc::clone(&teams.data),
            rasterize_obstacles: true,
            function_mode: modes.function_mode as u8,
            enabled: true,
            count_obstacles: false,
        };
        self.shot_results = GraphwarShotCalculator::calculate_shot_results(&cfg);

        if self.shot_results.is_empty() {
            let exec = self.execute_results_on_container(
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
        for res in &self.shot_results {
            if let ShotResult::Path {
                owner: owner_id,
                points,
            } = res
            {
                shot_count += 1;
                functions.set_function_points(*owner_id, Some(points.clone()));
            }
        }

        self.sync_waiting = self.players.clone();
        let sync_waiting = self.sync_waiting.clone();
        let _ = self.set_state_with_turns(GameState::SynchronizingResults, Some(&turn_soldiers));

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
    /// 跟着换队的士兵 id（⑩ 收集到的那一列，按桶序）。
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
    /// 派发器释放借用后调用 [`GraphwarGameStateManager::fire_functions`]。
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
    /// 调用 `0x474a10` 的次数。已满五人时仍调用，但不会分配新 id。
    pub add: u32,
    /// 要**删**几个（`0x476421`–`0x47643f` 的循环次数）。本函数**已经执行**了。
    pub remove: u32,
    /// 两个循环发布的事件，按入队顺序记录。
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
    fn all_seven_handlers_register_and_drop_with_the_manager() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::default()));
        let mut handler = GraphwarEventHandler::with_queue(queue.clone());
        let manager = GraphwarGameStateManager::new(&mut handler, queue.clone(), Weak::new(), true);
        for sub in SUBSCRIBED_EVENTS {
            assert!(sub.landed);
            assert_eq!(handler.subscriber_count(sub.name), 1);
        }
        assert_eq!(queue.borrow_mut().drain_tags(), vec![Event::GameStateInfo]);
        let weak = Rc::downgrade(&manager);
        drop(manager);
        assert!(weak.upgrade().is_none());
    }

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
// 实际战役走本模块的 queue_end_turn_trigger、get_alive_teams 和 set_state。
// 由内嵌服务端裁决。服务端和客户端根据各自的存活表计算胜方字节，
// GameStateInfo 的线上载荷仅含状态名，不带胜方。原版轨迹见 campaign_cycle_oracle.py。
//
// LevelRules 是供离线评估和早期界面测试使用的兼容视图，保留历史原因标签。
// graphwar_play_screen_control::LevelRules 继续公开再导出。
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
    fn match_with(name: &str) -> GraphwarGameStateManager {
        GraphwarGameStateManager {
            game_name: name.into(),
            state: GameState::Setup,
            ..Default::default()
        }
    }

    #[test]
    fn set_lock_writes_the_bit_and_emits_exactly_one_lock_info() {
        let mut m = match_with("gw2");
        assert!(!m.lock);
        let out = m.set_lock(true);
        assert_eq!(out, vec![Event::LockInfo]);
        assert!(m.lock);
        assert_eq!(m.take_outbox(), vec![Event::LockInfo]);
        // 再置一次同一值：原版也照样写位 + 发信（没有"值没变就不发"的分支）
        let out = m.set_lock(true);
        assert_eq!(out, vec![Event::LockInfo]);
        assert_eq!(m.take_outbox(), vec![Event::LockInfo]);
        // 解锁
        let out = m.set_lock(false);
        assert_eq!(out, vec![Event::LockInfo]);
        assert!(!m.lock);
    }

    /// `set_name`（`0x478010`）：换名字 + 发一条 `GameNameInfo`（tag 29）。
    ///
    /// 期望值来源：`0x47807f movabs rax,0x800000000000001d` ⇒ 判别值 `0x1d = 29`。
    #[test]
    fn set_name_replaces_the_name_and_emits_one_game_name_info() {
        let mut m = match_with("old");
        let out = m.set_name("Level 3");
        assert_eq!(out, vec![Event::GameNameInfo]);
        assert_eq!(m.game_name, "Level 3");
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
        let n = m.event_queue.borrow().len();
        for st in [GameState::WaitingForFunctions, GameState::EndingGame, GameState::Connecting] {
            assert!(m.request_axis_mode_change(st, &mut modes).is_empty());
        }
        assert_eq!(modes.axis_mode, before);
        assert_eq!(m.event_queue.borrow().len(), n);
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
        let n = m.event_queue.borrow().len();
        assert!(m.request_time_mode_change(GameState::WaitingForFunctions, &mut modes).is_empty());
        assert_eq!(m.event_queue.borrow().len(), n);
    }

    #[test]
    fn request_turn_mode_change_toggles_and_emits_in_setup() {
        let mut m = match_with("gw2");
        let mut turns = TurnManager::default();
        let outbox_len = m.event_queue.borrow().len();
        assert_eq!(turns.get_turn_mode(), TurnMode::SequentialTurns);
        for next in [TurnMode::SimultaneousTurns, TurnMode::SequentialTurns] {
            assert_eq!(
                m.request_turn_mode_change(GameState::Setup, &mut turns),
                vec![Event::TurnModeInfo]
            );
            assert_eq!(turns.get_turn_mode(), next);
            assert_eq!(turns.event_queue.borrow_mut().drain_tags(), vec![Event::TurnModeInfo]);
        }
        assert_eq!(m.event_queue.borrow().len(), outbox_len);
    }

    #[test]
    fn request_turn_mode_change_leaves_mode_and_outboxes_alone_outside_setup() {
        let mut m = match_with("gw2");
        let mut turns = TurnManager::default();
        turns.set_turn_mode(TurnMode::SimultaneousTurns);
        let outbox_len = m.event_queue.borrow().len();
        for state in GameState::VARIANTS.into_iter().filter(|&state| state != GameState::Setup) {
            assert!(m.request_turn_mode_change(state, &mut turns).is_empty());
            assert_eq!(turns.get_turn_mode(), TurnMode::SimultaneousTurns);
            assert_eq!(turns.event_queue.borrow().len(), 1);
            assert_eq!(m.event_queue.borrow().len(), outbox_len);
        }
        assert_eq!(turns.event_queue.borrow_mut().drain_tags(), vec![Event::TurnModeInfo]);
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
        assert_eq!(
            modes.event_queue.borrow_mut().drain_tags(),
            [Event::FunctionModeInfo; 2]
        );
        // 闸门
        let n = m.event_queue.borrow().len();
        assert!(m.request_function_mode_change(GameState::EndingGame, &mut modes).is_empty());
        assert_eq!(m.event_queue.borrow().len(), n);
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
        m.players = vec![10, 11];
        let ready = GameState::WaitingForFunctions;

        // ① 文本不是 "-skip"：长度对但不是这 5 个字节 / 字节对但长度不对，都不算
        assert_eq!(
            m.handle_chat_message(ready, true, 10, "hello"),
            SkipVote::Ignored
        );
        assert_eq!(
            m.handle_chat_message(ready, true, 10, "-ski"),
            SkipVote::Ignored
        );
        assert_eq!(
            m.handle_chat_message(ready, true, 10, "-skip!"),
            SkipVote::Ignored
        );
        assert!(m.skip_votes.is_empty(), "闸门没过 ⇒ 一票都不记");

        // ② is_server 位（+0x11c）为 0 ⇒ 不算（0x473d40 的闸门）
        assert_eq!(
            m.handle_chat_message(ready, false, 10, "-skip"),
            SkipVote::Ignored
        );
        assert!(m.skip_votes.is_empty());

        // ③ 玩家 10 先投：只记一票，玩家 11 还没投 ⇒ Recorded
        assert_eq!(
            m.handle_chat_message(ready, true, 10, "-skip"),
            SkipVote::Recorded
        );
        assert_eq!(m.skip_votes, vec![10]);
        // 幂等：同一个人再发一次不重复记（0x473d70 的线性查表）
        assert_eq!(
            m.handle_chat_message(ready, true, 10, "-skip"),
            SkipVote::Recorded
        );
        assert_eq!(m.skip_votes, vec![10]);

        // ④ 玩家 11 也投 ⇒ 全票
        assert_eq!(
            m.handle_chat_message(ready, true, 11, "-skip"),
            SkipVote::AllVoted
        );
        assert_eq!(m.skip_votes, vec![10, 11]);

        // ⑤ 全票但状态不是 WaitingForFunctions ⇒ 不开局
        for st in [GameState::Setup, GameState::CalculatingResults, GameState::EndingGame] {
            assert_eq!(
                m.handle_chat_message(st, true, 10, "-skip"),
                SkipVote::Recorded,
                "{st:?}"
            );
        }

        // ⑥ 全票 + 状态对，但局名以 "Level" 开头 ⇒ 战役关卡，不开局
        let mut lvl = match_with("Level 7");
        lvl.players = vec![10];
        assert_eq!(
            lvl.handle_chat_message(ready, true, 10, "-skip"),
            SkipVote::Recorded
        );
        // ⑦ 局名短于 5（`0x473e01 jb`）⇒ 直接开局，不比对 "Level"
        let mut short = match_with("gw2");
        short.players = vec![10];
        assert_eq!(
            short.handle_chat_message(ready, true, 10, "-skip"),
            SkipVote::AllVoted
        );
        // 反向对照：把同一个短名字改成 "Level 7" 之后判决翻转
        short.set_name("Level 7");
        short.players = vec![10];
        assert_eq!(
            short.handle_chat_message(ready, true, 10, "-skip"),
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
        let mut soldiers = SoldierTable::default();
        soldiers.set_silent(1, 10);
        soldiers.set_silent(2, 10);
        soldiers.set_silent(3, 11);

        let mut m = match_with("gw2");
        m.pending_fire = vec![1, 4, 2, 3];
        m.is_server = true;
        let ready = GameState::WaitingForFunctions;

        // ① 闸门：不是 WaitingForFunctions ⇒ 什么都不改、什么都不发
        for st in [GameState::Setup, GameState::CalculatingResults, GameState::EndingGame] {
            let plan = m.request_fire_function(st, &soldiers, 10);
            assert_eq!(plan, FireFunctionPlan::default(), "{st:?}");
        }
        assert_eq!(m.pending_fire, vec![1, 4, 2, 3], "闸门没过 ⇒ 表一格不动");
        assert_eq!(m.event_queue.borrow().len(), 0);

        // ② 正常路径：摘掉 1、2（玩家 10 的），留下 4（不在表里）与 3（玩家 11 的）。
        //    顺序 = 我方表序（原版是 hashbrown 序，不可复现 —— 函数文档已登记）。
        let plan = m.request_fire_function(ready, &soldiers, 10);
        assert_eq!(plan.fired, vec![1, 2]);
        assert_eq!(m.pending_fire, vec![4, 3], "只摘命中的，其余保持原序");
        assert_eq!(plan.events, vec![Event::FunctionFire, Event::FunctionFire]);
        assert_eq!(m.take_outbox(), vec![Event::FunctionFire, Event::FunctionFire]);
        assert!(!plan.auto_fire, "表不空（还剩 4、3）⇒ 不开火");

        // ③ 表还非空时，即使是服务端也不开火（`0x475519` 那个闸门）
        let plan = m.request_fire_function(ready, &soldiers, 11);
        assert_eq!(plan.fired, vec![3]);
        assert_eq!(m.pending_fire, vec![4]);
        assert!(!plan.auto_fire);

        // ④ 玩家 11 再来一次没有可摘的（4 不在士兵表里）⇒ 表仍是 [4]，不开火
        let plan = m.request_fire_function(ready, &soldiers, 11);
        assert!(plan.fired.is_empty());
        assert!(!plan.auto_fire);

        // ⑤ 表空 + 服务端 ⇒ auto_fire（原版在这里尾调 fire_functions）
        m.pending_fire.clear();
        let plan = m.request_fire_function(ready, &soldiers, 10);
        assert!(plan.fired.is_empty() && plan.events.is_empty());
        assert!(plan.auto_fire, "表空 ∧ is_server ⇒ 原版 `call fire_functions`");

        // ⑥ 反面对照：同一局面把 is_server 换成 false ⇒ 不开火（客户端等服务器的报文）
        m.is_server = false;
        assert!(!m.request_fire_function(ready, &soldiers, 10).auto_fire);

        // ⑦ 反面对照：把 owner 改掉之后同一次调用不再摘任何人（谓词真的在查士兵表）
        let mut other = SoldierTable::default();
        other.set_silent(1, 99);
        m.pending_fire = vec![1];
        m.is_server = true;
        let plan = m.request_fire_function(ready, &other, 10);
        assert!(plan.fired.is_empty());
        assert_eq!(m.pending_fire, vec![1]);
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
            m.pending_fire = vec![99, 98];
            assert!(m.refresh_pending_fire(st, &turn), "{st:?}");
            assert_eq!(
                m.pending_fire,
                vec![7, 3, 7, 9],
                "{st:?}：整表替换 + 保序 + 不查重"
            );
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
            m.pending_fire = vec![99, 98];
            assert!(!m.refresh_pending_fire(st, &turn), "{st:?}");
            assert_eq!(
                m.pending_fire,
                vec![99, 98],
                "{st:?}：闸门没过 ⇒ 表一格不动"
            );
        }
        // 反面对照（R3.3）：同一份非空表 + 闸门外状态 ⇒ 仍是原值（删掉闸门这条必红）
        m.pending_fire = vec![1];
        assert!(!m.refresh_pending_fire(GameState::Setup, &[]));
        assert_eq!(m.pending_fire, vec![1], "反面对照：闸门外不许被空表覆盖");

        // ③ 空表也照样替换成整表（替换不是"只在旧表非空时"）
        assert!(m.refresh_pending_fire(GameState::WaitingForFunctions, &turn));
        assert_eq!(m.pending_fire, vec![7, 3, 7, 9]);

        // ④ 本回合没有士兵（例如单人局无兵）⇒ 表被替换成空，而不是保留旧值
        m.pending_fire = vec![5, 6];
        assert!(m.refresh_pending_fire(GameState::SynchronizingResults, &[]));
        assert!(m.pending_fire.is_empty(), "整表替换 ⇒ 旧值必须消失");
    }

    /// `handle_function_points`（`0x4758b0` / arm64 `0x4abad4`）：**摘 owner，摘空发 38**。
    ///
    /// 期望值来源（逐条指到指令）：
    /// * `0x4abae8 mov x8,#0x25 + movk 0x8000,lsl#48` ⇒ 事件判别值 **37 `FunctionPoints`**；
    /// * `0x4abafc sub w9,w9,#3 / cmp w9,#2 / b.hs ret` ⇒ 状态 ∈ **{3 , 4}**
    ///   （`CalculatingResults` / `SynchronizingResults`，判别值来自 `GameState::index()`）；
    /// * `0x4abb78 add x8,x8,#0x1` + `0x4abb8c bl add_event` ⇒ 表空时发 **38 `FunctionsCalculated`**；
    /// * `0x4abb0c cbz x14`（len==0）**直接跳**到发 38 那一支 ⇒ **表本来空也发**；
    /// * `0x4abb24..0x4abb40` 首次命中后继续比较，`0x4abbb4..0x4abbc8` 保留所有不相等项。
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
            m.pending_fire = vec![5, 6];
            assert_eq!(m.handle_function_points(st, 5), None, "{st:?}");
            assert_eq!(m.pending_fire, vec![5, 6], "{st:?}：闸门没过 ⇒ 表一格不动");
        }
        assert_eq!(m.event_queue.borrow().len(), 0, "闸门没过 ⇒ 一条 38 都不发");

        // ② 状态 3：摘掉 owner 5，表里还剩 6 ⇒ 不发 38
        m.pending_fire = vec![5, 6];
        assert_eq!(
            m.handle_function_points(GameState::CalculatingResults, 5),
            None
        );
        assert_eq!(m.pending_fire, vec![6], "只摘命中的，其余保持原序");
        assert_eq!(m.event_queue.borrow().len(), 0);

        // ③ 状态 4：摘到表空 ⇒ 发一条 38（`0x4abb78` 的 +1）
        assert_eq!(
            m.handle_function_points(GameState::SynchronizingResults, 6),
            Some(Event::FunctionsCalculated)
        );
        assert!(m.pending_fire.is_empty());
        assert_eq!(m.take_outbox(), vec![Event::FunctionsCalculated], "表空 ⇒ 恰好一条 38");

        // ④ 表**本来**就空（`0x4abb0c cbz` 直接跳发 38 那支）⇒ 也发
        m.pending_fire.clear();
        assert_eq!(
            m.handle_function_points(GameState::CalculatingResults, 1234),
            Some(Event::FunctionsCalculated)
        );
        assert_eq!(m.take_outbox(), vec![Event::FunctionsCalculated]);

        // ⑤ 一次移除该 owner 的全部重复项。
        m.pending_fire = vec![7, 7, 8];
        assert_eq!(
            m.handle_function_points(GameState::CalculatingResults, 7),
            None
        );
        assert_eq!(m.pending_fire, vec![8], "重复项全部移除");

        // ⑥ 表非空但不含这个 owner ⇒ 表不动、也不发
        m.pending_fire = vec![8];
        assert_eq!(
            m.handle_function_points(GameState::CalculatingResults, 7),
            None
        );
        assert_eq!(m.pending_fire, vec![8]);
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
        m.pending_fire = vec![1, 2];
        assert_eq!(m.report_fired_function(1), vec![Event::FunctionFire]);
        assert_eq!(m.pending_fire, vec![2]);
        assert_eq!(m.take_outbox(), vec![Event::FunctionFire]);

        // ② 不在表里：表不动，但 33 **照发**（`0x4ab5f0` 那条空/扫完分支直达 add_event）
        assert_eq!(m.report_fired_function(9), vec![Event::FunctionFire]);
        assert_eq!(m.pending_fire, vec![2], "不在表里 ⇒ 表一格不动");
        assert_eq!(m.take_outbox(), vec![Event::FunctionFire], "但 33 无条件发");

        // ③ 重复项：三向二进制均为 `Vec::retain(|&x| x != soldier_id)`，一次摘除全部重复项；
        //    但再次上报仍无条件发一条 33（不幂等）
        m.pending_fire = vec![4, 5, 4];
        let _ = m.report_fired_function(4);
        assert_eq!(m.pending_fire, vec![5], "Vec::retain 摘除全部匹配项并保序");
        let _ = m.report_fired_function(4);
        assert_eq!(m.pending_fire, vec![5]);
        assert_eq!(m.take_outbox().len(), 2, "两次调用 = 两条 33（不幂等）");

        // ④ 空表：表仍是空，33 照发
        m.pending_fire.clear();
        assert_eq!(m.report_fired_function(4), vec![Event::FunctionFire]);
        assert!(m.pending_fire.is_empty());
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
        use crate::graphwar_color_manager::SeqRng;
        use crate::graphwar_team_manager::{GraphwarTeam, TeamTable};

        let mut soldiers = SoldierTable::default();
        soldiers.set_silent(1, 10); // 玩家 10 的兵
        soldiers.set_silent(2, 10);
        soldiers.set_silent(3, 11); // 玩家 11 的兵

        let mut teams = TeamTable::default();
        let _ = teams.add_to_team(10, GraphwarTeam::Team1); // 存进去的字节 = 0
        let _ = teams.add_to_team(11, GraphwarTeam::Team2); // = 1
        teams.take_outbox();
        let mut colors = GraphwarColorManager::default();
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
        assert_eq!(plan.soldiers, soldiers.get_soldiers_from_owner(10));
        assert_eq!(plan.soldiers.len(), 2);
        assert_eq!(
            plan.events,
            vec![Event::TeamInfo, Event::ColorInfo, Event::TeamInfo, Event::TeamInfo],
            "顺序 = 24(玩家) → 61(玩家) → 24(士兵)×2"
        );
        assert_eq!(teams.take_outbox(), vec![Event::TeamInfo.wire_tag(); 3]);
        assert_eq!(colors.take_outbox(), vec![Event::ColorInfo]);
        assert!(m.take_outbox().is_empty());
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
        let n = m.event_queue.borrow().len();
        let plan = m.request_change_team(
            GameState::Setup,
            &mut teams,
            &mut colors,
            &soldiers,
            999,
            &mut rng,
        );
        assert_eq!(plan, ChangeTeamPlan::default());
        assert_eq!(m.event_queue.borrow().len(), n, "一条事件都不发");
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
    fn match_new() -> GraphwarGameStateManager {
        GraphwarGameStateManager {
            game_name: "gw2".into(),
            state: GameState::Setup,
            ..Default::default()
        }
    }

    #[test]
    fn remove_all_players_emits_one_entity_removed_per_player() {
        let mut m = match_new();
        let mut pm = GraphwarPlayerManager::default();
        pm.add_player(10, 100);
        pm.add_player(20, 50);
        pm.add_player(30, 200);
        let _ = pm.take_outbox();

        let out = m.remove_all_players(&pm);
        // 3 个玩家 ⇒ 3 条（循环形状），且判别值都是 14
        assert_eq!(out, vec![Event::EntityRemoved; 3]);
        assert_eq!(m.take_outbox(), vec![Event::EntityRemoved; 3]);
        // `+0x90` 那张 `Vec<u32>` 也推进了 3 条（`0x473879..0x4738a4` 的 push）
        let mut ids = m.removed_entities.clone();
        ids.sort_unstable();
        assert_eq!(ids, vec![10, 20, 30]);
        assert_eq!(m.removed_entities.len(), 3);

        // 空表 ⇒ 收集长度 0 ⇒ `0x473857 je 0x4738e7` 跳过整段循环（一条都不发）
        let mut m2 = match_new();
        let empty = GraphwarPlayerManager::default();
        assert!(m2.remove_all_players(&empty).is_empty());
        assert!(m2.removed_entities.is_empty());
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
        let mut st = SoldierTable::default();
        st.add_soldier(10, 7);
        st.add_soldier(20, 7);
        st.add_soldier(30, 8);

        // 玩家 7 的两个兵只播桶序中的最后一个。
        let last = st.soldier_ids().filter(|&sid| sid != 30).last().unwrap();
        assert_eq!(
            m.remove_soldier_from_player(&st, 7),
            vec![Event::EntityRemoved]
        );
        assert_eq!(m.removed_entities, vec![last]);
        assert_eq!(m.take_outbox(), vec![Event::EntityRemoved]);

        // 玩家 8 只有一个兵 ⇒ 就是它
        assert_eq!(
            m.remove_soldier_from_player(&st, 8),
            vec![Event::EntityRemoved]
        );
        assert_eq!(m.removed_entities, vec![last, 30]);
        assert_eq!(m.take_outbox(), vec![Event::EntityRemoved], "清空发件箱再验下一条");

        // 玩家 9 一个兵都没有 ⇒ 空了：一条不发、`+0x90` 也不推进（`0x4768d9 je`）
        assert!(m.remove_soldier_from_player(&st, 9).is_empty());
        assert_eq!(m.removed_entities, vec![last, 30]);
        assert!(m.take_outbox().is_empty());
    }

    /// `set_player_num_soldiers`（`0x476320`）：闸门是**状态 1 = Setup**，两个方向都要对。
    ///
    /// 期望值来源：`0x47632e cmpb $0x1,[rdi+0x120] / jne 0x476453` ⇒ 非 Setup 直接 ret；
    /// `0x4763fb cmp r12,r15 / jae` + `0x476403 r13 = want - have` ⇒ 加的次数 = `want − have`；
    /// `0x476421 sub r12,r15 / jbe` ⇒ 删的次数 = `have − want`。
    #[test]
    fn set_player_num_soldiers_is_setup_gated_and_counts_both_directions() {
        use crate::graphwar_game_client::GraphwarGameClient;
        let mut client = GraphwarGameClient::new(None, None, || None);
        client.event_handler.process_events();
        let mods = client.modules.borrow();
        let gsm = mods.get_module::<GraphwarGameStateManager>().unwrap();
        let soldiers = mods.get_module::<SoldierTable>().unwrap();
        drop(mods);
        let _ids = crate::_scaffold::id_probe::IdProbe::install(70);
        gsm.borrow_mut().set_state(GameState::Setup);
        let mut m = gsm.borrow_mut();
        let plan = m.set_player_num_soldiers(7, 2);
        assert_eq!((plan.have, plan.add, plan.remove), (0, 2, 0));
        let plan = m.set_player_num_soldiers(7, 5);
        assert_eq!((plan.have, plan.add, plan.remove), (2, 3, 0));
        assert_eq!(
            plan.events,
            [Event::SoldierInfo, Event::EntityEffectInfo].repeat(3)
        );
        assert_eq!(soldiers.borrow().get_soldiers_from_owner(7).len(), 5);
        assert!(m.set_player_num_soldiers(7, 5).events.is_empty());
        let last = soldiers.borrow().soldier_ids().last().unwrap();
        let plan = m.set_player_num_soldiers(7, 4);
        assert_eq!((plan.have, plan.add, plan.remove), (5, 0, 1));
        assert_eq!(plan.events, vec![Event::EntityRemoved]);
        assert_eq!(m.removed_entities, vec![last]);
        for phase in GameState::VARIANTS {
            if phase != GameState::Setup {
                m.state = phase;
                assert_eq!(m.set_player_num_soldiers(7, 9), SoldierCountPlan::default());
            }
        }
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
        let mut pm = GraphwarPlayerManager::default();
        pm.add_player(1, 100);
        pm.add_player(2, 50); // ← 连接 id 最小 ⇒ leader
        pm.add_player(3, 200);
        let _ = pm.take_outbox();

        // 玩家 1（conn 100，leader 是 50）⇒ 发 72 再从发 14
        let r = m.request_remove_player(GameState::Setup, &pm, 1);
        assert_eq!(r.ban, Some((100, 50)));
        assert_eq!(r.events, vec![Event::BanConnectionRequest, Event::EntityRemoved]);
        assert_eq!(m.removed_entities, vec![1]);

        // 玩家 2 自己就是 leader（conn = min）⇒ **不发** 72，但仍发 14
        let r = m.request_remove_player(GameState::Setup, &pm, 2);
        assert_eq!(r.ban, None);
        assert_eq!(r.events, vec![Event::EntityRemoved]);
        assert_eq!(m.removed_entities, vec![1, 2]);

        // 表里没有这个玩家 ⇒ 不发 72，仍发 14（`0x4757a8` 在条件块之后）
        let r = m.request_remove_player(GameState::Setup, &pm, 99);
        assert_eq!(r.ban, None);
        assert_eq!(r.events, vec![Event::EntityRemoved]);
        assert_eq!(m.removed_entities, vec![1, 2, 99]);

        // 空表 ⇒ 跳过 ③④（`0x4755f7 je 0x47569e`），但 ⑤⑥ 照做
        let empty = GraphwarPlayerManager::default();
        let r = m.request_remove_player(GameState::Setup, &empty, 5);
        assert_eq!(r.ban, None);
        assert_eq!(r.events, vec![Event::EntityRemoved]);
        assert_eq!(m.removed_entities, vec![1, 2, 99, 5]);

        // 闸门（`0x47559e cmpb $0x1`）：非 Setup ⇒ 一条都不发、表也不推进
        let mut m2 = match_new();
        let r = m2.request_remove_player(GameState::WaitingForFunctions, &pm, 1);
        assert_eq!(r, RemovePlayerRequest::default());
        assert!(m2.removed_entities.is_empty());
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
        let mut pm = GraphwarPlayerManager::default();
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
        let pm = player_manager_with(3);
        let r = m.handle_new_connection_event(GameState::Setup, &pm, 7);
        // 顺序：③-a `GameStateInfo` → ③-c `GameNameInfo` → ③-d push（`0x47727e`/`0x4772e1`/`0x477304`）
        assert_eq!(r, vec![Event::GameStateInfo, Event::GameNameInfo]);
        assert_eq!(m.take_outbox(), vec![Event::GameStateInfo, Event::GameNameInfo]);
        // ③-d：记账表 data+0x18 基，推的是事件载荷那个 u32
        assert_eq!(m.players, vec![7]);
    }

    /// 闸门 ④：`Setup` ∧ **已锁** ⇒ 分支 ①（`0x47717f`）= 踢掉，两条报文一条都不发。
    #[test]
    fn new_connection_in_setup_locked_is_rejected() {
        let mut m = match_new();
        m.lock = true;
        let pm = player_manager_with(0);
        let r = m.handle_new_connection_event(GameState::Setup, &pm, 9);
        assert_eq!(r, vec![Event::ConnectionRemoved]);
        assert_eq!(m.take_outbox(), vec![Event::ConnectionRemoved]);
        assert!(m.players.is_empty(), "被拒绝的连接不记账");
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
            let pm = player_manager_with(0);
            let r = m.handle_new_connection_event(st, &pm, 1);
            assert_eq!(r, vec![Event::ConnectionRemoved], "state = {st:?}");
            assert!(m.players.is_empty(), "state = {st:?}");
        }
    }

    /// `0x477253 cmp rcx,0xa / jae 0x477314` ⇒ **满 10 人一条报文都不发**（连踢都不踢），
    /// 而 9 人照发。这条同时是"10"这个常量的边界证据。
    #[test]
    fn new_connection_ten_player_cap_is_exclusive() {
        let mut m = match_new();
        let pm9 = player_manager_with(9);
        let r = m.handle_new_connection_event(GameState::Setup, &pm9, 2);
        assert_eq!(r, vec![Event::GameStateInfo, Event::GameNameInfo], "9 人 < 10 ⇒ 仍接纳");
        assert_eq!(m.players, vec![2]);

        let mut m2 = match_new();
        let pm10 = player_manager_with(10);
        let r2 = m2.handle_new_connection_event(GameState::Setup, &pm10, 3);
        assert!(r2.is_empty(), "满 10 人 ⇒ 无事件（team_manager 的 D 行同口径）");
        assert!(m2.take_outbox().is_empty());
        assert!(m2.players.is_empty());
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
        let mut pm = GraphwarPlayerManager::default();
        pm.add_player(1, 7);
        pm.add_player(2, 7);
        pm.add_player(3, 9);
        m.players = vec![7, 9];
        m.sync_waiting = vec![7, 9];
        m.state = GameState::SynchronizingResults;
        m.is_server = true;
        let plan = m.handle_connection_removed_event(&pm, 7);
        // ① 每个属于 conn 7 的玩家一条 EntityRemoved；⑩ 断的是最小连接且房里还有人 ⇒ 73
        assert_eq!(
            plan.events,
            vec![Event::EntityRemoved, Event::EntityRemoved, Event::ClearBansRequest]
        );
        assert_eq!(m.take_outbox(), plan.events, "发件箱与返回同一份");
        // ② 记进 removed_entities（data+0x90 基），同一连接的玩家依表内顺序。
        let mut expected = pm.players_of_connection(7);
        assert_eq!(m.removed_entities, expected);
        // ③ 两张 Vec 都摘掉 conn 7
        assert_eq!(m.players, vec![9]);
        assert_eq!(m.sync_waiting, vec![9]);
        // ④ 同步表还剩一个 ⇒ 还不结算
        assert!(!plan.settle);

        // 再把 conn 9 摘掉 ⇒ 同步表空 ⇒ settle
        let plan2 = m.handle_connection_removed_event(&pm, 9);
        // player 3 属于 conn 9；但 conn 9 **不是**最小连接（7 < 9）⇒ 不发 73
        assert_eq!(plan2.events, vec![Event::EntityRemoved]);
        expected.push(3);
        assert_eq!(m.removed_entities, expected);
        assert!(m.sync_waiting.is_empty());
        assert!(plan2.settle, "`0x477918 call 0x472470`：同步表摘空 ⇒ 触发结算");
    }

    /// ⑩ 的反面：**空玩家表**时 `has_players = false` ⇒ 一条 `ClearBansRequest` 都不发
    /// （`0x47765c test rdx,rdx / setne` 那个 `r15b`），也不会有 `EntityRemoved`。
    #[test]
    fn connection_removed_with_empty_player_table_is_silent() {
        let mut m = match_new();
        let pm = GraphwarPlayerManager::default();
        m.players = vec![4];
        m.sync_waiting = vec![];
        m.state = GameState::SynchronizingResults;
        m.is_server = true;
        let plan = m.handle_connection_removed_event(&pm, 4);
        assert!(plan.events.is_empty(), "没有玩家 ⇒ 没有 EntityRemoved，也没有 73");
        assert!(m.players.is_empty());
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
        let mut teams = TeamTable::default();
        teams.add_to_team(1, GraphwarTeam::Team1);
        teams.add_to_team(2, GraphwarTeam::Team1);
        teams.add_to_team(3, GraphwarTeam::Team2);
        let mut m = match_new();

        // 士兵表同时含两队 ⇒ 开局
        assert!(m.check_start_teams(&teams, &[1, 3], &[]));
        // 只有士兵是 Team1、靶子补上 Team2 ⇒ 仍然开局（靶子表那一遍就是替靶子判 Team2）
        assert!(m.check_start_teams(&teams, &[1, 2], &[3]));
        // 只有一方有实体 ⇒ 不开局
        assert!(!m.check_start_teams(&teams, &[1, 2], &[]));
        assert!(!m.check_start_teams(&teams, &[3], &[3]));
        // 空表 ⇒ 不开局
        assert!(!m.check_start_teams(&teams, &[], &[]));
        // 不在任何队的 id（`get_team` 给 None）不满足任何一半
        assert!(!m.check_start_teams(&teams, &[1, 2, 99], &[]));

        // ⑤ 的 `data+0xa0` 闸门：两队都齐，但待移除表非空 ⇒ 仍然不开局
        m.removed_entities.push(42);
        assert!(!m.check_start_teams(&teams, &[1, 3], &[]));
    }

    /// 原版 0x4748ea / 0x4748f7 / 0x474906 为容器查找失败的 panic 臂。
    #[test]
    #[should_panic(expected = "missing game-state dependency")]
    fn setup_and_start_game_requires_live_modules() {
        let mut gsm = match_new();
        gsm.setup_and_start_game(&mut crate::_scaffold::rng::ChaCha12::from_seed(&[0; 32]));
    }
}
